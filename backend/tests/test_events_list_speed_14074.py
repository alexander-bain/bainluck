"""Tests for isolated L1/L2 SWR cache, singleflight, and completeness gate on GET /api/events (#14074)."""

from __future__ import annotations

import asyncio
import time
import zlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Event, Sport
from app.routes import events as events_route
from app.utils import events_list_cache, request_cache
from app.utils.db_session_identity import current_build_id
from app.utils.pregame_projection import (
    REASON_READ_FAILED as _PREGAME_REASON_READ_FAILED,
    UNAVAILABLE_KEY as _PREGAME_UNAVAILABLE_KEY,
)


@pytest.fixture(autouse=True)
def _clean_events_list_cache():
    events_list_cache._reset_for_tests()
    request_cache._reset_last_good_for_tests()
    request_cache._reset_inflight_for_tests()
    yield
    events_list_cache._reset_for_tests()
    request_cache._reset_last_good_for_tests()
    request_cache._reset_inflight_for_tests()


class _FakeRedis:
    def __init__(self, *, fail_get: bool = False, fail_set: bool = False) -> None:
        self.store: dict[str, tuple[bytes, int | None]] = {}
        self.fail_get = fail_get
        self.fail_set = fail_set

    async def get(self, key: str):
        if self.fail_get:
            raise ConnectionError("redis get failed")
        item = self.store.get(key)
        return item[0] if item is not None else None

    async def set(self, key: str, val: bytes, ex: int | None = None):
        if self.fail_set:
            raise ConnectionError("redis set failed")
        self.store[key] = (val, ex)
        return True


def test_events_list_response_key_normalizes_all_params() -> None:
    k_none = events_list_cache.events_list_response_key(
        sport="basketball_nba",
        status=None,
        days=14,
        past_days=3,
        limit=50,
        offset=0,
        league_page=True,
    )
    k_empty = events_list_cache.events_list_response_key(
        sport="basketball_nba",
        status="",
        days=14,
        past_days=3,
        limit=50,
        offset=0,
        league_page=True,
    )
    assert k_none == k_empty == "events:list:v1:basketball_nba::14:3:50:0:1"

    k_space_sport = events_list_cache.events_list_response_key(
        sport=" basketball_nba ",
        status=None,
        days=14,
        past_days=3,
        limit=50,
        offset=0,
        league_page=True,
    )
    k_space_status = events_list_cache.events_list_response_key(
        sport="basketball_nba",
        status=" ",
        days=14,
        past_days=3,
        limit=50,
        offset=0,
        league_page=True,
    )
    assert k_space_sport != k_none
    assert k_space_status != k_none

    k_diff_league = events_list_cache.events_list_response_key(
        sport="basketball_nba",
        status=None,
        days=14,
        past_days=3,
        limit=50,
        offset=0,
        league_page=False,
    )
    k_diff_status = events_list_cache.events_list_response_key(
        sport="basketball_nba",
        status="scheduled",
        days=14,
        past_days=3,
        limit=50,
        offset=0,
        league_page=True,
    )
    k_diff_offset = events_list_cache.events_list_response_key(
        sport="basketball_nba",
        status=None,
        days=14,
        past_days=3,
        limit=50,
        offset=50,
        league_page=True,
    )
    assert len({k_none, k_diff_league, k_diff_status, k_diff_offset}) == 4


def test_ttl_policy_for_events_live_and_imminent_vs_idle() -> None:
    now = datetime(2026, 5, 1, 18, 0, tzinfo=timezone.utc)
    assert events_list_cache.ttl_policy_for_events([], now=now) == (
        events_list_cache.IDLE_FRESH_TTL_S,
        events_list_cache.IDLE_STALE_TTL_S,
    )
    assert events_list_cache.ttl_policy_for_events(
        [{"status": "scheduled", "commence_time": (now + timedelta(minutes=30)).isoformat()}],
        now=now,
    ) == (events_list_cache.IDLE_FRESH_TTL_S, events_list_cache.IDLE_STALE_TTL_S)
    assert events_list_cache.ttl_policy_for_events(
        [{"status": "scheduled", "commence_time": (now + timedelta(minutes=4)).isoformat()}],
        now=now,
    ) == (events_list_cache.LIVE_FRESH_TTL_S, events_list_cache.LIVE_STALE_TTL_S)
    assert events_list_cache.ttl_policy_for_events(
        [{"status": "live", "commence_time": (now - timedelta(hours=1)).isoformat()}],
        now=now,
    ) == (events_list_cache.LIVE_FRESH_TTL_S, events_list_cache.LIVE_STALE_TTL_S)


