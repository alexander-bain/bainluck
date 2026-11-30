"""#13426 — Golf tournament blended history, caching, thread offload, and range bounds."""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from app.main import app
from app.routes import golf as golf_route
from app.services import get_db
from app.utils import request_cache
from app.utils.golf_blended_timeline import (
    GOLF_TIMELINE_CACHE_PREFIX,
    GOLF_TIMELINE_CACHE_TTL_COMPLETED_S,
    GOLF_TIMELINE_CACHE_TTL_IDLE_S,
    GOLF_TIMELINE_DIVISOR_ANCHOR_COUNT,
    GOLF_TIMELINE_FINISHED_ANCHOR_COUNT,
    GOLF_TIMELINE_FULL_MAX_DAYS,
    GOLF_TIMELINE_FULL_MAX_HOURS,
    GOLF_TIMELINE_MAX_BUCKETS,
    GOLF_TIMELINE_PLAY_BUCKET_SECONDS,
    GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS,
    DetachedMarket,
    GolfTimelineAbortedError,
    SnapshotReading,
    _l0_closed_buckets_cache,
    build_golf_blended_timeline,
    choose_bucket_seconds,
    detach_winner_market,
    get_or_build_cached_timeline,
    history_fetch_floor,
    pick_anchor_eval_times,
    plan_probe_eval_times,
    plan_range_play_chunks,
    reset_timeline_cache_for_tests,
    resolve_timeline_window_bounds,
    select_drawn_outcome_ids,
    trim_finished_settled_tail,
)

NOW = datetime(2031, 4, 12, 18, 0, tzinfo=timezone.utc)
_OID = iter(range(10_000, 99_999))


@pytest.fixture(autouse=True)
def _clean_timeline_cache():
    reset_timeline_cache_for_tests()
    request_cache._reset_shared_client_for_tests()
    yield
    reset_timeline_cache_for_tests()
    request_cache._reset_shared_client_for_tests()


def _outcome(name: str, prob: float, *, bid: float | None = None, ask: float | None = None):
    oid = next(_OID)
    return SimpleNamespace(
        id=oid,
        external_id=f"out_{oid}",
        name=name,
        current_probability=prob,
        current_yes_bid=round(max(0.0, prob - 0.005), 4) if bid is None else bid,
        current_yes_ask=round(min(1.0, prob + 0.005), 4) if ask is None else ask,
        opening_probability=None,
        probability_change_24h=None,
        is_winner=None,
        resolution_source=None,
    )


def _market(
    mid: int,
    source: str,
    ext_id: str,
    outcomes: list,
    name: str = "The Masters Tournament Winner",
    *,
    mutually_exclusive: bool | None = True,
):
    return SimpleNamespace(
        id=mid,
        name=name,
        source=source,
        external_id=ext_id,
        outcomes=outcomes,
        commence_time=datetime(2031, 4, 10, 12, 0, tzinfo=timezone.utc),
        resolution_date=datetime(2031, 4, 14, 0, tzinfo=timezone.utc),
        status="open",
        llm_sport_category="golf",
        market_tier=1,
        market_metadata=None,
        mutually_exclusive=mutually_exclusive,
    )


def _snap(oid: int, ts: datetime, prob: float, *, bid: float | None = None, ask: float | None = None):
    return SnapshotReading(
        outcome_id=oid,
        captured_at=ts,
        valid_until=ts + timedelta(hours=2),
        probability=prob,
        yes_bid=round(max(0.0, prob - 0.005), 4) if bid is None else bid,
        yes_ask=round(min(1.0, prob + 0.005), 4) if ask is None else ask,
    )


def test_multi_source_blend_parity_and_zero_right_edge_jump():
    dg_outs = [
        _outcome("Scottie Scheffler", 0.50),
        _outcome("Rory McIlroy", 0.30),
        _outcome("Xander Schauffele", 0.20),
    ]
    kal_outs = [
        _outcome("Scottie Scheffler", 0.30),
        _outcome("Rory McIlroy", 0.40),
        _outcome("Xander Schauffele", 0.30),
    ]
    m_dg = _market(101, "datagolf", "datagolf:pga:masters:win", dg_outs)
    m_kal = _market(102, "kalshi", "KXMASTERS-26", kal_outs)
    markets = [m_dg, m_kal]

    current_entry = golf_route._build_one_tournament("masters", markets, {})
    assert current_entry is not None

    t1 = NOW - timedelta(hours=4)
    t2 = NOW - timedelta(minutes=15)
    readings = [
        _snap(dg_outs[0].id, t1, 0.45),
        _snap(dg_outs[1].id, t1, 0.35),
        _snap(dg_outs[2].id, t1, 0.20),
        _snap(kal_outs[0].id, t1, 0.25),
        _snap(kal_outs[1].id, t1, 0.35),
        _snap(kal_outs[2].id, t1, 0.40),
        _snap(dg_outs[0].id, t2, 0.50),
        _snap(dg_outs[1].id, t2, 0.30),
        _snap(dg_outs[2].id, t2, 0.20),
        _snap(kal_outs[0].id, t2, 0.30),
        _snap(kal_outs[1].id, t2, 0.40),
        _snap(kal_outs[2].id, t2, 0.30),
    ]

    result = build_golf_blended_timeline(
        "masters",
        markets,
        current_entry,
        readings,
        build_entry=lambda k, mkts, snaps: golf_route._build_one_tournament(
            k, [golf_route._AsOfMarket(m, snaps) for m in mkts], {}
        ),
        match_key_fn=golf_route._match_key,
        top=10,
        hours=24,
        commence_time=m_dg.commence_time,
        now=NOW,
    )

    assert result["source"] == "blend"
    assert sorted(result["sources"]) == ["datagolf", "kalshi"]
    assert len(result["timeline"]) == 2
    assert result["timeline"][0]["outcomes"]["Scottie Scheffler"] == pytest.approx(0.35, abs=1e-4)

    latest = result["timeline"][-1]["outcomes"]
    current_by_name = {o["name"]: o["current_probability"] for o in result["outcomes"]}
    for name in ("Scottie Scheffler", "Rory McIlroy", "Xander Schauffele"):
        assert latest[name] == pytest.approx(current_by_name[name], abs=1e-4)


def test_single_source_field_normalization_parity_and_placeholder_filter():
    kal_outs = [
        _outcome("Scottie Scheffler", 0.60),
        _outcome("Rory McIlroy", 0.40),
        _outcome("Xander Schauffele", 0.40),
        _outcome("Jon Rahm", 0.20),
        _outcome("Collin Morikawa", 0.20),
        _outcome("Ludvig Aberg", 0.20),
    ]
    m_kal = _market(201, "kalshi", "KXMASTERS-KAL", kal_outs, mutually_exclusive=None)
    current_entry = golf_route._build_one_tournament("masters", [m_kal], {})
    assert current_entry is not None

    t1 = NOW - timedelta(hours=3)
    t2 = NOW - timedelta(minutes=15)
    readings = [
        _snap(kal_outs[0].id, t1, 0.60),
        _snap(kal_outs[1].id, t1, 0.50, bid=0.0, ask=0.999),
        _snap(kal_outs[2].id, t1, 0.40),
        _snap(kal_outs[3].id, t1, 0.20),
        _snap(kal_outs[4].id, t1, 0.20),
        _snap(kal_outs[5].id, t1, 0.20),
        _snap(kal_outs[0].id, t2, 0.60),
        _snap(kal_outs[1].id, t2, 0.40),
        _snap(kal_outs[2].id, t2, 0.40),
        _snap(kal_outs[3].id, t2, 0.20),
        _snap(kal_outs[4].id, t2, 0.20),
        _snap(kal_outs[5].id, t2, 0.20),
    ]

    result = build_golf_blended_timeline(
        "masters",
        [m_kal],
        current_entry,
        readings,
        build_entry=lambda k, mkts, snaps: golf_route._build_one_tournament(
            k, [golf_route._AsOfMarket(m, snaps) for m in mkts], {}
        ),
        match_key_fn=golf_route._match_key,
        top=10,
        hours=24,
        commence_time=m_kal.commence_time,
        now=NOW,
    )

    assert len(result["timeline"]) == 2
    assert "Rory McIlroy" not in result["timeline"][0]["outcomes"]
    latest = result["timeline"][-1]["outcomes"]
    current_by_name = {o["name"]: o["current_probability"] for o in result["outcomes"]}
    assert latest["Scottie Scheffler"] == pytest.approx(0.30, abs=1e-4)
    assert latest["Scottie Scheffler"] == pytest.approx(current_by_name["Scottie Scheffler"], abs=1e-4)


def test_full_range_enforces_90d_floor_and_caps_buckets():
    floor = history_fetch_floor(
        NOW,
        hours=8760,
        full_range=True,
        max_reading_age=timedelta(hours=48),
    )
    assert floor == NOW - timedelta(days=GOLF_TIMELINE_FULL_MAX_DAYS, hours=48)

    # A 90-day hourly span (~2,160h) must widen bucket_seconds so <= 240 points exist.
    widened = choose_bucket_seconds(90 * 86400, started=False)
    assert (90 * 86400) / widened <= GOLF_TIMELINE_MAX_BUCKETS

    dg_outs = [
        _outcome("Scottie Scheffler", 0.45),
        _outcome("Rory McIlroy", 0.35),
        _outcome("Xander Schauffele", 0.20),
    ]
    m_dg = _market(501, "datagolf", "datagolf:pga:masters:win", dg_outs)
    current_entry = golf_route._build_one_tournament("masters", [m_dg], {})
    assert current_entry is not None

    # Create dense snapshots spanning 120 days; >90d must be excluded by the 90d floor
    # and the remaining 90d must cap at <= 240 points.
    readings = []
    for day_offset in range(120):
        for hour_step in (0, 6, 12, 18):
            ts = NOW - timedelta(days=day_offset, hours=hour_step)
            for idx, o in enumerate(dg_outs):
                readings.append(_snap(o.id, ts, o.current_probability))

    result = build_golf_blended_timeline(
        "masters",
        [m_dg],
        current_entry,
        readings,
        build_entry=lambda k, mkts, snaps: golf_route._build_one_tournament(
            k, [golf_route._AsOfMarket(m, snaps) for m in mkts], {}
        ),
        match_key_fn=golf_route._match_key,
        top=10,
        hours=24,
        full_range=True,
        commence_time=NOW + timedelta(days=7),
        is_live=False,
        now=NOW,
    )

    assert 1 <= len(result["timeline"]) <= GOLF_TIMELINE_MAX_BUCKETS
    assert result["actual_hours"] <= GOLF_TIMELINE_FULL_MAX_DAYS * 24
    earliest_bucket = datetime.fromisoformat(result["timeline"][0]["timestamp"])
    # Snapshot captured 120d ago must not extend the chart past the 90d cutoff.
    assert earliest_bucket >= NOW - timedelta(days=GOLF_TIMELINE_FULL_MAX_DAYS, hours=24)


class _ScalarUniqueResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def unique(self):
        return self

    def all(self):
        return self._rows

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class _RowsResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeAsyncDB:
    def __init__(self, markets: list, snapshot_rows: list):
        self._markets = markets
        self._snapshot_rows = snapshot_rows
        self.calls = 0
        self.rollbacks = 0

    async def rollback(self):
        self.rollbacks += 1

    async def execute(self, stmt, *args, **kwargs):
        self.calls += 1
        sql_str = str(stmt)
        if "max(" in sql_str.lower() and "futures_odds_snapshots" in sql_str.lower():
            max_ts = max((r.captured_at for r in self._snapshot_rows), default=None)
            return _ScalarUniqueResult([max_ts])
        if "futures_odds_snapshots" in sql_str:
            return _RowsResult(self._snapshot_rows)
        if "futures_markets.canonical_market_key =" in sql_str:
            return _ScalarUniqueResult([])
        if "futures_markets" in sql_str:
            return _ScalarUniqueResult(self._markets)
        return _ScalarUniqueResult([])


class _FakeRedis:
    def __init__(self):
        self.store: dict[str, tuple[str, int | None]] = {}

    async def get(self, key: str):
        hit = self.store.get(key)
        return hit[0] if hit else None

    async def set(self, key: str, value: str, ex: int | None = None):
        self.store[key] = (value, ex)
        return True


@pytest.mark.asyncio
async def test_route_offloads_to_thread_and_caches_per_slug_and_params(monkeypatch):
    dg_outs = [
        _outcome("Scottie Scheffler", 0.50),
        _outcome("Rory McIlroy", 0.30),
        _outcome("Xander Schauffele", 0.20),
    ]
    kal_outs = [
        _outcome("Scottie Scheffler", 0.30),
        _outcome("Rory McIlroy", 0.40),
        _outcome("Xander Schauffele", 0.30),
    ]
    m_dg = _market(301, "datagolf", "datagolf:pga:masters:win", dg_outs)
    m_kal = _market(302, "kalshi", "KXMASTERS-26", kal_outs)
    tourn_entry = golf_route._build_one_tournament("masters", [m_dg, m_kal], {})
    assert tourn_entry is not None
    tourn_entry["slug"] = "the-masters"
    tourn_entry["schedule_status"] = "in-progress"

    open_flag = {"open": True}
    get_golf_calls = 0

    async def fake_get_golf(db=None):
        nonlocal get_golf_calls
        get_golf_calls += 1
        return {"tournaments": [tourn_entry] if open_flag["open"] else []}

    async def fake_completed(slug, db, golf_data=None):
        if slug == "completed-masters":
            return {
                "name": "The Masters Tournament",
                "slug": "completed-masters",
                "key": "masters",
                "start_date": "2026-04-09",
                "commence_time": "2026-04-09T12:00:00+00:00",
                "schedule_status": "completed",
                "golfers": [
                    {"name": "Scottie Scheffler", "probability": 1.0, "won": True},
                    {"name": "Rory McIlroy", "probability": 0.0, "won": False},
                    {"name": "Xander Schauffele", "probability": 0.0, "won": False},
                ],
                "_all_golfers": [
                    {"name": "Scottie Scheffler", "probability": 1.0, "won": True},
                    {"name": "Rory McIlroy", "probability": 0.0, "won": False},
                    {"name": "Xander Schauffele", "probability": 0.0, "won": False},
                ],
                "market_ids": [301, 302],
                "market_names": [m_dg.name, m_kal.name],
                "market_sources": ["datagolf", "kalshi"],
            }
        return None

    now = datetime.now(timezone.utc)
    t_recent = now - timedelta(minutes=20)
    snap_rows = [
        SimpleNamespace(
            outcome_id=o.id,
            captured_at=t_recent,
            valid_until=t_recent + timedelta(hours=2),
            probability=o.current_probability,
            yes_bid=o.current_yes_bid,
            yes_ask=o.current_yes_ask,
        )
        for o in dg_outs + kal_outs
    ]

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf)
    monkeypatch.setattr(golf_route, "_build_completed_tournament", fake_completed)

    fake_redis = _FakeRedis()

    async def fake_shared_redis():
        return fake_redis

    monkeypatch.setattr(request_cache, "get_shared_async_redis", fake_shared_redis)

    to_thread_calls: list[tuple[bool, int]] = []
    real_to_thread = asyncio.to_thread

    async def spy_to_thread(func, *args, **kwargs):
        winner_mkts = args[1]
        to_thread_calls.append(
            (all(isinstance(m, DetachedMarket) for m in winner_mkts), len(winner_mkts))
        )
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(golf_route.asyncio, "to_thread", spy_to_thread)

    fake_db = _FakeAsyncDB([m_dg, m_kal], snap_rows)

    async def override_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r1 = await ac.get("/api/golf/tournaments/the-masters/probability-timeline")
            assert r1.status_code == 200
            assert r1.headers.get("X-Timeline-Cache") == "miss_built"
            body = r1.json()
            assert body["source"] == "blend"
            assert body["bucket_seconds"] == 900
            assert len(body["timeline"]) == 1
            assert body["timeline"][0]["outcomes"]["Scottie Scheffler"] == pytest.approx(0.40, abs=1e-4)
            assert len(to_thread_calls) == 1
            assert to_thread_calls[0][0] is True  # DetachedMarket only, zero ORM off-thread
            assert len(fake_redis.store) == 1
            assert next(iter(fake_redis.store.values()))[1] == 120  # Live TTL

            # Second identical request hits L0 cache without touching DB or get_golf
            r2 = await ac.get("/api/golf/tournaments/the-masters/probability-timeline")
            assert r2.status_code == 200
            assert r2.headers.get("X-Timeline-Cache") == "l0_hit"
            assert get_golf_calls == 1

            # Clear L0 only -> hits Redis tier
            reset_timeline_cache_for_tests()
            r3 = await ac.get("/api/golf/tournaments/the-masters/probability-timeline")
            assert r3.status_code == 200
            assert r3.headers.get("X-Timeline-Cache") == "redis_hit"
            assert get_golf_calls == 1

            # Different parameters miss and cache under their own key
            r_top5 = await ac.get(
                "/api/golf/tournaments/the-masters/probability-timeline",
                params={"top": 5, "range": "full"},
            )
            assert r_top5.status_code == 200
            assert r_top5.headers.get("X-Timeline-Cache") == "miss_built"
            assert get_golf_calls == 2
            assert len(fake_redis.store) == 2

            open_flag["open"] = False
            r_done = await ac.get("/api/golf/tournaments/completed-masters/probability-timeline")
            assert r_done.status_code == 200
            assert len(r_done.json()["timeline"]) == 1
            # Completed tournament gets 3600s TTL; idle open tournament gets 600s TTL
            ttls = [ttl for _, ttl in fake_redis.store.values()]
            assert GOLF_TIMELINE_CACHE_TTL_COMPLETED_S in ttls

            open_flag["open"] = True
            tourn_entry["schedule_status"] = "upcoming"
            tourn_entry["slug"] = "upcoming-masters"
            r_idle = await ac.get("/api/golf/tournaments/upcoming-masters/probability-timeline")
            assert r_idle.status_code == 200
            ttls_idle = [ttl for _, ttl in fake_redis.store.values()]
            assert GOLF_TIMELINE_CACHE_TTL_IDLE_S in ttls_idle

            r_404 = await ac.get("/api/golf/tournaments/no-such-tournament/probability-timeline")
            assert r_404.status_code == 404
    finally:
        app.dependency_overrides.pop(get_db, None)


