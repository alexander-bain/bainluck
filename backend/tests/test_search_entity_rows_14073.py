"""What Search asks of a market before it fills a free slot with it (#14073).

``_fill_search_page_by_entity`` adds markets about the thing a search names, after the page
is finished. A market that one of the page's own rules refuses must not use up the slot: the
next one gets it. The route tests in ``integration/test_search_recall_contract.py`` run the
whole search on a database; these ask the helper alone, so each rule answers for itself.
Every name here is invented.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.routes import events
from app.routes import search as route
from app.routes.events import _admit_search_future
from app.utils.cu_entity_search import (
    OPTION_WORD_MATCH,
    EntityHit,
    EntitySearch,
    offer_rows,
    rank_hits,
)
from app.utils.registered_futures_pairs import PRESIDENTIAL_RACE_2028 as PAIR
from tests.test_search_folds_the_same_question_8851 import _market

CLOSE = datetime.now(timezone.utc) + timedelta(days=400)  # open, whenever this runs
FIELD = (("Bo Reed", 0.4), ("Cy Lake", 0.3), ("Di Marsh", 0.2), ("Ed Moor", 0.1))


def market(mid, name, *, source="kalshi", legs=FIELD, **more):
    row = _market(mid, name, source, CLOSE, legs)
    row.market_type = None
    for key, value in more.items():
        setattr(row, key, value)
    return row


def _no_prices(rows, refused_prices):
    """Every price withheld for the rows named, none for the rest."""
    return {
        row.id: {o.id for o in row.outcomes} if row.id in refused_prices else set() for row in rows
    }


async def fill(
    monkeypatch,
    page,
    candidates,
    *,
    served=(),
    refused_prices=(),
    parents=(),
    loaded=None,
    seen=None,
    ids=False,
):
    """The page after the helper has been offered ``candidates``, best first."""
    hits = tuple(
        EntityHit(row.id, row.name, entity_id=1, provenance="title_entity_match")
        for row in candidates
    )

    async def offered(_db, _q, existing, *, page, rows_by_id, admit, settle=None):
        rows = await offer_rows(
            existing, loaded or candidates, hits, page=page, admit=admit, settle=settle
        )
        return rows, EntitySearch("found", hits, 1.0)

    withheld = _no_prices(candidates, refused_prices)
    monkeypatch.setattr(route, "fill_page", offered)
    monkeypatch.setattr(route, "_batch_search_withheld_prices", AsyncMock(return_value=withheld))
    monkeypatch.setattr(route, "_search_container_parent_ids", AsyncMock(return_value=set(parents)))
    seen = (set(), {}, []) if seen is None else seen
    for row in page:
        assert _admit_search_future(row, *seen)
    known: dict[int, set[int]] = {}
    filled = await route._fill_search_page_by_entity(
        None,
        "anything",
        ["anything"],
        page,
        rows_by_id=None,
        seen=seen,
        served_event_ids=set(served),
        withheld_by_market=known,
        withheld_shed=[],
        deadline=time.monotonic() + 5,
    )
    assert filled[: len(page)] == page, "what the page held comes back whole and first"
    assert {row.id for row in filled[len(page) :]} <= set(known), "the formatter needs these"
    return [row.id if ids else row.name for row in filled[len(page) :]]


def nine():
    return [market(100 + i, f"Harbor race {i} winner") for i in range(9)]


LADDER = {"group_id": "polymarket:77", "source": "polymarket"}
REFUSED = {
    "the winner of a game the page already shows": (
        [],
        market(1, "RIV vs. LAK", event_id=5, legs=(("Riverton", 0.6), ("Lakeside", 0.4))),
    ),
    "a card with no price to show": ([], market(1, "Next captain", legs=(("Bo Reed", None),))),
    "the ladder of a date the page shows": (
        [market(50, "Back before the final?", market_type="container_member", **LADDER)],
        market(1, "When is the Hawk back?", market_type="field", **LADDER),
    ),
    "a date of a ladder the page shows": (
        [market(50, "When is the Hawk back?", market_type="field", **LADDER)],
        market(1, "Back before the final?", market_type="container_member", **LADDER),
    ),
    "the other market of a reviewed pair": (
        [market(PAIR.alias.market_id, "Harbor mayor", external_id=PAIR.alias.external_id)],
        market(PAIR.canonical.market_id, "Next mayor of Harbor", source="polymarket"),
    ),
    "another rung of a ladder the page shows": (
        [market(50, "Harbor Open: Points O/U 20.5")],
        market(1, "Harbor Open: Points O/U 22.5"),
    ),
}


@pytest.mark.parametrize("shown,refused", REFUSED.values(), ids=REFUSED)
async def test_a_refused_market_does_not_use_up_the_slot(monkeypatch, shown, refused):
    page = [*shown, *nine()][:9]
    wanted = market(2, "Next harbor master")
    assert await fill(monkeypatch, page, [refused, wanted], served={5}) == ["Next harbor master"]


async def test_a_market_whose_every_price_is_refused_is_left_out(monkeypatch):
    refused, kept = market(1, "Next captain"), market(2, "Next harbor master")
    added = await fill(monkeypatch, nine()[:5], [refused, kept], refused_prices={1})
    assert added == ["Next harbor master"]


# --- slot ten: a row sent away late gives its slot to the next (review of #16764) ------------


@pytest.mark.parametrize("why", ["prices", "parent"])
@pytest.mark.parametrize("returned", ["ranked", "reversed"])
async def test_the_next_tied_market_takes_the_slot_of_one_sent_away_late(
    monkeypatch, why, returned
):
    """Nine rows, two candidates, the first refused only once seated. It left slot ten empty."""
    refused, kept = market(1, "Next captain"), market(2, "Next harbor master")
    late = {"refused_prices": {1}} if why == "prices" else {"parents": {1}}
    loaded = [refused, kept] if returned == "ranked" else [kept, refused]

    added = await fill(monkeypatch, nine(), [refused, kept], loaded=loaded, **late)

    assert added == ["Next harbor master"]


async def test_every_candidate_sent_away_leaves_the_nine_as_they_were(monkeypatch):
    refused = [market(1, "Next captain"), market(2, "Next harbor master")]
    assert await fill(monkeypatch, nine(), refused, refused_prices={1, 2}) == []


async def test_several_slots_are_refilled_in_rank_order(monkeypatch):
    rows = [market(n, f"Harbor cup {n} winner") for n in (1, 2, 3, 4, 5)]
    added = await fill(monkeypatch, nine()[:7], rows, refused_prices={1, 3})
    assert added == ["Harbor cup 2 winner", "Harbor cup 4 winner", "Harbor cup 5 winner"]


async def test_a_row_sent_away_late_leaves_no_trace_for_its_replacement(monkeypatch):
    """Two venues' copies of one question. The first has no price; the second may be shown.

    Admitting the first recorded its question, and that record would turn the second away
    as a repeat. With the record taken back, the second is the row for that question.
    """
    first = market(1, "Next harbor master", source="kalshi")
    second = market(2, "Next harbor master", source="polymarket")
    assert await fill(monkeypatch, nine(), [first, second]) == ["Next harbor master"]

    added = await fill(monkeypatch, nine(), [first, second], refused_prices={1})

    assert added == ["Next harbor master"], "the second venue's copy takes the slot"


async def test_a_card_with_no_price_to_show_never_costs_a_late_check(monkeypatch):
    """It is turned away before it is seated: no price read, no round of its own."""
    empty = market(1, "Next captain", legs=(("Bo Reed", None),))
    kept = market(2, "Next harbor master")

    assert await fill(monkeypatch, nine(), [empty, kept]) == ["Next harbor master"]

    asked = [call.args[1] for call in route._batch_search_withheld_prices.await_args_list]
    assert [[row.id for row in rows] for rows in asked] == [[2]]


async def test_what_the_page_remembers_is_what_it_shows(monkeypatch):
    """Three rounds, two of them with a row sent away. The record the rest of the route
    reads is the one a page of exactly these rows would have left: no row sent away is
    in it, and every row kept is."""
    rows = [market(n, f"Harbor cup {n} winner") for n in (1, 2, 3, 4)]
    page = nine()[:8]
    seen: tuple[set, dict, list] = (set(), {}, [])

    added = await fill(monkeypatch, page, rows, refused_prices={1, 3}, seen=seen)

    assert added == ["Harbor cup 2 winner", "Harbor cup 4 winner"]
    fresh: tuple[set, dict, list] = (set(), {}, [])
    for row in [*page, rows[1], rows[3]]:
        assert _admit_search_future(row, *fresh)
    assert seen == fresh
    assert not _admit_search_future(market(9, "Harbor cup 2 winner", source="polymarket"), *seen)


async def test_a_later_round_takes_back_only_its_own_rows(monkeypatch):
    """A round that sends a row away goes back to where the round before it ended, not to
    the page as it was found: the row that earlier round kept is still remembered."""
    rows = [market(n, f"Harbor cup {n} winner") for n in (1, 2, 3, 4, 5)]
    page = nine()[:7]
    seen: tuple[set, dict, list] = (set(), {}, [])

    added = await fill(monkeypatch, page, rows, refused_prices={2, 4}, seen=seen)

    assert added == ["Harbor cup 1 winner", "Harbor cup 3 winner", "Harbor cup 5 winner"]
    fresh: tuple[set, dict, list] = (set(), {}, [])
    for row in [*page, rows[0], rows[2], rows[4]]:
        assert _admit_search_future(row, *fresh)
    assert seen == fresh
    assert not _admit_search_future(market(9, "Harbor cup 1 winner", source="polymarket"), *seen)


def _mayor_pair():
    first = market(PAIR.alias.market_id, "Harbor mayor", external_id=PAIR.alias.external_id)
    second = market(PAIR.canonical.market_id, "Next mayor of Harbor", source="polymarket")
    return first, second


async def test_the_other_market_of_a_pair_may_take_the_slot_of_one_sent_away(monkeypatch):
    """Its pair is not on the page after all, so nothing stands in its way."""
    first, second = _mayor_pair()
    assert await fill(monkeypatch, nine(), [first, second]) == ["Harbor mayor"]
    assert await fill(monkeypatch, nine(), [first, second], refused_prices={first.id}) == [
        "Next mayor of Harbor"
    ]


async def test_a_row_kept_in_an_earlier_round_still_stands_in_the_way_of_its_pair(monkeypatch):
    """A later round that sends a row away must not forget the rows before it."""
    first, second = _mayor_pair()
    rows = [
        market(1, "Next captain"),
        first,
        market(2, "Next harbor master"),
        market(3, "Next pilot"),
        second,
        market(4, "Next keeper"),
    ]
    added = await fill(monkeypatch, nine()[:7], rows, refused_prices={1, 3})
    assert added == ["Harbor mayor", "Next harbor master", "Next keeper"]


async def test_a_second_row_sent_away_does_not_unseat_the_rows_of_the_round_before(monkeypatch):
    """Two rounds each send a row away. What the first round kept is still shown after the second."""
    first, second = _mayor_pair()
    rows = [
        first,
        market(1, "Next captain"),
        market(2, "Next harbor master"),
        market(3, "Next pilot"),
        second,
        market(4, "Next keeper"),
    ]
    added = await fill(monkeypatch, nine()[:6], rows, refused_prices={1, 3})
    assert added == ["Harbor mayor", "Next harbor master", "Next keeper"]


# --- two or three slots free: a row is asked again once the one before it is sent away ------
#
# With one slot free the counterpart of a pair is read only after its first market has been
# sent away. With two, it was read while that market was still provisionally seated, turned
# down for it, and never asked again (review of #16764).

FREE = pytest.mark.parametrize("free", [1, 2, 3])
TRAILING = pytest.mark.parametrize("trailing", [False, True], ids=["pair alone", "then a third"])


def _pair_then(trailing: bool):
    first, second = _mayor_pair()
    rows = [first, second, *([market(3, "Next pilot")] if trailing else [])]
    expected = ["Next mayor of Harbor", *(["Next pilot"] if trailing else [])]
    return first, rows, expected


@FREE
@TRAILING
@pytest.mark.parametrize("returned", ["ranked", "reversed"])
async def test_the_counterpart_of_a_pair_is_asked_again_once_its_first_market_is_sent_away(
    monkeypatch, free, trailing, returned
):
    first, rows, expected = _pair_then(trailing)
    loaded = rows if returned == "ranked" else rows[::-1]
    page = nine()[: 10 - free]

    added = await fill(monkeypatch, page, rows, refused_prices={first.id}, loaded=loaded)

    assert added == expected[:free]


@FREE
@TRAILING
async def test_the_same_for_a_pair_the_words_find(monkeypatch, free, trailing):
    first, rows, expected = _pair_then(trailing)
    worded = [
        EntityHit(row.id, row.name, 0, OPTION_WORD_MATCH, volume=9 - place)
        for place, row in enumerate(rows)
    ]
    page = nine()[: 10 - free]
    assert (await both_reads(monkeypatch, page, [], worded, made=rows))[0] == [
        "Harbor mayor",
        *expected[1:],
    ][:free], "nothing sent away: the first market stands for the pair"

    added, _asked = await both_reads(
        monkeypatch, page, [], worded, made=rows, refused_prices={first.id}
    )

    assert added == expected[:free]


@FREE
@TRAILING
async def test_a_pair_sent_away_as_a_container_parent_frees_its_counterpart_too(
    monkeypatch, free, trailing
):
    first, rows, expected = _pair_then(trailing)
    added = await fill(monkeypatch, nine()[: 10 - free], rows, parents={first.id})
    assert added == expected[:free]


async def test_a_row_let_in_beside_one_sent_away_gives_way_to_the_row_it_jumped(monkeypatch):
    """Rank order, not arrival order. The first market of a pair is sent away; its
    counterpart ranks second; the third row is another venue's copy of the counterpart's
    market. Beside the first market the third was let in and the counterpart was not.
    With the first gone, the counterpart is asked first and the third is the repeat."""
    first, second = _mayor_pair()
    copy = market(3, "Next mayor of Harbor", source="kalshi")
    last = market(4, "Next pilot")
    page = nine()[:7]
    alone = await fill(monkeypatch, page, [second, copy, last], ids=True)
    assert alone == [second.id, 4], "precondition: the copy is a repeat of the counterpart"

    added = await fill(
        monkeypatch, page, [first, second, copy, last], refused_prices={first.id}, ids=True
    )

    assert added == [second.id, 4]


async def test_the_rows_before_the_one_sent_away_stand_and_are_not_read_again(monkeypatch):
    rows = [market(n, f"Harbor cup {n} winner") for n in (1, 2, 3, 4)]

    added = await fill(monkeypatch, nine()[:7], rows, refused_prices={3})

    assert added == ["Harbor cup 1 winner", "Harbor cup 2 winner", "Harbor cup 4 winner"]
    read = [
        [row.id for row in call.args[1]]
        for call in route._batch_search_withheld_prices.await_args_list
    ]
    assert read == [[1, 2, 3], [4]], "one more round for the row sent away, and no row read twice"


async def test_a_row_asked_again_is_not_read_again(monkeypatch):
    """The first of three is sent away: the two behind it are offered a second time, and
    their prices and parents were already read."""
    rows = [market(n, f"Harbor cup {n} winner") for n in (1, 2, 3)]

    added = await fill(monkeypatch, nine()[:7], rows, refused_prices={1})

    assert added == ["Harbor cup 2 winner", "Harbor cup 3 winner"]
    prices = route._batch_search_withheld_prices.await_args_list
    parents = route._search_container_parent_ids.await_args_list
    assert [[row.id for row in call.args[1]] for call in prices] == [[1, 2, 3]]
    assert [[row.id for row in call.args[1]] for call in parents] == [[1, 2, 3]]


async def test_what_the_page_remembers_after_a_counterpart_is_asked_again(monkeypatch):
    first, rows, _expected = _pair_then(True)
    page = nine()[:8]
    seen: tuple[set, dict, list] = (set(), {}, [])

    added = await fill(monkeypatch, page, rows, refused_prices={first.id}, seen=seen)

    assert added == ["Next mayor of Harbor", "Next pilot"]
    fresh: tuple[set, dict, list] = (set(), {}, [])
    for row in [*page, rows[1], rows[2]]:
        assert _admit_search_future(row, *fresh)
    assert seen == fresh


@pytest.mark.parametrize("why", ["prices", "parent"])
async def test_the_next_market_found_by_words_takes_the_slot_too(monkeypatch, why):
    late = {"refused_prices": {41}} if why == "prices" else {"parents": {41}}
    worded = [
        EntityHit(41, HOOPS, 0, OPTION_WORD_MATCH, volume=9),
        EntityHit(42, "NCAA Tournament 2030: top seeds", 0, OPTION_WORD_MATCH, volume=1),
    ]

    added, _asked = await both_reads(monkeypatch, nine(), [], worded, **late)

    assert added == ["NCAA Tournament 2030: top seeds"]


async def test_the_words_are_still_read_when_the_tied_market_was_sent_away(monkeypatch):
    """The tied lookup filled slot ten and lost it again. The words were never asked."""
    tied = [market(2, "Marlow regular season wins")]

    added, asked = await both_reads(monkeypatch, nine(), tied, by_words(HOOPS), refused_prices={2})

    assert added == [HOOPS] and asked == ["marlow march madness"]


async def test_out_of_time_no_next_row_is_offered(monkeypatch):
    """The late checks used what was left. The slot stays empty; the nine stay."""
    refused, kept = market(1, "Next captain"), market(2, "Next harbor master")

    async def slow_parents(_db, rows, _deadline):
        await asyncio.sleep(0.08)
        return {1}

    hits = tuple(EntityHit(r.id, r.name, 1, "title_entity_match") for r in (refused, kept))

    async def offered(_db, _q, existing, *, page, rows_by_id, admit, settle=None):
        rows = await offer_rows(
            existing, [refused, kept], hits, page=page, admit=admit, settle=settle
        )
        return rows, EntitySearch("found", hits, 1.0)

    monkeypatch.setattr(route, "fill_page", offered)
    monkeypatch.setattr(route, "_batch_search_withheld_prices", AsyncMock(return_value={}))
    monkeypatch.setattr(route, "_search_withheld_price_ids", AsyncMock(return_value=set()))
    monkeypatch.setattr(route, "_search_container_parent_ids", slow_parents)
    page = nine()
    seen: tuple[set, dict, list] = (set(), {}, [])
    for row in page:
        assert _admit_search_future(row, *seen)

    filled = await route._fill_search_page_by_entity(
        None,
        "anything",
        ["anything"],
        page,
        rows_by_id=None,
        seen=seen,
        served_event_ids=set(),
        withheld_by_market={},
        withheld_shed=[],
        deadline=time.monotonic() + 0.04,
    )

    assert filled == page


async def test_a_pair_the_page_already_holds_does_not_stop_the_rest(monkeypatch):
    """A headline step can leave a ladder beside its date. That is not this row's doing."""
    page = [
        market(50, "When is the Hawk back?", market_type="field", **LADDER),
        market(51, "Back before the final?", market_type="container_member", **LADDER),
    ]
    assert await fill(monkeypatch, page, [market(2, "Next harbor master")]) == [
        "Next harbor master"
    ]


