"""#14652 Call 534: per-event chunking on ledger preview publish/settle paths."""

from __future__ import annotations

import asyncio
from collections import defaultdict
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


def _ledger_op(event_id: int, kind: str = "propose") -> dict:
    return {"event_id": event_id, "ledger_op": kind, "source": "kalshi"}


def _nonledger_frame(event_id: int) -> dict:
    return {"event_id": event_id, "preview": {"kind": "blend", "epoch": 1}}


class _CountingLock(PriorityLock):
    def __init__(self) -> None:
        super().__init__()
        self.acquire_count = 0
        self.yield_timeouts = 0

    async def acquire(self, urgent: bool = False) -> bool:
        self.acquire_count += 1
        return await super().acquire(urgent=urgent)

    async def yield_to_urgent(self) -> bool:
        try:
            return await super().yield_to_urgent()
        except asyncio.CancelledError:
            self.yield_timeouts += 1
            raise


class _FakeLedgerRegistry(blend_preview.LedgerRegistry):
    def __init__(self, lock: PriorityLock, *, fenced_eids: set[int] | None = None) -> None:
        super().__init__(sources=("kalshi", "polymarket"))
        self.claim_lock = lock
        self.ledger = True
        self.epoch = 1
        self.authority = _make_authority()
        self.is_halted = False
        self.halt_reason = None
        self.claims = {"kalshi": "fake-claim"}
        self.fenced_eids = fenced_eids or set()
        self.retire_batch_sizes: list[int] = []

    def unclaimed(self, _source: str) -> bool:
        return False

    def withdrawn(self, _frame) -> bool:
        return False

    def sending(self, _frame) -> None:
        return None

    async def _mutate(self, item: dict, call, stats: dict, outcome=None) -> list[dict]:
        eid = item["event_id"]
        op = item.get("ledger_op", "propose")
        await call("EVAL", "fake-mutate", 1, str(eid), op)
        if eid in self.fenced_eids:
            if outcome is not None:
                outcome.append("fenced")
            self._refusal(stats, "fenced", op, "kalshi", eid)
            return []
        if outcome is not None:
            outcome.append("ok")
        return [{
            "event_id": eid,
            "source": "kalshi",
            "preview": {"kind": "settle" if op == "settle" else "blend"},
            "_ledger": {"gen": 1},
        }]

    async def _publish(self, frame: dict, call, channel, stats: dict, retries: int = 2, observe=None) -> None:
        eid = frame["event_id"]
        await call("EVAL", "fake-publish", 1, str(eid), "publish")
        stats["published"] = stats.get("published", 0) + 1

    async def prepare_retirements(self, items: list, call, stats: dict) -> list[dict]:
        self.retire_batch_sizes.append(len(items))
        await call("EVAL", "fake-retire", 1, "retire", str(len(items)))
        return []


def _make_pool(
    *,
    ordinary_reply_s: float = 0.01,
    urgent_reply_s: float = 0.01,
    committed_reply_s: float = 0.01,
    pool_max: int | None = None,
    first_holder_read: asyncio.Event | None = None,
):
    sem = asyncio.Semaphore(pool_max) if pool_max is not None else None
    state = {
        "active": 0,
        "disconnects": 0,
        "releases": 0,
        "sends": defaultdict(int),
        "acks": defaultdict(int),
        "op_counts": defaultdict(int),
    }

    async def get_connection(*_args, **_kwargs):
        if sem is not None:
            await sem.acquire()
        state["active"] += 1
        released = [False]
        owner = ["unknown"]

        async def send_command(*args):
            task = asyncio.current_task()
            cid = task.get_name() if task else "unknown"
            owner[0] = cid
            state["sends"][cid] += 1
            if len(args) >= 5:
                state["op_counts"][(args[3], args[4])] += 1

        async def read_response():
            cid = owner[0]
            if cid.startswith("committed_"):
                await asyncio.sleep(committed_reply_s)
                state["acks"][cid] += 1
                return 1
            if cid == "ord_batch" and first_holder_read is not None:
                first_holder_read.set()
            if cid.startswith("urgent_"):
                await asyncio.sleep(urgent_reply_s)
            else:
                await asyncio.sleep(ordinary_reply_s)
            state["acks"][cid] += 1
            return ["ok"]

        async def disconnect():
            state["disconnects"] += 1

        return SimpleNamespace(
            send_command=AsyncMock(side_effect=send_command),
            read_response=AsyncMock(side_effect=read_response),
            disconnect=AsyncMock(side_effect=disconnect),
            _released=released,
        )

    async def release(conn):
        state["releases"] += 1
        if not conn._released[0]:
            conn._released[0] = True
            state["active"] -= 1
            if sem is not None:
                sem.release()

    pool = SimpleNamespace(
        get_connection=AsyncMock(side_effect=get_connection),
        release=AsyncMock(side_effect=release),
    )
    return pool, state


