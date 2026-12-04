"""Tests for #14505 Piece 3 (569: A) — identifier-free Day-N return count ping and admin read."""

from __future__ import annotations

import importlib.util
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import Base, GuessReturnCount
from app.routes import guess as guess_routes
from app.services.database import get_db, get_db_rw

_FIXED_TODAY = date(2025, 11, 15)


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

    async def execute(self, statement, params=None):
        return self._session.execute(statement, params or {})

    async def scalar(self, statement):
        return self._session.scalar(statement)

    async def scalars(self, statement):
        return self._session.scalars(statement)


def _setup_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[GuessReturnCount.__table__])
    sess = sessionmaker(bind=engine)()
    return engine, sess, _SyncAsyncSession(sess)


@pytest.fixture(autouse=True)
def _pin_today_pt(monkeypatch):
    monkeypatch.setattr(guess_routes, "today_pt", lambda: _FIXED_TODAY)


def test_guess_return_count_table_has_zero_identifying_columns_and_pg_upsert_compiles():
    col_names = tuple(c.name for c in GuessReturnCount.__table__.columns)
    assert col_names == ("first_played_date", "day_n", "event", "count", "updated_at")
    for forbidden in ("user_id", "device_id", "install_id", "ip", "session_id", "email", "nickname"):
        assert forbidden not in col_names

    stmt = guess_routes._build_return_count_pg_upsert(
        first_played_date=date(2025, 11, 10),
        day_n=5,
        event="daily_game_played",
        now_utc=datetime(2025, 11, 15, 12, 0, tzinfo=timezone.utc),
    )
    compiled = str(stmt.compile(dialect=postgresql.dialect()))
    assert "INSERT INTO guess_return_counts" in compiled
    assert "ON CONFLICT (first_played_date, day_n, event) DO UPDATE" in compiled
    assert "guess_return_counts.count + " in compiled


def test_alembic_migration_file_chains_cleanly_off_guess_card_ratings():
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "guess_return_counts_14505.py"
    )
    spec = importlib.util.spec_from_file_location("guess_return_counts_14505", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert len(mod.revision) <= 32
    assert mod.revision == "guess_return_counts_14505"
    assert mod.down_revision == "guess_card_ratings_14482"


@pytest.mark.asyncio
async def test_return_ping_adds_to_counter_by_first_played_date_and_day_n():
    _, db_sess, async_db = _setup_db()

    async def _override():
        yield async_db

    app.dependency_overrides[get_db_rw] = _override
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r1 = await client.post(
                "/api/guess/return-ping",
                json={"first_played_date": "2025-11-10", "day_n": 5, "event": "daily_game_played"},
            )
            r2 = await client.post(
                "/api/guess/return-ping",
                json={"first_played_date": "2025-11-10", "day_n": 5, "event": "daily_game_played"},
            )
            r3 = await client.post(
                "/api/guess/return-ping",
                json={"first_played_date": "2025-11-14", "day_n": 1, "event": "daily_game_played"},
            )
            r4 = await client.post(
                "/api/guess/return-ping",
                json={"first_played_date": "2025-11-15", "day_n": 0, "event": "daily_game_played"},
            )

        assert r1.status_code == 200 and r1.json() == {"ok": True}
        assert r2.status_code == 200 and r2.json() == {"ok": True}
        assert r3.status_code == 200 and r3.json() == {"ok": True}
        assert r4.status_code == 200 and r4.json() == {"ok": True}

        rows = db_sess.scalars(select(GuessReturnCount)).all()
        counts = {(r.first_played_date.isoformat(), r.day_n, r.event): r.count for r in rows}
        assert counts == {
            ("2025-11-10", 5, "daily_game_played"): 2,
            ("2025-11-14", 1, "daily_game_played"): 1,
            ("2025-11-15", 0, "daily_game_played"): 1,
        }
    finally:
        app.dependency_overrides.clear()
        db_sess.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_key,bad_val",
    [
        ("user_id", 123),
        ("device_id", "dev-1"),
        ("install_id", "inst-1"),
        ("idfa", "00000000-0000-0000-0000-000000000000"),
        ("idfv", "11111111-1111-1111-1111-111111111111"),
        ("email", "player@example.com"),
        ("nickname", "Alex"),
        ("ip", "1.2.3.4"),
        ("ip_address", "1.2.3.4"),
        ("session_id", "sess-1"),
        ("token", "tok-1"),
        ("firebase_uid", "uid-1"),
        ("extra", "anything"),
    ],
)
async def test_return_ping_refuses_any_person_identifying_or_extra_body_key(bad_key, bad_val):
    _, db_sess, async_db = _setup_db()

    async def _override():
        yield async_db

    app.dependency_overrides[get_db_rw] = _override
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/guess/return-ping",
                json={
                    "first_played_date": "2025-11-15",
                    "day_n": 0,
                    "event": "daily_game_played",
                    bad_key: bad_val,
                },
            )
        assert resp.status_code == 422
        assert db_sess.scalars(select(GuessReturnCount)).all() == []
    finally:
        app.dependency_overrides.clear()
        db_sess.close()


