"""Event chart history response cache — Alex's Oct 8 load-speed push (#10090, #1469).

`GET /api/events/{id}/history` is on the event page's boot path and had NO
server cache: every open rebuilt the chart from the snapshot tables. Production
slow log, 2026-10-08: db 4–11 s per request with one query up to 9.5 s, and a
finished MLB game (15325635) re-paid 1.5–3.6 s on every open.

This keeps the SERIALIZED response per (requested id, hours, range) in process
memory (zlib-compressed when > 16 KiB) and lets one build per key run at a time,
so the second reader of a game on a worker is answered from memory and a crowd
arriving together shares one build.

🔴 PROCESS MEMORY ONLY, NEVER REDIS. Production Redis is 50 MB allkeys-lru
(`middleware/latency.py`): a 400 KB chart body per event would evict cold keys
regardless of TTL — quota state and sentinel verdicts among them. Bytes, not
dicts, so the bound below is a real bound on memory.

Lease:
  * live / scheduled / partial / refill-enqueued — never stored (0.0), so no
    live chart can be served older than it was before this cache existed.
  * finished < 30 min ago (or without a finish stamp) — 45 s (`FINISHED_TTL`),
    with no stale serving, so late settlement/checkpoints land promptly.
  * finished >= 30 min ago — 300 s (`SETTLED_FINISHED_TTL`) plus 1500 s
    (`FINISHED_STALE_GRACE`) stale-while-revalidate refresh in background.

`fresh=true` neither reads nor writes the cache.
"""

from __future__ import annotations

import contextvars
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import time
from typing import Awaitable, Callable, Optional
from collections import OrderedDict
import zlib

from app.utils import request_cache as _rc

logger = logging.getLogger(__name__)

FINISHED_TTL = 45.0
SETTLED_FINISHED_TTL = 300.0
FINISHED_STALE_GRACE = 1500.0
SCHEDULED_TTL = 15.0
SCHEDULED_STALE_GRACE = 900.0
RECENTLY_FINISHED_WINDOW = timedelta(minutes=30)

#: Per-process ceiling on cached body bytes. Oldest entries go first.
MAX_BYTES = 32 * 1024 * 1024
MAX_STALE_BYTES = 32 * 1024 * 1024
#: Pre-game entries share a bounded sub-budget so bursts never evict finished charts.
MAX_SCHEDULED_BYTES = 8 * 1024 * 1024
MAX_SCHEDULED_STALE_BYTES = 8 * 1024 * 1024
#: A stored body larger than this is never cached (it would evict everything else).
MAX_ENTRY_BYTES = 4 * 1024 * 1024
MAX_RAW_ENTRY_BYTES = 16 * 1024 * 1024

_COMPRESS_THRESHOLD_BYTES = 16 * 1024
_COMPRESS_MAGIC = b"ZLB1"
_REFRESH_RETRY_INTERVAL = 15.0
_MAX_CONCURRENT_REFRESHES = 4


@dataclass(slots=True)
class _StaleEntry:
    serve_until: float
    stored: bytes
    cache_control: Optional[str]
    refresh_after: float = 0.0
    is_scheduled: bool = False


# key → (stored_at, ttl, stored_bytes, cache_control, is_scheduled)
_entries: "OrderedDict[tuple, tuple[float, float, bytes, Optional[str], bool]]" = OrderedDict()
_total_bytes = 0
_scheduled_bytes = 0

_stale_entries: "OrderedDict[tuple, _StaleEntry]" = OrderedDict()
_stale_total_bytes = 0
_scheduled_stale_bytes = 0
_refreshing: set[tuple] = set()


def cache_key(event_id: int, hours: int, chart_range: str) -> tuple:
    return (int(event_id), int(hours), str(chart_range))


def finished_cache_key(event_id: int, chart_range: str) -> tuple:
    """Canonical L1 key for finished events — ``hours`` is ignored on finished builds."""
    return (int(event_id), "finished", str(chart_range))


def _encode_stored(body: bytes) -> bytes:
    if len(body) > _COMPRESS_THRESHOLD_BYTES:
        return _COMPRESS_MAGIC + zlib.compress(body, level=1)
    return body


