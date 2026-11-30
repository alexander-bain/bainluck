"""Bounded single-outcome snapshot fetch for long futures history charts (#14002).

Pure query helper with zero ``app.routes`` imports so CodeQL cannot form an
import cycle and route-level AST guards on ``routes/futures.py`` stay focused on
endpoint handlers.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import DateTime, cast, func, literal, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import FuturesOddsSnapshot

_SINGLE_OUTCOME_DENSE_THRESHOLD = 360
_SINGLE_OUTCOME_TARGET_BUCKETS = 180

_SINGLE_OUTCOME_TIMESTAMPS_SQL = text(
    """
    WITH target_snaps AS (
        SELECT
            captured_at,
            probability,
            yes_bid
        FROM futures_odds_snapshots
        WHERE outcome_id = :target_oid
          AND captured_at >= :cutoff
    ),
    per_instant AS MATERIALIZED (
        SELECT
            captured_at,
            floor(extract(epoch FROM captured_at) / :bucket_sec)::bigint AS bucket,
            avg(probability) AS avg_p,
            max(probability) AS max_p,
            min(probability) AS min_p,
            max(probability) FILTER (WHERE yes_bid IS NULL OR yes_bid > 0) AS sup_max_p,
            min(probability) FILTER (WHERE yes_bid IS NULL OR yes_bid > 0) AS sup_min_p
        FROM target_snaps
        GROUP BY captured_at
    ),
    stats AS MATERIALIZED (
        SELECT count(*) AS n_instants FROM per_instant
    ),
    selected_instants AS (
        SELECT captured_at
        FROM per_instant, stats
        WHERE stats.n_instants <= :dense_threshold
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant, stats
            WHERE stats.n_instants > :dense_threshold
            ORDER BY bucket, captured_at ASC
        ) b_first
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant, stats
            WHERE stats.n_instants > :dense_threshold
            ORDER BY bucket, captured_at DESC
        ) b_last
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant, stats
            WHERE stats.n_instants > :dense_threshold
            ORDER BY bucket, avg_p DESC NULLS LAST, captured_at ASC
        ) b_avg_max
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant, stats
            WHERE stats.n_instants > :dense_threshold
            ORDER BY bucket, avg_p ASC NULLS LAST, captured_at ASC
        ) b_avg_min
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant, stats
            WHERE stats.n_instants > :dense_threshold
            ORDER BY bucket, max_p DESC NULLS LAST, captured_at ASC
        ) b_max_max
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant, stats
            WHERE stats.n_instants > :dense_threshold
            ORDER BY bucket, min_p ASC NULLS LAST, captured_at ASC
        ) b_min_min
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant, stats
            WHERE stats.n_instants > :dense_threshold
            ORDER BY bucket, sup_max_p DESC NULLS LAST, captured_at ASC
        ) b_sup_max
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant, stats
            WHERE stats.n_instants > :dense_threshold
            ORDER BY bucket, sup_min_p ASC NULLS LAST, captured_at ASC
        ) b_sup_min
        UNION ALL
        SELECT max(captured_at) AS captured_at
        FROM futures_odds_snapshots
        WHERE outcome_id = ANY(:all_oids)
          AND captured_at >= :cutoff
          AND EXISTS (SELECT 1 FROM per_instant)
    )
    SELECT DISTINCT captured_at
    FROM selected_instants
    WHERE captured_at IS NOT NULL
    ORDER BY captured_at ASC
    """
)


def session_is_postgres(db: AsyncSession) -> bool:
    """Return True only when ``db`` is bound to a real PostgreSQL engine."""
    try:
        bind = db.get_bind()
    except Exception:
        return False
    dialect = getattr(bind, "dialect", None)
    return getattr(dialect, "name", None) == "postgresql"


async def fetch_single_outcome_window_snapshots(
    db: AsyncSession,
    *,
    target_outcome_id: int,
    all_outcome_ids: list[int],
    cutoff: datetime,
    hours: int,
) -> tuple[list[FuturesOddsSnapshot], set[datetime]]:
    """Fetch bounded full-field snapshot context for a single-outcome long chart (#14002).

    Keeps the target outcome's own sparse series verbatim (<= 360 instants) and,
    on dense long windows (> 360 instants), retains per-bucket first, last, and
    intra-bucket min/max instants for the contender alongside each book's latest
    standing sibling quote per interval via PostgreSQL ``width_bucket`` +
    ``DISTINCT ON``. When ``outcome_id`` is ``None``, callers never use this path.
    """
    if not all_outcome_ids or target_outcome_id not in all_outcome_ids:
        return [], set()

    bucket_sec = max(3600, int((hours * 3600) // _SINGLE_OUTCOME_TARGET_BUCKETS))
    ts_result = await db.execute(
        _SINGLE_OUTCOME_TIMESTAMPS_SQL,
        {
            "target_oid": target_outcome_id,
            "all_oids": all_outcome_ids,
            "cutoff": cutoff,
            "bucket_sec": bucket_sec,
            "dense_threshold": _SINGLE_OUTCOME_DENSE_THRESHOLD,
        },
    )
    target_ts = sorted({row[0] for row in ts_result.all() if row and row[0] is not None})
    if not target_ts:
        return [], set()

    thresholds = [ts + timedelta(microseconds=1) for ts in target_ts]
    max_target_ts = target_ts[-1]
    bucket_expr = func.width_bucket(
        FuturesOddsSnapshot.captured_at,
        cast(literal(thresholds), ARRAY(DateTime(timezone=True))),
    )
    field_stmt = (
        select(FuturesOddsSnapshot)
        .distinct(
            FuturesOddsSnapshot.outcome_id,
            bucket_expr,
            FuturesOddsSnapshot.bookmaker,
        )
        .where(
            FuturesOddsSnapshot.outcome_id.in_(all_outcome_ids),
            FuturesOddsSnapshot.captured_at >= cutoff,
            FuturesOddsSnapshot.captured_at <= max_target_ts,
        )
        .order_by(
            FuturesOddsSnapshot.outcome_id,
            bucket_expr,
            FuturesOddsSnapshot.bookmaker,
            FuturesOddsSnapshot.captured_at.desc(),
            FuturesOddsSnapshot.id.desc(),
        )
    )
    field_result = await db.execute(field_stmt)
    field_rows = sorted(
        field_result.scalars().all(),
        key=lambda row: (row.captured_at, getattr(row, "id", 0)),
    )
    return field_rows, set(target_ts)
