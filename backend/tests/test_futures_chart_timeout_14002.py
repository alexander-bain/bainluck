"""Unit tests for #14002 Order #1: ~10s wall-clock limit and DB statement timeout."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.routes import futures as futures_route
from app.utils import futures_chart_budget as chart_budget
from app.utils import futures_page_cache as _futures_page_cache
from app.utils.kalshi_archive_reader import ArchiveHistory

UTC = timezone.utc


class _FakeResult:
    def __init__(self, *, scalar=None, rows=None):
        self._scalar = scalar
        self._rows = rows or []

    def scalar_one_or_none(self):
        return self._scalar

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None

    def unique(self):
        return self

    def scalars(self):
        return self


class _FakePGSession:
    """Fake PostgreSQL AsyncSession recording ``SET LOCAL statement_timeout`` & rollbacks."""

    def __init__(self, handler):
        self._handler = handler
        self.executed_sql: list[str] = []
        self.timeouts_ms: list[int] = []
        self.rollback_calls = 0

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        self.executed_sql.append(sql)
        if sql.startswith("SET LOCAL statement_timeout = "):
            self.timeouts_ms.append(int(sql.split("=", 1)[1].strip()))
            return _FakeResult()
        return await self._handler(sql, params)

    async def rollback(self):
        self.rollback_calls += 1


class _FakeQueryCanceledError(Exception):
    sqlstate = "57014"


def _outcome(oid: int, name: str, prob: float) -> SimpleNamespace:
    now = datetime.now(UTC)
    return SimpleNamespace(
        id=oid,
        name=name,
        external_id=f"ext-{oid}",
        current_probability=prob,
        current_yes_bid=prob,
        current_yes_ask=prob,
        opening_probability=prob,
        rank=1,
        rank_change_24h=None,
        probability_change_24h=None,
        volume_24h=100.0,
        last_updated=now,
        price_changed_at=now,
        resolution_source=None,
        is_winner=None,
        is_out=False,
        outcome_metadata=None,
        team=None,
        team_id=None,
    )


def _market(outcomes: list[SimpleNamespace]) -> SimpleNamespace:
    now = datetime.now(UTC)
    return SimpleNamespace(
        id=23502,
        name="MLS Cup Champion",
        source="kalshi",
        external_id="KXMLS-26",
        status="open",
        settled_at=None,
        commence_time=None,
        mutually_exclusive=True,
        llm_sport_category=None,
        market_metadata={},
        sport_id=None,
        sport=None,
        total_outcomes=len(outcomes),
        outcomes=outcomes,
        created_at=now - timedelta(days=90),
    )


def _snapshot(oid: int, captured_at: datetime, prob: float) -> SimpleNamespace:
    return SimpleNamespace(
        id=oid * 10000 + int(captured_at.timestamp()) % 10000,
        outcome_id=oid,
        captured_at=captured_at,
        bookmaker="kalshi",
        probability=prob,
        yes_bid=prob,
        yes_ask=prob,
        last_price=prob,
        volume=10.0,
    )


@pytest.fixture(autouse=True)
def _clean_page_cache():
    _futures_page_cache._reset_for_tests()
    yield
    _futures_page_cache._reset_for_tests()


async def test_single_outcome_history_timeout_returns_504_rolls_back_and_is_not_cached(
    monkeypatch,
):
    monkeypatch.setattr(chart_budget, "FUTURES_CHART_TIMEOUT_MS", 80)
    monkeypatch.setattr(chart_budget, "_PY_WAIT_GRACE_S", 0.01)

    o1 = _outcome(101, "Atlanta United", 0.12)
    o2 = _outcome(102, "LAFC", 0.25)
    market = _market([o1, o2])

    slow_mode = True
    snap_time = datetime.now(UTC) - timedelta(hours=4)

    async def _handler(sql: str, _params):
        if "FROM futures_markets" in sql:
            return _FakeResult(scalar=market)
        if slow_mode:
            await asyncio.sleep(0.5)
        return _FakeResult(rows=[(101, snap_time)])

    db = _FakePGSession(_handler)
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
        patch.object(futures_route, "out_legs_by_market", AsyncMock(return_value={})),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await futures_route.get_futures_history_cached(
                23502,
                outcome_id=101,
                hours=4320,
                top_n=10,
                champion=None,
                db=db,
                history_range=None,
                fresh=False,
            )

    assert exc_info.value.status_code == 504
    assert db.rollback_calls >= 1
    assert db.timeouts_ms and all(t > 0 for t in db.timeouts_ms)
    cache_key = _futures_page_cache.history_key(23502, 101, 4320, 10, None, None)
    assert _futures_page_cache.read(cache_key) is None

    # Subsequent healthy request still succeeds normally.
    slow_mode = False
    monkeypatch.setattr(chart_budget, "FUTURES_CHART_TIMEOUT_MS", 5_000)

    async def _fast_handler(sql: str, _params):
        if "FROM futures_markets" in sql:
            return _FakeResult(scalar=market)
        snaps = []
        for idx in range(12):
            t = snap_time - timedelta(hours=idx)
            snaps.append(_snapshot(101, t, 0.12))
            snaps.append(_snapshot(102, t, 0.25))
        return _FakeResult(rows=snaps)

    fast_db = _FakePGSession(_fast_handler)
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
        patch.object(futures_route, "out_legs_by_market", AsyncMock(return_value={})),
        patch.object(
            futures_route,
            "_fetch_single_outcome_window_snapshots",
            AsyncMock(
                return_value=(
                    [
                        _snapshot(101, snap_time - timedelta(hours=1), 0.12),
                        _snapshot(102, snap_time - timedelta(hours=1), 0.25),
                        _snapshot(101, snap_time, 0.14),
                        _snapshot(102, snap_time, 0.24),
                    ],
                    {snap_time - timedelta(hours=1), snap_time},
                )
            ),
        ),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(futures_route, "add_history_steps", AsyncMock()),
    ):
        resp = await futures_route.get_futures_history_cached(
            23502,
            outcome_id=101,
            hours=4320,
            top_n=10,
            champion=None,
            db=fast_db,
            history_range=None,
            fresh=False,
        )
    assert resp.status_code == 200
    assert _futures_page_cache.read(cache_key) is not None


async def test_market_page_history_and_timeline_timeout_return_504_and_not_cached(
    monkeypatch,
):
    monkeypatch.setattr(chart_budget, "FUTURES_CHART_TIMEOUT_MS", 70)
    monkeypatch.setattr(chart_budget, "_PY_WAIT_GRACE_S", 0.01)

    o1 = _outcome(201, "Team A", 0.45)
    o2 = _outcome(202, "Team B", 0.35)
    market = _market([o1, o2])

    async def _slow_handler(sql: str, _params):
        if "FROM futures_markets" in sql:
            return _FakeResult(scalar=market)
        await asyncio.sleep(0.5)
        return _FakeResult(rows=[])

    # 1. Market page `/history` (outcome_id=None)
    db_hist = _FakePGSession(_slow_handler)
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
    ):
        with pytest.raises(HTTPException) as exc_hist:
            await futures_route.get_futures_history_cached(
                23502,
                outcome_id=None,
                hours=720,
                top_n=10,
                champion=None,
                db=db_hist,
                history_range=None,
                fresh=False,
            )
    assert exc_hist.value.status_code == 504
    assert db_hist.rollback_calls >= 1
    assert _futures_page_cache.read(
        _futures_page_cache.history_key(23502, None, 720, 10, None, None)
    ) is None

    # 2. Market page `/probability-timeline`
    db_tl = _FakePGSession(_slow_handler)
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_unsupported_opening_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
        patch.object(
            futures_route,
            "_format_market_detail",
            return_value={
                "outcomes": [
                    {
                        "id": 201,
                        "name": "Team A",
                        "probability": 0.45,
                        "rank": 1,
                        "american_odds": None,
                        "probability_change_24h": None,
                        "opening_probability": 0.45,
                    },
                    {
                        "id": 202,
                        "name": "Team B",
                        "probability": 0.35,
                        "rank": 2,
                        "american_odds": None,
                        "probability_change_24h": None,
                        "opening_probability": 0.35,
                    },
                ]
            },
        ),
    ):
        with pytest.raises(HTTPException) as exc_tl:
            await futures_route.get_probability_timeline_cached(
                23502,
                top=10,
                hours=720,
                db=db_tl,
                representation="source",
                history_range=None,
                fresh=False,
            )
    assert exc_tl.value.status_code == 504
    assert db_tl.rollback_calls >= 1
    assert _futures_page_cache.read(
        _futures_page_cache.probability_timeline_key(23502, 10, 720, "source", None)
    ) is None


async def test_postgres_query_canceled_57014_maps_to_504_and_sets_shrinking_positive_timeout(
    monkeypatch,
):
    monkeypatch.setattr(chart_budget, "FUTURES_CHART_TIMEOUT_MS", 2_000)

    o1 = _outcome(301, "Contender 1", 0.55)
    market = _market([o1])

    async def _cancel_on_snapshots(sql: str, _params):
        if "FROM futures_markets" in sql:
            await asyncio.sleep(0.03)
            return _FakeResult(scalar=market)
        raise RuntimeError("wrapped statement timeout") from _FakeQueryCanceledError(
            "canceling statement due to statement timeout"
        )

    db = _FakePGSession(_cancel_on_snapshots)
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await futures_route.get_futures_history(
                23502, outcome_id=None, hours=168, top_n=10, champion=None, db=db
            )

    assert exc_info.value.status_code == 504
    assert db.rollback_calls >= 1
    assert len(db.timeouts_ms) >= 2
    # Every SET LOCAL timeout must be strictly positive (never 0) and shrink across stages.
    assert all(t > 0 for t in db.timeouts_ms)
    assert db.timeouts_ms[-1] < db.timeouts_ms[0]


async def test_in_budget_charts_are_untouched(monkeypatch):
    monkeypatch.setattr(chart_budget, "FUTURES_CHART_TIMEOUT_MS", 5_000)

    o1 = _outcome(401, "Contender A", 0.60)
    o2 = _outcome(402, "Contender B", 0.40)
    market = _market([o1, o2])
    ts = datetime.now(UTC) - timedelta(hours=2)
    snaps = [_snapshot(401, ts, 0.60), _snapshot(402, ts, 0.40)]

    async def _fast_handler(sql: str, _params):
        if "FROM futures_markets" in sql:
            return _FakeResult(scalar=market)
        if "FROM pairs p" in sql:
            return _FakeResult(rows=[])
        return _FakeResult(rows=snaps)

    db_hist = _FakePGSession(_fast_handler)
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
        patch.object(futures_route, "out_legs_by_market", AsyncMock(return_value={})),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(futures_route, "add_history_steps", AsyncMock()),
    ):
        hist_payload = await futures_route.get_futures_history(
            23502, outcome_id=None, hours=168, top_n=10, champion=None, db=db_hist
        )

    assert hist_payload["market_id"] == 23502
    assert len(hist_payload["outcomes"]) == 2
    assert db_hist.rollback_calls == 0

    db_tl = _FakePGSession(_fast_handler)
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_unsupported_opening_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
        patch.object(
            futures_route,
            "_format_market_detail",
            return_value={
                "outcomes": [
                    {
                        "id": 401,
                        "name": "Contender A",
                        "probability": 0.60,
                        "rank": 1,
                        "american_odds": -150,
                        "probability_change_24h": None,
                        "opening_probability": 0.60,
                    },
                    {
                        "id": 402,
                        "name": "Contender B",
                        "probability": 0.40,
                        "rank": 2,
                        "american_odds": 150,
                        "probability_change_24h": None,
                        "opening_probability": 0.40,
                    },
                ]
            },
        ),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(futures_route, "add_timeline_steps", AsyncMock()),
    ):
        tl_payload = await futures_route.get_probability_timeline(
            23502, top=10, hours=168, db=db_tl, representation="source", history_range=None
        )

    assert tl_payload["market_id"] == 23502
    assert len(tl_payload["timeline"]) == 1
    assert db_tl.rollback_calls == 0


async def test_budgeted_helpers_propagate_timeout_and_leave_unbudgeted_calls_intact(monkeypatch):
    """When CURRENT_CHART_DEADLINE is active, archive/span/full-range helpers cancel & propagate 504."""
    from contextlib import asynccontextmanager
    from app.utils import full_range_live, kalshi_archive_reader, observed_span_steps

    class _NestedFakePGSession(_FakePGSession):
        @asynccontextmanager
        async def begin_nested(self):
            yield

    class _BudgetResult(_FakeResult):
        def scalar(self):
            return self._scalar

        def fetchall(self):
            return self._rows

    now = datetime.now(UTC)
    market = SimpleNamespace(id=23502, source="kalshi")
    monkeypatch.setenv(observed_span_steps.SERVE_OBSERVED_SPANS_ENV, "1")
    monkeypatch.setattr(kalshi_archive_reader, "_presence", {"value": True, "checked": 1e18})

    async def _cancel_handler(_sql, _params):
        raise _FakeQueryCanceledError()

    # 1. With active deadline, 57014 rolls back and propagates ChartBudgetExceeded out of try/except wrappers.
    for call_coro in (
        lambda s: full_range_live.read_older_live(s, [401], before=now),
        lambda s: full_range_live.OlderLive(
            ids=[401],
            before=now,
            thinned=True,
            oldest=now - timedelta(days=10),
        ).admit(s, [(401, now - timedelta(days=5), now - timedelta(days=4))], lambda rows: rows),
        lambda s: kalshi_archive_reader.load_archive_history(
            s, market, [401], since=now - timedelta(days=30), full_range=False
        ),
        lambda s: observed_span_steps.load_observed_spans(
            s, [401], now - timedelta(days=1), now
        ),
    ):
        db = _NestedFakePGSession(_cancel_handler)
        token = chart_budget.CURRENT_CHART_DEADLINE.set(chart_budget.new_chart_deadline(5000))
        try:
            with pytest.raises(chart_budget.ChartBudgetExceeded):
                await call_coro(db)
        finally:
            chart_budget.CURRENT_CHART_DEADLINE.reset(token)
        assert db.timeouts_ms, "expected SET LOCAL statement_timeout under active deadline"
        assert db.rollback_calls == 1

    # 2. Expired deadline fails immediately on all 4 helpers without invoking query handlers.
    async def _fail_if_called(sql, _params):
        raise AssertionError(f"unexpected query after deadline expiry: {sql}")

    for call_coro in (
        lambda s: full_range_live.read_older_live(s, [401], before=now),
        lambda s: full_range_live.OlderLive(
            ids=[401],
            before=now,
            thinned=True,
            oldest=now - timedelta(days=10),
        ).admit(s, [(401, now - timedelta(days=5), now - timedelta(days=4))], lambda rows: rows),
        lambda s: kalshi_archive_reader.load_archive_history(
            s, market, [401], since=now - timedelta(days=30), full_range=False
        ),
        lambda s: observed_span_steps.load_observed_spans(
            s, [401], now - timedelta(days=1), now
        ),
    ):
        db_expired = _NestedFakePGSession(_fail_if_called)
        token = chart_budget.CURRENT_CHART_DEADLINE.set(chart_budget.new_chart_deadline(0))
        try:
            with pytest.raises(chart_budget.ChartBudgetExceeded):
                await call_coro(db_expired)
        finally:
            chart_budget.CURRENT_CHART_DEADLINE.reset(token)
        assert db_expired.executed_sql == []

    # 3. Without CURRENT_CHART_DEADLINE, helpers do not issue SET LOCAL and preserve fallback behavior.
    assert chart_budget.CURRENT_CHART_DEADLINE.get() is None
    db_arch_none = _NestedFakePGSession(_cancel_handler)
    arch = await kalshi_archive_reader.load_archive_history(
        db_arch_none, market, [401], since=now - timedelta(days=30), full_range=False
    )
    assert arch.state == "unavailable"
    assert db_arch_none.timeouts_ms == []

    db_span_none = _NestedFakePGSession(_cancel_handler)
    assert await observed_span_steps.load_observed_spans(db_span_none, [401], now - timedelta(days=1), now) == {}
    assert db_span_none.timeouts_ms == []

    async def _ok_older_handler(_sql, _params):
        return _BudgetResult(rows=[])

    db_live_none = _NestedFakePGSession(_ok_older_handler)
    older = await full_range_live.read_older_live(db_live_none, [401], before=now)
    assert older.rows == []
    assert db_live_none.timeouts_ms == []

    # 4. safe_rollback logs & swallows broken rollback without raising.
    class _BrokenRollback:
        async def rollback(self):
            raise RuntimeError("rollback boom")

    await chart_budget.safe_rollback(_BrokenRollback())  # type: ignore[arg-type]
