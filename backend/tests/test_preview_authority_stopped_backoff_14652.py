"""#14652 — preview authority-stopped backoff, quiet summary logging, and PARTIAL verdict."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.services.dnpl_authority import Authority
from app.tasks import live_blend_refresh
from app.tasks.live_blend_refresh import LiveBlendRefresher
from app.utils import blend_preview
from app.utils.dnpl_authority_registry import AuthorityLedgerRegistry
from app.utils.preview_reservations import ReservationPolicy
from app.utils.task_verdict import PARTIAL, classify_summary


LOGGER = "app.tasks.live_blend_refresh"


def _make_authority() -> Authority:
    return Authority(
        3,
        1,
        uuid4(),
        uuid4(),
        "ready",
        "a" * 40,
        "b" * 40,
        ReservationPolicy().fingerprint,
    )


def _make_registry() -> AuthorityLedgerRegistry:
    return AuthorityLedgerRegistry(
        sources=frozenset({"kalshi", "polymarket"}),
        authority=_make_authority(),
        observed_after=datetime.now(timezone.utc) - timedelta(seconds=2),
    )


def _make_pooled_client(read_response):
    calls: list[tuple] = []

    async def send_command(*args, **kwargs):
        calls.append(args)

    connection = SimpleNamespace(
        send_command=send_command,
        read_response=AsyncMock(side_effect=read_response),
        disconnect=AsyncMock(),
    )
    pool = SimpleNamespace(
        get_connection=AsyncMock(return_value=connection),
        release=AsyncMock(),
    )
    return SimpleNamespace(connection_pool=pool), calls


@pytest.mark.asyncio
async def test_authority_halt_records_reason_and_backoff_throttles_without_tracebacks(
    monkeypatch, caplog
):
    caplog.set_level(logging.WARNING, logger=LOGGER)
    reg = _make_registry()
    now_s = [100.0]
    client_checkouts = 0

    async def fake_read():
        return ["identity_changed"]

    client, redis_calls = _make_pooled_client(fake_read)

    def checkout_client():
        nonlocal client_checkouts
        client_checkouts += 1
        return client

    worker = LiveBlendRefresher("kalshi")
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(live_blend_refresh, "_mono", lambda: now_s[0])
    monkeypatch.setattr(worker, "_client", checkout_client)

    assert await worker.claim_preview_display() is None
    assert reg.is_halted is True
    assert reg.halt_reason == "identity_changed"
    assert len(redis_calls) == 1
    assert client_checkouts == 1
    assert worker.preview_stats["authority_stopped"] == 1
    assert worker.preview_stats["publish_errors"] == 0
    assert worker.preview_authority_stopped is True
    assert worker.stats["preview_authority_stopped"] is True
    assert worker.stats["preview_authority_halt_reason"] == "identity_changed"

    first_warnings = [r for r in caplog.records if r.name == LOGGER]
    assert len(first_warnings) == 1
    assert "preview authority stopped" in first_warnings[0].getMessage()
    assert "identity_changed" in first_warnings[0].getMessage()
    assert first_warnings[0].exc_info is None

    await asyncio.sleep(0)
    caplog.clear()
    client_checkouts = 0
    redis_calls.clear()

    # Within the 60s throttle window, every preview caller backs off before
    # checking out Redis and emits zero logs or tracebacks.
    now_s[0] = 105.0
    assert await worker.claim_preview_display() is None
    assert await worker._preview_admission_read() is None
    assert await worker._prepare_ledger_previews([{"ledger_op": ("settle", 42)}]) == []
    await worker._publish_previews(
        [],
        prepare_frames=lambda: pytest.fail("prepare_frames ran while authority halted"),
    )
    worker._start_preview_maintenance()
    await worker._retire_preview_event(42, 10, None)

    assert client_checkouts == 0
    assert len(redis_calls) == 0
    assert caplog.records == []
    assert worker.preview_stats["publish_errors"] == 0
    assert worker.preview_stats["authority_stopped"] >= 5

    # Once 60s elapse, one rate-limited summary logs with suppressed count and no traceback.
    now_s[0] = 161.0
    await worker._publish_previews(
        [],
        prepare_frames=lambda: pytest.fail("prepare_frames ran while authority halted"),
    )
    summary_warnings = [r for r in caplog.records if r.name == LOGGER]
    assert len(summary_warnings) == 1
    msg = summary_warnings[0].getMessage()
    assert "preview authority still stopped" in msg
    assert "identity_changed" in msg
    assert "suppressed=" in msg
    assert summary_warnings[0].exc_info is None
    assert client_checkouts == 0


def test_task_verdict_surfaces_preview_authority_stopped_as_partial():
    verdict = classify_summary(
        {
            "terminal": "complete",
            "preview_authority_stopped": True,
            "preview_authority_halt_reason": "identity_changed",
        }
    )
    assert verdict.verdict == PARTIAL
    assert verdict.reason == "preview_authority_stopped:identity_changed"
    assert verdict.authoritative is True

    verdict_no_reason = classify_summary(
        {"terminal": "complete", "preview_authority_stopped": True}
    )
    assert verdict_no_reason.verdict == PARTIAL
    assert verdict_no_reason.reason == "preview_authority_stopped"
    assert verdict_no_reason.authoritative is True


@pytest.mark.asyncio
async def test_non_authority_stopped_errors_still_log_traceback(monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger=LOGGER)
    reg = _make_registry()

    async def failing_read():
        raise RuntimeError("redis_timeout")

    client, _ = _make_pooled_client(failing_read)
    worker = LiveBlendRefresher("kalshi")
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    await worker._publish_previews([["EVAL", "return 1", 0]])

    assert reg.is_halted is False
    assert worker.preview_stats["publish_errors"] == 1
    assert worker.preview_stats["authority_stopped"] == 0
    assert worker.preview_authority_stopped is False
    assert "preview_authority_stopped" not in worker.stats
    records = [r for r in caplog.records if r.name == LOGGER]
    assert len(records) == 1
    assert records[0].exc_info is not None


class _AsyncAndSyncMemoryHealthRedis:
    def __init__(self):
        self.kv: dict[str, str] = {}
        self.set_calls: list[tuple[str, str, int | None]] = []

    def ping(self):
        return True

    async def set(self, key: str, value: str, ex: int | None = None):
        self.kv[key] = value
        self.set_calls.append((key, value, ex))
        return True

    def mget(self, keys):
        return [self.kv.get(k) for k in keys]


class _FailingPingRedis:
    def ping(self):
        raise ConnectionError("redis://:s3cr3t-do-not-leak@example.com:6379/0")


@pytest.mark.asyncio
async def test_authority_halt_marker_throttled_and_surfaced_on_api_health(monkeypatch):
    import json
    from app.routes import health as health_route
    from app.services import database as db_mod
    from app.tasks import redis_state as redis_state_mod
    from app.utils.dnpl_authority_registry import PREVIEW_AUTHORITY_HEALTH_TTL_S

    class _Conn:
        async def execute(self, *_a, **_k):
            return None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

    monkeypatch.setattr(db_mod, "engine", SimpleNamespace(connect=lambda: _Conn()))

    mem_redis = _AsyncAndSyncMemoryHealthRedis()
    monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda: mem_redis)

    now_s = [100.0]
    monkeypatch.setattr(live_blend_refresh, "_mono", lambda: now_s[0])

    # Before any stop is reported, /api/health reports stop_reported=False with its window.
    resp_clear = await health_route.api_health_check()
    body_clear = json.loads(resp_clear.body)
    assert body_clear["status"] == "ok"
    pa_clear = body_clear["preview_authority"]
    assert pa_clear["stop_reported"] is False
    assert pa_clear["window_s"] == PREVIEW_AUTHORITY_HEALTH_TTL_S
    assert pa_clear["bound"] is False
    assert all(state["bound"] is False for state in pa_clear["sources"].values())

    reg = _make_registry()
    reg._halted = True
    reg._halt_reason = "identity_changed"
    worker = LiveBlendRefresher("kalshi")
    monkeypatch.setattr(worker, "_client", lambda: mem_redis)

    worker._note_preview_authority_stopped("claim", reg)
    assert worker._authority_marker_task is not None
    await worker._authority_marker_task
    assert len(mem_redis.set_calls) == 1
    key0, _, ttl0 = mem_redis.set_calls[0]
    assert key0.endswith(":kalshi")
    assert ttl0 == PREVIEW_AUTHORITY_HEALTH_TTL_S

    # Suppressed calls inside 60s do not write to Redis repeatedly.
    now_s[0] = 120.0
    worker._note_preview_authority_stopped("publish", reg)
    worker._note_preview_authority_stopped("settlement", reg)
    await asyncio.sleep(0)
    assert len(mem_redis.set_calls) == 1

    # Summary interval schedules a second async write.
    now_s[0] = 161.0
    worker._note_preview_authority_stopped("publish", reg)
    assert worker._authority_marker_task is not None
    await worker._authority_marker_task
    assert len(mem_redis.set_calls) == 2

    resp_halted = await health_route.api_health_check()
    body_halted = json.loads(resp_halted.body)
    assert body_halted["status"] == "ok"
    assert body_halted["db"] is True
    assert body_halted["redis"] is True
    pa = body_halted["preview_authority"]
    assert pa["stop_reported"] is True
    assert pa["window_s"] == PREVIEW_AUTHORITY_HEALTH_TTL_S
    assert pa["sources"]["kalshi"]["reason"] == "identity_changed"
    assert pa["sources"]["kalshi"]["reported_at"]

    # When Redis ping fails, preview_authority degrades cleanly to None without leaking URLs.
    monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda: _FailingPingRedis())
    resp_down = await health_route.api_health_check()
    body_down = json.loads(resp_down.body)
    assert body_down["redis"] is False
    assert body_down["preview_authority"] is None
    assert "s3cr3t-do-not-leak" not in resp_down.body.decode("utf-8")


@pytest.mark.asyncio
async def test_hanging_redis_marker_write_never_blocks_refresher_loop(monkeypatch):
    never_set = asyncio.Event()

    class _HangingAsyncRedis:
        async def set(self, key: str, value: str, ex: int | None = None):
            await never_set.wait()

    monkeypatch.setattr(live_blend_refresh, "PREVIEW_AUTHORITY_MARKER_TIMEOUT_S", 0.05)

    reg = _make_registry()
    reg._halted = True
    reg._halt_reason = "identity_changed"
    worker = LiveBlendRefresher("kalshi")
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: _HangingAsyncRedis())

    worker._note_preview_authority_stopped("claim", reg)
    assert worker._authority_marker_task is not None
    assert not worker._authority_marker_task.done()

    # Next batch continues without waiting on the hanging Redis set.
    await worker._publish_previews(
        [],
        prepare_frames=lambda: pytest.fail("prepare_frames ran while authority halted"),
    )
    assert not worker._authority_marker_task.done()

    await worker._authority_marker_task
    assert worker.preview_stats["authority_marker_errors"] == 1


@pytest.mark.asyncio
async def test_preview_authority_health_sanitizes_unexpected_reason_secrets(monkeypatch):
    import json
    from app.routes import health as health_route
    from app.services import database as db_mod
    from app.tasks import redis_state as redis_state_mod
    from app.utils.dnpl_authority_registry import (
        PREVIEW_AUTHORITY_HEALTH_TTL_S,
        build_preview_authority_stopped_marker,
    )

    class _Conn:
        async def execute(self, *_a, **_k):
            return None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

    monkeypatch.setattr(db_mod, "engine", SimpleNamespace(connect=lambda: _Conn()))
    mem_redis = _AsyncAndSyncMemoryHealthRedis()
    monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda: mem_redis)

    secret = "s3cr3t-unexpected-reason-value"
    built = build_preview_authority_stopped_marker("polymarket", secret)
    assert built is not None
    key, payload_json, ttl_s = built
    await mem_redis.set(key, payload_json, ex=ttl_s)

    resp = await health_route.api_health_check()
    raw = resp.body.decode("utf-8")
    assert secret not in raw
    body = json.loads(raw)
    assert body["preview_authority"]["stop_reported"] is True
    assert body["preview_authority"]["window_s"] == PREVIEW_AUTHORITY_HEALTH_TTL_S
    assert body["preview_authority"]["sources"]["polymarket"]["reason"] == "authority_stopped"
