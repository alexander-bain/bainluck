"""#13426 — Blended, field-normalized probability timeline for golf tournaments.

Keeps every point on a golf tournament chart in the exact same probability
measure as the tournament's headline / current number (and its Pregame cutoff):
per-source readings in force at each bucket close pass through the shared
``_build_one_tournament`` pipeline (placeholder filter, legacy >1.5 rescale,
DataGolf invitee gate, equal-weighted source mean, and full-field normalization).

Timestamp & bucket convention (matches ``/api/futures/{id}/probability-timeline``):
- Each emitted point is stamped with its bucket's **start** (``bucket_at.isoformat()``)
  in UTC and carries the blended, field-normalized probability computed from the
  latest reading in force for each outcome strictly before bucket close
  (``captured_at < eval_at``).

Production safeguards:
- Pure-Python worker function accepts only detached dataclasses/dicts so it runs
  safely off the asyncio event loop via ``asyncio.to_thread``.
- Both ``hours`` and ``range=full`` enforce a single 90-day SQL/window ceiling
  (``GOLF_TIMELINE_FULL_MAX_DAYS = 90`` / ``GOLF_TIMELINE_FULL_MAX_HOURS = 2160``)
  anchored to the tournament's own readings (not the wall clock on completed events).
- Once play starts, buckets during play stay at 15-minute resolution (``900s``);
  coarsening applies only to pre-tee history.
- Responses are cached per ``(slug, top, hours, range)`` in a bounded in-process
  LRU + shared Redis, and closed historical buckets are memoized in-process across
  live refreshes so each 2-minute tick evaluates only newly touched buckets.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import heapq
import json
import logging
import math
import struct
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Mapping, Sequence

from app.utils import request_cache as _rc

logger = logging.getLogger(__name__)

GOLF_TIMELINE_FULL_MAX_DAYS = 90
GOLF_TIMELINE_FULL_MAX_HOURS = GOLF_TIMELINE_FULL_MAX_DAYS * 24  # 2160h
GOLF_TIMELINE_MAX_BUCKETS = 240
GOLF_TIMELINE_PLAY_BUCKET_SECONDS = 900
GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS = 36
GOLF_TIMELINE_MAX_PLAY_DAYS = 7

GOLF_TIMELINE_BUILD_BUDGET_S = 10.0
GOLF_TIMELINE_PG_STATEMENT_TIMEOUT_MS = 5000
GOLF_TIMELINE_COALESCE_WAIT_S = 8.0
GOLF_TIMELINE_MAX_SQL_ROWS = 350_000
GOLF_TIMELINE_FULL_FIELD_OUTCOME_LIMIT = 45
GOLF_TIMELINE_PROBE_BUCKET_CHUNK = 192
GOLF_TIMELINE_RANGE_PLAY_TARGET_ROWS_PER_CHUNK = 2_000
GOLF_TIMELINE_RANGE_PLAY_MAX_CHUNK_HOURS = 24
GOLF_TIMELINE_RANGE_PLAY_MIN_CHUNK_HOURS = 6
GOLF_TIMELINE_PRE_RANGE_MAX_DAYS = 7
GOLF_TIMELINE_DIVISOR_ANCHOR_COUNT = 6
GOLF_TIMELINE_FINISHED_ANCHOR_COUNT = 10

GOLF_TIMELINE_CACHE_PREFIX = "bainluck:golf:prob-timeline:v8:"
GOLF_TIMELINE_CACHE_TTL_LIVE_S = 120
GOLF_TIMELINE_CACHE_TTL_IDLE_S = 600
GOLF_TIMELINE_CACHE_TTL_COMPLETED_S = 3600
GOLF_TIMELINE_L0_MAX_ENTRIES = 16
GOLF_TIMELINE_CLOSED_BUCKETS_MAX_TOURNAMENTS = 4
GOLF_TIMELINE_CLOSED_BUCKETS_TTL_S = 3600

# Guards for rejecting non-live DataGolf pre-tournament / next-week overwrites
# stored during play or during the +77h post-end window without smoothing or
# dropping real live golf swings (Ruling 196-A).
_DG_BATCH_CLUSTER_GAP_SECONDS = 5.0
_DG_MIN_OUTCOMES_FOR_DIFFUSE_CHECK = 5
_DG_MIN_BATCH_UPDATES = 3
_DG_SETTLEMENT_TOP1_MIN = 0.90
_DG_CONCENTRATED_TOP3_MIN = 0.50
_DG_CONCENTRATED_TOP5_MIN = 0.60
_DG_DIFFUSE_TOP1_MAX = 0.25
_DG_DIFFUSE_TOP3_MAX = 0.42
_DG_DIFFUSE_TOP5_MAX = 0.52
_DG_CONCENTRATION_DROP_MIN = 0.25
_DG_PRE_TEE_MATCH_MIN_OUTCOMES = 5
_DG_PRE_TEE_MATCH_MIN_DIVERGED = 3
_DG_PRE_TEE_MATCH_MIN_SHIFT = 0.03
_DG_PRE_TEE_MATCH_PEAK_SHIFT = 0.08
_DG_PRE_TEE_MATCH_TOLERANCE = 0.005
_DG_PRE_TEE_MATCH_RATIO = 0.80
_DG_PRE_TEE_REPLAY_TOP1_MAX = 0.45
_DG_PRE_TEE_CONCENTRATION_DROP_MIN = 0.05
_DG_PRE_TEE_MATCH_MIN_PRE_PROB = 0.01
_DG_LIVE_CONFIRM_MAX_GAP_SECONDS = 2100.0


class GolfTimelineAbortedError(RuntimeError):
    """Raised when a golf blended timeline build stops early on disconnect or deadline."""

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        super().__init__(detail or reason)


def _check_abort(
    cancel_event: threading.Event | None,
    deadline_monotonic: float | None,
) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise GolfTimelineAbortedError("client_disconnected")
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        raise GolfTimelineAbortedError("deadline_exceeded")


@dataclass(frozen=True, slots=True)
class SnapshotReading:
    outcome_id: int
    captured_at: datetime
    valid_until: datetime | None
    probability: float | None
    yes_bid: float | None
    yes_ask: float | None


@dataclass(frozen=True, slots=True)
class DetachedOutcome:
    id: int
    external_id: str | None
    name: str
    current_probability: float | None
    current_yes_bid: float | None
    current_yes_ask: float | None
    opening_probability: float | None = None
    probability_change_24h: float | None = None
    is_winner: bool | None = None
    resolution_source: str | None = None


@dataclass(frozen=True, slots=True)
class DetachedMarket:
    id: int
    name: str
    source: str | None
    external_id: str | None
    commence_time: datetime | None
    resolution_date: datetime | None
    status: str | None
    llm_sport_category: str | None
    market_tier: int | None
    market_metadata: dict[str, Any] | None
    mutually_exclusive: bool | None
    outcomes: tuple[DetachedOutcome, ...]


def detach_winner_market(market: Any) -> DetachedMarket:
    """Copy a SQLAlchemy/SimpleNamespace winner market into an off-thread struct.

    Strips present-day movement/winner state on outcomes so historical bucket
    evaluation can never borrow present-day values.
    """
    raw_meta = getattr(market, "market_metadata", None)
    meta_copy = copy.deepcopy(dict(raw_meta)) if isinstance(raw_meta, Mapping) else None
    detached_outcomes = tuple(
        DetachedOutcome(
            id=int(o.id),
            external_id=getattr(o, "external_id", None),
            name=str(getattr(o, "name", "") or ""),
            current_probability=(
                float(o.current_probability)
                if getattr(o, "current_probability", None) is not None
                else None
            ),
            current_yes_bid=(
                float(o.current_yes_bid)
                if getattr(o, "current_yes_bid", None) is not None
                else None
            ),
            current_yes_ask=(
                float(o.current_yes_ask)
                if getattr(o, "current_yes_ask", None) is not None
                else None
            ),
        )
        for o in (getattr(market, "outcomes", None) or ())
    )
    return DetachedMarket(
        id=int(market.id),
        name=str(getattr(market, "name", "") or ""),
        source=getattr(market, "source", None),
        external_id=getattr(market, "external_id", None),
        commence_time=getattr(market, "commence_time", None),
        resolution_date=getattr(market, "resolution_date", None),
        status=getattr(market, "status", None),
        llm_sport_category=getattr(market, "llm_sport_category", None),
        market_tier=getattr(market, "market_tier", None),
        market_metadata=meta_copy,
        mutually_exclusive=getattr(market, "mutually_exclusive", None),
        outcomes=detached_outcomes,
    )


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_field_normalized(entry: dict | None) -> bool:
    golfers = (entry or {}).get("_all_golfers") or (entry or {}).get("golfers") or []
    return bool(golfers) and all("rendered_percent" in g for g in golfers)


def history_fetch_floor(
    now: datetime,
    *,
    hours: int,
    full_range: bool,
    max_reading_age: timedelta,
    full_max_days: int = GOLF_TIMELINE_FULL_MAX_DAYS,
) -> datetime:
    """Hard SQL lower bound on snapshot reads (one 90-day ceiling for both paths)."""
    ref_now = _ensure_utc(now)
    clamped_hours = max(1, min(int(hours), full_max_days * 24))
    lookback = timedelta(days=full_max_days) if full_range else timedelta(hours=clamped_hours)
    return ref_now - lookback - max_reading_age


def choose_bucket_seconds(
    span_seconds: float,
    *,
    started: bool,
    max_buckets: int = GOLF_TIMELINE_MAX_BUCKETS,
) -> int:
    """Pick bucket width: 15m live / 60m pre-tournament, widening if >max_buckets."""
    base = 900 if started else 3600
    if span_seconds <= 0 or max_buckets <= 0:
        return base
    if (span_seconds / base) <= max_buckets:
        return base
    step = base
    needed = math.ceil(span_seconds / max_buckets)
    return max(base, int(math.ceil(needed / step) * step))


def _timeline_cache_key(
    slug: str,
    *,
    top: int,
    hours: int,
    history_range: str | None,
) -> str:
    range_norm = (history_range or "").strip().lower() or "hours"
    clamped_hours = max(1, min(int(hours), GOLF_TIMELINE_FULL_MAX_HOURS))
    digest = hashlib.sha256(
        f"{slug.strip().lower()}|top={int(top)}|hours={clamped_hours}|range={range_norm}".encode("utf-8")
    ).hexdigest()[:24]
    return f"{GOLF_TIMELINE_CACHE_PREFIX}{digest}"


ClosedBucketEntry = tuple[bytes, tuple[tuple[str, float], ...] | None, float, int]

_l0_timeline_cache: "OrderedDict[str, tuple[float, str]]" = OrderedDict()
_l0_closed_buckets_cache: "OrderedDict[str, tuple[float, dict[tuple[int, int], ClosedBucketEntry]]]" = OrderedDict()


def reset_timeline_cache_for_tests() -> None:
    _l0_timeline_cache.clear()
    _l0_closed_buckets_cache.clear()


def closed_bucket_cache_key(
    slug: str,
    market_ids: Sequence[int],
    current_normalized: bool,
) -> str:
    ids_part = ",".join(str(int(mid)) for mid in sorted(market_ids))
    digest = hashlib.sha256(
        f"{slug.strip().lower()}|norm={int(bool(current_normalized))}|mkts={ids_part}".encode("utf-8")
    ).hexdigest()[:24]
    return f"closed:{digest}"


def get_closed_bucket_cache(
    cache_key: str,
) -> dict[tuple[int, int], ClosedBucketEntry]:
    hit = _l0_closed_buckets_cache.get(cache_key)
    if hit is None:
        return {}
    expires_mono, entries = hit
    if time.monotonic() >= expires_mono:
        _l0_closed_buckets_cache.pop(cache_key, None)
        return {}
    _l0_closed_buckets_cache.move_to_end(cache_key)
    return dict(entries)


def put_closed_bucket_cache(
    cache_key: str,
    entries: Mapping[tuple[int, int], ClosedBucketEntry],
    *,
    ttl_s: int = GOLF_TIMELINE_CLOSED_BUCKETS_TTL_S,
) -> None:
    if not entries:
        return
    if cache_key in _l0_closed_buckets_cache:
        _l0_closed_buckets_cache.pop(cache_key, None)
    while len(_l0_closed_buckets_cache) >= GOLF_TIMELINE_CLOSED_BUCKETS_MAX_TOURNAMENTS:
        _l0_closed_buckets_cache.popitem(last=False)
    _l0_closed_buckets_cache[cache_key] = (
        time.monotonic() + ttl_s,
        dict(entries),
    )


def _snaps_signature(
    snaps_as_of: Mapping[int, tuple[float | None, float | None, float | None]],
) -> bytes:
    """Fast content digest of ``snaps_as_of`` so unchanged/cached buckets skip rebuild."""
    h = hashlib.blake2b(digest_size=16)
    packer = struct.Struct("!qBddd")
    for oid in sorted(snaps_as_of):
        prob, bid, ask = snaps_as_of[oid]
        flags = (
            (1 if prob is not None else 0)
            | (2 if bid is not None else 0)
            | (4 if ask is not None else 0)
        )
        h.update(
            packer.pack(
                int(oid),
                flags,
                0.0 if prob is None else float(prob),
                0.0 if bid is None else float(bid),
                0.0 if ask is None else float(ask),
            )
        )
    return h.digest()


def _l0_get(key: str) -> dict | None:
    hit = _l0_timeline_cache.get(key)
    if hit is None:
        return None
    expires_mono, raw_json = hit
    if time.monotonic() >= expires_mono:
        _l0_timeline_cache.pop(key, None)
        return None
    _l0_timeline_cache.move_to_end(key)
    try:
        return json.loads(raw_json)
    except Exception:
        _l0_timeline_cache.pop(key, None)
        return None


def _l0_set(key: str, payload: dict, *, ttl_s: int) -> None:
    try:
        raw_json = json.dumps(payload, default=str)
    except Exception:
        return
    if key in _l0_timeline_cache:
        _l0_timeline_cache.pop(key, None)
    while len(_l0_timeline_cache) >= GOLF_TIMELINE_L0_MAX_ENTRIES:
        _l0_timeline_cache.popitem(last=False)
    _l0_timeline_cache[key] = (time.monotonic() + ttl_s, raw_json)


async def get_or_build_cached_timeline(
    slug: str,
    *,
    top: int,
    hours: int,
    history_range: str | None,
    builder: Callable[[], Awaitable[tuple[dict, bool] | tuple[dict, bool, bool]]],
    coalesce_timeout_s: float = GOLF_TIMELINE_COALESCE_WAIT_S,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
) -> tuple[dict, str]:
    """Serve per-(slug, params) cached timeline across L0 LRU -> Redis -> singleflight.

    ``builder`` returns ``(payload_dict, is_live)`` or
    ``(payload_dict, is_live, is_completed)``.
    """
    key = _timeline_cache_key(slug, top=top, hours=hours, history_range=history_range)

    l0_hit = _l0_get(key)
    if l0_hit is not None:
        return l0_hit, "l0_hit"

    redis_client = None
    try:
        redis_client = await _rc.get_shared_async_redis()
    except Exception:
        redis_client = None

    if redis_client is not None:
        r_res = await _rc.bounded_redis_call(lambda: redis_client.get(key))
        if r_res.is_ok and r_res.value is not None:
            raw = r_res.value.decode("utf-8") if isinstance(r_res.value, (bytes, bytearray)) else r_res.value
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    _l0_set(key, parsed, ttl_s=GOLF_TIMELINE_CACHE_TTL_LIVE_S)
                    return parsed, "redis_hit"
            except Exception:
                logger.debug("Golf timeline redis payload decode failed", exc_info=True)

    is_leader, fut = _rc.begin_build(key)
    if not is_leader:
        deadline = time.monotonic() + max(0.05, float(coalesce_timeout_s))
        while not fut.done():
            if is_disconnected is not None and await is_disconnected():
                raise GolfTimelineAbortedError("client_disconnected")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise GolfTimelineAbortedError("coalesce_timeout")
            try:
                await asyncio.wait_for(asyncio.shield(fut), timeout=min(0.2, remaining))
            except asyncio.TimeoutError:
                continue
            except Exception as exc:
                if isinstance(exc, GolfTimelineAbortedError):
                    raise
                raise GolfTimelineAbortedError("leader_failed", str(exc)) from exc
        if fut.cancelled():
            raise GolfTimelineAbortedError("leader_cancelled")
        exc = fut.exception()
        if exc is not None:
            if isinstance(exc, GolfTimelineAbortedError):
                raise exc
            raise GolfTimelineAbortedError("leader_failed", str(exc)) from exc
        return copy.deepcopy(fut.result()), "coalesced_hit"

    leader_fut = fut if is_leader else None
    try:
        built = await builder()
        if len(built) == 3:
            payload, is_live, is_completed = built
        else:
            payload, is_live = built
            is_completed = False
        if is_completed:
            ttl_s = GOLF_TIMELINE_CACHE_TTL_COMPLETED_S
        elif is_live:
            ttl_s = GOLF_TIMELINE_CACHE_TTL_LIVE_S
        else:
            ttl_s = GOLF_TIMELINE_CACHE_TTL_IDLE_S
        _l0_set(key, payload, ttl_s=GOLF_TIMELINE_CACHE_TTL_LIVE_S if is_live else ttl_s)
        if redis_client is not None:
            raw = json.dumps(payload, default=str)
            await _rc.bounded_redis_call(
                lambda: redis_client.set(key, raw, ex=ttl_s),
                treat_none_as_miss=False,
            )
        if leader_fut is not None:
            _rc.finish_build(key, leader_fut, result=payload)
        return payload, "miss_built"
    except BaseException as exc:
        if leader_fut is not None:
            leader_fut.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
            finish_exc: BaseException = (
                GolfTimelineAbortedError("leader_cancelled")
                if isinstance(exc, asyncio.CancelledError)
                else exc
            )
            _rc.finish_build(key, leader_fut, exc=finish_exc)
        raise


def _extract_bucket_pairs(
    hist_entry: dict | None,
    *,
    current_normalized: bool,
    match_key_fn: Callable[[str], str],
) -> tuple[tuple[tuple[str, float], ...] | None, float, int]:
    """Extract compact match-key pairs and Field overflow from one bucket evaluation."""
    if not hist_entry:
        return None, 0.0, 0
    if current_normalized and not _is_field_normalized(hist_entry):
        return None, 0.0, 0
    hist_golfers = hist_entry.get("_all_golfers") or hist_entry.get("golfers") or []
    pairs = tuple(
        (match_key_fn(g.get("name") or ""), float(g["probability"]))
        for g in hist_golfers
        if g.get("probability") is not None
    )
    overflow = sum(
        float(ov["probability"])
        for ov in (hist_entry.get("overflow_outcomes") or [])
        if ov.get("probability") is not None
    )
    return pairs, overflow, len(hist_golfers)


def resolve_timeline_window_bounds(
    first_snap_at: datetime | None,
    series_end: datetime,
    *,
    hours: int,
    full_range: bool,
    commence_time: datetime | None = None,
    is_live: bool = False,
    full_max_days: int = GOLF_TIMELINE_FULL_MAX_DAYS,
    max_buckets: int = GOLF_TIMELINE_MAX_BUCKETS,
    pre_tee_max_buckets: int = GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS,
) -> tuple[datetime, int, datetime | None, datetime | None, int, int]:
    """Return ``(cutoff, actual_hours, play_start, play_boundary, pre_step, unstarted_step)``.

    Single source of truth shared by PostgreSQL pre-bucketing and ``_plan_eval_points``.
    """
    end_utc = _ensure_utc(series_end)
    effective_hours = max(1, min(int(hours), full_max_days * 24))
    full_floor = end_utc - timedelta(days=full_max_days)
    first_utc = _ensure_utc(first_snap_at) if first_snap_at is not None else None

    if full_range:
        if first_utc is not None and full_floor <= first_utc <= end_utc:
            cutoff = max(full_floor, first_utc)
            actual_hours = max(
                1,
                min(
                    full_max_days * 24,
                    int((end_utc - cutoff).total_seconds() // 3600) + 1,
                ),
            )
        else:
            cutoff = full_floor
            actual_hours = effective_hours
    else:
        actual_hours = effective_hours
        cutoff = end_utc - timedelta(hours=effective_hours)

    in_window_first = (
        first_utc if (first_utc is not None and cutoff <= first_utc <= end_utc) else None
    )

    play_start: datetime | None = None
    if commence_time is not None and _ensure_utc(commence_time) <= end_utc:
        play_start = max(
            _ensure_utc(commence_time),
            end_utc - timedelta(days=GOLF_TIMELINE_MAX_PLAY_DAYS),
        )
    elif is_live and in_window_first is not None:
        play_start = max(cutoff, end_utc - timedelta(days=4))

    play_boundary: datetime | None = None
    pre_step = 3600
    unstarted_step = 3600

    if play_start is None:
        effective_start = max(cutoff, in_window_first) if in_window_first is not None else cutoff
        span_seconds = max(0.0, (end_utc - effective_start).total_seconds())
        unstarted_step = choose_bucket_seconds(
            span_seconds, started=False, max_buckets=max_buckets
        )
    else:
        play_floor_ts = (
            int(play_start.timestamp()) // GOLF_TIMELINE_PLAY_BUCKET_SECONDS
        ) * GOLF_TIMELINE_PLAY_BUCKET_SECONDS
        play_boundary = datetime.fromtimestamp(play_floor_ts, tz=timezone.utc)
        if in_window_first is not None and in_window_first < play_start:
            pre_span = max(0.0, (play_start - in_window_first).total_seconds())
            pre_step = choose_bucket_seconds(
                pre_span, started=False, max_buckets=pre_tee_max_buckets
            )

    return cutoff, actual_hours, play_start, play_boundary, pre_step, unstarted_step


def plan_probe_eval_times(
    cutoff: datetime,
    read_anchor: datetime,
    *,
    play_start: datetime | None,
    play_boundary: datetime | None,
    pre_step: int,
    unstarted_step: int,
    max_buckets: int = GOLF_TIMELINE_MAX_BUCKETS,
    first_snap_at: datetime | None = None,
) -> tuple[list[datetime], list[datetime]]:
    """Build sorted ``(pre_eval_ats, play_eval_ats)`` bucket-close timestamps.

    Each returned instant is passed to the ``captured_at < eval_at`` index probe
    so PostgreSQL reads at most one snapshot per ``(outcome_id, bucket)`` instead
    of scanning every raw snapshot in a dense interval.
    """
    cutoff_utc = _ensure_utc(cutoff)
    anchor_utc = _ensure_utc(read_anchor)
    if cutoff_utc > anchor_utc:
        return [], []

    eff_start = cutoff_utc
    if first_snap_at is not None:
        first_utc = _ensure_utc(first_snap_at)
        if cutoff_utc <= first_utc <= anchor_utc:
            eff_start = max(cutoff_utc, first_utc)

    end_guard = anchor_utc + timedelta(microseconds=1)
    if play_start is None:
        step = max(60, int(unstarted_step))
        start_bk = (int(eff_start.timestamp()) // step) * step
        end_bk = (int(anchor_utc.timestamp()) // step) * step
        bks = list(range(start_bk, end_bk + 1, step))
        if max_buckets > 0 and len(bks) > max_buckets:
            bks = bks[-max_buckets:]
        eval_ats = sorted(
            {
                min(datetime.fromtimestamp(bk + step, tz=timezone.utc), end_guard)
                for bk in bks
            }
        )
        return eval_ats, []

    play_utc = _ensure_utc(play_start)
    bound_utc = (
        _ensure_utc(play_boundary)
        if play_boundary is not None
        else datetime.fromtimestamp(
            (int(play_utc.timestamp()) // GOLF_TIMELINE_PLAY_BUCKET_SECONDS)
            * GOLF_TIMELINE_PLAY_BUCKET_SECONDS,
            tz=timezone.utc,
        )
    )

    pre_set: set[datetime] = set()
    if eff_start < play_utc and anchor_utc >= eff_start:
        pstep = max(60, int(pre_step))
        pre_end = min(play_utc, end_guard)
        start_bk = (int(eff_start.timestamp()) // pstep) * pstep
        last_pre_ts = int((min(play_utc - timedelta(microseconds=1), anchor_utc)).timestamp())
        end_bk = (last_pre_ts // pstep) * pstep
        for bk in range(start_bk, end_bk + 1, pstep):
            eval_raw = datetime.fromtimestamp(bk + pstep, tz=timezone.utc)
            if eff_start < bound_utc < pre_end and eval_raw > bound_utc:
                pre_set.add(bound_utc)
            e_at = min(eval_raw, pre_end)
            if e_at > eff_start:
                pre_set.add(e_at)
        if eff_start < bound_utc < pre_end:
            pre_set.add(bound_utc)
        pre_set.add(pre_end)

    play_set: set[datetime] = set()
    if anchor_utc >= play_utc:
        play_eff_start = max(eff_start, play_utc)
        start_bk = (
            int(play_eff_start.timestamp()) // GOLF_TIMELINE_PLAY_BUCKET_SECONDS
        ) * GOLF_TIMELINE_PLAY_BUCKET_SECONDS
        end_bk = (
            int(anchor_utc.timestamp()) // GOLF_TIMELINE_PLAY_BUCKET_SECONDS
        ) * GOLF_TIMELINE_PLAY_BUCKET_SECONDS
        for bk in range(start_bk, end_bk + 1, GOLF_TIMELINE_PLAY_BUCKET_SECONDS):
            e_at = min(
                datetime.fromtimestamp(
                    bk + GOLF_TIMELINE_PLAY_BUCKET_SECONDS, tz=timezone.utc
                ),
                end_guard,
            )
            if e_at > eff_start:
                play_set.add(e_at)

    return sorted(pre_set), sorted(play_set)


def plan_range_play_chunks(
    range_start: datetime,
    range_end: datetime,
    *,
    outcome_count: int,
    step_seconds: int = GOLF_TIMELINE_PLAY_BUCKET_SECONDS,
    target_rows: int = GOLF_TIMELINE_RANGE_PLAY_TARGET_ROWS_PER_CHUNK,
    min_hours: int = GOLF_TIMELINE_RANGE_PLAY_MIN_CHUNK_HOURS,
    max_hours: int = GOLF_TIMELINE_RANGE_PLAY_MAX_CHUNK_HOURS,
) -> list[tuple[datetime, datetime]]:
    """Split ``[range_start, range_end]`` into bucket-aligned sub-windows.

    Keeps each PostgreSQL ``_TIMELINE_RANGE_PLAY_SQL`` execution well below
    ``GOLF_TIMELINE_PG_STATEMENT_TIMEOUT_MS`` while preventing bucket splits
    across chunk boundaries.
    """
    cur = _ensure_utc(range_start)
    end_utc = _ensure_utc(range_end)
    if cur > end_utc:
        return []

    step_s = max(60, int(step_seconds))
    buckets_per_hour = max(1, 3600 // step_s)
    eff_outcomes = max(1, int(outcome_count))
    raw_hours = max(1, int(target_rows)) // max(1, eff_outcomes * buckets_per_hour)
    chunk_hours = max(int(min_hours), min(int(max_hours), raw_hours))

    base_bk = (int(cur.timestamp()) // step_s) * step_s
    chunk_span_s = chunk_hours * 3600
    next_ts = base_bk + chunk_span_s

    chunks: list[tuple[datetime, datetime]] = []
    while cur <= end_utc:
        boundary_dt = datetime.fromtimestamp(next_ts, tz=timezone.utc)
        if boundary_dt > end_utc:
            chunks.append((cur, end_utc))
            break
        chunks.append((cur, boundary_dt - timedelta(microseconds=1)))
        cur = boundary_dt
        next_ts += chunk_span_s
    return chunks


def pick_anchor_eval_times(
    eval_ats: Sequence[datetime],
    *,
    play_start: datetime | None = None,
    count: int = GOLF_TIMELINE_DIVISOR_ANCHOR_COUNT,
) -> list[datetime]:
    """Select evenly spaced anchor instants keeping first, play_start, and last."""
    ordered = sorted({_ensure_utc(dt) for dt in eval_ats})
    if not ordered or count <= 0:
        return []
    if len(ordered) <= count:
        return ordered

    chosen_idx: set[int] = {0, len(ordered) - 1}
    if play_start is not None:
        ps = _ensure_utc(play_start)
        play_idx = next((i for i, dt in enumerate(ordered) if dt >= ps), None)
        if play_idx is not None and len(chosen_idx) < count:
            chosen_idx.add(play_idx)

    if count > len(chosen_idx):
        slots = count - len(chosen_idx)
        for step in range(1, slots + 1):
            idx = round(step * (len(ordered) - 1) / (slots + 1))
            chosen_idx.add(idx)

    while len(chosen_idx) < count and len(chosen_idx) < len(ordered):
        for idx in range(1, len(ordered) - 1):
            if idx not in chosen_idx:
                chosen_idx.add(idx)
                break

    return [ordered[i] for i in sorted(chosen_idx)]


def select_drawn_outcome_ids(
    markets: Sequence[DetachedMarket | Any],
    current_golfers: Sequence[Mapping[str, Any]],
    top: int,
    *,
    match_key_fn: Callable[[str], str],
    is_team_side_fn: Callable[[str], bool] | None = None,
    canonical_team_fn: Callable[[str], str] | None = None,
    is_prop_outcome_fn: Callable[[str], bool] | None = None,
) -> tuple[list[int], list[int]]:
    """Split market outcomes into ``(drawn_ids, rest_ids)`` for index probing.

    Includes every outcome matching ``current_golfers[:top]`` (including
    abbreviated ``F. Lastname`` forms) plus explicit overflow outcomes so full
    top-N lines and overflows come straight from index probes.
    """
    top_slice = list(current_golfers)[: max(1, int(top))]
    exact_keys: set[str] = set()
    top_initial_rest: set[tuple[str, str]] = set()
    top_abbrev_rest: set[tuple[str, str]] = set()
    team_keys: set[str] = set()
    for g in top_slice:
        name = str(g.get("name") or "").strip()
        if not name:
            continue
        mk = match_key_fn(name)
        if mk:
            exact_keys.add(mk)
            parts = mk.split()
            if len(parts) >= 2 and parts[0]:
                rest = " ".join(parts[1:])
                top_initial_rest.add((parts[0][0], rest))
                if len(parts[0]) == 1 and parts[0].isalpha():
                    top_abbrev_rest.add((parts[0], rest))
        if is_team_side_fn is not None and canonical_team_fn is not None and is_team_side_fn(name):
            team_keys.add(canonical_team_fn(name))

    drawn_set: set[int] = set()
    rest_set: set[int] = set()
    for m in markets:
        include_overflow = getattr(m, "mutually_exclusive", None) is True
        for o in (getattr(m, "outcomes", None) or ()):
            oid = int(o.id)
            raw_name = str(getattr(o, "name", "") or "").strip()
            low = raw_name.lower()
            is_overflow = low in ("tie", "field", "other", "the field")
            if is_overflow:
                if include_overflow:
                    drawn_set.add(oid)
                continue
            team_side = bool(is_team_side_fn is not None and is_team_side_fn(raw_name))
            if is_prop_outcome_fn is not None and is_prop_outcome_fn(raw_name) and not team_side:
                rest_set.add(oid)
                continue

            matched = False
            if not exact_keys and not team_keys:
                matched = True
            elif team_side and canonical_team_fn is not None:
                matched = canonical_team_fn(raw_name) in team_keys
            else:
                mk = match_key_fn(raw_name)
                if mk:
                    if mk in exact_keys:
                        matched = True
                    else:
                        parts = mk.split()
                        if len(parts) >= 2 and parts[0]:
                            rest = " ".join(parts[1:])
                            if len(parts[0]) == 1 and parts[0].isalpha() and (parts[0], rest) in top_initial_rest:
                                matched = True
                            elif (parts[0][0], rest) in top_abbrev_rest:
                                matched = True

            if matched:
                drawn_set.add(oid)
            else:
                rest_set.add(oid)

    rest_set.difference_update(drawn_set)
    return sorted(drawn_set), sorted(rest_set)


def _plan_eval_points(
    window_snaps: Sequence[SnapshotReading],
    *,
    play_start: datetime | None,
    is_live: bool,
    pre_step: int,
    unstarted_step: int,
    max_buckets: int,
) -> tuple[list[tuple[datetime, datetime]], int]:
    """Build ordered ``(bucket_at, eval_at)`` half-open intervals.

    Once play starts, buckets during play remain fixed at 15-minute resolution
    (``900s``); coarsening applies strictly to pre-tee history.
    """
    if play_start is None:
        ordered_bks = sorted(
            {(int(s.captured_at.timestamp()) // unstarted_step) * unstarted_step for s in window_snaps}
        )
        if len(ordered_bks) > max_buckets:
            ordered_bks = ordered_bks[-max_buckets:]
        eval_points = [
            (
                datetime.fromtimestamp(bk, tz=timezone.utc),
                datetime.fromtimestamp(bk + unstarted_step, tz=timezone.utc),
            )
            for bk in ordered_bks
        ]
        return eval_points, unstarted_step

    play_bks = sorted(
        {
            (int(s.captured_at.timestamp()) // GOLF_TIMELINE_PLAY_BUCKET_SECONDS)
            * GOLF_TIMELINE_PLAY_BUCKET_SECONDS
            for s in window_snaps
            if s.captured_at >= play_start
        }
    )
    play_points = [
        (
            datetime.fromtimestamp(bk, tz=timezone.utc),
            datetime.fromtimestamp(bk + GOLF_TIMELINE_PLAY_BUCKET_SECONDS, tz=timezone.utc),
        )
        for bk in play_bks
    ]
    first_play_bucket_at = play_points[0][0] if play_points else play_start

    pre_bks = sorted(
        {
            (int(s.captured_at.timestamp()) // pre_step) * pre_step
            for s in window_snaps
            if s.captured_at < play_start
        }
    )
    pre_points: list[tuple[datetime, datetime]] = []
    for bk in pre_bks:
        b_at = datetime.fromtimestamp(bk, tz=timezone.utc)
        if b_at >= first_play_bucket_at:
            continue
        e_at = min(
            b_at + timedelta(seconds=pre_step),
            first_play_bucket_at,
            play_start,
        )
        pre_points.append((b_at, e_at))

    bucket_seconds = GOLF_TIMELINE_PLAY_BUCKET_SECONDS if (play_points or is_live) else pre_step
    return pre_points + play_points, bucket_seconds


def _fast_utc(dt: datetime) -> datetime:
    """Fast path for UTC timestamps used across batch filtering."""
    return dt if dt.tzinfo is timezone.utc else _ensure_utc(dt)


def _top_concentration_shares(probs_by_oid: Mapping[int, float]) -> tuple[float, float, float]:
    """Return ``(top1, top3, top5)`` normalized by ``max(1.0, total_mass)``."""
    vals = [float(v) for v in probs_by_oid.values() if v is not None and v > 0.0]
    if not vals:
        return 0.0, 0.0, 0.0
    scale = max(1.0, math.fsum(vals))
    top_vals = heapq.nlargest(5, vals)
    top1 = top_vals[0] / scale
    top3 = math.fsum(top_vals[:3]) / scale
    top5 = math.fsum(top_vals) / scale
    return top1, top3, top5


def _l1_board_distance(a: Mapping[int, float], b: Mapping[int, float]) -> float:
    """Return L1 probability distance across the union of outcome ids."""
    total = 0.0
    for oid, va in a.items():
        total += abs(va - b.get(oid, 0.0))
    for oid, vb in b.items():
        if oid not in a:
            total += abs(vb)
    return total


def _is_confirmed_by_next_live_batch(
    *,
    clusters: Sequence[tuple[datetime, list[SnapshotReading]]],
    cluster_idx: int,
    cluster_ts: datetime,
    cluster_snaps: Sequence[SnapshotReading],
    accepted_active: Mapping[int, tuple[float, datetime]],
    cand_probs: Mapping[int, float],
    last_accepted_board: Mapping[int, float],
    max_reading_age: timedelta,
) -> bool:
    """Confirm whether an anomalous batch is corroborated by the next 15m live beat."""
    if cluster_idx + 1 >= len(clusters):
        return False
    next_ts, next_snaps = clusters[cluster_idx + 1]
    if (next_ts - cluster_ts).total_seconds() > _DG_LIVE_CONFIRM_MAX_GAP_SECONDS:
        return False

    next_floor = next_ts - max_reading_age
    cand_fresh: dict[int, datetime] = {
        oid: fresh_until for oid, (_, fresh_until) in accepted_active.items()
    }
    for s in cluster_snaps:
        if s.probability is not None:
            cand_fresh[s.outcome_id] = _fast_utc(s.valid_until or s.captured_at)

    next_probs: dict[int, float] = {
        oid: prob
        for oid, prob in cand_probs.items()
        if cand_fresh.get(oid, next_floor) >= next_floor
    }
    next_updates = 0
    for s in next_snaps:
        if s.probability is None:
            continue
        next_probs[s.outcome_id] = float(s.probability)
        next_updates += 1

    if next_updates < _DG_MIN_BATCH_UPDATES or not next_probs:
        return False

    next_top1, _, _ = _top_concentration_shares(next_probs)
    if next_top1 >= _DG_SETTLEMENT_TOP1_MIN:
        return False

    dist_cand = _l1_board_distance(cand_probs, next_probs)
    dist_prev = _l1_board_distance(last_accepted_board, next_probs)
    return dist_prev > 0.0 and dist_cand <= dist_prev


def filter_datagolf_pre_tournament_overwrites(
    winner_markets: Sequence[DetachedMarket | Any],
    snapshots: Sequence[SnapshotReading],
    *,
    commence_time: datetime | None = None,
    max_reading_age: timedelta = timedelta(hours=48),
) -> list[SnapshotReading]:
    """Exclude historical non-live ``datagolf`` pre-tournament / next-week overwrites.

    Prior to `#7935` / `#11315`, `_poll_datagolf_markets` could write
    pre-tournament or next-week numbers into an active or recently finished
    DataGolf winner market when the 90s in-play beat paused overnight or after
    the final round. Preserves all legitimate in-play volatility (leader collapses,
    multi-way Sunday ties, settlement spikes) while rejecting unconfirmed batches
    that snap a concentrated live board back to a diffuse pre-tournament / next-week
    field or replay stored pre-tee numbers verbatim. Non-DataGolf snapshots pass untouched.
    """
    if not snapshots or not winner_markets:
        return list(snapshots)

    fallback_floor = _fast_utc(commence_time) if commence_time is not None else None
    oid_to_dg_market: dict[int, int] = {}
    market_play_floor: dict[int, datetime | None] = {}
    for market in winner_markets:
        if (getattr(market, "source", None) or "").strip().lower() != "datagolf":
            continue
        mid = int(market.id)
        m_comm = getattr(market, "commence_time", None)
        market_play_floor[mid] = (
            fallback_floor
            if fallback_floor is not None
            else (_fast_utc(m_comm) if m_comm is not None else None)
        )
        for outcome in (getattr(market, "outcomes", None) or ()):
            oid_to_dg_market[int(outcome.id)] = mid

    if not oid_to_dg_market:
        return list(snapshots)

    non_dg: list[SnapshotReading] = []
    dg_by_market: dict[int, list[SnapshotReading]] = {}
    for snap in snapshots:
        mid = oid_to_dg_market.get(snap.outcome_id)
        if mid is None:
            non_dg.append(snap)
        else:
            dg_by_market.setdefault(mid, []).append(snap)

    if not dg_by_market:
        return list(snapshots)

    kept_dg: list[SnapshotReading] = []
    for mid, m_snaps in dg_by_market.items():
        m_snaps.sort(key=lambda s: _fast_utc(s.captured_at))
        play_floor = market_play_floor.get(mid)

        clusters: list[tuple[datetime, list[SnapshotReading]]] = []
        for snap in m_snaps:
            cap_utc = _fast_utc(snap.captured_at)
            if (
                not clusters
                or (cap_utc - clusters[-1][0]).total_seconds() > _DG_BATCH_CLUSTER_GAP_SECONDS
            ):
                clusters.append((cap_utc, [snap]))
            else:
                clusters[-1][1].append(snap)

        pre_tee_probs: dict[int, float] = {}
        accepted_active: dict[int, tuple[float, datetime]] = {}
        last_accepted_board: dict[int, float] = {}
        last_accepted_shares: tuple[float, float, float] | None = None
        has_inplay_state = False

        for cluster_idx, (cluster_ts, cluster_snaps) in enumerate(clusters):
            if play_floor is not None and cluster_ts < play_floor:
                kept_dg.extend(cluster_snaps)
                for s in cluster_snaps:
                    if s.probability is None:
                        continue
                    p_val = float(s.probability)
                    pre_tee_probs[s.outcome_id] = p_val
                    fresh_until = _fast_utc(s.valid_until or s.captured_at)
                    accepted_active[s.outcome_id] = (p_val, fresh_until)
                continue

            floor_at = cluster_ts - max_reading_age
            cand_probs: dict[int, float] = {
                oid: prob
                for oid, (prob, fresh_until) in accepted_active.items()
                if fresh_until >= floor_at
            }
            cluster_updates: dict[int, float] = {}
            for s in cluster_snaps:
                if s.probability is None:
                    continue
                p_val = float(s.probability)
                cand_probs[s.outcome_id] = p_val
                cluster_updates[s.outcome_id] = p_val

            reject = False
            cand_shares: tuple[float, float, float] | None = None
            if (
                has_inplay_state
                and len(cluster_updates) >= _DG_MIN_BATCH_UPDATES
                and len(last_accepted_board) >= _DG_MIN_OUTCOMES_FOR_DIFFUSE_CHECK
                and len(cand_probs) >= _DG_MIN_OUTCOMES_FOR_DIFFUSE_CHECK
            ):
                if last_accepted_shares is None:
                    last_accepted_shares = _top_concentration_shares(last_accepted_board)
                prev_top1, prev_top3, prev_top5 = last_accepted_shares
                cand_shares = _top_concentration_shares(cand_probs)
                curr_top1, curr_top3, curr_top5 = cand_shares
                if curr_top1 < _DG_SETTLEMENT_TOP1_MIN:
                    if (
                        prev_top3 >= _DG_CONCENTRATED_TOP3_MIN
                        and prev_top5 >= _DG_CONCENTRATED_TOP5_MIN
                        and curr_top1 <= _DG_DIFFUSE_TOP1_MAX
                        and curr_top3 <= _DG_DIFFUSE_TOP3_MAX
                        and curr_top5 <= _DG_DIFFUSE_TOP5_MAX
                        and (prev_top3 - curr_top3) >= _DG_CONCENTRATION_DROP_MIN
                        and (prev_top5 - curr_top5) >= _DG_CONCENTRATION_DROP_MIN
                    ):
                        reject = True
                    elif (
                        curr_top1 <= _DG_PRE_TEE_REPLAY_TOP1_MAX
                        and curr_top3 < (prev_top3 - _DG_PRE_TEE_CONCENTRATION_DROP_MIN)
                        and len(pre_tee_probs) >= _DG_PRE_TEE_MATCH_MIN_OUTCOMES
                    ):
                        compared = 0
                        matched_pre = 0
                        diverged = 0
                        max_div = 0.0
                        for oid, new_p in cluster_updates.items():
                            pre_p = pre_tee_probs.get(oid)
                            prev_p = last_accepted_board.get(oid)
                            if (
                                pre_p is None
                                or prev_p is None
                                or pre_p < _DG_PRE_TEE_MATCH_MIN_PRE_PROB
                            ):
                                continue
                            if abs(new_p - prev_p) < _DG_PRE_TEE_MATCH_TOLERANCE:
                                continue
                            compared += 1
                            div = abs(prev_p - pre_p)
                            if div >= _DG_PRE_TEE_MATCH_MIN_SHIFT:
                                diverged += 1
                            if div > max_div:
                                max_div = div
                            if abs(new_p - pre_p) <= _DG_PRE_TEE_MATCH_TOLERANCE:
                                matched_pre += 1
                        if (
                            compared >= _DG_PRE_TEE_MATCH_MIN_OUTCOMES
                            and diverged >= _DG_PRE_TEE_MATCH_MIN_DIVERGED
                            and max_div >= _DG_PRE_TEE_MATCH_PEAK_SHIFT
                            and (matched_pre / compared) >= _DG_PRE_TEE_MATCH_RATIO
                        ):
                            reject = True

                if reject and _is_confirmed_by_next_live_batch(
                    clusters=clusters,
                    cluster_idx=cluster_idx,
                    cluster_ts=cluster_ts,
                    cluster_snaps=cluster_snaps,
                    accepted_active=accepted_active,
                    cand_probs=cand_probs,
                    last_accepted_board=last_accepted_board,
                    max_reading_age=max_reading_age,
                ):
                    reject = False

            if reject:
                continue

            kept_dg.extend(cluster_snaps)
            for s in cluster_snaps:
                if s.probability is None:
                    continue
                fresh_until = _fast_utc(s.valid_until or s.captured_at)
                accepted_active[s.outcome_id] = (float(s.probability), fresh_until)
            last_accepted_board = cand_probs
            last_accepted_shares = cand_shares
            has_inplay_state = True

    combined = non_dg + kept_dg
    combined.sort(key=lambda s: _fast_utc(s.captured_at))
    return combined


#: From here a golfer has won, or as good as.
_WON_AT = 0.99


def rows_that_total_one(rows: Sequence[tuple[str, Mapping[str, float], bool]]) -> list[dict]:
    """The chart's rows, each adding up to 1 (#13426).

    ``rows`` is ``(timestamp, {named golfer: chance}, has a Field line)`` in time
    order. A row used to print each golfer's price as it was read and cap only
    "Field", so most Masters rows totalled over 120 percent and one Valero row
    totalled 947.

    * Named golfers at 1 or less keep their number, so the newest point is still
      the number on the page, and "Field" is what they leave. A small field where
      somebody has no price yet leaves something too, and says so the same way.
    * Named golfers over 1 are each divided by their total.
    * Once a golfer has won, that golfer's number is the one that is right: the
      others hold prices from before the finish. They share what it leaves. Only
      the run of rows at the end counts, so one odd reading in the middle of the
      week cannot empty its row.
    """
    winner: str | None = None
    won_from = len(rows)
    if rows and rows[-1][1]:
        leader, chance = max(rows[-1][1].items(), key=lambda kv: kv[1])
        if chance >= _WON_AT:
            winner = leader
            while won_from and rows[won_from - 1][1].get(leader, 0.0) >= _WON_AT:
                won_from -= 1

    out: list[dict] = []
    for index, (timestamp, named, has_field) in enumerate(rows):
        total = sum(named.values())
        if winner is not None and index >= won_from:
            lead = min(named[winner], 1.0)
            others = total - named[winner]
            share = min(1.0, (1.0 - lead) / others) if others > 0 else 0.0
            outcomes = {n: lead if n == winner else p * share for n, p in named.items()}
        elif total > 1.0:
            outcomes = {n: p / total for n, p in named.items()}
        else:
            outcomes = dict(named)
        outcomes = {n: round(p, 6) for n, p in outcomes.items()}
        left = round(max(0.0, 1.0 - sum(outcomes.values())), 6)
        if has_field or left > 0.001:
            outcomes["Field"] = left
        out.append({"timestamp": timestamp, "outcomes": outcomes})
    return out


def end_on_the_winner(timeline: list[dict]) -> list[dict]:
    """A finished tournament's last row is the winner alone at 1 (#13426)."""
    if timeline:
        outcomes = timeline[-1]["outcomes"]
        leader = max(outcomes, key=outcomes.__getitem__)
        if leader != "Field" and outcomes[leader] >= _WON_AT:
            timeline[-1] = {
                **timeline[-1],
                "outcomes": {n: 1.0 if n == leader else 0.0 for n in outcomes},
            }
    return timeline


