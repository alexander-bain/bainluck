"""Fictional slate grades exercise agreement and each independent licence bar."""

import pytest

from app.utils.grouping_grade_agreement import compare_grouping_grades


def _slate(better, same, worse):
    grades = ["Better"] * better + ["Same"] * same + ["Worse"] * worse
    return {f"port-city-card-{i:02d}": grade for i, grade in enumerate(grades)}


def _fixed_grader(answers, calls):
    def grade(card_id):
        calls.append(card_id)
        return answers[card_id]

    return grade


def test_high_agreement_can_mask_opposite_judgments_of_two_cards():
    reference = _slate(17, 1, 2)
    candidate = dict(reference)
    better, worse = "port-city-card-00", "port-city-card-19"
    candidate[better], candidate[worse] = candidate[worse], candidate[better]

    result = compare_grouping_grades(reference, candidate)

    assert result == {
        "cards_compared": 20,
        "agreements": 18,
        "agreement_rate": 0.90,
        "pair_counts": {
            "Better": {"Better": 16, "Same": 0, "Worse": 1},
            "Same": {"Better": 0, "Same": 1, "Worse": 0},
            "Worse": {"Better": 1, "Same": 0, "Worse": 1},
        },
        "better_worse_disagreements": 2,
        "passes_licence_bars": {"reference": True, "candidate": True},
    }


@pytest.mark.parametrize(
    ("grades", "passes"),
    [
        ((19, 0, 0), False),
        ((17, 1, 2), True),
        ((16, 3, 1), False),
        ((17, 0, 3), False),
        ((18, 1, 2), True),
        ((18, 0, 3), False),
    ],
)
def test_candidate_must_meet_each_bar_independently(grades, passes):
    candidate = _slate(*grades)
    reference = _slate(len(candidate), 0, 0)
    result = compare_grouping_grades(reference, candidate)
    assert result["passes_licence_bars"] == {
        "reference": len(candidate) >= 20,
        "candidate": passes,
    }


def test_injected_grader_gets_each_card_id_once_in_order():
    reference = {"quill-b": "same", "quill-a": "better"}
    calls = []
    grader = _fixed_grader({"quill-a": " Better ", "quill-b": "worse"}, calls)

    result = compare_grouping_grades(reference, grader)

    assert calls == ["quill-a", "quill-b"]
    assert result["agreement_rate"] == 0.5
    assert result["pair_counts"]["Same"]["Worse"] == 1


@pytest.mark.parametrize(
    "candidate", [{}, {"vale": "Better"}, {"quill": "Same", "vale": "Worse"}]
)
def test_mismatched_card_ids_are_rejected(candidate):
    with pytest.raises(ValueError, match="same card IDs"):
        compare_grouping_grades({"quill": "Better"}, candidate)


def test_an_unrecognized_grade_is_rejected():
    with pytest.raises(ValueError, match="Better, Same, or Worse"):
        compare_grouping_grades({"quill": "Better"}, {"quill": "Skip"})


def test_empty_slate_has_no_agreement_rate_and_fails_both_licence_bars():
    result = compare_grouping_grades({}, {})
    assert result["agreements"] == 0
    assert result["agreement_rate"] is None
    assert result["passes_licence_bars"] == {"reference": False, "candidate": False}