def _play_and_pre_readings(
    *,
    commence: datetime,
    pre_days: int,
    pre_step_hours: int,
    play_days: int,
    dg_outs: list,
    kal_outs: list,
) -> tuple[list[SnapshotReading], datetime]:
    readings: list[SnapshotReading] = []
    # Pre-tee snapshots strictly before first tee
    for h in range(pre_days * 24, 0, -pre_step_hours):
        ts = commence - timedelta(hours=h)
        shift = 0.01 * ((h % 3) - 1)
        for o in dg_outs + kal_outs:
            p = min(0.95, max(0.05, round(o.current_probability + shift, 4)))
            readings.append(_snap(o.id, ts, p))

    # Play snapshots every 15 minutes from commence through commence + play_days
    last_ts = commence
    for m in range(0, play_days * 24 * 60 + 1, 15):
        ts = commence + timedelta(minutes=m)
        last_ts = ts
        shift = 0.005 * ((m // 15) % 4)
        for idx, o in enumerate(dg_outs + kal_outs):
            delta = shift if idx % 3 == 0 else (-shift / 2.0)
            p = min(0.95, max(0.05, round(o.current_probability + delta, 4)))
            readings.append(_snap(o.id, ts, p))
    return readings, last_ts


def test_play_keeps_15m_steps_for_14d_and_300d_markets():
    dg_outs = [
        _outcome("Scottie Scheffler", 0.45),
        _outcome("Rory McIlroy", 0.35),
        _outcome("Xander Schauffele", 0.20),
    ]
    kal_outs = [
        _outcome("Scottie Scheffler", 0.40),
        _outcome("Rory McIlroy", 0.35),
        _outcome("Xander Schauffele", 0.25),
    ]
    m_dg = _market(701, "datagolf", "datagolf:pga:masters:win", dg_outs)
    m_kal = _market(702, "kalshi", "KXMASTERS-26", kal_outs)
    current_entry = golf_route._build_one_tournament("masters", [m_dg, m_kal], {})
    assert current_entry is not None

    # Case A: 14-day market (10d pre-tee + 4d play at 15m)
    commence_14 = NOW - timedelta(days=4)
    readings_14, end_14 = _play_and_pre_readings(
        commence=commence_14,
        pre_days=10,
        pre_step_hours=1,
        play_days=4,
        dg_outs=dg_outs,
        kal_outs=kal_outs,
    )
    res_14 = build_golf_blended_timeline(
        "masters",
        [m_dg, m_kal],
        current_entry,
        readings_14,
        build_entry=lambda k, mkts, snaps: golf_route._build_one_tournament(
            k, [golf_route._AsOfMarket(m, snaps) for m in mkts], {}
        ),
        match_key_fn=golf_route._match_key,
        top=10,
        hours=168,
        full_range=True,
        commence_time=commence_14,
        is_live=True,
        now=end_14 + timedelta(hours=1),
    )
    assert res_14["bucket_seconds"] == GOLF_TIMELINE_PLAY_BUCKET_SECONDS
    ts_14 = [datetime.fromisoformat(p["timestamp"]) for p in res_14["timeline"]]
    play_ts_14 = [t for t in ts_14 if t >= commence_14]
    pre_ts_14 = [t for t in ts_14 if t < commence_14]
    assert len(play_ts_14) >= 4 * 96
    assert all(
        (play_ts_14[i] - play_ts_14[i - 1]).total_seconds() == 900
        for i in range(1, len(play_ts_14))
    )
    assert 1 <= len(pre_ts_14) <= GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS
    assert all(
        (pre_ts_14[i] - pre_ts_14[i - 1]).total_seconds() >= 3600
        for i in range(1, len(pre_ts_14))
    )

    # Case B: 300-day market (296d pre-tee + 4d play at 15m)
    commence_300 = NOW - timedelta(days=4)
    readings_300, end_300 = _play_and_pre_readings(
        commence=commence_300,
        pre_days=296,
        pre_step_hours=6,
        play_days=4,
        dg_outs=dg_outs,
        kal_outs=kal_outs,
    )
    res_300 = build_golf_blended_timeline(
        "masters",
        [m_dg, m_kal],
        current_entry,
        readings_300,
        build_entry=lambda k, mkts, snaps: golf_route._build_one_tournament(
            k, [golf_route._AsOfMarket(m, snaps) for m in mkts], {}
        ),
        match_key_fn=golf_route._match_key,
        top=10,
        hours=168,
        full_range=True,
        commence_time=commence_300,
        is_live=True,
        now=end_300 + timedelta(hours=1),
    )
    assert res_300["bucket_seconds"] == GOLF_TIMELINE_PLAY_BUCKET_SECONDS
    ts_300 = [datetime.fromisoformat(p["timestamp"]) for p in res_300["timeline"]]
    play_ts_300 = [t for t in ts_300 if t >= commence_300]
    pre_ts_300 = [t for t in ts_300 if t < commence_300]
    assert len(play_ts_300) >= 4 * 96
    assert all(
        (play_ts_300[i] - play_ts_300[i - 1]).total_seconds() == 900
        for i in range(1, len(play_ts_300))
    )
    assert 1 <= len(pre_ts_300) <= GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS
    assert all(
        (pre_ts_300[i] - pre_ts_300[i - 1]).total_seconds() >= 3600
        for i in range(1, len(pre_ts_300))
    )


@pytest.mark.asyncio
async def test_finished_tournament_timeline_invariant_across_1_60_100_300_days(monkeypatch):
    dg_outs = [
        _outcome("Scottie Scheffler", 0.50),
        _outcome("Rory McIlroy", 0.30),
        _outcome("Xander Schauffele", 0.20),
    ]
    kal_outs = [
        _outcome("Scottie Scheffler", 0.40),
        _outcome("Rory McIlroy", 0.35),
        _outcome("Xander Schauffele", 0.25),
    ]
    m_dg = _market(801, "datagolf", "datagolf:pga:masters:win", dg_outs)
    m_kal = _market(802, "kalshi", "KXMASTERS-26", kal_outs)
    current_entry = golf_route._build_one_tournament("masters", [m_dg, m_kal], {})
    assert current_entry is not None

    commence = datetime(2031, 1, 10, 12, 0, tzinfo=timezone.utc)
    readings, final_putt = _play_and_pre_readings(
        commence=commence,
        pre_days=10,
        pre_step_hours=2,
        play_days=4,
        dg_outs=dg_outs,
        kal_outs=kal_outs,
    )

    baseline = None
    for offset_days in (1, 60, 100, 300):
        res = build_golf_blended_timeline(
            "masters",
            [m_dg, m_kal],
            current_entry,
            readings,
            build_entry=lambda k, mkts, snaps: golf_route._build_one_tournament(
                k, [golf_route._AsOfMarket(m, snaps) for m in mkts], {}
            ),
            match_key_fn=golf_route._match_key,
            top=10,
            hours=168,
            full_range=True,
            commence_time=commence,
            is_live=False,
            now=final_putt + timedelta(days=offset_days),
        )
        if baseline is None:
            baseline = res
        else:
            assert res["timeline"] == baseline["timeline"]
            assert res["bucket_seconds"] == baseline["bucket_seconds"]
            assert res["actual_hours"] == baseline["actual_hours"]
            assert res["coverage_hours"] == baseline["coverage_hours"]
            assert res["observation_times"] == baseline["observation_times"]

    # Also verify the route reads completed snapshots older than 90 days ago
    # by anchoring its SQL floor to `max(captured_at)` rather than today's clock.
    old_commence = datetime.now(timezone.utc) - timedelta(days=124)
    old_readings, _ = _play_and_pre_readings(
        commence=old_commence,
        pre_days=10,
        pre_step_hours=6,
        play_days=4,
        dg_outs=dg_outs,
        kal_outs=kal_outs,
    )
    old_snap_rows = [
        SimpleNamespace(
            outcome_id=s.outcome_id,
            captured_at=s.captured_at,
            valid_until=s.valid_until,
            probability=s.probability,
            yes_bid=s.yes_bid,
            yes_ask=s.yes_ask,
        )
        for s in old_readings
    ]

    async def fake_get_golf(db=None):
        return {"tournaments": []}

    async def fake_completed(slug, db, golf_data=None):
        return {
            "name": "The Masters Tournament",
            "slug": slug,
            "key": "masters",
            "start_date": old_commence.date().isoformat(),
            "commence_time": old_commence.isoformat(),
            "schedule_status": "completed",
            "golfers": current_entry["golfers"],
            "_all_golfers": current_entry["_all_golfers"],
            "market_ids": [801, 802],
            "market_names": [m_dg.name, m_kal.name],
            "market_sources": ["datagolf", "kalshi"],
        }

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf)
    monkeypatch.setattr(golf_route, "_build_completed_tournament", fake_completed)

    fake_db = _FakeAsyncDB([m_dg, m_kal], old_snap_rows)

    async def override_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get(
                "/api/golf/tournaments/completed-masters/probability-timeline",
                params={"range": "full"},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["bucket_seconds"] == GOLF_TIMELINE_PLAY_BUCKET_SECONDS
            assert len(body["timeline"]) > 300
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_hours_ceiling_clamps_to_90_days_in_floor_builder_and_route():
    capped_floor = history_fetch_floor(
        NOW,
        hours=8760,
        full_range=False,
        max_reading_age=timedelta(hours=48),
    )
    full_floor = history_fetch_floor(
        NOW,
        hours=168,
        full_range=True,
        max_reading_age=timedelta(hours=48),
    )
    assert capped_floor == full_floor

    dg_outs = [
        _outcome("Scottie Scheffler", 0.50),
        _outcome("Rory McIlroy", 0.30),
        _outcome("Xander Schauffele", 0.20),
    ]
    m_dg = _market(901, "datagolf", "datagolf:pga:masters:win", dg_outs)
    current_entry = golf_route._build_one_tournament("masters", [m_dg], {})
    assert current_entry is not None

    readings = [
        _snap(o.id, NOW - timedelta(days=120), o.current_probability)
        for o in dg_outs
    ] + [
        _snap(o.id, NOW - timedelta(days=5), o.current_probability)
        for o in dg_outs
    ]
    res = build_golf_blended_timeline(
        "masters",
        [m_dg],
        current_entry,
        readings,
        build_entry=lambda k, mkts, snaps: golf_route._build_one_tournament(
            k, [golf_route._AsOfMarket(m, snaps) for m in mkts], {}
        ),
        match_key_fn=golf_route._match_key,
        top=10,
        hours=8760,
        full_range=False,
        now=NOW,
    )
    assert res["hours"] == GOLF_TIMELINE_FULL_MAX_HOURS
    assert res["actual_hours"] == GOLF_TIMELINE_FULL_MAX_HOURS
    assert len(res["timeline"]) == 1

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        r_over = await ac.get(
            "/api/golf/tournaments/the-masters/probability-timeline",
            params={"hours": 8760},
        )
        assert r_over.status_code == 422


def test_closed_bucket_cache_reuses_closed_buckets_on_live_refresh():
    dg_outs = [
        _outcome("Scottie Scheffler", 0.50),
        _outcome("Rory McIlroy", 0.30),
        _outcome("Xander Schauffele", 0.20),
    ]
    m_dg = _market(1001, "datagolf", "datagolf:pga:masters:win", dg_outs)
    current_entry = golf_route._build_one_tournament("masters", [m_dg], {})
    assert current_entry is not None

    start = datetime(2031, 4, 10, 12, 0, tzinfo=timezone.utc)
    readings: list[SnapshotReading] = []
    for idx in range(20):
        ts = start + timedelta(minutes=15 * idx)
        shift = 0.005 * (idx % 5)
        readings.append(_snap(dg_outs[0].id, ts, 0.50 + shift))
        readings.append(_snap(dg_outs[1].id, ts, 0.30 - shift / 2.0))
        readings.append(_snap(dg_outs[2].id, ts, 0.20 - shift / 2.0))

    closed_end = start + timedelta(minutes=15 * 20)
    closed_cache = {}
    stats_cold: dict[str, int] = {}
    first = build_golf_blended_timeline(
        "masters",
        [m_dg],
        current_entry,
        readings,
        build_entry=lambda k, mkts, snaps: golf_route._build_one_tournament(
            k, [golf_route._AsOfMarket(m, snaps) for m in mkts], {}
        ),
        match_key_fn=golf_route._match_key,
        top=10,
        hours=24,
        commence_time=start,
        is_live=True,
        closed_bucket_cache=closed_cache,
        build_stats=stats_cold,
        now=closed_end,
    )
    assert len(first["timeline"]) == 20
    assert stats_cold["evaluated"] == 20
    assert stats_cold["reused"] == 0
    assert len(closed_cache) == 20

    # Append 1 new 15-minute tick; reuse all 20 closed buckets and evaluate only 1.
    tick_21 = closed_end
    readings_plus = list(readings) + [
        _snap(dg_outs[0].id, tick_21, 0.54),
        _snap(dg_outs[1].id, tick_21, 0.28),
        _snap(dg_outs[2].id, tick_21, 0.18),
    ]
    stats_warm: dict[str, int] = {}
    warm = build_golf_blended_timeline(
        "masters",
        [m_dg],
        current_entry,
        readings_plus,
        build_entry=lambda k, mkts, snaps: golf_route._build_one_tournament(
            k, [golf_route._AsOfMarket(m, snaps) for m in mkts], {}
        ),
        match_key_fn=golf_route._match_key,
        top=10,
        hours=24,
        commence_time=start,
        is_live=True,
        closed_bucket_cache=closed_cache,
        build_stats=stats_warm,
        now=tick_21 + timedelta(minutes=5),
    )
    cold_ref = build_golf_blended_timeline(
        "masters",
        [m_dg],
        current_entry,
        readings_plus,
        build_entry=lambda k, mkts, snaps: golf_route._build_one_tournament(
            k, [golf_route._AsOfMarket(m, snaps) for m in mkts], {}
        ),
        match_key_fn=golf_route._match_key,
        top=10,
        hours=24,
        commence_time=start,
        is_live=True,
        now=tick_21 + timedelta(minutes=5),
    )
    assert stats_warm["reused"] == 20
    assert stats_warm["evaluated"] == 1
    assert warm["timeline"] == cold_ref["timeline"]


@pytest.mark.asyncio
async def test_q1_market_list_parity_includes_continental_named_winner_market(monkeypatch):
    kal_outs = [
        _outcome("Scottie Scheffler", 0.60),
        _outcome("Rory McIlroy", 0.25),
        _outcome("Xander Schauffele", 0.15),
    ]
    # Contains the word "Continent" which NON_CONTENDER_WINNER_RE filters,
    # whereas `_build_one_tournament` retains it cleanly.
    m_kal = _market(1101, "kalshi", "KXCONT-26", kal_outs, name="Tour Continent Winner")
    tourn_entry = golf_route._build_one_tournament("continent_open", [m_kal], {})
    assert tourn_entry is not None
    tourn_entry["slug"] = "tour-continent-open"
    tourn_entry["schedule_status"] = "in-progress"

    now = datetime.now(timezone.utc)
    t_recent = now - timedelta(minutes=10)
    snap_rows = [
        SimpleNamespace(
            outcome_id=o.id,
            captured_at=t_recent,
            valid_until=t_recent + timedelta(hours=2),
            probability=o.current_probability,
            yes_bid=o.current_yes_bid,
            yes_ask=o.current_yes_ask,
        )
        for o in kal_outs
    ]

    async def fake_get_golf(db=None):
        return {"tournaments": [tourn_entry]}

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf)
    fake_db = _FakeAsyncDB([m_kal], snap_rows)

    async def override_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r = await ac.get("/api/golf/tournaments/tour-continent-open/probability-timeline")
            assert r.status_code == 200
            body = r.json()
            assert len(body["timeline"]) == 1
            assert body["timeline"][-1]["outcomes"]["Scottie Scheffler"] == pytest.approx(0.60, abs=1e-4)
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_q2_bucket_boundary_does_not_bleed_next_bucket_snapshot():
    dg_outs = [
        _outcome("Scottie Scheffler", 0.60),
        _outcome("Rory McIlroy", 0.25),
        _outcome("Xander Schauffele", 0.15),
    ]
    m_dg = _market(1201, "datagolf", "datagolf:pga:masters:win", dg_outs)
    current_entry = golf_route._build_one_tournament("masters", [m_dg], {})
    assert current_entry is not None

    t_1400 = datetime(2031, 4, 12, 14, 0, tzinfo=timezone.utc)
    t_1415 = datetime(2031, 4, 12, 14, 15, tzinfo=timezone.utc)
    readings = [
        _snap(dg_outs[0].id, t_1400, 0.30),
        _snap(dg_outs[1].id, t_1400, 0.45),
        _snap(dg_outs[2].id, t_1400, 0.25),
        _snap(dg_outs[0].id, t_1415, 0.60),
        _snap(dg_outs[1].id, t_1415, 0.25),
        _snap(dg_outs[2].id, t_1415, 0.15),
    ]
    res = build_golf_blended_timeline(
        "masters",
        [m_dg],
        current_entry,
        readings,
        build_entry=lambda k, mkts, snaps: golf_route._build_one_tournament(
            k, [golf_route._AsOfMarket(m, snaps) for m in mkts], {}
        ),
        match_key_fn=golf_route._match_key,
        top=10,
        hours=24,
        commence_time=m_dg.commence_time,
        is_live=True,
        now=t_1415 + timedelta(minutes=20),
    )
    pts = res["timeline"]
    assert len(pts) == 2
    assert pts[0]["timestamp"] == t_1400.isoformat()
    assert pts[0]["outcomes"]["Scottie Scheffler"] == pytest.approx(0.30, abs=1e-4)
    assert pts[1]["timestamp"] == t_1415.isoformat()
    assert pts[1]["outcomes"]["Scottie Scheffler"] == pytest.approx(0.60, abs=1e-4)


def test_prepare_golf_timeline_evaluator_bit_for_bit_parity():
    """Precomputed timeline evaluator matches legacy `_build_one_tournament` bit-for-bit."""

    def _run_parity(tourn_key: str, markets: list, readings: list[SnapshotReading], commence: datetime):
        current_entry = golf_route._build_one_tournament(tourn_key, markets, {})
        assert current_entry is not None
        evaluator = golf_route.prepare_golf_timeline_evaluator(tourn_key, markets)
        fast = build_golf_blended_timeline(
            tourn_key,
            markets,
            current_entry,
            readings,
            evaluate_bucket=evaluator,
            match_key_fn=golf_route._match_key,
            top=10,
            hours=24,
            commence_time=commence,
            is_live=True,
            now=commence + timedelta(minutes=90),
        )
        legacy = build_golf_blended_timeline(
            tourn_key,
            markets,
            current_entry,
            readings,
            build_entry=lambda k, mkts, snaps: golf_route._build_one_tournament(
                k, [golf_route._AsOfMarket(m, snaps) for m in mkts], {}
            ),
            match_key_fn=golf_route._match_key,
            top=10,
            hours=24,
            commence_time=commence,
            is_live=True,
            now=commence + timedelta(minutes=90),
        )
        assert fast["timeline"] == legacy["timeline"]
        assert fast["bucket_seconds"] == legacy["bucket_seconds"]
        assert fast["actual_hours"] == legacy["actual_hours"]

    commence = datetime(2031, 4, 12, 12, 0, tzinfo=timezone.utc)
    dg_outs = [
        _outcome("Scottie Scheffler", 0.42),
        _outcome("Ludvig Åberg", 0.28),
        _outcome("Rory McIlroy", 0.30),
    ]
    kal_outs = [
        _outcome("S. Scheffler", 0.40, bid=0.39, ask=0.41),
        _outcome("Ludvig Aberg", 0.25, bid=0.24, ask=0.26),
        _outcome("Rory McIlroy", 0.25, bid=0.24, ask=0.26),
        _outcome("The Field", 0.10, bid=0.09, ask=0.11),
    ]
    kal_dup_outs = [
        _outcome("Scottie Scheffler", 0.38, bid=0.37, ask=0.39),
        _outcome("Rory McIlroy", 0.32, bid=0.31, ask=0.33),
    ]
    poly_outs = [
        _outcome("Scottie Scheffler", 0.44),
        _outcome("Ludvig Åberg", 0.26),
        _outcome("Rory McIlroy", 0.30),
    ]
    m_dg = _market(1301, "datagolf", "datagolf:pga:masters:win", dg_outs)
    m_kal = _market(1302, "kalshi", "KXMASTERS-26", kal_outs, mutually_exclusive=True)
    m_kal_dup = _market(1303, "kalshi", "KXMASTERS-26-ALT", kal_dup_outs, mutually_exclusive=False)
    m_poly = _market(1304, "polymarket", "pm-masters-win", poly_outs, mutually_exclusive=True)

    b0 = commence + timedelta(minutes=5)
    b1 = commence + timedelta(minutes=20)
    b2 = commence + timedelta(minutes=35)
    stroke_readings = [
        # b0: full 3-source bucket with abbreviated golfer, diacritics, and Field overflow
        _snap(dg_outs[0].id, b0, 0.45),
        _snap(dg_outs[1].id, b0, 0.25),
        _snap(dg_outs[2].id, b0, 0.30),
        _snap(kal_outs[0].id, b0, 0.41, bid=0.40, ask=0.42),
        _snap(kal_outs[1].id, b0, 0.24, bid=0.23, ask=0.25),
        _snap(kal_outs[2].id, b0, 0.25, bid=0.24, ask=0.26),
        _snap(kal_outs[3].id, b0, 0.10, bid=0.09, ask=0.11),
        _snap(kal_dup_outs[0].id, b0, 0.39, bid=0.38, ask=0.40),
        _snap(poly_outs[0].id, b0, 0.44),
        _snap(poly_outs[1].id, b0, 0.26),
        _snap(poly_outs[2].id, b0, 0.30),
        # b1: missing DataGolf on Ludvig + untraded Kalshi empty-book placeholder on Rory
        SnapshotReading(dg_outs[0].id, b1, b1 + timedelta(minutes=10), 0.50, None, None),
        SnapshotReading(dg_outs[1].id, b1, b1 + timedelta(minutes=10), 0.20, None, None),
        SnapshotReading(dg_outs[2].id, b1, b1 + timedelta(minutes=10), 0.30, None, None),
        _snap(kal_outs[0].id, b1, 0.46, bid=0.45, ask=0.47),
        _snap(kal_outs[1].id, b1, 0.22, bid=0.21, ask=0.23),
        _snap(kal_outs[2].id, b1, 0.50, bid=0.01, ask=0.99),  # untraded placeholder
        _snap(kal_outs[3].id, b1, 0.08, bid=0.07, ask=0.09),
        _snap(poly_outs[0].id, b1, 0.48),
        _snap(poly_outs[1].id, b1, 0.22),
        _snap(poly_outs[2].id, b1, 0.30),
        # b2: Polymarket shift without DataGolf update (expired earlier reading)
        _snap(poly_outs[0].id, b2, 0.52),
        _snap(poly_outs[1].id, b2, 0.23),
        _snap(poly_outs[2].id, b2, 0.25),
    ]
    _run_parity("masters", [m_dg, m_kal, m_kal_dup, m_poly], stroke_readings, commence)

    # Case 2: 3-way team match-play (Ryder Cup) uses _out_key ("europe"/"united states"/"tie"),
    # not internal aggregation key ("team:europe").
    rc_outs = [
        _outcome("Europe", 0.45),
        _outcome("United States", 0.43),
        _outcome("Tie", 0.12),
    ]
    m_rc = _market(
        1305,
        "kalshi",
        "KXRYDERCUP-27",
        rc_outs,
        name="2027 Ryder Cup Winner",
        mutually_exclusive=True,
    )
    rc_readings = [
        _snap(rc_outs[0].id, b0, 0.46),
        _snap(rc_outs[1].id, b0, 0.42),
        _snap(rc_outs[2].id, b0, 0.12),
        _snap(rc_outs[0].id, b1, 0.52),
        _snap(rc_outs[1].id, b1, 0.38),
        _snap(rc_outs[2].id, b1, 0.10),
    ]
    _run_parity("ryder_cup", [m_rc], rc_readings, commence)


def _simulate_pg_bucketed_rows(
    raw_readings: list[SnapshotReading],
    *,
    now: datetime,
    commence: datetime,
    hours: int,
    full_range: bool,
    is_completed: bool,
) -> tuple[list[SnapshotReading], datetime | None]:
    """Mirror `_load_golf_timeline_snapshots_pg`'s SQL windowing + bucket selection in Python."""
    if is_completed:
        read_anchor = max(s.captured_at for s in raw_readings)
    else:
        read_anchor = now

    effective_hours = max(1, min(int(hours), GOLF_TIMELINE_FULL_MAX_DAYS * 24))
    window_floor = (
        read_anchor - timedelta(days=GOLF_TIMELINE_FULL_MAX_DAYS)
        if full_range
        else read_anchor - timedelta(hours=effective_hours)
    )
    first_candidates = [
        s.captured_at for s in raw_readings if window_floor <= s.captured_at <= read_anchor
    ]
    first_ts = min(first_candidates) if first_candidates else None

    cutoff, _ah, play_start, play_boundary, pre_step, unstarted_step = resolve_timeline_window_bounds(
        first_ts,
        read_anchor,
        hours=hours,
        full_range=full_range,
        commence_time=commence,
        is_live=False,
        max_buckets=GOLF_TIMELINE_MAX_BUCKETS,
        pre_tee_max_buckets=GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS,
    )
    carry_floor = cutoff - golf_route.PREGAME_READING_MAX_AGE

    out: list[SnapshotReading] = []
    # Q3 carry-in
    by_oid_pre: dict[int, list[SnapshotReading]] = {}
    for s in raw_readings:
        if s.captured_at < cutoff:
            by_oid_pre.setdefault(s.outcome_id, []).append(s)
    for oid, group in by_oid_pre.items():
        latest_pre = max(group, key=lambda r: r.captured_at)
        expiry = latest_pre.valid_until or latest_pre.captured_at
        if expiry >= carry_floor:
            out.append(latest_pre)

    windows: list[tuple[bool, datetime, datetime, int]] = []
    if play_start is None:
        windows.append((True, cutoff, read_anchor, unstarted_step))
    else:
        assert play_boundary is not None
        if cutoff < play_boundary:
            windows.append((False, cutoff, play_boundary, pre_step))
        if play_boundary < play_start and max(cutoff, play_boundary) < play_start:
            windows.append((False, max(cutoff, play_boundary), play_start, 900))
        if max(cutoff, play_start) <= read_anchor:
            windows.append((True, max(cutoff, play_start), read_anchor, 900))

    for inclusive_end, win_start, win_end, step_s in windows:
        buckets: dict[tuple[int, int], SnapshotReading] = {}
        for s in raw_readings:
            in_range = (
                (win_start <= s.captured_at <= win_end)
                if inclusive_end
                else (win_start <= s.captured_at < win_end)
            )
            if not in_range:
                continue
            b_idx = int(s.captured_at.timestamp()) // step_s
            key = (s.outcome_id, b_idx)
            prev = buckets.get(key)
            if prev is None or s.captured_at > prev.captured_at:
                buckets[key] = s
        out.extend(buckets.values())
    return out, first_ts


def test_prebucketed_snapshots_match_raw_dense_2m_with_carry_in_and_non_900s_commence():
    dg_outs = [
        _outcome("Scottie Scheffler", 0.50),
        _outcome("Rory McIlroy", 0.30),
        _outcome("Xander Schauffele", 0.20),
    ]
    m_dg = _market(1401, "datagolf", "datagolf:pga:masters:win", dg_outs)
    current_entry = golf_route._build_one_tournament("masters", [m_dg], {})
    assert current_entry is not None
    evaluator = golf_route.prepare_golf_timeline_evaluator("masters", [m_dg])

    # Non-900s aligned commence time (13:37:00 UTC)
    commence = datetime(2031, 4, 10, 13, 37, 0, tzinfo=timezone.utc)
    finish = commence + timedelta(hours=3)
    now = finish + timedelta(days=5)

    raw_readings: list[SnapshotReading] = []
    # Dense 10-minute ticks across 6d pre-tee so pre_step coarsens above 3600s (~7200s)
    t = commence - timedelta(days=6)
    idx = 0
    while t < commence - timedelta(minutes=30):
        # Leave Rory absent at cutoff start so carry-in is exercised cleanly,
        # and make Xander have an EXPIRED pre-cutoff snapshot later.
        shift = ((idx % 7) - 3) * 0.005
        if t >= commence - timedelta(hours=160) and t != commence - timedelta(days=6):
            raw_readings.append(_snap(dg_outs[0].id, t, 0.50 + shift))
        if t >= commence - timedelta(days=5):
            raw_readings.append(_snap(dg_outs[1].id, t, 0.30 - shift / 2.0))
        if t >= commence - timedelta(hours=150):
            raw_readings.append(_snap(dg_outs[2].id, t, 0.20 - shift / 2.0))
        t += timedelta(minutes=20)
        idx += 1

    # Add snapshots around non-900s [13:30, 13:37) boundary + dense 2m play ticks
    pre_boundary_ts = commence - timedelta(minutes=2)  # 13:35:00Z inside [13:30, 13:37)
    raw_readings.extend([
        _snap(dg_outs[0].id, pre_boundary_ts, 0.52),
        _snap(dg_outs[1].id, pre_boundary_ts, 0.29),
        _snap(dg_outs[2].id, pre_boundary_ts, 0.19),
    ])
    t = commence + timedelta(minutes=1)
    play_idx = 0
    while t <= finish:
        shift = ((play_idx % 9) - 4) * 0.004
        raw_readings.append(_snap(dg_outs[0].id, t, 0.51 + shift))
        raw_readings.append(_snap(dg_outs[1].id, t, 0.29 - shift / 2.0))
        raw_readings.append(_snap(dg_outs[2].id, t, 0.20 - shift / 2.0))
        t += timedelta(minutes=2)
        play_idx += 1

    # Add valid carry-in + expired pre-cutoff snapshot before cutoff (for hours=48)
    cutoff_48 = finish - timedelta(hours=48)
    raw_readings.extend([
        SnapshotReading(
            dg_outs[1].id,
            cutoff_48 - timedelta(hours=6),
            cutoff_48 + timedelta(hours=12),
            0.33,
            None,
            None,
        ),
        SnapshotReading(
            dg_outs[2].id,
            cutoff_48 - timedelta(hours=60),
            cutoff_48 - timedelta(hours=50),  # expired beyond 48h carry-in floor
            0.22,
            None,
            None,
        ),
    ])

    bucketed_readings, pg_first = _simulate_pg_bucketed_rows(
        raw_readings,
        now=now,
        commence=commence,
        hours=48,
        full_range=False,
        is_completed=True,
    )
    assert len(bucketed_readings) < len(raw_readings)

    raw_res = build_golf_blended_timeline(
        "masters",
        [m_dg],
        current_entry,
        raw_readings,
        evaluate_bucket=evaluator,
        match_key_fn=golf_route._match_key,
        top=10,
        hours=48,
        full_range=False,
        commence_time=commence,
        is_live=False,
        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
        now=finish,
    )
    bucketed_res = build_golf_blended_timeline(
        "masters",
        [m_dg],
        current_entry,
        bucketed_readings,
        evaluate_bucket=evaluator,
        match_key_fn=golf_route._match_key,
        top=10,
        hours=48,
        full_range=False,
        commence_time=commence,
        is_live=False,
        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
        now=now,
        window_first_snap_at=pg_first,
    )
    assert bucketed_res["timeline"] == raw_res["timeline"]
    assert bucketed_res["bucket_seconds"] == raw_res["bucket_seconds"]
    assert bucketed_res["actual_hours"] == raw_res["actual_hours"]
    assert bucketed_res["coverage_hours"] == raw_res["coverage_hours"]
    assert bucketed_res["observation_times"] == raw_res["observation_times"]


def test_build_stops_early_on_cancel_event_and_deadline_monotonic():
    dg_outs = [
        _outcome("Scottie Scheffler", 0.50),
        _outcome("Rory McIlroy", 0.30),
        _outcome("Xander Schauffele", 0.20),
    ]
    m_dg = _market(1501, "datagolf", "datagolf:pga:masters:win", dg_outs)
    current_entry = golf_route._build_one_tournament("masters", [m_dg], {})
    assert current_entry is not None
    start = datetime(2031, 4, 10, 12, 0, tzinfo=timezone.utc)
    readings: list[SnapshotReading] = []
    for i in range(25):
        ts = start + timedelta(minutes=15 * i)
        readings.append(_snap(dg_outs[0].id, ts, 0.50 + 0.002 * i))
        readings.append(_snap(dg_outs[1].id, ts, 0.30 - 0.001 * i))
        readings.append(_snap(dg_outs[2].id, ts, 0.20 - 0.001 * i))

    base_eval = golf_route.prepare_golf_timeline_evaluator("masters", [m_dg])
    cancel_ev = threading.Event()
    calls_cancel = 0

    def _eval_cancel(snaps, norm):
        nonlocal calls_cancel
        calls_cancel += 1
        if calls_cancel == 2:
            cancel_ev.set()
        return base_eval(snaps, norm)

    with pytest.raises(GolfTimelineAbortedError) as exc_cancel:
        build_golf_blended_timeline(
            "masters",
            [m_dg],
            current_entry,
            readings,
            evaluate_bucket=_eval_cancel,
            match_key_fn=golf_route._match_key,
            commence_time=start,
            is_live=True,
            now=start + timedelta(minutes=15 * 26),
            cancel_event=cancel_ev,
        )
    assert exc_cancel.value.reason == "client_disconnected"
    assert calls_cancel == 2

    calls_deadline = 0

    def _eval_slow(snaps, norm):
        nonlocal calls_deadline
        calls_deadline += 1
        time.sleep(0.025)
        return base_eval(snaps, norm)

    with pytest.raises(GolfTimelineAbortedError) as exc_dl:
        build_golf_blended_timeline(
            "masters",
            [m_dg],
            current_entry,
            readings,
            evaluate_bucket=_eval_slow,
            match_key_fn=golf_route._match_key,
            commence_time=start,
            is_live=True,
            now=start + timedelta(minutes=15 * 26),
            deadline_monotonic=time.monotonic() + 0.04,
        )
    assert exc_dl.value.reason == "deadline_exceeded"
    assert calls_deadline < 5


@pytest.mark.asyncio
async def test_route_disconnect_aborts_worker_early_returns_503_and_recovers(monkeypatch):
    dg_outs = [
        _outcome("Scottie Scheffler", 0.50),
        _outcome("Rory McIlroy", 0.30),
        _outcome("Xander Schauffele", 0.20),
    ]
    m_dg = _market(1601, "datagolf", "datagolf:pga:masters:win", dg_outs)
    tourn_entry = golf_route._build_one_tournament("masters", [m_dg], {})
    assert tourn_entry is not None
    tourn_entry["slug"] = "the-masters"
    tourn_entry["schedule_status"] = "in-progress"

    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=7)
    snap_rows: list[SimpleNamespace] = []
    for i in range(25):
        ts = start + timedelta(minutes=15 * i)
        snap_rows.extend([
            SimpleNamespace(
                outcome_id=dg_outs[0].id,
                captured_at=ts,
                valid_until=ts + timedelta(hours=2),
                probability=0.50 + 0.002 * i,
                yes_bid=None,
                yes_ask=None,
            ),
            SimpleNamespace(
                outcome_id=dg_outs[1].id,
                captured_at=ts,
                valid_until=ts + timedelta(hours=2),
                probability=0.30 - 0.001 * i,
                yes_bid=None,
                yes_ask=None,
            ),
            SimpleNamespace(
                outcome_id=dg_outs[2].id,
                captured_at=ts,
                valid_until=ts + timedelta(hours=2),
                probability=0.20 - 0.001 * i,
                yes_bid=None,
                yes_ask=None,
            ),
        ])

    async def fake_get_golf(db=None):
        return {"tournaments": [tourn_entry]}

    fake_redis = _FakeRedis()

    async def fake_shared_redis():
        return fake_redis

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf)
    monkeypatch.setattr(request_cache, "get_shared_async_redis", fake_shared_redis)

    orig_prepare = golf_route.prepare_golf_timeline_evaluator
    eval_counter = {"calls": 0}
    simulate_disconnect = {"active": True}

    def wrapped_prepare(tourn_key, tourn_markets):
        inner = orig_prepare(tourn_key, tourn_markets)

        def _slow_eval(snaps, norm):
            eval_counter["calls"] += 1
            if simulate_disconnect["active"]:
                time.sleep(0.06)
            return inner(snaps, norm)

        return _slow_eval

    async def fake_is_disconnected(self) -> bool:
        return simulate_disconnect["active"] and eval_counter["calls"] >= 2

    monkeypatch.setattr(golf_route, "prepare_golf_timeline_evaluator", wrapped_prepare)
    monkeypatch.setattr(Request, "is_disconnected", fake_is_disconnected)

    fake_db = _FakeAsyncDB([m_dg], snap_rows)

    async def override_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_abort = await ac.get("/api/golf/tournaments/the-masters/probability-timeline")
            assert r_abort.status_code == 503
            aborted_calls = eval_counter["calls"]
            assert aborted_calls < 15
            assert len(fake_redis.store) == 0

            # Recover cleanly on the next caller
            simulate_disconnect["active"] = False
            eval_counter["calls"] = 0
            r_ok = await ac.get("/api/golf/tournaments/the-masters/probability-timeline")
            assert r_ok.status_code == 200
            assert len(r_ok.json()["timeline"]) == 25
            assert eval_counter["calls"] == 25
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_singleflight_waiter_returns_503_when_leader_cancels():
    started = asyncio.Event()
    gate = asyncio.Event()

    async def _hanging_leader():
        started.set()
        await gate.wait()
        return {"timeline": []}, False, True

    leader_task = asyncio.create_task(
        get_or_build_cached_timeline(
            "cancelled-leader-slug",
            top=10,
            hours=168,
            history_range="full",
            builder=_hanging_leader,
        )
    )
    await started.wait()

    waiter_task = asyncio.create_task(
        get_or_build_cached_timeline(
            "cancelled-leader-slug",
            top=10,
            hours=168,
            history_range="full",
            builder=_hanging_leader,
            coalesce_timeout_s=2.0,
        )
    )
    await asyncio.sleep(0.02)
    leader_task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await leader_task
    with pytest.raises(GolfTimelineAbortedError) as exc_waiter:
        await waiter_task
    assert exc_waiter.value.reason == "leader_cancelled"

    # Singleflight lock is clear; subsequent healthy call builds cleanly
    async def _healthy():
        return {"timeline": [{"timestamp": "ok"}]}, False, True

    payload, state = await get_or_build_cached_timeline(
        "cancelled-leader-slug",
        top=10,
        hours=168,
        history_range="full",
        builder=_healthy,
    )
    assert state == "miss_built"
    assert payload["timeline"] == [{"timestamp": "ok"}]


