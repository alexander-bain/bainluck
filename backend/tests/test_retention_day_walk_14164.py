"""Tests for #14164 chronological day-at-a-time snapshot collapse (``mode='day_walk'``)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import inspect
import json
import logging

import pytest

import app.tasks as tasks_mod
from app.tasks import celery_app, redis_state, retention
from app.utils.task_verdict import COMPLETE, FAILED, PARTIAL, verdict_for


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.store.get(key)

    def set(self, key: str, value: str, **_kwargs) -> bool:
        self.store[key] = value
        return True


class _QueryCanceledError(Exception):
    def __init__(self, msg: str = "canceling statement due to statement timeout") -> None:
        super().__init__(msg)
        self.sqlstate = "57014"


def _freeze_cutoff(monkeypatch, cutoff: datetime, *, min_age_hours: int = 48) -> None:
    fixed_now = cutoff + timedelta(hours=min_age_hours)

    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now if tz is None else fixed_now.astimezone(tz)

    monkeypatch.setattr(retention, "datetime", _FixedDateTime)


def _patch_day_walk_harness(
    monkeypatch,
    *,
    oldest: datetime | None,
    collapse_window_fn,
    redis_client: _FakeRedis | None = None,
) -> _FakeRedis:
    fake_redis = redis_client or _FakeRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)

    @asynccontextmanager
    async def _fake_session(*_args, **_kwargs):
        yield object()

    monkeypatch.setattr(retention, "get_task_session", _fake_session)

    async def _fake_oldest(_session, _cfg, _cutoff):
        return oldest

    monkeypatch.setattr(retention, "_select_oldest_aged_timestamp", _fake_oldest)
    monkeypatch.setattr(retention, "_collapse_window_sql", collapse_window_fn)
    return fake_redis


@pytest.mark.asyncio
async def test_day_walk_cold_start_empty_table_returns_complete_and_caught_up(monkeypatch):
    async def _never_called(*_args, **_kwargs):
        raise AssertionError("_collapse_window_sql must not run when oldest is None")

    fake_redis = _patch_day_walk_harness(
        monkeypatch,
        oldest=None,
        collapse_window_fn=_never_called,
    )

    out = await retention._collapse_snapshots_impl(table="futures", mode="day_walk")

    assert out["mode"] == "day_walk"
    assert out["table"] == "futures"
    assert out["terminal"] == "complete"
    assert out["alert_reason"] is None
    assert out["caught_up"] is True
    assert out["rows_deleted"] == 0
    assert out["keepers_updated"] == 0
    assert out["slices_processed"] == 0
    assert out["resumed_from"] == "cursor:absent:empty"
    assert fake_redis.store == {}
    v = verdict_for("collapse_snapshots:futures", out)
    assert v.verdict == COMPLETE
    assert v.is_green is True


@pytest.mark.asyncio
async def test_day_walk_walks_chronologically_and_resumes_from_redis_cursor(monkeypatch):
    base = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    cutoff = base + timedelta(hours=3)
    oldest = base + timedelta(minutes=27)
    _freeze_cutoff(monkeypatch, cutoff)

    seen_windows: list[tuple[datetime, datetime]] = []

    async def _collapse(_session, _cfg, w_start: datetime, w_end: datetime) -> tuple[int, int]:
        seen_windows.append((w_start, w_end))
        return 10, 2

    fake_redis = _patch_day_walk_harness(
        monkeypatch,
        oldest=oldest,
        collapse_window_fn=_collapse,
    )

    out1 = await retention._collapse_snapshots_impl(
        table="futures",
        mode="day_walk",
        limit=2,
        slice_hours=1.0,
        time_budget_seconds=60.0,
    )

    assert out1["terminal"] == "complete"
    assert out1["resumed_from"] == "oldest:init"
    assert out1["slices_processed"] == 2
    assert out1["rows_deleted"] == 20
    assert out1["keepers_updated"] == 4
    assert out1["caught_up"] is False
    assert seen_windows == [
        (base, base + timedelta(hours=1)),
        (base + timedelta(hours=1), base + timedelta(hours=2)),
    ]
    ckey = retention._day_cursor_key("futures")
    saved = json.loads(fake_redis.store[ckey])
    assert saved["cursor_at"] == (base + timedelta(hours=2)).isoformat()

    # Next run resumes from the persisted Redis cursor and catches up to cutoff.
    out2 = await retention._collapse_snapshots_impl(
        table="futures",
        mode="day_walk",
        limit=10,
        slice_hours=1.0,
        time_budget_seconds=60.0,
    )
    assert out2["terminal"] == "complete"
    assert out2["resumed_from"] == "redis"
    assert out2["slices_processed"] == 1
    assert out2["caught_up"] is True
    assert seen_windows[-1] == (base + timedelta(hours=2), base + timedelta(hours=3))

    # Subsequent run once caught up performs no window queries.
    out3 = await retention._collapse_snapshots_impl(
        table="futures",
        mode="day_walk",
        slice_hours=1.0,
        time_budget_seconds=60.0,
    )
    assert out3["terminal"] == "complete"
    assert out3["caught_up"] is True
    assert out3["slices_processed"] == 0
    assert len(seen_windows) == 3


@pytest.mark.asyncio
async def test_day_walk_stops_cleanly_on_time_budget_and_keeps_cursor(monkeypatch):
    base = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    cutoff = base + timedelta(hours=5)
    _freeze_cutoff(monkeypatch, cutoff)

    clock = [500.0]
    monkeypatch.setattr(retention.time, "monotonic", lambda: clock[0])
    seen_windows: list[tuple[datetime, datetime]] = []

    async def _collapse(_session, _cfg, w_start: datetime, w_end: datetime) -> tuple[int, int]:
        seen_windows.append((w_start, w_end))
        clock[0] += 4.0
        return 7, 1

    fake_redis = _patch_day_walk_harness(
        monkeypatch,
        oldest=base + timedelta(minutes=5),
        collapse_window_fn=_collapse,
    )

    out = await retention._collapse_snapshots_impl(
        table="futures",
        mode="day_walk",
        limit=None,
        slice_hours=1.0,
        time_budget_seconds=10.0,
    )

    assert out["terminal"] == "partial"
    assert out["alert_reason"] == "stopped_on_budget"
    assert out["stopped_on_budget"] is True
    assert out["caught_up"] is False
    assert out["slices_processed"] == 3
    assert seen_windows == [
        (base, base + timedelta(hours=1)),
        (base + timedelta(hours=1), base + timedelta(hours=2)),
        (base + timedelta(hours=2), base + timedelta(hours=3)),
    ]
    ckey = retention._day_cursor_key("futures")
    assert json.loads(fake_redis.store[ckey])["cursor_at"] == (
        base + timedelta(hours=3)
    ).isoformat()
    v = verdict_for("collapse_snapshots:futures", out)
    assert v.verdict == PARTIAL
    assert v.is_green is False


@pytest.mark.asyncio
async def test_day_walk_bisects_on_statement_timeout_down_to_min_slice_and_handles_failures(
    monkeypatch,
):
    base = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    cutoff = base + timedelta(hours=1)
    _freeze_cutoff(monkeypatch, cutoff)

    attempts: list[tuple[datetime, datetime]] = []

    async def _collapse_bisect(_session, _cfg, w_start: datetime, w_end: datetime) -> tuple[int, int]:
        attempts.append((w_start, w_end))
        # Fail any slice larger than 15 minutes so 1h -> 30m -> two 15m halves -> ...
        if (w_end - w_start) > timedelta(minutes=15):
            raise _QueryCanceledError()
        return 3, 1

    fake_redis = _patch_day_walk_harness(
        monkeypatch,
        oldest=base,
        collapse_window_fn=_collapse_bisect,
    )

    out = await retention._collapse_snapshots_impl(
        table="futures",
        mode="day_walk",
        slice_hours=1.0,
        time_budget_seconds=60.0,
    )

    assert out["terminal"] == "complete"
    assert out["caught_up"] is True
    assert out["slices_bisected"] == 3
    assert out["slices_processed"] == 4
    assert out["rows_deleted"] == 12
    assert attempts == [
        (base, base + timedelta(hours=1)),
        (base, base + timedelta(minutes=30)),
        (base, base + timedelta(minutes=15)),
        (base + timedelta(minutes=15), base + timedelta(minutes=30)),
        (base + timedelta(minutes=30), base + timedelta(hours=1)),
        (base + timedelta(minutes=30), base + timedelta(minutes=45)),
        (base + timedelta(minutes=45), base + timedelta(hours=1)),
    ]
    ckey = retention._day_cursor_key("futures")
    assert json.loads(fake_redis.store[ckey])["cursor_at"] == cutoff.isoformat()

    # Failure on first slice -> terminal='failed' and zero slices persisted.
    async def _always_boom(_session, _cfg, _w_start: datetime, _w_end: datetime):
        raise RuntimeError("db unavailable")

    fake_redis_fail = _patch_day_walk_harness(
        monkeypatch,
        oldest=base,
        collapse_window_fn=_always_boom,
    )
    out_failed = await retention._collapse_snapshots_impl(
        table="futures",
        mode="day_walk",
        slice_hours=1.0,
        time_budget_seconds=60.0,
    )
    assert out_failed["terminal"] == "failed"
    assert out_failed["alert_reason"] == "slice_failed"
    assert out_failed["slices_failed"] == 1
    assert ckey not in fake_redis_fail.store
    assert verdict_for("collapse_snapshots:futures", out_failed).verdict == FAILED

    # Failure after at least one committed slice -> terminal='partial' and cursor preserved.
    async def _fail_second_slice(_session, _cfg, w_start: datetime, _w_end: datetime):
        if w_start > base:
            raise _QueryCanceledError("timeout even at min slice")
        return 5, 1

    fake_redis_partial = _patch_day_walk_harness(
        monkeypatch,
        oldest=base,
        collapse_window_fn=_fail_second_slice,
    )
    cutoff_two = base + timedelta(minutes=10)
    _freeze_cutoff(monkeypatch, cutoff_two)
    out_partial = await retention._collapse_snapshots_impl(
        table="futures",
        mode="day_walk",
        slice_hours=5.0 / 60.0,
        time_budget_seconds=60.0,
    )
    assert out_partial["terminal"] == "partial"
    assert out_partial["alert_reason"] == "partial_failures"
    assert out_partial["slices_processed"] == 1
    assert out_partial["slices_failed"] == 1
    assert out_partial["caught_up"] is False
    assert json.loads(fake_redis_partial.store[ckey])["cursor_at"] == (
        base + timedelta(minutes=5)
    ).isoformat()
    assert verdict_for("collapse_snapshots:futures", out_partial).verdict == PARTIAL


@pytest.mark.asyncio
async def test_day_walk_dispatch_unknown_mode_and_max_days(monkeypatch):
    bad = await retention._collapse_snapshots_impl(table="futures", mode="bogus")
    assert bad["terminal"] == "failed"
    assert bad["alert_reason"] == "unknown_mode"
    assert verdict_for("collapse_snapshots:futures", bad).verdict == FAILED

    base = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    cutoff = base + timedelta(days=5)
    _freeze_cutoff(monkeypatch, cutoff)

    seen_windows: list[tuple[datetime, datetime]] = []

    async def _collapse(_session, _cfg, w_start: datetime, w_end: datetime) -> tuple[int, int]:
        seen_windows.append((w_start, w_end))
        return 1, 1

    fake_redis = _patch_day_walk_harness(
        monkeypatch,
        oldest=base,
        collapse_window_fn=_collapse,
    )
    out = await retention._collapse_snapshots_impl(
        table="futures",
        mode="day_walk",
        max_days=0.5,
        slice_hours=6.0,
        time_budget_seconds=60.0,
    )
    assert out["terminal"] == "complete"
    assert out["caught_up"] is False
    assert out["slices_processed"] == 2
    assert seen_windows == [
        (base, base + timedelta(hours=6)),
        (base + timedelta(hours=6), base + timedelta(hours=12)),
    ]
    ckey = retention._day_cursor_key("futures")
    assert json.loads(fake_redis.store[ckey])["cursor_at"] == (
        base + timedelta(hours=12)
    ).isoformat()


def test_day_walk_decision_68_and_sql_keeper_invariants():
    sched = celery_app.conf.beat_schedule or {}
    assert "collapse-futures-snapshots-daily" not in sched

    sig = inspect.signature(tasks_mod.collapse_snapshots.run)
    for param in ("table", "limit", "mode", "max_days", "slice_hours"):
        assert param in sig.parameters

    sql = retention._build_window_collapse_sql(retention._TABLE_CONFIG["futures"])
    assert "MIN(id)" not in sql
    assert "(ARRAY_AGG(id ORDER BY captured_at ASC, id ASC))[1] AS keeper_id" in sql


@pytest.mark.asyncio
async def test_day_walk_max_days_clamped_to_cutoff(monkeypatch):
    base = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    cutoff = base + timedelta(hours=6)
    _freeze_cutoff(monkeypatch, cutoff)

    seen_windows: list[tuple[datetime, datetime]] = []

    async def _collapse(_session, _cfg, w_start: datetime, w_end: datetime) -> tuple[int, int]:
        seen_windows.append((w_start, w_end))
        return 2, 1

    fake_redis = _patch_day_walk_harness(
        monkeypatch,
        oldest=base,
        collapse_window_fn=_collapse,
    )
    out = await retention._collapse_snapshots_impl(
        table="futures",
        mode="day_walk",
        max_days=10.0,
        slice_hours=4.0,
        time_budget_seconds=60.0,
    )
    assert seen_windows == [
        (base, base + timedelta(hours=4)),
        (base + timedelta(hours=4), cutoff),
    ]
    assert all(w_end <= cutoff for _w_start, w_end in seen_windows)
    assert out["terminal"] == "complete"
    assert out["caught_up"] is True
    assert out["cursor_at"] == cutoff.isoformat()
    ckey = retention._day_cursor_key("futures")
    assert json.loads(fake_redis.store[ckey])["cursor_at"] == cutoff.isoformat()


@pytest.mark.asyncio
async def test_day_walk_non_timeout_failure_stops_without_skipping_slice_or_advancing_cursor(
    monkeypatch,
):
    base = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    cutoff = base + timedelta(hours=3)
    _freeze_cutoff(monkeypatch, cutoff)

    seen_windows: list[tuple[datetime, datetime]] = []
    fail_second = True

    async def _collapse(_session, _cfg, w_start: datetime, w_end: datetime) -> tuple[int, int]:
        seen_windows.append((w_start, w_end))
        if fail_second and w_start == base + timedelta(hours=1):
            raise RuntimeError("connection reset")
        return (4, 1) if w_start == base else (2, 1)

    fake_redis = _patch_day_walk_harness(
        monkeypatch,
        oldest=base,
        collapse_window_fn=_collapse,
    )

    out1 = await retention._collapse_snapshots_impl(
        table="futures",
        mode="day_walk",
        slice_hours=1.0,
        time_budget_seconds=60.0,
    )
    assert seen_windows == [
        (base, base + timedelta(hours=1)),
        (base + timedelta(hours=1), base + timedelta(hours=2)),
    ]
    assert out1["terminal"] == "partial"
    assert out1["alert_reason"] == "partial_failures"
    assert out1["caught_up"] is False
    assert out1["slices_processed"] == 1
    assert out1["slices_bisected"] == 0
    assert out1["slices_failed"] == 1
    assert out1["rows_deleted"] == 4
    expected_cursor = (base + timedelta(hours=1)).isoformat()
    assert out1["cursor_at"] == expected_cursor
    ckey = retention._day_cursor_key("futures")
    assert json.loads(fake_redis.store[ckey])["cursor_at"] == expected_cursor
    assert verdict_for("collapse_snapshots:futures", out1).verdict == PARTIAL

    # Subsequent run retries the failed slice rather than skipping it.
    fail_second = False
    seen_windows.clear()
    out2 = await retention._collapse_snapshots_impl(
        table="futures",
        mode="day_walk",
        slice_hours=1.0,
        time_budget_seconds=60.0,
    )
    assert seen_windows == [
        (base + timedelta(hours=1), base + timedelta(hours=2)),
        (base + timedelta(hours=2), base + timedelta(hours=3)),
    ]
    assert out2["terminal"] == "complete"
    assert out2["resumed_from"] == "redis"
    assert out2["caught_up"] is True
    assert out2["slices_processed"] == 2
    assert out2["cursor_at"] == cutoff.isoformat()
    assert json.loads(fake_redis.store[ckey])["cursor_at"] == cutoff.isoformat()


@pytest.mark.asyncio
async def test_day_walk_emits_zero_rows_collapsed_alert_when_slices_processed_delete_nothing(
    monkeypatch, caplog
):
    base = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    cutoff = base + timedelta(hours=2)
    _freeze_cutoff(monkeypatch, cutoff)

    async def _collapse(_session, _cfg, _w_start: datetime, _w_end: datetime) -> tuple[int, int]:
        return 0, 0

    _patch_day_walk_harness(
        monkeypatch,
        oldest=base,
        collapse_window_fn=_collapse,
    )

    with caplog.at_level(logging.WARNING, logger=retention.logger.name):
        out = await retention._collapse_snapshots_impl(
            table="futures",
            mode="day_walk",
            slice_hours=1.0,
            time_budget_seconds=60.0,
        )

    assert out["terminal"] == "complete"
    assert out["alert_reason"] == "zero_rows_collapsed"
    assert out["slices_processed"] == 2
    assert out["rows_deleted"] == 0
    assert out["caught_up"] is True
    assert "collapse_snapshots_alert" in caplog.text
    assert "reason=zero_rows_collapsed" in caplog.text
    assert verdict_for("collapse_snapshots:futures", out).verdict == COMPLETE

    # When already caught up (slices_processed == 0), no zero_rows_collapsed alert fires.
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=retention.logger.name):
        out_noop = await retention._collapse_snapshots_impl(
            table="futures",
            mode="day_walk",
            slice_hours=1.0,
            time_budget_seconds=60.0,
        )
    assert out_noop["terminal"] == "complete"
    assert out_noop["alert_reason"] is None
    assert out_noop["slices_processed"] == 0
    assert out_noop["caught_up"] is True
    assert "collapse_snapshots_alert" not in caplog.text


def test_collapse_odds_daily_schedule_uses_day_walk_and_futures_stays_off():
    """#14164: nightly odds collapse runs day_walk (1h slices); futures stays off beat."""
    from app.utils.task_verdict import ENFORCED_TASKS

    entry = celery_app.conf.beat_schedule["collapse-odds-snapshots-daily"]
    assert entry["task"] == "app.tasks.collapse_snapshots"
    assert entry["kwargs"] == {"table": "odds", "mode": "day_walk", "slice_hours": 1.0}
    assert "collapse-futures-snapshots-daily" not in celery_app.conf.beat_schedule
    assert "collapse_snapshots:odds" in ENFORCED_TASKS