@pytest.mark.asyncio
async def test_compressed_l1_and_redis_l2_roundtrip_preserves_built_at_and_build_id(monkeypatch) -> None:
    monkeypatch.setenv(events_list_cache.EVENTS_LIST_CACHE_SHARED_ENV, "1")
    fake_redis = _FakeRedis()
    payload = {"events": [{"id": 1, "status": "scheduled"}], "count": 1}
    t0 = 1_700_000_000.0

    events_list_cache.publish_cached_entry(
        "events:list:v1:basketball_nba::14:3:200:0:0",
        payload,
        fresh_ttl_s=30.0,
        stale_ttl_s=180.0,
        redis_client=fake_redis,
        built_at=t0,
    )
    redis_key = f"{events_list_cache._REDIS_PREFIX}events:list:v1:basketball_nba::14:3:200:0:0"
    for _ in range(50):
        if redis_key in fake_redis.store:
            break
        await asyncio.sleep(0.01)

    assert redis_key in fake_redis.store
    raw_blob, ex = fake_redis.store[redis_key]
    assert ex == 195
    # Envelope is zlib-compressed.
    assert zlib.decompress(raw_blob).startswith(b"{")

    # Simulate cold worker (empty L1) reading from L2 and preserving original built_at.
    events_list_cache._reset_for_tests()
    stale_calls = 0

    def _on_stale() -> None:
        nonlocal stale_calls
        stale_calls += 1

    # Fresh read at t0 + 10s -> no stale refresh.
    got = await events_list_cache.read_cached_entry(
        "events:list:v1:basketball_nba::14:3:200:0:0",
        on_stale=_on_stale,
        redis_client=fake_redis,
        now=t0 + 10.0,
    )
    assert got == payload
    assert stale_calls == 0

    # Promoted L1 entry must preserve t0, so reading at t0 + 45s (> 30s fresh TTL) triggers SWR once.
    got_stale = await events_list_cache.read_cached_entry(
        "events:list:v1:basketball_nba::14:3:200:0:0",
        on_stale=_on_stale,
        redis_client=fake_redis,
        now=t0 + 45.0,
    )
    assert got_stale == payload
    assert stale_calls == 1

    # Past stale TTL -> expired miss.
    events_list_cache._reset_for_tests()
    expired = await events_list_cache.read_cached_entry(
        "events:list:v1:basketball_nba::14:3:200:0:0",
        on_stale=_on_stale,
        redis_client=fake_redis,
        now=t0 + 181.0,
    )
    assert expired is None

    # Build ID mismatch -> rejected on both L1 and L2.
    monkeypatch.setattr(events_list_cache, "current_build_id", lambda: "new-release-999")
    assert (
        await events_list_cache.read_cached_entry(
            "events:list:v1:basketball_nba::14:3:200:0:0",
            redis_client=fake_redis,
            now=t0 + 5.0,
        )
        is None
    )
    assert current_build_id() != "new-release-999"


def test_l1_bounded_eviction_does_not_touch_request_cache_last_good() -> None:
    sentinel = {"events": [{"id": 999}], "count": 1}
    request_cache.remember_last_good("feed:all:20:0", sentinel)
    t0 = time.time()

    total_entries = events_list_cache._EVENTS_LIST_L1_MAX + 12
    for idx in range(total_entries):
        events_list_cache.publish_cached_entry(
            f"events:list:v1:nba::14:3:50:{idx}:1",
            {"events": [], "count": idx},
            fresh_ttl_s=30.0,
            stale_ttl_s=180.0,
            built_at=t0,
        )

    assert len(events_list_cache._EVENTS_LIST_L1) == events_list_cache._EVENTS_LIST_L1_MAX
    assert "events:list:v1:nba::14:3:50:0:1" not in events_list_cache._EVENTS_LIST_L1
    assert f"events:list:v1:nba::14:3:50:{total_entries - 1}:1" in events_list_cache._EVENTS_LIST_L1
    assert request_cache.recall_last_good("feed:all:20:0") == sentinel


