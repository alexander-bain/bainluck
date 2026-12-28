"""Regression tests for #16831: `range=full` ("All") must not clamp to commence_time.

Covers offline multi-week and short-history fixtures across default window,
`range=full`, switching back and forth, and cached reopens. All entity names
are invented and the clock is frozen.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.models import FuturesOddsSnapshot
from app.routes import futures as futures_routes
from app.routes.futures import get_probability_timeline, get_probability_timeline_cached
from app.utils import futures_page_cache as fpc

FROZEN_NOW = datetime(2025, 6, 15, 18, 0, tzinfo=timezone.utc)


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        if tz is not None:
            return FROZEN_NOW.astimezone(tz)
        return FROZEN_NOW.replace(tzinfo=None)


def _make_outcome(oid: int, name: str, prob: float, market_id: int = 16831):
    o = MagicMock()
    o.id = oid
    o.name = name
    o.external_id = f"SYN-{market_id}-{oid}"
    o.current_probability = prob
    o.opening_probability = prob
    o.probability_change_24h = 0.0
    o.market_id = market_id
    o.rank = oid
    o.team = None
    o.team_id = None
    o.is_winner = None
    o.resolution_source = None
    return o


def _make_market(
    market_id: int,
    name: str,
    outcomes: list,
    *,
    commence_time: datetime | None,
):
    m = MagicMock()
    m.id = market_id
    m.name = name
    m.outcomes = outcomes
    m.commence_time = commence_time
    m.market_metadata = {}
    m.source = "kalshi"
    m.status = "open"
    m.sport = None
    m.llm_sport_category = "basketball"
    m.settled_at = None
    m.mutually_exclusive = True
    m.total_outcomes = len(outcomes)
    m.created_at = None
    return m


def _make_snapshot(oid: int, prob: float, captured_at: datetime, idx: int):
    s = MagicMock()
    s.id = idx
    s.outcome_id = oid
    s.probability = prob
    s.captured_at = captured_at
    s.bookmaker = "kalshi"
    s.yes_bid = 0.01
    s.yes_ask = 0.99
    s.last_price = prob
    s.valid_until = None
    s.reading_count = 1
    return s


def _make_fake_db(market, all_snaps: list):
    async def _fake_execute(stmt, *_args, **_kwargs):
        entities = {d.get("entity") for d in getattr(stmt, "column_descriptions", ())}
        if FuturesOddsSnapshot in entities:
            params = stmt.compile().params
            requested_ids = sorted(
                next(v for v in params.values() if isinstance(v, (list, tuple)))
            )
            since = next(v for v in params.values() if isinstance(v, datetime))
            res = MagicMock()
            res.scalars.return_value.all.return_value = [
                s
                for s in all_snaps
                if s.outcome_id in requested_ids and s.captured_at >= since
            ]
            return res
        res = MagicMock()
        res.scalar_one_or_none.return_value = market
        return res

    db = MagicMock()
    db.execute = AsyncMock(side_effect=_fake_execute)
    return db


def _make_fake_venue():
    v = MagicMock()
    v.applicable = False
    v.refusals = []
    v.state = "empty"
    v.in_window = MagicMock(return_value=[])
    return v


def _make_fake_archive():
    a = MagicMock()
    a.state = "warm"
    a.describe = MagicMock(return_value={"points_served": 0})
    a.served = MagicMock(return_value={})

    def _range_block(window_start, _archive_rows, _top_ids, *, live_basis, **_kw):
        return {
            "requested": "full",
            "window_start": window_start.isoformat(),
            "window_start_basis": live_basis,
            "served_history": "complete",
        }

    a.range_block = MagicMock(side_effect=_range_block)
    return a


def _make_older_live(rows: list, *, first: datetime | None):
    older = MagicMock()
    older.rows = rows
    older.first = first
    older.thinned = False
    older.unresolved = 0
    older.withhold_venue = AsyncMock(side_effect=lambda _db, vr, **_kw: (vr, []))
    older.archive_claims = AsyncMock(
        side_effect=lambda _db, _arch, claims, _oids, **_kw: (list(claims), [])
    )
    return older


def _decode_response(resp) -> dict:
    if isinstance(resp, dict):
        return resp
    return json.loads(resp.body.decode("utf-8"))


def _span_dates(payload: dict) -> tuple[str, str]:
    tl = payload["timeline"]
    assert tl, "expected non-empty timeline"
    return tl[0]["timestamp"], tl[-1]["timestamp"]


def _patch_stack(older_live_fn, venue, archive):
    return (
        patch.object(futures_routes, "datetime", _FrozenDatetime),
        patch.object(
            futures_routes, "_withheld_price_outcome_ids", AsyncMock(return_value=set())
        ),
        patch.object(futures_routes, "grammy_nominee_fields", AsyncMock(return_value={})),
        patch.object(futures_routes, "read_older_live", older_live_fn),
        patch.object(
            futures_routes, "_load_generic_venue_history", AsyncMock(return_value=venue)
        ),
        patch.object(
            futures_routes, "load_archive_history", AsyncMock(return_value=archive)
        ),
        patch.object(futures_routes, "add_timeline_steps", AsyncMock()),
    )


def _clear_page_cache():
    fpc._entries.clear()
    fpc._stale_entries.clear()
    fpc._total_bytes = 0
    fpc._stale_total_bytes = 0


def _build_multiweek_series(outcomes: list, start_days_ago: int = 35) -> list:
    snaps = []
    idx = 1
    # Daily-ish points across 35 days down to 8 days ago.
    for days_ago in range(start_days_ago, 7, -2):
        ts = FROZEN_NOW - timedelta(days=days_ago)
        for o in outcomes:
            snaps.append(_make_snapshot(o.id, o.current_probability, ts, idx))
            idx += 1
    # Dense 12-hour points inside the last 7 days (>= 20 rows across 2 outcomes)
    # so the default 168h window stays at 7d instead of auto-extending to 30d.
    for hours_ago in range(168, 0, -12):
        ts = FROZEN_NOW - timedelta(hours=hours_ago)
        for o in outcomes:
            snaps.append(_make_snapshot(o.id, o.current_probability, ts, idx))
            idx += 1
    # Latest reading inside the in-play window.
    latest_ts = FROZEN_NOW - timedelta(hours=2)
    for o in outcomes:
        snaps.append(_make_snapshot(o.id, o.current_probability, latest_ts, idx))
        idx += 1
    return snaps


async def test_in_play_multiweek_full_range_not_clamped_and_switches_cleanly():
    """#16831: in-play market with 35d history and commence_time 3d ago.

    - Default short window (`hours=168`, `range=None`) keeps #1138 clamp (starts at
      commence_time, 15-min buckets, no `history_range`).
    - Explicit `"All"` (`hours=4320`, `range="full"`) returns full 35d span with
      1-hour buckets and `history_range.requested == "full"`.
    - Switching 168h -> full -> 168h -> full and reopening from cache keeps exact
      first and last dates with zero cross-range cache pollution.
    """
    _clear_page_cache()
    market_id = 168311
    commence = FROZEN_NOW - timedelta(days=3)
    outcomes = [
        _make_outcome(1, "Harbor City Falcons", 0.58, market_id),
        _make_outcome(2, "Northbay Wolves", 0.42, market_id),
    ]
    market = _make_market(market_id, "Pinecrest Cup Winner", outcomes, commence_time=commence)
    snaps = _build_multiweek_series(outcomes, start_days_ago=35)
    db = _make_fake_db(market, snaps)
    venue = _make_fake_venue()
    archive = _make_fake_archive()
    older_mock = AsyncMock(return_value=_make_older_live([], first=None))

    p1, p2, p3, p4, p5, p6, p7 = _patch_stack(older_mock, venue, archive)
    with p1, p2, p3, p4, p5, p6, p7:
        short_1 = _decode_response(
            await get_probability_timeline_cached(
                market_id=market_id,
                top=10,
                hours=168,
                db=db,
                representation="source",
                history_range=None,
            )
        )
        full_1 = _decode_response(
            await get_probability_timeline_cached(
                market_id=market_id,
                top=10,
                hours=4320,
                db=db,
                representation="source",
                history_range="full",
            )
        )
        short_2 = _decode_response(
            await get_probability_timeline_cached(
                market_id=market_id,
                top=10,
                hours=168,
                db=db,
                representation="source",
                history_range=None,
            )
        )
        full_reopen = _decode_response(
            await get_probability_timeline_cached(
                market_id=market_id,
                top=10,
                hours=4320,
                db=db,
                representation="source",
                history_range="full",
            )
        )

    short_first, short_last = _span_dates(short_1)
    full_first, full_last = _span_dates(full_1)

    assert short_1["bucket_seconds"] == 900
    assert "history_range" not in short_1
    assert datetime.fromisoformat(short_first) >= commence
    assert datetime.fromisoformat(short_last) == FROZEN_NOW - timedelta(hours=2)

    assert full_1["bucket_seconds"] == 3600
    assert full_1["history_range"]["requested"] == "full"
    assert datetime.fromisoformat(full_first) == FROZEN_NOW - timedelta(days=35)
    assert datetime.fromisoformat(full_last) == FROZEN_NOW - timedelta(hours=2)
    assert older_mock.await_count == 1

    # Switching back and reopening from cache preserves exact ranges with zero pollution.
    assert _span_dates(short_2) == (short_first, short_last)
    assert short_2["bucket_seconds"] == 900
    assert _span_dates(full_reopen) == (full_first, full_last)
    assert full_reopen["bucket_seconds"] == 3600
    assert full_reopen["history_range"]["requested"] == "full"


async def test_in_play_full_range_reads_older_than_4320_hours():
    """#16831: in-play market with history 200d ago reaches `read_older_live`."""
    _clear_page_cache()
    market_id = 168312
    commence = FROZEN_NOW - timedelta(days=3)
    outcomes = [
        _make_outcome(11, "Harbor City Falcons", 0.61, market_id),
        _make_outcome(12, "Northbay Wolves", 0.39, market_id),
    ]
    market = _make_market(market_id, "Pinecrest Season Title", outcomes, commence_time=commence)
    older_ts = FROZEN_NOW - timedelta(days=200)
    recent_ts = FROZEN_NOW - timedelta(hours=2)
    older_snaps = [
        _make_snapshot(o.id, o.current_probability, older_ts, idx)
        for idx, o in enumerate(outcomes, start=1)
    ]
    recent_snaps = [
        _make_snapshot(o.id, o.current_probability, recent_ts, idx)
        for idx, o in enumerate(outcomes, start=10)
    ]
    db = _make_fake_db(market, recent_snaps)
    venue = _make_fake_venue()
    archive = _make_fake_archive()
    older_mock = AsyncMock(return_value=_make_older_live(older_snaps, first=older_ts))

    p1, p2, p3, p4, p5, p6, p7 = _patch_stack(older_mock, venue, archive)
    with p1, p2, p3, p4, p5, p6, p7:
        resp = await get_probability_timeline(
            market_id=market_id, top=10, hours=4320, db=db, history_range="full"
        )

    first, last = _span_dates(resp)
    assert datetime.fromisoformat(first) == older_ts
    assert datetime.fromisoformat(last) == recent_ts
    assert resp["bucket_seconds"] == 3600
    assert resp["history_range"]["requested"] == "full"
    assert resp["history_range"]["window_start_basis"] == "live_first_capture"
    assert older_mock.await_count == 1


