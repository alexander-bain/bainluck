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
    """Checker #16628 & Cloud B #14077#8027912283: real compose_roundup_feed_item nested data.roundup.rows."""
    from datetime import datetime, timezone
    from app.utils.field_leaders import select_field_leaders
    from app.utils.roundup_containers import RoundupMembers, RoundupProducer, compose_roundup_feed_item

    now_utc = datetime(2025, 11, 5, 18, 0, 0, tzinfo=timezone.utc)
    res_iso = "2025-11-06T16:00:00Z"
    obs_iso = "2025-11-05T17:30:00Z"
    subjects = ["Harbor Bay", "Beacon Port", "Cedar Cove"]
    ranges = ("50°–51°", "52°–53°", "54°–55°")
    producer = RoundupProducer(
        slug="roundup-test-ranges",
        name="Invented Range Leaders",
        kind="field_leaders",
        category="weather",
        section_title="Invented ranges",
        footer="Invented footer.",
        produce=lambda _db: None,
    )
    swaps = 0
    total_rows = 0

    for target_idx in range(3):
        for order in permutations(range(3)):
            def _make(swapped: bool) -> dict[str, Any]:
                markets: list[dict[str, Any]] = []
                for idx in order:
                    mid = 900 + idx
                    probs = [0.15, 0.20, 0.65] if (swapped and idx == target_idx) else [0.15, 0.65, 0.20]
                    markets.append({
                        "id": mid,
                        "name": f"Highest temperature in {subjects[idx]} on Nov 6?",
                        "subject": subjects[idx],
                        "status": "open",
                        "source": "kalshi",
                        "category": "weather",
                        "mutually_exclusive": True,
                        "resolution_date": res_iso,
                        "prices_updated_at": obs_iso,
                        "outcomes": [
                            {"id": mid * 100 + i + 1, "name": ranges[i], "probability": probs[i], "observed_at": obs_iso}
                            for i in range(3)
                        ],
                    })
                members = select_field_leaders(markets, now=now_utc)
                assert isinstance(members, RoundupMembers)
                feed_item = compose_roundup_feed_item(producer, members)
                assert feed_item is not None
                # Confirm producer really nests rows at data.roundup.rows (not flat data.rows).
                assert "rows" not in feed_item["data"]
                assert len(feed_item["data"]["roundup"]["rows"]) == 3
                return {
                    "type": "bundle",
                    "item_key": feed_item["data"]["id"],
                    "category": "weather",
                    "title": feed_item["data"]["title"],
                    "card": feed_item,
                }

            full_a, cached_a = _convert_full_and_cached(_make(False))
            full_b, cached_b = _convert_full_and_cached(_make(True))
            for item_a, item_b in ((full_a, full_b), (cached_a, cached_b)):
                ra = [(r["label"], r["percent"]) for r in item_a["card"]["preview_rows"]]
                rb = [(r["label"], r["percent"]) for r in item_b["card"]["preview_rows"]]
                assert ra != rb
                assert all(pct == 65 for _, pct in ra)
                assert all(pct == 65 for _, pct in rb)
                assert any(lbl == f"{subjects[target_idx]} · 52°–53°" for lbl, _ in ra)
                assert any(lbl == f"{subjects[target_idx]} · 54°–55°" for lbl, _ in rb)
                assert item_a["_market_keys"] == ["mid:900", "mid:901", "mid:902"]
            total_rows += 6
            swaps += 1

    assert swaps == 18
    assert total_rows == 108


def test_paired_awards_roundup_is_withheld_from_grading() -> None:
    """Checker #16316#8028096200 & Cloud B #14077#8027869989: withhold paired awards lacking verified bindings."""
    from app.utils.awards_category_roundup import select_awards_category_roundup
    from app.utils.roundup_containers import RoundupMembers, RoundupProducer, compose_roundup_feed_item

    obs_iso = "2025-11-05T17:30:00Z"
    res_iso = "2025-11-20T23:00:00Z"
    films = [("Harbor Song", 0.45, 0.80), ("Beacon Waltz", 0.35, 0.64), ("Cedar Lantern", 0.20, 0.55)]
    winner_market = {
        "id": 9100,
        "name": "Harbor Awards: Best Drama Winner",
        "status": "open",
        "source": "kalshi",
        "category": "entertainment",
        "mutually_exclusive": True,
        "resolution_date": res_iso,
        "prices_updated_at": obs_iso,
        "outcomes": [
            {"id": 910001 + i, "name": name, "probability": win_p, "observed_at": obs_iso}
            for i, (name, win_p, _) in enumerate(films)
        ],
    }
    nom_markets = [
        {
            "id": 9101 + i,
            "name": f"Will {name} be nominated for Harbor Awards Best Drama?",
            "subject": name,
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "resolution_date": res_iso,
            "prices_updated_at": obs_iso,
            "outcomes": [
                {"id": (9101 + i) * 100 + 1, "name": "Yes", "probability": nom_p, "observed_at": obs_iso},
                {"id": (9101 + i) * 100 + 2, "name": "No", "probability": round(1.0 - nom_p, 4), "observed_at": obs_iso},
            ],
        }
        for i, (name, _, nom_p) in enumerate(films)
    ]
    members = select_awards_category_roundup(
        [winner_market, *nom_markets],
        ceremony="Harbor Awards",
        category_name="Best Drama",
        winner_market_ids=[9100],
        nomination_market_ids=[9101, 9102, 9103],
    )
    assert isinstance(members, RoundupMembers)
    producer = RoundupProducer(
        slug="roundup-test-paired-awards",
        name="Harbor Awards Best Drama",
        kind="awards_category_roundup",
        category="entertainment",
        section_title="Best Drama",
        footer="Invented footer.",
        produce=lambda _db: None,
    )
    feed_item = compose_roundup_feed_item(producer, members)
    assert feed_item is not None
    assert feed_item["data"]["roundup"]["rows"][0]["secondary_probability"] is not None
    cand = {
        "type": "bundle",
        "item_key": feed_item["data"]["id"],
        "category": "entertainment",
        "title": feed_item["data"]["title"],
        "card": feed_item,
    }
    assert feed_candidate_to_triage_card(json.loads(json.dumps(cand))) is None
    slimmed = _slim_slate_candidate_for_label(json.loads(json.dumps(cand)))
    assert feed_candidate_to_triage_card(json.loads(json.dumps(slimmed))) is None


def _threshold_film(
    mid: int,
    name: str,
    rungs: list[tuple[str, float, float, int | None]],
    *,
    top_limit: int = 3,
    with_heatmap: bool = True,
) -> dict[str, Any]:
    top_outcomes: list[dict[str, Any]] = []
    for label, _, prob, rendered in rungs[:top_limit]:
        row: dict[str, Any] = {"name": label, "probability": prob}
        if rendered is not None:
            row["rendered_percent"] = rendered
        top_outcomes.append(row)
    data: dict[str, Any] = {
        "id": mid,
        "name": name,
        "llm_sport_category": "entertainment",
        "top_outcomes": top_outcomes,
    }
    if with_heatmap:
        data["discover_card"] = {
            "suggested_format": "threshold_heatmap",
            "threshold_points": [
                {"label": label, "value": val, "probability": prob, "source": "outcome"}
                for label, val, prob, _ in rungs
            ],
        }
    return {"type": "futures", "data": data}


def test_threshold_ladder_matches_discover_rule_rung() -> None:
    """Checker #16628: Above 60/70/80 picks Above 70 at 64%->55%, else Above 60."""
    def _film(mid: int, name: str, p60: int, p70: int, p80: int) -> dict[str, Any]:
        return _threshold_film(mid, name, [
            ("Above 60", 60, p60 / 100.0, p60),
            ("Above 70", 70, p70 / 100.0, p70),
            ("Above 80", 80, p80 / 100.0, p80),
        ])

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


def test_five_level_threshold_ladder_tracks_fourth_rung_beyond_top_outcomes() -> None:
    """Checker #16628#8028040088: 23 distinct values for 4th rung 50..72 and switch at 49."""
    beacon = _threshold_film(961, "Beacon Film", [
        ("Above 60", 60, 0.81, 81),
        ("Above 70", 70, 0.42, 42),
        ("Above 80", 80, 0.24, 24),
    ])
    seen_values: list[int] = []
    for p70 in range(50, 73):
        harbor = _threshold_film(960, "Harbor Film", [
            ("Above 40", 40, 0.92, 92),
            ("Above 50", 50, 0.81, 81),
            ("Above 60", 60, 0.73, 73),
            ("Above 70", 70, p70 / 100.0, p70),
            ("Above 80", 80, 0.24, 24),
        ], top_limit=3)
        full, cached = _convert_full_and_cached(_bundle([harbor, beacon], bundle_id="bundle:films5:960-961"))
        assert [(r["label"], r["percent"]) for r in full["card"]["preview_rows"]] == [
            ("Harbor Film · Above 70", p70),
            ("Beacon Film · Above 60", 81),
        ]
        assert cached["card"]["preview_rows"] == full["card"]["preview_rows"]
        seen_values.append(full["card"]["preview_rows"][0]["percent"])
    assert len(set(seen_values)) == 23

    harbor_49 = _threshold_film(960, "Harbor Film", [
        ("Above 40", 40, 0.92, 92),
        ("Above 50", 50, 0.81, 81),
        ("Above 60", 60, 0.73, 73),
        ("Above 70", 70, 0.49, 49),
        ("Above 80", 80, 0.24, 24),
    ], top_limit=3)
    full_49, cached_49 = _convert_full_and_cached(_bundle([harbor_49, beacon], bundle_id="bundle:films5:960-961"))
    assert [(r["label"], r["percent"]) for r in full_49["card"]["preview_rows"]] == [
        ("Harbor Film · Above 60", 73),
        ("Beacon Film · Above 60", 81),
    ]
    assert cached_49["card"]["preview_rows"] == full_49["card"]["preview_rows"]


