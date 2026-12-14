"""Opening value quote-vs-trade validity (#13511 Item 3).

An opening value may be shown, or used to state a change, only when it came
from a trade or a real two-sided quote. The midpoint of an empty or wide
order book (or a one-sided quote with no trade) is not an opening value
(the class of #13485 and #8612).

This module holds ONE read-side validity rule shared by the event and futures
serve paths (``routes/events.py``, ``routes/futures.py``): it verifies each
stored prediction-market opening against its opening-capture snapshot (and
``market_metadata['unpriced_opening_ids']``) before serving it or computing
pregame/movement numbers from it, without mutating stored calibration rows.

Canonical thresholds are imported, never restated:
  * ``FEED_PHANTOM_MIN_SPREAD`` (`0.20`) — spread threshold separating a real
    two-sided quote from an untradeable/wide book (`app.utils.feed_market_quality`).
  * ``is_empty_book_midpoint`` / ``is_bidless_empty_book_midpoint`` — empty-book
    midpoint detection (`app.utils.feed_market_quality`).
  * ``book_refutes_price`` — trade refuted by a tighter live quote
    (`app.utils.kalshi_empty_book`).
  * ``unpriced_opening_ids`` — batch-refused opening ids flagged by A10
    (`app.utils.futures_market_snapshot`).
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import logging
import math
import os
import threading
import time
from typing import Any, Mapping, Optional, Sequence
import weakref

from sqlalchemy import asc, select, text, true
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.feed_market_quality import (
    FEED_PHANTOM_MIN_SPREAD,
    is_bidless_empty_book_midpoint,
    is_empty_book_midpoint,
)
from app.utils.futures_market_snapshot import unpriced_opening_ids
from app.utils.kalshi_empty_book import book_refutes_price

logger = logging.getLogger(__name__)

OPENING_VALIDITY_CACHE_ENABLED = True
_OPENING_VALIDITY_CACHE_ENV = "OPENING_VALIDITY_CACHE_ENABLED"
_OPENING_VALIDITY_L1_MAX = 8192
_OPENING_VALIDITY_L2_TTL_SECONDS = 7 * 86400
_UNTIMED_OPENING_VALIDITY_L2_TTL_SECONDS = 3600
_UNTIMED_CACHE_TAG = "earliest"
_OPENING_VALIDITY_L2_PREFIX = "bainluck:opening_quote_valid:v1"

_l1_lock = threading.Lock()
_l1_cache: OrderedDict[tuple[int, int, str, str], tuple[bool, Optional[float]]] = OrderedDict()
_registered_binds: set[int] = set()


def clear_opening_validity_cache() -> None:
    """Clear the process-local L1 opening-validity cache (tests)."""
    with _l1_lock:
        _l1_cache.clear()


def _evict_bind_l1(bind_id: int) -> None:
    with _l1_lock:
        _registered_binds.discard(bind_id)
        stale_keys = [k for k in _l1_cache if k[0] == bind_id]
        for k in stale_keys:
            _l1_cache.pop(k, None)


def _opening_validity_cache_enabled() -> bool:
    if not OPENING_VALIDITY_CACHE_ENABLED:
        return False
    raw = os.environ.get(_OPENING_VALIDITY_CACHE_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _is_mock_obj(obj: Any) -> bool:
    if obj is None:
        return False
    return getattr(type(obj), "__module__", "").startswith("unittest.mock")


def _real_bind_info(db: Any) -> Optional[tuple[int, str]]:
    """Return ``(id(bind), dialect_name)`` ONLY for real SQLAlchemy binds."""
    if db is None or _is_mock_obj(db):
        return None
    if _is_mock_obj(getattr(db, "execute", None)):
        return None
    bind = getattr(db, "bind", None)
    if bind is not None and not _is_mock_obj(bind):
        sync_eng = getattr(bind, "sync_engine", None)
        if isinstance(sync_eng, Engine):
            bind = sync_eng
        else:
            sync_conn = getattr(bind, "sync_connection", None)
            if isinstance(sync_conn, Connection):
                bind = sync_conn
    if not isinstance(bind, (Engine, Connection)):
        sync_sess = getattr(db, "sync_session", None)
        if sync_sess is not None and not _is_mock_obj(sync_sess):
            cand = getattr(sync_sess, "bind", None)
            if isinstance(cand, (Engine, Connection)):
                bind = cand
    if not isinstance(bind, (Engine, Connection)):
        get_bind = getattr(db, "get_bind", None)
        if callable(get_bind):
            try:
                cand = get_bind()
                if isinstance(cand, (Engine, Connection)):
                    bind = cand
            except Exception:
                # Unbound session or test double without a real bind; skip L1/L2 cache.
                logger.debug(
                    "opening_quote_validity: get_bind unavailable; bypassing cache",
                    exc_info=True,
                )
    if bind is None or _is_mock_obj(bind) or not isinstance(bind, (Engine, Connection)):
        return None
    if isinstance(bind, Connection):
        bind = bind.engine
    dialect = getattr(bind, "dialect", None)
    dname = getattr(dialect, "name", None)
    if not isinstance(dname, str) or dname not in {"postgresql", "sqlite"}:
        return None
    bind_id = id(bind)
    with _l1_lock:
        if bind_id not in _registered_binds:
            try:
                weakref.finalize(bind, _evict_bind_l1, bind_id)
                _registered_binds.add(bind_id)
            except TypeError:
                # Custom Engine subclasses without weakref support rely on _OPENING_VALIDITY_L1_MAX bounding.
                logger.debug(
                    "opening_quote_validity: bind %s is not weakref-capable",
                    type(bind).__name__,
                )
    return bind_id, dname


def _l2_redis_key(oid: int, cap_iso: str, prob_str: str) -> str:
    return f"{_OPENING_VALIDITY_L2_PREFIX}:{oid}:{cap_iso}:{prob_str}"


def _l1_get(key: tuple[int, int, str, str]) -> Optional[bool]:
    with _l1_lock:
        entry = _l1_cache.get(key)
        if entry is None:
            return None
        val, expires_at = entry
        if expires_at is not None and time.monotonic() >= expires_at:
            _l1_cache.pop(key, None)
            return None
        _l1_cache.move_to_end(key)
        return val


def _l1_set_many(items: Mapping[tuple[int, int, str, str], bool]) -> None:
    if not items:
        return
    now_mono = time.monotonic()
    with _l1_lock:
        for k, v in items.items():
            expires_at = (
                now_mono + _UNTIMED_OPENING_VALIDITY_L2_TTL_SECONDS
                if k[2] == _UNTIMED_CACHE_TAG
                else None
            )
            _l1_cache[k] = (bool(v), expires_at)
            _l1_cache.move_to_end(k)
        while len(_l1_cache) > _OPENING_VALIDITY_L1_MAX:
            _l1_cache.popitem(last=False)


_BOOK_DECIMALS = 4
_OPENING_MATCH_TOLERANCE = 0.01
_UNTIMED_PROVENANCE_TOLERANCE = 0.0051
_PREDICTION_MARKET_SOURCES = frozenset({"kalshi", "polymarket"})


def _to_finite_float(value: Any) -> Optional[float]:
    """Return finite ``float(value)`` for real numeric scalars, else ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    f = float(value)
    if not math.isfinite(f):
        return None
    return f