@pytest.mark.asyncio
async def test_single_event_multi_item_ledger_batch_stays_in_one_lock_hold(monkeypatch):
    """A same-event multi-item ledger batch must not recurse infinitely or split the lock."""
    assert live_blend_refresh.LEDGER_PREVIEW_PUBLISH_CHUNK == 1
    assert live_blend_refresh.PREVIEW_PUBLISH_CHUNK == 8

    lock = _CountingLock()
    reg = _FakeLedgerRegistry(lock)
    pool, state = _make_pool(ordinary_reply_s=0.005)
    client = SimpleNamespace(connection_pool=pool)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    await worker._publish_previews([_ledger_op(99), _ledger_op(99), _ledger_op(99)])
    assert lock.acquire_count == 1
    assert worker.preview_stats["published"] == 3
    assert state["active"] == 0
    assert not lock.locked()

    lock.acquire_count = 0
    prepared = await worker._prepare_ledger_previews(
        [_ledger_op(99, "settle"), _ledger_op(99, "settle")]
    )
    assert lock.acquire_count == 1
    assert len(prepared) == 2
    assert state["active"] == 0
    assert not lock.locked()


@pytest.mark.asyncio
async def test_multi_event_ledger_batch_chunks_per_event_and_prevents_yield_starvation(monkeypatch):
    """Per-event ledger chunking stops urgent bursts from killing the batch and starving settle/queue."""
    lock = _CountingLock()
    reg = _FakeLedgerRegistry(lock)
    started = asyncio.Event()
    pool, state = _make_pool(
        ordinary_reply_s=0.04,
        urgent_reply_s=0.12,
        committed_reply_s=0.02,
        pool_max=2,
        first_holder_read=started,
    )
    client = SimpleNamespace(connection_pool=pool)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    committed_ok = 0

    async def committed():
        nonlocal committed_ok
        async with asyncio.timeout(1.0):
            conn = await pool.get_connection("cmd")
            try:
                await conn.send_command("PUBLISH", "live:committed", "1")
                await conn.read_response()
            finally:
                await pool.release(conn)
        committed_ok += 1

    t_ord = asyncio.create_task(
        worker._publish_previews([_ledger_op(10 + i) for i in range(4)]),
        name="ord_batch",
    )
    await started.wait()
    t_settle = asyncio.create_task(
        worker._prepare_ledger_previews([_ledger_op(50, "settle"), _ledger_op(51, "settle")]),
        name="led_settle",
    )
    t_ord2 = asyncio.create_task(
        worker._publish_previews([_ledger_op(60), _ledger_op(61)]),
        name="ord_batch_2",
    )
    t_urgents = []
    for i in range(3):
        await asyncio.sleep(0.010)
        t_urgents.append(
            asyncio.create_task(
                worker._publish_previews([_ledger_op(100 + i)], refused=lambda _e, _s: None),
                name=f"urgent_{i + 1}",
            )
        )
    t_commits = [asyncio.create_task(committed(), name=f"committed_{i}") for i in range(3)]

    await asyncio.gather(t_ord, t_settle, t_ord2, *t_urgents, *t_commits)

    assert committed_ok == 3
    assert lock.yield_timeouts == 0
    assert state["acks"]["ord_batch"] == 8
    assert state["acks"]["ord_batch_2"] == 4
    assert state["acks"]["led_settle"] == 2
    assert all(state["acks"][f"urgent_{i + 1}"] == 2 for i in range(3))
    assert all(count == 1 for count in state["op_counts"].values())
    assert worker._redis is client
    assert state["active"] == 0
    assert not lock.locked()


