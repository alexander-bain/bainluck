"""In-process response cache and singleflight for futures reads (#13350, #15318).

Covers the market-page and browse endpoints in ``app.routes.futures``:

  * ``GET /api/futures/browse`` (15 s fresh, up to 5 minutes total)
  * ``GET /api/futures/{market_id}`` (<= 15 s)
  * ``GET /api/futures/{market_id}/history`` (<= 60 s)
  * ``GET /api/futures/{market_id}/progression`` (<= 60 s)
  * ``GET /api/futures/{market_id}/related-events`` (<= 60 s)
  * ``GET /api/futures/groups/{group_id}`` (<= 60 s)

PROCESS MEMORY ONLY, NEVER REDIS. Production Redis is 50 MB allkeys-lru
(``middleware/latency.py``): storing large serialized market/history bodies
there would evict quota state and sentinel verdicts regardless of TTL. Storing
already-encoded UTF-8 JSON bytes in a bounded ``OrderedDict`` caps worker
memory and preserves every price timestamp verbatim so reader-visible price
ages always reflect when the price was read, never when the cache copy was
created.
"""

from __future__ import annotations

import asyncio
import os
import time
import zlib
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Callable, Optional

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response

try:
    import orjson as _orjson
except ImportError:  # pragma: no cover - fallback when optional wheel absent
    _orjson = None

from app.utils import request_cache as _rc
from app.utils.futures_chart_budget import ChartBudgetExceeded

DETAIL_TTL = 15.0
SUBROUTE_TTL = 60.0
RESOLVED_TIMELINE_TTL = 900.0
STALE_GRACE_SECONDS = 900.0
_BROWSE_REFRESH_LIMIT = 2
_BROWSE_REFRESH_TIMEOUT = 15.0
_BROWSE_REFRESH_RETRY_INTERVAL = 5.0

#: Per-worker ceiling on cached body bytes. Oldest entries evict first.
MAX_BYTES = 16 * 1024 * 1024
#: Oversized compressed/stored entries are skipped without evicting everything else.
MAX_ENTRY_BYTES = 2 * 1024 * 1024
#: Maximum uncompressed payload accepted for in-process compression.
MAX_RAW_ENTRY_BYTES = 10 * 1024 * 1024
MAX_STALE_BYTES = 16 * 1024 * 1024
_COMPRESS_THRESHOLD_BYTES = 256 * 1024
_COMPRESS_MAGIC = b"BLZ1"

# key -> (stored_monotonic, ttl_seconds, stored_bytes)
_entries: "OrderedDict[tuple, tuple[float, float, bytes]]" = OrderedDict()
_total_bytes = 0


@dataclass(slots=True)
class _LastGoodPage:
    serve_until: float
    body: bytes
    refresh_after: float = 0.0


_stale_entries: "OrderedDict[tuple, _LastGoodPage]" = OrderedDict()
_refreshing: set[tuple] = set()
_stale_total_bytes = 0
_fresh_builds: dict[tuple, tuple[float, "asyncio.Future[bytes]"]] = {}
_market_locks: dict[tuple[int, tuple], asyncio.Lock] = {}


class _BuildAbandoned(Exception):
    """Raised internally to waiting callers when a leader is cancelled."""


def detail_key(market_id: int, representation: str) -> tuple:
    return (
        "detail",
        int(market_id),
        "verified_title" if representation == "verified_title" else "source",
    )


def history_key(
    market_id: int,
    outcome_id: Optional[int],
    hours: int,
    top_n: int,
    champion: Optional[str],
    history_range: Optional[str],
) -> tuple:
    clean_champion = (
        champion.strip() if isinstance(champion, str) and champion.strip() else None
    )
    clean_range = (
        history_range.strip().lower()
        if isinstance(history_range, str) and history_range.strip()
        else None
    )
    return (
        "history",
        int(market_id),
        int(outcome_id) if outcome_id is not None else None,
        int(hours),
        int(top_n),
        clean_champion,
        clean_range,
    )


def probability_timeline_key(
    market_id: int,
    top: int,
    hours: int,
    representation: str,
    history_range: Optional[str],
) -> tuple:
    """Cache key for ``GET /api/futures/{market_id}/probability-timeline``."""
    from app.utils import full_range_live as _full_range_live

    clean_range = (
        history_range.strip().lower()
        if isinstance(history_range, str) and history_range.strip()
        else None
    )
    return (
        "probability_timeline",
        int(market_id),
        int(top),
        int(hours),
        "verified_title" if representation == "verified_title" else "source",
        clean_range,
        int(_full_range_live.OLDER_LIVE_INSTANT_CAP),
        os.getenv("SERVE_OBSERVED_SPANS", ""),
    )


