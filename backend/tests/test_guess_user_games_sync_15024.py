"""Unit tests for #15024 (Decision 692: C) signed-in /guess/me/games sync routes."""

from __future__ import annotations

import contextlib
from datetime import date, datetime, timezone

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.dependencies import auth as auth_deps
from app.main import app
from app.models.models import (
    GuessGroupEntry,
    GuessUserAnswer,
    GuessUserGame,
    User,
)
from app.routes import guess_sync as guess_sync_routes
from app.services.database import get_db, get_db_rw


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    def add(self, obj):
        return self._session.add(obj)

    def add_all(self, objs):
        return self._session.add_all(objs)

    async def flush(self):
        return self._session.flush()

    async def commit(self):
        return self._session.commit()

    async def rollback(self):
        return self._session.rollback()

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
    for table in (
        User.__table__,
        GuessGroupEntry.__table__,
        GuessUserGame.__table__,
        GuessUserAnswer.__table__,
    ):
        table.create(bind=engine, checkfirst=True)
    sess = sessionmaker(bind=engine)()
    return engine, sess, _SyncAsyncSession(sess)


def _sample_answers(prefix: str = "c") -> list[dict]:
    return [
        {
            "card_index": 0,
            "card_id": f"{prefix}1",
            "card_kind": "side",
            "market_id": 441,
            "outcome_id": 991,
            "topic": "Sports",
            "categories_snapshot": ["sports", "nba"],
            "guess_value": 64,
            "answer_value": 68,
            "abs_error": 4.0,
            "signed_bias": -4.0,
            "is_correct": True,
            "points": 120,
        },
        {
            "card_index": 1,
            "card_id": f"{prefix}2",
            "card_kind": "chance",
            "market_id": None,
            "outcome_id": None,
            "topic": "Tech",
            "categories_snapshot": ["tech", "ai"],
            "guess_value": 45,
            "answer_value": 30,
            "abs_error": 15.0,
            "signed_bias": 15.0,
            "is_correct": False,
            "points": 40,
        },
    ]


