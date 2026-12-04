"""Tests for Ruling 620 morning read-only allowlist & anonymized Drop/Fix read (#14353)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_ADMIN = REPO_ROOT / "tools" / "admin"

MORNING_ADDRESSES = (
    "/api/admin/ranking/label/flagged",
    "/api/guess/admin/return-counts",
    "/api/guess/admin/quality",
    "/api/admin/funnel-summary",
)


def _load_readonly_read():
    spec = importlib.util.spec_from_file_location(
        "bainluck_readonly_read_620", TOOLS_ADMIN / "readonly_read.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_request(method: str = "GET", bearer: str | None = None) -> Request:
    headers = []
    if bearer is not None:
        headers.append((b"authorization", f"Bearer {bearer}".encode("utf-8")))
    return Request(
        {
            "type": "http",
            "method": method,
            "path": "/",
            "query_string": b"",
            "headers": headers,
        }
    )


def test_readonly_allowlist_permits_all_four_morning_reads() -> None:
    rr = _load_readonly_read()
    for address in MORNING_ADDRESSES:
        path, query = rr.validate_request(address)
        assert path == address
        assert query == ""

        with pytest.raises(rr.ReadOnlyRefusedError):
            rr.validate_request(address, method="POST")


@pytest.mark.asyncio
async def test_label_flagged_allows_readonly_and_anonymizes_helpers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.routes import admin_ranking_eval
    from app.utils.daily_label_set import daily_triage_batch_id

    ro_token = "r" * 40
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", ro_token)
    monkeypatch.setenv("ADMIN_TOKEN", "a" * 40)

    batch_id = daily_triage_batch_id("2026-12-04")
    daily_decoded = {
        batch_id: [
            {
                "item_key": "futures:101",
                "grade": "drop",
                "grader": "user:99",
                "note": "Broken percentage",
                "graded_at": "2026-12-04T15:00:00Z",
            },
            {
                "item_key": "futures:101",
                "grade": "fix",
                "grader": "user:12",
                "note": "Wrong team name",
                "graded_at": "2026-12-04T15:05:00Z",
            },
        ]
    }
    mock_specs = {batch_id: {"planted_items": [], "known_clean_items": []}}

    class _ScalarResult:
        def scalars(self):
            return self

        def all(self):
            return []

    db = AsyncMock()
    db.execute = AsyncMock(return_value=_ScalarResult())

    monkeypatch.setattr(
        admin_ranking_eval,
        "_build_daily_owner_result_specs",
        AsyncMock(return_value=(daily_decoded, mock_specs)),
    )
    monkeypatch.setattr(
        admin_ranking_eval,
        "_load_discover_slate_for_day",
        AsyncMock(
            return_value=(
                {
                    "day": "2026-12-04",
                    "captured_at": "2026-12-04T14:00:00Z",
                    "candidates": [
                        {
                            "item_key": "futures:101",
                            "card": {"title": "Sample Market Card"},
                        }
                    ],
                },
                None,
            )
        ),
    )

    with pytest.raises(HTTPException) as exc_info:
        await admin_ranking_eval.get_unified_label_flagged_list(
            _make_request(), day="2026-12-04", db=db
        )
    assert exc_info.value.status_code == 403

    res = await admin_ranking_eval.get_unified_label_flagged_list(
        _make_request(bearer=ro_token), day="2026-12-04", db=db
    )
    assert res["selected"]["flagged_count"] == 1
    notes = res["selected"]["items"][0]["notes"]
    assert {n["display_name"] for n in notes} == {"Helper 1", "Helper 2"}
    assert "user:12" not in res["selected"]["issue_markdown"]
    assert "user:99" not in res["selected"]["issue_markdown"]
    assert "Helper 1" in res["selected"]["issue_markdown"]
    assert "Helper 2" in res["selected"]["issue_markdown"]


@pytest.mark.asyncio
async def test_guess_admin_return_counts_and_quality_accept_readonly_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.routes import guess, guess_quality

    ro_token = "r" * 40
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", ro_token)
    monkeypatch.setenv("ADMIN_TOKEN", "a" * 40)

    class _EmptyScalars:
        def all(self):
            return []

    class _EmptyMappings:
        def mappings(self):
            return []

        def all(self):
            return []

    db = AsyncMock()
    db.scalars = AsyncMock(return_value=_EmptyScalars())
    db.execute = AsyncMock(return_value=_EmptyMappings())

    req = _make_request(bearer=ro_token)
    rc = await guess.get_guess_admin_return_counts(req, days=7, end_day=None, db=db)
    assert rc["authorized"] is True
    assert rc["rows"] == []

    q = await guess_quality.get_guess_admin_quality(req, days=7, end_day=None, db=db)
    assert q["authorized"] is True
    assert isinstance(q["rows"], list)