def test_threshold_raw_rounding_and_comparator_parity() -> None:
    """Cloud B #14077#8027912283: raw 0.499 (< 0.5), More than, trailing +, Below, and missing heatmap."""
    beacon = _threshold_film(971, "Beacon Film", [
        ("Above 60", 60, 0.81, 81),
        ("Above 70", 70, 0.42, 42),
        ("Above 80", 80, 0.24, 24),
    ])
    # Raw 0.499 printing 50 must NOT clear raw >= 0.5 threshold rule.
    raw_499 = _threshold_film(970, "Harbor Film", [
        ("Above 60", 60, 0.81, 81),
        ("Above 70", 70, 0.499, 50),
        ("Above 80", 80, 0.24, 24),
    ])
    f, c = _convert_full_and_cached(_bundle([raw_499, beacon], bundle_id="bundle:raw499:970-971"))
    assert f["card"]["preview_rows"][0] == {"label": "Harbor Film · Above 60", "percent": 81}
    assert c["card"]["preview_rows"] == f["card"]["preview_rows"]

    # "More than" and trailing "+" match FuturesCard AT_LEAST_RUNG_RE.
    more_than = _threshold_film(972, "Cedar Film", [
        ("More than 60", 60, 0.80, 80),
        ("More than 70", 70, 0.56, 56),
        ("More than 80", 80, 0.22, 22),
    ])
    trailing_plus = _threshold_film(973, "Maple Film", [
        ("60+", 60, 0.82, 82),
        ("70+", 70, 0.61, 61),
        ("80+", 80, 0.25, 25),
    ])
    f2, c2 = _convert_full_and_cached(_bundle([more_than, trailing_plus], bundle_id="bundle:atleast:972-973"))
    assert [(r["label"], r["percent"]) for r in f2["card"]["preview_rows"]] == [
        ("Cedar Film · More than 70", 56),
        ("Maple Film · 70+", 61),
    ]
    assert c2["card"]["preview_rows"] == f2["card"]["preview_rows"]

    # "Below" is NOT an at-least ladder; FuturesCompactRow keeps top_outcomes[0].
    below = _threshold_film(974, "Alder Film", [
        ("Below 80", 80, 0.78, 78),
        ("Below 70", 70, 0.58, 58),
        ("Below 60", 60, 0.20, 20),
    ])
    # Missing threshold_heatmap also keeps top_outcomes[0].
    no_heatmap = _threshold_film(975, "Juniper Film", [
        ("Above 60", 60, 0.81, 81),
        ("Above 70", 70, 0.64, 64),
        ("Above 80", 80, 0.24, 24),
    ], with_heatmap=False)
    f3, c3 = _convert_full_and_cached(_bundle([below, no_heatmap], bundle_id="bundle:fallback:974-975"))
    assert [(r["label"], r["percent"]) for r in f3["card"]["preview_rows"]] == [
        ("Alder Film · Below 80", 78),
        ("Juniper Film · Above 60", 81),
    ]
    assert c3["card"]["preview_rows"] == f3["card"]["preview_rows"]


def test_member_id_mismatch_substitution_and_duplicate_controls() -> None:
    def _check_both(cand: dict[str, Any], *, expected_none: bool) -> None:
        full = feed_candidate_to_triage_card(json.loads(json.dumps(cand)))
        cached = feed_candidate_to_triage_card(
            json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(cand)))))
        )
        if expected_none:
            assert full is None
            assert cached is None
        else:
            assert full is not None
            assert cached is not None

    # Missing member
    missing = _bundle([
        _yes_no_member(981, "Harbor Lights", 61, sort_desc=True, with_rendered=True),
        _yes_no_member(982, "Beacon Street", 39, sort_desc=True, with_rendered=True),
    ], bundle_id="bundle:mismatch:981-983")
    missing["card"]["data"]["member_ids"] = [981, 982, 983]
    _check_both(missing, expected_none=True)

    # Same-size substitution (items 981/982/983 vs member_ids 981/982/984)
    substituted = _bundle([
        _yes_no_member(981, "Harbor Lights", 61, sort_desc=True, with_rendered=True),
        _yes_no_member(982, "Beacon Street", 52, sort_desc=True, with_rendered=True),
        _yes_no_member(983, "Cedar Waltz", 44, sort_desc=True, with_rendered=True),
    ], bundle_id="bundle:sub:981-984")
    substituted["card"]["data"]["member_ids"] = [981, 982, 984]
    _check_both(substituted, expected_none=True)

    # Duplicated member in items
    dup_items = _bundle([
        _yes_no_member(981, "Harbor Lights", 61, sort_desc=True, with_rendered=True),
        _yes_no_member(981, "Harbor Lights", 61, sort_desc=True, with_rendered=True),
        _yes_no_member(982, "Beacon Street", 52, sort_desc=True, with_rendered=True),
    ], bundle_id="bundle:dupi:981-982")
    dup_items["card"]["data"]["member_ids"] = [981, 982]
    _check_both(dup_items, expected_none=True)

    # Duplicated member_ids entry
    dup_ids = _bundle([
        _yes_no_member(981, "Harbor Lights", 61, sort_desc=True, with_rendered=True),
        _yes_no_member(982, "Beacon Street", 52, sort_desc=True, with_rendered=True),
    ], bundle_id="bundle:dupm:981-982")
    dup_ids["card"]["data"]["member_ids"] = [981, 981, 982]
    _check_both(dup_ids, expected_none=True)

    # Duplicated row market_id in nested roundup.rows
    dup_rows = _bundle([
        _yes_no_member(981, "Harbor Lights", 61, sort_desc=True, with_rendered=True),
        _yes_no_member(982, "Beacon Street", 52, sort_desc=True, with_rendered=True),
    ], bundle_id="bundle:dupr:981-982")
    dup_rows["card"]["data"]["roundup"] = {
        "rows": [
            {"market_id": 981, "label": "Harbor Lights", "probability": 0.61, "rendered_percent": 61},
            {"market_id": 981, "label": "Beacon Street", "probability": 0.52, "rendered_percent": 52},
        ]
    }
    _check_both(dup_rows, expected_none=True)

    # Complete reordered member_ids control is RETAINED.
    reordered = _bundle([
        _yes_no_member(981, "Harbor Lights", 61, sort_desc=True, with_rendered=True),
        _yes_no_member(982, "Beacon Street", 52, sort_desc=True, with_rendered=True),
        _yes_no_member(983, "Cedar Waltz", 44, sort_desc=True, with_rendered=True),
    ], bundle_id="bundle:reord:981-983")
    reordered["card"]["data"]["member_ids"] = [983, 981, 982]
    _check_both(reordered, expected_none=False)


def test_date_bucket_ladder_and_title_named_deadline(monkeypatch: Any) -> None:
    """Cloud B #14077#8028654140: earliest upcoming date rung >= 0.5, or title-named deadline."""
    from datetime import datetime, timezone
    from app.utils import daily_label_set

    monkeypatch.setattr(
        daily_label_set,
        "utc_now",
        lambda: datetime(2025, 11, 5, 18, 0, 0, tzinfo=timezone.utc),
    )

    def _date_member(mid: int, title: str, p2: float) -> dict[str, Any]:
        rungs = [
            ("Nov 10, 2025", 20251110, 0.18),
            ("Nov 20, 2025", 20251120, p2),
            ("Nov 30, 2025", 20251130, 0.71),
            ("Dec 10, 2025", 20251210, 0.86),
        ]
        top_desc = sorted(
            [{"name": lbl, "probability": prob} for lbl, _, prob in rungs],
            key=lambda o: -o["probability"],
        )[:3]
        return {
            "type": "futures",
            "data": {
                "id": mid,
                "name": title,
                "llm_sport_category": "entertainment",
                "top_outcomes": top_desc,
                "discover_card": {
                    "suggested_format": "threshold_heatmap",
                    "threshold_points": [
                        {"label": lbl, "value": val, "probability": prob, "source": "date_bucket"}
                        for lbl, val, prob in rungs
                    ],
                },
            },
        }

    # No explicit deadline in title -> earliest upcoming rung >= 0.5 (Nov 30 at 71%, or Nov 20 at 54%).
    cand_below = _bundle([
        _date_member(991, "When will Harbor Fest open?", 0.42),
        _date_member(992, "When will Beacon Pier open by Nov 20?", 0.42),
    ], bundle_id="bundle:dates:991-992")
    full_b, cached_b = _convert_full_and_cached(cand_below)
    assert [(r["label"], r["percent"]) for r in full_b["card"]["preview_rows"]] == [
        ("When will Harbor Fest open? · Nov 30, 2025", 71),
        ("When will Beacon Pier open by Nov 20? · Nov 20, 2025", 42),
    ]
    assert cached_b["card"]["preview_rows"] == full_b["card"]["preview_rows"]

    cand_above = _bundle([
        _date_member(991, "When will Harbor Fest open?", 0.54),
        _date_member(992, "When will Beacon Pier open by Nov 20?", 0.54),
    ], bundle_id="bundle:dates:991-992")
    full_a, cached_a = _convert_full_and_cached(cand_above)
    assert [(r["label"], r["percent"]) for r in full_a["card"]["preview_rows"]] == [
        ("When will Harbor Fest open? · Nov 20, 2025", 54),
        ("When will Beacon Pier open by Nov 20? · Nov 20, 2025", 54),
    ]
    assert cached_a["card"]["preview_rows"] == full_a["card"]["preview_rows"]

    # 1st-position named deadline (Dec 10 at 86%) stays 86% while middle rung (Nov 20) moves 42% -> 54%;
    # 4th-position named deadline (Nov 10 outside top_outcomes[:3]) tracks 18% -> 32% across by/before/through.
    def _named_date_film(mid: int, title: str, p_first: float, p_second: float) -> dict[str, Any]:
        rungs = [
            ("Nov 10, 2025", 20251110, p_first),
            ("Nov 20, 2025", 20251120, p_second),
            ("Nov 30, 2025", 20251130, 0.71),
            ("Dec 10, 2025", 20251210, 0.86),
        ]
        top_desc = sorted(
            [{"name": lbl, "probability": prob} for lbl, _, prob in rungs],
            key=lambda o: -o["probability"],
        )[:3]
        return {
            "type": "futures",
            "data": {
                "id": mid,
                "name": title,
                "llm_sport_category": "entertainment",
                "top_outcomes": top_desc,
                "discover_card": {
                    "suggested_format": "threshold_heatmap",
                    "threshold_points": [
                        {"label": lbl, "value": val, "probability": prob, "source": "date_bucket"}
                        for lbl, val, prob in rungs
                    ],
                },
            },
        }

    for prep in ("by", "before", "through"):
        cand_1_lo = _bundle([
            _named_date_film(997, f"Will Harbor Film release {prep} Dec 10?", 0.18, 0.42),
            _named_date_film(998, f"Will Beacon Film release {prep} Nov 10?", 0.18, 0.42),
        ], bundle_id="bundle:named-dates:997-998")
        cand_1_hi = _bundle([
            _named_date_film(997, f"Will Harbor Film release {prep} Dec 10?", 0.32, 0.54),
            _named_date_film(998, f"Will Beacon Film release {prep} Nov 10?", 0.32, 0.54),
        ], bundle_id="bundle:named-dates:997-998")
        f_lo, c_lo = _convert_full_and_cached(cand_1_lo)
        f_hi, c_hi = _convert_full_and_cached(cand_1_hi)
        assert [(r["label"], r["percent"]) for r in f_lo["card"]["preview_rows"]] == [
            (f"Will Harbor Film release {prep} Dec 10? · Dec 10, 2025", 86),
            (f"Will Beacon Film release {prep} Nov 10? · Nov 10, 2025", 18),
        ]
        assert [(r["label"], r["percent"]) for r in f_hi["card"]["preview_rows"]] == [
            (f"Will Harbor Film release {prep} Dec 10? · Dec 10, 2025", 86),
            (f"Will Beacon Film release {prep} Nov 10? · Nov 10, 2025", 32),
        ]
        assert c_lo["card"]["preview_rows"] == f_lo["card"]["preview_rows"]
        assert c_hi["card"]["preview_rows"] == f_hi["card"]["preview_rows"]


