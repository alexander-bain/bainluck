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
    """In-memory stand-in for durable_state_snapshots with real CAS semantics."""
    store: dict[str, DurableEnvelope] = {}

    async def _read(db, identity, *, expected_version=None, max_age_s=0, now=None):
        env = store.get(identity)
        if env is None:
            return EnvelopeRead(status="missing", tier="durable")
        return EnvelopeRead(status="ok", tier="durable", envelope=env)

    async def _publish(db, envelope):
        store[envelope.identity] = envelope
        return {"status": "ok", "identity": envelope.identity, "generation": envelope.generation}

    async def _publish_cas(db, envelope, *, expected_generation=None):
        existing = store.get(envelope.identity)
        if expected_generation is None:
            if existing is not None:
                return {"status": "cas-miss", "identity": envelope.identity, "generation": envelope.generation}
        else:
            if existing is None or int(existing.generation) != int(expected_generation):
                return {"status": "cas-miss", "identity": envelope.identity, "generation": envelope.generation}
        store[envelope.identity] = envelope
        return {"status": "ok", "identity": envelope.identity, "generation": envelope.generation}

    return store, _read, _publish, _publish_cas


def _make_synthetic_markets(count: int = 60):
    markets = []
    outcomes = []
    for i in range(count):
        mid = 500001 + i
        yes_prob = 0.62 if i % 2 == 0 else 0.12
        markets.append(
            SimpleNamespace(
                id=mid,
                name=f"Will synthetic benchmark event {i} happen?",
                category="Tech",
                llm_sport_category=None,
                llm_league=None,
                resolution_date=None,
                commence_time=None,
                close_time=None,
                status="open",
                event_id=None,
                market_tier=2,
                volume_24h=10000.0 - i,
            )
        )
        outcomes.append(
            SimpleNamespace(
                id=mid * 10 + 1,
                market_id=mid,
                name="Yes",
                current_probability=yes_prob,
            )
        )
        outcomes.append(
            SimpleNamespace(
                id=mid * 10 + 2,
                market_id=mid,
                name="No",
                current_probability=round(1.0 - yes_prob, 4),
            )
        )
    return markets, outcomes


def _make_mock_db(added_rows: list | None = None, *, seed_markets: int = 60):
    db = MagicMock()
    markets, outcomes = _make_synthetic_markets(seed_markets)
    market_by_id = {m.id: m for m in markets}
    outcomes_by_mid: dict[int, list] = {}
    for o in outcomes:
        outcomes_by_mid.setdefault(o.market_id, []).append(o)

    def _add(obj):
        if added_rows is not None:
            added_rows.append(obj)

    db.add = _add
    db.commit = AsyncMock()
    db.rollback = AsyncMock()

    async def _execute(stmt):
        text_sql = str(stmt)
        res = MagicMock()
        res.scalars.return_value.all.return_value = []
        res.scalar_one_or_none.return_value = None
        res.scalar_one.return_value = 0
        res.all.return_value = []
        try:
            params = stmt.compile().params
        except Exception:
            params = {}
        if "FROM futures_markets" in text_sql:
            if "futures_markets.id =" in text_sql:
                target_id = params.get("id_1")
                res.scalar_one_or_none.return_value = market_by_id.get(target_id)
            else:
                res.scalars.return_value.all.return_value = list(markets)
        elif "FROM futures_outcomes" in text_sql:
            if "futures_outcomes.market_id IN" in text_sql:
                wanted = set()
                for v in params.values():
                    if isinstance(v, (list, tuple, set)):
                        wanted.update(int(x) for x in v if isinstance(x, int))
                res.scalars.return_value.all.return_value = [
                    o for o in outcomes if o.market_id in wanted
                ]
            elif "futures_outcomes.market_id =" in text_sql:
                target_id = params.get("market_id_1")
                res.scalars.return_value.all.return_value = list(
                    outcomes_by_mid.get(target_id, [])
                )
            else:
                res.scalars.return_value.all.return_value = list(outcomes)
        return res

    db.execute = AsyncMock(side_effect=_execute)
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


def _patch_store(fake_read, fake_publish, fake_publish_cas):
    from contextlib import ExitStack

    from app.services import cu_label_inbox, helper_payouts

    stack = ExitStack()
    # A staged pair also stamps the inbox's first-shown record (#16355), which
    # reads and writes through the inbox module's own names.
    stack.enter_context(patch.object(cu_label_inbox, "read_snapshot", fake_read))
    stack.enter_context(
        patch.object(cu_label_inbox, "publish_cas_snapshot_in_txn", fake_publish_cas)
    )
    stack.enter_context(patch.object(helper_payouts, "read_snapshot", fake_read))
    stack.enter_context(patch.object(svc, "read_snapshot", fake_read))
    stack.enter_context(patch.object(svc, "publish_snapshot", fake_publish))
    stack.enter_context(patch.object(svc, "publish_cas_snapshot", fake_publish_cas))
    stack.enter_context(patch.object(svc, "publish_cas_snapshot_in_txn", fake_publish_cas))
    return stack


def test_state_auth_gates(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-machine-token-value")
    _store, fake_read, fake_publish, fake_cas = _make_fake_store()

    with _patch_store(fake_read, fake_publish, fake_cas):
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
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    app, _ = _build_test_app(level="labeler", user_id=42)
    with _patch_store(fake_read, fake_publish, fake_cas):
        resp = TestClient(app).get("/api/admin/taste-arena/next-duel")
    assert resp.status_code == 200
    body = resp.json()
    assert body["duel_id"].startswith("duel_")
    assert "is_check" not in body
    assert "served_duels" not in body
    for card_key in ("card_a", "card_b"):
        card = body[card_key]
        assert "options" in card and len(card["options"]) >= 2
        for opt in card["options"]:
            assert "pct" not in opt
            assert "probability" not in opt
            assert "label" in opt
    assert body["duel_id"] in store[svc.profile_identity(42)].payload["served_duels"]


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
    _store, fake_read, fake_publish, fake_cas = _make_fake_store()
    added: list = []
    db = _make_mock_db(added_rows=added)
    app, _ = _build_test_app(level="labeler", user_id=42, db=db)

    with _patch_store(fake_read, fake_publish, fake_cas):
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
        # #16556, 3A: a saved pick names its person by account number, never by name.
        assert row.grader == "user:42"
        assert row.served_card_json["grader_id"] == 42 == row.served_card_json["user_id"]
        assert row.served_card_json["audience"] == "helpers"


def test_turn_stage_up_triggers_when_crossing_threshold():
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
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
    with _patch_store(fake_read, fake_publish, fake_cas):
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
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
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

    with _patch_store(fake_read, fake_publish, fake_cas):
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
    _store, fake_read, fake_publish, fake_cas = _make_fake_store()
    app, _ = _build_test_app(level="labeler", user_id=401)
    with _patch_store(fake_read, fake_publish, fake_cas):
        res = TestClient(app).post("/api/admin/taste-arena/undo", json={})
        assert res.status_code == 404


def test_turn_revision_and_undo_are_idempotent_no_double_payout_or_xp():
    _store, fake_read, fake_publish, fake_cas = _make_fake_store()
    added: list = []
    db = _make_mock_db(added_rows=added)

    base_execute = db.execute.side_effect

    async def _execute(stmt):
        text_sql = str(stmt)
        if "FROM ranking_grades" in text_sql and "slate_id" in text_sql:
            res = MagicMock()
            res.scalars.return_value.all.return_value = list(added)
            res.all.return_value = []
            return res
        return await base_execute(stmt)

    db.execute = AsyncMock(side_effect=_execute)
    app, _ = _build_test_app(level="labeler", user_id=42, db=db)

    with _patch_store(fake_read, fake_publish, fake_cas):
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
    _store, fake_read, fake_publish, fake_cas = _make_fake_store()
    added: list = []
    db = _make_mock_db(added_rows=added)

    base_execute = db.execute.side_effect

    async def _execute(stmt):
        text_sql = str(stmt)
        if "FROM ranking_grades" in text_sql and "slate_id" in text_sql:
            res = MagicMock()
            res.scalars.return_value.all.return_value = list(added)
            res.all.return_value = []
            return res
        return await base_execute(stmt)

    db.execute = AsyncMock(side_effect=_execute)
    app, _ = _build_test_app(level="labeler", user_id=43, db=db)

    with _patch_store(fake_read, fake_publish, fake_cas):
        client = TestClient(app)
        # Use synthetic open DB markets 500001 (62% Yes) and 500002 (12% Yes) directly via POST /turn
        first = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": "duel_delta_check",
                "card_a_id": 500001,
                "card_b_id": 500002,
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
                "card_a_id": 500001,
                "card_b_id": 500002,
                "guess_a": 60,  # spot on (2 pts off <= 10) -> +15 bonus delta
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


def test_mark_paid_refuses_zero_balance_never_credited_and_overpay():
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    db = _make_mock_db()
    owner_app, _ = _build_test_app(level="owner", user_id=1, email="owner@example.com", db=db)

    with _patch_store(fake_read, fake_publish, fake_cas):
        client = TestClient(owner_app)
        # Never-credited profile refuses mark-paid
        r_empty = client.post(
            "/api/admin/taste-arena/owner/mark-paid",
            json={"user_id": 999, "amount_cents": 25},
        )
        assert r_empty.status_code == 422

        # Seed balance 50, pay 25, pay 25, replay 25 -> 422 and lifetime stays 50!
        store[svc.profile_identity(90)] = DurableEnvelope.build(
            identity=svc.profile_identity(90),
            schema_version=svc.PROFILE_SCHEMA_VERSION,
            payload={
                "xp": 60,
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
        assert client.post(
            "/api/admin/taste-arena/owner/mark-paid",
            json={"user_id": 90, "amount_cents": 75},
        ).status_code == 422

        ok1 = client.post(
            "/api/admin/taste-arena/owner/mark-paid",
            json={"user_id": 90, "amount_cents": 25},
        )
        assert ok1.status_code == 200
        assert ok1.json()["unpaid_balance_cents"] == 25
        assert ok1.json()["lifetime_paid_cents"] == 25

        ok2 = client.post(
            "/api/admin/taste-arena/owner/mark-paid",
            json={"user_id": 90, "amount_cents": 25},
        )
        assert ok2.status_code == 200
        assert ok2.json()["unpaid_balance_cents"] == 0
        assert ok2.json()["lifetime_paid_cents"] == 50

        replay = client.post(
            "/api/admin/taste-arena/owner/mark-paid",
            json={"user_id": 90, "amount_cents": 25},
        )
        assert replay.status_code == 422
        assert store[svc.profile_identity(90)].payload["lifetime_paid_cents"] == 50


def test_non_durable_publish_returns_503_never_success():
    store, fake_read, _fake_publish, _fake_cas = _make_fake_store()
    db = _make_mock_db()

    async def _failing_publish(db, envelope):
        return {"status": "error", "identity": envelope.identity, "generation": envelope.generation}

    async def _failing_cas(db, envelope, *, expected_generation=None):
        return {"status": "error", "identity": envelope.identity, "generation": envelope.generation}

    store[svc.profile_identity(91)] = DurableEnvelope.build(
        identity=svc.profile_identity(91),
        schema_version=svc.PROFILE_SCHEMA_VERSION,
        payload={
            "xp": 30,
            "streak": 1,
            "last_played_day": svc.today_pt_str(),
            "duels_today": 1,
            "duels_total": 1,
            "daily_counts": {svc.today_pt_str(): 1},
            "earned_today_cents": 25,
            "unpaid_balance_cents": 25,
            "lifetime_paid_cents": 0,
            "recent_payouts": [],
        },
        source="taste_arena",
    )

    labeler_app, _ = _build_test_app(level="labeler", user_id=91, db=db)
    owner_app, _ = _build_test_app(level="owner", user_id=1, email="owner@example.com", db=db)

    with _patch_store(fake_read, _failing_publish, _failing_cas):
        turn_res = TestClient(labeler_app).post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": "duel_nondurable",
                "card_a_id": 500001,
                "card_b_id": 500002,
                "guess_a": 50,
                "guess_b": 10,
                "verdict": "a_better",
                "play_ms": 1200,
                "enable_llm_quip": False,
            },
        )
        assert turn_res.status_code == 503
        assert db.rollback.await_count >= 1

        pay_res = TestClient(owner_app).post(
            "/api/admin/taste-arena/owner/mark-paid",
            json={"user_id": 91, "amount_cents": 25},
        )
        assert pay_res.status_code == 503
        assert store[svc.profile_identity(91)].payload["unpaid_balance_cents"] == 25


def test_concurrent_turn_and_mark_paid_preserve_both_updates():
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[svc.profile_identity(92)] = DurableEnvelope.build(
        identity=svc.profile_identity(92),
        schema_version=svc.PROFILE_SCHEMA_VERSION,
        payload={
            "xp": 30,
            "streak": 1,
            "last_played_day": svc.today_pt_str(),
            "duels_today": 1,
            "duels_total": 1,
            "daily_counts": {svc.today_pt_str(): 1},
            "earned_today_cents": 25,
            "unpaid_balance_cents": 25,
            "lifetime_paid_cents": 0,
            "recent_payouts": [],
        },
        source="taste_arena",
    )
    db = _make_mock_db()

    async def _run():
        with _patch_store(fake_read, fake_publish, fake_cas):
            turn_task = asyncio.create_task(
                svc.submit_duel_turn(
                    db,
                    user_id=92,
                    level="labeler",
                    duel_id="duel_concurrent_1",
                    card_a_id=500001,
                    card_b_id=500002,
                    guess_a=50,
                    guess_b=10,
                    verdict="a_better",
                    issue_tags=[],
                    play_ms=1500,
                    enable_llm_quip=False,
                )
            )
            pay_task = asyncio.create_task(
                svc.mark_helper_paid(
                    db,
                    helper_user_id=92,
                    amount_cents=25,
                    note="concurrent pay",
                    owner_user_id=1,
                )
            )
            await asyncio.gather(turn_task, pay_task)

    asyncio.run(_run())
    final_payload = store[svc.profile_identity(92)].payload
    # Initial 25 + turn 25 - paid 25 = EXACTLY 25 unpaid, 25 lifetime paid!
    assert final_payload["unpaid_balance_cents"] == 25
    assert final_payload["lifetime_paid_cents"] == 25
    assert final_payload["duels_total"] == 2


def test_mark_helper_paid_idempotent_retry_after_lost_reply():
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[svc.profile_identity(120)] = DurableEnvelope.build(
        identity=svc.profile_identity(120),
        schema_version=svc.PROFILE_SCHEMA_VERSION,
        payload={
            "xp": 60,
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
    db = _make_mock_db()
    owner_app, _ = _build_test_app(level="owner", user_id=1, email="owner@example.com", db=db)

    with _patch_store(fake_read, fake_publish, fake_cas):
        client = TestClient(owner_app)
        first = client.post(
            "/api/admin/taste-arena/owner/mark-paid",
            json={"user_id": 120, "amount_cents": 50, "idempotency_key": "payout-1"},
        )
        assert first.status_code == 200
        assert first.json()["idempotent_replay"] is False
        assert first.json()["unpaid_balance_cents"] == 0
        assert first.json()["lifetime_paid_cents"] == 50

        # Retrying the EXACT same key after a lost reply returns the recorded receipt
        retry = client.post(
            "/api/admin/taste-arena/owner/mark-paid",
            json={"user_id": 120, "amount_cents": 50, "client_request_id": "payout-1"},
        )
        assert retry.status_code == 200
        assert retry.json()["idempotent_replay"] is True
        assert retry.json()["paid_cents"] == 50
        assert retry.json()["lifetime_paid_cents"] == 50
        assert retry.json()["unpaid_balance_cents"] == 0

        # A DIFFERENT request on the zero balance is still strictly refused
        non_matching = client.post(
            "/api/admin/taste-arena/owner/mark-paid",
            json={"user_id": 120, "amount_cents": 50, "idempotency_key": "payout-2"},
        )
        assert non_matching.status_code == 422


def test_update_helper_rate_cas_concurrent_edits_and_unavailable_read_503():
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    db = _make_mock_db()

    async def _run_concurrent():
        with _patch_store(fake_read, fake_publish, fake_cas):
            await asyncio.gather(
                svc.update_helper_rate(db, helper_user_id=10, rate_cents=15),
                svc.update_helper_rate(db, helper_user_id=20, rate_cents=50),
            )

    asyncio.run(_run_concurrent())
    saved_rates = store[svc.CONFIG_IDENTITY].payload["helper_rates"]
    assert saved_rates["10"] == 15
    assert saved_rates["20"] == 50

    # Unavailable config read MUST fail closed with 503 instead of wiping overrides
    async def _unavailable_read(db, identity, *, expected_version=None, max_age_s=0, now=None):
        return EnvelopeRead(status="unavailable", tier="durable")

    owner_app, _ = _build_test_app(level="owner", user_id=1, email="owner@example.com", db=db)
    with _patch_store(_unavailable_read, fake_publish, fake_cas):
        res = TestClient(owner_app).post(
            "/api/admin/taste-arena/owner/helper-rate",
            json={"user_id": 10, "rate_cents": 25},
        )
        assert res.status_code == 503
    assert store[svc.CONFIG_IDENTITY].payload["helper_rates"]["10"] == 15


def test_cross_worker_attention_check_records_zero_pct_in_500ms():
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    db = _make_mock_db()
    app, _ = _build_test_app(level="labeler", user_id=130, db=db)

    with _patch_store(fake_read, fake_publish, fake_cas), patch.object(svc.random, "random", return_value=0.01):
        client = TestClient(app)
        duel = client.get("/api/admin/taste-arena/next-duel").json()
        assert duel["duel_id"] in store[svc.profile_identity(130)].payload["check_duel_ids"]

        # Simulate Worker B with completely empty in-memory _PENDING_DUELS
        svc._PENDING_DUELS.clear()

        submit = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel["duel_id"],
                "card_a_id": duel["card_a"]["id"],
                "card_b_id": duel["card_b"]["id"],
                "guess_a": 50 if duel["card_a"]["kind"] == "binary" else 0,
                "guess_b": 50 if duel["card_b"]["kind"] == "binary" else 0,
                "verdict": "a_better",
                "play_ms": 500,  # too fast (< 800ms) -> fails attention check!
                "enable_llm_quip": False,
            },
        )
        assert submit.status_code == 200

    prof = store[svc.profile_identity(130)].payload
    assert prof["checks_seen"] == 1
    assert prof["checks_attentive"] == 0
    assert duel["duel_id"] not in prof["check_duel_ids"]


def test_score_guess_distinguishes_options_sharing_60_char_prefix():
    prefix = "A" * 65
    card = {
        "id": 777,
        "title": "Long label market",
        "category": "Sports",
        "date_line": "Open",
        "kind": "multi",
        "options": [
            {"index": 0, "id": "out_1", "label": f"{prefix} Alpha", "pct": 70},
            {"index": 1, "id": "out_2", "label": f"{prefix} Beta", "pct": 20},
            {"index": 2, "id": "out_3", "label": f"{prefix} Gamma", "pct": 10},
        ],
    }
    actual_0, diff_0, line_0 = svc._score_guess(card, 0)
    actual_1, diff_1, line_1 = svc._score_guess(card, 1)
    assert actual_0 == 70 and diff_0 == 0 and "Nailed the favorite" in line_0
    assert actual_1 == 70 and diff_1 == 50 and "Plot twist" in line_1

    actual_oid, diff_oid, _ = svc._score_guess(card, "out_2")
    assert actual_oid == 70 and diff_oid == 50


def test_two_choice_non_yes_no_market_keeps_both_names_as_multi():
    from types import SimpleNamespace

    market = SimpleNamespace(
        id=888,
        name="Who wins tonight's opener?",
        resolution_date=None,
        commence_time=None,
        llm_sport_category="nba",
        llm_league="NBA",
        category="game",
    )
    outcomes = [
        SimpleNamespace(id=101, name="Boston Celtics", current_probability=0.58),
        SimpleNamespace(id=102, name="New York Knicks", current_probability=0.42),
    ]
    built = svc._build_card_record_from_market(market, outcomes)
    assert built is not None
    assert built["kind"] == "multi"
    assert [o["label"] for o in built["options"]] == ["Boston Celtics", "New York Knicks"]
    assert [o["id"] for o in built["options"]] == ["out_101", "out_102"]


def test_reordered_worker_options_credit_stable_option_id_never_index():
    worker_b_card = {
        "id": 900,
        "title": "Reordered market",
        "category": "Sports",
        "date_line": "Open",
        "kind": "multi",
        "options": [
            {"index": 0, "id": "out_b", "label": "Beta", "pct": 53},
            {"index": 1, "id": "out_a", "label": "Alpha", "pct": 28},
            {"index": 2, "id": "out_c", "label": "Gamma", "pct": 19},
        ],
    }
    # Player picked out_a (was leader on worker A, now #2 on worker B at 28%)
    actual, diff, line = svc._score_guess(worker_b_card, "out_a")
    assert actual == 53
    assert diff == 25  # |53 - 28| — NOT 0!
    assert "Plot twist" in line
    assert "Beta leads at 53%" in line


def test_cross_worker_original_offer_preserved_when_live_card_reorders_or_evicts():
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    db = _make_mock_db()
    app, _ = _build_test_app(level="labeler", user_id=141, db=db)

    original_card_a = {
        "id": 910,
        "title": "Championship leader",
        "category": "Sports",
        "date_line": "Open",
        "kind": "multi",
        "options": [
            {"index": 0, "id": "out_a", "label": "Alpha", "pct": 63},
            {"index": 1, "id": "out_b", "label": "Beta", "pct": 27},
            {"index": 2, "id": "out_c", "label": "Gamma", "pct": 10},
        ],
    }
    original_card_b = {
        "id": 911,
        "title": "Secondary card",
        "category": "Tech",
        "date_line": "Open",
        "kind": "multi",
        "options": [
            {"index": 0, "id": "opt_x", "label": "Team X", "pct": 55},
            {"index": 1, "id": "opt_y", "label": "Team Y", "pct": 45},
        ],
    }
    reordered_card_a = {
        "id": 910,
        "title": "Championship leader",
        "category": "Sports",
        "date_line": "Open",
        "kind": "multi",
        "options": [
            {"index": 0, "id": "out_b", "label": "Beta", "pct": 53},
            {"index": 1, "id": "out_c", "label": "Gamma", "pct": 19},
            {"index": 2, "id": "out_d", "label": "Delta", "pct": 28},
        ],
    }

    async def _fake_deal_cards(_db, *, exclude_ids, **_kwargs):
        return [original_card_a, original_card_b]

    async def _fake_changed_lookup(_db, card_id, cached, **_kwargs):
        if int(card_id) == 910:
            return reordered_card_a
        return original_card_b

    with (
        _patch_store(fake_read, fake_publish, fake_cas),
        patch.object(svc, "_load_live_candidate_cards", side_effect=_fake_deal_cards),
        patch.object(svc, "_resolve_card_for_turn", side_effect=_fake_changed_lookup),
        patch.object(svc.random, "sample", side_effect=lambda pool, k: [original_card_a, original_card_b]),
    ):
        client = TestClient(app)
        duel = client.get("/api/admin/taste-arena/next-duel").json()
        # Simulate Worker B with empty in-memory cache AND changed live card
        svc._PENDING_DUELS.clear()
        turn = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel["duel_id"],
                "card_a_id": 910,
                "card_b_id": 911,
                "guess_a": "out_a",
                "guess_b": "opt_x",
                "verdict": "a_better",
                "play_ms": 1800,
                "enable_llm_quip": False,
            },
        )
        assert turn.status_code == 200
        body = turn.json()
        assert body["accuracy_a_pts"] == 0
        assert body["actual_a"] == 63
        # Exact original (shuffled) option order and percentages preserved across workers.
        assert [o["id"] for o in body["options_a"]] == [o["id"] for o in duel["card_a"]["options"]]
        assert sorted(o["pct"] for o in body["options_a"]) == [10, 27, 63]


