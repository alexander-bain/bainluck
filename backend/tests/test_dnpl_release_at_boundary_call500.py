"""#14652 (Call 500 / Call 512 / Call 516): release-at-boundary with pure _reentry FIFO.

Ordinary multi-event ledger batches release their clean Redis socket and
``claim_lock`` at settled whole-event boundaries whenever an urgent receipt
preview is waiting, pause (do not reset) their execution budget, and resume via
``PriorityLock.reentry()`` (priority: ``_urgent`` -> ``_reentry`` -> ``_waiters``,
FIFO inside each queue) with no duration prediction heuristic.

Covers:
1. Two ordinary events + three urgent arrivals + ordinary waiter + committed
   send on a 1-socket ``BlockingConnectionPool``.
2. Checker 1-slot Cases 1 & 2 (#14652#issuecomment-7880784332): documents the
   exact non-clairvoyant tradeoff under pure ``_reentry`` FIFO (interrupted
   batch resumes ahead of ``D``; ``D`` times out cleanly at ``lock_wait`` with
   zero disconnects/replays while all urgent previews and batch events finish).
3. Checker 2-slot regressions (#16285#issuecomment-7888087834 and
   #16285#issuecomment-7888290403): ``B=710ms``, ``B=780ms``,
   ``A1=100/A2=25``, and ``A1=190/A2=25``.
4. Coordinator urgent cross-feed (both feed orders), 50/50 settlement, and
   reversed 280/50 settlement (#16285#issuecomment-7888272129, both orders).
5. Whole-event atomicity, paused-not-reset execution budget, authority stop
   after yield, 9-event cancellation with disconnect ``OSError``,
   ``_prepare_ledger_previews`` separated budgets + atomic ``idle`` batch, and
   both ``kalshi`` and ``polymarket``.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import redis.asyncio as aioredis

from app.services.dnpl_authority import Authority
from app.tasks import live_blend_refresh
from app.tasks.live_blend_refresh import LiveBlendRefresher, _group_by_event
from app.utils import blend_preview
from app.utils.preview_reservations import ReservationPolicy
from app.utils.priority_lock import PriorityLock

LOGGER = "app.tasks.live_blend_refresh"


class _FakePoolConn:
    def __init__(self, handler, stats: dict):
        self._handler = handler
        self._stats = stats
        self._pending = None
        self.is_connected = True

    def should_reconnect(self) -> bool:
        return False

    async def connect_check_health(self, *args, **kwargs):
        return None

    async def can_read(self, timeout: float = 0.0) -> bool:
        return False

    async def can_read_destructive(self) -> bool:
        return False

    async def re_auth(self):
        return None

    def register_connect_callback(self, callback):
        return None

    async def connect(self):
        self.is_connected = True

    async def send_command(self, *args):
        self._stats["sends"] += 1
        self._pending = args

    async def read_response(self):
        return await self._handler(self._pending)

    async def disconnect(self):
        self.is_connected = False
        self._stats["disconnects"] += 1


def _make_pool(handler, stats: dict, max_connections: int = 1):
    pool = aioredis.BlockingConnectionPool(max_connections=max_connections, timeout=1.0)
    pool.make_connection = lambda: _FakePoolConn(handler, stats)
    return pool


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


def _make_registry(lock: PriorityLock, execute_fn, *, prepare_fn=None, ledger=True, halted=False):
    ns = SimpleNamespace(
        claim_lock=lock,
        ledger=ledger,
        epoch=1,
        authority=_make_authority(),
        is_halted=halted,
        halt_reason="stopped" if halted else None,
        unclaimed=lambda _source: False,
        withdrawn=lambda _frame: False,
        sending=lambda _frame: None,
        execute=execute_fn,
    )
    if prepare_fn is not None:
        ns.prepare = prepare_fn
        ns.prepare_retirements = prepare_fn
    return ns


def _frame(event_id: int) -> dict:
    return {"event_id": event_id, "preview": {"kind": "blend", "epoch": 1}}


def test_group_by_event_preserves_single_group_identity_and_splits_boundaries():
    single = [_frame(1), _frame(1)]
    grouped_single = _group_by_event(single)
    assert len(grouped_single) == 1
    assert grouped_single[0] is single

    multi = [_frame(1), _frame(1), _frame(2), _frame(1)]
    grouped_multi = _group_by_event(multi)
    assert [[f["event_id"] for f in g] for g in grouped_multi] == [[1, 1], [2], [1]]
    assert _group_by_event([]) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
async def test_release_at_boundary_serves_urgents_ordinary_and_committed_without_holding_socket(
    monkeypatch, source
):
    """Two ordinary events + 3 urgents + ordinary waiter + committed send on 1-socket pool."""
    stats = {"sends": 0, "disconnects": 0, "releases": 0, "order": [], "committed_ok": 0, "in_use_at_yield": None}
    lock = PriorityLock()
    a1_started = asyncio.Event()

    async def handler(args):
        if args and args[0] == "COMMITTED":
            await asyncio.sleep(0.01)
            stats["committed_ok"] += 1
            return 1
        return [1, 0, ""]

    pool = _make_pool(handler, stats, max_connections=1)
    orig_release = pool.release

    async def tracked_release(conn):
        stats["releases"] += 1
        await orig_release(conn)

    pool.release = tracked_release
    client = SimpleNamespace(connection_pool=pool)

    durations = {101: 0.12, 102: 0.10, 201: 0.15, 202: 0.15, 203: 0.15, 301: 0.03}

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        stats["order"].append(ev)
        if ev == 101:
            a1_started.set()
        elif ev == 201:
            # Verify the previous holder returned its socket before urgent acquired the lock.
            stats["in_use_at_yield"] = len(pool._in_use_connections)
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + len(frames)

    reg = _make_registry(lock, execute_fn)
    worker = LiveBlendRefresher(source)
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    async def prep(ev):
        async def _p():
            return [_frame(ev)]
        return _p

    t_a = asyncio.create_task(worker._publish_previews([_frame(101), _frame(102)]))
    await asyncio.wait_for(a1_started.wait(), timeout=2.0)
    t_b = asyncio.create_task(worker._publish_previews([], prepare_frames=await prep(201), refused=lambda *_: None))
    t_c = asyncio.create_task(worker._publish_previews([], prepare_frames=await prep(202), refused=lambda *_: None))
    await asyncio.sleep(0.03)
    t_d = asyncio.create_task(worker._publish_previews([_frame(301)]))
    await asyncio.sleep(0.06)
    t_e = asyncio.create_task(worker._publish_previews([], prepare_frames=await prep(203), refused=lambda *_: None))

    async def run_committed():
        await asyncio.sleep(0.14)
        conn = await pool.get_connection()
        try:
            await conn.send_command("COMMITTED")
            await conn.read_response()
        finally:
            await pool.release(conn)

    t_commit = asyncio.create_task(run_committed())
    await asyncio.gather(t_a, t_b, t_c, t_d, t_e, t_commit)

    assert worker.preview_stats["published"] == 6
    assert worker.preview_stats["publish_errors"] == 0
    assert stats["committed_ok"] == 1
    assert stats["disconnects"] == 0
    assert stats["sends"] == 7  # 6 previews + 1 committed
    assert stats["in_use_at_yield"] == 1  # only urgent's own borrowed socket
    assert reg.yielded_claims >= 1
    assert stats["order"][0] == 101
    assert stats["order"].index(201) < stats["order"].index(102)
    assert stats["order"].index(202) < stats["order"].index(102)
    assert stats["order"].index(203) < stats["order"].index(102)
    assert worker._redis is client
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
async def test_checker_1slot_case_1_pure_reentry_keeps_batch_and_exposes_lost_d(monkeypatch):
    """Call 516 (#14652#issuecomment-7880784332): pure _reentry resumes A2 ahead of D.

    Keep the lost ordinary waiter ``D`` explicit: A1, B, C, A2, F finish with
    zero disconnects or replays; D hits a clean lock-wait timeout.
    """
    stats = {"sends": 0, "disconnects": 0, "order": []}
    lock = PriorityLock()

    async def handler(args):
        return [1, 0, ""]

    pool = _make_pool(handler, stats, max_connections=1)
    client = SimpleNamespace(connection_pool=pool)
    durations = {101: 0.210, 102: 0.280, 201: 0.300, 202: 0.300, 301: 0.030, 401: 0.001}
    names = {101: "A1", 102: "A2", 201: "B", 202: "C", 301: "D", 401: "F"}

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        stats["order"].append(names[ev])
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    async def prep(ev):
        async def _p():
            return [_frame(ev)]
        return _p

    t_a = asyncio.create_task(worker._publish_previews([_frame(101), _frame(102)]))
    await asyncio.sleep(0.005)
    t_b = asyncio.create_task(worker._publish_previews([], prepare_frames=await prep(201), refused=lambda *_: None))
    t_c = asyncio.create_task(worker._publish_previews([], prepare_frames=await prep(202), refused=lambda *_: None))
    await asyncio.sleep(0.055)
    t_d = asyncio.create_task(worker._publish_previews([_frame(301)]))
    await asyncio.sleep(0.157)
    t_f = asyncio.create_task(worker._publish_previews([_frame(401)]))
    await asyncio.gather(t_a, t_b, t_c, t_d, t_f)

    assert stats["order"] == ["A1", "B", "C", "A2", "F"]
    assert worker.preview_stats["published"] == 5
    assert worker.preview_stats["publish_errors"] == 1  # ordinary D timed out at lock_wait
    assert stats["sends"] == 5
    assert stats["disconnects"] == 0
    assert worker._redis is client
    assert not lock.locked()


@pytest.mark.asyncio
async def test_checker_1slot_case_2_pure_reentry_keeps_all_groups_and_urgents(monkeypatch):
    """Call 516 (#14652#issuecomment-7880784332): A1, U1, A2, U2, A3 finish; D1 & D2 miss cleanly."""
    stats = {"sends": 0, "disconnects": 0, "order": []}
    lock = PriorityLock()

    async def handler(args):
        return [1, 0, ""]

    pool = _make_pool(handler, stats, max_connections=1)
    client = SimpleNamespace(connection_pool=pool)
    durations = {101: 0.210, 102: 0.210, 103: 0.210, 201: 0.700, 202: 0.700, 301: 0.030, 302: 0.030}
    names = {101: "A1", 102: "A2", 103: "A3", 201: "U1", 202: "U2", 301: "D1", 302: "D2"}
    extra_tasks: list[asyncio.Task] = []
    worker = LiveBlendRefresher("kalshi")

    async def prep(ev):
        async def _p():
            return [_frame(ev)]
        return _p

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        stats["order"].append(names[ev])
        if ev == 102:
            extra_tasks.append(asyncio.create_task(
                worker._publish_previews([], prepare_frames=await prep(202), refused=lambda *_: None)
            ))
            extra_tasks.append(asyncio.create_task(
                worker._publish_previews([_frame(302)])
            ))
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn)
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    t_a = asyncio.create_task(worker._publish_previews([_frame(101), _frame(102), _frame(103)]))
    await asyncio.sleep(0.005)
    t_u1 = asyncio.create_task(worker._publish_previews([], prepare_frames=await prep(201), refused=lambda *_: None))
    t_d1 = asyncio.create_task(worker._publish_previews([_frame(301)]))
    await asyncio.gather(t_a, t_u1, t_d1)
    await asyncio.gather(*extra_tasks)

    assert stats["order"] == ["A1", "U1", "A2", "U2", "A3"]
    assert worker.preview_stats["published"] == 5
    assert worker.preview_stats["publish_errors"] == 2  # D1 & D2 timed out cleanly at lock_wait
    assert stats["sends"] == 5
    assert stats["disconnects"] == 0
    assert worker._redis is client
    assert not lock.locked()


@pytest.mark.asyncio
async def test_multi_frame_event_is_never_split_when_urgent_arrives(monkeypatch):
    stats = {"sends": 0, "disconnects": 0, "groups_seen": []}
    lock = PriorityLock()

    async def handler(args):
        return [1, 0, ""]

    pool = _make_pool(handler, stats, max_connections=1)
    client = SimpleNamespace(connection_pool=pool)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        stats["groups_seen"].append([f["event_id"] for f in frames])
        await asyncio.sleep(0.02)
        await call("EXEC", frames[0]["event_id"])
        pstats["published"] = pstats.get("published", 0) + len(frames)

    reg = _make_registry(lock, execute_fn)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    async def prep_urgent():
        return [_frame(999)]

    t_batch = asyncio.create_task(worker._publish_previews([_frame(1), _frame(1), _frame(2)]))
    await asyncio.sleep(0.005)
    t_urg = asyncio.create_task(worker._publish_previews([], prepare_frames=prep_urgent, refused=lambda *_: None))
    await asyncio.gather(t_batch, t_urg)

    assert stats["groups_seen"] == [[1, 1], [999], [2]]
    assert worker.preview_stats["published"] == 4
    assert worker.preview_stats["publish_errors"] == 0


@pytest.mark.asyncio
async def test_execution_budget_pauses_during_wait_and_is_not_reset(monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger=LOGGER)
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_LOCK_WAIT_S", 1.0)
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_EXEC_TIMEOUT_S", 0.20)

    stats = {"sends": 0, "disconnects": 0}
    lock = PriorityLock()

    async def handler(args):
        return [1, 0, ""]

    pool = _make_pool(handler, stats, max_connections=1)
    client = SimpleNamespace(connection_pool=pool)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        if ev == 1:
            await asyncio.sleep(0.14)
        elif ev == 2:
            await asyncio.sleep(0.12)  # 0.14 + 0.12 = 0.26 > 0.20 exec budget
        else:
            await asyncio.sleep(0.05)
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    async def prep_urgent():
        return [_frame(99)]

    t_batch = asyncio.create_task(worker._publish_previews([_frame(1), _frame(2)]))
    await asyncio.sleep(0.02)
    t_urg = asyncio.create_task(worker._publish_previews([], prepare_frames=prep_urgent, refused=lambda *_: None))
    await asyncio.gather(t_batch, t_urg)

    assert worker.preview_stats["publish_errors"] == 1
    assert stats["disconnects"] == 1
    assert worker._redis is None
    assert not lock.locked()
    assert any("phase=publish" in rec.message and "exc=TimeoutError" in rec.message for rec in caplog.records)


@pytest.mark.asyncio
async def test_cancellation_during_uncertain_reply_cleans_socket_and_never_replays(monkeypatch):
    stats = {"sends": 0, "disconnects": 0}
    lock = PriorityLock()
    in_read = asyncio.Event()

    async def handler(args):
        in_read.set()
        await asyncio.sleep(5.0)
        return [1, 0, ""]

    pool = _make_pool(handler, stats, max_connections=1)
    client = SimpleNamespace(connection_pool=pool)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        await call("EXEC", frames[0]["event_id"])

    reg = _make_registry(lock, execute_fn)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    task = asyncio.create_task(worker._publish_previews([_frame(1), _frame(2)]))
    await asyncio.wait_for(in_read.wait(), 1.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert stats["sends"] == 1
    assert stats["disconnects"] == 1
    assert worker._redis is None
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
async def test_authority_stop_after_boundary_yield_skips_remaining_groups(monkeypatch):
    stats = {"sends": 0, "disconnects": 0, "order": []}
    lock = PriorityLock()

    async def handler(args):
        return [1, 0, ""]

    pool = _make_pool(handler, stats, max_connections=1)
    client = SimpleNamespace(connection_pool=pool)

    reg_holder: dict = {}

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        stats["order"].append(ev)
        await asyncio.sleep(0.02)
        await call("EXEC", ev)
        if ev == 99:
            reg_holder["reg"].is_halted = True

    reg = _make_registry(lock, execute_fn)
    reg_holder["reg"] = reg
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    async def prep_urgent():
        return [_frame(99)]

    t_batch = asyncio.create_task(worker._publish_previews([_frame(1), _frame(2)]))
    await asyncio.sleep(0.005)
    t_urg = asyncio.create_task(worker._publish_previews([], prepare_frames=prep_urgent, refused=lambda *_: None))
    await asyncio.gather(t_batch, t_urg)

    assert stats["order"] == [1, 99]
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
async def test_prepare_ledger_previews_separates_lock_wait_and_yields_between_events(monkeypatch):
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_LOCK_WAIT_S", 0.08)
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_EXEC_TIMEOUT_S", 0.5)

    # Part A: lock_wait timeout does not clear _redis or touch the pool.
    lock = PriorityLock()
    await lock.acquire()
    pool = SimpleNamespace(get_connection=AsyncMock(), release=AsyncMock())
    client = SimpleNamespace(connection_pool=pool)
    reg = _make_registry(lock, AsyncMock(), prepare_fn=AsyncMock(return_value=[]))
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    try:
        out = await worker._prepare_ledger_previews([{"ledger_op": "settle", "event_id": 1}])
    finally:
        lock.release()

    assert out == []
    assert worker._redis is client
    assert worker.preview_stats["publish_errors"] == 1
    assert worker._preview_error_steps["ledger_settle"] == 1
    pool.get_connection.assert_not_called()

    # Part B: yields at event boundary when an urgent waiter is queued.
    stats = {"sends": 0, "disconnects": 0, "order": []}
    lock2 = PriorityLock()
    pool2 = _make_pool(lambda _args: asyncio.sleep(0, result=[1, 0, ""]), stats, max_connections=1)
    client2 = SimpleNamespace(connection_pool=pool2)

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        stats["order"].append(("settle", ev))
        await asyncio.sleep(0.02)
        return [_frame(ev)]

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        stats["order"].append(("urgent", frames[0]["event_id"]))
        await asyncio.sleep(0.01)

    reg2 = _make_registry(lock2, execute_fn, prepare_fn=prepare_fn)
    worker2 = LiveBlendRefresher("kalshi")
    worker2._redis = client2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg2)
    monkeypatch.setattr(worker2, "_client", lambda: client2)

    async def prep_urgent():
        return [_frame(99)]

    t_settle = asyncio.create_task(worker2._prepare_ledger_previews([
        {"ledger_op": "settle", "event_id": 1},
        {"ledger_op": "settle", "event_id": 2},
    ]))
    await asyncio.sleep(0.005)
    t_urg = asyncio.create_task(worker2._publish_previews([], prepare_frames=prep_urgent, refused=lambda *_: None))
    prepared, _ = await asyncio.gather(t_settle, t_urg)

    assert [f["event_id"] for f in prepared] == [1, 2]
    assert stats["order"] == [("settle", 1), ("urgent", 99), ("settle", 2)]
    assert not lock2.locked()
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
async def test_prepare_ledger_previews_keeps_idle_capacity_batch_atomic(monkeypatch):
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_LOCK_WAIT_S", 0.5)
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_EXEC_TIMEOUT_S", 0.5)

    stats = {"sends": 0, "disconnects": 0, "order": []}
    lock = PriorityLock()
    pool = _make_pool(lambda _args: asyncio.sleep(0, result=[1, 0, ""]), stats, max_connections=1)
    client = SimpleNamespace(connection_pool=pool)

    async def retire_fn(items, call, pstats):
        stats["order"].append(("retire_batch", [i["event_id"] for i in items]))
        await asyncio.sleep(0.03)
        return [_frame(i["event_id"]) for i in items]

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        stats["order"].append(("urgent", frames[0]["event_id"]))

    reg = _make_registry(lock, execute_fn, prepare_fn=retire_fn)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    async def prep_urgent():
        return [_frame(99)]

    idle_items = [
        {"ledger_op": "retire_idle", "event_id": 1, "send_before": 100.0, "read_ticket": 1},
        {"ledger_op": "retire_idle", "event_id": 2, "send_before": 100.0, "read_ticket": 1},
    ]
    t_idle = asyncio.create_task(worker._prepare_ledger_previews(idle_items))
    await asyncio.sleep(0.005)
    t_urg = asyncio.create_task(worker._publish_previews([], prepare_frames=prep_urgent, refused=lambda *_: None))
    retired, _ = await asyncio.gather(t_idle, t_urg)

    assert [f["event_id"] for f in retired] == [1, 2]
    assert stats["order"] == [("retire_batch", [1, 2]), ("urgent", 99)]
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("b_ms", [710, 780])
async def test_checker_2slot_case_1_keeps_both_ordinary_events_waiter_and_committed(monkeypatch, b_ms):
    """Checker 2-slot #1 (#16285#issuecomment-7888087834 & -7888290403): B=710ms and B=780ms."""
    stats = {"sends": 0, "disconnects": 0, "order": [], "committed_ok": 0}
    lock = PriorityLock()

    async def handler(args):
        if args and args[0] == "COMMITTED":
            await asyncio.sleep(0.008)
            stats["committed_ok"] += 1
            return 1
        return [1, 0, ""]

    pool = _make_pool(handler, stats, max_connections=2)
    client = SimpleNamespace(connection_pool=pool)
    durations = {101: 0.120, 102: 0.050, 201: b_ms / 1000.0, 301: 0.360}
    names = {101: "A1", 102: "A2", 201: "B", 301: "D"}

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        stats["order"].append(names[ev])
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    async def prep_b():
        return [_frame(201)]

    t_a = asyncio.create_task(worker._publish_previews([_frame(101), _frame(102)]))
    await asyncio.sleep(0.005)
    t_b = asyncio.create_task(worker._publish_previews([], prepare_frames=prep_b, refused=lambda *_: None))
    await asyncio.sleep(0.035)
    t_d = asyncio.create_task(worker._publish_previews([_frame(301)]))

    async def run_committed():
        await asyncio.sleep(0.100)
        conn = await pool.get_connection()
        try:
            await conn.send_command("COMMITTED")
            await conn.read_response()
        finally:
            await pool.release(conn)

    t_c = asyncio.create_task(run_committed())
    await asyncio.gather(t_a, t_b, t_d, t_c)

    assert worker.preview_stats["published"] == 4
    assert worker.preview_stats["publish_errors"] == 0
    assert stats["committed_ok"] == 1
    assert stats["order"] == ["A1", "B", "A2", "D"]
    assert stats["disconnects"] == 0
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "a1_ms,a2_ms,urg_ms,d1_ms,d2_ms",
    [
        (100, 25, 240, 170, 170),  # #16285#issuecomment-7888087834
        (190, 25, 220, 145, 260),  # #16285#issuecomment-7888290403
    ],
)
async def test_checker_2slot_case_2_keeps_a2_and_both_ordinary_waiters(
    monkeypatch, a1_ms, a2_ms, urg_ms, d1_ms, d2_ms
):
    """Checker 2-slot #2: combined waiters ahead of A2 do not starve A2."""
    stats = {"sends": 0, "disconnects": 0, "order": [], "committed_ok": 0}
    lock = PriorityLock()

    async def handler(args):
        if args and args[0] == "COMMITTED":
            await asyncio.sleep(0.008)
            stats["committed_ok"] += 1
            return 1
        return [1, 0, ""]

    pool = _make_pool(handler, stats, max_connections=2)
    client = SimpleNamespace(connection_pool=pool)
    durations = {
        101: a1_ms / 1000.0,
        102: a2_ms / 1000.0,
        201: urg_ms / 1000.0,
        202: urg_ms / 1000.0,
        203: urg_ms / 1000.0,
        301: d1_ms / 1000.0,
        302: d2_ms / 1000.0,
    }
    names = {101: "A1", 102: "A2", 201: "B", 202: "C", 203: "E", 301: "D1", 302: "D2"}

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        stats["order"].append(names[ev])
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    async def prep(ev):
        async def _p():
            return [_frame(ev)]
        return _p

    t_a = asyncio.create_task(worker._publish_previews([_frame(101), _frame(102)]))
    await asyncio.sleep(0.005)
    t_b = asyncio.create_task(worker._publish_previews([], prepare_frames=await prep(201), refused=lambda *_: None))
    t_c = asyncio.create_task(worker._publish_previews([], prepare_frames=await prep(202), refused=lambda *_: None))
    await asyncio.sleep(0.065)
    t_d1 = asyncio.create_task(worker._publish_previews([_frame(301)]))
    t_d2 = asyncio.create_task(worker._publish_previews([_frame(302)]))
    await asyncio.sleep(0.010)
    t_e = asyncio.create_task(worker._publish_previews([], prepare_frames=await prep(203), refused=lambda *_: None))

    async def run_committed():
        await asyncio.sleep(0.060)
        conn = await pool.get_connection()
        try:
            await conn.send_command("COMMITTED")
            await conn.read_response()
        finally:
            await pool.release(conn)

    t_cm = asyncio.create_task(run_committed())
    await asyncio.gather(t_a, t_b, t_c, t_d1, t_d2, t_e, t_cm)

    assert worker.preview_stats["published"] == 7
    assert worker.preview_stats["publish_errors"] == 0
    assert stats["committed_ok"] == 1
    assert "A2" in stats["order"]
    assert "D1" in stats["order"] and "D2" in stats["order"]
    assert stats["disconnects"] == 0
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
async def test_coordinator_urgent_cross_feed_yield_sends_1_4_2_3(monkeypatch, first_src, second_src):
    """Coordinator finding (#16285#issuecomment-7888137019): urgent multi-event yields to other feed's urgent."""
    stats = {"sends": 0, "disconnects": 0, "order": []}
    lock = PriorityLock()

    async def handler(args):
        return [1, 0, ""]

    pool = _make_pool(handler, stats, max_connections=2)
    client = SimpleNamespace(connection_pool=pool)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        stats["order"].append(ev)
        await asyncio.sleep(0.285 if ev in (1, 2, 3) else 0.010)
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn)
    w1 = LiveBlendRefresher(first_src)
    w2 = LiveBlendRefresher(second_src)
    w1._redis = client
    w2._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: client)
    monkeypatch.setattr(w2, "_client", lambda: client)

    async def prep_123():
        return [_frame(1), _frame(2), _frame(3)]

    async def prep_4():
        return [_frame(4)]

    await lock.acquire()
    t1 = asyncio.create_task(w1._publish_previews([], prepare_frames=prep_123, refused=lambda *_: None))
    await asyncio.sleep(0.005)
    t2 = asyncio.create_task(w2._publish_previews([], prepare_frames=prep_4, refused=lambda *_: None))
    await asyncio.sleep(0.295)
    lock.release()
    await asyncio.gather(t1, t2)

    assert stats["order"] == [1, 4, 2, 3]
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert stats["disconnects"] == 0
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("a1_ms,a2_ms,urg_ms", [(50, 50, 550), (280, 50, 480)])
async def test_coordinator_settlement_preserves_both_frames_and_ordinary_publish(
    monkeypatch, first_src, second_src, a1_ms, a2_ms, urg_ms
):
    """Coordinator findings (#16285#issuecomment-7888137019 & -7888272129): 50/50 and reversed 280/50 settlement."""
    stats = {"sends": 0, "disconnects": 0, "order": []}
    lock = PriorityLock()

    async def handler(args):
        return [1, 0, ""]

    pool = _make_pool(handler, stats, max_connections=2)
    client = SimpleNamespace(connection_pool=pool)

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        stats["order"].append(("settle", ev))
        await asyncio.sleep((a1_ms if ev == 1 else a2_ms) / 1000.0)
        return [_frame(ev)]

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        stats["order"].append(("urgent" if ev == 201 else "ordinary", ev))
        await asyncio.sleep((urg_ms if ev == 201 else 650) / 1000.0)
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w_settle = LiveBlendRefresher(first_src)
    w_other = LiveBlendRefresher(second_src)
    w_settle._redis = client
    w_other._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w_settle, "_client", lambda: client)
    monkeypatch.setattr(w_other, "_client", lambda: client)

    async def prep_urg():
        return [_frame(201)]

    t_settle = asyncio.create_task(w_settle._prepare_ledger_previews([
        {"ledger_op": "settle", "event_id": 1},
        {"ledger_op": "settle", "event_id": 2},
    ]))
    await asyncio.sleep(0.002)
    t_urg = asyncio.create_task(w_other._publish_previews([], prepare_frames=prep_urg, refused=lambda *_: None))
    await asyncio.sleep(0.010)
    t_ord = asyncio.create_task(w_other._publish_previews([_frame(301)]))
    settled, _, _ = await asyncio.gather(t_settle, t_urg, t_ord)

    assert [f["event_id"] for f in settled] == [1, 2]
    assert stats["order"] == [("settle", 1), ("urgent", 201), ("settle", 2), ("ordinary", 301)]
    assert w_other.preview_stats["published"] == 2
    assert w_settle.preview_stats["publish_errors"] == 0
    assert w_other.preview_stats["publish_errors"] == 0
    assert stats["disconnects"] == 0
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
async def test_cancellation_with_disconnect_oserror_stops_9_event_batch(monkeypatch):
    """Coordinator finding (#16285#issuecomment-7888137019): disconnect OSError must never swallow CancelledError."""
    stats = {"sends": 0, "disconnects": 0, "events_seen": []}
    lock = PriorityLock()
    in_read = asyncio.Event()

    class _ErroringDisconnectConn(_FakePoolConn):
        async def disconnect(self):
            self.is_connected = False
            self._stats["disconnects"] += 1
            raise OSError("disconnect failed")

    async def handler(args):
        in_read.set()
        await asyncio.sleep(5.0)
        return [1, 0, ""]

    pool = aioredis.BlockingConnectionPool(max_connections=2, timeout=1.0)
    pool.make_connection = lambda: _ErroringDisconnectConn(handler, stats)
    client = SimpleNamespace(connection_pool=pool)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        stats["events_seen"].append(ev)
        await call("EXEC", ev)

    reg = _make_registry(lock, execute_fn)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    frames = [_frame(i) for i in range(1, 10)]  # 9 distinct events (> PREVIEW_PUBLISH_CHUNK=8)
    task = asyncio.create_task(worker._publish_previews(frames))
    await asyncio.wait_for(in_read.wait(), timeout=2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert stats["events_seen"] == [1]
    assert stats["sends"] == 1
    assert stats["disconnects"] == 1
    assert worker._redis is None
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize(
    "slots,m_delay_s,extra_committed",
    [
        (1, 0.580, None),            # Checker #7889352079: 1 slot/feed, M=580ms @ +770ms
        (2, 0.580, (0.795, 0.610)),  # Checker #7889352079: 2 slots/feed, M=580ms @ +770ms + N=610ms @ +795ms
        (1, 0.900, None),            # Checker #7889778332: 1 slot/feed, M=900ms @ +770ms
        (2, 0.900, (0.795, 0.900)),  # Checker #7889778332: 2 slots/feed, M=900ms + N=900ms
    ],
)
async def test_checker_separate_pool_committed_contention_completes_all_sends(
    monkeypatch, first_src, second_src, slots, m_delay_s, extra_committed
):
    """Checker (#16285#issuecomment-7889352079 & -7889778332): committed send holding feed-1 socket must not starve feed-2 D or expire A2."""
    stats1 = {"sends": 0, "disconnects": 0, "committed": []}
    stats2 = {"sends": 0, "disconnects": 0}
    order: list[str] = []
    lock = PriorityLock()

    async def handler1(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            order.append(f"{label}_start")
            await asyncio.sleep(delay_s)
            stats1["committed"].append(label)
            order.append(label)
            return 1
        return [1, 0, ""]

    async def handler2(_args):
        return [1, 0, ""]

    pool1 = _make_pool(handler1, stats1, max_connections=slots)
    pool2 = _make_pool(handler2, stats2, max_connections=slots)
    client1 = SimpleNamespace(connection_pool=pool1)
    client2 = SimpleNamespace(connection_pool=pool2)

    durations = {101: 0.590, 102: 0.050, 201: 0.240, 301: 0.060}
    names = {101: "A1", 102: "A2", 201: "B", 301: "D"}

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        order.append(names[ev])
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn)
    w1 = LiveBlendRefresher(first_src)
    w2 = LiveBlendRefresher(second_src)
    w1._redis = client1
    w2._redis = client2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: client1)
    monkeypatch.setattr(w2, "_client", lambda: client2)

    async def prep_b():
        return [_frame(201)]

    async def run_committed(label: str, start_s: float, delay_s: float):
        await asyncio.sleep(start_s)
        conn = await pool1.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool1.release(conn)

    t_a = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102)]))
    await asyncio.sleep(0.005)
    t_b = asyncio.create_task(w2._publish_previews([], prepare_frames=prep_b, refused=lambda *_: None))
    await asyncio.sleep(0.130)
    t_d = asyncio.create_task(w2._publish_previews([_frame(301)]))
    t_m = asyncio.create_task(run_committed("M", 0.635, m_delay_s))  # ~+770ms from start
    tasks = [t_a, t_b, t_d, t_m]
    if extra_committed is not None:
        n_start, n_delay = extra_committed
        tasks.append(asyncio.create_task(run_committed("N", n_start - 0.135, n_delay)))
    await asyncio.gather(*tasks)

    assert w1.preview_stats["published"] == 2
    assert w2.preview_stats["published"] == 2
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert "M" in stats1["committed"]
    assert "A1" in order and "A2" in order and "B" in order and "D" in order
    if extra_committed is not None:
        assert "N" in stats1["committed"]
    # Call 527: with independent-pool clean-connection parking, A2 resumes
    # ahead of M (matching master) while M, N, B and D all still finish.
    assert stats1["disconnects"] == 0 and stats2["disconnects"] == 0
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize(
    "slots,checkout_timeout_s,extra_b_committed",
    [
        (1, 1.0, []),  # Checker #7889778332: 1 slot/feed, non-overlapping M=230 + N=60
        (4, 2.0, [(0.110, 2.500), (0.120, 2.500), (0.130, 2.500), (0.240, 1.150)]),  # default 4 slots / 2s
    ],
)
async def test_checker_non_overlapping_committed_n_always_succeeds(
    monkeypatch, first_src, second_src, slots, checkout_timeout_s, extra_b_committed
):
    """Checker (#16285#issuecomment-7889778332): waiting B must never hold a socket that starves committed N."""
    stats1 = {"sends": 0, "disconnects": 0}
    stats2 = {"sends": 0, "disconnects": 0, "committed": []}
    order: list[str] = []
    lock = PriorityLock()

    async def h2(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats2["committed"].append(label)
            order.append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool1.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool2.make_connection = lambda: _FakePoolConn(h2, stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    durations = {101: 0.200, 201: 0.590, 301: 0.700}
    names = {101: "A", 201: "B", 301: "D"}

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        order.append(names[ev])
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    async def prep_b():
        return [_frame(201)]

    async def run_c(label: str, start_s: float, delay_s: float):
        await asyncio.sleep(start_s)
        conn = await pool2.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool2.release(conn)

    t0 = asyncio.get_running_loop().time()
    tasks = [
        asyncio.create_task(w1._publish_previews([_frame(101)])),
        asyncio.create_task(w2._publish_previews([], prepare_frames=prep_b, refused=lambda *_: None)),
        asyncio.create_task(w1._publish_previews([_frame(301)])),
    ]
    # Exact start offsets from t0
    await asyncio.sleep(0.080 - (asyncio.get_running_loop().time() - t0)) if (asyncio.get_running_loop().time() - t0) < 0.080 else None
    tasks.append(asyncio.create_task(run_c("M", 0.020, 0.230)))
    tasks.append(asyncio.create_task(run_c("N", 0.320, 0.060)))
    for i, (at_s, delay_s) in enumerate(extra_b_committed):
        tasks.append(asyncio.create_task(run_c(f"X{i}", max(0.0, at_s - 0.080), delay_s)))
    await asyncio.gather(*tasks)

    assert w1.preview_stats["published"] == 2
    assert w2.preview_stats["published"] == 1
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert "M" in stats2["committed"] and "N" in stats2["committed"]
    assert len(stats2["committed"]) == 2 + len(extra_b_committed)
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
async def test_checker_default_4slot_urgent_b_behind_4_committed_succeeds(
    monkeypatch, first_src, second_src
):
    """Checker (#16285#issuecomment-7889778332): urgent B must not expire waiting on 4x700ms committed calls."""
    stats1 = {"sends": 0, "disconnects": 0}
    stats2 = {"sends": 0, "disconnects": 0, "committed": []}
    lock = PriorityLock()

    async def h2(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats2["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=4, timeout=2.0)
    pool1.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=4, timeout=2.0)
    pool2.make_connection = lambda: _FakePoolConn(h2, stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep(0.600 if ev == 101 else 0.100)
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    async def prep_b():
        return [_frame(201)]

    async def run_c(label: str, start_s: float):
        await asyncio.sleep(start_s)
        conn = await pool2.get_connection()
        try:
            await conn.send_command("COMMITTED", label, 0.700)
            await conn.read_response()
        finally:
            await pool2.release(conn)

    ta = asyncio.create_task(w1._publish_previews([_frame(101)]))
    await asyncio.sleep(0.005)
    tb = asyncio.create_task(w2._publish_previews([], prepare_frames=prep_b, refused=lambda *_: None))
    tc = [asyncio.create_task(run_c(f"C{i}", at_s - 0.005)) for i, at_s in enumerate((0.500, 0.520, 0.540, 0.560))]
    await asyncio.gather(ta, tb, *tc)

    assert w1.preview_stats["published"] == 1
    assert w2.preview_stats["published"] == 1
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert len(stats2["committed"]) == 4
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("slots", [1, 2])
async def test_cancellation_during_saturated_wait_never_sends_a9(monkeypatch, slots):
    """Checker (#16285#issuecomment-7889778332): cancelling 9-event A while waiting on saturated pool never sends A9."""
    stats1 = {"sends": 0, "disconnects": 0, "events": []}
    stats2 = {"sends": 0, "disconnects": 0}
    lock = PriorityLock()

    pool1 = _make_pool(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats1, max_connections=slots)
    pool2 = _make_pool(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats2, max_connections=slots)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        if ev < 100:
            stats1["events"].append(ev)
            await asyncio.sleep(0.590 if ev == 1 else 0.005)
        elif ev == 201:
            await asyncio.sleep(0.240)
        elif ev == 301:
            await asyncio.sleep(0.850)
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn)
    w1, w2 = LiveBlendRefresher("kalshi"), LiveBlendRefresher("polymarket")
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    async def prep_b():
        return [_frame(201)]

    async def hold_pool1():
        conns = [await pool1.get_connection() for _ in range(slots)]
        try:
            await asyncio.sleep(0.580)
        finally:
            for c in conns:
                await pool1.release(c)

    ta = asyncio.create_task(w1._publish_previews([_frame(i) for i in range(1, 10)]))
    await asyncio.sleep(0.005)
    tb = asyncio.create_task(w2._publish_previews([], prepare_frames=prep_b, refused=lambda *_: None))
    await asyncio.sleep(0.130)
    td = asyncio.create_task(w2._publish_previews([_frame(301)]))
    await asyncio.sleep(0.635)
    tm = asyncio.create_task(hold_pool1())
    await asyncio.sleep(0.100)
    ta.cancel()
    with pytest.raises(asyncio.CancelledError):
        await ta
    await asyncio.gather(tb, td, tm)

    assert 9 not in stats1["events"]
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
async def test_wait_for_pool_slot_forwards_single_wake_on_exit_and_cancellation():
    """Direct guard: _wait_for_pool_slot must pass cond.notify() to sleeping pool waiters."""
    from app.tasks.live_blend_refresh import _pool_is_saturated, _wait_for_pool_slot

    stats = {"sends": 0, "disconnects": 0}
    pool = _make_pool(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats, max_connections=1)
    held = await pool.get_connection()
    assert _pool_is_saturated(pool) is True

    # Normal exit forwards the single notify() wake to a sleeping waiter.
    woken = asyncio.Event()

    async def sleeper():
        async with pool._condition:
            await pool._condition.wait_for(lambda: not _pool_is_saturated(pool))
            woken.set()

    t_preview = asyncio.create_task(_wait_for_pool_slot(pool))
    await asyncio.sleep(0.01)
    t_sleeper = asyncio.create_task(sleeper())
    await asyncio.sleep(0.01)
    await pool.release(held)  # notifies only ONE waiter
    await asyncio.wait_for(t_preview, timeout=1.0)
    await asyncio.wait_for(woken.wait(), timeout=1.0)
    await asyncio.wait_for(t_sleeper, timeout=1.0)

    # Cancelled exit while a slot is free also forwards notify().
    held2 = await pool.get_connection()
    woken2 = asyncio.Event()

    async def sleeper2():
        async with pool._condition:
            await pool._condition.wait_for(lambda: not _pool_is_saturated(pool))
            woken2.set()

    t_preview2 = asyncio.create_task(_wait_for_pool_slot(pool))
    await asyncio.sleep(0.01)
    t_sleeper2 = asyncio.create_task(sleeper2())
    await asyncio.sleep(0.01)
    await pool.release(held2)
    t_preview2.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t_preview2
    await asyncio.wait_for(woken2.wait(), timeout=1.0)
    await asyncio.wait_for(t_sleeper2, timeout=1.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize(
    "slots,checkout_timeout_s,extra_b_committed",
    [
        (1, 1.0, []),  # Checker #7889945713: N at +250ms, 1 slot / 1s
        (2, 1.0, [(0.110, 1.500)]),  # 2 slots / 1s
        (4, 2.0, [(0.110, 2.500), (0.120, 2.500), (0.130, 2.500), (0.240, 1.150)]),  # 4 slots / 2s
    ],
)
async def test_checker_7889945713_shifted_n_at_250ms_always_succeeds(
    monkeypatch, first_src, second_src, slots, checkout_timeout_s, extra_b_committed
):
    """Checker #7889945713 item 1: moving N from +400ms to +250ms still acknowledges N and all previews."""
    stats1 = {"sends": 0, "disconnects": 0}
    stats2 = {"sends": 0, "disconnects": 0, "committed": []}
    lock = PriorityLock()

    async def h2(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats2["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool1.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool2.make_connection = lambda: _FakePoolConn(h2, stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    durations = {101: 0.200, 201: 0.590, 301: 0.700}

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    async def prep_b():
        return [_frame(201)]

    async def run_c(label: str, start_s: float, delay_s: float):
        await asyncio.sleep(start_s)
        conn = await pool2.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool2.release(conn)

    t0 = asyncio.get_running_loop().time()
    tasks = [
        asyncio.create_task(w1._publish_previews([_frame(101)])),
        asyncio.create_task(w2._publish_previews([], prepare_frames=prep_b, refused=lambda *_: None)),
        asyncio.create_task(w1._publish_previews([_frame(301)])),
    ]
    tasks.append(asyncio.create_task(run_c("M", 0.100, 0.230)))
    tasks.append(asyncio.create_task(run_c("N", 0.250, 0.060)))
    for i, (at_s, delay_s) in enumerate(extra_b_committed):
        tasks.append(asyncio.create_task(run_c(f"X{i}", at_s, delay_s)))
    await asyncio.gather(*tasks)

    assert w1.preview_stats["published"] == 2
    assert w2.preview_stats["published"] == 1
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert "M" in stats2["committed"] and "N" in stats2["committed"]
    assert len(stats2["committed"]) == 2 + len(extra_b_committed)
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0
    _ = t0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
async def test_checker_7889945713_cancel_b_at_510ms_never_strands_committed_n(
    monkeypatch, first_src, second_src
):
    """Checker #7889945713 item 2: cancelling urgent B at +510ms leaves committed N succeeding."""
    stats1 = {"sends": 0, "disconnects": 0}
    stats2 = {"sends": 0, "disconnects": 0, "committed": []}
    lock = PriorityLock()

    async def h2(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats2["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=4, timeout=2.0)
    pool1.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=4, timeout=2.0)
    pool2.make_connection = lambda: _FakePoolConn(h2, stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep({101: 0.200, 201: 0.150, 301: 0.700}[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    async def prep_b():
        return [_frame(201)]

    async def run_c(label: str, start_s: float, delay_s: float):
        await asyncio.sleep(start_s)
        conn = await pool2.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool2.release(conn)

    ta = asyncio.create_task(w1._publish_previews([_frame(101)]))
    await asyncio.sleep(0.005)
    tb = asyncio.create_task(w2._publish_previews([], prepare_frames=prep_b, refused=lambda *_: None))
    td = asyncio.create_task(w1._publish_previews([_frame(301)]))
    tc = [
        asyncio.create_task(run_c("M", 0.095, 0.320)),
        asyncio.create_task(run_c("L0", 0.105, 2.450)),
        asyncio.create_task(run_c("L1", 0.115, 2.450)),
        asyncio.create_task(run_c("L2", 0.125, 2.450)),
        asyncio.create_task(run_c("N", 0.245, 0.060)),
    ]
    await asyncio.sleep(0.505)
    tb.cancel()
    with pytest.raises(asyncio.CancelledError):
        await tb
    await asyncio.gather(ta, td, *tc)

    assert "N" in stats2["committed"]
    assert "M" in stats2["committed"]
    assert len(stats2["committed"]) == 5
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("slots", [1, 2, 4])
async def test_checker_7889945713_two_wave_urgent_b_always_succeeds(monkeypatch, slots):
    """Checker #7889945713 item 3: urgent B must keep claim_lock across wave 1 and beat wave 2."""
    stats1 = {"sends": 0, "disconnects": 0}
    stats2 = {"sends": 0, "disconnects": 0, "committed": []}
    lock = PriorityLock()

    async def h2(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats2["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=2.0)
    pool1.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=2.0)
    pool2.make_connection = lambda: _FakePoolConn(h2, stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep({101: 0.120, 201: 0.350, 301: 0.580}[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn)
    w1, w2 = LiveBlendRefresher("kalshi"), LiveBlendRefresher("polymarket")
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    async def prep_b():
        return [_frame(201)]

    async def run_c(label: str, start_s: float, delay_s: float):
        await asyncio.sleep(start_s)
        conn = await pool2.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool2.release(conn)

    ta = asyncio.create_task(w1._publish_previews([_frame(101)]))
    await asyncio.sleep(0.005)
    tb = asyncio.create_task(w2._publish_previews([], prepare_frames=prep_b, refused=lambda *_: None))
    await asyncio.sleep(0.075)
    td = asyncio.create_task(w1._publish_previews([_frame(301)]))
    tc = []
    for i in range(slots):
        tc.append(asyncio.create_task(run_c(f"W1_{i}", i * 0.005, 0.450)))
        tc.append(asyncio.create_task(run_c(f"W2_{i}", 0.490 + i * 0.005, 0.900)))
    await asyncio.gather(ta, tb, td, *tc)

    assert w1.preview_stats["published"] == 2
    assert w2.preview_stats["published"] == 1
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert len(stats2["committed"]) == slots * 2
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("slots,checkout_timeout_s,p_delay_s,holders", [
    (1, 1.0, 0.650, []),
    (2, 1.0, 0.650, [(0.110, 2.200)]),
    (4, 2.0, 1.750, [(0.110, 3.500), (0.120, 3.500), (0.130, 3.500)]),
])
async def test_checker_7890240175_7890269848_committed_p_q_always_succeeds(
    monkeypatch, b_mode, slots, checkout_timeout_s, p_delay_s, holders
):
    """Checker #7890240175 & #7890269848: first-time ordinary or settlement B keeps committed Q."""
    stats1 = {"sends": 0, "disconnects": 0}
    stats2 = {"sends": 0, "disconnects": 0, "committed": []}
    lock = PriorityLock()

    async def h2(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats2["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool1.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool2.make_connection = lambda: _FakePoolConn(h2, stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep({101: 0.200, 201: 0.590, 301: 0.700}[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        await asyncio.sleep(0.590)
        return [_frame(items[0]["event_id"])]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher("kalshi"), LiveBlendRefresher("polymarket")
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    async def run_c(label: str, start_s: float, delay_s: float):
        await asyncio.sleep(start_s)
        conn = await pool2.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool2.release(conn)

    ta = asyncio.create_task(w1._publish_previews([_frame(101)]))
    await asyncio.sleep(0.005)
    if b_mode == "ordinary":
        tb = asyncio.create_task(w2._publish_previews([_frame(201)]))
    else:
        tb = asyncio.create_task(w2._prepare_ledger_previews([{"ledger_op": "settle", "event_id": 201}]))
    await asyncio.sleep(0.075)
    td = asyncio.create_task(w1._publish_previews([_frame(301)]))
    tc = [
        asyncio.create_task(run_c("M", 0.020, 0.230)),
        asyncio.create_task(run_c("P", 0.870, p_delay_s)),
        asyncio.create_task(run_c("Q", 0.930, 0.100)),
    ]
    for i, (at_s, delay_s) in enumerate(holders):
        tc.append(asyncio.create_task(run_c(f"H{i}", at_s - 0.080, delay_s)))
    results = await asyncio.gather(ta, tb, td, *tc)

    assert "M" in stats2["committed"] and "P" in stats2["committed"] and "Q" in stats2["committed"]
    assert len(stats2["committed"]) == 3 + len(holders)
    if b_mode == "ordinary":
        assert w2.preview_stats["published"] == 1
    else:
        assert [f["event_id"] for f in results[1]] == [201]
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("slots", [1, 2, 4])
async def test_checker_7890240175_7890269848_two_wave_non_urgent_b_always_succeeds(
    monkeypatch, b_mode, slots
):
    """Checker #7890240175 & #7890269848: first-time ordinary or settlement B beats wave 2."""
    stats1 = {"sends": 0, "disconnects": 0}
    stats2 = {"sends": 0, "disconnects": 0, "committed": []}
    lock = PriorityLock()

    async def h2(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats2["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=2.0)
    pool1.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=2.0)
    pool2.make_connection = lambda: _FakePoolConn(h2, stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep({101: 0.120, 201: 0.350, 301: 0.580}[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        await asyncio.sleep(0.350)
        return [_frame(items[0]["event_id"])]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher("kalshi"), LiveBlendRefresher("polymarket")
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    async def run_c(label: str, start_s: float, delay_s: float):
        await asyncio.sleep(start_s)
        conn = await pool2.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool2.release(conn)

    ta = asyncio.create_task(w1._publish_previews([_frame(101)]))
    await asyncio.sleep(0.005)
    if b_mode == "ordinary":
        tb = asyncio.create_task(w2._publish_previews([_frame(201)]))
    else:
        tb = asyncio.create_task(w2._prepare_ledger_previews([{"ledger_op": "settle", "event_id": 201}]))
    await asyncio.sleep(0.075)
    td = asyncio.create_task(w1._publish_previews([_frame(301)]))
    tc = []
    for i in range(slots):
        tc.append(asyncio.create_task(run_c(f"W1_{i}", i * 0.010, 0.450)))
        tc.append(asyncio.create_task(run_c(f"W2_{i}", 0.490 + i * 0.010, 0.900)))
    results = await asyncio.gather(ta, tb, td, *tc)

    if b_mode == "ordinary":
        assert w2.preview_stats["published"] == 1
    else:
        assert [f["event_id"] for f in results[1]] == [201]
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert len(stats2["committed"]) == slots * 2
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("slots", [1, 2, 4])
async def test_checker_7890269848_later_urgent_u_and_b_both_succeed(
    monkeypatch, b_mode, slots
):
    """Checker #7890269848: first-time B (50ms) and later urgent U (300ms) both succeed ahead of wave 2."""
    stats1 = {"sends": 0, "disconnects": 0}
    stats2 = {"sends": 0, "disconnects": 0, "committed": []}
    lock = PriorityLock()

    async def h2(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats2["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=2.0)
    pool1.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=2.0)
    pool2.make_connection = lambda: _FakePoolConn(h2, stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep({101: 0.200, 201: 0.050, 202: 0.300, 301: 0.900}[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        await asyncio.sleep(0.050)
        return [_frame(items[0]["event_id"])]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher("kalshi"), LiveBlendRefresher("polymarket")
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    async def prep_u():
        return [_frame(202)]

    async def run_c(label: str, start_s: float, delay_s: float):
        await asyncio.sleep(start_s)
        conn = await pool2.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool2.release(conn)

    ta = asyncio.create_task(w1._publish_previews([_frame(101)]))
    await asyncio.sleep(0.005)
    if b_mode == "ordinary":
        tb = asyncio.create_task(w2._publish_previews([_frame(201)]))
    else:
        tb = asyncio.create_task(w2._prepare_ledger_previews([{"ledger_op": "settle", "event_id": 201}]))
    await asyncio.sleep(0.075)
    td = asyncio.create_task(w1._publish_previews([_frame(301)]))
    tc = []
    for i in range(slots):
        tc.append(asyncio.create_task(run_c(f"W1_{i}", 0.020 + i * 0.010, 0.230)))
        tc.append(asyncio.create_task(run_c(f"W2_{i}", 0.900 + i * 0.010, 1.300)))
    await asyncio.sleep(0.170)
    tu = asyncio.create_task(w2._publish_previews([], prepare_frames=prep_u, refused=lambda *_: None))
    results = await asyncio.gather(ta, tb, td, tu, *tc)

    if b_mode == "ordinary":
        assert w2.preview_stats["published"] == 2
    else:
        assert [f["event_id"] for f in results[1]] == [201]
        assert w2.preview_stats["published"] == 1
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert len(stats2["committed"]) == slots * 2
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


# ── Call 527: Checker #7890722886 resumed-batch + #7890890500 same-pool arrival ──

@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("slots,checkout_timeout_s,p_delay_s,holders", [
    (1, 1.0, 0.650, []),
    (2, 1.0, 0.650, [(0.160, 2.200)]),
    (4, 2.0, 1.750, [(0.160, 3.500), (0.170, 3.500), (0.180, 3.500)]),
])
async def test_checker_7890722886_resumed_batch_committed_p_q_succeeds(
    monkeypatch, first_src, second_src, b_mode, slots, checkout_timeout_s, p_delay_s, holders
):
    """Checker #7890722886 item 1: A1+B in one batch keeps parked socket across T so B beats D and Q succeeds."""
    stats1 = {"sends": 0, "disconnects": 0, "committed": []}
    stats2 = {"sends": 0, "disconnects": 0}
    lock = PriorityLock()
    durations = {101: 0.120, 102: 0.590, 201: 0.080, 301: 0.700}

    async def h1(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats1["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool1.make_connection = lambda: _FakePoolConn(h1, stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool2.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        return [_frame(ev)]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    loop = asyncio.get_running_loop()
    t0 = loop.time()

    async def at(offset_s: float, coro):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        return await coro

    async def run_c(label: str, offset_s: float, delay_s: float):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        conn = await pool1.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool1.release(conn)

    async def prep_t():
        return [_frame(201)]

    if b_mode == "ordinary":
        ta = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(w1._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    tt = asyncio.create_task(at(0.005, w2._publish_previews([], prepare_frames=prep_t, refused=lambda *_: None)))
    td = asyncio.create_task(at(0.080, w2._publish_previews([_frame(301)])))
    tc = [
        asyncio.create_task(run_c("M", 0.150, 0.230)),
        asyncio.create_task(run_c("P", 0.950, p_delay_s)),
        asyncio.create_task(run_c("Q", 1.010, 0.100)),
    ]
    for i, (at_s, delay_s) in enumerate(holders):
        tc.append(asyncio.create_task(run_c(f"H{i}", at_s, delay_s)))
    results = await asyncio.gather(ta, tt, td, *tc)

    assert "M" in stats1["committed"] and "P" in stats1["committed"] and "Q" in stats1["committed"]
    assert len(stats1["committed"]) == 3 + len(holders)
    if b_mode == "ordinary":
        assert w1.preview_stats["published"] == 2
    else:
        assert [f["event_id"] for f in results[0]] == [101, 102]
    assert w2.preview_stats["published"] == 2
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert stats1["disconnects"] == 0 and stats2["disconnects"] == 0
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("slots", [1, 2, 4])
async def test_checker_7890722886_resumed_batch_urgent_u_and_b_succeed(
    monkeypatch, first_src, second_src, b_mode, slots
):
    """Checker #7890722886 item 2: resumed B and same-pool urgent U both succeed with all commits acked."""
    stats1 = {"sends": 0, "disconnects": 0, "committed": []}
    stats2 = {"sends": 0, "disconnects": 0}
    lock = PriorityLock()
    durations = {101: 0.120, 102: 0.150, 201: 0.080, 202: 0.300, 301: 0.900}

    async def h1(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats1["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=2.0)
    pool1.make_connection = lambda: _FakePoolConn(h1, stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=2.0)
    pool2.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        return [_frame(ev)]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    loop = asyncio.get_running_loop()
    t0 = loop.time()

    async def at(offset_s: float, coro):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        return await coro

    async def run_c(label: str, offset_s: float, delay_s: float):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        conn = await pool1.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool1.release(conn)

    async def prep_t():
        return [_frame(201)]

    async def prep_u():
        return [_frame(202)]

    if b_mode == "ordinary":
        ta = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(w1._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    tt = asyncio.create_task(at(0.005, w2._publish_previews([], prepare_frames=prep_t, refused=lambda *_: None)))
    td = asyncio.create_task(at(0.080, w2._publish_previews([_frame(301)])))
    tu = asyncio.create_task(at(0.230, w1._publish_previews([], prepare_frames=prep_u, refused=lambda *_: None)))
    tc = []
    for i in range(slots):
        tc.append(asyncio.create_task(run_c(f"W1_{i}", 0.150 + i * 0.010, 0.230)))
        tc.append(asyncio.create_task(run_c(f"W2_{i}", 0.980 + i * 0.010, 1.300)))
    results = await asyncio.gather(ta, tt, td, tu, *tc)

    if b_mode == "ordinary":
        assert w1.preview_stats["published"] == 3  # A1, B, U
    else:
        assert [f["event_id"] for f in results[0]] == [101, 102]
        assert w1.preview_stats["published"] == 1  # U
    assert w2.preview_stats["published"] == 2  # T, D
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert len(stats1["committed"]) == slots * 2
    assert stats1["disconnects"] == 0 and stats2["disconnects"] == 0
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("slots", [1, 2, 4])
async def test_checker_7890722886_resumed_batch_ordinary_b_succeeds(
    monkeypatch, first_src, second_src, b_mode, slots
):
    """Checker #7890722886 item 3: resumed B beats D and finishes before wave 2 commits."""
    stats1 = {"sends": 0, "disconnects": 0, "committed": []}
    stats2 = {"sends": 0, "disconnects": 0}
    lock = PriorityLock()
    durations = {101: 0.120, 102: 0.350, 201: 0.080, 301: 0.580}

    async def h1(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats1["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=2.0)
    pool1.make_connection = lambda: _FakePoolConn(h1, stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=2.0)
    pool2.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        return [_frame(ev)]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    loop = asyncio.get_running_loop()
    t0 = loop.time()

    async def at(offset_s: float, coro):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        return await coro

    async def run_c(label: str, offset_s: float, delay_s: float):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        conn = await pool1.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool1.release(conn)

    async def prep_t():
        return [_frame(201)]

    if b_mode == "ordinary":
        ta = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(w1._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    tt = asyncio.create_task(at(0.005, w2._publish_previews([], prepare_frames=prep_t, refused=lambda *_: None)))
    td = asyncio.create_task(at(0.080, w2._publish_previews([_frame(301)])))
    tc = []
    for i in range(slots):
        tc.append(asyncio.create_task(run_c(f"W1_{i}", 0.150 + i * 0.010, 0.370)))
        tc.append(asyncio.create_task(run_c(f"W2_{i}", 0.570 + i * 0.010, 1.100)))
    results = await asyncio.gather(ta, tt, td, *tc)

    if b_mode == "ordinary":
        assert w1.preview_stats["published"] == 2
    else:
        assert [f["event_id"] for f in results[0]] == [101, 102]
    assert w2.preview_stats["published"] == 2
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert len(stats1["committed"]) == slots * 2
    assert stats1["disconnects"] == 0 and stats2["disconnects"] == 0
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("slots,checkout_timeout_s", [(1, 1.0), (2, 1.0), (4, 2.0)])
async def test_checker_7890890500_same_pool_arrival_during_opposite_urgent(
    monkeypatch, first_src, second_src, b_mode, slots, checkout_timeout_s
):
    """Checker #7890890500: urgent U arriving on yielding feed during opposite-feed T evicts parked socket immediately."""
    stats1 = {"sends": 0, "disconnects": 0, "committed": []}
    stats2 = {"sends": 0, "disconnects": 0}
    done_order: list[int] = []
    lock = PriorityLock()
    durations = {101: 0.120, 102: 0.150, 201: 0.160, 202: 0.080, 203: 0.080, 204: 0.080}

    async def h1(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats1["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool1.make_connection = lambda: _FakePoolConn(h1, stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool2.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        done_order.append(ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        done_order.append(ev)
        return [_frame(ev)]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    loop = asyncio.get_running_loop()
    t0 = loop.time()

    async def at(offset_s: float, coro):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        return await coro

    async def run_c(label: str, offset_s: float, delay_s: float):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        conn = await pool1.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool1.release(conn)

    async def prep(ev):
        async def _p():
            return [_frame(ev)]
        return _p

    if b_mode == "ordinary":
        ta = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(w1._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    tt = asyncio.create_task(at(0.005, w2._publish_previews([], prepare_frames=await prep(201), refused=lambda *_: None)))
    tu = asyncio.create_task(at(0.180, w1._publish_previews([], prepare_frames=await prep(202), refused=lambda *_: None)))
    tv = asyncio.create_task(at(0.205, w2._publish_previews([], prepare_frames=await prep(203), refused=lambda *_: None)))
    tw = asyncio.create_task(at(0.230, w1._publish_previews([], prepare_frames=await prep(204), refused=lambda *_: None)))
    tc = [asyncio.create_task(run_c("C", 0.200, 0.045))]
    for i in range(slots - 1):
        tc.append(asyncio.create_task(run_c(f"H{i}", 0.020 + i * 0.010, 2.200)))
    results = await asyncio.gather(ta, tt, tu, tv, tw, *tc)

    assert sorted(done_order) == [101, 102, 201, 202, 203, 204]
    assert "C" in stats1["committed"]
    assert len(stats1["committed"]) == slots
    if b_mode == "settlement":
        assert [f["event_id"] for f in results[0]] == [101, 102]
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert stats1["disconnects"] == 0 and stats2["disconnects"] == 0
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
async def test_checker_7890890500_shared_1slot_pool_releases_immediately(
    monkeypatch, first_src, second_src, b_mode
):
    """Checker #7890890500: shared 1-slot pool never parks across yield; all previews and C finish."""
    stats = {"sends": 0, "disconnects": 0, "committed": []}
    done_order: list[int] = []
    lock = PriorityLock()
    durations = {101: 0.120, 102: 0.150, 201: 0.160, 202: 0.080, 203: 0.080, 204: 0.080}

    async def h(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool = aioredis.BlockingConnectionPool(max_connections=1, timeout=1.0)
    pool.make_connection = lambda: _FakePoolConn(h, stats)
    client = SimpleNamespace(connection_pool=pool)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        done_order.append(ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        done_order.append(ev)
        return [_frame(ev)]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis = w2._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: client)
    monkeypatch.setattr(w2, "_client", lambda: client)

    loop = asyncio.get_running_loop()
    t0 = loop.time()

    async def at(offset_s: float, coro):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        return await coro

    async def run_c():
        delay = (t0 + 0.200) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        conn = await pool.get_connection()
        try:
            await conn.send_command("COMMITTED", "C", 0.045)
            await conn.read_response()
        finally:
            await pool.release(conn)

    async def prep(ev):
        async def _p():
            return [_frame(ev)]
        return _p

    if b_mode == "ordinary":
        ta = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(w1._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    tt = asyncio.create_task(at(0.005, w2._publish_previews([], prepare_frames=await prep(201), refused=lambda *_: None)))
    tu = asyncio.create_task(at(0.180, w1._publish_previews([], prepare_frames=await prep(202), refused=lambda *_: None)))
    tv = asyncio.create_task(at(0.205, w2._publish_previews([], prepare_frames=await prep(203), refused=lambda *_: None)))
    tw = asyncio.create_task(at(0.230, w1._publish_previews([], prepare_frames=await prep(204), refused=lambda *_: None)))
    tc = asyncio.create_task(run_c())
    await asyncio.gather(ta, tt, tu, tv, tw, tc)

    assert sorted(done_order) == [101, 102, 201, 202, 203, 204]
    assert stats["committed"] == ["C"]
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert stats["disconnects"] == 0
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
async def test_checker_7890890500_second_handoff_completes_all_events(
    monkeypatch, first_src, second_src, b_mode
):
    """Checker #7890890500: 3-event batch across two independent-then-evicted handoffs completes all sends."""
    stats1 = {"sends": 0, "disconnects": 0, "committed": []}
    stats2 = {"sends": 0, "disconnects": 0}
    done_order: list[int] = []
    lock = PriorityLock()
    durations = {101: 0.120, 102: 0.150, 103: 0.100, 201: 0.160, 202: 0.080, 203: 0.160, 204: 0.080}

    async def h1(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats1["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=4, timeout=2.0)
    pool1.make_connection = lambda: _FakePoolConn(h1, stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=4, timeout=2.0)
    pool2.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        done_order.append(ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        done_order.append(ev)
        return [_frame(ev)]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    loop = asyncio.get_running_loop()
    t0 = loop.time()

    async def at(offset_s: float, coro):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        return await coro

    async def run_c(label: str, offset_s: float, delay_s: float):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        conn = await pool1.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool1.release(conn)

    async def prep(ev):
        async def _p():
            return [_frame(ev)]
        return _p

    if b_mode == "ordinary":
        ta = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102), _frame(103)]))
    else:
        ta = asyncio.create_task(w1._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
            {"ledger_op": "settle", "event_id": 103},
        ]))
    tt = asyncio.create_task(at(0.005, w2._publish_previews([], prepare_frames=await prep(201), refused=lambda *_: None)))
    tu = asyncio.create_task(at(0.180, w1._publish_previews([], prepare_frames=await prep(202), refused=lambda *_: None)))
    tv = asyncio.create_task(at(0.410, w2._publish_previews([], prepare_frames=await prep(203), refused=lambda *_: None)))
    tw = asyncio.create_task(at(0.580, w1._publish_previews([], prepare_frames=await prep(204), refused=lambda *_: None)))
    tc = [asyncio.create_task(run_c(f"H{i}", 0.020 + i * 0.010, 2.200)) for i in range(3)]
    results = await asyncio.gather(ta, tt, tu, tv, tw, *tc)

    assert sorted(done_order) == [101, 102, 103, 201, 202, 203, 204]
    assert len(stats1["committed"]) == 3
    if b_mode == "settlement":
        assert [f["event_id"] for f in results[0]] == [101, 102, 103]
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert stats1["disconnects"] == 0 and stats2["disconnects"] == 0
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("release_fails", [False, True])
async def test_parked_connection_cancellation_preserves_cancel_and_releases_once(
    monkeypatch, b_mode, release_fails
):
    """Cancelling a batch while parked over an independent yield releases once and keeps CancelledError."""
    stats1 = {"sends": 0, "disconnects": 0, "releases": 0}
    stats2 = {"sends": 0, "disconnects": 0}
    lock = PriorityLock()
    t_entered = asyncio.Event()
    t_release = asyncio.Event()
    sent: list[int] = []

    pool1 = aioredis.BlockingConnectionPool(max_connections=1, timeout=1.0)
    pool1.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats1)
    orig_release1 = pool1.release

    async def tracked_release1(conn):
        stats1["releases"] += 1
        await orig_release1(conn)
        if release_fails:
            raise OSError("simulated release error")

    pool1.release = tracked_release1
    pool2 = aioredis.BlockingConnectionPool(max_connections=1, timeout=1.0)
    pool2.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        sent.append(ev)
        if ev == 201:
            t_entered.set()
            await t_release.wait()
        else:
            await asyncio.sleep(0.050)
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        sent.append(ev)
        await asyncio.sleep(0.050)
        await call("EXEC", ev)
        return [_frame(ev)]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher("kalshi"), LiveBlendRefresher("polymarket")
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    async def prep_t():
        return [_frame(201)]

    if b_mode == "ordinary":
        ta = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(w1._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    await asyncio.sleep(0.010)
    tt = asyncio.create_task(w2._publish_previews([], prepare_frames=prep_t, refused=lambda *_: None))
    await asyncio.wait_for(t_entered.wait(), timeout=2.0)

    # Cancel A while it is parked over the independent opposite-feed urgent T.
    assert len(lock._parked) == 1
    ta.cancel()
    with pytest.raises(asyncio.CancelledError):
        await ta

    t_release.set()
    await tt

    assert sent == [101, 201]
    assert stats1["releases"] == 1
    assert lock._parked == []
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


# ── Call 527 lending regressions (Checker 301c8c62c1 Cases 1, 2a, 2b, 3) ────

@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("slots,checkout_timeout_s", [(2, 1.0), (4, 2.0)])
async def test_checker_301c8c62c1_case1_one_warm_feed_same_pool_t_and_u_succeed(
    monkeypatch, source, b_mode, slots, checkout_timeout_s
):
    """Checker 301c8c62c1 Case 1: one warm feed keeps parked socket for same-pool T, B, and U."""
    stats = {"sends": 0, "disconnects": 0, "committed": []}
    done_order: list[int] = []
    lock = PriorityLock()
    durations = {101: 0.120, 102: 0.590, 201: 0.080, 202: 0.100}

    async def h(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool.make_connection = lambda: _FakePoolConn(h, stats)
    client = SimpleNamespace(connection_pool=pool)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        done_order.append(ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        done_order.append(ev)
        return [_frame(ev)]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    worker = LiveBlendRefresher(source)
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    loop = asyncio.get_running_loop()
    t0 = loop.time()

    async def at(offset_s: float, coro):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        return await coro

    async def run_c(label: str, offset_s: float):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        conn = await pool.get_connection()
        try:
            await conn.send_command("COMMITTED", label, 1.350)
            await conn.read_response()
        finally:
            await pool.release(conn)

    async def prep(ev):
        async def _p():
            return [_frame(ev)]
        return _p

    if b_mode == "ordinary":
        ta = asyncio.create_task(worker._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(worker._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    tt = asyncio.create_task(at(0.005, worker._publish_previews([], prepare_frames=await prep(201), refused=lambda *_: None)))
    tu = asyncio.create_task(at(0.230, worker._publish_previews([], prepare_frames=await prep(202), refused=lambda *_: None)))
    tc = [asyncio.create_task(run_c(f"C{i}", 0.150 + i * 0.010)) for i in range(slots)]
    results = await asyncio.gather(ta, tt, tu, *tc)

    assert sorted(done_order) == [101, 102, 201, 202]
    assert len(stats["committed"]) == slots
    if b_mode == "settlement":
        assert [f["event_id"] for f in results[0]] == [101, 102]
    assert worker.preview_stats["publish_errors"] == 0
    assert stats["disconnects"] == 0
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("slots,checkout_timeout_s,p_delay_s,holders", [
    (2, 1.0, 0.650, [(0.160, 2.200)]),
    (4, 2.0, 1.750, [(0.160, 3.500), (0.170, 3.500), (0.180, 3.500)]),
])
async def test_checker_301c8c62c1_case2a_same_pool_t_keeps_committed_q(
    monkeypatch, first_src, second_src, b_mode, slots, checkout_timeout_s, p_delay_s, holders
):
    """Checker 301c8c62c1 Case 2a: same-pool T borrows parked socket so B beats cross-feed D and Q succeeds."""
    stats1 = {"sends": 0, "disconnects": 0, "committed": []}
    stats2 = {"sends": 0, "disconnects": 0}
    lock = PriorityLock()
    durations = {101: 0.120, 102: 0.590, 201: 0.080, 301: 0.700}

    async def h1(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats1["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool1.make_connection = lambda: _FakePoolConn(h1, stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool2.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        return [_frame(ev)]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    loop = asyncio.get_running_loop()
    t0 = loop.time()

    async def at(offset_s: float, coro):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        return await coro

    async def run_c(label: str, offset_s: float, delay_s: float):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        conn = await pool1.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool1.release(conn)

    async def prep_t():
        return [_frame(201)]

    if b_mode == "ordinary":
        ta = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(w1._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    tt = asyncio.create_task(at(0.005, w1._publish_previews([], prepare_frames=prep_t, refused=lambda *_: None)))
    td = asyncio.create_task(at(0.080, w2._publish_previews([_frame(301)])))
    tc = [
        asyncio.create_task(run_c("M", 0.150, 0.230)),
        asyncio.create_task(run_c("P", 0.950, p_delay_s)),
        asyncio.create_task(run_c("Q", 1.010, 0.100)),
    ]
    for i, (at_s, delay_s) in enumerate(holders):
        tc.append(asyncio.create_task(run_c(f"H{i}", at_s, delay_s)))
    results = await asyncio.gather(ta, tt, td, *tc)

    assert "M" in stats1["committed"] and "P" in stats1["committed"] and "Q" in stats1["committed"]
    assert len(stats1["committed"]) == 3 + len(holders)
    if b_mode == "settlement":
        assert [f["event_id"] for f in results[0]] == [101, 102]
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert stats1["disconnects"] == 0 and stats2["disconnects"] == 0
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("slots,checkout_timeout_s,p_delay_s,holders", [
    (1, 1.0, 0.650, []),
    (2, 1.0, 0.650, [(0.160, 2.200)]),
    (4, 2.0, 1.750, [(0.160, 3.500), (0.170, 3.500), (0.180, 3.500)]),
])
async def test_checker_301c8c62c1_case2b_uninitialized_other_client_keeps_q(
    monkeypatch, first_src, second_src, b_mode, slots, checkout_timeout_s, p_delay_s, holders
):
    """Checker 301c8c62c1 Case 2b: uninitialized other worker (_redis is None) never evicts parked socket."""
    stats1 = {"sends": 0, "disconnects": 0, "committed": []}
    stats2 = {"sends": 0, "disconnects": 0}
    lock = PriorityLock()
    durations = {101: 0.120, 102: 0.590, 201: 0.080, 301: 0.700}

    async def h1(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats1["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool1.make_connection = lambda: _FakePoolConn(h1, stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool2.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        return [_frame(ev)]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis = c1
    w2._redis = None  # intentionally uninitialized before lock acquisition
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    loop = asyncio.get_running_loop()
    t0 = loop.time()

    async def at(offset_s: float, coro):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        return await coro

    async def run_c(label: str, offset_s: float, delay_s: float):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        conn = await pool1.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool1.release(conn)

    async def prep_t():
        return [_frame(201)]

    if b_mode == "ordinary":
        ta = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(w1._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    tt = asyncio.create_task(at(0.005, w2._publish_previews([], prepare_frames=prep_t, refused=lambda *_: None)))
    td = asyncio.create_task(at(0.080, w2._publish_previews([_frame(301)])))
    tc = [
        asyncio.create_task(run_c("M", 0.150, 0.230)),
        asyncio.create_task(run_c("P", 0.950, p_delay_s)),
        asyncio.create_task(run_c("Q", 1.010, 0.100)),
    ]
    for i, (at_s, delay_s) in enumerate(holders):
        tc.append(asyncio.create_task(run_c(f"H{i}", at_s, delay_s)))
    results = await asyncio.gather(ta, tt, td, *tc)

    assert "M" in stats1["committed"] and "P" in stats1["committed"] and "Q" in stats1["committed"]
    assert len(stats1["committed"]) == 3 + len(holders)
    if b_mode == "settlement":
        assert [f["event_id"] for f in results[0]] == [101, 102]
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert stats1["disconnects"] == 0 and stats2["disconnects"] == 0
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("slots,checkout_timeout_s,p_delay_s,holders", [
    (1, 1.0, 0.650, []),
    (2, 1.0, 0.650, [(0.160, 2.200)]),
    (4, 2.0, 1.750, [(0.160, 3.500), (0.170, 3.500), (0.180, 3.500)]),
])
async def test_checker_301c8c62c1_case3_cancelled_same_pool_y_never_evicts_parked(
    monkeypatch, first_src, second_src, b_mode, slots, checkout_timeout_s, p_delay_s, holders
):
    """Checker 301c8c62c1 Case 3: cancelled same-pool urgent Y never evicts parked socket before service."""
    stats1 = {"sends": 0, "disconnects": 0, "committed": []}
    stats2 = {"sends": 0, "disconnects": 0}
    sent: list[int] = []
    lock = PriorityLock()
    durations = {101: 0.120, 102: 0.590, 201: 0.080, 299: 0.050, 301: 0.700}

    async def h1(args):
        if args and args[0] == "COMMITTED":
            label, delay_s = args[1], args[2]
            await asyncio.sleep(delay_s)
            stats1["committed"].append(label)
            return 1
        return [1, 0, ""]

    pool1 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool1.make_connection = lambda: _FakePoolConn(h1, stats1)
    pool2 = aioredis.BlockingConnectionPool(max_connections=slots, timeout=checkout_timeout_s)
    pool2.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        sent.append(ev)
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        sent.append(ev)
        await asyncio.sleep(durations[ev])
        await call("EXEC", ev)
        return [_frame(ev)]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)

    loop = asyncio.get_running_loop()
    t0 = loop.time()

    async def at(offset_s: float, coro):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        return await coro

    async def run_c(label: str, offset_s: float, delay_s: float):
        delay = (t0 + offset_s) - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)
        conn = await pool1.get_connection()
        try:
            await conn.send_command("COMMITTED", label, delay_s)
            await conn.read_response()
        finally:
            await pool1.release(conn)

    async def prep(ev):
        async def _p():
            return [_frame(ev)]
        return _p

    if b_mode == "ordinary":
        ta = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(w1._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    tt = asyncio.create_task(at(0.005, w2._publish_previews([], prepare_frames=await prep(201), refused=lambda *_: None)))
    td = asyncio.create_task(at(0.080, w2._publish_previews([_frame(301)])))
    ty = asyncio.create_task(at(0.169, w1._publish_previews([], prepare_frames=await prep(299), refused=lambda *_: None)))
    tc = [
        asyncio.create_task(run_c("M", 0.150, 0.230)),
        asyncio.create_task(run_c("P", 0.950, p_delay_s)),
        asyncio.create_task(run_c("Q", 1.010, 0.100)),
    ]
    for i, (at_s, delay_s) in enumerate(holders):
        tc.append(asyncio.create_task(run_c(f"H{i}", at_s, delay_s)))

    delay_cancel = (t0 + 0.186) - loop.time()
    if delay_cancel > 0:
        await asyncio.sleep(delay_cancel)
    ty.cancel()
    with pytest.raises(asyncio.CancelledError):
        await ty

    results = await asyncio.gather(ta, tt, td, *tc)

    assert 299 not in sent
    assert "M" in stats1["committed"] and "P" in stats1["committed"] and "Q" in stats1["committed"]
    assert len(stats1["committed"]) == 3 + len(holders)
    if b_mode == "settlement":
        assert [f["event_id"] for f in results[0]] == [101, 102]
    assert w1.preview_stats["publish_errors"] == 0
    assert w2.preview_stats["publish_errors"] == 0
    assert stats1["disconnects"] == 0 and stats2["disconnects"] == 0
    assert not lock.locked()
    assert len(pool1._in_use_connections) == 0
    assert len(pool2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
async def test_owner_cancelled_while_same_pool_borrower_active_releases_once(monkeypatch, b_mode):
    """Owner cancels immediately while borrowed; borrower finishes and releases the socket strictly once."""
    stats = {"sends": 0, "disconnects": 0, "releases": 0}
    lock = PriorityLock()
    u_entered = asyncio.Event()
    u_release = asyncio.Event()
    sent: list[int] = []

    pool = aioredis.BlockingConnectionPool(max_connections=1, timeout=1.0)
    pool.make_connection = lambda: _FakePoolConn(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats)
    orig_release = pool.release

    async def tracked_release(conn):
        stats["releases"] += 1
        await orig_release(conn)

    pool.release = tracked_release
    client = SimpleNamespace(connection_pool=pool)

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        sent.append(ev)
        if ev == 201:
            u_entered.set()
            await u_release.wait()
        else:
            await asyncio.sleep(0.050)
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        sent.append(ev)
        await asyncio.sleep(0.050)
        await call("EXEC", ev)
        return [_frame(ev)]

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    async def prep_u():
        return [_frame(201)]

    if b_mode == "ordinary":
        ta = asyncio.create_task(worker._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(worker._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    await asyncio.sleep(0.010)
    tu = asyncio.create_task(worker._publish_previews([], prepare_frames=prep_u, refused=lambda *_: None))
    await asyncio.wait_for(u_entered.wait(), timeout=2.0)

    # Owner is parked while same-pool urgent U actively holds the borrowed socket.
    assert len(lock._parked) == 1
    ta.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(ta, timeout=0.5)

    # Still held by U (not prematurely released while U is in flight).
    assert stats["releases"] == 0
    assert lock._parked == []
    assert len(pool._in_use_connections) == 1

    u_release.set()
    await tu

    assert sent == [101, 201]
    assert stats["releases"] == 1
    assert worker.preview_stats["publish_errors"] == 0
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0