async def test_two_added_markets_are_judged_against_each_other(monkeypatch):
    ladder = market(1, "When is the Hawk back?", market_type="field", **LADDER)
    date = market(2, "Back before the final?", market_type="container_member", **LADDER)
    copy = market(3, "When is the Hawk back?")
    assert await fill(monkeypatch, [], [ladder, date, copy]) == ["When is the Hawk back?"]


async def test_a_full_page_and_a_late_search_are_left_alone(monkeypatch):
    full = [market(100 + i, f"Harbor race {i} winner") for i in range(10)]
    assert await fill(monkeypatch, full, [market(2, "Next harbor master")]) == []
    monkeypatch.setattr(route, "fill_page", AsyncMock(side_effect=AssertionError("it read")))
    page = nine()
    late = await route._fill_search_page_by_entity(
        None,
        "anything",
        ["anything"],
        page,
        rows_by_id=None,
        seen=(set(), {}, []),
        served_event_ids=set(),
        withheld_by_market={},
        withheld_shed=[],
        deadline=time.monotonic() - 1,
    )
    assert late is page


# --- a nickname and an option's words: the second read ---------------------------------------

HOOPS = "Men's 2030 College Basketball Champion"
WEEK = "College Basketball (M): Top 5 Ranked Teams on Jan 11 AP Poll"


