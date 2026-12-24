"""Tests for the #14002 single-outcome futures history slow timing log."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.routes import futures as futures_route
from app.utils import futures_single_outcome_history as so_hist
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

    def scalars(self):
        return self


def _outcome(oid: int, name: str, prob: float) -> SimpleNamespace:
    return SimpleNamespace(
        id=oid,
        name=name,
        external_id=f"ext-{oid}",
        current_probability=prob,
        current_yes_bid=prob,
        current_yes_ask=prob,
        opening_probability=prob,
        volume_24h=100.0,
        last_updated=datetime.now(UTC),
        price_changed_at=datetime.now(UTC),
        resolution_source=None,
        is_winner=None,
        outcome_metadata=None,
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


def _market(outcomes: list[SimpleNamespace]) -> SimpleNamespace:
    return SimpleNamespace(
        id=23502,
        name="MLS Cup Champion",
        source="kalshi",
        external_id="KXMLS-26",
        status="open",
        settled_at=None,
        mutually_exclusive=True,
        market_metadata={},
        sport_id=1,
        outcomes=outcomes,
    )


def _snap_tuple(oid: int, captured_at: datetime, prob: float, *, is_target: bool | None = None):
    base = (
        oid * 10000 + int(captured_at.timestamp()) % 10000,
        oid,
        "kalshi",
        prob,
        captured_at,
        prob,
        prob,
        prob,
    )
    if is_target is None:
        return base
    return (*base, is_target)


@pytest.mark.asyncio
async def test_fetch_single_outcome_window_snapshots_populates_dense_and_sparse_timings():
    base = datetime.now(UTC) - timedelta(hours=5)  # seen today, so one question finds the newest
    sparse_ts = [(base + timedelta(hours=i),) for i in range(3)]
    sparse_rows = [_snap_tuple(1, base + timedelta(hours=i), 0.3) for i in range(3)]

    sparse_db = AsyncMock()
    sparse_db.execute = AsyncMock(
        side_effect=[
            _FakeResult(rows=sparse_ts),
            _FakeResult(scalar=base + timedelta(hours=2)),
            _FakeResult(rows=sparse_rows),
        ]
    )
    sparse_timings: dict[str, int] = {}
    rows, kept = await so_hist.fetch_single_outcome_window_snapshots(
        sparse_db,
        target_outcome_id=1,
        all_outcome_ids=[1, 2],
        cutoff=base,
        hours=4320,
        timings=sparse_timings,
    )
    assert len(rows) == 3
    assert len(kept) == 3
    assert sparse_timings["mode_dense"] == 0
    assert sparse_timings["instants_rows"] == 3
    assert sparse_timings["dense_rows"] == 0
    assert sparse_timings["field_rows"] == 3
    for key in ("instants_ms", "max_field_ts_ms", "dense_ms", "field_ms"):
        assert isinstance(sparse_timings[key], int)

    dense_instants = [(base + timedelta(minutes=15 * i),) for i in range(365)]
    dense_rows = [_snap_tuple(1, base + timedelta(hours=i), 0.35, is_target=True) for i in range(4)]
    dense_db = AsyncMock()
    dense_db.execute = AsyncMock(
        side_effect=[
            _FakeResult(rows=dense_instants),
            _FakeResult(rows=dense_rows),
        ]
    )
    dense_timings: dict[str, int] = {}
    rows2, kept2 = await so_hist.fetch_single_outcome_window_snapshots(
        dense_db,
        target_outcome_id=1,
        all_outcome_ids=[1, 2],
        cutoff=base,
        hours=4320,
        timings=dense_timings,
    )
    assert len(rows2) == 4
    assert len(kept2) == 4
    assert dense_db.execute.await_count == 2
    assert dense_timings["mode_dense"] == 1
    assert dense_timings["instants_rows"] == 365
    assert dense_timings["dense_rows"] == 4
    assert dense_timings["field_rows"] == 4
    for key in ("instants_ms", "dense_ms", "field_ms"):
        assert isinstance(dense_timings[key], int)


@pytest.mark.asyncio
async def test_single_outcome_slow_log_emits_only_above_threshold_with_identical_payload(caplog):
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    outcomes = [_outcome(1, "Team A", 0.55), _outcome(2, "Team B", 0.45)]
    market = _market(outcomes)
    field_rows = [
        _snapshot(1, now - timedelta(hours=12), 0.55),
        _snapshot(2, now - timedelta(hours=12), 0.45),
        _snapshot(1, now - timedelta(hours=6), 0.58),
        _snapshot(2, now - timedelta(hours=6), 0.42),
    ]
    target_ts = {now - timedelta(hours=12), now - timedelta(hours=6)}

    async def _fake_fetch(
        db,
        *,
        target_outcome_id,
        all_outcome_ids,
        cutoff,
        hours,
        mutually_exclusive=True,
        timings=None,
        omit_over_sum_cap=False,
    ):
        if timings is not None:
            timings.update(
                {
                    "mode_dense": 1,
                    "instants_ms": 120,
                    "instants_rows": 900,
                    "dense_ms": 1400,
                    "dense_rows": 350,
                    "field_ms": 11200,
                    "field_rows": 8400,
                }
            )
        return field_rows, target_ts

    def _run_case(tick_step: float):
        db = AsyncMock()
        db.execute = AsyncMock(return_value=_FakeResult(scalar=market))
        ticks = iter([i * tick_step for i in range(1, 200)])
        return db, ticks, futures_route._GenericVenueHistory()

    empty_archive = ArchiveHistory()

    async def _invoke(tick_step: float):
        db, ticks, venue = _run_case(tick_step)
        with (
            patch.object(futures_route, "perf_counter", side_effect=lambda: next(ticks)),
            patch.object(futures_route, "_session_is_postgres", return_value=True),
            patch.object(futures_route, "_fetch_single_outcome_window_snapshots", side_effect=_fake_fetch),
            patch.object(futures_route, "grammy_nominee_fields", new=AsyncMock(return_value={})),
            patch.object(futures_route, "_withheld_price_outcome_ids", new=AsyncMock(return_value=set())),
            patch.object(futures_route, "out_legs_by_market", new=AsyncMock(return_value={})),
            patch.object(futures_route, "_load_generic_venue_history", new=AsyncMock(return_value=venue)),
            patch.object(futures_route, "load_archive_history", new=AsyncMock(return_value=empty_archive)),
            patch.object(futures_route, "_consider_generic_history_fill", new=AsyncMock(return_value=None)),
            patch.object(futures_route, "_game_container_leg_sides", new=AsyncMock(return_value={})),
            patch.object(futures_route, "add_history_steps", new=AsyncMock(return_value=None)),
        ):
            return await futures_route.get_futures_history(
                market_id=23502,
                outcome_id=1,
                hours=4320,
                db=db,
            )

    with caplog.at_level(logging.WARNING, logger="app.routes.futures"):
        fast_payload = await _invoke(0.01)
    assert not [r for r in caplog.records if "futures_history_single_outcome slow" in r.message]

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="app.routes.futures"):
        slow_payload = await _invoke(0.30)

    slow_records = [r for r in caplog.records if "futures_history_single_outcome slow" in r.message]
    assert len(slow_records) == 1
    msg = slow_records[0].message
    for needle in (
        "market_id=23502",
        "outcome_id=1",
        "mode_dense=1",
        "instants_ms=120",
        "instants_rows=900",
        "dense_ms=1400",
        "dense_rows=350",
        "field_ms=11200",
        "field_rows=8400",
        "carry_ms=",
        "devig_ms=",
        "build_ms=",
        "python_ms=",
        "total_ms=",
        "points=",
    ):
        assert needle in msg

    assert fast_payload["outcomes"] == slow_payload["outcomes"]
    assert fast_payload["total_data_points"] == slow_payload["total_data_points"]


@pytest.mark.asyncio
async def test_single_outcome_slow_log_includes_extended_window_timings(caplog):
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    outcomes = [_outcome(1, "Team A", 0.55), _outcome(2, "Team B", 0.45)]
    market = _market(outcomes)
    sparse_rows = [
        _snapshot(1, now - timedelta(hours=12), 0.55),
        _snapshot(2, now - timedelta(hours=12), 0.45),
    ]
    ext_rows = [
        _snapshot(1, now - timedelta(hours=1000 + i), 0.50 + 0.01 * (i % 5))
        for i in range(12)
    ] + [
        _snapshot(2, now - timedelta(hours=1000 + i), 0.50 - 0.01 * (i % 5))
        for i in range(12)
    ]

    calls = {"n": 0}

    async def _fake_fetch(
        db,
        *,
        target_outcome_id,
        all_outcome_ids,
        cutoff,
        hours,
        mutually_exclusive=True,
        timings=None,
        omit_over_sum_cap=False,
    ):
        calls["n"] += 1
        if calls["n"] == 1:
            if timings is not None:
                timings.update(
                    {
                        "mode_dense": 0,
                        "instants_ms": 40,
                        "instants_rows": 1,
                        "max_field_ts_ms": 20,
                        "dense_ms": 0,
                        "dense_rows": 0,
                        "field_ms": 110,
                        "field_rows": 2,
                    }
                )
            return sparse_rows, {now - timedelta(hours=12)}
        if timings is not None:
            timings.update(
                {
                    "mode_dense": 1,
                    "instants_ms": 95,
                    "instants_rows": 420,
                    "dense_ms": 1100,
                    "dense_rows": 180,
                    "field_ms": 8400,
                    "field_rows": 4300,
                }
            )
        return ext_rows, {r.captured_at for r in ext_rows if r.outcome_id == target_outcome_id}

    db = AsyncMock()
    db.execute = AsyncMock(return_value=_FakeResult(scalar=market))
    ticks = iter([i * 0.30 for i in range(1, 200)])

    with (
        caplog.at_level(logging.WARNING, logger="app.routes.futures"),
        patch.object(futures_route, "perf_counter", side_effect=lambda: next(ticks)),
        patch.object(futures_route, "_session_is_postgres", return_value=True),
        patch.object(futures_route, "_fetch_single_outcome_window_snapshots", side_effect=_fake_fetch),
        patch.object(futures_route, "grammy_nominee_fields", new=AsyncMock(return_value={})),
        patch.object(futures_route, "_withheld_price_outcome_ids", new=AsyncMock(return_value=set())),
        patch.object(futures_route, "out_legs_by_market", new=AsyncMock(return_value={})),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            new=AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "load_archive_history", new=AsyncMock(return_value=ArchiveHistory())),
        patch.object(futures_route, "_consider_generic_history_fill", new=AsyncMock(return_value=None)),
        patch.object(futures_route, "_game_container_leg_sides", new=AsyncMock(return_value={})),
        patch.object(futures_route, "add_history_steps", new=AsyncMock(return_value=None)),
    ):
        payload = await futures_route.get_futures_history(
            market_id=23502,
            outcome_id=1,
            hours=720,
            db=db,
        )

    assert payload["auto_extended"] is True
    slow_records = [r for r in caplog.records if "futures_history_single_outcome slow" in r.message]
    assert len(slow_records) == 1
    msg = slow_records[0].message
    for needle in (
        "ext_mode_dense=1",
        "ext_instants_ms=95",
        "ext_instants_rows=420",
        "ext_dense_ms=1100",
        "ext_dense_rows=180",
        "ext_field_ms=8400",
        "ext_field_rows=4300",
    ):
        assert needle in msg


@pytest.mark.asyncio
async def test_single_outcome_slow_log_emits_from_finally_when_query_fails(caplog):
    outcomes = [_outcome(1, "Team A", 0.55), _outcome(2, "Team B", 0.45)]
    market = _market(outcomes)
    base = datetime(2026, 11, 1, tzinfo=UTC)
    dense_instants = [(base + timedelta(minutes=15 * i),) for i in range(365)]

    calls = {"n": 0}

    async def _db_execute(_stmt, _params=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return _FakeResult(scalar=market)
        if calls["n"] == 2:
            return _FakeResult(rows=dense_instants)
        raise RuntimeError("canceling statement due to statement timeout")

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=_db_execute)
    ticks = iter(i * 0.5 for i in range(100))

    with (
        caplog.at_level(logging.WARNING, logger="app.routes.futures"),
        patch.object(futures_route, "perf_counter", side_effect=lambda: next(ticks)),
        patch.object(so_hist, "perf_counter", side_effect=lambda: next(ticks)),
        patch.object(futures_route, "_session_is_postgres", return_value=True),
        patch.object(futures_route, "grammy_nominee_fields", new=AsyncMock(return_value={})),
        patch.object(futures_route, "_withheld_price_outcome_ids", new=AsyncMock(return_value=set())),
    ):
        with pytest.raises(RuntimeError, match="statement timeout"):
            await futures_route.get_futures_history(
                market_id=23502,
                outcome_id=1,
                hours=4320,
                db=db,
            )

    slow_records = [r for r in caplog.records if "futures_history_single_outcome slow" in r.message]
    assert len(slow_records) == 1
    msg = slow_records[0].message
    assert "market_id=23502" in msg
    assert "outcome_id=1" in msg
    assert "mode_dense=1" in msg
    assert "instants_rows=365" in msg
    assert "field_ms=" in msg
    assert "error=RuntimeError" in msg


@pytest.mark.asyncio
async def test_non_exclusive_single_outcome_skips_sibling_scan():
    base = datetime.now(UTC) - timedelta(hours=20)  # seen today, so one question finds the newest
    dense_instants = [(base + timedelta(minutes=15 * i),) for i in range(365)]
    target_rows = [_snap_tuple(1, base + timedelta(hours=i), 0.25, is_target=True) for i in range(3)]
    sibling_tail = [_snap_tuple(2, base + timedelta(hours=10), 0.15)]

    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _FakeResult(rows=dense_instants),
            _FakeResult(scalar=base + timedelta(hours=10)),
            _FakeResult(rows=target_rows),
            _FakeResult(rows=sibling_tail),
        ]
    )
    rows, kept = await so_hist.fetch_single_outcome_window_snapshots(
        db,
        target_outcome_id=1,
        all_outcome_ids=[1, 2, 3],
        cutoff=base,
        hours=4320,
        mutually_exclusive=False,
    )
    assert len(rows) == 4
    assert base + timedelta(hours=10) in kept
    series_call = db.execute.await_args_list[2]
    assert series_call.args[1]["target_oid"] == 1
    assert "all_oids" not in series_call.args[1]


@pytest.mark.asyncio
async def test_route_forwards_mutually_exclusive_false_on_initial_and_extend():
    base = datetime.now(UTC) - timedelta(days=5)
    outcomes = [_outcome(1, "Team A", 0.55), _outcome(2, "Team B", 0.35)]
    market = _market(outcomes)
    market.mutually_exclusive = False
    ext_snaps = [
        _snapshot(1, base + timedelta(hours=i), 0.55 if i % 2 == 0 else 0.50)
        for i in range(6)
    ]

    recorded: list[bool | None] = []

    async def _fake_fetch(_db, **kwargs):
        recorded.append(kwargs.get("mutually_exclusive"))
        batch = ext_snaps[:1] if len(recorded) == 1 else ext_snaps
        return batch, {s.captured_at for s in batch}

    db = AsyncMock()
    db.execute = AsyncMock(return_value=_FakeResult(scalar=market))

    with (
        patch.object(futures_route, "_session_is_postgres", return_value=True),
        patch.object(
            futures_route,
            "_fetch_single_outcome_window_snapshots",
            side_effect=_fake_fetch,
        ),
        patch.object(futures_route, "grammy_nominee_fields", new=AsyncMock(return_value={})),
        patch.object(futures_route, "_withheld_price_outcome_ids", new=AsyncMock(return_value=set())),
        patch.object(futures_route, "out_legs_by_market", new=AsyncMock(return_value={})),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            new=AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "load_archive_history", new=AsyncMock(return_value=ArchiveHistory())),
        patch.object(futures_route, "_consider_generic_history_fill", new=AsyncMock(return_value=None)),
        patch.object(futures_route, "_game_container_leg_sides", new=AsyncMock(return_value={})),
        patch.object(futures_route, "add_history_steps", new=AsyncMock(return_value=None)),
    ):
        payload = await futures_route.get_futures_history(
            market_id=23502,
            outcome_id=1,
            hours=720,
            db=db,
        )

    assert payload["auto_extended"] is True
    assert recorded == [False, False]

