"""College basketball's authority slate includes games against non-Division I teams."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.models.models import Event, Sport, Team
from app.services import event_registry
from app.services.espn_api import ESPNAPIService
from app.tasks import prediction_market_matching as pmm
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
    espn = ESPNAPIService()
    college = Sport(key="basketball_ncaab", name="College Basketball")
    catch_all = Sport(key="basketball_other", name="Other Basketball")
    session.add_all([college, catch_all])
    session.flush()
    session.add_all(
        Team(name=name, espn_id=espn_id, sport_id=college.id)
        for name, espn_id in (
            ("Dayton Flyers", "1001-home"),
            ("Loyola Maryland Greyhounds", "1001-away"),
            ("Gonzaga Bulldogs", "1002-home"),
            ("San Francisco Dons", "1003-home"),
            ("Tarleton State Texans", "1004-home"),
            ("Radford Highlanders", "1005-home"),
        )
    )
    _shadow(session, catch_all, home="VU of Lynchburg Dragons", away="Radford Highlanders")
    session.commit()

    def espn_game(key, home_name, away_name, *, status="pre", time_valid=True, away_mascot=None):
        status_name = "STATUS_SCHEDULED" if status == "pre" else "STATUS_FINAL"
        event = espn._parse_event(
            {
                "id": key,
                "date": PUCK_DROP.isoformat(),
                "status": {"type": {"name": status_name, "state": status}},
                "competitions": [
                    {
                        "timeValid": time_valid,
                        "competitors": [
                            {
                                "homeAway": side,
                                "team": {
                                    "id": f"{key}-{side}",
                                    "displayName": name,
                                    "name": mascot,
                                    "location": name.rsplit(" ", 1)[0] if mascot and name.endswith(f" {mascot}") else name,
                                },
                            }
                            for side, name, mascot in (
                                ("home", home_name, None),
                                ("away", away_name, away_mascot),
                            )
                        ],
                    }
                ],
            }
        )
        assert event is not None
        return event

    board = [
        espn_game("1001", "Dayton Flyers", "Loyola Maryland Greyhounds"),
        espn_game("1002", "Gonzaga Bulldogs", "Eastern Oregon Mountaineers"),
        espn_game("1003", "San Francisco Dons", "UNLV Rebels", status="post"),
        espn_game("1004", "Tarleton State Texans", "Randall Saints", time_valid=False),
        espn_game("1005", "Radford Highlanders", "Virginia Lynchburg Dragons", away_mascot="Dragons"),
        espn_game("1006", "Team Without an Anchor", "Another Unregistered Team"),
    ]
    write_fixture = AsyncMock(return_value=(SimpleNamespace(id=1), True))
    monkeypatch.setattr(event_registry, "find_or_create_event", write_fixture)

    stats = {}
    await sync_scheduled_events(_AsyncShim(session), "basketball_ncaab", board, stats)

    identities = [call.args[1] for call in write_fixture.await_args_list]
    assert [(i.claim.source_id, i.home_team_name, i.away_team_name) for i in identities] == [
        ("1002", "Gonzaga Bulldogs", "Eastern Oregon Mountaineers"),
    ]
    assert all(i.claim.source == "espn" and i.claim.schedule_derived for i in identities)
    assert all(i.sport_key == "basketball_ncaab" for i in identities)
    assert stats["espn_events_created"] == 1


@pytest.mark.asyncio
async def test_pregame_slate_does_not_hold_two_different_games_sharing_mascots(monkeypatch):
    session, _, _ = _new_rail()
    espn = ESPNAPIService()
    college = Sport(key="basketball_ncaab", name="College Basketball")
    catch_all = Sport(key="basketball_other", name="Other Basketball")
    session.add_all([college, catch_all])
    session.flush()
    session.add(Team(name="Eastgate Wildcats", espn_id="2001-home", sport_id=college.id))
    _shadow(session, catch_all, home="Westgate Wildcats", away="Northside Owls")
    session.commit()

    board = [
        espn._parse_event(
            {
                "id": "2001",
                "date": PUCK_DROP.isoformat(),
                "status": {"type": {"name": "STATUS_SCHEDULED", "state": "pre"}},
                "competitions": [
                    {
                        "timeValid": True,
                        "competitors": [
                            {
                                "homeAway": "home",
                                "team": {
                                    "id": "2001-home",
                                    "displayName": "Eastgate Wildcats",
                                    "name": "Wildcats",
                                    "location": "Eastgate",
                                },
                            },
                            {
                                "homeAway": "away",
                                "team": {
                                    "id": "2001-away",
                                    "displayName": "Southside Owls",
                                    "name": "Owls",
                                    "location": "Southside",
                                },
                            },
                        ],
                    }
                ],
            }
        )
    ]
    write_fixture = AsyncMock(return_value=(SimpleNamespace(id=1), True))
    monkeypatch.setattr(event_registry, "find_or_create_event", write_fixture)

    stats = {}
    await sync_scheduled_events(_AsyncShim(session), "basketball_ncaab", board, stats)

    identities = [call.args[1] for call in write_fixture.await_args_list]
    assert [(i.claim.source_id, i.home_team_name, i.away_team_name) for i in identities] == [
        ("2001", "Eastgate Wildcats", "Southside Owls"),
    ]
    assert stats.get("college_fixture_held", 0) == 0
    assert stats["espn_events_created"] == 1


async def _league_a_new_market_row_gets(monkeypatch, name, *, slug=None):
    """The league the create flow files ``name`` under, or None when it makes no row."""
    session, _, _ = _new_rail()
    session.add(Sport(key="basketball_other", name="Other Basketball"))
    for key in ("basketball_ncaab", "basketball_wncaab"):
        league = Sport(key=key, name=key)
        session.add(league)
        session.flush()
        session.add_all(
            Team(name=school, sport_id=league.id)
            for school in (
                "Georgetown Hoyas",
                "UMass Lowell River Hawks",
                "Miami Hurricanes",
                "UL Monroe Warhawks",
                "Lamar Cardinals",
            )
        )
    session.commit()
    made = AsyncMock(return_value=(SimpleNamespace(id=1), True))
    monkeypatch.setattr(event_registry, "find_or_create_event", made)
    monkeypatch.setattr(pmm, "_polymarket_container_sibling_event_id", AsyncMock(return_value=None))
    monkeypatch.setattr(pmm, "_polymarket_group_sibling_event_id", AsyncMock(return_value=None))
    monkeypatch.setattr(pmm, "leagues_by_side_for_matchup", AsyncMock(return_value=[set(), set()]))
    market = SimpleNamespace(
        name=name,
        source="polymarket",
        external_id="0x14046",
        llm_sport_category="basketball",
        commence_time=NOW + timedelta(days=1),
        market_metadata={POLYMARKET_EVENT_SLUG_KEY: slug} if slug else {},
        event_id=None,
    )
    home, away = name.split(" vs. ")
    await _create_event_from_prediction_market(
        _AsyncShim(session), MatchupInfo(home, away, home, "bare_matchup"), market, NOW
    )
    return made.await_args.args[1].sport_key if made.await_args else None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name, league",
    [
        # Two men's schools, one in the venue's own spelling: no Other Basketball row.
        ("Massachusetts-Lowell River Hawks vs. Georgetown Hoyas", None),
        ("Lamar vs. Louisiana-Monroe", None),
        # The women's league is not on the schedule feed end to end, so it gets the row.
        ("Georgetown Hoyas (W) vs. Massachusetts-Lowell River Hawks (W)", "basketball_wncaab"),
        # One known school, a school that only looks like one, no school at all.
        ("Georgetown Hoyas vs. Ecclesia Royals", "basketball_other"),
        ("Miami (OH) RedHawks vs. Georgetown Hoyas", "basketball_other"),
        ("Sweden vs. France", "basketball_other"),
    ],
)
async def test_a_new_market_row_names_the_college_league(monkeypatch, name, league):
    assert await _league_a_new_market_row_gets(monkeypatch, name) == league