def by_words(*titles):
    return [EntityHit(40 + i, t, 0, OPTION_WORD_MATCH, volume=i) for i, t in enumerate(titles)]


async def both_reads(
    monkeypatch,
    page,
    tied,
    worded,
    *,
    terms="marlow march madness",
    ties_take=0.0,
    refused_prices=(),
    parents=(),
    made=(),
):
    """The page after the tied markets and then the ones found by words were offered.

    ``made`` are rows to use as they are for the markets the words find; the rest are
    plain rows built from each hit's title.
    """
    rows = {row.id: row for row in made}
    rows = {
        hit.market_id: rows.get(hit.market_id) or market(hit.market_id, hit.title) for hit in worded
    }
    asked: list[str] = []

    async def words(_db, typed, _deadline):
        asked.append(" ".join(typed))
        return list(worded), "read"

    async def loaded(_db, q, existing, hits, *, page, rows_by_id, admit, settle=None):
        ranked = rank_hits(q, hits)
        return await offer_rows(
            existing, rows.values(), ranked, page=page, admit=admit, settle=settle
        )

    monkeypatch.setattr(route, "_topic_word_hits", words)
    monkeypatch.setattr(route, "fill_page_by_words", loaded)
    hits = tuple(EntityHit(row.id, row.name, 1, "title_entity_match") for row in tied)

    async def offered(_db, _q, existing, *, page, rows_by_id, admit, settle=None):
        await asyncio.sleep(ties_take)
        out = await offer_rows(existing, tied, hits, page=page, admit=admit, settle=settle)
        return out, EntitySearch("found", hits, 1.0)

    withheld = _no_prices([*tied, *rows.values()], refused_prices)
    monkeypatch.setattr(route, "fill_page", offered)
    monkeypatch.setattr(route, "_batch_search_withheld_prices", AsyncMock(return_value=withheld))
    monkeypatch.setattr(route, "_search_withheld_price_ids", AsyncMock(return_value=set()))
    monkeypatch.setattr(route, "_search_container_parent_ids", AsyncMock(return_value=set(parents)))
    seen: tuple[set, dict, list] = (set(), {}, [])
    for row in page:
        assert _admit_search_future(row, *seen)
    filled = await route._fill_search_page_by_entity(
        None,
        terms,
        terms.split(),
        page,
        rows_by_id=None,
        seen=seen,
        served_event_ids=set(),
        withheld_by_market={},
        withheld_shed=[],
        deadline=time.monotonic() + (0.05 if ties_take else 5),
    )
    assert filled[: len(page)] == page
    return [row.name for row in filled[len(page) :]], asked


