"""Tests for #14482 Part 2 — POST /api/guess/rate and Layer 3 counts in eval-summary (#14495)."""

from __future__ import annotations

import contextlib
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import GuessCardRating, GuessDailyEdition, GuessGroupEntry
from app.routes import guess as guess_routes
from app.services.database import get_db, get_db_rw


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
    GuessDailyEdition.__table__.create(engine)
    GuessGroupEntry.__table__.create(engine)
    GuessCardRating.__table__.create(engine)
    sess = sessionmaker(bind=engine)()
    return engine, sess, _SyncAsyncSession(sess)


@pytest.fixture(autouse=True)
def _clear_rate_limits():
    guess_routes._reset_rate_limits_for_tests()
    yield
    guess_routes._reset_rate_limits_for_tests()


@pytest.mark.asyncio
async def test_post_guess_rate_records_card_and_roast_counts_and_feeds_eval_summary(monkeypatch):
    engine, db_sess, async_db = _setup_db()
    day = date(2026, 12, 6)
    db_sess.add(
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
        )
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

    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                r1 = await client.post(
                    "/api/guess/rate",
                    json={"day": "2026-12-06", "card_id": "w_e_tap1", "target": "card", "vote": "up"},
                )
                assert r1.status_code == 200
                assert r1.json()["status"] == "recorded"

                # Same reader voting on the same (day, card, target) is deduplicated (limit 1/24h)
                r1_dup = await client.post(
                    "/api/guess/rate",
                    json={"day": "2026-12-06", "card_id": "w_e_tap1", "target": "card", "vote": "up"},
                )
                assert r1_dup.status_code == 200
                assert r1_dup.json()["status"] == "already_recorded"

                # A second reader (different client address) still increments card_down cleanly
                with patch("app.routes.guess._router_peer_ip", return_value="198.51.100.2"):
                    r2 = await client.post(
                        "/api/guess/rate",
                        json={"day": "2026-12-06", "card_id": "w_e_tap1", "target": "card", "vote": "down"},
                    )
                assert r2.status_code == 200
                assert r2.json()["status"] == "recorded"

                r3 = await client.post(
                    "/api/guess/rate",
                    json={"day": "2026-12-06", "card_id": "w_h_chance1", "target": "roast", "vote": "up"},
                )
                assert r3.status_code == 200
                assert r3.json()["status"] == "recorded"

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

                # Eval summary includes Layer 3 per-card counts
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

        row = db_sess.scalar(
            select(GuessCardRating).where(
                GuessCardRating.day_pt == day,
                GuessCardRating.card_id == "w_e_tap1",
            )
        )
        assert row is not None
        assert row.card_up == 1
        assert row.card_down == 1
        assert row.roast_up == 0
    finally:
        app.dependency_overrides.clear()
        db_sess.close()
        engine.dispose()
