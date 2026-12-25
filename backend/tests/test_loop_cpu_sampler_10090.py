"""#10090: the PM venue process's low-rate stack sampler (`app/utils/loop_cpu_sampler.py`).

Real timers and signals on the pytest main thread (ITIMER_PROF on Linux, as in
production; ITIMER_REAL where a test judges attribution on macOS), the real
fold and line.
No venue, DB or Redis. Every test that starts a sampler stops it and puts the
process's SIGPROF handler and timer back.
"""

import asyncio
import logging
import os
import selectors
import signal
import socket
import sys
import threading
import time

import pytest

import run_kalshi_ws as runner
from app.utils import loop_cpu_sampler as mod
from app.utils.loop_cpu_sampler import IDLE, LoopCpuSampler


@pytest.fixture
def restore_sigprof():
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGPROF, signal.SIGALRM)}
    yield
    signal.setitimer(signal.ITIMER_PROF, 0)
    signal.setitimer(signal.ITIMER_REAL, 0)
    for sig, handler in previous.items():
        signal.signal(sig, handler if handler is not None else signal.SIG_DFL)


#: Tests that judge WHERE samples land use production's CPU timer on Linux
#: (CI). macOS notices an expired CPU timer only at the next syscall, so there
#: they use the wall-clock timer, as a rig on macOS does.
ATTRIBUTION_TIMER = signal.ITIMER_PROF if sys.platform == "linux" else signal.ITIMER_REAL


def _on():
    return True


def hot_three():
    x = 0
    for i in range(30000):
        x += i * i
    return x


def hot_one():
    x = 0
    for i in range(10000):
        x += i * i
    return x


def _burn(seconds, *steps):
    end = time.process_time() + seconds
    while time.process_time() < end:
        for step in steps:
            step()


def _rounds(seconds, *steps):
    """Run ``steps`` for about ``seconds`` of CPU with no syscall in the loop
    (a syscall per round would itself be a frame the samples could favour)."""
    per_round = sum(_cpu_per_call(step, calls=5) for step in steps)
    for _ in range(max(20, int(seconds / max(per_round, 1e-6)))):
        for step in steps:
            step()


def _deep(depth, seconds, *steps):
    if depth:
        return _deep(depth - 1, seconds, *steps)
    return _burn(seconds, *steps)


def _names(counts):
    return {code.co_name: n for code, n in counts.items()}


def test_real_timer_charges_cpu_to_the_function_that_spent_it(restore_sigprof):
    """The rejected thread designs read the selector, not the hot path: this is
    the property that makes the line worth reading."""
    sampler = LoopCpuSampler(interval_s=0.002, enabled=_on, timer=ATTRIBUTION_TIMER).start(thread=False)
    assert sampler is not None
    try:
        _rounds(1.0, hot_three, hot_one)
    finally:
        sampler.stop()
    counts = _names(sampler._window.self_counts)
    three, one = counts.get("hot_three", 0), counts.get("hot_one", 0)
    assert three + one >= 100, counts
    assert 0.6 <= three / (three + one) <= 0.9, counts  # 3:1 work, 0.75 expected
    assert signal.getitimer(ATTRIBUTION_TIMER) == (0.0, 0.0)


def _at_depth(depth, fn):
    return fn() if depth == 0 else _at_depth(depth - 1, fn)


SAMPLES_PER_BATCH = 4000  # about 0.1 s of CPU


def _cpu_per_sample(sampler, *, batches=5, calls=SAMPLES_PER_BATCH):
    """CPU seconds one sample costs on an 80-deep stack, timed over a batch.

    The handler's own stopwatch cannot judge this (#14508). It times some 25
    microseconds with a clock that on some runners moves in steps of 10 ms, and
    a sample arrives exactly when that clock moves: a shared runner charged 30
    samples 0.295 s, one whole step each. A batch is long beside a step, and the
    cheapest of five batches leaves out what the machine did in between.
    """

    def batch():
        me = sys._getframe()
        return _cpu_per_call(lambda: sampler._on_signal(sampler.signum, me), calls=calls)

    return min(_at_depth(80, batch) for _ in range(batches))