async def test_markets_found_by_words_come_after_the_tied_ones(monkeypatch):
    tied = [market(2, "Marlow regular season wins")]
    added, asked = await both_reads(monkeypatch, [], tied, by_words(WEEK, HOOPS))
    assert added == ["Marlow regular season wins", HOOPS, WEEK]
    assert asked == ["marlow march madness"], "the words the route split, not the raw text"


async def test_the_words_are_not_read_for_a_page_the_ties_filled(monkeypatch):
    tied = [market(2, "Marlow regular season wins")]
    added, asked = await both_reads(monkeypatch, nine(), tied, by_words(HOOPS))
    assert added == ["Marlow regular season wins"] and asked == []


async def test_the_words_take_only_the_slots_the_page_has_left(monkeypatch):
    worded = by_words(HOOPS, "NCAA Tournament 2030: top seeds", WEEK)
    added, _asked = await both_reads(monkeypatch, nine(), [], worded)
    assert added == [HOOPS], "nine shown and one free slot: ten, never more"


async def test_the_words_are_not_read_once_the_time_is_up(monkeypatch):
    """The tied read used what was left of the request: nobody is seated, no more is asked."""
    tied = [market(2, "Marlow regular season wins")]
    added, asked = await both_reads(monkeypatch, [], tied, by_words(HOOPS), ties_take=0.08)
    assert added == [] and asked == []