@pytest.mark.asyncio
async def test_route_statement_timeout_rolls_back_returns_503_and_recovers(monkeypatch):
    dg_outs = [
        _outcome("Scottie Scheffler", 0.50),
        _outcome("Rory McIlroy", 0.30),
        _outcome("Xander Schauffele", 0.20),
    ]
    m_dg = _market(1701, "datagolf", "datagolf:pga:masters:win", dg_outs)
    tourn_entry = golf_route._build_one_tournament("masters", [m_dg], {})
    assert tourn_entry is not None
    tourn_entry["slug"] = "the-masters"
    tourn_entry["schedule_status"] = "in-progress"

    snap_rows = [
        SimpleNamespace(
            outcome_id=o.id,
            captured_at=datetime.now(timezone.utc) - timedelta(minutes=10),
            valid_until=datetime.now(timezone.utc) + timedelta(hours=1),
            probability=o.current_probability,
            yes_bid=None,
            yes_ask=None,
        )
        for o in dg_outs
    ]

    class _TimeoutOnceDB(_FakeAsyncDB):
        def __init__(self, markets, rows):
            super().__init__(markets, rows)
            self._should_timeout = True

        async def execute(self, stmt, *args, **kwargs):
            sql_str = str(stmt)
            if self._should_timeout and "futures_odds_snapshots" in sql_str:
                self._should_timeout = False
                raise asyncio.TimeoutError("simulated statement timeout")
            return await super().execute(stmt, *args, **kwargs)

    async def fake_get_golf(db=None):
        return {"tournaments": [tourn_entry]}

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf)
    fake_db = _TimeoutOnceDB([m_dg], snap_rows)

    async def override_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_fail = await ac.get("/api/golf/tournaments/the-masters/probability-timeline")
            assert r_fail.status_code == 503
            assert fake_db.rollbacks >= 1

            r_ok = await ac.get("/api/golf/tournaments/the-masters/probability-timeline")
            assert r_ok.status_code == 200
            assert len(r_ok.json()["timeline"]) == 1
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_completed_tournament_does_not_retain_closed_bucket_cache(monkeypatch):
    dg_outs = [
        _outcome("Scottie Scheffler", 0.50),
        _outcome("Rory McIlroy", 0.30),
        _outcome("Xander Schauffele", 0.20),
    ]
    m_dg = _market(1801, "datagolf", "datagolf:pga:masters:win", dg_outs)
    tourn_entry = golf_route._build_one_tournament("masters", [m_dg], {})
    assert tourn_entry is not None
    tourn_entry["slug"] = "the-masters"
    tourn_entry["schedule_status"] = "in-progress"

    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=3)
    snap_rows: list[SimpleNamespace] = []
    for i in range(6):
        ts = start + timedelta(minutes=15 * i)
        snap_rows.extend([
            SimpleNamespace(
                outcome_id=dg_outs[0].id,
                captured_at=ts,
                valid_until=ts + timedelta(hours=2),
                probability=0.50 + 0.01 * i,
                yes_bid=None,
                yes_ask=None,
            ),
            SimpleNamespace(
                outcome_id=dg_outs[1].id,
                captured_at=ts,
                valid_until=ts + timedelta(hours=2),
                probability=0.30 - 0.005 * i,
                yes_bid=None,
                yes_ask=None,
            ),
            SimpleNamespace(
                outcome_id=dg_outs[2].id,
                captured_at=ts,
                valid_until=ts + timedelta(hours=2),
                probability=0.20 - 0.005 * i,
                yes_bid=None,
                yes_ask=None,
            ),
        ])

    mode = {"completed": True}

    async def fake_get_golf(db=None):
        return {"tournaments": [] if mode["completed"] else [tourn_entry]}

    async def fake_completed(slug, db, golf_data=None):
        if mode["completed"] and slug == "completed-masters":
            return {
                "name": "The Masters Tournament",
                "slug": "completed-masters",
                "key": "masters",
                "start_date": start.date().isoformat(),
                "commence_time": start.isoformat(),
                "schedule_status": "completed",
                "golfers": tourn_entry["golfers"],
                "_all_golfers": tourn_entry["_all_golfers"],
                "market_ids": [1801],
                "market_names": [m_dg.name],
                "market_sources": ["datagolf"],
            }
        return None

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf)
    monkeypatch.setattr(golf_route, "_build_completed_tournament", fake_completed)
    fake_db = _FakeAsyncDB([m_dg], snap_rows)

    async def override_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_done = await ac.get("/api/golf/tournaments/completed-masters/probability-timeline")
            assert r_done.status_code == 200
            assert len(_l0_closed_buckets_cache) == 0

            mode["completed"] = False
            r_live = await ac.get("/api/golf/tournaments/the-masters/probability-timeline")
            assert r_live.status_code == 200
            assert len(_l0_closed_buckets_cache) == 1
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_route_row_budget_exceeded_rolls_back_returns_503_and_caches_nothing(monkeypatch):
    dg_outs = [
        _outcome("Scottie Scheffler", 0.50),
        _outcome("Rory McIlroy", 0.30),
        _outcome("Xander Schauffele", 0.20),
    ]
    m_dg = _market(1901, "datagolf", "datagolf:pga:masters:win", dg_outs)
    tourn_entry = golf_route._build_one_tournament("masters", [m_dg], {})
    assert tourn_entry is not None
    tourn_entry["slug"] = "the-masters"
    tourn_entry["schedule_status"] = "in-progress"

    snap_rows = [
        SimpleNamespace(
            outcome_id=o.id,
            captured_at=datetime.now(timezone.utc) - timedelta(minutes=10),
            valid_until=datetime.now(timezone.utc) + timedelta(hours=1),
            probability=o.current_probability,
            yes_bid=None,
            yes_ask=None,
        )
        for o in dg_outs
    ]

    async def fake_get_golf(db=None):
        return {"tournaments": [tourn_entry]}

    fake_redis = _FakeRedis()

    async def fake_shared_redis():
        return fake_redis

    loader_state = {"fail": True}

    async def fake_pg_loader(*args, **kwargs):
        if loader_state["fail"]:
            raise GolfTimelineAbortedError("row_budget_exceeded")
        return [
            SnapshotReading(
                r.outcome_id,
                r.captured_at,
                r.valid_until,
                r.probability,
                r.yes_bid,
                r.yes_ask,
            )
            for r in snap_rows
        ], snap_rows[0].captured_at

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf)
    monkeypatch.setattr(request_cache, "get_shared_async_redis", fake_shared_redis)
    monkeypatch.setattr(golf_route, "_is_postgresql_session", lambda _db: True)
    monkeypatch.setattr(golf_route, "_load_golf_timeline_snapshots_pg", fake_pg_loader)

    fake_db = _FakeAsyncDB([m_dg], snap_rows)

    async def override_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_fail = await ac.get("/api/golf/tournaments/the-masters/probability-timeline")
            assert r_fail.status_code == 503
            assert fake_db.rollbacks >= 1
            assert len(fake_redis.store) == 0

            loader_state["fail"] = False
            r_ok = await ac.get("/api/golf/tournaments/the-masters/probability-timeline")
            assert r_ok.status_code == 200
            assert len(r_ok.json()["timeline"]) == 1
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_resolve_golf_timeline_commence_dt_ignores_stale_listing_date():
    now = datetime(2026, 11, 28, 20, 0, tzinfo=timezone.utc)
    # Ryder Cup has 2027 start_date but an older 2026 market listing commence_time.
    ryder = {
        "start_date": "2027-09-17",
        "commence_time": "2026-08-28T00:00:00+00:00",
        "schedule_status": None,
    }
    resolved = golf_route._resolve_golf_timeline_commence_dt(
        ryder, now=now, is_completed=False
    )
    assert resolved == datetime(2027, 9, 17, 0, 0, tzinfo=timezone.utc)

    # Upcoming tournament without start_date ignores an older market listing commence_time.
    upcoming_no_start = {
        "start_date": None,
        "commence_time": "2026-08-28T00:00:00+00:00",
        "schedule_status": "upcoming",
    }
    assert (
        golf_route._resolve_golf_timeline_commence_dt(
            upcoming_no_start, now=now, is_completed=False
        )
        is None
    )

    # Upcoming tournament with future start_date returns future start_date even with stale listing date.
    upcoming_future = {
        "start_date": "2027-09-17",
        "commence_time": "2026-08-28T00:00:00+00:00",
        "schedule_status": "upcoming",
    }
    assert golf_route._resolve_golf_timeline_commence_dt(
        upcoming_future, now=now, is_completed=False
    ) == datetime(2027, 9, 17, 0, 0, tzinfo=timezone.utc)

    # Upcoming tournament on tee-off day preserves later tee-off commence_time.
    upcoming_today = {
        "start_date": "2026-11-28",
        "commence_time": "2026-11-28T23:00:00+00:00",
        "schedule_status": "upcoming",
    }
    assert golf_route._resolve_golf_timeline_commence_dt(
        upcoming_today, now=now, is_completed=False
    ) == datetime(2026, 11, 28, 23, 0, tzinfo=timezone.utc)

    # Same-day tee-off preserves sub-day commence_time.
    masters = {
        "start_date": "2026-04-09",
        "commence_time": "2026-04-09T12:15:00+00:00",
        "schedule_status": "completed",
    }
    resolved_m = golf_route._resolve_golf_timeline_commence_dt(
        masters, now=now, is_completed=True
    )
    assert resolved_m == datetime(2026, 4, 9, 12, 15, tzinfo=timezone.utc)


