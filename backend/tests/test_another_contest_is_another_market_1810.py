"""#1810: two titles that name different things are two markets, however alike they read.

Discover, Search and the politics page show one card when two venues list the same market.
The rule scored shared words only, so "(Party)" beside "who wins", or one club beside
another, counted as the same market and a reader lost a card.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from app.tasks.clob_resolve import _name_concordance_ok
from app.utils.cross_source_matching import (
    QUESTION_CHANGING_TOKENS,
    _is_conservative_near_match,
    find_cross_source_markets,
    is_same_question,
)
from app.utils.discover_bundles import _comparison_title, fold_same_question_cards

# Each pair scores high enough on shared words alone: that was the fault.
OTHER_MARKETS = [
    # one side alone has a word that changes the contest
    ("2032 Presidential Election winner? (Party)", "Presidential Election Winner 2032"),
    ("Harbor Governor Election winner?", "Harbor Lieutenant Governor Election Winner"),
    (
        "Harbor Film Award Winner: Best Actor",
        "Harbor Film Award winner: Best Supporting Actor",
    ),
    ("Harbor Song Contest 2032 Winner", "Harbor Song Contest 2032: Jury Winner"),
    ("Harbor Senate Election Winner", "Harbor Senate Primary Election Winner"),
    ("Harbor Mayoral Election Winner", "Harbor Mayoral Runoff Election Winner"),
    (
        "Harbor Film Award: Best Actress in a Drama Film",
        "Harbor Film Award Nominations: Best Actress in a Drama Film",
    ),
    # each side names something the other does not
    (
        "Will the Harbor Owls make the 2031-32 Cup Playoffs?",
        "Will the Harbor Gulls make the 2031-32 Cup Playoffs?",
    ),
    (
        "Harbor Film Award Winner: Best Actor in a Drama Film",
        "Harbor Film Award Winner: Best Actress in a Drama Film",
    ),
    ("Next Harbor spy film: Actor cast as M", "Next Harbor spy film: Actor cast as Q"),
]

SAME_MARKET = [
    ("2031 Harbor Women's World Cup Champion", "Harbor Women's World Cup 2031 Winner"),
    (
        "Will the Harbor number be factored?",
        "Will the Harbor number be factored by...?",
    ),
    ("Harbor Presidential Election", "Harbor Presidential election winner?"),
    ("Which party will win the U.S. House?", "Which party will win the House?"),
    (
        "Harbor Lieutenant Governor winner?",
        "Harbor Lieutenant Governor Election Winner",
    ),
    (
        "2032 Presidential Election winner? (Party)",
        "Presidential Election Winner 2032 (Party)",
    ),
    (
        "Which company has the best Harbor model at the end of 2031?",
        "Which company will have the best Harbor model at the end of 2031?",
    ),
]


@pytest.mark.parametrize("left,right", OTHER_MARKETS)
def test_another_contest_is_not_the_same_market(left, right):
    assert _is_conservative_near_match(
        left, right
    ), "premise: shared words alone pair them"
    assert not is_same_question(left, right)
    assert not is_same_question(right, left)


@pytest.mark.parametrize("left,right", SAME_MARKET)
def test_one_market_in_two_wordings_still_pairs(left, right):
    assert is_same_question(left, right)
    assert is_same_question(right, left)


def _card(i: int, source: str, name: str, *outcomes) -> dict:
    return {
        "type": "futures",
        "data": {
            "id": i,
            "name": name,
            "source": source,
            "resolution_date": f"{date.today().year + 5}-11-07T00:00:00+00:00",
            "top_outcomes": [{"name": n, "probability": p} for n, p in outcomes],
        },
    }


@pytest.mark.parametrize("left,right", OTHER_MARKETS)
def test_discover_keeps_both_cards(left, right):
    cards = [
        _card(1, "kalshi", left, ("Mara Quill", 0.4), ("Tess Finch", 0.3)),
        _card(2, "polymarket", right, ("Yes", 0.6), ("No", 0.4)),
    ]
    for order in (cards, cards[::-1]):
        assert [c["data"]["id"] for c in fold_same_question_cards(order)] == [
            c["data"]["id"] for c in order
        ]


@pytest.mark.parametrize("left,right", SAME_MARKET)
def test_discover_still_shows_one_card_for_one_market(left, right):
    legs = (("Mara Quill", 0.4), ("Tess Finch", 0.3))
    cards = [_card(1, "kalshi", left, *legs), _card(2, "polymarket", right, *legs)]
    assert [c["data"]["id"] for c in fold_same_question_cards(cards)] == [1]


def test_only_a_note_that_changes_the_contest_survives_the_title_clean_up():
    party = {"name": "2032 Presidential Election winner? (Party)"}
    tennis = {"name": "2032 Men's Harbor Open Winner (Tennis)"}
    assert _comparison_title(party, tennis).endswith("(Party)")
    assert _comparison_title(tennis, party).endswith("Winner")


def test_the_spotlight_never_averages_two_contests():
    """The category pages print one number for a pair; it must be one market."""

    def market(i, source, name, p):
        return SimpleNamespace(
            id=i, source=source, name=name, status="open", outcomes=[], p=p
        )

    def row(m):
        return {
            "q": m.name,
            "prob": m.p,
            "src": m.source,
            "market_id": m.id,
            "top_outcomes": [{"name": "Yes", "prob": m.p}],
        }

    def pairs(left, right):
        rows = [market(1, "kalshi", left, 70), market(2, "polymarket", right, 20)]
        return find_cross_source_markets(rows, market_row_fn=row)

    for left, right in OTHER_MARKETS:
        assert pairs(left, right) == []
    assert len(pairs(*SAME_MARKET[1])) == 1


def test_settling_by_the_venues_own_id_is_not_changed():
    """`clob_resolve` compares one id's old and new name; there a new word is a rename."""
    old = "Will the Harbor Owls make the 2031-32 Cup Playoffs?"
    new = "Will the Harbor Gulls make the 2031-32 Cup Playoffs?"
    assert _name_concordance_ok(old, new)


def test_every_changing_word_works_alone():
    for word in QUESTION_CHANGING_TOKENS:
        plain = "Harbor Film Guild Award Season Winner 2031"
        assert not is_same_question(plain, f"{plain} {word}")
