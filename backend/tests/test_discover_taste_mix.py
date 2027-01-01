"""Discover's first page: taste order, and at most two politics cards in each half of it.

Every name and market here is invented. The 40-card deck below is the one the before and
after table in the pull request is made from (``print_before_and_after`` prints it).

What can vary, and where each case is tested:

* how many other cards there are: plenty on page one, some only below it, too few in the
  whole deck, none at all, or only ones that may not sit in the first ten
* which half of page one the politics cards are in: seats 1 to 10, seats 11 to 20, or both
* who is on the page: pinned cards, games that lead, finished games, ordinary and marquee
  live games, a game whose fields disagree, standing round-ups, grouped cards
* whether the grouped-card mix already composed the opening, and whether it kept its limit
* which page is served: the plain one, or the one with grouped cards that the website and
  the iPhone app load, built ahead of time or on the request
* what yesterday's page held, and whether the reader is new
* a broken card, an error, and the off switch
"""

from __future__ import annotations

import ast
import copy
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.routes import feed as feed_mod
from app.utils import discover_taste_mix as mix
from app.utils.discover_daily_rotation import (
    MAX_GROUPINGS_IN_FIRST_20,
    daily_rotation_card_key,
    is_grouping_card,
)
from app.utils.discover_opening_edition import compose_opening_edition
from app.utils.discover_taste_mix import (
    DISCOVER_TASTE_MIX_ENV,
    ENTITY_CAP,
    OPENING_POLITICS_CAP,
    PAGE_SEATS,
    SECOND_HALF_POLITICS_CAP,
    apply_discover_taste_mix,
    card_subjects,
    card_topic,
    card_worth,
    is_politics_card,
)

BACKEND = Path(__file__).resolve().parents[1]
NOW = datetime(2025, 11, 15, 18, 0, tzinfo=timezone.utc)
TEN = 10
_ids = iter(range(70_000, 90_000))


def _when(hours: float) -> str:
    return (NOW + timedelta(hours=hours)).isoformat()


def single(title, category, score=70.0, *, move=None, chance=0.5, **data) -> dict:
    return {
        "type": "futures",
        "score": score,
        "_rank_score": float(score),
        "headline": "Yes is up 3 points since yesterday",
        "reason": None,
        "context_summary": None,
        "data": {
            "id": next(_ids),
            "name": title,
            "llm_sport_category": category,
            "status": "open",
            "source_count": 2,
            "top_outcomes": [{"name": "Yes", "probability": chance, "movement": move}],
            **data,
        },
    }


def game(home, away, score=80.0, *, status="scheduled", starts=5.0, **data) -> dict:
    return {
        "type": "event",
        "score": score,
        "_rank_score": float(score),
        "headline": None,
        "reason": "Game",
        "data": {
            "id": next(_ids),
            "home_team": home,
            "away_team": away,
            "sport": "basketball_nba",
            "status": status,
            "commence_time": _when(starts),
            "event_tags": [],
            **data,
        },
    }


def group(
    title, category, score=80.0, *, kind="theme", move=None, members=None, **data
) -> dict:
    ident = next(_ids)
    children = (
        members
        if members is not None
        else [
            single(f"{title}, part {n}", category, score, move=move) for n in (1, 2, 3)
        ]
    )
    return {
        "type": "bundle",
        "score": score,
        "_rank_score": float(score),
        "headline": title,
        "reason": f"{title}: up 3 points since yesterday",
        "data": {
            "id": f"{kind}:{ident}",
            "title": title,
            "kind": kind,
            "items": children,
            **data,
        },
    }


def politics(n: int, score: float = 90.0) -> dict:
    return single(
        f"Will the {_PLACES[n % len(_PLACES)]} council seat change hands?",
        "politics",
        score,
    )


_PLACES = (
    "Marrowick", "Tarn Valley", "Selwick", "Port Ellery", "Dunmore Bay", "Kestrel Hill",
    "Ashby Cross", "Low Fenwick", "Orrin Head", "Wexcombe", "Thistle Down", "Harrow Gate",
    "Pellan", "Quenby", "Rusk Island", "Stavely", "Umber Falls", "Vantry", "Yarrow Mill",
    "Zennor Point", "Calder Rise", "Brindle Cove",
)  # fmt: skip
_ACTS = (
    "Lumen Hart", "Odette Quill", "Silas Wren", "Juniper Vale", "Corin Ashe", "Maren Sol",
    "Tobin Lark", "Vesper Lane", "Wilder Finch", "Isolde Rey", "Bram Tully", "Nell Harrow",
    "Percy Dune", "Ottilie Frost", "Rafe Winslow", "Saffron Bly", "Linus Gale", "Dorothea Pike",
    "Hollis Crane", "Mabel Strand", "Jasper Knoll", "Edda Voss",
)  # fmt: skip


def culture(n: int, score: float = 70.0, **kw) -> dict:
    return single(
        f"Will {_ACTS[n % len(_ACTS)]} release a new album?",
        "entertainment",
        score,
        **kw,
    )


def politics_heavy_deck() -> list[dict]:
    """Forty cards in the order a news-heavy day leaves them: five politics in the ten."""
    return [
        single("Who wins the Marrowick presidential election?", "politics", 97),
        group("Tarn Valley Conflict", "geopolitics", 96),
        single("Harbor League championship winner", "basketball", 95),
        single("Will the Selwick ceasefire hold through the month?", "geopolitics", 94),
        single("Quillmark FX ARR above 4.1 billion this quarter?", "business", 93),
        single("Will Prime Minister Ida Thorne resign this year?", "politics", 92),
        group("Lantern Awards: the four biggest prizes", "entertainment", 91),
        single("Will the Dunmore Bay senate pass the border treaty?", "politics", 90),
        single("Brackwater EBITDA margin above 12% in the quarter?", "business", 89),
        single("Who wins the Coral Coast Open?", "golf", 88),
        # seats 11 to 20
        single("Will Ashby Cross leave the trade pact?", "geopolitics", 87),
        group("Talking robots: which lab ships first", "tech", 86),
        single("Will Orrin Head hold a snap election?", "politics", 85),
        game("Harbor Gulls", "Copper City Foxes", 84, starts=4),
        single(
            "Will Lumen Hart headline the Lantern Fields festival?",
            "music",
            83,
            move=0.09,
        ),
        single("Will the Wexcombe governor be recalled?", "politics", 82),
        single("Will it snow in Port Ellery on Christmas Day?", "weather", 81),
        game("Slate River Owls", "Juniper Kings", 80, status="completed", starts=-15),
        single(
            "Will Pollux Labs fly its moon drone by spring?", "science", 79, move=0.05
        ),
        single("Will Kestrel Hill redraw its districts?", "politics", 78),
        # below page one
        single("Best Picture at the Lantern Awards", "entertainment", 77),
        single("Will the Pellan parliament be dissolved?", "politics", 76),
        group(
            "Odette Quill and Silas Wren: who charts higher",
            "music",
            75,
            kind="comparison",
        ),
        single(
            "Most valuable player in the Harbor League", "basketball", 74, move=0.06
        ),
        single("Will Stavely rejoin the customs union?", "geopolitics", 73),
        culture(3, 72),
        single("Will the Umber Falls mayor run again?", "politics", 71),
        single("Will the Vantry rover reach the crater rim?", "science", 70),
        culture(4, 69),
        single("Will Yarrow Mill host the peace summit?", "geopolitics", 68),
        single("Who wins the Northlight marathon?", "athletics", 67),
        culture(5, 66),
        single("Will Zennor Point join the alliance?", "geopolitics", 65),
        single("Will a dragon-boat crew set a harbor record?", "odd", 64),
        culture(6, 63),
        single("Will Calder Rise lower its voting age?", "politics", 62),
        culture(7, 61),
        single("Will Thistle Down build the sea wall?", "politics", 60),
        culture(8, 59),
        single("Will Brindle Cove vote on a new flag?", "politics", 58),
    ]


