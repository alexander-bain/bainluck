"""
Celery tasks for background odds polling.

This module sets up periodic tasks to:
1. Fetch odds from The Odds API
2. Store events and snapshots in the database
3. Calculate probabilities

Tiered polling (optimized for 5M calls/month):
- Only polls sports with games starting within 6 hours
- Live games: Poll every 32 seconds
- Games starting in 0-2 hours: Poll every 60 seconds
- Games starting in 2-6 hours: Poll every 2 minutes
- No games in 6 hours: Don't poll that sport at all

Adaptive slowdown: If odds aren't changing, polling slows down automatically
to conserve API calls.

Estimated capacity: ~1.9 calls/second, ~166K calls/day.
"""

import asyncio
import logging
import os
from threading import Thread
from typing import Optional

import sentry_sdk
from celery import Celery
from celery.schedules import crontab
from celery.signals import worker_ready
from sentry_sdk.integrations.celery import CeleryIntegration

from app.tasks.base import run_async

# #2236: the live republish period is declared beside the live cache ceiling it
# has to stay under, not beside the beat that consumes it. See feed_cache.py.
from app.utils.feed_cache import FEED_LIVE_REPUBLISH_PERIOD_S

import time as _time

# ---------------------------------------------------------------------------
# Structured JSON logging for production (Heroku)
# ---------------------------------------------------------------------------
if os.getenv("DYNO"):
    from pythonjsonlogger import jsonlogger

    _json_handler = logging.StreamHandler()
    _json_handler.setFormatter(jsonlogger.JsonFormatter(
        fmt="%(asctime)s %(levelname)s %(name)s %(message)s",
        rename_fields={"asctime": "timestamp", "levelname": "level"},
    ))
    logging.root.handlers = [_json_handler]
    logging.root.setLevel(logging.INFO)

logger = logging.getLogger(__name__)


def _is_staged_futures_incomplete(exc: BaseException) -> bool:
    """Is this the calibration build's "banked progress, nothing to publish" signal?

    CAL-P040 (codex C283). Imported lazily and inside a guard for two reasons,
    both of which matter more than the tidiness of a module-scope import:

    * ``_tracked_run`` is the boundary for ~125 tasks. Only one of them can ever
      raise this type, so the cost belongs on the exception path, not on every
      task's import.
    * This runs while an exception is already in flight. An import that raised
      here would replace the real terminal with an ``ImportError`` — the failure
      mode is *losing the thing we came to record*. Returning ``False`` degrades
      to the previous behaviour (record a failure), which is wrong but honest.
    """
    try:
        from app.tasks.calibration_main_build import StagedFuturesIncomplete
    except Exception:  # noqa: BLE001 — see docstring: never mask the live exception
        return False
    return isinstance(exc, StagedFuturesIncomplete)


def _tracked_run(task_name: str, async_fn):
    """Run an async task and record its HONEST outcome in Redis.

    Queue 300H (#1515). This used to record a success for any invocation that
    returned without raising, which is how three calibration tasks reported
    ``health: healthy`` while producing nothing: a time-horizon build that
    returned ``horizons_done: 0/4`` every 6h, a price sweep that returned
    ``terminal: partial`` on every deadline-truncated run, and a coverage
    snapshot that swallowed its own exception and returned ``terminal:
    "failed"``. The returned summary was right there in every case; nothing
    read it.

    Now the summary is classified by the pure contract in
    ``app.utils.task_verdict`` and the verdict decides which counter moves:

    * ``complete``   → success, as before
    * ``partial``    → incomplete: no success, no escalation, never GREEN
    * ``failed``     → failure (returned, not thrown) → degraded immediately
    * ``unknown``    → authoritative: incomplete. Legacy (no terminal truth in
      the summary at all): recorded as a success exactly as before, but stamped
      ``unverified`` — the invocation returned, which is not proof of work.

    Enforcement is scoped to ``task_verdict.ENFORCED_TASKS`` — the four
    calibration adapters. Every other task classifies to a non-authoritative
    ``unknown`` and records exactly as it did before, because a ``status`` key
    means "no live games" or "nothing to backfill" in most of this codebase and
    reading it as a terminal would swap one false GREEN for thirty false REDs.

    Thrown exceptions keep their existing behaviour, with ONE named exception
    (CAL-P040, codex C283): :class:`~app.tasks.calibration_main_build.StagedFuturesIncomplete`
    is the calibration build's designed "units banked, nothing published" signal,
    and it was being counted as a thrown failure like anything else. See the
    handler below — that single miscount is why ``incompletes_24h`` sat at 0
    against ``consecutive_failures`` 201 while the clean partial path existed and
    worked.

    ``BaseException`` is now caught rather than ``Exception`` so a cancellation
    or a warm-shutdown kill records a terminal before propagating — an in-flight
    beat killed by a deploy used to vanish from both the ledger and the counters
    (r346).
    """
    from app.tasks.redis_state import (
        record_task_incomplete,
        record_task_label,
        record_task_started,
        record_task_success,
        record_task_failure,
        touch_worker_liveness,
    )
    from app.utils.task_verdict import (
        COMPLETE,
        FAILED,
        PARTIAL,
        UNKNOWN,
        describe_worker_shutdown,
        verdict_for,
    )

    # #1280 Item 3: every task run refreshes this worker generation's liveness so
    # the phase-heartbeat watchdog can tell a frozen marker owned by a live
    # generation (real wedge → RED) from one left by a dead/restarted generation
    # (stale → reconcile, no page). Best-effort; never blocks the task.
    touch_worker_liveness()
    # CAL-P024b: the FIRE is recorded here, before the work, because every other
    # counter in this function is written by a handler and a hard kill reaches
    # no handler. Without it "started 24 times and died 24 times" and "never
    # scheduled" are the same observation — which is how a memory kill was read
    # as a scheduling fault for a week. Fix the instrument before the patient.
    record_task_started(task_name)
    # LAT-P022 (#1609): remember which celery task name this metric label
    # belongs to. The beat schedule speaks `app.tasks.foo`; every counter in
    # this module is keyed by the short label passed to `_tracked_run`, and
    # nothing anywhere joined the two — which is why the only cadence-aware
    # health surface in the app (`_AUTOPILOT_BEATS`) is a hand-written list of
    # TWO of the 125 beat entries, with their cadences transcribed by hand and
    # free to drift from the schedule they describe. Recorded here, from the
    # live request, because this is the one place both names are known at once,
    # and a mapping observed from real runs cannot go stale the way a
    # transcribed one does.
    record_task_label(task_name)
    start = _time.monotonic()
    try:
        result = run_async(async_fn)
        duration_ms = (_time.monotonic() - start) * 1000
        # Extract summary from task result (most tasks return dicts)
        summary = result if isinstance(result, dict) else {"result": str(result)[:200]}
        verdict = verdict_for(task_name, result)

        if verdict.verdict == COMPLETE:
            record_task_success(
                task_name, duration_ms, summary,
                verdict=COMPLETE, verdict_reason=verdict.reason,
            )
        elif verdict.verdict == FAILED:
            # #2222: pass the summary. A RETURNED failure has one — it is the
            # task's own account of what it did — and it is the single most
            # useful thing an operator can read. Only the thrown path below has
            # nothing to pass, because there the result is the exception.
            record_task_failure(
                task_name, duration_ms,
                f"task returned a failed terminal ({verdict.reason})",
                verdict=FAILED, verdict_reason=verdict.reason,
                result_summary=summary,
            )
        elif verdict.verdict == UNKNOWN and not verdict.authoritative:
            # Legacy shape: preserve the pre-300H recording so ~100 tasks that
            # predate the contract keep a usable health surface, but say plainly
            # that nothing was verified.
            record_task_success(
                task_name, duration_ms, summary,
                verdict="unverified", verdict_reason=verdict.reason,
            )
        else:
            record_task_incomplete(
                task_name, duration_ms,
                verdict=verdict.verdict, verdict_reason=verdict.reason,
                result_summary=summary,
            )
        return result
    except BaseException as exc:  # noqa: BLE001 — cancellation must leave a terminal
        duration_ms = (_time.monotonic() - start) * 1000
        if _is_staged_futures_incomplete(exc):
            # CAL-P040, from codex C283's BLOCK on CAL-P038.
            #
            # CAL-P038 made the build STOP at a unit boundary and raise this
            # instead of letting Postgres cancel its last unit — its fix works.
            # But the type is raised, and every raise reached the generic handler
            # below, so the honest partial was recorded as a thrown failure at the
            # one boundary CAL-P038's unit tests stopped below. Production said so
            # plainly and for a long time: ``incompletes_24h`` **0** against
            # ``consecutive_failures`` **201**, with a ledger whose own terminal
            # already read ``cancelled``. Two boundaries, one event, two verdicts.
            #
            # This is not "an error we tolerate". ``StagedFuturesIncomplete``
            # documents itself as the one way this build stops that is neither a
            # bug nor a resource problem, and ``PhaseRunner.classify_failure``
            # already maps it to ``cancelled`` rather than ``failed`` so that "a
            # working build does not page anybody RED for doing exactly what it
            # was designed to do". Recording a failure here defeated that in the
            # only place an operator actually looks.
            #
            # Consequences worth stating, because they are visible in production
            # the moment this deploys:
            #   * ``incompletes_24h`` starts moving.
            #   * ``consecutive_failures`` FREEZES rather than climbing —
            #     ``record_task_incomplete`` deliberately leaves it alone. That is
            #     the counter no longer being lied to, NOT the build recovering.
            #     Nothing here makes a beat converge.
            #   * ``last_verdict`` becomes ``partial``, which keeps the task out
            #     of GREEN exactly as before. An incomplete build is still not a
            #     healthy one.
            summary = {
                "status": "incomplete",
                # ``cancelled`` is not decoration: it is in
                # ``task_verdict._TERMINAL_PARTIAL``, so this summary classifies
                # as PARTIAL if it is ever fed back through the contract. The two
                # paths cannot drift into disagreeing about the same event.
                "terminal": "cancelled",
                "reason": str(exc) or type(exc).__name__,
            }
            record_task_incomplete(
                task_name, duration_ms,
                verdict=PARTIAL, verdict_reason=type(exc).__name__,
                result_summary=summary,
            )
            # RETURN rather than re-raise, deliberately, and this is the one
            # judgement call in the change. Re-raising would move the counter
            # correctly and then mark the Celery task FAILURE and emit a Sentry
            # event for behaviour the design calls correct — reintroducing the
            # false RED one layer up from the one being removed. Nothing retries
            # this task and nothing reads its Celery state, so returning costs no
            # signal; the counters above carry the whole truth, and the ledger
            # (already written by the build before it raised) carries the detail.
            return summary
        if isinstance(exc, SystemExit):
            # CAL-P081 (#2052, #2007). A ``SystemExit`` reaching a task is the
            # RUNTIME tearing the worker down, never the task's own fault —
            # nothing in ``app/`` raises one. Recording it as a thrown failure is
            # #2052's false RED one layer up: ``consecutive_failures`` climbing
            # against a build that was working and got interrupted.
            #
            # On 2026-08-20 this task read ``consecutive_failures: 2`` with
            # ``last_error: "-241"`` — a bare ``str(exc)`` that names neither the
            # class nor the cause. Attribution took a manual cross-reference
            # against ``heroku releases``, twice; ``describe_worker_shutdown``
            # writes the half that was missing (the release and its age at the
            # instant of teardown) into the record, so the next one is
            # attributable from the record alone.
            #
            # RE-RAISED, unconditionally. A ``SystemExit`` that a handler
            # swallows is a worker that will not shut down, which is a far worse
            # bug than the one being fixed.
            record_task_incomplete(
                task_name, duration_ms,
                verdict=PARTIAL, verdict_reason=f"interrupted:{type(exc).__name__}",
                result_summary=describe_worker_shutdown(exc),
            )
            raise
        from app.tasks.bug_report_github import redact_email_addresses

        record_task_failure(
            task_name, duration_ms,
            redact_email_addresses(str(exc) or type(exc).__name__),
            verdict="thrown", verdict_reason=type(exc).__name__,
        )
        raise

# Redis URL from environment
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

# Handle Heroku Redis SSL (rediss:// URLs require ssl_cert_reqs=None)
broker_use_ssl = None
if REDIS_URL.startswith("rediss://"):
    import ssl
    broker_use_ssl = {
        "ssl_cert_reqs": ssl.CERT_NONE,
    }

# #1197: explicit TCP keepalive timers shared by the broker + result backend and
# the get_redis_client helpers (single source in config.py). Empty {} on platforms
# without TCP_KEEPIDLE (macOS CI) — redis-py then falls back to plain keepalive.
from app.tasks.config import socket_keepalive_options as _socket_keepalive_options
from app.tasks.result_retention import RESULT_EXPIRES_S as _RESULT_EXPIRES_S
from app.tasks.result_retention import apply_result_suppression as _apply_result_suppression

_KEEPALIVE_OPTS = _socket_keepalive_options()

# Create Celery app
celery_app = Celery(
    "bainluck",
    broker=REDIS_URL,
    backend=REDIS_URL,
)

# Celery configuration
celery_config = {
    "task_serializer": "json",
    "accept_content": ["json"],
    "result_serializer": "json",
    "timezone": "UTC",
    "enable_utc": True,
    "task_track_started": True,
    "task_time_limit": 300,  # 5 minute timeout
    "worker_prefetch_multiplier": 1,
    # Queue 300R Item 1: bound result residency explicitly. Celery's default is
    # 24h, and on a 50MB allkeys-lru instance a 24h result key is not "stored",
    # it is queued for eviction alongside everything else. Admin status polls
    # read a task_id while the operator is on the page, so an hour is generous.
    # The per-task half of this (suppressing results nothing can poll) is
    # applied after the beat schedule — see result_retention.py.
    "result_expires": _RESULT_EXPIRES_S,
    # ------------------------------------------------------------------------
    # Redis connection stability (#1197). The sustained TLS
    # `[SSL: UNEXPECTED_EOF_WHILE_READING]` ConnectionError volume (~135-180/24h,
    # firstSeen Feb) is Heroku-Redis idle-connection churn: the stacktrace lands
    # in celery/backends/redis.py `get()` → `connect_check_health` → TLS
    # `do_handshake`, i.e. a connection Heroku had idle-closed is being
    # re-established and the handshake EOFs. TCP keepalive keeps pooled
    # connections alive so they aren't idle-reaped (fewer reconnects = fewer
    # handshake EOFs), and a health-check interval makes redis-py proactively
    # PING+recycle a stale connection instead of failing on first reuse. Applied
    # to BOTH the broker and the result backend (the trace is the backend; the
    # sibling Sentry groups on the broker share the same root cause).
    "redis_socket_keepalive": True,          # result-backend TCP keepalive
    "redis_backend_health_check_interval": 25,
    "redis_socket_connect_timeout": 5,       # bound the handshake (was unbounded)
    # #1197 (r246 option a) — the pool/recycle tuning the #233 keepalive-alone
    # didn't deliver (churn rose 135→294/24h after it). Two levers:
    #   1) socket_keepalive_options: explicit TCP KEEPIDLE/INTVL/CNT so pooled
    #      connections are probed BEFORE Heroku's idle-reap window instead of dying
    #      on next reuse with a TLS EOF (bare socket_keepalive=True uses the ~2h OS
    #      default idle — longer than the reap, so it never helped). See config.py.
    #   2) retry_on_timeout + broker_connection_retry_on_startup: a transient
    #      handshake EOF/timeout retries transparently instead of surfacing as a
    #      ConnectionError. Applied to BOTH broker and result backend.
    "redis_retry_on_timeout": True,          # result-backend transient-error retry
    "broker_connection_retry_on_startup": True,
    "broker_connection_retry": True,
    "broker_transport_options": {
        "socket_keepalive": True,
        "socket_keepalive_options": _KEEPALIVE_OPTS,
        "health_check_interval": 25,
        "retry_on_timeout": True,
        # #12042 L-1 (worker audit §7.1 step 1, Alex 52-A): a worker that
        # consumes more than one queue BRPOPs them in its `--queues` order
        # every time, instead of rotating the queue that just delivered to the
        # back (kombu's default `round_robin`). Only `worker-background`
        # consumes multiple queues
        # (`discover_base,scout_nightly,freshness_warmers,background`); every
        # other worker reads one queue, so this changes nothing for them.
        "queue_order_strategy": "priority",
    },
    "result_backend_transport_options": {
        "socket_keepalive": True,
        "socket_keepalive_options": _KEEPALIVE_OPTS,
        "health_check_interval": 25,
        "retry_on_timeout": True,
    },
}

if broker_use_ssl:
    celery_config["broker_use_ssl"] = broker_use_ssl
    celery_config["redis_backend_use_ssl"] = broker_use_ssl

celery_app.conf.update(**celery_config)

# #1280 Item 3: refresh this worker generation's liveness on every Celery
# heartbeat, independent of task execution. This keeps the liveness key fresh
# even for a briefly-idle worker (so the phase-heartbeat watchdog never mis-reads
# a healthy generation as dead), and — because the heartbeat is emitted by the
# worker's main process, not the wedged task's event loop — it stays fresh during
# a genuine event-loop wedge, so a real stall still reads RED. Wrapped
# defensively: a signal-API change must never block worker startup.
try:  # pragma: no cover - signal wiring exercised by the worker, not unit tests
    from celery.signals import worker_heartbeat as _worker_heartbeat

    @_worker_heartbeat.connect
    def _refresh_worker_liveness(**_kwargs):
        try:
            from app.tasks.redis_state import touch_worker_liveness

            touch_worker_liveness()
        except Exception:
            pass
except Exception:  # pragma: no cover - defensive
    pass

# LAT-P039 (#1609, #1716): count the DELIVERY of every task here, in celery's
# own pre-run signal, rather than inside `_tracked_run`.
#
# `_tracked_run` is called BY THE TASK BODY, which means the only fires it can
# count are the ones a body decides to hand it — and a body decides that after
# its own gate has run. Two whole classes of task were therefore uncountable,
# and both read as a scheduling fault:
#
#   * A self-gating task (`poll_all_odds` -> `should_poll_now()`) returns before
#     `_tracked_run`, so its deliberate skips presented as missing fires. That
#     is the entirety of #1609's "the beat is firing at half its schedule": the
#     beat was firing at exactly 30.0s throughout.
#   * 30 of 117 beat-scheduled tasks never call `_tracked_run` at all, so they
#     never reached `record_task_label` and could not be joined to the schedule.
#     They are 30 of the 34 `unmapped` entries on the adherence surface (#1716).
#
# The signal sees every delivery of every task before any body runs, so neither
# class can hide from it, and — unlike a decorator or a base class — it cannot
# be forgotten when someone adds task 118. The label map is written here too,
# from the same request, so a task that never calls `_tracked_run` still joins.
#
# Wrapped defensively for the same reason as the heartbeat above: a signal-API
# change must never block worker startup, and observability must never be why a
# task fails to start.
#
# LAT-P043 (codex C-RV-1, #1802): `task_prerun` fires before every EXECUTION
# ATTEMPT, and two kinds of attempt are not a beat fire:
#
#   * A RETRY. `self.retry()` re-publishes the same task id from inside the
#     body, so a failing beat task manufactures up to `max_retries + 1`
#     deliveries out of one scheduled fire — inflating the denominator that
#     hides the missed schedule. `sync_sports`, `discover_events` and the 30s
#     `poll_all_odds` all retry, and `poll_all_odds` is the task the surface
#     exists to grade.
#   * An EAGER call. `task_always_eager` executes in-process with no broker and
#     no publication at all. Not enabled in production, but a local or test
#     run against a shared Redis would write schedule evidence for a fire that
#     never crossed a wire.
#
# Both are the same shape as the defect this counter was built to fix: a fact
# about the TASK read as a fact about the SCHEDULER. The residual boundary is
# named rather than papered over — a manual `.delay()` is indistinguishable
# from a beat publication at this signal, because celery beat stamps nothing on
# the message that says so. Deliveries are therefore "broker publications this
# process consumed, first attempt only", which is an upper bound on beat fires.
try:  # pragma: no cover - signal wiring exercised by the worker, not unit tests
    from celery.signals import task_prerun as _task_prerun

    @_task_prerun.connect
    def _record_delivery(sender=None, task=None, **_kwargs):
        try:
            from app.tasks.redis_state import (
                record_task_attempt,
                record_task_delivery,
                record_task_delivery_bucket,
                record_worker_code_alive,
            )

            # #5470: what CODE this worker is running, stamped first and
            # unconditionally. It is a fact about the PROCESS, not about the
            # task, so it must sit above every filter below — a retry and an
            # eager call are not beat fires, but neither makes this worker less
            # alive or its slug less true, and inheriting a predicate written
            # for the schedule question is how a census ends up measuring
            # something other than its subject. Throttled and worker-gated
            # inside the recorder.
            record_worker_code_alive()

            name = getattr(sender, "name", None) or getattr(task, "name", None)
            request = getattr(sender, "request", None)
            if request is None:
                request = getattr(task, "request", None)
            # #1501 item 2: the ATTEMPT is recorded first and unconditionally,
            # BEFORE the two schedule-semantics filters below. The two counters
            # answer different questions and must not share a predicate:
            # `deliveries` grades a SCHEDULE, so a retry is not a fire; the
            # lifecycle pair detects DEATH, and a retry that dies is a death.
            # Filtering it here would leave a terminal with no attempt and drive
            # the difference negative — which floors to zero and reads healthy.
            record_task_attempt(name)
            # An unreadable request must not silently zero the counter: the
            # count is the point, and losing it is worse than an upper bound.
            if request is not None:
                if (getattr(request, "retries", 0) or 0) > 0:
                    return
                if getattr(request, "is_eager", False):
                    return
            record_task_delivery(name)
            # LAT-P238 / CERT-1966 repair: the same delivery, counted a SECOND
            # time into the current wall-clock bucket. The 24h counter above is
            # unchanged and still owns the rate arm's numerator; this one exists
            # only so the emission count has a delivery count born in the same
            # 600s span to be divided by. The 24h counter cannot serve that at
            # any tolerance — it survives deploys by design and carries up to a
            # day of pre-change history, which is exactly what makes a quotient
            # against a counter created AT the change non-identifiable.
            #
            # Placed after `record_task_delivery` and behind the same two
            # filters, so the two delivery counts can never disagree about what
            # a delivery is.
            record_task_delivery_bucket(name)
        except Exception:
            # Observability must never be why a task fails to start. Swallowed
            # deliberately and without a log: this runs before every task body
            # in the system, so a noisy handler would be its own outage.
            pass
except Exception:  # pragma: no cover - defensive
    pass


# LAT-P238-EMIT-SIDE-COUNTER (#3268, #3251): the EMIT half, and the first
# counter in this file that observes the SCHEDULER instead of the worker.
#
# Every signal above is at-or-after delivery. That is why LAT-P238 could prove
# `prewarm_live_feed_shapes` was losing ~35% of its fires BEFORE delivery
# (`starts == deliveries` exactly, `self_gated_fires` +0, over 28.9 minutes) and
# then had to stop: a beat that never emitted and a broker that expired the
# message look identical from below the boundary. `before_task_publish` fires in
# the publishing process — the `scheduler` dyno for a beat entry — so it sits
# above it. See `redis_state.TASK_EMISSION_PREFIX` for the full argument.
#
# The two helpers below are module-level and pure ON PURPOSE. The signal block
# itself is `pragma: no cover` because it needs a live celery publish, and the
# message-shape logic is the part that can actually be wrong: celery's protocol
# 2 carries the task name and the retry count in `headers`, protocol 1 carries
# them in `body`, and getting the retry filter wrong in either direction breaks
# the comparison this counter exists for — an unfiltered retry manufactures a
# phantom broker loss, and over-filtering hides a real one.
def _published_task_name(sender, headers, body):
    """The celery task name of a publication, or ``None`` if unreadable.

    `before_task_publish` passes the name as `sender`, but only as a STRING —
    unlike `task_prerun`, where `sender` is the task object. Reading `.name` off
    it (the shape three signal handlers above this one use) silently yields
    `None` for every publication, which is the sort of copy-paste that leaves a
    counter reading zero and looking like a finding.
    """
    if isinstance(sender, str) and sender:
        return sender
    for source in (headers, body):
        if isinstance(source, dict):
            name = source.get("task")
            if isinstance(name, str) and name:
                return name
    # Last resort, and only that. Kept because losing the count outright is the
    # worse failure, but ordered LAST: on the shapes celery actually sends, a
    # `.name` that disagreed with `headers['task']` would be the retry/eager
    # bookkeeping disagreeing with the message, and the message is the thing
    # that was published.
    name = getattr(sender, "name", None)
    return name if isinstance(name, str) and name else None


def _published_retries(headers, body):
    """The retry count on a publication. ``0`` when it cannot be read.

    Defaulting to 0 — i.e. COUNT IT — rather than to "assume a retry" is the
    same call `_record_delivery` makes one signal up: an unreadable message must
    not silently zero the counter, because the count is the point and losing it
    is worse than an upper bound. The two sides must also default the same way,
    or an unreadable message would be emitted-but-not-delivered and read as
    broker loss.
    """
    for source in (headers, body):
        if isinstance(source, dict) and "retries" in source:
            try:
                return int(source.get("retries") or 0)
            except (TypeError, ValueError):
                return 0
    return 0


try:  # pragma: no cover - signal wiring needs a live publish, not a unit test
    from celery.signals import before_task_publish as _before_task_publish

    @_before_task_publish.connect
    def _record_emission(sender=None, headers=None, body=None, **_kwargs):
        try:
            from app.tasks.redis_state import record_beat_alive, record_task_emission

            # BEFORE the retry filter, and not subject to it. A retry is not a
            # beat fire — which is why the counter below skips it — but this is
            # a liveness stamp about the PROCESS, and a process is no less alive
            # for having published a retry. `record_beat_alive` is a no-op in
            # anything that is not a beat, so the only publisher it can describe
            # is the scheduler.
            record_beat_alive()

            if _published_retries(headers, body) > 0:
                return
            record_task_emission(_published_task_name(sender, headers, body))
        except Exception:
            # Swallowed for the same reason as the delivery handler above, and
            # more sharply: the publisher here is celery beat, so a raise would
            # take out the very scheduler this counter exists to grade.
            pass
except Exception:  # pragma: no cover - defensive
    pass

# #1501 item 2 (codex C-CERT-SENTRY-R2): the TERMINAL half of the lifecycle
# pair. `task_postrun` fires after the body returns or raises, for every task,
# with no cooperation from the body — so `attempts - terminals` is a death count
# that holds for the 30 tasks which never call `_tracked_run`, and for a child
# killed before it gets there. Without this half, the parent-side
# `WorkerLostError` that Sentry DROPS has no compensating observer at all: the
# drop was justified by `hard_kills_24h`, and that counter is written from
# inside `_tracked_run`, i.e. below the boundary where these deaths happen.
#
# See `redis_state.TASK_LIFECYCLE_PREFIX` for the two named residuals.
try:  # pragma: no cover - signal wiring exercised by the worker, not unit tests
    from celery.signals import task_postrun as _task_postrun

    @_task_postrun.connect
    def _record_terminal(sender=None, task=None, **_kwargs):
        try:
            from app.tasks.redis_state import record_task_terminal

            name = getattr(sender, "name", None) or getattr(task, "name", None)
            record_task_terminal(name)
        except Exception:
            pass
except Exception:  # pragma: no cover - defensive
    pass

# #12042: per-task memory on worker-background (``app.tasks.task_memory``): the
# child's RSS at start and end and its peak during the task, one line per task.
try:  # pragma: no cover - signal wiring exercised by the worker, not unit tests
    from celery.signals import task_postrun as _mem_postrun
    from celery.signals import task_prerun as _mem_prerun

    @_mem_prerun.connect
    def _task_memory_start(sender=None, task_id=None, **_kwargs):
        from app.tasks import task_memory

        task_memory.task_started(task_id)

    @_mem_postrun.connect
    def _task_memory_finish(sender=None, task_id=None, task=None, **_kwargs):
        from app.tasks import task_memory

        task_memory.task_finished(task_id, getattr(sender, "name", None) or getattr(task, "name", None))
except Exception:  # pragma: no cover - defensive
    pass

# =============================================================================
# Queue routing: realtime vs background vs heavy workers
#
# realtime (Standard-2X, concurrency=4):
#   High-frequency tasks driving user-visible live game data.
#   Never blocked by batch jobs.
#
# background (Standard-1X, concurrency=2):
#   Short (<300s) hourly/daily batch tasks and the merge drivers. Latency-
#   tolerant but must still fire promptly — so it must NOT share slots with
#   300s+ grinders. Memory budget: 2 × 200MB + ~100MB overhead ≈ 500MB, which
#   fits a 512MB Standard-1X *exactly*: concurrency here is a MEMORY bound, not
#   a preference, so "just raise it to 4" is a dyno upgrade, not a config edit.
#   NOTE (#233): the sentinels moved OFF background onto `heavy` — the ~40-beat,
#   2-slot queue was starving their morning fires (no_run_cached).
#
#   ⚠️ THE STANDING FACT ABOUT THIS QUEUE (#1609, measured LAT-P064/P065):
#   `warm_typeahead` runs 36.3s p50 against a 30s floor, i.e. it is
#   APPROXIMATELY ONE PERMANENTLY-OCCUPIED SLOT OF TWO. Background therefore has
#   ~ONE effective slot for ~40 beats. Anything multi-minute placed here does
#   not "share" the queue; it closes it. Price a new background beat against one
#   slot, never two.
#
# heavy (Standard-2X, concurrency=2):
#   ISOLATION LANE for the calibration precompute family — the user-facing
#   cache-warmers (precompute_calibration_main hourly, calibration_prices,
#   time_horizon, fair_fight, source_intelligence, coverage,
#   backfill_winners_status). These are 600s-class but latency-relevant: they
#   warm /calibration and the source dashboards. On a dedicated 2-slot worker
#   they can NEVER starve — at most 2-3 of them ever fire in the same minute
#   (only precompute_calibration_main is hourly; the rest are 6h and staggered
#   :00/:10/:15/:30), so 2 slots always suffice. This is the structural fix for
#   the recurring background-queue starvation (cal_price #183, then
#   time_horizon, then precompute_calibration_main #223) that per-task
#   minute-offset juggling could not durably solve.
#
#   Also here (#233): the 5 sentinels (flow/grid/horizon/settled daily
#   07:10-07:45 UTC + calibration weekly). They are daily and cheap (~5s
#   detect-only) — the antithesis of a slot-filler — but were dying as
#   no_run_cached on the congested background queue every morning (#232's
#   diagnosis). Their staggered daily fires never collide with the hourly
#   :15 precompute, so the 2 heavy slots absorb them without starving the
#   cache-warmers. Sentinels must fire PROMPTLY (they are alarms); heavy is
#   the only lane that guarantees a free slot at 07:10-07:45.
#
#   Also here since #1609 (LAT-P065): the three multi-minute BACKGROUND
#   residents. This REVERSES the #224-era pin below for exactly three tasks, on
#   today's numbers rather than on the shape of the old argument:
#
#     task                        p50      p95     cadence   duty (p50, 1 slot)
#     prediction_market_match    337.4s   699.4s   15 min    37.5%
#     poll_kalshi                320.2s   399.7s    2 h       4.4%
#     precompute_admin_link_rate  71.8s   122.2s   30 min     4.0%
#
#   Against the ~ONE effective background slot noted above, those three were
#   ~46% of everything background had — and `prediction_market_match` alone is
#   77.7% of a slot at p95, which is what actually produced the measured
#   `warm_typeahead` dispatch holes (five clean holes in 55.8 probe-free
#   minutes, one per 11.2 min; the warmer NOT RUNNING 30.0% of wall-clock).
#   They are latency-TOLERANT (a linkage pass and two cache warmers; no user
#   waits on any of them) and they were starving a latency-CRITICAL warmer, so
#   the #233 argument applies to them verbatim — it was simply never run on
#   these three.
#
#   Why heavy absorbs them: heavy is a **Standard-2X** (1 GB), not the
#   Standard-1X this comment claimed for months. 2 × 200MB children + overhead
#   is ~40% of its RAM, and it measured depth **0** while background sat at
#   **418**. Adding 45.9% of one slot to a 2-slot (200%) lane whose largest
#   resident is the hourly precompute_calibration_main leaves real margin.
#
#   🔶 REGISTERED COST, not hidden (ruling 050): `prediction_market_match` fires
#   :05/:20/:35/:50 and `precompute_calibration_main` at :15 can run to 19 min
#   (p95 1159s), so the 07:10-07:45 UTC sentinel window can now find both heavy
#   slots busy and DELAY a daily alarm by minutes. A delayed sentinel is not
#   #233's failure (that was `no_run_cached` — never running at all), and heavy
#   is the only lane where a delayed task still runs. If a sentinel is ever
#   observed missing rather than late, the remedy is heavy's concurrency (it has
#   the RAM headroom for 3), NOT sending these three back to background.
#
#   Deliberately STILL NOT here: the big backfills (backfill_winners 840s, the
#   kalshi/polymarket backfills 600-960s). They stay on `background` where they
#   have always lived — moving THEM here would fill both heavy slots for
#   ten-minute stretches and delay the hourly calibration warmer (observed live
#   during the #224 rollout). That observation was about the 600-960s class and
#   it still holds for the 600-960s class; it was never measured against the
#   300s class, and #1609 is what measured it.
#
# HEAVY membership rule: the calibration/precompute cache-warmer family + the
# 5 sentinels (#233) + the three multi-minute ex-background residents (#1609).
# Applied programmatically to both task_routes and the beat schedule's per-entry
# `options["queue"]` (beat options override task_routes, so both must agree —
# see the loop after the beat_schedule definition).
# =============================================================================

from kombu import Queue

#: #12042 L-1 (worker audit 2026-11-06 §7.1 step 1; Alex 52-A). Measured: 18 of
#: 47 base fires expired on the shared `background` queue (the audit; 134 runs in
#: 24 h against ~720 for a 2-minute beat, Speed's read). On its own lane, listed
#: first in `worker-background`'s `--queues`, the simulation completes 714 of 720
#: a day. It removes no load. The warmers it displaces served about 0 real
#: searches in 60 minutes. Revert = route it back to `background`.
DISCOVER_BASE_QUEUE = "discover_base"
SCOUT_NIGHTLY_QUEUE = "scout_nightly"
#: Priority lane for short-cadence user-facing Search & Related-Markets
#: freshness warmers, served on `worker-background` after `discover_base` and
#: `scout_nightly` and ahead of the general FIFO `background` backfill queue.
#: Measured live on 2026-12-25: `background` held 2,820 queued tasks while
#: `heavy` held 0, and 161/300 (54%) of `background`'s head were these warmers
#: queueing behind slow backfills and expiring before executing.
FRESHNESS_WARMERS_QUEUE = "freshness_warmers"
FRESHNESS_WARMERS_TASKS = frozenset(
    {
        "app.tasks.warm_typeahead",
        "app.tasks.warm_typeahead_gold_set",
        "app.tasks.warm_search_head",
        "app.tasks.flush_search_gin_pending_lists",
        "app.tasks.warm_related_futures",
    }
)

celery_app.conf.task_queues = [
    Queue("realtime", routing_key="realtime"),
    Queue("background", routing_key="background"),
    Queue("heavy", routing_key="heavy"),
    # #12042 L-1: the Discover base rebuild's own lane, served FIRST by
    # `worker-background` (see `queue_order_strategy` above and the Procfile).
    Queue(DISCOVER_BASE_QUEUE, routing_key=DISCOVER_BASE_QUEUE),
    # #13102: Nightly Fun Scout priority lane, served after `discover_base`
    # and before the general `background` FIFO backlog so 1:00 AM PT runs are
    # never starved for hours by overnight maintenance jobs. The Daily's AI
    # bots and its night-before check (#15273) ride it for the same reason.
    Queue(SCOUT_NIGHTLY_QUEUE, routing_key=SCOUT_NIGHTLY_QUEUE),
    # Short-cadence user-facing Search & Related-Markets freshness warmers,
    # served after `discover_base` and `scout_nightly` and before `background`.
    Queue(FRESHNESS_WARMERS_QUEUE, routing_key=FRESHNESS_WARMERS_QUEUE),
]

celery_app.conf.task_default_queue = "background"

celery_app.conf.task_routes = {
    # #12042 L-1: the Discover base rebuild runs on its own lane (above).
    "app.tasks.precompute_discover_candidate_base": {"queue": DISCOVER_BASE_QUEUE},
    # #13102: Nightly Fun Scout runs on its dedicated priority lane.
    "app.tasks.discover_fun_scout": {"queue": SCOUT_NIGHTLY_QUEUE},
    # #15273: the AI bots play on it too. On `background` their first night's run
    # waited hours behind the backlog, with players already on the day's cards.
    "app.tasks.play_guess_bots": {"queue": SCOUT_NIGHTLY_QUEUE},
    # #15273: so does the night-before check of tomorrow's cards. On `background` its
    # 03:25 and 05:25 UTC runs arrived about seven hours late, after the day had started.
    "app.tasks.precheck_tomorrow_guess_daily": {"queue": SCOUT_NIGHTLY_QUEUE},
    # Short-cadence Search & Related-Markets freshness warmers run ahead of
    # general `background` backfills on `worker-background`.
    "app.tasks.warm_typeahead": {"queue": FRESHNESS_WARMERS_QUEUE},
    "app.tasks.warm_typeahead_gold_set": {"queue": FRESHNESS_WARMERS_QUEUE},
    "app.tasks.warm_search_head": {"queue": FRESHNESS_WARMERS_QUEUE},
    "app.tasks.flush_search_gin_pending_lists": {"queue": FRESHNESS_WARMERS_QUEUE},
    "app.tasks.warm_related_futures": {"queue": FRESHNESS_WARMERS_QUEUE},
    # --- Realtime: live game data (30s-120s cycle) ---
    "app.tasks.poll_all_odds": {"queue": "realtime"},
    "app.tasks.poll_datagolf_inplay": {"queue": "realtime"},
    "app.tasks.poll_sport_odds": {"queue": "realtime"},
    "app.tasks.sync_espn_live_events": {"queue": "realtime"},
    "app.tasks.poll_live_prediction_markets": {"queue": "realtime"},
    # #10090 — the 30-second venue price poll. Dark by default
    # (`VENUE_POLL_30S_ENABLED`): off, a tick returns before Redis or the DB.
    "app.tasks.poll_venue_prices_30s": {"queue": "realtime"},
    "app.tasks.sync_mlb_win_probability": {"queue": "realtime"},
    "app.tasks.sync_statpal_livescores": {"queue": "realtime"},
    # #2867 / D59. On `realtime` for a correctness reason, not a cost one: the
    # link is what lets a live tennis card read its score line from StatPal, and
    # a match that starts unlinked shows the ESPN line until the next pass. A
    # background-queue cadence would mean the first game of every session is
    # served from the wrong source for as long as that queue is backed up.
    "app.tasks.link_tennis_statpal_fixtures": {"queue": "realtime"},
    # #2867 / D50. `background`, and the contrast with the line above is the
    # point: the tennis link is on `realtime` because a live card reads it, and
    # nothing reads the NFL stamp at all yet — it is dark by construction. Two
    # HTTP reads and one bounded query, hourly, is not realtime-queue work.
    "app.tasks.stamp_nfl_statpal_fixtures": {"queue": "background"},
    # #2867 / D50 step 3. Same reasoning as the NFL line above, and the same
    # queue: dark by construction, nothing reads either stamp.
    "app.tasks.stamp_nba_statpal_fixtures": {"queue": "background"},
    # #2927 Phase 2. `background`, and it stays there even once the hub reads
    # it: assembly converges a container that a reader hits through
    # `/api/containers/{slug}`, so no user is waiting on this pass. Two bounded
    # queries per anchor, six anchors, once an hour.
    "app.tasks.assemble_containers": {"queue": "background"},
    # #9935 C1. Same queue and same reasoning as `assemble_containers`: the
    # theme pass converges the snapshot a collection page reads, so no reader
    # waits on it, and the rebuild a correction sends is one container. Not a
    # heavy task (main app, not `bainluck-heavy`).
    "app.tasks.assemble_theme_collections": {"queue": "background"},
    "app.tasks.rebuild_theme_snapshot": {"queue": "background"},
    "app.tasks.refresh_kit_v1_real_sets_preview": {"queue": "background"},
    "app.tasks.refresh_awards_occasions": {"queue": "background"},
    "app.tasks.stamp_nhl_statpal_fixtures": {"queue": "background"},
    "app.tasks.stamp_mlb_statpal_fixtures": {"queue": "background"},
    "app.tasks.heartbeat": {"queue": "realtime"},
    # #10090 — the `events` GIN flush; reasoning at its beat entry.
    "app.tasks.flush_events_gin_pending_lists": {"queue": "realtime"},
    "app.tasks.transition_event_statuses": {"queue": "realtime"},
    # #7260. Declared rather than left to `task_default_queue` — a default is not
    # a decision. `background` and NOT `realtime`, where its sibling repairs run:
    # what it watches is a `commence_time` correction from a schedule source,
    # which is hours-scale, and it does a join plus a per-row twin screen that
    # has no business on a 60s beat. Idle cost is two indexed reads per 10 min.
    "app.tasks.revive_retired_future_starts": {"queue": "background"},
    # #14074 — pre-warm live and near-upcoming `/related-futures` slots on
    # `freshness_warmers` ahead of bulk `background` backfills.
    # (Explicitly routed in `FRESHNESS_WARMERS_TASKS` block above.)
    # #3765 (LAT-P179, Fable D51). BACK ON `realtime`, where #2236 (LAT-P101) put
    # it. D68-next (#3060, L1B-050) moved it to `heavy` on a real measurement;
    # this moves it back on another one, and the honest summary is that NEITHER
    # LANE HAS A FREE SLOT RESERVED FOR IT — it goes to whichever lane is measured
    # idle, and it will move again when that flips. The undo is this line plus the
    # beat literal, nothing else.
    #
    #     measured 2026-09-07 03:47Z, `GET /api/admin/celery/schedule-adherence`
    #     ------------------------------------------------------------------
    #     on `heavy` (now):        deliveries 187 / 628.4 expected = 0.30, `behind`
    #                              over a 25,137 s window. `heavy` is concurrency 2
    #                              and its two residents (precompute_calibration_main,
    #                              match_prediction_markets) hold both slots for
    #                              minutes at a time; a 40 s beat cannot start.
    #     the `realtime` co-tenants that D68-next disqualified this lane over:
    #                              poll_all_odds 0.99 on_schedule
    #                              sync_espn_live_events 0.98 on_schedule
    #                              poll_live_prediction_markets 0.97 on_schedule
    #                              sync_statpal_livescores 0.99 on_schedule
    #                              poll_datagolf_inplay 0.98 overruns
    #     `realtime` queue depth 0, and its worker read 1 of 4 slots active with
    #     0 reserved at the same minute.
    #
    # WHAT CHANGED SINCE D68-next, stated so this is not read as a reversal of its
    # reasoning: D68-next measured all four `realtime` co-tenants `overruns` with a
    # ~9.09-slot standing demand against 4. Four of five now grade `on_schedule`.
    # #3251's single-flight lease is what capped them at one copy each; that lease
    # was days old when D68-next measured and its effect is now in the numbers.
    #
    # WHY THIS IS SAFE TO DO ON ONE READING, when the file above says a snapshot is
    # not an occupancy series: the adherence ratios are a 2.6-HOUR window, not a
    # snapshot, and the move is guarded rather than assumed. The rail's cost is
    # bounded by construction (`_LIVE_PREWARM_HARD_LIMIT_S` < the 40 s period, a
    # 20 s pass budget, `expires` at exactly one period) so its worst case is <=0.5
    # of one slot, and this lane has 4. If live scores fall behind by >60 s the
    # move is reverted the same hour — see the LAT-P179 receipt.
    "app.tasks.prewarm_live_feed_shapes": {"queue": "realtime"},
    # #13606 Part 1: durable finished-game `/history` chart materialization.
    "app.tasks.materialize_finished_event_charts": {"queue": "background"},
    # #14002 Order #3 (517: A): stored raw-snapshot prefix cache for futures charts.
    "app.tasks.maintain_futures_chart_cache": {"queue": "background"},
    "app.tasks.fill_futures_chart_cache_scope": {"queue": "background"},
    # #13609: one league's championship grid, rebuilt behind a reader.
    "app.tasks.refresh_playoff_grid": {"queue": "background"},
    # #16744: pin bulk >=360s background jobs explicitly to `background` so no
    # manual dispatch or schedule refactor can drift onto a priority warmer lane.
    "app.tasks.backfill_winners": {"queue": "background"},
    "app.tasks.collapse_snapshots": {"queue": "background"},
    "app.tasks.audit_canonical_keys": {"queue": "background"},
    "app.tasks.audit_prediction_market_links": {"queue": "background"},
    "app.tasks.audit_related_futures": {"queue": "background"},
    "app.tasks.poll_polymarket_markets": {"queue": "background"},
    "app.tasks.compute_game_moments": {"queue": "background"},
    "app.tasks.recategorize_other": {"queue": "background"},
    # --- Everything else routes to background (default queue) ---
    # --- 600s-class grinders route to `heavy` (applied below) ---
}

# The big backfills + fast tasks stay on `background` (their historical home).
# Listed here for documentation / the guard test: these must NOT leak onto the
# heavy calibration lane, or they'd fill its 2 slots and re-starve the hourly
# /calibration warmer (observed live during the #224 rollout). Backfill-vs-fast
# contention on background was never the reported problem.
_HEAVY_KEEP_ON_BACKGROUND = {
    # NOTE (#1609, LAT-P065): match_prediction_markets and poll_kalshi_markets
    # were pinned here and MOVED TO HEAVY. They were 337.4s and 320.2s p50 on a
    # queue with ~one effective slot, and they were the measured cause of the
    # `warm_typeahead` dispatch holes. See the routing comment block above.
    "app.tasks.merge_duplicate_events",     # matching pipeline
    "app.tasks.merge_degenerate_combat_events",
    # NOTE: the 5 sentinels moved to HEAVY_TASKS (Queue #233) — see below.
    # the big backfills — deliberately NOT on heavy (see comment above)
    "app.tasks.backfill_winners",
    "app.tasks.backfill_kalshi_candlestick",
    "app.tasks.backfill_kalshi_history",
    "app.tasks.kalshi_cliff_drain",
    "app.tasks.reconcile_unanchored_events",
    "app.tasks.backfill_kalshi_settled",
    # CAL-P998 / D47 (#2771). Same family and the same reason: a bounded venue
    # sweep whose per-run wall time is measured in minutes. It goes here rather
    # than on `heavy` because `heavy` has 2 slots reserved for the calibration
    # lane, and a date sweep must never be able to starve the hourly
    # /calibration warmer.
    "app.tasks.sweep_kalshi_resolution_window",
    "app.tasks.backfill_kalshi_trades",
    "app.tasks.backfill_kalshi_volume",
    "app.tasks.backfill_polymarket_history",
    "app.tasks.backfill_polymarket_winners",
    # live/035 — same family: a multi-minute network sweep over an EXPIRING
    # population (Kalshi purges a settled market's candlesticks at ~47-86 days).
    "app.tasks.backfill_event_chart_history",
    "app.tasks.backfill_thin_event_charts",
    # live/059 — the outright-chart sibling of the two above. Same family: a
    # multi-minute paced network sweep, this one over tier-1 winner FIELDS
    # rather than games, filling the venue price history the futures sampler
    # cannot see between its ~78-minute readings.
    "app.tasks.fill_futures_chart_series",
    # #7351 — the generic-market sibling: ONE named market per call, dispatched
    # by a reader that just served a thin chart. A paced network fetch, so it
    # must never reach the two `heavy` slots the calibration lane lives on.
    "app.tasks.fill_generic_market_history",
    # live/039 — the one-time 30-day drain. Same family again, and the longest
    # runner of the three: re-triggered until it reports a TERMINAL verdict —
    # `drained`, or `drained_with_failures` when it gave up on events the venue
    # would not serve (live/042). Both stop the loop; only the first is clean.
    "app.tasks.backfill_thirty_day_charts",
    "app.tasks.backfill_espn_win_prob",
    "app.tasks.backfill_team_identities",
    # #2077 (queue 419). Same class as `kalshi_cliff_drain` two lines up and
    # placed here for the same reason: a multi-minute network sweep over an
    # EXPIRING population. It belongs to the 600-960s backfill family the
    # routing block above keeps off `heavy` — the observation that moving that
    # class here fills both heavy slots for ten-minute stretches and delays the
    # hourly calibration warmer was made about exactly this shape. Declared
    # rather than left to `task_default_queue`, because a default is not a
    # decision and the next reader of the routing block needs to see an
    # objection, not a silence.
    "app.tasks.run_settlement_sweep",
    # #13606 Part 1: bounded 5-event/run materializer; keep off the 2-slot
    # `heavy` calibration lane.
    "app.tasks.materialize_finished_event_charts",
    # #12619 / 443: A: daily /guess 30-day retention sweep + PT pack freeze.
    "app.tasks.guess_daily_maintenance",
    # #14564 / 606: A, 609: A: nightly /guess return forecast + morning grading.
    "app.tasks.compute_guess_return_forecast",
    "app.tasks.grade_guess_return_forecast",
    # #14919 / 671: A: Stage 2 Rodeo cards bank refresh.
    "app.tasks.refresh_guess_rodeo_cards",
    # #15015 / 684: A item 6: weekly Anthropic model list watch (lightweight REST + DB dedup).
    "app.tasks.check_strongest_model_updates",
    # #15228 / 725: D: 15-minute aggregate bet_check_yes share warmer into Redis.
    "app.tasks.refresh_guess_bet_check_yes_pct",
    # #14002 Order #3 (517: A): bounded 150s coordinator + single-scope fill.
    "app.tasks.maintain_futures_chart_cache",
    "app.tasks.fill_futures_chart_cache_scope",
    # #13609: 5 to 25 seconds, at most once in five minutes per league somebody is reading.
    "app.tasks.refresh_playoff_grid",
    # #12031: daily 90-day search_query_logs dry-run audit (no deletion until PR #2).
    "app.tasks.enforce_search_log_retention",
}

# The heavy lane = the calibration/precompute cache-warmer family PLUS the
# daily/weekly sentinels (Queue #233). Kept explicit (not derived from
# decorators) so routing is greppable and stable.
HEAVY_TASKS = {
    "app.tasks.precompute_calibration_main",       # hourly :15 — the frozen one (#223)
    "app.tasks.rebuild_futures_calibration_bank",  # quiet-hours staged futures restage catch-up
    "app.tasks.compute_calibration_prices",        # cal_price (#183)
    "app.tasks.compute_time_horizon_calibration",  # time_horizon (r228: prior fix didn't take)
    "app.tasks.compute_fair_fight_comparison",
    "app.tasks.precompute_source_intelligence",
    "app.tasks.snapshot_coverage_metrics",
    "app.tasks.precompute_backfill_winners_status",
    # #8905 — the sportsbook-curve writer, the one member of this family that was
    # still on `background`. Every main-app release SIGTERMs `worker-background`,
    # and a run now takes ~332 s: the three runs after #8905's durable survivor
    # went live (22:55Z, 00:55Z, 02:55Z 9/26-27) were ALL torn down by releases
    # (v5122, v5136, v5141, `SystemExit(-241)`), so the survivor row was never
    # written and the 24h key had no second copy. `worker-heavy` lives in
    # `bainluck-heavy`, which a main-app release does not cycle. Cost on heavy:
    # ~332 s x 12 = ~66 min/day, ~4.6% of one of its two slots, at :55 on even
    # hours — clear of the :15 rebuild (soft-capped at 1500 s, done by :40) and of
    # compute-calibration-prices at :10.
    "app.tasks.precompute_bookmaker_calibration",
    # Sentinels (Queue #233): moved off `background` because the morning beats
    # (flow 07:10 / grid 07:25 / horizon 07:40 / settled 07:45 UTC) were dying
    # as no_run_cached on the congested ~40-beat, 2-slot background queue
    # (#232's diagnosis). They are daily (calibration weekly) and cheap (~5s
    # detect-only), so 2 heavy slots absorb them with room to spare — the hourly
    # precompute (:15) never collides with the staggered :10/:25/:40/:45 fires.
    # All 5 sentinels move together (the code has always treated them as one
    # group); horizon at 07:40 is inside the protected window, so leaving it on
    # background would keep a beat contending exactly where #233 needs quiet.
    "app.tasks.flow_sentinel",
    "app.tasks.grid_sentinel",
    "app.tasks.grid_register_sentinel",
    "app.tasks.tournament_register_sentinel",
    "app.tasks.schedule_sentinel",
    "app.tasks.horizon_sentinel",
    "app.tasks.settled_concept_sentinel",
    "app.tasks.calibration_sentinel",
    # #2853 — the anchor-schedule rail's nightly driver. Same family and the
    # same reason: a daily detect sentinel (plus #3023's one narrow placeholder
    # write) that must not sit on the congested background queue. It is the
    # most network-bound of the group (one ESPN `summary?event=` per row,
    # budget-capped at 300s), which is an argument for the protected slot, not
    # against it.
    "app.tasks.anchor_schedule_sentinel",
    # Queue #258: the Board Sentinel keeps the board itself honest (duplicate
    # fingerprints, stale Inbox, template-P1 share, blocked-in-Inbox, missing
    # area labels). Cheap + daily like its siblings; heavy queue for a free slot.
    "app.tasks.board_sentinel",
    # #2706: the matching reconciliation job. Same shape as the sentinels above
    # (read-only detect + deduped file) and it runs on the same cadence as the
    # matcher it guards, so it belongs on the same queue as `match_prediction_markets`
    # rather than contending for background's one effective slot.
    "app.tasks.matching_reconciliation",
    # #1201/#1193/#1202: daily MLB schedule self-heal + coverage. Cheap and daily
    # like the sentinels, and it must fire promptly at 07:05 so the standing
    # inverted rows are healed before the 07:10 flow sentinel reads resolved_state.
    "app.tasks.mlb_schedule_coverage",
    # --- #1609 (LAT-P065): the three multi-minute ex-`background` residents. ---
    # These are the TOPOLOGY FIX for the background-queue starvation, not new
    # heavy work. Each is latency-TOLERANT and each was measured holding a slot
    # on a queue that has ~one effective slot, starving the latency-CRITICAL
    # `warm_typeahead`. Full arithmetic + the registered sentinel-delay cost are
    # in the routing comment block above; do not move them back without
    # re-measuring background's effective slot count first.
    "app.tasks.match_prediction_markets",    # 337.4s p50 / 699.4s p95, every 15 min
    "app.tasks.poll_kalshi_markets",         # 320.2s p50, every 2 h
    "app.tasks.precompute_admin_link_rate",  # 71.8s p50 / 122.2s p95 — an ADMIN
                                             # cache warmer no user waits on, and
                                             # it was directly observed holding a
                                             # slot through a measured hole.
    # --- Option D (#1866, LAT-P067): the typeahead index builder + its sentinel.
    # These go on `heavy` and NOT on `background`, and the arithmetic is the
    # reason rather than the habit. `background` is the queue #1609 just proved
    # has ~ONE effective slot; putting a new multi-minute latency-TOLERANT
    # resident there would re-create the exact starvation that commit cures, on
    # the very queue whose depth read 3,014 at this window's Phase 0.
    #
    # The cost to `heavy` is bounded and small, stated so it can be checked: the
    # builder is capped at 90s and fires twice an hour (:23/:53) = ~2.5% of ONE
    # of heavy's two slots; the sentinel is a daily ~5s detect-only read at 07:50
    # UTC, deliberately AFTER the 07:45 settled sentinel so it never contends
    # inside #233's protected morning window. That is the whole added load, on a
    # lane that #1609 just added 45.9% of a slot to.
    "app.tasks.rebuild_typeahead_index",
    "app.tasks.typeahead_index_sentinel",
    # --- RULING 110 (#1609, LAT-P077): the SCOPED exception, two tasks BY NAME.
    # These are the only two entries in this set that are NOT calibration/
    # precompute/sentinel work, and they are here by an explicit Fable ruling
    # that names them individually. It is NOT a class, NOT a prefix, and NOT
    # "big backfills may now use heavy" — the rest of that family stays in
    # `_HEAVY_KEEP_ON_BACKGROUND` above and the guard test asserts it.
    #
    # The grant is CONDITIONAL and its condition is armed in
    # `app/utils/heavy_routing_falsifier.py`: if any calibration heavy-beat's
    # latency degrades measurably against the baseline pinned there, the
    # routing reverts THE SAME WINDOW and the calibration-only rule re-hardens.
    # `GET /api/admin/heavy-move/falsifier` reads that verdict.
    #
    # ⚠️ MEASURED COST, and it does not point the way the census did.
    # LAT-P076's slot census priced these at 32% + 24% = 56% of one background
    # slot. From durations (n=50 each) x 24h run counts they are 6.1% + 12.8% =
    # ~19% observed. AND both run far below schedule (31 of 72 fires, 45 of 96)
    # BECAUSE they are starved — so `heavy` may inherit up to 41.5% of a slot
    # while `background` sheds only 19%. That asymmetry is the risk the
    # falsifier watches; it is not a reason to skip the move, it is the reason
    # the move is watched. Full arithmetic in the falsifier's docstring.
    "app.tasks.backfill_market_shapes",
    "app.tasks.precompute_backfill_progress",
    # #2199, hourly :50. Not part of the conditional calibration grant above —
    # this one is here on the plain reading of the background note: its wall
    # budget is 420s, and background has ~one effective slot for ~40 beats, so
    # placing it there would close the queue rather than share it. It cannot
    # collide with the :15 precompute, and it is the only heavy beat at :50.
    "app.tasks.refresh_stale_futures_prices",
    # Decision 170 / 188 (Nov 13): the 15-minute re-read of the markets pages can
    # show. The same writer as the entry above in identity-only mode, so it goes
    # where that one goes, for the same reason.
    "app.tasks.refresh_shown_futures_prices",
    # #3879, hourly :08. Here for the same plain reading as the entry above and
    # for no wider grant: its wall budget is 200s, which is precisely the
    # multi-minute beat the background note forbids on a queue with ~one
    # effective slot. It is NOT a big backfill — soft limit 300s, the #1609
    # 300s class, not the 600-960s grinder class that
    # `test_big_backfills_stay_off_heavy` keeps on background.
    "app.tasks.refresh_stale_polymarket_conditions",
    # #11929 PR-A, every 15 min at :01/:16/:31/:46, dark by default. Here by an
    # explicit instruction (Alex, Nov 4 2026: start the venue-history backfill
    # under an automatic-revert watch; the brief names the heavy queue), NOT as
    # a precedent that big backfills may use heavy; the list in
    # `test_big_backfills_stay_off_heavy` is unchanged.
    # 🔶 REGISTERED COST: when on, a run holds one of heavy's two slots for up
    # to its wall budget (default 600 s of every 900 s, ~67 % of one slot).
    # `VENUE_GAP_BACKFILL_WALL_S` lowers that without a deploy; unsetting
    # `VENUE_GAP_BACKFILL_ENABLED` is the whole revert.
    "app.tasks.backfill_venue_history_gaps",
    # #13102: 1:25 AM PT (09:25 UTC) Fun Scout watchdog checks GitHub #13102
    # from `heavy` (zero contention with `worker-background`) and alerts #13580
    # loudly if the 1:00 AM PT report did not post.
    "app.tasks.discover_fun_scout_watchdog",
    # #15676 / Decision 794: A (Call 341 Item 5): nightly /guess card writer
    # runs once daily at 03:07 UTC (~20m LLM pass); moving to `heavy` keeps
    # main-app releases from SIGTERMs mid-call (`ANTHROPIC_API_KEY_SCOUT` is set
    # on `bainluck-heavy`).
    "app.tasks.write_guess_daily_cards",
    # --- 🔄 `prewarm_live_feed_shapes` IS NO LONGER A MEMBER OF THIS SET. It was
    # added by D68-next below and REMOVED by #3765 (LAT-P179, Fable D51) on
    # 2026-09-07; it routes to `realtime` from `task_routes` above, where the
    # measurement that moved it back is written out in full. This block is kept
    # verbatim as the history, because a future reader deciding where this beat
    # belongs needs BOTH readings, and because the move it argues for is the undo:
    # re-adding the member line at the bottom of this comment and flipping the beat
    # literal back to `heavy` is the whole revert.
    #
    # D68-next = B (#3060, #3251, L1B-050). The front-page pre-builder, moved
    # off `realtime`. This is the ONE task on this lane that a user waits on, so
    # the reason is written out rather than left to the class rule above.
    #
    # WHY IT MOVED. #2236 put it on `realtime` for a correctness reason that was
    # right at the time: its contract is PERIOD (40) + BUDGET (20) <= 60, which
    # assumes the pass STARTS at its period, and `realtime` was then the lane
    # "never blocked by batch jobs". That premise died. Measured 2026-09-05 off
    # `GET /api/admin/celery/schedule-adherence`, all four `realtime` co-tenants
    # grade `overruns` — each one's p95 exceeds its own period:
    #
    #     task                          period   p95      slots at p95
    #     poll_all_odds                    30s   114.2s        3.81
    #     sync_espn_live_events            60s   111.5s        1.86
    #     poll_live_prediction_markets    120s   260.5s        2.17
    #     poll_datagolf_inplay             90s   112.5s        1.25
    #                                                          ----
    #                                                          9.09  vs 4 slots
    #
    # #3251's single-flight lease caps each of those at ONE concurrent copy, so
    # the real standing demand is ~4 of 4 — which leaves exactly zero for this
    # beat. And zero is what it got: over the last 7.97 h it completed 50 passes,
    # one per 574s against a 40s period = **7.0 % of its scheduled fires**. It
    # does not fail when it loses; its `expires` bound (one period, #1609) throws
    # the message away silently, which is why the beat surface read healthy while
    # the front page cost 4-24s on every visit.
    #
    # WHY `heavy` AND NOT `background`. The #2236 argument against `background`
    # is untouched and still disqualifies it: ~one effective slot for ~40 beats,
    # ~90 % occupancy, multi-minute co-tenant waits. `heavy` is the opposite
    # measurement — 2 slots, and its census depth reads 0 (it read 0 in #1609's
    # census too, while background sat at 418).
    #
    # THE COST TO THE CALIBRATION LANE, priced honestly at BOTH tails. Heavy's
    # two largest residents are precompute_calibration_main (hourly, p95 1352.8s
    # = 0.376 slots) and match_prediction_markets (900s, p95 752.5s = 0.836).
    # Adding this beat's <=0.5 (20s budget / 40s period; ~0 when nothing is live):
    #     p50 stack ~1.04 of 2 slots — comfortable.
    #     p95 stack ~1.71 of 2 slots — tight, and a real window in which both
    #     slots are busy and a pass is discarded exactly as it is today.
    # So this is a large improvement, NOT a cure: it moves the beat from a lane
    # where it loses ~93 % of its fires to one where it should lose a minority.
    # Anyone re-measuring should grade it on adherence, not on "does it run".
    #
    # THE REVERSIBILITY. `app/utils/heavy_routing_falsifier.py` is left armed
    # exactly as it was — it watches the 7 calibration heavy-beats and flips to
    # REVERT if any p50 rises to >=1.25x its pinned pre-move baseline, or crosses
    # its consumer ceiling (user_page 60s / operator_panel 120s / no_reader 240s).
    # Read it at `GET /api/admin/heavy-move/falsifier`. ⚠️ STATED GAP, not an
    # oversight: that instrument's *mover* list still names only ruling 110's two
    # tasks, so a REVERT verdict will prescribe reverting THOSE. If it fires after
    # this change, this line is the first thing to try — deleting it and restoring
    # the beat literal to "realtime" is the whole undo.
    #
    # 🔄 AND THAT IS EXACTLY WHAT #3765 DID. The member line that stood here —
    # `"app.tasks.prewarm_live_feed_shapes",` — is deleted, and the beat literal is
    # `realtime`. Restoring both is the revert; nothing else in this file changed.
}

for _heavy_task in HEAVY_TASKS:
    celery_app.conf.task_routes[_heavy_task] = {"queue": "heavy"}

#: Sentry Crons is OFF and stays off. See `build_celery_integration`.
#:
#: A named constant rather than a bare literal so the guard test has something to
#: pin that is not the source text of a call site.
SENTRY_MONITOR_BEAT_TASKS = False


def build_celery_integration() -> CeleryIntegration:
    """The worker's Sentry Celery integration, with cron monitoring OFF.

    ** THE CAPABILITY IS DELETED, NOT REMEMBERED. ** `monitor_beat_tasks=True`
    makes the SDK auto-create one Sentry cron monitor per beat task on first
    dispatch. It created **129 PAID monitors** and spent the whole $100
    pay-as-you-go budget in 4 days (Fable/Alex, 2026-08-21).

    `beat_schedule` carried **132** entries when that was measured (2026-08-21)
    and **141** on this tree, not 129 — the reported monitor count is monitors
    that had DISPATCHED at least once, so the two numbers are not the same
    quantity and the gap was three beats that had not yet fired. Recorded rather
    than reconciled, because the cost scales with the schedule, the schedule is
    the larger number, and it only ever grows.

    Nothing is lost by turning it off. Beat observability here is `task-metrics`
    plus the samplers — our own rail, already the thing every latency and
    calibration read is taken against. Sentry Crons was a second, billed copy of
    a signal we already own, and it was never the one anybody consulted.

    Post-deploy the 129 monitors simply stop receiving check-ins and go quiet;
    deleting them in the Sentry UI is cosmetic cleanup, not part of the fix.
    """
    return CeleryIntegration(monitor_beat_tasks=SENTRY_MONITOR_BEAT_TASKS)


# Initialize Sentry for Celery workers
# Set SENTRY_DSN env var in Heroku to enable
sentry_dsn = os.getenv("SENTRY_DSN")
if sentry_dsn:
    # #1501: this init had NO before_send, while app/main.py has carried one for
    # months — and every top quota consumer is worker-side. Measured over the
    # 2026-07-21 -> 07-29 billing cycle: 6,584 billable events (3,585 `error` +
    # 2,999 `default`) against a 5,000/MONTH allowance, i.e. the month spent on
    # day 8. The filter existed; it was wired to the one process that does not
    # generate the flood. Shared policy, both entry points.
    from app.utils.sentry_filter import (
        build_before_send,
        redact_breadcrumb,
        redact_transaction,
    )

    # WE KEEP ZERO SENTRY CRON MONITORS. `monitor_beat_tasks=True` auto-created
    # ONE PAID CRON MONITOR PER BEAT TASK — 129 of them — and consumed the entire
    # $100 pay-as-you-go budget in 4 days (Fable/Alex ruling, 2026-08-21). Beat
    # observability is our own `task-metrics` rail and the samplers; the Sentry
    # crons product duplicated it at a per-monitor price.
    #
    # ** `False` IS THE SDK'S OWN DEFAULT — we had explicitly turned this ON. **
    # It is nonetheless passed explicitly, and through a factory rather than
    # inline, for two reasons: the explicit kwarg records that OFF is a decision
    # rather than an omission, and the factory is what lets the guard test
    # introspect the integration this init actually builds instead of asserting
    # on source text. A grep cannot prove a flag is wired.
    sentry_sdk.init(
        dsn=sentry_dsn,
        environment=os.getenv("SENTRY_ENVIRONMENT", "production"),
        release=os.getenv("HEROKU_SLUG_COMMIT"),
        traces_sample_rate=0.05,  # 5% of tasks for performance monitoring
        send_default_pii=False,
        # Where a person's sign-in would be kept: see "What a person signs in
        # with" in app/utils/sentry_filter.py.
        include_local_variables=False,
        max_request_body_size="never",
        before_send=build_before_send(),
        before_send_transaction=redact_transaction,
        before_breadcrumb=redact_breadcrumb,
        integrations=[
            build_celery_integration(),
        ],
    )


# =============================================================================
# Task definitions
#
# Each task is a thin wrapper that calls run_async() on the async implementation
# from the appropriate submodule. The name= parameter is pinned to "app.tasks.*"
# to match the beat schedule and preserve backward compatibility.
# =============================================================================


# --- Sports & Event Discovery ---

@celery_app.task(bind=True, max_retries=3, name="app.tasks.sync_sports")
def sync_sports(self):
    """Sync available sports from The Odds API to database."""
    from app.tasks.sports import _sync_sports
    try:
        return run_async(_sync_sports())
    except Exception as exc:
        raise self.retry(exc=exc, countdown=60)


@celery_app.task(bind=True, max_retries=3, name="app.tasks.discover_events")
def discover_events(self):
    """Discover events for ALL active sports, then update taxonomy tags."""
    from app.tasks.sports import _discover_events
    try:
        result = _tracked_run("discover_events", _discover_events())
        # Piggyback taxonomy update — worker concurrency=2 means dedicated
        # taxonomy tasks never get a slot. Run inline after discovery.
        try:
            from app.tasks.taxonomy import _update_event_tags_impl
            tag_result = _tracked_run("update_event_tags", _update_event_tags_impl(500))
            result["taxonomy"] = tag_result
        except Exception as tag_exc:
            logger.warning("Taxonomy update failed: %s", tag_exc)
            result["taxonomy_error"] = str(tag_exc)[:200]
        # LLM enrichment — gated to run at most every 10 min
        try:
            from app.tasks.redis_state import get_redis_client
            r = get_redis_client()
            lock_key = "bainluck:llm_enrich_gate"
            if r.set(lock_key, "1", nx=True, ex=600):  # 10 min TTL
                from app.tasks.taxonomy import _enrich_taxonomy_llm_impl
                llm_result = _tracked_run(
                    "enrich_taxonomy_llm",
                    _enrich_taxonomy_llm_impl(event_limit=50, market_limit=30),
                )
                result["llm_enrichment"] = llm_result
            else:
                result["llm_enrichment"] = "skipped (gate)"
        except Exception as llm_exc:
            logger.warning("LLM enrichment failed: %s", llm_exc)
            result["llm_enrichment_error"] = str(llm_exc)[:200]
        # Piggyback DataGolf hourly poll — same starvation issue as taxonomy
        try:
            from app.tasks.redis_state import get_redis_client as _get_rc
            _r = _get_rc()
            dg_gate_key = "bainluck:datagolf_poll_gate"
            if _r.set(dg_gate_key, "1", nx=True, ex=3600):  # 1 hour TTL
                from app.tasks.datagolf import _poll_datagolf_markets
                dg_result = _tracked_run("poll_datagolf", _poll_datagolf_markets())
                result["datagolf"] = dg_result
            else:
                result["datagolf"] = "skipped (gate)"
        except Exception as dg_exc:
            logger.warning("DataGolf poll failed: %s", dg_exc)
            result["datagolf_error"] = str(dg_exc)[:200]
        return result
    except Exception as exc:
        raise self.retry(exc=exc, countdown=120)


# --- Odds Polling ---

@celery_app.task(bind=True, max_retries=3, name="app.tasks.poll_all_odds")
def poll_all_odds(self):
    """Poll odds for all configured sports with adaptive polling.

    #3251: the in-flight lease is the OUTERMOST gate, above `should_poll_now()`,
    because the two shed different things. `should_poll_now()` is an adaptive
    CADENCE gate — it stamps its clock when a pass FINISHES, so while a pass is
    running it says "yes" to every delivery, and that is precisely how a 30 s
    beat against a 118 s p95 stacked 85 copies onto `realtime`. The lease sheds
    CONCURRENCY: one copy runs, the rest return in microseconds.
    """
    from app.tasks.odds_polling import _poll_all_odds
    from app.tasks.redis_state import should_poll_now
    from app.utils.single_flight import single_flight

    with single_flight("app.tasks.poll_all_odds") as lease:
        if not lease.acquired:
            return lease.skipped_result()

        should_poll, reason = should_poll_now()
        if not should_poll:
            return {"skipped": True, "reason": reason}

        try:
            result = _tracked_run("poll_odds", _poll_all_odds())
            # Piggyback DataGolf live poll — Redis-gated to 5 min
            try:
                from app.tasks.redis_state import get_redis_client
                r = get_redis_client()
                dg_live_key = "bainluck:datagolf_live_gate"
                if r.set(dg_live_key, "1", nx=True, ex=300):  # 5 min TTL
                    from app.tasks.datagolf import _poll_datagolf_live
                    dg_result = _tracked_run("datagolf_live", _poll_datagolf_live())
                    result["datagolf_live"] = dg_result
                else:
                    result["datagolf_live"] = "skipped (gate)"
            except Exception as dg_exc:
                logger.warning("DataGolf live poll failed: %s", dg_exc)
                result["datagolf_live_error"] = str(dg_exc)[:200]
            return {**result, "poll_reason": reason}
        except Exception as exc:
            # `self.retry` raises, so the `with` unwinds and the lease is
            # released here — the retry re-publishes and takes a fresh one.
            raise self.retry(exc=exc, countdown=60)


@celery_app.task(bind=True, name="app.tasks.poll_sport_odds")
def poll_sport_odds(self, sport_key: str):
    """Poll odds for a single sport."""
    from app.tasks.odds_polling import _poll_sport_odds
    return run_async(_poll_sport_odds(sport_key))


@celery_app.task(bind=True, name="app.tasks.poll_mlb_pregame")
def poll_mlb_pregame(self):
    """MLB pre-game odds polling tier — densely samples the T-48h..T-2h dark
    window the main loop misses (issue #892)."""
    from app.tasks.odds_polling import _poll_mlb_pregame
    return _tracked_run("poll_mlb_pregame", _poll_mlb_pregame())


# --- Excitement Index (EI) ---

@celery_app.task(bind=True, name="app.tasks.compute_gei_for_event")
def compute_gei_for_event(self, event_id: int):
    """Compute EI for a single completed event. (Task name kept for beat schedule compat.)"""
    from app.tasks.excitement_index import _compute_ei_for_event
    return run_async(_compute_ei_for_event(event_id))


@celery_app.task(bind=True, name="app.tasks.compute_gei_batch")
def compute_gei_batch(self, limit: int = 100):
    """Compute EI for a batch of completed events. (Task name kept for beat schedule compat.)"""
    from app.tasks.excitement_index import _compute_ei_batch
    return run_async(_compute_ei_batch(limit))


@celery_app.task(bind=True, name="app.tasks.compute_gei_percentiles")
def compute_gei_percentiles(self):
    """Recompute EI percentile thresholds for all scopes. (Task name kept for beat schedule compat.)"""
    from app.tasks.excitement_index import _compute_ei_percentiles
    return run_async(_compute_ei_percentiles())


# --- Futures (The Odds API) ---

@celery_app.task(bind=True, name="app.tasks.poll_futures_odds")
def poll_futures_odds(self):
    """Poll futures/outrights odds from The Odds API."""
    from app.tasks.futures import _poll_futures_odds
    return _tracked_run("poll_futures", _poll_futures_odds())


# --- Kalshi ---

@celery_app.task(bind=True, name="app.tasks.poll_kalshi_markets", soft_time_limit=600, time_limit=660)
def poll_kalshi_markets(self, event_ticker=None):
    """Poll prediction markets from Kalshi (11 min limit for market backfill).

    #12019: the full poll never shares worker-heavy with the matcher — the two
    together were R15-killed mid-poll. Turn rules: `app.tasks.heavy_memory_turns`.
    """
    from app.tasks.kalshi import _poll_kalshi_markets

    if event_ticker is not None:
        return _tracked_run(
            "poll_kalshi", _poll_kalshi_markets(event_ticker=event_ticker)
        )

    from app.tasks import heavy_memory_turns as turns
    from app.utils.single_flight import single_flight

    start_mb = turns.rss_mb()
    with single_flight(turns.LEASE_TASK, ttl_seconds=turns.POLL_LEASE_TTL_S) as lease:
        if not lease.acquired:
            if self.request.retries < turns.POLL_MAX_RETRIES:
                turns.mark_poll_pending()
                raise self.retry(
                    countdown=turns.POLL_RETRY_COUNTDOWN_S,
                    max_retries=turns.POLL_MAX_RETRIES,
                )
            logger.warning(
                "poll_kalshi_markets: %s still held after %d retries; polling anyway",
                lease.key,
                self.request.retries,
            )
        turns.clear_poll_pending()
        try:
            result = _tracked_run("poll_kalshi", _poll_kalshi_markets())
            if isinstance(result, dict) and (result.get("events_processed") or 0) > 0:
                from app.utils.heartbeat import ping_heartbeat

                ping_heartbeat("HEARTBEAT_URL_POLL_KALSHI")
            return result
        finally:
            turns.log_memory("poll_kalshi_markets", start_mb)


@celery_app.task(
    bind=True,
    name="app.tasks.refresh_linked_game_books",
    soft_time_limit=300,
    time_limit=360,
)
def refresh_linked_game_books(self):
    """#3518/#3569: re-read the book of every Kalshi game already LINKED to a
    live or imminent event, one request per SERIES.

    The poll above ingests almost nothing that already exists — measured
    2026-09-06, its scan verdict was `frozen` on 24 of 24 runs with
    `unreached_existing == events_existing` — and the two paths built for that
    freeze cannot close this gap: `refresh_stale_futures_prices` refuses to
    create an outcome by design, and the 2-minute live poll is UPDATE-only and
    scoped to live-or-within-3h events. So a linked game more than three hours
    out with a missing or stale outcome row had no path back: 415 open linked
    markets on 2026-09-06, 66 of them holding ZERO outcome rows and 255 with no
    snapshot in six hours.

    Cost scales with LEAGUES (62 series), not games (415), because
    `get_markets` takes `series_ticker`. Mechanism: `app/tasks/kalshi.py`.
    """
    from app.tasks.kalshi import _refresh_linked_game_books

    return _tracked_run("refresh_linked_game_books", _refresh_linked_game_books())


@celery_app.task(
    bind=True,
    name="app.tasks.refresh_linked_polymarket_books",
    soft_time_limit=300,
    time_limit=360,
)
def refresh_linked_polymarket_books(self):
    """#3613: give a price to a LINKED Polymarket market holding NO outcome rows.

    The Kalshi twin above, one venue over, and the same three paths fail for the
    same reasons: the hourly Gamma poll is a bounded newest-first discovery scan
    (measured 2026-09-06 on `volume_updated_at`, its own stamp: of 1,607 open
    linked markets, 152 touched inside six hours and 279 not for over a week),
    `refresh_stale_futures_prices` refuses to create an outcome by design, and
    the 2-minute live poll is UPDATE-only. A market listed before its book opens
    therefore keeps the parent row it was born with and never gets legs.

    501 open linked markets across 159 events were dark on 2026-09-06, and 20 of
    those event pages showed no price from any source at all.

    Cost scales with BATCHES (20 event ids per Gamma call), not markets.
    Mechanism: `app/tasks/polymarket.py`.
    """
    from app.tasks.polymarket import _refresh_linked_polymarket_books

    return _tracked_run(
        "refresh_linked_polymarket_books", _refresh_linked_polymarket_books()
    )


@celery_app.task(
    bind=True,
    name="app.tasks.recover_sunk_polymarket_events",
    soft_time_limit=300,
    time_limit=360,
)
def recover_sunk_polymarket_events(self):
    """#6758: re-read open Polymarket parents the discovery poll no longer reaches.

    The poll sees the newest 2,000 open events (~10.5h of listings, measured
    2026-09-17) and refuses a child whose book is empty, on the promise that the
    next cycle re-captures it. For anything listed more than half a day before
    its book opens there is no next cycle. This re-reads those parents by id and
    hands them to the poll's OWN writer. Mechanism: `app/tasks/polymarket.py`.
    """
    from app.tasks.polymarket import _recover_sunk_polymarket_events

    return _tracked_run(
        "recover_sunk_polymarket_events", _recover_sunk_polymarket_events()
    )


@celery_app.task(
    name="app.tasks.suspend_venue_ended_events",
    soft_time_limit=120,
    time_limit=150,
)
def suspend_venue_ended_events():
    """#3017: take an anchor-less match off the live board when Polymarket says it ended.

    A row with no ESPN id and no StatPal fixture id has no play-reporting
    witness, so it read LIVE until the staleness arm's 3.0h soccer bound — and a
    CANCELLED friendly read "LIVE 71%" for all of it. Polymarket's own event
    record says ``ended`` (FT/VFT, or CAN) well before any leg closes. One Gamma
    call per 100 ids. Mechanism: `app/utils/venue_event_ended.py`.
    """
    from app.tasks.venue_event_ended import _suspend_venue_ended_events

    return _tracked_run("suspend_venue_ended_events", _suspend_venue_ended_events())


@celery_app.task(
    name="app.tasks.refresh_polymarket_fixture_starts",
    soft_time_limit=120,
    time_limit=150,
)
def refresh_polymarket_fixture_starts():
    """#9418: keep a near-kickoff Polymarket match on the venue's current start.

    The Polymarket twin of `refresh_dated_fixture_starts`. The hourly poll pages
    Gamma newest-listing-first to the offset-2000 cap, so a match listed the day
    before stops being re-read hours before it is played, and a later start the
    venue publishes that morning never reaches the #6073 re-date. Angelini v
    Johns kept its 12:35Z listing start against the venue's 13:50Z, and the
    unobserved-tennis clock suspended it mid-third-set. One Gamma call per 100
    ids. Mechanism: `app/utils/polymarket_fixture_start.py`.
    """
    from app.tasks.polymarket_fixture_start_refresh import (
        _refresh_polymarket_fixture_starts,
    )

    return _tracked_run(
        "refresh_polymarket_fixture_starts", _refresh_polymarket_fixture_starts()
    )


@celery_app.task(
    name="app.tasks.refresh_dated_fixture_starts",
    soft_time_limit=240,
    time_limit=300,
)
def refresh_dated_fixture_starts():
    """#3562 / CERT-2087: give ALREADY-INGESTED dated fixtures the venue's
    published start.

    Deliberately NOT a step inside `poll_kalshi_markets`. That poll's discovery
    loop is new-first and its post-loop remainder is deadline-guarded, and
    production receipts (#3518) show it reaching zero existing events on 24 of
    24 beats — measured 2026-09-06, one complete run re-ingested 199 of 8,940
    open Kalshi rows. A fix that lives in either of those places is correct and
    unreachable for the rows a user is actually looking at.
    """
    from app.tasks.kalshi import _refresh_dated_fixture_starts
    return _tracked_run(
        "refresh_dated_fixture_starts", _refresh_dated_fixture_starts()
    )


@celery_app.task(name="app.tasks.run_freshness_watchdog")
def run_freshness_watchdog():
    """#995 NEVER-AGAIN: alert the moment market CREATION stalls per source, or a
    poll's phase marker stops advancing (suspected event-loop block). This is the
    creates-specific + heartbeat signal the 28-day freeze needed — the coarse
    "updated in 24h" check below stayed green throughout it."""
    from app.tasks.watchdog import _run_freshness_watchdog
    return _tracked_run("freshness_watchdog", _run_freshness_watchdog())


@celery_app.task(name="app.tasks.check_kalshi_freshness")
def check_kalshi_freshness():
    """Daily check: alert if no Kalshi markets were updated in the last 24 hours."""
    from sqlalchemy import text as sa_text

    async def _check():
        from app.tasks.base import get_task_session
        async with get_task_session() as session:
            result = await session.execute(
                sa_text(
                    "SELECT COUNT(*) FROM futures_markets "
                    "WHERE source = 'kalshi' AND updated_at > NOW() - INTERVAL '24 hours'"
                )
            )
            count = result.scalar()
        if count == 0:
            logger.critical("No Kalshi markets updated in 24h — ingestion may be broken")
            sentry_sdk.capture_message(
                "No Kalshi markets updated in 24h — ingestion may be broken",
                level="error",
            )
        return {"kalshi_updated_24h": count, "alert": count == 0}

    return run_async(_check())


# --- Cross-source futures price refresh ---

@celery_app.task(
    bind=True,
    name="app.tasks.refresh_stale_futures_prices",
    soft_time_limit=540,
    time_limit=600,
)
def refresh_stale_futures_prices(self, budget: int = 0):
    """#2199 / #3315: price-refresh open futures the discovery polls cannot reach.

    Both discovery scans are bounded by an ordering that puts already-known
    markets last — Polymarket's newest-startDate-first window spans about ten
    hours, Kalshi defers existing events behind new ones past its deadline — so
    long-lived championship fields went 8-32 days without a capture while the
    polls reported success. Since #3315 it also re-prices whatever Discover and
    Sports page one are currently rendering, at any tier and any volume: the old
    tier-1 fence meant every card on the front page was outside the net, and one
    of them carried a 13.7-point error for 46 days. Full mechanism:
    ``app/tasks/futures_price_refresh``.

    ``budget`` is a manual-run override and it applies to EACH source, so the
    run is capped at ``2 x budget`` markets. Left at 0, each source uses its own
    measured budget — the two are not interchangeable numbers (one Kalshi market
    costs about five Polymarket ones), which is why there is no single total to
    override.
    """
    from app.tasks.futures_price_refresh import _refresh_stale_futures_prices

    # Both scheduled entry points share the per-market retry marker. Leaving
    # this caller on the old 45-minute defaults suppresses the intervening
    # shown-market passes, even when one quiet outcome is still old (#12633).
    kwargs = _shown_refresh_windows()
    if budget:
        kwargs.update(kalshi_budget=budget, polymarket_budget=budget)
    return _tracked_run(
        "futures_price_refresh", _refresh_stale_futures_prices(**kwargs)
    )


#: Decision 170 / 188 (Alex, Nov 13): "We should be ensuring that we DON'T have
#: stale numbers." Every market a page can show is re-read from its venue at
#: least every 30 minutes. The hourly writer above cannot: it runs once an hour
#: and reached 895 of 2,568 candidates on Nov 13 at 8:50 AM PT, and on that
#: morning's Discover slate 70 of 95 Polymarket and 17 of 38 Kalshi cards were
#: over 30 minutes old (#12633). This pass re-reads ONLY the identity rows (what
#: Discover's page one, the category pages and the tournament register show,
#: plus in-play markets) whose last read is older than this many minutes.
# Ten minutes leaves four minutes of slack before the shortest (14-minute)
# beat gap. Using the beat interval itself can skip the next pass when the
# previous read finished late. Queue delays remain visible in task history.
SHOWN_REFRESH_MINUTES = 10
#: Beside the hourly :50 pass these give a re-read every 14-16 minutes, on
#: minutes no other hourly heavy beat uses, and never beside :50.
SHOWN_REFRESH_BEAT_MINUTES = (4, 19, 34)


def _shown_refresh_windows() -> dict[str, int]:
    """One identity/retry clock for the hourly and intervening passes."""
    return {
        "served_refresh_minutes": SHOWN_REFRESH_MINUTES,
        "registered_refresh_minutes": SHOWN_REFRESH_MINUTES,
        "category_page_refresh_minutes": SHOWN_REFRESH_MINUTES,
        "in_play_refresh_minutes": SHOWN_REFRESH_MINUTES,
    }


@celery_app.task(
    bind=True,
    name="app.tasks.refresh_shown_futures_prices",
    soft_time_limit=420,
    time_limit=480,
)
def refresh_shown_futures_prices(self):
    """Decision 170 / 188: re-read the futures markets pages can show, every ~15 min.

    The same writer as ``refresh_stale_futures_prices`` with both class budgets
    at 0, so ``_take_for_source`` takes every identity row and nothing else, and
    with the served, registered and category-page clocks at
    :data:`SHOWN_REFRESH_MINUTES`. Every price rule, refusal, retirement and the
    venue-closed stamp are the writer's own; this adds no second writer. A market
    the venue reports closed is stamped here and leaves Discover's candidate
    pool on the next base build. Threshold-label work is the hourly pass's.
    Recorded under its own name so the hourly pass's history stays its own.
    """
    from app.tasks.futures_price_refresh import _refresh_stale_futures_prices

    return _tracked_run(
        "shown_futures_refresh",
        _refresh_stale_futures_prices(
            kalshi_budget=0,
            polymarket_budget=0,
            **_shown_refresh_windows(),
            threshold_label_per_run=0,
            game_market_limit=0,
        ),
    )


# --- Polymarket ---

@celery_app.task(bind=True, name="app.tasks.poll_polymarket_markets", soft_time_limit=540, time_limit=600)
def poll_polymarket_markets(self):
    """Poll prediction markets from Polymarket (no API key needed)."""
    from app.tasks.polymarket import _poll_polymarket_markets
    return _tracked_run("poll_polymarket", _poll_polymarket_markets())


@celery_app.task(bind=True, soft_time_limit=240, time_limit=300,
                 name="app.tasks.refresh_registered_tournament_prices")
def refresh_registered_tournament_prices(self):
    """Re-price exactly the Polymarket markets a tournament register pins (UX-P139).

    The scanning poll rotates a 20-page window under Gamma's offset-2000 cap,
    so a given event is re-priced only when the cursor reaches it. Measured
    2026-08-26 that left all 336 US Open round-advancement markets — the entire
    content of the bracket grid — 27 hours old while Polymarket snapshots
    overall were current to the minute. The register names those markets
    exactly, so this asks for them by condition id (a Gamma read that does not
    paginate and is therefore not capped) rather than waiting to be scanned.

    Prices only: never creates a market, never touches identity. ~11 batched
    Gamma calls per run.
    """
    from app.tasks.tournament_price_refresh import _refresh_registered_tournament_prices
    return _tracked_run(
        "tournament_price_refresh", _refresh_registered_tournament_prices()
    )


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360,
                 name="app.tasks.refresh_stale_polymarket_conditions")
def refresh_stale_polymarket_conditions(
    self, budget: int = 0, condition_budget: int = 0
):
    """Re-price the served Polymarket markets the other three rails cannot reach (#3879).

    The discovery scan rotates a 20-page window under Gamma's offset-2000 cap,
    `futures_price_refresh` is addressed by tier and traded volume, and
    `refresh_registered_tournament_prices` is addressed by a committed register.
    A market that is none of those things is written once at ingest and never
    again: measured 2026-09-07, 56,721 of 76,006 served Polymarket futures legs
    had not been read in 24 hours, 9,986 of them on tier-1 markets.

    This one is addressed by a QUERY over served-and-stale legs, and asks Gamma
    for those condition ids directly — the read that does not paginate and is
    therefore not subject to the cap. Prices and, on a closed book with terminal
    prices, grades; it never creates a market or an outcome. Full mechanism and
    the blast radius: ``app/tasks/polymarket_condition_refresh``.

    ``budget`` is a manual-run override for the per-run market cap;
    ``condition_budget`` overrides the per-run CONDITION-ID cap, which is the one
    sized against the wall since #4827 widened the pool to ladders addressed by
    their legs. Both default to 0, meaning "use the module's own sizing".
    """
    from app.tasks.polymarket_condition_refresh import (
        _refresh_stale_polymarket_conditions,
    )

    kwargs: dict[str, int] = {}
    if budget:
        kwargs["budget"] = budget
    if condition_budget:
        kwargs["condition_budget"] = condition_budget
    return _tracked_run(
        "polymarket_condition_refresh",
        _refresh_stale_polymarket_conditions(**kwargs),
    )


@celery_app.task(bind=True, soft_time_limit=180, time_limit=240,
                 name="app.tasks.link_tournament_matchups")
def link_tournament_matchups(self):
    """Bind registered fixtures to the match markets that price them (Q426).

    The draw census asked "does a market exist for this fixture?" once, at the
    ceremony, and wrote `missing` for all 96 US Open R128 fixtures — true then,
    false by the next morning, and never re-asked. Kalshi quoted every one of
    those matches while the cards rendered blank.

    This re-asks on a beat and writes an overlay to Redis. It never writes the
    committed register and can only fill a block the register itself marked
    `missing`; a curated pin is untouchable. Kalshi only, because a Kalshi match
    outcome names its own player and Polymarket's decomposed sub-market is an
    unlabelled Yes/No — see the resolver's docstring for why guessing there
    would trade a blank card for a backwards one.

    One indexed query per tournament, no third-party calls.
    """
    from app.tasks.tournament_matchup_linker import _link_tournament_matchups
    return _tracked_run("tournament_matchup_linker", _link_tournament_matchups())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180,
                 name="app.tasks.sync_tournament_results")
def sync_tournament_results(self):
    """Fetch ESPN's tennis results into Redis for the tournament hub (UX-P139).

    Alex's item 9: "Decided-match scores come from the ESPN API we already use
    for other scores — wire it." ESPN's tennis scoreboard carries the US Open
    with per-set line scores and a winner flag, grouped by slugs that ARE the
    register's own draw names. Nothing in our own tables holds a tennis result:
    checked 2026-08-26, zero `events` rows exist for any registered matchup.

    The fetch lives in a task rather than in the route because a third-party
    call inside a GET is the shape the feed's standing rule forbids by name.
    Two requests every three minutes.
    """
    from app.tasks.tournament_price_refresh import _sync_tournament_results
    return _tracked_run("tournament_results_sync", _sync_tournament_results())


@celery_app.task(bind=True, soft_time_limit=900, time_limit=960, name="app.tasks.backfill_polymarket_history")
def backfill_polymarket_history(self, limit: int = 500, fidelity: int = 60, interval: str = "max", mode: str = "resolved_zero"):
    """Backfill historical prices from Polymarket CLOB API for outcomes with sparse data."""
    from app.tasks.polymarket import _backfill_polymarket_price_history
    return _tracked_run("polymarket_history", _backfill_polymarket_price_history(limit, fidelity, interval, mode))


@celery_app.task(bind=True, soft_time_limit=900, time_limit=960, name="app.tasks.sync_polymarket_resolved")
def sync_polymarket_resolved(self):
    """Scan closed Polymarket events and update market status to 'resolved'."""
    from app.tasks.polymarket import _sync_polymarket_resolved_status
    return _tracked_run("polymarket_resolved_sync", _sync_polymarket_resolved_status())


@celery_app.task(bind=True, soft_time_limit=900, time_limit=960, name="app.tasks.backfill_kalshi_history")
def backfill_kalshi_history(self, limit: int = 500, mode: str = "resolved_zero"):
    """Backfill historical prices from Kalshi candlesticks API for outcomes with sparse data."""
    from app.tasks.kalshi import _backfill_kalshi_price_history
    return _tracked_run("kalshi_history", _backfill_kalshi_price_history(limit, mode))


@celery_app.task(bind=True, soft_time_limit=900, time_limit=960, name="app.tasks.backfill_event_chart_history")
def backfill_event_chart_history(self, event_ids=None, limit: int = 40, dry_run: bool = False):
    """live/035: draw an event's whole win-prob lifetime from its venues' history.

    For prediction-market-native events the `events` row is routinely created
    AFTER the match it describes (the Vallejo v Monfils specimen: event minted
    2026-09-01, market listed 2026-08-27), so every sampler-style win-prob writer
    we have is structurally incapable of the pre-match and in-match curve. Kalshi
    candlesticks and the Polymarket CLOB still hold it.

    Called with `event_ids` for a named repair; called bare it selects the
    thinnest charts still inside Kalshi's retention window.
    """
    from app.tasks.event_chart_backfill import run_event_chart_backfill
    return _tracked_run(
        "event_chart_backfill",
        run_event_chart_backfill(event_ids, limit=limit, dry_run=dry_run),
    )


@celery_app.task(bind=True, soft_time_limit=900, time_limit=960, name="app.tasks.backfill_thin_event_charts")
def backfill_thin_event_charts(self, limit: int = 90):
    """Nightly: pre-warm the thin charts a reader is likely to reach.

    Bounded at both ends (gotcha #41): the floor keeps it off markets Kalshi has
    provably purged, and inside that floor it works oldest-first so the at-risk
    edge is reached before it expires rather than after.

    live/036 (b): its population is no longer "every event we could fix". It is
    the ±7-day reader window on reader-reachable sports — 1,152 events measured,
    down from 44,315 — because the wide version lost ground every night and no
    budget fixed that. Anything outside it fills on demand when someone opens
    the page.
    """
    from app.tasks.event_chart_backfill import run_event_chart_backfill
    return _tracked_run(
        "thin_event_charts", run_event_chart_backfill(None, limit=limit)
    )


@celery_app.task(
    bind=True,
    soft_time_limit=300,
    time_limit=360,
    name="app.tasks.materialize_finished_event_charts",
)
def materialize_finished_event_charts(self, event_ids=None, limit=None):
    """#13606 Part 1: persist complete finished `"all"` `/history` payloads in durable storage."""
    from app.tasks.base import get_task_session
    from app.services.finished_event_history import materialize_finished_event_charts_async

    return _tracked_run(
        "materialize_finished_event_charts",
        materialize_finished_event_charts_async(
            get_task_session, event_ids=event_ids, limit=limit
        ),
    )


@celery_app.task(
    bind=True,
    soft_time_limit=240,
    time_limit=300,
    name="app.tasks.maintain_futures_chart_cache",
)
def maintain_futures_chart_cache(self):
    """#14002 Order #3 (517: A): refresh stale scopes, pre-warm top boards, and prune LRU."""
    from app.tasks.futures_chart_cache import run_maintain_futures_chart_cache

    return _tracked_run(
        "maintain_futures_chart_cache",
        run_maintain_futures_chart_cache(),
    )


@celery_app.task(
    bind=True,
    soft_time_limit=180,
    time_limit=240,
    name="app.tasks.fill_futures_chart_cache_scope",
)
def fill_futures_chart_cache_scope(self, market_id: int, scope_key: str):
    """#14002 Order #3 (517: A): build/resume one `(market_id, scope_key)` chart prefix."""
    from app.tasks.futures_chart_cache import run_fill_futures_chart_cache_scope

    return _tracked_run(
        "fill_futures_chart_cache_scope",
        run_fill_futures_chart_cache_scope(market_id, scope_key),
    )


@celery_app.task(bind=True, soft_time_limit=900, time_limit=960, name="app.tasks.fill_futures_chart_series")
def fill_futures_chart_series(self, market_ids=None, limit: int = 25, dry_run: bool = False):
    """live/059: draw an outright's race from the VENUES' minutes, not our glance.

    `futures_odds_snapshots` is a sampler — roughly one reading per 78 minutes —
    and Kalshi quotes a 33-way field in whole cents, so a week of the US Open
    men's title race renders as fifteen distinct values (measured 2026-09-03:
    Alcaraz 129 points, 20 changes). The CLOB serves 1,441 one-minute points for
    the last day and reaches the January listing at `fidelity=720`; Kalshi's
    candlesticks serve 816 one-minute points for the same day. This fetches
    both, layers them fine-tier-first, blends the venues into the one number the
    doctrine requires, and caches the result per market.

    Called with `market_ids` for a named fill (the concept page's on-demand
    claim does exactly that); called bare it walks the eligible tier-1 outright
    population.
    """
    from app.tasks.futures_chart_series_fill import run_futures_chart_series_fill
    return _tracked_run(
        "futures_chart_series",
        run_futures_chart_series_fill(market_ids, limit=limit, dry_run=dry_run),
    )


@celery_app.task(bind=True, soft_time_limit=240, time_limit=300, name="app.tasks.fill_generic_market_history")
def fill_generic_market_history(self, market_ids=None, dry_run: bool = False):
    """#7351: an ORDINARY market's chart draws the venue history our polls missed.

    PILLAR: TRUTH. `futures_odds_snapshots` is a sampler; a quiet Kalshi binary
    is polled every 1-2 hours and the specimen (market 59165099) served ONE
    observation in seven days while Kalshi's own hourly candlesticks held ten.
    `fill_futures_chart_series` fetches that history already — for concept
    pages, keyed by outcome NAME and blended across venues, which is unsafe for
    a single question (every binary has a "Yes"). This fills the identity-bound
    sibling cache the two generic chart readers consume.

    NAMED MARKETS ONLY, at most `MAX_MARKETS_PER_TASK`. There is no bare mode and
    no beat entry: the only dispatcher is `routes/futures.py`, behind a
    per-market claim and an hourly site-wide budget.

    The series and dated executions are kept in `durable_state_snapshots`
    before the Redis publish. Market metadata records that a bank exists
    (`venue_history_bank`) and which exact contracts use dated executions
    (`dated_trade_outcomes`). Neither stamp moves the market's `updated_at`.
    A dry run writes neither store.
    """
    from app.tasks.generic_market_history_fill import run_generic_market_history_fill
    return _tracked_run(
        "generic_market_history",
        run_generic_market_history_fill(market_ids, dry_run=dry_run),
    )


@celery_app.task(
    bind=True,
    name="app.tasks.backfill_venue_history_gaps",
    soft_time_limit=780,
    time_limit=840,
)
def backfill_venue_history_gaps(self):
    """#11929 PR-A: keep Kalshi's hourly candles for markets settled in the last 45 days.

    PILLAR: TRUTH. SHIP: a settled futures market keeps the price journey the
    venue recorded, past the 47-86 day purge. Writes `venue_history_points`
    and `venue_history_backfill_progress` only; nothing reads them yet (serving
    is PR-B). Off unless `VENUE_GAP_BACKFILL_ENABLED` is set on
    `bainluck-heavy`: off, the body returns before Redis, the database or the
    venue. Bounds and the cohort: :mod:`app.tasks.venue_history_backfill`.
    """
    from app.tasks.venue_history_backfill import (
        LEASE_TTL_S,
        TASK_LABEL,
        TASK_NAME,
        backfill_enabled,
        run_venue_history_backfill,
    )
    from app.utils.single_flight import single_flight

    if not backfill_enabled():
        return {"task": TASK_LABEL, "status": "disabled", "terminal": "skipped"}
    with single_flight(TASK_NAME, ttl_seconds=LEASE_TTL_S) as lease:
        if not lease.acquired:
            return lease.skipped_result()
        return _tracked_run(TASK_LABEL, run_venue_history_backfill())


@celery_app.task(bind=True, soft_time_limit=900, time_limit=960, name="app.tasks.backfill_thirty_day_charts")
def backfill_thirty_day_charts(
    self, limit: int = 200, dry_run: bool = False,
    min_period_minutes=None, only_tier=None,
):
    """live/039: the ONE-TIME drain of the last 30 days of attached events.

    Alex: "if we had Polymarket integration we could backfill all the events we
    don't have probabilities for from the last 30 days."

    Deliberately NOT on the beat schedule. The two steady-state rails already
    exist — `backfill_thin_event_charts` pre-warms the ±7-day reader window and
    `plan_on_demand_fill` catches what a reader opens — and this is the one-off
    backlog bite those two were told to stop chasing. It checkpoints per tier in
    Redis and is re-triggered until its verdict is TERMINAL: `drained` (every
    event asked and answered) or `drained_with_failures` (it gave up on events
    the venue would not serve). Anything else means there is more behind it.
    """
    from app.tasks.chart_backfill_thirty_day import run_thirty_day_chart_drain
    return _tracked_run(
        "thirty_day_chart_drain",
        run_thirty_day_chart_drain(
            limit=limit, dry_run=dry_run,
            min_period_minutes=min_period_minutes, only_tier=only_tier,
        ),
    )


@celery_app.task(bind=True, soft_time_limit=900, time_limit=960, name="app.tasks.backfill_kalshi_settled")
def backfill_kalshi_settled(self, limit: int = 5000, only_series=None):
    """Recover prices from Kalshi settled events API (much faster than candlesticks).

    ``only_series`` (#227 Item 2) pins the scan to specific series prefixes (e.g.
    ``["KXPGA"]`` for the Open) to settle an already-concluded event NOW."""
    from app.tasks.kalshi import _backfill_from_settled_events
    return _tracked_run("kalshi_settled", _backfill_from_settled_events(limit, only_series=only_series))


@celery_app.task(
    bind=True,
    soft_time_limit=900,
    time_limit=960,
    name="app.tasks.sweep_kalshi_resolution_window",
)
def sweep_kalshi_resolution_window(self, limit: int = 500, concurrency: int = 6):
    """CAL-P998 / D47 (#2771): converge `resolution_date` off Kalshi's backstop.

    The repair has existed since CAL-P989 and the predicate was corrected in
    CAL-P992. What it has never had is a beat — and #2771's last open acceptance
    line says why that is not a nicety:

        > **The sweep is scheduled, not attended.** The population refills
        > daily; a one-off cannot hold it.

    Measured 2026-09-03: 5,143 sealed rows at 05:00Z, **5,137** at 22:0xZ. The
    population is not draining, and each sealed row renders a dead last-trade
    price as a live probability the moment Kalshi finalizes it (gotcha #33 —
    the open-market poll can never re-enumerate a finalized market, which is
    exactly why nothing else in the system corrects these).

    Bounded by construction: one batch of `limit`, ordered `updated_at ASC`, so
    every write refreshes the stamp and the sweep ROTATES instead of re-reading
    its own head.

    It writes the two date columns, and — since CAL-P1019 / #2722 — `status`
    and `settled_at` when the VENUE itself reports every leg of the event
    `settled`/`finalized`. That second half exists because 20% of the settled
    cohort (10 of 49 sampled at the venue, 2026-09-02) finalises EARLY and keeps
    a future `close_time`, so no date and no date predicate can ever reach it.
    It still writes NO GRADE — never `is_winner`, never a price (CAL-P061's
    constraint and #1852's line, both inherited unchanged).
    """
    from app.tasks.kalshi_resolution_sweep import run_sweep
    # #12512: the same night also withdraws rows the venue has forgotten.
    return _tracked_run(
        "kalshi_resolution_window",
        run_sweep(limit=limit, concurrency=concurrency, withdraw_forgotten=True),
    )


@celery_app.task(
    bind=True,
    soft_time_limit=240,
    time_limit=300,
    name="app.tasks.grade_fresh_kalshi_settlements",
)
def grade_fresh_kalshi_settlements(self, limit: int = 2000):
    """#1121 residual: publish a finished game's GRADES within the half hour.

    `settle_kalshi_recent_finals` below already reaches a finished game's Kalshi
    rows in minutes and flips `status` — and says in its own docstring that it
    "Writes NO grade". Nothing else grades on that timescale. Grading lives in
    band 1 of `_backfill_kalshi_winners`, inside the 35-phase `backfill_winners`
    omnibus, which runs `crontab(minute=45, hour="3,9,15,21")`. So the product
    has an event-keyed arm at a 10-minute cadence that can only say "this is over"
    and a population-keyed arm at a 6-hour cadence that can say what happened.

    The reader-visible consequence, and the residual #1121's ordering fix leaves
    behind: a game whose whistle falls just after a cycle shows "Resolved" over
    ungraded props until the next one. Sunday's Cowboys-Giants was lucky — it
    ended ~03:30Z, 15 minutes before the 03:45Z cycle. A game ending at 04:00Z —
    every West Coast kickoff, every Monday-nighter — waits five and three
    quarter hours, which is the whole of the following morning.

    Ordering could not fix this and neither could a bigger band. #1121 moved the
    right tickers to the head of the queue; this moves the queue. They are the
    same 400 rows: the fast lane calls the SAME selector with the SAME
    `_fresh_settlement_budget(limit)`, so it asks the venue about exactly the
    tickers the omnibus would have asked about at :45 — never different ones,
    only sooner. Band 2 (the 71k alphabetical tail) is skipped, not discarded:
    it is the expensive half, it has no reader waiting on it, and its cursor is
    left strictly untouched (see `fast_lane_only` in `backfill_winners.py` for
    the delete-branch trap that costs).

    BOUNDED: 400 recency tickers + at most `_EARLY_SETTLED_MAX_TICKERS` (100)
    early-settled ones, one `GET /events/{ticker}` each at concurrency 5. The
    whole three-band phase measured 110.7s on production 2026-09-14 09:45Z at
    2,050 tickers, so this ~500-ticker slice is ~27s against a 240s soft limit.
    Half-hourly, that is ~24,000 venue reads a day where the omnibus made ~8,200
    — Kalshi is key-authenticated with no monthly quota (unlike The Odds API,
    whose 5M budget this never touches), and concurrency is unchanged, so the
    cost is calls, not contention. It also self-drains: a graded market leaves
    band 1 by the selector's own authority clause, so the steady-state band is
    small and today's 3,945-ticker backlog is a starting condition, not a load.

    ON `realtime`, NOT `background`, for the reason `settle_kalshi_recent_finals`
    measured and wrote down: `background` runs `--concurrency=2` against ~57
    beats with `task_acks_late=False`, so a release destroys a reserved message
    leaving no success, no failure and no start marker. A latency bar cannot be
    met on a queue with that failure mode, and this task is nothing BUT a latency
    bar — the omnibus at :45 is already the correctness backstop, so a dropped
    fast-lane run costs lateness and never a grade. `expires` at one period so a
    run that could not be served is discarded rather than queued behind the next.
    """
    from app.tasks.backfill_winners import _backfill_kalshi_winners
    return _tracked_run(
        "kalshi_fresh_grades",
        _backfill_kalshi_winners(limit=limit, fast_lane_only=True),
    )


@celery_app.task(
    bind=True,
    soft_time_limit=240,
    time_limit=300,
    name="app.tasks.settle_kalshi_recent_finals",
)
def settle_kalshi_recent_finals(self, limit: int = 200, concurrency: int = 6):
    """#4655: reach a FINISHED GAME's Kalshi tickers in minutes, not fortnights.

    Kalshi settled the NFL opener's 842 markets at 2026-09-10 03:28:38Z, two
    minutes after our own event went `completed`. Two hours later all 61 of our
    rows still read `status='open'`, so the page kept a live-looking price on a
    game that was over. Repo-wide that moment: 1,181 Kalshi rows held `open`
    past a passed `commence_time` over six hours.

    The two existing arms cannot fix that, and not for want of tuning. Both are
    POPULATION sweeps: `backfill_kalshi_settled` runs 4x daily and was
    hard-killed on its 05:00Z run, and `sweep_kalshi_resolution_window` walks
    12,244 eligible rows at 500 a night — ordered `updated_at ASC`, which puts a
    just-finished game LAST, because it was polled until minutes ago and so
    carries the newest stamp in the population. This arm is keyed on the EVENT
    instead, so its bound is the beat period rather than the cycle length.

    ON `realtime`, NOT `background`, and that is load-bearing. `background` runs
    `--concurrency=2` against 57 beats, and with `task_acks_late=False` a message
    reserved by a worker is acked before it executes — so a release cycles the
    dyno and the message is destroyed leaving no trace at all, not a success, not
    a failure, not even a start marker. That is the shape
    `sweep_kalshi_resolution_window` is currently in: registered, firing as
    recently as 2026-09-05, and holding NO task-metrics key in the 48h TTL
    window despite two scheduled firings, across a night with a release every
    ~18 minutes. A 30-minute bar cannot be met on a queue with that failure mode.

    Bounded by construction: one batch of `limit` legs, freshest-final first,
    over a six-hour window (measured 2026-09-10: 29 events / 603 open legs).
    Writes NO grade — never `is_winner`, never a price (CAL-P061 / #1852,
    inherited unchanged from the shared `UPDATE_SQL`).
    """
    from app.tasks.kalshi_resolution_sweep import run_recent_finals
    return _tracked_run(
        "kalshi_recent_finals",
        run_recent_finals(limit=limit, concurrency=concurrency),
    )


@celery_app.task(
    bind=True,
    soft_time_limit=240,
    time_limit=300,
    name="app.tasks.settle_kalshi_settled_feed",
)
def settle_kalshi_settled_feed(self, concurrency: int = 6):
    """#2722: close a Kalshi question the venue finalized EARLY, within 10 minutes.

    A market Kalshi decides before its scheduled close keeps a future
    `close_time` (10 of 49 settled events sampled at the venue, 2026-09-02), so
    no date reaches it, and nothing else in our row changes either. The three
    arms above all select on a fact in our row; this one selects on the venue's.
    It walks `GET /markets?status=settled` forward by `settlement_ts` from a
    durable watermark, matches the settled EVENT tickers to our `open` rows,
    and hands them to the shared all-legs read and `UPDATE_SQL`.

    CERT-4117 blocked the first repair because it rode the population sweep's
    rotating cursor, so a newly admitted row could wait a full cycle. This arm
    never reads that cursor. Each run walks the HEAD (the newest settlements)
    before the one-time BACKLOG back to the venue's retention floor, so a fresh
    early final is never queued behind history, and a matched row whose event
    read errors is kept on a durable OWED list, retried first every run, with
    the run reading `partial` until it is paid. A late listing is read again:
    a RELIST walk re-reads every stamp until a read of it happened a whole
    period plus five minutes after it (a durable certified mark, never the
    head's step), and a TRAIL walk re-reads every window in full a day behind
    the present.

    ON `realtime`, `expires` one period, for `settle_kalshi_recent_finals`'s
    measured reason: a dropped message on `background` leaves no trace. A
    dropped run here costs one period of lateness and nothing else, because the
    watermark only moves after a window is walked.

    Bounded per run: 120 venue pages, 300 matched rows (50 owed). Writes NO grade
    (CAL-P061 / #1852, inherited unchanged from `UPDATE_SQL`).
    """
    from app.tasks.kalshi_resolution_sweep import run_settled_feed
    return _tracked_run(
        "kalshi_settled_feed",
        run_settled_feed(concurrency=concurrency),
    )


@celery_app.task(
    bind=True,
    soft_time_limit=240,
    time_limit=300,
    name="app.tasks.capture_kalshi_resolved_voids",
)
def capture_kalshi_resolved_voids(self, limit: int = 60, concurrency: int = 6):
    """#7035: record that the VENUE VOIDED a postponed fixture, so the page can
    stop saying "No result reported" about a game nobody ever played.

    Every selection in `kalshi_resolution_sweep` opens with
    `futures_markets.status = 'open'`, and a postponed fixture has usually
    already been closed by one of them. Measured on production 2026-09-23:
    event 15312871 (Levante v Bilbao) holds four Kalshi families, all four
    `status='resolved'` with `settled_at` set, event `suspended`, every leg
    ungraded, and nothing recording WHY. Kalshi's own payload says it plainly —
    all three moneyline legs `finalized` with `result='scalar'` — and the sweep
    was reading `status` off that payload and discarding `result`.

    489 such rows over 324 events sit in the 14-day band. They are unreachable
    from every existing arm, so this is a separate task rather than another
    screen: it wants the opposite `status`, and it must not spend
    `settle_kalshi_recent_finals`'s 30-minute bar explaining postponements
    (CERT-3324, which blocked the first presentation for injecting its specimen
    past the selection instead of through it).

    ON `realtime`, for the reason its sibling measured and wrote down:
    `background` runs `--concurrency=2` against ~57 beats with
    `task_acks_late=False`, so a release destroys a reserved message leaving no
    success, no failure and no start marker.

    Bounded and self-draining: one batch of `limit`, oldest kick-off first, and
    every row gets a DURABLE answer — `venue_voided` when the venue declined to
    grade, `venue_void_checked_at` when it did — so nothing is asked twice. A
    sampled 4-in-14 of this band is a real void; the other 10 are the refusals
    that stamp must remember. Writes NO grade: never `is_winner`, never a price
    (#1852 / CAL-P061), and it withholds the shared settlement UPDATE from this
    population so an explanation can never re-date a settled row.
    """
    from app.tasks.kalshi_resolution_sweep import run_resolved_voids
    return _tracked_run(
        "kalshi_resolved_voids",
        run_resolved_voids(limit=limit, concurrency=concurrency),
    )


@celery_app.task(bind=True, soft_time_limit=420, time_limit=480, name="app.tasks.backfill_settled_gap_creation")
def backfill_settled_gap_creation(self, limit: int = 1500):
    """#138/#995: create Kalshi markets that opened+settled during the 2026-06-09→
    07-08 creation freeze (gotcha #38) — invisible to the open-poll and only
    UPDATEd (never created) by backfill_kalshi_settled. Bounded + resumable."""
    from app.tasks.kalshi import _backfill_settled_gap_creation
    return _tracked_run("kalshi_gap_creation", _backfill_settled_gap_creation(limit))


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.recover_datagolf_participation")
def recover_datagolf_participation(self, limit: int = 150):
    """#994 recover-first: reclassify wrongly-VOIDed DataGolf losers back into the
    calibration curve. Dedicated task (NOT a backfill_winners phase) because that
    pipeline is budget-starved before Phase 0g; this drains the ~17K DNP cohort
    reliably (bounded + resumable, quota-polite)."""
    from app.tasks.backfill_winners import _recover_datagolf_participation
    return _tracked_run("datagolf_recovery", _recover_datagolf_participation(limit=limit))


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180, name="app.tasks.regrade_polymarket_under_signflip")
def regrade_polymarket_under_signflip(self):
    """#145 Item 1: run the #137 Polymarket Under/No sign-flip re-grade as a
    DEDICATED task. It was a backfill_winners phase positioned AFTER
    calibration_prices, but that pipeline hits its 840s budget guard and returns
    partial (stopped_before=calibration_prices) BEFORE the #137 integrity block
    ever runs — so the regrade applied 0 despite ~36K rows matching in prod. This
    single cheap set-based UPDATE (flips cp AND opening, so it's durable against a
    later cal-price fallback) drains the class reliably each cycle. Idempotent."""
    from app.tasks.backfill_winners import _regrade_polymarket_under_signflip
    return _tracked_run("poly_under_signflip", _regrade_polymarket_under_signflip())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180, name="app.tasks.unresolve_datagolf_premature")
def unresolve_datagolf_premature(self):
    """#146 Item 2: starvation sibling of the #145 poly flip. The #137
    calibration-integrity block runs AFTER calibration_prices, which the
    backfill_winners budget guard stops before — so this un-resolve of
    prematurely-resolved DataGolf markets never runs in prod. Dedicated task;
    cheap idempotent set-based UPDATE."""
    from app.tasks.backfill_winners import _unresolve_datagolf_premature
    return _tracked_run("datagolf_premature_unresolve", _unresolve_datagolf_premature())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180, name="app.tasks.null_impossible_both_sides_openings")
def null_impossible_both_sides_openings(self):
    """#146 Item 2: starvation sibling of the #145 poly flip (same budget guard).
    Nulls impossible both-sides=1.0 binary openings/cp that poison the calibration
    curve. Dedicated task; cheap idempotent set-based UPDATE."""
    from app.tasks.backfill_winners import _null_impossible_both_sides_openings
    return _tracked_run("impossible_both_sides_null", _null_impossible_both_sides_openings())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180, name="app.tasks.correct_both_winner_guess_side")
def correct_both_winner_guess_side(self):
    """#997: starvation sibling of the #146 integrity beats. Demotes the tier-0
    guess side of a both-winner mutually-exclusive binary to loser when a
    strictly-higher authority sibling already won. The in-drain call is
    budget-guarded out on heavy cycles, so this dedicated beat guarantees it
    runs. Cheap idempotent set-based UPDATE."""
    from app.tasks.backfill_winners import _correct_both_winner_guess_side
    return _tracked_run("both_winner_guess_flip", _correct_both_winner_guess_side())


@celery_app.task(bind=True, soft_time_limit=720, time_limit=780, name="app.tasks.repair_openings_from_first_snapshot")
def repair_openings_from_first_snapshot(self, scan: int = 50000):
    """#7665: the fifth starvation sibling — Phase 0c-repair, as its own beat.

    `PHASE_0C_REPAIR_SQL` has one in-pipeline call site, `retro_repair_tagging`,
    and it sits five `_cannot_afford` gates below the budget exit that
    backfill_winners' own source calls "not the rare path, the ONLY path"
    (#4658). So #7648's clause — merged, released, live in the slug — promotes
    nothing in production, and neither does any other opening this phase would
    restore. Same cause and same remedy as `compute_calibration_prices` (#180),
    `regrade_polymarket_under_signflip` (#145),
    `null_impossible_both_sides_openings` (#146) and
    `correct_both_winner_guess_side` (#997).

    Unlike those four this one needs a cursor: its population does not shrink,
    because a resolved outcome with no honest pre-`resolution_date` snapshot is
    unrepairable and keeps matching the selector forever. See the drain's
    docstring for why it advances over what it EXAMINED and why it still wraps.

    `background`, not `heavy`, deliberately: the ship is "the phase actually
    runs", and the heavy app converges to master on its own cadence while the
    main app carries every release (notice 48).
    """
    from app.tasks.backfill_winners import _repair_openings_from_first_snapshot
    return _tracked_run(
        "opening_repair_drain", _repair_openings_from_first_snapshot(scan=scan)
    )


@celery_app.task(bind=True, soft_time_limit=900, time_limit=960, name="app.tasks.kalshi_cliff_drain")
def kalshi_cliff_drain(self, limit: int = 400):
    """#1586 / #14296: backfill Kalshi candle history across live and archive tiers.

    Prioritizes uncovered outcomes nearest Kalshi's live historical cutoff via
    ``/markets/candlesticks`` and recovers older settled cohorts from
    ``/historical/markets/{ticker}/candlesticks``, advancing resumable Redis
    watermarks per run."""
    import time as _time

    from app.tasks.kalshi_cliff import run_cliff_drain
    from app.utils.heartbeat import ping_heartbeat
    from app.utils.task_verdict import raise_if_failed_verdict

    # Leave the soft limit a margin: the drain banks its watermark at the
    # deadline, so a truncated run is resumable rather than lost.
    result = _tracked_run(
        "kalshi_cliff_drain",
        run_cliff_drain(limit=limit, deadline=_time.monotonic() + 780),
    )
    raise_if_failed_verdict("kalshi_cliff_drain", result)
    if isinstance(result, dict) and result.get("terminal") in {"complete", "partial"}:
        ping_heartbeat("HEARTBEAT_URL_KALSHI_CLIFF")
    return result


@celery_app.task(
    bind=True,
    soft_time_limit=900,
    time_limit=960,
    name="app.tasks.run_settlement_sweep",
)
def run_settlement_sweep(self, budget: int = 0, concurrency: int = 0):
    """#2077 (queue 419): drain the settlement-capture backlog on a schedule.

    The runner is certified and unchanged — CERT-405 / `C-CAPTURE-AUTH-BACKOFF-1`
    GREEN, `C-CAPTURE-LIVELOCK-1` GREEN — and it has fired twice in production,
    3,000 rows each night with `rate_limited` 0. Both fires happened because a
    person pasted a `heroku run:detached` line. This is that line, on beat.

    Nothing here plans, queries or writes: it opens a session and calls
    `run_sweep`. Full reasoning — why no explicit sweep label is passed, why the
    deadline sits inside the soft limit, and why the four terminals must survive
    the wrapper — is in `app/tasks/settlement_sweep`, with a gate per property in
    `tests/test_settlement_sweep_beat.py`.
    """
    from app.services.settlement_sweep_runner import DEFAULT_BUDGET, DEFAULT_CONCURRENCY
    from app.tasks.settlement_sweep import SWEEP_DEADLINE_S, _run_settlement_sweep

    return _tracked_run(
        "settlement_sweep",
        _run_settlement_sweep(
            budget=budget or DEFAULT_BUDGET,
            concurrency=concurrency or DEFAULT_CONCURRENCY,
            deadline_s=SWEEP_DEADLINE_S,
        ),
    )


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.backfill_kalshi_candlestick")
def backfill_kalshi_candlestick(self, limit: int = 500):
    """Backfill hourly snapshots from Kalshi candlestick API for sparse outcomes."""
    from app.tasks.kalshi import _backfill_candlestick_snapshots
    return _tracked_run("kalshi_candlestick", _backfill_candlestick_snapshots(limit))


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.backfill_kalshi_volume")
def backfill_kalshi_volume(self):
    """Fast volume-only backfill — skips all phases except volume writes."""
    from app.tasks.kalshi import _backfill_volume_only
    return _tracked_run("kalshi_volume", _backfill_volume_only())


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.backfill_kalshi_trades")
def backfill_kalshi_trades(self, limit: int = 500):
    """Backfill snapshots from Kalshi trade history for outcomes missing cal_prob."""
    from app.tasks.kalshi import _backfill_trade_history
    return _tracked_run("kalshi_trades", _backfill_trade_history(limit))


@celery_app.task(bind=True, soft_time_limit=840, time_limit=900, name="app.tasks.backfill_polymarket_winners")
def backfill_polymarket_winners(self, limit: int = 10000, market_ids: list | None = None):
    """Resolve Polymarket winners from Gamma API settlement data.

    #6110: `market_ids` targets named markets instead of the cursor-paced sweep,
    for a defect a sentinel filed by id — the scheduled call passes none and is
    unchanged. A targeted run never moves the shared cursor.
    """
    from app.tasks.backfill_winners import _backfill_polymarket_winners_from_api
    # #10765: the scheduled sweep also grades what settled in the last 72h
    # first; a targeted run names its own rows and never takes the head.
    return _tracked_run(
        "polymarket_winners",
        _backfill_polymarket_winners_from_api(
            limit, market_ids=market_ids, recency_head=not market_ids
        ),
    )


@celery_app.task(bind=True, soft_time_limit=840, time_limit=900, name="app.tasks.clob_resolve_drain")
def clob_resolve_drain(self, limit: int = 300, dry_run: bool = False):
    """#989: authoritatively re-resolve the curve-dropped Polymarket cohort
    (pass2_loser/all_losers) via the CLOB API. Writes is_winner with
    resolution_source='clob_authoritative' for the confident resolved_direct /
    resolved_name_match tiers only; void/ambiguous stay excluded. Cursor-resumable."""
    from app.tasks.clob_resolve import (
        clob_resolve_drain as _drain,
        _DEFAULT_WRITE_TIERS,
    )
    # Amendment 1 — ordinal tier CAPPED ENABLE (#989 Item 2, Queue #124). Batch-0
    # PASSED (25/25 label-agree, 0 disagreements, vintage-stratified). Enable the
    # ordinal tier in the beat, capped at _ORDINAL_FIRST_BATCH_CAP=2,000 cumulative
    # writes (Redis-tracked; the drain stops writing ordinal once the cap is hit).
    # The cap holds until winrate + curve stability are verified on the first
    # ≤2,000; uncapping for the full ~15K drain is a deliberate later step.
    tiers = _DEFAULT_WRITE_TIERS + ("resolved_ordinal",)
    return _tracked_run("clob_resolve_drain", _drain(
        limit=limit, dry_run=dry_run, write_tiers=tiers, enable_ordinal=True,
    ))


@celery_app.task(bind=True, soft_time_limit=840, time_limit=900, name="app.tasks.clob_never_graded_forward")
def clob_never_graded_forward(self, limit: int = 300, dry_run: bool = False):
    """#1912: grade Polymarket markets that settled lately and that nothing graded.

    The Gamma winner job hands every `0x` market to the CLOB rail, and the
    scheduled drain above only ever picks the OTHER set (heuristically graded
    ones), so a newly settled market nobody graded had no owner. This run asks
    the CLOB about up to `limit` markets that resolved in the last 30 days and
    whose legs all have no grade source, and writes the winner it names under
    the separate label `clob_never_graded`. Voids and unclear answers stay
    ungraded. It stops by itself after the first 2,000 markets; every bound is
    in `clob_resolve.clob_resolve_drain`. The older backlog stays with the
    attended repair (`repair_pm_never_graded`).
    """
    from app.tasks.clob_resolve import (
        _COHORT_NEVER_GRADED,
        _DEFAULT_WRITE_TIERS,
        clob_resolve_drain as _drain,
    )
    return _tracked_run("clob_never_graded_forward", _drain(
        limit=limit, dry_run=dry_run, write_tiers=_DEFAULT_WRITE_TIERS,
        cohort=_COHORT_NEVER_GRADED,
    ))


# --- Categorization ---

@celery_app.task(bind=True, name="app.tasks.categorize_futures")
def categorize_futures_task(self, limit: int = 100, force_llm: bool = False):
    """Categorize uncategorized futures markets (background task)."""
    from app.tasks.futures import _categorize_futures_impl
    return run_async(_categorize_futures_impl(limit, force_llm))


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360, name="app.tasks.recategorize_other")
def recategorize_other_task(self, limit: int = 500, from_category: str = None):
    """Re-run rules on 'other' (or specified category) markets to fix miscategorizations."""
    from app.tasks.futures import _recategorize_other_impl
    return _tracked_run("recategorize_other", _recategorize_other_impl(limit, from_category=from_category))


@celery_app.task(bind=True, soft_time_limit=900, time_limit=960, name="app.tasks.regenerate_tags")
def regenerate_tags_task(self, limit: int = 5000, category: str = None):
    """Regenerate category_tags for existing markets using current patterns."""
    from app.tasks.futures import _regenerate_tags_impl
    return run_async(_regenerate_tags_impl(limit, category=category))


@celery_app.task(bind=True, name="app.tasks.mark_resolved_futures")
def mark_resolved_futures(self):
    """Resolve venue winners; Kalshi never resolves from a stored date alone."""
    from app.tasks.futures import _mark_resolved_impl
    return run_async(_mark_resolved_impl())


@celery_app.task(bind=True, name="app.tasks.resolve_winners", soft_time_limit=540, time_limit=600)
def resolve_winners(self, limit: int = 2000):
    """RETIRED from the beat schedule 2026-07-06 (#991) — kept dormant/registered
    for a cheap re-add, NOT currently dispatched. See the retirement note at the
    'backfill-historical-links' beat entry for the bounded re-add path.

    Dedicated winner resolution — API settlement + score-based only.

    Runs independently from the full backfill_winners pipeline, which
    spends most of its 14-min budget on calibration price computation,
    DataGolf leaderboards, golf/hockey commence_time fixes, and other
    non-resolution work. This task focuses solely on resolving is_winner
    from authoritative sources.
    """
    from app.tasks.backfill_winners import _resolve_winners_only
    return _tracked_run("resolve_winners", _resolve_winners_only(limit=limit))


@celery_app.task(bind=True, name="app.tasks.backfill_winners", soft_time_limit=840, time_limit=900)
def backfill_winners(self, dry_run: bool = False, limit: int = 2000):
    """Backfill is_winner on FuturesOutcome from Kalshi settlement + Polymarket resolution."""
    from app.tasks.backfill_winners import _backfill_all_winners
    return _tracked_run("backfill_winners", _backfill_all_winners(dry_run=dry_run, limit=limit))

@celery_app.task(bind=True, name="app.tasks.check_snapshot_sparsity", soft_time_limit=600, time_limit=660)
def check_snapshot_sparsity(self):
    """Daily check for sparse snapshot events + auto-backfill from historical API."""
    from app.tasks.snapshot_sparsity import _check_and_backfill
    try:
        result = _tracked_run("check_snapshot_sparsity", _check_and_backfill())
        return result
    except Exception as exc:
        logger.exception("check_snapshot_sparsity failed")
        raise self.retry(exc=exc, countdown=300)


@celery_app.task(bind=True, name="app.tasks.backfill_historical_odds", soft_time_limit=1800, time_limit=1860)
def backfill_historical_odds_task(self, sport: str = "baseball_mlb", days_back: int = 30, max_events: int = 500):
    """Backfill sparse events from The Odds API historical endpoint. Runs in background."""
    from app.tasks.snapshot_sparsity import _backfill_historical_for_sport
    try:
        result = _tracked_run(
            "backfill_historical_odds",
            _backfill_historical_for_sport(sport=sport, days_back=days_back, max_events=max_events),
        )
        return result
    except Exception as exc:
        logger.exception("backfill_historical_odds failed for %s", sport)
        raise self.retry(exc=exc, countdown=60, max_retries=1)


@celery_app.task(bind=True, name="app.tasks.lookup_and_backfill_extids", soft_time_limit=1800, time_limit=1860)
def lookup_and_backfill_extids_task(self, sport: str = "baseball_mlb", days_back: int = 30, max_events: int = 50):
    """Find events without external_id, look them up in historical API, link and backfill."""
    from app.tasks.snapshot_sparsity import _lookup_and_backfill_missing_extids
    try:
        result = _tracked_run(
            "lookup_and_backfill_extids",
            _lookup_and_backfill_missing_extids(sport=sport, days_back=days_back, max_events=max_events),
        )
        return result
    except Exception as exc:
        logger.exception("lookup_and_backfill_extids failed for %s", sport)
        raise self.retry(exc=exc, countdown=60, max_retries=1)






@celery_app.task(bind=True, name="app.tasks.backfill_historical_links", soft_time_limit=300, time_limit=360)
def backfill_historical_links(self, batch_size: int = 100):
    """Link past-game Kalshi markets to their closed/completed events."""
    from app.tasks.prediction_market_matching import _backfill_historical_links
    return run_async(_backfill_historical_links(batch_size=batch_size))


@celery_app.task(bind=True, name="app.tasks.fix_outcome_names")
def fix_outcome_names(self):
    """Fix Polymarket outcome names using groupItemTitle from Gamma API."""
    from app.tasks.futures import _fix_outcome_names_impl
    return run_async(_fix_outcome_names_impl())


# --- ESPN ---

@celery_app.task(bind=True, name="app.tasks.enrich_events_metadata")
def enrich_events_metadata(self, limit: int = 50):
    """Enrich events with LLM-generated metadata."""
    from app.tasks.espn_sync import _enrich_events_metadata
    return run_async(_enrich_events_metadata(limit))


@celery_app.task(bind=True, name="app.tasks.sync_espn_live_events")
def sync_espn_live_events(self):
    """Sync live event data from ESPN for all sports with active games.

    #3251: 60 s beat against a measured p95 of 81 s — it laps, so it takes an
    in-flight lease and a delivery that finds one held declines.
    """
    from app.tasks.espn_sync import _sync_espn_live_events
    from app.utils.single_flight import single_flight

    with single_flight("app.tasks.sync_espn_live_events") as lease:
        if not lease.acquired:
            return lease.skipped_result()
        return _tracked_run("espn_sync", _sync_espn_live_events())


@celery_app.task(bind=True, name="app.tasks.backfill_team_logos")
def backfill_team_logos(self):
    """Fetch all teams from ESPN's /teams endpoint and fill in missing logos."""
    from app.tasks.espn_sync import _backfill_team_logos
    return run_async(_backfill_team_logos())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=150, name="app.tasks.sync_espn_standings_records")
def sync_espn_standings_records(self):
    """#13241: refresh college basketball Team.current_record from ESPN standings.

    Updates existing Team rows matched by verified `(sport_id, espn_id)` only;
    never creates Team rows and leaves rows untouched when ESPN is dark or
    serving preseason standings.
    """
    from app.tasks.espn_sync import _sync_espn_standings_records
    return _tracked_run("sync_espn_standings_records", _sync_espn_standings_records())


@celery_app.task(bind=True, soft_time_limit=900, time_limit=960, name="app.tasks.ensure_perf_indexes")
def ensure_perf_indexes(self):
    """#1197: build the missing team-route event indexes CONCURRENTLY at runtime
    (gotcha #31 — never in a migration). High time limit: CONCURRENTLY on the
    events table can take a while; idempotent (IF NOT EXISTS)."""
    from app.utils.ensure_indexes import ensure_perf_indexes as _run
    return run_async(_run())


@celery_app.task(bind=True, name="app.tasks.cleanup_bad_espn_matches")
def cleanup_bad_espn_matches(self):
    """Validate existing ESPN ID assignments and clear bad matches."""
    from app.tasks.espn_sync import _cleanup_bad_espn_matches
    return run_async(_cleanup_bad_espn_matches())


@celery_app.task(bind=True, name="app.tasks.backfill_box_scores")
def backfill_box_scores(self, limit: int = 100, priority_calibration: bool = False):
    """Fetch ESPN box scores for completed events missing box_score_data, after
    one small page of old finals still stored 0 to 0 (#980)."""
    from app.tasks.zero_final_recheck import run_scheduled_score_job
    return _tracked_run("backfill_box_scores", run_scheduled_score_job(limit=limit, priority_calibration=priority_calibration))


@celery_app.task(bind=True, name="app.tasks.backfill_espn_ids")
def backfill_espn_ids(self, limit: int = 1000):
    """Match completed events to ESPN IDs for box score backfilling."""
    from app.tasks.espn_sync import _backfill_espn_ids
    return run_async(_backfill_espn_ids(limit=limit))


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360, name="app.tasks.sync_tennis_from_espn")
def sync_tennis_from_espn(self, limit: int = 1000, dates: str = None):
    """Anchor tennis events to ESPN competitions and let ESPN write their state.

    The sport `espn_sync` never covered: zero of 30,199 tennis rows carried an
    `espn_id` on 2026-09-02, so the authority had no channel to correct a tennis
    fixture and a wall-clock staleness net corrected it instead — three US Open
    rows holding `live` and a `completed_at` at once. lane1/057 STEP 0.
    """
    from app.tasks.espn_sync import _sync_tennis_from_espn
    return _tracked_run("tennis_espn_sync", _sync_tennis_from_espn(limit=limit, dates=dates))


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.backfill_espn_win_prob")
def backfill_espn_win_prob(self, limit: int = 200, oldest_first: bool = False):
    """Backfill ESPN win probability history for completed events with sparse snapshots.

    oldest_first=True reaches the OLD tail the newest-first pass starves (gotcha #41).
    """
    from app.tasks.espn_sync import _backfill_espn_win_probability
    return _tracked_run("espn_win_prob_backfill", _backfill_espn_win_probability(limit, oldest_first))


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360, name="app.tasks.compute_game_moments")
def compute_game_moments(self, limit: int = 60):
    """THE MOMENTS ENGINE (#1168): join scoring plays to win-prob swings for
    recently-completed MLB games, persist confident moments, and report the MLB
    ground-truth agreement rate. Soft limit set because it makes per-event MLB API
    calls (gotcha #51)."""
    from app.tasks.game_moments import _compute_game_moments
    return _tracked_run("game_moments", _compute_game_moments(limit=limit))


# --- Team Linking (Futures → Teams) ---

@celery_app.task(
    bind=True,
    soft_time_limit=240,
    time_limit=270,
    name="app.tasks.backfill_team_links",
)
def backfill_team_links(self, limit: int = 200, use_llm: bool = True):
    """Backfill team_id on futures outcomes and market_tier on futures markets."""
    from app.tasks.team_linking import _backfill_team_links
    return _tracked_run("backfill_team_links", _backfill_team_links(limit, use_llm))


@celery_app.task(bind=True, name="app.tasks.backfill_canonical_keys")
def backfill_canonical_keys(self, limit: int = 500):
    """Backfill canonical_market_key and llm_league on futures markets."""
    from app.tasks.team_linking import _backfill_canonical_keys
    return run_async(_backfill_canonical_keys(limit))


@celery_app.task(
    bind=True,
    soft_time_limit=180,
    time_limit=210,
    name="app.tasks.enforce_search_log_retention",
)
def enforce_search_log_retention(
    self,
    retention_days: int = 90,
    max_days: int = 14,
):
    """Count >90d search_query_logs rows and days in dry-run mode (#12031 PR #1).

    Runs daily on Beat (08:35 UTC / 12:35 AM PT) as a pure dry run with no
    runtime/env path to delete. Switching deletion on ships together with the
    /privacy copy in a follow-up PR on the owner's own line.
    """
    from app.tasks.search_query_retention import _enforce_search_log_retention

    return _tracked_run(
        "enforce_search_log_retention",
        _enforce_search_log_retention(
            retention_days=retention_days,
            dry_run=True,
            max_days=max_days,
        ),
    )


@celery_app.task(
    bind=True,
    name="app.tasks.backfill_market_shapes",
    time_limit=660,
    soft_time_limit=600,
)
def backfill_market_shapes(self, limit: int = 40000, dry_run: bool = False):
    """Classify + persist market shape into market_type (Queue #194 Item 1).

    Bounded/resumable/deadline-guarded. Only touches market_type IS NULL rows,
    so it also shapes freshly-ingested markets each run."""
    from app.tasks.backfill_market_shapes import _backfill_market_shapes
    return _tracked_run(
        "market_shape_backfill",
        _backfill_market_shapes(limit=limit, dry_run=dry_run),
    )


# --- Prediction Market → Event Matching ---

@celery_app.task(bind=True, name="app.tasks.match_prediction_markets", time_limit=870, soft_time_limit=840)
def match_prediction_markets(self, limit: int = 500):
    """Match game-level prediction markets to events and write win_prob_snapshots.

    #12019: declines a tick while the full Kalshi poll or the calibration beat
    runs or waits for the dyno (`app.tasks.heavy_memory_turns`); the next tick
    is 15 minutes away.
    """
    from app.tasks import heavy_memory_turns as turns
    from app.tasks.prediction_market_matching import _match_prediction_markets
    from app.utils.single_flight import single_flight

    if turns.poll_is_pending():
        return {"skipped": True, "reason": "kalshi_poll_pending", "task": turns.LEASE_TASK}
    if turns.calibration_is_pending():
        return {"skipped": True, "reason": "calibration_pending", "task": turns.LEASE_TASK}
    start_mb = turns.rss_mb()
    with single_flight(turns.LEASE_TASK, ttl_seconds=turns.MATCH_LEASE_TTL_S) as lease:
        if not lease.acquired:
            return lease.skipped_result()
        try:
            result = _tracked_run(
                "prediction_market_match", _match_prediction_markets(limit)
            )
            if isinstance(result, dict) and not result.get("skipped"):
                from app.utils.heartbeat import ping_heartbeat

                ping_heartbeat("HEARTBEAT_URL_MATCH_PM")
            return result
        finally:
            turns.log_memory("match_prediction_markets", start_mb)


@celery_app.task(bind=True, name="app.tasks.poll_live_prediction_markets")
def poll_live_prediction_markets(self):
    """Fast-poll prices for prediction markets linked to live events (every 2 min).

    #3251: 120 s beat against a measured p95 of 208 s — it laps, so it takes an
    in-flight lease. This one is also dispatched by hand from
    `/api/admin/matching/...`; a manual `.delay()` that lands while a poll is
    running now declines rather than doubling the pass, which is the intent.
    """
    from app.tasks.prediction_market_matching import _poll_live_prediction_market_prices
    from app.utils.single_flight import single_flight

    with single_flight("app.tasks.poll_live_prediction_markets") as lease:
        if not lease.acquired:
            return lease.skipped_result()
        return _tracked_run(
            "prediction_market_live", _poll_live_prediction_market_prices()
        )


@celery_app.task(
    bind=True,
    name="app.tasks.poll_venue_prices_30s",
    soft_time_limit=45,
    time_limit=55,
)
def poll_venue_prices_30s(self):
    """#10090 — 30-second price poll of shown markets off the venue sockets.

    Off unless ``VENUE_POLL_30S_ENABLED`` names a venue; off, the task body
    returns before it touches Redis or the database (Celery's own broker publish
    and task-counter signals still run each tick). See
    :mod:`app.tasks.venue_poll_30s`.
    """
    from app.tasks.venue_poll_30s import LEASE_TTL_S, enabled_venues, poll_venue_prices
    from app.utils.single_flight import single_flight

    venues = enabled_venues()
    if not venues:
        return {"status": "disabled", "terminal": "complete"}
    with single_flight(
        "app.tasks.poll_venue_prices_30s", ttl_seconds=LEASE_TTL_S
    ) as lease:
        if not lease.acquired:
            return lease.skipped_result()
        return _tracked_run("venue_poll_30s", poll_venue_prices(venues))


@celery_app.task(
    bind=True,
    name="app.tasks.poll_venue_prices_tail",
    soft_time_limit=170,
    time_limit=180,
)
def poll_venue_prices_tail(self):
    """#10090 — the Polymarket long tail off CLOB token books, every 3 minutes.

    Off unless ``VENUE_POLL_TAIL_ENABLED`` is ``shadow`` or on; off, the task
    body returns before it touches Redis or the database. Its own task and
    lease, never part of the 30-second poll. See
    :mod:`app.tasks.venue_poll_pm_tail`.
    """
    from app.tasks.venue_poll_pm_tail import LEASE_TTL_S, MODE_OFF, poll_tail, tail_mode
    from app.utils.single_flight import single_flight

    mode = tail_mode()
    if mode == MODE_OFF:
        return {"status": "disabled", "terminal": "complete"}
    with single_flight(
        "app.tasks.poll_venue_prices_tail", ttl_seconds=LEASE_TTL_S
    ) as lease:
        if not lease.acquired:
            return lease.skipped_result()
        return _tracked_run("venue_poll_tail", poll_tail(mode))


@celery_app.task(bind=True, name="app.tasks.backfill_polymarket_win_prob")
def backfill_polymarket_win_prob(self, market_id: int, event_id: int):
    """Backfill win_prob_snapshots from Polymarket CLOB price history."""
    from app.tasks.prediction_market_matching import _backfill_polymarket_win_prob_history
    return run_async(_backfill_polymarket_win_prob_history(market_id, event_id))


# --- MLB Live Win Probability ---

@celery_app.task(bind=True, name="app.tasks.sync_mlb_win_probability")
def sync_mlb_win_probability(self):
    """Sync live MLB win probabilities from the MLB Stats API (every 2 min during games)."""
    from app.tasks.mlb_sync import _sync_mlb_win_probability
    return _tracked_run("mlb_sync", _sync_mlb_win_probability())


@celery_app.task(bind=True, soft_time_limit=240, time_limit=300, name="app.tasks.mlb_schedule_coverage")
def mlb_schedule_coverage(self):
    """#1201/#1193/#1202: daily MLB schedule self-heal + coverage. Repairs the
    standing inverted / future-settled rows (gotcha #32/#46) via MLB ground truth,
    then runs the read-only coverage check so the 07:10 Flow Sentinel resolved_state
    reads a clean slate. Heavy queue (#233) — cheap, daily, must fire promptly."""
    from app.tasks.schedule_coverage import run_mlb_schedule_coverage_and_repair
    return _tracked_run("mlb_schedule_coverage", run_mlb_schedule_coverage_and_repair())


# --- Roster Sync (ESPN + MLB Stats API) ---

@celery_app.task(bind=True, name="app.tasks.sync_rosters", time_limit=300, soft_time_limit=270)
def sync_rosters(self, sport_key: str = None):
    """Sync player rosters from ESPN + MLB Stats API to Team.roster_players."""
    import logging
    logger = logging.getLogger(__name__)
    logger.info(f"sync_rosters starting (sport_key={sport_key})")
    from app.tasks.roster_sync import _sync_rosters
    result = run_async(_sync_rosters(sport_key))
    logger.info(f"sync_rosters completed: {result}")
    return result


# --- StatPal (Schedules, Injuries, Play-by-Play) ---

@celery_app.task(bind=True, name="app.tasks.sync_statpal_schedules")
def sync_statpal_schedules(self, sport_key: str = None):
    """Sync fixture schedules from StatPal — corrects commence_time, populates end_time."""
    from app.tasks.statpal_sync import _sync_statpal_schedules
    return _tracked_run("statpal_schedules", _sync_statpal_schedules(sport_key))


@celery_app.task(bind=True, name="app.tasks.sync_statpal_injuries")
def sync_statpal_injuries(self, sport_key: str = None):
    """Sync injury reports from StatPal for line movement context."""
    from app.tasks.statpal_sync import _sync_statpal_injuries
    return _tracked_run("statpal_injuries", _sync_statpal_injuries(sport_key))


@celery_app.task(bind=True, name="app.tasks.enrich_market_images")
def enrich_market_images(self, limit: int = 50):
    """Fetch images from Pexels API for markets missing image_url."""
    from app.tasks.enrich_markets import enrich_market_images as _enrich
    return _tracked_run("enrich_images", _enrich(limit))


@celery_app.task(
    bind=True,
    name="app.tasks.enrich_tmdb_images",
    soft_time_limit=300,
    time_limit=360,
)
def enrich_tmdb_images(self, limit: int = 50):
    """#882: real TMDB artwork for quoted-title entertainment markets."""
    from app.tasks.enrich_tmdb import enrich_tmdb_images as _enrich
    return _tracked_run("enrich_tmdb", _enrich(limit))


@celery_app.task(
    bind=True,
    name="app.tasks.backfill_image_dimensions",
    soft_time_limit=300,
    time_limit=360,
)
def backfill_image_dimensions(self, limit: int = 150):
    """True pixel size for artwork enriched before those columns existed."""
    from app.tasks.image_dimensions_backfill import (
        backfill_image_dimensions as _backfill,
    )
    return _tracked_run("backfill_image_dims", _backfill(limit))


@celery_app.task(
    bind=True,
    name="app.tasks.enrich_market_hooks",
    soft_time_limit=600,
    time_limit=660,
)
def enrich_market_hooks(self, limit: int = 50):
    """Generate LLM hook descriptions for markets missing hook_description.

    #967 (same class as #966): this makes up to `limit` sequential OpenAI calls,
    so the batch can exceed the GLOBAL 300s ``task_time_limit`` (a HARD limit →
    SIGKILL, which is NOT a catchable exception → ``_tracked_run`` records
    neither success nor failure → silent ``no_data``). Mirror the working
    ``enrich_cu_v2_profiles``: a 600s SOFT limit raises a catchable
    SoftTimeLimitExceeded (overruns are recorded + free the slot) under a 660s
    hard limit that gives the batch room to finish.
    """
    from app.tasks.enrich_markets import enrich_market_hooks as _enrich
    return _tracked_run("enrich_hooks", _enrich(limit))


@celery_app.task(
    bind=True,
    name="app.tasks.enrich_discover_llm_metadata",
    soft_time_limit=600,
    time_limit=660,
)
def enrich_discover_llm_metadata(self, limit: int = 100):
    """Generate cached structured LLM metadata for Discover candidates.

    #966: this task makes up to `limit` sequential OpenAI calls (30s client
    timeout each), so the batch routinely exceeds the GLOBAL 300s
    ``task_time_limit`` (a HARD limit → Celery SIGKILLs the worker child).
    SIGKILL is not a catchable Python exception, so ``_tracked_run`` recorded
    neither success nor failure and the task sat at ``no_data`` for ~40h while
    the enrichment backlog froze. Mirror the working sibling
    ``enrich_cu_v2_profiles``: a 600s SOFT limit raises a catchable
    SoftTimeLimitExceeded (an overrun is recorded as a failure and frees the
    worker slot) under a 660s hard limit that gives the LLM batch room to finish.
    """
    from app.tasks.enrich_markets import _enrich_discover_llm_metadata_task_result as _enrich
    from app.utils.task_verdict import raise_if_failed_verdict

    result = _tracked_run("enrich_discover_llm", _enrich(limit))
    raise_if_failed_verdict("enrich_discover_llm", result)
    return result


@celery_app.task(bind=True, name="app.tasks.enrich_cu_v2_profiles", soft_time_limit=600, time_limit=660)
def enrich_cu_v2_profiles(self, limit: int = 125):
    """Generate Content Understanding v2 profiles for feed-shaped markets."""
    from app.tasks.enrich_markets import enrich_cu_v2_profiles as _enrich
    return _tracked_run("enrich_cu_v2", _enrich(limit))


@celery_app.task(bind=True, name="app.tasks.enrich_snippet_angles", soft_time_limit=300, time_limit=360)
def enrich_snippet_angles(self, limit: int = 125):
    """Compute and cache snippet angles for feed-shaped markets."""
    from app.tasks.enrich_markets import enrich_snippet_angles as _enrich
    return _tracked_run("enrich_snippet_angles", _enrich(limit))


@celery_app.task(bind=True, name="app.tasks.generate_discover_comparison_candidates")
def generate_discover_comparison_candidates(self, limit: int = 60):
    """Generate cached cross-category comparison-game candidates."""
    from app.tasks.enrich_markets import generate_discover_comparison_candidates as _generate
    return _tracked_run("discover_comparisons", _generate(limit))


@celery_app.task(bind=True, name="app.tasks.evaluate_discover_with_llm")
def evaluate_discover_with_llm(self, limit: int = 50):
    """Grade Discover cards daily and log LLM proposals for admin review."""
    from app.tasks.discover_llm_eval import evaluate_discover_with_llm as _evaluate
    return _tracked_run("discover_llm_eval", _evaluate(limit))


@celery_app.task(bind=True, name="app.tasks.snapshot_discover_ground_truth_diagnostics")
def snapshot_discover_ground_truth_diagnostics(self, limit: int = 50):
    """Persist advisory Discover ground-truth hit/miss diagnostics."""
    from app.utils.discover_ground_truth_diagnostics import (
        DEFAULT_FEED_URL,
        build_diagnostic_rows_from_debug_payload,
        fetch_debug_payload,
        persist_diagnostic_rows,
    )

    admin_secret = os.getenv("ADMIN_TOKEN")
    if not admin_secret:
        return {"status": "skipped", "reason": "ADMIN_TOKEN missing"}

    feed_url = os.getenv("DISCOVER_GROUND_TRUTH_SNAPSHOT_FEED_URL", DEFAULT_FEED_URL)
    payload = fetch_debug_payload(
        feed_url=feed_url,
        admin_secret=admin_secret,
        limit=limit,
    )
    rows = build_diagnostic_rows_from_debug_payload(payload)
    inserted = _tracked_run(
        "discover_gt_diagnostics",
        persist_diagnostic_rows(rows),
    )
    return {
        "status": "ok",
        "inserted": inserted,
        "limit": limit,
        "feed_url": feed_url,
    }


@celery_app.task(bind=True, name="app.tasks.snapshot_discover_label_eval_run")
def snapshot_discover_label_eval_run(
    self,
    days: int = 30,
    top_k: int = 20,
    limit: int = 5000,
    surface: str | None = None,
    reviewer: str | None = None,
):
    """Persist advisory Discover human-label eval metrics."""
    from app.services.database import async_session_maker
    from app.utils.discover_label_eval_runs import (
        snapshot_discover_label_eval_run as _snapshot_label_eval_run,
    )

    async def _snapshot():
        async with async_session_maker() as db:
            run = await _snapshot_label_eval_run(
                db,
                days=days,
                top_k=top_k,
                limit=limit,
                surface=surface,
                reviewer=reviewer,
            )
            row_count = int(run.row_count or 0)
            return {
                "terminal": "complete" if row_count > 0 else "no_work",
                "reason": "evaluated" if row_count > 0 else "no_judgments",
                "status": run.status,
                "run_id": run.run_id,
                "row_count": run.row_count,
                "top_k": run.top_k,
            }

    return _tracked_run("discover_label_eval_snapshot", _snapshot())


@celery_app.task(bind=True, name="app.tasks.snapshot_discover_candidate_pool")
def snapshot_discover_candidate_pool(
    self,
    limit: int = 300,
    retention_days: int = 30,
):
    """Persist the pre-ranking Discover candidate pool for offline replay (#142)."""
    from app.services.database import async_session_maker
    from app.utils.discover_candidate_snapshot import (
        snapshot_discover_candidate_pool as _snapshot_candidate_pool,
    )

    async def _snapshot():
        async with async_session_maker() as db:
            return await _snapshot_candidate_pool(
                db,
                limit=limit,
                retention_days=retention_days,
            )

    return _tracked_run("discover_candidate_snapshot", _snapshot())


@celery_app.task(bind=True, name="app.tasks.score_fun_night")
def score_fun_night(self):
    """Close the last Pacific day before the next blind deal."""
    from app.services.database import async_session_maker
    from app.services.fun_night import nightly
    from app.utils.daily_label_set import utc_now

    async def run():
        async with async_session_maker() as db:
            return await nightly(db, utc_now())

    return _tracked_run("score_fun_night", run())


@celery_app.task(bind=True, name="app.tasks.snapshot_ranking_slate")
def snapshot_ranking_slate(self):
    """#12095: one nightly Discover slate for the ranking eval harness.

    Inert unless ``RANKING_SNAPSHOTS`` is on (``app/utils/ranking_slate_capture.py``).
    """
    from app.utils.ranking_eval import ranking_snapshots_enabled

    # Off means off: no session, no run record (and no counter that reads a
    # disabled job as a run).
    if not ranking_snapshots_enabled():
        return {"status": "disabled"}
    from app.services.database import async_session_maker
    from app.utils.ranking_slate_capture import snapshot_ranking_slate as _snapshot_slate

    async def _snapshot():
        async with async_session_maker() as db:
            return await _snapshot_slate(db)

    return _tracked_run("ranking_slate_snapshot", _snapshot())


@celery_app.task(bind=True, name="app.tasks.probability_publication_coverage")
def probability_publication_coverage(self):
    """#12108 PR 1: is the served blend being recorded (coverage at T-1h and
    the start, table size and growth)? Dark: nothing runs unless
    ``PROBABILITY_PUBLICATION_RECORDING`` is on."""
    from app.utils.probability_publication import recording_enabled

    if not recording_enabled():
        return {"status": "disabled"}
    from app.services.database import async_session_maker
    from app.utils.publication_coverage import publication_coverage

    async def _gauge():
        async with async_session_maker() as db:
            return await publication_coverage(db)

    return _tracked_run("probability_publication_coverage", _gauge())


@celery_app.task(bind=True, name="app.tasks.import_external_curator_ground_truth")
def import_external_curator_ground_truth(self):
    """Persist configured reviewed external-curator/social ground truth."""
    from app.tasks.base import get_task_session
    from app.utils.external_curator_ground_truth import (
        load_external_curator_ground_truth_report_from_env,
    )
    from app.utils.persisted_external_curator_ground_truth import (
        import_external_curator_ground_truth_rows,
    )

    report = load_external_curator_ground_truth_report_from_env()

    async def _persist():
        async with get_task_session() as session:
            result = await import_external_curator_ground_truth_rows(
                session,
                report["items"],
            )
        return {
            "status": "ok" if report["metadata"].get("configured") else "skipped",
            "metadata": report["metadata"],
            **result,
        }

    return _tracked_run("external_curator_gt_import", _persist())


@celery_app.task(bind=True, name="app.tasks.capture_featured_markets")
def capture_featured_markets(self):
    """Daily capture of top-volume Kalshi/Polymarket markets as featured proxy."""
    from app.tasks.base import get_task_session
    from app.utils.featured_market_capture import capture_all_featured

    async def _capture():
        async with get_task_session() as session:
            return await capture_all_featured(session)

    return _tracked_run("capture_featured_markets", _capture())


@celery_app.task(bind=True, name="app.tasks.check_ground_truth_health")
def check_ground_truth_health(self):
    """Record daily health for advisory Discover ground-truth sources."""
    from app.utils.external_curator_ground_truth import (
        load_external_curator_ground_truth_report_from_env,
    )
    from app.utils.ground_truth_health import (
        assess_ground_truth_report_health,
        summarize_ground_truth_health,
    )
    from app.utils.polymarket_email_ground_truth import (
        load_polymarket_email_ground_truth_report_from_env,
    )

    email_report = load_polymarket_email_ground_truth_report_from_env()
    curator_report = load_external_curator_ground_truth_report_from_env()
    result = summarize_ground_truth_health(
        [
            assess_ground_truth_report_health(
                email_report,
                label="polymarket_email",
            ),
            assess_ground_truth_report_health(
                curator_report,
                label="external_curator",
            ),
        ]
    )

    async def _result():
        return result

    return _tracked_run("ground_truth_health", _result())


@celery_app.task(
    bind=True,
    name="app.tasks.precompute_interestingness",
    soft_time_limit=240,
)
def precompute_interestingness(self):
    """Precompute market interestingness scores and cache in Redis (every 2h).

    ``soft_time_limit`` is DEFENCE, NOT THE FIX (LAT-P042, #1716). This task was
    hard-killed 6/6 runs and the standing diagnosis blamed the global hard
    ``task_time_limit=300``; measurement says otherwise — the pass takes ~15s
    and dies at **515 MB RSS** on a 512 MB ``worker-background`` dyno. The real
    repair is the keyset chunking in ``tasks/precompute_interestingness.py``.

    The soft limit is still worth having, because it is the difference between
    a future overrun that RAISES ``SoftTimeLimitExceeded`` — catchable, and
    recorded by the end handler — and one that vanishes into a SIGKILL with no
    duration, no failure, and no terminal, which is the state that let this go
    unnoticed for months. 240s leaves 60s of headroom under the hard limit for
    the handler to actually run.
    """
    from app.tasks.precompute_interestingness import _precompute_interestingness
    return _tracked_run("precompute_interestingness", _precompute_interestingness())


@celery_app.task(bind=True, name="app.tasks.check_aggregation_quality")
def check_aggregation_quality(self):
    """Daily: sample events, measure source diversity, alert on single-source spikes."""
    from app.tasks.monitoring import check_aggregation_quality as _check
    return _tracked_run("aggregation_quality", _check())


@celery_app.task(bind=True, name="app.tasks.sync_statpal_livescores")
def sync_statpal_livescores(self):
    """Poll StatPal livescores for real-time game state (every 30s)."""
    from app.tasks.statpal_sync import _sync_statpal_livescores
    return _tracked_run("statpal_livescores", _sync_statpal_livescores())


@celery_app.task(bind=True, name="app.tasks.sync_statpal_standings")
def sync_statpal_standings(self, sport_key: str = None):
    """Sync league standings from StatPal."""
    from app.tasks.statpal_sync import _sync_statpal_standings
    return _tracked_run("statpal_standings", _sync_statpal_standings(sport_key))


# --- Daily Digest ---

@celery_app.task(bind=True, name="app.tasks.send_daily_digest")
def send_daily_digest_task(self):
    """Send daily digest email to subscribers."""
    import os
    async def _send():
        from app.tasks.base import get_task_session
        from app.tasks.daily_digest import send_daily_digest
        recipients = os.environ.get("DAILY_DIGEST_RECIPIENTS", "").split(",")
        recipients = [r.strip() for r in recipients if r.strip()]
        if not recipients:
            return {"status": "no_recipients"}
        async with get_task_session() as db:
            results = {}
            for email in recipients:
                results[email] = await send_daily_digest(db, email)
            return results
    return run_async(_send())


@celery_app.task(bind=True, max_retries=3, name="app.tasks.send_bug_fixed_email")
def send_bug_fixed_email_task(self, report_id: int):
    """Send a fixed-bug notification email for one bug report."""

    async def _send():
        from app.tasks.base import get_task_session
        from app.tasks.bug_notifications import send_bug_fixed_email

        async with get_task_session() as db:
            return await send_bug_fixed_email(report_id, db)

    try:
        return run_async(_send())
    except Exception as exc:
        raise self.retry(exc=exc, countdown=60)


@celery_app.task(
    bind=True,
    max_retries=1,
    name="app.tasks.sync_resolved_bug_reports_and_notify",
)
def sync_resolved_bug_reports_and_notify_task(self):
    """Sync closed bug-report GitHub issues and email signed-in reporters (#15080)."""

    async def _sync():
        from app.tasks.base import get_task_session
        from app.tasks.bug_notifications import sync_resolved_bug_reports_and_notify

        async with get_task_session() as db:
            return await sync_resolved_bug_reports_and_notify(db)

    try:
        return run_async(_sync())
    except Exception as exc:
        raise self.retry(exc=exc, countdown=120)


# --- Bug Report → GitHub Issue ---

_TESTFLIGHT_SCREENSHOT_SUMMARY_TIMEOUT_S = 10.0


class _BugReportSenderLookupError(RuntimeError):
    """Sanitized error raised when verifying bug-report sender privileges fails."""


async def _is_admin_bug_report_sender(db_session, rpt) -> bool:
    """Return True if a bug report came from an owner/admin via user_id or user_email.

    TestFlight feedback rows have ``user_id=None`` and carry only ``user_email``.
    Check both env-configured ``ADMIN_USER_EMAILS`` and any matching ``User`` row's
    ``effective_access_level`` without ever logging or exposing an email address.
    """
    from sqlalchemy import func, select

    from app.models.models import User
    from app.routes.admin_utils import effective_access_level
    from app.tasks.bug_report_github import is_owner_email

    raw_email = (getattr(rpt, "user_email", None) or "").strip().lower()
    if raw_email and is_owner_email(raw_email):
        return True
    uid = getattr(rpt, "user_id", None)
    if uid is not None and hasattr(db_session, "get"):
        try:
            user_row = await db_session.get(User, uid)
        except Exception as exc:
            logger.warning("Admin sender user lookup failed (%s)", type(exc).__name__)
            raise _BugReportSenderLookupError(
                f"Admin sender lookup failed ({type(exc).__name__})"
            ) from None
        if user_row is not None and effective_access_level(user_row) in ("admin", "owner"):
            return True
    if raw_email and hasattr(db_session, "execute"):
        try:
            email_matches = await db_session.execute(
                select(User).where(func.lower(func.trim(User.email)) == raw_email)
            )
        except Exception as exc:
            logger.warning("Admin sender email lookup failed (%s)", type(exc).__name__)
            raise _BugReportSenderLookupError(
                f"Admin sender lookup failed ({type(exc).__name__})"
            ) from None
        for user_row in email_matches.scalars().all():
            if effective_access_level(user_row) in ("admin", "owner"):
                return True
    return False


@celery_app.task(bind=True, max_retries=2, name="app.tasks.create_github_issue_for_bug_report")
def create_github_issue_for_bug_report_task(self, report_id: int):
    """Create a GitHub Issue from a rage-shake bug report."""

    async def _create():
        from app.tasks.base import get_task_session
        from app.tasks.bug_report_github import (
            GITHUB_TOKEN, build_labels, compute_severity,
            create_github_issue, format_issue_body, format_issue_title,
            add_to_project_board, is_server_testflight_session_id,
            should_file_individual_issue, compute_fingerprint, comment_on_issue, FRONTEND_URL,
            resolve_public_report_screen, same_report_words,
        )
        from app.tasks.bug_notifications import BUG_FIXED_EMAIL_STATUSES
        from app.tasks.bug_report_owner_email import send_owner_bug_report_email
        from app.utils.bug_report_privacy import is_private_only_bug_report
        from app.models.models import BugReport
        from sqlalchemy import select, update as sa_update
        from datetime import datetime as _dt, timedelta as _td, timezone as _tz

        async with get_task_session() as db:
            report = await db.get(BugReport, report_id)
            if not report:
                logger.error("Bug report #%d not found", report_id)
                return None

            if is_private_only_bug_report(report.app_state):
                kind = str((report.app_state or {}).get("kind") or "").strip()
                logger.info(
                    "Bug report #%d (%s) is private-only — skipping GitHub issue.",
                    report_id,
                    kind,
                )
                return {
                    "skipped_private_only": True,
                    "report_id": report_id,
                    "kind": kind,
                }

            if not report.description and not report.screenshot_base64:
                logger.info("Bug report #%d has no description and no screenshot — skipping", report_id)
                return None

            if not GITHUB_TOKEN:
                logger.warning("GITHUB_TOKEN not set — skipping issue creation for report #%d", report_id)
                await send_owner_bug_report_email(db, report, issue_number=None)
                return None

            if report.backlog_ref:
                logger.info("Bug report #%d already linked to %s — skipping", report_id, report.backlog_ref)
                await send_owner_bug_report_email(db, report)
                return None

            # #885: reporter provenance + routing. Owner reports always file an
            # individual issue; a non-owner feature-request / product
            # misunderstanding is taken "with a grain of salt" — NOT filed
            # individually (it remains in the admin staging archive). Bugs from
            # anyone are filed and severity-labeled.
            is_owner = await _is_admin_bug_report_sender(db, report)
            if not should_file_individual_issue(report.category, is_owner):
                logger.info(
                    "Bug report #%d is an external '%s' (non-bug) — skipping "
                    "individual GitHub issue per #885 routing; kept in staging.",
                    report_id,
                    report.category,
                )
                await send_owner_bug_report_email(db, report, issue_number=None)
                return {
                    "skipped_routing": True,
                    "report_id": report_id,
                    "category": report.category,
                    "reporter": "external",
                }

            # #975: cross-report dedup. If a DIFFERENT report with the same
            # page+category+diagnosis fingerprint AND nearly the same words
            # (#15863) already filed an issue within the last 7 days, comment on
            # it instead of filing a duplicate (a recurring bug accretes evidence
            # on one issue, not N). The existing backlog_ref check only catches
            # the SAME report re-submitted.
            fp = compute_fingerprint(report.app_state, report.category, report.description)
            cutoff = _dt.now(_tz.utc) - _td(days=7)
            recent = await db.execute(
                select(BugReport)
                .where(
                    BugReport.id != report_id,
                    BugReport.backlog_ref.isnot(None),
                    BugReport.created_at >= cutoff,
                )
                .order_by(BugReport.created_at.desc())
                .limit(200)
            )
            for prior in recent.scalars().all():
                ref = (prior.backlog_ref or "").lstrip("#")
                if not ref.isdigit():
                    continue
                if compute_fingerprint(prior.app_state, prior.category, prior.description) != fp:
                    continue
                # #15863: a finished report's issue is closed, so a fault that
                # comes back opens a new one.
                if prior.status in BUG_FIXED_EMAIL_STATUSES:
                    continue
                if not same_report_words(prior.description, report.description):
                    continue
                try:
                    comment_on_issue(
                        int(ref),
                        f"Recurrence: rage-shake report #{report_id} matches this "
                        f"issue (same page + category + diagnosis, and nearly the "
                        f"same words). "
                        f"[Admin detail]({FRONTEND_URL}/admin/bug-reports)",
                    )
                except Exception:
                    logger.warning(
                        "dedup comment on %s failed — filing a new issue instead",
                        prior.backlog_ref, exc_info=True,
                    )
                    break  # comment failed → fall through to filing a fresh issue
                await db.execute(
                    sa_update(BugReport).where(BugReport.id == report_id).values(backlog_ref=prior.backlog_ref)
                )
                logger.info(
                    "Bug report #%d deduped onto %s (fingerprint %s)",
                    report_id, prior.backlog_ref, fp,
                )
                await send_owner_bug_report_email(db, report, issue_number=int(ref))
                return {"deduped_onto": prior.backlog_ref, "report_id": report_id, "fingerprint": fp}

            severity = compute_severity(report.description)
            is_testflight = is_server_testflight_session_id(getattr(report, "session_id", None))
            verified_screen = await resolve_public_report_screen(
                report.app_state,
                db=db,
                is_admin=is_owner,
            )
            title = format_issue_title(
                report.description,
                category=report.category,
                app_state=report.app_state,
                report_id=report.id,
                is_admin=is_owner,
                is_testflight=is_testflight,
                verified_screen=verified_screen,
            )

            screenshot_summary = None
            if is_testflight and report.screenshot_base64:
                from app.services.testflight_feedback import summarize_testflight_screenshot
                try:
                    screenshot_summary = await asyncio.wait_for(
                        asyncio.to_thread(
                            summarize_testflight_screenshot,
                            report.screenshot_base64,
                            report_id=report.id,
                        ),
                        timeout=_TESTFLIGHT_SCREENSHOT_SUMMARY_TIMEOUT_S,
                    )
                except asyncio.TimeoutError:
                    logger.warning(
                        "TestFlight screenshot summary timed out after %.1fs for report #%d (filing without it)",
                        _TESTFLIGHT_SCREENSHOT_SUMMARY_TIMEOUT_S, report.id,
                    )
                except Exception as exc:
                    logger.error(
                        "TestFlight screenshot summary failed unexpectedly for report #%d (%s: %s) — filing without it",
                        report.id, type(exc).__name__, exc,
                        exc_info=True,
                    )

            body = format_issue_body(
                report_id=report.id,
                description=report.description,
                category=report.category,
                app_state=report.app_state,
                has_screenshot=bool(report.screenshot_base64),
                screenshot_summary=screenshot_summary,
                is_admin=is_owner,
                is_signed_in=getattr(report, "user_id", None) is not None,
                is_testflight=is_testflight,
                verified_screen=verified_screen,
            )
            labels = build_labels(report.category, severity, is_owner=is_owner)

            issue_number, issue_node_id = create_github_issue(title, body, labels)

            update_vals: dict = {"backlog_ref": f"#{issue_number}"}
            cleaned_summary = (screenshot_summary or "").strip() if isinstance(screenshot_summary, str) else ""
            if cleaned_summary:
                update_vals["app_state"] = {
                    **(report.app_state if isinstance(report.app_state, dict) else {}),
                    "screenshot_summary": cleaned_summary,
                }
            await db.execute(
                sa_update(BugReport).where(BugReport.id == report_id).values(**update_vals)
            )
            logger.info("Created GitHub issue #%d for bug report #%d", issue_number, report_id)

            try:
                add_to_project_board(issue_node_id)
            except Exception:
                logger.warning("Failed to add issue #%d to project board (non-fatal)", issue_number, exc_info=True)

            await send_owner_bug_report_email(db, report, issue_number=issue_number)
            return {"issue_number": issue_number, "report_id": report_id}

    try:
        return run_async(_create())
    except Exception as exc:
        raise self.retry(exc=exc, countdown=60)


@celery_app.task(bind=True, name="app.tasks.digest_external_feature_requests")
def digest_external_feature_requests_task(self):
    """#975: weekly roll-up of external (non-owner) feature-request shakes.

    Per #885 these are NOT filed as individual issues (taken "with a grain of
    salt") — they sit in the admin staging archive with backlog_ref NULL. This
    rolls the past week's batch into ONE digest issue so they're reviewable in
    aggregate, and stamps their backlog_ref to the digest so they aren't
    re-digested next week (reuses the existing column — no migration).
    """

    async def _digest():
        from app.tasks.base import get_task_session
        from app.tasks.bug_report_github import (
            GITHUB_TOKEN,
            create_github_issue,
            format_digest_body,
            is_server_testflight_session_id,
            resolve_public_report_screen,
        )
        from app.utils.bug_report_privacy import is_private_only_bug_report
        from app.utils.issue_labels import priority_label
        from app.models.models import BugReport
        from sqlalchemy import select, update as sa_update
        from datetime import datetime as _dt, timedelta as _td, timezone as _tz

        if not GITHUB_TOKEN:
            logger.warning("GITHUB_TOKEN not set — skipping feature-request digest")
            return {"skipped": "no_token"}

        now = _dt.now(_tz.utc)
        cutoff = now - _td(days=7)
        async with get_task_session() as db:
            try:
                result = await db.execute(
                    select(BugReport)
                    .where(
                        BugReport.category == "feature_request",
                        BugReport.backlog_ref.is_(None),
                        BugReport.created_at >= cutoff,
                    )
                    .order_by(BugReport.created_at.desc())
                    .limit(500)
                )
                rows = result.scalars().all()
                # external-only (owner/admin feature-requests are filed individually, but
                # guard anyway in case provenance changes), never private-only kinds
                external = []
                for r in rows:
                    if is_private_only_bug_report(r.app_state) or await _is_admin_bug_report_sender(db, r):
                        continue
                    external.append(r)
                if not external:
                    logger.info("Feature-request digest: nothing external this week")
                    return {"digested": 0}

                reports = []
                for r in external:
                    state = getattr(r, "app_state", None)
                    resolved_screen = await resolve_public_report_screen(
                        state,
                        db=db,
                        is_admin=False,
                    )
                    reports.append(
                        {
                            "id": r.id,
                            "page": resolved_screen,
                            "verified_screen": resolved_screen,
                            "category": getattr(r, "category", None),
                            "app_state": state,
                            "description": r.description,
                            "is_admin": False,
                            "is_signed_in": getattr(r, "user_id", None) is not None,
                            "is_testflight": is_server_testflight_session_id(getattr(r, "session_id", None)),
                        }
                    )
                week_label = now.strftime("%Y-%m-%d")
                body = format_digest_body(reports, week_label)
                title = f"Weekly external feature-request digest — {week_label} ({len(reports)})"
                # A weekly roll-up of external feature requests is a P3 by family
                # (BOARD-TAXONOMY "digest"/parked tier) — it is a reading queue, not a
                # defect. Before Q434 it carried no priority and no area at all, so every
                # digest was born failing board lint's priority+area invariant.
                issue_number, _ = create_github_issue(
                    title,
                    body,
                    [
                        "alert-intake",
                        "type:feature",
                        "reporter:external",
                        "area:frontend",
                        priority_label(family="digest"),
                    ],
                )

                # stamp each report's backlog_ref to the digest so it is not
                # re-digested next week (no schema migration; reuses the column)
                ids = [r.id for r in external]
                await db.execute(
                    sa_update(BugReport)
                    .where(BugReport.id.in_(ids))
                    .values(backlog_ref=f"#{issue_number}")
                )
                logger.info(
                    "Feature-request digest: rolled %d external reports into issue #%d",
                    len(ids), issue_number,
                )
                return {"digested": len(ids), "issue_number": issue_number}
            except _BugReportSenderLookupError:
                raise
            except Exception as exc:
                logger.warning("Feature-request digest failed (%s)", type(exc).__name__)
                raise RuntimeError(
                    f"Feature-request digest failed ({type(exc).__name__})"
                ) from None

    return _tracked_run("feature_request_digest", _digest())


@celery_app.task(bind=True, name="app.tasks.compare_ws_shadow")
def compare_ws_shadow_task(self):
    """#836 Batch 2 (SHADOW): compute the WS-shadow-vs-current is_winner match
    rate per source and store it in Redis for review (no live watching). Gates
    the eventual flip to WS-authoritative — flip only when agreement is high."""

    async def _compare():
        import json as _json
        from app.tasks.base import get_task_session
        from app.tasks.redis_state import get_async_redis_client
        from app.services.ws_shadow import compare_shadow_verdicts, SHADOW_COMPARISON_KEY

        async with get_task_session() as session:
            report = await compare_shadow_verdicts(session)
        try:
            rc = get_async_redis_client()
            await rc.set(SHADOW_COMPARISON_KEY, _json.dumps(report), ex=14 * 86400)
            await rc.aclose()
        except Exception:
            logger.warning("ws_shadow: failed to store comparison", exc_info=True)
        logger.info("ws_shadow comparison: %s", report.get("total"))
        return report

    return _tracked_run("ws_shadow_comparison", _compare())


# --- Calibration Prices ---

@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.compute_calibration_prices")
def compute_calibration_prices(self):
    """Compute calibration_probability on resolved outcomes (Parts A/B/C)."""
    from app.tasks.backfill_winners import _compute_calibration_prices
    return _tracked_run("calibration_prices", _compute_calibration_prices())


@celery_app.task(
    bind=True,
    # CAL-P134 (#1835): 600 -> 1800. This is the first version of this number
    # that is MEASURED rather than inherited. The sweep is 372 non-empty
    # (category, month) cells over 15,948 eligible events; a stratified sample
    # of 64 of them — the 20 largest plus every eighth of the rest — took 377 s
    # through db-query, with 24 of those 64 hitting db-query's own 10 s row-path
    # cap so their true cost is a lower bound. The whole grid does not fit in
    # 600 s and never did; the 23-hour publish outage of 2026-08-29 is what that
    # looked like from outside.
    #
    # Raising a limit is normally the wrong move, and it is only safe here
    # because of the two things that landed with it: no single statement can run
    # longer than ``_CHUNK_TIMEOUT_S`` (45 s), so the longest uninterrupted
    # operation is bounded far below the limit; and the Redis write happens once,
    # at the end, after every slice has landed — so a run killed at the limit
    # publishes NOTHING rather than a short curve.
    soft_time_limit=1800,
    time_limit=1860,
    name="app.tasks.precompute_bookmaker_calibration",
)
def precompute_bookmaker_calibration(self):
    """Per-bookmaker moneyline calibration → Redis (#1835).

    CAL-P051. The starvation sibling of ``compute_calibration_prices`` directly
    above, and the one the #180 fix left behind: ``_precompute_bookmaker_
    calibration`` was reachable ONLY as a ``backfill_winners`` phase, sitting
    immediately behind that pipeline's FIRST budget guard. Measured 2026-08-13,
    the guard is where the pipeline stops — ``stopped_before:
    "bookmaker_closing"``, with ``successes_24h: 0`` and runs pinned at the 840s
    soft wall — so the writer had not executed, the 24h key had expired, and
    ``odds_api_bookmaker`` was simply absent from the live payload.

    Its own beat, so it drains regardless of what resolution costs that cycle.

    Idempotent and safe to re-run: one read-only aggregate, then one ``setex``
    of the whole bucket set. There is no cursor and no partial write — a
    soft-limit kill loses the run's compute and nothing else, and the next fire
    recomputes from scratch.

    ⚠️ 600s DID turn out to be too short, exactly as the paragraph this replaces
    warned, and the terminal contract worked: the run read NOT-GREEN instead of
    vanishing. What it could not do was keep the site publishing — the Redis key
    aged out of its 24h TTL and /api/calibration went 23 hours without a fresh
    curve. CAL-P134 took the next step that paragraph named, "a bounded or
    incremental query": the sweep is now 372 bounded (category, month) slices
    with a 45s per-statement ceiling and adaptive splitting, the statement
    itself is a single pass rather than two, and the limit above is measured.
    See ``_precompute_bookmaker_calibration`` for the numbers.
    """
    from app.tasks.backfill_winners import _precompute_bookmaker_calibration
    return _tracked_run("bookmaker_calibration", _precompute_bookmaker_calibration())


# --- Snapshot Retention ---

@celery_app.task(bind=True, soft_time_limit=1700, time_limit=1800, name="app.tasks.collapse_snapshots")
def collapse_snapshots(
    self,
    min_age_hours: int = 48,
    table: str = "odds",
    limit: int | None = None,
    time_budget_seconds: float | None = None,
    mode: str = "id_walk",
    max_days: float | None = None,
    slice_hours: float = 1.0,
):
    """Collapse consecutive identical snapshot rows for one table at a time."""
    from app.tasks.retention import _collapse_snapshots_impl
    return _tracked_run(
        f"collapse_snapshots:{table}",
        _collapse_snapshots_impl(
            min_age_hours,
            table,
            limit,
            time_budget_seconds=time_budget_seconds,
            mode=mode,
            max_days=max_days,
            slice_hours=slice_hours,
        ),
    )


# --- Matching Audits ---

@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.audit_canonical_keys")
def audit_canonical_keys(self, limit: int = 50):
    """Audit canonical key dedup quality with LLM verification."""
    from app.tasks.matching_audit import _audit_canonical_keys_impl
    return run_async(_audit_canonical_keys_impl(limit))


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.audit_prediction_market_links")
def audit_prediction_market_links(self, limit: int = 50):
    """Audit prediction market → event link quality with LLM verification."""
    from app.tasks.matching_audit import _audit_prediction_market_links_impl
    return run_async(_audit_prediction_market_links_impl(limit))


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.audit_related_futures")
def audit_related_futures(self, limit: int = 30):
    """Audit related futures coverage with LLM verification."""
    from app.tasks.matching_audit import _audit_related_futures_impl
    return run_async(_audit_related_futures_impl(limit))


# --- Matching Eval Metrics ---

@celery_app.task(bind=True, soft_time_limit=120, time_limit=150, name="app.tasks.compute_matching_metrics")
def compute_matching_metrics(self):
    """Compute prediction market matching coverage and accuracy metrics."""
    from app.tasks.matching_audit import _compute_matching_metrics_impl
    return run_async(_compute_matching_metrics_impl())


# --- Entity Registry Seeds (#171 execution rails; seed is on-demand only. The
# poly matchup backfill now ALSO has a 6h catch-up beat — #173/#1024 — since the
# ingest write-hook needs a net for the historical backlog + any missed rows) ---

@celery_app.task(
    bind=True,
    soft_time_limit=1500,
    time_limit=1560,
    name="app.tasks.seed_entity_registry",
)
def seed_entity_registry(self, persons_only: bool = True):
    """#171/#1020 — Run the A1 entity-registry fold-in seed in-worker.

    Removes the ``heroku run`` requirement (EPERM from the sandboxed crank). The
    person fold-in scans all individual-sport events + golf/motorsport futures
    outcomes, so it can exceed the GLOBAL 300s ``task_time_limit`` (a HARD limit →
    SIGKILL); a 1500s SOFT limit under a 1560s hard limit gives it room while
    keeping the overrun catchable. Idempotent + commits per batch, so a re-trigger
    resumes and a soft-limit overrun leaves committed progress intact.
    """
    from app.tasks.entity_seed import seed_entity_registry_impl
    return run_async(seed_entity_registry_impl(persons_only))


@celery_app.task(
    bind=True,
    soft_time_limit=900,
    time_limit=960,
    name="app.tasks.canonicalize_entities",
)
def canonicalize_entities_task(self, dry_run: bool = False):
    """#175 Item 1 — collapse same-family duplicate entities in-worker.

    On-demand merge of edition-multiplied person/team dups (e.g. "Alexandra Eala"
    ×15 across tennis tournament sport_keys) into one canonical entity, aliases
    repointed. Census-gated (cross-family homonyms left apart), additive-first,
    idempotent. 900s soft limit keeps the overrun catchable above the 300s cap.
    """
    from app.tasks.entity_seed import canonicalize_entities_impl
    return run_async(canonicalize_entities_impl(dry_run))


@celery_app.task(
    bind=True,
    soft_time_limit=900,
    time_limit=960,
    name="app.tasks.backfill_polymarket_matchups",
)
def backfill_polymarket_matchups(self, all_groups: bool = False):
    """#171/#1021 — Backfill ``matchup_title`` on poly game sub-markets in-worker.

    Recovers the "A vs. B" matchup from a sibling row in the same Polymarket group
    so the resolution engine reads both participants. Idempotent (only writes where
    missing); commits every 2000 rows. 900s soft limit keeps the overrun catchable
    above the global 300s hard cap.
    """
    from app.tasks.entity_seed import backfill_polymarket_matchups_impl
    return run_async(backfill_polymarket_matchups_impl(all_groups))


# --- Tier 1 Event Coverage Monitoring ---

@celery_app.task(bind=True, soft_time_limit=120, time_limit=150, name="app.tasks.check_tier1_coverage")
def check_tier1_coverage(self):
    """Alert when Tier 1 Kalshi game markets have no matching event."""
    from app.tasks.monitoring import check_tier1_event_coverage
    return run_async(check_tier1_event_coverage())


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360, name="app.tasks.compute_snapshot_distribution")
def compute_snapshot_distribution(self):
    """Compute snapshot count distribution and cache in Redis."""
    from app.tasks.monitoring import compute_snapshot_distribution_impl
    return run_async(compute_snapshot_distribution_impl())


#: The window `probability_change_24h` and `max_movement_24h` are NAMED for, and
#: which `/api/futures/movers` publishes to callers as `timeframe_hours`. It is a
#: constant rather than a literal because three statements below have to agree
#: with each other AND with that payload field; when they drifted apart nobody
#: could see it, which is the defect in `_expire_stale_deltas`' docstring.
MOVEMENT_WINDOW_HOURS = 24

#: Rows retired per run of `update_max_movement`, biggest mover first.
#:
#: BOUNDED ON PURPOSE, and the bound is not cosmetic. When this shipped there
#: were **1,604,840** expired deltas standing (measured on production
#: 2026-08-31), and one unbounded `UPDATE` over them would have blown this
#: task's own 120 s `soft_time_limit`, held the row locks against four live
#: pollers, and left 1.6 M dead tuples behind in a single transaction. At this
#: size the task converges over roughly three hours of its ten-minute cadence
#: while every individual run stays small.
#:
#: ORDERED BY MAGNITUDE, which is the half that matters to a reader: the 102,625
#: expired rows claiming a swing of ten points or more are exactly the ones that
#: reach `/api/futures/movers`, so the FIRST run clears the whole visible lie and
#: the long tail of small deltas drains behind it. Oldest-first or unordered
#: leaves the strip wrong for hours (gotcha #41 — ask what the ordering starts
#: on).
STALE_DELTA_BATCH = 100_000

#: Rows retired per run by statement A2, the GRADED sweep, biggest mover first.
#:
#: A separate constant from `STALE_DELTA_BATCH` because it drains a separate,
#: larger backlog against a different plan, and the two have to be tunable
#: without moving each other. Measured on production 2026-08-31: A2's selection
#: at this limit runs in **2.13 s** (parallel seq scan + external merge sort,
#: 20.9 MB spilled) against A's 3.7 s, so a run doing both stays far inside this
#: task's 120 s `soft_time_limit`.
#:
#: The backlog it drains is **1,870,447** graded outcomes still carrying a delta
#: (85.5% of all 2,186,901 non-null deltas), of which **134,277** claim a swing
#: of ten points or more. Magnitude-ordered for the same reason A is: the visible
#: rows go first and the tail follows (gotcha #41).
#:
#: WHAT ONE RUN ACTUALLY CLEARS, measured rather than claimed: the 100,000th
#: graded row by magnitude sits at **0.2300**, so the first run retires every
#: graded delta of >= 23 points — which covers the whole strip-visible set
#: named above, the worst of it at 0.45 — and the >= 10-point tail needs a
#: SECOND run, i.e. ~20 minutes on this task's 10-minute beat. The full
#: 1.87 M drains in ~19 runs, a little over three hours. Say two runs; do not
#: round it to one.
GRADED_DELTA_BATCH = 100_000

#: Rows retired per run by statement A3, the SELF-REFUTING sweep, biggest mover
#: first.
#:
#: Its own constant for the same reason A2 has one — a separate backlog against a
#: separate predicate, tunable without moving the other two — but sized for a
#: population three orders of magnitude smaller. Measured on production
#: 2026-09-16: **47 rows across 36 open markets**, so this batch is not a drain
#: schedule the way A's and A2's are. It is a ceiling that keeps one pathological
#: run (a writer regressing and impossible-ing the whole table) from blowing this
#: task's 120 s `soft_time_limit`, and at today's size every run clears the
#: backlog completely.
IMPOSSIBLE_PRIOR_BATCH = 10_000

#: The snapshot sources whose `probability` is the SAME QUANTITY as
#: `futures_outcomes.current_probability`, and therefore the only sources
#: statement A4 may subtract one from the other for (#4079, CERT-3107).
#:
#: 🔴 THIS IS A SCALE GUARD, AND WITHOUT IT A4 IS #1844 AGAIN.
#: `FuturesOddsSnapshot.probability` carries an explicit column contract —
#: "RAW implied probability for THIS ONE BOOKMAKER — vig-inclusive … Never
#: compare a raw row to a blend" — written because #1844 shipped an all-red
#: movers row for months by subtracting exactly these two things. A sportsbook
#: row is inflated by that book's vig; a de-vigged consensus
#: `current_probability` sits BELOW every raw row it was built from. So on a
#: vigged outcome `current - MIN(observed)` understates the supportable rise by
#: roughly the vig share, and A4 would retire an HONEST rise — the one failure
#: direction the statement claims it cannot have. The first draft's defence
#: ("the extremes are taken across every bookmaker, so a blend cannot sit
#: outside them") is true for same-scale sources and FALSE for vigged ones: it
#: was the statement's unstated precondition, and this constant is that
#: precondition made explicit.
#:
#: MEASURED on production 2026-09-19, which is why this lands as a guard and not
#: as a rewrite: the vigged population A4 could damage is EMPTY. Every one of
#: the 7,317 outcomes in A4's scope — open market, `|delta| >= 0.02`, any
#: observation in the window — is backed by a SINGLE prediction-market source
#: (polymarket 6,509, kalshi 808) and no sportsbook row at all; likewise all
#: 3,108 rows A4 retires (polymarket 2,752, kalshi 356). Scale identity on that
#: population is measured, not assumed: 7,255 of 7,317 (99.2%) carry a
#: `current_probability` equal to their latest snapshot to within 5e-7, and the
#: mean SIGNED gap is -0.000048 (polymarket) / +0.002952 (kalshi) — a vig offset
#: would be a large one-sided negative, and it is not there.
#:
#: FAIL-CLOSED, per outcome, on the presence of ANY foreign-scale row in the
#: window rather than by filtering those rows out of the extrema. An outcome
#: priced from both a sportsbook and a prediction market has a
#: `current_probability` this statement cannot reason about at all, so the
#: honest move is to leave its delta alone — A, A2 and A3 still cover it.
#:
#: `datagolf_model` (#10248, D2) is scale-identical by construction: both
#: DataGolf rails assign the same `prob` to `current_probability` and to the
#: snapshot, and there is one DataGolf row per leg, so no blend or vig sits
#: between them.
SCALE_IDENTICAL_SNAPSHOT_SOURCES = ("kalshi", "polymarket", "datagolf_model")

#: How far a delta may OVERSTATE what the outcome's own series supports before
#: statement A4 retires it (#4079).
#:
#: One point, and it is an artifact allowance rather than a policy. Even inside
#: `SCALE_IDENTICAL_SNAPSHOT_SOURCES` the two quantities are not the same
#: measurement to the last decimal: `current_probability` on a multi-source
#: outcome is a BLEND of same-scale sources while each snapshot row is one
#: source's own read, and the two are written by different passes. This absorbs
#: that last step. It does NOT absorb a vig — nothing this size could, which is
#: what the scale guard above is for.
#:
#: 🔴 IT IS A PAD ON OVERSTATEMENT, NOT ON PRICE EQUALITY, and the first draft
#: of this statement got that wrong in a way worth recording. That draft asked
#: whether the claimed previous price — `current - change` — appeared in the
#: window at all. It retired the specimen correctly AND retired the control:
#: "Rain in Denver in Sep 2026?" / "Above 1 inch" was serving a true "up 54
#: points today", and between two reads the same delta-blind writer nudged its
#: price 0.83 -> 0.85 without touching the delta, moving the implied prior from
#: 0.29 (in the series) to 0.31 (not in it). An exact-prior test therefore
#: punishes an honest caption for two points of drift, and no tolerance small
#: enough to be a rounding pad survives that. The test below asks the question
#: the reader is actually owed — did this outcome travel as far as the card
#: says — which drift in the direction of the claim cannot defeat.
#:
#: Widening it only ever retires FEWER rows. MEASURED on production 2026-09-19
#: over the 7,615 open outcomes carrying a `>= 0.02` delta and any observation in
#: the window: 0.0 -> 3,337 retired, 0.01 -> 3,242, 0.05 -> 1,771. So a pad of
#: one point is within 3% of no pad at all — which is what makes it an artifact
#: allowance — while five points would be a different statement.
UNOBSERVED_PRIOR_TOLERANCE = 0.01

#: Rows retired per run by statement A4, the OVERSTATED-MOVE sweep, biggest
#: mover first.
#:
#: Its own constant, for the reason A2 and A3 each have one: a separate backlog
#: against a separate predicate, tunable without moving the others. Sized from
#: the measurement in A4's comment — 3,242 standing rows at the `>= 0.02`
#: reader-visible floor on 2026-09-19 — so one run clears the whole backlog
#: today and the ceiling is there to keep a regressing writer from blowing this
#: task's 120 s `soft_time_limit`, not to schedule a drain.
#:
#: MEASURED rather than assumed, because A4 is the first of these statements
#: that touches `futures_odds_snapshots` at all and its cost had to be paid for
#: explicitly: EXPLAIN ANALYZE of the selection at this limit on production
#: 2026-09-19 ran in **1.77 s** returning 3,242 rows, against A's 3.7 s and A2's
#: 2.13 s. A run doing all four stays far inside the soft limit. (The
#: exact-prior draft this replaced cost 3.4 s for the same scan; one lateral
#: aggregate is cheaper than two correlated `EXISTS` over the same rows.)
UNOBSERVED_PRIOR_BATCH = 10_000

#: Rows retired per run by statements A5 and A6, the RANK-CLAIM sweeps.
#:
#: `rank_change_24h` is the delta's twin and has exactly its disease. All three
#: delta writers set the pair in ONE statement — `kalshi.py:2004`,
#: `polymarket.py:3116` (`FuturesOutcome.rank - rank`) and `futures.py:308`
#: (`old_rank - rank`) — so it is a PER-POLL rank change wearing a 24-hour name,
#: and it freezes on a row nothing writes exactly as the delta does.
#:
#: A through A4 never touched it, so every row they swept kept its rank claim.
#: Measured on production 2026-09-19: **394,345** outcomes carry a non-zero
#: `rank_change_24h`, and **373,272 of them (94.7%) are already dead by A's or
#: A2's own predicate** — the delta was retired out from under a rank claim that
#: outlived it.
#:
#: THE READER SEES THIS AS "New favorite" WITH NO MOVEMENT. `futures_highlights`
#: derives `leader_was_different` from the rank-1 outcome's `rank_change_24h`
#: ALONE (~line 842), which prints the "New favorite" copy and adds
#: `FUTURES_WEIGHTS["leader_change"] = +15`, while `feed.py`'s `movement` comes
#: from `probability_change_24h`. Of 11 served "New favorite" cards at 0555Z,
#: the **4 whose leader served no movement were all graded rows carrying a live
#: rank claim**; the other 7 had real movement and are the control.
#:
#: SMALLER THAN THE DELTA BATCHES AND UNORDERED, both derived rather than chosen:
#:   * 50,000 because the selection is a seq scan (no partial index on this
#:     column, and this ship adds no migration) measured at **1.70 s** per 50 k
#:     against A's 0.51 s and A2's 0.92 s — two of these keep the run's added
#:     cost near 3.5 s inside the 120 s `soft_time_limit`. The 373 k backlog
#:     drains in ~8 runs, about 80 minutes on the ten-minute beat.
#:   * UNORDERED, unlike A/A2, and that is the deliberate part. Ordering by
#:     `abs(rank_change_24h)` would rank a 12-place move deep in a board above a
#:     one-place move into position 1 — but position 1 is the only rung that
#:     prints "New favorite", so magnitude is the wrong priority here. The
#:     honest alternative, `ORDER BY rank`, measured **9.25 s** per 100 k (an
#:     index walk over the whole ordered index) — 5x the scan — to reorder a
#:     backlog that fully drains inside 80 minutes either way. Gotcha #41 asks
#:     what the ordering starts on; here it buys nothing a reader can see.
#:
#: NON-ZERO ONLY, which is where these part company with A and A2. A clears a
#: stored `0.0` because statement B aggregates `MAX(ABS(delta))` and a surviving
#: zero keeps a market inside that GROUP BY, blocking C from lowering it.
#: `rank_change_24h` feeds no aggregate, and every consumer already reads 0 and
#: NULL identically — `futures_highlights.py:838,844` (`rank_change and
#: rank_change != 0`), `snippet_angles.py:138`, and iOS
#: `FuturesDetailView.swift:641` (`rankChange != 0`). Sweeping zeros would
#: rewrite millions of rows and change nothing any reader can see.
STALE_RANK_BATCH = 50_000
GRADED_RANK_BATCH = 50_000

#: How old the OLDEST observation in the window must be before statement A7 will
#: treat it as a dated baseline for a claim about "today" (#4079).
#:
#: Half the window, DERIVED from it rather than typed as 12, so the two cannot
#: drift into disagreeing about what "today" means.
#:
#: 🔴 THIS IS THE REFUSAL-TO-GUESS BOUND, and it is the half of A7 that keeps it
#: honest. A7 contradicts a claim by comparing `current_probability` against the
#: oldest price we observed inside the window. If that observation is twenty
#: minutes old, the comparison is a statement about twenty minutes and refuting
#: a claim about the day with it would be the same error A7 exists to correct,
#: pointed the other way. An outcome we have only just started observing has no
#: dated baseline, so A7 leaves it alone — "we never looked that far back" and
#: "we looked and it went the other way" are different findings and only the
#: second one refutes the claim (gotcha #53, and A4's `obs.lo IS NOT NULL` is
#: the same stance one step weaker).
#:
#: MEASURED on production 2026-09-19 07:45Z over A4's scope (open market,
#: `|delta| >= 0.02`, same-scale observations in the window): of 2,794 rows,
#: 2,386 (85%) carry a basis at least twelve hours old and 1,441 (52%) one at
#: least twenty. Raising the bar to twenty hours would drop A7's population from
#: 143 rows to 91 and buy nothing: at twelve hours the card's word is already
#: wrong about at least half the day it names.
#: Integer division deliberately: `window_hours` is bound as an int in every
#: other statement here and asyncpg infers a bare parameter from what it is
#: handed, so keeping both the same type keeps both interval expressions the
#: same expression.
DATED_BASIS_MIN_AGE_HOURS = MOVEMENT_WINDOW_HOURS // 2

#: Rows retired per run by statement A7, the CONTRADICTED-DIRECTION sweep,
#: biggest claim first.
#:
#: Its own constant for the reason every other statement here has one — a
#: separate backlog against a separate predicate — and sized the same way:
#: A7's whole standing population at the reader-visible floor measured **143
#: rows at 07:47Z on 2026-09-19 and 153 four minutes later**, so one run clears
#: the standing backlog many times over and this ceiling exists only to keep a
#: regressing writer from blowing the task's 120 s `soft_time_limit`. (Both
#: numbers are quoted because the drift is the point: the population accrues
#: continuously as writers strand deltas, so a single figure would read as a
#: fixed backlog when it is a rate.)
#:
#: COST, paid explicitly because A7 is the second statement to touch
#: `futures_odds_snapshots`: it reuses A4's lateral over A4's rows and adds
#: three aggregates to it (the ordered first value, `min(captured_at)` and the
#: source count) rather than opening a second scan. EXPLAIN ANALYZE on
#: production is quoted at the statement.
CONTRADICTED_DIRECTION_BATCH = 10_000

#: Markets whose dated basis statement A8 publishes per run, loudest claim first.
#:
#: Sized off the population it serves rather than a round number: **1,495 open
#: markets** carry at least one outcome making a movement claim at the reader-
#: visible floor (production, 2026-09-19 09:2xZ), so one run banks the whole
#: standing book six times over and this ceiling exists only to keep a
#: regressing writer from blowing the task's 120 s `soft_time_limit`.
#:
#: Ordered by the market's LOUDEST surviving claim rather than by id, for the
#: reason every other statement here is magnitude-ordered: if the bound ever
#: binds, the markets that go unbanked should be the ones whose cards are
#: whispering, not the ones shouting a number at page one. An id order would
#: starve the high end of the table permanently.
DATED_BASIS_BANK_BATCH = 10_000

#: How far INSIDE the window A8-DG takes its basis (#10248 after-check).
#:
#: The reader refuses a basis older than the window, so a basis banked at the
#: window's edge expires minutes after the sweep that banked it. DataGolf's
#: history is dense — a snapshot every 4-6 min in play — so the oldest in-window
#: observation is ALWAYS at the edge, and the dated move went dark until the
#: next sweep: MEASURED on production 2026-10-03, the 11:58Z sweep banked the
#: Dunhill winner's leaders off 12:01:13Z the day before (valid ~3 min), with
#: sweeps 10-14 min apart, so the leader's 24h column read "-" most of the
#: round. Taking the basis this far inside the window keeps every banked cell
#: valid past the next sweep, with one missed run to spare; a STOPPED sweep
#: still fails closed, just this much later. The move a reader sees then spans
#: 23.5-24 h, which is still "the day" by the minimum-age bar above.
#:
#: DataGolf's arm only; the shared A8 is unchanged (#10248 scope).
DATED_BASIS_BANK_LEAD_MINUTES = 30


#: How many runs statement A10 spreads the opening-book judgement over (#8612).
#:
#: A leg's opening never moves, so its verdict never goes stale and does not
#: need judging every ten minutes. Judging the whole population at once does
#: not fit: 40,538 open legs sit at or past the surprise rung (production,
#: 2026-09-25), and one read over all of them hit db-query's 10 s timeout.
#: One twelfth of the markets (`id % 12`) judged 3,144 legs in 856 ms. At the
#: ten-minute cadence each market is re-judged every two hours, which is also
#: how soon a new listing's opening is judged.
OPENING_BOOK_SLICES = 12

#: How long one lock acquisition in the movement core may WAIT (#10090).
#:
#: Each retirement transaction (one chunk of A1-A7, see
#: `MOVEMENT_RETIRE_CHUNK`) commits its outcome rows with its own markets'
#: maxima. Outcome targets use SKIP LOCKED; the maxima's market waits stay
#: bounded so maintenance cannot queue indefinitely while holding quote rows. A
#: full B/C recompute follows in its own transaction with the same wait bound
#: and no outcome locks held. This bounds acquisition; the chunk bounds how long
#: a retired row stays locked.
#: Half a second is under the server's 1 s deadlock_timeout. A timeout raises
#: 55P03 and rolls back that transaction, never a partial outcome/max pair.
MOVEMENT_CORE_LOCK_TIMEOUT_MS = 500

#: Outcome rows one retirement transaction may lock (#10090 part 2).
#:
#: Statement A's 100 k-row UPDATE ran 68-93 s on production (2026-10-30
#: 16:11-16:38Z), and every row it took stayed locked until A1-A6 committed
#: together. A poller's `INSERT INTO futures_outcomes` waited 15 -> 47 s behind
#: it (`pg_blocking_pids` named the sweep). So A, A2, A5 and A6 read their
#: targets first without locks (same predicate, order and LIMIT), and then
#: retire them this many at a time. Each chunk commits with its markets' maxima,
#: so a retired row stays locked for about one chunk. At that run's rate,
#: 100 k rows in ~80 s, a chunk takes under a second. A4 and A7 chunk their
#: prepared ids the same way. A3 (a 47-row population) stays one statement.
#:
#: A row a writer holds is skipped and is NOT replaced by the next candidate in
#: this run. It is retired by the next run, as a skipped row already was.
MOVEMENT_RETIRE_CHUNK = 1_000

#: How long one retirement transaction may sit idle between its own statements
#: before Postgres ends the session (#10090 part 2).
#:
#: A worker restart on 2026-10-30 orphaned statement A's backend, which held its
#: rows for 15 minutes until it was killed by hand. A chunk returns at most
#: `MOVEMENT_RETIRE_CHUNK` market ids, so it no longer stalls in ClientWrite.
#: But a worker that dies between a chunk's UPDATE and its COMMIT leaves the
#: backend idle in transaction, holding the chunk's rows until the server
#: notices the dead peer. Between its own statements a healthy chunk is idle
#: for milliseconds. Applied with `SET LOCAL`, so it ends with the
#: transaction; no server or role setting changes
#: (`calibration_paired_publication.IDLE_IN_TRANSACTION_TIMEOUT_MS` is the
#: precedent).
MOVEMENT_CHUNK_IDLE_TIMEOUT_MS = 5_000

#: Per-run statement timeout for A10 (opening-book spread scan, 1/12th slice).
MOVEMENT_OPENING_TIMEOUT_MS = 15_000

#: Seconds into a run after which retirement stops (#10090 / #14183): no
#: prepare read or chunk starts, and a prepare read still running is cancelled by
#: its own `statement_timeout`. Tightened 70 -> 50 s so the tail (`A8-DG`,
#: `A9-DG`, `A8`, `A9`, and `warm_futures_movers`) always starts with >= 50 s
#: inside the 120 s `soft_time_limit`.
MOVEMENT_RETIRE_BUDGET_SECONDS = 50

#: Seconds into a run after which the full B/C recompute starts no new chunk
#: (worker audit 2026-11-06 B-5; tightened 95 -> 70 s for #14183 so the dated
#: basis bank always keeps headroom before `MOVEMENT_BANK_DEADLINE_SECONDS`).
MOVEMENT_RECOMPUTE_DEADLINE_SECONDS = 70

#: Deadline (seconds from run start) for the dated-basis bank transaction
#: (`A8-DG`, `A9-DG`, `A8`), leaving >= 25 s for isolated `A9` and warm (#14183).
MOVEMENT_BANK_DEADLINE_SECONDS = 95

#: Deadline (seconds from run start) for isolated `A9` unbank (#14183).
MOVEMENT_TAIL_DEADLINE_SECONDS = 105

#: Saved-cursor paged PK sweep & batch bounds for `A9` (clear expired
#: `dated_basis_24h` keys in small per-page committed transactions so progress is
#: never lost on `statement_timeout`, pausing cleanly at the tail deadline and
#: wrapping at end-of-table, #14183).
MOVEMENT_UNBANK_CURSOR_KEY = "bainluck:update_max_movement:a9_unbank_cursor"
MOVEMENT_UNBANK_PAGE_SIZE = 500
MOVEMENT_UNBANK_FALLBACK_PAGE_SIZES: tuple[int, ...] = (125, 30)
MOVEMENT_UNBANK_BATCH = 500
MOVEMENT_UNBANK_MAX_PAGES = 2_000
MOVEMENT_UNBANK_PAGE_TIMEOUT_MS = 10_000
MOVEMENT_UNBANK_MIN_PAGE_MS = 3_000

#: The minute of the hour whose `update_max_movement` run is the HEAVY one
#: (worker audit 2026-11-06 B-5). Only that run takes A4's and A7's snapshot
#: LATERAL scans and the full B/C recompute; the other five runs an hour do the
#: cheap sweeps (A10, A, A2, A3, A5, A6) and the banks with the whole retirement
#: budget. Measured 2026-11-06: 1 of 9 runs finished, because the A4 prepare
#: (48.9 s at its worst that day) spent the 70 s budget and the full recompute
#: then hit a 500 ms lock timeout or the soft limit, so Discover's movement pool,
#: /search movers and iOS movers served frozen deltas. :20 rather than :00 or :50,
#: which are the queue's two crowded minutes in the same audit.
MOVEMENT_HEAVY_MINUTE = 20


def _movement_run_clock() -> float:
    """The clock `MOVEMENT_RETIRE_BUDGET_SECONDS` is measured on."""
    return _time.monotonic()

#: A4's and A7's eligibility, ONE text each, shared by the lock-free prepare
#: read and the locking write (#10090). Their `futures_odds_snapshots` LATERAL
#: over every candidate leg is the core's costly scan; run inside the core it
#: kept every outcome A1-A3 had already taken locked for its whole duration.
#: So it runs FIRST, before any outcome lock, and returns at most `:batch` ids;
#: the core then re-evaluates this SAME predicate restricted to those ids
#: (`fo.id = ANY(:prepared_ids)`) under `FOR NO KEY UPDATE OF fo SKIP LOCKED`. The
#: re-check is the version check: a row a writer rewrote, or that A1-A3 already
#: cleared, or whose window moved, simply no longer qualifies and is
#: left as it is — nothing is retired on the prepare read's word alone. A row
#: that newly qualifies after the prepare waits for the next run, as a skipped
#: locked row already does. Comments inside stay with the shared text.
A4_UNOBSERVED_PREDICATE = """                        FROM futures_outcomes fo
                        JOIN futures_markets fm ON fm.id = fo.market_id
                        CROSS JOIN LATERAL (
                            SELECT min(s.probability) AS lo,
                                   max(s.probability) AS hi,
                                   bool_or(
                                       s.bookmaker <> ALL(:scale_identical)
                                   ) AS foreign_scale
                            FROM futures_odds_snapshots s
                            WHERE s.outcome_id = fo.id
                              AND s.captured_at
                                  > now() - (:window_hours * interval '1 hour')
                        ) obs
                        WHERE fo.probability_change_24h IS NOT NULL
                          AND fo.current_probability IS NOT NULL
                          AND abs(fo.probability_change_24h) >= :floor
                          AND fm.status = 'open'
                          AND obs.lo IS NOT NULL
                          -- `IS FALSE`, never `NOT foreign_scale`: NULL (no
                          -- rows) and TRUE (a vigged row) must BOTH fail, and
                          -- `NOT NULL` is NULL, which the planner drops anyway
                          -- — spelled this way so the fail-closed intent is
                          -- readable rather than incidental.
                          AND obs.foreign_scale IS FALSE
                          AND CASE
                                WHEN fo.probability_change_24h > 0
                                THEN fo.probability_change_24h
                                     > (fo.current_probability - obs.lo)
                                       + :tolerance
                                ELSE fo.probability_change_24h
                                     < (fo.current_probability - obs.hi)
                                       - :tolerance
                              END
"""

A7_CONTRADICTED_PREDICATE = """                        FROM futures_outcomes fo
                        JOIN futures_markets fm ON fm.id = fo.market_id
                        CROSS JOIN LATERAL (
                            SELECT (array_agg(
                                        s.probability ORDER BY s.captured_at
                                    ))[1] AS basis,
                                   min(s.captured_at) AS basis_at,
                                   count(DISTINCT s.bookmaker) AS sources,
                                   bool_or(
                                       s.bookmaker <> ALL(:scale_identical)
                                   ) AS foreign_scale
                            FROM futures_odds_snapshots s
                            WHERE s.outcome_id = fo.id
                              AND s.captured_at
                                  > now() - (:window_hours * interval '1 hour')
                        ) obs
                        WHERE fo.probability_change_24h IS NOT NULL
                          AND fo.current_probability IS NOT NULL
                          AND abs(fo.probability_change_24h) >= :floor
                          AND fm.status = 'open'
                          AND obs.basis IS NOT NULL
                          -- `IS FALSE` for A4's reason: NULL and TRUE must both
                          -- fail, so the fail-closed intent is readable.
                          AND obs.foreign_scale IS FALSE
                          AND obs.sources = 1
                          AND obs.basis_at
                              <= now()
                                 - (:basis_age_hours * interval '1 hour')
                          -- Direction AND materiality in one CASE, written as
                          -- two subtractions rather than `abs()` + `sign()` so
                          -- that each arm reads as the contradiction it tests:
                          -- a claim that it ROSE, refuted by a dated FALL of at
                          -- least the card floor, and the mirror.
                          AND CASE
                                WHEN fo.probability_change_24h > 0
                                THEN obs.basis - fo.current_probability
                                     >= :floor
                                ELSE fo.current_probability - obs.basis
                                     >= :floor
                              END
"""


def _opening_book_slice(epoch_seconds: float) -> int:
    """The slice statement A10 judges on a run starting at `epoch_seconds`."""
    return int(epoch_seconds // 600) % OPENING_BOOK_SLICES


def _load_unbank_cursor() -> int:
    """Resume PK cursor for A9 unbank walk; missing/unreadable restarts at 0."""
    try:
        from app.tasks.redis_state import get_redis_client

        raw = get_redis_client(fast_fail=True).get(MOVEMENT_UNBANK_CURSOR_KEY)
        if raw is None:
            return 0
        val = int(raw)
        return val if val >= 0 else 0
    except Exception:  # noqa: BLE001
        return 0


def _save_unbank_cursor(cursor: int) -> bool:
    """Persist A9 unbank PK cursor in Redis (7-day TTL)."""
    try:
        from app.tasks.redis_state import get_redis_client

        get_redis_client(fast_fail=True).set(
            MOVEMENT_UNBANK_CURSOR_KEY,
            str(max(0, int(cursor))),
            ex=86400 * 7,
        )
        return True
    except Exception:  # noqa: BLE001
        logger.warning("update_max_movement: A9 cursor write failed; next run restarts")
        return False


@celery_app.task(bind=True, soft_time_limit=120, time_limit=150, name="app.tasks.update_max_movement")
def update_max_movement(self, heavy: bool = True):
    """Retire expired movement deltas, recompute max_movement_24h, publish movers.

    ``heavy`` (worker audit 2026-11-06 B-5): the beat passes ``heavy=False`` on
    five of its six runs an hour and ``True`` on the :20 run
    (`MOVEMENT_HEAVY_MINUTE`). A light run skips A4's and A7's snapshot LATERAL
    scans and the full B/C recompute; every other statement runs as before. A
    direct call (the default) is a heavy run, which is what the task always was.

    LAT-P115: this task WRITES the column `/api/futures/movers` ranks by, so it
    is also the honest place to publish that answer. The warm runs AFTER the
    commit and inside its own guard — the column update is this task's job and a
    cache write must never be able to fail it or roll it back.

    ── WHY THERE ARE FOUR RETIRING STATEMENTS AND NOT ONE (item 12 / CAL-P159) ─

    `probability_change_24h` is not a 24-hour change. All four writers
    (`tasks/kalshi.py`, `tasks/polymarket.py` x2, `tasks/futures.py`) store
    `new - previous` at write time — a PER-WRITE delta — and nothing ever
    recomputed it over a window. So it FREEZES: a row that stops being written
    keeps serving its last delta forever, and the column's name keeps promising
    that the number describes the last day.

    Measured on production 2026-08-31, which is what sized the batch above:
    2,186,901 outcomes carried a non-null delta and **1,604,840 of them (73%)
    had not been touched in 24 hours**; 26,076 of the 31,568 open markets
    carrying a `max_movement_24h` had no fresh outcome at all. On the strip
    itself — `GET /api/futures/movers?limit=20`, which labels itself
    `timeframe_hours: 24` — **17 of the 20 served rows were older than 24 hours
    and the oldest was six weeks old.** Alex read one of them on market 109441 as
    a genuine -71.5 point day.

    The fix is upstream of every reader, and that is deliberate. LAT-P108 already
    measured the obvious read-side freshness filter and REFUSED it (see the long
    comment over `_MOVERS_POOLED` in `routes/futures.py`): `/api/futures/movers`
    ranks a candidate pool by `max_movement_24h`, which is only a provable
    SUPERSET of the answer while it equals `MAX(ABS(change))` over ALL of a
    market's outcomes. Filtering the answer by freshness while ranking the pool
    unfiltered breaks that bound — at limit 20 the two arms disagree on VALUES.
    Clearing the column here keeps the identity exactly true, so the bound and
    every one of the ~130 other readers stay correct for free. Do not re-derive
    the read-side fix; `tests/test_futures_stamp_semantics.py` also rejects one.

    Statement A3 exists because "it freezes" has a SECOND shape that A cannot
    see, and it is the worse one (#6536). A row that stops being written keeps
    serving its last delta — that is A's case, and `last_updated` finds it. But a
    row that KEEPS being written by a price writer which does not touch the delta
    also strands it, while looking perfectly fresh: `current_probability` moves,
    the delta does not, and the pair stops describing the same instant. Those
    rows are immune to A by construction (the writer bumps `last_updated` hourly)
    and to A2 (they are open). The tell is on the row itself —
    `current_probability - probability_change_24h` is the previous price, and
    when it lands outside [0, 1] no venue ever quoted it. Measured 2026-09-16:
    47 rows, 36 open markets, the worst of them green on Discover page one
    telling a reader that an outcome sitting at 8% had risen 80 points.

    Statement A4 exists because A3's tell is a PROXY for the thing that is
    actually wrong, and the proxy only fires on the extreme tail (#4079). A3
    asks whether the implied previous price is a legal probability; the question
    a reader is owed is whether this outcome travelled as far as the card says.
    Measured 2026-09-19: A3's population was 47 rows, while 1,365 of the 2,384
    reader-visible movers — 57%, across 903 markets — claimed a move larger than
    anything their own snapshot series recorded in 24 hours. One of them was on
    Discover page one telling a reader that a market trading at 7% had fallen 74
    points that day, on an outcome whose whole day ran between 5% and 10%.

    Statements A5 and A6 exist because `probability_change_24h` has a TWIN that
    the first four forgot. `rank_change_24h` is written by the same three
    writers in the same statement (`kalshi.py:2004`, `polymarket.py:3116`,
    `futures.py:308`), is a PER-POLL rank change under a 24-hour name, and
    freezes the same way — but nothing ever swept it, so A/A2/A3/A4 retired
    deltas out from under rank claims that outlived them. Measured 2026-09-19:
    394,345 outcomes carry a non-zero rank change and 373,272 (94.7%) are
    already dead by A's or A2's predicate. The reader meets it as a
    "New favorite" card with no movement: `futures_highlights` reads
    `leader_was_different` off the rank-1 outcome's `rank_change_24h` alone, and
    of 11 served "New favorite" cards the 4 whose leader showed no movement were
    all graded rows carrying a live rank claim.
    A5 and A6 are separate statements rather than a `SET` added to A and A2 for
    a reason that is measured: A and A2 select on `probability_change_24h IS NOT
    NULL`, so on the rows that matter — the ones whose delta they already
    retired — that widening would have been INERT. A3 and A4 instead take the
    rank claim in their own `SET`, because their rows are open, ungraded and
    freshly stamped, so A5 and A6 can never reach them.

    Statement A7 exists because A4 bounds the SIZE of the claim and never its
    DIRECTION, and a claim can sit inside the window's extrema while pointing
    the wrong way. A4 asks "did it travel this far"; A7 asks "did it travel this
    way", against the oldest price we observed in the window. Measured
    2026-09-19: of 2,794 rows in A4's scope, 149 have a dated comparison that
    materially contradicts their sign against a basis at least twelve hours old,
    and A4 keeps 143 of them — nearly disjoint populations. Four were movement
    chips on the served feed that minute, two of them telling a reader an
    outcome that had risen forty points was down seven.

    Statement C exists because statement B structurally cannot lower a market.
    B drives off `GROUP BY market_id` over non-null deltas, so a market whose
    last delta just expired vanishes from the aggregate and RETAINS its old
    `max_movement_24h` forever. That is the 26,076, and clearing A without C
    would have left them ranked exactly as they are today.
    """
    async def _impl():
        import time as _phase_time
        _phase_t0 = _phase_time.monotonic()

        def _mark(label):
            # Where a run is when its 120 s soft limit hits: the traceback only
            # shows the event loop waiting on the database (Nov 16, 6 of 6 runs).
            logger.info("update_max_movement phase %s at %.1fs", label, _phase_time.monotonic() - _phase_t0)

        from decimal import Decimal

        from app.tasks.base import get_task_session
        from sqlalchemy import text

        run_started = _movement_run_clock()
        # Each retirement statement the budget stopped, with the prepared ids
        # it left for the next run (None: its read never ran).
        retire_deferred = {}

        def retire_budget_spent(
            label, unattempted=None, deadline_s=MOVEMENT_RETIRE_BUDGET_SECONDS,
        ):
            if _movement_run_clock() - run_started < deadline_s:
                return False
            retire_deferred[label] = unattempted
            return True

        # A4's floor is the threshold that decides whether a card names a mover
        # at all. Imported from the module that OWNS that decision rather than
        # restated as a number here, so the sweep and the copy layer cannot
        # drift into disagreeing about which deltas a reader can ever see.
        from app.utils.futures_highlights import MODERATE_MOVEMENT_THRESHOLD

        # A8's carrier key, imported from the module the READER resolves it
        # with, for exactly the reason the floor above is imported rather than
        # retyped: a producer and a consumer that spell a key two ways is a
        # bank nobody can find, and the failure is silent — the card simply
        # never says "today" again.
        from app.utils.futures_market_snapshot import DATED_BASIS_METADATA_KEY

        # A8-DG's mark (#10248, D4), from the reader's module for the same
        # reason as the bank key above.
        from app.utils.futures_market_snapshot import (
            DATED_BASIS_ELIGIBILITY_METADATA_KEY,
            DATED_BASIS_PRICED_LEG,
        )

        # A8's price test (#8594). The empty-book rail, imported from the module
        # that owns it for the floor's reason: a basis the sweep calls a price
        # and a book the feed calls empty must be the same line.
        from app.utils.feed_market_quality import FEED_PHANTOM_MIN_SPREAD

        # A10's scope (#8612): the smallest lifetime move a card can score or
        # state, and the key the reader looks the refused legs up under — both
        # imported from their owners so the sweep and the reader cannot drift.
        from app.utils.futures_highlights import MODERATE_SURPRISE_THRESHOLD
        from app.utils.futures_market_snapshot import UNPRICED_OPENING_METADATA_KEY
        from app.utils.repair_lock_budget import (
            SET_LOCK_TIMEOUT_SQL,
            is_lock_timeout,
            lock_timeout_value,
        )
        from app.utils.statement_timeout import is_statement_timeout

        # 🔴 A4's two thresholds are bound as `Decimal`, and a `float` here is a
        # REAL BUG, not a style preference. Both columns A4 compares are
        # `numeric(7, 6)`, so Postgres infers a bare parameter in
        # `abs(probability_change_24h) >= $1` as NUMERIC — and asyncpg then
        # converts the Python double to numeric at its full binary value.
        # `float(0.02)` is 0.0200000000000000004163…, which as a numeric is
        # strictly GREATER than the stored 0.020000, so a delta sitting exactly
        # on the floor fails its own floor test. Caught by
        # `test_a_delta_below_the_card_floor_is_left_alone` in the real-Postgres
        # gate, which is the only instrument that can see it: the recording
        # double never evaluates a comparison, and a SQL literal (what the
        # production EXPLAIN used) is parsed as an exact decimal and behaves.
        # `Decimal(str(x))` keeps the whole predicate in exact decimal
        # arithmetic, which is the same stance A3's comment takes for the same
        # reason.
        floor = Decimal(str(MODERATE_MOVEMENT_THRESHOLD))
        tolerance = Decimal(str(UNOBSERVED_PRIOR_TOLERANCE))

        priced = (
            "((s.yes_bid IS NULL AND s.yes_ask IS NULL)"
            " OR s.yes_ask - s.yes_bid < :max_spread)"
        )
        max_spread = Decimal(str(FEED_PHANTOM_MIN_SPREAD))

        # A10 reads opening/current prices and snapshots, never the delta or
        # rank fields retired below. Finish its independent metadata write
        # before taking outcome locks, so its snapshot sweep cannot prolong
        # quote blocking. Release market locks here as well: carrying them
        # into the outcome sweeps would reverse the existing lock order.
        async with get_task_session() as session:
            _mark("A10")
            # A10. LIST THE OPENINGS THAT WERE NEVER A PRICE (#8612).
            #
            #     A8's rule, applied to the lifetime baseline. A card says
            #     "down 86.3 points since Aug 19" by subtracting
            #     `opening_probability`, and on 2026-09-25 Discover card 40 did
            #     exactly that for "Kanye West performs in Russia by October
            #     31?" from a 0.94 opening stored off a 16c/96c book. Card 73 was
            #     the untraded midpoint (#5539): Starship, 0.495 on 2c/97c,
            #     "up 37 points since Jul 31". Of 3,144 open legs at or past
            #     the surprise rung in one slice, 1,381 had an opening like that.
            #
            #     The judgement uses A8's `priced` rule on the snapshot taken at
            #     `opening_captured_at`: no book at all is a price, a spread
            #     under the rail is a price, and anything else (wide, or one
            #     side empty) is not. A leg with no snapshot at that instant is
            #     NOT listed: the LEFT JOIN leaves both sides NULL, which is the
            #     no-book arm. We cannot show it was junk, and absence has
            #     always meant "measure from it".
            #
            #     Only the refused are listed, as `[outcome_id, ...]` under the
            #     reader's key. An empty verdict REMOVES the key, and
            #     `IS DISTINCT FROM` skips the unchanged, for A8's reason: this
            #     rides the size-capped shared artifact, and a market with
            #     nothing to refuse should carry nothing.
            #
            #     🔴 THE COLUMN ITSELF IS NOT TOUCHED. `opening_probability` is
            #     calibration's fallback price (gotcha #144), so rewriting it
            #     would move the published curve. The list only tells the card
            #     which subtraction it may not print.
            #
            #     Sliced by `id % OPENING_BOOK_SLICES`; the constant explains why.
            opening_key = UNPRICED_OPENING_METADATA_KEY
            opening_slice = _opening_book_slice(_time.time())
            opening_markets = 0
            try:
                await session.execute(
                    text("SELECT set_config('statement_timeout', CAST(:ms AS text), true)"),
                    {"ms": f"{MOVEMENT_OPENING_TIMEOUT_MS}ms"},
                )
                openings = await session.execute(
                    text(f"""
                        UPDATE futures_markets fm
                        SET market_metadata =
                                CASE WHEN verdict.ids = '[]'::jsonb
                                     THEN fm.market_metadata
                                          - CAST('{opening_key}' AS text)
                                     -- Not `coalesce`: a JSON `null` (what an ORM
                                     -- `None` stores) is not SQL NULL, and
                                     -- `'null' || {{...}}` builds an ARRAY.
                                     ELSE (CASE WHEN jsonb_typeof(fm.market_metadata)
                                                     = 'object'
                                                THEN fm.market_metadata
                                                ELSE '{{}}'::jsonb END)
                                          || jsonb_build_object('{opening_key}', verdict.ids)
                                END
                        FROM (
                            SELECT fo.market_id,
                                   coalesce(
                                       jsonb_agg(fo.id ORDER BY fo.id)
                                           -- `coalesce(..., false)`: a ONE-sided
                                           -- book makes `priced` NULL (NULL minus
                                           -- a number), and it must list, not drop.
                                           -- A leg with no snapshot reads both
                                           -- sides NULL, the no-book arm: unlisted.
                                           FILTER (WHERE NOT coalesce({priced}, false)),
                                       '[]'::jsonb
                                   ) AS ids
                            FROM futures_outcomes fo
                            JOIN futures_markets m ON m.id = fo.market_id
                            LEFT JOIN LATERAL (
                                SELECT s.yes_bid, s.yes_ask
                                FROM futures_odds_snapshots s
                                WHERE s.outcome_id = fo.id
                                  AND s.captured_at >= fo.opening_captured_at
                                  AND s.captured_at
                                      < fo.opening_captured_at + interval '1 second'
                                ORDER BY s.captured_at
                                LIMIT 1
                            ) s ON true
                            WHERE m.status = 'open'
                              AND m.id % :slices = :slice
                              AND fo.opening_probability IS NOT NULL
                              AND fo.current_probability IS NOT NULL
                              AND fo.opening_captured_at IS NOT NULL
                              AND abs(fo.current_probability - fo.opening_probability)
                                  >= :surprise_floor
                            GROUP BY fo.market_id
                        ) verdict
                        WHERE fm.id = verdict.market_id
                          AND (fm.market_metadata -> '{opening_key}')
                              IS DISTINCT FROM verdict.ids
                          AND (
                              verdict.ids <> '[]'::jsonb
                              OR jsonb_exists(fm.market_metadata, '{opening_key}')
                          )
                    """),
                    {
                        "slices": OPENING_BOOK_SLICES,
                        "slice": opening_slice,
                        # Decimal for A4's reason: both columns are numeric(7, 6).
                        "surprise_floor": Decimal(str(MODERATE_SURPRISE_THRESHOLD)),
                        "max_spread": max_spread,
                    },
                )
                await session.commit()
                opening_markets = openings.rowcount
            except Exception as exc:
                await session.rollback()
                if not is_statement_timeout(exc):
                    raise
                retire_deferred["A10"] = None
                logger.warning("update_max_movement: A10 timed out; deferring")

            async def bounded_prepare(
                label, statement, params, deadline_s=MOVEMENT_RETIRE_BUDGET_SECONDS,
            ):
                # A prepare read still running when the retirement budget ends
                # is cancelled there and deferred, so one slow scan cannot carry
                # the run past its soft limit. The A4 read alone measured up to
                # 96 s. Its bound is set for this read only, and the previous
                # value comes back after it, so no chunk UPDATE inherits it.
                # `deadline_s`: the full recompute's read (B-5) is bounded by
                # `MOVEMENT_RECOMPUTE_DEADLINE_SECONDS` instead.
                if retire_budget_spent(label, deadline_s=deadline_s):
                    return []
                remaining_ms = max(1, int(1000 * (
                    deadline_s
                    - (_movement_run_clock() - run_started)
                )))
                previous = (await session.execute(
                    text("SELECT current_setting('statement_timeout')"),
                )).scalar_one()
                await session.execute(
                    text("SELECT set_config('statement_timeout', CAST(:ms AS text), true)"),
                    {"ms": f"{remaining_ms}ms"},
                )
                try:
                    ids = list((await session.execute(text(statement), params)).scalars().all())
                except Exception as exc:
                    if not is_statement_timeout(exc):
                        raise
                    # The read takes no lock and writes nothing, so the rollback
                    # loses nothing; it also ends the bound with the transaction.
                    await session.rollback()
                    retire_deferred[label] = None
                    return []
                await session.execute(
                    text("SELECT set_config('statement_timeout', CAST(:ms AS text), true)"),
                    {"ms": previous},
                )
                return ids

            # A4/A7 PREPARE (#10090): their snapshot LATERAL scans run here,
            # plain reads that take no row lock, so no quote row is held while
            # they run. The core re-checks the same predicate on these ids only.
            # See A4_UNOBSERVED_PREDICATE.
            # B-5: light runs skip both scans; A4 and A7 then retire nothing.
            a4_prepared_ids = [] if not heavy else await bounded_prepare(
                "A4",
                """
                    /* movement prepare: A4 */
                    SELECT fo.id
                """ + A4_UNOBSERVED_PREDICATE + """
                    ORDER BY abs(fo.probability_change_24h) DESC
                    LIMIT :batch
                """,
                {
                    "window_hours": MOVEMENT_WINDOW_HOURS,
                    "tolerance": tolerance,
                    "floor": floor,
                    "batch": UNOBSERVED_PRIOR_BATCH,
                    "scale_identical": list(SCALE_IDENTICAL_SNAPSHOT_SOURCES),
                },
            )
            a7_prepared_ids = [] if not heavy else await bounded_prepare(
                "A7",
                """
                    /* movement prepare: A7 */
                    SELECT fo.id
                """ + A7_CONTRADICTED_PREDICATE + """
                    ORDER BY abs(fo.probability_change_24h) DESC
                    LIMIT :batch
                """,
                {
                    "window_hours": MOVEMENT_WINDOW_HOURS,
                    "basis_age_hours": DATED_BASIS_MIN_AGE_HOURS,
                    "floor": floor,
                    "batch": CONTRADICTED_DIRECTION_BATCH,
                    "scale_identical": list(SCALE_IDENTICAL_SNAPSHOT_SOURCES),
                },
            )

            # A1-A7 commit in many transactions (#10090 part 2) but judge one
            # instant: the prepare reads' own, never a later one per chunk.
            retirement_asof = (await session.execute(
                text("SELECT transaction_timestamp()"),
            )).scalar_one()

            core_updated = core_cleared = 0
            # Set once a retirement commits; the cache is then owed a refresh
            # even if a later retirement fails. From A7 on (`in_tail`), the
            # bank's `finally` owns that refresh.
            movement_committed = False
            in_tail = False
            warm = None

            async def warm_committed():
                # Reported, not swallowed: a warm that never ran must be visible in
                # the task result rather than inferred from a latency graph
                # (gotcha #53 — "it returned" is not "it worked").
                nonlocal warm
                if warm is not None:
                    return
                try:
                    from app.tasks.futures_movers_warm import warm_futures_movers

                    warm = await warm_futures_movers(session)
                except Exception as exc:  # noqa: BLE001 — never fail the column update
                    logger.warning("update_max_movement: warm failed: %s", exc, exc_info=True)
                    warm = {"terminal": "failed", "completed": 0, "reason": "error"}

            async def recompute_maxima(market_ids=None, marker=""):
                # Restrict the aggregate's INPUT, not only the UPDATE target:
                # core outcome locks must not wait behind an all-market scan.
                # `marker` is a SQL comment naming the caller (B-5's chunks).
                params = {} if market_ids is None else {"market_ids": market_ids}
                outcome_scope = (
                    "" if market_ids is None else " AND fo.market_id = ANY(:market_ids)"
                )
                market_scope = (
                    "" if market_ids is None else " AND fm.id = ANY(:market_ids)"
                )
                recomputed = await session.execute(text(marker + """
                    UPDATE futures_markets fm
                    SET max_movement_24h = sub.max_mv
                    FROM (
                        SELECT fo.market_id, MAX(ABS(fo.probability_change_24h)) AS max_mv
                        FROM futures_outcomes fo
                        WHERE fo.probability_change_24h IS NOT NULL
                """ + outcome_scope + """
                        GROUP BY fo.market_id
                    ) sub
                    WHERE fm.id = sub.market_id
                      AND fm.status IN ('open', 'active')
                      AND (fm.max_movement_24h IS DISTINCT FROM sub.max_mv)
                """), params)
                emptied = await session.execute(text(marker + """
                    UPDATE futures_markets fm
                    SET max_movement_24h = NULL
                    WHERE fm.status IN ('open', 'active')
                      AND fm.max_movement_24h IS NOT NULL
                """ + market_scope + """
                      AND NOT EXISTS (
                          SELECT 1
                          FROM futures_outcomes fo
                          WHERE fo.market_id = fm.id
                            AND fo.probability_change_24h IS NOT NULL
                      )
                """), params)
                return recomputed.rowcount, emptied.rowcount

            async def retire(
                statement,
                params,
                *,
                statement_timeout_ms=None,
                defer_label=None,
            ):
                # One retirement transaction: its outcome rows and the maxima of
                # exactly the markets those rows belong to commit together, so
                # no reader sees a partial outcome/max pair. The budget is
                # transaction-local, so every transaction arms its own. Outcome
                # targets take SKIP LOCKED and never wait; the maxima's market
                # waits are bounded (MOVEMENT_CORE_LOCK_TIMEOUT_MS).
                nonlocal core_updated, core_cleared, movement_committed
                try:
                    await session.execute(
                        SET_LOCK_TIMEOUT_SQL,
                        {"ms": lock_timeout_value(MOVEMENT_CORE_LOCK_TIMEOUT_MS)},
                    )
                    await session.execute(
                        text(
                            "SELECT set_config('idle_in_transaction_session_timeout',"
                            " CAST(:ms AS text), true)"
                        ),
                        {"ms": f"{MOVEMENT_CHUNK_IDLE_TIMEOUT_MS}ms"},
                    )
                    if statement_timeout_ms is not None:
                        await session.execute(
                            text(
                                "SELECT set_config('statement_timeout',"
                                " CAST(:ms AS text), true)"
                            ),
                            {"ms": f"{max(1, int(statement_timeout_ms))}ms"},
                        )
                    retired = await session.execute(text(statement), params)
                    market_ids = sorted({
                        market_id for market_id in retired.scalars().all()
                        if market_id is not None
                    })
                    updated = cleared = 0
                    if market_ids:
                        updated, cleared = await recompute_maxima(market_ids)
                    await session.commit()
                except Exception as exc:
                    await session.rollback()
                    if defer_label is not None and is_statement_timeout(exc):
                        retire_deferred[defer_label] = None
                        logger.warning(
                            "update_max_movement: %s timed out; deferring",
                            defer_label,
                        )
                        return 0
                    # Earlier chunks are committed; the 30-minute movers payload
                    # must not keep claiming a movement they retired.
                    if movement_committed and not in_tail:
                        await warm_committed()
                    raise
                core_updated += updated
                core_cleared += cleared
                movement_committed = True
                return retired.rowcount

            async def retire_prepared(statement, params, prepared_ids, label):
                # The statement re-checks its own predicate on `:prepared_ids`,
                # so a row a writer changed since the prepare read is re-judged,
                # never retired on that read's word. See MOVEMENT_RETIRE_CHUNK.
                retired_rows = 0
                for start in range(0, len(prepared_ids), MOVEMENT_RETIRE_CHUNK):
                    if retire_budget_spent(label, len(prepared_ids) - start):
                        break
                    retired_rows += await retire(statement, {
                        **params,
                        "prepared_ids": prepared_ids[start:start + MOVEMENT_RETIRE_CHUNK],
                    })
                return retired_rows

            async def prepare(label, predicate, order, params):
                # Lock-free target read for a chunked retirement: the SAME
                # predicate, order and LIMIT the locking write re-checks. Read
                # after the previous retirement committed, so it never selects
                # a row that retirement already cleared.
                return await bounded_prepare(
                    label,
                    f"/* movement prepare: {label} */ SELECT id"
                    + predicate + order + " LIMIT :batch",
                    params,
                )

            # A. Retire deltas whose row has not been written inside the window.
            #    `last_updated` is the right stamp and `price_changed_at` is the
            #    wrong one: this asks "has any writer touched this row", not "did
            #    the price move". A price parked at 3% for a week is being polled
            #    and its ~0 delta is honest; the rows here are ones NOTHING has
            #    written, whose delta therefore predates the window by
            #    construction. (#2024 records that reading as POLLER ALIVE.)
            #
            #    Prepared, then retired in chunks (#10090 part 2): this is the
            #    100 k-row UPDATE that held quote rows for 68-93 s. See
            #    MOVEMENT_RETIRE_CHUNK.
            a_predicate = """
                        FROM futures_outcomes
                        WHERE probability_change_24h IS NOT NULL
                          AND last_updated < CAST(:retirement_asof AS timestamptz)
                              - (:window_hours * interval '1 hour')
            """
            a_order = """
                        ORDER BY abs(probability_change_24h) DESC
            """
            a_params = {
                "retirement_asof": retirement_asof,
                "window_hours": MOVEMENT_WINDOW_HOURS,
                "batch": STALE_DELTA_BATCH,
            }
            _mark("A1")
            a_prepared_ids = await prepare("A", a_predicate, a_order, a_params)
            expired_rows = await retire_prepared(
                """
                    UPDATE futures_outcomes
                    SET probability_change_24h = NULL
                    WHERE id IN (
                        SELECT id""" + a_predicate + """
                          AND id = ANY(:prepared_ids)""" + a_order + """
                        LIMIT :batch
                        FOR NO KEY UPDATE SKIP LOCKED
                    )
                    RETURNING market_id
                """,
                a_params,
                a_prepared_ids,
                "A",
            )

            _mark("A2")
            # A2. Retire deltas on GRADED outcomes, whatever their stamp says.
            #
            #     A alone cannot reach these, and the reason is the whole defect
            #     (CERT-627). A gates on `last_updated`, which — exactly as A's
            #     own comment says — means "has any writer touched this row".
            #     Grading writers touch it constantly WITHOUT polling a price:
            #     `backfill_winners` stamps `last_updated = NOW()` at ~25 sites
            #     every 6 hours, `clob_resolve` at one, and each of those writes
            #     leaves `probability_change_24h` frozen at whatever it was when
            #     the market was last live. So the deadest rows in the table are
            #     precisely the ones A can never expire, and their immunity is
            #     RE-ARMED every 6 hours. Time cannot fix a row that is being
            #     touched; only a predicate on deadness can.
            #
            #     Measured on production 2026-08-31, which is why this statement
            #     exists rather than a widening of A: of the 2,186,901 non-null
            #     deltas, **1,870,447 (85.5%) sit on graded outcomes** and
            #     134,277 of those claim a swing of >= 10 points. Simulating the
            #     post-A state, 26 of the 120 strip-eligible open markets were
            #     fully-settled ones, the first at **rank 30** ("CA-34 House
            #     winner?"), followed by a settled IndyCar champion market and a
            #     cluster of FINISHED US Open matches at ranks 49-60.
            #
            #     `resolution_source IS NOT NULL` is the predicate, NOT
            #     `is_winner`. `is_winner` IS nullable — the model and
            #     production agree on that (see
            #     `tests/test_model_nullability_matches_production.py`) — but it
            #     carries a server DEFAULT false, so an ungraded row almost
            #     always STORES False rather than NULL, and the column therefore
            #     carries next to no grading information. Measured on production
            #     2026-08-31: `count(*) FILTER (WHERE is_winner IS NULL)` =
            #     2,536 out of 3,893,126 rows, so testing for NULL would find
            #     0.07% of the ungraded population. That is why deadness is read
            #     off `resolution_source` and never off `is_winner`.
            #
            #     Clearing is safe against regrades and self-healing: if an
            #     outcome is ever re-opened, the next poll writes a fresh delta.
            #     Every reader of this column already treats NULL as "no
            #     movement" (~10 call sites incl. `daily_digest`,
            #     `push_notifications`, `precompute_interestingness`), so a
            #     settled market also stops generating big-move pushes and
            #     digest rows — the same bug on two quieter surfaces.
            #
            #     Prepared and chunked like A, for A's 100 k-row reason.
            a2_predicate = """
                        FROM futures_outcomes
                        WHERE probability_change_24h IS NOT NULL
                          AND resolution_source IS NOT NULL
            """
            a2_params = {"batch": GRADED_DELTA_BATCH}
            a2_prepared_ids = await prepare("A2", a2_predicate, a_order, a2_params)
            graded_rows = await retire_prepared(
                """
                    UPDATE futures_outcomes
                    SET probability_change_24h = NULL
                    WHERE id IN (
                        SELECT id""" + a2_predicate + """
                          AND id = ANY(:prepared_ids)""" + a_order + """
                        LIMIT :batch
                        FOR NO KEY UPDATE SKIP LOCKED
                    )
                    RETURNING market_id
                """,
                a2_params,
                a2_prepared_ids,
                "A2",
            )

            _mark("A3")
            # A3. Retire deltas that REFUTE THEMSELVES — the row's own two
            #     columns cannot both describe the same instant (#6536).
            #
            #     `probability_change_24h` is `new - previous` at write time, so
            #     `current_probability - probability_change_24h` IS the previous
            #     price, and a probability outside [0, 1] is not a price that any
            #     venue ever quoted. The row decides it alone: no snapshot join,
            #     no venue read, no ground truth.
            #
            #     WHY A AND A2 STRUCTURALLY CANNOT REACH THESE, which is the whole
            #     reason this is a third statement and not a widening. The four
            #     delta writers (`kalshi`, `polymarket` x2, `futures`) write both
            #     columns together and are honest when they do. But
            #     `current_probability` has roughly twice as many writers, and the
            #     ones that write a price and leave the delta alone —
            #     `futures_price_refresh`, both sockets,
            #     `prediction_market_matching`, `datagolf`,
            #     `tournament_price_refresh` — leave a delta describing a price
            #     that is no longer in the row. A gates on `last_updated`, and
            #     every one of those writers bumps it, so the rows are immune to A
            #     exactly as graded rows are immune (A2's case), and re-armed
            #     HOURLY rather than every six. A2 does not apply: they are open,
            #     `resolution_source IS NULL`.
            #
            #     Measured on production 2026-09-16, which is what sized the batch
            #     above: 47 rows / 36 open markets, 16 overshooting by more than
            #     5pp. The dominant writer is `refresh_stale_futures_prices`, and
            #     its own docstring says why this population is the one it hits —
            #     it exists BECAUSE the discovery polls "structurally cannot
            #     reach" already-known futures markets, so the poll that owns the
            #     delta and the refresh that owns the price never coincide.
            #
            #     WHY THE STRIP MAKES THIS WORSE THAN 47 ROWS SOUNDS: this task's
            #     own `ORDER BY abs(probability_change_24h) DESC` and
            #     `/api/futures/movers` both rank by magnitude, so the LARGER the
            #     arithmetic impossibility the more likely the row is chosen as a
            #     card's headline mover. The worst row in the whole table on
            #     2026-09-16 was on Discover page one, green, claiming an outcome
            #     sitting at 8% had risen 80 points.
            #
            #     NULL rather than a recomputed value, for the same reason A and
            #     A2 clear: at sweep time the true previous price is unknowable —
            #     recomputing it here would be fabricating one — and every reader
            #     already treats NULL as "no movement" and prints no chip.
            #
            #     NO TOLERANCE, and it is derived rather than chosen: both columns
            #     are `numeric(7, 6)` in production (verified against
            #     `information_schema`), so this is exact decimal arithmetic with
            #     no float epsilon to absorb. The 20 sub-1pp rows are the same
            #     non-simultaneity defect at a smaller magnitude, not rounding
            #     noise, and a tolerance would be a tuned constant with nothing
            #     behind it.
            #
            #     `current_probability IS NOT NULL` is required and not decorative:
            #     the column is nullable (a withdrawn leg), and `NULL - x` is NULL,
            #     which is not > 1 and not < 0 — so without it the comparison is
            #     NULL for those rows and they are silently never considered. It
            #     is stated so the predicate says what it does.
            #     THE RANK CLAIM GOES WITH IT, as it does in A4 and for the same
            #     reason. `rank_change_24h` was written by the same writer in the
            #     same statement as the delta this row's own arithmetic just
            #     refuted, so it describes the same instant that is provably not
            #     now. A5 and A6 below cannot reach these rows — they are open,
            #     ungraded and freshly stamped, which is the entire reason A3
            #     exists — so if the pair is not retired together it is not
            #     retired at all.
            #
            #     One statement in its own transaction, not prepared: its
            #     population is tens of rows, and a prepare read would add a
            #     second scan for nothing.
            a3_remaining_ms = None
            if not retire_budget_spent("A3"):
                a3_remaining_ms = max(
                    1,
                    int(1000 * (
                        MOVEMENT_RETIRE_BUDGET_SECONDS
                        - (_movement_run_clock() - run_started)
                    )),
                )
            impossible_rows = 0 if a3_remaining_ms is None else await retire(
                """
                    UPDATE futures_outcomes
                    SET probability_change_24h = NULL,
                        rank_change_24h = NULL
                    WHERE id IN (
                        SELECT id
                        FROM futures_outcomes
                        WHERE probability_change_24h IS NOT NULL
                          AND current_probability IS NOT NULL
                          AND (current_probability - probability_change_24h < 0
                               OR current_probability - probability_change_24h > 1)
                        ORDER BY abs(probability_change_24h) DESC
                        LIMIT :batch
                        FOR NO KEY UPDATE SKIP LOCKED
                    )
                    RETURNING market_id
                """,
                {"batch": IMPOSSIBLE_PRIOR_BATCH},
                statement_timeout_ms=a3_remaining_ms,
                defer_label="A3",
            )

            _mark("A4")
            # A4. Retire deltas claiming a move THE OUTCOME'S OWN SERIES CANNOT
            #     SUPPORT (#4079).
            #
            #     A3 asks whether the implied previous price is a legal
            #     probability. This asks the question A3 is standing in for: did
            #     this outcome actually travel as far as the card says it did,
            #     today. `futures_odds_snapshots` is the record of what we
            #     observed it at, so the largest rise the window can justify is
            #     `current - MIN(observed)` and the largest fall is
            #     `current - MAX(observed)`. A delta beyond that describes a
            #     journey this outcome did not take, whatever the row's stamps
            #     say.
            #
            #     🔴 AN OVERSTATEMENT TEST, AND DELIBERATELY ONE-DIRECTIONAL.
            #     It fires only when the claim EXCEEDS what was observed; a delta
            #     smaller than the true move is left alone. That asymmetry is the
            #     safety property: a delta-blind writer nudging the price further
            #     in the direction the delta already claims makes the observed
            #     range WIDER, so drift can never turn an honest caption into a
            #     swept one. The first draft of this statement tested the implied
            #     previous price for membership in the series instead, and
            #     retired a true "up 54 points today" over two points of exactly
            #     that drift — see `UNOBSERVED_PRIOR_TOLERANCE` for the specimen.
            #
            #     WHY A, A2 AND A3 ALL STRUCTURALLY MISS THESE, which is why this
            #     is a fourth statement and not a widening of any of them. A
            #     gates on `last_updated`, and the delta-blind price writers bump
            #     it hourly. A2 needs the row graded; these are open. A3 needs the
            #     implied prior to fall outside [0, 1], and the overwhelming
            #     majority of stranded deltas imply a perfectly legal price —
            #     A3's population was 47 rows for exactly this reason. The
            #     stranding mechanism is the same one `futures_price_refresh`
            #     documents at its own UPDATE ("THIS TASK IS A DELTA-BLIND PRICE
            #     WRITER, and on this population it is the dominant one"); what
            #     changes here is only the detector.
            #
            #     MEASURED on production 2026-09-19, which is what sized the batch
            #     above and what makes this worth a snapshot join. Of the 2,384
            #     reader-visible movers — open market, future `resolution_date`,
            #     `|delta| >= 0.05`, probability >= 0.05, i.e. the rows eligible to
            #     become a card's headline mover — **1,365 (57%), across 903
            #     markets, claim a move larger than anything their own series
            #     recorded in 24 hours.** At the `>= 0.02` floor this statement
            #     sweeps, 3,242 of 7,615.
            #
            #     THE SPECIMENS, read off Discover page one in one pass at 01:50Z
            #     the same morning, with the control beside them:
            #
            #       * card 37, "Kanye West performs in Russia by October 31 —
            #         Down 74 points today, now 7% chance". That outcome's whole
            #         observed day ran 0.0525 to 0.1005, so the deepest fall the
            #         series supports is 3.2 points. RETIRED.
            #       * card 6, "Flavio Bolsonaro up 45 points today". Its series
            #         over the window is flat at 0.94 — the rise it names happened
            #         before the window opened. RETIRED.
            #       * card 26, "Above 1 inch up 54 points today". Its series holds
            #         0.28 inside the window, so a 57-point rise is supported and
            #         the caption is TRUE. KEPT, and it is the control the
            #         predicate was rewritten to protect.
            #
            #     None of the three could be told apart by a freshness gate on
            #     `price_changed_at`: Kanye's stamp was one hour old and honest.
            #     The stamp was never the thing that was wrong.
            #
            #     🔴 BOTH SIDES OF THE SUBTRACTION MUST BE THE SAME QUANTITY,
            #     and that is a PRECONDITION, not a property of the arithmetic.
            #     `FuturesOddsSnapshot.probability` is one book's RAW
            #     vig-inclusive number and its column comment forbids comparing
            #     it to a blend in as many words (#1844 shipped an all-red movers
            #     row for months on exactly this subtraction). On a vigged
            #     outcome a de-vigged `current_probability` sits below every raw
            #     row it came from, so `current - MIN(observed)` understates the
            #     supportable rise and A4 would retire an HONEST caption. So the
            #     statement is SCOPED to sources whose snapshot rows are the same
            #     quantity as `current_probability`
            #     (`SCALE_IDENTICAL_SNAPSHOT_SOURCES` carries the contract and
            #     the production measurement), and an outcome carrying any
            #     foreign-scale row in the window is skipped whole. Within that
            #     scope the original argument holds: a blend lies between the min
            #     and max of its same-scale constituents, so taking the extremes
            #     across sources can only ever leave a lying delta standing.
            #
            #     A ROW WITH NO OBSERVATIONS IN THE WINDOW IS LEFT ALONE, and that
            #     is a refusal to guess rather than an oversight. "We never looked"
            #     and "we looked and it never went there" are different findings,
            #     and only the second one refutes the delta (gotcha #53). `MIN`
            #     over an empty set is NULL, so `obs.lo IS NOT NULL` is that
            #     distinction and is load-bearing, not a null-safety habit. Those
            #     rows are A's population by construction: nothing observed them,
            #     so nothing wrote them, so `last_updated` ages out and A retires
            #     them. This statement does not need to reach behind A.
            #
            #     NULL rather than a recomputed value, for the same reason A, A2
            #     and A3 clear. The series could in principle supply a true
            #     24-hour change, but making that the stored value would silently
            #     convert a per-write delta into a windowed one for the whole
            #     served book and rewrite `/api/futures/movers`' ranking input —
            #     the change `futures_price_refresh` considered and refused at its
            #     own write. Every reader already treats NULL as "no movement".
            #     THE RANK CLAIM GOES WITH IT, exactly as in A3: the same writer
            #     wrote both columns in one statement, so a delta the series
            #     refutes carries a rank change from the same unobserved instant.
            #     A5 and A6 are blind to these rows by construction — `fm.status
            #     = 'open'`, freshly stamped, ungraded — so this is the only
            #     statement that can retire the pair.
            #
            #     Its own transaction(s) now (#10090 part 2), so `now()` is
            #     pinned to the prepare read's instant, as A7's already was.
            unobserved_rows = await retire_prepared(
                """
                    UPDATE futures_outcomes
                    SET probability_change_24h = NULL,
                        rank_change_24h = NULL
                    WHERE id IN (
                        SELECT fo.id
                """ + A4_UNOBSERVED_PREDICATE.replace(
                    "now()", "CAST(:retirement_asof AS timestamptz)",
                ) + """
                          AND fo.id = ANY(:prepared_ids)
                        ORDER BY abs(fo.probability_change_24h) DESC
                        LIMIT :batch
                        FOR NO KEY UPDATE OF fo SKIP LOCKED
                    )
                    RETURNING market_id
                """,
                {
                    "retirement_asof": retirement_asof,
                    "window_hours": MOVEMENT_WINDOW_HOURS,
                    "tolerance": tolerance,
                    # MODERATE_MOVEMENT_THRESHOLD: below it no card names a mover
                    # and no chip is drawn, so a sub-2-point delta cannot reach a
                    # reader to lie to them. Bounding the statement there is what
                    # keeps a snapshot join affordable on a beat — it is a cost
                    # bound on a sweep, not a claim that smaller deltas are true.
                    # Decimal, never the float itself — see the note above.
                    "floor": floor,
                    "batch": UNOBSERVED_PRIOR_BATCH,
                    # A list, not the tuple: asyncpg binds a Python list to a
                    # Postgres array, which is what `<> ALL(...)` needs.
                    "scale_identical": list(SCALE_IDENTICAL_SNAPSHOT_SOURCES),
                },
                a4_prepared_ids,
                "A4",
            )

            _mark("A5")
            # A5. Retire the RANK claim on rows nothing has written inside the
            #     window — A's predicate, applied to A's forgotten twin.
            #
            #     WHY THIS IS A FIFTH STATEMENT AND NOT A WIDENING OF A, which
            #     is the whole finding. A gates on `probability_change_24h IS
            #     NOT NULL`, so the rows that most need this are the ones A can
            #     never select: it ALREADY retired their delta on an earlier
            #     run, and the `WHERE` that found them then excludes them now.
            #     Adding `rank_change_24h = NULL` to A's own `SET` would have
            #     been inert on every specimen that produced this ship —
            #     measured, not reasoned: of the served "New favorite" leaders,
            #     `Flávio Bolsonaro` and `Scott Jennings` both carry a NULL delta
            #     beside a live rank claim. The claim outlives the sweep, so the
            #     sweep has to be able to see a row whose only surviving claim
            #     is the rank one.
            #
            #     Self-healing exactly as A is: the next poll writes a fresh
            #     pair, and a NULL rank change is what every consumer already
            #     treats as "no change" (no arrow, no "New favorite", no +15).
            #
            #     Prepared and chunked like A (#10090 part 2); still unordered.
            a5_predicate = """
                        FROM futures_outcomes
                        WHERE rank_change_24h IS NOT NULL
                          AND rank_change_24h != 0
                          AND last_updated < CAST(:retirement_asof AS timestamptz)
                              - (:window_hours * interval '1 hour')
            """
            a5_params = {
                "retirement_asof": retirement_asof,
                "window_hours": MOVEMENT_WINDOW_HOURS,
                "batch": STALE_RANK_BATCH,
            }
            a5_prepared_ids = await prepare("A5", a5_predicate, "", a5_params)
            rank_expired_rows = await retire_prepared(
                """
                    UPDATE futures_outcomes
                    SET rank_change_24h = NULL
                    WHERE id IN (
                        SELECT id""" + a5_predicate + """
                          AND id = ANY(:prepared_ids)
                        LIMIT :batch
                        FOR NO KEY UPDATE SKIP LOCKED
                    )
                    RETURNING market_id
                """,
                a5_params,
                a5_prepared_ids,
                "A5",
            )

            _mark("A6")
            # A6. Retire the RANK claim on GRADED outcomes — A2's predicate,
            #     applied to the same forgotten twin, and immune to A5 for
            #     precisely A2's reason: `backfill_winners` re-stamps
            #     `last_updated` at ~25 sites every six hours, so the deadest
            #     boards in the table look fresh to any age test and their rank
            #     arrows are RE-ARMED twice a day. All four repaired cards in
            #     this ship's own before/after are A6's, not A5's.
            #
            #     `resolution_source IS NOT NULL`, never `is_winner` — that
            #     column carries a server DEFAULT false and holds next to no
            #     grading information (A2's comment measures it: 2,536 NULLs in
            #     3,893,126 rows). Copied deliberately so the two statements
            #     cannot drift apart on what "dead" means.
            #
            #     A settled board draws no rank badge at all
            #     (`OutcomeRow.printsRank = !isResolved`, #6325), so this is not
            #     about the badge. It is about the four surfaces that read the
            #     column without asking whether the market is over:
            #     `futures_highlights`' leader_change and top-5 churn signals,
            #     `snippet_angles`, and the two feed payload sites.
            a6_predicate = """
                        FROM futures_outcomes
                        WHERE rank_change_24h IS NOT NULL
                          AND rank_change_24h != 0
                          AND resolution_source IS NOT NULL
            """
            a6_params = {"batch": GRADED_RANK_BATCH}
            a6_prepared_ids = await prepare("A6", a6_predicate, "", a6_params)
            rank_graded_rows = await retire_prepared(
                """
                    UPDATE futures_outcomes
                    SET rank_change_24h = NULL
                    WHERE id IN (
                        SELECT id""" + a6_predicate + """
                          AND id = ANY(:prepared_ids)
                        LIMIT :batch
                        FOR NO KEY UPDATE SKIP LOCKED
                    )
                    RETURNING market_id
                """,
                a6_params,
                a6_prepared_ids,
                "A6",
            )

            _mark("A7")
            # A7. Retire deltas whose DIRECTION a dated comparison contradicts
            #     (#4079). A4's sibling, lettered after A5/A6 to keep the list
            #     monotonic; it is a DELTA statement and runs before B like
            #     every other one.
            #
            #     🔴 WHAT A4 CANNOT SEE, WHICH IS THE WHOLE REASON THIS EXISTS.
            #     A4 is an OVERSTATEMENT test: it asks whether the claimed move
            #     is bigger than the window's extrema can justify. It never asks
            #     whether the claim is a dated comparison at all, and a claim
            #     can sit comfortably inside the extrema while pointing the
            #     wrong way. Codex's counterexample, 0735Z: 23 h ago 0.40, 1 h
            #     ago 0.60, now 0.50. The stored per-write delta is -0.10, which
            #     is within [lo, hi] and which A4 therefore KEEPS — while the
            #     dated change over the day is +0.10. The card reads "down 10
            #     points today" about an outcome that rose ten.
            #
            #     MEASURED on production 2026-09-19 07:45-07:47Z, over A4's own
            #     scope: of 2,794 rows, **172 carry a delta whose sign a dated
            #     comparison materially contradicts, 149 of them against a basis
            #     at least twelve hours old — and A4 keeps 143 of those 149
            #     (96%).** The two statements are very nearly disjoint
            #     populations, which is why this is a seventh statement and not
            #     a widening of A4. A4 fires on 92 rows in the same scope.
            #
            #     THE READER'S VERSION, off the served feed the same minute —
            #     4 of the 49 movement chips on `/api/feed?limit=100`:
            #
            #       * "S&P 500 (SPY) closes above $745 on September 21?" — the
            #         chip says DOWN 7.5 points. The outcome was observed at
            #         0.49 eighteen and a half hours ago and is at 0.895 now: it
            #         rose forty points. Its neighbour `$735` is the same story.
            #       * "CMA Music Video of the Year 2026 / Choosin' Texas" — DOWN
            #         10 points, against 0.570 -> 0.635 over 23.5 h.
            #       * "UFC Flyweight champion / Alexandre Pantoja" — DOWN 3.5
            #         against a 2-point rise.
            #
            #     AND THE CONTROL IS ITS OWN SIBLING, which is what makes this
            #     testable rather than plausible: `$740`, in the SAME market,
            #     written by the same poll against a basis of the same age,
            #     claims +39.5 and rose +39.5. A7 leaves it alone. Any predicate
            #     that takes `$740` with `$745` is indiscriminate, not working.
            #
            #     THE BASIS IS THE OLDEST OBSERVATION IN THE WINDOW, which is
            #     also the one nearest the window's far edge, and it must be at
            #     least `DATED_BASIS_MIN_AGE_HOURS` old — see that constant for
            #     why a fresh basis is a refusal rather than a pass.
            #
            #     🔴 `sources = 1`, AND IT COSTS NOTHING TODAY. A4 subtracts a
            #     blend from the EXTREMA of its constituents, and argues that a
            #     blend lies between them; A7 subtracts a blend from ONE
            #     constituent's row, and that argument is not available to it. A
            #     systematic offset between two same-scale sources could
            #     manufacture a sign. So A7 additionally refuses any outcome
            #     observed from more than one bookmaker in the window. MEASURED:
            #     all 2,794 rows in scope are single-source today, so the guard
            #     retires the same 143 rows with it as without it — it is a
            #     structural fail-closed for the day a multi-source outcome
            #     appears, bought for zero coverage. `SCALE_IDENTICAL_SNAPSHOT_SOURCES`
            #     still applies on top of it, for A4's reason.
            #
            #     NO SEPARATE TOLERANCE, unlike A4. A4 pads by one point to
            #     absorb blend-vs-constituent drift; `sources = 1` removes that
            #     term outright, and the materiality bar below is the full card
            #     floor — twice A4's pad — so the dated move must clear the same
            #     threshold that decides whether a chip is drawn at all.
            #
            #     ONE-DIRECTIONAL IN A4'S SENSE. It fires only on a CONTRADICTED
            #     direction, never on a magnitude disagreement: a claim that
            #     understates a move it got the sign of is left standing, and a
            #     delta-blind writer nudging the price further the way the claim
            #     already points can only move the dated change further onto the
            #     claim's own side. Drift cannot turn an honest caption into a
            #     swept one.
            #
            #     NULL rather than the dated change itself, for A4's reason
            #     exactly: storing the windowed number would silently convert a
            #     per-write column into a windowed one for the whole served book
            #     and rewrite `/api/futures/movers`' ranking input. Every reader
            #     already treats NULL as "no movement", so the card loses a
            #     wrong word rather than gaining a new kind of number — the
            #     honest-unavailable claim, in the vocabulary that already ships.
            #
            #     COST, EXPLAIN ANALYZE of this selection on production
            #     2026-09-19 07:51Z, quoted as the RANGE two consecutive runs
            #     actually gave rather than the friendlier of them: **0.77 s and
            #     1.16 s** at this limit, against A4's 1.77 s over the same
            #     rows. Comparable because the added aggregates ride A4's
            #     existing scan of `futures_odds_snapshots` rather than opening
            #     a second one; the run's total stays far inside the 120 s
            #     `soft_time_limit`.
            # A1-A6 have committed chunk by chunk, each with its own markets'
            # maxima. A7, the full recompute and dated-bank work follow without
            # holding outcome quote locks. A cleared claim stays silent
            # even while its old bank remains: the reader gates on NULL
            # before it reads metadata, including the DataGolf arm.
            banked_markets = unbanked_markets = 0
            banked_dg_markets = unbanked_dg_markets = 0
            bank_committed = False
            bank_failed_unexpectedly = False
            in_tail = True
            try:
                # A7 is last in the original sweep order, chunked over its
                # prepared ids like A4.
                contradicted_rows = await retire_prepared(
                    """
                        UPDATE futures_outcomes
                        SET probability_change_24h = NULL
                        WHERE id IN (
                            SELECT fo.id
                    """ + A7_CONTRADICTED_PREDICATE.replace(
                        "now()", "CAST(:retirement_asof AS timestamptz)",
                    ) + """
                              AND fo.id = ANY(:prepared_ids)
                            ORDER BY abs(fo.probability_change_24h) DESC
                            LIMIT :batch
                            FOR NO KEY UPDATE OF fo SKIP LOCKED
                        )
                        RETURNING market_id
                    """,
                    {
                        "retirement_asof": retirement_asof,
                        "window_hours": MOVEMENT_WINDOW_HOURS,
                        "basis_age_hours": DATED_BASIS_MIN_AGE_HOURS,
                        # Decimal, never the float — A4's note above explains why a
                        # `float` here makes a delta sitting exactly on the floor
                        # fail its own floor test.
                        "floor": floor,
                        "batch": CONTRADICTED_DIRECTION_BATCH,
                        "scale_identical": list(SCALE_IDENTICAL_SNAPSHOT_SOURCES),
                    },
                    a7_prepared_ids,
                    "A7",
                )

                # Preserve the original full B/C maintenance for markets whose
                # prices changed independently of retirement — on the heavy run
                # only (B-5), and in chunks. One lock-free read lists the markets
                # whose maximum B would change or C would clear; each chunk of
                # `MOVEMENT_RETIRE_CHUNK` of them then runs the targeted B/C
                # (the same statements, input restricted to the chunk) in its
                # own transaction under the same 500 ms wait bound, so the value
                # written is computed when it is written. A chunk that hits the
                # bound rolls back alone and waits for the next heavy run; before
                # B-5 one blocked market row (2 of 9 runs on 2026-11-06) threw
                # away the whole recompute.
                updated, cleared_markets = core_updated, core_cleared
                recompute_lock_skipped = 0
                recompute_ids = [] if not heavy else await bounded_prepare(
                    "RECOMPUTE",
                    """
                        /* movement prepare: RECOMPUTE */
                        SELECT fm.id
                        FROM (
                            SELECT fo.market_id,
                                   MAX(ABS(fo.probability_change_24h)) AS max_mv
                            FROM futures_outcomes fo
                            WHERE fo.probability_change_24h IS NOT NULL
                            GROUP BY fo.market_id
                        ) sub
                        JOIN futures_markets fm ON fm.id = sub.market_id
                        WHERE fm.status IN ('open', 'active')
                          AND fm.max_movement_24h IS DISTINCT FROM sub.max_mv
                        UNION
                        SELECT fm.id
                        FROM futures_markets fm
                        WHERE fm.status IN ('open', 'active')
                          AND fm.max_movement_24h IS NOT NULL
                          AND NOT EXISTS (
                              SELECT 1
                              FROM futures_outcomes fo
                              WHERE fo.market_id = fm.id
                                AND fo.probability_change_24h IS NOT NULL
                          )
                        ORDER BY 1
                    """,
                    {},
                    deadline_s=MOVEMENT_RECOMPUTE_DEADLINE_SECONDS,
                )
                # The read took no lock, and its statement_timeout is already
                # restored, so the first chunk's transaction may simply carry on.
                for start in range(0, len(recompute_ids), MOVEMENT_RETIRE_CHUNK):
                    if retire_budget_spent(
                        "RECOMPUTE", len(recompute_ids) - start,
                        deadline_s=MOVEMENT_RECOMPUTE_DEADLINE_SECONDS,
                    ):
                        break
                    chunk = recompute_ids[start:start + MOVEMENT_RETIRE_CHUNK]
                    try:
                        await session.execute(
                            SET_LOCK_TIMEOUT_SQL,
                            {"ms": lock_timeout_value(MOVEMENT_CORE_LOCK_TIMEOUT_MS)},
                        )
                        chunk_updated, chunk_cleared = await recompute_maxima(
                            chunk, marker="/* movement recompute */ ",
                        )
                        await session.commit()
                    except Exception as exc:
                        await session.rollback()
                        if not is_lock_timeout(exc):
                            raise
                        recompute_lock_skipped += len(chunk)
                        continue
                    updated += chunk_updated
                    cleared_markets += chunk_cleared

                # A8's carrier key, shared by A8-DG / A9-DG below.
                bank_key = DATED_BASIS_METADATA_KEY

                dg_mark_key = DATED_BASIS_ELIGIBILITY_METADATA_KEY

                bank_remaining_ms = int(1000 * (
                    MOVEMENT_BANK_DEADLINE_SECONDS
                    - (_movement_run_clock() - run_started)
                ))
                if bank_remaining_ms <= 0:
                    retire_deferred["A8"] = None
                else:
                    try:
                        await session.execute(
                            SET_LOCK_TIMEOUT_SQL,
                            {"ms": lock_timeout_value(MOVEMENT_CORE_LOCK_TIMEOUT_MS)},
                        )
                        await session.execute(
                            text(
                                "SELECT set_config('idle_in_transaction_session_timeout',"
                                " CAST(:ms AS text), true)"
                            ),
                            {"ms": f"{MOVEMENT_CHUNK_IDLE_TIMEOUT_MS}ms"},
                        )
                        await session.execute(
                            text(
                                "SELECT set_config('statement_timeout',"
                                " CAST(:ms AS text), true)"
                            ),
                            {"ms": f"{max(1_000, bank_remaining_ms)}ms"},
                        )

                        _mark("A8-DG")
                        # A8-DG. THE DATAGOLF BANK (#10248, D3).
                        #
                        #     DataGolf polls every 90 s in play and hourly before it, and
                        #     stores the shared per-write delta (D1), so an unchanged poll
                        #     stores 0 and almost no poll moves 2 points. A8's floor would
                        #     leave a golf board unbanked overnight and flickering in play.
                        #     So DataGolf markets get their own arm, with no per-write
                        #     floor: every priced leg that has a previous price (a non-NULL
                        #     delta, 0 allowed) is in scope.
                        #
                        #     The evidence bar is A8's, unchanged: the oldest in-window
                        #     priced observation, one source, same scale, at least
                        #     `DATED_BASIS_MIN_AGE_HOURS` old. Nothing else is an anchor —
                        #     not `opening_probability`, not a pre-window snapshot whose
                        #     `valid_until` reaches into the window, not another market's
                        #     cell. The cell key is the outcome id, and an outcome belongs
                        #     to one `datagolf:{tour}:{event}:{market_type}` market, so
                        #     winner, top-N, make-cut and each tour never share an anchor.
                        #
                        #     The bank carries a sibling mark, written and removed with it.
                        #     The reader lifts its zero-delta refusal only for a marked
                        #     bank (`dated_basis_admits_zero`), because only this arm banks
                        #     legs whose last poll did not move. A payload replaces the old
                        #     one; an empty payload removes both keys.
                        banked_dg = await session.execute(
                            text(f"""
                                UPDATE futures_markets fm
                                SET market_metadata =
                                        CASE WHEN bank.payload = '{{}}'::jsonb
                                             THEN fm.market_metadata
                                                  - CAST('{bank_key}' AS text)
                                                  - CAST('{dg_mark_key}' AS text)
                                             -- Not `coalesce`: a JSON `null` is not SQL
                                             -- NULL, and `'null' || {{...}}` builds an
                                             -- array (A10's note).
                                             ELSE (CASE WHEN jsonb_typeof(fm.market_metadata)
                                                             = 'object'
                                                        THEN fm.market_metadata
                                                        ELSE '{{}}'::jsonb END)
                                                  || jsonb_build_object(
                                                         '{bank_key}', bank.payload,
                                                         '{dg_mark_key}', CAST(:dg_mark AS text)
                                                     )
                                        END
                                FROM (
                                    SELECT q.market_id,
                                           coalesce(
                                               jsonb_object_agg(
                                                   q.outcome_id::text,
                                                   jsonb_build_array(
                                                       round(q.basis, 6),
                                                       to_char(
                                                           q.basis_at AT TIME ZONE 'UTC',
                                                           'YYYY-MM-DD"T"HH24:MI:SS"Z"'
                                                       )
                                                   )
                                               ) FILTER (WHERE q.qualifies),
                                               '{{}}'::jsonb
                                           ) AS payload
                                    FROM (
                                        SELECT fo.market_id,
                                               fo.id AS outcome_id,
                                               obs.basis::numeric AS basis,
                                               obs.basis_at AS basis_at,
                                               coalesce(
                                                   obs.basis IS NOT NULL
                                                   AND obs.foreign_scale IS FALSE
                                                   AND obs.sources = 1
                                                   AND obs.basis_at
                                                       <= now()
                                                          - (:basis_age_hours * interval '1 hour'),
                                                   false
                                               ) AS qualifies
                                        FROM futures_outcomes fo
                                        JOIN futures_markets m ON m.id = fo.market_id
                                        CROSS JOIN LATERAL (
                                            SELECT (array_agg(
                                                        s.probability ORDER BY s.captured_at
                                                    ) FILTER (WHERE {priced}))[1] AS basis,
                                                   min(s.captured_at)
                                                       FILTER (WHERE {priced}) AS basis_at,
                                                   count(DISTINCT s.bookmaker) AS sources,
                                                   bool_or(
                                                       s.bookmaker <> ALL(:scale_identical)
                                                   ) AS foreign_scale
                                            FROM futures_odds_snapshots s
                                            WHERE s.outcome_id = fo.id
                                              -- The bank lead: the basis must outlive the
                                              -- next sweep (`DATED_BASIS_BANK_LEAD_MINUTES`).
                                              AND s.captured_at
                                                  > now() - (:window_hours * interval '1 hour')
                                                        + (:bank_lead_minutes * interval '1 minute')
                                        ) obs
                                        WHERE fo.probability_change_24h IS NOT NULL
                                          AND fo.current_probability IS NOT NULL
                                          AND m.status = 'open'
                                          AND m.source = 'datagolf'
                                    ) q
                                    GROUP BY q.market_id
                                    ORDER BY q.market_id
                                    LIMIT :batch
                                ) bank
                                WHERE fm.id = bank.market_id
                                  AND CASE WHEN bank.payload = '{{}}'::jsonb
                                           THEN coalesce(
                                                    jsonb_exists(fm.market_metadata, '{bank_key}')
                                                    OR jsonb_exists(fm.market_metadata, '{dg_mark_key}'),
                                                    false
                                                )
                                           ELSE (fm.market_metadata -> '{bank_key}')
                                                    IS DISTINCT FROM bank.payload
                                                OR (fm.market_metadata ->> '{dg_mark_key}')
                                                    IS DISTINCT FROM CAST(:dg_mark AS text)
                                      END
                            """),
                            {
                                "window_hours": MOVEMENT_WINDOW_HOURS,
                                "basis_age_hours": DATED_BASIS_MIN_AGE_HOURS,
                                "batch": DATED_BASIS_BANK_BATCH,
                                "scale_identical": list(SCALE_IDENTICAL_SNAPSHOT_SOURCES),
                                "max_spread": max_spread,
                                "dg_mark": DATED_BASIS_PRICED_LEG,
                                "bank_lead_minutes": DATED_BASIS_BANK_LEAD_MINUTES,
                            },
                        )

                        _mark("A9-DG")
                        # A9-DG. A DataGolf market that has left A8-DG's scope (closed, or
                        #     no priced leg with a previous price) loses its bank and mark.
                        #     A9's job for the arm A9 no longer covers.
                        #
                        #     BOTH DataGolf arms run BEFORE A8 and A9, and their exclusions
                        #     below are what keep this bank: run first, a shared statement
                        #     without its `source` exclusion would overwrite (A8) or delete
                        #     (A9) it in the same pass.
                        unbanked_dg = await session.execute(
                            text(f"""
                                UPDATE futures_markets fm
                                SET market_metadata = fm.market_metadata
                                                      - CAST('{bank_key}' AS text)
                                                      - CAST('{dg_mark_key}' AS text)
                                WHERE fm.source = 'datagolf'
                                  AND (
                                      jsonb_exists(fm.market_metadata, '{bank_key}')
                                      OR jsonb_exists(fm.market_metadata, '{dg_mark_key}')
                                  )
                                  AND (
                                      fm.status IS DISTINCT FROM 'open'
                                      OR NOT EXISTS (
                                          SELECT 1
                                          FROM futures_outcomes fo
                                          WHERE fo.market_id = fm.id
                                            AND fo.probability_change_24h IS NOT NULL
                                            AND fo.current_probability IS NOT NULL
                                      )
                                  )
                            """),
                        )

                        _mark("A8")
                        # A8. PUBLISH THE DATED EVIDENCE A "TODAY" CLAIM NEEDS.
                        #
                        #     Every statement above this one DELETES, except #10248's
                        #     DataGolf arms, which publish this same bank for DataGolf
                        #     markets only. A4 deletes a delta
                        #     that claims to have travelled further than the window saw; A7
                        #     deletes one that claims to have travelled the wrong way. What
                        #     neither can do — what no amount of deleting can do — is make
                        #     the AMOUNT right, and the amount is what the card prints.
                        #
                        #     MEASURED on production 2026-09-19 09:2xZ, over exactly the
                        #     rows that make the claim (open market, non-null delta at or
                        #     above the card floor), n = 2,445:
                        #
                        #       * 1,932 (79%) have a dated basis that qualifies at all;
                        #       *   927 (38% of all) carry an amount a dated comparison
                        #         AGREES with to within a point — the honest ones, and the
                        #         control this statement must not disturb;
                        #       *   797 (33%) carry the right SIGN and an amount that is
                        #         wrong by a point or more. 260 of those name a move the
                        #         dated comparison puts BELOW the card floor: the card says
                        #         "down 2.5 points today" about a day that moved 1.35. A4
                        #         keeps them (they sit inside the extrema) and A7 keeps them
                        #         (the sign is right). They are the residual, and they are
                        #         the largest wrong class left;
                        #       *   513 (21%) have NO qualifying basis. Nothing can date
                        #         their claim, so nothing may.
                        #
                        #     THE THREE PHONE SPECIMENS, and what each one is:
                        #       * `The Game Awards: Game of the Year` / Phantom Blade Zero
                        #         (outcome 216388327) — per-write delta -2.50 points, dated
                        #         move -1.35 over 19.3 h. Same sign, wrong amount, and the
                        #         truth is under the floor. This is the class above.
                        #       * `US bank failure by December 31, 2026?` (221539112) — a
                        #         real, well-evidenced -9.0 point dated move whose per-write
                        #         delta is NULL. Silent today and silent after this: the
                        #         bank does not SELECT what a card talks about, which would
                        #         be a new ranking policy. It only decides what may be said
                        #         about what was already selected.
                        #       * `Meta announces a training pause by October 31?`
                        #         (229745131) — one observation in the whole window, twenty
                        #         hours stale. The missing-evidence class, and the reason
                        #         the reader's upper age bound exists.
                        #
                        #     WHAT IS BANKED IS AN OBSERVATION, NEVER AN ANSWER: the oldest
                        #     price we actually saw inside the window, and the instant we
                        #     saw it. The subtraction happens at serve time against the
                        #     price the card is already holding. That is not a stylistic
                        #     choice — it is the only shape that survives a WRITE BETWEEN
                        #     SWEEPS. Bank a computed change and a poll landing thirty
                        #     seconds later makes it a lie for ten minutes; bank the basis
                        #     and the same poll simply makes the card's own subtraction come
                        #     out at the new, correct dated number.
                        #
                        #     THE QUALIFYING PREDICATE IS A7'S, VERBATIM AND FOR A7'S
                        #     REASONS — same window, same `sources = 1`, same
                        #     `SCALE_IDENTICAL_SNAPSHOT_SOURCES` guard, same minimum basis
                        #     age. Deliberately the same: a basis good enough to REFUTE a
                        #     claim and a basis good enough to STATE one are the same
                        #     evidentiary bar, and two bars here would be two answers to
                        #     "what did this cost yesterday". ONE addition, and only in the
                        #     stating direction: the basis must have been a price, not a
                        #     last trade across an empty book — see the #8594 note below.
                        #
                        #     🔴 IT DOES NOT TOUCH `probability_change_24h`, AND THAT IS THE
                        #     POINT. The column keeps its per-write meaning and every
                        #     reader it has — B and C below, `/api/futures/movers`' ranking,
                        #     and `compute_futures_highlight`'s choice of which outcome a
                        #     card names. Writing the windowed number into it would silently
                        #     convert a per-write column into a windowed one for the whole
                        #     served book, which A4 and A7 both refused for the same reason.
                        #     The bank is a differently-named value answering a different
                        #     question, so no existing reader is reinterpreted.
                        #
                        #     The key is interpolated rather than bound: it is a module
                        #     constant, and `jsonb_build_object` is `VARIADIC "any"`, which
                        #     asyncpg cannot infer a bare parameter's type for. The constant
                        #     and the reader's constant are held equal by a guard test.
                        #
                        #     `IS DISTINCT FROM` is not an optimisation. A basis changes
                        #     only when an observation ages out of the window — roughly
                        #     seven times a day per outcome at the current poll cadence —
                        #     while this task runs every ten minutes, so without it 144 runs
                        #     a day would rewrite 1,495 JSONB cells apiece for no change.
                        #
                        #     🔴 THE BASIS MUST HAVE BEEN A PRICE (#8594). This is the one
                        #     place A8's bar is STRICTER than A7's, and deliberately so: A7
                        #     only ever deletes, so a junk observation can cost it a
                        #     retirement at worst, while A8 hands its basis to a card that
                        #     prints `current - basis` beside the word "today". Specimen,
                        #     2026-09-25 09:47Z: Discover page one said "John Thune down 66
                        #     points today". Every Thune snapshot for a day was 0.84 on an
                        #     11c/88c book — a stale last trade stored as the price (gotcha
                        #     #19's wide-spread fallback) — and when the book tightened to
                        #     14c/22c the stored price became 0.18. Nothing traded down 66
                        #     points; a last trade stopped being mistaken for a quote.
                        #     Second specimen: Polymarket 112926 (outcome 231225166), basis
                        #     0.74 on a 58c/88c book, "-57".
                        #
                        #     So the basis is the oldest in-window observation whose book
                        #     was inside the empty-book rail (`FEED_PHANTOM_MIN_SPREAD`, the
                        #     same rail `price_evidence._book_supports` prices with), and an
                        #     outcome with none banks nothing — the reader's existing
                        #     honest-unavailable path. A row with NO book at all (both
                        #     sides NULL: datagolf, sportsbooks) is still a basis, because
                        #     its source never publishes one and its price is its price. A
                        #     ONE-sided book is refused: the source recorded a book and it
                        #     was empty on a side, which is the wide-book case at its limit
                        #     (2,302 of 22,188 Polymarket snapshots in the hour measured,
                        #     2026-09-25 10:50Z). `sources` and `foreign_scale` still read
                        #     every observation — a second source anywhere in the window
                        #     still disqualifies, whatever its book looked like.
                        #
                        #     🔴 AND A MARKET WHOSE EVERY OUTCOME IS REFUSED LOSES ITS BANK.
                        #     A8 used to emit a row only for markets with at least one
                        #     qualifying outcome, and A9 clears only markets with no claim
                        #     at all — so a market still making a claim, whose outcomes had
                        #     all stopped qualifying, kept its OLD cell until the reader's
                        #     age bound retired it, up to a day later. Market 112926 was
                        #     exactly that on 2026-09-25: a one-outcome bank holding the
                        #     0.74 junk basis, which a refusal written only into the WHERE
                        #     would have left serving. So every in-scope market gets a row,
                        #     the evidentiary bar moves onto the aggregate as `qualifies`,
                        #     and an empty payload removes the key rather than writing an
                        #     empty cell. `dated_basis_banked` counts those removals too:
                        #     it is markets WRITTEN.
                        banked = await session.execute(
                            text(f"""
                                UPDATE futures_markets fm
                                SET market_metadata =
                                        CASE WHEN bank.payload = '{{}}'::jsonb
                                             THEN fm.market_metadata
                                                  - CAST('{bank_key}' AS text)
                                             ELSE coalesce(fm.market_metadata, '{{}}'::jsonb)
                                                  || jsonb_build_object('{bank_key}', bank.payload)
                                        END
                                FROM (
                                    SELECT q.market_id,
                                           coalesce(
                                               jsonb_object_agg(
                                                   q.outcome_id::text,
                                                   jsonb_build_array(
                                                       round(q.basis, 6),
                                                       to_char(
                                                           q.basis_at AT TIME ZONE 'UTC',
                                                           'YYYY-MM-DD"T"HH24:MI:SS"Z"'
                                                       )
                                                   )
                                               ) FILTER (WHERE q.qualifies),
                                               '{{}}'::jsonb
                                           ) AS payload
                                    FROM (
                                        SELECT fo.market_id,
                                               fo.id AS outcome_id,
                                               fo.probability_change_24h AS delta,
                                               obs.basis::numeric AS basis,
                                               obs.basis_at AS basis_at,
                                               coalesce(
                                                   obs.basis IS NOT NULL
                                                   -- `IS FALSE` for A4's reason: NULL and
                                                   -- TRUE must both fail, so the fail-
                                                   -- closed intent is readable.
                                                   AND obs.foreign_scale IS FALSE
                                                   AND obs.sources = 1
                                                   AND obs.basis_at
                                                       <= now()
                                                          - (:basis_age_hours * interval '1 hour'),
                                                   false
                                               ) AS qualifies
                                        FROM futures_outcomes fo
                                        JOIN futures_markets m ON m.id = fo.market_id
                                        CROSS JOIN LATERAL (
                                            SELECT (array_agg(
                                                        s.probability ORDER BY s.captured_at
                                                    ) FILTER (WHERE {priced}))[1] AS basis,
                                                   min(s.captured_at)
                                                       FILTER (WHERE {priced}) AS basis_at,
                                                   count(DISTINCT s.bookmaker) AS sources,
                                                   bool_or(
                                                       s.bookmaker <> ALL(:scale_identical)
                                                   ) AS foreign_scale
                                            FROM futures_odds_snapshots s
                                            WHERE s.outcome_id = fo.id
                                              AND s.captured_at
                                                  > now() - (:window_hours * interval '1 hour')
                                        ) obs
                                        WHERE fo.probability_change_24h IS NOT NULL
                                          AND fo.current_probability IS NOT NULL
                                          AND abs(fo.probability_change_24h) >= :floor
                                          AND m.status = 'open'
                                          -- #10248 D3: DataGolf markets are banked by A8-DG
                                          -- below. Without this, this arm would overwrite
                                          -- their bank with only the legs at the floor.
                                          -- `IS DISTINCT FROM` keeps a NULL source in scope.
                                          AND m.source IS DISTINCT FROM 'datagolf'
                                    ) q
                                    GROUP BY q.market_id
                                    ORDER BY max(abs(q.delta)) DESC
                                    LIMIT :batch
                                ) bank
                                WHERE fm.id = bank.market_id
                                  AND (fm.market_metadata -> '{bank_key}')
                                      IS DISTINCT FROM bank.payload
                                  -- An empty payload only ever REMOVES a bank (the CASE
                                  -- never writes an empty cell). Without this, every
                                  -- in-scope market with nothing to bank and no bank to
                                  -- remove would be rewritten, unchanged, every run.
                                  AND (
                                      bank.payload <> '{{}}'::jsonb
                                      OR jsonb_exists(fm.market_metadata, '{bank_key}')
                                  )
                            """),
                            {
                                "window_hours": MOVEMENT_WINDOW_HOURS,
                                "basis_age_hours": DATED_BASIS_MIN_AGE_HOURS,
                                # Decimal, never the float — A4's note above explains why.
                                "floor": floor,
                                "batch": DATED_BASIS_BANK_BATCH,
                                "scale_identical": list(SCALE_IDENTICAL_SNAPSHOT_SOURCES),
                                # Decimal for the floor's reason: both book columns are
                                # `numeric(5, 4)` and a float 0.20 is not 0.20 there.
                                "max_spread": max_spread,
                            },
                        )

                        await session.commit()
                        bank_committed = True
                        banked_dg_markets = banked_dg.rowcount
                        unbanked_dg_markets = unbanked_dg.rowcount
                        banked_markets = banked.rowcount
                        _mark("A8-done")
                    except Exception as exc:
                        await session.rollback()
                        if not (is_statement_timeout(exc) or is_lock_timeout(exc)):
                            bank_failed_unexpectedly = True
                            raise
                        retire_deferred["A8"] = None
                        logger.warning(
                            "update_max_movement: dated-basis bank deferred (%s)",
                            type(exc).__name__,
                        )

                _mark("A9")
                # A9. A market that has left claim scope loses its bank (#14183 row 1).
                #
                #     Isolated after A8 commits, walking primary keys forward in
                #     bounded pages (`MOVEMENT_UNBANK_PAGE_SIZE`, non-blocking
                #     `FOR NO KEY UPDATE OF fm_cand SKIP LOCKED`) from a saved
                #     Redis cursor (`MOVEMENT_UNBANK_CURSOR_KEY`), committing each
                #     page in its own short transaction so progress can NEVER roll
                #     back on `statement_timeout`, stopping cleanly before the
                #     105 s tail deadline, wrapping at end-of-table, and logging
                #     one summary line per run.
                unbank_remaining_ms = int(1000 * (
                    MOVEMENT_TAIL_DEADLINE_SECONDS
                    - (_movement_run_clock() - run_started)
                ))
                if unbank_remaining_ms <= 0:
                    retire_deferred["A9"] = None
                else:
                    start_cursor = _load_unbank_cursor()
                    unbank_cursor = start_cursor
                    had_cursor = start_cursor > 0
                    unbank_pages = 0
                    unbank_ids_walked = 0
                    unbank_wrapped = False
                    retried_from_zero = False
                    a9_deferred = False
                    while unbank_pages < MOVEMENT_UNBANK_MAX_PAGES:
                        remaining_batch = MOVEMENT_UNBANK_BATCH - unbanked_markets
                        if remaining_batch <= 0:
                            break
                        initial_remaining_ms = int(1000 * (
                            MOVEMENT_TAIL_DEADLINE_SECONDS
                            - (_movement_run_clock() - run_started)
                        ))
                        if (
                            unbank_pages > 0
                            and initial_remaining_ms < MOVEMENT_UNBANK_MIN_PAGE_MS
                        ):
                            break
                        base_page_size = min(MOVEMENT_UNBANK_PAGE_SIZE, remaining_batch)
                        page_ladder = [base_page_size] + [
                            sz
                            for sz in MOVEMENT_UNBANK_FALLBACK_PAGE_SIZES
                            if sz < base_page_size
                        ]
                        page_done = False
                        ran_page_size = base_page_size
                        page_count = 0
                        page_max_id = unbank_cursor
                        page_unbanked = 0
                        for attempt_idx, page_size in enumerate(page_ladder):
                            page_remaining_ms = (
                                initial_remaining_ms
                                if attempt_idx == 0
                                else int(1000 * (
                                    MOVEMENT_TAIL_DEADLINE_SECONDS
                                    - (_movement_run_clock() - run_started)
                                ))
                            )
                            if attempt_idx > 0 and page_remaining_ms < 1_000:
                                retire_deferred["A9"] = None
                                a9_deferred = True
                                logger.warning(
                                    "update_max_movement: A9 unbank deferred (budget_exhausted)"
                                    " after pages=%d cursor=%d",
                                    unbank_pages,
                                    unbank_cursor,
                                )
                                break
                            try:
                                await session.execute(
                                    SET_LOCK_TIMEOUT_SQL,
                                    {"ms": lock_timeout_value(MOVEMENT_CORE_LOCK_TIMEOUT_MS)},
                                )
                                await session.execute(
                                    text(
                                        "SELECT set_config('idle_in_transaction_session_timeout',"
                                        " CAST(:ms AS text), true)"
                                    ),
                                    {"ms": f"{MOVEMENT_CHUNK_IDLE_TIMEOUT_MS}ms"},
                                )
                                await session.execute(
                                    text(
                                        "SELECT set_config('statement_timeout',"
                                        " CAST(:ms AS text), true)"
                                    ),
                                    {
                                        "ms": (
                                            f"{max(1_000, min(MOVEMENT_UNBANK_PAGE_TIMEOUT_MS, page_remaining_ms))}ms"
                                        )
                                    },
                                )
                                page_result = await session.execute(
                                    text(f"""
                                        WITH page AS (
                                            SELECT id
                                            FROM futures_markets
                                            WHERE id > :unbank_cursor
                                            ORDER BY id ASC
                                            LIMIT :unbank_page_size
                                        ),
                                        unbanked AS (
                                            UPDATE futures_markets fm
                                            SET market_metadata =
                                                    fm.market_metadata - CAST('{bank_key}' AS text)
                                            WHERE fm.id IN (
                                                SELECT fm_cand.id
                                                FROM futures_markets fm_cand
                                                JOIN page ON page.id = fm_cand.id
                                                WHERE jsonb_exists(fm_cand.market_metadata, '{bank_key}')
                                                  -- #10248 D3: A9-DG owns DataGolf banks.
                                                  AND fm_cand.source IS DISTINCT FROM 'datagolf'
                                                  AND NOT EXISTS (
                                                      SELECT 1
                                                      FROM futures_outcomes fo
                                                      WHERE fo.market_id = fm_cand.id
                                                        AND fo.probability_change_24h IS NOT NULL
                                                        AND abs(fo.probability_change_24h) >= :floor
                                                  )
                                                LIMIT :unbank_batch
                                                FOR NO KEY UPDATE OF fm_cand SKIP LOCKED
                                            )
                                            RETURNING fm.id
                                        )
                                        SELECT v
                                        FROM (
                                            VALUES
                                                (1, (SELECT count(*)::bigint FROM page)),
                                                (2, COALESCE((SELECT max(id)::bigint FROM page), 0)),
                                                (3, (SELECT count(*)::bigint FROM unbanked))
                                        ) AS stats(ord, v)
                                        ORDER BY ord
                                    """),
                                    {
                                        "floor": floor,
                                        "unbank_cursor": unbank_cursor,
                                        "unbank_page_size": page_size,
                                        "unbank_batch": page_size,
                                    },
                                )
                                await session.commit()
                                page_count, page_max_id, page_unbanked = (
                                    int(v) for v in page_result.scalars().all()
                                )
                                ran_page_size = page_size
                                page_done = True
                                break
                            except Exception as exc:
                                await session.rollback()
                                if not (is_statement_timeout(exc) or is_lock_timeout(exc)):
                                    bank_failed_unexpectedly = True
                                    raise
                                if attempt_idx + 1 < len(page_ladder):
                                    logger.info(
                                        "update_max_movement: A9 page size=%d timed out (%s)"
                                        " at cursor=%d; retrying size=%d",
                                        page_size,
                                        type(exc).__name__,
                                        unbank_cursor,
                                        page_ladder[attempt_idx + 1],
                                    )
                                    continue
                                retire_deferred["A9"] = None
                                a9_deferred = True
                                logger.warning(
                                    "update_max_movement: A9 unbank deferred (%s)"
                                    " after pages=%d cursor=%d",
                                    type(exc).__name__,
                                    unbank_pages,
                                    unbank_cursor,
                                )
                                break
                        if a9_deferred or not page_done:
                            break
                        unbank_pages += 1
                        unbank_ids_walked += page_count
                        unbanked_markets += page_unbanked
                        if page_count == 0:
                            unbank_cursor = 0
                            unbank_wrapped = True
                            if had_cursor and not retried_from_zero:
                                had_cursor = False
                                retried_from_zero = True
                                continue
                            break
                        unbank_cursor = page_max_id
                        if page_count < ran_page_size:
                            unbank_cursor = 0
                            unbank_wrapped = True
                            break
                    if unbank_pages > 0:
                        _save_unbank_cursor(unbank_cursor)
                        logger.info(
                            "update_max_movement: A9 unbank walk pages=%d ids=%d"
                            " cleared=%d cursor=%d->%d wrapped=%s",
                            unbank_pages,
                            unbank_ids_walked,
                            unbanked_markets,
                            start_cursor,
                            unbank_cursor,
                            unbank_wrapped,
                        )
                    if not a9_deferred:
                        _mark("A9-done")
            except Exception:
                if not bank_failed_unexpectedly:
                    await session.rollback()
                await warm_committed()
                raise

            _mark("warm")
            await warm_committed()

            warm_terminal = (
                warm.get("terminal") if isinstance(warm, dict) else None
            )
            terminal = (
                "complete"
                if (
                    bank_committed
                    and not retire_deferred
                    and warm_terminal not in ("failed", "partial")
                )
                else "partial"
            )

            _mark("done")
            return {
                "terminal": terminal,
                "updated": updated,
                "expired": expired_rows,
                "graded_retired": graded_rows,
                # #6536. Reported separately and never folded into
                # `graded_retired`: this counter is the only way to see whether a
                # price writer has started stranding deltas again. A run that
                # retires 0 is the healthy steady state; a run that keeps
                # retiring rows every ten minutes names a writer that is still
                # moving prices without its delta, which is a fix at that writer
                # and not more sweeping.
                "impossible_retired": impossible_rows,
                # #4079. Separate from `impossible_retired` for the same reason
                # that one is separate from `graded_retired`: the two counters
                # answer different questions about the same writers. A non-zero
                # `impossible_retired` says a writer produced an arithmetically
                # impossible pair; a non-zero `unobserved_retired` says a writer
                # is stranding deltas that LOOK legal, which is the larger and
                # quieter half. Folding them would hide the first big drain
                # behind a number that was already moving.
                "unobserved_retired": unobserved_rows,
                # #4079 / A7. Its own counter for the reason each of the three
                # above has one, and here the separation is the diagnosis: a
                # non-zero `unobserved_retired` says a writer is OVERSTATING,
                # while a non-zero `contradicted_retired` says a writer is
                # stranding deltas long enough for the market to turn around
                # under them. Same writers, opposite failures, and only
                # separate counters can tell an operator which one is running.
                "contradicted_retired": contradicted_rows,
                # #4079 / A8 + A9. The only counters in this result that report
                # a PUBLICATION rather than a retirement, which is why they are
                # not folded into any of the four above: a run that retires
                # nothing and banks nothing is healthy, but a run that retires
                # nothing while `dated_basis_banked` sits at 0 for hours means
                # the copy layer has no evidence and every movement caption on
                # the site has gone quiet. Those two states are
                # indistinguishable without this number.
                #
                # `dated_basis_banked` counts MARKETS WRITTEN, not markets in
                # scope: `IS DISTINCT FROM` skips the unchanged ones, so a small
                # number here on a large book is the steady state and not a
                # stall (a basis only moves when an observation ages out).
                "dated_basis_banked": banked_markets,
                "dated_basis_unbanked": unbanked_markets,
                # #10248 A8-DG / A9-DG, MARKETS WRITTEN like the two above.
                "dated_basis_banked_datagolf": banked_dg_markets,
                "dated_basis_unbanked_datagolf": unbanked_dg_markets,
                # #8612 / A10. MARKETS WRITTEN in this run's slice (listed,
                # changed or cleared), not markets judged: `IS DISTINCT FROM`
                # skips unchanged verdicts, so after the first two hours a
                # small number is the steady state.
                "unpriced_openings_written": opening_markets,
                "opening_book_slice": opening_slice,
                "cleared_markets": cleared_markets,
                # Both backlogs have to be empty before the strip is honest, so
                # `backlog_drained` reports the AND. Reporting only A's would go
                # true while 1.87 M graded deltas were still standing — a green
                # light for the exact state this statement exists to end.
                #
                # #10090: the three drain flags are TRI-STATE. A1-A7 take their
                # targets with `SKIP LOCKED`, so a SHORT batch no longer proves
                # the backlog empty — eligible rows a quote/settlement writer
                # held were passed over and wait for a later run. A full batch
                # still proves more are waiting (`False`); a short one is
                # unverified (`None`), never `True`. The rowcounts stay exact.
                #
                # A statement the retirement budget stopped also proves more
                # are waiting, so it reads `False` too.
                "backlog_drained": (
                    False
                    if (
                        expired_rows >= STALE_DELTA_BATCH
                        or graded_rows >= GRADED_DELTA_BATCH
                        or {"A", "A2"} & retire_deferred.keys()
                    )
                    else None
                ),
                "graded_backlog_drained": (
                    False
                    if graded_rows >= GRADED_DELTA_BATCH or "A2" in retire_deferred
                    else None
                ),
                # A5/A6. Reported on their own counters and NEVER folded into
                # `expired`/`graded_retired`: those two are how the delta drain
                # is read, and a rank row added to them would make a finished
                # delta backlog look like a running one. Their own
                # `rank_backlog_drained` is likewise separate from
                # `backlog_drained` — that flag is the documented AND of the two
                # DELTA backlogs and something may already be reading it, so it
                # keeps its meaning and this one is added beside it.
                "rank_expired": rank_expired_rows,
                "rank_graded_retired": rank_graded_rows,
                # Tri-state for the same `SKIP LOCKED` reason as the two above.
                "rank_backlog_drained": (
                    False
                    if (
                        rank_expired_rows >= STALE_RANK_BATCH
                        or rank_graded_rows >= GRADED_RANK_BATCH
                        or {"A5", "A6"} & retire_deferred.keys()
                    )
                    else None
                ),
                # #10090. Each retirement statement that
                # `MOVEMENT_RETIRE_BUDGET_SECONDS` stopped, with the prepared ids
                # it left for the next run (None when its read never ran). Empty
                # on a run that finished every statement.
                "retire_deferred": retire_deferred,
                # B-5. Whether this was the hour's heavy run (A4/A7 scans and the
                # full recompute ran), how many markets the full recompute read
                # as needing work, and how many of those a 500 ms lock wait sent
                # to the next heavy run. A light run reads False / 0 / 0.
                "heavy_pass": heavy,
                "recompute_candidates": len(recompute_ids),
                "recompute_lock_skipped": recompute_lock_skipped,
                "window_hours": MOVEMENT_WINDOW_HOURS,
                "movers_warm": warm,
            }
    return _tracked_run("update_max_movement", _impl())


# --- Data Quality Monitoring ---

@celery_app.task(bind=True, name="app.tasks.check_data_quality")
def check_data_quality(self):
    """Check classification and matching health, alert on issues."""
    from app.tasks.data_quality import _check_data_quality
    return _tracked_run("check_data_quality", _check_data_quality())


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360, name="app.tasks.run_data_quality_watchdog")
def run_data_quality_watchdog(self):
    """Run data quality watchdog: check freshness, coverage, sparsity; alert on failures."""
    from app.tasks.data_quality_watchdog import _run_data_quality_watchdog
    return _tracked_run("data_quality_watchdog", _run_data_quality_watchdog())


@celery_app.task(bind=True, soft_time_limit=840, time_limit=900, name="app.tasks.calibration_sentinel")
def calibration_sentinel(self, file_issues=True, suppress_known=True):
    """Calibration Sentinel (#1054): mine resolved-outcome cohorts across
    category × source × series × structure × table-provenance, n-weighted MCE per
    cohort, evidence-pack each break, and file ONE deduped GitHub issue per cohort
    fingerprint. Read-only detection — never writes market data (gotcha #21).
    The 840s soft limit (under the 900s hard limit, clear of the global 300s) plus
    the task's own 600s inner deadline keep it from SIGKILLing untracked (#966)."""
    from app.tasks.calibration_sentinel import _run_calibration_sentinel
    return _tracked_run(
        "calibration_sentinel",
        _run_calibration_sentinel(file_issues=file_issues, suppress_known=suppress_known),
    )


@celery_app.task(bind=True, soft_time_limit=840, time_limit=900, name="app.tasks.flow_sentinel")
def flow_sentinel(self, file_issues=True, canary=False):
    """Flow Sentinel (#1078): drive the six scripted user flows against
    production (search gold-set, duplicate events, event completeness, resolved
    state, chart density, category/Discover), assert a concrete correctness
    condition per flow, and file ONE deduped GitHub issue per failing flow. This
    is the reliability/design program's measurement — it removes Alex from the
    detection loop. Read-only against production; the sentinel files work, never
    writes data. The 840s soft limit (under the 900s hard limit, clear of the
    global 300s) plus the run's 540s inner deadline keep it from SIGKILLing
    untracked (#966)."""
    from app.tasks.flow_sentinel import _run_flow_sentinel
    return _tracked_run(
        "flow_sentinel",
        _run_flow_sentinel(file_issues=file_issues, canary=canary),
    )


@celery_app.task(bind=True, soft_time_limit=840, time_limit=900, name="app.tasks.grid_sentinel")
def grid_sentinel(self, file_issues=True):
    """Grid Sentinel (Queue #196): audit each championship grid (MLB/NBA/NHL),
    classify every finding as REAL vs an EXPLAINED calendar/blend artifact so RED
    always means REAL, and file ONE deduped GitHub issue per league with real
    defects. Includes the ground-truth envelope self-check (merged prob must live
    inside its source envelope) + a DB freshness self-check — retiring the Manus
    ground-truth file from accuracy duty. Read-only; never writes market data
    (gotcha #21). The 840s soft limit (under the 900s hard limit, clear of the
    global 300s) plus the run's 480s inner deadline keep it from SIGKILLing
    untracked (#966)."""
    from app.tasks.grid_sentinel import _run_grid_sentinel
    return _tracked_run(
        "grid_sentinel",
        _run_grid_sentinel(file_issues=file_issues),
    )


@celery_app.task(bind=True, soft_time_limit=840, time_limit=900, name="app.tasks.grouping_sentinel")
def grouping_sentinel(self, post=True, file_issues=False):
    """Grouping Sentinel (#12231): count the market families no grouping covers
    (five or more open, priced markets alive 48 h), new venue series, unshaped
    markets and frames written, and post the counts on #12221 once a week
    through the rail's report path. Report-only per decision 386: A (replaces
    72-A): it never files issues.
    Read-only against market data. The 840s soft limit (under the 900s hard
    limit) sits above the run's 600s definitions deadline plus its paged reads,
    so a slow run ends tracked, never SIGKILLed (#966)."""
    from app.tasks.grouping_sentinel import _run_grouping_sentinel
    return _tracked_run(
        "grouping_sentinel",
        _run_grouping_sentinel(post=post, file_issues=file_issues),
    )


@celery_app.task(
    bind=True,
    soft_time_limit=840,
    time_limit=900,
    name="app.tasks.discover_fun_scout",
)
def discover_fun_scout(self, force=False):
    """Nightly Fun Scout (#13102, Ruling 276: B): tag fun single markets on the
    small model and propose novel cross-family sets on Claude under Decide 61-A
    caps ($5/run, $30/month). Runs on ``bainluck``'s ``scout_nightly`` priority
    lane (drained after ``discover_base`` and before ``background``) where
    ``ANTHROPIC_API_KEY_SCOUT`` is configured; no-ops while
    ``DISCOVER_FUN_SCOUT_ENABLED`` is off unless ``force=True``."""
    from app.tasks.discover_fun_scout import _run_discover_fun_scout

    return _tracked_run(
        "discover_fun_scout",
        _run_discover_fun_scout(force=force),
    )


@celery_app.task(
    bind=True,
    soft_time_limit=60,
    time_limit=90,
    name="app.tasks.discover_fun_scout_watchdog",
)
def discover_fun_scout_watchdog(self):
    """Daily 09:25 UTC (1:25 AM PST) watchdog (#13102): verifies tonight's Fun
    Scout posted on #13102 and posts loudly to #13580 by 1:30 AM PT if missing."""
    from app.tasks.discover_fun_scout import _run_discover_fun_scout_watchdog

    return _tracked_run(
        "discover_fun_scout_watchdog",
        _run_discover_fun_scout_watchdog(),
    )


@celery_app.task(
    bind=True,
    soft_time_limit=300,
    time_limit=360,
    name="app.tasks.propose_uncovered_containers",
)
def propose_uncovered_containers(self, max_proposals: int = 50):
    """Build nightly preview-only Kit container pages in Redis (#12221, Decision 386: A)."""
    from app.tasks.container_proposer import (
        propose_uncovered_containers as _run_propose_uncovered_containers,
    )

    return _run_propose_uncovered_containers(max_proposals=max_proposals)


@celery_app.task(
    bind=True,
    soft_time_limit=180,
    time_limit=240,
    name="app.tasks.refresh_kit_v1_real_sets_preview",
)
def refresh_kit_v1_real_sets_preview(self):
    """Build the #13551 Kit v1 real-sets audit off-web and save to Redis."""

    async def _build() -> dict:
        import time as _time
        from app.routes.containers import _build_live_real_sets_audit_report
        from app.tasks.base import get_task_session

        t0 = _time.monotonic()
        async with get_task_session() as db:
            report = await _build_live_real_sets_audit_report(db, request=None)
        payload = dict(report)
        payload["build_elapsed_s"] = round(_time.monotonic() - t0, 3)
        payload["status"] = "ready"
        payload["served_from"] = "worker_redis"
        return payload

    from app.routes.containers import write_saved_kit_v1_real_sets_preview_sync

    report = _tracked_run("refresh_kit_v1_real_sets_preview", _build())
    saved = write_saved_kit_v1_real_sets_preview_sync(report)
    return {
        "status": "ready" if saved else "redis_write_failed",
        "saved": saved,
        "total_sets": report.get("total_sets", 0),
        "fitting_count": report.get("fitting_count", 0),
        "build_elapsed_s": report.get("build_elapsed_s"),
    }


@celery_app.task(bind=True, soft_time_limit=840, time_limit=900,
                 name="app.tasks.anchor_schedule_sentinel")
def anchor_schedule_sentinel(self, file_issues=True):
    """Anchor-Schedule Sentinel (#2853): dereference every anchored, unfinished,
    near-future row BY ID and report the ones whose kickoff disagrees with the
    game their own ESPN anchor names — the December-anchor-on-a-September-row
    class that no scoreboard pass ever visits (#2804). Pages the window under a
    300s budget and a 12-page cap, resuming by cursor, and files ONE deduped
    issue; closes it only when a COMPLETE WINDOW PASS found nothing — the union
    of the consecutive nights that crossed the window, not any single run
    (#2983), and never on a truncated, chain-broken or expired one.

    ONE WRITE CLASS (#3023): a row standing at exactly midnight Eastern whose
    own anchor now names a later time on the same Eastern date is moved, with
    the rail's D51 undo record. Every other move stays attended (the moves are
    large and a reviewer should see the plan); this wrapper exposes no apply
    flag. Undo: set ANCHOR_PLACEHOLDER_APPLY_DISABLED, then run the
    `restore_anchor_schedule_moves.py --identity <id> --apply` line the run
    returns in `applied_undo_commands`. Excludes tennis, which answers for no anchor
    (#2852). The 840s soft limit (under the 900s hard limit, clear of the global
    300s) plus the run's 300s inner deadline keep it from SIGKILLing untracked
    (#966)."""
    from app.tasks.anchor_schedule_sentinel import _run_anchor_schedule_sentinel
    return _tracked_run(
        "anchor_schedule_sentinel",
        _run_anchor_schedule_sentinel(file_issues=file_issues),
    )


@celery_app.task(bind=True, soft_time_limit=240, time_limit=270,
                 name="app.tasks.link_tennis_statpal_fixtures")
def link_tennis_statpal_fixtures(self, apply=True):
    """Link each new StatPal tennis fixture to our event row (#2867, D59).

    The forward half of the tennis link: reads `livescores` + `daily/d1`+`d2`
    through the authority door, matches on the normalized player pair inside a
    ±36h window, and stamps BOTH `events.statpal_fixture_id` and the
    `('statpal', 'tennis:<id>', 'game')` anchor. Exactly one candidate or it
    writes nothing — two of our rows for one StatPal match is a duplicate, and
    it is reported rather than resolved (D35, #2693). **Doubles join too, on the
    unordered surname pair**, since authority/069: both teams must agree, and a
    pair that does not read as two players on both sides is receipted rather
    than half-matched.

    `apply=False` plans and writes nothing. The 240s soft limit is well clear of
    the realtime queue's cadence and of the global 300s (#966); the work is
    three HTTP reads plus one bounded candidate query, so it does not grow with
    the size of the tennis table."""
    from app.tasks.link_tennis_statpal_fixtures import (
        _run_link_tennis_statpal_fixtures,
    )
    return _tracked_run(
        "link_tennis_statpal_fixtures",
        _run_link_tennis_statpal_fixtures(apply=apply),
    )


@celery_app.task(bind=True, soft_time_limit=240, time_limit=270,
                 name="app.tasks.assemble_containers")
def assemble_containers(self, apply=True, only=None):
    """Assemble every declared event container from provider ids (#2927 Ph. 2).

    Bootstraps the edition's container tree, claims the provider ids that name
    it, and writes one `contains` edge per member the venue itself groups under
    those ids — never a curated list. Declarations live in
    `app.utils.container_tournaments`; members are discovered.

    IT IS A NO-OP UNTIL PHASE 1's MIGRATION IS APPLIED, on purpose. The four
    tables are migration-class under D45 and land only when Alex says so, so
    the pass checks `to_regclass` first and returns `terminal: skipped,
    reason: containers_tables_absent` rather than raising every hour. Skipped
    is not success — the verdict contract keeps it out of the green counters
    (gotcha #53).

    `apply=False` writes nothing and still returns the counts. 240s soft limit
    against a pass that is two bounded queries per anchor, well clear of the
    global 300s (#966)."""
    from app.tasks.container_assembly import _run_assemble_containers
    return _tracked_run(
        "assemble_containers",
        _run_assemble_containers(apply=apply, only=only),
    )


@celery_app.task(
    bind=True,
    soft_time_limit=120,
    time_limit=150,
    name="app.tasks.refresh_awards_occasions",
)
def refresh_awards_occasions(self):
    """Refresh ceremony evidence for enabled, reviewed definitions (#11935)."""
    from app.tasks.awards_occasions import refresh_awards_occasions as refresh
    from app.utils.roundup_containers import ROUNDUP_PRODUCERS
    from app.utils.single_flight import single_flight

    enabled = any(
        (producer.rule or {}).get("producer") == "awards_ceremony"
        and (producer.enabled is None or producer.enabled())
        for producer in ROUNDUP_PRODUCERS.values()
    )
    if not enabled:
        return {
            "terminal": "skipped",
            "reason": "ceremony_definitions_disabled",
            "model_cost_usd": 0,
        }
    with single_flight("app.tasks.refresh_awards_occasions", ttl_seconds=180) as lease:
        if not lease.acquired:
            return lease.skipped_result()
        if lease.reason == "redis_unavailable":
            raise RuntimeError("Awards occasion evidence lease unavailable")
        return _tracked_run("awards_occasions", refresh())


@celery_app.task(bind=True, soft_time_limit=240, time_limit=270,
                 name="app.tasks.assemble_theme_collections")
def assemble_theme_collections(self, apply=True, only=None):
    """Assemble every theme collection (#9935): Oscars 2027 and AI.

    Gathers each definition's own candidate population, decides every member
    by its versioned rule, writes `theme_rule` edges and one decision row per
    member under the container lock, and publishes the page snapshot for the
    revision it committed. The work is `app.tasks.theme_assembly`.

    DARK UNTIL ATTENDED. `THEME_ASSEMBLY_ENABLED` unset, or the
    `container_member_decisions` table absent (its migration is Alex's word,
    D45), returns `terminal: skipped` with the reason and writes nothing.
    Skipped is not success (gotcha #53). Assembly never publishes a collection.

    `apply=False` gathers and decides and writes nothing. 240s soft limit over
    the pass's own 200s budget, well clear of the global 300s (#966)."""
    from app.tasks.theme_assembly import _run_assemble_theme_collections
    return _tracked_run(
        "assemble_theme_collections",
        _run_assemble_theme_collections(apply=apply, only=only),
    )


@celery_app.task(bind=True, soft_time_limit=120, time_limit=150,
                 name="app.tasks.rebuild_theme_snapshot")
def rebuild_theme_snapshot(self, container_id):
    """Rebuild ONE theme collection's page snapshot (#9935).

    Sent by `container_corrections` after a correction on a theme container
    commits, so a withdrawn member leaves the page in seconds rather than at
    the next hourly pass. No gather, no decision: members and revision are
    read together under the container lock. Same schema gates as the pass; a
    non-theme container is `skipped / not_a_theme_container`. While
    `THEME_ASSEMBLY_ENABLED` is off it still finishes a correction (#9936
    D1b): it writes only for a published collection whose live page is
    missing, and otherwise returns `skipped` with the reason."""
    from app.tasks.theme_assembly import _run_rebuild_theme_snapshot
    return _tracked_run(
        "rebuild_theme_snapshot",
        _run_rebuild_theme_snapshot(container_id),
    )


@celery_app.task(bind=True, soft_time_limit=240, time_limit=270,
                 name="app.tasks.stamp_nfl_statpal_fixtures")
def stamp_nfl_statpal_fixtures(self, apply=True):
    """Stamp each NFL row with the StatPal contest it is (#2867, D50).

    The identity half of StatPal-as-canonical, DARK: it writes BOTH
    `events.statpal_fixture_id` and the
    `('statpal', 'americanfootball_nfl:<contestid>', 'game')` anchor, and
    nothing reads either yet. It NEVER creates a row — a StatPal contest we do
    not hold is a receipt, not an insert, because that gap is a finding about
    our ingestion and inventing the row would erase it.

    Both team names exactly (StatPal's 32 and ours are the same 32 strings) plus
    kickoff within ±1h, which is generous: all 16 measured Week-1 games agree to
    the minute. Exactly one candidate or it writes nothing — two of our rows for
    one contest is a duplicate, reported and not resolved (D35, #2693). Rows
    holding a fabricated `statpal_live_...` id (#2963) are selected on purpose,
    receipted, and never written to.

    `apply=False` plans and writes nothing. The 240s soft limit is well clear of
    the global 300s (#966); the work is two HTTP reads plus one bounded
    candidate query, so it does not grow with the size of the events table."""
    from app.tasks.stamp_nfl_statpal_fixtures import (
        _run_stamp_nfl_statpal_fixtures,
    )
    return _tracked_run(
        "stamp_nfl_statpal_fixtures",
        _run_stamp_nfl_statpal_fixtures(apply=apply),
    )


@celery_app.task(bind=True, soft_time_limit=240, time_limit=270,
                 name="app.tasks.stamp_nba_statpal_fixtures")
def stamp_nba_statpal_fixtures(self, apply=True):
    """Stamp each NBA row with the StatPal contest it is (#2867, D50 step 3).

    The identity half of StatPal-as-canonical, DARK: it writes BOTH
    `events.statpal_fixture_id` and the
    `('statpal', 'basketball_nba:<id>', 'game')` anchor, and nothing reads
    either yet. It NEVER creates a row.

    Both team names exactly (StatPal's 30 and ours are the same 30 strings) plus
    tip-off within ±1h. That window is the MEASURED ceiling, not the NFL's habit:
    the same pair meets twice in the same orientation 23 hours apart on a
    back-to-back, so nothing wider than 11.5h is safe, and all 41 of our
    in-window rows agree with StatPal to the minute anyway.

    Unlike the NFL, `statpal_sync` already fills this column for NBA (324 rows)
    and has never written an anchor (0), so a row whose column is already
    correct gets its missing anchor written rather than skipped. A column
    holding a DIFFERENT id is a contradiction: receipted, never overruled.

    `apply=False` plans and writes nothing. The 240s soft limit is well clear of
    the global 300s (#966); the work is two HTTP reads plus one bounded
    candidate query, so it does not grow with the size of the events table."""
    from app.tasks.stamp_v1_statpal_fixtures import (
        _run_stamp_nba_statpal_fixtures,
    )
    return _tracked_run(
        "stamp_nba_statpal_fixtures",
        _run_stamp_nba_statpal_fixtures(apply=apply),
    )


@celery_app.task(bind=True, soft_time_limit=240, time_limit=270,
                 name="app.tasks.mark_espn_start_placeholders")
def mark_espn_start_placeholders(self, apply=True):
    """Mark rows sitting on ESPN's date-only placeholder, so readers say TBD (#8981).

    ESPN lists a college football game weeks before its kickoff is set, at
    midnight Eastern with ``timeValid=false``. Rows stamped from ESPN before
    #8841 sit on that instant and printed "Oct 2 9:00 PM" for a 10/3 TBD game.
    Reads ESPN's board once per (sport, day) among the candidates (8 reads on
    2026-09-27, capped at 40) and marks only where ESPN says ``timeValid:
    false`` at the row's own minute. An explicit ``true`` clears the mark. See
    ``tasks/espn_start_placeholders``.

    #8841: a row whose stored start carries a placeholder mark (ESPN's or
    StatPal's) takes ESPN's announced start once the board says ``timeValid:
    true`` on the same Eastern date — the Wild Card rows sat on StatPal's
    20:00Z with the first pitch public.

    `apply=False` plans and writes nothing."""
    from app.tasks.espn_start_placeholders import (
        _run_mark_espn_start_placeholders,
    )
    return _tracked_run(
        "mark_espn_start_placeholders",
        _run_mark_espn_start_placeholders(apply=apply),
    )


@celery_app.task(bind=True, soft_time_limit=240, time_limit=270,
                 name="app.tasks.create_certain_postseason_games")
def create_certain_postseason_games(self, apply=True):
    """A postseason game that must be played gets its row when ESPN schedules it (#9216).

    Braves–Phillies and Astros–White Sox Wild Card Game 2 had Kalshi prices and
    no row: our ESPN passes read only today's board and the Odds API lists a
    Game 2 only after Game 1. Reads ESPN's next 3 dated boards for the MLB, NBA,
    WNBA and NHL playoffs (at most 12 reads) and claims, as ESPN, only the games
    the series arithmetic says must be played — never an "If Necessary" game
    until it is certain. Attaches to a same-game row we hold, else creates. See
    ``tasks/espn_certain_postseason``.

    `apply=False` plans and writes nothing."""
    from app.tasks.espn_certain_postseason import (
        _run_create_certain_postseason_games,
    )
    return _tracked_run(
        "create_certain_postseason_games",
        _run_create_certain_postseason_games(apply=apply),
    )


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360,
                 name="app.tasks.refresh_espn_predictor")
def refresh_espn_predictor(self):
    """ESPN's matchup predictor as the chance for unpriced scheduled games (#12824).

    Bills at Patriots three weeks out showed no chance at all (TestFlight 5757):
    no venue listed it and its two sportsbooks are under ruling 051's floor.
    Reads ESPN's predictor for scheduled NFL, college football, NBA and college
    basketball games in the next 4 weeks that carry no sportsbook or venue
    price (or already carry an ESPN reading, so it never freezes) and writes it
    as the existing `espn` source. A predictor ESPN has not updated in 7 days is
    absent. See ``tasks/espn_predictor``. Lease: a run never laps the next."""
    from app.tasks.espn_predictor import _run_refresh_espn_predictor
    from app.utils.single_flight import single_flight

    with single_flight("app.tasks.refresh_espn_predictor") as lease:
        if not lease.acquired:
            return lease.skipped_result()
        return _tracked_run("refresh_espn_predictor", _run_refresh_espn_predictor())


@celery_app.task(bind=True, soft_time_limit=240, time_limit=270,
                 name="app.tasks.stamp_nhl_statpal_fixtures")
def stamp_nhl_statpal_fixtures(self, apply=True):
    """Stamp each NHL row with the StatPal contest it is (#2867, D50 step 3).

    Identical in shape to the NBA stamper above — same module, same ±1h measured
    window, same anchor discipline — with two differences that are NHL's alone.

    NHL serves a SECOND id, `stats_id`, on 1404/1404 games, and it is a different
    number from `id` (`649052` ↔ `68933`). This task anchors on `id` and carries
    `stats_id` in the anchor's claim context, where it is visible; which of the
    two should anchor a game is program step 5's question.

    And five of our 32 in-window rows carry `04:00:00Z` — midnight US Eastern —
    where StatPal has a real puck-drop 18.5 to 22 hours later. That is our
    placeholder for an unset start time, it is above the 11.5h safety ceiling,
    and no safe window can stamp it. Those rows are receipted as unmatched, not
    chased with a wider window.

    `apply=False` plans and writes nothing."""
    from app.tasks.stamp_v1_statpal_fixtures import (
        _run_stamp_nhl_statpal_fixtures,
    )
    return _tracked_run(
        "stamp_nhl_statpal_fixtures",
        _run_stamp_nhl_statpal_fixtures(apply=apply),
    )


@celery_app.task(bind=True, soft_time_limit=240, time_limit=270,
                 name="app.tasks.stamp_mlb_statpal_fixtures")
def stamp_mlb_statpal_fixtures(self, apply=True):
    """Stamp each MLB row with the StatPal contest it is (#2867, D50 step 5).

    Same module, same discipline, same ±1h window as the NBA and NHL stampers
    above, and DARK in exactly the same way: it writes `events.statpal_fixture_id`
    and the `('statpal', 'baseball_mlb:<id>', 'game')` anchor, nothing reads
    either, and it NEVER creates a row.

    MLB is the sport that was held back, and what held it back is now measured
    rather than assumed. Its anchor is `livescores.oddsid`, not `livescores.id`:
    13 of 16 live rows carry it and all 13 dereference to a `season-schedule.id`.
    `livescores.id` is a separate space that looks exactly like `stats_id` — same
    ten digits, same `1329` prefix, overlapping ranges, not one value in common —
    which is why the anchor field is named per league and never read off the
    shape of the number (D55).

    Three differences from its two siblings, each of which widened the shared
    module rather than carving out an exception:

      * The three live rows whose `oddsid` is blank are recovered by both clubs
        plus first pitch within ±1h, unique or refuse. Scored against the 13 rows
        the anchor already resolves, that rule is 13/13 correct; the calendar-day
        key everyone reaches for first is ambiguous on 4 of the same 13 and fuses
        the doubleheader's two games onto one schedule row.
      * `stats_id` is served on 198 of 227 games, so the expectation is
        three-valued now. The blanks have no structure to exploit — `Finished`
        games are filled 74.3% and `Not Started` 93.0%.
      * A column value the schedule endpoint cannot resolve is `FOREIGN_ID_SPACE`,
        not a contradiction. `sync-statpal-livescores` runs every 30 seconds and
        writes the live-endpoint id, so both spaces are already in our column: of
        222 distinct MLB values on production, 130 dereference to the schedule
        and 92 to neither. That is a namespace bug with a different owner from a
        matching bug, and it is receipted, never overwritten.

    Its schedule is also a ROLLING ~17-day window rather than a season, so its
    denominator moves daily and two days' rows are two different fortnights.

    `apply=False` plans and writes nothing."""
    from app.tasks.stamp_v1_statpal_fixtures import (
        _run_stamp_mlb_statpal_fixtures,
    )
    return _tracked_run(
        "stamp_mlb_statpal_fixtures",
        _run_stamp_mlb_statpal_fixtures(apply=apply),
    )


@celery_app.task(bind=True, soft_time_limit=300, time_limit=330,
                 name="app.tasks.stamp_soccer_statpal_fixtures")
def stamp_soccer_statpal_fixtures(self, apply=True):
    """Stamp each soccer row with the StatPal contest it is (#3366, #2867, D50).

    **`apply` defaulted to FALSE and there was no beat entry, until the first
    pass paid for both.** The condition was named, not vague: soccer had never
    run against production, it selects rows across ~40 of our sport keys instead
    of one, and it matches on a token subset rather than on equality — so what
    it owed first was a receipt. D51 governs the flip, and its rails were walked
    end to end on 2026-09-08: plan (1203 fixtures, 116 would-write, 0 ambiguous),
    backup (1,281 rows of pre-image over 09-06→09-15), apply (116 stamped,
    matching the plan exactly), and a verification read that went to the DATABASE
    rather than the receipt — 116 anchors where there had been **zero**, manifest
    joined on both `event_id` and `source_id` at 116/116, 116 distinct events,
    0 phantoms re-checked against the apply's own manifest.

    So the flip is what turns a night into a channel. A one-shot apply anchors
    only the fixtures alive the night it ran; tomorrow's soccer would have none,
    and this league's ship is that every soccer game exists on the site before
    any market lists it.

    Undo is per-pass, and soccer is the only one of the five stampers for which
    that is true. The three siblings write with `apply_run_id=None` and have no
    undo at all; soccer's beat mints
    `authority:soccer_statpal_stamp:beat:<UTC stamp>` per pass and stamps it
    into every anchor it inserts, so

        scripts/soccer_statpal_stamp_3366.py restore --identity <that id> --apply

    reverses one hour's writes and nothing else. It needs no banked receipt —
    the restore falls back to the anchors' own `apply_run_id`. A restore
    reporting non-zero `reattributed` means a later pass owns those rows and is
    the one to restore instead.

    The reason soccer pays for this and the siblings do not is its matcher: a
    token subset rather than an equality (73 links of a pinned 90 where equality
    gets 17), with `SOCCER-NAMED-RESERVE-QUALIFIER-3366` still open — `Real
    Madrid` matches `Real Madrid Castilla` and only the ±1h window plus
    refuse-unless-exactly-one stands behind it.

    Three things are soccer's alone and each is a named field on its
    `LeagueSpec` rather than a branch in the shared runner:

      - **The read is three daily boards, not one season schedule.**
        `/v2/soccer/matches/daily?offset=N` serves ~25.5h per board, so offsets
        1+2 stop at 2026-09-10T00:45Z; offset 3 was measured to buy 13 of our
        rows they cannot reach, including three west-coast MLS fixtures at
        02:30Z. `offset=0` is byte-identical to `matches/live` (#3800) and is
        refused by name.
      - **The anchor is `fallback_id_3`, not `main_id`.** `main_id` is blank on
        3.6-4.6% of rows, encodes the date, and collides ACROSS competitions
        (CERT-2189). Writing it as an anchor is #2963's 8,272-row repair.
      - **The match rule is `soccer_pair_matches`.** StatPal writes the short
        club name and we write the long one, so equality after normalization —
        the rule the other three leagues use and the only rule that is safe for
        them — joins 17 of a pinned 90 where soccer's rule joins 73.

    The 300s soft limit sits under the 330s hard limit (#966) and covers four
    HTTP reads rather than two: three boards plus the live one."""
    from app.tasks.stamp_v1_statpal_fixtures import (
        _run_stamp_soccer_statpal_fixtures,
    )
    return _tracked_run(
        "stamp_soccer_statpal_fixtures",
        _run_stamp_soccer_statpal_fixtures(apply=apply),
    )


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660,
                 name="app.tasks.grid_register_sentinel")
def grid_register_sentinel(self, apply=False, file_issues=True):
    """Grid Register Sentinel (Queue #295): diff each committed grid register
    against current source inventory. Unambiguous drift (exact-identity ticker
    rename, authoritative settlement) proposes a validated next version;
    ambiguous drift is never applied and files ONE deduped P2 needs-triage issue
    per league with an MC-ready question. Defaults to ``apply=False`` (dry-run /
    diff only) so publication is an explicit choice. Identity only — reads no
    probabilities and writes no market data (gotcha #21). The 600s soft limit
    sits under the 660s hard limit and above the run's 240s inner deadline, so
    it can never SIGKILL untracked (#966)."""
    from app.tasks.grid_register_sentinel import _run_grid_register_sentinel
    return _tracked_run(
        "grid_register_sentinel",
        _run_grid_register_sentinel(apply=apply, file_issues=file_issues),
    )


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360,
                 name="app.tasks.tournament_register_sentinel")
def tournament_register_sentinel(self, file_issues=True):
    """Tournament Register Sentinel (UX-P134): diff each committed tournament
    register against current source inventory, daily, from the day its page
    goes live. `/tournaments/us-open` pins 211 players, 66 matchups and 4
    curated props to exact `(source, market_id, outcome_id)` triples; a pinned
    register that drifts renders nothing, or renders a name against a market
    that is no longer that player's, and neither has a symptom the page can
    show. Files ONE deduped P2 per tournament and closes it when the drift
    clears. NEVER republishes: the register is a committed file reviewed as
    code, so a drift ruling during a live tournament is a human's. Identity
    only — reads no probabilities and writes no market data (gotcha #21). The
    300s soft limit sits under the 360s hard limit and above the run's 180s
    inner deadline, so it can never SIGKILL untracked (#966)."""
    from app.tasks.tournament_register_sentinel import _run_tournament_register_sentinel
    return _tracked_run(
        "tournament_register_sentinel",
        _run_tournament_register_sentinel(file_issues=file_issues),
    )


@celery_app.task(bind=True, soft_time_limit=840, time_limit=900,
                 name="app.tasks.schedule_sentinel")
def schedule_sentinel(self, file_issues=True, leagues=None):
    """Schedule Sentinel (#1796, Queue 342): the COMPLETENESS check.

    Every other check verifies that what exists renders; this one verifies that
    what should exist, exists. It reconciles our per-league game set against an
    AUTHORITATIVE external schedule (MLB Stats API for MLB, ESPN elsewhere) over a
    rolling yesterday/today/tomorrow window and reports four classes — MISSING,
    EXTRA/DUPLICATE, MISATTACHED (dereferencing the team FK, because #1779's rows
    had correct names and wrong ids), and SCORE DISAGREEMENT on settled games.
    Classifies REAL vs EXPLAINED (postponement / rain-out / doubleheader
    re-schedule) vs WATCH so RED means REAL, files ONE deduped issue per league,
    and states coverage as "N of M leagues have a truth source" — a league with no
    authority is NOT COVERED, never green. Read-only; files work, never data
    (gotcha #21). The 840s soft limit (under the 900s hard limit, clear of the
    global 300s) plus the run's 480s inner deadline keep it from SIGKILLing
    untracked (#966)."""
    from app.tasks.schedule_sentinel import _run_schedule_sentinel
    return _tracked_run(
        "schedule_sentinel",
        _run_schedule_sentinel(file_issues=file_issues, leagues=leagues),
    )


@celery_app.task(bind=True, soft_time_limit=840, time_limit=900, name="app.tasks.horizon_sentinel")
def horizon_sentinel(self, file_issues=True):
    """Horizon Sentinel (Queue #223): read THE HORIZON CALENDAR
    (app/config/majors_calendar.yaml — every knowable major through 2030) and
    escalate as each event nears — T-30 candidate, T-14 needs-page, T-7 marquee
    escalation, IN-PROGRESS-WITHOUT-PAGE = P0 — filing ONE deduped GitHub issue
    per uncovered event. A marquee event should never arrive without a page (The
    Open / World Cup top-slot failure class). Read-only; files work, never data.
    The 840s soft limit (under the 900s hard limit, clear of the global 300s) plus
    the run's 180s inner deadline keep it from SIGKILLing untracked (#966)."""
    from app.tasks.horizon_sentinel import _run_horizon_sentinel
    return _tracked_run(
        "horizon_sentinel",
        _run_horizon_sentinel(file_issues=file_issues),
    )


@celery_app.task(bind=True, soft_time_limit=840, time_limit=900, name="app.tasks.settled_concept_sentinel")
def settled_concept_sentinel(self, file_issues=True):
    """Settled-Concept Sentinel (Queue #226): within ~24h of any marquee concept
    settling (THE HORIZON CALENDAR knows the dates), read the LIVE event-concept
    surface and assert the settled contract — champion hero (winner market,
    won:true, top prob), field membership (round/leader markets show only real
    competitors), evolution chart resolves to one ~100% winner line (no 0.99-wall,
    no fizzle), and no double-graded round markets. Classifies REAL vs EXPLAINED so
    RED means REAL, and files ONE deduped GitHub issue per concept with REAL
    defects. The guard #225 earned. Read-only; files work, never data (gotcha #21).
    The 840s soft limit (under the 900s hard limit, clear of the global 300s) plus
    the run's 240s inner deadline keep it from SIGKILLing untracked (#966)."""
    from app.tasks.settled_concept_sentinel import _run_settled_concept_sentinel
    return _tracked_run(
        "settled_concept_sentinel",
        _run_settled_concept_sentinel(file_issues=file_issues),
    )


@celery_app.task(bind=True, soft_time_limit=840, time_limit=900, name="app.tasks.board_sentinel")
def board_sentinel(self, file_issues=True):
    """Board Sentinel (Queue #258): keep GitHub `Ready` a trustworthy execution
    source by keeping the BOARD itself honest. Daily checks — duplicate sentinel
    fingerprints among open alert-intake (the r252 dupe class), untriaged Inbox
    cards >48h, template-P1 share above the documented cap, blocked/parked cards in
    Inbox, and alert-intake issues missing every area:* label. Classifies REAL vs
    UNKNOWN (API/auth inability is never GREEN, never a cleanup accusation); files
    ONE deduped board-cleanup issue on RED and closes it on GREEN via the shared
    filing rail. Read-only against GitHub — never bulk-mutates the board (Ops owns
    the one-time cleanup). The 840s soft limit (under the 900s hard limit) plus the
    run's 120s inner deadline keep it from SIGKILLing untracked (#966)."""
    from app.tasks.board_sentinel import _run_board_sentinel
    return _tracked_run(
        "board_sentinel",
        _run_board_sentinel(file_issues=file_issues),
    )


@celery_app.task(bind=True, soft_time_limit=240, time_limit=300, name="app.tasks.matching_reconciliation")
def matching_reconciliation(self, file_issues=True):
    """Matching reconciliation (#2706): re-check the 709-pair golden set and the
    three INVARIANTS-2026-09-02 queries against PRODUCTION every matching cycle,
    and auto-file a deduped `matching-drift` issue per subject on any regression
    or violation — closing it again on recovery, via the shared sentinel rail.

    The CI gate catches a change to the matcher's logic before it merges; this
    catches production data moving under a matcher nobody changed, which is how
    every failure in the #2693 program actually arrived. Read-only against market
    data: it files GitHub metadata and nothing else. A check that cannot RUN is
    recorded as unmeasurable, never as GREEN, so a failed query can never close a
    real issue."""
    from app.tasks.matching_reconciliation import _run_matching_reconciliation
    return _tracked_run(
        "matching_reconciliation",
        _run_matching_reconciliation(file_issues=file_issues),
    )


@celery_app.task(bind=True, soft_time_limit=60, time_limit=90, name="app.tasks.sentry_snapshot")
def sentry_snapshot(self):
    """#237 Item 1: cache the top Sentry issues by 24h volume to Redis
    (bainluck:sentry:top_24h) so the ops-snapshot endpoint reads a warm key instead
    of calling Sentry live on the request path. No-ops (writes a no_token status)
    when SENTRY_AUTH_TOKEN is absent. Light HTTP task — runs on the background
    queue; the 60s soft limit keeps it clear of the global 300s hard limit."""
    from app.tasks.sentry_snapshot import _run_sentry_snapshot
    return _tracked_run("sentry_snapshot", _run_sentry_snapshot())


# --- Team Identity Backfill ---

@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.backfill_team_identities")
def backfill_team_identities(self):
    from app.tasks.team_identity_backfill import _backfill_team_identities
    return run_async(_backfill_team_identities())


# --- Team Slug Backfill (#7501) ---
#
# The single owner of `teams.slug`. `upsert_team` mints clubs with a NULL slug
# and the route resolves a team page through that column, so a club born after
# the May migration has no page at all — 4,004 rows (40.4%) on 2026-09-20. This
# runs forward AND drains the backlog, because they are the same defect and one
# mechanism cannot drift from itself. Additive only (`WHERE slug IS NULL`), so a
# pass that half-finishes is a pass that did less, never one that broke a URL.

@celery_app.task(bind=True, soft_time_limit=180, time_limit=240, name="app.tasks.backfill_team_slugs")
def backfill_team_slugs(self, limit=None):
    from app.tasks.team_slug_backfill import DEFAULT_LIMIT, _backfill_team_slugs
    return run_async(_backfill_team_slugs(limit or DEFAULT_LIMIT))


# --- Game State Backfill ---

@celery_app.task(bind=True, soft_time_limit=1800, time_limit=1860, name="app.tasks.backfill_game_state")
def backfill_game_state(self, limit=500, sport_filter=None):
    from app.tasks.game_state_backfill import _backfill_game_state
    return run_async(_backfill_game_state(limit=limit, sport_filter=sport_filter))


# --- DataGolf ---

@celery_app.task(bind=True, name="app.tasks.poll_datagolf_markets")
def poll_datagolf_markets(self):
    """Poll DataGolf schedule + pre-tournament predictions (hourly)."""
    from app.tasks.datagolf import _poll_datagolf_markets
    return _tracked_run("poll_datagolf", _poll_datagolf_markets())


@celery_app.task(bind=True, name="app.tasks.poll_datagolf_live")
def poll_datagolf_live(self):
    """Poll DataGolf live in-play probabilities (every 5 min, Redis-gated)."""
    from app.tasks.datagolf import _poll_datagolf_live, LIVE_KEY_PREFIX, POLL_TOURS
    from app.tasks.redis_state import get_redis_client

    # Only run if there's a live tournament (set by the live task itself or hourly poll)
    r = get_redis_client()
    any_live = any(r.get(f"{LIVE_KEY_PREFIX}:{tour}") for tour in POLL_TOURS)
    if not any_live:
        # Still run to detect if a tournament just went live
        pass

    return _tracked_run("datagolf_live", _poll_datagolf_live())


@celery_app.task(bind=True, name="app.tasks.poll_datagolf_inplay")
def poll_datagolf_inplay(self):
    """#144: dedicated ~90s in-play golf poll (schedule-window gated).

    Decoupled from poll_all_odds so live golf keeps a sub-minute-feeling cadence
    even when no ball sports are live. The window guard inside makes this a single
    Redis check off-tournament (near-zero cost).

    #3251: 90 s beat against a measured p95 of 120.7 s — it laps in-tournament,
    so it takes an in-flight lease. Off-tournament the window guard still short-
    circuits it as before; the lease costs one extra Redis round trip.
    """
    from app.tasks.datagolf import _poll_datagolf_inplay
    from app.utils.single_flight import single_flight

    with single_flight("app.tasks.poll_datagolf_inplay") as lease:
        if not lease.acquired:
            return lease.skipped_result()
        return _tracked_run("datagolf_inplay", _poll_datagolf_inplay())


# --- Golf Leaderboard Snapshot ---

@celery_app.task(bind=True, name="app.tasks.snapshot_golf_leaderboard")
def snapshot_golf_leaderboard(self):
    """Snapshot golf leaderboard positions/probs at start of day for delta computation."""
    from app.tasks.datagolf import _snapshot_leaderboard
    return _tracked_run("golf_leaderboard_snapshot", _snapshot_leaderboard())


# --- March Madness Bracket Sync ---

@celery_app.task(bind=True, name="app.tasks.sync_mm_bracket")
def sync_mm_bracket(self):
    """Sync NCAA tournament bracket data from ESPN (seeds, regions, rounds)."""
    from app.tasks.march_madness import _sync_march_madness_bracket
    return _tracked_run("mm_bracket_sync", _sync_march_madness_bracket())


# --- Event Taxonomy ---

@celery_app.task(bind=True, name="app.tasks.update_event_tags")
def update_event_tags(self, limit: int = 500):
    """Compute and persist event_tags + market_tags for events and futures."""
    from app.tasks.taxonomy import _update_event_tags_impl
    return _tracked_run("update_event_tags", _update_event_tags_impl(limit))


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660,
                 name="app.tasks.enrich_taxonomy_llm")
def enrich_taxonomy_llm(self, event_limit: int = 50, market_limit: int = 30):
    """Enrich events and futures with LLM-generated taxonomy tags (stakes, narrative, audience, structure)."""
    from app.tasks.taxonomy import _enrich_taxonomy_llm_impl
    return _tracked_run("enrich_taxonomy_llm", _enrich_taxonomy_llm_impl(event_limit, market_limit))


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.reconcile_unanchored_events")
def reconcile_unanchored_events_task(self, apply: bool = False, limit: int = 1000):
    """Ruling 048's bounding clause, finally given an implementation (#1798).

    048 accepts rising duplicates as a BOUNDED cost, bounded because "id-keyed
    reconciliation drains the duplicate when an id arrives". That drain never
    existed: the provenance meter has read `created 500 / reconciled 0` since the
    ruling landed. Until this runs, the accepted cost has no bound.

    DRY-RUN by default — the apply path DELETEs. Enrolled in ENFORCED_TASKS from
    birth (#1884 precedent) with a real `terminal`, because a drain with nothing
    to drain must not report SUCCESS (gotcha #53 / #683's ten green weeks)."""
    from app.tasks.reconcile_unanchored_events import run_reconcile_unanchored
    return _tracked_run(
        "reconcile_unanchored_events",
        run_reconcile_unanchored(apply=apply, limit=limit),
    )


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360,
                 name="app.tasks.tennis_twin_sweep")
def tennis_twin_sweep_task(self, apply: bool = True, lookback: int = 10,
                           lookahead: int = 5):
    """#3811 — the #2693 twin fold, on a clock instead of on a human's memory.

    The fold works and was STARVED: `provenance:duplicate-of:` had two writers,
    the ingest-time one (which cannot reach a pair sharing no provider id and
    stamped 3h apart) and a hand-run script. A twin formed at 03:03Z reached a
    US Open semi-final page untagged and marketless 92 minutes later.

    APPLY BY DEFAULT, unlike `reconcile_unanchored_events` above — that task's
    apply path DELETEs, this one appends a reversible label with no deleter and
    banks the prior value first (D51). A dry-run schedule would tag nothing and
    leave the page broken.

    Enrolled in ENFORCED_TASKS from birth (#1884) with a real `terminal`: this
    task's founding defect IS the false GREEN, and its two zeros — "everything
    is already labelled" and "the judgement stopped reaching the population" —
    must never share a verdict. See the module docstring's verdict contract."""
    from app.tasks.tennis_twin_sweep import run_tennis_twin_sweep
    return _tracked_run(
        "tennis_twin_sweep",
        run_tennis_twin_sweep(apply=apply, lookback=lookback, lookahead=lookahead),
    )


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360,
                 name="app.tasks.soccer_ghost_twin_sweep")
def soccer_ghost_twin_sweep_task(self, apply: bool = True,
                                 lookback: int | None = None,
                                 lookahead: int | None = None):
    """#5896 — the same fold, for the class tennis's pairing cannot see.

    Ten soccer rows on 2026-09-13 advertised a match that had already been
    played: a second copy dated at a round placeholder hour on a later day,
    carrying no score and no authority fixture id while the real row carried
    both. `tennis_twin_sweep` cannot reach them (its block key is a surname pair
    and its anchor test reads `external_id`, which both halves carry here), so
    this is a sibling and not a parameter.

    APPLY BY DEFAULT, for the same reason the tennis sweep is: this appends a
    reversible label with no deleter and banks the prior value first (D51). A
    dry-run schedule would measure the defect every half hour and leave the page
    advertising Wednesday's game as tonight's kick-off.

    Enrolled in ENFORCED_TASKS from birth (#1884) with a real `terminal`. Its
    band sits on the POPULATION rather than on the plan — soccer ghosts are
    episodic, so an empty plan is the healthy majority state and a plan floor
    would refuse the quiet day. See the module docstring's verdict contract.

    🔴 THE WINDOW IS RESOLVED FROM THE MODULE, NEVER RE-TYPED HERE. This
    signature read `lookback: int = 5` and the beat entry passed
    `{"lookback": 5}`, so the module's `DEFAULT_LOOKBACK_DAYS` was consulted by
    nothing on the scheduled path — widening it to 45 for the stranded-market
    pass (#3813) would have changed the constant, the tests and the docstring
    while production kept reading five days. A `None` here means "whatever the
    module says", which is the only spelling that cannot drift from it.
    """
    from app.tasks.soccer_ghost_twin_sweep import (
        DEFAULT_LOOKAHEAD_DAYS,
        DEFAULT_LOOKBACK_DAYS,
        run_soccer_ghost_twin_sweep,
    )

    return _tracked_run(
        "soccer_ghost_twin_sweep",
        run_soccer_ghost_twin_sweep(
            apply=apply,
            lookback=DEFAULT_LOOKBACK_DAYS if lookback is None else lookback,
            lookahead=DEFAULT_LOOKAHEAD_DAYS if lookahead is None else lookahead,
        ),
    )


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360,
                 name="app.tasks.mlb_reschedule_ghost_sweep")
def mlb_reschedule_ghost_sweep_task(self, apply: bool = True,
                                    lookback: int | None = None,
                                    lookahead: int | None = None):
    """#8547 half 2 — the MLB row left behind when ESPN moves a game to
    another day ("Rescheduled from Sep. 26") is labelled a duplicate of the game
    that replaced it, so it stops being listed and its markets fold onto the
    real game's page. Same label, fold guard and D51 backup as the soccer
    sweep; the window is resolved from the module (``None`` = the module's).
    """
    from app.tasks.mlb_reschedule_ghost_sweep import (
        DEFAULT_LOOKAHEAD_DAYS,
        DEFAULT_LOOKBACK_DAYS,
        run_mlb_reschedule_ghost_sweep,
    )

    return _tracked_run(
        "mlb_reschedule_ghost_sweep",
        run_mlb_reschedule_ghost_sweep(
            apply=apply,
            lookback=DEFAULT_LOOKBACK_DAYS if lookback is None else lookback,
            lookahead=DEFAULT_LOOKAHEAD_DAYS if lookahead is None else lookahead,
        ),
    )


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360,
                 name="app.tasks.unplayed_series_game_sweep")
def unplayed_series_game_sweep_task(self, apply: bool = True,
                                    lookback: int | None = None,
                                    lookahead: int | None = None):
    """#11152 — an unanchored, unscored MLB row for a pair whose playoff series
    ESPN reports over (final, ``completed: true``, the leader at the wins
    needed) is retired (``voided``): the Odds API's "if necessary" game stops
    being listed once the series has ended. D51 backup; undo
    ``scripts/restore_11152_unplayed_series_games.py --apply``.
    """
    from app.tasks.unplayed_series_game_sweep import (
        DEFAULT_LOOKAHEAD_DAYS,
        DEFAULT_LOOKBACK_DAYS,
        run_unplayed_series_game_sweep,
    )

    return _tracked_run(
        "unplayed_series_game_sweep",
        run_unplayed_series_game_sweep(
            apply=apply,
            lookback=DEFAULT_LOOKBACK_DAYS if lookback is None else lookback,
            lookahead=DEFAULT_LOOKAHEAD_DAYS if lookahead is None else lookahead,
        ),
    )


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360,
                 name="app.tasks.nhl_adjacent_day_ghost_sweep")
def nhl_adjacent_day_ghost_sweep_task(self, apply: bool = True,
                                      lookback: int | None = None,
                                      lookahead: int | None = None):
    """#9187 — the MLB reschedule-ghost pass run for the NHL with its
    adjacent-day arm on: a row with no ESPN id, one ET day off a game ESPN
    lists once, on a day ESPN lists no game for the pair (the Odds API's
    phantom Chicago @ Vegas), is labelled a duplicate of the real game.
    Same label, fold guard, D51 backup and undo as the MLB pass.
    """
    from app.tasks.mlb_reschedule_ghost_sweep import (
        DEFAULT_LOOKAHEAD_DAYS,
        DEFAULT_LOOKBACK_DAYS,
        NHL_SPORT_KEY,
        run_mlb_reschedule_ghost_sweep,
    )

    return _tracked_run(
        "nhl_adjacent_day_ghost_sweep",
        run_mlb_reschedule_ghost_sweep(
            apply=apply,
            lookback=DEFAULT_LOOKBACK_DAYS if lookback is None else lookback,
            lookahead=DEFAULT_LOOKAHEAD_DAYS if lookahead is None else lookahead,
            sport_key=NHL_SPORT_KEY,
        ),
    )


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360,
                 name="app.tasks.polymarket_container_twin_sweep")
def polymarket_container_twin_sweep_task(self, apply: bool = True,
                                         lookback: int | None = None,
                                         lookahead: int | None = None):
    """#5821 — the same fold, for the class the other two sweeps cannot see.

    Polymarket publishes one fixture as several Gamma events, and the
    `- More Markets` container is the one derivative #2871 deliberately lets
    mint a row. So a fixture's spread and every total end up on a second row
    that `fold_twin_events` hides — the card is folded and its markets are not.

    Neither sibling can reach it: `tennis_twin_sweep` blocks on a surname pair,
    and `soccer_ghost_twin_sweep` requires one side to be fixture-anchored while
    here NEITHER side is. The evidence that separates these two rows is the
    venue's own — which row holds the base-titled market under a shared
    (base title, venue_game_start) key. Hence a sibling, not a parameter.

    APPLY BY DEFAULT, for the reason the other two are: this appends a
    reversible label with no deleter and banks the prior value first (D51).

    Its band sits on the POPULATION, never on the plan. The legacy split
    families are a fixed backlog this drains and the forward fix
    (`_polymarket_container_sibling_event_id`) stops refilling, so an empty plan
    is the healthy END STATE and a plan floor would start failing on the day the
    ship is finished.

    🔴 THE WINDOW IS RESOLVED FROM THE MODULE, NEVER RE-TYPED HERE — the #3813
    failure, where a pinned signature default and a pinned beat kwarg left the
    module's constant read by nothing that runs. `None` means "whatever the
    module says", which is the only spelling that cannot drift from it.
    """
    from app.tasks.polymarket_container_twin_sweep import (
        DEFAULT_LOOKAHEAD_DAYS,
        DEFAULT_LOOKBACK_DAYS,
        run_polymarket_container_twin_sweep,
    )

    return _tracked_run(
        "polymarket_container_twin_sweep",
        run_polymarket_container_twin_sweep(
            apply=apply,
            lookback=DEFAULT_LOOKBACK_DAYS if lookback is None else lookback,
            lookahead=DEFAULT_LOOKAHEAD_DAYS if lookahead is None else lookahead,
        ),
    )


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360,
                 name="app.tasks.odds_api_reissued_twin_sweep")
def odds_api_reissued_twin_sweep_task(self, apply: bool = True,
                                      lookahead: int | None = None):
    """#8422 — the same fold, for a fixture the Odds API re-issued under a new id.

    Fleetwood Town v Arsenal was two rows, 19h apart: the provider replaced the
    placeholder-dated id with a new one and stopped listing the old. None of
    the three siblings can see it — neither row is fixture-anchored, neither
    holds a market. What separates them is the provider's own schedule, read
    from the free `/events` endpoint. APPLY BY DEFAULT for the siblings'
    reason: a reversible label with the prior value banked first (D51).
    `lookahead=None` resolves from the module, never re-typed here (#3813).
    """
    from app.tasks.odds_api_reissued_twin_sweep import (
        DEFAULT_LOOKAHEAD_DAYS,
        run_odds_api_reissued_twin_sweep,
    )

    return _tracked_run(
        "odds_api_reissued_twin_sweep",
        run_odds_api_reissued_twin_sweep(
            apply=apply,
            lookahead=DEFAULT_LOOKAHEAD_DAYS if lookahead is None else lookahead,
        ),
    )


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360,
                 name="app.tasks.odds_api_remint_sweep")
def odds_api_remint_sweep_task(self, apply: bool = True):
    """#7993 — the same fold, for a bout The Odds API re-minted under a new id.

    The provider re-issued UFC 332's bouts with new ids and a new date, and the
    old rows kept printing in search ("Oct 10 5:00 PM" for an Oct 3 fight). None
    of the three siblings can reach them: both rows carry a provider id, the same
    names and a 7-day gap. The evidence is the provider's own free `/events`
    listing, which lists one id of the pair and not the other.

    APPLY BY DEFAULT under D51, like its siblings: reversible label, prior value
    banked into `bak_7993_odds_api_remint_tags`, undo via
    `scripts/restore_7993_odds_api_remint_tags.py --apply`."""
    from app.tasks.odds_api_remint_sweep import run_odds_api_remint_sweep
    return _tracked_run("odds_api_remint_sweep", run_odds_api_remint_sweep(apply=apply))


# --- Duplicate Event Cleanup ---


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.merge_duplicate_events")
def merge_duplicate_events_task(self, dry_run: bool = True):
    """Find and merge duplicate events (StatPal + Odds API race condition)."""
    from app.tasks.sports import _merge_duplicate_events_impl
    return run_async(_merge_duplicate_events_impl(dry_run=dry_run))


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.merge_degenerate_combat_events")
def merge_degenerate_combat_events_task(self, dry_run: bool = True, limit: int = 500):
    """#175 Item 3 — merge degenerate home==away fight events into their real
    odds-registry event so orphaned Kalshi fight markets assemble multi-source."""
    from app.tasks.sports import _merge_degenerate_combat_events_impl
    return run_async(_merge_degenerate_combat_events_impl(dry_run=dry_run, limit=limit))


# --- Cleanup ---

@celery_app.task(bind=True, soft_time_limit=1800, time_limit=1860, name="app.tasks.cleanup_crypto")
def cleanup_crypto(self, batch_size: int = 5000):
    """Delete all crypto futures data (markets, outcomes, snapshots)."""
    from app.tasks.retention import _cleanup_crypto_impl
    return run_async(_cleanup_crypto_impl(batch_size))


# ⚠️ LAT-P068 (#1609): these two are the LARGEST STRUCTURAL EXPOSURE on the
# 2-slot `background` pool, and until this commit they were the only residents
# of it with NO GAUGE AT ALL.
#
# `soft_time_limit=3600` means either one may hold **half the background pool
# for a full hour**, four times a day; they fire :30 and :45 of the same hours,
# so a long pair can hold BOTH slots simultaneously — a scheduled, total
# background outage window with nothing else able to run.
#
# Neither called `_tracked_run`, so neither wrote a start or a terminal, so
# `/api/admin/task-metrics?task=turbo_collapse_futures` returned NO DATA and
# `hard_kills` could not see them. They were invisible to every latency read
# taken in this program. S4 caught `turbo_collapse_futures` only by watching
# celery's `active` set directly: **13.6 minutes observed, 31.8 % of all
# background slot-time in a 22-minute window — the single largest occupant,
# ahead of `warm_typeahead`.**
#
# This change is instrumentation ONLY: no limit, no schedule, no behaviour is
# touched. Neither name is in `task_verdict.ENFORCED_TASKS`, so both classify to
# a non-authoritative `unknown` and record exactly as an untracked task did
# before — they simply become countable. Ruling 078: measure before you tune,
# and a task with no gauge is a stronger case of it than a gauge with no reader.
@celery_app.task(bind=True, soft_time_limit=3600, time_limit=3660, name="app.tasks.turbo_collapse_futures")
def turbo_collapse_futures(self, limit: int = 5000):
    """Aggressive collapse pass for futures snapshots — high partition limit."""
    from app.tasks.retention import _collapse_snapshots_impl
    return _tracked_run(
        "turbo_collapse_futures",
        _collapse_snapshots_impl(min_age_hours=24, table="futures", limit=limit),
    )


@celery_app.task(bind=True, soft_time_limit=3600, time_limit=3660, name="app.tasks.turbo_collapse_odds")
def turbo_collapse_odds(self, limit: int = 5000):
    """Aggressive collapse pass for odds snapshots — high partition limit."""
    from app.tasks.retention import _collapse_snapshots_impl
    return _tracked_run(
        "turbo_collapse_odds",
        _collapse_snapshots_impl(min_age_hours=24, table="odds", limit=limit),
    )


# --- StatPal Usage Tracking ---

@celery_app.task(name="app.tasks.track_statpal_usage")
def track_statpal_usage():
    """Fetch and record StatPal API daily request count (every 15 min)."""
    from app.services.statpal_api import get_statpal_request_count
    from app.tasks.redis_state import record_statpal_usage

    async def _impl():
        data = await get_statpal_request_count()
        if data and data.get("request_count") is not None:
            record_statpal_usage(data["request_count"], data.get("current_date", ""))
            return {"recorded": True, **data}
        return {"recorded": False, "reason": "no_data"}

    return run_async(_impl())


# --- Heartbeat ---

@celery_app.task(bind=True, name="app.tasks.export_engagement")
def export_engagement(self):
    """Nightly export of Discover engagement data for ranking review."""
    from app.tasks.export_engagement import _export_engagement_impl
    return _tracked_run("export_engagement", _export_engagement_impl())


# --- Push Notifications ---

@celery_app.task(bind=True, name="app.tasks.send_daily_challenge_push")
def send_daily_challenge_push(self):
    """Send daily challenge push notification to all opted-in device tokens."""
    from app.tasks.push_notifications import _send_daily_challenge_push
    return _tracked_run("daily_challenge_push", _send_daily_challenge_push())


@celery_app.task(bind=True, name="app.tasks.send_big_move_alerts")
def send_big_move_alerts(self):
    """Send push alerts for futures markets with >15pp movement to users who pinned them."""
    from app.tasks.push_notifications import _send_big_move_alerts
    return _tracked_run("big_move_alerts", _send_big_move_alerts())


@celery_app.task(bind=True, soft_time_limit=240, time_limit=300, name="app.tasks.send_morning_digest")
def send_morning_digest(self):
    """Morning Digest v1 (Queue #200): once daily (~7 AM PT) push the 3-5 most
    interesting probabilities to opted-in device tokens. Reuses the cached
    Discover interestingness scores (one content brain, cheap reads only)."""
    from app.tasks.morning_digest import _run_morning_digest
    return _tracked_run("morning_digest", _run_morning_digest())


def _prewarm_calibration_examples_best_effort() -> dict | None:
    """Refresh Redis examples buckets after a successful calibration publish (#11527)."""
    try:
        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

        from app.routes.calibration import prewarm_calibration_examples
        from app.tasks.base import _get_task_engine

        async def _warm():
            engine = _get_task_engine()
            session_maker = async_sessionmaker(
                engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )
            try:
                return await prewarm_calibration_examples(
                    db_factory=session_maker,
                    skip_warm=True,
                    budget_seconds=120.0,
                )
            finally:
                await engine.dispose()

        summary = run_async(_warm())
        logger.info("calibration examples prewarm summary: %s", summary)
        return summary
    except Exception as exc:  # noqa: BLE001 — best-effort warm never fails calibration beat
        logger.warning("calibration examples prewarm skipped: %s", exc)
        return None


@celery_app.task(bind=True, soft_time_limit=150, time_limit=180, name="app.tasks.prewarm_calibration_examples")
def prewarm_calibration_examples_task(self):
    """Standalone warmer for `/api/calibration/examples` buckets in Redis (#11527).

    Decoupled from `precompute_calibration_main` so curve-point examples stay
    warm even when the heavy main recompute is killed or rescheduled.
    """
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.routes.calibration import prewarm_calibration_examples
    from app.tasks.base import _get_task_engine
    from app.utils.single_flight import single_flight

    async def _run():
        engine = _get_task_engine()
        session_maker = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        try:
            summary = await prewarm_calibration_examples(
                db_factory=session_maker,
                skip_warm=True,
                budget_seconds=120.0,
            )
            return {
                "terminal": "partial" if summary.get("budget_exhausted") else "complete",
                **summary,
            }
        finally:
            await engine.dispose()

    with single_flight("app.tasks.prewarm_calibration_examples", ttl_seconds=180) as lease:
        if not lease.acquired:
            return lease.skipped_result()
        return _tracked_run("prewarm_calibration_examples", _run())


# Queue 272 (#1459): the canonical compute is a single frozen-semantics CTE whose
# wall time on the production population VARIES widely with concurrent DB load —
# measured 605.8s at a quiet moment (18:24 UTC) but 910s under a 399-deep
# background backfill queue (22:33 UTC). At the old 600s (then 900s) soft limit it
# kept dying with SoftTimeLimitExceeded BEFORE it could publish, so once the 2h
# TTL expired the cache blanked and /api/calibration 503'd. The gates forbid
# chunking/changing the query, so the fix is real headroom over the observed
# contended range: soft 1500 / hard 1560 (25/26 min). One successful run warms the
# fresh key AND the durable 7-day last-good key (see _precompute_calibration_main),
# after which any later overrun is invisible to the route (it serves last-good as
# stale). Memory is unchanged (same payload); the heavy lane (concurrency 2,
# hourly cadence, siblings 6h-staggered) absorbs the longer hold. The underlying
# query cost / backfill DB-contention is a separate perf follow-up (#1197 stays
# open) — this queue restores availability, not compute speed.
@celery_app.task(bind=True, soft_time_limit=1500, time_limit=1560, name="app.tasks.precompute_calibration_main")
def precompute_calibration_main(self):
    """Precompute main /api/calibration response and cache in Redis (every 1h).

    #12019 (Nov 9): never starts beside the matcher on worker-heavy — each
    reaches about 1 GB alone and the pair were R15-killed together. It takes the
    poll's turn rules (`app.tasks.heavy_memory_turns`).
    """
    from app.tasks import heavy_memory_turns as turns
    from app.tasks.precompute_calibration import _precompute_calibration_main
    from app.utils.single_flight import single_flight

    start_mb = turns.rss_mb()
    with single_flight(turns.LEASE_TASK, ttl_seconds=turns.CALIBRATION_LEASE_TTL_S) as lease:
        if not lease.acquired:
            if self.request.retries < turns.CALIBRATION_MAX_RETRIES:
                turns.mark_calibration_pending()
                raise self.retry(
                    countdown=turns.CALIBRATION_RETRY_COUNTDOWN_S,
                    max_retries=turns.CALIBRATION_MAX_RETRIES,
                )
            logger.warning(
                "precompute_calibration_main: %s still held after %d retries; running anyway",
                lease.key,
                self.request.retries,
            )
        turns.clear_calibration_pending()
        try:
            result = _tracked_run("precompute_calibration_main", _precompute_calibration_main())
            if isinstance(result, dict) and result.get("status") in ("ok", "published"):
                _prewarm_calibration_examples_best_effort()
            return result
        finally:
            turns.log_memory("precompute_calibration_main", start_mb)


@celery_app.task(bind=True, soft_time_limit=1500, time_limit=1560, name="app.tasks.rebuild_futures_calibration_bank")
def rebuild_futures_calibration_bank(self):
    """Advance an in-flight staged futures calibration bank restage during quiet hours.

    Exits idle in <10 ms when the served bank is fresh and zero-drift. Shares
    ``heavy_memory_turns``'s single-flight lease and ``MAIN_BUILD_TASK``'s Postgres
    advisory lock with ``precompute_calibration_main`` so the two never overlap.
    """
    from app.tasks import heavy_memory_turns as turns
    from app.tasks.precompute_calibration import _rebuild_futures_calibration_bank
    from app.utils.single_flight import single_flight

    start_mb = turns.rss_mb()
    with single_flight(turns.LEASE_TASK, ttl_seconds=turns.CALIBRATION_LEASE_TTL_S) as lease:
        if not lease.acquired:
            logger.info(
                "rebuild_futures_calibration_bank: %s held — skipping quiet catch-up beat",
                lease.key,
            )
            return {"status": "skipped", "reason": "heavy_lease_held"}
        try:
            return _tracked_run(
                "rebuild_futures_calibration_bank",
                _rebuild_futures_calibration_bank(),
            )
        finally:
            turns.log_memory("rebuild_futures_calibration_bank", start_mb)


@celery_app.task(bind=True, soft_time_limit=1500, time_limit=1560,
                 name="app.tasks.cohort_cell_census")
def cohort_cell_census(self, page_size=1000, resume=True):
    """#1978: the all-cells provenance census, as a resumable worker.

    NOT on the beat schedule, deliberately. It reads the same population the
    deadline-critical q268 producer reads hourly from :15 to ~:35, and CAL-P074
    measured self-inflicted contention costing a cell its whole first pass. It is
    operator-triggered (``POST /api/admin/cohort-cell-census/run``) so the quiet
    window is a choice a human makes, not a cron guess.

    Resumable by design rather than budgeted: the same job measured 645
    markets/s quiet and 101 markets/s contended, and ruling 089 is precisely
    about a bound derived from the quiet number cancelling every contended run.
    It checkpoints per page, so a cancellation costs one page. Re-invoke until
    ``complete: true``. Reads only; writes no market data (gotcha #21)."""
    from app.tasks.cohort_cell_census_worker import run_cohort_cell_census
    return _tracked_run(
        "cohort_cell_census",
        run_cohort_cell_census(page_size=int(page_size), resume=bool(resume)),
    )


@celery_app.task(bind=True, soft_time_limit=1800, time_limit=1860,
                 name="app.tasks.calibration_published_twin")
def calibration_published_twin(self, timeout_ms=None):
    """CAL-P080 (#2007): Gate 0's DB-direct twin, run where its budget fits.

    NOT on the beat schedule, for the same reason ``cohort_cell_census`` is not:
    it reads the heavy published-curve population that the deadline-critical
    hourly q268 producer reads from :15 to ~:35, and CAL-P074 measured
    self-inflicted contention costing a cell its whole first pass. Operator
    triggered (``POST /api/admin/calibration-twin/run``) so the quiet window is
    a choice a human makes, not a cron guess.

    The time limits are the point of the task. The instrument's own budget is
    240 s and the admin ``db-query`` rail hardcodes 10 s, so the fold had no
    reachable home; here it does. Reads only, writes no market data (gotcha
    #21). Enrolled in ``task_verdict.ENFORCED_TASKS`` WITH a terminal, so a run
    that measured nothing cannot report GREEN.

    **CAL-P084 (#2076): 1500 s -> 1800 s soft, on a measurement.** The fold was
    cancelled at ``fold_duration_s 901.96`` against the then-ceiling of 900 s
    (2026-08-21 16:55:05Z), as it had been at 241.18 against 240 s. The ceiling
    moves to 1 350 000 ms and the soft limit has to clear it with room for the
    two disclosure reads, the payload read and the durable write — a statement
    allowed to outlive the soft limit is killed mid-flight and writes no
    artifact, which is worse than a timeout because it leaves no diagnosis."""
    from app.tasks.calibration_published_twin_worker import (
        DEFAULT_TIMEOUT_MS,
        run_published_twin,
    )

    budget = DEFAULT_TIMEOUT_MS if timeout_ms is None else timeout_ms
    return _tracked_run(
        "calibration_published_twin",
        run_published_twin(timeout_ms=budget),
    )


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180,
                 name="app.tasks.calibration_beat_gauge_sampler")
def calibration_beat_gauge_sampler(self):
    """CAL-P084 (#2007): bank each beat's fixed gauge set before it is overwritten.

    ``durable_state_snapshots`` keeps ONE row per identity, so
    ``calibration:main:phase_ledger`` is overwritten every beat and the beat
    that promotes the bank is observable for about an hour. The bound's first
    descent (2026-08-21 12:30:24Z) was captured only because a PREVIOUS window
    had left ``scripts/sample_calibration_beats.py`` running in a terminal.
    This task is that observer, made permanent.

    Two small reads and at most one small write, so the time limits are tight
    on purpose: anything that takes two minutes here has gone wrong, and a
    ``soft_time_limit`` well inside the beat's quiet window means it can never
    still be holding a connection when the producer starts at :15.

    Enrolled in ``task_verdict.ENFORCED_TASKS`` WITH terminals — a run that
    captured nothing, or that ran cleanly over a producer that has stopped,
    must not read GREEN."""
    from app.tasks.calibration_beat_gauge_sampler import run_beat_gauge_sample

    return _tracked_run("calibration_beat_gauge_sampler", run_beat_gauge_sample())


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.compute_time_horizon_calibration")
def compute_time_horizon_calibration(self):
    """Precompute time-horizon calibration and cache in Redis (every 6h)."""
    from app.tasks.precompute_calibration import _compute_time_horizon_calibration
    return _tracked_run("compute_time_horizon_calibration", _compute_time_horizon_calibration())


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.compute_fair_fight_comparison")
def compute_fair_fight_comparison(self):
    """Precompute fair-fight source comparison and cache in Redis (every 6h)."""
    from app.tasks.precompute_calibration import _compute_fair_fight_comparison
    return _tracked_run("compute_fair_fight_comparison", _compute_fair_fight_comparison())


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.precompute_source_intelligence")
def precompute_source_intelligence(self):
    """Precompute the Source-Intelligence ("Measure") snapshot into Redis (every 6h).

    L2-129 / #206: keeps the 4 heavy corpus queries off the request path and never
    caches a degraded/empty build (the blank-page poisoning bug)."""
    from app.tasks.precompute_source_intelligence import _compute_source_intelligence
    return _tracked_run("precompute_source_intelligence", _compute_source_intelligence())


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.snapshot_coverage_metrics")
def snapshot_coverage_metrics(self):
    """Daily snapshot of coverage metrics for tracking progress."""
    from app.tasks.precompute_calibration import _snapshot_coverage_metrics
    return _tracked_run("coverage_metrics", _snapshot_coverage_metrics())


#: #12042: a section that finds the Discover base build running waits this long
#: and asks again, up to this many times, then runs anyway (an hourly page is
#: never skipped for an hour on account of a build that takes ~30 s).
CATEGORY_SECTION_BASE_WAIT_S = 15
CATEGORY_SECTION_BASE_WAIT_TRIES = 8

#: #12042: the category precompute's sections, in run order, one beat entry each
#: at :26, :27, ... after the :25 entry opens the hour's report. Declared here
#: rather than imported (the module is imported lazily by these tasks); a test
#: pins it equal to `precompute_category_pages.category_section_names()`. Each is
#: its own beat entry, not dispatched by another task, so the result-retention
#: rule (`test_no_task_dispatches_another_task`) still derives from the beat.
CATEGORY_SECTION_BEAT_ORDER = (
    "politics", "entertainment", "economics", "weather", "golf", "golf_schedule", "grids",
)
#: One minute per section, in order. :31 is skipped: it is the settlement-capture
#: sweep's clear minute on `background` (10:31 UTC daily, CERT-418's gate in
#: `test_settlement_sweep_beat`).
CATEGORY_SECTION_MINUTES = (26, 27, 28, 29, 30, 32, 33)


@celery_app.task(bind=True, soft_time_limit=60, time_limit=90, name="app.tasks.precompute_category_pages")
def precompute_category_pages(self):
    """Open the hour's category precompute report (every 1h at :25).

    #12042: the seven sections no longer run here. worker-background's prefork
    children are checked against ``--max-memory-per-child`` only when a task
    ends; with seven sections in one task a child ended near the sum of their
    peaks, beside the every-2-minute Discover base build on the other child, and
    the worker was killed (R15) with this task in flight at 2:28, 5:26 and
    7:27 AM PT on Nov 12. Each section is now its own beat entry
    (``precompute_category_section``, a minute apart from :26), so a child can be
    recycled between sections and two sections rarely overlap. This entry opens
    the report first, so a section that never lands reads ``not_attempted``,
    never last hour's ``ok``.
    """
    from app.tasks.precompute_category_pages import start_section_report

    start_section_report()
    return {"status": "report_opened", "sections": list(CATEGORY_SECTION_BEAT_ORDER)}


@celery_app.task(
    bind=True,
    soft_time_limit=300,
    time_limit=360,
    max_retries=CATEGORY_SECTION_BASE_WAIT_TRIES,
    name="app.tasks.precompute_category_section",
)
def precompute_category_section(self, section: str):
    """#12042: one section of the hourly category precompute."""
    from app.tasks.precompute_category_pages import (
        _precompute_all_category_pages,
        discover_base_running,
    )

    if discover_base_running() and self.request.retries < CATEGORY_SECTION_BASE_WAIT_TRIES:
        raise self.retry(countdown=CATEGORY_SECTION_BASE_WAIT_S)
    return _tracked_run(
        f"category_section_{section}", _precompute_all_category_pages(only=section)
    )


@celery_app.task(
    bind=True,
    soft_time_limit=120,
    time_limit=150,
    max_retries=CATEGORY_SECTION_BASE_WAIT_TRIES,
    name="app.tasks.refresh_playoff_grid",
)
def refresh_playoff_grid(self, league_slug: str):
    """#13609: rebuild one championship grid behind the read that found its copy aging.

    Dispatched by `routes/playoffs.py`, at most once in five minutes per league. It waits its
    turn beside the Discover base build, as the hourly grids section does (#12042).
    """
    from app.tasks.precompute_category_pages import _refresh_playoff_grid, discover_base_running

    if discover_base_running() and self.request.retries < CATEGORY_SECTION_BASE_WAIT_TRIES:
        raise self.retry(countdown=CATEGORY_SECTION_BASE_WAIT_S)
    return _tracked_run("refresh_playoff_grid", _refresh_playoff_grid(league_slug))


@celery_app.task(bind=True, soft_time_limit=240, time_limit=280, name="app.tasks.warm_event_concepts")
def warm_event_concepts(self):
    """Keep the golf-major concept payloads warm (#1107, LAT-P021, every 5 min).

    Budget: four measured builds total ~82s (worst case ~100s) and each ONE is
    bounded at 55s inside the task, so the soft limit here bounds the run and
    PER_KEY_TIMEOUT_SECONDS bounds the longest single uninterrupted op. Both are
    under the 300s hard SIGKILL that would otherwise be recorded as no_data.
    """
    # NOTE the module is `event_concept_warmer`, not `warm_event_concepts`: a
    # submodule sharing a name with a registered task is shadowed by the task on
    # `from app.tasks import <name>`, which is a trap for anything importing it.
    from app.tasks.event_concept_warmer import _warm_event_concepts
    return _tracked_run("warm_event_concepts", _warm_event_concepts())


@celery_app.task(
    bind=True,
    soft_time_limit=60,
    time_limit=75,
    name="app.tasks.warm_futures_categories",
)
def warm_futures_categories(self):
    """Keep the Search page's category census warm (LAT-P137, every 5 min).

    Budget: ONE census build, measured 1.37-1.59 s, bounded inside the task at
    `BUILD_TIMEOUT_SECONDS` (30 s) — that is the longest uninterrupted op, and
    the soft limit here is twice it so a wedged build is reported by the inner
    timeout with a reason rather than killed by the outer one without.

    NOTE the module is `futures_categories_warm`, not `warm_futures_categories`:
    a submodule sharing a name with a registered task is shadowed by the task on
    `from app.tasks import <name>`, the trap `warm_event_concepts` records above.
    """
    from app.tasks.futures_categories_warm import _warm_futures_categories
    return _tracked_run("warm_futures_categories", _warm_futures_categories())


@celery_app.task(
    bind=True,
    soft_time_limit=120,
    time_limit=150,
    name="app.tasks.refresh_espn_combat_cards",
)
def refresh_espn_combat_cards(self):
    """Publish the venue's own names for upcoming fight cards (#4485, every 6h).

    Budget: one ESPN scoreboard read per combat sport — currently one, ~26 KB,
    and the client's own 10 s timeout is the longest uninterrupted op. The soft
    limit sits far above it because a dark read must come back as this task's
    own "published nothing" verdict rather than as a kill with no reason.

    NOTE the module is `espn_combat_cards`, not `refresh_espn_combat_cards`: a
    submodule sharing a name with a registered task is shadowed by the task on
    `from app.tasks import <name>`, the trap `warm_event_concepts` records above.
    """
    from app.tasks.espn_combat_cards import _refresh_espn_combat_cards
    return _tracked_run("refresh_espn_combat_cards", _refresh_espn_combat_cards())


@celery_app.task(
    bind=True,
    soft_time_limit=300,
    time_limit=330,
    name="app.tasks.warm_tag_counts",
)
def warm_tag_counts(self):
    """Keep the Browse tiles telling the truth about their own pages (#4920).

    Budget: up to `MAX_CATEGORIES` category measurements, each bounded inside
    the task at `PER_CATEGORY_TIMEOUT_SECONDS` (25 s) and the pass as a whole at
    `PASS_BUDGET_SECONDS` (240 s) — the longest uninterrupted op is ONE
    category, and the soft limit here sits above the pass budget so a wedged
    pass is reported by the inner bound with a reason rather than killed by the
    outer one without. Measured cost is ~1 s per category, ~30 s per pass.

    NOTE the module is `tag_counts_warm`, not `warm_tag_counts`: a submodule
    sharing a name with a registered task is shadowed by the task on
    `from app.tasks import <name>`, the trap `warm_event_concepts` records.
    """
    from app.tasks.tag_counts_warm import _warm_tag_counts
    return _tracked_run("warm_tag_counts", _warm_tag_counts())


@celery_app.task(bind=True, soft_time_limit=100, time_limit=115, name="app.tasks.warm_typeahead")
def warm_typeahead(self, head_size: int = None):
    """Keep `/typeahead`'s hot pages resident so a user never pays the cold read.

    #1866 / LAT-P056. The miss cost was decomposed at the transport boundary
    (n=24 pairs): 99.74% of it is the server segment, and EXPLAIN ANALYZE on
    production showed 95-98% of THAT is `Shared I/O Read Time` on non-resident
    pg_trgm GIN pages — same plan, same rows, 1094.5ms cold vs 27.1ms hot.

    Budget: the first (cold) run pays the real reads and is the worst case at
    ~40 queries; every query after that is served from resident pages. ONE query
    is bounded at `PER_QUERY_TIMEOUT_SECONDS=10` inside the task, so the longest
    single uninterrupted op is bounded rather than only the loop boundary, and
    both limits sit under the 300s hard SIGKILL that would be recorded as
    `no_data`.
    """
    # NOTE the module is `typeahead_warmer`, not `warm_typeahead`: a submodule
    # sharing a name with a registered task is shadowed by the task on
    # `from app.tasks import <name>` — the same trap `warm_event_concepts`
    # records two definitions below.
    from app.tasks.typeahead_warmer import DEFAULT_HEAD_SIZE, _warm_typeahead

    size = DEFAULT_HEAD_SIZE if head_size is None else int(head_size)
    return _tracked_run("warm_typeahead", _warm_typeahead(head_size=size))


@celery_app.task(
    bind=True,
    soft_time_limit=100,
    time_limit=115,
    max_retries=8,
    name="app.tasks.warm_typeahead_gold_set",
)
def warm_typeahead_gold_set(self):
    """W-1 (2026-11-06): warm the Flow Sentinel's gold-set terms at 07:05 UTC.

    The regular pass keeps 8 terms resident; the 07:10 sentinel searches 32. This
    runs `_warm_typeahead` once over those terms. It shares the regular pass's run
    lock and 30 s floor, so a fire that lands on a running or just-finished pass is
    retried every 15 s (at most 8 times, two minutes) instead of being dropped.
    """
    from app.tasks.typeahead_warmer import _warm_typeahead, flow_sentinel_gold_terms

    summary = _tracked_run(
        "warm_typeahead_gold_set", _warm_typeahead(queries=flow_sentinel_gold_terms())
    )
    if isinstance(summary, dict) and summary.get("terminal") == "skipped":
        raise self.retry(countdown=15)
    return summary


@celery_app.task(
    bind=True, soft_time_limit=150, time_limit=180, name="app.tasks.refresh_open_futures_outcomes"
)
def refresh_open_futures_outcomes(self, budget_seconds: int = None):
    """#4437 Decide 89-A: one maintenance pass over `open_futures_outcomes`.

    See `app.tasks.open_futures_outcomes`. The first fill (all twelve slices,
    ~30 s) runs inside an ordinary pass; a pass cut short by its budget returns
    `partial` and resumes at its cursor.
    """
    from app.tasks.open_futures_outcomes import (
        PASS_BUDGET_SECONDS,
        _refresh_open_futures_outcomes,
    )

    return _tracked_run(
        "refresh_open_futures_outcomes",
        _refresh_open_futures_outcomes(
            budget_seconds=PASS_BUDGET_SECONDS if budget_seconds is None else int(budget_seconds)
        ),
    )


@celery_app.task(
    name="app.tasks.refresh_onboarding_team_membership",
    soft_time_limit=135,
    time_limit=150,
    ignore_result=True,
)
def refresh_onboarding_team_membership():
    """Refresh the optional league filter for onboarding."""
    from app.services.onboarding_team_membership import rebuild_onboarding_team_membership
    from app.tasks.base import get_task_session
    from app.tasks.redis_state import get_redis_client

    async def refresh():
        async with get_task_session() as db:
            return await rebuild_onboarding_team_membership(db, get_redis_client())

    return _tracked_run("refresh_onboarding_team_membership", refresh())


def _request_onboarding_membership_rebuild() -> None:
    try:
        refresh_onboarding_team_membership.apply_async(queue="background", retry=False)
    except Exception as exc:
        logger.warning(
            "Could not request onboarding membership rebuild (%s)", type(exc).__name__
        )


@worker_ready.connect
def _onboarding_membership_on_worker_ready(sender=None, **_kwargs) -> None:
    # worker_ready is sent by the Celery consumer, never import/release or web.
    if sender is not None and sender.app is celery_app and any(
        queue.name == "background" for queue in sender.task_consumer.queues
    ):
        # A broker stall must not delay the consumer from serving its queues.
        Thread(
            target=_request_onboarding_membership_rebuild,
            name="onboarding-membership-publish",
            daemon=True,
        ).start()


def sports_day_boot_prewarm_enabled() -> bool:
    """Enabled on production Celery workers unless ``SPORTS_DAY_BOOT_PREWARM_ENABLED=0``."""
    raw = os.environ.get("SPORTS_DAY_BOOT_PREWARM_ENABLED")
    if raw is None:
        return "PYTEST_CURRENT_TEST" not in os.environ
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _run_sports_day_boot_prewarm() -> None:
    try:
        from app.tasks.precompute_category_pages import _prewarm_sports_day_upcoming
        from app.utils.task_verdict import FAILED, verdict_for

        summary = run_async(_prewarm_sports_day_upcoming(deadline_s=25.0))
        if isinstance(summary, dict):
            verdict = verdict_for(
                "precompute_discover_candidate_base",
                {
                    "terminal": summary.get("terminal", "complete"),
                    "sports_day": summary,
                },
            )
            if verdict.verdict == FAILED:
                logger.error(
                    "Sports-day boot pre-warm FAILED (%s): %s",
                    verdict.reason,
                    summary,
                )
                return
        logger.info("Sports-day boot pre-warm finished: %s", summary)
    except Exception as exc:  # noqa: BLE001 — never crash worker boot thread
        logger.warning("Sports-day boot pre-warm skipped: %s", type(exc).__name__)


@worker_ready.connect
def _sports_day_prewarm_on_worker_ready(sender=None, **_kwargs) -> None:
    """Warm the busiest cold Sports-day list straight after worker boot (#14515)."""
    if not sports_day_boot_prewarm_enabled():
        return
    if sender is not None and sender.app is celery_app and any(
        queue.name == DISCOVER_BASE_QUEUE for queue in sender.task_consumer.queues
    ):
        Thread(
            target=_run_sports_day_boot_prewarm,
            name="sports-day-boot-prewarm",
            daemon=True,
        ).start()


@celery_app.task(bind=True, soft_time_limit=120, time_limit=140, name="app.tasks.warm_search_head")
def warm_search_head(self, head_size: int = None):
    """Keep the head of the `/search` distribution inside its response cache.

    LAT-P090/#2211, and it is the lever the LAT-P088 index gate pointed at after
    the index itself was dropped. The pre-registered budget arm came back RED
    (median per-term collapse 0.7194 vs a 0.5 ceiling), and the per-term table
    underneath it split by term FREQUENCY: rare phrases collapsed (`super bowl`
    0.078, `world series` 0.083) while the common-word head did not (`winner`
    0.979, `election` 0.998). A trigram index is a selectivity instrument and
    `%winner%` matches 42,336 of 858,938 rows, so the head cannot be fixed by
    any string index — only answered before it is asked.

    Budget: 8 head queries at `WARM_CONCURRENCY` (8, and SOLVED for by
    `minimum_concurrency_for_residency()` rather than chosen), one query bounded at
    `PER_QUERY_TIMEOUT_SECONDS = 25` INSIDE the task so the longest uninterrupted
    op is bounded and not merely the loop boundary, and a `MIN_PASS_PERIOD_SECONDS
    = 45` floor bounding how often a pass may start at all.

    🔴 THE `soft_time_limit` ABOVE IS THE OUTER BOUND ON ALL OF IT, and it is worth
    stating because the numbers have moved toward each other. `full_rebuild_budget_s()`
    is the LOCK-HELD interval — 70 s since CERT-2107 priced the four lock-control
    round-trips, up from 50 — and teardown runs after the lock is released but
    still inside the task. So the soft limit has to cover budget + teardown, and at
    120/70 that leaves 50 s. A soft-limit breach is not a tidy failure here: it
    abandons writes mid-pass and leaves `_LOCK_KEY` held until its own TTL
    collects it. `test_the_pass_budget_fits_inside_the_workers_own_time_limit`
    is what refuses the next term that would close the gap silently.

    ⚠️ SINCE #3655 THAT TTL IS **80 s**, DERIVED (`derive_lock_ttl_s`), AND IT IS
    NOW UNDER THE SOFT LIMIT. A pass that reaches 120 s has therefore already lost
    its exclusion at 80 s and a successor may be warming beside it — which is the
    accepted end of the window that repair chose: the lock had to fit inside the
    180 s life of the entry it protects or one lost release served the reader a
    cold search box for that entry's whole life. Duplicated warming is wasteful
    and the writes are overwrites; a cold `/search` is what a reader sees.
    """
    # NOTE the module is `search_head_warmer`, not `warm_search_head`: a
    # submodule sharing a name with a registered task is shadowed by the task on
    # `from app.tasks import <name>` — the trap `warm_typeahead` and
    # `warm_event_concepts` both record above.
    from app.tasks.search_head_warmer import DEFAULT_HEAD_SIZE as _SEARCH_HEAD_SIZE
    from app.tasks.search_head_warmer import _warm_search_head

    size = _SEARCH_HEAD_SIZE if head_size is None else int(head_size)
    return _tracked_run("warm_search_head", _warm_search_head(head_size=size))


@celery_app.task(
    bind=True, soft_time_limit=90, time_limit=120, name="app.tasks.warm_container_hubs"
)
def warm_container_hubs(self):
    """#9982: keep each published collection hub built ahead of its expiry.

    A cold `/api/containers/nfl-2026-week-4` read is ~4.5 s; the request-path
    cache keeps it warm only while readers keep coming. Policy, cadence and cost
    are in `app/tasks/container_hub_warmer.py` (module name differs from the
    task's on purpose — the shadowing trap `warm_search_head` records above).
    """
    from app.tasks.container_hub_warmer import _warm_container_hubs

    return _tracked_run("warm_container_hubs", _warm_container_hubs())


@celery_app.task(
    bind=True,
    soft_time_limit=90,
    time_limit=120,
    name="app.tasks.flush_search_gin_pending_lists",
)
def flush_search_gin_pending_lists(self):
    """Keep the search path's trigram GIN pending lists from filling up.

    LAT-P109/#2255. Measured on production 2026-08-28: the identical futures
    query in `/api/events/search` cost 148.9 ms and then 27.8 ms eleven minutes
    apart, same rows in and out, and a `%zzqqxxvv%` probe — a pattern that
    matches nothing and can do no useful work — cost 49.9 ms over 507 shared
    blocks, then 0.3 ms over 31. 507 pages is `gin_pending_list_limit = 4MB`
    being read start to finish by every reader. Every trigram index on the
    search read path climbs to that limit and is flushed by whichever INSERT
    crosses it, so cold search is a coin flip between the two numbers.

    Budget: the longest uninterrupted operation is ONE index flush, and that is
    what carries the bound (`PER_INDEX_TIMEOUT_MS = 15s`), not the loop
    boundary. The three non-`events` search trigram lists at the 2-minute beat
    (all eight when `EVENTS_GIN_FLUSH_ENABLED=0`; the five `events` lists
    otherwise ride `flush_events_gin_pending_lists` on `realtime`, #10090),
    each inside its own savepoint — the full reasoning and the sawtooth
    measurement are in `app/tasks/gin_pending_lists.py`.
    """
    from app.tasks.gin_pending_lists import _flush_gin_pending_lists

    return _tracked_run(
        "flush_search_gin_pending_lists", _flush_gin_pending_lists()
    )


@celery_app.task(
    bind=True,
    soft_time_limit=45,
    time_limit=60,
    name="app.tasks.flush_events_gin_pending_lists",
)
def flush_events_gin_pending_lists(self):
    """#10090: flush the `events` GIN pending lists every 2 min, on `realtime`.

    The `background` beat above delivered 37 of 720 fires in a day, so an
    `events` writer crossing `gin_pending_list_limit` still merged the list
    inside its own UPDATE. Why `realtime`, why it cannot become a stall, and the
    20 s pass budget (+ one 15 s flush, under the 45 s soft limit) are at
    `EVENTS_GIN_INDEXES` in `app/tasks/gin_pending_lists.py`.
    """
    from app.tasks.gin_pending_lists import _flush_events_gin_pending_lists

    return _tracked_run(
        "flush_events_gin_pending_lists", _flush_events_gin_pending_lists()
    )


@celery_app.task(
    bind=True, soft_time_limit=150, time_limit=180, name="app.tasks.rebuild_typeahead_index"
)
def rebuild_typeahead_index(
    self, budget_seconds: int = None, page_size: int = None, entity_types=None
):
    """Option D (#1866): project the searchable entities into `typeahead_index`.

    Bounded and resumable. The default 90s budget sits well under the 150s soft
    limit, which sits under the 180s hard limit — and a single page is separately
    bounded at 25s inside the task, so the LONGEST UNINTERRUPTED OP is bounded and
    not just the loop boundary. All three are under the 300s global hard
    `task_time_limit`, which is a SIGKILL that would be recorded as `no_data`
    rather than as a failure.

    Enrolled in `task_verdict.ENFORCED_TASKS`, with a real `terminal`: a
    budget-truncated pass returns `partial` and must never read GREEN, because
    "the sweep is behind" and "the sweep is caught up" are the two states this
    task exists to distinguish and they look identical from outside.

    ALSO the one-off-dyno entry point for the initial ~380k-row fill, which is
    condition 3 of the assigned migration slot (the backfill is a TASK, never a
    migration step):

        heroku run:detached --size=standard-2x -a bainluck -- \\
          python3 -c "from app.tasks import rebuild_typeahead_index as t; \\
                      print(t.apply(kwargs={'budget_seconds': 1500}).get())"

    ⚠️ `.apply()` AND NOT `.delay()`, and the difference is not stylistic.
    `.apply()` runs the task EAGERLY in the one-off dyno's own process, where
    the pool's time limits do not apply, so a 1500s budget is honoured.
    `.delay()` would hand it to a WORKER, where the 150s soft limit above kills
    it at 150s — the run would look like it accepted a 1500s budget and would
    silently bank a tenth of it. The budget argument is not a promise the worker
    can keep; only the eager path can.

    Note `run:detached` — a non-detached `heroku run` silently fails to execute
    in this sandbox (gotcha #48), so verify by census, never by stdout.
    """
    from app.tasks.typeahead_index import (
        DEFAULT_BUDGET_SECONDS,
        PAGE_SIZE,
        _rebuild_typeahead_index,
    )

    return _tracked_run(
        "rebuild_typeahead_index",
        _rebuild_typeahead_index(
            budget_seconds=DEFAULT_BUDGET_SECONDS if budget_seconds is None else int(budget_seconds),
            page_size=PAGE_SIZE if page_size is None else int(page_size),
            entity_types=entity_types,
        ),
    )


@celery_app.task(
    bind=True, soft_time_limit=240, time_limit=280, name="app.tasks.typeahead_index_sentinel"
)
def typeahead_index_sentinel(self, sample_size: int = None):
    """Option D's D4 gate: prove `typeahead_index` still agrees with its sources.

    NOT a follow-up and not a nice-to-have — the table ships with this or the
    table does not ship. `typeahead_index` is a SECOND COPY OF TRUTH, and #1866's
    history is instruments that reported success while doing nothing (gotcha #53).
    A denormalised index that silently goes stale is a worse defect than the slow
    query it replaces, because the slow query was at least correct.

    Enrolled in `ENFORCED_TASKS`. Drift above the threshold returns
    `terminal: failed` — loudly not-GREEN — rather than reporting its own finding
    as a healthy run. An empty index returns `no_work`, because "the backfill has
    not run yet" is not drift and an alarm that screams through the whole initial
    build is an alarm nobody reads.
    """
    from app.tasks.typeahead_index import (
        SENTINEL_SAMPLE_SIZE,
        _run_typeahead_index_sentinel,
    )

    return _tracked_run(
        "typeahead_index_sentinel",
        _run_typeahead_index_sentinel(
            sample_size=SENTINEL_SAMPLE_SIZE if sample_size is None else int(sample_size)
        ),
    )


@celery_app.task(bind=True, soft_time_limit=90, time_limit=120, name="app.tasks.refresh_event_concept")
def refresh_event_concept(self, key: str, token: str | None = None):
    """Revalidate one concept key after the route served its 24h mirror.

    Dispatched from `routes/event.py` under a single-flight lock, so a burst of
    readers behind one TTL expiry produces one of these, not one per reader.

    `token` is the refresh-lock owner token the route acquired: the acquire and
    the release are in different processes, so ownership has to travel with the
    message (#1678 finding 1). It is optional ONLY so that messages already in the
    broker when this deploys still execute — a task signature that drops an
    argument rejects every in-flight message with a TypeError.
    """
    from app.tasks.event_concept_warmer import _refresh_event_concept
    return _tracked_run("refresh_event_concept", _refresh_event_concept(key, token))


@celery_app.task(bind=True, soft_time_limit=90, time_limit=120, name="app.tasks.refresh_hub")
def refresh_hub(self, slug: str, token: str | None = None):
    """Revalidate one competition hub after the route served its 24h mirror (#1651).

    Dispatched from `routes/hub.py` under a single-flight lock, so a burst of
    readers behind one TTL expiry produces one of these, not one per reader.

    `token` is the refresh-lock owner token the route acquired; the acquire and the
    release are in different processes, so ownership has to travel with the message
    (#1678 finding 1). Optional so that messages already in the broker when this
    deploys still execute.

    Not on the beat schedule on purpose: stale-while-revalidate keeps these warm
    off real traffic, and a scheduled second producer racing the route's lock is
    exactly the shape #1678 finding 1 was.
    """
    from app.tasks.hub_refresh import _refresh_hub
    return _tracked_run("refresh_hub", _refresh_hub(slug, token))


@celery_app.task(
    bind=True, soft_time_limit=120, time_limit=180,
    name="app.tasks.refresh_prop_families",
)
def refresh_prop_families(self, team_id: int, cap: int = 400, token: str | None = None):
    """Rebuild ONE team's prop families (LAT-P138, #1249 follow-up).

    Dispatched two ways, both under the same single-flight lock: by
    `routes/prop_families.py` after it served the 24h mirror, and by
    `warm_prop_families` below. `token` is the owner token the dispatcher
    acquired — the acquire and the release are in different processes, so
    ownership travels with the message (#1678 finding 1).

    `soft_time_limit` is 120s against a slowest measured cold build of 16.8s: the
    build's own `asyncio.wait_for` is the 60s bound that reports a wedge, and this
    is the backstop above it. Both stay under the 300s hard `task_time_limit`
    (project_celery_sigkill_untracked).
    """
    from app.tasks.prop_families_warm import _refresh_prop_families
    return _tracked_run(
        "refresh_prop_families", _refresh_prop_families(team_id, cap, token)
    )


@celery_app.task(
    bind=True, soft_time_limit=260, time_limit=290,
    name="app.tasks.warm_prop_families",
)
def warm_prop_families(self):
    """Keep the reachable teams' prop-family mirrors alive (LAT-P138).

    Unlike `refresh_hub` above, this tier HAS a scheduled producer, and the
    reason is size, not preference: a hub rebuild was 2.7s at its worst, a
    prop-families rebuild is 2.6-16.8s. The race a second producer would create
    is closed by taking the SAME refresh lock the route takes, so a pass arriving
    while a reader's rebuild is in flight skips that team.

    It rebuilds INLINE rather than fanning out one message per team, because
    `test_no_task_dispatches_another_task` forbids intra-task dispatch — the
    result-consumer set is derived by scanning routes, services and utils, so a
    task that dispatches a task can grow a consumer that scan never sees.

    The limits are derived from the work, not chosen: `PASS_BUDGET_SECONDS` (180)
    plus one whole `PER_TEAM_TIMEOUT_SECONDS` (60) for a team that starts on the
    last tick of the budget is 240 s, so the soft limit is 260 and the hard one
    290 — both inside the 300 s global `task_time_limit` that arrives as an
    untracked SIGKILL (project_celery_sigkill_untracked).
    """
    from app.tasks.prop_families_warm import _warm_prop_families
    return _tracked_run("warm_prop_families", _warm_prop_families())


@celery_app.task(
    bind=True,
    soft_time_limit=60,
    time_limit=90,
    name="app.tasks.warm_related_futures",
)
def warm_related_futures(self):
    """Pre-warm `/related-futures` Redis caches for live and upcoming games (#14074)."""
    from app.tasks.related_futures_warm import _warm_related_futures
    from app.utils.single_flight import single_flight

    with single_flight("app.tasks.warm_related_futures", ttl_seconds=90) as lease:
        if not lease.acquired:
            return lease.skipped_result()
        return _tracked_run("warm_related_futures", _warm_related_futures())


@celery_app.task(bind=True, soft_time_limit=90, time_limit=120, name="app.tasks.refresh_league")
def refresh_league(self, sport_key: str, token: str | None = None):
    """Revalidate one league after the route served its 24h mirror (#1767).

    Dispatched from `routes/league_futures.py` under a single-flight lock, so a
    burst of readers behind one TTL expiry produces one of these, not one per
    reader.

    `token` is the refresh-lock owner token the route acquired; the acquire and the
    release are in different processes, so ownership has to travel with the message
    (#1678 finding 1). Optional so that messages already in the broker when this
    deploys still execute.

    Not on the beat schedule on purpose: stale-while-revalidate keeps these warm
    off real traffic, and a scheduled second producer racing the route's lock is
    exactly the shape #1678 finding 1 was.
    """
    from app.tasks.league_refresh import _refresh_league
    return _tracked_run("refresh_league", _refresh_league(sport_key, token))


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180, name="app.tasks.precompute_discover_candidate_base")
def precompute_discover_candidate_base(self):
    """Precompute + publish the anonymous Discover candidate-ID base (Queue 285).

    #12042: holds a short running flag so a category section on the other child
    waits instead of building beside it. The base itself never waits."""
    from app.tasks.precompute_category_pages import (
        _precompute_discover_candidate_base,
        mark_discover_base_running,
    )

    with mark_discover_base_running():
        return _tracked_run(
            "precompute_discover_candidate_base", _precompute_discover_candidate_base()
        )


#: #2236. The limits are derived from the period, not chosen: the hard limit is
#: BELOW `FEED_LIVE_REPUBLISH_PERIOD_S` so a wedged pass is dead before its
#: successor fires, which is what makes an overlap lock unnecessary rather than
#: merely unlikely. Soft sits under hard so the pass raises `SoftTimeLimitExceeded`
#: and gets logged, instead of vanishing into an untracked SIGKILL (gotcha:
#: "Celery SIGKILL untracked" — a hard-killed task reports nothing at all).
#:
#: 🔴 **35/28 -> 28/24, LAT-P182 (#3827), and this is a CONSEQUENCE of that queue
#: rather than a second opinion about time limits.** The chain
#: `BUDGET < SOFT < HARD < PERIOD` is what makes the overlap lock unnecessary, and
#: shortening the period to 30 s put the old hard limit ABOVE it — two passes
#: could then build the same shapes at once and the slower one would publish an
#: OLDER payload over a newer one, which is a staleness bug introduced by a
#: staleness fix. The numbers are typed rather than derived because no honest
#: formula reproduces 35/28 from 40; what ties them is
#: `test_the_hard_time_limit_is_below_the_period`, which asserts the whole chain
#: and fails the moment any one of the four moves alone.
_LIVE_PREWARM_HARD_LIMIT_S = 28
_LIVE_PREWARM_SOFT_LIMIT_S = 24


@celery_app.task(
    bind=True,
    soft_time_limit=_LIVE_PREWARM_SOFT_LIMIT_S,
    time_limit=_LIVE_PREWARM_HARD_LIMIT_S,
    name="app.tasks.prewarm_live_feed_shapes",
)
def prewarm_live_feed_shapes(self):
    """Republish live-containing feed shapes inside the #2216 60s ceiling (#2236)."""
    from app.tasks.precompute_category_pages import _prewarm_live_feed_shapes_task_result

    return _tracked_run("prewarm_live_feed_shapes", _prewarm_live_feed_shapes_task_result())


@celery_app.task(bind=True, soft_time_limit=60, time_limit=90, name="app.tasks.refresh_open_commentary")
def refresh_open_commentary(self):
    """Refresh the live AI commentary box for The Open Championship (Open-only,
    live-only). Cheap Redis-gated skip off-tournament; one OpenAI call per run
    while live. See app/tasks/golf_commentary.py."""
    from app.tasks.golf_commentary import _refresh_open_commentary
    return _tracked_run("refresh_open_commentary", _refresh_open_commentary())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=150, name="app.tasks.refresh_oscars_previews")
def refresh_oscars_previews(self):
    """Write the Oscars category previews `GET /api/oscars` reads (#3322).

    The request path no longer generates them: six synchronous OpenAI calls on an
    async handler measured 10.83s and parked the loop for every other request on
    that process. Skips without an OpenAI call when there is nothing to preview.
    See app/tasks/oscars_previews.py."""
    from app.tasks.oscars_previews import _refresh_oscars_previews
    return _tracked_run("refresh_oscars_previews", _refresh_oscars_previews())


@celery_app.task(bind=True, soft_time_limit=300, time_limit=360, name="app.tasks.precompute_admin_audit_all")
def precompute_admin_audit_all(self):
    """Precompute /api/admin/audit/all (4 grid subprocesses) into Redis (L2-90)."""
    from app.tasks.precompute_admin_health import _precompute_admin_audit_all
    return _tracked_run("precompute_admin_audit_all", _precompute_admin_audit_all())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180, name="app.tasks.precompute_admin_link_rate")
def precompute_admin_link_rate(self):
    """Precompute /api/admin/prediction-markets/link-rate into Redis (L2-90)."""
    from app.tasks.precompute_admin_health import _precompute_admin_link_rate
    return _tracked_run("precompute_admin_link_rate", _precompute_admin_link_rate())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180, name="app.tasks.guess_daily_maintenance")
def guess_daily_maintenance(self):
    """Sweep >30d /guess editions & group entries and pre-freeze today's PT pack (#12619, 443: A)."""
    from app.tasks.guess_daily import run_guess_daily_maintenance
    return _tracked_run("guess_daily_maintenance", run_guess_daily_maintenance())


@celery_app.task(bind=True, soft_time_limit=840, time_limit=900, name="app.tasks.play_guess_bots")
def play_guess_bots(self):
    """Have each AI bot that has no game yet play today's PT /guess cards, under $1 a night (#15273)."""
    from app.tasks.guess_bots import run_play_guess_bots
    return _tracked_run("play_guess_bots", run_play_guess_bots())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180, name="app.tasks.precheck_tomorrow_guess_daily")
def precheck_tomorrow_guess_daily(self):
    """Verify tomorrow's PT /guess set against live markets the night before and alert on any short step."""
    from app.tasks.guess_daily import run_precheck_tomorrow_guess_daily
    return _tracked_run("precheck_tomorrow_guess_daily", run_precheck_tomorrow_guess_daily())


@celery_app.task(bind=True, soft_time_limit=3600, time_limit=3660, name="app.tasks.write_guess_daily_cards")
def write_guess_daily_cards(self):
    """Write and stage tomorrow's PT /guess daily card draft (#14482, 574: A)."""
    from app.tasks.guess_daily import run_write_guess_daily_cards
    return _tracked_run("write_guess_daily_cards", run_write_guess_daily_cards())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180, name="app.tasks.compute_guess_return_forecast")
def compute_guess_return_forecast(self):
    """Compute tomorrow's /guess return forecast rules + signed-in user scores (#14564)."""
    from app.tasks.guess_daily import run_compute_guess_return_forecast
    return _tracked_run("compute_guess_return_forecast", run_compute_guess_return_forecast())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180, name="app.tasks.grade_guess_return_forecast")
def grade_guess_return_forecast(self):
    """Morning grade of /guess return forecast vs plain return rate (#14564)."""
    from app.tasks.guess_daily import run_grade_guess_return_forecast
    return _tracked_run("grade_guess_return_forecast", run_grade_guess_return_forecast())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180, name="app.tasks.refresh_guess_rodeo_cards")
def refresh_guess_rodeo_cards(self):
    """Refresh curated Stage 2 Rodeo card bank from open Discover-profiled markets (#14919, 671: A)."""
    from app.tasks.guess_daily import run_refresh_guess_rodeo_cards
    return _tracked_run("refresh_guess_rodeo_cards", run_refresh_guess_rodeo_cards())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180, name="app.tasks.check_strongest_model_updates")
def check_strongest_model_updates(self):
    """Weekly Anthropic model-list watch opening one non-repeating issue per newer release (#15015, 684: A)."""
    from app.tasks.check_strongest_model import run_check_strongest_model_updates
    return _tracked_run("check_strongest_model_updates", run_check_strongest_model_updates())


@celery_app.task(bind=True, soft_time_limit=60, time_limit=90, name="app.tasks.refresh_guess_bet_check_yes_pct")
def refresh_guess_bet_check_yes_pct(self):
    """Refresh 30-day bet_check_yes share in Redis off the /api/guess/today request path (#15228, 725: D)."""
    from app.utils.guess_bet_check import run_refresh_bet_check_yes_pct
    return _tracked_run("refresh_guess_bet_check_yes_pct", run_refresh_bet_check_yes_pct())


@celery_app.task(bind=True, soft_time_limit=120, time_limit=180, name="app.tasks.precompute_admin_matured_linkage")
def precompute_admin_matured_linkage(self):
    """Precompute the matured-linkage metric into Redis (Queue #220/221 Item 2)."""
    from app.tasks.precompute_admin_health import _precompute_admin_matured_linkage
    return _tracked_run("precompute_admin_matured_linkage", _precompute_admin_matured_linkage())


@celery_app.task(bind=True, soft_time_limit=600, time_limit=660, name="app.tasks.precompute_backfill_winners_status")
def precompute_backfill_winners_status(self):
    """Precompute backfill-winners/status response and cache in Redis (daily 10:35 UTC, #10090)."""
    from app.tasks.precompute_backfill_winners_status import _precompute_backfill_winners_status
    return _tracked_run("precompute_backfill_winners_status", _precompute_backfill_winners_status())


@celery_app.task(bind=True, soft_time_limit=280, time_limit=300, name="app.tasks.precompute_backfill_progress")
def precompute_backfill_progress(self):
    """Precompute backfill-progress heavy census (density + June ledger) — #179/#1052."""
    from app.tasks.precompute_backfill_progress import _precompute_backfill_progress
    return _tracked_run("precompute_backfill_progress", _precompute_backfill_progress())


@celery_app.task(bind=True, soft_time_limit=280, time_limit=300, name="app.tasks.backfill_combat_wps")
def backfill_combat_wps(self, limit: int = 500, dry_run: bool = False):
    """Combat-targeted oldest-first WPS backfill — reaches the settled-fight tail (#178)."""
    from app.tasks.backfill_combat_wps import _backfill_combat_wps
    return _tracked_run("backfill_combat_wps", _backfill_combat_wps(limit=limit, dry_run=dry_run))


@celery_app.task(name="app.tasks.heartbeat")
def heartbeat():
    """Write a heartbeat timestamp to Redis for health monitoring."""
    from datetime import datetime, timezone
    from app.tasks.redis_state import get_redis_client
    from app.utils.heartbeat import ping_heartbeat
    try:
        r = get_redis_client()
        r.set("bainluck:heartbeat", datetime.now(timezone.utc).isoformat(), ex=300)
        ping_heartbeat("HEARTBEAT_URL_CELERY_REALTIME")
        return {"status": "ok"}
    except Exception as e:
        return {"status": "error", "error": str(e)}


@celery_app.task(name="app.tasks.transition_event_statuses")
def transition_event_statuses():
    """Transition event statuses based on commence_time (no API calls needed).

    Fixes the circular dependency where status='live' is required by ESPN/StatPal/
    prediction market tasks, but was only set by Odds API polling which may be
    throttled by quota conservation or adaptive slowdown.

    Runs every 60s on the realtime queue:
    - scheduled → live: when commence_time <= now
    - live → closed: when commence_time + max_sport_duration has passed and no
      recent data updates (staleness fallback)
    """
    from app.tasks.espn_sync import _transition_event_statuses_impl
    return _tracked_run("transition_statuses", _transition_event_statuses_impl())


@celery_app.task(name="app.tasks.revive_retired_future_starts")
def revive_retired_future_starts():
    """Give back a #5532-retired row whose start has moved into the future (#7260).

    ``voided`` is terminal and absorbing, so when a real schedule source later
    corrects a `commence_time` that was minted as an ingest clock (#4590), the
    correction lands on a row no reader can reach. 135 upcoming games — the NHL's
    whole opening week among them — are absent from the site for this reason.

    Deliberately its own beat rather than an arm of `transition_event_statuses`:
    the population moves on the timescale of schedule corrections, not seconds.
    See `_revive_retired_future_starts_impl` for why, and for the two fences
    (the backup-table scope and the twin screen) that bound it.
    """
    from app.tasks.espn_sync import _revive_retired_future_starts_impl
    return _tracked_run(
        "revive_retired_future_starts", _revive_retired_future_starts_impl()
    )


# =============================================================================
# Beat schedule
# =============================================================================


def _futures_categories_warm_minutes() -> int:
    """The `warm-futures-categories` cadence, in whole minutes.

    LAT-P137. A one-line indirection so the beat entry below spells a DERIVED
    period (`futures_categories_warm.warm_period_minutes()`, computed from the
    tier's own stale-serve ceiling) instead of a literal that can fall out of
    step with the contract it exists to cover. Kept as a named function rather
    than an inline import so the beat entry reads as a schedule rather than as
    an import statement.
    """
    from app.tasks.futures_categories_warm import warm_period_minutes

    return warm_period_minutes()


def _tag_counts_warm_minutes() -> int:
    """The `warm-tag-counts` cadence, in whole minutes.

    #4920. Same one-line indirection as `_futures_categories_warm_minutes`
    above, and for the same reason: the beat spells a period DERIVED from the
    slot's own freshness TTL rather than a literal that can drift out of step
    with the contract it covers.
    """
    from app.tasks.tag_counts_warm import warm_period_minutes

    return warm_period_minutes()


@celery_app.task(name="app.tasks.deliver_activitykit_updates", soft_time_limit=150,
                 time_limit=180, max_retries=0)
def deliver_activitykit_updates():
    """One default-off, serialized page of suspended-phone updates (#10542)."""
    from app.tasks.activitykit_runtime import run_activitykit_runtime

    result = run_async(run_activitykit_runtime())
    if result["terminal"] in {"failed", "partial"}:
        logger.warning("ActivityKit runtime incomplete: %s", result)
        raise RuntimeError("ActivityKit runtime incomplete")
    return result


@celery_app.task(name="app.tasks.deliver_activitykit_starts", soft_time_limit=60,
                 time_limit=90, max_retries=0)
def deliver_activitykit_starts():
    """One default-off sweep of kickoff Live Activity start pushes (#13052 / 254-A)."""
    from app.tasks.activitykit_start import run_activitykit_start_dispatch
    from app.utils.task_verdict import FAILED, PARTIAL, verdict_for

    result = _tracked_run("deliver_activitykit_starts", run_activitykit_start_dispatch())
    verdict = verdict_for("deliver_activitykit_starts", result)
    if verdict.verdict in {FAILED, PARTIAL} or (
        isinstance(result, dict) and result.get("terminal") in {"failed", "partial"}
    ):
        logger.warning(
            "ActivityKit start dispatch incomplete (%s): %s",
            verdict.reason,
            result,
        )
        raise RuntimeError(f"ActivityKit start dispatch incomplete ({verdict.reason})")
    return result


@celery_app.task(name="app.tasks.deliver_game_alerts", soft_time_limit=60,
                 time_limit=90, max_retries=0)
def deliver_game_alerts():
    """One default-off sweep of 1.0.8 plain APNs game alerts (#13081 / 258-261: A)."""
    from app.tasks.game_alerts import run_game_alerts_dispatch

    result = run_async(run_game_alerts_dispatch())
    if result["terminal"] in {"failed", "partial"}:
        logger.warning("Game alerts dispatch incomplete: %s", result)
        raise RuntimeError("Game alerts dispatch incomplete")
    return result


@celery_app.task(name="app.tasks.purge_expired_appclip_devices", soft_time_limit=30,
                 time_limit=45, max_retries=0)
def purge_expired_appclip_devices():
    """Hourly clean-up of expired 8-hour App Clip device rows (#13081, #13079)."""
    from app.tasks.game_alerts import run_purge_expired_appclip_devices

    result = run_async(run_purge_expired_appclip_devices())
    if result["terminal"] in {"failed", "partial"}:
        logger.warning("App Clip device purge incomplete: %s", result)
        raise RuntimeError("App Clip device purge incomplete")
    return result


@celery_app.task(name="app.tasks.probe_live_tennis_scores", soft_time_limit=45,
                 time_limit=60, max_retries=0)
def probe_live_tennis_scores():
    """Read-only 15-minute coverage probe of livetennisapi.com (#13000 / 257: B).

    Off when LIVE_TENNIS_API_KEY is unset; never writes DB rows or reader data.
    """
    from app.tasks.live_tennis_probe import run_live_tennis_probe

    return run_async(run_live_tennis_probe())


@celery_app.task(
    name="app.tasks.retry_provider_account_deletions",
    soft_time_limit=220,
    time_limit=240,
)
def retry_provider_account_deletions():
    """Retry deferred Apple grant revocations and Firebase identity deletions (#15370)."""
    from app.routes.auth import retry_pending_deletions

    return _tracked_run("retry_provider_account_deletions", retry_pending_deletions())


celery_app.conf.beat_schedule = {
    "retry-provider-account-deletions": {
        "task": "app.tasks.retry_provider_account_deletions",
        # 5-minute cadence avoiding the 10:31-10:44 UTC settlement-sweep window
        # and keeping the background interval floor unchanged (#15370).
        "schedule": crontab(minute="2,7,12,17,22,27,47,52,57"),
        "options": {"queue": "background", "expires": 290},
    },
    "activitykit-runtime": {
        # #10542 step 5: 15 s beat so pinned Live Activities read ESPN and push
        # score changes within ~15 s instead of waiting behind the 60 s full-slate
        # sync + 30 s sweep. When scanned == 0 (no active Live Activities), the
        # task exits in ~0.2 s with zero ESPN calls.
        "task": "app.tasks.deliver_activitykit_updates",
        "schedule": 15.0,
        "options": {"queue": "realtime", "expires": 12},
    },
    "activitykit-start-push": {
        "task": "app.tasks.deliver_activitykit_starts",
        "schedule": 30.0,
        "options": {"queue": "realtime", "expires": 25},
    },
    "game-alerts-push": {
        # #13081 (Rulings 258-261: A): default-off plain APNs game alerts
        # (Starts, Close Late, Final). Zero DB/HTTP I/O while GAME_ALERTS_PUSH_ENABLED != true.
        "task": "app.tasks.deliver_game_alerts",
        "schedule": 30.0,
        "options": {"queue": "realtime", "expires": 25},
    },
    "purge-expired-appclip-devices": {
        # #13081 / #13079: delete App Clip push_devices rows older than Apple's 8h ephemeral window.
        "task": "app.tasks.purge_expired_appclip_devices",
        "schedule": crontab(minute=17),
        "options": {"queue": "realtime", "expires": 3000},
    },
    "probe-live-tennis-scores": {
        # #13000 (Ruling 257: B): read-only coverage probe of livetennisapi.com,
        # off when LIVE_TENNIS_API_KEY is unset, capped at <=96 requests/day.
        # Runs on realtime (same `bainluck` app as LIVE_TENNIS_API_KEY, <1 ms
        # when disabled, 1 read-only GET every 15 min when enabled) at :03/:18/:33/:48.
        "task": "app.tasks.probe_live_tennis_scores",
        "schedule": crontab(minute="3,18,33,48"),
        "options": {"queue": "realtime", "expires": 840},
    },
    "poll-odds-adaptive": {
        "task": "app.tasks.poll_all_odds",
        "schedule": 30.0,
    },
    "poll-datagolf-inplay": {
        # #144: dedicated ~90s in-play golf poll. Decoupled from poll_all_odds
        # (whose tick rate — bounded by live ball-sports — throttled the L2-66
        # piggyback to ~5min in the golf-only summer window). Self-gates on a
        # Redis schedule-window flag so it's a single Redis check off-tournament
        # (near-zero cost). Realtime queue for the fast cadence.
        "task": "app.tasks.poll_datagolf_inplay",
        "schedule": 90.0,
    },
    "refresh-open-commentary": {
        # Same-day live feature (2026-07-19): AI commentary box for The Open
        # Championship. Self-gates on the golf in-play window (cheap Redis skip
        # off-tournament) and generates only while The Open is LIVE — one OpenAI
        # call per run, at most. Background queue (runs the full golf aggregation).
        "task": "app.tasks.refresh_open_commentary",
        # C-1 (2026-11-06) did NOT take B-7's July-only gate here: a month-gated
        # crontab is counted by the settlement sweep's minute census as twenty
        # fires an hour all year, and the run already exits on a cheap Redis
        # read outside The Open. Stays an interval beat.
        "schedule": 180.0,
        "options": {"queue": "background"},
    },
    "refresh-oscars-previews": {
        # #3322: the six category previews on GET /api/oscars are written here
        # instead of on the request path, where they cost 10.83s and parked the
        # event loop for every other request on the same worker process. Hourly,
        # published with a 2h TTL so a stopped beat clears the previews rather
        # than leaving text quoting a probability the page no longer shows.
        # Self-gates on DATA (no major categories => no OpenAI call), so it costs
        # one query when the markets are gone. Background queue: it runs the full
        # Oscars aggregation and then talks to OpenAI.
        #
        # CRONTAB, NOT AN INTERVAL, and that is the guard's ruling rather than a
        # preference: `test_the_unavoidable_background_floor_is_named_and_has_not
        # _grown` holds that an interval beat slower than 180s is not a continuous
        # floor and must be reasoned about as a CO-FIRE — visible to the census
        # that protects the settlement sweep's window. All five existing interval
        # background beats are <=180s; an hourly one is a different animal.
        # :07 because it is one of the 14 minutes carrying ZERO background crontab
        # beats, it is clear of the sweep's 10:31+13m window, and it is outside
        # the :28-:47 accuracy-page rebuild window.
        "task": "app.tasks.refresh_oscars_previews",
        "schedule": crontab(minute="7"),
        "options": {"queue": "background"},
    },
    "poll-mlb-pregame": {
        # MLB-only pre-game tier (issue #892): fills the T-48h..T-2h dark
        # window the 6h-lookahead main loop misses. Self-gates (quota guard,
        # main-loop-active check, no-games check) so most fires are cheap skips.
        "task": "app.tasks.poll_mlb_pregame",
        "schedule": crontab(minute="*/30"),
    },
    "sync-sports-hourly": {
        "task": "app.tasks.sync_sports",
        "schedule": crontab(minute=0),
    },
    "discover-new-events": {
        "task": "app.tasks.discover_events",
        "schedule": crontab(minute="5,35"),  # Every 30 min (was 15)
    },
    "compute-gei-batch": {
        "task": "app.tasks.compute_gei_batch",
        "schedule": crontab(minute="*/30"),  # Every 30 min (was 10)
        "kwargs": {"limit": 50},
    },
    "compute-gei-percentiles-hourly": {
        "task": "app.tasks.compute_gei_percentiles",
        # C-1 / B-15 (worker audit 2026-11-06): daily at 06:05 UTC — the key
        # name predates it and is kept so the beat history stays one series.
        # The thresholds are stored rows, not a TTL'd cache, so nothing goes
        # dark between runs; EI percentile badges can be up to 24 h old.
        "schedule": crontab(minute=5, hour=6),
    },
    "poll-futures-every-4h": {
        "task": "app.tasks.poll_futures_odds",
        # Direction 215 (Nov 16 2026): every 4 h -> hourly. Futures were 0.2%
        # of credits (792 in 7 days); hourly is ~4x that, still under 1%.
        "schedule": crontab(minute=30),
    },
    "poll-kalshi": {
        "task": "app.tasks.poll_kalshi_markets",
        "schedule": crontab(minute=45, hour="*/2"),  # Every 2 hours — markets created days ahead, pricing appears day-of
        # #1609 moved this to `heavy` (320.2s p50). Stated LITERALLY rather than
        # left to the post-schedule loop — see the literal-vs-effective note on
        # that loop.
        "options": {"queue": "heavy"},
    },
    "refresh-dated-fixture-starts": {
        # #3562 / CERT-2087.
        #
        # `:07` on ODD hours was chosen by RUNNING the minute census over the
        # assembled schedule (CERT-418's lesson, same method as the StatPal
        # stampers below), not by reading the file: of 157 beat entries, `:07`
        # and `:09` are the only minutes carrying ZERO other crontab fires, and
        # the neighbours I would otherwise have picked are crowded — `:15` has
        # 15 entries (8 of them `background` on an even hour) and `:45` is
        # `poll-kalshi` itself.
        #
        # ODD hours, so this lands 22 minutes after each even-hour `:45` poll:
        # that poll's p50 is 320 s, so its discovery pass is long finished and
        # the two venue readers never hold the Kalshi rate limit at once. `:07`
        # also clears its two `heavy` neighbours by a wide margin —
        # `refresh-linked-game-books-hourly` at `:20` and the price refresh at
        # `:50`.
        #
        # `heavy`, for the reason `refresh-linked-game-books-hourly` states
        # beside itself: `background` has ~one effective slot for ~40 beats and
        # is the subject of `app/utils/typeahead_beat_budget.py`. This is the
        # same SHAPE as that sibling — a bounded per-SERIES venue re-read — so
        # it belongs on the same queue and answers to the same budget.
        # `heavy` is where `poll_kalshi_markets` also lives, and that is NOT a
        # contradiction of what this task exists to escape: the failure was
        # being INSIDE the poll (behind its new-first tail and its post-loop
        # deadline), not being scheduled near it. `concurrency=2` and a slot
        # 22 minutes clear keep them from queueing behind one another.
        #
        # Every 2 h is enough. A published start does not drift once it exists;
        # only a venue revision (rain delay, order-of-play reshuffle) moves it.
        # 25 series a run, most-stale-first inside a 21-day horizon, is a
        # rotation rather than a cap.
        "task": "app.tasks.refresh_dated_fixture_starts",
        "schedule": crontab(minute=7, hour="1-23/2"),
        "options": {"queue": "heavy"},
    },
    "check-kalshi-freshness-daily": {
        "task": "app.tasks.check_kalshi_freshness",
        "schedule": crontab(minute=0, hour=9),  # Daily at 9:00 AM UTC — alert if no updates in 24h
        "options": {"queue": "background"},
    },
    "run-freshness-watchdog": {
        # #995 NEVER-AGAIN: creates-specific freshness + poll phase-heartbeat.
        # Every 10 min so a 10-min event-loop-block heartbeat has resolution;
        # both checks are cheap (2 indexed MAX queries + a few Redis reads).
        "task": "app.tasks.run_freshness_watchdog",
        "schedule": crontab(minute="*/10"),
        "options": {"queue": "background"},
    },
    "poll-polymarket-hourly": {
        "task": "app.tasks.poll_polymarket_markets",
        "schedule": crontab(minute=15),
    },
    "refresh-stale-futures-prices-hourly": {
        # #2199. Runs at :50 — after both discovery polls have had their turn, so
        # this sweeps what they could not reach rather than racing them for the
        # same rows. Hourly matches the 6h staleness window with margin: a market
        # has six chances to be refreshed before it can breach.
        #
        # `heavy`, NOT `background`, and stated literally rather than left to the
        # post-schedule loop. Its 420s wall budget makes it exactly the
        # multi-minute beat the standing background note forbids: that queue has
        # ~one effective slot for ~40 beats, so a task like this does not share
        # it, it closes it. Heavy is the 600s-class isolation lane; the hourly
        # precompute there fires at :15 and cannot collide with :50.
        "task": "app.tasks.refresh_stale_futures_prices",
        "schedule": crontab(minute=50),
        "options": {"queue": "heavy"},
    },
    "refresh-shown-futures-prices": {
        # Decision 170 / 188: the markets pages can show, re-read every ~15 min
        # (see `SHOWN_REFRESH_BEAT_MINUTES`). `heavy`, literally, for the hourly
        # entry's reason: same writer, same venue reads.
        "task": "app.tasks.refresh_shown_futures_prices",
        "schedule": crontab(minute=",".join(str(m) for m in SHOWN_REFRESH_BEAT_MINUTES)),
        "options": {"queue": "heavy"},
    },
    # #3879. Hourly at :08, the served long tail the three other price rails
    # cannot address. `heavy` for the standing reason and stated as a literal so
    # `test_heavy_beat_literals_match_their_effective_queue` can read it: its
    # wall budget is 200s and background has ~one effective slot for ~40 beats.
    #
    # `:08` is chosen against the WHOLE heavy queue rather than against the
    # rails it is related to. Its heavy neighbours are `:05`
    # (match-prediction-markets) and `:12` (matching-reconciliation), which is
    # the ordinary spacing on this lane, and it is 7 minutes clear of the Gamma
    # discovery poll at `:15`, 30 after the Polymarket book refresh at `:38` and
    # 18 after the price sweep at `:50` — so no two Gamma readers hold the rate
    # limit at once. `test_schedule_sentinel_wiring` is what actually checks
    # this; the paragraph is why, not the proof.
    "refresh-stale-polymarket-conditions-hourly": {
        "task": "app.tasks.refresh_stale_polymarket_conditions",
        "schedule": crontab(minute=8),
        "options": {"queue": "heavy"},
    },
    # #11929 PR-A. The settled-market venue history backfill, every 15 minutes.
    # Dark unless `VENUE_GAP_BACKFILL_ENABLED` is set on bainluck-heavy; off, a
    # tick returns before Redis, the database or the venue. `heavy` as a
    # literal, because heavy is where it is routed (HEAVY_TASKS). Minutes
    # 1/16/31/46 are unshared on heavy. Its wall budget (default 600 s, max
    # 720 s) plus the 15-minute lease mean a run never laps the next. Expiry
    # comes from `apply_heavy_beat_expires` (900 s).
    "backfill-venue-history-gaps": {
        "task": "app.tasks.backfill_venue_history_gaps",
        "schedule": crontab(minute="1,16,31,46"),
        "options": {"queue": "heavy"},
    },
    # #3518/#3569. Hourly at :20, deliberately between the Kalshi poll (:45 every
    # 2h) and the price refresh (:50), so a run never shares a slot with either.
    #
    # `heavy` and not `background` for the standing reason: its wall budget is
    # 240s and background has ~one effective slot for ~40 beats. It is far
    # cheaper than the :50 resident it sits beside — one request per SERIES (62
    # on 2026-09-06) rather than one per market (415) — and the two cannot
    # collide at :20 vs :50.
    "refresh-linked-game-books-hourly": {
        "task": "app.tasks.refresh_linked_game_books",
        "schedule": crontab(minute=20),
        "options": {"queue": "heavy"},
    },
    # #3613, the Polymarket twin of the entry above.
    #
    # `:38` is chosen against the WHOLE heavy queue, not against the readers it
    # is obviously related to. `:35` was the first choice and it collided twice
    # — `precompute-backfill-winners-status` (hourly `:35`) and
    # `match-prediction-markets` (`:05/:20/:35/:50`) — which
    # `test_schedule_sentinel_wiring` caught and a "clear of the other Gamma
    # readers" argument never would have. `:38` is unoccupied by any heavy
    # sibling: 3 min after the winners-status job, 12 before the price refresh
    # at `:50`, 18 clear of the Kalshi twin at `:20`, and 23 after the `:15`
    # Gamma discovery poll — so the two Gamma readers never hold the rate limit
    # at once.
    #
    # `heavy` for the reason the sibling states: `background` has ~one effective
    # slot for ~40 beats, and this is the same SHAPE — a bounded, batched venue
    # re-read of rows we already hold.
    "refresh-linked-polymarket-books-hourly": {
        "task": "app.tasks.refresh_linked_polymarket_books",
        "schedule": crontab(minute=38),
        "options": {"queue": "heavy"},
    },
    # #6758. :26 — after the :15 discovery poll's 420s budget has closed and
    # before the :38 linked-books pass, so no two Gamma readers overlap and this
    # never shares a writer transaction with the poll it borrows its writer from.
    "recover-sunk-polymarket-events-hourly": {
        "task": "app.tasks.recover_sunk_polymarket_events",
        "schedule": crontab(minute=26),
        "options": {"queue": "heavy"},
    },
    # #3017. Every 5 minutes: the whole point is the gap between the venue
    # saying "ended" and our page still saying LIVE, so an hourly slot would
    # spend most of the window this closes. Cheap — one indexed read and, only
    # when an anchor-less Polymarket row is live, one Gamma call per 100 ids
    # (~10 ids on a busy morning). `heavy` for the sibling's reason: a bounded,
    # batched venue re-read of rows we already hold, which `background`'s one
    # effective slot cannot absorb at this cadence.
    "suspend-venue-ended-events": {
        "task": "app.tasks.suspend_venue_ended_events",
        "schedule": crontab(minute="*/5"),
        "options": {"queue": "heavy"},
    },
    # #9418. Every 5 minutes, offset from the sibling above: a start the venue
    # moves on the morning has to reach the row before the row goes live on the
    # old one, and before the unobserved-tennis clock (start + 3.5h) suspends a
    # match that began late. Cheap for the same reason — one indexed read and one
    # Gamma call per 100 ids over the Polymarket-dated rows inside a day.
    "refresh-polymarket-fixture-starts": {
        "task": "app.tasks.refresh_polymarket_fixture_starts",
        "schedule": crontab(minute="2-59/5"),
        "options": {"queue": "heavy"},
    },
    # UX-P139. Every 10 minutes, and it is cheap because the register bounds
    # it: ~11 Gamma calls for the whole US Open. The hourly scan above cannot
    # reach these markets reliably (offset-2000 cap + rotating cursor), and the
    # bracket grid is 336 of them.
    "refresh-registered-tournament-prices": {
        "task": "app.tasks.refresh_registered_tournament_prices",
        "schedule": crontab(minute="*/10"),
        "options": {"queue": "background"},
    },
    # UX-P139 item 9. Two ESPN scoreboard requests; the route only ever reads
    # what this writes, so no request pays a third-party round trip.
    "sync-tournament-results": {
        "task": "app.tasks.sync_tournament_results",
        "schedule": 180.0,
        # #16744: expire stale 3-min ticks so overloaded background never stacks them.
        "options": {"queue": "background", "expires": 180},
    },
    # Q426. A first-round market can be listed at any hour, and the gap between
    # it being listed and the card showing a number is time the reader spends
    # looking at a blank fixture. Cheap by construction — one indexed query
    # bounded by an explicit series list, then pure in-memory resolution over a
    # few hundred candidates, and no third-party call at all.
    #
    # A CRONTAB, NOT AN INTERVAL, AND THAT IS DELIBERATE. `300.0` here would
    # have joined `BACKGROUND_INTERVAL_FLOOR` — the background beats that fire
    # on a fixed period, which the settlement sweep shares its slot with no
    # matter where it is placed. That set's own rule is `period <= 180.0`: a
    # slower beat is not a continuous floor and must be reasoned about as a
    # discrete co-fire rather than absorbed into "unavoidable anyway".
    #
    # `*/10` RATHER THAN `*/5`, MEASURED NOT ASSUMED. Census over the hour-10
    # window the sweep occupies (10:31 + 13 min), run three ways: baseline
    # **13** fires, `*/10` → **14**, `*/5` → **15**. Five minutes buys a reader
    # nothing here — main-draw markets list hours ahead of the match — and it
    # costs the sweep a second fire inside its own run window. `*/10` also
    # matches `refresh-registered-tournament-prices` exactly, so tournament
    # upkeep reads as one cadence instead of two.
    "link-tournament-matchups": {
        "task": "app.tasks.link_tournament_matchups",
        "schedule": crontab(minute="*/10"),
        "options": {"queue": "background"},
    },
    "enrich-events-hourly": {
        "task": "app.tasks.enrich_events_metadata",
        "schedule": crontab(minute=20),
        "kwargs": {"limit": 50},
    },
    "sync-espn-live": {
        "task": "app.tasks.sync_espn_live_events",
        "schedule": 60.0,
    },
    # THE SPORT `sync-espn-live` NEVER COVERED (lane1/057 STEP 0).
    #
    # A CRONTAB, NOT AN INTERVAL, for the reason `link-tournament-matchups`
    # states three entries below: a numeric schedule joins
    # `BACKGROUND_INTERVAL_FLOOR`, the continuous floor the settlement sweep
    # shares its slot with wherever it is placed. This is tournament upkeep —
    # discrete, bounded, and reasonable to reason about as a co-fire.
    #
    # `*/5`, and the cadence is argued rather than copied. The defect it closes
    # persists for HOURS unattended (Bergs v Taberner carried a phantom
    # completion from 02:40Z to past 21:00Z), and the standing bar is that
    # nothing the authority knows about is wrong for more than an hour — so five
    # minutes is not a latency requirement, it is a wide margin under one. It is
    # slower than `tournament_slate`'s three-minute read of the same scoreboard
    # ON PURPOSE: the slate renders the live card, so it wants the tighter
    # rhythm, while this writes the durable row and wants the cheaper one.
    #
    # 🔴 #4469 (lane1/217, 2026-09-09): the paragraph above argued `*/5` and the
    # entry shipped `*/10`, both in the SAME commit (`9a6a014c`) — a slip, not a
    # second decision, so the cadence is now what its own argument says. It was
    # reader-visible: live/122 sampled event 15307447 over 95 polls and measured
    # the score stamp at 483 s median / 629 s max against the price's 8.4 s,
    # while the hero probability moved four times and the score never did. The
    # 629 s max is this crontab plus runtime; `*/5` halves the ceiling it sets.
    # The comparison to `tournament_slate` above still holds — 5 min is still
    # slower than its 3 min read, which remains the deliberate part.
    "sync-tennis-from-espn": {
        "task": "app.tasks.sync_tennis_from_espn",
        "schedule": crontab(minute="*/5"),
        "options": {"queue": "background"},
    },
    "backfill-team-logos": {
        "task": "app.tasks.backfill_team_logos",
        "schedule": crontab(minute=15, hour="*/6"),
    },
    # #13241: refresh college basketball Team.current_record from ESPN's v2
    # standings endpoint every 2 hours (2 HTTP GETs, existing teams by espn_id
    # only). Minute :23 avoids the :31-:44 settlement sweep window and even
    # minutes on `background`.
    "sync-espn-standings-records": {
        "task": "app.tasks.sync_espn_standings_records",
        "schedule": crontab(minute=23, hour="*/2"),
        "options": {"queue": "background"},
    },
    "heartbeat": {
        "task": "app.tasks.heartbeat",
        "schedule": 60.0,
    },
    "transition-event-statuses": {
        "task": "app.tasks.transition_event_statuses",
        "schedule": 60.0,
    },
    # #7260 — every 10 min. Sized on what it watches: a `commence_time`
    # correction arriving from a schedule source, which is hours-scale. Cheap
    # when idle (one `to_regclass` plus one indexed recall that returns nothing
    # once the backlog is drained) and it must not sit on the 60s realtime beat.
    #
    # A CRONTAB AND NOT A FLOAT INTERVAL, which is a real distinction on this
    # queue and not a spelling. `test_the_unavoidable_background_floor_is_named_
    # and_has_not_grown` declares the interval beats that `background` can never
    # avoid and holds them to <=180 s: an interval beat is a CONTINUOUS FLOOR the
    # settlement sweep shares its slot with, so a 600 s float would have joined
    # that floor while failing its own 180 s test. At `*/10` this is a co-fire
    # instead — enumerable at known minutes, counted by the sweep's window
    # census rather than smeared across every minute of the hour.
    #
    # THE MINUTES DODGE THE SETTLEMENT SWEEP'S WINDOW rather than raising its
    # ceiling. `settlement-capture-sweep-nightly` fires 10:31 and holds a slot
    # for `SWEEP_DEADLINE_S`, so minutes 31-44 are protected and a plain `*/10`
    # put a fire at :40 — taking the measured co-fire count from 18 to 19. That
    # ceiling is declared "re-derive, do not increment" (#1910), and the honest
    # reading is that this beat has no reason to want :40: 0/10/20/30/45/55 is
    # the same ~10 min cadence (max gap 15) entirely outside the window, so the
    # census is left at 18 and nothing is spent.
    "revive-retired-future-starts": {
        "task": "app.tasks.revive_retired_future_starts",
        # C-1 (2026-11-06) did NOT take B-11's 6/h -> 2/h here: the arm's
        # ~10-minute cadence and its dodge of the settlement sweep's :31-:44
        # window are both pinned by #7260's tests, and 2/h breaks both.
        "schedule": crontab(minute="0,10,20,30,45,55"),
    },
    "match-prediction-markets": {
        "task": "app.tasks.match_prediction_markets",
        "schedule": crontab(minute="5,20,35,50"),  # Every 15 min — link new markets ASAP
        "kwargs": {"limit": 500},
        # #1609 moved this to `heavy` (337.4s p50 / 699.4s p95 — 77.7% of one
        # background slot at p95, the single biggest starver). Stated LITERALLY.
        "options": {"queue": "heavy"},
    },
    "matching-reconciliation": {
        "task": "app.tasks.matching_reconciliation",
        # Every matching cycle, 7 minutes behind it. The matcher fires at
        # :05/:20/:35/:50 and takes 337s p50, so :12 reads a cycle that has
        # usually just finished; on a p95 run it reads the previous cycle's
        # result instead, which is a staleness of one cycle and not a
        # correctness problem for a read-only regression check.
        "schedule": crontab(minute="12,27,42,57"),
        "options": {"queue": "heavy"},
    },
    # DISABLED: replaced by worker-ws WebSocket consumer (#836/#837).
    "poll-live-prediction-markets": {
        "task": "app.tasks.poll_live_prediction_markets",
        "schedule": 120.0,  # Every 2 minutes — covers live + upcoming (3h) games
    },
    # #10090 — every shown Kalshi/Polymarket market the sockets do not carry,
    # every 30 s. Dark unless `VENUE_POLL_30S_ENABLED` names a venue. `expires`
    # is one period: a tick the queue held longer than that is stale by
    # definition, and single-flight already declines a lapping one.
    "poll-venue-prices-30s": {
        "task": "app.tasks.poll_venue_prices_30s",
        "schedule": 30.0,
        "options": {"expires": 30},
    },
    # #10090 — the Polymarket long tail (open tokened markets the socket does
    # not carry under its scope) off CLOB token books. Dark unless
    # `VENUE_POLL_TAIL_ENABLED` is `shadow` or on — read on bainluck-heavy,
    # which runs this queue. `heavy`, not `realtime`: a tail pass must never
    # take a slot from the live queue. Every 3 minutes, so its expiry is the
    # heavy floor (`apply_heavy_beat_expires`); its lease declines a lapping run.
    "poll-venue-prices-tail": {
        "task": "app.tasks.poll_venue_prices_tail",
        "schedule": crontab(minute="*/3"),
        "options": {"queue": "heavy"},
    },
    "sync-mlb-win-probability": {
        "task": "app.tasks.sync_mlb_win_probability",
        "schedule": 120.0,  # Every 2 minutes during MLB season
    },
    "compute-game-moments": {
        "task": "app.tasks.compute_game_moments",
        "schedule": crontab(minute=20, hour="*/2"),  # Every 2h — offline join over recently-completed MLB games
    },
    "track-statpal-usage": {
        "task": "app.tasks.track_statpal_usage",
        # C-1 / B-15 (2026-11-06): hourly at :15 (was every 15 minutes). It
        # records a DAILY request count, so four reads an hour added nothing.
        # :15 keeps one of its old minutes, which the tennis-link offset census
        # (`test_tennis_link_beat_restart_starvation_3316`) counts as a reader.
        "schedule": crontab(minute=15),
    },
    "backfill-team-links": {
        "task": "app.tasks.backfill_team_links",
        "schedule": crontab(minute=50),  # Every hour — roster matching is cheap, large backlog to clear
        "kwargs": {"limit": 2000, "use_llm": False},
    },
    # #1798 / ruling 048: the reconciliation drain the acceptance ASSUMED.
    # Runs 12 minutes before the half-hour merge sweep so an id that arrived
    # since the last cycle is reconciled into a drainable pair before the
    # ordinary drain looks. DRY-RUN until Alex rules on the apply — the census
    # and its verdict are the point of scheduling it now, because an unmeasured
    # cost cannot be called bounded.
    "reconcile-unanchored-events": {
        "task": "app.tasks.reconcile_unanchored_events",
        # C-1 / B-11 (2026-11-06): daily at 09:18 UTC. It runs with
        # apply=False — a report, 0 writes — so twice an hour bought nothing.
        "schedule": crontab(minute=18, hour=9),
        "kwargs": {"apply": False, "limit": 1000},
        "options": {"queue": "background"},
    },
    # #3811 — the #2693 twin fold, fed. The tag it depends on had no scheduled
    # writer at all, so a twin that formed at 03:03Z was still untagged 92
    # minutes later with a US Open semi-final 34 hours away.
    #
    # 30 minutes is sized against that race, not guessed: the harm window opens
    # when the SECOND row is created and closes when this next runs, so cadence
    # T bounds the double-print at T. Polymarket ingests hourly and Kalshi every
    # 2h, so hourly would only match the fastest thing that can mint a ghost;
    # 30 min is half of it. ~1,500-row indexed read, pure plan, zero writes in
    # steady state (measured: 158/158 pairs already labelled at first run).
    #
    # `:27/:57` is CENSUSED, not picked. The first draft was `:08/:38` and
    # `test_settlement_sweep_beat`'s G8 guard caught it: `:38` sits inside the
    # settlement sweep's 10:31+13m window, taking it to 18 background fires
    # against a declared ceiling of 17. That guard offers "re-derive the ceiling
    # or move the sweep" and moving is the honest half — raising a ceiling to
    # admit the thing it was measuring is #1910's failure. A per-minute census of
    # background crontab fires puts `:27` and `:57` at ZERO co-fires, the only
    # 30-min pair with none; it clears the settlement window (31-43),
    # reconcile-unanchored (`:18/:48`), and sits 3 minutes ahead of the `:00`
    # (36 fires) and `:30` (29 fires) pile-ups rather than immediately before
    # them, which is why it beats the equally-empty `:29/:59`.
    #
    # APPLY, unattended, under D51: reversible label, no deleter, prior value
    # banked into `bak_2878_twin_ghost_tags` first, and one-command undo via
    # `scripts/restore_2878_tennis_twin_ghosts.py --apply`.
    "tennis-twin-sweep": {
        "task": "app.tasks.tennis_twin_sweep",
        # C-1 (2026-11-06) did NOT halve this (B-11): 79 of 79 candidates were
        # already tagged in the audit window, but the race this sweep exists for
        # measured 92 min and `test_the_cadence_beats_the_fastest_thing_that_
        # can_mint_a_ghost` holds the longest gap at 30 min. Stays twice hourly.
        "schedule": crontab(minute="27,57"),
        "kwargs": {"apply": True, "lookback": 10, "lookahead": 5},
        "options": {"queue": "background"},
    },
    # #5896 — the soccer arm of the same fold, twice an hour on `:09/:49`.
    # Neither minute is occupied by another literal, and neither can be reached
    # by the `*/2`, `*/5`, `*/10`, `*/15`, `*/20` or `*/30` families: both are
    # odd and neither is a multiple of five. That keeps it off the `:00`/`:30`
    # pile-ups and clear of its tennis sibling (`:27/:57`) on the two-slot
    # background worker, so the two sweeps never contend.
    #
    # NOT an evenly spaced pair, and that is deliberate: `:39` sits inside the
    # settlement sweep's 13-minute run window (`:31`-`:44`), whose co-fire
    # ceiling `test_settlement_sweep_beat.py` pins at 18 with the instruction to
    # move the newcomer rather than increment the number. `:49` is the nearest
    # minute that clears the window and still leaves a half-hour cadence.
    #
    # APPLY, unattended, under D51: reversible label, no deleter, prior value
    # banked into `bak_5896_soccer_ghost_tags` first, and one-command undo via
    # `scripts/restore_5896_soccer_ghost_tags.py --apply`.
    #
    # NO `lookback`/`lookahead` HERE, DELIBERATELY. Pinning them made this entry
    # a second copy of the window, and the module's own constant was then read
    # by nothing that runs (#3813). Omitting them passes `None`, which the task
    # resolves from `DEFAULT_LOOKBACK_DAYS`/`DEFAULT_LOOKAHEAD_DAYS` —
    # `test_the_scheduled_window_is_the_modules_window` fails if either comes
    # back.
    "soccer-ghost-twin-sweep": {
        "task": "app.tasks.soccer_ghost_twin_sweep",
        # C-1 / B-11 (worker audit 2026-11-06): hourly at :09 (was :09/:49).
        # 102 of 102 candidates were already tagged in the audit window.
        "schedule": crontab(minute="9"),
        "kwargs": {"apply": True},
        "options": {"queue": "background"},
    },
    # #8547 half 2 — the MLB reschedule ghost. HOURLY at :52: reschedules are
    # episodic and a ghost only has to be caught before a reader finds it, and
    # :52 is an unused minute clear of the settlement sweep's :31-:44 window.
    # APPLY under D51 (reversible label, prior value banked). Undo:
    # `scripts/restore_8547_mlb_reschedule_ghost_tags.py --apply`. No window
    # kwargs, for the soccer entry's reason: the module owns the window.
    "mlb-reschedule-ghost-sweep": {
        "task": "app.tasks.mlb_reschedule_ghost_sweep",
        "schedule": crontab(minute="52"),
        "kwargs": {"apply": True},
        "options": {"queue": "background"},
    },
    # #11152 — the playoff game left on the schedule after its series ended
    # (the Odds API's "if necessary" NLCS Game 5, 15330460). HOURLY at :54,
    # between the MLB ghost pass (:52) and the NHL pass (:56). Reads no ESPN
    # board when the window holds no unanchored, unscored row. APPLY under D51
    # (prior status banked). Undo:
    # `scripts/restore_11152_unplayed_series_games.py --apply`.
    "unplayed-series-game-sweep": {
        "task": "app.tasks.unplayed_series_game_sweep",
        "schedule": crontab(minute="54"),
        "kwargs": {"apply": True},
        "options": {"queue": "background"},
    },
    # #9187 — the same pass for the NHL, adjacent-day arm on (the Odds API's
    # phantom second Chicago @ Vegas). HOURLY at :56, clear of the MLB pass at
    # :52 so the two never read ESPN at once. APPLY under D51; same undo:
    # `scripts/restore_8547_mlb_reschedule_ghost_tags.py --apply`.
    "nhl-adjacent-day-ghost-sweep": {
        "task": "app.tasks.nhl_adjacent_day_ghost_sweep",
        "schedule": crontab(minute="56"),
        "kwargs": {"apply": True},
        "options": {"queue": "background"},
    },
    # #5821 — the container-split fold. Undo:
    # `scripts/restore_5821_container_twin_tags.py --apply`.
    #
    # HOURLY, not half-hourly. The forward fix has taken new splits to 0–2 a
    # day, so this drains a fixed backlog rather than chasing a front, and its
    # read is the widest of the three sweeps (11,391 market rows over ±45d).
    # :27 keeps it clear of the soccer sweep's :9/:49 and of the accuracy
    # rebuild that starts at :15.
    #
    # NO `lookback`/`lookahead` HERE, DELIBERATELY — the #3813 failure, where a
    # pinned beat kwarg made this entry a second copy of the window and the
    # module's own constant was then read by nothing that runs.
    "polymarket-container-twin-sweep": {
        "task": "app.tasks.polymarket_container_twin_sweep",
        "schedule": crontab(minute="27"),
        "kwargs": {"apply": True},
        "options": {"queue": "background"},
    },
    # #8422 — the Odds API re-issued-id fold. Undo: set
    # REISSUED_TWIN_SWEEP_DISABLED, confirm a `skipped` receipt, then
    # `scripts/restore_8422_odds_api_reissued_tags.py --apply`. Hourly at :51,
    # a minute no other beat uses; its `/events` read costs no quota and is
    # skipped entirely when no same-pair block exists. #10036's look-back arm
    # reads `/scores` (2 quota per sport) only for a sport holding a past-start
    # ghost with a same-pair sibling.
    "odds-api-reissued-twin-sweep": {
        "task": "app.tasks.odds_api_reissued_twin_sweep",
        "schedule": crontab(minute="51"),
        "kwargs": {"apply": True},
        "options": {"queue": "background"},
    },
    # #7993 — the Odds API re-mint fold, hourly at :13. :13 is odd and not a
    # multiple of five, so no `*/N` family reaches it, it is no other entry's
    # literal, and it sits clear of the settlement sweep's :31-:44 window. Re-mints
    # are episodic and the listing calls cost no quota, so an hour bounds how long
    # a re-dated bout double-prints without chasing anything.
    # Undo: `scripts/restore_7993_odds_api_remint_tags.py --apply`.
    "odds-api-remint-sweep": {
        "task": "app.tasks.odds_api_remint_sweep",
        "schedule": crontab(minute="13"),
        "kwargs": {"apply": True},
        "options": {"queue": "background"},
    },
    "merge-duplicate-events": {
        "task": "app.tasks.merge_duplicate_events",
        # C-1 / B-11 (2026-11-06): hourly at :22 (was */30, and */10 before
        # that); 0 merges in the audit window. A new two-rows-for-one-game pair
        # can stay visible up to ~60 min instead of ~30 before it folds. :22 is
        # outside the nightly settlement sweep's 10:31+13m window.
        "schedule": crontab(minute=22),
        "kwargs": {"dry_run": False},
    },
    "merge-degenerate-combat-events": {
        # #175 Item 3 — self-heal the "15132461 class": degenerate home==away
        # fight events (a combat market whose matchup parsed to one competitor)
        # get folded into their real odds-registry event so the page unifies and
        # the Kalshi market repoints. Every 6h catches weekend fight-night events
        # same-day. Idempotent (skips 0/>1 real matches; never guesses).
        "task": "app.tasks.merge_degenerate_combat_events",
        "schedule": crontab(minute=25, hour="*/6"),
        "kwargs": {"dry_run": False, "limit": 500},
        "options": {"queue": "background"},
    },
    "canonicalize-entities-daily": {
        # #175 Item 1 — self-heal same-family duplicate person/team entities
        # (edition-multiplied across sport_keys). Idempotent: a clean registry
        # yields 0 merges. Census-gated so cross-family homonyms are left apart.
        # Also runs post-seed inside seed_entity_registry_impl; the two paths are
        # safe to overlap because each merge is a no-op once collapsed.
        "task": "app.tasks.canonicalize_entities",
        "schedule": crontab(minute=15, hour=8),  # Daily 08:15 UTC
        "kwargs": {"dry_run": False},
        "options": {"queue": "background"},
    },
    # Roster sync — one entry per sport (#5184). A single all-sports run is
    # ~536 ESPN team fetches at ~1s each against the task's 270s soft limit; it
    # timed out every day and rolled back every roster it had fetched. Daily
    # from 10:00 UTC (moved from 7 AM to avoid the snapshot collapse tasks),
    # staggered so each sport gets its own budget. Must cover ROSTER_SPORTS.
    "sync-rosters-nba": {
        "task": "app.tasks.sync_rosters",
        "schedule": crontab(minute=0, hour=10),
        "kwargs": {"sport_key": "basketball_nba"},
        "options": {"queue": "background"},
    },
    "sync-rosters-nfl": {
        "task": "app.tasks.sync_rosters",
        "schedule": crontab(minute=5, hour=10),
        "kwargs": {"sport_key": "americanfootball_nfl"},
        "options": {"queue": "background"},
    },
    "sync-rosters-nhl": {
        "task": "app.tasks.sync_rosters",
        "schedule": crontab(minute=20, hour=10),
        "kwargs": {"sport_key": "icehockey_nhl"},
        "options": {"queue": "background"},
    },
    "sync-rosters-mlb": {
        "task": "app.tasks.sync_rosters",
        "schedule": crontab(minute=25, hour=10),
        "kwargs": {"sport_key": "baseball_mlb"},
        "options": {"queue": "background"},
    },
    "sync-rosters-ncaab": {
        "task": "app.tasks.sync_rosters",
        "schedule": crontab(minute=45, hour=10),
        "kwargs": {"sport_key": "basketball_ncaab"},
        "options": {"queue": "background"},
    },
    "sync-rosters-ncaaf": {
        "task": "app.tasks.sync_rosters",
        "schedule": crontab(minute=50, hour=10),
        "kwargs": {"sport_key": "americanfootball_ncaaf"},
        "options": {"queue": "background"},
    },
    "sync-rosters-wnba": {
        "task": "app.tasks.sync_rosters",
        "schedule": crontab(minute=55, hour=10),
        "kwargs": {"sport_key": "basketball_wnba"},
        "options": {"queue": "background"},
    },
    "sync-rosters-mls": {
        "task": "app.tasks.sync_rosters",
        "schedule": crontab(minute=57, hour=10),
        "kwargs": {"sport_key": "soccer_usa_mls"},
        "options": {"queue": "background"},
    },
    # StatPal schedule sync — one per major sport to avoid timeout
    # (soccer returns thousands of global fixtures and overwhelms a single run)
    "sync-statpal-schedules-nba": {
        "task": "app.tasks.sync_statpal_schedules",
        "schedule": crontab(minute=0),
        "kwargs": {"sport_key": "basketball_nba"},
    },
    "sync-statpal-schedules-nhl": {
        "task": "app.tasks.sync_statpal_schedules",
        "schedule": crontab(minute=1),
        "kwargs": {"sport_key": "icehockey_nhl"},
    },
    "sync-statpal-schedules-mlb": {
        "task": "app.tasks.sync_statpal_schedules",
        "schedule": crontab(minute=2),
        "kwargs": {"sport_key": "baseball_mlb"},
    },
    "sync-statpal-schedules-nfl": {
        "task": "app.tasks.sync_statpal_schedules",
        "schedule": crontab(minute=3),
        "kwargs": {"sport_key": "americanfootball_nfl"},
    },
    "sync-statpal-injuries": {
        "task": "app.tasks.sync_statpal_injuries",
        "schedule": crontab(minute=20),  # Hourly at :20 — injuries cached with 2h TTL anyway (was every 15 min)
    },
    # `sync-statpal-live-plays` (60 s) was RETIRED 2026-09-09 by authority/083
    # under #2907: it asked `{sport}/fixtures/{id}/playbyplay`, which the venue
    # does not publish, so it wrote 0 `scoring_plays` rows in its whole life and
    # 0 of 52,346 events ever carried `statpal_plays` — while banking 632
    # successes a day. `/nfl/live-plays` is the live path and is a rewrite, not a
    # repoint (see `RETIRED_VENUE_PATHS` in `services/statpal_api.py`).
    "sync-statpal-livescores": {
        "task": "app.tasks.sync_statpal_livescores",
        "schedule": 30.0,  # Every 30 seconds — real-time scores for all live games
    },
    # `sync-statpal-rosters-daily` and `sync-statpal-team-stats-weekly` were
    # RETIRED with it, same issue, same reason: the venue publishes no teams,
    # roster, team-stats or player-stats path for any sport, so `get_teams`
    # returned `[]` every run and the roster loop it gates never iterated once.
    "sync-statpal-standings-daily": {
        "task": "app.tasks.sync_statpal_standings",
        "schedule": crontab(minute=0, hour=8),  # Daily at 8:00 AM UTC
    },
    # #975: weekly roll-up of external feature-request shakes into one digest issue
    "digest-external-feature-requests-weekly": {
        "task": "app.tasks.digest_external_feature_requests",
        "schedule": crontab(minute=0, hour=14, day_of_week=1),  # Weekly Monday 2:00 PM UTC
        "options": {"queue": "background"},
    },
    # #836 Batch 2 (SHADOW): refresh the WS-shadow-vs-current match rate for review
    "compare-ws-shadow": {
        "task": "app.tasks.compare_ws_shadow",
        "schedule": crontab(minute=20, hour="*/6"),
        "options": {"queue": "background"},
    },
    # March Madness bracket sync — disabled (season over). Re-enable in March.
    # "sync-mm-bracket": {
    #     "task": "app.tasks.sync_mm_bracket",
    #     "schedule": crontab(minute="*/15", hour="*", day_of_month="15-30", month_of_year="3,4"),
    # },
    "enrich-market-hooks": {
        "task": "app.tasks.enrich_market_hooks",
        # Feed-prioritized only; keep volume modest to avoid spending on the
        # entire open-market backlog.
        "schedule": crontab(minute=40, hour="*/6"),
        "kwargs": {"limit": 100},
    },
    "enrich-discover-llm-metadata": {
        "task": "app.tasks.enrich_discover_llm_metadata",
        # Async/cached only: enrich feed-shaped cards, never on feed request.
        "schedule": crontab(minute=10, hour="*/6"),
        "kwargs": {"limit": 125},
    },
    "enrich-snippet-angles": {
        "task": "app.tasks.enrich_snippet_angles",
        "schedule": crontab(minute=30, hour="*/6"),
        "kwargs": {"limit": 125},
        "options": {"queue": "background"},
    },
    "enrich-cu-v2-profiles": {
        "task": "app.tasks.enrich_cu_v2_profiles",
        "schedule": crontab(minute=50, hour="*/12"),
        "kwargs": {"limit": 125},
        "options": {"queue": "background"},
    },
    # "generate-discover-comparison-candidates" retired off its timer by #12372
    # (2026-11-08, #12221 Part 1 §1): replaced by the offline sibling-family proposer.
    "evaluate-discover-with-llm-daily": {
        "task": "app.tasks.evaluate_discover_with_llm",
        "schedule": crontab(minute=35, hour=9),
        "kwargs": {"limit": 50},
    },
    "snapshot-discover-ground-truth-diagnostics-daily": {
        "task": "app.tasks.snapshot_discover_ground_truth_diagnostics",
        "schedule": crontab(minute=50, hour=9),
        "kwargs": {"limit": 50},
        "options": {"queue": "background"},
    },
    # #142/RANK-2: human-label gold-set eval, snapshotted daily so tapworthy@20 /
    # boring@20 / love-recall trend over time and thin strata surface.
    "snapshot-discover-label-eval-run-daily": {
        "task": "app.tasks.snapshot_discover_label_eval_run",
        "schedule": crontab(minute=55, hour=9),
        "options": {"queue": "background"},
    },
    # #142/RANK-2: pre-ranking candidate-pool snapshot for the offline replay
    # harness (per-candidate features + served rank + score anatomy).
    "snapshot-discover-candidate-pool-daily": {
        "task": "app.tasks.snapshot_discover_candidate_pool",
        "schedule": crontab(minute=5, hour=10),
        "kwargs": {"limit": 300, "retention_days": 30},
        "options": {"queue": "background"},
    },
    # #12095 (Decide 37-B): the served Discover slate for the ranking eval
    # harness. 15:15 UTC = 7:15 AM PST (8:15 AM PDT): the opening ten Alex sees
    # in the morning, not a 4 AM deck. Inert unless RANKING_SNAPSHOTS is on.
    "score-fun-night": {
        # 00:20 or 01:20 Pacific. Never before the day being scored has closed.
        "task": "app.tasks.score_fun_night",
        "schedule": crontab(minute=20, hour=8),
        "options": {"queue": "background"},
    },
    "snapshot-ranking-slate-daily": {
        "task": "app.tasks.snapshot_ranking_slate",
        "schedule": crontab(minute=15, hour=15),
        "options": {"queue": "background"},
    },
    # #12108 PR 1: the served-blend recording gauge (coverage + growth) in task
    # metrics. Every 6 h at :37; inert unless PROBABILITY_PUBLICATION_RECORDING.
    "probability-publication-coverage": {
        "task": "app.tasks.probability_publication_coverage",
        "schedule": crontab(minute=37, hour="*/6"),
        "options": {"queue": "background"},
    },
    "import-external-curator-ground-truth-daily": {
        "task": "app.tasks.import_external_curator_ground_truth",
        "schedule": crontab(minute=45, hour=9),
        "options": {"queue": "background"},
    },
    "check-ground-truth-health-daily": {
        "task": "app.tasks.check_ground_truth_health",
        "schedule": crontab(minute=40, hour=9),
        "options": {"queue": "background"},
    },
    "capture-featured-markets-daily": {
        "task": "app.tasks.capture_featured_markets",
        "schedule": crontab(minute=0, hour=6),  # Daily at 6:00 AM UTC
        "options": {"queue": "background"},
    },
    "enrich-market-images": {
        "task": "app.tasks.enrich_market_images",
        "schedule": crontab(minute=50, hour="*/4"),  # 6x daily — fetch Pexels images
        "kwargs": {"limit": 200},
    },
    "enrich-tmdb-images": {
        "task": "app.tasks.enrich_tmdb_images",
        "schedule": crontab(minute=35, hour="*/6"),  # #882: real TMDB art for quoted-title entertainment
        "kwargs": {"limit": 50},
        "options": {"queue": "background"},
    },
    "backfill-image-dimensions": {
        "task": "app.tasks.backfill_image_dimensions",
        # Every 6h at :05. THE CADENCE IS DERIVED FROM THE POPULATION, not
        # chosen: 6,034 distinct un-sized photos back the open markets, so at
        # 150 per pass this drains in ~10 days and then idles at zero work
        # forever — it only wakes up again for newly-enriched artwork.
        "schedule": crontab(minute=5, hour="*/6"),
        "kwargs": {"limit": 150},
        "options": {"queue": "background"},
    },
    "precompute-interestingness": {
        "task": "app.tasks.precompute_interestingness",
        "schedule": crontab(minute=20, hour="*/2"),  # Every 2 hours at :20
        "options": {"queue": "background"},
    },
    "precompute-category-pages": {
        "task": "app.tasks.precompute_category_pages",
        # Every hour at :25. #12042: it opens the hour's report; the sections run
        # as their own entries from :26 (added below the schedule literal).
        "schedule": crontab(minute=25),
        "options": {"queue": "background"},
    },
    "warm-prop-families": {
        "task": "app.tasks.warm_prop_families",
        # Hourly at :43 (LAT-P138). THE PERIOD IS DERIVED FROM COVERAGE, not
        # chosen. Each pass is budgeted in SECONDS (the build is 2.6-16.8s and
        # varies with roster size), so what the cadence has to satisfy is:
        #
        #   passes to cover a full list x period  <=  the mirror's lifetime
        #   ceil(200 / (180 // 17)) x 3600 = 20 x 3600 = 72,000s  <=  86,400s
        #
        # i.e. even at the pessimistic rate of one slowest-measured build per
        # team, every team in a maxed-out reachable set is rebuilt inside the 24h
        # mirror with four hours to spare. `test_the_cadence_covers_the_reachable
        # _set_inside_the_mirror` asserts that arithmetic from the constants, so
        # widening the cap or shrinking the budget moves the cadence instead of
        # quietly leaving teams uncovered.
        #
        # It is NOT sub-TTL of the 900s primary, on purpose. Past the primary a
        # reader gets the mirror in milliseconds and schedules one rebuild, so
        # that expiry is a freshness event, not a latency one; chasing it would
        # be 82 multi-second rebuilds every fifteen minutes to save nobody
        # anything.
        #
        # 🔴 THE FIRE MINUTE IS :53 AND IT WAS MOVED THERE BY A CENSUS, NOT
        # CHOSEN. The first draft fired at :43, which lands inside the nightly
        # settlement sweep's own 10:31+13m window — `test_the_run_window_does_
        # not_sit_under_a_growing_pile` went red at 15 co-fires against a
        # declared ceiling of 14. Ceilings like that exist to be respected, not
        # re-derived upward for the convenience of the beat that broke them
        # (#1910), so this moved instead. A minute census over the assembled
        # schedule says :53 carries one other beat, against 33 at :00, 24 at :30
        # and 15 at :45.
        #
        # C-1 (worker audit 2026-11-06) did NOT take B-14 (every 3 h). The
        # coverage contract above needs ceil(200 / (180 // 17)) = 20 passes inside
        # the 86,400 s mirror: 20 x 3,600 fits, 20 x 10,800 does not, so a 3 h
        # beat would let up to two thirds of a full reachable set lapse and those
        # team pages would pay the cold build. Stays hourly.
        "schedule": crontab(minute=53),
        "options": {"queue": "background"},
    },
    "warm-event-concepts": {
        "task": "app.tasks.warm_event_concepts",
        # Every 5 min — keep the four golf-major concept payloads content-fresh
        # (#1107, LAT-P021). NOT sub-TTL on purpose: the primary TTL is 60s and
        # the four builds measured ~82s, so a sub-60s cadence cannot finish. It
        # does not need to — `routes/event.py` serves the 24h mirror on a miss
        # in ~0.44s and schedules one revalidation, so this cadence governs
        # content freshness, not user-visible latency.
        "schedule": crontab(minute="*/5"),
        "options": {"queue": "background"},
    },
    "warm-tag-counts": {
        "task": "app.tasks.warm_tag_counts",
        # #4920. The Browse tiles. Every one of the 28 visible tiles advertised
        # a number its own page could not deliver — cricket promised 784 and
        # rendered 1 — because the tile counted CANDIDATE admission and the page
        # renders what survives the pipeline. This pass measures the page and
        # publishes the answer; the route prefers it and falls back to the old
        # count for any category not measured, so a lapsed beat is today's
        # behaviour and never an empty grid.
        #
        # COST, stated: ~28 category measurements at ~0.9-1.2 s each (measured
        # on production 2026-09-11), so ~30 s per pass. At */15 that is ~3.3 %
        # of one `background` slot-hour — declared here rather than left for the
        # next re-derivation of BACKGROUND_BEAT_COUNT to discover.
        #
        # PLACED HERE, ABOVE `warm-futures-categories`, ON PURPOSE:
        # `futures_categories_warm_mutations:M11`'s needle spans that entry
        # THROUGH the `warm-typeahead` key that follows it, so a beat
        # inserted between the two drifts that sibling harness. Keeping the
        # pair adjacent costs nothing and re-targets nobody else's guard.
        "schedule": crontab(minute=f"*/{_tag_counts_warm_minutes()}"),
        "options": {"queue": "background"},
    },
    "refresh-espn-combat-cards": {
        "task": "app.tasks.refresh_espn_combat_cards",
        # #4485. The venue's own names for upcoming fight cards, so a Discover
        # card stops being named after one of its fights.
        #
        # COST, stated: one ~26 KB ESPN read per pass, four passes a day. The
        # cadence is slow ON PURPOSE and the TTL (7 days) is an order of
        # magnitude longer — a card name is announced once and does not move, so
        # what this must survive is a run of missed deliveries, not a stale
        # value. Polling it faster would buy nothing a reader could see.
        "schedule": crontab(minute=5, hour="*/6"),
        "options": {"queue": "background"},
    },
    "warm-futures-categories": {
        "task": "app.tasks.warm_futures_categories",
        # LAT-P137. The Search page's category grid. LAT-P122 gave that census a
        # shared slot and a 24h mirror but no producer, so the tier still costs
        # 1,365 ms — measured on production 2026-08-30 — to whoever opens
        # `/search` more than `stale_serve_ceiling_seconds()` (25 min) after the
        # last build. This beat is that producer.
        #
        # 🔴 THE PERIOD IS DERIVED, NOT TYPED. `warm_period_minutes()` divides
        # the tier's own stale-serve ceiling by one more than the number of
        # missed deliveries it must survive, so a queue that shortens the
        # ceiling shortens this cadence with it instead of leaving a warmer
        # that quietly no longer covers the gap it was added for (#2236's
        # shape: a 120 in one file and a 60 in another with nothing comparing
        # them).
        #
        # COST, stated: one build per period. The build is 1.37-1.59 s measured,
        # so at */5 this is ~0.46 % of one `background` slot-day — declared here
        # rather than left for the next re-derivation of BACKGROUND_BEAT_COUNT
        # to discover.
        "schedule": crontab(minute=f"*/{_futures_categories_warm_minutes()}"),
        "options": {"queue": "background"},
    },
    "warm-typeahead": {
        "task": "app.tasks.warm_typeahead",
        # Every 30s — keep the head of the `/typeahead` distribution warm
        # (#1866, LAT-P056). THE NUMBER IS MEASURED, and the first draft of this
        # entry had it wrong at */2 min, which is why the measurement exists.
        #
        # The cost being avoided is not compute, it is a cold read: same query,
        # same plan, same rows, 1094.5ms with 710 `Shared Read Blocks` vs 27.1ms
        # with 0. So the cadence question is "how long do the pages stay
        # resident", and that was measured directly with EXPLAIN (ANALYZE,
        # BUFFERS) on production rather than reasoned about:
        #
        #     t=0 cold  245 read blocks / 221.7ms
        #     t=2s        0 / 35.5ms      t=30s   0 / 16.8ms
        #     t=15s       0 /  7.2ms      t=45s   0 /  9.9ms
        #     ...and a second query at t=60s: 701 blocks, fully EVICTED.
        #
        # Residency survives 45s and is gone by 60s, so a 2-minute cadence would
        # have left the pages cold for most of every interval — the warmer would
        # have run, reported success, and delivered nothing. 30s sits inside the
        # measured window with margin.
        #
        # 30s ALSO sits inside the route's 45s response TTL, which is the
        # stronger of the two effects and the one the head actually rides on: a
        # head entry refreshed every 30s never expires, so those users never
        # reach the database at all. Page residency is the weaker, shared
        # benefit that reaches tail queries too — real, but decaying inside a
        # minute, so it is not what the head's guarantee rests on.
        #
        # Why eviction is that fast: `ix_futures_outcomes_name_trgm` (406 MB) +
        # `ix_futures_name_trgm` (172 MB) want 56% of a 1 GB `shared_buffers`,
        # and the prediction-market matcher sweeps it every 15 min with 13-21s
        # scans over a 977 MB table.
        #
        # A cold run cannot pile up behind the next beat: the task takes a Redis
        # single-run lock and SKIPS if one is already in flight.
        #
        # ⚠️ 30.0 -> 10.0, LAT-P062. THE BEAT IS NO LONGER THE CADENCE; THE
        # FLOOR IS. Read the two together or neither makes sense.
        #
        # At a 30s beat the single-run lock QUANTISED the pass period: a pass
        # measures 27-38s wall, so it does not fit inside one beat, the next
        # beat skips on the lock, and the real period jumps to ~60s — against a
        # 45s response TTL. Measured on production v3829 over two settled
        # reads: 27 real passes / 1396s and 31 / 1319s, mean period **51.7s and
        # 42.5s**, straddling the TTL. Duty cycle 16/24 and 19/24.
        #
        # The pass/skip sequence shows it is a VARIANCE problem, not a mean one
        # (the 42.5s mean is already under 45s):
        #
        #     PPPPPPPP.P...P...P.PPPPPPP...PPPPPPPPP.P.P...P...P
        #
        # The `PPPPPPPPP` stretches run at a ~31s period and are 100% warm; the
        # `P...P...P` stretches run one pass per four beats, near 105s, and the
        # head is dead for most of it.
        #
        # period = beat * ceil(wall / beat). At beat 30 with wall 27-38 that is
        # {30, 60}; at beat 10 it is {30, 40} — both under the 45s TTL.
        #
        # A shorter beat on its own would also remove the only bound on how
        # OFTEN the warmer may run, and the warmer is not free: it holds the
        # database 73% of wall-clock at concurrency 4, ~2.9 backend-equivalents
        # against a production baseline of ~3 ACTIVE backends. So the bound
        # moves into the task as `MIN_PASS_PERIOD_SECONDS = 30`, which caps the
        # load increase at +42% worst case (+6% to +29% expected).
        #
        # Consequence for whoever reads `recent_durations_ms` next: at beat 10
        # roughly three of every four invocations are ~10ms lock skips, so the
        # 50-entry window now covers ~12 real passes rather than ~27. Read the
        # summary's new `period_s` field instead of reconstructing the cadence
        # from the duration histogram — that is what it is for.
        #
        # Registered prediction and grading rows: `lat-p062-warmer-graded.md` §3.
        #
        # W-1 (worker audit 2026-11-06 B-1; Alex 53: A): every 15 s (was 10 s),
        # a residency pass of 8 terms (was 40), the 30 s floor kept. The 15 s
        # beat keeps the real-pass gap <= 45 s, inside the "survives 45s" bound
        # above. Revert = this number, `DEFAULT_HEAD_SIZE` and
        # `typeahead_beat_budget.CURRENT_BEAT_INTERVAL_S`.
        "schedule": 15.0,
        "options": {"queue": FRESHNESS_WARMERS_QUEUE},
    },
    "warm-typeahead-gold-set": {
        "task": "app.tasks.warm_typeahead_gold_set",
        # W-1 (2026-11-06): once a day, five minutes before the 07:10 UTC Flow
        # Sentinel, warm the sentinel's 32 gold-set terms through the typeahead
        # route. With the residency pass down to 8 terms, this keeps the pages the
        # sentinel's searches read resident at the one moment it reads them.
        # #16744: expire after the 5-min window before the 07:10 sentinel so a
        # delayed fire never runs stale ahead of live Search/Typeahead warmers.
        "schedule": crontab(hour=7, minute=5),
        "options": {"queue": FRESHNESS_WARMERS_QUEUE, "expires": 300},
    },
    "rebuild-typeahead-index": {
        "task": "app.tasks.rebuild_typeahead_index",
        # Option D (#1866). :23 and :53 — deliberately in the quiet half of the
        # hour, clear of `prediction_market_match` (:05/:20/:35/:50) and of
        # `precompute_calibration_main` (:15), the two things that can hold both
        # `heavy` slots. A 90s-capped pass twice an hour is ~2.5% of ONE of
        # heavy's two slots.
        #
        # WHY IT IS ON `heavy` AT ALL, since #1609 just loaded that lane: the
        # alternative is `background`, which is the queue #1609 proved has ~one
        # effective slot and whose depth read 3,014 at LAT-P067's Phase 0. A new
        # latency-tolerant multi-minute resident belongs there least of all.
        #
        # Incremental by design: the upsert only writes rows whose content_hash
        # actually changed, so a steady-state pass is nearly free and `written`
        # is a real measure of change rather than of activity. The FIRST fill is
        # ~380k rows and is NOT meant to happen here — it is a one-off dyno run
        # with a 1500s budget (see the task docstring), which is condition 3 of
        # the assigned migration slot.
        "schedule": crontab(minute="23,53"),
        "options": {"queue": "heavy"},
    },
    "refresh-open-futures-outcomes": {
        "task": "app.tasks.refresh_open_futures_outcomes",
        # #4437 Decide 89-A: every 5 minutes at :02/:07/..., clear of the :00 and
        # :15 tops of the hour. A pass that never comes leaves the state to
        # expire after 15 minutes, and readers fall back to `futures_outcomes`;
        # so a late or skipped fire costs speed, never correctness. ~5 s of
        # database time a pass (one 1/12 slice, one delta, one anti-join).
        "schedule": crontab(minute="2-59/5"),
        "options": {"queue": "background"},
    },
    "refresh-onboarding-team-membership": {
        "task": "app.tasks.refresh_onboarding_team_membership",
        # Overnight at 11:21 UTC, outside settlement's :31–:44 window.
        "schedule": crontab(hour=11, minute=21),
        "options": {"queue": "background"},
    },
    "warm-search-head": {
        "task": "app.tasks.warm_search_head",
        # Every 20s — LAT-P090/#2211. The BEAT is the fire rate; the PASS rate is
        # bounded separately at 45s inside the task
        # (`MIN_PASS_PERIOD_SECONDS`), so roughly two of every three fires take
        # the ~10ms floor-skip path. That split is deliberate and it is the
        # lesson from `warm-typeahead` directly above: a beat that is also the
        # only bound on how often a warmer may run cannot be shortened to close a
        # duty-cycle hole without also multiplying the load.
        #
        # WHY 45/60/25 AND NOT SOME OTHER TRIPLE. An entry lives 60s
        # (`SEARCH_RESPONSE_TTL_SECONDS`); a pass arrives at worst every 45s and
        # rebuilds anything with under 25s left. The head never goes cold iff
        # `45 < 60` and `60 - 45 <= 25`, both of which hold with margin.
        # `test_the_refresh_ahead_window_actually_keeps_the_head_alive` asserts
        # the relation rather than the numbers, because tuning one of the three
        # alone is how `/typeahead` sat at a 47% duty cycle for two cycles while
        # reporting 40/40 every pass.
        #
        # ✅ IT SHIPS ENABLED SINCE LAT-P102. It shipped DISABLED under LAT-P090
        # because #1916 blocks sourcing a warmer head from `search_query_logs`
        # until a clean distribution exists. That distribution turned out to be
        # readable without a migration — `session_id` is a write-time flag every
        # real client attaches and no probe does — so the block moved out of the
        # env var and into the head QUERY, which filters to attested rows and
        # floors on distinct sessions. See `search_head_warmer`'s docstring for
        # the census (the table is 99.66% session-less automation).
        #
        # COST, RE-MEASURED 2026-09-06 (#3364) — AND THE FIGURE THIS COMMENT USED
        # TO CARRY WAS 3-20x LOW. It read: "at the 2026-08-27 census the head is
        # exactly ONE term, so a steady-state pass rebuilds 1 `/search` answer,
        # not 8: ~1-2s of database time per 45s". Both halves have moved. The head
        # is now EIGHT attested terms (`chiefs`, `alcaraz`, `sabalenka`, ...) —
        # real people did start asking the same questions, which is the mechanism
        # `MIN_HEAD_SESSIONS` was built to wait for — and production pass walls
        # measure **3.3-26.1 s, p50 ~7.9 s**, not 1-2 s.
        #
        # It is the number the enabled-state decision was justified on, so it is
        # corrected here rather than left to be rediscovered. The load bound is
        # unchanged and is what actually caps this: `MIN_PASS_PERIOD_SECONDS`
        # admits at most one pass per 45 s whatever the beat does. The 8-at-4-8s
        # figure was never the ceiling either; the ceiling is 8 terms at the
        # measured wall against `background`'s roughly one effective slot
        # (#1609). Every knob is set below its
        # `warm-typeahead` sibling's (8 terms not 40, width 2 not 4, floor 45s
        # not 30s) precisely because a `/search` call is the heavier one.
        #
        # `background` rather than `heavy`: heavy is the calibration/precompute
        # family and a user-latency warmer does not belong behind a 25-minute
        # calibration pass. Same queue as `warm-typeahead`, and the contention
        # that creates is declared for Integrator review rather than discovered.
        #
        # W-1 (worker audit 2026-11-06 B-2; Alex 53: A): beat 20 -> 60 s, floor
        # 45 -> 300 s, refresh-ahead 150 -> 410 s, warmer entries live 600 s
        # (`SEARCH_HEAD_WARMER_TTL_SECONDS`; readers keep 180 s). The head now
        # costs `background` one pass per 5 minutes, and a reader's head answer
        # is up to ~10 minutes old instead of ~3. Revert = these four numbers.
        "schedule": 60.0,
        "options": {"queue": FRESHNESS_WARMERS_QUEUE},
    },
    "warm-container-hubs": {
        "task": "app.tasks.warm_container_hubs",
        # #9982 — every 60 s (`container_hub_warmer.BEAT_PERIOD_S`; the wiring
        # test asserts they agree). A pass rebuilds only a hub a reader could soon
        # miss (no entry for the current revision, or stale with < 150 s left),
        # so an idle Week 4 is rebuilt about every 2.5-3 min (~4.5 s each) and a
        # hub readers are keeping warm costs one Redis GET.
        #
        # `realtime`, not `background` (moved 2026-10-02). On `background` the
        # passes arrived with ~4-minute holes (08:49:37 -> 08:53:46Z 10/2), longer
        # than an idle hub's 300 s of servable life, so the first reader after a
        # quiet spell still paid the 4.5 s build (2 of 3 quiet-spell reads were
        # `miss`). LAT-P112 measured the same two queues side by side: `background`
        # p50 152 s / max 2,511 s against a declared 120 s, `realtime` 40 s against
        # 40 s with a 54 s max. The cost on `realtime` is bounded: a skip pass is
        # one discovery read + one GET per hub, an idle hub's build is ~4.5 s about
        # every 2.5-3 min (~3% of one of four slots), and a pass starts no build
        # after `PASS_BUDGET_S` (15 s), so it cannot hold a slot beside the live
        # price poll for long. `expires` is one period, the `_EXPIRING_WARMER_BEATS`
        # rule: on a punctual queue a fire still waiting when its successor is
        # published is superseded, and a restart backlog drops instead of queueing.
        "schedule": 60.0,
        "options": {"queue": "realtime", "expires": 60},
    },
    "flush-search-gin-pending-lists": {
        "task": "app.tasks.flush_search_gin_pending_lists",
        # Every 2 min — LAT-P109/#2255. NOT a warmer: there is nothing to warm
        # and nothing to invalidate. It moves index entries that already exist
        # from the GIN pending list into the tree, which is work an inserting
        # backend would do anyway at the 4 MB limit; this takes it off the read
        # path instead of leaving it on a coin flip.
        #
        # WHY 2 MINUTES. The pending lists refill at a measured rate:
        # `futures_outcomes.name` ~50 pages/min, `events.home_team_name` ~20.
        # The limit is 512 pages (4 MB) and the reader pays the WHOLE list on
        # every scan, so the cost a search sees is linear in how long the list
        # has been accumulating. At 2 min the worst case is ~100 pages (~10 ms
        # per index) against the 512-page (~50-92 ms per index) sawtooth peak
        # this replaces. A shorter beat buys progressively less; a longer one
        # lets `futures_outcomes` — the most expensive of the seven — get most
        # of the way back to the limit between passes.
        #
        # `background` rather than `realtime`: this is maintenance, and it must
        # never contend with the 2-minute live price poll it shares a period
        # with. `expires` is set so a backlogged queue drops stale fires rather
        # than running a pile of them back to back — a flush that is two
        # minutes late has been superseded by the next one.
        "schedule": 120.0,
        "options": {"queue": FRESHNESS_WARMERS_QUEUE, "expires": 110},
    },
    "flush-events-gin-pending-lists": {
        "task": "app.tasks.flush_events_gin_pending_lists",
        # Every 2 min on `realtime` — #10090. The entry above delivered 37 of
        # 720 fires in a day: `background` runs late by more than its period
        # (LAT-P112: p50 152 s on a 120 s beat), so `expires: 110` discards most
        # fires unstarted. The five `events` GIN lists (`ix_events_event_tags`
        # first) move here; `events` writers merge them in-statement, with the
        # row locked, when nothing else does. Cost beside the live price poll:
        # about one period of growth per list (milliseconds), at most
        # `EVENTS_PASS_BUDGET_S` + one 15 s flush on a cold start, and writers
        # skip-and-append during a flush instead of waiting. Same `expires` as
        # the entry above, for the same reason. Rollback without a deploy:
        # `EVENTS_GIN_FLUSH_ENABLED=0` hands the five back to `background`.
        "schedule": 120.0,
        "options": {"queue": "realtime", "expires": 110},
    },
    "typeahead-index-sentinel": {
        "task": "app.tasks.typeahead_index_sentinel",
        # Option D's D4 gate. 07:50 UTC — daily, and deliberately AFTER the
        # 07:45 settled-concept sentinel so it never contends inside #233's
        # protected morning window. ~5s, detect-only, files nothing.
        #
        # It ships in the SAME commit as the table on purpose. A second copy of
        # truth with no sentinel is the next gotcha #53 entry, and #1866 has
        # supplied three of them already.
        "schedule": crontab(hour=7, minute=50),
        "options": {"queue": "heavy"},
    },
    "precompute-discover-candidate-base": {
        "task": "app.tasks.precompute_discover_candidate_base",
        # Every 2 min — keep the anonymous Discover candidate-ID base warm so cold
        # feed pages skip the ~3–6s nine-query discovery (Queue 285). The 60s
        # freshness window (CANDIDATE_BASE_FRESH_SECONDS) enforces the "no looser
        # than the anon feed freshness contract" bound; the bounded last-good key
        # + request-path publish keep cold pages covered between beats.
        # #12042 L-1: its own lane, which `worker-background` serves first.
        "schedule": crontab(minute="*/2"),
        "options": {"queue": DISCOVER_BASE_QUEUE},
    },
    "prewarm-live-feed-shapes": {
        "task": "app.tasks.prewarm_live_feed_shapes",
        # #2236. The beat above cannot cover a payload whose stale mirror dies at
        # 60s — it ticks at 120s, so the key is gone for a full minute before its
        # next chance. This is the narrow republisher for exactly those shapes.
        #
        # The period is IMPORTED from `feed_cache.py`, where it sits three lines
        # under `FEED_RESPONSE_STALE_TTL_LIVE_SECONDS`. That is the whole repair:
        # #2236 was a 120 here and a 60 there with nothing comparing them, and a
        # literal in this file would rebuild that arrangement exactly. Whoever
        # next shortens the live ceiling will now be editing the period's
        # neighbour, and `test_feed_live_prewarm.py` fails if they do not.
        #
        # Cost: `HGETALL` on an empty live set when nothing is live (the common
        # case, and the reason a beat this frequent is affordable at all),
        # otherwise one feed build per LIVE shape inside a 20s pass budget.
        #
        # LAT-P182 (#3827) shortened the period 40s -> 30s to buy the invariant
        # 10s of tolerance for this beat's OWN lateness — see
        # `FEED_LIVE_REPUBLISH_MIN_HEADROOM_S`. That is ~33% more fires: ~2,160/day
        # -> ~2,880/day. The occupancy it is spent against was measured, not
        # assumed — LAT-P179 sampled `realtime` on 22 consecutive ticks and found
        # depth 0 and 3 of 4 slots free on every one — and the added fires are
        # overwhelmingly the idle shape above, which builds nothing.
        #
        # `realtime` under #2236, `heavy` under D68-next (#3060, L1B-050), and
        # `realtime` again under #3765 (LAT-P179) on 2026-09-07: `heavy` delivered
        # 0.30 of this beat's fires over 25,137 s because its 2 slots are held by
        # the calibration rebuild and the matching pass, while four of five
        # `realtime` co-tenants now grade `on_schedule` and that lane's depth is 0.
        # The measurement, and why it does not contradict D68-next's reasoning, is
        # at the `task_routes` entry in this file. Still NOT `background`: #2236's
        # argument against it (one effective slot, multi-minute co-tenant waits)
        # is untouched by either move and disqualifies it in both directions.
        #
        # Both routing surfaces must agree, since beat options override
        # `task_routes` and a disagreement would make the queue depend on whether
        # the task was published by beat or by hand. This literal is no longer
        # policed by `test_heavy_beat_literals_match_their_effective_queue` — that
        # guard keys off HEAVY_TASKS membership and this task is no longer a
        # member — so `test_the_pass_runs_on_realtime_and_not_on_background`
        # asserts the pair directly instead.
        "schedule": float(FEED_LIVE_REPUBLISH_PERIOD_S),
        "options": {"queue": "realtime"},
    },
    "precompute-backfill-winners-status": {
        "task": "app.tasks.precompute_backfill_winners_status",
        # #10090 item 6: daily 10:35 UTC (3:35 AM PT), was hourly at :35. The
        # 2-20 min census scan ran through the busy evening hour on the shared
        # database and was IO behind slow Kalshi update rounds (class f). No
        # other heavy DAILY job fires in hour 10; :35 keeps the minute the
        # hourly form already held against the hourly heavy siblings. Pairs
        # with CACHE_TTL = 50 h in precompute_backfill_winners_status.py.
        "schedule": crontab(minute=35, hour=10),  # Daily 10:35 UTC — cache expensive backfill status queries
        "options": {"queue": "heavy"},
    },
    "precompute-backfill-progress": {
        "task": "app.tasks.precompute_backfill_progress",
        # 215-B (Fable, Nov 16 2026): admin precomputes give way to readers' price refreshes on heavy: every 15 min
        # -> daily 10:45 UTC (3:45 AM PT). 250 s runs, twice in 8 min, held a
        # heavy slot on Nov 16. An admin census; CACHE_TTL is 50 h to match.
        "schedule": crontab(minute=45, hour=10),  # #179/#1052 progress census (density + June ledger)
        # RULING 110 (LAT-P077): moved background -> heavy under the scoped
        # two-task exception. Literal must match the effective queue, which
        # `test_heavy_beat_literals_match_their_effective_queue` reads from
        # SOURCE TEXT — a revert must change this line too, not just HEAVY_TASKS.
        "options": {"queue": "heavy"},
    },
    "backfill-combat-wps": {
        "task": "app.tasks.backfill_combat_wps",
        "schedule": crontab(minute=50, hour=9),  # Daily 09:50 UTC — self-heal the settled-fight blend tail (#178)
        "options": {"queue": "background"},
    },
    "check-aggregation-quality": {
        "task": "app.tasks.check_aggregation_quality",
        "schedule": crontab(minute=0, hour=7),  # Daily at 7:00 AM UTC
    },
    "update-max-movement": {
        "task": "app.tasks.update_max_movement",
        # B-5 (worker audit 2026-11-06): five LIGHT runs an hour — the cheap
        # sweeps and the banks with the whole retirement budget. The :20 run is
        # the heavy one, below; together they are still every 10 minutes.
        "schedule": crontab(minute="0,10,30,40,50"),
        "kwargs": {"heavy": False},
        "options": {"queue": "background"},
    },
    "update-max-movement-heavy": {
        "task": "app.tasks.update_max_movement",
        # B-5: the hour's one HEAVY run (`MOVEMENT_HEAVY_MINUTE`): A4/A7's
        # snapshot LATERAL scans and the chunked full B/C recompute as well.
        "schedule": crontab(minute=MOVEMENT_HEAVY_MINUTE),
        "kwargs": {"heavy": True},
        "options": {"queue": "background"},
    },
    "collapse-odds-snapshots-daily": {
        "task": "app.tasks.collapse_snapshots",
        "schedule": crontab(minute=30, hour=6),  # Daily at 6:30 AM UTC
        # #14164: chronological 1h day_walk replaces nightly id_walk (Retires scheduled
        # id_walk after day_walk caught Jan 29 -> Nov 28; id_walk stays callable).
        "kwargs": {"table": "odds", "mode": "day_walk", "slice_hours": 1.0},
    },
    "collapse-winprob-snapshots-daily": {
        "task": "app.tasks.collapse_snapshots",
        "schedule": crontab(minute=35, hour=6),  # Daily at 6:35 AM UTC
        "kwargs": {"table": "winprob", "limit": 500},
    },
    # Decision 68 (#14164 / #14185): futures snapshot folding stays off the beat
    # schedule until futures chart routes read `valid_until` / `reading_count`
    # (#14185). Game odds and win probability already read `valid_until` and keep
    # running with the earliest-reading keeper fix.
    # `turbo-collapse-futures` (:30) and `turbo-collapse-odds` (:45), every 6h,
    # were RETIRED 2026-10-02 (#3481 / #3480, latency/1724). Both wrote NOTHING:
    # the last full runs returned `rows_deleted: 0, keepers_updated: 0,
    # partitions_processed: 5000` (futures 12:30Z, 21.5 min; odds 07:04Z, 16 min).
    # Their partition pick has no cursor and a collapse leaves its keepers behind,
    # so the same already-collapsed partitions come back every pass — the defect
    # #7878 fixed for win-prob only. Futures paid a full read of the 62 GB
    # `futures_odds_snapshots` heap to choose them, four times a day, while search
    # and Discover read from the same database. The tasks stay registered and the
    # admin `/cleanup/turbo-collapse` route still runs them by hand; making a pass
    # reach NEW partitions is a data change (calibration reads `valid_until`), so it
    # is #3481's own ship, not a schedule. `test_turbo_collapse_retired_3481.py`.
    "matching-metrics-daily": {
        "task": "app.tasks.compute_matching_metrics",
        "schedule": crontab(minute=0, hour=10),  # Daily at 10:00 AM UTC
    },
    "check-data-quality-daily": {
        "task": "app.tasks.check_data_quality",
        "schedule": crontab(minute=0, hour=11),  # Daily at 11:00 AM UTC (4 AM PT)
    },
    "data-quality-watchdog": {
        "task": "app.tasks.run_data_quality_watchdog",
        "schedule": crontab(minute=45, hour="*/2"),  # Every 2 hours at :45
        "options": {"queue": "background"},
    },
    "calibration-sentinel-weekly": {
        # #1054: self-serve calibration break detection → evidence pack → issue
        # filing. Weekly (Monday 06:20 UTC) — resolved-outcome cohorts move slowly,
        # and the new-format early-warning tier catches a broken format long before
        # a 50K-outcome pileup, so a weekly cadence is enough. heavy queue (#233).
        "task": "app.tasks.calibration_sentinel",
        "schedule": crontab(minute=20, hour=6, day_of_week=1),  # Weekly Monday 06:20 UTC
        "options": {"queue": "heavy"},
    },
    "mlb-schedule-coverage-daily": {
        # #1201/#1193/#1202: daily MLB schedule self-heal + coverage. Runs at 07:05
        # UTC — 5 min BEFORE the flow sentinel (07:10) — so the standing inverted /
        # future-settled MLB rows (gotcha #32/#46) are re-dated/voided and the
        # official-slate reconciliation is fresh when resolved_state reads. heavy
        # queue (#233 — must fire promptly; no bg starvation).
        "task": "app.tasks.mlb_schedule_coverage",
        "schedule": crontab(minute=5, hour=7),  # Daily 07:05 UTC
        "options": {"queue": "heavy"},
    },
    "flow-sentinel-daily": {
        # #1078: scripted user-flow acceptance sentinel against production. Daily
        # (07:10 UTC) — user-facing regressions (search break, unmerged dup,
        # empty live game, resolved-shown-as-live, dark charts, empty category)
        # need faster detection than the weekly calibration cadence. Files one
        # deduped issue per failing flow. heavy queue (#233 — no bg starvation).
        "task": "app.tasks.flow_sentinel",
        "schedule": crontab(minute=10, hour=7),  # Daily 07:10 UTC
        "options": {"queue": "heavy"},
    },
    "grid-sentinel-daily": {
        # Queue #196: championship grid reliability sentinel. Daily (07:25 UTC,
        # after the flow sentinel) — grid defects (missing teams/columns,
        # monotonicity, envelope corruption, stale-when-active futures) need
        # daily detection. Classifies findings against the season-window artifact
        # registry so RED means REAL; files one deduped issue per RED league.
        # heavy queue (#233).
        "task": "app.tasks.grid_sentinel",
        "schedule": crontab(minute=25, hour=7),  # Daily 07:25 UTC
        "options": {"queue": "heavy"},
    },
    "grouping-sentinel-weekly": {
        # #12231 / #12221: weekly count of uncovered market families posted on
        # #12221 (report-only per decision 386: A, which replaces 72-A).
        # Thursday 16:00 UTC (8 AM PT) on background, as Fable answered on #12231
        # (Nov 6, 9:28 PM): a weekly, rules-only read with no reader waiting on
        # it, so it is not one of #233's morning alarms needing heavy.
        "task": "app.tasks.grouping_sentinel",
        "schedule": crontab(minute=0, hour=16, day_of_week=4),  # Weekly Thursday 16:00 UTC
        "options": {"queue": "background"},
    },
    "discover-fun-scout-nightly": {
        # #13102 (Ruling 276: B): nightly fun singles + set-writing scout on
        # bainluck's `scout_nightly` priority lane (where
        # ANTHROPIC_API_KEY_SCOUT lives), drained before `background` FIFO.
        # Runs 09:00 UTC (1:00 AM PST).
        "task": "app.tasks.discover_fun_scout",
        "schedule": crontab(minute=0, hour=9),  # Daily 09:00 UTC (1:00 AM PT)
        "options": {"queue": SCOUT_NIGHTLY_QUEUE},
    },
    "discover-fun-scout-watchdog-daily": {
        # #13102: loud missing-scout watchdog on `heavy` 25 min after 1:00 AM
        # PST fire (before 1:30 AM PT deadline).
        "task": "app.tasks.discover_fun_scout_watchdog",
        "schedule": crontab(minute=25, hour=9),  # Daily 09:25 UTC (1:25 AM PST)
        "options": {"queue": "heavy"},
    },
    "propose-uncovered-containers-nightly": {
        # #12221 / Decision 386: A: nightly uncovered-family Kit container page
        # preview builder (stores frozen deck in Redis only, never auto-published).
        "task": "app.tasks.propose_uncovered_containers",
        "schedule": crontab(minute=35, hour=9),  # Daily 09:35 UTC (1:35 AM PT)
        "options": {"queue": "background"},
    },
    "grid-register-sentinel-daily": {
        # Queue #295: diff every committed grid register against live source
        # inventory. Runs at 07:32 UTC — after the grid sentinel (07:25) so the
        # two never contend for the heavy dyno, and before the horizon sentinel
        # (07:40). Dry-run by default: it proposes and reports versions but does
        # not publish until apply=True is passed explicitly.
        "task": "app.tasks.grid_register_sentinel",
        "schedule": crontab(minute=32, hour=7),  # Daily 07:32 UTC
        "options": {"queue": "heavy"},
    },
    "tournament-register-sentinel-daily": {
        # UX-P134: the US Open register goes live for main-draw Sunday, so its
        # daily drift guard registers now. 07:36 UTC — after the grid register
        # sentinel (07:32) and before the horizon sentinel (07:40), so the
        # three never contend for the heavy dyno. Detect-and-file only; there
        # is no apply flag because a committed register is never republished by
        # a task.
        "task": "app.tasks.tournament_register_sentinel",
        "schedule": crontab(minute=36, hour=7),  # Daily 07:36 UTC
        "options": {"queue": "heavy"},
    },
    "schedule-sentinel-daily": {
        # #1796 (Queue 342): the COMPLETENESS sentinel — reconciles our per-league
        # game set against an authoritative external schedule so a game that was
        # never created stops being invisible to every check we have. Files one
        # deduped issue per RED league; a league with no truth source is reported
        # NOT COVERED rather than scored green. heavy queue (#233).
        #
        # 07:36 -> 08:00 (integrator rescue, 2026-09-05). This branch was written
        # against a master where 07:36 was free; `tournament-register-sentinel-daily`
        # (UX-P134) has since taken that exact minute on the same queue, so the
        # branch's original slot is now a double-book that
        # `test_beat_does_not_collide_with_a_sibling_sentinel` (this branch's own
        # guard, below) refuses.
        #
        # 08:00 rather than another minute inside the 07:32-07:40 gap, because the
        # load-bearing half of the original intent is "after the 07:05 MLB self-heal
        # so it measures the healed slate", and the other half was only ever about
        # not contending for the heavy dyno. This is the LONGEST task in the morning
        # block (840s soft limit vs 300s for its siblings), so a slot wedged between
        # two sentinels four minutes apart could never honour "never contended"
        # anyway — it would run straight through them. 08:00 sits after the whole
        # stagger (which now ends 07:55 with the board sentinel) and is the first
        # minute at which a 14-minute run collides with nothing.
        "task": "app.tasks.schedule_sentinel",
        "schedule": crontab(minute=0, hour=8),  # Daily 08:00 UTC
        "options": {"queue": "heavy"},
    },
    "horizon-sentinel-daily": {
        # Queue #223: marquee-event early-warning sentinel. Daily (07:40 UTC,
        # after the grid sentinel) — reads THE HORIZON CALENDAR
        # (app/config/majors_calendar.yaml) and escalates each major as it nears
        # (T-30 candidate, T-14 needs-page, T-7 marquee escalation,
        # IN-PROGRESS-WITHOUT-PAGE = P0), filing one deduped issue per uncovered
        # event so a marquee never arrives without a page. heavy queue (#233).
        "task": "app.tasks.horizon_sentinel",
        "schedule": crontab(minute=40, hour=7),  # Daily 07:40 UTC
        "options": {"queue": "heavy"},
    },
    "settled-concept-sentinel-daily": {
        # Queue #226: within ~24h of any marquee concept settling (THE HORIZON
        # CALENDAR knows the dates), assert the settled contract on the LIVE
        # event-concept surface — champion hero, field membership, evolution chart
        # resolves, no double-graded round markets — classifying REAL vs EXPLAINED
        # so RED means REAL, filing one deduped issue per concept with REAL
        # defects. The guard #225 earned. Daily (07:45 UTC, after the horizon
        # sentinel). heavy queue (#233).
        "task": "app.tasks.settled_concept_sentinel",
        "schedule": crontab(minute=45, hour=7),  # Daily 07:45 UTC
        "options": {"queue": "heavy"},
    },
    "board-sentinel-daily": {
        # Queue #258: keep the BOARD honest so GitHub `Ready` stays a trustworthy
        # execution source — duplicate sentinel fingerprints, stale Inbox cards,
        # template-P1 share, blocked-in-Inbox, missing area labels. Classifies REAL
        # vs UNKNOWN so RED means real; files one deduped cleanup issue and closes
        # it on green via the shared filing rail. Daily, LAST in the morning stagger
        # so it observes a settled board. heavy queue (#233).
        #
        # 07:50 -> 07:55 (queue 388). `typeahead-index-sentinel` landed on master at
        # 07:50 while this branch already held 07:50, so the collision existed in
        # NEITHER tree alone and appeared only in the PR's merge ref — which is what
        # `test_beat_does_not_collide_with_a_sibling_sentinel` is for (#232's
        # congestion, #233's protected window). Both authors' stated intents are
        # honoured by moving THIS one: typeahead only asks to be after the 07:45
        # settled-concept sentinel, while this task asks to be last.
        "task": "app.tasks.board_sentinel",
        "schedule": crontab(minute=55, hour=7),  # Daily 07:55 UTC
        "options": {"queue": "heavy"},
    },
    "anchor-schedule-sentinel-daily": {
        # #2853: the anchor-schedule rail existed since #2697 but ran only when a
        # person asked, so the December-anchor-on-a-September-row defect (#2804)
        # was caught days after a fan could already see the wrong kickoff. This
        # is its nightly read-only driver: page the anchored near-future window,
        # ask ESPN what game each anchor NAMES, file one deduped issue on drift.
        # Never writes — the correction stays attended.
        #
        # 06:40 UTC, and the time is a decision, not a free slot. It is the only
        # sentinel that is network-bound per ROW (one `summary?event=` each,
        # budget-capped at 300s), so dropping it into the 07:05–07:50 block would
        # hold one of the two heavy slots for five minutes and starve exactly the
        # beats #233 moved here to protect. Running it 25 minutes ahead also puts
        # its issue on the board BEFORE the board sentinel reads the board at
        # 07:50. heavy queue (#233).
        "task": "app.tasks.anchor_schedule_sentinel",
        "schedule": crontab(minute=40, hour=6),  # Daily 06:40 UTC
        "options": {"queue": "heavy"},
    },
    "link-tennis-statpal-fixtures-10min": {
        # #2867 / D59. Every 10 minutes, and the cadence is bounded by what
        # StatPal serves, not by what we would like: the spec refreshes `daily`
        # every 12h, so the schedule arms contribute nothing faster than that.
        # The `livescores` arm is the reason for a live cadence — it is the only
        # place a match appears on the day it is played, and an unlinked live
        # match shows the ESPN score line until the next pass.
        #
        # Three HTTP reads and one bounded candidate query per pass. It does not
        # walk the 30,115-row tennis table: `statpal_fixture_id IS NULL` plus the
        # date window is the whole predicate, so an already-linked row is never
        # revisited and the cost does not grow with the tournament.
        #
        # 🔴 A CRONTAB, NOT `600.0`, AND #3316 IS WHY. A float schedule is
        # RELATIVE: celery's `ScheduleEntry` sets `last_run_at = now` whenever
        # beat starts, so every scheduler boot re-arms a fresh 600 s wait. The
        # `celerybeat-schedule` shelve does not survive it — the dyno filesystem
        # is ephemeral — so there is no state to carry the old deadline over.
        # That is survivable at one deploy. It is not survivable at our deploy
        # rate: MEASURED on 2026-09-05, thirty releases between 15:22Z and
        # 21:15Z, i.e. a scheduler restart every ~12 min against a 10 min
        # period. Five of them (20:54:30, 20:59:09, 21:02:27, 21:07:00,
        # 21:15:47) landed closer together than the period and starved the entry
        # completely: last fire 20:48:17Z, next fire 21:26:42Z — a 38-minute
        # hole, and 21:26:42 is exactly 600 s after the 21:16:09Z dyno boot,
        # which is the mechanism's fingerprint. Over 12.7 h the entry made 50 of
        # a nominal 76 passes (66%) with 12 gaps past 1200 s, worst 42.8 min.
        # A live US Open match carries the ESPN score line for that whole hole.
        #
        # A crontab is ABSOLUTE, so a restart cannot re-arm it — the next fire is
        # the next matching minute whatever beat has just done. This does not
        # make loss impossible (beat down across the whole minute still misses
        # that slot) but it bounds it at one slot instead of compounding one
        # full period per deploy, and it removes the interval drift as well.
        #
        # :04 WAS MEASURED, NOT PICKED (CERT-418's lesson, as the NFL stamper
        # below). Census run over the ASSEMBLED schedule, all 155 entries, both
        # ways. (1) StatPal co-fire — this file's standing rule is that no two
        # StatPal readers share a minute. Offsets :4, :6 and :8 are the only ones
        # of the ten whose six slots collide with NO StatPal reader; a naive
        # `*/10` would have sat on :00, :20 and :30 with three of them.
        # (2) Total crontab load — :00 is the single worst tick in the whole
        # schedule (87.2 fires/h across its six slots), and `*/10` would have
        # parked this there forever. :04 carries 6.00, the lowest of the three
        # collision-free offsets, and its only co-fire is
        # `precompute-discover-candidate-base` — background queue, a different
        # worker dyno, not a StatPal reader.
        #
        # No placement can dodge `sync-statpal-livescores` (30 s): it fires
        # during every minute anyway, which is the `BACKGROUND_INTERVAL_FLOOR`
        # argument the NFL stamper below spells out. It is absorbed, not avoided.
        # (`sync-statpal-live-plays`, 60 s, was the second such reader until
        # authority/083 retired it under #2907 — so this offset now collides with
        # strictly less than it was chosen against, never more.)
        "task": "app.tasks.link_tennis_statpal_fixtures",
        "schedule": crontab(minute="4,14,24,34,44,54"),
        "options": {"queue": "realtime"},
    },
    "stamp-nfl-statpal-fixtures-hourly": {
        # #2867 / D50. Hourly, and the contrast with the tennis cadence above is
        # deliberate. `season-schedule` is the WHOLE season in one call (374
        # games measured 2026-09-03) — there is no per-day endpoint to walk and
        # nothing to gain from walking one — so a ten-minute cadence would re-read
        # January's schedule 144 times a day to learn nothing. The `livescores`
        # arm is what wants a live cadence, and nothing reads the stamp yet, so
        # an hour is the honest interval until a reader exists.
        #
        # 🔴 A CRONTAB, NOT `3600.0`, AND THE GUARD IS WHY. This entry was first
        # written as a bare interval and
        # `test_settlement_sweep_beat.TestG8TheFireMinuteIsClearOnItsOwnQueue`
        # went red: `BACKGROUND_INTERVAL_FLOOR` admits an interval beat onto this
        # queue only at `period <= 180s`, on the argument that such a beat fires
        # during every minute anyway and no placement can avoid it. An hourly
        # beat is the opposite — it fires once, it can be placed, and leaving it
        # floating would have parked it on an arbitrary minute forever. The guard
        # asked the right question and the answer is a placement.
        #
        # :23 was chosen by RUNNING the census over the assembled schedule, not
        # by reading the file (CERT-418's lesson). It is one of fourteen minutes
        # carrying ZERO other background crontab fires, it is outside the
        # settlement sweep's :31–:47 run window, and it sits 20 minutes after
        # `sync-statpal-schedules-nfl` at :03 so the two StatPal readers never
        # share a minute.
        #
        # Two HTTP reads and one bounded candidate query per pass. The candidate
        # window is one hour either side of the outermost kickoff StatPal served,
        # so it never walks the events table.
        "task": "app.tasks.stamp_nfl_statpal_fixtures",
        "schedule": crontab(minute=23),
        "options": {"queue": "background"},
    },
    "stamp-nba-statpal-fixtures-hourly": {
        # #2867 / D50 step 3. Same cadence and the same reasoning as the NFL
        # stamper above: one call returns the whole season, so there is nothing
        # to gain from a tighter loop, and hourly is what gives the seven-day
        # agreement count a fresh row every day whatever hour the bus reads it.
        #
        # :17 was chosen by RUNNING the minute census over the assembled schedule
        # (CERT-418's lesson), not by reading the file. It carries ZERO other
        # crontab fires, it is outside the settlement sweep's :31–:47 window, it
        # is 17 minutes after `sync-statpal-schedules-nba` at :00, and it shares
        # a minute with neither the NHL stamper at :19 nor the NFL one at :23 —
        # so no two StatPal readers ever run together.
        #
        # Two HTTP reads and one bounded candidate query per pass. The candidate
        # window is one hour either side of the outermost tip-off StatPal served,
        # so it never walks the events table.
        "task": "app.tasks.stamp_nba_statpal_fixtures",
        "schedule": crontab(minute=17),
        "options": {"queue": "background"},
    },
    "stamp-nhl-statpal-fixtures-hourly": {
        # #2867 / D50 step 3. :19 by the same census — zero other fires, clear of
        # :31–:47, 18 minutes after `sync-statpal-schedules-nhl` at :01, and two
        # minutes clear of the NBA stamper.
        #
        # NHL is the sport that matters first: its preseason opens 2026-09-19,
        # which is the earliest of the four US leagues and the first chance to
        # measure a StatPal live-state vocabulary that is not tennis.
        "task": "app.tasks.stamp_nhl_statpal_fixtures",
        "schedule": crontab(minute=19),
        "options": {"queue": "background"},
    },
    "stamp-mlb-statpal-fixtures-hourly": {
        # #2867 / D50 step 5. :21 by the same census, RUN over the assembled
        # schedule on 2026-09-04 rather than read off this file (CERT-418): of
        # 154 beat entries, :21 carries ZERO other crontab fires. It is outside
        # the settlement sweep's :31–:47 window, 19 minutes after
        # `sync-statpal-schedules-mlb` at :02, and two minutes clear of the NHL
        # stamper at :19 and the NFL one at :23 — so the four StatPal readers sit
        # at :17/:19/:21/:23 and no two ever run together.
        #
        # MLB is the only one of the four whose season is IN PROGRESS, so it is
        # the first of them for which the `livescores` half of the read does any
        # work at all, and the first that will exercise a StatPal live-state
        # vocabulary. NHL's preseason opens 2026-09-19 and is the next.
        "task": "app.tasks.stamp_mlb_statpal_fixtures",
        "schedule": crontab(minute=21),
        "options": {"queue": "background"},
    },
    "mark-espn-start-placeholders-hourly": {
        # #8981. :29 because it carried ZERO other crontab fires in the census
        # RUN over the assembled schedule on 2026-09-27 (177 entries; the free
        # minutes were :11 :29 :33 :37 :41 :43 :59), and it is outside the
        # settlement sweep's :31–:47 window. The work is at most 40 ESPN board
        # reads plus one bounded candidate query.
        "task": "app.tasks.mark_espn_start_placeholders",
        "schedule": crontab(minute=29),
        "options": {"queue": "background"},
    },
    "create-certain-postseason-games-hourly": {
        # #9216. :11 was free in the 2026-09-27 census (:29 went to #8981 the
        # same day) and sits nine minutes before the :20 prediction-market
        # matcher, so a Kalshi game market attaches within the half hour after
        # its row is made. At most 12 ESPN board reads.
        "task": "app.tasks.create_certain_postseason_games",
        "schedule": crontab(minute=11),
        "options": {"queue": "background"},
    },
    "refresh-espn-predictor": {
        # #12824. About every 15 minutes: ESPN's predictor is served
        # `max-age=900`, and direction 215 asks pregame numbers to be no older
        # than our other pregame reads. :01/:16/:34/:49 (gaps 15/18/15/12 min)
        # carried NO other background crontab, daily ones included, in the
        # 2026-11-17 census; no exact quarter-hour set is free (:31 is the
        # nightly settlement sweep's, `test_settlement_sweep_beat` G8). The work
        # is one board read per (league, Eastern day) holding a candidate and
        # one predictor read per matched game, with no DB session held across
        # the reads; the soft limit (300 s) is inside the 15-minute period.
        "task": "app.tasks.refresh_espn_predictor",
        "schedule": crontab(minute="1,16,34,49"),
        "options": {"queue": "background"},
    },
    "stamp-soccer-statpal-fixtures-hourly": {
        # #3366 / #2867 / D50. The fifth StatPal stamper and the first whose
        # first pass had to be bought before it could be scheduled: soccer went
        # from ZERO provider anchors to 116 on 2026-09-08 under D51's rails
        # (plan → backup → apply → a verification read against the database),
        # and this entry is what stops that being a single night. The 116 decay
        # as their games finish; a channel is what the ship needs.
        #
        # :06 by the same census, RUN over the assembled schedule on 2026-09-08
        # rather than read off this file (CERT-418) — and run with `*/N`
        # intervals EXPANDED, which is the correction that picked this minute.
        # Reading `_orig_minute` as a literal says :06 is empty; expanding it
        # says :06 carries one fire, `precompute-discover-candidate-base` at
        # `*/2`. That task is inside every window in the hour by construction,
        # so it is not a discriminator between minutes, but a census that cannot
        # see it is not measuring the thing it claims to.
        #
        # Because soccer's soft limit is 300s rather than the siblings' 240s,
        # the minute alone is not the whole question, so the census scored the
        # six-minute WINDOW a pass can occupy. :06–:11 contains **no StatPal
        # reader of any kind** — no sibling stamper, no schedule sync, no tennis
        # linker, no roster sync — and is clear of the settlement sweep's
        # :31–:47. Among the windows that clear both of those bars it also
        # carries the lowest total load, 14 fires.
        #
        # It is NOT the lowest-load window in the hour outright; :24 is, at 11.
        # :24 is disqualified because `link-tennis-statpal-fixtures-10min` fires
        # in it, and StatPal separation is the constraint this census exists to
        # satisfy — stating the raw minimum without that exclusion would be
        # quoting a number from a different question.
        #
        # Why not :25, continuing the :17/:19/:21/:23 run of the other four: a
        # 300s pass starting there ends at :30, the heaviest minute in the hour,
        # and on the doorstep of the sweep. The four siblings sit two minutes
        # apart because each of them fits in 240s; soccer does not inherit that
        # spacing, it inherits the reason for it.
        #
        # Nearest StatPal neighbour is `sync-statpal-schedules-nfl` at :03,
        # three minutes ahead — the four schedule syncs are themselves staggered
        # at one-minute intervals (:00/:01/:02/:03), so three minutes is wider
        # than the separation they already tolerate among themselves.
        "task": "app.tasks.stamp_soccer_statpal_fixtures",
        "schedule": crontab(minute=6),
        "options": {"queue": "background"},
    },
    "recategorize-other-daily": {
        "task": "app.tasks.recategorize_other",
        "schedule": crontab(minute=0, hour=8),  # Daily at 8:00 AM UTC
        "kwargs": {"limit": 2000},
    },
    "sentry-snapshot-15min": {
        # #237 Item 1: cache the top Sentry issues by 24h volume so the ops-snapshot
        # endpoint reads a warm Redis key instead of calling Sentry live. Light HTTP
        # task on the background queue; no-ops without SENTRY_AUTH_TOKEN.
        "task": "app.tasks.sentry_snapshot",
        # C-1 / B-15 (2026-11-06): hourly at :13 (the key name predates it),
        # with the snapshot TTL raised to 2 h so one late beat never empties it.
        "schedule": crontab(minute=13),
    },
    "mark-resolved-futures": {
        "task": "app.tasks.mark_resolved_futures",
        "schedule": crontab(minute=15, hour="2,8,14,20"),  # Every 6 hours — keeps resolved futures from cluttering feed (was daily)
    },
    "backfill-winners": {
        "task": "app.tasks.backfill_winners",
        "schedule": crontab(minute=45, hour="3,9,15,21"),  # Every 6 hours, offset from mark-resolved
    },
    # #991: resolve-winners beat entry RETIRED 2026-07-06. The standalone task
    # stopped being dispatched after 3 soft-limit failures (round 82).
    #
    # #5111 (2026-09-11) CORRECTS THE JUSTIFICATION THAT FOLLOWED. This comment
    # used to read "and is redundant — backfill_winners runs the same shared
    # `_resolve_winners_only` path". IT DOES NOT. `app.tasks.backfill_winners`
    # calls `_backfill_all_winners`, a DIFFERENT function that re-invokes some of
    # `_resolve_winners_only`'s repairs by hand. Six had been mirrored one at a
    # time; four had not, and those four therefore ran for the last time on
    # 2026-07-06 and were dark for nine weeks — long enough for #5055 to be
    # built, certified, merged and deployed against one of them with no effect.
    # The four are now mirrored into `_backfill_all_winners`'s resolver-hygiene
    # block and guarded by `test_dark_repairs_are_dispatched_5111`.
    #
    # THE GENERAL LESSON, because this comment is where the next person looks:
    # retiring a beat retires EVERY repair reachable only through it. Before
    # retiring one, diff the callee sets, and never write "redundant" about two
    # functions without listing what each one calls. An outcome measurement
    # cannot tell a live rail from a dead one that already finished its work.
    #
    # backfill_winners does cover the clean_resolution work at scale (~559K
    # is_winner marks/2h, OPS-343). The task def is kept (dormant, unscheduled)
    # for a cheap re-add. RE-ADD PATH if 2h freshness ever proves insufficient (watch feed
    # R6 resolved-suppression): re-add as a BOUNDED forward-only pass — small
    # limit + statement_timeout inner-op bound (NOT limit-only, which is a
    # non-fix per #969) on the realtime queue.
    "backfill-historical-links": {
        "task": "app.tasks.backfill_historical_links",
        "schedule": crontab(minute=30, hour="2,5,8,11,14,17,20,23"),  # 8x/day
        "kwargs": {"batch_size": 500},
        "options": {"queue": "background"},
    },
    "backfill-polymarket-price-history": {
        "task": "app.tasks.backfill_polymarket_history",
        "schedule": crontab(minute=0, hour="4,10,16,22"),  # Every 6h, offset from backfill-winners
        "kwargs": {"limit": 500},
        "options": {"queue": "background"},
    },
    # "backfill-kalshi-price-history" (the `resolved_zero` mode) retired by C-1 /
    # B-12 (worker audit 2026-11-06): it has no watermark, so it re-selects the
    # same empty head rows every run and cannot drain (`kalshi_cliff.py` header,
    # reasons 1-3). `kalshi-cliff-drain` below covers the same resolved cohort
    # hourly with a watermark, and `repair-openings-from-first-snapshot` covers
    # the opening-null arm. The task and its other modes stay.
    # #1586 (queue 355): the cliff drain. HOURLY, deliberately — unlike every
    # other backfill here, the work this one does not do today cannot be done
    # at all: ~7,800 Kalshi markets cross the 86-day retention horizon every
    # week and their price history is deleted upstream.
    # #14296: 400 -> 1,600 a run. For 510 runs in a row it stopped at exactly 400,
    # about 190 of its 780 seconds in, while the 25,000 or more still waiting stayed
    # flat. Now the deadline is what ends a run that has more to do: it saves its
    # place and the next hour goes on from there.
    "kalshi-cliff-drain": {
        "task": "app.tasks.kalshi_cliff_drain",
        "schedule": crontab(minute=20),  # hourly, off the :00/:15/:30/:45 crowd
        "kwargs": {"limit": 1600},
        "options": {"queue": "background"},
    },
    # live/035: the nightly chart-completeness sweep. 08:40 UTC = 01:40 PDT —
    # after the morning sentinels (07:10/07:25/07:40/07:45) have had the queue
    # and before the day's slate starts creating new thin charts, so a run is
    # never competing with an attended fold. Nightly rather than hourly because
    # the population it drains is created by yesterday's finished events, not
    # continuously; the cliff-drain one line up is the hourly rail for the
    # genuinely expiring cohort.
    # live/036 (b): `limit` raised 60 -> 90 when the population was narrowed to
    # the reader window. It is sized against INFLOW, not against a backlog: the
    # narrowed set measured 1,152 events turning over across its own 14-day
    # window, so ~82 enter per day and 90 covers that with a little room. It is
    # NOT sized higher, because the 900s soft limit at ~10s/event is the real
    # bound (~90) and a nightly killed mid-event is worse than a nightly that
    # leaves eight charts for tomorrow. What this misses, the on-demand fill on
    # `/api/events/{id}/history` catches the moment someone opens the page.
    "backfill-thin-event-charts": {
        "task": "app.tasks.backfill_thin_event_charts",
        "schedule": crontab(minute=40, hour=8),
        "kwargs": {"limit": 90},
        "options": {"queue": "background"},
    },
    # #13606 Part 1 (Condition 3): bounded 25-event/run materializer for complete
    # finished-game charts; reads `FINISHED_EVENT_HISTORY_BATCH_SIZE` (default 25).
    "materialize-finished-event-charts": {
        "task": "app.tasks.materialize_finished_event_charts",
        "schedule": crontab(minute="*/10"),
        "options": {"queue": "background"},
    },
    # #14002 Order #3 (517: A): single 30-min beat coordinator for futures_chart_cache.
    "maintain-futures-chart-cache": {
        "task": "app.tasks.maintain_futures_chart_cache",
        "schedule": crontab(minute="*/30"),
        "options": {"queue": "background", "expires": 1500},
    },
    # --- live/059: the outright chart's venue history --------------------------
    #
    # SIZED AGAINST ITS POPULATION, WHICH IS SIZED AGAINST WHAT A READER SCRUBS.
    # Measured 2026-09-04: 1,113 tier-1 open Kalshi/Polymarket fields exist, and
    # 107 of them resolve inside the 30-day horizon `eligible_market_ids` warms.
    # 12 markets an hour is 288 fills a day over 107 markets — every race gets
    # re-fetched roughly every nine hours, and the gap between a fetch and now is
    # covered by the sampled captures the read path layers on top. It is NOT
    # sized to keep every market minute-fresh: the page somebody is actually
    # reading triggers its own on-demand refill the moment its series is older
    # than three hours, which is a far better use of the same requests.
    #
    # :13 is chosen, not defaulted. Odd, so the `*/2` fire misses it; not a
    # multiple of 5, 10, 15, 20 or 30, so every recurring background beat misses
    # it too; and minute 13 carries no fixed-minute crontab anywhere in the
    # assembled schedule (CERT-418's rule: a minute is only clear if the FULL
    # schedule says so, not if the daily beats do).
    "fill-futures-chart-series": {
        "task": "app.tasks.fill_futures_chart_series",
        "schedule": crontab(minute=13),
        "kwargs": {"limit": 12},
        "options": {"queue": "background"},
    },
    # --- #2927 Phase 2: the container assembles itself ------------------------
    #
    # A CRONTAB, NOT AN INTERVAL, and that is the recorded lesson rather than a
    # style choice: a relative interval re-arms a full period on every boot, so
    # on a 30-release day an hourly task fires far less than hourly (#3316). A
    # crontab fires on the wall clock whatever the deploys do.
    #
    # Minute 47 is unshared with any entry above. Hourly is the honest cadence
    # for what this pass converges on: a draw's markets appear when the venue
    # lists them, which is hours before play, and the read path is cached — a
    # tighter loop would re-derive the same edges to learn nothing.
    "assemble-containers-hourly": {
        "task": "app.tasks.assemble_containers",
        "schedule": crontab(minute=47),
        "options": {"queue": "background"},
    },
    # --- #9935 C1: the theme collections assemble themselves ----------------
    #
    # Crontab for the reason above. Minute 59 is unshared with every entry on
    # every queue and outside the settlement sweep's 10:31–10:44 window.
    # FLAG-GATED: until `THEME_ASSEMBLY_ENABLED` is set in
    # production (attended config, notice 39) the pass returns
    # `skipped / theme_assembly_disabled` and writes nothing, so the entry can
    # land before the migration and the flag.
    "assemble-theme-collections-hourly": {
        "task": "app.tasks.assemble_theme_collections",
        "schedule": crontab(minute=59),
        "options": {"queue": "background"},
    },
    "refresh-awards-occasions-hourly": {
        "task": "app.tasks.refresh_awards_occasions",
        "schedule": crontab(minute=47),
        "options": {"queue": "background", "expires": 3600},
    },
    # --- #2077 (queue 419): the settlement-capture sweep, on a schedule -------
    #
    # The RUN has fired twice in production — 2026-08-25 and 2026-08-26, 3,000
    # rows each, `rate_limited` 0 both nights — and both times because a person
    # pasted a shell line. The population it drains does not wait for that:
    # C-KALSHI-RETENTION-1 measured market-level purge starting at 47 days with
    # NON-MONOTONIC age ordering, so there is no cliff to beat and no step
    # function to notice a miss by. A skipped week is simply rows gone.
    #
    # 10:31 UTC = 03:31 PDT / 02:31 PST. Chosen, not defaulted — and the choice
    # is ENFORCED by `TestG8TheFireMinuteIsClearOnItsOwnQueue`, not by this
    # comment. Read that gate, not this paragraph: the first attempt at this
    # entry sat at :10 under a comment claiming :10 was "the only clear minute
    # in that hour", and CERT-418 BLOCKed it. The claim was true of hour 10's
    # DAILY beats and false of the schedule that runs — `*/2`, `*/5` and two
    # `*/10` background beats all fire at :10. A minute is only clear if the
    # FULL assembled schedule says so.
    #   * :31 carries zero other background crontab fires. Every even minute is
    #     spoken for by `precompute-discover-candidate-base` (*/2), so the
    #     minute has to be odd; :05/:10/:15/... are taken by the */5 and */10
    #     warmers and watchdogs.
    #   * the sweep's own 780 s deadline ends it by :44, so its whole run window
    #     is clear of the :45 and :00 crowds. Of the 22 collision-free minutes
    #     in the hour, :31 has the lightest 13-minute window (12 fires, 7 of
    #     them the */2 warmer that no minute avoids).
    #   * three background beats are pure intervals (10 s, 20 s, 180 s) and fire
    #     during every minute of the day. No choice of minute avoids them; they
    #     are named and pinned in the G8 section rather than filtered away.
    #   * one fire a night, not an interval — the cohort re-cuts daily and a
    #     second fire inside the same day resumes the same date-derived sweep
    #     rather than re-probing, so an extra fire would be safe but pointless.
    #
    # `budget`/`concurrency` are stated literally and pinned EQUAL to the
    # runner's own DEFAULT_BUDGET / DEFAULT_CONCURRENCY by a test, so the two
    # cannot drift into two opinions. 3,000 is not comfort: `plan_sweep` caps
    # the terminal bucket at `budget * (1 - NON_TERMINAL_RESERVE)`, so the
    # budget has to be read through the reserve.
    "settlement-capture-sweep-nightly": {
        "task": "app.tasks.run_settlement_sweep",
        "schedule": crontab(minute=31, hour=10),
        "kwargs": {"budget": 3000, "concurrency": 4},
        "options": {"queue": "background"},
    },
    "backfill-polymarket-open-sparse": {
        "task": "app.tasks.backfill_polymarket_history",
        "schedule": crontab(minute=15, hour="3,9,15,21"),  # Every 6h, offset from resolved
        "kwargs": {"limit": 100, "mode": "open_sparse"},
        "options": {"queue": "background"},
    },
    "backfill-kalshi-open-sparse": {
        "task": "app.tasks.backfill_kalshi_history",
        "schedule": crontab(minute=45, hour="3,9,15,21"),  # Every 6h, 30min after Polymarket
        "kwargs": {"limit": 100, "mode": "open_sparse"},
        "options": {"queue": "background"},
    },
    # #5612: the third mode of the same rail — a prop we first saw mid-game has
    # no pregame price in ANY column we hold, so "opened at" renders blank or
    # quotes an in-play number. This asks the venue for the window ENDING at
    # first pitch and takes its last candle. Separate beat because it is a
    # different question with a different candidate set, and because the two
    # modes above must keep their own cadence and limit.
    #
    # `limit` is 200 rather than 500: this mode makes one candlestick call per
    # OUTCOME (the pregame window differs per event, so the batch endpoint's
    # shared window does not apply), and 4 runs/day x 200 clears the measured
    # Kalshi backlog well inside the retention floor the rail sorts within.
    "backfill-kalshi-pregame-openings": {
        "task": "app.tasks.backfill_kalshi_history",
        "schedule": crontab(minute=20, hour="2,8,14,20"),
        "kwargs": {"limit": 200, "mode": "pregame_gap"},
        "options": {"queue": "background"},
    },
    "backfill-kalshi-settled-events": {
        "task": "app.tasks.backfill_kalshi_settled",
        "schedule": crontab(minute=0, hour="5,11,17,23"),  # Every 6h, offset from candlestick backfill
        "kwargs": {"limit": 5000},
        "options": {"queue": "background"},
    },
    # CAL-P998 / D47 (#2771): the sweep stops being attended. Daily at 04:20 UTC
    # — inside the quiet window and 25 min clear of the 03:45 `open_sparse`
    # backfill, so two Kalshi venue sweeps never overlap. One batch of 500 a day
    # reaches the 6,302 rows eligible on 2026-09-03 in ~13 runs, and because the
    # ordering is `updated_at ASC` and every write refreshes that stamp, the
    # sweep rotates rather than re-reading its own head.
    "sweep-kalshi-resolution-window": {
        "task": "app.tasks.sweep_kalshi_resolution_window",
        "schedule": crontab(minute=20, hour=4),
        "kwargs": {"limit": 500},
        "options": {"queue": "background"},
    },
    # #4655: the EVENT-DRIVEN arm beside the population sweep above. Every 10
    # minutes, so a game that finishes is reached inside the 30-minute bar
    # (Kalshi settled the opener two minutes after our own final; the sweep
    # above would have reached those 61 legs in ~24 nights, and its `updated_at
    # ASC` ordering puts a fresh final last, so no batch size fixes it).
    #
    # ON `realtime`. `background` is `--concurrency=2` against 57 beats and
    # `task_acks_late=False`, so a reserved message is acked before it runs and
    # a release destroys it silently — which is the state the sweep above is in
    # (no task-metrics key inside the 48h TTL despite two scheduled firings).
    # `expires` is one period: a run that could not be delivered inside its own
    # 10 minutes must be DROPPED rather than lapped, because the next fire
    # selects the same freshest-final head anyway and two of these racing on one
    # batch is pure duplicate venue cost (#1609's rule, and the reason it is set
    # explicitly here rather than left to `_EXPIRING_WARMER_BEATS`, which is
    # scoped to the typeahead warmers).
    "settle-kalshi-recent-finals": {
        "task": "app.tasks.settle_kalshi_recent_finals",
        "schedule": crontab(minute="*/10"),
        "kwargs": {"limit": 200},
        "options": {"queue": "realtime", "expires": 600},
    },
    # #2722 / CERT-4117: the venue-keyed arm. Every 10 minutes, offset to :x3 so
    # it does not fire in the same minute as the recent-finals arm above. It
    # walks Kalshi's settlement clock from a watermark, so a question the venue
    # finalized early is closed within one period, whatever its stored date and
    # wherever the population sweep's cursor stands. `realtime` and `expires`
    # for the reasons given on the entry above.
    "settle-kalshi-settled-feed": {
        "task": "app.tasks.settle_kalshi_settled_feed",
        "schedule": crontab(minute="3-59/10"),
        "options": {"queue": "realtime", "expires": 600},
    },
    # #7035 — the already-resolved void capture. Deliberately NOT folded into
    # the beat above: that one carries a 30-minute bar on finished games and
    # this one explains postponements, which is not urgent.
    #
    # `:17/:47` for the reason the `:09/:39` pair below documents. Every `*/5`,
    # `*/10`, `*/15` and `*/30` beat in this schedule fires on a multiple of
    # five, so a minute ending in 7 collides with none of them; `:09/:39` is
    # already taken by the grading twin; and both fires sit in the `:00`-`:44`
    # half, clear of `backfill_winners` (starts `:45`, runs ~818s), whose
    # `prob_and_datagolf` phase writes `is_winner` across every source. The
    # 240s soft limit puts the worst case at `:21`/`:51` — the second is inside
    # the omnibus window, but this task writes no grade and touches no column
    # that phase reads, so the two cannot disagree about a row.
    #
    # Twice an hour against a measured 489-row band at 60 a run drains the
    # standing population in ~4 hours and then idles, because a postponement is
    # rare against the rate games finish. `expires` is one period: a message
    # this beat could not deliver is worthless once the next selection would
    # pick the same head.
    "capture-kalshi-resolved-voids": {
        "task": "app.tasks.capture_kalshi_resolved_voids",
        "schedule": crontab(minute="17,47"),
        "kwargs": {"limit": 60},
        "options": {"queue": "realtime", "expires": 1800},
    },
    # #1121 residual — the grading twin of the beat above, which flips `status`
    # every 10 min and writes no grade.
    #
    # `:09/:39` is picked against two constraints, not one. Every `*/5`, `*/10`,
    # `*/15` and `*/30` beat in this schedule fires on a multiple of five, so
    # these minutes collide with none of them. The second constraint is the one
    # that is easy to miss: `backfill_winners` STARTS at `:45` and RUNS FOR ~818s
    # (measured 2026-09-14, 840s soft limit), so its window is `:45`-`:59` — and
    # the 492s `prob_and_datagolf` phase inside it writes `is_winner` across every
    # source. A fire at `:53` would have landed in the middle of that. These two
    # sit in the `:00`-`:44` quiet half, and the 240s soft limit puts the worst
    # case at `:13`/`:43`, both clear of the omnibus start.
    #
    # The `:39` fire also does the omnibus a favour: band 1 self-drains, so the
    # tickers it grades at `:39` have left the band by `:45` and the omnibus
    # spends those 400 slots on older rows instead of re-asking.
    #
    # `expires` is exactly one period: a run the realtime lane could not serve is
    # dropped, never queued behind its own successor.
    "grade-fresh-kalshi-settlements": {
        "task": "app.tasks.grade_fresh_kalshi_settlements",
        "schedule": crontab(minute="9,39"),
        "kwargs": {"limit": 2000},
        "options": {"queue": "realtime", "expires": 1800},
    },
    "backfill-kalshi-trade-history": {
        "task": "app.tasks.backfill_kalshi_trades",
        "schedule": crontab(minute=15, hour="5,11,17,23"),  # Every 6h, 15min after settled
        "kwargs": {"limit": 500},
        "options": {"queue": "background"},
    },
    "backfill-settled-gap-creation": {
        # #138/#995: create the freeze-gap markets (2026-06-09→07-08). Runs 30min
        # after the settled-events pass so it creates missing markets that the
        # settled/candlestick/calibration passes then enrich next cycle.
        "task": "app.tasks.backfill_settled_gap_creation",
        "schedule": crontab(minute=30, hour="5,11,17,23"),
        "kwargs": {"limit": 1500},
        "options": {"queue": "background"},
    },
    "backfill-polymarket-matchups": {
        # #173/#1024: catch-up net for matchup_title. The ingest write-hook now
        # stamps fresh poly game sub-markets at birth, but the historical backlog
        # (rows ingested before the hook) still needs the one-shot logic, and any
        # row that slips through (e.g. a sibling that named the matchup was absent
        # in the ingested batch) converges here. Idempotent (writes only where
        # missing); runs 45min after the gap-creation pass so newly-created rows
        # get a title the same cycle. Previously on-demand only (no beat).
        "task": "app.tasks.backfill_polymarket_matchups",
        "schedule": crontab(minute=45, hour="5,11,17,23"),
        "kwargs": {"all_groups": True},
        "options": {"queue": "background"},
    },
    "recover-datagolf-participation": {
        # #994: re-enabled after diagnosis (#136). The "400s" that blocked the
        # first attempt were mostly 429 rate-limits — DataGolf caps at 45 req/min
        # and the old 0.5s pacing = 120/min. The recovery now paces BEFORE every
        # request (1.5s = 40/min) and stops-and-resumes on any residual 429, so it
        # drains autonomously (the ~189-market cohort in 1-2 beats) with no manual
        # trigger. Genuinely-invalid tours (e.g. 'alt') → residual/symmetric-
        # exclude. Offset from the other datagolf tasks to avoid sharing the cap.
        "task": "app.tasks.recover_datagolf_participation",
        "schedule": crontab(minute=30, hour="4,10,16,22"),
        "kwargs": {"limit": 200},
        "options": {"queue": "background"},
    },
    "regrade-polymarket-under-signflip": {
        # #145 Item 1: dedicated task — the #137 poly Under/No sign-flip regrade
        # was a backfill_winners phase that never ran (pipeline budget-guards out
        # before calibration_prices). One cheap idempotent UPDATE; drains the
        # ~36K-row class and forward-fixes any rows the poller re-introduces.
        "task": "app.tasks.regrade_polymarket_under_signflip",
        "schedule": crontab(minute=45, hour="5,11,17,23"),
        "options": {"queue": "background"},
    },
    "unresolve-datagolf-premature": {
        # #146 Item 2: starvation sibling of the poly flip — the #137 integrity
        # block never runs (budget guard stops before calibration_prices).
        "task": "app.tasks.unresolve_datagolf_premature",
        "schedule": crontab(minute=50, hour="5,11,17,23"),
        "options": {"queue": "background"},
    },
    "null-impossible-both-sides-openings": {
        # #146 Item 2: starvation sibling of the poly flip (same reason).
        "task": "app.tasks.null_impossible_both_sides_openings",
        "schedule": crontab(minute=55, hour="5,11,17,23"),
        "options": {"queue": "background"},
    },
    "correct-both-winner-guess-side": {
        # #997: starvation sibling of the #146 integrity beats — demote the
        # guess side of both-winner mutually-exclusive binaries. Offset a few
        # minutes after the both-sides null so they never contend for the worker.
        "task": "app.tasks.correct_both_winner_guess_side",
        "schedule": crontab(minute=58, hour="5,11,17,23"),
        "options": {"queue": "background"},
    },
    "repair-openings-from-first-snapshot": {
        # #7665: Phase 0c-repair as its own beat, because the pipeline phase is
        # five `_cannot_afford` gates below an exit the task's own source calls
        # its only path — so #7648's shipped clause never executes.
        #
        # :48 @ 4,10,16,22 is chosen, not inherited. backfill_winners fires :45
        # @ 3,9,15,21 against an 840s wall, so it is done by ~:59 of the
        # previous hour; `recover_datagolf_participation` fires :30 in THESE
        # hours against a 660s hard limit, so it is done by :41; the :40-:58
        # integrity beats are in 5,11,17,23. No exact-minute beat in the file
        # fires at :48, and the every-N beats that reach it are the */2 realtime
        # poller alone — the background worker is concurrency 2 and a long
        # co-scheduled beat is how three of these siblings starved before
        # (gotcha #12/#39). Our own wall is 480s, so the run ends by :56.
        #
        # C-1 / B-12 (worker audit 2026-11-06): DAILY, the 04:48 UTC slot of
        # the four above. The drain's steady state is "examined a slice,
        # restored zero" (see `repair_openings_from_first_snapshot`), so three
        # of four runs were ~480 s of table walk that fixed nothing.
        "task": "app.tasks.repair_openings_from_first_snapshot",
        "schedule": crontab(minute=48, hour=4),
        "options": {"queue": "background"},
    },
    "compute-calibration-prices": {
        # #180 Item 1 — THE autopilot fix. `_compute_calibration_prices` was ONLY
        # a backfill_winners phase, but that pipeline budget-guards out at
        # `stopped_before: calibration_prices` on EVERY run (the 840s guard is spent
        # on resolution before it reaches the pricing step), so the pricing step
        # NEVER ran in production. Result: recent-cohort cal_prob coverage collapsed
        # (kalshi 24.2%→4.2%, poly 80.2%→9.2%, June→July 2026). Extracted to its own
        # dedicated task (same pattern as the #145/#146 integrity siblings above) so
        # it drains autonomously. Monotonic + resumable by construction: every part
        # selects `calibration_probability IS NULL` and commits per 100K batch, so a
        # soft-limit kill just resumes from the remaining NULL rows next run — it
        # NEVER restarts from scratch (gotcha #34). Runs in the empty 2/8/14/20 hour
        # windows (clear of backfill_winners :45@3,9,15,21 and the :40-:58@5,11,17,23
        # integrity beats) so it prices the freshly-resolved/nulled rows those beats
        # leave behind. 10-min soft-limit (600s) matches the task def.
        #
        # #183 Item 3 de-contention (r178: zero SCHEDULED fires observed): the
        # background worker is Standard-1X concurrency=2 (only two slots). The
        # original :15 minute collided EVERY slot with a pile-up of ~9 background
        # beats — critically `precompute-calibration-main` (minute=15 HOURLY, also a
        # 600s calibration grinder) AND `mark-resolved-futures` (:15 @ 2,8,14,20) —
        # so calibration_prices routinely arrived as the 3rd+ task at :15 and lost
        # the 2-slot race, never getting to run (gotcha #12/#39 discipline: a long
        # co-scheduled task can starve a beat on a shared worker). Moved to :10,
        # which fires only three fast */10 Redis cache-warmers (freshness-watchdog,
        # max-movement, admin-link-rate) in these hours — no 600s contender — so the
        # task now gets a free slot at dispatch. Still clear of backfill_winners and
        # the integrity beats; ordering vs the resolution beats is preserved.
        "task": "app.tasks.compute_calibration_prices",
        "schedule": crontab(minute=10, hour="2,8,14,20"),
        "options": {"queue": "heavy"},
    },
    "precompute-bookmaker-calibration": {
        # #1835 (CAL-P051): the starvation sibling the #180 fix left behind.
        # `_precompute_bookmaker_calibration` was ONLY a backfill_winners phase
        # and sat behind that pipeline's FIRST budget guard, so it never ran —
        # measured `stopped_before: "bookmaker_closing"`, successes_24h 0, runs
        # pinned at the 840s wall — the 24h Redis key expired, and the
        # `odds_api_bookmaker` source (the per-bookmaker moneyline, which
        # dominates Odds API volume) disappeared from the published payload
        # entirely. Same remedy as compute-calibration-prices above: its own
        # beat, so a heavy resolution cycle cannot starve it.
        #
        # Slot chosen the way #183 Item 3 says to choose one — by checking what
        # else fires there, not by picking a round number. The background worker
        # is Standard-1X concurrency=2, so a long co-scheduled task starves a
        # beat. At :55 the ONLY other background fire is `warm-event-concepts`
        # (*/5, a fast Redis warmer); :55 is not a multiple of 10, 15, 20 or 30,
        # so none of the other periodic warmers land on it, and hours 0/6/12/18
        # are clear of backfill_winners (:45 @ 3,9,15,21), the integrity beats
        # (:40-:58 @ 5,11,17,23) and compute-calibration-prices (:10 @ 2,8,14,20).
        #
        # Cadence was 6h, matching the refresh the 24h TTL was written for, and
        # lands 20 minutes before the hourly `precompute-calibration-main` (:15)
        # that consumes the key.
        #
        # 🔴 CAL-P1122 (#1835): 6h -> 2h, and the reason is NOT that the sweep
        # got slower. It did not. The dedicated beat above fixed STARVATION and
        # it still works; what it cannot survive is ARRIVAL. The sweep takes
        # ~196 s (measured 2026-09-12: 87 sportsbooks, 157,622 points, 434
        # chunks, 0 irreducible — 12% of its own budget), it runs on
        # `worker-background` on the MAIN app, and every release SIGTERMs that
        # worker. A release inside the ~3-minute window kills the run and
        # NOTHING RETRIES; the next attempt was six hours later.
        #
        # Against a 24h TTL that gave the key four chances a day. Measured
        # 2026-09-09 (calibration/1080): `SystemExit(-241)`, torn down 18 s
        # after release v4377. With 9-16 releases a day, four consecutive misses
        # is not a tail event — it happened on 8/29 (23 h dark), 9/9 (9 h) and
        # 9/12 (4.6 h), and each time the ENTIRE accuracy page froze, because
        # the publish gate correctly refuses a candidate short ~96K outcomes.
        #
        # 2h gives the key TWELVE chances inside one TTL instead of four. The
        # failure needs twelve consecutive kills rather than four, which is the
        # difference between "three times in four days" and "not observed".
        #
        # COST, stated because it is the whole trade: ~196 s x 12 = ~39 min/day
        # of background-worker and Postgres aggregate time, up from ~13 min. The
        # statement is bounded (`_CHUNK_TIMEOUT_S` 45 s per slice) and the queue
        # measured depth 0 at the time of the change.
        #
        # SLOT RE-CHECKED, not assumed — `*/2` is EVEN hours only, so :55 still
        # clears backfill_winners (:45 @ 3,9,15,21) and the integrity beats
        # (:40-:58 @ 5,11,17,23), which are all ODD, and
        # compute-calibration-prices is :10. `test_bookmaker_beat_does_not_
        # collide_with_the_heavy_calibration_beats` asserts the two that matter.
        #
        # This is remedy (3) of the three calibration/1080 listed on #1835.
        # Remedy (1), `acks_late` + `task_reject_on_worker_lost`, is the
        # root-ward one and is deliberately NOT taken here: it redelivers on any
        # worker loss, including losses redelivery cannot cure, which is a
        # poison-message shape on a task nobody watches at 01:00Z.
        #
        # 🔴 #8905: twelve chances stopped being enough once the run grew to
        # ~332 s and releases landed every 20-40 min — all three fires after the
        # durable survivor shipped died to a release. The writer is now in
        # HEAVY_TASKS (reason and slot cost at that entry), so it runs on
        # `worker-heavy` in `bainluck-heavy`, which main-app releases do not
        # cycle. The cadence stays: the watchdog and its 6h-gap bound read it.
        "task": "app.tasks.precompute_bookmaker_calibration",
        "schedule": crontab(minute=55, hour="*/2"),
        "options": {"queue": "heavy"},
    },
    "sync-polymarket-resolved-status": {
        "task": "app.tasks.sync_polymarket_resolved",
        "schedule": crontab(minute=30, hour="5,11,17,23"),  # Every 6h, 30min after Kalshi settled
        "options": {"queue": "background"},
    },
    "backfill-polymarket-winners": {
        "task": "app.tasks.backfill_polymarket_winners",
        "schedule": crontab(minute=45, hour="5,11,17,23"),  # Every 6h, 15min after PM sync
        "kwargs": {"limit": 10000},
        "options": {"queue": "background"},
    },
    "clob-resolve-drain": {
        "task": "app.tasks.clob_resolve_drain",
        "schedule": crontab(minute=20, hour="1,7,13,19"),  # Every 6h, clear of :40-:58 cal windows
        # #989: Batch-0 PASSED (16/16 resolved_direct hand-verified, zero wrong
        # maps, self-validating exact-label tier; revertible via the distinct
        # resolution_source). Auto-write enabled for resolved_direct /
        # resolved_name_match only; ambiguous/void stay excluded.
        "kwargs": {"limit": 300, "dry_run": False},
        "options": {"queue": "background"},
    },
    # #1912: the never-graded half of the rail above, four times a day. :41 on
    # 2/8/14/20 UTC: no other crontab fires on that minute, and it is clear of
    # backfill_winners (:45 @ 3,9,15,21) and the Gamma winner job (:45 @
    # 5,11,17,23).
    "clob-never-graded-forward": {
        "task": "app.tasks.clob_never_graded_forward",
        "schedule": crontab(minute=41, hour="2,8,14,20"),
        "kwargs": {"limit": 300, "dry_run": False},
        "options": {"queue": "background"},
    },
    "backfill-box-scores": {
        "task": "app.tasks.backfill_box_scores",
        "schedule": crontab(minute=15, hour="5,11,17,23"),  # Every 6h, offset from others
        "kwargs": {"limit": 500, "priority_calibration": True},
        "options": {"queue": "background"},
    },
    "backfill-espn-ids": {
        "task": "app.tasks.backfill_espn_ids",
        "schedule": crontab(minute=45, hour="5,11,17,23"),  # Every 6h, 30min after box scores
        "kwargs": {"limit": 1000},
        "options": {"queue": "background"},
    },
    "backfill-team-slugs": {
        # #7501 — the only writer of `teams.slug`. See `tasks/team_slug_backfill`.
        #
        # A CRONTAB, NOT AN INTERVAL, and the minutes are chosen, not rounded.
        # `test_the_unavoidable_background_floor_is_named_and_has_not_grown`
        # holds that a background interval beat slower than 180 s is not a
        # continuous floor and has to be reasoned about as a co-fire; :05/:25/:45
        # keeps every fire outside the settlement sweep's 10:31+13m window, so
        # the co-fire ceiling this beat would otherwise push on is untouched.
        #
        # Three passes an hour at 500 rows drains the measured 4,004-row backlog
        # in under three hours and then costs one indexed `slug IS NULL` scan
        # per fire for as long as the mint keeps producing pageless clubs.
        "task": "app.tasks.backfill_team_slugs",
        "schedule": crontab(minute="5,25,45"),
        "options": {"queue": "background"},
    },
    "backfill-espn-win-prob": {
        "task": "app.tasks.backfill_espn_win_prob",
        "schedule": crontab(minute=0, hour="6,12,18,0"),  # Every 6h, offset from ESPN IDs
        "kwargs": {"limit": 200},
        "options": {"queue": "background"},
    },
    "backfill-espn-win-prob-oldest": {
        # #207 Item 2: oldest-first pass drains the OLD tail the newest-first run
        # can never reach (gotcha #41). Daily so both ends make progress.
        "task": "app.tasks.backfill_espn_win_prob",
        "schedule": crontab(minute=20, hour=3),  # Daily 03:20 UTC, off-peak
        "kwargs": {"limit": 200, "oldest_first": True},
        "options": {"queue": "background"},
    },
    "backfill-canonical-keys-daily": {
        "task": "app.tasks.backfill_canonical_keys",
        "schedule": crontab(minute=30, hour=8),  # Daily at 8:30 AM UTC
        "kwargs": {"limit": 2000},
    },
    "backfill-market-shapes": {
        # Queue #194 Item 1 / Queue #260 — recompute + persist the semantics v2
        # contract (display shape in market_type; relation/exhaustive/
        # expected_winners/fingerprint in market_metadata.shape).
        # Every 20 min: rolls over all rows in bounded/resumable cursor passes,
        # recomputing on NULL / version-old / fingerprint-change and writing
        # only on change (so a converged table costs reads only).
        "task": "app.tasks.backfill_market_shapes",
        "schedule": crontab(minute="*/20"),
        "kwargs": {"limit": 40000},
        # RULING 110 (LAT-P077): moved background -> heavy under the scoped
        # two-task exception. See the note on `precompute-backfill-progress`.
        "options": {"queue": "heavy"},
    },
    "audit-canonical-keys-daily": {
        "task": "app.tasks.audit_canonical_keys",
        "schedule": crontab(minute=0, hour=9),  # Daily at 9:00 AM UTC
        "kwargs": {"limit": 50},
    },
    "snapshot-golf-leaderboard-daily": {
        "task": "app.tasks.snapshot_golf_leaderboard",
        "schedule": crontab(minute=0, hour=10),  # Daily at 10:00 AM UTC (~6am ET) — before tournament rounds start
    },
    "audit-prediction-market-links-daily": {
        "task": "app.tasks.audit_prediction_market_links",
        "schedule": crontab(minute=15, hour=9),  # Daily at 9:15 AM UTC
        "kwargs": {"limit": 50},
    },
    "audit-related-futures-daily": {
        "task": "app.tasks.audit_related_futures",
        "schedule": crontab(minute=30, hour=9),  # Daily at 9:30 AM UTC
        "kwargs": {"limit": 30},
    },
    # Note: enrich-market-hooks and enrich-market-images schedules above
    # already handle both initial generation and regeneration.
    # Note: update_event_tags, enrich_taxonomy_llm, and DataGolf polls are
    # piggybacked on discover_events and poll_all_odds respectively.
    # With dual workers (realtime + background), these could be split out
    # into standalone tasks. Kept as piggybacked for now since the pattern
    # works and reduces scheduling complexity. DataGolf hourly poll is
    # Redis-gated to 1h on discover_events; live poll is gated to 5min on
    # poll_all_odds. Admin endpoints run tasks inline (not via .delay()).
    "daily-digest": {
        "task": "app.tasks.send_daily_digest",
        "schedule": crontab(hour=13, minute=0),  # 8am ET (UTC-5) / 6am PT
        "options": {"queue": "background"},
    },
    "export-engagement-nightly": {
        "task": "app.tasks.export_engagement",
        "schedule": crontab(hour=2, minute=0),  # 2:00 AM UTC
        "options": {"queue": "background"},
    },
    "snapshot-coverage-metrics-daily": {
        "task": "app.tasks.snapshot_coverage_metrics",
        "schedule": crontab(hour=3, minute=0),  # 3:00 AM UTC daily
        "options": {"queue": "heavy"},
    },
    # Ruling 179-A (Alex, Nov 13 2026): the two old push jobs are OFF.
    # Switching one back is restoring its entry here, as it was:
    #   "daily-challenge-push": app.tasks.send_daily_challenge_push,
    #       crontab(hour=14, minute=0), queue background (7 AM PT)
    #   "big-move-alerts": app.tasks.send_big_move_alerts,
    #       crontab(minute="*/30"), queue background
    # plus its line in test_tasks_wiring's allowlist and the background census.
    # Both tasks stay registered. Guard: tests/test_old_push_jobs_off_179a.py.
    "morning-digest-daily": {
        # Queue #200: notifications v1 — one daily push of the 3-5 most
        # interesting probabilities to opted-in device tokens. Reuses cached
        # Discover interestingness (one content brain). 14:05 UTC = 7:05 AM PT
        # (staggered 5 min after the daily-challenge push).
        "task": "app.tasks.send_morning_digest",
        "schedule": crontab(hour=14, minute=5),
        "options": {"queue": "background"},
    },
    "precompute-calibration-main": {
        "task": "app.tasks.precompute_calibration_main",
        # 215-B (Fable, Nov 16 2026): admin precomputes give way to readers'
        # price refreshes on heavy. Hourly :15 -> daily 10:15 UTC (3:15 AM PT).
        # One run held a heavy slot 21 min (11:30-11:51 AM Nov 16) while the
        # 15-minute price pass queued. The main key lives 50 h
        # (`_MAIN_CACHE_TTL`) so one missed night still serves; every
        # cadence-derived constant moved with it.
        # #14845 (Dec 23 2026): 10:15 -> 12:15 UTC (4:15 AM PT). The nightly database
        # backup runs from 10:05 to about 10:58 UTC and slowed both of this job's long
        # reads. At :15 the hour's other long heavy task, `poll-kalshi`, is still 30
        # minutes away (:45 on even hours), as it was at 10:15.
        "schedule": crontab(minute=15, hour=12),
        "options": {"queue": "heavy"},
    },
    "rebuild-futures-calibration-bank": {
        "task": "app.tasks.rebuild_futures_calibration_bank",
        # Quiet-hours catch-up beats for an in-flight staged futures restage.
        # Collisions avoided: 03:07-05:42 Daily card writes, 06:40-08:00 sentinels,
        # 10:05-10:58 nightly DB backup, 11:00/11:30 heavy admin precomputes,
        # 12:15 main publish, and 01/07/13/19 time-horizon/fair-fight precomputes.
        # Self-extinguishing: exits idle in <10 ms once the served bank is caught up.
        "schedule": crontab(minute=15, hour="2,8,9,14,15,16,17,18"),
        "options": {"queue": "heavy"},
    },
    "prewarm-calibration-examples": {
        # #11527 / #14836: keep /api/calibration/examples buckets warm in 50h
        # Redis on `background` independently of `precompute_calibration_main`.
        # Scheduled at :03 (zero other `background` beats fire at :03, 3m after
        # :00 bursts drain, clear of both the :15-:37 calibration rebuild and
        # the :38-:58 heavy-sync window).
        "task": "app.tasks.prewarm_calibration_examples",
        "schedule": crontab(minute=3),
        "options": {"queue": "background", "expires": 1800},
    },
    "calibration-beat-gauge-sampler": {
        # CAL-P084 (#2007): capture each beat's fixed gauge set before the
        # single-row phase ledger is overwritten by the next one.
        #
        # TWICE per beat, and both times are chosen against known hazards
        # rather than picked round:
        #   :45 — the beat starts :15 and finishes ~:33-:37, so this is the
        #         first safe read of the row it just wrote.
        #   :05 — the redundant one. The safe DEPLOY window is :35-:05
        #         (README "PRODUCER BEAT DISCIPLINE"), so a release can SIGTERM
        #         the :45 sample; the ledger row survives until ~:35 next hour,
        #         so :05 still catches that beat. One sample per beat would make
        #         the instrument's coverage a function of the deploy schedule.
        # Both sit OUTSIDE :15-:35, so this never contends with the producer —
        # the contention CAL-P074 measured costing a cell its whole first pass.
        # Duplicate reads dedupe on `generation`, so twice per beat still banks
        # one row per beat.
        "task": "app.tasks.calibration_beat_gauge_sampler",
        "schedule": crontab(minute="5,45"),
        "options": {"queue": "background"},
    },
    "compute-time-horizon-calibration": {
        "task": "app.tasks.compute_time_horizon_calibration",
        "schedule": crontab(minute=0, hour="1,7,13,19"),  # Every 6 hours
        "options": {"queue": "heavy"},
    },
    "compute-fair-fight-comparison": {
        "task": "app.tasks.compute_fair_fight_comparison",
        "schedule": crontab(minute=15, hour="1,7,13,19"),  # Every 6 hours, offset 15min
        "options": {"queue": "heavy"},
    },
    "precompute-source-intelligence": {
        "task": "app.tasks.precompute_source_intelligence",
        # 215-B (Fable, Nov 16 2026): admin precomputes give way to readers' price refreshes on heavy: every 6 h -> daily 11:30 UTC
        # (4:30 AM PT). It died at its 600 s limit at 11:52 AM Nov 16 on a full
        # heavy; overnight it runs once on a quiet worker instead of dying 4x/day.
        # The route's CACHE_TTL is 50 h to match.
        "schedule": crontab(minute=30, hour=11),
        "options": {"queue": "heavy"},
    },
    # ── CADENCE ↔ TTL HYGIENE, LAT-P062 (Item 3). All three below cache at
    # `ex=3600` and were recomputing FOUR to SIX times per cache lifetime.
    #
    # The premise-check that gates this ran in LAT-P061 and PASSED: the writer
    # is the scheduled task itself and it `setex`es unconditionally, so these
    # caches DO extend on every pass — the mirror image of `/typeahead`'s early
    # return, where a warm read extends nothing. That matters because it means
    # the extra recomputes buy exactly NOTHING: the cache would not have expired
    # either way, so every run past the second is pure waste rather than a
    # freshness/cost trade.
    #
    # `*/30` keeps TWO refreshes inside every 3600s TTL — one is a single point
    # of failure, so the cadence is not taken to `*/60`.
    #
    # ⚠️ Worth ~20 GB/day, which is **0.7%**. This is HYGIENE, NOT A FIX, and it
    # must not be reported as one. It is folded in here only because the beat
    # file was already open for the warmer change above, and because removing
    # background read pressure from the buffer pool is the one thing that helps
    # the trigram indexes #1866 is about — a rounding error with the right sign.
    "precompute-admin-audit-all": {
        "task": "app.tasks.precompute_admin_audit_all",
        # */15 -> */30 (LAT-P062). Was 4 recomputes per 3600s TTL; now 2.
        # C-1 / B-15 (2026-11-06): hourly at :08, off the crowded :00/:30, with
        # the cache TTL raised to 2 h (`_ADMIN_HEALTH_CACHE_TTL`) so one late
        # beat never empties it. Admin pages can be up to 1 h old.
        "schedule": crontab(minute=8),
        "options": {"queue": "background"},
    },
    "precompute-admin-link-rate": {
        "task": "app.tasks.precompute_admin_link_rate",
        # */10 -> */30 (LAT-P062). Was 6 recomputes per 3600s TTL; now 2.
        # background -> heavy (#1609, LAT-P065): 71.8s p50 / 122.2s p95 on a
        # queue with ~one effective slot, for an ADMIN panel no user waits on.
        # It was directly observed holding a slot through a measured
        # `warm_typeahead` hole. It is in HEAVY_TASKS, so the loop below the
        # beat schedule would pin this to heavy regardless — stated literally
        # here so the source reads true rather than relying on the override.
        # 215-B (Fable, Nov 16 2026): admin precomputes give way to readers' price refreshes on heavy: */30 -> daily
        # 11:00 UTC (4:00 AM PT). It died at its 120 s limit at 11:54 AM Nov 16;
        # 48 attempts a day become one, on a quiet worker. Its key lives 50 h
        # (`_ADMIN_LINK_RATE_CACHE_TTL`). Admin's link-rate tile can be a day old.
        "schedule": crontab(minute=0, hour=11),
        "options": {"queue": "heavy"},
    },
    "precompute-admin-matured-linkage": {
        "task": "app.tasks.precompute_admin_matured_linkage",
        # */10 -> */30 (LAT-P062). Was 6 recomputes per 3600s TTL; now 2.
        # Matured-linkage headline (Item 2).
        # C-1 / B-15 (2026-11-06): hourly at :11, TTL 2 h — as audit-all above.
        "schedule": crontab(minute=11),
        "options": {"queue": "background"},
    },
    # #12619 / 443: A — sweep >30d /guess rows and freeze today's PT challenge at 08:05 UTC.
    "guess-daily-maintenance": {
        "task": "app.tasks.guess_daily_maintenance",
        "schedule": crontab(minute=5, hour=8),
        "options": {"queue": "background"},
    },
    # #15273 — the AI bots play today's PT /guess cards after the 08:05 freeze. The two later runs
    # ask only a bot that is still missing, and cost nothing when all three have played. On
    # `scout_nightly`, which `worker-background` serves before `background`: the providers' keys are
    # set on that app, and the games are wanted before the day's players come.
    "play-guess-bots": {
        "task": "app.tasks.play_guess_bots",
        "schedule": crontab(minute=12, hour="8,10,13"),
        "options": {"queue": SCOUT_NIGHTLY_QUEUE},
    },
    # #12031 — daily 90-day search_query_logs retention (dry-run log until SEARCH_LOG_RETENTION_ENABLED=1).
    "enforce-search-log-retention-daily": {
        "task": "app.tasks.enforce_search_log_retention",
        "schedule": crontab(minute=35, hour=8),
        "kwargs": {"retention_days": 90, "max_days": 14},
        "options": {"queue": "background"},
    },
    # #14482 / 574: A / Decision 794: A — write and stage tomorrow's PT /guess cards each evening at 03:07 UTC (7:07 PM PT, off the :00 burst) on `heavy`.
    "write-guess-daily-cards": {
        "task": "app.tasks.write_guess_daily_cards",
        "schedule": crontab(minute=7, hour=3),
        "options": {"queue": "heavy"},
    },
    # #16641 / #16642: evening recovery checks without intra-task dispatch (7:42 PM & 9:42 PM PT,
    # after the 7:25 / 9:25 PM prechecks). Skips at $0/0 LLM calls once tomorrow's draft is staged.
    "write-guess-daily-cards-recovery": {
        "task": "app.tasks.write_guess_daily_cards",
        "schedule": crontab(minute=42, hour="3,5"),
        "options": {"queue": "heavy"},
    },
    # #15141 (c7737226608 item 3): night-before live-market build check for tomorrow's PT /guess pack (7:25 PM & 9:25 PM PT).
    "precheck-tomorrow-guess-daily": {
        "task": "app.tasks.precheck_tomorrow_guess_daily",
        "schedule": crontab(minute=25, hour="3,5"),
        "options": {"queue": SCOUT_NIGHTLY_QUEUE},
    },
    # #14564 / 606: A — compute tomorrow's return forecast weights at 03:15 UTC and grade prior forecast at 15:15 UTC.
    "compute-guess-return-forecast": {
        "task": "app.tasks.compute_guess_return_forecast",
        "schedule": crontab(minute=15, hour=3),
        "options": {"queue": "background"},
    },
    "grade-guess-return-forecast": {
        "task": "app.tasks.grade_guess_return_forecast",
        "schedule": crontab(minute=15, hour=15),
        "options": {"queue": "background"},
    },
    # #14919 / 671: A — refresh Stage 2 Rodeo cards bank every 2h at :20.
    "refresh-guess-rodeo-cards": {
        "task": "app.tasks.refresh_guess_rodeo_cards",
        "schedule": crontab(minute=20, hour="*/2"),
        "options": {"queue": "background"},
    },
    # #15080: sync closed bug-report GitHub issues and email signed-in reporters.
    "sync-resolved-bug-reports-and-notify": {
        "task": "app.tasks.sync_resolved_bug_reports_and_notify",
        "schedule": crontab(minute="*/30"),
        "options": {"queue": "background"},
    },
    # #15015 / 684: A item 6 — weekly Anthropic model list watch (Mondays 15:15 UTC).
    "check-strongest-model-updates-weekly": {
        "task": "app.tasks.check_strongest_model_updates",
        "schedule": crontab(minute=15, hour=15, day_of_week=1),
        "options": {"queue": "background"},
    },
    # #15228 / 725: D — refresh 30-day bet_check_yes percentage in Redis every 15 minutes.
    "refresh-guess-bet-check-yes-pct": {
        "task": "app.tasks.refresh_guess_bet_check_yes_pct",
        "schedule": crontab(minute="4,19,34,49"),
        "options": {"queue": "background"},
    },
    # #14074 / 900 A — pre-warm live & near-upcoming event `/related-futures`
    # slots every 2 minutes across the whole day except the 10:30–10:44 UTC
    # (2:30–2:44 AM PT on Dec 25) nightly settlement sweep window (G8 == 18).
    "warm-related-futures": {
        "task": "app.tasks.warm_related_futures",
        "schedule": crontab(minute="*/2", hour="0-9,11-23"),
        "options": {"queue": FRESHNESS_WARMERS_QUEUE, "expires": 110},
    },
    "warm-related-futures-hour-10": {
        "task": "app.tasks.warm_related_futures",
        "schedule": crontab(
            minute="0,2,4,6,8,10,12,14,16,18,20,22,24,26,28,46,48,50,52,54,56,58",
            hour="10",
        ),
        "options": {"queue": FRESHNESS_WARMERS_QUEUE, "expires": 110},
    },
}

# #12042: one beat entry per category section, a minute apart after the :25 entry
# that opens the hour's report (see `precompute_category_pages`).
for _section, _minute in zip(CATEGORY_SECTION_BEAT_ORDER, CATEGORY_SECTION_MINUTES, strict=True):
    celery_app.conf.beat_schedule[
        f"precompute-category-section-{_section.replace('_', '-')}"
    ] = {
        "task": "app.tasks.precompute_category_section",
        "schedule": crontab(minute=_minute),
        "kwargs": {"section": _section},
        "options": {"queue": "background"},
    }

# Route the heavy grinder class onto the dedicated `heavy` worker. Beat entries
# pin `options["queue"]` explicitly, which OVERRIDES task_routes at dispatch
# time — so both must agree. This loop is the BACKSTOP: it flips every
# HEAVY_TASKS beat entry to the heavy queue regardless of what it was authored
# with. (See the queue-routing comment block above for the rationale.)
#
# ⚠️ IT IS A BACKSTOP AND NOT A LICENCE, and LAT-P067 fixed the debt that
# distinction had already accumulated. Because this loop always wins, NINE beat
# entries could sit in this file literally reading `"queue": "background"` (or
# carrying no `options` at all) while dispatching to `heavy` — and they did:
# the seven calibration/precompute warmers plus `poll-kalshi` and
# `match-prediction-markets`. Every one now states its real queue literally.
#
# WHY THAT MATTERED WHEN THE EFFECTIVE ROUTING WAS ALWAYS CORRECT: the source is
# what a human reads. Nine entries whose text said `background` were nine
# entries that read as evidence for "the calibration family is starving
# background" — an explanation that was FALSE, sitting in the file, in exactly
# the investigation #1609 spent windows on. A backstop that silently corrects
# the text it corrects is a backstop that makes the text lie.
#
# `test_heavy_beat_entries_pin_heavy_queue` cannot catch this: it runs after
# this loop and therefore reads the corrected value. Only a SOURCE-TEXT read
# can, which is what `test_heavy_beat_literals_match_their_effective_queue`
# does — the guard and the fix ship in one commit, deliberately, because a fix
# without the guard is a fix that decays back.
for _beat_entry in celery_app.conf.beat_schedule.values():
    if _beat_entry.get("task") in HEAVY_TASKS:
        _beat_entry.setdefault("options", {})["queue"] = "heavy"


# =============================================================================
# #5001 (THRU-B) — the founder switch that hands the hourly calibration rebuild
# to a Heroku one-off dyno.
#
# WHY A SWITCH RATHER THAN DELETING THE ENTRY
#
# The rebuild has to move off `worker-heavy` because every master merge cycles
# that worker and SIGTERMs the build in flight (D45 records the cause; runs 2580
# and 4937 both died that way, 4937 at ~110/128 phases). A Heroku one-off dyno
# is not cycled by an app release, so `scripts/run_calibration_hourly.py` run
# from Heroku Scheduler survives the deploy that would have killed the beat.
#
# But the cutover is attended and it has to be reversible by Alex alone, from
# one terminal, with no deploy: set `CALIBRATION_BEAT_DISABLED=1` and the beat
# stops; unset it and the beat is back on the next dyno restart. Deleting the
# entry in source would make the rollback a code change, which is the wrong
# shape for a switch whose whole purpose is to be flipped back in a hurry.
#
# ORDER MATTERS: this runs AFTER the heavy-queue backstop above, so the entry is
# removed from the final schedule rather than from an intermediate copy the
# backstop then re-adds a queue to.
#
# ONLY EXACTLY "1" DISABLES IT. `CALIBRATION_BEAT_DISABLED=0`, `false`, `no` and
# an empty string all leave the beat running. A switch that reads any non-empty
# string as ON turns `=0` — the thing a person types to mean OFF — into ON, and
# the failure is silent and hourly. Same test as `HEAVY_APP=1` in the Procfile
# (#5003), deliberately: two switches in one release should not have two
# different truthiness rules.
#
# Guard tests: `tests/test_calibration_hourly_job.py` asserts BOTH directions —
# the entry is present with the switch unset (so the default cannot rot to
# "disabled" unnoticed) and absent with it set to "1", plus the five non-"1"
# controls.
# =============================================================================
CALIBRATION_BEAT_DISABLED_ENV = "CALIBRATION_BEAT_DISABLED"

#: The beat entry this switch removes. Named once; the guard test imports it
#: rather than retyping the string, so a rename cannot leave the test asserting
#: something about a key that no longer exists (a vacuously green guard).
CALIBRATION_BEAT_ENTRY = "precompute-calibration-main"
CALIBRATION_RESTAGE_BEAT_ENTRY = "rebuild-futures-calibration-bank"


def apply_calibration_beat_switch(schedule: dict, env=None) -> dict:
    """Remove the hourly calibration beat entry iff the switch is exactly "1".

    Pure over ``schedule`` and ``env`` — it MUTATES and returns ``schedule`` so
    the module-level call below reads as one statement, but it reads no globals
    and no process state, which is what lets the guard test drive both branches
    without a subprocess and without touching `os.environ`.

    Idempotent, and a no-op when the entry is already gone.
    """
    source = os.environ if env is None else env
    if source.get(CALIBRATION_BEAT_DISABLED_ENV) != "1":
        return schedule
    if schedule.pop(CALIBRATION_BEAT_ENTRY, None) is not None:
        logger.info(
            "%s=1 — beat entry %r removed; the hourly calibration rebuild is "
            "expected from the Heroku Scheduler one-off "
            "(scripts/run_calibration_hourly.py). Unset it to restore the beat.",
            CALIBRATION_BEAT_DISABLED_ENV, CALIBRATION_BEAT_ENTRY,
        )
    schedule.pop(CALIBRATION_RESTAGE_BEAT_ENTRY, None)
    return schedule


apply_calibration_beat_switch(celery_app.conf.beat_schedule)


# =============================================================================
# #1609 HYGIENE — bound the lifetime of a cache-warmer beat message.
#
# ⚠️ THIS IS HYGIENE, NOT THE CURE, AND IT IS LABELLED SO ON PURPOSE.
# The cure for #1609 is the topology change above (the three multi-minute
# residents moved off `background`). This block ships BEHIND it and carries a
# registered CONTROL that predicts NO user-visible improvement from it alone:
#
#   E1  background depth falls and holds < 100 within 2 h        (expected)
#   E2  `starts_24h` falls toward real passes; the burst pattern
#       (+11 starts in 6 s of 15 ms lock-skips) disappears        (expected)
#   E3  `warm_typeahead` HOLE FREQUENCY AND DURATION UNCHANGED    (expected)
#
# E3 is the honest control. If someone later reports "expires fixed #1609",
# E3 is the row that says it did not: this shortens the QUEUE, it does not
# return a SLOT. A remedy that makes the depth number look better while the
# starvation continues is worse than no remedy, because it retires the alarm.
#
# There was no `task_expires` anywhere in this config (LAT-P064 §1922-E):
# nothing discarded a stale beat message, so `warm_typeahead`'s 10 s beat
# published 8,640 messages/day against ~2,530 measured starts and the surplus
# ripped through later in bursts. #1609's own queue sample showed the same
# shape for `precompute_discover_candidate_base` (x6 enqueued) and
# `refresh_open_commentary` (x5) — which is acceptance criterion 2 on that
# issue, "no periodic task has more than one instance enqueued at a time".
#
# THE RULE IS ONE BEAT PERIOD, not a per-task magic number. For an idempotent
# cache warmer, a message still queued when its successor is published is by
# definition superseded — running it recomputes a value that is about to be
# recomputed. `expires` is therefore set to exactly one period, and a guard
# test asserts both that every name here exists and that the value never
# exceeds the beat's own period.
#
# Deliberately NOT expired: anything that writes durable rows. Dropping a
# superseded WARM is free; dropping a superseded WRITE loses data.
# =============================================================================
_EXPIRING_WARMER_BEATS = {
    # beat name -> expires seconds.
    #
    # ⚠️⚠️ **10 -> 120, LAT-P075.** The rule "expires == one beat period" is now
    # DERIVED per beat rather than applied flat — see `derive_message_expiry_s()`
    # in `app/utils/typeahead_beat_budget.py` for the full derivation.
    #
    # 🔴 **THIS IS NOT THE PERIOD REPAIR, AND AN EARLIER DRAFT OF THIS COMMENT
    # SAID IT WAS.** The correction is recorded rather than quietly edited out,
    # because the reasoning that produced it is the reasoning a reader will
    # repeat. `expires: 10` was named as the period regression's mechanism
    # (#2014) on a 4/4 both-directions correlation, and the arithmetic below does
    # show it discarding two thirds of the warmer's messages. But discarding a
    # message and lengthening the PERIOD are different claims, and continuing to
    # sample separated them: during the long stalls the broker pile drains on the
    # first free slot either way, so the next pass starts at the same instant
    # whether the older messages were discarded or executed as no-ops.
    #
    # What this change buys is stated honestly at the bottom of this comment. The
    # period's actual cause is `--concurrency=2` on `worker-background` against
    # 57 beats, one of which is this one; see `docs/audits/latency/`.
    #
    # The old value and its reasoning are kept here because the reasoning was
    # right about a different task. It ran: `expires` bounds the MESSAGE, the beat
    # publishes every 10 s, so anything above 10 leaves several messages alive at
    # once and re-admits lapping. **That holds when a task's wall is SHORTER than
    # its beat period. `warm_typeahead`'s is 4-6x LONGER** — 39.3-61.3 s against a
    # 10 s beat — and in that regime the fires landing during a pass are not
    # superseded messages at all. They are the only start opportunities there are,
    # every one of them held off by the run lock until the pass ends, and a 10 s
    # expiry kills all of them except those published in the pass's final 10 s.
    #
    # 🔴 MEASURED, not argued. The share of fires that can execute at all is
    # `(expires + max(0, period - wall)) / period`. At expires 10, wall p50 45.7 s,
    # period p50 53.5 s that predicts **32.7 %** — and the deployed pass-ring
    # instrument's own counters read **30.5 %** (26 ringed passes + 41 counted
    # skips = 67 executions against ~220 fires over 2,196 s, 2026-08-20T02:5xZ).
    # Two thirds of the warmer's firing opportunities were discarded unexecuted.
    #
    # 120 is `MAX_LIVE_MESSAGES * CURRENT_BEAT_INTERVAL_S` (12 x 10 s) — a
    # STRUCTURAL cap on how many of this beat's messages may be alive at once, not
    # the sampled worst wall. A sampled maximum would not do, because this program
    # has now read one as a bound and been wrong twice (42.6 by 11.3 s, then
    # 53.920 by 7.36 s).
    #
    # 🔴 **THIS LINE USED TO READ "120 is `_LOCK_TTL_SECONDS`" AND THAT IS NO
    # LONGER TRUE OF EITHER HALF.** #7510 took the warmer's lock TTL to 45 and gave
    # it a renewal holder, so (a) the mirror the derivation read was stale for a
    # month, and (b) a renewed lock is bounded by the pass, not by its own TTL, so
    # "a message older than the TTL is provably not waiting on the lock" stopped
    # being an argument. The value is unchanged at 120; what it is a fact ABOUT is
    # not. See `derive_message_expiry_s` for the severance and why the sibling's
    # one-entry-life form would have been a 2.7x cut here.
    #
    # WHAT IT BUYS, claimed no wider than it was measured:
    #   1. The discard stops. Two thirds of fires became executions rather than
    #      silent drops, which is a correctness fix on its own terms — a bound is
    #      not entitled to throw away messages it was never aimed at.
    #   2. Saturation becomes READABLE. Today a wedged background pool and a quiet
    #      one produce the same evidence: no pass, no skip, nothing. With a message
    #      that outlives the pile, the backlog drains as a burst of counted
    #      `skips:lock` on the first free slot, so `skips` finally discriminates
    #      "the pool was blocked" from "nothing was published" (gotcha #53's shape:
    #      an absence that two different causes produce is not evidence).
    #   3. Up to one beat interval off each period, since a queued message can
    #      start a pass the instant the lock releases instead of waiting for the
    #      next fire. ~4 s against a p50 of 50.1 s. Small, and it is the only
    #      period effect claimed.
    #
    # COST, stated: every fire now executes, and the ones that cannot start a pass
    # take the lock-skip path at <= 71 ms measured. ~0.4 s of slot time per minute,
    # ~0.7 % of one slot. **Publishes do not change** — this bound is delivery-side
    # only — so #1609's background arrival share moves in neither direction.
    "warm-typeahead": 120,

    "precompute-discover-candidate-base": 120,   # */2 min — #1609 saw 6 enqueued

    # #2236. One period, so the flat #1609 rule applies unamended — this pass's
    # wall is far shorter than its period (a `HGETALL` when nothing is live, one
    # feed build per live shape inside a 20 s budget otherwise), so a fire that
    # could not start IS superseded. It is superseded HARDER than most: the whole
    # point of the task is to publish a payload no older than 60 s, and a message
    # that has been queued past its own period would republish a build the next
    # fire is about to redo. Expiring it is not hygiene here, it is the contract.
    "prewarm-live-feed-shapes": int(FEED_LIVE_REPUBLISH_PERIOD_S),
    "refresh-open-commentary": 180,          # 180 s — #1609 saw 5 enqueued; also the only
                                             # OpenAI caller, so dropping stale work saves spend
    "warm-event-concepts": 300,              # */5 min

    # LAT-P137. One period, so #1609's flat rule applies unamended: the pass is
    # one ~1.4 s build against a 300 s beat, so a fire that could not start IS
    # superseded by the next one — and superseded exactly, because the next fire
    # rebuilds the same census from the same predicate. The bound is DERIVED
    # from the period for the same reason the period is derived from the tier's
    # ceiling: three numbers that must agree, and only one of them typed.
    "warm-futures-categories": _futures_categories_warm_minutes() * 60,

    # #4920. One period, so #1609's flat rule applies unamended: the pass is
    # ~30 s of measurement against an 1800 s beat (C-1), so a fire that could not start
    # IS superseded by the next one — and superseded exactly, because the next
    # fire re-measures the same categories through the same route. DERIVED from
    # the period for the same reason the period is derived from the slot's TTL.
    "warm-tag-counts": _tag_counts_warm_minutes() * 60,

    # 🔴 **20 -> 180, #3364.** The old value and its reasoning are kept below,
    # because the reasoning is sound and it is the reasoning a reader will
    # repeat — it is only aimed at the wrong quantity.
    #
    # It ran: "20 s == the beat period, so the flat #1609 rule applies unamended:
    # this task's WALL (~4-8 s steady state, ~10 ms on a floor skip) is shorter
    # than its period, so a fire that could not start a pass IS a superseded
    # message and must not outlive its replacement."
    #
    # **An `expires` bound is not compared against the task's wall. It is
    # compared against DELIVERY LATENCY** — how long the message waits in the
    # broker for a free slot on `worker-background`'s `--concurrency=2` against
    # 57+ beats (#1609). The wall decides whether a delivered fire can start. It
    # says nothing about whether the fire is delivered. latency/182 wrote this on
    # #3364 and did not claim it; this is that ship.
    #
    # 🔴 MEASURED, not argued (2026-09-06, production). `schedule-adherence` reads
    # `matched_emitted` **30** in one 600 s bucket — exactly the 20 s cadence, so
    # the beat is healthy — against `matched_delivered` **0**,
    # `undelivered_fraction` 1.0, `matched_coverage_proven` true,
    # `bucket_attribution` `broker_or_worker`, `self_gated_fires` 0. Over the long
    # window: **102 starts against 2,949 expected fires, a ratio of 0.03.** Across
    # the other background warmers the delivered ratio tracks `expires` and not
    # the queue — 300 s -> 0.87, 120 s -> 0.37, 110 s -> 0.23, 20 s -> 0.03.
    #
    # 180 is `SEARCH_RESPONSE_TTL_SECONDS`, a CONSTANT and deliberately not a
    # sampled delivery latency (this program has read a sampled maximum as a
    # bound and been wrong twice). It is one entry LIFETIME of queued start
    # opportunities: a fire published inside the last TTL was published while the
    # entries this warmer keeps resident were still alive, so delivering it late
    # still does the job it was scheduled for. The derivation, its refusals and
    # the full cost statement live in
    # `search_head_warmer.derive_message_expiry_s`, which the wiring guard
    # asserts this value against.
    #
    # ⚠️ IT USED TO BE `_LOCK_TTL_SECONDS`, WHICH WAS ALSO 180, AND #3655 SEVERED
    # THAT RATHER THAN RENAMING IT. That repair derives the lock TTL from the
    # pass budget so a residual lock cannot outlive the entry it protects, which
    # puts it at 80 s. Had this bound stayed coupled, the delivery window would
    # have been cut by more than half as a side effect — on the one beat whose
    # delivered ratio the line above measures against this exact number. The
    # value does not move; what it is a fact about does.
    #
    # COST, stated and not rounded away: 9 messages alive at once, 8 of which
    # take the floor-skip path measured at 11-89 ms — under a second per pass
    # cycle. The part that is real is the passes that now run: at most one per
    # 45 s (`MIN_PASS_PERIOD_SECONDS` is the load bound and it is unchanged), at
    # 3.3-26.1 s wall each. Single-digit percent of a two-slot pool, on the queue
    # #1609 and #3480 are both about. That is the budget this beat always
    # declared — it is not a new appetite, it is the delivery of an old one.
    #
    # ⚠️ **This does not close #3539.** It makes the effective pass period the
    # ~60 s the cadence arithmetic assumes instead of the ~576 s it is today.
    # #3539 is that 60 s still not being sound against a 60 s TTL.
    #
    # W-1 (2026-11-06): 180 -> 600, re-derived by `derive_message_expiry_s` at
    # the warmer's new 600 s entry life and 60 s beat — 10 messages alive at
    # most, inside `MAX_LIVE_MESSAGES` 16.
    "warm-search-head": 600,
    "maintain-futures-chart-cache": 1500,
}

for _warmer_beat, _expires_s in _EXPIRING_WARMER_BEATS.items():
    # No silent skip: a renamed beat must fail loudly here rather than quietly
    # lose its bound. The guard test asserts the same thing at collection time.
    celery_app.conf.beat_schedule[_warmer_beat].setdefault("options", {})[
        "expires"
    ] = _expires_s


# =============================================================================
# #10983 — a heavy beat message stops being worth running once it is older than
# its own period (floor 15 minutes).
#
# Measured 2026-10-13 06:11–08:05Z: the `heavy` queue held 977 → 1,019 messages,
# ~19–20 h of FIFO backlog, and still growing. Heavy beats ask ~7,530 slot-
# seconds an hour of a two-slot worker (7,200), so the queue never drains, and
# every release or crash adds the work it loses. With no `expires`, each message
# waited its turn: `refresh_stale_futures_prices` started twice in 24 h, both
# times serving a dispatch from the previous day, and the World Series board
# (#1845) sat 5 h stale through a playoff game.
#
# Every heavy task reads current state when it runs, so a message whose next
# sibling has already been dispatched buys nothing by running late. Hence
# `expires = max(period, floor)`: in overload the queue's age settles near the
# floor, ticks are dropped across the short-period tasks in proportion, and
# hourly-and-slower tasks run at most ~15 min late instead of ~19 h.
#
# ⚠️ THIS DOES NOT ADD A SLOT. The ~5% overload remains and now shows up as
# expired messages instead of age. Capacity is a separate, attended decision.
# It also cannot touch messages ALREADY queued (they were sent without
# `expires`); that backlog drains only by an attended purge.
#
# An entry that already states `expires` keeps it. An entry whose schedule this
# cannot derive a period for gets none, and `tests/test_heavy_beat_expires_10983.py`
# fails on it, so a new shape is caught in CI rather than at import.
# =============================================================================
HEAVY_BEAT_EXPIRES_FLOOR_S = 900


def _crontab_period_seconds(schedule) -> "int | None":
    """Longest gap, in seconds, between consecutive fires of ``schedule``.

    Read from the crontab's minute/hour/day-of-week sets over one week. The
    LONGEST gap is used so an uneven schedule (``5,20,35,50``) is bounded by its
    widest interval. Returns None for anything this cannot read: a non-crontab,
    or a crontab restricted by day-of-month or month.
    """
    if not isinstance(schedule, crontab):
        return None
    if schedule.day_of_month != set(range(1, 32)) or schedule.month_of_year != set(
        range(1, 13)
    ):
        return None
    fires = sorted(
        (dow * 1440 + hour * 60 + minute) * 60
        for dow in schedule.day_of_week
        for hour in schedule.hour
        for minute in schedule.minute
    )
    if not fires:
        return None
    week = 7 * 86400
    gaps = [b - a for a, b in zip(fires, fires[1:])]
    gaps.append(fires[0] + week - fires[-1])
    return max(gaps)


def apply_heavy_beat_expires(schedule: dict) -> dict:
    """Set ``expires = max(period, floor)`` on every heavy beat entry without one."""
    for entry in schedule.values():
        options = entry.get("options") or {}
        if options.get("queue") != "heavy" or "expires" in options:
            continue
        period = _crontab_period_seconds(entry.get("schedule"))
        if period is not None:
            options["expires"] = max(period, HEAVY_BEAT_EXPIRES_FLOOR_S)
    return schedule


apply_heavy_beat_expires(celery_app.conf.beat_schedule)


# =============================================================================
# Background beat expiry (sibling of #10983's apply_heavy_beat_expires).
#
# While `heavy` (41/41), `discover_base` (1/1), and `freshness_warmers` (6/6)
# carry `expires` on every beat entry, 152 of 161 `background` beats had NO
# `expires` at all — publishing ~131.4 non-expiring messages/hour (~3,152/day)
# into a 2-slot worker (`worker-background`). Whenever the worker falls behind
# (long drains, DB contention, deploys), superseded duplicate ticks pile up
# indefinitely in FIFO order (4,333 observed on `/admin` Cockpit), starving
# every beat behind them including Polymarket winner resolution.
#
# Setting `expires = max(period, floor)` drops superseded duplicate ticks once
# the next scheduled fire has already been dispatched, matching #10983's exact
# rule while leaving explicit per-beat `expires` and explicitly exempt entries
# untouched.
# =============================================================================
BACKGROUND_BEAT_EXPIRES_FLOOR_S = 900

#: Background beat entries deliberately kept without automatic expiry.
_BACKGROUND_BEAT_EXPIRES_EXEMPT = frozenset({
    # Explicitly pinned without expiry by test_onboarding_membership_runs_daily_without_expiry.
    "refresh-onboarding-team-membership",
    # Outbound digests/exports/notifications where running a late daily/weekly
    # delivery is preferable to silently skipping that day's send.
    "daily-digest",
    "morning-digest-daily",
    "export-engagement-nightly",
    "digest-external-feature-requests-weekly",
})


def apply_background_beat_expires(schedule: dict, task_routes: dict | None = None) -> dict:
    """Set ``expires = max(period, floor)`` on periodic background beat entries without one."""
    routes = task_routes or {}
    for name, entry in schedule.items():
        if name in _BACKGROUND_BEAT_EXPIRES_EXEMPT:
            continue
        options = entry.get("options") or {}
        effective_queue = (
            options.get("queue")
            or (routes.get(entry.get("task")) or {}).get("queue")
            or "background"
        )
        if effective_queue != "background" or "expires" in options:
            continue
        sched = entry.get("schedule")
        if isinstance(sched, (int, float)) and not isinstance(sched, bool):
            period = int(sched)
        else:
            period = _crontab_period_seconds(sched)
        if period is not None and period > 0:
            entry.setdefault("options", {})["expires"] = max(
                period, BACKGROUND_BEAT_EXPIRES_FLOOR_S
            )
    return schedule


apply_background_beat_expires(celery_app.conf.beat_schedule, celery_app.conf.task_routes)


# Queue 300R Item 1 — targeted result suppression. Must run AFTER the beat
# schedule exists (it is derived from it) and after every task decorator has
# run. Beat-only tasks with no HTTP dispatcher stop writing a celery-task-meta
# key; anything an admin route can hand a task_id for keeps its result. Health
# and observability are unaffected — those read the `bainluck:task_metrics:*`
# hash written by `_tracked_run`, not the result backend. See
# app/tasks/result_retention.py for the full argument and the drift guard.
_SUPPRESSED_RESULT_TASKS = _apply_result_suppression(celery_app)


# =============================================================================
# Backward-compatible re-exports
#
# These allow existing code that does `from app.tasks import _infer_base_sport`
# or `from app.tasks import celery_app` to keep working.
# =============================================================================

from app.tasks.futures import _infer_base_sport  # noqa: E402, F401 (used by routes/futures.py)
from app.tasks.snapshots import _create_or_update_win_prob_snapshot  # noqa: E402, F401
from app.tasks.cohort_market_type import build_cohort_market_type  # noqa: E402, F401
