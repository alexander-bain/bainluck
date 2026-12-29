"""Offline unit tests for scripts/export_cu_sealed_scorecard.py (#13900).

Uses 100% invented markets and invented grader names. Zero network or DB access.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.routes.admin_cu_labeling import CuFactLabelPayload  # noqa: E402
from app.utils.cu_fact_labeling import validate_label_submission  # noqa: E402
from scripts.export_cu_sealed_scorecard import (  # noqa: E402
    build_sealed_scorecard_export,
    main,
)


def _invented_markets() -> list[dict]:
    return [
        {
            "market_id": 900101,
            "title": "Harbor City transit line opens above 5 stations in 2025?",
            "source": "site_a",
            "category": "local",
            "outcome_names": ["Yes", "No"],
            "readers_see": True,
        },
        {
            "market_id": 900102,
            "title": "Port Lark ferry riders reach 100k in June 2025?",
            "source": "site_b",
            "category": "economy",
            "outcome_names": ["Yes", "No"],
            "readers_see": False,
        },
    ]


def _label_row(
    market_id: int,
    rater: str,
    role: str,
    *,
    split: str = "sealed",
    subjects_answer: dict | None = None,
    geo: str = "local",
    event_date: str | None = "2025-06-15",
    no_single_day: bool = False,
    stakes: int | None = 2,
    breadth: int | None = 2,
    evidence_note: str | None = None,
    revision_count: int = 0,
    changed_fields: list[str] | None = None,
) -> dict:
    row: dict = {
        "dataset_split": split,
        "market_id": market_id,
        "rater": rater,
        "role": role,
        "subjects_answer": (
            subjects_answer
            if subjects_answer is not None
            else {"selection_kind": "candidate", "selected": ["Harbor City"]}
        ),
        "event_date_answer": event_date,
        "no_single_day": no_single_day,
        "geography_answer": geo,
        "structure_answer": "neither",
        "claim_frame": {
            "measure": "event_count",
            "comparator": "gt",
            "value": "5",
            "unit": "stations",
            "horizon_kind": "annual",
            "window_date": "2025-06-15",
        },
        "stakes": stakes,
        "breadth": breadth,
        "flagged_unsure": False,
    }
    if evidence_note is not None:
        row["evidence_note"] = evidence_note
    if revision_count or changed_fields:
        row["revision_count"] = revision_count
        row["changed_fields"] = changed_fields or []
    return row


def _invented_predictions() -> list[dict]:
    return [
        {
            "market_id": 900101,
            "field_deciders": {"geography": "code", "event_date": "code"},
            "profile": {
                "geography": "local",
                "event_date": "2025-06-15",
                "stakes": 2,
                "breadth": 2,
                "junk_flags": [],
            },
        },
        {
            "market_id": 900102,
            "field_deciders": {"geography": "model"},
            "profile": {
                "geography": "us",
                "event_date": "2025-06-15",
                "stakes": 2,
                "breadth": 3,
                "junk_flags": [],
            },
        },
    ]


def test_frontend_payload_contract_all_12_combinations_validate_and_roundtrip():
    """All 3 subject choices x 2 roles x 2 splits pass API validation and preserve keys."""
    choices = [
        {"selection_kind": "candidate", "selected": ["Harbor City"]},
        {"selection_kind": "none_of_these", "selected": []},
        {"selection_kind": "not_sure", "selected": []},
    ]
    for split in ("sealed", "dev"):
        for role in ("helper", "primary"):
            for choice in choices:
                raw = {
                    "dataset_split": split,
                    "market_id": 900101,
                    "rater": "Maya",
                    "role": role,
                    "subjects_answer": choice,
                    "event_date_answer": "2025-06-15",
                    "no_single_day": False,
                    "geography_answer": "local",
                    "structure_answer": "neither",
                    "claim_frame": None,
                    "stakes": 2,
                    "breadth": 3,
                    "evidence_note": None,
                    "flagged_unsure": False,
                }
                parsed = CuFactLabelPayload(**raw)
                normalized = validate_label_submission(parsed.model_dump())
                assert normalized["dataset_split"] == split
                assert normalized["role"] == role
                assert normalized["subjects_answer"] == choice


def test_single_grader_and_owner_only_stay_not_measured_yet():
    only_one = [_label_row(900101, "Maya", "helper")]
    out = build_sealed_scorecard_export(
        _invented_markets(),
        only_one,
        _invented_predictions(),
        as_of="2025-06-20",
        writer_rev=12,
        model="example-model",
    )
    assert out["status"] == "not_measured_yet"
    assert out["market_count"] == 0
    assert out["agreement"]["protocol_mode"] == "two_helpers_facts_owner_taste"

    # Ruling 486: B — owner primary rows alone never resolve sealed facts.
    owner_only = [
        _label_row(900101, "Maya", "primary"),
        _label_row(900101, "Devon", "primary"),
    ]
    out_owner = build_sealed_scorecard_export(
        _invented_markets(),
        owner_only,
        _invented_predictions(),
        as_of="2025-06-20",
    )
    assert out_owner["status"] == "not_measured_yet"
    assert out_owner["market_count"] == 0


def test_lone_tiebreak_tiebreak_plus_one_helper_and_incomplete_pairs_are_not_measured():
    # Lone tiebreak with zero helpers
    lone_tb = [
        _label_row(
            900101,
            "Morgan",
            "tiebreak",
            stakes=None,
            breadth=None,
            evidence_note="Checked venue rules.",
        )
    ]
    out_tb = build_sealed_scorecard_export(
        _invented_markets(),
        lone_tb,
        _invented_predictions(),
        as_of="2025-06-20",
    )
    assert out_tb["status"] == "not_measured_yet"
    assert out_tb["market_count"] == 0
    assert out_tb["agreement"]["paired_markets"] == 0

    # One helper + tiebreak still has zero independent pairs
    one_helper_tb = [_label_row(900101, "Maya", "helper")] + lone_tb
    out_one_tb = build_sealed_scorecard_export(
        _invented_markets(),
        one_helper_tb,
        _invented_predictions(),
        as_of="2025-06-20",
    )
    assert out_one_tb["status"] == "not_measured_yet"
    assert out_one_tb["market_count"] == 0
    assert out_one_tb["agreement"]["paired_markets"] == 0

    # Two incomplete helper rows (missing geography / event_date / wrong subject keys)
    incomplete_pair = [
        {"dataset_split": "sealed", "market_id": 900101, "rater": "Maya", "role": "helper"},
        {"dataset_split": "sealed", "market_id": 900101, "rater": "Devon", "role": "helper"},
    ]
    out_inc = build_sealed_scorecard_export(
        _invented_markets(),
        incomplete_pair,
        _invented_predictions(),
        as_of="2025-06-20",
    )
    assert out_inc["status"] == "not_measured_yet"
    assert out_inc["market_count"] == 0
    assert out_inc["agreement"]["paired_markets"] == 0

    legacy_keys_pair = [
        _label_row(900101, "Maya", "helper", subjects_answer={"mode": "candidate", "names": ["Harbor City"]}),
        _label_row(900101, "Devon", "helper", subjects_answer={"mode": "candidate", "names": ["Harbor City"]}),
    ]
    out_legacy = build_sealed_scorecard_export(
        _invented_markets(),
        legacy_keys_pair,
        _invented_predictions(),
        as_of="2025-06-20",
    )
    assert out_legacy["status"] == "not_measured_yet"
    assert out_legacy["market_count"] == 0
    assert out_legacy["agreement"]["paired_markets"] == 0


def test_two_agreeing_graders_produce_measured_cu_scorecard_json():
    labels = [
        _label_row(900101, "Maya", "helper", geo="local", event_date="2025-06-15"),
        _label_row(900101, "Devon", "helper", geo="local", event_date="2025-06-15"),
        _label_row(900102, "Maya", "helper", geo="us", event_date="2025-06-15"),
        _label_row(900102, "Devon", "helper", geo="us", event_date="2025-06-15"),
    ]
    out = build_sealed_scorecard_export(
        _invented_markets(),
        labels,
        _invented_predictions(),
        as_of="2025-06-20",
        writer_rev=12,
        model="example-model",
        cost={"total_usd": 0.08},
    )
    assert out["status"] == "measured"
    assert out["as_of"] == "2025-06-20"
    assert out["dataset"] == "sealed"
    assert out["writer_rev"] == 12
    assert out["cost"]["total_usd"] == 0.08
    assert out["market_count"] == 2
    assert "fields" in out and len(out["fields"]) > 0
    assert "decider_totals" in out
    assert "slices" in out
    assert out["agreement"]["paired_markets"] == 2


def test_two_disagreeing_graders_withhold_unresolved_fact_field_and_sanitize_public_agreement():
    markets = [
        {
            "market_id": 900101,
            "title": "CANARY_MARKET_TITLE_SHOULD_NOT_LEAK_IN_AGREEMENT",
            "source": "site_a",
            "category": "local",
            "outcome_names": ["Yes", "No"],
            "readers_see": True,
        }
    ]
    labels = [
        _label_row(
            900101,
            "CANARY_RATER_ALPHA",
            "helper",
            geo="country:DE",
            event_date="2025-06-15",
            revision_count=1,
            changed_fields=["geography"],
        ),
        _label_row(
            900101,
            "CANARY_RATER_BETA",
            "helper",
            geo="country:JP",
            event_date="2025-06-15",
        ),
        _label_row(
            900101,
            "CANARY_RATER_GAMMA",
            "helper",
            geo="country:DE",
            event_date="2025-06-15",
        ),
        _label_row(
            900101,
            "CANARY_OWNER_NAME",
            "primary",
            geo="local",
            event_date="2025-06-15",
        ),
    ]
    out = build_sealed_scorecard_export(
        markets,
        labels,
        _invented_predictions(),
        as_of="2025-06-20",
    )
    assert out["agreement"]["paired_markets"] == 1
    assert "geography" in out["withheld_fields"]

    agreement_json = json.dumps(out["agreement"])
    for canary in (
        "CANARY_RATER_ALPHA",
        "CANARY_RATER_BETA",
        "CANARY_RATER_GAMMA",
        "CANARY_OWNER_NAME",
        "CANARY_MARKET_TITLE_SHOULD_NOT_LEAK_IN_AGREEMENT",
        "country:DE",
        "country:JP",
    ):
        assert canary not in agreement_json
    assert "disagreement_examples" not in out["agreement"]
    assert "samples" not in out["agreement"]["taste_comparison"]
    assert "by_rater" not in out["agreement"]["revision_summary"]
    assert "extra_helper_markets" not in out["agreement"]
    assert out["agreement"]["extra_helper_market_count"] == 1
    assert out["agreement"]["revision_summary"]["cards_revised"] == 1


def test_cli_writes_scorecard_json_file(tmp_path):
    markets_path = tmp_path / "markets.json"
    labels_path = tmp_path / "labels.json"
    preds_path = tmp_path / "preds.json"
    out_path = tmp_path / "cu-scorecard.json"

    markets_path.write_text(json.dumps(_invented_markets()), encoding="utf-8")
    labels_path.write_text(
        json.dumps(
            [
                _label_row(900101, "Maya", "helper"),
                _label_row(900101, "Devon", "helper"),
            ]
        ),
        encoding="utf-8",
    )
    preds_path.write_text(
        json.dumps({"writer_rev": 9, "model": "example-model", "rows": _invented_predictions()}),
        encoding="utf-8",
    )

    exit_code = main(
        [
            "--markets",
            str(markets_path),
            "--labels",
            str(labels_path),
            "--predictions",
            str(preds_path),
            "--date",
            "2025-06-20",
            "--cost-usd",
            "0.05",
            "--out",
            str(out_path),
        ]
    )
    assert exit_code == 0
    written = json.loads(out_path.read_text(encoding="utf-8"))
    assert written["status"] == "measured"
    assert written["cost"]["total_usd"] == 0.05
    assert written["dataset"] == "sealed"
