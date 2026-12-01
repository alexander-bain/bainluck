"""Bounded single-outcome snapshot fetch for long futures history charts (#14002).

Pure query helper with zero ``app.routes`` imports so CodeQL cannot form an
import cycle and route-level AST guards on ``routes/futures.py`` stay focused on
endpoint handlers.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from time import perf_counter

from sqlalchemy import DateTime, cast, func, literal, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import FuturesOddsSnapshot

_SINGLE_OUTCOME_DENSE_THRESHOLD = 360
_SINGLE_OUTCOME_TARGET_BUCKETS = 180

_TARGET_INSTANTS_SQL = text(
    """
    SELECT DISTINCT captured_at
    FROM futures_odds_snapshots
    WHERE outcome_id = :target_oid
      AND captured_at >= :cutoff
    ORDER BY captured_at ASC
    """
)

_MAX_FIELD_TS_SQL = text(
    """
    SELECT max(captured_at)
    FROM futures_odds_snapshots
    WHERE outcome_id = ANY(:all_oids)
      AND captured_at >= :cutoff
    """
)

_SINGLE_OUTCOME_DENSE_TIMESTAMPS_SQL = text(
    """
    WITH field_deltas AS (
        SELECT
            COALESCE(bookmaker, '') AS book,
            captured_at,
            probability - COALESCE(
                LAG(probability) OVER (
                    PARTITION BY outcome_id, COALESCE(bookmaker, '')
                    ORDER BY captured_at ASC, id ASC
                ),
                0.0
            ) AS delta_p,
            CASE
                WHEN LAG(probability) OVER (
                    PARTITION BY outcome_id, COALESCE(bookmaker, '')
                    ORDER BY captured_at ASC, id ASC
                ) IS NULL
                THEN 1
                ELSE 0
            END AS is_first_seen
        FROM futures_odds_snapshots
        WHERE outcome_id = ANY(:all_oids)
          AND captured_at >= :cutoff
          AND probability IS NOT NULL
    ),
    book_delta_by_ts AS (
        SELECT
            book,
            captured_at,
            sum(delta_p) AS ts_delta_p,
            sum(is_first_seen) AS ts_new_outcomes
        FROM field_deltas
        GROUP BY book, captured_at
    ),
    book_field_sum AS MATERIALIZED (
        SELECT
            book,
            captured_at,
            sum(ts_delta_p) OVER (PARTITION BY book ORDER BY captured_at ASC) AS field_sum,
            sum(ts_new_outcomes) OVER (PARTITION BY book ORDER BY captured_at ASC) AS seen_outcomes
        FROM book_delta_by_ts
    ),
    target_snaps AS (
        SELECT
            captured_at,
            COALESCE(bookmaker, '') AS book,
            probability,
            yes_bid
        FROM futures_odds_snapshots
        WHERE outcome_id = :target_oid
          AND captured_at >= :cutoff
          AND probability IS NOT NULL
    ),
    target_with_field AS (
        SELECT
            t.captured_at,
            t.probability,
            t.yes_bid,
            f.field_sum,
            t.probability / NULLIF(f.field_sum, 0.0) AS ratio,
            CASE
                WHEN f.field_sum > 0.0
                 AND f.field_sum <= 1.6
                 AND f.seen_outcomes >= :n_outcomes
                THEN t.probability / f.field_sum
                ELSE t.probability
            END AS est_printed
        FROM target_snaps t
        INNER JOIN book_field_sum f
           ON f.book = t.book
          AND f.captured_at = t.captured_at
    ),
    per_instant AS MATERIALIZED (
        SELECT
            captured_at,
            floor(extract(epoch FROM captured_at) / :bucket_sec)::bigint AS bucket,
            avg(probability) AS avg_p,
            max(probability) AS max_p,
            min(probability) AS min_p,
            max(probability) FILTER (WHERE yes_bid IS NULL OR yes_bid > 0) AS sup_max_p,
            min(probability) FILTER (WHERE yes_bid IS NULL OR yes_bid > 0) AS sup_min_p,
            avg(ratio) AS avg_ratio,
            avg(ratio) FILTER (WHERE yes_bid IS NULL OR yes_bid > 0) AS sup_avg_ratio,
            avg(est_printed) AS avg_est_printed,
            avg(est_printed) FILTER (WHERE yes_bid IS NULL OR yes_bid > 0) AS sup_avg_est_printed,
            max(field_sum) AS max_field_sum,
            min(field_sum) AS min_field_sum
        FROM target_with_field
        GROUP BY captured_at
    ),
    selected_instants AS (
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, captured_at ASC
        ) b_first
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, captured_at DESC
        ) b_last
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, avg_p DESC NULLS LAST, captured_at ASC
        ) b_avg_max
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, avg_p ASC NULLS LAST, captured_at ASC
        ) b_avg_min
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, max_p DESC NULLS LAST, captured_at ASC
        ) b_max_max
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, min_p ASC NULLS LAST, captured_at ASC
        ) b_min_min
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, sup_max_p DESC NULLS LAST, captured_at ASC
        ) b_sup_max
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, sup_min_p ASC NULLS LAST, captured_at ASC
        ) b_sup_min
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, avg_ratio DESC NULLS LAST, captured_at ASC
        ) b_ratio_max
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, avg_ratio ASC NULLS LAST, captured_at ASC
        ) b_ratio_min
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, sup_avg_ratio DESC NULLS LAST, captured_at ASC
        ) b_sup_ratio_max
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, sup_avg_ratio ASC NULLS LAST, captured_at ASC
        ) b_sup_ratio_min
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, avg_est_printed DESC NULLS LAST, captured_at ASC
        ) b_est_max
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, avg_est_printed ASC NULLS LAST, captured_at ASC
        ) b_est_min
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, sup_avg_est_printed DESC NULLS LAST, captured_at ASC
        ) b_sup_est_max
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, sup_avg_est_printed ASC NULLS LAST, captured_at ASC
        ) b_sup_est_min
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, max_field_sum DESC NULLS LAST, captured_at ASC
        ) b_field_max
        UNION ALL
        SELECT captured_at FROM (
            SELECT DISTINCT ON (bucket) captured_at
            FROM per_instant
            ORDER BY bucket, min_field_sum ASC NULLS LAST, captured_at ASC
        ) b_field_min
        UNION ALL
        SELECT max(captured_at) AS captured_at
        FROM book_delta_by_ts
        WHERE EXISTS (SELECT 1 FROM per_instant)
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
    timings: dict[str, int] | None = None,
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

    t_inst = perf_counter()
    sparse_res = await db.execute(
        _TARGET_INSTANTS_SQL,
        {"target_oid": target_outcome_id, "cutoff": cutoff},
    )
    target_instants = [row[0] for row in sparse_res.all() if row and row[0] is not None]
    if timings is not None:
        timings["instants_ms"] = round((perf_counter() - t_inst) * 1000)
        timings["instants_rows"] = len(target_instants)
    if not target_instants:
        if timings is not None:
            timings["mode_dense"] = 0
            timings["dense_ms"] = 0
            timings["dense_rows"] = 0
            timings["field_ms"] = 0
            timings["field_rows"] = 0
        return [], set()

    if len(target_instants) <= _SINGLE_OUTCOME_DENSE_THRESHOLD:
        t_max = perf_counter()
        max_field_res = await db.execute(
            _MAX_FIELD_TS_SQL,
            {"all_oids": all_outcome_ids, "cutoff": cutoff},
        )
        max_field_ts = max_field_res.scalar_one_or_none()
        target_ts_set = set(target_instants)
        if max_field_ts is not None:
            target_ts_set.add(max_field_ts)
        target_ts = sorted(target_ts_set)
        if timings is not None:
            timings["mode_dense"] = 0
            timings["max_field_ts_ms"] = round((perf_counter() - t_max) * 1000)
            timings["dense_ms"] = 0
            timings["dense_rows"] = 0
    else:
        bucket_sec = max(3600, int((hours * 3600) // _SINGLE_OUTCOME_TARGET_BUCKETS))
        t_dense = perf_counter()
        ts_result = await db.execute(
            _SINGLE_OUTCOME_DENSE_TIMESTAMPS_SQL,
            {
                "target_oid": target_outcome_id,
                "all_oids": all_outcome_ids,
                "cutoff": cutoff,
                "bucket_sec": bucket_sec,
                "n_outcomes": len(all_outcome_ids),
            },
        )
        target_ts = sorted({row[0] for row in ts_result.all() if row and row[0] is not None})
        if timings is not None:
            timings["mode_dense"] = 1
            timings["dense_ms"] = round((perf_counter() - t_dense) * 1000)
            timings["dense_rows"] = len(target_ts)
        if not target_ts:
            if timings is not None:
                timings["field_ms"] = 0
                timings["field_rows"] = 0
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
    t_field = perf_counter()
    field_result = await db.execute(field_stmt)
    field_rows = sorted(
        field_result.scalars().all(),
        key=lambda row: (row.captured_at, getattr(row, "id", 0)),
    )
    if timings is not None:
        timings["field_ms"] = round((perf_counter() - t_field) * 1000)
        timings["field_rows"] = len(field_rows)
    return field_rows, set(target_ts)
