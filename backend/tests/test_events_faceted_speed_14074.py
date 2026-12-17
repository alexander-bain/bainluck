"""Tests for GET /api/events/faceted L1/L2 SWR cache and single-scan build (#14074)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.models.models import Event, Sport
from app.routes import events as events_routes
from app.services.database import get_db
from app.utils import events_faceted_cache as efc
from app.utils import request_cache as _rc


class _FakeRedis:
    def __init__(self, *, fail: bool = False):
        self.store: dict[str, bytes] = {}
        self.fail = fail
        self.gets = 0
        self.sets = 0

    async def get(self, key: str):
        self.gets += 1
        if self.fail:
            raise ConnectionError("redis down")
        return self.store.get(key)

    async def set(self, key: str, value: bytes, ex: int | None = None):
        self.sets += 1
        if self.fail:
            raise ConnectionError("redis down")
        self.store[key] = value
        return True


def test_build_facets_from_tag_counts_sorts_and_groups():
    rows = [
        ("sport:soccer", 12),
        ("sport:basketball", 25),
        ("sport:baseball", 12),
        ("tier:1", 30),
        ("baretag", 4),
    ]
    facets = efc.build_facets_from_tag_counts(rows)
    assert facets["sport"] == [
        {"tag": "sport:basketball", "count": 25},
        {"tag": "sport:baseball", "count": 12},
        {"tag": "sport:soccer", "count": 12},
    ]
    assert facets["tier"] == [{"tag": "tier:1", "count": 30}]
    assert facets["baretag"] == [{"tag": "baretag", "count": 4}]


def test_cache_keys_normalize_tag_order_and_duplicates():
    k1 = efc.faceted_response_key(
        days=14, page=1, per_page=20, valid_tags=["stakes:high", "sport:basketball"]
    )
    k2 = efc.faceted_response_key(
        days=14,
        page=1,
        per_page=20,
        valid_tags=["sport:basketball", "stakes:high", "sport:basketball"],
    )
    assert k1 == k2

    f1 = efc.faceted_facets_key(days=14, valid_tags=["stakes:high", "sport:basketball"])
    f2 = efc.faceted_facets_key(days=14, valid_tags=["sport:basketball", "stakes:high"])
    assert f1 == f2


@pytest.mark.asyncio
async def test_l1_l2_roundtrip_preserves_built_at_and_build_id(monkeypatch):
    monkeypatch.setattr(efc, "current_build_id", lambda: "build-a")
    fake_redis = _FakeRedis()
    key = efc.faceted_response_key(days=14, page=1, per_page=20, valid_tags=[])

    t0 = 1_000_000.0
    payload = {"total": 7, "page": 1, "per_page": 20, "events": [], "facets": {}}
    efc.publish_cached_entry(
        key,
        payload,
        stale_ttl_s=60.0,
        redis_client=fake_redis,
        built_at=t0,
    )
    await asyncio.sleep(0.02)
    assert fake_redis.sets == 1

    # Fresh L1 hit does not touch Redis and does not trigger stale refresh.
    stale_calls = 0

    def _on_stale():
        nonlocal stale_calls
        stale_calls += 1

    got_fresh = await efc.read_cached_entry(
        key,
        fresh_ttl_s=15.0,
        stale_ttl_s=60.0,
        on_stale=_on_stale,
        redis_client=fake_redis,
        now=t0 + 5.0,
    )
    assert got_fresh == payload
    assert stale_calls == 0
    assert fake_redis.gets == 0

    # Clear isolated L1 so read promotes from Redis L2 built 25s earlier.
    efc._reset_for_tests()
    got_l2 = await efc.read_cached_entry(
        key,
        fresh_ttl_s=15.0,
        stale_ttl_s=60.0,
        on_stale=_on_stale,
        redis_client=fake_redis,
        now=t0 + 25.0,
    )
    assert got_l2 == payload
    assert fake_redis.gets == 1
    assert stale_calls == 1

    # CERT-409: promoted L1 entry kept built_at=t0, so reading at t0+26s is STILL stale.
    got_l1_after = await efc.read_cached_entry(
        key,
        fresh_ttl_s=15.0,
        stale_ttl_s=60.0,
        on_stale=_on_stale,
        redis_client=fake_redis,
        now=t0 + 26.0,
    )
    assert got_l1_after == payload
    assert fake_redis.gets == 1
    assert stale_calls == 2

    # Expired past stale_ttl_s returns None.
    assert (
        await efc.read_cached_entry(
            key,
            fresh_ttl_s=15.0,
            stale_ttl_s=60.0,
            redis_client=fake_redis,
            now=t0 + 61.0,
        )
        is None
    )

    # #6355: different deploy build refuses both L1 and L2 entries.
    monkeypatch.setattr(efc, "current_build_id", lambda: "build-b")
    assert (
        await efc.read_cached_entry(
            key,
            fresh_ttl_s=15.0,
            stale_ttl_s=60.0,
            redis_client=fake_redis,
            now=t0 + 5.0,
        )
        is None
    )


@pytest.mark.asyncio
async def test_l2_redis_error_fails_open():
    key = efc.faceted_response_key(days=7, page=1, per_page=25, valid_tags=[])
    broken_redis = _FakeRedis(fail=True)
    res = await efc.read_cached_entry(
        key,
        fresh_ttl_s=15.0,
        stale_ttl_s=60.0,
        redis_client=broken_redis,
    )
    assert res is None


@pytest.mark.asyncio
async def test_route_single_scan_cache_hit_and_pagination_facet_reuse():
    sql_calls: list[str] = []
    data_calls = 0

    class _FakeDb:
        async def execute(self, stmt, params=None):
            nonlocal data_calls
            text_sql = str(stmt)
            sql_calls.append(text_sql)
            result = MagicMock()
            if "jsonb_array_elements_text" in text_sql:
                result.all.return_value = [("sport:basketball", 42), ("tier:1", 10)]
                return result
            if "_total_count" in text_sql:
                data_calls += 1
                if data_calls > 1:
                    result.all.return_value = []
                else:
                    fake_event = Event(
                        id=101,
                        external_id="ext-101",
                        sport_id=1,
                        home_team_name="Madeup Home",
                        away_team_name="Madeup Away",
                        commence_time=events_routes.datetime.now(events_routes.timezone.utc),
                        status="scheduled",
                        event_tags=["sport:basketball", "tier:1"],
                        win_probability_sources={"betting": {"value": 0.6}},
                    )
                    fake_event.sport = Sport(id=1, key="basketball_nba", name="NBA", group="Basketball")
                    result.all.return_value = [(fake_event, 42)]
                return result
            result.scalar.return_value = 42
            result.all.return_value = []
            result.scalars.return_value.all.return_value = []
            return result

    app = FastAPI()
    app.include_router(events_routes.router, prefix="/api/events")
    fake_db = _FakeDb()

    async def _override_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_db

    async def _fake_ugr(db, events, **kwargs):
        return SimpleNamespace(events=list(events), by_id={})

    try:
        with (
            patch(
                "app.utils.unified_game_read.load_unified_game_reads",
                new=AsyncMock(side_effect=_fake_ugr),
            ),
            patch.object(events_routes, "_load_gei_percentiles", new=AsyncMock(return_value={})),
            patch.object(events_routes, "_build_team_lookup", new=AsyncMock(return_value={})),
        ):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                # 1. Cold page 1 executes data_q (with window count) + facet_sql, NO count_q.
                r1 = await client.get("/api/events/faceted?days=14&per_page=20&sport=basketball")
                assert r1.status_code == 200
                b1 = r1.json()
                assert b1["total"] == 42
                assert len(b1["events"]) == 1
                assert b1["filters"] == ["sport:basketball"]
                assert b1["facets"]["sport"][0] == {"tag": "sport:basketball", "count": 42}
                assert len(sql_calls) == 2
                assert any("_total_count" in s for s in sql_calls)
                assert sum("jsonb_array_elements_text" in s for s in sql_calls) == 1

                # 2. Equivalent tag param hits response cache (0 extra SQL) & preserves caller filters.
                sql_calls.clear()
                r2 = await client.get(
                    '/api/events/faceted?days=14&per_page=20&tags=["sport:basketball"]'
                )
                assert r2.status_code == 200
                assert r2.json()["total"] == 42
                assert r2.json()["filters"] == ["sport:basketball"]
                assert sql_calls == []

                # 3. Page 2 skips facet_sql completely via facets cache, and falls back to count_q on empty page.
                r3 = await client.get("/api/events/faceted?days=14&page=2&per_page=20&sport=basketball")
                assert r3.status_code == 200
                assert r3.json()["total"] == 42
                assert r3.json()["facets"] == b1["facets"]
                assert sum("jsonb_array_elements_text" in s for s in sql_calls) == 0
    finally:
        app.dependency_overrides.clear()
        events_routes._STALE_REFRESH_INFLIGHT.clear()
        efc._reset_for_tests()
        _rc._reset_last_good_for_tests()
        _rc._reset_inflight_for_tests()


def test_faceted_cache_sweep_does_not_evict_request_cache_last_good():
    _rc.remember_last_good("feed:main", {"ok": True}, built_at=100.0)
    _rc.remember_last_good("calibration:main", {"ok": True}, built_at=100.0)
    for page_idx in range(1, 65):
        key = efc.faceted_response_key(days=14, page=page_idx, per_page=100, valid_tags=[])
        efc.publish_cached_entry(key, {"page": page_idx}, stale_ttl_s=60.0, built_at=100.0 + page_idx)
    assert _rc.recall_last_good("feed:main") == {"ok": True}
    assert _rc.recall_last_good("calibration:main") == {"ok": True}
    assert len(efc._FACETED_L1) == efc._FACETED_L1_MAX


@pytest.mark.asyncio
async def test_degraded_batch_skips_response_cache_write():
    complete_flag = False
    odds_complete_flag = True
    ugr_calls = 0

    class _FakeDb:
        async def execute(self, stmt, params=None):
            text_sql = str(stmt)
            result = MagicMock()
            if "jsonb_array_elements_text" in text_sql:
                result.all.return_value = [("sport:basketball", 1)]
                return result
            if "_total_count" in text_sql:
                fake_event = Event(
                    id=202,
                    external_id="ext-202",
                    sport_id=1,
                    home_team_name="Madeup Home",
                    away_team_name="Madeup Away",
                    commence_time=events_routes.datetime.now(events_routes.timezone.utc),
                    status="scheduled",
                    event_tags=["sport:basketball"],
                    win_probability_sources={"betting": {"value": 0.55}},
                )
                fake_event.sport = Sport(id=1, key="basketball_nba", name="NBA", group="Basketball")
                result.all.return_value = [(fake_event, 1)]
                return result
            result.scalar.return_value = 1
            result.all.return_value = []
            result.scalars.return_value.all.return_value = []
            return result

    app = FastAPI()
    app.include_router(events_routes.router, prefix="/api/events")
    fake_db = _FakeDb()

    async def _override_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_db

    async def _fake_ugr(db, events, **kwargs):
        nonlocal ugr_calls
        ugr_calls += 1
        return SimpleNamespace(
            events=list(events),
            by_id={},
            complete=complete_flag,
            odds_complete=odds_complete_flag,
        )

    try:
        with (
            patch(
                "app.utils.unified_game_read.load_unified_game_reads",
                new=AsyncMock(side_effect=_fake_ugr),
            ),
            patch.object(events_routes, "_load_gei_percentiles", new=AsyncMock(return_value={})),
            patch.object(events_routes, "_build_team_lookup", new=AsyncMock(return_value={})),
        ):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                # 1. Tolerated external failure (complete=False) serves 200 but does not cache.
                r1 = await client.get("/api/events/faceted?days=7&per_page=20&sport=basketball")
                assert r1.status_code == 200
                assert ugr_calls == 1

                # 2. Next request also rebuilds when odds_complete=False, still skipping cache write.
                complete_flag = True
                odds_complete_flag = False
                r2 = await client.get("/api/events/faceted?days=7&per_page=20&sport=basketball")
                assert r2.status_code == 200
                assert ugr_calls == 2

                # 3. Healthy batch (complete=True & odds_complete=True) populates cache; 4th hits cache.
                odds_complete_flag = True
                r3 = await client.get("/api/events/faceted?days=7&per_page=20&sport=basketball")
                r4 = await client.get("/api/events/faceted?days=7&per_page=20&sport=basketball")
                assert r3.status_code == 200 and r4.status_code == 200
                assert ugr_calls == 3
    finally:
        app.dependency_overrides.clear()
        events_routes._STALE_REFRESH_INFLIGHT.clear()
        efc._reset_for_tests()
        _rc._reset_last_good_for_tests()
        _rc._reset_inflight_for_tests()