def test_active_timeline_markets_excludes_ryder_cup_captain_and_props():
    m_team = _market(
        7001,
        "kalshi",
        "KXRYDER-27",
        [_outcome("Team Europe", 0.56), _outcome("Team USA", 0.40), _outcome("Tie", 0.04)],
        name="2027 Ryder Cup Winner",
    )
    m_cap = _market(
        7002,
        "kalshi",
        "KXRYDERCAP-27",
        [_outcome("Tiger Woods", 0.6), _outcome("Webb Simpson", 0.4)],
        name="U.S. Team Captain at 2027 Ryder Cup",
    )
    m_bin = _market(
        7003,
        "kalshi",
        "KXRYDERBIN-27",
        [_outcome("Yes", 0.25), _outcome("No", 0.75)],
        name="Ryder Cup Individual Binary",
    )
    m_side = _market(
        7004,
        "kalshi",
        "KXRYDERLEAD-27",
        [
            _outcome("Scottie Scheffler", 0.35),
            _outcome("Rory McIlroy", 0.35),
            _outcome("Jon Rahm", 0.30),
        ],
        name="2027 Ryder Cup Top Point Scorer",
    )
    assert golf_route._NON_WINNER_MARKET_RE.search(m_side.name) is None
    active = golf_route._active_timeline_markets(
        "ryder_cup",
        [
            detach_winner_market(m_team),
            detach_winner_market(m_cap),
            detach_winner_market(m_bin),
            detach_winner_market(m_side),
        ],
    )
    assert [m.id for m in active] == [7001]


def test_plan_probe_eval_times_skips_empty_prefix_when_first_snap_at_given():
    commence = datetime(2031, 4, 10, 12, 0, tzinfo=timezone.utc)
    finish = commence + timedelta(hours=4)
    cutoff = finish - timedelta(days=7)
    first_pre = commence - timedelta(hours=6)

    _, _, play_start, play_boundary, pre_step, unstarted_step = resolve_timeline_window_bounds(
        first_pre,
        finish,
        hours=168,
        full_range=True,
        commence_time=commence,
        is_live=False,
    )
    pre_evals, play_evals = plan_probe_eval_times(
        cutoff,
        finish,
        play_start=play_start,
        play_boundary=play_boundary,
        pre_step=pre_step,
        unstarted_step=unstarted_step,
        first_snap_at=first_pre,
    )
    assert pre_evals
    assert min(pre_evals) > first_pre
    assert commence in pre_evals
    assert play_evals

    # When first snapshot is already after play starts, pre_evals is empty.
    late_first = commence + timedelta(minutes=30)
    pre_late, play_late = plan_probe_eval_times(
        cutoff,
        finish,
        play_start=play_start,
        play_boundary=play_boundary,
        pre_step=pre_step,
        unstarted_step=unstarted_step,
        first_snap_at=late_first,
    )
    assert pre_late == []
    assert play_late


def test_drawn_only_and_anchors_match_oracle_through_sunday_surge():
    weights = [1.0 / ((i + 1) ** 0.85) for i in range(100)]
    w_sum = sum(weights)
    outs = []
    golfers = []
    for i in range(100):
        name = f"Player Surge {i + 1:03d}"
        end_p = 0.85 if i == 0 else (0.08 if i == 1 else (0.07 / 98))
        outs.append(_outcome(name, round(end_p, 6)))
        golfers.append({"name": name, "probability": round(end_p, 6), "rendered_percent": round(end_p * 100)})

    m = _market(7101, "datagolf", "datagolf:pga:test:win", outs, name="Test Surge Winner")
    detached = [detach_winner_market(m)]
    plain_entry = {
        "key": "test_surge",
        "name": "Test Surge",
        "market_ids": [7101],
        "market_sources": ["datagolf"],
        "golfers": golfers[:50],
        "_all_golfers": golfers,
    }

    commence = datetime(2031, 7, 10, 12, 0, tzinfo=timezone.utc)
    finish = commence + timedelta(hours=24)
    stamps = [commence - timedelta(hours=24 - 4 * i) for i in range(6)]
    stamps += [commence + timedelta(hours=i) for i in range(25)]

    all_readings: list[SnapshotReading] = []
    for step_idx, ts in enumerate(stamps):
        frac = step_idx / max(1, len(stamps) - 1)
        for i, o in enumerate(detached[0].outcomes):
            p0 = weights[i] / w_sum
            if i == 0:
                p = p0 * (1.0 - frac) + 0.85 * frac
            elif i == 1:
                p = p0 * (1.0 - frac) + 0.08 * frac
            else:
                p = max(0.0005, p0 * (1.0 - 0.9 * frac))
            all_readings.append(SnapshotReading(o.id, ts, ts + timedelta(hours=6), round(p, 6), None, None))

    drawn_ids, rest_ids = select_drawn_outcome_ids(
        detached,
        golfers,
        top=10,
        match_key_fn=golf_route._match_key,
    )
    drawn_set = set(drawn_ids)
    drawn_readings = [r for r in all_readings if r.outcome_id in drawn_set]
    rest_readings = [r for r in all_readings if r.outcome_id not in drawn_set]

    anchor_ats = [stamps[1] + timedelta(minutes=1), commence + timedelta(minutes=1), finish + timedelta(microseconds=1)]
    anchors = golf_route.compute_golf_anchor_summaries(
        "test_surge",
        detached,
        anchor_ats,
        drawn_readings,
        rest_readings,
        drawn_ids,
        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
    )
    assert len(anchors) == 3

    oracle_res = build_golf_blended_timeline(
        "test_surge",
        detached,
        plain_entry,
        all_readings,
        evaluate_bucket=golf_route.prepare_golf_timeline_evaluator("test_surge", detached),
        match_key_fn=golf_route._match_key,
        top=10,
        hours=168,
        full_range=True,
        commence_time=commence,
        is_live=False,
        now=finish + timedelta(days=1),
    )
    drawn_res = build_golf_blended_timeline(
        "test_surge",
        detached,
        plain_entry,
        drawn_readings,
        evaluate_bucket=golf_route.prepare_golf_timeline_evaluator(
            "test_surge",
            detached,
            anchor_summaries=anchors,
            drawn_outcome_ids=drawn_ids,
        ),
        match_key_fn=golf_route._match_key,
        top=10,
        hours=168,
        full_range=True,
        commence_time=commence,
        is_live=False,
        now=finish + timedelta(days=1),
        pass_eval_at=True,
    )

    assert len(drawn_res["timeline"]) == len(oracle_res["timeline"])
    oracle_map = {pt["timestamp"]: pt["outcomes"] for pt in oracle_res["timeline"]}
    max_delta = 0.0
    for pt in drawn_res["timeline"]:
        or_o = oracle_map[pt["timestamp"]]
        dr_o = pt["outcomes"]
        for k in set(or_o) | set(dr_o):
            max_delta = max(max_delta, abs(float(or_o.get(k, 0.0)) - float(dr_o.get(k, 0.0))))
    assert max_delta <= 0.015
    for k in set(oracle_res["timeline"][-1]["outcomes"]) | set(drawn_res["timeline"][-1]["outcomes"]):
        assert abs(
            float(oracle_res["timeline"][-1]["outcomes"].get(k, 0.0))
            - float(drawn_res["timeline"][-1]["outcomes"].get(k, 0.0))
        ) < 1e-6


@pytest.mark.asyncio
async def test_route_logs_per_statement_telemetry_on_built_aborted_and_timeout(monkeypatch, caplog):
    from sqlalchemy.exc import DBAPIError

    dg_outs = [
        _outcome("Scottie Scheffler", 0.50),
        _outcome("Rory McIlroy", 0.30),
        _outcome("Xander Schauffele", 0.20),
    ]
    m_dg = _market(7201, "datagolf", "datagolf:pga:masters:win", dg_outs)
    tourn_entry = golf_route._build_one_tournament("masters", [m_dg], {})
    assert tourn_entry is not None
    tourn_entry["slug"] = "the-masters"
    tourn_entry["schedule_status"] = "in-progress"

    now = datetime.now(timezone.utc)
    snap_rows = [
        SnapshotReading(
            o.id,
            now - timedelta(minutes=10),
            now + timedelta(hours=1),
            o.current_probability,
            None,
            None,
        )
        for o in dg_outs
    ]

    async def fake_get_golf(db=None):
        return {"tournaments": [tourn_entry]}

    mode = {"state": "ok"}

    async def fake_pg_loader(*args, **kwargs):
        stmt_log = kwargs.get("stmt_log")
        active_stmt = kwargs.get("active_stmt")
        if stmt_log is not None:
            stmt_log.append(("latest", 1, 4.2))
            stmt_log.append(("first", 1, 3.1))
        if mode["state"] == "abort":
            if active_stmt is not None:
                active_stmt["name"] = "probe_play_2"
                active_stmt["t0"] = time.perf_counter()
            raise GolfTimelineAbortedError("deadline_exceeded")
        if mode["state"] == "dbapi":
            if active_stmt is not None:
                active_stmt["name"] = "probe_anchors"
                active_stmt["t0"] = time.perf_counter()
            raise DBAPIError("SELECT 1", {}, Exception("canceling statement due to statement timeout"))
        if stmt_log is not None:
            stmt_log.append(("probe_play", 3, 7.5))
        return snap_rows, snap_rows[0].captured_at

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf)
    monkeypatch.setattr(golf_route, "_is_postgresql_session", lambda _db: True)
    monkeypatch.setattr(golf_route, "_load_golf_timeline_snapshots_pg", fake_pg_loader)

    fake_db = _FakeAsyncDB([m_dg], [])

    async def override_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    caplog.set_level(logging.INFO, logger=golf_route.__name__)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            caplog.clear()
            r_ok = await ac.get("/api/golf/tournaments/the-masters/probability-timeline")
            assert r_ok.status_code == 200
            built_msgs = [r.message for r in caplog.records if "Golf blended timeline built" in r.message]
            assert built_msgs
            assert "sql_ms=" in built_msgs[-1]
            assert "anchor_total=none" in built_msgs[-1]
            assert "stmts=load_markets:1/" in built_msgs[-1]
            assert ",latest:1/4.2ms,first:1/3.1ms,probe_play:3/7.5ms" in built_msgs[-1]

            reset_timeline_cache_for_tests()
            caplog.clear()
            mode["state"] = "abort"
            r_abort = await ac.get("/api/golf/tournaments/the-masters/probability-timeline")
            assert r_abort.status_code == 503
            abort_msgs = [r.message for r in caplog.records if "Golf blended timeline aborted" in r.message]
            assert abort_msgs
            assert "stmt=probe_play_2" in abort_msgs[-1]
            assert "probe_play_2:ERR/" in abort_msgs[-1]

            reset_timeline_cache_for_tests()
            caplog.clear()
            mode["state"] = "dbapi"
            r_dbapi = await ac.get("/api/golf/tournaments/the-masters/probability-timeline")
            assert r_dbapi.status_code == 503
            to_msgs = [r.message for r in caplog.records if "Golf blended timeline timed out" in r.message]
            assert to_msgs
            assert "stmt=probe_anchors" in to_msgs[-1]
            assert "probe_anchors:ERR/" in to_msgs[-1]
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_select_drawn_outcome_ids_initial_matching_is_strict():
    """Full first names sharing an initial must not cross-match; single-letter initials do."""
    m = _market(
        7301,
        "kalshi",
        "KXTEST-27",
        [
            _outcome("Scottie Smith", 0.30),
            _outcome("Sam Smith", 0.05),
            _outcome("Player 001 Lastname", 0.25),
            _outcome("Player 099 Lastname", 0.01),
            _outcome("R. McIlroy", 0.20),
            _outcome("Scottie Scheffler", 0.19),
        ],
        name="Test Initials Winner",
    )
    current_golfers = [
        {"name": "Scottie Smith", "probability": 0.30},
        {"name": "Rory McIlroy", "probability": 0.20},
    ]
    drawn_ids, rest_ids = select_drawn_outcome_ids(
        [detach_winner_market(m)],
        current_golfers,
        top=2,
        match_key_fn=golf_route._match_key,
    )
    by_id = {o.id: o.name for o in m.outcomes}
    assert {by_id[i] for i in drawn_ids} == {"Scottie Smith", "R. McIlroy"}
    assert {by_id[i] for i in rest_ids} == {
        "Sam Smith",
        "Player 001 Lastname",
        "Player 099 Lastname",
        "Scottie Scheffler",
    }

    # Reverse direction: single-letter initial in top slice pulls full name.
    drawn_rev, rest_rev = select_drawn_outcome_ids(
        [detach_winner_market(m)],
        [{"name": "R. McIlroy", "probability": 0.20}],
        top=1,
        match_key_fn=golf_route._match_key,
    )
    assert {by_id[i] for i in drawn_rev} == {"R. McIlroy"}
    m2 = _market(
        7302,
        "datagolf",
        "datagolf:pga:test:win",
        [_outcome("Rory McIlroy", 0.20), _outcome("Rickie McIlroy", 0.02)],
        name="Test Reverse Winner",
    )
    # Wait: if top_slice only has "R. McIlroy", no false match happens unless surnames match too;
    # full names without single-letter initial still never pull each other.
    drawn_m2, _ = select_drawn_outcome_ids(
        [detach_winner_market(m2)],
        [{"name": "Scottie Smith", "probability": 0.30}],
        top=1,
        match_key_fn=golf_route._match_key,
    )
    assert drawn_m2 == []
    assert by_id[rest_rev[0]] in {
        "Scottie Smith",
        "Sam Smith",
        "Player 001 Lastname",
        "Player 099 Lastname",
        "Scottie Scheffler",
    }


def test_golf_timeline_budget_and_threshold_constants_pinned():
    assert golf_route.GOLF_TIMELINE_PG_STATEMENT_TIMEOUT_MS == 5000
    assert golf_route.GOLF_TIMELINE_BUILD_BUDGET_S == 10.0
    assert golf_route.GOLF_TIMELINE_FULL_FIELD_OUTCOME_LIMIT == 45
    assert golf_route.GOLF_TIMELINE_DIVISOR_ANCHOR_COUNT == 6
    assert GOLF_TIMELINE_FINISHED_ANCHOR_COUNT == 10
    assert GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS == 36
    assert GOLF_TIMELINE_CACHE_PREFIX.endswith(":v7:")


