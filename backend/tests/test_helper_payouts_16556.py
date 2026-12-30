"""Unified helper work & payout ledger tests (#16556).

Uses strictly invented synthetic accounts and a past frozen clock so zero
account-specific details or wall-clock dates ever enter this file.

Verifies:
- One unified balance across Labeling, Taste Arena, and paid-helper invite links.
- Bidirectional double-pay protection between ``/admin/access`` and ``/grade/label``.
- Prospective rate locking (existing unpaid Arena + Label items stay at their prior
  rate; settled items never reopen after a rate change).
- ``Skip`` vs ``Neither`` handling on ``label_cu_abstain`` (Skip excluded; Neither counts).
- Free friend rounds stay permanently free when removed (``friend -> reader``) or
  promoted (``friend -> labeler``).
- ``submit_duel_turn`` response wallet carries the unified balance including unpaid
  invite-link and labeling work.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import admin as admin_routes
from app.routes import admin_helper_payouts as payout_routes
from app.routes import admin_utils
from app.routes import taste_arena as taste_arena_routes
from app.services import cu_label_inbox
from app.services import get_db, get_db_rw
from app.services import helper_payouts
from app.services import taste_arena_service as arena
from app.utils.durable_state import DurableEnvelope, EnvelopeRead

FROZEN_DAY_STR = "2025-06-15"
FROZEN_DAY = date(2025, 6, 15)
FROZEN_UTC = datetime(2025, 6, 15, 22, 0, tzinfo=timezone.utc)
CLOSED_DAY_UTC = datetime(2025, 6, 14, 18, 0, tzinfo=timezone.utc)

SYNTH_OWNER_ID = 700
SYNTH_HELPER_ID = 711
SYNTH_FRIEND_ID = 722


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch):
    monkeypatch.setattr(arena, "today_pt_str", lambda: FROZEN_DAY_STR)
    monkeypatch.setattr(cu_label_inbox, "utc_now", lambda: FROZEN_UTC)


def _fake_store():
    store: dict[str, DurableEnvelope] = {}

    async def _read(_db, identity, *, expected_version=None, max_age_s=0, now=None):
        env = store.get(identity)
        if env is None:
            return EnvelopeRead(status="missing", tier="durable")
        return EnvelopeRead(status="ok", tier="durable", envelope=env)

    async def _publish(_db, envelope):
        store[envelope.identity] = envelope
        return {"status": "ok", "identity": envelope.identity, "generation": envelope.generation}

    async def _publish_cas(_db, envelope, *, expected_generation=None):
        existing = store.get(envelope.identity)
        if expected_generation is None:
            if existing is not None:
                return {"status": "cas-miss"}
        elif existing is None or int(existing.generation) != int(expected_generation):
            return {"status": "cas-miss"}
        store[envelope.identity] = envelope
        return {"status": "ok", "identity": envelope.identity, "generation": envelope.generation}

    return store, _read, _publish, _publish_cas


def _patch_stores(fake_read, fake_publish, fake_cas):
    from contextlib import ExitStack

    stack = ExitStack()
    stack.enter_context(patch.object(arena, "read_snapshot", fake_read))
    stack.enter_context(patch.object(arena, "publish_snapshot", fake_publish))
    stack.enter_context(patch.object(arena, "publish_cas_snapshot", fake_cas))
    stack.enter_context(patch.object(arena, "publish_cas_snapshot_in_txn", fake_cas))
    stack.enter_context(patch.object(cu_label_inbox, "read_snapshot", fake_read))
    stack.enter_context(patch.object(cu_label_inbox, "publish_cas_snapshot_in_txn", fake_cas))
    stack.enter_context(patch.object(helper_payouts, "read_snapshot", fake_read))
    return stack


def _synthetic_helper_rows(now_utc: datetime) -> list[tuple]:
    """40 distinct billable synthetic items (8 invite + 16 triage + 10 compare + 6 claim) + revision + skip."""
    rows = []
    rid = 1
    for i in range(8):
        rows.append(
            (
                f"user:{SYNTH_HELPER_ID}",
                "taste_arena_duel",
                f"round_{i}",
                f"{100+i}:{200+i}",
                "interesting" if i < 7 else "dull",
                {"deck_mode": "friends_round", "user_id": SYNTH_HELPER_ID, "grader_level": "admin"},
                now_utc - timedelta(minutes=i),
                rid,
            )
        )
        rid += 1
    # Revision on pair 0 collapses to one item.
    rows.append(
        (
            f"user:{SYNTH_HELPER_ID}",
            "taste_arena_duel",
            "round_0",
            "100:200",
            "great",
            {"deck_mode": "friends_round", "user_id": SYNTH_HELPER_ID, "grader_level": "admin"},
            now_utc + timedelta(seconds=5),
            rid,
        )
    )
    rid += 1
    # Skipped row never earns.
    rows.append(
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "slate_skip", "item_skip", "skip", {}, now_utc, rid)
    )
    rid += 1
    for i in range(16):
        rows.append(
            (
                f"user:{SYNTH_HELPER_ID}",
                "label_triage",
                "slate_triage",
                f"t_{i}",
                "shareable",
                {},
                now_utc - timedelta(days=3),
                rid,
            )
        )
        rid += 1
    for i in range(10):
        rows.append(
            (
                f"user:{SYNTH_HELPER_ID}",
                "label_compare",
                "slate_cmp",
                f"c_{i}",
                "shareable",
                {},
                now_utc - timedelta(days=10),
                rid,
            )
        )
        rid += 1
    for i in range(6):
        rows.append(
            (
                f"user:{SYNTH_HELPER_ID}",
                "label_claim",
                "slate_claim",
                f"k_{i}",
                "shareable",
                {},
                now_utc - timedelta(days=10),
                rid,
            )
        )
        rid += 1
    return rows


def _make_db(users: list, grade_rows: list[tuple]):
    db = MagicMock()

    async def _execute(stmt):
        sql = str(stmt)
        res = MagicMock()
        if "FROM ranking_grades" in sql:
            if "GROUP BY" in sql:
                res.all.return_value = []
            elif "SELECT ranking_grades.surface, ranking_grades.slate_id, ranking_grades.item_key, ranking_grades.served_card_json" in sql:
                res.all.return_value = [(r[1], r[2], r[3], r[5]) for r in grade_rows]
            elif "SELECT ranking_grades.id \nFROM ranking_grades" in sql or "SELECT ranking_grades.id FROM ranking_grades" in sql:
                res.scalars.return_value.all.return_value = []
                res.scalar_one_or_none.return_value = None
            else:
                res.all.return_value = list(grade_rows)
                res.scalars.return_value.all.return_value = [
                    SimpleNamespace(
                        grader=r[0],
                        surface=r[1],
                        slate_id=r[2],
                        item_key=r[3],
                        grade=r[4],
                        served_card_json=r[5],
                        graded_at=r[6],
                        id=r[7],
                        position=1,
                        note=None,
                    )
                    for r in grade_rows
                ]
        elif "FROM users" in sql:
            if "users.id =" in sql:
                try:
                    params = stmt.compile().params
                    target = params.get("id_1")
                except Exception:
                    target = None
                match = next((u for u in users if u.id == target), None)
                res.scalar_one_or_none.return_value = match
            else:
                res.scalars.return_value.all.return_value = list(users)
        else:
            res.all.return_value = []
            res.scalars.return_value.all.return_value = []
            res.scalar_one_or_none.return_value = None
            res.scalar_one.return_value = 0
        return res

    db.execute = AsyncMock(side_effect=_execute)
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    return db


def _build_app(db, *, level: str = "owner", user_id: int = SYNTH_OWNER_ID, email: str = "owner@example.test"):
    app = FastAPI()

    @app.middleware("http")
    async def inject(request, call_next):
        if level != "anonymous":
            setattr(request.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, level)
            setattr(request.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, user_id)
            setattr(request.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, email)
            setattr(request.state, admin_utils.ACCOUNT_USER_DISPLAY_NAME_STATE_ATTR, "Owner")
            if level in ("admin", "owner"):
                setattr(request.state, admin_utils.ACCOUNT_ADMIN_STATE_ATTR, email)
        return await call_next(request)

    app.include_router(payout_routes.router, prefix="/api/admin")
    app.include_router(taste_arena_routes.router, prefix="/api/admin")

    async def _dep():
        yield db

    app.dependency_overrides[get_db] = _dep
    app.dependency_overrides[get_db_rw] = _dep
    return app


def test_synthetic_40_items_produce_one_unified_balance_and_settle_cleanly():
    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID, email="casey@example.test", display_name="Casey Example", access_level="admin"
    )
    owner = SimpleNamespace(
        id=SYNTH_OWNER_ID, email="owner@example.test", display_name="Owner", access_level="owner"
    )
    friend = SimpleNamespace(
        id=SYNTH_FRIEND_ID, email="friend@example.test", display_name="Friend Unpaid", access_level="friend"
    )

    grade_rows = _synthetic_helper_rows(FROZEN_UTC) + [
        (
            f"user:{SYNTH_FRIEND_ID}",
            "taste_arena_duel",
            "fr_1",
            "1:2",
            "interesting",
            {"deck_mode": "friends_round", "grader_level": "friend"},
            FROZEN_UTC,
            999,
        ),
        (f"user:{SYNTH_OWNER_ID}", "label_triage", "own_1", "o_1", "great", {}, FROZEN_UTC, 1000),
    ]
    db = _make_db([owner, helper, friend], grade_rows)
    _store, fake_read, fake_publish, fake_cas = _fake_store()
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    with _patch_stores(fake_read, fake_publish, fake_cas):
        client = TestClient(app)

        # 1. Unified balance: 40 * $0.25 = $10.00
        res = client.get("/api/admin/helper-payouts")
        assert res.status_code == 200
        body = res.json()
        assert body["summary"]["total_owed_cents"] == 1000
        assert body["summary"]["total_paid_cents"] == 0
        by_id = {h["user_id"]: h for h in body["helpers"]}
        assert SYNTH_OWNER_ID not in by_id

        row = by_id[SYNTH_HELPER_ID]
        assert row["total_items"] == 40
        assert row["extra_items"] == 40
        assert row["owed_cents"] == 1000
        assert row["lifetime_earned_cents"] == 1000
        assert row["lifetime_paid_cents"] == 0
        assert row["last_paid_at"] is None
        assert {b["key"]: b["count"] for b in row["by_surface"]} == {
            "invite_link_pair": 8,
            "label_triage": 16,
            "label_compare": 10,
            "label_claim": 6,
        }

        # Friend defaults to $0.00
        fr = by_id[SYNTH_FRIEND_ID]
        assert fr["rate_cents"] == 0
        assert fr["owed_cents"] == 0
        assert fr["total_items"] == 1

        # Arena overview agrees verbatim
        ov = client.get("/api/admin/taste-arena/owner/overview").json()
        ov_helper = next(h for h in ov["helpers"] if h["user_id"] == SYNTH_HELPER_ID)
        assert ov_helper["unpaid_balance_cents"] == 1000
        assert ov_helper["duels_total"] == 40

        # 2. Changing rate is prospective: locks the 40 existing unpaid items at 25c ($10.00)
        r_rate = client.post(
            "/api/admin/helper-payouts/rate",
            json={"user_id": SYNTH_HELPER_ID, "rate_cents": 50},
        )
        assert r_rate.status_code == 200
        assert r_rate.json()["helper"]["owed_cents"] == 1000

        # One NEW invite-link pair accrues at the new 50c rate -> $10.50 (41 items)
        grade_rows.append(
            (
                f"user:{SYNTH_HELPER_ID}",
                "taste_arena_duel",
                "round_after_rate",
                "300:400",
                "interesting",
                {"deck_mode": "friends_round", "grader_level": "admin"},
                FROZEN_UTC + timedelta(minutes=10),
                1500,
            )
        )
        after_new = client.get("/api/admin/helper-payouts").json()
        row_new = next(h for h in after_new["helpers"] if h["user_id"] == SYNTH_HELPER_ID)
        assert row_new["owed_cents"] == 1050
        assert row_new["items_since_last_paid"] == 41

        # 3. Mark paid with idempotency key; replay must not double-pay
        paid = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={
                "user_id": SYNTH_HELPER_ID,
                "amount_cents": 1050,
                "note": "Test payout",
                "idempotency_key": "casey-pay-1",
            },
        )
        assert paid.status_code == 200
        assert paid.json()["helper"]["owed_cents"] == 0
        assert paid.json()["helper"]["lifetime_paid_cents"] == 1050
        assert paid.json()["helper"]["last_paid_at"] is not None

        replay = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={
                "user_id": SYNTH_HELPER_ID,
                "amount_cents": 1050,
                "note": "Test payout",
                "idempotency_key": "casey-pay-1",
            },
        )
        assert replay.status_code == 200
        assert replay.json()["idempotent_replay"] is True
        assert replay.json()["helper"]["lifetime_paid_cents"] == 1050

        # 4. Changing rate AFTER payment never reopens settled items
        r_rate2 = client.post(
            "/api/admin/helper-payouts/rate",
            json={"user_id": SYNTH_HELPER_ID, "rate_cents": 15},
        )
        assert r_rate2.status_code == 200
        assert r_rate2.json()["helper"]["owed_cents"] == 0
        assert r_rate2.json()["helper"]["lifetime_paid_cents"] == 1050

        # 5. One more invite-link pair accrues strictly at 15c
        grade_rows.append(
            (
                f"user:{SYNTH_HELPER_ID}",
                "taste_arena_duel",
                "round_post_pay",
                "500:600",
                "interesting",
                {"deck_mode": "friends_round", "grader_level": "admin"},
                FROZEN_UTC + timedelta(hours=1),
                2000,
            )
        )
        after = client.get("/api/admin/helper-payouts").json()
        row_after = next(h for h in after["helpers"] if h["user_id"] == SYNTH_HELPER_ID)
        assert row_after["total_items"] == 42
        assert row_after["items_since_last_paid"] == 1
        assert row_after["owed_cents"] == 15
        assert row_after["lifetime_earned_cents"] == 1065
        assert row_after["lifetime_paid_cents"] == 1050


def test_skip_excluded_while_neither_counts_and_dedups_revisions():
    rows = [
        # 3 skipped visual comparisons (grade="shareable" on label_cu_abstain) + 1 retry each
        (f"user:{SYNTH_HELPER_ID}", "label_cu_abstain", "b1", "k1", "shareable", {}, FROZEN_UTC, 1),
        (f"user:{SYNTH_HELPER_ID}", "label_cu_abstain", "b1", "k1", "shareable", {}, FROZEN_UTC + timedelta(seconds=10), 2),
        (f"user:{SYNTH_HELPER_ID}", "label_cu_abstain", "b1", "k2", "shareable", {}, FROZEN_UTC, 3),
        (f"user:{SYNTH_HELPER_ID}", "label_cu_abstain", "b1", "k3", "shareable", {}, FROZEN_UTC, 4),
        # 1 Neither vote on the same surface (grade="interesting" on label_cu_abstain)
        (f"user:{SYNTH_HELPER_ID}", "label_cu_abstain", "b1", "k4", "interesting", {}, FROZEN_UTC, 5),
        # 1 real label_cu answer revised later to Skip -> excluded after dedup across family
        (f"user:{SYNTH_HELPER_ID}", "label_cu", "b1", "k5", "shareable", {}, FROZEN_UTC, 6),
        (f"user:{SYNTH_HELPER_ID}", "label_cu_abstain", "b1", "k5", "shareable", {}, FROZEN_UTC + timedelta(seconds=20), 7),
    ]
    summary = helper_payouts.summarize_grade_rows(rows, today_pt_iso=FROZEN_DAY_STR)
    helper_sum = summary[SYNTH_HELPER_ID]
    assert helper_sum["total_items"] == 1
    assert helper_sum["extra_items"] == 1
    assert helper_sum["by_bucket"] == {"label_cu": 1}


def test_removed_friend_set_to_reader_and_promoted_friend_stay_free():
    friend = SimpleNamespace(
        id=SYNTH_FRIEND_ID, email="friend@example.test", display_name="Friend User", access_level="friend"
    )
    grade_rows = [
        # Historical untagged row (no grader_level)
        (
            f"user:{SYNTH_FRIEND_ID}",
            "taste_arena_duel",
            "fr_old",
            "10:20",
            "interesting",
            {"deck_mode": "friends_round"},
            FROZEN_UTC,
            1,
        ),
        # New tagged row
        (
            f"user:{SYNTH_FRIEND_ID}",
            "taste_arena_duel",
            "fr_new",
            "30:40",
            "interesting",
            {"deck_mode": "friends_round", "grader_level": "friend"},
            FROZEN_UTC,
            2,
        ),
    ]
    db = _make_db([friend], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    with _patch_stores(fake_read, fake_publish, fake_cas):
        client = TestClient(app)

        # Remove friend by switching access_level -> reader
        friend.access_level = "reader"
        res = client.get("/api/admin/helper-payouts")
        assert res.status_code == 200
        # Zero balance, zero paid history -> hidden from payout list & nothing payable!
        assert res.json()["helpers"] == []
        assert res.json()["summary"]["total_owed_cents"] == 0

        # Default rate for reader must be 0
        assert arena._rate_for_user(arena._default_config(), SYNTH_FRIEND_ID, "reader") == 0

        # Promote friend -> labeler with historical untagged key frozen in free_grade_keys
        store[arena.profile_identity(SYNTH_FRIEND_ID)] = DurableEnvelope.build(
            identity=arena.profile_identity(SYNTH_FRIEND_ID),
            schema_version=arena.PROFILE_SCHEMA_VERSION,
            payload={**arena._default_profile(), "free_grade_keys": ["taste_arena_duel:fr_old:10:20"]},
            source="taste_arena",
        )
        friend.access_level = "labeler"
        res2 = client.get("/api/admin/helper-payouts").json()
        promoted = next(h for h in res2["helpers"] if h["user_id"] == SYNTH_FRIEND_ID)
        assert promoted["total_items"] == 2
        assert promoted["free_items"] == 2
        assert promoted["extra_items"] == 0
        assert promoted["owed_cents"] == 0


def test_bidirectional_settlement_prevents_double_payment_and_keeps_settled_closed():
    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID, email="casey@example.test", display_name="Casey Example", access_level="labeler"
    )
    grade_rows = [
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "slate_1",
            "item_1",
            "shareable",
            {},
            CLOSED_DAY_UTC,
            1,
        )
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    # Case A: settle via /admin/access first -> label-inbox sees zero unsettled work and refuses duplicate pay
    work_id = cu_label_inbox.inbox.fingerprint(["label_triage", "slate_1", "item_1"])
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "work": [
                {
                    "id": work_id,
                    "kind": "triage",
                    "day": "2025-06-14",
                    "plan": "p1",
                    "check": None,
                    "over": False,
                    "elapsed_ms": None,
                    "catch": None,
                }
            ],
            "schedules": {
                "p1": {
                    "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
                    "catch_bonus": "0",
                    "daily_cap": None,
                    "minimum_checks": "1",
                    "recent_checks": "5",
                    "zero_percent": "50",
                    "full_percent": "90",
                    "start_day": "2025-06-01",
                }
            },
        },
        source="labeling",
    )
    with _patch_stores(fake_read, fake_publish, fake_cas):
        client = TestClient(app)
        paid = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={"user_id": SYNTH_HELPER_ID, "amount_cents": 25, "idempotency_key": "unified-1"},
        )
        assert paid.status_code == 200
        assert paid.json()["helper"]["owed_cents"] == 0
        assert paid.json()["helper"]["lifetime_paid_cents"] == 25

        # Labeling book now has the work_id excluded -> cannot settle again
        lbook = dict(store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"].payload)
        ap = store[arena.profile_identity(SYNTH_HELPER_ID)].payload
        settled_label_cents = cu_label_inbox._exclude_arena_settled_items(lbook, ap)
        assert lbook["work"] == []
        assert settled_label_cents == 25

        # Next Arena duel adds +25c cleanly without being erased
        ap["unpaid_balance_cents"] = 25
        ap["unpaid_arena_items"] = 1
        store[arena.profile_identity(SYNTH_HELPER_ID)] = DurableEnvelope.build(
            identity=arena.profile_identity(SYNTH_HELPER_ID),
            schema_version=arena.PROFILE_SCHEMA_VERSION,
            payload=ap,
            source="taste_arena",
        )
        res_next = client.get("/api/admin/helper-payouts").json()
        row_next = next(h for h in res_next["helpers"] if h["user_id"] == SYNTH_HELPER_ID)
        assert row_next["owed_cents"] == 25
        assert row_next["lifetime_paid_cents"] == 25

    # Case B: settle via /grade/label first -> /admin/access shows $0 and doubling rate never reopens it
    store2, fr2, fp2, fc2 = _fake_store()
    store2[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "work": [
                {
                    "id": work_id,
                    "kind": "triage",
                    "day": "2025-06-14",
                    "plan": "p1",
                    "check": None,
                    "over": False,
                    "elapsed_ms": None,
                    "catch": None,
                }
            ],
            "payments": [
                {
                    "at": FROZEN_UTC.isoformat(),
                    "receipt": "rcpt-1",
                    "amount": {"cents": 25},
                    "recorded_by": "owner",
                    "closed_day": "2025-06-14",
                    "recorded_cents": 25,
                    "through_cents": 0,
                }
            ],
        },
        source="labeling",
    )
    with _patch_stores(fr2, fp2, fc2):
        client2 = TestClient(app)
        ov_b = client2.get("/api/admin/helper-payouts").json()
        row_b = next(h for h in ov_b["helpers"] if h["user_id"] == SYNTH_HELPER_ID)
        assert row_b["owed_cents"] == 0
        assert row_b["lifetime_paid_cents"] == 25

        client2.post("/api/admin/helper-payouts/rate", json={"user_id": SYNTH_HELPER_ID, "rate_cents": 50})
        ov_b2 = client2.get("/api/admin/helper-payouts").json()
        row_b2 = next(h for h in ov_b2["helpers"] if h["user_id"] == SYNTH_HELPER_ID)
        assert row_b2["owed_cents"] == 0
        assert row_b2["lifetime_paid_cents"] == 25


def test_rate_doubling_locks_both_unpaid_arena_and_label_items_equally():
    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID, email="casey@example.test", display_name="Casey Example", access_level="labeler"
    )
    grade_rows = [
        # 1 unpaid Arena duel already booked in profile (25c)
        (
            f"user:{SYNTH_HELPER_ID}",
            "taste_arena_duel",
            "duel_1",
            "1:2",
            "interesting",
            {"earned_cents": 25, "deck_mode": "live_pool"},
            FROZEN_UTC,
            1,
        ),
        # 1 unpaid label item (25c)
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "slate_1",
            "item_1",
            "shareable",
            {},
            FROZEN_UTC,
            2,
        ),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    store[arena.profile_identity(SYNTH_HELPER_ID)] = DurableEnvelope.build(
        identity=arena.profile_identity(SYNTH_HELPER_ID),
        schema_version=arena.PROFILE_SCHEMA_VERSION,
        payload={
            **arena._default_profile(),
            "unpaid_balance_cents": 25,
            "unpaid_arena_items": 1,
            "duels_total": 1,
        },
        source="taste_arena",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    with _patch_stores(fake_read, fake_publish, fake_cas):
        client = TestClient(app)
        before = next(h for h in client.get("/api/admin/helper-payouts").json()["helpers"] if h["user_id"] == SYNTH_HELPER_ID)
        assert before["owed_cents"] == 50
        assert before["items_since_last_paid"] == 2

        # Double rate: existing Arena + Label items BOTH stay locked at 25c (50c total, 2 items)
        client.post("/api/admin/helper-payouts/rate", json={"user_id": SYNTH_HELPER_ID, "rate_cents": 50})
        after = next(h for h in client.get("/api/admin/helper-payouts").json()["helpers"] if h["user_id"] == SYNTH_HELPER_ID)
        assert after["owed_cents"] == 50
        assert after["items_since_last_paid"] == 2


def test_helper_payouts_owner_only_and_rate_validation(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "machine-secret-for-test")
    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID, email="casey@example.test", display_name="Casey Example", access_level="admin"
    )
    db = _make_db([helper], [])
    _store, fake_read, fake_publish, fake_cas = _fake_store()

    with _patch_stores(fake_read, fake_publish, fake_cas):
        for bad_level in ("anonymous", "reader", "friend", "labeler", "admin"):
            client = TestClient(_build_app(db, level=bad_level, user_id=SYNTH_HELPER_ID))
            assert client.get("/api/admin/helper-payouts").status_code == 403
            assert client.post("/api/admin/helper-payouts/rate", json={"user_id": SYNTH_HELPER_ID, "rate_cents": 25}).status_code == 403
            assert client.post("/api/admin/helper-payouts/mark-paid", json={"user_id": SYNTH_HELPER_ID, "amount_cents": 100}).status_code == 403

        owner_client = TestClient(_build_app(db, level="owner", user_id=SYNTH_OWNER_ID))
        assert owner_client.post("/api/admin/helper-payouts/rate", json={"user_id": SYNTH_HELPER_ID, "rate_cents": -1}).status_code == 422
        assert owner_client.post("/api/admin/helper-payouts/rate", json={"user_id": SYNTH_HELPER_ID, "rate_cents": 501}).status_code == 422
        assert owner_client.post("/api/admin/helper-payouts/rate", json={"user_id": SYNTH_HELPER_ID, "rate_cents": 0}).status_code == 200


def test_admin_router_exposes_helper_payouts_routes():
    paths = {r.path for r in admin_routes.router.routes}
    assert "/helper-payouts" in paths
    assert "/helper-payouts/rate" in paths
    assert "/helper-payouts/mark-paid" in paths


def test_submit_duel_turn_wallet_includes_unpaid_invite_work():
    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID, email="casey@example.test", display_name="Casey Example", access_level="labeler"
    )
    # 1 existing unpaid invite-link pair (25c)
    grade_rows = [
        (
            f"user:{SYNTH_HELPER_ID}",
            "taste_arena_duel",
            "round_1",
            "100:200",
            "interesting",
            {"deck_mode": "friends_round", "grader_level": "labeler"},
            FROZEN_UTC,
            1,
        )
    ]
    db = _make_db([helper], grade_rows)
    db.add = MagicMock()
    store, fake_read, fake_publish, fake_cas = _fake_store()

    # Seed a pending duel on the profile so submit_duel_turn works cross-worker.
    card_a = {"id": 1001, "title": "Synthetic market A?", "category": "Tech", "date_line": "Open market", "kind": "binary", "options": [{"label": "Yes", "pct": 60}, {"label": "No", "pct": 40}]}
    card_b = {"id": 1002, "title": "Synthetic market B?", "category": "Tech", "date_line": "Open market", "kind": "binary", "options": [{"label": "Yes", "pct": 30}, {"label": "No", "pct": 70}]}
    duel_id = "duel_synth_wallet"
    store[arena.profile_identity(SYNTH_HELPER_ID)] = DurableEnvelope.build(
        identity=arena.profile_identity(SYNTH_HELPER_ID),
        schema_version=arena.PROFILE_SCHEMA_VERSION,
        payload={
            **arena._default_profile(),
            "served_duels": {
                duel_id: {
                    "card_a_id": 1001,
                    "card_b_id": 1002,
                    "card_a": card_a,
                    "card_b": card_b,
                    "is_check": False,
                    "deck_mode": "live_pool",
                    "is_practice": False,
                }
            },
            "served_duel_order": [duel_id],
        },
        source="taste_arena",
    )

    app = _build_app(db, level="labeler", user_id=SYNTH_HELPER_ID, email="casey@example.test")
    with _patch_stores(fake_read, fake_publish, fake_cas):
        client = TestClient(app)
        resp = client.post(
            "/api/admin/taste-arena/turn",
            json={
                "duel_id": duel_id,
                "card_a_id": 1001,
                "card_b_id": 1002,
                "guess_a": 50,
                "guess_b": 40,
                "verdict": "a_better",
                "play_ms": 2000,
                "enable_llm_quip": False,
            },
        )
        assert resp.status_code == 200, resp.text
        wallet = resp.json()["wallet"]
        # 25c new Arena duel + 25c unpaid invite-link pair = 50c immediately (not 25c)!
        assert wallet["unpaid_balance_cents"] == 50
        # Fresh GET /state matches verbatim.
        state_wallet = client.get("/api/admin/taste-arena/state").json()["wallet"]
        assert state_wallet["unpaid_balance_cents"] == 50


def test_partial_payment_when_second_label_arrives_never_inflates_owed():
    """Checker #1: confirming the displayed amount for 1 label after a 2nd arrives owes 1, never 3."""
    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID, email="casey@example.test", display_name="Casey Example", access_level="labeler"
    )
    grade_rows = [
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "t1", "k1", "great", {}, FROZEN_UTC, 1),
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "t1", "k2", "great", {}, FROZEN_UTC + timedelta(minutes=2), 2),
    ]
    db = _make_db([helper], grade_rows)
    _store, fake_read, fake_publish, fake_cas = _fake_store()
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    with _patch_stores(fake_read, fake_publish, fake_cas):
        client = TestClient(app)
        res = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={
                "user_id": SYNTH_HELPER_ID,
                "amount_cents": 25,
                "note": "Displayed amount before second label arrived",
                "idempotency_key": "casey-partial-1",
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["unpaid_balance_cents"] == 25
        assert body["helper"]["owed_cents"] == 25
        assert body["helper"]["lifetime_paid_cents"] == 25
        assert body["helper"]["items_since_last_paid"] == 1

        # Reload and Arena overview agree verbatim.
        reloaded = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        assert reloaded["owed_cents"] == 25
        assert reloaded["lifetime_paid_cents"] == 25
        ov = client.get("/api/admin/taste-arena/owner/overview").json()["helpers"][0]
        assert ov["unpaid_balance_cents"] == 25


def test_removing_paid_helper_to_reader_preserves_unpaid_earned_work():
    """Checker #2: default-rate labeler removed to reader retains unpaid invited pick and normal label."""
    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID, email="casey@example.test", display_name="Casey Example", access_level="labeler"
    )
    grade_rows = [
        (
            f"user:{SYNTH_HELPER_ID}",
            "taste_arena_duel",
            "fr_h",
            "10:20",
            "interesting",
            {"deck_mode": "friends_round", "grader_level": "labeler"},
            FROZEN_UTC,
            1,
        ),
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "t1",
            "m1",
            "great",
            {},
            FROZEN_UTC + timedelta(minutes=1),
            2,
        ),
    ]
    db = _make_db([helper], grade_rows)
    _store, fake_read, fake_publish, fake_cas = _fake_store()
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    with _patch_stores(fake_read, fake_publish, fake_cas):
        client = TestClient(app)
        # Simulate direct role change to reader with no custom rate entry and no payment history.
        helper.access_level = "reader"
        body = client.get("/api/admin/helper-payouts").json()
        assert len(body["helpers"]) == 1
        row = body["helpers"][0]
        assert row["owed_cents"] == 50
        assert row["total_items"] == 2
        assert row["items_since_last_paid"] == 2


