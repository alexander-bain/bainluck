"""The one order Search gives its market rows (#14073): each part of the score, and what never moves.

Every title, team and person here is made up or a league's public name. The ten searches at
the end are the table in the pull request: the order the words gave, and the row that leads now.
"""

from __future__ import annotations

import itertools
import random
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils import search_salience_rerank as salience
from app.utils.cu_entity_search import (
    OPTION_ENTITY_MATCH,
    OPTION_WORD_MATCH,
    TITLE_ENTITY_MATCH,
    TITLE_MATCH,
)
from app.utils.search_salience_rerank import Row, rerank, score

NOW = datetime(2021, 3, 1, 18, 0, tzinfo=timezone.utc)  # any fixed instant: every test hands it in


def parts(query, row):
    s = score(query, row, now=NOW)
    return s.entity, s.flagship, s.market, s.temporal


def order(query, rows, floor=0):
    return [row.title for row in rerank(query, rows, lambda row: row, now=NOW, floor=floor)]


# --- entity: does the title name what was typed, as whole words -----------------------------

@pytest.mark.parametrize("query, row, level", [
    ("lakers", Row("Will the Lakers make the playoffs?"), 1.0),
    ("Lakers", Row("LAKERS to make the playoffs?"), 1.0),
    ("who will win the lakers game", Row("Lakers vs Rovers winner"), 0.5),  # "win" and "game" are typed too
    ("lakers odds", Row("Will the Lakers make the playoffs?"), 1.0),  # "odds" is not a name
    ("yank", Row("New York Yankees to win the pennant"), 1.0),  # still typing: the start of a word
    ("yankee", Row("Yankees to win the pennant"), 1.0),
    ("nba", Row("WNBA Champion"), 0.0),  # only inside another word
    ("ford", Row("Will Dax Stafford start?"), 0.0),
    ("nba champion", Row("WNBA Champion"), 0.0),  # the cousin league, though "champion" is held
    ("nba champion", Row("Women's Pro Basketball Champion"), 0.0),
    ("nba champion", Row("Champion of the season", ticker="KXWNBA-S"), 0.0),
    ("wnba champion", Row("WNBA Champion"), 1.0),
    ("nba wnba", Row("WNBA Champion"), 0.5),
    ("tessa marlow", Row("WNBA Most Valuable Player"), 0.5),  # no league typed: not sunk for its league
    ("nfl champion", Row("Pro Football Champion"), 1.0),  # the venue's words for the league
    ("lakers playoffs", Row("Will the Lakers win 50 games?"), 0.5),
    ("lakers", Row("Pro Basketball Champion"), 0.5),  # found by an option
    ("super bowl", Row("Pro Football Champion", name_match=True), 1.0),  # the page says it is about it
    ("super bowl", Row("Pro Football Champion", name_match=False), 0.5),
    ("fda", Row("Food and Drug Administration decision", entity_match=TITLE_ENTITY_MATCH), 1.0),
    ("fda", Row("Will the FDA approve it?", entity_match=TITLE_MATCH), 1.0),
    ("fda approval vote", Row("Will the FDA approve it?", entity_match=TITLE_MATCH), 1.0),  # the tie answers for the name
    ("fda approval vote", Row("Will the FDA approve it?"), 0.5),
    ("dax marlow", Row("Spring Open Winner", entity_match=OPTION_ENTITY_MATCH, name_match=True), 0.5),  # a looser verdict does not lift it
    ("spring open", Row("Spring Open Winner", entity_match=OPTION_ENTITY_MATCH), 1.0),  # the title holds the words itself
    ("dax marlow spring", Row("Spring Open Winner", entity_match=OPTION_WORD_MATCH, name_match=True), 0.5),
    ("rovers vs harbor", Row("Harbor Rovers season wins"), 1.0),  # "vs" is not a name
    ("odds", Row("Odds of a shutdown this year?"), 1.0),  # only filler typed: then it is the search
    ("dax marlow", Row("Spring Open Winner", entity_match=OPTION_ENTITY_MATCH), 0.5),
    ("dax marlow spring open", Row("Spring Open Winner", entity_match=OPTION_WORD_MATCH), 0.5),
    ("nba mvp", Row("WNBA Most Valuable Player", entity_match=TITLE_ENTITY_MATCH), 0.0),  # a tie does not undo it
    ("", Row("Anything at all"), 0.5),
    # The Checker's case at c69a93fdc6: a registry name that is also the tail of a word in the title.
    ("ers", Row("Harbor Rovers to win the league?", entity_match=TITLE_ENTITY_MATCH), 1.0),
    ("ers", Row("Harbor Rovers to win the league?", entity_match=TITLE_MATCH), 1.0),
    ("ers", Row("Harbor Rovers to win the league?", entity_match=OPTION_ENTITY_MATCH), 0.5),
    ("ers", Row("Harbor Rovers to win the league?", entity_match=OPTION_WORD_MATCH), 0.5),
    ("ers", Row("Harbor Rovers to win the league?"), 0.0),  # no tie: the letters alone are a false friend
    ("ers", Row("Harbor Rovers to win the league?", name_match=True), 0.0),  # the page's substring verdict is no tie
    ("ers title", Row("Harbor Rovers title race", entity_match=TITLE_ENTITY_MATCH), 1.0),
    ("ers title", Row("Harbor Rovers title race"), 0.5),
    ("nba ers", Row("WNBA: Harbor Rovers to win the league?", entity_match=TITLE_ENTITY_MATCH), 0.0),  # the league veto stands
])
def test_entity_level(query, row, level):
    assert parts(query, row)[0] == level


# --- flagship: the main board, or a side market nobody asked for ----------------------------

SIDE_TITLES = [
    "Big Game halftime show: first song", "Will the anthem run over two minutes?", "Big Game coin toss",
    "Gatorade colour at the Big Game", "Big Game attendance over 70,000?", "Which brands air commercials?",
    "Most-liked ads of the night", "Broadcast ratings over 100 million viewers?", "Will the host kiss the trophy?",
    "What will the chair say at the hearing?", "Will the winner mention her coach?", "Acceptance speech over 90 seconds?",
    "Winning margin of the final", "Exact score of the final", "Total points in the final", "Top 10 finish at the Spring Open",
    "Will Dax Marlow make the cut?", "Rovers vs Harbor: over/under 44.5", "Rovers vs Harbor: spread", "Dax Marlow 25+ points",
    "Dax Marlow 2+ home runs", "Best Make Up & Hair", "What will Tarn Labs say during its earnings call?",
    "Tarn Labs earnings call: 'synergy'",
]