def _coerce_utc_dt(value: Any) -> Optional[datetime]:
    """Return an aware UTC datetime for real ``datetime`` objects, else ``None``."""
    if not isinstance(value, datetime):
        return None
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def is_real_two_sided_quote(yes_bid: Any, yes_ask: Any) -> bool:
    """True when ``yes_bid`` and ``yes_ask`` form a real, tight two-sided quote.

    Requires positive bid (`> 0`), non-ceiling ask (`< 1`), valid ordering
    (`bid < ask`), and spread strictly tighter than ``FEED_PHANTOM_MIN_SPREAD`` (`0.20`).
    """
    bid = _to_finite_float(yes_bid)
    ask = _to_finite_float(yes_ask)
    if bid is None or ask is None:
        return False
    if not (0.0 < bid < ask < 1.0):
        return False
    return round(ask - bid, _BOOK_DECIMALS) < FEED_PHANTOM_MIN_SPREAD


def is_valid_opening_trade(
    last_price: Any,
    yes_bid: Any = None,
    yes_ask: Any = None,
) -> bool:
    """True when a real trade exists (`0 < last_price < 1`) not refuted by the book."""
    lp = _to_finite_float(last_price)
    if lp is None or not (0.0 < lp < 1.0):
        return False
    bid = _to_finite_float(yes_bid)
    ask = _to_finite_float(yes_ask)
    return not book_refutes_price(bid, ask, lp)


