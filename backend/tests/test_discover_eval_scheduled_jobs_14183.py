"""Regression tests for #14183 (3a): daily Discover eval & ground-truth snapshot jobs."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.routes.admin_utils import _check_admin_secret
from app.tasks.discover_llm_eval import (
    assemble_judge_prompt,
    compact_feed_item_for_llm,
)
from app.utils.discover_ground_truth_diagnostics import fetch_debug_payload


def test_evaluate_discover_task_delegates_to_discover_llm_eval_module():
    import inspect
    from app.tasks import evaluate_discover_with_llm

    src = inspect.getsource(evaluate_discover_with_llm)
    assert "app.tasks.discover_llm_eval" in src


def test_evaluate_discover_judge_prompt_serializes_decimal_and_datetime_fields():
    obs_dt = datetime(2025, 6, 15, 14, 30, tzinfo=timezone.utc)
    item = {
        "score": Decimal("87.25"),
        "headline": "Up 6 points",
        "context_summary": "54% chance, up 6 points",
        "data": {
            "id": 4242,
            "name": "Example market?",
            "llm_sport_category": "politics",
            "status": "open",
            "resolution_date": obs_dt,
            "top_outcomes": [
                {
                    "id": 99,
                    "name": "Yes",
                    "probability": Decimal("0.5425"),
                    "observed_at": obs_dt,
                }
            ],
        },
    }
    compact = compact_feed_item_for_llm(item, {"temporal_class": "deadline", "liveness": "active"})
    assert isinstance(compact["leader_probability"], float)
    assert compact["leader_probability"] == 0.542
    assert compact["probability_extreme"] is False

    email_misses = [
        {
            "name": "Email highlight",
            "probability": Decimal("0.31"),
            "captured_at": obs_dt,
        }
    ]
    prompt = assemble_judge_prompt(
        "2025-06-15",
        "LIVE/IMMINENT SPORTS THIS WEEK: nba (4)",
        "- Sample",
        [compact],
        email_misses,
    )
    top_cards_json = prompt.split("Top cards:\n", 1)[1].split("\n\nPolymarket email highlights", 1)[0]
    parsed = json.loads(top_cards_json)
    assert parsed[0]["score"] == 87.25
    assert parsed[0]["top_outcomes"][0]["probability"] == 0.5425


def test_fetch_debug_payload_uses_bearer_auth_header_accepted_by_admin_secret(monkeypatch):
    captured: dict = {}

    def _fake_get(url, *, params=None, headers=None, timeout=None):
        captured["url"] = url
        captured["params"] = dict(params or {})
        captured["headers"] = dict(headers or {})
        captured["timeout"] = timeout
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"items": []},
        )

    monkeypatch.setattr("app.utils.discover_ground_truth_diagnostics.httpx.get", _fake_get)
    tok = "-".join(["admin", "tok", "14183"])
    monkeypatch.setenv("ADMIN_TOKEN", tok)

    out = fetch_debug_payload(
        feed_url="https://api.bainluck.com/api/feed",
        admin_secret=tok,
        limit=50,
    )
    assert out == {"items": []}
    assert "secret" not in captured["params"]
    assert captured["params"]["debug"] == "true"
    assert captured["headers"].get("Authorization") == f"Bearer {tok}"

    fake_req = SimpleNamespace(
        headers={"authorization": captured["headers"]["Authorization"]},
        state=SimpleNamespace(),
    )
    assert _check_admin_secret(None, request=fake_req, allow_account=False) is True