def test_label_inbox_cutoff_does_not_drop_pre_plan_or_post_credit_items():
    """Checker #3a & #3b: exact item-level matching never hides pre-plan triage or later labels."""
    from app.services import cu_label_inbox as inbox_svc

    pre_plan_row = (
        f"user:{SYNTH_HELPER_ID}",
        "label_triage",
        "pre_1",
        "item_pre",
        "great",
        {},
        FROZEN_UTC - timedelta(days=5),
        1,
    )
    covered_row = (
        f"user:{SYNTH_HELPER_ID}",
        "label_triage",
        "cov_1",
        "item_cov",
        "great",
        {},
        FROZEN_UTC,
        2,
    )
    covered_fp = helper_payouts._fingerprint_grade("label_triage", "cov_1", "item_cov")
    work = helper_payouts.summarize_grade_rows(
        [pre_plan_row, covered_row], today_pt_iso=FROZEN_DAY_STR
    )[SYNTH_HELPER_ID]

    # Case 3a: closed_day covers the covered day, NOT the pre-plan triage item.
    label_payload_closed = {
        "work": [{"id": covered_fp, "day": FROZEN_DAY_STR}],
        "credits": [],
        "payments": [
            {
                "at": FROZEN_UTC.isoformat(),
                "closed_day": FROZEN_DAY_STR,
                "recorded_cents": 25,
                "through_cents": 0,
            }
        ],
    }
    state_closed = helper_payouts.extract_label_settlement_state(label_payload_closed)
    bal_closed = helper_payouts.compute_unified_balance(
        profile=arena._default_profile(),
        work=work,
        rate_cents=25,
        label_state=state_closed,
    )
    assert bal_closed["owed_cents"] == 25
    assert bal_closed["unsettled_extra_keys"] == ["label_triage:pre_1:item_pre"]

    # Case 3b: credits-only receipt without closed_day never hides later uncredited labels.
    label_payload_credits = {
        "work": [],
        "credits": [{"id": covered_fp, "day": FROZEN_DAY_STR, "cents": 25}],
        "payments": [
            {
                "at": FROZEN_UTC.isoformat(),
                "through_cents": 25,
            }
        ],
    }
    state_credits = helper_payouts.extract_label_settlement_state(label_payload_credits)
    bal_credits = helper_payouts.compute_unified_balance(
        profile=arena._default_profile(),
        work=work,
        rate_cents=25,
        label_state=state_credits,
    )
    assert bal_credits["owed_cents"] == 25
    assert bal_credits["unsettled_extra_keys"] == ["label_triage:pre_1:item_pre"]

    # Case 3c: after Access settles a label item, helper's personal Labeling summary shows $0 owed.
    plan = {
        "start_day": FROZEN_DAY_STR,
        "daily_cap": None,
        "recent_checks": 0,
        "minimum_checks": 0,
        "zero_percent": 50,
        "full_percent": 90,
        "catch_bonus": "0",
        "rates": {"triage": "0.25"},
    }
    from app.utils.durable_state import checksum_payload

    stamp = checksum_payload(plan)
    book = {
        "work": [
            {
                "id": covered_fp,
                "kind": "triage",
                "day": FROZEN_DAY_STR,
                "plan": stamp,
                "check": None,
                "over": False,
                "elapsed_ms": 1000,
                "catch": None,
            }
        ],
        "credits": [],
        "payments": [],
        "schedules": {stamp: plan},
        "signals": {},
        "active": None,
    }
    arena_prof = {
        **arena._default_profile(),
        "settled_label_work_ids": [covered_fp],
        "settled_grade_keys": ["label_triage:cov_1:item_cov"],
        "arena_settled_label_cents": 25,
        "recent_payouts": [{"at": FROZEN_UTC.isoformat(), "amount_cents": 25}],
    }
    reconciled = inbox_svc._reconcile_personal_summary(
        book, arena_prof, plan, SYNTH_HELPER_ID, FROZEN_UTC.date()
    )
    assert reconciled["earnings"]["unpaid"]["cents"] == 0
    assert reconciled["earnings"]["all_time"]["cents"] == 25
    assert reconciled["earning_detail"]["since_payment"]["cents"] == 0