def test_sampler_costs_under_half_a_percent_at_10hz(restore_sigprof):
    """The cost bound at production's rate, on a deep stack: what one sample
    costs, times how many the real timer takes in a second of CPU."""
    # The price of a sample. Each call also re-arms the timer, as in production;
    # at this interval none of those timers goes off while the batch runs.
    priced = LoopCpuSampler(interval_s=600.0, enabled=_on).start(thread=False)
    try:
        cost = _cpu_per_sample(priced)
    finally:
        priced.stop()
    assert priced._window.errors == 0
    assert priced._window.n == 5 * SAMPLES_PER_BATCH  # every call was a whole sample

    # The rate: the real timer at production's interval.
    sampler = LoopCpuSampler(enabled=_on).start(thread=False)
    try:
        cpu0 = time.process_time()
        _deep(80, 3.0, hot_three)
        spent = time.process_time() - cpu0
    finally:
        sampler.stop()
    rate = sampler._window.n / spent
    assert 5 <= rate <= 20, (sampler._window.n, spent)  # ~10 per CPU second
    share = cost * rate
    assert share < 0.005, f"{share:.2%}: {cost * 1e6:.0f} us a sample, {rate:.1f} a second"

    # The thread's share: one line per window, built off the loop.
    t0 = time.thread_time()
    sampler.line()
    assert time.thread_time() - t0 < 0.05


def test_a_clock_that_moves_in_steps_does_not_change_the_price(restore_sigprof, monkeypatch):
    """The runner of #14508: every stopwatch reading lands on a 10 ms step, and
    the second reading inside the handler is always one step on."""
    real, step, reads = time.thread_time, 0.01, {"n": 0}

    def stepped():
        reads["n"] += 1
        return (int(real() / step) + reads["n"] % 2) * step

    sampler = LoopCpuSampler(interval_s=600.0, enabled=_on).start(thread=False)
    try:
        monkeypatch.setattr(time, "thread_time", stepped)
        cost = _cpu_per_sample(sampler)
    finally:
        monkeypatch.undo()
        sampler.stop()
    w = sampler._window
    assert w.handler_cpu / w.n > 0.004  # what the old test judged: a step a sample
    assert cost * 10 < 0.005


def test_a_sampler_that_costs_too_much_is_over_the_bound(restore_sigprof, monkeypatch):
    sampler = LoopCpuSampler(interval_s=600.0, enabled=_on).start(thread=False)
    fold = sampler.fold

    def slow(frame, window):
        fold(frame, window)
        end = time.thread_time() + 0.0008
        while time.thread_time() < end:
            pass

    monkeypatch.setattr(sampler, "fold", slow)
    try:
        assert _cpu_per_sample(sampler, batches=2, calls=100) * 10 > 0.005
    finally:
        sampler.stop()


def test_selector_wait_is_counted_as_select_not_a_hot_function():
    sampler = LoopCpuSampler(enabled=_on)
    selector = selectors.DefaultSelector()
    wake_r, wake_w = socket.socketpair()
    selector.register(wake_r, selectors.EVENT_READ)
    thread = threading.Thread(target=lambda: selector.select(timeout=5.0), daemon=True)
    thread.start()
    try:
        for _ in range(100):
            frame = sys._current_frames()[thread.ident]
            if frame.f_code.co_name == "select":
                break
            time.sleep(0.01)
        sampler.fold(frame)
        del frame
    finally:
        wake_w.send(b"x")
        thread.join(5)
        selector.close()
        wake_r.close()
        wake_w.close()
    w = sampler._window
    assert w.n == 1 and w.stage_counts == {IDLE: 1} and not w.self_counts


def _compiled(filename, source, scope):
    exec(compile(source, filename, "exec"), scope)
    return scope


def test_stage_is_the_outermost_match_and_marks_refresher_code_inside_it():
    sampler = LoopCpuSampler(enabled=_on)
    scope = {"sys": sys, "sampler": sampler}
    _compiled("/app/backend/app/tasks/live_blend_refresh.py",
              "def refresh():\n    sampler.fold(sys._getframe())\n", scope)
    _compiled("/app/backend/app/tasks/polymarket_ws.py",
              "def flush_prices():\n    refresh()\n"
              "def handle_price():\n    sampler.fold(sys._getframe())\n"
              "def helper():\n    sampler.fold(sys._getframe())\n", scope)
    scope["flush_prices"]()
    scope["handle_price"]()
    scope["refresh"]()
    scope["helper"]()
    assert sampler._window.stage_counts == {
        "flush+refresher": 1, "receive": 1, "refresher": 1, "other": 1,
    }
    line = sampler.line()
    assert "app/tasks/live_blend_refresh.py:refresh:1=" in line  # short path, def line
    assert "stages=[" in line and "flush+refresher=25.0" in line


