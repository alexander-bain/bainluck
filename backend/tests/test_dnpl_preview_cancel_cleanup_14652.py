"""#14652 (PR #16285): preserve CancelledError over DNPL cleanup OSErrors.

Leaves ``origin/master``'s exact ``asyncio.timeout(1)``, ``claim_lock``,
checkout ordering, and ``yield_to_urgent()`` semantics untouched (per
Checker ``cab6f17f6a`` and Coordinator ``CHANGES at b192a9fef7``).

Covers:
1. ``CancelledError`` preservation over ``connection.disconnect()`` ``OSError``,
   ``pool.release(connection)`` ``OSError``, and both together across
   ``publish``, ``settlement``, and ``retire_idle`` paths.
2. Chunked 9-event ``_publish_previews`` cancelled during chunk 1 with cleanup
   ``OSError`` never sends event 9.
3. Master-parity committed-delivery guard for Checker's ``cab6f17f6a`` case
   (700 ms feed-1 ordinary + 790 ms feed-2 settlement + ``0/1/3`` 3350 ms
   holders + ``P`` at +800 ms + ``Q`` at +900 ms across 1/2/4 slots, both feed
   directions -> ``Q`` and all committed replies succeed 100%).
4. Master-parity committed-delivery guards for Checker ``b192a9fef7`` Case 1
   (2 slots, ``Q`` succeeds) and Case 2 (2/4 slots, ``U`` succeeds with 0
   disconnects).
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


def _make_registry(lock: PriorityLock, execute_fn, *, prepare_fn=None, retire_fn=None):
    return SimpleNamespace(
        claim_lock=lock,
        ledger=True,
        epoch=1,
        authority=_make_authority(),
        is_halted=False,
        halt_reason=None,
        unclaimed=lambda _source: False,
        withdrawn=lambda _frame: False,
        sending=lambda _frame: None,
        execute=execute_fn,
        prepare=prepare_fn,
        prepare_retirements=retire_fn or prepare_fn,
    )


def _frame(event_id: int) -> dict:
    return {"event_id": event_id, "preview": {"kind": "blend", "epoch": 1}}


async def _frame_list(ev: int) -> list[dict]:
    return [_frame(ev)]


# ── 1. CancelledError preservation over disconnect() / release() OSError ────

@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["publish", "settlement", "retire_idle"])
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

    reg = _make_registry(lock, wait_forever, prepare_fn=wait_forever, retire_fn=wait_forever)
    worker = LiveBlendRefresher("kalshi")
    worker._redis = client
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(worker, "_client", lambda: client)

    if path == "publish":
        task = asyncio.create_task(worker._publish_previews([_frame(1)]))
    elif path == "settlement":
        task = asyncio.create_task(worker._prepare_ledger_previews([{"ledger_op": "settle", "event_id": 1}]))
    else:
        task = asyncio.create_task(
            worker._prepare_ledger_previews([{"ledger_op": "retire_idle", "event_id": 1, "send_before": 9999999999.0}])
        )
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


# ── 2. Master-parity committed-delivery guards ──────────────────────────────

def _make_parity_env(monkeypatch, first_src, second_src, slots, timeout_s, durations):
    stats1 = {"sends": 0, "disconnects": 0, "c_ack": []}
    stats2 = {"sends": 0, "disconnects": 0, "c_ack": []}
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
    return w1, w2, pool1, pool2, stats1, stats2, p_ack, p_disc, lock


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
@pytest.mark.parametrize("slots,timeout_s,p_delay_s", [(1, 1.0, 0.600), (2, 1.0, 0.600), (4, 2.0, 1.600)])
async def test_master_parity_checker_cab6f17f6a_long_lock_wait_settlement_preserves_q(
    monkeypatch, first_src, second_src, slots, timeout_s, p_delay_s
):
    """Checker cab6f17f6a: keeping master's combined timeout(1) on settlement preserves Q 100%."""
    dur = {101: 0.700, 201: 0.790}
    w1, w2, p1, p2, _s1, s2, _pa, _pd, lock = _make_parity_env(
        monkeypatch, first_src, second_src, slots, timeout_s, dur
    )
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    tasks = [
        asyncio.create_task(w1._publish_previews([_frame(101)])),
        asyncio.create_task(
            _at(t0, loop, 0.005, lambda: w2._prepare_ledger_previews([{"ledger_op": "settle", "event_id": 201}]))
        ),
        asyncio.create_task(_run_c(p2, t0, loop, "P", 0.800, p_delay_s)),
        asyncio.create_task(_run_c(p2, t0, loop, "Q", 0.900, 0.050)),
    ]
    for i in range(slots - 1):
        tasks.append(asyncio.create_task(_run_c(p2, t0, loop, f"H{i}", 0.020 + i * 0.010, 3.350)))
    await asyncio.gather(*tasks)

    assert "P" in s2["c_ack"] and "Q" in s2["c_ack"]
    assert len(s2["c_ack"]) == 2 + (slots - 1)
    assert not lock.locked()
    assert len(p1._in_use_connections) == 0 and len(p2._in_use_connections) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_src,second_src", [("kalshi", "polymarket"), ("polymarket", "kalshi")])
@pytest.mark.parametrize("b_mode", ["ordinary", "settlement"])
async def test_master_parity_checker_b192_case1_preserves_q_and_all_commits(
    monkeypatch, first_src, second_src, b_mode
):
    dur = {101: 0.120, 102: 0.150, 201: 0.080, 301: 0.700}
    w1, w2, p1, p2, s1, s2, pa, pd, lock = _make_parity_env(monkeypatch, first_src, second_src, 2, 1.0, dur)
    loop = asyncio.get_running_loop()
    t0 = loop.time()

    if b_mode == "ordinary":
        ta = asyncio.create_task(w1._publish_previews([_frame(101), _frame(102)]))
    else:
        ta = asyncio.create_task(w1._prepare_ledger_previews([
            {"ledger_op": "settle", "event_id": 101},
            {"ledger_op": "settle", "event_id": 102},
        ]))
    await asyncio.gather(
        ta,
        _at(t0, loop, 0.005, lambda: w1._publish_previews([], prepare_frames=lambda: _frame_list(201), refused=lambda *_: None)),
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
    w1, w2, p1, p2, s1, s2, pa, pd, lock = _make_parity_env(monkeypatch, first_src, second_src, slots, timeout_s, dur)
    loop = asyncio.get_running_loop()
    t0 = loop.time()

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