def run(deck, **kw):
    return apply_discover_taste_mix(deck, now=NOW, environ={}, **kw)


def politics_in(cards) -> int:
    return sum(is_politics_card(c) for c in cards)


def longest_politics_run(cards) -> int:
    best = run_length = 0
    for card in cards:
        run_length = run_length + 1 if is_politics_card(card) else 0
        best = max(best, run_length)
    return best


def same_cards(before, after) -> bool:
    return sorted(map(id, before)) == sorted(map(id, after))


def name(card) -> str:
    return mix._title(card)


def print_before_and_after() -> (
    None
):  # pragma: no cover - used to write the pull request
    deck = politics_heavy_deck()
    after, meta = run(deck)
    for seat, (old, new) in enumerate(zip(deck[:PAGE_SEATS], after), start=1):
        print(
            f"| {seat} | {name(old)} ({card_topic(old)}) | {name(new)} ({card_topic(new)}) |"
        )
    print(meta)


# --- the deck in the pull request -------------------------------------------------------


def test_a_news_heavy_page_goes_from_five_politics_cards_in_the_ten_to_two():
    deck = politics_heavy_deck()
    assert len(deck) == 40 and politics_in(deck[:TEN]) == 5
    after, meta = run(deck)
    assert same_cards(deck, after)
    assert politics_in(after[:TEN]) == OPENING_POLITICS_CAP
    assert meta["politics_in_first_ten_before"] == 5
    assert meta["politics_in_first_ten_after"] == 2
    topics = {card_topic(c) for c in after[:TEN]}
    assert {"sports", "entertainment", "tech_business"} <= topics
    # The night's game, the big mover and a comparison are all in the first ten now.
    early = [name(c) for c in after[:TEN]]
    assert "Copper City Foxes at Harbor Gulls" in early
    assert "Will Lumen Hart headline the Lantern Fields festival?" in early
    assert "Talking robots: which lab ships first" in early
    # The company-filing cards gave up their seats in the ten.
    assert "Brackwater EBITDA margin above 12% in the quarter?" not in early

    # Seats 11 to 20: four before, and seven if only the first ten had a limit.
    assert politics_in(deck[TEN:PAGE_SEATS]) == 4
    assert politics_in(after[TEN:PAGE_SEATS]) == SECOND_HALF_POLITICS_CAP
    assert meta["politics_on_first_page_before"] == 9
    assert meta["politics_on_first_page_after"] == 4
    assert meta["pulled_from_below"] == 5


def test_the_second_page_starts_where_the_first_ends():
    deck = politics_heavy_deck()
    after, _ = run(deck)
    pages = [
        after[start : start + PAGE_SEATS] for start in range(0, len(after), PAGE_SEATS)
    ]
    seen = [id(c) for page in pages for c in page]
    assert len(seen) == len(set(seen)) == len(deck)
    # What was on page two and still is keeps its order.
    was_below = {id(c) for c in deck[PAGE_SEATS:]}
    assert [id(c) for c in after[PAGE_SEATS:] if id(c) in was_below] == [
        id(c) for c in deck[PAGE_SEATS:] if c in after[PAGE_SEATS:]
    ]


def test_a_second_run_changes_nothing():
    once, _ = run(politics_heavy_deck())
    twice, _ = run(once)
    assert politics_in(twice[:TEN]) <= OPENING_POLITICS_CAP
    assert {id(c) for c in twice[:PAGE_SEATS]} == {id(c) for c in once[:PAGE_SEATS]}


# --- how many other cards there are -----------------------------------------------------


@pytest.mark.parametrize("others_on_page", range(21))
@pytest.mark.parametrize("others_below", [0, 3, 30])
def test_the_limit_holds_exactly_as_far_as_other_cards_allow(
    others_on_page, others_below
):
    page = [politics(n, 95 - n) for n in range(20 - others_on_page)]
    page += [culture(n, 60 - n) for n in range(others_on_page)]
    below = [politics(40 + n, 50) for n in range(5)]
    below += [culture(others_on_page + n, 40) for n in range(others_below)]
    deck = page + below
    after, meta = run(deck)

    assert same_cards(deck, after)
    others = others_on_page + others_below
    assert politics_in(after[:TEN]) == max(
        min(OPENING_POLITICS_CAP, politics_in(after[:TEN])), TEN - others
    )
    # Seats 11 to 20 get what the first ten left.
    left = others - (TEN - politics_in(after[:TEN]))
    second_half = politics_in(after[TEN:PAGE_SEATS])
    assert second_half == max(min(SECOND_HALF_POLITICS_CAP, second_half), TEN - left)
    # Cards come up from below only when page one can't meet the limit by itself, and each
    # one takes a politics card's place.
    assert (
        politics_in(after[:PAGE_SEATS]) == politics_in(page) - meta["pulled_from_below"]
    )
    if politics_in(page[:TEN]) <= 2 and politics_in(page[TEN:]) <= 2:
        assert meta["pulled_from_below"] == 0
    assert meta["politics_on_first_page_before"] == politics_in(page)
    assert meta["politics_on_first_page_after"] == politics_in(after[:PAGE_SEATS])


