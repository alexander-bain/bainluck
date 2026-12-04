"""Per-request wall-clock deadline and PostgreSQL statement cancellation for futures charts (#14002).

Pure utility with zero ``app.routes`` imports so CodeQL cannot form a cycle
and route guards on ``routes/futures.py`` remain unambiguous.
"""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
import inspect
import logging
import time
from typing import TYPE_CHECKING, Any, Awaitable, Callable, TypeVar

from sqlalchemy import text

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

#: Total budget per inline web build of ``/api/futures/{id}/history`` or
#: ``/api/futures/{id}/probability-timeline`` (#14002 / #14540: kept strictly
#: under Uvicorn's 5.0 s worker ping timeout so a slow build returns 504
#: instead of stalling the healthcheck thread and triggering SIGKILL / H13).
FUTURES_CHART_TIMEOUT_MS: int = 3_500

CURRENT_CHART_DEADLINE: ContextVar[float | None] = ContextVar(
    "futures_chart_deadline",
    default=None,
)

#: Set only inside off-request-path background workers building ``resp:*`` rows.
BYPASS_OFF_PATH_CHART_GATE: ContextVar[bool] = ContextVar(
    "bypass_off_path_chart_gate",
    default=False,
)

_PY_WAIT_GRACE_S: float = 0.25
_MIN_PY_WAIT_S: float = 0.05

T = TypeVar("T")


class ChartBudgetExceeded(Exception):
    """Raised when a futures chart request exhausts its wall-clock budget."""


def _session_is_postgres(db: Any) -> bool:
    """Return True only when ``db`` is bound to a PostgreSQL engine."""
    try:
        bind = db.get_bind()
    except Exception:
        return False
    if inspect.iscoroutine(bind):
        bind.close()
        return False
    dialect = getattr(bind, "dialect", None)
    return getattr(dialect, "name", None) == "postgresql"


def new_chart_deadline(timeout_ms: int | None = None) -> float:
    """Return a monotonic deadline for a chart request."""
    budget_ms = FUTURES_CHART_TIMEOUT_MS if timeout_ms is None else int(timeout_ms)
    return time.monotonic() + (budget_ms / 1000.0)


def remaining_budget_ms(deadline: float) -> int:
    """Return remaining whole milliseconds until ``deadline``, or raise if exhausted."""
    remaining = int((deadline - time.monotonic()) * 1000)
    if remaining <= 0:
        raise ChartBudgetExceeded("Futures chart wall-clock budget exhausted")
    return remaining


def is_query_timeout(exc: BaseException) -> bool:
    """Return True if ``exc`` (or its wrapped cause) is a PG ``57014`` cancellation."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if type(cur).__name__ in {"QueryCanceledError", "QueryCanceled"}:
            return True
        for attr in ("sqlstate", "pgcode"):
            if getattr(cur, attr, None) == "57014":
                return True
        cur = getattr(cur, "orig", None) or cur.__cause__
    return False


async def apply_chart_statement_timeout(db: "AsyncSession", deadline: float) -> int:
    """Set transaction-scoped ``SET LOCAL statement_timeout`` to remaining budget.

    Never sets ``0`` because PostgreSQL interprets ``0`` as unbounded.
    """
    remaining = remaining_budget_ms(deadline)
    applied_ms = max(1, remaining)
    if _session_is_postgres(db):
        await db.execute(text(f"SET LOCAL statement_timeout = {applied_ms}"))
    return applied_ms


async def safe_rollback(db: "AsyncSession") -> None:
    """Best-effort rollback after timeout cancellation without raising over the 504."""
    try:
        await db.rollback()
    except Exception as exc:
        logger.debug("futures_chart_rollback_ignored: %s", type(exc).__name__)


async def run_bounded_db_stage(
    db: "AsyncSession",
    deadline: float,
    awaitable_factory: Callable[[], Awaitable[T]],
) -> T:
    """Run one DB stage bounded by both PG ``SET LOCAL statement_timeout`` and ``asyncio.wait_for``."""
    applied_ms = await apply_chart_statement_timeout(db, deadline)
    wait_s = max(_MIN_PY_WAIT_S, applied_ms / 1000.0 + _PY_WAIT_GRACE_S)
    try:
        return await asyncio.wait_for(awaitable_factory(), timeout=wait_s)
    except asyncio.TimeoutError as exc:
        await safe_rollback(db)
        raise ChartBudgetExceeded("Futures chart DB stage timed out") from exc
    except Exception as exc:
        if is_query_timeout(exc):
            await safe_rollback(db)
            raise ChartBudgetExceeded("Futures chart PostgreSQL statement_timeout triggered") from exc
        raise


async def run_budgeted_db_call(
    db: "AsyncSession",
    awaitable_factory: Callable[[], Awaitable[T]],
) -> T:
    """Run one DB stage bounded by ``CURRENT_CHART_DEADLINE`` when active, else directly."""
    deadline = CURRENT_CHART_DEADLINE.get()
    if deadline is None:
        return await awaitable_factory()
    return await run_bounded_db_stage(db, deadline, awaitable_factory)


async def run_bounded_stage(
    deadline: float,
    awaitable_factory: Callable[[], Awaitable[T]],
) -> T:
    """Run a non-DB async chart stage bounded by remaining ``deadline``."""
    remaining = remaining_budget_ms(deadline)
    wait_s = max(0.01, remaining / 1000.0)
    try:
        return await asyncio.wait_for(awaitable_factory(), timeout=wait_s)
    except asyncio.TimeoutError as exc:
        raise ChartBudgetExceeded("Futures chart async stage timed out") from exc
