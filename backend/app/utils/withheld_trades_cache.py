"""Bounded 60s L1 + Redis L2 cache for newest venue trade rows (#11931).

`withheld_price_outcome_ids_for_markets` queries the 51 GB
`futures_odds_snapshots` table for the newest `(outcome_id, last_price)` rows
per venue. On a cold Sports list build (`mode=sports`), that single stage
measured 940 ms (35% of `sports_futures`, up to 1.4 s under DB load), while
the underlying Kalshi/Polymarket snapshot writers run at 2-minute (live) to
1-2 hour (catalog) cadences.

Caching ONLY the newest `(outcome_id, last_price)` trade rows per
`(venue, outcome_id)` for 60 seconds (inside the 120-second live-poll cadence)
keeps all six withheld-price verdict arms running fresh on live `FuturesOutcome`
rows while sharing the snapshot read across web dynos, worker prewarms, and
`/api/futures/{id}` detail pages (preserving card-vs-page parity).

Distinction preserved verbatim:
- `[]`     -> no snapshot row exists for `(venue, outcome_id)` (absent from
              `_newest_kalshi_trades` dict; `has_trade_evidence=False`).
- `[None]` -> newest snapshot exists with `last_price IS NULL` (present in
              `_newest_kalshi_trades` dict with value `None`).
- `[0.42]` -> newest snapshot trade price(s).

Kill switches:
- `WITHHELD_TRADES_CACHE_ENABLED=0` disables both L1 and L2 (default ON).
- `WITHHELD_TRADES_CACHE_SHARED_ENABLED=0` disables Redis L2 only (default ON).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import OrderedDict
from typing import Any, Sequence

logger = logging.getLogger(__name__)

WITHHELD_TRADES_CACHE_ENV = "WITHHELD_TRADES_CACHE_ENABLED"
WITHHELD_TRADES_CACHE_SHARED_ENV = "WITHHELD_TRADES_CACHE_SHARED_ENABLED"
WITHHELD_TRADES_CACHE_TTL_SECONDS = 60.0
BOOKMAKER_COUNTS_CACHE_TTL_SECONDS = 300.0
_L1_MAX_ENTRIES = 8192
_L2_PREFIX = "withheld_trades:v2"
_BM_L2_PREFIX = "bm_counts:v1"
_BM_L1_VENUE = "__bm_count__"

_l1_lock = threading.Lock()
_l1_cache: OrderedDict[tuple[int, str, int], tuple[float, list[float | None]]] = (
    OrderedDict()
)


def clear_withheld_trades_cache() -> None:
    """Clear the process-local L1 cache (tests)."""
    with _l1_lock:
        _l1_cache.clear()


def withheld_trades_cache_enabled() -> bool:
    raw = os.environ.get(WITHHELD_TRADES_CACHE_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def withheld_trades_cache_shared_enabled() -> bool:
    raw = os.environ.get(WITHHELD_TRADES_CACHE_SHARED_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _l1_get(engine_key: int, venue: str, outcome_id: int) -> list[float | None] | None:
    now_mono = time.monotonic()
    key = (engine_key, venue, outcome_id)
    with _l1_lock:
        entry = _l1_cache.get(key)
        if entry is None:
            return None
        expires_at, prices = entry
        if now_mono >= expires_at:
            _l1_cache.pop(key, None)
            return None
        _l1_cache.move_to_end(key)
        return list(prices)


def _l1_set_many(
    engine_key: int,
    venue: str,
    by_outcome: dict[int, list[float | None]],
    *,
    ttl_by_outcome: dict[int, float] | None = None,
) -> None:
    if not by_outcome:
        return
    now_mono = time.monotonic()
    with _l1_lock:
        for oid, prices in by_outcome.items():
            ttl = (
                ttl_by_outcome.get(oid, WITHHELD_TRADES_CACHE_TTL_SECONDS)
                if ttl_by_outcome is not None
                else WITHHELD_TRADES_CACHE_TTL_SECONDS
            )
            if ttl <= 0.0:
                continue
            expires_at = now_mono + min(ttl, WITHHELD_TRADES_CACHE_TTL_SECONDS)
            key = (engine_key, venue, oid)
            _l1_cache[key] = (expires_at, list(prices))
            _l1_cache.move_to_end(key)
        while len(_l1_cache) > _L1_MAX_ENTRIES:
            _l1_cache.popitem(last=False)


def _l2_key(venue: str, outcome_id: int) -> str:
    return f"{_L2_PREFIX}:{venue}:{outcome_id}"


def _decode_l2_entry(raw: Any) -> tuple[list[float | None], float] | None:
    """Decode a shared-cache entry into ``(prices, read_at_epoch_s)``."""
    if raw is None:
        return None
    try:
        text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    raw_prices = parsed.get("prices")
    read_at = parsed.get("read_at")
    if (
        not isinstance(raw_prices, list)
        or not isinstance(read_at, (int, float))
        or isinstance(read_at, bool)
    ):
        return None
    out: list[float | None] = []
    for item in raw_prices:
        if item is None:
            out.append(None)
        elif isinstance(item, (int, float)) and not isinstance(item, bool):
            out.append(float(item))
        else:
            return None
    return out, float(read_at)


async def _shared_redis():
    if not withheld_trades_cache_shared_enabled():
        return None
    try:
        from app.utils.request_cache import get_shared_async_redis

        return await get_shared_async_redis()
    except Exception:
        return None


async def resolve_cached_venue_trades(
    venue: str,
    outcome_ids: Sequence[int],
    *,
    engine_key: int = 0,
) -> tuple[dict[int, list[float | None]], list[int]]:
    """Return ``(hits, missed_ids)`` from L1 + Redis L2 for ``(venue, outcome_ids)``."""
    unique_ids = sorted({int(oid) for oid in outcome_ids})
    if not unique_ids or not withheld_trades_cache_enabled():
        return {}, unique_ids

    hits: dict[int, list[float | None]] = {}
    l1_misses: list[int] = []
    for oid in unique_ids:
        cached = _l1_get(engine_key, venue, oid)
        if cached is not None:
            hits[oid] = cached
        else:
            l1_misses.append(oid)

    if not l1_misses:
        return hits, []

    client = await _shared_redis()
    if client is None:
        return hits, l1_misses

    try:
        from app.utils.request_cache import bounded_redis_call

        keys = [_l2_key(venue, oid) for oid in l1_misses]
        res = await bounded_redis_call(
            lambda: client.mget(keys),
            treat_none_as_miss=False,
        )
        raw_vals = res.value if res.is_ok and isinstance(res.value, (list, tuple)) else None
    except Exception:
        logger.debug("withheld_trades_cache L2 read failed", exc_info=True)
        raw_vals = None

    if not raw_vals or len(raw_vals) != len(l1_misses):
        return hits, l1_misses

    now_wall = time.time()
    l2_hits: dict[int, list[float | None]] = {}
    l2_remaining_ttl: dict[int, float] = {}
    still_missed: list[int] = []
    for oid, raw in zip(l1_misses, raw_vals):
        decoded = _decode_l2_entry(raw)
        if decoded is None:
            still_missed.append(oid)
            continue
        prices, read_at = decoded
        # Remaining lifetime from the original DB read, never a fresh 60s from
        # the L2 copy (#13253 review: prevents 2x TTL across two web processes).
        remaining = (read_at + WITHHELD_TRADES_CACHE_TTL_SECONDS) - now_wall
        if remaining <= 0.0:
            still_missed.append(oid)
            continue
        capped = min(remaining, WITHHELD_TRADES_CACHE_TTL_SECONDS)
        hits[oid] = prices
        l2_hits[oid] = prices
        l2_remaining_ttl[oid] = capped

    if l2_hits:
        _l1_set_many(engine_key, venue, l2_hits, ttl_by_outcome=l2_remaining_ttl)
    return hits, still_missed


async def store_cached_venue_trades(
    venue: str,
    queried_ids: Sequence[int],
    fetched_rows: Sequence[tuple[int, Any]],
    *,
    engine_key: int = 0,
) -> None:
    """Populate L1 and Redis L2 from fresh DB ``(outcome_id, last_price)`` rows."""
    if not queried_ids or not withheld_trades_cache_enabled():
        return

    read_at = time.time()
    grouped: dict[int, list[float | None]] = {int(oid): [] for oid in queried_ids}
    for oid, price in fetched_rows:
        oid_int = int(oid)
        if oid_int not in grouped:
            continue
        grouped[oid_int].append(float(price) if price is not None else None)

    _l1_set_many(engine_key, venue, grouped)

    client = await _shared_redis()
    if client is None:
        return

    try:
        from app.utils.request_cache import bounded_redis_call

        ttl = int(WITHHELD_TRADES_CACHE_TTL_SECONDS)

        async def _write_pipeline() -> None:
            pipe = client.pipeline(transaction=False)
            for oid, prices in grouped.items():
                payload = json.dumps({"prices": prices, "read_at": read_at})
                pipe.setex(_l2_key(venue, oid), ttl, payload)
            await pipe.execute()

        await bounded_redis_call(_write_pipeline, treat_none_as_miss=False)
    except Exception:
        logger.debug("withheld_trades_cache L2 write failed", exc_info=True)


def _bm_l2_key(outcome_id: int) -> str:
    return f"{_BM_L2_PREFIX}:{outcome_id}"


def _decode_bm_entry(raw: Any) -> tuple[int, float] | None:
    if raw is None:
        return None
    try:
        text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    count = parsed.get("c")
    read_at = parsed.get("t")
    if (
        isinstance(count, bool)
        or not isinstance(count, int)
        or count < 0
        or isinstance(read_at, bool)
        or not isinstance(read_at, (int, float))
    ):
        return None
    return count, float(read_at)


async def resolve_cached_bookmaker_counts(
    outcome_ids: Sequence[int],
    *,
    engine_key: int = 0,
) -> tuple[dict[int, int], list[int]]:
    """Return ``(hits_nonzero, missed_ids)`` from L1 + Redis L2 for ``outcome_ids``.

    Missing outcomes (``c == 0``) are cached as hits omitted from ``hits_nonzero``
    so callers keep exact ``dict.get(oid, 1)`` parity without re-probing Postgres.
    """
    unique_ids = sorted({int(oid) for oid in outcome_ids})
    if not unique_ids or not withheld_trades_cache_enabled():
        return {}, unique_ids

    hits: dict[int, int] = {}
    l1_misses: list[int] = []
    now_mono = time.monotonic()
    with _l1_lock:
        for oid in unique_ids:
            key = (engine_key, _BM_L1_VENUE, oid)
            entry = _l1_cache.get(key)
            if entry is not None:
                expires_at, vals = entry
                if now_mono < expires_at and vals and isinstance(vals[0], int):
                    _l1_cache.move_to_end(key)
                    cnt = int(vals[0])
                    if cnt > 0:
                        hits[oid] = cnt
                    continue
                _l1_cache.pop(key, None)
            l1_misses.append(oid)

    if not l1_misses:
        return hits, []

    client = await _shared_redis()
    if client is None:
        return hits, l1_misses

    try:
        from app.utils.request_cache import bounded_redis_call

        keys = [_bm_l2_key(oid) for oid in l1_misses]
        res = await bounded_redis_call(
            lambda: client.mget(keys),
            treat_none_as_miss=False,
        )
        raw_vals = res.value if res.is_ok and isinstance(res.value, (list, tuple)) else None
    except Exception:
        logger.debug("bookmaker_counts L2 read failed", exc_info=True)
        raw_vals = None

    if not raw_vals or len(raw_vals) != len(l1_misses):
        return hits, l1_misses

    now_wall = time.time()
    still_missed: list[int] = []
    now_mono_write = time.monotonic()
    with _l1_lock:
        for oid, raw in zip(l1_misses, raw_vals):
            decoded = _decode_bm_entry(raw)
            if decoded is None:
                still_missed.append(oid)
                continue
            cnt, read_at = decoded
            remaining = (read_at + BOOKMAKER_COUNTS_CACHE_TTL_SECONDS) - now_wall
            if remaining <= 0.0:
                still_missed.append(oid)
                continue
            capped = min(remaining, BOOKMAKER_COUNTS_CACHE_TTL_SECONDS)
            if cnt > 0:
                hits[oid] = cnt
            key = (engine_key, _BM_L1_VENUE, oid)
            _l1_cache[key] = (now_mono_write + capped, [cnt])
            _l1_cache.move_to_end(key)
        while len(_l1_cache) > _L1_MAX_ENTRIES:
            _l1_cache.popitem(last=False)
    return hits, still_missed


async def store_cached_bookmaker_counts(
    queried_ids: Sequence[int],
    counts_by_oid: dict[int, int],
    *,
    engine_key: int = 0,
) -> None:
    """Populate L1 and Redis L2 from fresh ``_count_bookmakers_per_outcome`` results."""
    if not queried_ids or not withheld_trades_cache_enabled():
        return

    read_at = time.time()
    now_mono = time.monotonic()
    stored: dict[int, int] = {
        int(oid): int(counts_by_oid.get(int(oid), 0)) for oid in queried_ids
    }
    with _l1_lock:
        for oid, cnt in stored.items():
            key = (engine_key, _BM_L1_VENUE, oid)
            _l1_cache[key] = (now_mono + BOOKMAKER_COUNTS_CACHE_TTL_SECONDS, [cnt])
            _l1_cache.move_to_end(key)
        while len(_l1_cache) > _L1_MAX_ENTRIES:
            _l1_cache.popitem(last=False)

    client = await _shared_redis()
    if client is None:
        return

    try:
        from app.utils.request_cache import bounded_redis_call

        ttl = int(BOOKMAKER_COUNTS_CACHE_TTL_SECONDS)

        async def _write_pipeline() -> None:
            pipe = client.pipeline(transaction=False)
            for oid, cnt in stored.items():
                payload = json.dumps({"c": cnt, "t": read_at})
                pipe.setex(_bm_l2_key(oid), ttl, payload)
            await pipe.execute()

        await bounded_redis_call(_write_pipeline, treat_none_as_miss=False)
    except Exception:
        logger.debug("bookmaker_counts L2 write failed", exc_info=True)