@pytest.mark.asyncio
async def test_nonledger_keeps_chunk_8_and_idle_retirement_stays_atomic(monkeypatch):
    """Non-ledger batches keep chunk 8; idle retirement batches remain a single locked pass."""
    lock = _CountingLock()
    nl_reg = SimpleNamespace(
        claim_lock=lock,
        ledger=False,
        epoch=1,
        authority=_make_authority(),
        is_halted=False,
        halt_reason=None,
        unclaimed=lambda _s: False,
        withdrawn=lambda _f: False,
        sending=lambda _f: None,
    )
    pool, state = _make_pool(ordinary_reply_s=0.005)
    pool.get_connection = AsyncMock(
        return_value=SimpleNamespace(
            send_command=AsyncMock(),
            read_response=AsyncMock(return_value=[8, 0, ""]),
            disconnect=AsyncMock(),
            _released=[False],
        )
    )
    client = SimpleNamespace(connection_pool=pool)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: nl_reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    await worker._publish_previews([_nonledger_frame(i) for i in range(8)])
    assert lock.acquire_count == 1
    assert worker.preview_stats["published"] == 8
    assert state["releases"] == 1

    # Idle retirement batch on ledger registry must stay atomic in one acquire.
    led_lock = _CountingLock()
    led_reg = _FakeLedgerRegistry(led_lock)
    led_pool, led_state = _make_pool(ordinary_reply_s=0.005)
    led_client = SimpleNamespace(connection_pool=led_pool)
    worker2 = LiveBlendRefresher("kalshi")
    worker2._redis = led_client
    monkeypatch.setattr(blend_preview, "registry", lambda: led_reg)
    monkeypatch.setattr(worker2, "_client", lambda: led_client)

    idle_items = [
        {"event_id": 1, "ledger_op": "retire_idle", "send_before": 9e12},
        {"event_id": 2, "ledger_op": "retire_idle", "send_before": 9e12},
        {"event_id": 3, "ledger_op": "retire_idle", "send_before": 9e12},
    ]
    await worker2._prepare_ledger_previews(idle_items)
    assert led_lock.acquire_count == 1
    assert led_reg.retire_batch_sizes == [3]
    assert led_state["active"] == 0
    assert not led_lock.locked()


