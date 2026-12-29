"""#16865: a search for a name pins that name, not a longer name that holds it.

`marlow march madness` reached a champion board that lists "Marlow" and, separately,
"Marlow State". Both names carry `marlow`, and the card pinned the first match in the
board's order, which is by price: Marlow State whenever it was priced higher. The
card's lead row and its named-option line then read "Marlow State" for a search that
asked about Marlow.

Of several matching options, one whose whole name is the words typed now comes first.
Where no option is named by the typed words alone, the board's order decides as it
always has (#8842, #10279).

Every name and price here is invented; each test states the order it depends on.
"""

from __future__ import annotations

import pytest

from app.routes.events import (
    _SEARCH_LADDER_LIMIT,
    _build_search_top_outcomes,
    _clean_search_terms,
    _option_name_is_the_terms,
    _search_query_matched_leg,
    _strip_search_scaffolding,
)


class _Outcome:
    def __init__(self, oid, name, prob):
        self.id = oid
        self.name = name
        self.current_probability = prob
        self.current_yes_bid = None if prob is None else max(prob - 0.01, 0.0)
        self.current_yes_ask = None if prob is None else min(prob + 0.01, 1.0)
        self.current_american_odds = None
        self.rank = None
        self.probability_change_24h = None
        self.last_updated = None
        self.external_id = f"ext-{oid}"
        self.is_winner = None
        self.resolution_source = None


class _Market:
    def __init__(self, name, outcomes):
        self.id = 4242
        self.name = name
        self.outcomes = outcomes
        self.sport = None
        self.category = "sports"
        self.llm_sport_category = "basketball"
        self.market_tier = 1
        self.market_type = None
        self.status = "open"
        self.source = "polymarket"
        self.resolution_date = None
        self.updated_at = None
        self.mutually_exclusive = True
        self.external_id = None


TITLE = "Men's 2030 College Basketball Champion"
OTHERS = ["Lakeside", "Hillside", "Eastmere", "Northgate", "Westbrook"]


def _board(*names, title=TITLE, prices=None):
    """A board whose options fall in price in the order given."""
    prices = prices or [round(0.3 - 0.03 * at, 3) for at in range(len(names))]
    return _Market(
        title,
        [_Outcome(at + 1, name, p) for at, (name, p) in enumerate(zip(names, prices))],
    )


def _terms(text):
    return [(word, None) for word in text.split()]


def _card(market, text, lean=False, limit=_SEARCH_LADDER_LIMIT):
    return _build_search_top_outcomes(
        market, limit=limit, lean=lean, withheld=None, query_terms=_terms(text)
    )


LONGER = [
    "Marlow State",
    "Marlow Tech",
    "North Marlow",
    "Marlow (W)",
    "Marlow-Reed",
    "Marlowe",
]


@pytest.mark.parametrize("other", LONGER)
def test_the_name_typed_is_pinned_though_a_longer_name_is_priced_higher(other):
    """The filed case: the other option second on the board, Marlow last."""
    rows = _card(_board("Lakeside", other, *OTHERS[1:], "Marlow"), "marlow")
    assert rows[0]["name"] == "Marlow" and rows[0]["query_match"] is True
    assert rows[0]["matched_rank"] == 7, "its real place on the board"
    assert not any(row.get("query_match") for row in rows[1:])


@pytest.mark.parametrize("other", LONGER)
def test_the_name_typed_is_pinned_when_it_is_priced_higher_too(other):
    """The order that was already right stays right."""
    rows = _card(_board(*OTHERS, "Marlow", other), "marlow")
    assert rows[0]["name"] == "Marlow" and rows[0]["matched_rank"] == 6


@pytest.mark.parametrize("other", LONGER[:4])
def test_a_longer_name_that_leads_the_card_does_not_stand_in_for_the_name_typed(other):
    """Before, the leader matched `marlow`, so nothing was pinned and Marlow was not on
    the card at all."""
    rows = _card(_board(other, *OTHERS, "Marlow"), "marlow")
    assert rows[0]["name"] == "Marlow" and rows[0]["matched_rank"] == 7


def test_the_dropdown_leads_with_the_name_typed_too():
    rows = _card(
        _board("Lakeside", "Marlow State", *OTHERS[1:], "Marlow"),
        "marlow",
        lean=True,
        limit=3,
    )
    assert rows[0]["name"] == "Marlow"


