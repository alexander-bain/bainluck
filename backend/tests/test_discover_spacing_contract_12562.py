"""#12562: the server keeps grouped cards apart by predicting the order Discover shows.

That order is made by the website (it lifts collection cards out, spaces the rest
twice and puts the collections back). Both copies are held to the same made-up
lists in ``contracts/discover_spacing.json``; the website's half is
``frontend/__tests__/discover/discoverSpacingContract12562.test.ts``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.utils import roundup_containers as rc

DECKS = {
    deck["name"]: deck
    for deck in json.loads(
        (Path(__file__).resolve().parents[2] / "contracts/discover_spacing.json").read_text()
    )["decks"]
}


def _shown(cards: list[dict]) -> list[dict]:
    return [cards[i] for i in rc._page_order([rc._feed_card_tag(c) for c in cards])]


@pytest.mark.parametrize("name", DECKS)
def test_the_server_predicts_the_order_the_page_shows(name):
    deck = DECKS[name]
    assert [c["id"] for c in _shown(deck["served"])] == deck["shown"]
    assert rc._spaced_has_adjacent_roundup(deck["served"]) is deck["grouped_cards_touch"]


@pytest.mark.parametrize(
    "touching, apart",
    [
        (
            "a collection goes back in front of the card it was served before: it touches a round-up",
            "a collection goes back in front of the card it was served before: apart",
        ),
        (
            "a fight night is a fight, not golf: the round-ups touch",
            "a fight night is a fight, not golf: one seat further they do not",
        ),
    ],
)
def test_a_round_up_gets_the_seat_where_it_stands_apart(touching, apart):
    served = DECKS[touching]["served"]
    seat = [c["id"] for c in served].index("round-up-b")
    deck, card = [c for c in served if c["id"] != "round-up-b"], served[seat]
    pick = rc._find_non_adjacent_roundup_seat(deck, seat, floor_idx=2, candidate_item=card)
    assert [*deck[:pick], card, *deck[pick:]] == DECKS[apart]["served"]


_SPORT = {
    "f": "americanfootball_nfl",
    "h": "icehockey_nhl",
    "b": "basketball_nba",
    "c": "soccer_epl",
}


def _crowded_with_games(letters: str) -> list[dict]:
    """One card per letter: a game of that sport, ``n`` a market, ``W`` a week's collection."""
    cards: list[dict] = []
    for i, letter in enumerate(letters):
        if letter == "W":
            cards.append({"id": "week", "type": "collection", "data": {"id": "week"}})
        elif letter == "n":
            data = {"llm_sport_category": "politics"}
            cards.append({"id": f"market-{i}", "type": "futures", "data": data})
        else:
            cards.append({"id": f"game-{i}", "type": "event", "data": {"sport": _SPORT[letter]}})
    return cards


def _closest_games() -> dict:
    game = {"type": "event", "data": {"sport": "americanfootball_nfl"}}
    ref = {"slug": "closest-games"}
    data = {"id": "roundup:closest-games", "kind": "roundup", "collection_ref": ref}
    return {"id": "closest-games", "type": "bundle", "data": {**data, "items": [game]}}


def test_the_seat_still_keeps_them_apart_when_the_next_cards_arrive():
    """The page orders the whole list again when a reader scrolls to the next 20 cards."""
    deck, card = _crowded_with_games("ffffbhfcWcfnffchffffhnfhh"), _closest_games()

    def touch(seat: int, cards_on_the_page: int) -> bool:
        served = [*deck[:seat], card, *deck[seat:]]
        return rc._spaced_has_adjacent_roundup(served[:cards_on_the_page])

    assert not touch(10, 20) and touch(10, 40), "place 10 is fine only until a reader scrolls"
    seat = rc._find_non_adjacent_roundup_seat(deck, 10, floor_idx=2, candidate_item=card)
    assert seat == 11
    assert not touch(seat, 20) and not touch(seat, 40)


def _mayor_races(number: int) -> dict:
    market = {"type": "futures", "data": {"llm_sport_category": "politics"}}
    slug = f"mayor-races-{number}"
    data = {"id": f"roundup:{slug}", "kind": "roundup", "collection_ref": {"slug": slug}}
    return {"id": slug, "type": "bundle", "data": {**data, "items": [market]}}


def test_a_pair_far_down_the_list_does_not_cost_the_first_page_its_check():
    """No seat is right on every page here, so the one that is right on its own page wins."""
    games_and_markets = _crowded_with_games("nfnhnnnncnffWnfffffnnnnnnnn")
    deck, card = [*games_and_markets, _mayor_races(1), _mayor_races(2)], _closest_games()
    assert rc._spaced_has_adjacent_roundup(deck), "the last two stand side by side already"

    def touch_on_the_first_page(seat: int) -> bool:
        return rc._spaced_has_adjacent_roundup([*deck[:seat], card, *deck[seat:]][:20])

    assert touch_on_the_first_page(10)
    seat = rc._find_non_adjacent_roundup_seat(deck, 10, floor_idx=2, candidate_item=card)
    assert seat == 11 and not touch_on_the_first_page(seat)


def test_the_last_place_of_a_page_is_judged_by_that_page():
    """With the card on the 20th place a reader has 20 cards, not 21."""
    deck, card = _crowded_with_games("fnnhfnnhbbfnhfnnbWbnf"), _closest_games()
    on_the_20th = [*deck[:19], card, *deck[19:]]
    assert rc._spaced_has_adjacent_roundup(on_the_20th[:20])
    assert not rc._spaced_has_adjacent_roundup(on_the_20th[:21])
    assert rc._find_non_adjacent_roundup_seat(deck, 19, floor_idx=2, candidate_item=card) == 20