def progression_key(
    market_id: int,
    top_n: int,
    golf_card_receipt: Optional[str],
) -> tuple:
    clean_receipt = (
        golf_card_receipt
        if isinstance(golf_card_receipt, str) and golf_card_receipt
        else None
    )
    return ("progression", int(market_id), int(top_n), clean_receipt)


def related_events_key(market_id: int) -> tuple:
    return ("related_events", int(market_id))


def group_key(group_id: str) -> tuple:
    return ("group", str(group_id))


def detail_ttl(payload) -> float:
    return DETAIL_TTL if isinstance(payload, dict) else 0.0


def subroute_ttl(payload) -> float:
    return SUBROUTE_TTL if isinstance(payload, dict) else 0.0


def history_ttl(payload) -> float:
    if not isinstance(payload, dict) or payload.get("preparing"):
        return 0.0
    venue = payload.get("venue_history")
    if isinstance(venue, dict) and venue.get("fill") == "requested":
        return 0.0
    return SUBROUTE_TTL


def probability_timeline_ttl(payload, *, resolved_full: bool = False) -> float:
    """TTL for cached ``probability-timeline`` payloads, skipping transient failures."""
    if not isinstance(payload, dict) or payload.get("preparing"):
        return 0.0
    venue = payload.get("venue_history")
    if isinstance(venue, dict) and (
        venue.get("fill") == "requested" or venue.get("state") == "unavailable"
    ):
        return 0.0
    archive = payload.get("archive_history")
    if isinstance(archive, dict) and archive.get("state") == "unavailable":
        return 0.0
    if resolved_full:
        return RESOLVED_TIMELINE_TTL if payload.get("timeline") else 0.0
    return SUBROUTE_TTL


def related_events_ttl(
    payload, *, now_dt: Optional[datetime] = None
) -> float:
    if not isinstance(payload, dict):
        return 0.0
    ttl = SUBROUTE_TTL
    events = payload.get("events")
    if not isinstance(events, list):
        return ttl
    ref = now_dt if now_dt is not None else datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    for event in events:
        if not isinstance(event, dict) or event.get("status") != "scheduled":
            continue
        raw_commence = event.get("commence_time")
        if not isinstance(raw_commence, str) or not raw_commence:
            continue
        try:
            commence_dt = datetime.fromisoformat(raw_commence)
        except ValueError:
            continue
        if commence_dt.tzinfo is None:
            commence_dt = commence_dt.replace(tzinfo=timezone.utc)
        delta = (commence_dt - ref).total_seconds()
        if delta <= 0:
            return 0.0
        ttl = min(ttl, delta)
    return ttl


def _encode_stored(body: bytes) -> bytes:
    if len(body) > _COMPRESS_THRESHOLD_BYTES:
        return _COMPRESS_MAGIC + zlib.compress(body, level=1)
    return body


def _decode_stored(stored: bytes) -> bytes:
    if stored.startswith(_COMPRESS_MAGIC):
        return zlib.decompress(stored[4:])
    return stored


def _drop_stale(key: tuple) -> None:
    global _stale_total_bytes
    entry = _stale_entries.pop(key, None)
    if entry is not None:
        _stale_total_bytes -= len(entry.body)


def _write_stale(key: tuple, serve_until: float, stored: bytes) -> None:
    global _stale_total_bytes
    if len(stored) > MAX_ENTRY_BYTES:
        return
    _drop_stale(key)
    _stale_entries[key] = _LastGoodPage(serve_until, stored)
    _stale_total_bytes += len(stored)
    while _stale_total_bytes > MAX_STALE_BYTES and _stale_entries:
        _drop_stale(next(iter(_stale_entries)))


def read(key: tuple, now: Optional[float] = None) -> Optional[bytes]:
    """Return cached serialized JSON bytes for ``key``, or ``None``."""
    entry = _entries.get(key)
    if entry is None:
        return None
    stored_at, ttl, body = entry
    current = now if now is not None else time.monotonic()
    if current - stored_at >= ttl:
        _drop(key)
        return None
    _entries.move_to_end(key)
    return _decode_stored(body)


def read_stale(key: tuple, now: Optional[float] = None) -> Optional[bytes]:
    """Return the retained copy while its serving window is open.

    Legacy callers keep their original stale grace. Browse also caps this
    window at the page's earliest closing time or dated trade expiry.
    """
    entry = _stale_entries.get(key)
    if entry is None:
        return None
    current = now if now is not None else time.monotonic()
    if current >= entry.serve_until:
        _drop_stale(key)
        return None
    _stale_entries.move_to_end(key)
    return _decode_stored(entry.body)


