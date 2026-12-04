"""Tests for #14346 (Decision 548: A) — Your Interests: More · Normal · Less · Hide."""

from __future__ import annotations

import pytest

from app.routes.feed import (
    PersonalizationContext,
    _keyed_item_sport_identity,
    apply_discover_display_chain,
)
from app.routes.user import _compress_sport_affinities, _expand_sport_affinities
from app.utils.feed_cache import (
    bump_user_feed_prefs_revision,
    feed_response_cache_key,
    get_user_feed_prefs_revision,
)
from app.utils.personalization import (
    HIDE_AFFINITY_VALUE,
    LESS_AFFINITY_VALUE,
    MORE_AFFINITY_VALUE,
    NORMAL_AFFINITY_VALUE,
    filter_hidden_sport_items,
    is_hide_affinity_value,
    is_sport_hidden,
    normalize_sport_affinity_tier,
)


@pytest.fixture(autouse=True)
def _pre_190_game_admission(monkeypatch):
    """Keep synthetic test event items out of Ruling 190 game-reason filtering."""
    monkeypatch.setenv("DISCOVER_GAME_NEEDS_REASON", "false")


def _event_item(
    event_id: int,
    *,
    sport_key: str = "baseball_mlb",
    sport_category: str = "baseball",
    home_team_id: int = 10,
    away_team_id: int = 20,
    score: float = 82.0,
) -> dict:
    return {
        "type": "event",
        "score": score,
        "_rank_score": score,
        "_sort_time": 0,
        "_home_team_id": home_team_id,
        "_away_team_id": away_team_id,
        "headline": f"Event {event_id}",
        "data": {
            "id": event_id,
            "sport_key": sport_key,
            "sport_category": sport_category,
            "home_team": f"Home {event_id}",
            "away_team": f"Away {event_id}",
            "home_team_id": home_team_id,
            "away_team_id": away_team_id,
            "home_team_data": {"id": home_team_id, "logo": "https://example.com/h.png"},
            "away_team_data": {"id": away_team_id, "logo": "https://example.com/a.png"},
            "status": "live",
        },
    }


def _futures_item(
    futures_id: int,
    *,
    sport_key: str = "baseball_mlb",
    sport_category: str = "baseball",
    team_id: int | None = None,
    score: float = 80.0,
) -> dict:
    return {
        "type": "futures",
        "score": score,
        "_rank_score": score,
        "_sort_time": 0,
        "_team_id": team_id,
        "headline": f"Futures {futures_id}",
        "data": {
            "id": futures_id,
            "name": f"Futures {futures_id}",
            "sport": sport_key,
            "llm_sport_category": sport_category,
            "team_id": team_id,
            "outcomes": [{"name": "Yes", "probability": 0.5}],
        },
    }


def _tournament_item(tour: str = "pga", score: float = 78.0) -> dict:
    return {
        "type": "tournament",
        "score": score,
        "_rank_score": score,
        "_sort_time": 0,
        "headline": f"Tournament {tour}",
        "data": {"id": 901, "tour": tour},
    }


def _concept_item(domain: str = "ufc", score: float = 79.0) -> dict:
    return {
        "type": "concept",
        "score": score,
        "_rank_score": score,
        "_sort_time": 0,
        "headline": f"Concept {domain}",
        "data": {"id": 902, "domain": domain},
    }