def test_a_nicknamed_competition_leaves_the_name_to_the_option():
    """`marlow march madness`: the title answers the nickname, `marlow` is the option's."""
    rows = _card(
        _board("Lakeside", "Marlow State", *OTHERS[1:], "Marlow"),
        "marlow march madness",
    )
    assert rows[0]["name"] == "Marlow"


def test_the_longer_name_typed_in_full_is_the_longer_name():
    board = _board("Lakeside", "Marlow", *OTHERS[1:], "Marlow State")
    assert _card(board, "marlow state")[0]["name"] == "Marlow State"
    # And of two that hold it, the one it names whole.
    wider = _board("Lakeside", "Marlow State Tech", *OTHERS[1:], "Marlow State")
    assert _card(wider, "marlow state")[0]["name"] == "Marlow State"


def test_part_of_the_name_typed_still_names_it_whole():
    """A reader mid-word: `marl` is part of the one word of "Marlow"."""
    rows = _card(_board("Lakeside", "Marlow State", *OTHERS[1:], "Marlow"), "marl")
    assert rows[0]["name"] == "Marlow"
    # Two one-word names that hold what was typed: the board's order, as before.
    both = _board("Lakeside", "Marlowe", *OTHERS[1:], "Marlow")
    assert _card(both, "marl")[0]["name"] == "Marlowe"


def test_the_name_spelled_out_comes_before_one_it_is_part_of():
    rows = _card(_board("Lakeside", "Marlowe", *OTHERS[1:], "Marlow"), "marlow")
    assert rows[0]["name"] == "Marlow"
    # And with no number for it, the longer word is not pinned in its place.
    prices = [0.3, 0.27, 0.24, 0.21, 0.18, 0.15, None]
    board = _board("Lakeside", "Marlowe", *OTHERS[1:], "Marlow", prices=prices)
    assert not any(row.get("query_match") for row in _card(board, "marlow"))


def test_two_words_typed_name_a_two_word_option_before_a_three_word_one():
    board = _board("Lakeside", "Dara Vane Jr.", *OTHERS[1:], "Dara Vane")
    assert _card(board, "dara vane")[0]["name"] == "Dara Vane"
    assert _card(board, "vane dara")[0]["name"] == "Dara Vane", "in either order"


def test_the_name_typed_with_no_number_pins_nothing_in_its_place():
    """Marlow is on the board and prints no price. Marlow State is not what was asked
    for, so the card is left as it was."""
    board = _board(
        "Lakeside",
        "Marlow State",
        *OTHERS[1:],
        "Marlow",
        prices=[0.3, 0.27, 0.24, 0.21, 0.18, 0.15, None],
    )
    assert (
        _search_query_matched_leg(board, board.outcomes, [], _terms("marlow"), set())
        is None
    )
    assert not any(row.get("query_match") for row in _card(board, "marlow"))
    # Withheld by the caller is the same.
    priced = _board("Lakeside", "Marlow State", *OTHERS[1:], "Marlow")
    assert (
        _search_query_matched_leg(priced, priced.outcomes, [], _terms("marlow"), {7})
        is None
    )


def test_the_name_typed_already_leading_is_not_pinned_again():
    board = _board("Marlow", "Marlow State", *OTHERS)
    assert (
        _search_query_matched_leg(
            board, board.outcomes, board.outcomes[:5], _terms("marlow"), set()
        )
        is None
    )


# --- what does not change -------------------------------------------------------------


def test_one_option_that_holds_the_word_is_pinned_as_before():
    """`chiefs`: no option is named "Chiefs", so the one that carries it is the match."""
    board = _board(
        *OTHERS,
        "Lakeside City",
        "Kansas City Chiefs",
        title="2030 Pro Football Champion",
    )
    rows = _card(board, "chiefs")
    assert rows[0]["name"] == "Kansas City Chiefs" and rows[0]["matched_rank"] == 7


def test_several_options_that_hold_the_word_and_none_named_by_it_keep_the_boards_order():
    """#10279's rule: of several matches, the first in the board's own order."""
    board = _board(*OTHERS, "Reed Vane", "Dara Vane", title="2030 Most Valuable Player")
    assert _card(board, "vane")[0]["name"] == "Reed Vane"
    swapped = _board(
        *OTHERS, "Dara Vane", "Reed Vane", title="2030 Most Valuable Player"
    )
    assert _card(swapped, "vane")[0]["name"] == "Dara Vane"


def test_a_search_the_title_answers_whole_is_untouched():
    board = _board("Lakeside", "Marlow State", *OTHERS[1:], "Marlow")
    assert (
        _search_query_matched_leg(
            board, board.outcomes, [], _terms("college basketball"), set()
        )
        is None
    )