@pytest.mark.asyncio
async def test_read_cached_entry_fails_open_on_redis_outage(monkeypatch) -> None:
    monkeypatch.setenv(events_list_cache.EVENTS_LIST_CACHE_SHARED_ENV, "1")
    broken_redis = _FakeRedis(fail_get=True, fail_set=True)
    payload = {"events": [{"id": 7}], "count": 1}
    t0 = time.time()

    events_list_cache.publish_cached_entry(
        "events:list:v1:nhl::14:3:200:0:0",
        payload,
        fresh_ttl_s=30.0,
        stale_ttl_s=180.0,
        redis_client=broken_redis,
        built_at=t0,
    )
    for _ in range(5):
        await asyncio.sleep(0.01)
    assert await events_list_cache.read_cached_entry(
        "events:list:v1:nhl::14:3:200:0:0",
        redis_client=broken_redis,
        now=t0 + 1.0,
    ) == payload

    events_list_cache._reset_for_tests()
    assert (
        await events_list_cache.read_cached_entry(
            "events:list:v1:nhl::14:3:200:0:0",
            redis_client=broken_redis,
            now=t0 + 1.0,
        )
        is None
    )


@pytest.mark.asyncio
async def test_is_cacheable_db_false_for_sqlite_and_respects_env(monkeypatch) -> None:
    class _FakeDialectSession(AsyncSession):
        def __init__(self, dialect_name: str) -> None:
            self._dialect_name = dialect_name

        def get_bind(self, mapper=None, clause=None, bind=None, **kw):
            return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect_name))

    assert events_list_cache.is_cacheable_db(_FakeDialectSession("sqlite")) is False

    pg_like = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    )
    assert events_list_cache.is_cacheable_db(pg_like) is False  # not an AsyncSession instance

    fake_pg = _FakeDialectSession("postgresql")
    monkeypatch.setenv(events_list_cache.EVENTS_LIST_CACHE_ENV, "1")
    assert events_list_cache.is_cacheable_db(fake_pg) is True
    monkeypatch.setenv(events_list_cache.EVENTS_LIST_CACHE_ENV, "0")
    assert events_list_cache.is_cacheable_db(fake_pg) is False


@pytest.mark.asyncio
async def test_list_events_singleflight_coalesces_and_preserves_envelope(monkeypatch) -> None:
    monkeypatch.setattr(events_list_cache, "events_list_cache_shared_enabled", lambda: False)
    monkeypatch.setenv(events_list_cache.EVENTS_LIST_CACHE_ENV, "1")

    sport = Sport(
        id=1,
        key="basketball_nba",
        name="NBA",
        group="Basketball",
        active=True,
    )
    ev = Event(
        id=9101,
        external_id="evt-14074-sf",
        sport_id=sport.id,
        sport=sport,
        home_team_name="East Bay",
        away_team_name="West Peak",
        commence_time=datetime.now(timezone.utc) + timedelta(hours=3),
        status="scheduled",
        win_probability_sources={"espn": {"home_win_probability": 0.55}},
    )

    class _FakePgSession(AsyncSession):
        def __init__(self) -> None:
            pass

        def get_bind(self, mapper=None, clause=None, bind=None, **kw):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, *_args, **_kwargs):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [ev]))

    build_calls = 0

    async def _fake_unified(*_args, **_kwargs):
        nonlocal build_calls
        build_calls += 1
        await asyncio.sleep(0.02)
        return SimpleNamespace(
            events=[ev],
            by_id={},
            folded_card_map={},
            fold_result=SimpleNamespace(dropped_ids=(), folded_count=0, merged_sources=()),
            complete=True,
            odds_complete=True,
        )

    monkeypatch.setattr("app.utils.unified_game_read.load_unified_game_reads", _fake_unified)
    monkeypatch.setattr(events_route, "read_pregame_projections", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "attach_venue_settlement", AsyncMock())
    monkeypatch.setattr(events_route, "attach_settled_prematch_odds", AsyncMock())
    monkeypatch.setattr(events_route, "_load_gei_percentiles", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "_build_team_lookup", AsyncMock(return_value={}))
    fake_db = _FakePgSession()

    results = await asyncio.gather(
        *(
            events_route.list_events(
                sport="basketball_nba",
                days=14,
                past_days=3,
                limit=50,
                offset=0,
                db=fake_db,
                league_page=True,
            )
            for _ in range(5)
        )
    )
    assert build_calls == 1
    for res in results:
        assert set(res.keys()) == {"events", "count", "next_offset"}
        assert res["count"] == 1

    # Subsequent call hits L1 without rebuilding.
    cached_res = await events_route.list_events(
        sport="basketball_nba",
        days=14,
        past_days=3,
        limit=50,
        offset=0,
        db=fake_db,
        league_page=True,
    )
    assert build_calls == 1
    assert cached_res == results[0]

    # Non-league_page keeps exact legacy envelope {"events", "count"} (no cache metadata).
    non_league = await events_route.list_events(
        sport="basketball_nba",
        days=14,
        past_days=3,
        limit=200,
        offset=0,
        db=fake_db,
        league_page=False,
    )
    assert set(non_league.keys()) == {"events", "count"}
    assert build_calls == 2


