"""#14652 — preview authority-stopped backoff, quiet summary logging, and PARTIAL verdict."""

from __future__ import annotations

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
