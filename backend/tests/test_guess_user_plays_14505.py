"""Tests for #14505 Piece 4 — signed-in /guess stats, upgrade guard, and board is_signed_in built on guess_user_games."""

from __future__ import annotations

import contextlib
from datetime import date, datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.exc import IntegrityError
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
    GuessDailyEdition,
    GuessGroupEntry,
    GuessUserAnswer,
    GuessUserGame,
    User,
)
from app.routes import guess as guess_routes
from app.routes import guess_sync as guess_sync_routes
from app.services.database import get_db, get_db_rw
from app.utils import guess_bots
from app.utils.durable_state import EnvelopeRead
from app.utils.guess_daily import full_guess, score_answers

SCHEDULE_PATH = Path(__file__).resolve().parents[1] / "data" / "guess" / "daily_schedule.json"


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(_type, _compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    def get_bind(self):
        return self._session.get_bind()

    def add(self, instance):
        self._session.add(instance)

    async def flush(self):
        self._session.flush()

    async def commit(self):
        self._session.commit()

    async def rollback(self):
        self._session.rollback()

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


def _setup_sqlite_db():
    engine = create_engine("sqlite:///:memory:")
    pending = [
        User.__table__,
        GuessDailyEdition.__table__,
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
    Base.metadata.create_all(engine, tables=list(seen.values()), checkfirst=True)
    return engine, sessionmaker(engine, expire_on_commit=False)


def _sample_pack(day_str: str, code: str = "p401") -> dict:
    sched = json.loads(SCHEDULE_PATH.read_text())
    sample_day = next(iter(sched["days"].values()))
    cards = []
    topics = ["Sports", "Stars", "Odd stuff"]
    for idx in range(15):
        if idx % 3 == 0:
            cards.append(
                {
                    "id": f"c_{idx}",
                    "kind": "side",
                    "topic": topics[idx % 3],
                    "emoji": "🏀",
                    "prompt": f"Prompt {idx}",
                    "short": f"Short {idx}",
                    "context": "Context",
                    "sideA": "Yes",
                    "sideB": "No",
                    "answer": 65,
                    "roastHigh": "Nice.",
                    "roastLow": "Missed.",
                }
            )
        else:
            cards.append(
                {
                    "id": f"c_{idx}",
                    "kind": "chance",
                    "topic": topics[idx % 3],
                    "emoji": "🎲",
                    "prompt": f"Chance {idx}",
                    "short": f"Chance {idx}",
                    "context": "Context",
                    "answer": 55,
                    "roastHigh": "Spot on.",
                    "roastLow": "Off.",
                }
            )
    return {
        "id": day_str,
        "code": code,
        "perRound": 5,
        "steps": sample_day["steps"],
        "topics": sample_day["topics"],
        "cards": cards,
    }


def _build_daily_answers(cards: list[dict], *, count: int = 15, hit_all: bool = True) -> list[dict]:
    out = []
    for idx, card in enumerate(cards[:count]):
        guess_val = full_guess(card) if hit_all else (1 if card["kind"] == "side" else 0)
        is_hit = hit_all
        pts = 20 if hit_all else 0
        out.append(
            {
                "card_index": idx,
                "card_id": card["id"],
                "card_kind": card["kind"],
                "market_id": None,
                "outcome_id": None,
                "topic": card["topic"],
                "categories_snapshot": [],
                "guess_value": guess_val,
                "answer_value": card["answer"],
                "abs_error": 0.0 if hit_all else 55.0,
                "signed_bias": 0.0 if hit_all else -55.0,
                "is_correct": is_hit,
                "points": pts,
            }
        )
    return out


@pytest.fixture(autouse=True)
def _freeze_clock_14505(monkeypatch):
    from app.utils import guess_daily as gd_mod

    frozen_today = date(2025, 11, 15)

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            base = datetime(2025, 11, 15, 20, 0, 0, tzinfo=timezone.utc)
            return base.astimezone(tz) if tz is not None else base.replace(tzinfo=None)

    monkeypatch.setattr(gd_mod, "datetime", _FrozenDatetime)
    monkeypatch.setattr(gd_mod, "today_pt", lambda now=None: frozen_today)
    monkeypatch.setattr(guess_routes, "today_pt", lambda now=None: frozen_today)
    monkeypatch.setattr(guess_sync_routes, "today_pt", lambda now=None: frozen_today)
    guess_routes._reset_rate_limits_for_tests()
    yield
    guess_routes._reset_rate_limits_for_tests()


@pytest.mark.asyncio
async def test_me_stats_requires_authentication():
    """Signed-out requests to /me/stats are rejected cleanly and retired /me/plays is gone."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_get = await client.get("/api/guess/me/stats")
        assert r_get.status_code in (401, 403)
        r_retired = await client.post(
            "/api/guess/me/plays",
            json={"answers": [0] * 15, "step_times": [10, 10, 10]},
        )
        assert r_retired.status_code in (404, 405)


@pytest.mark.asyncio
async def test_me_games_populates_me_stats_streaks_accuracy_and_board_flag(monkeypatch):
    """Games saved only via /me/games feed /me/stats and mark is_signed_in without PII."""
    engine, session_factory = _setup_sqlite_db()
    day1 = date(2025, 11, 14)
    day2 = date(2025, 11, 15)
    pack1 = _sample_pack(day1.isoformat(), "p114")
    pack2 = _sample_pack(day2.isoformat(), "p115")

    with session_factory() as session:
        user1 = User(firebase_uid="uid-p1", email="p1@example.com", display_name="Player One")
        user2 = User(firebase_uid="uid-p2", email="p2@example.com", display_name="Player Two")
        session.add_all([user1, user2])
        session.add_all(
            [
                GuessDailyEdition(
                    day_pt=day1,
                    edition_code="p114",
                    frozen_at=datetime(2025, 11, 14, 8, 5, tzinfo=timezone.utc),
                    pack_json=pack1,
                    source_snapshot=[],
                ),
                GuessDailyEdition(
                    day_pt=day2,
                    edition_code="p115",
                    frozen_at=datetime(2025, 11, 15, 8, 5, tzinfo=timezone.utc),
                    pack_json=pack2,
                    source_snapshot=[],
                ),
            ]
        )
        session.commit()
        uid1 = int(user1.id)

    perfect2 = [full_guess(c) for c in pack2["cards"]]
    guest2 = [0 for _ in pack2["cards"]]

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    monkeypatch.setattr(
        auth_deps,
        "verify_id_token",
        lambda token: {"tok-1": {"uid": "uid-p1"}, "tok-2": {"uid": "uid-p2"}}.get(token),
    )
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Save Day 1 only through /me/games (like the iOS app or cross-device sync).
            r_day1 = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-1"},
                json={
                    "game_kind": "daily",
                    "day_pt": day1.isoformat(),
                    "client_game_id": "ios-daily-2025-11-14",
                    "score": 250,
                    "correct_count": 15,
                    "cards_count": 15,
                    "step_times": [10, 12, 14],
                    "answers": _build_daily_answers(pack1["cards"], count=15, hit_all=True),
                },
            )
            assert r_day1.status_code == 200
            assert r_day1.json()["status"] == "saved"

            # 2. Submit Day 2 anonymously first for a group row, then link it only via /me/games.
            r_group_signed_in_later = await client.post(
                "/api/guess/groups/fam4505a/entries",
                json={
                    "day": day2.isoformat(),
                    "nickname": "Maya",
                    "answers": perfect2,
                    "step_times": [10, 10, 10],
                },
            )
            assert r_group_signed_in_later.status_code == 201
            maya_entry_id = int(r_group_signed_in_later.json()["entry_id"])

            r_day2 = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-1"},
                json={
                    "game_kind": "daily",
                    "day_pt": day2.isoformat(),
                    "client_game_id": "web-daily-2025-11-15",
                    "board_entry_id": maya_entry_id,
                    "score": 250,
                    "correct_count": 15,
                    "cards_count": 15,
                    "step_times": [10, 10, 10],
                    "answers": _build_daily_answers(pack2["cards"], count=15, hit_all=True),
                },
            )
            assert r_day2.status_code == 200
            assert r_day2.json()["game"]["board_entry_id"] == maya_entry_id

            # 3. Guest submits on the same group board.
            r_guest = await client.post(
                "/api/guess/groups/fam4505a/entries",
                json={
                    "day": day2.isoformat(),
                    "nickname": "Devon",
                    "answers": guest2,
                    "step_times": [15, 15, 15],
                },
            )
            assert r_guest.status_code == 201
            board_entries = {e["nickname"]: e for e in r_guest.json()["entries"]}
            assert board_entries["Maya"]["is_signed_in"] is True
            assert board_entries["Devon"]["is_signed_in"] is False
            for row in board_entries.values():
                assert "user_id" not in row
                assert "email" not in row
                assert "firebase_uid" not in row

            # 4. Public board snapshot also carries is_signed_in without leaking PII.
            r_pub = await client.get(f"/api/guess/board?day={day2.isoformat()}")
            assert r_pub.status_code == 200
            pub_by_id = {int(e["entry_id"]): e for e in r_pub.json()["entries"]}
            assert pub_by_id[maya_entry_id]["is_signed_in"] is True
            guest_eid = int(board_entries["Devon"]["entry_id"])
            assert pub_by_id[guest_eid]["is_signed_in"] is False

            # 4b. Saving a Rodeo run (points=0, different hit rule) leaves Daily accuracy_by_topic unchanged.
            r_rodeo = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-1"},
                json={
                    "game_kind": "rodeo",
                    "day_pt": day2.isoformat(),
                    "client_game_id": "web-rodeo-2025-11-15-1",
                    "score": 2,
                    "correct_count": 2,
                    "cards_count": 2,
                    "step_times": [],
                    "answers": [
                        {
                            "card_index": 0,
                            "card_id": "rodeo-1",
                            "card_kind": "chance",
                            "market_id": None,
                            "outcome_id": None,
                            "topic": "Sports",
                            "categories_snapshot": [],
                            "guess_value": 10,
                            "answer_value": 90,
                            "abs_error": 80.0,
                            "signed_bias": -80.0,
                            "is_correct": False,
                            "points": 0,
                        },
                        {
                            "card_index": 1,
                            "card_id": "rodeo-2",
                            "card_kind": "chance",
                            "market_id": None,
                            "outcome_id": None,
                            "topic": "Weather",
                            "categories_snapshot": [],
                            "guess_value": 20,
                            "answer_value": 85,
                            "abs_error": 65.0,
                            "signed_bias": -65.0,
                            "is_correct": False,
                            "points": 0,
                        },
                    ],
                },
            )
            assert r_rodeo.status_code == 200

            # 5. /me/stats reflects both Daily /me/games days, matches /me/games.daily_streak, and excludes Rodeo from accuracy_by_topic.
            r_games = await client.get(
                f"/api/guess/me/games?day={day2.isoformat()}",
                headers={"Authorization": "Bearer tok-1"},
            )
            assert r_games.status_code == 200
            r_stats = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-1"})
            assert r_stats.status_code == 200
            stats = r_stats.json()
            assert stats["available"] is True
            assert stats["days_played"] == 2
            assert stats["current_streak"] == 2
            assert stats["current_streak"] == r_games.json()["daily_streak"]
            assert stats["best_streak"] == 2
            assert stats["best_score"] == 250
            assert stats["average_score"] == 250.0
            assert [p["day"] for p in stats["recent_plays"]] == [day2.isoformat(), day1.isoformat()]
            assert stats["accuracy_by_topic"]["Sports"]["hits"] == 10
            assert stats["accuracy_by_topic"]["Sports"]["cards"] == 10
            assert stats["accuracy_by_topic"]["Sports"]["accuracy"] == 1.0
            assert "Weather" not in stats["accuracy_by_topic"]

            # 6. Separate signed-in account starts clean with zero cross-leakage.
            r_other = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-2"})
            assert r_other.status_code == 200
            other = r_other.json()
            assert other["days_played"] == 0
            assert other["current_streak"] == 0
            assert other["best_score"] is None
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("carry_in", [False, True], ids=["direct", "transfer"])
@pytest.mark.parametrize("submission", ["fresh", "retry", "id-only-retry", "full-meta"])
@pytest.mark.parametrize("peer_first", [False, True], ids=["linked-first", "duplicate-first"])
async def test_group_entry_fills_empty_board_entry_id_on_existing_daily_game(
    monkeypatch, carry_in, submission, peer_first
):
    """Only a successful signed-in Add or retry may restore the group."""
    engine, session_factory = _setup_sqlite_db()
    day = date(2025, 11, 15)
    pack = _sample_pack(day.isoformat(), "p115")

    with session_factory() as session:
        user1 = User(firebase_uid="uid-g1", email="g1@example.com", display_name="Group Link")
        session.add(user1)
        session.add(
            GuessDailyEdition(
                day_pt=day,
                edition_code="p115",
                frozen_at=datetime(2025, 11, 15, 8, 5, tzinfo=timezone.utc),
                pack_json=pack,
                source_snapshot=[],
            )
        )
        session.commit()
        uid1 = int(user1.id)

    perfect = [full_guess(c) for c in pack["cards"]]
    mismatched = [0 for _ in pack["cards"]]

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    monkeypatch.setattr(
        auth_deps,
        "verify_id_token",
        lambda token: {"uid": "uid-g1"} if token == "tok-g1" else None,
    )
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    signed_in = {"Authorization": "Bearer tok-g1"}
    game_payload = {
        "game_kind": "daily",
        "day_pt": day.isoformat(),
        "client_game_id": "web-daily-2025-11-15",
        "meta_json": {"source": "web", "pack_version": "v1"},
        "score": 250,
        "correct_count": 15,
        "cards_count": 15,
        "step_times": [10, 10, 10],
        "answers": _build_daily_answers(pack["cards"], count=15, hit_all=True),
    }
    play = {"day": day.isoformat(), "answers": perfect, "step_times": [10, 10, 10]}
    peer_group = "/api/guess/groups/famlink1/entries"
    own_group = "/api/guess/groups/famlink2/entries"
    if submission == "full-meta":
        # The original save fits under the byte limit but the extra field would not.
        game_payload["meta_json"] = {"source": "x" * 1980}
    expected_code = None if submission == "full-meta" else "famlink2"

    async def assert_restored(expected_id, expected_group=None):
        # New request and database session, independent of the submission response.
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as reader:
            result = await reader.get(
                "/api/guess/me/games", headers=signed_in, params={"day": day.isoformat()}
            )
            assert result.status_code == 200
            game = result.json()["daily_game"]
            assert game["board_entry_id"] == expected_id
            expected_meta = dict(game_payload["meta_json"])
            if expected_group is not None:
                expected_meta["group_code"] = expected_group
            assert game["meta_json"] == expected_meta

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            if carry_in:
                saved = await client.post(
                    "/api/guess/me/games/carry-in", headers=signed_in, json={"games": [game_payload]}
                )
                assert saved.status_code == 200
                assert saved.json()["saved_count"] == 1
            else:
                saved = await client.post("/api/guess/me/games", headers=signed_in, json=game_payload)
                assert saved.status_code == 200
                assert saved.json()["game"]["board_entry_id"] is None

            # Different answers must leave the saved game unlinked.
            r_mismatch = await client.post(
                "/api/guess/groups/famlink0/entries",
                headers=signed_in,
                json={
                    "day": day.isoformat(),
                    "nickname": "Devon",
                    "answers": mismatched,
                    "step_times": [10, 10, 10],
                },
            )
            assert r_mismatch.status_code == 201
            assert r_mismatch.json()["entries"][0]["is_signed_in"] is False

            await assert_restored(None)

            peer = await client.post(peer_group, json={**play, "nickname": "Peer"})
            assert peer.status_code == 201
            peer_id = peer.json()["entry_id"]

            async def assert_peer_duplicate(expected_link):
                duplicate = await client.post(
                    peer_group, headers=signed_in, json={**play, "nickname": "Player"}
                )
                assert duplicate.status_code == 200
                body = duplicate.json()
                assert body["entry_id"] == peer_id
                assert "entry_key" not in body
                assert len(body["entries"]) == 1
                assert body["entries"][0]["entry_id"] == peer_id
                await assert_restored(expected_link, expected_code if expected_link else None)
                assert body["entries"][0]["is_signed_in"] is False

            if peer_first:
                await assert_peer_duplicate(None)

            prior_id = None
            own_retry = submission in ("retry", "id-only-retry")
            if own_retry:
                first = await client.post(own_group, json={**play, "nickname": "pLaYeR"})
                assert first.status_code == 201
                prior_id = first.json()["entry_id"]
                await assert_restored(None)
                if submission == "id-only-retry":
                    # An account save with only a public ID cannot disclose a group.
                    linked = await client.post(
                        "/api/guess/me/games",
                        headers=signed_in,
                        json={**game_payload, "board_entry_id": prior_id},
                    )
                    assert linked.status_code == 200
                    await assert_restored(prior_id)
            own = await client.post(own_group, headers=signed_in, json={**play, "nickname": "Player"})
            assert own.status_code == (200 if own_retry else 201)
            matched_entry_id = own.json()["entry_id"]
            assert matched_entry_id != peer_id
            if own_retry:
                assert matched_entry_id == prior_id
            assert len(own.json()["entries"]) == 1
            assert own.json()["entries"][0]["is_signed_in"] is True
            await assert_restored(matched_entry_id, expected_code)

            # The client's subsequent sync must not drop the server's receipt.
            repeated = await client.post(
                "/api/guess/me/games",
                headers=signed_in,
                json={**game_payload, "board_entry_id": matched_entry_id},
            )
            assert repeated.status_code == 200
            assert repeated.json()["status"] == "already_saved"
            await assert_restored(matched_entry_id, expected_code)

            # A later real submission to a different group must not split the link.
            other = await client.post(
                "/api/guess/groups/famlink3/entries",
                headers=signed_in,
                json={**play, "nickname": "Player"},
            )
            assert other.status_code == 201
            assert other.json()["entry_id"] != matched_entry_id
            await assert_restored(matched_entry_id, expected_code)

            await assert_peer_duplicate(matched_entry_id)

            with session_factory() as session:
                game = session.scalar(select(GuessUserGame).where(GuessUserGame.user_id == uid1))
                assert game is not None
                assert game.board_entry_id == matched_entry_id
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_full_daily_game_is_not_downgraded_by_partial_or_lower_replay_on_me_games(monkeypatch):
    """Step-1 upgrades to full 15 cards on /me/games, and full plays never downgrade."""
    engine, session_factory = _setup_sqlite_db()
    day = date(2025, 11, 15)
    pack = _sample_pack(day.isoformat(), "p115")

    with session_factory() as session:
        user1 = User(firebase_uid="uid-up1", email="up1@example.com", display_name="Upgrade One")
        session.add(user1)
        session.commit()
        uid1 = int(user1.id)

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    monkeypatch.setattr(
        auth_deps,
        "verify_id_token",
        lambda token: {"uid": "uid-up1"} if token == "tok-up1" else None,
    )
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Save partial Step-1 (5 cards, score 40).
            r_step1 = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-up1"},
                json={
                    "game_kind": "daily",
                    "day_pt": day.isoformat(),
                    "client_game_id": "web-daily-2025-11-15",
                    "score": 40,
                    "correct_count": 2,
                    "cards_count": 5,
                    "step_times": [10],
                    "answers": _build_daily_answers(pack["cards"], count=5, hit_all=False),
                },
            )
            assert r_step1.status_code == 200
            assert r_step1.json()["game"]["cards_count"] == 5

            # 2. Complete full 15 cards (score 250) -> upgrades existing Daily row cleanly.
            r_full = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-up1"},
                json={
                    "game_kind": "daily",
                    "day_pt": day.isoformat(),
                    "client_game_id": "web-daily-2025-11-15",
                    "score": 250,
                    "correct_count": 15,
                    "cards_count": 15,
                    "step_times": [10, 12, 14],
                    "answers": _build_daily_answers(pack["cards"], count=15, hit_all=True),
                },
            )
            assert r_full.status_code == 200
            assert r_full.json()["status"] == "saved"
            assert r_full.json()["game"]["score"] == 250
            assert r_full.json()["game"]["cards_count"] == 15

            # 3. Replay partial Step-1 AND a lower 15-card run via carry-in -> never downgrades 250.
            r_downgrade_partial = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-up1"},
                json={
                    "game_kind": "daily",
                    "day_pt": day.isoformat(),
                    "client_game_id": "web-daily-2025-11-15",
                    "score": 40,
                    "correct_count": 2,
                    "cards_count": 5,
                    "step_times": [10],
                    "answers": _build_daily_answers(pack["cards"], count=5, hit_all=False),
                },
            )
            assert r_downgrade_partial.status_code == 200
            assert r_downgrade_partial.json()["status"] == "already_saved"
            assert r_downgrade_partial.json()["game"]["score"] == 250

            r_downgrade_full = await client.post(
                "/api/guess/me/games/carry-in",
                headers={"Authorization": "Bearer tok-up1"},
                json={
                    "games": [
                        {
                            "game_kind": "daily",
                            "day_pt": day.isoformat(),
                            "client_game_id": "web-daily-other-device",
                            "score": 90,
                            "correct_count": 4,
                            "cards_count": 15,
                            "step_times": [12, 12, 12],
                            "answers": _build_daily_answers(pack["cards"], count=15, hit_all=False),
                        }
                    ]
                },
            )
            assert r_downgrade_full.status_code == 200
            assert r_downgrade_full.json()["kept_existing_daily_count"] == 1
            assert r_downgrade_full.json()["results"][0]["game"]["score"] == 250

            # 4. Claims of more cards (cards_count=16) with fewer actual answers (1) leave saved 15-card play untouched on both save and carry-in.
            r_inflated_save = await client.post(
                "/api/guess/me/games",
                headers={"Authorization": "Bearer tok-up1"},
                json={
                    "game_kind": "daily",
                    "day_pt": day.isoformat(),
                    "client_game_id": "web-daily-2025-11-15",
                    "score": 10,
                    "correct_count": 1,
                    "cards_count": 16,
                    "step_times": [10],
                    "answers": _build_daily_answers(pack["cards"], count=1, hit_all=False),
                },
            )
            assert r_inflated_save.status_code == 200
            assert r_inflated_save.json()["status"] == "already_saved"
            assert r_inflated_save.json()["game"]["score"] == 250
            assert r_inflated_save.json()["game"]["cards_count"] == 15

            r_inflated_carry = await client.post(
                "/api/guess/me/games/carry-in",
                headers={"Authorization": "Bearer tok-up1"},
                json={
                    "games": [
                        {
                            "game_kind": "daily",
                            "day_pt": day.isoformat(),
                            "client_game_id": "web-daily-inflated-device",
                            "score": 10,
                            "correct_count": 1,
                            "cards_count": 16,
                            "step_times": [10],
                            "answers": _build_daily_answers(pack["cards"], count=1, hit_all=False),
                        }
                    ]
                },
            )
            assert r_inflated_carry.status_code == 200
            assert r_inflated_carry.json()["kept_existing_daily_count"] == 1
            assert r_inflated_carry.json()["results"][0]["game"]["score"] == 250

            r_stats = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-up1"})
            assert r_stats.status_code == 200
            stats = r_stats.json()
            assert stats["best_score"] == 250
            assert stats["recent_plays"][0]["score"] == 250
            assert stats["accuracy_by_topic"]["Sports"]["accuracy"] == 1.0

            with session_factory() as session:
                game = session.scalar(select(GuessUserGame).where(GuessUserGame.user_id == uid1))
                assert game is not None
                assert game.score == 250
                assert game.cards_count == 15
                answer_count = len(
                    list(session.scalars(select(GuessUserAnswer).where(GuessUserAnswer.game_id == game.id)).all())
                )
                assert answer_count == 15
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_me_stats_handles_missing_table_gracefully(monkeypatch):
    """Missing guess_user_games table returns available=False cleanly instead of 500."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[User.__table__])
    session_factory = sessionmaker(engine, expire_on_commit=False)

    with session_factory() as session:
        user1 = User(firebase_uid="uid-pre", email="pre@example.com", display_name="Pre")
        session.add(user1)
        session.commit()

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    monkeypatch.setattr(
        auth_deps,
        "verify_id_token",
        lambda token: {"uid": "uid-pre"} if token == "tok-pre" else None,
    )
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-pre"})
            assert resp.status_code == 200
            body = resp.json()
            assert body["available"] is False
            assert body["error"] == "table_missing"
            assert body["days_played"] == 0
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_integrity_error_never_fails_group_submission(monkeypatch):
    """Best-effort board_entry_id attribution never turns a concurrent IntegrityError into a 500."""
    engine, session_factory = _setup_sqlite_db()
    day = date(2025, 11, 15)
    pack = _sample_pack(day.isoformat(), "p115")

    with session_factory() as session:
        user1 = User(firebase_uid="uid-race", email="race@example.com", display_name="Race")
        session.add(user1)
        session.add(
            GuessDailyEdition(
                day_pt=day,
                edition_code="p115",
                frozen_at=datetime(2025, 11, 15, 8, 5, tzinfo=timezone.utc),
                pack_json=pack,
                source_snapshot=[],
            )
        )
        session.commit()
        user_id_1 = int(user1.id)

    perfect = [full_guess(c) for c in pack["cards"]]

    async def _raise_integrity(*_args, **_kwargs):
        raise IntegrityError("stmt", {}, Exception("concurrent board_entry_id conflict"))

    monkeypatch.setattr(
        guess_routes,
        "attach_board_entry_to_existing_daily_game",
        _raise_integrity,
    )

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    async def _override_user():
        with session_factory() as session:
            return session.get(User, user_id_1)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    app.dependency_overrides[auth_deps.get_optional_user] = _override_user

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_group = await client.post(
                "/api/guess/groups/famrace1/entries",
                json={"day": day.isoformat(), "nickname": "Maya", "answers": perfect, "step_times": [10, 10, 10]},
            )
            assert r_group.status_code == 201
            assert len(r_group.json()["entries"]) == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_me_stats_returns_slice5_comparisons_pure_luck_bias_and_friend_record(monkeypatch):
    """/me/stats returns all_accuracy, pure_luck_lead, slider_bias, and friend_record (#15642 Slice 5)."""
    engine, session_factory = _setup_sqlite_db()
    days = [date(2025, 11, 13), date(2025, 11, 14), date(2025, 11, 15)]
    packs = {d: _sample_pack(d.isoformat(), f"p{idx}") for idx, d in enumerate(days)}

    with session_factory() as session:
        user_maya = User(firebase_uid="uid-s5-maya", email="maya@example.com", display_name="Maya")
        user_devon = User(firebase_uid="uid-s5-devon", email="devon@example.com", display_name="Devon")
        session.add_all([user_maya, user_devon])
        for d, pack in packs.items():
            session.add(
                GuessDailyEdition(
                    day_pt=d,
                    edition_code=pack["code"],
                    frozen_at=datetime(d.year, d.month, d.day, 8, 5, tzinfo=timezone.utc),
                    pack_json=pack,
                    source_snapshot=[],
                )
            )
        session.commit()
        uid_maya = int(user_maya.id)
        uid_devon = int(user_devon.id)

        for idx, d in enumerate(days):
            pack = packs[d]
            cards = pack["cards"]
            maya_answers = [
                (min(100, int(c["answer"]) + 10) if c["kind"] == "chance" else full_guess(c))
                for c in cards
            ]
            if idx == 2:
                sam_answers = [full_guess(c) for c in cards]
            else:
                sam_answers = [
                    (1 - full_guess(c) if c["kind"] == "side" else 0)
                    for c in cards
                ]
            maya_group_entry = GuessGroupEntry(
                day_pt=d,
                group_code="grps5",
                nickname="Maya",
                nickname_lower="maya",
                answers=maya_answers,
                step_times=[10, 10, 10],
            )
            sam_group_entry = GuessGroupEntry(
                day_pt=d,
                group_code="grps5",
                nickname="Sam",
                nickname_lower="sam",
                answers=sam_answers,
                step_times=[12, 12, 12],
            )
            placeholder_entry = GuessGroupEntry(
                day_pt=d,
                group_code="grps5",
                nickname="Player 9912",
                nickname_lower="player 9912",
                answers=[full_guess(c) for c in cards],
                step_times=[10, 10, 10],
            )
            hidden_entry = GuessGroupEntry(
                day_pt=d,
                group_code="grps5",
                nickname="HiddenPal",
                nickname_lower="hiddenpal",
                answers=[full_guess(c) for c in cards],
                step_times=[10, 10, 10],
                hidden_at=datetime(d.year, d.month, d.day, 12, 0, tzinfo=timezone.utc),
            )
            session.add_all([maya_group_entry, sam_group_entry, placeholder_entry, hidden_entry])
            session.flush()

            scored_maya = score_answers(pack, maya_answers, [10, 10, 10])
            game_maya = GuessUserGame(
                user_id=uid_maya,
                game_kind="daily",
                day_pt=d,
                client_game_id=f"maya-{d.isoformat()}",
                edition_code=pack["code"],
                board_entry_id=int(maya_group_entry.id),
                score=scored_maya["points"],
                correct_count=sum(1 for p in scored_maya["card_points"] if p > 0),
                cards_count=15,
            )
            session.add(game_maya)
            session.flush()

            for card_idx, card in enumerate(cards):
                is_slider = card["kind"] in ("chance", "duo")
                topic = "Stars" if is_slider else str(card["topic"])
                guess_val = maya_answers[card_idx]
                ans_val = int(card["answer"])
                pts = scored_maya["card_points"][card_idx]
                session.add(
                    GuessUserAnswer(
                        game_id=int(game_maya.id),
                        user_id=uid_maya,
                        game_kind="daily",
                        day_pt=d,
                        card_index=card_idx,
                        card_id=card["id"],
                        card_kind=card["kind"],
                        topic=topic,
                        categories_snapshot=[],
                        guess_value=guess_val,
                        answer_value=ans_val,
                        abs_error=float(abs(guess_val - ans_val)),
                        signed_bias=float(guess_val - ans_val) if is_slider else None,
                        is_correct=(pts > 0),
                        points=pts,
                    )
                )

            game_devon = GuessUserGame(
                user_id=uid_devon,
                game_kind="daily",
                day_pt=d,
                client_game_id=f"devon-{d.isoformat()}",
                edition_code=pack["code"],
                score=60,
                correct_count=3,
                cards_count=15,
            )
            session.add(game_devon)
            session.flush()
            for card_idx, card in enumerate(cards):
                is_slider = card["kind"] in ("chance", "duo")
                topic = "Stars" if is_slider else str(card["topic"])
                session.add(
                    GuessUserAnswer(
                        game_id=int(game_devon.id),
                        user_id=uid_devon,
                        game_kind="daily",
                        day_pt=d,
                        card_index=card_idx,
                        card_id=card["id"],
                        card_kind=card["kind"],
                        topic=topic,
                        categories_snapshot=[],
                        guess_value=0,
                        answer_value=1,
                        abs_error=1.0,
                        signed_bias=None,
                        is_correct=False,
                        points=0,
                    )
                )

        session.commit()

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    monkeypatch.setattr(
        auth_deps,
        "verify_id_token",
        lambda token: {"uid": "uid-s5-maya"} if token == "tok-maya-s5" else None,
    )
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-maya-s5"})
            assert resp.status_code == 200
            body = resp.json()
            assert body["available"] is True
            assert body["days_played"] == 3
            assert body["accuracy_by_topic"]["Sports"]["accuracy"] == 1.0
            assert body["accuracy_by_topic"]["Sports"]["all_accuracy"] is None
            assert body["accuracy_by_topic"]["Sports"]["all_cards"] is None
            assert body["pure_luck_lead"] is not None
            assert body["pure_luck_lead"]["total_days"] == 3
            assert body["pure_luck_lead"]["beat_days"] == 3
            assert body["slider_bias"] == {
                "topic": "Stars",
                "mean_points": 10.0,
                "rounded_points": 10,
                "direction": "high",
                "cards": 30,
            }
            assert body["friend_record"] == {
                "nickname": "Sam",
                "wins": 2,
                "games": 3,
            }
            # This database has no store of bot games: no record, and everything above still came.
            assert body["bots_record"] is None

            # The bots played badly on the first day, not at all on the second and perfectly on the third.
            def _bots(pack, answers):
                return SimpleNamespace(
                    payload={
                        "cards": guess_bots.cards_fingerprint(pack["cards"]),
                        "games": {"fable": {"answers": answers, "reasons": [""] * 15}},
                    }
                )

            stored = {
                guess_bots.snapshot_identity(days[0].isoformat()): _bots(packs[days[0]], [0] * 15),
                guess_bots.snapshot_identity(days[2].isoformat()): _bots(
                    packs[days[2]], [full_guess(c) for c in packs[days[2]]["cards"]]
                ),
            }
            second_day = "missing"

            async def _read(_db, identities, **_kwargs):
                return {
                    one: EnvelopeRead(status="ok", tier="durable", envelope=stored[one])
                    if one in stored
                    else EnvelopeRead(status=second_day, tier="durable")
                    for one in identities
                }

            monkeypatch.setattr(guess_routes, "read_snapshots", _read)
            resp = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-maya-s5"})
            assert resp.json()["bots_record"] == {"beat_days": 1, "total_days": 2}

            # Five answers saved for a day are no finished game, whatever they scored.
            def _save_first_day(cards_count):
                with session_factory() as session:
                    row = session.scalar(
                        select(GuessUserGame).where(
                            GuessUserGame.user_id == uid_maya, GuessUserGame.day_pt == days[0]
                        )
                    )
                    row.cards_count = cards_count
                    session.commit()

            for cards_count, record in (
                (5, {"beat_days": 0, "total_days": 1}),
                (15, {"beat_days": 1, "total_days": 2}),
            ):
                _save_first_day(cards_count)
                resp = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-maya-s5"})
                assert resp.json()["bots_record"] == record

            # A day that can't be read would make the record a wrong one.
            second_day = "unavailable"
            resp = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-maya-s5"})
            assert resp.json()["bots_record"] is None
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_me_stats_all_topic_totals_uses_bounded_window_and_redis_cache(monkeypatch):
    """Community topic totals exclude reader, require >=5 other players, bound 30 PT days, and cache in Redis."""
    from datetime import timedelta

    engine, session_factory = _setup_sqlite_db()
    today = date(2025, 11, 15)
    in_window_day = today
    stale_day = today - timedelta(days=35)
    pack_today = _sample_pack(in_window_day.isoformat(), "ptoday")
    pack_stale = _sample_pack(stale_day.isoformat(), "pstale")

    with session_factory() as session:
        maya = User(firebase_uid="uid-cache-maya", email="maya@example.com", display_name="Maya")
        others = [
            User(
                firebase_uid=f"uid-cache-other-{idx}",
                email=f"other{idx}@example.com",
                display_name=f"Player{idx}",
            )
            for idx in range(5)
        ]
        session.add_all([maya, *others])
        session.add(
            GuessDailyEdition(
                day_pt=in_window_day,
                edition_code=pack_today["code"],
                frozen_at=datetime(2025, 11, 15, 8, 5, tzinfo=timezone.utc),
                pack_json=pack_today,
                source_snapshot=[],
            )
        )
        session.commit()
        uid_maya = int(maya.id)
        other_ids = [int(u.id) for u in others]

        game_maya = GuessUserGame(
            user_id=uid_maya,
            game_kind="daily",
            day_pt=in_window_day,
            client_game_id="maya-win",
            edition_code=pack_today["code"],
            score=200,
            correct_count=5,
            cards_count=5,
        )
        session.add(game_maya)
        other_games = []
        for idx, uid_other in enumerate(other_ids):
            g = GuessUserGame(
                user_id=uid_other,
                game_kind="daily",
                day_pt=in_window_day,
                client_game_id=f"other-{idx}-win",
                edition_code=pack_today["code"],
                score=0,
                correct_count=1 if idx < 2 else 0,
                cards_count=2,
            )
            other_games.append(g)
            session.add(g)
        game_other_stale = GuessUserGame(
            user_id=other_ids[0],
            game_kind="daily",
            day_pt=stale_day,
            client_game_id="other-stale",
            edition_code=pack_stale["code"],
            score=0,
            correct_count=0,
            cards_count=20,
        )
        session.add(game_other_stale)
        session.flush()

        for i in range(5):
            session.add(
                GuessUserAnswer(
                    game_id=int(game_maya.id),
                    user_id=uid_maya,
                    game_kind="daily",
                    day_pt=in_window_day,
                    card_index=i,
                    card_id=f"c_m_{i}",
                    card_kind="side",
                    topic="Sports",
                    categories_snapshot=[],
                    guess_value=1,
                    answer_value=1,
                    abs_error=0.0,
                    signed_bias=None,
                    is_correct=True,
                    points=20,
                )
            )
        # 5 other players * 2 cards = 10 other cards (4 hits -> 0.40 other accuracy).
        for idx, g_other in enumerate(other_games):
            for c_idx in range(2):
                hit = idx < 2
                session.add(
                    GuessUserAnswer(
                        game_id=int(g_other.id),
                        user_id=other_ids[idx],
                        game_kind="daily",
                        day_pt=in_window_day,
                        card_index=c_idx,
                        card_id=f"c_o_{idx}_{c_idx}",
                        card_kind="side",
                        topic="Sports",
                        categories_snapshot=[],
                        guess_value=1 if hit else 0,
                        answer_value=1,
                        abs_error=0.0 if hit else 1.0,
                        signed_bias=None,
                        is_correct=hit,
                        points=20 if hit else 0,
                    )
                )
        # Stale >30d answers must NOT inflate all_cards or shift all_accuracy.
        for i in range(20):
            session.add(
                GuessUserAnswer(
                    game_id=int(game_other_stale.id),
                    user_id=other_ids[0],
                    game_kind="daily",
                    day_pt=stale_day,
                    card_index=i,
                    card_id=f"c_old_{i}",
                    card_kind="side",
                    topic="Sports",
                    categories_snapshot=[],
                    guess_value=0,
                    answer_value=1,
                    abs_error=1.0,
                    signed_bias=None,
                    is_correct=False,
                    points=0,
                )
            )
        session.commit()

    redis_store: dict[str, str] = {}
    set_calls: list[tuple[str, int | None]] = []

    class _FakeRedis:
        async def get(self, key: str):
            return redis_store.get(key)

        async def set(self, key: str, value: str, ex: int | None = None):
            set_calls.append((key, ex))
            redis_store[key] = value

    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: _FakeRedis())
    monkeypatch.setattr(
        auth_deps,
        "verify_id_token",
        lambda token: {"uid": "uid-cache-maya"} if token == "tok-cache-maya" else None,
    )

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r1 = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-cache-maya"})
            assert r1.status_code == 200
            sports = r1.json()["accuracy_by_topic"]["Sports"]
            assert sports["all_cards"] == 10  # 5 other players * 2 cards; Maya (5 hits) + 20 stale excluded
            assert sports["all_accuracy"] == 0.4
            assert len(set_calls) == 1
            assert set_calls[0][1] == guess_routes._ALL_TOPIC_TOTALS_CACHE_TTL_S

            # Verify cached entry overrides any subsequent DB query (after subtracting Maya's 5 hits / 5 cards / 1 player).
            cached_key = set_calls[0][0]
            redis_store[cached_key] = json.dumps({"Sports": {"cards": 17, "hits": 14, "players": 6}})
            r2 = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-cache-maya"})
            assert r2.status_code == 200
            assert r2.json()["accuracy_by_topic"]["Sports"]["all_cards"] == 12
            assert r2.json()["accuracy_by_topic"]["Sports"]["all_accuracy"] == 0.75
            assert len(set_calls) == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_me_stats_all_accuracy_requires_five_other_players_and_excludes_self(monkeypatch):
    """all_accuracy is withheld alone or with 4 other players, and shown at 5 others excluding self."""
    engine, session_factory = _setup_sqlite_db()
    day = date(2025, 11, 15)
    pack = _sample_pack(day.isoformat(), "pmin5")

    with session_factory() as session:
        maya = User(firebase_uid="uid-5p-maya", email="maya5p@example.com", display_name="Maya")
        others = [
            User(firebase_uid=f"uid-5p-o{i}", email=f"o{i}@example.com", display_name=f"Other{i}")
            for i in range(5)
        ]
        session.add_all([maya, *others])
        session.commit()
        uid_maya = int(maya.id)
        other_ids = [int(u.id) for u in others]

        game_maya = GuessUserGame(
            user_id=uid_maya,
            game_kind="daily",
            day_pt=day,
            client_game_id="maya-5p",
            edition_code=pack["code"],
            score=200,
            correct_count=5,
            cards_count=5,
        )
        session.add(game_maya)
        session.flush()
        for i in range(5):
            session.add(
                GuessUserAnswer(
                    game_id=int(game_maya.id),
                    user_id=uid_maya,
                    game_kind="daily",
                    day_pt=day,
                    card_index=i,
                    card_id=f"c_m_{i}",
                    card_kind="side",
                    topic="Tech",
                    categories_snapshot=[],
                    guess_value=1,
                    answer_value=1,
                    abs_error=0.0,
                    signed_bias=None,
                    is_correct=True,
                    points=20,
                )
            )
        session.commit()

    def _add_other_player(idx: int, hits: int, cards: int):
        with session_factory() as session:
            g = GuessUserGame(
                user_id=other_ids[idx],
                game_kind="daily",
                day_pt=day,
                client_game_id=f"other-5p-{idx}",
                edition_code=pack["code"],
                score=hits * 20,
                correct_count=hits,
                cards_count=cards,
            )
            session.add(g)
            session.flush()
            for c_idx in range(cards):
                hit = c_idx < hits
                session.add(
                    GuessUserAnswer(
                        game_id=int(g.id),
                        user_id=other_ids[idx],
                        game_kind="daily",
                        day_pt=day,
                        card_index=c_idx,
                        card_id=f"c_o{idx}_{c_idx}",
                        card_kind="side",
                        topic="Tech",
                        categories_snapshot=[],
                        guess_value=1 if hit else 0,
                        answer_value=1,
                        abs_error=0.0 if hit else 1.0,
                        signed_bias=None,
                        is_correct=hit,
                        points=20 if hit else 0,
                    )
                )
            session.commit()

    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: None)
    monkeypatch.setattr(
        auth_deps,
        "verify_id_token",
        lambda token: {"uid": "uid-5p-maya"} if token == "tok-5p-maya" else None,
    )

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Reader alone: withheld
            r_alone = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-5p-maya"})
            assert r_alone.status_code == 200
            tech_alone = r_alone.json()["accuracy_by_topic"]["Tech"]
            assert tech_alone["all_accuracy"] is None
            assert tech_alone["all_cards"] is None

            # 2. Reader + 4 other players (8 other cards >= 5 cards, but < 5 other players): withheld
            for idx in range(4):
                _add_other_player(idx, hits=0, cards=2)
            r_four = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-5p-maya"})
            assert r_four.status_code == 200
            tech_four = r_four.json()["accuracy_by_topic"]["Tech"]
            assert tech_four["all_accuracy"] is None
            assert tech_four["all_cards"] is None

            # 3. 5th other player (2 hits / 2 cards -> total 2 hits / 10 other cards = 0.2): shown, Maya's 5/5 excluded
            _add_other_player(4, hits=2, cards=2)
            r_five = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-5p-maya"})
            assert r_five.status_code == 200
            tech_five = r_five.json()["accuracy_by_topic"]["Tech"]
            assert tech_five["cards"] == 5
            assert tech_five["accuracy"] == 1.0
            assert tech_five["all_cards"] == 10
            assert tech_five["all_accuracy"] == 0.2
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_me_stats_bounds_pure_luck_lead_and_friend_record_to_90_days(monkeypatch):
    """Pure Luck lead and friend record scan only _LEADER_AND_FRIEND_WINDOW_DAYS (90 PT days)."""
    from datetime import timedelta

    engine, session_factory = _setup_sqlite_db()
    today = date(2025, 11, 15)
    old_days = [today - timedelta(days=95 + i) for i in range(4)]

    with session_factory() as session:
        maya = User(firebase_uid="uid-90d-maya", email="maya90@example.com", display_name="Maya")
        session.add(maya)
        session.commit()
        uid_maya = int(maya.id)

        for d in old_days:
            pack = _sample_pack(d.isoformat(), f"p{d.strftime('%m%d')}")
            session.add(
                GuessDailyEdition(
                    day_pt=d,
                    edition_code=pack["code"],
                    frozen_at=datetime(d.year, d.month, d.day, 8, 5, tzinfo=timezone.utc),
                    pack_json=pack,
                    source_snapshot=[],
                )
            )
            maya_answers = [full_guess(c) for c in pack["cards"]]
            sam_answers = [0 for _ in pack["cards"]]
            m_entry = GuessGroupEntry(
                day_pt=d,
                group_code="grp90d",
                nickname="Maya",
                nickname_lower="maya",
                answers=maya_answers,
                step_times=[10, 10, 10],
            )
            s_entry = GuessGroupEntry(
                day_pt=d,
                group_code="grp90d",
                nickname="Sam",
                nickname_lower="sam",
                answers=sam_answers,
                step_times=[10, 10, 10],
            )
            session.add_all([m_entry, s_entry])
            session.flush()
            scored = score_answers(pack, maya_answers, [10, 10, 10])
            game = GuessUserGame(
                user_id=uid_maya,
                game_kind="daily",
                day_pt=d,
                client_game_id=f"maya-90d-{d.isoformat()}",
                edition_code=pack["code"],
                board_entry_id=int(m_entry.id),
                score=scored["points"],
                correct_count=15,
                cards_count=15,
            )
            session.add(game)
            session.flush()
            for idx, card in enumerate(pack["cards"]):
                session.add(
                    GuessUserAnswer(
                        game_id=int(game.id),
                        user_id=uid_maya,
                        game_kind="daily",
                        day_pt=d,
                        card_index=idx,
                        card_id=card["id"],
                        card_kind=card["kind"],
                        topic=str(card["topic"]),
                        categories_snapshot=[],
                        guess_value=maya_answers[idx],
                        answer_value=int(card["answer"]),
                        abs_error=0.0,
                        signed_bias=None,
                        is_correct=True,
                        points=scored["card_points"][idx],
                    )
                )
        session.commit()

    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: None)
    monkeypatch.setattr(
        auth_deps,
        "verify_id_token",
        lambda token: {"uid": "uid-90d-maya"} if token == "tok-90d-maya" else None,
    )

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    try:
        assert guess_routes._LEADER_AND_FRIEND_WINDOW_DAYS == 90
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-90d-maya"})
            assert resp.status_code == 200
            body = resp.json()
            assert body["days_played"] == 4
            assert body["best_score"] is not None
            assert body["pure_luck_lead"] is None
            assert body["friend_record"] is None
            assert body["bots_record"] is None
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_friend_record_keys_by_board_and_nickname_separately():
    """Two different boards reusing the same friend nickname never merge into one friend record."""
    from app.utils.guess_daily import _summarize_friend_record

    d1 = date(2025, 11, 14)
    d2 = date(2025, 11, 15)
    # 2 games vs Sam on board grpa (1 win), plus 2 games vs another Sam on grpb (0 wins).
    rec = _summarize_friend_record(
        [
            {"day_pt": d1, "group_code": "grpa", "nickname": "Sam", "my_points": 200, "opp_points": 150},
            {"day_pt": d2, "group_code": "grpa", "nickname": "Sam", "my_points": 120, "opp_points": 160},
            {"day_pt": d1, "group_code": "grpb", "nickname": "Sam", "my_points": 100, "opp_points": 150},
            {"day_pt": d2, "group_code": "grpb", "nickname": "Sam", "my_points": 110, "opp_points": 140},
        ]
    )
    assert rec == {"nickname": "Sam", "wins": 1, "games": 2}


