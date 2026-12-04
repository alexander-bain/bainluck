"""Tests for #14482 Part 2 — two-table POST /api/guess/rate (Ruling 581: C) and Layer 3 eval counts (#14495)."""

from __future__ import annotations

import contextlib
from datetime import date, datetime, timezone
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
    GuessCardRating,
    GuessCardUserRating,
    GuessDailyEdition,
    GuessGroupEntry,
    User,
)
from app.routes import guess as guess_routes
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
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            GuessDailyEdition.__table__,
            GuessGroupEntry.__table__,
            GuessCardRating.__table__,
            GuessCardUserRating.__table__,
        ],
    )
    sess = sessionmaker(bind=engine)()
    return engine, sess, _SyncAsyncSession(sess)


@pytest.fixture(autouse=True)
def _clear_rate_limits():
    guess_routes._reset_rate_limits_for_tests()
    yield
    guess_routes._reset_rate_limits_for_tests()


@pytest.mark.asyncio
async def test_post_guess_rate_two_table_attribution_and_eval_summary_account_levels(monkeypatch):
    engine, db_sess, async_db = _setup_db()
    day = date(2025, 11, 15)
    db_sess.add_all(
        [
            User(id=364, firebase_uid="uid-owner", email="owner@example.com"),
            User(id=101, firebase_uid="uid-reader-1", email="reader1@example.com"),
            GuessDailyEdition(
                day_pt=day,
                edition_code="DEC006",
                frozen_at=datetime(2025, 11, 15, 16, 0, tzinfo=timezone.utc),
                pack_json={
                    "id": day.isoformat(),
                    "code": "DEC006",
                    "cards": [
                        {"id": "w_e_tap1", "kind": "side", "topic": "Sports", "answer": 72},
                        {"id": "w_h_chance1", "kind": "chance", "topic": "Odd stuff", "answer": 35},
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
    monkeypatch.setattr(guess_routes, "admin_account_identity", lambda: "owner")

    def _verify(token: str):
        mapping = {"tok-owner": {"uid": "uid-owner"}, "tok-101": {"uid": "uid-reader-1"}}
        return mapping.get(token)

    monkeypatch.setattr(auth_deps, "verify_id_token", _verify)

    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                # 1. Guest vote updates aggregate guess_card_ratings ONLY (0 rows in guess_card_user_ratings)
                r_guest = await client.post(
                    "/api/guess/rate",
                    json={"day": "2025-11-15", "card_id": "w_e_tap1", "target": "card", "vote": "up"},
                )
                assert r_guest.status_code == 200
                assert r_guest.json()["status"] == "recorded"

                # Same guest voting again on the same (day, card, target) is deduplicated (1/24h)
                r_guest_dup = await client.post(
                    "/api/guess/rate",
                    json={"day": "2025-11-15", "card_id": "w_e_tap1", "target": "card", "vote": "down"},
                )
                assert r_guest_dup.status_code == 200
                assert r_guest_dup.json()["status"] == "already_recorded"

                # 2. Signed-in owner (id=364) creates user-rating row AND increments aggregate table
                r_owner = await client.post(
                    "/api/guess/rate",
                    headers={"Authorization": "Bearer tok-owner"},
                    json={"day": "2025-11-15", "card_id": "w_e_tap1", "target": "card", "vote": "down"},
                )
                assert r_owner.status_code == 200
                assert r_owner.json()["status"] == "recorded"

                # Duplicate vote from owner — even from a new IP — is deduplicated by account (first stands)
                with patch("app.routes.guess._router_peer_ip", return_value="198.51.100.2"):
                    r_owner_dup = await client.post(
                        "/api/guess/rate",
                        headers={"Authorization": "Bearer tok-owner"},
                        json={"day": "2025-11-15", "card_id": "w_e_tap1", "target": "card", "vote": "up"},
                    )
                assert r_owner_dup.status_code == 200
                assert r_owner_dup.json()["status"] == "already_recorded"

                # 3. Signed-in non-owner reader votes on roast -> user_id=101 + increments roast_too_good
                r_u1 = await client.post(
                    "/api/guess/rate",
                    headers={"Authorization": "Bearer tok-101"},
                    json={"day": "2025-11-15", "card_id": "w_h_chance1", "target": "roast", "vote": "too_good"},
                )
                assert r_u1.status_code == 200
                assert r_u1.json()["status"] == "recorded"

                # Mismatched vote for target -> 422 (thumbs only on card, faces only on roast)
                r_bad_roast = await client.post(
                    "/api/guess/rate",
                    json={"day": "2025-11-15", "card_id": "w_h_chance1", "target": "roast", "vote": "up"},
                )
                assert r_bad_roast.status_code == 422

                r_bad_card = await client.post(
                    "/api/guess/rate",
                    json={"day": "2025-11-15", "card_id": "w_e_tap1", "target": "card", "vote": "funny"},
                )
                assert r_bad_card.status_code == 422

                # Tap card has no roast line -> 422
                r_tap_roast = await client.post(
                    "/api/guess/rate",
                    json={"day": "2025-11-15", "card_id": "w_e_tap1", "target": "roast", "vote": "good"},
                )
                assert r_tap_roast.status_code == 422

                # Missing card -> 404
                r_missing = await client.post(
                    "/api/guess/rate",
                    json={"day": "2025-11-15", "card_id": "missing_card", "target": "card", "vote": "up"},
                )
                assert r_missing.status_code == 404

                # Extra field forbidden -> 422 (account comes strictly from session)
                r_extra = await client.post(
                    "/api/guess/rate",
                    json={"day": "2025-11-15", "card_id": "w_e_tap1", "target": "card", "vote": "up", "user_id": 1},
                )
                assert r_extra.status_code == 422

                # Eval summary counts every rating in totals + account-level counts only (zero PII)
                ev = await client.get("/api/guess/admin/eval-summary?days=1&end_day=2025-11-15")
                assert ev.status_code == 200
                body = ev.json()
                assert body["card_ratings"] == {
                    "total_card_up": 1,
                    "total_card_down": 1,
                    "total_roast_by_face": {
                        "no": 0,
                        "okay": 0,
                        "good": 0,
                        "funny": 0,
                        "too_good": 1,
                    },
                    "total_roast_ratings": 1,
                    "rated_cards": 2,
                    "by_account_level": {
                        "owner": 1,
                        "helper": 0,
                        "other": 1,
                        "signed_out": 1,
                    },
                }
                assert body["today"]["card_ratings"] == [
                    {
                        "card_id": "w_e_tap1",
                        "card_up": 1,
                        "card_down": 1,
                        "roast_no": 0,
                        "roast_okay": 0,
                        "roast_good": 0,
                        "roast_funny": 0,
                        "roast_too_good": 0,
                    },
                    {
                        "card_id": "w_h_chance1",
                        "card_up": 0,
                        "card_down": 0,
                        "roast_no": 0,
                        "roast_okay": 0,
                        "roast_good": 0,
                        "roast_funny": 0,
                        "roast_too_good": 1,
                    },
                ]
                assert "user_id" not in str(body)
                assert "uid-owner" not in str(body)
                assert "owner@example.com" not in str(body)

        agg_rows = db_sess.scalars(
            select(GuessCardRating)
            .where(GuessCardRating.day_pt == day)
            .order_by(GuessCardRating.card_id.asc())
        ).all()
        assert [
            (r.card_id, r.card_up, r.card_down, r.roast_no, r.roast_okay, r.roast_good, r.roast_funny, r.roast_too_good)
            for r in agg_rows
        ] == [
            ("w_e_tap1", 1, 1, 0, 0, 0, 0, 0),
            ("w_h_chance1", 0, 0, 0, 0, 0, 0, 1),
        ]

        user_rows = db_sess.scalars(
            select(GuessCardUserRating)
            .where(GuessCardUserRating.day_pt == day)
            .order_by(GuessCardUserRating.id.asc())
        ).all()
        assert [(r.user_id, r.card_id, r.target, r.vote) for r in user_rows] == [
            (364, "w_e_tap1", "card", "down"),
            (101, "w_h_chance1", "roast", "too_good"),
        ]
    finally:
        app.dependency_overrides.clear()
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_eval_summary_reports_missing_ratings_tables_explicitly(caplog):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            GuessDailyEdition.__table__,
            GuessGroupEntry.__table__,
        ],
    )
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)
    day = date(2025, 11, 15)
    db_sess.add(
        GuessDailyEdition(
            day_pt=day,
            edition_code="DEC006",
            frozen_at=datetime(2025, 11, 15, 16, 0, tzinfo=timezone.utc),
            pack_json={
                "id": day.isoformat(),
                "code": "DEC006",
                "cards": [{"id": "w_e_tap1", "kind": "side", "topic": "Sports", "answer": 72}],
            },
            source_snapshot=[],
        )
    )
    db_sess.commit()

    async def _override():
        yield async_db

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[guess_routes.admin_account_identity] = lambda: 364
    try:
        with (
            patch.dict("os.environ", {"ADMIN_SECRET": "test-secret-14504"}),
            patch("app.routes.guess._admin_user_ids", return_value={364}),
            patch("app.routes.guess._admin_user_emails", return_value=set()),
            caplog.at_level("WARNING", logger="app.routes.guess"),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                res = await client.get(
                    "/api/guess/admin/eval-summary?days=1&end_day=2025-11-15",
                    headers={"Authorization": "Bearer test-secret-14504"},
                )
        assert res.status_code == 200
        body = res.json()
        assert body["ratings_available"] is False
        assert body["ratings_error"] == "table_missing"
        assert body["signed_in_ratings_available"] is False
        assert body["signed_in_ratings_error"] == "table_missing"
        assert any("table_missing" in rec.getMessage() for rec in caplog.records)
    finally:
        app.dependency_overrides.clear()
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_guest_rate_releases_dedupe_slot_on_db_write_failure(monkeypatch):
    engine, db_sess, async_db = _setup_db()
    day = date(2025, 11, 15)
    db_sess.add(
        GuessDailyEdition(
            day_pt=day,
            edition_code="DEC006",
            frozen_at=datetime(2025, 11, 15, 16, 0, tzinfo=timezone.utc),
            pack_json={
                "id": day.isoformat(),
                "code": "DEC006",
                "cards": [{"id": "w_e_tap1", "kind": "side", "topic": "Sports", "answer": 72}],
            },
            source_snapshot=[],
        )
    )
    db_sess.commit()

    async def _override():
        yield async_db

    orig_increment = guess_routes._increment_aggregate_card_rating
    calls = {"n": 0}

    async def _flaky_increment(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient db write error")
        return await orig_increment(*args, **kwargs)

    monkeypatch.setattr(guess_routes, "_increment_aggregate_card_rating", _flaky_increment)
    app.dependency_overrides[get_db_rw] = _override
    app.dependency_overrides[auth_deps.get_optional_user] = lambda: None
    try:
        with patch("app.routes.guess._router_peer_ip", return_value="198.51.100.77"):
            async with AsyncClient(
                transport=ASGITransport(app=app, raise_app_exceptions=False),
                base_url="http://test",
            ) as client:
                r_fail = await client.post(
                    "/api/guess/rate",
                    json={"day": "2025-11-15", "card_id": "w_e_tap1", "target": "card", "vote": "up"},
                )
                assert r_fail.status_code == 500

                # Because the DB write failed, the 24h guest slot was released so retry succeeds:
                r_retry = await client.post(
                    "/api/guess/rate",
                    json={"day": "2025-11-15", "card_id": "w_e_tap1", "target": "card", "vote": "up"},
                )
                assert r_retry.status_code == 200
                assert r_retry.json()["status"] == "recorded"

                # A subsequent tap from the same guest now deduplicates normally:
                r_dup = await client.post(
                    "/api/guess/rate",
                    json={"day": "2025-11-15", "card_id": "w_e_tap1", "target": "card", "vote": "down"},
                )
                assert r_dup.status_code == 200
                assert r_dup.json()["status"] == "already_recorded"

        row = db_sess.scalar(select(GuessCardRating).where(GuessCardRating.day_pt == day))
        assert row is not None and row.card_up == 1 and row.card_down == 0
    finally:
        app.dependency_overrides.clear()
        db_sess.close()
        engine.dispose()
