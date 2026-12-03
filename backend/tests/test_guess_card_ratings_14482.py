"""Tests for #14482 Part 2 — POST /api/guess/rate (Ruling 581: C) and Layer 3 eval counts (#14495)."""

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
async def test_post_guess_rate_records_signed_in_user_and_guest_rows_for_eval_summary(monkeypatch):
    engine, db_sess, async_db = _setup_db()
    day = date(2026, 12, 6)
    db_sess.add_all(
        [
            User(id=101, firebase_uid="uid-helper-1", email="helper1@example.com"),
            User(id=102, firebase_uid="uid-helper-2", email="helper2@example.com"),
            GuessDailyEdition(
                day_pt=day,
                edition_code="DEC006",
                frozen_at=datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc),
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
    frozen_ts = datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc).timestamp()
    monkeypatch.setattr(guess_routes.time, "time", lambda: frozen_ts)
    monkeypatch.setattr(guess_routes, "today_pt", lambda now=None: day)
    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: None)
    monkeypatch.setattr(guess_routes, "_check_admin_secret", lambda *a, **k: None)
    monkeypatch.setattr(guess_routes, "admin_account_identity", lambda: "owner")

    def _verify(token: str):
        mapping = {"tok-101": {"uid": "uid-helper-1"}, "tok-102": {"uid": "uid-helper-2"}}
        return mapping.get(token)

    monkeypatch.setattr(auth_deps, "verify_id_token", _verify)

    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                # 1. Guest vote stores user_id=None
                r_guest = await client.post(
                    "/api/guess/rate",
                    json={"day": "2026-12-06", "card_id": "w_e_tap1", "target": "card", "vote": "up"},
                )
                assert r_guest.status_code == 200
                assert r_guest.json()["status"] == "recorded"

                # Same guest voting again on the same (day, card, target) is deduplicated (1/24h)
                r_guest_dup = await client.post(
                    "/api/guess/rate",
                    json={"day": "2026-12-06", "card_id": "w_e_tap1", "target": "card", "vote": "down"},
                )
                assert r_guest_dup.status_code == 200
                assert r_guest_dup.json()["status"] == "already_recorded"

                # 2. Signed-in helper 1 vote stores user_id=101 (even from same IP as guest above)
                r_u1 = await client.post(
                    "/api/guess/rate",
                    headers={"Authorization": "Bearer tok-101"},
                    json={"day": "2026-12-06", "card_id": "w_e_tap1", "target": "card", "vote": "down"},
                )
                assert r_u1.status_code == 200
                assert r_u1.json()["status"] == "recorded"

                # Signed-in helper 1 voting again — even from a new IP — is deduplicated by user_id
                with patch("app.routes.guess._router_peer_ip", return_value="198.51.100.2"):
                    r_u1_dup = await client.post(
                        "/api/guess/rate",
                        headers={"Authorization": "Bearer tok-101"},
                        json={"day": "2026-12-06", "card_id": "w_e_tap1", "target": "card", "vote": "up"},
                    )
                assert r_u1_dup.status_code == 200
                assert r_u1_dup.json()["status"] == "already_recorded"

                # Signed-in helper 2 voting on the roast stores user_id=102
                r_u2 = await client.post(
                    "/api/guess/rate",
                    headers={"Authorization": "Bearer tok-102"},
                    json={"day": "2026-12-06", "card_id": "w_h_chance1", "target": "roast", "vote": "up"},
                )
                assert r_u2.status_code == 200
                assert r_u2.json()["status"] == "recorded"

                # Tap card has no roast line -> 422
                r_tap_roast = await client.post(
                    "/api/guess/rate",
                    json={"day": "2026-12-06", "card_id": "w_e_tap1", "target": "roast", "vote": "up"},
                )
                assert r_tap_roast.status_code == 422

                # Missing card -> 404
                r_missing = await client.post(
                    "/api/guess/rate",
                    json={"day": "2026-12-06", "card_id": "missing_card", "target": "card", "vote": "up"},
                )
                assert r_missing.status_code == 404

                # Extra field forbidden -> 422
                r_extra = await client.post(
                    "/api/guess/rate",
                    json={"day": "2026-12-06", "card_id": "w_e_tap1", "target": "card", "vote": "up", "user_id": 1},
                )
                assert r_extra.status_code == 422

                # Eval summary aggregates counts with zero user/account fields exposed
                ev = await client.get("/api/guess/admin/eval-summary?days=1&end_day=2026-12-06")
                assert ev.status_code == 200
                body = ev.json()
                assert body["card_ratings"] == {
                    "total_card_up": 1,
                    "total_card_down": 1,
                    "total_roast_up": 1,
                    "total_roast_down": 0,
                    "rated_cards": 2,
                }
                assert body["today"]["card_ratings"] == [
                    {"card_id": "w_e_tap1", "card_up": 1, "card_down": 1, "roast_up": 0, "roast_down": 0},
                    {"card_id": "w_h_chance1", "card_up": 0, "card_down": 0, "roast_up": 1, "roast_down": 0},
                ]
                assert "user_id" not in str(body)
                assert "uid-helper" not in str(body)

        rows = db_sess.scalars(
            select(GuessCardRating)
            .where(GuessCardRating.day_pt == day)
            .order_by(GuessCardRating.id.asc())
        ).all()
        assert [(r.card_id, r.target, r.vote, r.user_id) for r in rows] == [
            ("w_e_tap1", "card", "up", None),
            ("w_e_tap1", "card", "down", 101),
            ("w_h_chance1", "roast", "up", 102),
        ]
    finally:
        app.dependency_overrides.clear()
        db_sess.close()
        engine.dispose()
