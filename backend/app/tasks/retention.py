"""
Snapshot retention — collapse consecutive identical rows to save DB space.

Pure SQL implementation using window functions for constant memory usage.
No snapshot rows are loaded into Python — all collapsing happens in the database.

WIN-PROBABILITY ROWS HAVE THEIR OWN PASS (#7878, Codex card-B decision
2026-09-24, producer option b). The chart draws `win_prob_snapshots`, and a
consumer judges "were we watching here?" from the spacing of consecutive
`captured_at` values — the only column that is an observation instant. The
generic pass below merged runs of equal HOME price with no gap bound and kept
`MIN(id)`, so a 10:00 and a 10:01 reading followed by a 12:00 one became one row
whose `valid_until` claimed two unobserved hours; it also merged rows that
differed in away/draw, period or score, and could keep a row that was not the
earliest. `_collapse_winprob_partition_sql` replaces it for this table only:

* **merges only raw observations** — never candle/price-history backfill
  (`game_state.poll_type = 'history_backfill'` or `game_state.backfill`), never
  a row written after the fact with `game_state.backfilled` (ESPN's play-by-play
  backfill, #8514: its estimated rows sat 200 s apart, so equal neighbours were
  eligible to merge and come back stamped as observed coverage), never
  a row with no home price, never a series' LAST row (a completed game rewrites
  that one in place, so its value was not observed at its `captured_at`);
* **only when the whole tuple matches** — home/away/draw, period/inning/half,
  score, and the market/outcome identity the reading came from;
* **only across a proven gap ≤ G** (`EVIDENCE_RESOLUTION_S`, 5 minutes): measured
  from the previous row's proven end — its own `captured_at`, or the
  `covered_through` of a span this same contract already stamped — to the next
  row's `captured_at`. Exactly G merges; wider does not;
* **keeps the earliest row** (`captured_at`, then `id`) and stamps it with
  `game_state.evidence_span = {contract, resolution_s, covered_through}`, where
  `covered_through` is the latest genuine member capture or validated span end.
  A repeat pass composes stamped spans and is otherwise a no-op.

It never reads `valid_until` or `reading_count` as evidence: those are closure
and count, and a legacy row compacted before this contract carries no stamp, so
its coverage is its own `captured_at` and nothing more. `valid_until` and
`reading_count` keep their existing continuity meaning on the keeper.

WHICH win-probability partitions a pass reaches is its own rule (see
"Win-probability partition selection" below): a Redis-kept watermark walks
them oldest-first by latest aged reading within a floor, so a processed
partition is not selected again and the daily 500 are not the same 500.
"""

import json
import logging
import time
from datetime import datetime, timedelta, timezone

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import text

