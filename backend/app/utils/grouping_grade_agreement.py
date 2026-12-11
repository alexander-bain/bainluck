"""Compare two grouping exam graders on the same frozen card IDs."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from typing import Any

GRADES = ("Better", "Same", "Worse")


def _grade(value: str) -> str:
    grade = value.strip().capitalize() if isinstance(value, str) else ""
    if grade not in GRADES:
        raise ValueError("Each card needs a Better, Same, or Worse grade")
    return grade


def _passes_licence_bars(counts: Counter[str], size: int) -> bool:
    return (
        size >= 20
        and 100 * counts["Better"] >= 85 * size
        and 100 * counts["Worse"] <= 10 * size
    )


def compare_grouping_grades(
    reference: Mapping[str, str],
    candidate: Mapping[str, str] | Callable[[str], str],
) -> dict[str, Any]:
    """Return a reference-by-candidate matrix and independent licence results.

    A candidate function receives a card ID and can bind its own frozen deck.
    Missing or extra IDs are rejected so the agreement rate uses the full slate.
    An empty slate has an undefined agreement rate.
    """
    if isinstance(candidate, Mapping):
        if reference.keys() != candidate.keys():
            raise ValueError("Both graders must grade the same card IDs")
        grade_card = candidate.__getitem__
    else:
        grade_card = candidate

    pair_counts = {first: {second: 0 for second in GRADES} for first in GRADES}
    reference_counts: Counter[str] = Counter()
    candidate_counts: Counter[str] = Counter()
    for card_id in sorted(reference):
        first = _grade(reference[card_id])
        second = _grade(grade_card(card_id))
        pair_counts[first][second] += 1
        reference_counts[first] += 1
        candidate_counts[second] += 1

    size = len(reference)
    agreements = sum(pair_counts[grade][grade] for grade in GRADES)
    return {
        "cards_compared": size,
        "agreements": agreements,
        "agreement_rate": agreements / size if size else None,
        "pair_counts": pair_counts,
        "better_worse_disagreements": pair_counts["Better"]["Worse"]
        + pair_counts["Worse"]["Better"],
        "passes_licence_bars": {
            "reference": _passes_licence_bars(reference_counts, size),
            "candidate": _passes_licence_bars(candidate_counts, size),
        },
    }