def test_cold_worker_companion_quip_matches_warm_worker_when_live_card_changes():
    orig_card_a = {
        "id": 920,
        "title": "Cold vs warm card A",
        "category": "Sports",
        "date_line": "Open",
        "kind": "multi",
        "options": [
            {"index": 0, "id": "out_a", "label": "Alpha", "pct": 63},
            {"index": 1, "id": "out_b", "label": "Beta", "pct": 27},
            {"index": 2, "id": "out_c", "label": "Gamma", "pct": 10},
        ],
    }
    orig_card_b = {
        "id": 921,
        "title": "Cold vs warm card B",
        "category": "Tech",
        "date_line": "Open",
        "kind": "multi",
        "options": [
            {"index": 0, "id": "opt_x", "label": "Team X", "pct": 60},
            {"index": 1, "id": "opt_y", "label": "Team Y", "pct": 40},
        ],
    }
    changed_card_a = {
        "id": 920,
        "title": "Cold vs warm card A",
        "category": "Sports",
        "date_line": "Open",
        "kind": "multi",
        "options": [
            {"index": 0, "id": "out_b", "label": "Beta", "pct": 60},
            {"index": 1, "id": "out_a", "label": "Alpha", "pct": 20},
            {"index": 2, "id": "out_c", "label": "Gamma", "pct": 20},
        ],
    }

    def _run_case(*, cold: bool) -> dict:
        _store, fake_read, fake_publish, fake_cas = _make_fake_store()
        db = _make_mock_db()
        app, _ = _build_test_app(level="labeler", user_id=151 if cold else 150, db=db)

        async def _fake_deal(_db, *, exclude_ids, **_kwargs):
            return [orig_card_a, orig_card_b]

        async def _fake_lookup(_db, card_id, cached, **_kwargs):
            if cached and int(cached.get("id", -1)) == int(card_id):
                return cached
            return changed_card_a if int(card_id) == 920 else orig_card_b

        with (
            _patch_store(fake_read, fake_publish, fake_cas),
            patch.object(svc, "_load_live_candidate_cards", side_effect=_fake_deal),
            patch.object(svc, "_resolve_card_for_turn", side_effect=_fake_lookup),
            patch.object(svc.random, "sample", side_effect=lambda pool, k: [orig_card_a, orig_card_b]),
            patch.object(svc.secrets, "token_hex", return_value="abcdef0123456789"),
        ):
            client = TestClient(app)
            duel = client.get("/api/admin/taste-arena/next-duel").json()
            if cold:
                svc._PENDING_DUELS.clear()
            res = client.post(
                "/api/admin/taste-arena/turn",
                json={
                    "duel_id": duel["duel_id"],
                    "card_a_id": 920,
                    "card_b_id": 921,
                    "guess_a": "out_a",
                    "guess_b": "opt_x",
                    "verdict": "a_better",
                    "play_ms": 1500,
                    "enable_llm_quip": False,
                },
            )
            assert res.status_code == 200
            return res.json()

    warm = _run_case(cold=False)
    cold = _run_case(cold=True)
    assert cold["accuracy_a_pts"] == warm["accuracy_a_pts"] == 0
    assert cold["quip"] == warm["quip"]


def test_build_next_duel_shuffles_multi_option_order_so_favorite_not_always_first():
    multi_a = {
        "id": 930,
        "title": "Shuffled multi A",
        "category": "Sports",
        "date_line": "Open",
        "kind": "multi",
        "options": [
            {"index": 0, "id": "fav", "label": "Favorite", "pct": 60},
            {"index": 1, "id": "two", "label": "Contender 2", "pct": 20},
            {"index": 2, "id": "three", "label": "Contender 3", "pct": 12},
            {"index": 3, "id": "four", "label": "Contender 4", "pct": 8},
        ],
    }
    multi_b = {
        "id": 931,
        "title": "Shuffled multi B",
        "category": "Tech",
        "date_line": "Open",
        "kind": "multi",
        "options": [
            {"index": 0, "id": "fav_b", "label": "Fav B", "pct": 55},
            {"index": 1, "id": "alt_b", "label": "Alt B", "pct": 45},
        ],
    }
    _store, fake_read, fake_publish, fake_cas = _make_fake_store()
    db = _make_mock_db()
    app, _ = _build_test_app(level="labeler", user_id=152, db=db)

    async def _fake_deal(_db, *, exclude_ids, **_kwargs):
        return [multi_a, multi_b]

    first_ids: set[str] = set()
    with (
        _patch_store(fake_read, fake_publish, fake_cas),
        patch.object(svc, "_load_live_candidate_cards", side_effect=_fake_deal),
        patch.object(svc.random, "sample", side_effect=lambda pool, k: [multi_a, multi_b]),
    ):
        client = TestClient(app)
        for _ in range(40):
            _store.clear()
            duel = client.get("/api/admin/taste-arena/next-duel").json()
            first_ids.add(duel["card_a"]["options"][0]["id"])
    assert len(first_ids) >= 2
    assert first_ids != {"fav"}


def test_served_duels_evicts_by_explicit_insertion_order_under_sorted_keys_json():
    import json as _json

    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    db = _make_mock_db()
    app, _ = _build_test_app(level="labeler", user_id=153, db=db)

    async def _sorting_read(db, identity, *, expected_version=None, max_age_s=0, now=None):
        env = store.get(identity)
        if env is None:
            return EnvelopeRead(status="missing", tier="durable")
        round_tripped = DurableEnvelope.build(
            identity=env.identity,
            schema_version=env.schema_version,
            payload=_json.loads(_json.dumps(env.payload, sort_keys=True)),
            generated_at=env.generated_at,
            generation=env.generation,
            source=env.source,
        )
        return EnvelopeRead(status="ok", tier="durable", envelope=round_tripped)

    # 21 equal-width tokens where the 2nd dealt ("0000000000000000") sorts FIRST lexicographically!
    tokens = ["bbbbbbbbbbbbbbbb", "0000000000000000"] + [f"cccccccccccccc{i:02d}" for i in range(19)]
    dealt_ids: list[str] = []
    with (
        _patch_store(_sorting_read, fake_publish, fake_cas),
        # The service's own name for the library, never the library's function: that one
        # is shared by the whole test process, and on Dec 23 something else in it took one
        # of these 21, so the last deal had none left and master went red (#992).
        patch.object(svc, "secrets", SimpleNamespace(token_hex=MagicMock(side_effect=tokens))),
    ):
        client = TestClient(app)
        for _ in range(21):
            resp = client.get("/api/admin/taste-arena/next-duel")
            assert resp.status_code == 200
            dealt_ids.append(resp.json()["duel_id"])

    payload = store[svc.profile_identity(153)].payload
    assert len(payload["served_duels"]) == 20
    assert len(payload["served_duel_order"]) == 20
    # 1st dealt (oldest) evicted; 2nd dealt (lexicographically smallest!) MUST survive.
    assert dealt_ids[0] not in payload["served_duels"]
    assert dealt_ids[1] in payload["served_duels"]


def test_cold_worker_prelock_unavailable_recomputes_quip_from_recovered_offer():
    orig_card_a = {
        "id": 940,
        "title": "Pre-lock outage card A",
        "category": "Sports",
        "date_line": "Open",
        "kind": "multi",
        "options": [
            {"index": 0, "id": "out_a", "label": "Alpha", "pct": 63},
            {"index": 1, "id": "out_b", "label": "Beta", "pct": 27},
            {"index": 2, "id": "out_c", "label": "Gamma", "pct": 10},
        ],
    }
    orig_card_b = {
        "id": 941,
        "title": "Pre-lock outage card B",
        "category": "Tech",
        "date_line": "Open",
        "kind": "multi",
        "options": [
            {"index": 0, "id": "opt_x", "label": "Team X", "pct": 60},
            {"index": 1, "id": "opt_y", "label": "Team Y", "pct": 40},
        ],
    }
    changed_card_a = {
        "id": 940,
        "title": "Pre-lock outage card A",
        "category": "Sports",
        "date_line": "Open",
        "kind": "multi",
        "options": [
            {"index": 0, "id": "out_b", "label": "Beta", "pct": 60},
            {"index": 1, "id": "out_a", "label": "Alpha", "pct": 20},
            {"index": 2, "id": "out_c", "label": "Gamma", "pct": 20},
        ],
    }
    _store, fake_read, fake_publish, fake_cas = _make_fake_store()
    db = _make_mock_db()
    app, _ = _build_test_app(level="labeler", user_id=154, db=db)
    read_calls = {"n": 0}

    async def _fake_deal(_db, *, exclude_ids, **_kwargs):
        return [orig_card_a, orig_card_b]

    async def _fake_lookup(_db, card_id, cached, **_kwargs):
        return changed_card_a if int(card_id) == 940 else orig_card_b

    async def _flaky_prelock_load_profile(*args, **kwargs):
        read_calls["n"] += 1
        if read_calls["n"] == 1:
            raise svc.DurableWriteError("temporary pre-lock read outage")
        return await svc.load_profile_with_generation(*args, **kwargs)

    with (
        _patch_store(fake_read, fake_publish, fake_cas),
        patch.object(svc, "_load_live_candidate_cards", side_effect=_fake_deal),
        patch.object(svc, "_resolve_card_for_turn", side_effect=_fake_lookup),
        patch.object(svc.random, "sample", side_effect=lambda pool, k: [orig_card_a, orig_card_b]),
        patch.object(svc.secrets, "token_hex", return_value="1234567890abcdef"),
    ):
        client = TestClient(app)
        duel = client.get("/api/admin/taste-arena/next-duel").json()
        svc._PENDING_DUELS.clear()
        with patch.object(svc, "load_profile", side_effect=_flaky_prelock_load_profile):
            res = client.post(
                "/api/admin/taste-arena/turn",
                json={
                    "duel_id": duel["duel_id"],
                    "card_a_id": 940,
                    "card_b_id": 941,
                    "guess_a": "out_a",
                    "guess_b": "opt_x",
                    "verdict": "a_better",
                    "play_ms": 1500,
                    "enable_llm_quip": False,
                },
            )
    assert res.status_code == 200
    body = res.json()
    assert body["accuracy_a_pts"] == 0
    expected_quip = svc._deterministic_quip(
        accuracy_a_pts=0,
        accuracy_b_pts=0,
        verdict="a_better",
        streak=1,
        duel_id=duel["duel_id"],
    )
    assert body["quip"] == expected_quip


def test_first_play_ms_preserved_across_revision_crossing_800ms():
    _store, fake_read, fake_publish, fake_cas = _make_fake_store()
    added: list = []
    db = _make_mock_db(added_rows=added)
    app, _ = _build_test_app(level="labeler", user_id=142, db=db)

    with (
        _patch_store(fake_read, fake_publish, fake_cas),
        patch.object(svc.random, "random", return_value=0.01),
    ):
        client = TestClient(app)
        duel_fast = client.get("/api/admin/taste-arena/next-duel").json()
        r1 = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel_fast["duel_id"],
                "card_a_id": duel_fast["card_a"]["id"],
                "card_b_id": duel_fast["card_b"]["id"],
                "guess_a": 50 if duel_fast["card_a"]["kind"] == "binary" else 0,
                "guess_b": 50 if duel_fast["card_b"]["kind"] == "binary" else 0,
                "verdict": "a_better",
                "play_ms": 150,
                "enable_llm_quip": False,
            },
        )
        assert r1.status_code == 200
        r1_rev = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel_fast["duel_id"],
                "card_a_id": duel_fast["card_a"]["id"],
                "card_b_id": duel_fast["card_b"]["id"],
                "guess_a": 50 if duel_fast["card_a"]["kind"] == "binary" else 0,
                "guess_b": 50 if duel_fast["card_b"]["kind"] == "binary" else 0,
                "verdict": "b_better",
                "play_ms": 4000,
                "enable_llm_quip": False,
            },
        )
        assert r1_rev.status_code == 200
        saved = added[-1].served_card_json
        assert saved["play_ms"] == 150
        assert saved["first_play_ms"] == 150
        assert saved["last_revision_play_ms"] == 4000
        undo = client.post("/api/admin/taste-arena/undo", json={}).json()
        assert undo["play_ms"] == 150


def test_next_duel_fails_closed_503_on_exhausted_cas_conflicts():
    _store, fake_read, fake_publish, _fake_cas = _make_fake_store()
    db = _make_mock_db()
    app, _ = _build_test_app(level="labeler", user_id=143, db=db)

    async def _always_miss_cas(_db, _envelope, *, expected_generation):
        return {"status": svc.STATUS_CAS_MISS, "tier": "durable"}

    with _patch_store(fake_read, fake_publish, _always_miss_cas):
        resp = TestClient(app).get("/api/admin/taste-arena/next-duel")
    assert resp.status_code == 503


def test_mark_helper_paid_dedup_survives_20_intervening_records():
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[svc.profile_identity(144)] = DurableEnvelope.build(
        identity=svc.profile_identity(144),
        schema_version=svc.PROFILE_SCHEMA_VERSION,
        payload={
            "xp": 100,
            "streak": 1,
            "last_played_day": svc.today_pt_str(),
            "duels_today": 10,
            "duels_total": 10,
            "daily_counts": {svc.today_pt_str(): 10},
            "earned_today_cents": 5000,
            "unpaid_balance_cents": 5000,
            "lifetime_paid_cents": 0,
            "recent_payouts": [],
        },
        source="taste_arena",
    )
    db = _make_mock_db()
    owner_app, _ = _build_test_app(level="owner", user_id=1, email="owner@example.com", db=db)

    with _patch_store(fake_read, fake_publish, fake_cas):
        client = TestClient(owner_app)
        first = client.post(
            "/api/admin/taste-arena/owner/mark-paid",
            json={"user_id": 144, "amount_cents": 100, "idempotency_key": "payout-first"},
        )
        assert first.status_code == 200
        for idx in range(25):
            r = client.post(
                "/api/admin/taste-arena/owner/mark-paid",
                json={"user_id": 144, "amount_cents": 100, "idempotency_key": f"payout-mid-{idx}"},
            )
            assert r.status_code == 200
        replay = client.post(
            "/api/admin/taste-arena/owner/mark-paid",
            json={"user_id": 144, "amount_cents": 100, "idempotency_key": "payout-first"},
        )
        assert replay.status_code == 200
        assert replay.json()["idempotent_replay"] is True
        assert replay.json()["paid_cents"] == 100
        assert store[svc.profile_identity(144)].payload["lifetime_paid_cents"] == 2600


def test_nearest_chip_and_slider_scoring_spot_on_at_10_pts():
    card = {
        "id": 910001,
        "title": "Sample low-chance binary card?",
        "category": "Politics",
        "date_line": "Open market",
        "kind": "binary",
        "options": [{"label": "Yes", "pct": 1}, {"label": "No", "pct": 99}],
    }
    actual_chip, diff_chip, line_chip = svc._score_guess(card, 10)
    assert actual_chip == 1 and diff_chip == 9
    assert line_chip.startswith("Spot on · 9 pts off")
    assert svc._pick_mood(accuracy_a_pts=9, accuracy_b_pts=25, verdict="both_dull", streak=1) == "delighted"

    actual_slider, diff_slider, line_slider = svc._score_guess(card, 2)
    assert actual_slider == 1 and diff_slider == 1
    assert line_slider.startswith("Spot on · 1 pts off")


def test_live_market_quality_and_prop_ladder_foreign_vetoes():
    def _mkt(mid, name, category="Sports", event_id=None):
        return SimpleNamespace(
            id=mid,
            name=name,
            category=category,
            llm_sport_category=category,
            llm_league=None,
            event_id=event_id,
            resolution_date=None,
            commence_time=None,
        )

    def _out(oid, name, prob):
        return SimpleNamespace(id=oid, name=name, current_probability=prob)

    assert svc._is_disallowed_arena_market_title("Bucks vs. Spurs", "Basketball") is True
    assert svc._is_disallowed_arena_market_title("Trail Blazers vs. Nets", "Basketball") is True
    assert svc._is_disallowed_arena_market_title("When will DHS be funded again?", "Politics") is True
    assert svc._is_disallowed_arena_market_title("French Presidential Election Winner", "Politics") is True
    assert svc._is_disallowed_arena_market_title("Will Sui reach $1.40?", "Markets") is True
    assert svc._is_disallowed_arena_market_title("Will Tesla and SpaceX merge?", "Tech") is False

    # Bundled player-prop container rejected
    prop_card = svc._build_card_record_from_market(
        _mkt(1, "Trail Blazers special"),
        [
            _out(1, "Nets", 0.60),
            _out(2, "Toumani Camara: 3-Pointers Made O/U 2.5", 0.52),
            _out(3, "Ja Morant: Points O/U 9.5", 0.55),
        ],
    )
    assert prop_card is None

    # Non-mutually-exclusive probability sum (> 1.45) rejected
    non_excl = svc._build_card_record_from_market(
        _mkt(2, "NBA milestone bundle"),
        [
            _out(1, "Team Alpha wins 50 games", 0.60),
            _out(2, "Team Beta wins 50 games", 0.60),
            _out(3, "Team Gamma wins 50 games", 0.60),
        ],
    )
    assert non_excl is None

    # Cumulative deadline ladder rejected
    cum_ladder = svc._build_card_record_from_market(
        _mkt(3, "DHS funding resolution", category="Politics"),
        [
            _out(1, "Before Month A", 0.25),
            _out(2, "Before Month B", 0.45),
            _out(3, "Before Month C", 0.70),
        ],
    )
    assert cum_ladder is None

    # Near-settled 1% binary rejected in live fallback (but allowed when enforce_quality=False)
    dead_bin = svc._build_card_record_from_market(
        _mkt(4, "Rare political upset?", category="Politics"),
        [_out(1, "Yes", 0.01), _out(2, "No", 0.99)],
        enforce_quality=True,
    )
    assert dead_bin is None
    dead_bin_resolved = svc._build_card_record_from_market(
        _mkt(4, "Rare political upset?", category="Politics"),
        [_out(1, "Yes", 0.01), _out(2, "No", 0.99)],
        enforce_quality=False,
    )
    assert dead_bin_resolved is not None and dead_bin_resolved["options"][0]["pct"] == 1


