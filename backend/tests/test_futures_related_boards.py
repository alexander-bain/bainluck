"""The boards a futures page links as related: the ones about the same contenders.

A title page had no link to its own conference titles, and an award page had none
to the other awards its favorites are in. The list is ranked by how much of this
board's top six each other board shares, then by how big that board is, how many
venues list it, and whether the same contenders moved the same way today.

The first half asks the ranking itself. The second half runs the real route over a
real (in-memory) database, because most ways to get this wrong are in which boards
and numbers the queries hand over. Every name and price is made up.
"""

import ast
import asyncio
import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from itertools import groupby
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy import event as sa_event
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.models import (
    Base,
    Event,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    Sport,
    Team,
)
from app.routes import futures as route


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


# ── The ranking ───────────────────────────────────────────────────────────────

#: Six clubs hold most of the title board. Odd ones play in the East.
TITLE = {
    "Harbor City Gulls": 0.30,
    "Mill Valley Foxes": 0.20,
    "Port Arlen Herons": 0.12,
    "Stonebridge Rams": 0.08,
    "Easton Larks": 0.06,
    "Westfield Otters": 0.05,
}
EAST = {"Harbor City Gulls": 0.52, "Port Arlen Herons": 0.22, "Easton Larks": 0.12}
WEST = {"Mill Valley Foxes": 0.44, "Stonebridge Rams": 0.20, "Westfield Otters": 0.11}


def _board(board_id, title, numbers, **extra):
    """A board as the ranking reads it. A number may carry a club id and today's move."""
    rows = []
    for place, (name, value) in enumerate(numbers.items(), start=1):
        probability, team_id, moved = (
            (value + (None, None))[:3] if isinstance(value, tuple) else (value, None, None)
        )
        rows.append(route._Contender(board_id * 100 + place, name, team_id, probability, moved))
    fields = {
        "category": "basketball",
        "source": "kalshi",
        "tier": 4,
        "volume": 0,
        "one_winner": True,
    }
    return route._RelatedBoard(id=board_id, title=title, rows=rows, **{**fields, **extra})


TITLE_BOARD = _board(1, "Harbor League: 2020 Champion", TITLE, tier=1)


def _ranked(*others, board=TITLE_BOARD):
    return [found.id for found, _shared in route._rank_related_boards(board, list(others))]


def test_the_board_that_holds_more_of_the_top_contenders_comes_first():
    east = _board(2, "Harbor League: 2020 East Champion", EAST, tier=2)
    west = _board(3, "Harbor League: 2020 West Champion", WEST, tier=2)
    assert _ranked(west, east) == [2, 3]


def test_it_names_the_shared_contenders_from_this_board_most_likely_first():
    west = _board(3, "Harbor League: 2020 West Champion", dict(reversed(WEST.items())), tier=2)
    [(_found, shared)] = route._rank_related_boards(TITLE_BOARD, [west])
    assert [(row.outcome_id, row.name) for row in shared] == [
        (102, "Mill Valley Foxes"),
        (104, "Stonebridge Rams"),
        (106, "Westfield Otters"),
    ]


def test_of_two_boards_that_share_as_much_the_bigger_one_comes_first():
    low = _board(2, "Harbor League Best Record", TITLE, tier=5)
    high = _board(3, "Harbor League Cup", TITLE, tier=2)
    assert _ranked(low, high) == [3, 2]


def test_a_conference_title_comes_before_a_minor_board_with_a_few_more_of_the_same_clubs():
    minor = _board(
        2,
        "Harbor League Highest Scoring Team",
        {"Harbor City Gulls": 0.4, "Mill Valley Foxes": 0.3},
        tier=5,
    )
    east = _board(3, "Harbor League: 2020 East Champion", EAST, tier=2)
    assert _ranked(minor, east) == [3, 2]


def test_a_minor_board_with_all_of_them_comes_before_a_big_one_with_a_third():
    minor = _board(2, "Harbor League Best Record", TITLE, tier=5)
    big = _board(
        3,
        "Harbor League Cup",
        {"Mill Valley Foxes": 0.5, "Stonebridge Rams": 0.2, "Nobody United": 0.2},
        tier=2,
    )
    assert _ranked(big, minor) == [2, 3]


def test_a_board_two_venues_list_is_one_entry_and_counts_for_more():
    alone_numbers = {"Harbor City Gulls": 0.40, "Port Arlen Herons": 0.30, "Easton Larks": 0.20}
    alone = _board(2, "Harbor League: 2020 East Cup", alone_numbers, tier=2, volume=900)
    here = _board(3, "Harbor League: 2020 East Champion", EAST, tier=2, volume=50)
    there = _board(4, "East Championship Winner", EAST, tier=2, volume=10, source="polymarket")
    assert _ranked(alone, here, there) == [3, 2]


def test_contenders_that_moved_the_same_way_today_lift_a_board():
    title = _board(
        1,
        "Harbor League: 2020 Champion",
        {name: (p, None, 6.0 if name == "Harbor City Gulls" else 0.0) for name, p in TITLE.items()},
    )
    still = _board(2, "Harbor League Cup", TITLE, volume=900)
    along = _board(3, "Harbor League Best Record", {**TITLE, "Harbor City Gulls": (0.3, None, 4.0)})
    assert _ranked(still, along, board=title) == [3, 2]


