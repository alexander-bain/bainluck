"""Verify DELETE /api/auth/me strips user:<id> from RankingGrade.grader (#14679 follow-up)."""

from datetime import datetime, timezone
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
    DurableStateSnapshot,
    FuturesMarket,
    FuturesOutcome,
    GuessCardUserRating,
    GuessGroupEntry,
    GuessReturnUserForecast,
    GuessUserAnswer,
    GuessUserGame,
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
from app.utils import cu_label_inbox as inbox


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
    """Deleting an account rewrites RankingGrade.grader from user:<id> to deleted:<12-hex>."""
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
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
        GuessGroupEntry.__table__,
        GuessCardUserRating.__table__,
        GuessReturnUserForecast.__table__,
        GuessUserGame.__table__,
        GuessUserAnswer.__table__,
        PredictionChallenge.__table__,
        BugReport.__table__,
        SearchQueryLog.__table__,
        RankingGrade.__table__,
        DurableStateSnapshot.__table__,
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
                    note="Ordinary review",
                ),
                RankingGrade(
                    id=2,
                    slate_id="slate-1",
                    surface="daily",
                    grader="user:99",
                    expert=False,
                    position=2,
                    item_key="card-a",
                    grade="shareable",
                ),
                RankingGrade(
                    id=3,
                    slate_id="slate-1",
                    surface="daily",
                    grader="staff-reviewer",
                    expert=True,
                    position=3,
                    item_key="card-c",
                    grade="neither",
                ),
            ]
        )
        for i, (surface, uid) in enumerate(
            [(inbox.SURFACE, 42), (inbox.PASS, 42), (inbox.SURFACE, 420)], start=4
        ):
            s.add(
                RankingGrade(
                    id=i,
                    slate_id=f"{inbox.PREFIX}example",
                    surface=surface,
                    grader=f"user:{uid}",
                    expert=False,
                    position=i,
                    item_key=f"sample-{i}",
                    grade="shareable",
                    note=f"Private search {i}",
                )
            )
        for identity in (f"{inbox.ROOT}42", f"{inbox.ROOT}420", "other:42"):
            s.add(
                DurableStateSnapshot(
                    identity=identity,
                    schema_version="example",
                    generation=1,
                    generated_at=datetime.now(timezone.utc),
                    payload={"signals": {}},
                    checksum="0" * 64,
                )
            )
        s.add(
            User(
                id=101,
                firebase_uid="fb-101",
                email="noanswers@example.com",
                display_name="No Answers",
                access_level="labeler",
            )
        )
        s.commit()

    current_uid = {"id": 42}

    async def _override_rw():
        with session_factory() as s:
            try:
                yield _SyncAsyncSession(s)
                s.commit()
            except Exception:
                s.rollback()
                raise

    app.dependency_overrides[get_db_rw] = _override_rw
    app.dependency_overrides[get_current_user] = lambda: MagicMock(id=current_uid["id"])
    try:
        with (
            patch("app.services.apple_account_grant.delete_firebase_user"),
            patch("app.main.init_db", new_callable=AsyncMock),
            patch(
                "app.routes.auth.secrets.token_hex",
                side_effect=["a1b2c3d4e5f6", "112233445566", "abcdef012345"],
            ),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.request(
                    "DELETE", "/api/auth/me", json={"manual_if_missing": True}
                )
                assert resp.status_code == 200
                assert resp.json() == {"status": "deleted"}

                current_uid["id"] = 99
                resp2 = await client.request(
                    "DELETE", "/api/auth/me", json={"manual_if_missing": True}
                )
                assert resp2.status_code == 200
                assert resp2.json() == {"status": "deleted"}

                # Account with zero RankingGrade rows deletes cleanly as before.
                current_uid["id"] = 101
                resp3 = await client.request(
                    "DELETE", "/api/auth/me", json={"manual_if_missing": True}
                )
                assert resp3.status_code == 200
                assert resp3.json() == {"status": "deleted"}

        with session_factory() as s:
            assert s.scalar(select(User).where(User.id == 42)) is None
            assert s.scalar(select(User).where(User.id == 99)) is None
            assert s.scalar(select(User).where(User.id == 101)) is None

            rows_by_id = {r.id: r for r in s.scalars(select(RankingGrade)).all()}
            g1 = rows_by_id[1].grader
            g2 = rows_by_id[2].grader
            g3 = rows_by_id[3].grader

            assert g1 == "deleted:a1b2c3d4e5f6"
            assert g2 == "deleted:112233445566"
            assert len(g1) <= 40 and len(g2) <= 40
            assert g1 != g2
            assert g1 != "deleted_user" and g2 != "deleted_user"
            assert g3 == "staff-reviewer"
            assert rows_by_id[1].note == "Ordinary review"
            for i in (4, 5):
                assert rows_by_id[i].grader == g1
                assert rows_by_id[i].note is None
                assert rows_by_id[i].grade == "shareable"
            assert rows_by_id[6].grader == "user:420"
            assert rows_by_id[6].note == "Private search 6"
            assert set(s.scalars(select(DurableStateSnapshot.identity))) == {
                f"{inbox.ROOT}420",
                "other:42",
            }
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
