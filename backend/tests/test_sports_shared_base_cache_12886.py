"""Tests for P1 #12886: personalized `mode=sports` over the shared pre-pers base.

Verifies:
1. Key derivation stays under `feed_cache:*` invalidation prefix and mirrors
   the anonymous page-base key with a separate namespace + independent kill switch.
2. An anonymous / prewarmed `mode=sports` build publishes a pre-personalization
   shared base containing enriched/venue-settled events (with `_event_pers_inputs`),
   raw tournaments/concepts, pre-admission sports futures (with `_sports_pers_inputs`),
   review decision maps, and live Sports "All" size scores.
3. Signed-in readers with saved follows, pins, sport affinities (boost + Nah),
   dismissed golf/concept cards, manual review steers, and sports futures crossing
   the 15 admission floor in both directions hit that shared base with ZERO calls
   to DB pool/scoring/size/review/venue loaders and produce EXACT parity against
   the cold DB build (including `sports_all_tucked` promotion, `total`, `has_more`,
   `personalized`, `personalization` counts, and cross-limit pagination slicing).
4. Privacy, isolation, and safety boundaries hold: two signed-in readers get
   distinct orderings from one shared base without mutating any shared/anon key;
   internal `_*` keys never leak; Discover and `my_teams_only` bypass it;
   prewarm rebuilds skip reading it and republish it; over-live-ceiling bases
   (including live games on page 2) and malformed blobs fail closed to a cold build;
   and `FEED_SPORTS_PERS_BASE=0` disables both read and write.
"""

from __future__ import annotations

import asyncio
import copy
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.dependencies.auth import get_optional_user
from app.routes import feed as feed_route
from app.services.database import get_db, get_db_rw
from app.utils import request_cache as rc
from app.utils.feed_cache import (
    FEED_PAGE_BASE_BUILT_AT_FIELD,
    FEED_RESPONSE_CACHE_PREFIX,
    FEED_RESPONSE_STALE_TTL_LIVE_SECONDS,
    FEED_SPORTS_PERS_BASE_CACHE_PREFIX,
    FEED_SPORTS_PERS_BASE_ENV,
    feed_page_base_cache_key,
    feed_sports_pers_base_cache_key,
    feed_sports_pers_base_enabled,
)
from app.utils.personalization import PersonalizationContext

# Frozen clock far from wall-clock drift checks (no near-today literal strings).
_FIXED_NOW = datetime(2030, 6, 15, 18, 0, 0, tzinfo=timezone.utc)
_FIXED_NOW_TS = _FIXED_NOW.timestamp()


class _FakeRedis:
    def __init__(self, contents: dict[str, str] | None = None):
        self.contents = dict(contents or {})
        self.gets: list[str] = []
        self.setex_calls: list[tuple[str, int, str]] = []

    async def mget(self, keys):
        return [await self.get(k) for k in keys]

    async def get(self, key):
        self.gets.append(key)
        return self.contents.get(key)

    async def setex(self, key, ttl, value):
        self.setex_calls.append((key, ttl, value))
        self.contents[key] = value
        return True

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.contents:
            return False
        self.contents[key] = value
        return True


def _make_user(user_id: int):
    return SimpleNamespace(id=user_id, email=f"reader{user_id}@example.test", is_admin=False)


def _mock_db():
    session = AsyncMock()
    empty_res = SimpleNamespace(all=lambda: [], scalars=lambda: SimpleNamespace(all=lambda: []))
    session.execute = AsyncMock(return_value=empty_res)
    session.rollback = AsyncMock()
    return session


def _event_item(
    event_id: int,
    *,
    home_id: int,
    away_id: int,
    sport_key: str,
    status: str = "live",
    base_score: int = 72,
    hours_offset: float = -1.0,
    home_name: str = "North Harbor Falcons",
    away_name: str = "Pine Valley Wolves",
    home_score: int | None = 21,
    away_score: int | None = 17,
    importance: str = "regular",
    hours_since_finish: float | None = None,
) -> dict:
    commence = (_FIXED_NOW + timedelta(hours=hours_offset)).isoformat()
    return {
        "type": "event",
        "score": base_score,
        "_rank_score": float(base_score),
        "_sort_time": (_FIXED_NOW + timedelta(hours=hours_offset)).timestamp(),
        "_quality_class": "event",
        "_quality_family_key": f"event:{sport_key}",
        "_quality_story_key": f"event:{event_id}",
        "_quality_ladder_or_bucket": False,
        "data": {
            "id": event_id,
            "status": status,
            "sport": sport_key,
            "sport_key": sport_key,
            "sport_name": sport_key.upper(),
            "commence_time": commence,
            "home_team_id": home_id,
            "away_team_id": away_id,
            "home_team_name": home_name,
            "away_team_name": away_name,
            "home_score": home_score,
            "away_score": away_score,
            "current_odds": {"home_win_prob": 0.58, "away_win_prob": 0.42},
        },
        "_event_pers_inputs": {
            "event_id": event_id,
            "event_status": status,
            "hours_since_finish": hours_since_finish,
            "base_score": base_score,
            "importance": importance,
            "sport_key": sport_key,
            "home_team_id": home_id,
            "away_team_id": away_id,
            "home_score": home_score,
            "away_score": away_score,
            "feature_tokens": [],
        },
    }


def _tournament_item(key: str, name: str, tour: str = "pga", base_score: int = 60) -> dict:
    return {
        "type": "tournament",
        "score": base_score,
        "_rank_score": float(base_score),
        "_sort_time": _FIXED_NOW_TS,
        "_quality_class": "tournament",
        "_quality_family_key": f"tournament:{tour}",
        "_quality_story_key": f"tournament:{key}",
        "_quality_ladder_or_bucket": False,
        "data": {
            "key": key,
            "name": name,
            "tour": tour,
            "status": "scheduled",
            "sport_key": f"golf_{tour}",
        },
    }


def _concept_item(key: str, name: str, domain: str = "ufc", base_score: int = 55) -> dict:
    return {
        "type": "concept",
        "score": base_score,
        "_rank_score": float(base_score),
        "_sort_time": _FIXED_NOW_TS,
        "_quality_class": "concept",
        "_quality_family_key": f"concept:{domain}",
        "_quality_story_key": f"concept:{key}",
        "_quality_ladder_or_bucket": False,
        "data": {
            "key": key,
            "name": name,
            "domain": domain,
            "status": "scheduled",
        },
    }