@pytest.mark.asyncio
async def test_list_events_swr_serves_stale_and_schedules_refresh(monkeypatch) -> None:
    monkeypatch.setattr(events_list_cache, "is_cacheable_db", lambda _db: True)
    monkeypatch.setattr(events_list_cache, "events_list_cache_shared_enabled", lambda: False)

    key = events_list_cache.events_list_response_key(
        sport="icehockey_nhl",
        status="scheduled",
        days=14,
        past_days=3,
        limit=50,
        offset=0,
        league_page=True,
    )
    stale_payload = {"events": [{"id": 1, "status": "scheduled"}], "count": 1, "next_offset": None}
    # Force age > fresh_ttl_s and <= stale_ttl_s by stamping built_at in the past.
    events_list_cache.publish_cached_entry(
        key,
        stale_payload,
        fresh_ttl_s=30.0,
        stale_ttl_s=180.0,
        built_at=time.time() - 60.0,
    )

    orig_rebuild = events_route._rebuild_events_list_cache
    refreshed = AsyncMock()
    monkeypatch.setattr(events_route, "_rebuild_events_list_cache", refreshed)

    got = await events_route.list_events(
        sport="icehockey_nhl",
        status="scheduled",
        days=14,
        past_days=3,
        limit=50,
        offset=0,
        db=object(),  # type: ignore[arg-type]
        league_page=True,
    )
    assert got == stale_payload
    await asyncio.sleep(0)
    refreshed.assert_awaited_once()

    # Verify _rebuild_events_list_cache runs list_events under force_refresh=True and clears token.
    seen_force_flags: list[bool] = []

    class _CtxSession:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            return False

    monkeypatch.setattr(events_route, "_rebuild_events_list_cache", orig_rebuild)
    monkeypatch.setattr("app.services.database.async_session_maker", lambda: _CtxSession())

    async def _fake_list_events(**_kwargs):
        seen_force_flags.append(events_list_cache.should_force_refresh())
        return stale_payload

    monkeypatch.setattr(events_route, "list_events", _fake_list_events)
    await events_route._rebuild_events_list_cache(
        sport="icehockey_nhl",
        status="scheduled",
        days=14,
        past_days=3,
        limit=50,
        offset=0,
        league_page=True,
    )
    assert seen_force_flags == [True]
    assert events_list_cache.should_force_refresh() is False