def test_partial_confirmation_keeps_owner_and_personal_label_progress_in_sync():
    """Coordinator: partial payment of 1 item agrees between /admin/access and personal label/progress."""
    from fastapi import Request

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID, email="casey@example.test", display_name="Casey Example", access_level="labeler"
    )
    grade_rows = [
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "slate_1",
            "item_1",
            "shareable",
            {},
            CLOSED_DAY_UTC,
            1,
        )
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    work_id = cu_label_inbox.inbox.fingerprint(["label_triage", "slate_1", "item_1"])
    plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-01",
    }
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "work": [
                {
                    "id": work_id,
                    "kind": "triage",
                    "day": "2025-06-14",
                    "plan": "p1",
                    "check": None,
                    "over": False,
                    "elapsed_ms": None,
                    "catch": None,
                }
            ],
            "schedules": {"p1": plan},
        },
        source="labeling",
    )
    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan,
        source="labeling",
    )

    def _helper_req() -> Request:
        req = Request({"type": "http", "headers": [], "query_string": b"", "app": app})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, SYNTH_HELPER_ID)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, "labeler")
        return req

    with _patch_stores(fake_read, fake_publish, fake_cas):
        client = TestClient(app)

        # Partial confirmation: pay 10c of the 25c item
        r1 = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={"user_id": SYNTH_HELPER_ID, "amount_cents": 10, "idempotency_key": "part-10"},
        )
        assert r1.status_code == 200
        assert r1.json()["helper"]["owed_cents"] == 15
        assert r1.json()["helper"]["lifetime_paid_cents"] == 10

        # Reload owner view AND personal label/progress
        owner_row = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        assert owner_row["owed_cents"] == 15
        assert owner_row["lifetime_earned_cents"] == 25

        pers = asyncio.run(
            cu_label_inbox.report(db, _helper_req(), personal_only=True)
        )["personal"]
        assert pers["earnings"]["unpaid"]["cents"] == 15
        assert pers["earnings"]["all_time"]["cents"] == 25
        assert pers["earning_detail"]["since_payment"]["cents"] == 15
        assert pers["earning_detail"]["ready"]["cents"] == 15

        # Replay stays idempotent
        r1_dup = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={"user_id": SYNTH_HELPER_ID, "amount_cents": 10, "idempotency_key": "part-10"},
        )
        assert r1_dup.status_code == 200
        assert r1_dup.json()["idempotent_replay"] is True
        pers_dup = asyncio.run(
            cu_label_inbox.report(db, _helper_req(), personal_only=True)
        )["personal"]
        assert pers_dup["earnings"]["unpaid"]["cents"] == 15
        assert pers_dup["earnings"]["all_time"]["cents"] == 25

        # Complete the remaining 15c -> both views agree at 0 owed, 25 all-time
        r2 = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={"user_id": SYNTH_HELPER_ID, "amount_cents": 15, "idempotency_key": "part-15"},
        )
        assert r2.status_code == 200
        assert r2.json()["helper"]["owed_cents"] == 0
        pers_done = asyncio.run(
            cu_label_inbox.report(db, _helper_req(), personal_only=True)
        )["personal"]
        assert pers_done["earnings"]["unpaid"]["cents"] == 0
        assert pers_done["earnings"]["all_time"]["cents"] == 25


def test_earlier_untagged_paid_invite_survives_removal_and_restore():
    """Checker #2: untagged invite pick saved as labeler stays billable through reader -> labeler."""
    from fastapi import Request
    from app.routes import admin as admin_routes

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="casey@example.test",
        display_name="Casey Example",
        access_level="labeler",
    )
    grade_rows = [
        (
            f"user:{SYNTH_HELPER_ID}",
            "taste_arena_duel",
            "old_fr",
            "11:22",
            "interesting",
            {"deck_mode": "friends_round"},  # untagged legacy row
            FROZEN_UTC,
            1,
        )
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    async def _fake_cas_txn(db_arg, env, *, expected_generation=None):
        return await fake_cas(db_arg, env, expected_generation=expected_generation)

    def _owner_req() -> Request:
        req = Request({"type": "http", "headers": [], "query_string": b""})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, SYNTH_OWNER_ID)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, "owner")
        setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.durable_snapshots.publish_cas_snapshot_in_txn", _fake_cas_txn
    ), patch(
        "app.routes.admin.read_users_label_allowed_categories",
        AsyncMock(return_value={}),
    ), patch(
        "app.routes.admin._check_admin_auth", AsyncMock(return_value=True)
    ):
        client = TestClient(app)

        # Custom rate 40c applies prospectively: locks existing untagged pick at 25c,
        # and a second untagged pick earned under the custom 40c rate accrues 40c (65c total).
        r_rate = client.post(
            "/api/admin/helper-payouts/rate",
            json={"user_id": SYNTH_HELPER_ID, "rate_cents": 40},
        )
        assert r_rate.status_code == 200
        assert r_rate.json()["helper"]["owed_cents"] == 25

        grade_rows.append(
            (
                f"user:{SYNTH_HELPER_ID}",
                "taste_arena_duel",
                "old_fr_2",
                "33:44",
                "interesting",
                {"deck_mode": "friends_round"},
                FROZEN_UTC + timedelta(minutes=5),
                2,
            )
        )
        before_removal = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        assert before_removal["owed_cents"] == 65

        # Remove access -> reader
        asyncio.run(
            admin_routes.update_account_access_level(
                SYNTH_HELPER_ID,
                admin_routes.AccessLevelUpdateIn(access_level="reader"),
                _owner_req(),
                db=db,
            )
        )
        assert helper.access_level == "reader"
        row_removed = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        assert row_removed["owed_cents"] == 65
        assert row_removed["free_items"] == 0

        # Restore access -> labeler; must NOT mark either old paid pick free
        asyncio.run(
            admin_routes.update_account_access_level(
                SYNTH_HELPER_ID,
                admin_routes.AccessLevelUpdateIn(access_level="labeler"),
                _owner_req(),
                db=db,
            )
        )
        assert helper.access_level == "labeler"
        row_restored = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        assert row_restored["owed_cents"] == 65
        assert row_restored["free_items"] == 0
        prof = store[arena.profile_identity(SYNTH_HELPER_ID)].payload
        assert "taste_arena_duel:old_fr:11:22" in prof["paid_grade_keys"]
        assert "taste_arena_duel:old_fr_2:33:44" in prof["paid_grade_keys"]
        assert "taste_arena_duel:old_fr:11:22" not in prof["free_grade_keys"]
        assert "taste_arena_duel:old_fr_2:33:44" not in prof["free_grade_keys"]


