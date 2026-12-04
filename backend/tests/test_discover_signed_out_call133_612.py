"""Decision 612 / Call 133 — signed-out POST /api/feed/interactions drops likes and dismissals."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.dependencies.auth import get_optional_user
from app.main import app
from app.models.models import Base, DiscoverInteraction, User
from app.services.database import get_db_rw


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    def add_all(self, instances):
        self._session.add_all(instances)

    async def commit(self):
        self._session.commit()


@pytest.mark.asyncio
async def test_signed_out_discover_likes_and_dismissals_not_stored_against_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[User.__table__, DiscoverInteraction.__table__])
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)

    app.dependency_overrides[get_db_rw] = lambda: async_db
    try:
        # 1. Signed-out likes/dismissals alone -> 0 rows stored, session_id never carries them
        app.dependency_overrides[get_optional_user] = lambda: None
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_prefs_only = await client.post(
                "/api/feed/interactions",
                json={
                    "interactions": [
                        {"action": "like", "item_type": "futures", "item_id": "10", "surface": "web"},
                        {"action": "unlike", "item_type": "futures", "item_id": "11", "surface": "web"},
                        {"action": "dismiss", "item_type": "event", "item_id": "12", "surface": "web"},
                    ]
                },
                headers={"x-session-id": "anon-session-612"},
            )
            assert r_prefs_only.status_code == 200
            assert r_prefs_only.json() == {"status": "ok", "recorded": 0}
            assert db_sess.query(DiscoverInteraction).count() == 0

            # 2. Mixed batch while signed out -> keeps plain counts (impression/detail_click), drops like/unlike/dismiss
            r_mixed = await client.post(
                "/api/feed/interactions",
                json={
                    "interactions": [
                        {"action": "impression", "item_type": "futures", "item_id": "20", "surface": "web"},
                        {"action": "detail_click", "item_type": "futures", "item_id": "20", "surface": "web"},
                        {"action": "like", "item_type": "futures", "item_id": "21", "surface": "web"},
                        {"action": "unlike", "item_type": "event", "item_id": "22", "surface": "web"},
                        {"action": "dismiss", "item_type": "event", "item_id": "23", "surface": "web"},
                    ]
                },
                headers={"x-session-id": "anon-session-612"},
            )
            assert r_mixed.status_code == 200
            assert r_mixed.json() == {"status": "ok", "recorded": 2}

        anon_rows = db_sess.query(DiscoverInteraction).all()
        assert [r.action for r in anon_rows] == ["impression", "detail_click"]

        # 3. Signed-in reader -> likes/dismissals record against user_id
        app.dependency_overrides[get_optional_user] = lambda: SimpleNamespace(id=77)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_auth = await client.post(
                "/api/feed/interactions",
                json={
                    "interactions": [
                        {"action": "like", "item_type": "futures", "item_id": "30", "surface": "web"},
                        {"action": "unlike", "item_type": "event", "item_id": "31", "surface": "web"},
                        {"action": "dismiss", "item_type": "event", "item_id": "32", "surface": "web"},
                    ]
                },
                headers={"x-session-id": "auth-session-612"},
            )
            assert r_auth.status_code == 200
            assert r_auth.json() == {"status": "ok", "recorded": 3}

        auth_rows = db_sess.query(DiscoverInteraction).filter_by(user_id=77).all()
        assert sorted(r.action for r in auth_rows) == ["dismiss", "like", "unlike"]
    finally:
        app.dependency_overrides.clear()
        db_sess.close()
        engine.dispose()
