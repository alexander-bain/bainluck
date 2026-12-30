"""Stored raw-snapshot prefix cache for slow futures charts (#14002, Ruling 517: A).

Stores zlib-compressed raw ``futures_odds_snapshots`` rows (with fold metadata
``valid_until`` and ``reading_count`` intact for #14185) through ``tail_from``.
Reads stitch ``cached_prefix + live_straddling + live_tail`` and feed the exact
live Python chart pipeline — never caching pre-computed probabilities or
pre-formatted chart payloads.

Cleanup / LRU eviction deletes cached prefix rows from ``futures_chart_cache``
ONLY and never deletes or modifies rows in ``futures_odds_snapshots`` (ruling 519).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import zlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import os

try:
    import orjson as _orjson
except ImportError:  # pragma: no cover - fallback when optional wheel absent
    _orjson = None

from sqlalchemy import case, delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from app.models.models import FuturesChartCache, FuturesMarket, FuturesOutcome, FuturesOddsSnapshot
from app.utils.duplicate_condition_outcomes import drop_duplicate_legs
from app.utils.futures_chart_budget import ChartBudgetExceeded, run_budgeted_db_call
from app.utils.futures_price_screen import dated_trade_points, withheld_price_outcome_ids
from app.utils.market_staleness import stale_observation_keys
from app.utils.outcome_display import board_uses_scaled_display, fresh_kalshi_no_bid_outcome_ids
from app.utils.folded_futures_snapshots import (
    FoldedSnapshotPoint,
    expand_folded_snapshot_rows,
    fetch_straddling_folded_rows,
    fetch_window_snapshot_points,
    is_folded_confirmed_row,
)
from app.utils.futures_single_outcome_history import (
    _FOLDED_STEP_CAP_SECONDS,
    _LATEST_FIELD_ROW_SQL,
    _MAX_FIELD_TS_SQL,
    _NON_EXCLUSIVE_TARGET_SPARSE_SQL,
    _SINGLE_OUTCOME_DENSE_THRESHOLD,
    _SINGLE_OUTCOME_TARGET_BUCKETS,
    _TARGET_INSTANTS_SQL,
    _row_from_tuple,
    fetch_single_outcome_window_snapshots,
    session_is_postgres,
)
from app.utils.size_score import MarketSizeSignals, how_big_is_this

logger = logging.getLogger(__name__)

_EPOCH_UTC = datetime(1970, 1, 1, tzinfo=timezone.utc)

CHART_CACHE_SCHEMA_VERSION = 1

# Retention & byte ceilings (reported verbatim to owner on Order #3 PR).
MAX_SCOPES_CEILING = 2500
MAX_PAYLOAD_BYTES_CEILING = 256 * 1024 * 1024  # 256 MiB compressed (< 512 MiB relation)
MAX_SINGLE_ROW_ZLIB_BYTES = 4 * 1024 * 1024    # 4 MiB safety cap per raw prefix scope
MAX_RESPONSE_ZLIB_BYTES = 2 * 1024 * 1024      # 2 MiB compressed cap (~2x worst-case response)
MAX_RESPONSE_RAW_BYTES = 16 * 1024 * 1024      # 16 MiB decompressed cap (~2x top-50 response)
MAX_MARKET_SCOPE_ROWS = 250_000
EVICTION_MAX_IDLE_DAYS = 30

# Off-request-path pre-built response thresholds & staleness (#14540).
LARGE_CHART_OUTCOME_THRESHOLD = 12
LARGE_CHART_ROW_THRESHOLD = 25_000
LARGE_CHART_FULL_RANGE_OUTCOME_THRESHOLD = 6
RESPONSE_CACHE_REFRESH_SECONDS = 1800
RESPONSE_CACHE_FRESH_MIN_AGE_SECONDS = 300
RESPONSE_CACHE_STALE_GRACE_SECONDS = 86_400
RESPONSE_WORKER_TIMEOUT_MS = 60_000
PREWARM_TOP_LARGE_RESPONSES = 15
_CANONICAL_FIXED_RESPONSE_HOURS: frozenset[int] = frozenset({720, 4320})
PREWARM_RESPONSE_SPECS: tuple[tuple[str, int | None, bool, int], ...] = (
    ("hist", None, True, 10),    # Web /futures/[id] range=full and derived "all"
    ("hist", None, True, 50),    # Explicit range=full&top_n=50
    ("hist", 4320, False, 50),   # iOS EvolutionChartView & Web EvolutionView 6M/Season
    ("hist", 720, False, 10),    # Web /futures/[id] 1M chip
    ("hist", 168, False, 10),    # Default /api/futures/{id}/history?hours=168&top_n=10
    ("tl", 4320, False, 50),     # iOS EvolutionChartView 6M/Season timeline
    ("tl", None, True, 10),      # /probability-timeline?range=full default
    ("tl", None, True, 50),      # /probability-timeline?range=full&top=50
)
PREWARM_EXTRA_RESPONSE_SPECS: tuple[tuple[str, int | None, bool, int], ...] = (
    ("hist", None, True, 10),
    ("hist", 4320, False, 50),
    ("hist", 168, False, 10),
    ("tl", 4320, False, 50),
    ("tl", None, True, 10),
)

# Staleness, refresh & stopping bounds.
STALE_BYPASS_HOURS = 48
REFRESH_AGE_HOURS = 6
RESOLVED_STOP_AFTER_HOURS = 24
WINDOW_LEFT_CUSHION_HOURS = 12

# Resumable slice walker bounds.
SLICE_STATEMENT_TIMEOUT_MS = 15_000
SLICE_DAYS_SEQUENCE: tuple[int, ...] = (14, 7, 3, 1)
MAX_FAIL_STREAK = 3
MAX_CAS_RETRIES = 4

# Background task & Redis dedup settings.
ENQUEUE_LOCK_TTL_SECONDS = 600
READER_LAST_READ_TOUCH_MIN_AGE = timedelta(minutes=5)
BEAT_MAX_FILLS_PER_RUN = 20
BEAT_SOFT_DEADLINE_SECONDS = 150.0
BEAT_MAX_DB_SECONDS = 120.0
DAILY_PRUNE_INTERVAL_SECONDS = 86_400
PREWARM_TOP_MARKETS_LIMIT = 100
# The comparison of stored charts with the live readings (#14002). It used to open every run,
# before any budget was looked at, and a week of runs was stopped at the task's 240 seconds
# with nothing built. It now closes a run: after the refreshes and pre-builds, at most once a
# day, and never past ``BEAT_LAST_WORK_SECONDS`` of the run.
FOLD_CHECK_INTERVAL_SECONDS = 86_400
FOLD_CHECK_MAX_SECONDS = 60.0
BEAT_LAST_WORK_SECONDS = 210.0
# A signature counts every reading a chart holds. Past this limit the chart goes without one.
SIGNATURE_STATEMENT_TIMEOUT_MS = 5_000
#: ``fold_sig_text`` of a chart too long to sign in time: served as usual, never compared.
FOLD_SIG_TOO_SLOW = "too_slow"
#: ``last_fill_error`` of a ready chart the comparison found out of step. Readers keep the
#: stored chart (the same line, spaced differently) until the next build replaces it in full.
OUT_OF_STEP_MARK = "out_of_step"
_LAST_PRUNE_REDIS_KEY = "futures_chart_cache:last_prune_ts"
_LAST_FOLD_CHECK_REDIS_KEY = "futures_chart_cache:last_fold_check_ts"
_LAST_READ_HASH_REDIS_KEY = "futures_chart_cache:last_read_touches"
_READ_TOUCH_THROTTLE_FMT = "futures_chart_cache:read_touch:{market_id}:{scope_key}"
_FILL_LOCK_KEY_FMT = "futures_chart_cache:fill_lock:{market_id}:{scope_key}"
CHART_CACHE_ENABLED_ENV = "FUTURES_CHART_CACHE_ENABLED"
CHART_CACHE_DISABLED_REDIS_KEY = "futures_chart_cache:disabled"
_ENV_FALSE_VALUES = frozenset({"0", "false", "no", "off"})
_REDIS_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


def is_chart_cache_enabled() -> bool:
    """Zero-release kill switch for ``futures_chart_cache`` reads and writes.

    Disabled when ``FUTURES_CHART_CACHE_ENABLED`` is falsy (e.g. ``"0"``) or
    when Redis key ``futures_chart_cache:disabled`` is truthy (e.g. ``"1"``).
    Fails open if Redis is unreachable so Redis hiccups never silence caching.
    """
    env_raw = os.environ.get(CHART_CACHE_ENABLED_ENV)
    if env_raw is not None and env_raw.strip().lower() in _ENV_FALSE_VALUES:
        return False
    try:
        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client(
            socket_timeout=0.25, socket_connect_timeout=0.25, fast_fail=True
        )
        raw = rc.get(CHART_CACHE_DISABLED_REDIS_KEY)
        if raw is not None:
            text_val = (
                raw.decode("utf-8", errors="ignore")
                if isinstance(raw, (bytes, bytearray))
                else str(raw)
            )
            if text_val.strip().lower() in _REDIS_TRUE_VALUES:
                return False
    except Exception:  # noqa: BLE001 — fail open when Redis is unreachable
        pass
    return True


@dataclass(frozen=True, slots=True)
class ParsedScope:
    """Decoded structured scope parsed from ``futures_chart_cache.scope_key``."""

    scope_type: str  # "outcome" | "market" | "response"
    outcome_id: int | None
    hours: int | None
    full_range: bool
    route_kind: str | None = None
    top_n: int | None = None


@dataclass(slots=True)
class CachedResponseReadResult:
    """Result from attempting an off-request-path pre-built chart response read."""

    hit: bool
    reason: str
    body_bytes: bytes | None = None
    stale: bool = False
    fill_status: str | None = None
    built_at: datetime | None = None
    enqueued: bool = False
    terminal_failed: bool = False


@dataclass(slots=True)
class CachedRowsPayload:
    """Unpacked cached prefix payload from ``futures_chart_cache.rows_zlib``."""

    dense_mode: bool
    bucket_sec: int
    rows: list[FoldedSnapshotPoint]
    target_timestamps: list[datetime]
    fold_sig: tuple[int, ...] | None = None
    global_extremes: dict[str, tuple[float, int]] | None = None
    omit_over_sum_cap: bool = False


@dataclass(slots=True)
class SingleOutcomeCacheReadResult:
    """Result from attempting a cached single-outcome chart read."""

    hit: bool
    reason: str
    field_rows: list[Any]
    target_ts: set[datetime]


@dataclass(slots=True)
class MarketRowsCacheReadResult:
    """Result from attempting a cached whole-market chart snapshot read."""

    hit: bool
    reason: str
    rows: list[Any]


# ---------------------------------------------------------------------------
# Pure time, scope & fingerprint helpers
# ---------------------------------------------------------------------------


def ensure_utc(dt: datetime) -> datetime:
    """Normalize a naive or offset datetime to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def dt_to_us(dt: datetime) -> int:
    """Lossless integer UTC epoch microseconds for exact timestamp round-tripping."""
    return (ensure_utc(dt) - _EPOCH_UTC) // timedelta(microseconds=1)


def us_to_dt(us: int) -> datetime:
    """Invert :func:`dt_to_us` back into a timezone-aware UTC ``datetime``."""
    return _EPOCH_UTC + timedelta(microseconds=int(us))