@pytest.mark.parametrize(
    "there", [-4.0, 0.5, None], ids=["the other way", "under a point", "not known"]
)
def test_a_move_that_did_not_come_together_lifts_nothing(there):
    title = _board(
        1,
        "Harbor League: 2020 Champion",
        {name: (p, None, 6.0 if name == "Harbor City Gulls" else 0.0) for name, p in TITLE.items()},
    )
    still = _board(2, "Harbor League Cup", TITLE, volume=900)
    other = _board(
        3, "Harbor League Best Record", {**TITLE, "Harbor City Gulls": (0.3, None, there)}
    )
    assert _ranked(still, other, board=title) == [2, 3]


def test_moving_together_does_not_outweigh_a_bigger_board():
    moved = {name: (p, None, 6.0) for name, p in TITLE.items()}
    title = _board(1, "Harbor League: 2020 Champion", moved)
    still = _board(2, "Harbor League Cup", TITLE, tier=2)
    along = _board(3, "Harbor League Best Record", moved, tier=4)
    assert _ranked(along, still, board=title) == [2, 3]


def test_boards_that_tie_go_by_volume_and_then_by_age():
    boards = [
        _board(4, "Harbor League Cup", TITLE, volume=10),
        _board(3, "Harbor League Best Record", TITLE, volume=10),
        _board(2, "Harbor League Longest Streak", TITLE, volume=500),
    ]
    assert _ranked(*boards) == [2, 3, 4]


# ── Which four are listed ─────────────────────────────────────────────────────


def _listed_ids(*others, board=TITLE_BOARD):
    ranked = route._rank_related_boards(board, list(others))
    return [found.id for found, _shared in route._boards_to_list(board, ranked)]


def _west_boards(*whats):
    return [
        _board(10 + n, f"Harbor League West {what}", WEST, tier=1) for n, what in enumerate(whats)
    ]


def test_one_conference_does_not_take_every_place():
    """Half of a title board's favorites can play in the conference with four boards."""
    west = _west_boards("Champion", "Top Seed", "Finalists", "Semifinalists")
    east = _board(20, "Harbor League: 2020 East Champion", EAST, tier=5)
    assert _ranked(*west, east) == [10, 11, 12, 13, 20]
    assert _listed_ids(*west, east) == [10, 11, 12, 20]


@pytest.mark.parametrize(
    "newcomer, listed",
    [("Harbor City Gulls", [10, 11, 12, 20]), ("Port Arlen Herons", [10, 11, 12, 13])],
    ids=["holds 37% of this board", "holds 15%"],
)
def test_a_place_is_given_up_only_for_contenders_who_hold_a_quarter_of_this_board(newcomer, listed):
    west = _west_boards("Champion", "Top Seed", "Finalists", "Semifinalists")
    minor = _board(
        20, "Harbor League Fewest Goals", {newcomer: 0.6, "Westfield Otters": 0.3}, tier=5
    )
    assert _listed_ids(*west, minor) == listed


def test_the_closest_board_is_always_listed():
    """Even where others between them speak for all of this board and it does not."""
    gulls, foxes, herons, rams, larks, otters = TITLE
    numbers = {gulls: 0.2, foxes: 0.2, herons: 0.2, rams: 0.2, larks: 0.04, otters: 0.04}
    board = _board(1, "Harbor League: 2020 Champion", numbers)
    closest = _board(10, "Harbor League Cup", {larks: 0.5, otters: 0.3}, tier=1)
    others = [
        _board(20 + n, f"Harbor League Prize {n}", {one: 0.5, two: 0.3}, tier=5)
        for n, (one, two) in enumerate(
            ((larks, gulls), (otters, foxes), (herons, rams), (gulls, foxes))
        )
    ]
    assert _ranked(closest, *others, board=board) == [10, 22, 23, 20, 21]
    assert 10 in _listed_ids(closest, *others, board=board)


# ── What counts as sharing ────────────────────────────────────────────────────


def test_one_long_shot_in_common_is_not_a_relation():
    other = _board(2, "Harbor League Fewest Goals", {"Easton Larks": 0.6, "Nobody United": 0.3})
    assert _ranked(other) == []


def test_two_contenders_in_common_are():
    other = _board(2, "Harbor League Fewest Goals", {"Easton Larks": 0.6, "Westfield Otters": 0.3})
    assert _ranked(other) == [2]


def test_so_is_one_that_holds_a_third_of_this_board():
    other = _board(2, "Harbor League Most Goals", {"Harbor City Gulls": 0.6, "Nobody United": 0.3})
    assert _ranked(other) == [2]


def test_only_the_top_six_of_either_board_count():
    """Every club is somewhere on a board of the whole league."""
    crowd = {f"Nobody {n}": 0.12 - n / 1000 for n in range(6)}
    other = _board(
        2,
        "Harbor League Most Draws",
        {**crowd, "Harbor City Gulls": 0.05, "Mill Valley Foxes": 0.04},
    )
    assert _ranked(other) == []


def test_of_two_contenders_level_at_sixth_the_older_row_is_in_the_top_six():
    board = _board(1, "Harbor League: 2020 Champion", {**TITLE, "Ninefield Crows": 0.05})
    other = _board(2, "Harbor League Fewest Goals", {"Westfield Otters": 0.6, "Easton Larks": 0.3})
    assert _ranked(other, board=board) == [2]


