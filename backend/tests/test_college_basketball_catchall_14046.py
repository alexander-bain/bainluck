"""College basketball's authority slate includes games against non-Division I teams."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.models.models import Event, Sport, Team
from app.services import event_registry
from app.tasks.prediction_market_matching import (
    _create_event_from_prediction_market,
)
from app.utils.espn_helpers import sync_scheduled_events
from app.utils.prediction_market_matching import MatchupInfo
from app.utils.venue_competition import POLYMARKET_EVENT_SLUG_KEY
from tests.test_nhl_reversed_shadow_shows_once_7904 import (
    NOW,
    PUCK_DROP,
    _AsyncShim,
    _market,
    _new_rail,
    _run_phase15,
    _shadow,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("home_name", "away_name", "away_in_division", "has_anchor", "minutes", "expected_link"),
    [
        ("Dayton Flyers", "Loyola Maryland Greyhounds", True, True, 0, True),
        ("Gonzaga Bulldogs", "Eastern Oregon Mountaineers", False, True, 0, True),
        ("Gonzaga Bulldogs", "Eastern Oregon Mountaineers", False, False, 0, False),
        ("Gonzaga Bulldogs", "Eastern Oregon Mountaineers", False, True, 16, False),
    ],
    ids=["two-division-i-teams", "outside-division-i", "unanchored", "different-start"],
)
async def test_venue_market_requires_an_anchored_college_fixture(
    home_name, away_name, away_in_division, has_anchor, minutes, expected_link
):
    session, _, _ = _new_rail()
    college = Sport(key="basketball_ncaab", name="College Basketball")
    other = Sport(key="basketball_other", name="Other Basketball")
    session.add_all([college, other])
    session.flush()

    home = Team(name=home_name, sport_id=college.id)
    session.add(home)
    if away_in_division:
        session.add(Team(name=away_name, sport_id=college.id))
    session.flush()

    real = Event(
        sport_id=college.id,
        espn_id="401929187" if has_anchor else None,
        home_team_id=home.id,
        home_team_name=home_name,
        away_team_name=away_name,
        commence_time=PUCK_DROP + timedelta(minutes=minutes),
        commence_time_source="espn",
        status="scheduled",
    )
    session.add(real)
    shadow = _shadow(session, other, home=away_name, away=home_name)
    market = _market(session, shadow, name=f"{away_name} vs. {home_name}")
    market.llm_sport_category = "basketball"
    market.market_metadata = {
        **market.market_metadata,
        POLYMARKET_EVENT_SLUG_KEY: "cbb-away-home-2026-10-08",
    }
    session.commit()

    await _run_phase15(session)

    session.refresh(market)
    session.refresh(real)
    expected = real if expected_link else shadow
    assert (market.event_id, market.sport_id) == (expected.id, expected.sport_id)
    assert (real.home_team_id, real.home_team_name) == (home.id, home_name)
    assert real.away_team_name == away_name


@pytest.mark.asyncio
async def test_college_slug_does_not_create_a_catchall_event():
    slug = "-".join(("cbb", "eou", "gonz", "2026-10-08"))
    market = SimpleNamespace(
        name="Eastern Oregon Mountaineers vs. Gonzaga Bulldogs",
        source="polymarket",
        external_id="1414445",
        llm_sport_category="basketball",
        market_metadata={
            POLYMARKET_EVENT_SLUG_KEY: slug,
        },
    )
    matchup = MatchupInfo(
        "Eastern Oregon Mountaineers", "Gonzaga Bulldogs", "Eastern Oregon Mountaineers",
        "bare_matchup",
    )
    assert await _create_event_from_prediction_market(None, matchup, market, NOW) is None


@pytest.mark.asyncio
async def test_pregame_slate_supplies_college_fixtures_with_authoritative_starts(monkeypatch):
    session, _, _ = _new_rail()

    def espn_game(key, home_name, away_name, *, status="pre", time_valid=True):
        return SimpleNamespace(
            espn_id=key, date=PUCK_DROP, status=status, time_valid=time_valid,
            home_team=SimpleNamespace(display_name=home_name),
            away_team=SimpleNamespace(display_name=away_name),
            home_win_probability=None,
        )

    board = [
        espn_game("1001", "Dayton Flyers", "Loyola Maryland Greyhounds"),
        espn_game("1002", "Gonzaga Bulldogs", "Eastern Oregon Mountaineers"),
        espn_game("1003", "San Francisco Dons", "UNLV Rebels", status="post"),
        espn_game("1004", "Tarleton State Texans", "Randall Saints", time_valid=False),
    ]
    write_fixture = AsyncMock(return_value=(SimpleNamespace(id=1), True))
    monkeypatch.setattr(event_registry, "find_or_create_event", write_fixture)

    stats = {}
    await sync_scheduled_events(_AsyncShim(session), "basketball_ncaab", board, stats)

    identities = [call.args[1] for call in write_fixture.await_args_list]
    assert [(i.claim.source_id, i.home_team_name, i.away_team_name) for i in identities] == [
        ("1001", "Dayton Flyers", "Loyola Maryland Greyhounds"),
        ("1002", "Gonzaga Bulldogs", "Eastern Oregon Mountaineers"),
    ]
    assert all(i.claim.source == "espn" and i.claim.schedule_derived for i in identities)
    assert all(i.sport_key == "basketball_ncaab" for i in identities)
    assert stats["espn_events_created"] == 2
