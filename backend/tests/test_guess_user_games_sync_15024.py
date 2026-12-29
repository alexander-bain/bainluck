"""Unit tests for #15024 (Decision 692: C) signed-in /guess/me/games sync routes."""

from __future__ import annotations

import contextlib
from datetime import date, datetime, timedelta, timezone
import logging
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.dependencies import auth as auth_deps
from app.main import app
from app.models.models import (
    Base,
    Container,
    EventEdge,
    FuturesMarket,
    FuturesOutcome,
    GuessGroupEntry,
    GuessUserAnswer,
    GuessUserGame,
    User,
)
from app.routes import guess_sync as guess_sync_routes
from app.services.database import get_db, get_db_rw
from app.utils.guess_daily import load_five_card_days, summarize_user_game_stats


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(_type, _compiler, **_kw):  # pragma: no cover - DDL shim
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
    pending = [
        User.__table__,
        GuessGroupEntry.__table__,
        GuessUserGame.__table__,
        GuessUserAnswer.__table__,
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
        Container.__table__,
        EventEdge.__table__,
    ]
    seen: dict[str, object] = {}
    while pending:
        table = pending.pop()
        if table.key in seen:
            continue
        seen[table.key] = table
        pending.extend(fk.column.table for fk in table.foreign_keys)
    Base.metadata.create_all(bind=engine, tables=list(seen.values()), checkfirst=True)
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
    db_sess.add(
        User(id=101, firebase_uid="uid-u1", email="u1@example.com", access_level="user")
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
        lambda token: {"uid": "uid-u1"} if token == "tok-u1" else None,
    )

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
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
            User(
                id=101,
                firebase_uid="uid-u1",
                email="u1@example.com",
                access_level="user",
            ),
            User(
                id=102,
                firebase_uid="uid-u2",
                email="u2@example.com",
                access_level="user",
            ),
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
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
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
                    "completed_at": datetime(
                        2025, 11, 15, 17, 5, tzinfo=timezone.utc
                    ).isoformat(),
                    "answers": _sample_answers(),
                },
            )
            assert r_save.status_code == 200
            assert r_save.json()["status"] == "saved"
            assert "answers" not in r_save.json()["game"]
            saved_id = r_save.json()["game"]["id"]

            # 2. Idempotent repeat save returns already_saved with same id and no answers echo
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
            assert "answers" not in r_repeat.json()["game"]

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
            for res_item in carry["results"]:
                assert "answers" not in res_item["game"]

            # Device's board entry row 51 must be completely untouched
            board_row_51 = db_sess.scalar(
                select(GuessGroupEntry).where(GuessGroupEntry.id == 51)
            )
            assert board_row_51 is not None
            assert board_row_51.nickname == "Sam"
            assert board_row_51.hidden_at is None

            # 4. Read today's games for u1 (Daily has answers; Rodeo is summary-only)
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
            rodeo_summary = next(
                g for g in data_u1["games"] if g["game_kind"] == "rodeo"
            )
            assert "answers" not in rodeo_summary
            assert data_u1["daily_days_played"] == 3
            assert data_u1["daily_streak"] == 2

            # Named game answers available on request via answers_for_game_id or /{game_id}
            rodeo_id = rodeo_summary["id"]
            r_named = await client.get(
                f"/api/guess/me/games?answers_for_game_id={rodeo_id}",
                headers={"Authorization": "Bearer tok-u1"},
            )
            assert r_named.status_code == 200
            rodeo_named = next(
                g for g in r_named.json()["games"] if g["id"] == rodeo_id
            )
            assert len(rodeo_named["answers"]) == 2

            r_detail = await client.get(
                f"/api/guess/me/games/{rodeo_id}",
                headers={"Authorization": "Bearer tok-u1"},
            )
            assert r_detail.status_code == 200
            assert len(r_detail.json()["game"]["answers"]) == 2

            # Other user cannot read u1's game detail
            r_detail_u2 = await client.get(
                f"/api/guess/me/games/{rodeo_id}",
                headers={"Authorization": "Bearer tok-u2"},
            )
            assert r_detail_u2.status_code == 404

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


