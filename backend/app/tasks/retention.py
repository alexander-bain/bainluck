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
    },
}


async def _collapse_snapshots_impl(min_age_hours: int = 48, table: str = "odds", limit: int = 200):
    if table not in _TABLE_CONFIG:
        return {
            "terminal": "failed",
            "alert_reason": "unknown_table",
            "error": f"Unknown table: {table}. Use 'odds', 'winprob', or 'futures'.",
        }

    cfg = _TABLE_CONFIG[table]
    cutoff = datetime.now(timezone.utc) - timedelta(hours=min_age_hours)
    return await _collapse_table_progress(table, cfg, cutoff, limit)


def _run_boundary_sql(cfg: dict) -> tuple[str, str]:
    """The ``ordered`` CTE's comparison columns and the ``is_new_run`` expression.

    A table with ``run_cols`` (odds, #11286) starts a new run at its first row
    and wherever any listed column IS DISTINCT FROM the previous row's. Every
    other table keeps the single-``value_col`` comparison unchanged.
    """
    scol = cfg["sub_partition_col"]
    window = f"OVER (PARTITION BY {scol} ORDER BY captured_at, id)"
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


async def _collapse_partition_sql(session, cfg: dict, partition_id: int, cutoff: datetime) -> tuple[int, int]:
    """Collapse consecutive identical rows for one partition using pure SQL.

    Uses window functions to identify runs of identical values, then:
    1. Updates keepers (first row of each run) with aggregated valid_until + reading_count
    2. Deletes non-keeper rows from runs of length > 1

    Returns (rows_deleted, keepers_updated).
    """
    if cfg.get("evidence_contract"):
        return await _collapse_winprob_partition_sql(session, cfg, partition_id, cutoff)

    tbl = cfg["table"]
    pcol = cfg["partition_col"]
    scol = cfg["sub_partition_col"]
    compare_sql, new_run_sql = _run_boundary_sql(cfg)

    # ------------------------------------------------------------------
    # CTE-based approach:
    #
    # 1. ordered: all rows for this partition (before cutoff), with LAG()
    #    to compare each row's value with the previous row in the same
    #    (partition_col, sub_partition_col) group.
    #
    # 2. run_marked: flag each row as a "new run" boundary when the value
    #    changes (or is the first row). Use IS DISTINCT FROM for NULL-safe
    #    comparison.
    #
    # 3. run_grouped: assign a run_group_id via cumulative SUM of boundaries.
    #
    # 4. run_stats: for each run of length > 1, compute the keeper ID
    #    (MIN(id)), last timestamp, and total reading count.
    #
    # Then UPDATE keepers and DELETE non-keepers.
    # ------------------------------------------------------------------

    # Step 1: Update keepers with aggregated valid_until and reading_count
    update_sql = text(f"""
        WITH ordered AS (
            SELECT
                id,
                {scol},
                captured_at,
                valid_until,
                reading_count,
                {compare_sql}
            FROM {tbl}
            WHERE {pcol} = :part_id
              AND captured_at < :cutoff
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
                MIN(id) AS keeper_id,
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
    """)

    result = await session.execute(update_sql, {"part_id": partition_id, "cutoff": cutoff})
    keepers_updated = result.rowcount

    # Step 2: Delete non-keeper rows from runs of length > 1
    # We need to re-run the CTE to identify which rows are NOT keepers
    delete_sql = text(f"""
        WITH ordered AS (
            SELECT
                id,
                {scol},
                captured_at,
                {compare_sql}
            FROM {tbl}
            WHERE {pcol} = :part_id
              AND captured_at < :cutoff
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
                MIN(id) AS keeper_id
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
    """)

    result = await session.execute(delete_sql, {"part_id": partition_id, "cutoff": cutoff})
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
ODDS_WATERMARK_KEY = "retention:odds:selector_watermark"
ODDS_SELECTOR_FLOOR_HOURS = 24 * 180
ODDS_SELECTOR_SLICE_HOURS = 24
FUTURES_WATERMARK_KEY = "retention:futures:selector_watermark"
FUTURES_SELECTOR_FLOOR_HOURS = 24 * 180
FUTURES_SELECTOR_SLICE_HOURS = 6
_MAX_SELECTOR_SLICES = 48
_SELECTOR_STMT_TIMEOUT_MS = 30_000
_PARTITION_STMT_TIMEOUT_MS = 60_000
_MAX_CONSECUTIVE_FAILURES = 3