from app.tasks.base import get_task_session
# #7878: the evidence contract's constants live with its served half, so the
# SQL that stamps a span and the route that serves it cannot drift apart.
from app.utils.winprob_evidence import (
    COVERED_THROUGH_RE as _COVERED_THROUGH_RE,
    EVIDENCE_CONTRACT,
    EVIDENCE_RESOLUTION_S,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Table-specific configuration
# ---------------------------------------------------------------------------

#: #11286: an odds row is one book's whole observation, so a run ends when ANY
#: observed value changes — not only the home price. Merging on home price alone
#: deleted rows whose spread, total or projected pair moved under a flat
#: moneyline, which is exactly the projected-points chart's evidence, and
#: stretched a keeper's `valid_until` across rows that never asked for a pair.
#: Every value column is listed, so two rows merge only when nothing differs.
_ODDS_EVIDENCE_COLS = (
    "home_moneyline",
    "away_moneyline",
    "home_spread",
    "home_spread_odds",
    "away_spread_odds",
    "over_under",
    "over_odds",
    "under_odds",
    "home_win_probability",
    "away_win_probability",
    "projected_home_score",
    "projected_away_score",
)

#: #14164: a futures reading is the venue's whole quote, for the same reason. Two quotes can
#: give the same chance (0.40/0.42 and 0.39/0.43), and the accuracy curve asks of an answer's
#: OLD readings whether any had a bid, a last trade or a narrow spread. Merging on the chance
#: alone deleted the reading that said yes.
_FUTURES_READING_COLS = (
    "probability",
    "american_odds",
    "yes_bid",
    "yes_ask",
    "last_price",
)

_TABLE_CONFIG = {
    "odds": {
        "table": "odds_snapshots",
        "partition_col": "event_id",        # main partition key
        "sub_partition_col": "bookmaker",   # sub-partition key
        "value_col": "home_win_probability",
        "parent_table": "odds_snapshots",   # for finding partition IDs
        # #11286: the run boundary is the whole row, not `value_col`.
        "run_cols": _ODDS_EVIDENCE_COLS,
    },
    "winprob": {
        "table": "win_prob_snapshots",
        "partition_col": "event_id",
        "sub_partition_col": "source",
        "value_col": "home_win_probability",
        "parent_table": "win_prob_snapshots",
        # #7878: collapsed by `_collapse_winprob_partition_sql`, not the
        # generic equal-value pass.
        "evidence_contract": True,
    },
    "futures": {
        "table": "futures_odds_snapshots",
        "partition_col": "outcome_id",
        "sub_partition_col": "bookmaker",
        "value_col": "probability",
        "parent_table": "futures_odds_snapshots",
        "run_cols": _FUTURES_READING_COLS,
        # #14164: the venues' polls write one reading every hour or two, so a run of
        # equal readings has at most one in an hour-long slice of the day walk.
        "join_slices": True,
    },
}


async def _collapse_snapshots_impl(
    min_age_hours: int = 48,
    table: str = "odds",
    limit: int | None = None,
    time_budget_seconds: float | None = None,
    mode: str = "id_walk",
    max_days: float | None = None,
    slice_hours: float = 1.0,
):
    if table not in _TABLE_CONFIG:
        return {
            "terminal": "failed",
            "alert_reason": "unknown_table",
            "error": f"Unknown table: {table}. Use 'odds', 'winprob', or 'futures'.",
        }

    cfg = _TABLE_CONFIG[table]
    cutoff = datetime.now(timezone.utc) - timedelta(hours=min_age_hours)
    if table == "winprob":
        eff_limit = 500 if limit is None else int(limit)
        return await _collapse_winprob_progress(cfg, cutoff, eff_limit)
    budget_s = (
        float(DEFAULT_TIME_BUDGET_SECONDS)
        if time_budget_seconds is None
        else float(time_budget_seconds)
    )
    if mode == "day_walk":
        return await _collapse_day_walk_progress(
            table,
            cfg,
            cutoff,
            limit=limit,
            time_budget_seconds=budget_s,
            max_days=max_days,
            slice_hours=slice_hours,
        )
    if mode != "id_walk":
        return {
            "terminal": "failed",
            "alert_reason": "unknown_mode",
            "error": f"Unknown collapse mode: {mode!r}. Use 'id_walk' or 'day_walk'.",
        }
    return await _collapse_id_walk_progress(
        table,
        cfg,
        cutoff,
        limit=limit,
        time_budget_seconds=budget_s,
    )


def _run_boundary_sql(
    cfg: dict, *, partition_cols: tuple[str, ...] | None = None
) -> tuple[str, str]:
    """The ``ordered`` CTE's comparison columns and the ``is_new_run`` expression.

    A table with ``run_cols`` (odds, #11286; futures, #14164) starts a new run at
    its first row and wherever any listed column IS DISTINCT FROM the previous
    row's. Any other table keeps the single-``value_col`` comparison.
    """
    part_expr = ", ".join(partition_cols or (cfg["sub_partition_col"],))
    window = f"OVER (PARTITION BY {part_expr} ORDER BY captured_at, id)"
    run_cols = cfg.get("run_cols")
    if not run_cols:
        vcol = cfg["value_col"]
        select_sql = f"""{vcol},
                LAG({vcol}) {window} AS prev_value"""
        case_sql = f"""CASE
                    WHEN prev_value IS NULL AND {vcol} IS NULL THEN 0
                    WHEN {vcol} IS DISTINCT FROM prev_value THEN 1
                    ELSE 0
                END"""
        return select_sql, case_sql
    select_sql = ",\n                ".join(
        [f"LAG(id) {window} AS prev_id"]
        + [f"{c},\n                LAG({c}) {window} AS prev_{c}" for c in run_cols]
    )
    changed = "\n                        OR ".join(
        f"{c} IS DISTINCT FROM prev_{c}" for c in run_cols
    )
    case_sql = f"""CASE
                    WHEN prev_id IS NULL THEN 1
                    WHEN {changed} THEN 1
                    ELSE 0
                END"""
    return select_sql, case_sql


def _build_collapse_update_and_delete_sql(
    cfg: dict, *, time_window: bool
) -> tuple[str, str]:
    """Return ``(update_sql, delete_sql)`` sharing one run-grouping CTE."""
    tbl = cfg["table"]
    pcol = cfg["partition_col"]
    scol = cfg["sub_partition_col"]
    compare_sql, new_run_sql = _run_boundary_sql(cfg)
    where_clause = (
        f"WHERE {pcol} = :part_id AND captured_at >= :win_start AND captured_at < :win_end"
        if time_window
        else f"WHERE {pcol} = :part_id AND captured_at < :cutoff"
    )
    update_sql = f"""
        WITH ordered AS (
            SELECT
                id,
                {scol},
                captured_at,
                valid_until,
                reading_count,
                {compare_sql}
            FROM {tbl}
            {where_clause}
        ),
        run_marked AS (
            SELECT
                *,
                {new_run_sql} AS is_new_run
            FROM ordered
        ),
        run_grouped AS (
            SELECT
                *,
                SUM(is_new_run) OVER (
                    PARTITION BY {scol}
                    ORDER BY captured_at, id
                ) AS run_group
            FROM run_marked
        ),
        run_stats AS (
            SELECT
                {scol} AS sub_key,
                run_group,
                (ARRAY_AGG(id ORDER BY captured_at ASC, id ASC))[1] AS keeper_id,
                MAX(COALESCE(valid_until, captured_at)) AS last_time,
                SUM(COALESCE(reading_count, 1)) AS total_readings,
                COUNT(*) AS run_len
            FROM run_grouped
            GROUP BY {scol}, run_group
            HAVING COUNT(*) > 1
        )
        UPDATE {tbl} t
        SET valid_until = rs.last_time,
            reading_count = rs.total_readings
        FROM run_stats rs
        WHERE t.id = rs.keeper_id
    """
    delete_sql = f"""
        WITH ordered AS (
            SELECT
                id,
                {scol},
                captured_at,
                {compare_sql}
            FROM {tbl}
            {where_clause}
        ),
        run_marked AS (
            SELECT
                *,
                {new_run_sql} AS is_new_run
            FROM ordered
        ),
        run_grouped AS (
            SELECT
                *,
                SUM(is_new_run) OVER (
                    PARTITION BY {scol}
                    ORDER BY captured_at, id
                ) AS run_group
            FROM run_marked
        ),
        keepers AS (
            SELECT
                {scol} AS sub_key,
                run_group,
                (ARRAY_AGG(id ORDER BY captured_at ASC, id ASC))[1] AS keeper_id
            FROM run_grouped
            GROUP BY {scol}, run_group
            HAVING COUNT(*) > 1
        ),
        to_delete AS (
            SELECT rg.id
            FROM run_grouped rg
            JOIN keepers k
              ON rg.{scol} = k.sub_key
             AND rg.run_group = k.run_group
             AND rg.id != k.keeper_id
        )
        DELETE FROM {tbl}
        WHERE id IN (SELECT id FROM to_delete)
    """
    return update_sql, delete_sql


def _carried_run_sql(cfg: dict) -> str:
    """``members``: the window's rows, plus the reading a run came in with (#14164).

    With ``join_slices`` a window whose first reading repeats the last one BEFORE it is the
    same run going on: that earlier row joins the group, is its earliest reading and so its
    keeper. Without it every window keeps a row of its own, and a value that stands still
    for a week leaves one row per slice.
    """
    pcol, scol = cfg["partition_col"], cfg["sub_partition_col"]
    row = f"id, {pcol}, {scol}, captured_at, valid_until, reading_count, run_group"
    if not cfg.get("join_slices"):
        return f"members AS (SELECT {row} FROM run_grouped)"
    cols = cfg.get("run_cols") or (cfg["value_col"],)
    same = " AND ".join(f"p.{c} IS NOT DISTINCT FROM f.{c}" for c in cols)
    return f"""first_rows AS (
            SELECT DISTINCT ON ({pcol}, {scol}) {pcol}, {scol}, run_group, {", ".join(cols)}
            FROM run_grouped
            ORDER BY {pcol}, {scol}, captured_at, id
        ),
        members AS (
            SELECT {row} FROM run_grouped
            UNION ALL
            SELECT p.id, f.{pcol}, f.{scol}, p.captured_at, p.valid_until, p.reading_count,
                   f.run_group
            FROM first_rows f
            CROSS JOIN LATERAL (
                SELECT * FROM {cfg["table"]} t
                WHERE t.{pcol} = f.{pcol}
                  AND t.{scol} = f.{scol}
                  AND t.captured_at < :win_start
                ORDER BY t.captured_at DESC, t.id DESC
                LIMIT 1
            ) p
            WHERE {same}
        )"""


def _build_window_collapse_sql(cfg: dict) -> str:
    """Single-scan atomic writable-CTE SQL collapsing one ``[win_start, win_end)`` window (#14164)."""
    tbl = cfg["table"]
    pcol = cfg["partition_col"]
    scol = cfg["sub_partition_col"]
    compare_sql, new_run_sql = _run_boundary_sql(cfg, partition_cols=(pcol, scol))
    return f"""
        WITH ordered AS (
            SELECT
                id,
                {pcol},
                {scol},
                captured_at,
                valid_until,
                reading_count,
                {compare_sql}
            FROM {tbl}
            WHERE captured_at >= :win_start
              AND captured_at < :win_end
        ),
        run_marked AS (
            SELECT
                *,
                {new_run_sql} AS is_new_run
            FROM ordered
        ),
        run_grouped AS (
            SELECT
                *,
                SUM(is_new_run) OVER (
                    PARTITION BY {pcol}, {scol}
                    ORDER BY captured_at, id
                ) AS run_group
            FROM run_marked
        ),
        {_carried_run_sql(cfg)},
        keepers AS (
            SELECT
                {pcol} AS part_key,
                {scol} AS sub_key,
                run_group,
                (ARRAY_AGG(id ORDER BY captured_at ASC, id ASC))[1] AS keeper_id,
                MAX(COALESCE(valid_until, captured_at)) AS last_time,
                SUM(COALESCE(reading_count, 1)) AS total_readings
            FROM members
            GROUP BY {pcol}, {scol}, run_group
            HAVING COUNT(*) > 1
        ),
        updated AS (
            UPDATE {tbl} t
            SET valid_until = k.last_time,
                reading_count = k.total_readings
            FROM keepers k
            WHERE t.id = k.keeper_id
            RETURNING t.{pcol} AS part_id
        ),
        to_delete AS (
            SELECT m.id
            FROM members m
            JOIN keepers k
              ON m.{pcol} = k.part_key
             AND m.{scol} = k.sub_key
             AND m.run_group = k.run_group
             AND m.id <> k.keeper_id
        ),
        deleted AS (
            DELETE FROM {tbl}
            WHERE id IN (SELECT id FROM to_delete)
            RETURNING id
        )
        SELECT
            (SELECT COUNT(*) FROM deleted) AS rows_deleted,
            (SELECT COUNT(*) FROM updated) AS keepers_updated,
            COALESCE(
                (SELECT ARRAY_AGG(DISTINCT part_id) FROM updated),
                CAST('{{}}' AS bigint[])
            ) AS updated_part_ids
    """


async def _collapse_window_sql(
    session, cfg: dict, win_start: datetime, win_end: datetime
) -> tuple[int, int]:
    """Collapse consecutive identical rows across all partitions in ``[win_start, win_end)``."""
    sql = text(_build_window_collapse_sql(cfg))
    row = (await session.execute(sql, {"win_start": win_start, "win_end": win_end})).one()
    rows_deleted = int(row[0] or 0)
    keepers_updated = int(row[1] or 0)
    updated_part_ids = list(row[2] or []) if len(row) > 2 else []
    if updated_part_ids and cfg["partition_col"] == "event_id":
        from app.services.finished_event_history import invalidate_finished_event_history

        await invalidate_finished_event_history(session, [int(pid) for pid in updated_part_ids])
    return rows_deleted, keepers_updated


async def _collapse_partition_window_sql(
    session, cfg: dict, partition_id: int, win_start: datetime, win_end: datetime
) -> tuple[int, int]:
    """Collapse consecutive identical rows within ``[win_start, win_end)``."""
    update_raw, delete_raw = _build_collapse_update_and_delete_sql(cfg, time_window=True)
    params = {"part_id": partition_id, "win_start": win_start, "win_end": win_end}
    upd_res = await session.execute(text(update_raw), params)
    keepers_updated = int(upd_res.rowcount or 0)
    del_res = await session.execute(text(delete_raw), params)
    rows_deleted = int(del_res.rowcount or 0)
    return rows_deleted, keepers_updated


async def _collapse_partition_sql(session, cfg: dict, partition_id: int, cutoff: datetime) -> tuple[int, int]:
    """Collapse consecutive identical rows for one partition using pure SQL.

    Uses window functions to identify runs of identical values, then:
    1. Updates keepers (first row of each run) with aggregated valid_until + reading_count
    2. Deletes non-keeper rows from runs of length > 1

    Returns (rows_deleted, keepers_updated).
    """
    if cfg.get("evidence_contract"):
        return await _collapse_winprob_partition_sql(session, cfg, partition_id, cutoff)

    update_raw, delete_raw = _build_collapse_update_and_delete_sql(cfg, time_window=False)
    params = {"part_id": partition_id, "cutoff": cutoff}

    result = await session.execute(text(update_raw), params)
    keepers_updated = result.rowcount

    result = await session.execute(text(delete_raw), params)
    rows_deleted = result.rowcount

    await _bridge_valid_until(session, cfg, partition_id, cutoff)

    if (rows_deleted or keepers_updated) and cfg["partition_col"] == "event_id":
        from app.services.finished_event_history import invalidate_finished_event_history

        await invalidate_finished_event_history(session, [partition_id])

    return rows_deleted, keepers_updated


async def _bridge_valid_until(session, cfg: dict, partition_id: int, cutoff: datetime) -> None:
    """Step 3 of both passes: close out rows whose ``valid_until`` is still NULL.

    When a value changes, the previous keeper's valid_until should be set to the
    next row's captured_at, matching the Python implementation's behavior. This
    is continuity (closure), never evidence — see the module docstring.
    """
    tbl = cfg["table"]
    pcol = cfg["partition_col"]
    scol = cfg["sub_partition_col"]

    bridge_sql = text(f"""
        WITH ordered AS (
            SELECT
                id,
                {scol},
                captured_at,
                valid_until,
                LEAD(captured_at) OVER (
                    PARTITION BY {scol}
                    ORDER BY captured_at, id
                ) AS next_captured_at
            FROM {tbl}
            WHERE {pcol} = :part_id
              AND captured_at < :cutoff
        )
        UPDATE {tbl} t
        SET valid_until = o.next_captured_at
        FROM ordered o
        WHERE t.id = o.id
          AND t.valid_until IS NULL
          AND o.next_captured_at IS NOT NULL
    """)

    await session.execute(bridge_sql, {"part_id": partition_id, "cutoff": cutoff})


# ---------------------------------------------------------------------------
# Win-probability evidence collapse (#7878)
# ---------------------------------------------------------------------------

async def _collapse_winprob_partition_sql(
    session, cfg: dict, partition_id: int, cutoff: datetime
) -> tuple[int, int]:
    """Collapse one event's win-probability rows without inventing coverage.

    The rules are the module docstring's. One statement: the keeper UPDATE and the
    DELETE are data-modifying CTEs over one snapshot, so the run grouping the
    delete acts on is exactly the one the keepers were stamped from.

    Returns (rows_deleted, keepers_updated).
    """
    tbl = cfg["table"]
    pcol = cfg["partition_col"]
    scol = cfg["sub_partition_col"]

    collapse_sql = text(f"""
        WITH series AS (
            SELECT
                id,
                {scol},
                captured_at,
                valid_until,
                reading_count,
                game_state,
                home_win_probability,
                -- The series' last row, judged over ALL its rows (not only the
                -- aged ones): a completed game refreshes that row in place
                -- (#922), so its value was not observed at its captured_at.
                LEAD(id) OVER (
                    PARTITION BY {scol}
                    ORDER BY captured_at, id
                ) IS NULL AS is_series_last,
                jsonb_build_array(
                    home_win_probability,
                    away_win_probability,
                    draw_probability,
                    game_state->'period',
                    game_state->'inning',
                    game_state->'inning_half',
                    game_state->'home_score',
                    game_state->'away_score',
                    game_state->'market_id',
                    game_state->'outcome_name'
                ) AS tuple_key
            FROM {tbl}
            WHERE {pcol} = :part_id
        ),
        aged AS (
            SELECT
                *,
                (
                    home_win_probability IS NOT NULL
                    AND NOT is_series_last
                    AND COALESCE(game_state->>'poll_type', '') <> 'history_backfill'
                    AND COALESCE(game_state->>'backfill', '') <> 'true'
                    AND COALESCE(game_state->>'backfilled', '') <> 'true'
                ) AS eligible,
                CASE
                    WHEN game_state->'evidence_span'->>'contract' = CAST(:contract AS text)
                     AND game_state->'evidence_span'->>'resolution_s' = CAST(:resolution_text AS text)
                     AND game_state->'evidence_span'->>'covered_through' ~ CAST(:ts_re AS text)
                    THEN GREATEST(
                        captured_at,
                        CAST(game_state->'evidence_span'->>'covered_through' AS timestamptz)
                    )
                    ELSE captured_at
                END AS proven_end
            FROM series
            WHERE captured_at < :cutoff
        ),
        lagged AS (
            SELECT
                *,
                LAG(eligible) OVER w AS prev_eligible,
                LAG(proven_end) OVER w AS prev_end,
                LAG(tuple_key) OVER w AS prev_tuple
            FROM aged
            WINDOW w AS (PARTITION BY {scol} ORDER BY captured_at, id)
        ),
        run_marked AS (
            SELECT
                *,
                CASE
                    WHEN NOT eligible THEN 1
                    WHEN prev_eligible IS NOT TRUE THEN 1
                    WHEN tuple_key IS DISTINCT FROM prev_tuple THEN 1
                    WHEN captured_at - prev_end
                         > make_interval(secs => CAST(:g_seconds AS double precision)) THEN 1
                    ELSE 0
                END AS is_new_run
            FROM lagged
        ),
        run_grouped AS (
            SELECT
                *,
                SUM(is_new_run) OVER (
                    PARTITION BY {scol}
                    ORDER BY captured_at, id
                ) AS run_group
            FROM run_marked
        ),
        keepers AS (
            SELECT
                {scol} AS sub_key,
                run_group,
                (ARRAY_AGG(id ORDER BY captured_at, id))[1] AS keeper_id,
                MAX(COALESCE(valid_until, captured_at)) AS last_time,
                SUM(COALESCE(reading_count, 1)) AS total_readings,
                MAX(proven_end) AS covered_through
            FROM run_grouped
            GROUP BY {scol}, run_group
            HAVING COUNT(*) > 1
        ),
        stamped AS (
            UPDATE {tbl} t
            SET valid_until = k.last_time,
                reading_count = k.total_readings,
                game_state = (
                    CASE WHEN jsonb_typeof(t.game_state) = 'object'
                         THEN t.game_state ELSE '{{}}'::jsonb END
                ) || jsonb_build_object(
                    'evidence_span',
                    jsonb_build_object(
                        'contract', CAST(:contract AS text),
                        'resolution_s', CAST(:resolution_s AS integer),
                        'covered_through', to_char(
                            k.covered_through AT TIME ZONE 'UTC',
                            'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'
                        )
                    )
                )
            FROM keepers k
            WHERE t.id = k.keeper_id
            RETURNING t.id
        ),
        to_delete AS (
            SELECT rg.id
            FROM run_grouped rg
            JOIN keepers k
              ON rg.{scol} = k.sub_key
             AND rg.run_group = k.run_group
             AND rg.id != k.keeper_id
        ),
        deleted AS (
            DELETE FROM {tbl}
            WHERE id IN (SELECT id FROM to_delete)
            RETURNING id
        )
        SELECT
            (SELECT COUNT(*) FROM deleted) AS rows_deleted,
            (SELECT COUNT(*) FROM stamped) AS keepers_updated
    """)

    result = await session.execute(
        collapse_sql,
        {
            "part_id": partition_id,
            "cutoff": cutoff,
            "g_seconds": float(EVIDENCE_RESOLUTION_S),
            "contract": EVIDENCE_CONTRACT,
            "resolution_s": EVIDENCE_RESOLUTION_S,
            "resolution_text": str(EVIDENCE_RESOLUTION_S),
            "ts_re": _COVERED_THROUGH_RE,
        },
    )
    rows_deleted, keepers_updated = result.one()

    await _bridge_valid_until(session, cfg, partition_id, cutoff)

    deleted_n = int(rows_deleted or 0)
    updated_n = int(keepers_updated or 0)
    if deleted_n or updated_n:
        from app.services.finished_event_history import invalidate_finished_event_history

        await invalidate_finished_event_history(session, [partition_id])

    return deleted_n, updated_n


# ---------------------------------------------------------------------------
# Win-probability partition selection (#7878)
# ---------------------------------------------------------------------------
#
# The generic selector — `SELECT DISTINCT event_id WHERE captured_at < cutoff
# LIMIT n`, no order and no cursor — cannot make progress on this table. A
# collapse leaves keepers and singletons behind, so a processed partition stays
# eligible forever and the same n partitions come back every day (production,
# 2026-09-25 15:45Z: 500 ids between 1 and 5,225,589; neither September
# specimen, 15316479 nor 15316485, among them).
#
# This selector walks partitions oldest-first by their LATEST aged reading,
# resuming from a keyset watermark `(last_aged, event_id)` kept in Redis:
#
# * a finished partition's latest aged reading never moves, so once the
#   watermark passes it, it is never selected again (the repeat-pass guard);
# * a partition still being written ages new rows past the watermark, so it
#   comes back once per run for the rows that aged since its last visit;
# * the walk never starts earlier than `WINPROB_SELECTOR_FLOOR_HOURS` before the
#   cutoff (oldest-first WITHIN a floor, gotcha #41), so a lost, malformed or
#   lagging watermark restarts on recent history, not the 2024 tail;
# * the watermark advances past each partition as it completes. One failing
#   partition is logged and passed; `_MAX_CONSECUTIVE_FAILURES` in a row stop
#   the run with the watermark on the last success, so an outage is retried
#   next run instead of skipped.
#
# Selection changes nothing about what a collapse may merge: every selected
# partition goes through `_collapse_winprob_partition_sql` unchanged.

WINPROB_WATERMARK_KEY = "retention:winprob:selector_watermark"
WINPROB_SELECTOR_FLOOR_HOURS = 168
ODDS_CURSOR_KEY = "retention:odds:id_cursor"
FUTURES_CURSOR_KEY = "retention:futures:id_cursor"
ODDS_RETRY_KEY = "retention:odds:retry_ids"
FUTURES_RETRY_KEY = "retention:futures:retry_ids"
DEFAULT_TIME_BUDGET_SECONDS = 1620
_ID_WALK_BATCH_SIZE = 100
_SELECTOR_STMT_TIMEOUT_MS = 30_000
_PARTITION_STMT_TIMEOUT_MS = 60_000
_MAX_CONSECUTIVE_FAILURES = 3
_MAX_RETRY_QUEUE = 500
_INITIAL_CHUNK_DELTA = timedelta(days=7)
_MIN_CHUNK_DELTA = timedelta(hours=6)
_DAY_WALK_CURSOR_PREFIX = "retention:day_cursor:"
_DAY_WALK_MIN_SLICE = timedelta(minutes=5)
_DAY_WALK_STMT_TIMEOUT_MS = _PARTITION_STMT_TIMEOUT_MS

_ID_WALK_CONFIG: dict[str, dict] = {
    "odds": {
        "cursor_key": ODDS_CURSOR_KEY,
        "retry_key": ODDS_RETRY_KEY,
        "id_field": "event_id",
    },
    "futures": {
        "cursor_key": FUTURES_CURSOR_KEY,
        "retry_key": FUTURES_RETRY_KEY,
        "id_field": "outcome_id",
    },
}


def _read_table_watermark(
    table: str, key: str, id_field: str, floor: datetime
) -> tuple[datetime, int, str]:
    """Where the winprob walk resumes: ``(last_aged, part_id, source)``."""
    try:
        from app.tasks.redis_state import get_redis_client

        raw = get_redis_client().get(key)
    except Exception as exc:  # noqa: BLE001 — a cursor read must not fail the pass
        logger.warning("%s collapse: watermark read failed (%s); resuming at the floor", table, exc)
        return floor, 0, "floor:redis-error"
    if not raw:
        return floor, 0, "floor:absent"
    try:
        data = json.loads(raw)
        last_aged = datetime.fromisoformat(data["last_aged"])
        part_id = int(data[id_field])
        if last_aged.tzinfo is None:
            raise ValueError("naive last_aged")
    except (ValueError, KeyError, TypeError) as exc:
        logger.warning("%s collapse: malformed watermark %r (%s); resuming at the floor", table, raw, exc)
        return floor, 0, "floor:malformed"
    if last_aged < floor:
        logger.warning(
            "%s collapse: watermark %s is behind the floor %s — partitions that "
            "aged between them are not selected",
            table,
            last_aged.isoformat(),
            floor.isoformat(),
        )
        return floor, 0, "floor:behind"
    return last_aged, part_id, "redis"


def _write_table_watermark(
    table: str, key: str, id_field: str, last_aged: datetime, part_id: int
) -> bool:
    try:
        from app.tasks.redis_state import get_redis_client

        get_redis_client().set(
            key,
            json.dumps({"last_aged": last_aged.isoformat(), id_field: int(part_id)}),
        )  # ← keep indented comment per scan_mutation_residue
    except Exception as exc:  # noqa: BLE001 — the collapse already committed
        logger.warning("%s collapse: watermark write failed (%s)", table, exc)
        return False
    return True


def _read_winprob_watermark(floor: datetime) -> tuple[datetime, int, str]:
    """Backwards-compatible wrapper for win-probability watermark reads."""
    return _read_table_watermark("winprob", WINPROB_WATERMARK_KEY, "event_id", floor)


def _write_winprob_watermark(last_aged: datetime, event_id: int) -> bool:
    """Backwards-compatible wrapper for win-probability watermark writes."""
    return _write_table_watermark("winprob", WINPROB_WATERMARK_KEY, "event_id", last_aged, event_id)


async def _select_winprob_partitions(
    session, cfg: dict, cutoff: datetime, after_ts: datetime, after_id: int, limit: int
) -> list[tuple[int, datetime]]:
    """The next `limit` partitions after `(after_ts, after_id)`, oldest latest-aged first."""
    tbl = cfg["table"]
    pcol = cfg["partition_col"]
    result = await session.execute(
        text(f"""
            SELECT {pcol}, MAX(captured_at) AS last_aged
            FROM {tbl}
            WHERE captured_at < :cutoff
              AND captured_at >= :after_ts
            GROUP BY {pcol}
            HAVING (MAX(captured_at), {pcol})
                   > (CAST(:after_ts AS timestamptz), CAST(:after_id AS bigint))
            ORDER BY last_aged, {pcol}
            LIMIT :lim
        """),
        {"cutoff": cutoff, "after_ts": after_ts, "after_id": after_id, "lim": limit},
    )
    return [(int(r[0]), r[1]) for r in result.fetchall()]


async def _collapse_winprob_progress(cfg: dict, cutoff: datetime, limit: int) -> dict:
    """One bounded, resumable win-probability collapse pass. See module docstring."""
    floor = cutoff - timedelta(hours=WINPROB_SELECTOR_FLOOR_HOURS)
    after_ts, after_id, source = _read_winprob_watermark(floor)
    async with get_task_session() as session:
        selected = await _select_winprob_partitions(
            session, cfg, cutoff, after_ts, after_id, limit
        )

    total_deleted = 0
    total_updated = 0
    processed = 0
    failed: list[int] = []
    streak = 0
    stopped = False
    watermark = (after_ts, after_id)

    for event_id, last_aged in selected:
        try:
            async with get_task_session() as session:
                deleted, updated = await _collapse_partition_sql(
                    session, cfg, event_id, cutoff
                )
        except SoftTimeLimitExceeded:
            logger.warning(
                "collapse_snapshots_alert table=winprob reason=soft_time_limit "
                "processed=%d selected=%d rows_deleted=%d keepers_updated=%d "
                "watermark_ts=%s watermark_id=%d",
                processed,
                len(selected),
                total_deleted,
                total_updated,
                watermark[0].isoformat(),
                watermark[1],
            )
            raise
        except Exception:  # noqa: BLE001 — one bad partition must not end the pass (gotcha #42)
            logger.exception("winprob collapse: event %s failed", event_id)
            failed.append(event_id)
            streak += 1
            if streak >= _MAX_CONSECUTIVE_FAILURES:
                stopped = True
                break
            continue
        streak = 0
        total_deleted += deleted
        total_updated += updated
        processed += 1
        watermark = (last_aged, event_id)
        _write_winprob_watermark(last_aged, event_id)

    caught_up = len(selected) < limit and not failed and not stopped
    if stopped or (len(selected) > 0 and processed == 0 and failed):
        terminal = "failed"
    elif failed:
        terminal = "partial"
    else:
        terminal = "complete"

    alert_reason: str | None = None
    if stopped:
        alert_reason = "stopped_on_failures"
    elif failed:
        alert_reason = "partial_failures"
    elif len(selected) > 0 and processed > 0 and total_deleted == 0:
        alert_reason = "zero_rows_collapsed"

    if alert_reason is not None:
        logger.warning(
            "collapse_snapshots_alert table=winprob reason=%s terminal=%s "
            "rows_deleted=%d keepers_updated=%d processed=%d selected=%d failed=%d",
            alert_reason,
            terminal,
            total_deleted,
            total_updated,
            processed,
            len(selected),
            len(failed),
        )

    logger.info(
        f"Snapshot collapse [winprob]: {total_deleted} rows deleted, {total_updated} keepers "
        f"updated across {processed}/{len(selected)} partitions; resumed from {source}, "
        f"watermark now ({watermark[0].isoformat()}, {watermark[1]}), "
        f"failed={len(failed)} stopped={stopped} caught_up={caught_up} terminal={terminal}"
    )
    return {
        "table": "winprob",
        "terminal": terminal,
        "alert_reason": alert_reason,
        "rows_deleted": total_deleted,
        "keepers_updated": total_updated,
        "partitions_processed": processed,
        "partitions_selected": len(selected),
        "partitions_failed": len(failed),
        "failed_event_ids": failed[:20],
        "stopped_on_failures": stopped,
        "caught_up": caught_up,
        "resumed_from": source,
        "watermark": {"last_aged": watermark[0].isoformat(), "event_id": watermark[1]},
    }


# ---------------------------------------------------------------------------
# Once-per-cycle ID walk + chunked recovery for futures & odds (#14164)
# ---------------------------------------------------------------------------


def _read_id_cursor(table: str, key: str) -> tuple[int, str]:
    """Read the persisted ``after_id`` cursor (defaults cleanly to ``0``)."""
    try:
        from app.tasks.redis_state import get_redis_client

        raw = get_redis_client().get(key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s collapse: id cursor read failed (%s); starting at 0", table, exc)
        return 0, "cursor:redis-error"
    if not raw:
        return 0, "cursor:absent"
    try:
        data = json.loads(raw)
        after_id = max(0, int(data["after_id"]))
    except (ValueError, KeyError, TypeError) as exc:
        logger.warning("%s collapse: malformed id cursor %r (%s); starting at 0", table, raw, exc)
        return 0, "cursor:malformed"
    return after_id, "redis"


def _write_id_cursor(table: str, key: str, after_id: int) -> bool:
    try:
        from app.tasks.redis_state import get_redis_client

        get_redis_client().set(
            key,
            json.dumps({"after_id": max(0, int(after_id))}),
        )  # ← keep indented comment per scan_mutation_residue
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s collapse: id cursor write failed (%s)", table, exc)
        return False
    return True


def _read_retry_ids(table: str, key: str) -> list[int]:
    try:
        from app.tasks.redis_state import get_redis_client

        raw = get_redis_client().get(key)
        if not raw:
            return []
        items = json.loads(raw)
        if not isinstance(items, list):
            return []
        out: list[int] = []
        seen: set[int] = set()
        for item in items:
            pid = int(item)
            if pid > 0 and pid not in seen:
                seen.add(pid)
                out.append(pid)
        return out[:_MAX_RETRY_QUEUE]
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s collapse: retry queue read failed (%s)", table, exc)
        return []


def _write_retry_ids(table: str, key: str, ids: list[int]) -> bool:
    try:
        from app.tasks.redis_state import get_redis_client

        deduped: list[int] = []
        seen: set[int] = set()
        for item in ids:
            pid = int(item)
            if pid > 0 and pid not in seen:
                seen.add(pid)
                deduped.append(pid)
                if len(deduped) >= _MAX_RETRY_QUEUE:
                    break
        get_redis_client().set(key, json.dumps(deduped))
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s collapse: retry queue write failed (%s)", table, exc)
        return False
    return True


def _is_statement_timeout(exc: BaseException) -> bool:
    cur: BaseException | None = exc
    for _ in range(5):
        if cur is None:
            break
        sqlstate = getattr(cur, "sqlstate", None) or getattr(
            getattr(cur, "orig", None), "sqlstate", None
        )
        name = type(cur).__name__
        msg = str(cur).lower()
        if (
            sqlstate == "57014"
            or "querycanceled" in name.lower()
            or "statement timeout" in msg
        ):
            return True
        cur = getattr(cur, "__cause__", None) or getattr(cur, "orig", None)
    return False


async def _select_id_batch(
    session,
    cfg: dict,
    cutoff: datetime,
    after_id: int,
    batch_size: int,
    *,
    max_id: int | None = None,
) -> tuple[list[int], int, bool]:
    """Loose-index-scan the next up to ``batch_size`` distinct partition IDs after ``after_id``.

    Returns ``(eligible_ids, max_seen_id, reached_end)`` where ``eligible_ids`` holds
    only IDs having at least one row with ``captured_at < cutoff``.
    """
    tbl = cfg["table"]
    pcol = cfg["partition_col"]
    upper_sql = f" AND t.{pcol} <= :max_id" if max_id is not None else ""
    base_upper = f" AND {pcol} <= :max_id" if max_id is not None else ""
    sql = text(
        f"""
        WITH RECURSIVE next_ids(pid, depth) AS (
            (
                SELECT {pcol}, 1
                FROM {tbl}
                WHERE {pcol} > :after_id{base_upper}
                ORDER BY {pcol} ASC
                LIMIT 1
            )
            UNION ALL
            SELECT (
                SELECT t.{pcol}
                FROM {tbl} t
                WHERE t.{pcol} > n.pid{upper_sql}
                ORDER BY t.{pcol} ASC
                LIMIT 1
            ), n.depth + 1
            FROM next_ids n
            WHERE n.pid IS NOT NULL
              AND n.depth <= :batch_size
        )
        SELECT
            pid,
            EXISTS (
                SELECT 1
                FROM {tbl} t
                WHERE t.{pcol} = next_ids.pid
                  AND t.captured_at < :cutoff
            ) AS has_aged
        FROM next_ids
        WHERE pid IS NOT NULL
        ORDER BY pid ASC
        """
    )
    params: dict = {
        "after_id": int(after_id),
        "cutoff": cutoff,
        "batch_size": int(batch_size),
    }
    if max_id is not None:
        params["max_id"] = int(max_id)

    rows = (await session.execute(sql, params)).fetchall()
    reached_end = len(rows) <= batch_size
    page_rows = rows[:batch_size]
    if not page_rows:
        return [], int(after_id), True
    max_seen_id = max(int(r[0]) for r in page_rows)
    eligible = [int(r[0]) for r in page_rows if bool(r[1])]
    return eligible, max_seen_id, reached_end


async def _collapse_partition_chunked(
    cfg: dict, partition_id: int, cutoff: datetime, deadline: float
) -> tuple[int, int, bool]:
    """Collapse a large partition in time chunks so >60s partitions still finish."""
    tbl = cfg["table"]
    pcol = cfg["partition_col"]
    bounds_sql = text(
        f"""
        SELECT MIN(captured_at), MAX(captured_at)
        FROM {tbl}
        WHERE {pcol} = :part_id
          AND captured_at < :cutoff
        """
    )
    async with get_task_session(
        statement_timeout_ms=_PARTITION_STMT_TIMEOUT_MS
    ) as session:
        bounds = (
            await session.execute(bounds_sql, {"part_id": partition_id, "cutoff": cutoff})
        ).first()
    if bounds is None or bounds[0] is None or bounds[1] is None:
        return 0, 0, True

    min_ts, max_ts = bounds[0], bounds[1]
    if min_ts.tzinfo is None:
        min_ts = min_ts.replace(tzinfo=timezone.utc)
    if max_ts.tzinfo is None:
        max_ts = max_ts.replace(tzinfo=timezone.utc)
    end_limit = min(cutoff, max_ts + timedelta(microseconds=1))
    if min_ts >= end_limit:
        return 0, 0, True

    windows: list[tuple[datetime, datetime]] = []
    cur = min_ts
    while cur < end_limit:
        nxt = min(cur + _INITIAL_CHUNK_DELTA, end_limit)
        windows.append((cur, nxt))
        cur = nxt
    stack = list(reversed(windows))

    total_deleted = 0
    total_updated = 0
    while stack:
        if time.monotonic() >= deadline:
            return total_deleted, total_updated, False
        w_start, w_end = stack.pop()
        try:
            async with get_task_session(
                statement_timeout_ms=_PARTITION_STMT_TIMEOUT_MS
            ) as session:
                d_win, u_win = await _collapse_partition_window_sql(
                    session, cfg, partition_id, w_start, w_end
                )
        except Exception as exc:  # noqa: BLE001
            if _is_statement_timeout(exc) and (w_end - w_start) > _MIN_CHUNK_DELTA:
                mid = w_start + (w_end - w_start) / 2
                stack.append((mid, w_end))
                stack.append((w_start, mid))
                continue
            raise
        total_deleted += d_win
        total_updated += u_win

    if time.monotonic() >= deadline:
        return total_deleted, total_updated, False

    # Final pass merges runs crossing chunk boundaries and bridges valid_until cleanly.
    async with get_task_session(
        statement_timeout_ms=_PARTITION_STMT_TIMEOUT_MS
    ) as session:
        d_fin, u_fin = await _collapse_partition_sql(session, cfg, partition_id, cutoff)
    return total_deleted + d_fin, total_updated + u_fin, True


async def _collapse_id_walk_progress(
    table: str,
    cfg: dict,
    cutoff: datetime,
    *,
    limit: int | None,
    time_budget_seconds: float,
) -> dict:
    """Walk all partition IDs strictly once per cycle inside ``time_budget_seconds``."""
    pconf = _ID_WALK_CONFIG[table]
    ckey = pconf["cursor_key"]
    rkey = pconf["retry_key"]
    id_field = pconf["id_field"]

    started_at = time.monotonic()
    deadline = started_at + max(0.0, time_budget_seconds)
    after_id, source = _read_id_cursor(table, ckey)
    initial_after_id = after_id
    retry_queue = _read_retry_ids(table, rkey)

    total_deleted = 0
    total_updated = 0
    processed = 0
    selected_count = 0
    chunked_count = 0
    failed: list[int] = []
    streak = 0
    stopped_on_failures = False
    stopped_on_budget = False
    cycle_completed = False
    wrapped = False
    done_this_run: set[int] = set()

    async def _run_one(part_id: int) -> tuple[bool, bool]:
        """Return ``(succeeded, hit_budget)``."""
        nonlocal total_deleted, total_updated, processed, chunked_count, streak, stopped_on_failures
        try:
            async with get_task_session(
                statement_timeout_ms=_PARTITION_STMT_TIMEOUT_MS
            ) as session:
                deleted, updated = await _collapse_partition_sql(
                    session, cfg, part_id, cutoff
                )
        except SoftTimeLimitExceeded:
            logger.warning(
                "collapse_snapshots_alert table=%s reason=soft_time_limit "
                "processed=%d rows_deleted=%d keepers_updated=%d cursor_after_id=%d",
                table,
                processed,
                total_deleted,
                total_updated,
                after_id,
            )
            raise
        except Exception as exc:  # noqa: BLE001
            if _is_statement_timeout(exc):
                logger.warning(
                    "%s collapse: partition %s exceeded %d ms timeout; retrying in chunks",
                    table,
                    part_id,
                    _PARTITION_STMT_TIMEOUT_MS,
                )
                try:
                    c_del, c_upd, c_done = await _collapse_partition_chunked(
                        cfg, part_id, cutoff, deadline
                    )
                except SoftTimeLimitExceeded:
                    raise
                except Exception:  # noqa: BLE001
                    logger.exception("%s collapse: chunked partition %s failed", table, part_id)
                    failed.append(part_id)
                    if part_id not in retry_queue:
                        retry_queue.append(part_id)
                        _write_retry_ids(table, rkey, retry_queue)
                    streak += 1
                    if streak >= _MAX_CONSECUTIVE_FAILURES:
                        stopped_on_failures = True
                    return False, False
                total_deleted += c_del
                total_updated += c_upd
                chunked_count += 1
                if not c_done:
                    return False, True
                streak = 0
                processed += 1
                return True, False
            logger.exception("%s collapse: partition %s failed", table, part_id)
            failed.append(part_id)
            if part_id not in retry_queue:
                retry_queue.append(part_id)
                _write_retry_ids(table, rkey, retry_queue)
            streak += 1
            if streak >= _MAX_CONSECUTIVE_FAILURES:
                stopped_on_failures = True
            return False, False

        streak = 0
        total_deleted += deleted
        total_updated += updated
        processed += 1
        return True, False

    # 1. Drain any previously deferred large/errored partition IDs first.
    pending_retries = list(retry_queue)
    for pid in pending_retries:
        if stopped_on_failures or (limit is not None and processed >= limit):
            break
        if time.monotonic() >= deadline:
            stopped_on_budget = True
            break
        selected_count += 1
        ok, hit_budget = await _run_one(pid)
        if hit_budget:
            stopped_on_budget = True
            break
        if ok:
            done_this_run.add(pid)
            retry_queue = [x for x in retry_queue if x != pid]
            _write_retry_ids(table, rkey, retry_queue)

    # 2. Walk strictly forward by ID, wrapping once when reaching the end.
    while not stopped_on_failures and not stopped_on_budget:
        if limit is not None and processed >= limit:
            break
        if time.monotonic() >= deadline:
            stopped_on_budget = True
            break
        remaining_limit = None if limit is None else max(1, limit - processed)
        batch_size = (
            min(_ID_WALK_BATCH_SIZE, remaining_limit)
            if remaining_limit is not None
            else _ID_WALK_BATCH_SIZE
        )
        max_id = initial_after_id if wrapped else None
        async with get_task_session(
            statement_timeout_ms=_SELECTOR_STMT_TIMEOUT_MS
        ) as session:
            eligible_ids, max_seen_id, reached_end = await _select_id_batch(
                session, cfg, cutoff, after_id, batch_size, max_id=max_id
            )

        if not eligible_ids:
            if reached_end:
                if wrapped or initial_after_id == 0 or selected_count > 0:
                    after_id = 0
                    _write_id_cursor(table, ckey, 0)
                    cycle_completed = True
                    break
                wrapped = True
                after_id = 0
                _write_id_cursor(table, ckey, 0)
                continue
            after_id = max_seen_id
            _write_id_cursor(table, ckey, after_id)
            continue

        batch_stopped = False
        for pid in eligible_ids:
            if time.monotonic() >= deadline:
                stopped_on_budget = True
                batch_stopped = True
                break
            if pid in done_this_run:
                after_id = pid
                _write_id_cursor(table, ckey, after_id)
                continue
            selected_count += 1
            ok, hit_budget = await _run_one(pid)
            if hit_budget:
                stopped_on_budget = True
                batch_stopped = True
                break
            if stopped_on_failures:
                batch_stopped = True
                break
            if ok:
                done_this_run.add(pid)
                after_id = pid
                _write_id_cursor(table, ckey, after_id)
                if pid in retry_queue:
                    retry_queue = [x for x in retry_queue if x != pid]
                    _write_retry_ids(table, rkey, retry_queue)

        if batch_stopped:
            break

        if max_seen_id > after_id:
            after_id = max_seen_id
            _write_id_cursor(table, ckey, after_id)
        if reached_end:
            after_id = 0
            _write_id_cursor(table, ckey, 0)
            cycle_completed = True
            break

    if stopped_on_failures or (selected_count > 0 and processed == 0 and failed):
        terminal = "failed"
    elif failed:
        terminal = "partial"
    else:
        terminal = "complete"

    alert_reason: str | None = None
    if stopped_on_failures:
        alert_reason = "stopped_on_failures"
    elif failed:
        alert_reason = "partial_failures"
    elif processed > 0 and total_deleted == 0:
        alert_reason = "zero_rows_collapsed"

    if alert_reason is not None:
        logger.warning(
            "collapse_snapshots_alert table=%s reason=%s terminal=%s "
            "rows_deleted=%d keepers_updated=%d processed=%d selected=%d failed=%d "
            "cursor_after_id=%d stopped_on_budget=%s",
            table,
            alert_reason,
            terminal,
            total_deleted,
            total_updated,
            processed,
            selected_count,
            len(failed),
            after_id,
            stopped_on_budget,
        )

    elapsed_s = round(time.monotonic() - started_at, 3)
    logger.info(
        f"Snapshot collapse [{table}]: {total_deleted} rows deleted, {total_updated} keepers "
        f"updated across {processed} partitions (chunked={chunked_count}) in {elapsed_s:.2f}s; "
        f"resumed from {source} (initial={initial_after_id}), cursor_after_id={after_id}, "
        f"cycle_completed={cycle_completed} stopped_on_budget={stopped_on_budget} "
        f"retry_queue={len(retry_queue)} failed={len(failed)} terminal={terminal}"
    )
    summary: dict = {
        "table": table,
        "terminal": terminal,
        "alert_reason": alert_reason,
        "rows_deleted": total_deleted,
        "keepers_updated": total_updated,
        "partitions_processed": processed,
        "partitions_selected": selected_count,
        "partitions_chunked": chunked_count,
        "partitions_failed": len(failed),
        "failed_partition_ids": failed[:20],
        "retry_queue_depth": len(retry_queue),
        "stopped_on_failures": stopped_on_failures,
        "stopped_on_budget": stopped_on_budget,
        "cycle_completed": cycle_completed,
        "caught_up": cycle_completed and not failed and not stopped_on_failures,
        "elapsed_seconds": elapsed_s,
        "resumed_from": source,
        "cursor_after_id": after_id,
    }
    if id_field == "event_id":
        summary["failed_event_ids"] = failed[:20]
    return summary


# ---------------------------------------------------------------------------
# Chronological time-window walk (b) for backlog drain (#14164)
# ---------------------------------------------------------------------------


def _day_cursor_key(table: str) -> str:
    return f"{_DAY_WALK_CURSOR_PREFIX}{table}"


def _read_day_cursor(table: str, key: str) -> tuple[datetime | None, str]:
    """Read the persisted UTC ISO day-walk cursor (None when absent/malformed)."""
    try:
        from app.tasks.redis_state import get_redis_client

        raw = get_redis_client().get(key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s day collapse: cursor read failed (%s)", table, exc)
        return None, "cursor:redis-error"
    if not raw:
        return None, "cursor:absent"
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        if isinstance(raw, str) and raw.lstrip().startswith("{"):
            cursor_str = json.loads(raw)["cursor_at"]
        else:
            cursor_str = str(raw)
        parsed = datetime.fromisoformat(cursor_str)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc), "redis"
    except (ValueError, KeyError, TypeError) as exc:
        logger.warning("%s day collapse: malformed cursor %r (%s)", table, raw, exc)
        return None, "cursor:malformed"


def _write_day_cursor(table: str, key: str, cursor_at: datetime) -> bool:
    try:
        from app.tasks.redis_state import get_redis_client

        utc_ts = (
            cursor_at.replace(tzinfo=timezone.utc)
            if cursor_at.tzinfo is None
            else cursor_at.astimezone(timezone.utc)
        )
        get_redis_client().set(
            key,
            json.dumps({"cursor_at": utc_ts.isoformat()}),
        )  # ← keep indented comment per scan_mutation_residue
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s day collapse: cursor write failed (%s)", table, exc)
        return False
    return True


async def _select_oldest_aged_timestamp(
    session, cfg: dict, cutoff: datetime
) -> datetime | None:
    tbl = cfg["table"]
    row = (
        await session.execute(
            text(f"SELECT MIN(captured_at) FROM {tbl} WHERE captured_at < :cutoff"),
            {"cutoff": cutoff},
        )
    ).first()
    oldest = row[0] if row else None
    if oldest is None:
        return None
    if oldest.tzinfo is None:
        return oldest.replace(tzinfo=timezone.utc)
    return oldest.astimezone(timezone.utc)


async def _collapse_day_walk_progress(
    table: str,
    cfg: dict,
    cutoff: datetime,
    *,
    limit: int | None,
    time_budget_seconds: float,
    max_days: float | None = None,
    slice_hours: float = 1.0,
) -> dict:
    """Collapse backlog chronologically across time slices using the captured_at index (#14164)."""
    from collections import deque

    started_at = time.monotonic()
    deadline = started_at + max(0.0, time_budget_seconds)
    cutoff_utc = (
        cutoff.replace(tzinfo=timezone.utc)
        if cutoff.tzinfo is None
        else cutoff.astimezone(timezone.utc)
    )
    ckey = _day_cursor_key(table)
    cursor_at, source = _read_day_cursor(table, ckey)

    if cursor_at is None:
        async with get_task_session(
            statement_timeout_ms=_SELECTOR_STMT_TIMEOUT_MS
        ) as session:
            oldest = await _select_oldest_aged_timestamp(session, cfg, cutoff_utc)
        if oldest is None:
            elapsed_s = round(time.monotonic() - started_at, 3)
            return {
                "mode": "day_walk",
                "table": table,
                "terminal": "complete",
                "alert_reason": None,
                "rows_deleted": 0,
                "keepers_updated": 0,
                "slices_processed": 0,
                "slices_bisected": 0,
                "slices_failed": 0,
                "cursor_at": cutoff_utc.isoformat(),
                "cutoff": cutoff_utc.isoformat(),
                "caught_up": True,
                "stopped_on_budget": False,
                "elapsed_seconds": elapsed_s,
                "resumed_from": f"{source}:empty",
            }
        cursor_at = oldest.replace(minute=0, second=0, microsecond=0)
        if source == "cursor:absent":
            source = "oldest:init"

    if cursor_at >= cutoff_utc:
        elapsed_s = round(time.monotonic() - started_at, 3)
        return {
            "mode": "day_walk",
            "table": table,
            "terminal": "complete",
            "alert_reason": None,
            "rows_deleted": 0,
            "keepers_updated": 0,
            "slices_processed": 0,
            "slices_bisected": 0,
            "slices_failed": 0,
            "cursor_at": cursor_at.isoformat(),
            "cutoff": cutoff_utc.isoformat(),
            "caught_up": True,
            "stopped_on_budget": False,
            "elapsed_seconds": elapsed_s,
            "resumed_from": source,
        }

    base_delta = max(_DAY_WALK_MIN_SLICE, timedelta(hours=float(slice_hours)))
    end_limit = (
        cutoff_utc
        if max_days is None
        else min(cutoff_utc, cursor_at + timedelta(days=float(max_days)))
    )

    total_deleted = 0
    total_updated = 0
    processed = 0
    bisected = 0
    failed_windows: list[str] = []
    stopped_on_budget = False
    pending: deque[tuple[datetime, datetime]] = deque()
    next_start = cursor_at

    while pending or next_start < end_limit:
        if limit is not None and processed >= limit:
            break
        if time.monotonic() >= deadline:
            stopped_on_budget = True
            break
        if not pending:
            w_end = min(end_limit, next_start + base_delta)
            pending.append((next_start, w_end))
            next_start = w_end

        w_start, w_end = pending.popleft()
        try:
            async with get_task_session(
                statement_timeout_ms=_DAY_WALK_STMT_TIMEOUT_MS
            ) as session:
                deleted, updated = await _collapse_window_sql(
                    session, cfg, w_start, w_end
                )
        except SoftTimeLimitExceeded:
            logger.warning(
                "collapse_snapshots_alert table=%s mode=day_walk reason=soft_time_limit "
                "processed=%d rows_deleted=%d keepers_updated=%d cursor_at=%s",
                table,
                processed,
                total_deleted,
                total_updated,
                cursor_at.isoformat(),
            )
            raise
        except Exception as exc:  # noqa: BLE001
            if _is_statement_timeout(exc) and (w_end - w_start) > _DAY_WALK_MIN_SLICE:
                mid = w_start + (w_end - w_start) / 2
                pending.appendleft((mid, w_end))
                pending.appendleft((w_start, mid))
                bisected += 1
                logger.warning(
                    "%s day collapse: slice [%s, %s) timed out; bisecting at %s",
                    table,
                    w_start.isoformat(),
                    w_end.isoformat(),
                    mid.isoformat(),
                )
                continue
            logger.exception(
                "%s day collapse: slice [%s, %s) failed",
                table,
                w_start.isoformat(),
                w_end.isoformat(),
            )
            failed_windows.append(f"{w_start.isoformat()}..{w_end.isoformat()}")
            break

        total_deleted += deleted
        total_updated += updated
        processed += 1
        cursor_at = w_end
        _write_day_cursor(table, ckey, cursor_at)

    caught_up = (
        not failed_windows
        and not stopped_on_budget
        and not pending
        and cursor_at >= cutoff_utc
    )
    if failed_windows and processed == 0:
        terminal = "failed"
        alert_reason = "slice_failed"
    elif failed_windows:
        terminal = "partial"
        alert_reason = "partial_failures"
    elif stopped_on_budget:
        terminal = "partial"
        alert_reason = "stopped_on_budget"
    elif processed > 0 and total_deleted == 0:
        terminal = "complete"
        alert_reason = "zero_rows_collapsed"
    else:
        terminal = "complete"
        alert_reason = None

    if alert_reason is not None:
        logger.warning(
            "collapse_snapshots_alert table=%s mode=day_walk reason=%s terminal=%s "
            "rows_deleted=%d keepers_updated=%d slices_processed=%d slices_bisected=%d cursor_at=%s",
            table,
            alert_reason,
            terminal,
            total_deleted,
            total_updated,
            processed,
            bisected,
            cursor_at.isoformat(),
        )

    elapsed_s = round(time.monotonic() - started_at, 3)
    logger.info(
        "Snapshot day collapse [%s]: %d rows deleted, %d keepers updated across "
        "%d slices (bisected=%d, failed=%d) in %.2fs; resumed_from=%s "
        "cursor_at=%s cutoff=%s caught_up=%s stopped_on_budget=%s terminal=%s",
        table,
        total_deleted,
        total_updated,
        processed,
        bisected,
        len(failed_windows),
        elapsed_s,
        source,
        cursor_at.isoformat(),
        cutoff_utc.isoformat(),
        caught_up,
        stopped_on_budget,
        terminal,
    )
    return {
        "mode": "day_walk",
        "table": table,
        "terminal": terminal,
        "alert_reason": alert_reason,
        "rows_deleted": total_deleted,
        "keepers_updated": total_updated,
        "slices_processed": processed,
        "slices_bisected": bisected,
        "slices_failed": len(failed_windows),
        "failed_windows": failed_windows[:10],
        "cursor_at": cursor_at.isoformat(),
        "cutoff": cutoff_utc.isoformat(),
        "caught_up": caught_up,
        "stopped_on_budget": stopped_on_budget,
        "elapsed_seconds": elapsed_s,
        "resumed_from": source,
    }


# ---------------------------------------------------------------------------
# Crypto cleanup
# ---------------------------------------------------------------------------

async def _cleanup_crypto_impl(batch_size: int = 5000):
    """Delete all crypto futures data (markets, outcomes, snapshots) in batches."""
    async with get_task_session() as session:
        stats = {"snapshots_deleted": 0, "outcomes_deleted": 0, "markets_deleted": 0}

        # Get crypto market IDs
        result = await session.execute(text(
            "SELECT id FROM futures_markets WHERE llm_sport_category = 'crypto'"
        ))
        market_ids = [r[0] for r in result.fetchall()]
        if not market_ids:
            return {"status": "nothing_to_delete", **stats}

        # Get outcome IDs
        result = await session.execute(text(
            "SELECT id FROM futures_outcomes WHERE market_id = ANY(:ids)"
        ), {"ids": market_ids})
        outcome_ids = [r[0] for r in result.fetchall()]

        # Delete snapshots in batches
        if outcome_ids:
            while True:
                result = await session.execute(text("""
                    DELETE FROM futures_odds_snapshots
                    WHERE id IN (
                        SELECT id FROM futures_odds_snapshots
                        WHERE outcome_id = ANY(:ids) LIMIT :batch
                    )
                """), {"ids": outcome_ids, "batch": batch_size})
                deleted = result.rowcount
                await session.commit()
                stats["snapshots_deleted"] += deleted
                logger.info("Crypto cleanup: deleted %d snapshots (total: %d)",
                           deleted, stats["snapshots_deleted"])
                if deleted < batch_size:
                    break

        # Delete outcomes
        result = await session.execute(text(
            "DELETE FROM futures_outcomes WHERE market_id = ANY(:ids)"
        ), {"ids": market_ids})
        stats["outcomes_deleted"] = result.rowcount
        await session.commit()

        # Delete markets
        result = await session.execute(text(
            "DELETE FROM futures_markets WHERE llm_sport_category = 'crypto'"
        ))
        stats["markets_deleted"] = result.rowcount
        await session.commit()

        logger.info("Crypto cleanup complete: %s", stats)
        return {"status": "success", **stats}
