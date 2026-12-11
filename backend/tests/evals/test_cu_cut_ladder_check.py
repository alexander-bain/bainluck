import pytest

from scripts.cu_cut_ladder_check import has_same_measure_cut_ladder


@pytest.mark.parametrize(
    "labels",
    [
        ["At least 12%", "Above 14%", "≥ 16%"],
        ["At most 20", "Below 15", "Fewer than 10"],
        ["−3°C or above", "0°C or more", "2°C or higher"],
        ["1+ goal", "3+ goals", "5 goals or more"],
        ["Over $900k", "Over $1,000,000", "Over $1.2m"],
        ["Category 1 or above", "Category 3 or above"],
        ["Mara Quill, 3+ pts", "Mara Quill, 6+ pts"],
    ],
)
def test_recognizes_nested_cuts_independent_of_option_order(labels):
    assert has_same_measure_cut_ladder(labels)
    assert has_same_measure_cut_ladder(reversed(labels))


@pytest.mark.parametrize(
    "labels",
    [
        [],
        [None],
        ["Above 8"],
        ["Over 8", "Under 12"],
        ["↓ $8", "↓ $10", "↑ $12", "↑ $15"],
        ["Over 8 goals", "Over 12 points"],
        ["Red Pines over 8", "Blue Oaks over 12"],
        ["Mara Quill, 3+ pts", "Nico Dune, 6+ pts"],
        ["Over $1m", "Over $1,000,000"],
        ["Over 8", "Over 12", "Other"],
        ["8–10 inches", "11–13 inches"],
        ["April 12", "May 3"],
        ["Yes", "No"],
        ["5", "8", "12"],
    ],
)
def test_requires_one_measure_one_direction_and_distinct_thresholds(labels):
    assert not has_same_measure_cut_ladder(labels)


def test_bare_amounts_inherit_one_explicit_title_cut():
    amounts = ["$11", "$17", "$22"]
    assert has_same_measure_cut_ladder(
        amounts, market_title="Will Bayward Grain close above ___ on Friday?"
    )
    assert has_same_measure_cut_ladder(
        amounts, market_title="Will Bayward Grain close below ___ on Friday?"
    )
    assert not has_same_measure_cut_ladder(
        amounts, market_title="Where will Bayward Grain close on Friday?"
    )
    assert not has_same_measure_cut_ladder(
        amounts,
        market_title="Will Bayward Grain close above ___ or below ___ on Friday?",
    )