def test_line_is_capped_at_8kb_names_every_field_and_resets():
    sampler = LoopCpuSampler(enabled=_on)
    scope = {"sys": sys, "sampler": sampler}
    source = "".join(
        f"def f{i}_{'x' * 200}():\n    sampler.fold(sys._getframe())\n" for i in range(400)
    )
    _compiled("/app/backend/app/tasks/polymarket_ws.py", source, scope)
    for i in range(400):
        for _ in range(1 + i % 7):
            scope[f"f{i}_{'x' * 200}"]()
    line = sampler.line(thread_cpu=0.0)
    assert len(line.encode()) <= mod.MAX_LINE_BYTES
    for field in ("pm-cpu-sample n=", " win=", " loop_cpu=", " proc_cpu=", " self_cpu=",
                  " err=0", " stages=[", " top_self=[", " top_cum=[", " top_line=["):
        assert field in line, field
    assert sampler._window.n == 0 and not sampler._window.self_counts


def test_disabled_off_main_or_taken_installs_nothing(restore_sigprof):
    before = signal.getsignal(signal.SIGPROF)
    assert LoopCpuSampler(enabled=lambda: False).start() is None
    assert LoopCpuSampler(enabled=lambda: 1 / 0).start() is None  # a raising switch is off
    assert signal.getsignal(signal.SIGPROF) is before

    result = []
    thread = threading.Thread(target=lambda: result.append(LoopCpuSampler(enabled=_on).start()))
    thread.start()
    thread.join(5)
    assert result == [None] and signal.getsignal(signal.SIGPROF) is before

    def theirs(signum, frame):
        pass

    signal.signal(signal.SIGPROF, theirs)
    assert LoopCpuSampler(enabled=_on).start() is None
    assert signal.getsignal(signal.SIGPROF) is theirs
    assert signal.getitimer(signal.ITIMER_PROF) == (0.0, 0.0)


def test_stopped_handler_stays_installed_inert_and_a_new_sampler_takes_it_over(restore_sigprof):
    first = LoopCpuSampler(interval_s=0.002, enabled=_on).start(thread=False)
    first.stop()
    n = first._window.n
    assert signal.getsignal(signal.SIGPROF) == first._on_signal  # never back to SIG_DFL
    assert signal.getitimer(signal.ITIMER_PROF) == (0.0, 0.0)
    first._on_signal(signal.SIGPROF, sys._getframe())
    assert first._window.n == n and signal.getitimer(signal.ITIMER_PROF) == (0.0, 0.0)

    second = LoopCpuSampler(interval_s=0.002, enabled=_on).start(thread=False)
    assert second is not None
    second.stop()


def test_fold_and_handler_never_raise():
    sampler = LoopCpuSampler(enabled=_on)
    sampler.fold(object())  # no f_code
    assert sampler._window.errors == 1
    sampler._active = True
    sampler._arm = lambda: 1 / 0
    sampler._on_signal(signal.SIGPROF, object())
    sampler._on_signal(signal.SIGPROF, None)


