"""Real PostgreSQL gate for #15024 (Decision 692: C) signed-in game sync routes.

Skipped unless ``SEARCH_TEST_DATABASE_URL`` points at a reachable PostgreSQL
database. Creates only the four tables touched by the sync contract
(``users``, ``guess_group_entries``, ``guess_user_games``, ``guess_user_answers``)
so this gate runs cleanly against both local Postgres 14 and CI Postgres 15.

Proves against real PostgreSQL partial unique indexes and cascades:
1. Twice is once: resending the same ``client_game_id`` creates one game and one answer set.
2. Rule 2 both ways: carrying in a Daily when the account has none saves it;
   carrying in a Daily when the account already played keeps the account's
   Daily AND leaves the device's ``guess_group_entries`` row untouched.
3. Cross-account isolation: Account B cannot read Account A's games, cannot
   overwrite Account A's game, and cannot pass ``user_id`` in requests.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
import os

import httpx
import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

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

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason="set SEARCH_TEST_DATABASE_URL to run the #15024 Postgres sync gate",
    ),
]

_TABLES = [
    User.__table__,
    GuessGroupEntry.__table__,
    GuessUserGame.__table__,
    GuessUserAnswer.__table__,
]


def _make_answers(prefix: str, guess_value: int) -> list[dict]:
    return [
        {
            "card_index": 0,
            "card_id": f"{prefix}-c1",
            "card_kind": "side",
            "market_id": 701,
            "outcome_id": 801,
            "topic": "Sports",
            "categories_snapshot": ["sports", "nfl"],
            "guess_value": guess_value,
            "answer_value": 60,
            "abs_error": float(abs(guess_value - 60)),
            "signed_bias": float(guess_value - 60),
            "is_correct": guess_value > 50,
            "points": 100,
        },
        {
            "card_index": 1,
            "card_id": f"{prefix}-c2",
            "card_kind": "chance",
            "market_id": 702,
            "outcome_id": None,
            "topic": "Economics",
            "categories_snapshot": ["economics", "fed"],
            "guess_value": 35,
            "answer_value": 30,
            "abs_error": 5.0,
            "signed_bias": 5.0,
            "is_correct": True,
            "points": 90,
        },
    ]


async def test_guess_user_games_sync_pg_idempotency_rule2_and_isolation(monkeypatch):
    assert DB_URL is not None
    day = date(2025, 11, 15)
    prev_day = date(2025, 11, 14)

    engine = create_async_engine(DB_URL, future=True)
    async with engine.begin() as conn:
        for table in _TABLES:
            await conn.run_sync(lambda c, t=table: t.create(bind=c, checkfirst=True))

    session_factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

    test_uids = ("uid-acct-a-15024", "uid-acct-b-15024")
    async with session_factory() as prep_sess:
        stale_user_ids = list(
            (await prep_sess.scalars(select(User.id).where(User.firebase_uid.in_(test_uids)))).all()
        )
        if stale_user_ids:
            await prep_sess.execute(
                delete(GuessUserAnswer).where(GuessUserAnswer.user_id.in_(stale_user_ids))
            )
            await prep_sess.execute(
                delete(GuessUserGame).where(GuessUserGame.user_id.in_(stale_user_ids))
            )
            await prep_sess.execute(delete(User).where(User.id.in_(stale_user_ids)))
        await prep_sess.execute(
            delete(GuessGroupEntry).where(
                GuessGroupEntry.day_pt == day,
                GuessGroupEntry.group_code == "PUB15024",
            )
        )
        await prep_sess.commit()

    async with session_factory() as seed_sess:
        user_a = User(
            firebase_uid="uid-acct-a-15024",
            email="acct-a-15024@example.com",
            access_level="user",
        )
        user_b = User(
            firebase_uid="uid-acct-b-15024",
            email="acct-b-15024@example.com",
            access_level="user",
        )
        entry_a = GuessGroupEntry(
            day_pt=day,
            group_code="PUB15024",
            nickname="AlexA",
            nickname_lower="alexa",
            answers=[{"card_id": "d1-c1", "guess": 72}],
            step_times=[1.5, 2.0],
        )
        entry_dev = GuessGroupEntry(
            day_pt=day,
            group_code="PUB15024",
            nickname="DeviceDup",
            nickname_lower="devicedup",
            answers=[{"card_id": "d2-c1", "guess": 18}],
            step_times=[4.2, 3.1],
        )
        seed_sess.add_all([user_a, user_b, entry_a, entry_dev])
        await seed_sess.flush()
        user_a_id = int(user_a.id)
        user_b_id = int(user_b.id)
        entry_a_id = int(entry_a.id)
        entry_dev_id = int(entry_dev.id)
        await seed_sess.commit()

    async def _override_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    monkeypatch.setattr(guess_sync_routes, "today_pt", lambda now=None: day)
    monkeypatch.setattr(
        auth_deps,
        "verify_id_token",
        lambda token: {
            "tok-a": {"uid": "uid-acct-a-15024"},
            "tok-b": {"uid": "uid-acct-b-15024"},
        }.get(token),
    )

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Twice is once: Account A saves Daily twice with same client_game_id
            payload_a1 = {
                "game_kind": "daily",
                "day_pt": day.isoformat(),
                "client_game_id": "shared-client-id-1",
                "edition_code": "DEC692",
                "board_entry_id": entry_a_id,
                "score": 910,
                "correct_count": 2,
                "cards_count": 2,
                "avg_miss": 6.5,
                "step_times": [1.5, 2.0],
                "meta_json": {"device": "iphone"},
                "completed_at": datetime(2025, 11, 15, 16, 10, tzinfo=timezone.utc).isoformat(),
                "answers": _make_answers("a1", 72),
            }
            r1 = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-a"},
                json=payload_a1,
            )
            assert r1.status_code == 200
            assert r1.json()["status"] == "saved"
            game_a_id = r1.json()["game"]["id"]

            r2 = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-a"},
                json={**payload_a1, "score": 111},
            )
            assert r2.status_code == 200
            assert r2.json()["status"] == "already_saved"
            assert r2.json()["game"]["id"] == game_a_id
            assert r2.json()["game"]["score"] == 910

            # 2. Rule 2 both ways on carry-in for Account A:
            #    - `day` already has Account A's Daily -> kept_existing_daily, board row 11 untouched
            #    - `prev_day` has NO Daily for Account A -> saved
            r_carry_a = await client.post(
                "/api/guess/me/games/carry-in",
                headers={"Authorization": "Bearer tok-a"},
                json={
                    "games": [
                        {
                            "game_kind": "daily",
                            "day_pt": day.isoformat(),
                            "client_game_id": "second-browser-daily",
                            "board_entry_id": entry_dev_id,
                            "score": 250,
                            "correct_count": 1,
                            "cards_count": 2,
                            "answers": _make_answers("a-dev2", 18),
                        },
                        {
                            "game_kind": "daily",
                            "day_pt": prev_day.isoformat(),
                            "client_game_id": "second-browser-prev",
                            "score": 840,
                            "correct_count": 2,
                            "cards_count": 2,
                            "answers": _make_answers("a-prev", 66),
                        },
                    ]
                },
            )
            assert r_carry_a.status_code == 200
            carry_json = r_carry_a.json()
            assert carry_json["saved_count"] == 1
            assert carry_json["kept_existing_daily_count"] == 1
            assert carry_json["results"][0]["status"] == "kept_existing_daily"
            assert carry_json["results"][0]["game"]["id"] == game_a_id
            assert carry_json["results"][1]["status"] == "saved"

            # 3. Cross-account isolation:
            #    - Account B cannot read Account A's games
            #    - Account B can reuse the exact same client_game_id cleanly for its own account
            #    - Account B's save cannot mutate or read Account A's row
            #    - Account B cannot pass user_id=1
            r_b_read_empty = await client.get(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-b"},
            )
            assert r_b_read_empty.status_code == 200
            assert r_b_read_empty.json()["daily_played"] is False
            assert r_b_read_empty.json()["games"] == []

            r_b_spoof = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-b"},
                json={**payload_a1, "user_id": user_a_id},
            )
            assert r_b_spoof.status_code == 422

            r_b_save_same_cid = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-b"},
                json={
                    **payload_a1,
                    "board_entry_id": None,
                    "score": 555,
                    "answers": _make_answers("b1", 40),
                },
            )
            assert r_b_save_same_cid.status_code == 200
            assert r_b_save_same_cid.json()["status"] == "saved"
            assert r_b_save_same_cid.json()["game"]["id"] != game_a_id

            # Account A still reads its own unchanged Daily (score 910) + streak 2
            r_a_read = await client.get(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_a_read.status_code == 200
            a_read = r_a_read.json()
            assert a_read["daily_played"] is True
            assert a_read["daily_game"]["score"] == 910
            assert a_read["daily_game"]["answers"][0]["guess_value"] == 72
            assert a_read["daily_days_played"] == 2
            assert a_read["daily_streak"] == 2

            # Account B reads only its own Daily (score 555)
            r_b_read = await client.get(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-b"},
            )
            assert r_b_read.status_code == 200
            b_read = r_b_read.json()
            assert b_read["daily_played"] is True
            assert b_read["daily_game"]["score"] == 555
            assert b_read["daily_game"]["answers"][0]["guess_value"] == 40
            assert b_read["daily_streak"] == 1

        # Verify Postgres table state directly:
        async with session_factory() as check_sess:
            a_game_count = await check_sess.scalar(
                select(func.count())
                .select_from(GuessUserGame)
                .where(GuessUserGame.user_id == user_a_id)
            )
            assert a_game_count == 2  # `day` + `prev_day` only
            a_today_answers = await check_sess.scalar(
                select(func.count())
                .select_from(GuessUserAnswer)
                .where(GuessUserAnswer.game_id == game_a_id)
            )
            assert a_today_answers == 2  # twice was stored once
            board_row_dev = await check_sess.scalar(
                select(GuessGroupEntry).where(GuessGroupEntry.id == entry_dev_id)
            )
            assert board_row_dev is not None
            assert board_row_dev.nickname == "DeviceDup"
            assert board_row_dev.hidden_at is None
    finally:
        app.dependency_overrides.clear()
        async with session_factory() as clean_sess:
            await clean_sess.execute(
                delete(GuessUserAnswer).where(
                    GuessUserAnswer.user_id.in_([user_a_id, user_b_id])
                )
            )
            await clean_sess.execute(
                delete(GuessUserGame).where(
                    GuessUserGame.user_id.in_([user_a_id, user_b_id])
                )
            )
            await clean_sess.execute(
                delete(GuessGroupEntry).where(
                    GuessGroupEntry.id.in_([entry_a_id, entry_dev_id])
                )
            )
            await clean_sess.execute(
                delete(User).where(User.id.in_([user_a_id, user_b_id]))
            )
            await clean_sess.commit()
        await engine.dispose()