def test_politics_cards_that_give_up_their_place_come_right_after_page_one_spread_out():
    deck = [politics(n, 95 - n) for n in range(20)] + [
        culture(n, 50 - n) for n in range(22)
    ]
    after, meta = run(deck)
    assert politics_in(after[:PAGE_SEATS]) == 4 and meta["pulled_from_below"] == 16
    # Six other cards are left. Each of the first six politics cards follows one.
    start = after[PAGE_SEATS : PAGE_SEATS + 12]
    assert [is_politics_card(c) for c in start] == [False, True] * 6
    gave_up = [c for c in after[PAGE_SEATS:] if is_politics_card(c)]
    assert len(gave_up) == 16
    assert [deck.index(c) for c in gave_up] == sorted(deck.index(c) for c in gave_up)


# --- seats 11 to 20 ---------------------------------------------------------------------


@pytest.mark.parametrize("in_ten", range(11))
@pytest.mark.parametrize("in_second_ten", range(11))
def test_each_half_of_page_one_holds_at_most_two(in_ten, in_second_ten):
    """Wherever page one's politics cards start out, no half keeps more than two."""
    half = [politics(n, 95) for n in range(in_ten)]
    half += [culture(n, 60) for n in range(TEN - in_ten)]
    second = [politics(10 + n, 90) for n in range(in_second_ten)]
    second += [culture(10 + n, 55) for n in range(TEN - in_second_ten)]
    below = [single(f"Best Picture pick {n}", "entertainment", 40) for n in range(20)]
    deck = half + second + below
    after, _ = run(deck)
    assert same_cards(deck, after)
    assert politics_in(after[:TEN]) <= OPENING_POLITICS_CAP
    assert politics_in(after[TEN:PAGE_SEATS]) <= SECOND_HALF_POLITICS_CAP


def test_the_best_other_cards_come_up_to_seats_11_to_20_and_the_best_politics_stay():
    deck = [culture(n, 70) for n in range(10)]
    deck += [politics(n, 90 - 3 * n) for n in range(6)] + [
        culture(n + 10, 60) for n in range(4)
    ]
    below = [
        single(f"Best Picture pick {n}", "entertainment", 20 + 5 * n) for n in range(8)
    ]
    after, meta = run(deck + below)
    page = after[:PAGE_SEATS]
    assert meta["pulled_from_below"] == politics_in(deck) - politics_in(page) > 0
    kept = [c for c in deck[10:16] if c in page]
    assert kept == deck[10 : 10 + len(kept)]
    came = [c for c in below if c in page]
    assert came == below[-len(came) :]


def test_finished_games_in_seats_11_to_20_do_not_count_as_cards_for_the_ten():
    """They keep their seats, so the cards the first ten needs come up from below."""
    over = [
        game(f"Owls {n}", f"Kings {n}", 60, status="completed", starts=-9)
        for n in range(6)
    ]
    deck = [politics(n, 95) for n in range(8)] + [culture(n, 60) for n in range(2)]
    deck += over + [politics(n + 8, 90) for n in range(4)]
    after, _ = run(deck + [culture(n + 2, 40) for n in range(12)])
    assert after[TEN : TEN + 6] == over
    assert politics_in(after[:TEN]) == OPENING_POLITICS_CAP
    assert politics_in(after[TEN:PAGE_SEATS]) == SECOND_HALF_POLITICS_CAP


def test_groups_stay_apart_on_a_page_of_nothing_but_politics():
    deck = [politics(n, 95 - n) for n in range(17)]
    for place in (4, 9, 14):
        deck.insert(place, group(f"Seats to watch {place}", "politics", 96))
    after, _ = run(deck)
    page = [is_grouping_card(c) for c in after]
    assert politics_in(after) == 20 and sum(page) == 3
    assert not any(a and b for a, b in zip(page, page[1:]))


@pytest.mark.parametrize("pins", [1, 2, 3])
def test_pinned_politics_cards_in_seats_11_to_20_stay_and_count(pins):
    deck = [culture(n, 70) for n in range(10)] + [politics(n, 90) for n in range(10)]
    for card in deck[14 : 14 + pins]:
        card["_marquee_pin"] = True
    after, _ = run(
        deck + [single(f"Best Picture pick {n}", "entertainment") for n in range(20)]
    )
    assert after[14 : 14 + pins] == deck[14 : 14 + pins]
    assert politics_in(after[TEN:PAGE_SEATS]) <= max(SECOND_HALF_POLITICS_CAP, pins)
    if pins >= SECOND_HALF_POLITICS_CAP:
        assert politics_in(after[TEN:PAGE_SEATS]) == pins


def test_seats_11_to_20_take_a_live_game_only_when_no_other_card_is_left():
    page = [culture(n, 70) for n in range(10)] + [politics(n, 90) for n in range(10)]
    live = [
        game(f"Gulls {n}", f"Foxes {n}", 99, status="live", starts=-1) for n in range(9)
    ]
    books = [single(f"Best Picture pick {n}", "entertainment", 20) for n in range(5)]
    after, _ = run(page + live + books)
    first_page = after[:PAGE_SEATS]
    assert politics_in(first_page[:TEN]) <= 2 and politics_in(first_page[TEN:]) == 2
    assert all(c in first_page for c in books)
    assert 0 < sum(c in live for c in first_page) < len(live)
    assert not any(c in live for c in after[:TEN])


def test_what_is_not_brought_up_to_seats_11_to_20():
    """Weak and wordless cards, a game whose fields disagree, a group nobody can read."""
    ladder = {**culture(10, 60), "_quality_ladder_or_bucket": True}
    wordless = culture(11, 60)
    wordless.update(headline=None, reason=None, context_summary=None)
    unreadable = group("Nobody knows", "entertainment", 99, members=[{"type": "odd"}])
    below = [ladder, wordless, _disagreeing(0), unreadable]
    deck = [culture(n, 70) for n in range(10)] + [politics(n, 90) for n in range(10)]
    after, meta = run(deck + below)
    assert meta["pulled_from_below"] == 0
    assert not any(c in below for c in after[:PAGE_SEATS])
    good = culture(12, 10)
    after, meta = run(deck + below + [good])
    assert meta["pulled_from_below"] == 1 and good in after[:PAGE_SEATS]


@pytest.mark.parametrize("groups_on_page", [0, 3, 5])
def test_groups_brought_up_to_seats_11_to_20_are_still_kept_apart(groups_on_page):
    deck = [
        group(f"Prize night {n}", "entertainment", 80) for n in range(groups_on_page)
    ]
    deck += [culture(n, 70) for n in range(10 - groups_on_page)]
    deck += [politics(n, 90) for n in range(10)]
    deck += [group(f"Lab race {n}", "tech", 99) for n in range(12)]
    deck += [culture(n + 10, 10) for n in range(10)]
    after, _ = run(deck)
    page = [is_grouping_card(c) for c in after[:PAGE_SEATS]]
    assert sum(page) <= MAX_GROUPINGS_IN_FIRST_20
    assert not any(a and b for a, b in zip(page, page[1:]))
    assert politics_in(after[TEN:PAGE_SEATS]) == SECOND_HALF_POLITICS_CAP


