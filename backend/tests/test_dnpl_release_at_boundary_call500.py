"""#14652 (Call 500 / Call 512): release-at-boundary for preview claim lock.

Ordinary multi-event ledger batches release their clean Redis socket and
``claim_lock`` at settled whole-event boundaries whenever an urgent receipt
preview is waiting, pausing (not resetting) their execution budget and
re-entering at the tail of the ordinary FIFO queue.

Covers:
1. Two ordinary events + two urgent arrivals + third urgent + ordinary waiter
   under a 1-socket ``BlockingConnectionPool`` with concurrent committed send.
2. Checker Case 1 (#14652#issuecomment-7880784332): reversed durations where
   ordinary ``D`` (30 ms) is shorter than continuation ``A2`` (280 ms).
3. Checker Case 2 (#14652#issuecomment-7880784332): three 210 ms groups with
   a new 700 ms urgent and 30 ms ordinary waiter at the start of groups 1 & 2.
4. Whole-event atomicity: a multi-frame event is never split.
5. Execution budget pauses while waiting and is NOT reset.
6. Cancellation during an uncertain Redis reply disconnects the socket, clears
   ``_redis``, releases ``claim_lock``, leaves zero in-use connections, and
   never replays.
7. Authority stop observed after a boundary yield halts remaining groups.
8. ``_prepare_ledger_previews`` separates lock-wait vs execution budgets,
   yields at settled event boundaries when urgent is waiting, and keeps
   ``idle`` capacity retirement batches atomic.
9. Both ``kalshi`` and ``polymarket`` behave identically.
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
async def test_checker_case_1_reversed_durations_finishes_all_waiters(monkeypatch):
    """Checker Case 1 (#14652#issuecomment-7880784332): D (30ms) and A2 (280ms) both finish."""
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

    assert worker.preview_stats["published"] == 6
    assert worker.preview_stats["publish_errors"] == 0
    assert stats["sends"] == 6
    assert stats["disconnects"] == 0
    assert stats["order"] == ["A1", "B", "C", "D", "A2", "F"]


@pytest.mark.asyncio
async def test_checker_case_2_three_groups_with_repeated_700ms_urgents(monkeypatch):
    """Checker Case 2 (#14652#issuecomment-7880784332): all 7 arrivals finish without errors."""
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

    assert worker.preview_stats["published"] == 7
    assert worker.preview_stats["publish_errors"] == 0
    assert stats["sends"] == 7
    assert stats["disconnects"] == 0
    assert stats["order"] == ["A1", "U1", "D1", "A2", "U2", "D2", "A3"]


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
async def test_checker_2slot_case_1_keeps_both_ordinary_events_waiter_and_committed(monkeypatch):
    """Checker 2-slot #1 (#16285#issuecomment-7888087834): A1, B, committed, A2, D all finish."""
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
    durations = {101: 0.120, 102: 0.050, 201: 0.710, 301: 0.360}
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
async def test_checker_2slot_case_2_keeps_a2_and_both_ordinary_waiters(monkeypatch):
    """Checker 2-slot #2 (#16285#issuecomment-7888087834): combined waiters ahead of A2 do not starve A2."""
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
    durations = {101: 0.100, 102: 0.025, 201: 0.240, 202: 0.240, 203: 0.240, 301: 0.170, 302: 0.170}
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
async def test_coordinator_settlement_preserves_both_frames_and_ordinary_publish(monkeypatch):
    """Coordinator finding (#16285#issuecomment-7888137019): settle 2x50ms + 550ms urgent + 650ms ordinary."""
    stats = {"sends": 0, "disconnects": 0, "order": []}
    lock = PriorityLock()

    async def handler(args):
        return [1, 0, ""]

    pool = _make_pool(handler, stats, max_connections=2)
    client = SimpleNamespace(connection_pool=pool)

    async def prepare_fn(items, call, pstats):
        ev = items[0]["event_id"]
        stats["order"].append(("settle", ev))
        await asyncio.sleep(0.050)
        return [_frame(ev)]

    async def execute_fn(frames, call, channel, pstats, **kwargs):
        ev = frames[0]["event_id"]
        stats["order"].append(("urgent" if ev == 201 else "ordinary", ev))
        await asyncio.sleep(0.550 if ev == 201 else 0.650)
        await call("EXEC", ev)
        pstats["published"] = pstats.get("published", 0) + 1

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    async def prep_urg():
        return [_frame(201)]

    t_settle = asyncio.create_task(worker._prepare_ledger_previews([
        {"ledger_op": "settle", "event_id": 1},
        {"ledger_op": "settle", "event_id": 2},
    ]))
    await asyncio.sleep(0.002)
    t_urg = asyncio.create_task(worker._publish_previews([], prepare_frames=prep_urg, refused=lambda *_: None))
    await asyncio.sleep(0.010)
    t_ord = asyncio.create_task(worker._publish_previews([_frame(301)]))
    settled, _, _ = await asyncio.gather(t_settle, t_urg, t_ord)

    assert [f["event_id"] for f in settled] == [1, 2]
    assert worker.preview_stats["published"] == 2
    assert worker.preview_stats["publish_errors"] == 0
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
