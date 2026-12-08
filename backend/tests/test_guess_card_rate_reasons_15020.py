"""Tests for #15020 (Decision 686: A) — one-tap down-vote reasons, Rodeo srv-* rating, and admin breakdown."""

from __future__ import annotations

import contextlib
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.dependencies import auth as auth_deps
from app.main import app
from app.models.models import (
    Base,
    Event,
    FuturesMarket,
    FuturesOutcome,
    GuessCardRating,
    GuessCardUserRating,
    GuessDailyEdition,
    GuessGroupEntry,
    GuessRodeoCard,
    User,
)
from app.routes import guess as guess_routes
from app.routes import guess_quality as gq_routes
from app.services.database import get_db, get_db_rw


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    def add(self, instance):
        self._session.add(instance)

    def get_bind(self):
        return self._session.get_bind()

    async def commit(self):
        self._session.commit()

    async def rollback(self):
        self._session.rollback()

    @contextlib.asynccontextmanager
    async def begin_nested(self):
        nested = self._session.begin_nested()
        try:
            yield nested
            nested.commit()
        except Exception:
            nested.rollback()
            raise

    async def execute(self, statement, params=None):
        return self._session.execute(statement, params or {})

    async def scalar(self, statement):
        return self._session.scalar(statement)

    async def scalars(self, statement):
        return self._session.scalars(statement)


def _setup_db():
    engine = create_engine("sqlite:///:memory:")
    for table in (
        User.__table__,
        GuessDailyEdition.__table__,
        GuessGroupEntry.__table__,
        GuessCardRating.__table__,
        GuessCardUserRating.__table__,
    ):
        table.create(bind=engine, checkfirst=True)
    # Create GuessRodeoCard table directly on SQLite (no PRAGMA foreign_keys=ON)
    Event.__table__.create(bind=engine, checkfirst=True)
    FuturesMarket.__table__.create(bind=engine, checkfirst=True)
    FuturesOutcome.__table__.create(bind=engine, checkfirst=True)
    GuessRodeoCard.__table__.create(bind=engine, checkfirst=True)
    sess = sessionmaker(bind=engine)()
    return engine, sess, _SyncAsyncSession(sess)


@pytest.fixture(autouse=True)
def _clear_rate_limits():
    guess_routes._reset_rate_limits_for_tests()
    yield
    guess_routes._reset_rate_limits_for_tests()


