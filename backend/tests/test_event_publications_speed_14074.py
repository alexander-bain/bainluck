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


@pytest.mark.asyncio
async def test_publications_incremental_tail_matches_full_build_and_handles_edge_cases(monkeypatch):
    from sqlalchemy.dialects import postgresql

    pub_cache._reset_for_tests()
    clock = {"utc": NOW + timedelta(hours=1), "mono": 100.0}
    monkeypatch.setattr(route, "_now_utc", lambda: clock["utc"])
    monkeypatch.setattr(pub_cache, "_monotonic", lambda: clock["mono"])

    stored_by_event: dict[int, list[tuple[int, datetime, float | None]]] = {
        7001: [
            (i, NOW + timedelta(seconds=i), None if i % 11 == 0 else round(0.2 + i * 0.001, 4))
            for i in range(1, 31)
        ],
        7002: [
            (i, NOW + timedelta(seconds=i), 0.55)
            for i in range(1, 25)
        ],
    }
    state = {
        "events": {
            7001: SimpleNamespace(id=7001, status="live", completed_at=None, event_tags=None, sport=None),
            7002: SimpleNamespace(id=7002, status="live", completed_at=None, event_tags=None, sport=None),
        },
        "resolve_to": {7001: 7001, 7002: 7002},
        "folded": {},
        "queries": [],
    }

    async def _fake_resolve(_db, ev, *, requested_id):
        target = state["resolve_to"][requested_id]
        return SimpleNamespace(event=state["events"][target], event_id=target)

    async def _fake_absorbed(_db, _ev):
        return []

    async def _fake_fold(_db, eid, _abs=()):
        return [eid, 9999] if state["folded"].get(eid) else [eid]

    monkeypatch.setattr(route, "resolve_served_event", _fake_resolve)
    monkeypatch.setattr(route, "serve_fold_absorbed_rows", _fake_absorbed)
    monkeypatch.setattr(route, "folded_series_event_ids", _fake_fold)

    class _FilteringFakeDB:
        async def execute(self, stmt):
            froms = {getattr(f, "name", None) for f in stmt.get_final_froms()}
            if "probability_publications" not in froms:
                eid = stmt.whereclause.right.value
                return _Result(scalar=state["events"].get(eid))
            sql = stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}).string
            eid = int(sql.split("probability_publications.event_id = ")[1].split()[0])
            after_rev = None
            if "probability_publications.rev > " in sql:
                after_rev = int(sql.split("probability_publications.rev > ")[1].split()[0])
            limit_val = int(sql.split(" LIMIT ")[1].split()[0])
            rows = [r for r in stored_by_event[eid] if after_rev is None or r[0] > after_rev]
            rows = sorted(rows, key=lambda r: r[0])[:limit_val]
            state["queries"].append((eid, after_rev, limit_val, len(rows)))
            return _Result(rows=rows)

    app = FastAPI()
    app.include_router(route.router, prefix="/api/events")

    async def _get_db():
        yield _FilteringFakeDB()

    app.dependency_overrides[get_db] = _get_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Initial cold miss reads full prefix+tail (after_rev=None, 30 rows).
        r1 = await client.get("/api/events/7001/publications")
        assert r1.status_code == 200
        assert r1.headers["X-Feed-Cache"] == "miss"
        assert state["queries"][-1] == (7001, None, 5001, 30)

        # 2. Append 20 live rows while LIVE_TTL=45s expires: refresh reads ONLY tail > safe_rev=14.
        stored_by_event[7001].extend(
            (i, NOW + timedelta(seconds=i), round(0.25 + i * 0.001, 4))
            for i in range(31, 51)
        )
        clock["mono"] = 150.0
        r2 = await client.get("/api/events/7001/publications")
        assert r2.status_code == 200
        assert state["queries"][-1][0:2] == (7001, 14)
        assert state["queries"][-1][3] == 36  # only 15..50 read from DB, not 1..14
        r2_fresh = await client.get("/api/events/7001/publications?fresh=true")
        assert state["queries"][-1] == (7001, None, 5001, 50)
        assert json.loads(r2.content) == json.loads(r2_fresh.content)

        # 3. Prefix advanced to safe_rev=34; zero new rows on next expiry reads only 16 rows.
        clock["mono"] = 200.0
        r3 = await client.get("/api/events/7001/publications")
        assert r3.status_code == 200
        assert state["queries"][-1] == (7001, 34, 4967, 16)
        assert json.loads(r3.content) == json.loads(r2_fresh.content)

        # 4. If served_event_id changes mid-flight, stale prefix is discarded -> full read for new id.
        state["resolve_to"][7001] = 7002
        clock["mono"] = 250.0
        r4 = await client.get("/api/events/7001/publications")
        assert r4.status_code == 200
        assert state["queries"][-1] == (7002, None, 5001, 24)
        assert json.loads(r4.content)["event_id"] == 7002

        # 5. If event becomes folded, serves empty vertices with 0 DB reads and clears prefix.
        state["resolve_to"][7001] = 7001
        state["folded"][7001] = True
        clock["mono"] = 300.0
        q_before = len(state["queries"])
        r5 = await client.get("/api/events/7001/publications")
        assert len(state["queries"]) == q_before
        assert json.loads(r5.content)["vertices"] == []

        # 6. Crossing MAX_VERTICES across prefix + tail marks truncated=True cleanly.
        state["folded"][7001] = False
        stored_by_event[7001] = [(i, NOW + timedelta(seconds=i), 0.5) for i in range(1, 5000)]
        clock["mono"] = 350.0
        r6 = await client.get("/api/events/7001/publications")
        assert json.loads(r6.content)["truncated"] is False
        assert len(json.loads(r6.content)["vertices"]) == 4999
        stored_by_event[7001].extend([(5000, NOW, 0.5), (5001, NOW, 0.5)])
        clock["mono"] = 400.0
        r7 = await client.get("/api/events/7001/publications")
        body7 = json.loads(r7.content)
        assert body7["truncated"] is True
        assert body7["vertices"] == []

    # Verify extended finished stale grace retains immutable finished body for > 30 minutes.
    assert pub_cache.FINISHED_STALE_GRACE >= 21600.0
    pub_cache.write(88, route._encode_body(body7), pub_cache.FINISHED_TTL, now=100.0, allow_stale=True)
    assert pub_cache.read_stale(88, now=100.0 + pub_cache.FINISHED_TTL + 7200.0) is not None
    pub_cache._reset_for_tests()
