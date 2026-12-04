"""Verify DELETE /api/auth/me strips user:<id> from RankingGrade.grader (#14679 follow-up)."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(element, compiler, **kw):
    return "TEXT"


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(element, compiler, **kw):
    return "TEXT"


@compiles(UUID, "sqlite")
def _compile_uuid_sqlite(element, compiler, **kw):
    return "VARCHAR(36)"

from app.dependencies.auth import get_current_user
from app.main import app
from app.models.activitykit import ActivityKitRegistration
from app.models.models import (
    Base,
    BugReport,
    DeviceToken,
    DiscoverInteraction,
    GuessCardUserRating,
    OscarsPoolMember,
    PredictionChallenge,
    RankingGrade,
    SearchQueryLog,
    User,
    UserFavorite,
    UserPin,
    UserPrediction,
    UserPreference,
    UserSeenMarket,
)
from app.models.push_device import PushDevice
from app.services.database import get_db_rw


class _SyncAsyncSession:
    """Minimal AsyncSession adapter over in-memory SQLite for delete_account tests."""

    def __init__(self, session):
        self._s = session

    def __contains__(self, instance):
        return instance in self._s

    def expunge(self, instance):
        self._s.expunge(instance)

    async def execute(self, stmt, *args, **kwargs):
        return self._s.execute(stmt, *args, **kwargs)

    async def scalar(self, stmt, *args, **kwargs):
        return self._s.scalar(stmt, *args, **kwargs)

    async def scalars(self, stmt, *args, **kwargs):
        return self._s.scalars(stmt, *args, **kwargs)

    async def commit(self):
        self._s.commit()

    async def rollback(self):
        self._s.rollback()


@pytest.mark.asyncio
async def test_delete_account_deidentifies_helper_ranking_grades():
    """Deleting an account rewrites RankingGrade.grader from user:<id> to deleted_user."""
    engine = create_engine("sqlite:///:memory:")
    tables = [
        User.__table__,
        ActivityKitRegistration.__table__,
        PushDevice.__table__,
        UserPreference.__table__,
        UserPin.__table__,
        UserFavorite.__table__,
        DeviceToken.__table__,
        OscarsPoolMember.__table__,
        UserPrediction.__table__,
        UserSeenMarket.__table__,
        DiscoverInteraction.__table__,
        GuessCardUserRating.__table__,
        PredictionChallenge.__table__,
        BugReport.__table__,
        SearchQueryLog.__table__,
        RankingGrade.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)
    session_factory = sessionmaker(engine, expire_on_commit=False)

    with session_factory() as s:
        s.add(
            User(
                id=42,
                firebase_uid="fb-42",
                email="helper@example.com",
                display_name="Helper",
                access_level="labeler",
            )
        )
        s.add(
            User(
                id=99,
                firebase_uid="fb-99",
                email="other@example.com",
                display_name="Other",
                access_level="labeler",
            )
        )
        s.add_all(
            [
                RankingGrade(
                    id=1,
                    slate_id="slate-1",
                    surface="daily",
                    grader="user:42",
                    expert=False,
                    position=1,
                    item_key="card-a",
                    grade="interesting",
                ),
                RankingGrade(
                    id=2,
                    slate_id="slate-1",
                    surface="daily",
                    grader="user:99",
                    expert=False,
                    position=2,
                    item_key="card-b",
                    grade="shareable",
                ),
                RankingGrade(
                    id=3,
                    slate_id="slate-1",
                    surface="daily",
                    grader="alex",
                    expert=True,
                    position=3,
                    item_key="card-c",
                    grade="neither",
                ),
            ]
        )
        s.commit()

    async def _override_rw():
        with session_factory() as s:
            try:
                yield _SyncAsyncSession(s)
                s.commit()
            except Exception:
                s.rollback()
                raise

    dummy_user = MagicMock(id=42)
    app.dependency_overrides[get_db_rw] = _override_rw
    app.dependency_overrides[get_current_user] = lambda: dummy_user
    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.delete("/api/auth/me")
                assert resp.status_code == 200
                assert resp.json() == {"status": "deleted"}

        with session_factory() as s:
            remaining_user_42 = s.scalar(select(User).where(User.id == 42))
            assert remaining_user_42 is None

            grades = {
                r.item_key: r.grader
                for r in s.scalars(select(RankingGrade)).all()
            }
            assert grades == {
                "card-a": "deleted_user",
                "card-b": "user:99",
                "card-c": "alex",
            }
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