def write(
    key: tuple,
    body: bytes,
    ttl: float,
    now: Optional[float] = None,
    *,
    allow_stale: bool = False,
    stale_grace: Optional[float] = None,
) -> None:
    """Store serialized JSON bytes for ``key`` under the process LRU cap."""
    global _total_bytes
    if ttl <= 0 or len(body) > MAX_RAW_ENTRY_BYTES:
        return
    stored = _encode_stored(body)
    if len(stored) > MAX_ENTRY_BYTES:
        return
    _drop(key)
    current = now if now is not None else time.monotonic()
    _entries[key] = (current, float(ttl), stored)
    _total_bytes += len(stored)
    while _total_bytes > MAX_BYTES and _entries:
        _drop(next(iter(_entries)))
    if allow_stale:
        grace = STALE_GRACE_SECONDS if stale_grace is None else stale_grace
        if grace > 0:
            _write_stale(key, current + ttl + grace, stored)


def _drop(key: tuple) -> None:
    global _total_bytes
    entry = _entries.pop(key, None)
    if entry is not None:
        _total_bytes -= len(entry[2])


def total_bytes() -> int:
    return _total_bytes


def _reset_for_tests() -> None:
    global _total_bytes, _stale_total_bytes
    _entries.clear()
    _total_bytes = 0
    _stale_entries.clear()
    _stale_total_bytes = 0
    _fresh_builds.clear()
    _market_locks.clear()
    _refreshing.clear()


