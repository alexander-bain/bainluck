"""Unit tests for #14164: once-per-cycle ID walk, budget stop, chunked recovery, and loudness."""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest
from celery.exceptions import SoftTimeLimitExceeded

from app.tasks import retention
from app.utils import task_verdict


class _QueryCanceledError(Exception):
    sqlstate = "57014"


def test_collapse_snapshots_task_verdict_enforced():
    for table in ("odds", "winprob", "futures"):
        name = f"collapse_snapshots:{table}"
        assert name in task_verdict.ENFORCED_TASKS
        v_ok = task_verdict.verdict_for(name, {"terminal": "complete", "rows_deleted": 10})
        assert v_ok.authoritative is True
        assert v_ok.verdict == task_verdict.COMPLETE

        v_part = task_verdict.verdict_for(name, {"terminal": "partial", "rows_deleted": 5})
        assert v_part.authoritative is True
        assert v_part.verdict == task_verdict.PARTIAL

        v_fail = task_verdict.verdict_for(name, {"terminal": "failed", "rows_deleted": 0})
        assert v_fail.authoritative is True
        assert v_fail.verdict == task_verdict.FAILED


class _FakeRedis:
    def __init__(self):
        self.store: dict[str, str] = {}

    def get(self, key: str):
        return self.store.get(key)

    def set(self, key: str, value: str):
        self.store[key] = value
        return True


def _patch_id_walk_harness(
    monkeypatch,
    *,
    eligible_universe: list[int],
    collapse_fn,
    chunked_fn=None,
):
    from app.tasks import redis_state

    fake_redis = _FakeRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)

    @asynccontextmanager
    async def _session(**_kw):
        yield object()

    monkeypatch.setattr(retention, "get_task_session", _session)

    ordered_ids = sorted(eligible_universe)

    async def _select(_session, _cfg, _cutoff, after_id, batch_size, *, max_id=None):
        pool = [
            pid
            for pid in ordered_ids
            if pid > after_id and (max_id is None or pid <= max_id)
        ]
        page = pool[:batch_size]
        reached_end = len(pool) <= batch_size
        max_seen = max(page) if page else after_id
        return page, max_seen, reached_end

    monkeypatch.setattr(retention, "_select_id_batch", _select)
    monkeypatch.setattr(retention, "_collapse_partition_sql", collapse_fn)
    if chunked_fn is not None:
        monkeypatch.setattr(retention, "_collapse_partition_chunked", chunked_fn)
    return fake_redis


@pytest.mark.asyncio
async def test_id_walk_visits_each_of_200_outcomes_once_in_ten_passes(monkeypatch):
    visited: list[int] = []
    remaining_repeats = {pid: 382 for pid in range(1, 201)}

    async def _collapse(_session, _cfg, pid, _cutoff):
        visited.append(pid)
        deleted = remaining_repeats[pid]
        remaining_repeats[pid] = 0
        return deleted, 1

    fake_redis = _patch_id_walk_harness(
        monkeypatch,
        eligible_universe=list(range(1, 201)),
        collapse_fn=_collapse,
    )

    per_pass_deleted: list[int] = []
    for _ in range(10):
        out = await retention._collapse_snapshots_impl(table="futures", limit=20)
        assert out["terminal"] == "complete"
        assert out["alert_reason"] is None
        assert out["partitions_processed"] == 20
        per_pass_deleted.append(out["rows_deleted"])

    assert all(d > 0 for d in per_pass_deleted)
    assert visited == list(range(1, 201))
    assert json.loads(fake_redis.store[retention.FUTURES_CURSOR_KEY])["after_id"] == 0


@pytest.mark.asyncio
async def test_id_walk_respects_limit_3_of_10_eligible_outcomes(monkeypatch):
    visited: list[int] = []

    async def _collapse(_session, _cfg, pid, _cutoff):
        visited.append(pid)
        return 4, 1

    fake_redis = _patch_id_walk_harness(
        monkeypatch,
        eligible_universe=list(range(1, 11)),
        collapse_fn=_collapse,
    )

    out = await retention._collapse_snapshots_impl(table="futures", limit=3)
    assert out["terminal"] == "complete"
    assert out["partitions_processed"] == 3
    assert visited == [1, 2, 3]
    assert json.loads(fake_redis.store[retention.FUTURES_CURSOR_KEY])["after_id"] == 3