_PROGRESS_CONFIG: dict[str, dict] = {
    "winprob": {
        "watermark_key": WINPROB_WATERMARK_KEY,
        "floor_hours": WINPROB_SELECTOR_FLOOR_HOURS,
        "slice_hours": None,
        "id_field": "event_id",
        "heartbeat_env": "HEARTBEAT_URL_COLLAPSE_SNAPSHOTS_WINPROB",
    },
    "odds": {
        "watermark_key": ODDS_WATERMARK_KEY,
        "floor_hours": ODDS_SELECTOR_FLOOR_HOURS,
        "slice_hours": ODDS_SELECTOR_SLICE_HOURS,
        "id_field": "event_id",
        "heartbeat_env": "HEARTBEAT_URL_COLLAPSE_SNAPSHOTS_ODDS",
    },
    "futures": {
        "watermark_key": FUTURES_WATERMARK_KEY,
        "floor_hours": FUTURES_SELECTOR_FLOOR_HOURS,
        "slice_hours": FUTURES_SELECTOR_SLICE_HOURS,
        "id_field": "outcome_id",
        "heartbeat_env": "HEARTBEAT_URL_COLLAPSE_SNAPSHOTS_FUTURES",
    },
}


def _read_table_watermark(
    table: str, key: str, id_field: str, floor: datetime
) -> tuple[datetime, int, str]:
    """Where the walk resumes: ``(last_aged, part_id, source)``.

    Anything unusable — no key, Redis down, a malformed value, or a watermark
    behind the floor — resumes at the floor, and ``source`` says which.
    """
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
        )  # ← load-bearing: a bare `        )` above this handler is the exact
        # replacement text of `typeahead_outcome_arm_mutations:M2-NO-LIMIT`, and
        # `scan_mutation_residue` Pass B reds it as residue in any changed file.
        # Same fix as `generic_market_history_fill.py` and its siblings.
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
    """The next `limit` partitions after `(after_ts, after_id)`, oldest latest-aged first.

    `MAX(captured_at)` over the rows at or after `after_ts` IS the partition's
    latest aged reading, because any partition this returns has at least one.
    """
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


async def _select_sliced_partitions(
    session,
    cfg: dict,
    cutoff: datetime,
    after_ts: datetime,
    after_id: int,
    limit: int,
    *,
    slice_hours: int,
) -> tuple[list[tuple[int, datetime]], bool, datetime | None]:
    """Select the next `limit` partitions via bounded ``captured_at`` slices (#14164).

    Instead of scanning and grouping all rows in ``[after_ts, cutoff)`` across a
    210 GB table before ``LIMIT``, walk forward in bounded time windows seeded
    from an ``ORDER BY captured_at ASC LIMIT 1`` B-tree probe. Returns
    ``(selected, exhausted, empty_cursor_advance)``.
    """
    tbl = cfg["table"]
    pcol = cfg["partition_col"]
    probe_sql = text(
        f"""
        SELECT captured_at
        FROM {tbl}
        WHERE captured_at >= :cursor_ts
          AND captured_at < :cutoff
        ORDER BY captured_at ASC
        LIMIT 1
        """
    )
    slice_sql = text(
        f"""
        SELECT {pcol}, MAX(captured_at) AS last_aged
        FROM {tbl}
        WHERE captured_at >= :slice_start
          AND captured_at < :slice_end
        GROUP BY {pcol}
        HAVING (MAX(captured_at), {pcol})
               > (CAST(:after_ts AS timestamptz), CAST(:after_id AS bigint))
        ORDER BY last_aged, {pcol}
        LIMIT :lim
        """
    )

    by_id: dict[int, datetime] = {}
    cursor_ts = after_ts
    exhausted = False
    empty_advance: datetime | None = None
    slice_delta = timedelta(hours=slice_hours)

    for _ in range(_MAX_SELECTOR_SLICES):
        if cursor_ts >= cutoff:
            exhausted = True
            break
        probe_row = (
            await session.execute(probe_sql, {"cursor_ts": cursor_ts, "cutoff": cutoff})
        ).first()
        if probe_row is None or probe_row[0] is None:
            exhausted = True
            break
        first_ts = probe_row[0]
        if first_ts.tzinfo is None:
            first_ts = first_ts.replace(tzinfo=timezone.utc)
        slice_start = max(cursor_ts, first_ts)
        slice_end = min(slice_start + slice_delta, cutoff)

        rows = (
            await session.execute(
                slice_sql,
                {
                    "slice_start": slice_start,
                    "slice_end": slice_end,
                    "after_ts": after_ts,
                    "after_id": after_id,
                    "lim": limit,
                },
            )
        ).fetchall()
        for r in rows:
            pid = int(r[0])
            ts = r[1]
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            prev_ts = by_id.get(pid)
            if prev_ts is None or ts > prev_ts:
                by_id[pid] = ts

        if not by_id and slice_end > after_ts:
            empty_advance = slice_end
        cursor_ts = slice_end
        if len(by_id) >= limit:
            break
        if slice_end >= cutoff:
            exhausted = True
            break

    ordered = sorted(by_id.items(), key=lambda item: (item[1], item[0]))[:limit]
    return ordered, exhausted, (empty_advance if not ordered else None)


