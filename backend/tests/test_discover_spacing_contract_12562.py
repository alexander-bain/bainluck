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