def test_negated_restatement_and_shared_half_up_rounding() -> None:
    """Cloud B #14077#8028654140: leading No restatement + graded_card half-up rounding."""
    neg_member = {
        "type": "futures",
        "data": {
            "id": 993,
            "name": "Will Harbor Lights launch?",
            "llm_sport_category": "entertainment",
            "top_outcomes": [
                {"name": "No: Harbor Lights launch", "probability": 0.73, "rendered_percent": 73},
                {"name": "Harbor Lights launch", "probability": 0.27, "rendered_percent": 27},
            ],
        },
    }
    unrelated_prefix = {
        "type": "futures",
        "data": {
            "id": 994,
            "name": "Harbor rate move",
            "llm_sport_category": "economics",
            "top_outcomes": [
                {"name": "No change", "probability": 0.56, "rendered_percent": 56},
                {"name": "25 bps cut", "probability": 0.44, "rendered_percent": 44},
            ],
        },
    }
    full, cached = _convert_full_and_cached(_bundle([neg_member, unrelated_prefix], bundle_id="bundle:neg:993-994"))
    assert [(r["label"], r["percent"]) for r in full["card"]["preview_rows"]] == [
        ("Will Harbor Lights launch? · Harbor Lights launch", 27),
        ("Harbor rate move · No change", 56),
    ]
    assert cached["card"]["preview_rows"] == full["card"]["preview_rows"]

    # Generic question with leading negation preserves the affirmative name so swaps differ.
    dist_a = {
        "type": "futures",
        "data": {
            "id": 9941,
            "name": "Which studio distributes the film?",
            "llm_sport_category": "entertainment",
            "top_outcomes": [
                {"name": "No: Harbor Pictures", "probability": 0.71, "rendered_percent": 71},
                {"name": "Harbor Pictures", "probability": 0.29, "rendered_percent": 29},
            ],
        },
    }
    dist_b = {
        "type": "futures",
        "data": {
            "id": 9941,
            "name": "Which studio distributes the film?",
            "llm_sport_category": "entertainment",
            "top_outcomes": [
                {"name": "No: Beacon Studios", "probability": 0.71, "rendered_percent": 71},
                {"name": "Beacon Studios", "probability": 0.29, "rendered_percent": 29},
            ],
        },
    }
    fa, ca = _convert_full_and_cached(_bundle([dist_a, unrelated_prefix], bundle_id="bundle:dist:9941-994"))
    fb, cb = _convert_full_and_cached(_bundle([dist_b, unrelated_prefix], bundle_id="bundle:dist:9941-994"))
    assert fa["card"]["preview_rows"][0] == {"label": "Which studio distributes the film? · Harbor Pictures", "percent": 29}
    assert fb["card"]["preview_rows"][0] == {"label": "Which studio distributes the film? · Beacon Studios", "percent": 29}
    assert ca["card"]["preview_rows"] == fa["card"]["preview_rows"]
    assert cb["card"]["preview_rows"] == fb["card"]["preview_rows"]

    # Exact .5 values on a 4th rung outside top_outcomes[:3] round half-up (matching Web).
    beacon = _threshold_film(996, "Beacon Film", [
        ("Above 60", 60, 0.81, 81),
        ("Above 70", 70, 0.42, 42),
        ("Above 80", 80, 0.24, 24),
    ])
    for prob, expected_pct in ((0.565, 57), (0.575, 58), (0.585, 59), (0.605, 61), (0.625, 63), (0.645, 65)):
        harbor = _threshold_film(995, "Harbor Film", [
            ("Above 40", 40, 0.92, 92),
            ("Above 50", 50, 0.81, 81),
            ("Above 60", 60, 0.73, 73),
            ("Above 70", 70, prob, None),
            ("Above 80", 80, 0.24, 24),
        ], top_limit=3)
        f_r, c_r = _convert_full_and_cached(_bundle([harbor, beacon], bundle_id="bundle:halfup:995-996"))
        assert f_r["card"]["preview_rows"][0] == {"label": "Harbor Film · Above 70", "percent": expected_pct}
        assert c_r["card"]["preview_rows"] == f_r["card"]["preview_rows"]


def test_structured_rows_withhold_duplicate_outcome_id_and_missing_raw_prob() -> None:
    """Cloud B #14077#8028654140: duplicate outcome_id and missing raw probability withheld."""
    def _cand(rows: list[dict[str, Any]]) -> dict[str, Any]:
        c = _bundle([
            _yes_no_member(1001, "Harbor Bay", 60, sort_desc=True, with_rendered=True),
            _yes_no_member(1002, "Beacon Port", 55, sort_desc=True, with_rendered=True),
            _yes_no_member(1003, "Cedar Cove", 50, sort_desc=True, with_rendered=True),
        ], bundle_id="bundle:guard:1001-1003")
        c["card"]["data"]["roundup"] = {"rows": rows}
        return c

    dup_oid = _cand([
        {"market_id": 1001, "outcome_id": 77, "label": "Harbor Bay", "probability": 0.60, "rendered_percent": 60},
        {"market_id": 1002, "outcome_id": 77, "label": "Beacon Port", "probability": 0.55, "rendered_percent": 55},
        {"market_id": 1003, "outcome_id": 79, "label": "Cedar Cove", "probability": 0.50, "rendered_percent": 50},
    ])
    assert feed_candidate_to_triage_card(json.loads(json.dumps(dup_oid))) is None
    assert feed_candidate_to_triage_card(
        json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(dup_oid)))))
    ) is None

    missing_prob = _cand([
        {"market_id": 1001, "outcome_id": 81, "label": "Harbor Bay", "probability": None, "rendered_percent": 60},
        {"market_id": 1002, "outcome_id": 82, "label": "Beacon Port", "probability": 0.55, "rendered_percent": 55},
        {"market_id": 1003, "outcome_id": 83, "label": "Cedar Cove", "probability": 0.50, "rendered_percent": 50},
    ])
    assert feed_candidate_to_triage_card(json.loads(json.dumps(missing_prob))) is None
    assert feed_candidate_to_triage_card(
        json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(missing_prob)))))
    ) is None