async def _collapse_table_progress(
    table: str, cfg: dict, cutoff: datetime, limit: int
) -> dict:
    """One bounded, resumable collapse pass for ``table``."""
    from app.utils.heartbeat import ping_heartbeat_async

    pconf = _PROGRESS_CONFIG[table]
    wkey = pconf["watermark_key"]
    id_field = pconf["id_field"]
    floor = cutoff - timedelta(hours=pconf["floor_hours"])
    if table == "winprob":
        after_ts, after_id, source = _read_winprob_watermark(floor)
    else:
        after_ts, after_id, source = _read_table_watermark(table, wkey, id_field, floor)

    exhausted = False
    empty_advance: datetime | None = None
    slice_hours = pconf["slice_hours"]
    if slice_hours is None:
        async with get_task_session() as session:
            selected = await _select_winprob_partitions(
                session, cfg, cutoff, after_ts, after_id, limit
            )
            exhausted = len(selected) < limit
    else:
        async with get_task_session(
            statement_timeout_ms=_SELECTOR_STMT_TIMEOUT_MS
        ) as session:
            selected, exhausted, empty_advance = await _select_sliced_partitions(
                session,
                cfg,
                cutoff,
                after_ts,
                after_id,
                limit,
                slice_hours=slice_hours,
            )

    total_deleted = 0
    total_updated = 0
    processed = 0
    failed: list[int] = []
    streak = 0
    stopped = False
    watermark = (after_ts, after_id)

    for part_id, last_aged in selected:
        try:
            session_kw = (
                {}
                if slice_hours is None
                else {"statement_timeout_ms": _PARTITION_STMT_TIMEOUT_MS}
            )
            async with get_task_session(**session_kw) as session:
                deleted, updated = await _collapse_partition_sql(
                    session, cfg, part_id, cutoff
                )
        except SoftTimeLimitExceeded:
            logger.warning(
                "collapse_snapshots_alert table=%s reason=soft_time_limit "
                "processed=%d selected=%d rows_deleted=%d keepers_updated=%d "
                "watermark_ts=%s watermark_id=%d",
                table,
                processed,
                len(selected),
                total_deleted,
                total_updated,
                watermark[0].isoformat(),
                watermark[1],
            )
            raise
        except Exception:  # noqa: BLE001 — one bad partition must not end the pass (gotcha #42)
            logger.exception("%s collapse: partition %s failed", table, part_id)
            failed.append(part_id)
            streak += 1
            if streak >= _MAX_CONSECUTIVE_FAILURES:
                stopped = True
                break
            continue
        streak = 0
        total_deleted += deleted
        total_updated += updated
        processed += 1
        watermark = (last_aged, part_id)
        if table == "winprob":
            _write_winprob_watermark(last_aged, part_id)
        else:
            _write_table_watermark(table, wkey, id_field, last_aged, part_id)

    if not selected and empty_advance is not None and empty_advance > watermark[0]:
        watermark = (empty_advance, 0)
        _write_table_watermark(table, wkey, id_field, empty_advance, 0)

    caught_up = exhausted and len(selected) < limit and not failed and not stopped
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
            "collapse_snapshots_alert table=%s reason=%s terminal=%s "
            "rows_deleted=%d keepers_updated=%d processed=%d selected=%d failed=%d",
            table,
            alert_reason,
            terminal,
            total_deleted,
            total_updated,
            processed,
            len(selected),
            len(failed),
        )

    if terminal == "complete" and not stopped and not failed:
        await ping_heartbeat_async(
            pconf["heartbeat_env"],
            fallback_env_var="HEARTBEAT_URL_COLLAPSE_SNAPSHOTS",
        )

    logger.info(
        f"Snapshot collapse [{table}]: {total_deleted} rows deleted, {total_updated} keepers "
        f"updated across {processed}/{len(selected)} partitions; resumed from {source}, "
        f"watermark now ({watermark[0].isoformat()}, {watermark[1]}), "
        f"failed={len(failed)} stopped={stopped} caught_up={caught_up} terminal={terminal}"
    )
    summary: dict = {
        "table": table,
        "terminal": terminal,
        "alert_reason": alert_reason,
        "rows_deleted": total_deleted,
        "keepers_updated": total_updated,
        "partitions_processed": processed,
        "partitions_selected": len(selected),
        "partitions_failed": len(failed),
        "failed_partition_ids": failed[:20],
        "stopped_on_failures": stopped,
        "caught_up": caught_up,
        "resumed_from": source,
        "watermark": {"last_aged": watermark[0].isoformat(), id_field: watermark[1]},
    }
    if id_field == "event_id":
        summary["failed_event_ids"] = failed[:20]
    return summary


async def _collapse_winprob_progress(cfg: dict, cutoff: datetime, limit: int) -> dict:
    """One bounded, resumable win-probability collapse pass. See the section notes."""
    return await _collapse_table_progress("winprob", cfg, cutoff, limit)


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
