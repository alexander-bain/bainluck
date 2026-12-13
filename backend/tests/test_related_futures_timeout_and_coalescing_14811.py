"""Guard tests for #14811: cold /related-futures builds stay bounded inside
Heroku's 30 s limit, coalesce concurrent requests per event, and fail fast
with HTTP 503 behind a background refresh on timeout or SQLSTATE 57014 without
serving copies that `read()` refused.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.routes import events as events_route
from app.utils import event_concept_cache as concept_cache
from app.utils import related_futures_cache as rfc


class _FakeRedis:
    def __init__(self):
        self.store: dict[str, bytes] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key):
        return self.store.get(key)

    def setex(self, key, ttl, value):
        self.ttls[key] = ttl
        self.store[key] = value.encode() if isinstance(value, str) else value
        return True

    def delete(self, key):
        self.ttls.pop(key, None)
        return int(self.store.pop(key, None) is not None)


class _Session:
    async def scalar(self, *_args, **_kwargs):
        return None


def _body(event_id: int = 7) -> dict:
    return {
        "event_id": event_id,
        "home_team": "Home",
        "away_team": "Away",
        "home_team_futures": [
            {
                "market_id": 100,
                "market_name": "Championship",
                "probability": 0.45,
                "outcome_name": "Home",
            }
        ],
        "away_team_futures": [],
        "series_markets": [],
        "total_count": 1,
        "summary": None,
        "event_status": "live",
        "box_score": [],
        "game_period": None,
        "game_clock": None,
        "league_context": None,
    }


def _stamped(
    status: str,
    *,
    age_s: float = 0.0,
    event_id: int = 7,
    build_version: str | None = None,
) -> dict:
    created = datetime.now(timezone.utc) - timedelta(seconds=age_s)
    payload = rfc.stamp(_body(event_id), source_status=status, created_at=created)
    if build_version is not None:
        payload[concept_cache.ENVELOPE_FIELD][rfc.BUILD_FIELD] = build_version
    return payload


@pytest.fixture(autouse=True)
def _clear_related_futures_state():
    events_route._related_futures_cache.clear()
    events_route._STALE_REFRESH_INFLIGHT.clear()
    events_route._RELATED_FUTURES_INFLIGHT.clear()
    yield
    events_route._related_futures_cache.clear()
    events_route._STALE_REFRESH_INFLIGHT.clear()
    events_route._RELATED_FUTURES_INFLIGHT.clear()


def test_inline_build_budget_is_well_below_heroku_30s_limit():
    assert 0 < rfc.INLINE_BUILD_BUDGET_SECONDS <= 20.0


@pytest.mark.asyncio
async def test_cold_build_timeout_never_serves_refused_expired_mirror_and_returns_503():
    rc = _FakeRedis()
    over = rfc.stale_serve_ceiling_seconds("live") + 120
    rfc.write(7, _stamped("live", age_s=over), rc=rc)
    rc.delete(rfc.keys_for(7).primary)
    assert rfc.read(7, rc=rc) == (None, "stale_too_old")

    refreshed: list[str] = []

    async def _slow_build(event_id, db, debug=False):
        await asyncio.sleep(5.0)
        return _body(event_id), "live", [], True

    with (
        patch.object(rfc, "get_client", return_value=rc),
        patch.object(rfc, "INLINE_BUILD_BUDGET_SECONDS", 0.03),
        patch.object(events_route, "_build_related_futures", _slow_build),
        patch.object(
            events_route,
            "_serve_stale_and_refresh",
            lambda name, _rebuild: refreshed.append(name) or True,
        ),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await events_route.get_related_futures(7, False, _Session())

    assert exc_info.value.status_code == 503
    assert refreshed == ["related_futures:7"]


@pytest.mark.asyncio
async def test_stale_build_rebuilds_when_fast_and_returns_503_on_timeout():
    rc = _FakeRedis()
    rfc.write(7, _stamped("completed", age_s=10, build_version="rf-v0-old"), rc=rc)
    assert rfc.read(7, rc=rc) == (None, "stale_build")

    async def _fast_build(event_id, db, debug=False):
        return _body(event_id), "completed", [], True

    with (
        patch.object(rfc, "get_client", return_value=rc),
        patch.object(events_route, "_build_related_futures", _fast_build),
    ):
        fast_out = await events_route.get_related_futures(7, False, _Session())

    assert fast_out[concept_cache.ENVELOPE_FIELD]["availability"] == concept_cache.AVAILABILITY_LIVE
    assert fast_out[concept_cache.ENVELOPE_FIELD][rfc.BUILD_FIELD] == rfc.current_cache_version()

    events_route._related_futures_cache.clear()
    rfc.write(
        8,
        _stamped("completed", age_s=10, event_id=8, build_version="rf-v0-old"),
        rc=rc,
    )
    refreshed: list[str] = []

    async def _slow_build(event_id, db, debug=False):
        await asyncio.sleep(5.0)
        return _body(event_id), "completed", [], True

    with (
        patch.object(rfc, "get_client", return_value=rc),
        patch.object(rfc, "INLINE_BUILD_BUDGET_SECONDS", 0.03),
        patch.object(events_route, "_build_related_futures", _slow_build),
        patch.object(
            events_route,
            "_serve_stale_and_refresh",
            lambda name, _rebuild: refreshed.append(name) or True,
        ),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await events_route.get_related_futures(8, False, _Session())

    assert exc_info.value.status_code == 503
    assert refreshed == ["related_futures:8"]


@pytest.mark.asyncio
async def test_cold_build_timeout_with_no_stored_copy_returns_503_not_empty_200():
    rc = _FakeRedis()
    refreshed: list[str] = []

    async def _slow_build(event_id, db, debug=False):
        await asyncio.sleep(5.0)
        return _body(event_id), "live", [], True

    with (
        patch.object(rfc, "get_client", return_value=rc),
        patch.object(rfc, "INLINE_BUILD_BUDGET_SECONDS", 0.03),
        patch.object(events_route, "_build_related_futures", _slow_build),
        patch.object(
            events_route,
            "_serve_stale_and_refresh",
            lambda name, _rebuild: refreshed.append(name) or True,
        ),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await events_route.get_related_futures(7, False, _Session())

    assert exc_info.value.status_code == 503
    assert refreshed == ["related_futures:7"]


@pytest.mark.asyncio
async def test_sqlstate_57014_returns_503_and_refreshes_while_other_errors_propagate():
    rc = _FakeRedis()
    over = rfc.stale_serve_ceiling_seconds("live") + 60
    rfc.write(7, _stamped("live", age_s=over), rc=rc)
    rc.delete(rfc.keys_for(7).primary)

    class _QueryCanceled(Exception):
        sqlstate = "57014"

    async def _canceled_build(event_id, db, debug=False):
        raise _QueryCanceled("canceling statement due to statement timeout")

    refreshed: list[str] = []
    with (
        patch.object(rfc, "get_client", return_value=rc),
        patch.object(events_route, "_build_related_futures", _canceled_build),
        patch.object(
            events_route,
            "_serve_stale_and_refresh",
            lambda name, _rebuild: refreshed.append(name) or True,
        ),
    ):
        with pytest.raises(HTTPException) as exc_7:
            await events_route.get_related_futures(7, False, _Session())
        with pytest.raises(HTTPException) as exc_99:
            await events_route.get_related_futures(99, False, _Session())

    assert exc_7.value.status_code == 503
    assert exc_99.value.status_code == 503
    assert refreshed == ["related_futures:7", "related_futures:99"]

    async def _bug_build(event_id, db, debug=False):
        raise ValueError("unexpected query bug")

    with (
        patch.object(rfc, "get_client", return_value=rc),
        patch.object(events_route, "_build_related_futures", _bug_build),
    ):
        with pytest.raises(ValueError, match="unexpected query bug"):
            await events_route.get_related_futures(88, False, _Session())


@pytest.mark.asyncio
async def test_eight_concurrent_cold_requests_coalesce_to_one_build():
    rc = _FakeRedis()
    build_calls = 0
    leader_entered = asyncio.Event()
    release_build = asyncio.Event()

    async def _coordinated_build(event_id, db, debug=False):
        nonlocal build_calls
        build_calls += 1
        leader_entered.set()
        await release_build.wait()
        return _body(event_id), "live", [], True

    with (
        patch.object(rfc, "get_client", return_value=rc),
        patch.object(events_route, "_build_related_futures", _coordinated_build),
    ):
        tasks = [
            asyncio.create_task(events_route.get_related_futures(7, False, _Session()))
            for _ in range(8)
        ]
        await leader_entered.wait()
        await asyncio.sleep(0.01)
        release_build.set()
        results = await asyncio.gather(*tasks)

    assert build_calls == 1
    assert len(results) == 8
    assert all(r["event_id"] == 7 for r in results)
    assert all(
        r[concept_cache.ENVELOPE_FIELD]["availability"] == concept_cache.AVAILABILITY_LIVE
        for r in results
    )
    assert events_route._RELATED_FUTURES_INFLIGHT == {}


@pytest.mark.asyncio
async def test_eight_concurrent_timeouts_coalesce_to_one_503_and_refresh():
    rc = _FakeRedis()
    build_calls = 0
    leader_entered = asyncio.Event()
    refreshed: list[str] = []

    async def _slow_build(event_id, db, debug=False):
        nonlocal build_calls
        build_calls += 1
        leader_entered.set()
        await asyncio.sleep(5.0)
        return _body(event_id), "live", [], True

    with (
        patch.object(rfc, "get_client", return_value=rc),
        patch.object(rfc, "INLINE_BUILD_BUDGET_SECONDS", 0.05),
        patch.object(events_route, "_build_related_futures", _slow_build),
        patch.object(
            events_route,
            "_serve_stale_and_refresh",
            lambda name, _rebuild: refreshed.append(name) or True,
        ),
    ):
        leader = asyncio.create_task(events_route.get_related_futures(7, False, _Session()))
        await leader_entered.wait()
        await asyncio.sleep(0.01)
        waiters = [
            asyncio.create_task(events_route.get_related_futures(7, False, _Session()))
            for _ in range(7)
        ]
        outcomes = await asyncio.gather(leader, *waiters, return_exceptions=True)

    assert build_calls == 1
    assert all(isinstance(o, HTTPException) and o.status_code == 503 for o in outcomes)
    assert refreshed == ["related_futures:7"]


@pytest.mark.asyncio
async def test_abandoned_leader_does_not_cancel_waiters_and_elects_new_leader():
    rc = _FakeRedis()
    attempts = 0
    first_started = asyncio.Event()

    async def _build_twice(event_id, db, debug=False):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            first_started.set()
            await asyncio.sleep(5.0)
        return _body(event_id), "live", [], True

    with (
        patch.object(rfc, "get_client", return_value=rc),
        patch.object(events_route, "_build_related_futures", _build_twice),
    ):
        leader = asyncio.create_task(events_route.get_related_futures(7, False, _Session()))
        await first_started.wait()
        waiter = asyncio.create_task(events_route.get_related_futures(7, False, _Session()))
        await asyncio.sleep(0.01)
        leader.cancel()
        with pytest.raises(asyncio.CancelledError):
            await leader
        out = await waiter

    assert attempts == 2
    assert out["event_id"] == 7
    assert out[concept_cache.ENVELOPE_FIELD]["availability"] == concept_cache.AVAILABILITY_LIVE


@pytest.mark.asyncio
async def test_postgres_session_sets_statement_timeout_and_rolls_back_to_pool_on_timeout():
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    rc = _FakeRedis()

    class _FakePool:
        def __init__(self):
            self.checked_out = 0
            self.returned_dirty = 0

        @asynccontextmanager
        async def checkout(self, *, break_rollback: bool = False):
            self.checked_out += 1
            session = _PooledPgSession(self, break_rollback=break_rollback)
            try:
                yield session
            finally:
                if session.in_transaction:
                    self.returned_dirty += 1
                self.checked_out -= 1

    class _PooledPgSession:
        def __init__(self, pool: _FakePool, *, break_rollback: bool = False):
            self.pool = pool
            self.break_rollback = break_rollback
            self.executed_sql: list[str] = []
            self.in_transaction = False
            self.rollback_calls = 0

        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, stmt, *_args, **_kwargs):
            self.in_transaction = True
            self.executed_sql.append(str(stmt))
            return SimpleNamespace(all=lambda: [], scalar_one_or_none=lambda: None)

        async def rollback(self):
            self.rollback_calls += 1
            self.in_transaction = False
            if self.break_rollback:
                raise RuntimeError("broken rollback connection")

        async def scalar(self, *_args, **_kwargs):
            return None

    pool = _FakePool()

    async def _slow_pg_build(event_id, db, debug=False):
        await db.execute("SELECT 1")
        await asyncio.sleep(5.0)
        return _body(event_id), "live", [], True

    with (
        patch.object(rfc, "get_client", return_value=rc),
        patch.object(rfc, "INLINE_BUILD_BUDGET_SECONDS", 0.03),
        patch.object(events_route, "_build_related_futures", _slow_pg_build),
        patch.object(events_route, "_serve_stale_and_refresh", lambda *_a: True),
    ):
        async with pool.checkout() as session:
            with pytest.raises(HTTPException) as exc_info:
                await events_route.get_related_futures(7, False, session)
        assert exc_info.value.status_code == 503
        assert session.rollback_calls == 1
        assert not session.in_transaction
        assert any("SET LOCAL statement_timeout" in sql for sql in session.executed_sql)
        assert pool.checked_out == 0
        assert pool.returned_dirty == 0

    class _QueryCanceled(Exception):
        sqlstate = "57014"

    async def _canceled_pg_build(event_id, db, debug=False):
        await db.execute("SELECT 1")
        raise _QueryCanceled("canceling statement due to statement timeout")

    with (
        patch.object(rfc, "get_client", return_value=rc),
        patch.object(events_route, "_build_related_futures", _canceled_pg_build),
        patch.object(events_route, "_serve_stale_and_refresh", lambda *_a: True),
    ):
        async with pool.checkout(break_rollback=True) as session:
            with pytest.raises(HTTPException) as exc_info:
                await events_route.get_related_futures(8, False, session)
        assert exc_info.value.status_code == 503
        assert session.rollback_calls == 1
        assert not session.in_transaction
        assert pool.checked_out == 0
        assert pool.returned_dirty == 0