def _json_default(obj):
    from decimal import Decimal

    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        return float(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _encode_body(payload: dict) -> bytes:
    if _orjson is not None:
        try:
            return _orjson.dumps(
                payload,
                default=_json_default,
                option=_orjson.OPT_NON_STR_KEYS,
            )
        except (TypeError, ValueError):
            pass
    return JSONResponse(content=jsonable_encoder(payload)).body


def _json_response(body: bytes, cache_state: str) -> Response:
    return Response(
        content=body,
        media_type="application/json",
        headers={"X-Feed-Cache": cache_state},
    )


async def _coalesced_fresh_build(
    key: tuple,
    asked_at: float,
    build: Callable[[], Awaitable[dict]],
) -> bytes:
    """Coalesce ``fresh=true`` callers onto a build started strictly after ``asked_at``."""
    while True:
        inflight = _fresh_builds.get(key)
        if inflight is None:
            break
        started_at, shared = inflight
        try:
            body = await asyncio.shield(shared)
        except _BuildAbandoned:
            continue
        except Exception:
            if started_at > asked_at:
                raise
            continue
        if started_at > asked_at:
            return body

    started_at = time.monotonic()
    shared: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
    shared.add_done_callback(lambda f: f.cancelled() or f.exception())
    _fresh_builds[key] = (started_at, shared)
    try:
        payload = await build()
        body = _encode_body(payload)
    except Exception as exc:
        if _fresh_builds.get(key, (None, None))[1] is shared:
            del _fresh_builds[key]
        if not shared.done():
            shared.set_exception(exc)
        raise
    except BaseException:
        if _fresh_builds.get(key, (None, None))[1] is shared:
            del _fresh_builds[key]
        if not shared.done():
            shared.set_exception(_BuildAbandoned())
        raise
    if _fresh_builds.get(key, (None, None))[1] is shared:
        del _fresh_builds[key]
    if not shared.done():
        shared.set_result(body)
    return body


def _is_timeout_failure(exc: BaseException) -> bool:
    if isinstance(exc, (ChartBudgetExceeded, TimeoutError, asyncio.TimeoutError)):
        return True
    return isinstance(exc, HTTPException) and exc.status_code == 504


def _get_market_lock(market_lock_key: tuple) -> asyncio.Lock:
    loop_key = (id(asyncio.get_running_loop()), market_lock_key)
    lock = _market_locks.get(loop_key)
    if lock is None:
        lock = asyncio.Lock()
        _market_locks[loop_key] = lock
    return lock


def _start_stale_refresh(key: tuple, refresh: Callable[[], Awaitable[Response]]) -> None:
    """Keep at most one refresh per page and bound total background DB work."""
    entry = _stale_entries.get(key)
    now = time.monotonic()
    if (
        entry is None
        or entry.refresh_after > now
        or key in _refreshing
        or len(_refreshing) >= _BROWSE_REFRESH_LIMIT
    ):
        return
    entry.refresh_after = now + _BROWSE_REFRESH_RETRY_INTERVAL
    _refreshing.add(key)

    async def rebuild() -> None:
        try:
            async with asyncio.timeout(_BROWSE_REFRESH_TIMEOUT):
                await refresh()
        finally:
            _refreshing.discard(key)

    _rc.schedule_background(rebuild())


async def serve_cached_or_build(
    *,
    key: tuple,
    fresh: bool,
    build: Callable[[], Awaitable[dict]],
    ttl_for: Callable[[dict], float],
    market_lock_key: Optional[tuple] = None,
    wait_timeout_seconds: Optional[float] = 8.0,
    allow_stale: bool = False,
    refresh_build: Optional[Callable[[], Awaitable[dict]]] = None,
    max_age_for: Optional[Callable[[dict], float]] = None,
) -> Response:
    """Serve a cached futures-page body or build once under per-key singleflight."""
    if fresh:
        body = await _coalesced_fresh_build(key, time.monotonic(), build)
        return _json_response(body, "bypass")

    flight_key = f"futures_page:{repr(key)}"
    while True:
        hit = read(key)
        if hit is not None:
            return _json_response(hit, "hit")

        if refresh_build is not None and (stale := read_stale(key)) is not None:
            _start_stale_refresh(
                key,
                lambda: serve_cached_or_build(
                    key=key,
                    fresh=False,
                    build=refresh_build,
                    ttl_for=ttl_for,
                    market_lock_key=market_lock_key,
                    wait_timeout_seconds=wait_timeout_seconds,
                    allow_stale=allow_stale,
                    max_age_for=max_age_for,
                ),
            )
            response = _json_response(stale, "stale_hit")
            response.headers["Cache-Control"] = "private, no-store"
            return response

        leader, fut = _rc.begin_build(flight_key)
        if not leader:
            try:
                body = await asyncio.shield(fut)
            except asyncio.CancelledError:
                raise
            except _BuildAbandoned:
                continue
            except Exception:
                raise
            return _json_response(body, "coalesced")

        lock = _get_market_lock(market_lock_key) if market_lock_key is not None else None
        lock_acquired = False
        try:
            if lock is not None:
                try:
                    if wait_timeout_seconds is not None and wait_timeout_seconds > 0:
                        await asyncio.wait_for(lock.acquire(), timeout=wait_timeout_seconds)
                    else:
                        await lock.acquire()
                    lock_acquired = True
                except (asyncio.TimeoutError, TimeoutError) as exc:
                    stale = read_stale(key) if allow_stale else None
                    if stale is not None:
                        _rc.finish_build(flight_key, fut, result=stale)
                        return _json_response(stale, "stale-fallback")
                    timeout_exc = HTTPException(
                        status_code=504, detail="Chart history timed out"
                    )
                    timeout_exc.__cause__ = exc
                    _rc.finish_build(flight_key, fut, exc=timeout_exc)
                    if fut.done() and not fut.cancelled():
                        fut.exception()
                    raise timeout_exc from exc

                # Re-check cache after waiting on the per-market lock.
                post_wait_hit = read(key)
                if post_wait_hit is not None:
                    _rc.finish_build(flight_key, fut, result=post_wait_hit)
                    return _json_response(post_wait_hit, "hit")

            try:
                payload = await build()
                body = _encode_body(payload)
                ttl = ttl_for(payload)
                stale_grace = None
                if max_age_for is not None:
                    total_age = max_age_for(payload)
                    ttl = min(ttl, total_age)
                    stale_grace = total_age - ttl
                    # A successful rebuild replaces the old page even if this
                    # version cannot safely be cached.
                    _drop_stale(key)
                if ttl > 0:
                    write(key, body, ttl, allow_stale=allow_stale, stale_grace=stale_grace)
            except Exception as exc:
                if allow_stale and _is_timeout_failure(exc):
                    stale = read_stale(key)
                    if stale is not None:
                        _rc.finish_build(flight_key, fut, result=stale)
                        return _json_response(stale, "stale-fallback")
                _rc.finish_build(flight_key, fut, exc=exc)
                if fut.done() and not fut.cancelled():
                    fut.exception()
                raise
            except BaseException:
                _rc.finish_build(flight_key, fut, exc=_BuildAbandoned())
                if fut.done() and not fut.cancelled():
                    fut.exception()
                raise

            _rc.finish_build(flight_key, fut, result=body)
            return _json_response(body, "miss")
        finally:
            if lock_acquired and lock is not None:
                lock.release()
