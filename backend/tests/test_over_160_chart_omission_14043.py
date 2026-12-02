"""Tests for #14043 Option A: scaled charts omit over-160% instants instead of jumping scale."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.routes import futures as futures_route
from app.utils.kalshi_archive_reader import ArchiveHistory
from app.utils.outcome_display import (
    board_uses_scaled_display,
    is_over_field_sum_cap,
)

UTC = timezone.utc


class _FakeResult:
    def __init__(self, *, scalar=None, rows=None):
        self._scalar = scalar
        self._rows = rows or []

    def scalar_one_or_none(self):
        return self._scalar

    def scalars(self):
        return self

    def all(self):
        return self._rows


def _outcome(
    oid: int,
    name: str,
    prob: float | None,
    *,
    yes_bid: float | None = None,
) -> SimpleNamespace:
    now = datetime.now(UTC)
    bid = prob if yes_bid is None else yes_bid
    return SimpleNamespace(
        id=oid,
        name=name,
        external_id=f"ext-{oid}",
        current_probability=prob,
        current_yes_bid=bid,
        current_yes_ask=prob,
        opening_probability=prob,
        volume_24h=100.0,
        last_updated=now,
        price_changed_at=now,
        resolution_source=None,
        is_winner=None,
        outcome_metadata=None,
    )


def _snapshot(
    oid: int,
    captured_at: datetime,
    prob: float,
    *,
    yes_bid: float | None = None,
) -> SimpleNamespace:
    bid = prob if yes_bid is None else yes_bid
    return SimpleNamespace(
        id=oid * 100000 + int(captured_at.timestamp()) % 100000,
        outcome_id=oid,
        captured_at=captured_at,
        bookmaker="kalshi",
        probability=prob,
        yes_bid=bid,
        yes_ask=prob,
        last_price=prob,
        volume=10.0,
    )


def _market(outcomes: list[SimpleNamespace], *, mutually_exclusive: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        id=181,
        name="College Football National Championship Winner",
        source="kalshi",
        external_id="KXCFB-26",
        status="open",
        settled_at=None,
        mutually_exclusive=mutually_exclusive,
        market_metadata={},
        sport_id=1,
        outcomes=outcomes,
    )


async def _run_history(market: SimpleNamespace, rows: list[SimpleNamespace], *, hours: int = 168):
    call_idx = {"n": 0}

    async def _execute(_stmt):
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            return _FakeResult(scalar=market)
        return _FakeResult(rows=rows)

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=_execute)
    with (
        patch.object(futures_route, "_session_is_postgres", return_value=False),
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
        return await futures_route.get_futures_history(
            market_id=market.id,
            outcome_id=None,
            hours=hours,
            top_n=10,
            champion=None,
            db=db,
        )


def test_board_uses_scaled_display_classification():
    # Scaled 132% open Kalshi board with zero-bid leg -> True
    scaled_outcomes = [
        _outcome(1, "Georgia", 0.385, yes_bid=0.38),
        _outcome(2, "Ohio State", 0.350, yes_bid=0.34),
        _outcome(3, "Texas", 0.400, yes_bid=0.39),
        _outcome(4, "Rival D", 0.185, yes_bid=0.18),
        _outcome(5, "No Bid Leg", 0.010, yes_bid=0.0),
    ]
    assert board_uses_scaled_display(_market(scaled_outcomes), scaled_outcomes, withheld_ids=set())

    # Exact 100% open Kalshi board -> True (normalized cleanly; future >160% spikes omit)
    exact_100 = [
        _outcome(1, "A", 0.30, yes_bid=0.29),
        _outcome(2, "B", 0.35, yes_bid=0.34),
        _outcome(3, "C", 0.35, yes_bid=0.34),
    ]
    assert board_uses_scaled_display(_market(exact_100), exact_100, withheld_ids=set())

    # Current board itself over 160% -> False (gotcha 43 stays raw)
    over_160 = [
        _outcome(1, "A", 0.60, yes_bid=0.59),
        _outcome(2, "B", 0.60, yes_bid=0.59),
        _outcome(3, "C", 0.60, yes_bid=0.59),
    ]
    assert not board_uses_scaled_display(_market(over_160), over_160, withheld_ids=set())

    # Unscaled <100% Kalshi no-bid board (#14066) -> False
    under_100_nobid = [
        _outcome(1, "A", 0.40, yes_bid=0.39),
        _outcome(2, "B", 0.40, yes_bid=0.39),
        _outcome(3, "C", 0.05, yes_bid=0.0),
    ]
    assert not board_uses_scaled_display(_market(under_100_nobid), under_100_nobid, withheld_ids=set())

    # Non-ME or incomplete -> False
    assert not board_uses_scaled_display(
        _market(scaled_outcomes, mutually_exclusive=False),
        scaled_outcomes,
        withheld_ids=set(),
    )
    assert not board_uses_scaled_display(_market(scaled_outcomes), scaled_outcomes, withheld_ids={2})
    assert is_over_field_sum_cap(
        [
            {"name": "A", "probability": 0.60},
            {"name": "B", "probability": 0.60},
            {"name": "C", "probability": 0.60},
        ]
    )
    assert not is_over_field_sum_cap(
        [
            {"name": "A", "probability": 0.60},
            {"name": "B", "probability": 0.60},
            {"name": "C", "probability": 0.60},
        ],
        mutually_exclusive=False,
    )


@pytest.mark.asyncio
async def test_14043_scaled_board_omits_two_hour_over_160_spike_and_ends_on_page_number():
    """Fable specimen: rival's 2-hour >160% spike leaves leader flat on 29.2% end-to-end."""
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    start = now - timedelta(hours=12)

    outcomes = [
        _outcome(1, "Georgia", 0.385, yes_bid=0.38),
        _outcome(2, "Ohio State", 0.350, yes_bid=0.34),
        _outcome(3, "Texas", 0.400, yes_bid=0.39),
        _outcome(4, "Rival D", 0.185, yes_bid=0.18),
        _outcome(5, "No Bid Leg", 0.010, yes_bid=0.0),
    ]
    market = _market(outcomes)

    rows: list[SimpleNamespace] = []
    spike_stamps: set[datetime] = set()
    # 48 15-minute points (12 hours). Steps 20..27 (2 hours): Rival D jumps 0.185 -> 0.60 (sum = 1.735 > 1.60).
    for step in range(49):
        ts = start + timedelta(minutes=15 * step)
        rival_d = 0.60 if 20 <= step < 28 else 0.185
        if 20 <= step < 28:
            spike_stamps.add(ts)
        rows.extend([
            _snapshot(1, ts, 0.385, yes_bid=0.38),
            _snapshot(2, ts, 0.350, yes_bid=0.34),
            _snapshot(3, ts, 0.400, yes_bid=0.39),
            _snapshot(4, ts, rival_d, yes_bid=rival_d - 0.005),
            _snapshot(5, ts, 0.010, yes_bid=0.0),
        ])

    payload = await _run_history(market, rows)
    georgia = next(o for o in payload["outcomes"] if o["outcome_id"] == 1)
    served_ts = {datetime.fromisoformat(p["timestamp"]) for p in georgia["history"]}

    assert spike_stamps.isdisjoint(served_ts)
    assert len(georgia["history"]) == 41  # 49 - 8 over-160% instants
    expected = round(0.385 / 1.32, 8)
    for point in georgia["history"]:
        assert point["probability"] == pytest.approx(expected, abs=1e-7)
    assert georgia["history"][-1]["probability"] == pytest.approx(expected, abs=1e-7)


