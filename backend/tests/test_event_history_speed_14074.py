"""Regression tests for /api/events/{id}/history L1 compression, SWR & encoding (#14074)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from unittest.mock import AsyncMock

import pytest

from app.routes import events as events_route
from app.utils import event_history_cache as ehc

NOW = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)


def test_lease_and_stale_keeps_recently_finished_short_without_stale():
    payload = {"event_id": 11, "status": "completed"}

    recent_marks, token1 = ehc.begin_marks()
    try:
        ehc.mark_finished(True, finished_at=NOW - timedelta(minutes=2))
    finally:
        ehc.end_marks(token1)
    assert ehc.lease_and_stale_for(recent_marks, payload, now_utc=NOW) == (
        ehc.FINISHED_TTL,
        False,
    )

    settled_marks, token2 = ehc.begin_marks()
    try:
        ehc.mark_finished(True, finished_at=NOW - timedelta(hours=2))
    finally:
        ehc.end_marks(token2)
    assert ehc.lease_and_stale_for(settled_marks, payload, now_utc=NOW) == (
        ehc.SETTLED_FINISHED_TTL,
        True,
    )


def test_event_history_cache_compresses_large_finished_payload():
    ehc._reset_for_tests()
    big_body = json.dumps(
        {
            "event_id": 99,
            "history": [
                {"timestamp": NOW.isoformat(), "home_probability": 0.5}
                for _ in range(2500)
            ],
        },
        separators=(",", ":"),
    ).encode("utf-8")
    assert len(big_body) > 100_000
    k = ehc.finished_cache_key(99, "since_start")
    ehc.write(k, big_body, "public, max-age=3600", ehc.SETTLED_FINISHED_TTL, allow_stale=True)
    assert 0 < ehc.total_bytes() < len(big_body) // 3
    assert ehc.read(k) == (big_body, "public, max-age=3600")
    ehc._reset_for_tests()


@pytest.mark.asyncio
async def test_route_serves_stale_hit_for_settled_finished_and_refreshes(monkeypatch):
    ehc._reset_for_tests()
    clock = [1000.0]
    monkeypatch.setattr(ehc.time, "time", lambda: clock[0])

    calls = 0

    async def fake_build(event_id, *, hours, chart_range, response, db, fresh):
        nonlocal calls
        calls += 1
        ehc.mark_finished(True, finished_at=datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc))
        return {"event_id": event_id, "status": "completed", "marker": calls}

    class _DummySessionCtx:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(events_route, "get_event_odds_history", fake_build)
    monkeypatch.setattr(
        "app.services.database.async_session_maker",
        lambda: _DummySessionCtx(),
    )

    k = ehc.finished_cache_key(77, "since_start")
    body_v1 = events_route._encode_history_payload(
        {"event_id": 77, "status": "completed", "marker": 0}
    )
    ehc.write(
        k,
        body_v1,
        "public, max-age=3600",
        ehc.SETTLED_FINISHED_TTL,
        now=clock[0],
        allow_stale=True,
    )

    # Past 300s fresh TTL, inside 1500s stale grace: serves stale_hit immediately & refreshes async.
    clock[0] = 1400.0
    resp = await events_route.get_event_odds_history_cached(
        77, hours=48, chart_range="since_start", response=None, db=AsyncMock(), fresh=False
    )
    assert resp.headers["x-feed-cache"] == "stale_hit"
    assert json.loads(resp.body)["marker"] == 0
    await asyncio.sleep(0.05)
    assert calls == 1
    hit = ehc.read(k, now=clock[0])
    assert hit is not None
    assert json.loads(hit[0])["marker"] == 1
    ehc._reset_for_tests()


def test_encode_history_payload_handles_decimal_fallback():
    raw_ok = events_route._encode_history_payload({"event_id": 1, "points": 2})
    assert json.loads(raw_ok) == {"event_id": 1, "points": 2}
    raw_dec = events_route._encode_history_payload({"event_id": 1, "val": Decimal("0.25")})
    assert json.loads(raw_dec) == {"event_id": 1, "val": 0.25}
