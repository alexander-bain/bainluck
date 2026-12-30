"""A finished NBA page gives every player line a result when the box score has the count (#16616).

The page finds the count by a phrase in the market's name. Polymarket writes
"3-Pointers Made"; the list of phrases had only "three pointers". So on Dec 23 no
three-pointer line of a finished game got a result: it kept its last number, or
left the page once that number reached the end of the scale.
"""

from types import SimpleNamespace

import pytest

from app.routes import events
from app.utils.game_prop_sources import NBA_EXTRA_STATS

BOX = {
    "points": 25.0, "rebounds": 9.0, "assists": 6.0,
    "steals": 2.0, "blocks": 1.0, "three pointers": 4.0,
}  # fmt: skip


def graded(name: str, side: str, line: float) -> tuple:
    event = SimpleNamespace(box_score_data={"players": {"Robin Example": BOX}})
    market = SimpleNamespace(
        name=name, external_id="0xabc", source="polymarket", status="open"
    )
    leg = SimpleNamespace(
        name=side, is_winner=None, resolution_source=None, current_probability=0.92
    )
    grade = events._grade_settled_prop(
        True,
        events._build_prop_grade_context(event),
        market,
        leg,
        line,
        side == "Under",
    )
    return grade["actual"], grade["hit"]


@pytest.mark.parametrize(
    "words, count",
    [
        ("Points", 25),
        ("Rebounds", 9),
        ("Assists", 6),
        ("Steals", 2),
        ("Blocks", 1),
        ("3-Pointers Made", 4),
    ],
)
def test_every_count_of_an_nba_page_gets_its_result(words, count):
    below, above = count - 0.5, count + 0.5
    name = "Robin Example: {} O/U {}"
    assert graded(name.format(words, below), "Over", below) == (count, True)
    assert graded(name.format(words, above), "Over", above) == (count, False)
    assert graded(name.format(words, above), "Under", above) == (count, True)
    assert graded(f"Somebody Else: {words} O/U {below}", "Over", below) == (None, None)


def test_every_spelling_the_page_can_type_it_can_also_grade():
    """The class: a count that gets its own name and place on the page needs its result too."""
    context = events._build_prop_grade_context(
        SimpleNamespace(box_score_data={"players": {"Robin Example": BOX}})
    )
    for spelling in NBA_EXTRA_STATS:
        market = SimpleNamespace(
            name=f"Robin Example: {spelling} O/U 1.5", external_id="0xabc"
        )
        keys = events._prop_stat_keys(market, context, BOX)
        assert keys and set(keys) <= set(BOX), spelling
