"""Tests for Taste Arena & Clover companion backend."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import taste_arena as taste_arena_routes
from app.routes.admin_utils import (
    ACCOUNT_ACCESS_LEVEL_STATE_ATTR,
    ACCOUNT_ADMIN_STATE_ATTR,
    ACCOUNT_USER_DISPLAY_NAME_STATE_ATTR,
    ACCOUNT_USER_EMAIL_STATE_ATTR,
    ACCOUNT_USER_ID_STATE_ATTR,
)
from app.services import get_db, get_db_rw
from app.services import taste_arena_service as svc
from app.utils.durable_state import DurableEnvelope, EnvelopeRead


def _make_fake_store():
    """In-memory stand-in for durable_state_snapshots."""
    store: dict[str, DurableEnvelope] = {}

    async def _read(db, identity, *, expected_version=None, max_age_s=0, now=None):
        env = store.get(identity)
        if env is None:
            return EnvelopeRead(status="missing", tier="durable")
        return EnvelopeRead(status="ok", tier="durable", envelope=env)

    async def _publish(db, envelope):
        store[envelope.identity] = envelope
        return {"status": "ok", "identity": envelope.identity, "generation": envelope.generation}

    return store, _read, _publish


def _make_mock_db(added_rows: list | None = None):
    db = MagicMock()

    def _add(obj):
        if added_rows is not None:
            added_rows.append(obj)

    db.add = _add
    db.commit = AsyncMock()
    db.rollback = AsyncMock()

    empty_result = MagicMock()
    empty_result.scalars.return_value.all.return_value = []
    empty_result.scalar_one_or_none.return_value = None
    empty_result.scalar_one.return_value = 0
    empty_result.all.return_value = []
    db.execute = AsyncMock(return_value=empty_result)
    return db


def _build_test_app(*, level: str = "labeler", user_id: int = 42, email: str = "helper@example.com", name: str = "Sam Helper", db=None):
    app = FastAPI()

    @app.middleware("http")
    async def inject_identity(request, call_next):
        if level != "anonymous":
            setattr(request.state, ACCOUNT_ACCESS_LEVEL_STATE_ATTR, level)
            setattr(request.state, ACCOUNT_USER_ID_STATE_ATTR, user_id)
            setattr(request.state, ACCOUNT_USER_EMAIL_STATE_ATTR, email)
            setattr(request.state, ACCOUNT_USER_DISPLAY_NAME_STATE_ATTR, name)
            if level in ("admin", "owner"):
                setattr(request.state, ACCOUNT_ADMIN_STATE_ATTR, email)
        return await call_next(request)

    app.include_router(taste_arena_routes.router, prefix="/api/admin")

    mock_db = db or _make_mock_db()

    async def _dep():
        yield mock_db

    app.dependency_overrides[get_db] = _dep
    app.dependency_overrides[get_db_rw] = _dep
    return app, mock_db


def test_clover_evolution_stages():
    assert svc.compute_clover_stage(0)["stage"] == 1
    assert svc.compute_clover_stage(0)["stage_name"] == "Sprout Scout"
    assert svc.compute_clover_stage(120)["stage"] == 2
    assert svc.compute_clover_stage(120)["stage_name"] == "Clover Kit"
    assert svc.compute_clover_stage(320)["stage"] == 3
    assert svc.compute_clover_stage(320)["stage_name"] == "Line Hound"
    assert svc.compute_clover_stage(650)["stage"] == 4
    assert svc.compute_clover_stage(650)["stage_name"] == "Odds Whisperer"
    assert svc.compute_clover_stage(1100)["stage"] == 5
    assert svc.compute_clover_stage(1100)["stage_name"] == "Golden Oracle"
    assert svc.compute_clover_stage(1500)["next_stage_xp"] is None


def test_state_auth_gates(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-machine-token-value")
    _store, fake_read, fake_publish = _make_fake_store()

    with patch.object(svc, "read_snapshot", fake_read), patch.object(svc, "publish_snapshot", fake_publish):
        anon_app, _ = _build_test_app(level="anonymous")
        assert TestClient(anon_app).get("/api/admin/taste-arena/state").status_code == 403

        reader_app, _ = _build_test_app(level="reader")
        assert TestClient(reader_app).get("/api/admin/taste-arena/state").status_code == 403

        labeler_app, _ = _build_test_app(level="labeler", user_id=77)
        resp = TestClient(labeler_app).get("/api/admin/taste-arena/state")
        assert resp.status_code == 200
        body = resp.json()
        assert body["is_owner"] is False
        assert body["clover"]["stage"] == 1
        assert body["clover"]["stage_name"] == "Sprout Scout"
        assert body["wallet"]["rate_cents"] == 25
        assert body["wallet"]["unpaid_balance_cents"] == 0


def test_next_duel_hides_probabilities_and_check_flag():
    app, _ = _build_test_app(level="labeler", user_id=42)
    resp = TestClient(app).get("/api/admin/taste-arena/next-duel")
    assert resp.status_code == 200
    body = resp.json()
    assert body["duel_id"].startswith("duel_")
    assert "is_check" not in body
    for card_key in ("card_a", "card_b"):
        card = body[card_key]
        assert "options" in card and len(card["options"]) >= 2
        for opt in card["options"]:
            assert "pct" not in opt
            assert "probability" not in opt
            assert "label" in opt


@pytest.mark.parametrize(
    ("verdict", "expected_grade"),
    [
        ("a_better", "interesting"),
        ("b_better", "interesting"),
        ("both_great", "great"),
        ("both_dull", "dull"),
    ],
)
def test_turn_writes_ranking_grade_and_updates_wallet(verdict, expected_grade):
    _store, fake_read, fake_publish = _make_fake_store()
    added: list = []
    db = _make_mock_db(added_rows=added)
    app, _ = _build_test_app(level="labeler", user_id=42, db=db)

    with patch.object(svc, "read_snapshot", fake_read), patch.object(svc, "publish_snapshot", fake_publish):
        client = TestClient(app)
        duel = client.get("/api/admin/taste-arena/next-duel").json()
        turn_resp = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel["duel_id"],
                "card_a_id": duel["card_a"]["id"],
                "card_b_id": duel["card_b"]["id"],
                "guess_a": 50 if duel["card_a"]["kind"] == "binary" else duel["card_a"]["options"][0]["label"],
                "guess_b": 50 if duel["card_b"]["kind"] == "binary" else duel["card_b"]["options"][0]["label"],
                "verdict": verdict,
                "issue_tags": ["too_niche", "invalid_ignored_tag"],
                "play_ms": 2400,
                "enable_llm_quip": False,
            },
        )
        assert turn_resp.status_code == 200
        data = turn_resp.json()
        assert data["earned_cents"] == 25
        assert data["xp_gained"] >= 30
        assert data["wallet"]["unpaid_balance_cents"] == 25
        assert data["wallet"]["earned_today_cents"] == 25
        assert data["clover_state"]["duels_total"] == 1
        assert data["clover_state"]["streak"] == 1
        assert isinstance(data["quip"], str) and len(data["quip"]) > 5
        assert len(added) == 1
        row = added[0]
        assert row.surface == "taste_arena_duel"
        assert row.grade == expected_grade
        assert row.served_card_json["verdict"] == verdict
        assert row.served_card_json["issue_tags"] == ["too_niche"]


def test_turn_stage_up_triggers_when_crossing_threshold():
    store, fake_read, fake_publish = _make_fake_store()
    # Seed user right below stage 2 threshold (120 XP)
    store[svc.profile_identity(55)] = DurableEnvelope.build(
        identity=svc.profile_identity(55),
        schema_version=svc.PROFILE_SCHEMA_VERSION,
        payload={
            "xp": 110,
            "streak": 2,
            "last_played_day": svc.today_pt_str(),
            "duels_today": 2,
            "duels_total": 2,
            "daily_counts": {svc.today_pt_str(): 2},
            "earned_today_cents": 50,
            "unpaid_balance_cents": 50,
            "lifetime_paid_cents": 0,
            "recent_payouts": [],
        },
        source="taste_arena",
    )
    app, _ = _build_test_app(level="labeler", user_id=55)
    with patch.object(svc, "read_snapshot", fake_read), patch.object(svc, "publish_snapshot", fake_publish):
        client = TestClient(app)
        duel = client.get("/api/admin/taste-arena/next-duel").json()
        res = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel["duel_id"],
                "card_a_id": duel["card_a"]["id"],
                "card_b_id": duel["card_b"]["id"],
                "guess_a": 50 if duel["card_a"]["kind"] == "binary" else duel["card_a"]["options"][0]["label"],
                "guess_b": 50 if duel["card_b"]["kind"] == "binary" else duel["card_b"]["options"][0]["label"],
                "verdict": "both_great",
                "play_ms": 1500,
                "enable_llm_quip": False,
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["stage_up"] is True
        assert body["clover_state"]["stage"] == 2
        assert body["clover_state"]["stage_name"] == "Clover Kit"
        assert body["wallet"]["unpaid_balance_cents"] == 75


def test_gemini_quip_uses_header_and_falls_back_on_error(monkeypatch):
    fake_secret = "fake-gemini-key-do-not-echo-999"
    monkeypatch.setenv("GEMINI_API_KEY", fake_secret)
    captured_headers: dict = {}

    class _MockResponse:
        status_code = 200

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": "Market beat you by six points — close enough for coffee."}]
                        }
                    }
                ]
            }

    class _MockClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            captured_headers.update(headers or {})
            return _MockResponse()

    with patch.object(svc.httpx, "AsyncClient", _MockClient):
        quip = asyncio.run(
            svc.generate_clover_quip(
                card_a_title="Card A",
                card_b_title="Card B",
                verdict="a_better",
                accuracy_a_pts=6,
                accuracy_b_pts=14,
                streak=3,
                duel_id="duel_test_1",
                enable_llm_quip=True,
            )
        )
    assert captured_headers.get("x-goog-api-key") == fake_secret
    assert fake_secret not in quip
    assert "Market beat you" in quip

    class _FailingClient(_MockClient):
        async def post(self, url, headers=None, json=None):
            raise RuntimeError(f"boom {fake_secret}")

    with patch.object(svc.httpx, "AsyncClient", _FailingClient):
        fallback_quip = asyncio.run(
            svc.generate_clover_quip(
                card_a_title="Card A",
                card_b_title="Card B",
                verdict="both_dull",
                accuracy_a_pts=35,
                accuracy_b_pts=18,
                streak=1,
                duel_id="duel_test_2",
                enable_llm_quip=True,
            )
        )
    assert fake_secret not in fallback_quip
    assert len(fallback_quip) > 8


def test_owner_endpoints_auth_rate_and_payout():
    store, fake_read, fake_publish = _make_fake_store()
    store[svc.profile_identity(88)] = DurableEnvelope.build(
        identity=svc.profile_identity(88),
        schema_version=svc.PROFILE_SCHEMA_VERSION,
        payload={
            "xp": 140,
            "streak": 4,
            "last_played_day": svc.today_pt_str(),
            "duels_today": 4,
            "duels_total": 10,
            "daily_counts": {svc.today_pt_str(): 4},
            "earned_today_cents": 100,
            "unpaid_balance_cents": 250,
            "lifetime_paid_cents": 500,
            "recent_payouts": [],
            "checks_seen": 2,
            "checks_attentive": 2,
        },
        source="taste_arena",
    )

    helper_user = SimpleNamespace(id=88, email="jamie@example.com", display_name="Jamie", access_level="labeler")
    db = _make_mock_db()

    async def _execute(stmt):
        text_sql = str(stmt)
        res = MagicMock()
        if "FROM users" in text_sql:
            res.scalars.return_value.all.return_value = [helper_user]
            return res
        res.scalars.return_value.all.return_value = []
        res.scalar_one_or_none.return_value = None
        res.scalar_one.return_value = 12
        res.all.return_value = [("taste_arena_duel", 10), ("morning", 5)]
        return res

    db.execute = AsyncMock(side_effect=_execute)

    with patch.object(svc, "read_snapshot", fake_read), patch.object(svc, "publish_snapshot", fake_publish):
        labeler_app, _ = _build_test_app(level="labeler", user_id=88, db=db)
        assert TestClient(labeler_app).get("/api/admin/taste-arena/owner/overview").status_code == 403

        admin_app, _ = _build_test_app(level="admin", user_id=99, db=db)
        assert TestClient(admin_app).get("/api/admin/taste-arena/owner/overview").status_code == 403

        owner_app, _ = _build_test_app(level="owner", user_id=1, email="owner@example.com", db=db)
        client = TestClient(owner_app)

        overview = client.get("/api/admin/taste-arena/owner/overview")
        assert overview.status_code == 200
        ov = overview.json()
        assert ov["impact"]["duels_completed"] == 10
        assert ov["impact"]["total_grades"] == 15
        assert len(ov["helpers"]) == 1
        assert ov["helpers"][0]["unpaid_balance_cents"] == 250
        assert ov["helpers"][0]["rate_cents"] == 25

        rate_res = client.post(
            "/api/admin/taste-arena/owner/helper-rate",
            json={"user_id": 88, "rate_cents": 50},
        )
        assert rate_res.status_code == 200
        assert rate_res.json()["rate_cents"] == 50

        paid_res = client.post(
            "/api/admin/taste-arena/owner/mark-paid",
            json={"user_id": 88, "amount_cents": 150, "note": "Venmo Dec 21"},
        )
        assert paid_res.status_code == 200
        paid = paid_res.json()
        assert paid["paid_cents"] == 150
        assert paid["unpaid_balance_cents"] == 100
        assert paid["lifetime_paid_cents"] == 650

        ov2 = client.get("/api/admin/taste-arena/owner/overview").json()
        assert ov2["helpers"][0]["rate_cents"] == 50
        assert ov2["helpers"][0]["unpaid_balance_cents"] == 100


def test_undo_returns_404_when_no_previous_duel():
    _store, fake_read, fake_publish = _make_fake_store()
    app, _ = _build_test_app(level="labeler", user_id=401)
    with patch.object(svc, "read_snapshot", fake_read), patch.object(svc, "publish_snapshot", fake_publish):
        res = TestClient(app).post("/api/admin/taste-arena/undo", json={})
        assert res.status_code == 404


def test_turn_revision_and_undo_are_idempotent_no_double_payout_or_xp():
    _store, fake_read, fake_publish = _make_fake_store()
    added: list = []
    db = _make_mock_db(added_rows=added)

    async def _execute(stmt):
        text_sql = str(stmt)
        res = MagicMock()
        if "FROM ranking_grades" in text_sql and "slate_id" in text_sql:
            res.scalars.return_value.all.return_value = list(added)
            return res
        res.scalars.return_value.all.return_value = []
        res.scalar_one_or_none.return_value = None
        res.scalar_one.return_value = 0
        res.all.return_value = []
        return res

    db.execute = AsyncMock(side_effect=_execute)
    app, _ = _build_test_app(level="labeler", user_id=42, db=db)

    with patch.object(svc, "read_snapshot", fake_read), patch.object(svc, "publish_snapshot", fake_publish):
        client = TestClient(app)
        duel = client.get("/api/admin/taste-arena/next-duel").json()
        guess_a = 50 if duel["card_a"]["kind"] == "binary" else duel["card_a"]["options"][0]["label"]
        guess_b = 50 if duel["card_b"]["kind"] == "binary" else duel["card_b"]["options"][0]["label"]

        first = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel["duel_id"],
                "card_a_id": duel["card_a"]["id"],
                "card_b_id": duel["card_b"]["id"],
                "guess_a": guess_a,
                "guess_b": guess_b,
                "verdict": "a_better",
                "issue_tags": ["too_niche"],
                "play_ms": 2200,
                "enable_llm_quip": False,
            },
        )
        assert first.status_code == 200
        d1 = first.json()
        assert d1["revised"] is False
        assert d1["earned_cents"] == 25
        assert d1["wallet"]["unpaid_balance_cents"] == 25
        assert d1["clover_state"]["duels_total"] == 1
        assert d1["clover_state"]["streak"] == 1
        first_xp = d1["clover_state"]["xp"]
        assert len(added) == 1

        state = client.get("/api/admin/taste-arena/state").json()
        assert state["has_previous_duel"] is True

        undo_res = client.post("/api/admin/taste-arena/undo", json={})
        assert undo_res.status_code == 200
        undone = undo_res.json()
        assert undone["duel_id"] == duel["duel_id"]
        assert undone["verdict"] == "a_better"
        assert undone["issue_tags"] == ["too_niche"]

        revised = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel["duel_id"],
                "card_a_id": duel["card_a"]["id"],
                "card_b_id": duel["card_b"]["id"],
                "guess_a": guess_a,
                "guess_b": guess_b,
                "verdict": "b_better",
                "issue_tags": ["confusing_wording"],
                "play_ms": 3400,
                "enable_llm_quip": False,
            },
        )
        assert revised.status_code == 200
        d2 = revised.json()
        assert d2["revised"] is True
        assert d2["earned_cents"] == 0
        assert d2["wallet"]["unpaid_balance_cents"] == 25
        assert d2["wallet"]["earned_today_cents"] == 25
        assert d2["xp_gained"] == 0
        assert d2["clover_state"]["xp"] == first_xp
        assert d2["clover_state"]["duels_total"] == 1
        assert d2["clover_state"]["streak"] == 1
        # Still exactly ONE row, updated in place!
        assert len(added) == 1
        assert added[0].served_card_json["verdict"] == "b_better"
        assert added[0].served_card_json["revised"] is True
        assert added[0].note == "confusing_wording"


def test_revision_adjusts_xp_delta_only_when_guess_changes():
    _store, fake_read, fake_publish = _make_fake_store()
    added: list = []
    db = _make_mock_db(added_rows=added)

    async def _execute(stmt):
        text_sql = str(stmt)
        res = MagicMock()
        if "FROM ranking_grades" in text_sql and "slate_id" in text_sql:
            res.scalars.return_value.all.return_value = list(added)
            return res
        res.scalars.return_value.all.return_value = []
        res.scalar_one_or_none.return_value = None
        res.scalar_one.return_value = 0
        res.all.return_value = []
        return res

    db.execute = AsyncMock(side_effect=_execute)
    app, _ = _build_test_app(level="labeler", user_id=43, db=db)

    with patch.object(svc, "read_snapshot", fake_read), patch.object(svc, "publish_snapshot", fake_publish):
        client = TestClient(app)
        # Use fallback card 900001 (62% Yes) and 900002 (6% Yes) directly via POST /turn
        first = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": "duel_delta_check",
                "card_a_id": 900001,
                "card_b_id": 900002,
                "guess_a": 10,  # far off
                "guess_b": 90,  # far off
                "verdict": "a_better",
                "play_ms": 1800,
                "enable_llm_quip": False,
            },
        ).json()
        assert first["xp_gained"] == 30  # 20 base + 10 both guessed

        second = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": "duel_delta_check",
                "card_a_id": 900001,
                "card_b_id": 900002,
                "guess_a": 60,  # spot on (2 pts off <= 8) -> +15 bonus delta
                "guess_b": 90,
                "verdict": "both_great",
                "play_ms": 2500,
                "enable_llm_quip": False,
            },
        ).json()
        assert second["revised"] is True
        assert second["xp_gained"] == 15
        assert second["clover_state"]["xp"] == 45
        assert second["wallet"]["unpaid_balance_cents"] == 25
        assert len(added) == 1
        assert added[0].grade == "great"

