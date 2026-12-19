"""Isolated L1/L2 SWR cache and singleflight policy for ``GET /api/events`` (#14074).

``GET /api/events`` (including ``/sports/[key]`` with ``league_page=true``) is
purely public, reader-independent event data polled repeatedly by browser tabs
and native clients. Without a route cache, every poll and concurrent visitor
re-runs the full SQL, external-twin fold, bookmaker-odds CTE, time-series,
settlement, and pregame-projection pipeline (measured at 5-22s on cold/loaded
production reads).

Design matches the codebase's existing route cache contracts:
- Isolated compressed L1 (max 64 entries) — never shares or evicts
  ``request_cache._last_good`` used by ``/api/feed`` and ``/api/calibration``.
- Compressed Redis L2 via ``request_cache.get_shared_async_redis`` and
  ``bounded_redis_call`` (150ms deadline, fail-open).
- Preserves original ``built_at`` epoch across L2 -> L1 promotion (CERT-409)
  and validates ``current_build_id()`` so deploys never serve stale bytes.
- Status-aware freshness: 15s fresh / 60s SWR when any event is live or within
  5 minutes of kickoff; 30s fresh / 180s SWR otherwise.
- Postgres-only by default (SQLite unit tests stay uncached so in-test row
  mutations never read stale process state).
"""

from __future__ import annotations

import json
import logging
import os
import time
import zlib
from collections import OrderedDict
from contextvars import ContextVar, Token
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.db_session_identity import current_build_id
from app.utils.request_cache import (
    bounded_redis_call,
    get_shared_async_redis,
    schedule_background,
)

logger = logging.getLogger(__name__)

EVENTS_LIST_CACHE_ENV = "EVENTS_LIST_CACHE_ENABLED"
EVENTS_LIST_CACHE_SHARED_ENV = "EVENTS_LIST_CACHE_SHARED_ENABLED"

LIVE_FRESH_TTL_S = 15.0
LIVE_STALE_TTL_S = 60.0
IDLE_FRESH_TTL_S = 30.0
IDLE_STALE_TTL_S = 180.0
FOLLOWER_WAIT_TIMEOUT_S = 15.0
_IMMINENT_KICKOFF_WINDOW = timedelta(minutes=5)


class EventsListBuildAbandoned(Exception):
    """Raised internally to waiting callers when a singleflight leader cancels."""

_REDIS_PREFIX = "bainluck:events_list:"
_REDIS_DEADLINE_MS = 150
_REDIS_EXTRA_TTL_S = 15
_EVENTS_LIST_L1_MAX = 64

# key -> (built_at, fresh_ttl_s, stale_ttl_s, build_id, zbytes)
_EVENTS_LIST_L1: OrderedDict[str, tuple[float, float, float, str, bytes]] = OrderedDict()
_EVENTS_LIST_FORCE_REFRESH: ContextVar[bool] = ContextVar(
    "events_list_force_refresh", default=False
)


def _reset_for_tests() -> None:
    _EVENTS_LIST_L1.clear()


def should_force_refresh() -> bool:
    return bool(_EVENTS_LIST_FORCE_REFRESH.get())


def set_force_refresh(enabled: bool = True) -> Token[bool]:
    return _EVENTS_LIST_FORCE_REFRESH.set(enabled)


def reset_force_refresh(token: Token[bool]) -> None:
    _EVENTS_LIST_FORCE_REFRESH.reset(token)