@pytest.mark.parametrize(
    "name, typed, whole",
    [
        ("Marlow", "marlow", 2),
        ("MARLOW", "marlow", 2),
        ("Marlow", "marl", 1),
        ("Marlowe", "marlow", 1),
        ("Marlow State", "marlow", 0),
        ("North Marlow", "marlow", 0),
        ("Marlow (W)", "marlow", 0),
        ("Marlow-Reed", "marlow", 0),
        ("Marlow State", "marlow state", 2),
        ("Marlow State", "state marlow", 2),
        ("Marlow State", "marlow marlow", 0),  # each word answers a term of its own
        ("Marlow State Tech", "marlow state", 0),
        ("Kansas City Chiefs", "chiefs", 0),
        ("", "marlow", 0),
        (None, "marlow", 0),
    ],
)
def test_whose_whole_name_is_the_terms(name, typed, whole):
    assert _option_name_is_the_terms(name, _terms(typed)) == whole


def test_a_term_is_answered_by_the_word_search_treats_as_the_same():
    """A term carries its expansion; either names the word."""
    assert (
        _option_name_is_the_terms("Saint Marlow", [("st", "saint"), ("marlow", None)])
        == 2
    )
    assert (
        _option_name_is_the_terms(
            "Saint Marlow Tech", [("st", "saint"), ("marlow", None)]
        )
        == 0
    )


# --- a name with a hyphen, an apostrophe, a period or an accent inside it ------------------------
#
# Checker's replay. The search's own terms keep what stands inside a word: "marlow-reed"
# typed in full is ONE term. Read at every letter run, the name "Marlow-Reed" was two
# words, so it was no whole name, and neither was "Marlow-Reed State": the board's order
# decided again, and the longer option won whenever it was priced higher.

INSIDE = {
    "a hyphen": "Marlow-Reed",
    "a straight apostrophe": "O'Marlow",
    "a curved apostrophe": "O\u2019Marlow",
    "a period": "J.Marlow",
    "an accent, one character": "M\u00e1rlow",
    "an accent, letter and mark": "Ma\u0301rlow",
}


def _route_terms(text):
    """The typed words as the route makes its terms of them."""
    return [
        (term, None)
        for term in _strip_search_scaffolding(_clean_search_terms(text.split()))
    ]


def _punctuated(exact, *, longer_after, longer_leads, reverse, exact_price=0.05):
    longer = f"{exact} State" if longer_after else f"North {exact}"
    high, low = (0.5, 0.3) if longer_leads else (0.3, 0.5)
    rows = [(exact, exact_price), (longer, high), ("Lakeside", low)]
    if reverse:
        rows.reverse()
    market = _Market(
        TITLE, [_Outcome(at + 1, name, price) for at, (name, price) in enumerate(rows)]
    )
    return market, longer


def _registry(market, exact, longer, typed):
    """The two options tied to two separate things of the registry, both named."""
    from app.services.entity_registry import normalize_alias
    from app.utils.cu_entity_search import NamedEntity

    market.market_metadata = {
        "cu_entity_links": {"batch": "t", "title": [], "options": [11, 12]}
    }
    return (
        NamedEntity(11, typed, frozenset({normalize_alias(exact)})),
        NamedEntity(12, typed, frozenset({normalize_alias(longer)})),
    )


_REPLAY = [
    (longer_after, longer_leads, reverse, topic_first)
    for longer_after in (True, False)
    for longer_leads in (True, False)
    for reverse in (True, False)
    for topic_first in (True, False)
]


@pytest.mark.parametrize("exact", INSIDE.values(), ids=INSIDE.keys())
@pytest.mark.parametrize("lean", [False, True], ids=["card", "dropdown"])
@pytest.mark.parametrize(
    "tied", [False, True], ids=["by its words", "separate registry entities"]
)
def test_a_name_typed_in_full_with_a_mark_inside_it_is_the_option_pinned(
    exact, lean, tied
):
    """16 boards a form, on both surfaces: the exact name is priced lowest every time.
    Tying the two options to separate things of the registry changes nothing."""
    typed = exact.lower()
    for longer_after, longer_leads, reverse, topic_first in _REPLAY:
        market, longer = _punctuated(
            exact, longer_after=longer_after, longer_leads=longer_leads, reverse=reverse
        )
        text = f"march madness {typed}" if topic_first else f"{typed} march madness"
        rows = _build_search_top_outcomes(
            market,
            limit=3,
            lean=lean,
            withheld=None,
            query_terms=_route_terms(text),
            named_entities=_registry(market, exact, longer, typed) if tied else (),
        )
        case = (longer, longer_leads, reverse, text)
        assert rows[0]["name"] == exact, case
        if (
            not lean
        ):  # the card marks the option and its real place; the dropdown leads with it
            assert rows[0]["query_match"] is True and rows[0]["matched_rank"] == 3, case
        assert [row["name"] for row in rows].count(longer) == 1, case
        assert not any(row.get("query_match") for row in rows[1:]), case