@pytest.mark.parametrize(
    "commence_time,expected_short_bucket",
    [
        (None, 3600),
        (FROZEN_NOW - timedelta(days=2), 900),
    ],
)
async def test_short_history_3_days_stays_honest_across_ranges(
    commence_time: datetime | None, expected_short_bucket: int
):
    """#16831: record with only 3d of actual history returns honest 3d span on both views."""
    _clear_page_cache()
    market_id = 168313 if commence_time is None else 168314
    outcomes = [
        _make_outcome(21, "Harbor City Falcons", 0.52, market_id),
        _make_outcome(22, "Northbay Wolves", 0.48, market_id),
    ]
    market = _make_market(market_id, "Westgate Invitational", outcomes, commence_time=commence_time)
    snaps = []
    idx = 1
    for hours_ago in (72, 48, 24, 2):
        ts = FROZEN_NOW - timedelta(hours=hours_ago)
        for o in outcomes:
            snaps.append(_make_snapshot(o.id, o.current_probability, ts, idx))
            idx += 1
    db = _make_fake_db(market, snaps)
    venue = _make_fake_venue()
    archive = _make_fake_archive()
    older_mock = AsyncMock(return_value=_make_older_live([], first=None))

    p1, p2, p3, p4, p5, p6, p7 = _patch_stack(older_mock, venue, archive)
    with p1, p2, p3, p4, p5, p6, p7:
        short_resp = _decode_response(
            await get_probability_timeline_cached(
                market_id=market_id,
                top=10,
                hours=168,
                db=db,
                representation="source",
                history_range=None,
            )
        )
        full_resp = _decode_response(
            await get_probability_timeline_cached(
                market_id=market_id,
                top=10,
                hours=4320,
                db=db,
                representation="source",
                history_range="full",
            )
        )
        full_reopen = _decode_response(
            await get_probability_timeline_cached(
                market_id=market_id,
                top=10,
                hours=4320,
                db=db,
                representation="source",
                history_range="full",
            )
        )

    expected_first = FROZEN_NOW - timedelta(hours=72)
    expected_last = FROZEN_NOW - timedelta(hours=2)

    assert short_resp["bucket_seconds"] == expected_short_bucket
    assert full_resp["bucket_seconds"] == 3600
    assert full_resp["history_range"]["requested"] == "full"
    assert datetime.fromisoformat(_span_dates(full_resp)[0]) == expected_first
    assert datetime.fromisoformat(_span_dates(full_resp)[1]) == expected_last
    assert full_resp["observation_times"] == 4
    assert full_resp["coverage_hours"] == pytest.approx(70.0)
    assert _span_dates(full_reopen) == _span_dates(full_resp)

    if commence_time is None:
        assert datetime.fromisoformat(_span_dates(short_resp)[0]) == expected_first
        assert datetime.fromisoformat(_span_dates(short_resp)[1]) == expected_last
    else:
        assert datetime.fromisoformat(_span_dates(short_resp)[0]) >= commence_time
        assert datetime.fromisoformat(_span_dates(short_resp)[1]) == expected_last


