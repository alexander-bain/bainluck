"""An unbound DNPL worker keeps preview work off the flush path."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.services.dnpl_authority import AuthorityStore
from app.tasks import live_blend_refresh
from app.tasks.live_blend_refresh import LiveBlendRefresher
from app.utils import blend_preview
from app.utils.dnpl_authority_registry import AuthorityLedgerRegistry
from app.utils.live_push import event_channel
from tests.test_blend_preview_ledger_tsp1_10090 import redis_kwargs  # noqa: F401
from tests.test_dnpl_authority_registry_10090 import proposal, read_wire
from tests.test_dnpl_redis_authority_10090 import initial, rig  # noqa: F401
from tests.test_preview_authority_stopped_backoff_14652 import _make_registry
from tests.test_single_event_commit_10090 import rig as refresher_rig


LOGGER = live_blend_refresh.__name__
SOURCES = frozenset({"kalshi", "polymarket"})


@pytest.mark.asyncio
async def test_unbound_preview_flushes_skip_redis_and_throttle_logs(
    monkeypatch, caplog
):
    reg = AuthorityLedgerRegistry(sources=SOURCES)
    worker = LiveBlendRefresher("kalshi", owns_preview_maintenance=False)
    now = [100.0]
    connection = SimpleNamespace(send_command=AsyncMock(), disconnect=AsyncMock())
    pool = SimpleNamespace(
        get_connection=AsyncMock(return_value=connection), release=AsyncMock()
    )
    client = Mock(return_value=SimpleNamespace(connection_pool=pool))
    prepare = AsyncMock()
    read = AsyncMock(side_effect=ValueError("authority still preparing"))
    monkeypatch.setattr(AuthorityStore, "read_for_producer", read)
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(live_blend_refresh, "_mono", lambda: now[0])
    monkeypatch.setattr(worker, "_client", client)
    caplog.set_level(logging.INFO, logger=LOGGER)

    assert await worker.claim_preview_display() is None
    for index in range(1_000):
        now[0] = 100.0 + index / 10
        await worker.refresh_pending()
        if index and index % 300 == 0:
            await worker._preview_maintenance_task
        assert await worker._preview_admission_read() is None
        assert await worker._prepare_ledger_previews([{"ledger_op": "settle"}]) == []
        await worker._publish_previews([], prepare_frames=prepare)
        assert read.await_count == 1 + index // 300
        assert pool.get_connection.await_count == read.await_count

    prepare.assert_not_awaited()
    connection.send_command.assert_not_awaited()
    assert read.await_count == 4
    assert worker.preview_stats["publish_errors"] == 0
    records = [record for record in caplog.records if record.name == LOGGER]
    assert len(records) == 2
    assert records[0].levelno == logging.WARNING
    assert "preview paused" in records[0].getMessage()
    assert "preview_unbound_skips=" in records[1].getMessage()
    assert all(record.exc_info is None for record in records)


@pytest.mark.asyncio
async def test_new_unbound_transition_warns_after_a_bound_read(monkeypatch, caplog):
    unbound = AuthorityLedgerRegistry(sources=SOURCES)
    bound = _make_registry()
    active = [unbound]
    worker = LiveBlendRefresher("kalshi", owns_preview_maintenance=False)
    ticket = AsyncMock(return_value=(19, []))
    monkeypatch.setattr(worker, "_client", Mock(side_effect=ConnectionError))
    monkeypatch.setattr(blend_preview, "registry", lambda: active[0])
    monkeypatch.setattr(live_blend_refresh, "_mono", lambda: 100.0)
    monkeypatch.setattr(worker, "_preview_ticket", ticket)
    caplog.set_level(logging.WARNING, logger=LOGGER)

    assert await worker._preview_admission_read() is None
    active[0] = bound
    assert await worker._preview_admission_read() == 19
    active[0] = unbound
    assert await worker._preview_admission_read() is None

    ticket.assert_awaited_once()
    assert len([record for record in caplog.records if record.name == LOGGER]) == 2


@pytest.mark.asyncio
async def test_preparing_worker_binds_and_publishes_on_the_next_retry(monkeypatch, rig):
    client, preparing = rig
    await initial(client, preparing)
    ready = replace(preparing, state="ready")
    control = [preparing]
    clock = [100.0]
    samples = []
    now = datetime.now(timezone.utc)

    async def read(_store):
        samples.append(clock[0])
        return control[0], now - timedelta(seconds=2)

    reg = AuthorityLedgerRegistry(sources=SOURCES)
    worker = LiveBlendRefresher("kalshi", owns_preview_maintenance=False)
    monkeypatch.setattr(AuthorityStore, "read_for_producer", read)
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(live_blend_refresh, "_mono", lambda: clock[0])
    monkeypatch.setattr(worker, "_client", lambda: client)

    assert await worker.claim_preview_display() is None
    assert await worker._preview_admission_read() is None
    assert samples == [100.0]

    control[0] = ready
    clock[0] = 129.9
    await worker.refresh_pending()
    assert await worker._preview_admission_read() is None
    assert reg.authority is None

    clock[0] = 130.0
    await worker.refresh_pending()
    await worker._preview_maintenance_task
    ticket = await worker._preview_admission_read()
    assert ticket is not None
    assert samples == [100.0, 130.0]
    assert reg.authority == ready
    async with client.pubsub() as listener:
        await listener.subscribe(event_channel(42))
        await listener.get_message(timeout=1)
        ops = await proposal(
            reg, client.execute_command, "kalshi", now=now, ticket=ticket
        )
        await worker._publish_previews(ops)
        receipt = await read_wire(listener)
    assert receipt is not None
    assert receipt.authority == ready
    assert worker.preview_stats["published"] == 1
    clock[0] = 160.0
    await worker.refresh_pending()
    assert await worker._preview_admission_read() is not None
    assert samples == [100.0, 130.0]


@pytest.mark.asyncio
async def test_slow_preview_bind_retry_does_not_hold_normal_publication(monkeypatch):
    x = refresher_rig(monkeypatch)
    reg = AuthorityLedgerRegistry(sources=SOURCES)
    clock = [100.0]
    started = asyncio.Event()

    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(live_blend_refresh, "_mono", lambda: clock[0])
    monkeypatch.setattr(x.r, "_client", Mock(side_effect=ConnectionError))
    assert await x.r.claim_preview_display() is None

    async def slow_claim(*, budget_s):
        started.set()
        await asyncio.Future()

    monkeypatch.setattr(x.r, "claim_preview_display", slow_claim)
    clock[0] = 130.0
    try:
        await asyncio.wait_for(x.r.refresh([1, 2, 3]), timeout=2)
        assert started.is_set()
        assert x.published == [1, 2, 3]
        assert not x.r._preview_maintenance_task.done()
    finally:
        await x.r._close_preview_maintenance()
    assert x.r._preview_maintenance_task.cancelled()