@pytest.mark.parametrize("title", SIDE_TITLES)
def test_a_side_market_nobody_asked_for_is_low_even_at_the_top_tier(title):
    assert parts("rovers", Row(title))[1] == 0.0
    assert parts("rovers", Row(title, market_tier=1))[1] == 0.0


@pytest.mark.parametrize("query, title", [
    ("big game halftime", "Big Game halftime show: first song"), ("big game ads", "Most-liked ads of the night"),
    ("anthem", "Will the anthem run over two minutes?"), ("coin toss", "Big Game coin toss"),
    ("dax marlow points", "Dax Marlow 25+ points"), ("marlow home runs", "Dax Marlow 2+ home runs"),
    ("rovers spread", "Rovers vs Harbor: spread"), ("spring open top 10", "Top 10 finish at the Spring Open"),
    ("what will the chair say", "What will the chair say at the hearing?"), ("attend", "Big Game attendance over 70,000?"),
])
def test_a_side_market_asked_for_by_name_is_not_sunk(query, title):
    assert parts(query, Row(title))[1] == 0.75


@pytest.mark.parametrize("row", [
    Row("Rovers season wins", market_tier=1), Row("Pro Football Champion"), Row("Spring Open Winner"),
    Row("Rovers to win the league?"), Row("Who will win the final?"), Row("Rovers vs Harbor winner"),
    Row("Album of the Year"), Row("Most Valuable Player"), Row("League MVP"), Row("Presidential election"),
    Row("Fed decision in March?"), Row("Eastern Conference Champion"), Row("League Finals winner"),
])
def test_the_main_board_is_high(row):
    assert parts("rovers", row)[1] == 1.0


@pytest.mark.parametrize("query, title, level", [
    ("rovers", "Will the Rovers make the playoffs?", 0.5),
    ("rovers", "Rovers to reach the conference finals?", 0.25),  # a slice nobody asked for: less, and not sunk
    ("rovers conference finals", "Rovers to reach the conference finals?", 0.5),
    ("rovers", "Rovers preseason record", 0.25),
    ("rovers", "Ranked teams on Jan 11", 0.0),  # one day's slice
    ("rovers", "Ranked teams on Sept 3", 0.0),
    ("rovers", "Ranked teams on Dec. 9", 0.0),
    ("rovers january", "Ranked teams on Jan 11", 0.5),
    ("rovers", "Rovers and Tarn Decker agree a 10 year deal", 0.5),
    ("rovers", "Will Dax Marlow 25 start for the Rovers?", 0.5),  # "Marlow 25" is a name and a shirt, not a day in March
    ("rovers jan", "Ranked teams on Jan 11", 0.5),  # the month was typed: a date asked for is no slice
    ("rovers", "Rovers above ___ wins", 0.0),  # a title with a blank in it
])
def test_a_plain_board_and_a_slice(query, title, level):
    assert parts(query, Row(title))[1] == level


@pytest.mark.parametrize("month", ["January", "March", "Sept", "September", "Dec"])
def test_a_whole_month_and_a_day_is_one_days_slice(month):
    assert parts("rovers", Row(f"Ranked teams on {month} 11"))[1] == 0.0
    assert parts(f"rovers {month}", Row(f"Ranked teams on {month} 11"))[1] == 0.5


# --- weight: a household name on a market people trade ------------------------------------

@pytest.mark.parametrize("row, level", [
    (Row("Harbor Rovers season wins"), 0.5),
    (Row("Harbor Rovers season wins", priced=False), 0.0),
    (Row("Will Netflix add a live tier?", priced=False, market_tier=1, volume=9e9, sources=3), 0.0),  # a tail, whatever else
    (Row("Will Netflix add a live tier?"), 0.75),
    (Row("Harbor Rovers season wins", market_tier=1), 0.75),
    (Row("Harbor Rovers season wins", sources=2), 0.75),
    (Row("Harbor Rovers season wins", volume=100_000.0), 0.75),
    (Row("Harbor Rovers season wins", volume=99_999.0), 0.5),
    (Row("Harbor Rovers season wins", volume=0.0), 0.5),  # no trade alone sinks nothing: a model's board has none
    (Row("Harbor Rovers season wins", volume=None, market_tier=5), 0.5),
    (Row("Will Netflix add a live tier?", volume=2e6, sources=2, market_tier=1), 1.0),
])
def test_market_level(row, level):
    assert parts("anything", row)[2] == level


# --- temporal: live, this week, this season, far off or over -------------------------------

@pytest.mark.parametrize("row, level", [
    (Row("a", live=True), 1.0),
    (Row("a", live=True, when=NOW - timedelta(days=3)), 1.0),
    (Row("a", when=NOW + timedelta(hours=1)), 0.75),
    (Row("a", when=NOW + timedelta(days=7)), 0.75),
    (Row("a", when=NOW + timedelta(days=7, seconds=1)), 0.5),
    (Row("a", when=NOW + timedelta(days=370)), 0.5),
    (Row("a"), 0.5),
    (Row("a", when=NOW + timedelta(days=371)), 0.25),
    (Row("a", when=NOW - timedelta(seconds=1)), 0.0),
    (Row("a", when=(NOW + timedelta(days=2)).replace(tzinfo=None)), 0.75),  # a time with no zone is UTC
    (Row("a", when=(NOW + timedelta(days=7, hours=-1)).replace(tzinfo=None)), 0.75),
    (Row("a", when=(NOW + timedelta(days=7, hours=1)).replace(tzinfo=None)), 0.5),
])
def test_temporal_level(row, level):
    assert parts("a", row)[3] == level


def test_the_levels_of_time_score_in_the_order_the_ruling_gives_and_only_over_sinks():
    rows = [Row("live", live=True), Row("week", when=NOW + timedelta(days=3)), Row("season", when=NOW + timedelta(days=90)),
            Row("far", when=NOW + timedelta(days=900)), Row("over", when=NOW - timedelta(days=1))]
    scores = [score("", row, now=NOW) for row in rows]
    assert [s.total for s in scores] == sorted({s.total for s in scores}, reverse=True)  # each lower than the last
    assert [s.sunk for s in scores] == [False, False, False, False, True]
    assert order("", [rows[4], rows[3], rows[0]]) == ["far", "live", "over"]


