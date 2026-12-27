"""Offline pack diversity checks with invented subjects and measures."""

import pytest

from app.utils.guess_day_rules import day_rule_faults, template_family_key


def _entry(**steps):
    return {"step_cards": steps}


def _card(slot, prompt, **extra):
    return {"id": slot, "kind": "four", "prompt": prompt, **extra}


def test_one_prop_per_day_across_entities_steps_and_rungs():
    first = _card("a", "How many lanterns will Elmvale guilds light by dawn?")
    second = _card(
        "b", "Round 2: HOW MANY lanterns will St. Vale’s guilds light before dusk?"
    )
    third = _card(
        "c", "Will Firth guilds light at least 3 lanterns this season?", kind="side"
    )
    assert day_rule_faults(_entry(easy=[third], medium=[first, second])) == [
        "repeated_template_family:c,a,b"
    ]


def test_threshold_position_and_number_do_not_change_a_template():
    one = _card("a", "Will Briny light 5 or more lanterns?")
    two = _card("b", "Will Elmvale light at least 8 lanterns?")
    assert template_family_key(
        _card("x", "Will Firth light 6+ lanterns?")
    ) == template_family_key(one)
    assert template_family_key(
        _card("y", "Will Vale light 4 lanterns?")
    ) == template_family_key(two)
    assert day_rule_faults(_entry(medium=[one, two])) == [
        "repeated_template_family:a,b"
    ]


def test_distinct_measures_and_actions_survive_with_identical_choice_labels():
    common = {"options": [{"label": "1+"}, {"label": "4+"}]}
    cards = [
        _card("a", "How many lanterns will Elmvale guilds light?", **common),
        _card("b", "How many lanterns will Firth guilds sell?", **common),
        _card("c", "How many torches will Vale guilds light?", **common),
    ]
    day = _entry(medium=cards)
    day["spares"] = {
        "medium": [_card("d", "How many lanterns will Dune guilds light?")]
    }
    assert day_rule_faults(day) == []


def test_single_source_fallback_and_short_copy_share_a_key():
    details = {1: {"name": "How many kites will Silver Rock fly in 2040?"}}
    one = _card("a", "Air festival", source={"market_id": 1})
    two = _card("b", "Spring festival", short="How many kites will Vale fly?")
    assert day_rule_faults(_entry(easy=[one], hard=[two]), details) == [
        "repeated_template_family:a,b"
    ]
    # A comparison of multiple sources is not a single constituent's prop.
    pair = _card(
        "c", "Which is likelier?", options=[{"market_id": 1}, {"market_id": 2}]
    )
    pair["kind"] = "versus"
    assert template_family_key(pair, details) is None


@pytest.mark.parametrize(
    "prompt",
    [
        None,
        "",
        "Will Vale finish?",
        "Which is more likely?",
        "How many lanterns?",
        "Will Festival Edition 12 happen?",
    ],
)
def test_missing_or_generic_copy_has_no_family(prompt):
    assert template_family_key(_card("a", prompt)) is None