@pytest.mark.asyncio
async def test_guess_me_games_requires_auth_and_validates_payload(monkeypatch):
    engine, db_sess, async_db = _setup_db()
    day = date(2025, 11, 15)
    db_sess.add(User(id=101, firebase_uid="uid-u1", email="u1@example.com", access_level="user"))
    db_sess.commit()

    async def _override():
        yield async_db

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_db_rw] = _override
    monkeypatch.setattr(guess_sync_routes, "today_pt", lambda now=None: day)
    monkeypatch.setattr(
        auth_deps,
        "verify_id_token",
        lambda token: {"uid": "uid-u1"} if token == "tok-u1" else None,
    )

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r_no_auth_get = await client.get("/api/guess/me/games")
            assert r_no_auth_get.status_code == 401

            r_no_auth_post = await client.post(
                "/api/guess/me/games",
                json={
                    "game_kind": "daily",
                    "day_pt": day.isoformat(),
                    "client_game_id": "g1",
                    "score": 160,
                    "correct_count": 1,
                    "cards_count": 2,
                    "answers": _sample_answers(),
                },
            )
            assert r_no_auth_post.status_code == 401

            # extra="forbid" blocks user_id spoofing
            r_extra = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json={
                    "user_id": 999,
                    "game_kind": "daily",
                    "day_pt": day.isoformat(),
                    "client_game_id": "g1",
                    "score": 160,
                    "correct_count": 1,
                    "cards_count": 2,
                    "answers": [],
                },
            )
            assert r_extra.status_code == 422

            # duplicate card_index rejected with 422
            dup_answers = _sample_answers()
            dup_answers[1]["card_index"] = 0
            r_dup_idx = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json={
                    "game_kind": "rodeo",
                    "day_pt": day.isoformat(),
                    "client_game_id": "rodeo-1",
                    "score": 160,
                    "correct_count": 1,
                    "cards_count": 2,
                    "answers": dup_answers,
                },
            )
            assert r_dup_idx.status_code == 422
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_guess_me_games_save_carry_in_read_and_streak_sqlite(monkeypatch):
    engine, db_sess, async_db = _setup_db()
    day = date(2025, 11, 15)
    prev_day = date(2025, 11, 14)
    old_day = date(2025, 11, 12)
    db_sess.add_all(
        [
            User(id=101, firebase_uid="uid-u1", email="u1@example.com", access_level="user"),
            User(id=102, firebase_uid="uid-u2", email="u2@example.com", access_level="user"),
            GuessGroupEntry(
                id=50,
                day_pt=day,
                group_code="PUBLIC",
                nickname="Alex",
                nickname_lower="alex",
                answers=[{"card_id": "c1", "guess": 64}],
                step_times=[2.1],
            ),
            GuessGroupEntry(
                id=51,
                day_pt=day,
                group_code="PUBLIC",
                nickname="Sam",
                nickname_lower="sam",
                answers=[{"card_id": "c1", "guess": 20}],
                step_times=[3.0],
            ),
        ]
    )
    db_sess.commit()

    async def _override():
        yield async_db

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_db_rw] = _override
    monkeypatch.setattr(guess_sync_routes, "today_pt", lambda now=None: day)
    monkeypatch.setattr(
        auth_deps,
        "verify_id_token",
        lambda token: {
            "tok-u1": {"uid": "uid-u1"},
            "tok-u2": {"uid": "uid-u2"},
        }.get(token),
    )

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Save finished Daily for u1 with valid board_entry_id=50
            r_save = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json={
                    "game_kind": "daily",
                    "day_pt": day.isoformat(),
                    "client_game_id": "daily-2025-11-15-dev1",
                    "edition_code": "ED1",
                    "board_entry_id": 50,
                    "score": 880,
                    "correct_count": 2,
                    "cards_count": 2,
                    "avg_miss": 9.5,
                    "step_times": [2.1, 3.4],
                    "meta_json": {"source": "web"},
                    "completed_at": datetime(2025, 11, 15, 17, 5, tzinfo=timezone.utc).isoformat(),
                    "answers": _sample_answers(),
                },
            )
            assert r_save.status_code == 200
            assert r_save.json()["status"] == "saved"
            saved_id = r_save.json()["game"]["id"]

            # 2. Idempotent repeat save returns already_saved with same id
            r_repeat = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json={
                    "game_kind": "daily",
                    "day_pt": day.isoformat(),
                    "client_game_id": "daily-2025-11-15-dev1",
                    "score": 999,
                    "correct_count": 2,
                    "cards_count": 2,
                    "answers": _sample_answers(),
                },
            )
            assert r_repeat.status_code == 200
            assert r_repeat.json()["status"] == "already_saved"
            assert r_repeat.json()["game"]["id"] == saved_id
            assert r_repeat.json()["game"]["score"] == 880

            # 3. Carry-in batch on another device for u1:
            #    - day Daily (different client_game_id, board_entry_id=51) -> kept_existing_daily
            #    - prev_day Daily -> saved (streak grows to 2: prev_day + day)
            #    - old_day Daily -> saved (total daily_days_played=3, streak stays 2)
            #    - day Rodeo -> saved
            r_carry = await client.post(
                "/api/guess/me/games/carry-in",
                headers={"Authorization": "Bearer tok-u1"},
                json={
                    "games": [
                        {
                            "game_kind": "daily",
                            "day_pt": day.isoformat(),
                            "client_game_id": "daily-2025-11-15-dev2",
                            "board_entry_id": 51,
                            "score": 410,
                            "correct_count": 1,
                            "cards_count": 2,
                            "answers": _sample_answers("dev2"),
                        },
                        {
                            "game_kind": "daily",
                            "day_pt": prev_day.isoformat(),
                            "client_game_id": "daily-2025-11-14-dev2",
                            "board_entry_id": 9999,  # non-existent FK safely becomes None
                            "score": 770,
                            "correct_count": 2,
                            "cards_count": 2,
                            "answers": _sample_answers("p"),
                        },
                        {
                            "game_kind": "daily",
                            "day_pt": old_day.isoformat(),
                            "client_game_id": "daily-2025-11-12-dev2",
                            "score": 650,
                            "correct_count": 1,
                            "cards_count": 2,
                            "answers": _sample_answers("o"),
                        },
                        {
                            "game_kind": "rodeo",
                            "day_pt": day.isoformat(),
                            "client_game_id": "rodeo-dev2-1",
                            "score": 520,
                            "correct_count": 1,
                            "cards_count": 2,
                            "answers": _sample_answers("r"),
                        },
                    ]
                },
            )
            assert r_carry.status_code == 200
            carry = r_carry.json()
            assert carry["saved_count"] == 3
            assert carry["kept_existing_daily_count"] == 1
            assert carry["already_saved_count"] == 0
            assert carry["results"][0]["status"] == "kept_existing_daily"
            assert carry["results"][0]["game"]["id"] == saved_id
            assert carry["results"][1]["game"]["board_entry_id"] is None

            # Device's board entry row 51 must be completely untouched
            board_row_51 = db_sess.scalar(
                select(GuessGroupEntry).where(GuessGroupEntry.id == 51)
            )
            assert board_row_51 is not None
            assert board_row_51.nickname == "Sam"
            assert board_row_51.hidden_at is None

            # 4. Read today's games for u1
            r_read_u1 = await client.get(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
            )
            assert r_read_u1.status_code == 200
            data_u1 = r_read_u1.json()
            assert data_u1["day_pt"] == day.isoformat()
            assert data_u1["daily_played"] is True
            assert data_u1["daily_game"]["score"] == 880
            assert len(data_u1["daily_game"]["answers"]) == 2
            assert len(data_u1["games"]) == 2  # daily + rodeo
            assert data_u1["daily_days_played"] == 3
            assert data_u1["daily_streak"] == 2

            # 5. User u2 sees nothing from u1
            r_read_u2 = await client.get(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u2"},
            )
            assert r_read_u2.status_code == 200
            data_u2 = r_read_u2.json()
            assert data_u2["daily_played"] is False
            assert data_u2["daily_game"] is None
            assert data_u2["games"] == []
            assert data_u2["daily_streak"] == 0
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
