"""Discover's card of waking long shots tells of climbs that the markets' pages showed (#12288, #16965).

Each test stores what the venue polls leave behind in a private in-memory database and runs the
real producer on it. The card is then held against the market's own page, now and a day ago.
"""

from __future__ import annotations

import inspect
import random
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest

from app.models.models import Sport
from app.utils import long_shot_movers as lsm
from app.utils.futures_liveness import BOOK_REFUSED_KEY, VENUE_SETTLED_KEY
from app.utils import lopsided_group_guard as guard
from app.utils.long_shot_movers import (
    build_long_shot_movers_producer,
    load_candidate_definition,
    produce_long_shot_movers,
)
from scripts.movement_history import offline_database, page_clock
from tests.lib_movement_cards import (
    DAY,
    HOUR,
    IT,
    NO_BID,
    NOW,
    POLL,
    Board,
    Card,
    Path,
    Quote,
    another,
    any_board,
    board,
    fast_poll,
    game,
    graded,
    hopefuls,
    kalshi,
    knocked_out,
    one,
    page,
    rink,
    served,
    with_its_own_page,
    yes,
)

RULE = load_candidate_definition()["rule"]


async def _made(*boards: Board, before: tuple[Any, ...] = (), **rule: Any) -> Card:
    """What the real producer makes of a database that holds ``boards`` and the rows ``before``."""
    stored = [b.stored(NOW) for b in boards]
    rows = [*before, *(market for market, _ in stored)]
    async with offline_database(rows, [p for _, points in stored for p in points]) as db:
        with page_clock(NOW):
            built = await produce_long_shot_movers(db, rule={**RULE, **rule}, now=NOW)
    return Card({row["market_id"]: row for row in getattr(built, "rows", ())}, {}, built)


async def long_shots(*boards: Board, before: tuple[Any, ...] = (), **rule: Any) -> Card:
    """The same with the hopefuls, so that there is a card whatever happens to ``boards``."""
    card = await _made(*boards, *hopefuls(), before=before, **rule)
    assert {94, 95} <= set(card.rows), card.built
    return card


def told(card: Card, market_id: int = IT) -> tuple[str, int, int] | None:
    """The answer of a market's row, and its percent a day ago and now."""
    row = card.rows.get(market_id)
    if row is None:
        return None
    assert row["delta_points"] == row["rendered_percent"] - row["prior_percent"]
    return row["outcome"], row["prior_percent"], row["rendered_percent"]


# --- a climb that the page showed -----------------------------------------------------------


def _quiet(since: float, until: float) -> Board:
    """No poll reached the venue between ``since`` and ``until`` hours ago."""
    it = yes([(10_000, 6), (10, 21)])
    leg, gone = it.legs["Yes"], (NOW - since * HOUR, NOW - until * HOUR)
    leg.points = [p for p in leg.points if not gone[0] < p["captured_at"] < gone[1]]
    leg.rows = [r for r in leg.rows if not gone[0] < r[0] < gone[1]]
    return it


def _dip(path: list[tuple[float, int]]) -> Board:
    """The fast poll stored each of these prices when it came, but for the first and the last."""
    it = yes(path)
    for hours, percent in path[1:-1]:
        fast_poll(it, "Yes", hours, percent)
    return it


