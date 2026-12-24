"""Regression tests for #16316: Discover roundup grading previews keep full member labels.

Reproduces Checker's #16316#issuecomment-8025828216 matrix: 10 invented entrants across all
90 ordered pairs in both input orders (180 runs) sharing a 48-character opening prefix,
plus character 48 / 49 / 120+ boundaries and JSON round-trip (initial display & review).
All entrants and wording are strictly invented.
"""

from __future__ import annotations

import json
from itertools import permutations
from typing import Any

import pytest

from app.utils.daily_label_set import feed_candidate_to_triage_card

_SHARED_PREFIX_48 = "Will the 2027 Harbor Arts Fest Best Musical go: "
assert len(_SHARED_PREFIX_48) == 48

_INVENTED_ENTRANTS = [
    "Harbor Lights",
    "Beacon Street",
    "Cedar Waltz",
    "Maple Choir",
    "Quarry Song",
    "Silver Ferry",
    "Lantern Pier",
    "Juniper Hall",
    "Alder Bridge",
    "Cinder Stage",
]


def _make_roundup_candidate(
    first_id: int,
    first_name: str,
    first_pct: float,
    second_id: int,
    second_name: str,
    second_pct: float,
) -> dict[str, Any]:
    return {
        "type": "bundle",
        "item_key": f"bundle:award:{min(first_id, second_id)}-{max(first_id, second_id)}",
        "category": "entertainment",
        "title": "Harbor Arts Fest Best Musical",
        "data": {
            "title": "Harbor Arts Fest Best Musical",
            "category": "entertainment",
            "member_ids": [first_id, second_id],
            "items": [
                {
                    "type": "futures",
                    "data": {
                        "id": first_id,
                        "name": first_name,
                        "llm_sport_category": "entertainment",
                        "top_outcomes": [
                            {"name": "Yes", "probability": first_pct, "rendered_percent": round(first_pct * 100)}
                        ],
                    },
                },
                {
                    "type": "futures",
                    "data": {
                        "id": second_id,
                        "name": second_name,
                        "llm_sport_category": "entertainment",
                        "top_outcomes": [
                            {"name": "Yes", "probability": second_pct, "rendered_percent": round(second_pct * 100)}
                        ],
                    },
                },
            ],
        },
    }


def test_two_member_roundup_keeps_all_180_ordered_entrant_names_and_keys() -> None:
    assert len(_INVENTED_ENTRANTS) == 10
    pairs = list(permutations(enumerate(_INVENTED_ENTRANTS, start=1), 2))
    assert len(pairs) == 90

    runs = 0
    for (id_a, entrant_a), (id_b, entrant_b) in pairs:
        name_a = f"{_SHARED_PREFIX_48}{entrant_a}?"
        name_b = f"{_SHARED_PREFIX_48}{entrant_b}?"
        expected_bundle_key = f"bundle:award:{min(id_a, id_b)}-{max(id_a, id_b)}"
        expected_market_keys = sorted([f"mid:{id_a}", f"mid:{id_b}"])

        for first, second in (
            ((id_a, name_a, 0.61), (id_b, name_b, 0.39)),
            ((id_b, name_b, 0.39), (id_a, name_a, 0.61)),
        ):
            candidate = _make_roundup_candidate(
                first[0], first[1], first[2], second[0], second[1], second[2]
            )
            item = feed_candidate_to_triage_card(candidate)
            assert item is not None
            assert item["item_key"] == expected_bundle_key
            assert item["_market_keys"] == expected_market_keys

            rows = item["card"]["preview_rows"]
            assert len(rows) == 2
            assert rows[0]["label"] == first[1]
            assert rows[1]["label"] == second[1]
            assert rows[0]["label"] != rows[1]["label"]
            assert entrant_a in rows[0]["label"] or entrant_a in rows[1]["label"]
            assert entrant_b in rows[0]["label"] or entrant_b in rows[1]["label"]

            # JSON round-trip mirrors initial display and completed/review reopen.
            reopened = json.loads(json.dumps(item))
            assert reopened["card"]["preview_rows"] == rows
            runs += 1

    assert runs == 180


@pytest.mark.parametrize("diff_pos", [48, 49, 125])
def test_roundup_member_label_boundary_preserves_difference(diff_pos: int) -> None:
    prefix = "M" * (diff_pos - 1)
    name_a = f"{prefix}A trailing context"
    name_b = f"{prefix}B trailing context"
    candidate = _make_roundup_candidate(101, name_a, 0.61, 102, name_b, 0.39)
    item = feed_candidate_to_triage_card(candidate)
    assert item is not None
    labels = [r["label"] for r in item["card"]["preview_rows"]]
    assert labels == [name_a, name_b]
    assert labels[0] != labels[1]