@pytest.mark.asyncio
async def test_down_vote_reason_validation_same_request_and_two_step_no_double_count(monkeypatch):
    engine, db_sess, async_db = _setup_db()
    day = date(2025, 11, 15)
    db_sess.add_all(
        [
            User(id=364, firebase_uid="uid-owner", email="owner@example.com", access_level="owner"),
            User(id=101, firebase_uid="uid-u1", email="u1@example.com", access_level="user"),
            User(id=102, firebase_uid="uid-u2", email="u2@example.com", access_level="user"),
            GuessDailyEdition(
                day_pt=day,
                edition_code="DEC686",
                frozen_at=datetime(2025, 11, 15, 16, 0, tzinfo=timezone.utc),
                pack_json={
                    "id": day.isoformat(),
                    "code": "DEC686",
                    "cards": [
                        {"id": "c1", "kind": "side", "topic": "Sports", "prompt": "Card 1", "answer": 70},
                        {"id": "c2", "kind": "chance", "topic": "Tech", "prompt": "Card 2", "answer": 42},
                        {"id": "c3", "kind": "side", "topic": "Culture", "prompt": "Card 3", "answer": 55},
                        {"id": "c4", "kind": "chance", "topic": "Economics", "prompt": "Card 4", "answer": 63},
                    ],
                },
                source_snapshot=[],
            ),
        ]
    )
    db_sess.commit()

    async def _override():
        yield async_db

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_db_rw] = _override
    frozen_ts = datetime(2025, 11, 15, 16, 0, tzinfo=timezone.utc).timestamp()
    monkeypatch.setattr(guess_routes.time, "time", lambda: frozen_ts)
    monkeypatch.setattr(guess_routes, "today_pt", lambda now=None: day)
    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: None)
    monkeypatch.setattr(guess_routes, "_check_admin_secret", lambda *a, **k: None)
    monkeypatch.setenv("ADMIN_TOKEN", "owner-secret-tok")
    monkeypatch.setattr(gq_routes, "_admin_user_ids", lambda: {364})
    monkeypatch.setattr(gq_routes, "_admin_user_emails", lambda: {"owner@example.com"})
    monkeypatch.setattr(gq_routes, "today_pt", lambda now=None: day)

    def _verify(token: str):
        return {
            "tok-owner": {"uid": "uid-owner"},
            "tok-u1": {"uid": "uid-u1"},
            "tok-u2": {"uid": "uid-u2"},
        }.get(token)

    monkeypatch.setattr(auth_deps, "verify_id_token", _verify)

    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                # 1. Validation: reason refused on card 'up', on 'roast', and for invalid enum value
                r_bad_up = await client.post(
                    "/api/guess/rate",
                    json={"day": day.isoformat(), "card_id": "c1", "target": "card", "vote": "up", "reason": "confusing"},
                )
                assert r_bad_up.status_code == 422

                r_bad_roast = await client.post(
                    "/api/guess/rate",
                    json={"day": day.isoformat(), "card_id": "c2", "target": "roast", "vote": "no", "reason": "confusing"},
                )
                assert r_bad_roast.status_code == 422

                r_bad_enum = await client.post(
                    "/api/guess/rate",
                    json={"day": day.isoformat(), "card_id": "c1", "target": "card", "vote": "down", "reason": "bogus"},
                )
                assert r_bad_enum.status_code == 422

                # 2. Signed-in user two-step: down then follow-up reason -> card_down incremented ONCE, reason incremented ONCE
                r_u1_down = await client.post(
                    "/api/guess/rate",
                    headers={"Authorization": "Bearer tok-u1"},
                    json={"day": day.isoformat(), "card_id": "c1", "target": "card", "vote": "down"},
                )
                assert r_u1_down.status_code == 200
                assert r_u1_down.json()["status"] == "recorded"

                r_u1_reason = await client.post(
                    "/api/guess/rate",
                    headers={"Authorization": "Bearer tok-u1"},
                    json={"day": day.isoformat(), "card_id": "c1", "target": "card", "vote": "down", "reason": "unknown_subject"},
                )
                assert r_u1_reason.status_code == 200
                assert r_u1_reason.json()["status"] == "recorded"
                assert r_u1_reason.json()["reason"] == "unknown_subject"

                # 3rd request (trying a second reason) -> already_recorded, no increment
                r_u1_dup = await client.post(
                    "/api/guess/rate",
                    headers={"Authorization": "Bearer tok-u1"},
                    json={"day": day.isoformat(), "card_id": "c1", "target": "card", "vote": "down", "reason": "too_obvious"},
                )
                assert r_u1_dup.status_code == 200
                assert r_u1_dup.json()["status"] == "already_recorded"

                # 3. Signed-in user who voted 'up' first cannot attach a down reason afterwards
                r_u2_up = await client.post(
                    "/api/guess/rate",
                    headers={"Authorization": "Bearer tok-u2"},
                    json={"day": day.isoformat(), "card_id": "c1", "target": "card", "vote": "up"},
                )
                assert r_u2_up.json()["status"] == "recorded"
                r_u2_sneaky = await client.post(
                    "/api/guess/rate",
                    headers={"Authorization": "Bearer tok-u2"},
                    json={"day": day.isoformat(), "card_id": "c1", "target": "card", "vote": "down", "reason": "confusing"},
                )
                assert r_u2_sneaky.status_code == 200
                assert r_u2_sneaky.json()["status"] == "already_recorded"

                # 4. Signed-in same-request down + reason
                r_owner_same = await client.post(
                    "/api/guess/rate",
                    headers={"Authorization": "Bearer tok-owner"},
                    json={"day": day.isoformat(), "card_id": "c2", "target": "card", "vote": "down", "reason": "too_obvious"},
                )
                assert r_owner_same.status_code == 200
                assert r_owner_same.json()["status"] == "recorded"
                assert r_owner_same.json()["reason"] == "too_obvious"

                # 5. Guest two-step: down then follow-up reason -> no double count
                r_g_down = await client.post(
                    "/api/guess/rate",
                    json={"day": day.isoformat(), "card_id": "c1", "target": "card", "vote": "down"},
                )
                assert r_g_down.status_code == 200
                assert r_g_down.json()["status"] == "recorded"

                r_g_reason = await client.post(
                    "/api/guess/rate",
                    json={"day": day.isoformat(), "card_id": "c1", "target": "card", "vote": "down", "reason": "confusing"},
                )
                assert r_g_reason.status_code == 200
                assert r_g_reason.json()["status"] == "recorded"
                assert r_g_reason.json()["reason"] == "confusing"

                # Guest 3rd follow-up ignored
                r_g_dup = await client.post(
                    "/api/guess/rate",
                    json={"day": day.isoformat(), "card_id": "c1", "target": "card", "vote": "down", "reason": "not_interesting"},
                )
                assert r_g_dup.status_code == 200
                assert r_g_dup.json()["status"] == "already_recorded"

                # Guest same-request down + reason on c2
                r_g_c2 = await client.post(
                    "/api/guess/rate",
                    json={"day": day.isoformat(), "card_id": "c2", "target": "card", "vote": "down", "reason": "not_interesting"},
                )
                assert r_g_c2.status_code == 200
                assert r_g_c2.json()["status"] == "recorded"

                # Guest who voted 'up' on c3 cannot attach a follow-up down reason
                r_g_c3_up = await client.post(
                    "/api/guess/rate",
                    json={"day": day.isoformat(), "card_id": "c3", "target": "card", "vote": "up"},
                )
                assert r_g_c3_up.json()["status"] == "recorded"
                r_g_c3_bad_reason = await client.post(
                    "/api/guess/rate",
                    json={"day": day.isoformat(), "card_id": "c3", "target": "card", "vote": "down", "reason": "confusing"},
                )
                assert r_g_c3_bad_reason.json()["status"] == "already_recorded"

                # Verify aggregate rows
                agg_c1 = db_sess.scalar(
                    select(GuessCardRating).where(
                        GuessCardRating.day_pt == day,
                        GuessCardRating.card_id == "c1",
                    )
                )
                assert agg_c1 is not None
                assert agg_c1.card_up == 1  # u2
                assert agg_c1.card_down == 2  # u1 + guest (NOT double-counted!)
                assert agg_c1.down_unknown_subject == 1
                assert agg_c1.down_too_obvious == 0
                assert agg_c1.down_confusing == 1
                assert agg_c1.down_not_interesting == 0

                agg_c2 = db_sess.scalar(
                    select(GuessCardRating).where(
                        GuessCardRating.day_pt == day,
                        GuessCardRating.card_id == "c2",
                    )
                )
                assert agg_c2 is not None
                assert agg_c2.card_down == 2
                assert agg_c2.down_too_obvious == 1
                assert agg_c2.down_not_interesting == 1

                # Signed-in user can still submit new reason 'too_hard' (691: A) on c4, while legacy 'too_obvious' stays accepted
                r_c4_down = await client.post(
                    "/api/guess/rate",
                    headers={"Authorization": "Bearer tok-u1"},
                    json={"day": day.isoformat(), "card_id": "c4", "target": "card", "vote": "down", "reason": "too_hard"},
                )
                assert r_c4_down.status_code == 200
                assert r_c4_down.json()["status"] == "recorded"
                assert r_c4_down.json()["reason"] == "too_hard"

                # Verify /api/guess/admin/quality exposes the down-reason columns per card, per day, and summary
                qual_res = await client.get(
                    "/api/guess/admin/quality?days=1",
                    headers={"Authorization": "Bearer owner-secret-tok"},
                )
                assert qual_res.status_code == 200
                qual = qual_res.json()
                assert qual["summary"]["down_unknown_subject"] == 1
                assert qual["summary"]["down_too_hard"] == 1
                assert qual["summary"]["down_too_obvious"] == 1
                assert qual["summary"]["down_confusing"] == 1
                assert qual["summary"]["down_not_interesting"] == 1
                l3 = qual["rows"][0]["layer3"]
                assert l3["down_unknown_subject"] == 1
                assert l3["down_too_hard"] == 1
                assert l3["down_confusing"] == 1
                per_card = {c["card_id"]: c for c in l3["per_card"]}
                assert per_card["c1"]["down_unknown_subject"] == 1
                assert per_card["c1"]["down_confusing"] == 1
                assert per_card["c2"]["down_too_obvious"] == 1
                assert per_card["c2"]["down_not_interesting"] == 1
                assert per_card["c4"]["down_too_hard"] == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_rodeo_srv_card_rating_and_reason_support(monkeypatch):
    engine, db_sess, async_db = _setup_db()
    day = date(2025, 11, 15)
    db_sess.add_all(
        [
            User(id=101, firebase_uid="uid-u1", email="u1@example.com", access_level="user"),
            GuessRodeoCard(
                id=42,
                card_kind="single_outcome",
                market_id=1,
                outcome_id=1,
                card_key="single:1:1",
                prompt="Rodeo card prompt",
                sub="Rodeo sub",
                topic="Sports",
                tags={},
                active=True,
                version=1,
            ),
        ]
    )
    db_sess.commit()

    async def _override():
        yield async_db

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_db_rw] = _override
    frozen_ts = datetime(2025, 11, 15, 16, 0, tzinfo=timezone.utc).timestamp()
    monkeypatch.setattr(guess_routes.time, "time", lambda: frozen_ts)
    monkeypatch.setattr(guess_routes, "today_pt", lambda now=None: day)
    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: None)
    monkeypatch.setattr(auth_deps, "verify_id_token", lambda tok: {"uid": "uid-u1"} if tok == "tok-u1" else None)

    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                # 1. Missing srv-<id> -> 404
                r_missing = await client.post(
                    "/api/guess/rate",
                    json={"day": day.isoformat(), "card_id": "srv-9999", "target": "card", "vote": "up"},
                )
                assert r_missing.status_code == 404

                # 2. Out-of-window day for srv-<id> -> 404
                r_old_day = await client.post(
                    "/api/guess/rate",
                    json={
                        "day": (day - timedelta(days=31)).isoformat(),
                        "card_id": "srv-42",
                        "target": "card",
                        "vote": "up",
                    },
                )
                assert r_old_day.status_code == 404

                # 3. Roast target refused on srv-<id> -> 422
                r_roast = await client.post(
                    "/api/guess/rate",
                    json={"day": day.isoformat(), "card_id": "srv-42", "target": "roast", "vote": "good"},
                )
                assert r_roast.status_code == 422

                # 4. Signed-in down + follow-up reason works on srv-42
                r_down = await client.post(
                    "/api/guess/rate",
                    headers={"Authorization": "Bearer tok-u1"},
                    json={"day": day.isoformat(), "card_id": "srv-42", "target": "card", "vote": "down"},
                )
                assert r_down.status_code == 200
                assert r_down.json()["status"] == "recorded"

                r_reason = await client.post(
                    "/api/guess/rate",
                    headers={"Authorization": "Bearer tok-u1"},
                    json={"day": day.isoformat(), "card_id": "srv-42", "target": "card", "vote": "down", "reason": "too_hard"},
                )
                assert r_reason.status_code == 200
                assert r_reason.json()["status"] == "recorded"
                assert r_reason.json()["reason"] == "too_hard"

                # 5. Guest up vote works on srv-42
                r_guest_up = await client.post(
                    "/api/guess/rate",
                    json={"day": day.isoformat(), "card_id": "srv-42", "target": "card", "vote": "up"},
                )
                assert r_guest_up.status_code == 200
                assert r_guest_up.json()["status"] == "recorded"

                agg = db_sess.scalar(
                    select(GuessCardRating).where(
                        GuessCardRating.day_pt == day,
                        GuessCardRating.card_id == "srv-42",
                    )
                )
                assert agg is not None
                assert agg.card_up == 1
                assert agg.card_down == 1
                assert agg.down_too_hard == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