@pytest.mark.asyncio
async def test_build_events_list_payload_completeness_gate_skips_incomplete_reads(monkeypatch) -> None:
    monkeypatch.setattr(events_list_cache, "events_list_cache_shared_enabled", lambda: False)
    monkeypatch.setenv(events_list_cache.EVENTS_LIST_CACHE_ENV, "1")

    sport = Sport(
        id=1,
        key="basketball_nba",
        name="NBA",
        group="Basketball",
        active=True,
    )
    ev = Event(
        id=9001,
        external_id="evt-14074-completeness",
        sport_id=sport.id,
        sport=sport,
        home_team_name="North Harbor",
        away_team_name="South Ridge",
        commence_time=datetime.now(timezone.utc) - timedelta(hours=3),
        status="completed",
        home_score=102,
        away_score=98,
        win_probability_sources={"espn": {"home_win_probability": 0.62}},
    )

    class _FakeSession(AsyncSession):
        def __init__(self) -> None:
            pass

        def get_bind(self, mapper=None, clause=None, bind=None, **kw):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, *_args, **_kwargs):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [ev]))

    session = _FakeSession()
    unified_flag = {"complete": False, "odds_complete": True}
    pregame_flag = {"failed": False}

    async def _fake_unified(*_args, **_kwargs):
        return SimpleNamespace(
            events=[ev],
            by_id={},
            folded_card_map={},
            fold_result=SimpleNamespace(dropped_ids=(), folded_count=0, merged_sources=()),
            complete=unified_flag["complete"],
            odds_complete=unified_flag["odds_complete"],
        )

    async def _fake_pregame(*_args, **_kwargs):
        if pregame_flag["failed"]:
            return {ev.id: {_PREGAME_UNAVAILABLE_KEY: _PREGAME_REASON_READ_FAILED}}
        return {}

    monkeypatch.setattr("app.utils.unified_game_read.load_unified_game_reads", _fake_unified)
    monkeypatch.setattr(events_route, "read_pregame_projections", _fake_pregame)
    monkeypatch.setattr(events_route, "attach_venue_settlement", AsyncMock())
    monkeypatch.setattr(events_route, "attach_settled_prematch_odds", AsyncMock())
    monkeypatch.setattr(events_route, "_load_gei_percentiles", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "_build_team_lookup", AsyncMock(return_value={}))

    cache_key = "events:list:v1:basketball_nba::7:1:200:0:0"

    # 1. complete=False -> must not publish.
    await events_route.list_events(sport="basketball_nba", db=session)
    assert cache_key not in events_list_cache._EVENTS_LIST_L1

    # 2. odds_complete=False -> must not publish.
    unified_flag.update({"complete": True, "odds_complete": False})
    await events_route.list_events(sport="basketball_nba", db=session)
    assert cache_key not in events_list_cache._EVENTS_LIST_L1

    # 3. pregame projection READ_FAILED -> must not publish.
    unified_flag.update({"complete": True, "odds_complete": True})
    pregame_flag["failed"] = True
    await events_route.list_events(sport="basketball_nba", db=session)
    assert cache_key not in events_list_cache._EVENTS_LIST_L1

    # 4. complete=True, odds_complete=True, projections healthy -> publishes to L1.
    pregame_flag["failed"] = False
    payload = await events_route.list_events(sport="basketball_nba", db=session)
    assert payload["count"] == 1
    assert set(payload.keys()) == {"events", "count"}
    assert cache_key in events_list_cache._EVENTS_LIST_L1


@pytest.mark.asyncio
async def test_list_events_stray_whitespace_does_not_poison_real_league_key(monkeypatch) -> None:
    monkeypatch.setattr(events_list_cache, "events_list_cache_shared_enabled", lambda: False)
    monkeypatch.setenv(events_list_cache.EVENTS_LIST_CACHE_ENV, "1")

    sport = Sport(id=1, key="basketball_nba", name="NBA", group="Basketball", active=True)
    ev = Event(
        id=9002,
        external_id="evt-14074-space",
        sport_id=sport.id,
        sport=sport,
        home_team_name="Oak City",
        away_team_name="Pine Bay",
        commence_time=datetime.now(timezone.utc) + timedelta(hours=2),
        status="scheduled",
        win_probability_sources={"espn": {"home_win_probability": 0.58}},
    )

    class _SpaceAwareSession(AsyncSession):
        def __init__(self) -> None:
            self.calls = 0

        def get_bind(self, mapper=None, clause=None, bind=None, **kw):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, *_args, **_kwargs):
            self.calls += 1
            rows = [] if self.calls == 1 else [ev]
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))

    async def _fake_unified(_db, rows, *_args, **_kwargs):
        return SimpleNamespace(
            events=list(rows),
            by_id={},
            folded_card_map={},
            fold_result=SimpleNamespace(dropped_ids=(), folded_count=0, merged_sources=()),
            complete=True,
            odds_complete=True,
        )

    monkeypatch.setattr("app.utils.unified_game_read.load_unified_game_reads", _fake_unified)
    monkeypatch.setattr(events_route, "read_pregame_projections", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "attach_venue_settlement", AsyncMock())
    monkeypatch.setattr(events_route, "attach_settled_prematch_odds", AsyncMock())
    monkeypatch.setattr(events_route, "_load_gei_percentiles", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "_build_team_lookup", AsyncMock(return_value={}))

    db = _SpaceAwareSession()
    empty_res = await events_route.list_events(sport=" basketball_nba", db=db)
    assert empty_res["count"] == 0

    real_res = await events_route.list_events(sport="basketball_nba", db=db)
    assert real_res["count"] == 1