async def test_a_market_both_reads_found_is_listed_once(monkeypatch):
    tied = [market(41, HOOPS)]
    added, _asked = await both_reads(monkeypatch, [], tied, by_words(WEEK, HOOPS))
    assert added == [HOOPS, WEEK]


async def test_what_the_page_refuses_is_refused_of_a_market_found_by_words(monkeypatch):
    shown = [market(50, "Harbor Open: Points O/U 20.5")]
    rung = by_words("Harbor Open: Points O/U 22.5", HOOPS)
    added, _asked = await both_reads(monkeypatch, shown, [], rung)
    assert added == [HOOPS]


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Savepoint:
    def __init__(self, log):
        self._log = log

    async def commit(self):
        self._log.append("release")

    async def rollback(self):
        self._log.append("rollback")


class QueryCanceledError(Exception):
    """Named like asyncpg's, which the route recognises by name."""


class _DB:
    def __init__(self, fails=None):
        self.fails = fails
        self.log: list[str] = []

    async def begin_nested(self):
        self.log.append("begin")
        return _Savepoint(self.log)

    async def execute(self, stmt):
        self.log.append("read")
        if self.fails:
            raise self.fails
        row = MagicMock(external_id=None, market_tier=None, volume=None)
        row.id, row.name = 7, HOOPS
        return _Rows([row])