# --- the total ------------------------------------------------------------------------------

def test_the_total_is_the_four_parts_by_their_fixed_weights():
    assert (salience.WEIGHT_ENTITY, salience.WEIGHT_FLAGSHIP, salience.WEIGHT_MARKET, salience.WEIGHT_TEMPORAL) == (40, 30, 20, 10)
    for e, f, m, t in itertools.product((0.0, 0.5, 1.0), (0.0, 0.5, 0.75, 1.0), (0.0, 0.5, 0.75, 1.0), (0.0, 0.5, 0.75, 1.0)):
        assert salience.Salience(e, f, m, t).total == 40 * e + 30 * f + 20 * m + 10 * t
    assert salience.Salience(0, 0, 0, 0).total == 0 and salience.Salience(1, 1, 1, 1).total == 100
    assert score("rovers", Row("Will the Rovers make the playoffs?"), now=NOW).total == 70  # an ordinary title match


@pytest.mark.parametrize("parts_, sunk", [
    ((1, 1, 1, 1), False), ((0.5, 0.25, 0.5, 0.25), False), ((0, 1, 1, 1), True), ((1, 0, 1, 1), True),
    ((1, 1, 0, 1), True), ((1, 1, 1, 0), True), ((0, 0, 0, 0), True),
])
def test_a_row_is_sunk_when_any_one_part_is_at_zero(parts_, sunk):
    assert salience.Salience(*parts_).sunk is sunk


@pytest.mark.parametrize("query, row, why", [
    ("nba champion", Row("WNBA Champion"), "another league"),
    ("ford", Row("Will Dax Stafford start?"), "a word only inside another"),
    ("rovers", Row("Rovers vs Harbor: spread"), "a side market"),
    ("rovers", Row("Will the Rovers move?", priced=False), "no price to show"),
    ("rovers", Row("Will the Rovers move?", when=NOW - timedelta(days=2)), "over"),
])
def test_each_way_a_row_sinks(query, row, why):
    s = score(query, row, now=NOW)
    assert s.sunk and why in s.reasons
    assert order(query, [row, Row("Will the Rovers stay?")]) == ["Will the Rovers stay?", row.title]


@pytest.mark.parametrize("row", [
    Row("Rovers preseason record"), Row("Will the Rovers move?", when=NOW + timedelta(days=900)), Row("Harbor season wins"),
    Row("Rovers halftime show: first song"),  # asked for below
])
def test_what_is_less_and_still_not_sunk_keeps_its_place(row):
    query = "rovers halftime" if "halftime" in row.title else "rovers"
    assert not score(query, row, now=NOW).sunk
    assert order(query, [row, Row("Rovers to win the league?")]) == [row.title, "Rovers to win the league?"]


def test_the_score_says_why_and_is_the_same_every_time():
    row = Row("Rovers vs Harbor: Dax Marlow 25+ points", when=NOW + timedelta(days=2))
    first = score("rovers", row, now=NOW)
    assert first == score("rovers", row, now=NOW)
    assert first.reasons == ("the title holds every word", "a side market", "an ordinary market", "within a week")
    told = salience.explain("rovers", [row], now=NOW)[0]
    assert told["total"] == first.total == 40 + 0 + 10 + 7.5 and told["reasons"] == list(first.reasons)
    assert told["sunk"] is True and (told["entity"], told["flagship"], told["market"], told["temporal"]) == (1.0, 0.0, 0.5, 0.75)


# --- what the order never does -----------------------------------------------------------------

TITLES = [
    "Will the Rovers make the playoffs?", "Rovers vs Harbor: Dax Marlow 25+ points", "Pro Football Champion", "WNBA Champion",
    "Rovers to win the league?", "Big Game halftime show: first song", "Rovers preseason record", "Harbor season wins",
]


def some_rows(rng, count):
    return [
        Row(
            rng.choice(TITLES) + f" #{at}",
            entity_match=rng.choice([None, None, TITLE_MATCH, TITLE_ENTITY_MATCH, OPTION_ENTITY_MATCH, OPTION_WORD_MATCH]),
            name_match=rng.choice([None, True, False]), market_tier=rng.choice([None, 1, 2, 3, 5]),
            volume=rng.choice([None, 0.0, 5_000.0, 2e6]), sources=rng.choice([1, 2, 3]), priced=rng.random() > 0.2,
            live=rng.random() > 0.9, when=rng.choice([None, NOW + timedelta(days=rng.randint(-30, 800))]),
        )
        for at in range(count)
    ]


@pytest.mark.parametrize("seed", range(60))
def test_it_only_reorders_keeps_the_floor_and_moves_only_what_the_floors_allow(seed):
    rng = random.Random(seed)
    rows = some_rows(rng, rng.randint(0, salience.POOL))
    query = rng.choice(["rovers", "nba champion", "big game halftime", "harbor season", ""])
    floor = rng.randint(0, 4)
    out = rerank(query, rows, lambda row: row, now=NOW, floor=floor)
    assert sorted(map(id, out)) == sorted(map(id, rows))  # the same rows, each once
    assert out[:floor] == rows[:floor]  # the hoisted rows did not move
    assert out == rerank(query, rows, lambda row: row, now=NOW, floor=floor)  # the same every time
    assert rerank(query, out, lambda row: row, now=NOW, floor=floor) == out  # and nothing left to move
    read = {id(row): score(query, row, now=NOW) for row in rows}
    was = {id(row): at for at, row in enumerate(rows)}
    for kind in (True, False):  # two sunk rows never change places, nor do two that are not
        same = [was[id(row)] for row in out[floor:] if read[id(row)].sunk is kind]
        assert same == sorted(same)
    for at, upper in enumerate(out[floor:], start=floor):
        for lower in out[at + 1:]:
            if was[id(lower)] < was[id(upper)]:  # ``upper`` passed ``lower``
                assert read[id(lower)].sunk and not read[id(upper)].sunk
                assert read[id(upper)].entity >= read[id(lower)].entity  # never past a row that names it better
    for upper, lower in zip(out[floor:], out[floor + 1:]):
        if read[id(upper)].sunk and not read[id(lower)].sunk:
            assert read[id(lower)].entity < read[id(upper)].entity  # it stopped only where it had to