def test_two_politics_cards_still_get_in():
    """It is a limit, not a ban: strong politics cards keep their place at the front."""
    deck = [politics(0, 99), politics(1, 98)] + [culture(n, 40) for n in range(18)]
    after, _ = run(deck)
    assert politics_in(after[:TEN]) == 2


def test_a_page_without_politics_is_put_in_taste_order_and_stays_full():
    dull = [
        single(f"Quillmark unit {n} EBITDA above plan?", "business", 80)
        for n in range(3)
    ]
    bright = [
        single(f"Best Picture pick number {n}", "entertainment", 78) for n in range(3)
    ]
    deck = dull + bright + [culture(n, 60) for n in range(14)]
    after, _ = run(deck)
    assert same_cards(deck, after)
    assert is_politics_card(after[0]) is False
    assert after.index(bright[0]) < min(after.index(c) for c in dull)


def test_cards_that_may_not_open_do_not_count_as_other_cards():
    """Round-ups and ordinary live games never enter the ten, even to meet the limit."""
    round_ups = [
        group(f"Closest finishes, set {n}", "basketball", 80, kind="roundup")
        for n in range(4)
    ]
    live = [
        game(f"Gulls {n}", f"Foxes {n}", 85, status="live", starts=-1) for n in range(4)
    ]
    deck = [politics(n, 95) for n in range(12)] + round_ups + live
    after, _ = run(deck)
    assert same_cards(deck, after)
    assert not any(c in round_ups or c in live for c in after[:TEN])
    assert politics_in(after[:TEN]) == TEN


def test_a_weak_or_wordless_card_is_not_pulled_up_to_meet_the_limit():
    ladder = culture(0, 60)
    ladder["_quality_ladder_or_bucket"] = True
    wordless = culture(1, 60)
    wordless.update(headline=None, reason=None, context_summary=None)
    good = culture(2, 20)
    deck = [politics(n, 95) for n in range(20)] + [ladder, wordless, good]
    after, meta = run(deck)
    assert meta["pulled_from_below"] == 1
    assert good in after[:TEN]
    assert ladder not in after[:PAGE_SEATS] and wordless not in after[:PAGE_SEATS]


def test_a_card_that_gives_no_reason_for_today_climbs_only_to_meet_the_limit():
    quiet = [culture(n, 99) for n in range(5)]
    for card in quiet:
        card["headline"] = "Lumen Hart leads at 29%"
    spoken = [culture(5 + n, 50) for n in range(8)]
    deck = [
        politics(0, 95),
        politics(1, 94),
        *spoken,
        *quiet,
        *[politics(n, 60) for n in range(2, 7)],
    ]
    after, _ = run(deck)
    assert not any(c in quiet for c in after[:TEN])

    short = [*[politics(n, 95) for n in range(10)], *spoken[:5], *quiet]
    after, _ = run(short)
    assert sum(c in quiet for c in after[:TEN]) == 3
    assert politics_in(after[:TEN]) == OPENING_POLITICS_CAP


# --- what counts as politics ------------------------------------------------------------


@pytest.mark.parametrize(
    ("card", "expected"),
    [
        (single("Who leads Marrowick next?", "politics"), True),
        (single("Will the Selwick truce hold?", "geopolitics"), True),
        (single("Will a summit be held?", "world"), True),
        (
            group(
                "Marrowick Election", "politics", story_key="story:marrowick_election"
            ),
            True,
        ),
        # A country or an official in a sports title does not make it politics.
        (single("Will Spain win the Harbor Cup?", "soccer"), False),
        (single("Presidential Cup golf winner", "golf"), False),
        (single("Will the central bank cut rates?", "economics"), False),
        (single("Will Lumen Hart tour?", "entertainment"), False),
        (game("Harbor Gulls", "Copper City Foxes"), False),
        (game("Harbor Gulls", "Copper City Foxes", sport=None), False),
        # Not knowing a card's topic does not make it politics.
        (single("Will Pollux Coin pass its record?", "crypto"), False),
        (single("Will the Quillmark trial end this year?", "legal"), False),
        (single("Will the new harbor bridge open?", "other"), False),
        (single("Will the new harbor bridge open?", None), False),
        (single("Will Marrowick hold a snap election?", None), True),
        (group("Coins to watch", "crypto"), False),
        (group("Bridges and tunnels", None), False),
        (group("Seats to watch", "politics"), True),
    ],
)
def test_what_counts_as_politics(card, expected):
    assert is_politics_card(card) is expected


# --- repeats and neighbours -------------------------------------------------------------


def test_no_subject_fills_more_than_two_of_the_first_ten():
    same = [
        single(f"Will Odette Quill win prize number {n}?", "entertainment", 99)
        for n in range(6)
    ]
    deck = same + [culture(n + 2, 50) for n in range(14)]
    after, _ = run(deck)
    assert sum("odette quill" in card_subjects(c) for c in after[:TEN]) == ENTITY_CAP
    assert same_cards(deck, after)


def test_repeats_are_allowed_when_there_is_nobody_else():
    deck = [
        single(f"Will Odette Quill win prize number {n}?", "entertainment", 99)
        for n in range(20)
    ]
    after, _ = run(deck)
    assert same_cards(deck, after) and len(after) == 20


def test_the_politics_limit_outlasts_the_subject_limit():
    same = [
        single(f"Will Odette Quill win prize number {n}?", "entertainment", 50)
        for n in range(10)
    ]
    after, _ = run([politics(n, 99) for n in range(10)] + same)
    assert politics_in(after[:TEN]) == OPENING_POLITICS_CAP


@pytest.mark.parametrize("groups", range(10))
@pytest.mark.parametrize("standing", [0, 2, 4])
def test_grouped_cards_are_kept_apart(groups, standing):
    standing = min(standing, groups)
    grouped = [
        group(f"Prize night {n}", "entertainment", 95) for n in range(groups - standing)
    ]
    grouped += [
        group(f"Closest {n}", "basketball", 95, kind="roundup") for n in range(standing)
    ]
    deck = (
        grouped
        + [culture(n, 60) for n in range(20 - groups)]
        + [politics(n) for n in range(10)]
    )
    after, _ = run(deck)
    page = [is_grouping_card(c) for c in after[:PAGE_SEATS]]
    assert sum(page) == groups
    assert not any(a and b for a, b in zip(page, page[1:]))


