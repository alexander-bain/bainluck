"""Regression tests for #16316: roundup Yes-side selection and full membership.

Covers Checker #16316#issuecomment-8026575066 and Cloud B #14077#issuecomment-8026331033:
1. Favorite reversals (160/160): Yes/No members sorted by chance must display each entrant's
   own Yes probability before and after reversal (never the higher No/Yes price twice),
   across both full inputs and the slimmed grading cache helper in admin_ranking_eval.py.
2. Full membership (groups of size 2..8): preserve every member beyond slot 3 in both
   _slim_slate_candidate_for_label and feed_candidate_to_triage_card so all 3,600 slot 1-3
   and 2,700 slot 4-8 substitutions remain distinguishable (plus _market_keys parity).
All entrants and wording are strictly invented.
"""

from __future__ import annotations

import json
from itertools import permutations
from typing import Any

from app.routes.admin_ranking_eval import _slim_slate_candidate_for_label
from app.utils.daily_label_set import feed_candidate_to_triage_card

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


def _yes_no_member(
    mid: int,
    name: str,
    yes_pct: int,
    *,
    sort_desc: bool,
    with_rendered: bool,
    reverse_on_tie: bool = False,
) -> dict[str, Any]:
    no_pct = 100 - yes_pct
    yes_row: dict[str, Any] = {"name": "Yes", "probability": yes_pct / 100.0}
    no_row: dict[str, Any] = {"name": "No", "probability": no_pct / 100.0}
    if with_rendered:
        yes_row["rendered_percent"] = yes_pct
        no_row["rendered_percent"] = no_pct
    outcomes = [yes_row, no_row]
    outcomes.sort(
        key=lambda o: (o["probability"], (o["name"] == "No") if reverse_on_tie else (o["name"] == "Yes")),
        reverse=sort_desc,
    )
    return {
        "type": "futures",
        "data": {
            "id": mid,
            "name": name,
            "llm_sport_category": "entertainment",
            "top_outcomes": outcomes,
        },
    }


def _single_yes_member(mid: int, name: str, yes_pct: int, *, with_rendered: bool) -> dict[str, Any]:
    yes_row: dict[str, Any] = {"name": "Yes", "probability": yes_pct / 100.0}
    if with_rendered:
        yes_row["rendered_percent"] = yes_pct
    return {
        "type": "futures",
        "data": {
            "id": mid,
            "name": name,
            "llm_sport_category": "entertainment",
            "top_outcomes": [yes_row],
        },
    }


def _bundle(members: list[dict[str, Any]], *, bundle_id: str = "bundle:award:1-2") -> dict[str, Any]:
    bundle_data = {
        "title": "Harbor Arts Fest Best Musical",
        "category": "entertainment",
        "member_ids": [m["data"]["id"] for m in members],
        "items": members,
    }
    return {
        "type": "bundle",
        "item_key": bundle_id,
        "category": "entertainment",
        "title": "Harbor Arts Fest Best Musical",
        "card": {
            "type": "bundle",
            "data": bundle_data,
        },
    }