@pytest.mark.asyncio
async def test_14043_current_board_over_160_stays_raw_gotcha_43():
    """Gotcha 43: when the current board itself sums over 160%, every point stays raw."""
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    start = now - timedelta(hours=6)

    outcomes = [
        _outcome(1, "Georgia", 0.60, yes_bid=0.59),
        _outcome(2, "Ohio State", 0.60, yes_bid=0.59),
        _outcome(3, "Texas", 0.60, yes_bid=0.59),
    ]
    market = _market(outcomes)

    rows: list[SimpleNamespace] = []
    for step in range(12):
        ts = start + timedelta(minutes=30 * step)
        rows.extend([
            _snapshot(1, ts, 0.60, yes_bid=0.59),
            _snapshot(2, ts, 0.60, yes_bid=0.59),
            _snapshot(3, ts, 0.60, yes_bid=0.59),
        ])

    payload = await _run_history(market, rows)
    georgia = next(o for o in payload["outcomes"] if o["outcome_id"] == 1)
    assert len(georgia["history"]) == 12
    assert all(pt["probability"] == pytest.approx(0.60, abs=1e-7) for pt in georgia["history"])


@pytest.mark.asyncio
async def test_14043_whole_window_over_160_on_scaled_board_renders_no_chart():
    """Requirement 3: if a scaled current board's entire history window is >160%, no raw points leak."""
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    start = now - timedelta(hours=6)

    outcomes = [
        _outcome(1, "Georgia", 0.30, yes_bid=0.29),
        _outcome(2, "Ohio State", 0.35, yes_bid=0.34),
        _outcome(3, "Texas", 0.35, yes_bid=0.34),
    ]
    market = _market(outcomes)

    rows: list[SimpleNamespace] = []
    for step in range(12):
        ts = start + timedelta(minutes=30 * step)
        rows.extend([
            _snapshot(1, ts, 0.60, yes_bid=0.59),
            _snapshot(2, ts, 0.60, yes_bid=0.59),
            _snapshot(3, ts, 0.60, yes_bid=0.59),
        ])

    payload = await _run_history(market, rows)
    assert payload["total_data_points"] == 0
    assert payload["sparse"] is True
    assert all(len(o["history"]) == 0 for o in payload["outcomes"])


@pytest.mark.asyncio
async def test_14043_unscaled_nobid_under_100_board_does_not_omit():
    """Unscaled Kalshi board (<100% with zero-bid leg, #14066) stays raw throughout."""
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    start = now - timedelta(hours=4)

    outcomes = [
        _outcome(1, "Georgia", 0.40, yes_bid=0.39),
        _outcome(2, "Ohio State", 0.40, yes_bid=0.39),
        _outcome(3, "No Bid", 0.05, yes_bid=0.0),
    ]
    market = _market(outcomes)

    rows: list[SimpleNamespace] = []
    for step in range(8):
        ts = start + timedelta(minutes=30 * step)
        if step == 4:
            # Historical >160% tick when board itself is unscaled <100%
            rows.extend([
                _snapshot(1, ts, 0.60, yes_bid=0.59),
                _snapshot(2, ts, 0.60, yes_bid=0.59),
                _snapshot(3, ts, 0.60, yes_bid=0.59),
            ])
        else:
            rows.extend([
                _snapshot(1, ts, 0.40, yes_bid=0.39),
                _snapshot(2, ts, 0.40, yes_bid=0.39),
                _snapshot(3, ts, 0.05, yes_bid=0.0),
            ])

    payload = await _run_history(market, rows)
    georgia = next(o for o in payload["outcomes"] if o["outcome_id"] == 1)
    assert len(georgia["history"]) == 8
