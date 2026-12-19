"""Fictional headlines for the owner's private comparison deck."""

from itertools import count

import pytest

from app.utils import fun_choices as fc
from app.utils.fun_presentations import lineups

TITLES = [
    "Fenn Vale and Rue Finch engaged this year?",
    "Nim Grove & Sol Brook Engaged before 2041?",
    "Bea North and Ari Lake engaged in 2040?",
]


def markets(*titles, topic="people"):
    keys = (k for i in count() if fc.practice_key(k := f"fun:sample:grove-{i}"))
    return [fc.Market(next(keys), t, topic, "keep") for t in titles]


def test_distinct_lineup_preserves_exact_terms_and_filters_repeats():
    rows = markets(*TITLES)
    groups = lineups("one", rows, set())
    assert len(groups) == 1 and set(groups[0]) == set(rows)
    assert groups == lineups("one", rows[::-1], set())
    previous = {tuple(sorted(m.key for m in rows))}
    assert not lineups("two", rows, previous)
    assert not lineups("one", markets(*TITLES, topic="technology"), set())
    # The exception is local to this family. It cannot expand cross-topic pairs.
    assert not any(m.proposition() for m in rows)
    assert not lineups(
        "one", markets(*TITLES[:2], "Will Fenn Vale and Rue Finch be engaged?"), set()
    )


@pytest.mark.parametrize(
    "other",
    [
        "Rue Finch & Fenn Vale engaged by end of 2040?",
        "Will Fenn Vale and Rue Finch get engaged in 2042?",
        "Fenn Vale and Rue Finch Engaged by the end of 2043?",
        "Fenn Vale and Rue Finch engaged before 2039?",
        "Rue Finch and Fenn\u200b Vale engaged in 2042?",
    ],
)
def test_pair_is_one_subject_across_wording_order_and_deadlines(other):
    rows = markets(*TITLES[:2], other)
    assert not lineups("two", rows, set())
    assert len(lineups("two", markets(*TITLES[1:], other), set())[0]) == 3


@pytest.mark.parametrize(
    "bad",
    [
        "Moon Bay and Pine Hill engaged in talks?",
        "Moon Bay and Pine Hill engaged in 2040 or later?",
        "Moon Bay and Pine Hill engaged in 2040? By 2042?",
        "Moon Bay and Pine Hill not engaged in 2040?",
        "Moon Bay and Pine Hill Never Engaged This Year?",
        "Were Moon Bay and Pine Hill engaged in 2040?",
        "Moon Bay and Pine Hill Might Engaged This Year?",
        "Moon Bay and Pine Hill engaged in 2040",
        "Moon Bay and Pine Hill and Iris Cove engaged this year?",
        "Moon Bay and Moon Bay engaged in 2040?",
        "Moon Bay and an unnamed person engaged this year?",
        "Did Moon Bay and Pine Hill announce they were engaged in 2040?",
        "the city and the board engaged this year?",
        "Moon Bay or Pine Hill engaged in 2040?",
        "Moon Bay and Pine Hill engaged in 40?",
        "Moon Bay and Pine Hill engaged?",
        "Moon Bay and Pine Hill engaged by 70%?",
    ],
)
def test_malformed_or_ambiguous_headline_cannot_fill_the_third_place(bad):
    rows = markets(*TITLES[:2], bad)
    assert not lineups("two", rows, set())


@pytest.mark.parametrize("second_couple", [False, True])
def test_modifiers_cannot_turn_one_or_two_couples_into_a_lineup(second_couple):
    titles = [
        f"Fenn Vale and Rue Finch {word} Engaged This Year?"
        for word in ("Secretly", "Publicly", "Soon")
    ]
    if second_couple:
        titles[-1] = TITLES[1]
    rows = markets(*titles, *(f"Will pond {i} freeze?" for i in range(110)))
    for day in range(12):
        deck = fc.deck(str(day), rows, set(), [])
        assert len(deck) == 50
        assert all(len(side.markets) < 3 for x in deck for side in (x.left, x.right))


