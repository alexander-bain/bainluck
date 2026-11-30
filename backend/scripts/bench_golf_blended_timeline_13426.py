"""Read-only timing benchmark for #13426 golf blended tournament timeline.

Supports two modes:
- ``--synthetic``: local simulation of (a) 1 live full-field tournament (156 golfers,
  2 sources, 4 days of dense snapshots) and (b) 1 multi-month major (120 golfers,
  90+ days of snapshots). No database or network access.
- ``--live-db``: read-only timing against PostgreSQL for one live full-field
  tournament and one multi-month major. Run ONLY when explicitly approved and
  never during blackout windows.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Sequence

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.routes import golf as golf_route  # noqa: E402
from app.utils.golf_blended_timeline import (  # noqa: E402
    GOLF_TIMELINE_PROBE_BUCKET_CHUNK,
    ClosedBucketEntry,
    SnapshotReading,
    build_golf_blended_timeline,
    detach_winner_market,
    history_fetch_floor,
    pick_anchor_eval_times,
    plan_probe_eval_times,
    select_drawn_outcome_ids,
)


def _synthetic_markets_and_snaps(
    *,
    n_golfers: int,
    n_sources: int,
    pre_tee_days: int,
    pre_step_hours: int,
    play_days: int,
    play_step_minutes: int,
    full_range: bool,
    now: datetime,
):
    commence = now - timedelta(days=play_days)
    floor_dt = history_fetch_floor(
        now,
        hours=168,
        full_range=full_range,
        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
    )

    markets = []
    snapshots: list[SnapshotReading] = []
    oid_counter = 1
    for s_idx in range(n_sources):
        src = "datagolf" if s_idx == 0 else "kalshi"
        outcomes = []
        for g_idx in range(n_golfers):
            base_prob = round(max(0.002, 0.25 / ((g_idx + 1) ** 0.85)), 4)
            outcomes.append(
                SimpleNamespace(
                    id=oid_counter,
                    external_id=f"{src}_{oid_counter}",
                    name=f"Player {g_idx + 1:03d} Lastname",
                    current_probability=base_prob,
                    current_yes_bid=max(0.001, base_prob - 0.003),
                    current_yes_ask=min(0.999, base_prob + 0.003),
                    opening_probability=None,
                    probability_change_24h=None,
                    is_winner=None,
                    resolution_source=None,
                )
            )
            oid_counter += 1
        markets.append(
            SimpleNamespace(
                id=100 + s_idx,
                name="Synthetic Tournament Winner",
                source=src,
                external_id=f"{src}:pga:synthetic:win" if src == "datagolf" else "KXSYNTH-26",
                outcomes=outcomes,
                commence_time=commence,
                resolution_date=commence + timedelta(days=play_days),
                status="open",
                llm_sport_category="golf",
                market_tier=1,
                market_metadata=None,
                mutually_exclusive=True,
            )
        )

    timestamps: list[tuple[datetime, int]] = []
    total_pre_hours = pre_tee_days * 24
    for h in range(total_pre_hours, 0, -pre_step_hours):
        timestamps.append((commence - timedelta(hours=h), pre_step_hours * 3600))
    total_play_min = play_days * 24 * 60
    for m_off in range(0, total_play_min + 1, play_step_minutes):
        timestamps.append((commence + timedelta(minutes=m_off), play_step_minutes * 60))

    rows_total = len(timestamps) * sum(len(m.outcomes) for m in markets)
    rows_read = 0
    for step_idx, (ts, step_s) in enumerate(timestamps):
        if ts < floor_dt or ts > now:
            continue
        delta = (((step_idx % 5) - 2) * 0.001)
        valid_h = max(2, (step_s // 3600) + 1)
        for m in markets:
            for g_idx, o in enumerate(m.outcomes):
                p = o.current_probability
                if g_idx == 0:
                    p = min(0.99, max(0.001, round(p + delta, 4)))
                snapshots.append(
                    SnapshotReading(
                        outcome_id=o.id,
                        captured_at=ts,
                        valid_until=ts + timedelta(hours=valid_h),
                        probability=p,
                        yes_bid=max(0.001, round(p - 0.003, 4)),
                        yes_ask=min(0.999, round(p + 0.003, 4)),
                    )
                )
                rows_read += 1

    current_entry = golf_route._build_one_tournament("synthetic", markets, {})
    assert current_entry is not None
    detached = [detach_winner_market(m) for m in markets]
    return markets, detached, current_entry, snapshots, commence, rows_total, rows_read


def _time_build(
    *,
    label: str,
    detached,
    current_entry,
    snapshots: Sequence[SnapshotReading],
    commence: datetime,
    full_range: bool,
    is_live: bool,
    now: datetime,
    rows_total: int,
    rows_read: int,
    closed_cache: dict[tuple[int, int], ClosedBucketEntry],
) -> dict:
    stats: dict[str, int] = {}
    evaluator = golf_route.prepare_golf_timeline_evaluator("synthetic", detached)
    t0 = time.perf_counter()
    payload = build_golf_blended_timeline(
        "synthetic",
        detached,
        current_entry,
        snapshots,
        evaluate_bucket=evaluator,
        match_key_fn=golf_route._match_key,
        top=10,
        hours=168,
        full_range=full_range,
        commence_time=commence,
        is_live=is_live,
        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
        closed_bucket_cache=closed_cache,
        build_stats=stats,
        now=now,
    )
    elapsed = time.perf_counter() - t0
    pts = payload["timeline"]
    play_pts = sum(1 for pt in pts if datetime.fromisoformat(pt["timestamp"]) >= commence)
    return {
        "case": label,
        "full_range": full_range,
        "rows_total_in_table": rows_total,
        "rows_read": rows_read,
        "timeline_points": len(pts),
        "pre_tee_points": len(pts) - play_pts,
        "play_points": play_pts,
        "bucket_seconds": payload["bucket_seconds"],
        "evaluated": stats.get("evaluated", 0),
        "reused": stats.get("reused", 0),
        "seconds": round(elapsed, 4),
    }


def run_synthetic() -> list[dict]:
    now = datetime(2031, 6, 15, 16, 0, tzinfo=timezone.utc)
    markets, detached, current_entry, snapshots, commence, rows_total, rows_read = (
        _synthetic_markets_and_snaps(
            n_golfers=156,
            n_sources=2,
            pre_tee_days=10,
            pre_step_hours=1,
            play_days=4,
            play_step_minutes=15,
            full_range=True,
            now=now,
        )
    )
    closed_cache: dict[tuple[int, int], ClosedBucketEntry] = {}
    cold_156 = _time_build(
        label="worst_case_full_build_156_golfers_14d_with_4d_play_15m",
        detached=detached,
        current_entry=current_entry,
        snapshots=snapshots,
        commence=commence,
        full_range=True,
        is_live=True,
        now=now,
        rows_total=rows_total,
        rows_read=rows_read,
        closed_cache=closed_cache,
    )

    # Simulate a live poll 15 minutes later with 1 new tick appended.
    next_ts = now + timedelta(minutes=15)
    new_snaps = list(snapshots)
    for m in markets:
        for g_idx, o in enumerate(m.outcomes):
            p = min(0.99, max(0.001, round(o.current_probability + (0.002 if g_idx == 0 else 0.0), 4)))
            new_snaps.append(
                SnapshotReading(
                    outcome_id=o.id,
                    captured_at=next_ts,
                    valid_until=next_ts + timedelta(hours=2),
                    probability=p,
                    yes_bid=max(0.001, round(p - 0.003, 4)),
                    yes_ask=min(0.999, round(p + 0.003, 4)),
                )
            )
    warm_156 = _time_build(
        label="live_refresh_during_play_156_golfers_4d_15m",
        detached=detached,
        current_entry=current_entry,
        snapshots=new_snaps,
        commence=commence,
        full_range=True,
        is_live=True,
        now=next_ts,
        rows_total=rows_total + len(detached) * 156,
        rows_read=rows_read + len(detached) * 156,
        closed_cache=closed_cache,
    )

    _, det_m, cur_m, snaps_m, comm_m, rows_tot_m, rows_read_m = _synthetic_markets_and_snaps(
        n_golfers=120,
        n_sources=2,
        pre_tee_days=296,
        pre_step_hours=4,
        play_days=4,
        play_step_minutes=15,
        full_range=True,
        now=now,
    )
    major_300d = _time_build(
        label="major_300d_with_4d_play_15m_full_capped_90d",
        detached=det_m,
        current_entry=cur_m,
        snapshots=snaps_m,
        commence=comm_m,
        full_range=True,
        is_live=True,
        now=now,
        rows_total=rows_tot_m,
        rows_read=rows_read_m,
        closed_cache={},
    )
    return [cold_156, warm_156, major_300d]


async def run_live_db() -> list[dict]:
    """Read-only timing against PostgreSQL for 1 live field + 1 multi-month major."""
    from types import SimpleNamespace

    from fastapi import Response
    from sqlalchemy import select, func as sqlfunc

    from app.models import FuturesOddsSnapshot
    from app.services.database import async_session_maker
    from app.utils.golf_blended_timeline import reset_timeline_cache_for_tests

    async def _never_disconnected() -> bool:
        return False

    dummy_request = SimpleNamespace(is_disconnected=_never_disconnected)

    results: list[dict] = []
    async with async_session_maker() as db:
        golf_data = await golf_route.get_golf(db=db)
        tournaments = golf_data.get("tournaments", []) or []
        live_t = next(
            (t for t in tournaments if str(t.get("schedule_status") or "").lower() in ("in-progress", "in_progress", "live")),
            tournaments[0] if tournaments else None,
        )
        major_t = next((t for t in tournaments if t.get("is_major")), tournaments[-1] if tournaments else None)
        picks = []
        if live_t is not None:
            picks.append(("live_full_field", live_t, None))
        if major_t is not None and (live_t is None or major_t.get("slug") != live_t.get("slug")):
            picks.append(("multi_month_major", major_t, "full"))
        elif major_t is not None:
            picks.append(("multi_month_major_range_full", major_t, "full"))

        for label, tourn, rng in picks:
            slug = tourn.get("slug") or golf_route._clean_slug(tourn["name"])
            mids = list(tourn.get("market_ids") or [])
            floor_dt = history_fetch_floor(
                datetime.now(timezone.utc),
                hours=168,
                full_range=(rng == "full"),
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
            )
            row_count = 0
            if mids:
                from app.models import FuturesOutcome

                cnt_stmt = (
                    select(sqlfunc.count(FuturesOddsSnapshot.id))
                    .select_from(FuturesOddsSnapshot)
                    .join(FuturesOutcome, FuturesOutcome.id == FuturesOddsSnapshot.outcome_id)
                    .where(
                        FuturesOutcome.market_id.in_(mids),
                        FuturesOddsSnapshot.probability.isnot(None),
                        sqlfunc.coalesce(
                            FuturesOddsSnapshot.valid_until,
                            FuturesOddsSnapshot.captured_at,
                        ) >= floor_dt,
                    )
                )
                row_count = int((await db.execute(cnt_stmt)).scalar_one() or 0)

            reset_timeline_cache_for_tests()
            resp = Response()
            t0 = time.perf_counter()
            payload = await golf_route.get_golf_tournament_probability_timeline(
                slug=slug,
                request=dummy_request,
                response=resp,
                top=10,
                hours=168,
                history_range=rng,
                db=db,
            )
            elapsed = time.perf_counter() - t0
            results.append({
                "case": label,
                "slug": slug,
                "range": rng or "168h",
                "rows_read": row_count,
                "timeline_points": len(payload.get("timeline") or []),
                "bucket_seconds": payload.get("bucket_seconds"),
                "seconds": round(elapsed, 4),
            })
    return results


BENCH_SCHEMA = "bench_golf_timeline_13426"


async def _assert_no_populated_events_table(conn) -> None:
    """Refuse to run if any non-benchmark `events` table already holds rows."""
    event_tables = await conn.fetch(
        """
        SELECT table_schema
          FROM information_schema.tables
         WHERE table_name = 'events'
           AND table_type = 'BASE TABLE'
           AND table_schema NOT IN ('pg_catalog', 'information_schema', $1)
        """,
        BENCH_SCHEMA,
    )
    for rec in event_tables:
        schema_q = str(rec["table_schema"]).replace('"', '""')
        has_rows = await conn.fetchval(f'SELECT EXISTS (SELECT 1 FROM "{schema_q}"."events")')
        if has_rows:
            raise SystemExit(
                f"--pg-finished refuses to run against a database that already holds rows in "
                f"{rec['table_schema']}.events"
            )


async def run_pg_finished(
    database_url: str,
    *,
    post_decoys: int = 1_000_000,
    pre_decoys: int = 200_000,
) -> dict:
    """Measure finished-tournament queries + end-to-end build on local PostgreSQL.

    Refuses non-local hosts and databases with populated `events` tables, and
    seeds exclusively inside a dedicated schema (never touching `public`).
    """
    import tracemalloc
    from urllib.parse import urlparse

    import asyncpg
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from app.utils.golf_blended_timeline import (
        GOLF_TIMELINE_FINISHED_ANCHOR_COUNT,
        GOLF_TIMELINE_MAX_BUCKETS,
        GOLF_TIMELINE_PLAY_BUCKET_SECONDS,
        GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS,
        resolve_timeline_window_bounds,
    )

    parsed = urlparse(database_url)
    host = (parsed.hostname or "").strip().lower()
    if host not in ("", "localhost", "127.0.0.1", "::1"):
        raise SystemExit(f"--pg-finished refuses non-local database host: {host!r}")

    sa_url = database_url
    if sa_url.startswith("postgresql://"):
        sa_url = "postgresql+asyncpg://" + sa_url[len("postgresql://") :]
    elif sa_url.startswith("postgres://"):
        sa_url = "postgresql+asyncpg://" + sa_url[len("postgres://") :]
    raw_pg_url = sa_url.replace("postgresql+asyncpg://", "postgresql://", 1)

    now = datetime(2031, 6, 21, 16, 0, tzinfo=timezone.utc)
    finish_ts = now - timedelta(days=6)
    commence = finish_ts - timedelta(days=4)

    # Create 3-source 156-golfer tournament (468 outcomes) with 10d hourly pre-tee + ~4d dense play (~800k rows),
    # plus `post_decoys` newer rows and `pre_decoys` pre-cutoff rows in `BENCH_SCHEMA`.
    markets, detached, current_entry, _, _, _, _ = _synthetic_markets_and_snaps(
        n_golfers=156,
        n_sources=3,
        pre_tee_days=1,
        pre_step_hours=24,
        play_days=1,
        play_step_minutes=1440,
        full_range=True,
        now=finish_ts,
    )
    outcome_ids = [o.id for m in detached for o in m.outcomes]
    assert len(outcome_ids) == 468
    seed_outcome_ids: list[int] = []
    seed_bookmakers: list[str] = []
    seed_ranks: list[int] = []
    seed_base_probs: list[float] = []
    for m in detached:
        n_m = len(m.outcomes)
        weights = [1.0 / ((idx + 1) ** 0.85) for idx in range(n_m)]
        total_w = sum(weights)
        for idx, o in enumerate(m.outcomes):
            seed_outcome_ids.append(o.id)
            seed_bookmakers.append(m.source or "datagolf")
            seed_ranks.append(idx)
            seed_base_probs.append(round(weights[idx] / total_w, 6))

    engine = None
    schema_created = False
    try:
        conn = await asyncpg.connect(raw_pg_url)
        try:
            await _assert_no_populated_events_table(conn)
            schema_created = True
            await conn.execute(f"DROP SCHEMA IF EXISTS {BENCH_SCHEMA} CASCADE")
            await conn.execute(f"CREATE SCHEMA {BENCH_SCHEMA}")
            await conn.execute(f"SET search_path TO {BENCH_SCHEMA}")
            await conn.execute(
                """
                CREATE TABLE futures_odds_snapshots (
                    id SERIAL PRIMARY KEY,
                    outcome_id INTEGER NOT NULL,
                    bookmaker VARCHAR(50) NOT NULL,
                    probability NUMERIC(7,6) NOT NULL,
                    american_odds INTEGER NULL,
                    yes_bid NUMERIC(5,4) NULL,
                    yes_ask NUMERIC(5,4) NULL,
                    last_price NUMERIC(5,4) NULL,
                    captured_at TIMESTAMPTZ NULL DEFAULT now(),
                    reading_count INTEGER NOT NULL DEFAULT 1,
                    valid_until TIMESTAMPTZ NULL
                );
                """
            )
            t_seed0 = time.perf_counter()
            # Generate tournament timestamps: 10d hourly (240) + 4d every ~3.9m (1470) = 1710 ticks * 468 = 800,280 rows
            # with realistic 900s probability drift on top-15 golfers so cold buckets evaluate instead of reusing prev_sig,
            # plus non-tournament decoy rows before cutoff and after finish.
            await conn.execute(
                """
                INSERT INTO futures_odds_snapshots
                    (outcome_id, bookmaker, probability, yes_bid, yes_ask, captured_at, reading_count, valid_until)
                SELECT
                    meta.o_id,
                    meta.bk,
                    ROUND(p.prob::numeric, 6),
                    ROUND(GREATEST(0.001, p.prob - 0.005)::numeric, 4),
                    ROUND(LEAST(0.999, p.prob + 0.005)::numeric, 4),
                    ticks.ts,
                    1,
                    ticks.ts + interval '4 hours'
                FROM UNNEST($3::integer[], $4::text[], $5::integer[], $6::double precision[])
                     AS meta(o_id, bk, rank_idx, base_p)
                CROSS JOIN (
                    SELECT gs AS ts
                      FROM generate_series(
                          $1::timestamptz - interval '10 days',
                          $1::timestamptz - interval '1 hour',
                          interval '1 hour'
                      ) AS gs
                    UNION ALL
                    SELECT gs AS ts
                      FROM generate_series(
                          $1::timestamptz,
                          $2::timestamptz,
                          interval '235 seconds'
                      ) AS gs
                ) AS ticks
                CROSS JOIN LATERAL (
                    SELECT LEAST(
                        0.85,
                        GREATEST(
                            0.001,
                            meta.base_p
                            + CASE
                                WHEN meta.rank_idx < 15 THEN
                                    (((CAST(FLOOR(EXTRACT(EPOCH FROM ticks.ts)) AS bigint) / 900 + meta.rank_idx) % 7) - 3)
                                    * 0.002
                                ELSE 0.0
                            END
                        )
                    ) AS prob
                ) AS p;
                """,
                commence,
                finish_ts,
                seed_outcome_ids,
                seed_bookmakers,
                seed_ranks,
                seed_base_probs,
            )
            if post_decoys > 0:
                await conn.execute(
                    """
                    INSERT INTO futures_odds_snapshots
                        (outcome_id, bookmaker, probability, yes_bid, yes_ask, captured_at, reading_count, valid_until)
                    SELECT
                        10000 + (idx % 2000),
                        'kalshi',
                        0.250000,
                        0.2400,
                        0.2600,
                        $1::timestamptz + ((idx::double precision / GREATEST($2, 1)::double precision) * interval '6 days'),
                        1,
                        $1::timestamptz + ((idx::double precision / GREATEST($2, 1)::double precision) * interval '6 days') + interval '2 hours'
                    FROM generate_series(1, $2) AS idx;
                    """,
                    finish_ts + timedelta(minutes=5),
                    int(post_decoys),
                )
            if pre_decoys > 0:
                await conn.execute(
                    """
                    INSERT INTO futures_odds_snapshots
                        (outcome_id, bookmaker, probability, yes_bid, yes_ask, captured_at, reading_count, valid_until)
                    SELECT
                        20000 + (idx % 1000),
                        'polymarket',
                        0.150000,
                        0.1400,
                        0.1600,
                        $1::timestamptz - interval '15 days' + ((idx::double precision / GREATEST($2, 1)::double precision) * interval '4 days'),
                        1,
                        $1::timestamptz - interval '15 days' + ((idx::double precision / GREATEST($2, 1)::double precision) * interval '4 days') + interval '2 hours'
                    FROM generate_series(1, $2) AS idx;
                    """,
                    commence,
                    int(pre_decoys),
                )
            await conn.execute(
                """
                CREATE INDEX idx_fos_outcome_captured ON futures_odds_snapshots (outcome_id, captured_at);
                CREATE INDEX ix_futures_odds_snapshots_captured_at ON futures_odds_snapshots (captured_at);
                CREATE INDEX ix_futures_odds_snapshots_outcome_id ON futures_odds_snapshots (outcome_id);
                CREATE INDEX ix_fos_outcome_bookmaker ON futures_odds_snapshots (outcome_id, bookmaker);
                """
            )
            await conn.execute("VACUUM ANALYZE futures_odds_snapshots")
            seed_s = round(time.perf_counter() - t_seed0, 3)
            total_rows = int(await conn.fetchval("SELECT COUNT(*) FROM futures_odds_snapshots"))
        finally:
            await conn.close()

        engine = create_async_engine(
            sa_url,
            pool_size=2,
            max_overflow=0,
            connect_args={"server_settings": {"search_path": BENCH_SCHEMA}},
        )
        session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async def _never_disconnected() -> bool:
            return False

        golfers_list = list(current_entry.get("_all_golfers") or current_entry.get("golfers") or [])
        drawn_ids, rest_ids = select_drawn_outcome_ids(
            detached,
            golfers_list,
            top=20,
            match_key_fn=golf_route._match_key,
            is_team_side_fn=golf_route.is_team_side_name,
            canonical_team_fn=golf_route.canonical_team_side_name,
            is_prop_outcome_fn=golf_route.is_prop_outcome,
        )

        async with session_factory() as db:
            from sqlalchemy import text

            window_floor = finish_ts - timedelta(days=90)
            cutoff, _ah, play_start, play_boundary, pre_step, unstarted_step = resolve_timeline_window_bounds(
                commence - timedelta(days=10),
                finish_ts,
                hours=168,
                full_range=True,
                commence_time=commence,
                is_live=False,
                max_buckets=GOLF_TIMELINE_MAX_BUCKETS,
                pre_tee_max_buckets=GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS,
            )
            pre_eval_ats, play_eval_ats = plan_probe_eval_times(
                cutoff,
                finish_ts,
                play_start=play_start,
                play_boundary=play_boundary,
                pre_step=pre_step,
                unstarted_step=unstarted_step,
                max_buckets=GOLF_TIMELINE_MAX_BUCKETS,
                first_snap_at=commence - timedelta(days=10),
            )
            all_eval_ats = [*pre_eval_ats, *play_eval_ats]
            anchor_eval_ats_ex = pick_anchor_eval_times(
                all_eval_ats,
                play_start=play_start,
                count=GOLF_TIMELINE_FINISHED_ANCHOR_COUNT,
            )
            min_fresh_floor = cutoff - golf_route.PREGAME_READING_MAX_AGE
            range_start = max(cutoff, play_start) if play_start is not None else cutoff
            explain_specs = [
                ("Q1_latest", golf_route._TIMELINE_LATEST_SQL.text, {"outcome_ids": drawn_ids}),
                (
                    "Q1b_latest_capped",
                    golf_route._TIMELINE_LATEST_CAPPED_SQL.text,
                    {"outcome_ids": outcome_ids, "end_cap": finish_ts},
                ),
                (
                    "Q2_first",
                    golf_route._TIMELINE_FIRST_SQL.text,
                    {"outcome_ids": outcome_ids, "window_floor": window_floor, "read_anchor": finish_ts},
                ),
            ]
            if pre_eval_ats:
                explain_specs.append((
                    "Q3_probe_pre",
                    golf_route._TIMELINE_PROBE_BUCKETS_SQL.text,
                    {
                        "outcome_ids": drawn_ids,
                        "eval_ats": pre_eval_ats[:GOLF_TIMELINE_PROBE_BUCKET_CHUNK],
                        "min_fresh_floor": min_fresh_floor,
                        "max_rows": 350000,
                    },
                ))
            if play_eval_ats and play_start is not None:
                explain_specs.append((
                    "Q3_range_play",
                    golf_route._TIMELINE_RANGE_PLAY_SQL.text,
                    {
                        "outcome_ids": drawn_ids,
                        "range_start": range_start,
                        "range_end": finish_ts,
                        "step_s": float(GOLF_TIMELINE_PLAY_BUCKET_SECONDS),
                        "max_rows": 350000,
                    },
                ))
            if anchor_eval_ats_ex:
                explain_specs.append((
                    "Q4_probe_anchors",
                    golf_route._TIMELINE_PROBE_BUCKETS_SQL.text,
                    {
                        "outcome_ids": outcome_ids,
                        "eval_ats": anchor_eval_ats_ex,
                        "min_fresh_floor": anchor_eval_ats_ex[0] - golf_route.PREGAME_READING_MAX_AGE,
                        "max_rows": 350000,
                    },
                ))
            explains: dict[str, list[str]] = {}
            for name, sql_str, params in explain_specs:
                rows = (await db.execute(text(f"EXPLAIN (ANALYZE, BUFFERS) {sql_str}"), params)).all()
                explains[name] = [r[0] for r in rows]

        async with session_factory() as db:
            stmt_log_oracle: list[tuple[str, int | str, float]] = []
            t0_or = time.perf_counter()
            readings_or, pg_first_or = await golf_route._load_golf_timeline_snapshots_pg(
                db,
                outcome_ids=outcome_ids,
                now=now,
                is_completed=True,
                hours=168,
                full_range=True,
                commence_dt=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                deadline_mono=time.monotonic() + 30.0,
                is_disconnected=_never_disconnected,
                stmt_log=stmt_log_oracle,
            )
            t_sql_oracle = time.perf_counter() - t0_or
            t_py0_or = time.perf_counter()
            evaluator_or = golf_route.prepare_golf_timeline_evaluator("synthetic_finished", detached)
            payload_oracle = build_golf_blended_timeline(
                "synthetic_finished",
                detached,
                current_entry,
                readings_or,
                evaluate_bucket=evaluator_or,
                match_key_fn=golf_route._match_key,
                top=20,
                hours=168,
                full_range=True,
                commence_time=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                closed_bucket_cache=None,
                now=now,
                window_first_snap_at=pg_first_or,
            )
            t_py_oracle = time.perf_counter() - t_py0_or

        async with session_factory() as db:
            stmt_log_drawn: list[tuple[str, int | str, float]] = []
            anchor_eval_ats: list[datetime] = []
            anchor_readings: list[SnapshotReading] = []
            stats: dict[str, int] = {}
            selected_drawn_ids: list[int] = list(drawn_ids)
            precomputed_anchors: list[golf_route._TimelineAnchorSummary] = []

            def _bench_select_finished_drawn(
                a_ats: list[datetime],
                a_rds: list[SnapshotReading],
            ) -> tuple[list[int], list[int]]:
                nonlocal selected_drawn_ids
                peak_probs: dict[str, float] = {}
                golf_route.compute_golf_anchor_summaries(
                    "synthetic_finished",
                    detached,
                    a_ats,
                    [],
                    a_rds,
                    [],
                    max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                    peak_probs_out=peak_probs,
                    peak_floor=commence - timedelta(hours=24),
                )
                ranked = (
                    golf_route._rank_golfers_by_peak(golfers_list, peak_probs)
                    if peak_probs
                    else golfers_list
                )
                sel_d, sel_r = select_drawn_outcome_ids(
                    detached,
                    ranked,
                    top=20,
                    match_key_fn=golf_route._match_key,
                    is_team_side_fn=golf_route.is_team_side_name,
                    canonical_team_fn=golf_route.canonical_team_side_name,
                    is_prop_outcome_fn=golf_route.is_prop_outcome,
                )
                selected_drawn_ids = sel_d or list(drawn_ids)
                d_set = set(selected_drawn_ids)
                precomputed_anchors[:] = golf_route.compute_golf_anchor_summaries(
                    "synthetic_finished",
                    detached,
                    a_ats,
                    [r for r in a_rds if r.outcome_id in d_set],
                    [r for r in a_rds if r.outcome_id not in d_set],
                    selected_drawn_ids,
                    max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                )
                return selected_drawn_ids, sel_r

            t0 = time.perf_counter()
            readings, pg_first_ts = await golf_route._load_golf_timeline_snapshots_pg(
                db,
                outcome_ids=outcome_ids,
                now=now,
                is_completed=True,
                hours=168,
                full_range=True,
                commence_dt=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                deadline_mono=time.monotonic() + 10.0,
                is_disconnected=_never_disconnected,
                stmt_log=stmt_log_drawn,
                anchor_eval_ats_out=anchor_eval_ats,
                anchor_readings_out=anchor_readings,
                end_cap_dt=finish_ts,
                finished_select_drawn_fn=_bench_select_finished_drawn,
            )
            t_sql = time.perf_counter() - t0
            t_py0 = time.perf_counter()
            anchors = precomputed_anchors or golf_route.compute_golf_anchor_summaries(
                "synthetic_finished",
                detached,
                anchor_eval_ats,
                readings,
                anchor_readings,
                selected_drawn_ids,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
            )
            evaluator = golf_route.prepare_golf_timeline_evaluator(
                "synthetic_finished",
                detached,
                anchor_summaries=anchors,
                drawn_outcome_ids=selected_drawn_ids,
            )
            payload = build_golf_blended_timeline(
                "synthetic_finished",
                detached,
                current_entry,
                readings,
                evaluate_bucket=evaluator,
                match_key_fn=golf_route._match_key,
                top=20,
                hours=168,
                full_range=True,
                commence_time=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                closed_bucket_cache=None,
                build_stats=stats,
                now=now,
                window_first_snap_at=pg_first_ts,
                pass_eval_at=True,
                series_end_cap=finish_ts,
                rank_by_peak=True,
            )
            t_py = time.perf_counter() - t_py0

        # Separate memory pass so tracemalloc allocation hooks don't inflate the wall-clock timing
        async with session_factory() as db:
            mem_anchors_at: list[datetime] = []
            mem_anchors_rd: list[SnapshotReading] = []
            tracemalloc.start()
            readings_mem, pg_first_mem = await golf_route._load_golf_timeline_snapshots_pg(
                db,
                outcome_ids=outcome_ids,
                now=now,
                is_completed=True,
                hours=168,
                full_range=True,
                commence_dt=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                deadline_mono=time.monotonic() + 60.0,
                is_disconnected=_never_disconnected,
                drawn_outcome_ids=drawn_ids,
                anchor_rest_outcome_ids=rest_ids,
                anchor_eval_ats_out=mem_anchors_at,
                anchor_readings_out=mem_anchors_rd,
            )
            anchors_mem = golf_route.compute_golf_anchor_summaries(
                "synthetic_finished",
                detached,
                mem_anchors_at,
                readings_mem,
                mem_anchors_rd,
                drawn_ids,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
            )
            evaluator_mem = golf_route.prepare_golf_timeline_evaluator(
                "synthetic_finished",
                detached,
                anchor_summaries=anchors_mem,
                drawn_outcome_ids=drawn_ids,
            )
            build_golf_blended_timeline(
                "synthetic_finished",
                detached,
                current_entry,
                readings_mem,
                evaluate_bucket=evaluator_mem,
                match_key_fn=golf_route._match_key,
                top=20,
                hours=168,
                full_range=True,
                commence_time=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                closed_bucket_cache=None,
                now=now,
                window_first_snap_at=pg_first_mem,
                pass_eval_at=True,
            )
            _, peak_bytes = tracemalloc.get_traced_memory()
            tracemalloc.stop()

        oracle_by_ts = {pt["timestamp"]: pt["outcomes"] for pt in payload_oracle["timeline"]}
        drawn_by_ts = {pt["timestamp"]: pt["outcomes"] for pt in payload["timeline"]}
        max_abs_delta = 0.0
        max_delta_key = ""
        for ts, om_or in oracle_by_ts.items():
            om_dr = drawn_by_ts.get(ts) or {}
            for k in set(om_or) | set(om_dr):
                d = abs(float(om_or.get(k, 0.0)) - float(om_dr.get(k, 0.0)))
                if d > max_abs_delta:
                    max_abs_delta = d
                    max_delta_key = f"{ts}:{k}"

        right_edge_delta = 0.0
        if payload_oracle["timeline"] and payload["timeline"]:
            last_or = payload_oracle["timeline"][-1]["outcomes"]
            last_dr = payload["timeline"][-1]["outcomes"]
            right_edge_delta = max(
                (abs(float(last_or.get(k, 0.0)) - float(last_dr.get(k, 0.0))) for k in set(last_or) | set(last_dr)),
                default=0.0,
            )

        index_scan_ok = {}
        for qname, plan in explains.items():
            plan_text = "\n".join(plan)
            if qname in ("Q1_latest", "Q1b_latest_capped"):
                index_scan_ok[qname] = (
                    "Index Only Scan Backward using idx_fos_outcome_captured" in plan_text
                )
            elif qname == "Q2_first":
                index_scan_ok[qname] = (
                    "Index Only Scan using idx_fos_outcome_captured" in plan_text
                )
            elif qname == "Q3_range_play":
                index_scan_ok[qname] = (
                    "Index Only Scan using idx_fos_outcome_captured" in plan_text
                    and "ix_futures_odds_snapshots_outcome_id" not in plan_text
                )
            else:
                index_scan_ok[qname] = (
                    "Index Only Scan Backward using idx_fos_outcome_captured" in plan_text
                    and "Limit" in plan_text
                )
        no_captured_at_scan = {
            qname: "ix_futures_odds_snapshots_captured_at" not in "\n".join(plan)
            for qname, plan in explains.items()
        }
        no_seq_scan = {
            qname: "Seq Scan" not in "\n".join(plan)
            for qname, plan in explains.items()
        }

        return {
            "case": "pg_finished_156_golfers_3_sources_drawn_20_6d_stale",
            "seed_seconds": seed_s,
            "rows_total_in_table": total_rows,
            "drawn_outcomes": len(selected_drawn_ids),
            "eligible_outcomes": len(outcome_ids),
            "anchor_eval_count": len(anchor_eval_ats),
            "anchor_rows_returned": len(anchor_readings),
            "sql_drawn_rows_returned": len(readings),
            "timeline_points_oracle": len(payload_oracle["timeline"]),
            "timeline_points_drawn": len(payload["timeline"]),
            "bucket_seconds": payload["bucket_seconds"],
            "evaluated_buckets": stats.get("evaluated", 0),
            "reused_buckets": stats.get("reused", 0),
            "oracle_sql_seconds": round(t_sql_oracle, 4),
            "oracle_python_seconds": round(t_py_oracle, 4),
            "oracle_total_seconds": round(t_sql_oracle + t_py_oracle, 4),
            "sql_seconds": round(t_sql, 4),
            "python_seconds": round(t_py, 4),
            "total_seconds": round(t_sql + t_py, 4),
            "max_abs_delta": round(max_abs_delta, 6),
            "max_delta_key": max_delta_key,
            "right_edge_delta": round(right_edge_delta, 6),
            "stmts_drawn": golf_route._format_stmt_log(stmt_log_drawn)[1],
            "stmts_oracle": golf_route._format_stmt_log(stmt_log_oracle)[1],
            "peak_tracemalloc_mb": round(peak_bytes / (1024 * 1024), 2),
            "index_scan_ok": index_scan_ok,
            "no_captured_at_scan": no_captured_at_scan,
            "no_seq_scan": no_seq_scan,
            "explains": explains,
        }
    finally:
        if engine is not None:
            await engine.dispose()
        if schema_created:
            cleanup_conn = await asyncpg.connect(raw_pg_url)
            try:
                await cleanup_conn.execute(f"DROP SCHEMA IF EXISTS {BENCH_SCHEMA} CASCADE")
            finally:
                await cleanup_conn.close()


def main() -> int:
    import os

    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--synthetic", action="store_true")
    mode.add_argument("--live-db", action="store_true")
    mode.add_argument("--pg-finished", action="store_true")
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args()

    if args.synthetic:
        out = run_synthetic()
    elif args.pg_finished:
        db_url = args.database_url or os.environ.get("DATABASE_URL") or ""
        if not db_url:
            raise SystemExit("--pg-finished requires --database-url or local DATABASE_URL")
        out = asyncio.run(run_pg_finished(db_url))
    else:
        out = asyncio.run(run_live_db())
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
