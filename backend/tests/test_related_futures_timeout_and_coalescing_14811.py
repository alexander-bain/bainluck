"""Guard tests for #14811: cold /related-futures builds stay bounded inside
Heroku's 30 s limit, coalesce concurrent requests per event, and serve any
stored copy behind a background refresh on timeout or SQLSTATE 57014.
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


def _body(event_id: int = 7, *, include_american_odds: bool = False) -> dict:
    future_row = {
        "market_id": 100,
        "market_name": "Championship",
        "probability": 0.45,
        "outcome_name": "Home",
    }
    if include_american_odds:
        future_row["american_odds"] = 120
    return {
        "event_id": event_id,
        "home_team": "Home",
        "away_team": "Away",
        "home_team_futures": [future_row],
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
    include_american_odds: bool = False,
) -> dict:
    created = datetime.now(timezone.utc) - timedelta(seconds=age_s)
    payload = rfc.stamp(
        _body(event_id, include_american_odds=include_american_odds),
        source_status=status,
        created_at=created,
    )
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
async def test_cold_build_timeout_with_expired_mirror_serves_stored_copy_and_refreshes():
    rc = _FakeRedis()
    over = rfc.stale_serve_ceiling_seconds("live") + 120
    rfc.write(
        7,
        _stamped("live", age_s=over, include_american_odds=True),
        rc=rc,
    )
    rc.delete(rfc.keys_for(7).primary)
    assert rfc.read(7, rc=rc) == (None, "stale_too_old")

    refreshed: list[str] = []

    async def _slow_build(event_id, db, debug=False):
        await asyncio.sleep(5.0)
        return _body(event_id), "live", [], True

    def _capture_refresh(name, _rebuild):
        refreshed.append(name)
        return True

    with (
        patch.object(rfc, "get_client", return_value=rc),
        patch.object(rfc, "INLINE_BUILD_BUDGET_SECONDS", 0.03),
        patch.object(events_route, "_build_related_futures", _slow_build),
        patch.object(events_route, "_serve_stale_and_refresh", _capture_refresh),
    ):
        out = await events_route.get_related_futures(7, False, _Session())

    assert out["event_id"] == 7
    assert out[concept_cache.ENVELOPE_FIELD]["availability"] == concept_cache.AVAILABILITY_STALE_OK
    assert "american_odds" not in out["home_team_futures"][0]
    assert refreshed == ["related_futures:7"]


@pytest.mark.asyncio
async def test_stale_build_rebuilds_when_fast_but_serves_stored_mirror_on_timeout():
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
        slow_out = await events_route.get_related_futures(8, False, _Session())

    assert slow_out["event_id"] == 8
    assert slow_out[concept_cache.ENVELOPE_FIELD]["availability"] == concept_cache.AVAILABILITY_STALE_OK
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
async def test_sqlstate_57014_degrades_to_stored_or_503_while_other_errors_propagate():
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
        fallback_out = await events_route.get_related_futures(7, False, _Session())
        with pytest.raises(HTTPException) as exc_info:
            await events_route.get_related_futures(99, False, _Session())

    assert fallback_out[concept_cache.ENVELOPE_FIELD]["availability"] == concept_cache.AVAILABILITY_STALE_OK
    assert exc_info.value.status_code == 503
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
        # Let all seven waiters register onto _RELATED_FUTURES_INFLIGHT before releasing.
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