@pytest.mark.asyncio
async def test_fencing_and_cancellation_stay_clean_across_ledger_chunks(monkeypatch):
    """Fenced events are refused without bypassing checks; mid-batch cancel frees lock and pool."""
    lock = _CountingLock()
    reg = _FakeLedgerRegistry(lock, fenced_eids={11})
    pool, state = _make_pool(ordinary_reply_s=0.005)
    client = SimpleNamespace(connection_pool=pool)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    await worker._publish_previews([_ledger_op(10), _ledger_op(11), _ledger_op(12)])
    assert worker.preview_stats["fenced"] == 1
    assert worker.preview_stats["published"] == 2
    assert lock.acquire_count == 3
    assert state["active"] == 0
    assert not lock.locked()

    slow_pool, slow_state = _make_pool(ordinary_reply_s=0.2)
    slow_client = SimpleNamespace(connection_pool=slow_pool)
    worker._redis = slow_client
    monkeypatch.setattr(worker, "_client", lambda: slow_client)
    task = asyncio.create_task(
        worker._publish_previews([_ledger_op(20), _ledger_op(21)]),
        name="cancel_batch",
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert slow_state["active"] == 0
    assert not lock.locked()


@pytest.mark.asyncio
async def test_same_pool_full_slots_urgent_and_settlement_proceed_after_first_event(monkeypatch):
    """Checker 7895083736 shape: releasing the socket after event 1 unblocks urgent and settlement."""
    lock = _CountingLock()
    reg = _FakeLedgerRegistry(lock)
    sem = asyncio.Semaphore(4)
    state = {"active": 0, "acks": defaultdict(int), "sends": defaultdict(int)}
    ord_started = asyncio.Event()

    async def get_connection(*_args, **_kwargs):
        await sem.acquire()
        state["active"] += 1
        released = [False]
        owner = ["unknown"]

        async def send_command(*_args):
            task = asyncio.current_task()
            owner[0] = task.get_name() if task else "unknown"
            state["sends"][owner[0]] += 1

        async def read_response():
            cid = owner[0]
            if cid.startswith("commit_a_"):
                await asyncio.sleep(0.45)
                state["acks"][cid] += 1
                return 1
            if cid == "commit_b":
                await asyncio.sleep(0.02)
                state["acks"][cid] += 1
                return 1
            if cid == "ord_a":
                ord_started.set()
                await asyncio.sleep(0.06 if state["acks"][cid] < 2 else 0.07)
            elif cid == "urgent_a":
                await asyncio.sleep(0.04)
            else:
                await asyncio.sleep(0.02)
            state["acks"][cid] += 1
            return ["ok"]

        return SimpleNamespace(
            send_command=AsyncMock(side_effect=send_command),
            read_response=AsyncMock(side_effect=read_response),
            disconnect=AsyncMock(),
            _released=released,
        )

    async def release(conn):
        if not conn._released[0]:
            conn._released[0] = True
            state["active"] -= 1
            sem.release()

    pool = SimpleNamespace(
        get_connection=AsyncMock(side_effect=get_connection),
        release=AsyncMock(side_effect=release),
    )
    client = SimpleNamespace(connection_pool=pool)
    worker_a = LiveBlendRefresher("kalshi")
    worker_b = LiveBlendRefresher("polymarket")
    worker_a._redis = client
    worker_b._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker_a, "_client", lambda: client)
    monkeypatch.setattr(worker_b, "_client", lambda: client)

    async def committed():
        async with asyncio.timeout(1.0):
            conn = await pool.get_connection("cmd")
            try:
                await conn.send_command("PUBLISH", "live:committed", "1")
                await conn.read_response()
            finally:
                await pool.release(conn)

    t_ord = asyncio.create_task(
        worker_a._publish_previews([_ledger_op(1), _ledger_op(2)]),
        name="ord_a",
    )
    await ord_started.wait()
    # Occupy the remaining 3 of 4 pool slots with slow committed sends.
    t_commits = [asyncio.create_task(committed(), name=f"commit_a_{i}") for i in range(3)]
    await asyncio.sleep(0.015)
    t_urgent = asyncio.create_task(
        worker_a._publish_previews([_ledger_op(3)], refused=lambda _e, _s: None),
        name="urgent_a",
    )
    await asyncio.sleep(0.010)
    t_settle_b = asyncio.create_task(
        worker_b._prepare_ledger_previews([_ledger_op(4, "settle")]),
        name="settle_b",
    )
    t_commit_b = asyncio.create_task(committed(), name="commit_b")

    await asyncio.gather(t_ord, t_urgent, t_settle_b, t_commit_b, *t_commits)

    assert all(state["acks"][f"commit_a_{i}"] == 1 for i in range(3))
    assert state["acks"]["commit_b"] == 1
    assert state["acks"]["urgent_a"] == 2
    assert state["acks"]["settle_b"] == 1
    assert state["acks"]["ord_a"] == 4
    assert lock.yield_timeouts == 0
    assert state["active"] == 0
    assert not lock.locked()