def _decode_stored(stored: bytes) -> bytes:
    if stored.startswith(_COMPRESS_MAGIC):
        return zlib.decompress(stored[4:])
    return stored


class BuildMarks:
    """What the build learned about its own body, read by the cache policy."""

    __slots__ = ("finished", "finished_at", "partial", "skip_cache")

    def __init__(self) -> None:
        self.finished = False
        self.finished_at: Optional[datetime] = None
        self.partial = False
        self.skip_cache = False


_marks: "contextvars.ContextVar[Optional[BuildMarks]]" = contextvars.ContextVar(
    "event_history_build_marks", default=None
)


def begin_marks() -> tuple[BuildMarks, contextvars.Token]:
    """Install fresh marks for one build; pass the token to ``end_marks``."""
    marks = BuildMarks()
    return marks, _marks.set(marks)


def end_marks(token: contextvars.Token) -> None:
    _marks.reset(token)


def mark_partial() -> None:
    """The build swallowed a failed read: its body must not be stored."""
    marks = _marks.get()
    if marks is not None:
        marks.partial = True


def has_active_marks() -> bool:
    """True when a build marks context is currently installed."""
    return _marks.get() is not None


def build_is_complete() -> bool:
    """True iff a build's marks are installed and it swallowed no read.

    False when called outside a build: with no marks nobody could have
    recorded a failure, so completeness is unknown, not proven (#10090
    `history_fold_revision`).
    """
    marks = _marks.get()
    return marks is not None and not marks.partial


def mark_finished(finished, *, finished_at: Optional[datetime] = None) -> None:
    marks = _marks.get()
    if marks is not None:
        marks.finished = bool(finished)
        if finished_at is not None:
            marks.finished_at = (
                finished_at
                if finished_at.tzinfo is not None
                else finished_at.replace(tzinfo=timezone.utc)
            )


def mark_skip_cache() -> None:
    """Opt this build out of L1 storage (e.g. cold-miss since_start fallback for range=all)."""
    marks = _marks.get()
    if marks is not None:
        marks.skip_cache = True


def _parse_commence_utc(raw) -> Optional[datetime]:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def lease_and_stale_grace_for(
    marks: BuildMarks,
    payload,
    *,
    now_utc: Optional[datetime] = None,
) -> tuple[float, bool, float]:
    """Return ``(ttl_seconds, allow_stale, stale_grace_seconds)``; ``(0.0, False, 0.0)`` means do not store."""
    if not isinstance(payload, dict) or marks.partial or marks.skip_cache:
        return 0.0, False, 0.0
    refill = payload.get("on_demand_backfill")
    if isinstance(refill, dict) and refill.get("enqueue"):
        return 0.0, False, 0.0
    current_utc = now_utc if now_utc is not None else datetime.now(timezone.utc)
    if not marks.finished:
        if payload.get("status") != "scheduled":
            return 0.0, False, 0.0
        kickoff = _parse_commence_utc(payload.get("commence_time"))
        if kickoff is None:
            return SCHEDULED_TTL, False, 0.0
        remaining_to_kickoff = (kickoff - current_utc).total_seconds()
        if remaining_to_kickoff <= 0.0:
            return 0.0, False, 0.0
        ttl = min(SCHEDULED_TTL, remaining_to_kickoff)
        # Keep the combined fresh + stale window strictly before kickoff so a
        # pregame frame never outlives the opening whistle.
        stale_grace = max(0.0, min(SCHEDULED_STALE_GRACE, remaining_to_kickoff - ttl))
        return ttl, stale_grace > 0.0, stale_grace
    if marks.finished_at is None:
        return FINISHED_TTL, False, 0.0
    if (current_utc - marks.finished_at) < RECENTLY_FINISHED_WINDOW:
        return FINISHED_TTL, False, 0.0
    return SETTLED_FINISHED_TTL, True, FINISHED_STALE_GRACE