def test_rows_with_nothing_between_them_do_not_move():
    rows = [Row(f"Will the Rovers win game {n}?") for n in (3, 1, 2)]
    assert order("rovers", rows) == [row.title for row in rows]
    assert rerank("rovers", rows[:1], lambda row: row, now=NOW) == rows[:1]
    assert rerank("rovers", [], lambda row: row, now=NOW) == []


def test_a_floor_larger_than_the_page_moves_nothing_and_a_negative_one_is_none():
    rows = [Row("Rovers vs Harbor: Dax Marlow 25+ points"), Row("Rovers to win the league?")]
    assert order("rovers", rows, floor=9) == [row.title for row in rows]
    assert order("rovers", rows, floor=1) == [row.title for row in rows]
    assert order("rovers", rows, floor=-3) == [rows[1].title, rows[0].title]
    five = [*(Row(f"Rovers vs Harbor: Dax Marlow {n}+ points") for n in (10, 20, 30, 40)), Row("Rovers to win the league?")]
    assert order("rovers", five, floor=-3)[0] == "Rovers to win the league?"


def test_one_row_that_cannot_be_read_keeps_its_place_and_the_page_is_not_lost():
    rows = [Row("Rovers vs Harbor: Dax Marlow 25+ points"), Row("unreadable"), Row("Will the Rovers make the playoffs?"), Row("Rovers to win the league?")]

    def facts(row):
        if row.title == "unreadable":
            raise RuntimeError("a row that went away")
        return row

    # It is neither sunk nor passed over anything, and nothing passes it.
    assert rerank("rovers", rows, facts, now=NOW) == rows
    assert [row.title for row in rerank("rovers", [rows[1], rows[0], rows[3]], facts, now=NOW)] == [
        "unreadable", "Rovers to win the league?", "Rovers vs Harbor: Dax Marlow 25+ points",
    ]
    assert order("rovers", [rows[0], rows[2], rows[3]]) == [rows[2].title, rows[3].title, rows[0].title]


def test_wnba_is_never_nba_in_either_direction():
    rows = [Row("WNBA Champion", market_tier=1, volume=9e6, sources=3, live=True), Row("NBA Champion")]
    assert order("nba champion", rows) == ["NBA Champion", "WNBA Champion"]
    assert order("nba", rows) == ["NBA Champion", "WNBA Champion"]
    assert order("wnba champion", rows) == ["WNBA Champion", "NBA Champion"]
    assert order("wnba", rows) == ["WNBA Champion", "NBA Champion"]


def test_a_tied_title_rises_over_a_side_market_and_an_option_tie_does_not_pass_a_title():
    rows = [
        Row("Will the Fed chair say 'inflation' at the hearing?"),  # holds the word, and is a mention market
        Row("Federal Reserve rate after the March meeting", entity_match=TITLE_ENTITY_MATCH),
        Row("Economist of the Year", entity_match=OPTION_ENTITY_MATCH),
    ]
    assert order("fed", rows) == [rows[1].title, rows[0].title, rows[2].title]
    # With no title over it that names the search better, the option's board rises too.
    assert order("fed", [Row("Will the chair say 'inflation' at the hearing?"), rows[2]])[0] == rows[2].title


# The Checker's matrix at c69a93fdc6. Three kinds of thing, each with a three-letter registry
# name that is the tail of a longer word of its own name; a board tied in its title and a board
# tied only in its options; an empty page and a page of three rows.
THINGS = [
    ("a team", "ers", "Harbor Rovers season outlook", "rov", "rovers"),
    ("a person", "low", "Tessa Marlow: next film role", "mar", "marlow"),
    ("a company", "abs", "Tarn Labs quarterly revenue", "lab", "labs"),
]
OPTION_BOARD = "League award: who takes it?"


def _tied_page(held, title, title_tie, option_tie):
    page = [Row(f"Kestrel Valley board {n}", name_match=True) for n in range(held)]
    return page, [Row(title, entity_match=title_tie), Row(OPTION_BOARD, entity_match=option_tie)]


@pytest.mark.parametrize("held", [0, 3], ids=["an empty page", "three rows on the page"])
@pytest.mark.parametrize("title_tie", [TITLE_MATCH, TITLE_ENTITY_MATCH])
@pytest.mark.parametrize("option_tie", [OPTION_ENTITY_MATCH, OPTION_WORD_MATCH])
@pytest.mark.parametrize("kind, tail, title, prefix, literal", THINGS, ids=[thing[0] for thing in THINGS])
def test_a_tied_title_stays_over_a_board_that_only_lists_it(held, title_tie, option_tie, kind, tail, title, prefix, literal):
    page, tied = _tied_page(held, title, title_tie, option_tie)
    assert tail in title.lower() and tail not in salience.words(title)  # only the tail of a longer word
    for name in (tail, prefix, literal, "qzx"):  # the finding, and its prefix, literal and other-spelling controls
        out = order(name, [*page, *tied])
        assert out == [row.title for row in (*page, *tied)], (name, out)  # first on an empty page, fourth of five
        read = score(name, tied[0], now=NOW)
        assert read.entity == 1.0 and not read.sunk, name
        assert score(name, tied[1], now=NOW).entity == 0.5, name


@pytest.mark.parametrize("held", [0, 3])
@pytest.mark.parametrize("kind, tail, title, prefix, literal", THINGS, ids=[thing[0] for thing in THINGS])
def test_the_same_title_with_no_tie_is_still_a_false_friend_for_its_tail(held, kind, tail, title, prefix, literal):
    """An incidental run of letters inside a word, with nothing verified behind it, names nothing."""
    page = [Row(f"Kestrel Valley board {n}", name_match=True) for n in range(held)]
    untied, board = Row(title), Row(OPTION_BOARD, entity_match=OPTION_ENTITY_MATCH)
    assert score(tail, untied, now=NOW).entity == 0.0 and score(tail, untied, now=NOW).sunk
    assert score(tail, Row(title, name_match=True), now=NOW).entity == 0.0  # the page's substring verdict is no tie
    assert order(tail, [*page, untied, board]) == [*(row.title for row in page), OPTION_BOARD, title]
    for name in (prefix, literal):  # and its prefix and its own word are held as before
        assert score(name, untied, now=NOW).entity == 1.0
        assert order(name, [*page, untied, board]) == [*(row.title for row in page), title, OPTION_BOARD]