@pytest.fixture
def bounds(monkeypatch):
    calls: list = []

    async def armed(db, deadline=None, bound_ms=None):
        calls.append(bound_ms)

    monkeypatch.setattr(events, "_apply_search_statement_timeout", armed)
    return calls


async def test_a_search_with_no_nickname_sends_no_statement(bounds):
    db = _DB()
    for typed in ("marlow", "march madness", "marlow rovers", "final four"):
        assert await route._topic_word_hits(db, typed.split(), time.monotonic() + 5) == (
            [],
            "absent",
        )
    assert db.log == [] and bounds == []


async def test_the_read_by_words_runs_under_the_option_reads_bound(bounds):
    db = _DB()
    hits, state = await route._topic_word_hits(db, ["marlow", "march", "madness"], None)
    assert state == "read" and db.log == ["begin", "read", "release"]
    assert bounds == [events._SEARCH_OUTCOME_ARM_TIMEOUT_MS, None], "armed, then put back"
    assert [(h.market_id, h.title, h.provenance, h.volume) for h in hits] == [
        (7, HOOPS, OPTION_WORD_MATCH, 0.0)
    ]


async def test_a_read_by_words_over_its_bound_costs_only_itself(bounds, caplog):
    db = _DB(fails=QueryCanceledError("canceling statement due to statement timeout"))
    with caplog.at_level("WARNING"):
        got = await route._topic_word_hits(db, ["marlow", "march", "madness"], None)
    assert got == ([], "budget_exceeded")
    assert db.log == ["begin", "read", "rollback"] and bounds[-1] is None
    said = [r.getMessage() for r in caplog.records if "search_partial_part" in r.getMessage()]
    assert len(said) == 1 and "part=futures_topic_words reason=budget_exceeded" in said[0]
    assert "marlow" not in " ".join(said)


