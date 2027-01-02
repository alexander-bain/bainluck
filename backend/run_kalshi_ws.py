"""Entry point for WebSocket consumer dyno.

Runs Kalshi + Polymarket WebSocket consumers concurrently on a single dyno.
Both maintain persistent connections for real-time price updates and
settlement events.

WS_VENUE_PROCESSES=1 isolates the venues in two fresh Python processes within
the SAME dyno. Unset it to use the existing shared-loop path. The parent owns
no app clients and never respawns a child; Heroku retains dyno restart ownership.

Usage (Procfile):
    worker-ws: python3 run_kalshi_ws.py
"""

import argparse
import asyncio
import atexit
import gc
import logging
import os
import re
import signal
import sys
import time
from contextlib import contextmanager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("ws_runner")

#: Q504-b — how often the dyno says it is alive REGARDLESS of what either
#: consumer is doing. Two minutes: short enough that a wedge is named on the
#: same visit that noticed the symptom, long enough that the line cannot itself
#: become the flood it exists to survive.
HEARTBEAT_SECONDS = int(os.getenv("WS_HEARTBEAT_SECONDS", "120"))

#: The arms the heartbeat asserts about. Named as a constant, not derived from
#: whatever happens to have reported, so an arm that dies before its first
#: report is printed as NEVER REPORTED instead of quietly vanishing from the
#: line (gotcha #53 — an absence is not a response shape).
HEARTBEAT_ARMS = ("kalshi", "polymarket")

#: #10090 — allow existing final drains/session disposal to finish before the
#: platform's shutdown deadline. Escalation is ONLY for shutdown, not a watchdog.
SHUTDOWN_SECONDS = 25.0

#: #10090 — the heartbeat wakes this often to sample this process's loop.
#: Late wakes describe scheduling delay; they do not time an individual stamp.
LOOP_SAMPLE_SECONDS = 0.25