@pytest.mark.parametrize("held", [0, 3])
@pytest.mark.parametrize("title_tie", [TITLE_MATCH, TITLE_ENTITY_MATCH])
@pytest.mark.parametrize("option_tie", [OPTION_ENTITY_MATCH, OPTION_WORD_MATCH])
def test_a_tie_does_not_lift_the_wrong_league(held, title_tie, option_tie):
    """The veto comes before the tie: a WNBA board tied in its title is not the answer to "nba"."""
    page = [Row(f"Kestrel Valley board {n} for the nba", name_match=True) for n in range(held)]
    womens = Row("WNBA: Harbor Rovers season outlook", entity_match=title_tie)
    board = Row(OPTION_BOARD, entity_match=option_tie)
    for name in ("nba ers", "nba rovers", "nba"):
        read = score(name, womens, now=NOW)
        assert read.entity == 0.0 and read.sunk and "another league" in read.reasons
        assert order(name, [*page, womens, board]) == [*(row.title for row in page), OPTION_BOARD, womens.title]
    assert order("wnba ers", [*page, womens, board]) == [*(row.title for row in page), womens.title, OPTION_BOARD]


def test_the_route_keeps_a_tied_title_over_an_option_tie_when_the_name_is_inside_a_word():
    from app.routes import search

    page = [market(1, "Harbor Rovers season outlook"), market(2, "League award: who takes it?")]
    matched = {1: TITLE_ENTITY_MATCH, 2: OPTION_ENTITY_MATCH}
    assert [m.id for m in search._salience_order("ers", page, [("ers", None)], matched=matched)] == [1, 2]
    # Without the tie the letters are only a coincidence, and the row yields as any false friend does.
    assert [m.id for m in search._salience_order("ers", page, [("ers", None)], matched={2: OPTION_ENTITY_MATCH})] == [2, 1]


def test_a_board_that_only_lists_the_club_stays_under_the_clubs_own_game_lines():
    """#9587's control: a longshot's board is not hoisted over the props that name the club."""
    rows = [
        Row("Spread: Harbor Rovers (-1.5)"), Row("Harbor Rovers Team Total: O/U 3.5"), Row("Harbor Rovers: at least 4 runs"),
        Row("League Pennant Winner", name_match=False, market_tier=1, volume=9e6),
    ]
    assert order("rovers", rows) == [rows[2].title, rows[0].title, rows[1].title, rows[3].title]


def test_two_boards_the_page_put_in_order_stay_in_that_order():
    """The postseason round in progress leads though a later title reads more like a winner's board."""
    rows = [
        Row("League Playoffs: team to advance to the semifinal round", name_match=True),
        Row("Rovers vs Harbor Season Series Winner", market_tier=1, volume=9e6, sources=3, live=True),
    ]
    assert score("championship series", rows[1], now=NOW).total > score("championship series", rows[0], now=NOW).total
    assert order("championship series", rows) == [row.title for row in rows]


def test_an_asked_for_side_market_and_the_champions_board_stay_as_the_page_put_them():
    rows = [Row("Pro Football Champion", name_match=False, market_tier=1), Row("Super Bowl halftime show: first song")]
    assert order("super bowl halftime", rows) == [row.title for row in rows]
    assert order("super bowl halftime", rows[::-1]) == [row.title for row in rows[::-1]]


# --- through the route's own reader ----------------------------------------------------------

def market(id, name, **more):
    base = dict(
        id=id, name=name, market_tier=None, volume=None, source="kalshi", resolution_date=None, expiration_time=None,
        external_id="", llm_sport_category=None, category="", market_type="binary", market_metadata=None, outcomes=[],
        sport_id=None, event_id=None, status="open", description=None, canonical_market_key=None, group_id=None,
        group_type=None, commence_time=None,
    )
    return SimpleNamespace(**{**base, **more})


def test_the_route_orders_a_page_with_the_rows_the_ties_added():
    from app.routes import search

    page = [
        market(1, "Rovers vs Harbor: Dax Marlow 25+ points"),
        market(2, "Will the Rovers make the playoffs?"),
        market(3, "Harbor City title race", market_tier=1),  # added by the tie read: its title names the club another way
    ]
    expanded = [("rovers", None)]
    out = search._salience_order("rovers", page, expanded, matched={3: TITLE_ENTITY_MATCH}, window=page)
    assert [m.id for m in out] == [2, 3, 1]
    # Without the tie the board only lists the club, and stays under the line that names it.
    assert [m.id for m in search._salience_order("rovers", page, expanded)] == [2, 1, 3]
    assert [m.id for m in search._salience_order("rovers", page, expanded, matched={3: TITLE_ENTITY_MATCH}, floor=1)] == [1, 2, 3]
    assert search._salience_order("rovers", page[:1], expanded) == page[:1]


def test_the_route_hands_over_the_pages_own_verdict_on_a_title():
    from app.routes import search

    page = [market(1, "Handball coin toss"), market(2, "Curling transfer rumours roundup")]
    # The page reads "gridiron" as handball, so the coin toss names the search and the roundup does not pass it.
    assert [m.id for m in search._salience_order("gridiron", page, [("gridiron", "handball")])] == [1, 2]
    assert [m.id for m in search._salience_order("gridiron", page, [("gridiron", None)])] == [2, 1]


def test_the_route_reads_each_rows_facts_from_the_row_and_the_window():
    from app.routes import search

    when = NOW + timedelta(days=3)
    one = market(1, "Will the Rovers rebrand?", market_tier=2, volume=250_000, external_id="KXWNBA-1", resolution_date=when, llm_sport_category="basketball")
    other_venue = market(9, "Will the Rovers rebrand?", source="polymarket")
    sources: dict = {}
    for m in (one, other_venue):
        sources.setdefault(search._search_question_identity(m)[0], set()).add(m.source)
    row = search._salience_facts(one, [("rovers", None)], matched={1: TITLE_MATCH}, sources=sources)
    assert row == Row(
        title="Will the Rovers rebrand?", entity_match=TITLE_MATCH, name_match=True, market_tier=2, volume=250_000.0,
        sources=2, priced=True, live=False, when=when, ticker="KXWNBA-1", category="basketball",
    )
    alone = search._salience_facts(market(2, "Will the Rovers move?", expiration_time=when), [("harbor", None)], matched={}, sources={})
    assert (alone.sources, alone.entity_match, alone.name_match, alone.when, alone.volume) == (1, None, False, when, 0.0)