def lease_and_stale_for(
    marks: BuildMarks,
    payload,
    *,
    now_utc: Optional[datetime] = None,
) -> tuple[float, bool]:
    """Return ``(ttl_seconds, allow_stale)``; ``(0.0, False)`` means do not store."""
    ttl, allow_stale, _stale_grace = lease_and_stale_grace_for(
        marks, payload, now_utc=now_utc
    )
    return ttl, allow_stale


def lease_for(marks: BuildMarks, payload) -> float:
    """Seconds this body may be served from memory; 0 = do not store."""
    ttl, _ = lease_and_stale_for(marks, payload)
    return ttl


def read(key: tuple, now: Optional[float] = None) -> Optional[tuple[bytes, Optional[str]]]:
    """``(body, cache_control)`` if a live entry exists, else ``None``."""
    entry = _entries.get(key)
    if entry is None:
        return None
    stored_at, ttl, stored, cache_control, _is_scheduled = entry
    if (now if now is not None else time.time()) - stored_at >= ttl:
        _drop(key)
        return None
    _entries.move_to_end(key)
    return _decode_stored(stored), cache_control


def read_stale(
    key: tuple, now: Optional[float] = None
) -> Optional[tuple[bytes, Optional[str]]]:
    """``(body, cache_control)`` if a stale-grace entry exists, else ``None``."""
    entry = _stale_entries.get(key)
    if entry is None:
        return None
    current = now if now is not None else time.time()
    if current >= entry.serve_until:
        _drop_stale(key)
        return None
    _stale_entries.move_to_end(key)
    return _decode_stored(entry.stored), entry.cache_control


def _sweep_expired(now: float) -> None:
    expired = [
        k
        for k, (stored_at, ttl, _stored, _cc, _sched) in _entries.items()
        if now - stored_at >= ttl
    ]
    for k in expired:
        _drop(k)


def _sweep_expired_stale(now: float) -> None:
    expired = [
        k for k, entry in _stale_entries.items() if now >= entry.serve_until
    ]
    for k in expired:
        _drop_stale(k)


def _write_stale(
    key: tuple,
    serve_until: float,
    stored: bytes,
    cache_control: Optional[str],
    *,
    now: Optional[float] = None,
    scheduled: bool = False,
) -> None:
    global _stale_total_bytes, _scheduled_stale_bytes
    if len(stored) > MAX_ENTRY_BYTES:
        return
    scheduled_cap = min(MAX_SCHEDULED_STALE_BYTES, MAX_STALE_BYTES)
    if scheduled and len(stored) > scheduled_cap:
        return
    _drop_stale(key)
    current = now if now is not None else time.time()
    _stale_entries[key] = _StaleEntry(
        serve_until=serve_until,
        stored=stored,
        cache_control=cache_control,
        is_scheduled=scheduled,
    )
    _stale_total_bytes += len(stored)
    if scheduled:
        _scheduled_stale_bytes += len(stored)
    if scheduled and _scheduled_stale_bytes > scheduled_cap:
        _sweep_expired_stale(current)
        if _scheduled_stale_bytes > scheduled_cap:
            for victim in [k for k, e in _stale_entries.items() if e.is_scheduled]:
                if _scheduled_stale_bytes <= scheduled_cap:
                    break
                _drop_stale(victim)
    if _stale_total_bytes > MAX_STALE_BYTES:
        _sweep_expired_stale(current)
        if _stale_total_bytes > MAX_STALE_BYTES:
            for victim in [k for k, e in _stale_entries.items() if e.is_scheduled]:
                if _stale_total_bytes <= MAX_STALE_BYTES:
                    break
                _drop_stale(victim)
        while _stale_total_bytes > MAX_STALE_BYTES and _stale_entries:
            _drop_stale(next(iter(_stale_entries)))