def test_staged_latest_wave_drafts_dealt_first_with_footer_context_and_per_user_seen():
    from app.routes import admin_utils
    from app.services import private_card_drafts as drafts_svc

    owner_uid = next(iter(admin_utils.DEFAULT_ADMIN_USER_IDS))
    w7_batch = "label-drafts-research-w7-combos-50"
    w9_combos = "label-drafts-research-w9-combos-50"
    w9_discover = "label-drafts-research-w9-discover-50"

    draft_payload = {
        w7_batch: [
            {
                "item_key": "w7c:01",
                "card": {
                    "title": "Old wave card",
                    "category": "Daily · Culture",
                    "date_line": "versus",
                    "layout": "rows",
                    "preview_rows": [{"label": "Opt A", "percent": 60}, {"label": "Opt B", "percent": 40}],
                },
            },
            {
                "item_key": "w7c:02",
                "card": {
                    "title": "Old wave card 2",
                    "category": "Daily · Culture",
                    "date_line": "versus",
                    "layout": "rows",
                    "preview_rows": [{"label": "Opt C", "percent": 55}, {"label": "Opt D", "percent": 45}],
                },
            },
        ],
        w9_combos: [
            {
                "item_key": "w9c:01",
                "card": {
                    "title": "Which is more likely?",
                    "category": "Daily · Culture",
                    "date_line": "versus",
                    "layout": "rows",
                    "preview_rows": [
                        {"label": "OpenAI runs a Super Bowl ad", "percent": 78},
                        {"label": "Blackpink drops a new song", "percent": 49},
                    ],
                    "footer_note": "At the reveal: Tech firms love Super Bowl airtime.",
                },
            },
            {
                "item_key": "w9c:02",
                "card": {
                    "title": "Which is more likely?",
                    "category": "Daily · Tech & AI",
                    "date_line": "versus",
                    "layout": "rows",
                    "preview_rows": [
                        {"label": "SpaceX docks two Starships in orbit", "percent": 72},
                        {"label": "GTA VI PC port launches early", "percent": 61},
                    ],
                    "footer_note": "At the reveal: Orbital refueling is key for Artemis.",
                },
            },
        ],
        w9_discover: [
            {
                "item_key": "w9d:01",
                "card": {
                    "title": "Will Tesla and SpaceX merge?",
                    "category": "Tech & AI",
                    "date_line": "Open",
                    "layout": "binary",
                    "preview_rows": [{"label": "Yes", "percent": 24}, {"label": "No", "percent": 76}],
                },
            },
            {
                "item_key": "w9d:02",
                "card": {
                    "title": "Will Beyoncé drop a rock album?",
                    "category": "Culture",
                    "date_line": "Open",
                    "layout": "binary",
                    "preview_rows": [{"label": "Yes", "percent": 68}, {"label": "No", "percent": 32}],
                },
            },
        ],
    }

    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload=draft_payload,
        source="labeling",
    )

    owner_app, _ = _build_test_app(level="owner", user_id=owner_uid, db=_make_mock_db())
    helper_app, _ = _build_test_app(level="labeler", user_id=777, db=_make_mock_db())

    with _patch_store(fake_read, fake_publish, fake_cas):
        owner_client = TestClient(owner_app)
        duel = owner_client.get("/api/admin/taste-arena/next-duel").json()
        assert duel["card_a"]["date_line"] == "versus"
        assert duel["card_b"]["date_line"] == "versus"
        # Odds stay stripped pre-guess
        for opt in duel["card_a"]["options"]:
            assert "pct" not in opt

        turn = owner_client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel["duel_id"],
                "card_a_id": duel["card_a"]["id"],
                "card_b_id": duel["card_b"]["id"],
                "guess_a": 0,
                "guess_b": 0,
                "verdict": "both_great",
                "play_ms": 2200,
                "enable_llm_quip": False,
            },
        ).json()
        assert "Super Bowl" in turn["reveal_line_a"] or "Artemis" in turn["reveal_line_a"]
        assert "Super Bowl" in turn["reveal_line_b"] or "Artemis" in turn["reveal_line_b"]

        # Owner now advances from exhausted w9_combos (2/2 seen) to w9_discover!
        duel2 = owner_client.get("/api/admin/taste-arena/next-duel").json()
        assert duel2["card_a"]["kind"] == "binary"
        assert duel2["card_b"]["kind"] == "binary"

        # Separate helper MUST NOT receive owner's private drafts -> gets live_pool!
        helper_client = TestClient(helper_app)
        helper_duel = helper_client.get("/api/admin/taste-arena/next-duel").json()
        assert helper_duel["deck"]["mode"] == "live_pool"
        assert helper_duel["deck"]["wave_complete"] is False
        assert helper_duel["card_a"]["id"] < svc._STAGED_ID_BASE
        assert helper_duel["card_b"]["id"] < svc._STAGED_ID_BASE

        # Helper cannot resolve an owner's staged draft card ID via POST /turn.
        owner_staged_id = duel["card_a"]["id"]
        helper_turn = helper_client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": "duel_helper_probe",
                "card_a_id": owner_staged_id,
                "card_b_id": duel2["card_a"]["id"],
                "guess_a": 0,
                "guess_b": 50,
                "verdict": "both_dull",
                "play_ms": 1200,
                "enable_llm_quip": False,
            },
        ).json()
        assert "Super Bowl" not in helper_turn["reveal_line_a"]
        assert "Artemis" not in helper_turn["reveal_line_a"]


def test_staged_draft_two_graders_prior_offers_wave_complete_and_free_play():
    from app.routes import admin_utils
    from app.services import private_card_drafts as drafts_svc

    owner_uid = next(iter(admin_utils.DEFAULT_ADMIN_USER_IDS))
    other_owner_uid = owner_uid + 500
    w9_combos = "label-drafts-w9-combos-20261221"
    w9_discover = "label-drafts-w9-discover-20261221"
    waveless = "label-drafts-no-wave-extra"

    draft_payload = {
        waveless: [
            {
                "item_key": "nw:01",
                "card": {
                    "title": "Waveless card 1",
                    "category": "Tech",
                    "date_line": "Open",
                    "layout": "binary",
                    "preview_rows": [{"label": "Yes", "percent": 50}, {"label": "No", "percent": 50}],
                },
            },
            {
                "item_key": "nw:02",
                "card": {
                    "title": "Waveless card 2",
                    "category": "Tech",
                    "date_line": "Open",
                    "layout": "binary",
                    "preview_rows": [{"label": "Yes", "percent": 60}, {"label": "No", "percent": 40}],
                },
            },
        ],
        w9_combos: [
            {
                "item_key": "w9c:1",
                "card": {
                    "title": "Wave 9 Combo A",
                    "category": "Sports",
                    "date_line": "versus",
                    "layout": "rows",
                    "preview_rows": [{"label": "Opt A", "percent": 62}, {"label": "Opt B", "percent": 38}],
                },
            },
            {
                "item_key": "w9c:2",
                "card": {
                    "title": "Wave 9 Combo B",
                    "category": "Tech",
                    "date_line": "versus",
                    "layout": "rows",
                    "preview_rows": [{"label": "Opt C", "percent": 55}, {"label": "Opt D", "percent": 45}],
                },
            },
        ],
        w9_discover: [
            {
                "item_key": "w9d:1",
                "card": {
                    "title": "Wave 9 Discover A",
                    "category": "Culture",
                    "date_line": "Open",
                    "layout": "binary",
                    "preview_rows": [{"label": "Yes", "percent": 40}, {"label": "No", "percent": 60}],
                },
            },
            {
                "item_key": "w9d:2",
                "card": {
                    "title": "Wave 9 Discover B",
                    "category": "Economics",
                    "date_line": "Open",
                    "layout": "binary",
                    "preview_rows": [{"label": "Yes", "percent": 70}, {"label": "No", "percent": 30}],
                },
            },
        ],
    }

    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload=draft_payload,
        source="labeling",
    )

    owner_app, _ = _build_test_app(level="owner", user_id=owner_uid, db=_make_mock_db())
    other_owner_app, _ = _build_test_app(level="owner", user_id=other_owner_uid, db=_make_mock_db())

    with _patch_store(fake_read, fake_publish, fake_cas):
        owner_client = TestClient(owner_app)
        other_client = TestClient(other_owner_app)

        # Non-designated owner account NEVER reads owner's drafts.
        other_duel = other_client.get("/api/admin/taste-arena/next-duel").json()
        assert other_duel["deck"]["mode"] == "live_pool"

        # 1st deal offers w9_combos (2/4 remaining -> 0/4 completed before submit)
        d1 = owner_client.get("/api/admin/taste-arena/next-duel").json()
        assert d1["deck"]["mode"] == "staged_wave"
        assert d1["deck"]["wave_label"] == "Wave 9"
        assert d1["deck"]["batch_id"] == w9_combos
        assert d1["deck"]["total_cards"] == 4
        assert d1["deck"]["completed_cards"] == 0
        assert d1["deck"]["remaining_cards"] == 4
        # Prior offers persisted immediately even BEFORE POST /turn!
        offered = store[svc.profile_identity(owner_uid)].payload["offered_draft_keys"]
        assert f"{w9_combos}:w9c:1" in offered
        assert f"{w9_combos}:w9c:2" in offered

        # 2nd deal WITHOUT submitting d1 MUST NOT repeat w9_combos -> advances to w9_discover!
        d2 = owner_client.get("/api/admin/taste-arena/next-duel").json()
        assert d2["deck"]["mode"] == "staged_wave"
        assert d2["deck"]["batch_id"] == w9_discover
        assert d2["deck"]["answered_cards"] == 0
        assert d2["deck"]["completed_cards"] == 0
        assert d2["deck"]["offered_unanswered_cards"] == 2
        assert d2["deck"]["remaining_cards"] == 2

        # 3rd deal reaches finite no_pairs_left stop state (0 answered, 4 unanswered offers!).
        d3 = owner_client.get("/api/admin/taste-arena/next-duel").json()
        assert d3["deck"]["mode"] == "no_pairs_left"
        assert d3["deck"]["wave_complete"] is False
        assert d3["deck"]["no_pairs_available"] is True
        assert d3["deck"]["all_answered"] is False
        assert d3["deck"]["wave_label"] == "Wave 9"
        assert d3["deck"]["answered_cards"] == 0
        assert d3["deck"]["completed_cards"] == 0
        assert d3["deck"]["offered_unanswered_cards"] == 4
        assert d3["deck"]["total_cards"] == 4
        assert d3["deck"]["remaining_cards"] == 0

        # Explicit ?free_play=true enters open practice on live pool!
        d4 = owner_client.get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert d4["deck"]["mode"] == "live_pool"
        assert d4["deck"]["wave_complete"] is False


def test_staged_draft_waveless_only_excluded_and_unknown_eligibility_fails_closed():
    from app.routes import admin_utils
    from app.services import private_card_drafts as drafts_svc

    owner_uid = next(iter(admin_utils.DEFAULT_ADMIN_USER_IDS))
    w9_batch = "label-drafts-w9-only-20261221"
    waveless_only = {
        "label-drafts-no-wave-only": [
            {
                "item_key": "x:1",
                "card": {
                    "title": "Waveless 1",
                    "category": "Tech",
                    "date_line": "Open",
                    "layout": "binary",
                    "preview_rows": [{"label": "Yes", "percent": 50}, {"label": "No", "percent": 50}],
                },
            },
            {
                "item_key": "x:2",
                "card": {
                    "title": "Waveless 2",
                    "category": "Tech",
                    "date_line": "Open",
                    "layout": "binary",
                    "preview_rows": [{"label": "Yes", "percent": 60}, {"label": "No", "percent": 40}],
                },
            },
        ]
    }
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload=waveless_only,
        source="labeling",
    )
    owner_app, _ = _build_test_app(level="owner", user_id=owner_uid, db=_make_mock_db())
    with _patch_store(fake_read, fake_publish, fake_cas):
        res = TestClient(owner_app).get("/api/admin/taste-arena/next-duel").json()
        assert res["deck"]["mode"] == "live_pool"

    # Now stage a valid Wave 9 batch and verify every fail-closed condition.
    w9_payload = {
        w9_batch: [
            {
                "item_key": "k:1",
                "card": {
                    "title": "W9 Card 1",
                    "category": "Tech",
                    "date_line": "Open",
                    "layout": "binary",
                    "preview_rows": [{"label": "Yes", "percent": 50}, {"label": "No", "percent": 50}],
                },
            },
            {
                "item_key": "k:2",
                "card": {
                    "title": "W9 Card 2",
                    "category": "Tech",
                    "date_line": "Open",
                    "layout": "binary",
                    "preview_rows": [{"label": "Yes", "percent": 60}, {"label": "No", "percent": 40}],
                },
            },
        ]
    }
    store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload=w9_payload,
        source="labeling",
    )

    # 1. Corrupt archive snapshot -> fail closed with retryable 503 (never consumes Practice!)
    store[drafts_svc._archive_identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._archive_identity(owner_uid),
        schema_version=drafts_svc.ARCHIVE_VERSION,
        payload={"not_archived": True},
        source="labeling",
    )
    with _patch_store(fake_read, fake_publish, fake_cas):
        res = TestClient(owner_app).get("/api/admin/taste-arena/next-duel")
        assert res.status_code == 503
    store.pop(drafts_svc._archive_identity(owner_uid), None)

    # 2. Failed profile read -> eligibility_known=False -> live_pool (no private drafts)
    async def _run_failed_profile():
        with (
            _patch_store(fake_read, fake_publish, fake_cas),
            patch.object(svc, "load_profile", side_effect=RuntimeError("db down")),
        ):
            cards, meta = await svc._load_staged_draft_cards(
                _make_mock_db(),
                user_id=owner_uid,
                level="owner",
                seen_ids=set(),
                prior_offered_draft_keys=set(),
                eligibility_known=False,
            )
            assert cards == [] and meta is None

    asyncio.run(_run_failed_profile())

    # 3. Failed RankingGrade lookup on either surface -> fail closed (returns [], None)
    class _FailOnDraftQueryDB:
        async def execute(self, stmt):
            text = str(stmt)
            if "ranking_grades" in text:
                raise RuntimeError("ranking_grades unavailable")
            return await _make_mock_db().execute(stmt)

    async def _run_failed_grades():
        with _patch_store(fake_read, fake_publish, fake_cas):
            cards, meta = await svc._load_staged_draft_cards(
                _FailOnDraftQueryDB(),
                user_id=owner_uid,
                level="owner",
                seen_ids=set(),
                prior_offered_draft_keys=set(),
                eligibility_known=True,
            )
            assert cards == [] and meta is None

    asyncio.run(_run_failed_grades())

    # 4. Unattributed row (user_id=None on TASTE_ARENA_SURFACE) excludes the draft card -> wave_complete!
    class _UnattributedArenaDB:
        async def execute(self, stmt):
            text = str(stmt)
            res = MagicMock()
            if "ranking_grades" in text and "served_card_json" in text:
                res.all.return_value = [
                    ("1:2", {"draft_batch_a": w9_batch, "draft_key_a": "k:1", "user_id": None})
                ]
                return res
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            return res

    async def _run_unattributed():
        with _patch_store(fake_read, fake_publish, fake_cas):
            cards, meta = await svc._load_staged_draft_cards(
                _UnattributedArenaDB(),
                user_id=owner_uid,
                level="owner",
                seen_ids=set(),
                prior_offered_draft_keys=set(),
                eligibility_known=True,
            )
            assert cards == []
            assert meta is not None and meta["mode"] == "no_pairs_left"
            assert meta["wave_complete"] is False
            assert meta["no_pairs_available"] is True
            assert meta["answered_cards"] == 0
            assert meta["offered_unanswered_cards"] == 1
            assert meta["unpaired_cards"] == 1

    asyncio.run(_run_unattributed())

    # 5. Blank/legacy grader on drafts_svc.SURFACE excludes the draft card -> no_pairs_left!
    class _LegacyDraftGraderDB:
        async def execute(self, stmt):
            text = str(stmt)
            res = MagicMock()
            if "ranking_grades" in text and "served_card_json" not in text:
                res.all.return_value = [(w9_batch, "k:1", "legacy-display-name")]
                return res
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            return res

    async def _run_legacy_grader():
        with _patch_store(fake_read, fake_publish, fake_cas):
            cards, meta = await svc._load_staged_draft_cards(
                _LegacyDraftGraderDB(),
                user_id=owner_uid,
                level="owner",
                seen_ids=set(),
                prior_offered_draft_keys=set(),
                eligibility_known=True,
            )
            assert cards == []
            assert meta is not None and meta["mode"] == "no_pairs_left"
            assert meta["wave_complete"] is False
            assert meta["no_pairs_available"] is True
            assert meta["answered_cards"] == 0
            assert meta["offered_unanswered_cards"] == 1
            assert meta["unpaired_cards"] == 1

    asyncio.run(_run_legacy_grader())


def test_draft_preserves_all_five_options_and_named_binary_labels_across_shuffles():
    five_row_item = {
        "item_key": "five:01",
        "card": {
            "title": "Five contender card",
            "category": "Sports",
            "date_line": "Open",
            "layout": "rows",
            "preview_rows": [
                {"label": "Contender 1", "percent": 10},
                {"label": "Contender 2", "percent": 12},
                {"label": "Contender 3", "percent": 13},
                {"label": "Contender 4", "percent": 15},
                {"label": "Contender 5", "percent": 50},
            ],
        },
    }
    named_binary_item = {
        "item_key": "nb:01",
        "card": {
            "title": "Named two-choice card",
            "category": "Tech",
            "date_line": "versus",
            "layout": "binary",
            "preview_rows": [
                {"label": "Choice Alpha", "percent": 64},
                {"label": "Choice Beta", "percent": 36},
            ],
        },
    }
    four_row_item = {
        "item_key": "four:01",
        "card": {
            "title": "Four contender control",
            "category": "Sports",
            "date_line": "Open",
            "layout": "rows",
            "preview_rows": [
                {"label": "A", "percent": 40},
                {"label": "B", "percent": 30},
                {"label": "C", "percent": 20},
                {"label": "D", "percent": 10},
            ],
        },
    }
    reversed_yes_no_item = {
        "item_key": "yn:01",
        "card": {
            "title": "Reversed Yes/No control",
            "category": "Economics",
            "date_line": "Open",
            "layout": "binary",
            "preview_rows": [
                {"label": "No", "percent": 73},
                {"label": "Yes", "percent": 27},
            ],
        },
    }
    bad_row_item = {
        "item_key": "bad:01",
        "card": {
            "title": "Malformed row dropped atomically",
            "category": "Sports",
            "date_line": "Open",
            "layout": "rows",
            "preview_rows": [
                {"label": "Valid 1", "percent": 20},
                {"label": "Missing pct"},
            ],
        },
    }
    oversized_item = {
        "item_key": "big:01",
        "card": {
            "title": "Oversized card rejected",
            "category": "Sports",
            "date_line": "Open",
            "layout": "rows",
            "preview_rows": [{"label": f"Opt {i}", "percent": 8} for i in range(13)],
        },
    }

    assert svc._draft_item_to_duel_card("label-drafts-w9-c", bad_row_item) is None
    assert svc._draft_item_to_duel_card("label-drafts-w9-c", oversized_item) is None

    five_card = svc._draft_item_to_duel_card("label-drafts-w9-c", five_row_item)
    assert five_card is not None
    assert five_card["kind"] == "multi"
    assert len(five_card["options"]) == 5

    for seed_i in range(16):
        shuffled = svc._shuffle_multi_options(five_card, seed=f"five-seed-{seed_i}")
        assert len(shuffled["options"]) == 5
        stripped = svc._strip_odds_for_client(shuffled)
        assert len(stripped["options"]) == 5
        for opt in stripped["options"]:
            assert "pct" not in opt
        # 4th original option (opt_3, 15%) is NOT the favorite; 5th (opt_4, 50%) IS!
        _, diff_4th, line_4th = svc._score_guess(shuffled, "opt_3")
        _, diff_5th, line_5th = svc._score_guess(shuffled, "opt_4")
        assert diff_4th == 35 and "Nailed the favorite" not in line_4th
        assert diff_5th == 0 and "Nailed the favorite" in line_5th

    nb_card = svc._draft_item_to_duel_card("label-drafts-w9-c", named_binary_item)
    assert nb_card is not None
    assert nb_card["kind"] == "multi"
    for seed_i in range(16):
        shuffled_nb = svc._shuffle_multi_options(nb_card, seed=f"nb-seed-{seed_i}")
        labels = {o["label"] for o in shuffled_nb["options"]}
        assert labels == {"Choice Alpha", "Choice Beta"}
        _, diff_hit, line_hit = svc._score_guess(shuffled_nb, "Choice Alpha")
        _, diff_miss, line_miss = svc._score_guess(shuffled_nb, "Choice Beta")
        assert diff_hit == 0 and "Nailed the favorite" in line_hit
        assert diff_miss == 28 and "Plot twist" in line_miss

    # Valid controls: 4-row card and reversed No/Yes card
    four_card = svc._draft_item_to_duel_card("label-drafts-w9-c", four_row_item)
    assert four_card is not None and len(four_card["options"]) == 4 and four_card["kind"] == "multi"
    yn_card = svc._draft_item_to_duel_card("label-drafts-w9-c", reversed_yes_no_item)
    assert yn_card is not None and yn_card["kind"] == "binary"
    actual_yes, diff_yes, _ = svc._score_guess(yn_card, 27)
    assert actual_yes == 27 and diff_yes == 0


def test_reopen_48_answered_2_remaining_never_reoffers_and_never_pairs_mixed_kinds():
    from app.routes import admin_utils
    from app.services import private_card_drafts as drafts_svc

    owner_uid = next(iter(admin_utils.DEFAULT_ADMIN_USER_IDS))
    batch_id = "label-drafts-w9-combos-reopen"

    items = [
        {
            "item_key": f"r:{i:02d}",
            "card": {
                "title": f"Combo {i}",
                "category": "Sports",
                "date_line": "versus",
                "layout": "rows",
                "preview_rows": [{"label": "Team A", "percent": 60}, {"label": "Team B", "percent": 40}],
            },
        }
        for i in range(50)
    ]
    # 48 already answered, only r:48 and r:49 remain
    answered_keys = {f"r:{i:02d}" for i in range(48)}

    class _AnsweredDB:
        async def execute(self, stmt):
            text = str(stmt)
            res = MagicMock()
            if "ranking_grades" in text and "served_card_json" not in text:
                res.all.return_value = [(batch_id, k, f"user:{owner_uid}") for k in answered_keys]
                return res
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            return res

    for seed_i in range(10):
        store, fake_read, fake_publish, fake_cas = _make_fake_store()
        store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
            identity=drafts_svc._identity(owner_uid),
            schema_version=drafts_svc.VERSION,
            payload={batch_id: items},
            source="labeling",
        )
        owner_app, _ = _build_test_app(level="owner", user_id=owner_uid, db=_AnsweredDB())
        with _patch_store(fake_read, fake_publish, fake_cas):
            client = TestClient(owner_app)
            first = client.get("/api/admin/taste-arena/next-duel").json()
            assert first["deck"]["mode"] == "staged_wave"
            assert first["deck"]["completed_cards"] == 48
            assert first["deck"]["remaining_cards"] == 2
            # Reopen simulation: clear process-local cache and reload profile on a new request
            svc._PENDING_DUELS.clear()
            second = client.get("/api/admin/taste-arena/next-duel").json()
            assert second["deck"]["mode"] == "no_pairs_left"
            assert second["deck"]["wave_complete"] is False
            assert second["deck"]["no_pairs_available"] is True
            assert second["deck"]["answered_cards"] == 48
            assert second["deck"]["offered_unanswered_cards"] == 2
            assert second["duel_id"] != first["duel_id"]
            offered = store[svc.profile_identity(owner_uid)].payload["offered_draft_keys"]
            assert f"{batch_id}:r:48" in offered and f"{batch_id}:r:49" in offered

    # 1 binary + 1 multi remaining MUST NOT produce a mixed pair -> no_pairs_left!
    mixed_batch = "label-drafts-w9-mixed-leftover"
    mixed_items = [
        {
            "item_key": "m:bin",
            "card": {
                "title": "Binary leftover",
                "category": "Tech",
                "date_line": "Open",
                "layout": "binary",
                "preview_rows": [{"label": "Yes", "percent": 55}, {"label": "No", "percent": 45}],
            },
        },
        {
            "item_key": "m:multi",
            "card": {
                "title": "Named leftover",
                "category": "Sports",
                "date_line": "versus",
                "layout": "binary",
                "preview_rows": [{"label": "Lakers", "percent": 60}, {"label": "Celtics", "percent": 40}],
            },
        },
    ]
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload={mixed_batch: mixed_items},
        source="labeling",
    )
    owner_app, _ = _build_test_app(level="owner", user_id=owner_uid, db=_make_mock_db())
    with _patch_store(fake_read, fake_publish, fake_cas):
        res = TestClient(owner_app).get("/api/admin/taste-arena/next-duel").json()
        assert res["deck"]["mode"] == "no_pairs_left"
        assert res["deck"]["wave_complete"] is False
        assert res["deck"]["no_pairs_available"] is True
        assert res["deck"]["answered_cards"] == 0
        assert res["deck"]["unpaired_cards"] == 2
        assert res["deck"]["remaining_cards"] == 0