def _sports_future_item(
    market_id: int,
    *,
    name: str,
    sport_category: str,
    sport_key: str,
    outcome_team_ids: list[int],
    outcome_names: list[str],
    base_score: int,
    prob: float = 0.42,
) -> dict:
    return {
        "type": "futures",
        "score": base_score,
        "_rank_score": float(base_score),
        "_raw_market_name": name,
        "reason": "league_title",
        "headline": name,
        "context_summary": "Season title market",
        "_sort_time": _FIXED_NOW_TS + 86400 * 30,
        "_quality_class": "sports_title",
        "_quality_family_key": f"sports_title:{market_id}",
        "_quality_story_key": f"sports_story:{market_id}",
        "_quality_ladder_or_bucket": False,
        "data": {
            "id": market_id,
            "name": name,
            "source": "kalshi",
            "llm_sport_category": sport_category,
            "sport_key": sport_key,
            "top_outcomes": [
                {"name": outcome_names[0], "probability": prob},
                {"name": outcome_names[1], "probability": round(1.0 - prob, 4)},
            ],
        },
        "_sports_pers_inputs": {
            "base_score": base_score,
            "base_rank_score": float(base_score),
            "sport_category": sport_category,
            "outcome_team_ids": outcome_team_ids,
            "futures_market_id": market_id,
            "sport_key": sport_key,
            "outcome_names": outcome_names,
        },
    }


def _sample_world():
    """Return invented events, tournaments, concepts, futures, review rows, and size scores."""
    events = [
        # Major-league live game (North Harbor Falcons vs Pine Valley Wolves)
        _event_item(
            101,
            home_id=10,
            away_id=11,
            sport_key="basketball_nba",
            status="live",
            base_score=74,
            hours_offset=-1.0,
        ),
        # Minor-league upcoming game — tucked for anon, untucked when team 99 is followed
        _event_item(
            102,
            home_id=99,
            away_id=98,
            sport_key="icehockey_ahl",
            status="scheduled",
            base_score=48,
            hours_offset=2.0,
            home_name="Millbrook Owls",
            away_name="Riverport Foxes",
            home_score=None,
            away_score=None,
        ),
        # Second minor-league upcoming game — pinned for Reader A so untucked
        _event_item(
            103,
            home_id=88,
            away_id=87,
            sport_key="icehockey_ahl",
            status="scheduled",
            base_score=50,
            hours_offset=1.5,
            home_name="Cedar Bay Otters",
            away_name="Westfield Lynxes",
            home_score=None,
            away_score=None,
        ),
        # Third minor-league upcoming game — stays tucked for Reader A
        _event_item(
            105,
            home_id=77,
            away_id=76,
            sport_key="icehockey_ahl",
            status="scheduled",
            base_score=44,
            hours_offset=3.0,
            home_name="Harbor Pines Pikes",
            away_name="Brookside Herons",
            home_score=None,
            away_score=None,
        ),
        # Finished marquee game (gets freshness decay + #11296 pregame projection)
        _event_item(
            104,
            home_id=12,
            away_id=13,
            sport_key="americanfootball_nfl",
            status="completed",
            base_score=86,
            hours_offset=-5.0,
            home_name="Redwood Bears",
            away_name="Harbor Sharks",
            home_score=24,
            away_score=20,
            importance="playoff",
            hours_since_finish=2.5,
        ),
        # Raw-named sport event (#6444: review decision keys on category:tennis_other
        # before _publish_feed_item humanises sport_name to "Other Tennis")
        _event_item(
            106,
            home_id=55,
            away_id=56,
            sport_key="tennis_other",
            status="scheduled",
            base_score=66,
            hours_offset=2.5,
            home_name="Silver Pine Aces",
            away_name="Bayview Nets",
            home_score=None,
            away_score=None,
        ),
    ]
    events[0]["data"]["current_odds"]["projected_home_score"] = 108.5
    events[0]["data"]["current_odds"]["projected_away_score"] = 102.0
    events[4]["data"]["pregame_projection"] = {
        "projected_home_score": 23.4,
        "projected_away_score": 20.1,
    }
    events[5]["data"]["sport_name"] = "tennis_other"
    tournaments = [
        _tournament_item("oak_invitational", "Oak Invitational", tour="pga", base_score=64),
        _tournament_item("coast_classic", "Coast Classic", tour="lpga", base_score=58),
    ]
    concepts = [
        _concept_item("event:ufc:card_alpha", "Card Alpha", domain="ufc", base_score=62),
    ]
    futures = [
        # Boosted future: base_score=12 (<15 for anon), boosted >= 15 for team 10 follower!
        _sports_future_item(
            501,
            name="2030 Pro Hoop Finals Winner",
            sport_category="basketball",
            sport_key="basketball_nba",
            outcome_team_ids=[10, 11],
            outcome_names=["North Harbor Falcons", "Pine Valley Wolves"],
            base_score=12,
            prob=0.36,
        ),
        # Suppressed/nah future: base_score=18 (>=15 for anon), drops < 15 if sport suppressed!
        _sports_future_item(
            502,
            name="2030 Ice Cup Winner",
            sport_category="hockey",
            sport_key="icehockey_nhl",
            outcome_team_ids=[44, 45],
            outcome_names=["Summit Stags", "Glacier Hawks"],
            base_score=18,
            prob=0.22,
        ),
        # Healthy baseline future
        _sports_future_item(
            503,
            name="2030 Gridiron Bowl Winner",
            sport_category="football",
            sport_key="americanfootball_nfl",
            outcome_team_ids=[12, 13],
            outcome_names=["Redwood Bears", "Harbor Sharks"],
            base_score=76,
            prob=0.41,
        ),
    ]
    review_decisions = {
        ("event", "101"): "accepted_promote",
        ("futures", "503"): "accepted_downrank",
    }
    scoped_decisions: dict[tuple[str, str], str] = {
        ("event", "category:tennis_other"): "accepted_downrank",
    }
    size_scores = {101: 91.5}
    return events, tournaments, concepts, futures, review_decisions, scoped_decisions, size_scores


