"""#13142 — a college game listed by full names and again by school names is one card.

The women's college basketball list, read Dec 23 2026: 16 finished games were on it
twice at the same minute with the same final score. The sportsbook feed's row prints
the nicknames, ESPN's row prints the schools, and each carries its own feed's id.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils.event_twin_fold import college_school_key, fold_twin_events

START = datetime(2020, 12, 22, 18, 0, tzinfo=timezone.utc)
WOMEN, MEN = "basketball_wncaab", "basketball_ncaab"
SPORT_IDS = {WOMEN: 1, MEN: 2, "basketball_other": 3, "baseball_ncaa": 4}


def _row(
    event_id,
    matchup,
    *,
    sport=WOMEN,
    start=START,
    status="completed",
    score=(59, 69),
    **ids
):
    away, home = matchup.split(" @ ")
    return SimpleNamespace(
        id=event_id,
        sport_id=SPORT_IDS[sport],
        sport=SimpleNamespace(key=sport),
        away_team_name=away,
        home_team_name=home,
        commence_time=start,
        commence_time_source=None,
        status=status,
        home_score=score[0] if score else None,
        away_score=score[1] if score else None,
        espn_id=ids.get("espn_id"),
        external_id=ids.get("external_id"),
        statpal_fixture_id=None,
        opening_home_probability=None,
        opening_away_probability=None,
        win_probability_sources=ids.get("sources") or {},
    )


def _served(*rows):
    return [event.id for event in fold_twin_events(rows).events]


def _sportsbook(matchup, **kw):
    return _row(1, matchup, external_id="book-1", sources={"stat_model": 0.1}, **kw)


def _espn(matchup, **kw):
    return _row(2, matchup, espn_id="401", sources={"espn": 0.001}, **kw)


ONE_GAME = [
    (
        "Eastern Illinois Panthers @ Northwestern Wildcats",
        "Eastern Illinois @ Northwestern",
    ),
    (
        "Bowling Green Falcons @ Fort Wayne Mastodons",
        "Bowling Green @ Purdue Fort Wayne",
    ),
    ("Austin Peay Governors @ Missouri St Bears", "Austin Peay @ Missouri St."),
    ("Hawai'i Rainbow Warriors @ Fresno St Bulldogs", "Hawai'i @ Fresno St."),
    ("Coppin St Eagles @ Dayton Flyers", "Coppin St. @ Dayton"),
    ("North Texas Mean Green @ N Colorado Bears", "North Texas @ Northern Colorado"),
    ("Texas A&M-CC Islanders @ Pacific Tigers", "Texas A&M-Corpus Christi @ Pacific"),
    ("Merrimack College Warriors @ Bryant Bulldogs", "Merrimack @ Bryant"),
    ("Queens (NC) Royals @ Dayton Flyers", "Queens University @ Dayton"),
    (
        "Louisiana Ragin' Cajuns @ Morehead St Eagles",
        "Louisiana-Lafayette @ Morehead State",
    ),
    (
        "Boston Univ. Terriers @ Massachusetts-Lowell River Hawks",
        "Boston University @ UMass Lowell",
    ),
    ("Miami Hurricanes @ Dayton Flyers", "Miami (FL) @ Dayton"),
]


@pytest.mark.parametrize("league", [WOMEN, MEN])
@pytest.mark.parametrize("full, schools", ONE_GAME)
def test_one_game_is_one_card(full, schools, league):
    book, espn = _sportsbook(full, sport=league), _espn(schools, sport=league)
    result = fold_twin_events([book, espn])
    # ESPN's id stays, as everywhere in this fold; the other row's numbers come along.
    assert [event.id for event in result.events] == [2]
    assert result.survivor_of == {1: 2}
    assert set(result.merged_sources[2]) == {"espn", "stat_model"}
    assert _served(espn, book) == [2]


def test_one_game_three_times():
    """A prediction market row, a sportsbook row and ESPN's row for one game."""
    market = _row(
        3,
        "Queens (NC) Royals @ North Carolina Central Eagles",
        status="suspended",
        score=None,
        sources={"polymarket": 0.0005},
    )
    book = _sportsbook("Queens University Royals @ North Carolina Central Eagles")
    espn = _espn("Queens University @ North Carolina Central")
    result = fold_twin_events([market, espn, book])
    assert [event.id for event in result.events] == [2]
    assert set(result.merged_sources[2]) == {"espn", "stat_model", "polymarket"}