def test_grouped_cards_fill_the_page_when_there_is_nothing_else():
    deck = [group(f"Prize night {n}", "entertainment", 95) for n in range(20)]
    after, _ = run(deck)
    assert same_cards(deck, after)


def test_cards_from_below_never_push_the_page_over_its_grouped_limit():
    page = [group(f"Prize night {n}", "entertainment", 80) for n in range(7)]
    page += [politics(n, 95) for n in range(13)]
    below = [group(f"Lab race {n}", "tech", 90) for n in range(10)] + [culture(0, 10)]
    after, _ = run(page + below)
    assert (
        sum(is_grouping_card(c) for c in after[:PAGE_SEATS])
        <= MAX_GROUPINGS_IN_FIRST_20
    )


# --- cards that keep their seats --------------------------------------------------------


@pytest.mark.parametrize("seat", [0, 3, 9, 10, 19])
def test_finished_pinned_and_marquee_cards_keep_their_seats(seat):
    for special in (
        game("Slate River Owls", "Juniper Kings", 1, status="completed", starts=-15),
        game("Slate River Owls", "Juniper Kings", 1, status="final", starts=-15),
        game(
            "Slate River Owls",
            "Juniper Kings",
            1,
            status="live",
            starts=-1,
            is_marquee=True,
        ),
        single("Who won the Harbor Cup?", "soccer", 1, status="resolved"),
        {**culture(0, 1), "_marquee_pin": True},
    ):
        deck = [politics(n, 95) for n in range(9)] + [
            culture(n + 1, 60) for n in range(14)
        ]
        deck.insert(seat, special)
        after, _ = run(deck)
        assert after[seat] is special, (seat, name(special))
        assert same_cards(deck, after)
        assert politics_in(after[:TEN]) <= OPENING_POLITICS_CAP


def test_games_that_lead_the_page_keep_leading():
    lead = [game(f"Gulls {n}", f"Foxes {n}", 20, starts=2) for n in range(3)]
    after, _ = run(lead + [culture(n, 99) for n in range(20)])
    assert after[:3] == lead


def test_a_pinned_politics_card_counts_toward_the_two():
    pinned = [{**politics(n, 90), "_marquee_pin": True} for n in range(2)]
    deck = (
        pinned
        + [politics(n + 2, 99) for n in range(8)]
        + [culture(n, 50) for n in range(10)]
    )
    after, _ = run(deck)
    assert after[:2] == pinned
    assert politics_in(after[:TEN]) == OPENING_POLITICS_CAP


def test_more_pinned_politics_cards_than_the_limit_all_stay_and_no_other_joins():
    pinned = [{**politics(n, 90), "_marquee_pin": True} for n in range(3)]
    deck = (
        pinned
        + [politics(n + 3, 99) for n in range(7)]
        + [culture(n, 50) for n in range(10)]
    )
    after, _ = run(deck)
    assert after[:3] == pinned and politics_in(after[:TEN]) == 3


# --- the seating step that runs after this one ------------------------------------------


def _seated(deck):
    return compose_opening_edition(
        deck, None, requested_token=None, requested_policy="test", now=NOW
    )


@pytest.mark.parametrize("live_games", [0, 1, 4, 9])
@pytest.mark.parametrize("round_ups", [0, 3])
def test_the_seating_step_finds_nothing_left_to_move(live_games, round_ups):
    deck = [
        game(f"Gulls {n}", f"Foxes {n}", 99, status="live", starts=-1)
        for n in range(live_games)
    ]
    deck += [
        group(f"Closest {n}", "basketball", 90, kind="roundup")
        for n in range(round_ups)
    ]
    deck += [politics(n, 95) for n in range(8)] + [culture(n, 60) for n in range(20)]
    after, _ = run(deck)
    seated = _seated(after)
    assert seated.usable
    assert [id(c) for c in seated.items] == [id(c) for c in after]
    assert politics_in(seated.items[:TEN]) <= OPENING_POLITICS_CAP
    # Live games left the ten and stayed in the deck.
    assert sum(c["type"] == "event" for c in after) == live_games


def test_live_games_and_round_ups_filling_page_one_do_not_let_politics_back_in():
    """The seating step brings cards up from below page one. They are counted here first."""
    deck = [
        game(f"Gulls {n}", f"Foxes {n}", 99, status="live", starts=-1)
        for n in range(15)
    ]
    deck += [culture(n, 60) for n in range(5)]
    deck += [politics(n, 95) for n in range(12)] + [
        culture(n + 5, 50) for n in range(10)
    ]
    after, _ = run(deck)
    assert politics_in(_seated(after).items[:TEN]) <= OPENING_POLITICS_CAP
    assert same_cards(deck, after)


def test_a_game_that_goes_live_after_the_page_was_made_does_not_let_a_third_one_in():
    opener = game("Harbor Gulls", "Copper City Foxes", 99, starts=1)
    deck = (
        [opener]
        + [politics(n, 95) for n in range(9)]
        + [culture(n, 60) for n in range(12)]
    )
    after, _ = run(deck)
    assert after[0] is opener
    opener["data"]["status"] = "live"
    later = compose_opening_edition(
        after,
        None,
        requested_token=None,
        requested_policy="test",
        now=NOW + timedelta(hours=2),
    )
    assert opener not in later.items[:TEN]
    assert politics_in(later.items[:TEN]) <= OPENING_POLITICS_CAP


def _disagreeing(n: int) -> dict:
    """Says it is on, and that it starts in six hours."""
    return game(f"Gulls {n}", f"Foxes {n}", 99, status="live", starts=6)


@pytest.mark.parametrize(
    "places", [(0,), (7,), (9,), (2, 3, 4), (0, 9, 10), (11,), (25,)]
)
@pytest.mark.parametrize("live_games", [0, 3])
def test_a_game_whose_own_fields_disagree_is_refused_exactly_as_before(
    places, live_games
):
    """Moving such a game down the page would show a reader what the rules refuse."""
    deck = [
        game(f"Owls {n}", f"Kings {n}", 99, status="live", starts=-1)
        for n in range(live_games)
    ]
    deck += [politics(n, 95) for n in range(8)] + [culture(n, 60) for n in range(20)]
    odd_ones = [_disagreeing(n) for n in range(len(places))]
    for place, card in zip(places, odd_ones):
        deck.insert(place, card)
    after, _ = run(deck)
    assert same_cards(deck, after)

    before, now_seated = _seated(deck), _seated(after)
    assert now_seated.usable
    assert {w["identity"] for w in now_seated.withheld} == {
        w["identity"] for w in before.withheld
    }
    assert sorted(map(id, now_seated.items)) == sorted(map(id, before.items))
    assert not any(c in odd_ones for c in now_seated.items[:TEN])
    # The limit holds on the page that is left.
    assert politics_in(now_seated.items[:TEN]) <= OPENING_POLITICS_CAP


