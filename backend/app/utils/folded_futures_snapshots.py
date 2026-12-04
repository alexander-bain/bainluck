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
from typing import Any, Iterable, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(slots=True)
class FoldedSnapshotPoint:
    """Lightweight snapshot projection emitted when expanding a folded keeper."""

    id: int
    outcome_id: int
    bookmaker: str
    probability: float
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


def _row_sort_key(row: Any) -> tuple[datetime, int]:
    return (row.captured_at, int(getattr(row, "id", 0) or 0))


def _epoch_to_like_dt(epoch_s: float, template: datetime) -> datetime:
    dt = datetime.fromtimestamp(epoch_s, tz=timezone.utc)
    if template.tzinfo is None:
        return dt.replace(tzinfo=None)
    return dt.astimezone(template.tzinfo)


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
    if not any(is_folded_confirmed_row(r) for r in row_list):
        if cutoff is None and upper_bound is None:
            return row_list
        # Still preserve existing callers' rows when cutoff filtering wasn't requested;
        # only filter straddling rows added by fetch_straddling_folded_rows if present.
        return row_list

    by_stream: dict[tuple[int, str], list[Any]] = defaultdict(list)
    for row in row_list:
        key = (int(row.outcome_id), str(getattr(row, "bookmaker", "") or ""))
        by_stream[key].append(row)

    expanded: list[Any] = []
    cap_points = max(2, int(max_points_per_run))

    for stream_idx, stream_rows in enumerate(by_stream.values()):
        if deadline is not None and (stream_idx & 63) == 0:
            remaining_budget_ms(deadline)
        stream_rows.sort(key=_row_sort_key)
        # Deduplicate identical (captured_at, id) when straddling/window fetches overlap.
        deduped: list[Any] = []
        seen_keys: set[tuple[datetime, int]] = set()
        for r in stream_rows:
            rk = _row_sort_key(r)
            if rk in seen_keys:
                continue
            seen_keys.add(rk)
            deduped.append(r)

        for idx, row in enumerate(deduped):
            if not is_folded_confirmed_row(row):
                if cutoff is not None and row.captured_at < cutoff:
                    continue
                if upper_bound is not None and row.captured_at > upper_bound:
                    continue
                expanded.append(row)
                continue

            next_row = deduped[idx + 1] if idx + 1 < len(deduped) else None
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

            eff_start = max(row.captured_at, cutoff) if cutoff is not None else row.captured_at
            if raw_end < eff_start:
                continue
            if strict_ceiling is not None and eff_start >= strict_ceiling:
                continue

            if row.probability is None:
                # Preserve None-probability row inside window as-is without inventing points.
                if cutoff is None or row.captured_at >= cutoff:
                    expanded.append(row)
                continue

            rc = max(2, int(row.reading_count))
            total_span_s = max(1.0, (row.valid_until - row.captured_at).total_seconds())
            run_step_s = max(1.0, total_span_s / max(1, rc - 1))
            step_s = run_step_s
            if step_floor_seconds is not None and step_floor_seconds > 0:
                step_s = max(step_s, float(step_floor_seconds))

            eff_span_s = max(0.0, (raw_end - eff_start).total_seconds())
            if eff_span_s > 0 and (eff_span_s / step_s) > cap_points:
                step_s = eff_span_s / cap_points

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
                    expanded.append(_clone_point(row, eff_start))
                    last_emitted = eff_start

                max_interior = max(0, rc - 2)
                if max_interior > 0 and grid_s < eff_span_s:
                    eff_epoch = (
                        eff_start.replace(tzinfo=timezone.utc).timestamp()
                        if eff_start.tzinfo is None
                        else eff_start.timestamp()
                    )
                    first_grid_epoch = math.ceil((eff_epoch + 1e-6) / grid_s) * grid_s
                    grid_epoch = first_grid_epoch
                    interior_emitted = 0
                    while interior_emitted < max_interior:
                        ts = _epoch_to_like_dt(grid_epoch, eff_start)
                        if ts >= raw_end or (strict_ceiling is not None and ts >= strict_ceiling):
                            break
                        expanded.append(_clone_point(row, ts))
                        last_emitted = ts
                        interior_emitted += 1
                        grid_epoch += grid_s

                if include_end and raw_end > eff_start:
                    if strict_ceiling is None or raw_end < strict_ceiling:
                        if last_emitted is None or last_emitted < raw_end:
                            expanded.append(_clone_point(row, raw_end))
                continue

            step_delta = timedelta(seconds=step_s)
            ts = eff_start
            last_emitted: datetime | None = None
            while ts <= raw_end:
                if strict_ceiling is not None and ts >= strict_ceiling:
                    break
                if ts == raw_end and not include_end:
                    break
                expanded.append(_clone_point(row, ts))
                last_emitted = ts
                ts = ts + step_delta

            if include_end and raw_end > eff_start:
                if strict_ceiling is None or raw_end < strict_ceiling:
                    if last_emitted is None or last_emitted < raw_end:
                        expanded.append(_clone_point(row, raw_end))

    expanded.sort(key=_row_sort_key)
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
