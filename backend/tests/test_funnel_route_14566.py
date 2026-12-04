"""Tests for #14566 (Ruling 608: A) anonymous aggregate funnel counter route."""

from __future__ import annotations

from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import FunnelStepCounter
from app.routes.funnel import FUNNEL_DOORS, FUNNEL_STEPS
from app.services import get_db, get_db_rw
from app.services.database import Base
from app.utils.rate_limit import _is_exempt


@pytest.fixture(autouse=True)
def _freeze_funnel_clock(monkeypatch):
    from app.routes import funnel as _funnel_mod

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            base = datetime(2026, 12, 4, 20, 0, 0, tzinfo=timezone.utc)
            return base.astimezone(tz) if tz is not None else base.replace(tzinfo=None)

    monkeypatch.setattr(_funnel_mod, "datetime", _FrozenDatetime)


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    def get_bind(self):
        return self._session.get_bind()

    def add(self, instance):
        self._session.add(instance)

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


@pytest.mark.parametrize(
    "forbidden_key,forbidden_value",
    [
        ("user_id", 42),
        ("device_id", "dev-123"),
        ("session_id", "sess-abc"),
        ("ip", "1.2.3.4"),
        ("card_id", "easy-1"),
        ("answer", "YES"),
        ("group_code", "ABC123"),
    ],
)
@pytest.mark.asyncio
async def test_funnel_count_rejects_forbidden_fields(forbidden_key: str, forbidden_value):
    """Count requests carrying identity, IP, session, card, or answer fields fail 422."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        single_resp = await client.post(
            "/api/funnel/count",
            json={
                "step": "arrived",
                "door": "G",
                "day_pt": "2026-12-04",
                "app_version": "web",
                forbidden_key: forbidden_value,
            },
        )
        assert single_resp.status_code == 422

        batch_resp = await client.post(
            "/api/funnel/count",
            json={
                "items": [
                    {
                        "step": "arrived",
                        "door": "G",
                        "day_pt": "2026-12-04",
                        "app_version": "web",
                        forbidden_key: forbidden_value,
                    }
                ]
            },
        )
        assert batch_resp.status_code == 422


@pytest.mark.asyncio
async def test_funnel_count_rejects_hostile_versions_and_unknown_steps():
    """Hostile IP/text app_version, unknown steps, and bad doors are refused 422."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for bad_version in ("192.168.1.1", "2130706433", "alice", "Bearer token"):
            resp = await client.post(
                "/api/funnel/count",
                json={
                    "step": "arrived",
                    "door": "G",
                    "day_pt": "2026-12-04",
                    "app_version": bad_version,
                },
            )
            assert resp.status_code == 422

        bad_step = await client.post(
            "/api/funnel/count",
            json={
                "step": "typed_search_nba",
                "door": "S",
                "day_pt": "2026-12-04",
                "app_version": "1.0.10",
            },
        )
        assert bad_step.status_code == 422

        bad_door = await client.post(
            "/api/funnel/count",
            json={
                "step": "arrived",
                "door": "Z",
                "day_pt": "2026-12-04",
                "app_version": "1.0.10",
            },
        )
        assert bad_door.status_code == 422