async def test_no_commence_time_multiweek_full_range_and_reopen():
    """#16831: control — market without commence_time serves 7d vs 35d cleanly."""
    _clear_page_cache()
    market_id = 168315
    outcomes = [
        _make_outcome(31, "Harbor City Falcons", 0.65, market_id),
        _make_outcome(32, "Northbay Wolves", 0.35, market_id),
    ]
    market = _make_market(market_id, "Northcoast Open", outcomes, commence_time=None)
    snaps = _build_multiweek_series(outcomes, start_days_ago=35)
    db = _make_fake_db(market, snaps)
    venue = _make_fake_venue()
    archive = _make_fake_archive()
    older_mock = AsyncMock(return_value=_make_older_live([], first=None))

    p1, p2, p3, p4, p5, p6, p7 = _patch_stack(older_mock, venue, archive)
    with p1, p2, p3, p4, p5, p6, p7:
        short_resp = _decode_response(
            await get_probability_timeline_cached(
                market_id=market_id,
                top=10,
                hours=168,
                db=db,
                representation="source",
                history_range=None,
            )
        )
        full_resp = _decode_response(
            await get_probability_timeline_cached(
                market_id=market_id,
                top=10,
                hours=4320,
                db=db,
                representation="source",
                history_range="full",
            )
        )
        full_reopen = _decode_response(
            await get_probability_timeline_cached(
                market_id=market_id,
                top=10,
                hours=4320,
                db=db,
                representation="source",
                history_range="full",
            )
        )

    assert short_resp["bucket_seconds"] == 3600
    assert datetime.fromisoformat(_span_dates(short_resp)[0]) == FROZEN_NOW - timedelta(days=7)
    assert datetime.fromisoformat(_span_dates(short_resp)[1]) == FROZEN_NOW - timedelta(hours=2)

    assert full_resp["bucket_seconds"] == 3600
    assert full_resp["history_range"]["requested"] == "full"
    assert datetime.fromisoformat(_span_dates(full_resp)[0]) == FROZEN_NOW - timedelta(days=35)
    assert datetime.fromisoformat(_span_dates(full_resp)[1]) == FROZEN_NOW - timedelta(hours=2)
    assert _span_dates(full_reopen) == _span_dates(full_resp)