def write(
    key: tuple,
    body: bytes,
    cache_control: Optional[str],
    ttl: float,
    now: Optional[float] = None,
    *,
    allow_stale: bool = False,
    stale_grace: float = FINISHED_STALE_GRACE,
    scheduled: Optional[bool] = None,
) -> None:
    global _total_bytes, _scheduled_bytes
    if ttl <= 0 or len(body) > MAX_RAW_ENTRY_BYTES:
        return
    stored = _encode_stored(body)
    if len(stored) > MAX_ENTRY_BYTES:
        return
    is_scheduled = (ttl <= SCHEDULED_TTL) if scheduled is None else bool(scheduled)
    scheduled_cap = min(MAX_SCHEDULED_BYTES, MAX_BYTES)
    if is_scheduled and len(stored) > scheduled_cap:
        return
    _drop(key)
    current = now if now is not None else time.time()
    _entries[key] = (current, ttl, stored, cache_control, is_scheduled)
    _total_bytes += len(stored)
    if is_scheduled:
        _scheduled_bytes += len(stored)
    if is_scheduled and _scheduled_bytes > scheduled_cap:
        _sweep_expired(current)
        if _scheduled_bytes > scheduled_cap:
            for victim in [k for k, e in _entries.items() if e[4]]:
                if _scheduled_bytes <= scheduled_cap:
                    break
                _drop(victim)
    if _total_bytes > MAX_BYTES:
        _sweep_expired(current)
        if _total_bytes > MAX_BYTES:
            for victim in [k for k, e in _entries.items() if e[4]]:
                if _total_bytes <= MAX_BYTES:
                    break
                _drop(victim)
        while _total_bytes > MAX_BYTES and _entries:
            _drop(next(iter(_entries)))
    if allow_stale and stale_grace > 0:
        _write_stale(
            key,
            current + float(ttl) + float(stale_grace),
            stored,
            cache_control,
            now=current,
            scheduled=is_scheduled,
        )
    else:
        _drop_stale(key)


def start_stale_refresh(
    key: tuple,
    refresh_build: Callable[[], Awaitable[tuple[bytes, Optional[str], dict[str, str]]]],
    *,
    now: Optional[float] = None,
) -> None:
    """Schedule a bounded background refresh for a stale L1 entry (#14074)."""
    entry = _stale_entries.get(key)
    current = now if now is not None else time.time()
    if (
        entry is None
        or entry.refresh_after > current
        or key in _refreshing
        or len(_refreshing) >= _MAX_CONCURRENT_REFRESHES
    ):
        return
    entry.refresh_after = current + _REFRESH_RETRY_INTERVAL
    _refreshing.add(key)

    async def _run() -> None:
        try:
            await refresh_build()
        except Exception as exc:  # noqa: BLE001 — stale copy still serves
            event_id_log = int(key[0]) if key and isinstance(key[0], int) else None
            logger.debug(
                "event_history stale refresh failed event_id=%s (%s)",
                event_id_log,
                type(exc).__name__,
            )
        finally:
            _refreshing.discard(key)

    _rc.schedule_background(_run())


def _drop(key: tuple) -> None:
    global _total_bytes, _scheduled_bytes
    entry = _entries.pop(key, None)
    if entry is not None:
        size = len(entry[2])
        _total_bytes -= size
        if entry[4]:
            _scheduled_bytes -= size


def _drop_stale(key: tuple) -> None:
    global _stale_total_bytes, _scheduled_stale_bytes
    entry = _stale_entries.pop(key, None)
    if entry is not None:
        size = len(entry.stored)
        _stale_total_bytes -= size
        if entry.is_scheduled:
            _scheduled_stale_bytes -= size


drop_stale = _drop_stale


def invalidate_event(event_id: int) -> int:
    """Drop every cached L1 entry for ``event_id`` in this process."""
    eid = int(event_id)
    victims = [k for k in _entries if k and k[0] == eid]
    for k in victims:
        _drop(k)
    stale_victims = [k for k in _stale_entries if k and k[0] == eid]
    for k in stale_victims:
        _drop_stale(k)
    return len(victims)


def total_bytes() -> int:
    return _total_bytes


def _reset_for_tests() -> None:
    global _total_bytes, _scheduled_bytes, _stale_total_bytes, _scheduled_stale_bytes
    _entries.clear()
    _total_bytes = 0
    _scheduled_bytes = 0
    _stale_entries.clear()
    _stale_total_bytes = 0
    _scheduled_stale_bytes = 0
    _refreshing.clear()