def test_explicit_year_matching_and_ambiguous_yearless_withheld() -> None:
    """Coordinator #16628#8029541180 & Cloud B #14077#8029372905: match explicit year, withhold ambiguous."""
    def _year_cand(title: str, p_2025: float) -> dict[str, Any]:
        rungs = [
            ("Nov 10, 2025", 20251110, p_2025),
            ("Nov 20, 2025", 20251120, 0.42),
            ("Nov 30, 2025", 20251130, 0.71),
            ("Nov 10, 2026", 20261110, 0.86),
        ]
        top_desc = sorted(
            [{"name": lbl, "probability": prob} for lbl, _, prob in rungs],
            key=lambda o: -o["probability"],
        )[:3]
        return _bundle([
            {
                "type": "futures",
                "data": {
                    "id": 1010,
                    "name": title,
                    "llm_sport_category": "entertainment",
                    "top_outcomes": top_desc,
                    "discover_card": {
                        "suggested_format": "threshold_heatmap",
                        "threshold_points": [
                            {"label": lbl, "value": val, "probability": prob, "source": "date_bucket"}
                            for lbl, val, prob in rungs
                        ],
                    },
                },
            },
            _yes_no_member(1011, "Beacon Street", 55, sort_desc=True, with_rendered=True),
        ], bundle_id="bundle:years:1010-1011")

    for prep in ("by", "before", "through"):
        f_25, c_25 = _convert_full_and_cached(_year_cand(f"Will Harbor open {prep} Nov 10, 2025?", 0.32))
        f_26, c_26 = _convert_full_and_cached(_year_cand(f"Will Harbor open {prep} Nov 10, 2026?", 0.32))
        assert f_25["card"]["preview_rows"][0] == {"label": f"Will Harbor open {prep} Nov 10, 2025? · Nov 10, 2025", "percent": 32}
        assert f_26["card"]["preview_rows"][0] == {"label": f"Will Harbor open {prep} Nov 10, 2026? · Nov 10, 2026", "percent": 86}
        assert c_25["card"]["preview_rows"] == f_25["card"]["preview_rows"]
        assert c_26["card"]["preview_rows"] == f_26["card"]["preview_rows"]

        # Yearless title colliding across 2025 and 2026 is ambiguous -> withheld.
        amb = _year_cand(f"Will Harbor open {prep} Nov 10?", 0.32)
        assert feed_candidate_to_triage_card(json.loads(json.dumps(amb))) is None
        assert feed_candidate_to_triage_card(
            json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(amb)))))
        ) is None

    # Ordinal suffix ("th") on title or outcome, and compatible "By " prefix on outcome.
    ord_title_f, ord_title_c = _convert_full_and_cached(_year_cand("Will Harbor open by Nov 10th, 2025?", 0.32))
    assert ord_title_f["card"]["preview_rows"][0] == {"label": "Will Harbor open by Nov 10th, 2025? · Nov 10, 2025", "percent": 32}
    assert ord_title_c["card"]["preview_rows"] == ord_title_f["card"]["preview_rows"]

    ord_out_cand = _year_cand("Will Harbor open by Nov 10, 2025?", 0.32)
    ord_out_cand["card"]["data"]["items"][0]["data"]["discover_card"]["threshold_points"][0]["label"] = "By Nov 10th, 2025"
    ord_out_f, ord_out_c = _convert_full_and_cached(ord_out_cand)
    assert ord_out_f["card"]["preview_rows"][0] == {"label": "Will Harbor open by Nov 10, 2025? · By Nov 10th, 2025", "percent": 32}
    assert ord_out_c["card"]["preview_rows"] == ord_out_f["card"]["preview_rows"]

    # Explicit year matching no leg on a date-leg ladder -> withheld.
    no_year = _year_cand("Will Harbor open by Nov 10, 2029?", 0.32)
    assert feed_candidate_to_triage_card(json.loads(json.dumps(no_year))) is None
    assert feed_candidate_to_triage_card(
        json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(no_year)))))
    ) is None

    # "On or before" (inclusive) and "Prior to" (strict) match compatible qualifiers and withhold mismatches/absent years.
    def _prefixed_cand(title: str, prefix: str, p_target: float = 0.32) -> dict[str, Any]:
        rungs = [
            (f"{prefix} March 31, 2030", 20300331, 0.16),
            (f"{prefix} June 30, 2030", 20300630, p_target),
            (f"{prefix} October 15, 2030", 20301015, 0.71),
            (f"{prefix} December 31, 2030", 20301231, 0.86),
        ]
        top_desc = sorted([{"name": lbl, "probability": prob} for lbl, _, prob in rungs], key=lambda o: -o["probability"])[:3]
        return _bundle([
            {
                "type": "futures",
                "data": {
                    "id": 1030,
                    "name": title,
                    "llm_sport_category": "entertainment",
                    "top_outcomes": top_desc,
                    "discover_card": {
                        "suggested_format": "threshold_heatmap",
                        "threshold_points": [
                            {"label": lbl, "value": val, "probability": prob, "source": "date_bucket"}
                            for lbl, val, prob in rungs
                        ],
                    },
                },
            },
            _yes_no_member(1031, "Beacon Street", 55, sort_desc=True, with_rendered=True),
        ], bundle_id="bundle:qual:1030-1031")

    f_oob, c_oob = _convert_full_and_cached(_prefixed_cand("Will Harbor open by June 30, 2030?", "On or before"))
    assert f_oob["card"]["preview_rows"][0] == {"label": "Will Harbor open by June 30, 2030? · On or before June 30, 2030", "percent": 32}
    assert c_oob["card"]["preview_rows"] == f_oob["card"]["preview_rows"]

    f_pt, c_pt = _convert_full_and_cached(_prefixed_cand("Will Harbor open before June 30, 2030?", "Prior to"))
    assert f_pt["card"]["preview_rows"][0] == {"label": "Will Harbor open before June 30, 2030? · Prior to June 30, 2030", "percent": 32}
    assert c_pt["card"]["preview_rows"] == f_pt["card"]["preview_rows"]

    for bad_cand in (
        _prefixed_cand("Will Harbor open by June 30, 2035?", "On or before"),
        _prefixed_cand("Will Harbor open before June 30, 2035?", "Prior to"),
        _prefixed_cand("Will Harbor open by June 30, 2030?", "Prior to"),
        _prefixed_cand("Will Harbor open before June 30, 2030?", "On or before"),
        _prefixed_cand("Will Harbor open prior to June 30, 2031?", "Prior to"),
        _prefixed_cand("Will Harbor open on or before June 30, 2030?", "Before"),
    ):
        assert feed_candidate_to_triage_card(json.loads(json.dumps(bad_cand))) is None
        assert feed_candidate_to_triage_card(
            json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(bad_cand)))))
        ) is None

    # "on or before" and "prior to" IN THE QUESTION match inclusive/strict outcomes cleanly.
    f_q_oob, c_q_oob = _convert_full_and_cached(_prefixed_cand("Will Harbor open on or before June 30, 2030?", "On or before"))
    assert f_q_oob["card"]["preview_rows"][0] == {"label": "Will Harbor open on or before June 30, 2030? · On or before June 30, 2030", "percent": 32}
    assert c_q_oob["card"]["preview_rows"] == f_q_oob["card"]["preview_rows"]

    f_q_oobb, c_q_oobb = _convert_full_and_cached(_prefixed_cand("Will Harbor open on or before June 30, 2030?", "By"))
    assert f_q_oobb["card"]["preview_rows"][0] == {"label": "Will Harbor open on or before June 30, 2030? · By June 30, 2030", "percent": 32}
    assert c_q_oobb["card"]["preview_rows"] == f_q_oobb["card"]["preview_rows"]

    f_q_pt, c_q_pt = _convert_full_and_cached(_prefixed_cand("Will Harbor open prior to June 30, 2030?", "Prior to"))
    assert f_q_pt["card"]["preview_rows"][0] == {"label": "Will Harbor open prior to June 30, 2030? · Prior to June 30, 2030", "percent": 32}
    assert c_q_pt["card"]["preview_rows"] == f_q_pt["card"]["preview_rows"]

    # 16 monthly dates: repeat in next year sits past [:12] cut, but duplicate_date_month_days catches it before truncation.
    from app.utils.discover_card_archetypes import classify_discover_card_archetype

    monthly_outcomes = []
    months = [
        ("Jan", 2030), ("Feb", 2030), ("Mar", 2030), ("Apr", 2030),
        ("May", 2030), ("Jun", 2030), ("Jul", 2030), ("Aug", 2030),
        ("Sep", 2030), ("Oct", 2030), ("Nov", 2030), ("Dec", 2030),
        ("Jan", 2031), ("Feb", 2031), ("Mar", 2031), ("Apr", 2031),
    ]
    for i, (m_name, yr) in enumerate(months):
        monthly_outcomes.append({"name": f"{m_name} 15, {yr}", "probability": round(0.10 + i * 0.04, 4)})
    dc = classify_discover_card_archetype(
        name="Will Harbor open by Jan 15?",
        category="entertainment",
        outcomes=monthly_outcomes,
        outcome_count=len(monthly_outcomes),
        source_count=1,
        sources=["kalshi"],
    )
    assert dc.get("threshold_points_truncated") is True
    assert "jan 15" in (dc.get("duplicate_date_month_days") or [])
    long_cand = _bundle([
        {
            "type": "futures",
            "data": {
                "id": 1040,
                "name": "Will Harbor open by Jan 15?",
                "llm_sport_category": "entertainment",
                "top_outcomes": sorted(monthly_outcomes, key=lambda o: -o["probability"])[:3],
                "discover_card": dc,
            },
        },
        _yes_no_member(1041, "Beacon Street", 55, sort_desc=True, with_rendered=True),
    ], bundle_id="bundle:long:1040-1041")
    assert feed_candidate_to_triage_card(json.loads(json.dumps(long_cand))) is None
    assert feed_candidate_to_triage_card(
        json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(long_cand)))))
    ) is None

    # Older pre-fix capture (missing duplicate_date_month_days, outcome_count > served rungs) withholds yearless match.
    old_dc = {k: v for k, v in dc.items() if k not in ("duplicate_date_month_days", "threshold_points_truncated")}
    old_cand = _bundle([
        {
            "type": "futures",
            "data": {
                "id": 1042,
                "name": "Will Harbor open by Jan 15?",
                "llm_sport_category": "entertainment",
                "outcome_count": len(monthly_outcomes),
                "top_outcomes": sorted(monthly_outcomes, key=lambda o: -o["probability"])[:3],
                "discover_card": old_dc,
            },
        },
        _yes_no_member(1043, "Beacon Street", 55, sort_desc=True, with_rendered=True),
    ], bundle_id="bundle:old:1042-1043")
    assert feed_candidate_to_triage_card(json.loads(json.dumps(old_cand))) is None
    assert feed_candidate_to_triage_card(
        json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(old_cand)))))
    ) is None

    # "or earlier" / "or before" inclusive outcome suffixes match inclusive titles and withhold strict/absent years.
    def _suffixed_cand(title: str, suffix: str) -> dict[str, Any]:
        rungs = [
            (f"March 31, 2030 {suffix}", 20300331, 0.16),
            (f"June 30, 2030 {suffix}", 20300630, 0.32),
            (f"October 15, 2030 {suffix}", 20301015, 0.71),
            (f"December 31, 2030 {suffix}", 20301231, 0.86),
        ]
        top_desc = sorted([{"name": lbl, "probability": prob} for lbl, _, prob in rungs], key=lambda o: -o["probability"])[:3]
        return _bundle([
            {
                "type": "futures",
                "data": {
                    "id": 1044,
                    "name": title,
                    "llm_sport_category": "entertainment",
                    "top_outcomes": top_desc,
                    "discover_card": {
                        "suggested_format": "threshold_heatmap",
                        "threshold_points": [
                            {"label": lbl, "value": val, "probability": prob, "source": "date_bucket"}
                            for lbl, val, prob in rungs
                        ],
                    },
                },
            },
            _yes_no_member(1045, "Beacon Street", 55, sort_desc=True, with_rendered=True),
        ], bundle_id="bundle:suf:1044-1045")

    for suf in ("or earlier", "or before"):
        fs, cs = _convert_full_and_cached(_suffixed_cand("Will Harbor open by June 30, 2030?", suf))
        assert fs["card"]["preview_rows"][0] == {"label": f"Will Harbor open by June 30, 2030? · June 30, 2030 {suf}", "percent": 32}
        assert cs["card"]["preview_rows"] == fs["card"]["preview_rows"]
        for bad_s in (
            _suffixed_cand("Will Harbor open before June 30, 2030?", suf),
            _suffixed_cand("Will Harbor open by June 30, 2031?", suf),
        ):
            assert feed_candidate_to_triage_card(json.loads(json.dumps(bad_s))) is None
            assert feed_candidate_to_triage_card(
                json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(bad_s)))))
            ) is None

    # Absent yearless day (one day past date two), truncated missing week, and null-quoted matched deadline -> withheld.
    absent_day = _prefixed_cand("Will Harbor open by July 1?", "By")
    assert feed_candidate_to_triage_card(json.loads(json.dumps(absent_day))) is None
    assert feed_candidate_to_triage_card(
        json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(absent_day)))))
    ) is None

    # Truncated weekly ladder with duplicate_date_month_days=[] still withholds unmatched week 13 (May 29).
    trunc_missing = _bundle([
        {
            "type": "futures",
            "data": {
                "id": 1046,
                "name": "Will Harbor open by May 29?",
                "llm_sport_category": "entertainment",
                "outcome_count": 16,
                "top_outcomes": [
                    {"name": "Jun 19, 2030", "probability": 0.70},
                    {"name": "Jun 12, 2030", "probability": 0.66},
                    {"name": "Jun 5, 2030", "probability": 0.62},
                ],
                "discover_card": {
                    "suggested_format": "threshold_heatmap",
                    "threshold_points": [
                        {"label": "May 15, 2030", "value": 20300515, "probability": 0.50, "source": "date_bucket"},
                        {"label": "May 22, 2030", "value": 20300522, "probability": 0.54, "source": "date_bucket"},
                    ],
                    "threshold_points_truncated": True,
                    "duplicate_date_month_days": [],
                },
            },
        },
        _yes_no_member(1047, "Beacon Street", 55, sort_desc=True, with_rendered=True),
    ], bundle_id="bundle:weekmiss:1046-1047")
    assert feed_candidate_to_triage_card(json.loads(json.dumps(trunc_missing))) is None
    assert feed_candidate_to_triage_card(
        json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(trunc_missing)))))
    ) is None

    # Matched deadline whose quote is null (with or without explicit year) -> withheld.
    for null_title in ("Will Harbor open by June 30, 2030?", "Will Harbor open by June 30?"):
        null_cand = _prefixed_cand(null_title, "By")
        null_cand["card"]["data"]["items"][0]["data"]["discover_card"]["threshold_points"][1]["probability"] = None
        null_cand["card"]["data"]["items"][0]["data"]["top_outcomes"] = [
            {"name": "By December 31, 2030", "probability": 0.86},
            {"name": "By October 15, 2030", "probability": 0.71},
            {"name": "By March 31, 2030", "probability": 0.16},
        ]
        assert feed_candidate_to_triage_card(json.loads(json.dumps(null_cand))) is None
        assert feed_candidate_to_triage_card(
            json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(null_cand)))))
        ) is None

    # Month-only date_bucket choices (0 or 1 explicit day) with requested day filtered out -> withheld.
    for month_title in ("Will Harbor premiere before April 15, 2030?", "Will Harbor premiere before April 15?"):
        month_only = _bundle([
            {
                "type": "futures",
                "data": {
                    "id": 1048,
                    "name": month_title,
                    "llm_sport_category": "entertainment",
                    "top_outcomes": [
                        {"name": "Before October 2030", "probability": 0.82},
                        {"name": "Before July 2030", "probability": 0.55},
                        {"name": "Before June 2030", "probability": 0.40},
                    ],
                    "discover_card": {
                        "suggested_format": "threshold_heatmap",
                        "threshold_points": [
                            {"label": "Before January 2030", "value": 20300100, "probability": 0.15, "source": "date_bucket"},
                            {"label": "Before April 2030", "value": 20300400, "probability": 0.25, "source": "date_bucket"},
                            {"label": "Before June 2030", "value": 20300600, "probability": 0.40, "source": "date_bucket"},
                            {"label": "Before July 2030", "value": 20300700, "probability": 0.55, "source": "date_bucket"},
                            {"label": "Before October 2030", "value": 20301000, "probability": 0.82, "source": "date_bucket"},
                        ],
                    },
                },
            },
            _yes_no_member(1049, "Beacon Street", 55, sort_desc=True, with_rendered=True),
        ], bundle_id="bundle:monthonly:1048-1049")
        assert feed_candidate_to_triage_card(json.loads(json.dumps(month_only))) is None
        assert feed_candidate_to_triage_card(
            json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(month_only)))))
        ) is None


