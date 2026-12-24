"""Bounded single-outcome snapshot fetch for long futures history charts (#14002).

Pure query helper with zero ``app.routes`` imports so CodeQL cannot form an
import cycle and route-level AST guards on ``routes/futures.py`` stay focused on
endpoint handlers.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import perf_counter

from sqlalchemy import DateTime, cast, func, literal, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import FuturesOddsSnapshot
from app.utils.folded_futures_snapshots import (
    expand_folded_snapshot_rows,
    fetch_straddling_folded_rows,
    is_folded_confirmed_row,
)
from app.utils.futures_chart_budget import CURRENT_CHART_DEADLINE, run_bounded_db_stage

_SINGLE_OUTCOME_DENSE_THRESHOLD = 360
_SINGLE_OUTCOME_TARGET_BUCKETS = 120
_FOLDED_STEP_CAP_SECONDS = 14400
#: The fold leaves rows younger than this alone (``tasks/retention.py``: 48 hours, 24 in the
#: turbo pass), so no span it makes ends within the last day.
_FOLD_MIN_AGE = timedelta(hours=24)


@dataclass(slots=True)
class _SingleOutcomeSnapshotRow:
    """Lightweight projection carrying only the snapshot fields read by history."""

    id: int
    outcome_id: int
    bookmaker: str
    probability: float
    captured_at: datetime
    yes_bid: float | None = None
    yes_ask: float | None = None
    last_price: float | None = None
    valid_until: datetime | None = None
    reading_count: int = 1


def _to_float_or_none(value: object) -> float | None:
    if value is None:
        return None
    return float(value)


def _row_from_tuple(raw: tuple, *, has_is_target: bool = False) -> _SingleOutcomeSnapshotRow:
    offset = 9 if has_is_target else 8
    valid_until = raw[offset] if len(raw) > offset else None
    reading_count_raw = raw[offset + 1] if len(raw) > offset + 1 else 1
    return _SingleOutcomeSnapshotRow(
        id=int(raw[0]),
        outcome_id=int(raw[1]),
        bookmaker=str(raw[2]) if raw[2] is not None else "",
        probability=float(raw[3]),
        captured_at=raw[4],
        yes_bid=_to_float_or_none(raw[5]),
        yes_ask=_to_float_or_none(raw[6]),
        last_price=_to_float_or_none(raw[7]),
        valid_until=valid_until,
        reading_count=int(reading_count_raw or 1),
    )


_TARGET_INSTANTS_SQL = text(
    """
    SELECT DISTINCT captured_at
    FROM futures_odds_snapshots
    WHERE outcome_id = :target_oid
      AND captured_at >= :cutoff
      AND captured_at <= :upper_bound
    ORDER BY captured_at ASC
    LIMIT :dense_limit
    """
)

_MAX_FIELD_TS_SQL = text(
    """
    SELECT max(
        GREATEST(
            captured_at,
            CASE
                WHEN COALESCE(reading_count, 1) > 1 AND valid_until IS NOT NULL
                THEN LEAST(valid_until, :upper_bound)
                ELSE captured_at
            END
        )
    )
    FROM futures_odds_snapshots
    WHERE outcome_id = ANY(:all_oids)
      AND captured_at >= :cutoff
      AND captured_at <= :upper_bound
    """
)

# The same question, asked of the newest row of each (outcome, source) stream only: one
# lookup per stream, where the statement above reads every row of every answer (#14466:
# 3.4 s of the 3.5 s a reader waits before the chart gives up and shows seven days instead
# of six months). The walk over the sources and the doubled ``bookmaker`` bounds are
# ``_STRADDLING_FOLDED_LOOSE_SCAN_SQL``'s, for its reasons. Ask through ``_newest_reading``,
# which knows when the newest rows are not the last word.
_NEWEST_ROWS_TS_SQL = text(
    """
    WITH RECURSIVE pairs AS (
        SELECT o.outcome_id,
               (SELECT s.bookmaker
                  FROM futures_odds_snapshots s
                 WHERE s.outcome_id = o.outcome_id
                 ORDER BY s.bookmaker
                 LIMIT 1) AS bookmaker
          FROM unnest(CAST(:all_oids AS integer[])) AS o(outcome_id)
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
    SELECT max(
        GREATEST(
            s.captured_at,
            CASE
                WHEN COALESCE(s.reading_count, 1) > 1 AND s.valid_until IS NOT NULL
                THEN LEAST(s.valid_until, :upper_bound)
                ELSE s.captured_at
            END
        )
    )
    FROM pairs p
    CROSS JOIN LATERAL (
        SELECT captured_at, valid_until, reading_count
        FROM futures_odds_snapshots
        WHERE outcome_id = p.outcome_id
          AND bookmaker = p.bookmaker
          AND bookmaker >= p.bookmaker
          AND bookmaker <= p.bookmaker
          AND captured_at >= :cutoff
          AND captured_at <= :upper_bound
        ORDER BY captured_at DESC
        LIMIT 1
    ) s
    WHERE p.bookmaker IS NOT NULL
    """
)

_TARGET_FOLDED_WINDOW_SQL = text(
    """
    SELECT
        id,
        outcome_id,
        bookmaker,
        probability::float8 AS probability,
        captured_at,
        yes_bid::float8 AS yes_bid,
        yes_ask::float8 AS yes_ask,
        last_price::float8 AS last_price,
        valid_until,
        COALESCE(reading_count, 1) AS reading_count
    FROM futures_odds_snapshots
    WHERE outcome_id = :target_oid
      AND captured_at >= :cutoff
      AND captured_at <= :upper_bound
      AND COALESCE(reading_count, 1) > 1
      AND valid_until IS NOT NULL
      AND valid_until > captured_at
      AND probability IS NOT NULL
    ORDER BY captured_at ASC, id ASC
    """
)

_LATEST_FIELD_ROW_SQL = text(
    """
    SELECT
        id,
        outcome_id,
        bookmaker,
        probability::float8 AS probability,
        captured_at,
        yes_bid::float8 AS yes_bid,
        yes_ask::float8 AS yes_ask,
        last_price::float8 AS last_price,
        valid_until,
        COALESCE(reading_count, 1) AS reading_count
    FROM futures_odds_snapshots
    WHERE outcome_id = ANY(:all_oids)
      AND (
          captured_at = :max_ts
          OR (
              COALESCE(reading_count, 1) > 1
              AND valid_until IS NOT NULL
              AND valid_until >= :max_ts
              AND captured_at <= :max_ts
          )
      )
      AND probability IS NOT NULL
    ORDER BY id ASC
    LIMIT 1
    """
)

_NON_EXCLUSIVE_TARGET_SPARSE_SQL = text(
    """
    SELECT
        id,
        outcome_id,
        bookmaker,
        probability::float8 AS probability,
        captured_at,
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
    ORDER BY captured_at ASC, id ASC
    """
)

_NON_EXCLUSIVE_TARGET_DENSE_SQL = text(
    """
    WITH raw_rows AS MATERIALIZED (
        SELECT
            id,
            outcome_id,
            bookmaker,
            captured_at,
            probability::float8 AS probability,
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
            id,
            outcome_id,
            bookmaker,
            captured_at,
            probability,
            yes_bid,
            LAG(probability) OVER (
                PARTITION BY outcome_id, COALESCE(bookmaker, '')
                ORDER BY captured_at ASC, id ASC
            ) AS prev_p,
            LAG(reading_count) OVER (
                PARTITION BY outcome_id, COALESCE(bookmaker, '')
                ORDER BY captured_at ASC, id ASC
            ) AS prev_rc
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
            WHERE COALESCE(prev_rc, 1) > 1
              AND prev_p IS NOT NULL
              AND probability <> prev_p
        ) u
        WHERE ts IS NOT NULL
    )
    SELECT
        r.id,
        r.outcome_id,
        r.bookmaker,
        r.probability,
        r.captured_at,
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

