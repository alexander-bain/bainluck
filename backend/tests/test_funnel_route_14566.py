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
async def test_funnel_count_rejects_out_of_bounds_inputs_and_writes_nothing():
    """Off-day dates, tailed/non-3-part versions, count != 1, unknown steps, and bad doors fail 422 and write nothing."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[FunnelStepCounter.__table__])
    session_factory = sessionmaker(engine, expire_on_commit=False)

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                for bad_version in (
                    "192.168.1.1",
                    "2130706433",
                    "alice",
                    "Bearer token",
                    "1.0.10-beta1",
                    "1.0",
                    "other",
                ):
                    resp = await client.post(
                        "/api/funnel/count",
                        json={
                            "step": "arrived",
                            "door": "G",
                            "day_pt": "2026-12-04",
                            "app_version": bad_version,
                            "count": 1,
                        },
                    )
                    assert resp.status_code == 422

                for bad_day in ("2026-12-02", "2026-12-06", "2099-01-01"):
                    resp = await client.post(
                        "/api/funnel/count",
                        json={
                            "step": "arrived",
                            "door": "G",
                            "day_pt": bad_day,
                            "app_version": "web",
                            "count": 1,
                        },
                    )
                    assert resp.status_code == 422

                for bad_count in (0, -1, 2, 50):
                    resp = await client.post(
                        "/api/funnel/count",
                        json={
                            "step": "arrived",
                            "door": "G",
                            "day_pt": "2026-12-04",
                            "app_version": "web",
                            "count": bad_count,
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

        with session_factory() as session:
            assert session.scalars(select(FunnelStepCounter)).all() == []
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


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
                                "day_pt": "2026-12-03",
                                "app_version": "web",
                                "count": 1,
                            },
                            {
                                "step": "first_card_answered",
                                "door": "G",
                                "day_pt": "2026-12-04",
                                "app_version": "web",
                                "count": 1,
                            },
                            {
                                "step": "arrived",
                                "door": "E",
                                "day_pt": "2026-12-05",
                                "app_version": "1.0.10",
                                "count": 1,
                            },
                        ]
                    },
                )
                assert r2.status_code == 202
                assert r2.json() == {"accepted": 3, "incremented_total": 3}

                # 12 versions per day cap: seed 10 more versions on 2026-12-04 (already has "web")
                # then send 1.0.12 (12th) and 1.0.13 (overflows to "other").
                for idx in range(1, 11):
                    seed_resp = await client.post(
                        "/api/funnel/count",
                        json={
                            "step": "arrived",
                            "door": "S",
                            "day_pt": "2026-12-04",
                            "app_version": f"1.0.{idx}",
                            "count": 1,
                        },
                    )
                    assert seed_resp.status_code == 202
                twelfth_resp = await client.post(
                    "/api/funnel/count",
                    json={
                        "step": "arrived",
                        "door": "S",
                        "day_pt": "2026-12-04",
                        "app_version": "1.0.12",
                        "count": 1,
                    },
                )
                assert twelfth_resp.status_code == 202
                overflow_resp = await client.post(
                    "/api/funnel/count",
                    json={
                        "step": "arrived",
                        "door": "S",
                        "day_pt": "2026-12-04",
                        "app_version": "1.0.13",
                        "count": 1,
                    },
                )
                assert overflow_resp.status_code == 202

        with session_factory() as session:
            rows = list(session.scalars(select(FunnelStepCounter)).all())
        counts = {(r.door, r.step, r.app_version, r.day_pt): r.count for r in rows}
        assert counts[("G", "arrived", "web", date(2026, 12, 4))] == 1
        assert counts[("G", "arrived", "web", date(2026, 12, 3))] == 1
        assert counts[("G", "first_card_answered", "web", date(2026, 12, 4))] == 1
        assert counts[("E", "arrived", "1.0.10", date(2026, 12, 5))] == 1
        assert counts[("S", "arrived", "1.0.12", date(2026, 12, 4))] == 1
        assert ("S", "arrived", "1.0.13", date(2026, 12, 4)) not in counts
        assert counts[("S", "arrived", "other", date(2026, 12, 4))] == 1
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
                campaigns = {c["campaign"]: c for c in payload["campaigns"]}
                assert set(campaigns.keys()) == {"none"}
                assert campaigns["none"]["totals"]["arrived"] == 15
                assert campaigns["none"]["totals"]["first_follow"] == 3
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_funnel_count_is_not_rate_limit_exempt():
    """Public funnel POST must remain under global IP rate limiting."""
    assert not _is_exempt("/api/funnel/count")


@pytest.mark.asyncio
async def test_funnel_count_normalizes_campaigns_and_splits_summary(monkeypatch):
    """617: A — allowed campaigns stay separated while unknown/blank collapse to 'none'."""
    monkeypatch.setenv("ADMIN_SECRET", "top-secret-admin-value-for-test-only-12345")
    monkeypatch.setenv("ADMIN_USER_EMAILS", "alex@bainluck.com")

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[FunnelStepCounter.__table__])
    session_factory = sessionmaker(engine, expire_on_commit=False)

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    from app.routes import funnel as funnel_route

    app.dependency_overrides[get_db_rw] = _override_db
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[funnel_route.admin_account_identity] = lambda: MagicMock(
        id=1, email="alex@bainluck.com"
    )
    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                r = await client.post(
                    "/api/funnel/count",
                    json={
                        "items": [
                            {"step": "arrived", "door": "G", "day_pt": "2026-12-04", "app_version": "web", "campaign": "family", "count": 1},
                            {"step": "arrived", "door": "G", "day_pt": "2026-12-04", "app_version": "web", "campaign": "POST2", "count": 1},
                            {"step": "arrived", "door": "G", "day_pt": "2026-12-04", "app_version": "web", "campaign": "unexpected-tag", "count": 1},
                            {"step": "arrived", "door": "G", "day_pt": "2026-12-04", "app_version": "web", "campaign": "  ", "count": 1},
                        ]
                    },
                )
                assert r.status_code == 202
                summary = await client.get(
                    "/api/admin/funnel-summary?days=1&end_day=2026-12-04",
                    headers={"Authorization": "Bearer top-secret-admin-value-for-test-only-12345"},
                )
                assert summary.status_code == 200
                by_c = {c["campaign"]: c["totals"]["arrived"] for c in summary.json()["campaigns"]}
                assert by_c == {"family": 1, "post2": 1, "none": 2}
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_funnel_count_accepts_all_18_return_basis_steps_with_closed_6_fields():
    """Fable Done-when test #3: all 18 closed d1_* / back_after_* steps work with 6 fields only."""
    basis_steps = [
        "d1_easy_finished",
        "d1_all_fifteen_finished",
        "d1_back_yes",
        "d1_back_maybe",
        "d1_back_no",
        "d1_reminder_yes",
        "d1_invite_sent",
        "d1_first_follow",
        "d1_account_yes",
        "back_after_easy_finished",
        "back_after_all_fifteen_finished",
        "back_after_back_yes",
        "back_after_back_maybe",
        "back_after_back_no",
        "back_after_reminder_yes",
        "back_after_invite_sent",
        "back_after_first_follow",
        "back_after_account_yes",
    ]
    assert set(basis_steps).issubset(set(FUNNEL_STEPS))

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[FunnelStepCounter.__table__])
    session_factory = sessionmaker(engine, expire_on_commit=False)

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    app.dependency_overrides[get_db_rw] = _override_db
    app.dependency_overrides[get_db] = _override_db
    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                r_ok = await client.post(
                    "/api/funnel/count",
                    json={
                        "items": [
                            {
                                "day_pt": "2026-12-04",
                                "door": "G",
                                "step": step_name,
                                "campaign": "none",
                                "app_version": "web",
                                "count": 1,
                            }
                            for step_name in basis_steps
                        ]
                    },
                )
                assert r_ok.status_code == 202
                assert r_ok.json()["accepted"] == 18

                r_extra = await client.post(
                    "/api/funnel/count",
                    json={
                        "day_pt": "2026-12-04",
                        "door": "G",
                        "step": "d1_back_yes",
                        "campaign": "none",
                        "app_version": "web",
                        "count": 1,
                        "extra_field": "nope",
                    },
                )
                assert r_extra.status_code == 422
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_funnel_count_accepts_bet_check_steps_on_door_g(monkeypatch):
    """#14729 row 9 — bet_check_yes and bet_check_no are closed Door G steps."""
    monkeypatch.setenv("ADMIN_SECRET", "top-secret-admin-value-for-test-only-12345")
    monkeypatch.setenv("ADMIN_USER_EMAILS", "alex@bainluck.com")

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[FunnelStepCounter.__table__])
    session_factory = sessionmaker(engine, expire_on_commit=False)

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    from app.routes import funnel as funnel_route

    app.dependency_overrides[get_db_rw] = _override_db
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[funnel_route.admin_account_identity] = lambda: MagicMock(
        id=1, email="alex@bainluck.com"
    )
    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                r = await client.post(
                    "/api/funnel/count",
                    json={
                        "items": [
                            {"step": "bet_check_yes", "door": "G", "day_pt": "2026-12-04", "app_version": "web", "count": 1},
                            {"step": "bet_check_no", "door": "G", "day_pt": "2026-12-04", "app_version": "web", "count": 1},
                            {"step": "get_app_tap", "door": "G", "day_pt": "2026-12-04", "app_version": "web", "count": 1},
                            {"step": "tell_app", "door": "G", "day_pt": "2026-12-04", "app_version": "web", "count": 1},
                            {"step": "tell_email", "door": "G", "day_pt": "2026-12-04", "app_version": "web", "count": 1},
                            {"step": "tell_none", "door": "G", "day_pt": "2026-12-04", "app_version": "web", "count": 1},
                        ]
                    },
                )
                assert r.status_code == 202
                summary = await client.get(
                    "/api/admin/funnel-summary?days=1&end_day=2026-12-04",
                    headers={"Authorization": "Bearer top-secret-admin-value-for-test-only-12345"},
                )
                assert summary.status_code == 200
                doors = {d["door"]: d["totals"] for d in summary.json()["doors"]}
                assert doors["G"]["bet_check_yes"] == 1
                assert doors["G"]["bet_check_no"] == 1
                assert doors["G"]["get_app_tap"] == 1
                assert doors["G"]["tell_app"] == 1
                assert doors["G"]["tell_email"] == 1
                assert doors["G"]["tell_none"] == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_funnel_count_accepts_and_summarizes_game_tap_steps_15588(monkeypatch):
    """#15588 Slice 1: missing game-screen tap steps are accepted and summarized without DDL."""
    monkeypatch.setenv("ADMIN_SECRET", "top-secret-admin-value-for-test-only-12345")
    new_steps = (
        "start_door_today",
        "start_door_rodeo",
        "start_door_showdown",
        "more_ways_door_rodeo",
        "more_ways_door_showdown",
        "sign_in_gate_apple",
        "sign_in_gate_google",
        "board_open",
        "showdown_start",
        "showdown_finish",
        "check_in_length_shorter",
        "check_in_length_right",
        "check_in_length_longer",
        "check_in_difficulty_easier",
        "check_in_difficulty_right",
        "check_in_difficulty_harder",
    )
    for step in new_steps:
        assert step in FUNNEL_STEPS

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[FunnelStepCounter.__table__])
    session_factory = sessionmaker(engine, expire_on_commit=False)

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    from app.routes import funnel as funnel_route

    app.dependency_overrides[get_db_rw] = _override_db
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[funnel_route.admin_account_identity] = lambda: MagicMock(
        id=1, email="alex@bainluck.com"
    )
    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                r = await client.post(
                    "/api/funnel/count",
                    json={
                        "items": [
                            {
                                "step": step,
                                "door": "G",
                                "day_pt": "2026-12-04",
                                "app_version": "web",
                                "count": 1,
                            }
                            for step in new_steps
                        ]
                    },
                )
                assert r.status_code == 202
                summary = await client.get(
                    "/api/admin/funnel-summary?days=1&end_day=2026-12-04",
                    headers={"Authorization": "Bearer top-secret-admin-value-for-test-only-12345"},
                )
                assert summary.status_code == 200
                doors = {d["door"]: d["totals"] for d in summary.json()["doors"]}
                for step in new_steps:
                    assert doors["G"][step] == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