async def test_with_no_time_left_the_words_are_not_read(monkeypatch, bounds):
    monkeypatch.setattr(events, "_search_outcome_arm_bound_ms", lambda deadline: None)
    db = _DB()
    assert await route._topic_word_hits(db, ["marlow", "march", "madness"], None) == ([], "shed")
    assert db.log == [] and bounds == []


async def test_the_dropdown_reads_the_words_under_the_dropdowns_bound(bounds, caplog):
    typed = ["marlow", "march", "madness"]
    db = _DB()
    _hits, state = await route._topic_word_hits(db, typed, None, endpoint="typeahead")
    assert state == "read" and bounds == [events._TYPEAHEAD_OUTCOME_ARM_TIMEOUT_MS, None]
    assert events._TYPEAHEAD_OUTCOME_ARM_TIMEOUT_MS != events._SEARCH_OUTCOME_ARM_TIMEOUT_MS
    # Under the stage floor a statement would only be started to be cancelled.
    db, soon = _DB(), time.monotonic() + (events._SEARCH_MIN_STAGE_TIMEOUT_MS - 500) / 1000
    with caplog.at_level("WARNING"):
        got = await route._topic_word_hits(db, typed, soon, endpoint="typeahead")
    assert got == ([], "shed") and db.log == []
    assert "endpoint=typeahead part=futures_topic_words reason=shed" in caplog.text