def test_legacy_hydrated_grading_payment_stays_paid_while_pre_plan_stays_owed():
    """Checker #3: 16f2ea6685 reconstructed admin payment stays paid without dropping pre-plan triage."""
    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="casey@example.test",
        display_name="Casey Example",
        access_level="admin",
    )
    grade_rows = [
        # Pre-plan review (before 2025-06-01) -> MUST stay owed
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "pre_s",
            "p_1",
            "great",
            {},
            datetime(2025, 5, 20, 12, 0, tzinfo=timezone.utc),
            1,
        ),
        # Covered reconstructed admin review (on 2025-06-14) -> already paid
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "cov_s",
            "c_1",
            "great",
            {},
            CLOSED_DAY_UTC,
            2,
        ),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-01",
    }
    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan,
        source="labeling",
    )
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "work": [],
            "credits": [],
            "payments": [
                {
                    "at": FROZEN_UTC.isoformat(),
                    "receipt": "legacy-rec-1",
                    "amount": {"cents": 25},
                    "recorded_by": "owner",
                    "closed_day": "2025-06-14",
                    "recorded_cents": 25,
                    "through_cents": 0,
                }
            ],
        },
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)
    with _patch_stores(fake_read, fake_publish, fake_cas):
        client = TestClient(app)
        row = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        assert row["lifetime_paid_cents"] == 25
        assert row["owed_cents"] == 25
        assert row["items_since_last_paid"] == 1


def test_paid_admin_personal_summary_matches_owner_view_after_partial_pay():
    """Checker #4: paid admin personal report hydrates saved reviews and agrees with owner view."""
    from fastapi import Request

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="casey@example.test",
        display_name="Casey Example",
        access_level="admin",
    )
    grade_rows = [
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "s1",
            "k1",
            "great",
            {},
            CLOSED_DAY_UTC,
            1,
        ),
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "s1",
            "k2",
            "great",
            {},
            CLOSED_DAY_UTC + timedelta(minutes=5),
            2,
        ),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-01",
    }
    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan,
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _admin_req() -> Request:
        req = Request({"type": "http", "headers": [], "query_string": b"", "app": app})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, SYNTH_HELPER_ID)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, "admin")
        return req

    with _patch_stores(fake_read, fake_publish, fake_cas):
        client = TestClient(app)
        paid = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={"user_id": SYNTH_HELPER_ID, "amount_cents": 25, "idempotency_key": "adm-1"},
        )
        assert paid.status_code == 200
        assert paid.json()["helper"]["owed_cents"] == 25

        pers = asyncio.run(
            cu_label_inbox.report(db, _admin_req(), personal_only=True)
        )["personal"]
        assert pers["earnings"]["unpaid"]["cents"] == 25
        assert pers["earnings"]["all_time"]["cents"] == 50
        assert pers["earning_detail"]["counted"] == 1


@pytest.mark.parametrize("role", ["labeler", "admin"])
@pytest.mark.parametrize("partial_cents", [5, 10, 20])
def test_finish_partial_access_payment_in_grading_then_add_new_review(role, partial_cents):
    """Checker #1 (3755cd971a): closing a partial Access payment via Grading never double-counts."""
    from fastapi import Request

    remainder = 25 - partial_cents
    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="casey@example.test",
        display_name="Casey Example",
        access_level=role,
    )
    grade_rows = [
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "s1",
            "k1",
            "great",
            {},
            CLOSED_DAY_UTC,
            1,
        )
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-01",
    }
    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan,
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _req(uid: int, level: str) -> Request:
        req = Request({"type": "http", "headers": [], "query_string": b"", "app": app})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, uid)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, level)
        if level == "owner":
            setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    async def _fake_cas_txn(db_arg, env, *, expected_generation=None):
        return await fake_cas(db_arg, env, expected_generation=expected_generation)

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Casey Example", role == "labeler"
        return _gen()

    async def _fake_save(_db, uid, book, ver, now, helper_only=False):
        return await fake_cas(
            _db,
            DurableEnvelope.build(
                identity=f"{cu_label_inbox.ROOT}{uid}",
                schema_version=cu_label_inbox.SCHEMA,
                payload=book,
                generated_at=now,
                generation=(ver or 0) + 1,
                source="labeling",
            ),
            expected_generation=ver,
        )

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.publish_cas_snapshot_in_txn", _fake_cas_txn
    ), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ), patch(
        "app.services.cu_label_inbox.save", _fake_save
    ):
        client = TestClient(app)

        # 1. Partial confirmation via Access mark-paid
        p1 = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={"user_id": SYNTH_HELPER_ID, "amount_cents": partial_cents, "idempotency_key": f"p-{role}-{partial_cents}"},
        )
        assert p1.status_code == 200
        assert p1.json()["helper"]["owed_cents"] == remainder
        assert p1.json()["helper"]["lifetime_paid_cents"] == partial_cents

        # 2. Reload all four views -> exact remainder and 25c all-time
        owner_rep = asyncio.run(cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner")))
        owner_helper = owner_rep["helpers"][0]
        assert owner_helper["earnings"]["unpaid"]["cents"] == remainder
        assert owner_helper["earnings"]["all_time"]["cents"] == 25
        sid = owner_helper["settlement_id"]
        assert sid

        # 3. Finish remainder through Grading using its displayed settlement_id
        asyncio.run(cu_label_inbox.record_paid(db, SYNTH_OWNER_ID, sid))

        acc_after = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        ov_after = client.get("/api/admin/taste-arena/owner/overview").json()["helpers"][0]
        own_after = asyncio.run(cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner")))["helpers"][0]
        pers_after = asyncio.run(
            cu_label_inbox.report(db, _req(SYNTH_HELPER_ID, role), personal_only=True)
        )["personal"]
        assert acc_after["owed_cents"] == 0
        assert acc_after["lifetime_paid_cents"] == 25
        assert ov_after["unpaid_balance_cents"] == 0
        assert ov_after["lifetime_paid_cents"] == 25
        assert own_after["earnings"]["unpaid"]["cents"] == 0
        assert own_after["earnings"]["all_time"]["cents"] == 25
        assert pers_after["earnings"]["unpaid"]["cents"] == 0
        assert pers_after["earnings"]["all_time"]["cents"] == 25

        # 4. Add one new equal review on the current open day (2025-06-15) -> ALL four views show 25c owed and 50c all-time
        grade_rows.append(
            (
                f"user:{SYNTH_HELPER_ID}",
                "label_triage",
                "s1",
                "k2",
                "great",
                {},
                FROZEN_UTC,
                2,
            )
        )
        acc_new = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        ov_new = client.get("/api/admin/taste-arena/owner/overview").json()["helpers"][0]
        own_new = asyncio.run(cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner")))["helpers"][0]
        pers_new = asyncio.run(
            cu_label_inbox.report(db, _req(SYNTH_HELPER_ID, role), personal_only=True)
        )["personal"]
        assert acc_new["owed_cents"] == 25
        assert acc_new["lifetime_paid_cents"] == 25
        assert ov_new["unpaid_balance_cents"] == 25
        assert ov_new["lifetime_paid_cents"] == 25
        assert own_new["earnings"]["unpaid"]["cents"] == 25
        assert own_new["earnings"]["all_time"]["cents"] == 50
        assert pers_new["earnings"]["unpaid"]["cents"] == 25
        assert pers_new["earnings"]["all_time"]["cents"] == 50


def test_legacy_payment_survives_second_grading_confirmation_and_plan_start_edits():
    """Checker #2 (3755cd971a): earlier 16f2ea6685 receipt stays closed across new receipts and plan edits."""
    import json
    from fastapi import Request

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="casey@example.test",
        display_name="Casey Example",
        access_level="admin",
    )
    grade_rows = [
        # Pre-plan review (before 2025-06-01) -> stays owed even if plan start moves earlier!
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "pre_s",
            "p_1",
            "great",
            {},
            datetime(2025, 5, 20, 12, 0, tzinfo=timezone.utc),
            1,
        ),
        # Old paid review (2025-06-14) covered by legacy payment P1 -> stays paid forever!
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "old_s",
            "o_1",
            "great",
            {},
            CLOSED_DAY_UTC,
            2,
        ),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-01",
    }
    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan,
        source="labeling",
    )
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "work": [],
            "credits": [],
            "payments": [
                {
                    "at": FROZEN_UTC.isoformat(),
                    "receipt": "legacy-p1",
                    "amount": {"cents": 25},
                    "recorded_by": "owner",
                    "closed_day": "2025-06-14",
                    "recorded_cents": 25,
                    "through_cents": 0,
                }
            ],
        },
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _owner_req(body_bytes: bytes = b"") -> Request:
        async def _recv():
            return {"type": "http.request", "body": body_bytes, "more_body": False}

        req = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/admin/ranking-eval/label/plan",
                "headers": [(b"content-type", b"application/json")],
                "query_string": b"",
                "app": app,
            },
            receive=_recv,
        )
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, SYNTH_OWNER_ID)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, "owner")
        setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    async def _fake_cas_txn(db_arg, env, *, expected_generation=None):
        return await fake_cas(db_arg, env, expected_generation=expected_generation)

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Casey Example", False
        return _gen()

    async def _fake_save(_db, uid, book, ver, now, helper_only=False):
        return await fake_cas(
            _db,
            DurableEnvelope.build(
                identity=f"{cu_label_inbox.ROOT}{uid}",
                schema_version=cu_label_inbox.SCHEMA,
                payload=book,
                generated_at=now,
                generation=(ver or 0) + 1,
                source="labeling",
            ),
            expected_generation=ver,
        )

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.publish_cas_snapshot_in_txn", _fake_cas_txn
    ), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ), patch(
        "app.services.cu_label_inbox.save", _fake_save
    ):
        client = TestClient(app)

        # 1. Add a 2nd review after upgrade (on 2025-06-15, closed day = yesterday when FROZEN_UTC + 1 day)
        grade_rows.append(
            (
                f"user:{SYNTH_HELPER_ID}",
                "label_triage",
                "new_s",
                "n_1",
                "great",
                {},
                datetime(2025, 6, 15, 10, 0, tzinfo=timezone.utc),
                3,
            )
        )
        # Advance clock to 2025-06-16 so 2025-06-15 is closed
        with patch(
            "app.services.cu_label_inbox.utc_now",
            return_value=datetime(2025, 6, 16, 20, 0, tzinfo=timezone.utc),
        ):
            rep = asyncio.run(cu_label_inbox.report(db, _owner_req()))
            sid = rep["helpers"][0]["settlement_id"]
            assert sid
            asyncio.run(cu_label_inbox.record_paid(db, SYNTH_OWNER_ID, sid))

        acc = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        ov = client.get("/api/admin/taste-arena/owner/overview").json()["helpers"][0]
        assert acc["lifetime_paid_cents"] == 50
        assert acc["owed_cents"] == 25  # only pre-plan 2025-05-20
        assert ov["lifetime_paid_cents"] == 50
        assert ov["unpaid_balance_cents"] == 25

        # 2. Move plan.start_day FORWARD past 2025-06-14 -> 2025-06-14 STILL stays paid!
        rep_plan = asyncio.run(cu_label_inbox.report(db, _owner_req()))
        rev = rep_plan["plan_editor"]["revision"]
        fwd_plan = {**plan, "start_day": "2025-06-20"}
        asyncio.run(
            cu_label_inbox.save_plan(
                db, _owner_req(json.dumps({"revision": rev, "values": fwd_plan}).encode())
            )
        )
        acc_fwd = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        assert acc_fwd["lifetime_paid_cents"] == 50
        assert acc_fwd["owed_cents"] == 25

        # 3. Move plan.start_day EARLIER before 2025-05-20 -> pre-plan review STILL stays owed!
        rep_plan2 = asyncio.run(cu_label_inbox.report(db, _owner_req()))
        rev2 = rep_plan2["plan_editor"]["revision"]
        back_plan = {**plan, "start_day": "2025-05-01"}
        asyncio.run(
            cu_label_inbox.save_plan(
                db, _owner_req(json.dumps({"revision": rev2, "values": back_plan}).encode())
            )
        )
        acc_back = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        assert acc_back["lifetime_paid_cents"] == 50
        assert acc_back["owed_cents"] == 25


