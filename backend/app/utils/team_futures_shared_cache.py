"""Bounded L1 + Redis L2 shared caches for ``_query_team_futures`` (#13762).

Eliminates repeated cold DB work across clubs sharing league futures boards,
multiple web workers/dynos, and the sibling ``/api/me/team-futures`` and
``/api/shared/team-futures`` endpoints while keeping freshness within the #13741
ceilings: 60 s for season/award futures (including season rows on a playing
club's page), 15 s when a market is linked to an event, and team page response
caching clamped to the earliest remaining piece expiry.

Active ONLY for real PostgreSQL ``AsyncSession`` callers
(``team_page_cache.is_real_pg_engine`` checks live in ``routes/user.py``), and
gated by ``TEAM_FUTURES_SHARED_CACHE_ENABLED`` (default ``"1"``). All Redis I/O
reuses ``get_shared_async_redis`` + ``bounded_redis_call`` so missing or slow
Redis degrades transparently to cold DB reads without opening new pools.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import threading
import time
import zlib
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Sequence

from sqlalchemy import ARRAY, Text, any_, func, literal, or_, select

from app.models.models import FuturesMarket, FuturesOutcome
from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

logger = logging.getLogger(__name__)

TEAM_FUTURES_SHARED_CACHE_ENV = "TEAM_FUTURES_SHARED_CACHE_ENABLED"
AWARD_Q2_TTL_SECONDS = 60.0
OPEN_FK_MARKETS_L1_TTL_SECONDS = 60.0
OPEN_FK_INDEX_L1_TTL_SECONDS = 60.0
OPEN_FK_INDEX_L2_TTL_SECONDS = 900.0
OPEN_FK_INDEX_MAX_BYTES = 2_000_000
_OPEN_FK_INDEX_MAX_UNCOMPRESSED_BYTES = 16 * 1024 * 1024
MARKET_CACHE_TTL_SEASON_SECONDS = 60.0
MARKET_CACHE_TTL_EVENT_SECONDS = 15.0
TEAM_FUTURES_REDIS_DEADLINE_MS = 250

_AWARD_Q2_L2_KEY = "team_futures:award_q2:v1"
_MKT_STATS_L2_PREFIX = "team_futures:mkt_stats:v1:"
_MKT_SCREEN_L2_PREFIX = "team_futures:mkt_screen:v1:"
OPEN_FK_INDEX_L2_KEY = "team_futures:open_fk_index:v1"
_OPEN_FK_INDEX_PREFIX = "z1:"
_OPEN_FK_INDEX_FORMAT_VERSION = 1

# Shared award market keywords used by both the 5-minute index builder and
# routes/user.py's award_q2 fallback so the two paths stay in exact lockstep.
TEAM_FUTURES_AWARD_KEYWORDS: tuple[str, ...] = (
    "MVP",
    "Player of the Year",
    "Rookie of the Year",
    "Defensive Player",
    "Coach of the Year",
    "Cy Young",
    "Heisman",
    "Most Improved",
    "Sixth Man",
    "Clutch",
    # Note: "Finals MVP" is subsumed by "%MVP%" and is omitted from the PG pattern list.
    "All-Star",
)

_L1_MARKET_MAX_ENTRIES = 4096
_L1_OPEN_FK_MARKETS_MAX_ENTRIES = 8
_L1_OPEN_FK_INDEX_MAX_ENTRIES = 4

_l1_lock = threading.Lock()
_l1_stats: OrderedDict[tuple[int, int], tuple[float, int, float | None, float]] = OrderedDict()
_l1_screen: OrderedDict[tuple[int, int], tuple[float, frozenset[int], float]] = OrderedDict()
_l1_open_fk_markets: OrderedDict[int, tuple[float, dict[str | None, tuple[int, ...]]]] = OrderedDict()
_l1_open_fk_index: OrderedDict[int, tuple[float, "OpenFkIndexSnapshot"]] = OrderedDict()


@dataclass(frozen=True, slots=True)
class OpenFkIndexSnapshot:
    """Derived expiring IDs for open standalone team-linked outcomes and award markets.

    Carries ZERO reader/user data and ZERO prices/quotes/names — only market/outcome
    IDs, non-null sport categories, team-to-(outcome_id, market_id) postings, and
    the build watermarks used by live tail queries.
    """

    built_at: float
    market_watermark: int
    outcome_watermark: int
    award_mids: tuple[int, ...]
    cat_by_mid: dict[int, str | None]
    team_outcomes: dict[int, tuple[tuple[int, int], ...]]

    def outcome_ids_for_teams(
        self,
        team_ids: Sequence[int],
        foreign_sport_cats: Sequence[str],
    ) -> list[int]:
        """Return sorted deduplicated indexed outcome IDs compatible with team sports."""
        foreign_set = set(foreign_sport_cats)
        cat_by_mid = self.cat_by_mid
        seen: set[int] = set()
        for tid in team_ids:
            for oid, mid in self.team_outcomes.get(int(tid), ()):
                cat = cat_by_mid.get(mid)
                if cat is not None and cat in foreign_set:
                    continue
                seen.add(oid)
        return sorted(seen)


def team_futures_shared_cache_enabled() -> bool:
    """Global kill switch for Part 2 shared ``_query_team_futures`` caches."""
    raw = os.environ.get(TEAM_FUTURES_SHARED_CACHE_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _redis_configured() -> bool:
    return bool(os.getenv("REDIS_URL", "").strip())


def clear_team_futures_shared_cache() -> None:
    """Clear process-local L1 market stats, screen, open-FK market, and index caches (tests)."""
    with _l1_lock:
        _l1_stats.clear()
        _l1_screen.clear()
        _l1_open_fk_markets.clear()
        _l1_open_fk_index.clear()


def read_open_fk_markets_l1(scope_key: int) -> dict[str | None, tuple[int, ...]] | None:
    """Return process-local open standalone futures market IDs grouped by sport category."""
    if not team_futures_shared_cache_enabled():
        return None
    now = time.monotonic()
    with _l1_lock:
        entry = _l1_open_fk_markets.get(scope_key)
        if entry is None:
            return None
        expires_at, by_cat = entry
        if expires_at <= now:
            del _l1_open_fk_markets[scope_key]
            return None
        _l1_open_fk_markets.move_to_end(scope_key)
        return by_cat


def write_open_fk_markets_l1(
    scope_key: int,
    by_cat: dict[str | None, tuple[int, ...]],
) -> None:
    """Store process-local open standalone futures market IDs for 60s (no Redis write)."""
    if not team_futures_shared_cache_enabled():
        return
    expires_at = time.monotonic() + OPEN_FK_MARKETS_L1_TTL_SECONDS
    frozen = {cat: tuple(mids) for cat, mids in by_cat.items()}
    with _l1_lock:
        if len(_l1_open_fk_markets) >= _L1_OPEN_FK_MARKETS_MAX_ENTRIES and scope_key not in _l1_open_fk_markets:
            _l1_open_fk_markets.popitem(last=False)
        _l1_open_fk_markets[scope_key] = (expires_at, frozen)
        _l1_open_fk_markets.move_to_end(scope_key)


def _stats_l2_key(market_id: int) -> str:
    return f"{_MKT_STATS_L2_PREFIX}{int(market_id)}"


def _screen_l2_key(market_id: int) -> str:
    return f"{_MKT_SCREEN_L2_PREFIX}{int(market_id)}"


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _serialize_award_rows(rows: Sequence[tuple[Any, Any, Any]]) -> list[list[Any]]:
    out: list[list[Any]] = []
    for o, m, sk in rows:
        res_date = getattr(m, "resolution_date", None)
        res_iso = res_date.isoformat() if isinstance(res_date, datetime) else res_date
        upd_at = getattr(m, "updated_at", None)
        upd_iso = upd_at.isoformat() if isinstance(upd_at, datetime) else upd_at
        o_dict = {
            "id": o.id,
            "market_id": o.market_id,
            "external_id": getattr(o, "external_id", None),
            "name": o.name,
            "team_id": o.team_id,
            "current_probability": o.current_probability,
            "probability_change_24h": o.probability_change_24h,
            "current_yes_bid": getattr(o, "current_yes_bid", None),
            "current_yes_ask": getattr(o, "current_yes_ask", None),
            "rank": o.rank,
            "is_winner": o.is_winner,
            "resolution_source": getattr(o, "resolution_source", None),
        }
        m_dict = {
            "id": m.id,
            "source": m.source,
            "external_id": getattr(m, "external_id", None),
            "sport_id": getattr(m, "sport_id", None),
            "event_id": getattr(m, "event_id", None),
            "name": m.name,
            "llm_sport_category": m.llm_sport_category,
            "market_tier": m.market_tier,
            "market_type": getattr(m, "market_type", None),
            "status": getattr(m, "status", "open"),
            "resolution_date": res_iso,
            "canonical_market_key": m.canonical_market_key,
            "market_metadata": getattr(m, "market_metadata", None),
            "updated_at": upd_iso,
        }
        out.append([o_dict, m_dict, sk])
    return out


def _deserialize_award_rows(encoded_rows: Any) -> list[tuple[SimpleNamespace, SimpleNamespace, Any]] | None:
    if not isinstance(encoded_rows, list):
        return None
    out: list[tuple[SimpleNamespace, SimpleNamespace, Any]] = []
    for entry in encoded_rows:
        if not isinstance(entry, (list, tuple)) or len(entry) != 3:
            return None
        o_dict, m_dict, sk = entry
        if not isinstance(o_dict, dict) or not isinstance(m_dict, dict):
            return None
        m_copy = dict(m_dict)
        for dt_key in ("resolution_date", "updated_at"):
            raw_val = m_copy.get(dt_key)
            if isinstance(raw_val, str):
                try:
                    m_copy[dt_key] = datetime.fromisoformat(raw_val)
                except ValueError:
                    return None
            elif raw_val is not None and not isinstance(raw_val, datetime):
                return None
        out.append((SimpleNamespace(**o_dict), SimpleNamespace(**m_copy), sk))
    return out


async def read_award_outcomes_cache(scope_key: int) -> tuple[float, list[tuple[SimpleNamespace, SimpleNamespace, Any]]] | None:
    """Read shared ``q2`` award snapshot from Redis L2 if fresh within 60 s."""
    del scope_key  # Single Postgres DB backs Redis L2 across workers.
    if not team_futures_shared_cache_enabled() or not _redis_configured():
        return None
    try:
        client = await get_shared_async_redis()
        res = await bounded_redis_call(
            lambda: client.get(_AWARD_Q2_L2_KEY),
            deadline_ms=TEAM_FUTURES_REDIS_DEADLINE_MS,
        )
    except Exception:
        logger.debug("team_futures q2 L2 read failed", exc_info=True)
        return None
    if not res.is_ok or res.value is None:
        return None
    try:
        text = res.value.decode("utf-8") if isinstance(res.value, (bytes, bytearray)) else str(res.value)
        parsed = json.loads(text)
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    ts = parsed.get("ts")
    if not isinstance(ts, (int, float)):
        return None
    age = time.time() - float(ts)
    if age < 0.0:
        age = 0.0
    if age >= AWARD_Q2_TTL_SECONDS:
        return None
    rows = _deserialize_award_rows(parsed.get("rows"))
    if rows is None:
        return None
    return float(ts), rows


async def write_award_outcomes_cache(
    scope_key: int,
    wall_ts: float,
    rows: Sequence[tuple[Any, Any, Any]],
) -> None:
    """Publish ``q2`` award snapshot to Redis L2 with a 60 s expiry."""
    del scope_key
    if not team_futures_shared_cache_enabled() or not _redis_configured():
        return
    try:
        payload = json.dumps(
            {"ts": float(wall_ts), "rows": _serialize_award_rows(rows)},
            default=_json_default,
        )
        client = await get_shared_async_redis()
        await bounded_redis_call(
            lambda: client.setex(_AWARD_Q2_L2_KEY, int(AWARD_Q2_TTL_SECONDS), payload),
            deadline_ms=TEAM_FUTURES_REDIS_DEADLINE_MS,
            treat_none_as_miss=False,
        )
    except Exception:
        logger.debug("team_futures q2 L2 write failed", exc_info=True)


def _l1_get_stats_and_screen(
    scope_key: int,
    market_ids: Sequence[int],
    *,
    include_screen: bool,
) -> tuple[dict[int, tuple[int, float | None, float]], dict[int, tuple[set[int], float]]]:
    now_mono = time.monotonic()
    stats_hits: dict[int, tuple[int, float | None, float]] = {}
    screen_hits: dict[int, tuple[set[int], float]] = {}
    with _l1_lock:
        for mid in market_ids:
            key = (scope_key, mid)
            s_entry = _l1_stats.get(key)
            if s_entry is not None:
                expires_at, tot, fsum, written_at = s_entry
                if now_mono < expires_at:
                    _l1_stats.move_to_end(key)
                    stats_hits[mid] = (tot, fsum, written_at)
                else:
                    _l1_stats.pop(key, None)
            if include_screen:
                sc_entry = _l1_screen.get(key)
                if sc_entry is not None:
                    expires_at, withheld_fs, written_at = sc_entry
                    if now_mono < expires_at:
                        _l1_screen.move_to_end(key)
                        screen_hits[mid] = (set(withheld_fs), written_at)
                    else:
                        _l1_screen.pop(key, None)
    return stats_hits, screen_hits


def _l1_set_market_entries(
    scope_key: int,
    *,
    stats_entries: dict[int, tuple[int, float | None, float, float]],
    screen_entries: dict[int, tuple[set[int], float, float]],
) -> None:
    if not stats_entries and not screen_entries:
        return
    now_mono = time.monotonic()
    with _l1_lock:
        for mid, (tot, fsum, written_at, ttl_rem) in stats_entries.items():
            if ttl_rem <= 0.0:
                continue
            key = (scope_key, mid)
            _l1_stats[key] = (now_mono + ttl_rem, int(tot), fsum, float(written_at))
            _l1_stats.move_to_end(key)
        while len(_l1_stats) > _L1_MARKET_MAX_ENTRIES:
            _l1_stats.popitem(last=False)

        for mid, (withheld_ids, written_at, ttl_rem) in screen_entries.items():
            if ttl_rem <= 0.0:
                continue
            key = (scope_key, mid)
            _l1_screen[key] = (now_mono + ttl_rem, frozenset(withheld_ids), float(written_at))
            _l1_screen.move_to_end(key)
        while len(_l1_screen) > _L1_MARKET_MAX_ENTRIES:
            _l1_screen.popitem(last=False)


def _decode_json_list(raw: Any) -> list[Any] | None:
    if raw is None:
        return None
    try:
        text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
        parsed = json.loads(text)
    except Exception:
        return None
    return parsed if isinstance(parsed, list) else None


async def read_market_stats_and_screen(
    scope_key: int,
    market_ids: Sequence[int],
    *,
    include_screen: bool,
) -> tuple[dict[int, tuple[int, float | None, float]], dict[int, tuple[set[int], float]]]:
    """Resolve cached per-market ``stats`` and ``screen`` verdicts (L1 + single ``MGET``)."""
    unique_ids = list(dict.fromkeys(int(m) for m in market_ids))
    if not unique_ids or not team_futures_shared_cache_enabled():
        return {}, {}

    stats_hits, screen_hits = _l1_get_stats_and_screen(
        scope_key, unique_ids, include_screen=include_screen
    )
    missing_stats = [mid for mid in unique_ids if mid not in stats_hits]
    missing_screen = (
        [mid for mid in unique_ids if mid not in screen_hits] if include_screen else []
    )
    if (not missing_stats and not missing_screen) or not _redis_configured():
        return stats_hits, screen_hits

    keys = [_stats_l2_key(mid) for mid in missing_stats] + [
        _screen_l2_key(mid) for mid in missing_screen
    ]
    try:
        client = await get_shared_async_redis()
        res = await bounded_redis_call(
            lambda: client.mget(keys),
            deadline_ms=TEAM_FUTURES_REDIS_DEADLINE_MS,
            treat_none_as_miss=False,
        )
    except Exception:
        logger.debug("team_futures market L2 mget failed", exc_info=True)
        return stats_hits, screen_hits

    if not res.is_ok or not isinstance(res.value, (list, tuple)) or len(res.value) != len(keys):
        return stats_hits, screen_hits

    now_wall = time.time()
    n_stats = len(missing_stats)
    l1_stats_fill: dict[int, tuple[int, float | None, float, float]] = {}
    l1_screen_fill: dict[int, tuple[set[int], float, float]] = {}

    for mid, raw in zip(missing_stats, res.value[:n_stats]):
        parsed = _decode_json_list(raw)
        if not parsed or len(parsed) != 4:
            continue
        tot, fsum, written_at, entry_ttl = parsed
        if (
            isinstance(tot, bool)
            or not isinstance(tot, int)
            or isinstance(written_at, bool)
            or not isinstance(written_at, (int, float))
            or isinstance(entry_ttl, bool)
            or not isinstance(entry_ttl, (int, float))
        ):
            continue
        if fsum is not None and (isinstance(fsum, bool) or not isinstance(fsum, (int, float))):
            continue
        age = max(0.0, now_wall - float(written_at))
        rem_ttl = float(entry_ttl) - age
        if rem_ttl <= 0.0:
            continue
        fsum_val = float(fsum) if fsum is not None else None
        stats_hits[mid] = (tot, fsum_val, float(written_at))
        l1_stats_fill[mid] = (tot, fsum_val, float(written_at), min(rem_ttl, float(entry_ttl)))

    for mid, raw in zip(missing_screen, res.value[n_stats:]):
        parsed = _decode_json_list(raw)
        if not parsed or len(parsed) != 3:
            continue
        withheld_list, written_at, entry_ttl = parsed
        if (
            not isinstance(withheld_list, list)
            or isinstance(written_at, bool)
            or not isinstance(written_at, (int, float))
            or isinstance(entry_ttl, bool)
            or not isinstance(entry_ttl, (int, float))
        ):
            continue
        age = max(0.0, now_wall - float(written_at))
        rem_ttl = float(entry_ttl) - age
        if rem_ttl <= 0.0:
            continue
        w_set = {int(x) for x in withheld_list}
        screen_hits[mid] = (w_set, float(written_at))
        l1_screen_fill[mid] = (w_set, float(written_at), min(rem_ttl, float(entry_ttl)))

    _l1_set_market_entries(
        scope_key, stats_entries=l1_stats_fill, screen_entries=l1_screen_fill
    )
    return stats_hits, screen_hits


async def write_market_stats_and_screen(
    scope_key: int,
    *,
    stats_entries: dict[int, tuple[int, float | None, float]],
    screen_entries: dict[int, tuple[set[int], float]],
    ttl_by_mid: dict[int, float],
) -> None:
    """Publish per-market ``stats`` and sound ``screen`` verdicts (L1 + single pipeline)."""
    if not team_futures_shared_cache_enabled():
        return
    if not stats_entries and not screen_entries:
        return

    l1_stats_fill: dict[int, tuple[int, float | None, float, float]] = {}
    l1_screen_fill: dict[int, tuple[set[int], float, float]] = {}
    for mid, (tot, fsum, written_at) in stats_entries.items():
        ttl = float(ttl_by_mid.get(mid, MARKET_CACHE_TTL_SEASON_SECONDS))
        if ttl > 0.0:
            l1_stats_fill[mid] = (int(tot), fsum, float(written_at), ttl)
    for mid, (w_set, written_at) in screen_entries.items():
        ttl = float(ttl_by_mid.get(mid, MARKET_CACHE_TTL_SEASON_SECONDS))
        if ttl > 0.0:
            l1_screen_fill[mid] = (set(w_set), float(written_at), ttl)

    _l1_set_market_entries(
        scope_key, stats_entries=l1_stats_fill, screen_entries=l1_screen_fill
    )

    if not _redis_configured():
        return
    try:
        client = await get_shared_async_redis()

        async def _write_pipe() -> None:
            pipe = client.pipeline(transaction=False)
            for mid, (tot, fsum, written_at, ttl) in l1_stats_fill.items():
                payload = json.dumps(
                    [tot, fsum, written_at, ttl],
                    default=_json_default,
                )
                pipe.setex(_stats_l2_key(mid), max(1, int(ttl)), payload)
            for mid, (w_set, written_at, ttl) in l1_screen_fill.items():
                payload = json.dumps(
                    [sorted(w_set), written_at, ttl],
                )
                pipe.setex(_screen_l2_key(mid), max(1, int(ttl)), payload)
            await pipe.execute()

        await bounded_redis_call(
            _write_pipe,
            deadline_ms=TEAM_FUTURES_REDIS_DEADLINE_MS,
            treat_none_as_miss=False,
        )
    except Exception:
        logger.debug("team_futures market L2 write failed", exc_info=True)


def serialize_open_fk_index(snap: OpenFkIndexSnapshot) -> bytes:
    """Encode an ``OpenFkIndexSnapshot`` as zlib-compressed ASCII ``z1:<base64>`` bytes."""
    payload = {
        "v": _OPEN_FK_INDEX_FORMAT_VERSION,
        "ts": float(snap.built_at),
        "mw": int(snap.market_watermark),
        "ow": int(snap.outcome_watermark),
        "am": [int(m) for m in snap.award_mids],
        "cm": {str(int(m)): cat for m, cat in snap.cat_by_mid.items() if cat is not None},
        "to": {
            str(int(tid)): [val for pair in pairs for val in (int(pair[0]), int(pair[1]))]
            for tid, pairs in sorted(snap.team_outcomes.items())
            if pairs
        },
    }
    raw_json = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    compressed = zlib.compress(raw_json, level=6)
    encoded = base64.b64encode(compressed).decode("ascii")
    return f"{_OPEN_FK_INDEX_PREFIX}{encoded}".encode("ascii")


def deserialize_open_fk_index(
    raw: Any,
    *,
    now: float | None = None,
) -> OpenFkIndexSnapshot | None:
    """Decode and validate an ``OpenFkIndexSnapshot`` payload if fresh within L2 TTL."""
    if raw is None:
        return None
    if isinstance(raw, memoryview):
        raw_bytes = raw.tobytes()
    elif isinstance(raw, (bytes, bytearray)):
        raw_bytes = bytes(raw)
    elif isinstance(raw, str):
        raw_bytes = raw.encode("ascii", errors="strict") if raw.isascii() else b""
    else:
        return None

    prefix_bytes = _OPEN_FK_INDEX_PREFIX.encode("ascii")
    if not raw_bytes.startswith(prefix_bytes):
        return None
    try:
        compressed = base64.b64decode(raw_bytes[len(prefix_bytes) :], validate=True)
        decompressor = zlib.decompressobj()
        raw_json = decompressor.decompress(compressed, _OPEN_FK_INDEX_MAX_UNCOMPRESSED_BYTES)
        if decompressor.unconsumed_tail or not decompressor.eof:
            return None
        parsed = json.loads(raw_json.decode("utf-8"))
    except (binascii.Error, zlib.error, UnicodeDecodeError, ValueError):
        return None

    if not isinstance(parsed, dict) or parsed.get("v") != _OPEN_FK_INDEX_FORMAT_VERSION:
        return None
    ts = parsed.get("ts")
    mw = parsed.get("mw")
    ow = parsed.get("ow")
    am_raw = parsed.get("am")
    cm_raw = parsed.get("cm")
    to_raw = parsed.get("to")
    if (
        isinstance(ts, bool)
        or not isinstance(ts, (int, float))
        or isinstance(mw, bool)
        or not isinstance(mw, int)
        or mw < 0
        or isinstance(ow, bool)
        or not isinstance(ow, int)
        or ow < 0
        or not isinstance(am_raw, list)
        or not isinstance(cm_raw, dict)
        or not isinstance(to_raw, dict)
    ):
        return None

    now_wall = time.time() if now is None else float(now)
    age = max(0.0, now_wall - float(ts))
    if age >= OPEN_FK_INDEX_L2_TTL_SECONDS:
        return None

    award_mids: list[int] = []
    for mid in am_raw:
        if isinstance(mid, bool) or not isinstance(mid, int):
            return None
        award_mids.append(mid)

    cat_by_mid: dict[int, str | None] = {}
    for mid_s, cat in cm_raw.items():
        if not isinstance(mid_s, str) or (cat is not None and not isinstance(cat, str)):
            return None
        try:
            cat_by_mid[int(mid_s)] = cat
        except ValueError:
            return None

    team_outcomes: dict[int, tuple[tuple[int, int], ...]] = {}
    for tid_s, flat_pairs in to_raw.items():
        if not isinstance(tid_s, str) or not isinstance(flat_pairs, list) or len(flat_pairs) % 2 != 0:
            return None
        try:
            tid = int(tid_s)
        except ValueError:
            return None
        pairs: list[tuple[int, int]] = []
        for idx in range(0, len(flat_pairs), 2):
            oid = flat_pairs[idx]
            mid = flat_pairs[idx + 1]
            if (
                isinstance(oid, bool)
                or not isinstance(oid, int)
                or isinstance(mid, bool)
                or not isinstance(mid, int)
            ):
                return None
            pairs.append((oid, mid))
        if pairs:
            team_outcomes[tid] = tuple(pairs)

    return OpenFkIndexSnapshot(
        built_at=float(ts),
        market_watermark=mw,
        outcome_watermark=ow,
        award_mids=tuple(award_mids),
        cat_by_mid=cat_by_mid,
        team_outcomes=team_outcomes,
    )


def read_open_fk_index_l1(scope_key: int) -> OpenFkIndexSnapshot | None:
    """Return process-local cached ``OpenFkIndexSnapshot`` if fresh within L1 & L2 TTLs."""
    if not team_futures_shared_cache_enabled():
        return None
    now_mono = time.monotonic()
    with _l1_lock:
        entry = _l1_open_fk_index.get(scope_key)
        if entry is None:
            return None
        expires_at, snap = entry
        if expires_at <= now_mono:
            del _l1_open_fk_index[scope_key]
            return None
        _l1_open_fk_index.move_to_end(scope_key)
        return snap


def write_open_fk_index_l1(scope_key: int, snap: OpenFkIndexSnapshot) -> None:
    """Store ``OpenFkIndexSnapshot`` in process-local L1 bounded by remaining L2 TTL."""
    if not team_futures_shared_cache_enabled():
        return
    age = max(0.0, time.time() - float(snap.built_at))
    rem_l2 = OPEN_FK_INDEX_L2_TTL_SECONDS - age
    if rem_l2 <= 0.0:
        return
    expires_at = time.monotonic() + min(OPEN_FK_INDEX_L1_TTL_SECONDS, rem_l2)
    with _l1_lock:
        if (
            len(_l1_open_fk_index) >= _L1_OPEN_FK_INDEX_MAX_ENTRIES
            and scope_key not in _l1_open_fk_index
        ):
            _l1_open_fk_index.popitem(last=False)
        _l1_open_fk_index[scope_key] = (expires_at, snap)
        _l1_open_fk_index.move_to_end(scope_key)


async def read_open_fk_index_cache(
    scope_key: int,
) -> tuple[OpenFkIndexSnapshot | None, str]:
    """Read shared ``open_fk_index`` from L1 or Redis L2, returning ``(snap, src)``."""
    if not team_futures_shared_cache_enabled():
        return None, "miss"
    l1 = read_open_fk_index_l1(scope_key)
    if l1 is not None:
        return l1, "l1"
    if not _redis_configured():
        return None, "miss"
    try:
        client = await get_shared_async_redis()
        res = await bounded_redis_call(
            lambda: client.get(OPEN_FK_INDEX_L2_KEY),
            deadline_ms=TEAM_FUTURES_REDIS_DEADLINE_MS,
        )
    except Exception:
        logger.debug("team_futures open_fk_index L2 read failed", exc_info=True)
        return None, "miss"
    if not res.is_ok or res.value is None:
        return None, "miss"
    snap = deserialize_open_fk_index(res.value)
    if snap is None:
        return None, "miss"
    write_open_fk_index_l1(scope_key, snap)
    return snap, "l2"


async def warm_open_fk_index_l1(engine: Any) -> str:
    """Best-effort lifespan warm-up loading ``open_fk_index`` (and L2 award snapshot) into L1."""
    if not team_futures_shared_cache_enabled() or not _redis_configured():
        return "disabled"
    sync_engine = getattr(engine, "sync_engine", None)
    scope_key = id(sync_engine if sync_engine is not None else engine)
    try:
        snap, src = await read_open_fk_index_cache(scope_key)
        try:
            award_res = await read_award_outcomes_cache(scope_key)
            if award_res is not None:
                from app.routes import user as user_route

                award_wall_ts, award_rows = award_res
                age = max(0.0, time.time() - award_wall_ts)
                if len(user_route._award_outcomes_cache) >= user_route._AWARD_OUTCOMES_CACHE_MAX:
                    oldest_ak = min(
                        user_route._award_outcomes_cache,
                        key=lambda k: user_route._award_outcomes_cache[k][0],
                    )
                    del user_route._award_outcomes_cache[oldest_ak]
                user_route._award_outcomes_cache[scope_key] = (
                    time.monotonic() - age,
                    award_wall_ts,
                    award_rows,
                )
        except Exception:
            logger.debug("startup award_q2 L1 warm skipped", exc_info=True)
        return src if snap is not None else "miss"
    except Exception:
        logger.debug("startup open_fk_index warm skipped", exc_info=True)
        return "error"


def publish_open_fk_index_sync(
    rc: Any,
    snap: OpenFkIndexSnapshot,
) -> tuple[bool, int, str | None]:
    """Publish compressed ``OpenFkIndexSnapshot`` to Redis with size ceiling guard."""
    encoded = serialize_open_fk_index(snap)
    nbytes = len(encoded)
    if nbytes > OPEN_FK_INDEX_MAX_BYTES:
        return False, nbytes, f"payload {nbytes}B exceeds {OPEN_FK_INDEX_MAX_BYTES}B cap"
    rc.setex(OPEN_FK_INDEX_L2_KEY, int(OPEN_FK_INDEX_L2_TTL_SECONDS), encoded)
    return True, nbytes, None


async def build_open_fk_index(
    db: Any,
    *,
    chunk_size: int = 5000,
    outcome_watermark_cap: int | None = None,
) -> tuple[OpenFkIndexSnapshot, dict[str, int]]:
    """Scan open standalone markets and team-linked outcomes once for the shared index."""
    market_wm = int(
        (await db.execute(select(func.coalesce(func.max(FuturesMarket.id), 0)))).scalar_one()
        or 0
    )
    raw_outcome_wm = int(
        (await db.execute(select(func.coalesce(func.max(FuturesOutcome.id), 0)))).scalar_one()
        or 0
    )
    outcome_wm = (
        min(raw_outcome_wm, int(outcome_watermark_cap))
        if outcome_watermark_cap is not None
        else raw_outcome_wm
    )

    is_pg = False
    try:
        bind = db.get_bind()
        is_pg = getattr(getattr(bind, "dialect", None), "name", None) == "postgresql"
    except Exception:
        is_pg = False

    award_pats = [f"%{kw}%" for kw in TEAM_FUTURES_AWARD_KEYWORDS]
    if is_pg:
        is_award_expr = FuturesMarket.name.ilike(any_(literal(award_pats, ARRAY(Text))))
    else:
        is_award_expr = or_(*(FuturesMarket.name.ilike(p) for p in award_pats))

    market_rows = (
        await db.execute(
            select(
                FuturesMarket.id,
                FuturesMarket.llm_sport_category,
                is_award_expr.label("is_award"),
            )
            .where(
                FuturesMarket.status == "open",
                FuturesMarket.event_id.is_(None),
                ~FuturesMarket.name.ilike("% vs %"),
                ~FuturesMarket.name.ilike("% vs. %"),
            )
            .order_by(FuturesMarket.id.asc())
        )
    ).all()

    open_mids: list[int] = []
    full_cat_by_mid: dict[int, str | None] = {}
    award_mids: list[int] = []
    for mid, cat, is_award in market_rows:
        mid_i = int(mid)
        open_mids.append(mid_i)
        if cat is not None:
            full_cat_by_mid[mid_i] = cat
        if bool(is_award):
            award_mids.append(mid_i)

    team_outcomes_mut: dict[int, list[tuple[int, int]]] = {}
    team_mids_with_hits: set[int] = set()
    team_outcome_count = 0
    del chunk_size  # Retained for signature compatibility; single joined query replaces chunked polling.
    o_rows = (
        await db.execute(
            select(
                FuturesOutcome.team_id,
                FuturesOutcome.id,
                FuturesOutcome.market_id,
            )
            .join(FuturesMarket, FuturesOutcome.market_id == FuturesMarket.id)
            .where(
                FuturesOutcome.team_id.isnot(None),
                FuturesMarket.status == "open",
                FuturesMarket.event_id.is_(None),
                ~FuturesMarket.name.ilike("% vs %"),
                ~FuturesMarket.name.ilike("% vs. %"),
            )
        )
    ).all()
    for tid, oid, mid in o_rows:
        tid_i = int(tid)
        oid_i = int(oid)
        mid_i = int(mid)
        team_outcomes_mut.setdefault(tid_i, []).append((oid_i, mid_i))
        team_mids_with_hits.add(mid_i)
        team_outcome_count += 1

    cat_by_mid = {
        mid: full_cat_by_mid[mid]
        for mid in team_mids_with_hits
        if mid in full_cat_by_mid
    }
    team_outcomes = {
        tid: tuple(sorted(pairs))
        for tid, pairs in team_outcomes_mut.items()
    }
    snap = OpenFkIndexSnapshot(
        built_at=time.time(),
        market_watermark=market_wm,
        outcome_watermark=outcome_wm,
        award_mids=tuple(award_mids),
        cat_by_mid=cat_by_mid,
        team_outcomes=team_outcomes,
    )
    counts = {
        "open_markets": len(open_mids),
        "team_markets": len(team_mids_with_hits),
        "team_outcomes": team_outcome_count,
        "teams": len(team_outcomes),
        "award_markets": len(award_mids),
    }
    return snap, counts