async def test_a_real_error_in_the_read_by_words_is_not_swallowed(bounds):
    db = _DB(fails=RuntimeError("not a timeout"))
    with pytest.raises(RuntimeError):
        await route._topic_word_hits(db, ["marlow", "march", "madness"], None)
    assert db.log == ["begin", "read", "rollback"] and bounds[-1] is None


@pytest.mark.parametrize(
    "typed, first, last",
    [
        ("marlow march madness", HOOPS, WEEK),
        ("marlow big dance", HOOPS, WEEK),
        ("marlow final four", "NCAA Tournament 2030: Team to advance to the Final Four", WEEK),
    ],
)
def test_the_tournaments_own_boards_lead_and_one_days_slice_is_last(typed, first, last):
    titles = (
        WEEK,
        "College Basketball Men's ACC Championship",
        "NCAA Tournament 2030: top seeds",
        "NCAA Tournament 2030: Team to advance to the Final Four",
        HOOPS,
    )
    ranked = [hit.title for hit in rank_hits(typed, by_words(*titles))]
    assert (ranked[0], ranked[-1]) == (first, last), ranked


def test_a_week_asked_for_by_its_month_is_not_put_last():
    acc = "College Basketball Men's ACC Championship"
    hits = [
        EntityHit(1, acc, 0, OPTION_WORD_MATCH),
        EntityHit(2, WEEK, 0, OPTION_WORD_MATCH, volume=9),
    ]
    assert [hit.market_id for hit in rank_hits("marlow march madness", hits)] == [1, 2]
    assert [hit.market_id for hit in rank_hits("marlow march madness jan 11", hits)] == [2, 1]
    # "march" in the nickname is not the month of "on Mar 1".
    spring = EntityHit(2, WEEK.replace("Jan 11", "Mar 1"), 0, OPTION_WORD_MATCH, volume=9)
    assert [h.market_id for h in rank_hits("marlow march madness", [hits[0], spring])] == [1, 2]


def test_a_search_that_names_no_topic_is_ordered_as_it_was():
    """Volume decides, as before: the week has the least of it and is still not last by rule."""
    hits = by_words(HOOPS, WEEK)
    assert [hit.title for hit in rank_hits("marlow", hits)] == [WEEK, HOOPS]
    assert [hit.title for hit in rank_hits("marlow college basketball", hits)] == [WEEK, HOOPS]


def test_a_tied_market_is_never_outranked_by_one_found_by_words():
    tied = EntityHit(1, WEEK, 9, "option_entity_match")
    worded = EntityHit(2, HOOPS, 0, OPTION_WORD_MATCH, volume=1e9)
    assert [hit.market_id for hit in rank_hits("marlow march madness", [worded, tied])] == [1, 2]


def _sql(clause) -> str:
    from sqlalchemy.dialects import postgresql

    return str(clause.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def test_the_split_arms_for_typed_words_test_a_title_as_they_always_did():
    """The nickname arms test a title by whole words. The older arms, for the words a reader
    typed (`dodgers world series`), keep the name match they had: the same statement as before."""
    typed = events._apply_search_synonyms(
        events.expand_search_terms(["dodgers", "world", "series"])
    )
    plain = [_sql(arm) for arm in events._split_futures_arms(typed)]
    named = events._split_futures_arms(typed, name_term=events._futures_name_match_term)
    assert plain == [_sql(arm) for arm in named] and len(plain) == 4
    assert all("websearch_to_tsquery" in arm for arm in plain)
    nickname = [
        _sql(arm) for arm in events._topic_split_futures_arms(["dodgers", "world", "series"])
    ]
    assert nickname and not any("websearch_to_tsquery" in arm for arm in nickname)