def test_admin_midnight_back_edit_cannot_be_confirmed_twice():
    """Checker #1 (b7e1edc84a): editing an admin review across midnight keeps one identity & earned day."""
    from fastapi import Request

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="casey@example.test",
        display_name="Casey Example",
        access_level="admin",
    )
    # Saved 2025-06-14 23:59 PT (2025-06-15 06:59 UTC), edited 2025-06-15 00:02 PT (07:02 UTC).
    grade_rows = [
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "s1",
            "k1",
            "interesting",
            {},
            datetime(2025, 6, 15, 6, 59, tzinfo=timezone.utc),
            1,
        ),
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "s1",
            "k1",
            "great",
            {},
            datetime(2025, 6, 15, 7, 2, tzinfo=timezone.utc),
            2,
        ),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-01",
    }
    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan,
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _req(uid: int, level: str) -> Request:
        req = Request({"type": "http", "headers": [], "query_string": b"", "app": app})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, uid)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, level)
        if level == "owner":
            setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    async def _fake_cas_txn(db_arg, env, *, expected_generation=None):
        return await fake_cas(db_arg, env, expected_generation=expected_generation)

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Casey Example", False
        return _gen()

    async def _fake_save(_db, uid, book, ver, now, helper_only=False):
        return await fake_cas(
            _db,
            DurableEnvelope.build(
                identity=f"{cu_label_inbox.ROOT}{uid}",
                schema_version=cu_label_inbox.SCHEMA,
                payload=book,
                generated_at=now,
                generation=(ver or 0) + 1,
                source="labeling",
            ),
            expected_generation=ver,
        )

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.publish_cas_snapshot_in_txn", _fake_cas_txn
    ), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ), patch(
        "app.services.cu_label_inbox.save", _fake_save
    ):
        client = TestClient(app)
        # On 2025-06-15 PT, 2025-06-14 is closed and confirmable.
        with patch(
            "app.services.cu_label_inbox.utc_now",
            return_value=datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc),
        ):
            rep = asyncio.run(cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner")))
            sid = rep["helpers"][0]["settlement_id"]
            assert sid
            asyncio.run(cu_label_inbox.record_paid(db, SYNTH_OWNER_ID, sid))

            own_after = asyncio.run(cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner")))["helpers"][0]
            pers_after = asyncio.run(
                cu_label_inbox.report(db, _req(SYNTH_HELPER_ID, "admin"), personal_only=True)
            )["personal"]
            assert own_after["earnings"]["unpaid"]["cents"] == 0
            assert own_after["settlement_id"] is None
            assert pers_after["earnings"]["unpaid"]["cents"] == 0

        # Next day (2025-06-16 PT): still $0 owed, no second confirmation allowed!
        with patch(
            "app.services.cu_label_inbox.utc_now",
            return_value=datetime(2025, 6, 16, 20, 0, tzinfo=timezone.utc),
        ):
            own_next = asyncio.run(cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner")))["helpers"][0]
            pers_next = asyncio.run(
                cu_label_inbox.report(db, _req(SYNTH_HELPER_ID, "admin"), personal_only=True)
            )["personal"]
            acc_next = client.get("/api/admin/helper-payouts").json()["helpers"][0]
            ov_next = client.get("/api/admin/taste-arena/owner/overview").json()["helpers"][0]
            assert own_next["earnings"]["unpaid"]["cents"] == 0
            assert own_next["settlement_id"] is None
            assert pers_next["earnings"]["unpaid"]["cents"] == 0
            assert acc_next["owed_cents"] == 0
            assert acc_next["lifetime_paid_cents"] == 25
            assert ov_next["unpaid_balance_cents"] == 0
            assert ov_next["lifetime_paid_cents"] == 25


@pytest.mark.parametrize("partial_cents", [5, 10, 20])
def test_partial_access_payment_tracks_first_item_across_midnight_edit(partial_cents):
    """Checker #2 (b7e1edc84a): editing A after B keeps partial applied to A across all 4 views."""
    from fastapi import Request

    remainder = 25 - partial_cents
    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="casey@example.test",
        display_name="Casey Example",
        access_level="labeler",
    )
    # A saved 2025-06-14 23:55 PT (2025-06-15 06:55 UTC), B saved 2025-06-15 00:05 PT (07:05 UTC),
    # A revised 2025-06-15 00:10 PT (07:10 UTC).
    grade_rows = [
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "sA", "kA", "interesting", {}, datetime(2025, 6, 15, 6, 55, tzinfo=timezone.utc), 1),
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "sB", "kB", "great", {}, datetime(2025, 6, 15, 7, 5, tzinfo=timezone.utc), 2),
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "sA", "kA", "great", {}, datetime(2025, 6, 15, 7, 10, tzinfo=timezone.utc), 3),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-01",
    }
    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan,
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _req(uid: int, level: str) -> Request:
        req = Request({"type": "http", "headers": [], "query_string": b"", "app": app})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, uid)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, level)
        if level == "owner":
            setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    async def _fake_cas_txn(db_arg, env, *, expected_generation=None):
        return await fake_cas(db_arg, env, expected_generation=expected_generation)

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Casey Example", True
        return _gen()

    async def _fake_save(_db, uid, book, ver, now, helper_only=False):
        return await fake_cas(
            _db,
            DurableEnvelope.build(
                identity=f"{cu_label_inbox.ROOT}{uid}",
                schema_version=cu_label_inbox.SCHEMA,
                payload=book,
                generated_at=now,
                generation=(ver or 0) + 1,
                source="labeling",
            ),
            expected_generation=ver,
        )

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.publish_cas_snapshot_in_txn", _fake_cas_txn
    ), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ), patch(
        "app.services.cu_label_inbox.save", _fake_save
    ):
        client = TestClient(app)
        p1 = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={"user_id": SYNTH_HELPER_ID, "amount_cents": partial_cents, "idempotency_key": f"ab-{partial_cents}"},
        )
        assert p1.status_code == 200
        # On 2025-06-15 PT, A is ready (25 - partial) and B is open (25).
        with patch(
            "app.services.cu_label_inbox.utc_now",
            return_value=datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc),
        ):
            own_before = asyncio.run(cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner")))["helpers"][0]
            assert own_before["earning_detail"]["ready"]["cents"] == remainder
            sid = own_before["settlement_id"]
            assert sid
            asyncio.run(cu_label_inbox.record_paid(db, SYNTH_OWNER_ID, sid))

            acc_after = client.get("/api/admin/helper-payouts").json()["helpers"][0]
            ov_after = client.get("/api/admin/taste-arena/owner/overview").json()["helpers"][0]
            own_after = asyncio.run(cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner")))["helpers"][0]
            pers_after = asyncio.run(
                cu_label_inbox.report(db, _req(SYNTH_HELPER_ID, "labeler"), personal_only=True)
            )["personal"]
            assert acc_after["lifetime_paid_cents"] == 25
            assert acc_after["owed_cents"] == 25
            assert ov_after["lifetime_paid_cents"] == 25
            assert ov_after["unpaid_balance_cents"] == 25
            assert own_after["earnings"]["all_time"]["cents"] == 50
            assert own_after["earnings"]["unpaid"]["cents"] == 25
            assert pers_after["earnings"]["all_time"]["cents"] == 50
            assert pers_after["earnings"]["unpaid"]["cents"] == 25


def test_open_day_partial_does_not_reduce_completed_day_ready():
    """Open-day partial on B never subtracts from completed-day ready amount for A."""
    from fastapi import Request

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="casey@example.test",
        display_name="Casey Example",
        access_level="labeler",
    )
    db = _make_db([helper], [])
    store, fake_read, fake_publish, fake_cas = _fake_store()
    plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-01",
    }
    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan,
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _req(uid: int, level: str) -> Request:
        req = Request({"type": "http", "headers": [], "query_string": b"", "app": app})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, uid)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, level)
        if level == "owner":
            setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    book = {
        "work": [
            {"id": "wid-a", "kind": "triage", "day": "2025-06-14", "plan": "p1", "check": None, "over": False, "elapsed_ms": None, "catch": None},
            {"id": "wid-b", "kind": "triage", "day": "2025-06-15", "plan": "p1", "check": None, "over": False, "elapsed_ms": None, "catch": None},
        ],
        "credits": [],
        "payments": [],
        "schedules": {"p1": plan},
        "signals": {},
        "effects": [],
    }
    earned = cu_label_inbox.ledger.summary(
        book, SYNTH_HELPER_ID, "Casey", datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc).date(), True, current=plan
    )
    arena_prof = {
        "arena_partial_label_by_key": {"label_triage:sB:kB": 10},
        "arena_partial_label_items": {"label_triage:sB:kB": {"cents": 10, "work_ids": ["wid-b"]}},
        "recent_payouts": [],
    }
    cu_label_inbox._apply_arena_settlement_to_summary(
        earned,
        arena_prof,
        0,
        work_book=book,
        today=datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc).date(),
    )
    assert earned["earning_detail"]["ready"]["cents"] == 25
    assert earned["earning_detail"]["since_payment"]["cents"] == 40
    assert earned["earnings"]["today"]["cents"] == 15


def test_legacy_paid_admin_review_stays_paid_after_role_switch_to_labeler():
    """Checker #3 (b7e1edc84a): legacy hydrated receipt remains settled after admin -> labeler + new work."""
    from fastapi import Request

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="casey@example.test",
        display_name="Casey Example",
        access_level="labeler",
    )
    old_day = datetime(2025, 6, 14, 18, 0, tzinfo=timezone.utc)
    new_day = datetime(2025, 6, 15, 18, 0, tzinfo=timezone.utc)
    grade_rows = [
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "old1", "great", {}, old_day, 1),
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s2", "new1", "great", {}, new_day, 2),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-01",
    }
    plan_stamp = cu_label_inbox.ledger.checksum_payload(plan)
    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan,
        source="labeling",
    )
    # Legacy paid receipt from admin era (no settled_grade_fps) + new labeler work row.
    new_wid = cu_label_inbox.inbox.fingerprint(["label_triage", "s2", "new1"])
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "schedules": {plan_stamp: plan},
            "work": [
                {"id": new_wid, "kind": "triage", "day": "2025-06-15", "plan": plan_stamp, "check": None, "over": False, "elapsed_ms": None, "catch": None},
            ],
            "payments": [
                {
                    "at": "2025-06-15T08:00:00+00:00",
                    "receipt": "legacy-rcpt-1",
                    "amount": {"cents": 25},
                    "recorded_by": "owner",
                    "closed_day": "2025-06-14",
                    "recorded_cents": 25,
                    "through_cents": 0,
                }
            ],
        },
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _req(uid: int, level: str) -> Request:
        req = Request({"type": "http", "headers": [], "query_string": b"", "app": app})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, uid)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, level)
        if level == "owner":
            setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    async def _fake_cas_txn(db_arg, env, *, expected_generation=None):
        return await fake_cas(db_arg, env, expected_generation=expected_generation)

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Casey Example", True
        return _gen()

    async def _fake_save(_db, uid, book, ver, now, helper_only=False):
        return await fake_cas(
            _db,
            DurableEnvelope.build(
                identity=f"{cu_label_inbox.ROOT}{uid}",
                schema_version=cu_label_inbox.SCHEMA,
                payload=book,
                generated_at=now,
                generation=(ver or 0) + 1,
                source="labeling",
            ),
            expected_generation=ver,
        )

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.publish_cas_snapshot_in_txn", _fake_cas_txn
    ), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ), patch(
        "app.services.cu_label_inbox.save", _fake_save
    ):
        client = TestClient(app)
        acc = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        ov = client.get("/api/admin/taste-arena/owner/overview").json()["helpers"][0]
        assert acc["owed_cents"] == 25
        assert acc["lifetime_paid_cents"] == 25
        assert ov["unpaid_balance_cents"] == 25
        assert ov["lifetime_paid_cents"] == 25

        with patch(
            "app.services.cu_label_inbox.utc_now",
            return_value=datetime(2025, 6, 16, 20, 0, tzinfo=timezone.utc),
        ):
            own = asyncio.run(cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner")))["helpers"][0]
            sid = own["settlement_id"]
            assert own["earning_detail"]["ready"]["cents"] == 25
            assert sid
            asyncio.run(cu_label_inbox.record_paid(db, SYNTH_OWNER_ID, sid))

        acc2 = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        ov2 = client.get("/api/admin/taste-arena/owner/overview").json()["helpers"][0]
        assert acc2["owed_cents"] == 0
        assert acc2["lifetime_paid_cents"] == 50
        assert ov2["unpaid_balance_cents"] == 0
        assert ov2["lifetime_paid_cents"] == 50


@pytest.mark.parametrize("new_role", ["reader", "friend"])
def test_save_plan_start_day_succeeds_for_former_admin_now_reader_or_friend(new_role):
    """Checker #4 (b7e1edc84a): save_plan updates start_day when a past grader is now reader/friend."""
    import json
    from fastapi import Request

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="casey@example.test",
        display_name="Casey Example",
        access_level=new_role,
        deletion_retry_at=None,
    )
    old_day = datetime(2025, 6, 14, 18, 0, tzinfo=timezone.utc)
    grade_rows = [
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "old1", "great", {}, old_day, 1),
    ]
    db = _make_db([helper], grade_rows)
    # Minimal SQLAlchemy execute support for save()'s past_user + RankingGrade history lookup.
    orig_exec = db.execute

    async def _exec_with_history(stmt):
        txt = str(stmt)
        if "users.access_level !=" in txt:
            return _FakeScalarResult([SYNTH_HELPER_ID])
        if "ranking_grades.id" in txt and "LIMIT" in txt.upper():
            return _FakeScalarResult([1])
        return await orig_exec(stmt)

    db.execute = _exec_with_history

    store, fake_read, fake_publish, fake_cas = _fake_store()
    plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-01",
    }
    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan,
        source="labeling",
    )
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "payments": [
                {
                    "at": "2025-06-15T08:00:00+00:00",
                    "receipt": "legacy-rcpt-role",
                    "amount": {"cents": 25},
                    "recorded_by": "owner",
                    "closed_day": "2025-06-14",
                    "recorded_cents": 25,
                    "through_cents": 0,
                }
            ],
        },
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _owner_req(body: bytes = b"") -> Request:
        async def _receive():
            return {"type": "http.request", "body": body, "more_body": False}

        req = Request(
            {
                "type": "http",
                "path": "/api/admin/ranking/label/plan",
                "headers": [(b"content-type", b"application/json")],
                "query_string": b"",
                "app": app,
            },
            receive=_receive,
        )
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, SYNTH_OWNER_ID)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, "owner")
        setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    async def _fake_cas_txn(db_arg, env, *, expected_generation=None):
        return await fake_cas(db_arg, env, expected_generation=expected_generation)

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Casey Example", False
        return _gen()

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.publish_cas_snapshot_in_txn", _fake_cas_txn
    ), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ):
        rep_plan = asyncio.run(cu_label_inbox.report(db, _owner_req()))
        rev = rep_plan["plan_editor"]["revision"]
        new_plan = {**plan, "start_day": "2025-06-20"}
        res = asyncio.run(
            cu_label_inbox.save_plan(
                db, _owner_req(json.dumps({"revision": rev, "values": new_plan}).encode())
            )
        )
        assert res == {"status": "ok"}
        saved_book = store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"].payload
        assert saved_book["payments"][0]["legacy_plan_start_day"] == "2025-06-01"