@pytest.mark.parametrize("foxes, larks, listed", [(0.02, 0.01, [2]), (0.009, 0.004, [])])
def test_a_contender_under_one_percent_is_not_one_of_the_boards_leaders(foxes, larks, listed):
    numbers = {"Harbor City Gulls": 0.6, "Mill Valley Foxes": foxes, "Easton Larks": larks}
    board = _board(1, "Harbor League: 2020 Champion", numbers)
    other = _board(2, "Harbor League Most Goals", {"Mill Valley Foxes": 0.5, "Easton Larks": 0.3})
    assert _ranked(other, board=board) == listed


@pytest.mark.parametrize(
    "here, there, shared",
    [
        (("Harbor City Gulls", 7), ("Harbor City", 7), True),
        (("Los Arcos R", 7), ("Los Arcos Rams", 7), True),
        (("Harbor City Gulls", 7), ("harbor city gulls", None), True),
        (("Renée Ostrander", None), ("Renee Ostrander", None), True),
        (("J.D. Ostrander", None), ("JD Ostrander", None), True),
        (("Inland St.", None), ("Inland State", None), True),
        (("Harbor City", 7), ("Harbor City", 8), False),
        (("Harbor City Gulls", 7), ("Harbor City", None), False),
        (("Harbor City Gulls", 7), ("Milo Tarrant", 7), False),
        (("Jalen Orrick", 7), ("Jaylin Orrick", 7), False),
    ],
)
def test_who_is_the_same_contender(here, there, shared):
    board = _board(1, "Harbor League: 2020 Champion", {here[0]: (0.6, here[1])})
    other = _board(2, "Harbor League Cup", {there[0]: (0.6, there[1]), "Nobody United": 0.2})
    assert _ranked(other, board=board) == ([2] if shared else [])


@pytest.mark.parametrize(
    "answer",
    [
        "Other",
        "Field",
        "Candidate B",
        "No",
        "Tie",
        "No Change",
        "Before 2021",
        "December 31, 2020",
        "Top 10",
        "20+",
        "$5,000",
        "Divisional Round",
        "Round of 16",
        "Regular Season",
        "Quarter-point increase",
        "Quarter-point cut",
        "Wins presidency",
        "1+ major championship wins",
    ],
)
def test_an_answer_that_says_what_happens_is_not_a_contender(answer):
    """Every club's own "how far do they get" board ends in the same few rounds."""
    board = _board(1, "How far do the Gulls get?", {answer: 0.6, "Harbor City Gulls": 0.2})
    other = _board(2, "How far do the Foxes get?", {answer: 0.6, "Nobody United": 0.2})
    assert _ranked(other, board=board) == []


def _modules_imported(path):
    """Every module a file imports, at its top or inside a function."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            source = f"app.{node.module}" if node.level else node.module
            found |= {source} | {f"{source}.{alias.name}" for alias in node.names}
    return found


def test_the_rules_for_such_answers_come_from_a_module_that_imports_none_of_ours():
    """The container builder reads them too, and it calls this page's route: a loop."""
    app = Path(route.__file__).resolve().parents[1]
    assert "app.utils.container_machinery" not in _modules_imported(app / "routes" / "futures.py")
    rules = _modules_imported(app / "utils" / "outcome_answer_shapes.py")
    assert [name for name in rules if name.startswith("app")] == []


def test_a_contender_who_has_settled_the_other_board_is_no_reason_to_visit_it():
    """Several clubs can win this one, and the favorite already has."""
    through = _board(
        2,
        "Harbor League Playoff Qualifiers",
        {"Harbor City Gulls": 0.99, "Mill Valley Foxes": 0.97, "Nobody United": 0.5},
        one_winner=False,
    )
    assert _ranked(through) == []


def test_a_board_several_clubs_can_win_goes_on_after_one_of_them_has():
    qualifiers = _board(
        2,
        "Harbor League Playoff Qualifiers",
        {"Harbor City Gulls": 0.99, "Mill Valley Foxes": 0.6, "Port Arlen Herons": 0.5},
        one_winner=False,
    )
    assert _ranked(qualifiers) == [2]


def test_a_one_winner_board_that_is_all_but_over_is_left_out():
    decided = _board(
        2,
        "Harbor League: 2020 East Champion",
        {"Harbor City Gulls": 0.96, "Port Arlen Herons": 0.02, "Easton Larks": 0.01},
    )
    assert _ranked(decided) == []


def test_a_favorite_at_98_on_this_board_still_leads_somewhere():
    numbers = {"Harbor City Gulls": 0.98, "Nobody United": 0.01}
    board = _board(1, "Harbor League: 2020 East Champion", numbers)
    assert _ranked(_board(2, "Harbor League: 2020 Champion", TITLE), board=board) == [2]


def test_a_board_with_no_numbers_relates_to_nothing():
    empty = _board(1, "Harbor League: 2020 Champion", {})
    assert _ranked(_board(2, "Harbor League Cup", TITLE), board=empty) == []
    assert _ranked(_board(2, "Harbor League Cup", {})) == []


# ── The same market again is not a related one ────────────────────────────────