def opening_capture_is_supported(
    yes_bid: Any,
    yes_ask: Any,
    last_price: Any,
    *,
    opening_probability: Any = None,
) -> bool:
    """Write/capture rule: True iff opening came from a trade or real two-sided quote.

    When ``opening_probability`` is supplied:
      * A real two-sided quote must bracket it (within ``_OPENING_MATCH_TOLERANCE``)
        and must not itself be an empty/bidless empty-book midpoint unless supported
        by an actual trade at that level.
      * A valid trade on a wide or one-sided book only supports an opening that
        reflects that trade (within ``_OPENING_MATCH_TOLERANCE``), preventing a
        wide-book midpoint from borrowing an unrelated earlier fill.
    """
    op = _to_finite_float(opening_probability) if opening_probability is not None else None
    bid = _to_finite_float(yes_bid)
    ask = _to_finite_float(yes_ask)
    lp = _to_finite_float(last_price)

    has_trade_match = is_valid_opening_trade(lp, bid, ask) and (
        op is None or round(abs(op - float(lp)), 6) <= _OPENING_MATCH_TOLERANCE
    )
    if op is not None and (
        is_empty_book_midpoint(op, bid, ask)
        or is_bidless_empty_book_midpoint(op, bid, ask)
    ):
        return has_trade_match

    if is_real_two_sided_quote(bid, ask):
        assert bid is not None and ask is not None
        if op is None:
            return True
        return (
            round(op - bid, 6) >= -_OPENING_MATCH_TOLERANCE
            and round(op - ask, 6) <= _OPENING_MATCH_TOLERANCE
        )

    return has_trade_match


def opening_snapshot_supports_opening(
    opening_probability: Any,
    yes_bid: Any,
    yes_ask: Any,
    last_price: Any,
) -> bool:
    """Read-side check against an outcome's opening-capture snapshot.

    Non-order-book snapshots (all three quote/trade fields ``None``, e.g.
    traditional sportsbooks or pre-book historical captures) fail open (``True``),
    matching ``#8612`` A10's no-book arm. Any recorded order-book or trade
    evidence must satisfy :func:`opening_capture_is_supported`.
    """
    bid = _to_finite_float(yes_bid)
    ask = _to_finite_float(yes_ask)
    lp = _to_finite_float(last_price)
    if bid is None and ask is None and lp is None:
        return True
    return opening_capture_is_supported(
        bid,
        ask,
        lp,
        opening_probability=opening_probability,
    )


def _detect_dialect_name(db: Any) -> str:
    """Detect the SQL dialect name across AsyncSessions and sync-wrapped test doubles."""
    candidates = (
        db,
        getattr(db, "sync_session", None),
        getattr(db, "_session", None),
        getattr(db, "session", None),
        getattr(db, "_db", None),
    )
    for candidate in candidates:
        if candidate is None:
            continue
        bind = getattr(candidate, "bind", None)
        if bind is None:
            get_bind = getattr(candidate, "get_bind", None)
            if callable(get_bind):
                try:
                    bind = get_bind()
                except Exception:
                    bind = None
        dialect = getattr(bind, "dialect", None)
        raw_name = getattr(dialect, "name", None)
        if isinstance(raw_name, str) and raw_name:
            return raw_name
    return "postgresql"