@pytest.mark.asyncio
async def test_me_stats_propagates_enrichment_operational_errors(monkeypatch):
    """Enrichment failures (OperationalError on community/edition queries) fail loudly instead of masking empty data."""
    from sqlalchemy.exc import OperationalError as SaOperationalError

    engine, session_factory = _setup_sqlite_db()
    day = date(2025, 11, 15)
    pack = _sample_pack(day.isoformat(), "perr")
    with session_factory() as session:
        maya = User(firebase_uid="uid-err-maya", email="maya@example.com", display_name="Maya")
        session.add(maya)
        session.flush()
        session.add(
            GuessUserGame(
                user_id=int(maya.id),
                game_kind="daily",
                day_pt=day,
                client_game_id="maya-err",
                edition_code=pack["code"],
                score=100,
                correct_count=5,
                cards_count=15,
            )
        )
        session.commit()

    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: None)

    async def _fail_execute(_stmt, _params=None):
        raise SaOperationalError("SELECT 1", {}, Exception("simulated enrichment failure"))

    async def _override_db():
        with session_factory() as session:
            wrapped = _SyncAsyncSession(session)
            wrapped.execute = _fail_execute  # type: ignore[method-assign]
            yield wrapped

    monkeypatch.setattr(
        auth_deps,
        "verify_id_token",
        lambda token: {"uid": "uid-err-maya"} if token == "tok-err-maya" else None,
    )
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    try:
        async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test") as client:
            resp = await client.get("/api/guess/me/stats", headers={"Authorization": "Bearer tok-err-maya"})
            assert resp.status_code == 500
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
