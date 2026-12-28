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
    geo: str = "local",
    event_date: str | None = "2025-06-15",
    no_single_day: bool = False,
    stakes: int = 2,
    breadth: int = 2,
) -> dict:
    return {
        "dataset_split": "sealed",
        "market_id": market_id,
        "rater": rater,
        "role": role,
        "subjects_answer": {"mode": "candidate", "names": ["Harbor City"]},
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


def test_two_disagreeing_graders_withhold_unresolved_fact_field():
    labels = [
        _label_row(900101, "Maya", "helper", geo="local", event_date="2025-06-15"),
        _label_row(900101, "Devon", "helper", geo="us", event_date="2025-06-15"),
    ]
    out = build_sealed_scorecard_export(
        _invented_markets(),
        labels,
        _invented_predictions(),
        as_of="2025-06-20",
    )
    assert out["agreement"]["paired_markets"] == 1
    assert "geography" in out["withheld_fields"]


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
