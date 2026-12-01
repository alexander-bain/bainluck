"""Unit tests for #14164: heartbeat helper, retention loudness, and task_verdict integration."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest
from celery.exceptions import SoftTimeLimitExceeded

from app.tasks import retention
from app.utils import heartbeat, task_verdict


class _FakeResponse:
    def __init__(self, status: int = 200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_ping_heartbeat_noop_when_unset(monkeypatch):
    monkeypatch.delenv("HEARTBEAT_URL_TEST_UNSET", raising=False)
    called = False

    def _fail(*_args, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("urlopen must not run when env var is unset")

    monkeypatch.setattr(heartbeat.urllib.request, "urlopen", _fail)
    assert heartbeat.ping_heartbeat("HEARTBEAT_URL_TEST_UNSET") is False
    assert called is False


def test_ping_heartbeat_rejects_bad_scheme(monkeypatch):
    monkeypatch.setenv("HEARTBEAT_URL_TEST_SCHEME", "file:///etc/passwd")
    assert heartbeat.ping_heartbeat("HEARTBEAT_URL_TEST_SCHEME") is False


def test_ping_heartbeat_calls_url_and_swallows_errors(monkeypatch):
    seen: list[str] = []

    def _ok(req, timeout=0):
        seen.append(req.full_url)
        assert timeout == 3.5
        return _FakeResponse(status=204)

    monkeypatch.delenv("HEARTBEAT_URL_PRIMARY", raising=False)
    monkeypatch.setenv("HEARTBEAT_URL_FALLBACK", "https://uptime.example.com/hb/1")
    monkeypatch.setattr(heartbeat.urllib.request, "urlopen", _ok)
    assert (
        heartbeat.ping_heartbeat(
            "HEARTBEAT_URL_PRIMARY",
            fallback_env_var="HEARTBEAT_URL_FALLBACK",
            timeout_s=3.5,
        )
        is True
    )
    assert seen == ["https://uptime.example.com/hb/1"]

    def _boom(_req, timeout=0):
        raise OSError("network unreachable")

    monkeypatch.setattr(heartbeat.urllib.request, "urlopen", _boom)
    assert heartbeat.ping_heartbeat("HEARTBEAT_URL_FALLBACK") is False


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


def _patch_progress_harness(
    monkeypatch,
    *,
    selected: list[tuple[int, datetime]],
    collapse_fn,
):
    from app.tasks import redis_state

    fake_redis = _FakeRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)

    @asynccontextmanager
    async def _session(**_kw):
        yield object()

    monkeypatch.setattr(retention, "get_task_session", _session)

    async def _select(_session, _cfg, _cutoff, _ts, _id, _limit, **_kw):
        return list(selected), False, None

    monkeypatch.setattr(retention, "_select_sliced_partitions", _select)
    monkeypatch.setattr(retention, "_collapse_partition_sql", collapse_fn)

    hb_calls: list[tuple[str, str | None]] = []

    async def _hb(env_var: str, *, fallback_env_var: str | None = None, **_kw):
        hb_calls.append((env_var, fallback_env_var))
        return True

    from app.utils import heartbeat as hb_mod

    monkeypatch.setattr(hb_mod, "ping_heartbeat_async", _hb)
    return fake_redis, hb_calls


@pytest.mark.asyncio
async def test_collapse_alerts_on_zero_rows_and_checks_in_on_complete(monkeypatch, caplog):
    t1 = datetime.now(timezone.utc) - timedelta(hours=72)

    async def _zero(_session, _cfg, _pid, _cutoff):
        return 0, 0

    _, hb_calls = _patch_progress_harness(
        monkeypatch, selected=[(101, t1)], collapse_fn=_zero
    )
    caplog.set_level(logging.WARNING, logger=retention.__name__)

    out = await retention._collapse_snapshots_impl(table="futures", limit=10)
    assert out["terminal"] == "complete"
    assert out["alert_reason"] == "zero_rows_collapsed"
    assert any(
        "collapse_snapshots_alert" in r.message
        and "table=futures" in r.message
        and "reason=zero_rows_collapsed" in r.message
        for r in caplog.records
    )
    assert hb_calls == [
        ("HEARTBEAT_URL_COLLAPSE_SNAPSHOTS_FUTURES", "HEARTBEAT_URL_COLLAPSE_SNAPSHOTS")
    ]


@pytest.mark.asyncio
async def test_collapse_partial_and_failed_do_not_check_in_and_emit_alert(
    monkeypatch, caplog
):
    now = datetime.now(timezone.utc)
    selected = [(10, now - timedelta(hours=80)), (11, now - timedelta(hours=79))]

    # Partial failure (1 succeeds, 1 raises) -> terminal=partial, NO heartbeat.
    async def _partial(_session, _cfg, pid, _cutoff):
        if pid == 11:
            raise RuntimeError("boom")
        return 4, 1

    fake_redis, hb_calls = _patch_progress_harness(
        monkeypatch, selected=selected, collapse_fn=_partial
    )
    caplog.set_level(logging.WARNING, logger=retention.__name__)

    out_partial = await retention._collapse_snapshots_impl(table="odds", limit=10)
    assert out_partial["terminal"] == "partial"
    assert out_partial["alert_reason"] == "partial_failures"
    assert out_partial["partitions_failed"] == 1
    assert out_partial["watermark"]["event_id"] == 10
    assert hb_calls == []
    assert any(
        "collapse_snapshots_alert" in r.message and "reason=partial_failures" in r.message
        for r in caplog.records
    )
    assert retention.ODDS_WATERMARK_KEY in fake_redis.store


@pytest.mark.asyncio
async def test_collapse_stopped_on_failures_and_soft_time_limit_do_not_check_in(
    monkeypatch, caplog
):
    now = datetime.now(timezone.utc)
    selected = [
        (1, now - timedelta(hours=90)),
        (2, now - timedelta(hours=89)),
        (3, now - timedelta(hours=88)),
    ]

    async def _always_fail(_session, _cfg, _pid, _cutoff):
        raise RuntimeError("persistent error")

    _, hb_calls = _patch_progress_harness(
        monkeypatch, selected=selected, collapse_fn=_always_fail
    )
    caplog.set_level(logging.WARNING, logger=retention.__name__)

    out_fail = await retention._collapse_snapshots_impl(table="futures", limit=10)
    assert out_fail["terminal"] == "failed"
    assert out_fail["stopped_on_failures"] is True
    assert out_fail["alert_reason"] == "stopped_on_failures"
    assert hb_calls == []
    assert any("reason=stopped_on_failures" in r.message for r in caplog.records)

    async def _soft_timeout(_session, _cfg, _pid, _cutoff):
        raise SoftTimeLimitExceeded()

    _, hb_calls_2 = _patch_progress_harness(
        monkeypatch, selected=selected, collapse_fn=_soft_timeout
    )
    caplog.clear()
    with pytest.raises(SoftTimeLimitExceeded):
        await retention._collapse_snapshots_impl(table="futures", limit=10)
    assert hb_calls_2 == []
    assert any("reason=soft_time_limit" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_invalidation_only_runs_for_event_partitioned_tables(monkeypatch):
    class _ScalarRes:
        def scalar_one(self):
            return 0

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


def test_ping_heartbeat_never_logs_address_on_error(monkeypatch, caplog):
    import logging
    from app.utils import heartbeat as hb_mod

    secret_token = "secret-retention-token"
    secret_url = f"https://uptime.betterstack.com/api/v1/heartbeat/{secret_token}"
    monkeypatch.setenv("HEARTBEAT_URL_RETENTION_SECRET", secret_url)
    monkeypatch.setattr(
        hb_mod.urllib.request,
        "urlopen",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError(f"failed {secret_url}")),
    )
    with caplog.at_level(logging.WARNING):
        assert hb_mod.ping_heartbeat("HEARTBEAT_URL_RETENTION_SECRET") is False
    assert secret_token not in caplog.text
    assert secret_url not in caplog.text
    assert "RuntimeError" in caplog.text