@pytest.mark.parametrize("exact", INSIDE.values(), ids=INSIDE.keys())
@pytest.mark.parametrize("lean", [False, True], ids=["card", "dropdown"])
@pytest.mark.parametrize("how", ["unpriced", "withheld"])
@pytest.mark.parametrize(
    "tied", [False, True], ids=["by its words", "separate registry entities"]
)
def test_such_a_name_with_no_number_marks_no_other_option_as_the_match(
    exact, lean, how, tied
):
    """The second half of the replay: the exact option prints no price, and the longer
    one was marked as the match wherever it did not already lead."""
    typed = exact.lower()
    for longer_after, longer_leads, reverse, topic_first in _REPLAY:
        market, longer = _punctuated(
            exact,
            longer_after=longer_after,
            longer_leads=longer_leads,
            reverse=reverse,
            exact_price=None if how == "unpriced" else 0.05,
        )
        withheld = (
            {o.id for o in market.outcomes if o.name == exact}
            if how == "withheld"
            else None
        )
        text = f"march madness {typed}" if topic_first else f"{typed} march madness"
        rows = _build_search_top_outcomes(
            market,
            limit=3,
            lean=lean,
            withheld=withheld,
            query_terms=_route_terms(text),
            named_entities=_registry(market, exact, longer, typed) if tied else (),
        )
        case = (longer, longer_leads, reverse, text)
        assert not any(row.get("query_match") for row in rows), case
        # Nothing is moved to the head either: the rows stand in the board's own order.
        assert rows[0]["name"] == (longer if longer_leads else "Lakeside"), case


@pytest.mark.parametrize(
    "name, typed, whole",
    [
        ("Marlow-Reed", "marlow-reed", 2),
        (
            "Marlow-Reed",
            "marlow reed",
            2,
        ),  # typed without the hyphen: letter run by letter run
        ("Marlow-Reed", "reed marlow", 2),
        ("Marlow-Reed", "marlow", 0),  # part of its one word is not the whole name
        ("Marlow-Reed", "marl-reed", 0),
        (
            "Marlow-Reed.",
            "marlow-reed",
            2,
        ),  # punctuation at the name's edge is not the name
        ("(Marlow-Reed)", "marlow-reed", 2),
        ("Marlow-Reed State", "marlow-reed", 0),
        ("North Marlow-Reed", "marlow-reed", 0),
        ("O'Marlow", "o'marlow", 2),
        ("O'Marlow State", "o'marlow", 0),
        ("J.Marlow", "j.marlow", 2),
        ("J. Marlow", "j. marlow", 2),  # an edge period is dropped on both sides
        ("J. Marlow Jr.", "j. marlow", 0),
        ("M\u00e1rlow", "m\u00e1rlow", 2),
        ("Ma\u0301rlow", "ma\u0301rlow", 2),
        ("M\u00e1rlow", "ma\u0301rlow", 2),  # one spelling, composed either way
        ("M\u00e1rlow State", "m\u00e1rlow", 0),
        (
            "M\u00e1rlow",
            "marlow",
            0,
        ),  # the unaccented word does not spell it; as before
        ("Marlow (W)", "marlow", 0),
        ('"Marlow"', "marlow", 2),
    ],
)
def test_a_name_is_read_as_the_terms_are_made(name, typed, whole):
    assert _option_name_is_the_terms(name, _route_terms(typed)) == whole


def test_a_term_handed_over_with_its_edge_punctuation_is_read_without_it():
    assert _option_name_is_the_terms("Marlow", [("marlow?", None)]) == 2
    assert _option_name_is_the_terms("Marlow State", [("marlow?", None)]) == 0


def test_the_plain_words_reach_a_hyphenated_name_before_a_longer_one():
    board = _board("Lakeside", "Marlow-Reed State", *OTHERS[1:], "Marlow-Reed")
    assert _card(board, "marlow reed")[0]["name"] == "Marlow-Reed"