def bin_start_utc(dt: datetime, bin_seconds: int) -> datetime:
    """Snap ``dt`` down to the fixed UTC epoch grid of width ``bin_seconds``."""
    sec = max(1, int(bin_seconds))
    bin_us = sec * 1_000_000
    epoch_us = dt_to_us(dt)
    return us_to_dt((epoch_us // bin_us) * bin_us)


def single_outcome_bucket_seconds(hours: int) -> int:
    """Return the exact bucket width used by single-outcome dense SQL."""
    return max(3600, int((int(hours) * 3600) // _SINGLE_OUTCOME_TARGET_BUCKETS))


def single_outcome_scope_key(outcome_id: int, hours: int) -> str:
    """Canonical ``scope_key`` for a single-outcome history scope."""
    return f"outcome:{int(outcome_id)}:h{int(hours)}"


def market_scope_key(*, hours: int | None = None, full_range: bool = False) -> str:
    """Canonical ``scope_key`` for a whole-market history/timeline scope."""
    if full_range:
        return "market:full"
    return f"market:h{int(hours or 168)}"


def response_scope_key(
    route_kind: str,
    *,
    hours: int | None = None,
    full_range: bool = False,
    top_n: int = 10,
) -> str:
    """Canonical ``scope_key`` (<= 48 chars) for a pre-built chart HTTP response."""
    rk = str(route_kind or "").strip().lower()
    if rk not in {"hist", "reghist", "tl"}:
        raise ValueError(f"Unsupported response route_kind: {route_kind!r}")
    top_val = max(1, min(int(top_n or 10), 50))
    window = "full" if full_range else f"h{int(hours or 168)}"
    return f"resp:{rk}:{window}:t{top_val}"


def resolve_response_scope_key(
    route_kind: str,
    *,
    hours: int | None = None,
    full_range: bool = False,
    top_n: int = 10,
    market: Any | None = None,
    now: datetime | None = None,
) -> str:
    """Map client chart windows (including Web's derived ``all`` hours) onto canonical ``resp:*`` keys."""
    if full_range:
        return response_scope_key(route_kind, full_range=True, top_n=top_n)
    if (
        hours is not None
        and hours > 168
        and hours not in _CANONICAL_FIXED_RESPONSE_HOURS
    ):
        created_at = getattr(market, "created_at", None) if market is not None else None
        if hours >= 8760:
            return response_scope_key(route_kind, full_range=True, top_n=top_n)
        if created_at is not None:
            now_utc = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
            age_hours = (now_utc - ensure_utc(created_at)).total_seconds() / 3600.0
            if age_hours >= 0 and hours >= age_hours:
                return response_scope_key(route_kind, full_range=True, top_n=top_n)
    return response_scope_key(
        route_kind, hours=hours, full_range=False, top_n=top_n
    )


def parse_scope_key(scope_key: str) -> ParsedScope:
    """Parse ``outcome:{oid}:h{hours}``, ``market:*``, or ``resp:*`` scopes."""
    raw = str(scope_key or "").strip()
    if raw == "market:full":
        return ParsedScope(scope_type="market", outcome_id=None, hours=None, full_range=True)
    if raw.startswith("market:h"):
        hours = int(raw[len("market:h") :])
        if hours <= 0:
            raise ValueError(f"Invalid market scope hours in {scope_key!r}")
        return ParsedScope(scope_type="market", outcome_id=None, hours=hours, full_range=False)
    if raw.startswith("outcome:"):
        parts = raw.split(":")
        if len(parts) == 3 and parts[2].startswith("h"):
            oid = int(parts[1])
            hours = int(parts[2][1:])
            if oid > 0 and hours > 0:
                return ParsedScope(
                    scope_type="outcome",
                    outcome_id=oid,
                    hours=hours,
                    full_range=False,
                )
    if raw.startswith("resp:"):
        parts = raw.split(":")
        if (
            len(parts) == 4
            and parts[1] in {"hist", "reghist", "tl"}
            and parts[3].startswith("t")
        ):
            top_val = int(parts[3][1:])
            if top_val <= 0:
                raise ValueError(f"Invalid response top_n in {scope_key!r}")
            if parts[2] == "full":
                return ParsedScope(
                    scope_type="response",
                    outcome_id=None,
                    hours=None,
                    full_range=True,
                    route_kind=parts[1],
                    top_n=top_val,
                )
            if parts[2].startswith("h"):
                hours = int(parts[2][1:])
                if hours <= 0:
                    raise ValueError(f"Invalid response hours in {scope_key!r}")
                return ParsedScope(
                    scope_type="response",
                    outcome_id=None,
                    hours=hours,
                    full_range=False,
                    route_kind=parts[1],
                    top_n=top_val,
                )
    raise ValueError(f"Unsupported futures_chart_cache scope_key: {scope_key!r}")


def compute_market_fingerprint(
    outcome_ids: Sequence[int] | Iterable[int],
    *,
    mutually_exclusive: bool | None,
    source: str | None,
) -> str:
    """Compute SHA-256 over the board structure determining chart scaling/selection."""
    payload = {
        "outcome_ids": sorted({int(oid) for oid in outcome_ids if oid is not None}),
        "mutually_exclusive": mutually_exclusive,
        "source": str(source or ""),
    }
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def market_is_settled_past_grace(
    market: Any,
    watermark_captured_at: datetime | None,
    *,
    now: datetime | None = None,
) -> bool:
    """Return True once settled > 24h ago AND cache scanned through ``settled_at``."""
    settled_at = getattr(market, "settled_at", None)
    if settled_at is None or watermark_captured_at is None:
        return False
    now_utc = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    settled_utc = ensure_utc(settled_at)
    watermark_utc = ensure_utc(watermark_captured_at)
    return (
        settled_utc < (now_utc - timedelta(hours=RESOLVED_STOP_AFTER_HOURS))
        and watermark_utc >= settled_utc
    )


def _opt_float(val: Any) -> float | None:
    if val is None:
        return None
    return float(val)


def _row_to_tuple(row: Any) -> list[Any]:
    valid_until = getattr(row, "valid_until", None)
    am_odds = getattr(row, "american_odds", None)
    return [
        int(getattr(row, "id", 0) or 0),
        int(row.outcome_id),
        str(getattr(row, "bookmaker", "") or ""),
        float(row.probability),
        dt_to_us(row.captured_at),
        int(am_odds) if am_odds is not None else None,
        _opt_float(getattr(row, "yes_bid", None)),
        _opt_float(getattr(row, "yes_ask", None)),
        _opt_float(getattr(row, "last_price", None)),
        dt_to_us(valid_until) if isinstance(valid_until, datetime) else None,
        int(getattr(row, "reading_count", 1) or 1),
    ]


def _tuple_to_point(raw: Sequence[Any]) -> FoldedSnapshotPoint:
    valid_until_us = raw[9] if len(raw) > 9 else None
    reading_count = raw[10] if len(raw) > 10 else 1
    return FoldedSnapshotPoint(
        id=int(raw[0]),
        outcome_id=int(raw[1]),
        bookmaker=str(raw[2] or ""),
        probability=float(raw[3]),
        captured_at=us_to_dt(int(raw[4])),
        american_odds=int(raw[5]) if raw[5] is not None else None,
        yes_bid=_opt_float(raw[6]),
        yes_ask=_opt_float(raw[7]),
        last_price=_opt_float(raw[8]),
        valid_until=us_to_dt(int(valid_until_us)) if valid_until_us is not None else None,
        reading_count=int(reading_count or 1),
    )


def _json_default(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        return float(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def encode_cached_response_bytes(payload: Mapping[str, Any]) -> bytes:
    """Serialize a pre-built futures chart HTTP response into zlib-compressed JSON."""
    if _orjson is not None:
        raw = _orjson.dumps(
            payload,
            default=_json_default,
            option=_orjson.OPT_NON_STR_KEYS,
        )
    else:
        raw = json.dumps(
            payload,
            default=_json_default,
            separators=(",", ":"),
        ).encode("utf-8")
    return zlib.compress(raw, level=6)


def decode_cached_response_bytes(blob: bytes | None) -> bytes:
    """Decompress stored UTF-8 HTTP response JSON bytes without re-parsing."""
    if not blob:
        return b""
    decomp = zlib.decompressobj()
    raw = decomp.decompress(blob, MAX_RESPONSE_RAW_BYTES + 1)
    if len(raw) > MAX_RESPONSE_RAW_BYTES or decomp.unconsumed_tail:
        raise ValueError(
            f"cached response exceeded raw size cap ({MAX_RESPONSE_RAW_BYTES} bytes)"
        )
    if not decomp.eof:
        raise zlib.error("incomplete zlib stream")
    return raw + decomp.flush()


def encode_cached_rows_payload(
    rows: Sequence[Any] | Iterable[Any],
    *,
    dense_mode: bool = False,
    bucket_sec: int = 3600,
    target_timestamps: Iterable[datetime] = (),
    fold_sig: Sequence[int] | None = None,
    global_extremes: Mapping[str, tuple[float, int]] | None = None,
    omit_over_sum_cap: bool = False,
) -> bytes:
    """Serialize deduplicated raw snapshot rows + target timestamps into zlib JSON."""
    by_key: dict[tuple[int, int, str, int], Any] = {}
    for row in rows:
        prob = getattr(row, "probability", None)
        cap = getattr(row, "captured_at", None)
        if prob is None or cap is None:
            continue
        rid = int(getattr(row, "id", 0) or 0)
        oid = int(row.outcome_id)
        bk = str(getattr(row, "bookmaker", "") or "")
        key = (dt_to_us(cap), rid, bk, oid)
        by_key[key] = row

    ordered = [by_key[k] for k in sorted(by_key.keys())]
    encoded_rows = [_row_to_tuple(r) for r in ordered]
    ts_us = sorted({dt_to_us(ts) for ts in target_timestamps})
    doc: dict[str, Any] = {
        "v": CHART_CACHE_SCHEMA_VERSION,
        "dense_mode": bool(dense_mode),
        "bucket_sec": int(bucket_sec),
        "rows": encoded_rows,
        "target_ts_us": ts_us,
    }
    if fold_sig is not None:
        doc["fold_sig"] = [int(v) for v in fold_sig]
    if global_extremes is not None:
        doc["global_ext"] = {
            str(k): [float(val), int(ts_us_val)] for k, (val, ts_us_val) in global_extremes.items()
        }
    if omit_over_sum_cap:
        doc["omit_over_sum_cap"] = True
    raw = (
        _orjson.dumps(doc)
        if _orjson is not None
        else json.dumps(doc, separators=(",", ":")).encode("utf-8")
    )
    return zlib.compress(raw, level=6)


def decode_cached_rows_payload(blob: bytes | None) -> CachedRowsPayload:
    """Deserialize ``rows_zlib`` back into ``FoldedSnapshotPoint`` instances."""
    if not blob:
        return CachedRowsPayload(
            dense_mode=False,
            bucket_sec=3600,
            rows=[],
            target_timestamps=[],
            fold_sig=None,
            global_extremes=None,
        )
    raw_bytes = zlib.decompress(blob)
    doc = _orjson.loads(raw_bytes) if _orjson is not None else json.loads(raw_bytes.decode("utf-8"))
    rows = [_tuple_to_point(raw) for raw in (doc.get("rows") or ())]
    target_ts = [us_to_dt(int(us)) for us in (doc.get("target_ts_us") or ())]
    raw_sig = doc.get("fold_sig")
    fold_sig = tuple(int(v) for v in raw_sig) if raw_sig is not None else None
    raw_ext = doc.get("global_ext")
    global_ext = (
        {str(k): (float(v[0]), int(v[1])) for k, v in raw_ext.items()}
        if isinstance(raw_ext, Mapping)
        else None
    )
    return CachedRowsPayload(
        dense_mode=bool(doc.get("dense_mode")),
        bucket_sec=max(1, int(doc.get("bucket_sec") or 3600)),
        rows=rows,
        target_timestamps=target_ts,
        fold_sig=fold_sig,
        global_extremes=global_ext,
        omit_over_sum_cap=bool(doc.get("omit_over_sum_cap", False)),
    )


def _merge_global_extremes(
    base: Mapping[str, tuple[float, int]] | None,
    incoming: Mapping[str, tuple[float, int]] | None,
) -> dict[str, tuple[float, int]]:
    """Combine slice/prefix/tail global metric winners using exact SQL tie-breaking."""
    merged: dict[str, tuple[float, int]] = dict(base or {})
    for key, (val, ts_us) in (incoming or {}).items():
        cur = merged.get(key)
        fval = float(val)
        its = int(ts_us)
        if cur is None:
            merged[key] = (fval, its)
            continue
        cur_val, cur_ts = cur
        is_min = key.startswith("min_") or key.startswith("sup_min_")
        wins = (fval < cur_val or (fval == cur_val and its < cur_ts)) if is_min else (
            fval > cur_val or (fval == cur_val and its < cur_ts)
        )
        if wins:
            merged[key] = (fval, its)
    return merged


def encode_carry_state(carry_map: Mapping[tuple[int, str], dict[str, Any]]) -> bytes:
    """Compress standing ``(outcome_id, bookmaker)`` state between resumable slices."""
    items = [carry_map[k] for k in sorted(carry_map.keys())]
    doc = {"v": CHART_CACHE_SCHEMA_VERSION, "quotes": items}
    return zlib.compress(
        json.dumps(doc, separators=(",", ":")).encode("utf-8"),
        level=6,
    )


def decode_carry_state(blob: bytes | None) -> dict[tuple[int, str], dict[str, Any]]:
    """Decode ``carry_state_zlib`` into ``{(outcome_id, bookmaker): quote_dict}``."""
    if not blob:
        return {}
    doc = json.loads(zlib.decompress(blob).decode("utf-8"))
    out: dict[tuple[int, str], dict[str, Any]] = {}
    for item in doc.get("quotes") or ():
        key = (int(item["outcome_id"]), str(item.get("bookmaker") or ""))
        out[key] = dict(item)
    return out


def _format_fold_sig(
    sig: Sequence[int] | None, signed_from: datetime | None = None
) -> str | None:
    if sig is None:
        return None
    body = ",".join(str(int(v)) for v in sig)
    return body if signed_from is None else f"{body}@{dt_to_us(signed_from)}"


def _parse_fold_sig(raw: str | None) -> tuple[int, ...] | None:
    if not raw:
        return None
    try:
        parts = [
            int(part.strip()) for part in str(raw).partition("@")[0].split(",") if part.strip() != ""
        ]
    except ValueError:
        return None
    return tuple(parts) if len(parts) == 5 else None


def _signed_range_start(raw: str | None, window_cutoff: datetime | None) -> datetime | None:
    """Where a windowed chart's signature begins: its first build's window, which slides on."""
    start_us = str(raw or "").partition("@")[2]
    if start_us.isdigit():
        return us_to_dt(int(start_us))
    return ensure_utc(window_cutoff) if window_cutoff is not None else None


def _looks_like_zlib_header(header_raw: Any, blob_len: int) -> bool:
    """Validate RFC 1950 zlib header bytes without transferring the full blob."""
    if int(blob_len or 0) < 8 or not header_raw:
        return False
    hdr = bytes(header_raw) if not isinstance(header_raw, str) else header_raw.encode("latin-1", errors="ignore")
    if len(hdr) < 2:
        return False
    cmf, flg = hdr[0], hdr[1]
    return (cmf & 0x0F) == 8 and ((cmf << 8) | flg) % 31 == 0


def _decode_cache_blob_for_read(
    row: FuturesChartCache,
    *,
    market_id: int,
    scope_key: str,
    enqueue_on_miss: bool,
) -> tuple[CachedRowsPayload | None, float]:
    """Decode ``rows_zlib`` safely on a cache hit, falling back cleanly if corrupt."""
    t_dec0 = time.monotonic()
    try:
        payload = decode_cached_rows_payload(row.rows_zlib)
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "futures_chart_cache: corrupt/unreadable rows_zlib market=%s scope=%s (%s); "
            "falling back to live read and scheduling rebuild",
            market_id,
            scope_key,
            exc,
        )
        if enqueue_on_miss:
            enqueue_futures_chart_cache_fill(market_id, scope_key)
        return None, 0.0
    decode_ms = (time.monotonic() - t_dec0) * 1000.0
    return payload, decode_ms


def _point_to_carry_dict(row: Any) -> dict[str, Any]:
    vu = getattr(row, "valid_until", None)
    return {
        "id": int(getattr(row, "id", 0) or 0),
        "outcome_id": int(row.outcome_id),
        "bookmaker": str(getattr(row, "bookmaker", "") or ""),
        "probability": float(row.probability),
        "captured_at_us": dt_to_us(row.captured_at),
        "american_odds": (
            int(row.american_odds) if getattr(row, "american_odds", None) is not None else None
        ),
        "yes_bid": _opt_float(getattr(row, "yes_bid", None)),
        "yes_ask": _opt_float(getattr(row, "yes_ask", None)),
        "last_price": _opt_float(getattr(row, "last_price", None)),
        "valid_until_us": dt_to_us(vu) if isinstance(vu, datetime) else None,
        "reading_count": int(getattr(row, "reading_count", 1) or 1),
    }


def _carry_dict_to_point(item: Mapping[str, Any]) -> FoldedSnapshotPoint:
    vu_us = item.get("valid_until_us")
    return FoldedSnapshotPoint(
        id=int(item["id"]),
        outcome_id=int(item["outcome_id"]),
        bookmaker=str(item.get("bookmaker") or ""),
        probability=float(item["probability"]),
        captured_at=us_to_dt(int(item["captured_at_us"])),
        american_odds=(
            int(item["american_odds"]) if item.get("american_odds") is not None else None
        ),
        yes_bid=_opt_float(item.get("yes_bid")),
        yes_ask=_opt_float(item.get("yes_ask")),
        last_price=_opt_float(item.get("last_price")),
        valid_until=us_to_dt(int(vu_us)) if vu_us is not None else None,
        reading_count=int(item.get("reading_count") or 1),
    )


def _opt_float_eq(a: Any, b: Any, *, tol: float = 1e-9) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= tol


def _opt_int_eq(a: Any, b: Any) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return int(a) == int(b)


def _quotes_match(row: Any, keeper: Any) -> bool:
    """Return True iff every quote field on ``row`` matches ``keeper`` (Condition 2)."""
    return (
        _opt_float_eq(getattr(row, "probability", None), getattr(keeper, "probability", None))
        and _opt_int_eq(getattr(row, "american_odds", None), getattr(keeper, "american_odds", None))
        and _opt_float_eq(getattr(row, "yes_bid", None), getattr(keeper, "yes_bid", None))
        and _opt_float_eq(getattr(row, "yes_ask", None), getattr(keeper, "yes_ask", None))
        and _opt_float_eq(getattr(row, "last_price", None), getattr(keeper, "last_price", None))
    )


def _merge_prefix_and_tail_rows(
    prefix_rows: Sequence[Any],
    live_rows: Sequence[Any],
    straddling_rows: Sequence[Any],
    *,
    dropped_out: list[Any] | None = None,
) -> list[Any]:
    """Merge cached prefix with live tail/straddling, preferring live metadata on same ``id``
    and dropping a cached row only when superseded by an exact-quote live folded keeper.
    """
    by_key: dict[tuple[datetime, int, int, str], Any] = {}
    live_by_id: dict[int, Any] = {}
    keepers_by_stream: dict[tuple[int, str], list[tuple[datetime, datetime, int, Any]]] = {}
    for row in (*live_rows, *straddling_rows):
        rid = int(getattr(row, "id", 0) or 0)
        if rid > 0:
            live_by_id[rid] = row
        cap = ensure_utc(row.captured_at)
        oid = int(row.outcome_id)
        book = str(getattr(row, "bookmaker", "") or "")
        key = (cap, rid, oid, book)
        by_key[key] = row
        if is_folded_confirmed_row(row):
            vu = ensure_utc(row.valid_until)
            keepers_by_stream.setdefault((oid, book), []).append((cap, vu, rid, row))

    for row in prefix_rows:
        rid = int(getattr(row, "id", 0) or 0)
        if rid > 0 and rid in live_by_id:
            # Skip older pre-fold metadata if a newer live row with the same id exists.
            continue
        cap = ensure_utc(row.captured_at)
        oid = int(row.outcome_id)
        book = str(getattr(row, "bookmaker", "") or "")
        stream_keepers = keepers_by_stream.get((oid, book))
        if stream_keepers:
            row_end = ensure_utc(row.valid_until) if is_folded_confirmed_row(row) else cap
            if any(
                (rid == 0 or rid != k_id)
                and k_cap <= cap
                and row_end <= k_vu
                and _quotes_match(row, keeper)
                for k_cap, k_vu, k_id, keeper in stream_keepers
            ):
                if dropped_out is not None:
                    dropped_out.append(row)
                continue
        key = (cap, rid, oid, book)
        if key not in by_key:
            by_key[key] = row

    merged = list(by_key.values())
    merged.sort(key=lambda r: (ensure_utc(r.captured_at), int(getattr(r, "id", 0) or 0)))
    return merged


# ---------------------------------------------------------------------------
# PostgreSQL slice SQL
# ---------------------------------------------------------------------------

_SLICE_MARKET_ROWS_SQL = text(
    """
    SELECT
        id,
        outcome_id,
        bookmaker,
        probability::float8 AS probability,
        captured_at,
        american_odds,
        yes_bid::float8 AS yes_bid,
        yes_ask::float8 AS yes_ask,
        last_price::float8 AS last_price,
        valid_until,
        COALESCE(reading_count, 1) AS reading_count
    FROM futures_odds_snapshots
    WHERE outcome_id = ANY(:all_oids)
      AND captured_at >= :slice_start
      AND captured_at < :slice_end
      AND probability IS NOT NULL
    ORDER BY captured_at ASC, id ASC
    LIMIT :row_limit
    """
)

# Single-pass seeded dense slice selector for exclusive multi-outcome scopes.
# Returns kept bucket rows (is_carry_update=FALSE) AND end-of-slice carry rows
# (is_carry_update=TRUE) in one statement bounded by SET LOCAL statement_timeout.
_SEEDED_DENSE_SLICE_SQL_TEMPLATE = """
    WITH seed_rows AS (
        SELECT
            0::bigint AS id,
            s.outcome_id,
            s.bookmaker,
            '-infinity'::timestamptz AS captured_at,
            s.probability,
            NULL::float8 AS yes_bid,
            NULL::float8 AS yes_ask,
            NULL::float8 AS last_price,
            NULL::timestamptz AS valid_until,
            1::integer AS reading_count,
            TRUE AS is_seed
        FROM unnest(
            CAST(:seed_oids AS integer[]),
            CAST(:seed_books AS text[]),
            CAST(:seed_probs AS float8[])
        ) AS s(outcome_id, bookmaker, probability)
    ),
    slice_rows AS MATERIALIZED (
        SELECT
            id,
            outcome_id,
            bookmaker,
            captured_at,
            probability::float8 AS probability,
            american_odds,
            yes_bid::float8 AS yes_bid,
            yes_ask::float8 AS yes_ask,
            last_price::float8 AS last_price,
            valid_until,
            COALESCE(reading_count, 1) AS reading_count,
            FALSE AS is_seed
        FROM futures_odds_snapshots
        WHERE outcome_id = ANY(:all_oids)
          AND captured_at >= :slice_start
          AND captured_at < :slice_end
          AND probability IS NOT NULL
    ),
    combined_for_field AS (
        SELECT outcome_id, bookmaker, captured_at, probability, yes_bid, reading_count, id, is_seed FROM seed_rows
        UNION ALL
        SELECT outcome_id, bookmaker, captured_at, probability, yes_bid, reading_count, id, is_seed FROM slice_rows
    ),
    lagged AS (
        SELECT
            outcome_id,
            COALESCE(bookmaker, '') AS book,
            captured_at,
            probability,
            yes_bid,
            is_seed,
            LAG(probability) OVER (
                PARTITION BY outcome_id, COALESCE(bookmaker, '')
                ORDER BY captured_at ASC, id ASC
            ) AS prev_p,
            LAG(probability, 2) OVER (
                PARTITION BY outcome_id, COALESCE(bookmaker, '')
                ORDER BY captured_at ASC, id ASC
            ) AS prev2_p,
            LAG(reading_count) OVER (
                PARTITION BY outcome_id, COALESCE(bookmaker, '')
                ORDER BY captured_at ASC, id ASC
            ) AS prev_rc,
            LEAD(probability) OVER (
                PARTITION BY outcome_id, COALESCE(bookmaker, '')
                ORDER BY captured_at ASC, id ASC
            ) AS next_p
        FROM combined_for_field
    ),
    running_field AS (
        SELECT
            outcome_id,
            captured_at,
            probability,
            yes_bid,
            prev_p,
            prev2_p,
            prev_rc,
            next_p,
            is_seed,
            sum(probability - COALESCE(prev_p, 0.0)) OVER (
                PARTITION BY book
                ORDER BY captured_at ASC
            ) AS field_sum,
            sum(CASE WHEN prev_p IS NULL THEN 1 ELSE 0 END) OVER (
                PARTITION BY book
                ORDER BY captured_at ASC
            ) AS seen_outcomes
        FROM lagged
    ),
    target_with_field AS (
        SELECT
            captured_at,
            probability,
            yes_bid,
            prev_p,
            prev2_p,
            prev_rc,
            next_p,
            field_sum,
            probability / NULLIF(field_sum, 0.0) AS ratio,
            CASE/*OMIT_OVER_SUM_CAP*/
                WHEN field_sum > 0.0
                 AND field_sum <= 1.6
                 AND seen_outcomes >= :n_outcomes
                THEN probability / field_sum
                ELSE probability
            END AS est_printed
        FROM running_field
        WHERE outcome_id = :target_oid
          AND NOT is_seed
    ),
    per_instant AS MATERIALIZED (
        SELECT
            captured_at,
            floor(extract(epoch FROM captured_at) / :bucket_sec)::bigint AS bucket,
            max(probability) AS max_p,
            min(probability) AS min_p,
            max(probability) FILTER (WHERE yes_bid IS NULL OR yes_bid > 0) AS sup_max_p,
            min(probability) FILTER (WHERE yes_bid IS NULL OR yes_bid > 0) AS sup_min_p,
            round(avg(ratio)::numeric, 9)::float8 AS avg_ratio,
            round(avg(est_printed)::numeric, 9)::float8 AS avg_est_printed,
            round((avg(est_printed) FILTER (WHERE yes_bid IS NULL OR yes_bid > 0))::numeric, 9)::float8 AS sup_avg_est_printed,
            round(max(field_sum)::numeric, 9)::float8 AS max_field_sum,
            round(min(field_sum)::numeric, 9)::float8 AS min_field_sum
        FROM target_with_field
        GROUP BY captured_at
    ),
    bucket_kept_ts AS MATERIALIZED (
        SELECT ts FROM (
            SELECT unnest(ARRAY[
                min(captured_at),
                max(captured_at),
                (array_agg(captured_at ORDER BY avg_est_printed DESC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY avg_est_printed ASC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY sup_avg_est_printed DESC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY sup_avg_est_printed ASC NULLS LAST, captured_at ASC))[1]
            ]) AS ts
            FROM per_instant
            GROUP BY bucket
            UNION
            SELECT captured_at AS ts
            FROM target_with_field
            WHERE (
                    next_p IS NOT NULL
                AND next_p = probability
                AND (prev_p IS NULL OR prev_p <> probability)
            )
               OR (
                    prev_p IS NOT NULL
                AND prev2_p IS NOT NULL
                AND prev_p = prev2_p
                AND probability <> prev_p
            )
               OR (
                    COALESCE(prev_rc, 1) > 1
                AND prev_p IS NOT NULL
                AND probability <> prev_p
            )
            UNION
            SELECT generate_series(
                r.captured_at,
                LEAST(r.valid_until, :upper_bound),
                make_interval(
                    secs => GREATEST(
                        LEAST(:bucket_sec, 14400)::double precision,
                        (EXTRACT(EPOCH FROM (r.valid_until - r.captured_at))
                            / GREATEST(1, r.reading_count - 1))::double precision
                    )
                )
            ) AS ts
            FROM slice_rows r
            WHERE r.outcome_id = :target_oid
              AND r.reading_count > 1
              AND r.valid_until IS NOT NULL
              AND r.valid_until > r.captured_at
            UNION
            SELECT LEAST(r.valid_until, :upper_bound) AS ts
            FROM slice_rows r
            WHERE r.outcome_id = :target_oid
              AND r.reading_count > 1
              AND r.valid_until IS NOT NULL
              AND r.valid_until > r.captured_at
            UNION
            SELECT max(
                GREATEST(
                    captured_at,
                    CASE
                        WHEN reading_count > 1 AND valid_until IS NOT NULL
                        THEN LEAST(valid_until, :upper_bound)
                        ELSE captured_at
                    END
                )
            ) AS ts
            FROM slice_rows
            WHERE EXISTS (SELECT 1 FROM per_instant)
        ) u
        WHERE ts IS NOT NULL
    ),
    global_winners AS MATERIALIZED (
        SELECT metric_key, metric_val, ts FROM (
            SELECT 'max_p'::text AS metric_key, max(max_p)::float8 AS metric_val, (array_agg(captured_at ORDER BY max_p DESC NULLS LAST, captured_at ASC))[1] AS ts FROM per_instant
            UNION ALL
            SELECT 'min_p'::text, min(min_p)::float8, (array_agg(captured_at ORDER BY min_p ASC NULLS LAST, captured_at ASC))[1] FROM per_instant
            UNION ALL
            SELECT 'sup_max_p'::text, max(sup_max_p)::float8, (array_agg(captured_at ORDER BY sup_max_p DESC NULLS LAST, captured_at ASC))[1] FROM per_instant
            UNION ALL
            SELECT 'sup_min_p'::text, min(sup_min_p)::float8, (array_agg(captured_at ORDER BY sup_min_p ASC NULLS LAST, captured_at ASC))[1] FROM per_instant
            UNION ALL
            SELECT 'max_ratio'::text, max(avg_ratio)::float8, (array_agg(captured_at ORDER BY avg_ratio DESC NULLS LAST, captured_at ASC))[1] FROM per_instant
            UNION ALL
            SELECT 'min_ratio'::text, min(avg_ratio)::float8, (array_agg(captured_at ORDER BY avg_ratio ASC NULLS LAST, captured_at ASC))[1] FROM per_instant
            UNION ALL
            SELECT 'max_fs'::text, max(max_field_sum)::float8, (array_agg(captured_at ORDER BY max_field_sum DESC NULLS LAST, captured_at ASC))[1] FROM per_instant
            UNION ALL
            SELECT 'min_fs'::text, min(min_field_sum)::float8, (array_agg(captured_at ORDER BY min_field_sum ASC NULLS LAST, captured_at ASC))[1] FROM per_instant
        ) g
        WHERE ts IS NOT NULL AND metric_val IS NOT NULL
    ),
    kept_ts AS MATERIALIZED (
        SELECT ts FROM bucket_kept_ts
        UNION
        SELECT ts FROM global_winners
    ),
    thresholds AS MATERIALIZED (
        SELECT
            array_agg(ts + interval '1 microsecond' ORDER BY ts ASC) AS arr,
            array_agg(ts ORDER BY ts ASC) AS ts_arr,
            (SELECT array_agg(ts ORDER BY ts ASC) FROM bucket_kept_ts) AS bucket_ts_arr,
            max(ts) AS max_ts
        FROM kept_ts
    ),
    dense_rows AS (
        SELECT DISTINCT ON (r.outcome_id, width_bucket(r.captured_at, th.arr), r.bookmaker)
            r.id,
            r.outcome_id,
            r.bookmaker,
            r.probability,
            r.captured_at,
            r.american_odds,
            r.yes_bid,
            r.yes_ask,
            r.last_price,
            (r.captured_at = ANY(COALESCE(th.bucket_ts_arr, ARRAY[]::timestamptz[]))) AS is_target_ts,
            r.valid_until,
            r.reading_count,
            0::integer AS row_kind
        FROM slice_rows r
        CROSS JOIN thresholds th
        WHERE th.max_ts IS NOT NULL
          AND r.captured_at <= th.max_ts
        ORDER BY
            r.outcome_id,
            width_bucket(r.captured_at, th.arr),
            r.bookmaker,
            r.captured_at DESC,
            r.id DESC
    ),
    latest_carry AS (
        SELECT DISTINCT ON (r.outcome_id, COALESCE(r.bookmaker, ''))
            r.id,
            r.outcome_id,
            r.bookmaker,
            r.probability,
            r.captured_at,
            r.american_odds,
            r.yes_bid,
            r.yes_ask,
            r.last_price,
            FALSE AS is_target_ts,
            r.valid_until,
            r.reading_count,
            1::integer AS row_kind
        FROM slice_rows r
        ORDER BY
            r.outcome_id,
            COALESCE(r.bookmaker, ''),
            r.captured_at DESC,
            r.id DESC
    )
    SELECT * FROM dense_rows
    UNION ALL
    SELECT * FROM latest_carry
    UNION ALL
    SELECT
        -1::bigint AS id,
        0::integer AS outcome_id,
        g.metric_key AS bookmaker,
        g.metric_val AS probability,
        g.ts AS captured_at,
        NULL::integer AS american_odds,
        NULL::float8 AS yes_bid,
        NULL::float8 AS yes_ask,
        NULL::float8 AS last_price,
        FALSE AS is_target_ts,
        NULL::timestamptz AS valid_until,
        1::integer AS reading_count,
        2::integer AS row_kind
    FROM global_winners g
    """


def _build_seeded_dense_slice_sql(*, omit_over_sum_cap: bool):
    """Build seeded single-outcome dense slice SQL, optionally omitting >160% instants."""
    omit_branch = (
        "\n                WHEN field_sum > 1.6\n                 AND seen_outcomes >= :n_outcomes\n                THEN NULL"
        if omit_over_sum_cap
        else ""
    )
    return text(_SEEDED_DENSE_SLICE_SQL_TEMPLATE.replace("/*OMIT_OVER_SUM_CAP*/", omit_branch))


_SEEDED_DENSE_SLICE_SQL = _build_seeded_dense_slice_sql(omit_over_sum_cap=False)
_SEEDED_DENSE_SLICE_OMIT_OVER_CAP_SQL = _build_seeded_dense_slice_sql(omit_over_sum_cap=True)

_CACHE_NON_EXCLUSIVE_TARGET_DENSE_SQL = text(
    """
    WITH raw_rows AS MATERIALIZED (
        SELECT
            id,
            outcome_id,
            bookmaker,
            captured_at,
            probability::float8 AS probability,
            american_odds,
            yes_bid::float8 AS yes_bid,
            yes_ask::float8 AS yes_ask,
            last_price::float8 AS last_price,
            valid_until,
            COALESCE(reading_count, 1) AS reading_count
        FROM futures_odds_snapshots
        WHERE outcome_id = :target_oid
          AND captured_at >= :cutoff
          AND captured_at <= :upper_bound
          AND probability IS NOT NULL
    ),
    lagged AS (
        SELECT
            captured_at,
            probability,
            yes_bid,
            LAG(probability) OVER (
                PARTITION BY outcome_id, COALESCE(bookmaker, '')
                ORDER BY captured_at ASC, id ASC
            ) AS prev_p,
            LAG(probability, 2) OVER (
                PARTITION BY outcome_id, COALESCE(bookmaker, '')
                ORDER BY captured_at ASC, id ASC
            ) AS prev2_p,
            LAG(reading_count) OVER (
                PARTITION BY outcome_id, COALESCE(bookmaker, '')
                ORDER BY captured_at ASC, id ASC
            ) AS prev_rc,
            LEAD(probability) OVER (
                PARTITION BY outcome_id, COALESCE(bookmaker, '')
                ORDER BY captured_at ASC, id ASC
            ) AS next_p
        FROM raw_rows
    ),
    per_instant AS MATERIALIZED (
        SELECT
            captured_at,
            floor(extract(epoch FROM captured_at) / :bucket_sec)::bigint AS bucket,
            avg(probability) AS avg_p,
            avg(probability) FILTER (WHERE yes_bid IS NULL OR yes_bid > 0) AS sup_avg_p,
            max(probability) AS max_p,
            min(probability) AS min_p,
            max(probability) FILTER (WHERE yes_bid IS NULL OR yes_bid > 0) AS sup_max_p,
            min(probability) FILTER (WHERE yes_bid IS NULL OR yes_bid > 0) AS sup_min_p
        FROM lagged
        GROUP BY captured_at
    ),
    kept_ts AS MATERIALIZED (
        SELECT ts FROM (
            SELECT unnest(ARRAY[
                min(captured_at),
                max(captured_at),
                (array_agg(captured_at ORDER BY avg_p DESC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY avg_p ASC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY sup_avg_p DESC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY sup_avg_p ASC NULLS LAST, captured_at ASC))[1]
            ]) AS ts
            FROM per_instant
            GROUP BY bucket
            UNION
            SELECT unnest(ARRAY[
                (array_agg(captured_at ORDER BY max_p DESC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY min_p ASC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY sup_max_p DESC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY sup_min_p ASC NULLS LAST, captured_at ASC))[1]
            ]) AS ts
            FROM per_instant
            UNION
            SELECT captured_at AS ts
            FROM lagged
            WHERE (
                    next_p IS NOT NULL
                AND next_p = probability
                AND (prev_p IS NULL OR prev_p <> probability)
            )
               OR (
                    prev_p IS NOT NULL
                AND prev2_p IS NOT NULL
                AND prev_p = prev2_p
                AND probability <> prev_p
            )
               OR (
                    COALESCE(prev_rc, 1) > 1
                AND prev_p IS NOT NULL
                AND probability <> prev_p
            )
        ) u
        WHERE ts IS NOT NULL
    )
    SELECT
        r.id,
        r.outcome_id,
        r.bookmaker,
        r.probability,
        r.captured_at,
        r.american_odds,
        r.yes_bid,
        r.yes_ask,
        r.last_price,
        TRUE AS is_target_ts,
        r.valid_until,
        r.reading_count
    FROM raw_rows r
    WHERE r.captured_at = ANY(SELECT ts FROM kept_ts)
       OR (r.reading_count > 1 AND r.valid_until IS NOT NULL AND r.valid_until > r.captured_at)
    ORDER BY r.captured_at ASC, r.id ASC
    """
)


# ---------------------------------------------------------------------------
# Dirty invalidation + Redis-deduped enqueue + PostgreSQL timeout detection
# ---------------------------------------------------------------------------


def is_statement_timeout(exc: BaseException) -> bool:
    """Return True if ``exc`` (or its chain) represents a PG query timeout (57014)."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        sqlstate = getattr(cur, "sqlstate", None) or getattr(cur, "pgcode", None)
        if sqlstate == "57014":
            return True
        msg = str(cur).lower()
        if "statement timeout" in msg or "querycanceled" in msg or "57014" in msg:
            return True
        cur = cur.__cause__ or cur.__context__
    return False


async def mark_futures_chart_cache_dirty(
    db: AsyncSession,
    outcome_ids: Sequence[int] | Iterable[int] = (),
    *,
    earliest_ts: datetime | None = None,
    market_ids: Sequence[int] | Iterable[int] | None = None,
) -> int:
    """Mark existing cached chart scopes dirty after a historical write or delete.

    Called inside the writer's transaction on past-timestamp backfills, repairs,
    and orphan deletes. Touches only ``futures_chart_cache`` rows belonging to
    affected ``market_id`` values (rewinding ``fill_cursor_at`` when
    ``earliest_ts`` is known so resumable rebuilds only re-read from the
    earliest touched timestamp). Safely returns 0 on mock sessions or minimal
    schemas lacking ``futures_chart_cache``.
    """
    oids = sorted({int(oid) for oid in (outcome_ids or ()) if oid is not None})
    mids: set[int] = {int(mid) for mid in (market_ids or ()) if mid is not None}

    if not isinstance(db, AsyncSession) and not hasattr(db, "get_bind"):
        return 0

    if oids:
        res = await db.execute(
            select(FuturesOutcome.market_id).where(FuturesOutcome.id.in_(oids)).distinct()
        )
        rows = res.all() if hasattr(res, "all") else (res.fetchall() if hasattr(res, "fetchall") else ())
        mids.update(int(row[0]) for row in rows if row and row[0] is not None)

    if not mids:
        return 0

    clean_mids = sorted(mids)
    # Probe lightweight columns first inside an optional savepoint so
    # pre-migration deploys, minimal schemas, and up-to-date live polls avoid
    # loading rows_zlib / carry_state_zlib unless a rewind is actually needed.
    pre_stmt = select(
        FuturesChartCache.market_id,
        FuturesChartCache.scope_key,
        FuturesChartCache.dirty,
        FuturesChartCache.fill_status,
        FuturesChartCache.tail_from,
    ).where(FuturesChartCache.market_id.in_(clean_mids))
    try:
        if hasattr(db, "begin_nested"):
            async with db.begin_nested():
                res_existing = await db.execute(pre_stmt)
        else:
            res_existing = await db.execute(pre_stmt)
    except Exception as exc:  # noqa: BLE001
        logger.debug("futures_chart_cache dirty mark skipped (%s)", exc)
        return 0

    pre_rows = res_existing.all() if hasattr(res_existing, "all") else (
        res_existing.fetchall() if hasattr(res_existing, "fetchall") else ()
    )
    if not pre_rows:
        return 0

    earliest_utc = ensure_utc(earliest_ts) if earliest_ts is not None else None
    affected_keys: list[tuple[int, str]] = []
    for mid_val, skey_val, is_dirty, fill_status_val, tail_from_val in pre_rows:
        # If the historical write landed strictly at/after tail_from on an already-ready
        # clean row, live tail reads already cover it — unless tail_from is None.
        if (
            earliest_utc is not None
            and not is_dirty
            and fill_status_val == "ready"
            and tail_from_val is not None
            and earliest_utc >= ensure_utc(tail_from_val)
        ):
            continue
        affected_keys.append((int(mid_val), str(skey_val)))

    if not affected_keys:
        return 0
    affected_keys.sort()

    if earliest_utc is None:
        from sqlalchemy import tuple_

        updated_count = 0
        reset_status = case(
            (FuturesChartCache.fill_status == "failed", "pending"),
            else_=FuturesChartCache.fill_status,
        )
        for start in range(0, len(affected_keys), 200):
            batch = affected_keys[start : start + 200]
            upd_res = await db.execute(
                update(FuturesChartCache)
                .where(tuple_(FuturesChartCache.market_id, FuturesChartCache.scope_key).in_(batch))
                .values(
                    dirty=True,
                    fill_fail_streak=0,
                    last_fill_error=None,
                    fill_status=reset_status,
                    fill_cursor_at=None,
                    watermark_captured_at=None,
                    tail_from=None,
                    carry_state_zlib=None,
                    row_count=0,
                    rows_zlib=b"",
                    fold_sig_text=None,
                    row_version=FuturesChartCache.row_version + 1,
                )
            )
            updated_count += int(upd_res.rowcount or 0)
        return updated_count

    updated_count = 0
    is_pg = session_is_postgres(db)
    for mid, skey in affected_keys:
        row_stmt = select(FuturesChartCache).where(
            FuturesChartCache.market_id == mid,
            FuturesChartCache.scope_key == skey,
        )
        if is_pg:
            row_stmt = row_stmt.with_for_update()
        row = (await db.execute(row_stmt)).scalar_one_or_none()
        if row is None:
            continue
        if (
            not row.dirty
            and row.fill_status == "ready"
            and row.tail_from is not None
            and earliest_utc >= ensure_utc(row.tail_from)
        ):
            continue

        row.dirty = True
        row.fill_fail_streak = 0
        row.last_fill_error = None
        row.fold_sig_text = None
        row.row_version = int(getattr(row, "row_version", 0) or 0) + 1
        if row.fill_status == "failed":
            row.fill_status = "pending"

        parsed = parse_scope_key(row.scope_key)
        align_sec = (
            single_outcome_bucket_seconds(parsed.hours or 168)
            if parsed.scope_type == "outcome"
            else 3600
        )
        rewind_ts = bin_start_utc(earliest_utc, align_sec)
        if row.fill_cursor_at is None or rewind_ts < ensure_utc(row.fill_cursor_at):
            row.fill_cursor_at = rewind_ts
        # Prune already-cached prefix rows >= rewind_ts so resumed slices replace cleanly.
        if row.rows_zlib:
            try:
                payload = decode_cached_rows_payload(row.rows_zlib)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "futures_chart_cache: unreadable blob while marking dirty market=%s scope=%s (%s); resetting scope",
                    mid,
                    skey,
                    exc,
                )
                row.rows_zlib = b""
                row.row_count = 0
                row.fill_cursor_at = None
                row.carry_state_zlib = None
                row.watermark_captured_at = None
                row.tail_from = None
                updated_count += 1
                continue
            kept_rows = [
                r for r in payload.rows if ensure_utc(r.captured_at) < rewind_ts
            ]
            kept_ts = [
                ts for ts in payload.target_timestamps if ensure_utc(ts) < rewind_ts
            ]
            kept_ext = None
            if payload.global_extremes and all(
                v[1] < dt_to_us(rewind_ts) for v in payload.global_extremes.values()
            ):
                kept_ext = payload.global_extremes
            new_blob = encode_cached_rows_payload(
                kept_rows,
                dense_mode=payload.dense_mode,
                bucket_sec=payload.bucket_sec,
                target_timestamps=kept_ts,
                global_extremes=kept_ext,
                omit_over_sum_cap=payload.omit_over_sum_cap,
            )
            row.rows_zlib = new_blob
            row.row_count = len(kept_rows)
            row.carry_state_zlib = None
            row.watermark_captured_at = rewind_ts
            row.tail_from = rewind_ts
        updated_count += 1

    return updated_count


def enqueue_futures_chart_cache_fill(market_id: int, scope_key: str) -> bool:
    """Enqueue one Redis-deduped background fill for ``(market_id, scope_key)``."""
    if not is_chart_cache_enabled():
        return False
    lock_key = _FILL_LOCK_KEY_FMT.format(market_id=int(market_id), scope_key=str(scope_key))
    try:
        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client(socket_timeout=0.25, socket_connect_timeout=0.25, fast_fail=True)
        acquired = rc.set(lock_key, "1", ex=ENQUEUE_LOCK_TTL_SECONDS, nx=True)
        if not acquired:
            return False
    except Exception as exc:  # noqa: BLE001 — HTTP/route read must never fail on Redis
        logger.debug("futures_chart_cache: redis lock unavailable for %s/%s: %s", market_id, scope_key, exc)
        return False

    try:
        from app.tasks import fill_futures_chart_cache_scope

        fill_futures_chart_cache_scope.delay(int(market_id), str(scope_key))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "futures_chart_cache: failed to enqueue fill for market=%s scope=%s: %s",
            market_id,
            scope_key,
            exc,
        )
        return False


def _release_fill_lock(market_id: int, scope_key: str) -> None:
    lock_key = _FILL_LOCK_KEY_FMT.format(market_id=int(market_id), scope_key=str(scope_key))
    try:
        from app.tasks.redis_state import get_redis_client

        get_redis_client(socket_timeout=2.0, socket_connect_timeout=2.0).delete(lock_key)
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# Reader API (used by GET /api/futures/{id}/history & /probability-timeline)
# ---------------------------------------------------------------------------


def _cache_row_is_usable(
    row: FuturesChartCache | None,
    *,
    fingerprint: str,
    market: Any,
    request_cutoff: datetime | None,
    now_utc: datetime,
) -> tuple[bool, str]:
    if row is None:
        return False, "miss"
    if row.schema_version != CHART_CACHE_SCHEMA_VERSION:
        return False, "schema_mismatch"
    if row.market_fingerprint != fingerprint:
        return False, "fingerprint_mismatch"
    if row.dirty:
        return False, "dirty"
    if row.fill_status != "ready":
        return False, f"status:{row.fill_status}"
    if row.tail_from is None or row.watermark_captured_at is None:
        return False, "missing_watermark"
    if (
        not market_is_settled_past_grace(market, row.watermark_captured_at, now=now_utc)
        and (now_utc - ensure_utc(row.watermark_captured_at)) > timedelta(hours=STALE_BYPASS_HOURS)
    ):
        return False, "stale"
    if request_cutoff is not None and row.window_cutoff is not None:
        if ensure_utc(row.window_cutoff) > ensure_utc(request_cutoff):
            return False, "window_cutoff_narrower"
    return True, "hit"


def record_chart_cache_read(market_id: int, scope_key: str, now_utc: datetime) -> bool:
    """Record a throttled reader touch in Redis without writing on GET DB sessions."""
    throttle_key = _READ_TOUCH_THROTTLE_FMT.format(
        market_id=int(market_id), scope_key=str(scope_key)
    )
    try:
        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client(socket_timeout=0.25, socket_connect_timeout=0.25, fast_fail=True)
        ttl_s = max(60, int(READER_LAST_READ_TOUCH_MIN_AGE.total_seconds()))
        if not rc.set(throttle_key, "1", ex=ttl_s, nx=True):
            return False
        rc.hset(
            _LAST_READ_HASH_REDIS_KEY,
            f"{int(market_id)}|{scope_key}",
            str(dt_to_us(now_utc)),
        )
        return True
    except Exception:  # noqa: BLE001 — GET reads never fail on Redis
        return False


async def flush_recorded_chart_cache_reads(db: AsyncSession) -> int:
    """Persist throttled Redis reader timestamps into ``futures_chart_cache.last_read_at``."""
    try:
        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client(socket_timeout=2.0, socket_connect_timeout=2.0)
        raw_map = rc.hgetall(_LAST_READ_HASH_REDIS_KEY)
        if not raw_map:
            return 0
    except Exception:  # noqa: BLE001
        return 0

    updates: list[tuple[int, str, datetime]] = []
    processed_fields: list[Any] = []
    for raw_k, raw_v in raw_map.items():
        field_str = raw_k.decode() if isinstance(raw_k, bytes) else str(raw_k)
        val_str = raw_v.decode() if isinstance(raw_v, bytes) else str(raw_v)
        processed_fields.append(raw_k)
        if "|" not in field_str:
            continue
        mid_s, skey = field_str.split("|", 1)
        try:
            updates.append((int(mid_s), skey, us_to_dt(int(val_str))))
        except (ValueError, TypeError):
            continue

    applied = 0
    if updates:
        for mid, skey, ts in updates:
            res = await db.execute(
                update(FuturesChartCache)
                .where(
                    FuturesChartCache.market_id == mid,
                    FuturesChartCache.scope_key == skey,
                    FuturesChartCache.last_read_at < ts,
                )
                .values(last_read_at=ts)
            )
            applied += int(res.rowcount or 0)
        await db.commit()

    if processed_fields:
        try:
            rc.hdel(_LAST_READ_HASH_REDIS_KEY, *processed_fields)
        except Exception:  # noqa: BLE001
            pass
    return applied


async def _touch_last_read(db: AsyncSession, row: FuturesChartCache, now_utc: datetime) -> None:
    _ = db
    record_chart_cache_read(row.market_id, row.scope_key, now_utc)


def _point_from_dense_sql_tuple(raw: Sequence[Any]) -> tuple[FoldedSnapshotPoint, bool, int]:
    point = FoldedSnapshotPoint(
        id=int(raw[0]),
        outcome_id=int(raw[1]),
        bookmaker=str(raw[2] or ""),
        probability=float(raw[3]),
        captured_at=ensure_utc(raw[4]),
        american_odds=int(raw[5]) if raw[5] is not None else None,
        yes_bid=_opt_float(raw[6]),
        yes_ask=_opt_float(raw[7]),
        last_price=_opt_float(raw[8]),
        valid_until=ensure_utc(raw[10]) if raw[10] is not None else None,
        reading_count=int(raw[11] or 1),
    )
    return point, bool(raw[9]), int(raw[12])


def _point_from_market_slice_tuple(raw: Sequence[Any]) -> FoldedSnapshotPoint:
    return FoldedSnapshotPoint(
        id=int(raw[0]),
        outcome_id=int(raw[1]),
        bookmaker=str(raw[2] or ""),
        probability=float(raw[3]),
        captured_at=ensure_utc(raw[4]),
        american_odds=int(raw[5]) if raw[5] is not None else None,
        yes_bid=_opt_float(raw[6]),
        yes_ask=_opt_float(raw[7]),
        last_price=_opt_float(raw[8]),
        valid_until=ensure_utc(raw[9]) if raw[9] is not None else None,
        reading_count=int(raw[10] or 1),
    )


def _point_from_non_excl_dense_tuple(raw: Sequence[Any]) -> tuple[FoldedSnapshotPoint, bool]:
    point = FoldedSnapshotPoint(
        id=int(raw[0]),
        outcome_id=int(raw[1]),
        bookmaker=str(raw[2] or ""),
        probability=float(raw[3]),
        captured_at=ensure_utc(raw[4]),
        american_odds=int(raw[5]) if raw[5] is not None else None,
        yes_bid=_opt_float(raw[6]),
        yes_ask=_opt_float(raw[7]),
        last_price=_opt_float(raw[8]),
        valid_until=ensure_utc(raw[10]) if raw[10] is not None else None,
        reading_count=int(raw[11] or 1),
    )
    return point, bool(raw[9])


async def _fetch_cache_straddling_rows(
    db: AsyncSession,
    outcome_ids: Sequence[int],
    *,
    cutoff_utc: datetime | None,
    effective_tail: datetime,
    live_rows: Sequence[Any],
) -> list[FoldedSnapshotPoint]:
    """Fetch folded keepers straddling ``effective_tail`` and (when earlier) ``cutoff_utc``."""
    if not outcome_ids or not session_is_postgres(db):
        return []
    rows = await run_budgeted_db_call(
        db, lambda: fetch_straddling_folded_rows(db, outcome_ids, effective_tail, live_rows)
    )
    if cutoff_utc is not None and cutoff_utc < effective_tail:
        left_rows = await run_budgeted_db_call(
            db, lambda: fetch_straddling_folded_rows(db, outcome_ids, cutoff_utc, live_rows)
        )
        if left_rows:
            seen_ids = {int(getattr(r, "id", 0) or 0) for r in rows}
            rows = list(rows) + [
                r for r in left_rows if int(getattr(r, "id", 0) or 0) not in seen_ids
            ]
    return rows


async def _resolve_market_omit_over_sum_cap(
    db: AsyncSession,
    market: Any,
) -> bool:
    """Resolve #14043 board scaling / over-160% cap omission policy without importing routes."""
    if getattr(market, "mutually_exclusive", True) is False:
        return False
    raw_outcomes: list[Any] = []
    market_dict = getattr(market, "__dict__", None)
    if isinstance(market_dict, dict) and "_sa_instance_state" in market_dict:
        if "outcomes" in market_dict and market_dict["outcomes"]:
            raw_outcomes = list(market_dict["outcomes"])
    else:
        raw_outcomes = list(getattr(market, "outcomes", None) or ())
    if not raw_outcomes and getattr(market, "id", None) is not None:
        res = await db.execute(
            select(FuturesOutcome).where(FuturesOutcome.market_id == market.id)
        )
        raw_outcomes = list(res.scalars().all())
    if not raw_outcomes:
        return False
    outcomes = drop_duplicate_legs(raw_outcomes, lambda o: getattr(o, "external_id", None))
    if not outcomes:
        return False
    withheld_ids = await withheld_price_outcome_ids(db, market)
    if dated_trade_points(withheld_ids):
        return False  # A complete edition of venue quotes cannot rescale a trade.
    stale_ids: set[int] = set()
    if getattr(market, "status", None) == "open":
        stale_ids = {
            int(oid)
            for oid in stale_observation_keys(
                (getattr(o, "id", None), getattr(o, "last_updated", None)) for o in outcomes
            )
            if oid is not None
        }
        withheld_ids = withheld_ids | stale_ids
    no_bid_ids = fresh_kalshi_no_bid_outcome_ids(
        market,
        outcomes,
        stale_outcome_ids=stale_ids,
    )
    return bool(
        board_uses_scaled_display(
            market,
            outcomes,
            withheld_ids=withheld_ids,
            stale_outcome_ids=stale_ids,
            no_bid_ids=no_bid_ids,
        )
    )


def _seeded_sql_params_from_carry(carry_map: Mapping[tuple[int, str], dict[str, Any]]) -> dict[str, Any]:
    seed_oids: list[int] = []
    seed_books: list[str] = []
    seed_probs: list[float] = []
    for key in sorted(carry_map.keys()):
        item = carry_map[key]
        seed_oids.append(int(item["outcome_id"]))
        seed_books.append(str(item.get("bookmaker") or ""))
        seed_probs.append(float(item["probability"]))
    return {
        "seed_oids": seed_oids,
        "seed_books": seed_books,
        "seed_probs": seed_probs,
    }


async def read_cached_single_outcome_history(
    db: AsyncSession,
    *,
    market: Any,
    target_outcome_id: int,
    all_outcome_ids: Sequence[int],
    cutoff: datetime,
    hours: int,
    enqueue_on_miss: bool = True,
    omit_over_sum_cap: bool | None = None,
) -> SingleOutcomeCacheReadResult:
    """Try reading cached prefix + live tail for a long single-outcome scope."""
    if not is_chart_cache_enabled():
        return SingleOutcomeCacheReadResult(
            hit=False, reason="disabled", field_rows=[], target_ts=set()
        )
    scope_key = single_outcome_scope_key(target_outcome_id, hours)
    fingerprint = compute_market_fingerprint(
        all_outcome_ids,
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        source=getattr(market, "source", None),
    )
    now_utc = datetime.now(timezone.utc)
    cutoff_utc = ensure_utc(cutoff)

    async def _load_cache_row() -> FuturesChartCache | None:
        async with db.begin_nested():
            return (
                await db.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == market.id,
                        FuturesChartCache.scope_key == scope_key,
                    )
                )
            ).scalar_one_or_none()

    try:
        row = await run_budgeted_db_call(db, _load_cache_row)
    except ChartBudgetExceeded:
        raise
    except Exception as exc:  # noqa: BLE001 — graceful before migration or test stub
        logger.debug("futures_chart_cache read skipped (%s)", exc)
        return SingleOutcomeCacheReadResult(hit=False, reason="cache_unavailable", field_rows=[], target_ts=set())

    usable, reason = _cache_row_is_usable(
        row,
        fingerprint=fingerprint,
        market=market,
        request_cutoff=cutoff_utc,
        now_utc=now_utc,
    )
    if not usable:
        if enqueue_on_miss and (
            row is None or row.fill_status != "failed" or row.dirty or reason == "fingerprint_mismatch"
        ):
            enqueue_futures_chart_cache_fill(market.id, scope_key)
        return SingleOutcomeCacheReadResult(hit=False, reason=reason, field_rows=[], target_ts=set())

    assert row is not None and row.tail_from is not None
    payload, decode_ms = _decode_cache_blob_for_read(
        row, market_id=market.id, scope_key=scope_key, enqueue_on_miss=enqueue_on_miss
    )
    if payload is None:
        return SingleOutcomeCacheReadResult(hit=False, reason="decode_error", field_rows=[], target_ts=set())
    me = getattr(market, "mutually_exclusive", True)
    if (
        payload.dense_mode
        and me is not False
        and omit_over_sum_cap is not None
        and bool(payload.omit_over_sum_cap) != bool(omit_over_sum_cap)
    ):
        if enqueue_on_miss:
            enqueue_futures_chart_cache_fill(market.id, scope_key)
        return SingleOutcomeCacheReadResult(
            hit=False, reason="omit_cap_mismatch", field_rows=[], target_ts=set()
        )
    effective_omit_cap = (
        bool(omit_over_sum_cap)
        if omit_over_sum_cap is not None
        else bool(payload.omit_over_sum_cap)
    )
    dense_slice_sql = (
        _SEEDED_DENSE_SLICE_OMIT_OVER_CAP_SQL
        if effective_omit_cap
        else _SEEDED_DENSE_SLICE_SQL
    )
    tail_from_utc = ensure_utc(row.tail_from)
    upper_bound = max(now_utc, cutoff_utc)
    effective_tail = max(cutoff_utc, tail_from_utc)
    is_pg = session_is_postgres(db)

    prefix_rows = [
        r
        for r in payload.rows
        if ensure_utc(r.captured_at) < tail_from_utc
        and (
            ensure_utc(r.captured_at) >= cutoff_utc
            or (is_folded_confirmed_row(r) and ensure_utc(r.valid_until) >= cutoff_utc)
        )
    ]
    prefix_target_ts = {
        ensure_utc(ts)
        for ts in payload.target_timestamps
        if cutoff_utc <= ensure_utc(ts) < tail_from_utc
    }

    oid_list = [int(oid) for oid in all_outcome_ids]
    live_rows: list[Any] = []
    live_target_ts: set[datetime] = set()
    straddling_rows: list[Any] = []

    tail_global_ext: dict[str, tuple[float, int]] = {}
    first_bucket_end = bin_start_utc(cutoff_utc, payload.bucket_sec) + timedelta(
        seconds=payload.bucket_sec
    )
    left_end: datetime | None = None
    if (
        payload.dense_mode
        and is_pg
        and cutoff_utc < effective_tail
        and cutoff_utc < first_bucket_end
        and any(ensure_utc(r.captured_at) < first_bucket_end for r in payload.rows)
    ):
        left_end = min(first_bucket_end, effective_tail)
        prefix_rows = [r for r in prefix_rows if ensure_utc(r.captured_at) >= left_end]
        prefix_target_ts = {ts for ts in prefix_target_ts if ts >= left_end}
        left_upper = left_end - timedelta(microseconds=1)
        if me is False:
            left_non_excl_params = {
                "target_oid": target_outcome_id,
                "cutoff": cutoff_utc,
                "upper_bound": left_upper,
                "bucket_sec": payload.bucket_sec,
            }
            left_res = await run_budgeted_db_call(
                db, lambda: db.execute(_CACHE_NON_EXCLUSIVE_TARGET_DENSE_SQL, left_non_excl_params)
            )
            for raw in left_res.all():
                pt, is_ts = _point_from_non_excl_dense_tuple(raw)
                live_rows.append(pt)
                if is_ts:
                    live_target_ts.add(ensure_utc(pt.captured_at))
        else:
            left_dense_params = {
                "seed_oids": [],
                "seed_books": [],
                "seed_probs": [],
                "target_oid": target_outcome_id,
                "all_oids": oid_list,
                "slice_start": cutoff_utc,
                "slice_end": left_end,
                "upper_bound": left_upper,
                "bucket_sec": payload.bucket_sec,
                "n_outcomes": len(oid_list),
            }
            left_res = await run_budgeted_db_call(
                db, lambda: db.execute(dense_slice_sql, left_dense_params)
            )
            for raw in left_res.all():
                pt, is_target_ts, row_kind = _point_from_dense_sql_tuple(raw)
                if row_kind == 2:
                    tail_global_ext = _merge_global_extremes(
                        tail_global_ext,
                        {pt.bookmaker: (float(pt.probability), dt_to_us(pt.captured_at))},
                    )
                elif row_kind == 0:
                    live_rows.append(pt)
                    if is_target_ts:
                        live_target_ts.add(ensure_utc(pt.captured_at))
    if me is False:
        if payload.dense_mode and is_pg:
            non_excl_tail_params = {
                "target_oid": target_outcome_id,
                "cutoff": effective_tail,
                "upper_bound": upper_bound,
                "bucket_sec": payload.bucket_sec,
            }
            res = await run_budgeted_db_call(
                db, lambda: db.execute(_CACHE_NON_EXCLUSIVE_TARGET_DENSE_SQL, non_excl_tail_params)
            )
            for raw in res.all():
                pt, is_ts = _point_from_non_excl_dense_tuple(raw)
                live_rows.append(pt)
                if is_ts:
                    live_target_ts.add(ensure_utc(pt.captured_at))
        else:
            live_rows, live_target_ts = await run_budgeted_db_call(
                db,
                lambda: fetch_single_outcome_window_snapshots(
                    db,
                    target_outcome_id=target_outcome_id,
                    all_outcome_ids=oid_list,
                    cutoff=effective_tail,
                    hours=hours,
                    mutually_exclusive=False,
                    omit_over_sum_cap=effective_omit_cap,
                ),
            )
            if not payload.dense_mode and len(prefix_target_ts | live_target_ts) > _SINGLE_OUTCOME_DENSE_THRESHOLD:
                if enqueue_on_miss:
                    enqueue_futures_chart_cache_fill(market.id, scope_key)
                return SingleOutcomeCacheReadResult(
                    hit=False, reason="crossed_dense_threshold", field_rows=[], target_ts=set()
                )
        if is_pg:
            straddling_rows = await _fetch_cache_straddling_rows(
                db,
                [target_outcome_id],
                cutoff_utc=cutoff_utc,
                effective_tail=effective_tail,
                live_rows=live_rows,
            )
            max_ts_params = {
                "all_oids": oid_list,
                "cutoff": effective_tail,
                "upper_bound": upper_bound,
            }
            max_field_ts = (
                await run_budgeted_db_call(
                    db, lambda: db.execute(_MAX_FIELD_TS_SQL, max_ts_params)
                )
            ).scalar_one_or_none()
            if max_field_ts is not None:
                mfts = ensure_utc(max_field_ts)
                all_ts = prefix_target_ts | live_target_ts
                if not all_ts or mfts > max(all_ts):
                    latest_params = {"all_oids": oid_list, "max_ts": mfts}
                    latest_raw = (
                        await run_budgeted_db_call(
                            db, lambda: db.execute(_LATEST_FIELD_ROW_SQL, latest_params)
                        )
                    ).first()
                    if latest_raw is not None:
                        live_rows.append(_row_from_tuple(latest_raw))
                    live_target_ts.add(mfts)
    else:
        if payload.dense_mode and is_pg:
            carry_map = decode_carry_state(row.carry_state_zlib)
            sql_params = {
                **_seeded_sql_params_from_carry(carry_map),
                "target_oid": target_outcome_id,
                "all_oids": oid_list,
                "slice_start": effective_tail,
                "slice_end": upper_bound + timedelta(microseconds=1),
                "upper_bound": upper_bound,
                "bucket_sec": payload.bucket_sec,
                "n_outcomes": len(oid_list),
            }
            res = await run_budgeted_db_call(
                db, lambda: db.execute(dense_slice_sql, sql_params)
            )
            carry_tail_points: list[FoldedSnapshotPoint] = []
            for raw in res.all():
                pt, is_target_ts, row_kind = _point_from_dense_sql_tuple(raw)
                if row_kind == 2:
                    tail_global_ext[pt.bookmaker] = (
                        float(pt.probability),
                        dt_to_us(pt.captured_at),
                    )
                elif row_kind == 1:
                    carry_tail_points.append(pt)
                else:
                    live_rows.append(pt)
                    if is_target_ts:
                        live_target_ts.add(ensure_utc(pt.captured_at))
            if carry_tail_points and (
                prefix_target_ts or live_target_ts or payload.global_extremes or tail_global_ext
            ):
                base_ts = set(prefix_target_ts | live_target_ts)
                for _, ts_us_ext in (tail_global_ext or {}).values():
                    base_ts.add(us_to_dt(ts_us_ext))
                cutoff_us = dt_to_us(cutoff_utc)
                tail_us = dt_to_us(tail_from_utc)
                for _, ts_us_ext in (payload.global_extremes or {}).values():
                    if cutoff_us <= ts_us_ext < tail_us:
                        base_ts.add(us_to_dt(ts_us_ext))
                current_max_target = max(base_ts) if base_ts else None
                max_tail_ts = max(
                    min(ensure_utc(pt.valid_until), upper_bound)
                    if (is_folded_confirmed_row(pt) and pt.valid_until is not None)
                    else ensure_utc(pt.captured_at)
                    for pt in carry_tail_points
                )
                if current_max_target is None or max_tail_ts > current_max_target:
                    live_rows.extend(carry_tail_points)
                    live_target_ts.add(max_tail_ts)
            straddling_rows = await _fetch_cache_straddling_rows(
                db,
                oid_list,
                cutoff_utc=cutoff_utc,
                effective_tail=effective_tail,
                live_rows=live_rows,
            )
        else:
            live_rows, live_target_ts = await run_budgeted_db_call(
                db,
                lambda: fetch_single_outcome_window_snapshots(
                    db,
                    target_outcome_id=target_outcome_id,
                    all_outcome_ids=oid_list,
                    cutoff=effective_tail,
                    hours=hours,
                    mutually_exclusive=me,
                    omit_over_sum_cap=effective_omit_cap,
                ),
            )
            if not payload.dense_mode and len(prefix_target_ts | live_target_ts) > _SINGLE_OUTCOME_DENSE_THRESHOLD:
                if enqueue_on_miss:
                    enqueue_futures_chart_cache_fill(market.id, scope_key)
                return SingleOutcomeCacheReadResult(
                    hit=False, reason="crossed_dense_threshold", field_rows=[], target_ts=set()
                )
            if is_pg:
                straddling_rows = await _fetch_cache_straddling_rows(
                    db,
                    oid_list,
                    cutoff_utc=cutoff_utc,
                    effective_tail=effective_tail,
                    live_rows=live_rows,
                )

    dropped_prefix: list[Any] = []
    merged_rows = _merge_prefix_and_tail_rows(
        prefix_rows, live_rows, straddling_rows, dropped_out=dropped_prefix
    )
    if dropped_prefix:
        remaining_target_ts = {
            ensure_utc(r.captured_at)
            for r in merged_rows
            if int(r.outcome_id) == int(target_outcome_id)
        }
        for dr in dropped_prefix:
            if int(dr.outcome_id) == int(target_outcome_id):
                d_ts = ensure_utc(dr.captured_at)
                if d_ts not in remaining_target_ts:
                    prefix_target_ts.discard(d_ts)
    merged_target_ts = prefix_target_ts | {ensure_utc(ts) for ts in live_target_ts}
    if payload.dense_mode and is_pg and me is not False:
        ext_start_us = dt_to_us(left_end if left_end is not None else cutoff_utc)
        tail_us = dt_to_us(tail_from_utc)
        prefix_ext = {
            k: v
            for k, v in (payload.global_extremes or {}).items()
            if ext_start_us <= v[1] < tail_us
        }
        merged_ext = _merge_global_extremes(prefix_ext, tail_global_ext)
        for _, ts_us_ext in merged_ext.values():
            merged_target_ts.add(us_to_dt(ts_us_ext))

    folded_step_floor = min(payload.bucket_sec, _FOLDED_STEP_CAP_SECONDS)
    if any(is_folded_confirmed_row(r) for r in merged_rows):
        target_raw_rows = [
            r for r in merged_rows if int(r.outcome_id) == int(target_outcome_id)
        ]
        total_target_readings = sum(
            max(1, int(getattr(r, "reading_count", 1) or 1)) for r in target_raw_rows
        )
        use_step_floor = (
            payload.dense_mode or total_target_readings >= _SINGLE_OUTCOME_DENSE_THRESHOLD
        )
        non_target_raw_ts = {
            ensure_utc(r.captured_at)
            for r in merged_rows
            if r.outcome_id == target_outcome_id
            and ensure_utc(r.captured_at) not in merged_target_ts
        }
        merged_rows = expand_folded_snapshot_rows(
            merged_rows,
            cutoff=cutoff_utc,
            upper_bound=upper_bound,
            step_floor_seconds=folded_step_floor if use_step_floor else None,
        )
        merged_target_ts.update(
            ensure_utc(p.captured_at)
            for p in merged_rows
            if p.outcome_id == target_outcome_id
            and ensure_utc(p.captured_at) not in non_target_raw_ts
        )

    logger.info(
        "futures_chart_cache hit market=%s scope=%s decode_ms=%.2f cached_rows=%d payload_bytes=%d merged_rows=%d",
        market.id,
        scope_key,
        decode_ms,
        len(payload.rows),
        len(row.rows_zlib or b""),
        len(merged_rows),
    )
    await _touch_last_read(db, row, now_utc)
    return SingleOutcomeCacheReadResult(
        hit=True,
        reason="hit",
        field_rows=merged_rows,
        target_ts=merged_target_ts,
    )


async def read_cached_market_rows(
    db: AsyncSession,
    *,
    market: Any,
    all_outcome_ids: Sequence[int],
    cutoff: datetime | None,
    hours: int | None = None,
    full_range: bool = False,
    enqueue_on_miss: bool = True,
) -> MarketRowsCacheReadResult:
    """Try reading cached unthinned prefix + live tail for a whole-market scope."""
    if not is_chart_cache_enabled():
        return MarketRowsCacheReadResult(hit=False, reason="disabled", rows=[])
    scope_key = market_scope_key(hours=hours, full_range=full_range)
    fingerprint = compute_market_fingerprint(
        all_outcome_ids,
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        source=getattr(market, "source", None),
    )
    now_utc = datetime.now(timezone.utc)
    cutoff_utc = ensure_utc(cutoff) if cutoff is not None else None

    candidate_keys = [scope_key]
    if not full_range:
        # Exact window scope wins first; otherwise reuse any wider cached market prefix (#14074).
        if "market:full" not in candidate_keys:
            candidate_keys.append("market:full")
        if (hours is None or int(hours) <= 4320) and "market:h4320" not in candidate_keys:
            candidate_keys.append("market:h4320")

    async def _load_market_cache_rows() -> list[FuturesChartCache]:
        async with db.begin_nested():
            stmt = select(FuturesChartCache).where(
                FuturesChartCache.market_id == market.id,
                FuturesChartCache.scope_key.in_(candidate_keys)
                if len(candidate_keys) > 1
                else FuturesChartCache.scope_key == scope_key,
            )
            res = await db.execute(stmt)
            if hasattr(res, "scalars"):
                return list(res.scalars().all())
            single = res.scalar_one_or_none()
            return [single] if single is not None else []

    try:
        rows = await run_budgeted_db_call(db, _load_market_cache_rows)
    except ChartBudgetExceeded:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.debug("futures_chart_cache market read skipped (%s)", exc)
        return MarketRowsCacheReadResult(hit=False, reason="cache_unavailable", rows=[])

    by_scope = {
        getattr(cand, "scope_key", None): cand
        for cand in rows
        if cand is not None
    }
    row: FuturesChartCache | None = None
    usable = False
    reason = "miss"
    req_cutoff = None if full_range else cutoff_utc
    for key in candidate_keys:
        cand = by_scope.get(key)
        if cand is None:
            continue
        cand_usable, cand_reason = _cache_row_is_usable(
            cand,
            fingerprint=fingerprint,
            market=market,
            request_cutoff=req_cutoff,
            now_utc=now_utc,
        )
        if key == scope_key:
            reason = cand_reason
        if cand_usable:
            row = cand
            usable = True
            reason = cand_reason
            break

    if not usable:
        exact_row = by_scope.get(scope_key)
        if exact_row is None and rows and len(candidate_keys) == 1:
            exact_row = rows[0]
            _, reason = _cache_row_is_usable(
                exact_row,
                fingerprint=fingerprint,
                market=market,
                request_cutoff=req_cutoff,
                now_utc=now_utc,
            )
        if enqueue_on_miss and (
            exact_row is None
            or exact_row.fill_status != "failed"
            or exact_row.dirty
            or reason == "fingerprint_mismatch"
        ):
            enqueue_futures_chart_cache_fill(market.id, scope_key)
        return MarketRowsCacheReadResult(hit=False, reason=reason, rows=[])

    assert row is not None and row.tail_from is not None
    payload, decode_ms = _decode_cache_blob_for_read(
        row, market_id=market.id, scope_key=scope_key, enqueue_on_miss=enqueue_on_miss
    )
    if payload is None:
        return MarketRowsCacheReadResult(hit=False, reason="decode_error", rows=[])
    tail_from_utc = ensure_utc(row.tail_from)
    effective_tail = max(cutoff_utc, tail_from_utc) if cutoff_utc is not None else tail_from_utc

    prefix_rows = [
        r
        for r in payload.rows
        if ensure_utc(r.captured_at) < tail_from_utc
        and (
            cutoff_utc is None
            or ensure_utc(r.captured_at) >= cutoff_utc
            or (is_folded_confirmed_row(r) and ensure_utc(r.valid_until) >= cutoff_utc)
        )
    ]

    oid_list = [int(oid) for oid in all_outcome_ids]
    live_tail: list[Any] = []
    straddling: list[Any] = []
    if oid_list:
        if session_is_postgres(db):
            live_tail = await run_budgeted_db_call(
                db, lambda: fetch_window_snapshot_points(db, oid_list, effective_tail)
            )
            straddling = await _fetch_cache_straddling_rows(
                db,
                oid_list,
                cutoff_utc=cutoff_utc,
                effective_tail=effective_tail,
                live_rows=live_tail,
            )
        else:
            tail_stmt = (
                select(FuturesOddsSnapshot)
                .where(
                    FuturesOddsSnapshot.outcome_id.in_(oid_list),
                    FuturesOddsSnapshot.captured_at >= effective_tail,
                )
                .order_by(FuturesOddsSnapshot.captured_at, FuturesOddsSnapshot.id)
            )
            tail_res = await run_budgeted_db_call(db, lambda: db.execute(tail_stmt))
            live_tail = list(tail_res.scalars().all())

    merged = _merge_prefix_and_tail_rows(prefix_rows, live_tail, straddling)
    logger.info(
        "futures_chart_cache hit market=%s scope=%s decode_ms=%.2f cached_rows=%d payload_bytes=%d merged_rows=%d",
        market.id,
        scope_key,
        decode_ms,
        len(payload.rows),
        len(row.rows_zlib or b""),
        len(merged),
    )
    await _touch_last_read(db, row, now_utc)
    return MarketRowsCacheReadResult(hit=True, reason="hit", rows=merged)


async def read_cached_chart_response(
    db: AsyncSession,
    *,
    market_id: int,
    scope_key: str,
    fingerprint: str | None = None,
    market: Any | None = None,
    enqueue_if_stale: bool = True,
    force_refresh: bool = False,
    now: datetime | None = None,
) -> CachedResponseReadResult:
    """Read a pre-built ``resp:*`` HTTP JSON body from ``futures_chart_cache`` (<15 ms)."""
    if not is_chart_cache_enabled():
        return CachedResponseReadResult(hit=False, reason="disabled")
    now_utc = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    try:
        res = await run_budgeted_db_call(
            db,
            lambda: db.execute(
                select(FuturesChartCache).where(
                    FuturesChartCache.market_id == int(market_id),
                    FuturesChartCache.scope_key == str(scope_key),
                )
            ),
        )
        row = res.scalar_one_or_none()
        if asyncio.iscoroutine(row):
            row.close()
            return CachedResponseReadResult(hit=False, reason="cache_unavailable")
    except ChartBudgetExceeded:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.debug("futures_chart_cache resp read skipped (%s)", exc)
        return CachedResponseReadResult(hit=False, reason="cache_unavailable")

    if row is None:
        return CachedResponseReadResult(hit=False, reason="miss")
    if row.schema_version != CHART_CACHE_SCHEMA_VERSION:
        return CachedResponseReadResult(
            hit=False, reason="schema_mismatch", fill_status=row.fill_status
        )
    if row.fill_status != "ready" or not row.rows_zlib:
        fp_mismatch = fingerprint is not None and row.market_fingerprint != fingerprint
        is_terminal_failed = (
            row.fill_status == "failed" and not bool(row.dirty) and not fp_mismatch
        )
        return CachedResponseReadResult(
            hit=False,
            reason=f"status:{row.fill_status}",
            fill_status=row.fill_status,
            terminal_failed=is_terminal_failed,
        )

    try:
        body_bytes = decode_cached_response_bytes(row.rows_zlib)
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "futures_chart_cache: corrupt resp blob market_id=%d (%s); scheduling rebuild",
            int(row.market_id),
            type(exc).__name__,
        )
        if enqueue_if_stale:
            enqueue_futures_chart_cache_fill(int(market_id), str(scope_key))
        return CachedResponseReadResult(hit=False, reason="decode_error")

    if not body_bytes:
        return CachedResponseReadResult(hit=False, reason="empty_body")

    built_at_utc = ensure_utc(row.built_at) if row.built_at is not None else None
    settled_grace = (
        market is not None
        and built_at_utc is not None
        and market_is_settled_past_grace(market, built_at_utc, now=now_utc)
    )
    age_s = (
        (now_utc - built_at_utc).total_seconds()
        if built_at_utc is not None
        else float("inf")
    )
    fp_mismatch = fingerprint is not None and row.market_fingerprint != fingerprint
    stale = (
        bool(row.dirty)
        or fp_mismatch
        or (not settled_grace and age_s > RESPONSE_CACHE_REFRESH_SECONDS)
    )
    fresh_eligible = (
        force_refresh
        and not settled_grace
        and (bool(row.dirty) or fp_mismatch or age_s >= RESPONSE_CACHE_FRESH_MIN_AGE_SECONDS)
    )
    did_enqueue = False
    if enqueue_if_stale and (stale or fresh_eligible):
        did_enqueue = enqueue_futures_chart_cache_fill(int(market_id), str(scope_key))

    record_chart_cache_read(int(market_id), str(scope_key), now_utc)
    return CachedResponseReadResult(
        hit=True,
        reason="stale" if stale else "hit",
        body_bytes=body_bytes,
        stale=stale,
        fill_status=row.fill_status,
        built_at=built_at_utc,
        enqueued=did_enqueue,
    )


# ---------------------------------------------------------------------------
# Resumable slice fill walker & LRU/byte eviction
# ---------------------------------------------------------------------------


def _slice_delta_for_days(days: int, bucket_sec: int, *, align_to_bucket: bool) -> timedelta:
    base_sec = max(1, int(days)) * 86_400
    if not align_to_bucket or bucket_sec <= 1:
        return timedelta(seconds=base_sec)
    steps = max(1, base_sec // bucket_sec)
    return timedelta(seconds=steps * bucket_sec)


async def _upsert_cache_row(
    db: AsyncSession,
    *,
    market_id: int,
    scope_key: str,
    values: dict[str, Any],
) -> bool:
    """Insert or conditionally checkpoint a cache row with optimistic ``row_version`` CAS.

    Preserves the ``(db, *, market_id, scope_key, values)`` signature so tests
    wrapping ``_upsert_cache_row`` keep working verbatim. Passing
    ``_expected_row_version=-1`` inserts only when absent; ``>= 0`` updates only
    while ``row_version`` still matches the fill's last committed checkpoint.
    """
    write_values = dict(values)
    expected_ver = write_values.pop("_expected_row_version", None)
    is_pg = session_is_postgres(db)

    if expected_ver is None:
        if is_pg:
            from sqlalchemy.dialects.postgresql import insert as pg_insert

            stmt = pg_insert(FuturesChartCache).values(
                market_id=market_id,
                scope_key=scope_key,
                row_version=1,
                **write_values,
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=["market_id", "scope_key"],
                set_={**write_values, "row_version": FuturesChartCache.row_version + 1},
            )
            await db.execute(stmt)
            return True

        existing = (
            await db.execute(
                select(FuturesChartCache).where(
                    FuturesChartCache.market_id == market_id,
                    FuturesChartCache.scope_key == scope_key,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            db.add(FuturesChartCache(market_id=market_id, scope_key=scope_key, row_version=1, **write_values))
            await db.flush()
        else:
            for key, val in write_values.items():
                setattr(existing, key, val)
            existing.row_version = int(getattr(existing, "row_version", 0) or 0) + 1
        return True

    expected_int = int(expected_ver)
    if expected_int < 0:
        if is_pg:
            from sqlalchemy.dialects.postgresql import insert as pg_insert

            stmt = (
                pg_insert(FuturesChartCache)
                .values(
                    market_id=market_id,
                    scope_key=scope_key,
                    row_version=1,
                    **write_values,
                )
                .on_conflict_do_nothing(index_elements=["market_id", "scope_key"])
            )
            res = await db.execute(stmt)
            return int(res.rowcount or 0) == 1

        existing_id = (
            await db.execute(
                select(FuturesChartCache.market_id).where(
                    FuturesChartCache.market_id == market_id,
                    FuturesChartCache.scope_key == scope_key,
                )
            )
        ).first()
        if existing_id is not None:
            return False
        db.add(FuturesChartCache(market_id=market_id, scope_key=scope_key, row_version=1, **write_values))
        await db.flush()
        return True

    write_values["row_version"] = expected_int + 1
    res = await db.execute(
        update(FuturesChartCache)
        .where(
            FuturesChartCache.market_id == market_id,
            FuturesChartCache.scope_key == scope_key,
            FuturesChartCache.row_version == expected_int,
        )
        .values(**write_values)
    )
    return int(res.rowcount or 0) == 1


def _restore_fill_state_from_row(
    existing: FuturesChartCache | None,
    *,
    parsed: ParsedScope,
    fingerprint: str,
    desired_window_cutoff: datetime,
    dense_mode: bool,
    track_global_ext: bool,
    effective_omit_over_sum_cap: bool,
    force_full_rebuild: bool,
    now_utc: datetime,
) -> tuple[
    datetime,
    list[Any],
    set[datetime],
    dict[str, tuple[float, int]],
    dict[tuple[int, str], dict[str, Any]],
    datetime,
    bool,
]:
    """Restore cursor and prefix state from an existing or reloaded cache row."""
    accumulated_rows: list[Any] = []
    accumulated_ts: set[datetime] = set()
    accumulated_global_ext: dict[str, tuple[float, int]] = {}
    carry_map: dict[tuple[int, str], dict[str, Any]] = {}
    preserved_last_read = (
        ensure_utc(existing.last_read_at)
        if existing and existing.last_read_at is not None
        else now_utc
    )
    can_resume = (
        not force_full_rebuild
        and existing is not None
        and existing.market_fingerprint == fingerprint
        and existing.schema_version == CHART_CACHE_SCHEMA_VERSION
        and existing.fill_cursor_at is not None
    )
    if not (can_resume and existing is not None):
        return (
            desired_window_cutoff,
            accumulated_rows,
            accumulated_ts,
            accumulated_global_ext,
            carry_map,
            preserved_last_read,
            force_full_rebuild,
        )

    assert existing.fill_cursor_at is not None
    cursor = ensure_utc(existing.fill_cursor_at)
    if not parsed.full_range and cursor < desired_window_cutoff:
        cursor = desired_window_cutoff
    if not existing.rows_zlib:
        return (
            desired_window_cutoff,
            accumulated_rows,
            accumulated_ts,
            accumulated_global_ext,
            carry_map,
            preserved_last_read,
            force_full_rebuild,
        )

    try:
        decoded = decode_cached_rows_payload(existing.rows_zlib)
        raw_carry = decode_carry_state(existing.carry_state_zlib)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "futures_chart_cache: unreadable stored state on resume market=%s scope=%s (%s); restarting full build",
            existing.market_id,
            existing.scope_key,
            exc,
        )
        return (
            desired_window_cutoff,
            [],
            set(),
            {},
            {},
            preserved_last_read,
            True,
        )

    cursor_us = dt_to_us(cursor)
    dirty_rewound_past_ext = (
        bool(existing.dirty)
        and track_global_ext
        and (
            decoded.global_extremes is None
            or any(v[1] >= cursor_us for v in decoded.global_extremes.values())
        )
    )
    scale_mode_changed = (
        parsed.scope_type == "outcome"
        and dense_mode
        and decoded.dense_mode
        and bool(decoded.omit_over_sum_cap) != effective_omit_over_sum_cap
    )
    if scale_mode_changed:
        force_full_rebuild = True
    if (
        decoded.dense_mode == dense_mode
        and not dirty_rewound_past_ext
        and not scale_mode_changed
    ):
        accumulated_rows = [
            r
            for r in decoded.rows
            if (desired_window_cutoff <= ensure_utc(r.captured_at) < cursor)
            or (
                ensure_utc(r.captured_at) < cursor
                and is_folded_confirmed_row(r)
                and ensure_utc(r.valid_until) >= desired_window_cutoff
            )
        ]
        accumulated_ts = {
            ensure_utc(ts)
            for ts in decoded.target_timestamps
            if desired_window_cutoff <= ensure_utc(ts) < cursor
        }
        if track_global_ext and decoded.global_extremes:
            cutoff_us = dt_to_us(desired_window_cutoff)
            accumulated_global_ext = {
                k: v
                for k, v in decoded.global_extremes.items()
                if cutoff_us <= v[1] < cursor_us
            }
        carry_map = raw_carry
        if not carry_map and accumulated_rows:
            for _r in sorted(accumulated_rows, key=lambda pt: (ensure_utc(pt.captured_at), int(pt.id))):
                carry_map[(int(_r.outcome_id), str(getattr(_r, "bookmaker", "") or ""))] = (
                    _point_to_carry_dict(_r)
                )
    else:
        cursor = desired_window_cutoff

    return (
        cursor,
        accumulated_rows,
        accumulated_ts,
        accumulated_global_ext,
        carry_map,
        preserved_last_read,
        force_full_rebuild,
    )


# The outcome is asked for as a range of one, and leads the order, so that only the index on
# (outcome_id, captured_at) can answer; with ``=`` the index on time alone would do as well.
_FIRST_READING_SQL = text(
    """
    SELECT min(f.captured_at)
    FROM unnest(CAST(:oids AS bigint[])) AS o(outcome_id)
    CROSS JOIN LATERAL (
        SELECT s.captured_at
        FROM futures_odds_snapshots s
        WHERE s.outcome_id >= o.outcome_id
          AND s.outcome_id <= o.outcome_id
          AND s.probability IS NOT NULL
        ORDER BY s.outcome_id, s.captured_at
        LIMIT 1
    ) f
    """
)


async def _first_reading_at(db: AsyncSession, outcome_ids: Sequence[int]) -> datetime | None:
    """When a market's readings begin, one index lookup per outcome (#14002).

    PostgreSQL answers ``min(captured_at)`` over a list of outcomes by walking the table from its
    oldest row until it meets one of them. For a young market that is most of the table.
    """
    if session_is_postgres(db):
        res = await db.execute(_FIRST_READING_SQL, {"oids": [int(oid) for oid in outcome_ids]})
        return res.scalar_one_or_none()
    res = await db.execute(
        select(func.min(FuturesOddsSnapshot.captured_at)).where(
            FuturesOddsSnapshot.outcome_id.in_(outcome_ids),
            FuturesOddsSnapshot.probability.is_not(None),
        )
    )
    return res.scalar_one_or_none()


async def _execute_market_slice_query(
    db: AsyncSession,
    *,
    all_oids: list[int],
    slice_start: datetime,
    slice_end: datetime,
    row_limit: int,
) -> list[FoldedSnapshotPoint]:
    if session_is_postgres(db):
        res = await db.execute(
            _SLICE_MARKET_ROWS_SQL,
            {
                "all_oids": all_oids,
                "slice_start": slice_start,
                "slice_end": slice_end,
                "row_limit": row_limit,
            },
        )
        return [_point_from_market_slice_tuple(r) for r in res.all()]

    res = await db.execute(
        select(FuturesOddsSnapshot)
        .where(
            FuturesOddsSnapshot.outcome_id.in_(all_oids),
            FuturesOddsSnapshot.captured_at >= slice_start,
            FuturesOddsSnapshot.captured_at < slice_end,
            FuturesOddsSnapshot.probability.is_not(None),
        )
        .order_by(FuturesOddsSnapshot.captured_at, FuturesOddsSnapshot.id)
        .limit(row_limit)
    )
    out: list[FoldedSnapshotPoint] = []
    for s in res.scalars().all():
        out.append(
            FoldedSnapshotPoint(
                id=int(s.id),
                outcome_id=int(s.outcome_id),
                bookmaker=str(s.bookmaker or ""),
                probability=float(s.probability),
                captured_at=ensure_utc(s.captured_at),
                american_odds=s.american_odds,
                yes_bid=_opt_float(s.yes_bid),
                yes_ask=_opt_float(s.yes_ask),
                last_price=_opt_float(s.last_price),
                valid_until=ensure_utc(s.valid_until) if s.valid_until is not None else None,
                reading_count=int(getattr(s, "reading_count", 1) or 1),
            )
        )
    return out


async def _execute_single_outcome_slice(
    db: AsyncSession,
    *,
    target_oid: int,
    all_oids: list[int],
    mutually_exclusive: bool | None,
    dense_mode: bool,
    bucket_sec: int,
    slice_start: datetime,
    slice_end: datetime,
    carry_map: dict[tuple[int, str], dict[str, Any]],
    sparse_hours: int | None = None,
    global_ext_out: dict[str, tuple[float, int]] | None = None,
    omit_over_sum_cap: bool = False,
) -> tuple[list[Any], set[datetime], dict[tuple[int, str], dict[str, Any]]]:
    upper_bound = slice_end - timedelta(microseconds=1)
    updated_carry = dict(carry_map)

    if not session_is_postgres(db):
        rows = await _execute_market_slice_query(
            db,
            all_oids=all_oids,
            slice_start=slice_start,
            slice_end=slice_end,
            row_limit=MAX_MARKET_SCOPE_ROWS + 1,
        )
        target_ts = {ensure_utc(r.captured_at) for r in rows if r.outcome_id == target_oid}
        for r in rows:
            updated_carry[(int(r.outcome_id), str(r.bookmaker or ""))] = _point_to_carry_dict(r)
        return rows, target_ts, updated_carry

    if mutually_exclusive is False:
        if not dense_mode:
            res = await db.execute(
                _NON_EXCLUSIVE_TARGET_SPARSE_SQL,
                {"target_oid": target_oid, "cutoff": slice_start, "upper_bound": upper_bound},
            )
            rows = [_row_from_tuple(r) for r in res.all()]
            target_ts = {ensure_utc(r.captured_at) for r in rows}
        else:
            res = await db.execute(
                _CACHE_NON_EXCLUSIVE_TARGET_DENSE_SQL,
                {
                    "target_oid": target_oid,
                    "cutoff": slice_start,
                    "upper_bound": upper_bound,
                    "bucket_sec": bucket_sec,
                },
            )
            rows = []
            target_ts = set()
            for raw in res.all():
                pt, is_ts = _point_from_non_excl_dense_tuple(raw)
                rows.append(pt)
                if is_ts:
                    target_ts.add(ensure_utc(pt.captured_at))
        return rows, target_ts, updated_carry

    if not dense_mode:
        span_hours = (
            int(sparse_hours)
            if sparse_hours is not None
            else max(1, int((upper_bound - slice_start).total_seconds() // 3600) + 1)
        )
        rows, target_ts = await fetch_single_outcome_window_snapshots(
            db,
            target_outcome_id=target_oid,
            all_outcome_ids=all_oids,
            cutoff=slice_start,
            hours=span_hours,
            mutually_exclusive=mutually_exclusive,
            omit_over_sum_cap=omit_over_sum_cap,
        )
        rows = [r for r in rows if ensure_utc(r.captured_at) < slice_end]
        target_ts = {ensure_utc(ts) for ts in target_ts if ensure_utc(ts) < slice_end}
        return rows, target_ts, updated_carry

    sql_params = {
        **_seeded_sql_params_from_carry(updated_carry),
        "target_oid": target_oid,
        "all_oids": all_oids,
        "slice_start": slice_start,
        "slice_end": slice_end,
        "upper_bound": upper_bound,
        "bucket_sec": bucket_sec,
        "n_outcomes": len(all_oids),
    }
    dense_sql = (
        _SEEDED_DENSE_SLICE_OMIT_OVER_CAP_SQL
        if omit_over_sum_cap
        else _SEEDED_DENSE_SLICE_SQL
    )
    res = await db.execute(dense_sql, sql_params)
    kept_rows: list[FoldedSnapshotPoint] = []
    target_ts_set: set[datetime] = set()
    latest_carry_points: list[FoldedSnapshotPoint] = []
    kept_ids: set[int] = set()

    for raw in res.all():
        pt, is_target_ts, row_kind = _point_from_dense_sql_tuple(raw)
        if row_kind == 2:
            if global_ext_out is not None:
                global_ext_out[pt.bookmaker] = (float(pt.probability), dt_to_us(pt.captured_at))
        elif row_kind == 1:
            updated_carry[(pt.outcome_id, pt.bookmaker)] = _point_to_carry_dict(pt)
            latest_carry_points.append(pt)
        else:
            kept_rows.append(pt)
            kept_ids.add(pt.id)
            if is_target_ts:
                target_ts_set.add(ensure_utc(pt.captured_at))

    # Preserve end-of-slice latest carry points (with is_target_ts untouched) so
    # carry_forward_quotes always has the standing rival quote across slice borders.
    for pt in latest_carry_points:
        if pt.id not in kept_ids:
            kept_rows.append(pt)

    return kept_rows, target_ts_set, updated_carry


async def _fill_response_cache_scope_async(
    db: AsyncSession,
    *,
    market: FuturesMarket,
    scope_key: str,
    parsed: ParsedScope,
    fingerprint: str,
    existing: FuturesChartCache | None,
    now_utc: datetime,
    worker_timeout_ms: int = RESPONSE_WORKER_TIMEOUT_MS,
) -> dict[str, Any]:
    """Build and persist a pre-computed ``resp:*`` HTTP JSON body on ``worker-background``."""
    from app.routes.futures import (
        _registered_history_response,
        get_futures_history,
        get_probability_timeline,
        get_registered_futures_pair,
    )
    from app.utils.futures_chart_budget import (
        BYPASS_OFF_PATH_CHART_GATE,
        CURRENT_CHART_DEADLINE,
        new_chart_deadline,
    )
    from app.utils.futures_verified_title import SOURCE as REPRESENTATION_SOURCE

    t0 = time.monotonic()
    target_market_id = int(market.id)
    top_val = int(parsed.top_n or 10)
    hours_val = int(parsed.hours or (4320 if parsed.full_range else 168))
    history_range = "full" if parsed.full_range else None
    preserved_last_read = (
        ensure_utc(existing.last_read_at)
        if existing and existing.last_read_at is not None
        else now_utc
    )

    gate_tok = BYPASS_OFF_PATH_CHART_GATE.set(True)
    dl_tok = CURRENT_CHART_DEADLINE.set(new_chart_deadline(int(worker_timeout_ms)))
    try:
        if parsed.route_kind == "reghist":
            pair = get_registered_futures_pair(target_market_id)
            if pair is not None:
                payload = await _registered_history_response(
                    db,
                    pair,
                    None,
                    hours_val,
                    top_val,
                    history_range,
                )
            else:
                payload = await get_futures_history(
                    market_id=target_market_id,
                    outcome_id=None,
                    hours=hours_val,
                    top_n=top_val,
                    champion=None,
                    db=db,
                    history_range=history_range,
                )
        elif parsed.route_kind == "hist":
            payload = await get_futures_history(
                market_id=target_market_id,
                outcome_id=None,
                hours=hours_val,
                top_n=top_val,
                champion=None,
                db=db,
                history_range=history_range,
            )
        elif parsed.route_kind == "tl":
            payload = await get_probability_timeline(
                market_id=target_market_id,
                top=top_val,
                hours=hours_val,
                db=db,
                representation=REPRESENTATION_SOURCE,
                history_range=history_range,
            )
        else:
            raise ValueError(f"Unsupported response route_kind: {parsed.route_kind!r}")
    except Exception as exc:  # noqa: BLE001
        await db.rollback()
        cur_row = (
            await db.execute(
                select(FuturesChartCache).where(
                    FuturesChartCache.market_id == target_market_id,
                    FuturesChartCache.scope_key == scope_key,
                )
            )
        ).scalar_one_or_none()
        prev_streak = int(cur_row.fill_fail_streak or 0) if cur_row else 0
        new_streak = prev_streak + 1
        new_status = "failed" if new_streak >= MAX_FAIL_STREAK else "partial"
        failed_permanently = int(new_status == "failed")
        err_msg = f"{type(exc).__name__}: {str(exc)[:400]}"
        if failed_permanently:
            logger.error(
                "futures_chart_cache: resp scope permanently failed after %d tries market=%s scope=%s: %s",
                new_streak,
                target_market_id,
                scope_key,
                err_msg,
            )
        await _upsert_cache_row(
            db,
            market_id=target_market_id,
            scope_key=scope_key,
            values={
                "schema_version": CHART_CACHE_SCHEMA_VERSION,
                "market_fingerprint": fingerprint,
                "window_cutoff": None,
                "fill_status": (
                    cur_row.fill_status
                    if (cur_row is not None and cur_row.fill_status == "ready" and cur_row.rows_zlib)
                    else new_status
                ),
                "fill_cursor_at": now_utc,
                "fill_fail_streak": new_streak,
                "last_fill_error": err_msg,
                "watermark_captured_at": cur_row.watermark_captured_at if cur_row else None,
                "tail_from": None,
                "row_count": int(cur_row.row_count or 0) if cur_row else 0,
                "rows_zlib": cur_row.rows_zlib if (cur_row is not None and cur_row.rows_zlib) else b"",
                "carry_state_zlib": None,
                "built_at": cur_row.built_at if cur_row else None,
                "last_read_at": preserved_last_read,
                "dirty": True if failed_permanently == 0 else False,
                "fold_sig_text": None,
            },
        )
        await db.commit()
        return {
            "terminal": "failed" if failed_permanently else "partial",
            "status": "failed" if failed_permanently else "partial",
            "reason": "response_build_failed",
            "error": err_msg,
            "market_id": target_market_id,
            "scope_key": scope_key,
            "slices_completed": 0,
            "fills_timed_out": int("timeout" in err_msg.lower() or "504" in err_msg),
            "scopes_failed_after_3_tries": failed_permanently,
            "db_statement_seconds": round(time.monotonic() - t0, 3),
        }
    finally:
        CURRENT_CHART_DEADLINE.reset(dl_tok)
        BYPASS_OFF_PATH_CHART_GATE.reset(gate_tok)

    if not isinstance(payload, Mapping) or payload.get("preparing"):
        return {
            "terminal": "partial",
            "status": "partial",
            "reason": "unexpected_preparing_payload",
            "market_id": target_market_id,
            "scope_key": scope_key,
            "slices_completed": 0,
            "fills_timed_out": 0,
            "scopes_failed_after_3_tries": 0,
            "db_statement_seconds": round(time.monotonic() - t0, 3),
        }

    payload_out = dict(payload)
    payload_out.setdefault("built_at", now_utc.isoformat())
    blob = encode_cached_response_bytes(payload_out)
    raw_exceeded = False
    if len(blob) <= MAX_RESPONSE_ZLIB_BYTES:
        try:
            decomp = zlib.decompressobj()
            probe = decomp.decompress(blob, MAX_RESPONSE_RAW_BYTES + 1)
            raw_exceeded = len(probe) > MAX_RESPONSE_RAW_BYTES or bool(decomp.unconsumed_tail)
        except Exception:  # noqa: BLE001
            raw_exceeded = False
    if len(blob) > MAX_RESPONSE_ZLIB_BYTES or raw_exceeded:
        if len(blob) > MAX_RESPONSE_ZLIB_BYTES:
            msg = f"response compressed payload {len(blob)} bytes exceeded {MAX_RESPONSE_ZLIB_BYTES}"
        else:
            msg = f"response raw payload exceeded {MAX_RESPONSE_RAW_BYTES} bytes"
        keep_existing = (
            existing is not None
            and existing.fill_status == "ready"
            and bool(existing.rows_zlib)
        )
        if keep_existing:
            logger.warning("futures_chart_cache resp skip market=%s scope=%s: %s", target_market_id, scope_key, msg)
        else:
            logger.error("futures_chart_cache resp permanently failed market=%s scope=%s: %s", target_market_id, scope_key, msg)
        await _upsert_cache_row(
            db,
            market_id=target_market_id,
            scope_key=scope_key,
            values={
                "schema_version": CHART_CACHE_SCHEMA_VERSION,
                "market_fingerprint": fingerprint,
                "window_cutoff": None,
                "fill_status": existing.fill_status if keep_existing else "failed",
                "fill_cursor_at": now_utc,
                "fill_fail_streak": MAX_FAIL_STREAK,
                "last_fill_error": msg,
                "watermark_captured_at": existing.watermark_captured_at if keep_existing else None,
                "tail_from": None,
                "row_count": int(existing.row_count or 0) if keep_existing else 0,
                "rows_zlib": existing.rows_zlib if keep_existing else b"",
                "carry_state_zlib": None,
                "built_at": existing.built_at if keep_existing else None,
                "last_read_at": preserved_last_read,
                "dirty": False,
                "fold_sig_text": None,
            },
        )
        await db.commit()
        return {
            "terminal": "failed",
            "status": "failed",
            "reason": "response_payload_too_large",
            "error": msg,
            "market_id": target_market_id,
            "scope_key": scope_key,
            "slices_completed": 0,
            "fills_timed_out": 0,
            "scopes_failed_after_3_tries": 1,
            "db_statement_seconds": round(time.monotonic() - t0, 3),
        }

    row_count = int(payload.get("total_data_points") or len(payload.get("timeline") or []))
    await _upsert_cache_row(
        db,
        market_id=target_market_id,
        scope_key=scope_key,
        values={
            "schema_version": CHART_CACHE_SCHEMA_VERSION,
            "market_fingerprint": fingerprint,
            "window_cutoff": None,
            "fill_status": "ready",
            "fill_cursor_at": now_utc,
            "fill_fail_streak": 0,
            "last_fill_error": None,
            "watermark_captured_at": now_utc,
            "tail_from": None,
            "row_count": row_count,
            "rows_zlib": blob,
            "carry_state_zlib": None,
            "built_at": now_utc,
            "last_read_at": preserved_last_read,
            "dirty": False,
            "fold_sig_text": None,
        },
    )
    await db.commit()
    return {
        "terminal": "complete",
        "status": "ok",
        "market_id": target_market_id,
        "scope_key": scope_key,
        "slices_completed": 1,
        "fills_timed_out": 0,
        "scopes_failed_after_3_tries": 0,
        "db_statement_seconds": round(time.monotonic() - t0, 3),
        "elapsed_seconds": round(time.monotonic() - t0, 3),
        "row_count": row_count,
        "payload_bytes": len(blob),
    }


async def fill_futures_chart_cache_scope_async(
    db: AsyncSession,
    market_id: int,
    scope_key: str,
    *,
    now: datetime | None = None,
    statement_timeout_ms: int = SLICE_STATEMENT_TIMEOUT_MS,
    force_full_rebuild: bool = False,
    omit_over_sum_cap: bool | None = None,
    max_elapsed_seconds: float | None = None,
) -> dict[str, Any]:
    """Build or incrementally resume ``(market_id, scope_key)`` in <=14d committed slices.

    Returns a ``task_verdict``-compliant summary dictionary with explicit
    ``terminal`` (``"complete" | "partial" | "failed"``) and slice/timing metrics.
    """
    if not is_chart_cache_enabled():
        logger.info(
            "futures_chart_cache kill switch active; skipping fill market=%s scope=%s",
            market_id,
            scope_key,
        )
        return {
            "terminal": "complete",
            "status": "ok",
            "disabled": True,
            "market_id": int(market_id),
            "scope_key": scope_key,
            "slices_completed": 0,
            "fills_timed_out": 0,
            "scopes_failed_after_3_tries": 0,
            "db_statement_seconds": 0.0,
        }
    parsed = parse_scope_key(scope_key)
    now_utc = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    t_run0 = time.monotonic()
    job_deadline_mono = (
        t_run0 + float(max_elapsed_seconds)
        if max_elapsed_seconds is not None
        else None
    )
    db_statement_seconds = 0.0
    slices_completed = 0
    timed_out_count = 0

    market = (
        await db.execute(
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(FuturesMarket.id == int(market_id))
        )
    ).scalar_one_or_none()
    if market is None:
        return {
            "terminal": "failed",
            "status": "failed",
            "reason": "market_not_found",
            "market_id": int(market_id),
            "scope_key": scope_key,
            "slices_completed": 0,
            "fills_timed_out": 0,
            "scopes_failed_after_3_tries": 0,
            "db_statement_seconds": 0.0,
        }

    target_market_id = int(market.id)
    market_me = getattr(market, "mutually_exclusive", True)
    market_source = getattr(market, "source", None)

    outcome_rows = (
        await db.execute(
            select(FuturesOutcome.id).where(FuturesOutcome.market_id == target_market_id)
        )
    ).all()
    all_oids = sorted(int(r[0]) for r in outcome_rows if r and r[0] is not None)
    fingerprint = compute_market_fingerprint(
        all_oids,
        mutually_exclusive=market_me,
        source=market_source,
    )

    existing = (
        await db.execute(
            select(FuturesChartCache).where(
                FuturesChartCache.market_id == target_market_id,
                FuturesChartCache.scope_key == scope_key,
            )
        )
    ).scalar_one_or_none()

    if parsed.scope_type == "response":
        resp_timeout_ms = RESPONSE_WORKER_TIMEOUT_MS
        if job_deadline_mono is not None:
            rem_ms = int((job_deadline_mono - time.monotonic()) * 1000)
            resp_timeout_ms = min(RESPONSE_WORKER_TIMEOUT_MS, max(5_000, rem_ms))
        return await _fill_response_cache_scope_async(
            db,
            market=market,
            scope_key=scope_key,
            parsed=parsed,
            fingerprint=fingerprint,
            existing=existing,
            now_utc=now_utc,
            worker_timeout_ms=resp_timeout_ms,
        )

    if session_is_postgres(db):
        # The reads before the first slice had no limit of their own.
        await db.execute(text(f"SET LOCAL statement_timeout = {int(statement_timeout_ms)}"))
    # A chart marked out of step is rebuilt in full by whichever build comes first, this job's
    # or a reader's: a refresh would keep its old rows and sign them as if they matched.
    if existing is not None and existing.last_fill_error == OUT_OF_STEP_MARK:
        force_full_rebuild = True

    if not all_oids:
        tail_from = bin_start_utc(now_utc, 3600)
        empty_sig = (0, 0, 0, 0, 0)
        blob = encode_cached_rows_payload(
            [], dense_mode=False, bucket_sec=3600, fold_sig=empty_sig
        )
        await _upsert_cache_row(
            db,
            market_id=market.id,
            scope_key=scope_key,
            values={
                "schema_version": CHART_CACHE_SCHEMA_VERSION,
                "market_fingerprint": fingerprint,
                "window_cutoff": None if parsed.full_range else tail_from,
                "fill_status": "ready",
                "fill_cursor_at": tail_from,
                "fill_fail_streak": 0,
                "last_fill_error": None,
                "watermark_captured_at": now_utc,
                "tail_from": tail_from,
                "row_count": 0,
                "rows_zlib": blob,
                "carry_state_zlib": None,
                "built_at": now_utc,
                "last_read_at": (
                    ensure_utc(existing.last_read_at)
                    if existing and existing.last_read_at
                    else now_utc
                ),
                "dirty": False,
                "fold_sig_text": _format_fold_sig(empty_sig),
            },
        )
        await db.commit()
        return {
            "terminal": "complete",
            "status": "ok",
            "market_id": market.id,
            "scope_key": scope_key,
            "slices_completed": 0,
            "fills_timed_out": 0,
            "scopes_failed_after_3_tries": 0,
            "db_statement_seconds": 0.0,
            "row_count": 0,
            "payload_bytes": len(blob),
        }

    # Determine dense_mode & bucket alignment.
    if parsed.scope_type == "outcome":
        assert parsed.outcome_id is not None and parsed.hours is not None
        if parsed.outcome_id not in all_oids:
            return {
                "terminal": "failed",
                "status": "failed",
                "reason": "outcome_not_in_market",
                "market_id": market.id,
                "scope_key": scope_key,
                "slices_completed": 0,
                "fills_timed_out": 0,
                "scopes_failed_after_3_tries": 0,
                "db_statement_seconds": 0.0,
            }
        bucket_sec = single_outcome_bucket_seconds(parsed.hours)
        horizon_cutoff = now_utc - timedelta(hours=parsed.hours)
        if session_is_postgres(db):
            res_inst = await db.execute(
                _TARGET_INSTANTS_SQL,
                {
                    "target_oid": parsed.outcome_id,
                    "cutoff": horizon_cutoff,
                    "upper_bound": now_utc,
                    "dense_limit": _SINGLE_OUTCOME_DENSE_THRESHOLD + 1,
                },
            )
            dense_mode = len(res_inst.all()) > _SINGLE_OUTCOME_DENSE_THRESHOLD
        else:
            dense_mode = False
        align_sec = bucket_sec if dense_mode else 3600
        left_cushion = (
            timedelta(seconds=bucket_sec) if dense_mode else timedelta(hours=WINDOW_LEFT_CUSHION_HOURS)
        )
        desired_window_cutoff = bin_start_utc(horizon_cutoff - left_cushion, align_sec)
        tail_from = bin_start_utc(now_utc, align_sec)
    else:
        bucket_sec = 3600
        align_sec = 3600
        dense_mode = False
        if parsed.full_range:
            min_ts = await _first_reading_at(db, all_oids)
            if min_ts is None:
                tail_from = bin_start_utc(now_utc, 3600)
                empty_sig = (0, 0, 0, 0, 0)
                blob = encode_cached_rows_payload(
                    [], dense_mode=False, bucket_sec=3600, fold_sig=empty_sig
                )
                await _upsert_cache_row(
                    db,
                    market_id=market.id,
                    scope_key=scope_key,
                    values={
                        "schema_version": CHART_CACHE_SCHEMA_VERSION,
                        "market_fingerprint": fingerprint,
                        "window_cutoff": None,
                        "fill_status": "ready",
                        "fill_cursor_at": tail_from,
                        "fill_fail_streak": 0,
                        "last_fill_error": None,
                        "watermark_captured_at": now_utc,
                        "tail_from": tail_from,
                        "row_count": 0,
                        "rows_zlib": blob,
                        "carry_state_zlib": None,
                        "built_at": now_utc,
                        "last_read_at": (
                            ensure_utc(existing.last_read_at)
                            if existing and existing.last_read_at
                            else now_utc
                        ),
                        "dirty": False,
                        "fold_sig_text": _format_fold_sig(empty_sig),
                    },
                )
                await db.commit()
                return {
                    "terminal": "complete",
                    "status": "ok",
                    "market_id": market.id,
                    "scope_key": scope_key,
                    "slices_completed": 0,
                    "fills_timed_out": 0,
                    "scopes_failed_after_3_tries": 0,
                    "db_statement_seconds": 0.0,
                    "row_count": 0,
                    "payload_bytes": len(blob),
                }
            desired_window_cutoff = bin_start_utc(ensure_utc(min_ts), 3600)
        else:
            assert parsed.hours is not None
            desired_window_cutoff = bin_start_utc(
                now_utc - timedelta(hours=parsed.hours) - timedelta(hours=WINDOW_LEFT_CUSHION_HOURS),
                3600,
            )
        tail_from = bin_start_utc(now_utc, 3600)

    effective_omit_over_sum_cap = (
        bool(omit_over_sum_cap)
        if omit_over_sum_cap is not None
        else (
            await _resolve_market_omit_over_sum_cap(db, market)
            if (
                parsed.scope_type == "outcome"
                and dense_mode
                and market_me is not False
            )
            else False
        )
    )

    track_global_ext = parsed.scope_type == "outcome" and dense_mode and session_is_postgres(db)
    cas_conflicts = 0
    final_blob = b""

    async def _load_existing_row() -> FuturesChartCache | None:
        return (
            await db.execute(
                select(FuturesChartCache).where(
                    FuturesChartCache.market_id == target_market_id,
                    FuturesChartCache.scope_key == scope_key,
                )
            )
        ).scalar_one_or_none()

    async def _recover_after_cas_conflict() -> tuple[
        int,
        datetime,
        list[Any],
        set[datetime],
        dict[str, tuple[float, int]],
        dict[tuple[int, str], dict[str, Any]],
        datetime,
    ]:
        nonlocal signed
        signed = None
        await db.rollback()
        reloaded = await _load_existing_row()
        if reloaded is None:
            fresh_blob = encode_cached_rows_payload(
                [],
                dense_mode=dense_mode,
                bucket_sec=bucket_sec,
                omit_over_sum_cap=effective_omit_over_sum_cap,
            )
            inserted = await _upsert_cache_row(
                db,
                market_id=target_market_id,
                scope_key=scope_key,
                values={
                    "schema_version": CHART_CACHE_SCHEMA_VERSION,
                    "market_fingerprint": fingerprint,
                    "window_cutoff": None if parsed.full_range else desired_window_cutoff,
                    "fill_status": "filling",
                    "fill_cursor_at": desired_window_cutoff,
                    "fill_fail_streak": 0,
                    "last_fill_error": None,
                    "watermark_captured_at": None,
                    "tail_from": None,
                    "row_count": 0,
                    "rows_zlib": fresh_blob,
                    "carry_state_zlib": None,
                    "built_at": None,
                    "last_read_at": now_utc,
                    "dirty": False,
                    "fold_sig_text": None,
                    "_expected_row_version": -1,
                },
            )
            if inserted:
                await db.commit()
                return 1, desired_window_cutoff, [], set(), {}, {}, now_utc
            await db.rollback()
            reloaded = await _load_existing_row()
        assert reloaded is not None
        ver = int(getattr(reloaded, "row_version", 0) or 0)
        (
            next_cursor,
            acc_rows,
            acc_ts,
            acc_ext,
            c_map,
            last_read,
            _rebuilt,
        ) = _restore_fill_state_from_row(
            reloaded,
            parsed=parsed,
            fingerprint=fingerprint,
            desired_window_cutoff=desired_window_cutoff,
            dense_mode=dense_mode,
            track_global_ext=track_global_ext,
            effective_omit_over_sum_cap=effective_omit_over_sum_cap,
            force_full_rebuild=False,
            now_utc=now_utc,
        )
        return ver, next_cursor, acc_rows, acc_ts, acc_ext, c_map, last_read

    (
        cursor,
        accumulated_rows,
        accumulated_ts,
        accumulated_global_ext,
        carry_map,
        preserved_last_read,
        effective_force_full,
    ) = _restore_fill_state_from_row(
        existing,
        parsed=parsed,
        fingerprint=fingerprint,
        desired_window_cutoff=desired_window_cutoff,
        dense_mode=dense_mode,
        track_global_ext=track_global_ext,
        effective_omit_over_sum_cap=effective_omit_over_sum_cap,
        force_full_rebuild=force_full_rebuild,
        now_utc=now_utc,
    )
    # What the kept rows looked like when they were read, and the range that covers. A refresh
    # adds its own new rows to that and never signs the kept ones again: that read the whole
    # history for every refresh, and it hid from the daily comparison that they had changed.
    # Read here, because a rollback below expires ``existing``.
    signed: tuple[tuple[int, ...], datetime | None, datetime] | None = None
    known_too_slow_to_sign = False
    if existing is not None and existing.fill_status == "ready" and not effective_force_full:
        known_too_slow_to_sign = existing.fold_sig_text == FOLD_SIG_TOO_SLOW
        kept_sig = _parse_fold_sig(existing.fold_sig_text)
        if (
            kept_sig is not None
            and not existing.dirty
            and existing.tail_from is not None
            and cursor == ensure_utc(existing.tail_from) <= tail_from
        ):
            signed_from = (
                None
                if parsed.full_range
                else _signed_range_start(existing.fold_sig_text, existing.window_cutoff)
            )
            signed = (kept_sig, signed_from, cursor)

    # Ensure initial status='filling' with optimistic CAS protection.
    if effective_force_full or existing is None or existing.fill_status != "ready":
        init_blob = encode_cached_rows_payload(
            accumulated_rows,
            dense_mode=dense_mode,
            bucket_sec=bucket_sec,
            target_timestamps=accumulated_ts,
            global_extremes=accumulated_global_ext if track_global_ext else None,
            omit_over_sum_cap=effective_omit_over_sum_cap,
        )
        init_expected = -1 if existing is None else int(getattr(existing, "row_version", 0) or 0)
        wrote_init = await _upsert_cache_row(
            db,
            market_id=target_market_id,
            scope_key=scope_key,
            values={
                "schema_version": CHART_CACHE_SCHEMA_VERSION,
                "market_fingerprint": fingerprint,
                "window_cutoff": None if parsed.full_range else desired_window_cutoff,
                "fill_status": "filling",
                "fill_cursor_at": cursor,
                "fill_fail_streak": 0 if effective_force_full else (int(existing.fill_fail_streak or 0) if existing else 0),
                "last_fill_error": None if effective_force_full else (existing.last_fill_error if existing else None),
                "watermark_captured_at": None if effective_force_full else (existing.watermark_captured_at if existing else None),
                "tail_from": None if effective_force_full else (existing.tail_from if existing else None),
                "row_count": len(accumulated_rows),
                "rows_zlib": init_blob,
                "carry_state_zlib": encode_carry_state(carry_map) if carry_map else None,
                "built_at": None if effective_force_full else (existing.built_at if existing else None),
                "last_read_at": preserved_last_read,
                "dirty": False if effective_force_full else (bool(existing.dirty) if existing else False),
                "fold_sig_text": None,
                "_expected_row_version": init_expected,
            },
        )
        if wrote_init:
            await db.commit()
            expected_row_version = 1 if init_expected < 0 else (init_expected + 1)
            final_blob = init_blob
        else:
            cas_conflicts += 1
            (
                expected_row_version,
                cursor,
                accumulated_rows,
                accumulated_ts,
                accumulated_global_ext,
                carry_map,
                preserved_last_read,
            ) = await _recover_after_cas_conflict()
    else:
        expected_row_version = int(getattr(existing, "row_version", 0) or 0)

    async def _sign_prefix() -> tuple[tuple[int, ...] | None, str]:
        """The finished chart's signature and its ``fold_sig_text``."""
        nonlocal db_statement_seconds
        signed_from = None if parsed.full_range else desired_window_cutoff
        sig: tuple[int, ...] | None = None
        t_sig0 = time.monotonic()
        if signed is not None:
            kept_sig, signed_from, signed_to = signed
            added: tuple[int, ...] | None = (0, 0, 0, 0, 0)
            if signed_to < tail_from:
                added = await _prefix_fold_signature_in_time(
                    db,
                    outcome_ids=all_oids,
                    prefix_start=signed_to,
                    prefix_end=tail_from,
                    straddling=False,
                )
            if added is not None:
                sig = tuple(kept + new for kept, new in zip(kept_sig, added, strict=True))
        elif not known_too_slow_to_sign:
            sig = await _prefix_fold_signature_in_time(
                db, outcome_ids=all_oids, prefix_start=signed_from, prefix_end=tail_from
            )
        db_statement_seconds += time.monotonic() - t_sig0
        return sig, _format_fold_sig(sig, signed_from) or FOLD_SIG_TOO_SLOW

    # Edge case: cursor already caught up to or past tail_from.
    slice_day_idx = 0
    is_first_slice = cursor <= desired_window_cutoff

    while True:
        while cursor < tail_from:
            if job_deadline_mono is not None and time.monotonic() >= job_deadline_mono:
                return {
                    "terminal": "partial",
                    "status": "partial",
                    "reason": "beat_budget_exhausted",
                    "market_id": target_market_id,
                    "scope_key": scope_key,
                    "slices_completed": slices_completed,
                    "fills_timed_out": timed_out_count,
                    "scopes_failed_after_3_tries": 0,
                    "db_statement_seconds": round(db_statement_seconds, 3),
                }
            slice_days = SLICE_DAYS_SEQUENCE[slice_day_idx]
            delta = _slice_delta_for_days(
                slice_days,
                bucket_sec,
                align_to_bucket=(parsed.scope_type == "outcome" and dense_mode),
            )
            slice_end = min(cursor + delta, tail_from)

            t_q0 = time.monotonic()
            try:
                if session_is_postgres(db):
                    await db.execute(
                        text(f"SET LOCAL statement_timeout = {int(statement_timeout_ms)}")
                    )

                slice_global_ext: dict[str, tuple[float, int]] = {}
                if parsed.scope_type == "outcome":
                    assert parsed.outcome_id is not None
                    slice_rows, slice_ts, next_carry = await _execute_single_outcome_slice(
                        db,
                        target_oid=parsed.outcome_id,
                        all_oids=all_oids,
                        mutually_exclusive=market_me,
                        dense_mode=dense_mode,
                        bucket_sec=bucket_sec,
                        slice_start=cursor,
                        slice_end=slice_end,
                        carry_map=carry_map,
                        sparse_hours=parsed.hours,
                        global_ext_out=slice_global_ext,
                        omit_over_sum_cap=effective_omit_over_sum_cap,
                    )
                else:
                    slice_rows = await _execute_market_slice_query(
                        db,
                        all_oids=all_oids,
                        slice_start=cursor,
                        slice_end=slice_end,
                        row_limit=MAX_MARKET_SCOPE_ROWS + 1,
                    )
                    slice_ts = set()
                    next_carry = carry_map

                # Also pick up folded keepers straddling window left boundary on slice 0.
                if is_first_slice and session_is_postgres(db):
                    strad_oids = (
                        [parsed.outcome_id]
                        if (
                            parsed.scope_type == "outcome"
                            and market_me is False
                            and parsed.outcome_id is not None
                        )
                        else all_oids
                    )
                    straddling_left = await fetch_straddling_folded_rows(
                        db, strad_oids, desired_window_cutoff, slice_rows
                    )
                    if straddling_left:
                        slice_rows = list(straddling_left) + list(slice_rows)

                db_statement_seconds += time.monotonic() - t_q0
            except Exception as exc:  # noqa: BLE001
                db_statement_seconds += time.monotonic() - t_q0
                await db.rollback()
                if is_statement_timeout(exc):
                    timed_out_count += 1
                    if slice_day_idx + 1 < len(SLICE_DAYS_SEQUENCE):
                        slice_day_idx += 1
                        logger.warning(
                            "futures_chart_cache slice timeout market=%s scope=%s [%s..%s), halving to %dd",
                            target_market_id,
                            scope_key,
                            cursor.isoformat(),
                            slice_end.isoformat(),
                            SLICE_DAYS_SEQUENCE[slice_day_idx],
                        )
                        continue

                # Exhausted smallest slice (1d) or hit unexpected error without advancing.
                cur_row = await _load_existing_row()
                prev_streak = int(cur_row.fill_fail_streak or 0) if cur_row else 0
                new_streak = prev_streak + 1
                new_status = "failed" if new_streak >= MAX_FAIL_STREAK else "partial"
                failed_permanently = int(new_status == "failed")
                err_msg = f"{type(exc).__name__}: {str(exc)[:400]}"
                err_expected = -1 if cur_row is None else int(getattr(cur_row, "row_version", 0) or 0)
                await _upsert_cache_row(
                    db,
                    market_id=target_market_id,
                    scope_key=scope_key,
                    values={
                        "schema_version": CHART_CACHE_SCHEMA_VERSION,
                        "market_fingerprint": fingerprint,
                        "window_cutoff": None if parsed.full_range else desired_window_cutoff,
                        "fill_status": new_status,
                        "fill_cursor_at": cursor,
                        "fill_fail_streak": new_streak,
                        "last_fill_error": err_msg,
                        "watermark_captured_at": cur_row.watermark_captured_at if cur_row else None,
                        "tail_from": cur_row.tail_from if cur_row else None,
                        "row_count": len(accumulated_rows),
                        "rows_zlib": (
                            cur_row.rows_zlib
                            if cur_row is not None and cur_row.rows_zlib
                            else encode_cached_rows_payload(
                                [],
                                dense_mode=dense_mode,
                                bucket_sec=bucket_sec,
                                omit_over_sum_cap=effective_omit_over_sum_cap,
                            )
                        ),
                        "carry_state_zlib": encode_carry_state(carry_map) if carry_map else None,
                        "built_at": cur_row.built_at if cur_row else None,
                        "last_read_at": preserved_last_read,
                        "dirty": True if failed_permanently == 0 else bool(cur_row.dirty if cur_row else False),
                        "fold_sig_text": None,
                        "_expected_row_version": err_expected,
                    },
                )
                await db.commit()
                return {
                    "terminal": "failed" if failed_permanently else "partial",
                    "status": "failed" if failed_permanently else "partial",
                    "reason": "slice_failed",
                    "error": err_msg,
                    "market_id": target_market_id,
                    "scope_key": scope_key,
                    "slices_completed": slices_completed,
                    "fills_timed_out": timed_out_count,
                    "scopes_failed_after_3_tries": failed_permanently,
                    "db_statement_seconds": round(db_statement_seconds, 3),
                }

            # Check safety row cap before extending accumulated_rows.
            if parsed.scope_type == "market" and (len(accumulated_rows) + len(slice_rows)) > MAX_MARKET_SCOPE_ROWS:
                msg = f"exceeded MAX_MARKET_SCOPE_ROWS ({MAX_MARKET_SCOPE_ROWS})"
                logger.warning("futures_chart_cache skipping huge market=%s scope=%s: %s", target_market_id, scope_key, msg)
                await _upsert_cache_row(
                    db,
                    market_id=target_market_id,
                    scope_key=scope_key,
                    values={
                        "schema_version": CHART_CACHE_SCHEMA_VERSION,
                        "market_fingerprint": fingerprint,
                        "window_cutoff": None if parsed.full_range else desired_window_cutoff,
                        "fill_status": "failed",
                        "fill_cursor_at": cursor,
                        "fill_fail_streak": MAX_FAIL_STREAK,
                        "last_fill_error": msg,
                        "watermark_captured_at": None,
                        "tail_from": None,
                        "row_count": 0,
                        "rows_zlib": encode_cached_rows_payload([]),
                        "carry_state_zlib": None,
                        "built_at": None,
                        "last_read_at": preserved_last_read,
                        "dirty": False,
                        "fold_sig_text": None,
                        "_expected_row_version": expected_row_version,
                    },
                )
                await db.commit()
                return {
                    "terminal": "failed",
                    "status": "failed",
                    "reason": "row_cap_exceeded",
                    "market_id": market.id,
                    "scope_key": scope_key,
                    "slices_completed": slices_completed,
                    "fills_timed_out": timed_out_count,
                    "scopes_failed_after_3_tries": 1,
                    "db_statement_seconds": round(db_statement_seconds, 3),
                }

            next_rows = list(accumulated_rows)
            next_rows.extend(slice_rows)
            next_ts = set(accumulated_ts)
            next_ts.update(slice_ts)
            next_ext = (
                _merge_global_extremes(accumulated_global_ext, slice_global_ext)
                if (track_global_ext and slice_global_ext)
                else accumulated_global_ext
            )

            is_done = slice_end >= tail_from
            fold_sig: tuple[int, ...] | None = None
            fold_sig_text: str | None = None
            if is_done:
                fold_sig, fold_sig_text = await _sign_prefix()

            next_blob = encode_cached_rows_payload(
                next_rows,
                dense_mode=dense_mode,
                bucket_sec=bucket_sec,
                target_timestamps=next_ts,
                fold_sig=fold_sig,
                global_extremes=next_ext if track_global_ext else None,
                omit_over_sum_cap=effective_omit_over_sum_cap,
            )
            if len(next_blob) > MAX_SINGLE_ROW_ZLIB_BYTES:
                msg = f"exceeded MAX_SINGLE_ROW_ZLIB_BYTES ({len(next_blob)} > {MAX_SINGLE_ROW_ZLIB_BYTES})"
                logger.warning("futures_chart_cache skipping oversized market=%s scope=%s: %s", target_market_id, scope_key, msg)
                await _upsert_cache_row(
                    db,
                    market_id=target_market_id,
                    scope_key=scope_key,
                    values={
                        "schema_version": CHART_CACHE_SCHEMA_VERSION,
                        "market_fingerprint": fingerprint,
                        "window_cutoff": None if parsed.full_range else desired_window_cutoff,
                        "fill_status": "failed",
                        "fill_cursor_at": cursor,
                        "fill_fail_streak": MAX_FAIL_STREAK,
                        "last_fill_error": msg,
                        "watermark_captured_at": None,
                        "tail_from": None,
                        "row_count": 0,
                        "rows_zlib": encode_cached_rows_payload([]),
                        "carry_state_zlib": None,
                        "built_at": None,
                        "last_read_at": preserved_last_read,
                        "dirty": False,
                        "fold_sig_text": None,
                        "_expected_row_version": expected_row_version,
                    },
                )
                await db.commit()
                return {
                    "terminal": "failed",
                    "status": "failed",
                    "reason": "byte_cap_exceeded",
                    "market_id": target_market_id,
                    "scope_key": scope_key,
                    "slices_completed": slices_completed,
                    "fills_timed_out": timed_out_count,
                    "scopes_failed_after_3_tries": 1,
                    "db_statement_seconds": round(db_statement_seconds, 3),
                }

            # Checkpoint progress conditionally after EVERY committed slice so a
            # concurrent historical writer's dirty/rewind mark is never overwritten.
            wrote = await _upsert_cache_row(
                db,
                market_id=target_market_id,
                scope_key=scope_key,
                values={
                    "schema_version": CHART_CACHE_SCHEMA_VERSION,
                    "market_fingerprint": fingerprint,
                    "window_cutoff": None if parsed.full_range else desired_window_cutoff,
                    "fill_status": "ready" if is_done else "filling",
                    "fill_cursor_at": slice_end,
                    "fill_fail_streak": 0,
                    "last_fill_error": None,
                    "watermark_captured_at": now_utc if is_done else None,
                    "tail_from": tail_from if is_done else None,
                    "row_count": len(next_rows),
                    "rows_zlib": next_blob,
                    "carry_state_zlib": encode_carry_state(next_carry) if next_carry else None,
                    "built_at": now_utc if is_done else None,
                    "last_read_at": preserved_last_read,
                    "dirty": False if is_done else True,
                    "fold_sig_text": fold_sig_text,
                    "_expected_row_version": expected_row_version,
                },
            )
            if not wrote:
                cas_conflicts += 1
                if cas_conflicts > MAX_CAS_RETRIES:
                    await db.rollback()
                    logger.warning(
                        "futures_chart_cache CAS conflict limit reached market=%s scope=%s conflicts=%s",
                        target_market_id,
                        scope_key,
                        cas_conflicts,
                    )
                    return {
                        "terminal": "partial",
                        "status": "partial",
                        "reason": "concurrent_dirty_mark",
                        "market_id": target_market_id,
                        "scope_key": scope_key,
                        "slices_completed": slices_completed,
                        "fills_timed_out": timed_out_count,
                        "scopes_failed_after_3_tries": 0,
                        "cas_conflicts": cas_conflicts,
                        "db_statement_seconds": round(db_statement_seconds, 3),
                    }
                (
                    expected_row_version,
                    cursor,
                    accumulated_rows,
                    accumulated_ts,
                    accumulated_global_ext,
                    carry_map,
                    preserved_last_read,
                ) = await _recover_after_cas_conflict()
                is_first_slice = cursor <= desired_window_cutoff
                slice_day_idx = 0
                logger.info(
                    "futures_chart_cache CAS reload market=%s scope=%s resumed_cursor=%s conflict=%s",
                    target_market_id,
                    scope_key,
                    cursor.isoformat(),
                    cas_conflicts,
                )
                continue

            await db.commit()
            expected_row_version += 1
            accumulated_rows = next_rows
            accumulated_ts = next_ts
            accumulated_global_ext = next_ext
            carry_map = next_carry
            cursor = slice_end
            final_blob = next_blob
            slices_completed += 1
            is_first_slice = False
            # Reset slice size back to 14d after an interior smaller slice succeeds.
            slice_day_idx = 0

        # Handle case where cursor was already >= tail_from (e.g., incremental refresh).
        if slices_completed == 0 or (cursor >= tail_from and not final_blob):
            fold_sig, fold_sig_text = await _sign_prefix()
            final_blob = encode_cached_rows_payload(
                accumulated_rows,
                dense_mode=dense_mode,
                bucket_sec=bucket_sec,
                target_timestamps=accumulated_ts,
                fold_sig=fold_sig,
                global_extremes=accumulated_global_ext if track_global_ext else None,
                omit_over_sum_cap=effective_omit_over_sum_cap,
            )
            wrote_final = await _upsert_cache_row(
                db,
                market_id=target_market_id,
                scope_key=scope_key,
                values={
                    "schema_version": CHART_CACHE_SCHEMA_VERSION,
                    "market_fingerprint": fingerprint,
                    "window_cutoff": None if parsed.full_range else desired_window_cutoff,
                    "fill_status": "ready",
                    "fill_cursor_at": tail_from,
                    "fill_fail_streak": 0,
                    "last_fill_error": None,
                    "watermark_captured_at": now_utc,
                    "tail_from": tail_from,
                    "row_count": len(accumulated_rows),
                    "rows_zlib": final_blob,
                    "carry_state_zlib": encode_carry_state(carry_map) if carry_map else None,
                    "built_at": now_utc,
                    "last_read_at": preserved_last_read,
                    "dirty": False,
                    "fold_sig_text": fold_sig_text,
                    "_expected_row_version": expected_row_version,
                },
            )
            if not wrote_final:
                cas_conflicts += 1
                if cas_conflicts > MAX_CAS_RETRIES:
                    await db.rollback()
                    return {
                        "terminal": "partial",
                        "status": "partial",
                        "reason": "concurrent_dirty_mark",
                        "market_id": target_market_id,
                        "scope_key": scope_key,
                        "slices_completed": slices_completed,
                        "fills_timed_out": timed_out_count,
                        "scopes_failed_after_3_tries": 0,
                        "cas_conflicts": cas_conflicts,
                        "db_statement_seconds": round(db_statement_seconds, 3),
                    }
                (
                    expected_row_version,
                    cursor,
                    accumulated_rows,
                    accumulated_ts,
                    accumulated_global_ext,
                    carry_map,
                    preserved_last_read,
                ) = await _recover_after_cas_conflict()
                is_first_slice = cursor <= desired_window_cutoff
                slice_day_idx = 0
                final_blob = b""
                continue
            await db.commit()
            expected_row_version += 1
        break

    if parsed.scope_type == "market":
        await db.execute(
            update(FuturesChartCache)
            .where(
                FuturesChartCache.market_id == target_market_id,
                FuturesChartCache.scope_key.startswith("resp:"),
                FuturesChartCache.fill_status == "ready",
                FuturesChartCache.dirty.is_(False),
            )
            .values(dirty=True)
            .execution_options(synchronize_session=False)
        )
        await db.commit()

    return {
        "terminal": "complete",
        "status": "ok",
        "market_id": target_market_id,
        "scope_key": scope_key,
        "slices_completed": slices_completed,
        "fills_timed_out": timed_out_count,
        "scopes_failed_after_3_tries": 0,
        "cas_conflicts": cas_conflicts,
        "db_statement_seconds": round(db_statement_seconds, 3),
        "elapsed_seconds": round(time.monotonic() - t_run0, 3),
        "row_count": len(accumulated_rows),
        "payload_bytes": len(final_blob),
    }


async def enforce_futures_chart_cache_limits(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    max_scopes: int = MAX_SCOPES_CEILING,
    max_payload_bytes: int = MAX_PAYLOAD_BYTES_CEILING,
    max_idle_days: int = EVICTION_MAX_IDLE_DAYS,
) -> dict[str, int]:
    """Delete expired or over-ceiling cached rows from ``futures_chart_cache`` ONLY.

    Never touches ``futures_odds_snapshots`` (ruling 519).
    """
    now_utc = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    idle_cutoff = now_utc - timedelta(days=max(1, int(max_idle_days)))
    evicted = 0

    stale_res = await db.execute(
        delete(FuturesChartCache)
        .where(FuturesChartCache.last_read_at < idle_cutoff)
        .execution_options(synchronize_session=False)
    )
    evicted += int(stale_res.rowcount or 0)

    # Read lightweight metadata ordered oldest-first so both scope count and
    # compressed byte ceiling can be enforced in one pass.
    byte_len_fn = func.octet_length if session_is_postgres(db) else func.length
    rows = (
        await db.execute(
            select(
                FuturesChartCache.market_id,
                FuturesChartCache.scope_key,
                FuturesChartCache.last_read_at,
                byte_len_fn(FuturesChartCache.rows_zlib)
                + func.coalesce(byte_len_fn(FuturesChartCache.carry_state_zlib), 0),
            ).order_by(
                FuturesChartCache.last_read_at.asc(),
                FuturesChartCache.market_id.asc(),
                FuturesChartCache.scope_key.asc(),
            )
        )
    ).all()

    total_rows = len(rows)
    total_bytes = sum(int(r[3] or 0) for r in rows)

    to_delete: list[tuple[int, str]] = []
    idx = 0
    while (total_rows > max_scopes or total_bytes > max_payload_bytes) and idx < len(rows):
        mid, skey, _last_read, sz = rows[idx]
        to_delete.append((int(mid), str(skey)))
        total_rows -= 1
        total_bytes -= int(sz or 0)
        idx += 1

    if to_delete:
        from sqlalchemy import tuple_

        for start in range(0, len(to_delete), 200):
            batch = to_delete[start : start + 200]
            del_res = await db.execute(
                delete(FuturesChartCache).where(
                    tuple_(FuturesChartCache.market_id, FuturesChartCache.scope_key).in_(batch)
                )
            )
            evicted += int(del_res.rowcount or 0)

    await db.commit()
    return {
        "evicted_cache_rows": evicted,
        "table_rows": max(0, total_rows),
        "table_bytes": max(0, total_bytes),
    }


def _claim_periodic_slot(
    redis_key: str, now_utc: datetime, *, interval_seconds: int, when_unknown: bool
) -> bool:
    """Take the slot at most once per ``interval_seconds``; ``when_unknown`` if Redis is away."""
    try:
        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client(socket_timeout=2.0, socket_connect_timeout=2.0)
        raw = rc.get(redis_key)
        if raw:
            last_ts = float(raw)
            if (now_utc.timestamp() - last_ts) < interval_seconds:
                return False
        rc.set(redis_key, str(now_utc.timestamp()), ex=interval_seconds * 2)
        return True
    except Exception:  # noqa: BLE001
        return when_unknown


def _should_run_daily_prune(now_utc: datetime, *, force_prune: bool = False) -> bool:
    return force_prune or _claim_periodic_slot(
        _LAST_PRUNE_REDIS_KEY,
        now_utc,
        interval_seconds=DAILY_PRUNE_INTERVAL_SECONDS,
        when_unknown=True,
    )


def _should_run_daily_fold_check(now_utc: datetime, *, force_fold_check: bool = False) -> bool:
    """The prune is cheap, so it runs when Redis cannot say; this check is not, so it waits."""
    return force_fold_check or _claim_periodic_slot(
        _LAST_FOLD_CHECK_REDIS_KEY,
        now_utc,
        interval_seconds=FOLD_CHECK_INTERVAL_SECONDS,
        when_unknown=False,
    )


async def select_futures_chart_cache_candidates(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    limit: int = BEAT_MAX_FILLS_PER_RUN,
) -> list[tuple[int, str]]:
    """Select ordered ``(market_id, scope_key)`` jobs for the 30-min beat task.

    Priority:
    1. Dirty / pending / partial cached scopes ordered by ``last_read_at DESC``.
    2. Active cached scopes whose ``watermark_captured_at`` is older than 6 hours,
       stopping permanently once ``market_is_settled_past_grace`` becomes True.
    3. Uncached top open markets ranked by ``how_big_is_this(..., kind="market")``
       (venue volume + distinct source count, ``#11937``) for ``market:h4320`` +
       top outcome ``outcome:{oid}:h4320``.
    """
    now_utc = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    refresh_cutoff = now_utc - timedelta(hours=REFRESH_AGE_HOURS)
    resp_refresh_cutoff = now_utc - timedelta(seconds=RESPONSE_CACHE_REFRESH_SECONDS)

    candidates: list[tuple[int, str]] = []
    seen: set[tuple[int, str]] = set()

    def _add(mid: int, skey: str) -> None:
        key = (int(mid), str(skey))
        if key not in seen:
            seen.add(key)
            candidates.append(key)

    # The stored charts themselves stay on disk: only their small columns decide.
    cached_rows = (
        await db.execute(
            select(FuturesChartCache, FuturesMarket)
            .options(
                defer(FuturesChartCache.rows_zlib), defer(FuturesChartCache.carry_state_zlib)
            )
            .join(FuturesMarket, FuturesMarket.id == FuturesChartCache.market_id)
            .order_by(FuturesChartCache.last_read_at.desc())
            .limit(400)
        )
    ).all()

    # Pass 1: dirty / incomplete non-failed rows.
    for cache_row, market in cached_rows:
        if cache_row.fill_status == "failed" and not cache_row.dirty:
            continue
        if cache_row.dirty or cache_row.fill_status in ("pending", "filling", "partial"):
            _add(cache_row.market_id, cache_row.scope_key)
            if len(candidates) >= limit:
                return candidates

    # Pass 2: active stale cached rows (never re-refresh settled markets >24h after watermark).
    for cache_row, market in cached_rows:
        if cache_row.fill_status != "ready":
            continue
        is_resp = str(cache_row.scope_key or "").startswith("resp:")
        ref_ts = cache_row.built_at if is_resp else cache_row.watermark_captured_at
        if market_is_settled_past_grace(market, ref_ts, now=now_utc):
            continue
        cutoff_for_row = resp_refresh_cutoff if is_resp else refresh_cutoff
        if ref_ts is None or ensure_utc(ref_ts) < cutoff_for_row:
            _add(cache_row.market_id, cache_row.scope_key)
            if len(candidates) >= limit:
                return candidates

    # Pass 3: top uncached open markets by stored size score (#11937).
    open_markets = (
        await db.execute(
            select(FuturesMarket)
            .where(FuturesMarket.status == "open")
            .order_by(
                func.coalesce(FuturesMarket.volume, 0).desc(),
                func.coalesce(FuturesMarket.volume_24h, 0).desc(),
                FuturesMarket.id.asc(),
            )
            .limit(PREWARM_TOP_MARKETS_LIMIT * 2)
        )
    ).scalars().all()

    group_keys = sorted({m.canonical_market_key for m in open_markets if m.canonical_market_key})
    source_counts: dict[str, int] = {}
    if group_keys:
        sc_rows = (
            await db.execute(
                select(
                    FuturesMarket.canonical_market_key,
                    func.count(func.distinct(FuturesMarket.source)),
                )
                .where(FuturesMarket.canonical_market_key.in_(group_keys))
                .group_by(FuturesMarket.canonical_market_key)
            )
        ).all()
        source_counts = {str(k): int(cnt or 1) for k, cnt in sc_rows if k}

    scored_markets = sorted(
        open_markets,
        key=lambda m: how_big_is_this(
            MarketSizeSignals(
                volume=m.volume,
                volume_24h=m.volume_24h,
                source_count=source_counts.get(m.canonical_market_key or "", 1),
            ),
            kind="market",
        ),
        reverse=True,
    )[:PREWARM_TOP_MARKETS_LIMIT]

    if scored_markets:
        top_ids = [m.id for m in scored_markets]
        existing_top_keys = {
            (int(mid), str(skey))
            for mid, skey in (
                await db.execute(
                    select(FuturesChartCache.market_id, FuturesChartCache.scope_key).where(
                        FuturesChartCache.market_id.in_(top_ids)
                    )
                )
            ).all()
        }
        top_leader_rows = (
            await db.execute(
                select(FuturesOutcome.market_id, FuturesOutcome.id)
                .where(FuturesOutcome.market_id.in_(top_ids))
                .order_by(
                    FuturesOutcome.market_id.asc(),
                    func.coalesce(FuturesOutcome.current_probability, 0).desc(),
                    FuturesOutcome.id.asc(),
                )
            )
        ).all()
        leader_by_market: dict[int, int] = {}
        count_by_market: dict[int, int] = {}
        for mid, oid in top_leader_rows:
            imid = int(mid)
            count_by_market[imid] = count_by_market.get(imid, 0) + 1
            if imid not in leader_by_market:
                leader_by_market[imid] = int(oid)

        large_resp_prewarmed = 0
        for m in scored_markets:
            mskey = market_scope_key(hours=4320, full_range=False)
            if (m.id, mskey) not in existing_top_keys:
                _add(m.id, mskey)
            if m.id in leader_by_market:
                oskey = single_outcome_scope_key(leader_by_market[m.id], 4320)
                if (m.id, oskey) not in existing_top_keys:
                    _add(m.id, oskey)
            if (
                large_resp_prewarmed < PREWARM_TOP_LARGE_RESPONSES
                and count_by_market.get(m.id, 0) >= LARGE_CHART_FULL_RANGE_OUTCOME_THRESHOLD
            ):
                large_resp_prewarmed += 1
                from app.utils.registered_futures_pairs import get_registered_futures_pair

                is_registered_pair = get_registered_futures_pair(m.id) is not None
                for rk, h_val, fr_flag, tn_val in PREWARM_RESPONSE_SPECS:
                    eff_rk = "reghist" if (rk == "hist" and is_registered_pair) else rk
                    rskey = response_scope_key(
                        eff_rk, hours=h_val, full_range=fr_flag, top_n=tn_val
                    )
                    if (m.id, rskey) not in existing_top_keys:
                        _add(m.id, rskey)
                    if eff_rk == "reghist":
                        raw_skey = response_scope_key(
                            "hist", hours=h_val, full_range=fr_flag, top_n=tn_val
                        )
                        if (m.id, raw_skey) not in existing_top_keys:
                            _add(m.id, raw_skey)
            if len(candidates) >= limit:
                return candidates[:limit]

    # Call 121 #3: pre-build ahead of readers for large open markets opened in the
    # last 7 days and pinned futures markets (`UserPin`) via DB-side JOIN/HAVING/LIMIT.
    if len(candidates) < limit:
        open_status = "open"
        recent_cutoff = now_utc - timedelta(days=7)
        recent_limit = max(limit * 2, PREWARM_TOP_LARGE_RESPONSES * 2)
        large_extra: list[int] = []
        seen_extra: set[int] = set()

        recent_large_rows = (
            await db.execute(
                select(FuturesMarket.id)
                .join(FuturesOutcome, FuturesOutcome.market_id == FuturesMarket.id)
                .where(
                    FuturesMarket.status == open_status,
                    FuturesMarket.created_at >= recent_cutoff,
                )
                .group_by(FuturesMarket.id)
                .having(
                    func.count(FuturesOutcome.id)
                    >= LARGE_CHART_FULL_RANGE_OUTCOME_THRESHOLD
                )
                .order_by(func.count(FuturesOutcome.id).desc(), FuturesMarket.id.desc())
                .limit(recent_limit)
            )
        ).all()
        for r in recent_large_rows:
            if r and r[0] is not None:
                mid = int(r[0])
                if mid not in seen_extra:
                    seen_extra.add(mid)
                    large_extra.append(mid)

        try:
            from app.models.models import UserPin

            pin_large_stmt = (
                select(FuturesMarket.id)
                .join(UserPin, UserPin.target_id == FuturesMarket.id)
                .join(FuturesOutcome, FuturesOutcome.market_id == FuturesMarket.id)
                .where(
                    UserPin.pin_type == "future",
                    FuturesMarket.status == open_status,
                )
                .group_by(FuturesMarket.id)
                .having(
                    func.count(FuturesOutcome.id)
                    >= LARGE_CHART_FULL_RANGE_OUTCOME_THRESHOLD
                )
                .order_by(func.count(FuturesOutcome.id).desc(), FuturesMarket.id.desc())
                .limit(recent_limit)
            )
            if hasattr(db, "begin_nested"):
                async with db.begin_nested():
                    pin_rows = (await db.execute(pin_large_stmt)).all()
            else:
                pin_rows = (await db.execute(pin_large_stmt)).all()
            for r in pin_rows:
                if r and r[0] is not None:
                    mid = int(r[0])
                    if mid not in seen_extra:
                        seen_extra.add(mid)
                        large_extra.append(mid)
        except Exception as exc:  # noqa: BLE001 — optional in slim test fixtures without user_pins
            logger.warning(
                "futures_chart_cache: user_pins prewarm query failed (%s)",
                type(exc).__name__,
            )

        large_extra = large_extra[:recent_limit]
        if large_extra:
            existing_extra_keys = {
                (int(mid), str(skey))
                for mid, skey in (
                    await db.execute(
                        select(FuturesChartCache.market_id, FuturesChartCache.scope_key).where(
                            FuturesChartCache.market_id.in_(large_extra),
                            FuturesChartCache.scope_key.startswith("resp:"),
                        )
                    )
                ).all()
            }
            from app.utils.registered_futures_pairs import get_registered_futures_pair

            for mid in large_extra:
                is_registered_pair = get_registered_futures_pair(mid) is not None
                for rk, h_val, fr_flag, tn_val in PREWARM_EXTRA_RESPONSE_SPECS:
                    eff_rk = "reghist" if (rk == "hist" and is_registered_pair) else rk
                    rskey = response_scope_key(
                        eff_rk, hours=h_val, full_range=fr_flag, top_n=tn_val
                    )
                    if (mid, rskey) not in existing_extra_keys:
                        _add(mid, rskey)
                    if eff_rk == "reghist":
                        raw_skey = response_scope_key(
                            "hist", hours=h_val, full_range=fr_flag, top_n=tn_val
                        )
                        if (mid, raw_skey) not in existing_extra_keys:
                            _add(mid, raw_skey)
                if len(candidates) >= limit:
                    return candidates[:limit]

    return candidates[:limit]


async def _compute_prefix_fold_signature(
    db: AsyncSession,
    *,
    outcome_ids: Sequence[int],
    prefix_start: datetime | None,
    prefix_end: datetime,
    straddling: bool = True,
) -> tuple[int, int, int, int, int]:
    """Return a deterministic integer signature of rows & folded keepers in a prefix.

    Any post-cache ``retention.py`` collapse (without a dirty mark) changes at least
    one counter or timestamp sum in ``[prefix_start, prefix_end)`` so refresh can
    bring the stored chart back timestamp-for-timestamp with live (Condition 3).

    Five plain sums, so two ranges that touch add up. ``straddling=False`` leaves out keepers
    that began before ``prefix_start``: the range before it has counted them.
    """
    oids = sorted({int(oid) for oid in outcome_ids if oid is not None})
    if not oids:
        return (0, 0, 0, 0, 0)
    end_utc = ensure_utc(prefix_end)
    start_utc = ensure_utc(prefix_start) if prefix_start is not None else None

    if session_is_postgres(db):
        params: dict[str, Any] = {"oids": oids, "prefix_end": end_utc}
        start_clause = ""
        if start_utc is not None:
            params["prefix_start"] = start_utc
            start_clause = (
                " AND (captured_at >= :prefix_start"
                " OR (COALESCE(reading_count, 1) > 1"
                " AND valid_until IS NOT NULL"
                " AND valid_until >= :prefix_start))"
                if straddling
                else " AND captured_at >= :prefix_start"
            )
        sql = text(
            "SELECT"
            " COUNT(*)::bigint,"
            " COALESCE(SUM(CASE WHEN COALESCE(reading_count, 1) > 1 THEN 1 ELSE 0 END), 0)::bigint,"
            " COALESCE(SUM(COALESCE(reading_count, 1)), 0)::bigint,"
            " COALESCE(SUM(CASE WHEN COALESCE(reading_count, 1) > 1 THEN id ELSE 0 END), 0)::bigint,"
            " COALESCE(SUM(CASE WHEN COALESCE(reading_count, 1) > 1 AND valid_until IS NOT NULL"
            " THEN FLOOR(EXTRACT(EPOCH FROM valid_until))::bigint ELSE 0 END), 0)::bigint"
            " FROM futures_odds_snapshots"
            " WHERE outcome_id = ANY(:oids)"
            " AND captured_at < :prefix_end"
            " AND probability IS NOT NULL"
            f"{start_clause}"
        )
        row = (await db.execute(sql, params)).first()
        if row is None:
            return (0, 0, 0, 0, 0)
        return tuple(int(v or 0) for v in row[:5])

    rows = (
        await db.execute(
            select(
                FuturesOddsSnapshot.id,
                FuturesOddsSnapshot.captured_at,
                FuturesOddsSnapshot.reading_count,
                FuturesOddsSnapshot.valid_until,
            ).where(
                FuturesOddsSnapshot.outcome_id.in_(oids),
                FuturesOddsSnapshot.captured_at < end_utc,
                FuturesOddsSnapshot.probability.is_not(None),
            )
        )
    ).all()
    total = 0
    folded = 0
    sum_rc = 0
    sum_folded_id = 0
    sum_vu_s = 0
    for rid, cap_at, rc_raw, vu_raw in rows:
        cap_utc = ensure_utc(cap_at)
        rc = max(1, int(rc_raw or 1))
        vu_utc = ensure_utc(vu_raw) if vu_raw is not None else None
        if start_utc is not None:
            in_left_fold = straddling and rc > 1 and vu_utc is not None and vu_utc >= start_utc
            if cap_utc < start_utc and not in_left_fold:
                continue
        total += 1
        sum_rc += rc
        if rc > 1:
            folded += 1
            sum_folded_id += int(rid or 0)
            if vu_utc is not None:
                sum_vu_s += int(vu_utc.timestamp())
    return (total, folded, sum_rc, sum_folded_id, sum_vu_s)


async def _prefix_fold_signature_in_time(
    db: AsyncSession,
    *,
    outcome_ids: Sequence[int],
    prefix_start: datetime | None,
    prefix_end: datetime,
    straddling: bool = True,
) -> tuple[int, ...] | None:
    """The prefix signature under its own short limit, or ``None`` when that ran out.

    SAVEPOINT, ``SET LOCAL statement_timeout``, the read, ROLLBACK TO SAVEPOINT. The read writes
    nothing, so the savepoint is always rolled back and never released: only a rollback gives
    the caller its own statement limit back, and after a cancelled statement it is what leaves
    the caller's transaction, and the chart it is about to store, usable.
    """
    savepoint = await db.begin_nested() if session_is_postgres(db) else None
    try:
        if savepoint is not None:
            await db.execute(
                text(f"SET LOCAL statement_timeout = {int(SIGNATURE_STATEMENT_TIMEOUT_MS)}")
            )
        return await _compute_prefix_fold_signature(
            db,
            outcome_ids=outcome_ids,
            prefix_start=prefix_start,
            prefix_end=prefix_end,
            straddling=straddling,
        )
    except Exception as exc:
        if not is_statement_timeout(exc):
            raise
        return None
    finally:
        if savepoint is not None:
            await savepoint.rollback()


async def _select_out_of_step_cache_scopes(
    db: AsyncSession,
    *,
    limit: int = 400,
    deadline: float | None = None,
    tally: dict[str, list[tuple[int, str]]] | None = None,
) -> list[tuple[int, str]]:
    """Find ready, non-dirty cached charts whose prefix ``fold_sig`` drifted or blob is corrupt.

    Stops at ``deadline`` (``time.monotonic()``). ``tally`` receives the charts it ``compared``,
    the ones ``too_slow`` to sign and the ones it did ``not_reach``, so an unfinished pass can
    never read as "nothing is out of step".
    """
    tally = tally if tally is not None else {}
    compared = tally.setdefault("compared", [])
    too_slow = tally.setdefault("too_slow", [])
    not_reached = tally.setdefault("not_reached", [])
    byte_len_fn = func.octet_length if session_is_postgres(db) else func.length
    ready_rows = (
        await db.execute(
            select(
                FuturesChartCache.market_id,
                FuturesChartCache.scope_key,
                FuturesChartCache.window_cutoff,
                FuturesChartCache.tail_from,
                FuturesChartCache.fold_sig_text,
                byte_len_fn(FuturesChartCache.rows_zlib),
                func.substr(FuturesChartCache.rows_zlib, 1, 2),
            )
            .where(
                FuturesChartCache.fill_status == "ready",
                FuturesChartCache.dirty.is_(False),
                FuturesChartCache.tail_from.is_not(None),
                ~FuturesChartCache.scope_key.startswith("resp:"),
                func.coalesce(FuturesChartCache.fold_sig_text, "") != FOLD_SIG_TOO_SLOW,
                func.coalesce(FuturesChartCache.last_fill_error, "") != OUT_OF_STEP_MARK,
            )
            .order_by(FuturesChartCache.last_read_at.desc())
            .limit(limit)
        )
    ).all()
    if not ready_rows:
        return []

    market_ids = sorted({int(r[0]) for r in ready_rows})
    oid_rows = (
        await db.execute(
            select(FuturesOutcome.market_id, FuturesOutcome.id).where(
                FuturesOutcome.market_id.in_(market_ids)
            )
        )
    ).all()
    oids_by_market: dict[int, list[int]] = {}
    for mid, oid in oid_rows:
        oids_by_market.setdefault(int(mid), []).append(int(oid))
    for mid in oids_by_market:
        oids_by_market[mid].sort()

    sig_cache: dict[tuple[int, datetime | None, datetime], tuple[int, ...] | None] = {}
    drifted: list[tuple[int, str]] = []
    for mid_raw, skey_raw, win_cut, tail_from_val, fold_sig_raw, blob_len_raw, hdr_raw in ready_rows:
        mid = int(mid_raw)
        skey = str(skey_raw)
        if deadline is not None and time.monotonic() >= deadline:
            not_reached.append((mid, skey))
            continue
        blob_len = int(blob_len_raw or 0)
        if not _looks_like_zlib_header(hdr_raw, blob_len):
            logger.error(
                "futures_chart_cache: corrupt/unreadable rows_zlib detected in maintenance "
                "market=%s scope=%s blob_len=%s; scheduling rebuild",
                mid,
                skey,
                blob_len,
            )
            drifted.append((mid, skey))
            continue

        stored_sig = _parse_fold_sig(fold_sig_raw)
        if stored_sig is None:
            blob_val = (
                await db.execute(
                    select(FuturesChartCache.rows_zlib).where(
                        FuturesChartCache.market_id == mid,
                        FuturesChartCache.scope_key == skey,
                    )
                )
            ).scalar_one_or_none()
            try:
                payload = decode_cached_rows_payload(blob_val)
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "futures_chart_cache: corrupt/unreadable rows_zlib detected in maintenance "
                    "market=%s scope=%s (%s); scheduling rebuild",
                    mid,
                    skey,
                    exc,
                )
                drifted.append((mid, skey))
                continue
            stored_sig = tuple(payload.fold_sig) if payload.fold_sig is not None else None

        if stored_sig is None or tail_from_val is None:
            continue
        try:
            parsed = parse_scope_key(skey)
        except ValueError:
            continue
        if parsed.scope_type == "response":
            continue
        prefix_start = None if parsed.full_range else _signed_range_start(fold_sig_raw, win_cut)
        prefix_end = ensure_utc(tail_from_val)
        sig_key = (mid, prefix_start, prefix_end)
        if sig_key not in sig_cache:
            sig_cache[sig_key] = await _prefix_fold_signature_in_time(
                db,
                outcome_ids=oids_by_market.get(mid, ()),
                prefix_start=prefix_start,
                prefix_end=prefix_end,
            )
        live_sig = sig_cache[sig_key]
        if live_sig is None:
            too_slow.append((mid, skey))
            continue
        compared.append((mid, skey))
        if tuple(live_sig) != tuple(stored_sig):
            drifted.append((mid, skey))
    return drifted


async def _set_on_ready_scopes(
    db: AsyncSession, scopes: Sequence[tuple[int, str]], **values: Any
) -> None:
    """Note something on stored charts without taking them away from readers."""
    from sqlalchemy import tuple_

    for start in range(0, len(scopes), 200):
        await db.execute(
            update(FuturesChartCache)
            .where(
                tuple_(FuturesChartCache.market_id, FuturesChartCache.scope_key).in_(
                    list(scopes[start : start + 200])
                ),
                FuturesChartCache.fill_status == "ready",
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )


async def _scopes_marked_out_of_step(db: AsyncSession) -> list[tuple[int, str]]:
    """Charts the last comparison marked and no build has replaced yet, last read first."""
    rows = (
        await db.execute(
            select(FuturesChartCache.market_id, FuturesChartCache.scope_key)
            .where(FuturesChartCache.last_fill_error == OUT_OF_STEP_MARK)
            .order_by(FuturesChartCache.last_read_at.desc())
        )
    ).all()
    return [(int(mid), str(skey)) for mid, skey in rows]


async def _run_fold_check(db: AsyncSession, *, deadline: float) -> dict[str, Any]:
    """Compare stored charts with the live readings until ``deadline`` and mark what differs."""
    if session_is_postgres(db):
        # Every other read of the comparison is small, and is held to the same limit.
        await db.execute(
            text(f"SET LOCAL statement_timeout = {int(SIGNATURE_STATEMENT_TIMEOUT_MS)}")
        )
    tally: dict[str, list[tuple[int, str]]] = {}
    out_of_step = await _select_out_of_step_cache_scopes(db, deadline=deadline, tally=tally)
    await _set_on_ready_scopes(db, out_of_step, last_fill_error=OUT_OF_STEP_MARK)
    await _set_on_ready_scopes(db, tally["too_slow"], fold_sig_text=FOLD_SIG_TOO_SLOW)
    await db.commit()
    return {
        "fold_check": "out_of_time" if tally["not_reached"] else "finished",
        "charts_found_out_of_step": len(out_of_step),
        "charts_compared": len(tally["compared"]),
        "charts_too_slow_to_compare": len(tally["too_slow"]),
        "charts_not_reached": len(tally["not_reached"]),
    }


async def maintain_futures_chart_cache_async(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    max_fills: int = BEAT_MAX_FILLS_PER_RUN,
    soft_deadline_seconds: float = BEAT_SOFT_DEADLINE_SECONDS,
    max_db_seconds: float = BEAT_MAX_DB_SECONDS,
    force_prune: bool = False,
    force_fold_check: bool = False,
) -> dict[str, Any]:
    """Single 30-min beat coordinator: refreshes, pre-builds and rebuilds, the 24h prune, and last
    of all the once-a-day comparison with the live readings (``_run_fold_check``)."""
    if not is_chart_cache_enabled():
        logger.info("futures_chart_cache kill switch active; skipping beat maintenance")
        return {
            "terminal": "complete",
            "status": "ok",
            "disabled": True,
            "fills_started": 0,
            "fills_finished": 0,
            "charts_brought_back_in_step": 0,
            "charts_found_out_of_step": 0,
            "slices_completed": 0,
            "fills_timed_out": 0,
            "scopes_failed_after_3_tries": 0,
            "db_statement_seconds": 0.0,
            "elapsed_seconds": 0.0,
            "pruned_rows": 0,
            "table_rows": 0,
            "table_bytes": 0,
        }
    t0 = time.monotonic()
    now_utc = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    await flush_recorded_chart_cache_reads(db)
    marked_scopes = await _scopes_marked_out_of_step(db)
    marked_key_set = set(marked_scopes)
    candidates = await select_futures_chart_cache_candidates(db, now=now_utc, limit=max_fills)
    # Refreshes and pre-builds go first. Marked charts are still being served, so they follow,
    # with up to half of the run kept for them so that neither kind can starve the other.
    candidate_key_set = set(candidates)
    rebuilds = [key for key in marked_scopes if key not in candidate_key_set][: max_fills // 2]
    ordered_jobs: list[tuple[int, str, bool]] = [
        (mid, skey, (mid, skey) in marked_key_set)
        for mid, skey in [*candidates[: max_fills - len(rebuilds)], *rebuilds]
    ]

    fills_started = 0
    fills_finished = 0
    fills_errored = 0
    charts_brought_back_in_step = 0
    slices_completed = 0
    fills_timed_out = 0
    scopes_failed_after_3_tries = 0
    db_statement_seconds = 0.0
    had_partial_or_budget_stop = False

    for mid, skey, force_rebuild in ordered_jobs:
        remaining_wall_s = soft_deadline_seconds - (time.monotonic() - t0)
        if remaining_wall_s < 10.0 or db_statement_seconds >= max_db_seconds:
            had_partial_or_budget_stop = True
            break
        fills_started += 1
        try:
            res = await fill_futures_chart_cache_scope_async(
                db,
                mid,
                skey,
                now=now_utc,
                force_full_rebuild=force_rebuild,
                max_elapsed_seconds=max(5.0, remaining_wall_s - 2.0),
            )
        except Exception:  # one chart never ends the run (gotcha 42)
            await db.rollback()
            logger.exception(
                "maintain_futures_chart_cache: build failed market=%s scope=%s", mid, skey
            )
            fills_errored += 1
            had_partial_or_budget_stop = True
            continue
        slices_completed += int(res.get("slices_completed") or 0)
        fills_timed_out += int(res.get("fills_timed_out") or 0)
        scopes_failed_after_3_tries += int(res.get("scopes_failed_after_3_tries") or 0)
        db_statement_seconds += float(res.get("db_statement_seconds") or 0.0)
        if res.get("terminal") == "complete":
            fills_finished += 1
            if force_rebuild:
                charts_brought_back_in_step += 1
        else:
            had_partial_or_budget_stop = True

    evicted_cache_rows = 0
    if _should_run_daily_prune(now_utc, force_prune=force_prune):
        prune_stats = await enforce_futures_chart_cache_limits(db, now=now_utc)
        evicted_cache_rows = prune_stats["evicted_cache_rows"]
        table_rows = prune_stats["table_rows"]
        table_bytes = prune_stats["table_bytes"]
    else:
        byte_len_fn = func.octet_length if session_is_postgres(db) else func.length
        counts_row = (
            await db.execute(
                select(
                    func.count(FuturesChartCache.market_id),
                    func.coalesce(
                        func.sum(
                            byte_len_fn(FuturesChartCache.rows_zlib)
                            + func.coalesce(byte_len_fn(FuturesChartCache.carry_state_zlib), 0)
                        ),
                        0,
                    ),
                )
            )
        ).first()
        table_rows = int(counts_row[0] or 0) if counts_row else 0
        table_bytes = int(counts_row[1] or 0) if counts_row else 0

    standing_failed_scopes = int(
        (
            await db.execute(
                select(func.count(FuturesChartCache.market_id)).where(
                    FuturesChartCache.fill_status == "failed"
                )
            )
        ).scalar_one()
        or 0
    )
    standing_failed_samples: list[dict[str, Any]] = []
    if standing_failed_scopes > 0:
        failed_sample_rows = (
            await db.execute(
                select(
                    FuturesChartCache.market_id,
                    FuturesChartCache.scope_key,
                    FuturesChartCache.last_fill_error,
                )
                .where(FuturesChartCache.fill_status == "failed")
                .order_by(
                    FuturesChartCache.market_id.asc(),
                    FuturesChartCache.scope_key.asc(),
                )
                .limit(5)
            )
        ).all()
        standing_failed_samples = [
            {
                "market_id": int(r[0]),
                "scope_key": str(r[1]),
                "last_error": str(r[2] or "")[:80],
            }
            for r in failed_sample_rows
        ]
        logger.error(
            "futures_chart_cache: %d scope(s) in standing failed state (fail_streak >= %d) sample=%s",
            standing_failed_scopes,
            MAX_FAIL_STREAK,
            standing_failed_samples,
        )

    # Last, and only with time in hand: whatever it costs, the charts above are already built.
    fold_check: dict[str, Any] = {"fold_check": "not_due", "charts_found_out_of_step": 0}
    t_check0 = time.monotonic()
    check_deadline = min(t_check0 + FOLD_CHECK_MAX_SECONDS, t0 + BEAT_LAST_WORK_SECONDS)
    if check_deadline - t_check0 < SIGNATURE_STATEMENT_TIMEOUT_MS / 1000.0:
        fold_check["fold_check"] = "no_time_left"
    elif _should_run_daily_fold_check(now_utc, force_fold_check=force_fold_check):
        try:
            fold_check = await _run_fold_check(db, deadline=check_deadline)
        except Exception:  # the charts are built, and the summary below still says so
            await db.rollback()
            logger.exception("maintain_futures_chart_cache: comparison failed")
            fold_check["fold_check"] = "failed"

    if fills_started > 0 and fills_finished == 0 and (
        scopes_failed_after_3_tries > 0 or fills_errored == fills_started
    ):
        terminal = "failed"
        status = "failed"
    elif (
        had_partial_or_budget_stop
        or scopes_failed_after_3_tries > 0
        or standing_failed_scopes > 0
    ):
        terminal = "partial"
        status = "partial"
    else:
        terminal = "complete"
        status = "ok"

    summary = {
        "terminal": terminal,
        "status": status,
        "fills_started": fills_started,
        "fills_finished": fills_finished,
        "charts_brought_back_in_step": charts_brought_back_in_step,
        "slices_completed": slices_completed,
        "fills_timed_out": fills_timed_out,
        "scopes_failed_after_3_tries": scopes_failed_after_3_tries,
        "fills_errored": fills_errored,
        **fold_check,
        "standing_failed_scopes": standing_failed_scopes,
        "standing_failed_samples": standing_failed_samples,
        "evicted_cache_rows": evicted_cache_rows,
        "db_statement_seconds": round(db_statement_seconds, 3),
        "table_rows": table_rows,
        "table_bytes": table_bytes,
    }
    logger.info("maintain_futures_chart_cache: %s", summary)
    return summary