async def load_unsupported_opening_ids(
    db: AsyncSession,
    outcomes: Sequence[Any],
    market_map: Mapping[int, Any],
) -> set[int]:
    """Return outcome IDs whose stored ``opening_probability`` lacks quote/trade support.

    Combines A10 metadata (`unpriced_opening_ids`) with a single batched lookup
    against `futures_odds_snapshots` for prediction-market (`kalshi` /
    `polymarket`) outcomes carrying a numeric `opening_probability`.

    Fail-open on missing snapshots, finite `AsyncMock(side_effect=...)` test
    doubles, or SQLite/unit harnesses without Postgres `LATERAL` support.
    """
    from app.models import FuturesOddsSnapshot, FuturesOutcome

    unsupported: set[int] = set()
    for market in market_map.values():
        unsupported |= unpriced_opening_ids(market)

    opening_by_id: dict[int, float] = {}
    cache_meta_by_id: dict[int, tuple[str, str]] = {}
    timed_ids: list[int] = []
    untimed_ids: list[int] = []

    bind_info = _real_bind_info(db) if _opening_validity_cache_enabled() else None
    now_utc = datetime.now(timezone.utc)

    for outcome in outcomes:
        oid = getattr(outcome, "id", None)
        if isinstance(oid, bool) or not isinstance(oid, int):
            continue
        if oid in unsupported:
            continue
        mid = getattr(outcome, "market_id", None)
        market = market_map.get(mid) if not isinstance(mid, bool) and isinstance(mid, int) else None
        source = getattr(market, "source", None)
        if not isinstance(source, str) or source not in _PREDICTION_MARKET_SOURCES:
            continue
        op = _to_finite_float(getattr(outcome, "opening_probability", None))
        if op is None:
            continue

        cap_raw = getattr(outcome, "opening_captured_at", None)
        cap_dt = _coerce_utc_dt(cap_raw)
        if cap_dt is not None:
            opening_by_id[oid] = op
            # Only cache closed [t - 1s, t + 2s) snapshot windows (timed and >= 5s old).
            if (now_utc - cap_dt) >= timedelta(seconds=5):
                cache_meta_by_id[oid] = (cap_dt.isoformat(), f"{op:.6f}")
            timed_ids.append(oid)
        elif cap_raw is None:
            # Explicit NULL (never captured timestamp): only untimed outcomes are
            # checked against earliest snapshot when provenance matches. MagicMock
            # attributes are neither datetime nor None and are intentionally skipped.
            # Cached under a short TTL only once an earliest snapshot has arrived
            # (or the market itself is settled/closed), so uncaptured live markets
            # never cache empty misses while repeat rebuilds avoid rescanning history.
            opening_by_id[oid] = op
            cache_meta_by_id[oid] = (_UNTIMED_CACHE_TAG, f"{op:.6f}")
            untimed_ids.append(oid)

    if not timed_ids and not untimed_ids:
        return unsupported

    if bind_info is not None:
        bind_id, cache_dialect = bind_info
        miss_timed_ids: list[int] = []
        miss_untimed_ids: list[int] = []
        l2_candidates: list[tuple[int, str, str, bool]] = []

        for is_timed, id_list in ((True, timed_ids), (False, untimed_ids)):
            for oid in id_list:
                meta = cache_meta_by_id.get(oid)
                if meta is None:
                    if is_timed:
                        miss_timed_ids.append(oid)
                    else:
                        miss_untimed_ids.append(oid)
                    continue
                cap_iso, prob_str = meta
                l1_val = _l1_get((bind_id, oid, cap_iso, prob_str))
                if l1_val is not None:
                    if l1_val:
                        unsupported.add(oid)
                else:
                    l2_candidates.append((oid, cap_iso, prob_str, is_timed))

        if l2_candidates and cache_dialect == "postgresql":
            try:
                from app.utils.request_cache import OK, bounded_redis_call, get_shared_async_redis

                client = await get_shared_async_redis()
                if client is not None:
                    keys = [_l2_redis_key(oid, c, p) for oid, c, p, _ in l2_candidates]
                    res = await bounded_redis_call(lambda: client.mget(keys))
                    if res.status == OK and isinstance(res.value, (list, tuple)):
                        l1_fill: dict[tuple[int, int, str, str], bool] = {}
                        remaining: list[tuple[int, str, str, bool]] = []
                        for (oid, c, p, is_timed), raw_val in zip(l2_candidates, res.value):
                            decoded = (
                                raw_val.decode("utf-8", errors="ignore")
                                if isinstance(raw_val, (bytes, bytearray))
                                else raw_val
                            )
                            if decoded in ("0", "1"):
                                is_unsup = decoded == "1"
                                l1_fill[(bind_id, oid, c, p)] = is_unsup
                                if is_unsup:
                                    unsupported.add(oid)
                            else:
                                remaining.append((oid, c, p, is_timed))
                        _l1_set_many(l1_fill)
                        l2_candidates = remaining
            except Exception:
                logger.debug("opening_quote_validity L2 read failed open", exc_info=True)

        for oid, _c, _p, is_timed in l2_candidates:
            if is_timed:
                miss_timed_ids.append(oid)
            else:
                miss_untimed_ids.append(oid)
    else:
        miss_timed_ids = timed_ids
        miss_untimed_ids = untimed_ids

    if not miss_timed_ids and not miss_untimed_ids:
        return unsupported

    dialect_name = _detect_dialect_name(db)
    resolved_results: dict[int, bool] = {}

    if miss_timed_ids:
        timed_ok = True
        try:
            rows = await _fetch_timed_opening_snapshots(
                db, miss_timed_ids, dialect_name=dialect_name, FuturesOddsSnapshot=FuturesOddsSnapshot, FuturesOutcome=FuturesOutcome
            )
        except StopAsyncIteration:
            rows = []
            timed_ok = False
        if timed_ok:
            for oid in miss_timed_ids:
                resolved_results[oid] = False
        for row in rows:
            parsed = _unpack_snapshot_row(row)
            if parsed is None:
                continue
            oid, yes_bid, yes_ask, last_price, _ = parsed
            op = opening_by_id.get(oid)
            if op is None:
                continue
            if not opening_snapshot_supports_opening(op, yes_bid, yes_ask, last_price):
                unsupported.add(oid)
                if timed_ok:
                    resolved_results[oid] = True

    if miss_untimed_ids:
        untimed_ok = True
        try:
            rows = await _fetch_earliest_opening_snapshots(
                db, miss_untimed_ids, dialect_name=dialect_name, FuturesOddsSnapshot=FuturesOddsSnapshot, FuturesOutcome=FuturesOutcome
            )
        except StopAsyncIteration:
            rows = []
            untimed_ok = False
        provenance_matched_untimed: set[int] = set()
        for row in rows:
            parsed = _unpack_snapshot_row(row)
            if parsed is None:
                continue
            oid, yes_bid, yes_ask, last_price, snap_prob = parsed
            op = opening_by_id.get(oid)
            sp = _to_finite_float(snap_prob)
            if op is None or sp is None:
                continue
            # Provenance check: only apply the earliest snapshot to an untimed
            # outcome if that snapshot actually carries the same opening price.
            if abs(sp - op) > _UNTIMED_PROVENANCE_TOLERANCE:
                continue
            provenance_matched_untimed.add(oid)
            if not opening_snapshot_supports_opening(op, yes_bid, yes_ask, last_price):
                unsupported.add(oid)
                if untimed_ok:
                    resolved_results[oid] = True
            elif untimed_ok:
                resolved_results[oid] = False
        if untimed_ok:
            # Resolved/closed markets will not receive new earliest snapshots even
            # if provenance did not match; open uncaptured ones stay uncached.
            for oid in miss_untimed_ids:
                if oid in provenance_matched_untimed:
                    continue
                outcome = next((o for o in outcomes if getattr(o, "id", None) == oid), None)
                mid = getattr(outcome, "market_id", None) if outcome is not None else None
                mkt = market_map.get(mid) if not isinstance(mid, bool) and isinstance(mid, int) else None
                if getattr(mkt, "status", None) in ("resolved", "closed"):
                    resolved_results[oid] = False

    if bind_info is not None and resolved_results:
        bind_id, cache_dialect = bind_info
        to_l1: dict[tuple[int, int, str, str], bool] = {}
        to_l2: list[tuple[str, bool, int]] = []
        for oid, is_unsup in resolved_results.items():
            meta = cache_meta_by_id.get(oid)
            if meta is None:
                continue
            cap_iso, prob_str = meta
            to_l1[(bind_id, oid, cap_iso, prob_str)] = is_unsup
            if cache_dialect == "postgresql":
                ttl = (
                    _UNTIMED_OPENING_VALIDITY_L2_TTL_SECONDS
                    if cap_iso == _UNTIMED_CACHE_TAG
                    else _OPENING_VALIDITY_L2_TTL_SECONDS
                )
                to_l2.append((_l2_redis_key(oid, cap_iso, prob_str), is_unsup, ttl))
        _l1_set_many(to_l1)
        if to_l2:
            try:
                from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

                client = await get_shared_async_redis()
                if client is not None:
                    def _write_pipe():
                        pipe = client.pipeline()
                        for key, val, ttl in to_l2:
                            pipe.setex(key, ttl, "1" if val else "0")
                        return pipe.execute()

                    await bounded_redis_call(_write_pipe)
            except Exception:
                logger.debug("opening_quote_validity L2 write failed open", exc_info=True)

    return unsupported


