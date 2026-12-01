"""Unit and client drawing-rule verification for #14185 folded snapshot charts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from statistics import median
from types import SimpleNamespace

from app.utils.folded_futures_snapshots import (
    FoldedSnapshotPoint,
    expand_folded_snapshot_rows,
    is_folded_confirmed_row,
)

UTC = timezone.utc


def _snap(
    oid: int,
    captured_at: datetime,
    prob: float,
    *,
    book: str = "kalshi",
    valid_until: datetime | None = None,
    reading_count: int = 1,
    snap_id: int = 1,
):
    return SimpleNamespace(
        id=snap_id,
        outcome_id=oid,
        bookmaker=book,
        probability=prob,
        captured_at=captured_at,
        american_odds=None,
        yes_bid=prob - 0.01,
        yes_ask=prob + 0.01,
        last_price=prob,
        valid_until=valid_until,
        reading_count=reading_count,
    )


def _linear_eval(points: list[tuple[datetime, float]], target: datetime) -> float:
    """Evaluate Web/iOS linear interpolation at ``target``."""
    pts = sorted(points, key=lambda p: p[0])
    assert pts[0][0] <= target <= pts[-1][0]
    for i in range(len(pts) - 1):
        t0, y0 = pts[i]
        t1, y1 = pts[i + 1]
        if t0 == target:
            return y0
        if t0 <= target <= t1:
            if t1 == t0:
                return y1
            frac = (target - t0).total_seconds() / (t1 - t0).total_seconds()
            return y0 + frac * (y1 - y0)
    return pts[-1][1]


def _ios_11184_gap_count(timestamps: list[datetime]) -> int:
    """Count iOS EvolutionChartView (#11184) gap bridges (> max(2h, 6 * median_gap))."""
    ts = sorted(timestamps)
    if len(ts) < 4:
        return 0
    gaps_s = [(ts[i + 1] - ts[i]).total_seconds() for i in range(len(ts) - 1)]
    med = median(gaps_s)
    threshold = max(7200.0, 6.0 * med)
    return sum(1 for g in gaps_s if g > threshold)


def test_expand_folded_keeps_flat_stretch_and_ending_under_linear_and_ios_rules():
    """57-day 2h folded specimen stays at 0.30 across the flat month and ends on day 57."""
    start_flat = datetime(2025, 10, 2, 0, 0, tzinfo=UTC)
    end_flat = datetime(2025, 11, 1, 15, 0, tzinfo=UTC)
    jump_at = datetime(2025, 11, 1, 17, 0, tzinfo=UTC)
    end_jump = datetime(2025, 11, 28, 19, 0, tzinfo=UTC)

    folded_rows = [
        _snap(101, start_flat, 0.30, valid_until=end_flat, reading_count=360, snap_id=1),
        _snap(101, jump_at, 0.50, valid_until=end_jump, reading_count=325, snap_id=2),
    ]

    assert all(is_folded_confirmed_row(r) for r in folded_rows)
    expanded = expand_folded_snapshot_rows(
        folded_rows,
        cutoff=datetime(2025, 9, 1, 0, 0, tzinfo=UTC),
        upper_bound=datetime(2025, 11, 29, 0, 0, tzinfo=UTC),
        step_floor_seconds=14400,
    )
    assert len(expanded) > 10
    pts = [(r.captured_at, r.probability) for r in expanded]
    assert pts[0][0] == start_flat
    assert pts[-1][0] == end_jump

    midpoint_flat = start_flat + timedelta(days=15)
    two_h_before_jump = end_flat
    assert _linear_eval(pts, midpoint_flat) == 0.30
    assert _linear_eval(pts, two_h_before_jump) == 0.30
    assert _linear_eval(pts, jump_at) == 0.50
    assert _linear_eval(pts, end_jump) == 0.50
    assert _ios_11184_gap_count([t for t, _ in pts]) == 0

    # Strict idempotency: running twice is a fast-path no-op.
    assert not any(is_folded_confirmed_row(r) for r in expanded)
    expanded_twice = expand_folded_snapshot_rows(expanded)
    assert [(r.captured_at, r.probability) for r in expanded_twice] == pts


def test_bridged_single_reading_row_is_never_expanded():
    """`_bridge_valid_until` closure rows (`reading_count == 1`) must NOT expand."""
    t0 = datetime(2025, 10, 10, 0, 0, tzinfo=UTC)
    t1 = datetime(2025, 10, 25, 0, 0, tzinfo=UTC)
    bridged = _snap(101, t0, 0.42, valid_until=t1, reading_count=1, snap_id=1)
    following = _snap(101, t1, 0.65, valid_until=None, reading_count=1, snap_id=2)

    assert not is_folded_confirmed_row(bridged)
    out = expand_folded_snapshot_rows([bridged, following])
    assert [(r.captured_at, r.probability) for r in out] == [(t0, 0.42), (t1, 0.65)]


def test_straddling_and_collision_guards_clamp_cleanly():
    """Window-straddling keeper clamps to [cutoff, upper_bound] and never crosses next_row."""
    t_old = datetime(2025, 10, 1, 0, 0, tzinfo=UTC)
    t_cut = datetime(2025, 10, 15, 0, 0, tzinfo=UTC)
    t_next = datetime(2025, 10, 20, 0, 0, tzinfo=UTC)
    t_overlap_valid = datetime(2025, 10, 22, 0, 0, tzinfo=UTC)

    keeper = FoldedSnapshotPoint(
        id=1,
        outcome_id=55,
        bookmaker="kalshi",
        probability=0.30,
        captured_at=t_old,
        valid_until=t_overlap_valid,
        reading_count=200,
    )
    later = _snap(55, t_next, 0.75, snap_id=2)
    out = expand_folded_snapshot_rows([keeper, later], cutoff=t_cut)

    pre_later = [r for r in out if r.captured_at < t_next]
    at_or_after_later = [r for r in out if r.captured_at >= t_next]
    assert pre_later
    assert pre_later[0].captured_at == t_cut
    assert all(r.probability == 0.30 for r in pre_later)
    assert [(r.captured_at, r.probability) for r in at_or_after_later] == [(t_next, 0.75)]


def test_expand_folded_upper_bound_clamp_rejects_points_past_end():
    """Planted Fault 9 (#14202 Change 3a): removing upper_bound clamp must fail."""
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    cutoff = now - timedelta(days=30)
    upper_bound = now

    in_window = _snap(
        101,
        now - timedelta(days=5),
        0.42,
        valid_until=now + timedelta(days=3),
        reading_count=96,
        snap_id=1,
    )
    straddling = FoldedSnapshotPoint(
        id=2,
        outcome_id=102,
        bookmaker="polymarket",
        probability=0.58,
        captured_at=cutoff - timedelta(days=5),
        valid_until=now + timedelta(days=3),
        reading_count=200,
    )

    out = expand_folded_snapshot_rows(
        [in_window, straddling],
        cutoff=cutoff,
        upper_bound=upper_bound,
        step_floor_seconds=14400,
        max_points_per_run=360,
    )
    pts_101 = [r for r in out if r.outcome_id == 101]
    pts_102 = [r for r in out if r.outcome_id == 102]
    assert len(pts_101) > 2
    assert len(pts_102) > 2
    assert all(r.captured_at <= upper_bound for r in out)
    assert pts_101[-1].captured_at == upper_bound
    assert pts_102[0].captured_at == cutoff
    assert pts_102[-1].captured_at == upper_bound


def test_expand_folded_reading_count_2_preserves_long_gap():
    """Planted Fault 10 (#14202 Change 3b): reading_count=2 30d apart stays 2 points."""
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    t0 = now - timedelta(days=40)
    t1 = now - timedelta(days=10)
    cutoff = now - timedelta(days=60)

    rc2_row = _snap(
        201,
        t0,
        0.35,
        valid_until=t1,
        reading_count=2,
        snap_id=10,
    )
    for step_floor in (None, 14400.0):
        out = expand_folded_snapshot_rows(
            [rc2_row],
            cutoff=cutoff,
            upper_bound=now,
            step_floor_seconds=step_floor,
            max_points_per_run=360,
        )
        assert [(r.captured_at, r.probability) for r in out] == [(t0, 0.35), (t1, 0.35)]
        assert (out[-1].captured_at - out[0].captured_at) == timedelta(days=30)

    # Straddling reading_count=2 row clamps start to cutoff and still stays 2 points.
    straddle_cutoff = now - timedelta(days=25)
    out_straddle = expand_folded_snapshot_rows(
        [rc2_row],
        cutoff=straddle_cutoff,
        upper_bound=now,
        step_floor_seconds=14400.0,
        max_points_per_run=360,
    )
    assert [(r.captured_at, r.probability) for r in out_straddle] == [
        (straddle_cutoff, 0.35),
        (t1, 0.35),
    ]

    # reading_count=3 across 30 days emits 3 points (at t0, +15d, +30d), never 360.
    rc3_row = _snap(
        202,
        t0,
        0.45,
        valid_until=t1,
        reading_count=3,
        snap_id=11,
    )
    out_rc3 = expand_folded_snapshot_rows(
        [rc3_row],
        cutoff=cutoff,
        upper_bound=now,
        step_floor_seconds=14400.0,
        max_points_per_run=360,
    )
    assert [(r.captured_at, r.probability) for r in out_rc3] == [
        (t0, 0.45),
        (t0 + timedelta(days=15), 0.45),
        (t1, 0.45),
    ]