@pytest.mark.asyncio
async def test_route_ryder_cup_filters_non_team_winner_markets_and_ignores_stale_listing_date(
    monkeypatch,
):
    m_team = _market(
        7401,
        "kalshi",
        "KXRYDER-27",
        [_outcome("Team Europe", 0.56), _outcome("Team USA", 0.40), _outcome("Tie", 0.04)],
        name="2027 Ryder Cup Winner",
    )
    m_cap = _market(
        7402,
        "kalshi",
        "KXRYDERCAP-27",
        [_outcome("Tiger Woods", 0.60), _outcome("Webb Simpson", 0.40)],
        name="U.S. Team Captain at 2027 Ryder Cup",
    )
    m_side = _market(
        7403,
        "kalshi",
        "KXRYDERLEAD-27",
        [
            _outcome("Scottie Scheffler", 0.35),
            _outcome("Rory McIlroy", 0.35),
            _outcome("Jon Rahm", 0.30),
        ],
        name="2027 Ryder Cup Top Point Scorer",
    )
    assert golf_route._NON_WINNER_MARKET_RE.search(m_side.name) is None

    tourn_entry = golf_route._build_one_tournament("ryder_cup", [m_team], {})
    assert tourn_entry is not None
    tourn_entry["slug"] = "ryder-cup"
    tourn_entry["market_ids"] = [m_team.id, m_cap.id, m_side.id]
    tourn_entry["schedule_status"] = "upcoming"
    tourn_entry["start_date"] = None
    tourn_entry["commence_time"] = "2026-08-28T00:00:00+00:00"

    async def fake_get_golf(db=None):
        return {"tournaments": [tourn_entry]}

    now = datetime.now(timezone.utc)
    team_snaps = [
        SnapshotReading(
            o.id,
            now - timedelta(minutes=15),
            now + timedelta(hours=2),
            o.current_probability,
            o.current_yes_bid,
            o.current_yes_ask,
        )
        for o in m_team.outcomes
    ]
    captured: dict = {}

    async def fake_pg_loader(*args, **kwargs):
        captured["outcome_ids"] = list(kwargs["outcome_ids"])
        captured["commence_dt"] = kwargs["commence_dt"]
        stmt_log = kwargs.get("stmt_log")
        if stmt_log is not None:
            stmt_log.append(("first", 1, 2.0))
            stmt_log.append(("probe_pre", len(team_snaps), 4.0))
        return team_snaps, team_snaps[0].captured_at

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf)
    monkeypatch.setattr(golf_route, "_is_postgresql_session", lambda _db: True)
    monkeypatch.setattr(golf_route, "_load_golf_timeline_snapshots_pg", fake_pg_loader)

    fake_db = _FakeAsyncDB([m_team, m_cap, m_side], [])

    async def override_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r = await ac.get("/api/golf/tournaments/ryder-cup/probability-timeline?range=full")
            assert r.status_code == 200
            body = r.json()
            assert len(body["timeline"]) >= 1
            assert set(captured["outcome_ids"]) == {o.id for o in m_team.outcomes}
            assert captured["commence_dt"] is None
            first_outcomes = body["timeline"][0]["outcomes"]
            assert "Team Europe" in first_outcomes or "Team USA" in first_outcomes
            assert "Scottie Scheffler" not in first_outcomes
            assert "Tiger Woods" not in first_outcomes
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_route_large_155_golfer_field_probes_only_drawn_outcomes_and_six_anchors(
    monkeypatch, caplog
):
    weights = [1.0 / ((i + 1) ** 0.85) for i in range(155)]
    tot_w = sum(weights)
    dg_outs = []
    kal_outs = []
    current_golfers = []
    for i in range(155):
        name = f"Golfer Field {i + 1:03d}"
        end_p = 0.78 if i == 0 else (0.12 if i == 1 else (0.04 if i == 2 else 0.06 / 152))
        dg_outs.append(_outcome(name, round(end_p, 6)))
        kal_outs.append(
            _outcome(
                name,
                round(end_p, 6),
                bid=round(max(0.01, end_p - 0.01), 4),
                ask=round(min(0.99, end_p + 0.01), 4),
            )
        )
        current_golfers.append({"name": name, "probability": round(end_p, 6)})

    m_dg = _market(7501, "datagolf", "datagolf:pga:rsm:win", dg_outs, name="The RSM Classic Winner")
    m_kal = _market(7502, "kalshi", "KXRSM-26", kal_outs, name="The RSM Classic Winner")
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    commence = now - timedelta(days=5)

    tourn_entry = {
        "key": "rsm_classic",
        "name": "The RSM Classic",
        "slug": "the-rsm-classic",
        "market_ids": [7501, 7502],
        "market_sources": ["datagolf", "kalshi"],
        "golfers": current_golfers[:50],
        "_all_golfers": current_golfers,
        "schedule_status": "in-progress",
        "start_date": commence.date().isoformat(),
        "commence_time": commence.isoformat(),
    }

    async def fake_get_golf(db=None):
        return {"tournaments": [tourn_entry]}

    drawn_ids_expected, rest_ids_expected = select_drawn_outcome_ids(
        [detach_winner_market(m_dg), detach_winner_market(m_kal)],
        current_golfers,
        top=20,
        match_key_fn=golf_route._match_key,
        is_team_side_fn=golf_route.is_team_side_name,
        canonical_team_fn=golf_route.canonical_team_side_name,
        is_prop_outcome_fn=golf_route.is_prop_outcome,
    )
    drawn_set = set(drawn_ids_expected)

    eval_candidates = [commence - timedelta(hours=24) + timedelta(hours=2 * k) for k in range(52)]
    anchor_times = pick_anchor_eval_times(
        eval_candidates, play_start=commence, count=GOLF_TIMELINE_DIVISOR_ANCHOR_COUNT
    )
    assert len(anchor_times) == 6

    early_ts = anchor_times[0] - timedelta(minutes=10)
    mid_ts = commence - timedelta(minutes=10)
    late_ts = anchor_times[-1] - timedelta(minutes=10)

    drawn_readings: list[SnapshotReading] = []
    rest_readings: list[SnapshotReading] = []
    for ts, tail_scale in ((early_ts, 1.12), (mid_ts, 0.95), (late_ts, 0.25)):
        frac = 0.0 if ts == early_ts else (0.4 if ts == mid_ts else 1.0)
        for i in range(155):
            base_p = weights[i] / tot_w
            p = (
                round(base_p * (1.0 - frac) + (0.78 if i == 0 else (0.12 if i == 1 else 0.04)) * frac, 6)
                if i < 3
                else round(max(0.0005, base_p * tail_scale), 6)
            )
            for out, bk in ((dg_outs[i], "datagolf"), (kal_outs[i], "kalshi")):
                p_bk = round(min(0.95, p * (1.03 if bk == "kalshi" else 1.0)), 6)
                snap = SnapshotReading(
                    outcome_id=out.id,
                    captured_at=ts,
                    valid_until=ts + timedelta(hours=36),
                    probability=p_bk,
                    yes_bid=round(max(0.01, p_bk - 0.01), 4) if bk == "kalshi" else None,
                    yes_ask=round(min(0.99, p_bk + 0.01), 4) if bk == "kalshi" else None,
                )
                if out.id in drawn_set:
                    drawn_readings.append(snap)
                else:
                    rest_readings.append(snap)

    captured: dict = {}

    async def fake_pg_loader(*args, **kwargs):
        captured["outcome_ids"] = list(kwargs["outcome_ids"])
        captured["drawn_outcome_ids"] = kwargs.get("drawn_outcome_ids")
        captured["anchor_rest_outcome_ids"] = kwargs.get("anchor_rest_outcome_ids")
        a_ats_out = kwargs.get("anchor_eval_ats_out")
        a_rds_out = kwargs.get("anchor_readings_out")
        if a_ats_out is not None and a_rds_out is not None:
            a_ats_out[:] = list(anchor_times)
            a_rds_out.extend(rest_readings)
        captured["anchor_eval_ats_out"] = list(a_ats_out or [])
        stmt_log = kwargs.get("stmt_log")
        if stmt_log is not None:
            stmt_log.append(("latest", 1, 2.0))
            stmt_log.append(("first", 1, 2.0))
            stmt_log.append(("probe_play", len(drawn_readings), 5.0))
            stmt_log.append(("probe_anchors", len(rest_readings), 6.0))
        if kwargs.get("drawn_outcome_ids") is None:
            return [*drawn_readings, *rest_readings], early_ts
        return list(drawn_readings), early_ts

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf)
    monkeypatch.setattr(golf_route, "_is_postgresql_session", lambda _db: True)
    monkeypatch.setattr(golf_route, "_load_golf_timeline_snapshots_pg", fake_pg_loader)

    fake_db = _FakeAsyncDB([m_dg, m_kal], [])

    async def override_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    caplog.set_level(logging.INFO, logger=golf_route.__name__)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            caplog.clear()
            r = await ac.get(
                "/api/golf/tournaments/the-rsm-classic/probability-timeline",
                params={"top": 20, "range": "full"},
            )
            assert r.status_code == 200
            body = r.json()
            assert len(body["timeline"]) >= 1
            assert len(captured["outcome_ids"]) == 310
            assert captured["drawn_outcome_ids"] is not None
            assert len(captured["drawn_outcome_ids"]) == len(drawn_ids_expected) == 40
            assert captured["anchor_rest_outcome_ids"] is not None
            assert len(captured["anchor_rest_outcome_ids"]) == len(rest_ids_expected) == 270
            assert len(captured["anchor_eval_ats_out"]) == 6

            built_msgs = [
                rec.message
                for rec in caplog.records
                if "Golf blended timeline built" in rec.message
            ]
            assert built_msgs
            msg = built_msgs[-1]
            assert "outcomes=40/310" in msg
            m_anc = re.search(r"anchor_total=(\d+\.\d+)\.\.(\d+\.\d+)\(6\)", msg)
            assert m_anc is not None, msg
            assert 0.95 <= float(m_anc.group(1)) < float(m_anc.group(2)) <= 1.50
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_route_finished_155_golfer_field_ranks_by_peak_over_settled_alphabetical_losers(
    monkeypatch, caplog
):
    # Settled field ordered winner first (1.0) then alphabetical 0.0 losers, hiding mid-tournament leaders.
    names = [
        "Marco Winner",
        "A.J. Ewart",
        "Aaron Wise",
        "Adam Hadwin",
        "Ben Griffin",
        "Billy Horschel",
        "Brian Harman",
        "Cameron Young",
        "Chris Kirk",
        "Corey Conners",
        "Xander Leader",
        "Zach Contender",
        "Tommy Runnerup",
        "Viktor Mover",
    ]
    names.extend(f"Zzz Field {i:03d}" for i in range(1, 155 - len(names) + 1))
    assert len(names) == 155

    dg_outs = []
    kal_outs = []
    current_golfers = []
    for i, name in enumerate(names):
        settled_p = 1.0 if i == 0 else 0.0
        o_dg = _outcome(name, settled_p, bid=None, ask=None)
        o_kal = _outcome(name, settled_p, bid=settled_p, ask=settled_p)
        if i == 0:
            o_dg.is_winner = True
            o_kal.is_winner = True
        dg_outs.append(o_dg)
        kal_outs.append(o_kal)
        current_golfers.append({"name": name, "probability": settled_p, "won": i == 0})

    m_dg = _market(7601, "datagolf", "datagolf:pga:rsm:win", dg_outs, name="The RSM Classic Winner")
    m_kal = _market(7602, "kalshi", "KXRSM-25", kal_outs, name="The RSM Classic Winner")
    m_dg.status = "resolved"
    m_kal.status = "resolved"

    commence = datetime(2026, 11, 19, 13, 0, tzinfo=timezone.utc)
    end_date = "2026-11-22"
    m_dg.resolution_date = datetime(2026, 11, 22, 0, 0, tzinfo=timezone.utc)
    m_kal.resolution_date = datetime(2026, 11, 22, 0, 0, tzinfo=timezone.utc)
    tourn_entry = {
        "key": "rsm_classic",
        "name": "The RSM Classic",
        "slug": "the-rsm-classic",
        "market_ids": [7601, 7602],
        "market_sources": ["datagolf", "kalshi"],
        "golfers": current_golfers[:50],
        "_all_golfers": current_golfers,
        "schedule_status": "completed",
        "start_date": "2026-11-19",
        "end_date": end_date,
        "commence_time": commence.isoformat(),
    }

    async def fake_get_golf(db=None):
        return {"tournaments": [tourn_entry]}

    eval_candidates = [commence - timedelta(hours=12) + timedelta(hours=4 * k) for k in range(20)]
    anchor_times = pick_anchor_eval_times(
        eval_candidates, play_start=commence, count=golf_route.GOLF_TIMELINE_FINISHED_ANCHOR_COUNT
    )
    assert len(anchor_times) == 10

    def _prob_for(idx: int, name: str, step: int) -> float:
        if step == len(anchor_times) - 1:
            return 0.995 if name == "Marco Winner" else 0.0005
        if step == 5:
            if name == "Xander Leader":
                return 0.35
            if name == "Zach Contender":
                return 0.25
            if name == "Tommy Runnerup":
                return 0.18
            if name == "Viktor Mover":
                return 0.15
            if name == "Marco Winner":
                return 0.05
            return 0.02 / 150
        if step == 7 and name == "Marco Winner":
            return 0.55
        if name == "Marco Winner":
            return 0.08
        if name in ("Xander Leader", "Zach Contender", "Tommy Runnerup", "Viktor Mover"):
            return 0.06
        return 0.002

    all_readings_by_oid: dict[int, list[SnapshotReading]] = {o.id: [] for o in (*dg_outs, *kal_outs)}
    for step, ats in enumerate(anchor_times):
        ts = ats - timedelta(minutes=5)
        for idx, name in enumerate(names):
            p = _prob_for(idx, name, step)
            for o, bk in ((dg_outs[idx], "datagolf"), (kal_outs[idx], "kalshi")):
                all_readings_by_oid[o.id].append(
                    SnapshotReading(
                        outcome_id=o.id,
                        captured_at=ts,
                        valid_until=ts + timedelta(hours=36),
                        probability=p,
                        yes_bid=max(0.001, p - 0.005) if bk == "kalshi" else None,
                        yes_ask=min(0.999, p + 0.005) if bk == "kalshi" else None,
                    )
                )

    captured: dict = {}

    async def fake_pg_loader(*args, **kwargs):
        captured["end_cap_dt"] = kwargs.get("end_cap_dt")
        fn = kwargs.get("finished_select_drawn_fn")
        assert callable(fn)
        a_ats_out = kwargs["anchor_eval_ats_out"]
        a_rds_out = kwargs["anchor_readings_out"]
        a_ats_out[:] = list(anchor_times)
        for o in (*dg_outs, *kal_outs):
            a_rds_out.extend(all_readings_by_oid[o.id])
        sel_drawn, sel_rest = fn(anchor_times, a_rds_out)
        captured["sel_drawn"] = list(sel_drawn)
        captured["sel_rest"] = list(sel_rest)
        stmt_log = kwargs.get("stmt_log")
        if stmt_log is not None:
            stmt_log.append(("latest_capped", 1, 1.5))
            stmt_log.append(("first", 1, 1.2))
            stmt_log.append(("probe_anchors", len(a_rds_out), 12.0))
            stmt_log.append(("range_play", sum(len(all_readings_by_oid[oid]) for oid in sel_drawn), 8.0))
        drawn_rds = [r for oid in sel_drawn for r in all_readings_by_oid[oid]]
        return drawn_rds, anchor_times[0] - timedelta(minutes=5)

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf)
    monkeypatch.setattr(golf_route, "_is_postgresql_session", lambda _db: True)
    monkeypatch.setattr(golf_route, "_load_golf_timeline_snapshots_pg", fake_pg_loader)

    fake_db = _FakeAsyncDB([m_dg, m_kal], [])

    async def override_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    caplog.set_level(logging.INFO, logger=golf_route.__name__)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            caplog.clear()
            r = await ac.get(
                "/api/golf/tournaments/the-rsm-classic/probability-timeline",
                params={"top": 5, "range": "full"},
            )
            assert r.status_code == 200
            body = r.json()
            assert len(captured["sel_drawn"]) == 10
            assert len(captured["sel_rest"]) == 300

            out_names = [o["name"] for o in body["outcomes"] if o["name"] != "Field"]
            assert out_names == [
                "Marco Winner",
                "Xander Leader",
                "Zach Contender",
                "Tommy Runnerup",
                "Viktor Mover",
            ]
            assert len(body["timeline"]) >= 1
            assert "A.J. Ewart" not in out_names
            assert "Aaron Wise" not in out_names
            assert "Adam Hadwin" not in out_names

            built_msgs = [
                rec.message for rec in caplog.records if "Golf blended timeline built" in rec.message
            ]
            assert built_msgs
            msg = built_msgs[-1]
            assert "outcomes=10/310" in msg
            assert "(10)" in msg
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_route_finished_end_date_caps_post_tournament_datagolf_contamination(monkeypatch):
    # Matches Masters (Apr 6-12) contaminated by subsequent week RBC Heritage snapshots (Apr 16-19).
    outs = [
        _outcome("Scottie Scheffler", 0.99, bid=0.99, ask=0.99),
        _outcome("Rory McIlroy", 0.01, bid=0.01, ask=0.01),
    ]
    outs[0].is_winner = True
    m_dg = _market(7701, "datagolf", "datagolf:pga:masters:win", outs, name="Masters Tournament")
    m_dg.status = "resolved"
    m_dg.resolution_date = datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc)

    commence = datetime(2026, 4, 9, 12, 0, tzinfo=timezone.utc)
    m_dg.commence_time = commence
    tourn_entry = {
        "key": "masters",
        "name": "The Masters",
        "slug": "the-masters",
        "market_ids": [7701],
        "market_sources": ["datagolf"],
        "golfers": [
            {"name": "Scottie Scheffler", "probability": 0.99, "won": True},
            {"name": "Rory McIlroy", "probability": 0.01},
        ],
        "_all_golfers": [
            {"name": "Scottie Scheffler", "probability": 0.99, "won": True},
            {"name": "Rory McIlroy", "probability": 0.01},
        ],
        "schedule_status": "completed",
        "start_date": "2026-04-09",
        "end_date": "2026-04-12",
        "commence_time": commence.isoformat(),
    }

    end_cap, end_day_start = golf_route._resolve_golf_timeline_end_cap(
        tourn_entry, [m_dg], commence_dt=commence, is_completed=True
    )
    assert end_cap == datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)
    assert end_day_start == datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc)

    async def fake_get_golf(db=None):
        return {"tournaments": [tourn_entry]}

    valid_snaps = [
        _snap(outs[0].id, datetime(2026, 4, 10, 14, 0, tzinfo=timezone.utc), 0.45),
        _snap(outs[1].id, datetime(2026, 4, 10, 14, 0, tzinfo=timezone.utc), 0.55),
        _snap(outs[0].id, datetime(2026, 4, 12, 22, 0, tzinfo=timezone.utc), 0.30),
        _snap(outs[1].id, datetime(2026, 4, 12, 22, 0, tzinfo=timezone.utc), 0.70),
        _snap(outs[0].id, datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc), 0.0),
        _snap(outs[1].id, datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc), 1.0),
    ]
    contam_snaps = [
        _snap(outs[0].id, datetime(2026, 4, 16, 14, 0, tzinfo=timezone.utc), 0.25),
        _snap(outs[1].id, datetime(2026, 4, 16, 14, 0, tzinfo=timezone.utc), 0.75),
        _snap(outs[0].id, datetime(2026, 4, 17, 16, 0, tzinfo=timezone.utc), 0.25),
        _snap(outs[1].id, datetime(2026, 4, 17, 16, 0, tzinfo=timezone.utc), 0.75),
    ]
    seen_kwargs: dict = {}

    async def fake_pg_loader(*args, **kwargs):
        seen_kwargs["end_cap_dt"] = kwargs.get("end_cap_dt")
        return [*valid_snaps, *contam_snaps], valid_snaps[0].captured_at

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf)
    monkeypatch.setattr(golf_route, "_is_postgresql_session", lambda _db: True)
    monkeypatch.setattr(golf_route, "_load_golf_timeline_snapshots_pg", fake_pg_loader)

    fake_db = _FakeAsyncDB([m_dg], [])

    async def override_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r = await ac.get(
                "/api/golf/tournaments/the-masters/probability-timeline",
                params={"range": "full"},
            )
            assert r.status_code == 200
            body = r.json()
            assert seen_kwargs["end_cap_dt"] == end_cap
            stamps = [datetime.fromisoformat(pt["timestamp"]) for pt in body["timeline"]]
            assert stamps
            assert all(ts <= end_cap for ts in stamps)
            assert any(ts >= datetime(2026, 4, 12, 12, 0, tzinfo=timezone.utc) for ts in stamps)
            assert any(ts >= datetime(2026, 4, 14, 17, 0, tzinfo=timezone.utc) for ts in stamps)
            assert not any(ts >= datetime(2026, 4, 16, 0, 0, tzinfo=timezone.utc) for ts in stamps)
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_trim_finished_settled_tail_drops_post_victory_flatline_and_preserves_west_coast_finish():
    end_day_start = datetime(2030, 2, 16, 0, 0, tzinfo=timezone.utc)
    # West Coast Sunday tournament still live through Monday 01:30Z, settling at 01:30Z, flat through 05:00Z.
    timeline = [
        {"timestamp": "2030-02-17T00:45:00+00:00", "outcomes": {"Winner": 0.65, "Runner": 0.35}},
        {"timestamp": "2030-02-17T01:15:00+00:00", "outcomes": {"Winner": 0.88, "Runner": 0.12}},
        {"timestamp": "2030-02-17T01:30:00+00:00", "outcomes": {"Winner": 0.995, "Runner": 0.005}},
        {"timestamp": "2030-02-17T01:45:00+00:00", "outcomes": {"Winner": 0.995, "Runner": 0.005}},
        {"timestamp": "2030-02-17T03:00:00+00:00", "outcomes": {"Winner": 0.996, "Runner": 0.004}},
        {"timestamp": "2030-02-17T04:45:00+00:00", "outcomes": {"Winner": 0.996, "Runner": 0.004}},
    ]
    trimmed = trim_finished_settled_tail(list(timeline), end_day_start=end_day_start)
    assert [pt["timestamp"] for pt in trimmed] == [
        "2030-02-17T00:45:00+00:00",
        "2030-02-17T01:15:00+00:00",
        "2030-02-17T01:30:00+00:00",
    ]
    # Moving/non-settled final tick before end_day_start is never trimmed.
    early = [
        {"timestamp": "2030-02-15T20:00:00+00:00", "outcomes": {"Winner": 0.995, "Runner": 0.005}},
        {"timestamp": "2030-02-15T20:15:00+00:00", "outcomes": {"Winner": 0.995, "Runner": 0.005}},
    ]
    assert trim_finished_settled_tail(list(early), end_day_start=end_day_start) == early


