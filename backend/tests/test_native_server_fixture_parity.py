"""Parity check between backend response builders and checked-in ios/ fixtures (lesson 497).

Re-runs ``scripts/generate_native_server_fixtures.py`` and fails immediately if any
checked-in JSON fixture under ``ios/Bain Luck/BainLuckTests/Fixtures/ServerBuilt/``
differs from what the server's own builders emit.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
SCRIPTS_DIR = BACKEND_DIR / "scripts"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from app.utils import unified_labeling
import copy
import pytest
from generate_native_server_fixtures import FIXTURE_DIR, build_all_fixtures

OUTSIDE_100_FIXTURE_PATH = (
    REPO_ROOT
    / "ios"
    / "Bain Luck"
    / "BainLuckTests"
    / "Fixtures"
    / "outside_100_batch_payload_14562.json"
)


def _assert_saved_batch_payload_matches_server(
    saved_payload: dict,
    expected_payload: dict,
    label: str,
) -> None:
    """Fail with a clear message if a saved iOS set fixture differs from the server builder."""
    assert saved_payload == expected_payload, (
        f"Saved iOS fixture {label} drifted from server payload emitted by unified_labeling. "
        "Regenerate the fixture from the server builder before merging."
    )


def test_checked_in_native_server_fixtures_match_server_builders_exactly():
    expected_fixtures = build_all_fixtures()
    checked_in_files = sorted(p.name for p in FIXTURE_DIR.glob("*.json"))
    assert checked_in_files == sorted(expected_fixtures.keys()), (
        f"Checked-in fixture set drifted: {checked_in_files} != {sorted(expected_fixtures.keys())}"
    )

    for filename, expected_payload in expected_fixtures.items():
        fixture_path = FIXTURE_DIR / filename
        raw = fixture_path.read_text(encoding="utf-8")
        assert raw.strip(), f"{fixture_path} must not be empty"
        loaded = json.loads(raw)
        assert loaded == expected_payload, (
            f"Fixture {fixture_path.relative_to(REPO_ROOT)} drifted from its server builder. "
            "Run backend/scripts/generate_native_server_fixtures.py to regenerate."
        )
        expected_text = json.dumps(expected_payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        assert raw == expected_text, (
            f"Fixture {fixture_path.relative_to(REPO_ROOT)} formatting drifted from generator output."
        )


def test_guess_today_fixture_carries_real_15_card_shape_and_nullable_cointaps():
    today_path = FIXTURE_DIR / "guess_today.json"
    today = json.loads(today_path.read_text(encoding="utf-8"))
    pack = today["pack"]
    assert len(pack["cards"]) == 15
    assert len(pack["coinTaps"]) == 15
    assert all(isinstance(v, int) and not isinstance(v, bool) for v in pack["coinTaps"][:10])
    assert all(v is None for v in pack["coinTaps"][10:])
    assert all("follow_targets" in card for card in pack["cards"])


def test_outside_100_saved_fixture_matches_server_builder():
    """Rebuild label-outside-test-100-v1 and fail if the saved iOS copy drifts."""
    expected_payload = unified_labeling.build_batch_payload(
        unified_labeling.BATCH_OUTSIDE_TEST_100,
        include_completed=True,
    )
    if OUTSIDE_100_FIXTURE_PATH.exists():
        saved_payload = json.loads(OUTSIDE_100_FIXTURE_PATH.read_text(encoding="utf-8"))
        _assert_saved_batch_payload_matches_server(
            saved_payload,
            expected_payload,
            str(OUTSIDE_100_FIXTURE_PATH.relative_to(REPO_ROOT)),
        )

    mutated_choices = copy.deepcopy(expected_payload)
    mutated_choices["items"][0]["choices"][0]["value"] = "drifted_choice"
    with pytest.raises(AssertionError, match="drifted from server payload"):
        _assert_saved_batch_payload_matches_server(
            mutated_choices,
            expected_payload,
            "mutated-choices-drift",
        )

    mutated_prompt = copy.deepcopy(expected_payload)
    mutated_prompt["items"][0]["prompt"] = "Drifted prompt wording"
    with pytest.raises(AssertionError, match="drifted from server payload"):
        _assert_saved_batch_payload_matches_server(
            mutated_prompt,
            expected_payload,
            "mutated-prompt-drift",
        )


def test_all_unified_label_batches_match_ios_wire_contract_and_encode_label_grade():
    """Every static server set matches UnifiedBatchDetailResponse14562 & valid encoded grades."""
    required_batch_keys = (
        "batch_id",
        "surface",
        "question_kind",
        "title",
        "short_label",
        "intro",
        "instructions",
        "choices",
        "examples",
        "total_items",
        "already_completed",
        "items",
    )
    required_item_keys = ("item_key", "position", "kind", "prompt", "card")

    for batch_id in unified_labeling.UNIFIED_LABEL_BATCHES:
        payload = unified_labeling.build_batch_payload(batch_id, include_completed=True)
        for key in required_batch_keys:
            assert key in payload and payload[key] is not None, (
                f"{batch_id} missing required iOS field {key!r}"
            )
        assert isinstance(payload["choices"], list) and len(payload["choices"]) > 0, (
            f"{batch_id} must expose non-empty fallback choices"
        )
        for item in payload["items"]:
            for key in required_item_keys:
                assert key in item and item[key] is not None, (
                    f"{batch_id}/{item.get('item_key')} missing required iOS item field {key!r}"
                )
            effective_choices = item.get("choices") or payload["choices"]
            assert len(effective_choices) > 0, (
                f"{batch_id}/{item['item_key']} has empty effective choices"
            )
            for choice in effective_choices:
                assert choice.get("value") and choice.get("label") and choice.get("hint") is not None
                encoded = unified_labeling.encode_label_grade(
                    payload["surface"],
                    choice["value"],
                    item_kind=item["kind"],
                )
                assert encoded, f"{batch_id}/{item['item_key']} produced empty encoded grade"


def test_ranking_label_batches_and_detail_fixtures_stay_consistent():
    """Checked-in ServerBuilt labeling list and detail fixtures agree on counts and metadata."""
    batches_payload = json.loads(
        (FIXTURE_DIR / "ranking_label_batches.json").read_text(encoding="utf-8")
    )
    detail_payload = json.loads(
        (FIXTURE_DIR / "ranking_label_batch.json").read_text(encoding="utf-8")
    )
    summary = next(
        b for b in batches_payload["batches"] if b["batch_id"] == detail_payload["batch_id"]
    )
    assert summary["surface"] == detail_payload["surface"]
    assert summary["question_kind"] == detail_payload["question_kind"]
    assert summary["example_count"] == len(detail_payload["examples"])
    assert summary["total_items"] == detail_payload["total_items"] == len(detail_payload["items"])


def test_the_growth_read_knows_every_step_the_app_can_send_15588():
    """The growth read counts the app's arrivals behind exactly the steps in the app's own
    enum. A step added to the app turns this red until the tool knows it too."""
    enum = (
        REPO_ROOT / "ios" / "Bain Luck" / "Bain Luck" / "Services" / "AnonymousFunnelCounts608A.swift"
    ).read_text(encoding="utf-8").split("enum AnonymousFunnelStep608A", 1)[1].split("\n}", 1)[0]
    sent = set(re.findall(r'case \w+ = "(\w+)"', enum))

    tool = REPO_ROOT / "tools" / "admin" / "growth_read.py"
    spec = importlib.util.spec_from_file_location("growth_read_app_steps", tool)
    assert spec is not None and spec.loader is not None
    growth_read = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(growth_read)
    assert sent == growth_read.APP_STEPS