@pytest.mark.parametrize("role_order", ["labeler_then_admin", "admin_then_labeler"])
def test_legacy_mixed_role_receipt_covers_both_items_after_upgrade(role_order):
    """Checker #1 (cba73b8a2a): a single pre-upgrade receipt covering both a labeler
    work-book item and an admin hydrated item must keep both settled after upgrade."""
    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="jordan@example.test",
        display_name="Jordan Example",
        access_level="admin" if role_order == "labeler_then_admin" else "labeler",
        deletion_retry_at=None,
    )
    day_1 = datetime(2025, 6, 12, 18, 0, tzinfo=timezone.utc)
    day_2 = datetime(2025, 6, 13, 18, 0, tzinfo=timezone.utc)
    if role_order == "labeler_then_admin":
        labeler_day, admin_day = "2025-06-12", "2025-06-13"
        labeler_dt, admin_dt = day_1, day_2
    else:
        admin_day, labeler_day = "2025-06-12", "2025-06-13"
        admin_dt, labeler_dt = day_1, day_2

    grade_rows = [
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "lbl-1", "great", {}, labeler_dt, 1),
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "adm-1", "great", {}, admin_dt, 2),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-01",
    }
    sched_id = cu_label_inbox.checksum_payload(plan) if hasattr(cu_label_inbox, "checksum_payload") else "sched-1"
    from app.utils.durable_state import checksum_payload

    sched_id = checksum_payload(plan)
    lbl_fp = cu_label_inbox.inbox.fingerprint(["label_triage", "s1", "lbl-1"])

    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan,
        source="labeling",
    )
    # Pre-upgrade receipt created on master: NO "settled_grade_fps" key, recorded_cents = 50
    # covering both the labeler work-book row (25c) and the admin hydrated row (25c).
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "schedules": {sched_id: plan},
            "work": [
                {
                    "id": lbl_fp,
                    "kind": "triage",
                    "day": labeler_day,
                    "plan": sched_id,
                    "check": None,
                    "over": False,
                    "elapsed_ms": None,
                    "catch": None,
                }
            ],
            "payments": [
                {
                    "at": "2025-06-14T15:00:00+00:00",
                    "receipt": "legacy-mixed-role",
                    "amount": {"cents": 50},
                    "recorded_by": "owner",
                    "closed_day": "2025-06-13",
                    "recorded_cents": 50,
                    "through_cents": 0,
                }
            ],
        },
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _req(uid: int, level: str):
        from fastapi import Request

        req = Request({"type": "http", "headers": [], "query_string": b"", "app": app})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, uid)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, level)
        if level == "owner":
            setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Jordan Example", helper.access_level == "labeler"
        return _gen()

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ):
        client = TestClient(app)
        acc = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        ov = client.get("/api/admin/taste-arena/owner/overview").json()["helpers"][0]
        assert acc["owed_cents"] == 0, f"expected 0 owed for {role_order}, got {acc}"
        assert acc["lifetime_paid_cents"] == 50
        assert ov["unpaid_balance_cents"] == 0
        assert ov["lifetime_paid_cents"] == 50

        with patch(
            "app.services.cu_label_inbox.utc_now",
            return_value=datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc),
        ):
            rep_helper = asyncio.run(
                cu_label_inbox.report(db, _req(SYNTH_HELPER_ID, helper.access_level), personal_only=True)
            )["personal"]
            rep_owner = asyncio.run(
                cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner"))
            )["helpers"][0]
        assert rep_helper["earnings"]["unpaid"]["cents"] == 0
        assert rep_owner["earnings"]["unpaid"]["cents"] == 0
        assert rep_owner["earning_detail"]["ready"]["cents"] == 0

        # Confirming in Access must not double-pay either item.
        pay_res = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={
                "user_id": SYNTH_HELPER_ID,
                "amount_cents": 25,
                "note": "Should be refused",
                "idempotency_key": f"idem-mixed-{role_order}",
            },
        )
        assert pay_res.status_code in (400, 409, 422), pay_res.text
        acc_after = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        assert acc_after["owed_cents"] == 0
        assert acc_after["lifetime_paid_cents"] == 50


def test_legacy_receipt_start_moved_earlier_keeps_both_reviews_paid():
    """Checker #1 (#8086625197): labeler saved A (day 1), plan started day 2 and saved B,
    then start moved back to day 1 before confirming on 01155f3738 (recorded_cents=50,
    stored schedule only has start_day=day 2). After upgrade, A must stay paid."""
    from app.utils.durable_state import checksum_payload

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="jordan@example.test",
        display_name="Jordan Example",
        access_level="labeler",
        deletion_retry_at=None,
    )
    day_1_dt = datetime(2025, 6, 12, 18, 0, tzinfo=timezone.utc)
    day_2_dt = datetime(2025, 6, 13, 18, 0, tzinfo=timezone.utc)
    grade_rows = [
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "rev-a", "great", {}, day_1_dt, 1),
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "rev-b", "great", {}, day_2_dt, 2),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    sched_day2 = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-13",
    }
    plan_moved_earlier = {**sched_day2, "start_day": "2025-06-12"}
    sched_id = checksum_payload(sched_day2)
    fp_b = cu_label_inbox.inbox.fingerprint(["label_triage", "s1", "rev-b"])

    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan_moved_earlier,
        source="labeling",
    )
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "schedules": {sched_id: sched_day2},
            "work": [
                {
                    "id": fp_b,
                    "kind": "triage",
                    "day": "2025-06-13",
                    "plan": sched_id,
                    "check": None,
                    "over": False,
                    "elapsed_ms": None,
                    "catch": None,
                }
            ],
            "payments": [
                {
                    "at": "2025-06-14T15:00:00+00:00",
                    "receipt": "legacy-start-earlier",
                    "amount": {"cents": 50},
                    "recorded_by": "owner",
                    "closed_day": "2025-06-13",
                    "recorded_cents": 50,
                    "through_cents": 0,
                }
            ],
        },
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _req(uid: int, level: str):
        from fastapi import Request

        req = Request({"type": "http", "headers": [], "query_string": b"", "app": app})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, uid)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, level)
        if level == "owner":
            setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Jordan Example", True
        return _gen()

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ):
        client = TestClient(app)
        acc = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        ov = client.get("/api/admin/taste-arena/owner/overview").json()["helpers"][0]
        assert acc["owed_cents"] == 0
        assert acc["lifetime_paid_cents"] == 50
        assert ov["unpaid_balance_cents"] == 0
        assert ov["lifetime_paid_cents"] == 50

        with patch(
            "app.services.cu_label_inbox.utc_now",
            return_value=datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc),
        ):
            rep_helper = asyncio.run(
                cu_label_inbox.report(db, _req(SYNTH_HELPER_ID, "labeler"), personal_only=True)
            )["personal"]
            rep_owner = asyncio.run(
                cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner"))
            )["helpers"][0]
            # Repeating the same receipt is idempotent and does not add a payment.
            assert asyncio.run(cu_label_inbox.record_paid(db, SYNTH_OWNER_ID, "legacy-start-earlier")) == {"status": "ok"}
        assert rep_helper["earnings"]["unpaid"]["cents"] == 0
        assert rep_owner["earnings"]["unpaid"]["cents"] == 0
        assert len(store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"].payload["payments"]) == 1

        pay_res = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={
                "user_id": SYNTH_HELPER_ID,
                "amount_cents": 25,
                "note": "Should be refused",
                "idempotency_key": "idem-start-earlier",
            },
        )
        assert pay_res.status_code in (400, 409, 422), pay_res.text


def test_legacy_receipt_start_moved_later_keeps_unpaid_admin_review_due():
    """Checker #2 (#8086625197): admin saved A (day 1) with start_day=day 1, switched to
    labeler and saved B (day 2), then start moved forward to day 2 before confirming on
    01155f3738 (recorded_cents=25 for B only, stored schedule still has start_day=day 1).
    After upgrade, A must remain unpaid (25c owed, 25c paid)."""
    from app.utils.durable_state import checksum_payload

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="jordan@example.test",
        display_name="Jordan Example",
        access_level="labeler",
        deletion_retry_at=None,
    )
    day_1_dt = datetime(2025, 6, 12, 18, 0, tzinfo=timezone.utc)
    day_2_dt = datetime(2025, 6, 13, 18, 0, tzinfo=timezone.utc)
    grade_rows = [
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "adm-a", "great", {}, day_1_dt, 1),
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "lbl-b", "great", {}, day_2_dt, 2),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    sched_day1 = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-12",
    }
    plan_moved_later = {**sched_day1, "start_day": "2025-06-13"}
    sched_id = checksum_payload(sched_day1)
    fp_b = cu_label_inbox.inbox.fingerprint(["label_triage", "s1", "lbl-b"])

    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan_moved_later,
        source="labeling",
    )
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "schedules": {sched_id: sched_day1},
            "work": [
                {
                    "id": fp_b,
                    "kind": "triage",
                    "day": "2025-06-13",
                    "plan": sched_id,
                    "check": None,
                    "over": False,
                    "elapsed_ms": None,
                    "catch": None,
                }
            ],
            "payments": [
                {
                    "at": "2025-06-14T15:00:00+00:00",
                    "receipt": "legacy-start-later",
                    "amount": {"cents": 25},
                    "recorded_by": "owner",
                    "closed_day": "2025-06-13",
                    "recorded_cents": 25,
                    "through_cents": 0,
                }
            ],
        },
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Jordan Example", True
        return _gen()

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ):
        client = TestClient(app)
        acc = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        ov = client.get("/api/admin/taste-arena/owner/overview").json()["helpers"][0]
        assert acc["owed_cents"] == 25
        assert acc["lifetime_paid_cents"] == 25
        assert ov["unpaid_balance_cents"] == 25
        assert ov["lifetime_paid_cents"] == 25

        with patch(
            "app.services.cu_label_inbox.utc_now",
            return_value=datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc),
        ):
            assert asyncio.run(cu_label_inbox.record_paid(db, SYNTH_OWNER_ID, "legacy-start-later")) == {"status": "ok"}
        assert len(store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"].payload["payments"]) == 1

        # Settling the genuinely unpaid review A brings total paid to 50c (2 reviews, not 3).
        pay_res = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={
                "user_id": SYNTH_HELPER_ID,
                "amount_cents": 25,
                "note": "Settle unpaid review A",
                "idempotency_key": "idem-start-later-settle-a",
            },
        )
        assert pay_res.status_code == 200, pay_res.text
        acc_after = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        assert acc_after["owed_cents"] == 0
        assert acc_after["lifetime_paid_cents"] == 50


@pytest.mark.parametrize("role", ["labeler", "admin"])
@pytest.mark.parametrize("partial_a", [1, 5, 10, 15, 24])
def test_grading_display_and_record_ignore_partial_on_pre_plan_item(role, partial_a):
    """Checker #2 (cba73b8a2a): partial Access payment on pre-plan item A must never
    be deducted from Grading's displayed balance for in-plan item B."""
    from app.utils.durable_state import checksum_payload

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="avery@example.test",
        display_name="Avery Example",
        access_level=role,
        deletion_retry_at=None,
    )
    pre_plan_dt = datetime(2025, 5, 25, 18, 0, tzinfo=timezone.utc)
    in_plan_dt = datetime(2025, 6, 12, 18, 0, tzinfo=timezone.utc)
    grade_rows = [
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "item-a-pre", "great", {}, pre_plan_dt, 1),
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "item-b-in", "great", {}, in_plan_dt, 2),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()
    plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-01",
    }
    sched_id = checksum_payload(plan)
    b_fp = cu_label_inbox.inbox.fingerprint(["label_triage", "s1", "item-b-in"])
    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=plan,
        source="labeling",
    )
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "schedules": {sched_id: plan},
            "work": [
                {
                    "id": b_fp,
                    "kind": "triage",
                    "day": "2025-06-12",
                    "plan": sched_id,
                    "check": None,
                    "over": False,
                    "elapsed_ms": None,
                    "catch": None,
                }
            ],
        },
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _req(uid: int, level: str):
        from fastapi import Request

        req = Request({"type": "http", "headers": [], "query_string": b"", "app": app})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, uid)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, level)
        if level == "owner":
            setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    async def _fake_cas_txn(db_arg, env, *, expected_generation=None):
        return await fake_cas(db_arg, env, expected_generation=expected_generation)

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Avery Example", role == "labeler"
        return _gen()

    async def _fake_save(db_arg, uid, book, ver, now, **_kw):
        store[f"{cu_label_inbox.ROOT}{uid}"] = DurableEnvelope.build(
            identity=f"{cu_label_inbox.ROOT}{uid}",
            schema_version=cu_label_inbox.SCHEMA,
            payload=book,
            generated_at=now,
            generation=(ver or 0) + 1,
            source="labeling",
        )

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.publish_cas_snapshot_in_txn", _fake_cas_txn
    ), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ), patch(
        "app.services.cu_label_inbox.save", _fake_save
    ):
        client = TestClient(app)
        # Partially confirm pre-plan item A via Access API.
        p_resp = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={
                "user_id": SYNTH_HELPER_ID,
                "amount_cents": partial_a,
                "note": "Partial on pre-plan A",
                "idempotency_key": f"idem-partial-{role}-{partial_a}",
            },
        )
        assert p_resp.status_code == 200, p_resp.text

        with patch(
            "app.services.cu_label_inbox.utc_now",
            return_value=datetime(2025, 6, 13, 20, 0, tzinfo=timezone.utc),
        ):
            rep_owner = asyncio.run(
                cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner"))
            )["helpers"][0]
            displayed_unpaid = rep_owner["earnings"]["unpaid"]["cents"]
            displayed_ready = rep_owner["earning_detail"]["ready"]["cents"]
            sid = rep_owner["settlement_id"]
            assert displayed_unpaid == 25
            assert displayed_ready == 25
            assert sid
            asyncio.run(cu_label_inbox.record_paid(db, SYNTH_OWNER_ID, sid))

        saved_book = store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"].payload
        recorded = saved_book["payments"][-1]["recorded_cents"]
        assert recorded == displayed_ready == 25, (
            f"Grading recorded {recorded} vs displayed {displayed_ready} (role={role}, partial_a={partial_a})"
        )
        # New payment explicitly stamps settled_grade_fps (even if empty in other flows).
        assert "settled_grade_fps" in saved_book["payments"][-1]
        assert b_fp in saved_book["payments"][-1]["settled_grade_fps"]

        # Reload Access: remaining owed equals exactly the unpaid portion of pre-plan item A.
        acc_after = client.get("/api/admin/helper-payouts").json()["helpers"][0]
        assert acc_after["owed_cents"] == 25 - partial_a
        assert acc_after["lifetime_paid_cents"] == 25 + partial_a