def events_list_cache_enabled() -> bool:
    raw = os.getenv(EVENTS_LIST_CACHE_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def events_list_cache_shared_enabled() -> bool:
    raw = os.getenv(EVENTS_LIST_CACHE_SHARED_ENV)
    if raw is None:
        return bool(os.getenv("REDIS_URL")) and os.getenv("PYTEST_CURRENT_TEST") is None
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def is_cacheable_db(db: Any) -> bool:
    """Enable response caching only for real Postgres sessions when enabled."""
    if not events_list_cache_enabled() or not isinstance(db, AsyncSession):
        return False
    try:
        bind = db.get_bind()
        dialect_name = getattr(getattr(bind, "dialect", None), "name", None)
    except Exception:
        return False
    return str(dialect_name or "").startswith("postgresql")


def _unwrap_param_default(value: Any) -> Any:
    """Return raw default if a FastAPI ``Query`` object arrives via direct call."""
    from fastapi.params import Param

    return value.default if isinstance(value, Param) else value


def events_list_response_key(
    *,
    sport: Optional[str],
    status: Optional[str],
    days: int,
    past_days: int,
    limit: int,
    offset: int,
    league_page: bool,
) -> str:
    """Canonical cache key covering every ``GET /api/events`` query parameter."""
    raw_sport = _unwrap_param_default(sport)
    raw_status = _unwrap_param_default(status)
    sp = str(raw_sport) if raw_sport else ""
    st = str(raw_status) if raw_status else ""
    return (
        f"events:list:v1:{sp}:{st}:"
        f"{int(_unwrap_param_default(days))}:{int(_unwrap_param_default(past_days))}:"
        f"{int(_unwrap_param_default(limit))}:{int(_unwrap_param_default(offset))}:"
        f"{1 if _unwrap_param_default(league_page) else 0}"
    )


def _parse_commence_utc(raw: Any) -> Optional[datetime]:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def ttl_policy_for_events(
    events_payload: Sequence[Any], *, now: Optional[datetime] = None
) -> tuple[float, float]:
    """Return ``(fresh_ttl_s, stale_ttl_s)`` based on live or imminent games."""
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    cutoff = now_utc + _IMMINENT_KICKOFF_WINDOW
    for item in events_payload:
        if not isinstance(item, dict):
            continue
        if str(item.get("status") or "").lower() == "live":
            return LIVE_FRESH_TTL_S, LIVE_STALE_TTL_S
        ct = _parse_commence_utc(item.get("commence_time"))
        if ct is not None and ct <= cutoff and str(item.get("status") or "").lower() == "scheduled":
            return LIVE_FRESH_TTL_S, LIVE_STALE_TTL_S
    return IDLE_FRESH_TTL_S, IDLE_STALE_TTL_S


def _encode_envelope(
    data: dict[str, Any],
    *,
    built_at: float,
    build_id: str,
    fresh_ttl_s: float,
    stale_ttl_s: float,
) -> bytes:
    raw = json.dumps(
        {
            "built_at": float(built_at),
            "build_id": build_id,
            "fresh_ttl_s": float(fresh_ttl_s),
            "stale_ttl_s": float(stale_ttl_s),
            "data": data,
        },
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return zlib.compress(raw, level=6)


def _decode_envelope(blob: Any, *, expected_build_id: str) -> Optional[dict[str, Any]]:
    if not blob:
        return None
    try:
        raw_bytes = zlib.decompress(blob) if isinstance(blob, (bytes, bytearray)) else None
        if raw_bytes is None:
            return None
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    if parsed.get("build_id") != expected_build_id:
        return None
    built_at = parsed.get("built_at")
    fresh_ttl_s = parsed.get("fresh_ttl_s")
    stale_ttl_s = parsed.get("stale_ttl_s")
    if (
        isinstance(built_at, bool)
        or not isinstance(built_at, (int, float))
        or isinstance(fresh_ttl_s, bool)
        or not isinstance(fresh_ttl_s, (int, float))
        or isinstance(stale_ttl_s, bool)
        or not isinstance(stale_ttl_s, (int, float))
        or not isinstance(parsed.get("data"), dict)
    ):
        return None
    return parsed


def _remember_l1(
    key: str,
    blob: bytes,
    *,
    built_at: float,
    fresh_ttl_s: float,
    stale_ttl_s: float,
    build_id: str,
) -> None:
    _EVENTS_LIST_L1[key] = (
        float(built_at),
        float(fresh_ttl_s),
        float(stale_ttl_s),
        build_id,
        blob,
    )
    _EVENTS_LIST_L1.move_to_end(key)
    while len(_EVENTS_LIST_L1) > _EVENTS_LIST_L1_MAX:
        _EVENTS_LIST_L1.popitem(last=False)


async def _resolve_redis(redis_client: Any = None) -> Any:
    if redis_client is not None:
        return redis_client
    if not events_list_cache_shared_enabled():
        return None
    try:
        return await get_shared_async_redis()
    except Exception:
        return None


async def read_cached_entry(
    key: str,
    *,
    on_stale: Optional[Callable[[], Any]] = None,
    redis_client: Any = None,
    now: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """Read L1 then compressed Redis L2; invoke ``on_stale`` when serving stale."""
    expected_build = current_build_id()
    current_time = time.time() if now is None else float(now)

    entry = _EVENTS_LIST_L1.get(key)
    if entry is not None:
        built_at, fresh_ttl_s, stale_ttl_s, build_id, zbytes = entry
        if build_id == expected_build:
            age = current_time - built_at
            if age <= stale_ttl_s:
                _EVENTS_LIST_L1.move_to_end(key)
                parsed = _decode_envelope(zbytes, expected_build_id=expected_build)
                if parsed is not None:
                    if age > fresh_ttl_s and on_stale is not None:
                        on_stale()
                    return parsed["data"]
        _EVENTS_LIST_L1.pop(key, None)

    client = await _resolve_redis(redis_client)
    if client is None:
        return None

    res = await bounded_redis_call(
        lambda: client.get(f"{_REDIS_PREFIX}{key}"),
        deadline_ms=_REDIS_DEADLINE_MS,
    )
    if not res.is_ok:
        return None

    parsed = _decode_envelope(res.value, expected_build_id=expected_build)
    if parsed is None:
        return None

    built_at = float(parsed["built_at"])
    fresh_ttl_s = float(parsed["fresh_ttl_s"])
    stale_ttl_s = float(parsed["stale_ttl_s"])
    age = current_time - built_at
    if age > stale_ttl_s:
        return None

    blob = res.value if isinstance(res.value, (bytes, bytearray)) else _encode_envelope(
        parsed["data"],
        built_at=built_at,
        build_id=expected_build,
        fresh_ttl_s=fresh_ttl_s,
        stale_ttl_s=stale_ttl_s,
    )
    _remember_l1(
        key,
        bytes(blob),
        built_at=built_at,
        fresh_ttl_s=fresh_ttl_s,
        stale_ttl_s=stale_ttl_s,
        build_id=expected_build,
    )
    if age > fresh_ttl_s and on_stale is not None:
        on_stale()
    return parsed["data"]


async def _write_redis_entry(
    key: str,
    blob: bytes,
    *,
    ex_seconds: int,
    redis_client: Any = None,
) -> None:
    client = await _resolve_redis(redis_client)
    if client is None:
        return
    await bounded_redis_call(
        lambda: client.set(f"{_REDIS_PREFIX}{key}", blob, ex=ex_seconds),
        deadline_ms=_REDIS_DEADLINE_MS,
        treat_none_as_miss=False,
    )


def publish_cached_entry(
    key: str,
    data: dict[str, Any],
    *,
    fresh_ttl_s: float,
    stale_ttl_s: float,
    redis_client: Any = None,
    built_at: Optional[float] = None,
) -> None:
    """Compress and store payload in L1 and schedule bounded Redis L2 write."""
    stamp = time.time() if built_at is None else float(built_at)
    build_id = current_build_id()
    try:
        blob = _encode_envelope(
            data,
            built_at=stamp,
            build_id=build_id,
            fresh_ttl_s=fresh_ttl_s,
            stale_ttl_s=stale_ttl_s,
        )
    except Exception:
        return
    _remember_l1(
        key,
        blob,
        built_at=stamp,
        fresh_ttl_s=fresh_ttl_s,
        stale_ttl_s=stale_ttl_s,
        build_id=build_id,
    )

    if redis_client is None and not events_list_cache_shared_enabled():
        return
    ex_seconds = max(1, int(stale_ttl_s) + _REDIS_EXTRA_TTL_S)
    schedule_background(
        _write_redis_entry(
            key,
            blob,
            ex_seconds=ex_seconds,
            redis_client=redis_client,
        )
    )
