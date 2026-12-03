"""#14183 row 7: recategorize_other keyset cursor, open-first order, budget, and task_verdict."""

from __future__ import annotations

from contextlib import asynccontextmanager
from unittest.mock import MagicMock, patch

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker

from app.models.models import Base, FuturesMarket
from app.tasks import futures as futures_task
from app.utils.task_verdict import COMPLETE, FAILED, PARTIAL, verdict_for


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


class _AsyncSessionAdapter:
    def __init__(self, sync_session: Session):
        self._s = sync_session

    async def execute(self, stmt, *args, **kwargs):
        return self._s.execute(stmt, *args, **kwargs)

    async def commit(self):
        self._s.commit()

    async def rollback(self):
        self._s.rollback()


class _FakeRedis:
    def __init__(self):
        self.data: dict[str, str] = {}

    def get(self, key: str):
        return self.data.get(key)

    def set(self, key: str, value: str):
        self.data[key] = value

    def delete(self, key: str):
        self.data.pop(key, None)


def _session_factory():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Maker = sessionmaker(bind=engine, expire_on_commit=False)

    @asynccontextmanager
    async def _ctx():
        s = Maker()
        try:
            yield _AsyncSessionAdapter(s)
        finally:
            s.close()

    return Maker, _ctx


def _add_market(session: Session, mid: int, *, status: str, cat: str | None, name: str):
    session.add(
        FuturesMarket(
            id=mid,
            source="kalshi",
            external_id=f"KXTEST-{mid}",
            name=name,
            status=status,
            llm_sport_category=cat,
            category_tags=[],
        )
    )


@pytest.mark.asyncio
async def test_recategorize_other_prioritizes_open_then_advances_and_wraps_resolved_cursor():
    Maker, ctx = _session_factory()
    with Maker() as s:
        # Three old unclassifiable resolved rows and one open NULL row with higher id
        _add_market(s, 1, status="resolved", cat="other", name="Mystery thing one")
        _add_market(s, 2, status="resolved", cat="other", name="Mystery thing two")
        _add_market(s, 3, status="resolved", cat="other", name="Mystery thing three")
        _add_market(s, 10, status="open", cat=None, name="Mystery open event")
        s.commit()

    fake_redis = _FakeRedis()
    fake_llm = MagicMock()
    fake_llm.is_available.return_value = False

    with (
        patch.object(futures_task, "get_task_session", ctx),
        patch.object(futures_task, "_recategorize_cursor_store", return_value=fake_redis),
        patch.object(futures_task, "_monotonic", return_value=0.0),
        patch("app.services.llm", fake_llm),
    ):
        # Run 1 with limit=2 (_resolved_floor(2)=1 -> open_budget=1, resolved=1):
        # must process open market #10 FIRST (cursor=10), then resolved #1 (cursor=1).
        run1 = await futures_task._recategorize_other_impl(limit=2)
        assert run1["terminal"] == "complete"
        assert run1["open_processed"] == 1
        assert run1["resolved_processed"] == 1
        assert run1["open_cursor_end"] == 10
        assert run1["cursor_end"] == 1
        assert fake_redis.get(futures_task._RECATEGORIZE_OPEN_CURSOR_KEY) == "10"
        assert fake_redis.get(futures_task._RECATEGORIZE_CURSOR_KEY) == "1"

        # Run 2 with limit=5: open cursor (>10) hits end and wraps back to 0/None;
        # resolved phase starts AFTER cursor=1 -> reads #2, #3 (<batch_size -> wraps cursor to 0/None).
        run2 = await futures_task._recategorize_other_impl(limit=5)
        assert run2["terminal"] == "complete"
        assert run2["open_processed"] == 0
        assert run2["resolved_processed"] == 2
        assert run2["open_wrapped"] is True
        assert run2["wrapped"] is True
        assert fake_redis.get(futures_task._RECATEGORIZE_OPEN_CURSOR_KEY) is None
        assert fake_redis.get(futures_task._RECATEGORIZE_CURSOR_KEY) is None


