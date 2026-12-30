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
4. #16675: a served Rodeo or Showdown card's answer is saved with the market its
   bank card points to, not the card's own number, and a failed read of the bank
   (which poisons a PostgreSQL transaction) does not take the save down.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
import os
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.dependencies import auth as auth_deps
from app.main import app
from app.models.models import (
    Base,
    Container,
    EventEdge,
    FuturesMarket,
    FuturesOutcome,
    GuessGroupEntry,
    GuessRodeoCard,
    GuessUserAnswer,
    GuessUserGame,
    User,
)
from app.routes import guess_sync as guess_sync_routes
from app.services.database import get_db, get_db_rw
from app.utils import guess_served_cards

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason="set SEARCH_TEST_DATABASE_URL to run the #15024 Postgres sync gate",
    ),
]


async def _ensure_sync_tables(engine) -> None:
    pending = [
        User.__table__,
        GuessGroupEntry.__table__,
        GuessUserGame.__table__,
        GuessUserAnswer.__table__,
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
        Container.__table__,
        EventEdge.__table__,
        GuessRodeoCard.__table__,
    ]
    seen: dict[str, object] = {}
    while pending:
        table = pending.pop()
        if table.key in seen:
            continue
        seen[table.key] = table
        pending.extend(fk.column.table for fk in table.foreign_keys)
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync: Base.metadata.create_all(
                sync, tables=list(seen.values()), checkfirst=True
            )
        )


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


