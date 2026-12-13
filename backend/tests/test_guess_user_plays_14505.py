"""Tests for #14505 Piece 4 — signed-in /guess saved plays, streaks, topic accuracy, and board flag."""

from __future__ import annotations

import contextlib
from datetime import date, datetime, timezone
from pathlib import Path
import json

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.dependencies import auth as auth_deps
from app.main import app
from app.models.models import Base, GuessDailyEdition, GuessGroupEntry, GuessUserPlay, User
from app.routes import guess as guess_routes
from app.services.database import get_db, get_db_rw
from app.utils.guess_daily import full_guess

SCHEDULE_PATH = Path(__file__).resolve().parents[1] / "data" / "guess" / "daily_schedule.json"


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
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


@pytest.fixture(autouse=True)
def _freeze_clock_14505(monkeypatch):
    from app.utils import guess_daily as gd_mod

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            base = datetime(2026, 12, 4, 20, 0, 0, tzinfo=timezone.utc)
            return base.astimezone(tz) if tz is not None else base.replace(tzinfo=None)

    monkeypatch.setattr(gd_mod, "datetime", _FrozenDatetime)
    monkeypatch.setattr(gd_mod, "today_pt", lambda now=None: date(2026, 12, 4))
    monkeypatch.setattr(guess_routes, "today_pt", lambda now=None: date(2026, 12, 4))
    guess_routes._reset_rate_limits_for_tests()
    yield
    guess_routes._reset_rate_limits_for_tests()