def test_ambiguous_third_word_is_skipped_instead_of_truncating_a_name():
    rows = markets(
        *TITLES,
        "Moon Bay and Pine Hill Soon Engaged This Year?",
        "Moon Bay and Pine Hill West Engaged This Year?",
    )
    (group,) = lineups("one", rows, set())
    assert set(group) == set(rows[:3])


@pytest.mark.parametrize("same_date", [True, False])
def test_single_name_and_title_case_modifier_cannot_supply_extra_couples(same_date):
    rows = markets(
        *(
            f"Fenn Vale and Rue {suffix} Engaged "
            + ("This Year?" if same_date else f"Before {2040 + i}?")
            for i, suffix in enumerate(("Secretly", "Publicly", "Soon"))
        ),
        *TITLES[1:],
    )
    for i in range(12):
        day = str(i)
        assert not lineups(day, rows[:3], set())
        assert not lineups(day, rows[:4], set())
        (group,) = lineups(day, rows, set())
        assert len(group) == 3 and set(rows[-2:]) <= set(group)
        assert lineups(day, rows[::-1], set()) == [group]


def test_short_and_full_phrases_conflict_in_either_order_but_keep_distinct_names():
    rows = markets(
        "Fenn Vale and Rue Soon engaged in 2041?",
        "Will Rue Finch and Fenn Vale get engaged in 2041?",
        "Will Fenn Vale and Rue Lake get engaged in 2042?",
        "Fenn Vale and Sol Finch engaged in 2043?",
    )
    for i in range(12):
        assert not lineups(str(i), [rows[0], rows[1], rows[3]], set())
        (group,) = lineups(str(i), rows[1:], set())
        assert set(group) == set(rows[1:])


def test_three_headlines_can_join_an_ordinary_proposition_in_the_dealt_card():
    fourth = "Will Piper Dew and Marlo Reed become engaged by 2041?"
    target = markets(*TITLES, fourth)
    fillers = [f"Will pond {i} freeze?" for i in range(110)]
    rows = markets(*TITLES, fourth, *fillers)
    deck = fc.deck("one", rows, set(), [])
    assert len(deck) == 50 and sum(bool(x.repeat_of) for x in deck) == 5
    lineups_shown = [
        m
        for x in deck
        if not x.repeat_of
        for m in (x.left, x.right)
        if len(m.markets) > 2
    ]
    assert len(lineups_shown) == 1
    assert set(lineups_shown[0].markets) == set(target)
    assert set(lineups_shown[0].card("Left")["titles"]) == {*TITLES, fourth}


def test_short_headlines_accept_middle_names_and_distinct_visible_marks():
    names = markets(
        "Élo Cedar and Nel Vale engaged in 2041?",
        "Elo Cedar and Nel Vale engaged by 2041?",
        "Rin Amber Dell and Ari O’Moss engaged by end of 2041?",
    )
    (group,) = lineups("one", names, set())
    assert set(group) == set(names)
    assert not lineups(
        "one",
        [
            *names[:2],
            fc.Market(
                names[2].key,
                "Will Nel Vale and E\u0301lo Cedar get engaged in 2043?",
                "people",
                "keep",
            ),
        ],
        set(),
    )


@pytest.mark.parametrize(
    "pattern",
    [
        "Zed Moor and Abe {} Engaged This Year?",
        "Will Fenn Vale and Rue Finch {} get engaged in 2041?",
        "Will Fenn Vale and Rue {} get engaged in 2041?",
        "Will Fenn Vale And Rue {} Get Engaged In 2041?",
        "Will Zed Moor & Abe {} become engaged in 2041?",
    ],
)
def test_a_modifier_at_either_partner_boundary_is_not_a_new_couple(pattern):
    modifiers = (
        ("Secretly", "Publicly", "Soon")
        if " Engaged " in pattern
        else ("secretly", "publicly", "finally")
    )
    rows = markets(*(pattern.format(word) for word in modifiers), *TITLES[1:])
    for i in range(12):
        day = str(i)
        assert not lineups(day, rows[:3], set())
        assert not lineups(day, rows[:4], set())
        (group,) = lineups(day, rows, set())
        assert len(group) == 3 and set(rows[-2:]) <= set(group)
        assert lineups(day, rows[::-1], set()) == [group]
