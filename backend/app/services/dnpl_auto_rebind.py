"""#14652: Bounded automatic DNPL startup bind and clean identity-change restart.

When Redis replaces its primary, live streams emit `identity_changed`, cleanly
drain their in-flight buffers, and exit once so Heroku restarts the worker dyno.
At startup, iff an existing active DNPL domain (`incarnation > 0`) matches our
reservation policy fingerprint and only the live Redis primary identity changed,
this module executes the existing `ActivationController` state machine under a
PostgreSQL advisory lock and durable cross-process flap limits.

No env-var toggle exists (ruling 661). Disabled seeds (`incarnation == 0` /
`state == 'disabled'`), missing authority rows, policy mismatches, rewinds,
corrupt admission fences, and flap-limit hits all stay stopped.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
import re
import time
from typing import Any, Callable
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.services.dnpl_activation import (
    ADMISSION_KEY,
    VERIFY_INITIAL_SCRIPT,
    ActivationController,
    ActivationRefused,
    activation_token,
    arguments,
    eval_once,
    require_result,
)
from app.services.dnpl_authority import (
    Authority,
    AuthorityConflict,
    AuthorityLost,
    AuthorityStore,
    AuthorityWriteUncertain,
    preparing_candidate,
)
from app.services.dnpl_operator_budget import OperatorAuthorityStore, OperatorBudgets
from app.utils.dnpl_redis_authority import namespace_keys
from app.utils.dnpl_restart_signal import STAY_COMMITTED_SENTINEL, format_primary
from app.utils.preview_reservations import ReservationPolicy

logger = logging.getLogger(__name__)

_REDIS_ID = re.compile(r"^[0-9a-f]{40}\Z")
_ADVISORY_LOCK_KEY = "dnpl_auto_rebind_v3"

FLAP_COOLDOWN_S = 300.0
FLAP_MAX_HOURLY = 2
FLAP_MAX_DAILY = 4
DEFAULT_COMMAND_BUDGET_S = 3.0
DEFAULT_LOCK_WAIT_S = 10.0


@dataclass(frozen=True)
class AutoRebindResult:
    """Outcome summary returned by `maybe_auto_rebind_on_startup`."""

    status: str
    reason: str
    changed: bool = False
    old_incarnation: int | None = None
    new_incarnation: int | None = None
    primary: tuple[str, str] | None = None
    elapsed_s: float = 0.0
    authority: Authority | None = None

    @property
    def failed(self) -> bool:
        return self.status in ("refused", "uncertain", "error")


@asynccontextmanager
async def _open_rebind_clients(
    *,
    database_url: str | None = None,
    redis_url: str | None = None,
    budgets: OperatorBudgets = OperatorBudgets(io_ms=3000, preview_ms=15000),
):
    """Create warmed bounded 2-connection PG + Redis clients and close on exit."""
    from redis.asyncio import Redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry

    raw_db = database_url or os.environ.get("DATABASE_URL")
    raw_redis = redis_url or os.environ.get("REDIS_URL")
    if not raw_db or not raw_redis:
        raise ValueError("DATABASE_URL and REDIS_URL are required for DNPL auto-rebind")

    url = make_url(raw_db)
    if url.get_backend_name() not in ("postgres", "postgresql"):
        raise ValueError("PostgreSQL required for DNPL auto-rebind")
    url = url.set(drivername="postgresql+asyncpg")

    connect_args: dict[str, Any] = {
        "timeout": max(1.0, budgets.io_s),
        "server_settings": {
            "statement_timeout": str(budgets.io_ms),
            "lock_timeout": "150",
        },
    }
    if url.host not in (None, "localhost", "127.0.0.1", "::1"):
        connect_args["ssl"] = "require"

    engine = create_async_engine(
        url,
        pool_size=2,
        max_overflow=0,
        pool_pre_ping=True,
        connect_args=connect_args,
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    redis = Redis.from_url(
        raw_redis,
        decode_responses=True,
        max_connections=1,
        socket_timeout=budgets.io_s,
        socket_connect_timeout=budgets.io_s,
        retry=Retry(NoBackoff(), 0),
        health_check_interval=0,
    )
    try:
        async with sessions() as warm:
            await warm.execute(text("SELECT 1"))
        await redis.ping()
        yield sessions, redis, budgets
    finally:
        await redis.aclose()
        await engine.dispose()


@asynccontextmanager
async def _pg_advisory_lock(
    session_factory: Callable[[], AsyncSession] | None,
    *,
    timeout_s: float = DEFAULT_LOCK_WAIT_S,
):
    """Serialize concurrent worker startups via non-blocking PG advisory lock polling."""
    if session_factory is None:
        yield
        return

    acquired = False
    async with session_factory() as lock_session:
        bind = lock_session.get_bind()
        if bind is None or bind.dialect.name != "postgresql":
            yield
            return
        deadline = time.monotonic() + timeout_s
        try:
            while True:
                got = await lock_session.scalar(
                    text("SELECT pg_try_advisory_lock(hashtext(:key))"),
                    {"key": _ADVISORY_LOCK_KEY},
                )
                if got:
                    acquired = True
                    break
                # Release only on contention miss so a held advisory lock keeps its connection pinned.
                await lock_session.rollback()
                if time.monotonic() >= deadline:
                    raise TimeoutError("timed out waiting for DNPL auto-rebind lock")
                await asyncio.sleep(0.025)
            yield
        finally:
            if acquired:
                try:
                    await lock_session.execute(
                        text("SELECT pg_advisory_unlock(hashtext(:key))"),
                        {"key": _ADVISORY_LOCK_KEY},
                    )
                    await lock_session.rollback()
                except Exception:
                    logger.warning(
                        "DNPL auto-rebind: failed releasing advisory lock cleanly",
                        exc_info=True,
                    )


async def _read_live_redis_primary(redis) -> tuple[str, str]:
    info = await redis.info("all")
    role = info.get("role")
    if isinstance(role, bytes):
        role = role.decode("utf-8", errors="replace")
    if role != "master":
        raise ActivationRefused(f"redis_role_{role or 'unknown'}")
    run_id = info.get("run_id")
    replid = info.get("master_replid")
    if isinstance(run_id, bytes):
        run_id = run_id.decode("utf-8", errors="replace")
    if isinstance(replid, bytes):
        replid = replid.decode("utf-8", errors="replace")
    if (
        not isinstance(run_id, str)
        or not isinstance(replid, str)
        or not _REDIS_ID.fullmatch(run_id)
        or not _REDIS_ID.fullmatch(replid)
    ):
        raise ActivationRefused("invalid_redis_primary_identity")
    return run_id, replid


async def _check_flap_limits(
    session_factory: Callable[[], AsyncSession] | None,
) -> str | None:
    """Enforce durable 300s cooldown, 2/60m, and 4/24h ceilings via DB clock."""
    if session_factory is None:
        return None
    async with session_factory() as session:
        row = (await session.execute(text("""
                    SELECT
                        clock_timestamp() AS now_ts,
                        MAX(bound_at) FILTER (WHERE outcome IN ('prepared', 'ready')) AS last_at,
                        COUNT(*) FILTER (
                            WHERE outcome IN ('prepared', 'ready')
                              AND bound_at >= clock_timestamp() - INTERVAL '60 minutes'
                        ) AS count_1h,
                        COUNT(*) FILTER (
                            WHERE outcome IN ('prepared', 'ready')
                              AND bound_at >= clock_timestamp() - INTERVAL '24 hours'
                        ) AS count_24h
                    FROM dnpl_auto_rebind_events
                    """))).mappings().one()
    last_at = row["last_at"]
    now_ts = row["now_ts"]
    if last_at is not None and now_ts is not None:
        if (now_ts - last_at).total_seconds() < FLAP_COOLDOWN_S:
            return "flap_cooldown_300s"
    if int(row["count_1h"] or 0) >= FLAP_MAX_HOURLY:
        return "flap_hourly_limit"
    if int(row["count_24h"] or 0) >= FLAP_MAX_DAILY:
        return "flap_daily_limit"
    return None


async def _record_rebind_event(
    session_factory: Callable[[], AsyncSession] | None,
    *,
    old_incarnation: int,
    new_incarnation: int,
    primary: tuple[str, str],
    outcome: str,
) -> int | None:
    if session_factory is None:
        return None
    async with session_factory() as session:
        async with session.begin():
            event_id = await session.scalar(
                text("""
                    INSERT INTO dnpl_auto_rebind_events
                        (bound_at, old_incarnation, new_incarnation, redis_run_id, redis_master_replid, outcome)
                    VALUES
                        (clock_timestamp(), :old_inc, :new_inc, :run_id, :replid, :outcome)
                    RETURNING id
                    """),
                {
                    "old_inc": old_incarnation,
                    "new_inc": new_incarnation,
                    "run_id": primary[0],
                    "replid": primary[1],
                    "outcome": outcome,
                },
            )
            return int(event_id) if event_id is not None else None


async def _mark_rebind_ready(
    session_factory: Callable[[], AsyncSession] | None,
    *,
    event_id: int | None,
    authority: Authority,
    old_incarnation: int | None,
) -> None:
    if session_factory is None:
        return
    async with session_factory() as session:
        async with session.begin():
            if event_id is not None:
                await session.execute(
                    text(
                        "UPDATE dnpl_auto_rebind_events "
                        "SET outcome = 'ready', bound_at = clock_timestamp() "
                        "WHERE id = :id"
                    ),
                    {"id": event_id},
                )
                return
            updated = await session.scalar(
                text("""
                    UPDATE dnpl_auto_rebind_events
                    SET outcome = 'ready', bound_at = clock_timestamp()
                    WHERE id = (
                        SELECT id FROM dnpl_auto_rebind_events
                        WHERE new_incarnation = :new_inc
                          AND redis_run_id = :run_id
                          AND redis_master_replid = :replid
                        ORDER BY id DESC
                        LIMIT 1
                    )
                    RETURNING id
                    """),
                {
                    "new_inc": authority.incarnation,
                    "run_id": authority.redis_run_id,
                    "replid": authority.redis_master_replid,
                },
            )
            if updated is None:
                await session.execute(
                    text("""
                        INSERT INTO dnpl_auto_rebind_events
                            (bound_at, old_incarnation, new_incarnation, redis_run_id, redis_master_replid, outcome)
                        VALUES
                            (clock_timestamp(), :old_inc, :new_inc, :run_id, :replid, 'ready')
                        """),
                    {
                        "old_inc": (
                            old_incarnation
                            if old_incarnation is not None
                            else max(0, authority.incarnation - 1)
                        ),
                        "new_inc": authority.incarnation,
                        "run_id": authority.redis_run_id,
                        "replid": authority.redis_master_replid,
                    },
                )


def _decode_map(raw: dict[Any, Any]) -> dict[str, str]:
    decoded: dict[str, str] = {}
    for k, v in raw.items():
        key = k.decode("utf-8", errors="replace") if isinstance(k, bytes) else str(k)
        val = v.decode("utf-8", errors="replace") if isinstance(v, bytes) else str(v)
        decoded[key] = val
    return decoded


async def _resolve_lost_arm(redis, prepared: Authority) -> bool:
    """Read-only Redis inspection after uncertain `arm`; never replays."""
    raw = await redis.hgetall(ADMISSION_KEY)
    data = _decode_map(raw or {})
    return (
        data.get("incarnation") == str(prepared.incarnation)
        and data.get("token") == activation_token(prepared)
        and data.get("state") in ("armed", "used")
    )


async def _resolve_lost_initialize(
    redis, prepared: Authority, *, budget_s: float
) -> bool:
    """Read-only `VERIFY_INITIAL_SCRIPT` after uncertain `initialize`; never replays."""
    result = await eval_once(
        redis,
        VERIFY_INITIAL_SCRIPT,
        (*namespace_keys(prepared), ADMISSION_KEY),
        arguments(prepared),
        budget_s=budget_s,
    )
    try:
        require_result(result, "initial_verified")
        return True
    except ActivationRefused:
        return False


def _refusal_reason(prefix: str, exc: BaseException) -> str:
    msg = str(exc).strip().split("\n", 1)[0]
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", msg).strip("_").lower()
    if cleaned:
        return f"{prefix}:{cleaned[:64]}"
    return prefix


async def _run_auto_rebind_locked(
    store: AuthorityStore,
    redis,
    controller: ActivationController,
    *,
    session_factory: Callable[[], AsyncSession] | None,
    expected_policy_fingerprint: str,
    started_at: float,
    command_budget_s: float,
) -> AutoRebindResult:
    try:
        current = await store.read()
    except AuthorityLost:
        return AutoRebindResult(
            status="refused",
            reason="authority_lost",
            elapsed_s=time.monotonic() - started_at,
        )

    if current.incarnation == 0 or current.state == "disabled":
        return AutoRebindResult(
            status="refused",
            reason="disabled_or_seed",
            old_incarnation=current.incarnation,
            elapsed_s=time.monotonic() - started_at,
        )

    if current.policy_fingerprint != expected_policy_fingerprint:
        return AutoRebindResult(
            status="refused",
            reason="policy_mismatch",
            old_incarnation=current.incarnation,
            elapsed_s=time.monotonic() - started_at,
        )

    try:
        live_primary = await _read_live_redis_primary(redis)
    except ActivationRefused as exc:
        return AutoRebindResult(
            status="refused",
            reason=str(exc),
            old_incarnation=current.incarnation,
            elapsed_s=time.monotonic() - started_at,
        )

    current_primary = (current.redis_run_id, current.redis_master_replid)
    old_incarnation: int | None = current.incarnation
    event_id: int | None = None

    if current.state == "ready":
        if current_primary == live_primary:
            return AutoRebindResult(
                status="noop",
                reason="already_bound",
                changed=False,
                old_incarnation=current.incarnation,
                new_incarnation=current.incarnation,
                primary=live_primary,
                elapsed_s=time.monotonic() - started_at,
                authority=current,
            )

        flap_reason = await _check_flap_limits(session_factory)
        if flap_reason is not None:
            return AutoRebindResult(
                status="refused",
                reason=flap_reason,
                old_incarnation=current.incarnation,
                primary=live_primary,
                elapsed_s=time.monotonic() - started_at,
            )

        retired = await store.read_retirement()
        if retired is not None:
            try:
                await controller.retire_after_primary_change(
                    current,
                    redis_run_id=live_primary[0],
                    redis_master_replid=live_primary[1],
                )
            except ActivationRefused as exc:
                return AutoRebindResult(
                    status="refused",
                    reason=_refusal_reason("retire_before_prepare", exc),
                    old_incarnation=current.incarnation,
                    primary=live_primary,
                    elapsed_s=time.monotonic() - started_at,
                )
            except AuthorityWriteUncertain:
                if await store.read_retirement() is not None:
                    return AutoRebindResult(
                        status="uncertain",
                        reason="uncertain:retire_before_prepare",
                        old_incarnation=current.incarnation,
                        primary=live_primary,
                        elapsed_s=time.monotonic() - started_at,
                    )

        candidate = preparing_candidate(
            current,
            namespace=uuid4(),
            operation_id=uuid4(),
            redis_run_id=live_primary[0],
            redis_master_replid=live_primary[1],
            policy_fingerprint=expected_policy_fingerprint,
        )
        try:
            prepared = await store.prepare(current, candidate)
        except AuthorityWriteUncertain:
            actual = await store.read()
            if actual != candidate:
                return AutoRebindResult(
                    status="uncertain",
                    reason="uncertain:prepare",
                    old_incarnation=current.incarnation,
                    primary=live_primary,
                    elapsed_s=time.monotonic() - started_at,
                )
            prepared = actual
        except AuthorityConflict as exc:
            return AutoRebindResult(
                status="refused",
                reason=_refusal_reason("prepare_conflict", exc),
                old_incarnation=current.incarnation,
                primary=live_primary,
                elapsed_s=time.monotonic() - started_at,
            )

        event_id = await _record_rebind_event(
            session_factory,
            old_incarnation=current.incarnation,
            new_incarnation=prepared.incarnation,
            primary=live_primary,
            outcome="prepared",
        )
    elif current.state == "preparing":
        if current_primary != live_primary:
            return AutoRebindResult(
                status="refused",
                reason="preparing_other_primary",
                old_incarnation=current.incarnation,
                primary=live_primary,
                elapsed_s=time.monotonic() - started_at,
            )
        prepared = current
        retired_before = await store.read_retirement()
        old_incarnation = (
            retired_before.incarnation
            if retired_before is not None
            else max(0, prepared.incarnation - 1)
        )
    else:
        return AutoRebindResult(
            status="refused",
            reason=f"unsupported_state:{current.state}",
            old_incarnation=current.incarnation,
            primary=live_primary,
            elapsed_s=time.monotonic() - started_at,
        )

    step = await store.activation_step(prepared)

    if step == 0:
        try:
            await controller.arm(prepared)
            step = 1
        except ActivationRefused as exc:
            return AutoRebindResult(
                status="refused",
                reason=_refusal_reason("arm", exc),
                old_incarnation=old_incarnation,
                new_incarnation=prepared.incarnation,
                primary=live_primary,
                elapsed_s=time.monotonic() - started_at,
            )
        except (AuthorityWriteUncertain, AuthorityConflict):
            return AutoRebindResult(
                status="uncertain",
                reason="uncertain:arm_pg",
                old_incarnation=old_incarnation,
                new_incarnation=prepared.incarnation,
                primary=live_primary,
                elapsed_s=time.monotonic() - started_at,
            )
        except Exception:
            if await store.activation_step(prepared) == 1 and await _resolve_lost_arm(
                redis, prepared
            ):
                step = 1
            else:
                return AutoRebindResult(
                    status="uncertain",
                    reason="uncertain:arm",
                    old_incarnation=old_incarnation,
                    new_incarnation=prepared.incarnation,
                    primary=live_primary,
                    elapsed_s=time.monotonic() - started_at,
                )

    if step == 1:
        try:
            await controller.initialize(prepared)
            step = 2
        except ActivationRefused as exc:
            return AutoRebindResult(
                status="refused",
                reason=_refusal_reason("initialize", exc),
                old_incarnation=old_incarnation,
                new_incarnation=prepared.incarnation,
                primary=live_primary,
                elapsed_s=time.monotonic() - started_at,
            )
        except (AuthorityWriteUncertain, AuthorityConflict):
            return AutoRebindResult(
                status="uncertain",
                reason="uncertain:initialize_pg",
                old_incarnation=old_incarnation,
                new_incarnation=prepared.incarnation,
                primary=live_primary,
                elapsed_s=time.monotonic() - started_at,
            )
        except Exception:
            if await store.activation_step(
                prepared
            ) == 2 and await _resolve_lost_initialize(
                redis, prepared, budget_s=command_budget_s
            ):
                step = 2
            else:
                return AutoRebindResult(
                    status="uncertain",
                    reason="uncertain:initialize",
                    old_incarnation=old_incarnation,
                    new_incarnation=prepared.incarnation,
                    primary=live_primary,
                    elapsed_s=time.monotonic() - started_at,
                )

    if step != 2:
        return AutoRebindResult(
            status="refused",
            reason=f"unexpected_activation_step:{step}",
            old_incarnation=old_incarnation,
            new_incarnation=prepared.incarnation,
            primary=live_primary,
            elapsed_s=time.monotonic() - started_at,
        )

    try:
        ready_authority = await controller.ready(prepared)
    except ActivationRefused as exc:
        return AutoRebindResult(
            status="refused",
            reason=_refusal_reason("ready", exc),
            old_incarnation=old_incarnation,
            new_incarnation=prepared.incarnation,
            primary=live_primary,
            elapsed_s=time.monotonic() - started_at,
        )
    except AuthorityWriteUncertain:
        if await controller.read_ready(prepared):
            ready_authority = await store.read()
        else:
            return AutoRebindResult(
                status="uncertain",
                reason="uncertain:ready",
                old_incarnation=old_incarnation,
                new_incarnation=prepared.incarnation,
                primary=live_primary,
                elapsed_s=time.monotonic() - started_at,
            )
    except Exception:
        if await controller.read_ready(prepared):
            ready_authority = await store.read()
        else:
            return AutoRebindResult(
                status="uncertain",
                reason="uncertain:ready",
                old_incarnation=old_incarnation,
                new_incarnation=prepared.incarnation,
                primary=live_primary,
                elapsed_s=time.monotonic() - started_at,
            )

    await _mark_rebind_ready(
        session_factory,
        event_id=event_id,
        authority=ready_authority,
        old_incarnation=old_incarnation,
    )

    if await store.read_retirement() is not None:
        try:
            await controller.retire(ready_authority)
        except Exception as exc:
            logger.warning(
                "DNPL auto-rebind ready at incarnation %d but predecessor cleanup deferred (%s)",
                ready_authority.incarnation,
                type(exc).__name__,
            )

    elapsed_s = time.monotonic() - started_at
    logger.warning(
        "DNPL auto-rebind complete: incarnation %s -> %d in %.2fs",
        old_incarnation,
        ready_authority.incarnation,
        elapsed_s,
    )
    return AutoRebindResult(
        status="bound",
        reason="bound",
        changed=True,
        old_incarnation=old_incarnation,
        new_incarnation=ready_authority.incarnation,
        primary=live_primary,
        elapsed_s=elapsed_s,
        authority=ready_authority,
    )


async def maybe_auto_rebind_on_startup(
    *,
    store: AuthorityStore | None = None,
    redis=None,
    session_factory: Callable[[], AsyncSession] | None = None,
    policy_fingerprint: str | None = None,
    database_url: str | None = None,
    redis_url: str | None = None,
    command_budget_s: float = DEFAULT_COMMAND_BUDGET_S,
) -> AutoRebindResult:
    """Safely auto-bind DNPL at WS worker startup iff primary identity changed."""
    started_at = time.monotonic()
    expected_fp = policy_fingerprint or ReservationPolicy.configured().fingerprint
    try:
        if store is not None and redis is not None:
            resolved_factory = session_factory or getattr(store, "sessions", None)
            async with _pg_advisory_lock(resolved_factory):
                controller = ActivationController(
                    store, redis, command_budget_s=command_budget_s
                )
                return await _run_auto_rebind_locked(
                    store,
                    redis,
                    controller,
                    session_factory=resolved_factory,
                    expected_policy_fingerprint=expected_fp,
                    started_at=started_at,
                    command_budget_s=command_budget_s,
                )

        budgets = OperatorBudgets(
            io_ms=max(1, min(5000, int(command_budget_s * 1000))),
            preview_ms=15000,
        )
        async with _open_rebind_clients(
            database_url=database_url,
            redis_url=redis_url,
            budgets=budgets,
        ) as (sessions, owned_redis, _):
            owned_store = OperatorAuthorityStore(sessions, budgets)
            async with _pg_advisory_lock(sessions):
                controller = ActivationController(
                    owned_store, owned_redis, command_budget_s=command_budget_s
                )
                return await _run_auto_rebind_locked(
                    owned_store,
                    owned_redis,
                    controller,
                    session_factory=sessions,
                    expected_policy_fingerprint=expected_fp,
                    started_at=started_at,
                    command_budget_s=command_budget_s,
                )
    except Exception as exc:
        elapsed_s = time.monotonic() - started_at
        logger.warning(
            "DNPL startup auto-rebind failed cleanly (%s) in %.2fs; continuing committed WS delivery",
            type(exc).__name__,
            elapsed_s,
        )
        return AutoRebindResult(
            status="error",
            reason=f"error:{type(exc).__name__}",
            elapsed_s=elapsed_s,
        )


_HEALTH_CACHE_TTL_S = 30.0
_HEALTH_ERROR_CACHE_TTL_S = 10.0
_HEALTH_QUERY_TIMEOUT_S = 0.25
_HEALTH_CACHE: dict[str, Any] = {
    "value": None,
    "expires_at": 0.0,
}

_HEALTH_SQL = text("""
    SELECT
        MAX(bound_at) FILTER (WHERE outcome = 'ready') AS last_at,
        COUNT(*) FILTER (
            WHERE outcome = 'ready'
              AND bound_at >= NOW() - INTERVAL '24 hours'
        ) AS count_24h
    FROM dnpl_auto_rebind_events
    """)


def reset_auto_rebind_health_cache_for_tests() -> None:
    _HEALTH_CACHE["value"] = None
    _HEALTH_CACHE["expires_at"] = 0.0


async def read_auto_rebind_health(
    session_factory: Callable[[], AsyncSession] | None = None,
    *,
    timeout_s: float = _HEALTH_QUERY_TIMEOUT_S,
) -> tuple[str | None, int | None]:
    """Read last completed auto-rebind timestamp and 24h count for `/api/health`.

    Bounded to `timeout_s` (250ms default) with a 150ms PostgreSQL statement
    timeout and a 30s in-process cache on web workers so uptime monitors never
    stall on a slow database.
    """
    now = time.monotonic()
    cached_value = _HEALTH_CACHE["value"]
    if (
        session_factory is None
        and cached_value is not None
        and now < float(_HEALTH_CACHE["expires_at"])
    ):
        return cached_value

    try:
        async with asyncio.timeout(timeout_s):
            if session_factory is None:
                from app.services.database import engine

                async with engine.connect() as conn:
                    if (
                        getattr(getattr(conn, "dialect", None), "name", None)
                        == "postgresql"
                    ):
                        await conn.execute(
                            text("SET LOCAL statement_timeout = '150ms'")
                        )
                        await conn.execute(text("SET LOCAL lock_timeout = '100ms'"))
                    res = await conn.execute(_HEALTH_SQL)
                    row = res.mappings().one_or_none() if res is not None else None
            else:
                async with session_factory() as session:
                    bind = session.get_bind()
                    if (
                        getattr(getattr(bind, "dialect", None), "name", None)
                        == "postgresql"
                    ):
                        await session.execute(
                            text("SET LOCAL statement_timeout = '150ms'")
                        )
                        await session.execute(text("SET LOCAL lock_timeout = '100ms'"))
                    res = await session.execute(_HEALTH_SQL)
                    row = res.mappings().one_or_none() if res is not None else None
        if not row:
            result: tuple[str | None, int] = (None, 0)
        else:
            last_at = row.get("last_at")
            if isinstance(last_at, datetime):
                if last_at.tzinfo is None:
                    last_at = last_at.replace(tzinfo=timezone.utc)
                last_str: str | None = last_at.isoformat()
            else:
                last_str = None
            result = (last_str, int(row.get("count_24h") or 0))
        if session_factory is None:
            _HEALTH_CACHE["value"] = result
            _HEALTH_CACHE["expires_at"] = time.monotonic() + _HEALTH_CACHE_TTL_S
        return result
    except Exception:
        err_result: tuple[str | None, int | None] = (None, None)
        if session_factory is None:
            _HEALTH_CACHE["value"] = err_result
            _HEALTH_CACHE["expires_at"] = time.monotonic() + _HEALTH_ERROR_CACHE_TTL_S
        return err_result


def _cli_main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    result = asyncio.run(maybe_auto_rebind_on_startup())
    payload = {
        "status": result.status,
        "reason": result.reason,
        "changed": result.changed,
        "old_incarnation": result.old_incarnation,
        "new_incarnation": result.new_incarnation,
        "failed_primary": (
            format_primary(result.primary)
            if result.failed and result.primary is not None
            else (STAY_COMMITTED_SENTINEL if result.failed else None)
        ),
        "elapsed_s": round(result.elapsed_s, 3),
    }
    print(json.dumps(payload, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
