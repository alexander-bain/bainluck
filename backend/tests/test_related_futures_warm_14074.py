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


@pytest.fixture(autouse=True)
def _reset_warmer_memo(monkeypatch):
    class _PinnedWarmerDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)

    monkeypatch.setattr(warmer, "datetime", _PinnedWarmerDT)
    warmer._reset_for_tests()
    yield
    warmer._reset_for_tests()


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


@pytest.mark.asyncio
async def test_warm_related_futures_orders_live_scheduled_then_recent_completed(monkeypatch):
    """Completed events within the recent lookback fill remaining budget after live & upcoming."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    eng = create_engine("sqlite:///:memory:")
    fixed_now = datetime(2025, 1, 15, 18, 0, 0, tzinfo=timezone.utc)
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE events (id INTEGER PRIMARY KEY, status TEXT, commence_time TIMESTAMP)"))
        conn.execute(
            text("INSERT INTO events (id, status, commence_time) VALUES (:id, :status, :commence_time)"),
            [
                {"id": 401, "status": "completed", "commence_time": fixed_now - timedelta(hours=3)},
                {"id": 402, "status": "scheduled", "commence_time": fixed_now + timedelta(hours=2)},
                {"id": 403, "status": "live", "commence_time": fixed_now - timedelta(minutes=20)},
                {"id": 404, "status": "completed", "commence_time": fixed_now - timedelta(hours=36)},
            ],
        )

    class _SyncAsAsyncSession:
        def __init__(self, s: Session):
            self._s = s

        async def execute(self, stmt, *args, **kwargs):
            return self._s.execute(stmt, *args, **kwargs)

    @asynccontextmanager
    async def _db_ctx():
        with Session(eng) as s:
            yield _SyncAsAsyncSession(s)

    class _FrozenDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now.astimezone(tz) if tz is not None else fixed_now.replace(tzinfo=None)

    built_ids: list[int] = []

    async def _fake_build(eid, _db):
        built_ids.append(eid)
        return {"event_id": eid, "home_team_futures": [{"market_id": 1}], "away_team_futures": []}, "completed", [1], True

    monkeypatch.setattr(warmer, "datetime", _FrozenDT)
    monkeypatch.setattr("app.tasks.base.get_task_session", _db_ctx)
    monkeypatch.setattr(events_route, "_build_related_futures", _fake_build)
    monkeypatch.setattr(events_route, "_publish_related_futures", AsyncMock(return_value={}))
    events_route._RELATED_FUTURES_INFLIGHT.clear()

    reads = {
        403: ({"event_id": 403}, "live"),
        402: (None, "miss"),
        401: (None, "miss"),
    }
    with patch.object(rfc, "read", side_effect=lambda eid, rc=None: reads[eid]):
        summary = await warmer._warm_related_futures(rc=object())

    eng.dispose()
    assert summary["candidates"] == 3
    assert summary["skipped_fresh"] == 1
    assert summary["warmed"] == 2
    assert built_ids == [402, 401]


@pytest.mark.asyncio
async def test_warm_related_futures_memoizes_uncacheable_until_status_change_or_expiry(monkeypatch):
    status = "scheduled"
    mono = [100.0]

    class _Session:
        async def execute(self, *_a, **_kw):
            return SimpleNamespace(
                all=lambda: [SimpleNamespace(id=501, status=status, commence_time=NOW + timedelta(hours=1))]
            )

    @asynccontextmanager
    async def _fake_session():
        yield _Session()

    builds = 0

    async def _fake_build(eid, _db):
        nonlocal builds
        builds += 1
        return {"event_id": eid, "home_team_futures": [], "away_team_futures": []}, status, [], False

    monkeypatch.setattr(warmer.time, "monotonic", lambda: mono[0])
    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    monkeypatch.setattr(events_route, "_build_related_futures", _fake_build)
    monkeypatch.setattr(events_route, "_publish_related_futures", AsyncMock(return_value={}))
    events_route._RELATED_FUTURES_INFLIGHT.clear()

    with patch.object(rfc, "read", return_value=(None, "miss")):
        # First call builds and records uncacheable memo.
        s1 = await warmer._warm_related_futures(rc=object())
        assert s1["skipped_uncacheable"] == 1
        assert builds == 1

        # Second call within cooldown skips _build_related_futures entirely.
        mono[0] = 100.0 + warmer.UNCACHEABLE_COOLDOWN_SECONDS - 1.0
        s2 = await warmer._warm_related_futures(rc=object())
        assert s2["skipped_uncacheable"] == 1
        assert builds == 1

        # Status change (scheduled -> live) bypasses the memo and re-evaluates.
        status = "live"
        s3 = await warmer._warm_related_futures(rc=object())
        assert s3["skipped_uncacheable"] == 1
        assert builds == 2

        # After cooldown expires, re-evaluates again.
        mono[0] = 100.0 + (2 * warmer.UNCACHEABLE_COOLDOWN_SECONDS) + 5.0
        s4 = await warmer._warm_related_futures(rc=object())
        assert s4["skipped_uncacheable"] == 1
        assert builds == 3


@pytest.mark.asyncio
async def test_warm_related_futures_skips_only_nightly_settlement_window(monkeypatch):
    db_calls = 0

    @asynccontextmanager
    async def _counting_session():
        nonlocal db_calls
        db_calls += 1

        class _Session:
            async def execute(self, *_a, **_kw):
                return SimpleNamespace(all=lambda: [])

        yield _Session()

    class _FrozenDT(datetime):
        current = datetime(2025, 1, 15, 10, 35, 0, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz) if tz is not None else cls.current.replace(tzinfo=None)

    monkeypatch.setattr(warmer, "datetime", _FrozenDT)
    monkeypatch.setattr("app.tasks.base.get_task_session", _counting_session)
    events_route._RELATED_FUTURES_INFLIGHT.clear()

    # Inside 10:30-10:44 UTC: exits immediately with 0 DB queries.
    s_skip = await warmer._warm_related_futures(rc=object())
    assert s_skip["terminal"] == "complete"
    assert s_skip["skipped_settlement_window"] is True
    assert db_calls == 0

    # At :35 in another hour (18:35 UTC): runs normally.
    _FrozenDT.current = datetime(2025, 1, 15, 18, 35, 0, tzinfo=timezone.utc)
    s_run = await warmer._warm_related_futures(rc=object())
    assert s_run["terminal"] == "complete"
    assert s_run.get("skipped_settlement_window") is not True
    assert db_calls >= 1


def test_warm_related_futures_assembled_schedule_respects_900_a():
    """900 A: 2-min cadence all day on Dec 25 PT except 2:30-2:44 AM PT (10:30-10:44 UTC)."""
    from app.tasks import celery_app

    entries = [
        (name, entry["schedule"])
        for name, entry in celery_app.conf.beat_schedule.items()
        if entry.get("task") == "app.tasks.warm_related_futures"
    ]
    assert {name for name, _ in entries} == {
        "warm-related-futures",
        "warm-related-futures-hour-10",
    }

    fired_utc: set[tuple[int, int]] = set()
    for _name, sched in entries:
        for h in sched.hour:
            for m in sched.minute:
                fired_utc.add((int(h), int(m)))

    # 2:28 AM PT = 10:28 UTC; 2:46 AM PT = 10:46 UTC (Dec 25 PST = UTC-8).
    assert (10, 28) in fired_utc
    assert (10, 46) in fired_utc
    for m in range(30, 45):
        assert (10, m) not in fired_utc, f"must not fire at 10:{m:02d} UTC"

    # Full 24h UTC coverage: every even minute except 10:30..10:44 (8 even slots).
    expected_utc = {
        (h, m)
        for h in range(24)
        for m in range(0, 60, 2)
        if not (h == 10 and 30 <= m <= 44)
    }
    assert fired_utc == expected_utc
    assert len(fired_utc) == 712