def _convert_full_and_cached(cand: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    full = feed_candidate_to_triage_card(json.loads(json.dumps(cand)))
    slimmed = _slim_slate_candidate_for_label(json.loads(json.dumps(cand)))
    cached = feed_candidate_to_triage_card(json.loads(json.dumps(slimmed)))
    assert full is not None
    assert cached is not None
    return full, cached


def test_favorite_reversals_keep_each_entrants_yes_probability_160_cases() -> None:
    reversals = 0
    for low_pct in range(10, 50):  # 40 values
        high_pct = 100 - low_pct
        for sort_desc in (True, False):  # 2 incoming outcome orders
            for with_rendered in (False, True):  # 2 price representations
                before = _bundle([
                    _yes_no_member(101, "Harbor Lights", high_pct, sort_desc=sort_desc, with_rendered=with_rendered),
                    _yes_no_member(102, "Beacon Street", low_pct, sort_desc=sort_desc, with_rendered=with_rendered),
                ])
                after = _bundle([
                    _yes_no_member(101, "Harbor Lights", low_pct, sort_desc=sort_desc, with_rendered=with_rendered),
                    _yes_no_member(102, "Beacon Street", high_pct, sort_desc=sort_desc, with_rendered=with_rendered),
                ])
                full_b, cached_b = _convert_full_and_cached(before)
                full_a, cached_a = _convert_full_and_cached(after)

                for item_b, item_a in ((full_b, full_a), (cached_b, cached_a)):
                    rows_b = [(r["label"], r["percent"]) for r in item_b["card"]["preview_rows"]]
                    rows_a = [(r["label"], r["percent"]) for r in item_a["card"]["preview_rows"]]
                    assert rows_b == [("Harbor Lights", high_pct), ("Beacon Street", low_pct)]
                    assert rows_a == [("Harbor Lights", low_pct), ("Beacon Street", high_pct)]
                    assert rows_b != rows_a
                reversals += 1
    assert reversals == 160

    # 80 single-affirmative controls (40 values x 2 representations)
    controls = 0
    for low_pct in range(10, 50):
        high_pct = 100 - low_pct
        for with_rendered in (False, True):
            b = _bundle([
                _single_yes_member(101, "Harbor Lights", high_pct, with_rendered=with_rendered),
                _single_yes_member(102, "Beacon Street", low_pct, with_rendered=with_rendered),
            ])
            a = _bundle([
                _single_yes_member(101, "Harbor Lights", low_pct, with_rendered=with_rendered),
                _single_yes_member(102, "Beacon Street", high_pct, with_rendered=with_rendered),
            ])
            full_b, cached_b = _convert_full_and_cached(b)
            full_a, cached_a = _convert_full_and_cached(a)
            assert [(r["label"], r["percent"]) for r in full_b["card"]["preview_rows"]] == [
                ("Harbor Lights", high_pct), ("Beacon Street", low_pct)
            ]
            assert [(r["label"], r["percent"]) for r in cached_a["card"]["preview_rows"]] == [
                ("Harbor Lights", low_pct), ("Beacon Street", high_pct)
            ]
            controls += 1
    assert controls == 80


def test_roundup_preserves_all_members_2_to_8_and_slots_4_to_8_substitutions() -> None:
    pairs = list(permutations(_INVENTED_ENTRANTS, 2))
    assert len(pairs) == 90

    slot_1_3_changed = 0
    slot_4_8_changed = 0

    for size in range(2, 9):
        for slot in range(size):
            for rep_a, rep_b in pairs:
                for reverse_order in (False, True):
                    base_a: list[dict[str, Any]] = []
                    base_b: list[dict[str, Any]] = []
                    for idx in range(size):
                        mid = 500 + idx
                        pct = 70 - idx * 5
                        if idx == slot:
                            base_a.append(_yes_no_member(mid, rep_a, pct, sort_desc=True, with_rendered=True))
                            base_b.append(_yes_no_member(mid, rep_b, pct, sort_desc=True, with_rendered=True))
                        else:
                            fixed_name = f"Entrant {idx + 1}"
                            base_a.append(_yes_no_member(mid, fixed_name, pct, sort_desc=True, with_rendered=True))
                            base_b.append(_yes_no_member(mid, fixed_name, pct, sort_desc=True, with_rendered=True))
                    if reverse_order:
                        base_a.reverse()
                        base_b.reverse()

                    bundle_key = f"bundle:award:size-{size}"
                    full_a, cached_a = _convert_full_and_cached(_bundle(base_a, bundle_id=bundle_key))
                    full_b, cached_b = _convert_full_and_cached(_bundle(base_b, bundle_id=bundle_key))

                    expected_keys = sorted(f"mid:{500 + i}" for i in range(size))
                    for item in (full_a, cached_a, full_b, cached_b):
                        assert len(item["card"]["preview_rows"]) == size
                        assert item["_market_keys"] == expected_keys

                    rows_full_a = [(r["label"], r["percent"]) for r in full_a["card"]["preview_rows"]]
                    rows_full_b = [(r["label"], r["percent"]) for r in full_b["card"]["preview_rows"]]
                    rows_cached_a = [(r["label"], r["percent"]) for r in cached_a["card"]["preview_rows"]]
                    rows_cached_b = [(r["label"], r["percent"]) for r in cached_b["card"]["preview_rows"]]

                    assert rows_full_a == rows_cached_a
                    assert rows_full_b == rows_cached_b
                    assert rows_full_a != rows_full_b
                    assert rows_cached_a != rows_cached_b

                    if slot < 3:
                        slot_1_3_changed += 1
                    else:
                        slot_4_8_changed += 1

    assert slot_1_3_changed == 3600
    assert slot_4_8_changed == 2700


def test_roundup_preserves_full_label_and_non_yes_no_first_outcome() -> None:
    long_prefix = "Will the 2027 Harbor Arts Fest Best Musical go: "
    assert len(long_prefix) == 48
    cand = _bundle([
        {
            "type": "futures",
            "data": {
                "id": 901,
                "name": f"{long_prefix}Harbor Lights?",
                "llm_sport_category": "entertainment",
                "top_outcomes": [
                    {"name": "Harbor Cast", "probability": 0.44, "rendered_percent": 44},
                    {"name": "Other Cast", "probability": 0.30, "rendered_percent": 30},
                ],
            },
        },
        _yes_no_member(902, f"{long_prefix}Beacon Street?", 39, sort_desc=True, with_rendered=True),
    ])
    full, cached = _convert_full_and_cached(cand)
    expected = [
        (f"{long_prefix}Harbor Lights? · Harbor Cast", 44),
        (f"{long_prefix}Beacon Street?", 39),
    ]
    assert [(r["label"], r["percent"]) for r in full["card"]["preview_rows"]] == expected
    assert [(r["label"], r["percent"]) for r in cached["card"]["preview_rows"]] == expected


def test_named_leader_swaps_stay_distinguishable_280_cases() -> None:
    """Cloud B #14077#issuecomment-8027141029: 280/280 named-leader swaps differ."""
    swaps = 0
    for size in range(2, 9):
        for slot in range(size):
            for reverse_order in (False, True):
                for lead_pct in (52, 61, 68, 74):
                    trail_pct = 100 - lead_pct
                    members_a: list[dict[str, Any]] = []
                    members_b: list[dict[str, Any]] = []
                    for idx in range(size):
                        mid = 700 + idx
                        name = f"Race {idx + 1}"
                        if idx == slot:
                            out_a = [
                                {"name": "Harbor Cast", "probability": lead_pct / 100.0, "rendered_percent": lead_pct},
                                {"name": "Beacon Cast", "probability": trail_pct / 100.0, "rendered_percent": trail_pct},
                            ]
                            out_b = [
                                {"name": "Beacon Cast", "probability": lead_pct / 100.0, "rendered_percent": lead_pct},
                                {"name": "Harbor Cast", "probability": trail_pct / 100.0, "rendered_percent": trail_pct},
                            ]
                        else:
                            out_a = out_b = [
                                {"name": "Yes", "probability": 0.55, "rendered_percent": 55},
                                {"name": "No", "probability": 0.45, "rendered_percent": 45},
                            ]
                        members_a.append({"type": "futures", "data": {"id": mid, "name": name, "llm_sport_category": "entertainment", "top_outcomes": out_a}})
                        members_b.append({"type": "futures", "data": {"id": mid, "name": name, "llm_sport_category": "entertainment", "top_outcomes": out_b}})
                    if reverse_order:
                        members_a.reverse()
                        members_b.reverse()
                    full_a, cached_a = _convert_full_and_cached(_bundle(members_a, bundle_id=f"bundle:named:{size}"))
                    full_b, cached_b = _convert_full_and_cached(_bundle(members_b, bundle_id=f"bundle:named:{size}"))
                    rows_fa = [(r["label"], r["percent"]) for r in full_a["card"]["preview_rows"]]
                    rows_fb = [(r["label"], r["percent"]) for r in full_b["card"]["preview_rows"]]
                    rows_ca = [(r["label"], r["percent"]) for r in cached_a["card"]["preview_rows"]]
                    rows_cb = [(r["label"], r["percent"]) for r in cached_b["card"]["preview_rows"]]
                    assert rows_fa == rows_ca
                    assert rows_fb == rows_cb
                    assert rows_fa != rows_fb
                    assert any(lbl.endswith("· Harbor Cast") for lbl, _ in rows_fa)
                    assert any(lbl.endswith("· Beacon Cast") for lbl, _ in rows_fb)
                    swaps += 1
    assert swaps == 280


def test_incomplete_and_lone_no_roundups_are_withheld_140_each() -> None:
    """Cloud B #14077#issuecomment-8027141029: withhold missing-price, empty, and lone-No groups."""
    checked = 0
    for size in range(2, 9):
        for slot in range(size):
            for reverse_order in (False, True):
                for mode in ("missing_yes_price", "empty_outcomes", "lone_no", "rendered_yes_only"):
                    members: list[dict[str, Any]] = []
                    for idx in range(size):
                        mid = 800 + idx
                        name = f"Entrant {idx + 1}"
                        if idx == slot:
                            if mode == "missing_yes_price":
                                outcomes: list[dict[str, Any]] = [
                                    {"name": "Yes", "probability": None, "rendered_percent": None},
                                    {"name": "No", "probability": 0.39, "rendered_percent": 39},
                                ]
                            elif mode == "empty_outcomes":
                                outcomes = []
                            elif mode == "lone_no":
                                outcomes = [
                                    {"name": "No", "probability": 0.39, "rendered_percent": 39},
                                ]
                            else:
                                outcomes = [
                                    {"name": "Yes", "probability": None, "rendered_percent": 61},
                                ]
                            members.append({"type": "futures", "data": {"id": mid, "name": name, "llm_sport_category": "entertainment", "top_outcomes": outcomes}})
                        else:
                            members.append(_yes_no_member(mid, name, 55, sort_desc=True, with_rendered=True))
                    if reverse_order:
                        members.reverse()
                    cand = _bundle(members, bundle_id=f"bundle:inc:{size}")
                    full = feed_candidate_to_triage_card(json.loads(json.dumps(cand)))
                    cached = feed_candidate_to_triage_card(
                        json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(cand)))))
                    )
                    if mode == "rendered_yes_only":
                        assert full is not None and cached is not None
                        assert len(full["card"]["preview_rows"]) == size
                        assert len(cached["card"]["preview_rows"]) == size
                    else:
                        assert full is None, f"Expected None for {mode} size={size} slot={slot}"
                        assert cached is None, f"Expected cached None for {mode} size={size} slot={slot}"
                checked += 1
    assert checked == 70