class TestSportAffinityTierMappingAndCompression:
    def test_old_and_new_values_map_to_four_tiers(self):
        assert normalize_sport_affinity_tier(MORE_AFFINITY_VALUE) == "more"
        assert normalize_sport_affinity_tier(1.0) == "more"
        assert normalize_sport_affinity_tier(NORMAL_AFFINITY_VALUE) == "normal"
        assert normalize_sport_affinity_tier(0.3) == "normal"
        assert normalize_sport_affinity_tier(LESS_AFFINITY_VALUE) == "less"
        assert normalize_sport_affinity_tier(0.1) == "less"
        # Legacy "Nah" (0.0) maps to "less" without changing meaning into Hide
        assert normalize_sport_affinity_tier(0.0) == "less"
        assert normalize_sport_affinity_tier(HIDE_AFFINITY_VALUE) == "hide"
        assert normalize_sport_affinity_tier(-1.0) == "hide"
        assert normalize_sport_affinity_tier(None) == "unset"
        # Unified Hide predicate: both normalize_sport_affinity_tier and
        # is_sport_hidden enforce HIDE_AFFINITY_THRESHOLD (-0.5), never diverging on (-0.5, 0).
        assert is_hide_affinity_value(-0.4) is False
        assert normalize_sport_affinity_tier(-0.4) == "less"
        assert is_hide_affinity_value(-0.5) is True
        assert normalize_sport_affinity_tier(-0.5) == "hide"
        ctx_border = PersonalizationContext(
            is_authenticated=True, sport_affinities={"baseball_mlb": -0.4}
        )
        assert is_sport_hidden(ctx_border, sport_key="baseball_mlb") is False
        ctx_hidden = PersonalizationContext(
            is_authenticated=True, sport_affinities={"baseball_mlb": -0.5}
        )
        assert is_sport_hidden(ctx_hidden, sport_key="baseball_mlb") is True

    def test_compress_and_expand_preserve_negative_hide_value(self):
        expanded = _expand_sport_affinities(
            {"baseball": -1.0, "nba": 1.0, "tennis": 0.1, "politics": 0.3}
        )
        assert expanded["baseball_mlb"] == -1.0
        compressed = _compress_sport_affinities(expanded)
        assert compressed["baseball"] == -1.0
        assert compressed["nba"] == 1.0
        assert compressed["tennis"] == 0.1
        assert compressed["politics"] == 0.3