def _build_dense_single_pass_sql(*, omit_over_sum_cap: bool):
    """Build the single-pass dense query, optionally masking over-160% instants."""
    omit_branch = (
        """
                WHEN field_sum > 1.6
                 AND seen_outcomes >= :n_outcomes
                THEN NULL"""
        if omit_over_sum_cap
        else ""
    )
    return text(
        f"""
    WITH raw_rows AS MATERIALIZED (
        SELECT
            id,
            outcome_id,
            bookmaker,
            captured_at,
            probability::float8 AS probability,
            yes_bid::float8 AS yes_bid,
            yes_ask::float8 AS yes_ask,
            last_price::float8 AS last_price,
            valid_until,
            COALESCE(reading_count, 1) AS reading_count
        FROM futures_odds_snapshots
        WHERE outcome_id = ANY(:all_oids)
          AND captured_at >= :cutoff
          AND captured_at <= :upper_bound
          AND probability IS NOT NULL
    ),
    lagged AS (
        SELECT
            outcome_id,
            COALESCE(bookmaker, '') AS book,
            captured_at,
            probability,
            yes_bid,
            LAG(probability) OVER (
                PARTITION BY outcome_id, COALESCE(bookmaker, '')
                ORDER BY captured_at ASC, id ASC
            ) AS prev_p,
            LAG(reading_count) OVER (
                PARTITION BY outcome_id, COALESCE(bookmaker, '')
                ORDER BY captured_at ASC, id ASC
            ) AS prev_rc
        FROM raw_rows
    ),
    running_field AS (
        SELECT
            outcome_id,
            captured_at,
            probability,
            yes_bid,
            prev_p,
            prev_rc,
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
            prev_rc,
            field_sum,
            probability / NULLIF(field_sum, 0.0) AS ratio,
            CASE{omit_branch}
                WHEN field_sum > 0.0
                 AND field_sum <= 1.6
                 AND seen_outcomes >= :n_outcomes
                THEN probability / field_sum
                ELSE probability
            END AS est_printed
        FROM running_field
        WHERE outcome_id = :target_oid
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
            SELECT captured_at AS ts
            FROM target_with_field
            WHERE COALESCE(prev_rc, 1) > 1
              AND prev_p IS NOT NULL
              AND probability <> prev_p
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
            FROM raw_rows r
            WHERE r.outcome_id = :target_oid
              AND r.reading_count > 1
              AND r.valid_until IS NOT NULL
              AND r.valid_until > r.captured_at
            UNION
            SELECT LEAST(r.valid_until, :upper_bound) AS ts
            FROM raw_rows r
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
            FROM raw_rows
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
    )
    SELECT DISTINCT ON (r.outcome_id, width_bucket(r.captured_at, th.arr), r.bookmaker)
        r.id,
        r.outcome_id,
        r.bookmaker,
        r.probability,
        r.captured_at,
        r.yes_bid,
        r.yes_ask,
        r.last_price,
        (r.captured_at = ANY(th.ts_arr)) AS is_target_ts,
        r.valid_until,
        r.reading_count
    FROM raw_rows r
    CROSS JOIN thresholds th
    WHERE th.max_ts IS NOT NULL
      AND r.captured_at <= th.max_ts
    ORDER BY
        r.outcome_id,
        width_bucket(r.captured_at, th.arr),
        r.bookmaker,
        r.captured_at DESC,
        r.id DESC
    """
    )