def test_the_route_counts_a_markets_venues_over_the_whole_window_and_passes_the_floor(monkeypatch):
    from app.routes import search

    page = [market(1, "Will the Rovers move?"), market(2, "Will the Rovers rebrand?")]
    window = [*page, market(9, "Will the Rovers rebrand?", source="polymarket")]
    seen = {}

    def spy(query, rows, facts, *, now, floor):
        seen.update(query=query, floor=floor, zone=now.tzinfo, sources=[facts(row).sources for row in rows])
        return list(rows)

    monkeypatch.setattr(search.salience, "rerank", spy)
    assert search._salience_order("rovers", page, [("rovers", None)], window=window, floor=1) == page
    assert seen == {"query": "rovers", "floor": 1, "zone": timezone.utc, "sources": [1, 2]}
    search._salience_order("rovers", page, [("rovers", None)])
    assert seen["sources"] == [1, 1] and seen["floor"] == 0


def test_a_failure_in_the_order_leaves_the_page_as_it_was(monkeypatch, caplog):
    from app.routes import search

    page = [market(1, "Rovers vs Harbor: Dax Marlow 25+ points"), market(2, "Rovers to win the league?")]

    def broken(*args, **kwargs):
        raise RuntimeError("rovers secret search text")

    monkeypatch.setattr(search.salience, "rerank", broken)
    with caplog.at_level("ERROR"):
        assert search._salience_order("rovers", page, [("rovers", None)]) == page
    assert "RuntimeError" in caplog.text and "rovers" not in caplog.text  # never what was typed


@pytest.mark.asyncio
async def test_the_fill_says_how_each_row_it_added_was_found(monkeypatch):
    """Only rows it seated, the tie read's word over the read by words, and never a row the page held."""
    import time

    from app.routes import search
    from app.utils.cu_entity_search import STATE_FOUND, EntityHit, EntitySearch

    held, tied, by_words, both = (market(n, f"market {n}") for n in (1, 2, 3, 4))

    async def fill_page(db, q, existing, **kw):
        found = (
            EntityHit(2, "market 2", 7, TITLE_ENTITY_MATCH), EntityHit(4, "market 4", 7, OPTION_ENTITY_MATCH),
            EntityHit(1, "market 1", 7, TITLE_MATCH), EntityHit(99, "never seated", 7, TITLE_MATCH),
        )
        return [*existing, tied, both], EntitySearch(STATE_FOUND, found)

    async def topic_word_hits(db, terms, deadline):
        return [EntityHit(3, "market 3", 0, OPTION_WORD_MATCH), EntityHit(4, "market 4", 0, OPTION_WORD_MATCH)], "read"

    async def fill_page_by_words(db, q, existing, hits, **kw):
        return [*existing, by_words]

    monkeypatch.setattr(search, "fill_page", fill_page)
    monkeypatch.setattr(search, "_topic_word_hits", topic_word_hits)
    monkeypatch.setattr(search, "fill_page_by_words", fill_page_by_words)
    common = dict(
        rows_by_id=None, seen=(set(), {}, []), served_event_ids=set(), withheld_by_market={}, withheld_shed=[],
        deadline=time.monotonic() + 30,
    )
    matched: dict = {}
    out = await search._fill_search_page_by_entity(None, "q", ["q"], [held], matched=matched, **common)
    assert [m.id for m in out] == [1, 2, 4, 3]
    assert matched == {2: TITLE_ENTITY_MATCH, 4: OPTION_ENTITY_MATCH, 3: OPTION_WORD_MATCH}
    # Asked without it, as before: the same page and nothing recorded anywhere.
    assert [m.id for m in await search._fill_search_page_by_entity(None, "q", ["q"], [held], **common)] == [1, 2, 4, 3]


# --- rows the page already holds (the Checker's second finding, at cc752d5b73) -----------------

def tied(id, name, title=(), options=(), **more):
    return market(id, name, market_metadata={"cu_entity_links": {"title": list(title), "options": list(options)}}, **more)


def _registry(monkeypatch, state, named=()):
    """Stands in for the one read of the registry's names; records what it was asked."""
    from app.routes import search
    from app.utils.cu_entity_search import NamedEntities, NamedEntity

    asked = []

    async def named_entities(db, q, among):
        asked.append((q, frozenset(among)))
        return NamedEntities(state, tuple(NamedEntity(e, q, frozenset({q})) for e in named if e in among), 1.0)

    monkeypatch.setattr(search, "named_entities", named_entities)
    return asked


def test_a_title_tie_that_could_not_be_read_neither_sinks_nor_lifts_a_row():
    row = Row("Harbor Rovers season outlook", entity_match=salience.UNREAD_TITLE_TIE)
    read = score("ers", row, now=NOW)
    assert read.entity == 0.5 and not read.sunk and "a title tie that could not be read" in read.reasons
    assert score("rovers", row, now=NOW).entity == 1.0  # its own words still count
    womens = Row("WNBA: Harbor Rovers season outlook", entity_match=salience.UNREAD_TITLE_TIE)
    assert score("nba ers", womens, now=NOW).entity == 0.0  # and the league veto still comes first


@pytest.mark.parametrize("query, title, held", [
    ("rovers", "Harbor Rovers season outlook", True), ("rov", "Harbor Rovers season outlook", True),
    ("ers", "Harbor Rovers season outlook", False), ("hrv", "Harbor Rovers season outlook", False),
    ("nfl champion", "Pro Football Champion", True), ("rovers odds", "Harbor Rovers season outlook", True),
    ("", "Harbor Rovers season outlook", False),
])
def test_when_a_titles_own_words_already_hold_the_search(query, title, held):
    assert salience.names_by_letters(query, title) is held