def test_archive_outage_alternating_replay_excludes_drafts_when_unavailable():
    from app.routes import admin_utils
    from app.services import private_card_drafts as drafts_svc

    owner_uid = next(iter(admin_utils.DEFAULT_ADMIN_USER_IDS))
    batch_id = "label-drafts-w9-combos-arch"
    draft_payload = {
        batch_id: [
            {
                "item_key": "a:1",
                "card": {
                    "title": "Arch Card 1",
                    "category": "Sports",
                    "date_line": "versus",
                    "layout": "rows",
                    "preview_rows": [{"label": "Alpha", "percent": 60}, {"label": "Beta", "percent": 40}],
                },
            },
            {
                "item_key": "a:2",
                "card": {
                    "title": "Arch Card 2",
                    "category": "Sports",
                    "date_line": "versus",
                    "layout": "rows",
                    "preview_rows": [{"label": "Gamma", "percent": 52}, {"label": "Delta", "percent": 48}],
                },
            },
        ]
    }
    arch_id = drafts_svc._archive_identity(owner_uid)

    for _ in range(10):
        store, fake_read, fake_publish, fake_cas = _make_fake_store()
        store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
            identity=drafts_svc._identity(owner_uid),
            schema_version=drafts_svc.VERSION,
            payload=draft_payload,
            source="labeling",
        )
        phase = {"state": "ok"}

        async def _alternating_read(db, identity, *, expected_version=None, max_age_s=0, now=None):
            if identity == arch_id:
                if phase["state"] == "unavailable":
                    return EnvelopeRead(status="unavailable", tier="durable")
                return EnvelopeRead(status="missing", tier="durable")
            return await fake_read(
                db, identity, expected_version=expected_version, max_age_s=max_age_s, now=now
            )

        owner_app, _ = _build_test_app(level="owner", user_id=owner_uid, db=_make_mock_db())
        with _patch_store(_alternating_read, fake_publish, fake_cas):
            client = TestClient(owner_app)
            # 1. ok -> archive missing (empty) -> unavailable returns retryable 503 (never consumes Practice!)
            phase["state"] = "unavailable"
            outage = client.get("/api/admin/taste-arena/next-duel")
            assert outage.status_code == 503

            # 2. Restored ok -> drafts become eligible again
            phase["state"] = "ok"
            restored = client.get("/api/admin/taste-arena/next-duel").json()
            assert restored["deck"]["mode"] == "staged_wave"
            assert restored["deck"]["batch_id"] == batch_id


def test_checker_7938983148_completion_vs_no_pairs_left_all_four_scenarios():
    from app.routes import admin_utils
    from app.services import private_card_drafts as drafts_svc

    owner_uid = next(iter(admin_utils.DEFAULT_ADMIN_USER_IDS))
    other_uid = owner_uid + 99

    def _make_set(prefix: str, count: int, kind: str = "multi") -> list[dict]:
        rows = (
            [{"label": "Team A", "percent": 60}, {"label": "Team B", "percent": 40}]
            if kind == "multi"
            else [{"label": "Yes", "percent": 60}, {"label": "No", "percent": 40}]
        )
        return [
            {
                "item_key": f"{prefix}:{i:02d}",
                "card": {
                    "title": f"{prefix} card {i}",
                    "category": "Sports",
                    "date_line": "versus" if kind == "multi" else "Open",
                    "layout": "rows" if kind == "multi" else "binary",
                    "preview_rows": rows,
                },
            }
            for i in range(count)
        ]

    class _StatefulGradeDB:
        def __init__(self, draft_rows: list[tuple[str, str, str]]):
            self.draft_rows = list(draft_rows)
            self.arena_rows: list = []

        def add(self, row):
            self.arena_rows.append(row)

        async def commit(self):
            return None

        async def rollback(self):
            return None

        async def execute(self, stmt):
            text = str(stmt)
            res = MagicMock()
            if "ranking_grades" in text:
                if "slate_id" in text and "grader" in text and "ranking_grades.id" not in text:
                    res.all.return_value = list(self.draft_rows)
                    return res
                if "ranking_grades.id" not in text and "served_card_json" in text:
                    res.all.return_value = [
                        (getattr(r, "item_key", ""), getattr(r, "served_card_json", {}))
                        for r in self.arena_rows
                    ]
                    return res
                params = stmt.compile().params if hasattr(stmt, "compile") else {}
                target_slate = next(
                    (v for k, v in params.items() if "slate_id" in k), None
                )
                matched = (
                    [r for r in self.arena_rows if getattr(r, "slate_id", None) == target_slate]
                    if target_slate is not None
                    else list(self.arena_rows)
                )
                res.scalars.return_value.all.return_value = matched
                res.all.return_value = []
                return res
            res.scalars.return_value.all.return_value = []
            res.all.return_value = []
            return res

    # Scenario 1: Two 50-card sets; owner has 49 in Set 1 (1 unpaired) + 0 in Set 2;
    # second grader has all 50 in Set 2.
    set1 = "label-drafts-w9-combos-s1"
    set2 = "label-drafts-w9-discover-s2"
    draft_rows_1 = [(set1, f"s1:{i:02d}", f"user:{owner_uid}") for i in range(49)] + [
        (set2, f"s2:{i:02d}", f"user:{other_uid}") for i in range(50)
    ]
    db1 = _StatefulGradeDB(draft_rows_1)
    store1, r1, p1, c1 = _make_fake_store()
    store1[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload={set1: _make_set("s1", 50, "multi"), set2: _make_set("s2", 50, "binary")},
        source="labeling",
    )
    app1, _ = _build_test_app(level="owner", user_id=owner_uid, db=db1)
    with _patch_store(r1, p1, c1):
        client = TestClient(app1)
        first = client.get("/api/admin/taste-arena/next-duel").json()
        assert first["deck"]["mode"] == "staged_wave"
        assert first["deck"]["answered_cards"] == 49
        assert first["deck"]["completed_cards"] == 49
        assert first["deck"]["total_cards"] == 100
        assert first["deck"]["unpaired_cards"] == 1
        assert first["deck"]["remaining_cards"] == 50

        duel = first
        for step in range(25):
            turn_res = client.post(
                "/api/admin/taste-arena/turn",
                json={
                    "duel_id": duel["duel_id"],
                    "card_a_id": duel["card_a"]["id"],
                    "card_b_id": duel["card_b"]["id"],
                    "guess_a": 50,
                    "guess_b": 50,
                    "verdict": "both_great",
                    "play_ms": 1500,
                    "enable_llm_quip": False,
                },
            )
            assert turn_res.status_code == 200
            duel = client.get("/api/admin/taste-arena/next-duel").json()

        assert duel["deck"]["mode"] == "no_pairs_left"
        assert duel["deck"]["wave_complete"] is False
        assert duel["deck"]["no_pairs_available"] is True
        assert duel["deck"]["all_answered"] is False
        assert duel["deck"]["answered_cards"] == 99
        assert duel["deck"]["total_cards"] == 100
        assert duel["deck"]["unpaired_cards"] == 1

    # Scenario 2: One 50-card set, 48 Classic answers -> open last pair, leave without submitting, reload.
    s_b2 = "label-drafts-w9-combos-b2"
    db2 = _StatefulGradeDB([(s_b2, f"b2:{i:02d}", f"user:{owner_uid}") for i in range(48)])
    store2, r2, p2, c2 = _make_fake_store()
    store2[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload={s_b2: _make_set("b2", 50, "multi")},
        source="labeling",
    )
    app2, _ = _build_test_app(level="owner", user_id=owner_uid, db=db2)
    with _patch_store(r2, p2, c2):
        client = TestClient(app2)
        d_open = client.get("/api/admin/taste-arena/next-duel").json()
        assert d_open["deck"]["mode"] == "staged_wave"
        assert d_open["deck"]["answered_cards"] == 48
        svc._PENDING_DUELS.clear()
        reopen = client.get("/api/admin/taste-arena/next-duel").json()
        state2 = client.get("/api/admin/taste-arena/state").json()
        assert reopen["deck"]["mode"] == "no_pairs_left"
        assert reopen["deck"]["wave_complete"] is False
        assert reopen["deck"]["answered_cards"] == 48
        assert reopen["deck"]["offered_unanswered_cards"] == 2
        assert state2["has_previous_duel"] is False

    # Scenario 3: One 50-card set, 46 Classic answers -> submit 1 pair (48 answered), open last & leave,
    # reopen shows no_pairs_left + has_previous_duel=True, Back+revise updates only submitted pair.
    s_b3 = "label-drafts-w9-combos-b3"
    db3 = _StatefulGradeDB([(s_b3, f"b3:{i:02d}", f"user:{owner_uid}") for i in range(46)])
    store3, r3, p3, c3 = _make_fake_store()
    store3[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload={s_b3: _make_set("b3", 50, "multi")},
        source="labeling",
    )
    app3, _ = _build_test_app(level="owner", user_id=owner_uid, db=db3)
    with _patch_store(r3, p3, c3):
        client = TestClient(app3)
        d_sub = client.get("/api/admin/taste-arena/next-duel").json()
        assert client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": d_sub["duel_id"],
                "card_a_id": d_sub["card_a"]["id"],
                "card_b_id": d_sub["card_b"]["id"],
                "guess_a": 0,
                "guess_b": 0,
                "verdict": "a_better",
                "play_ms": 1200,
                "enable_llm_quip": False,
            },
        ).status_code == 200
        # Open last pair and leave without submitting
        _d_unsub = client.get("/api/admin/taste-arena/next-duel").json()
        svc._PENDING_DUELS.clear()
        reopen3 = client.get("/api/admin/taste-arena/next-duel").json()
        state3 = client.get("/api/admin/taste-arena/state").json()
        assert reopen3["deck"]["mode"] == "no_pairs_left"
        assert reopen3["deck"]["answered_cards"] == 48
        assert reopen3["deck"]["offered_unanswered_cards"] == 2
        assert state3["has_previous_duel"] is True
        undone = client.post("/api/admin/taste-arena/undo", json={}).json()
        assert undone["duel_id"] == d_sub["duel_id"]
        rev = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": d_sub["duel_id"],
                "card_a_id": d_sub["card_a"]["id"],
                "card_b_id": d_sub["card_b"]["id"],
                "guess_a": 0,
                "guess_b": 0,
                "verdict": "b_better",
                "play_ms": 1200,
                "enable_llm_quip": False,
            },
        )
        assert rev.status_code == 200
        assert rev.json()["revised"] is True
        assert len(db3.arena_rows) == 1
        after3 = client.get("/api/admin/taste-arena/next-duel").json()
        assert after3["deck"]["answered_cards"] == 48
        assert after3["deck"]["offered_unanswered_cards"] == 2

    # Scenario 4: Genuine 50/50 completion (46 Classic + 2 Arena pairs + revision of 2nd pair retaining 2 rows).
    s_b4 = "label-drafts-w9-combos-b4"
    db4 = _StatefulGradeDB([(s_b4, f"b4:{i:02d}", f"user:{owner_uid}") for i in range(46)])
    store4, r4, p4, c4 = _make_fake_store()
    store4[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload={s_b4: _make_set("b4", 50, "multi")},
        source="labeling",
    )
    app4, _ = _build_test_app(level="owner", user_id=owner_uid, db=db4)
    with _patch_store(r4, p4, c4):
        client = TestClient(app4)
        for _ in range(2):
            dd = client.get("/api/admin/taste-arena/next-duel").json()
            last_dd = dd
            assert client.post(
                "/api/admin/taste-arena/turn",
                json={
                    "duel_id": dd["duel_id"],
                    "card_a_id": dd["card_a"]["id"],
                    "card_b_id": dd["card_b"]["id"],
                    "guess_a": 0,
                    "guess_b": 0,
                    "verdict": "both_great",
                    "play_ms": 1400,
                    "enable_llm_quip": False,
                },
            ).status_code == 200
        # Revise 2nd pair -> retains 2 Arena rows total
        rev4 = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": last_dd["duel_id"],
                "card_a_id": last_dd["card_a"]["id"],
                "card_b_id": last_dd["card_b"]["id"],
                "guess_a": 0,
                "guess_b": 0,
                "verdict": "a_better",
                "play_ms": 1400,
                "enable_llm_quip": False,
            },
        )
        assert rev4.status_code == 200 and rev4.json()["revised"] is True
        assert len(db4.arena_rows) == 2
        done4 = client.get("/api/admin/taste-arena/next-duel").json()
        assert done4["deck"]["mode"] == "wave_complete"
        assert done4["deck"]["wave_complete"] is True
        assert done4["deck"]["all_answered"] is True
        assert done4["deck"]["no_pairs_available"] is False
        assert done4["deck"]["answered_cards"] == 50
        assert done4["deck"]["total_cards"] == 50
        assert done4["deck"]["offered_unanswered_cards"] == 0
        assert done4["deck"]["unpaired_cards"] == 0


def test_stop_sentinel_turn_rejected_409_without_side_effects():
    from app.routes import admin_utils
    from app.services import private_card_drafts as drafts_svc

    owner_uid = next(iter(admin_utils.DEFAULT_ADMIN_USER_IDS))
    for mode_case in ("wave_complete", "no_pairs_left"):
        batch_id = f"label-drafts-w9-combos-{mode_case[:4]}"
        items = [
            {
                "item_key": f"s:{i}",
                "card": {
                    "title": f"Stop card {i}",
                    "category": "Sports",
                    "date_line": "versus",
                    "layout": "rows",
                    "preview_rows": [{"label": "Opt A", "percent": 60}, {"label": "Opt B", "percent": 40}],
                },
            }
            for i in range(2)
        ]

        class _StopDB:
            def __init__(self):
                self.added = []

            def add(self, row):
                self.added.append(row)

            async def execute(self, stmt):
                text = str(stmt)
                res = MagicMock()
                if "ranking_grades" in text and "slate_id" in text and "grader" in text and "ranking_grades.id" not in text:
                    rows = (
                        [(batch_id, "s:0", f"user:{owner_uid}"), (batch_id, "s:1", f"user:{owner_uid}")]
                        if mode_case == "wave_complete"
                        else [(batch_id, "s:0", f"user:{owner_uid}")]
                    )
                    res.all.return_value = rows
                    return res
                res.all.return_value = []
                res.scalars.return_value.all.return_value = []
                return res

        for _seed in range(5):
            db = _StopDB()
            store, fake_read, fake_publish, fake_cas = _make_fake_store()
            store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
                identity=drafts_svc._identity(owner_uid),
                schema_version=drafts_svc.VERSION,
                payload={batch_id: items},
                source="labeling",
            )
            owner_app, _ = _build_test_app(level="owner", user_id=owner_uid, db=db)
            with _patch_store(fake_read, fake_publish, fake_cas):
                client = TestClient(owner_app)
                stop = client.get("/api/admin/taste-arena/next-duel").json()
                assert stop["deck"]["mode"] == mode_case
                assert stop["duel_id"].startswith("stop_")
                rej = client.post(
                    "/api/admin/taste-arena/turn",
                    json={
                        "duel_id": stop["duel_id"],
                        "card_a_id": stop["card_a"]["id"],
                        "card_b_id": stop["card_b"]["id"],
                        "guess_a": 50,
                        "guess_b": 50,
                        "verdict": "both_great",
                        "play_ms": 1500,
                        "enable_llm_quip": False,
                    },
                )
                assert rej.status_code == 409
                assert len(db.added) == 0
                assert svc.profile_identity(owner_uid) not in store


def test_practice_origin_persisted_across_cold_worker_back_and_revisions():
    added: list = []
    db = _make_mock_db(added_rows=added)
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    app, _ = _build_test_app(level="owner", user_id=1, email="owner@example.com", db=db)

    with _patch_store(fake_read, fake_publish, fake_cas):
        client = TestClient(app)
        for _ in range(4):
            duel = client.get("/api/admin/taste-arena/next-duel?free_play=true").json()
            assert duel["deck"]["mode"] == "live_pool"
            # Cold worker: clear in-memory cache before first submit
            svc._PENDING_DUELS.clear()
            first = client.post(
                "/api/admin/taste-arena/turn",
                json={
                    "duel_id": duel["duel_id"],
                    "card_a_id": duel["card_a"]["id"],
                    "card_b_id": duel["card_b"]["id"],
                    "guess_a": 50 if duel["card_a"]["kind"] == "binary" else 0,
                    "guess_b": 50 if duel["card_b"]["kind"] == "binary" else 0,
                    "verdict": "a_better",
                    "play_ms": 1400,
                    "enable_llm_quip": False,
                },
            )
            assert first.status_code == 200
            saved = added[-1].served_card_json
            assert saved["is_practice"] is True
            assert saved["deck_mode"] == "live_pool"

            # Back + 2 revisions on cold worker -> origin stays live_pool/is_practice=True!
            for new_verdict in ("b_better", "both_great"):
                svc._PENDING_DUELS.clear()
                undone = client.post("/api/admin/taste-arena/undo", json={})
                assert undone.status_code == 200
                rev = client.post(
                    "/api/admin/taste-arena/turn",
                    json={
                        "duel_id": duel["duel_id"],
                        "card_a_id": duel["card_a"]["id"],
                        "card_b_id": duel["card_b"]["id"],
                        "guess_a": 50 if duel["card_a"]["kind"] == "binary" else 0,
                        "guess_b": 50 if duel["card_b"]["kind"] == "binary" else 0,
                        "verdict": new_verdict,
                        "play_ms": 1400,
                        "enable_llm_quip": False,
                    },
                )
                assert rev.status_code == 200 and rev.json()["revised"] is True
                assert added[-1].served_card_json["is_practice"] is True
                assert added[-1].served_card_json["deck_mode"] == "live_pool"


def test_practice_exhaustion_two_graders_no_repeat_no_fallback_and_back_works():
    markets = [
        SimpleNamespace(
            id=710001,
            name="Will synthetic practice event A resolve yes?",
            category="Tech",
            llm_sport_category=None,
            llm_league=None,
            resolution_date=None,
            commence_time=None,
            close_time=None,
            status="open",
            event_id=None,
            market_tier=2,
            volume_24h=9000.0,
        ),
        SimpleNamespace(
            id=710002,
            name="Will synthetic practice event B resolve yes?",
            category="Economics",
            llm_sport_category=None,
            llm_league=None,
            resolution_date=None,
            commence_time=None,
            close_time=None,
            status="open",
            event_id=None,
            market_tier=2,
            volume_24h=8500.0,
        ),
    ]
    outcomes = [
        SimpleNamespace(id=1, market_id=710001, name="Yes", current_probability=0.55),
        SimpleNamespace(id=2, market_id=710001, name="No", current_probability=0.45),
        SimpleNamespace(id=3, market_id=710002, name="Yes", current_probability=0.30),
        SimpleNamespace(id=4, market_id=710002, name="No", current_probability=0.70),
    ]

    class _TwoMarketDB:
        def __init__(self):
            self.added = []
            self.commit = AsyncMock()
            self.rollback = AsyncMock()

        def add(self, row):
            self.added.append(row)

        async def execute(self, stmt):
            sql = str(stmt)
            res = MagicMock()
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            res.scalar_one_or_none.return_value = None
            if "FROM futures_markets" in sql:
                if "futures_markets.id =" in sql:
                    params = stmt.compile().params
                    tid = params.get("id_1")
                    res.scalar_one_or_none.return_value = next((m for m in markets if m.id == tid), None)
                else:
                    res.scalars.return_value.all.return_value = list(markets)
            elif "FROM futures_outcomes" in sql:
                res.scalars.return_value.all.return_value = list(outcomes)
            elif "FROM ranking_grades" in sql:
                if "ranking_grades.id" in sql or "slate_id" in sql:
                    res.scalars.return_value.all.return_value = list(self.added)
                else:
                    res.all.return_value = [
                        (r.item_key, r.served_card_json) for r in self.added
                    ]
            return res

    db = _TwoMarketDB()
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    app_a, _ = _build_test_app(level="labeler", user_id=201, email="a@example.com", db=db)
    app_b, _ = _build_test_app(level="labeler", user_id=202, email="b@example.com", db=db)

    with _patch_store(fake_read, fake_publish, fake_cas):
        client_a = TestClient(app_a)
        duel_a = client_a.get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert {duel_a["card_a"]["id"], duel_a["card_b"]["id"]} == {710001, 710002}
        assert duel_a["deck"]["mode"] == "live_pool"

        saved_a = client_a.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel_a["duel_id"],
                "card_a_id": duel_a["card_a"]["id"],
                "card_b_id": duel_a["card_b"]["id"],
                "guess_a": 55,
                "guess_b": 30,
                "verdict": "a_better",
                "play_ms": 1500,
                "enable_llm_quip": False,
            },
        )
        assert saved_a.status_code == 200
        assert len(db.added) == 1

        stop_a = client_a.get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert stop_a["duel_id"].startswith("stop_")
        assert stop_a["deck"]["mode"] == "practice_exhausted"
        assert stop_a["deck"]["no_pairs_available"] is True
        assert stop_a["card_a"]["id"] == 0 and stop_a["card_b"]["id"] == 0

        # Submitting stop sentinel OR fallback example card IDs returns HTTP 409 with zero new rows.
        for bad_payload in (
            {
                "duel_id": stop_a["duel_id"],
                "card_a_id": stop_a["card_a"]["id"],
                "card_b_id": stop_a["card_b"]["id"],
            },
            {
                "duel_id": "duel_fake_fallback",
                "card_a_id": 900001,
                "card_b_id": 900002,
            },
        ):
            rej = client_a.post(
                "/api/admin/taste-arena/turn",
                json={
                    **bad_payload,
                    "guess_a": 50,
                    "guess_b": 50,
                    "verdict": "both_great",
                    "play_ms": 1200,
                    "enable_llm_quip": False,
                },
            )
            assert rej.status_code == 409
            assert len(db.added) == 1

        # Back + revise works cleanly on Grader A keeping 1 row.
        undo_a = client_a.post("/api/admin/taste-arena/undo", json={})
        assert undo_a.status_code == 200
        assert undo_a.json()["duel_id"] == duel_a["duel_id"]
        rev_a = client_a.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel_a["duel_id"],
                "card_a_id": duel_a["card_a"]["id"],
                "card_b_id": duel_a["card_b"]["id"],
                "guess_a": 55,
                "guess_b": 30,
                "verdict": "b_better",
                "play_ms": 1500,
                "enable_llm_quip": False,
            },
        )
        assert rev_a.status_code == 200 and rev_a.json()["revised"] is True
        assert len(db.added) == 1

        # Grader B still sees the full eligible pair (2/2), and a 2nd unanswered deal exhausts!
        client_b = TestClient(app_b)
        duel_b = client_b.get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert {duel_b["card_a"]["id"], duel_b["card_b"]["id"]} == {710001, 710002}
        stop_b = client_b.get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert stop_b["duel_id"].startswith("stop_")
        assert stop_b["deck"]["mode"] == "practice_exhausted"