class TestDiscoverHideBehavior:
    def test_hide_removes_hidden_sport_across_all_card_types_in_discover(self):
        ctx = PersonalizationContext(
            is_authenticated=True,
            sport_affinities={
                "baseball_mlb": -1.0,
                "golf_pga": -1.0,
                "mma_mixed_martial_arts": -1.0,
                "basketball_nba": 1.0,
            },
        )
        items = [
            _event_item(1, sport_key="baseball_mlb", sport_category="baseball"),
            _futures_item(2, sport_key="baseball_mlb", sport_category="baseball"),
            _tournament_item("pga"),
            _concept_item("ufc"),
            _event_item(5, sport_key="basketball_nba", sport_category="basketball", home_team_id=55, away_team_id=56),
            _futures_item(6, sport_key="politics", sport_category="politics"),
        ]
        served, meta = apply_discover_display_chain(
            items,
            limit=20,
            ctx=ctx,
            event_pct=0.2,
            cold_start=False,
        )
        assert meta["hidden_sport_filtered_count"] == 4
        served_types_ids = {(it["type"], (it.get("data") or {}).get("id")) for it in served}
        assert served_types_ids == {("event", 5), ("futures", 6)}

    def test_legacy_nah_zero_never_hides_cards(self):
        ctx = PersonalizationContext(
            is_authenticated=True,
            sport_affinities={"baseball_mlb": 0.0, "golf_pga": 0.0, "mma_mixed_martial_arts": 0.0},
        )
        assert is_sport_hidden(ctx, sport_key="baseball_mlb", sport_category="baseball") is False
        items = [
            _event_item(1, sport_key="baseball_mlb", sport_category="baseball"),
            _futures_item(2, sport_key="baseball_mlb", sport_category="baseball"),
            _tournament_item("pga"),
            _concept_item("ufc"),
        ]
        served, meta = apply_discover_display_chain(
            items,
            limit=20,
            ctx=ctx,
            event_pct=0.2,
            cold_start=False,
        )
        assert meta["hidden_sport_filtered_count"] == 0
        assert len(served) == 4

    @pytest.mark.parametrize("relation", ["follow", "local", "alma_mater"])
    def test_followed_local_or_alma_mater_team_stays_even_when_sport_hidden(self, relation: str):
        ctx = PersonalizationContext(
            is_authenticated=True,
            sport_affinities={"baseball_mlb": -1.0},
            team_relations={42: {relation}},
        )
        kept_event = _event_item(
            10,
            sport_key="baseball_mlb",
            sport_category="baseball",
            home_team_id=42,
            away_team_id=99,
        )
        kept_futures = _futures_item(
            11,
            sport_key="baseball_mlb",
            sport_category="baseball",
            team_id=42,
        )
        hidden_event = _event_item(
            12,
            sport_key="baseball_mlb",
            sport_category="baseball",
            home_team_id=88,
            away_team_id=89,
        )
        kept, count = filter_hidden_sport_items(
            [kept_event, kept_futures, hidden_event],
            ctx=ctx,
            sport_identity_fn=_keyed_item_sport_identity,
        )
        assert count == 1
        assert [it["data"]["id"] for it in kept] == [10, 11]

    def test_pinned_cards_stay_even_when_sport_hidden(self):
        ctx = PersonalizationContext(
            is_authenticated=True,
            sport_affinities={"baseball_mlb": -1.0},
            pinned_event_ids={101},
            pinned_futures_ids={202},
        )
        pinned_event = _event_item(101, sport_key="baseball_mlb", sport_category="baseball")
        pinned_future = _futures_item(202, sport_key="baseball_mlb", sport_category="baseball")
        other_event = _event_item(103, sport_key="baseball_mlb", sport_category="baseball")
        served, meta = apply_discover_display_chain(
            [pinned_event, pinned_future, other_event],
            limit=20,
            ctx=ctx,
            event_pct=0.2,
            cold_start=False,
        )
        assert meta["hidden_sport_filtered_count"] == 1
        assert {(it["type"], it["data"]["id"]) for it in served} == {
            ("event", 101),
            ("futures", 202),
        }

    def test_hiding_all_sports_leaves_zero_cards_cleanly_and_never_runs_on_sports_or_my_stuff(self):
        ctx = PersonalizationContext(
            is_authenticated=True,
            sport_affinities={"baseball_mlb": -1.0, "basketball_nba": -1.0},
        )
        items = [
            _event_item(1, sport_key="baseball_mlb", sport_category="baseball"),
            _event_item(2, sport_key="basketball_nba", sport_category="basketball"),
        ]
        served_discover, meta_discover = apply_discover_display_chain(
            items, limit=20, ctx=ctx, event_pct=0.2, cold_start=False
        )
        assert served_discover == []
        assert meta_discover["hidden_sport_filtered_count"] == 2

        # Sports tab / My Stuff do not hide cards via Discover Hide
        served_sports, meta_sports = apply_discover_display_chain(
            items, limit=20, ctx=ctx, event_pct=0.8, sports_mode=True, cold_start=False
        )
        assert len(served_sports) == 2
        assert meta_sports["hidden_sport_filtered_count"] == 0

        served_my_stuff, meta_my_stuff = apply_discover_display_chain(
            items, limit=20, ctx=ctx, event_pct=0.2, my_teams_only=True, cold_start=False
        )
        assert len(served_my_stuff) == 2
        assert meta_my_stuff["hidden_sport_filtered_count"] == 0

    def test_sport_only_futures_hide_requires_every_league_of_split_sport_hidden(self):
        # Hide College Basketball only -> basketball-only futures card STAYS,
        # basketball_ncaab card GOES, basketball_nba card STAYS.
        ctx_cbb_only = PersonalizationContext(
            is_authenticated=True,
            sport_affinities=_expand_sport_affinities({"college_basketball": -1.0}),
        )
        basketball_only = _futures_item(
            301, sport_key="", sport_category="basketball"
        )
        cbb_card = _futures_item(
            302, sport_key="basketball_ncaab", sport_category="basketball"
        )
        nba_card = _futures_item(
            303, sport_key="basketball_nba", sport_category="basketball"
        )
        assert is_sport_hidden(ctx_cbb_only, sport_key=None, sport_category="basketball") is False
        served, meta = apply_discover_display_chain(
            [basketball_only, cbb_card, nba_card],
            limit=20,
            ctx=ctx_cbb_only,
            event_pct=0.2,
            cold_start=False,
        )
        assert meta["hidden_sport_filtered_count"] == 1
        assert [it["data"]["id"] for it in served] == [301, 303]

        # Hide NBA only + College Basketball = More -> basketball_nba GOES, basketball-only STAYS.
        ctx_nba_hide_cbb_more = PersonalizationContext(
            is_authenticated=True,
            sport_affinities=_expand_sport_affinities(
                {"nba": -1.0, "college_basketball": 1.0}
            ),
        )
        assert is_sport_hidden(ctx_nba_hide_cbb_more, sport_key="basketball_nba", sport_category="basketball") is True
        assert is_sport_hidden(ctx_nba_hide_cbb_more, sport_key=None, sport_category="basketball") is False
        served2, meta2 = apply_discover_display_chain(
            [basketball_only, cbb_card, nba_card],
            limit=20,
            ctx=ctx_nba_hide_cbb_more,
            event_pct=0.2,
            cold_start=False,
        )
        assert meta2["hidden_sport_filtered_count"] == 1
        assert [it["data"]["id"] for it in served2] == [301, 302]

        # Hide NBA AND College Basketball -> basketball-only GOES.
        ctx_both_bball = PersonalizationContext(
            is_authenticated=True,
            sport_affinities=_expand_sport_affinities(
                {"nba": -1.0, "college_basketball": -1.0}
            ),
        )
        assert is_sport_hidden(ctx_both_bball, sport_key=None, sport_category="basketball") is True
        served3, meta3 = apply_discover_display_chain(
            [basketball_only, cbb_card, nba_card],
            limit=20,
            ctx=ctx_both_bball,
            event_pct=0.2,
            cold_start=False,
        )
        assert meta3["hidden_sport_filtered_count"] == 3
        assert served3 == []

        # Hide NFL only -> americanfootball_nfl GOES, football-only STAYS;
        # hide NFL + College Football -> football-only GOES.
        football_only = _futures_item(401, sport_key="", sport_category="football")
        nfl_card = _futures_item(402, sport_key="americanfootball_nfl", sport_category="football")
        ncaaf_card = _futures_item(403, sport_key="americanfootball_ncaaf", sport_category="football")
        ctx_nfl_only = PersonalizationContext(
            is_authenticated=True,
            sport_affinities=_expand_sport_affinities({"nfl": -1.0}),
        )
        assert is_sport_hidden(ctx_nfl_only, sport_key=None, sport_category="football") is False
        served4, meta4 = apply_discover_display_chain(
            [football_only, nfl_card, ncaaf_card],
            limit=20,
            ctx=ctx_nfl_only,
            event_pct=0.2,
            cold_start=False,
        )
        assert meta4["hidden_sport_filtered_count"] == 1
        assert [it["data"]["id"] for it in served4] == [401, 403]

        ctx_both_fball = PersonalizationContext(
            is_authenticated=True,
            sport_affinities=_expand_sport_affinities({"nfl": -1.0, "college_football": -1.0}),
        )
        assert is_sport_hidden(ctx_both_fball, sport_key=None, sport_category="football") is True

    def test_prefs_rev_cache_key_preserves_anon_keys_and_invalidates_on_bump(self):
        base = feed_response_cache_key(user_id=None, session_id=None, limit=20, offset=0)
        with_none = feed_response_cache_key(
            user_id=None, session_id=None, limit=20, offset=0, prefs_rev=None
        )
        assert with_none == base

        user_rev0 = feed_response_cache_key(
            user_id=9, session_id=None, limit=20, offset=0, prefs_rev=None
        )
        user_rev1 = feed_response_cache_key(
            user_id=9, session_id=None, limit=20, offset=0, prefs_rev="1"
        )
        user_rev2 = feed_response_cache_key(
            user_id=9, session_id=None, limit=20, offset=0, prefs_rev="2"
        )
        assert user_rev0 != user_rev1
        assert user_rev1 != user_rev2

    @pytest.mark.asyncio
    async def test_prefs_rev_helpers_reuse_shared_client_never_aclose_and_fail_open(
        self, monkeypatch
    ):
        from unittest.mock import AsyncMock
        import app.utils.request_cache as rc

        class _FakeSharedRedis:
            def __init__(self):
                self.aclose = AsyncMock()
                self.get = AsyncMock(return_value=b"7")
                self.incr = AsyncMock(return_value=8)
                self.expire = AsyncMock(return_value=True)

        fake = _FakeSharedRedis()
        monkeypatch.setattr(rc, "get_shared_async_redis", AsyncMock(return_value=fake))

        # Reads and bumps via shared client without ever calling aclose()
        assert await get_user_feed_prefs_revision(42) == "7"
        assert await bump_user_feed_prefs_revision(42) == "8"
        fake.aclose.assert_not_called()

        # Fail open when shared client call errors -> None, keeping base no-rev key
        failing = _FakeSharedRedis()
        failing.get = AsyncMock(side_effect=RuntimeError("redis timeout"))
        failing.incr = AsyncMock(side_effect=RuntimeError("redis timeout"))
        assert await get_user_feed_prefs_revision(42, redis=failing) is None
        assert await bump_user_feed_prefs_revision(42, redis=failing) is None
        failing.aclose.assert_not_called()

        base = feed_response_cache_key(user_id=42, limit=20, offset=0)
        rev_on_failure = await get_user_feed_prefs_revision(42, redis=failing)
        assert (
            feed_response_cache_key(user_id=42, limit=20, offset=0, prefs_rev=rev_on_failure)
            == base
        )

        # Fail open when get_shared_async_redis itself raises
        monkeypatch.setattr(
            rc, "get_shared_async_redis", AsyncMock(side_effect=ConnectionError("down"))
        )
        assert await get_user_feed_prefs_revision(42) is None
        assert await bump_user_feed_prefs_revision(42) is None