def trim_finished_settled_tail(
    timeline: list[dict],
    *,
    end_day_start: datetime | None,
) -> list[dict]:
    """Drop post-victory flatlined ticks (>=99% settled unchanged) on/after ``end_day_start``."""
    if end_day_start is None or len(timeline) < 2:
        return timeline
    end_floor = _ensure_utc(end_day_start)
    while len(timeline) >= 2:
        last_pt = timeline[-1]
        prev_pt = timeline[-2]
        try:
            last_ts = _ensure_utc(datetime.fromisoformat(str(last_pt["timestamp"])))
        except (ValueError, TypeError, KeyError):
            break
        if last_ts < end_floor:
            break
        o_last = {k: float(v) for k, v in (last_pt.get("outcomes") or {}).items() if k != "Field"}
        o_prev = {k: float(v) for k, v in (prev_pt.get("outcomes") or {}).items() if k != "Field"}
        if not o_last or not o_prev:
            break
        k_last, p_last = max(o_last.items(), key=lambda kv: kv[1])
        k_prev, p_prev = max(o_prev.items(), key=lambda kv: kv[1])
        if p_last < 0.99 or p_prev < 0.99 or k_last != k_prev:
            break
        all_last = last_pt.get("outcomes") or {}
        all_prev = prev_pt.get("outcomes") or {}
        max_delta = max(
            (abs(float(all_last.get(k, 0.0)) - float(all_prev.get(k, 0.0))) for k in set(all_last) | set(all_prev)),
            default=0.0,
        )
        if max_delta <= 0.005:
            timeline.pop()
        else:
            break
    return timeline