def test_practice_history_survives_over_200_other_grader_rows():
    markets = [
        SimpleNamespace(
            id=720001 + i,
            name=f"Will synthetic history event {i} resolve yes?",
            category="Tech",
            llm_sport_category=None,
            llm_league=None,
            resolution_date=None,
            commence_time=None,
            close_time=None,
            status="open",
            event_id=None,
            market_tier=2,
            volume_24h=9000.0 - i,
        )
        for i in range(4)
    ]
    outcomes = []
    for m in markets:
        outcomes.append(SimpleNamespace(id=m.id * 10 + 1, market_id=m.id, name="Yes", current_probability=0.55))
        outcomes.append(SimpleNamespace(id=m.id * 10 + 2, market_id=m.id, name="No", current_probability=0.45))

    # Grader A (301) already graded (720001, 720002), buried beneath 250 rows from Grader B (302).
    arena_rows = [
        ("720001:720002", {"user_id": 301, "card_a_id": 720001, "card_b_id": 720002}),
    ] + [
        (f"{800000 + i}:{800500 + i}", {"user_id": 302, "card_a_id": 800000 + i, "card_b_id": 800500 + i})
        for i in range(250)
    ]

    class _HistoryDB:
        async def execute(self, stmt):
            sql = str(stmt)
            res = MagicMock()
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            if "FROM futures_markets" in sql:
                res.scalars.return_value.all.return_value = list(markets)
            elif "FROM futures_outcomes" in sql:
                res.scalars.return_value.all.return_value = list(outcomes)
            elif "FROM ranking_grades" in sql and "surface !=" not in sql:
                res.all.return_value = list(arena_rows)
            return res

    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    app_a, _ = _build_test_app(level="labeler", user_id=301, email="a@example.com", db=_HistoryDB())

    with _patch_store(fake_read, fake_publish, fake_cas):
        client = TestClient(app_a)
        duel = client.get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert {duel["card_a"]["id"], duel["card_b"]["id"]} == {720003, 720004}
        stop = client.get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert stop["duel_id"].startswith("stop_")
        assert stop["deck"]["mode"] == "practice_exhausted"


def test_live_card_builder_lone_priced_no_and_incomplete_named_contestants():
    market = SimpleNamespace(
        id=730001,
        name="Will synthetic builder event pass?",
        category="Tech",
        llm_sport_category=None,
        llm_league=None,
        resolution_date=None,
        commence_time=None,
        close_time=None,
        status="open",
        event_id=None,
        market_tier=2,
        volume_24h=5000.0,
    )

    # Lone priced No=0.70 -> Yes=30, No=70
    card_lone_no = svc._build_card_record_from_market(
        market, [SimpleNamespace(id=1, name="No", current_probability=0.70)]
    )
    assert card_lone_no is not None and card_lone_no["kind"] == "binary"
    assert [(o["label"], o["pct"]) for o in card_lone_no["options"]] == [("Yes", 30), ("No", 70)]

    # Yes=None, No=0.70 -> Yes=30, No=70
    card_yes_none = svc._build_card_record_from_market(
        market,
        [
            SimpleNamespace(id=1, name="Yes", current_probability=None),
            SimpleNamespace(id=2, name="No", current_probability=0.70),
        ],
    )
    assert card_yes_none is not None and card_yes_none["kind"] == "binary"
    assert [(o["label"], o["pct"]) for o in card_yes_none["options"]] == [("Yes", 30), ("No", 70)]

    # Lone priced Yes=0.70 -> Yes=70, No=30
    card_lone_yes = svc._build_card_record_from_market(
        market, [SimpleNamespace(id=1, name="Yes", current_probability=0.70)]
    )
    assert card_lone_yes is not None and card_lone_yes["kind"] == "binary"
    assert [(o["label"], o["pct"]) for o in card_lone_yes["options"]] == [("Yes", 70), ("No", 30)]

    # Broken row No=0.70, Yes=0.0 -> rejected
    assert (
        svc._build_card_record_from_market(
            market,
            [
                SimpleNamespace(id=1, name="No", current_probability=0.70),
                SimpleNamespace(id=2, name="Yes", current_probability=0.0),
            ],
        )
        is None
    )

    # Mixed Yes/No + named contestant -> rejected
    assert (
        svc._build_card_record_from_market(
            market,
            [
                SimpleNamespace(id=1, name="Yes", current_probability=0.50),
                SimpleNamespace(id=2, name="Candidate Alpha", current_probability=0.50),
            ],
        )
        is None
    )

    # Lone named contestant rejected for BOTH enforce_quality=True and False
    for eq in (True, False):
        assert (
            svc._build_card_record_from_market(
                market,
                [SimpleNamespace(id=1, name="Candidate Alpha", current_probability=0.45)],
                enforce_quality=eq,
            )
            is None
        )

    # Incomplete multi-contestant field -> rejected
    assert (
        svc._build_card_record_from_market(
            market,
            [
                SimpleNamespace(id=1, name="Candidate Alpha", current_probability=0.55),
                SimpleNamespace(id=2, name="Candidate Beta", current_probability=None),
            ],
        )
        is None
    )


def _mk_live_market(
    mid: int,
    name: str,
    *,
    source: str = "kalshi",
    external_id: str | None = None,
    category: str = "Tech",
):
    return SimpleNamespace(
        id=mid,
        name=name,
        source=source,
        external_id=external_id or f"EXT-{mid}",
        category=category,
        llm_sport_category=None,
        llm_league=None,
        resolution_date=None,
        commence_time=None,
        close_time=None,
        status="open",
        event_id=None,
        market_tier=2,
        volume_24h=9000.0 - (mid % 100),
    )


def _mk_binary_outcomes(mid: int, yes_prob: float = 0.55):
    return [
        SimpleNamespace(id=mid * 10 + 1, market_id=mid, name="Yes", current_probability=yes_prob),
        SimpleNamespace(
            id=mid * 10 + 2,
            market_id=mid,
            name="No",
            current_probability=round(1.0 - yes_prob, 4),
        ),
    ]


def test_cross_venue_equivalent_wording_blocked_after_save_offer_and_classic_grade():
    # Helper picks a non-fun-reserved external_id deterministically.
    from app.utils.fun_label_batch import FUN_SINGLES, fun_item_key, fun_reserved

    def _clean_ext(venue: str, prefix: str) -> str:
        for i in range(100):
            cand = f"{prefix}-{i}"
            if not fun_reserved(FUN_SINGLES, fun_item_key((venue, cand))):
                return cand
        raise AssertionError("could not find clean external id")

    # 1) Arena saved grade blocks cross-venue punctuation/ampersand variant for Grader 1, NOT Grader 2.
    m1_a = _mk_live_market(740001, "Will Alpha and Beta merge?", source="kalshi", external_id=_clean_ext("kalshi", "KMA"))
    m1_b = _mk_live_market(740002, "Will Gamma hit record sales?", source="kalshi", external_id=_clean_ext("kalshi", "KMG"))
    m2_a = _mk_live_market(740003, "Will Alpha & Beta merge?!", source="polymarket", external_id=_clean_ext("polymarket", "PMA"))
    m2_b = _mk_live_market(740004, "Will Delta open a second plant?", source="polymarket", external_id=_clean_ext("polymarket", "PMD"))
    all_markets = [m1_a, m1_b, m2_a, m2_b]
    all_outcomes = []
    for m in all_markets:
        all_outcomes.extend(_mk_binary_outcomes(m.id, 0.55))

    class _WordingDB:
        def __init__(self, arena_rows, non_arena_rows, active_markets):
            self.arena_rows = arena_rows
            self.non_arena_rows = non_arena_rows
            self.active_markets = active_markets
            self.added = []
            self.commit = AsyncMock()
            self.rollback = AsyncMock()

        def add(self, row):
            self.added.append(row)

        async def execute(self, stmt):
            sql = str(stmt)
            res = MagicMock()
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            res.scalar_one_or_none.return_value = None
            try:
                params = stmt.compile().params
            except Exception:
                params = {}
            if "FROM futures_markets" in sql:
                if "SELECT futures_markets.name" in sql:
                    wanted = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set)):
                            wanted.update(int(x) for x in v if isinstance(x, int))
                    res.all.return_value = [(m.name,) for m in all_markets if m.id in wanted]
                elif "SELECT futures_markets.id, futures_markets.name" in sql:
                    wanted_pairs = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set)):
                            for item in v:
                                if isinstance(item, tuple) and len(item) == 2:
                                    wanted_pairs.add((str(item[0]).lower(), str(item[1])))
                    res.all.return_value = [
                        (m.id, m.name) for m in all_markets if (m.source, m.external_id) in wanted_pairs
                    ]
                else:
                    res.scalars.return_value.all.return_value = list(self.active_markets)
            elif "FROM futures_outcomes" in sql:
                res.scalars.return_value.all.return_value = list(all_outcomes)
            elif "FROM ranking_grades" in sql:
                if "surface !=" in sql:
                    res.all.return_value = list(self.non_arena_rows)
                else:
                    res.all.return_value = list(self.arena_rows)
            return res

    # Case A: saved Arena row for Grader 1 on m1_a/m1_b -> m2_a ("Alpha & Beta?!") blocked!
    saved_arena = [
        ("740001:740002", {"user_id": 401, "card_a_id": 740001, "card_b_id": 740002, "card_a_title": m1_a.name, "card_b_title": m1_b.name})
    ]
    db_saved = _WordingDB(saved_arena, [], [m2_a, m2_b])
    _store, fake_read, fake_publish, fake_cas = _make_fake_store()
    app_1, _ = _build_test_app(level="labeler", user_id=401, email="g1@example.com", db=db_saved)
    app_2, _ = _build_test_app(level="labeler", user_id=402, email="g2@example.com", db=db_saved)
    with _patch_store(fake_read, fake_publish, fake_cas):
        stop_1 = TestClient(app_1).get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert stop_1["duel_id"].startswith("stop_") and stop_1["deck"]["mode"] == "practice_exhausted"
        deal_2 = TestClient(app_2).get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert {deal_2["card_a"]["id"], deal_2["card_b"]["id"]} == {740003, 740004}

    # Case B: unanswered Arena offer (after clearing memory!) blocks m2_a for Grader 1, NOT Grader 2!
    store_b, fake_read_b, fake_publish_b, fake_cas_b = _make_fake_store()
    db_offer_1 = _WordingDB([], [], [m1_a, m1_b])
    db_offer_2 = _WordingDB([], [], [m2_a, m2_b])
    app_o1, _ = _build_test_app(level="labeler", user_id=403, email="o1@example.com", db=db_offer_1)
    app_o1_next, _ = _build_test_app(level="labeler", user_id=403, email="o1@example.com", db=db_offer_2)
    app_o2, _ = _build_test_app(level="labeler", user_id=404, email="o2@example.com", db=db_offer_2)
    with _patch_store(fake_read_b, fake_publish_b, fake_cas_b):
        first_offer = TestClient(app_o1).get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert {first_offer["card_a"]["id"], first_offer["card_b"]["id"]} == {740001, 740002}
        svc._PENDING_DUELS.clear()
        stop_offer = TestClient(app_o1_next).get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert stop_offer["duel_id"].startswith("stop_") and stop_offer["deck"]["mode"] == "practice_exhausted"
        deal_o2 = TestClient(app_o2).get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert {deal_o2["card_a"]["id"], deal_o2["card_b"]["id"]} == {740003, 740004}

    # Case C: Classic user:{uid} grade (with venue:ext key AND title) blocks m2_a for Grader 1, NOT Grader 2!
    classic_rows = [
        (f"fun:{m1_a.source}:{m1_a.external_id}", {"card": {"title": m1_a.name}}),
    ]
    db_c1 = _WordingDB([], classic_rows, [m2_a, m2_b])
    db_c2 = _WordingDB([], [], [m2_a, m2_b])
    _store_c, fake_read_c, fake_publish_c, fake_cas_c = _make_fake_store()
    app_c1, _ = _build_test_app(level="labeler", user_id=405, email="c1@example.com", db=db_c1)
    app_c2, _ = _build_test_app(level="labeler", user_id=406, email="c2@example.com", db=db_c2)
    with _patch_store(fake_read_c, fake_publish_c, fake_cas_c):
        stop_c1 = TestClient(app_c1).get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert stop_c1["duel_id"].startswith("stop_") and stop_c1["deck"]["mode"] == "practice_exhausted"
        deal_c2 = TestClient(app_c2).get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert {deal_c2["card_a"]["id"], deal_c2["card_b"]["id"]} == {740003, 740004}


def test_identical_cross_venue_pair_never_dealt_opposite_each_other():
    from app.utils.fun_label_batch import FUN_SINGLES, fun_item_key, fun_reserved

    def _clean_ext(venue: str, prefix: str) -> str:
        for i in range(100):
            cand = f"{prefix}-{i}"
            if not fun_reserved(FUN_SINGLES, fun_item_key((venue, cand))):
                return cand
        raise AssertionError("could not find clean external id")

    m_a = _mk_live_market(750001, "Will Alpha and Beta merge?", source="kalshi", external_id=_clean_ext("kalshi", "KDUP"))
    m_b = _mk_live_market(750002, "Will Alpha & Beta merge?!", source="polymarket", external_id=_clean_ext("polymarket", "PDUP"))
    outcomes = _mk_binary_outcomes(750001, 0.52) + _mk_binary_outcomes(750002, 0.54)

    class _DupDB:
        async def execute(self, stmt):
            sql = str(stmt)
            res = MagicMock()
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            if "FROM futures_markets" in sql:
                res.scalars.return_value.all.return_value = [m_a, m_b]
            elif "FROM futures_outcomes" in sql:
                res.scalars.return_value.all.return_value = outcomes
            return res

    _store, fake_read, fake_publish, fake_cas = _make_fake_store()
    app, _ = _build_test_app(level="labeler", user_id=410, email="dup@example.com", db=_DupDB())
    with _patch_store(fake_read, fake_publish, fake_cas):
        res = TestClient(app).get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert res["duel_id"].startswith("stop_")
        assert res["deck"]["mode"] == "practice_exhausted"


def test_fun_reserved_singles_excluded_for_all_graders():
    from app.utils.fun_label_batch import FUN_SINGLES, fun_item_key, fun_reserved

    reserved_ext = next(
        f"RES-{i}" for i in range(100) if fun_reserved(FUN_SINGLES, fun_item_key(("kalshi", f"RES-{i}")))
    )
    clean_exts = [
        cand
        for i in range(100)
        if not fun_reserved(FUN_SINGLES, fun_item_key(("kalshi", (cand := f"CLN-{i}"))))
    ][:2]
    m_res = _mk_live_market(760001, "Will reserved synthetic event resolve?", source="kalshi", external_id=reserved_ext)
    m_c1 = _mk_live_market(760002, "Will clean synthetic event one resolve?", source="kalshi", external_id=clean_exts[0])
    m_c2 = _mk_live_market(760003, "Will clean synthetic event two resolve?", source="kalshi", external_id=clean_exts[1])
    outcomes = (
        _mk_binary_outcomes(760001, 0.55)
        + _mk_binary_outcomes(760002, 0.55)
        + _mk_binary_outcomes(760003, 0.45)
    )

    class _ReservedDB:
        async def execute(self, stmt):
            sql = str(stmt)
            res = MagicMock()
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            if "FROM futures_markets" in sql:
                res.scalars.return_value.all.return_value = [m_res, m_c1, m_c2]
            elif "FROM futures_outcomes" in sql:
                res.scalars.return_value.all.return_value = outcomes
            return res

    _store, fake_read, fake_publish, fake_cas = _make_fake_store()
    app_1, _ = _build_test_app(level="labeler", user_id=421, email="r1@example.com", db=_ReservedDB())
    app_2, _ = _build_test_app(level="labeler", user_id=422, email="r2@example.com", db=_ReservedDB())
    with _patch_store(fake_read, fake_publish, fake_cas):
        d1 = TestClient(app_1).get("/api/admin/taste-arena/next-duel?free_play=true").json()
        d2 = TestClient(app_2).get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert {d1["card_a"]["id"], d1["card_b"]["id"]} == {760002, 760003}
        assert {d2["card_a"]["id"], d2["card_b"]["id"]} == {760002, 760003}


def test_non_arena_headline_and_market_keys_block_per_grader():
    from app.utils.fun_label_batch import FUN_SINGLES, fun_item_key, fun_reserved

    def _clean_ext(venue: str, prefix: str) -> str:
        for i in range(100):
            cand = f"{prefix}-{i}"
            if not fun_reserved(FUN_SINGLES, fun_item_key((venue, cand))):
                return cand
        raise AssertionError("could not find clean external id")

    # 1) Discover draft with non-blank subtitle: card.headline holds the prompt, card.title holds the subtitle.
    m_head_var = _mk_live_market(
        770001,
        "Will Zeta & Omega sign the deal?!",
        source="polymarket",
        external_id=_clean_ext("polymarket", "PHV"),
    )
    m_other = _mk_live_market(
        770002,
        "Will Theta pass the annual audit?",
        source="kalshi",
        external_id=_clean_ext("kalshi", "KTH"),
    )
    # 2) Two-option game item with _market_keys (mid:<id> and venue:ext, no top-level market_id)
    #    blocks a completely reworded candidate sharing that market reference!
    reworded_ext = _clean_ext("polymarket", "PRW")
    m_reword_mid = _mk_live_market(
        770003,
        "Completely different wording for prior game market?",
        source="kalshi",
        external_id=_clean_ext("kalshi", "KRM"),
    )
    m_reword_ext = _mk_live_market(
        770004,
        "Another reworded market matching venue ref?",
        source="polymarket",
        external_id=reworded_ext,
    )
    m_clean_a = _mk_live_market(
        770005,
        "Will unrelated candidate alpha clear review?",
        source="kalshi",
        external_id=_clean_ext("kalshi", "KUA"),
    )
    m_clean_b = _mk_live_market(
        770006,
        "Will unrelated candidate beta clear review?",
        source="kalshi",
        external_id=_clean_ext("kalshi", "KUB"),
    )
    all_markets = [m_head_var, m_other, m_reword_mid, m_reword_ext, m_clean_a, m_clean_b]
    all_outcomes = []
    for m in all_markets:
        all_outcomes.extend(_mk_binary_outcomes(m.id, 0.54))

    class _NonArenaRefDB:
        def __init__(self, non_arena_rows):
            self.non_arena_rows = non_arena_rows

        async def execute(self, stmt):
            sql = str(stmt)
            res = MagicMock()
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            try:
                params = stmt.compile().params
            except Exception:
                params = {}
            if "FROM futures_markets" in sql:
                if "SELECT futures_markets.name" in sql:
                    wanted = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set)):
                            wanted.update(int(x) for x in v if isinstance(x, int))
                    res.all.return_value = [(m.name,) for m in all_markets if m.id in wanted]
                elif "SELECT futures_markets.id, futures_markets.name" in sql:
                    wanted_pairs = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set)):
                            for item in v:
                                if isinstance(item, tuple) and len(item) == 2:
                                    wanted_pairs.add((str(item[0]).lower(), str(item[1])))
                    res.all.return_value = [
                        (m.id, m.name)
                        for m in all_markets
                        if (m.source, m.external_id) in wanted_pairs
                    ]
                else:
                    res.scalars.return_value.all.return_value = list(all_markets)
            elif "FROM futures_outcomes" in sql:
                res.scalars.return_value.all.return_value = list(all_outcomes)
            elif "FROM ranking_grades" in sql and "surface !=" in sql:
                res.all.return_value = list(self.non_arena_rows)
            return res

    # Case 1: card.headline matches m_head_var ("Will Zeta and Omega sign the deal?" vs "& ... ?!")
    headline_rows = [
        (
            "daily:draft-1",
            {
                "card": {
                    "headline": "Will Zeta and Omega sign the deal?",
                    "title": "Closes before spring",
                }
            },
        ),
        (
            "game:two-opt-1",
            {
                "card": {"title": "Earlier game card prompt"},
                "_market_keys": ["mid:770003", f"polymarket:{reworded_ext}"],
            },
        ),
    ]
    _store_1, fake_read_1, fake_publish_1, fake_cas_1 = _make_fake_store()
    app_g1, _ = _build_test_app(
        level="labeler",
        user_id=501,
        email="g1@example.com",
        db=_NonArenaRefDB(headline_rows),
    )
    app_g2, _ = _build_test_app(
        level="labeler",
        user_id=502,
        email="g2@example.com",
        db=_NonArenaRefDB([]),
    )

    with _patch_store(fake_read_1, fake_publish_1, fake_cas_1):
        # Repeat across 12 draws (clearing profile each time) to prove NONE of 770001/770003/770004 leak to Grader 1.
        for _ in range(12):
            _store_1.clear()
            deal_g1 = TestClient(app_g1).get("/api/admin/taste-arena/next-duel?free_play=true").json()
            ids_g1 = {deal_g1["card_a"]["id"], deal_g1["card_b"]["id"]}
            assert ids_g1.isdisjoint({770001, 770003, 770004})
            assert ids_g1.issubset({770002, 770005, 770006})

        # Grader 2 still sees the blocked markets cleanly!
        seen_g2: set[int] = set()
        for _ in range(24):
            _store_1.clear()
            deal_g2 = TestClient(app_g2).get("/api/admin/taste-arena/next-duel?free_play=true").json()
            seen_g2.update((deal_g2["card_a"]["id"], deal_g2["card_b"]["id"]))
        assert {770001, 770003, 770004}.issubset(seen_g2)


