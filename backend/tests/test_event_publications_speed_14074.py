"""Regression tests for /api/events/{id}/publications L1 cache, singleflight & SWR (#14074)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from app.routes import event_publications as route
from app.services.database import get_db
from app.utils import event_publications_cache as pub_cache

NOW = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)


class _Result:
    def __init__(self, *, scalar=None, rows=None):
        self._scalar = scalar
        self._rows = rows or []

    def scalar_one_or_none(self):
        return self._scalar

    def all(self):
        return list(self._rows)


@pytest.mark.asyncio
async def test_publications_caches_finished_events_and_coalesces_concurrent_misses(monkeypatch):
    pub_cache._reset_for_tests()
    event_obj = SimpleNamespace(id=15184651, status="finished", event_tags=None, sport=None)
    calls = 0
    entered = asyncio.Event()
    release = asyncio.Event()

    async def _fake_resolve(_db, ev, *, requested_id):
        return SimpleNamespace(event=ev, event_id=requested_id)

    async def _fake_absorbed(_db, _ev):
        return []

    async def _fake_fold(_db, eid, _abs=()):
        return [eid]

    monkeypatch.setattr(route, "resolve_served_event", _fake_resolve)
    monkeypatch.setattr(route, "serve_fold_absorbed_rows", _fake_absorbed)
    monkeypatch.setattr(route, "folded_series_event_ids", _fake_fold)

    class _FakeDB:
        async def execute(self, stmt):
            nonlocal calls
            froms = {getattr(f, "name", None) for f in stmt.get_final_froms()}
            if "probability_publications" in froms:
                calls += 1
                entered.set()
                await release.wait()
                return _Result(rows=[(1, NOW - timedelta(minutes=5), 0.62)])
            return _Result(scalar=event_obj)

    app = FastAPI()
    app.include_router(route.router, prefix="/api/events")

    async def _get_db():
        yield _FakeDB()

    app.dependency_overrides[get_db] = _get_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        t1 = asyncio.create_task(client.get("/api/events/15184651/publications"))
        await entered.wait()
        t2 = asyncio.create_task(client.get("/api/events/15184651/publications"))
        await asyncio.sleep(0)
        release.set()
        r1, r2 = await asyncio.gather(t1, t2)

        assert calls == 1
        assert r1.status_code == 200 and r2.status_code == 200
        assert {r1.headers["X-Feed-Cache"], r2.headers["X-Feed-Cache"]} == {"miss", "coalesced"}
        assert r1.headers["Cache-Control"] == route.CACHE_CONTROL

        # Warm repeat hits L1 memory without touching Postgres.
        r3 = await client.get("/api/events/15184651/publications")
        assert calls == 1
        assert r3.headers["X-Feed-Cache"] == "hit"
        assert json.loads(r3.content)["vertices"] == [
            {"rev": 1, "t": (NOW - timedelta(minutes=5)).isoformat(), "p": 0.62}
        ]
    pub_cache._reset_for_tests()


@pytest.mark.asyncio
async def test_publications_finished_serves_stale_hit_and_refreshes_in_background(monkeypatch):
    pub_cache._reset_for_tests()
    clock = {"now": 100.0}
    monkeypatch.setattr(pub_cache, "_monotonic", lambda: clock["now"])

    body_v1 = route._encode_body(
        {
            "event_id": 77,
            "schema_version": 1,
            "time_basis": "recorded_at_insert_before_commit",
            "truncated": False,
            "vertices": [{"rev": 1, "t": NOW.isoformat(), "p": 0.5}],
        }
    )
    pub_cache.write(77, body_v1, pub_cache.FINISHED_TTL, now=clock["now"], allow_stale=True)

    # Move past fresh TTL (300s) but inside stale grace (1500s).
    clock["now"] = 500.0
    assert pub_cache.read(77, now=clock["now"]) is None
    assert pub_cache.read_stale(77, now=clock["now"]) == body_v1

    refreshed_body = route._encode_body(
        {
            "event_id": 77,
            "schema_version": 1,
            "time_basis": "recorded_at_insert_before_commit",
            "truncated": False,
            "vertices": [{"rev": 2, "t": NOW.isoformat(), "p": 0.75}],
        }
    )
    refresh_mock = AsyncMock(return_value=(refreshed_body, pub_cache.FINISHED_TTL, True))
    resp = await pub_cache.serve_cached_or_build(
        event_id=77,
        fresh=False,
        cache_control=route.CACHE_CONTROL,
        build=AsyncMock(side_effect=AssertionError("should not build synchronously on stale hit")),
        refresh_build=refresh_mock,
    )
    assert resp.status_code == 200
    assert resp.headers["X-Feed-Cache"] == "stale_hit"
    assert json.loads(resp.body)["vertices"][0]["rev"] == 1
    await asyncio.sleep(0.05)
    assert refresh_mock.await_count == 1
    assert json.loads(pub_cache.read(77, now=clock["now"]))["vertices"][0]["rev"] == 2
    pub_cache._reset_for_tests()


@pytest.mark.asyncio
async def test_publications_compresses_large_finished_payload_in_memory():
    pub_cache._reset_for_tests()
    big_vertices = [{"rev": i, "t": NOW.isoformat(), "p": 0.5} for i in range(4000)]
    big_body = route._encode_body(
        {
            "event_id": 99,
            "schema_version": 1,
            "time_basis": "recorded_at_insert_before_commit",
            "truncated": False,
            "vertices": big_vertices,
        }
    )
    assert len(big_body) > 100_000
    pub_cache.write(99, big_body, pub_cache.FINISHED_TTL, allow_stale=True)
    assert 0 < pub_cache.total_bytes() < len(big_body) // 3
    assert pub_cache.read(99) == big_body
    pub_cache._reset_for_tests()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("age", "expected_ttl", "expected_allow_stale"),
    [
        (timedelta(minutes=2), pub_cache.LIVE_TTL, False),
        (timedelta(hours=2), pub_cache.FINISHED_TTL, True),
    ],
)
async def test_publications_recently_finished_game_keeps_live_ttl_and_no_stale(
    monkeypatch,
    age: timedelta,
    expected_ttl: float,
    expected_allow_stale: bool,
):
    pub_cache._reset_for_tests()
    monkeypatch.setattr(route, "_now_utc", lambda: NOW)
    # completed_at is intentionally stale/old (hot list 22) to prove last checkpoint's recorded_at wins.
    event_obj = SimpleNamespace(
        id=4041,
        status="completed",
        completed_at=NOW - timedelta(days=3),
        event_tags=None,
        sport=None,
    )

    async def _fake_resolve(_db, ev, *, requested_id):
        return SimpleNamespace(event=ev, event_id=requested_id)

    async def _fake_absorbed(_db, _ev):
        return []

    async def _fake_fold(_db, eid, _abs=()):
        return [eid]

    monkeypatch.setattr(route, "resolve_served_event", _fake_resolve)
    monkeypatch.setattr(route, "serve_fold_absorbed_rows", _fake_absorbed)
    monkeypatch.setattr(route, "folded_series_event_ids", _fake_fold)

    class _FakeDB:
        async def execute(self, stmt):
            froms = {getattr(f, "name", None) for f in stmt.get_final_froms()}
            if "probability_publications" in froms:
                return _Result(rows=[(1, NOW - age, 0.88)])
            return _Result(scalar=event_obj)

    _body, ttl, allow_stale = await route._build_publications_payload(_FakeDB(), 4041)
    assert ttl == expected_ttl
    assert allow_stale is expected_allow_stale

    pub_cache.write(4041, _body, ttl, now=100.0, allow_stale=allow_stale)
    if expected_allow_stale:
        assert pub_cache.read(4041, now=150.0) == _body
        assert pub_cache.read_stale(4041, now=410.0) == _body
    else:
        assert pub_cache.read(4041, now=150.0) is None
        assert pub_cache.read_stale(4041, now=150.0) is None
    pub_cache._reset_for_tests()


@pytest.mark.asyncio
async def test_publications_finished_without_checkpoint_or_completed_at_keeps_live_ttl(monkeypatch):
    pub_cache._reset_for_tests()
    monkeypatch.setattr(route, "_now_utc", lambda: NOW)
    event_obj = SimpleNamespace(
        id=4042,
        status="completed",
        completed_at=None,
        event_tags=None,
        sport=None,
    )

    async def _fake_resolve(_db, ev, *, requested_id):
        return SimpleNamespace(event=ev, event_id=requested_id)

    async def _fake_absorbed(_db, _ev):
        return []

    async def _fake_fold(_db, eid, _abs=()):
        return [eid]

    monkeypatch.setattr(route, "resolve_served_event", _fake_resolve)
    monkeypatch.setattr(route, "serve_fold_absorbed_rows", _fake_absorbed)
    monkeypatch.setattr(route, "folded_series_event_ids", _fake_fold)

    class _FakeDB:
        async def execute(self, stmt):
            froms = {getattr(f, "name", None) for f in stmt.get_final_froms()}
            if "probability_publications" in froms:
                return _Result(rows=[])
            return _Result(scalar=event_obj)

    _body, ttl, allow_stale = await route._build_publications_payload(_FakeDB(), 4042)
    assert ttl == pub_cache.LIVE_TTL
    assert allow_stale is False
    pub_cache._reset_for_tests()
