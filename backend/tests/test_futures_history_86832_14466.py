"""Regression tests for #14466 P1 (market 86832 NFL Super Bowl Winner full history)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.utils import futures_page_cache as fpc
from app.utils.folded_futures_snapshots import expand_folded_snapshot_rows
from app.utils.futures_chart_budget import ChartBudgetExceeded
from app.utils.futures_history_basis import carry_forward_quotes, devigged_consensus_by_time


def _snapshot(
    sid: int,
    oid: int,
    bookmaker: str,
    prob: float,
    captured_at: datetime,
    valid_until: datetime | None = None,
    reading_count: int = 1,
):
    return SimpleNamespace(
        id=sid,
        outcome_id=oid,
        bookmaker=bookmaker,
        probability=prob,
        captured_at=captured_at,
        valid_until=valid_until,
        reading_count=reading_count,
        american_odds=None,
        yes_bid=None,
        yes_ask=None,
        last_price=None,
    )


def test_aligned_grid_expansion_collapses_staggered_streams_and_preserves_exact_endpoints():
    base = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
    # Book A moved at 10:07:13 and stayed flat for 5h10m; Book B moved at 10:19:41 and stayed flat 5h10m.
    start_a = base + timedelta(minutes=7, seconds=13)
    end_a = start_a + timedelta(hours=5, minutes=10)
    start_b = base + timedelta(minutes=19, seconds=41)
    end_b = start_b + timedelta(hours=5, minutes=10)

    rows = [
        _snapshot(1, 101, "draftkings", 0.22, start_a, valid_until=end_a, reading_count=200),
        _snapshot(2, 101, "fanduel", 0.24, start_b, valid_until=end_b, reading_count=200),
        _snapshot(3, 102, "draftkings", 0.78, start_a, valid_until=end_a, reading_count=200),
        _snapshot(4, 102, "fanduel", 0.76, start_b, valid_until=end_b, reading_count=200),
    ]

    unaligned = expand_folded_snapshot_rows(
        rows, cutoff=base, upper_bound=base + timedelta(hours=6), max_points_per_run=2160
    )
    aligned = expand_folded_snapshot_rows(
        rows,
        cutoff=base,
        upper_bound=base + timedelta(hours=6),
        step_floor_seconds=3600,
        max_points_per_run=2160,
        align_interior_to_grid=True,
    )

    unaligned_ts = {r.captured_at for r in unaligned}
    aligned_ts = {r.captured_at for r in aligned}
    assert len(aligned_ts) < len(unaligned_ts) // 10

    dk_ts = sorted(r.captured_at for r in aligned if r.outcome_id == 101 and r.bookmaker == "draftkings")
    fd_ts = sorted(r.captured_at for r in aligned if r.outcome_id == 101 and r.bookmaker == "fanduel")
    # Every move start and flat-run end is preserved to the exact second.
    assert dk_ts[0] == start_a and dk_ts[-1] == end_a
    assert fd_ts[0] == start_b and fd_ts[-1] == end_b
    # Interior synthetic points sit on shared UTC hour boundaries.
    dk_interior = dk_ts[1:-1]
    fd_interior = fd_ts[1:-1]
    assert dk_interior == [base + timedelta(hours=h) for h in range(1, 6)]
    assert fd_interior == [base + timedelta(hours=h) for h in range(1, 6)]


def test_aligned_grid_expansion_never_inflates_rc2_or_rc3_sparse_gaps():
    gap_start = datetime(2026, 10, 29, 10, 0, tzinfo=timezone.utc)
    gap_end = gap_start + timedelta(days=30)
    upper = gap_end + timedelta(days=5)

    rc2_row = _snapshot(10, 201, "kalshi", 0.35, gap_start, valid_until=gap_end, reading_count=2)
    rc2_points = expand_folded_snapshot_rows(
        [rc2_row],
        cutoff=gap_start - timedelta(days=1),
        upper_bound=upper,
        step_floor_seconds=3600,
        max_points_per_run=2160,
        align_interior_to_grid=True,
    )
    assert [r.captured_at for r in rc2_points] == [gap_start, gap_end]

    rc3_row = _snapshot(11, 202, "kalshi", 0.45, gap_start, valid_until=gap_end, reading_count=3)
    rc3_points = expand_folded_snapshot_rows(
        [rc3_row],
        cutoff=gap_start - timedelta(days=1),
        upper_bound=upper,
        step_floor_seconds=3600,
        max_points_per_run=2160,
        align_interior_to_grid=True,
    )
    assert rc3_points[0].captured_at == gap_start
    assert rc3_points[-1].captured_at == gap_end
    assert len(rc3_points) <= 3


def test_carry_and_devig_enforce_budget_deadline_without_full_scan():
    t0 = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    raw = {}
    for i in range(600):
        raw[t0 + timedelta(hours=i)] = {"kalshi": {1: 0.4 + (i % 5) * 0.01, 2: 0.6 - (i % 5) * 0.01}}

    expired_deadline = 0.0
    with pytest.raises(ChartBudgetExceeded):
        carry_forward_quotes(raw, deadline=expired_deadline)
    with pytest.raises(ChartBudgetExceeded):
        devigged_consensus_by_time(raw, mutually_exclusive=True, field_complete=True, deadline=expired_deadline)


def test_aligned_grid_preserves_consensus_at_every_move_and_run_end():
    base = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
    # Book A moves at 10:07:13 (holds until 15:17:13) then moves at 15:18:05 (holds until 19:22:05).
    # Book B moves at 10:19:41 (holds until 16:05:41) then moves at 16:06:12 (holds until 20:11:12).
    a1_s = base + timedelta(minutes=7, seconds=13)
    a1_e = base + timedelta(hours=5, minutes=17, seconds=13)
    a2_s = base + timedelta(hours=5, minutes=18, seconds=5)
    a2_e = base + timedelta(hours=9, minutes=22, seconds=5)

    b1_s = base + timedelta(minutes=19, seconds=41)
    b1_e = base + timedelta(hours=6, minutes=5, seconds=41)
    b2_s = base + timedelta(hours=6, minutes=6, seconds=12)
    b2_e = base + timedelta(hours=10, minutes=11, seconds=12)

    rows = [
        _snapshot(1, 101, "draftkings", 0.22, a1_s, valid_until=a1_e, reading_count=200),
        _snapshot(2, 102, "draftkings", 0.78, a1_s, valid_until=a1_e, reading_count=200),
        _snapshot(3, 101, "draftkings", 0.30, a2_s, valid_until=a2_e, reading_count=180),
        _snapshot(4, 102, "draftkings", 0.70, a2_s, valid_until=a2_e, reading_count=180),
        _snapshot(5, 101, "fanduel", 0.24, b1_s, valid_until=b1_e, reading_count=200),
        _snapshot(6, 102, "fanduel", 0.76, b1_s, valid_until=b1_e, reading_count=200),
        _snapshot(7, 101, "fanduel", 0.34, b2_s, valid_until=b2_e, reading_count=180),
        _snapshot(8, 102, "fanduel", 0.66, b2_s, valid_until=b2_e, reading_count=180),
    ]

    cutoff = base
    upper = base + timedelta(hours=12)
    unaligned = expand_folded_snapshot_rows(
        rows, cutoff=cutoff, upper_bound=upper, max_points_per_run=2160
    )
    aligned = expand_folded_snapshot_rows(
        rows,
        cutoff=cutoff,
        upper_bound=upper,
        step_floor_seconds=3600,
        max_points_per_run=2160,
        align_interior_to_grid=True,
    )

    def _to_quotes(expanded_rows):
        quotes: dict[datetime, dict[str, dict[int, float]]] = {}
        for r in expanded_rows:
            quotes.setdefault(r.captured_at, {}).setdefault(r.bookmaker, {})[r.outcome_id] = float(
                r.probability
            )
        return quotes

    unaligned_cons = devigged_consensus_by_time(
        carry_forward_quotes(_to_quotes(unaligned)),
        mutually_exclusive=True,
        field_complete=True,
    )
    aligned_cons = devigged_consensus_by_time(
        carry_forward_quotes(_to_quotes(aligned)),
        mutually_exclusive=True,
        field_complete=True,
    )

    critical_instants = [a1_s, a1_e, a2_s, a2_e, b1_s, b1_e, b2_s, b2_e]
    for ts in critical_instants:
        assert ts in unaligned_cons
        assert ts in aligned_cons
        assert set(aligned_cons[ts].keys()) == set(unaligned_cons[ts].keys())
        for oid in unaligned_cons[ts]:
            assert aligned_cons[ts][oid] == pytest.approx(unaligned_cons[ts][oid], abs=1e-12)


@pytest.mark.anyio
async def test_page_cache_compresses_large_history_serves_stale_and_serializes_market(monkeypatch):
    fpc._reset_for_tests()
    clock = {"now": 2000.0}
    monkeypatch.setattr(fpc.time, "monotonic", lambda: clock["now"])

    # 1. Compressed large payload (> 2 MiB raw, < 2 MiB compressed) round-trips cleanly.
    big_key = fpc.history_key(86832, None, 168, 10, None, "full")
    big_body = (b'{"outcomes":[{"history":[' + b'{"t":"2026-01-01T00:00:00Z","p":0.1},' * 70_000 + b"{}]}]}")
    assert len(big_body) > fpc.MAX_ENTRY_BYTES
    fpc.write(big_key, big_body, 60.0, now=clock["now"], allow_stale=True)
    assert fpc.read(big_key, now=clock["now"] + 10.0) == big_body
    assert 0 < fpc.total_bytes() < fpc.MAX_ENTRY_BYTES

    # 2. Past TTL on long-range keys (allow_stale=True), a 504 falls back to stale-fallback.
    clock["now"] = 2070.0
    assert fpc.read(big_key, now=clock["now"]) is None

    async def _slow_timeout():
        raise HTTPException(status_code=504, detail="Chart history timed out")

    resp = await fpc.serve_cached_or_build(
        key=big_key,
        fresh=False,
        build=_slow_timeout,
        ttl_for=fpc.history_ttl,
        market_lock_key=("history_market", 86832),
        allow_stale=True,
    )
    assert resp.status_code == 200
    assert resp.headers["X-Feed-Cache"] == "stale-fallback"
    assert resp.body == big_body

    # Short windows (allow_stale=False) never retain a stale copy and keep returning 504.
    short_key = fpc.history_key(86832, None, 24, 10, None, None)

    async def _short_ok():
        return {"market_id": 86832, "hours": 24, "outcomes": [{"history": [{"t": "2026-01-01T00:00:00Z", "p": 0.2}]}]}

    short_resp = await fpc.serve_cached_or_build(
        key=short_key,
        fresh=False,
        build=_short_ok,
        ttl_for=fpc.history_ttl,
        allow_stale=False,
    )
    assert short_resp.status_code == 200
    assert fpc.read_stale(short_key, now=clock["now"]) is None
    clock["now"] += 70.0
    assert fpc.read(short_key, now=clock["now"]) is None
    assert fpc.read_stale(short_key, now=clock["now"]) is None
    with pytest.raises(HTTPException) as short_exc:
        await fpc.serve_cached_or_build(
            key=short_key,
            fresh=False,
            build=_slow_timeout,
            ttl_for=fpc.history_ttl,
            allow_stale=False,
        )
    assert short_exc.value.status_code == 504

    # fresh=true never returns stale.
    with pytest.raises(HTTPException) as exc_info:
        await fpc.serve_cached_or_build(
            key=big_key,
            fresh=True,
            build=_slow_timeout,
            ttl_for=fpc.history_ttl,
            market_lock_key=("history_market", 86832),
            allow_stale=True,
        )
    assert exc_info.value.status_code == 504

    # 3. Per-market lock serializes concurrent heavy builds across different keys for the same market.
    monkeypatch.undo()
    fpc._reset_for_tests()
    active = 0
    max_active = 0
    first_entered = asyncio.Event()
    release_first = asyncio.Event()

    async def _build_variant(tag: str):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        if active == 1 and not first_entered.is_set():
            first_entered.set()
            await release_first.wait()
        active -= 1
        return {"variant": tag}

    k_full = fpc.history_key(86832, None, 4320, 10, None, "full")
    k_720 = fpc.history_key(86832, None, 720, 10, None, None)
    t1 = asyncio.create_task(
        fpc.serve_cached_or_build(
            key=k_full,
            fresh=False,
            build=lambda: _build_variant("full"),
            ttl_for=lambda _p: 60.0,
            market_lock_key=("history_market", 86832),
        )
    )
    await first_entered.wait()
    t2 = asyncio.create_task(
        fpc.serve_cached_or_build(
            key=k_720,
            fresh=False,
            build=lambda: _build_variant("720"),
            ttl_for=lambda _p: 60.0,
            market_lock_key=("history_market", 86832),
        )
    )
    await asyncio.sleep(0)
    assert active == 1
    release_first.set()
    r1, r2 = await asyncio.gather(t1, t2)
    assert max_active == 1
    assert r1.headers["X-Feed-Cache"] == "miss"
    assert r2.headers["X-Feed-Cache"] == "miss"
    fpc._reset_for_tests()


@pytest.mark.anyio
async def test_route_gates_market_lock_and_allow_stale_by_window(monkeypatch):
    from app.routes import futures as futures_routes

    captured: list[dict] = []

    async def _fake_serve_cached_or_build(**kwargs):
        captured.append(kwargs)
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(futures_routes, "get_registered_futures_pair", lambda _mid: None)
    monkeypatch.setattr(
        futures_routes._futures_page_cache,
        "serve_cached_or_build",
        _fake_serve_cached_or_build,
    )

    for hours, history_range, exp_lock, exp_stale in (
        (168, None, None, False),
        (169, None, ("history_market", 86832), True),
        (168, "full", ("history_market", 86832), True),
    ):
        await futures_routes.get_futures_history_cached(
            market_id=86832,
            outcome_id=None,
            hours=hours,
            top_n=10,
            champion=None,
            db=object(),
            history_range=history_range,
            fresh=False,
            representation=None,
        )
        call = captured[-1]
        assert call["market_lock_key"] == exp_lock
        assert call["allow_stale"] is exp_stale