# --- an opening the grouped-card mix already composed -----------------------------------


def _composed(politics_cards: int) -> list[dict]:
    marked = [
        group(f"Prize night {n}", "entertainment", 60, kind="roundup") for n in range(6)
    ]
    for card in marked:
        card["data"]["opening_mix_seat"] = True
    opening = marked + [politics(n, 95) for n in range(politics_cards)]
    opening += [culture(n, 50) for n in range(TEN - len(opening))]
    return (
        opening
        + [politics(n + 10, 85) for n in range(6)]
        + [culture(n + 5, 80) for n in range(14)]
    )


@pytest.mark.parametrize("politics_cards", [0, 1, 2])
def test_a_composed_opening_is_left_alone_and_the_rest_of_the_page_is_mixed(
    politics_cards,
):
    deck = _composed(politics_cards)
    after, meta = run(deck)
    assert meta["opening_already_composed"] is True
    assert after[:TEN] == deck[:TEN]
    assert same_cards(deck, after)
    # Six politics cards in a row in seats 11 to 16 become two.
    assert longest_politics_run(deck[TEN:PAGE_SEATS]) == 6
    assert politics_in(after[TEN:PAGE_SEATS]) == SECOND_HALF_POLITICS_CAP
    assert longest_politics_run(after[TEN:PAGE_SEATS]) <= 2
    assert meta["pulled_from_below"] == 4


@pytest.mark.parametrize("politics_cards", [3, 4])
def test_a_composed_opening_over_the_limit_moves_only_its_unmarked_cards(
    politics_cards,
):
    deck = _composed(politics_cards)
    after, _ = run(deck)
    assert after[:6] == deck[:6]
    assert politics_in(after[:TEN]) == OPENING_POLITICS_CAP
    assert politics_in(after[TEN:PAGE_SEATS]) == SECOND_HALF_POLITICS_CAP
    assert same_cards(deck, after)


# --- yesterday's page and new readers ---------------------------------------------------


def _yesterday(cards, first=None):
    keys = {daily_rotation_card_key(c): {"rank": n} for n, c in enumerate(cards)}
    return {
        "first_key": daily_rotation_card_key(first) if first else None,
        "cards": keys,
    }


def test_yesterdays_first_card_does_not_lead_again():
    best = single("Harbor League championship winner", "basketball", 99)
    deck = [culture(0, 50), best] + [culture(n + 1, 49) for n in range(18)]
    assert run(deck)[0][0] is best
    after, _ = run(deck, yesterday_snapshot=_yesterday([best], first=best))
    assert after[0] is not best and best in after[:TEN]


def test_a_card_pulled_up_is_one_yesterday_did_not_show_when_there_is_one():
    repeat, fresh = culture(0, 60), culture(1, 40)
    # Page one is one card short of the limit: five politics cards, two and two allowed.
    deck = [politics(n, 95) for n in range(5)] + [culture(n + 2, 50) for n in range(15)]
    after, _ = run(deck + [repeat, fresh], yesterday_snapshot=_yesterday([repeat]))
    assert fresh in after[:PAGE_SEATS] and repeat not in after[:PAGE_SEATS]
    # With no fresh card left the limit still holds.
    after, _ = run(deck + [repeat], yesterday_snapshot=_yesterday([repeat]))
    assert repeat in after[:PAGE_SEATS] and politics_in(after[:PAGE_SEATS]) == 4


def test_a_new_reader_sees_no_odd_card_in_the_first_three_seats():
    odd = [single(f"Will a ghost be seen at pier {n}?", "odd", 99) for n in range(3)]
    deck = odd + [culture(n, 50) for n in range(17)]
    assert any(c in odd for c in run(deck)[0][:3])
    after, _ = run(deck, defer_odd_from_first_three=True)
    assert not any(c in odd for c in after[:3]) and same_cards(deck, after)


# --- what lifts a card ------------------------------------------------------------------


def test_what_lifts_a_card():
    plain = culture(0, 60)
    worth = card_worth(plain, now=NOW)
    assert card_worth(culture(0, 60, move=0.08), now=NOW) > worth
    assert card_worth(culture(0, 60, move=0.01), now=NOW) == worth
    assert card_worth(culture(0, 80), now=NOW) > worth

    dull = single("Quillmark EBITDA margin above 12% in the quarter?", "business", 60)
    known = single("Best Picture at the Lantern Awards", "entertainment", 60)
    assert card_worth(known, now=NOW) > worth > card_worth(dull, now=NOW)

    tonight = game("Harbor Gulls", "Copper City Foxes", 60, starts=5)
    next_week = game("Harbor Gulls", "Copper City Foxes", 60, starts=150)
    over = game("Harbor Gulls", "Copper City Foxes", 60, status="completed", starts=-3)
    assert card_worth(tonight, now=NOW) > card_worth(next_week, now=NOW)
    assert card_worth(over, now=NOW) == card_worth(next_week, now=NOW)

    # A group earns its bonus, except a standing political story that did not move.
    def bonus(category, **kw):
        card = group("Prize night", category, 60, **kw)
        return card_worth(card, now=NOW, topic=card_topic(card)) - card_worth(
            single("Prize night", "", 60, **kw, chance=None, source_count=1),
            now=NOW,
            topic="x",
        )

    assert bonus("entertainment") == pytest.approx(mix.GROUPED_BONUS)
    assert bonus("politics") == pytest.approx(0.0)
    assert bonus("politics", move=0.05) == pytest.approx(mix.GROUPED_BONUS)


# --- safety -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "broken",
    [
        {},
        {"type": "futures"},
        {"type": "futures", "data": None},
        {"type": "futures", "score": "high", "data": {"id": 1, "name": ["a", "list"]}},
        {"type": "bundle", "score": 90, "data": {"id": "x", "items": "not a list"}},
        {"type": "bundle", "score": 90, "data": {"id": "x", "items": [None, 3]}},
        {
            "type": "event",
            "score": 90,
            "data": {"id": 2, "commence_time": "soon", "status": 7},
        },
        {
            "type": "futures",
            "score": float("nan"),
            "data": {"id": 3, "top_outcomes": [None]},
        },
        {"type": "something new", "score": 99, "data": {"id": 4, "name": "New kind"}},
        None,
    ],
)
@pytest.mark.parametrize("seat", [0, 5, 15, 25])
def test_one_broken_card_never_costs_the_reader_the_page(broken, seat):
    deck = politics_heavy_deck()
    deck.insert(seat, broken)
    after, _ = run(deck)
    assert same_cards(deck, after)
    assert sum(is_politics_card(c) for c in after[:TEN] if c) <= OPENING_POLITICS_CAP