@pytest.mark.parametrize(
    "title",
    [
        "Harbor League: 2020 Champion",
        "2020 Harbor League Championship Winner",
        "Harbor League Champion",
        "Harbor League: 2019-20 Champion",
    ],
)
def test_this_market_under_another_title_is_not_listed(title):
    different_numbers = {name: round(p / 2, 3) for name, p in TITLE.items()}
    assert _ranked(_board(2, title, different_numbers, source="polymarket")) == []


def test_next_seasons_board_is_a_different_market():
    assert _ranked(_board(2, "Harbor League: 2021 Champion", TITLE)) == [2]


def test_another_venues_copy_is_known_by_its_numbers_when_its_title_is_worded_differently():
    near = {name: p + 0.02 for name, p in TITLE.items()}
    assert _ranked(_board(2, "Who lifts the Harbor Trophy", near, source="polymarket")) == []


def test_the_same_numbers_on_one_venue_are_two_markets():
    assert _ranked(_board(2, "Who lifts the Harbor Trophy", TITLE)) == [2]


def test_numbers_that_differ_are_two_markets():
    apart = {**TITLE, "Mill Valley Foxes": 0.26}
    assert _ranked(_board(2, "Who lifts the Harbor Trophy", apart, source="polymarket")) == [2]


def test_the_same_numbers_on_other_clubs_are_two_markets():
    gulls, foxes, *_ = TITLE
    swapped = {**TITLE, gulls: TITLE[foxes], foxes: TITLE[gulls]}
    assert _ranked(_board(2, "Who lifts the Harbor Trophy", swapped, source="polymarket")) == [2]


@pytest.mark.parametrize("longer", ["this board", "the other"])
def test_a_favorite_that_only_one_of_them_has_makes_two_markets(longer):
    more = {**TITLE, "Ninefield Crows": 0.15}
    here, there = (more, TITLE) if longer == "this board" else (TITLE, more)
    board = _board(1, "Harbor League: 2020 Champion", here)
    other = _board(2, "Who lifts the Harbor Trophy", there, source="polymarket")
    assert _ranked(other, board=board) == [2]


def test_outside_team_leagues_two_tournaments_can_have_the_same_favorites():
    """Every tournament on a tour draws on one pool of players."""
    who = {"Milo Tarrant": 0.42, "Renée Ostrander": 0.21, "Jalen Orrick": 0.06}
    near = {name: p + 0.02 for name, p in who.items()}
    board = _board(1, "Harbor Open Winner", who, category="tennis")
    other = _board(2, "Inland Open Winner", near, category="tennis", source="polymarket")
    assert _ranked(other, board=board) == [2]


def test_two_numbers_that_agree_are_not_enough_to_call_it_one_market():
    two = {"Harbor City Gulls": 0.55, "Mill Valley Foxes": 0.40}
    board = _board(1, "Harbor League: 2020 Champion", two)
    assert _ranked(
        _board(2, "Who lifts the Harbor Trophy", two, source="polymarket"), board=board
    ) == [2]


def test_a_pair_reviewed_by_hand_is_one_market_whatever_it_is_called():
    from app.utils.registered_futures_pairs import PRESIDENTIAL_RACE_2028 as pair

    here, there = pair.canonical.market_id, pair.alias.market_id
    board = _board(here, "Who lifts the Harbor Trophy", TITLE, category="politics")
    other = _board(there, "Harbor Mayor", TITLE, category="politics")
    assert _ranked(other, board=board) == []
    assert _ranked(other._replace(id=2), board=board) == [2]


def test_a_count_in_the_title_keeps_two_boards_apart():
    board = _board(1, "Harbor League: 20+ Goals", TITLE, one_winner=False)
    assert _ranked(_board(2, "Harbor League: 30+ Goals", TITLE, one_winner=False), board=board) == [
        2
    ]


def test_two_boards_with_nothing_left_of_their_titles_are_told_apart_where_no_league_names_them():
    """ "2020 Champion" says which market it is inside one league, and nothing outside."""
    for category, listed in (("basketball", []), ("politics", [2])):
        board = _board(1, "2020 Champion", TITLE, category=category)
        other = _board(2, "Championship Winner", TITLE, category=category)
        assert _ranked(other, board=board) == listed