async def _assert_group_attachment_waits_for_uncommitted_first_daily_save():
    """A signed Add must wait even when SELECT FOR UPDATE cannot see the game yet."""
    assert DB_URL is not None
    engine = create_async_engine(DB_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    day = date(2025, 11, 15)
    try:
        await _ensure_sync_tables(engine)
        async with sessions() as first, sessions() as second:
            uid = uuid4().hex
            user = User(firebase_uid=uid, email=f"{uid}@example.invalid", display_name="Fixture")
            first.add(user)
            await first.flush()
            payload = guess_sync_routes.GuessUserGameSaveIn(
                game_kind="daily",
                day_pt=day,
                client_game_id=uid,
                answers=_make_answers("fixture", 50),
            )
            await guess_sync_routes._save_user_game(first, user_id=user.id, payload=payload)
            writer = await first.scalar(text("SELECT pg_backend_pid()"))
            reader = await second.scalar(text("SELECT pg_backend_pid()"))
            pending = asyncio.create_task(
                guess_sync_routes.attach_board_entry_to_existing_daily_game(
                    second, user_id=user.id, day_pt=day, board_entry_id=1, group_code="fixture1"
                )
            )
            try:
                for _ in range(100):
                    blockers = await first.scalar(
                        text("SELECT pg_blocking_pids(:pid)"), {"pid": reader}
                    )
                    if writer in blockers or pending.done():
                        break
                    await asyncio.sleep(0.01)
                assert writer in blockers
            finally:
                # No test data committed. An aborted save leaves no row to attach.
                await first.rollback()
                attached = await asyncio.wait_for(pending, timeout=5)
            assert attached is False
    finally:
        await engine.dispose()


# ── #16675: a served card's answer is saved with its real market ─────────────
#
# These run inside the one gated test below, like the helper above, so the hosted
# gate keeps its exact count. Nothing is committed: each works in one transaction
# and rolls it back. SQLite cannot show the second one. On PostgreSQL a statement
# that fails poisons the whole transaction, so a failed read of the card bank would
# take the player's save down with it unless that read sits in its own savepoint.


async def _made_up_served_card(db):
    """A player, a market with one outcome, and a bank card about that outcome."""
    tag = uuid4().hex
    user = User(firebase_uid=tag, email=f"{tag}@example.invalid", display_name="Fixture")
    market = FuturesMarket(
        source="kalshi",
        external_id=f"MADE-UP-{tag}",
        name="Made-up awards market",
        category="made-up-awards-16675",
        status="open",
    )
    db.add_all([user, market])
    await db.flush()
    outcome = FuturesOutcome(
        market_id=market.id, external_id="yes", name="Made-up Nominee", current_probability=0.4
    )
    db.add(outcome)
    await db.flush()
    card = GuessRodeoCard(
        market_id=market.id,
        outcome_id=outcome.id,
        card_kind="single_outcome",
        card_key=f"made-up-{tag}",
        prompt="A made-up nominee wins",
        topic="Screen and music",
        formula={},
        tags={},
    )
    db.add(card)
    await db.flush()
    return user, market, outcome, card


def _served_card_game(kind: str, answers: list[tuple[str, int | None]]):
    return guess_sync_routes.GuessUserGameSaveIn(
        game_kind=kind,
        day_pt=date(2025, 11, 15),
        client_game_id=uuid4().hex,
        answers=[
            {
                "card_index": index,
                "card_id": card_id,
                "card_kind": "chance",
                "market_id": sent_market,
                "outcome_id": None,
                "topic": "Screen and music",
                "guess_value": 60,
                "answer_value": 40,
            }
            for index, (card_id, sent_market) in enumerate(answers)
        ],
    )


async def _saved_answer(db, user_id: int, card_id: str):
    return (
        await db.execute(
            select(
                GuessUserAnswer.market_id,
                GuessUserAnswer.outcome_id,
                GuessUserAnswer.categories_snapshot,
            ).where(GuessUserAnswer.user_id == user_id, GuessUserAnswer.card_id == card_id)
        )
    ).one()


async def _assert_a_served_card_is_saved_with_its_real_market():
    assert DB_URL is not None
    engine = create_async_engine(DB_URL)
    try:
        await _ensure_sync_tables(engine)
        for kind in ("rodeo", "showdown"):
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                try:
                    user, market, outcome, card = await _made_up_served_card(db)
                    card_id = f"srv-{card.id}"
                    # The website's old habit: the card's own number in the market field.
                    status, _row = await guess_sync_routes._save_user_game(
                        db,
                        user_id=user.id,
                        payload=_served_card_game(kind, [(card_id, int(card.id))]),
                    )
                    assert status == "saved"
                    saved_market, saved_outcome, snapshot = await _saved_answer(db, user.id, card_id)
                    assert (saved_market, saved_outcome) == (market.id, outcome.id), kind
                    assert "category:made-up-awards-16675" in snapshot
                    assert "outcome:Made-up Nominee" in snapshot
                finally:
                    await db.rollback()
    finally:
        await engine.dispose()


async def _assert_a_failed_read_of_the_card_bank_does_not_take_the_save_down(monkeypatch):
    assert DB_URL is not None

    async def broken(db, _numbers):
        # A real failed statement, which poisons a PostgreSQL transaction.
        await db.execute(text("SELECT 1 FROM no_such_table_16675"))
        return {}

    engine = create_async_engine(DB_URL)
    try:
        await _ensure_sync_tables(engine)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            try:
                user, market, _outcome, card = await _made_up_served_card(db)
                old_habit, real_sent = f"srv-{card.id}", f"srv-{card.id + 1_000_000}"
                with monkeypatch.context() as patch:
                    patch.setattr(guess_served_cards, "bank_card_targets", broken)
                    status, _row = await guess_sync_routes._save_user_game(
                        db,
                        user_id=user.id,
                        payload=_served_card_game(
                            "rodeo", [(old_habit, int(card.id)), (real_sent, int(market.id))]
                        ),
                    )
                assert status == "saved"
                # The card number was not kept as a market; the real market sent was.
                assert (await _saved_answer(db, user.id, old_habit))[:2] == (None, None)
                kept_market, _o, snapshot = await _saved_answer(db, user.id, real_sent)
                assert kept_market == market.id
                # And the transaction went on working after the failed read.
                assert "category:made-up-awards-16675" in snapshot
            finally:
                await db.rollback()
    finally:
        await engine.dispose()


async def test_guess_user_games_sync_pg_idempotency_rule2_and_isolation(monkeypatch):
    assert DB_URL is not None
    await _assert_group_attachment_waits_for_uncommitted_first_daily_save()
    await _assert_a_served_card_is_saved_with_its_real_market()
    await _assert_a_failed_read_of_the_card_bank_does_not_take_the_save_down(monkeypatch)

    day = date(2025, 11, 15)
    prev_day = date(2025, 11, 14)

    engine = create_async_engine(DB_URL, future=True)
    await _ensure_sync_tables(engine)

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
            assert "answers" not in r1.json()["game"]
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
            assert "answers" not in r2.json()["game"]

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
            for res_item in carry_json["results"]:
                assert "answers" not in res_item["game"]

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
            assert "answers" not in r_b_save_same_cid.json()["game"]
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


async def test_guess_user_games_sync_pg_bounds_sizes_and_server_categories(monkeypatch):
    """Real-PG guard for #15047's 5 bounds: meta cap, compact save/read bytes, 200/day cap, server categories."""
    assert DB_URL is not None
    day = date(2025, 11, 16)
    engine = create_async_engine(DB_URL, future=True)
    await _ensure_sync_tables(engine)
    session_factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

    test_uids = ("uid-acct-c-15024", "uid-acct-d-15024")
    mkt_ids = (880441, 880442)
    out_ids = (880991, 880992)
    cont_ids = (880501,)
    edge_ids = (880601,)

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
        await prep_sess.execute(delete(EventEdge).where(EventEdge.id.in_(edge_ids)))
        await prep_sess.execute(delete(Container).where(Container.id.in_(cont_ids)))
        await prep_sess.execute(delete(FuturesOutcome).where(FuturesOutcome.id.in_(out_ids)))
        await prep_sess.execute(delete(FuturesMarket).where(FuturesMarket.id.in_(mkt_ids)))
        await prep_sess.commit()

    async with session_factory() as seed_sess:
        user_c = User(
            firebase_uid="uid-acct-c-15024",
            email="acct-c-15024@example.com",
            access_level="user",
        )
        user_d = User(
            firebase_uid="uid-acct-d-15024",
            email="acct-d-15024@example.com",
            access_level="user",
        )
        seed_sess.add_all(
            [
                user_c,
                user_d,
                FuturesMarket(
                    id=880441,
                    source="kalshi",
                    external_id="KX-15047-880441",
                    name="NBA Title 15047",
                    category="awards",
                    llm_sport_category="basketball",
                    llm_league="NBA",
                    category_tags=["basketball", "finals"],
                    market_metadata={"event_concept": "nba-finals-2026"},
                    status="open",
                ),
                FuturesMarket(
                    id=880442,
                    source="kalshi",
                    external_id="KX-15047-880442",
                    name="Other 15047",
                    category="sports",
                    status="open",
                ),
                FuturesOutcome(
                    id=880991,
                    market_id=880441,
                    external_id="yes",
                    name="Boston Celtics",
                    current_probability=0.35,
                ),
                FuturesOutcome(
                    id=880992,
                    market_id=880442,
                    external_id="yes",
                    name="Wrong Outcome",
                    current_probability=0.5,
                ),
                Container(
                    id=880501,
                    kind="season",
                    name="NBA Season Hub 15047",
                    slug="nba-2026-15047",
                    category="sports",
                    status="live",
                ),
                EventEdge(
                    id=880601,
                    parent_id=880501,
                    parent_type="container",
                    child_id=880441,
                    child_type="market",
                    kind="contains",
                    edge_class="futures",
                    source="assembly",
                    confidence=1.0,
                ),
            ]
        )
        await seed_sess.flush()
        user_c_id = int(user_c.id)
        user_d_id = int(user_d.id)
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
            "tok-c": {"uid": "uid-acct-c-15024"},
            "tok-d": {"uid": "uid-acct-d-15024"},
        }.get(token),
    )

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. meta_json size limit > 2,000 bytes -> 422
            r_meta_bad = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-c"},
                json={
                    "game_kind": "rodeo",
                    "day_pt": day.isoformat(),
                    "client_game_id": "pg-meta-too-big",
                    "meta_json": {"blob": "x" * 2001},
                    "answers": [],
                },
            )
            assert r_meta_bad.status_code == 422

            # 2. Largest carry-in (50 runs x 200 answers = 10,000 rows) does NOT echo answers back
            huge_answers = [
                {
                    "card_index": idx,
                    "card_id": f"pg-big-{idx}",
                    "card_kind": "chance",
                    "market_id": 880441 if idx == 0 else None,
                    "outcome_id": 880991 if idx == 0 else None,
                    "topic": "Sports",
                    "categories_snapshot": ["spoofed:tag"] if idx == 0 else ["ignored:client"],
                    "guess_value": 50,
                    "answer_value": 35,
                    "points": 80,
                }
                for idx in range(200)
            ]
            huge_games = [
                {
                    "game_kind": "rodeo",
                    "day_pt": day.isoformat(),
                    "client_game_id": f"pg-50x200-{g_idx}",
                    "score": 900,
                    "correct_count": 100,
                    "cards_count": 200,
                    "answers": huge_answers,
                }
                for g_idx in range(50)
            ]
            r_50_save = await client.post(
                "/api/guess/me/games/carry-in",
                headers={"Authorization": "Bearer tok-c"},
                json={"games": huge_games},
            )
            assert r_50_save.status_code == 200, r_50_save.text
            assert r_50_save.json()["saved_count"] == 50
            assert len(r_50_save.content) < 64_000
            for item in r_50_save.json()["results"]:
                assert "answers" not in item["game"]

            r_50_repeat = await client.post(
                "/api/guess/me/games/carry-in",
                headers={"Authorization": "Bearer tok-c"},
                json={"games": huge_games},
            )
            assert r_50_repeat.status_code == 200
            assert r_50_repeat.json()["already_saved_count"] == 50
            assert len(r_50_repeat.content) < 64_000
            for item in r_50_repeat.json()["results"]:
                assert "answers" not in item["game"]

            # 3 & 5. Save a Daily + read day: Daily has answers (with server-filled categories_snapshot),
            # 50 Rodeo runs return summary-only keeping GET response compact, named game returns answers.
            r_daily = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-c"},
                json={
                    "game_kind": "daily",
                    "day_pt": day.isoformat(),
                    "client_game_id": "pg-daily-c",
                    "score": 850,
                    "correct_count": 2,
                    "cards_count": 2,
                    "answers": [
                        {
                            "card_index": 0,
                            "card_id": "d-c1",
                            "card_kind": "chance",
                            "market_id": 880441,
                            "outcome_id": 880991,
                            "topic": "Sports",
                            "categories_snapshot": ["spoofed:must-not-stick"],
                            "guess_value": 40,
                            "answer_value": 35,
                            "points": 90,
                        },
                        {
                            "card_index": 1,
                            "card_id": "d-c2",
                            "card_kind": "side",
                            "market_id": 880441,
                            "outcome_id": 880992,  # wrong market outcome ignored
                            "topic": "Sports",
                            "categories_snapshot": [],
                            "guess_value": 60,
                            "answer_value": 35,
                            "points": 60,
                        },
                    ],
                },
            )
            assert r_daily.status_code == 200
            assert "answers" not in r_daily.json()["game"]

            r_read = await client.get(
                f"/api/guess/me/games?day={day.isoformat()}",
                headers={"Authorization": "Bearer tok-c"},
            )
            assert r_read.status_code == 200
            assert len(r_read.content) < 64_000
            read_json = r_read.json()
            assert len(read_json["games"]) == 51
            assert len(read_json["daily_game"]["answers"]) == 2
            rodeos_in_read = [g for g in read_json["games"] if g["game_kind"] == "rodeo"]
            assert len(rodeos_in_read) == 50
            assert all("answers" not in g for g in rodeos_in_read)

            daily_snaps = read_json["daily_game"]["answers"][0]["categories_snapshot"]
            assert "spoofed:must-not-stick" not in daily_snaps
            assert "category:awards" in daily_snaps
            assert "sport:basketball" in daily_snaps
            assert "league:NBA" in daily_snaps
            assert "tag:finals" in daily_snaps
            assert "concept:nba-finals-2026" in daily_snaps
            assert "hub:nba-2026-15047" in daily_snaps
            assert "outcome:Boston Celtics" in daily_snaps
            assert not any("Wrong Outcome" in s for s in read_json["daily_game"]["answers"][1]["categories_snapshot"])

            # Single named Rodeo run answers via GET /games/{id} and ?answers_for_game_id=
            first_rodeo_id = rodeos_in_read[0]["id"]
            r_rodeo_detail = await client.get(
                f"/api/guess/me/games/{first_rodeo_id}",
                headers={"Authorization": "Bearer tok-c"},
            )
            assert r_rodeo_detail.status_code == 200
            assert len(r_rodeo_detail.json()["game"]["answers"]) == 200
            assert "hub:nba-2026-15047" in r_rodeo_detail.json()["game"]["answers"][0]["categories_snapshot"]
            assert r_rodeo_detail.json()["game"]["answers"][1]["categories_snapshot"] == []

            r_rodeo_named = await client.get(
                f"/api/guess/me/games?day={day.isoformat()}&answers_for_game_id={first_rodeo_id}",
                headers={"Authorization": "Bearer tok-c"},
            )
            assert r_rodeo_named.status_code == 200
            named_entry = next(g for g in r_rodeo_named.json()["games"] if g["id"] == first_rodeo_id)
            assert len(named_entry["answers"]) == 200

            r_other_acct_detail = await client.get(
                f"/api/guess/me/games/{first_rodeo_id}",
                headers={"Authorization": "Bearer tok-d"},
            )
            assert r_other_acct_detail.status_code == 404

            # 4. 200 Rodeo/Showdown runs per account per day ceiling (50 already saved -> 150 more -> 201st returns 429)
            for start in range(50, 200, 50):
                cap_batch = [
                    {
                        "game_kind": "showdown" if i % 2 == 0 else "rodeo",
                        "day_pt": day.isoformat(),
                        "client_game_id": f"pg-cap-{i}",
                        "score": 10,
                        "correct_count": 0,
                        "cards_count": 0,
                        "answers": [],
                    }
                    for i in range(start, start + 50)
                ]
                r_cap = await client.post(
                    "/api/guess/me/games/carry-in",
                    headers={"Authorization": "Bearer tok-c"},
                    json={"games": cap_batch},
                )
                assert r_cap.status_code == 200, r_cap.text

            r_over_200 = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-c"},
                json={
                    "game_kind": "rodeo",
                    "day_pt": day.isoformat(),
                    "client_game_id": "pg-cap-201",
                    "answers": [],
                },
            )
            assert r_over_200.status_code == 429
    finally:
        app.dependency_overrides.clear()
        async with session_factory() as clean_sess:
            await clean_sess.execute(
                delete(GuessUserAnswer).where(
                    GuessUserAnswer.user_id.in_([user_c_id, user_d_id])
                )
            )
            await clean_sess.execute(
                delete(GuessUserGame).where(
                    GuessUserGame.user_id.in_([user_c_id, user_d_id])
                )
            )
            await clean_sess.execute(delete(User).where(User.id.in_([user_c_id, user_d_id])))
            await clean_sess.execute(delete(EventEdge).where(EventEdge.id.in_(edge_ids)))
            await clean_sess.execute(delete(Container).where(Container.id.in_(cont_ids)))
            await clean_sess.execute(delete(FuturesOutcome).where(FuturesOutcome.id.in_(out_ids)))
            await clean_sess.execute(delete(FuturesMarket).where(FuturesMarket.id.in_(mkt_ids)))
            await clean_sess.commit()
        await engine.dispose()