def test_thread_logs_one_line_per_window_and_reads_the_switch_at_each_boundary(restore_sigprof):
    lines, switch = [], {"on": True}

    class Capture(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    log = logging.getLogger("test_loop_cpu_sampler_10090")
    log.addHandler(Capture())
    log.setLevel(logging.INFO)
    sampler = LoopCpuSampler(
        interval_s=0.002, window_s=0.4, enabled=lambda: switch["on"], log=log,
        timer=ATTRIBUTION_TIMER,
    )
    assert sampler.start() is sampler
    try:
        deadline = time.monotonic() + 10
        while len(lines) < 2 and time.monotonic() < deadline:
            _burn(0.05, hot_three)
        assert len(lines) >= 2, lines
        assert all(line.startswith("pm-cpu-sample n=") for line in lines)
        assert "hot_three" in lines[-1]
        switch["on"] = False
        deadline = time.monotonic() + 10
        # Wait on the boundary itself: a one-shot timer also reads zero for the
        # instant between firing and the handler re-arming it.
        while sampler._active and time.monotonic() < deadline:
            _burn(0.05, hot_three)
        assert not sampler._active
        _burn(0.05, hot_three)  # any handler already in flight sees inactive
        assert signal.getitimer(ATTRIBUTION_TIMER) == (0.0, 0.0)  # disarmed at the boundary
        _burn(0.3, hot_three)
        logged = len(lines)
        time.sleep(1.0)
        assert len(lines) == logged  # off: no lines
        switch["on"] = True
        deadline = time.monotonic() + 10
        while len(lines) == logged and time.monotonic() < deadline:
            _burn(0.05, hot_three)
        assert len(lines) > logged  # re-armed at a later boundary
    finally:
        sampler.stop(join_timeout=5)


@pytest.mark.asyncio
@pytest.mark.parametrize("venue", ["kalshi", "polymarket"])
@pytest.mark.parametrize("fails", [False, True])
async def test_each_venue_starts_it_under_its_own_prefix_and_a_failure_never_stops_the_venue(
    monkeypatch, venue, fails,
):
    events = []
    prefixes = []

    class Fake:
        def __init__(self, **kwargs):
            prefixes.append(kwargs.get("prefix"))

        def start(self):
            if fails:
                raise RuntimeError("no sampler")
            events.append("start")
            return self

        def stop(self, join_timeout=None):
            events.append("stop")

    monkeypatch.setattr(mod, "LoopCpuSampler", Fake)
    registered = []
    monkeypatch.setattr(runner.atexit, "register", registered.append)
    callbacks = {}
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "add_signal_handler", lambda sig, cb: callbacks.update({sig: cb}))
    monkeypatch.setattr(loop, "remove_signal_handler", lambda sig: callbacks.pop(sig))
    running = asyncio.Event()

    async def held():
        running.set()
        await asyncio.Event().wait()

    for name in ("kalshi", "polymarket"):
        monkeypatch.setattr(runner, f"run_{name}", held)
        monkeypatch.setattr(runner, f"run_{name}_shadow", held)
    monkeypatch.setattr(runner, "heartbeat", lambda arms: held())
    task = asyncio.create_task(runner.run_venue(venue))
    await asyncio.wait_for(running.wait(), 1)
    callbacks[signal.SIGTERM]()
    await asyncio.wait_for(task, 1)
    expected = [] if fails else ["start", "stop"]
    assert events == expected
    # The lines stay apart: Polymarket's keeps its name, Kalshi's is its own.
    assert prefixes == [{"polymarket": "pm-cpu-sample", "kalshi": "kalshi-cpu-sample"}[venue]]
    # R2: stop also runs at interpreter exit, whatever path left run_venue.
    assert [f.__name__ for f in registered] == (["stop"] if expected else [])


def test_each_rearm_is_jittered_so_samples_cannot_alias_with_the_flush_cadence(monkeypatch):
    armed = []
    monkeypatch.setattr(mod.signal, "setitimer", lambda which, seconds: armed.append((which, seconds)))
    sampler = LoopCpuSampler(enabled=_on)
    for _ in range(200):
        sampler._arm()
    seconds = [s for _, s in armed]
    assert {w for w, _ in armed} == {signal.ITIMER_PROF}
    assert 0.05 <= min(seconds) < 0.06 and 0.14 < max(seconds) <= 0.15
    assert len(set(seconds)) > 150


@pytest.mark.parametrize("path, short", [
    ("/app/app/tasks/polymarket_ws.py", "app/tasks/polymarket_ws.py"),
    ("/tmp/wt/backend/app/tasks/polymarket_ws.py", "app/tasks/polymarket_ws.py"),
    ("/app/.heroku/python/lib/python3.11/site-packages/sqlalchemy/sql/base.py", "sqlalchemy/sql/base.py"),
    ("/app/.heroku/python/lib/python3.11/asyncio/base_events.py", "asyncio/base_events.py"),
    ("<frozen _collections_abc>", "<frozen _collections_abc>"),
])
def test_paths_are_short_on_heroku_and_locally(path, short):
    assert mod.short_path(path) == short


def _cpu_per_call(fn, calls=30):
    t0 = time.thread_time()
    for _ in range(calls):
        fn()
    return (time.thread_time() - t0) / calls


def _capture_hot_frame():
    def hot_three():
        return sys._getframe()

    return hot_three()


def _capture_syscall_decoy_frame():
    def syscall_decoy():
        os.getppid()
        return sys._getframe()

    return syscall_decoy()