def test_slate_captured_at_pins_date_ladder_across_utc_midnight(monkeypatch: Any) -> None:
    """Checker #16628#8029684473 & Cloud B #14077#8029372905: UTC midnight never changes displayed card."""
    from datetime import datetime, timezone
    from app.utils import daily_label_set

    rungs = [
        ("Nov 1, 2025", 20251101, 0.18),
        ("Nov 5, 2025", 20251105, 0.54),
        ("Nov 30, 2025", 20251130, 0.71),
        ("Dec 10, 2025", 20251210, 0.86),
    ]
    cand = _bundle([
        {
            "type": "futures",
            "data": {
                "id": 1020,
                "name": "When will Harbor Fest premiere?",
                "llm_sport_category": "entertainment",
                "top_outcomes": sorted(
                    [{"name": lbl, "probability": prob} for lbl, _, prob in rungs],
                    key=lambda o: -o["probability"],
                )[:3],
                "discover_card": {
                    "suggested_format": "threshold_heatmap",
                    "threshold_points": [
                        {"label": lbl, "value": val, "probability": prob, "source": "date_bucket"}
                        for lbl, val, prob in rungs
                    ],
                },
            },
        },
        _yes_no_member(1021, "Beacon Street", 55, sort_desc=True, with_rendered=True),
    ], bundle_id="bundle:midnight:1020-1021")
    slate = {
        "captured_at": "2025-11-05T15:15:00Z",
        "served_order": [cand["item_key"]],
        "candidates": [cand],
    }

    monkeypatch.setattr(daily_label_set, "utc_now", lambda: datetime(2025, 11, 5, 23, 59, 59, tzinfo=timezone.utc))
    spec_before = daily_label_set.build_daily_triage_spec(slate, day_str="2025-11-05", today_str="2025-11-05", grader="g1", real_limit=1)

    monkeypatch.setattr(daily_label_set, "utc_now", lambda: datetime(2025, 11, 6, 0, 0, 1, tzinfo=timezone.utc))
    spec_after = daily_label_set.build_daily_triage_spec(slate, day_str="2025-11-05", today_str="2025-11-05", grader="g1", real_limit=1)

    real_before = [x for x in spec_before["real_items"] if x["card"]["preview_rows"]]
    real_after = [x for x in spec_after["real_items"] if x["card"]["preview_rows"]]
    assert len(real_before) == 1 and len(real_after) == 1
    assert real_before[0]["card"]["preview_rows"] == real_after[0]["card"]["preview_rows"]
    assert real_before[0]["card"]["preview_rows"][0] == {"label": "When will Harbor Fest premiere? · Nov 5, 2025", "percent": 54}


