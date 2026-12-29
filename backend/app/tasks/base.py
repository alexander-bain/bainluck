"""
Shared infrastructure for Celery tasks: engine, session, async helpers.
"""

import asyncio
import inspect
import logging
import sys

from contextlib import asynccontextmanager, nullcontext
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.services.database import DATABASE_URL, build_connect_args
from app.utils import ws_json

logger = logging.getLogger(__name__)


def _get_task_engine(
    *,
    statement_timeout_ms: int | None = None,
    lock_timeout_ms: int | None = None,
    idle_in_transaction_session_timeout_ms: int | None = None,
    retain_full_pool: bool = False,
    pool_pre_ping: bool = True,
):
    """Create a fresh async engine for Celery task execution.

    This creates a new engine that's bound to the current event loop,
    avoiding the 'attached to a different loop' errors when reusing
    the module-level engine across Celery task invocations.

    #3776: the connect args come from ``build_connect_args`` rather than being
    rebuilt here. This engine is the one that serves every Celery task — the
    calibration build included — so it is the engine whose sessions were
    resting at an UNBOUNDED ``statement_timeout`` and leaving orphaned Postgres
    backends behind on every release-time SIGKILL.

    #4482: the two optional budgets go down the same channel, per engine. They
    are why this function takes arguments at all — see ``build_connect_args``
    for why a per-job budget cannot be a ``SET`` or a ``SET LOCAL`` on the
    session and has to be a property of the connection.

    Socket consumers retain all five permitted connections between flushes.
    With three concurrent event stamps plus a price writer, retaining only
    three closes a connection after each overlapping batch and makes the next
    batch connect again. Other tasks retain their existing 3 + 2 pool.

    #10090: ``pool_pre_ping`` is False only for a socket consumer whose
    ``WS_CONSUMER_POOL_PRE_PING`` is off (``app.tasks.ws_consumer_sessions``).
    """
    if idle_in_transaction_session_timeout_ms is not None:
        connect_args = build_connect_args(
            DATABASE_URL,
            statement_timeout_ms=statement_timeout_ms,
            lock_timeout_ms=lock_timeout_ms,
            idle_in_transaction_session_timeout_ms=idle_in_transaction_session_timeout_ms,
        )
    else:
        connect_args = build_connect_args(
            DATABASE_URL,
            statement_timeout_ms=statement_timeout_ms,
            lock_timeout_ms=lock_timeout_ms,
        )

    # #10090: socket consumers decode JSONB rows on the saturated venue loops,
    # so theirs use the fast parser (``app.utils.ws_json``; ``WS_FAST_JSON=0``
    # undoes it). Every other engine is asked exactly what it was asked before.
    fast_json = {}
    if retain_full_pool and ws_json.fast_json_enabled():
        fast_json["json_deserializer"] = ws_json.loads

    return create_async_engine(
        DATABASE_URL,
        pool_pre_ping=pool_pre_ping,
        pool_size=_consumer_pool_size() if retain_full_pool else 3,
        max_overflow=0 if retain_full_pool else 2,
        pool_recycle=1800,
        hide_parameters=True,
        connect_args=connect_args,
        **fast_json,
    )


def _consumer_pool_size() -> int:
    """#10090 — a socket consumer's pool: its stamp workers plus two writers.

    Each of the refresher's ``FRESH_STAMP_WORKERS`` session slots holds one
    connection, beside the price writer's and the standalone writer's. Today's
    3 workers keep today's 5; never below it. Raising the workers without the
    pool would leave the writers queued for a connection behind the stamps.
    """
    from app.tasks.live_blend_refresh import FRESH_STAMP_WORKERS

    return max(5, FRESH_STAMP_WORKERS + 2)


