"""#14652 (PR #16285 narrowed): independently safe budget separation and cancel preservation.

Preserves ``master``'s exact ``claim_lock`` / checkout ordering and
``yield_to_urgent()`` semantics (leaving ``PriorityLock`` contention
unresolved per Coordinator ``CHANGES at b192a9fef7``).

Covers:
1. ``_prepare_ledger_previews`` separates ``PREVIEW_PUBLISH_LOCK_WAIT_S`` from
   ``PREVIEW_PUBLISH_EXEC_TIMEOUT_S``, never calls ``_client()`` on a lock-wait
   timeout, keeps ``idle`` capacity retirement batches atomic, and checks
   ``_is_preview_authority_stopped`` before and after lock acquisition.
2. ``_publish_previews`` and ``_prepare_ledger_previews`` preserve incoming
   ``asyncio.CancelledError`` over ``OSError`` during ``connection.disconnect()``
   and ``pool.release(connection)`` (individually and together), stopping a
   chunked 9-event batch on chunk 1 instead of sending event 9.
3. Master-parity committed-delivery guards for Checker ``b192a9fef7`` Cases 1,
   2 (2 & 4 slots), and 3 (1, 2, 4 slots) on both ordinary publication and
   non-idle settlement paths (``100%`` committed acks, ``0`` disconnects on ``U``).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
import redis.asyncio as aioredis

from app.services.dnpl_authority import Authority
from app.tasks import live_blend_refresh
from app.tasks.live_blend_refresh import LiveBlendRefresher
from app.utils import blend_preview
from app.utils.preview_reservations import ReservationPolicy
from app.utils.priority_lock import PriorityLock


class _FakePoolConn:
    def __init__(self, handler, stats: dict, *, disconnect_exc=None):
        self._handler = handler
        self._stats = stats
        self._disconnect_exc = disconnect_exc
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
        if self._disconnect_exc is not None:
            raise self._disconnect_exc


def _make_pool(handler, stats: dict, max_connections: int = 1, *, disconnect_exc=None, timeout: float = 1.0):
    pool = aioredis.BlockingConnectionPool(max_connections=max_connections, timeout=timeout)
    pool.make_connection = lambda: _FakePoolConn(handler, stats, disconnect_exc=disconnect_exc)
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


def _make_registry(lock: PriorityLock, execute_fn, *, prepare_fn=None, retire_fn=None, halted=False):
    return SimpleNamespace(
        claim_lock=lock,
        ledger=True,
        epoch=1,
        authority=_make_authority(),
        is_halted=halted,
        halt_reason="stopped" if halted else None,
        unclaimed=lambda _source: False,
        withdrawn=lambda _frame: False,
        sending=lambda _frame: None,
        execute=execute_fn,
        prepare=prepare_fn,
        prepare_retirements=retire_fn or prepare_fn,
    )


def _frame(event_id: int) -> dict:
    return {"event_id": event_id, "preview": {"kind": "blend", "epoch": 1}}


# ── 1. _prepare_ledger_previews separated lock-wait and exec budgets ────────

@pytest.mark.asyncio
async def test_prepare_ledger_previews_separates_lock_wait_and_exec_budgets(monkeypatch):
    """A 0.75s lock wait still leaves a full execution budget for settlement."""
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_LOCK_WAIT_S", 1.0)
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_EXEC_TIMEOUT_S", 0.5)
    stats = {"sends": 0, "disconnects": 0}
    lock = PriorityLock()
    pool = _make_pool(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats)
    client = SimpleNamespace(connection_pool=pool)

    async def prepare_fn(items, call, pstats):
        await asyncio.sleep(0.30)  # 0.75s wait + 0.30s exec > 1.0s old combined limit
        return [_frame(items[0]["event_id"])]

    reg = _make_registry(lock, None, prepare_fn=prepare_fn)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    await lock.acquire()
    task = asyncio.create_task(worker._prepare_ledger_previews([{"ledger_op": "settle", "event_id": 1}]))
    await asyncio.sleep(0.75)
    lock.release()
    result = await task
    assert [f["event_id"] for f in result] == [1]
    assert worker.preview_stats["publish_errors"] == 0
    assert stats["disconnects"] == 0
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
async def test_prepare_ledger_previews_lock_wait_timeout_never_calls_client(monkeypatch):
    """Timing out waiting for claim_lock must not call _client() or check out a socket."""
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_LOCK_WAIT_S", 0.08)
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_EXEC_TIMEOUT_S", 1.0)
    lock = PriorityLock()
    client_calls = 0

    def fail_client():
        nonlocal client_calls
        client_calls += 1
        raise AssertionError("_client() must not be called on lock_wait timeout")

    reg = _make_registry(lock, None, prepare_fn=lambda *a: [])
    worker = LiveBlendRefresher("kalshi")
    worker._schedule_preview_authority_marker = lambda *_a: None
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", fail_client)

    await lock.acquire()
    try:
        result = await worker._prepare_ledger_previews([{"ledger_op": "settle", "event_id": 1}])
    finally:
        lock.release()
    assert result == []
    assert client_calls == 0
    assert worker.preview_stats["publish_errors"] == 1


@pytest.mark.asyncio
async def test_prepare_ledger_previews_keeps_idle_capacity_batch_atomic(monkeypatch):
    stats = {"sends": 0, "disconnects": 0}
    lock = PriorityLock()
    pool = _make_pool(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats)
    client = SimpleNamespace(connection_pool=pool)
    retire_batches: list[int] = []

    async def retire_fn(items, call, pstats):
        retire_batches.append(len(items))
        return [{"event_id": it["event_id"], "retired": True} for it in items]

    reg = _make_registry(lock, None, retire_fn=retire_fn)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    idle_items = [
        {"ledger_op": "retire_idle", "event_id": 1, "send_before": 9999999999.0},
        {"ledger_op": "retire_idle", "event_id": 2, "send_before": 9999999999.0},
    ]
    result = await worker._prepare_ledger_previews(idle_items)
    assert retire_batches == [2]
    assert len(result) == 2
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
async def test_prepare_ledger_previews_checks_authority_after_lock(monkeypatch):
    """Authority stopping while queued on claim_lock returns cleanly without checkout."""
    lock = PriorityLock()
    client_calls = 0

    def fail_client():
        nonlocal client_calls
        client_calls += 1
        raise AssertionError("_client() must not be called after authority stop")

    reg = _make_registry(lock, None, prepare_fn=lambda *a: [])
    worker = LiveBlendRefresher("kalshi")
    worker._schedule_preview_authority_marker = lambda *_a: None
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", fail_client)

    await lock.acquire()
    task = asyncio.create_task(worker._prepare_ledger_previews([{"ledger_op": "settle", "event_id": 1}]))
    await asyncio.sleep(0.02)
    reg.is_halted = True
    lock.release()
    assert await task == []
    assert client_calls == 0


# ── 2. CancelledError preservation over disconnect() / release() OSError ────

@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["publish", "settlement"])
@pytest.mark.parametrize("disc_fails,rel_fails", [(True, False), (False, True), (True, True)])
async def test_cancelled_error_preserved_over_cleanup_oserror(monkeypatch, path, disc_fails, rel_fails):
    stats = {"sends": 0, "disconnects": 0, "releases": 0}
    lock = PriorityLock()
    entered = asyncio.Event()
    disc_exc = OSError("disconnect boom") if disc_fails else None
    pool = _make_pool(lambda _a: asyncio.sleep(0, result=[1, 0, ""]), stats, disconnect_exc=disc_exc)
    orig_release = pool.release

    async def tracked_release(conn):
        stats["releases"] += 1
        await orig_release(conn)
        if rel_fails:
            raise OSError("release boom")

    pool.release = tracked_release
    client = SimpleNamespace(connection_pool=pool)

    async def wait_forever(*args, **kwargs):
        entered.set()
        await asyncio.sleep(5.0)

    reg = _make_registry(lock, wait_forever, prepare_fn=wait_forever)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    if path == "publish":
        task = asyncio.create_task(worker._publish_previews([_frame(1)]))
    else:
        task = asyncio.create_task(worker._prepare_ledger_previews([{"ledger_op": "settle", "event_id": 1}]))
    await asyncio.wait_for(entered.wait(), timeout=1.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert stats["disconnects"] == 1
    assert stats["releases"] == 1
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0


@pytest.mark.asyncio
async def test_chunked_publish_cancel_with_cleanup_oserror_never_sends_event_9(monkeypatch):
    """Cancelling chunk 1 while disconnect() and release() raise OSError stops before event 9."""
    monkeypatch.setattr(live_blend_refresh, "PREVIEW_PUBLISH_CHUNK", 1)
    stats = {"sends": 0, "disconnects": 0}
    seen: list[int] = []
    lock = PriorityLock()
    entered = asyncio.Event()
    pool = _make_pool(
        lambda _a: asyncio.sleep(0, result=[1, 0, ""]),
        stats,
        disconnect_exc=OSError("disconnect boom"),
    )
    orig_release = pool.release

    async def failing_release(conn):
        await orig_release(conn)
        raise OSError("release boom")

    pool.release = failing_release
    client = SimpleNamespace(connection_pool=pool)

    async def execute_fn(frames, call, ch, pstats, **kw):
        seen.extend(f["event_id"] for f in frames)
        if frames[0]["event_id"] == 1:
            entered.set()
            await asyncio.sleep(5.0)

    reg = _make_registry(lock, execute_fn)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    task = asyncio.create_task(worker._publish_previews([_frame(i) for i in range(1, 10)]))
    await asyncio.wait_for(entered.wait(), timeout=1.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert seen == [1]
    assert 9 not in seen
    assert not lock.locked()
    assert len(pool._in_use_connections) == 0


# ── 3. Master-parity committed-delivery guards (Checker b192a9fef7) ─────────

def _make_parity_env(monkeypatch, first_src, second_src, slots, timeout_s, durations):
    stats1 = {"sends": 0, "disconnects": 0, "c_ack": []}
    stats2 = {"sends": 0, "disconnects": 0, "c_ack": []}
    p_sent: list[int] = []
    p_ack: list[int] = []
    p_disc: list[int] = []
    lock = PriorityLock()

    def _pool(stats):
        async def _h(args):
            if args and args[0] == "COMMITTED":
                label, delay_s = args[1], args[2]
                await asyncio.sleep(delay_s)
                stats["c_ack"].append(label)
                return 1
            return [1, 0, ""]

        return _make_pool(_h, stats, max_connections=slots, timeout=timeout_s)

    pool1, pool2 = _pool(stats1), _pool(stats2)
    c1, c2 = SimpleNamespace(connection_pool=pool1), SimpleNamespace(connection_pool=pool2)

    async def execute_fn(frames, call, ch, pstats, **kw):
        for idx, frame in enumerate(frames):
            if idx:
                await lock.yield_to_urgent()
            ev = frame["event_id"]
            p_sent.append(ev)
            try:
                await asyncio.sleep(durations[ev])
                await call("EXEC", ev)
                p_ack.append(ev)
                pstats["published"] = pstats.get("published", 0) + 1
            except BaseException:
                p_disc.append(ev)
                raise

    async def prepare_fn(items, call, pstats):
        out = []
        for idx, item in enumerate(items):
            if idx:
                await lock.yield_to_urgent()
            ev = item["event_id"]
            p_sent.append(ev)
            try:
                await asyncio.sleep(durations[ev])
                await call("EXEC", ev)
                p_ack.append(ev)
                out.append(_frame(ev))
            except BaseException:
                p_disc.append(ev)
                raise
        return out

    reg = _make_registry(lock, execute_fn, prepare_fn=prepare_fn)
    w1, w2 = LiveBlendRefresher(first_src), LiveBlendRefresher(second_src)
    w1._redis, w2._redis = c1, c2
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(w1, "_client", lambda: c1)
    monkeypatch.setattr(w2, "_client", lambda: c2)
    return w1, w2, pool1, pool2, stats1, stats2, p_sent, p_ack, p_disc, lock


async def _run_c(pool, t0, loop, label, offset_s, delay_s):
    d = (t0 + offset_s) - loop.time()
    if d > 0:
        await asyncio.sleep(d)
    conn = await pool.get_connection()
    try:
        await conn.send_command("COMMITTED", label, delay_s)
        await conn.read_response()
    finally:
        await pool.release(conn)


async def _at(t0, loop, offset_s, fn):
    d = (t0 + offset_s) - loop.time()
    if d > 0:
        await asyncio.sleep(d)
    return await fn()


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
async def test_master_parity_checker_b192_case1_preserves_q_and_all_commits(
    monkeypatch, first_src, second_src, b_mode
):
    dur = {101: 0.120, 102: 0.150, 201: 0.080, 301: 0.700}
    w1, w2, p1, p2, s1, s2, _ps, pa, pd, lock = _make_parity_env(monkeypatch, first_src, second_src, 2, 1.0, dur)
    loop = asyncio.get_running_loop()
    t0 = loop.time()

    async def prep_t():
        return [_frame(201)]

    if b_mode == "ordinary":
        ta = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(w1._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    await asyncio.gather(
        ta,
        _at(t0, loop, 0.005, lambda: w1._publish_previews([], prepare_frames=prep_t, refused=lambda *_: None)),
        _run_c(p1, t0, loop, "X", 0.020, 0.635),
        _run_c(p2, t0, loop, "L", 0.020, 3.100),
        _at(t0, loop, 0.080, lambda: w2._publish_previews([_frame(301)])),
        _run_c(p2, t0, loop, "M", 0.420, 0.600),
        _run_c(p2, t0, loop, "Q", 0.480, 0.050),
    )
    assert "Q" in s2["c_ack"]
    assert len(s1["c_ack"]) + len(s2["c_ack"]) == 4
    assert 102 in pa and pd == []
    assert not lock.locked()
    assert len(p1._in_use_connections) == 0 and len(p2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("slots,timeout_s", [(2, 1.0), (4, 2.0)])
async def test_master_parity_checker_b192_case2_preserves_u_without_disconnect(
    monkeypatch, first_src, second_src, b_mode, slots, timeout_s
):
    dur = {101: 0.120, 102: 0.150, 201: 0.080, 301: 0.700, 401: 0.550}
    w1, w2, p1, p2, s1, s2, _ps, pa, pd, lock = _make_parity_env(monkeypatch, first_src, second_src, slots, timeout_s, dur)
    loop = asyncio.get_running_loop()
    t0 = loop.time()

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
    tasks = [
        ta,
        asyncio.create_task(_at(t0, loop, 0.005, lambda: w1._publish_previews([], prepare_frames=lambda: _frame_list(201), refused=lambda *_: None))),
        asyncio.create_task(_at(t0, loop, 0.080, lambda: w2._publish_previews([_frame(301)]))),
        asyncio.create_task(_run_c(p2, t0, loop, "M", 0.420, 0.600)),
        asyncio.create_task(_at(t0, loop, 0.960, lambda: w2._publish_previews([], prepare_frames=lambda: _frame_list(401), refused=lambda *_: None))),
    ]
    for i in range(slots - 1):
        tasks.append(asyncio.create_task(_run_c(p1, t0, loop, f"X{i}", 0.020 + i * 0.010, 0.635)))
        tasks.append(asyncio.create_task(_run_c(p2, t0, loop, f"L{i}", 0.020 + i * 0.010, 3.100)))
    await asyncio.gather(*tasks)
    assert 401 in pa and 401 not in pd
    assert len(s1["c_ack"]) + len(s2["c_ack"]) == 1 + 2 * (slots - 1)
    assert not lock.locked()
    assert len(p1._in_use_connections) == 0 and len(p2._in_use_connections) == 0


async def _frame_list(ev: int) -> list[dict]:
    return [_frame(ev)]


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
@pytest.mark.parametrize("slots,timeout_s", [(1, 1.0), (2, 1.0), (4, 2.0)])
async def test_master_parity_checker_b192_case3_preserves_q_and_all_commits(
    monkeypatch, first_src, second_src, b_mode, slots, timeout_s
):
    dur = {101: 0.590, 102: 0.250, 201: 0.750}
    w1, w2, p1, p2, s1, _s2, _ps, pa, _pd, lock = _make_parity_env(monkeypatch, first_src, second_src, slots, timeout_s, dur)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    p_delay = 1.300 if slots == 4 else 0.500
    q_at = 0.800 if slots == 4 else 0.950

    if b_mode == "ordinary":
        ta = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(w1._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    tasks = [
        ta,
        asyncio.create_task(_at(t0, loop, 0.005, lambda: w2._publish_previews([], prepare_frames=lambda: _frame_list(201), refused=lambda *_: None))),
        asyncio.create_task(_run_c(p1, t0, loop, "P", 0.700, p_delay)),
        asyncio.create_task(_run_c(p1, t0, loop, "Q", q_at, 0.100)),
    ]
    for i in range(slots - 1):
        tasks.append(asyncio.create_task(_run_c(p1, t0, loop, f"H{i}", 0.020 + i * 0.010, 3.500)))
    await asyncio.gather(*tasks)
    assert "Q" in s1["c_ack"]
    assert len(s1["c_ack"]) == 2 + (slots - 1)
    assert 201 in pa
    assert not lock.locked()
    assert len(p1._in_use_connections) == 0 and len(p2._in_use_connections) == 0