@pytest.mark.parametrize(
    "history,plan_start_day,sched_start_day",
    [
        ("role_change_same_start", "2025-06-12", "2025-06-12"),
        ("earlier_start_moved_back", "2025-06-12", "2025-06-13"),
    ],
)
def test_legacy_receipt_lowered_rate_edit_keeps_both_reviews_settled(
    history, plan_start_day, sched_start_day
):
    """Checker #8128552986: edit -> legacy receipt -> upgrade -> reload -> replay -> second confirm.

    On 01155f3738, A (day 1, paid admin) is hydrated temporarily using the lowered
    ordinary review rate (10c), while B (day 2, labeler) keeps its retained schedule
    rate (25c) in ``book["schedules"]``. The legacy confirmation records 35c total
    with no ``settled_grade_fps`` and no ``schedule`` key on the payment. After
    upgrade, Access, Arena, and Grading must all show 0 owed and 35c paid, replaying
    the receipt stays idempotent, and a second Access confirm is refused so A is
    never paid twice.
    """
    from app.utils.durable_state import checksum_payload

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="jordan@example.test",
        display_name="Jordan Example",
        access_level="labeler",
        deletion_retry_at=None,
    )
    day_1_dt = datetime(2025, 6, 12, 18, 0, tzinfo=timezone.utc)
    day_2_dt = datetime(2025, 6, 13, 18, 0, tzinfo=timezone.utc)
    grade_rows = [
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", f"adm-{history}", "great", {}, day_1_dt, 1),
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", f"lbl-{history}", "great", {}, day_2_dt, 2),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()

    sched_b = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": sched_start_day,
    }
    lowered_plan = {
        **sched_b,
        "start_day": plan_start_day,
        "rates": {
            **sched_b["rates"],
            "triage": "0.10",
        },
    }
    sched_id = checksum_payload(sched_b)
    fp_b = cu_label_inbox.inbox.fingerprint(["label_triage", "s1", f"lbl-{history}"])

    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=lowered_plan,
        source="labeling",
    )
    # Legacy receipt written by 01155f3738: NO settled_grade_fps, NO schedule key.
    # B (25c retained) + A (10c lowered) = 35c recorded.
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "schedules": {sched_id: sched_b},
            "work": [
                {
                    "id": fp_b,
                    "kind": "triage",
                    "day": "2025-06-13",
                    "plan": sched_id,
                    "check": None,
                    "over": False,
                    "elapsed_ms": None,
                    "catch": None,
                }
            ],
            "payments": [
                {
                    "at": "2025-06-14T20:00:00+00:00",
                    "receipt": f"legacy-lowered-{history}",
                    "amount": {"cents": 35, "text": "$0.35"},
                    "recorded_by": "owner",
                    "closed_day": "2025-06-13",
                    "recorded_cents": 35,
                    "through_cents": 0,
                }
            ],
        },
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _req(uid: int, level: str):
        from fastapi import Request

        req = Request({"type": "http", "headers": [], "query_string": b"", "app": app})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, uid)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, level)
        if level == "owner":
            setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Jordan Example", True
        return _gen()

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ):
        client = TestClient(app)
        # Reload multiple times across Access, Arena, and Grading.
        for _ in range(3):
            acc = client.get("/api/admin/helper-payouts").json()["helpers"][0]
            ov = client.get("/api/admin/taste-arena/owner/overview").json()["helpers"][0]
            assert acc["owed_cents"] == 0, f"{history}: {acc}"
            assert acc["lifetime_paid_cents"] == 35, f"{history}: {acc}"
            assert ov["unpaid_balance_cents"] == 0, f"{history}: {ov}"
            assert ov["lifetime_paid_cents"] == 35, f"{history}: {ov}"

        with patch(
            "app.services.cu_label_inbox.utc_now",
            return_value=datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc),
        ):
            rep_helper = asyncio.run(
                cu_label_inbox.report(db, _req(SYNTH_HELPER_ID, "labeler"), personal_only=True)
            )["personal"]
            rep_owner = asyncio.run(
                cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner"))
            )["helpers"][0]
            # Replaying the legacy confirmation stays strictly idempotent.
            assert asyncio.run(
                cu_label_inbox.record_paid(db, SYNTH_OWNER_ID, f"legacy-lowered-{history}")
            ) == {"status": "ok"}

        assert rep_helper["earnings"]["unpaid"]["cents"] == 0
        assert rep_owner["earnings"]["unpaid"]["cents"] == 0
        assert len(store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"].payload["payments"]) == 1

        # Second confirmation in Access must be refused (0 owed; cannot pay A twice).
        pay_res = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={
                "user_id": SYNTH_HELPER_ID,
                "amount_cents": 25,
                "note": "Must not double-pay A",
                "idempotency_key": f"idem-lowered-{history}",
            },
        )
        assert pay_res.status_code in (400, 409, 422), pay_res.text


def test_legacy_receipt_lowered_rate_edit_preserves_unpaid_control():
    """Unpaid control: if lowered rate is on the plan, an unpaid earlier review stays owed."""
    from app.utils.durable_state import checksum_payload

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="jordan@example.test",
        display_name="Jordan Example",
        access_level="labeler",
        deletion_retry_at=None,
    )
    day_0_dt = datetime(2025, 6, 11, 18, 0, tzinfo=timezone.utc)
    day_1_dt = datetime(2025, 6, 12, 18, 0, tzinfo=timezone.utc)
    day_2_dt = datetime(2025, 6, 13, 18, 0, tzinfo=timezone.utc)
    grade_rows = [
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "adm-unpaid-0", "great", {}, day_0_dt, 1),
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "adm-paid-1", "great", {}, day_1_dt, 2),
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "lbl-paid-2", "great", {}, day_2_dt, 3),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()

    sched_b = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-12",
    }
    lowered_plan = {**sched_b, "rates": {**sched_b["rates"], "triage": "0.10"}}
    sched_id = checksum_payload(sched_b)
    fp_b = cu_label_inbox.inbox.fingerprint(["label_triage", "s1", "lbl-paid-2"])

    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=lowered_plan,
        source="labeling",
    )
    # Paid 35c = B (25c) + day-1 A (10c). Day-0 review was NOT paid and must remain owed (25c).
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "schedules": {sched_id: sched_b},
            "work": [
                {
                    "id": fp_b,
                    "kind": "triage",
                    "day": "2025-06-13",
                    "plan": sched_id,
                    "check": None,
                    "over": False,
                    "elapsed_ms": None,
                    "catch": None,
                }
            ],
            "payments": [
                {
                    "at": "2025-06-14T20:00:00+00:00",
                    "receipt": "legacy-lowered-with-unpaid",
                    "amount": {"cents": 35, "text": "$0.35"},
                    "recorded_by": "owner",
                    "closed_day": "2025-06-13",
                    "recorded_cents": 35,
                    "through_cents": 0,
                }
            ],
        },
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Jordan Example", True
        return _gen()

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ):
        acc = TestClient(app).get("/api/admin/helper-payouts").json()["helpers"][0]
        assert acc["owed_cents"] == 25, acc
        assert acc["lifetime_paid_cents"] == 35, acc


@pytest.mark.parametrize(
    "case",
    [
        "role_change_a_and_b_raise_4pct",
        "single_paid_admin_review_raise_4pct",
        "double_edit_raise_then_lower",
    ],
)
def test_legacy_receipt_stays_fixed_across_post_upgrade_plan_edits_both_directions(case):
    """Checker #8137351801: raising or lowering 'Review a card' after upgrade never reopens A.

    Reproduces: legacy receipt recorded on 01155f3738 at 25c (no ``settled_grade_fps``,
    no ``schedule`` key) -> upgrade -> edit shared plan via ``save_plan`` (raise triage
    by 4%: 25c -> 26c, and in double_edit also cut 26c -> 10c) -> reload all 4 views
    3x -> replay original Grading receipt -> reload -> second Access confirm refused.
    """
    from app.utils.durable_state import checksum_payload

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="jordan@example.test",
        display_name="Jordan Example",
        access_level="labeler",
        deletion_retry_at=None,
    )
    day_1_dt = datetime(2025, 6, 12, 18, 0, tzinfo=timezone.utc)
    day_2_dt = datetime(2025, 6, 13, 18, 0, tzinfo=timezone.utc)
    single_only = case == "single_paid_admin_review_raise_4pct"
    if single_only:
        grade_rows = [
            (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "adm-only-a", "great", {}, day_1_dt, 1),
        ]
        expected_paid = 25
    else:
        grade_rows = [
            (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", f"adm-{case}", "great", {}, day_1_dt, 1),
            (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", f"lbl-{case}", "great", {}, day_2_dt, 2),
        ]
        expected_paid = 50
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()

    base_plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-12",
    }
    sched_id = checksum_payload(base_plan)
    work_rows = []
    schedules = {}
    if not single_only:
        fp_b = cu_label_inbox.inbox.fingerprint(["label_triage", "s1", f"lbl-{case}"])
        schedules = {sched_id: base_plan}
        work_rows = [
            {
                "id": fp_b,
                "kind": "triage",
                "day": "2025-06-13",
                "plan": sched_id,
                "check": None,
                "over": False,
                "elapsed_ms": None,
                "catch": None,
            }
        ]

    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=base_plan,
        generation=1,
        source="labeling",
    )
    receipt_id = f"legacy-post-edit-{case}"
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "schedules": schedules,
            "work": work_rows,
            "payments": [
                {
                    "at": "2025-06-14T20:00:00+00:00",
                    "receipt": receipt_id,
                    "amount": {"cents": expected_paid, "text": f"${expected_paid / 100:.2f}"},
                    "recorded_by": "owner",
                    "closed_day": "2025-06-13",
                    "recorded_cents": expected_paid,
                    "through_cents": 0,
                }
            ],
        },
        generation=1,
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _req(uid: int, level: str):
        from fastapi import Request

        req = Request({"type": "http", "headers": [], "query_string": b"", "app": app})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, uid)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, level)
        if level == "owner":
            setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Jordan Example", True
        return _gen()

    async def _fake_save(db_arg, uid, book, ver, now, **_kw):
        store[f"{cu_label_inbox.ROOT}{uid}"] = DurableEnvelope.build(
            identity=f"{cu_label_inbox.ROOT}{uid}",
            schema_version=cu_label_inbox.SCHEMA,
            payload=book,
            generated_at=now,
            generation=(ver or 0) + 1,
            source="labeling",
        )

    async def _edit_triage_rate(new_rate: str):
        current_env = store["label-inbox:shared-terms"]
        new_values = {
            **current_env.payload,
            "rates": {**current_env.payload["rates"], "triage": new_rate},
        }
        rev = cu_label_inbox.terms.plan_editor(current_env.generation, current_env.payload)["revision"]
        with patch.object(
            cu_label_inbox.terms,
            "read_draft",
            AsyncMock(return_value=(rev, new_values)),
        ):
            res = await cu_label_inbox.save_plan(db, _req(SYNTH_OWNER_ID, "owner"))
        assert res == {"status": "ok"}

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.publish_cas_snapshot_in_txn", fake_cas
    ), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ), patch(
        "app.services.cu_label_inbox.save", _fake_save
    ):
        client = TestClient(app)

        # Post-upgrade: raise "Review a card" by 4% (25c -> 26c).
        asyncio.run(_edit_triage_rate("0.26"))
        frozen_payment = store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"].payload["payments"][0]
        assert frozen_payment["legacy_plan_kind_rates"]["triage"] == 25
        assert frozen_payment["legacy_plan_start_day"] == "2025-06-12"

        if case == "double_edit_raise_then_lower":
            # Follow-up cut (26c -> 10c) must preserve the originally frozen 25c rate.
            asyncio.run(_edit_triage_rate("0.10"))
            frozen_after = store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"].payload["payments"][0]
            assert frozen_after["legacy_plan_kind_rates"]["triage"] == 25

        # All 4 views stay 0 owed across 3 reloads.
        for _ in range(3):
            acc = client.get("/api/admin/helper-payouts").json()["helpers"][0]
            ov = client.get("/api/admin/taste-arena/owner/overview").json()["helpers"][0]
            assert acc["owed_cents"] == 0, f"{case}: {acc}"
            assert acc["lifetime_paid_cents"] == expected_paid, f"{case}: {acc}"
            assert ov["unpaid_balance_cents"] == 0, f"{case}: {ov}"
            assert ov["lifetime_paid_cents"] == expected_paid, f"{case}: {ov}"

        with patch(
            "app.services.cu_label_inbox.utc_now",
            return_value=datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc),
        ):
            for _ in range(3):
                rep_helper = asyncio.run(
                    cu_label_inbox.report(db, _req(SYNTH_HELPER_ID, "labeler"), personal_only=True)
                )["personal"]
                rep_owner = asyncio.run(
                    cu_label_inbox.report(db, _req(SYNTH_OWNER_ID, "owner"))
                )["helpers"][0]
                assert rep_helper["earnings"]["unpaid"]["cents"] == 0
                assert rep_owner["earnings"]["unpaid"]["cents"] == 0

            # Replay original Grading receipt: strictly idempotent.
            assert asyncio.run(
                cu_label_inbox.record_paid(db, SYNTH_OWNER_ID, receipt_id)
            ) == {"status": "ok"}

        assert len(store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"].payload["payments"]) == 1

        # Second confirmation in Access must be refused so A cannot be paid twice.
        pay_res = client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={
                "user_id": SYNTH_HELPER_ID,
                "amount_cents": 25,
                "note": "Must not double-pay A",
                "idempotency_key": f"idem-post-edit-{case}",
            },
        )
        assert pay_res.status_code in (400, 409, 422), pay_res.text