@pytest.mark.asyncio
async def test_the_page_asks_the_registry_only_about_held_rows_it_could_change(monkeypatch):
    import time

    from app.routes import search
    from app.utils.cu_entity_search import STATE_BUDGET, STATE_FAILED, STATE_FOUND, STATE_UNKNOWN_NAME

    soon = time.monotonic() + 30
    a = tied(1, "Harbor Rovers season outlook", title=[7], options=[7])
    b = tied(2, "League award: who takes it?", options=[7])
    other = tied(3, "Tarn Kestrels season outlook", title=[8])
    untied = market(4, "Covers of the year")

    asked = _registry(monkeypatch, STATE_FOUND, named=[7])
    assert await search._salience_title_ties(None, "ers", [a, b, other, untied], soon) == {1: TITLE_ENTITY_MATCH}
    assert asked == [("ers", frozenset({7, 8}))]  # title ties only, and never the option ties

    asked = _registry(monkeypatch, STATE_UNKNOWN_NAME)
    assert await search._salience_title_ties(None, "ers", [a, b, other], soon) == {}  # read, and not named: letters decide

    for cut in (STATE_BUDGET, STATE_FAILED):
        _registry(monkeypatch, cut)
        unread = await search._salience_title_ties(None, "ers", [a, b, other], soon)
        assert unread == {1: salience.UNREAD_TITLE_TIE, 3: salience.UNREAD_TITLE_TIE}

    asked = _registry(monkeypatch, STATE_FOUND, named=[7])
    assert await search._salience_title_ties(None, "ers", [a, other], time.monotonic() - 1) == {
        1: salience.UNREAD_TITLE_TIE, 3: salience.UNREAD_TITLE_TIE,
    }
    assert asked == []  # out of time: nothing is read, and the rows are marked unread
    for nothing_to_change in ([b, untied], [], [tied(5, "Harbor Rovers season outlook", title=["7", True, None])]):
        assert await search._salience_title_ties(None, "ers", nothing_to_change, soon) == {}
    assert await search._salience_title_ties(None, "rovers", [a], soon) == {}  # its own words hold the search
    assert asked == []


BOARDS = [
    ("a team", "ers", "Harbor Rovers"),
    ("a person", "low", "Tessa Marlow"),
    ("a company", "abs", "Tarn Labs"),
]


def _window(search, kind, alias, canonical, held, a_first):
    """The page as window ranking leaves it: both boards came in through a leading option."""
    leading = [SimpleNamespace(name=canonical, current_probability=0.43)]
    a = tied(1, f"{canonical}: the season ahead", title=[7], options=[7], outcomes=leading, market_tier=2, volume=5000.0)
    b = tied(2, "League award: who takes it?", options=[7], outcomes=leading, market_tier=2, volume=5000.0)
    rows = [market(10 + n, f"Kestrel Valley {alias} board {n}", market_tier=2, volume=9000.0 - n) for n in range(held)]
    ranked = search._rerank_search_futures([*rows, *((a, b) if a_first else (b, a))], [(alias, None)])
    assert [m.id for m in ranked] == [*(m.id for m in rows), 1, 2]  # what `master` serves: A first, or fourth of five
    return ranked


async def _served(search, monkeypatch, surface, alias, ranked):
    import time

    from app.utils.cu_entity_search import STATE_NO_ROOM, EntitySearch

    deadline = time.monotonic() + 30
    if surface == "the dropdown":
        matched = await search._salience_title_ties(None, alias, ranked, deadline)
    else:
        async def fill_page(db, q, existing, **kw):  # both boards are on the page: the tie read adds nothing
            return list(existing), EntitySearch(STATE_NO_ROOM)

        async def topic_word_hits(db, terms, deadline):
            return [], "absent"

        async def fill_page_by_words(db, q, existing, hits, **kw):
            return list(existing)

        monkeypatch.setattr(search, "fill_page", fill_page)
        monkeypatch.setattr(search, "_topic_word_hits", topic_word_hits)
        monkeypatch.setattr(search, "fill_page_by_words", fill_page_by_words)
        matched = {}
        ranked = await search._fill_search_page_by_entity(
            None, alias, [alias], ranked, rows_by_id=None, seen=(set(), {}, []), served_event_ids=set(),
            withheld_by_market={}, withheld_shed=[], deadline=deadline, matched=matched,
        )
    return [m.id for m in search._salience_order(alias, ranked, [(alias, None)], matched=matched, window=ranked)], matched


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", ["the page", "the dropdown"])
@pytest.mark.parametrize("a_first", [True, False], ids=["A read first", "B read first"])
@pytest.mark.parametrize("held", [0, 3], ids=["an empty page", "three rows on the page"])
@pytest.mark.parametrize("kind, alias, canonical", BOARDS, ids=[board[0] for board in BOARDS])
async def test_a_board_tied_in_its_title_and_already_on_the_page_stays_over_one_tied_only_in_its_options(
    monkeypatch, surface, a_first, held, kind, alias, canonical
):
    """The Checker's 24 variants at cc752d5b73: window ranking, the fill, the final order."""
    from app.routes import search
    from app.utils.cu_entity_search import STATE_BUDGET, STATE_FOUND, STATE_UNKNOWN_NAME

    assert alias in canonical.lower() and alias not in salience.words(canonical)  # the tail of a longer word
    ranked = _window(search, kind, alias, canonical, held, a_first)
    as_master = [m.id for m in ranked]

    asked = _registry(monkeypatch, STATE_FOUND, named=[7])
    served, matched = await _served(search, monkeypatch, surface, alias, ranked)
    assert served == as_master and matched == {1: TITLE_ENTITY_MATCH}  # A first, or fourth behind three rows
    assert asked == [(alias, frozenset({7}))]  # one read, about the title tie alone

    _registry(monkeypatch, STATE_BUDGET)  # the read cut off: still no worse than `master`
    served, matched = await _served(search, monkeypatch, surface, alias, ranked)
    assert served == as_master and matched == {1: salience.UNREAD_TITLE_TIE}

    _registry(monkeypatch, STATE_UNKNOWN_NAME)  # the control: the registry does not know the name
    served, matched = await _served(search, monkeypatch, surface, alias, ranked)
    assert matched == {} and served == [*as_master[:-2], 2, 1]  # then the letters are a false friend, as before


def _calls(function, name):
    import ast
    import inspect
    import textwrap

    tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
    return [c for c in ast.walk(tree) if isinstance(c, ast.Call) and getattr(c.func, "id", None) == name]


def _keywords(call):
    import ast

    return {k.arg: ast.unparse(k.value) for k in call.keywords}


