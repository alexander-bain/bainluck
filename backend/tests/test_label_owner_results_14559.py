"""Tests for #14559 owner-only helper labeling results endpoint and summary timestamps.

All helper names and emails in this test are fictional placeholders.
"""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker

import app.utils.unified_labeling as ul
from app.main import app
from app.models.models import Base, RankingGrade, User
from app.services import get_db, get_db_rw
from app.utils.unified_labeling import get_mixed_batch_items


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):
    return "TEXT"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, compiler, **_kw):
    return "INTEGER"


MACHINE_TOKEN = "-".join(["machine", "token", "14559"])


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        fixed = datetime(2026, 12, 4, 5, 20, tzinfo=timezone.utc)
        return fixed.astimezone(tz) if tz is not None else fixed.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch):
    monkeypatch.setattr(ul, "datetime", _FrozenDateTime)


class _AsyncSessionAdapter:
    def __init__(self, sync_session: Session):
        self._s = sync_session

    async def execute(self, statement, params=None):
        if params is not None:
            return self._s.execute(statement, params)
        return self._s.execute(statement)

    def add(self, obj):
        self._s.add(obj)

    async def commit(self):
        self._s.commit()

    async def refresh(self, obj):
        self._s.refresh(obj)

    async def rollback(self):
        self._s.rollback()

    async def close(self):
        self._s.close()


@pytest.fixture
def env_db(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", MACHINE_TOKEN)
    monkeypatch.delenv("ADMIN_USER_IDS", raising=False)
    monkeypatch.delenv("ADMIN_USER_EMAILS", raising=False)

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine, tables=[User.__table__, RankingGrade.__table__])
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    triage_items = get_mixed_batch_items("label-triage-v1")
    real_triage = [it for it in triage_items if not it.get("check_kind")]
    planted_triage = next(it for it in triage_items if it.get("check_kind") == "planted")
    clean_triage = next(it for it in triage_items if it.get("check_kind") == "known_clean")
    claim_items = get_mixed_batch_items("label-claim-v1")
    real_claim = next(it for it in claim_items if not it.get("check_kind"))

    with SessionLocal() as seed:
        seed.add_all(
            [
                User(
                    id=364,
                    firebase_uid="uid-owner",
                    email="owner@example.com",
                    display_name="Owner",
                    access_level="owner",
                ),
                User(
                    id=501,
                    firebase_uid="uid-admin",
                    email="admin@example.com",
                    display_name="Admin Demo",
                    access_level="admin",
                ),
                User(
                    id=502,
                    firebase_uid="uid-helper-a",
                    email="casey.rivera@example.com",
                    display_name="Casey Rivera",
                    access_level="labeler",
                ),
                User(
                    id=503,
                    firebase_uid="uid-helper-b",
                    email="taylor.brooks@example.com",
                    display_name="Taylor Brooks",
                    access_level="labeler",
                ),
                User(
                    id=504,
                    firebase_uid="uid-reader",
                    email="reader@example.com",
                    display_name="Reader Demo",
                    access_level="reader",
                ),
                # Casey Rivera answers in label-triage-v1 (Keep, Fix, Drop + planted caught + 1 known-good clean)
                RankingGrade(
                    slate_id="label-triage-v1",
                    surface="label_triage",
                    grader="user:502",
                    expert=False,
                    position=real_triage[0]["position"],
                    item_key=real_triage[0]["item_key"],
                    grade="shareable",  # keep
                    note=None,
                    graded_at=datetime(2026, 12, 4, 4, 10, tzinfo=timezone.utc),
                ),
                RankingGrade(
                    slate_id="label-triage-v1",
                    surface="label_triage",
                    grader="user:502",
                    expert=False,
                    position=real_triage[1]["position"],
                    item_key=real_triage[1]["item_key"],
                    grade="interesting",  # fix
                    note="Headline cuts off year",
                    graded_at=datetime(2026, 12, 4, 4, 15, tzinfo=timezone.utc),
                ),
                RankingGrade(
                    slate_id="label-triage-v1",
                    surface="label_triage",
                    grader="user:502",
                    expert=False,
                    position=planted_triage["position"],
                    item_key=planted_triage["item_key"],
                    grade="neither",  # drop -> planted caught
                    note="Planted gossip check",
                    graded_at=datetime(2026, 12, 4, 4, 20, tzinfo=timezone.utc),
                ),
                RankingGrade(
                    slate_id="label-triage-v1",
                    surface="label_triage",
                    grader="user:502",
                    expert=False,
                    position=clean_triage["position"],
                    item_key=clean_triage["item_key"],
                    grade="interesting",  # fix -> false alarm on known_clean
                    note=None,
                    graded_at=datetime(2026, 12, 4, 4, 25, tzinfo=timezone.utc),
                ),
                # Taylor Brooks answers in label-triage-v1 (Drop on real_triage[1] and Fix on real_triage[0])
                RankingGrade(
                    slate_id="label-triage-v1",
                    surface="label_triage",
                    grader="user:503",
                    expert=False,
                    position=real_triage[1]["position"],
                    item_key=real_triage[1]["item_key"],
                    grade="neither",  # drop
                    note="Personal rumor card",
                    graded_at=datetime(2026, 12, 4, 4, 30, tzinfo=timezone.utc),
                ),
                # Casey Rivera answer in label-claim-v1
                RankingGrade(
                    slate_id="label-claim-v1",
                    surface="label_claim",
                    grader="user:502",
                    expert=False,
                    position=real_claim["position"],
                    item_key=real_claim["item_key"],
                    grade="shareable",  # true
                    note="Matches price rows",
                    graded_at=datetime(2026, 12, 4, 4, 40, tzinfo=timezone.utc),
                ),
            ]
        )
        seed.commit()

    def _verify(token, *a, **kw):
        return {
            "tok-owner": {"uid": "uid-owner", "email": "owner@example.com"},
            "tok-admin": {"uid": "uid-admin", "email": "admin@example.com"},
            "tok-helper-a": {"uid": "uid-helper-a", "email": "casey.rivera@example.com"},
            "tok-reader": {"uid": "uid-reader", "email": "reader@example.com"},
        }.get(token)

    monkeypatch.setattr("app.services.firebase_auth.verify_id_token", _verify)

    class _SessionMaker:
        def __call__(self):
            return self

        async def __aenter__(self):
            self._s = SessionLocal()
            return _AsyncSessionAdapter(self._s)

        async def __aexit__(self, *args):
            self._s.close()

    monkeypatch.setattr("app.services.database.async_session_maker", _SessionMaker())

    async def _override_db():
        with SessionLocal() as s:
            yield _AsyncSessionAdapter(s)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    try:
        yield {
            "real_triage_0": real_triage[0]["item_key"],
            "real_triage_1": real_triage[1]["item_key"],
            "planted_triage": planted_triage["item_key"],
        }
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_label_results_rejects_non_owner_and_summary_hides_other_helpers(env_db):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Owner-only endpoint rejects signed-out, reader, labeler, admin, and machine tokens.
        for headers in (
            {},
            {"Authorization": "Bearer tok-reader"},
            {"Authorization": "Bearer tok-helper-a"},
            {"Authorization": "Bearer tok-admin"},
            {"X-Admin-Secret": MACHINE_TOKEN},
        ):
            r = await client.get("/api/admin/ranking/label/results", headers=headers)
            assert r.status_code == 403, f"expected 403 for {headers}, got {r.status_code}: {r.text}"

        # Helper reading /summary never sees another helper's rows.
        r_sum_helper = await client.get(
            "/api/admin/ranking/label/summary",
            params={"batch_id": "label-triage-v1"},
            headers={"Authorization": "Bearer tok-helper-a"},
        )
        assert r_sum_helper.status_code == 200
        assert [row["grader"] for row in r_sum_helper.json()["labelers"]] == ["user:502"]

        # Signed-out reading /summary is rejected.
        r_sum_anon = await client.get(
            "/api/admin/ranking/label/summary",
            params={"batch_id": "label-triage-v1"},
        )
        assert r_sum_anon.status_code == 403