@pytest.mark.asyncio
async def test_list_events_league_page_preserves_master_50_row_cap(monkeypatch) -> None:
    monkeypatch.setattr(events_list_cache, "events_list_cache_shared_enabled", lambda: False)
    monkeypatch.setenv(events_list_cache.EVENTS_LIST_CACHE_ENV, "1")

    sport = Sport(id=1, key="basketball_nba", name="NBA", group="Basketball", active=True)
    events_batch = [
        Event(
            id=9100 + i,
            external_id=f"evt-14074-limit-{i}",
            sport_id=sport.id,
            sport=sport,
            home_team_name=f"Home {i}",
            away_team_name=f"Away {i}",
            commence_time=datetime.now(timezone.utc) + timedelta(hours=3 + i),
            status="scheduled",
            win_probability_sources={"espn": {"home_win_probability": 0.52}},
        )
        for i in range(60)
    ]

    class _FakeSession(AsyncSession):
        def __init__(self) -> None:
            pass

        def get_bind(self, mapper=None, clause=None, bind=None, **kw):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, query, *_args, **_kwargs):
            # Honor SQL LIMIT just like Postgres does on master's `limit = min(limit, 50)`.
            limit_clause = getattr(query, "_limit_clause", None)
            sql_limit = getattr(limit_clause, "value", None)
            sliced = events_batch[: int(sql_limit)] if isinstance(sql_limit, int) else events_batch
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(sliced)))

    async def _fake_unified(_db, rows, *_args, **_kwargs):
        return SimpleNamespace(
            events=list(rows),
            by_id={},
            folded_card_map={},
            fold_result=SimpleNamespace(dropped_ids=(), folded_count=0, merged_sources=()),
            complete=True,
            odds_complete=True,
        )

    monkeypatch.setattr("app.utils.unified_game_read.load_unified_game_reads", _fake_unified)
    monkeypatch.setattr(events_route, "read_pregame_projections", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "attach_venue_settlement", AsyncMock())
    monkeypatch.setattr(events_route, "attach_settled_prematch_odds", AsyncMock())
    monkeypatch.setattr(events_route, "_load_gei_percentiles", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "_build_team_lookup", AsyncMock(return_value={}))

    res = await events_route.list_events(
        sport="basketball_nba",
        days=14,
        past_days=3,
        limit=200,
        offset=0,
        db=_FakeSession(),
        league_page=True,
    )
    assert res["count"] == 50
    assert len(res["events"]) == 50
    assert res["next_offset"] == 50


@pytest.mark.asyncio
async def test_list_events_soft_read_failures_skip_publish(monkeypatch) -> None:
    monkeypatch.setattr(events_list_cache, "events_list_cache_shared_enabled", lambda: False)
    monkeypatch.setenv(events_list_cache.EVENTS_LIST_CACHE_ENV, "1")

    sport = Sport(id=1, key="tennis_atp", name="ATP", group="Tennis", active=True)
    # Completed fixture >4h ago with no score -> asks venue settlement AND asks settled prematch odds.
    ev = Event(
        id=9201,
        external_id="evt-14074-soft-fail",
        sport_id=sport.id,
        sport=sport,
        home_team_name="Devon Cole",
        away_team_name="Soren Reid",
        commence_time=datetime.now(timezone.utc) - timedelta(hours=5),
        status="scheduled",
        opening_home_probability=0.55,
        opening_away_probability=0.45,
        win_probability_sources={"betting": {"home_win_probability": 0.55}},
    )

    class _SoftFailSession(AsyncSession):
        def __init__(self, *, fail_mode: str) -> None:
            self.fail_mode = fail_mode

        def get_bind(self, mapper=None, clause=None, bind=None, **kw):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def begin_nested(self):
            return SimpleNamespace(
                commit=AsyncMock(),
                rollback=AsyncMock(),
            )

        async def execute(self, stmt, *_args, **_kwargs):
            stmt_text = str(stmt)
            if "SET LOCAL statement_timeout" in stmt_text:
                return SimpleNamespace()
            if "futures_outcomes" in stmt_text and self.fail_mode == "venue":
                raise RuntimeError("venue settlement db hiccup")
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [ev]))

    async def _fake_unified(_db, rows, *_args, **_kwargs):
        return SimpleNamespace(
            events=list(rows),
            by_id={},
            folded_card_map={},
            fold_result=SimpleNamespace(dropped_ids=(), folded_count=0, merged_sources=()),
            complete=True,
            odds_complete=True,
        )

    monkeypatch.setattr("app.utils.unified_game_read.load_unified_game_reads", _fake_unified)
    monkeypatch.setattr(events_route, "read_pregame_projections", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "_load_gei_percentiles", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "_build_team_lookup", AsyncMock(return_value={}))

    # 1. Venue settlement failure caught internally -> payload returns, cache stays empty.
    res_venue = await events_route.list_events(
        sport="tennis_atp", db=_SoftFailSession(fail_mode="venue")
    )
    assert res_venue["count"] == 1
    assert events_list_cache._EVENTS_LIST_L1 == {}

    # 2. Settled prematch venue read fails internally -> payload returns, cache stays empty.
    completed_ev = Event(
        id=9202,
        external_id="evt-14074-soft-fail-prematch",
        sport_id=sport.id,
        sport=sport,
        home_team_name="Devon Cole",
        away_team_name="Soren Reid",
        commence_time=datetime.now(timezone.utc) - timedelta(hours=5),
        status="completed",
        home_score=2,
        away_score=0,
        opening_home_probability=0.55,
        opening_away_probability=0.45,
        win_probability_sources={"espn": {"home_win_probability": 0.99}},
    )

    class _PrematchFailSession(_SoftFailSession):
        async def execute(self, stmt, *_args, **_kwargs):
            stmt_text = str(stmt)
            if "SET LOCAL statement_timeout" in stmt_text:
                return SimpleNamespace()
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [completed_ev]))

    monkeypatch.setattr(events_route, "attach_venue_settlement", AsyncMock())
    monkeypatch.setattr(
        "app.utils.settled_prematch_batch.fetch_prematch_prior_rows",
        AsyncMock(side_effect=RuntimeError("prematch venue query timeout")),
    )
    res_prematch = await events_route.list_events(
        sport="tennis_atp", db=_PrematchFailSession(fail_mode="prematch")
    )
    assert res_prematch["count"] == 1
    assert events_list_cache._EVENTS_LIST_L1 == {}


