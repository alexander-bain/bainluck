"""#14652 / #14929: `_publish_previews` splits lock-wait and Redis publish budgets."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.services.dnpl_authority import Authority
from app.tasks import live_blend_refresh
from app.tasks.live_blend_refresh import LiveBlendRefresher
from app.utils import blend_preview
from app.utils.preview_reservations import ReservationPolicy
from app.utils.priority_lock import PriorityLock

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


def _sample_frame(event_id: int = 1) -> dict:
    return {
        "event_id": event_id,
        "preview": {"kind": "blend", "epoch": 1},
    }


def _make_registry(lock: PriorityLock) -> SimpleNamespace:
    return SimpleNamespace(
        claim_lock=lock,
        ledger=False,
        epoch=1,
        authority=_make_authority(),
        is_halted=False,
        halt_reason=None,
        unclaimed=lambda _source: False,
        withdrawn=lambda _frame: False,
        sending=lambda _frame: None,
    )


def _make_client(read_response) -> tuple[SimpleNamespace, SimpleNamespace]:
    connection = SimpleNamespace(
        send_command=AsyncMock(),
        read_response=AsyncMock(side_effect=read_response),
        disconnect=AsyncMock(),
    )
    pool = SimpleNamespace(
        get_connection=AsyncMock(return_value=connection),
        release=AsyncMock(),
    )
    return SimpleNamespace(connection_pool=pool), connection


@pytest.mark.asyncio
async def test_lock_wait_plus_publish_under_split_budgets_succeeds(monkeypatch):
    """Combined time > lock-wait budget succeeds when each phase fits its own budget."""
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_LOCK_WAIT_S", 0.2)
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_EXEC_TIMEOUT_S", 0.2)

    lock = PriorityLock()
    await lock.acquire()
    reg = _make_registry(lock)

    async def delayed_read():
        await asyncio.sleep(0.14)
        return [1, 0, ""]

    client, connection = _make_client(delayed_read)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    async def release_lock_soon():
        await asyncio.sleep(0.12)
        lock.release()

    releaser = asyncio.create_task(release_lock_soon())
    try:
        await worker._publish_previews([_sample_frame()])
    finally:
        await releaser

    assert worker.preview_stats["published"] == 1
    assert worker.preview_stats["publish_errors"] == 0
    assert worker._redis is client
    assert not lock.locked()
    connection.disconnect.assert_not_called()


@pytest.mark.asyncio
async def test_lock_wait_timeout_keeps_redis_client_and_logs_lock_wait_phase(
    monkeypatch, caplog
):
    """Timing out waiting on claim_lock must not clear `_redis` or touch the pool."""
    caplog.set_level(logging.WARNING, logger=LOGGER)
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_LOCK_WAIT_S", 0.1)
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_EXEC_TIMEOUT_S", 0.1)

    lock = PriorityLock()
    await lock.acquire()
    reg = _make_registry(lock)
    client, connection = _make_client(lambda: [1, 0, ""])
    client_calls = 0

    def _checkout_client():
        nonlocal client_calls
        client_calls += 1
        return client

    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", _checkout_client)

    try:
        await worker._publish_previews([_sample_frame()])
    finally:
        lock.release()

    assert worker.preview_stats["publish_errors"] == 1
    assert worker._redis is client
    assert client_calls == 0
    client.connection_pool.get_connection.assert_not_called()
    connection.disconnect.assert_not_called()
    assert any(
        "phase=lock_wait" in rec.message and "exc=TimeoutError" in rec.message
        for rec in caplog.records
    )


@pytest.mark.asyncio
async def test_publish_timeout_disconnects_redis_releases_lock_and_logs_publish_phase(
    monkeypatch, caplog
):
    """Timing out inside Redis publish disconnects `_redis`, frees the lock, and logs `phase=publish`."""
    caplog.set_level(logging.WARNING, logger=LOGGER)
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_LOCK_WAIT_S", 0.2)
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_EXEC_TIMEOUT_S", 0.1)

    lock = PriorityLock()
    reg = _make_registry(lock)

    async def stalled_read():
        await asyncio.sleep(0.5)
        return [1, 0, ""]

    client, connection = _make_client(stalled_read)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    await worker._publish_previews([_sample_frame()])

    assert worker.preview_stats["publish_errors"] == 1
    assert worker._redis is None
    assert not lock.locked()
    connection.disconnect.assert_awaited_once()
    client.connection_pool.release.assert_awaited_once_with(connection)
    assert any(
        "phase=publish" in rec.message and "exc=TimeoutError" in rec.message
        for rec in caplog.records
    )