def test_an_error_keeps_the_order_the_feed_already_had(monkeypatch):
    deck = politics_heavy_deck()
    monkeypatch.setattr(mix, "_seat_page", lambda *a, **k: 1 / 0)
    after, meta = run(deck)
    assert after is deck and meta == {"applied": False, "reason": "error"}


def test_a_page_that_lost_a_card_is_refused(monkeypatch):
    real = mix._seat_page
    monkeypatch.setattr(mix, "_seat_page", lambda *a, **k: real(*a, **k)[1:])
    deck = politics_heavy_deck()
    after, meta = run(deck)
    assert after is deck and meta["reason"] == "error"


def test_no_card_is_changed():
    deck = politics_heavy_deck()
    before = copy.deepcopy(deck)
    run(deck)
    assert deck == before


@pytest.mark.parametrize("value", ["0", "false", "No", " off "])
def test_it_is_on_by_default_and_one_setting_turns_it_off(value):
    deck = politics_heavy_deck()
    after, meta = apply_discover_taste_mix(
        deck, now=NOW, environ={DISCOVER_TASTE_MIX_ENV: value}
    )
    assert after is deck and meta == {"applied": False, "reason": "off"}
    assert run(deck)[1]["applied"] is True


@pytest.mark.parametrize("size", [0, 1, 2, 9, 10, 11, 19, 20, 21])
def test_short_decks(size):
    deck = politics_heavy_deck()[:size]
    after, _ = run(deck)
    assert same_cards(deck, after)


def test_it_takes_about_two_milliseconds():
    """The limit here is three times that, for a slower or busier test machine."""
    deck = politics_heavy_deck()
    run(deck)
    best = min(_timed(deck) for _ in range(40))
    assert best < 0.006, f"{best * 1000:.2f} ms"


def _timed(deck) -> float:
    start = time.perf_counter()
    run(deck)
    return time.perf_counter() - start