class LoopLoad:
    """#10090 — CPU and scheduling lag in this process since the last line.

    `cpu` is this process's CPU seconds over wall seconds (threads included, so
    it can pass 1.00). `lag` is how late a `LOOP_SAMPLE_SECONDS` sleep woke
    (p50 / p95 / max); it is a scheduling sample, not per-stamp latency. In
    venue mode each line describes that venue's process, not the whole dyno.

    `detail()` says WHEN, for the same window: the worst late wake's interval
    (when it was due → when it woke), how many generation-2 collections ran, and
    the longest collection pause with its generation and interval, plus their
    overlap measured on the monotonic clock. Wall times only locate the
    intervals in logs. Two disjoint maxima, or a slow window with other
    collections, prove nothing either way; only an overlap is a GC candidate.
    """

    def __init__(self, clock=time.monotonic, cpu=time.process_time, wall=time.time):
        self._clock, self._cpu, self._wall = clock, cpu, wall
        self._gc_started = None
        self._reset()

    def _reset(self):
        self._wall0, self._cpu0, self._lags = self._clock(), self._cpu(), []
        self._worst = None  # (lateness, due, woke), monotonic
        self._gen2 = 0
        self._gc_worst = None  # (pause, start, end, generation), monotonic

    def sample(self, lag, due=None, woke=None):
        lag = max(0.0, lag)
        self._lags.append(lag)
        if due is not None and (self._worst is None or lag > self._worst[0]):
            self._worst = (lag, due, woke)

    def on_gc(self, phase, info):
        """`gc.callbacks` hook: clock reads and one int; never keeps `info`,
        never raises into the collector."""
        try:
            if phase == "start":
                self._gc_started = self._clock()
                return
            started, self._gc_started = self._gc_started, None
            if started is None:
                return
            end, generation = self._clock(), info.get("generation")
            if generation == 2:
                self._gen2 += 1
            if self._gc_worst is None or end - started > self._gc_worst[0]:
                self._gc_worst = (end - started, started, end, generation)
        except Exception:
            return

    def detail(self):
        """The window's timing fields; read BEFORE `line()`, which resets."""
        offset = self._wall() - self._clock()

        def at(mono):
            ms = round((mono + offset) * 1000)
            return time.strftime("%H:%M:%S", time.gmtime(ms // 1000)) + f".{ms % 1000:03d}"

        parts = []
        if self._worst is None:
            parts.append("max_at=-")
        else:
            _lag, due, woke = self._worst
            parts.append(f"max_at={at(due)}-{at(woke)}Z")
        parts.append(f"gc2={self._gen2}")
        if self._gc_worst is None:
            parts.append("gc_max=-")
        else:
            pause, start, end, generation = self._gc_worst
            parts.append(
                f"gc_max={pause * 1000:.0f}ms gen={generation} gc_at={at(start)}-{at(end)}Z"
            )
            if self._worst is not None:
                overlap = max(0.0, min(self._worst[2], end) - max(self._worst[1], start))
                parts.append(f"gc_overlap={overlap * 1000:.0f}ms")
        return " ".join(parts)

    def line(self):
        wall = self._clock() - self._wall0
        cpu = (self._cpu() - self._cpu0) / wall if wall > 0 else 0.0
        lags = sorted(self._lags)
        n = len(lags)
        self._reset()
        if not n:
            return f"loop cpu={cpu:.2f} lag n=0"
        p50, p95 = lags[n // 2], lags[min(n - 1, int(n * 0.95))]
        return (
            f"loop cpu={cpu:.2f} lag p50={p50 * 1000:.0f}ms "
            f"p95={p95 * 1000:.0f}ms max={lags[-1] * 1000:.0f}ms n={n}"
        )


async def run_kalshi():
    from app.tasks.kalshi_ws import _run_kalshi_ws_consumer

    while True:
        try:
            result = await _run_kalshi_ws_consumer()
            logger.info("Kalshi WS returned: %s", result)
            if result and result.get("status") == "skipped":
                logger.warning("Kalshi WS: missing credentials, will retry in 5m")
                await asyncio.sleep(300)
                continue
            if result and result.get("status") == "no_markets":
                logger.info("Kalshi WS: no markets, retrying in 60s")
                await asyncio.sleep(60)
                continue
            if result and result.get("status") == "resubscribe":
                # Q460: a planned recycle so the slate can be re-read, not a
                # fault. Sleeping the error backoff here would blind the fast
                # lane for ten seconds out of every ten minutes for no reason.
                logger.info("Kalshi WS: refreshing subscription list")
                continue
        except Exception as e:
            logger.exception("Kalshi WS crashed: %s", e)
        await asyncio.sleep(10)


async def run_polymarket():
    from app.tasks.polymarket_ws import _run_polymarket_ws_consumer

    while True:
        try:
            result = await _run_polymarket_ws_consumer()
            logger.info("Polymarket WS returned: %s", result)
            if result and result.get("status") in ("no_markets", "no_asset_ids"):
                logger.info("Polymarket WS: no markets, retrying in 60s")
                await asyncio.sleep(60)
                continue
            if result and result.get("status") == "resubscribe":
                # Planned recycle (Q460), same as the Kalshi arm above.
                logger.info("Polymarket WS: refreshing subscription list")
                continue
        except Exception as e:
            logger.exception("Polymarket WS crashed: %s", e)
        await asyncio.sleep(10)


async def run_kalshi_shadow():
    """#836 Batch 2 (SHADOW): widened lifecycle-only grader, Redis-shadow only.
    Deploy-dark — does nothing until `bainluck:ws_shadow_enabled` is turned on;
    never writes is_winner (records verdicts to Redis for the comparison)."""
    from app.tasks.kalshi_ws import _run_kalshi_ws_shadow_consumer

    while True:
        try:
            result = await _run_kalshi_ws_shadow_consumer()
            if result and result.get("status") in ("shadow_disabled", "skipped"):
                await asyncio.sleep(300)  # flag off / no creds — re-check in 5m
                continue
        except Exception as e:
            logger.exception("Kalshi WS SHADOW crashed: %s", e)
        await asyncio.sleep(30)


async def run_polymarket_shadow():
    """#837 fast-follow (SHADOW): widened resolution-only grader, Redis-shadow
    only. Deploy-dark — does nothing until `bainluck:ws_shadow_enabled` is
    turned on; never writes is_winner (records verdicts to Redis for the
    source-agnostic comparison)."""
    from app.tasks.polymarket_ws import _run_polymarket_ws_shadow_consumer

    while True:
        try:
            result = await _run_polymarket_ws_shadow_consumer()
            if result and result.get("status") in ("shadow_disabled", "skipped"):
                await asyncio.sleep(300)  # flag off — re-check in 5m
                continue
        except Exception as e:
            logger.exception("Polymarket WS SHADOW crashed: %s", e)
        await asyncio.sleep(30)


async def heartbeat(arms=HEARTBEAT_ARMS):
    """Q504-b — one line per `HEARTBEAT_SECONDS`, from OUTSIDE both consumers.

    THE FAILURE THIS CLOSES. On 2026-09-01 `worker-ws` was reported dead: two
    attended log pulls showed no `app[worker-ws.1]` lines at all while
    `worker-realtime` flooded the shared buffer, and the socket was written off
    as wedged. A per-dyno pull proved the opposite — connected, 23,456 tickers,
    10,098 price updates in ten minutes. Hours of a P1 evening went to
    establishing which of "silent because dead" and "silent because evicted" was
    true, and the dyno had no way to answer.

    Every other log line on this process is emitted by an arm, which means the
    one state that most needs reporting — an arm stuck in a pre-subscribe await
    — is the one state that cannot report itself. This coroutine is a sibling of
    the arms under the same `gather`, so it keeps printing while they hang, and
    it prints an AGE per arm so a frozen-but-plausible phase is distinguishable
    from a live one.

    It never touches the sockets, never awaits anything but its own sleep, and
    swallows everything: a heartbeat that can take down the stream it watches is
    worse than no heartbeat (gotcha #42).
    """
    from app.tasks.ws_liveness import render

    started = time.monotonic()
    load = LoopLoad()
    # #10090: this heartbeat's own GC hook, for exactly its lifetime.
    on_gc = load.on_gc
    gc.callbacks.append(on_gc)
    try:
        while True:
            # #10090: the same interval, slept in short steps so each wake can be
            # timed. Always at least one await, so an interval of 0 still yields.
            deadline = time.monotonic() + HEARTBEAT_SECONDS
            while True:
                step = min(LOOP_SAMPLE_SECONDS, max(0.0, deadline - time.monotonic()))
                before = time.monotonic()
                await asyncio.sleep(step)
                woke = time.monotonic()
                load.sample(woke - before - step, before + step, woke)
                if time.monotonic() >= deadline:
                    break
            try:
                now = time.monotonic()
                timing = load.detail()
                logger.info(
                    "%s uptime=%ds %s %s",
                    render(arms, now), int(now - started), load.line(), timing,
                )
            except Exception:
                logger.exception("worker-ws heartbeat failed")
    finally:
        while on_gc in gc.callbacks:
            gc.callbacks.remove(on_gc)


def _arm_identity_changed_restart():
    """Register live `identity_changed` clean-exit controller without importing app DB."""
    try:
        from app.utils.dnpl_restart_signal import (
            FAILED_PRIMARY_ENV,
            IdentityChangedRestartController,
            is_stay_committed_latch,
            parse_failed_primary,
            register_identity_changed_controller,
        )

        raw_latch = os.getenv(FAILED_PRIMARY_ENV)
        controller = IdentityChangedRestartController(
            latched_failed_primary=parse_failed_primary(raw_latch),
            stay_committed=is_stay_committed_latch(raw_latch),
        )
        register_identity_changed_controller(controller)
        return controller, asyncio.create_task(controller.restart_event.wait())
    except Exception:
        logger.debug("Identity-changed restart controller unavailable", exc_info=True)
        return None, None


def _disarm_identity_changed_restart(controller) -> None:
    if controller is None:
        return
    try:
        from app.utils.dnpl_restart_signal import (
            get_identity_changed_controller,
            register_identity_changed_controller,
        )

        if get_identity_changed_controller() is controller:
            register_identity_changed_controller(None)
    except Exception:
        # Best-effort cleanup on shutdown; never block worker exit.
        pass


DNPL_STARTUP_REBIND_OFF_PREFIX = "DNPL_STARTUP_REBIND_OFF"
DNPL_STARTUP_REBIND_DISABLED_PREFIX = "DNPL_STARTUP_REBIND_DISABLED"
_REBIND_REASON_RE = re.compile(r"^[A-Za-z0-9_:-]{1,64}\Z")
_HEX40_RE = re.compile(r"[0-9a-fA-F]{40}")
_REBIND_OFF_STATUSES = {
    "error": "error",
    "refused": "refused",
    "uncertain": "uncertain",
}


def _sanitize_rebind_reason(raw: object) -> str:
    """Allow only short alphanumeric/token reason codes; drop URLs, IDs, and free text."""
    if not isinstance(raw, str):
        return "unspecified"
    if "://" in raw or "@" in raw or _HEX40_RE.search(raw):
        return "unspecified"
    if not _REBIND_REASON_RE.fullmatch(raw):
        return "unspecified"
    return raw


def _emit_startup_rebind_off(
    code: str,
    *,
    reason: object = "unspecified",
    latch_mode: str = "stay_committed",
) -> None:
    """Emit one stable, sanitized ERROR signal whenever startup leaves previews off."""
    safe_latch = latch_mode if latch_mode in ("stay_committed", "failed_primary") else "stay_committed"
    logger.error(
        "%s code=%s reason=%s latch=%s fallback_mode=committed_only",
        DNPL_STARTUP_REBIND_OFF_PREFIX,
        code,
        _sanitize_rebind_reason(reason),
        safe_latch,
    )


async def run_startup_auto_rebind():
    """#14652: run bounded startup DNPL rebind in a short-lived helper subprocess."""
    from app.utils.dnpl_restart_signal import (
        FAILED_PRIMARY_ENV,
        STAY_COMMITTED_SENTINEL,
    )

    has_db = bool(os.getenv("DATABASE_URL"))
    has_redis = bool(os.getenv("REDIS_URL"))
    if not (has_db and has_redis):
        if not has_db and not has_redis:
            missing_reason = "missing_database_and_redis_url"
        elif not has_db:
            missing_reason = "missing_database_url"
        else:
            missing_reason = "missing_redis_url"
        os.environ[FAILED_PRIMARY_ENV] = STAY_COMMITTED_SENTINEL
        _emit_startup_rebind_off("missing_config", reason=missing_reason, latch_mode="stay_committed")
        return None

    env = dict(os.environ)
    env.pop(FAILED_PRIMARY_ENV, None)
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.services.dnpl_auto_rebind",
            cwd=os.path.dirname(os.path.abspath(__file__)),
            stdout=asyncio.subprocess.PIPE,
            env=env,
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=20.0)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            os.environ[FAILED_PRIMARY_ENV] = STAY_COMMITTED_SENTINEL
            _emit_startup_rebind_off("timeout", reason="subprocess_timeout")
            return None
        if proc.returncode not in (0, None):
            os.environ[FAILED_PRIMARY_ENV] = STAY_COMMITTED_SENTINEL
            rc_token = f"exit_{abs(int(proc.returncode))}"
            _emit_startup_rebind_off("abnormal_exit", reason=rc_token)
            return None
        lines = [line.strip() for line in stdout.decode("utf-8", errors="replace").splitlines() if line.strip()]
        if not lines:
            os.environ[FAILED_PRIMARY_ENV] = STAY_COMMITTED_SENTINEL
            _emit_startup_rebind_off("missing_output", reason="empty_stdout")
            return None
        import json

        try:
            summary = json.loads(lines[-1])
        except ValueError:
            summary = None
        if not isinstance(summary, dict):
            os.environ[FAILED_PRIMARY_ENV] = STAY_COMMITTED_SENTINEL
            _emit_startup_rebind_off("malformed_output", reason="invalid_json")
            return None
        failed_primary = summary.get("failed_primary")
        status = summary.get("status")
        reason = summary.get("reason")
        if status == "disabled" or (status == "refused" and reason == "disabled_or_seed"):
            os.environ[FAILED_PRIMARY_ENV] = STAY_COMMITTED_SENTINEL
            logger.info(
                "%s reason=%s fallback_mode=committed_only",
                DNPL_STARTUP_REBIND_DISABLED_PREFIX,
                _sanitize_rebind_reason(reason or "disabled"),
            )
            return summary
        has_failed_primary = isinstance(failed_primary, str) and bool(failed_primary)
        if has_failed_primary:
            os.environ[FAILED_PRIMARY_ENV] = failed_primary
            latch_mode = (
                "stay_committed"
                if failed_primary == STAY_COMMITTED_SENTINEL
                else "failed_primary"
            )
            code = _REBIND_OFF_STATUSES.get(status, "unknown_status")
            _emit_startup_rebind_off(code, reason=reason, latch_mode=latch_mode)
            return summary
        if status not in ("bound", "noop"):
            os.environ[FAILED_PRIMARY_ENV] = STAY_COMMITTED_SENTINEL
            code = _REBIND_OFF_STATUSES.get(status, "unknown_status")
            _emit_startup_rebind_off(code, reason=reason, latch_mode="stay_committed")
            return summary
        os.environ.pop(FAILED_PRIMARY_ENV, None)
        return summary
    except Exception as exc:
        os.environ[FAILED_PRIMARY_ENV] = STAY_COMMITTED_SENTINEL
        _emit_startup_rebind_off("spawn_error", reason=type(exc).__name__)
        return None


async def main():
    logger.info("Starting WebSocket consumers (Kalshi + Polymarket + shadow)")
    controller, restart_task = _arm_identity_changed_restart()
    tasks = [
        asyncio.create_task(coro())
        for coro in (
            run_kalshi,
            run_polymarket,
            run_kalshi_shadow,
            run_polymarket_shadow,
            heartbeat,
        )
    ]
    wait_for = [*tasks, restart_task] if restart_task is not None else list(tasks)
    try:
        done, _ = await asyncio.wait(
            wait_for, return_when=asyncio.FIRST_COMPLETED,
        )
        if restart_task is not None and restart_task in done:
            logger.warning("WebSocket consumers draining and exiting after DNPL identity_changed")
            return
        for task in done:
            task.result()
    finally:
        for task in wait_for:
            if not task.done():
                task.cancel()
        await asyncio.gather(*wait_for, return_exceptions=True)
        _disarm_identity_changed_restart(controller)


@contextmanager
def _stop_signals(stop):
    """Repeated TERM/INT requests never recancel a consumer's final drain."""
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    try:
        yield
    finally:
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(signum)


async def run_venue(venue):
    """One production arm, its deploy-dark shadow, and its local heartbeat.

    Consumer retries and epoch handoff stay inside this process. Cancellation
    joins the existing final drain before the consumer disposes its engine.
    No engine, Redis socket or in-memory handoff is inherited from the parent.
    """
    if venue == "kalshi":
        arms = (run_kalshi, run_kalshi_shadow)
    elif venue == "polymarket":
        arms = (run_polymarket, run_polymarket_shadow)
    else:
        raise ValueError(f"unknown venue: {venue}")

    stop = asyncio.Event()
    _tune_gc_young_generation(venue)
    sampler = _start_cpu_sampler(venue)
    controller, restart_task = _arm_identity_changed_restart()
    with _stop_signals(stop):
        logger.info("Starting %s WebSocket process pid=%d", venue, os.getpid())
        tasks = [asyncio.create_task(arm()) for arm in arms]
        tasks.append(asyncio.create_task(heartbeat((venue,))))
        stopped = asyncio.create_task(stop.wait())
        wait_for = [*tasks, stopped]
        if restart_task is not None:
            wait_for.append(restart_task)
        try:
            done, _ = await asyncio.wait(
                wait_for, return_when=asyncio.FIRST_COMPLETED,
            )
            if restart_task is not None and restart_task in done:
                logger.warning(
                    "%s WebSocket process draining and exiting after DNPL identity_changed",
                    venue,
                )
                return
            if stopped not in done:
                for task in done:
                    task.result()  # propagate a failed arm; never silently lose it
                raise RuntimeError(f"{venue} WebSocket task returned unexpectedly")
        finally:
            # Signal handlers only set the event, so a second TERM while this
            # gather awaits a drain cannot cancel the drain again.
            for task in wait_for:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*wait_for, return_exceptions=True)
            _disarm_identity_changed_restart(controller)
            if sampler is not None:
                sampler.stop()


def _start_cpu_sampler(venue="polymarket"):
    """#10090 — each venue process's low-rate stack sampler, for THIS (the
    loop's, the main) thread: ``pm-cpu-sample`` lines from Polymarket,
    ``kalshi-cpu-sample`` from Kalshi (11/01: the Kalshi loop ran at 0.6 cpu
    with no line saying where). ON by default; ``PM_CPU_SAMPLER=0`` at process
    start leaves both off. A sampler that cannot start is logged and skipped:
    it never stops the venue."""
    try:
        from app.utils.loop_cpu_sampler import LoopCpuSampler

        prefix = "pm-cpu-sample" if venue == "polymarket" else f"{venue}-cpu-sample"
        sampler = LoopCpuSampler(prefix=prefix).start()
        if sampler is not None:
            # Every exit path, not only run_venue's finally: atexit runs before
            # interpreter shutdown resets SIGPROF to SIG_DFL under an armed timer.
            atexit.register(sampler.stop)
        return sampler
    except Exception:
        logger.exception("PM CPU sampler did not start")
        return None


#: #10090 — the young-generation threshold for a venue child. Production
#: 2026-10-30 23:27Z: both venue loops are CPU-saturated (Polymarket 0.97,
#: Kalshi 0.94); Polymarket ran 48 full collections in one heartbeat line and
#: Kalshi paused 211 ms in one. Generation 0's count is NET: a tracked
#: container freed by reference counting takes its allocation back off the
#: count, so a collection is triggered only by objects that are still alive
#: (or cyclic garbage) after this many allocations. A larger young generation
#: lets objects held across a few awaits (a flush chunk, a buffered quote) die
#: before they are promoted, so fewer promotions re-arm the full collection.
#: It is not free: each young collection walks the whole young generation on
#: the loop. Lab (lane1, Python 3.12, 1.5M long-lived objects, one cyclic
#: garbage per message): 700 -> one 125-166 ms full collection; 5,000 -> none,
#: young pauses <= 2.6 ms, total collector time no higher; 50,000 -> none, but
#: young pauses ~20-25 ms and total collector time about twice 700's.
WS_GC_GEN0_ENV = "WS_GC_GEN0"
WS_GC_GEN0_DEFAULT = 5_000


def _tune_gc_young_generation(venue):
    """Raise generation 0's threshold; the value set, or None if kept as is.

    ``WS_GC_GEN0=0`` keeps the interpreter's thresholds (the undo); another
    integer replaces the default. Older generations keep their thresholds.
    Never stops the venue.
    """
    raw = os.getenv(WS_GC_GEN0_ENV, "").strip()
    try:
        gen0 = int(raw) if raw else WS_GC_GEN0_DEFAULT
    except ValueError:
        logger.warning("%s=%r is not an integer; using %d",
                       WS_GC_GEN0_ENV, raw, WS_GC_GEN0_DEFAULT)
        gen0 = WS_GC_GEN0_DEFAULT
    try:
        if gen0 <= 0:
            logger.info("%s venue process: gc thresholds %s kept (%s=0)",
                        venue, gc.get_threshold(), WS_GC_GEN0_ENV)
            return None
        _, gen1, gen2 = gc.get_threshold()
        gc.set_threshold(gen0, gen1, gen2)
    except Exception:
        logger.exception("%s venue process: gc thresholds not changed", venue)
        return None
    logger.info("%s venue process: gc thresholds %s (%s)",
                venue, gc.get_threshold(), WS_GC_GEN0_ENV)
    return gen0


async def _join_children(children, waiters):
    """Stop once, join, and escalate only when the shutdown bound expires."""
    for child in children:
        if child.returncode is None:
            try:
                child.terminate()
            except ProcessLookupError:
                pass  # exited between returncode inspection and the signal
    if not waiters:
        return
    _, pending = await asyncio.wait(waiters, timeout=SHUTDOWN_SECONDS)
    if pending:
        logger.error("WebSocket child drain exceeded %.0fs; killing", SHUTDOWN_SECONDS)
        for child, waiter in zip(children, waiters):
            if waiter in pending and child.returncode is None:
                try:
                    child.kill()
                except ProcessLookupError:
                    pass
    await asyncio.gather(*waiters)


async def supervise_venues():
    """Exactly two exec children; any unexpected exit stops the whole dyno.

    The lightweight parent imports only stdlib. No respawn loop means a dead
    child's process-local stamp handoff is never mistaken for a normal epoch,
    and a replacement can never overlap a still-draining production copy.
    """
    stop = asyncio.Event()
    children, waiters = [], []
    with _stop_signals(stop):
        stopped = asyncio.create_task(stop.wait())
        try:
            for venue in HEARTBEAT_ARMS:
                child = await asyncio.create_subprocess_exec(
                    sys.executable, os.path.abspath(__file__), "--venue", venue,
                )
                children.append(child)
                waiters.append(asyncio.create_task(child.wait()))
                logger.info("Started %s child pid=%d", venue, child.pid)
            done, _ = await asyncio.wait(
                [*waiters, stopped], return_when=asyncio.FIRST_COMPLETED,
            )
            if stopped in done:
                return 0
            for waiter in done:
                if waiter.result() == 0:
                    logger.info("WebSocket child exited cleanly for restart; stopping sibling")
                    return 0
            logger.error("WebSocket child exited unexpectedly; stopping sibling")
            return 1
        finally:
            await _join_children(children, waiters)
            stopped.cancel()
            await asyncio.gather(stopped, return_exceptions=True)


async def entrypoint(venue=None):
    if venue is not None:
        await run_venue(venue)
        return 0
    await run_startup_auto_rebind()
    if os.getenv("WS_VENUE_PROCESSES") == "1":
        return await supervise_venues()
    await main()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venue", choices=HEARTBEAT_ARMS)
    sys.exit(asyncio.run(entrypoint(parser.parse_args().venue)))