@pytest.mark.asyncio
async def test_list_events_cancelled_leader_does_not_fail_waiters(monkeypatch) -> None:
    monkeypatch.setattr(events_list_cache, "events_list_cache_shared_enabled", lambda: False)
    monkeypatch.setenv(events_list_cache.EVENTS_LIST_CACHE_ENV, "1")

    sport = Sport(id=1, key="basketball_nba", name="NBA", group="Basketball", active=True)
    ev = Event(
        id=9301,
        external_id="evt-14074-cancel-leader",
        sport_id=sport.id,
        sport=sport,
        home_team_name="Harbor Hawks",
        away_team_name="Valley Owls",
        commence_time=datetime.now(timezone.utc) + timedelta(hours=4),
        status="scheduled",
        win_probability_sources={"espn": {"home_win_probability": 0.61}},
    )

    class _FakeSession(AsyncSession):
        def __init__(self) -> None:
            pass

        def get_bind(self, mapper=None, clause=None, bind=None, **kw):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, *_args, **_kwargs):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [ev]))

    leader_started = asyncio.Event()
    release_leader = asyncio.Event()
    calls = 0

    async def _fake_unified(_db, rows, *_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            leader_started.set()
            await release_leader.wait()
        return SimpleNamespace(
            events=list(rows),
            by_id={},
            folded_card_map={},
            fold_result=SimpleNamespace(dropped_ids=(), folded_count=0, merged_sources=()),
            complete=True,
            odds_complete=True,
        )

    monkeypatch.setattr("app.utils.unified_game_read.load_unified_game_reads", _fake_unified)
    monkeypatch.setattr(events_route, "read_pregame_projections", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "attach_venue_settlement", AsyncMock())
    monkeypatch.setattr(events_route, "attach_settled_prematch_odds", AsyncMock())
    monkeypatch.setattr(events_route, "_load_gei_percentiles", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "_build_team_lookup", AsyncMock(return_value={}))

    db = _FakeSession()
    leader_task = asyncio.create_task(events_route.list_events(sport="basketball_nba", db=db))
    await leader_started.wait()
    waiter_task = asyncio.create_task(events_route.list_events(sport="basketball_nba", db=db))
    await asyncio.sleep(0)

    leader_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leader_task

    waiter_res = await waiter_task
    assert waiter_res["count"] == 1
    assert calls == 2
    assert len(events_list_cache._EVENTS_LIST_L1) == 1