@pytest.mark.parametrize(
    "category, title, other, same",
    [
        ("music", "Lantern Awards: Best Song", "Lantern Award: Best Song", True),
        ("music", "Lantern Awards: Best Song", "Lantern Awards: Best Record", False),
        (
            "politics",
            "Who will be the next Mayor of Harbor City?",
            "Harbor City Mayoral Election",
            True,
        ),
        ("basketball", "East Division Winner", "Pro Basketball: East Champion", True),
        ("basketball", "Pro Basketball Division Winner", "Pro Basketball Champion", False),
        ("basketball", "College Basketball Champion", "NCAA Basketball Champion", True),
        ("basketball", "College Basketball Champion", "Pro Basketball Champion", False),
        ("tennis", "Harbor Open Men's Doubles Winner", "Harbor Open Mixed Doubles Winner", False),
        ("tennis", "Harbor Open Men's Singles Winner", "2020 Harbor Open Winner", True),
        ("tennis", "Harbor Cup: Round of 32", "Harbor Cup: Round of 16", False),
        ("golf", "Harbor Cup: Top 10", "Harbor Cup: Top 20", False),
        ("basketball", "Rebounds Per Game (RPG) Leader", "Rebounds Per Game Leader", True),
        ("basketball", "Harbor Cup (M) Winner", "Harbor Cup (W) Winner", False),
        ("soccer", "EPL: 2020 Champion", "English Premier League Champion", True),
        ("soccer", "Harbor Premier League Winner", "English Premier League Champion", False),
        ("soccer", "LALIGA: 2020 Champion", "La Liga Champion", True),
        ("soccer", "UEFA Champions League: 2020 Champion", "Champions League Winner", True),
        ("soccer", "UEFA Champions League: League Phase Winner", "Champions League Winner", False),
        ("football", "NFL: 2020 Champion", "Pro Football Champion", True),
        ("basketball", "NBA: 2020 Champion", "Pro Basketball Champion", True),
        ("baseball", "MLB: 2020 Champion", "Pro Baseball Champion", True),
        ("hockey", "NHL: 2020 Champion", "Pro Hockey Champion", True),
        ("basketball", "WNBA: 2020 Champion", "Women's Pro Basketball Champion", True),
        ("basketball", "WNBA: 2020 Champion", "NBA: 2020 Champion", False),
        ("football", "2019-20 AP Coach of the Year Winner", "Coach of the Year Winner?", True),
        ("football", "College Football National Championship", "NCAAF Championship Winner", True),
        ("hockey", "Players to Record 80+ Points", "Teams to Record 80+ Points", False),
        ("hockey", "Which teams will make the NHL Playoffs?", "NHL Playoff Qualifiers", True),
        (
            "football",
            "Pro Football: teams to reach the postseason",
            "Pro Football Playoff Qualifiers",
            True,
        ),
        (
            "football",
            "Teams to reach the College Football Playoff",
            "College Football Playoff Semifinals Qualifiers",
            False,
        ),
    ],
)
def test_which_titles_name_one_market(category, title, other, same):
    who = {"Milo Tarrant": 0.5, "Renée Ostrander": 0.3}
    board = _board(1, title, who, category=category)
    assert _ranked(_board(2, other, who, category=category), board=board) == ([] if same else [2])


# ── The route, over real rows ─────────────────────────────────────────────────

LEAGUE = "basketball_harbor"
CLUBS = {name: place for place, name in enumerate(TITLE, start=1)}


def _ago(hours: float) -> datetime:
    return datetime.now(UTC) - timedelta(hours=hours)


def _market(market_id, name, **extra):
    fields = {
        "source": "kalshi",
        "external_id": f"harbor-{market_id}",
        "category": "championship",
        "market_type": "field",
        "market_tier": 2,
        "llm_sport_category": "basketball",
        "sport_id": 1,
        "status": "open",
        "mutually_exclusive": True,
        "volume": 1000,
        "created_at": _ago(24 * 60),
    }
    return FuturesMarket(id=market_id, name=name, **{**fields, **extra})


def _rows(market_id, numbers, **extra):
    fields = {"last_updated": _ago(0.1)}
    return [
        FuturesOutcome(
            id=market_id * 100 + place,
            market_id=market_id,
            external_id=f"harbor-{market_id}-{place}",
            name=name,
            team_id=CLUBS.get(name),
            current_probability=probability,
            rank=place,
            **{**fields, **extra},
        )
        for place, (name, probability) in enumerate(numbers.items(), start=1)
    ]


def _database(*rows):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Sport(id=1, key=LEAGUE, name="Harbor League"))
        s.add(Sport(id=2, key="basketball_inland", name="Inland League"))
        for name, place in CLUBS.items():
            s.add(Team(id=place, sport_id=1, name=name, slug=f"club-{place}"))
        for row in rows:
            s.add_all(row if isinstance(row, list) else [row])
        s.commit()
    return engine


#: Times on these models come back from SQLite without a zone. PostgreSQL gives one.
_TIMES = {
    Event: ("commence_time",),
    FuturesMarket: ("created_at", "updated_at", "resolution_date"),
    FuturesOutcome: ("last_updated",),
}


@contextmanager
def _session(engine, *, before=None):
    """The made-up database as the route reads it. ``before`` is told each statement."""

    def _with_zone(target, _context):
        for name in _TIMES[type(target)]:
            value = getattr(target, name)
            if value is not None and value.tzinfo is None:
                target.__dict__[name] = value.replace(tzinfo=UTC)

    for model in _TIMES:
        sa_event.listen(model, "load", _with_zone)
    try:
        with Session(engine) as s:

            class _Savepoint:
                def __init__(self):
                    self.held = s.begin_nested()

                async def rollback(self):
                    self.held.rollback()

            class _Shim:
                async def execute(self, statement, *args, **kwargs):
                    if before is not None:
                        before(statement)
                    return s.execute(statement, *args, **kwargs)

                async def begin_nested(self):
                    return _Savepoint()

            yield _Shim()
    finally:
        for model in _TIMES:
            sa_event.remove(model, "load", _with_zone)