def test_saved_fun_pair_nested_card_members_block_practice_per_grader():
    from app.utils.fun_label_batch import FUN_SINGLES, fun_item_key, fun_reserved

    def _clean_ext(venue: str, prefix: str) -> str:
        for i in range(100):
            cand = f"{prefix}-{i}"
            if not fun_reserved(FUN_SINGLES, fun_item_key((venue, cand))):
                return cand
        raise AssertionError("could not find clean external id")

    # Member A exact & cross-venue punctuation variant; Member B exact & cross-venue punctuation variant.
    m_a_exact = _mk_live_market(780001, "Will North and South approve rail?", source="kalshi", external_id=_clean_ext("kalshi", "KFPA"))
    m_a_var = _mk_live_market(780002, "Will North & South approve rail?!", source="polymarket", external_id=_clean_ext("polymarket", "PFPA"))
    m_b_exact = _mk_live_market(780003, "Will East and West launch ferry?", source="kalshi", external_id=_clean_ext("kalshi", "KFPB"))
    m_b_var = _mk_live_market(780004, "Will East & West launch ferry?!", source="polymarket", external_id=_clean_ext("polymarket", "PFPB"))
    m_clean_1 = _mk_live_market(780005, "Will unrelated harbor project pass?", source="kalshi", external_id=_clean_ext("kalshi", "KUC1"))
    m_clean_2 = _mk_live_market(780006, "Will unrelated bridge project pass?", source="kalshi", external_id=_clean_ext("kalshi", "KUC2"))
    all_markets = [m_a_exact, m_a_var, m_b_exact, m_b_var, m_clean_1, m_clean_2]
    all_outcomes = []
    for m in all_markets:
        all_outcomes.extend(_mk_binary_outcomes(m.id, 0.52))

    # Fun-pair writer stores BOTH displayed members nested under served_card_json["card"]["card_a"] / "card_b".
    fun_pair_rows = [
        (
            "fun-0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
            {
                "card": {
                    "title": "Two Fun Markets",
                    "card_a": {"title": "Will North and South approve rail?"},
                    "card_b": {"title": "Will East and West launch ferry?"},
                }
            },
        )
    ]

    class _PairDB:
        def __init__(self, active, non_arena_rows):
            self.active = active
            self.non_arena_rows = non_arena_rows

        async def execute(self, stmt):
            sql = str(stmt)
            res = MagicMock()
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            try:
                params = stmt.compile().params
            except Exception:
                params = {}
            if "FROM futures_markets" in sql:
                if "SELECT futures_markets.name" in sql:
                    wanted = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set)):
                            wanted.update(int(x) for x in v if isinstance(x, int))
                    res.all.return_value = [(m.name,) for m in all_markets if m.id in wanted]
                else:
                    res.scalars.return_value.all.return_value = list(self.active)
            elif "FROM futures_outcomes" in sql:
                res.scalars.return_value.all.return_value = list(all_outcomes)
            elif "FROM ranking_grades" in sql and "surface !=" in sql:
                res.all.return_value = list(self.non_arena_rows)
            return res

    store, fake_read, fake_publish, fake_cas = _make_fake_store()

    # Check Grader 1 across all 5 pools: both together, A alone (exact/variant), B alone (exact/variant), and full pool!
    blocked_ids = {780001, 780002, 780003, 780004}
    for active_pool in (
        [m_a_exact, m_b_exact],
        [m_a_exact, m_clean_1],
        [m_a_var, m_clean_1],
        [m_b_exact, m_clean_1],
        [m_b_var, m_clean_1],
    ):
        store.clear()
        app_1, _ = _build_test_app(
            level="labeler",
            user_id=601,
            email="p1@example.com",
            db=_PairDB(active_pool, fun_pair_rows),
        )
        with _patch_store(fake_read, fake_publish, fake_cas):
            stop = TestClient(app_1).get("/api/admin/taste-arena/next-duel?free_play=true").json()
            assert stop["duel_id"].startswith("stop_")
            assert stop["deck"]["mode"] == "practice_exhausted"

    # With unrelated inventory present, Grader 1 ONLY gets the unrelated clean pair!
    store.clear()
    app_1_full, _ = _build_test_app(
        level="labeler",
        user_id=601,
        email="p1@example.com",
        db=_PairDB(all_markets, fun_pair_rows),
    )
    app_2_full, _ = _build_test_app(
        level="labeler",
        user_id=602,
        email="p2@example.com",
        db=_PairDB(all_markets, []),
    )
    with _patch_store(fake_read, fake_publish, fake_cas):
        for _ in range(12):
            store.clear()
            deal_1 = TestClient(app_1_full).get("/api/admin/taste-arena/next-duel?free_play=true").json()
            ids_1 = {deal_1["card_a"]["id"], deal_1["card_b"]["id"]}
            assert ids_1 == {780005, 780006}
            assert ids_1.isdisjoint(blocked_ids)

        # Grader 2 retains full access to BOTH pair members AND the unrelated pair!
        seen_2: set[int] = set()
        for _ in range(32):
            store.clear()
            deal_2 = TestClient(app_2_full).get("/api/admin/taste-arena/next-duel?free_play=true").json()
            seen_2.update((deal_2["card_a"]["id"], deal_2["card_b"]["id"]))
        assert {780001, 780003}.issubset(seen_2) or {780002, 780004}.issubset(seen_2)
        assert bool(seen_2 & {780001, 780002}) and bool(seen_2 & {780003, 780004})


def test_saved_fun_pair_survives_venue_title_refresh_via_stable_member_ids():
    from app.utils.fun_label_batch import FUN_SINGLES, fun_item_key, fun_reserved

    def _clean_ext(venue: str, prefix: str) -> str:
        for i in range(100):
            cand = f"{prefix}-{i}"
            if not fun_reserved(FUN_SINGLES, fun_item_key((venue, cand))):
                return cand
        raise AssertionError("could not find clean external id")

    k_ext = _clean_ext("kalshi", "KRFP")
    p_ext = _clean_ext("polymarket", "PRFP")
    left = ("kalshi", k_ext)
    right = ("polymarket", p_ext)
    pair_key = fun_item_key(left, right)

    # DB holds COMPLETELY REFRESHED titles (same id, source, external_id)!
    m_a_ref = _mk_live_market(
        790001,
        "Refreshed wording for market alpha after venue edit?",
        source="kalshi",
        external_id=k_ext,
    )
    m_b_ref = _mk_live_market(
        790002,
        "Refreshed wording for market beta after venue edit?",
        source="polymarket",
        external_id=p_ext,
    )
    m_clean_1 = _mk_live_market(
        790003,
        "Will unrelated refreshed control one pass?",
        source="kalshi",
        external_id=_clean_ext("kalshi", "KRC1"),
    )
    m_clean_2 = _mk_live_market(
        790004,
        "Will unrelated refreshed control two pass?",
        source="kalshi",
        external_id=_clean_ext("kalshi", "KRC2"),
    )
    all_markets = [m_a_ref, m_b_ref, m_clean_1, m_clean_2]
    all_outcomes = []
    for m in all_markets:
        all_outcomes.extend(_mk_binary_outcomes(m.id, 0.53))

    # Saved row carries ONLY the hashed Fun-pair key + OLD stale titles (no IDs/venue refs in JSON).
    stale_pair_rows = [
        (
            pair_key,
            {
                "card": {
                    "title": "Two Fun Markets",
                    "card_a": {"title": "Old original title A before venue rewrite?"},
                    "card_b": {"title": "Old original title B before venue rewrite?"},
                }
            },
        )
    ]

    class _RefreshDB:
        def __init__(self, active, non_arena_rows):
            self.active = active
            self.non_arena_rows = non_arena_rows

        async def execute(self, stmt):
            sql = str(stmt)
            res = MagicMock()
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            try:
                params = stmt.compile().params
            except Exception:
                params = {}
            if "FROM futures_markets" in sql:
                if "SELECT futures_markets.id, futures_markets.name" in sql:
                    wanted_pairs = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set)):
                            for item in v:
                                if isinstance(item, tuple) and len(item) == 2:
                                    wanted_pairs.add((str(item[0]).lower(), str(item[1])))
                    res.all.return_value = [
                        (m.id, m.name)
                        for m in all_markets
                        if (m.source, m.external_id) in wanted_pairs
                    ]
                elif "SELECT futures_markets.name" in sql:
                    wanted = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set)):
                            wanted.update(int(x) for x in v if isinstance(x, int))
                    res.all.return_value = [(m.name,) for m in all_markets if m.id in wanted]
                else:
                    res.scalars.return_value.all.return_value = list(self.active)
            elif "FROM futures_outcomes" in sql:
                res.scalars.return_value.all.return_value = list(all_outcomes)
            elif "FROM ranking_grades" in sql and "surface !=" in sql:
                res.all.return_value = list(self.non_arena_rows)
            return res

    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    fake_manifest = ({}, {(left, right): "same_story"})

    with (
        _patch_store(fake_read, fake_publish, fake_cas),
        patch.object(svc, "fun_manifest", return_value=fake_manifest),
    ):
        # Grader 1 blocked on BOTH together, refreshed A alone, AND refreshed B alone!
        for active_pool in (
            [m_a_ref, m_b_ref],
            [m_a_ref, m_clean_1],
            [m_b_ref, m_clean_1],
        ):
            store.clear()
            app_1, _ = _build_test_app(
                level="labeler",
                user_id=701,
                email="ref1@example.com",
                db=_RefreshDB(active_pool, stale_pair_rows),
            )
            stop = TestClient(app_1).get("/api/admin/taste-arena/next-duel?free_play=true").json()
            assert stop["duel_id"].startswith("stop_")
            assert stop["deck"]["mode"] == "practice_exhausted"

        # With unrelated inventory present, Grader 1 ONLY gets the unrelated clean pair!
        app_1_full, _ = _build_test_app(
            level="labeler",
            user_id=701,
            email="ref1@example.com",
            db=_RefreshDB(all_markets, stale_pair_rows),
        )
        for _ in range(12):
            store.clear()
            deal_1 = TestClient(app_1_full).get("/api/admin/taste-arena/next-duel?free_play=true").json()
            assert {deal_1["card_a"]["id"], deal_1["card_b"]["id"]} == {790003, 790004}

        # Grader 2 retains full access to BOTH refreshed markets!
        app_2_full, _ = _build_test_app(
            level="labeler",
            user_id=702,
            email="ref2@example.com",
            db=_RefreshDB([m_a_ref, m_b_ref], []),
        )
        store.clear()
        deal_2 = TestClient(app_2_full).get("/api/admin/taste-arena/next-duel?free_play=true").json()
        assert {deal_2["card_a"]["id"], deal_2["card_b"]["id"]} == {790001, 790002}


def test_practice_history_read_timeout_returns_503_then_retries_cleanly_and_empty_control():
    m_a = SimpleNamespace(
        id=795001,
        name="Will Northbridge Metro open Harbor Line this autumn?",
        category="Tech",
        llm_sport_category=None,
        llm_league=None,
        resolution_date=None,
        commence_time=None,
        close_time=None,
        end_date=None,
        status="open",
        event_id=None,
        market_tier=2,
        volume_24h=2400.0,
        source="kalshi",
        external_id="SYN-RETRY-A",
        market_metadata=None,
    )
    m_b = SimpleNamespace(
        id=795002,
        name="Will Aurora Studios win Best Animated Feature?",
        category="Culture",
        llm_sport_category=None,
        llm_league=None,
        resolution_date=None,
        commence_time=None,
        close_time=None,
        end_date=None,
        status="open",
        event_id=None,
        market_tier=2,
        volume_24h=1900.0,
        source="polymarket",
        external_id="SYN-RETRY-B",
        market_metadata=None,
    )
    outcomes = [
        SimpleNamespace(market_id=795001, name="Yes", current_probability=0.58),
        SimpleNamespace(market_id=795001, name="No", current_probability=0.42),
        SimpleNamespace(market_id=795002, name="Yes", current_probability=0.34),
        SimpleNamespace(market_id=795002, name="No", current_probability=0.66),
    ]

    class _FlakyHistoryDB:
        def __init__(self, active_markets, fail_history_once: bool = False):
            self.active_markets = active_markets
            self.fail_history_once = fail_history_once
            self.history_attempts = 0

        async def execute(self, stmt):
            sql = str(stmt)
            res = MagicMock()
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            if "FROM ranking_grades" in sql:
                self.history_attempts += 1
                if self.fail_history_once and self.history_attempts == 1:
                    raise TimeoutError("simulated history read timeout")
                res.all.return_value = []
            elif "FROM futures_markets" in sql:
                res.scalars.return_value.all.return_value = list(self.active_markets)
            elif "FROM futures_outcomes" in sql:
                res.scalars.return_value.all.return_value = list(outcomes)
            return res

    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    flaky_db = _FlakyHistoryDB([m_a, m_b], fail_history_once=True)
    app_retry, _ = _build_test_app(
        level="labeler",
        user_id=751,
        email="retry@example.com",
        db=flaky_db,
    )

    with _patch_store(fake_read, fake_publish, fake_cas):
        client = TestClient(app_retry)
        # 1. Transient history read timeout -> retryable HTTP 503 (never 200 practice_exhausted).
        first = client.get("/api/admin/taste-arena/next-duel?free_play=true")
        assert first.status_code == 503
        assert "practice_exhausted" not in first.text

        # 2. Immediate retry on same client, same pool, zero grades added -> returns eligible pair.
        second = client.get("/api/admin/taste-arena/next-duel?free_play=true")
        assert second.status_code == 200
        body = second.json()
        assert body["deck"]["mode"] == "live_pool"
        assert {body["card_a"]["id"], body["card_b"]["id"]} == {795001, 795002}

        # 3. Transient profile read failure also returns retryable HTTP 503.
        store.clear()
        with patch.object(svc, "load_profile", side_effect=TimeoutError("profile timeout")):
            prof_err = client.get("/api/admin/taste-arena/next-duel?free_play=true")
        assert prof_err.status_code == 503

    # 4. Empty-pool control (successful history check, 0 eligible pairs) -> identical stop twice.
    store.clear()
    empty_db = _FlakyHistoryDB([], fail_history_once=False)
    app_empty, _ = _build_test_app(
        level="labeler",
        user_id=752,
        email="empty@example.com",
        db=empty_db,
    )
    with _patch_store(fake_read, fake_publish, fake_cas):
        empty_client = TestClient(app_empty)
        stop_1 = empty_client.get("/api/admin/taste-arena/next-duel?free_play=true")
        stop_2 = empty_client.get("/api/admin/taste-arena/next-duel?free_play=true")
        for resp in (stop_1, stop_2):
            assert resp.status_code == 200
            data = resp.json()
            assert data["duel_id"].startswith("stop_")
            assert data["deck"]["mode"] == "practice_exhausted"
            assert data["deck"]["no_pairs_available"] is True


def test_wave_read_failure_returns_503_without_consuming_practice_cards():
    from app.services import private_card_drafts as drafts_svc
    from app.utils.fun_label_batch import FUN_SINGLES, fun_item_key, fun_reserved

    def _clean_ext(venue: str, prefix: str) -> str:
        return next(
            f"{prefix}-{i}"
            for i in range(500)
            if not fun_reserved(FUN_SINGLES, fun_item_key((venue, f"{prefix}-{i}")))
        )

    owner_uid = 801
    draft_items = [
        {
            "item_key": f"w9-{i:02d}",
            "draft_id": f"d-{i:02d}",
            "kind": "binary",
            "card": {
                "title": f"Synthetic wave item {i}?",
                "category": "Tech",
                "date_line": "Open",
                "layout": "binary",
                "preview_rows": [
                    {"label": "Yes", "percent": 55},
                    {"label": "No", "percent": 45},
                ],
            },
        }
        for i in range(50)
    ]
    w9_payload = {"research-w9-discover-50": draft_items}
    live_a = SimpleNamespace(
        id=805001,
        name="Will Harbor Bridge reopen ahead of summer schedule?",
        category="Transit",
        llm_sport_category=None,
        llm_league=None,
        resolution_date=None,
        commence_time=None,
        close_time=None,
        end_date=None,
        status="open",
        event_id=None,
        market_tier=2,
        volume_24h=3100.0,
        source="kalshi",
        external_id=_clean_ext("kalshi", "SYN-WAVE-LIVE-A"),
        market_metadata=None,
    )
    live_b = SimpleNamespace(
        id=805002,
        name="Will Pinebrook Museum pass its attendance goal?",
        category="Culture",
        llm_sport_category=None,
        llm_league=None,
        resolution_date=None,
        commence_time=None,
        close_time=None,
        end_date=None,
        status="open",
        event_id=None,
        market_tier=2,
        volume_24h=2900.0,
        source="polymarket",
        external_id=_clean_ext("polymarket", "SYN-WAVE-LIVE-B"),
        market_metadata=None,
    )
    live_outcomes = [
        SimpleNamespace(market_id=805001, name="Yes", current_probability=0.61),
        SimpleNamespace(market_id=805001, name="No", current_probability=0.39),
        SimpleNamespace(market_id=805002, name="Yes", current_probability=0.42),
        SimpleNamespace(market_id=805002, name="No", current_probability=0.58),
    ]

    for answered_count, expected_mode in ((49, "no_pairs_left"), (50, "wave_complete")):
        draft_grade_rows = [
            ("research-w9-discover-50", f"w9-{i:02d}", f"user:{owner_uid}")
            for i in range(answered_count)
        ]

        class _FaultyWaveDB:
            def __init__(self):
                self.fault = None  # "draft_grades" | "arena_grades"

            async def execute(self, stmt):
                sql = str(stmt)
                res = MagicMock()
                res.all.return_value = []
                res.scalars.return_value.all.return_value = []
                if "FROM ranking_grades" in sql:
                    if "ranking_grades.slate_id" in sql:
                        if self.fault == "draft_grades":
                            self.fault = None
                            raise TimeoutError("draft grade read timeout")
                        res.all.return_value = list(draft_grade_rows)
                    elif "surface !=" in sql:
                        res.all.return_value = []
                    else:
                        if self.fault == "arena_grades":
                            self.fault = None
                            raise TimeoutError("arena grade read timeout")
                        res.all.return_value = []
                elif "FROM futures_markets" in sql:
                    if "SELECT futures_markets.name" in sql:
                        res.all.return_value = []
                    else:
                        res.scalars.return_value.all.return_value = [live_a, live_b]
                elif "FROM futures_outcomes" in sql:
                    res.scalars.return_value.all.return_value = list(live_outcomes)
                return res

        store, fake_read, fake_publish, fake_cas = _make_fake_store()
        valid_drafts_env = DurableEnvelope.build(
            identity=drafts_svc._identity(owner_uid),
            schema_version=drafts_svc.VERSION,
            payload=w9_payload,
            source="labeling",
        )
        corrupt_archive_env = DurableEnvelope.build(
            identity=drafts_svc._archive_identity(owner_uid),
            schema_version=drafts_svc.ARCHIVE_VERSION,
            payload={"not_archived": True},
            source="labeling",
        )
        db = _FaultyWaveDB()
        app, _ = _build_test_app(
            level="owner",
            user_id=owner_uid,
            email="owner@example.com",
            db=db,
        )
        with (
            _patch_store(fake_read, fake_publish, fake_cas),
            patch.object(drafts_svc, "designated", return_value=True),
        ):
            client = TestClient(app)

            # (a) draft grades timeout, (b) arena grades timeout
            store[drafts_svc._identity(owner_uid)] = valid_drafts_env
            store.pop(drafts_svc._archive_identity(owner_uid), None)
            for fault_name in ("draft_grades", "arena_grades"):
                db.fault = fault_name
                r = client.get("/api/admin/taste-arena/next-duel?free_play=false")
                assert r.status_code == 503
                prof_env = store.get(svc.profile_identity(owner_uid))
                assert prof_env is None or not prof_env.payload.get("offered_card_ids")

            # (c) failed/non-missing draft snapshot read (ok=False)
            async def _corrupt_draft_read(db_arg, identity, *, expected_version, max_age_s, now=None):
                if identity == drafts_svc._identity(owner_uid):
                    return EnvelopeRead(status="corrupt", tier="durable")
                return await fake_read(
                    db_arg, identity, expected_version=expected_version, max_age_s=max_age_s, now=now
                )

            with patch.object(svc, "read_snapshot", side_effect=_corrupt_draft_read):
                r_draft = client.get("/api/admin/taste-arena/next-duel?free_play=false")
            assert r_draft.status_code == 503

            # (d) corrupt non-missing archive snapshot
            store[drafts_svc._archive_identity(owner_uid)] = corrupt_archive_env
            r_arch = client.get("/api/admin/taste-arena/next-duel?free_play=false")
            assert r_arch.status_code == 503
            store.pop(drafts_svc._archive_identity(owner_uid), None)

            # Fault cleared: reload wave shows wave stop cleanly, NOT Practice consumption.
            wave_stop = client.get("/api/admin/taste-arena/next-duel?free_play=false")
            assert wave_stop.status_code == 200
            assert wave_stop.json()["deck"]["mode"] == expected_mode

            # First explicit Practice request STILL receives the intact live pair!
            practice = client.get("/api/admin/taste-arena/next-duel?free_play=true")
            assert practice.status_code == 200
            body = practice.json()
            assert body["deck"]["mode"] == "live_pool"
            assert {body["card_a"]["id"], body["card_b"]["id"]} == {805001, 805002}