@pytest.mark.asyncio
async def test_me_endpoints_require_authentication():
    """Signed-out requests to /me/plays and /me/stats are rejected cleanly."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_post = await client.post(
            "/api/guess/me/plays",
            json={"answers": [0] * 15, "step_times": [10, 10, 10]},
        )
        assert r_post.status_code in (401, 403)
        r_get = await client.get("/api/guess/me/stats")
        assert r_get.status_code in (401, 403)


@pytest.mark.asyncio
async def test_signed_in_plays_streaks_accuracy_and_board_flag():
    """Signed-in plays compute streaks & topic accuracy, and mark is_signed_in without PII."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            GuessDailyEdition.__table__,
            GuessGroupEntry.__table__,
            GuessUserPlay.__table__,
        ],
    )
    session_factory = sessionmaker(engine, expire_on_commit=False)

    with session_factory() as session:
        user1 = User(
            firebase_uid="uid-player-1",
            email="player1@example.com",
            display_name="Player One",
        )
        session.add(user1)
        for day_val, code in [
            (date(2026, 12, 1), "p101"),
            (date(2026, 12, 3), "p103"),
            (date(2026, 12, 4), "p104"),
        ]:
            session.add(
                GuessDailyEdition(
                    day_pt=day_val,
                    edition_code=code,
                    frozen_at=datetime(day_val.year, day_val.month, day_val.day, 8, 5, tzinfo=timezone.utc),
                    pack_json=_sample_pack(day_val.isoformat(), code),
                    source_snapshot=[],
                )
            )
        session.commit()
        user_id_1 = int(user1.id)

    pack_dec4 = _sample_pack("2026-12-04", "p104")
    perfect_answers = [full_guess(c) for c in pack_dec4["cards"]]
    partial_easy_answers = perfect_answers[:5]

    current_user_holder: dict[str, User | None] = {"user": None}

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    async def _override_current_user():
        with session_factory() as session:
            return session.get(User, user_id_1)

    async def _override_optional_user():
        u = current_user_holder["user"]
        if u is None:
            return None
        with session_factory() as session:
            return session.get(User, int(u.id))

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    app.dependency_overrides[auth_deps.get_current_user] = _override_current_user
    app.dependency_overrides[auth_deps.get_optional_user] = _override_optional_user

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Older day (Dec 1) + consecutive streak days (Dec 3 & Dec 4)
            r_dec1 = await client.post(
                "/api/guess/me/plays",
                json={"day": "2026-12-01", "answers": partial_easy_answers, "step_times": [12]},
            )
            assert r_dec1.status_code == 200

            r_dec3 = await client.post(
                "/api/guess/me/plays",
                json={"day": "2026-12-03", "answers": perfect_answers, "step_times": [10, 12, 14]},
            )
            assert r_dec3.status_code == 200

            # Signed-in group submission links GuessUserPlay + marks board entry is_signed_in=True
            with session_factory() as session:
                current_user_holder["user"] = session.get(User, user_id_1)
            r_group_signed = await client.post(
                "/api/guess/groups/fam12345/entries",
                json={
                    "day": "2026-12-04",
                    "nickname": "Alex",
                    "answers": perfect_answers,
                    "step_times": [10, 11, 12],
                },
            )
            assert r_group_signed.status_code == 201
            signed_entry_id = int(r_group_signed.json()["entry_id"])

            # Guest group submission leaves is_signed_in=False
            current_user_holder["user"] = None
            r_group_guest = await client.post(
                "/api/guess/groups/fam12345/entries",
                json={
                    "day": "2026-12-04",
                    "nickname": "GuestSam",
                    "answers": perfect_answers,
                    "step_times": [15, 15, 15],
                },
            )
            assert r_group_guest.status_code == 201
            group_payload = r_group_guest.json()
            guest_entry_id = int(group_payload["entry_id"])
            by_nick = {e["nickname"]: e for e in group_payload["entries"]}
            assert by_nick["Alex"]["is_signed_in"] is True
            assert by_nick["GuestSam"]["is_signed_in"] is False

            # Zero user_id or email leaked onto group or public board payloads
            raw_group = json.dumps(group_payload)
            assert "user_id" not in raw_group and "player1@example.com" not in raw_group

            r_pub = await client.get("/api/guess/board?day=2026-12-04")
            assert r_pub.status_code == 200
            pub_payload = r_pub.json()
            pub_by_id = {e["entry_id"]: e for e in pub_payload["entries"]}
            assert pub_by_id[signed_entry_id]["is_signed_in"] is True
            assert pub_by_id[guest_entry_id]["is_signed_in"] is False
            raw_pub = json.dumps(pub_payload)
            assert "user_id" not in raw_pub and "player1@example.com" not in raw_pub

            # Check /api/guess/me/stats: current_streak=2 (Dec 3 & Dec 4), best_streak=2, 3 days played
            r_stats = await client.get("/api/guess/me/stats")
            assert r_stats.status_code == 200
            stats = r_stats.json()
            assert stats["available"] is True
            assert stats["days_played"] == 3
            assert stats["current_streak"] == 2
            assert stats["best_streak"] == 2
            assert stats["best_score"] == 250
            assert "Sports" in stats["accuracy_by_topic"]
            assert stats["accuracy_by_topic"]["Sports"]["accuracy"] == 1.0
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_full_play_is_not_downgraded_by_later_partial_or_lower_replay():
    """Finishing all 15 cards then submitting Step-1 or a lower score preserves the better play."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            GuessDailyEdition.__table__,
            GuessGroupEntry.__table__,
            GuessUserPlay.__table__,
        ],
    )
    session_factory = sessionmaker(engine, expire_on_commit=False)

    with session_factory() as session:
        user1 = User(
            firebase_uid="uid-upgrade-guard",
            email="upgrade@example.com",
            display_name="Upgrade Player",
        )
        session.add(user1)
        session.add(
            GuessDailyEdition(
                day_pt=date(2026, 12, 4),
                edition_code="p104",
                frozen_at=datetime(2026, 12, 4, 8, 5, tzinfo=timezone.utc),
                pack_json=_sample_pack("2026-12-04", "p104"),
                source_snapshot=[],
            )
        )
        session.commit()
        user_id_1 = int(user1.id)

    pack = _sample_pack("2026-12-04", "p104")
    perfect = [full_guess(c) for c in pack["cards"]]
    partial = perfect[:5]
    worse_full = [0 for _ in pack["cards"]]

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    async def _override_user():
        with session_factory() as session:
            return session.get(User, user_id_1)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    app.dependency_overrides[auth_deps.get_current_user] = _override_user
    app.dependency_overrides[auth_deps.get_optional_user] = _override_user

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_full = await client.post(
                "/api/guess/me/plays",
                json={"day": "2026-12-04", "answers": perfect, "step_times": [10, 12, 14]},
            )
            assert r_full.status_code == 200
            assert r_full.json()["points"] == 250

            # Follow up with Step-1 (5 cards) via /solo/entries: score & 15 answers must stay 250.
            r_step1 = await client.post(
                "/api/guess/solo/entries",
                json={"day": "2026-12-04", "answers": partial, "step_times": [10]},
            )
            assert r_step1.status_code == 200

            # Follow up with a lower 15-card replay via a group board: score stays 250 while board_entry_id attaches.
            r_group = await client.post(
                "/api/guess/groups/fam99999/entries",
                json={"day": "2026-12-04", "nickname": "Maya", "answers": worse_full, "step_times": [10, 10, 10]},
            )
            assert r_group.status_code == 201
            group_entry_id = int(r_group.json()["entry_id"])

            r_stats = await client.get("/api/guess/me/stats")
            assert r_stats.status_code == 200
            stats = r_stats.json()
            assert stats["best_score"] == 250
            assert stats["recent_plays"][0]["score"] == 250
            assert stats["accuracy_by_topic"]["Sports"]["accuracy"] == 1.0

            with session_factory() as session:
                row = session.query(GuessUserPlay).filter_by(user_id=user_id_1).one()
                assert len(row.answers) == 15
                assert int(row.score) == 250
                assert row.board_entry_id == group_entry_id
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_integrity_error_never_fails_solo_or_group_submission(monkeypatch):
    """Best-effort signed-in attribution never turns a concurrent IntegrityError into a 500."""
    from sqlalchemy.exc import IntegrityError

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            GuessDailyEdition.__table__,
            GuessGroupEntry.__table__,
            GuessUserPlay.__table__,
        ],
    )
    session_factory = sessionmaker(engine, expire_on_commit=False)

    with session_factory() as session:
        user1 = User(firebase_uid="uid-race", email="race@example.com", display_name="Race")
        session.add(user1)
        session.add(
            GuessDailyEdition(
                day_pt=date(2026, 12, 4),
                edition_code="p104",
                frozen_at=datetime(2026, 12, 4, 8, 5, tzinfo=timezone.utc),
                pack_json=_sample_pack("2026-12-04", "p104"),
                source_snapshot=[],
            )
        )
        session.commit()
        user_id_1 = int(user1.id)

    pack = _sample_pack("2026-12-04", "p104")
    perfect = [full_guess(c) for c in pack["cards"]]

    async def _raise_integrity(*_args, **_kwargs):
        raise IntegrityError("stmt", {}, Exception("UNIQUE constraint failed: uq_guess_user_plays_user_day"))

    monkeypatch.setattr(guess_routes, "upsert_signed_in_user_play", _raise_integrity)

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
            r_solo = await client.post(
                "/api/guess/solo/entries",
                json={"day": "2026-12-04", "answers": perfect, "step_times": [10, 10, 10]},
            )
            assert r_solo.status_code == 200
            assert r_solo.json()["points"] == 250

            r_group = await client.post(
                "/api/guess/groups/famrace1/entries",
                json={"day": "2026-12-04", "nickname": "Maya", "answers": perfect, "step_times": [10, 10, 10]},
            )
            assert r_group.status_code == 201
            assert len(r_group.json()["entries"]) == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_me_stats_handles_missing_table_gracefully():
    """Pre-migration queries on /api/guess/me/stats return available=False cleanly."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[User.__table__])
    session_factory = sessionmaker(engine, expire_on_commit=False)

    with session_factory() as session:
        user1 = User(firebase_uid="uid-pre", email="pre@example.com", display_name="Pre")
        session.add(user1)
        session.commit()
        uid = int(user1.id)

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[auth_deps.get_current_user] = lambda: User(id=uid, email="pre@example.com")
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/api/guess/me/stats")
            assert resp.status_code == 200
            body = resp.json()
            assert body["available"] is False
            assert body["error"] == "table_missing"
            assert body["days_played"] == 0
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