def _serve(engine, market_id=1, *, before=None):
    """What the page is sent, through the cached route, with nothing kept from before."""
    with _session(engine, before=before) as db:
        response = asyncio.run(
            route.get_related_events_cached(market_id=market_id, db=db, fresh=True)
        )
    return json.loads(response.body)


def _listed(engine, **kwargs):
    return [board["id"] for board in _serve(engine, **kwargs)["related_boards"]]


TITLE_ROWS = (_market(1, "Harbor League: 2020 Champion", market_tier=1), TITLE)
EAST_ROWS = (_market(2, "Harbor League: 2020 East Champion"), EAST)


def _pair(market, numbers, **extra):
    """A fresh copy of a board and its rows: a row object belongs to one session."""
    fields = {c.name: getattr(market, c.name) for c in FuturesMarket.__table__.columns}
    return [
        FuturesMarket(**{k: v for k, v in fields.items() if v is not None}),
        *_rows(market.id, numbers, **extra),
    ]


def test_the_page_is_sent_the_boards_that_share_its_contenders():
    engine = _database(
        _pair(*TITLE_ROWS),
        _pair(*EAST_ROWS),
        _pair(_market(3, "Harbor League: 2020 West Champion"), WEST),
        _pair(_market(4, "Harbor League Fewest Goals"), {"Nobody United": 0.5, "No Hopers": 0.4}),
    )
    assert _serve(engine)["related_boards"] == [
        {
            "id": 2,
            "name": "Harbor League: 2020 East Champion",
            "shared": [
                {"outcome_id": 101, "name": "Harbor City Gulls"},
                {"outcome_id": 103, "name": "Port Arlen Herons"},
                {"outcome_id": 105, "name": "Easton Larks"},
            ],
        },
        {
            "id": 3,
            "name": "Harbor League: 2020 West Champion",
            "shared": [
                {"outcome_id": 102, "name": "Mill Valley Foxes"},
                {"outcome_id": 104, "name": "Stonebridge Rams"},
                {"outcome_id": 106, "name": "Westfield Otters"},
            ],
        },
    ]


def test_the_week_of_games_is_served_as_before_beside_them():
    engine = _database(
        _pair(*TITLE_ROWS),
        _pair(*EAST_ROWS),
        Event(
            id=9,
            sport_id=1,
            external_id="provider:9",
            status="scheduled",
            home_team_id=1,
            away_team_id=2,
            home_team_name="Harbor City Gulls",
            away_team_name="Mill Valley Foxes",
            commence_time=_ago(-30),
        ),
    )
    payload = _serve(engine)
    assert [game["event_id"] for game in payload["events"]] == [9]
    assert [board["id"] for board in payload["related_boards"]] == [2]


def test_four_boards_at_most():
    others = [
        _pair(_market(n, f"Harbor League {word} Cup", volume=1000 - n), TITLE)
        for n, word in enumerate(("Spring", "Summer", "Autumn", "Winter", "Leap"), start=2)
    ]
    assert _listed(_database(_pair(*TITLE_ROWS), *others)) == [2, 3, 4, 5]


@pytest.mark.parametrize(
    "change",
    [
        {"status": "closed"},
        {"status": "resolved"},
        {"event_id": 77},
        {"resolution_date": _ago(5)},
        {"market_type": "duel"},
        {"market_type": None},
        {"llm_sport_category": "football"},
        {"sport_id": 2},
        {"sport_id": None},
        {"name": "Women's Harbor League: 2020 East Champion"},
        {"name": "Harbor League (W): 2020 East Champion"},
        {"name": "Harbor City Gulls vs Port Arlen Herons: series winner"},
    ],
    ids=lambda change: "-".join(f"{k}={str(v)[:12]}" for k, v in change.items()),
)
def test_a_board_that_is_not_open_or_not_of_this_league_is_not_listed(change):
    market = _market(2, **{"name": "Harbor League: 2020 East Champion", **change})
    assert _listed(_database(_pair(*TITLE_ROWS), _pair(market, EAST))) == []


@pytest.mark.parametrize(
    "change",
    [
        {"status": "closed"},
        {"status": "resolved"},
        {"event_id": 77},
        {"market_type": "duel"},
        {"llm_sport_category": None},
        {"sport_id": None},
    ],
    ids=lambda change: "-".join(f"{k}={str(v)[:12]}" for k, v in change.items()),
)
def test_a_page_that_is_not_an_open_field_of_a_known_league_lists_none(change):
    market = _market(1, "Harbor League: 2020 Champion", **change)
    assert _listed(_database(_pair(market, TITLE), _pair(*EAST_ROWS))) == []


@pytest.mark.parametrize(
    "category, here, there",
    [
        (
            "baseball",
            ("kalshi", "KXMLB-20", "2020 Champion"),
            ("polymarket", "1001", "MLB: 2020 East Cup"),
        ),
        (
            "hockey",
            ("kalshi", "KXNHL-20", "2020 Champion"),
            ("odds_api", "icehockey_nhl_championship_winner", "East Cup"),
        ),
        (
            "football",
            ("polymarket", "1002", "NFL: 2020 Champion"),
            ("kalshi", "KXNFLMVP-20", "2020 Best Player"),
        ),
    ],
    ids=lambda value: value if isinstance(value, str) else value[0],
)
def test_a_league_is_known_from_the_venues_own_id_or_from_the_title(category, here, there):
    """Most boards have no sport stored beside them."""

    def board(market_id, source, external_id, name):
        return _market(
            market_id,
            name,
            source=source,
            external_id=external_id,
            sport_id=None,
            llm_sport_category=category,
        )

    engine = _database(_pair(board(1, *here), TITLE), _pair(board(2, *there), EAST))
    assert _listed(engine) == [2]
    assert _listed(engine, market_id=2) == [1]


