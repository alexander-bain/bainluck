"""Unit tests for 506: A + 507: B batch mixing and unified labeling catalog (#11996)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.utils.label_batch_mixing import (
    compute_peer_agreement,
    mix_batch_items,
    score_labeler_checks,
    strip_check_answers,
)
from app.utils.unified_labeling import (
    LABEL_SURFACES,
    SURFACE_FROM_DB_MAP,
    SURFACE_TO_DB_MAP,
    UNIFIED_LABEL_BATCHES,
    build_batch_payload,
    decode_label_grade,
    get_mixed_batch_items,
    summarize_batch_rows,
)


def test_mix_batch_items_is_deterministic_spreads_checks_and_keeps_first_slot_real() -> None:
    real = [{"item_key": f"real:{i}", "title": f"Real {i}"} for i in range(8)]
    planted = [{"item_key": f"planted:{i}", "expected_answer": "false"} for i in range(2)]
    clean = [{"item_key": f"clean:{i}", "expected_answer": "true"} for i in range(2)]

    first = mix_batch_items(real, planted_items=planted, known_clean_items=clean, seed="seed-a")
    second = mix_batch_items(real, planted_items=planted, known_clean_items=clean, seed="seed-a")

    assert first == second
    assert [item["position"] for item in first] == list(range(1, 13))
    # First card is reserved for a real item so checks don't sit at position 1.
    assert first[0].get("check_kind") is None

    check_positions = [item["position"] for item in first if item.get("check_kind") is not None]
    assert len(check_positions) == 4
    # Planted & known-clean items are spread across the deck, not clumped consecutively.
    assert max(check_positions) - min(check_positions) >= 6
    assert any(b - a > 1 for a, b in zip(check_positions, check_positions[1:]))


def test_strip_check_answers_hides_server_only_check_fields() -> None:
    mixed = get_mixed_batch_items("label-claim-v1")
    assert any(item.get("check_kind") == "planted" for item in mixed)
    assert any(item.get("check_kind") == "known_clean" for item in mixed)

    stripped = strip_check_answers(mixed)
    assert len(stripped) == len(mixed)
    forbidden = {
        "check_kind",
        "expected_answer",
        "accepted_catch_answers",
        "false_alarm_answers",
        "check_explanation",
    }
    for row in stripped:
        assert not (forbidden & set(row.keys()))
    raw_json = json.dumps(stripped).lower()
    assert "planted" not in raw_json
    assert "known_clean" not in raw_json


def test_score_labeler_checks_computes_catch_rate_and_false_alarm_rate() -> None:
    checks = {
        "p1": {"check_kind": "planted", "expected_answer": "false", "accepted_catch_answers": ("false",)},
        "p2": {"check_kind": "planted", "expected_answer": "false", "accepted_catch_answers": ("false",)},
        "c1": {"check_kind": "known_clean", "expected_answer": "true", "false_alarm_answers": ("false",)},
        "c2": {"check_kind": "known_clean", "expected_answer": "true", "false_alarm_answers": ("false",)},
    }
    answers = {
        "p1": "false",   # caught
        "p2": "true",    # missed
        "c1": "true",    # clean ok
        "c2": "false",   # false alarm
    }
    metrics = score_labeler_checks(answers, checks)
    assert metrics["planted_seen"] == 2
    assert metrics["planted_caught"] == 1
    assert metrics["catch_rate"] == 0.5
    assert metrics["known_clean_seen"] == 2
    assert metrics["false_alarms"] == 1
    assert metrics["false_alarm_rate"] == 0.5
    assert metrics["known_total"] == 4
    assert metrics["known_exact_matches"] == 2
    assert metrics["known_accuracy"] == 0.5


def test_compute_peer_agreement_returns_none_with_no_overlap_and_exact_rate_with_peers() -> None:
    solo = [{"grader": "Fable", "item_key": "k1", "grade": "true"}]
    solo_stats = compute_peer_agreement("Fable", solo)
    assert solo_stats["done_count"] == 1
    assert solo_stats["peer_overlap_items"] == 0
    assert solo_stats["peer_agreement_rate"] is None

    paired = [
        {"grader": "Fable", "item_key": "k1", "grade": "true"},
        {"grader": "Fable", "item_key": "k2", "grade": "false"},
        {"grader": "Alex", "item_key": "k1", "grade": "true"},
        {"grader": "Alex", "item_key": "k2", "grade": "true"},
    ]
    paired_stats = compute_peer_agreement("Fable", paired)
    assert paired_stats["done_count"] == 2
    assert paired_stats["peer_overlap_items"] == 2
    assert paired_stats["peer_matched_items"] == 1
    assert paired_stats["peer_agreement_rate"] == 0.5


def test_unified_batches_satisfy_506a_five_examples_three_question_kinds_and_clean_probs() -> None:
    expected_kinds = {"claim_truth", "compare_pair", "keep_fix_drop"}
    assert {spec["question_kind"] for spec in UNIFIED_LABEL_BATCHES.values()} == expected_kinds
    assert set(LABEL_SURFACES) == {spec["surface"] for spec in UNIFIED_LABEL_BATCHES.values()}

    for batch_id, spec in UNIFIED_LABEL_BATCHES.items():
        # Exactly 3 answer choices and 5 worked examples per question kind.
        assert len(spec["choices"]) == 3
        assert len(spec["examples"]) == 5
        valid_values = {c["value"] for c in spec["choices"]}
        for ex in spec["examples"]:
            assert ex["correct_answer"] in valid_values
            assert ex["explanation"].strip()
            assert ex["rule_tip"].strip()

        # Lossless bijection onto RankingGrade check values ('shareable', 'interesting', 'neither').
        surface = spec["surface"]
        db_map = SURFACE_TO_DB_MAP[surface]
        assert set(db_map.keys()) == valid_values
        assert set(db_map.values()) == {"shareable", "interesting", "neither"}
        assert set(SURFACE_FROM_DB_MAP[surface].keys()) == {"shareable", "interesting", "neither"}
        for ans in valid_values:
            assert decode_label_grade(surface, db_map[ans]) == ans

        # Client payload has real + mixed checks (with check metadata stripped) and non-empty inline guidance.
        payload = build_batch_payload(batch_id)
        assert payload["total_items"] >= 10
        assert len(payload["items"]) == payload["total_items"]
        assert payload["instructions"]
        for item in payload["items"]:
            assert item["prompt"].strip()
            assert item["card"]["what_to_check"]


def test_summarize_batch_rows_keeps_non_expert_helpers_apart_from_expert_gold() -> None:
    mixed = get_mixed_batch_items("label-claim-v1")
    first_real = next(i for i in mixed if i.get("check_kind") is None)["item_key"]
    planted = next(i for i in mixed if i.get("check_kind") == "planted")
    clean = next(i for i in mixed if i.get("check_kind") == "known_clean")

    rows = [
        {"grader": "Fable Helper", "expert": False, "item_key": first_real, "grade": "true"},
        {"grader": "Fable Helper", "expert": False, "item_key": planted["item_key"], "grade": planted["expected_answer"]},
        {"grader": "Fable Helper", "expert": False, "item_key": clean["item_key"], "grade": clean["expected_answer"]},
        {"grader": "Alex", "expert": True, "item_key": first_real, "grade": "true"},
    ]
    summary = summarize_batch_rows("label-claim-v1", rows, grader="Fable Helper")
    assert summary["helper_rows_kept_apart"] is True
    assert summary["grader_pool"] == "helper_separate"
    assert summary["grader_expert"] is False
    assert summary["expert_labeler_count"] == 1
    assert summary["helper_labeler_count"] == 1
    assert summary["peer_overlap_items"] == 1
    assert summary["peer_agreement_rate"] == 1.0
    assert summary["check_performance"]["planted_caught"] == 1
    assert summary["check_performance"]["false_alarms"] == 0


def test_claim_examples_are_grounded_in_shipped_eval_markets() -> None:
    dev_path = Path(__file__).resolve().parents[1] / "data" / "evals" / "cu_dev_200_v1.json"
    dev_ids = {int(m["market_id"]) for m in json.loads(dev_path.read_text())["markets"]}
    claim_batch = UNIFIED_LABEL_BATCHES["label-claim-v1"]
    real_and_check = claim_batch["real_items"] + claim_batch["planted_items"] + claim_batch["known_clean_items"]
    for item in real_and_check:
        assert int(item["market_id"]) in dev_ids
        # No accidental American odds strings in any 506: A claim item.
        text_blob = json.dumps(item)
        assert not re.search(r"[+-]\d{3}\b", text_blob)