@asynccontextmanager
async def get_task_session(
    *,
    reuse_publication_client: bool = False,
    statement_timeout_ms: int | None = None,
    lock_timeout_ms: int | None = None,
    idle_in_transaction_session_timeout_ms: int | None = None,
    engine=None,
):
    """Create a fresh async session for Celery task execution.

    ``reuse_publication_client`` opts a frequent publisher into one lazy
    pass-owned Redis client, closed after the final commit/drain. Other tasks
    retain the standalone per-batch lifecycle.

    This creates a new engine and session maker bound to the current
    event loop, avoiding conflicts between Celery's forked processes
    and asyncio event loops.

    #4482 — HOW TO ARM A TIGHTER BUDGET THAN THE RESTING ONE. Pass
    ``statement_timeout_ms`` / ``lock_timeout_ms`` here; do NOT execute a bare
    ``SET statement_timeout`` on the yielded session. The session releases its
    connection to the pool at every ``commit()``, and once ``pool_recycle``
    (1800 s, in :func:`_get_task_engine`) or ``pool_pre_ping`` replaces it, the
    fresh connection has
    none of your ``SET``s — the statement bound silently reverts to the resting
    30 minutes and ``lock_timeout``, which has no resting value, to unbounded.
    These kwargs reach the connection through asyncpg's startup packet, so
    every connection this engine ever opens carries them. A guard test
    (``tests/test_task_session_query_budget_4482.py``) refuses a bare ``SET`` of
    either GUC anywhere in ``app/`` so the ninth site cannot land.

    ``SET LOCAL`` remains correct — and is untouched by this — where the bound
    is meant to end with its transaction, which is most of ``backfill_winners``
    and all of ``calibration_main_build``.

    #2471 — ``engine=`` LENDS A CALLER-OWNED ENGINE. A long-running socket
    consumer (``app.tasks.ws_consumer_sessions``) keeps one engine for its whole
    run instead of paying a connect per flush. The session and transaction are
    still fresh and identical to the default path; only the engine is borrowed,
    so it is NOT disposed here — its owner disposes it. Budgets are per-engine
    (#4482), so they cannot be combined with a lent engine. Omitted ⇒ today's
    behaviour exactly: a fresh engine, disposed on every exit path.
    """
    owns_engine = engine is None
    if not owns_engine and (
        statement_timeout_ms is not None
        or lock_timeout_ms is not None
        or idle_in_transaction_session_timeout_ms is not None
    ):
        raise ValueError(
            "statement/lock/idle-in-transaction budgets are per-engine; "
            "they cannot apply to a lent engine"
        )
    if owns_engine:
        if idle_in_transaction_session_timeout_ms is not None:
            engine = _get_task_engine(
                statement_timeout_ms=statement_timeout_ms,
                lock_timeout_ms=lock_timeout_ms,
                idle_in_transaction_session_timeout_ms=idle_in_transaction_session_timeout_ms,
            )
        else:
            engine = _get_task_engine(
                statement_timeout_ms=statement_timeout_ms,
                lock_timeout_ms=lock_timeout_ms,
            )
    session_maker = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False
    )
    # engine.dispose() MUST run on every exit path — normal, exception, or the
    # caller breaking early (GeneratorExit). Previously it sat after the
    # `async with session_maker()` block with no finally, so any exception
    # propagating out of the yielded body (e.g. a query hitting its
    # statement_timeout in _compute_fair_fight_comparison) skipped it and leaked
    # the freshly-created engine's connection pool → GC-reaped "non-checked-in
    # connection" alerts (#1162, ~113/24h). The outer try/finally closes that hole.
    try:
        from app.utils.nonvenue_live_push import (
            nonvenue_publication_scope,
            publish_committed_nonvenue_frames,
        )

        async with session_maker() as session, (
            nonvenue_publication_scope(session)
            if reuse_publication_client else nullcontext()
        ):
            try:
                yield session
                await session.commit()
                await publish_committed_nonvenue_frames(session)
            except Exception:
                await session.rollback()
                raise
            finally:
                await session.close()
    finally:
        if owns_engine:
            await engine.dispose()