def test_two_boards_whose_league_nobody_can_read_are_not_put_together():
    """ "Washington" plays in two football leagues, so the clubs' names do not settle it."""
    engine = _database(
        _pair(_market(1, "Harbor League: 2020 Champion", sport_id=None), TITLE),
        _pair(_market(2, "Harbor League: 2020 East Champion", sport_id=None), EAST),
    )
    assert _listed(engine) == []


@pytest.mark.parametrize("one_winner, listed", [(True, []), (False, [2])])
def test_a_favorite_at_96_ends_a_board_only_where_the_venue_says_one_can_win(one_winner, listed):
    nearly = {"Harbor City Gulls": 0.96, "Port Arlen Herons": 0.02, "Easton Larks": 0.01}
    board = _market(2, "Harbor League: 2020 East Champion", mutually_exclusive=one_winner)
    assert _listed(_database(_pair(*TITLE_ROWS), _pair(board, nearly))) == listed


def test_a_dozen_settled_answers_do_not_hide_the_ones_still_in_doubt():
    through = {f"Nobody {n}": 0.99 for n in range(12)}
    board = _market(2, "Harbor League Playoff Qualifiers", mutually_exclusive=False)
    numbers = {**through, "Harbor City Gulls": 0.6, "Mill Valley Foxes": 0.5}
    assert _listed(_database(_pair(*TITLE_ROWS), _pair(board, numbers))) == [2]


def test_outside_team_leagues_people_are_enough():
    """A song is one song on every awards board, and no league names the boards."""
    songs = {"Paper Lanterns": 0.5, "Slow River": 0.3, "Glass Orchard": 0.1}
    of = {"llm_sport_category": "entertainment", "sport_id": None}
    engine = _database(
        _pair(_market(1, "Lantern Awards: Song of the Year", **of), songs),
        _pair(
            _market(2, "Lantern Awards: Record of the Year", **of), {**songs, "Paper Lanterns": 0.4}
        ),
    )
    assert _listed(engine) == [2]


def test_a_contest_the_venue_put_in_no_sport_lists_none():
    of = {"llm_sport_category": "other", "sport_id": None}
    engine = _database(
        _pair(_market(1, "2020 Raft Building Champion", **of), TITLE),
        _pair(_market(2, "2020 Kite Flying Champion", **of), TITLE),
    )
    assert _listed(engine) == []


def test_a_players_next_team_is_not_a_related_board_in_either_direction():
    player = _market(2, "Milo Tarrant's next team?")
    engine = _database(_pair(*TITLE_ROWS), _pair(player, TITLE))
    assert _listed(engine) == []
    assert _listed(engine, market_id=2) == []


def _last_seasons(market_id, name, numbers, **extra):
    """A board still marked open that nobody has read for four months."""
    then = _ago(24 * 120)
    return _pair(_market(market_id, name, updated_at=then, **extra), numbers, last_updated=then)


def test_a_board_whose_own_page_shows_no_numbers_is_not_listed():
    engine = _database(
        _pair(*TITLE_ROWS),
        _last_seasons(2, "Harbor League: 2019 East Champion", EAST),
        _pair(_market(3, "Harbor League: 2020 West Champion"), WEST),
    )
    assert _listed(engine) == [3]


def test_boards_with_no_numbers_do_not_use_up_the_list():
    """Ten of last season's, all bigger than the one that is still being played."""
    gone = [_last_seasons(n, f"Harbor League Cup {n}", TITLE, volume=90_000) for n in range(10, 20)]
    assert _listed(_database(_pair(*TITLE_ROWS), *gone, _pair(*EAST_ROWS))) == [2]


def test_a_page_that_shows_no_numbers_itself_lists_none():
    gone = _last_seasons(1, "Harbor League: 2019 Champion", TITLE)
    assert _listed(_database(gone, _pair(*EAST_ROWS))) == []


def test_a_board_is_named_as_its_own_page_names_it():
    board = _market(2, "Harbor League Cup by ___ ?")
    [listed] = _serve(_database(_pair(*TITLE_ROWS), _pair(board, EAST)))["related_boards"]
    assert listed["name"] == "Harbor League Cup?"


def test_it_does_not_take_the_place_of_this_seasons_copy():
    engine = _database(
        _pair(*TITLE_ROWS),
        _last_seasons(2, "Harbor League East Champion", EAST, volume=90_000),
        _pair(_market(3, "Harbor League: 2020 East Champion"), EAST),
    )
    assert _listed(engine) == [3]


def _reading(outcome_id, hours, probability, *, until=None, venue="kalshi"):
    """A number a venue's contender had from ``hours`` ago, until then or until later."""
    return FuturesOddsSnapshot(
        outcome_id=outcome_id,
        bookmaker=venue,
        probability=probability,
        captured_at=_ago(hours),
        valid_until=_ago(hours if until is None else until),
    )


