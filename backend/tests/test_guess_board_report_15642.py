"""Guard tests for #15642 Call 366: board report (807: A) and account-delete hide (808: A).

All names and data in this file are strictly made-up.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import (
    Base,
    BugReport,
    DurableStateSnapshot,
    GuessDailyEdition,
    GuessGroupEntry,
    GuessUserGame,
    RankingGrade,
    User,
)
from app.routes import auth as auth_routes
from app.routes import guess as guess_routes
from app.services.database import get_db, get_db_rw


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(_type, _compiler, **_kw):
    return "TEXT"


def _build_synthetic_pack(day: date) -> dict:
    cards: list[dict] = []
    for i in range(1, 6):
        cards.append({"id": f"e{i}", "kind": "side", "topic": "Sports", "answer": 65})
    for i in range(1, 6):
        cards.append({"id": f"m{i}", "kind": "side", "topic": "Stars", "answer": 65})
    for i in range(1, 6):
        cards.append({"id": f"h{i}", "kind": "chance", "topic": "Odd stuff", "answer": 42})
    return {
        "edition_code": "test-code",
        "day_pt": day.isoformat(),
        "steps": [
            {"name": "Easy", "how": "Above or below 50%?"},
            {"name": "Medium", "how": "Pick one of four."},
            {"name": "Hard", "how": "Slide to the number."},
        ],
        "topics": ["Sports", "Stars", "Odd stuff"],
        "cards": cards,
    }


class _FakeAsyncSession:
    def __init__(self, sync_session):
        self._s = sync_session

    async def scalar(self, stmt, *args, **kwargs):
        return self._s.scalar(stmt, *args, **kwargs)

    async def scalars(self, stmt, *args, **kwargs):
        return self._s.scalars(stmt, *args, **kwargs)

    async def execute(self, stmt, *args, **kwargs):
        return self._s.execute(stmt, *args, **kwargs)

    def __contains__(self, obj):
        return obj in self._s

    def add(self, obj):
        self._s.add(obj)

    def expunge(self, obj):
        self._s.expunge(obj)

    async def delete(self, obj):
        self._s.delete(obj)

    async def flush(self):
        self._s.flush()

    async def commit(self):
        self._s.commit()

    async def rollback(self):
        self._s.rollback()


@pytest.fixture()
def board_report_env(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    needed_tables = {
        User.__table__,
        BugReport.__table__,
        GuessDailyEdition.__table__,
        GuessGroupEntry.__table__,
        GuessUserGame.__table__,
        RankingGrade.__table__,
        DurableStateSnapshot.__table__,
    }
    for model, _col in auth_routes._ACCOUNT_OWNED_ROWS:
        needed_tables.add(model.__table__)
    for model, _col, _blank in auth_routes._ACCOUNT_DEIDENTIFIED_ROWS:
        needed_tables.add(model.__table__)
    Base.metadata.create_all(engine, tables=list(needed_tables))
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    sync_db = Session()
    fake_async_db = _FakeAsyncSession(sync_db)

    day = date.today() - timedelta(days=2)
    pack = _build_synthetic_pack(day)
    sync_db.add(
        GuessDailyEdition(
            day_pt=day,
            edition_code="test-code",
            pack_json=pack,
            source_snapshot={},
            frozen_at=datetime.now(timezone.utc),
        )
    )
    answers = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 42, 42, 42, 42, 42]
    step_times = [10, 12, 14]
    reported_entry = GuessGroupEntry(
        day_pt=day,
        group_code="alpha1111",
        nickname="Rowdy Guest",
        nickname_lower="rowdy guest",
        answers=answers,
        step_times=step_times,
    )
    other_entry = GuessGroupEntry(
        day_pt=day,
        group_code="alpha1111",
        nickname="Maya",
        nickname_lower="maya",
        answers=answers,
        step_times=step_times,
    )
    sync_db.add_all([reported_entry, other_entry])
    sync_db.commit()

    cache_store: dict[str, dict] = {}

    async def _fake_get_cache(day_key: str):
        return cache_store.get(day_key)

    async def _fake_store_cache(day_key: str, snapshot: dict):
        cache_store[day_key] = snapshot

    async def _fake_invalidate(day_key: str):
        cache_store.pop(day_key, None)

    async def _override_db():
        yield fake_async_db

    monkeypatch.setenv("ADMIN_TOKEN", "test-admin-secret-15642")
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    with (
        patch.object(guess_routes, "_get_cached_public_board", side_effect=_fake_get_cache),
        patch.object(guess_routes, "_store_cached_public_board", side_effect=_fake_store_cache),
        patch.object(guess_routes, "_invalidate_public_board_cache", side_effect=_fake_invalidate),
        patch.object(guess_routes, "today_pt", return_value=day),
    ):
        yield sync_db, fake_async_db, reported_entry, other_entry, cache_store

    app.dependency_overrides.clear()
    sync_db.close()
    engine.dispose()


@pytest.mark.asyncio
async def test_report_hides_on_public_and_group_board_idempotent_and_owner_restores(board_report_env):
    from app.utils.bug_report_privacy import is_private_only_bug_report

    sync_db, _async_db, reported_entry, other_entry, cache_store = board_report_env
    eid = int(reported_entry.id)
    other_id = int(other_entry.id)
    day_str = reported_entry.day_pt.isoformat()
    wrong_day_str = (reported_entry.day_pt - timedelta(days=1)).isoformat()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Warm public board cache before report
        pub_before = await client.get(f"/api/guess/board?day={day_str}&page=1&page_size=25")
        assert pub_before.status_code == 200
        assert any(e["entry_id"] == eid for e in pub_before.json()["entries"])
        assert day_str in cache_store

        # Wrong board (wrong day or wrong group_code) is refused and hides nothing
        wrong_day = await client.post(
            f"/api/guess/entries/{eid}/report",
            json={"day": wrong_day_str},
        )
        assert wrong_day.status_code == 404
        wrong_group = await client.post(
            f"/api/guess/entries/{eid}/report",
            json={"day": day_str, "group_code": "wrong9999"},
        )
        assert wrong_group.status_code == 404
        assert sync_db.scalar(select(GuessGroupEntry).where(GuessGroupEntry.id == eid)).hidden_at is None

        # Signed-out report works and invalidates cache
        rep1 = await client.post(
            f"/api/guess/entries/{eid}/report",
            json={"day": day_str, "group_code": "alpha1111", "reason": "synthetic spam"},
        )
        assert rep1.status_code == 200
        assert rep1.json()["status"] == "reported"
        assert day_str not in cache_store

        # Same person reporting twice does not error and adds NO second BugReport row
        rep2 = await client.post(
            f"/api/guess/entries/{eid}/report",
            json={"day": day_str, "group_code": "alpha1111"},
        )
        assert rep2.status_code == 200
        assert rep2.json()["status"] == "reported"

        # Existing BugReport table stores copy of reported name, reason, already_hidden, and private mark
        reports = sync_db.scalars(
            select(BugReport).where(BugReport.category == "guess_board_report").order_by(BugReport.id.asc())
        ).all()
        assert len(reports) == 1
        assert is_private_only_bug_report(reports[0].app_state) is True
        assert reports[0].app_state == {
            "kind": "guess_board_name_report",
            "entry_id": eid,
            "day_pt": day_str,
            "reported_name": "Rowdy Guest",
            "reason": "synthetic spam",
            "already_hidden": False,
        }

        # Gone from BOTH public board and group board on the very next read
        pub_after = await client.get(f"/api/guess/board?day={day_str}&page=1&page_size=25")
        assert pub_after.status_code == 200
        assert all(e["entry_id"] != eid for e in pub_after.json()["entries"])

        grp_after = await client.get(f"/api/guess/groups/alpha1111?day={day_str}")
        assert grp_after.status_code == 200
        assert all(e["entry_id"] != eid for e in grp_after.json()["entries"])

        # Appears on owner's hidden list and owner's restore brings it back
        hidden_res = await client.get(
            f"/api/guess/admin/hidden?day={day_str}",
            headers={"Authorization": "Bearer test-admin-secret-15642"},
        )
        assert hidden_res.status_code == 200
        assert any(e["entry_id"] == eid for e in hidden_res.json()["entries"])

        restore_res = await client.post(
            f"/api/guess/admin/entries/{eid}/unhide",
            headers={"Authorization": "Bearer test-admin-secret-15642"},
        )
        assert restore_res.status_code == 200
        assert restore_res.json()["status"] == "visible"

        pub_restored = await client.get(f"/api/guess/board?day={day_str}&page=1&page_size=25")
        assert any(e["entry_id"] == eid for e in pub_restored.json()["entries"])
        grp_restored = await client.get(f"/api/guess/groups/alpha1111?day={day_str}")
        assert any(e["entry_id"] == eid for e in grp_restored.json()["entries"])

        # Rate limit refuses with 429 and hides nothing
        with patch.object(guess_routes, "_hit_window", return_value=guess_routes._REPORT_LIMIT + 1):
            limited = await client.post(
                f"/api/guess/entries/{other_id}/report",
                json={"day": day_str},
            )
        assert limited.status_code == 429
        sync_db.expire_all()
        assert sync_db.scalar(select(GuessGroupEntry).where(GuessGroupEntry.id == other_id)).hidden_at is None


@pytest.mark.asyncio
async def test_deleted_account_hides_typed_board_rows_and_deletes_games(board_report_env):
    sync_db, async_db, reported_entry, other_entry, _cache_store = board_report_env

    user = User(firebase_uid="uid-del-15642", email="del15642@example.com")
    sync_db.add(user)
    sync_db.flush()
    game = GuessUserGame(
        user_id=user.id,
        game_kind="daily",
        day_pt=reported_entry.day_pt,
        edition_code="test-code",
        score=100,
        board_entry_id=reported_entry.id,
        completed_at=datetime.now(timezone.utc),
    )
    sync_db.add(game)
    sync_db.commit()

    await auth_routes.erase_account_rows(user, async_db)
    sync_db.commit()
    sync_db.expire_all()

    # Deleted account's game row is deleted
    remaining_games = sync_db.scalars(
        select(GuessUserGame).where(GuessUserGame.user_id == user.id)
    ).all()
    assert remaining_games == []

    # Typed board entry is marked hidden and non-restorable, while other entry stays visible
    refreshed_reported = sync_db.scalar(
        select(GuessGroupEntry).where(GuessGroupEntry.id == reported_entry.id)
    )
    refreshed_other = sync_db.scalar(
        select(GuessGroupEntry).where(GuessGroupEntry.id == other_entry.id)
    )
    assert refreshed_reported is not None and refreshed_reported.hidden_at is not None
    assert refreshed_reported.hidden_non_restorable is True
    assert refreshed_other is not None and refreshed_other.hidden_at is None
    assert not refreshed_other.hidden_non_restorable

    # 809: B — deleted account's hidden row is excluded from admin hidden list and cannot be unhidden
    day_str = reported_entry.day_pt.isoformat()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Also hide other_entry via report (restorable)
        rep = await client.post(
            f"/api/guess/entries/{other_entry.id}/report",
            json={"day": day_str, "group_code": "alpha1111"},
        )
        assert rep.status_code == 200

        hidden_res = await client.get(
            f"/api/guess/admin/hidden?day={day_str}",
            headers={"Authorization": "Bearer test-admin-secret-15642"},
        )
        assert hidden_res.status_code == 200
        hidden_ids = [e["entry_id"] for e in hidden_res.json()["entries"]]
        assert reported_entry.id not in hidden_ids
        assert other_entry.id in hidden_ids

        refused = await client.post(
            f"/api/guess/admin/entries/{reported_entry.id}/unhide",
            headers={"Authorization": "Bearer test-admin-secret-15642"},
        )
        assert refused.status_code == 409
        sync_db.expire_all()
        assert (
            sync_db.scalar(
                select(GuessGroupEntry).where(GuessGroupEntry.id == reported_entry.id)
            ).hidden_at
            is not None
        )