_SINGLE_OUTCOME_DENSE_SINGLE_PASS_SQL = _build_dense_single_pass_sql(omit_over_sum_cap=False)
_SINGLE_OUTCOME_DENSE_OMIT_OVER_CAP_SQL = _build_dense_single_pass_sql(omit_over_sum_cap=True)


def session_is_postgres(db: AsyncSession) -> bool:
    """Return True only when ``db`` is bound to a real PostgreSQL engine."""
    get_bind = getattr(db, "get_bind", None)
    if get_bind is None or inspect.iscoroutinefunction(get_bind):
        return False
    try:
        bind = get_bind()
    except Exception:
        return False
    if inspect.iscoroutine(bind):
        bind.close()
        return False
    dialect = getattr(bind, "dialect", None)
    return getattr(dialect, "name", None) == "postgresql"


async def _run_bounded_call(db: AsyncSession, deadline: float | None, call):
    if deadline is not None:
        return await run_bounded_db_stage(db, deadline, call)
    return await call()


async def _exec(
    db: AsyncSession,
    deadline: float | None,
    stmt,
    params: dict | None = None,
):
    call = (lambda: db.execute(stmt, params)) if params is not None else (lambda: db.execute(stmt))
    return await _run_bounded_call(db, deadline, call)


async def _exec_straddling(
    db: AsyncSession,
    deadline: float | None,
    *args,
    **kwargs,
):
    return await _run_bounded_call(
        db, deadline, lambda: fetch_straddling_folded_rows(db, *args, **kwargs)
    )


