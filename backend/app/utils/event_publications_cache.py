"""Process-memory L1 + stale-while-revalidate cache for ``GET /api/events/{id}/publications`` (#14074).

Process memory only (never Redis): production Redis is 50 MB ``allkeys-lru``
(see ``app/utils/event_history_cache.py``), whereas a finished game's
``/publications`` payload can exceed 200 KB. Keeping zlib-compressed bytes under
strict byte bounds protects Redis quota/sentinel keys while eliminating repeat
and concurrent cold heap scans against ``probability_publications``.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import logging
import time
from typing import Optional
import zlib

from fastapi import Response

from app.utils import request_cache as _rc

logger = logging.getLogger(__name__)

LIVE_TTL = 45.0
FINISHED_TTL = 300.0
FINISHED_STALE_GRACE = 1500.0

MAX_BYTES = 16 * 1024 * 1024
MAX_STALE_BYTES = 16 * 1024 * 1024
MAX_ENTRY_BYTES = 2 * 1024 * 1024
MAX_RAW_ENTRY_BYTES = 8 * 1024 * 1024

_COMPRESS_THRESHOLD_BYTES = 16 * 1024
_COMPRESS_MAGIC = b"ZLB1"
_REFRESH_RETRY_INTERVAL = 15.0
_MAX_CONCURRENT_REFRESHES = 4

_monotonic: Callable[[], float] = time.monotonic

FINISHED_STATUSES = frozenset({"finished", "resolved", "completed"})


@dataclass(slots=True)
class _StaleEntry:
    serve_until: float
    stored: bytes
    refresh_after: float = 0.0


# event_id -> (stored_at, ttl, stored_bytes)
_entries: "OrderedDict[int, tuple[float, float, bytes]]" = OrderedDict()
_total_bytes = 0

_stale_entries: "OrderedDict[int, _StaleEntry]" = OrderedDict()
_stale_total_bytes = 0
_refreshing: set[int] = set()
_fresh_builds: dict[int, tuple[float, asyncio.Future[bytes]]] = {}


class _BuildAbandoned(Exception):
    pass


def _encode_stored(body: bytes) -> bytes:
    if len(body) > _COMPRESS_THRESHOLD_BYTES:
        return _COMPRESS_MAGIC + zlib.compress(body, level=1)
    return body


def _decode_stored(stored: bytes) -> bytes:
    if stored.startswith(_COMPRESS_MAGIC):
        return zlib.decompress(stored[4:])
    return stored


def _drop(key: int) -> None:
    global _total_bytes
    entry = _entries.pop(key, None)
    if entry is not None:
        _total_bytes -= len(entry[2])


def _drop_stale(key: int) -> None:
    global _stale_total_bytes
    entry = _stale_entries.pop(key, None)
    if entry is not None:
        _stale_total_bytes -= len(entry.stored)


def _write_stale(key: int, serve_until: float, stored: bytes) -> None:
    global _stale_total_bytes
    if len(stored) > MAX_ENTRY_BYTES:
        return
    _drop_stale(key)
    _stale_entries[key] = _StaleEntry(serve_until=serve_until, stored=stored)
    _stale_total_bytes += len(stored)
    while _stale_total_bytes > MAX_STALE_BYTES and _stale_entries:
        _drop_stale(next(iter(_stale_entries)))


def read(key: int, now: Optional[float] = None) -> Optional[bytes]:
    entry = _entries.get(int(key))
    if entry is None:
        return None
    stored_at, ttl, stored = entry
    current = now if now is not None else _monotonic()
    if current - stored_at >= ttl:
        _drop(int(key))
        return None
    _entries.move_to_end(int(key))
    return _decode_stored(stored)


def read_stale(key: int, now: Optional[float] = None) -> Optional[bytes]:
    entry = _stale_entries.get(int(key))
    if entry is None:
        return None
    current = now if now is not None else _monotonic()
    if current >= entry.serve_until:
        _drop_stale(int(key))
        return None
    _stale_entries.move_to_end(int(key))
    return _decode_stored(entry.stored)


def write(
    key: int,
    body: bytes,
    ttl: float,
    *,
    now: Optional[float] = None,
    allow_stale: bool = False,
    stale_grace: float = FINISHED_STALE_GRACE,
) -> None:
    global _total_bytes
    if ttl <= 0 or len(body) > MAX_RAW_ENTRY_BYTES:
        return
    stored = _encode_stored(body)
    if len(stored) > MAX_ENTRY_BYTES:
        return
    eid = int(key)
    _drop(eid)
    current = now if now is not None else _monotonic()
    _entries[eid] = (current, float(ttl), stored)
    _total_bytes += len(stored)
    while _total_bytes > MAX_BYTES and _entries:
        _drop(next(iter(_entries)))
    if allow_stale and stale_grace > 0:
        _write_stale(eid, current + float(ttl) + float(stale_grace), stored)
    else:
        _drop_stale(eid)


def _start_stale_refresh(
    key: int, refresh_build: Callable[[], Awaitable[tuple[bytes, float, bool]]]
) -> None:
    eid = int(key)
    entry = _stale_entries.get(eid)
    now = _monotonic()
    if (
        entry is None
        or entry.refresh_after > now
        or eid in _refreshing
        or len(_refreshing) >= _MAX_CONCURRENT_REFRESHES
    ):
        return
    entry.refresh_after = now + _REFRESH_RETRY_INTERVAL
    _refreshing.add(eid)

    async def _run() -> None:
        try:
            body, ttl, allow_stale = await refresh_build()
            if ttl > 0:
                write(eid, body, ttl, allow_stale=allow_stale)
        except Exception as exc:  # noqa: BLE001 — stale copy still serves
            logger.debug("event_publications stale refresh failed eid=%s: %s", eid, exc)
        finally:
            _refreshing.discard(eid)

    _rc.schedule_background(_run())


def _json_response(body: bytes, cache_control: str, cache_state: str) -> Response:
    return Response(
        content=body,
        media_type="application/json",
        headers={"Cache-Control": cache_control, "X-Feed-Cache": cache_state},
    )


async def _coalesced_fresh_build(
    key: int, asked_at: float, build: Callable[[], Awaitable[tuple[bytes, float, bool]]]
) -> bytes:
    eid = int(key)
    while True:
        inflight = _fresh_builds.get(eid)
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

    started_at = _monotonic()
    shared: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
    shared.add_done_callback(lambda f: f.cancelled() or f.exception())
    _fresh_builds[eid] = (started_at, shared)
    try:
        body, _ttl, _allow_stale = await build()
    except Exception as exc:
        if _fresh_builds.get(eid, (None, None))[1] is shared:
            del _fresh_builds[eid]
        if not shared.done():
            shared.set_exception(exc)
        raise
    except BaseException:
        if _fresh_builds.get(eid, (None, None))[1] is shared:
            del _fresh_builds[eid]
        if not shared.done():
            shared.set_exception(_BuildAbandoned())
        raise
    if _fresh_builds.get(eid, (None, None))[1] is shared:
        del _fresh_builds[eid]
    if not shared.done():
        shared.set_result(body)
    return body


async def serve_cached_or_build(
    *,
    event_id: int,
    fresh: bool,
    cache_control: str,
    build: Callable[[], Awaitable[tuple[bytes, float, bool]]],
    refresh_build: Optional[Callable[[], Awaitable[tuple[bytes, float, bool]]]] = None,
) -> Response:
    eid = int(event_id)
    if fresh:
        body = await _coalesced_fresh_build(eid, _monotonic(), build)
        return _json_response(body, cache_control, "bypass")

    flight_key = f"event_publications:{eid}"
    while True:
        hit = read(eid)
        if hit is not None:
            return _json_response(hit, cache_control, "hit")

        if refresh_build is not None and (stale := read_stale(eid)) is not None:
            _start_stale_refresh(eid, refresh_build)
            return _json_response(stale, cache_control, "stale_hit")

        leader, fut = _rc.begin_build(flight_key)
        if not leader:
            try:
                body = await asyncio.shield(fut)
            except asyncio.CancelledError:
                raise
            except Exception:
                continue
            return _json_response(body, cache_control, "coalesced")

        try:
            body, ttl, allow_stale = await build()
            if ttl > 0:
                write(eid, body, ttl, allow_stale=allow_stale)
        except BaseException as exc:
            _rc.finish_build(
                flight_key,
                fut,
                exc=exc
                if isinstance(exc, Exception)
                else RuntimeError("event publications build cancelled"),
            )
            if fut.done() and not fut.cancelled():
                fut.exception()
            raise
        _rc.finish_build(flight_key, fut, result=body)
        return _json_response(body, cache_control, "miss")


def total_bytes() -> int:
    return _total_bytes


def _reset_for_tests() -> None:
    global _total_bytes, _stale_total_bytes
    _entries.clear()
    _total_bytes = 0
    _stale_entries.clear()
    _stale_total_bytes = 0
    _refreshing.clear()
    _fresh_builds.clear()