def test_as_percent_half_up_and_non_finite_across_non_roundup_callers() -> None:
    """claude[bot] review #6494649499: cover _as_percent rounding and non-finite handling on futures, event, and tournament."""
    from app.utils.daily_label_set import _as_percent

    assert _as_percent(0.565) == 57
    assert _as_percent(float("nan")) is None
    assert _as_percent(float("inf")) is None
    assert _as_percent(0.565, float("nan")) == 57

    fut = feed_candidate_to_triage_card({
        "type": "futures",
        "item_key": "futures:2001",
        "card": {
            "type": "futures",
            "data": {"id": 2001, "name": "Harbor Cup", "top_outcomes": [{"name": "Yes", "probability": 0.565}]},
        },
    })
    assert fut is not None and fut["card"]["preview_rows"][0]["percent"] == 57

    ev = feed_candidate_to_triage_card({
        "type": "event",
        "item_key": "event:2002",
        "card": {
            "type": "event",
            "data": {"id": 2002, "home_team": "Harbor", "away_team": "Beacon", "hero_probability": 0.565},
        },
    })
    assert ev is not None and ev["card"]["preview_rows"] == [
        {"label": "Beacon", "percent": 43},
        {"label": "Harbor", "percent": 57},
    ]

    trn = feed_candidate_to_triage_card({
        "type": "tournament",
        "item_key": "tournament:2003",
        "card": {
            "type": "tournament",
            "data": {"id": 2003, "name": "Harbor Open", "golfers": [{"name": "Alex P", "probability": 0.565}]},
        },
    })
    assert trn is not None and trn["card"]["preview_rows"][0]["percent"] == 57


def test_month_only_and_year_only_deadlines_and_numeric_control() -> None:
    """Checker #8033571325: month-only and year-only title deadlines pick the exact rung or withhold."""
    from app.utils.daily_label_set import _AMBIGUOUS_DATE_LEG, _title_named_date_leg

    # Month-only ladder + shifted months (priced, missing, null)
    for shift_labels, title, target_label in (
        (
            [
                ("Before January 2030", 20300100, 0.15),
                ("Before April 2030", 20300400, 0.30),
                ("Before June 2030", 20300600, 0.40),
                ("Before July 2030", 20300700, 0.55),
                ("Before October 2030", 20301000, 0.82),
            ],
            "Will Ashfern premiere before April 2030?",
            "Before April 2030",
        ),
        (
            [
                ("Before April 2030", 20300400, 0.15),
                ("Before July 2030", 20300700, 0.30),
                ("Before September 2030", 20300900, 0.40),
                ("Before October 2030", 20301000, 0.55),
                ("Before January 2031", 20310100, 0.82),
            ],
            "Will Ashfern premiere before July 2030?",
            "Before July 2030",
        ),
    ):
        pts = [{"label": l, "value": v, "probability": p, "source": "date_bucket"} for l, v, p in shift_labels]
        top3 = [{"name": l, "probability": p} for l, _, p in reversed(shift_labels[-3:])]
        leg = _title_named_date_leg(top3, title, {"threshold_points": pts}, outcome_count=len(pts))
        assert leg is not None and leg is not _AMBIGUOUS_DATE_LEG
        assert leg["name"] == target_label and leg["probability"] == 0.30

        # Missing target -> withhold
        missing_pts = [pt for pt in pts if pt["label"] != target_label]
        assert (
            _title_named_date_leg(top3, title, {"threshold_points": missing_pts}, outcome_count=len(missing_pts))
            is _AMBIGUOUS_DATE_LEG
        )

        # Null-priced target -> withhold
        null_pts = [{**pt, "probability": None} if pt["label"] == target_label else pt for pt in pts]
        assert (
            _title_named_date_leg(top3, title, {"threshold_points": null_pts}, outcome_count=len(null_pts))
            is _AMBIGUOUS_DATE_LEG
        )

    # Annual ladder (prefixed and bare years)
    for prefix in ("Before ", ""):
        yr_pts = [
            {"label": f"{prefix}{y}", "value": y * 10000 + 100, "probability": p, "source": "date_bucket"}
            for y, p in ((2029, 0.15), (2030, 0.30), (2031, 0.40), (2032, 0.55), (2033, 0.82))
        ]
        yr_top3 = [{"name": pt["label"], "probability": pt["probability"]} for pt in reversed(yr_pts[-3:])]
        leg = _title_named_date_leg(
            yr_top3, "Will Ashfern premiere before 2030?", {"threshold_points": yr_pts}, outcome_count=5
        )
        assert leg is not None and leg is not _AMBIGUOUS_DATE_LEG
        assert leg["probability"] == 0.30

        missing_yr = [pt for pt in yr_pts if "2030" not in pt["label"]]
        assert (
            _title_named_date_leg(yr_top3, "Will Ashfern premiere before 2030?", {"threshold_points": missing_yr}, outcome_count=4)
            is _AMBIGUOUS_DATE_LEG
        )
        null_yr = [{**pt, "probability": None} if "2030" in pt["label"] else pt for pt in yr_pts]
        assert (
            _title_named_date_leg(yr_top3, "Will Ashfern premiere before 2030?", {"threshold_points": null_yr}, outcome_count=5)
            is _AMBIGUOUS_DATE_LEG
        )

    # >12 numeric threshold ladder mentioning "by 2030" must NOT withhold.
    numeric_pts = [{"label": f"Above {i * 10}", "value": i * 10, "probability": 0.5, "source": "threshold"} for i in range(1, 14)]
    assert (
        _title_named_date_leg(
            [{"name": "Above 100", "probability": 0.6}],
            "Will Harbor hit a record by 2030?",
            {"threshold_points": numeric_pts, "threshold_points_truncated": True},
            outcome_count=13,
        )
        is None
    )


def test_duplicate_month_only_flag_for_over_12_rungs() -> None:
    """Multi-year month-only ladders over 12 rungs record duplicate yearless months."""
    from app.utils.discover_card_archetypes import classify_discover_card_archetype

    outcomes = [
        {"name": f"Before {m} {y}", "probability": min(0.95, 0.05 + i * 0.06)}
        for i, (m, y) in enumerate(
            [
                ("January", 2030), ("February", 2030), ("March", 2030), ("April", 2030),
                ("May", 2030), ("June", 2030), ("July", 2030), ("August", 2030),
                ("September", 2030), ("October", 2030), ("November", 2030), ("December", 2030),
                ("January", 2031), ("February", 2031),
            ]
        )
    ]
    dc = classify_discover_card_archetype(name="When will Ashfern launch?", outcomes=outcomes)
    assert dc.get("threshold_points_truncated") is True
    assert "month:jan" in dc.get("duplicate_date_month_days", [])
    assert "month:feb" in dc.get("duplicate_date_month_days", [])


def test_yearless_rung_placed_outside_requested_year_is_withheld() -> None:
    """Cloud B #14077#8033390817: yearless earlier-year rung must not match a later requested year."""
    from app.utils.daily_label_set import _AMBIGUOUS_DATE_LEG, _title_named_date_leg

    base_pts = [
        {"label": "March 10", "value": 20300310, "probability": 0.12, "source": "date_bucket"},
        {"label": "January 15, 2031", "value": 20310115, "probability": 0.35, "source": "date_bucket"},
        {"label": "June 1, 2031", "value": 20310601, "probability": 0.53, "source": "date_bucket"},
        {"label": "August 1, 2031", "value": 20310801, "probability": 0.69, "source": "date_bucket"},
        {"label": "December 1, 2031", "value": 20311201, "probability": 0.77, "source": "date_bucket"},
    ]
    top3 = [{"name": pt["label"], "probability": pt["probability"]} for pt in reversed(base_pts[-3:])]
    title = "Will Northern Clock premiere by March 10, 2031?"

    # Absent 2031 target -> withhold (never pick March 10 at 12%)
    assert (
        _title_named_date_leg(top3, title, {"threshold_points": base_pts}, outcome_count=5)
        is _AMBIGUOUS_DATE_LEG
    )

    # Same withholding via chronological order even when `value` is omitted
    no_val_pts = [{k: v for k, v in pt.items() if k != "value"} for pt in base_pts]
    assert (
        _title_named_date_leg(top3, title, {"threshold_points": no_val_pts}, outcome_count=5)
        is _AMBIGUOUS_DATE_LEG
    )

    # Incompatible strict 2031 option -> still withhold
    incompat_pts = [*base_pts[:2], {"label": "Before March 10, 2031", "value": 20310310, "probability": 0.44, "source": "date_bucket"}, *base_pts[2:]]
    assert (
        _title_named_date_leg(top3, title, {"threshold_points": incompat_pts}, outcome_count=6)
        is _AMBIGUOUS_DATE_LEG
    )

    # Exact compatible 2031 option -> wins
    exact_pts = [*base_pts[:2], {"label": "By March 10, 2031", "value": 20310310, "probability": 0.44, "source": "date_bucket"}, *base_pts[2:]]
    leg = _title_named_date_leg(top3, title, {"threshold_points": exact_pts}, outcome_count=6)
    assert leg is not None and leg is not _AMBIGUOUS_DATE_LEG
    assert leg["name"] == "By March 10, 2031" and leg["probability"] == 0.44

    # All-yearless ladder with anchor 2000 sentinel -> still matches explicit title year
    yearless_pts = [
        {"label": "September 30", "value": 20000930, "probability": 0.29, "source": "date_bucket"},
        {"label": "October 31", "value": 20001031, "probability": 0.64, "source": "date_bucket"},
    ]
    yl_leg = _title_named_date_leg(
        [{"name": "October 31", "probability": 0.64}, {"name": "September 30", "probability": 0.29}],
        "Will Harbor open by September 30, 2026?",
        {"threshold_points": yearless_pts},
        outcome_count=2,
    )
    assert yl_leg is not None and yl_leg is not _AMBIGUOUS_DATE_LEG
    assert yl_leg["probability"] == 0.29