@pytest.mark.asyncio
async def test_funnel_count_increments_aggregate_rows_without_per_request_rows():
    """Repeated count posts update one aggregate row and never write per-request rows."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[FunnelStepCounter.__table__])
    session_factory = sessionmaker(engine, expire_on_commit=False)

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    col_names = {col.name for col in FunnelStepCounter.__table__.columns}
    for banned in ("user_id", "device_id", "session_id", "ip", "ip_address", "card_id", "answer"):
        assert banned not in col_names

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                r1 = await client.post(
                    "/api/funnel/count",
                    headers={"X-Forwarded-For": "203.0.113.55", "Cookie": "sid=secret"},
                    json={
                        "step": "arrived",
                        "door": "G",
                        "day_pt": "2026-12-04",
                        "app_version": "web",
                    },
                )
                assert r1.status_code == 202

                r2 = await client.post(
                    "/api/funnel/count",
                    json={
                        "items": [
                            {
                                "step": "arrived",
                                "door": "G",
                                "day_pt": "2026-12-04",
                                "app_version": "web",
                                "count": 2,
                            },
                            {
                                "step": "first_card_answered",
                                "door": "G",
                                "day_pt": "2026-12-04",
                                "app_version": "web",
                            },
                            {
                                "step": "arrived",
                                "door": "E",
                                "day_pt": "2026-12-04",
                                "app_version": "1.0.10",
                            },
                        ]
                    },
                )
                assert r2.status_code == 202
                assert r2.json() == {"accepted": 3, "incremented_total": 4}

        with session_factory() as session:
            rows = list(session.scalars(select(FunnelStepCounter)).all())
        assert len(rows) == 3
        counts = {(r.door, r.step, r.app_version, r.day_pt): r.count for r in rows}
        assert counts[("G", "arrived", "web", date(2026, 12, 4))] == 3
        assert counts[("G", "first_card_answered", "web", date(2026, 12, 4))] == 1
        assert counts[("E", "arrived", "1.0.10", date(2026, 12, 4))] == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_funnel_summary_requires_admin_and_returns_door_breakdown(monkeypatch):
    """Morning summary rejects query secrets / non-admins and aggregates per door."""
    monkeypatch.setenv("ADMIN_SECRET", "top-secret-admin-value-for-test-only-12345")
    monkeypatch.setenv("ADMIN_USER_EMAILS", "alex@bainluck.com")

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[FunnelStepCounter.__table__])
    session_factory = sessionmaker(engine, expire_on_commit=False)
    with session_factory() as session:
        session.add_all(
            [
                FunnelStepCounter(
                    day_pt=date(2026, 12, 4),
                    door="G",
                    step="arrived",
                    app_version="web",
                    count=10,
                    updated_at=datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc),
                ),
                FunnelStepCounter(
                    day_pt=date(2026, 12, 4),
                    door="G",
                    step="arrived",
                    app_version="1.0.10",
                    count=5,
                    updated_at=datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc),
                ),
                FunnelStepCounter(
                    day_pt=date(2026, 12, 4),
                    door="S",
                    step="first_follow",
                    app_version="1.0.10",
                    count=3,
                    updated_at=datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc),
                ),
            ]
        )
        session.commit()

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    from app.routes import funnel as funnel_route

    app.dependency_overrides[get_db] = _override_db
    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                unauth = await client.get("/api/admin/funnel-summary")
                assert unauth.status_code in (401, 403)

                app.dependency_overrides[funnel_route.admin_account_identity] = lambda: MagicMock(
                    id=1, email="alex@bainluck.com"
                )
                query_secret = await client.get(
                    "/api/admin/funnel-summary?secret=top-secret-admin-value-for-test-only-12345",
                    headers={"Authorization": "Bearer top-secret-admin-value-for-test-only-12345"},
                )
                assert query_secret.status_code == 403

                ok = await client.get(
                    "/api/admin/funnel-summary?days=2&end_day=2026-12-04",
                    headers={"Authorization": "Bearer top-secret-admin-value-for-test-only-12345"},
                )
                assert ok.status_code == 200
                payload = ok.json()
                assert payload["available"] is True
                assert payload["steps"] == list(FUNNEL_STEPS)
                doors = {d["door"]: d for d in payload["doors"]}
                assert list(doors.keys()) == list(FUNNEL_DOORS)
                assert doors["G"]["totals"]["arrived"] == 15
                assert doors["S"]["totals"]["first_follow"] == 3
                assert doors["E"]["totals"]["arrived"] == 0
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_funnel_count_is_not_rate_limit_exempt():
    """Public funnel POST must remain under global IP rate limiting."""
    assert not _is_exempt("/api/funnel/count")