def _two_even_boards(*readings, **second):
    """The Autumn Cup (3) is the smaller of two boards that share just as much.

    The favorite is row 101 on this board and row 301 on that one, at 30% on both.
    """
    return _database(
        _pair(*TITLE_ROWS),
        _pair(_market(2, "Harbor League Spring Cup", volume=5000), TITLE),
        _pair(_market(3, "Harbor League Autumn Cup", volume=10, **second), TITLE),
        list(readings),
    )


def test_a_board_that_moved_with_this_one_since_yesterday_goes_ahead_of_its_equal():
    assert _listed(_two_even_boards()) == [2, 3]
    rose, rose_too = _reading(101, 25, 0.22), _reading(301, 25, 0.24)
    assert _listed(_two_even_boards(rose, rose_too)) == [3, 2]
    rose, fell = _reading(101, 25, 0.22), _reading(301, 25, 0.36)
    assert _listed(_two_even_boards(rose, fell)) == [2, 3]


def test_a_reading_from_too_long_ago_is_not_yesterdays():
    rose, long_ago = _reading(101, 25, 0.22), _reading(301, 80, 0.24)
    assert _listed(_two_even_boards(rose, long_ago)) == [2, 3]


def test_a_reading_that_held_until_yesterday_is_yesterdays():
    rose, held = _reading(101, 25, 0.22), _reading(301, 200, 0.24, until=20)
    assert _listed(_two_even_boards(rose, held)) == [3, 2]


def test_a_boards_first_numbers_are_not_a_move():
    rose, first = _reading(101, 25, 0.22), _reading(301, 25, 0.24)
    assert _listed(_two_even_boards(rose, first, created_at=_ago(30))) == [2, 3]


@pytest.mark.parametrize(
    "beside_it",
    [{"hours": 40}, {"hours": 1}, {"hours": 24.5, "venue": "polymarket"}],
    ids=["an older one", "one from today", "another venue's"],
)
def test_yesterdays_number_is_the_last_one_this_venue_gave_a_day_ago(beside_it):
    """Each of the others says the favorite stood at 30% then, and has not moved."""
    readings = [
        _reading(row, **{"probability": 0.30, **each})
        for row in (101, 301)
        for each in ({"hours": 25, "probability": 0.22}, beside_it)
    ]
    assert _listed(_two_even_boards(*readings)) == [3, 2]


def test_a_read_that_fails_costs_the_list_and_not_the_games(caplog):
    engine = _database(
        _pair(*TITLE_ROWS),
        _pair(*EAST_ROWS),
        Event(
            id=9,
            sport_id=1,
            external_id="provider:9",
            status="scheduled",
            home_team_id=1,
            away_team_id=2,
            home_team_name="Harbor City Gulls",
            away_team_name="Mill Valley Foxes",
            commence_time=_ago(-30),
        ),
    )

    def _break_the_pool(statement):
        if "market_tier" in str(statement) and "LIMIT" in str(statement):
            raise RuntimeError("the database went away")

    payload = _serve(engine, before=_break_the_pool)
    assert [game["event_id"] for game in payload["events"]] == [9]
    assert payload["related_boards"] == []
    assert "related boards" in caplog.text


class _Slow:
    """A PostgreSQL session that writes down what it is asked, and finds nothing."""

    def __init__(self):
        self.said = []

    async def begin_nested(self):
        self.said.append("savepoint")

        async def rollback():
            self.said.append("rollback")

        return SimpleNamespace(rollback=rollback)

    async def execute(self, statement, *args, **kwargs):
        self.said.append(str(statement))
        return SimpleNamespace(first=lambda: None, all=list)


def test_the_reads_share_one_budget_and_the_connection_keeps_its_own_limit(monkeypatch):
    """Only a rollback gives a connection its own statement limit back."""
    from app.utils import futures_chart_budget

    monkeypatch.setattr(futures_chart_budget, "_session_is_postgres", lambda _db: True)
    db = _Slow()
    assert asyncio.run(route._related_boards(db, 1)) == []
    assert db.said[0] == "savepoint"
    limit = int(db.said[1].removeprefix("SET LOCAL statement_timeout = "))
    assert route.RELATED_BOARDS_BUDGET_MS / 2 < limit <= route.RELATED_BOARDS_BUDGET_MS
    assert db.said[-1] == "rollback"


def test_each_read_is_given_what_is_left_of_the_budget_just_before_it(monkeypatch):
    steps = []

    async def _limit(_db, _deadline):
        steps.append("limit")

    monkeypatch.setattr(route, "apply_chart_statement_timeout", _limit)
    engine = _two_even_boards(_reading(101, 25, 0.22))
    read = route._read_related_boards
    with _session(engine, before=lambda _statement: steps.append("read")) as db:
        assert [board["id"] for board in asyncio.run(read(db, 1, 0.0))] == [2, 3]
    assert [step for step, _ in groupby(steps)] == ["limit", "read"] * 5


def test_when_the_budget_is_spent_nothing_more_is_read(monkeypatch):
    monkeypatch.setattr(route, "RELATED_BOARDS_BUDGET_MS", 0)
    db = _Slow()
    assert asyncio.run(route._related_boards(db, 1)) == []
    assert db.said == ["savepoint", "rollback"]