def _unpack_snapshot_row(
    row: Any,
) -> Optional[tuple[int, Optional[float], Optional[float], Optional[float], Optional[float]]]:
    try:
        oid, yes_bid, yes_ask, last_price, snap_prob = row
    except (TypeError, ValueError):
        return None
    if isinstance(oid, bool) or not isinstance(oid, int):
        return None
    return (
        oid,
        _to_finite_float(yes_bid),
        _to_finite_float(yes_ask),
        _to_finite_float(last_price),
        _to_finite_float(snap_prob),
    )


async def _fetch_timed_opening_snapshots(
    db: AsyncSession,
    outcome_ids: list[int],
    *,
    dialect_name: str,
    FuturesOddsSnapshot: Any,
    FuturesOutcome: Any,
) -> list[Any]:
    if dialect_name == "postgresql":
        snap_lateral = (
            select(
                FuturesOddsSnapshot.yes_bid,
                FuturesOddsSnapshot.yes_ask,
                FuturesOddsSnapshot.last_price,
                FuturesOddsSnapshot.probability,
            )
            .where(
                FuturesOddsSnapshot.outcome_id == FuturesOutcome.id,
                FuturesOddsSnapshot.captured_at
                >= FuturesOutcome.opening_captured_at - text("INTERVAL '1 second'"),
                FuturesOddsSnapshot.captured_at
                < FuturesOutcome.opening_captured_at + text("INTERVAL '2 seconds'"),
            )
            .order_by(asc(FuturesOddsSnapshot.captured_at))
            .limit(1)
            .lateral("opening_snap")
        )
        stmt = (
            select(
                FuturesOutcome.id,
                snap_lateral.c.yes_bid,
                snap_lateral.c.yes_ask,
                snap_lateral.c.last_price,
                snap_lateral.c.probability,
            )
            .select_from(FuturesOutcome)
            .join(snap_lateral, true())
            .where(FuturesOutcome.id.in_(outcome_ids))
        )
        return list((await db.execute(stmt)).all())

    # Portable Python-matched fallback for non-PostgreSQL backends (e.g. SQLite tests).
    stmt = (
        select(
            FuturesOddsSnapshot.outcome_id,
            FuturesOddsSnapshot.captured_at,
            FuturesOddsSnapshot.yes_bid,
            FuturesOddsSnapshot.yes_ask,
            FuturesOddsSnapshot.last_price,
            FuturesOddsSnapshot.probability,
        )
        .where(FuturesOddsSnapshot.outcome_id.in_(outcome_ids))
        .order_by(asc(FuturesOddsSnapshot.captured_at))
    )
    snaps = list((await db.execute(stmt)).all())
    out_rows = list(
        (
            await db.execute(
                select(FuturesOutcome.id, FuturesOutcome.opening_captured_at).where(
                    FuturesOutcome.id.in_(outcome_ids)
                )
            )
        ).all()
    )
    target_by_id: dict[int, datetime] = {}
    for oid, cap_dt in out_rows:
        dt = _coerce_utc_dt(cap_dt)
        if dt is not None:
            target_by_id[oid] = dt

    matched: list[tuple[int, Any, Any, Any, Any]] = []
    seen: set[int] = set()
    for row in snaps:
        try:
            oid, cap_at, yes_bid, yes_ask, last_price, prob = row
        except (TypeError, ValueError):
            continue
        if oid in seen:
            continue
        target = target_by_id.get(oid)
        dt = _coerce_utc_dt(cap_at)
        if target is None or dt is None:
            continue
        if (target - timedelta(seconds=1)) <= dt < (target + timedelta(seconds=2)):
            seen.add(oid)
            matched.append((oid, yes_bid, yes_ask, last_price, prob))
    return matched