def test_inventory_market_or_outcome_timeout_returns_503_then_retries_and_empty_control():
    from app.utils.fun_label_batch import FUN_SINGLES, fun_item_key, fun_reserved

    def _clean_ext(venue: str, prefix: str) -> str:
        return next(
            f"{prefix}-{i}"
            for i in range(500)
            if not fun_reserved(FUN_SINGLES, fun_item_key((venue, f"{prefix}-{i}")))
        )

    m_a = SimpleNamespace(
        id=806001,
        name="Will Meadowbrook open its botanical dome this spring?",
        category="Culture",
        llm_sport_category=None,
        llm_league=None,
        resolution_date=None,
        commence_time=None,
        close_time=None,
        end_date=None,
        status="open",
        event_id=None,
        market_tier=2,
        volume_24h=2200.0,
        source="kalshi",
        external_id=_clean_ext("kalshi", "SYN-INV-A"),
        market_metadata=None,
    )
    m_b = SimpleNamespace(
        id=806002,
        name="Will Cedarline publish its electric ferry route map?",
        category="Transit",
        llm_sport_category=None,
        llm_league=None,
        resolution_date=None,
        commence_time=None,
        close_time=None,
        end_date=None,
        status="open",
        event_id=None,
        market_tier=2,
        volume_24h=2000.0,
        source="polymarket",
        external_id=_clean_ext("polymarket", "SYN-INV-B"),
        market_metadata=None,
    )
    outcomes = [
        SimpleNamespace(market_id=806001, name="Yes", current_probability=0.52),
        SimpleNamespace(market_id=806001, name="No", current_probability=0.48),
        SimpleNamespace(market_id=806002, name="Yes", current_probability=0.37),
        SimpleNamespace(market_id=806002, name="No", current_probability=0.63),
    ]

    class _FlakyInvDB:
        def __init__(self, active_markets, active_outcomes):
            self.active_markets = active_markets
            self.active_outcomes = active_outcomes
            self.fail_target = None  # "markets" | "outcomes"

        async def execute(self, stmt):
            sql = str(stmt)
            res = MagicMock()
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            if "FROM futures_markets" in sql and "SELECT futures_markets.name" not in sql:
                if self.fail_target == "markets":
                    self.fail_target = None
                    raise TimeoutError("markets lookup timeout")
                res.scalars.return_value.all.return_value = list(self.active_markets)
            elif "FROM futures_outcomes" in sql:
                if self.fail_target == "outcomes":
                    self.fail_target = None
                    raise TimeoutError("outcomes lookup timeout")
                res.scalars.return_value.all.return_value = list(self.active_outcomes)
            return res

    for free_play in ("false", "true"):
        for fault in ("markets", "outcomes"):
            store, fake_read, fake_publish, fake_cas = _make_fake_store()
            db = _FlakyInvDB([m_a, m_b], outcomes)
            db.fail_target = fault
            app, _ = _build_test_app(
                level="labeler",
                user_id=806,
                email="inv@example.com",
                db=db,
            )
            with _patch_store(fake_read, fake_publish, fake_cas):
                client = TestClient(app)
                first = client.get(f"/api/admin/taste-arena/next-duel?free_play={free_play}")
                assert first.status_code == 503
                assert "practice_exhausted" not in first.text
                second = client.get(f"/api/admin/taste-arena/next-duel?free_play={free_play}")
                assert second.status_code == 200
                body = second.json()
                assert body["deck"]["mode"] == "live_pool"
                assert {body["card_a"]["id"], body["card_b"]["id"]} == {806001, 806002}

    # Genuinely empty controls (0 markets, and markets with 0 outcomes) stop cleanly twice.
    for empty_m, empty_o in (([], []), ([m_a, m_b], [])):
        store, fake_read, fake_publish, fake_cas = _make_fake_store()
        db = _FlakyInvDB(empty_m, empty_o)
        app, _ = _build_test_app(
            level="labeler",
            user_id=807,
            email="emptyinv@example.com",
            db=db,
        )
        with _patch_store(fake_read, fake_publish, fake_cas):
            client = TestClient(app)
            for _ in range(2):
                r = client.get("/api/admin/taste-arena/next-duel?free_play=true")
                assert r.status_code == 200
                d = r.json()
                assert d["duel_id"].startswith("stop_")
                assert d["deck"]["mode"] == "practice_exhausted"


def test_practice_scans_past_250_excluded_open_markets_before_declaring_exhausted():
    from app.utils.fun_label_batch import FUN_SINGLES, fun_item_key, fun_reserved

    clean_exts = []
    idx = 0
    while len(clean_exts) < 252:
        cand = f"SYN-CAP-{idx:04d}"
        idx += 1
        if not fun_reserved(FUN_SINGLES, fun_item_key(("kalshi", cand))):
            clean_exts.append(cand)

    markets = [
        SimpleNamespace(
            id=810001 + i,
            name=f"Will synthetic city project number {i + 1} finish on time?",
            category="Tech",
            llm_sport_category=None,
            llm_league=None,
            resolution_date=None,
            commence_time=None,
            close_time=None,
            end_date=None,
            status="open",
            event_id=None,
            market_tier=2,
            volume_24h=10000.0 - i,
            source="kalshi",
            external_id=clean_exts[i],
            market_metadata=None,
        )
        for i in range(252)
    ]
    outcomes_by_mid = {
        m.id: [
            SimpleNamespace(market_id=m.id, name="Yes", current_probability=0.55),
            SimpleNamespace(market_id=m.id, name="No", current_probability=0.45),
        ]
        for m in markets
    }

    class _PagedDB:
        def __init__(self, arena_rows):
            self.arena_rows = arena_rows

        async def execute(self, stmt):
            sql = str(stmt)
            try:
                params = stmt.compile().params
            except Exception:
                params = {}
            res = MagicMock()
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            if "FROM ranking_grades" in sql:
                if "surface !=" in sql:
                    res.all.return_value = []
                else:
                    res.all.return_value = list(self.arena_rows)
            elif "FROM futures_markets" in sql:
                if "SELECT futures_markets.name" in sql:
                    wanted = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set)):
                            wanted.update(int(x) for x in v if isinstance(x, int))
                    res.all.return_value = [(m.name,) for m in markets if m.id in wanted]
                else:
                    limit = int(params.get("param_1") or 250)
                    offset = int(params.get("param_2") or 0)
                    # Extract exact LIMIT/OFFSET even when param names differ across SQLAlchemy versions.
                    if getattr(stmt, "_limit_clause", None) is not None:
                        limit = int(stmt._limit_clause.value)
                    if getattr(stmt, "_offset_clause", None) is not None:
                        offset = int(stmt._offset_clause.value)
                    res.scalars.return_value.all.return_value = markets[offset : offset + limit]
            elif "FROM futures_outcomes" in sql:
                wanted = set()
                for v in params.values():
                    if isinstance(v, (list, tuple, set)):
                        wanted.update(int(x) for x in v if isinstance(x, int))
                found = []
                for mid in wanted:
                    found.extend(outcomes_by_mid.get(mid, []))
                res.scalars.return_value.all.return_value = found
            return res

    # Case (a): 125 saved duels covering top 250 markets -> still finds {810251, 810252}.
    saved_125 = [
        (
            f"{810001 + (2 * i)}:{810002 + (2 * i)}",
            {
                "user_id": 811,
                "card_a_id": 810001 + (2 * i),
                "card_b_id": 810002 + (2 * i),
                "card_a_title": markets[2 * i].name,
                "card_b_title": markets[2 * i + 1].name,
            },
        )
        for i in range(125)
    ]
    store_a, read_a, pub_a, cas_a = _make_fake_store()
    app_a, _ = _build_test_app(
        level="labeler",
        user_id=811,
        email="paged_saved@example.com",
        db=_PagedDB(saved_125),
    )
    with _patch_store(read_a, pub_a, cas_a):
        client_a = TestClient(app_a)
        deal = client_a.get("/api/admin/taste-arena/next-duel?free_play=true")
        assert deal.status_code == 200
        body = deal.json()
        assert body["deck"]["mode"] == "live_pool"
        assert {body["card_a"]["id"], body["card_b"]["id"]} == {810251, 810252}
        for _ in range(2):
            stop = client_a.get("/api/admin/taste-arena/next-duel?free_play=true").json()
            assert stop["duel_id"].startswith("stop_")
            assert stop["deck"]["mode"] == "practice_exhausted"

    # Case (b): 250 unanswered offers in profile -> still finds {810251, 810252}.
    store_b, read_b, pub_b, cas_b = _make_fake_store()
    prof_b = svc._default_profile()
    prof_b["offered_card_ids"] = [810001 + i for i in range(250)]
    store_b[svc.profile_identity(812)] = DurableEnvelope.build(
        identity=svc.profile_identity(812),
        schema_version=svc.PROFILE_SCHEMA_VERSION,
        payload=prof_b,
        source="taste_arena",
    )
    app_b, _ = _build_test_app(
        level="labeler",
        user_id=812,
        email="paged_offered@example.com",
        db=_PagedDB([]),
    )
    with _patch_store(read_b, pub_b, cas_b):
        client_b = TestClient(app_b)
        deal_b = client_b.get("/api/admin/taste-arena/next-duel?free_play=true")
        assert deal_b.status_code == 200
        body_b = deal_b.json()
        assert body_b["deck"]["mode"] == "live_pool"
        assert {body_b["card_a"]["id"], body_b["card_b"]["id"]} == {810251, 810252}
        for _ in range(2):
            stop_b = client_b.get("/api/admin/taste-arena/next-duel?free_play=true").json()
            assert stop_b["duel_id"].startswith("stop_")
            assert stop_b["deck"]["mode"] == "practice_exhausted"


def test_clover_quip_receives_true_streak_never_hardcoded_one(monkeypatch):
    """Regression: speech bubble must receive the real next streak (e.g. 49), never hardcoded 1."""
    monkeypatch.setenv("GEMINI_API_KEY", "fake-streak-test-key-000")
    captured_prompts: list[str] = []

    class _MockResp:
        status_code = 200

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": "Close on the sweepstakes. Streak at 49."}]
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
            text = json["contents"][0]["parts"][0]["text"]
            captured_prompts.append(text)
            return _MockResp()

    today = svc.today_pt_str()
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    profile = svc._default_profile()
    profile["streak"] = 48
    profile["last_played_day"] = today
    profile["duels_today"] = 5
    profile["duels_total"] = 48
    store[svc.profile_identity(911)] = DurableEnvelope.build(
        identity=svc.profile_identity(911),
        schema_version=svc.PROFILE_SCHEMA_VERSION,
        payload=profile,
        source="taste_arena",
    )

    app, _ = _build_test_app(level="labeler", user_id=911)
    with _patch_store(fake_read, fake_publish, fake_cas), patch.object(
        svc.httpx, "AsyncClient", _MockClient
    ):
        client = TestClient(app)
        duel = client.get("/api/admin/taste-arena/next-duel").json()
        res = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel["duel_id"],
                "card_a_id": duel["card_a"]["id"],
                "card_b_id": duel["card_b"]["id"],
                "guess_a": 50,
                "guess_b": 50,
                "verdict": "a_better",
                "play_ms": 1500,
                "enable_llm_quip": True,
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["clover_state"]["streak"] == 49
        assert len(captured_prompts) == 1
        assert "Streak: 49." in captured_prompts[0]
        assert "Streak: 1." not in captured_prompts[0]
        assert "never guess or change it" in captured_prompts[0]
        assert "49" in body["quip"]

        # Revising the same duel keeps streak=49 (neither 50 nor 1).
        rev = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel["duel_id"],
                "card_a_id": duel["card_a"]["id"],
                "card_b_id": duel["card_b"]["id"],
                "guess_a": 50,
                "guess_b": 50,
                "verdict": "b_better",
                "play_ms": 1500,
                "enable_llm_quip": True,
            },
        )
        assert rev.status_code == 200
        assert rev.json()["clover_state"]["streak"] == 49
        assert len(captured_prompts) == 2
        assert "Streak: 49." in captured_prompts[1]
        assert "Streak: 1." not in captured_prompts[1]

    # Pre-lock read outage when locked streak is 49: prompt must omit Streak: (never claim 1)
    # and the locked loop must replace the LLM quip with deterministic streak=49 fallback.
    captured_prompts.clear()
    store2, fake_read2, fake_publish2, fake_cas2 = _make_fake_store()
    prof2 = svc._default_profile()
    prof2["streak"] = 48
    prof2["last_played_day"] = today
    store2[svc.profile_identity(912)] = DurableEnvelope.build(
        identity=svc.profile_identity(912),
        schema_version=svc.PROFILE_SCHEMA_VERSION,
        payload=prof2,
        source="taste_arena",
    )
    app2, _ = _build_test_app(level="labeler", user_id=912)
    reads = {"n": 0}

    async def _flaky_prelock(*args, **kwargs):
        reads["n"] += 1
        if reads["n"] == 1:
            raise svc.DurableWriteError("transient read error")
        return await svc.load_profile_with_generation(*args, **kwargs)

    with _patch_store(fake_read2, fake_publish2, fake_cas2), patch.object(
        svc.httpx, "AsyncClient", _MockClient
    ):
        client2 = TestClient(app2)
        duel2 = client2.get("/api/admin/taste-arena/next-duel").json()
        with patch.object(svc, "load_profile", side_effect=_flaky_prelock):
            res2 = client2.post(
                "/api/admin/taste-arena/turn",
                json={
                    "duel_id": duel2["duel_id"],
                    "card_a_id": duel2["card_a"]["id"],
                    "card_b_id": duel2["card_b"]["id"],
                    "guess_a": 50,
                    "guess_b": 50,
                    "verdict": "both_great",
                    "play_ms": 1500,
                    "enable_llm_quip": True,
                },
            )
    assert res2.status_code == 200
    body2 = res2.json()
    assert body2["clover_state"]["streak"] == 49
    assert len(captured_prompts) == 1
    assert "Streak: 1" not in captured_prompts[0]
    expected_fallback = svc._deterministic_quip(
        accuracy_a_pts=body2["accuracy_a_pts"],
        accuracy_b_pts=body2["accuracy_b_pts"],
        verdict="both_great",
        streak=49,
        duel_id=duel2["duel_id"],
    )
    assert body2["quip"] == expected_fallback


def _build_recovery_test_helpers():
    from app.routes import admin_utils
    from app.services import private_card_drafts as drafts_svc

    owner_uid = next(iter(admin_utils.DEFAULT_ADMIN_USER_IDS))

    def _make_set(prefix: str, count: int, kind: str = "multi") -> list[dict]:
        rows = (
            [{"label": "North", "percent": 60}, {"label": "South", "percent": 40}]
            if kind == "multi"
            else [{"label": "Yes", "percent": 60}, {"label": "No", "percent": 40}]
        )
        return [
            {
                "item_key": f"{prefix}:{i:02d}",
                "card": {
                    "title": f"{prefix} card {i}",
                    "category": "Sports",
                    "date_line": "versus" if kind == "multi" else "Open",
                    "layout": "rows" if kind == "multi" else "binary",
                    "preview_rows": rows,
                },
            }
            for i in range(count)
        ]

    class _RecoveryDB:
        def __init__(self, draft_rows: list[tuple[str, str, str]]):
            self.draft_rows = list(draft_rows)
            self.arena_rows: list = []

        def add(self, row):
            self.arena_rows.append(row)

        async def commit(self):
            return None

        async def rollback(self):
            return None

        async def execute(self, stmt):
            text = str(stmt)
            res = MagicMock()
            if "ranking_grades" in text:
                if "slate_id" in text and "grader" in text and "ranking_grades.id" not in text:
                    res.all.return_value = list(self.draft_rows)
                    return res
                if "ranking_grades.id" not in text and "served_card_json" in text:
                    res.all.return_value = [
                        (getattr(r, "item_key", ""), getattr(r, "served_card_json", {}))
                        for r in self.arena_rows
                    ]
                    return res
                params = stmt.compile().params if hasattr(stmt, "compile") else {}
                target_slate = next(
                    (v for k, v in params.items() if "slate_id" in k), None
                )
                matched = (
                    [r for r in self.arena_rows if getattr(r, "slate_id", None) == target_slate]
                    if target_slate is not None
                    else list(self.arena_rows)
                )
                res.scalars.return_value.all.return_value = matched
                res.all.return_value = []
                return res
            res.scalars.return_value.all.return_value = []
            res.all.return_value = []
            return res

    return owner_uid, drafts_svc, _make_set, _RecoveryDB


def test_lost_offer_reply_after_registration_recovers_exact_pair_and_never_replays_after_save():
    owner_uid, drafts_svc, _make_set, _RecoveryDB = _build_recovery_test_helpers()
    batch_id = "label-drafts-w9-combos-rec1"
    # 50-card wave with 46 Classic answers -> 2 Arena pairs left
    db = _RecoveryDB([(batch_id, f"r1:{i:02d}", f"user:{owner_uid}") for i in range(46)])
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload={batch_id: _make_set("r1", 50, "multi")},
        source="labeling",
    )
    app, _ = _build_test_app(level="owner", user_id=owner_uid, db=db)

    with _patch_store(fake_read, fake_publish, fake_cas):
        client = TestClient(app)
        # Deal & save pair 1 (46 -> 48)
        d1 = client.get("/api/admin/taste-arena/next-duel?client_request_id=req-pair-1").json()
        assert d1["deck"]["mode"] == "staged_wave"
        assert d1["deck"]["answered_cards"] == 46
        t1 = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": d1["duel_id"],
                "card_a_id": d1["card_a"]["id"],
                "card_b_id": d1["card_b"]["id"],
                "guess_a": 0,
                "guess_b": 0,
                "verdict": "a_better",
                "play_ms": 1100,
                "enable_llm_quip": False,
            },
        )
        assert t1.status_code == 200

        # Deal final pair (48 -> 50), register durably, then simulate dropped reply (cold worker too!)
        d2_registered = client.get(
            "/api/admin/taste-arena/next-duel?client_request_id=req-final"
        ).json()
        assert d2_registered["deck"]["mode"] == "staged_wave"
        assert d2_registered["deck"]["answered_cards"] == 48
        offered_before = list(store[svc.profile_identity(owner_uid)].payload["offered_draft_keys"])
        svc._PENDING_DUELS.clear()

        # Without client_request_id, existing exclusions still hold -> no_pairs_left (2 offered unanswered)
        without_key = client.get("/api/admin/taste-arena/next-duel").json()
        assert without_key["deck"]["mode"] == "no_pairs_left"
        assert without_key["deck"]["offered_unanswered_cards"] == 2

        # With a DIFFERENT client_request_id, existing exclusions still hold -> no_pairs_left
        wrong_key = client.get(
            "/api/admin/taste-arena/next-duel?client_request_id=req-different"
        ).json()
        assert wrong_key["deck"]["mode"] == "no_pairs_left"
        assert wrong_key["deck"]["offered_unanswered_cards"] == 2

        # Retry with the SAME client_request_id -> recovers EXACT same offer & option order!
        d2_recovered = client.get(
            "/api/admin/taste-arena/next-duel?client_request_id=req-final"
        ).json()
        assert d2_recovered["duel_id"] == d2_registered["duel_id"]
        assert d2_recovered["card_a"] == d2_registered["card_a"]
        assert d2_recovered["card_b"] == d2_registered["card_b"]
        assert d2_recovered["deck"] == d2_registered["deck"]
        assert store[svc.profile_identity(owner_uid)].payload["offered_draft_keys"] == offered_before

        # Save the recovered final pair -> 50/50
        t2 = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": d2_recovered["duel_id"],
                "card_a_id": d2_recovered["card_a"]["id"],
                "card_b_id": d2_recovered["card_b"]["id"],
                "guess_a": 0,
                "guess_b": 0,
                "verdict": "b_better",
                "play_ms": 1200,
                "enable_llm_quip": False,
            },
        )
        assert t2.status_code == 200
        assert len(db.arena_rows) == 2

        # Replaying the SAME client_request_id AFTER save MUST NOT replay the saved pair!
        replay_after_save = client.get(
            "/api/admin/taste-arena/next-duel?client_request_id=req-final"
        ).json()
        assert replay_after_save["duel_id"].startswith("stop_")
        assert replay_after_save["deck"]["mode"] == "wave_complete"
        assert replay_after_save["deck"]["answered_cards"] == 50

        # Fresh request id also returns wave_complete
        done = client.get("/api/admin/taste-arena/next-duel?client_request_id=req-done").json()
        assert done["deck"]["mode"] == "wave_complete"


def test_saved_pair_cannot_be_replayed_in_larger_wave_with_same_client_request_id():
    owner_uid, drafts_svc, _make_set, _RecoveryDB = _build_recovery_test_helpers()
    batch_id = "label-drafts-w9-combos-rec4"
    db = _RecoveryDB([])
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload={batch_id: _make_set("r4", 4, "binary")},
        source="labeling",
    )
    app, _ = _build_test_app(level="owner", user_id=owner_uid, db=db)

    with _patch_store(fake_read, fake_publish, fake_cas):
        client = TestClient(app)
        d1 = client.get("/api/admin/taste-arena/next-duel?client_request_id=req-first").json()
        assert d1["deck"]["mode"] == "staged_wave"
        assert client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": d1["duel_id"],
                "card_a_id": d1["card_a"]["id"],
                "card_b_id": d1["card_b"]["id"],
                "guess_a": 50,
                "guess_b": 50,
                "verdict": "both_great",
                "play_ms": 900,
                "enable_llm_quip": False,
            },
        ).status_code == 200

        # Same client_request_id MUST deal the next unseen pair, never d1!
        d2 = client.get("/api/admin/taste-arena/next-duel?client_request_id=req-first").json()
        assert d2["deck"]["mode"] == "staged_wave"
        assert d2["duel_id"] != d1["duel_id"]
        d1_ids = {d1["card_a"]["id"], d1["card_b"]["id"]}
        d2_ids = {d2["card_a"]["id"], d2["card_b"]["id"]}
        assert d1_ids.isdisjoint(d2_ids)