def test_structured_range_roundup_preserves_selected_rows_18_swaps() -> None:
    """Checker #16628#issuecomment-8027499589: 18/18 range swaps keep 65% and selected range."""
    subjects = ["Harbor Cup", "Beacon Prize", "Cedar Trophy"]
    ranges = ("0-10", "11-25", "26+")
    swaps = 0
    total_rows = 0

    for target_idx in range(3):
        for order in permutations(range(3)):
            def _make(swapped: bool) -> dict[str, Any]:
                items: list[dict[str, Any]] = []
                rows: list[dict[str, Any]] = []
                for idx in order:
                    mid = 900 + idx
                    probs = [0.15, 0.20, 0.65] if (swapped and idx == target_idx) else [0.15, 0.65, 0.20]
                    leader_i = probs.index(0.65)
                    items.append({
                        "type": "futures",
                        "data": {
                            "id": mid,
                            "name": subjects[idx],
                            "llm_sport_category": "entertainment",
                            "top_outcomes": [
                                {"name": ranges[i], "probability": probs[i], "rendered_percent": round(probs[i] * 100)}
                                for i in range(3)
                            ],
                        },
                    })
                    rows.append({
                        "market_id": mid,
                        "label": f"{subjects[idx]} · {ranges[leader_i]}",
                        "probability": probs[leader_i],
                        "rendered_percent": 65,
                    })
                cand = _bundle(items, bundle_id="bundle:ranges:900-902")
                cand["card"]["data"]["rows"] = rows
                return cand

            full_a, cached_a = _convert_full_and_cached(_make(False))
            full_b, cached_b = _convert_full_and_cached(_make(True))
            for item_a, item_b in ((full_a, full_b), (cached_a, cached_b)):
                ra = [(r["label"], r["percent"]) for r in item_a["card"]["preview_rows"]]
                rb = [(r["label"], r["percent"]) for r in item_b["card"]["preview_rows"]]
                assert ra != rb
                assert all(pct == 65 for _, pct in ra)
                assert all(pct == 65 for _, pct in rb)
                assert any(lbl == f"{subjects[target_idx]} · 11-25" for lbl, _ in ra)
                assert any(lbl == f"{subjects[target_idx]} · 26+" for lbl, _ in rb)
                assert item_a["_market_keys"] == ["mid:900", "mid:901", "mid:902"]
            total_rows += 6
            swaps += 1

    assert swaps == 18
    assert total_rows == 108


