"""Tests for #14353 proposed machinery grouping Keep/Kill feedback and keep-rate script."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.main import app
from app.models.models import RankingJudgment
from app.services import get_db, get_db_rw
import app.utils.machinery_proposal_feedback as mpf_module
from app.utils.machinery_proposal_feedback import (
    MACHINERY_PROPOSAL_ITEM_TYPE,
    MACHINERY_PROPOSAL_SURFACE,
    compute_keep_rate_by_day,
    extract_proposed_groupings_from_feed,
    format_keep_rate_table,
)
from scripts.machinery_proposal_keep_rate import main as keep_rate_cli_main


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        fixed = datetime(2026, 12, 2, 20, 0, 0, tzinfo=timezone.utc)
        return fixed.astimezone(tz) if tz is not None else fixed.replace(tzinfo=None)


class _FakeAsyncDB:
    def __init__(self):
        self.rows: list[RankingJudgment] = []
        self._next_id = 1

    def add(self, row: RankingJudgment) -> None:
        self.rows.append(row)

    async def commit(self) -> None:
        return None

    async def refresh(self, row: RankingJudgment) -> None:
        if getattr(row, "id", None) is None:
            row.id = self._next_id
            self._next_id += 1
        if getattr(row, "created_at", None) is None:
            row.created_at = datetime.now(timezone.utc)

    async def execute(self, stmt):
        matched = [
            r for r in self.rows if getattr(r, "surface", None) == MACHINERY_PROPOSAL_SURFACE
        ]
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(matched)))


def test_extract_proposed_groupings_from_feed_filters_and_dedups():
    items = [
        {"type": "futures", "data": {"id": 123, "name": "Single card"}},
        {
            "type": "bundle",
            "data": {
                "id": "roundup:closest-games-tonight",
                "title": "Closest Games",
                "roundup": {"title": "Closest Games"},
                "items": [{"id": 10, "name": "Game A"}],
            },
        },
        {
            "type": "bundle",
            "data": {
                "id": "roundup:machinery-fed-and-macro",
                "title": "Fed & Macro",
                "items": [
                    {"id": 501, "name": "Fed cuts rates in March?"},
                    {"id": 502, "name": "US CPI over 3% in Q1?"},
                ],
                "roundup": {
                    "machinery_card": {
                        "slug": "machinery-fed-and-macro",
                        "title": "Fed & Macro",
                        "form_id": "ranked_bar_list",
                    }
                },
            },
        },
        # Duplicate proposal id is ignored
        {
            "type": "bundle",
            "data": {
                "id": "roundup:machinery-fed-and-macro",
                "title": "Fed & Macro dup",
                "items": [],
                "roundup": {"machinery_card": {"slug": "machinery-fed-and-macro"}},
            },
        },
    ]

    extracted = extract_proposed_groupings_from_feed(items)
    assert len(extracted) == 1
    assert extracted[0]["grouping_id"] == "roundup:machinery-fed-and-macro"
    assert extracted[0]["slug"] == "machinery-fed-and-macro"
    assert extracted[0]["member_ids"] == [501, 502]
    assert extracted[0]["member_names"] == [
        "Fed cuts rates in March?",
        "US CPI over 3% in Q1?",
    ]


def test_compute_keep_rate_by_day_uses_latest_verdict_per_day_and_group():
    rows = [
        {
            "grouping_id": "roundup:machinery-a",
            "label": "kill",
            "review_day": "2026-12-01",
            "created_at": "2026-12-01T18:00:00Z",
        },
        {
            "grouping_id": "roundup:machinery-a",
            "label": "keep",
            "review_day": "2026-12-01",
            "created_at": "2026-12-01T19:00:00Z",
        },
        {
            "grouping_id": "roundup:machinery-b",
            "label": "kill",
            "review_day": "2026-12-01",
            "created_at": "2026-12-01T20:00:00Z",
        },
        {
            "grouping_id": "roundup:machinery-c",
            "label": "keep",
            "review_day": "2026-12-02",
            "created_at": "2026-12-02T17:00:00Z",
        },
    ]
    summary = compute_keep_rate_by_day(rows)
    assert summary["by_day"] == [
        {"day": "2026-12-02", "keep": 1, "kill": 0, "total": 1, "keep_rate": 1.0},
        {"day": "2026-12-01", "keep": 1, "kill": 1, "total": 2, "keep_rate": 0.5},
    ]
    assert summary["overall"] == {"keep": 2, "kill": 1, "total": 3, "keep_rate": 0.6667}
    assert summary["latest_by_grouping"]["roundup:machinery-a"]["label"] == "keep"


def test_compute_keep_rate_counts_each_distinct_grouping_once_across_days():
    rows = [
        # Groupings a and b judged on Dec 3; grouping a re-answered Keep->Kill on Dec 4
        # and grouping b re-answered Keep->Keep on Dec 4. Distinct total must be 3, not 5.
        {
            "grouping_id": "roundup:machinery-a",
            "label": "keep",
            "review_day": "2026-12-03",
            "title": "Group A",
            "member_ids": [1, 2],
            "member_names": ["M1", "M2"],
            "created_at": "2026-12-03T18:00:00Z",
        },
        {
            "grouping_id": "roundup:machinery-b",
            "label": "keep",
            "review_day": "2026-12-03",
            "title": "Group B",
            "member_ids": [3],
            "member_names": ["M3"],
            "created_at": "2026-12-03T18:05:00Z",
        },
        {
            "grouping_id": "roundup:machinery-a",
            "label": "kill",
            "why": "Changed scope",
            "review_day": "2026-12-04",
            "title": "Group A v2",
            "member_ids": [1, 2, 4],
            "member_names": ["M1", "M2", "M4"],
            "created_at": "2026-12-04T18:00:00Z",
        },
        {
            "grouping_id": "roundup:machinery-b",
            "label": "keep",
            "review_day": "2026-12-04",
            "title": "Group B",
            "member_ids": [3],
            "member_names": ["M3"],
            "created_at": "2026-12-04T18:05:00Z",
        },
        {
            "grouping_id": "roundup:machinery-c",
            "label": "keep",
            "review_day": "2026-12-04",
            "title": "Group C",
            "member_ids": [5],
            "member_names": ["M5"],
            "created_at": "2026-12-04T18:10:00Z",
        },
    ]
    summary = compute_keep_rate_by_day(rows)
    assert summary["by_day"] == [
        {"day": "2026-12-04", "keep": 2, "kill": 1, "total": 3, "keep_rate": 0.6667},
        {"day": "2026-12-03", "keep": 2, "kill": 0, "total": 2, "keep_rate": 1.0},
    ]
    assert summary["overall"] == {"keep": 2, "kill": 1, "total": 3, "keep_rate": 0.6667}
    latest_a = summary["latest_by_grouping"]["roundup:machinery-a"]
    assert latest_a["label"] == "kill"
    assert latest_a["review_day"] == "2026-12-04"
    assert latest_a["title"] == "Group A v2"
    assert latest_a["member_ids"] == [1, 2, 4]
    assert latest_a["member_names"] == ["M1", "M2", "M4"]


def test_machinery_proposal_routes_auth_validation_and_persistence(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-admin-secret-14353")
    monkeypatch.setattr(mpf_module, "datetime", _FrozenDateTime)
    fake_db = _FakeAsyncDB()

    async def _override_db():
        yield fake_db

    prior = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    headers = {"Authorization": "Bearer test-admin-secret-14353"}
    try:
        client = TestClient(app)

        # Unauthenticated calls refused
        assert client.get("/api/admin/ranking-judgments/machinery-proposals").status_code == 403
        assert (
            client.post(
                "/api/admin/ranking-judgments/machinery-proposals",
                json={"grouping_id": "roundup:machinery-a", "label": "keep"},
            ).status_code
            == 403
        )

        # Invalid grouping_id or label rejected cleanly
        assert (
            client.post(
                "/api/admin/ranking-judgments/machinery-proposals",
                headers=headers,
                json={"grouping_id": "roundup:regular-set", "label": "keep"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/admin/ranking-judgments/machinery-proposals",
                headers=headers,
                json={"grouping_id": "roundup:machinery-fed-and-macro", "label": "maybe"},
            ).status_code
            == 422
        )

        # Valid Keep & Kill store rows in ranking_judgments via gold_label_row
        res1 = client.post(
            "/api/admin/ranking-judgments/machinery-proposals",
            headers=headers,
            json={
                "grouping_id": "roundup:machinery-fed-and-macro",
                "label": "keep",
                "why": "Tight topic and clear framing",
                "title": "Fed & Macro",
                "member_ids": [501, 502],
                "member_names": ["Fed cut March?", "CPI above 3%?"],
                "review_day": "2026-12-02",
            },
        )
        assert res1.status_code == 200
        assert res1.json()["label"] == "keep"

        res2 = client.post(
            "/api/admin/ranking-judgments/machinery-proposals",
            headers=headers,
            json={
                "grouping_id": "roundup:machinery-odd-mix",
                "label": "Kill",
                "why": "2 of 4 unrelated",
                "title": "Odd Mix",
                "member_ids": [601, 602, 603, 604],
                "member_names": ["A", "B", "C", "D"],
                "review_day": "2026-12-02",
            },
        )
        assert res2.status_code == 200
        assert res2.json()["label"] == "kill"

        assert len(fake_db.rows) == 2
        stored = fake_db.rows[0]
        assert isinstance(stored, RankingJudgment)
        assert stored.surface == MACHINERY_PROPOSAL_SURFACE
        assert stored.item_type == MACHINERY_PROPOSAL_ITEM_TYPE
        assert stored.market_name == "roundup:machinery-fed-and-macro"
        assert stored.notes == "Tight topic and clear framing"
        assert stored.label_metadata["member_ids"] == [501, 502]
        assert stored.label_metadata["member_names"] == ["Fed cut March?", "CPI above 3%?"]
        assert stored.label_metadata["review_day"] == "2026-12-02"

        listing = client.get(
            "/api/admin/ranking-judgments/machinery-proposals", headers=headers
        )
        assert listing.status_code == 200
        payload = listing.json()
        assert payload["overall"] == {"keep": 1, "kill": 1, "total": 2, "keep_rate": 0.5}
        assert payload["by_day"][0] == {
            "day": "2026-12-02",
            "keep": 1,
            "kill": 1,
            "total": 2,
            "keep_rate": 0.5,
        }
        assert "roundup:machinery-fed-and-macro" in payload["latest_verdicts"]
        assert payload["latest_verdicts"]["roundup:machinery-fed-and-macro"]["member_ids"] == [
            501,
            502,
        ]
        assert payload["latest_verdicts"]["roundup:machinery-fed-and-macro"]["title"] == "Fed & Macro"

        # Call 198: on a later day (2026-12-05), today_verdicts is empty while
        # latest_verdicts still remembers the prior day's answer with title and members.
        class _LaterDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                fixed = datetime(2026, 12, 5, 20, 0, 0, tzinfo=timezone.utc)
                return fixed.astimezone(tz) if tz is not None else fixed.replace(tzinfo=None)

        monkeypatch.setattr(mpf_module, "datetime", _LaterDateTime)
        next_day_listing = client.get(
            "/api/admin/ranking-judgments/machinery-proposals", headers=headers
        )
        assert next_day_listing.status_code == 200
        nd_payload = next_day_listing.json()
        assert nd_payload["today"] == "2026-12-05"
        assert nd_payload["today_verdicts"] == {}
        assert set(nd_payload["latest_verdicts"]) == {
            "roundup:machinery-fed-and-macro",
            "roundup:machinery-odd-mix",
        }
        remembered = nd_payload["latest_verdicts"]["roundup:machinery-fed-and-macro"]
        assert remembered["label"] == "keep"
        assert remembered["why"] == "Tight topic and clear framing"
        assert remembered["review_day"] == "2026-12-02"
        assert remembered["title"] == "Fed & Macro"
        assert remembered["member_ids"] == [501, 502]
        assert remembered["member_names"] == ["Fed cut March?", "CPI above 3%?"]
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)


def test_keep_rate_cli_prints_daily_table(tmp_path, capsys):
    sample = {
        "rows": [
            {"grouping_id": "roundup:machinery-1", "label": "keep", "review_day": "2026-12-02"},
            {"grouping_id": "roundup:machinery-2", "label": "keep", "review_day": "2026-12-02"},
            {"grouping_id": "roundup:machinery-3", "label": "kill", "review_day": "2026-12-01"},
        ]
    }
    in_file = tmp_path / "proposals.json"
    in_file.write_text(json.dumps(sample), encoding="utf-8")

    rc = keep_rate_cli_main(["--input", str(in_file)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "2026-12-02" in out
    assert "100.0%" in out
    assert "2026-12-01" in out
    assert "Overall" in out
    assert "66.7%" in out
    assert "Day" in format_keep_rate_table({"by_day": [], "overall": {"keep": 0, "kill": 0, "total": 0, "keep_rate": None}})


def test_machinery_proposals_readonly_allowlist_and_token_575a(monkeypatch):
    import importlib.util
    from pathlib import Path
    from app.routes import admin_utils

    repo_root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "bainluck_readonly_read_575a", repo_root / "tools" / "admin" / "readonly_read.py"
    )
    assert spec is not None and spec.loader is not None
    rr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rr)

    endpoint = "/api/admin/ranking-judgments/machinery-proposals"
    path, query = rr.validate_request(endpoint)
    assert path == endpoint and query == ""

    ro_token = "-".join(["readonly", "token", "for", "575a", "machinery", "proposals"])
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", ro_token)
    monkeypatch.setenv("ADMIN_SECRET", "-".join(["admin", "secret", "for", "575a", "test"]))
    assert admin_utils.READONLY_TOKEN_MIN_LENGTH <= len(ro_token)

    fake_db = _FakeAsyncDB()
    prior = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = lambda: fake_db
    app.dependency_overrides[get_db_rw] = lambda: fake_db
    try:
        client = TestClient(app)
        ro_headers = {"Authorization": f"Bearer {ro_token}"}
        assert client.get(endpoint, headers=ro_headers).status_code == 200
        assert (
            client.post(
                endpoint,
                headers=ro_headers,
                json={"grouping_id": "roundup:machinery-fed-and-macro", "label": "keep"},
            ).status_code
            == 403
        )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)