def _imports(module: str) -> set[str]:
    """Every app module that ``module`` imports, inside its functions too."""

    def path(name: str) -> Path:
        base = BACKEND.joinpath(*name.split("."))
        return base / "__init__.py" if base.is_dir() else base.with_suffix(".py")

    found = set()
    for node in ast.walk(ast.parse(path(module).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            members = {f"{node.module}.{alias.name}" for alias in node.names}
            files = {name for name in members if path(name).is_file()}
            found |= files if files == members else files | {node.module}
    return {name for name in found if name.split(".")[0] == "app"}


@pytest.mark.parametrize("module", ["discover_taste_mix", "discover_card_topics"])
def test_nothing_it_imports_leads_back_to_it(module):
    """The feed and the grouped-card builder import this, so it may not import them."""
    start = f"app.utils.{module}"
    reached, queue = set(), [start]
    while queue:
        for name in _imports(queue.pop()) - reached:
            reached.add(name)
            queue.append(name)
    assert len(reached) > 1
    assert start not in reached
    assert not reached & {"app.routes.feed", "app.utils.roundup_containers"}


# --- through the real feed --------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_feed_serves_it_on_discover_only_and_pages_do_not_overlap(
    monkeypatch,
):
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services.database import get_db, get_db_rw
    from app.utils import request_cache as rc
    from app.utils.principal_independent_cache import clear_shared_builds

    # The route reads the real clock and its own gates, so this deck has no dated cards.
    deck = [politics(n, 95 - n) for n in range(20)] + [
        culture(n, 60 - n) for n in range(20)
    ]

    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    result.scalars.return_value.first.return_value = None
    result.scalar_one_or_none.return_value = None
    result.scalar.return_value = None
    result.fetchall.return_value = []
    result.all.return_value = []
    result.first.return_value = None
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    redis = MagicMock()
    redis.get = AsyncMock(return_value=None)
    redis.mget = AsyncMock(return_value=[None, None])
    redis.set = AsyncMock(return_value=True)

    async def _db():
        yield db

    async def _nobody():
        return None

    async def _cards(*_a, **_k):
        return copy.deepcopy(deck)

    async def _none(*_a, **_k):
        return []

    async def _no_config(*_a, **_k):
        return {}

    calls: list[dict] = []
    real = mix.apply_discover_taste_mix

    def _spy(items, **kw):
        items, meta = real(items, **kw)
        calls.append(meta)
        return items, meta

    monkeypatch.setattr(feed_mod, "apply_discover_taste_mix", _spy, raising=False)
    monkeypatch.setattr(mix, "apply_discover_taste_mix", _spy)
    monkeypatch.delenv(DISCOVER_TASTE_MIX_ENV, raising=False)
    monkeypatch.setenv("BYPASS_RATE_LIMITS", "1")
    app.dependency_overrides.update(
        {get_db: _db, get_db_rw: _db, get_optional_user: _nobody}
    )
    try:
        with (
            patch("app.main.init_db", new_callable=AsyncMock),
            patch.object(
                rc, "get_shared_async_redis", new=AsyncMock(return_value=redis)
            ),
            patch.object(feed_mod, "_score_events", side_effect=_none),
            patch.object(feed_mod, "_score_futures", side_effect=_cards),
            patch.object(feed_mod, "_score_sports_mode_futures", side_effect=_cards),
            patch.object(feed_mod, "_score_golf_tournaments", side_effect=_none),
            patch.object(feed_mod, "_score_event_concepts", side_effect=_none),
            patch.object(
                feed_mod, "_load_discover_runtime_config", side_effect=_no_config
            ),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:

                async def page(**params):
                    clear_shared_builds()
                    response = await client.get(
                        "/api/feed", params={"limit": 20, **params}
                    )
                    assert response.status_code == 200, response.text
                    return response

                first = await page()
                assert calls and calls[-1]["applied"] is True
                assert "taste_mix" in first.headers.get("X-Feed-Stages", "")
                one = first.json()["items"]
                two = (await page(offset=20)).json()["items"]
                assert len(one) == 20
                assert politics_in(one[:TEN]) <= OPENING_POLITICS_CAP
                assert politics_in(one[TEN:]) <= SECOND_HALF_POLITICS_CAP
                ids_one = {c["data"]["id"] for c in one}
                ids_two = {c["data"]["id"] for c in two}
                assert ids_two and not ids_one & ids_two
                assert ids_one | ids_two == {c["data"]["id"] for c in deck}

                # Switched off, the same deck opens with politics as it did before.
                monkeypatch.setenv(DISCOVER_TASTE_MIX_ENV, "0")
                before = (await page()).json()["items"]
                assert politics_in(before[:TEN]) > OPENING_POLITICS_CAP
                monkeypatch.delenv(DISCOVER_TASTE_MIX_ENV)

                calls.clear()
                await page(mode="sports")
                await page(my_teams_only="true")
                assert calls == []
    finally:
        for dependency in (get_db, get_db_rw, get_optional_user):
            app.dependency_overrides.pop(dependency, None)
        clear_shared_builds()


# --- the page with grouped cards, which the website and the iPhone app load --------------


def _saved_page_and_groups() -> tuple[list[dict], list[dict]]:
    """A saved plain page that already keeps the limit, and the groups added to it later."""
    deck = [politics(n, 95 - n) for n in range(20)]
    deck += [culture(n, 60 - n) for n in range(20)]
    deck += [single(f"Best Picture pick {n}", "entertainment", 30) for n in range(20)]
    saved, _ = run(deck)
    assert politics_in(saved[:TEN]) == politics_in(saved[TEN:PAGE_SEATS]) == 2
    groups = [
        group(f"Prize night {n}", "entertainment", 80, kind="roundup") for n in range(7)
    ]
    for card in groups:
        card["data"]["opening_mix_seat"] = True
    return saved, groups


def _groups_first(items: list[dict], groups: list[dict]) -> list[dict]:
    """Groups take most of the first ten, and its politics cards land in seats 11 to 20."""
    ten = groups + [c for c in items if not is_politics_card(c)][: TEN - len(groups)]
    chosen = {id(c) for c in ten}
    return ten + sorted(
        (c for c in items if id(c) not in chosen),
        key=lambda c: not (is_politics_card(c) and c in items[:PAGE_SEATS]),
    )


def _card_ids(cards) -> list:
    return [c["data"]["id"] for c in cards]


def test_the_page_built_ahead_of_time_keeps_the_limit_after_groups_are_added(
    monkeypatch,
):
    from app.utils import discover_opening_mix, roundup_containers

    saved, groups = _saved_page_and_groups()
    unlimited = _groups_first(saved, groups)
    assert politics_in(unlimited[TEN:PAGE_SEATS]) > SECOND_HALF_POLITICS_CAP
    monkeypatch.delenv(DISCOVER_TASTE_MIX_ENV, raising=False)
    monkeypatch.setattr(
        roundup_containers,
        "insert_roundup_feed_items",
        lambda items, produced, **_k: _groups_first(items, produced),
    )
    monkeypatch.setattr(
        discover_opening_mix, "apply_discover_opening_mix", lambda items, **_k: items
    )

    def build():
        return roundup_containers.render_machinery_prewarm_bundle(
            mach_base={
                "page_base_body": {"items": saved, "total": len(saved)},
                "page_base_key": "feed:pagebase:v1:test",
                "age_origin": NOW.timestamp(),
                "opening_seating": True,
                "limit": 20,
                "offset": 0,
                "cache_shape": {"limit": 20, "offset": 0, "event_pct": 0.15},
            },
            produced=copy.deepcopy(groups),
            oldest_live_built_at=NOW.timestamp(),
            now_ts=NOW.timestamp(),
        )

    bundle = build()
    page = json.loads(bundle["page_json"])["items"]
    whole = json.loads(bundle["page_base_json"])["items"]
    assert _card_ids(page[:TEN]) == _card_ids(unlimited[:TEN])
    assert politics_in(page[:TEN]) <= OPENING_POLITICS_CAP
    assert politics_in(page[TEN:]) == SECOND_HALF_POLITICS_CAP
    # Page two is cut from the same saved list, so nothing repeats and nothing is lost.
    assert _card_ids(whole[:PAGE_SEATS]) == _card_ids(page)
    assert sorted(map(str, _card_ids(whole))) == sorted(map(str, _card_ids(unlimited)))

    monkeypatch.setenv(DISCOVER_TASTE_MIX_ENV, "0")
    assert _card_ids(json.loads(build()["page_json"])["items"]) == _card_ids(
        unlimited[:PAGE_SEATS]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("opening_seating", [False, True])
async def test_a_saved_page_keeps_the_limit_when_groups_are_added_on_the_request(
    monkeypatch, opening_seating
):
    from app.main import app
    from app.services.database import get_db
    from app.utils import roundup_containers
    from app.utils.feed_cache import (
        FEED_PAGE_BASE_BUILT_AT_FIELD,
        feed_page_base_cache_key,
    )
    from tests.test_feed_page_base_limit_reuse_13573 import (
        _install_common_route_fakes,
        _MemoryAsyncRedis,
        _reset_rc,
    )

    saved, groups = _saved_page_and_groups()
    redis = _MemoryAsyncRedis()
    key = feed_page_base_cache_key(
        limit=20, event_pct=0.15, opening_seating=opening_seating
    )
    redis.store[key] = json.dumps(
        {
            "items": saved,
            "total": len(saved),
            FEED_PAGE_BASE_BUILT_AT_FIELD: time.time() - 5,
        }
    )

    async def _add(_db, items, **_k):
        return _groups_first(items, copy.deepcopy(groups))

    _reset_rc()
    db, _ = _install_common_route_fakes(
        monkeypatch, redis, opening_seating=opening_seating
    )
    monkeypatch.setattr(roundup_containers, "roundup_feed_enabled", lambda **_k: True)
    monkeypatch.setattr(roundup_containers, "add_roundup_feed_items", _add)
    monkeypatch.delenv(DISCOVER_TASTE_MIX_ENV, raising=False)
    monkeypatch.setenv("BYPASS_RATE_LIMITS", "1")
    app.dependency_overrides[get_db] = db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:

            async def page(offset=0):
                response = await client.get(
                    f"/api/feed?limit=20&offset={offset}&event_pct=0.15&machinery=1"
                )
                assert response.status_code == 200, response.text
                assert response.headers["x-feed-cache"] == "page_base_hit"
                return response.json()["items"]

            one, two = await page(), await page(20)
            assert politics_in(one[:TEN]) <= OPENING_POLITICS_CAP
            assert politics_in(one[TEN:]) == SECOND_HALF_POLITICS_CAP
            assert len(one) == len(two) == 20
            assert not set(_card_ids(one)) & set(_card_ids(two))

            monkeypatch.setenv(DISCOVER_TASTE_MIX_ENV, "0")
            assert politics_in((await page())[TEN:]) > SECOND_HALF_POLITICS_CAP
    finally:
        app.dependency_overrides.pop(get_db, None)
        _reset_rc()
