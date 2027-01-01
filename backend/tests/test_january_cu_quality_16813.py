"""Synthetic inputs for the January copy checker. No catalog or inbox needed."""

from copy import deepcopy

import pytest

from app.utils import derived_cu_review as review
from scripts.january_cu_quality import copy_faults


def _single(kind="one_of_two"):
    return {
        "card_kind": kind,
        "market_id": 1,
        "formula": {"outcome_a_id": 11, "outcome_b_id": 12},
        "prompt": "Between Ari Vale and Bea Lake, Ari Vale finishes ahead",
        "sub": "Ari Vale against Bea Lake in the Laurel Prize.",
    }


def _duel():
    def side(i, prompt, percent):
        return {
            "market_id": i,
            "outcome_id": i * 10,
            "seed_id": i,
            "citation": {"value": "Eastland"},
            "prompt": prompt,
            "percent": percent,
        }

    return {
        "card_kind": review.DUEL,
        "fact_key": "country",
        "fact_value": "Eastland",
        "hook": "Both are from Eastland.",
        "side_a": side(1, "Ari Vale wins the Laurel Prize", 34),
        "side_b": side(2, "Bea Lake wins the Cedar Cup", 45),
    }


@pytest.mark.parametrize("candidate", [_single(), _duel()])
def test_raw_candidate_matches_undated_preview_without_mutation(candidate):
    original = deepcopy(candidate)
    preview = review._draft(candidate, synthetic=False)["card"]
    assert "date_line" not in preview
    assert copy_faults(candidate) == copy_faults(preview, candidate) == set()
    assert candidate == original


def test_unpriced_rodeo_still_rejects_numbers_and_lean_language():
    assert "unsafe_copy" in copy_faults(dict(_single(), sub="The field has 23 entries."))
    assert "spoiler" in copy_faults(dict(_single(), sub="The forecast puts it at 45%."))


@pytest.mark.parametrize("side", ["side_a", "side_b"])
def test_both_raw_duel_claims_keep_their_spoiler_checks(side):
    candidate = _duel()
    candidate[side]["prompt"] = "Ari Vale wins by 34"
    assert "spoiler" in copy_faults(candidate)


def test_explicit_preview_is_checked_as_shown_instead_of_regenerated():
    candidate = _duel()
    preview = review._draft(candidate, synthetic=True)["card"]
    preview["preview_rows"][1]["label"] = "A clear favorite at 45%"
    assert "spoiler" in copy_faults(preview, candidate)
    assert not copy_faults(candidate)


def test_group_requires_its_private_answer_and_checks_it_against_copy():
    group = _single("group_by_fact")
    assert copy_faults(group) == {"missing_evidence"}
    group.update(answer_rp=34, prompt="A contender from Eastland wins the Laurel Prize")
    assert not copy_faults(group)
    group["sub"] = "The field has 34 entries."
    assert "spoiler" in copy_faults(group)


def test_missing_duel_price_or_preview_only_input_cannot_pass():
    candidate = _duel()
    preview = review._draft(candidate, synthetic=False)["card"]
    assert copy_faults(preview)
    del candidate["side_b"]["percent"]
    assert copy_faults(candidate) == {"missing_evidence"}