def test_iso_day_first_and_slash_date_notations() -> None:
    """Cloud B #14077#8034058124 & Checker #16628#8034151346: ISO, day-first, and slash dates match or withhold."""
    from app.utils.daily_label_set import _AMBIGUOUS_DATE_LEG, _title_named_date_leg

    for prep, out_prefix in (("before", "Before"), ("prior to", "Before"), ("by", "By"), ("through", "By"), ("on or before", "By")):
        pts = [
            {"label": f"{out_prefix} 2031", "value": 20310100, "probability": 0.12, "source": "date_bucket"},
            {"label": f"{out_prefix} April 2031", "value": 20310400, "probability": 0.25, "source": "date_bucket"},
            {"label": f"{out_prefix} April 15, 2031", "value": 20310415, "probability": 0.33, "source": "date_bucket"},
            {"label": f"{out_prefix} June 2031", "value": 20310600, "probability": 0.45, "source": "date_bucket"},
            {"label": f"{out_prefix} September 2031", "value": 20310900, "probability": 0.63, "source": "date_bucket"},
            {"label": f"{out_prefix} 2032", "value": 20320100, "probability": 0.82, "source": "date_bucket"},
        ]
        top3 = [{"name": pt["label"], "probability": pt["probability"]} for pt in reversed(pts[-3:])]
        for date_str in ("April 15, 2031", "2031-04-15", "15 April 2031", "15th April 2031", "4/15/2031", "04/15/2031", "4/15/31", "04/15/31", "15/4/31", "4-15-31"):
            title = f"Will Northern Clock premiere {prep} {date_str}?"
            leg = _title_named_date_leg(top3, title, {"threshold_points": pts}, outcome_count=6)
            assert leg is not None and leg is not _AMBIGUOUS_DATE_LEG
            assert leg["probability"] == 0.33, (prep, date_str, leg)

            upd = [{**pt, "probability": 0.39} if "April 15, 2031" in pt["label"] else pt for pt in pts]
            leg_u = _title_named_date_leg(top3, title, {"threshold_points": upd}, outcome_count=6)
            assert leg_u is not None and leg_u is not _AMBIGUOUS_DATE_LEG and leg_u["probability"] == 0.39

            missing = [pt for pt in pts if "April 15, 2031" not in pt["label"]]
            assert _title_named_date_leg(top3, title, {"threshold_points": missing}, outcome_count=5) is _AMBIGUOUS_DATE_LEG

            null_pts = [{**pt, "probability": None} if "April 15, 2031" in pt["label"] else pt for pt in pts]
            assert _title_named_date_leg(top3, title, {"threshold_points": null_pts}, outcome_count=6) is _AMBIGUOUS_DATE_LEG

    # Outcome-side ISO / day-first / slash labels match month-first title
    alt_out_pts = [
        {"label": "Before 2031-04-15", "value": 20310415, "probability": 0.33, "source": "date_bucket"},
        {"label": "Before 15 June 2031", "value": 20310615, "probability": 0.45, "source": "date_bucket"},
        {"label": "Before 9/30/2031", "value": 20310930, "probability": 0.63, "source": "date_bucket"},
        {"label": "Before 4/15/31", "value": 20310415, "probability": 0.33, "source": "date_bucket"},
        {"label": "Before 15/4/31", "value": 20310415, "probability": 0.33, "source": "date_bucket"},
    ]
    alt_top3 = [{"name": pt["label"], "probability": pt["probability"]} for pt in reversed(alt_out_pts[:3])]
    for title, exp in (
        ("Will Northern Clock premiere before April 15, 2031?", 0.33),
        ("Will Northern Clock premiere before June 15, 2031?", 0.45),
        ("Will Northern Clock premiere before September 30, 2031?", 0.63),
    ):
        leg = _title_named_date_leg(alt_top3, title, {"threshold_points": alt_out_pts[:3]}, outcome_count=3)
        assert leg is not None and leg is not _AMBIGUOUS_DATE_LEG and leg["probability"] == exp

    short_out_pts = [
        {"label": "Before 4/15/31", "value": 20310415, "probability": 0.33, "source": "date_bucket"},
        {"label": "Before 15/6/31", "value": 20310615, "probability": 0.45, "source": "date_bucket"},
    ]
    for title, exp in (
        ("Will Northern Clock premiere before April 15, 2031?", 0.33),
        ("Will Northern Clock premiere before June 15, 2031?", 0.45),
    ):
        leg = _title_named_date_leg(short_out_pts, title, {"threshold_points": short_out_pts}, outcome_count=2)
        assert leg is not None and leg is not _AMBIGUOUS_DATE_LEG and leg["probability"] == exp

    # Malformed ISO must NOT partially match "Before 2031" (12%).
    bad_iso_pts = [
        {"label": "Before 2031", "value": 20310100, "probability": 0.12, "source": "date_bucket"},
        {"label": "Before 2032", "value": 20320100, "probability": 0.82, "source": "date_bucket"},
    ]
    bad_leg = _title_named_date_leg(
        [{"name": "Before 2032", "probability": 0.82}, {"name": "Before 2031", "probability": 0.12}],
        "Will Northern Clock premiere before 2031-99-99?",
        {"threshold_points": bad_iso_pts},
        outcome_count=2,
    )
    assert bad_leg is None or bad_leg is _AMBIGUOUS_DATE_LEG


def test_unrelated_duplicate_marker_does_not_hide_filtered_year_collision() -> None:
    """Cloud B #14077#8034849455: June 22 repeat on untruncated 5-of-6 filtered list must not skip coverage_incomplete."""
    from app.utils.daily_label_set import _AMBIGUOUS_DATE_LEG, _title_named_date_leg

    full_pts = [
        {"label": "By April 15, 2030", "value": 20300415, "probability": 0.12, "source": "date_bucket"},
        {"label": "By June 22, 2030", "value": 20300622, "probability": 0.25, "source": "date_bucket"},
        {"label": "By April 15, 2031", "value": 20310415, "probability": 0.44, "source": "date_bucket"},
        {"label": "By June 22, 2031", "value": 20310622, "probability": 0.61, "source": "date_bucket"},
        {"label": "By August 30, 2031", "value": 20310830, "probability": 0.70, "source": "date_bucket"},
        {"label": "By December 15, 2031", "value": 20311215, "probability": 0.80, "source": "date_bucket"},
    ]
    top3 = [{"name": pt["label"], "probability": pt["probability"]} for pt in reversed(full_pts[-3:])]

    # Neither filtered -> ambiguous duplicate April 15 -> withheld
    assert (
        _title_named_date_leg(
            top3,
            "Will Northern Clock premiere by April 15?",
            {"threshold_points": full_pts, "duplicate_date_month_days": ["apr 15", "jun 22"]},
            outcome_count=6,
        )
        is _AMBIGUOUS_DATE_LEG
    )

    for dropped_year, exp_year, exp_prob in ((2030, 2031, 0.44), (2031, 2030, 0.12)):
        filtered = [pt for pt in full_pts if f"April 15, {dropped_year}" not in pt["label"]]
        dc = {"threshold_points": filtered, "duplicate_date_month_days": ["jun 22"]}
        # Yearless title on untruncated 5-of-6 filtered list -> WITHHELD even with June 22 marker
        assert (
            _title_named_date_leg(top3, "Will Northern Clock premiere by April 15?", dc, outcome_count=6)
            is _AMBIGUOUS_DATE_LEG
        )
        # Explicit-year title -> still matches surviving exact year cleanly
        leg = _title_named_date_leg(top3, f"Will Northern Clock premiere by April 15, {exp_year}?", dc, outcome_count=6)
        assert leg is not None and leg is not _AMBIGUOUS_DATE_LEG and leg["probability"] == exp_prob


def test_long_truncated_and_filtered_lists_withhold_yearless_and_omitted_13th_date() -> None:
    """Coordinator #8035578709 (13 vs 14/16 filtered) & Cloud B #8035742678 (omitted 13th yearless rung)."""
    from app.utils.daily_label_set import _AMBIGUOUS_DATE_LEG, _title_named_date_leg

    base6 = [
        {"label": "By April 15, 2030", "value": 20300415, "probability": 0.12, "source": "date_bucket"},
        {"label": "By June 22, 2030", "value": 20300622, "probability": 0.25, "source": "date_bucket"},
        {"label": "By April 15, 2031", "value": 20310415, "probability": 0.44, "source": "date_bucket"},
        {"label": "By June 22, 2031", "value": 20310622, "probability": 0.61, "source": "date_bucket"},
        {"label": "By August 30, 2031", "value": 20310830, "probability": 0.70, "source": "date_bucket"},
        {"label": "By December 15, 2031", "value": 20311215, "probability": 0.80, "source": "date_bucket"},
    ]
    third_year = [
        {"label": f"By {m} 10, 2032", "value": 20320110 + i * 100, "probability": min(0.95, 0.81 + i * 0.01), "source": "date_bucket"}
        for i, m in enumerate(("January", "February", "March", "April", "May", "June", "July", "August", "September", "October"))
    ]
    for total in (13, 14, 16):
        full = base6 + third_year[: total - 6]
        for dropped_year, exp_year, exp_prob in ((2030, 2031, 0.44), (2031, 2030, 0.12)):
            filtered = [pt for pt in full if f"April 15, {dropped_year}" not in pt["label"]]
            pts12 = filtered[:12]
            top3 = [{"name": pt["label"], "probability": pt["probability"]} for pt in reversed(filtered[-3:])]
            dc = {
                "threshold_points": pts12,
                "threshold_points_truncated": len(filtered) > 12,
                "duplicate_date_month_days": ["jun 22"],
            }
            assert (
                _title_named_date_leg(top3, "Will Northern Clock premiere by April 15?", dc, outcome_count=total)
                is _AMBIGUOUS_DATE_LEG
            ), (total, dropped_year)
            # Explicit-year matches surviving rung when present in top3/threshold_points
            all_top = top3 + [{"name": pt["label"], "probability": pt["probability"]} for pt in filtered if f"April 15, {exp_year}" in pt["label"]]
            leg = _title_named_date_leg(all_top, f"Will Northern Clock premiere by April 15, {exp_year}?", dc, outcome_count=total)
            assert leg is not None and leg is not _AMBIGUOUS_DATE_LEG and leg["probability"] == exp_prob

    # Cloud B #14077#8035742678: 15-rung ladder where yearless 13th rung "By August 15" (68%) is dropped from
    # threshold_points[:12] while remaining 3rd in top_outcomes alongside explicit 2031 rungs.
    first12 = [
        {"label": f"By {m} {d}", "value": 20300000 + (i + 1) * 100 + d, "probability": p, "source": "date_bucket"}
        for i, m in enumerate(("January", "February", "March", "April", "May", "June"))
        for d, p in ((10, 0.10 + i * 0.10), (20, 0.15 + i * 0.10))
    ][:12]
    top3_omitted = [
        {"name": "By December 31, 2031", "probability": 0.87},
        {"name": "By January 15, 2031", "probability": 0.79},
        {"name": "By August 15", "probability": 0.68},
    ]
    assert (
        _title_named_date_leg(
            top3_omitted,
            "Will Northern Clock premiere by 15/8/2031?",
            {"threshold_points": first12, "threshold_points_truncated": True, "duplicate_date_month_days": []},
            outcome_count=15,
        )
        is _AMBIGUOUS_DATE_LEG
    )
    # Exact compatible 2031 option still wins
    top3_exact = [
        {"name": "By December 31, 2031", "probability": 0.87},
        {"name": "By January 15, 2031", "probability": 0.79},
        {"name": "By August 15, 2031", "probability": 0.68},
    ]
    exact_leg = _title_named_date_leg(
        top3_exact,
        "Will Northern Clock premiere by 15/8/2031?",
        {"threshold_points": first12, "threshold_points_truncated": True, "duplicate_date_month_days": []},
        outcome_count=15,
    )
    assert exact_leg is not None and exact_leg is not _AMBIGUOUS_DATE_LEG and exact_leg["probability"] == 0.68


