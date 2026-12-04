"""#14605 — Open sports futures in football & basketball carry their league where established."""

from __future__ import annotations

from types import SimpleNamespace

from app.utils.futures_league_key import (
    resolve_futures_league_sport_key,
    resolved_futures_sport_key,
)


def _fake_market(
    *,
    name: str,
    sport_key: str | None = None,
    source: str = "polymarket",
    external_id: str = "pm-1",
    market_metadata: dict | None = None,
    llm_league: str | None = None,
    llm_sport_category: str | None = None,
):
    sport_rel = SimpleNamespace(key=sport_key, name=sport_key) if sport_key else None
    return SimpleNamespace(
        id=1,
        name=name,
        sport=sport_rel,
        source=source,
        external_id=external_id,
        market_metadata=market_metadata,
        llm_league=llm_league,
        llm_sport_category=llm_sport_category,
    )


class TestFuturesLeagueKeyResolution:
    def test_existing_sport_key_is_preserved(self):
        m = _fake_market(
            name="2026-27 NFL Super Bowl Winner",
            sport_key="americanfootball_nfl",
            llm_sport_category="football",
        )
        assert resolved_futures_sport_key(m) == "americanfootball_nfl"

    def test_explicit_nba_and_nfl_titles_resolve_league(self):
        nba_cup = _fake_market(
            name="NBA: Team to reach 2026 NBA Cup Championship Game",
            llm_sport_category="basketball",
        )
        assert resolved_futures_sport_key(nba_cup) == "basketball_nba"

        sb_ad = _fake_market(
            name="Will SpaceX run an Ad during Super Bowl LXI?",
            llm_sport_category="football",
        )
        assert resolved_futures_sport_key(sb_ad) == "americanfootball_nfl"

        nfl_mvp = _fake_market(
            name="NFL MVP 2026 Winner",
            llm_sport_category="football",
        )
        assert resolved_futures_sport_key(nfl_mvp) == "americanfootball_nfl"

    def test_college_and_womens_markets_resolve_to_their_own_keys(self):
        assert (
            resolve_futures_league_sport_key(
                source="kalshi",
                external_id="KXMARMAD-27",
                llm_sport_category="basketball",
                name="2027 Tournament Winner",
            )
            == "basketball_ncaab"
        )
        assert (
            resolve_futures_league_sport_key(
                source="kalshi",
                external_id="KXWMARMAD-27",
                llm_sport_category="basketball",
                name="2027 Women's Tournament Winner",
            )
            == "basketball_wncaab"
        )
        assert (
            resolve_futures_league_sport_key(
                llm_sport_category="basketball",
                name="NCAA Women's Basketball National Champion 2027",
            )
            == "basketball_wncaab"
        )
        assert (
            resolve_futures_league_sport_key(
                llm_sport_category="basketball",
                name="College Basketball (W): Undefeated Regular Season",
            )
            == "basketball_wncaab"
        )
        assert (
            resolve_futures_league_sport_key(
                llm_sport_category="basketball",
                name="Women's 2027 College Basketball Champion",
            )
            == "basketball_wncaab"
        )
        assert (
            resolve_futures_league_sport_key(
                llm_sport_category="football",
                name="NCAA Football: 2027 National Champion",
            )
            == "americanfootball_ncaaf"
        )
        assert (
            resolve_futures_league_sport_key(
                llm_sport_category="basketball",
                name="WNBA Championship 2027",
            )
            == "basketball_wnba"
        )
        assert (
            resolve_futures_league_sport_key(
                llm_sport_category="football",
                name="College Football Playoff National Champion 2027",
            )
            == "americanfootball_ncaaf"
        )
        assert (
            resolve_futures_league_sport_key(
                llm_sport_category="football",
                name="2026 Heisman Trophy Winner",
            )
            == "americanfootball_ncaaf"
        )

    def test_ambiguous_titles_naming_both_leagues_return_none(self):
        assert (
            resolve_futures_league_sport_key(
                llm_sport_category="basketball",
                llm_league="NBA",
                name="NBA or College Basketball ratings higher in March?",
            )
            is None
        )
        assert (
            resolve_futures_league_sport_key(
                llm_sport_category="basketball",
                name="Will NBA Finals viewership beat NCAA tournament final?",
            )
            is None
        )
        assert (
            resolve_futures_league_sport_key(
                llm_sport_category="football",
                llm_league="NFL",
                name="NFL vs College Football overtime rule comparison",
            )
            is None
        )

    def test_team_nickname_only_or_generic_title_returns_none(self):
        # Never guess a league from team nicknames alone
        assert (
            resolve_futures_league_sport_key(
                llm_sport_category="basketball",
                name="Will the Lakers win the championship this season?",
            )
            is None
        )
        assert (
            resolve_futures_league_sport_key(
                llm_sport_category="football",
                name="Will an undefeated team win the title?",
            )
            is None
        )

    def test_stored_llm_league_and_polymarket_slug_establish_league_when_clean(self):
        assert (
            resolve_futures_league_sport_key(
                source="polymarket",
                market_metadata={"polymarket_event_slug": "nba-rookie-of-the-year-2027"},
                llm_sport_category="basketball",
                name="Rookie of the Year 2027",
            )
            == "basketball_nba"
        )
        assert (
            resolve_futures_league_sport_key(
                llm_league="NCAAF",
                llm_sport_category="football",
                name="2026 Coach of the Year",
            )
            == "americanfootball_ncaaf"
        )
        # Mismatched category prevents a cross-sport false positive
        assert (
            resolve_futures_league_sport_key(
                llm_sport_category="golf",
                name="Will a pro play before Super Bowl weekend?",
            )
            is None
        )

    def test_live_discover_slate_football_and_basketball_futures_all_get_leagues(self):
        live_slate = [
            _fake_market(
                name="2026-27 NFL Super Bowl Winner",
                sport_key="americanfootball_nfl",
                llm_sport_category="football",
            ),
            _fake_market(
                name="Will SpaceX run an Ad during Super Bowl LXI?",
                llm_sport_category="football",
            ),
            _fake_market(
                name="NBA: Team to reach 2026 NBA Cup Championship Game",
                llm_sport_category="basketball",
            ),
        ]
        assert [resolved_futures_sport_key(m) for m in live_slate] == [
            "americanfootball_nfl",
            "americanfootball_nfl",
            "basketball_nba",
        ]

    async def test_my_teams_only_keeps_followed_womens_college_basketball_market(self):
        from datetime import datetime, timezone
        from unittest.mock import AsyncMock, patch

        from app.routes.feed import _score_futures
        from app.utils.personalization import PersonalizationContext
        from tests.test_feed_score_futures_resilience import _Market, _Outcome, _mock_db

        m = _Market(9914605)
        m.name = "NCAA Women's Basketball National Champion 2027"
        m.category = "championship"
        m.llm_sport_category = "basketball"
        m.sport = None
        m.sport_id = None
        o1 = _Outcome(99146051, "UConn Huskies", 0.35, change=0.05, opening=0.30)
        o1.team_id = 777
        o2 = _Outcome(99146052, "South Carolina Gamecocks", 0.30, change=-0.02, opening=0.32)
        o2.team_id = 778
        m.outcomes = [o1, o2]

        with (
            patch(
                "app.routes.feed._external_curator_recall_market_ids",
                new=AsyncMock(return_value=[]),
            ),
            patch(
                "app.tasks.redis_state.get_async_redis_client",
                side_effect=Exception("no redis in test"),
            ),
        ):
            items = await _score_futures(
                _mock_db([m]),
                datetime.now(timezone.utc),
                None,
                PersonalizationContext(team_relations={777: {"follow"}}),
                my_teams_only=True,
            )

        assert len(items) == 1
        assert items[0]["data"]["id"] == 9914605
        assert items[0]["data"]["sport"] == "basketball_wncaab"
