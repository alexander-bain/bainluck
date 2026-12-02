"""Tests for #14183 (entry 3a): daily Discover LLM eval JSON safety & diagnostics Bearer auth."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.routes import feed as feed_route
from app.routes.admin_utils import _check_admin_auth, _check_admin_secret
from app.tasks import snapshot_discover_ground_truth_diagnostics
from app.tasks.enrich_markets import (
    _assemble_judge_prompt,
    _compact_feed_item_for_llm,
    evaluate_discover_with_llm,
)
from app.utils.discover_ground_truth_diagnostics import fetch_debug_payload

UTC = timezone.utc


def _starlette_request(*, query_string: bytes = b"", headers: list[tuple[bytes, bytes]] | None = None) -> Request:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": "/api/feed",
        "raw_path": b"/api/feed",
        "query_string": query_string,
        "headers": headers or [],
        "client": ("127.0.0.1", 12345),
        "server": ("api.bainluck.com", 443),
    }
    return Request(scope)


def test_normalize_feed_probabilities_coerces_decimal_to_float():
    """Unscaled mutually-exclusive feed rows must emit float probabilities, never Decimal."""
    outcomes = [
        SimpleNamespace(
            id=1,
            name="Candidate A",
            current_probability=Decimal("0.4250"),
            probability_change_24h=Decimal("0.0100"),
            is_winner=None,
            resolution_source=None,
            last_updated=datetime(2025, 5, 18, 12, 0, tzinfo=UTC),
            yes_bid=Decimal("0.4200"),
            yes_ask=Decimal("0.4300"),
            last_price=Decimal("0.4250"),
        ),
        SimpleNamespace(
            id=2,
            name="Candidate B",
            current_probability=Decimal("0.5750"),
            probability_change_24h=Decimal("-0.0100"),
            is_winner=None,
            resolution_source=None,
            last_updated=datetime(2025, 5, 18, 12, 0, tzinfo=UTC),
            yes_bid=Decimal("0.5700"),
            yes_ask=Decimal("0.5800"),
            last_price=Decimal("0.5750"),
        ),
    ]
    market = SimpleNamespace(id=77, name="Sample Championship", source="polymarket")
    top_outcomes = [
        {"id": 1, "name": "Candidate A", "probability": Decimal("0.4250")},
        {"id": 2, "name": "Candidate B", "probability": Decimal("0.5750")},
    ]

    normalized = feed_route._normalize_feed_probabilities(
        top_outcomes,
        outcomes,
        "Sample Championship",
        mutually_exclusive=True,
        field_complete=True,
        market=market,
    )

    assert [type(row["probability"]) for row in normalized] == [float, float]
    assert json.loads(json.dumps(normalized, allow_nan=False))[0]["probability"] == pytest.approx(0.425)


def test_judge_prompt_serializes_decimal_nonfinite_and_dates_safely():
    """Decimal, NaN/Inf, and date values in cards or misses never crash prompt JSON dumps."""
    raw_item = {
        "score": Decimal("87.50"),
        "headline": "Candidate A leads at 43%",
        "context_summary": "Steady trading.",
        "data": {
            "id": 9001,
            "name": "Who wins the championship?",
            "llm_sport_category": "sports",
            "status": "open",
            "resolution_date": date(2025, 6, 30),
            "top_outcomes": [
                {
                    "id": 10,
                    "name": "Candidate A",
                    "probability": Decimal("0.4250"),
                    "movement": float("nan"),
                },
                {
                    "id": 11,
                    "name": "Candidate B",
                    "probability": Decimal("0.5750"),
                    "movement": Decimal("0.0350"),
                },
            ],
        },
    }

    compact = _compact_feed_item_for_llm(raw_item, {"temporal_class": "deadline", "liveness": "active"})
    assert compact["leader_probability"] == 0.425
    assert compact["score"] == 87.5
    assert compact["resolution_date"] == "2025-06-30"
    assert compact["top_outcomes"][0]["probability"] == 0.425
    assert compact["top_outcomes"][0]["movement"] is None

    prompt = _assemble_judge_prompt(
        "May 18, 2025",
        "LIVE/IMMINENT SPORTS THIS WEEK: nba (5).",
        "- example",
        [compact],
        [
            {
                "name": "Email Highlight",
                "probability": Decimal("0.6100"),
                "bad_float": float("inf"),
                "captured_at": datetime(2025, 5, 18, 9, 0, tzinfo=UTC),
            }
        ],
    )

    top_section = prompt.split("Top cards:\n", 1)[1].split(
        "\n\nPolymarket email highlights missing from top feed:\n", 1
    )[0]
    misses_section = prompt.split("Polymarket email highlights missing from top feed:\n", 1)[1]
    parsed_cards = json.loads(top_section)
    parsed_misses = json.loads(misses_section)
    assert parsed_cards[0]["top_outcomes"][0]["probability"] == 0.425
    assert parsed_misses[0]["probability"] == 0.61
    assert parsed_misses[0]["bad_float"] is None
    assert parsed_misses[0]["captured_at"] == "2025-05-18T09:00:00+00:00"


@pytest.mark.asyncio
async def test_evaluate_discover_with_llm_handles_decimal_feed_items():
    """End-to-end daily LLM eval succeeds even when scored feed items carry Decimal numbers."""
    added_rows: list[object] = []

    class _ExecResult:
        def __init__(self, rows=None):
            self._rows = rows or []

        def all(self):
            return self._rows

        def scalars(self):
            return SimpleNamespace(first=lambda: None)

    class _FakeSession:
        async def execute(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return _ExecResult([])

        def add(self, obj):
            added_rows.append(obj)

        async def commit(self):
            return None

    @asynccontextmanager
    async def _fake_session():
        yield _FakeSession()

    decimal_item = {
        "score": Decimal("91.25"),
        "headline": "Market leads",
        "context_summary": "Steady interest",
        "data": {
            "id": 4242,
            "name": "Sample Decimal Market",
            "llm_sport_category": "politics",
            "status": "open",
            "resolution_date": "2025-11-05T00:00:00+00:00",
            "top_outcomes": [
                {"id": 1, "name": "Yes", "probability": Decimal("0.6400")},
            ],
        },
    }
    fake_llm_resp = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=json.dumps(
                        {
                            "reviews": [
                                {
                                    "id": 4242,
                                    "grade": 5,
                                    "action": "promote",
                                    "reason": "High public interest",
                                }
                            ]
                        }
                    )
                )
            )
        ]
    )

    with (
        patch("app.services.llm._get_client", return_value=object()),
        patch("app.tasks.enrich_markets.get_task_session", _fake_session),
        patch("app.routes.feed._score_futures", return_value=[decimal_item]),
        patch(
            "app.utils.polymarket_email_ground_truth.load_polymarket_email_ground_truth_report_from_env",
            return_value={"items": []},
        ),
        patch("app.tasks.enrich_markets.complete_chat", return_value=fake_llm_resp) as chat_mock,
    ):
        stats = await evaluate_discover_with_llm(limit=10)

    assert stats == {"graded": 1, "proposals": 1, "email_misses": 0, "errors": 0}
    assert chat_mock.call_count == 1
    assert len(added_rows) == 1


@pytest.mark.asyncio
async def test_fetch_debug_payload_uses_bearer_header_and_passes_admin_auth(monkeypatch):
    """Diagnostics client sends Authorization Bearer (not ?secret=) so /api/feed accepts it."""
    monkeypatch.setenv("ADMIN_TOKEN", "test-admin-token-14183")
    monkeypatch.delenv("ADMIN_SECRET", raising=False)

    captured: dict[str, object] = {}

    def _fake_httpx_get(url, *, params=None, headers=None, timeout=None):  # noqa: ANN001
        captured["url"] = url
        captured["params"] = dict(params or {})
        captured["headers"] = dict(headers or {})
        captured["timeout"] = timeout
        return httpx.Response(
            200,
            json={"missing_ground_truth": [], "email_ground_truth": {"hits": []}},
            request=httpx.Request("GET", url, params=params, headers=headers),
        )

    with patch("app.utils.discover_ground_truth_diagnostics.httpx.get", side_effect=_fake_httpx_get):
        payload = fetch_debug_payload(
            feed_url="https://api.bainluck.com/api/feed",
            admin_secret="test-admin-token-14183",
            limit=50,
        )

    assert payload["missing_ground_truth"] == []
    assert "secret" not in captured["params"]  # type: ignore[operator]
    assert captured["headers"] == {"Authorization": "Bearer test-admin-token-14183"}

    # Exact headers/params pass real _check_admin_auth; legacy ?secret= query param fails 403.
    valid_req = _starlette_request(
        query_string=b"limit=50&include_events=false&include_futures=true&debug=true",
        headers=[(b"authorization", b"Bearer test-admin-token-14183")],
    )
    assert await _check_admin_auth(None, valid_req, db=None) is True

    legacy_query_req = _starlette_request(
        query_string=b"limit=50&debug=true&secret=test-admin-token-14183",
        headers=[],
    )
    assert await _check_admin_auth("test-admin-token-14183", legacy_query_req, db=None) is False
    with pytest.raises(HTTPException) as exc_info:
        _check_admin_secret("test-admin-token-14183", request=legacy_query_req)
    assert exc_info.value.status_code == 403


def test_snapshot_discover_ground_truth_diagnostics_supports_admin_token_and_secret(monkeypatch):
    """Task falls back from ADMIN_TOKEN to ADMIN_SECRET and completes cleanly via Bearer path."""
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("ADMIN_SECRET", raising=False)
    assert snapshot_discover_ground_truth_diagnostics.run(limit=25) == {
        "status": "skipped",
        "reason": "ADMIN_TOKEN missing",
    }

    monkeypatch.setenv("ADMIN_SECRET", "fallback-secret-14183")
    seen_secrets: list[str] = []

    async def _fake_persist(rows):  # noqa: ANN001
        return len(rows)

    def _fake_tracked_run(_name: str, coro):  # noqa: ANN001
        return asyncio.run(coro)

    def _fake_fetch(*, feed_url: str, admin_secret: str, limit: int):
        seen_secrets.append(admin_secret)
        return {
            "missing_ground_truth": [],
            "email_ground_truth": {
                "hits": [
                    {"name": "Market A", "rank": 3, "category": "politics"},
                    {"name": "Market B", "rank": 7, "category": "tech"},
                ]
            },
            "external_curator_ground_truth": {"hits": []},
        }

    with (
        patch("app.utils.discover_ground_truth_diagnostics.fetch_debug_payload", side_effect=_fake_fetch),
        patch("app.utils.discover_ground_truth_diagnostics.persist_diagnostic_rows", side_effect=_fake_persist),
        patch("app.tasks._tracked_run", side_effect=_fake_tracked_run),
    ):
        res = snapshot_discover_ground_truth_diagnostics.run(limit=25)

    assert seen_secrets == ["fallback-secret-14183"]
    assert res["status"] == "ok"
    assert res["inserted"] == 2