@pytest.mark.asyncio
async def test_two_budget_stopped_passes_advance_both_open_and_resolved_phases():
    Maker, ctx = _session_factory()
    with Maker() as s:
        for mid in range(1, 7):
            _add_market(s, mid, status="open", cat=None, name=f"Ambiguous open {mid}")
        for mid in range(101, 107):
            _add_market(s, mid, status="resolved", cat=None, name=f"Ambiguous resolved {mid}")
        s.commit()

    fake_redis = _FakeRedis()
    fake_llm = MagicMock()
    fake_llm.is_available.return_value = True

    open_done: list[int] = []
    resolved_done: list[int] = []

    fake_llm.classify_futures_market.return_value = "other"

    def _classify_open_ended(name: str, outcomes=None) -> str:
        mid = int(name.split()[-1])
        if mid >= 100:
            resolved_done.append(mid)
            return "politics"
        open_done.append(mid)
        return "other"

    fake_llm.classify_open_ended.side_effect = _classify_open_ended

    # Pass 1 & Pass 2: after two full open markets complete (both Phase 3 + Phase 4),
    # clock crosses open_deadline (180s) -> reserved resolved phase runs until two
    # resolved markets complete and clock crosses total deadline (240s).
    def _clock_for_seen():
        def _tick():
            if len(resolved_done) >= target_resolved:
                return 250.0
            if len(open_done) >= target_open:
                return 190.0
            return 10.0

        return _tick

    target_open, target_resolved = 2, 2
    with (
        patch.object(futures_task, "get_task_session", ctx),
        patch.object(futures_task, "_recategorize_cursor_store", return_value=fake_redis),
        patch.object(futures_task, "_monotonic", _clock_for_seen()),
        patch("app.services.llm", fake_llm),
    ):
        pass1 = await futures_task._recategorize_other_impl(limit=12)

    assert pass1["terminal"] == "partial"
    assert pass1["reason"] == "budget_exhausted"
    assert pass1["open_processed"] == 2
    assert pass1["resolved_processed"] == 2
    assert fake_redis.get(futures_task._RECATEGORIZE_OPEN_CURSOR_KEY) == "2"
    assert fake_redis.get(futures_task._RECATEGORIZE_CURSOR_KEY) == "102"
    assert open_done == [1, 2]
    assert resolved_done == [101, 102]

    # Pass 2: resumes at open id > 2 and resolved id > 102 without starving either phase.
    target_open, target_resolved = 4, 4
    with (
        patch.object(futures_task, "get_task_session", ctx),
        patch.object(futures_task, "_recategorize_cursor_store", return_value=fake_redis),
        patch.object(futures_task, "_monotonic", _clock_for_seen()),
        patch("app.services.llm", fake_llm),
    ):
        pass2 = await futures_task._recategorize_other_impl(limit=12)

    assert pass2["terminal"] == "partial"
    assert pass2["reason"] == "budget_exhausted"
    assert open_done == [1, 2, 3, 4]
    assert resolved_done == [101, 102, 103, 104]
    assert fake_redis.get(futures_task._RECATEGORIZE_OPEN_CURSOR_KEY) == "4"
    assert fake_redis.get(futures_task._RECATEGORIZE_CURSOR_KEY) == "104"


@pytest.mark.asyncio
async def test_mid_batch_budget_stop_leaves_unasked_rows_null_and_cursor_before_them():
    Maker, ctx = _session_factory()
    with Maker() as s:
        for mid in range(1, 6):
            _add_market(s, mid, status="open", cat=None, name=f"Open ambiguous {mid}")
        for mid in range(11, 16):
            _add_market(s, mid, status="resolved", cat=None, name=f"Resolved ambiguous {mid}")
        s.commit()

    fake_redis = _FakeRedis()
    fake_llm = MagicMock()
    fake_llm.is_available.return_value = True

    asked: list[int] = []

    def _classify(name: str) -> str:
        asked.append(int(name.split()[-1]))
        return "politics"

    fake_llm.classify_futures_market.side_effect = _classify
    fake_llm.classify_open_ended.return_value = "other"

    # Open phase: stops mid-batch before market #3 -> #1,#2 finalized, #3..#5 stay None, cursor="2".
    # Resolved phase starts after open stops, stops mid-batch before #13 -> #13..#15 stay None, cursor="12".
    def _tick():
        if len(asked) >= 4:
            return 250.0
        if len(asked) >= 2:
            return 190.0
        return 10.0

    with (
        patch.object(futures_task, "get_task_session", ctx),
        patch.object(futures_task, "_recategorize_cursor_store", return_value=fake_redis),
        patch.object(futures_task, "_monotonic", _tick),
        patch("app.services.llm", fake_llm),
    ):
        res = await futures_task._recategorize_other_impl(limit=12)

    assert res["terminal"] == "partial"
    assert res["reason"] == "budget_exhausted"
    assert res["open_processed"] == 2
    assert res["resolved_processed"] == 2
    assert asked == [1, 2, 11, 12]
    assert fake_redis.get(futures_task._RECATEGORIZE_OPEN_CURSOR_KEY) == "2"
    assert fake_redis.get(futures_task._RECATEGORIZE_CURSOR_KEY) == "12"

    with Maker() as s:
        cats = {
            m.id: m.llm_sport_category
            for m in s.query(FuturesMarket).order_by(FuturesMarket.id).all()
        }
    assert cats[1] == "politics" and cats[2] == "politics"
    assert cats[3] is None and cats[4] is None and cats[5] is None
    assert cats[11] == "politics" and cats[12] == "politics"
    assert cats[13] is None and cats[14] is None and cats[15] is None


@pytest.mark.asyncio
async def test_recategorize_other_soft_limit_returns_partial():
    fake_llm = MagicMock()
    fake_llm.is_available.return_value = False

    def _raise_soft():
        raise SoftTimeLimitExceeded()

    with (
        patch.object(futures_task, "get_task_session", side_effect=_raise_soft),
        patch.object(futures_task, "_recategorize_cursor_store", return_value=None),
        patch("app.services.llm", fake_llm),
    ):
        res = await futures_task._recategorize_other_impl(limit=10)

    assert res["terminal"] == "partial"
    assert res["reason"] == "soft_time_limit"


def test_task_verdict_enforces_recategorize_other():
    assert verdict_for("recategorize_other", {"terminal": "complete"}).verdict == COMPLETE
    partial = verdict_for("recategorize_other", {"terminal": "partial"})
    assert partial.verdict == PARTIAL and partial.blocks_success is True
    assert verdict_for("recategorize_other", {"terminal": "failed"}).verdict == FAILED