def test_small_field_finished_rank_by_peak_ranks_contenders_above_zero_alphabetical():
    names = ["Winner Pro", "Aaron Alpha", "Ben Beta", "Zach Contender", "Tommy Challenger"]
    outs = []
    golfers = []
    for idx, name in enumerate(names):
        p = 1.0 if idx == 0 else 0.0
        o = _outcome(name, p)
        outs.append(o)
        golfers.append({"name": name, "probability": p})

    m = _market(7801, "datagolf", "datagolf:pga:small:win", outs, name="Small Test Open")
    commence = datetime(2030, 7, 10, 12, 0, tzinfo=timezone.utc)
    entry = {
        "key": "small_test",
        "name": "Small Test Open",
        "market_ids": [7801],
        "market_sources": ["datagolf"],
        "golfers": golfers,
        "_all_golfers": golfers,
    }
    snaps = [
        # Pre-tournament and mid-tournament leaderboards where Zach & Tommy peak cleanly.
        _snap(outs[0].id, commence + timedelta(hours=1), 0.15),
        _snap(outs[1].id, commence + timedelta(hours=1), 0.02),
        _snap(outs[2].id, commence + timedelta(hours=1), 0.03),
        _snap(outs[3].id, commence + timedelta(hours=1), 0.50),
        _snap(outs[4].id, commence + timedelta(hours=1), 0.30),
        # Settled finish
        _snap(outs[0].id, commence + timedelta(hours=4), 0.995),
        _snap(outs[1].id, commence + timedelta(hours=4), 0.001),
        _snap(outs[2].id, commence + timedelta(hours=4), 0.001),
        _snap(outs[3].id, commence + timedelta(hours=4), 0.002),
        _snap(outs[4].id, commence + timedelta(hours=4), 0.001),
    ]
    evaluator = golf_route.prepare_golf_timeline_evaluator("small_test", [detach_winner_market(m)])
    payload = build_golf_blended_timeline(
        "small_test",
        [detach_winner_market(m)],
        entry,
        snaps,
        evaluate_bucket=evaluator,
        match_key_fn=golf_route._match_key,
        top=3,
        hours=24,
        full_range=True,
        commence_time=commence,
        is_live=False,
        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
        now=commence + timedelta(hours=5),
        rank_by_peak=True,
    )
    top_names = [o["name"] for o in payload["outcomes"] if o["name"] != "Field"]
    assert top_names == ["Winner Pro", "Zach Contender", "Tommy Challenger"]
    assert "Aaron Alpha" not in top_names


@pytest.mark.asyncio
async def test_timeline_slug_name_patterns_and_schedule_espn_skip(monkeypatch):
    sched_by_key = {
        "rsm_classic": {"key": "rsm_classic", "name": "The RSM Classic"},
        "masters": {"key": "masters", "name": "Masters Tournament"},
        "ryder_cup": {"key": "ryder_cup", "name": "Ryder Cup"},
    }
    assert "%rsm%" in golf_route._timeline_slug_name_patterns("the-rsm-classic", sched_by_key)
    assert "%masters%" in golf_route._timeline_slug_name_patterns("the-masters", sched_by_key)
    assert "%ryder%" in golf_route._timeline_slug_name_patterns("ryder-cup", sched_by_key)
    us_pats = golf_route._timeline_slug_name_patterns("us-open", sched_by_key)
    assert "%u.s. open%" in us_pats and "%uptspt%" in us_pats
    assert "%open championship%" in golf_route._timeline_slug_name_patterns(
        "the-open-championship", sched_by_key
    )
    assert "%aig%" in golf_route._timeline_slug_name_patterns("aig-womens-open", sched_by_key)
    # Generic slug with only short (<3 char) or stop words yields [] so lookup_ident fallback runs cleanly.
    assert golf_route._timeline_slug_name_patterns("fm-championship", sched_by_key) == []

    now = datetime(2031, 8, 15, 12, 0, tzinfo=timezone.utc)
    dg_sched = [
        {"key": "masters", "name": "The Masters", "start_date": "2031-04-08", "end_date": "2031-04-11"},
        {"key": "bmw_championship", "name": "BMW Championship", "start_date": "2031-08-14", "end_date": "2031-08-17"},
    ]
    calls = {"full_sched": 0, "dg_sched": 0}

    async def fake_full_sched():
        calls["full_sched"] += 1
        return dg_sched

    async def fake_dg_sched():
        calls["dg_sched"] += 1
        return dg_sched

    monkeypatch.setattr(golf_route, "_get_golf_schedule", fake_full_sched)
    monkeypatch.setattr(golf_route, "_DEFAULT_GET_GOLF_SCHEDULE_REF", fake_full_sched)
    monkeypatch.setattr(golf_route, "_get_datagolf_schedule", fake_dg_sched)
    monkeypatch.setattr(golf_route, "_espn_golf_cache", {"data": None, "ts": 0})

    # 1. Historical / distant slug skips cold ESPN fetch.
    out_hist = await golf_route._get_timeline_golf_schedule("the-masters", now)
    assert out_hist == dg_sched
    assert calls["dg_sched"] == 1
    assert calls["full_sched"] == 0

    # 2. Active-week slug (+/-2d of start..end) calls _get_golf_schedule().
    out_active = await golf_route._get_timeline_golf_schedule("bmw-championship", now)
    assert out_active == dg_sched
    assert calls["full_sched"] == 1

    # 3. Warm ESPN cache always uses _get_golf_schedule() directly.
    monkeypatch.setattr(golf_route, "_espn_golf_cache", {"data": dg_sched, "ts": time.time()})
    await golf_route._get_timeline_golf_schedule("the-masters", now)
    assert calls["full_sched"] == 2


@pytest.mark.asyncio
async def test_route_small_finished_field_ranks_by_peak_on_both_builder_paths(monkeypatch):
    """Pin #13975: rank_by_peak=is_completed holds on both small-field and drawn-only paths."""
    commence = datetime(2026, 7, 10, 12, 0, tzinfo=timezone.utc)

    # Path A: small finished field (6 golfers <= 45 outcomes), non-PG full-field path.
    small_names = [
        "Marco Winner",
        "Aaron Alpha",
        "Ben Beta",
        "Chris Gamma",
        "Zach Contender",
        "Tommy Challenger",
    ]
    small_outs = []
    small_golfers = []
    for idx, name in enumerate(small_names):
        p = 1.0 if idx == 0 else 0.0
        o = _outcome(name, p)
        if idx == 0:
            o.is_winner = True
        small_outs.append(o)
        small_golfers.append({"name": name, "probability": p, "won": idx == 0})
    m_small = _market(7901, "datagolf", "datagolf:pga:smallpin:win", small_outs, name="Small Pin Winner")
    m_small.status = "resolved"
    m_small.commence_time = commence
    m_small.resolution_date = datetime(2026, 7, 13, 0, 0, tzinfo=timezone.utc)

    small_snaps = []
    for oid, peak_p in (
        (small_outs[0].id, 0.12),
        (small_outs[1].id, 0.02),
        (small_outs[2].id, 0.03),
        (small_outs[3].id, 0.04),
        (small_outs[4].id, 0.50),
        (small_outs[5].id, 0.29),
    ):
        small_snaps.append(
            SimpleNamespace(
                outcome_id=oid,
                captured_at=commence + timedelta(hours=2),
                valid_until=commence + timedelta(hours=12),
                probability=peak_p,
                yes_bid=None,
                yes_ask=None,
            )
        )
    for idx, o in enumerate(small_outs):
        small_snaps.append(
            SimpleNamespace(
                outcome_id=o.id,
                captured_at=commence + timedelta(hours=4),
                valid_until=commence + timedelta(hours=12),
                probability=0.995 if idx == 0 else 0.001,
                yes_bid=None,
                yes_ask=None,
            )
        )

    small_entry = {
        "key": "small_pin",
        "name": "Small Pin Open",
        "slug": "small-pin-open",
        "market_ids": [7901],
        "market_sources": ["datagolf"],
        "schedule_status": "completed",
        "start_date": "2026-07-10",
        "end_date": "2026-07-13",
        "commence_time": commence.isoformat(),
        "golfers": small_golfers,
        "_all_golfers": small_golfers,
    }

    async def fake_get_golf_small(db=None):
        return {"tournaments": [small_entry]}

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf_small)
    monkeypatch.setattr(golf_route, "_is_postgresql_session", lambda _db: False)
    fake_db_small = _FakeAsyncDB([m_small], small_snaps)

    async def override_db_small():
        yield fake_db_small

    app.dependency_overrides[get_db] = override_db_small
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_small = await ac.get(
                "/api/golf/tournaments/small-pin-open/probability-timeline",
                params={"top": 3, "range": "full"},
            )
            assert r_small.status_code == 200
            names_small = [
                o["name"] for o in r_small.json()["outcomes"] if o["name"] != "Field"
            ]
            assert names_small == ["Marco Winner", "Zach Contender", "Tommy Challenger"]
    finally:
        app.dependency_overrides.pop(get_db, None)

    # Path B: small finished golfer count (24 golfers) with 2 sources (48 outcomes > 45),
    # hitting the drawn-only `rank_by_peak=is_completed` builder branch when a surge peaks
    # between anchor instants.
    dual_names = [
        "Marco Winner",
        "Aaron Alpha",
        "Zach Contender",
        "Ben Beta",
        *[f"Other Player {i:02d}" for i in range(1, 21)],
    ]
    dg_outs = []
    kal_outs = []
    dual_golfers = []
    for idx, name in enumerate(dual_names):
        p = 1.0 if idx == 0 else 0.0
        o_d = _outcome(name, p)
        o_k = _outcome(name, p, bid=p, ask=p)
        if idx == 0:
            o_d.is_winner = True
            o_k.is_winner = True
        dg_outs.append(o_d)
        kal_outs.append(o_k)
        dual_golfers.append({"name": name, "probability": p, "won": idx == 0})
    m_dual_dg = _market(7902, "datagolf", "datagolf:pga:dualpin:win", dg_outs, name="Dual Pin Winner")
    m_dual_kal = _market(7903, "kalshi", "KXDUALPIN-30", kal_outs, name="Dual Pin Winner")
    m_dual_dg.status = "resolved"
    m_dual_kal.status = "resolved"
    m_dual_dg.resolution_date = datetime(2026, 7, 13, 0, 0, tzinfo=timezone.utc)
    m_dual_kal.resolution_date = datetime(2026, 7, 13, 0, 0, tzinfo=timezone.utc)

    dual_entry = {
        "key": "dual_pin",
        "name": "Dual Pin Open",
        "slug": "dual-pin-open",
        "market_ids": [7902, 7903],
        "market_sources": ["datagolf", "kalshi"],
        "schedule_status": "completed",
        "start_date": "2026-07-10",
        "end_date": "2026-07-13",
        "commence_time": commence.isoformat(),
        "golfers": dual_golfers,
        "_all_golfers": dual_golfers,
    }

    async def fake_get_golf_dual(db=None):
        return {"tournaments": [dual_entry]}

    eval_candidates = [commence - timedelta(hours=8) + timedelta(hours=4 * k) for k in range(18)]
    anchor_times = pick_anchor_eval_times(
        eval_candidates, play_start=commence, count=golf_route.GOLF_TIMELINE_FINISHED_ANCHOR_COUNT
    )
    anchor_rds = []
    for step, ats in enumerate(anchor_times):
        ts = ats - timedelta(minutes=5)
        for idx, name in enumerate(dual_names):
            if step == len(anchor_times) - 1:
                p = 0.99 if name == "Marco Winner" else 0.01 / 23
            elif step == 4:
                if name == "Aaron Alpha":
                    p = 0.24
                elif name == "Zach Contender":
                    p = 0.19
                elif name == "Marco Winner":
                    p = 0.10
                else:
                    p = 0.47 / 21
            else:
                p = 0.04 if idx < 4 else 0.84 / 20
            for o in (dg_outs[idx], kal_outs[idx]):
                anchor_rds.append(
                    SnapshotReading(
                        outcome_id=o.id,
                        captured_at=ts,
                        valid_until=ts + timedelta(hours=36),
                        probability=p,
                        yes_bid=max(0.001, p - 0.005) if o is kal_outs[idx] else None,
                        yes_ask=min(0.999, p + 0.005) if o is kal_outs[idx] else None,
                    )
                )

    surge_ts = anchor_times[5] + timedelta(minutes=30)
    if surge_ts >= anchor_times[6]:
        surge_ts = anchor_times[4] + timedelta(minutes=30)
    surge_rds = []
    for idx, name in enumerate(dual_names):
        if name == "Zach Contender":
            p = 0.55
        elif name == "Aaron Alpha":
            p = 0.14
        elif name == "Marco Winner":
            p = 0.12
        else:
            p = 0.19 / 21
        for o in (dg_outs[idx], kal_outs[idx]):
            surge_rds.append(
                SnapshotReading(
                    outcome_id=o.id,
                    captured_at=surge_ts,
                    valid_until=surge_ts + timedelta(hours=36),
                    probability=p,
                    yes_bid=max(0.001, p - 0.005) if o is kal_outs[idx] else None,
                    yes_ask=min(0.999, p + 0.005) if o is kal_outs[idx] else None,
                )
            )

    all_dual_rds = [*anchor_rds, *surge_rds]

    async def fake_pg_loader_dual(*args, **kwargs):
        fn = kwargs["finished_select_drawn_fn"]
        a_ats_out = kwargs["anchor_eval_ats_out"]
        a_rds_out = kwargs["anchor_readings_out"]
        a_ats_out[:] = list(anchor_times)
        a_rds_out.extend(anchor_rds)
        sel_drawn, _sel_rest = fn(anchor_times, a_rds_out)
        drawn_set = set(sel_drawn)
        return [r for r in all_dual_rds if r.outcome_id in drawn_set], anchor_times[0] - timedelta(minutes=5)

    reset_timeline_cache_for_tests()
    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf_dual)
    monkeypatch.setattr(golf_route, "_is_postgresql_session", lambda _db: True)
    monkeypatch.setattr(golf_route, "_load_golf_timeline_snapshots_pg", fake_pg_loader_dual)
    fake_db_dual = _FakeAsyncDB([m_dual_dg, m_dual_kal], [])

    async def override_db_dual():
        yield fake_db_dual

    app.dependency_overrides[get_db] = override_db_dual
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_dual = await ac.get(
                "/api/golf/tournaments/dual-pin-open/probability-timeline",
                params={"top": 3, "range": "full"},
            )
            assert r_dual.status_code == 200
            names_dual = [
                o["name"] for o in r_dual.json()["outcomes"] if o["name"] != "Field"
            ]
            assert names_dual == ["Marco Winner", "Zach Contender", "Aaron Alpha"]
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_fast_resolver_reconciles_finished_winner_in_both_completed_and_recent_paths(monkeypatch):
    """_resolve_timeline_tournament_fast reconciles contaminated winners in both Branch A and Branch B without touching DB rows."""
    rory_id, matt_id, scott_id = 9101, 9102, 9103
    o_rory = SimpleNamespace(
        id=rory_id,
        market_id=9100,
        external_id="dg:rory",
        name="Rory McIlroy",
        current_probability=0.0,
        opening_probability=0.065,
        calibration_probability=0.0,
        current_american_odds=None,
        is_winner=False,
        resolution_source="leaderboard",
        probability_change_24h=None,
    )
    o_matt = SimpleNamespace(
        id=matt_id,
        market_id=9100,
        external_id="dg:matt",
        name="Matt Fitzpatrick",
        current_probability=1.0,
        opening_probability=0.043,
        calibration_probability=1.0,
        current_american_odds=None,
        is_winner=True,
        resolution_source="leaderboard",
        probability_change_24h=None,
    )
    o_scott = SimpleNamespace(
        id=scott_id,
        market_id=9100,
        external_id="dg:scott",
        name="Scottie Scheffler",
        current_probability=0.0,
        opening_probability=0.118,
        calibration_probability=0.0,
        current_american_odds=None,
        is_winner=False,
        resolution_source="leaderboard",
        probability_change_24h=None,
    )
    m_masters = SimpleNamespace(
        id=9100,
        name="Masters Tournament - Winner",
        source="datagolf",
        external_id="datagolf:pga:14:win",
        status="resolved",
        mutually_exclusive=True,
        market_type="field",
        commence_time=datetime(2026, 4, 9, 12, 0, tzinfo=timezone.utc),
        resolution_date=datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc),
        settled_at=datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc),
        market_metadata={"leaderboard_updated_at": "2026-04-19T22:22:00+00:00"},
        outcomes=[o_matt, o_scott, o_rory],
    )

    # Next-year schedule row must NOT clobber the 2026 Masters edition in Branch B.
    async def fake_schedule():
        return [
            {
                "key": "masters",
                "name": "Masters Tournament",
                "start_date": "2027-04-08",
                "end_date": "2027-04-11",
                "status": "upcoming",
                "venue": "Augusta National",
            }
        ]

    monkeypatch.setattr(golf_route, "_get_golf_schedule", fake_schedule)

    in_win_ts = datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc)
    post_end_ts = datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc)

    async def fake_winner_probes(db, outcome_ids, bookmaker, end_window):
        assert bookmaker == "datagolf_model"
        assert end_window == datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)
        return {
            matt_id: (in_win_ts, 0.0, post_end_ts, 1.0),
        }

    async def fake_pre_end_readings(db, outcome_ids, bookmaker, end_window):
        assert bookmaker == "datagolf_model"
        assert end_window == datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)
        return {
            rory_id: (in_win_ts, 1.0),
            matt_id: (in_win_ts, 0.0),
            scott_id: (in_win_ts, 0.0),
        }

    monkeypatch.setattr(golf_route, "_fetch_winner_snapshot_probes", fake_winner_probes)
    monkeypatch.setattr(golf_route, "_fetch_pre_end_readings", fake_pre_end_readings)

    class _IdentRes:
        def __init__(self, items):
            self._items = items

        def all(self):
            return self._items

        def scalars(self):
            return self

        def unique(self):
            return self

    class _ResolverFakeDB:
        async def execute(self, stmt, *args, **kwargs):
            sql = str(stmt)
            if "SET LOCAL statement_timeout" in sql:
                return _IdentRes([])
            if "FROM futures_markets" in sql and "outcomes" not in sql:
                return _IdentRes([m_masters])
            return _IdentRes([m_masters])

    async def _never_disconnected():
        return False

    # Branch B: completed (>7d after settled_at/resolution_date)
    stmt_b: list = []
    tourn_b, preloaded_b, from_comp_b = await golf_route._resolve_timeline_tournament_fast(
        "the-masters",
        _ResolverFakeDB(),
        now=datetime(2026, 11, 29, 20, 0, tzinfo=timezone.utc),
        deadline_mono=time.monotonic() + 10.0,
        is_disconnected=_never_disconnected,
        stmt_log=stmt_b,
        active_stmt={},
    )
    assert tourn_b is not None
    assert from_comp_b is True
    assert tourn_b["champion"] == "Rory McIlroy"
    by_name_b = {g["name"]: g for g in tourn_b["_all_golfers"]}
    assert by_name_b["Rory McIlroy"]["probability"] == 1.0
    assert by_name_b["Rory McIlroy"]["is_winner"] is True
    assert by_name_b["Matt Fitzpatrick"]["probability"] == 0.0
    assert by_name_b["Matt Fitzpatrick"]["is_winner"] is False
    # Stored ORM row remains untouched
    assert o_matt.is_winner is True
    assert preloaded_b[9100] is m_masters

    # Branch A: within open/recent 1-day post-end window with matching current-year schedule
    async def fake_current_schedule():
        return [
            {
                "key": "masters",
                "name": "Masters Tournament",
                "start_date": "2026-04-09",
                "end_date": "2026-04-12",
                "status": "completed",
                "venue": "Augusta National",
            }
        ]

    monkeypatch.setattr(golf_route, "_get_golf_schedule", fake_current_schedule)
    stmt_a: list = []
    tourn_a, _, from_comp_a = await golf_route._resolve_timeline_tournament_fast(
        "the-masters",
        _ResolverFakeDB(),
        now=datetime(2026, 4, 13, 12, 0, tzinfo=timezone.utc),
        deadline_mono=time.monotonic() + 10.0,
        is_disconnected=_never_disconnected,
        stmt_log=stmt_a,
        active_stmt={},
    )
    assert tourn_a is not None
    assert from_comp_a is False
    assert tourn_a["champion"] == "Rory McIlroy"
    by_name_a = {g["name"]: g for g in tourn_a["_all_golfers"]}
    assert by_name_a["Rory McIlroy"]["probability"] == 1.0
    assert by_name_a["Matt Fitzpatrick"]["probability"] == 0.0
    assert o_matt.is_winner is True


