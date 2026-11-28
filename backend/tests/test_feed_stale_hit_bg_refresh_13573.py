"""Guards for #13573 PR E: singleflight background refresh behind anonymous stale_hit."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from app.main import app
from app.routes import feed as feed_route
from app.services import get_db
from app.utils import request_cache as _rc
from app.utils.feed_cache import (
    FEED_PREWARM_SCOPE_KEY,
    FEED_PAGE_BASE_BUILT_AT_FIELD,
    FEED_STALE_REFRESH_ALLOW_MACHINERY_SCOPE_KEY,
    feed_page_base_cache_key,
    feed_response_cache_key,
)


class _FakeRedis:
    def __init__(
        self,
        *,
        mode: str = "stale",
        payload: dict | None = None,
        page_base_payload: dict | None = None,
        lock_acquired: bool | None = True,
    ):
        self.mode = mode
        self._json = json.dumps(payload) if payload is not None else None
        self._base_json = json.dumps(page_base_payload) if page_base_payload is not None else None
        self._lock_acquired = lock_acquired
        self.set_calls: list[tuple[str, str, int | None, bool]] = []

    async def mget(self, keys):
        return [await self.get(k) for k in keys]

    async def get(self, key: str):
        if key.startswith("feed_cache:pagebase:"):
            if self._base_json is None:
                return None
            if self.mode == "stale":
                return self._base_json if key.endswith(":stale") else None
            if self.mode == "fresh":
                return None if key.endswith(":stale") else self._base_json
            return None
        if not key.startswith("feed_cache:") or self._json is None:
            return None
        if key.startswith("feed_cache:shared:") or key.startswith("feed_cache:edition"):
            return None
        if self.mode == "stale":
            return self._json if key.endswith(":stale") else None
        if self.mode == "fresh":
            return None if key.endswith(":stale") else self._json
        return None

    async def set(self, key: str, value: str, *, ex: int | None = None, nx: bool = False):
        self.set_calls.append((key, value, ex, nx))
        return self._lock_acquired

    async def setex(self, *a, **k):
        return True


async def _async(val):
    return val


def _reset_state():
    _rc._reset_last_good_for_tests()
    _rc._reset_inflight_for_tests()
    _rc._reset_shared_client_for_tests()
    feed_route._FEED_STALE_REFRESH_INFLIGHT.clear()
    for task in list(feed_route._FEED_STALE_REFRESH_TASKS):
        task.cancel()
    feed_route._FEED_STALE_REFRESH_TASKS.clear()


@pytest.fixture(autouse=True)
def _clean_refresh_state(monkeypatch):
    _reset_state()
    monkeypatch.setattr(feed_route, "_STALE_REFRESH_SESSION_FACTORY", None)
    yield
    _reset_state()


@pytest.fixture
def _feed_client(monkeypatch):
    from app.dependencies.auth import get_optional_user

    monkeypatch.setenv("DISCOVER_SEATED_OPENING_ENABLED", "0")
    monkeypatch.setattr("app.main.init_db", AsyncMock())

    async def _mock_db():
        res = MagicMock()
        res.scalars.return_value.all.return_value = []
        res.scalars.return_value.first.return_value = None
        res.scalar_one_or_none.return_value = None
        res.scalar.return_value = None
        res.fetchall.return_value = []
        res.all.return_value = []
        res.first.return_value = None
        session = AsyncMock()
        session.execute = AsyncMock(return_value=res)
        yield session

    async def _no_user():
        return None

    app.dependency_overrides[get_db] = _mock_db
    app.dependency_overrides[get_optional_user] = _no_user
    try:
        yield
    finally:
        app.dependency_overrides.clear()


_ANON_STALE_PAYLOAD = {
    "items": [{"type": "futures", "data": {"id": 1}}],
    "total": 1,
    "limit": 5,
    "offset": 0,
    "has_more": False,
}


async def test_anonymous_stale_hit_schedules_single_prewarm_refresh(
    _feed_client, monkeypatch
):
    fake_redis = _FakeRedis(mode="stale", payload=_ANON_STALE_PAYLOAD)
    monkeypatch.setattr(_rc, "get_shared_async_redis", lambda: _async(fake_redis))

    opened_sessions = 0
    bg_calls: list[dict] = []
    bg_done = asyncio.Event()

    @asynccontextmanager
    async def _session_factory():
        nonlocal opened_sessions
        opened_sessions += 1
        yield object()

    orig_get_feed = feed_route.get_feed

    async def _wrapped_get_feed(**kwargs):
        req = kwargs.get("request")
        if req is not None and getattr(req, "scope", {}).get(FEED_PREWARM_SCOPE_KEY):
            bg_calls.append(kwargs)
            bg_done.set()
            return {"items": [], "total": 0}
        return await orig_get_feed(**kwargs)

    monkeypatch.setattr(feed_route, "_STALE_REFRESH_SESSION_FACTORY", _session_factory)
    monkeypatch.setattr(feed_route, "get_feed", _wrapped_get_feed)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp = await ac.get("/api/feed?limit=5&mode=sports")

    assert resp.status_code == 200
    assert resp.headers["x-feed-cache"] == "stale_hit"
    assert resp.headers["x-feed-singleflight"] == "none"

    await asyncio.wait_for(bg_done.wait(), timeout=2.0)
    await asyncio.sleep(0)

    assert opened_sessions == 1
    assert len(bg_calls) == 1
    assert bg_calls[0]["mode"] == "sports"
    assert bg_calls[0]["limit"] == 5
    assert bg_calls[0]["user"] is None
    assert bg_calls[0]["my_teams_only"] is False
    expected_key = feed_response_cache_key(
        user_id=None,
        session_id=None,
        sport=None,
        limit=5,
        offset=0,
        include_events=True,
        include_futures=True,
        tags=None,
        event_pct=None,
        my_teams_only=False,
        mode="sports",
        category=None,
        edition=None,
        collections=None,
        opening_seating=False,
        machinery=False,
        fun_admission=False,
    )
    assert any(k == f"{expected_key}:bg_refresh" and nx is True for k, _, _, nx in fake_redis.set_calls)


async def test_anonymous_page_base_stale_hit_schedules_refresh(_feed_client, monkeypatch):
    # Deterministic non-wall-clock timestamp; _ANON_STALE_PAYLOAD has no live events so ceiling does not reject.
    base_body = {
        "items": [{"type": "futures", "data": {"id": i}} for i in range(1, 12)],
        "total": 11,
        FEED_PAGE_BASE_BUILT_AT_FIELD: 1700000000.0,
    }
    fake_redis = _FakeRedis(mode="stale", payload=None, page_base_payload=base_body)
    monkeypatch.setattr(_rc, "get_shared_async_redis", lambda: _async(fake_redis))

    bg_calls: list[dict] = []
    bg_done = asyncio.Event()

    @asynccontextmanager
    async def _session_factory():
        yield object()

    orig_get_feed = feed_route.get_feed

    async def _wrapped_get_feed(**kwargs):
        req = kwargs.get("request")
        if req is not None and getattr(req, "scope", {}).get(FEED_PREWARM_SCOPE_KEY):
            bg_calls.append(kwargs)
            bg_done.set()
            return {"items": [], "total": 0}
        return await orig_get_feed(**kwargs)

    monkeypatch.setattr(feed_route, "_STALE_REFRESH_SESSION_FACTORY", _session_factory)
    monkeypatch.setattr(feed_route, "get_feed", _wrapped_get_feed)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp = await ac.get("/api/feed?limit=5&offset=5&mode=sports")

    assert resp.status_code == 200
    assert resp.headers["x-feed-cache"] == "page_base_stale_hit"

    await asyncio.wait_for(bg_done.wait(), timeout=2.0)
    await asyncio.sleep(0)

    assert len(bg_calls) == 1
    assert bg_calls[0]["offset"] == 0
    assert bg_calls[0]["mode"] == "sports"
    expected_base = feed_page_base_cache_key(
        sport=None,
        limit=5,
        include_events=True,
        include_futures=True,
        tags=None,
        event_pct=None,
        mode="sports",
        category=None,
        collections=None,
        opening_seating=False,
        fun_admission=False,
    )
    assert any(k == f"{expected_base}:bg_refresh" for k, _, _, _ in fake_redis.set_calls)


async def test_singleflight_concurrency_cap_and_error_recovery(monkeypatch):
    gate = asyncio.Event()
    calls: list[str] = []

    @asynccontextmanager
    async def _session_factory():
        yield object()

    async def _blocking_get_feed(**kwargs):
        calls.append(kwargs["mode"])
        await gate.wait()
        return {"items": [], "total": 0}

    monkeypatch.setattr(feed_route, "_STALE_REFRESH_SESSION_FACTORY", _session_factory)
    monkeypatch.setattr(feed_route, "get_feed", _blocking_get_feed)

    req = Request({"type": "http", "method": "GET", "path": "/api/feed", "headers": []})
    base_kw = {
        "limit": 50,
        "offset": 0,
        "sport": None,
        "category": None,
        "include_events": True,
        "include_futures": True,
        "mode": "sports",
        "tags": None,
        "event_pct": None,
        "machinery": None,
    }

    # Same key coalesces
    assert feed_route._schedule_anonymous_stale_feed_refresh(
        "k1", request=req, db=object(), shared_redis=None, rebuild_kwargs=base_kw
    )
    assert not feed_route._schedule_anonymous_stale_feed_refresh(
        "k1", request=req, db=object(), shared_redis=None, rebuild_kwargs=base_kw
    )
    # Second distinct key fits under cap=2; third is rejected
    assert feed_route._schedule_anonymous_stale_feed_refresh(
        "k2", request=req, db=object(), shared_redis=None, rebuild_kwargs={**base_kw, "mode": "discover"}
    )
    assert not feed_route._schedule_anonymous_stale_feed_refresh(
        "k3", request=req, db=object(), shared_redis=None, rebuild_kwargs=base_kw
    )

    await asyncio.sleep(0)
    gate.set()
    await asyncio.gather(*list(feed_route._FEED_STALE_REFRESH_TASKS))
    assert calls == ["sports", "discover"]
    assert feed_route._FEED_STALE_REFRESH_INFLIGHT == set()

    # Exception clears inflight slot cleanly
    async def _failing_get_feed(**kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(feed_route, "get_feed", _failing_get_feed)
    assert feed_route._schedule_anonymous_stale_feed_refresh(
        "k1", request=req, db=object(), shared_redis=None, rebuild_kwargs=base_kw
    )
    await asyncio.gather(*list(feed_route._FEED_STALE_REFRESH_TASKS))
    assert "k1" not in feed_route._FEED_STALE_REFRESH_INFLIGHT
    # Can retry after failure
    assert feed_route._schedule_anonymous_stale_feed_refresh(
        "k1", request=req, db=object(), shared_redis=None, rebuild_kwargs=base_kw
    )
    await asyncio.gather(*list(feed_route._FEED_STALE_REFRESH_TASKS))


async def test_redis_nx_lock_held_skips_db_rebuild(monkeypatch):
    fake_redis = _FakeRedis(lock_acquired=None)
    session_calls = 0

    @asynccontextmanager
    async def _session_factory():
        nonlocal session_calls
        session_calls += 1
        yield object()

    monkeypatch.setattr(feed_route, "_STALE_REFRESH_SESSION_FACTORY", _session_factory)
    req = Request({"type": "http", "method": "GET", "path": "/api/feed", "headers": []})
    kw = {
        "limit": 50,
        "offset": 0,
        "sport": None,
        "category": None,
        "include_events": True,
        "include_futures": True,
        "mode": "sports",
        "tags": None,
        "event_pct": None,
        "machinery": None,
    }
    assert feed_route._schedule_anonymous_stale_feed_refresh(
        "k-locked", request=req, db=object(), shared_redis=fake_redis, rebuild_kwargs=kw
    )
    await asyncio.gather(*list(feed_route._FEED_STALE_REFRESH_TASKS))
    assert session_calls == 0


async def test_gates_block_bg_refresh_via_real_scheduler(_feed_client, monkeypatch):
    from app.dependencies.auth import get_optional_user

    base_body = {
        "items": [{"type": "futures", "data": {"id": i}} for i in range(1, 12)],
        "total": 11,
        FEED_PAGE_BASE_BUILT_AT_FIELD: 1700000000.0,
    }
    stale_redis = _FakeRedis(mode="stale", payload=_ANON_STALE_PAYLOAD, page_base_payload=base_body)
    stale_pb_redis = _FakeRedis(mode="stale", payload=None, page_base_payload=base_body)
    monkeypatch.setattr(_rc, "get_shared_async_redis", lambda: _async(stale_redis))

    opened_sessions = 0
    bg_calls: list[dict] = []

    @asynccontextmanager
    async def _session_factory():
        nonlocal opened_sessions
        opened_sessions += 1
        yield object()

    orig_get_feed = feed_route.get_feed

    async def _wrapped_get_feed(**kwargs):
        req = kwargs.get("request")
        if req is not None and getattr(req, "scope", {}).get(FEED_PREWARM_SCOPE_KEY):
            bg_calls.append(kwargs)
            return {"items": [], "total": 0}
        return await orig_get_feed(**kwargs)

    monkeypatch.setattr(feed_route, "_STALE_REFRESH_SESSION_FACTORY", _session_factory)
    monkeypatch.setattr(feed_route, "get_feed", _wrapped_get_feed)

    async def _assert_no_bg_scheduled(redis_obj=_FakeRedis()):
        await asyncio.sleep(0)
        assert list(feed_route._FEED_STALE_REFRESH_TASKS) == []
        assert opened_sessions == 0
        assert bg_calls == []
        assert [c for c in redis_obj.set_calls if c[0].endswith(":bg_refresh")] == []

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Kill switch off blocks real scheduler before session or Redis NX lock
        monkeypatch.setenv(feed_route.FEED_STALE_REFRESH_ENV, "0")
        resp = await ac.get("/api/feed?limit=5&mode=sports")
        assert resp.headers["x-feed-cache"] == "stale_hit"
        assert feed_route.feed_stale_refresh_enabled() is False
        await _assert_no_bg_scheduled(stale_redis)

        monkeypatch.setenv(feed_route.FEED_STALE_REFRESH_ENV, "1")

        # 2. Reader with session (x-session-id) at response and page-base tiers
        resp_sess = await ac.get("/api/feed?limit=5&mode=sports", headers={"x-session-id": "sess-123"})
        assert resp_sess.headers["x-feed-cache"] == "stale_hit"
        await _assert_no_bg_scheduled(stale_redis)

        monkeypatch.setattr(_rc, "get_shared_async_redis", lambda: _async(stale_pb_redis))
        resp_sess_pb = await ac.get(
            "/api/feed?limit=5&offset=5&mode=sports", headers={"x-session-id": "sess-123"}
        )
        assert resp_sess_pb.headers["x-feed-cache"] == "page_base_stale_hit"
        await _assert_no_bg_scheduled(stale_pb_redis)

        # 3. my_teams_only=true, pinned edition, and debug=true never refresh
        monkeypatch.setattr(_rc, "get_shared_async_redis", lambda: _async(stale_redis))
        resp_teams = await ac.get("/api/feed?limit=5&mode=sports&my_teams_only=true")
        assert resp_teams.headers["x-feed-cache"] == "stale_hit"
        await _assert_no_bg_scheduled(stale_redis)

        resp_edition = await ac.get("/api/feed?limit=5&mode=sports&edition=ed-123")
        assert resp_edition.headers["x-feed-cache"] == "stale_hit"
        await _assert_no_bg_scheduled(stale_redis)

        monkeypatch.setattr(feed_route, "_check_admin_auth", AsyncMock(return_value=True))
        resp_debug = await ac.get("/api/feed?limit=5&mode=sports&debug=true")
        assert resp_debug.status_code == 200
        await _assert_no_bg_scheduled(stale_redis)

        # 4. Signed-in reader never refreshes at either stale_hit or page_base_stale_hit
        signed_in_user = type("U", (), {"id": 42})()
        app.dependency_overrides[get_optional_user] = lambda: signed_in_user
        resp_user = await ac.get("/api/feed?limit=5&mode=sports")
        assert resp_user.headers["x-feed-cache"] == "stale_hit"
        await _assert_no_bg_scheduled(stale_redis)

        monkeypatch.setattr(_rc, "get_shared_async_redis", lambda: _async(stale_pb_redis))
        with monkeypatch.context() as mp_ctx:
            mp_ctx.setattr(
                feed_route,
                "_load_personalization_context",
                AsyncMock(side_effect=RuntimeError("fallback to anonymous ctx")),
            )
            resp_user_pb = await ac.get("/api/feed?limit=5&offset=5&mode=sports")
        assert resp_user_pb.headers["x-feed-cache"] == "page_base_stale_hit"
        await _assert_no_bg_scheduled(stale_pb_redis)

        # 5. Fresh page_base_hit never triggers background refresh
        app.dependency_overrides[get_optional_user] = lambda: None
        fresh_redis = _FakeRedis(mode="fresh", payload=None, page_base_payload=base_body)
        monkeypatch.setattr(_rc, "get_shared_async_redis", lambda: _async(fresh_redis))
        resp_pb_fresh = await ac.get("/api/feed?limit=5&offset=5&mode=sports")
        assert resp_pb_fresh.headers["x-feed-cache"] == "page_base_hit"
        await _assert_no_bg_scheduled(fresh_redis)

        # 6. Over-ceiling (#4013) live stale_hit is still refused, never reaches refresh
        live_old_payload = {
            "items": [{"type": "event", "data": {"id": 9, "status": "live"}}],
            "total": 1,
            "limit": 5,
            "offset": 0,
            "has_more": False,
            "cache": {"status": "stale_hit", "built_at": 1700000000.0},
        }
        monkeypatch.setattr("app.routes.feed.time.time", lambda: 1700000075.0)
        over_ceiling_redis = _FakeRedis(mode="stale", payload=live_old_payload)
        monkeypatch.setattr(_rc, "get_shared_async_redis", lambda: _async(over_ceiling_redis))
        resp_ceiling = await ac.get("/api/feed?limit=5&mode=sports")
        assert resp_ceiling.headers["x-feed-cache"] != "stale_hit"
        await _assert_no_bg_scheduled(over_ceiling_redis)


async def test_timeout_and_structured_info_log_outcomes(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="app.routes.feed")

    @asynccontextmanager
    async def _session_factory():
        yield object()

    monkeypatch.setattr(feed_route, "_STALE_REFRESH_SESSION_FACTORY", _session_factory)
    req = Request({"type": "http", "method": "GET", "path": "/api/feed", "headers": []})
    kw = {
        "limit": 50,
        "offset": 0,
        "sport": None,
        "category": None,
        "include_events": True,
        "include_futures": True,
        "mode": "sports",
        "tags": None,
        "event_pct": None,
        "machinery": "1",
    }

    # 1. Rebuilt outcome logs INFO with shape + elapsed_ms
    monkeypatch.setattr(feed_route, "get_feed", AsyncMock(return_value={"items": [], "total": 0}))
    assert feed_route._schedule_anonymous_stale_feed_refresh(
        "k-rebuilt", request=req, db=object(), shared_redis=None, rebuild_kwargs=kw
    )
    await asyncio.gather(*list(feed_route._FEED_STALE_REFRESH_TASKS))
    assert any(
        r.levelno == logging.INFO
        and "outcome=rebuilt" in r.message
        and "elapsed_ms=" in r.message
        and "tier=response mode=sports limit=50 offset=0 sport=0 category=0 tags=0 machinery=1" in r.message
        for r in caplog.records
    )

    # 2. Lock-held outcome logs INFO
    caplog.clear()
    assert feed_route._schedule_anonymous_stale_feed_refresh(
        "k-lock", request=req, db=object(), shared_redis=_FakeRedis(lock_acquired=None), rebuild_kwargs=kw
    )
    await asyncio.gather(*list(feed_route._FEED_STALE_REFRESH_TASKS))
    assert any(
        r.levelno == logging.INFO and "outcome=lock_held" in r.message and "elapsed_ms=" in r.message
        for r in caplog.records
    )

    # 3. Timed-out outcome cancels cleanly, logs INFO outcome=timed_out, clears inflight
    caplog.clear()
    monkeypatch.setattr(feed_route, "_FEED_STALE_REFRESH_TIMEOUT_SECONDS", 0.02)

    async def _hang_get_feed(**kwargs):
        await asyncio.sleep(5.0)
        return {"items": [], "total": 0}

    monkeypatch.setattr(feed_route, "get_feed", _hang_get_feed)
    assert feed_route._schedule_anonymous_stale_feed_refresh(
        "feed_cache:pagebase:k-timeout", request=req, db=object(), shared_redis=None, rebuild_kwargs=kw
    )
    await asyncio.gather(*list(feed_route._FEED_STALE_REFRESH_TASKS))
    assert "feed_cache:pagebase:k-timeout" not in feed_route._FEED_STALE_REFRESH_INFLIGHT
    assert any(
        r.levelno == logging.INFO
        and "outcome=timed_out" in r.message
        and "tier=page_base" in r.message
        and "elapsed_ms=" in r.message
        for r in caplog.records
    )

    # 4. Failed outcome logs INFO outcome=failed and clears inflight
    caplog.clear()
    monkeypatch.setattr(feed_route, "get_feed", AsyncMock(side_effect=RuntimeError("boom")))
    assert feed_route._schedule_anonymous_stale_feed_refresh(
        "k-fail", request=req, db=object(), shared_redis=None, rebuild_kwargs=kw
    )
    await asyncio.gather(*list(feed_route._FEED_STALE_REFRESH_TASKS))
    assert "k-fail" not in feed_route._FEED_STALE_REFRESH_INFLIGHT
    assert any(
        r.levelno == logging.INFO
        and "outcome=failed" in r.message
        and "err_type=RuntimeError" in r.message
        for r in caplog.records
    )


async def test_machinery_stale_refresh_scope_and_preview_exclusion(_feed_client, monkeypatch):
    fake_redis = _FakeRedis(mode="stale", payload=_ANON_STALE_PAYLOAD)
    monkeypatch.setattr(_rc, "get_shared_async_redis", lambda: _async(fake_redis))

    bg_calls: list[dict] = []
    bg_done = asyncio.Event()

    @asynccontextmanager
    async def _session_factory():
        yield object()

    orig_get_feed = feed_route.get_feed

    async def _wrapped_get_feed(**kwargs):
        req = kwargs.get("request")
        if req is not None and getattr(req, "scope", {}).get(FEED_PREWARM_SCOPE_KEY):
            bg_calls.append(kwargs)
            bg_done.set()
            return {"items": [], "total": 0}
        return await orig_get_feed(**kwargs)

    monkeypatch.setattr(feed_route, "_STALE_REFRESH_SESSION_FACTORY", _session_factory)
    monkeypatch.setattr(feed_route, "get_feed", _wrapped_get_feed)

    # (a) machinery=1 carries FEED_STALE_REFRESH_ALLOW_MACHINERY_SCOPE_KEY=True and passes machinery="1"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp1 = await ac.get("/api/feed?limit=5&mode=sports&machinery=1")
    assert resp1.status_code == 200
    assert resp1.headers["x-feed-cache"] == "stale_hit"
    await asyncio.wait_for(bg_done.wait(), timeout=2.0)
    await asyncio.sleep(0)
    assert len(bg_calls) == 1
    assert bg_calls[0]["machinery"] == "1"
    assert bg_calls[0]["request"].scope.get(FEED_STALE_REFRESH_ALLOW_MACHINERY_SCOPE_KEY) is True

    # (b) machinery=None does not set FEED_STALE_REFRESH_ALLOW_MACHINERY_SCOPE_KEY
    bg_calls.clear()
    bg_done.clear()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp2 = await ac.get("/api/feed?limit=5&mode=sports")
    assert resp2.status_code == 200
    assert resp2.headers["x-feed-cache"] == "stale_hit"
    await asyncio.wait_for(bg_done.wait(), timeout=2.0)
    await asyncio.sleep(0)
    assert len(bg_calls) == 1
    assert bg_calls[0]["machinery"] is None
    assert FEED_STALE_REFRESH_ALLOW_MACHINERY_SCOPE_KEY not in bg_calls[0]["request"].scope

    # (c) machinery=preview never schedules background refresh
    bg_calls.clear()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp3 = await ac.get("/api/feed?limit=5&mode=sports&machinery=preview")
    assert resp3.status_code == 200
    assert resp3.headers["x-feed-cache"] == "stale_hit"
    await asyncio.sleep(0)
    assert bg_calls == []
    assert list(feed_route._FEED_STALE_REFRESH_TASKS) == []