#: Same league, same minute, and two games: the schools only look alike.
TWO_GAMES = [
    ("Miami Hurricanes @ Dayton Flyers", "Miami (OH) @ Dayton"),
    ("Miami (OH) RedHawks @ Dayton Flyers", "Miami (FL) @ Dayton"),
    ("Miami (OH) RedHawks @ Dayton Flyers", "Miami @ Dayton"),
    ("Indiana Hoosiers @ Dayton Flyers", "Southern Indiana @ Dayton"),
    ("Dayton Flyers @ North Carolina Tar Heels", "Dayton @ North Carolina Central"),
    ("North Carolina A&T Aggies @ Dayton Flyers", "North Carolina @ Dayton"),
    ("South Dakota Coyotes @ Kentucky Wildcats", "South Dakota St. @ Kentucky"),
    ("Kentucky Wildcats @ Dayton Flyers", "Eastern Kentucky @ Dayton"),
    ("Texas A&M Aggies @ Pacific Tigers", "Texas A&M-Corpus Christi @ Pacific"),
    ("Northwestern St Demons @ Dayton Flyers", "Northwestern @ Dayton"),
    ("Pennsylvania Quakers @ Dayton Flyers", "Penn St. @ Dayton"),
    ("Lafayette Leopards @ Morehead St Eagles", "Louisiana-Lafayette @ Morehead State"),
    ("Georgia Bulldogs @ Florida Gators", "West Georgia @ North Florida"),
    ("Dayton Flyers @ Northwestern Wildcats", "Northwestern @ Dayton"),
]


@pytest.mark.parametrize("league", [WOMEN, MEN])
@pytest.mark.parametrize("full, schools", TWO_GAMES)
def test_schools_that_only_look_alike_stay_two_cards(full, schools, league):
    rows = _sportsbook(full, sport=league, score=None), _espn(
        schools, sport=league, score=None
    )
    assert _served(*rows) == [1, 2]


FULL, SCHOOLS = ONE_GAME[0]


@pytest.mark.parametrize(
    "book, espn",
    [
        ({}, {"score": (59, 70)}),
        ({"start": START + timedelta(minutes=1)}, {}),
        ({"sport": MEN}, {}),
        ({"status": "voided"}, {}),
    ],
    ids=["two final scores", "another minute", "another league", "a retired row"],
)
def test_two_facts_that_disagree_keep_two_cards(book, espn):
    assert _served(_sportsbook(FULL, **book), _espn(SCHOOLS, **espn)) == [1, 2]


def test_a_row_with_schools_only_cannot_choose_between_two_teams_of_one_school():
    """In the men's league a women's nickname is another team (`Cowgirls`)."""
    men = _sportsbook("Wichita St Shockers @ Oklahoma St Cowboys", sport=MEN)
    women = _row(5, "Wichita St Shockers @ Oklahoma State Cowgirls", sport=MEN)
    espn = _espn("Wichita State @ Oklahoma State", sport=MEN)
    assert sorted(_served(men, women)) == [1, 5]
    assert sorted(_served(men, women, espn)) == [1, 2, 5]
    assert _served(men, espn) == [2]


def test_two_espn_ids_are_two_games():
    first, second = _espn(SCHOOLS), _row(5, FULL, espn_id="402")
    assert _served(first, second) == [2, 5]


def test_while_the_game_runs_espns_score_is_the_one_shown():
    book = _sportsbook(FULL, status="live", score=(42, 46))
    espn = _espn(SCHOOLS, status="live", score=(49, 52))
    assert _served(book, espn) == [2]


def test_two_running_scores_with_no_espn_row_stay_two_cards():
    book = _sportsbook(FULL, status="live", score=(42, 46))
    market = _row(4, SCHOOLS, status="live", score=(49, 52))
    assert _served(book, market) == [1, 4]


def test_the_final_beats_a_row_left_running():
    book = _sportsbook(FULL, status="completed", score=(59, 69))
    espn = _espn(SCHOOLS, status="live", score=(57, 69))
    assert _served(book, espn) == [1]


def test_a_nickname_no_list_knows_is_never_cut():
    assert college_school_key("Northfield Otters") == "northfieldotters"
    assert college_school_key("Kentucky Wildcats") == college_school_key("Kentucky")