@pytest.mark.parametrize("timer", [
    pytest.param(signal.ITIMER_PROF, id="prof"),
    pytest.param(signal.ITIMER_REAL, id="real"),
])
def test_samples_are_not_pulled_onto_the_frame_that_makes_syscalls(
    restore_sigprof, monkeypatch, timer
):
    """#13150: deterministic proof of the sampler's signal-attribution contract.

    Previously this test ran live 3 ms ``ITIMER_PROF`` loops on shared GitHub
    Actions Linux VMs (below Linux's 4 ms HZ tick) and compared median shares
    between separate bare-handler and sampler loops. Hypervisor vCPU-steal
    bursts on shared runners intermittently pushed the two loops >15 points
    apart (0.710 vs 0.927 on #13150) with zero sampler defect.

    Here we prove the sampler's actual contract deterministically for both
    ``ITIMER_PROF`` (``SIGPROF``) and ``ITIMER_REAL`` (``SIGALRM``):
    - ``start()`` installs ``_on_signal`` on the timer's exact signal;
    - delivering a mixed stream of real ``hot_three`` (94%) and
      ``syscall_decoy`` (6%) frames through ``_on_signal`` records the exact
      leaf-frame attribution with zero drift onto the syscall frame;
    - every signal re-arms the same one-shot timer with jitter in
      ``[0.5 * interval_s, 1.5 * interval_s]``, and ``stop()`` disarms it.
    """
    interval_s = 0.003
    armed: list[tuple[int, float]] = []

    def fake_setitimer(which, seconds, interval=0.0):
        armed.append((which, seconds))
        return (0.0, 0.0)

    monkeypatch.setattr(signal, "setitimer", fake_setitimer)

    sampler = LoopCpuSampler(interval_s=interval_s, enabled=_on, timer=timer).start(
        thread=False
    )
    assert sampler is not None
    expected_sig = mod.SIGNAL_OF_TIMER[timer]
    assert signal.getsignal(expected_sig) == sampler._on_signal

    hot_frame = _capture_hot_frame()
    decoy_frame = _capture_syscall_decoy_frame()
    try:
        for i in range(200):
            frame = decoy_frame if (i % 50) in (10, 25, 40) else hot_frame
            sampler._on_signal(expected_sig, frame)
    finally:
        sampler.stop()

    counts = _names(sampler._window.self_counts)
    hot = counts.get("hot_three", 0)
    decoy = counts.get("syscall_decoy", 0)
    assert hot == 188 and decoy == 12, counts
    assert hot / (hot + decoy) == pytest.approx(0.94, abs=1e-9)

    # First arm in start(), 200 re-arms in _on_signal(), final disarm (0) in stop().
    assert len(armed) == 202
    assert all(which == timer for which, _ in armed)
    for _, delay in armed[:-1]:
        assert 0.5 * interval_s <= delay <= 1.5 * interval_s
    assert armed[-1] == (timer, 0)


# ── R1 (latency's review of 32219d19): the walk crosses SQLAlchemy's greenlet ──
GREENLET_STAGES = (("flush", os.path.basename(__file__), frozenset({"flush_prices"})),)


def _orm_like_cpu(n):
    """Pure Python inside the greenlet, like ORM compile / row processing, with
    one hop back to the loop between halves, like a DB round trip."""
    from sqlalchemy.util import await_only

    s = 0
    for i in range(n):
        s += hash((i, str(i))) & 7
    await_only(asyncio.sleep(0))
    for i in range(n):
        s += hash((i, str(i))) & 7
    return s


def test_fold_inside_greenlet_spawn_reaches_the_stage_that_issued_it():
    from sqlalchemy.util import greenlet_spawn

    sampler = LoopCpuSampler(stages=GREENLET_STAGES, enabled=_on)

    async def flush_prices():
        await greenlet_spawn(lambda: sampler.fold(sys._getframe()))

    asyncio.run(flush_prices())
    assert sampler._window.stage_counts == {"flush": 1}, sampler._window.stage_counts
    assert "flush_prices" in _names(sampler._window.cum_counts)


def test_sqlalchemy_statement_cpu_is_charged_to_its_stage_not_other(restore_sigprof):
    """Half the flush's CPU runs inside ``greenlet_spawn`` (every AsyncSession
    statement does), half in plain coroutine code. Without the greenlet hop the
    first half read ``other`` (latency: flush=36.4 other=63.0)."""
    from sqlalchemy.util import greenlet_spawn

    async def flush_prices():
        end = time.process_time() + 2.0
        while time.process_time() < end:
            await greenlet_spawn(_orm_like_cpu, 20000)
            s = 0
            for i in range(20000):
                s += hash((i, str(i))) & 7
            await asyncio.sleep(0)

    sampler = LoopCpuSampler(
        stages=GREENLET_STAGES, interval_s=0.005, enabled=_on, timer=ATTRIBUTION_TIMER
    ).start(thread=False)
    assert sampler is not None
    try:
        asyncio.run(flush_prices())
    finally:
        sampler.stop()
    stages = dict(sampler._window.stage_counts)
    stages.pop(IDLE, None)
    total = sum(stages.values())
    assert total >= 100, stages
    assert stages.get("flush", 0) / total >= 0.9, stages