def test_the_page_asks_for_the_order_once_after_the_ties_are_in_and_keeps_the_hoisted_rows():
    from app.routes import search

    (fill,) = _calls(search.search_events, "_fill_search_page_by_entity")
    (order_,) = _calls(search.search_events, "_salience_order")
    assert order_.lineno > fill.lineno  # after the last step that adds a row
    assert _keywords(fill)["matched"] == "_entity_matched"
    assert _keywords(order_) == {"matched": "_entity_matched", "window": "futures_markets_raw", "floor": "_headline_promoted"}
    assert [__import__("ast").unparse(a) for a in order_.args] == ["q", "futures_markets", "expanded"]
    # Nothing after it adds or withdraws a market row by a rule the order has not seen.
    assert not _calls(search.search_events, "rerank")


def test_the_dropdown_asks_for_the_order_once_before_it_picks_its_five_and_keeps_the_hoisted_rows():
    import ast
    import inspect
    import textwrap

    from app.routes import search

    (order_,) = _calls(search.typeahead_search, "_salience_order")
    assert _keywords(order_) == {"matched": "_ta_title_ties", "window": "_ta_futures_rows", "floor": "_ta_hoisted"}
    (ties,) = _calls(search.typeahead_search, "_salience_title_ties")
    assert [ast.unparse(a) for a in ties.args] == ["db", "q", "ta_futures_ranked", "_ta_deadline"] and ties.lineno < order_.lineno
    assert [ast.unparse(a) for a in order_.args] == ["q", "ta_futures_ranked", "ta_expanded"]
    source = textwrap.dedent(inspect.getsource(search.typeahead_search))
    asked = source.index("ta_futures_ranked = _salience_order(")
    assert source.index("_dedup_verified_title_markets(ta_futures_ranked, {})") < asked < source.index("if len(futures_pool) >= 5:")
    counted = source[source.index("_ta_hoisted = 0"):asked]
    assert "not in _ta_headline_ids" in counted and "break" in counted and "_ta_hoisted += 1" in counted
    # The dropdown adds no tied rows, and no row is sunk there for its price (#3412).
    assert not _calls(search.typeahead_search, "_fill_search_page_by_entity")
    # The page asks about the rows it holds inside the fill, before the fill can run out of time.
    (held,) = _calls(search._fill_search_page_by_entity, "_salience_title_ties")
    assert [ast.unparse(a) for a in held.args] == ["db", "q", "page", "deadline"]
    source = textwrap.dedent(inspect.getsource(search._fill_search_page_by_entity))
    assert source.index("_salience_title_ties(") < source.index("if time.monotonic() > deadline:")
    assert "priced" not in inspect.getsource(search._salience_facts).split('"""')[2]


def test_only_the_two_routes_and_nothing_else_reorder_by_it():
    import ast
    import inspect

    from app.routes import search

    tree = ast.parse(inspect.getsource(search))
    askers = {
        fn.name
        for fn in ast.walk(tree)
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
        for c in ast.walk(fn)
        if isinstance(c, ast.Call) and getattr(c.func, "id", None) == "_salience_order"
    }
    assert askers == {"search_events", "typeahead_search"}


# --- the ten searches of the pull request's table -------------------------------------------

WEEK = NOW + timedelta(days=3)
TEN = [
    ("a team", "rovers", [
        Row("Harbor Rovers vs Tarn City: Dax Marlow 25+ points", when=WEEK), Row("Harbor Rovers vs Tarn City: spread", when=WEEK),
        Row("Harbor Rovers vs Tarn City winner", when=WEEK, volume=4e5), Row("Will the Rovers make the playoffs?"),
    ], "Harbor Rovers vs Tarn City winner"),
    ("a championship", "super bowl", [
        Row("Super Bowl halftime show: first song"), Row("Super Bowl coin toss"), Row("Super Bowl attendance over 70,000?"),
        Row("Pro Football Champion", name_match=True, market_tier=1, volume=8e6, sources=2),
    ], "Pro Football Champion"),
    ("an awards show", "grammys", [
        Row("Grammys: will the winner mention the strike?"), Row("Grammys broadcast ratings over 15 million viewers?"),
        Row("Grammys: Album of the Year", market_tier=3, volume=3e5),
    ], "Grammys: Album of the Year"),
    ("a golf major", "masters", [
        Row("Masters: Dax Marlow to make the cut?"), Row("Masters round 1 leader"), Row("Masters top 10 finish: Tessa Brook"),
        Row("Masters Winner", market_tier=1, volume=2e6),
    ], "Masters Winner"),
    ("the Fed", "fed", [
        Row("Will the Fed chair say 'inflation' at the hearing?"), Row("Fed decision in March?", volume=5e6, sources=2, when=NOW + timedelta(days=70)),
        Row("Federal Reserve rate at the end of the year", entity_match=TITLE_ENTITY_MATCH),
    ], "Fed decision in March?"),
    ("a celebrity", "tessa brook", [
        Row("Will Tessa Brook mention her tour on the late show?"), Row("Tessa Brook: what will she wear to the gala?"),
        Row("Will Tessa Brook announce a new album this year?", volume=2e5),
    ], "Will Tessa Brook announce a new album this year?"),
    ("an agency by its initials", "fda", [
        Row("Will the FDA commissioner say 'recall' at the hearing?"),
        Row("Food and Drug Administration: approvals this year", entity_match=TITLE_ENTITY_MATCH, volume=3e5),
    ], "Food and Drug Administration: approvals this year"),
    ("a league by its initials", "nba champion", [
        Row("WNBA Champion", market_tier=1, volume=1e6), Row("NBA Champion", market_tier=1, volume=9e6, sources=2),
    ], "NBA Champion"),
    ("a club by its initials", "hrv", [
        Row("HRV vs Tarn City: over/under 44.5", when=WEEK),
        Row("Harbor Rovers to win the league?", entity_match=TITLE_ENTITY_MATCH),
    ], "Harbor Rovers to win the league?"),
    ("a player and an event", "dax marlow masters", [
        Row("Masters: Dax Marlow 4+ birdies in round 1"), Row("Masters: Dax Marlow to make the cut?"),
        Row("Will Dax Marlow win the Masters?", volume=6e5),
    ], "Will Dax Marlow win the Masters?"),
]


@pytest.mark.parametrize("kind, query, rows, first", TEN, ids=[row[0] for row in TEN])
def test_the_ten_searches_lead_with_the_row_a_reader_means(kind, query, rows, first):
    assert rows[0].title != first  # the order the words gave led with something else
    out = order(query, rows)
    assert out[0] == first
    assert sorted(out) == sorted(row.title for row in rows)