def test_loss_before_registration_retries_cleanly_with_same_client_request_id():
    owner_uid, drafts_svc, _make_set, _RecoveryDB = _build_recovery_test_helpers()
    batch_id = "label-drafts-w9-combos-recpre"
    db = _RecoveryDB([(batch_id, f"rp:{i:02d}", f"user:{owner_uid}") for i in range(48)])
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload={batch_id: _make_set("rp", 50, "binary")},
        source="labeling",
    )
    app, _ = _build_test_app(level="owner", user_id=owner_uid, db=db)

    cas_calls = {"n": 0}

    async def _fail_once_cas(db_arg, envelope, *, expected_generation):
        cas_calls["n"] += 1
        if cas_calls["n"] == 1:
            return {"status": "error"}
        return await fake_cas(db_arg, envelope, expected_generation=expected_generation)

    with _patch_store(fake_read, fake_publish, _fail_once_cas):
        client = TestClient(app)
        r_fail = client.get("/api/admin/taste-arena/next-duel?client_request_id=req-pre")
        assert r_fail.status_code == 503
        assert svc.profile_identity(owner_uid) not in store

        r_ok = client.get("/api/admin/taste-arena/next-duel?client_request_id=req-pre")
        assert r_ok.status_code == 200
        d = r_ok.json()
        assert d["deck"]["mode"] == "staged_wave"
        assert d["deck"]["answered_cards"] == 48


def test_classic_answer_before_retry_invalidates_offer_recovery():
    owner_uid, drafts_svc, _make_set, _RecoveryDB = _build_recovery_test_helpers()
    batch_id = "label-drafts-w9-combos-reccls"
    db = _RecoveryDB([(batch_id, f"rc:{i:02d}", f"user:{owner_uid}") for i in range(48)])
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload={batch_id: _make_set("rc", 50, "binary")},
        source="labeling",
    )
    app, _ = _build_test_app(level="owner", user_id=owner_uid, db=db)

    with _patch_store(fake_read, fake_publish, fake_cas):
        client = TestClient(app)
        d1 = client.get("/api/admin/taste-arena/next-duel?client_request_id=req-cls").json()
        assert d1["deck"]["mode"] == "staged_wave"

        # Simulate answering one card from the lost offer in Classic Inbox before retry
        answered_key = d1["card_a"].get("draft_item_key") or "rc:48"
        if answered_key not in {r[1] for r in db.draft_rows}:
            db.draft_rows.append((batch_id, answered_key, f"user:{owner_uid}"))
        else:
            db.draft_rows.append((batch_id, "rc:49", f"user:{owner_uid}"))

        retried = client.get("/api/admin/taste-arena/next-duel?client_request_id=req-cls").json()
        assert retried["duel_id"] != d1["duel_id"]
        assert retried["deck"]["mode"] == "no_pairs_left"


def test_offer_recovery_is_isolated_per_user():
    owner_uid, drafts_svc, _make_set, _RecoveryDB = _build_recovery_test_helpers()
    other_uid = owner_uid + 77
    batch_id = "label-drafts-w9-combos-reciso"
    db = _RecoveryDB([(batch_id, f"ri:{i:02d}", f"user:{owner_uid}") for i in range(48)])
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload={batch_id: _make_set("ri", 50, "binary")},
        source="labeling",
    )
    app_owner, _ = _build_test_app(level="owner", user_id=owner_uid, db=db)
    app_other, _ = _build_test_app(level="labeler", user_id=other_uid, db=db)

    with _patch_store(fake_read, fake_publish, fake_cas):
        owner_duel = TestClient(app_owner).get(
            "/api/admin/taste-arena/next-duel?client_request_id=shared-req-key"
        ).json()
        assert owner_duel["deck"]["mode"] == "staged_wave"

        other_duel = TestClient(app_other).get(
            "/api/admin/taste-arena/next-duel?client_request_id=shared-req-key"
        ).json()
        assert other_duel["duel_id"] != owner_duel["duel_id"]
        assert other_duel["deck"]["mode"] == "practice_exhausted"
        assert other_duel["card_a"]["id"] != owner_duel["card_a"]["id"]


def _build_live_pool_recovery_db(card_count: int):
    from types import SimpleNamespace

    markets = [
        SimpleNamespace(
            id=5000 + i,
            name=f"Will invented city {i} pass its spring transit vote?",
            category="Economics",
            llm_sport_category=None,
            llm_league=None,
            resolution_date=None,
            commence_time=None,
            close_time=None,
            status="open",
            event_id=None,
            market_tier=2,
            volume_24h=1000.0 - i,
            source="kalshi",
            external_id=f"INV-REC-{i}",
            group_id=None,
        )
        for i in range(card_count)
    ]
    outcomes = [
        SimpleNamespace(
            market_id=5000 + i,
            name="Yes",
            current_probability=0.55,
            id=9000 + i,
        )
        for i in range(card_count)
    ] + [
        SimpleNamespace(
            market_id=5000 + i,
            name="No",
            current_probability=0.45,
            id=9500 + i,
        )
        for i in range(card_count)
    ]

    class _LiveRecoveryDB:
        def __init__(self):
            self.arena_rows: list = []
            self.non_arena_rows: list[tuple[str, dict]] = []

        def add(self, row):
            self.arena_rows.append(row)

        async def commit(self):
            return None

        async def rollback(self):
            return None

        async def execute(self, stmt):
            text = str(stmt)
            res = MagicMock()
            if "ranking_grades" in text:
                if "ranking_grades.surface !=" in text:
                    params = stmt.compile().params if hasattr(stmt, "compile") else {}
                    target_grader = next(
                        (v for k, v in params.items() if "grader" in k), None
                    )
                    rows = []
                    for entry in self.non_arena_rows:
                        if len(entry) == 3:
                            ik, served, gr = entry
                            if target_grader is not None and gr != target_grader:
                                continue
                            rows.append((ik, served))
                        else:
                            rows.append(entry)
                    res.all.return_value = rows
                    return res
                if "ranking_grades.id" not in text and "served_card_json" in text:
                    res.all.return_value = [
                        (getattr(r, "item_key", ""), getattr(r, "served_card_json", {}))
                        for r in self.arena_rows
                    ]
                    return res
                params = stmt.compile().params if hasattr(stmt, "compile") else {}
                target_slate = next(
                    (v for k, v in params.items() if "slate_id" in k), None
                )
                matched = (
                    [r for r in self.arena_rows if getattr(r, "slate_id", None) == target_slate]
                    if target_slate is not None
                    else list(self.arena_rows)
                )
                res.scalars.return_value.all.return_value = matched
                res.all.return_value = []
                return res
            if "futures_outcomes" in text:
                res.scalars.return_value.all.return_value = list(outcomes)
                return res
            if "futures_markets" in text:
                if "SELECT futures_markets.name" in text:
                    params = stmt.compile().params if hasattr(stmt, "compile") else {}
                    wanted_ids: set[int] = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set)):
                            wanted_ids.update(int(x) for x in v if str(x).isdigit())
                        elif isinstance(v, int):
                            wanted_ids.add(v)
                    res.all.return_value = [
                        (m.name,) for m in markets if m.id in wanted_ids
                    ]
                    return res
                if "SELECT futures_markets.id, futures_markets.name" in text:
                    params = stmt.compile().params if hasattr(stmt, "compile") else {}
                    wanted_pairs: set[tuple[str, str]] = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set)):
                            for item in v:
                                if isinstance(item, (list, tuple)) and len(item) == 2:
                                    wanted_pairs.add((str(item[0]).lower(), str(item[1])))
                    # Also handle SQLAlchemy expanded individual params (e.g. ('kalshi', 'INV-REC-0'))
                    if not wanted_pairs:
                        vals = [str(v) for v in params.values() if isinstance(v, str)]
                        for i in range(0, len(vals) - 1, 2):
                            wanted_pairs.add((vals[i].lower(), vals[i + 1]))
                    res.all.return_value = [
                        (m.id, m.name)
                        for m in markets
                        if (str(m.source).lower(), str(m.external_id)) in wanted_pairs
                    ]
                    return res
                res.scalars.return_value.all.return_value = list(markets)
                res.scalar_one_or_none.return_value = None
                return res
            res.scalars.return_value.all.return_value = []
            res.all.return_value = []
            return res

    return _LiveRecoveryDB()


def test_automatic_practice_retry_recovers_last_pair_and_preserves_classification_4_cards():
    db = _build_live_pool_recovery_db(4)
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    app, _ = _build_test_app(level="labeler", user_id=701, db=db)

    with _patch_store(fake_read, fake_publish, fake_cas), patch.object(
        svc, "_is_disallowed_arena_market_title", return_value=False
    ), patch.object(svc, "fun_reserved", return_value=False):
        client = TestClient(app)
        # Automatic entry (NO free_play=true): deal & save pair 1
        d1 = client.get("/api/admin/taste-arena/next-duel?client_request_id=req-auto-p1").json()
        assert d1["deck"]["mode"] == "live_pool"
        t1 = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": d1["duel_id"],
                "card_a_id": d1["card_a"]["id"],
                "card_b_id": d1["card_b"]["id"],
                "guess_a": 50,
                "guess_b": 50,
                "verdict": "a_better",
                "play_ms": 1000,
                "enable_llm_quip": False,
            },
        )
        assert t1.status_code == 200
        assert db.arena_rows[0].served_card_json["is_practice"] is True
        assert db.arena_rows[0].served_card_json["deck_mode"] == "live_pool"

        # Automatic entry: register final pair 2, drop reply, clear worker cache
        d2_registered = client.get(
            "/api/admin/taste-arena/next-duel?client_request_id=req-auto-p2"
        ).json()
        assert d2_registered["deck"]["mode"] == "live_pool"
        svc._PENDING_DUELS.clear()

        # Retry with SAME key and NO free_play=true -> MUST recover pair 2, NOT practice_exhausted!
        d2_recovered = client.get(
            "/api/admin/taste-arena/next-duel?client_request_id=req-auto-p2"
        ).json()
        assert d2_recovered["duel_id"] == d2_registered["duel_id"]
        assert d2_recovered["card_a"] == d2_registered["card_a"]
        assert d2_recovered["card_b"] == d2_registered["card_b"]
        assert d2_recovered["deck"]["mode"] == "live_pool"

        # Save recovered pair 2 -> is_practice=True and deck_mode="live_pool" preserved, 2 rows total
        t2 = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": d2_recovered["duel_id"],
                "card_a_id": d2_recovered["card_a"]["id"],
                "card_b_id": d2_recovered["card_b"]["id"],
                "guess_a": 55,
                "guess_b": 45,
                "verdict": "b_better",
                "play_ms": 1200,
                "enable_llm_quip": False,
            },
        )
        assert t2.status_code == 200
        assert len(db.arena_rows) == 2
        assert db.arena_rows[1].served_card_json["is_practice"] is True
        assert db.arena_rows[1].served_card_json["deck_mode"] == "live_pool"

        # Replaying the SAME key AFTER save MUST NOT replay pair 2 -> practice_exhausted
        after_save = client.get(
            "/api/admin/taste-arena/next-duel?client_request_id=req-auto-p2"
        ).json()
        assert after_save["deck"]["mode"] == "practice_exhausted"


def test_automatic_practice_retry_does_not_skip_to_third_pair_with_6_cards():
    db = _build_live_pool_recovery_db(6)
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    app, _ = _build_test_app(level="labeler", user_id=702, db=db)

    with _patch_store(fake_read, fake_publish, fake_cas), patch.object(
        svc, "_is_disallowed_arena_market_title", return_value=False
    ), patch.object(svc, "fun_reserved", return_value=False):
        client = TestClient(app)
        d1 = client.get("/api/admin/taste-arena/next-duel?client_request_id=req-6-1").json()
        assert client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": d1["duel_id"],
                "card_a_id": d1["card_a"]["id"],
                "card_b_id": d1["card_b"]["id"],
                "guess_a": 50,
                "guess_b": 50,
                "verdict": "both_great",
                "play_ms": 1000,
                "enable_llm_quip": False,
            },
        ).status_code == 200

        d2 = client.get("/api/admin/taste-arena/next-duel?client_request_id=req-auto-6").json()
        assert d2["deck"]["mode"] == "live_pool"
        served_before = set(store[svc.profile_identity(702)].payload["served_duels"].keys())
        svc._PENDING_DUELS.clear()

        d2_retry = client.get(
            "/api/admin/taste-arena/next-duel?client_request_id=req-auto-6"
        ).json()
        assert d2_retry["duel_id"] == d2["duel_id"]
        assert d2_retry["card_a"] == d2["card_a"]
        assert d2_retry["card_b"] == d2["card_b"]
        assert set(store[svc.profile_identity(702)].payload["served_duels"].keys()) == served_before


def test_practice_recovery_respects_requested_mode_and_non_arena_exclusions():
    db = _build_live_pool_recovery_db(6)
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    app, _ = _build_test_app(level="labeler", user_id=703, db=db)

    with _patch_store(fake_read, fake_publish, fake_cas), patch.object(
        svc, "_is_disallowed_arena_market_title", return_value=False
    ), patch.object(svc, "fun_reserved", return_value=False):
        client = TestClient(app)
        # Explicit free_play=true offer with key req-exp
        d_exp = client.get(
            "/api/admin/taste-arena/next-duel?free_play=true&client_request_id=req-exp"
        ).json()
        assert d_exp["deck"]["mode"] == "live_pool"
        svc._PENDING_DUELS.clear()

        # Retrying with free_play=false (mode switched!) MUST NOT recover the explicit offer
        d_switched = client.get(
            "/api/admin/taste-arena/next-duel?client_request_id=req-exp"
        ).json()
        assert d_switched["duel_id"] != d_exp["duel_id"]

        # Retrying with free_play=true STILL recovers d_exp while unanswered
        d_exp_retry = client.get(
            "/api/admin/taste-arena/next-duel?free_play=true&client_request_id=req-exp"
        ).json()
        assert d_exp_retry["duel_id"] == d_exp["duel_id"]

        # Answering one card outside Arena blocks recovery even with matching key & mode
        db.non_arena_rows.append((str(d_exp["card_a"]["id"]), {"title": d_exp["card_a"]["title"]}))
        d_blocked = client.get(
            "/api/admin/taste-arena/next-duel?free_play=true&client_request_id=req-exp"
        ).json()
        assert d_blocked["duel_id"] != d_exp["duel_id"]

        # Automatic entry offer (free_play=false) MUST NOT be recovered by free_play=true
        d_auto = client.get(
            "/api/admin/taste-arena/next-duel?client_request_id=req-auto-iso"
        ).json()
        if d_auto["deck"]["mode"] == "live_pool":
            d_auto_wrong_mode = client.get(
                "/api/admin/taste-arena/next-duel?free_play=true&client_request_id=req-auto-iso"
            ).json()
            assert d_auto_wrong_mode["duel_id"] != d_auto["duel_id"]


@pytest.mark.parametrize("free_play", [False, True])
@pytest.mark.parametrize("fmt", ["game_venue_key", "fun_single", "fun_pair"])
def test_practice_retry_excludes_game_venue_fun_single_and_fun_pair_formats(
    free_play: bool, fmt: str
):
    uid = 810 if not free_play else 811
    other_grader = f"user:{uid + 99}"
    db = _build_live_pool_recovery_db(4)
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    app, _ = _build_test_app(level="labeler", user_id=uid, db=db)

    query_prefix = "free_play=true&" if free_play else ""
    market_ext_by_id = {5000 + i: f"INV-REC-{i}" for i in range(4)}

    manifest_pairs: list[tuple[tuple[str, str], tuple[str, str]]] = []

    def _fake_manifest():
        return [], list(manifest_pairs)

    with _patch_store(fake_read, fake_publish, fake_cas), patch.object(
        svc, "_is_disallowed_arena_market_title", return_value=False
    ), patch.object(svc, "fun_reserved", return_value=False), patch.object(
        svc, "fun_manifest", side_effect=_fake_manifest
    ):
        client = TestClient(app)
        # Deal & save pair 1
        d1 = client.get(
            f"/api/admin/taste-arena/next-duel?{query_prefix}client_request_id=req-p1-{fmt}"
        ).json()
        assert d1["deck"]["mode"] == "live_pool"
        assert client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": d1["duel_id"],
                "card_a_id": d1["card_a"]["id"],
                "card_b_id": d1["card_b"]["id"],
                "guess_a": 50,
                "guess_b": 50,
                "verdict": "a_better",
                "play_ms": 1000,
                "enable_llm_quip": False,
            },
        ).status_code == 200

        # Register pair 2, simulate dropped reply and cold worker
        d2 = client.get(
            f"/api/admin/taste-arena/next-duel?{query_prefix}client_request_id=req-p2-{fmt}"
        ).json()
        assert d2["deck"]["mode"] == "live_pool"
        target_id = int(d2["card_a"]["id"])
        target_ext = market_ext_by_id[target_id]
        svc._PENDING_DUELS.clear()

        if fmt == "game_venue_key":
            row = (
                "game-row-different-id",
                {"title": "Completely different game headline", "_market_keys": [f"kalshi:{target_ext}"]},
            )
        elif fmt == "fun_single":
            row = (
                f"fun:kalshi:{target_ext}",
                {"title": "Completely different fun single title"},
            )
        else:
            left = ("kalshi", target_ext)
            right = ("kalshi", "UNRELATED-OTHER-999")
            manifest_pairs.append((left, right))
            row = (
                svc.fun_item_key(left, right),
                {"titles": ["Old wording alpha", "Old wording beta"]},
            )

        # Another grader's history in the EXACT same format MUST NOT block recovery!
        db.non_arena_rows.append((row[0], row[1], other_grader))
        recovered_other = client.get(
            f"/api/admin/taste-arena/next-duel?{query_prefix}client_request_id=req-p2-{fmt}"
        ).json()
        assert recovered_other["duel_id"] == d2["duel_id"]

        # Same grader's history in that format MUST block recovery (1 card left -> practice_exhausted)!
        db.non_arena_rows.append((row[0], row[1], f"user:{uid}"))
        svc._PENDING_DUELS.clear()
        blocked = client.get(
            f"/api/admin/taste-arena/next-duel?{query_prefix}client_request_id=req-p2-{fmt}"
        ).json()
        assert blocked["duel_id"] != d2["duel_id"]
        assert blocked["deck"]["mode"] == "practice_exhausted"


def test_first_deal_asked_for_twice_with_one_key_is_one_offer():
    """#16313: the first reply is lost, the page is opened again, the pair is still there."""
    owner_uid, drafts_svc, _make_set, _RecoveryDB = _build_recovery_test_helpers()
    batch_id = "label-drafts-w9-combos-first1"
    # 48 of 50 answered in the inbox, so the first Arena pair is also the last one.
    db = _RecoveryDB([(batch_id, f"f1:{i:02d}", f"user:{owner_uid}") for i in range(48)])
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload={batch_id: _make_set("f1", 50, "multi")},
        source="labeling",
    )
    app, _ = _build_test_app(level="owner", user_id=owner_uid, db=db)
    url = "/api/admin/taste-arena/next-duel?client_request_id=first-load"

    with _patch_store(fake_read, fake_publish, fake_cas):
        lost = TestClient(app).get(url).json()
        assert lost["deck"]["mode"] == "staged_wave"
        svc._PENDING_DUELS.clear()  # another worker answers the second request

        reopened = TestClient(app).get(url).json()
        assert reopened == lost
        assert len(store[svc.profile_identity(owner_uid)].payload["served_duels"]) == 1

        # Without the key the pair counts as offered, as it did before.
        no_key = TestClient(app).get("/api/admin/taste-arena/next-duel").json()
        assert no_key["deck"]["mode"] == "no_pairs_left"


def test_another_grader_with_the_same_first_key_gets_their_own_pair():
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    url = "/api/admin/taste-arena/next-duel?client_request_id=first-load"
    pairs = {}
    with _patch_store(fake_read, fake_publish, fake_cas):
        for uid in (71, 72):
            app, _ = _build_test_app(level="labeler", user_id=uid)
            first = TestClient(app).get(url).json()
            again = TestClient(app).get(url).json()
            assert again["duel_id"] == first["duel_id"]
            pairs[uid] = first["duel_id"]
        assert pairs[71] != pairs[72]
        for uid in (71, 72):
            served = store[svc.profile_identity(uid)].payload["served_duels"]
            assert list(served) == [pairs[uid]]


def test_a_pair_that_comes_back_shows_todays_progress():
    """#16313: two single cards were answered in the inbox while the pair waited."""
    owner_uid, drafts_svc, _make_set, _RecoveryDB = _build_recovery_test_helpers()
    batch_id = "label-drafts-w9-combos-back01"
    db = _RecoveryDB([(batch_id, f"b1:{i:02d}", f"user:{owner_uid}") for i in range(44)])
    store, fake_read, fake_publish, fake_cas = _make_fake_store()
    store[drafts_svc._identity(owner_uid)] = DurableEnvelope.build(
        identity=drafts_svc._identity(owner_uid),
        schema_version=drafts_svc.VERSION,
        payload={batch_id: _make_set("b1", 50, "multi")},
        source="labeling",
    )
    app, _ = _build_test_app(level="owner", user_id=owner_uid, db=db)
    url = "/api/admin/taste-arena/next-duel?client_request_id=waiting"

    def _counts(deck: dict) -> tuple[int, int, int]:
        return tuple(
            deck[f"{name}_cards"]
            for name in ("answered", "remaining", "offered_unanswered")
        )

    with _patch_store(fake_read, fake_publish, fake_cas):
        dealt = TestClient(app).get(url).json()
        assert _counts(dealt["deck"]) == (44, 6, 0)
        assert TestClient(app).get(url).json() == dealt

        profile = store[svc.profile_identity(owner_uid)].payload
        served = profile["served_duels"][dealt["duel_id"]]
        pair = {served[side]["draft_item_key"] for side in ("card_a", "card_b")}
        elsewhere = [f"b1:{i:02d}" for i in range(44, 50) if f"b1:{i:02d}" not in pair][:2]
        db.draft_rows += [(batch_id, key, f"user:{owner_uid}") for key in elsewhere]

        back = TestClient(app).get(url).json()
        assert back["duel_id"] == dealt["duel_id"]
        assert _counts(back["deck"]) == (46, 4, 0)
        as_dealt = {"answered_cards": 44, "completed_cards": 44, "remaining_cards": 6}
        assert back["deck"] | as_dealt == dealt["deck"]