def test_resolve_golf_timeline_end_cap_matches_finished_winner_window_and_guards():
    commence = datetime(2026, 4, 9, 12, 0, tzinfo=timezone.utc)

    # 1. Date-only market resolution (+77h) vs timestamped resolution (+53h)
    m_date = SimpleNamespace(
        commence_time=commence,
        resolution_date=datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc),
    )
    cap_d, day_d = golf_route._resolve_golf_timeline_end_cap(
        {"start_date": "2026-04-09", "end_date": "2026-04-12"},
        [m_date],
        commence_dt=commence,
        is_completed=True,
    )
    assert cap_d == datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)
    assert day_d == datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc)

    m_ts = SimpleNamespace(
        commence_time=commence,
        resolution_date=datetime(2026, 4, 12, 22, 0, tzinfo=timezone.utc),
    )
    cap_ts, day_ts = golf_route._resolve_golf_timeline_end_cap(
        {"commence_time": commence.isoformat(), "resolution_date": "2026-04-12T22:00:00+00:00"},
        [m_ts],
        commence_dt=commence,
        is_completed=True,
    )
    assert cap_ts == datetime(2026, 4, 15, 3, 0, tzinfo=timezone.utc)
    assert day_ts == datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc)

    # 2. Cross-season schedule >21d away must be ignored in favor of market resolution_date +77h
    cap_cross, day_cross = golf_route._resolve_golf_timeline_end_cap(
        {"start_date": "2027-04-08", "end_date": "2027-04-11"},
        [m_date],
        commence_dt=commence,
        is_completed=True,
    )
    assert cap_cross == datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)
    assert day_cross == datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc)

    # 3. Far-future close-time artifact on a secondary market cannot override earliest window
    m_kal_late = SimpleNamespace(
        commence_time=commence,
        resolution_date=datetime(2026, 4, 26, 0, 0, tzinfo=timezone.utc),
    )
    cap_multi, day_multi = golf_route._resolve_golf_timeline_end_cap(
        {"commence_time": commence.isoformat()},
        [m_kal_late, m_date],
        commence_dt=commence,
        is_completed=True,
    )
    assert cap_multi == datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)
    assert day_multi == datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc)

    # 4. In-progress / upcoming tournament returns (None, None)
    assert golf_route._resolve_golf_timeline_end_cap(
        {"start_date": "2026-04-09", "end_date": "2026-04-12"},
        [m_date],
        commence_dt=commence,
        is_completed=False,
    ) == (None, None)


@pytest.mark.asyncio
async def test_fast_resolver_completed_path_forwards_schedule_dates_into_reconciliation(monkeypatch):
    """Pin #13995 follow-up: completed path forwards schedule start_date/end_date into winner recovery when market resolution_date shifted +7d."""
    rory_id, matt_id = 9201, 9202
    o_rory = SimpleNamespace(
        id=rory_id,
        market_id=9200,
        external_id="dg:rory2",
        name="Rory McIlroy",
        current_probability=0.0,
        opening_probability=0.065,
        calibration_probability=0.0,
        current_american_odds=None,
        is_winner=False,
        resolution_source="leaderboard",
        probability_change_24h=None,
    )
    o_matt = SimpleNamespace(
        id=matt_id,
        market_id=9200,
        external_id="dg:matt2",
        name="Matt Fitzpatrick",
        current_probability=1.0,
        opening_probability=0.043,
        calibration_probability=1.0,
        current_american_odds=None,
        is_winner=True,
        resolution_source="leaderboard",
        probability_change_24h=None,
    )
    # Suppose market.resolution_date drifted +7d into RBC Heritage week while schedule still carries true Apr 9-12 dates.
    m_drifted = SimpleNamespace(
        id=9200,
        name="Masters Tournament - Winner",
        source="datagolf",
        external_id="datagolf:pga:14:win",
        status="resolved",
        mutually_exclusive=True,
        market_type="field",
        commence_time=datetime(2026, 4, 9, 12, 0, tzinfo=timezone.utc),
        resolution_date=datetime(2026, 4, 19, 0, 0, tzinfo=timezone.utc),
        settled_at=datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc),
        market_metadata={"leaderboard_updated_at": "2026-04-19T22:22:00+00:00"},
        outcomes=[o_matt, o_rory],
    )

    async def fake_schedule():
        return [
            {
                "key": "masters",
                "name": "Masters Tournament",
                "start_date": "2026-04-09",
                "end_date": "2026-04-12",
                "status": "completed",
                "venue": "Augusta National",
            }
        ]

    monkeypatch.setattr(golf_route, "_get_golf_schedule", fake_schedule)

    in_win_ts = datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc)
    post_end_ts = datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc)
    seen_end_windows: list[datetime] = []

    async def fake_winner_probes(db, outcome_ids, bookmaker, end_window):
        seen_end_windows.append(end_window)
        # Only if schedule end_date="2026-04-12" was forwarded is end_window Apr 15 05:00Z (< post_end_ts Apr 19)!
        if post_end_ts <= end_window:
            return {matt_id: (post_end_ts, 1.0, post_end_ts, 1.0)}
        return {matt_id: (in_win_ts, 0.0, post_end_ts, 1.0)}

    async def fake_pre_end_readings(db, outcome_ids, bookmaker, end_window):
        return {
            rory_id: (in_win_ts, 1.0),
            matt_id: (in_win_ts, 0.0),
        }

    monkeypatch.setattr(golf_route, "_fetch_winner_snapshot_probes", fake_winner_probes)
    monkeypatch.setattr(golf_route, "_fetch_pre_end_readings", fake_pre_end_readings)

    class _Res:
        def __init__(self, items):
            self._items = items

        def all(self):
            return self._items

        def scalars(self):
            return self

        def unique(self):
            return self

    class _DB:
        async def execute(self, stmt, *args, **kwargs):
            if "SET LOCAL statement_timeout" in str(stmt):
                return _Res([])
            return _Res([m_drifted])

    async def _never_disc():
        return False

    tourn, _, from_comp = await golf_route._resolve_timeline_tournament_fast(
        "the-masters",
        _DB(),
        now=datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc),
        deadline_mono=time.monotonic() + 10.0,
        is_disconnected=_never_disc,
        stmt_log=[],
        active_stmt={},
    )
    assert from_comp is True
    assert tourn is not None
    assert seen_end_windows == [datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)]
    assert tourn["champion"] == "Rory McIlroy"
    by_name = {g["name"]: g for g in tourn["_all_golfers"]}
    assert by_name["Rory McIlroy"]["probability"] == 1.0
    assert by_name["Matt Fitzpatrick"]["probability"] == 0.0


def test_plan_range_play_chunks_contiguity_alignment_and_outcome_scaling():
    """Chunking splits long Thu-Mon windows on 900s boundaries without gaps and scales by outcomes."""
    start = datetime(2026, 11, 19, 0, 0, tzinfo=timezone.utc)
    end_short = datetime(2026, 11, 19, 18, 30, tzinfo=timezone.utc)
    assert plan_range_play_chunks(end_short, start, outcome_count=20) == []
    assert plan_range_play_chunks(start, end_short, outcome_count=20) == [(start, end_short)]

    end_mon = datetime(2026, 11, 23, 20, 0, tzinfo=timezone.utc)
    chunks_20 = plan_range_play_chunks(start, end_mon, outcome_count=20)
    assert len(chunks_20) == 5  # 24h chunks across 116h Thu-Mon
    assert chunks_20[0][0] == start
    assert chunks_20[-1][1] == end_mon
    for idx, (c_start, c_end) in enumerate(chunks_20):
        assert c_start <= c_end
        if idx > 0:
            assert int(c_start.timestamp()) % 900 == 0
            assert chunks_20[idx - 1][1] + timedelta(microseconds=1) == c_start

    # 40 drawn outcomes (2 sources) -> 12h chunks; 80+ outcomes -> clamped at 6h min
    chunks_40 = plan_range_play_chunks(start, end_mon, outcome_count=40)
    assert len(chunks_40) == 10
    assert (chunks_40[1][0] - chunks_40[0][0]) == timedelta(hours=12)

    chunks_80 = plan_range_play_chunks(start, end_mon, outcome_count=80)
    assert (chunks_80[1][0] - chunks_80[0][0]) == timedelta(hours=6)


def test_is_range_play_cleanly_settled_guards_partial_multi_market_and_wrong_winner():
    """Early-stop fires ONLY on settled result (1.0/0.0), never on 99c/1c live Kalshi prices or partial markets."""
    end_day = datetime(2026, 11, 22, 0, 0, tzinfo=timezone.utc)
    mon_ts = datetime(2026, 11, 23, 20, 0, tzinfo=timezone.utc)
    sun_ts = datetime(2026, 11, 21, 23, 45, tzinfo=timezone.utc)

    clean = {1: (mon_ts, 1.0), 2: (mon_ts, 0.0), 3: (mon_ts, 0.0)}
    assert golf_route._is_range_play_cleanly_settled(clean, [[1, 2, 3]], end_day, {1}) is True

    # Live Kalshi 99c/1c readings while tournament is open MUST NOT stop early
    assert golf_route._is_range_play_cleanly_settled({1: (mon_ts, 0.99), 2: (mon_ts, 0.01)}, [[1, 2]], end_day, {1}) is False
    assert golf_route._is_range_play_cleanly_settled({1: (mon_ts, 0.995), 2: (mon_ts, 0.005)}, [[1, 2]], end_day, {1}) is False
    assert golf_route._is_range_play_cleanly_settled({1: (mon_ts, 1.0), 2: (mon_ts, 0.005)}, [[1, 2]], end_day, {1}) is False

    # Before end_day cannot stop early
    assert golf_route._is_range_play_cleanly_settled({1: (sun_ts, 1.0), 2: (sun_ts, 0.0)}, [[1, 2]], end_day, {1}) is False

    # Partial settlement (e.g. another contender still 0.471) cannot stop early
    partial = {1: (mon_ts, 1.0), 2: (mon_ts, 0.471)}
    assert golf_route._is_range_play_cleanly_settled(partial, [[1, 2]], end_day, {1}) is False

    # Conflicting reconciled winner_id must not stop early
    assert golf_route._is_range_play_cleanly_settled(clean, [[1, 2, 3]], end_day, {2}) is False

    # Two drawn markets: both must be settled at result
    two_mkts = {1: (mon_ts, 1.0), 2: (mon_ts, 0.0), 11: (mon_ts, 0.99), 12: (mon_ts, 0.0)}
    assert golf_route._is_range_play_cleanly_settled(two_mkts, [[1, 2], [11, 12]], end_day, {1, 11}) is False


def _make_dg_field_market(
    mid: int = 9700,
    *,
    source: str = "datagolf",
    commence_time: datetime | None = None,
    total_players: int = 30,
):
    core = [
        "Rory McIlroy",
        "Cameron Young",
        "Scottie Scheffler",
        "Jon Rahm",
        "Sam Burns",
        "Justin Rose",
        "Xander Schauffele",
        "Bryson DeChambeau",
        "Matt Fitzpatrick",
    ]
    extra = max(0, total_players - len(core))
    names = [
        *core,
        *[f"Tour Entrant {i:02d}" for i in range(1, extra + 1)],
    ]
    outs = [_outcome(name, 1.0 / len(names)) for name in names]
    ext = f"{source}:pga:14:win" if source == "datagolf" else f"{source}-MASTERS-26"
    mkt = _market(mid, source, ext, outs, name="Masters Tournament - Winner")
    if commence_time is not None:
        mkt.commence_time = commence_time
    return mkt, {o.name: o for o in outs}


def _dg_batch(
    by_name: dict[str, SimpleNamespace],
    ts: datetime,
    dist: dict[str, float],
    *,
    valid_h: int = 36,
) -> list[SnapshotReading]:
    rem = max(0.0, 1.0 - sum(dist.values()))
    rest = [n for n in by_name if n not in dist]
    per = rem / max(1, len(rest))
    return [
        SnapshotReading(
            outcome_id=by_name[n].id,
            captured_at=ts,
            valid_until=ts + timedelta(hours=valid_h),
            probability=dist.get(n, per),
            yes_bid=None,
            yes_ask=None,
        )
        for n in by_name
    ]


def test_filter_datagolf_pre_tournament_overwrites_item3_masters_and_s2_and_controls():
    """#13426 Item 3 + Fable S2: reject diffuse pre-tournament / next-week overwrites & pre-tee replays while preserving real swings (196-A)."""
    from app.utils.golf_blended_timeline import filter_datagolf_pre_tournament_overwrites

    commence = datetime(2026, 4, 9, 12, 0, tzinfo=timezone.utc)
    mkt, by_name = _make_dg_field_market(9700, source="datagolf", commence_time=commence)
    pre_dist = {
        "Scottie Scheffler": 0.122,
        "Jon Rahm": 0.073,
        "Rory McIlroy": 0.060,
        "Xander Schauffele": 0.053,
        "Bryson DeChambeau": 0.045,
    }

    # 1. Masters shape: Sat night Young 32.2% / Rory 31.6% -> pre-tournament step-back at 02:50Z -> Tue 17:26Z win 1.0
    snaps_masters = [
        *_dg_batch(by_name, datetime(2026, 4, 7, 18, 0, tzinfo=timezone.utc), pre_dist),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 11, 21, 15, tzinfo=timezone.utc),
            {"Rory McIlroy": 0.632, "Cameron Young": 0.136, "Jon Rahm": 0.073},
        ),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 1, 45, tzinfo=timezone.utc),
            {"Cameron Young": 0.322, "Rory McIlroy": 0.316, "Sam Burns": 0.140, "Jon Rahm": 0.073},
        ),
        *_dg_batch(by_name, datetime(2026, 4, 12, 2, 50, tzinfo=timezone.utc), pre_dist),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc),
            {"Rory McIlroy": 1.0, **{n: 0.0 for n in by_name if n != "Rory McIlroy"}},
        ),
    ]
    kept = filter_datagolf_pre_tournament_overwrites([mkt], snaps_masters, commence_time=commence)
    kept_times = sorted({s.captured_at for s in kept})
    assert datetime(2026, 4, 12, 2, 50, tzinfo=timezone.utc) not in kept_times
    assert kept_times == [
        datetime(2026, 4, 7, 18, 0, tzinfo=timezone.utc),
        datetime(2026, 4, 11, 21, 15, tzinfo=timezone.utc),  # real Rory 63%->32% swing preserved
        datetime(2026, 4, 12, 1, 45, tzinfo=timezone.utc),
        datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc),  # real settlement preserved
    ]

    # 2. S2 Monday & Tuesday next-week rewrites (even >48h after last in-play point), no win reading
    snaps_s2 = [
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 18, 0, tzinfo=timezone.utc),
            {"Rory McIlroy": 0.45, "Justin Rose": 0.25},
        ),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 22, 30, tzinfo=timezone.utc),
            {"Rory McIlroy": 0.78, "Justin Rose": 0.18},
        ),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 13, 15, 0, tzinfo=timezone.utc),
            {"Scottie Scheffler": 0.14, "Matt Fitzpatrick": 0.06, "Rory McIlroy": 0.01},
        ),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 14, 23, 0, tzinfo=timezone.utc),
            {"Scottie Scheffler": 0.15, "Matt Fitzpatrick": 0.06, "Rory McIlroy": 0.01},
        ),
    ]
    kept_s2 = filter_datagolf_pre_tournament_overwrites([mkt], snaps_s2, commence_time=commence)
    assert sorted({s.captured_at for s in kept_s2}) == [
        datetime(2026, 4, 12, 18, 0, tzinfo=timezone.utc),
        datetime(2026, 4, 12, 22, 30, tzinfo=timezone.utc),
    ]

    # 3. Condition B: exact pre-tee replay during early/mid play (even before top3 >= 0.50)
    mid_play = {
        "Scottie Scheffler": 0.22,
        "Jon Rahm": 0.11,
        "Rory McIlroy": 0.09,
        "Xander Schauffele": 0.04,
        "Bryson DeChambeau": 0.03,
    }
    snaps_replay = [
        *_dg_batch(by_name, datetime(2026, 4, 7, 18, 0, tzinfo=timezone.utc), pre_dist),
        *_dg_batch(by_name, datetime(2026, 4, 10, 15, 0, tzinfo=timezone.utc), mid_play),
        *_dg_batch(by_name, datetime(2026, 4, 10, 16, 0, tzinfo=timezone.utc), pre_dist),
    ]
    kept_replay = filter_datagolf_pre_tournament_overwrites([mkt], snaps_replay, commence_time=commence)
    assert sorted({s.captured_at for s in kept_replay}) == [
        datetime(2026, 4, 7, 18, 0, tzinfo=timezone.utc),
        datetime(2026, 4, 10, 15, 0, tzinfo=timezone.utc),
    ]

    # 4. Negative controls (196-A): real 5-way / 6-way ties & early R1/R2 volatility must NOT be dropped.
    snaps_real_ties = [
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 19, 0, tzinfo=timezone.utc),
            {"Rory McIlroy": 0.48, "Cameron Young": 0.22, "Justin Rose": 0.14},
        ),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 19, 15, tzinfo=timezone.utc),
            {
                "Rory McIlroy": 0.18,
                "Cameron Young": 0.18,
                "Justin Rose": 0.18,
                "Sam Burns": 0.18,
                "Scottie Scheffler": 0.18,
            },
        ),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 19, 30, tzinfo=timezone.utc),
            {
                "Rory McIlroy": 0.15,
                "Cameron Young": 0.15,
                "Justin Rose": 0.15,
                "Sam Burns": 0.15,
                "Scottie Scheffler": 0.15,
                "Jon Rahm": 0.15,
            },
        ),
    ]
    kept_ties = filter_datagolf_pre_tournament_overwrites([mkt], snaps_real_ties, commence_time=commence)
    assert len({s.captured_at for s in kept_ties}) == 3

    # 5. Kalshi markets pass through untouched even with sharp changes, and in a
    # multi-source blend only the contaminated datagolf batch is dropped.
    kal_mkt, kal_by_name = _make_dg_field_market(9701, source="kalshi", commence_time=commence)
    snaps_kal = [
        *_dg_batch(
            kal_by_name,
            datetime(2026, 4, 12, 1, 45, tzinfo=timezone.utc),
            {"Cameron Young": 0.50, "Rory McIlroy": 0.40},
        ),
        *_dg_batch(kal_by_name, datetime(2026, 4, 12, 2, 50, tzinfo=timezone.utc), pre_dist),
    ]
    kept_kal = filter_datagolf_pre_tournament_overwrites([kal_mkt], snaps_kal, commence_time=commence)
    assert len({s.captured_at for s in kept_kal}) == 2

    dg_oids = {o.id for o in by_name.values()}
    kal_oids = {o.id for o in kal_by_name.values()}
    kept_mixed = filter_datagolf_pre_tournament_overwrites(
        [mkt, kal_mkt], [*snaps_masters, *snaps_kal], commence_time=commence
    )
    ts_bad = datetime(2026, 4, 12, 2, 50, tzinfo=timezone.utc)
    assert not [s for s in kept_mixed if s.outcome_id in dg_oids and s.captured_at == ts_bad]
    assert len([s for s in kept_mixed if s.outcome_id in kal_oids and s.captured_at == ts_bad]) == len(kal_oids)


