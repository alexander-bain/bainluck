"""Expand folded (deduplicated) futures snapshot runs when reading charts (#14185).

Nightly/retention snapshot folding (``app.tasks.retention``) collapses consecutive
unchanged readings for an ``(outcome_id, bookmaker)`` into a single keeper row
bearing:

* ``captured_at``   -- first instant the run was observed,
* ``valid_until``   -- last instant the run was confirmed, and
* ``reading_count`` -- total number of observations folded into the keeper.

Without reading ``valid_until`` and ``reading_count``, chart endpoints emit only
a single point at ``captured_at`` for an arbitrarily long flat stretch, causing
linear-interpolating clients (Web and iOS) to draw a diagonal slope across a
held price and truncate trailing flat runs back to their first observation.

CRITICAL INVARIANT: ``_bridge_valid_until`` in ``retention.py`` also stamps
``valid_until = next_captured_at`` on single-reading rows (``reading_count == 1``)
as continuity closure. Only rows with ``reading_count > 1`` represent multiple
confirmed observations at the same price; rows with ``reading_count <= 1`` MUST
NEVER be expanded here.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from operator import attrgetter
from typing import Any, Iterable, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(slots=True)
class FoldedSnapshotPoint:
    """Lightweight snapshot projection emitted when expanding a folded keeper."""

    id: int
    outcome_id: int
    bookmaker: str
    probability: float | None
    captured_at: datetime
    american_odds: int | None = None
    yes_bid: float | None = None
    yes_ask: float | None = None
    last_price: float | None = None
    valid_until: datetime | None = None
    reading_count: int = 1


def is_folded_confirmed_row(row: Any) -> bool:
    """Return True iff ``row`` is a multi-reading folded keeper (``reading_count > 1``)."""
    rc = getattr(row, "reading_count", None)
    if not isinstance(rc, int) or isinstance(rc, bool) or rc <= 1:
        return False
    captured_at = getattr(row, "captured_at", None)
    valid_until = getattr(row, "valid_until", None)
    if not isinstance(captured_at, datetime) or not isinstance(valid_until, datetime):
        return False
    return valid_until > captured_at


def _clone_point(
    row: Any,
    captured_at: datetime,
    *,
    clear_fold_metadata: bool = True,
) -> FoldedSnapshotPoint:
    return FoldedSnapshotPoint(
        id=int(getattr(row, "id", 0) or 0),
        outcome_id=int(row.outcome_id),
        bookmaker=str(getattr(row, "bookmaker", "") or ""),
        probability=float(row.probability) if row.probability is not None else 0.0,
        captured_at=captured_at,
        american_odds=getattr(row, "american_odds", None),
        yes_bid=getattr(row, "yes_bid", None),
        yes_ask=getattr(row, "yes_ask", None),
        last_price=getattr(row, "last_price", None),
        valid_until=None if clear_fold_metadata else getattr(row, "valid_until", None),
        reading_count=1 if clear_fold_metadata else int(getattr(row, "reading_count", 1) or 1),
    )


_ATTR_SORT_KEY = attrgetter("captured_at", "id")


def _row_sort_key(row: Any) -> tuple[datetime, int]:
    return (row.captured_at, int(getattr(row, "id", 0) or 0))


def _fast_sort_rows(rows: list[Any]) -> None:
    try:
        rows.sort(key=_ATTR_SORT_KEY)
    except (AttributeError, TypeError):
        rows.sort(key=_row_sort_key)


def _epoch_to_like_dt(epoch_s: float, template: datetime) -> datetime:
    dt = datetime.fromtimestamp(epoch_s, tz=timezone.utc)
    if template.tzinfo is None:
        return dt.replace(tzinfo=None)
    if template.tzinfo is timezone.utc:
        return dt
    return dt.astimezone(template.tzinfo)


_WINDOW_ROWS_BY_OIDS_SQL = text(
    """
    SELECT
        id,
        outcome_id,
        bookmaker,
        probability::float8,
        captured_at,
        american_odds,
        yes_bid::float8,
        yes_ask::float8,
        last_price::float8,
        valid_until,
        COALESCE(reading_count, 1)
    FROM futures_odds_snapshots
    WHERE outcome_id = ANY(CAST(:oids AS integer[]))
      AND captured_at >= :cutoff
    """
)

_WINDOW_ROWS_BY_MARKET_SQL = text(
    """
    SELECT
        s.id,
        s.outcome_id,
        s.bookmaker,
        s.probability::float8,
        s.captured_at,
        s.american_odds,
        s.yes_bid::float8,
        s.yes_ask::float8,
        s.last_price::float8,
        s.valid_until,
        COALESCE(s.reading_count, 1)
    FROM futures_odds_snapshots s
    JOIN futures_outcomes o ON o.id = s.outcome_id
    WHERE o.market_id = :market_id
      AND s.captured_at >= :cutoff
    """
)


async def fetch_window_snapshot_points(
    db: AsyncSession,
    outcome_ids: Sequence[int],
    cutoff: datetime,
    *,
    market_id: int | None = None,
) -> list[FoldedSnapshotPoint]:
    """Fetch snapshot window rows as lightweight ``FoldedSnapshotPoint`` tuples.

    Avoids SQLAlchemy ORM hydration and ``Decimal`` overhead while keeping the
    exact same query predicates (and deliberately NO SQL ``ORDER BY``, so
    PostgreSQL stays on ``idx_fos_outcome_captured`` instead of scanning
    ``ix_futures_odds_snapshots_captured_at``).
    """
    oids = [int(oid) for oid in outcome_ids if oid is not None]
    if oids:
        res = await db.execute(
            _WINDOW_ROWS_BY_OIDS_SQL,
            {"oids": oids, "cutoff": cutoff},
        )
    elif market_id is not None:
        res = await db.execute(
            _WINDOW_ROWS_BY_MARKET_SQL,
            {"market_id": int(market_id), "cutoff": cutoff},
        )
    else:
        return []

    rows = res.all()
    if not rows:
        return []
    _pt = FoldedSnapshotPoint
    if hasattr(rows[0], "__getitem__"):
        out = [
            _pt(
                r[0],
                r[1],
                r[2] or "",
                r[3],
                r[4],
                r[5],
                r[6],
                r[7],
                r[8],
                r[9],
                r[10] if r[10] is not None else 1,
            )
            for r in rows
        ]
    else:
        out = [
            _pt(
                r.id,
                r.outcome_id,
                r.bookmaker or "",
                r.probability,
                r.captured_at,
                getattr(r, "american_odds", None),
                getattr(r, "yes_bid", None),
                getattr(r, "yes_ask", None),
                getattr(r, "last_price", None),
                getattr(r, "valid_until", None),
                rc if (rc := getattr(r, "reading_count", None)) is not None else 1,
            )
            for r in rows
        ]
    out.sort(key=_ATTR_SORT_KEY)
    return out


def expand_folded_snapshot_rows(
    rows: Sequence[Any] | Iterable[Any],
    *,
    cutoff: datetime | None = None,
    upper_bound: datetime | None = None,
    step_floor_seconds: float | None = None,
    max_points_per_run: int = 360,
    align_interior_to_grid: bool = False,
    deadline: float | None = None,
) -> list[Any]:
    """Expand multi-reading folded keeper rows into explicit points through ``valid_until``.

    Idempotent: emitted points carry ``reading_count=1, valid_until=None`` so
    calling this helper more than once on already-expanded output is a fast-path
    no-op.
    """
    from app.utils.futures_chart_budget import remaining_budget_ms

    if deadline is not None:
        remaining_budget_ms(deadline)
    row_list = list(rows)
    if not row_list:
        return []
    _pt_cls = FoldedSnapshotPoint
    has_folded = False
    for r in row_list:
        if type(r) is _pt_cls:
            if r.reading_count > 1 and r.valid_until is not None and r.valid_until > r.captured_at:
                has_folded = True
                break
        elif is_folded_confirmed_row(r):
            has_folded = True
            break
    if not has_folded:
        if cutoff is None and upper_bound is None:
            return row_list
        # Still preserve existing callers' rows when cutoff filtering wasn't requested;
        # only filter straddling rows added by fetch_straddling_folded_rows if present.
        return row_list

    by_stream: dict[tuple[int, str], list[Any]] = defaultdict(list)
    for row in row_list:
        if type(row) is _pt_cls:
            key = (row.outcome_id, row.bookmaker)
        else:
            key = (int(row.outcome_id), str(getattr(row, "bookmaker", "") or ""))
        by_stream[key].append(row)

    expanded: list[Any] = []
    cap_points = max(2, int(max_points_per_run))
    dt_cache_by_tz: dict[Any, dict[float, datetime]] = {}
    _fromtimestamp = datetime.fromtimestamp
    _utc = timezone.utc

    for stream_idx, stream_rows in enumerate(by_stream.values()):
        if deadline is not None and (stream_idx & 63) == 0:
            remaining_budget_ms(deadline)
        _fast_sort_rows(stream_rows)
        # Deduplicate identical (captured_at, id) when straddling/window fetches overlap.
        # Since stream_rows is sorted by (captured_at, id), duplicates are adjacent.
        deduped: list[Any] = []
        prev_rk: tuple[datetime, int] | None = None
        for r in stream_rows:
            if type(r) is _pt_cls:
                rk = (r.captured_at, r.id)
            else:
                rk = _row_sort_key(r)
            if rk == prev_rk:
                continue
            prev_rk = rk
            deduped.append(r)

        n_deduped = len(deduped)
        for idx, row in enumerate(deduped):
            is_pt = type(row) is _pt_cls
            if is_pt:
                folded = (
                    row.reading_count > 1
                    and row.valid_until is not None
                    and row.valid_until > row.captured_at
                )
            else:
                folded = is_folded_confirmed_row(row)
            if not folded:
                cap_at = row.captured_at
                if cutoff is not None and cap_at < cutoff:
                    continue
                if upper_bound is not None and cap_at > upper_bound:
                    continue
                expanded.append(row)
                continue

            next_row = deduped[idx + 1] if idx + 1 < n_deduped else None
            row_cap: datetime = row.captured_at
            raw_end: datetime = row.valid_until
            if upper_bound is not None and raw_end > upper_bound:
                raw_end = upper_bound

            strict_ceiling: datetime | None = None
            include_end = True
            if next_row is not None and raw_end >= next_row.captured_at:
                # Collision guard: never emit a confirmed repeat at/after a later
                # observation's captured_at on the same (outcome_id, bookmaker) stream.
                strict_ceiling = next_row.captured_at
                include_end = False

            eff_start = row_cap if (cutoff is None or row_cap >= cutoff) else cutoff
            if raw_end < eff_start:
                continue
            if strict_ceiling is not None and eff_start >= strict_ceiling:
                continue

            if row.probability is None:
                # Preserve None-probability row inside window as-is without inventing points.
                if cutoff is None or row_cap >= cutoff:
                    expanded.append(row)
                continue

            rc = max(2, int(row.reading_count))
            total_span_s = max(1.0, (row.valid_until - row_cap).total_seconds())
            run_step_s = max(1.0, total_span_s / max(1, rc - 1))
            step_s = run_step_s
            if step_floor_seconds is not None and step_floor_seconds > 0:
                step_s = max(step_s, float(step_floor_seconds))

            eff_span_s = max(0.0, (raw_end - eff_start).total_seconds())
            if eff_span_s > 0 and (eff_span_s / step_s) > cap_points:
                step_s = eff_span_s / cap_points

            # Hoist immutable row fields once per keeper row instead of getattr per point.
            if is_pt:
                rid = row.id
                roid = row.outcome_id
                rbk = row.bookmaker
                rprob = row.probability
                ram = row.american_odds
                rbid = row.yes_bid
                rask = row.yes_ask
                rlp = row.last_price
            else:
                rid = int(getattr(row, "id", 0) or 0)
                roid = int(row.outcome_id)
                rbk = str(getattr(row, "bookmaker", "") or "")
                rprob = float(row.probability)
                ram = getattr(row, "american_odds", None)
                rbid = getattr(row, "yes_bid", None)
                rask = getattr(row, "yes_ask", None)
                rlp = getattr(row, "last_price", None)

            if align_interior_to_grid and step_floor_seconds is not None and step_floor_seconds > 0:
                floor_s = float(step_floor_seconds)
                grid_s = (
                    math.ceil(step_s / floor_s) * floor_s
                    if step_s > floor_s
                    else floor_s
                )
                last_emitted: datetime | None = None
                if (eff_start < raw_end or include_end) and (
                    strict_ceiling is None or eff_start < strict_ceiling
                ):
                    expanded.append(_pt_cls(rid, roid, rbk, rprob, eff_start, ram, rbid, rask, rlp, None, 1))
                    last_emitted = eff_start

                max_interior = max(0, rc - 2)
                if max_interior > 0 and grid_s < eff_span_s:
                    tz = eff_start.tzinfo
                    eff_epoch = (
                        eff_start.replace(tzinfo=_utc).timestamp()
                        if tz is None
                        else eff_start.timestamp()
                    )
                    tz_cache = dt_cache_by_tz.get(tz)
                    if tz_cache is None:
                        tz_cache = {}
                        dt_cache_by_tz[tz] = tz_cache
                    first_grid_epoch = math.ceil((eff_epoch + 1e-6) / grid_s) * grid_s
                    grid_epoch = first_grid_epoch
                    interior_emitted = 0
                    while interior_emitted < max_interior:
                        ts = tz_cache.get(grid_epoch)
                        if ts is None:
                            if tz is _utc:
                                ts = _fromtimestamp(grid_epoch, _utc)
                            elif tz is None:
                                ts = _fromtimestamp(grid_epoch, _utc).replace(tzinfo=None)
                            else:
                                ts = _fromtimestamp(grid_epoch, _utc).astimezone(tz)
                            tz_cache[grid_epoch] = ts
                        if ts >= raw_end or (strict_ceiling is not None and ts >= strict_ceiling):
                            break
                        expanded.append(_pt_cls(rid, roid, rbk, rprob, ts, ram, rbid, rask, rlp, None, 1))
                        last_emitted = ts
                        interior_emitted += 1
                        grid_epoch += grid_s

                if include_end and raw_end > eff_start:
                    if strict_ceiling is None or raw_end < strict_ceiling:
                        if last_emitted is None or last_emitted < raw_end:
                            expanded.append(_pt_cls(rid, roid, rbk, rprob, raw_end, ram, rbid, rask, rlp, None, 1))
                continue

            step_delta = timedelta(seconds=step_s)
            ts = eff_start
            last_emitted = None
            while ts <= raw_end:
                if strict_ceiling is not None and ts >= strict_ceiling:
                    break
                if ts == raw_end and not include_end:
                    break
                expanded.append(_pt_cls(rid, roid, rbk, rprob, ts, ram, rbid, rask, rlp, None, 1))
                last_emitted = ts
                ts = ts + step_delta

            if include_end and raw_end > eff_start:
                if strict_ceiling is None or raw_end < strict_ceiling:
                    if last_emitted is None or last_emitted < raw_end:
                        expanded.append(_pt_cls(rid, roid, rbk, rprob, raw_end, ram, rbid, rask, rlp, None, 1))

    _fast_sort_rows(expanded)
    return expanded


_STRADDLING_FOLDED_LOOSE_SCAN_SQL = text(
    """
    WITH RECURSIVE pairs AS (
        SELECT o.outcome_id,
               (SELECT s.bookmaker
                  FROM futures_odds_snapshots s
                 WHERE s.outcome_id = o.outcome_id
                 ORDER BY s.bookmaker
                 LIMIT 1) AS bookmaker
          FROM unnest(CAST(:oids AS integer[])) AS o(outcome_id)
        UNION ALL
        SELECT p.outcome_id,
               (SELECT s.bookmaker
                  FROM futures_odds_snapshots s
                 WHERE s.outcome_id = p.outcome_id
                   AND s.bookmaker > p.bookmaker
                 ORDER BY s.bookmaker
                 LIMIT 1)
          FROM pairs p
         WHERE p.bookmaker IS NOT NULL
    )
    SELECT
        s.id,
        s.outcome_id,
        s.bookmaker,
        s.probability::float8 AS probability,
        s.captured_at,
        s.american_odds,
        s.yes_bid::float8 AS yes_bid,
        s.yes_ask::float8 AS yes_ask,
        s.last_price::float8 AS last_price,
        s.valid_until,
        COALESCE(s.reading_count, 1) AS reading_count
    FROM pairs p
    CROSS JOIN LATERAL (
        SELECT
            id,
            outcome_id,
            bookmaker,
            probability,
            captured_at,
            american_odds,
            yes_bid,
            yes_ask,
            last_price,
            valid_until,
            reading_count
        FROM futures_odds_snapshots
        WHERE outcome_id = p.outcome_id
          AND bookmaker = p.bookmaker
          AND bookmaker >= p.bookmaker
          AND bookmaker <= p.bookmaker
          AND captured_at < :cutoff
        ORDER BY captured_at DESC
        LIMIT 1
    ) s
    WHERE p.bookmaker IS NOT NULL
      AND COALESCE(s.reading_count, 1) > 1
      AND s.valid_until IS NOT NULL
      AND s.valid_until >= :cutoff
      AND s.probability IS NOT NULL
    """
)


async def fetch_straddling_folded_rows(
    db: AsyncSession,
    outcome_ids: Sequence[int],
    cutoff: datetime,
    window_rows: Sequence[Any] = (),
) -> list[FoldedSnapshotPoint]:
    """Fetch any pre-``cutoff`` folded keeper rows whose ``valid_until >= cutoff``.

    Walks actual ``(outcome_id, bookmaker)`` pairs via a LAT-P148 recursive
    loose index scan on ``ix_fos_outcome_bookmaker`` so every source an outcome
    actually carries is checked (even when that source wrote zero rows inside
    ``[cutoff, upper_bound]``) and absent sources are never probed.

    The redundant ``bookmaker >= p.bookmaker AND bookmaker <= p.bookmaker``
    range bounds alongside ``bookmaker = p.bookmaker`` prevent PG 14/16/17's
    ``LIMIT 1`` planner from falling back to ``idx_fos_outcome_captured`` with
    ``Filter: bookmaker = ...`` under skewed/low ``n_distinct(bookmaker)`` when
    a source only appeared ``>= cutoff``; they keep PG locked onto
    ``ix_futures_odds_snapshots_outcome_bookmaker_captured`` (P127-3 / LAT-P148),
    while still gracefully using ``idx_fos_outcome_captured`` (with no Sort) on
    minimal test schemas lacking the 3-column index.

    Only invokes PostgreSQL when ``outcome_ids`` is non-empty; callers must gate
    on ``session_is_postgres(db)`` so mocked SQLAlchemy sessions in unit tests
    are untouched.
    """
    _ = window_rows
    oids = sorted({int(oid) for oid in outcome_ids if oid is not None})
    if not oids:
        return []

    res = await db.execute(
        _STRADDLING_FOLDED_LOOSE_SCAN_SQL,
        {"oids": oids, "cutoff": cutoff},
    )

    out: list[FoldedSnapshotPoint] = []
    for raw in res.all():
        out.append(
            FoldedSnapshotPoint(
                id=int(raw[0]),
                outcome_id=int(raw[1]),
                bookmaker=str(raw[2] or ""),
                probability=float(raw[3]),
                captured_at=raw[4],
                american_odds=int(raw[5]) if raw[5] is not None else None,
                yes_bid=float(raw[6]) if raw[6] is not None else None,
                yes_ask=float(raw[7]) if raw[7] is not None else None,
                last_price=float(raw[8]) if raw[8] is not None else None,
                valid_until=raw[9],
                reading_count=int(raw[10] or 1),
            )
        )
    return out