def test_end_of_parenthesized_year_and_full_year_evidence() -> None:
    """Coordinator #8036006297, #8036212851, Cloud B #8036069872, Checker #8036209851."""
    from app.utils.daily_label_set import _AMBIGUOUS_DATE_LEG, _title_named_date_leg

    # 1. "the end of" / "end of" + parenthesized year in title
    pts = [
        {"label": "By April 15, 2030", "value": 20300415, "probability": 0.12, "source": "date_bucket"},
        {"label": "By April 15, 2031", "value": 20310415, "probability": 0.33, "source": "date_bucket"},
        {"label": "By April 2030", "value": 20300400, "probability": 0.25, "source": "date_bucket"},
        {"label": "By 2030", "value": 20300100, "probability": 0.18, "source": "date_bucket"},
        {"label": "By December 31, 2031", "value": 20311231, "probability": 0.85, "source": "date_bucket"},
    ]
    top3 = [{"name": pt["label"], "probability": pt["probability"]} for pt in (pts[4], pts[1], pts[2])]
    for title, exp in (
        ("Will Harbor open by the end of April 2030?", 0.25),
        ("Will Harbor open by the end of 2030?", 0.18),
        ("Will Harbor open by end of April 15, 2031?", 0.33),
        ("Will Harbor open by April 15 (2031)?", 0.33),
        ("Will Harbor open by April 15 (2030)?", 0.12),
    ):
        leg = _title_named_date_leg(top3, title, {"threshold_points": pts}, outcome_count=5)
        assert leg is not None and leg is not _AMBIGUOUS_DATE_LEG and leg["probability"] == exp, (title, leg)

    # Parenthesized explicit year with missing target -> withhold (never fall back to 2030)
    missing_2031 = [pt for pt in pts if "April 15, 2031" not in pt["label"]]
    top3_no_2031 = [x for x in top3 if "April 15, 2031" not in x["name"]]
    assert (
        _title_named_date_leg(top3_no_2031, "Will Harbor open by April 15 (2031)?", {"threshold_points": missing_2031}, outcome_count=4)
        is _AMBIGUOUS_DATE_LEG
    )

    # 2. Cloud B #8036069872: tied 3rd/4th 17-rung ladder where only written year ("January 15, 2031")
    # sits in distribution_outcomes outside top_outcomes[:3] and threshold_points[:12].
    first12_tied = [
        {"label": f"By {m} {d}", "value": 20300000 + (i + 1) * 100 + d, "probability": p, "source": "date_bucket"}
        for i, m in enumerate(("January", "February", "March", "April", "May", "June"))
        for d, p in ((10, 0.10 + i * 0.10), (20, 0.14 + i * 0.10))
    ][:12]
    tied_top3 = [
        {"name": "By December 20", "probability": 0.74},
        {"name": "By November 20", "probability": 0.74},
        {"name": "By October 20", "probability": 0.74},
    ]
    tied_cand = _bundle([
        {
            "type": "futures",
            "data": {
                "id": 1080,
                "name": "Will Northern Clock premiere by March 20, 2031?",
                "outcome_count": 17,
                "top_outcomes": tied_top3,
                "discover_card": {
                    "suggested_format": "threshold_heatmap",
                    "threshold_points": first12_tied,
                    "threshold_points_truncated": True,
                    "duplicate_date_month_days": [],
                    "distribution_outcomes": [
                        {"name": "By December 20", "probability": 0.74},
                        {"name": "By November 20", "probability": 0.74},
                        {"name": "By October 20", "probability": 0.74},
                        {"name": "By January 15, 2031", "probability": 0.74},
                    ],
                },
            },
        },
        _yes_no_member(1081, "Beacon Street", 55, sort_desc=True, with_rendered=True),
    ])
    assert feed_candidate_to_triage_card(json.loads(json.dumps(tied_cand))) is None
    assert feed_candidate_to_triage_card(
        json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(tied_cand)))))
    ) is None

    # Requesting 2030 still matches March 20 (value 20300320)
    march_2030_leg = _title_named_date_leg(
        tied_top3,
        "Will Northern Clock premiere by March 20, 2030?",
        tied_cand["card"]["data"]["items"][0]["data"]["discover_card"],
        outcome_count=17,
    )
    assert march_2030_leg is not None and march_2030_leg is not _AMBIGUOUS_DATE_LEG

    # 3. Checker #8036209851: open-ended final interval anchors earlier yearless rungs to 2030
    open_pts = [
        {"label": "By March 20", "value": 20300320, "probability": 0.25, "source": "date_bucket"},
        {"label": "By June 20", "value": 20300620, "probability": 0.45, "source": "date_bucket"},
        {"label": "After December 2030", "value": 20310100, "probability": 0.75, "source": "date_bucket"},
    ]
    open_top3 = [{"name": pt["label"], "probability": pt["probability"]} for pt in reversed(open_pts)]
    assert (
        _title_named_date_leg(open_top3, "Will Northern Clock premiere by March 20, 2031?", {"threshold_points": open_pts}, outcome_count=3)
        is _AMBIGUOUS_DATE_LEG
    )


def test_the_15th_of_month_year_written_ordinal_date() -> None:
    """Checker #8037044902 / #8037091929 & Coordinator #8037216392: 'by the 15th of <Month>, <Year>?'."""
    base_dates = [
        ("February 15, 2031", 20310215, 0.12),
        ("March 15, 2031", 20310315, 0.25),
        ("April 15, 2031", 20310415, 0.33),
        ("May 15, 2031", 20310515, 0.50),
        ("June 15, 2031", 20310615, 0.63),
        ("July 15, 2031", 20310715, 0.80),
    ]
    for prep, out_prefix in (
        ("by", "By"),
        ("through", "By"),
        ("on or before", "By"),
        ("before", "Before"),
        ("prior to", "Before"),
    ):
        for article in ("the ", ""):
            pts = [{"label": f"{out_prefix} {d}", "value": v, "probability": p, "source": "date_bucket"} for d, v, p in base_dates]
            top3 = [{"name": pt["label"], "probability": pt["probability"]} for pt in reversed(pts[-3:])]
            title = f"Will Harbor open {prep} {article}15th of February, 2031?"
            target_member = {
                "type": "futures",
                "data": {
                    "id": 1090,
                    "name": title,
                    "outcome_count": 6,
                    "top_outcomes": top3,
                    "discover_card": {"suggested_format": "threshold_heatmap", "threshold_points": pts},
                },
            }
            control_member = _yes_no_member(1091, "Beacon Street", 55, sort_desc=True, with_rendered=True)
            for order in ([target_member, control_member], [control_member, target_member]):
                cand = _bundle(order)
                for path_cand in (
                    json.loads(json.dumps(cand)),
                    json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(cand))))),
                ):
                    out = feed_candidate_to_triage_card(path_cand)
                    assert out is not None, (prep, article)
                    rows = out["card"]["preview_rows"]
                    hit = [r for r in rows if "Harbor open" in r["label"]]
                    assert len(hit) == 1 and hit[0]["percent"] == 12, (prep, article, hit)

            # Missing or null-priced February -> withhold (never 50% or 63%)
            for bad_pts in (
                pts[1:],
                [{**pts[0], "probability": None}, *pts[1:]],
            ):
                bad_cand = _bundle([
                    {
                        "type": "futures",
                        "data": {
                            "id": 1090,
                            "name": title,
                            "outcome_count": 6,
                            "top_outcomes": top3,
                            "discover_card": {"suggested_format": "threshold_heatmap", "threshold_points": bad_pts},
                        },
                    },
                    control_member,
                ])
                assert feed_candidate_to_triage_card(json.loads(json.dumps(bad_cand))) is None
                assert feed_candidate_to_triage_card(
                    json.loads(json.dumps(_slim_slate_candidate_for_label(json.loads(json.dumps(bad_cand)))))
                ) is None