async def _fetch_earliest_opening_snapshots(
    db: AsyncSession,
    outcome_ids: list[int],
    *,
    dialect_name: str,
    FuturesOddsSnapshot: Any,
    FuturesOutcome: Any,
) -> list[Any]:
    if dialect_name == "postgresql":
        snap_lateral = (
            select(
                FuturesOddsSnapshot.yes_bid,
                FuturesOddsSnapshot.yes_ask,
                FuturesOddsSnapshot.last_price,
                FuturesOddsSnapshot.probability,
            )
            .where(FuturesOddsSnapshot.outcome_id == FuturesOutcome.id)
            .order_by(asc(FuturesOddsSnapshot.captured_at))
            .limit(1)
            .lateral("earliest_snap")
        )
        stmt = (
            select(
                FuturesOutcome.id,
                snap_lateral.c.yes_bid,
                snap_lateral.c.yes_ask,
                snap_lateral.c.last_price,
                snap_lateral.c.probability,
            )
            .select_from(FuturesOutcome)
            .join(snap_lateral, true())
            .where(FuturesOutcome.id.in_(outcome_ids))
        )
        return list((await db.execute(stmt)).all())

    stmt = (
        select(
            FuturesOddsSnapshot.outcome_id,
            FuturesOddsSnapshot.yes_bid,
            FuturesOddsSnapshot.yes_ask,
            FuturesOddsSnapshot.last_price,
            FuturesOddsSnapshot.probability,
        )
        .where(FuturesOddsSnapshot.outcome_id.in_(outcome_ids))
        .order_by(asc(FuturesOddsSnapshot.captured_at))
    )
    matched: list[tuple[int, Any, Any, Any, Any]] = []
    seen: set[int] = set()
    for row in (await db.execute(stmt)).all():
        parsed = _unpack_snapshot_row(row)
        if parsed is None or parsed[0] in seen:
            continue
        seen.add(parsed[0])
        matched.append(parsed)
    return matched
