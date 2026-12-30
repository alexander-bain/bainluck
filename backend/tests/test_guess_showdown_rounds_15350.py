"""Tests for link-shared Showdown rounds (#15350, Calls 272 & 273, 745: A)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.models.models import Base, GuessShowdownRound, GuessShowdownSeat
from app.routes import guess as guess_routes
from app.routes import guess_showdown as showdown_routes
from app.services.database import get_db, get_db_rw


class _SyncAsyncSessionAdapter:
    def __init__(self, sync_session):
        self._s = sync_session
        self.bind = sync_session.bind

    def add(self, obj):
        self._s.add(obj)

    def add_all(self, objs):
        self._s.add_all(objs)

    async def execute(self, stmt, *args, **kwargs):
        return self._s.execute(stmt, *args, **kwargs)

    async def scalar(self, stmt, *args, **kwargs):
        return self._s.scalar(stmt, *args, **kwargs)

    async def scalars(self, stmt, *args, **kwargs):
        return self._s.scalars(stmt, *args, **kwargs)

    async def flush(self):
        self._s.flush()

    async def commit(self):
        self._s.commit()

    async def rollback(self):
        self._s.rollback()

    async def close(self):
        self._s.close()


def _make_sqlite_async_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            GuessShowdownRound.__table__,
            GuessShowdownSeat.__table__,
        ],
    )
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    sync_sess = factory()
    return engine, sync_sess, _SyncAsyncSessionAdapter(sync_sess)


class _FakeRedis:
    def __init__(self, initial: int = 0, fail: bool = False):
        self.counts: dict[str, int] = {}
        self.initial = initial
        self.fail = fail

    async def incr(self, key: str) -> int:
        if self.fail:
            raise RuntimeError("redis down")
        next_val = self.counts.get(key, self.initial) + 1
        self.counts[key] = next_val
        return next_val

    async def expire(self, key: str, ttl: int) -> bool:
        return True


def _sample_rodeo_cards(count: int = 24) -> dict:
    topics = ["Sports", "Stars", "Odd stuff"]
    cards = []
    for idx in range(1, count + 1):
        cards.append(
            {
                "id": f"srv-{idx}",
                "card_id": idx,
                "market_id": 1000 + idx,
                "outcome_id": 2000 + idx,
                "topic": topics[(idx - 1) % 3],
                "prompt": f"Card {idx} happens",
                "sub": f"Context {idx}",
                "answer": 20 + ((idx * 7) % 65),
                "source": "polymarket",
                "tags": {"emoji": "🎯"},
                "version": 1,
            }
        )
    return {"cards": cards}


@pytest.mark.asyncio
async def test_showdown_create_redacted_read_entries_and_rematch_15350(monkeypatch):
    """End-to-end #15350 Step 3 contract: create, redact, play, replay, tiebreak, rematch."""
    engine, sync_sess, async_db = _make_sqlite_async_session()
    fake_redis = _FakeRedis()

    async def _override_db():
        yield async_db

    async def _fake_load_rodeo(db, *, now_utc=None, limit=120, showdown_recent_ids):
        return _sample_rodeo_cards(24)

    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: fake_redis)
    monkeypatch.setattr(showdown_routes, "load_served_rodeo_cards", _fake_load_rodeo)
    monkeypatch.setattr(
        showdown_routes,
        "_enforce_showdown_windows",
        lambda *a, **kw: asyncio.sleep(0),
    )
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Unknown round is 404, never an empty round.
            r_unknown = await client.get("/api/guess/showdown/rounds/nonexistent99")
            assert r_unknown.status_code == 404
            assert r_unknown.headers["cache-control"] == "no-store"

            # Create round (server deals 10 cards + 10 Pure Luck draws, returning public view only).
            r_create = await client.post(
                "/api/guess/showdown/rounds",
                json={"create_key": "create-key-round-1"},
            )
            assert r_create.status_code == 201
            assert r_create.headers["cache-control"] == "no-store"
            created = r_create.json()
            code = created["round_code"]
            assert created["share_path"] == f"/guess/showdown/r/{code}"
            assert len(created["cards"]) == 10
            assert "luck_guesses" not in created
            assert all("answer" not in c for c in created["cards"])

            # Idempotent create_key replay returns 200 with public view only (no answers/draws).
            r_replay_create = await client.post(
                "/api/guess/showdown/rounds",
                json={"create_key": "create-key-round-1"},
            )
            assert r_replay_create.status_code == 200
            replay_body = r_replay_create.json()
            assert replay_body["round_code"] == code
            assert replay_body["cards"] == created["cards"]
            assert "luck_guesses" not in replay_body
            assert all("answer" not in c for c in replay_body["cards"])

            # Unsubmitted caller sees only card prompts & no answers/draws/guesses.
            r_anon = await client.get(f"/api/guess/showdown/rounds/{code}")
            assert r_anon.status_code == 200
            assert r_anon.headers["cache-control"] == "no-store"
            anon_body = r_anon.json()
            assert "luck_guesses" not in anon_body
            assert "result" not in anon_body
            assert "viewer_seat" not in anon_body
            assert "completed" not in anon_body
            assert all("answer" not in c for c in anon_body["cards"])

            # Seat 1 submits exact answers (read from DB in test; never exposed before entry).
            stored_round = sync_sess.scalar(
                select(GuessShowdownRound).where(GuessShowdownRound.round_code == code)
            )
            assert stored_round is not None
            assert len(stored_round.luck_guesses) == 10
            assert all(0 <= g <= 100 for g in stored_round.luck_guesses)
            exact_answers = [c["answer"] for c in stored_round.cards_json]
            assert all(5 <= a <= 95 for a in exact_answers)
            r_s1 = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json={
                    "nickname": "Mara",
                    "guesses": exact_answers,
                    "seat_token": "seat-1-secret-token-1234",
                },
            )
            assert r_s1.status_code == 200
            assert r_s1.json()["viewer_seat"] == 1
            assert len(r_s1.json()["seats"]) == 1

            # Friend without token now sees Mara's name, still NOT answers/guesses/luck.
            r_friend = await client.get(f"/api/guess/showdown/rounds/{code}")
            assert r_friend.status_code == 200
            friend_body = r_friend.json()
            assert friend_body["seats"] == [
                {
                    "seat_number": 1,
                    "nickname": "Mara",
                    "submitted_at": friend_body["seats"][0]["submitted_at"],
                }
            ]
            assert "luck_guesses" not in friend_body
            assert all("answer" not in c for c in friend_body["cards"])

            # Seat 1 idempotent replay returns 200.
            r_s1_replay = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json={
                    "nickname": "Mara",
                    "guesses": exact_answers,
                    "seat_token": "seat-1-secret-token-1234",
                },
            )
            assert r_s1_replay.status_code == 200
            assert r_s1_replay.json()["viewer_seat"] == 1

            # Same seat with different guesses cannot play twice -> 409.
            changed_guesses = [(g + 1) % 101 for g in exact_answers]
            r_s1_dup = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json={
                    "nickname": "Mara",
                    "guesses": changed_guesses,
                    "seat_token": "seat-1-secret-token-1234",
                },
            )
            assert r_s1_dup.status_code == 409
            # #15522 pin: a refused entry carries its message and reason only, never cards, answers or draws.
            assert set(r_s1_dup.json()) == {"detail", "reason"}
            assert r_s1_dup.json()["reason"] == "seat_already_submitted"

            # Seat 2 submits guesses off by 10 on each card.
            off_guesses = [max(0, min(100, a - 10)) for a in exact_answers]
            r_s2 = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json={
                    "nickname": "Devon",
                    "guesses": off_guesses,
                    "seat_token": "seat-2-secret-token-5678",
                },
            )
            assert r_s2.status_code == 200
            s2_body = r_s2.json()
            assert s2_body["viewer_seat"] == 2
            assert s2_body["result"]["winner_seat_numbers"] == [1]
            assert s2_body["result"]["rankings"][0]["cards_won"] == 10
            assert s2_body["result"]["rankings"][0]["total_miss"] == 0

            # Unauthenticated rematch -> 403.
            r_rematch_noauth = await client.post(f"/api/guess/showdown/rounds/{code}/rematch")
            assert r_rematch_noauth.status_code == 403

            # Submitted seat starts rematch -> 201, and repeat rematch -> 200 same child.
            r_rematch = await client.post(
                f"/api/guess/showdown/rounds/{code}/rematch",
                headers={"X-Showdown-Seat-Token": "seat-2-secret-token-5678"},
            )
            assert r_rematch.status_code == 201
            # #15522 pin: the rematch answers with codes only, never cards, answers, draws or seats.
            assert set(r_rematch.json()) <= {"round_code", "share_path", "parent_round_code", "created_at", "expires_at"}
            rematch_code = r_rematch.json()["round_code"]
            assert rematch_code != code

            r_rematch_2 = await client.post(
                f"/api/guess/showdown/rounds/{code}/rematch",
                headers={"X-Showdown-Seat-Token": "seat-1-secret-token-1234"},
            )
            assert r_rematch_2.status_code == 200
            assert set(r_rematch_2.json()) <= {"round_code", "share_path", "parent_round_code", "created_at", "expires_at"}
            assert r_rematch_2.json()["round_code"] == rematch_code

            # Submitted seat GET includes rematch_round_code; unsubmitted GET does not.
            r_s1_get = await client.get(
                f"/api/guess/showdown/rounds/{code}",
                headers={"X-Showdown-Seat-Token": "seat-1-secret-token-1234"},
            )
            assert r_s1_get.json()["rematch_round_code"] == rematch_code
            r_anon_get = await client.get(f"/api/guess/showdown/rounds/{code}")
            assert "rematch_round_code" not in r_anon_get.json()
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_showdown_seat_cap_expiry_retention_and_daily_cap_15350(monkeypatch):
    """#15350 Step 3 guards: 6-seat cap, 410 expiry, 30d retention, Redis cap & sweep."""
    engine, sync_sess, async_db = _make_sqlite_async_session()
    fake_redis = _FakeRedis()

    async def _override_db():
        yield async_db

    async def _fake_load_rodeo(db, *, now_utc=None, limit=120, showdown_recent_ids):
        return _sample_rodeo_cards(15)

    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: fake_redis)
    monkeypatch.setattr(showdown_routes, "load_served_rodeo_cards", _fake_load_rodeo)
    monkeypatch.setattr(
        showdown_routes,
        "_enforce_showdown_windows",
        lambda *a, **kw: asyncio.sleep(0),
    )
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r_create = await client.post("/api/guess/showdown/rounds", json={})
            assert r_create.status_code == 201
            code = r_create.json()["round_code"]
            guesses = [50] * 10

            # Fill all 6 seats; 7th gets 409.
            for idx in range(1, 7):
                r_seat = await client.post(
                    f"/api/guess/showdown/rounds/{code}/entries",
                    json={
                        "nickname": f"P{idx}",
                        "guesses": guesses,
                        "seat_token": f"token-seat-{idx}-padding-12345",
                    },
                )
                assert r_seat.status_code == 200

            r_7th = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json={
                    "nickname": "P7",
                    "guesses": guesses,
                    "seat_token": "token-seat-7-padding-12345",
                },
            )
            assert r_7th.status_code == 409
            # #15522 pin: the full-round refusal carries its message and reason only.
            assert set(r_7th.json()) == {"detail", "reason"}
            assert r_7th.json()["reason"] == "round_full"

            # Expire play window -> unsubmitted GET & new entry return 410,
            # while submitted seat GET & replay still return 200 during retention.
            row = sync_sess.scalar(
                select(GuessShowdownRound).where(GuessShowdownRound.round_code == code)
            )
            row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
            sync_sess.commit()

            assert (await client.get(f"/api/guess/showdown/rounds/{code}")).status_code == 410
            assert (
                await client.post(
                    f"/api/guess/showdown/rounds/{code}/entries",
                    json={
                        "nickname": "Late",
                        "guesses": guesses,
                        "seat_token": "token-late-padding-123456",
                    },
                )
            ).status_code == 410
            # #15522 pin: the expired-round refusal carries its reason only.
            r_late = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json={
                    "nickname": "Later",
                    "guesses": guesses,
                    "seat_token": "token-later-padding-12345",
                },
            )
            assert r_late.status_code == 410
            assert set(r_late.json()) == {"detail"}
            assert (
                await client.get(
                    f"/api/guess/showdown/rounds/{code}",
                    headers={"X-Showdown-Seat-Token": "token-seat-1-padding-12345"},
                )
            ).status_code == 200

            # Redis unavailable refuses round creation with 503.
            fake_redis.fail = True
            r_down = await client.post("/api/guess/showdown/rounds", json={})
            assert r_down.status_code == 503

            # Daily cap exceeded refuses with 429 + Retry-After.
            fake_redis.fail = False
            fake_redis.counts.clear()
            fake_redis.initial = showdown_routes.SHOWDOWN_DAILY_ROUND_CAP
            r_cap = await client.post("/api/guess/showdown/rounds", json={})
            assert r_cap.status_code == 429
            assert "retry-after" in r_cap.headers

            # Sweep removes rounds past 30d post-last-submission.
            row.last_submitted_at = datetime.now(timezone.utc) - timedelta(days=31)
            sync_sess.commit()
            swept = await showdown_routes.sweep_expired_showdown_rounds(async_db)
            assert swept["deleted_showdown_rounds"] == 1
            assert (
                await client.get(
                    f"/api/guess/showdown/rounds/{code}",
                    headers={"X-Showdown-Seat-Token": "token-seat-1-padding-12345"},
                )
            ).status_code == 404
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_showdown_rate_limits_15350(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    engine, _sync_sess, async_db = _make_sqlite_async_session()
    monkeypatch.setattr(showdown_routes, "time", SimpleNamespace(time=lambda: 1_766_076_315.0))
    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: None)
    monkeypatch.setattr(guess_routes, "_MEM_BUCKETS", {})
    monkeypatch.setattr(
        showdown_routes,
        "_consume_daily_round_budget",
        lambda now: asyncio.sleep(0),
    )

    async def fake_load_served(db, *, now_utc=None, limit=120, showdown_recent_ids):
        return _sample_rodeo_cards(15)

    monkeypatch.setattr(showdown_routes, "load_served_rodeo_cards", fake_load_served)

    async def override_db():
        yield async_db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_db_rw] = override_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            h_a = {"X-Forwarded-For": "198.51.100.10"}
            h_b = {"X-Forwarded-For": "198.51.100.20"}

            code = None
            for idx in range(10):
                r = await client.post("/api/guess/showdown/rounds", json={}, headers=h_a)
                assert r.status_code == 201
                if idx == 0:
                    code = r.json()["round_code"]

            r11 = await client.post("/api/guess/showdown/rounds", json={}, headers=h_a)
            assert r11.status_code == 429
            assert "retry-after" in r11.headers

            r_b = await client.post("/api/guess/showdown/rounds", json={}, headers=h_b)
            assert r_b.status_code == 201

            for idx in range(5):
                r_ent = await client.post(
                    f"/api/guess/showdown/rounds/{code}/entries",
                    json={
                        "nickname": f"Player{idx}",
                        "guesses": [50] * 10,
                        "seat_token": f"token-seat-{idx}-padding-12345",
                    },
                    headers={"X-Forwarded-For": f"198.51.100.{30 + idx}"},
                )
                assert r_ent.status_code == 200

            r_ent6 = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json={
                    "nickname": "PlayerSix",
                    "guesses": [50] * 10,
                    "seat_token": "token-seat-6-padding-12345",
                },
                headers={"X-Forwarded-For": "198.51.100.99"},
            )
            assert r_ent6.status_code == 429
            assert "retry-after" in r_ent6.headers
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_showdown_entry_rate_limit_minute_bucket_rollover_16240(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    clock = {"now": 1_766_076_299.0}  # bucket 29434604, second 59
    engine, _sync_sess, async_db = _make_sqlite_async_session()
    monkeypatch.setattr(showdown_routes, "time", SimpleNamespace(time=lambda: clock["now"]))
    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: None)
    monkeypatch.setattr(guess_routes, "_MEM_BUCKETS", {})
    monkeypatch.setattr(
        showdown_routes,
        "_consume_daily_round_budget",
        lambda now: asyncio.sleep(0),
    )

    async def fake_load_served(db, *, now_utc=None, limit=120, showdown_recent_ids):
        return _sample_rodeo_cards(15)

    monkeypatch.setattr(showdown_routes, "load_served_rodeo_cards", fake_load_served)

    async def override_db():
        yield async_db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_db_rw] = override_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r = await client.post(
                "/api/guess/showdown/rounds",
                json={},
                headers={"X-Forwarded-For": "198.51.100.10"},
            )
            assert r.status_code == 201
            code = r.json()["round_code"]

            for idx in range(5):
                r_ent = await client.post(
                    f"/api/guess/showdown/rounds/{code}/entries",
                    json={
                        "nickname": f"Player{idx}",
                        "guesses": [50] * 10,
                        "seat_token": f"token-seat-{idx}-padding-12345",
                    },
                    headers={"X-Forwarded-For": f"198.51.100.{30 + idx}"},
                )
                assert r_ent.status_code == 200

            sixth_payload = {
                "nickname": "PlayerSix",
                "guesses": [50] * 10,
                "seat_token": "token-seat-6-padding-12345",
            }
            r_refused = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json=sixth_payload,
                headers={"X-Forwarded-For": "198.51.100.99"},
            )
            assert r_refused.status_code == 429
            assert r_refused.headers.get("retry-after") == "1"

            clock["now"] = 1_766_076_300.0  # bucket 29434605, second 0
            r_next_minute = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json=sixth_payload,
                headers={"X-Forwarded-For": "198.51.100.99"},
            )
            assert r_next_minute.status_code == 200
            assert f"guess_rl:sd_e_round:{code}:29434604" in guess_routes._MEM_BUCKETS
            assert f"guess_rl:sd_e_round:{code}:29434605" in guess_routes._MEM_BUCKETS
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_showdown_sweep_failure_does_not_block_daily_freeze_15350(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from app.tasks import guess_daily as gd_task

    rolled_back = {"count": 0}
    pinged = []

    class _FakeDb:
        async def rollback(self):
            rolled_back["count"] += 1

    @asynccontextmanager
    async def _fake_session():
        yield _FakeDb()

    async def _fake_sweep(db, *, today):
        return {"deleted_entries": 0}

    async def _boom_showdown_sweep(db, *, now_utc=None):
        raise RuntimeError("showdown sweep boom")

    async def _fake_freeze(db, today, *, now_utc=None):
        return SimpleNamespace(id=1)

    monkeypatch.setattr(gd_task, "get_task_session", _fake_session)
    monkeypatch.setattr(gd_task, "sweep_expired_guess_data", _fake_sweep)
    monkeypatch.setattr(showdown_routes, "sweep_expired_showdown_rounds", _boom_showdown_sweep)
    monkeypatch.setattr(gd_task, "get_or_freeze_daily_edition", _fake_freeze)
    monkeypatch.setattr(gd_task, "extract_edition_writer_meta", lambda e: {})

    async def _fake_ping(name: str):
        pinged.append(name)

    import app.utils.heartbeat as hb_mod

    monkeypatch.setattr(hb_mod, "ping_heartbeat_async", _fake_ping)

    res = await gd_task.run_guess_daily_maintenance(
        now_utc=datetime.now(timezone.utc)
    )
    assert res["edition_frozen"] is True
    assert res["terminal"] == "complete"
    assert rolled_back["count"] == 1
    assert pinged == ["HEARTBEAT_URL_GUESS_DAILY"]


def test_showdown_routes_mounted_at_api_guess_showdown_15350():
    paths = {getattr(r, "path", None) for r in app.routes}
    assert {
        "/api/guess/showdown/rounds",
        "/api/guess/showdown/rounds/{round_code}",
        "/api/guess/showdown/rounds/{round_code}/entries",
        "/api/guess/showdown/rounds/{round_code}/rematch",
        "/api/guess/showdown/admin/finished-rounds",
    } <= paths


def test_call378_item8_finished_rounds_stats_readonly_and_zero_pii(monkeypatch):
    """Call 378 #8: read-only finished rounds endpoint returns seat/win/miss stats with zero PII."""
    import json
    from types import SimpleNamespace

    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient

    from app.routes import admin_utils, guess_showdown
    from app.services import get_db

    fake_app = FastAPI()
    fake_app.include_router(guess_showdown.router)

    cards = [{"prompt": "Secret Owls win?", "answer": 50} for _ in range(10)]
    luck_guesses = [50, 50, 50, 70, 70, 70, 70, 70, 70, 70]
    rnd = SimpleNamespace(
        id=77,
        round_code="SECRET99",
        cards_json=cards,
        luck_guesses=luck_guesses,
    )
    seat1 = SimpleNamespace(
        round_id=77,
        seat_number=1,
        nickname="Maya Lin",
        hidden_at=None,
        # Misses: [10, 10, 10, 5, 5, 5, 5, 5, 2, 2]
        guesses_json=[40, 40, 40, 45, 45, 45, 45, 45, 48, 48],
    )
    seat2 = SimpleNamespace(
        round_id=77,
        seat_number=2,
        nickname="Jordan Rivera",
        hidden_at=None,
        # Misses: [15, 15, 15, 10, 10, 10, 10, 10, 2, 2] (ties seat 1 on cards 9-10)
        guesses_json=[35, 35, 35, 40, 40, 40, 40, 40, 52, 52],
    )
    seat3_unfinished = SimpleNamespace(
        round_id=77,
        seat_number=3,
        nickname="Sam Unfinished",
        hidden_at=None,
        guesses_json=[],
    )

    class _FakeDB:
        def __init__(self):
            self.calls = 0

        async def execute(self, *_args, **_kwargs):
            self.calls += 1
            rows = [rnd] if self.calls == 1 else [seat1, seat2, seat3_unfinished]
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))

    async def _override_db():
        yield _FakeDB()

    fake_app.dependency_overrides[get_db] = _override_db
    client = TestClient(fake_app)

    def _reject(*_a, **_kw):
        raise HTTPException(status_code=403, detail="Admin secret required")

    monkeypatch.setattr(admin_utils, "_check_admin_secret", _reject)
    assert client.get("/api/guess/showdown/admin/finished-rounds").status_code == 403

    seen_allow_ro = []

    def _allow_ro(*_a, allow_readonly=False, **_kw):
        seen_allow_ro.append(allow_readonly)
        return True

    monkeypatch.setattr(admin_utils, "_check_admin_secret", _allow_ro)
    res = client.get("/api/guess/showdown/admin/finished-rounds")
    assert res.status_code == 200, res.text
    assert seen_allow_ro == [True]
    raw = json.dumps(res.json())
    assert "Maya Lin" not in raw
    assert "Jordan Rivera" not in raw
    assert "Sam Unfinished" not in raw
    assert "SECRET99" not in raw
    assert "Secret Owls win?" not in raw
    row = res.json()["rounds"][0]
    assert row["seats_joined"] == 3
    assert row["seats_count"] == 2
    assert row["pure_luck_seat"] == "pure_luck"
    assert row["cards_won_per_seat"] == {"pure_luck": 3, "1": 7, "2": 2}
    assert row["misses"] == {
        "pure_luck": [0, 0, 0, 20, 20, 20, 20, 20, 20, 20],
        "1": [10, 10, 10, 5, 5, 5, 5, 5, 2, 2],
        "2": [15, 15, 15, 10, 10, 10, 10, 10, 2, 2],
    }
    assert row["miss_per_card"] == {"pure_luck": 14.0, "1": 5.9, "2": 9.9}