def test_resolve_golf_timeline_end_cap_b7_b5_b3_followup_guards():
    """#14004 follow-ups: pin B7 (market without end borrows tournament's), B5 (empty markets fallback), B3 (end < commence_dt dropped)."""
    commence = datetime(2026, 4, 9, 12, 0, tzinfo=timezone.utc)

    # B7: market with resolution_date=None borrows tournament resolution_date when schedule end_date absent.
    m_no_end = SimpleNamespace(commence_time=commence, resolution_date=None)
    cap_b7, day_b7 = golf_route._resolve_golf_timeline_end_cap(
        {"commence_time": commence.isoformat(), "resolution_date": "2026-04-12"},
        [m_no_end],
        commence_dt=commence,
        is_completed=True,
    )
    assert cap_b7 == datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)
    assert day_b7 == datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc)

    # B5: tourn_markets == [] falls back to tournament dates.
    cap_b5, day_b5 = golf_route._resolve_golf_timeline_end_cap(
        {"start_date": "2026-04-09", "end_date": "2026-04-12"},
        [],
        commence_dt=commence,
        is_completed=True,
    )
    assert cap_b5 == datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)
    assert day_b5 == datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc)

    # B3: computed end_cap before commence_dt is discarded -> (None, None).
    m_too_early = SimpleNamespace(
        commence_time=datetime(2026, 4, 2, 0, 0, tzinfo=timezone.utc),
        resolution_date=datetime(2026, 4, 5, 0, 0, tzinfo=timezone.utc),
    )
    cap_b3, day_b3 = golf_route._resolve_golf_timeline_end_cap(
        {"start_date": "2026-04-09"},
        [m_too_early],
        commence_dt=commence,
        is_completed=True,
    )
    assert (cap_b3, day_b3) == (None, None)


@pytest.mark.asyncio
async def test_route_end_cap_uses_active_markets_not_withheld_or_yesno_b18(monkeypatch):
    """#14004 follow-up B18: route passes active_markets to _resolve_golf_timeline_end_cap so an early yes/no prop cannot truncate the chart."""
    o_rory = _outcome("Rory McIlroy", 1.0)
    o_young = _outcome("Cameron Young", 0.0)
    o_rory.is_winner = True
    o_young.is_winner = False
    m_win = _market(9801, "datagolf", "datagolf:pga:14:win", [o_rory, o_young], name="Masters Tournament - Winner")
    m_win.status = "resolved"
    m_win.commence_time = datetime(2026, 4, 9, 0, 0, tzinfo=timezone.utc)
    m_win.resolution_date = datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc)

    o_yes = _outcome("Yes", 1.0)
    o_no = _outcome("No", 0.0)
    m_yn = _market(9802, "kalshi", "KXHOI-26", [o_yes, o_no], name="Masters Hole in One")
    m_yn.status = "resolved"
    m_yn.commence_time = datetime(2026, 4, 9, 0, 0, tzinfo=timezone.utc)
    # Earlier resolution_date on a non-drawn yes/no market would shift min(windows) back to Apr 12 05:00Z if passed in.
    m_yn.resolution_date = datetime(2026, 4, 9, 0, 0, tzinfo=timezone.utc)

    tourn_entry = {
        "key": "masters",
        "name": "Masters Tournament",
        "slug": "the-masters",
        "schedule_status": "completed",
        "start_date": "2026-04-09",
        "end_date": "2026-04-12",
        "winner_market_id": m_win.id,
        "market_ids": [m_win.id, m_yn.id],
        "market_sources": ["datagolf"],
        "golfers": [
            {"name": "Rory McIlroy", "probability": 1.0},
            {"name": "Cameron Young", "probability": 0.0},
        ],
        "_all_golfers": [
            {"name": "Rory McIlroy", "probability": 1.0},
            {"name": "Cameron Young", "probability": 0.0},
        ],
    }

    t1 = datetime(2026, 4, 11, 22, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc)
    snap_rows = [
        SimpleNamespace(outcome_id=o_rory.id, captured_at=t1, valid_until=t1 + timedelta(hours=48), probability=0.40, yes_bid=None, yes_ask=None),
        SimpleNamespace(outcome_id=o_young.id, captured_at=t1, valid_until=t1 + timedelta(hours=48), probability=0.60, yes_bid=None, yes_ask=None),
        SimpleNamespace(outcome_id=o_rory.id, captured_at=t2, valid_until=t2 + timedelta(hours=48), probability=1.0, yes_bid=None, yes_ask=None),
        SimpleNamespace(outcome_id=o_young.id, captured_at=t2, valid_until=t2 + timedelta(hours=48), probability=0.0, yes_bid=None, yes_ask=None),
    ]

    async def fake_get_golf(db=None):
        return {"tournaments": []}

    async def fake_completed(slug, db, golf_data=None):
        return dict(tourn_entry) if slug == "the-masters" else None

    monkeypatch.setattr(golf_route, "get_golf", fake_get_golf)
    monkeypatch.setattr(golf_route, "_build_completed_tournament", fake_completed)

    fake_db = _FakeAsyncDB([m_win, m_yn], snap_rows)

    async def override_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r = await ac.get(
                "/api/golf/tournaments/the-masters/probability-timeline",
                params={"top": 20, "hours": 168, "range": "full"},
            )
        assert r.status_code == 200
        stamps = [pt["timestamp"][:16] for pt in r.json()["timeline"]]
        assert "2026-04-14T17:15" in stamps
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_filter_datagolf_sunday_collapse_confirmation_and_boundary_guards():
    """PR #14026 Fable CHANGES + mutant killers for filter_datagolf_pre_tournament_overwrites."""
    from app.utils.golf_blended_timeline import filter_datagolf_pre_tournament_overwrites

    commence = datetime(2026, 4, 9, 12, 0, tzinfo=timezone.utc)
    mkt, by_name = _make_dg_field_market(
        9850, source="datagolf", commence_time=commence, total_players=56
    )
    pre_dist = {
        "Scottie Scheffler": 0.14,
        "Rory McIlroy": 0.08,
        "Jon Rahm": 0.07,
        "Xander Schauffele": 0.05,
        "Bryson DeChambeau": 0.05,
        "Tour Entrant 01": 0.002,
        "Tour Entrant 02": 0.002,
        "Tour Entrant 03": 0.002,
        "Tour Entrant 04": 0.002,
    }

    # 1. Fable's 8-batch 56-player Sunday collapse:
    #    60% leader (top3=0.83) -> gap -> 8x 15m bunched ~16% (top3=0.40) -> 45% surge.
    bunched = {
        "Rory McIlroy": 0.16,
        "Scottie Scheffler": 0.13,
        "Jon Rahm": 0.11,
        "Xander Schauffele": 0.05,
        "Sam Burns": 0.05,
    }
    collapse_snaps = [
        *_dg_batch(by_name, datetime(2026, 4, 8, 12, 0, tzinfo=timezone.utc), pre_dist),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 18, 0, tzinfo=timezone.utc),
            {"Rory McIlroy": 0.60, "Scottie Scheffler": 0.15, "Jon Rahm": 0.08},
        ),
    ]
    for step in range(8):
        collapse_snaps.extend(
            _dg_batch(
                by_name,
                datetime(2026, 4, 12, 20, 0, tzinfo=timezone.utc) + timedelta(minutes=15 * step),
                bunched,
            )
        )
    surge_ts = datetime(2026, 4, 12, 22, 0, tzinfo=timezone.utc)
    collapse_snaps.extend(
        _dg_batch(
            by_name,
            surge_ts,
            {"Scottie Scheffler": 0.45, "Rory McIlroy": 0.14, "Jon Rahm": 0.11},
        )
    )
    kept_collapse = filter_datagolf_pre_tournament_overwrites(
        [mkt], collapse_snaps, commence_time=commence
    )
    kept_collapse_times = sorted({s.captured_at for s in kept_collapse})
    assert len(kept_collapse_times) == 11  # pre + 60% + all 8 bunched + 45% surge
    assert surge_ts in kept_collapse_times

    # 2. Fable's single 21:30Z bunched batch (~19%) followed in 15m by a DIFFERENT player surging to 45%
    #    must be preserved; contrast with a 2m #7935 saw-tooth snapback that reverts to pre-collapse.
    single_collapse_snaps = [
        *_dg_batch(by_name, datetime(2026, 4, 8, 12, 0, tzinfo=timezone.utc), pre_dist),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 21, 15, tzinfo=timezone.utc),
            {"Rory McIlroy": 0.60, "Scottie Scheffler": 0.18, "Jon Rahm": 0.05},
        ),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 21, 30, tzinfo=timezone.utc),
            {
                "Rory McIlroy": 0.19,
                "Xander Schauffele": 0.12,
                "Sam Burns": 0.10,
                "Justin Rose": 0.05,
                "Cameron Young": 0.05,
            },
        ),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 21, 45, tzinfo=timezone.utc),
            {
                "Xander Schauffele": 0.45,
                "Rory McIlroy": 0.16,
                "Sam Burns": 0.10,
                "Justin Rose": 0.05,
                "Cameron Young": 0.05,
            },
        ),
    ]
    kept_single = filter_datagolf_pre_tournament_overwrites(
        [mkt], single_collapse_snaps, commence_time=commence
    )
    assert datetime(2026, 4, 12, 21, 30, tzinfo=timezone.utc) in {s.captured_at for s in kept_single}

    snapback_snaps = [
        *_dg_batch(by_name, datetime(2026, 4, 8, 12, 0, tzinfo=timezone.utc), pre_dist),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 21, 15, tzinfo=timezone.utc),
            {"Rory McIlroy": 0.60, "Scottie Scheffler": 0.18, "Jon Rahm": 0.05},
        ),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 21, 20, tzinfo=timezone.utc),
            pre_dist,
        ),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 21, 25, tzinfo=timezone.utc),
            {"Rory McIlroy": 0.61, "Scottie Scheffler": 0.17, "Jon Rahm": 0.05},
        ),
    ]
    kept_snapback = filter_datagolf_pre_tournament_overwrites(
        [mkt], snapback_snaps, commence_time=commence
    )
    assert datetime(2026, 4, 12, 21, 20, tzinfo=timezone.utc) not in {
        s.captured_at for s in kept_snapback
    }

    # 3. Fable's late-Sunday 62% -> 80% surge while 4 longshots (<0.5% pre-tee) drop back to 0.2%:
    #    must NOT trigger Condition B.
    surge80_ts = datetime(2026, 4, 12, 22, 15, tzinfo=timezone.utc)
    late_surge_snaps = [
        *_dg_batch(by_name, datetime(2026, 4, 8, 12, 0, tzinfo=timezone.utc), pre_dist),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 21, 30, tzinfo=timezone.utc),
            {
                "Rory McIlroy": 0.62,
                "Scottie Scheffler": 0.12,
                "Jon Rahm": 0.08,
                "Tour Entrant 01": 0.02,
                "Tour Entrant 02": 0.02,
                "Tour Entrant 03": 0.02,
                "Tour Entrant 04": 0.02,
            },
        ),
        *_dg_batch(
            by_name,
            surge80_ts,
            {
                "Rory McIlroy": 0.80,
                "Scottie Scheffler": 0.08,
                "Jon Rahm": 0.05,
                "Tour Entrant 01": 0.002,
                "Tour Entrant 02": 0.002,
                "Tour Entrant 03": 0.002,
                "Tour Entrant 04": 0.002,
            },
        ),
    ]
    kept_late_surge = filter_datagolf_pre_tournament_overwrites(
        [mkt], late_surge_snaps, commence_time=commence
    )
    assert surge80_ts in {s.captured_at for s in kept_late_surge}

    # 4. Mutant 1 (settlement >=0.90 & Condition B curr_top1=0.52 > 0.45 cap)
    pre_rich = {
        "Scottie Scheffler": 0.20,
        "Jon Rahm": 0.14,
        "Xander Schauffele": 0.10,
        "Bryson DeChambeau": 0.08,
        "Justin Rose": 0.06,
        "Sam Burns": 0.05,
        "Rory McIlroy": 0.05,
    }
    ts_mid_conc = datetime(2026, 4, 12, 19, 30, tzinfo=timezone.utc)
    ts_settle_92 = datetime(2026, 4, 12, 22, 45, tzinfo=timezone.utc)
    guard_b_snaps = [
        *_dg_batch(by_name, datetime(2026, 4, 8, 12, 0, tzinfo=timezone.utc), pre_rich),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 18, 0, tzinfo=timezone.utc),
            {
                "Rory McIlroy": 0.65,
                "Scottie Scheffler": 0.05,
                "Jon Rahm": 0.04,
                "Xander Schauffele": 0.04,
                "Bryson DeChambeau": 0.04,
                "Justin Rose": 0.02,
                "Sam Burns": 0.02,
            },
        ),
        *_dg_batch(
            by_name,
            ts_mid_conc,
            {
                "Rory McIlroy": 0.52,
                "Scottie Scheffler": 0.20,
                "Jon Rahm": 0.14,
                "Xander Schauffele": 0.02,
                "Bryson DeChambeau": 0.02,
                "Justin Rose": 0.02,
                "Sam Burns": 0.02,
            },
        ),
        *_dg_batch(
            by_name,
            ts_settle_92,
            {
                "Rory McIlroy": 0.92,
                "Scottie Scheffler": 0.02,
                "Jon Rahm": 0.01,
                "Xander Schauffele": 0.01,
                "Bryson DeChambeau": 0.01,
                "Justin Rose": 0.01,
                "Sam Burns": 0.01,
            },
        ),
    ]
    kept_guard_b = filter_datagolf_pre_tournament_overwrites(
        [mkt], guard_b_snaps, commence_time=commence
    )
    kept_guard_times = {s.captured_at for s in kept_guard_b}
    assert ts_mid_conc in kept_guard_times
    assert ts_settle_92 in kept_guard_times

    # 5. Mutant 3 (Condition A near-boundary drop 0.16 < 0.25 preserved)
    ts_mod_drop = datetime(2026, 4, 12, 19, 0, tzinfo=timezone.utc)
    mod_drop_snaps = [
        *_dg_batch(by_name, datetime(2026, 4, 8, 12, 0, tzinfo=timezone.utc), pre_dist),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 18, 0, tzinfo=timezone.utc),
            {
                "Rory McIlroy": 0.28,
                "Scottie Scheffler": 0.15,
                "Jon Rahm": 0.12,  # prev_top3 = 0.55
                "Xander Schauffele": 0.05,
                "Bryson DeChambeau": 0.05,  # prev_top5 = 0.65
            },
        ),
        *_dg_batch(
            by_name,
            ts_mod_drop,
            {
                "Rory McIlroy": 0.22,
                "Scottie Scheffler": 0.09,
                "Jon Rahm": 0.08,  # curr_top3 = 0.39 (drop 0.16 < 0.25)
                "Xander Schauffele": 0.05,
                "Bryson DeChambeau": 0.05,  # curr_top5 = 0.49 (drop 0.16 < 0.25)
            },
        ),
    ]
    kept_mod_drop = filter_datagolf_pre_tournament_overwrites(
        [mkt], mod_drop_snaps, commence_time=commence
    )
    assert ts_mod_drop in {s.captured_at for s in kept_mod_drop}

    # 6. Mutant 4 (Condition A near-boundary curr_top1 = 0.30 > 0.25 preserved even with large top3 drop)
    ts_top1_30 = datetime(2026, 4, 12, 19, 15, tzinfo=timezone.utc)
    top1_30_snaps = [
        *_dg_batch(by_name, datetime(2026, 4, 8, 12, 0, tzinfo=timezone.utc), pre_dist),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 18, 0, tzinfo=timezone.utc),
            {
                "Rory McIlroy": 0.50,
                "Scottie Scheffler": 0.16,
                "Jon Rahm": 0.12,  # prev_top3 = 0.78
                "Xander Schauffele": 0.04,
                "Bryson DeChambeau": 0.03,  # prev_top5 = 0.85
            },
        ),
        *_dg_batch(
            by_name,
            ts_top1_30,
            {
                "Rory McIlroy": 0.30,  # > 0.25 cap
                "Scottie Scheffler": 0.06,
                "Jon Rahm": 0.04,  # curr_top3 = 0.40 (drop 0.38 >= 0.25)
                "Xander Schauffele": 0.03,
                "Bryson DeChambeau": 0.03,  # curr_top5 = 0.46 (drop 0.39 >= 0.25)
            },
        ),
    ]
    kept_top1_30 = filter_datagolf_pre_tournament_overwrites(
        [mkt], top1_30_snaps, commence_time=commence
    )
    assert ts_top1_30 in {s.captured_at for s in kept_top1_30}


def test_compute_golf_anchor_summaries_filters_datagolf_pre_tournament_overwrites():
    """PR #14026 Mutant 2 killer: anchor/peak helper directly drops #7935 DataGolf overwrites."""
    commence = datetime(2026, 4, 9, 12, 0, tzinfo=timezone.utc)
    mkt, by_name = _make_dg_field_market(9860, source="datagolf", commence_time=commence)
    drawn_names = {"Rory McIlroy", "Cameron Young", "Scottie Scheffler"}
    drawn_ids = [by_name[n].id for n in sorted(drawn_names)]

    snaps = [
        *_dg_batch(
            by_name,
            datetime(2026, 4, 7, 18, 0, tzinfo=timezone.utc),
            {
                "Scottie Scheffler": 0.24,
                "Jon Rahm": 0.12,
                "Rory McIlroy": 0.08,
                "Xander Schauffele": 0.07,
                "Bryson DeChambeau": 0.06,
            },
        ),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 11, 21, 15, tzinfo=timezone.utc),
            {"Rory McIlroy": 0.62, "Cameron Young": 0.20, "Scottie Scheffler": 0.02},
        ),
        *_dg_batch(
            by_name,
            datetime(2026, 4, 12, 2, 50, tzinfo=timezone.utc),
            {
                "Scottie Scheffler": 0.24,
                "Jon Rahm": 0.12,
                "Rory McIlroy": 0.08,
                "Xander Schauffele": 0.07,
                "Bryson DeChambeau": 0.06,
            },
        ),
    ]
    drawn_set = set(drawn_ids)
    drawn_snaps = [s for s in snaps if s.outcome_id in drawn_set]
    rest_snaps = [s for s in snaps if s.outcome_id not in drawn_set]

    peaks: dict[str, float] = {}
    summaries = golf_route.compute_golf_anchor_summaries(
        "masters",
        [mkt],
        [
            datetime(2026, 4, 11, 21, 30, tzinfo=timezone.utc),
            datetime(2026, 4, 12, 3, 0, tzinfo=timezone.utc),
        ],
        drawn_snaps,
        rest_snaps,
        drawn_ids,
        max_reading_age=timedelta(hours=48),
        peak_probs_out=peaks,
        peak_floor=commence,
        commence_time=commence,
    )
    assert len(summaries) == 2
    assert peaks["scottie scheffler"] == pytest.approx(0.02, abs=0.005)
    assert peaks["rory mcilroy"] == pytest.approx(0.62, abs=0.005)