@pytest.mark.asyncio
async def test_id_walk_stops_on_clock_budget_not_count(monkeypatch):
    visited: list[int] = []
    clock = [1000.0]
    monkeypatch.setattr(retention.time, "monotonic", lambda: clock[0])

    async def _collapse(_session, _cfg, pid, _cutoff):
        visited.append(pid)
        clock[0] += 5.0
        return 10, 1

    fake_redis = _patch_id_walk_harness(
        monkeypatch,
        eligible_universe=list(range(1, 51)),
        collapse_fn=_collapse,
    )

    out = await retention._collapse_snapshots_impl(
        table="futures", limit=None, time_budget_seconds=12.0
    )
    assert out["terminal"] == "complete"
    assert out["stopped_on_budget"] is True
    assert out["partitions_processed"] == 3
    assert visited == [1, 2, 3]
    assert json.loads(fake_redis.store[retention.FUTURES_CURSOR_KEY])["after_id"] == 3

    # Second pass with remaining budget picks up at 4, never re-visiting 1..3.
    out_next = await retention._collapse_snapshots_impl(
        table="futures", limit=2, time_budget_seconds=60.0
    )
    assert out_next["partitions_processed"] == 2
    assert visited == [1, 2, 3, 4, 5]


@pytest.mark.asyncio
async def test_large_partition_timeout_chunks_and_queues_retry_when_unfinished(monkeypatch):
    calls: list[tuple[str, int]] = []
    clock = [100.0]
    monkeypatch.setattr(retention.time, "monotonic", lambda: clock[0])

    async def _collapse(_session, _cfg, pid, _cutoff):
        calls.append(("whole", pid))
        if pid == 2:
            raise _QueryCanceledError("statement timeout")
        return 5, 1

    chunk_done_flag = [False]

    async def _chunked(_cfg, pid, _cutoff, _deadline):
        calls.append(("chunked", pid))
        if chunk_done_flag[0]:
            return 250, 10, True
        # Timed out mid-chunk before deadline -> do NOT advance cursor past 2.
        return 100, 4, False

    fake_redis = _patch_id_walk_harness(
        monkeypatch,
        eligible_universe=[1, 2, 3],
        collapse_fn=_collapse,
        chunked_fn=_chunked,
    )

    out1 = await retention._collapse_snapshots_impl(
        table="futures", limit=10, time_budget_seconds=60.0
    )
    assert out1["stopped_on_budget"] is True
    assert out1["partitions_chunked"] == 1
    assert json.loads(fake_redis.store[retention.FUTURES_CURSOR_KEY])["after_id"] == 1

    # Next run resumes right at partition 2 and finishes it cleanly before 3.
    chunk_done_flag[0] = True
    out2 = await retention._collapse_snapshots_impl(
        table="futures", limit=10, time_budget_seconds=60.0
    )
    assert out2["terminal"] == "complete"
    assert out2["partitions_processed"] == 2
    assert out2["rows_deleted"] == 255
    assert ("chunked", 2) in calls
    assert json.loads(fake_redis.store[retention.FUTURES_CURSOR_KEY])["after_id"] == 0