def build_golf_blended_timeline(
    tourn_key: str,
    winner_markets: Sequence[DetachedMarket | Any],
    current_entry: Mapping[str, Any],
    snapshots: Sequence[SnapshotReading],
    *,
    build_entry: Callable[[str, list, dict], dict | None] | None = None,
    evaluate_bucket: Callable[
        ...,
        tuple[tuple[tuple[str, float], ...] | None, float, int],
    ]
    | None = None,
    match_key_fn: Callable[[str], str],
    top: int = 10,
    hours: int = 168,
    full_range: bool = False,
    commence_time: datetime | None = None,
    is_live: bool = False,
    max_reading_age: timedelta = timedelta(hours=48),
    full_max_days: int = GOLF_TIMELINE_FULL_MAX_DAYS,
    max_buckets: int = GOLF_TIMELINE_MAX_BUCKETS,
    pre_tee_max_buckets: int = GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS,
    closed_bucket_cache: dict[tuple[int, int], ClosedBucketEntry] | None = None,
    build_stats: dict[str, int] | None = None,
    now: datetime | None = None,
    cancel_event: threading.Event | None = None,
    deadline_monotonic: float | None = None,
    window_first_snap_at: datetime | None = None,
    pass_eval_at: bool = False,
    series_end_cap: datetime | None = None,
    rank_by_peak: bool = False,
    trim_settled_after: datetime | None = None,
) -> dict:
    """Build a ``ProbabilityTimelineResponse``-shaped blended golf history.

    Pure Python over detached data — safe to run inside ``asyncio.to_thread``.

    Timestamp convention (matching ``/api/futures/{id}/probability-timeline``):
    each point in ``timeline`` is stamped with its bucket's **start**
    (``bucket_at.isoformat()``) and carries the blended, field-normalized
    probabilities of the latest in-force readings strictly before bucket close
    (``[bucket_at, eval_at)``).

    Window bounds and bucket widths anchor to the tournament's own readings
    (``series_end = valid_snaps[-1].captured_at`` when snapshots exist), so a
    finished tournament returns the exact same timeline regardless of how many
    days later it is opened.
    """
    if evaluate_bucket is None and build_entry is None:
        raise ValueError("build_golf_blended_timeline requires build_entry or evaluate_bucket")

    _check_abort(cancel_event, deadline_monotonic)
    ref_now = _ensure_utc(now or datetime.now(timezone.utc))
    cap_utc = _ensure_utc(series_end_cap) if series_end_cap is not None else None

    valid_snaps: list[SnapshotReading] = []
    for idx, s in enumerate(snapshots):
        if (idx & 2047) == 0:
            _check_abort(cancel_event, deadline_monotonic)
        if s.probability is None:
            continue
        cap = s.captured_at if s.captured_at.tzinfo is timezone.utc else _ensure_utc(s.captured_at)
        if cap > ref_now:
            continue
        if cap_utc is not None and cap > cap_utc:
            continue
        val_until = (
            s.valid_until
            if (s.valid_until is None or s.valid_until.tzinfo is timezone.utc)
            else _ensure_utc(s.valid_until)
        )
        if (
            cap is s.captured_at
            and val_until is s.valid_until
            and type(s.probability) is float
            and (s.yes_bid is None or type(s.yes_bid) is float)
            and (s.yes_ask is None or type(s.yes_ask) is float)
        ):
            valid_snaps.append(s)
        else:
            valid_snaps.append(
                SnapshotReading(
                    outcome_id=s.outcome_id,
                    captured_at=cap,
                    valid_until=val_until,
                    probability=float(s.probability),
                    yes_bid=float(s.yes_bid) if s.yes_bid is not None else None,
                    yes_ask=float(s.yes_ask) if s.yes_ask is not None else None,
                )
            )
    valid_snaps.sort(key=lambda s: s.captured_at)
    valid_snaps = filter_datagolf_pre_tournament_overwrites(
        winner_markets,
        valid_snaps,
        commence_time=commence_time,
        max_reading_age=max_reading_age,
    )

    _check_abort(cancel_event, deadline_monotonic)
    series_end = valid_snaps[-1].captured_at if valid_snaps else ref_now
    effective_hours = max(1, min(int(hours), full_max_days * 24))
    query_floor = (
        series_end - timedelta(days=full_max_days)
        if full_range
        else series_end - timedelta(hours=effective_hours)
    )
    first_in_window = window_first_snap_at
    if first_in_window is None or first_in_window > series_end:
        first_in_window = next(
            (s.captured_at for s in valid_snaps if query_floor <= s.captured_at <= series_end),
            None,
        )

    cutoff, actual_hours, play_start, _play_boundary, pre_step, unstarted_step = (
        resolve_timeline_window_bounds(
            first_in_window,
            series_end,
            hours=hours,
            full_range=full_range,
            commence_time=commence_time,
            is_live=is_live,
            full_max_days=full_max_days,
            max_buckets=max_buckets,
            pre_tee_max_buckets=pre_tee_max_buckets,
        )
    )

    window_snaps = [s for s in valid_snaps if cutoff <= s.captured_at <= series_end]
    eval_points, bucket_seconds = _plan_eval_points(
        window_snaps,
        play_start=play_start,
        is_live=is_live,
        pre_step=pre_step,
        unstarted_step=unstarted_step,
        max_buckets=max_buckets,
    )

    current_golfers = list(current_entry.get("_all_golfers") or current_entry.get("golfers") or [])
    current_normalized = _is_field_normalized(dict(current_entry))

    def _project_top(golfers_seq: Sequence[Mapping[str, Any]]) -> tuple[list[Mapping[str, Any]], dict[str, str]]:
        chosen = list(golfers_seq[:top])
        mapping: dict[str, str] = {}
        for g in chosen:
            mk = match_key_fn(g.get("name") or "")
            if mk:
                mapping[sys.intern(mk)] = str(g["name"])
        return chosen, mapping

    def _emit_bucket_point(
        bucket_at: datetime,
        pairs: tuple[tuple[str, float], ...],
        overflow: float,
    ) -> None:
        named: dict[str, float] = {}
        unnamed = overflow
        for mk, prob in pairs:
            canonical = top_name_by_key.get(mk)
            if canonical is not None:
                named[canonical] = float(prob)
            else:
                unnamed += prob
        has_field = len(current_golfers) > top
        if named or (has_field and unnamed > 0):
            rows.append((bucket_at.isoformat(), named, has_field))

    top_golfers, top_name_by_key = _project_top(current_golfers)
    peak_floor = (
        (_ensure_utc(commence_time) - timedelta(hours=24))
        if commence_time is not None
        else cutoff
    )
    peak_by_mk_window: dict[str, float] = {}
    peak_by_mk_all: dict[str, float] = {}
    raw_buckets: list[tuple[datetime, tuple[tuple[str, float], ...], float]] = []

    rows: list[tuple[str, dict[str, float], bool]] = []
    evaluated_count = 0
    reused_count = 0
    if winner_markets and eval_points and current_golfers:
        active: dict[int, tuple[tuple[float | None, float | None, float | None], datetime]] = {}
        snap_idx = 0
        total_snaps = len(valid_snaps)
        market_list = list(winner_markets) if evaluate_bucket is None else None
        prev_sig: bytes | None = None
        prev_pairs: tuple[tuple[str, float], ...] | None = None
        prev_overflow = 0.0
        prev_hist_count = 0

        for bucket_at, eval_at in eval_points:
            _check_abort(cancel_event, deadline_monotonic)
            while snap_idx < total_snaps and valid_snaps[snap_idx].captured_at < eval_at:
                s = valid_snaps[snap_idx]
                fresh_until = s.valid_until or s.captured_at
                active[s.outcome_id] = (
                    (s.probability, s.yes_bid, s.yes_ask),
                    fresh_until,
                )
                snap_idx += 1

            floor_at = eval_at - max_reading_age
            snaps_as_of = {
                oid: tuple_val
                for oid, (tuple_val, fresh_until) in active.items()
                if fresh_until >= floor_at
            }
            if not snaps_as_of:
                continue

            sig = _snaps_signature(snaps_as_of)
            cache_slot = (int(bucket_at.timestamp()), int(eval_at.timestamp()))
            cached = closed_bucket_cache.get(cache_slot) if closed_bucket_cache is not None else None
            if not pass_eval_at and cached is not None and cached[0] == sig:
                pairs, overflow, hist_count = cached[1], cached[2], cached[3]
                reused_count += 1
            elif not pass_eval_at and prev_sig is not None and sig == prev_sig:
                pairs, overflow, hist_count = prev_pairs, prev_overflow, prev_hist_count
                reused_count += 1
            else:
                if evaluate_bucket is not None:
                    if pass_eval_at:
                        pairs, overflow, hist_count = evaluate_bucket(
                            snaps_as_of, current_normalized, eval_at
                        )
                    else:
                        pairs, overflow, hist_count = evaluate_bucket(
                            snaps_as_of, current_normalized
                        )
                else:
                    assert build_entry is not None and market_list is not None
                    hist_entry = build_entry(tourn_key, market_list, snaps_as_of)
                    pairs, overflow, hist_count = _extract_bucket_pairs(
                        hist_entry,
                        current_normalized=current_normalized,
                        match_key_fn=match_key_fn,
                    )
                evaluated_count += 1

            prev_sig = sig
            prev_pairs = pairs
            prev_overflow = overflow
            prev_hist_count = hist_count
            if not pass_eval_at and closed_bucket_cache is not None and eval_at <= ref_now:
                closed_bucket_cache[cache_slot] = (sig, pairs, overflow, hist_count)

            if pairs is None:
                continue

            if rank_by_peak:
                raw_buckets.append((bucket_at, pairs, overflow))
                in_peak_win = bucket_at >= peak_floor
                for mk, prob in pairs:
                    p_val = float(prob)
                    if p_val > peak_by_mk_all.get(mk, 0.0):
                        peak_by_mk_all[mk] = p_val
                    if in_peak_win and p_val > peak_by_mk_window.get(mk, 0.0):
                        peak_by_mk_window[mk] = p_val
                continue

            _emit_bucket_point(bucket_at, pairs, overflow)

        if rank_by_peak and raw_buckets:
            peaks = peak_by_mk_window or peak_by_mk_all
            current_golfers = sorted(
                current_golfers,
                key=lambda g: (
                    -peaks.get(match_key_fn(g.get("name") or ""), 0.0),
                    -(float(g["probability"]) if g.get("probability") is not None else 0.0),
                    -(float(g["opening_probability"]) if g.get("opening_probability") is not None else 0.0),
                    str(g.get("name") or ""),
                ),
            )
            top_golfers, top_name_by_key = _project_top(current_golfers)
            for bucket_at, pairs, overflow in raw_buckets:
                _emit_bucket_point(bucket_at, pairs, overflow)

    timeline = rows_that_total_one(rows)
    if trim_settled_after is not None:
        timeline = trim_finished_settled_tail(timeline, end_day_start=trim_settled_after)
    if rank_by_peak:  # a finished tournament
        timeline = end_on_the_winner(timeline)

    if build_stats is not None:
        build_stats["evaluated"] = evaluated_count
        build_stats["reused"] = reused_count
        build_stats["total_buckets"] = len(eval_points)

    outcomes_meta: list[dict] = []
    for idx, g in enumerate(top_golfers, start=1):
        outcomes_meta.append({
            "id": idx,
            "name": g["name"],
            "current_probability": round(float(g["probability"]), 6) if g.get("probability") is not None else None,
            "rank": idx,
            "probability_change_24h": round(float(g["movement_24h"]), 4) if g.get("movement_24h") is not None else None,
            "opening_probability": round(float(g["opening_probability"]), 4) if g.get("opening_probability") is not None else None,
        })
    if len(current_golfers) > top:
        priced = [o["current_probability"] for o in outcomes_meta if o["current_probability"] is not None]
        outcomes_meta.append({
            "id": None,
            "name": "Field",
            "current_probability": round(max(0.0, 1.0 - sum(priced)), 6) if priced else 0.0,
        })

    sources = sorted(set(current_entry.get("market_sources") or []))
    market_ids = list(current_entry.get("market_ids") or [])
    coverage_hours: float | None = None
    observation_times: int | None = len(timeline) if timeline else None
    if len(timeline) >= 2:
        t0 = datetime.fromisoformat(timeline[0]["timestamp"])
        t1 = datetime.fromisoformat(timeline[-1]["timestamp"])
        coverage_hours = round(max(0.0, (t1 - t0).total_seconds() / 3600.0), 2)
    elif len(timeline) == 1:
        coverage_hours = 0.0

    return {
        "market_id": market_ids[0] if market_ids else 0,
        "market_name": f"{current_entry.get('name', tourn_key)} - Winner",
        "sport_category": "golf",
        "source": "blend" if len(sources) > 1 else (sources[0] if sources else "blend"),
        "sources": sources,
        "hours": effective_hours,
        "actual_hours": actual_hours,
        "top": top,
        "bucket_seconds": bucket_seconds,
        "coverage_hours": coverage_hours,
        "observation_times": observation_times,
        "timeline": timeline,
        "outcomes": outcomes_meta,
    }