@pytest.mark.asyncio
async def test_return_ping_refuses_query_params_identity_headers_and_bad_values():
    _, db_sess, async_db = _setup_db()

    async def _override():
        yield async_db

    app.dependency_overrides[get_db_rw] = _override
    base_payload = {"first_played_date": "2025-11-15", "day_n": 0, "event": "daily_game_played"}
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_query = await client.post("/api/guess/return-ping?user_id=9", json=base_payload)
            assert r_query.status_code == 422

            for header_name in ("Authorization", "Cookie", "X-Device-Id", "X-User-Id", "X-Install-Id"):
                r_hdr = await client.post(
                    "/api/guess/return-ping",
                    json=base_payload,
                    headers={header_name: "secret-or-id"},
                )
                assert r_hdr.status_code == 422, f"Expected 422 when {header_name} sent"

            r_bool = await client.post(
                "/api/guess/return-ping",
                json={"first_played_date": "2025-11-15", "day_n": True, "event": "daily_game_played"},
            )
            assert r_bool.status_code == 422

            r_neg = await client.post(
                "/api/guess/return-ping",
                json={"first_played_date": "2025-11-15", "day_n": -1, "event": "daily_game_played"},
            )
            assert r_neg.status_code == 422

            r_evt = await client.post(
                "/api/guess/return-ping",
                json={"first_played_date": "2025-11-15", "day_n": 0, "event": "other_event"},
            )
            assert r_evt.status_code == 422

            r_future = await client.post(
                "/api/guess/return-ping",
                json={"first_played_date": "2025-12-01", "day_n": 0, "event": "daily_game_played"},
            )
            assert r_future.status_code == 422

        assert db_sess.scalars(select(GuessReturnCount)).all() == []
    finally:
        app.dependency_overrides.clear()
        db_sess.close()


@pytest.mark.asyncio
async def test_return_ping_refuses_day_n_not_matching_calendar_with_nothing_written():
    _, db_sess, async_db = _setup_db()

    async def _override():
        yield async_db

    app.dependency_overrides[get_db_rw] = _override
    bad_payloads = [
        {"first_played_date": "2025-11-14", "day_n": 400, "event": "daily_game_played"},
        {"first_played_date": "2025-11-10", "day_n": 0, "event": "daily_game_played"},
        {"first_played_date": "2025-11-10", "day_n": 3, "event": "daily_game_played"},
        {"first_played_date": "2025-11-10", "day_n": 7, "event": "daily_game_played"},
        {"first_played_date": "2025-11-15", "day_n": 2, "event": "daily_game_played"},
    ]
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for body in bad_payloads:
                resp = await client.post("/api/guess/return-ping", json=body)
                assert resp.status_code == 422, f"Expected 422 for {body}"

        assert db_sess.scalars(select(GuessReturnCount)).all() == []
    finally:
        app.dependency_overrides.clear()
        db_sess.close()


@pytest.mark.asyncio
async def test_return_ping_counts_yesterdays_ping_arriving_just_after_midnight():
    _, db_sess, async_db = _setup_db()

    async def _override():
        yield async_db

    app.dependency_overrides[get_db_rw] = _override
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_yesterday_start = await client.post(
                "/api/guess/return-ping",
                json={"first_played_date": "2025-11-14", "day_n": 0, "event": "daily_game_played"},
            )
            r_yesterday_day4 = await client.post(
                "/api/guess/return-ping",
                json={"first_played_date": "2025-11-10", "day_n": 4, "event": "daily_game_played"},
            )

        assert r_yesterday_start.status_code == 200 and r_yesterday_start.json() == {"ok": True}
        assert r_yesterday_day4.status_code == 200 and r_yesterday_day4.json() == {"ok": True}

        rows = db_sess.scalars(select(GuessReturnCount)).all()
        counts = {(r.first_played_date.isoformat(), r.day_n, r.event): r.count for r in rows}
        assert counts == {
            ("2025-11-14", 0, "daily_game_played"): 1,
            ("2025-11-10", 4, "daily_game_played"): 1,
        }
    finally:
        app.dependency_overrides.clear()
        db_sess.close()


@pytest.mark.asyncio
async def test_admin_return_counts_requires_auth_and_returns_aggregates(monkeypatch):
    _, db_sess, async_db = _setup_db()
    db_sess.add_all(
        [
            GuessReturnCount(
                first_played_date=date(2025, 11, 10),
                day_n=0,
                event="daily_game_played",
                count=12,
                updated_at=datetime(2025, 11, 15, 12, 0, tzinfo=timezone.utc),
            ),
            GuessReturnCount(
                first_played_date=date(2025, 11, 10),
                day_n=5,
                event="daily_game_played",
                count=4,
                updated_at=datetime(2025, 11, 15, 12, 5, tzinfo=timezone.utc),
            ),
        ]
    )
    db_sess.commit()

    async def _override():
        yield async_db

    monkeypatch.setenv("ADMIN_TOKEN", "test-secret-123")
    app.dependency_overrides[get_db] = _override
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            unauth = await client.get("/api/guess/admin/return-counts")
            assert unauth.status_code in (401, 403)

            qs_secret = await client.get("/api/guess/admin/return-counts?secret=test-secret-123")
            assert qs_secret.status_code in (401, 403)

            bearer_plus_qs = await client.get(
                "/api/guess/admin/return-counts?secret=test-secret-123",
                headers={"Authorization": "Bearer test-secret-123"},
            )
            assert bearer_plus_qs.status_code == 403

            authed = await client.get(
                "/api/guess/admin/return-counts?days=10",
                headers={"Authorization": "Bearer test-secret-123"},
            )
        assert authed.status_code == 200
        body = authed.json()
        assert body["authorized"] is True
        assert body["available"] is True
        assert body["total_count"] == 16
        assert [
            (r["first_played_date"], r["day_n"], r["event"], r["count"])
            for r in body["rows"]
        ] == [
            ("2025-11-10", 0, "daily_game_played", 12),
            ("2025-11-10", 5, "daily_game_played", 4),
        ]
    finally:
        app.dependency_overrides.clear()
        db_sess.close()