@pytest.mark.asyncio
async def test_collapse_alerts_on_zero_rows_failures_and_soft_time_limit(
    monkeypatch, caplog
):
    async def _zero(_session, _cfg, _pid, _cutoff):
        return 0, 0

    _patch_id_walk_harness(monkeypatch, eligible_universe=[101], collapse_fn=_zero)
    caplog.set_level(logging.WARNING, logger=retention.__name__)

    out_zero = await retention._collapse_snapshots_impl(table="futures", limit=10)
    assert out_zero["terminal"] == "complete"
    assert out_zero["alert_reason"] == "zero_rows_collapsed"
    assert any("reason=zero_rows_collapsed" in r.message for r in caplog.records)

    # Partial failure -> queues failed partition into retry_ids and finishes retry next pass.
    remaining_odds = {10: 4, 11: 4}
    retried: list[int] = []

    async def _partial(_session, _cfg, pid, _cutoff):
        if pid == 11 and 11 not in retried:
            retried.append(11)
            raise RuntimeError("transient lock")
        deleted = remaining_odds[pid]
        remaining_odds[pid] = 0
        return deleted, (1 if deleted else 0)

    fake_redis = _patch_id_walk_harness(
        monkeypatch, eligible_universe=[10, 11], collapse_fn=_partial
    )
    caplog.clear()
    out_partial = await retention._collapse_snapshots_impl(table="odds", limit=10)
    assert out_partial["terminal"] == "partial"
    assert out_partial["alert_reason"] == "partial_failures"
    assert json.loads(fake_redis.store[retention.ODDS_RETRY_KEY]) == [11]

    # Retry pass drains 11 first without touching 10 again.
    out_retry = await retention._collapse_snapshots_impl(table="odds", limit=10)
    assert out_retry["terminal"] == "complete"
    assert out_retry["rows_deleted"] == 4
    assert json.loads(fake_redis.store[retention.ODDS_RETRY_KEY]) == []

    # Three consecutive failures -> stopped_on_failures + terminal=failed.
    async def _always_fail(_session, _cfg, _pid, _cutoff):
        raise RuntimeError("persistent error")

    _patch_id_walk_harness(
        monkeypatch, eligible_universe=[1, 2, 3], collapse_fn=_always_fail
    )
    caplog.clear()
    out_fail = await retention._collapse_snapshots_impl(table="futures", limit=10)
    assert out_fail["terminal"] == "failed"
    assert out_fail["stopped_on_failures"] is True
    assert out_fail["alert_reason"] == "stopped_on_failures"
    assert any("reason=stopped_on_failures" in r.message for r in caplog.records)

    # SoftTimeLimitExceeded logs alert and re-raises.
    async def _soft_timeout(_session, _cfg, _pid, _cutoff):
        raise SoftTimeLimitExceeded()

    _patch_id_walk_harness(
        monkeypatch, eligible_universe=[1, 2, 3], collapse_fn=_soft_timeout
    )
    caplog.clear()
    with pytest.raises(SoftTimeLimitExceeded):
        await retention._collapse_snapshots_impl(table="futures", limit=10)
    assert any("reason=soft_time_limit" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_invalidation_only_runs_for_event_partitioned_tables(monkeypatch):
    class _RowRes:
        rowcount = 2

    class _DummySession:
        async def execute(self, *_args, **_kwargs):
            return _RowRes()

        async def commit(self):
            return None

    async def _noop_bridge(*_args, **_kwargs):
        return None

    monkeypatch.setattr(retention, "_bridge_valid_until", _noop_bridge)
    inv_calls: list[list[int]] = []

    async def _fake_invalidate(_session, ids):
        inv_calls.append(list(ids))
        return len(inv_calls)

    from app.services import finished_event_history

    monkeypatch.setattr(
        finished_event_history, "invalidate_finished_event_history", _fake_invalidate
    )

    cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
    await retention._collapse_partition_sql(
        _DummySession(), retention._TABLE_CONFIG["futures"], 999, cutoff
    )
    assert inv_calls == [], "futures outcome_id must not invalidate event history"

    await retention._collapse_partition_sql(
        _DummySession(), retention._TABLE_CONFIG["odds"], 888, cutoff
    )
    assert inv_calls == [[888]]


def test_collapse_sql_keeps_earliest_captured_at_not_min_id():
    """#14164 Done when #8: out-of-order backfills must keep earliest (captured_at, id), never MIN(id)."""
    for table_key in ("futures", "odds"):
        cfg = retention._TABLE_CONFIG[table_key]
        for time_window in (False, True):
            update_sql, delete_sql = retention._build_collapse_update_and_delete_sql(
                cfg, time_window=time_window
            )
            for sql in (update_sql, delete_sql):
                assert "(ARRAY_AGG(id ORDER BY captured_at ASC, id ASC))[1] AS keeper_id" in sql
                assert "MIN(id)" not in sql


def test_futures_collapse_beat_is_off_until_14185():
    """Decision 68: futures folding stays off beat schedule until #14185 chart readers read valid_until."""
    from app.tasks import celery_app

    sched = celery_app.conf.beat_schedule
    assert "collapse-futures-snapshots-daily" not in sched, (
        "collapse-futures-snapshots-daily must stay off until #14185 is live"
    )
    assert "collapse-odds-snapshots-daily" in sched
    assert "collapse-winprob-snapshots-daily" in sched