_STILL = (10_000, 6)
#: Somebody bids half a cent, so the page prints 1%.
_CENT = kalshi(0.005, 0.015)
CLIMBS: dict[str, tuple[Callable[[], Board], tuple[str, int, int] | None]] = {
    # fmt: off
    "a slow climb": (lambda: yes([_STILL, (20, 8), (16, 10), (12, 13), (8, 16)]), ("Yes", 6, 16)),
    "a jump, and quiet since": (lambda: yes([_STILL, (20, 21)]), ("Yes", 6, 21)),
    "a jump, and a small step back": (lambda: yes([_STILL, (20, 24), (4, 21)]), ("Yes", 6, 21)),
    "a dip that came back": (lambda: yes([(10_000, 20), (5, 9), (3, 20)]), None),
    "a jump in the last hour": (lambda: yes([_STILL, (0.9, 21)]), None),
    # It was out before the day began, so the others shared 100 out over 80 then, and over 85 now.
    "a rival was out a day before": (
        lambda: knocked_out(one((6, 21), (50, 40), (24, 24), (20, 20)), "Willow Foxes", 2 * DAY),
        ("Harbor Seals", 7, 25)),
    "a dip of minutes over the start, an hour after a climb": (
        lambda: _dip([(10_000, 10), (25, 31), (24.2, 3), (23.8, 31), (10, 30)]), None),
    "no long shot a day ago": (lambda: yes((16, 40)), None),
    "a long shot still": (lambda: yes([(10_000, _CENT), (10, 7)]), None),
    "exactly at the limits": (lambda: yes((12, 18)), ("Yes", 12, 18)),
    "from less than one percent": (
        lambda: yes([(10_000, kalshi(0.003, 0.005, 0.004)), (10, 14)]), ("Yes", 0, 14)),
    "just 8% now": (lambda: yes([(10_000, _CENT), (10, 8)]), ("Yes", 1, 8)),
    # The page shares 100 out over prices that add up to 150. It printed 6% and prints 11%.
    "seven points at the venue, and five on the page": (
        lambda: one((9, 16), (80, 74), (61, 60)), None),
    "ten days without a reading": (lambda: _quiet(264, 12), None),
    "a day ago nobody bid": (lambda: yes([(10_000, kalshi(0.0, 0.12, 0.05)), (10, 20)]), None),
    "nobody bids now": (lambda: yes([_STILL, (10, Quote(0.21, 0.0, 0.42, 0.21))]), None),
    "a price that nobody has ever paid": (
        lambda: yes([_STILL, (10, kalshi(0.04, 0.44, 0.02))]), None),
    "listed since": (
        lambda: one({"Bayview Owls": (70, 50), "Harbor Seals": [(20, 6), (10, 21)]}), None),
    # The page shares 100 out over the whole field, at both ends.
    "a share of a field": (lambda: one((12, 30), (68, 50), (50, 40)), ("Harbor Seals", 9, 25)),
    "12% on the page, and more at the venue": (
        lambda: one((15, 30), (62, 40), (48, 50)), ("Harbor Seals", 12, 25)),
    "the only price of three a day ago": (
        lambda: one((6, 21), [(10_000, NO_BID), (10, 45)], [(10_000, NO_BID), (10, 34)]), None),
    "an answer that does not lead": (
        lambda: one((70, 60), (6, 21), (24, 19)), ("Bayview Owls", 6, 21)),
    "the larger of two climbs in one field": (
        lambda: one((80, 45), (8, 32), (12, 23)), ("Bayview Owls", 8, 32)),
    "only its rivals moved": (lambda: one((8, 9), (72, 38), (70, 8)), None),
    "a rest of the field": (
        lambda: one({"Any other club": (6, 21), "Harbor Seals": (70, 60), "Cedar Bay": (24, 19)}),
        None),
    "the other side of a favorite": (lambda: one({"Yes": (94, 79), "No": (6, 21)}), None),
    "nobody traded it today": (
        lambda: graded(yes((6, 21)), "Yes", volume_24h=0, volume_24h_at=POLL), None),
    "nobody traded the market today": (lambda: yes((6, 21), volume_24h=0), None),
    "the day's trades are not known": (lambda: yes((6, 21), volume_24h=None), ("Yes", 6, 21)),
    "traded just enough": (lambda: yes((6, 21), volume=RULE["min_volume"]), ("Yes", 6, 21)),
    "hardly ever traded": (lambda: yes((6, 21), volume=400), None),
    # fmt: on
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CLIMBS)
async def test_a_long_shot_climbed_on_its_own_page(case):
    make, expected = CLIMBS[case]
    it = make()
    assert told(await long_shots(it)) == expected
    if expected is not None:
        answer, then, now = expected
        assert (await page(it, NOW - DAY))[answer] == then
        assert (await page(it, NOW))[answer] == now


@pytest.mark.asyncio
async def test_a_list_prints_the_number_of_a_long_shot_s_own_page():
    """6.5% is 6% on that page and 94% for No, and 17.5% is 17%. Alone they would be 7% and 18%."""
    listed, own = with_its_own_page((6.5, 17.5))
    printed = [(await page(listed, when, own))["Harbor Seals"] for when in (NOW - DAY, NOW)]
    assert (
        told(await long_shots(listed, own)) == ("Harbor Seals", *printed) == ("Harbor Seals", 6, 17)
    )


def _titled(title: str, path: Path = (6, 21), **columns: Any) -> Board:
    return board(IT, title, "Trams", {"Yes": path}, **columns)