@pytest.mark.asyncio
async def test_owner_sees_helper_metrics_timestamps_and_drop_fix_first_answers(env_db):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        r = await client.get(
            "/api/admin/ranking/label/results",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r.status_code == 200, r.text
        body = r.json()

        helpers_by_key = {h["grader"]: h for h in body["helpers"]}
        assert set(helpers_by_key) == {"user:502", "user:503"}

        casey = helpers_by_key["user:502"]
        assert casey["display_name"] == "Casey Rivera"
        assert casey["last_answered_at"].startswith("2026-12-04T04:40:00")
        triage_set = next(s for s in casey["sets"] if s["batch_id"] == "label-triage-v1")
        assert triage_set["done_count"] == 4
        assert triage_set["total_items"] == 10
        assert triage_set["planted_caught"] == 1
        assert triage_set["planted_seen"] == 1
        assert triage_set["false_alarms"] == 1
        assert triage_set["known_clean_seen"] == 1
        assert triage_set["last_answered_at"].startswith("2026-12-04T04:25:00")

        triage_batch = next(b for b in body["batches"] if b["batch_id"] == "label-triage-v1")
        cards_by_key = {c["item_key"]: c for c in triage_batch["cards"]}

        # Real card with Drop and Fix answers appears first in triage cards, Drop answer ordered before Fix, notes preserved.
        first_real = triage_batch["cards"][0]
        assert first_real["item_key"] == env_db["real_triage_1"]
        assert first_real["is_check"] is False
        assert [(a["display_name"], a["answer"], a["note"]) for a in first_real["answers"]] == [
            ("Taylor Brooks", "drop", "Personal rumor card"),
            ("Casey Rivera", "fix", "Headline cuts off year"),
        ]

        # Check card is marked as check only in owner readout.
        planted_card = cards_by_key[env_db["planted_triage"]]
        assert planted_card["is_check"] is True
        assert planted_card["check_kind"] == "planted"