def _assert_no_internal_keys(obj, path="root"):
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert not (isinstance(k, str) and k.startswith("_")), (
                f"internal key leaked at {path}.{k}"
            )
            _assert_no_internal_keys(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _assert_no_internal_keys(item, f"{path}[{idx}]")


async def _drive_sports_request(
    *,
    redis: _FakeRedis,
    monkeypatch,
    ctx: PersonalizationContext,
    user=None,
    query: str = "/api/feed?mode=sports&limit=50&offset=0",
    world=None,
    prewarm: bool = False,
    spy_calls: list[str] | None = None,
    futures_timeout: bool = False,
    use_real_review: bool = False,
    review_rows: list | None = None,
):
    from app.main import app

    (
        events,
        tournaments,
        concepts,
        futures,
        review_decisions,
        scoped_decisions,
        size_scores,
    ) = world or _sample_world()

    calls = spy_calls if spy_calls is not None else []
    db = _mock_db()
    if review_rows is not None:
        rows_res = SimpleNamespace(
            all=lambda: list(review_rows),
            scalars=lambda: SimpleNamespace(all=lambda: []),
        )
        db.execute = AsyncMock(return_value=rows_res)

    async def _mock_get_db():
        yield db

    async def _mock_user():
        return user

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _mock_user

    monkeypatch.setattr(rc, "get_shared_async_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(rc, "schedule_background", lambda coro: asyncio.ensure_future(coro))
    # Clear process-local caches between runs so Redis behavior is tested cleanly.
    monkeypatch.setattr(rc, "remember_last_good", lambda *a, **k: None)
    monkeypatch.setattr(rc, "recall_last_good_entry", lambda *a, **k: (None, None))
    monkeypatch.setattr(feed_route, "_load_discover_runtime_config", AsyncMock(return_value={}))
    monkeypatch.setattr(feed_route, "_load_personalization_context", AsyncMock(return_value=ctx))
    monkeypatch.setattr(feed_route, "_request_utc_now", lambda: _FIXED_NOW, raising=False)
    monkeypatch.setattr(time, "time", lambda: _FIXED_NOW_TS)

    _orig_score_events = feed_route._score_events
    _orig_score_sports_futures = feed_route._score_sports_mode_futures

    async def _fake_score_events(
        db_arg,
        now,
        sport_filter,
        ctx_arg,
        *,
        my_teams_only=False,
        tag_filter=None,
        static_tag_filter=None,
        sports_mode=False,
        capture_pers_inputs=None,
        preloaded_scored_items=None,
        **kwargs,
    ):
        if preloaded_scored_items is not None:
            return await _orig_score_events(
                db_arg,
                now,
                sport_filter,
                ctx_arg,
                my_teams_only=my_teams_only,
                tag_filter=tag_filter,
                static_tag_filter=static_tag_filter,
                sports_mode=sports_mode,
                capture_pers_inputs=capture_pers_inputs,
                preloaded_scored_items=preloaded_scored_items,
            )
        calls.append("score_events")
        return await _orig_score_events(
            None,
            now,
            sport_filter,
            ctx_arg,
            my_teams_only=my_teams_only,
            tag_filter=tag_filter,
            static_tag_filter=static_tag_filter,
            sports_mode=sports_mode,
            capture_pers_inputs=capture_pers_inputs,
            preloaded_scored_items=copy.deepcopy(events),
        )

    async def _fake_score_tournaments(*a, **k):
        calls.append("score_tournaments")
        return copy.deepcopy(tournaments)

    async def _fake_score_concepts(*a, **k):
        calls.append("score_concepts")
        return copy.deepcopy(concepts)

    async def _fake_score_sports_futures(
        db_arg,
        now,
        sport_filter,
        ctx_arg,
        *,
        my_teams_only=False,
        capture_unpersonalized=None,
        preloaded_scored_items=None,
        **kwargs,
    ):
        if preloaded_scored_items is not None:
            return await _orig_score_sports_futures(
                db_arg,
                now,
                sport_filter,
                ctx_arg,
                my_teams_only=my_teams_only,
                capture_unpersonalized=capture_unpersonalized,
                preloaded_scored_items=preloaded_scored_items,
            )
        calls.append("score_sports_futures")
        if futures_timeout:
            raise asyncio.TimeoutError("simulated futures timeout")
        return await _orig_score_sports_futures(
            None,
            now,
            sport_filter,
            ctx_arg,
            my_teams_only=my_teams_only,
            capture_unpersonalized=capture_unpersonalized,
            preloaded_scored_items=copy.deepcopy(futures),
        )

    async def _fake_review(db, items, *, share_inputs=False, capture_decision_maps=None):
        calls.append("review_decisions")
        feed_route._apply_manual_review_decision_map(
            items, dict(review_decisions), dict(scoped_decisions)
        )
        if capture_decision_maps is not None:
            capture_decision_maps["decisions"] = dict(review_decisions)
            capture_decision_maps["scoped_decisions"] = dict(scoped_decisions)

    async def _fake_size_scores(db, items, **k):
        calls.append("size_scores")
        return dict(size_scores)

    async def _fake_enrich(db, items):
        calls.append("enrich_team_data")
        for it in items:
            if it.get("type") == "event":
                it["data"]["home_team_abbr"] = "NHF"

    async def _fake_venue(db, items, now):
        calls.append("venue_settlement")
        for it in items:
            if it.get("type") == "event" and it["data"]["id"] == 104:
                it["data"]["venue_settled"] = True
                it["data"]["venue_settled_result"] = "home_win"
        return "attached"

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return _FIXED_NOW.replace(tzinfo=None)
            return _FIXED_NOW.astimezone(tz)

    try:
        monkeypatch.setattr(feed_route, "datetime", _FrozenDatetime)
        import contextlib

        with contextlib.ExitStack() as stack:
            stack.enter_context(patch("app.main.init_db", new_callable=AsyncMock))
            stack.enter_context(patch("app.routes.feed._score_events", new=_fake_score_events))
            stack.enter_context(
                patch("app.routes.feed._score_golf_tournaments", new=_fake_score_tournaments)
            )
            stack.enter_context(
                patch("app.routes.feed._score_event_concepts", new=_fake_score_concepts)
            )
            stack.enter_context(
                patch("app.routes.feed._score_sports_mode_futures", new=_fake_score_sports_futures)
            )
            if not use_real_review:
                stack.enter_context(
                    patch("app.routes.feed._apply_manual_review_decisions", new=_fake_review)
                )
            stack.enter_context(
                patch("app.routes.feed._load_live_sports_size_scores", new=_fake_size_scores)
            )
            stack.enter_context(patch("app.routes.feed.enrich_event_team_data", new=_fake_enrich))
            stack.enter_context(
                patch("app.routes.feed._attach_feed_venue_settlement", new=_fake_venue)
            )
            asgi_app = app
            if prewarm:
                async def _prewarm_app(scope, receive, send):
                    if scope.get("type") == "http":
                        scope = {**scope, feed_route.FEED_PREWARM_SCOPE_KEY: True}
                    return await app(scope, receive, send)

                asgi_app = _prewarm_app
            scope_transport = ASGITransport(app=asgi_app)
            async with AsyncClient(transport=scope_transport, base_url="http://test") as ac:
                resp = await ac.get(query)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    finally:
        app.dependency_overrides.clear()
    return resp, calls


def test_key_prefix_and_kill_switch(monkeypatch):
    pb_key = feed_page_base_cache_key(limit=50, mode="sports")
    spb_key = feed_sports_pers_base_cache_key(pb_key)
    assert spb_key.startswith(f"{FEED_RESPONSE_CACHE_PREFIX}:")
    assert spb_key.startswith(f"{FEED_SPORTS_PERS_BASE_CACHE_PREFIX}:")
    assert spb_key != pb_key

    monkeypatch.delenv(FEED_SPORTS_PERS_BASE_ENV, raising=False)
    assert feed_sports_pers_base_enabled() is True
    for off in ("0", "false", "FALSE", " off ", "No"):
        monkeypatch.setenv(FEED_SPORTS_PERS_BASE_ENV, off)
        assert feed_sports_pers_base_enabled() is False
    for on in ("1", "true", "yes", "typo"):
        monkeypatch.setenv(FEED_SPORTS_PERS_BASE_ENV, on)
        assert feed_sports_pers_base_enabled() is True


@pytest.mark.asyncio
async def test_signed_in_sports_reader_matches_cold_build_with_zero_db_scoring(monkeypatch):
    # Reader A: follows major team 10 + minor team 99, pins event 103,
    # boosts basketball, suppresses hockey, dismisses oak_invitational tournament
    # and live event 101 (#10001: live games stay visible on mode=sports).
    reader_a_ctx = PersonalizationContext(
        is_authenticated=True,
        team_relations={
            10: {"follow"},
            99: {"follow"},
        },
        sport_affinities={
            "basketball": 1.0,
            "golf_pga": -1.0,
            "hockey": -0.8,
        },
        pinned_event_ids={103},
        recent_dismissed_event_ids={101},
        recent_dismissed_keys={"oak_invitational"},
    )
    reader_a = _make_user(701)

    # 1. Prewarm anonymous `mode=sports&limit=50` -> publishes `page_base` + `sports_pers_base`
    redis = _FakeRedis()
    warm_resp, warm_calls = await _drive_sports_request(
        redis=redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        query="/api/feed?mode=sports&limit=50&offset=0",
        prewarm=True,
    )
    assert warm_resp.status_code == 200
    assert "score_events" in warm_calls
    pb_key = feed_page_base_cache_key(limit=50, mode="sports")
    spb_key = feed_sports_pers_base_cache_key(pb_key)
    assert spb_key in redis.contents, "prewarm must publish sports_pers_base"
    assert f"{spb_key}:stale" in redis.contents

    # Snapshot shared keys so we can prove Reader A/B never mutate them.
    shared_before = dict(redis.contents)

    # 2. Reader A cold DB build (fresh empty Redis, kill switch irrelevant)
    cold_resp, cold_calls = await _drive_sports_request(
        redis=_FakeRedis(),
        monkeypatch=monkeypatch,
        ctx=reader_a_ctx,
        user=reader_a,
        query="/api/feed?mode=sports&limit=50&offset=0",
    )
    assert cold_resp.status_code == 200
    assert "score_events" in cold_calls
    assert "score_sports_futures" in cold_calls

    # 3. Reader A warm hit via `sports_pers_base` — ZERO scoring/DB calls!
    hit_resp, hit_calls = await _drive_sports_request(
        redis=redis,
        monkeypatch=monkeypatch,
        ctx=reader_a_ctx,
        user=reader_a,
        query="/api/feed?mode=sports&limit=50&offset=0",
    )
    assert hit_resp.status_code == 200
    assert hit_calls == [], f"expected zero DB/scoring calls, got {hit_calls}"
    assert hit_resp.headers["x-feed-cache"] == "page_base_hit"

    cold_body = cold_resp.json()
    hit_body = hit_resp.json()
    assert hit_body["cache"]["reason"] == "sports_pers_base"
    assert hit_body["items"] == cold_body["items"]
    assert hit_body["total"] == cold_body["total"]
    assert hit_body["has_more"] == cold_body["has_more"]
    assert hit_body["limit"] == cold_body["limit"]
    assert hit_body["offset"] == cold_body["offset"]
    assert hit_body["personalized"] is True
    assert hit_body["personalization"] == cold_body["personalization"]
    _assert_no_internal_keys(hit_body)

    # Verify all personalization semantics actually fired on the replay:
    items_by_key = {
        (it["type"], it["data"].get("id") or it["data"].get("key")): it
        for it in hit_body["items"]
    }
    # Major-league games (101 NBA, 104 NFL) stay untucked;
    # followed minor-league team 99 game (102) & pinned event (103) are promoted out of tucked;
    # unfollowed/unpinned minor-league game (105) stays tucked!
    assert items_by_key[("event", 101)]["data"].get("sports_all_tucked") is not True
    assert items_by_key[("event", 104)]["data"].get("sports_all_tucked") is not True
    assert items_by_key[("event", 102)]["data"].get("sports_all_tucked") is not True
    assert items_by_key[("event", 103)]["data"].get("sports_all_tucked") is not True
    assert items_by_key[("event", 105)]["data"].get("sports_all_tucked") is True
    # #10001: Discover dismissal of event 101 must NOT hide it on mode=sports.
    assert ("event", 101) in items_by_key
    # #11295 / #11296 projections survive intact on shared-base replay.
    assert items_by_key[("event", 101)]["data"]["current_odds"]["projected_home_score"] == 108.5
    assert items_by_key[("event", 101)]["data"]["current_odds"]["projected_away_score"] == 102.0
    assert items_by_key[("event", 104)]["data"]["pregame_projection"] == {
        "projected_home_score": 23.4,
        "projected_away_score": 20.1,
    }
    # #6444: family review decision keyed on raw category:tennis_other applies FIRST,
    # and sport_name is humanised to "Other Tennis" AFTER at _publish_feed_item.
    tennis_card = items_by_key[("event", 106)]
    assert tennis_card["data"]["sport_name"] == "Other Tennis"
    assert tennis_card["score"] < 66
    # Dismissed tournament dropped.
    assert ("tournament", "oak_invitational") not in items_by_key
    # Venue settlement survived on finished game 104.
    assert items_by_key[("event", 104)]["data"]["venue_settled"] is True
    # Boosted future 501 (base_score=12 < 15) IS admitted for Reader A!
    assert ("futures", 501) in items_by_key
    # Anonymous page did NOT include boosted future 501.
    anon_ids = {
        (it["type"], it["data"].get("id") or it["data"].get("key"))
        for it in warm_resp.json()["items"]
    }
    assert ("futures", 501) not in anon_ids

    # Shared keys untouched!
    assert redis.contents == shared_before

    # 4. Cross-limit pagination slicing: limit=20&offset=2 reuses limit=50 base!
    page_resp, page_calls = await _drive_sports_request(
        redis=redis,
        monkeypatch=monkeypatch,
        ctx=reader_a_ctx,
        user=reader_a,
        query="/api/feed?mode=sports&limit=2&offset=2",
    )
    assert page_resp.status_code == 200
    assert page_calls == []
    assert page_resp.json()["items"] == cold_body["items"][2:4]
    assert page_resp.json()["total"] == cold_body["total"]
    assert page_resp.json()["has_more"] == (4 < cold_body["total"])


@pytest.mark.asyncio
async def test_signed_in_sports_pages_match_all_48_ranked_cards_after_captions(monkeypatch):
    # #16621: interleave games with and without a usable caption, plus futures.
    # Sorting just the returned slice would move different cards on every read.
    events = []
    for i in range(46):
        game = _event_item(
            1000 + i,
            home_id=200 + 2 * i,
            away_id=201 + 2 * i,
            sport_key="basketball_nba",
            home_name=f"Harbor {i}",
            away_name=f"Valley {i}",
            hours_offset=-1 - i / 100,
        )
        if i % 2:
            game["context_summary"] = f"Harbor {i} leads by four points."
        events.append(game)
    _, _, _, futures, *_ = _sample_world()
    # Use the two futures above the admission floor for this reader.
    world = (events, [], [], futures[1:], {}, {}, {})
    ctx = PersonalizationContext(is_authenticated=True, pinned_event_ids={1000})
    reader = _make_user(702)

    async def read(limit, offset, shared=None):
        response, calls = await _drive_sports_request(
            redis=shared if shared is not None else _FakeRedis(),
            monkeypatch=monkeypatch,
            ctx=ctx,
            user=reader,
            query=f"/api/feed?mode=sports&limit={limit}&offset={offset}",
            world=world,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["personalized"] is True
        assert body["total"] == 48
        assert body["offset"] == offset
        assert body["has_more"] == (offset + limit < 48)
        if shared is None:
            assert "score_events" in calls
        else:
            assert calls == []
            assert body["cache"]["reason"] == "sports_pers_base"
        return body["items"]

    full = await read(50, 0)
    assert len(full) == len({(it["type"], it["data"]["id"]) for it in full}) == 48
    assert full[0]["data"]["id"] == 1000  # The pinned game has no caption.
    assert any(it.get("reason", "").endswith("by four points.") for it in full[:20])
    for offset in (0, 20, 40):
        assert await read(20, offset) == full[offset : offset + 20]

    shared = _FakeRedis()
    await _drive_sports_request(
        redis=shared,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        world=world,
        prewarm=True,
    )
    before = dict(shared.contents)
    assert await read(50, 0, shared) == full
    for offset in (0, 20, 40):
        assert await read(20, offset, shared) == full[offset : offset + 20]
    assert shared.contents == before


@pytest.mark.asyncio
@pytest.mark.parametrize("cached", [False, True], ids=["fresh", "cached"])
async def test_guest_sports_all_keeps_uneven_live_game_ahead_of_scheduled_pages(
    monkeypatch, cached
):
    # #13013 / #13887: a start-time caption must never outrank a live game.
    # Exercise the real Sports ranker, including when the live game starts last
    # in the scoring input and has neither a score nor a movement claim.
    sports = ["basketball_nba"] * 6 + ["icehockey_nhl"] * 6 + ["basketball_ncaab"] * 8
    events = []
    for i, sport in enumerate([*sports, "basketball_nba"]):
        live = i == len(sports)
        game = _event_item(
            1000 + i,
            home_id=200 + 2 * i,
            away_id=201 + 2 * i,
            sport_key=sport,
            status="live" if live else "scheduled",
            hours_offset=(-25 if live else 32 + i) / 60,
            home_name=f"Harbor {i}",
            away_name=f"Valley {i}",
            home_score=None,
            away_score=None,
        )
        game["data"].update(
            home_team=f"Harbor {i}",
            away_team=f"Valley {i}",
            current_odds={
                "home_win_prob": 0.70 if live else 0.50,
                "away_win_prob": 0.30 if live else 0.50,
            },
        )
        events.append(game)

    shared = _FakeRedis()

    async def read(limit, offset, *, prewarm=False):
        response, calls = await _drive_sports_request(
            redis=shared if cached else _FakeRedis(),
            monkeypatch=monkeypatch,
            ctx=PersonalizationContext(),
            query=f"/api/feed?mode=sports&include_futures=true&limit={limit}&offset={offset}",
            world=(events, [], [], [], {}, {}, {}),
            prewarm=prewarm,
        )
        assert response.status_code == 200
        body = response.json()
        if cached and not prewarm:
            assert calls == []
            assert body["cache"]["reason"] == "page_base"
        else:
            assert "score_events" in calls
        assert body["total"] == 21
        assert body["has_more"] == (offset + limit < 21)
        return body

    if cached:
        await read(50, 0, prewarm=True)
    before = dict(shared.contents)
    full = await read(21, 0)
    ids = [it["data"]["id"] for it in full["items"]]
    assert ids.index(1020) == 0
    assert sorted(ids) == list(range(1000, 1021))
    assert full["items"][0]["data"]["status"] == "live"
    first = await read(20, 0)
    last = await read(20, 20)
    assert first["items"] + last["items"] == full["items"]
    assert first["edition"] == last["edition"] == full["edition"]
    assert shared.contents == before


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [6, 48])
@pytest.mark.parametrize("status", ["live", "completed"])
async def test_guest_sports_orders_the_whole_opening_before_slicing(monkeypatch, size, status):
    # Pin the incoming rank, leaving the real route, projection, pagination
    # and cache paths in charge of everything after Sports ranking (#16621).
    from app.utils import sports_all_order

    monkeypatch.setattr(
        sports_all_order,
        "order_sports_all_feed",
        lambda items, **kw: sorted(items, key=lambda it: it["data"]["id"]),
    )
    events, futures = [], []
    for i in range(size):
        if i in (4, 33):
            futures.append(
                _sports_future_item(
                    1000 + i,
                    name=f"Harbor league {i} winner",
                    sport_category="basketball",
                    sport_key="basketball_nba",
                    outcome_team_ids=[10, 11],
                    outcome_names=["Harbor", "Valley"],
                    base_score=72,
                )
            )
        else:
            game = _event_item(
                1000 + i,
                home_id=200 + 2 * i,
                away_id=201 + 2 * i,
                sport_key="basketball_nba",
                status=status,
                home_score=None,
                away_score=None,
                home_name=f"Harbor {i}",
                away_name=f"Valley {i}",
            )
            game["data"].update(home_team=f"Harbor {i}", away_team=f"Valley {i}")
            if i % 2:
                game["context_summary"] = f"Harbor {i} led by four points at halftime."
            events.append(game)
    world = (events, [], [], futures, {}, {}, {})

    async def read(limit, offset, shared=None, *, prewarm=False):
        response, calls = await _drive_sports_request(
            redis=shared if shared is not None else _FakeRedis(),
            monkeypatch=monkeypatch,
            ctx=PersonalizationContext(),
            query=f"/api/feed?mode=sports&limit={limit}&offset={offset}",
            world=world,
            prewarm=prewarm,
        )
        assert response.status_code == 200
        body = response.json()
        assert "personalized" not in body
        assert body["total"] == size
        assert body["has_more"] == (offset + limit < size)
        if shared is not None and not prewarm:
            assert calls == []
            assert body["cache"]["reason"] == "page_base"
        else:
            assert "score_events" in calls
        return body

    full = await read(size, 0)
    ids = [it["data"]["id"] - 1000 for it in full["items"]]
    assert sorted(ids) == list(range(size))
    if status == "live":
        assert ids == list(range(size))
    else:
        # Unexplained finals still move behind cards with a caption.
        assert ids[2:4] == [4, 5]
    shared = _FakeRedis()
    await read(50, 0, shared, prewarm=True)
    before = dict(shared.contents)
    for cache in (None, shared):
        if size == 6:
            pair = await read(2, 2, cache)
            assert [it["data"]["id"] - 1000 for it in pair["items"]] == ids[2:4]
        for limit in ((1, 3, 6) if size == 6 else (20, 48)):
            for offset in range(0, size, limit):
                page = await read(limit, offset, cache)
                assert page["items"] == full["items"][offset : offset + limit]
                assert page["edition"] == full["edition"]
    assert shared.contents == before


@pytest.mark.asyncio
async def test_two_signed_in_readers_and_anonymous_stay_isolated(monkeypatch):
    redis = _FakeRedis()
    await _drive_sports_request(
        redis=redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        query="/api/feed?mode=sports&limit=50&offset=0",
        prewarm=True,
    )
    pb_key = feed_page_base_cache_key(limit=50, mode="sports")
    spb_key = feed_sports_pers_base_cache_key(pb_key)
    anon_before = redis.contents[pb_key]
    spb_before = redis.contents[spb_key]

    ctx_a = PersonalizationContext(
        is_authenticated=True,
        team_relations={10: {"follow"}, 99: {"follow"}},
        sport_affinities={"basketball": 1.0, "hockey": -0.8},
        recent_dismissed_event_ids={101},
        recent_dismissed_keys={"oak_invitational"},
    )
    ctx_b = PersonalizationContext(
        is_authenticated=True,
        team_relations={88: {"follow"}},
        sport_affinities={"hockey": 1.0, "basketball": -0.9},
        recent_dismissed_keys={"coast_classic", "event:ufc:card_alpha"},
    )
    cold_a, _ = await _drive_sports_request(
        redis=_FakeRedis(), monkeypatch=monkeypatch, ctx=ctx_a, user=_make_user(11)
    )
    cold_b, _ = await _drive_sports_request(
        redis=_FakeRedis(), monkeypatch=monkeypatch, ctx=ctx_b, user=_make_user(22)
    )
    cold_guest, _ = await _drive_sports_request(
        redis=_FakeRedis(), monkeypatch=monkeypatch, ctx=PersonalizationContext(), user=None
    )
    resp_a, calls_a = await _drive_sports_request(
        redis=redis, monkeypatch=monkeypatch, ctx=ctx_a, user=_make_user(11)
    )
    resp_b, calls_b = await _drive_sports_request(
        redis=redis, monkeypatch=monkeypatch, ctx=ctx_b, user=_make_user(22)
    )
    resp_guest, calls_guest = await _drive_sports_request(
        redis=redis, monkeypatch=monkeypatch, ctx=PersonalizationContext(), user=None
    )
    assert calls_a == []
    assert calls_b == []
    assert calls_guest == []

    body_a = resp_a.json()
    body_b = resp_b.json()
    body_guest = resp_guest.json()
    assert body_a["items"] == cold_a.json()["items"]
    assert body_b["items"] == cold_b.json()["items"]
    assert body_guest["items"] == cold_guest.json()["items"]
    assert body_a["items"] != body_b["items"]
    assert body_a["cache"]["reason"] == "sports_pers_base"
    assert body_b["cache"]["reason"] == "sports_pers_base"
    assert "personalized" not in body_guest
    assert "personalization" not in body_guest

    by_key_a = {(i["type"], i["data"].get("id") or i["data"].get("key")): i for i in body_a["items"]}
    by_key_b = {(i["type"], i["data"].get("id") or i["data"].get("key")): i for i in body_b["items"]}
    by_key_g = {(i["type"], i["data"].get("id") or i["data"].get("key")): i for i in body_guest["items"]}

    # Dismissals stay isolated per profile and never leak to other readers or guest.
    assert ("tournament", "oak_invitational") not in by_key_a
    assert ("tournament", "oak_invitational") in by_key_b
    assert ("tournament", "oak_invitational") in by_key_g
    assert ("tournament", "coast_classic") in by_key_a
    assert ("tournament", "coast_classic") not in by_key_b
    assert ("tournament", "coast_classic") in by_key_g
    assert ("concept", "event:ufc:card_alpha") in by_key_a
    assert ("concept", "event:ufc:card_alpha") not in by_key_b
    assert ("concept", "event:ufc:card_alpha") in by_key_g
    assert ("event", 101) in by_key_a

    # Follows & tucked markers stay isolated per profile and never leak to guest.
    assert by_key_a[("event", 102)]["data"].get("sports_all_tucked") is not True
    assert by_key_b[("event", 102)]["data"].get("sports_all_tucked") is True
    assert by_key_g[("event", 102)]["data"].get("sports_all_tucked") is True
    assert by_key_b[("event", 103)]["data"].get("sports_all_tucked") is not True
    assert by_key_a[("event", 103)]["data"].get("sports_all_tucked") is True

    # Futures < 15 admission & #6444 display rules stay exact and isolated.
    assert ("futures", 501) in by_key_a
    assert ("futures", 501) not in by_key_b
    assert ("futures", 501) not in by_key_g
    for view in (by_key_a, by_key_b, by_key_g):
        assert view[("event", 106)]["data"]["sport_name"] == "Other Tennis"
        assert view[("event", 106)]["score"] < 66
        assert view[("event", 101)]["data"]["current_odds"]["projected_home_score"] == 108.5
        assert view[("event", 104)]["data"]["pregame_projection"]["projected_home_score"] == 23.4

    _assert_no_internal_keys(body_a)
    _assert_no_internal_keys(body_b)
    _assert_no_internal_keys(body_guest)
    assert redis.contents[pb_key] == anon_before
    assert redis.contents[spb_key] == spb_before


@pytest.mark.asyncio
async def test_games_only_sports_mode_preserves_mark_sports_all_tucked(monkeypatch):
    ctx = PersonalizationContext(
        is_authenticated=True,
        team_relations={99: {"follow"}},
    )
    redis = _FakeRedis()
    await _drive_sports_request(
        redis=redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        query="/api/feed?mode=sports&include_futures=false&limit=50&offset=0",
        prewarm=True,
    )
    cold_resp, _ = await _drive_sports_request(
        redis=_FakeRedis(),
        monkeypatch=monkeypatch,
        ctx=ctx,
        user=_make_user(42),
        query="/api/feed?mode=sports&include_futures=false&limit=50&offset=0",
    )
    hit_resp, hit_calls = await _drive_sports_request(
        redis=redis,
        monkeypatch=monkeypatch,
        ctx=ctx,
        user=_make_user(42),
        query="/api/feed?mode=sports&include_futures=false&limit=50&offset=0",
    )
    assert hit_calls == []
    assert hit_resp.json()["items"] == cold_resp.json()["items"]
    assert hit_resp.json()["cache"]["reason"] == "sports_pers_base"


@pytest.mark.asyncio
async def test_safety_boundaries_fail_closed(monkeypatch):
    ctx = PersonalizationContext(
        is_authenticated=True,
        team_relations={10: {"follow"}},
    )
    redis = _FakeRedis()
    await _drive_sports_request(
        redis=redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        query="/api/feed?mode=sports&limit=50&offset=0",
        prewarm=True,
    )
    pb_key = feed_page_base_cache_key(limit=50, mode="sports")
    spb_key = feed_sports_pers_base_cache_key(pb_key)

    # 1. Prewarm rebuild NEVER reads sports_pers_base.
    _, prewarm_calls = await _drive_sports_request(
        redis=redis,
        monkeypatch=monkeypatch,
        ctx=ctx,
        user=_make_user(55),
        query="/api/feed?mode=sports&limit=50&offset=0",
        prewarm=True,
    )
    assert "score_events" in prewarm_calls

    # 2. Discover mode NEVER reads sports_pers_base.
    _, disc_calls = await _drive_sports_request(
        redis=redis,
        monkeypatch=monkeypatch,
        ctx=ctx,
        user=_make_user(55),
        query="/api/feed?mode=discover&limit=50&offset=0",
    )
    assert "score_events" in disc_calls

    # 3. my_teams_only NEVER reads sports_pers_base.
    _, mt_calls = await _drive_sports_request(
        redis=redis,
        monkeypatch=monkeypatch,
        ctx=ctx,
        user=_make_user(55),
        query="/api/feed?mode=sports&my_teams_only=true&limit=50&offset=0",
    )
    assert "score_events" in mt_calls

    # 4. Over-live-ceiling base (even if live game is past page 1!) fails closed.
    aged_blob = json.loads(redis.contents[spb_key])
    aged_blob[FEED_PAGE_BASE_BUILT_AT_FIELD] = (
        _FIXED_NOW_TS - FEED_RESPONSE_STALE_TTL_LIVE_SECONDS - 1
    )
    aged_redis = _FakeRedis({spb_key: json.dumps(aged_blob)})
    _, aged_calls = await _drive_sports_request(
        redis=aged_redis,
        monkeypatch=monkeypatch,
        ctx=ctx,
        user=_make_user(55),
        query="/api/feed?mode=sports&limit=1&offset=3",
    )
    assert "score_events" in aged_calls

    # 5. Malformed / wrong-version blob fails closed.
    bad_redis = _FakeRedis({spb_key: json.dumps({"v": 999, "event_items": "nope"})})
    _, bad_calls = await _drive_sports_request(
        redis=bad_redis,
        monkeypatch=monkeypatch,
        ctx=ctx,
        user=_make_user(55),
    )
    assert "score_events" in bad_calls

    # 6. Kill switch disables read and write.
    monkeypatch.setenv(FEED_SPORTS_PERS_BASE_ENV, "0")
    off_redis = _FakeRedis({spb_key: redis.contents[spb_key]})
    _, off_calls = await _drive_sports_request(
        redis=off_redis,
        monkeypatch=monkeypatch,
        ctx=ctx,
        user=_make_user(55),
    )
    assert "score_events" in off_calls
    empty_off_redis = _FakeRedis()
    await _drive_sports_request(
        redis=empty_off_redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        prewarm=True,
    )
    assert spb_key not in empty_off_redis.contents


@pytest.mark.asyncio
async def test_degraded_build_never_publishes_sports_pers_base(monkeypatch):
    redis = _FakeRedis()
    resp, _ = await _drive_sports_request(
        redis=redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        query="/api/feed?mode=sports&limit=50&offset=0",
        prewarm=True,
        futures_timeout=True,
    )
    assert resp.status_code == 200
    assert resp.json().get("build_quality") == "degraded"
    pb_key = feed_page_base_cache_key(limit=50, mode="sports")
    spb_key = feed_sports_pers_base_cache_key(pb_key)
    assert spb_key not in redis.contents
    assert f"{spb_key}:stale" not in redis.contents


@pytest.mark.asyncio
@pytest.mark.parametrize("include_control", [True, False], ids=["with_control_504", "only_withheld_501"])
async def test_sparse_empty_guest_page_still_withholds_needs_data_fix_future(
    monkeypatch, include_control
):
    """#12886 Checker finding: an empty guest Sports page must still load and store
    review decisions when pre-admission sports futures sit below the < 15 cutoff."""
    feed_route._pic.clear_shared_builds("review_decisions")
    futures = [
        _sports_future_item(
            501,
            name="2030 Pro Hoop Finals Winner",
            sport_category="basketball",
            sport_key="basketball_nba",
            outcome_team_ids=[10, 11],
            outcome_names=["North Harbor Falcons", "Pine Valley Wolves"],
            base_score=12,
            prob=0.36,
        ),
    ]
    if include_control:
        futures.append(
            _sports_future_item(
                504,
                name="2030 Pro Hoop Cup Winner",
                sport_category="basketball",
                sport_key="basketball_nba",
                outcome_team_ids=[10, 11],
                outcome_names=["North Harbor Falcons", "Pine Valley Wolves"],
                base_score=12,
                prob=0.28,
            )
        )
    sparse_world = ([], [], [], futures, {}, {}, {})
    review_rows = [
        SimpleNamespace(
            item_type="futures",
            item_id="501",
            decision="needs_data_fix",
            family_key=None,
        )
    ]
    query = "/api/feed?mode=sports&sport=basketball&limit=50&offset=0"
    redis = _FakeRedis()

    # 1. Guest build: zero games/tournaments/concepts and futures below 15 -> empty page.
    guest_resp, _ = await _drive_sports_request(
        redis=redis,
        monkeypatch=monkeypatch,
        ctx=PersonalizationContext(),
        user=None,
        query=query,
        world=sparse_world,
        use_real_review=True,
        review_rows=review_rows,
    )
    assert guest_resp.status_code == 200
    assert guest_resp.json()["items"] == []
    assert guest_resp.json()["total"] == 0

    pb_key = feed_page_base_cache_key(limit=50, mode="sports", sport="basketball")
    spb_key = feed_sports_pers_base_cache_key(pb_key)
    assert spb_key in redis.contents
    stored_spb = json.loads(redis.contents[spb_key])
    assert ["futures", "501", "needs_data_fix"] in stored_spb["review_decisions"]

    # 2. All three signed-in boost paths must withhold 501 and match cold builds.
    boost_profiles = [
        (
            "team_follow",
            PersonalizationContext(is_authenticated=True, team_relations={10: {"follow"}}),
        ),
        (
            "pin",
            PersonalizationContext(is_authenticated=True, pinned_futures_ids={501, 504}),
        ),
        (
            "affinity",
            PersonalizationContext(is_authenticated=True, sport_affinities={"basketball": 1.0}),
        ),
    ]
    expected_ids = [504] if include_control else []
    for idx, (label, ctx) in enumerate(boost_profiles):
        reader = _make_user(800 + idx)
        cold_resp, _ = await _drive_sports_request(
            redis=_FakeRedis(),
            monkeypatch=monkeypatch,
            ctx=ctx,
            user=reader,
            query=query,
            world=sparse_world,
            use_real_review=True,
            review_rows=review_rows,
        )
        hit_resp, hit_calls = await _drive_sports_request(
            redis=redis,
            monkeypatch=monkeypatch,
            ctx=ctx,
            user=reader,
            query=query,
            world=sparse_world,
            use_real_review=True,
            review_rows=review_rows,
        )
        assert hit_calls == [], f"{label} hit should not rebuild DB pools: {hit_calls}"
        assert hit_resp.json()["cache"]["reason"] == "sports_pers_base", label
        assert [it["data"]["id"] for it in cold_resp.json()["items"]] == expected_ids, label
        assert [it["data"]["id"] for it in hit_resp.json()["items"]] == expected_ids, label
        assert hit_resp.json()["items"] == cold_resp.json()["items"], label
        assert hit_resp.json()["total"] == len(expected_ids), label
    feed_route._pic.clear_shared_builds("review_decisions")