async def _newest_reading(
    db: AsyncSession,
    deadline: float | None,
    *,
    all_outcome_ids: list[int],
    cutoff: datetime,
    upper_bound: datetime,
) -> datetime | None:
    """When was any answer of this market last observed? What ``_MAX_FIELD_TS_SQL`` finds.

    The newest rows can miss one thing: an older row that was confirmed past them. The fold
    turns a run of equal readings into one row with a span, and a backfill that runs later
    puts its candles inside that span. Such a span ends a day ago or earlier
    (``_FOLD_MIN_AGE``), so the newest rows are the last word for a market seen since then.
    For any other market every row is asked.
    """
    params = {"all_oids": all_outcome_ids, "cutoff": cutoff, "upper_bound": upper_bound}
    newest = (await _exec(db, deadline, _NEWEST_ROWS_TS_SQL, params)).scalar_one_or_none()
    if newest is None or newest >= datetime.now(timezone.utc) - _FOLD_MIN_AGE:
        return newest
    return (await _exec(db, deadline, _MAX_FIELD_TS_SQL, params)).scalar_one_or_none()


async def fetch_single_outcome_window_snapshots(
    db: AsyncSession,
    *,
    target_outcome_id: int,
    all_outcome_ids: list[int],
    cutoff: datetime,
    hours: int,
    mutually_exclusive: bool | None = True,
    timings: dict[str, int] | None = None,
    omit_over_sum_cap: bool = False,
    deadline: float | None = None,
) -> tuple[list[_SingleOutcomeSnapshotRow], set[datetime]]:
    """Fetch bounded snapshot context for a single-outcome long chart (#14002).

    Non-exclusive markets read only the target outcome's series (plus a single
    latest-timestamp row when needed for carried_endpoint parity). Exclusive
    markets preserve sparse series verbatim (<= 360 instants) and, on dense long
    windows, run one single-pass PostgreSQL query that selects per-bucket and
    global normalized extrema while aligning field carries via ``width_bucket``.
    Also honors ``valid_until`` + ``reading_count > 1`` on folded rows (#14185).
    """
    if not all_outcome_ids or target_outcome_id not in all_outcome_ids:
        return [], set()

    if deadline is None:
        deadline = CURRENT_CHART_DEADLINE.get()

    now_utc = datetime.now(timezone.utc)
    upper_bound = max(now_utc, cutoff)
    is_pg = session_is_postgres(db)
    bucket_sec = max(3600, int((hours * 3600) // _SINGLE_OUTCOME_TARGET_BUCKETS))
    folded_step_floor = min(bucket_sec, _FOLDED_STEP_CAP_SECONDS)

    t_inst = perf_counter()
    try:
        sparse_res = await _exec(
            db,
            deadline,
            _TARGET_INSTANTS_SQL,
            {
                "target_oid": target_outcome_id,
                "cutoff": cutoff,
                "upper_bound": upper_bound,
                "dense_limit": _SINGLE_OUTCOME_DENSE_THRESHOLD + 1,
            },
        )
        target_instants = [row[0] for row in sparse_res.all() if row and row[0] is not None]
    finally:
        if timings is not None:
            timings["instants_ms"] = round((perf_counter() - t_inst) * 1000)

    if timings is not None:
        timings["instants_rows"] = len(target_instants)

    straddling_all: list = []
    if not target_instants:
        if is_pg:
            straddling_all = await _exec_straddling(
                db, deadline, all_outcome_ids, cutoff, []
            )
        if not any(r.outcome_id == target_outcome_id for r in straddling_all):
            if timings is not None:
                timings["mode_dense"] = 0
                timings["dense_ms"] = 0
                timings["dense_rows"] = 0
                timings["field_ms"] = 0
                timings["field_rows"] = 0
            return [], set()

    is_dense = len(target_instants) > _SINGLE_OUTCOME_DENSE_THRESHOLD

    if mutually_exclusive is False:
        t_max = perf_counter()
        try:
            max_field_ts = await _newest_reading(
                db,
                deadline,
                all_outcome_ids=all_outcome_ids,
                cutoff=cutoff,
                upper_bound=upper_bound,
            )
        finally:
            if timings is not None:
                timings["max_field_ts_ms"] = round((perf_counter() - t_max) * 1000)

        t_field = perf_counter()
        try:
            if not is_dense:
                res = await _exec(
                    db,
                    deadline,
                    _NON_EXCLUSIVE_TARGET_SPARSE_SQL,
                    {
                        "target_oid": target_outcome_id,
                        "cutoff": cutoff,
                        "upper_bound": upper_bound,
                    },
                )
                field_rows = [_row_from_tuple(r) for r in res.all()]
                target_ts = {row.captured_at for row in field_rows}
                if timings is not None:
                    timings["mode_dense"] = 0
                    timings["dense_ms"] = 0
                    timings["dense_rows"] = 0
            else:
                res = await _exec(
                    db,
                    deadline,
                    _NON_EXCLUSIVE_TARGET_DENSE_SQL,
                    {
                        "target_oid": target_outcome_id,
                        "cutoff": cutoff,
                        "upper_bound": upper_bound,
                        "bucket_sec": bucket_sec,
                    },
                )
                raw_tuples = res.all()
                field_rows = [_row_from_tuple(r, has_is_target=True) for r in raw_tuples]
                target_ts = {row.captured_at for row in field_rows}
                if timings is not None:
                    timings["mode_dense"] = 1
                    timings["dense_ms"] = 0
                    timings["dense_rows"] = len(target_ts)

            if is_pg:
                if not straddling_all:
                    straddling_target = await _exec_straddling(
                        db, deadline, [target_outcome_id], cutoff, field_rows
                    )
                else:
                    straddling_target = [
                        r for r in straddling_all if r.outcome_id == target_outcome_id
                    ]
                folded_candidates = [
                    r for r in (field_rows + straddling_target) if is_folded_confirmed_row(r)
                ]
                if folded_candidates:
                    total_target_readings = len(target_instants) + sum(
                        max(0, int(r.reading_count or 1) - 1) for r in folded_candidates
                    )
                    step_floor = (
                        folded_step_floor
                        if total_target_readings >= _SINGLE_OUTCOME_DENSE_THRESHOLD
                        else None
                    )
                    field_rows = expand_folded_snapshot_rows(
                        field_rows + straddling_target,
                        cutoff=cutoff,
                        upper_bound=upper_bound,
                        step_floor_seconds=step_floor,
                    )
                    target_ts = {
                        row.captured_at
                        for row in field_rows
                        if row.outcome_id == target_outcome_id
                    }

            if max_field_ts is not None and (not target_ts or max_field_ts > max(target_ts)):
                latest_res = await _exec(
                    db,
                    deadline,
                    _LATEST_FIELD_ROW_SQL,
                    {"all_oids": all_outcome_ids, "max_ts": max_field_ts},
                )
                latest_raw = latest_res.first()
                if latest_raw is not None:
                    latest_row = _row_from_tuple(latest_raw)
                    if is_folded_confirmed_row(latest_row):
                        expanded_latest = expand_folded_snapshot_rows(
                            [latest_row],
                            cutoff=cutoff,
                            upper_bound=max_field_ts,
                            step_floor_seconds=folded_step_floor,
                        )
                        field_rows.extend(expanded_latest)
                    else:
                        field_rows.append(latest_row)
                target_ts.add(max_field_ts)
        finally:
            if timings is not None:
                timings["field_ms"] = round((perf_counter() - t_field) * 1000)

        field_rows.sort(key=lambda row: (row.captured_at, row.id))
        if timings is not None:
            timings["field_rows"] = len(field_rows)
        return field_rows, target_ts

    if not is_dense:
        t_max = perf_counter()
        try:
            max_field_ts = await _newest_reading(
                db,
                deadline,
                all_outcome_ids=all_outcome_ids,
                cutoff=cutoff,
                upper_bound=upper_bound,
            )
        finally:
            if timings is not None:
                timings["max_field_ts_ms"] = round((perf_counter() - t_max) * 1000)

        target_folded_rows: list = []
        if is_pg:
            tf_res = await _exec(
                db,
                deadline,
                _TARGET_FOLDED_WINDOW_SQL,
                {
                    "target_oid": target_outcome_id,
                    "cutoff": cutoff,
                    "upper_bound": upper_bound,
                },
            )
            target_folded_rows = [_row_from_tuple(r) for r in tf_res.all()]
            if not straddling_all:
                straddling_all = await _exec_straddling(
                    db, deadline, all_outcome_ids, cutoff, []
                )

        straddling_target = [
            r for r in straddling_all if r.outcome_id == target_outcome_id
        ]
        folded_target_all = target_folded_rows + straddling_target
        step_floor: float | None = None
        expanded_target_points: list = []
        expanded_target_ts: set[datetime] = set()
        if folded_target_all:
            total_target_readings = len(target_instants) + sum(
                max(0, int(r.reading_count or 1) - 1) for r in folded_target_all
            )
            if total_target_readings >= _SINGLE_OUTCOME_DENSE_THRESHOLD:
                step_floor = folded_step_floor
            expanded_target_points = expand_folded_snapshot_rows(
                folded_target_all,
                cutoff=cutoff,
                upper_bound=upper_bound,
                step_floor_seconds=step_floor,
            )
            expanded_target_ts = {p.captured_at for p in expanded_target_points}

        target_ts_set = set(target_instants) | expanded_target_ts
        if max_field_ts is not None:
            target_ts_set.add(max_field_ts)
        target_ts = sorted(target_ts_set)
        if timings is not None:
            timings["mode_dense"] = 0
            timings["dense_ms"] = 0
            timings["dense_rows"] = 0

        thresholds = [ts + timedelta(microseconds=1) for ts in target_ts]
        max_target_ts = target_ts[-1]
        bucket_expr = func.width_bucket(
            FuturesOddsSnapshot.captured_at,
            cast(literal(thresholds), ARRAY(DateTime(timezone=True))),
        )
        field_stmt = (
            select(
                FuturesOddsSnapshot.id,
                FuturesOddsSnapshot.outcome_id,
                FuturesOddsSnapshot.bookmaker,
                FuturesOddsSnapshot.probability,
                FuturesOddsSnapshot.captured_at,
                FuturesOddsSnapshot.yes_bid,
                FuturesOddsSnapshot.yes_ask,
                FuturesOddsSnapshot.last_price,
                FuturesOddsSnapshot.valid_until,
                FuturesOddsSnapshot.reading_count,
            )
            .distinct(
                FuturesOddsSnapshot.outcome_id,
                bucket_expr,
                FuturesOddsSnapshot.bookmaker,
            )
            .where(
                FuturesOddsSnapshot.outcome_id.in_(all_outcome_ids),
                FuturesOddsSnapshot.captured_at >= cutoff,
                FuturesOddsSnapshot.captured_at <= max_target_ts,
                FuturesOddsSnapshot.probability.is_not(None),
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
        try:
            field_result = await _exec(db, deadline, field_stmt)
            raw_tuples = field_result.all()
        finally:
            if timings is not None:
                timings["field_ms"] = round((perf_counter() - t_field) * 1000)

        field_rows = [_row_from_tuple(r) for r in raw_tuples]
        if expanded_target_points or straddling_all or any(
            is_folded_confirmed_row(r) for r in field_rows
        ):
            replaced_target_keepers = {
                (r.outcome_id, r.bookmaker, r.captured_at) for r in folded_target_all
            }
            kept_raw = [
                r
                for r in field_rows
                if (r.outcome_id, r.bookmaker, r.captured_at) not in replaced_target_keepers
            ]
            straddling_rivals = [
                r for r in straddling_all if r.outcome_id != target_outcome_id
            ]
            rival_step_floor = step_floor
            if rival_step_floor is None and len(target_ts) >= _SINGLE_OUTCOME_DENSE_THRESHOLD:
                rival_step_floor = folded_step_floor
            field_rows = expand_folded_snapshot_rows(
                kept_raw + straddling_rivals,
                cutoff=cutoff,
                upper_bound=upper_bound,
                step_floor_seconds=rival_step_floor,
            )
            field_rows.extend(expanded_target_points)
            # Expand any folded rival rows without adding them to target_ts
        field_rows.sort(key=lambda row: (row.captured_at, row.id))
        if timings is not None:
            timings["field_rows"] = len(field_rows)
        return field_rows, set(target_ts)

    if timings is not None:
        timings["mode_dense"] = 1
        timings["dense_ms"] = 0

    t_field = perf_counter()
    try:
        stmt = (
            _SINGLE_OUTCOME_DENSE_OMIT_OVER_CAP_SQL
            if omit_over_sum_cap
            else _SINGLE_OUTCOME_DENSE_SINGLE_PASS_SQL
        )
        res = await _exec(
            db,
            deadline,
            stmt,
            {
                "target_oid": target_outcome_id,
                "all_oids": all_outcome_ids,
                "cutoff": cutoff,
                "upper_bound": upper_bound,
                "bucket_sec": bucket_sec,
                "n_outcomes": len(all_outcome_ids),
            },
        )
        raw_tuples = res.all()
    finally:
        if timings is not None:
            timings["field_ms"] = round((perf_counter() - t_field) * 1000)

    field_rows: list[_SingleOutcomeSnapshotRow] = []
    target_ts_set: set[datetime] = set()
    for r in raw_tuples:
        row = _row_from_tuple(r, has_is_target=True)
        field_rows.append(row)
        if bool(r[8]):
            target_ts_set.add(row.captured_at)

    if is_pg:
        if not straddling_all:
            straddling_all = await _exec_straddling(
                db, deadline, all_outcome_ids, cutoff, field_rows
            )
        combined = field_rows + straddling_all
        if any(is_folded_confirmed_row(r) for r in combined):
            non_target_raw_ts = {
                r.captured_at
                for r in field_rows
                if r.outcome_id == target_outcome_id and r.captured_at not in target_ts_set
            }
            field_rows = expand_folded_snapshot_rows(
                combined,
                cutoff=cutoff,
                upper_bound=upper_bound,
                step_floor_seconds=folded_step_floor,
            )
            target_ts_set.update(
                p.captured_at
                for p in field_rows
                if p.outcome_id == target_outcome_id
                and p.captured_at not in non_target_raw_ts
            )

    field_rows.sort(key=lambda row: (row.captured_at, row.id))
    if timings is not None:
        timings["mode_dense"] = 1
        timings["dense_ms"] = 0
        timings["dense_rows"] = len(target_ts_set)
        timings["field_rows"] = len(field_rows)
    return field_rows, target_ts_set
