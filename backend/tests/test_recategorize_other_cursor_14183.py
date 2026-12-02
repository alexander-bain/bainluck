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
        # Run 1 with limit=2: must process open market #10 FIRST, then resolved #1,
        # never re-scanning #1 next run because cursor=1 is persisted.
        run1 = await futures_task._recategorize_other_impl(limit=2)
        assert run1["terminal"] == "complete"
        assert run1["open_processed"] == 1
        assert run1["resolved_processed"] == 1
        assert run1["cursor_end"] == 1
        assert fake_redis.get(futures_task._RECATEGORIZE_CURSOR_KEY) == "1"

        # Run 2 with limit=5: open #10 is now "other", processed once in open phase;
        # resolved phase starts AFTER cursor=1 -> reads #2, #3 (<25 -> wraps cursor to 0/None).
        run2 = await futures_task._recategorize_other_impl(limit=5)
        assert run2["terminal"] == "complete"
        assert run2["open_processed"] == 1
        assert run2["resolved_processed"] == 2
        assert run2["wrapped"] is True
        assert fake_redis.get(futures_task._RECATEGORIZE_CURSOR_KEY) is None


@pytest.mark.asyncio
async def test_recategorize_other_budget_exhaustion_returns_partial_and_saves_cursor():
    Maker, ctx = _session_factory()
    with Maker() as s:
        for mid in range(1, 5):
            _add_market(s, mid, status="resolved", cat="other", name=f"Ambiguous {mid}")
        s.commit()

    fake_redis = _FakeRedis()
    fake_llm = MagicMock()
    fake_llm.is_available.return_value = True
    fake_llm.classify_futures_market.return_value = "other"
    fake_llm.classify_open_ended.return_value = "other"

    # First check returns 0.0; inside phase 3 LLM loop budget expires immediately (> 240.0).
    ticks = iter([0.0, 0.0, 0.0, 300.0, 300.0, 300.0, 300.0])

    with (
        patch.object(futures_task, "get_task_session", ctx),
        patch.object(futures_task, "_recategorize_cursor_store", return_value=fake_redis),
        patch.object(futures_task, "_monotonic", lambda: next(ticks, 300.0)),
        patch("app.services.llm", fake_llm),
    ):
        res = await futures_task._recategorize_other_impl(limit=2)

    assert res["terminal"] == "partial"
    assert res["reason"] == "budget_exhausted"
    assert res["processed"] == 2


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
