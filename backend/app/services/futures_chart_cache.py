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

import hashlib
import json
import logging
import time
import zlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesChartCache, FuturesMarket, FuturesOutcome, FuturesOddsSnapshot
from app.utils.folded_futures_snapshots import (
    FoldedSnapshotPoint,
    expand_folded_snapshot_rows,
    fetch_straddling_folded_rows,
    is_folded_confirmed_row,
)
from app.utils.futures_single_outcome_history import (
    _FOLDED_STEP_CAP_SECONDS,
    _LATEST_FIELD_ROW_SQL,
    _MAX_FIELD_TS_SQL,
    _NON_EXCLUSIVE_TARGET_DENSE_SQL,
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
MAX_SINGLE_ROW_ZLIB_BYTES = 4 * 1024 * 1024    # 4 MiB safety cap per cached scope
MAX_MARKET_SCOPE_ROWS = 250_000
EVICTION_MAX_IDLE_DAYS = 30

# Staleness, refresh & stopping bounds.
STALE_BYPASS_HOURS = 48
REFRESH_AGE_HOURS = 6
RESOLVED_STOP_AFTER_HOURS = 24
WINDOW_LEFT_CUSHION_HOURS = 12

# Resumable slice walker bounds.
SLICE_STATEMENT_TIMEOUT_MS = 15_000
SLICE_DAYS_SEQUENCE: tuple[int, ...] = (14, 7, 3, 1)
MAX_FAIL_STREAK = 3

# Background task & Redis dedup settings.
ENQUEUE_LOCK_TTL_SECONDS = 600
READER_LAST_READ_TOUCH_MIN_AGE = timedelta(minutes=5)
BEAT_MAX_FILLS_PER_RUN = 20
BEAT_SOFT_DEADLINE_SECONDS = 150.0
BEAT_MAX_DB_SECONDS = 120.0
DAILY_PRUNE_INTERVAL_SECONDS = 86_400
PREWARM_TOP_MARKETS_LIMIT = 100
_LAST_PRUNE_REDIS_KEY = "futures_chart_cache:last_prune_ts"
_LAST_READ_HASH_REDIS_KEY = "futures_chart_cache:last_read_touches"
_READ_TOUCH_THROTTLE_FMT = "futures_chart_cache:read_touch:{market_id}:{scope_key}"
_FILL_LOCK_KEY_FMT = "futures_chart_cache:fill_lock:{market_id}:{scope_key}"


@dataclass(frozen=True, slots=True)
class ParsedScope:
    """Decoded structured scope parsed from ``futures_chart_cache.scope_key``."""

    scope_type: str  # "outcome" | "market"
    outcome_id: int | None
    hours: int | None
    full_range: bool


@dataclass(slots=True)
class CachedRowsPayload:
    """Unpacked cached prefix payload from ``futures_chart_cache.rows_zlib``."""

    dense_mode: bool
    bucket_sec: int
    rows: list[FoldedSnapshotPoint]
    target_timestamps: list[datetime]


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


def parse_scope_key(scope_key: str) -> ParsedScope:
    """Parse ``outcome:{oid}:h{hours}``, ``market:h{hours}``, or ``market:full``."""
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


def encode_cached_rows_payload(
    rows: Sequence[Any] | Iterable[Any],
    *,
    dense_mode: bool = False,
    bucket_sec: int = 3600,
    target_timestamps: Iterable[datetime] = (),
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
    doc = {
        "v": CHART_CACHE_SCHEMA_VERSION,
        "dense_mode": bool(dense_mode),
        "bucket_sec": int(bucket_sec),
        "rows": encoded_rows,
        "target_ts_us": ts_us,
    }
    return zlib.compress(
        json.dumps(doc, separators=(",", ":")).encode("utf-8"),
        level=6,
    )


def decode_cached_rows_payload(blob: bytes | None) -> CachedRowsPayload:
    """Deserialize ``rows_zlib`` back into ``FoldedSnapshotPoint`` instances."""
    if not blob:
        return CachedRowsPayload(
            dense_mode=False,
            bucket_sec=3600,
            rows=[],
            target_timestamps=[],
        )
    doc = json.loads(zlib.decompress(blob).decode("utf-8"))
    rows = [_tuple_to_point(raw) for raw in (doc.get("rows") or ())]
    target_ts = [us_to_dt(int(us)) for us in (doc.get("target_ts_us") or ())]
    return CachedRowsPayload(
        dense_mode=bool(doc.get("dense_mode")),
        bucket_sec=max(1, int(doc.get("bucket_sec") or 3600)),
        rows=rows,
        target_timestamps=target_ts,
    )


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


def _merge_prefix_and_tail_rows(
    prefix_rows: Sequence[Any],
    live_rows: Sequence[Any],
    straddling_rows: Sequence[Any],
) -> list[Any]:
    """Merge cached prefix with live tail/straddling, preferring live metadata on same ``id``."""
    by_key: dict[tuple[datetime, int, int, str], Any] = {}
    live_by_id: dict[int, Any] = {}
    for row in (*live_rows, *straddling_rows):
        rid = int(getattr(row, "id", 0) or 0)
        if rid > 0:
            live_by_id[rid] = row
        key = (ensure_utc(row.captured_at), rid, int(row.outcome_id), str(getattr(row, "bookmaker", "") or ""))
        by_key[key] = row

    for row in prefix_rows:
        rid = int(getattr(row, "id", 0) or 0)
        if rid > 0 and rid in live_by_id:
            # Skip older pre-fold metadata if a newer live row with the same id exists.
            continue
        key = (ensure_utc(row.captured_at), rid, int(row.outcome_id), str(getattr(row, "bookmaker", "") or ""))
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
_SEEDED_DENSE_SLICE_SQL = text(
    """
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
        SELECT outcome_id, bookmaker, captured_at, probability, yes_bid, id, is_seed FROM seed_rows
        UNION ALL
        SELECT outcome_id, bookmaker, captured_at, probability, yes_bid, id, is_seed FROM slice_rows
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
            ) AS prev_p
        FROM combined_for_field
    ),
    running_field AS (
        SELECT
            outcome_id,
            captured_at,
            probability,
            yes_bid,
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
            field_sum,
            probability / NULLIF(field_sum, 0.0) AS ratio,
            CASE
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
            avg(ratio) AS avg_ratio,
            avg(est_printed) AS avg_est_printed,
            avg(est_printed) FILTER (WHERE yes_bid IS NULL OR yes_bid > 0) AS sup_avg_est_printed,
            max(field_sum) AS max_field_sum,
            min(field_sum) AS min_field_sum
        FROM target_with_field
        GROUP BY captured_at
    ),
    kept_ts AS MATERIALIZED (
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
            SELECT unnest(ARRAY[
                (array_agg(captured_at ORDER BY max_p DESC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY min_p ASC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY sup_max_p DESC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY sup_min_p ASC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY avg_ratio DESC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY avg_ratio ASC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY max_field_sum DESC NULLS LAST, captured_at ASC))[1],
                (array_agg(captured_at ORDER BY min_field_sum ASC NULLS LAST, captured_at ASC))[1]
            ]) AS ts
            FROM per_instant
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
    thresholds AS MATERIALIZED (
        SELECT
            array_agg(ts + interval '1 microsecond' ORDER BY ts ASC) AS arr,
            array_agg(ts ORDER BY ts ASC) AS ts_arr,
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
            (r.captured_at = ANY(th.ts_arr)) AS is_target_ts,
            r.valid_until,
            r.reading_count,
            FALSE AS is_carry_update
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
            TRUE AS is_carry_update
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

    if oids:
        res = await db.execute(
            select(FuturesOutcome.market_id).where(FuturesOutcome.id.in_(oids)).distinct()
        )
        rows = res.all() if hasattr(res, "all") else (res.fetchall() if hasattr(res, "fetchall") else ())
        mids.update(int(row[0]) for row in rows if row and row[0] is not None)

    if not mids:
        return 0

    clean_mids = sorted(mids)
    # Inspect existing cached rows inside an optional savepoint so pre-migration
    # deploys or minimal-schema PG tests lacking `futures_chart_cache` degrade
    # safely without aborting the outer writer transaction.
    try:
        if hasattr(db, "begin_nested"):
            async with db.begin_nested():
                res_existing = await db.execute(
                    select(FuturesChartCache).where(FuturesChartCache.market_id.in_(clean_mids))
                )
        else:
            res_existing = await db.execute(
                select(FuturesChartCache).where(FuturesChartCache.market_id.in_(clean_mids))
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug("futures_chart_cache dirty mark skipped (%s)", exc)
        return 0

    existing = res_existing.scalars().all() if hasattr(res_existing, "scalars") else ()
    if not existing:
        return 0

    earliest_utc = ensure_utc(earliest_ts) if earliest_ts is not None else None
    updated_count = 0
    for row in existing:
        # If the historical write landed strictly at/after tail_from on an already-ready
        # clean row, live tail reads already cover it — unless tail_from is None or stale.
        if (
            earliest_utc is not None
            and not row.dirty
            and row.fill_status == "ready"
            and row.tail_from is not None
            and earliest_utc >= ensure_utc(row.tail_from)
        ):
            continue

        row.dirty = True
        row.fill_fail_streak = 0
        row.last_fill_error = None
        if row.fill_status == "failed":
            row.fill_status = "pending"

        if earliest_utc is None:
            row.fill_cursor_at = None
            row.watermark_captured_at = None
            row.tail_from = None
            row.carry_state_zlib = None
            row.row_count = 0
            row.rows_zlib = b""
        else:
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
                payload = decode_cached_rows_payload(row.rows_zlib)
                kept_rows = [
                    r for r in payload.rows if ensure_utc(r.captured_at) < rewind_ts
                ]
                kept_ts = [
                    ts for ts in payload.target_timestamps if ensure_utc(ts) < rewind_ts
                ]
                new_blob = encode_cached_rows_payload(
                    kept_rows,
                    dense_mode=payload.dense_mode,
                    bucket_sec=payload.bucket_sec,
                    target_timestamps=kept_ts,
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
    lock_key = _FILL_LOCK_KEY_FMT.format(market_id=int(market_id), scope_key=str(scope_key))
    try:
        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client(socket_timeout=1.5, socket_connect_timeout=1.5)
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

        get_redis_client(socket_timeout=1.5, socket_connect_timeout=1.5).delete(lock_key)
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

        rc = get_redis_client(socket_timeout=1.0, socket_connect_timeout=1.0)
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

        rc = get_redis_client(socket_timeout=1.5, socket_connect_timeout=1.5)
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


def _point_from_dense_sql_tuple(raw: Sequence[Any]) -> tuple[FoldedSnapshotPoint, bool, bool]:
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
    return point, bool(raw[9]), bool(raw[12])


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
) -> SingleOutcomeCacheReadResult:
    """Try reading cached prefix + live tail for a long single-outcome scope."""
    scope_key = single_outcome_scope_key(target_outcome_id, hours)
    fingerprint = compute_market_fingerprint(
        all_outcome_ids,
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        source=getattr(market, "source", None),
    )
    now_utc = datetime.now(timezone.utc)
    cutoff_utc = ensure_utc(cutoff)

    try:
        async with db.begin_nested():
            row = (
                await db.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == market.id,
                        FuturesChartCache.scope_key == scope_key,
                    )
                )
            ).scalar_one_or_none()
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
    payload = decode_cached_rows_payload(row.rows_zlib)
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

    me = getattr(market, "mutually_exclusive", True)
    oid_list = [int(oid) for oid in all_outcome_ids]
    live_rows: list[Any] = []
    live_target_ts: set[datetime] = set()
    straddling_rows: list[Any] = []

    if me is False:
        if payload.dense_mode and is_pg:
            res = await db.execute(
                _NON_EXCLUSIVE_TARGET_DENSE_SQL,
                {
                    "target_oid": target_outcome_id,
                    "cutoff": effective_tail,
                    "upper_bound": upper_bound,
                    "bucket_sec": payload.bucket_sec,
                },
            )
            live_rows = [_row_from_tuple(r, has_is_target=True) for r in res.all()]
            live_target_ts = {ensure_utc(r.captured_at) for r in live_rows}
        else:
            live_rows, live_target_ts = await fetch_single_outcome_window_snapshots(
                db,
                target_outcome_id=target_outcome_id,
                all_outcome_ids=oid_list,
                cutoff=effective_tail,
                hours=hours,
                mutually_exclusive=False,
            )
            if not payload.dense_mode and len(prefix_target_ts | live_target_ts) > _SINGLE_OUTCOME_DENSE_THRESHOLD:
                if enqueue_on_miss:
                    enqueue_futures_chart_cache_fill(market.id, scope_key)
                return SingleOutcomeCacheReadResult(
                    hit=False, reason="crossed_dense_threshold", field_rows=[], target_ts=set()
                )
        if is_pg:
            straddling_rows = await fetch_straddling_folded_rows(
                db, [target_outcome_id], effective_tail, live_rows
            )
            max_field_ts = (
                await db.execute(
                    _MAX_FIELD_TS_SQL,
                    {"all_oids": oid_list, "cutoff": effective_tail, "upper_bound": upper_bound},
                )
            ).scalar_one_or_none()
            if max_field_ts is not None:
                mfts = ensure_utc(max_field_ts)
                all_ts = prefix_target_ts | live_target_ts
                if not all_ts or mfts > max(all_ts):
                    latest_raw = (
                        await db.execute(
                            _LATEST_FIELD_ROW_SQL,
                            {"all_oids": oid_list, "max_ts": mfts},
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
            res = await db.execute(_SEEDED_DENSE_SLICE_SQL, sql_params)
            carry_tail_points: list[FoldedSnapshotPoint] = []
            for raw in res.all():
                pt, is_target_ts, is_carry = _point_from_dense_sql_tuple(raw)
                if is_carry:
                    carry_tail_points.append(pt)
                else:
                    live_rows.append(pt)
                    if is_target_ts:
                        live_target_ts.add(ensure_utc(pt.captured_at))
            if carry_tail_points and (prefix_target_ts or live_target_ts):
                current_max_target = max(prefix_target_ts | live_target_ts)
                max_tail_ts = max(
                    min(ensure_utc(pt.valid_until), upper_bound)
                    if (is_folded_confirmed_row(pt) and pt.valid_until is not None)
                    else ensure_utc(pt.captured_at)
                    for pt in carry_tail_points
                )
                if max_tail_ts > current_max_target:
                    live_rows.extend(carry_tail_points)
                    live_target_ts.add(max_tail_ts)
            straddling_rows = await fetch_straddling_folded_rows(
                db, oid_list, effective_tail, live_rows
            )
        else:
            live_rows, live_target_ts = await fetch_single_outcome_window_snapshots(
                db,
                target_outcome_id=target_outcome_id,
                all_outcome_ids=oid_list,
                cutoff=effective_tail,
                hours=hours,
                mutually_exclusive=me,
            )
            if not payload.dense_mode and len(prefix_target_ts | live_target_ts) > _SINGLE_OUTCOME_DENSE_THRESHOLD:
                if enqueue_on_miss:
                    enqueue_futures_chart_cache_fill(market.id, scope_key)
                return SingleOutcomeCacheReadResult(
                    hit=False, reason="crossed_dense_threshold", field_rows=[], target_ts=set()
                )
            if is_pg:
                straddling_rows = await fetch_straddling_folded_rows(
                    db, oid_list, effective_tail, live_rows
                )

    merged_rows = _merge_prefix_and_tail_rows(prefix_rows, live_rows, straddling_rows)
    merged_target_ts = prefix_target_ts | {ensure_utc(ts) for ts in live_target_ts}

    folded_step_floor = min(payload.bucket_sec, _FOLDED_STEP_CAP_SECONDS)
    if any(is_folded_confirmed_row(r) for r in merged_rows):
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
            step_floor_seconds=folded_step_floor if payload.dense_mode else None,
        )
        merged_target_ts.update(
            ensure_utc(p.captured_at)
            for p in merged_rows
            if p.outcome_id == target_outcome_id
            and ensure_utc(p.captured_at) not in non_target_raw_ts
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
    scope_key = market_scope_key(hours=hours, full_range=full_range)
    fingerprint = compute_market_fingerprint(
        all_outcome_ids,
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        source=getattr(market, "source", None),
    )
    now_utc = datetime.now(timezone.utc)
    cutoff_utc = ensure_utc(cutoff) if cutoff is not None else None

    try:
        async with db.begin_nested():
            row = (
                await db.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == market.id,
                        FuturesChartCache.scope_key == scope_key,
                    )
                )
            ).scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001
        logger.debug("futures_chart_cache market read skipped (%s)", exc)
        return MarketRowsCacheReadResult(hit=False, reason="cache_unavailable", rows=[])

    usable, reason = _cache_row_is_usable(
        row,
        fingerprint=fingerprint,
        market=market,
        request_cutoff=None if full_range else cutoff_utc,
        now_utc=now_utc,
    )
    if not usable:
        if enqueue_on_miss and (
            row is None or row.fill_status != "failed" or row.dirty or reason == "fingerprint_mismatch"
        ):
            enqueue_futures_chart_cache_fill(market.id, scope_key)
        return MarketRowsCacheReadResult(hit=False, reason=reason, rows=[])

    assert row is not None and row.tail_from is not None
    payload = decode_cached_rows_payload(row.rows_zlib)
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
        tail_res = await db.execute(
            select(FuturesOddsSnapshot)
            .where(
                FuturesOddsSnapshot.outcome_id.in_(oid_list),
                FuturesOddsSnapshot.captured_at >= effective_tail,
            )
            .order_by(FuturesOddsSnapshot.captured_at, FuturesOddsSnapshot.id)
        )
        live_tail = list(tail_res.scalars().all())
        if session_is_postgres(db):
            straddling = await fetch_straddling_folded_rows(
                db, oid_list, effective_tail, live_tail
            )

    merged = _merge_prefix_and_tail_rows(prefix_rows, live_tail, straddling)
    await _touch_last_read(db, row, now_utc)
    return MarketRowsCacheReadResult(hit=True, reason="hit", rows=merged)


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
) -> None:
    if session_is_postgres(db):
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        stmt = pg_insert(FuturesChartCache).values(
            market_id=market_id,
            scope_key=scope_key,
            **values,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["market_id", "scope_key"],
            set_=values,
        )
        await db.execute(stmt)
        return

    existing = (
        await db.execute(
            select(FuturesChartCache).where(
                FuturesChartCache.market_id == market_id,
                FuturesChartCache.scope_key == scope_key,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        db.add(FuturesChartCache(market_id=market_id, scope_key=scope_key, **values))
    else:
        for key, val in values.items():
            setattr(existing, key, val)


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
        else:
            res = await db.execute(
                _NON_EXCLUSIVE_TARGET_DENSE_SQL,
                {
                    "target_oid": target_oid,
                    "cutoff": slice_start,
                    "upper_bound": upper_bound,
                    "bucket_sec": bucket_sec,
                },
            )
            rows = [_row_from_tuple(r, has_is_target=True) for r in res.all()]
        target_ts = {ensure_utc(r.captured_at) for r in rows}
        return rows, target_ts, updated_carry

    if not dense_mode:
        span_hours = max(1, int((upper_bound - slice_start).total_seconds() // 3600) + 1)
        rows, target_ts = await fetch_single_outcome_window_snapshots(
            db,
            target_outcome_id=target_oid,
            all_outcome_ids=all_oids,
            cutoff=slice_start,
            hours=span_hours,
            mutually_exclusive=mutually_exclusive,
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
    res = await db.execute(_SEEDED_DENSE_SLICE_SQL, sql_params)
    kept_rows: list[FoldedSnapshotPoint] = []
    target_ts_set: set[datetime] = set()
    latest_carry_points: list[FoldedSnapshotPoint] = []
    kept_ids: set[int] = set()

    for raw in res.all():
        pt, is_target_ts, is_carry = _point_from_dense_sql_tuple(raw)
        if is_carry:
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


async def fill_futures_chart_cache_scope_async(
    db: AsyncSession,
    market_id: int,
    scope_key: str,
    *,
    now: datetime | None = None,
    statement_timeout_ms: int = SLICE_STATEMENT_TIMEOUT_MS,
) -> dict[str, Any]:
    """Build or incrementally resume ``(market_id, scope_key)`` in <=14d committed slices.

    Returns a ``task_verdict``-compliant summary dictionary with explicit
    ``terminal`` (``"complete" | "partial" | "failed"``) and slice/timing metrics.
    """
    parsed = parse_scope_key(scope_key)
    now_utc = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    t_run0 = time.monotonic()
    db_statement_seconds = 0.0
    slices_completed = 0
    timed_out_count = 0

    market = (
        await db.execute(
            select(FuturesMarket)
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

    outcome_rows = (
        await db.execute(
            select(FuturesOutcome.id).where(FuturesOutcome.market_id == market.id)
        )
    ).all()
    all_oids = sorted(int(r[0]) for r in outcome_rows if r and r[0] is not None)
    fingerprint = compute_market_fingerprint(
        all_oids,
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        source=getattr(market, "source", None),
    )

    existing = (
        await db.execute(
            select(FuturesChartCache).where(
                FuturesChartCache.market_id == market.id,
                FuturesChartCache.scope_key == scope_key,
            )
        )
    ).scalar_one_or_none()

    if not all_oids:
        tail_from = bin_start_utc(now_utc, 3600)
        blob = encode_cached_rows_payload([], dense_mode=False, bucket_sec=3600)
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
            min_ts = (
                await db.execute(
                    select(func.min(FuturesOddsSnapshot.captured_at)).where(
                        FuturesOddsSnapshot.outcome_id.in_(all_oids),
                        FuturesOddsSnapshot.probability.is_not(None),
                    )
                )
            ).scalar_one_or_none()
            if min_ts is None:
                tail_from = bin_start_utc(now_utc, 3600)
                blob = encode_cached_rows_payload([], dense_mode=False, bucket_sec=3600)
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

    # Restore or reset slice accumulator depending on fingerprint & checkpoint validity.
    accumulated_rows: list[Any] = []
    accumulated_ts: set[datetime] = set()
    carry_map: dict[tuple[int, str], dict[str, Any]] = {}
    preserved_last_read = (
        ensure_utc(existing.last_read_at)
        if existing and existing.last_read_at is not None
        else now_utc
    )
    can_resume = (
        existing is not None
        and existing.market_fingerprint == fingerprint
        and existing.schema_version == CHART_CACHE_SCHEMA_VERSION
        and existing.fill_cursor_at is not None
    )
    if can_resume and existing is not None:
        assert existing.fill_cursor_at is not None
        cursor = ensure_utc(existing.fill_cursor_at)
        if not parsed.full_range and cursor < desired_window_cutoff:
            cursor = desired_window_cutoff
        if existing.rows_zlib:
            decoded = decode_cached_rows_payload(existing.rows_zlib)
            if decoded.dense_mode == dense_mode:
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
                carry_map = decode_carry_state(existing.carry_state_zlib)
                if not carry_map and accumulated_rows:
                    for _r in accumulated_rows:
                        carry_map[(int(_r.outcome_id), str(getattr(_r, "bookmaker", "") or ""))] = (
                            _point_to_carry_dict(_r)
                        )
            else:
                cursor = desired_window_cutoff
        else:
            cursor = desired_window_cutoff
    else:
        cursor = desired_window_cutoff

    # Ensure initial status='filling' if brand new or starting cleanly.
    if existing is None or existing.fill_status != "ready":
        init_blob = encode_cached_rows_payload(
            accumulated_rows,
            dense_mode=dense_mode,
            bucket_sec=bucket_sec,
            target_timestamps=accumulated_ts,
        )
        await _upsert_cache_row(
            db,
            market_id=market.id,
            scope_key=scope_key,
            values={
                "schema_version": CHART_CACHE_SCHEMA_VERSION,
                "market_fingerprint": fingerprint,
                "window_cutoff": None if parsed.full_range else desired_window_cutoff,
                "fill_status": "filling",
                "fill_cursor_at": cursor,
                "fill_fail_streak": int(existing.fill_fail_streak or 0) if existing else 0,
                "last_fill_error": existing.last_fill_error if existing else None,
                "watermark_captured_at": existing.watermark_captured_at if existing else None,
                "tail_from": existing.tail_from if existing else None,
                "row_count": len(accumulated_rows),
                "rows_zlib": init_blob,
                "carry_state_zlib": encode_carry_state(carry_map) if carry_map else None,
                "built_at": existing.built_at if existing else None,
                "last_read_at": preserved_last_read,
                "dirty": bool(existing.dirty) if existing else False,
            },
        )
        await db.commit()

    # Edge case: cursor already caught up to or past tail_from.
    slice_day_idx = 0
    is_first_slice = cursor <= desired_window_cutoff

    while cursor < tail_from:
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

            if parsed.scope_type == "outcome":
                assert parsed.outcome_id is not None
                slice_rows, slice_ts, next_carry = await _execute_single_outcome_slice(
                    db,
                    target_oid=parsed.outcome_id,
                    all_oids=all_oids,
                    mutually_exclusive=getattr(market, "mutually_exclusive", True),
                    dense_mode=dense_mode,
                    bucket_sec=bucket_sec,
                    slice_start=cursor,
                    slice_end=slice_end,
                    carry_map=carry_map,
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
                        and getattr(market, "mutually_exclusive", True) is False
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
                        market.id,
                        scope_key,
                        cursor.isoformat(),
                        slice_end.isoformat(),
                        SLICE_DAYS_SEQUENCE[slice_day_idx],
                    )
                    continue

            # Exhausted smallest slice (1d) or hit unexpected error without advancing.
            cur_row = (
                await db.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == market.id,
                        FuturesChartCache.scope_key == scope_key,
                    )
                )
            ).scalar_one_or_none()
            prev_streak = int(cur_row.fill_fail_streak or 0) if cur_row else 0
            new_streak = prev_streak + 1
            new_status = "failed" if new_streak >= MAX_FAIL_STREAK else "partial"
            failed_permanently = int(new_status == "failed")
            err_msg = f"{type(exc).__name__}: {str(exc)[:400]}"
            await _upsert_cache_row(
                db,
                market_id=market.id,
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
                        else encode_cached_rows_payload([], dense_mode=dense_mode, bucket_sec=bucket_sec)
                    ),
                    "carry_state_zlib": encode_carry_state(carry_map) if carry_map else None,
                    "built_at": cur_row.built_at if cur_row else None,
                    "last_read_at": preserved_last_read,
                    "dirty": True if failed_permanently == 0 else bool(cur_row.dirty if cur_row else False),
                },
            )
            await db.commit()
            return {
                "terminal": "failed" if failed_permanently else "partial",
                "status": "failed" if failed_permanently else "partial",
                "reason": "slice_failed",
                "error": err_msg,
                "market_id": market.id,
                "scope_key": scope_key,
                "slices_completed": slices_completed,
                "fills_timed_out": timed_out_count,
                "scopes_failed_after_3_tries": failed_permanently,
                "db_statement_seconds": round(db_statement_seconds, 3),
            }

        # Check safety row cap before extending accumulated_rows.
        if parsed.scope_type == "market" and (len(accumulated_rows) + len(slice_rows)) > MAX_MARKET_SCOPE_ROWS:
            msg = f"exceeded MAX_MARKET_SCOPE_ROWS ({MAX_MARKET_SCOPE_ROWS})"
            logger.warning("futures_chart_cache skipping huge market=%s scope=%s: %s", market.id, scope_key, msg)
            await _upsert_cache_row(
                db,
                market_id=market.id,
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

        accumulated_rows.extend(slice_rows)
        accumulated_ts.update(slice_ts)
        carry_map = next_carry
        cursor = slice_end
        slices_completed += 1
        is_first_slice = False
        # Reset slice size back to 14d after an interior smaller slice succeeds.
        slice_day_idx = 0

        next_blob = encode_cached_rows_payload(
            accumulated_rows,
            dense_mode=dense_mode,
            bucket_sec=bucket_sec,
            target_timestamps=accumulated_ts,
        )
        if len(next_blob) > MAX_SINGLE_ROW_ZLIB_BYTES:
            msg = f"exceeded MAX_SINGLE_ROW_ZLIB_BYTES ({len(next_blob)} > {MAX_SINGLE_ROW_ZLIB_BYTES})"
            logger.warning("futures_chart_cache skipping oversized market=%s scope=%s: %s", market.id, scope_key, msg)
            await _upsert_cache_row(
                db,
                market_id=market.id,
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
                },
            )
            await db.commit()
            return {
                "terminal": "failed",
                "status": "failed",
                "reason": "byte_cap_exceeded",
                "market_id": market.id,
                "scope_key": scope_key,
                "slices_completed": slices_completed,
                "fills_timed_out": timed_out_count,
                "scopes_failed_after_3_tries": 1,
                "db_statement_seconds": round(db_statement_seconds, 3),
            }

        # Checkpoint progress after EVERY committed slice so work is never lost.
        is_done = cursor >= tail_from
        await _upsert_cache_row(
            db,
            market_id=market.id,
            scope_key=scope_key,
            values={
                "schema_version": CHART_CACHE_SCHEMA_VERSION,
                "market_fingerprint": fingerprint,
                "window_cutoff": None if parsed.full_range else desired_window_cutoff,
                "fill_status": "ready" if is_done else "filling",
                "fill_cursor_at": cursor,
                "fill_fail_streak": 0,
                "last_fill_error": None,
                "watermark_captured_at": now_utc if is_done else None,
                "tail_from": tail_from if is_done else None,
                "row_count": len(accumulated_rows),
                "rows_zlib": next_blob,
                "carry_state_zlib": encode_carry_state(carry_map) if carry_map else None,
                "built_at": now_utc if is_done else None,
                "last_read_at": preserved_last_read,
                "dirty": False if is_done else True,
            },
        )
        await db.commit()

    # Handle case where cursor was already == tail_from on incremental refresh.
    final_blob = encode_cached_rows_payload(
        accumulated_rows,
        dense_mode=dense_mode,
        bucket_sec=bucket_sec,
        target_timestamps=accumulated_ts,
    )
    if slices_completed == 0:
        await _upsert_cache_row(
            db,
            market_id=market.id,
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
            },
        )
        await db.commit()

    return {
        "terminal": "complete",
        "status": "ok",
        "market_id": market.id,
        "scope_key": scope_key,
        "slices_completed": slices_completed,
        "fills_timed_out": timed_out_count,
        "scopes_failed_after_3_tries": 0,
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
        delete(FuturesChartCache).where(FuturesChartCache.last_read_at < idle_cutoff)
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


def _should_run_daily_prune(now_utc: datetime, *, force_prune: bool = False) -> bool:
    if force_prune:
        return True
    try:
        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client(socket_timeout=1.5, socket_connect_timeout=1.5)
        raw = rc.get(_LAST_PRUNE_REDIS_KEY)
        if raw:
            last_ts = float(raw)
            if (now_utc.timestamp() - last_ts) < DAILY_PRUNE_INTERVAL_SECONDS:
                return False
        rc.set(_LAST_PRUNE_REDIS_KEY, str(now_utc.timestamp()), ex=DAILY_PRUNE_INTERVAL_SECONDS * 2)
        return True
    except Exception:  # noqa: BLE001
        return True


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

    candidates: list[tuple[int, str]] = []
    seen: set[tuple[int, str]] = set()

    def _add(mid: int, skey: str) -> None:
        key = (int(mid), str(skey))
        if key not in seen:
            seen.add(key)
            candidates.append(key)

    cached_rows = (
        await db.execute(
            select(FuturesChartCache, FuturesMarket)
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
        if market_is_settled_past_grace(market, cache_row.watermark_captured_at, now=now_utc):
            continue
        if (
            cache_row.watermark_captured_at is None
            or ensure_utc(cache_row.watermark_captured_at) < refresh_cutoff
        ):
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
        for mid, oid in top_leader_rows:
            if int(mid) not in leader_by_market:
                leader_by_market[int(mid)] = int(oid)

        for m in scored_markets:
            mskey = market_scope_key(hours=4320, full_range=False)
            if (m.id, mskey) not in existing_top_keys:
                _add(m.id, mskey)
            if m.id in leader_by_market:
                oskey = single_outcome_scope_key(leader_by_market[m.id], 4320)
                if (m.id, oskey) not in existing_top_keys:
                    _add(m.id, oskey)
            if len(candidates) >= limit:
                break

    return candidates[:limit]


async def maintain_futures_chart_cache_async(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    max_fills: int = BEAT_MAX_FILLS_PER_RUN,
    soft_deadline_seconds: float = BEAT_SOFT_DEADLINE_SECONDS,
    max_db_seconds: float = BEAT_MAX_DB_SECONDS,
    force_prune: bool = False,
) -> dict[str, Any]:
    """Single 30-min beat coordinator: incremental refreshes, pre-warming, & 24h prune."""
    t0 = time.monotonic()
    now_utc = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    await flush_recorded_chart_cache_reads(db)
    candidates = await select_futures_chart_cache_candidates(db, now=now_utc, limit=max_fills)

    fills_started = 0
    fills_finished = 0
    slices_completed = 0
    fills_timed_out = 0
    scopes_failed_after_3_tries = 0
    db_statement_seconds = 0.0
    had_partial_or_budget_stop = False

    for mid, skey in candidates:
        if (time.monotonic() - t0) >= soft_deadline_seconds or db_statement_seconds >= max_db_seconds:
            had_partial_or_budget_stop = True
            break
        fills_started += 1
        res = await fill_futures_chart_cache_scope_async(db, mid, skey, now=now_utc)
        slices_completed += int(res.get("slices_completed") or 0)
        fills_timed_out += int(res.get("fills_timed_out") or 0)
        scopes_failed_after_3_tries += int(res.get("scopes_failed_after_3_tries") or 0)
        db_statement_seconds += float(res.get("db_statement_seconds") or 0.0)
        if res.get("terminal") == "complete":
            fills_finished += 1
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

    if fills_started > 0 and fills_finished == 0 and scopes_failed_after_3_tries > 0:
        terminal = "failed"
        status = "failed"
    elif had_partial_or_budget_stop or scopes_failed_after_3_tries > 0:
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
        "slices_completed": slices_completed,
        "fills_timed_out": fills_timed_out,
        "scopes_failed_after_3_tries": scopes_failed_after_3_tries,
        "evicted_cache_rows": evicted_cache_rows,
        "db_statement_seconds": round(db_statement_seconds, 3),
        "table_rows": table_rows,
        "table_bytes": table_bytes,
    }
    logger.info("maintain_futures_chart_cache: %s", summary)
    return summary