def test_post_upgrade_rate_cut_preserves_unpaid_control_without_repricing_settled_review():
    """Post-upgrade cut (25c -> 10c) keeps settled A1 (25c) fixed so unpaid A0 stays owed."""
    from app.utils.durable_state import checksum_payload

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="jordan@example.test",
        display_name="Jordan Example",
        access_level="labeler",
        deletion_retry_at=None,
    )
    day_0_dt = datetime(2025, 6, 11, 18, 0, tzinfo=timezone.utc)
    day_1_dt = datetime(2025, 6, 12, 18, 0, tzinfo=timezone.utc)
    day_2_dt = datetime(2025, 6, 13, 18, 0, tzinfo=timezone.utc)
    grade_rows = [
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "adm-unpaid-ctl", "great", {}, day_0_dt, 1),
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "adm-paid-ctl", "great", {}, day_1_dt, 2),
        (f"user:{SYNTH_HELPER_ID}", "label_triage", "s1", "lbl-paid-ctl", "great", {}, day_2_dt, 3),
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()

    base_plan = {
        "rates": {k: "0.25" for k in cu_label_inbox.ledger.KINDS},
        "catch_bonus": "0",
        "daily_cap": None,
        "minimum_checks": "1",
        "recent_checks": "5",
        "zero_percent": "50",
        "full_percent": "90",
        "start_day": "2025-06-12",
    }
    sched_id = checksum_payload(base_plan)
    fp_b = cu_label_inbox.inbox.fingerprint(["label_triage", "s1", "lbl-paid-ctl"])
    store["label-inbox:shared-terms"] = DurableEnvelope.build(
        identity="label-inbox:shared-terms",
        schema_version=cu_label_inbox._PLAN_VERSION,
        payload=base_plan,
        generation=1,
        source="labeling",
    )
    # Paid 50c = B (25c) + A1 (25c). Unpaid day-0 A0 must stay owed (25c) even after cutting triage to 10c.
    store[f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"] = DurableEnvelope.build(
        identity=f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}",
        schema_version=cu_label_inbox.SCHEMA,
        payload={
            **cu_label_inbox.inbox.new_book(),
            "schedules": {sched_id: base_plan},
            "work": [
                {
                    "id": fp_b,
                    "kind": "triage",
                    "day": "2025-06-13",
                    "plan": sched_id,
                    "check": None,
                    "over": False,
                    "elapsed_ms": None,
                    "catch": None,
                }
            ],
            "payments": [
                {
                    "at": "2025-06-14T20:00:00+00:00",
                    "receipt": "legacy-post-cut-control",
                    "amount": {"cents": 50, "text": "$0.50"},
                    "recorded_by": "owner",
                    "closed_day": "2025-06-13",
                    "recorded_cents": 50,
                    "through_cents": 0,
                }
            ],
        },
        generation=1,
        source="labeling",
    )
    app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)

    def _req(uid: int, level: str):
        from fastapi import Request

        req = Request({"type": "http", "headers": [], "query_string": b"", "app": app})
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, uid)
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, level)
        if level == "owner":
            setattr(req.state, admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, "owner@example.test")
        return req

    def _fake_helper_accounts(_db):
        async def _gen():
            yield SYNTH_HELPER_ID, "Jordan Example", True
        return _gen()

    async def _fake_save(db_arg, uid, book, ver, now, **_kw):
        store[f"{cu_label_inbox.ROOT}{uid}"] = DurableEnvelope.build(
            identity=f"{cu_label_inbox.ROOT}{uid}",
            schema_version=cu_label_inbox.SCHEMA,
            payload=book,
            generated_at=now,
            generation=(ver or 0) + 1,
            source="labeling",
        )

    with _patch_stores(fake_read, fake_publish, fake_cas), patch(
        "app.services.cu_label_inbox.publish_cas_snapshot_in_txn", fake_cas
    ), patch(
        "app.services.cu_label_inbox.helper_accounts", _fake_helper_accounts
    ), patch(
        "app.services.cu_label_inbox.save", _fake_save
    ):
        current_env = store["label-inbox:shared-terms"]
        cut_values = {
            **current_env.payload,
            "rates": {**current_env.payload["rates"], "triage": "0.10"},
        }
        rev = cu_label_inbox.terms.plan_editor(current_env.generation, current_env.payload)["revision"]
        with patch.object(
            cu_label_inbox.terms,
            "read_draft",
            AsyncMock(return_value=(rev, cut_values)),
        ):
            res = asyncio.run(cu_label_inbox.save_plan(db, _req(SYNTH_OWNER_ID, "owner")))
        assert res == {"status": "ok"}

        acc = TestClient(app).get("/api/admin/helper-payouts").json()["helpers"][0]
        assert acc["owed_cents"] == 25, acc
        assert acc["lifetime_paid_cents"] == 50, acc


@pytest.mark.parametrize(
    "failure_mode",
    [
        "wrong_version",
        "incomplete_decoded",
        "incomplete_status",
        "unavailable",
        "read_exception",
    ],
)
def test_unreadable_prior_settlement_record_fails_closed_on_display_and_writes_and_recovers(
    failure_mode,
):
    """Unreadable label-inbox:<uid> must fail closed (503, zero writes) and recover cleanly.

    Covers wrong_version (via decode_envelope), incomplete (via decode_envelope with
    complete=False and direct status='incomplete'), unavailable, and storage exceptions,
    followed by healthy recovery confirming the already-settled item remains closed.
    """
    from dataclasses import asdict
    from app.utils.durable_state import decode_envelope

    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="jordan@example.test",
        display_name="Jordan Example",
        access_level="labeler",
        deletion_retry_at=None,
    )
    grade_rows = [
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "s1",
            f"card-settled-{failure_mode}",
            "great",
            {},
            CLOSED_DAY_UTC,
            1,
        )
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()

    fp = cu_label_inbox.inbox.fingerprint(
        ["label_triage", "s1", f"card-settled-{failure_mode}"]
    )
    label_identity = f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}"
    healthy_book = {
        **cu_label_inbox.inbox.new_book(),
        "work": [
            {
                "id": fp,
                "kind": "triage",
                "day": "2025-06-14",
                "plan": "sched-1",
                "check": None,
                "over": False,
                "elapsed_ms": None,
                "catch": None,
            }
        ],
        "payments": [
            {
                "at": "2025-06-14T20:00:00+00:00",
                "receipt": f"settled-{failure_mode}",
                "amount": {"cents": 25, "text": "$0.25"},
                "recorded_by": "owner",
                "closed_day": "2025-06-14",
                "recorded_cents": 25,
                "through_cents": 0,
                "settled_grade_fps": [fp],
            }
        ],
    }
    healthy_env = DurableEnvelope.build(
        identity=label_identity,
        schema_version=cu_label_inbox.SCHEMA,
        payload=healthy_book,
        generated_at=FROZEN_UTC,
        generation=10,
        source="labeling",
    )
    store[label_identity] = healthy_env

    # Build and assert decoder fixtures OUTSIDE the service exception handler so a
    # broken fixture can never masquerade as a valid 503 refusal.
    raw_corrupt_dict: dict | None = None
    expected_outcome: tuple[str, str | None]
    if failure_mode == "wrong_version":
        raw_corrupt_dict = asdict(
            DurableEnvelope.build(
                identity=label_identity,
                schema_version="cu-inbox/v999",
                payload=healthy_book,
                generated_at=FROZEN_UTC,
                generation=11,
                source="labeling",
            )
        )
        preflight = decode_envelope(
            raw_corrupt_dict,
            tier="durable",
            expected_version=cu_label_inbox.SCHEMA,
            max_age_s=float("inf"),
            now=FROZEN_UTC,
        )
        assert preflight.status == "wrong_version"
        assert preflight.error_class == "VersionMismatch"
        expected_outcome = ("wrong_version", "VersionMismatch")
    elif failure_mode == "incomplete_decoded":
        raw_corrupt_dict = asdict(healthy_env)
        raw_corrupt_dict["complete"] = False
        preflight = decode_envelope(
            raw_corrupt_dict,
            tier="durable",
            expected_version=cu_label_inbox.SCHEMA,
            max_age_s=float("inf"),
            now=FROZEN_UTC,
        )
        assert preflight.status == "malformed"
        assert preflight.error_class == "IncompleteArtifact"
        expected_outcome = ("malformed", "IncompleteArtifact")
    elif failure_mode == "incomplete_status":
        expected_outcome = ("incomplete", None)
    elif failure_mode == "unavailable":
        expected_outcome = ("unavailable", None)
    else:
        expected_outcome = ("exception", "RuntimeError")

    corrupt_active = {"on": False}
    observed_outcomes: list[tuple[str, str | None]] = []

    async def _faulty_read(db_arg, identity, *, expected_version=None, max_age_s=0, now=None):
        if corrupt_active["on"] and identity == label_identity:
            if failure_mode in ("wrong_version", "incomplete_decoded"):
                assert raw_corrupt_dict is not None
                res = decode_envelope(
                    raw_corrupt_dict,
                    tier="durable",
                    expected_version=expected_version,
                    max_age_s=max_age_s,
                    now=FROZEN_UTC,
                )
                observed_outcomes.append((res.status, res.error_class))
                return res
            if failure_mode == "incomplete_status":
                res = EnvelopeRead(status="incomplete", tier="durable")
                observed_outcomes.append((res.status, res.error_class))
                return res
            if failure_mode == "unavailable":
                res = EnvelopeRead(status="unavailable", tier="durable")
                observed_outcomes.append((res.status, res.error_class))
                return res
            if failure_mode == "read_exception":
                observed_outcomes.append(("exception", "RuntimeError"))
                raise RuntimeError("synthetic storage read failure")
        return await fake_read(
            db_arg,
            identity,
            expected_version=expected_version,
            max_age_s=max_age_s,
            now=now,
        )

    owner_app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)
    helper_app = _build_app(db, level="labeler", user_id=SYNTH_HELPER_ID)

    with _patch_stores(_faulty_read, fake_publish, fake_cas):
        owner_client = TestClient(owner_app)
        helper_client = TestClient(helper_app)

        # Baseline healthy: item is closed (0 owed, 25c paid), fresh confirmation refused (422).
        acc_ok = owner_client.get("/api/admin/helper-payouts")
        assert acc_ok.status_code == 200, acc_ok.text
        assert acc_ok.json()["helpers"][0]["owed_cents"] == 0
        assert acc_ok.json()["helpers"][0]["lifetime_paid_cents"] == 25
        refused_ok = owner_client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={
                "user_id": SYNTH_HELPER_ID,
                "amount_cents": 25,
                "note": "Already settled",
                "idempotency_key": f"idem-baseline-{failure_mode}",
            },
        )
        assert refused_ok.status_code == 422, refused_ok.text

        arena_key = arena.profile_identity(SYNTH_HELPER_ID)
        profile_before = store.get(arena_key)
        config_before = store.get(arena.CONFIG_IDENTITY)

        # Break ONLY label-inbox:<uid> read: display and confirmation writes must fail closed (503) with zero writes.
        corrupt_active["on"] = True

        assert owner_client.get("/api/admin/helper-payouts").status_code == 503
        assert owner_client.get("/api/admin/taste-arena/owner/overview").status_code == 503
        assert helper_client.get("/api/admin/taste-arena/state").status_code == 503

        for endpoint in (
            "/api/admin/helper-payouts/mark-paid",
            "/api/admin/taste-arena/owner/mark-paid",
        ):
            pay_resp = owner_client.post(
                endpoint,
                json={
                    "user_id": SYNTH_HELPER_ID,
                    "amount_cents": 25,
                    "note": "Must not double-pay while unreadable",
                    "idempotency_key": f"idem-unreadable-{failure_mode}-{endpoint}",
                },
            )
            assert pay_resp.status_code == 503, f"{endpoint}: {pay_resp.text}"

        rate_resp = owner_client.post(
            "/api/admin/helper-payouts/rate",
            json={"user_id": SYNTH_HELPER_ID, "rate_cents": 30},
        )
        assert rate_resp.status_code == 503, rate_resp.text

        # Confirm all 6 requests actually exercised the real decoder / expected failure outcome.
        assert observed_outcomes == [expected_outcome] * 6

        # Zero state mutation happened during unreadable window.
        assert store.get(arena_key) is profile_before
        assert store.get(arena.CONFIG_IDENTITY) is config_before

        # Healthy recovery: display shows 0 owed / 25c paid and confirmation stays refused (422).
        corrupt_active["on"] = False

        acc_recovered = owner_client.get("/api/admin/helper-payouts")
        assert acc_recovered.status_code == 200, acc_recovered.text
        row = acc_recovered.json()["helpers"][0]
        assert row["owed_cents"] == 0
        assert row["lifetime_paid_cents"] == 25

        ov_recovered = owner_client.get("/api/admin/taste-arena/owner/overview")
        assert ov_recovered.status_code == 200, ov_recovered.text
        assert ov_recovered.json()["helpers"][0]["unpaid_balance_cents"] == 0
        assert ov_recovered.json()["helpers"][0]["lifetime_paid_cents"] == 25

        refused_recovered = owner_client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={
                "user_id": SYNTH_HELPER_ID,
                "amount_cents": 25,
                "note": "Still settled after recovery",
                "idempotency_key": f"idem-recovered-{failure_mode}",
            },
        )
        assert refused_recovered.status_code == 422, refused_recovered.text


def test_genuinely_absent_first_label_record_works_for_display_and_first_confirmation():
    """status='missing' on label-inbox:<uid> is a valid first record, not an outage."""
    helper = SimpleNamespace(
        id=SYNTH_HELPER_ID,
        email="jordan@example.test",
        display_name="Jordan Example",
        access_level="labeler",
        deletion_retry_at=None,
    )
    grade_rows = [
        (
            f"user:{SYNTH_HELPER_ID}",
            "label_triage",
            "s1",
            "first-card-no-label-doc",
            "great",
            {},
            CLOSED_DAY_UTC,
            1,
        )
    ]
    db = _make_db([helper], grade_rows)
    store, fake_read, fake_publish, fake_cas = _fake_store()

    # Confirm label-inbox:<uid> is genuinely absent (read_snapshot -> status='missing').
    assert f"{cu_label_inbox.ROOT}{SYNTH_HELPER_ID}" not in store

    owner_app = _build_app(db, level="owner", user_id=SYNTH_OWNER_ID)
    helper_app = _build_app(db, level="labeler", user_id=SYNTH_HELPER_ID)

    with _patch_stores(fake_read, fake_publish, fake_cas):
        owner_client = TestClient(owner_app)
        helper_client = TestClient(helper_app)

        acc = owner_client.get("/api/admin/helper-payouts")
        assert acc.status_code == 200, acc.text
        assert acc.json()["helpers"][0]["owed_cents"] == 25
        assert acc.json()["helpers"][0]["lifetime_paid_cents"] == 0

        ov = owner_client.get("/api/admin/taste-arena/owner/overview")
        assert ov.status_code == 200, ov.text
        assert ov.json()["helpers"][0]["unpaid_balance_cents"] == 25

        st = helper_client.get("/api/admin/taste-arena/state")
        assert st.status_code == 200, st.text
        assert st.json()["wallet"]["unpaid_balance_cents"] == 25

        pay = owner_client.post(
            "/api/admin/helper-payouts/mark-paid",
            json={
                "user_id": SYNTH_HELPER_ID,
                "amount_cents": 25,
                "note": "First confirmation with absent label doc",
                "idempotency_key": "idem-first-missing-doc",
            },
        )
        assert pay.status_code == 200, pay.text
        assert pay.json()["helper"]["owed_cents"] == 0
        assert pay.json()["helper"]["lifetime_paid_cents"] == 25