@pytest.mark.asyncio
async def test_guess_me_games_bounds_daily_run_cap_and_server_categories(monkeypatch):
    engine, db_sess, async_db = _setup_db()
    day = date(2025, 11, 15)
    next_day = date(2025, 11, 16)
    db_sess.add_all(
        [
            User(
                id=101,
                firebase_uid="uid-u1",
                email="u1@example.com",
                access_level="user",
            ),
            User(
                id=102,
                firebase_uid="uid-u2",
                email="u2@example.com",
                access_level="user",
            ),
            FuturesMarket(
                id=441,
                source="kalshi",
                external_id="KX-441",
                name="NBA Championship",
                category="awards",
                llm_sport_category="basketball",
                llm_league="NBA",
                category_tags=["basketball", "finals"],
                market_metadata={"event_concept": "nba-finals-2026"},
                status="open",
            ),
            FuturesMarket(
                id=442,
                source="kalshi",
                external_id="KX-442",
                name="Other Market",
                category="sports",
                status="open",
            ),
            FuturesOutcome(
                id=991,
                market_id=441,
                external_id="yes",
                name="Boston Celtics",
                current_probability=0.35,
            ),
            FuturesOutcome(
                id=992,
                market_id=442,
                external_id="yes",
                name="Wrong Market Outcome",
                current_probability=0.5,
            ),
            Container(
                id=501,
                kind="season",
                name="NBA Season Hub",
                slug="nba-2026",
                category="sports",
                status="live",
            ),
            EventEdge(
                id=601,
                parent_id=501,
                parent_type="container",
                child_id=441,
                child_type="market",
                kind="contains",
                edge_class="futures",
                source="assembly",
                confidence=1.0,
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
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            # 1. meta_json size limit (<= 2000 bytes ok, > 2000 bytes -> 422)
            r_bad_meta = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json={
                    "game_kind": "rodeo",
                    "day_pt": day.isoformat(),
                    "client_game_id": "meta-too-big",
                    "meta_json": {"blob": "x" * 2001},
                    "answers": [],
                },
            )
            assert r_bad_meta.status_code == 422

            r_ok_meta = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json={
                    "game_kind": "rodeo",
                    "day_pt": day.isoformat(),
                    "client_game_id": "meta-just-right",
                    "meta_json": {"device": "ios", "ver": "1.1"},
                    "answers": [
                        {
                            "card_index": 0,
                            "card_id": "srv-1",
                            "card_kind": "chance",
                            "market_id": 441,
                            "outcome_id": 991,
                            "topic": "Sports",
                            "categories_snapshot": ["spoofed:tag", "fake:category"],
                            "guess_value": 42,
                            "answer_value": 35,
                            "points": 80,
                        },
                        {
                            "card_index": 1,
                            "card_id": "srv-2",
                            "card_kind": "chance",
                            "market_id": 441,
                            "outcome_id": 992,  # belongs to market 442, must be ignored
                            "topic": "Sports",
                            "categories_snapshot": [],
                            "guess_value": 50,
                            "answer_value": 35,
                            "points": 50,
                        },
                        {
                            "card_index": 2,
                            "card_id": "no-mkt",
                            "card_kind": "side",
                            "market_id": None,
                            "outcome_id": None,
                            "topic": "Tech",
                            "categories_snapshot": ["client:must-not-stick"],
                            "guess_value": 60,
                            "answer_value": 55,
                            "points": 100,
                        },
                    ],
                },
            )
            assert r_ok_meta.status_code == 200
            assert "answers" not in r_ok_meta.json()["game"]
            rodeo_gid = r_ok_meta.json()["game"]["id"]

            # 5. Server filled categories_snapshot and ignored client input
            r_detail = await client.get(
                f"/api/guess/me/games/{rodeo_gid}",
                headers={"Authorization": "Bearer tok-u1"},
            )
            assert r_detail.status_code == 200
            saved_answers = r_detail.json()["game"]["answers"]
            snaps0 = saved_answers[0]["categories_snapshot"]
            assert "spoofed:tag" not in snaps0
            assert "fake:category" not in snaps0
            assert "category:awards" in snaps0
            assert "sport:basketball" in snaps0
            assert "league:NBA" in snaps0
            assert "tag:finals" in snaps0
            assert "concept:nba-finals-2026" in snaps0
            assert "hub:nba-2026" in snaps0
            assert "concept:season:nba-2026" in snaps0
            assert "outcome:Boston Celtics" in snaps0
            assert not any(
                "Wrong Market Outcome" in s
                for s in saved_answers[1]["categories_snapshot"]
            )
            assert saved_answers[2]["categories_snapshot"] == []

            # 4. 200 Rodeo/Showdown runs per account per day ceiling (1 already saved -> add 199 more)
            for start in range(1, 200, 50):
                batch_games = [
                    {
                        "game_kind": "showdown" if i % 2 == 0 else "rodeo",
                        "day_pt": day.isoformat(),
                        "client_game_id": f"cap-run-{i}",
                        "score": 10,
                        "correct_count": 0,
                        "cards_count": 0,
                        "answers": [],
                    }
                    for i in range(start, min(start + 50, 200))
                ]
                r_batch = await client.post(
                    "/api/guess/me/games/carry-in",
                    headers={"Authorization": "Bearer tok-u1"},
                    json={"games": batch_games},
                )
                assert r_batch.status_code == 200, r_batch.text

            # Duplicate retry at 200 still succeeds with already_saved
            r_dup_at_cap = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json={
                    "game_kind": "rodeo",
                    "day_pt": day.isoformat(),
                    "client_game_id": "meta-just-right",
                    "answers": [],
                },
            )
            assert r_dup_at_cap.status_code == 200
            assert r_dup_at_cap.json()["status"] == "already_saved"

            # 201st distinct Rodeo/Showdown run same day for same account -> 429
            r_over_cap = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json={
                    "game_kind": "showdown",
                    "day_pt": day.isoformat(),
                    "client_game_id": "cap-run-201",
                    "answers": [],
                },
            )
            assert r_over_cap.status_code == 429

            # Daily on same day, Rodeo on next day, and u2 on same day still succeed
            for body_ok, tok in (
                (
                    {
                        "game_kind": "daily",
                        "day_pt": day.isoformat(),
                        "client_game_id": "daily-still-ok",
                        "answers": [],
                    },
                    "tok-u1",
                ),
                (
                    {
                        "game_kind": "rodeo",
                        "day_pt": next_day.isoformat(),
                        "client_game_id": "next-day-ok",
                        "answers": [],
                    },
                    "tok-u1",
                ),
                (
                    {
                        "game_kind": "rodeo",
                        "day_pt": day.isoformat(),
                        "client_game_id": "u2-still-ok",
                        "answers": [],
                    },
                    "tok-u2",
                ),
            ):
                r_other = await client.post(
                    "/api/guess/me/games",
                    headers={"Authorization": f"Bearer {tok}"},
                    json=body_ok,
                )
                assert r_other.status_code == 200
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_guess_me_games_snapshot_unknown_market_and_lookup_unavailable(
    monkeypatch, caplog
):
    engine, db_sess, async_db = _setup_db()
    day = date(2025, 11, 15)
    db_sess.add(
        User(id=101, firebase_uid="uid-u1", email="u1@example.com", access_level="user")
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
        lambda token: {"uid": "uid-u1"} if token == "tok-u1" else None,
    )

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            # 1. Unknown market_id -> ["snapshot:unknown_market"]; no market_id -> []
            r_unknown = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json={
                    "game_kind": "rodeo",
                    "day_pt": day.isoformat(),
                    "client_game_id": "unknown-mkt-check",
                    "answers": [
                        {
                            "card_index": 0,
                            "card_id": "unk-1",
                            "card_kind": "chance",
                            "market_id": 999999,
                            "topic": "Sports",
                            "categories_snapshot": ["spoofed:tag"],
                            "guess_value": 45,
                            "answer_value": 50,
                            "points": 80,
                        },
                        {
                            "card_index": 1,
                            "card_id": "no-mkt-1",
                            "card_kind": "side",
                            "market_id": None,
                            "topic": "Tech",
                            "categories_snapshot": ["spoofed:nomkt"],
                            "guess_value": 60,
                            "answer_value": 55,
                            "points": 90,
                        },
                    ],
                },
            )
            assert r_unknown.status_code == 200
            unk_gid = r_unknown.json()["game"]["id"]
            r_unk_read = await client.get(
                f"/api/guess/me/games/{unk_gid}",
                headers={"Authorization": "Bearer tok-u1"},
            )
            assert r_unk_read.status_code == 200
            unk_answers = r_unk_read.json()["game"]["answers"]
            assert unk_answers[0]["categories_snapshot"] == ["snapshot:unknown_market"]
            assert unk_answers[1]["categories_snapshot"] == []

            # 2. Failed market lookup -> warning log + ["snapshot:unavailable"] on affected answers, save still 200
            orig_scalars = async_db.scalars

            async def _failing_market_scalars(statement):
                if "FROM futures_markets" in str(statement):
                    raise RuntimeError("simulated market lookup outage")
                return await orig_scalars(statement)

            monkeypatch.setattr(async_db, "scalars", _failing_market_scalars)
            caplog.clear()
            with caplog.at_level(logging.WARNING, logger="app.routes.guess_sync"):
                r_unavail = await client.post(
                    "/api/guess/me/games",
                    headers={"Authorization": "Bearer tok-u1"},
                    json={
                        "game_kind": "rodeo",
                        "day_pt": day.isoformat(),
                        "client_game_id": "lookup-failed-check",
                        "answers": [
                            {
                                "card_index": 0,
                                "card_id": "fail-1",
                                "card_kind": "chance",
                                "market_id": 441,
                                "topic": "Sports",
                                "guess_value": 40,
                                "answer_value": 50,
                                "points": 70,
                            },
                            {
                                "card_index": 1,
                                "card_id": "fail-2",
                                "card_kind": "chance",
                                "market_id": 442,
                                "topic": "Sports",
                                "guess_value": 55,
                                "answer_value": 50,
                                "points": 85,
                            },
                            {
                                "card_index": 2,
                                "card_id": "no-mkt-2",
                                "card_kind": "side",
                                "market_id": None,
                                "topic": "Tech",
                                "guess_value": 70,
                                "answer_value": 60,
                                "points": 95,
                            },
                        ],
                    },
                )
            assert r_unavail.status_code == 200
            unavail_gid = r_unavail.json()["game"]["id"]
            warnings = [
                rec.getMessage()
                for rec in caplog.records
                if rec.name == "app.routes.guess_sync"
                and rec.levelno >= logging.WARNING
            ]
            assert len(warnings) == 1
            assert "affected_answers=2" in warnings[0]

            r_unavail_read = await client.get(
                f"/api/guess/me/games/{unavail_gid}",
                headers={"Authorization": "Bearer tok-u1"},
            )
            assert r_unavail_read.status_code == 200
            unavail_answers = r_unavail_read.json()["game"]["answers"]
            assert unavail_answers[0]["categories_snapshot"] == ["snapshot:unavailable"]
            assert unavail_answers[1]["categories_snapshot"] == ["snapshot:unavailable"]
            assert unavail_answers[2]["categories_snapshot"] == []
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_resave_same_game_fills_empty_board_entry_id_and_never_overwrites_15493(
    monkeypatch,
):
    """Guard for #15493: a later save for the same game fills empty board_entry_id only."""
    engine, db_sess, async_db = _setup_db()
    day = date(2025, 11, 15)
    db_sess.add(
        User(id=101, firebase_uid="uid-u1", email="u1@example.com", access_level="user")
    )
    db_sess.add(
        GuessGroupEntry(
            id=501,
            day_pt=day,
            group_code="grp-1",
            nickname="Maya",
            nickname_lower="maya",
            answers=[64, 45],
            step_times=[],
        )
    )
    db_sess.add(
        GuessGroupEntry(
            id=502,
            day_pt=day,
            group_code="grp-2",
            nickname="Maya",
            nickname_lower="maya",
            answers=[64, 45],
            step_times=[],
        )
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
        lambda token: {"uid": "uid-u1"} if token == "tok-u1" else None,
    )

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            base_payload = {
                "game_kind": "daily",
                "day_pt": day.isoformat(),
                "client_game_id": "daily-15493",
                "score": 160,
                "correct_count": 1,
                "cards_count": 2,
                "answers": _sample_answers("r"),
            }
            # 1. First save lands without board_entry_id.
            r1 = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json=base_payload,
            )
            assert r1.status_code == 200
            assert r1.json()["status"] == "saved"
            assert r1.json()["game"]["board_entry_id"] is None

            # 2. A later save for the same game with board_entry_id fills it.
            r2 = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json={**base_payload, "board_entry_id": 501},
            )
            assert r2.status_code == 200
            assert r2.json()["status"] == "already_saved"
            assert r2.json()["game"]["board_entry_id"] == 501

            # 3. Reading back returns the filled board_entry_id.
            r_get = await client.get(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                params={"day": day.isoformat()},
            )
            assert r_get.status_code == 200
            assert r_get.json()["daily_game"]["board_entry_id"] == 501

            # 4. A third save with another board_entry_id never replaces the stored one.
            r3 = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json={**base_payload, "board_entry_id": 502},
            )
            assert r3.status_code == 200
            assert r3.json()["status"] == "already_saved"
            assert r3.json()["game"]["board_entry_id"] == 501
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_resave_mismatched_day_and_concurrent_fill_guards_15496(monkeypatch):
    """Guard for #15496 follow-up: stored-day lookup/match and atomic IS NULL update."""
    from datetime import timedelta

    engine, db_sess, async_db = _setup_db()
    day = date(2025, 11, 15)
    other_day = day - timedelta(days=1)
    db_sess.add(
        User(id=101, firebase_uid="uid-u1", email="u1@example.com", access_level="user")
    )
    db_sess.add_all(
        [
            GuessGroupEntry(
                id=501,
                day_pt=day,
                group_code="grp-1",
                nickname="Maya",
                nickname_lower="maya",
                answers=[64, 45],
                step_times=[],
            ),
            GuessGroupEntry(
                id=502,
                day_pt=day,
                group_code="grp-2",
                nickname="Maya",
                nickname_lower="maya",
                answers=[64, 45],
                step_times=[],
            ),
            GuessGroupEntry(
                id=503,
                day_pt=other_day,
                group_code="grp-old",
                nickname="Maya",
                nickname_lower="maya",
                answers=[64, 45],
                step_times=[],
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
        lambda token: {"uid": "uid-u1"} if token == "tok-u1" else None,
    )

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            base_payload = {
                "game_kind": "daily",
                "day_pt": day.isoformat(),
                "client_game_id": "daily-15496-guard",
                "score": 160,
                "correct_count": 1,
                "cards_count": 2,
                "answers": _sample_answers("g"),
            }
            r1 = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json=base_payload,
            )
            assert r1.status_code == 200
            gid = r1.json()["game"]["id"]

            # 1. Re-save with a different day_pt leaves board_entry_id empty.
            r_diff_day = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-u1"},
                json={
                    **base_payload,
                    "day_pt": other_day.isoformat(),
                    "board_entry_id": 503,
                },
            )
            assert r_diff_day.status_code == 200
            assert r_diff_day.json()["game"]["board_entry_id"] is None

        # 2. Atomic WHERE board_entry_id IS NULL prevents concurrent overwrites.
        stale_obj = db_sess.scalar(select(GuessUserGame).where(GuessUserGame.id == gid))
        assert stale_obj is not None and stale_obj.board_entry_id is None
        # Simulate another concurrent request winning the UPDATE in DB.
        sess2 = sessionmaker(bind=engine)()
        try:
            other_row = sess2.scalar(
                select(GuessUserGame).where(GuessUserGame.id == gid)
            )
            other_row.board_entry_id = 501
            sess2.commit()
        finally:
            sess2.close()

        payload_502 = guess_sync_routes.GuessUserGameSaveIn(
            game_kind="daily",
            day_pt=day,
            client_game_id="daily-15496-guard",
            board_entry_id=502,
            score=160,
            correct_count=1,
            cards_count=2,
            answers=_sample_answers("g"),
        )
        await guess_sync_routes._maybe_fill_empty_board_entry_id(
            async_db,
            status_label="already_saved",
            existing_game=stale_obj,
            payload=payload_502,
        )
        assert stale_obj.board_entry_id == 501
        db_sess.expire_all()
        final_row = db_sess.scalar(select(GuessUserGame).where(GuessUserGame.id == gid))
        assert final_row is not None and final_row.board_entry_id == 501
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
@pytest.mark.asyncio
async def test_board_entry_id_fill_requires_equal_answers_on_both_branches_15493(
    monkeypatch,
):
    """#15493 follow-up: both already_saved and kept_existing_daily fill iff answers match."""
    import httpx
    from app.dependencies import auth as auth_deps
    from app.main import app
    from app.routes import guess_sync as guess_sync_routes
    from app.services.database import get_db, get_db_rw

    engine, db_sess, async_db = _setup_db()
    day = date(2025, 11, 17)
    db_sess.add_all(
        [
            User(id=201, firebase_uid="uid-u201", email="u201@example.com", access_level="user"),
            User(id=202, firebase_uid="uid-u202", email="u202@example.com", access_level="user"),
            GuessGroupEntry(
                id=601,
                day_pt=day,
                group_code="grp-a",
                nickname="Alex",
                nickname_lower="alex",
                answers=[99, 99],
                step_times=[],
            ),
            GuessGroupEntry(
                id=602,
                day_pt=day,
                group_code="grp-a",
                nickname="Alex2",
                nickname_lower="alex2",
                answers=[64, 45],
                step_times=[],
            ),
            GuessGroupEntry(
                id=603,
                day_pt=day,
                group_code="grp-b",
                nickname="Sam",
                nickname_lower="sam",
                answers=[10, 20],
                step_times=[],
            ),
            GuessGroupEntry(
                id=604,
                day_pt=day,
                group_code="grp-b",
                nickname="Sam2",
                nickname_lower="sam2",
                answers=[64, 45],
                step_times=[],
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
            "tok-201": {"uid": "uid-u201"},
            "tok-202": {"uid": "uid-u202"},
        }.get(token),
    )

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            p1 = {
                "game_kind": "daily",
                "day_pt": day.isoformat(),
                "client_game_id": "daily-201-a",
                "score": 160,
                "correct_count": 1,
                "cards_count": 2,
                "answers": _sample_answers("r"),
            }
            r1 = await client.post("/api/guess/me/games", headers={"Authorization": "Bearer tok-201"}, json=p1)
            assert r1.status_code == 200
            assert r1.json()["game"]["board_entry_id"] is None

            r1_bad = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-201"},
                json={**p1, "board_entry_id": 601},
            )
            assert r1_bad.status_code == 200
            assert r1_bad.json()["status"] == "already_saved"
            assert r1_bad.json()["game"]["board_entry_id"] is None

            r1_ok = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-201"},
                json={**p1, "board_entry_id": 602},
            )
            assert r1_ok.status_code == 200
            assert r1_ok.json()["status"] == "already_saved"
            assert r1_ok.json()["game"]["board_entry_id"] == 602

            p2 = {
                "game_kind": "daily",
                "day_pt": day.isoformat(),
                "client_game_id": "daily-202-a",
                "score": 160,
                "correct_count": 1,
                "cards_count": 2,
                "answers": _sample_answers("r"),
            }
            r2 = await client.post("/api/guess/me/games", headers={"Authorization": "Bearer tok-202"}, json=p2)
            assert r2.status_code == 200
            assert r2.json()["game"]["board_entry_id"] is None

            r2_bad = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-202"},
                json={**p2, "client_game_id": "daily-202-other-surface", "board_entry_id": 603},
            )
            assert r2_bad.status_code == 200
            assert r2_bad.json()["status"] == "kept_existing_daily"
            assert r2_bad.json()["game"]["board_entry_id"] is None

            r2_ok = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-202"},
                json={**p2, "client_game_id": "daily-202-other-surface", "board_entry_id": 604},
            )
            assert r2_ok.status_code == 200
            assert r2_ok.json()["status"] == "kept_existing_daily"
            assert r2_ok.json()["game"]["board_entry_id"] == 604
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_board_entry_id_fill_compares_raw_guess_overrides_for_count_and_twopart_15493(
    monkeypatch,
):
    """#15493: count > 100 and two-part cards compare meta_json.raw_guess_overrides vs board row."""
    import httpx
    from app.dependencies import auth as auth_deps
    from app.main import app
    from app.routes import guess_sync as guess_sync_routes
    from app.services.database import get_db, get_db_rw

    engine, db_sess, async_db = _setup_db()
    day = date(2025, 11, 18)
    db_sess.add_all(
        [
            User(id=301, firebase_uid="uid-u301", email="u301@example.com", access_level="user"),
            User(id=302, firebase_uid="uid-u302", email="u302@example.com", access_level="user"),
            GuessGroupEntry(
                id=701,
                day_pt=day,
                group_code="grp-raw",
                nickname="Clamped",
                nickname_lower="clamped",
                answers=[100, 45],
                step_times=[],
            ),
            GuessGroupEntry(
                id=702,
                day_pt=day,
                group_code="grp-raw",
                nickname="RawA",
                nickname_lower="rawa",
                answers=[135, 4300],
                step_times=[],
            ),
            GuessGroupEntry(
                id=703,
                day_pt=day,
                group_code="grp-raw2",
                nickname="RawB",
                nickname_lower="rawb",
                answers=[135, 4300],
                step_times=[],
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
            "tok-301": {"uid": "uid-u301"},
            "tok-302": {"uid": "uid-u302"},
        }.get(token),
    )

    clamped_answers = [
        {**_sample_answers("r")[0], "guess_value": 100},
        {**_sample_answers("r")[1], "guess_value": 45},
    ]
    raw_meta = {"raw_guess_overrides": {"0": 135, "1": 4300}}

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            p1 = {
                "game_kind": "daily",
                "day_pt": day.isoformat(),
                "client_game_id": "daily-301-raw",
                "score": 160,
                "correct_count": 1,
                "cards_count": 2,
                "meta_json": raw_meta,
                "answers": clamped_answers,
            }
            r1 = await client.post("/api/guess/me/games", headers={"Authorization": "Bearer tok-301"}, json=p1)
            assert r1.status_code == 200
            assert r1.json()["game"]["board_entry_id"] is None

            r1_clamped = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-301"},
                json={**p1, "board_entry_id": 701},
            )
            assert r1_clamped.status_code == 200
            assert r1_clamped.json()["game"]["board_entry_id"] is None

            r1_raw = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-301"},
                json={**p1, "board_entry_id": 702},
            )
            assert r1_raw.status_code == 200
            assert r1_raw.json()["game"]["board_entry_id"] == 702

            p2 = {**p1, "client_game_id": "daily-302-raw"}
            r2 = await client.post("/api/guess/me/games", headers={"Authorization": "Bearer tok-302"}, json=p2)
            assert r2.status_code == 200
            assert r2.json()["game"]["board_entry_id"] is None

            r2_clamped = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-302"},
                json={**p2, "client_game_id": "daily-302-other", "board_entry_id": 701},
            )
            assert r2_clamped.status_code == 200
            assert r2_clamped.json()["status"] == "kept_existing_daily"
            assert r2_clamped.json()["game"]["board_entry_id"] is None

            r2_raw = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-302"},
                json={**p2, "client_game_id": "daily-302-other", "board_entry_id": 703},
            )
            assert r2_raw.status_code == 200
            assert r2_raw.json()["status"] == "kept_existing_daily"
            assert r2_raw.json()["game"]["board_entry_id"] == 703
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_first_save_refuses_unequal_board_entry_id_and_allows_equal_15493(
    monkeypatch,
):
    """#15493 Checker guard: first save stores board_entry_id iff same-day row raw answers match."""
    import httpx
    from app.dependencies import auth as auth_deps
    from app.main import app
    from app.routes import guess_sync as guess_sync_routes
    from app.services.database import get_db, get_db_rw

    engine, db_sess, async_db = _setup_db()
    day = date(2025, 11, 19)
    db_sess.add_all(
        [
            User(id=401, firebase_uid="uid-u401", email="u401@example.com", access_level="user"),
            User(id=402, firebase_uid="uid-u402", email="u402@example.com", access_level="user"),
            GuessGroupEntry(
                id=801,
                day_pt=day,
                group_code="grp-first",
                nickname="Diff",
                nickname_lower="diff",
                answers=[11, 22],
                step_times=[],
            ),
            GuessGroupEntry(
                id=802,
                day_pt=day,
                group_code="grp-first",
                nickname="Same",
                nickname_lower="same",
                answers=[135, 4300],
                step_times=[],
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
            "tok-401": {"uid": "uid-u401"},
            "tok-402": {"uid": "uid-u402"},
        }.get(token),
    )

    clamped_answers = [
        {**_sample_answers("r")[0], "guess_value": 100},
        {**_sample_answers("r")[1], "guess_value": 45},
    ]
    raw_meta = {"raw_guess_overrides": {"0": 135, "1": 4300}}

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            r_bad = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-401"},
                json={
                    "game_kind": "daily",
                    "day_pt": day.isoformat(),
                    "client_game_id": "first-401",
                    "board_entry_id": 801,
                    "score": 160,
                    "correct_count": 1,
                    "cards_count": 2,
                    "meta_json": raw_meta,
                    "answers": clamped_answers,
                },
            )
            assert r_bad.status_code == 200
            assert r_bad.json()["status"] == "saved"
            assert r_bad.json()["game"]["board_entry_id"] is None

            r_ok = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-402"},
                json={
                    "game_kind": "daily",
                    "day_pt": day.isoformat(),
                    "client_game_id": "first-402",
                    "board_entry_id": 802,
                    "score": 160,
                    "correct_count": 1,
                    "cards_count": 2,
                    "meta_json": raw_meta,
                    "answers": clamped_answers,
                },
            )
            assert r_ok.status_code == 200
            assert r_ok.json()["status"] == "saved"
            assert r_ok.json()["game"]["board_entry_id"] == 802
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