OVER: dict[str, Callable[[], tuple[Any, ...]]] = {
    # fmt: off
    "its game has ended": lambda: (yes((6, 21), event_id=9001), rink(), game()),
    "the venue says that it is decided": lambda: (
        yes((6, 21), market_metadata={VENUE_SETTLED_KEY: "2025-10-14T01:00:00+00:00"}),),
    "the market has closed": lambda: (yes((6, 21), resolution_date=NOW - HOUR),),
    "the market is settled": lambda: (yes((6, 21), settled_at=NOW - HOUR),),
    "the day in its title has passed": lambda: (
        _titled("Will the Port Ellery tram open by October 12?"),),
    "the answer is a day that has passed": lambda: (
        board(
            IT, "Port Ellery tram opening day", "Trams",
            {"October 12": (6, 21), "October 30": (94, 79)}),),
    "the answer was graded": lambda: (
        graded(
            one({"Harbor Seals": (90, 75), "Cedar Bay": (6, 21)}), "Cedar Bay", is_winner=False,
            resolution_source="venue"),),
    "a person's health": lambda: (_titled("Will Jo Pike be hospitalized this winter?"),),
    "a family that the owner took off Discover": lambda: (
        _titled("Voter turnout in the Port Ellery election above 60%?"),),
    "a price that we refuse to update": lambda: (
        yes((6, 21), market_metadata={BOOK_REFUSED_KEY: "2025-10-14T01:00:00+00:00"}),),
    # fmt: on
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", OVER)
async def test_what_is_over_or_not_for_discover_is_no_long_shot(case):
    it, *before = OVER[case]()
    assert told(await long_shots(it, before=tuple(before))) is None


def _ferry(n: int, path: Path = (6, 60), **columns: Any) -> Board:
    return board(n, f"Ferry {n} sails again", f"Ferry {n}", {"Yes": path}, **columns)


#: Markets that can have no row, or only one or two between them.
CROWDS: dict[str, Callable[[int], Board]] = {
    # fmt: off
    "climbed less": lambda n: _ferry(n, (5, 11)),
    "climbed before": lambda n: _ferry(n, [(10_000, 6), (40, 60)]),
    "no long shots": lambda n: _ferry(n, (30, 90)),
    "all but decided": lambda n: _ferry(n, (6, 99.7)),
    "listed since": lambda n: _ferry(n, created_at=NOW - 20 * HOUR),
    "hardly traded": lambda n: _ferry(n, volume=RULE["min_volume"] - 1, volume_24h=9_000),
    "not traded today": lambda n: _ferry(n, volume_24h=0),
    "the rest of a field": lambda n: board(
        n, f"Ferry race {n} Winner", f"Ferry {n}",
        {"Other": (6, 60), "Iona Vale": (60, 20), "Juno Marsh": (34, 20)}),
    "nobody bids now": lambda n: _ferry(n, [_STILL, (10, Quote(0.30, 0.0, 0.60, 0.30))]),
    "the middle of a wide book": lambda n: _ferry(n, [_STILL, (10, Quote(0.50, 0.20, 0.80, 0.50))]),
    "one of several winners": lambda n: graded(
        board(
            n, f"Ferry {n} calls", f"Ferry {n}", {"Iona Vale": (6, 97), "Juno Marsh": (60, 61)},
            mutually_exclusive=False), "Iona Vale", is_winner=True,
        resolution_source="kalshi_settled"),
    "no longer open": lambda n: _ferry(n, status="active"),
    "off Discover": lambda n: board(
        n, f"Voter turnout in the Ferry {n} election above 60%?", f"Ferry {n}", {"Yes": (6, 60)}),
    "one group": lambda n: _ferry(n, source="polymarket", group_id="polymarket:700"),
    "one game": lambda n: _ferry(n, event_id=9001),
    # fmt: on
}


@pytest.mark.asyncio
@pytest.mark.parametrize("crowd", CROWDS)
async def test_markets_that_can_have_no_row_leave_room_for_the_others(crowd, monkeypatch):
    monkeypatch.setattr(lsm, "_SHORTLIST_LIMIT", 8)
    others = [CROWDS[crowd](n) for n in range(300, 312)]
    for each in others:
        # People trade these most, so they are read first.
        each.columns = {"volume": 90_000, "volume_24h": 9_000, **each.columns}
    card = await _made(*others, yes((6, 21)), *hopefuls(), before=(rink(), game("in_progress")))
    assert IT in card.rows, card.built


@pytest.mark.asyncio
async def test_a_game_that_is_still_to_come_is_one():
    assert told(
        await long_shots(yes((6, 21), event_id=9001), before=(rink(), game("scheduled")))
    ) == ("Yes", 6, 21)


# --- one contract at two venues -------------------------------------------------------------


def _at(
    source: str,
    mid: int,
    path: Path,
    title: str = "Port Ellery tram opens this winter",
    **columns: Any,
) -> Board:
    return board(mid, title, "Trams", {"Yes": path}, source=source, **columns)


def _field_at(source: str, mid: int, legs: dict[str, Path]) -> Board:
    return board(mid, "2026 Pell Cup Winner", "Pell Cup", legs, source=source)


def _copy(mid: int, path: Path, *, last: timedelta) -> Board:
    return board(mid, "Port Ellery tram opens this winter", "Trams", {"Yes": path}, last=NOW - last)


_GROWN = {
    "Harbor Seals": (15, 19),
    "Willow Foxes": (1, 7.2),
    "Bayview Owls": (64, 44),
    "Cedar Bay": (50, 30),
}
TWINS: dict[str, tuple[Callable[[], tuple[Board, ...]], tuple[str, int, int] | None]] = {
    # fmt: off
    "both climbed": (
        lambda: (_at("kalshi", IT, (10, 20)), _at("polymarket", 2, (8, 22))), ("Yes", 9, 21)),
    "the other one has a mark at the end": (
        lambda: (
            _at("kalshi", IT, (10, 20)),
            _at("polymarket", 2, (8, 22), "Port Ellery tram opens this winter?")), ("Yes", 9, 21)),
    # A venue that stood still counts as much as one that moved.
    "one stood still": (
        lambda: (_at("kalshi", IT, (6, 26)), _at("polymarket", 2, (8, 8))), ("Yes", 7, 17)),
    # Hardly a title has the same capitals and marks at both venues.
    "one stood still, under the title as that venue writes it": (
        lambda: (
            _at("kalshi", IT, (6, 26)),
            _at("polymarket", 2, (8, 8), '"Port Ellery": Tram Opens This Winter?')),
        ("Yes", 7, 17)),
    # The other page prints a number too, and nothing can be said about a day ago there.
    "the other one is younger than a day": (
        lambda: (
            _at("kalshi", IT, (6, 21)),
            _at("polymarket", 2, [(20, 12)], created_at=NOW - 20 * HOUR)), None),
    "the other one jumped in the last hour": (
        lambda: (_at("kalshi", IT, (6, 21)), _at("polymarket", 2, [(10_000, 8), (0.5, 60)])), None),
    "the other one is as good as decided": (
        lambda: (_at("kalshi", IT, (6, 21)), _at("polymarket", 2, (8, 99.7))), None),
    "the other one prints a dash": (
        lambda: (_at("polymarket", IT, (6, 21)), _at("kalshi", 2, [(10_000, 8), (10, NO_BID)])),
        ("Yes", 6, 21)),
    "one stood still, and half a climb is none": (
        lambda: (_at("kalshi", IT, (6, 14)), _at("polymarket", 2, (8, 8))), None),
    "no long shot at the other one": (
        lambda: (_at("kalshi", IT, (8, 24)), _at("polymarket", 2, (30, 34))), None),
    # Seven points at one of them and four at the other, where nobody bids on a rival any more.
    "the prices climbed by less than six points on average": (
        lambda: (
            _field_at(
                "kalshi", IT,
                {"Harbor Seals": (9, 16), "Bayview Owls": (60, 54), "Cedar Bay": (31, 30)}),
            _field_at("polymarket", 2, _GROWN)), None),
    "8% at one of them, and 7% at the two together": (
        lambda: (
            _at("kalshi", IT, [(10_000, _CENT), (10, 8)]),
            _at("polymarket", 2, [(10_000, _CENT), (10, 6)])), None),
    "too far apart to be one contract": (
        lambda: (_at("kalshi", IT, (8, 70)), _at("polymarket", 2, (8, 12))), None),
    "another closing date": (
        lambda: (
            _at("kalshi", IT, (6, 21)),
            _at("polymarket", 2, (8, 8), resolution_date=NOW + 200 * DAY)), ("Yes", 6, 21)),
    "a closing date ten days later": (
        lambda: (
            _at("kalshi", IT, (6, 21)),
            _at("polymarket", 2, (8, 8), resolution_date=NOW + 100 * DAY)), ("Yes", 6, 21)),
    "an earlier closing date at the other one": (
        lambda: (
            _at("kalshi", IT, (6, 21), resolution_date=NOW + 200 * DAY),
            _at("polymarket", 2, (8, 8))), ("Yes", 6, 21)),
    "two venues close it half a day apart": (
        lambda: (
            _at("kalshi", IT, (10, 20)),
            _at("polymarket", 2, (8, 22), resolution_date=NOW + 89.5 * DAY)), ("Yes", 9, 21)),
    "hardly anybody trades it at the other one": (
        lambda: (_at("kalshi", IT, (6, 21)), _at("polymarket", 2, (8, 8), volume=40)),
        ("Yes", 6, 21)),
    "nobody traded it at the other one today": (
        lambda: (_at("kalshi", IT, (6, 21)), _at("polymarket", 2, (8, 8), volume_24h=0)),
        ("Yes", 6, 21)),
    # The pages print 20 and 22. The prices behind them are 26 and 22.
    "a share of a field at one of them": (
        lambda: (
            _field_at(
                "kalshi", IT,
                {"Harbor Seals": (13, 26), "Bayview Owls": (67, 54), "Cedar Bay": (50, 50)}),
            _field_at(
                "polymarket", 2,
                {"Harbor Seals": (8, 22), "Bayview Owls": (52, 38), "Cedar Bay": (40, 40)})),
        ("Harbor Seals", 9, 21)),
    # The pages print 12 and 19, because nobody bids on a rival any more. The prices rose by four.
    "the shares grew more than the prices at both": (
        lambda: (_field_at("kalshi", IT, _GROWN), _field_at("polymarket", 2, _GROWN)), None),
    "an older copy at the same venue": (
        lambda: (
            _copy(IT, (6, 21), last=timedelta(minutes=5)),
            _copy(2, (6, 40), last=timedelta(minutes=70))), ("Yes", 6, 21)),
    # fmt: on
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", TWINS)
async def test_two_venues_make_one_number(case):
    make, expected = TWINS[case]
    card = await long_shots(*make())
    assert 2 not in card.rows
    assert told(card) == expected
    if expected is not None:
        # The bar beside the percent is drawn from this.
        assert card.rows[IT]["probability"] == expected[2] / 100


@pytest.mark.asyncio
@pytest.mark.parametrize("there, blend", [((8, 8), (7, 17)), ((10, 20), (8, 23))])
@pytest.mark.parametrize(
    "a_game, its_game, is_one",
    [(9001, 9002, False), (9001, 9001, True), (9001, None, True), (None, 9001, True)],
    ids=["two games", "one game", "linked here alone", "linked there alone"],
)
async def test_a_game_at_two_venues_is_one_contract(a_game, its_game, is_one, there, blend):
    """Every game between the two has this title. Many a market is not linked to its game yet."""
    boards = [
        board(
            mid,
            title,
            "Pell hockey",
            {"Harbor Seals": path, "Meadow Hawks": tuple(100 - p for p in path)},
            source=source,
            event_id=linked,
        )
        for mid, source, title, path, linked in (
            (IT, "kalshi", "Harbor Seals vs Meadow Hawks", (6, 26), a_game),
            (2, "polymarket", "Harbor Seals vs. Meadow Hawks", there, its_game),
        )
    ]
    games = (game("scheduled"), game("scheduled", mid=9002))
    card = await long_shots(*boards, before=(rink(), *games))
    assert told(card) == ("Harbor Seals", *(blend if is_one else (6, 26)))


@pytest.mark.asyncio
@pytest.mark.parametrize("now", [21, 97])
@pytest.mark.parametrize(
    ("name", "columns", "is_open"),
    [
        ('"Port Ellery": Tram Opens This Winter?', {}, False),
        ("Port Ellery tram opens this winter", {"source": "kalshi"}, True),
        ("Cedar Bay tram opens this winter", {}, True),
    ],
    ids=["the same market", "the last round at its own venue", "another market"],
)
async def test_what_another_venue_has_settled_wakes_up_no_more(name, columns, is_open, now):
    """Settled means settled: the other venue's price runs to 97%, or has not caught up yet."""
    there = {"status": "resolved", "settled_at": NOW - 3 * HOUR, **columns}
    card = await long_shots(yes((6, now)), before=(another(2, name, **there),))
    assert (IT in card.rows) is is_open


@pytest.mark.asyncio
async def test_an_answer_that_another_venue_has_graded_wakes_up_no_more():
    """The list stays open there, because its other answers are still to come."""
    here, there = (
        board(
            mid,
            "Which artists release an album this winter?",
            f"Music {mid}",
            {"Ada Quill": path, "Jo Pike": (50, 50)},
            mutually_exclusive=False,
            source=source,
        )
        for mid, source, path in ((IT, "polymarket", (6, 21)), (2, "kalshi", (6, 97)))
    )
    grade = {"is_winner": True, "resolution_source": "kalshi_settled"}
    card = await long_shots(here, graded(there, "Ada Quill", **grade))
    assert {94, 95, 96} == set(card.rows)


# --- one thing takes one row ----------------------------------------------------------------

_BY = "Will the Port Ellery strike end"
_GAME = {"source": "polymarket", "group_id": "polymarket:500"}
ONE_THING: dict[str, Callable[[], tuple[Any, ...]]] = {
    # fmt: off
    "three deadlines": lambda: (
        _titled(f"{_BY} by October 31?", (6, 15)),
        board(2, f"{_BY} by November 30?", "Strikes", {"Yes": (8, 24)}),
        board(3, f"{_BY} before Jan 2026?", "Strikes", {"Yes": (10, 31)})),
    "two markets of one group": lambda: (
        _titled("Ada Quill plays the harbor stage", (6, 21), **_GAME),
        board(2, "Jo Pike plays the harbor stage", "Stages", {"Yes": (7, 25)}, **_GAME),
        board(3, "Sam Orr plays the harbor stage", "Stages", {"Yes": (7, 31)}, **_GAME)),
    "two markets of one game": lambda: (
        _titled("Harbor Seals win by four", (6, 21), event_id=9001),
        board(
            3, "Harbor Seals score first and last", "Pell hockey", {"Yes": (8, 31)}, event_id=9001),
        rink(), game("scheduled")),
    "a race, and one of its runners": lambda: (
        one((6, 21), (60, 50), (34, 29)),
        board(
            3, "Will the Harbor Seals win the 2026 Pell Cup?", "Hockey", {"Yes": (8, 30)},
            source="polymarket")),
    "one list at two venues, in other words": lambda: (
        board(
            IT, "Who will release a new song this year?", "Songs",
            {"Ada Quill": (6, 21), "Jo Pike": (50, 50)}, mutually_exclusive=False),
        board(
            3, "Which artists will release a new song in 2025?", "Music",
            {"Ada Quill": (8, 30), "Jo Pike": (52, 52)}, mutually_exclusive=False,
            source="polymarket")),
    # fmt: on
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ONE_THING)
async def test_one_thing_takes_one_row_and_the_largest_climb_stays(case):
    made = ONE_THING[case]()
    boards = [it for it in made if isinstance(it, Board)]
    card = await long_shots(*boards, before=tuple(it for it in made if not isinstance(it, Board)))
    assert {IT, 2, 3} & set(card.rows) == {3}
    assert {IT, 2, 3} & {member["id"] for member in card.built.members} == {3}


@pytest.mark.asyncio
async def test_a_race_and_the_way_into_it_are_two_things():
    card = await long_shots(
        board(
            IT,
            "Port Ellery mayoral election winner",
            "Elections",
            {"Ada Quill": (6, 21), "Jo Pike": (94, 79)},
        ),
        board(
            2,
            "Will Ada Quill win the Port Ellery mayoral nomination?",
            "Nominations",
            {"Yes": (8, 25)},
        ),
    )
    assert {IT, 2} <= set(card.rows)


# --- what a row says ------------------------------------------------------------------------

SAID = {
    # fmt: off
    "a tram": (
        ("Port Ellery tram opens this winter", "Yes"),
        "Port Ellery tram opens this winter · +15 pts"),
    "a sentence that asks": (
        ("Will Port Ellery open its tram this winter?", "Yes"),
        "Will Port Ellery open its tram this winter? · +15 pts"),
    # Nothing that changes the meaning is cut: a deadline, a condition, a part of a name.
    "a deadline": (
        ("Ada Quill out of the council by March 31, 2026?", "Yes"),
        "Ada Quill out of the council by March 31, 2026? · +15 pts"),
    "a blank": (
        ("Ada Quill out as mayor by...?", "March 31, 2026"),
        "Ada Quill out as mayor by March 31, 2026? · +15 pts"),
    "a contender": (
        ("2026 Pell Cup Winner", "Harbor Seals"), "Harbor Seals: 2026 Pell Cup Winner · +15 pts"),
    "a prize of a ceremony": (
        ("Silver Reel for Best Score, Lantern Awards 2026", "Ada Quill"),
        "Ada Quill: Silver Reel for Best Score, Lantern Awards 2026 · +15 pts"),
    "the big game": (
        ("2026 Big Game Halftime Show: Ada Quill", "Yes"),
        "Super Bowl Halftime Show: Ada Quill · +15 pts"),
    "big game in small letters, and no hunt": (
        ("Halden protects its big game this winter", "Yes"),
        "Halden protects its big game this winter · +15 pts"),
    "a hunt for big game in capitals": (
        ("Halden bans Big Game Hunting this winter", "Yes"),
        "Halden bans Big Game Hunting this winter · +15 pts"),
    "a big game in small letters": (
        ("Will Halden ban big game hunting this winter?", "Yes"),
        "Will Halden ban big game hunting this winter? · +15 pts"),
    "a division": (
        ("NBA Northwest Division Winner", "Harbor Seals"),
        "Harbor Seals · NBA Northwest · +15 pts"),
    "a fall": (
        ("What will Comet Motors hit in October?", "↓ $90"),
        "What will Comet Motors hit in October? ↓ $90 · +15 pts"),
    "a minus": (
        ("Coldest day in Port Ellery", "-3°C or below"),
        "-3°C or below: Coldest day in Port Ellery · +15 pts"),
    "a long dash": (
        ("Halden council election — first round", "Ada Quill"),
        "Ada Quill: Halden council election, first round · +15 pts"),
    # Ordinary words of a title. They would be wrong in a sentence of ours about a price.
    "a bridge that opens": (
        ("Port Alder bridge opened before winter", "Yes"),
        "Port Alder bridge opened before winter · +15 pts"),
    "a festival that moves": (
        ("Pell Festival changes its venue", "Yes"), "Pell Festival changes its venue · +15 pts"),
    # fmt: on
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", SAID)
async def test_a_row_says_whose_chance_climbed_and_by_how_much(case):
    (title, answer), label = SAID[case]
    legs: dict[str, Path] = (
        {answer: (6, 21)} if answer == "Yes" else {answer: (6, 21), "Bayview Owls": (94, 79)}
    )
    card = await long_shots(board(IT, title, "Trams", legs))
    row = card.rows[IT]
    assert (row["label"], row["delta_label"]) == (label, "+15 pts from 6%")
    subject = label.removesuffix(" · +15 pts")
    stop = "" if subject.endswith("?") else "."
    assert card.built.sections[0]["context_line"] == (
        f"{subject}{stop} The chance was 6% yesterday. Now it is 21%, up 15 points."
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("title", "answer"),
    [
        ("Which question will Ada Quill ask first?", "Yes"),
        ("Will Kalshi open an office in Port Ellery?", "Yes"),
        ("Harbor Seals vs. Meadow Hawks: Spread", "Harbor Seals (-2.5)"),
    ],
)
async def test_a_title_that_is_not_for_readers_is_no_row(title, answer):
    legs: dict[str, Path] = (
        {answer: (6, 21)} if answer == "Yes" else {answer: (6, 21), "Meadow Hawks (+2.5)": (94, 79)}
    )
    assert IT not in (await long_shots(board(IT, title, "Trams", legs))).rows


@pytest.mark.asyncio
async def test_a_chance_of_less_than_one_percent_is_written_so():
    card = await long_shots(yes([(10_000, kalshi(0.003, 0.005, 0.004)), (10, 14)]))
    assert card.rows[IT]["delta_label"] == "+14 pts from <1%"
    assert (
        "The chance was <1% yesterday. Now it is 14%, up 14 points."
        in card.built.sections[0]["context_line"]
    )


@pytest.mark.asyncio
async def test_the_bar_of_a_share_is_as_long_as_its_percent():
    """The website draws the bar from the chance, and prints the percent beside it."""
    card = await long_shots(one((12, 30), (68, 50), (50, 40)))
    assert (card.rows[IT]["rendered_percent"], card.rows[IT]["probability"]) == (25, 0.25)
    plain = await long_shots(yes([(10_000, 6), (10, 21.4)]))
    assert (plain.rows[IT]["rendered_percent"], plain.rows[IT]["probability"]) == (21, 0.214)


# --- the card and the collection behind it --------------------------------------------------


async def _served(*boards: Board) -> tuple[dict[str, Any], dict[str, Any], Any]:
    producer = build_long_shot_movers_producer()
    assert (
        "now" in inspect.signature(producer.produce).parameters
    ), "the site tells a producer the time"
    return await served(producer, *boards, *hopefuls())


@pytest.mark.asyncio
async def test_a_row_has_the_name_that_we_gave_its_market(monkeypatch):
    """A few markets wear a name of ours on their own page, because the venue's says too little."""
    ours = "Port Ellery opens its second tram line"
    monkeypatch.setattr(
        "app.utils.market_display_name.FUTURES_READER_NAME_OVERRIDES", ((IT, "kalshi", ours),)
    )
    card = await long_shots(_titled("Tram line 2"))
    assert card.rows[IT]["label"] == f"{ours} · +15 pts"


@pytest.mark.asyncio
async def test_the_collection_lists_the_movers_with_the_cards_own_words_and_numbers():
    """Without these members the page behind the card says that nothing is available."""
    more = [
        board(n, f"Lantern {n} is lit again", f"Lanterns {n}", {"Yes": (3, n)}) for n in (30, 31)
    ]
    item, container, _ = await _served(
        _titled("Will Port Ellery open its tram this winter?"), *more
    )
    rows = item["data"]["roundup"]["rows"]
    assert [row["market_id"] for row in rows] == [31, 30, IT, 94]
    assert rows[2]["label"] == "Will Port Ellery open its tram this winter? · +15 pts"
    (section,) = container["sections"]
    listed = {member["id"]: member for member in section["members"]}
    # Six climbed and the card has four rows. The count says so, and the page has them all.
    assert item["data"]["roundup"]["count_line"] == "6 movers" and list(listed) == [
        31,
        30,
        IT,
        94,
        95,
        96,
    ]
    for row in rows:
        member = listed[row["market_id"]]
        assert (member["type"], member["destination"]) == ("market", row["destination"])
        (answer,) = member["card"]["top_outcomes"]
        assert (answer["name"], answer["rendered_percent"]) == (
            row["outcome"],
            row["rendered_percent"],
        )
        assert row["label"] == f"{member['card']['name']} · +{row['delta_points']} pts"
    # The website draws the page from these rows, so each says how far its chance climbed.
    block = section["visual_block"]
    assert block["initial_visible_limit"] == len(block["items"]) == 6
    assert block["items"][:4] == rows
    assert [(row["market_id"], row["name"], row["delta_label"]) for row in block["items"]] == [
        (mid, member["card"]["name"], member["card"]["delta_label"])
        for mid, member in listed.items()
    ]


@pytest.mark.asyncio
async def test_each_item_of_the_card_carries_its_own_rows_words():
    """The third mover makes way for the variety of the card, so its rows are not the first four.

    A row's words go to the member at its place. The page behind the card keeps the order of size.
    """
    titles = (
        '"Harbor Lights" opens the festival',
        '"Harbor Lights" gets a second night',
        "Cedar Bay sings at the festival",
    )
    boards = [
        board(mid, title, "Pell Festival", {"Yes": (5, 60 - mid)})
        for mid, title in enumerate(titles, IT)
    ]
    item, _, members = await _served(*boards, _TRAM)
    rows, items = item["data"]["roundup"]["rows"], item["data"]["items"]
    assert [row["market_id"] for row in rows] == [1, 2, 7, 94]
    assert [member["id"] for member in members.members] == [1, 2, 7, 94, 3, 95, 96]
    (section,) = members.sections
    on_the_page = [1, 2, 3, 7, 94, 95, 96]
    assert section["member_ids"] == on_the_page
    assert [member["id"] for member in section["members"]] == on_the_page
    said = {row["market_id"]: row["label"] for row in rows}
    for entry in items:
        market_id = entry["data"]["id"]
        assert entry["headline"] == said.get(market_id, item["data"]["title"]), entry


def _of_one_league(
    stored: str | None, at_the_venue: str = "market", says: str = "", **columns: Any
) -> list[Board]:
    return [
        board(
            mid,
            f"{club} move to a new {says}rink",
            stored,
            {"Yes": (5, 60 - mid)},
            external_id=f"{at_the_venue}-{mid}",
            **columns,
        )
        for mid, club in enumerate(("Harbor Seals", "Bayview Owls", "Cedar Bay"), IT)
    ]


_TRAM = board(7, "Port Ellery tram opens this winter", "Trams", {"Yes": (5, 40)})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sport", "boards", "called"),
    [
        ("icehockey_nhl", _of_one_league("PGA", sport_id=2), "NHL"),
        ("soccer_italy_serie_a", _of_one_league(None, sport_id=2), "Serie A"),
        ("americanfootball_ncaaf", _of_one_league(None, sport_id=2), "College Football"),
        (None, _of_one_league("PGA", "KXNHLWINS"), "NHL"),
        (None, _of_one_league("NHL", says="NHL "), "NHL"),
    ],
    ids=["its sport", "a line in it", "as letters", "its id at the venue", "its title"],
)
async def test_a_card_that_names_one_group_holds_only_that_group(sport, boards, called):
    """Three of four rows belong to one league and no other market can take their place."""
    before = (Sport(id=2, key=sport, name=sport),) if sport else ()
    built = (await _made(*boards, _TRAM, before=before)).built
    assert built.title == f"{called} long shots waking up"
    ids = [1, 2, 3]
    assert [row["market_id"] for row in built.rows] == [m["id"] for m in built.members] == ids
    assert (built.count_line, list(built.revision_ids), built.sections[0]["member_ids"]) == (
        "3 movers",
        ids,
        ids,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", ["US", "AWARDS", "LOL", "Pell Cup", "PGA"])
async def test_a_card_is_not_called_after_what_is_no_name_of_a_league(stored):
    """The app stores "US" for an election in any country, "AWARDS" for every award, and "PGA" for
    whatever has the word "Masters" in its title."""
    card = await long_shots(*_of_one_league(stored))
    assert card.built.title == "Long shots waking up"
    assert list(card.rows) == [1, 2, 94, 95]
    alone = await _made(*_of_one_league(stored), hopefuls()[0])
    assert alone.built.reasons == (("lopsided_group_unrepairable", "league", stored.lower()),)


def _about_one(*titles: str) -> list[Board]:
    return [
        board(mid, title, f"Pell {mid}", {"Yes": (5, 30 - mid)}, category="culture")
        for mid, title in enumerate(titles, IT)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("titles", "called"),
    [
        # fmt: off
        (
            (
                "Will Tom Quarry host the Pell Awards?",
                "Will Tom Quarry record a duet with Ada Quill?",
                "Will Tom Quarry be cast as Captain Halden?"), "Quarry"),
        (
            (
                "Will Dana Quarry visit Port Ellery?", "Will Dana Quarry open the Halden bridge?",
                "Will Dana Quarry host the Pell Awards?"), "Dana Quarry"),
        (
            (
                "Will Dana Quarry visit Port Ellery?", "Will Quarry open the Halden bridge?",
                "Will Tom Quarry host the Pell Awards?"), "Quarry"),
        (
            (
                "Will Dana Quarry visit Port Ellery?", "Will Dana Quarry open the Halden bridge?",
                "Will LaDana Quarry host the Pell Awards?"), "Quarry"),
        (
            (
                '"Harbor Lights" sells out on its first weekend',
                '"Harbor Lights" gets a second night', 'Will "Harbor Lights" win Best Film?'),
            "Harbor Lights"),
        (
            (
                "Pell Critics Award Nominations: Best Actor",
                "Pell Critics Award Nominations: Best Score",
                "Pell Critics Award Nominations: Best Play"), "Pell Critics Award Nominations"),
        (
            (
                "14th Assembly: Who will be its speaker?", "14th Assembly: Who will be its clerk?",
                "14th Assembly: Who will be its bell ringer?"), "14th Assembly"),
        # fmt: on
    ],
    ids=[
        "a namesake",
        "the person",
        "the person and a namesake",
        "a name that ends like the person's",
        "a film",
        "the words before a colon",
        "a colon and a sentence",
    ],
)
async def test_a_card_is_called_after_words_that_every_row_says(titles, called, monkeypatch):
    """The guard knows a famous person by the surname alone, and here it is the card's headline."""
    famous = {"dana quarry": ("Dana Quarry", ("Dana Quarry", "Quarry"))}
    monkeypatch.setattr(guard, "_CURATED_PERSONS", famous)
    not_cached = guard._load_entity_patterns.__wrapped__
    monkeypatch.setattr(guard, "_load_entity_patterns", not_cached)
    card = await _made(*_about_one(*titles), _TRAM)
    assert card.built.title == f"{called} long shots waking up"
    assert list(card.rows) == [1, 2, 3]
    assert all(called in row["name"] for row in card.rows.values())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    [
        # The card may not say these words. They are fine in a market's own title.
        '"The Door Opened"',
        '"Concert Venues"',
        '"Stale Bread"',
        # The guard leaves out the marks and stops after five words, so no row prints its name.
        "J.J. Orrery",
        "Port Ellery, D.C. ferry",
        "Port Ellery Old Harbor Jazz Festival",
        # A word and no name.
        'It is called "tariff" and',
    ],
)
async def test_a_card_that_can_be_called_after_nothing_loses_only_its_name(name):
    titles = [f"{name} {does}" for does in ("sells out", "moves indoors", "wins a prize")]
    card = await long_shots(*_about_one(*titles))
    assert card.built.title == "Long shots waking up"
    assert list(card.rows) == [1, 2, 94, 95]


@pytest.mark.asyncio
async def test_the_words_around_the_rows_say_what_the_rule_does():
    card = await long_shots(yes((6, 21)))
    assert card.built.footer == "At 12% or less a day ago, and up 6 points or more since."
    definition = load_candidate_definition()
    for words in (definition["subtitle"], definition["footer"]):
        assert "recent trading" not in words
    assert "12%" in definition["footer"] and "6 points" in definition["footer"]


# --- whatever the venues did ----------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("seed", [2, 7, 8, 15])
async def test_every_row_says_what_both_pages_printed(seed):
    """Whatever the venues did: a row is the page a day ago, the page now, and the points between."""
    rng = random.Random(f"long shots {seed}")
    boards = {mid: any_board(rng, mid, DAY) for mid in range(1, 21)}
    card = await long_shots(*boards.values(), max_card_rows=24)
    rows = [row for mid, row in card.rows.items() if mid in boards]
    assert rows
    for row in rows:
        it, answer = boards[row["market_id"]], row["outcome"]
        then, now = row["prior_percent"], (await page(it, NOW))[answer]
        assert then == (await page(it, NOW - DAY))[answer], row
        assert (row["rendered_percent"], row["delta_points"]) == (now, now - then), row
        assert then <= 12 and now >= 8 and now - then >= 6
