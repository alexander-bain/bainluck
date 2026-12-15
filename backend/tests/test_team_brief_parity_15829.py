"""Guard tests for #15829 item 3: team brief carries feed-equivalent card fields."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.routes.events import _dedupe_team_name_lookup, _format_event, _format_team_data
from app.routes.teams import _format_event_brief
from app.utils.hero_probability import resolve_hero
from app.utils.settled_hero import apply_settled_current_odds
from app.utils.unified_game_read import UnifiedGameRead


@pytest.mark.parametrize("game_state", ["scheduled", "live", "finished"])
def test_team_brief_matches_feed_event_fields_15829(game_state: str) -> None:
    """Brief and feed event built from the same made-up game agree on card fields."""
    sport = SimpleNamespace(key="basketball_nba", name="NBA")
    home_team = SimpleNamespace(
        id=10,
        name="Harbor Owls",
        slug="harbor-owls",
        sport_id=1,
        sport=sport,
        alternate_names=[],
        league_level=None,
        gender=None,
        espn_id="101",
        updated_at=None,
        primary_color="#007A33",
        secondary_color="#BA9653",
        logo_url_small="https://example.com/owls-sm.png",
        logo_url_large="https://example.com/owls-lg.png",
        current_record="18-5",
        abbreviation="HOW",
        standings_data=None,
    )
    away_team = SimpleNamespace(
        id=20,
        name="Riverton Hawks",
        slug="riverton-hawks",
        sport_id=1,
        sport=sport,
        alternate_names=[],
        league_level=None,
        gender=None,
        espn_id="202",
        updated_at=None,
        primary_color="#E03A3E",
        secondary_color="#C1D32F",
        logo_url_small="https://example.com/hawks-sm.png",
        logo_url_large="https://example.com/hawks-lg.png",
        current_record="12-11",
        abbreviation="RHK",
        standings_data=None,
    )

    now = datetime.now(timezone.utc)
    if game_state == "scheduled":
        commence_time = now + timedelta(hours=4)
        completed_at = None
        status = "scheduled"
        home_score, away_score = None, None
        period, game_clock = None, None
    elif game_state == "live":
        commence_time = now - timedelta(hours=1)
        completed_at = None
        status = "in_progress"
        home_score, away_score = 84, 79
        period, game_clock = "3", "4:18"
    else:
        commence_time = now - timedelta(hours=5)
        completed_at = now - timedelta(hours=2)
        status = "completed"
        home_score, away_score = 112, 101
        period, game_clock = "4", "0:00"

    event = SimpleNamespace(
        id=55501,
        external_id="ext-55501",
        sport=sport,
        home_team=home_team,
        away_team=away_team,
        home_team_id=10,
        away_team_id=20,
        home_team_name="Harbor Owls",
        away_team_name="Riverton Hawks",
        home_score=home_score,
        away_score=away_score,
        status=status,
        commence_time=commence_time,
        completed_at=completed_at,
        espn_id="401700001",
        period=period,
        game_clock=game_clock,
        broadcast_info="ESPN",
        espn_win_prob_home=0.64,
        win_probability_sources={"espn": {"value": 0.64}, "betting": {"value": 0.61}},
        opening_home_probability=0.58,
        opening_away_probability=0.42,
        event_tags=None,
        box_score_data=None,
        llm_gender=None,
        llm_level=None,
        llm_league=None,
        llm_importance=None,
        llm_summary=None,
        llm_title=None,
        llm_category=None,
        home_win_probability=0.62,
        away_win_probability=0.38,
        draw_win_probability=None,
        excitement_index=None,
        gei_score=None,
        home_lineup=None,
        away_lineup=None,
        lineups_fetched_at=None,
        kalshi_ticker=None,
        polymarket_slug=None,
        polymarket_volume=None,
        kalshi_volume=None,
        is_archived=False,
        sport_id=1,
        odds_snapshots=[],
    )
    odds_data = {
        "bookmaker": "consensus",
        "home_spread": -4.5,
        "over_under": 221.5,
        "projected_home_score": 113.0,
        "projected_away_score": 108.5,
    }
    unified_read = UnifiedGameRead(
        event=event,
        odds_data=odds_data,
        blend_view=event,
        folded_sources=event.win_probability_sources,
        folded_opening=(0.58, 0.42),
        bookmaker_count=1,
    )

    brief = _format_event_brief(
        event,
        home_team,
        unified_read=unified_read,
        teams_by_id={10: home_team, 20: away_team},
    )
    team_lookup = _dedupe_team_name_lookup([home_team, away_team])
    feed_event = _format_event(
        event,
        team_lookup=team_lookup,
    )
    feed_odds = dict(odds_data)
    if game_state == "finished":
        feed_odds = apply_settled_current_odds(
            feed_odds,
            resolve_hero(event),
            sport_key="basketball_nba",
            include_rendered=True,
        )
    feed_event["current_odds"] = feed_odds

    assert brief["current_odds"] == feed_event["current_odds"]
    assert brief["espn"] == feed_event["espn"]
    assert brief["home_team_data"] == _format_team_data(home_team)
    assert brief["away_team_data"] == _format_team_data(away_team)
    assert brief["home_team_data"]["team_id"] == 10
    assert brief["away_team_data"]["team_id"] == 20