class _SaveLandsBetweenReads(_SyncAsyncSession):
    """Saves one more finished game right after the first read of the player's games."""

    def __init__(self, session, game):
        super().__init__(session)
        self._game = game

    async def scalars(self, statement):
        rows = self._session.scalars(statement).all()
        if self._game is not None and "guess_user_games" in str(statement):
            self._session.add(self._game)
            self._session.commit()
            self._game = None
        return SimpleNamespace(all=lambda: rows)


@pytest.mark.asyncio
async def test_day_count_holds_today_exactly_when_daily_played_says_so_15310(
    monkeypatch,
):
    """The app adds today's game to the count only while ``daily_played`` is false."""
    engine, db_sess, _ = _setup_db()
    day = date(2025, 11, 15)

    def _daily(day_pt: date) -> GuessUserGame:
        return GuessUserGame(
            user_id=101,
            game_kind="daily",
            day_pt=day_pt,
            client_game_id=f"daily-{day_pt.isoformat()}",
        )

    db_sess.add(
        User(id=101, firebase_uid="uid-u1", email="u1@example.com", access_level="user")
    )
    db_sess.add_all([_daily(day - timedelta(days=1)), _daily(day - timedelta(days=2))])
    db_sess.commit()
    async_db = _SaveLandsBetweenReads(db_sess, _daily(day))

    async def _override():
        yield async_db

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_db_rw] = _override
    monkeypatch.setattr(guess_sync_routes, "today_pt", lambda now=None: day)
    monkeypatch.setattr(auth_deps, "verify_id_token", lambda token: {"uid": "uid-u1"})

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            reply = await client.get(
                "/api/guess/me/games?game_kind=daily",
                headers={"Authorization": "Bearer tok-u1"},
            )
        assert reply.status_code == 200
        body = reply.json()
        assert async_db._game is None, "the save must land between the two reads"
        expected = 3 if body["daily_played"] else 2
        assert body["daily_days_played"] == expected
        assert body["daily_streak"] == expected
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_five_cards_count_for_the_streak_and_leave_the_daily_open_15273(
    monkeypatch,
):
    """570: A. The first five cards are a day played. They are not a finished Daily."""
    engine, db_sess, async_db = _setup_db()
    today = date(2025, 11, 15)
    clock = {"today": today}
    db_sess.add(
        User(id=101, firebase_uid="uid-u1", email="u1@example.com", access_level="user")
    )
    db_sess.add(
        GuessUserGame(
            user_id=101,
            game_kind="daily",
            day_pt=today - timedelta(days=1),
            client_game_id="web-daily-yesterday",
            score=200,
            cards_count=15,
        )
    )
    db_sess.commit()

    async def _override():
        yield async_db

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_db_rw] = _override
    monkeypatch.setattr(guess_sync_routes, "today_pt", lambda now=None: clock["today"])
    monkeypatch.setattr(
        auth_deps,
        "verify_id_token",
        lambda token: {"uid": "uid-u1"} if token == "tok-u1" else None,
    )
    headers = {"Authorization": "Bearer tok-u1"}

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:

            async def mark(day: date, sent_headers=headers):
                return await client.post(
                    "/api/guess/me/five-card-day",
                    headers=sent_headers,
                    json={"day_pt": day.isoformat()},
                )

            async def games() -> dict:
                return (await client.get("/api/guess/me/games", headers=headers)).json()

            async def stats() -> dict:
                finished = db_sess.scalars(
                    select(GuessUserGame).where(GuessUserGame.game_kind == "daily")
                ).all()
                return summarize_user_game_stats(
                    finished,
                    [],
                    today=clock["today"],
                    five_card_days=await load_five_card_days(
                        async_db, user_id=101, today=clock["today"]
                    ),
                )

            assert (await mark(today, {})).status_code == 401
            for wrong_day in (today - timedelta(days=2), today + timedelta(days=1)):
                assert (await mark(wrong_day)).status_code == 422

            # Yesterday's finished game and today's five cards. Asking twice counts once.
            for _ in range(2):
                reply = await mark(today)
                assert reply.status_code == 200
                assert reply.json() == {"day_pt": today.isoformat(), "streak": 2}

            # Today's Daily is still open, and the numbers the app adds today to leave it out (#15310).
            body = await games()
            assert body["daily_played"] is False
            assert body["daily_game"] is None
            assert body["games"] == []
            assert (body["daily_days_played"], body["daily_streak"]) == (1, 1)
            summary = await stats()
            assert (summary["days_played"], summary["current_streak"]) == (1, 1)

            # The next day it is a day played like any other, with no score of its own.
            clock["today"] = today + timedelta(days=1)
            body = await games()
            assert (body["daily_days_played"], body["daily_streak"]) == (2, 2)
            summary = await stats()
            assert (summary["days_played"], summary["current_streak"]) == (2, 2)
            assert (summary["best_streak"], summary["average_score"]) == (2, 200.0)
            assert len(summary["recent_plays"]) == 1

            # With no finished game at all, both readers still agree on the day.
            only_five = summarize_user_game_stats(
                [], [], today=clock["today"], five_card_days={today}
            )
            assert (only_five["days_played"], only_five["current_streak"]) == (1, 1)
            assert only_five["best_score"] is None
            assert summarize_user_game_stats([], [], today=today)["days_played"] == 0

            # Finishing all fifteen on a day that already has five cards counts that day once.
            tomorrow = clock["today"]
            assert (await mark(tomorrow)).json()["streak"] == 3
            saved = await client.post(
                "/api/guess/me/games",
                headers=headers,
                json={
                    "game_kind": "daily",
                    "day_pt": tomorrow.isoformat(),
                    "client_game_id": f"web-daily-{tomorrow.isoformat()}",
                    "score": 90,
                    "cards_count": 15,
                    "answers": _sample_answers(),
                },
            )
            assert saved.status_code == 200
            assert saved.json()["status"] == "saved"
            body = await games()
            assert body["daily_played"] is True
            assert [game["game_kind"] for game in body["games"]] == ["daily"]
            assert (body["daily_days_played"], body["daily_streak"]) == (3, 3)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
