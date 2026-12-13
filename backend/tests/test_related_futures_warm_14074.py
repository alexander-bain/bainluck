"""Guard tests for #14074: bounded background pre-warmer for /related-futures."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.routes import events as events_route
from app.tasks import related_futures_warm as warmer
from app.utils import related_futures_cache as rfc

NOW = datetime(2025, 1, 15, 18, 0, 0, tzinfo=timezone.utc)


def _stamped_body(event_id: int, *, status: str, age_s: float) -> dict:
    created = datetime.now(timezone.utc) - timedelta(seconds=age_s)
    payload = rfc.stamp(
        {
            "event_id": event_id,
            "home_team": "Home",
            "away_team": "Away",
            "home_team_futures": [{"market_id": 1, "outcome_id": 10}],
            "away_team_futures": [],
            "series_markets": [],
            "total_count": 1,
            "event_status": status,
        },
        source_status=status,
        created_at=created,
        source_commence_time=datetime.now(timezone.utc) + timedelta(hours=2),
    )
    return payload


@pytest.mark.asyncio
async def test_warm_related_futures_skips_fresh_and_warms_missing_and_aging(monkeypatch):
    rows = [
        SimpleNamespace(id=101, status="live", commence_time=NOW),
        SimpleNamespace(id=102, status="scheduled", commence_time=NOW + timedelta(hours=1)),
        SimpleNamespace(id=103, status="scheduled", commence_time=NOW + timedelta(hours=2)),
        SimpleNamespace(id=104, status="scheduled", commence_time=NOW + timedelta(hours=3)),
        SimpleNamespace(id=105, status="scheduled", commence_time=NOW + timedelta(hours=4)),
    ]

    class _Session:
        async def execute(self, *_a, **_kw):
            return SimpleNamespace(all=lambda: rows)

    @asynccontextmanager
    async def _fake_session():
        yield _Session()

    reads = {
        101: ({"event_id": 101}, "live"),  # fresh -> skip
        102: (_stamped_body(102, status="scheduled", age_s=120), "stale_ok"),  # < 240s -> skip
        103: (_stamped_body(103, status="scheduled", age_s=300), "stale_ok"),  # >= 240s -> warm
        104: (None, "miss"),  # cold -> warm
        105: (None, "miss"),  # uncacheable -> no publish
    }
    built_ids: list[int] = []
    published_ids: list[int] = []

    async def _fake_build(eid, _db):
        built_ids.append(eid)
        if eid == 105:
            return {"event_id": eid, "home_team_futures": [], "away_team_futures": []}, "scheduled", [], False
        return {"event_id": eid, "home_team_futures": [{"market_id": 1}], "away_team_futures": []}, "scheduled", [1], True

    async def _fake_publish(eid, *_a, **_kw):
        published_ids.append(eid)
        return {"event_id": eid}

    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    monkeypatch.setattr(events_route, "_build_related_futures", _fake_build)
    monkeypatch.setattr(events_route, "_publish_related_futures", _fake_publish)
    events_route._RELATED_FUTURES_INFLIGHT.clear()

    with patch.object(rfc, "read", side_effect=lambda eid, rc=None: reads[eid]):
        summary = await warmer._warm_related_futures(rc=object())

    assert summary["terminal"] == "complete"
    assert summary["candidates"] == 5
    assert summary["skipped_fresh"] == 2
    assert summary["warmed"] == 2
    assert summary["skipped_uncacheable"] == 1
    assert summary["failed"] == 0
    assert built_ids == [103, 104, 105]
    assert published_ids == [103, 104]


@pytest.mark.asyncio
async def test_warm_related_futures_respects_max_warms_cap(monkeypatch):
    rows = [
        SimpleNamespace(id=200 + i, status="live", commence_time=NOW)
        for i in range(5)
    ]

    class _Session:
        async def execute(self, *_a, **_kw):
            return SimpleNamespace(all=lambda: rows)

    @asynccontextmanager
    async def _fake_session():
        yield _Session()

    built_ids: list[int] = []

    async def _fake_build(eid, _db):
        built_ids.append(eid)
        return {"event_id": eid}, "live", [1], True

    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    monkeypatch.setattr(events_route, "_build_related_futures", _fake_build)
    monkeypatch.setattr(events_route, "_publish_related_futures", AsyncMock(return_value={}))
    events_route._RELATED_FUTURES_INFLIGHT.clear()

    with patch.object(rfc, "read", return_value=(None, "miss")):
        summary = await warmer._warm_related_futures(max_warms=2, rc=object())

    assert summary["warmed"] == 2
    assert built_ids == [200, 201]


@pytest.mark.asyncio
async def test_warm_related_futures_partial_and_logs_warning_when_any_rebuild_fails(monkeypatch, caplog):
    rows = [
        SimpleNamespace(id=301, status="live", commence_time=NOW),
        SimpleNamespace(id=302, status="scheduled", commence_time=NOW + timedelta(hours=1)),
    ]

    class _Session:
        async def execute(self, *_a, **_kw):
            return SimpleNamespace(all=lambda: rows)

    @asynccontextmanager
    async def _fake_session():
        yield _Session()

    async def _fake_build(eid, _db):
        if eid == 302:
            raise RuntimeError("boom")
        return {"event_id": eid, "home_team_futures": [{"market_id": 1}], "away_team_futures": []}, "live", [1], True

    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    monkeypatch.setattr(events_route, "_build_related_futures", _fake_build)
    monkeypatch.setattr(events_route, "_publish_related_futures", AsyncMock(return_value={}))
    events_route._RELATED_FUTURES_INFLIGHT.clear()

    with caplog.at_level("WARNING"), patch.object(rfc, "read", return_value=(None, "miss")):
        summary = await warmer._warm_related_futures(rc=object())

    assert summary["warmed"] == 1
    assert summary["failed"] == 1
    assert summary["terminal"] == "partial"
    assert any("warm_related_futures: failed for event 302" in rec.message for rec in caplog.records)
