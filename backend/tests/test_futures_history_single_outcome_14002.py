"""Guard tests for single-outcome futures history slicing (#14002)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.dialects import postgresql

from app.routes import futures as futures_route
from app.utils.futures_history_basis import single_outcome_consensus_by_time
from app.utils.kalshi_archive_reader import ArchiveHistory


def _outcome(oid: int, market_id: int, prob: float = 0.1) -> SimpleNamespace:
    return SimpleNamespace(
        id=oid,
        market_id=market_id,
        external_id=f"ext-{oid}",
        name=f"Team {oid}",
        current_probability=prob,
        probability=prob,
        resolution_source=None,
        is_winner=None,
        current_yes_bid=None,
        current_yes_ask=None,
        last_updated=datetime(2026, 11, 29, 23, 0, tzinfo=timezone.utc),
        price_changed_at=None,
    )


def _large_market(market_id: int = 3, count: int = 50) -> SimpleNamespace:
    outcomes = [_outcome(100 + i, market_id, prob=round(1.0 / count, 4)) for i in range(count)]
    return SimpleNamespace(
        id=market_id,
        name="NCAAB Championship Winner",
        source="odds_api",
        status="open",
        mutually_exclusive=True,
        outcomes=outcomes,
        market_metadata=None,
        settled_at=None,
        group_id=None,
        category="basketball",
    )


def _snapshot(
    sid: int,
    outcome_id: int,
    captured_at: datetime,
    prob: float,
    bookmaker: str = "draftkings",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=sid,
        outcome_id=outcome_id,
        bookmaker=bookmaker,
        probability=prob,
        captured_at=captured_at,
        yes_bid=None,
        yes_ask=None,
        last_price=None,
    )


class _Result:
    def __init__(self, *, scalar=None, rows=()):
        self._scalar = scalar
        self._rows = list(rows)

    def scalar_one_or_none(self):
        return self._scalar

    def scalars(self):
        return SimpleNamespace(all=lambda: list(self._rows))

    def all(self):
        return list(self._rows)


class _RecordingSession:
    def __init__(self, market, snapshot_batches):
        self._market = market
        self._batches = list(snapshot_batches)
        self.compiled_snapshot_sqls: list[str] = []
        self._snap_calls = 0

    async def execute(self, stmt):
        sql = str(
            stmt.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            )
        )
        if "FROM futures_markets" in sql:
            return _Result(scalar=self._market)
        if "FROM futures_odds_snapshots" in sql:
            self.compiled_snapshot_sqls.append(sql)
            idx = min(self._snap_calls, len(self._batches) - 1)
            self._snap_calls += 1
            return _Result(rows=self._batches[idx] if self._batches else [])
        return _Result(rows=[])


@pytest.mark.asyncio
async def test_large_market_single_outcome_skips_siblings_and_full_field_helpers():
    market = _large_market(market_id=3, count=50)
    target_id = market.outcomes[0].id
    sibling_id = market.outcomes[1].id
    now = datetime.now(timezone.utc)
    # Seed 12 timestamps with enough points to avoid extend tiers (plus sibling rows if a buggy
    # mock returns everything — production SQL filters them out cleanly).
    rows = []
    for i in range(12):
        ts = now - timedelta(hours=i + 1)
        rows.append(_snapshot(i * 2 + 1, target_id, ts, 0.20, "draftkings"))
        rows.append(_snapshot(i * 2 + 2, target_id, ts, 0.24, "fanduel"))
        rows.append(_snapshot(1000 + i, sibling_id, ts, 0.78, "draftkings"))

    db = _RecordingSession(market, [rows])
    withheld_spy = AsyncMock(side_effect=AssertionError("must not call _withheld_price_outcome_ids"))
    archive_spy = AsyncMock(return_value=ArchiveHistory())
    venue_spy = AsyncMock(return_value=futures_route._GenericVenueHistory())

    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", withheld_spy),
        patch.object(futures_route, "load_archive_history", archive_spy),
        patch.object(futures_route, "_load_generic_venue_history", venue_spy),
        patch.object(futures_route, "add_history_steps", AsyncMock()),
    ):
        payload = await futures_route.get_futures_history(
            3, outcome_id=target_id, hours=4320, top_n=10, champion=None, db=db
        )

    assert withheld_spy.await_count == 0
    assert len(db.compiled_snapshot_sqls) == 1
    snap_sql = db.compiled_snapshot_sqls[0]
    assert f"futures_odds_snapshots.outcome_id = {target_id}" in snap_sql
    assert "JOIN futures_outcomes" not in snap_sql

    assert archive_spy.await_count == 1
    assert archive_spy.await_args.args[2] == [target_id]

    assert venue_spy.await_count == 1
    assert venue_spy.await_args.kwargs.get("outcome_id_filter") == target_id

    assert len(payload["outcomes"]) == 1
    out = payload["outcomes"][0]
    assert out["outcome_id"] == target_id
    assert len(out["history"]) == 12
    # Must stay on ~0.22 consensus, never normalized up to 1.0.
    assert all(pt["probability"] == pytest.approx(0.22) for pt in out["history"])


@pytest.mark.asyncio
async def test_unknown_outcome_id_issues_zero_snapshot_queries():
    market = _large_market(market_id=181, count=53)
    db = _RecordingSession(market, [[]])

    with (
        patch.object(
            futures_route,
            "_withheld_price_outcome_ids",
            AsyncMock(side_effect=AssertionError("must not screen siblings")),
        ),
        patch.object(futures_route, "add_history_steps", AsyncMock()),
    ):
        payload = await futures_route.get_futures_history(
            181, outcome_id=999999999, hours=4320, top_n=10, champion=None, db=db
        )

    assert db.compiled_snapshot_sqls == []
    assert payload["outcomes"] == []
    assert payload["total_data_points"] == 0


@pytest.mark.asyncio
async def test_auto_extend_single_outcome_also_scopes_to_target_outcome():
    market = _large_market(market_id=23502, count=29)
    target_id = market.outcomes[0].id
    now = datetime.now(timezone.utc)
    older_rows = [
        _snapshot(i + 1, target_id, now - timedelta(hours=300 + i), 0.31, "kalshi")
        for i in range(12)
    ]
    db = _RecordingSession(market, [[], older_rows])

    with (
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "add_history_steps", AsyncMock()),
    ):
        payload = await futures_route.get_futures_history(
            23502, outcome_id=target_id, hours=24, top_n=10, champion=None, db=db
        )

    assert len(db.compiled_snapshot_sqls) >= 2
    for snap_sql in db.compiled_snapshot_sqls:
        assert f"futures_odds_snapshots.outcome_id = {target_id}" in snap_sql
        assert "JOIN futures_outcomes" not in snap_sql
    assert payload.get("auto_extended") is True
    assert len(payload["outcomes"]) == 1
    assert len(payload["outcomes"][0]["history"]) == 12


@pytest.mark.asyncio
async def test_239_outcome_guard_siblings_unread_and_large_history_fast():
    market = _large_market(market_id=3, count=239)
    target_id = market.outcomes[0].id
    sibling_ids = [o.id for o in market.outcomes[1:]]
    now = datetime.now(timezone.utc)

    # 2,500 timestamps × 2 sportsbooks = 5,000 target snapshots.
    rows = []
    for idx in range(2500):
        ts = now - timedelta(hours=1 + idx * 0.5)
        rows.append(_snapshot(idx * 2 + 1, target_id, ts, 0.32, "draftkings"))
        rows.append(_snapshot(idx * 2 + 2, target_id, ts, 0.36, "fanduel"))

    db_single = _RecordingSession(market, [rows])
    with (
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "add_history_steps", AsyncMock()),
        patch.object(futures_route, "out_legs_by_market", AsyncMock(return_value={})),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
    ):
        t0 = perf_counter()
        payload = await futures_route.get_futures_history(
            3, outcome_id=target_id, hours=4320, top_n=10, champion=None, db=db_single
        )
        elapsed = perf_counter() - t0

    assert len(db_single.compiled_snapshot_sqls) == 1
    snap_sql = db_single.compiled_snapshot_sqls[0]
    assert f"futures_odds_snapshots.outcome_id = {target_id}" in snap_sql
    assert "JOIN futures_outcomes" not in snap_sql
    assert "american_odds" not in snap_sql
    for sib_id in sibling_ids[:10]:
        assert f"= {sib_id}" not in snap_sql

    assert len(payload["outcomes"]) == 1
    hist = payload["outcomes"][0]["history"]
    assert len(hist) == 2500
    assert hist[0]["probability"] == pytest.approx(0.34)
    assert elapsed < 1.0, f"single-outcome 239-outcome query took {elapsed:.3f}s"

    # Control: full-field call (outcome_id=None) still reads via futures_outcomes join.
    db_full = _RecordingSession(market, [rows])
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "add_history_steps", AsyncMock()),
        patch.object(futures_route, "out_legs_by_market", AsyncMock(return_value={})),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
    ):
        await futures_route.get_futures_history(
            3, outcome_id=None, hours=4320, top_n=10, champion=None, db=db_full
        )

    assert len(db_full.compiled_snapshot_sqls) == 1
    full_sql = db_full.compiled_snapshot_sqls[0]
    assert "JOIN futures_outcomes" in full_sql
    assert f"futures_odds_snapshots.outcome_id = {target_id}" not in full_sql


def test_single_outcome_consensus_by_time_carry_forward_and_scale():
    t1 = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 11, 1, 13, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 11, 1, 14, 0, tzinfo=timezone.utc)
    raw = {
        t1: {"draftkings": {64: 0.20}, "fanduel": {64: 0.30}},
        # At t2 draftkings did not publish a quote (carry_forward_quotes only completes
        # books that quoted at t2), fanduel moved to 0.40, and an invalid zero vigged
        # quote from betmgm is ignored rather than dragging down.
        t2: {"fanduel": {64: 0.40}, "betmgm": {64: 0.0}},
        t3: {"draftkings": {64: 0.22}, "fanduel": {64: 0.38}},
    }
    series = single_outcome_consensus_by_time(raw, 64, mutually_exclusive=True)
    assert series[t1][64] == pytest.approx(0.25)
    assert series[t2][64] == pytest.approx(0.40)
    assert series[t3][64] == pytest.approx(0.30)

    # Single outcome is never divided by itself to 1.0 even with one bookmaker.
    kalshi_only = {t1: {"kalshi": {383330: 0.325}}}
    k_series = single_outcome_consensus_by_time(kalshi_only, 383330, mutually_exclusive=True)
    assert k_series[t1][383330] == pytest.approx(0.325)