def test_threshold_ladder_matches_discover_rule_rung() -> None:
    """Checker #16628#issuecomment-8027499589: Above 60/70/80 picks Above 70 at 64%->55%, else Above 60."""
    def _film(mid: int, name: str, p60: int, p70: int, p80: int) -> dict[str, Any]:
        return {
            "type": "futures",
            "data": {
                "id": mid,
                "name": name,
                "llm_sport_category": "entertainment",
                "top_outcomes": [
                    {"name": "Above 60", "probability": p60 / 100.0, "rendered_percent": p60},
                    {"name": "Above 70", "probability": p70 / 100.0, "rendered_percent": p70},
                    {"name": "Above 80", "probability": p80 / 100.0, "rendered_percent": p80},
                ],
            },
        }

    full_64, cached_64 = _convert_full_and_cached(_bundle([
        _film(950, "Harbor Film", 81, 64, 24),
        _film(951, "Beacon Film", 81, 42, 24),
    ], bundle_id="bundle:films:950-951"))
    full_55, cached_55 = _convert_full_and_cached(_bundle([
        _film(950, "Harbor Film", 81, 55, 24),
        _film(951, "Beacon Film", 81, 42, 24),
    ], bundle_id="bundle:films:950-951"))
    full_49, cached_49 = _convert_full_and_cached(_bundle([
        _film(950, "Harbor Film", 81, 49, 24),
        _film(951, "Beacon Film", 81, 42, 24),
    ], bundle_id="bundle:films:950-951"))

    assert [(r["label"], r["percent"]) for r in full_64["card"]["preview_rows"]] == [
        ("Harbor Film · Above 70", 64),
        ("Beacon Film · Above 60", 81),
    ]
    assert cached_64["card"]["preview_rows"] == full_64["card"]["preview_rows"]
    assert [(r["label"], r["percent"]) for r in full_55["card"]["preview_rows"]] == [
        ("Harbor Film · Above 70", 55),
        ("Beacon Film · Above 60", 81),
    ]
    assert cached_55["card"]["preview_rows"] == full_55["card"]["preview_rows"]
    assert [(r["label"], r["percent"]) for r in full_49["card"]["preview_rows"]] == [
        ("Harbor Film · Above 60", 81),
        ("Beacon Film · Above 60", 81),
    ]
    assert cached_49["card"]["preview_rows"] == full_49["card"]["preview_rows"]


def test_member_id_mismatch_is_withheld() -> None:
    cand = _bundle([
        _yes_no_member(981, "Harbor Lights", 61, sort_desc=True, with_rendered=True),
        _yes_no_member(982, "Beacon Street", 39, sort_desc=True, with_rendered=True),
    ], bundle_id="bundle:mismatch:981-983")
    cand["card"]["data"]["member_ids"] = [981, 982, 983]
    assert feed_candidate_to_triage_card(json.loads(json.dumps(cand))) is None
    assert feed_candidate_to_triage_card(
        json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(cand)))))
    ) is None
