"""Bounded whole-instant thinning and strided fetch for long whole-market charts (#14466).

Pure utility with zero ``app.routes`` imports so CodeQL cannot form an import
cycle. Always selects WHOLE instants (``captured_at`` timestamps across every
outcome and bookmaker) so full-field de-vigging (#4992 / #7747 / #8296) never
receives a partial column.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence, TypeVar

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import FuturesOddsSnapshot
from app.utils.futures_chart_budget import run_budgeted_db_call

#: Maximum whole instants retained when rendering a long multi-outcome chart
#: (``hours > 168`` or ``range=full``). Preserves 7-day charts untouched while
#: keeping long-range ``devigged_consensus_by_time`` and JSON payloads fast
#: and under ``futures_page_cache.MAX_ENTRY_BYTES``.
WHOLE_MARKET_LONG_TARGET_INSTANTS = 360

_EPOCH_UTC = datetime(1970, 1, 1, tzinfo=timezone.utc)

T = TypeVar("T")

_WINDOW_INSTANTS_SQL = text(
    """
    WITH ranked AS (
        SELECT
            id,
            row_number() OVER (PARTITION BY outcome_id ORDER BY captured_at ASC, id ASC) AS rn_first,
            count(*) OVER (PARTITION BY outcome_id) AS n_oid,
            row_number() OVER (
                PARTITION BY outcome_id, FLOOR(EXTRACT(EPOCH FROM captured_at) / :bucket_sec)::bigint
                ORDER BY captured_at DESC, id DESC
            ) AS rn_bin_last
        FROM futures_odds_snapshots
        WHERE outcome_id = ANY(CAST(:ids AS integer[]))
          AND captured_at >= :cutoff
          AND captured_at <= :upper_bound
    )
    SELECT id, n_oid
    FROM ranked
    WHERE n_oid <= :cap OR rn_first = 1 OR rn_bin_last = 1
    """
)


def whole_market_target_instants(n_outcomes: int) -> int:
    """Target instant cap for a long whole-market board, bounded by total points."""
    count = max(1, int(n_outcomes))
    return max(120, min(WHOLE_MARKET_LONG_TARGET_INSTANTS, 7200 // count))


def whole_market_long_bucket_seconds(hours: float, *, max_instants: int = WHOLE_MARKET_LONG_TARGET_INSTANTS) -> int:
    """Return a deterministic UTC bucket width for long whole-market charts."""
    span_hours = max(float(hours), 168.0)
    cap = max(2, int(max_instants))
    return max(3600, int((span_hours * 3600.0) // cap))


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _effective_bucket_seconds(
    first_ts: datetime,
    last_ts: datetime,
    *,
    max_instants: int,
    bucket_seconds: int | None,
) -> int:
    base_bin = max(1, int(bucket_seconds)) if bucket_seconds is not None and bucket_seconds > 0 else 1
    span_sec = (_ensure_utc(last_ts) - _ensure_utc(first_ts)).total_seconds()
    if span_sec <= 0:
        return base_bin
    cap = max(4, int(max_instants))
    return max(base_bin, math.ceil(span_sec / max(1, cap - 3)))


def select_whole_market_kept_instants(
    instants: Iterable[datetime],
    *,
    max_instants: int = WHOLE_MARKET_LONG_TARGET_INSTANTS,
    bucket_seconds: int | None = None,
) -> set[datetime]:
    """Select up to ``max_instants`` whole instants, always keeping endpoints.

    Preserves the earliest and latest instant verbatim, picks the latest instant
    per effective UTC bin so representatives stay ``<= max_instants`` in one
    pass, and keeps uniform striding as a defensive cap guard.
    """
    ordered = sorted(set(instants))
    cap = max(2, int(max_instants))
    if len(ordered) <= cap:
        return set(ordered)

    first_ts = ordered[0]
    last_ts = ordered[-1]
    eff_bin_sec = _effective_bucket_seconds(
        first_ts,
        last_ts,
        max_instants=cap,
        bucket_seconds=bucket_seconds,
    )
    by_bin: dict[int, datetime] = {}
    for ts in ordered:
        b = int((_ensure_utc(ts) - _EPOCH_UTC).total_seconds()) // eff_bin_sec
        by_bin[b] = ts
    candidates = sorted(set(by_bin.values()) | {first_ts, last_ts})

    if len(candidates) <= cap:
        return set(candidates)

    step = max(1, math.ceil(len(candidates) / cap))
    strided = {ts for idx, ts in enumerate(candidates) if idx % step == 0}
    strided.add(first_ts)
    strided.add(last_ts)
    return strided


def filter_time_indexed_by_instants(
    mapping: Mapping[datetime, T],
    kept_instants: set[datetime],
) -> dict[datetime, T]:
    """Return only entries whose instant is in ``kept_instants``."""
    return {ts: val for ts, val in mapping.items() if ts in kept_instants}


def _carried_has_outcome(
    carried_quotes: Mapping[datetime, Mapping[Any, Any]],
    ts: datetime,
    oid: int,
) -> bool:
    slot = carried_quotes.get(ts)
    if not slot:
        return False
    if oid in slot:
        return True
    return any(
        isinstance(book_map, Mapping) and oid in book_map for book_map in slot.values()
    )


def thin_outcome_time_groups_to_instants(
    outcome_time_groups: Mapping[int, Mapping[datetime, list[Any]]],
    kept_instants: set[datetime],
    carried_quotes: Mapping[datetime, Mapping[Any, Any]],
    *,
    max_instants: int = WHOLE_MARKET_LONG_TARGET_INSTANTS,
    bucket_seconds: int | None = None,
) -> dict[int, dict[datetime, list[Any]]]:
    """Thin ``outcome_time_groups`` to ``kept_instants`` without starving staggered outcomes.

    On shared-timestamp markets every kept instant is already in each outcome's
    map, so timestamps stay verbatim. On staggered-timestamp markets (where each
    outcome was polled seconds apart), any outcome missing a bin's shared
    representative ``rep_ts`` is aligned onto ``rep_ts >= ts`` when
    ``carried_quotes[rep_ts]`` holds a live quote for that outcome.
    """
    if not kept_instants:
        return {}
    kept_ordered = sorted(kept_instants)
    eff_bin_sec = _effective_bucket_seconds(
        kept_ordered[0],
        kept_ordered[-1],
        max_instants=max_instants,
        bucket_seconds=bucket_seconds,
    )
    kept_by_bin: dict[int, datetime] = {}
    for ts in kept_ordered:
        b = int((_ensure_utc(ts) - _EPOCH_UTC).total_seconds()) // eff_bin_sec
        kept_by_bin[b] = ts

    thinned: dict[int, dict[datetime, list[Any]]] = {}
    for oid, time_map in outcome_time_groups.items():
        kept_map: dict[datetime, list[Any]] = {}
        for ts, rows in time_map.items():
            if ts in kept_instants:
                kept_map[ts] = rows
        for ts, rows in sorted(time_map.items(), reverse=True):
            if ts in kept_map:
                continue
            b = int((_ensure_utc(ts) - _EPOCH_UTC).total_seconds()) // eff_bin_sec
            rep_ts = kept_by_bin.get(b)
            if (
                rep_ts is not None
                and rep_ts >= ts
                and rep_ts not in kept_map
                and _carried_has_outcome(carried_quotes, rep_ts, oid)
            ):
                kept_map[rep_ts] = rows
        if kept_map:
            thinned[oid] = kept_map
    return thinned


async def fetch_whole_market_strided_snapshots(
    db: AsyncSession,
    *,
    outcome_ids: Sequence[int],
    cutoff: datetime,
    upper_bound: datetime,
    cap: int = WHOLE_MARKET_LONG_TARGET_INSTANTS,
) -> tuple[list[Any], bool]:
    """Fetch bounded per-outcome UTC-bucketed snapshots in ``[cutoff, upper_bound]``."""
    ids = sorted({int(oid) for oid in outcome_ids if oid is not None})
    if not ids:
        return [], False
    eff_cap = max(4, int(cap))
    span_sec = max(3600.0, (_ensure_utc(upper_bound) - _ensure_utc(cutoff)).total_seconds())
    bucket_sec = max(3600, math.ceil(span_sec / max(1, eff_cap - 2)))
    picked = (
        await run_budgeted_db_call(
            db,
            lambda: db.execute(
                _WINDOW_INSTANTS_SQL,
                {
                    "ids": ids,
                    "cutoff": cutoff,
                    "upper_bound": upper_bound,
                    "cap": eff_cap,
                    "bucket_sec": bucket_sec,
                },
            ),
        )
    ).fetchall()
    if not picked:
        return [], False

    picked_ids = [int(r.id) for r in picked]
    thinned = any(int(r.n_oid) > eff_cap for r in picked)
    query = (
        select(FuturesOddsSnapshot)
        .where(FuturesOddsSnapshot.id.in_(picked_ids))
        .order_by(FuturesOddsSnapshot.captured_at, FuturesOddsSnapshot.id)
    )
    rows = list(
        (
            await run_budgeted_db_call(
                db,
                lambda: db.execute(query),
            )
        )
        .scalars()
        .all()
    )
    return rows, thinned