@pytest.mark.asyncio
async def test_showdown_entry_refusal_reasons_15642(monkeypatch):
    """#15642: every Showdown entry refusal returns its explicit reason machine-readable field."""
    from sqlalchemy.exc import IntegrityError

    engine, _sync_sess, async_db = _make_sqlite_async_session()
    fake_redis = _FakeRedis()

    async def _override_db():
        yield async_db

    async def _fake_load_rodeo(db, *, now_utc=None, limit=120, showdown_recent_ids):
        return _sample_rodeo_cards(15)

    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: fake_redis)
    monkeypatch.setattr(showdown_routes, "load_served_rodeo_cards", _fake_load_rodeo)
    monkeypatch.setattr(
        showdown_routes,
        "_enforce_showdown_windows",
        lambda *a, **kw: asyncio.sleep(0),
    )
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r_create = await client.post("/api/guess/showdown/rounds", json={})
            assert r_create.status_code == 201
            code = r_create.json()["round_code"]
            guesses = [50] * 10

            # 1. Reserved / refused nickname -> 422 with reason="nickname_refused"
            r_bad_name = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json={
                    "nickname": "Pure Luck",
                    "guesses": guesses,
                    "seat_token": "token-bad-name-padding-1234",
                },
            )
            assert r_bad_name.status_code == 422
            assert set(r_bad_name.json()) == {"detail", "reason"}
            assert r_bad_name.json()["reason"] == "nickname_refused"

            # 2. Missing seat token -> 422 with reason="seat_token_required"
            r_bad_tok = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json={"nickname": "Maya", "guesses": guesses},
            )
            assert r_bad_tok.status_code == 422
            assert set(r_bad_tok.json()) == {"detail", "reason"}
            assert r_bad_tok.json()["reason"] == "seat_token_required"

            # 3. IntegrityError on seat claim -> 409 with reason="seat_not_claimed"
            orig_commit = async_db.commit

            async def _race_commit():
                raise IntegrityError("insert", {}, Exception("duplicate key"))

            monkeypatch.setattr(async_db, "commit", _race_commit)
            r_race = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json={
                    "nickname": "Maya",
                    "guesses": guesses,
                    "seat_token": "token-race-seat-padding-1234",
                },
            )
            assert r_race.status_code == 409
            assert set(r_race.json()) == {"detail", "reason"}
            assert r_race.json()["reason"] == "seat_not_claimed"

            monkeypatch.setattr(async_db, "commit", orig_commit)

            # 4. Seat already submitted -> 409 with reason="seat_already_submitted"
            ok_tok = "token-seat-ok-padding-12345"
            assert (
                await client.post(
                    f"/api/guess/showdown/rounds/{code}/entries",
                    json={"nickname": "Maya", "guesses": guesses, "seat_token": ok_tok},
                )
            ).status_code == 200
            r_dup = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json={
                    "nickname": "Maya",
                    "guesses": [40] * 10,
                    "seat_token": ok_tok,
                },
            )
            assert r_dup.status_code == 409
            assert set(r_dup.json()) == {"detail", "reason"}
            assert r_dup.json()["reason"] == "seat_already_submitted"

            # 5. Round full -> 409 with reason="round_full"
            for idx in range(2, 7):
                assert (
                    await client.post(
                        f"/api/guess/showdown/rounds/{code}/entries",
                        json={
                            "nickname": f"Guest{idx}",
                            "guesses": guesses,
                            "seat_token": f"token-seat-{idx}-padding-12345",
                        },
                    )
                ).status_code == 200
            r_full = await client.post(
                f"/api/guess/showdown/rounds/{code}/entries",
                json={
                    "nickname": "Guest7",
                    "guesses": guesses,
                    "seat_token": "token-seat-7-padding-12345",
                },
            )
            assert r_full.status_code == 409
            assert set(r_full.json()) == {"detail", "reason"}
            assert r_full.json()["reason"] == "round_full"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