async def test_naive_sqlite_commence_time_handled_safely_for_full_range():
    """#16831: timezone-naive commence_time does not raise TypeError."""
    _clear_page_cache()
    market_id = 168316
    naive_commence = (FROZEN_NOW - timedelta(days=2)).replace(tzinfo=None)
    outcomes = [
        _make_outcome(41, "Harbor City Falcons", 0.55, market_id),
        _make_outcome(42, "Northbay Wolves", 0.45, market_id),
    ]
    market = _make_market(market_id, "Naive Timestamp Cup", outcomes, commence_time=naive_commence)
    snaps = _build_multiweek_series(outcomes, start_days_ago=35)
    db = _make_fake_db(market, snaps)
    venue = _make_fake_venue()
    archive = _make_fake_archive()
    older_mock = AsyncMock(return_value=_make_older_live([], first=None))

    p1, p2, p3, p4, p5, p6, p7 = _patch_stack(older_mock, venue, archive)
    with p1, p2, p3, p4, p5, p6, p7:
        full_resp = await get_probability_timeline(
            market_id=market_id, top=10, hours=4320, db=db, history_range="full"
        )
        short_resp = await get_probability_timeline(
            market_id=market_id, top=10, hours=168, db=db, history_range=None
        )

    assert datetime.fromisoformat(_span_dates(full_resp)[0]) == FROZEN_NOW - timedelta(days=35)
    assert full_resp["bucket_seconds"] == 3600
    assert datetime.fromisoformat(_span_dates(short_resp)[0]) >= FROZEN_NOW - timedelta(days=2)
    assert short_resp["bucket_seconds"] == 900