def open_task_session_with_idle_timeout(
    session_factory,
    *,
    idle_in_transaction_session_timeout_ms: int,
):
    """Open ``session_factory`` with an opt-in idle-in-transaction budget (#16877).

    Existing unit/integration test doubles sometimes replace ``get_task_session``
    with a zero-argument callable (``lambda: _CM()``). Call ``session_factory``
    with ``idle_in_transaction_session_timeout_ms`` whenever it accepts that
    keyword argument (or ``**kwargs``), and fall back to a zero-arg call only
    for narrow test doubles that declare no matching parameter.
    """
    try:
        sig = inspect.signature(session_factory)
    except (TypeError, ValueError):
        return session_factory(
            idle_in_transaction_session_timeout_ms=idle_in_transaction_session_timeout_ms
        )
    params = sig.parameters
    accepts_kw = "idle_in_transaction_session_timeout_ms" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    if accepts_kw:
        return session_factory(
            idle_in_transaction_session_timeout_ms=idle_in_transaction_session_timeout_ms
        )
    return session_factory()


async def tag_task_session(
    db,
    *,
    task: str,
    run_generation=None,
    owner: str | None = None,
    build: str | None = None,
) -> dict:
    """Make this backend say who it is, and report back who it turned out to be.

    Queue 300B Item 1. Two calibration backends have been pinning xmin on
    production since 2026-08-02 with an EMPTY ``application_name``, so the only
    evidence of ownership available to C127's containment contract was client
    address and age — the two forms of evidence it explicitly refuses as
    authority. Every future scheduled calibration session announces itself
    instead.

    Three deliberate choices:

    * **``set_config(..., is_local => true)``, not ``SET application_name``.**
      Transaction-scoped, so the tag evaporates at the next COMMIT or ROLLBACK.
      That is what makes it impossible for a tag to outlive its work and be
      inherited by whatever borrows the pooled connection next. A session-level
      ``SET`` would need a matching RESET on every exit path, and the exit path
      that matters here is SIGKILL, which does not run any.
    * **Bind parameter, not interpolation.** The tag can never alter what the
      statement means. ``set_config`` takes a value argument, so there is no
      reason to build this string into SQL, and one very good reason not to.
    * **Best effort.** A backend that cannot be tagged still has to run. The
      failure is logged and the caller learns the tag did not stick, rather than
      losing an hourly build over a label.

    Returns ``{"application_name", "backend_pid", "applied"}`` so the caller can
    put the *server-side* identity in its durable ledger. That is the join that
    turns a future ``pg_stat_activity`` row into a named run.
    """
    from app.utils.db_session_identity import build_session_tag, current_build_id

    tag = build_session_tag(
        task=task,
        build=build if build is not None else current_build_id(),
        run_generation=run_generation,
        owner=owner,
    )
    try:
        row = (
            await db.execute(
                text(
                    "SELECT set_config('application_name', :tag, true) AS name, "
                    "pg_backend_pid() AS pid"
                ),
                {"tag": tag},
            )
        ).first()
        return {
            "application_name": row.name if row is not None else tag,
            "backend_pid": row.pid if row is not None else None,
            "applied": True,
        }
    except Exception as exc:  # noqa: BLE001 — a label must never fail a build
        logger.warning("could not tag task session for %s: %s", task, exc)
        return {"application_name": tag, "backend_pid": None, "applied": False}


#: The longest a finished job may spend closing its cache connection.
CACHE_CLOSE_CAP_S = 2.0


async def _close_job_cache_connection() -> None:
    """Close the shared cache connection, if this job opened one."""
    request_cache = sys.modules.get("app.utils.request_cache")
    if request_cache is None:
        return
    try:
        await asyncio.wait_for(
            request_cache.close_shared_async_redis(), timeout=CACHE_CLOSE_CAP_S
        )
    except Exception:  # a finished job is never lost over a close
        logger.debug("job cache connection close failed", exc_info=True)


async def _run_then_close_cache(coro):
    try:
        return await coro
    finally:
        await _close_job_cache_connection()


def run_async(coro):
    """Helper to run async code in sync context.

    Uses asyncio.run() which properly manages the event loop lifecycle,
    ensuring clean startup and shutdown of the loop and any pending tasks.

    #14798: the loop is closed when the job ends, so the shared cache connection
    the job opened is closed first, while its loop still runs, whether the job
    finished or failed. Left open, it made the next job in the same process lose
    its first cache read and log "Fatal error on SSL protocol". Start a job's
    loop through here, never through a bare ``asyncio.run``.
    """
    return asyncio.run(_run_then_close_cache(coro))
