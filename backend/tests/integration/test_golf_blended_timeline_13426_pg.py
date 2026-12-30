"""#13426 — Real-PostgreSQL SQL pushdown, boundary equivalence, index-plan, and benchmark-isolation gates.

Runs against ``SEARCH_TEST_DATABASE_URL`` (CI ``database-integration`` job,
``isolated`` group). Covers:

* Index-bound ``EXPLAIN`` verification (all 5 queries on
  ``idx_fos_outcome_captured`` with zero ``Seq Scan`` or
  ``ix_futures_odds_snapshots_captured_at`` scans).
* Seeded-random equivalence vs raw unbucketed snapshots across multi-source
  fields, non-900s ``commence_time``, pre-tee coarsening (``step_s > 900``),
  carry-in straddling ``carry_in_floor``, ``probability IS NULL`` rows, and
  half-open boundary ticks on ``play_boundary`` and ``play_start``.
* Hard-abort mutants: ``row_budget_exceeded``, ``client_disconnected`` inside
  the loader, expired carry-in refusal, and NULL-probability carry-in refusal.
* Schema isolation & non-empty ``events`` refusal on
  ``bench_golf_blended_timeline_13426.run_pg_finished``.
"""

from __future__ import annotations

import asyncio
import os
import random
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import urlparse, urlunparse

import asyncpg
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.models import Base, FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
from app.routes import golf as golf_route
from app.utils.golf_blended_timeline import (
    GOLF_TIMELINE_DIVISOR_ANCHOR_COUNT,
    GOLF_TIMELINE_FINISHED_ANCHOR_COUNT,
    GOLF_TIMELINE_MAX_BUCKETS,
    GOLF_TIMELINE_PLAY_BUCKET_SECONDS,
    GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS,
    GOLF_TIMELINE_PROBE_BUCKET_CHUNK,
    GolfTimelineAbortedError,
    SnapshotReading,
    build_golf_blended_timeline,
    detach_winner_market,
    plan_probe_eval_times,
    resolve_timeline_window_bounds,
    select_drawn_outcome_ids,
)
from scripts.bench_golf_blended_timeline_13426 import BENCH_SCHEMA, run_pg_finished

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.skipif(
        not DB_URL,
        reason="set SEARCH_TEST_DATABASE_URL to run #13426 real-Postgres golf timeline gates",
    ),
    pytest.mark.asyncio,
]


def _sa_asyncpg_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://") :]
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url[len("postgres://") :]
    return url


def _raw_pg_url(url: str) -> str:
    return _sa_asyncpg_url(url).replace("postgresql+asyncpg://", "postgresql://", 1)


def _outcome(oid: int, name: str, prob: float, *, bid: float | None = None, ask: float | None = None):
    return SimpleNamespace(
        id=oid,
        name=name,
        external_id=f"ext:{oid}",
        current_probability=prob,
        current_yes_bid=bid,
        current_yes_ask=ask,
        opening_probability=None,
        probability_change_24h=None,
        is_winner=None,
        resolution_source=None,
    )


def _market(mid: int, source: str, ext_id: str, outcomes: list, *, name: str = "Masters Winner"):
    return SimpleNamespace(
        id=mid,
        name=name,
        source=source,
        external_id=ext_id,
        commence_time=datetime(2031, 5, 8, 13, 37, 0, tzinfo=timezone.utc),
        resolution_date=datetime(2031, 5, 11, 22, 0, tzinfo=timezone.utc),
        status="closed",
        llm_sport_category="golf",
        market_tier=1,
        market_metadata=None,
        mutually_exclusive=True,
        outcomes=outcomes,
    )


@asynccontextmanager
async def _isolated_pg_schema(*, prob_not_null: bool = True, include_market_tables: bool = False):
    assert DB_URL
    sa_url = _sa_asyncpg_url(DB_URL)
    raw_url = _raw_pg_url(DB_URL)
    schema = f"golf_tl_13426_{uuid.uuid4().hex[:12]}"
    prob_col = "NUMERIC(7,6) NOT NULL" if prob_not_null else "NUMERIC(7,6) NULL"

    conn = await asyncpg.connect(raw_url)
    try:
        await conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        await conn.execute(f"CREATE SCHEMA {schema}")
        if not include_market_tables:
            await conn.execute(f"SET search_path TO {schema}")
            await conn.execute(
                f"""
                CREATE TABLE futures_odds_snapshots (
                    id SERIAL PRIMARY KEY,
                    outcome_id INTEGER NOT NULL,
                    bookmaker VARCHAR(50) NOT NULL,
                    probability {prob_col},
                    american_odds INTEGER NULL,
                    yes_bid NUMERIC(5,4) NULL,
                    yes_ask NUMERIC(5,4) NULL,
                    last_price NUMERIC(5,4) NULL,
                    captured_at TIMESTAMPTZ NULL DEFAULT now(),
                    reading_count INTEGER NOT NULL DEFAULT 1,
                    valid_until TIMESTAMPTZ NULL
                )
                """
            )
            await conn.execute(
                "CREATE INDEX idx_fos_outcome_captured ON futures_odds_snapshots (outcome_id, captured_at)"
            )
            await conn.execute(
                "CREATE INDEX ix_futures_odds_snapshots_captured_at ON futures_odds_snapshots (captured_at)"
            )
    finally:
        await conn.close()

    engine = create_async_engine(
        sa_url,
        pool_size=1,
        max_overflow=0,
        connect_args={"server_settings": {"search_path": schema}},
    )
    if include_market_tables:
        needed_tables = [
            Base.metadata.tables[t]
            for t in (
                "sports",
                "venues",
                "events",
                "teams",
                "futures_markets",
                "futures_outcomes",
                "futures_odds_snapshots",
            )
        ]
        async with engine.begin() as sa_conn:
            await sa_conn.run_sync(
                lambda sync_conn: Base.metadata.create_all(sync_conn, tables=needed_tables)
            )
            await sa_conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_fos_outcome_captured "
                    "ON futures_odds_snapshots (outcome_id, captured_at)"
                )
            )
            await sa_conn.execute(
                text(
                    "ALTER TABLE futures_odds_snapshots "
                    "ALTER COLUMN captured_at DROP NOT NULL"
                )
            )
            if not prob_not_null:
                await sa_conn.execute(
                    text(
                        "ALTER TABLE futures_odds_snapshots "
                        "ALTER COLUMN probability DROP NOT NULL"
                    )
                )
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    try:
        yield session_factory
    finally:
        await engine.dispose()
        drop_conn = await asyncpg.connect(raw_url)
        try:
            await drop_conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        finally:
            await drop_conn.close()


async def _vacuum_analyze_current_schema(db: AsyncSession) -> None:
    """``VACUUM ANALYZE futures_odds_snapshots`` outside any SA transaction, until it takes.

    VACUUM marks a page all-visible only when no session in this database holds a
    snapshot older than its rows. An autoanalyze of another case's table is such a
    session: the VACUUM then succeeds with no page marked, an index-only scan is
    costed as a heap visit per row, and the planner rightly picks the other index
    (#15545). So the precondition is checked, and vacuumed again until it holds.
    """
    assert DB_URL
    schema_name = (await db.execute(text("SELECT current_schema()"))).scalar_one()
    await db.commit()
    v_conn = await asyncpg.connect(_raw_pg_url(DB_URL))
    try:
        schema_q = str(schema_name).replace('"', '""')
        await v_conn.execute(f'SET search_path TO "{schema_q}"')
        give_up = time.monotonic() + 60.0
        while True:
            await v_conn.execute("VACUUM ANALYZE futures_odds_snapshots")
            pages, visible = await v_conn.fetchrow(
                "SELECT relpages, relallvisible FROM pg_class "
                "WHERE oid = 'futures_odds_snapshots'::regclass"
            )
            if visible >= pages:
                return
            holders = await v_conn.fetch(
                "SELECT pid, backend_type, state, left(query, 80) AS query FROM pg_stat_activity "
                "WHERE backend_xmin IS NOT NULL AND pid <> pg_backend_pid()"
            )
            assert time.monotonic() < give_up, (
                f"{visible} of {pages} pages all-visible after 60 s; "
                f"held back by {[dict(h) for h in holders]}"
            )
            await asyncio.sleep(0.1)
    finally:
        await v_conn.close()


async def _seed_rows(
    db: AsyncSession,
    rows: list[tuple[int, str, float | None, float | None, float | None, datetime | None, datetime | None]],
) -> None:
    if not rows:
        return
    await db.execute(text("SET LOCAL synchronous_commit = on"))
    await db.execute(
        text(
            """
            INSERT INTO futures_odds_snapshots
                (outcome_id, bookmaker, probability, yes_bid, yes_ask, captured_at, reading_count, valid_until)
            VALUES
                (:outcome_id, :bookmaker, :probability, :yes_bid, :yes_ask, :captured_at, :reading_count, :valid_until)
            """
        ),
        [
            {
                "outcome_id": r[0],
                "bookmaker": r[1],
                "probability": r[2],
                "yes_bid": r[3],
                "yes_ask": r[4],
                "captured_at": r[5],
                "reading_count": 1,
                "valid_until": r[6],
            }
            for r in rows
        ],
    )


async def test_pg_seeded_random_equivalence_boundaries_and_index_plans():
    """Random dense ticks + boundary timestamps + NULL/carry-in straddle match raw path bit-for-bit."""
    rng = random.Random(13426)
    names = [
        ("Scottie Scheffler", 0.36),
        ("Rory McIlroy", 0.24),
        ("Xander Schauffele", 0.18),
        ("Ludvig Aberg", 0.12),
        ("Bryson DeChambeau", 0.10),
    ]
    dg_outs = [_outcome(201 + i, nm, p) for i, (nm, p) in enumerate(names)]
    kal_outs = [
        _outcome(206 + i, nm, p, bid=round(max(0.01, p - 0.01), 4), ask=round(min(0.99, p + 0.01), 4))
        for i, (nm, p) in enumerate(names)
    ]
    m_dg = _market(3101, "datagolf", "datagolf:pga:masters:win", dg_outs)
    m_kal = _market(3102, "kalshi", "KXMASTERS-26", kal_outs)
    markets = [m_dg, m_kal]
    current_entry = golf_route._build_one_tournament("masters", markets, {})
    assert current_entry is not None
    evaluator = golf_route.prepare_golf_timeline_evaluator("masters", markets)

    # Non-900s commence_time: 13:37:00Z -> play_boundary = 13:30:00Z
    commence = datetime(2031, 5, 8, 13, 37, 0, tzinfo=timezone.utc)
    play_boundary = datetime(2031, 5, 8, 13, 30, 0, tzinfo=timezone.utc)
    finish = commence + timedelta(hours=30)
    now = finish + timedelta(days=20)
    hours = 96
    cutoff = finish - timedelta(hours=hours)
    carry_in_floor = cutoff - golf_route.PREGAME_READING_MAX_AGE

    seed_tuples: list[tuple[int, str, float | None, float | None, float | None, datetime | None, datetime | None]] = []
    raw_readings: list[SnapshotReading] = []

    def _add(oid: int, bk: str, ts: datetime, prob: float | None, valid_until: datetime | None) -> None:
        bid = round(max(0.01, prob - 0.01), 4) if (bk == "kalshi" and prob is not None) else None
        ask = round(min(0.99, prob + 0.01), 4) if (bk == "kalshi" and prob is not None) else None
        seed_tuples.append((oid, bk, prob, bid, ask, ts, valid_until))
        if prob is not None:
            raw_readings.append(SnapshotReading(oid, ts, valid_until, prob, bid, ask))

    all_outs = [(o, "datagolf") for o in dg_outs] + [(o, "kalshi") for o in kal_outs]
    base_probs = [p for _, p in names] * 2

    # Valid carry-in straddling carry_in_floor for outcome 0 + production-shape
    # nullable captured_at decoy row; expired carry-in before carry_in_floor for outcome 1.
    _add(
        all_outs[0][0].id,
        "datagolf",
        cutoff - timedelta(hours=52),
        0.37,
        carry_in_floor + timedelta(minutes=3),
    )
    seed_tuples.append(
        (all_outs[0][0].id, "datagolf", 0.50, None, None, None, cutoff + timedelta(hours=4))
    )
    _add(
        all_outs[1][0].id,
        "datagolf",
        cutoff - timedelta(hours=60),
        0.22,
        carry_in_floor - timedelta(minutes=3),
    )

    # Pre-tee random irregular readings across 10 days (keep outcome 1 empty before cutoff+6h except its expired carry-in)
    for idx, (out, bk) in enumerate(all_outs):
        t = commence - timedelta(days=10) + timedelta(minutes=rng.randint(1, 25))
        while t < commence - timedelta(minutes=20):
            if idx == 0 and cutoff <= t < cutoff + timedelta(hours=5):
                t += timedelta(minutes=rng.randint(15, 40))
                continue
            if idx == 1 and t < cutoff + timedelta(hours=6):
                t += timedelta(minutes=rng.randint(15, 40))
                continue
            p = round(min(0.85, max(0.02, base_probs[idx] + rng.uniform(-0.025, 0.025))), 4)
            _add(out.id, bk, t, p, t + timedelta(hours=4))
            t += timedelta(minutes=rng.randint(15, 45))

    # Exact boundary hits on cutoff, play_boundary (13:30), play_start (13:37), and finish
    boundary_stamps = [
        cutoff - timedelta(seconds=1),
        cutoff,
        play_boundary - timedelta(minutes=5),
        play_boundary,
        play_boundary + timedelta(minutes=2),
        commence - timedelta(seconds=1),
        commence,
    ]
    for ts in boundary_stamps:
        for idx, (out, bk) in enumerate(all_outs):
            if idx == 0 and ts == cutoff:
                continue
            if idx == 1 and ts < cutoff + timedelta(hours=6):
                continue
            p = round(min(0.85, max(0.02, base_probs[idx] + rng.uniform(-0.02, 0.02))), 4)
            _add(out.id, bk, ts, p, ts + timedelta(hours=3))

    # Random dense 1-5m play readings up to exact finish timestamp
    for idx, (out, bk) in enumerate(all_outs):
        t = commence + timedelta(minutes=rng.randint(1, 4))
        while t < finish:
            p = round(min(0.85, max(0.02, base_probs[idx] + rng.uniform(-0.03, 0.03))), 4)
            _add(out.id, bk, t, p, t + timedelta(hours=2))
            t += timedelta(minutes=rng.randint(1, 5))
        _add(out.id, bk, finish, base_probs[idx], finish + timedelta(hours=2))
        # Production nullable captured_at decoy must not poison LATEST DESC order or enter timeline
        seed_tuples.append((out.id, bk, base_probs[idx], None, None, None, finish + timedelta(hours=2)))

    pre_decoy_base = commence - timedelta(days=15)
    post_decoy_base = finish + timedelta(minutes=10)
    decoy_rows: list[tuple[int, str, float | None, float | None, float | None, datetime | None, datetime | None]] = [
        (
            99999,
            "kalshi",
            0.25,
            None,
            None,
            pre_decoy_base - timedelta(seconds=10 * gs),
            pre_decoy_base - timedelta(seconds=10 * gs) + timedelta(hours=2),
        )
        for gs in range(1, 10001)
    ] + [
        (
            88888,
            "kalshi",
            0.25,
            None,
            None,
            post_decoy_base + timedelta(seconds=10 * gs),
            post_decoy_base + timedelta(seconds=10 * gs) + timedelta(hours=2),
        )
        for gs in range(1, 10001)
    ]

    async with _isolated_pg_schema(prob_not_null=True) as session_factory:
        async with session_factory() as db:
            await _seed_rows(db, seed_tuples + decoy_rows)
            await db.commit()

        async with session_factory() as db:
            await _vacuum_analyze_current_schema(db)
            outcome_ids = [o.id for o, _ in all_outs]
            window_floor = finish - timedelta(hours=hours)
            first_in_win = min(
                s.captured_at for s in raw_readings if window_floor <= s.captured_at <= finish
            )
            calc_cutoff, _ah, play_start, calc_play_boundary, pre_step, unstarted_step = (
                resolve_timeline_window_bounds(
                    first_in_win,
                    finish,
                    hours=hours,
                    full_range=False,
                    commence_time=commence,
                    is_live=False,
                    max_buckets=GOLF_TIMELINE_MAX_BUCKETS,
                    pre_tee_max_buckets=GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS,
                )
            )
            assert calc_play_boundary == play_boundary
            assert play_start == commence
            assert pre_step > 900

            pre_eval_ats, play_eval_ats = plan_probe_eval_times(
                calc_cutoff,
                finish,
                play_start=play_start,
                play_boundary=calc_play_boundary,
                pre_step=pre_step,
                unstarted_step=unstarted_step,
                max_buckets=GOLF_TIMELINE_MAX_BUCKETS,
                first_snap_at=first_in_win,
            )
            min_fresh_floor = calc_cutoff - golf_route.PREGAME_READING_MAX_AGE
            explain_queries = [
                ("Q1_latest", golf_route._TIMELINE_LATEST_SQL.text, {"outcome_ids": outcome_ids}),
                (
                    "Q1b_latest_capped",
                    golf_route._TIMELINE_LATEST_CAPPED_SQL.text,
                    {"outcome_ids": outcome_ids, "end_cap": finish},
                ),
                (
                    "Q2_first",
                    golf_route._TIMELINE_FIRST_SQL.text,
                    {"outcome_ids": outcome_ids, "window_floor": window_floor, "read_anchor": finish},
                ),
                (
                    "Q3_probe_pre",
                    golf_route._TIMELINE_PROBE_BUCKETS_SQL.text,
                    {
                        "outcome_ids": outcome_ids,
                        "eval_ats": pre_eval_ats[:GOLF_TIMELINE_PROBE_BUCKET_CHUNK],
                        "min_fresh_floor": min_fresh_floor,
                        "max_rows": 100000,
                    },
                ),
                (
                    "Q3_range_play",
                    golf_route._TIMELINE_RANGE_PLAY_SQL.text,
                    {
                        "outcome_ids": outcome_ids,
                        "range_start": max(calc_cutoff, play_start),
                        "range_end": finish,
                        "step_s": float(GOLF_TIMELINE_PLAY_BUCKET_SECONDS),
                        "max_rows": 100000,
                    },
                ),
            ]
            for qname, sql_str, params in explain_queries:
                plan_lines = [
                    r[0]
                    for r in (await db.execute(text(f"EXPLAIN (ANALYZE, BUFFERS) {sql_str}"), params)).all()
                ]
                plan_text = "\n".join(plan_lines)
                assert "idx_fos_outcome_captured" in plan_text, plan_text
                if qname in ("Q1_latest", "Q1b_latest_capped"):
                    assert "Seq Scan" not in plan_text, plan_text
                    assert "Index Only Scan Backward using idx_fos_outcome_captured" in plan_text, plan_text
                    assert "ix_futures_odds_snapshots_captured_at" not in plan_text, plan_text
                elif qname == "Q2_first":
                    assert "Seq Scan" not in plan_text, plan_text
                    assert "Index Only Scan using idx_fos_outcome_captured" in plan_text, plan_text
                    assert "ix_futures_odds_snapshots_captured_at" not in plan_text, plan_text
                elif qname == "Q3_range_play":
                    assert "Seq Scan" not in plan_text, plan_text
                    picked_plan_text = plan_text.split("\n  ->  Sort", 1)[0].split("\n  ->  Nested Loop", 1)[0]
                    assert "Index Only Scan using idx_fos_outcome_captured" in picked_plan_text, plan_text
                    assert "Heap Fetches: 0" in picked_plan_text, plan_text
                    assert "ix_futures_odds_snapshots_captured_at" not in picked_plan_text, plan_text
                    assert "ix_futures_odds_snapshots_outcome_id" not in picked_plan_text, plan_text
                else:
                    probed_plan_text = plan_text.split("\n  ->  Sort", 1)[0].split("\n  ->  Nested Loop", 1)[0]
                    assert "Index Only Scan Backward using idx_fos_outcome_captured" in probed_plan_text, plan_text
                    assert "Heap Fetches: 0" in probed_plan_text, plan_text
                    assert "Seq Scan" not in probed_plan_text, plan_text
                    assert "ix_futures_odds_snapshots_captured_at" not in probed_plan_text, plan_text

            async def _never_disconnected() -> bool:
                return False

            pg_readings, pg_first = await golf_route._load_golf_timeline_snapshots_pg(
                db,
                outcome_ids=outcome_ids,
                now=now,
                is_completed=True,
                hours=hours,
                full_range=False,
                commence_dt=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                deadline_mono=time.monotonic() + 10.0,
                is_disconnected=_never_disconnected,
            )

        assert pg_readings
        assert all(r.probability is not None for r in pg_readings)
        assert {r.outcome_id for r in pg_readings} <= set(outcome_ids)
        assert all(r.captured_at <= finish for r in pg_readings)
        assert any(r.outcome_id == all_outs[0][0].id and r.captured_at < cutoff for r in pg_readings)
        assert not any(r.outcome_id == all_outs[1][0].id and r.captured_at < cutoff for r in pg_readings)
        assert len(pg_readings) < len(raw_readings)

        raw_res = build_golf_blended_timeline(
            "masters",
            markets,
            current_entry,
            raw_readings,
            evaluate_bucket=evaluator,
            match_key_fn=golf_route._match_key,
            top=10,
            hours=hours,
            full_range=False,
            commence_time=commence,
            is_live=False,
            max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
            now=finish,
        )
        pg_res = build_golf_blended_timeline(
            "masters",
            markets,
            current_entry,
            pg_readings,
            evaluate_bucket=evaluator,
            match_key_fn=golf_route._match_key,
            top=10,
            hours=hours,
            full_range=False,
            commence_time=commence,
            is_live=False,
            max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
            now=now,
            window_first_snap_at=pg_first,
        )
        assert pg_res["timeline"] == raw_res["timeline"]
        assert pg_res["bucket_seconds"] == raw_res["bucket_seconds"]
        assert pg_res["actual_hours"] == raw_res["actual_hours"]
        assert pg_res["coverage_hours"] == raw_res["coverage_hours"]
        assert pg_res["observation_times"] == raw_res["observation_times"]


async def test_pg_loader_aborts_on_row_budget_exceeded(monkeypatch):
    """Row cap refuses truncated results by raising GolfTimelineAbortedError('row_budget_exceeded')."""
    commence = datetime(2031, 5, 8, 12, 0, tzinfo=timezone.utc)
    finish = commence + timedelta(hours=3)
    now = finish + timedelta(hours=1)
    oids = [301, 302, 303, 304]
    rows = []
    for i in range(12):
        ts = commence + timedelta(minutes=15 * i)
        for oid in oids:
            rows.append((oid, "datagolf", 0.25, None, None, ts, ts + timedelta(hours=2)))

    monkeypatch.setattr(golf_route, "GOLF_TIMELINE_MAX_SQL_ROWS", 12)
    async with _isolated_pg_schema() as session_factory:
        async with session_factory() as db:
            await _seed_rows(db, rows)
            await db.commit()

        async with session_factory() as db:
            async def _never_disconnected() -> bool:
                return False

            with pytest.raises(GolfTimelineAbortedError) as exc_info:
                await golf_route._load_golf_timeline_snapshots_pg(
                    db,
                    outcome_ids=oids,
                    now=now,
                    is_completed=True,
                    hours=24,
                    full_range=False,
                    commence_dt=commence,
                    is_live=False,
                    max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                    deadline_mono=time.monotonic() + 10.0,
                    is_disconnected=_never_disconnected,
                )
            assert exc_info.value.reason == "row_budget_exceeded"


async def test_pg_carry_in_refuses_expired_and_null_probability_rows():
    """Carry-in drops expired rows and NULL captured_at decoys, and outer filter never emits NULL probability."""
    commence = datetime(2031, 5, 8, 12, 0, tzinfo=timezone.utc)
    finish = commence + timedelta(hours=4)
    cutoff = finish - timedelta(hours=24)
    carry_in_floor = cutoff - golf_route.PREGAME_READING_MAX_AGE

    prod_rows: list[tuple[int, str, float | None, float | None, float | None, datetime | None, datetime | None]] = [
        # Outcome 401: valid carry-in straddling carry_in_floor + NULL captured_at decoy + in-window row
        (401, "datagolf", 0.51, None, None, cutoff - timedelta(hours=50), carry_in_floor + timedelta(minutes=5)),
        (401, "datagolf", 0.99, None, None, None, cutoff + timedelta(hours=1)),
        (401, "datagolf", 0.55, None, None, finish, finish + timedelta(hours=1)),
        # Outcome 402: expired carry-in + later in-window row
        (402, "datagolf", 0.31, None, None, cutoff - timedelta(hours=60), carry_in_floor - timedelta(minutes=5)),
        (402, "datagolf", 0.30, None, None, finish, finish + timedelta(hours=1)),
        # Outcome 403: normal in-window rows
        (403, "datagolf", 0.18, None, None, cutoff + timedelta(hours=2), finish + timedelta(hours=1)),
        (403, "datagolf", 0.15, None, None, finish, finish + timedelta(hours=1)),
    ]

    async with _isolated_pg_schema(prob_not_null=True) as session_factory:
        async with session_factory() as db:
            await _seed_rows(db, prod_rows)
            await db.commit()

        async with session_factory() as db:
            async def _never_disconnected() -> bool:
                return False

            readings, _ = await golf_route._load_golf_timeline_snapshots_pg(
                db,
                outcome_ids=[401, 402, 403],
                now=finish + timedelta(hours=1),
                is_completed=True,
                hours=24,
                full_range=False,
                commence_dt=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                deadline_mono=time.monotonic() + 10.0,
                is_disconnected=_never_disconnected,
            )

    assert all(r.probability is not None for r in readings)
    pre_401 = [r for r in readings if r.outcome_id == 401 and r.captured_at < cutoff]
    pre_402 = [r for r in readings if r.outcome_id == 402 and r.captured_at < cutoff]
    assert len(pre_401) == 1
    assert pre_401[0].probability == pytest.approx(0.51, abs=1e-6)
    assert pre_402 == []

    # Verify outer deduped heap fetch refuses NULL-probability rows even if DDL permits NULLs.
    nullable_rows: list[tuple[int, str, float | None, float | None, float | None, datetime | None, datetime | None]] = [
        (404, "datagolf", None, None, None, cutoff - timedelta(hours=1), cutoff + timedelta(hours=1)),
        (404, "datagolf", 0.44, None, None, finish, finish + timedelta(hours=1)),
    ]
    async with _isolated_pg_schema(prob_not_null=False) as session_factory:
        async with session_factory() as db:
            await _seed_rows(db, nullable_rows)
            await db.commit()

        async with session_factory() as db:
            async def _never_disconnected_2() -> bool:
                return False

            readings_null, _ = await golf_route._load_golf_timeline_snapshots_pg(
                db,
                outcome_ids=[404],
                now=finish + timedelta(hours=1),
                is_completed=True,
                hours=24,
                full_range=False,
                commence_dt=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                deadline_mono=time.monotonic() + 10.0,
                is_disconnected=_never_disconnected_2,
            )
    assert [r.probability for r in readings_null] == [pytest.approx(0.44, abs=1e-6)]


async def test_pg_window_boundaries_are_half_open_on_pre_tee_and_tee():
    """Pre-tee and [play_boundary, play_start) SQL windows exclude exact end timestamps (`<` vs `<=`)."""
    dg_outs = [
        _outcome(501, "Scottie Scheffler", 0.65),
        _outcome(502, "Rory McIlroy", 0.20),
        _outcome(503, "Xander Schauffele", 0.15),
    ]
    m_dg = _market(3201, "datagolf", "datagolf:pga:masters:win", dg_outs)
    current_entry = golf_route._build_one_tournament("masters", [m_dg], {})
    assert current_entry is not None
    evaluator = golf_route.prepare_golf_timeline_evaluator("masters", [m_dg])

    # commence at 13:37:00Z -> play_boundary = 13:30:00Z.
    # 10 days pre-tee sets pre_step = 7200s, putting 13:20 and 13:30 inside the same 7200s epoch bucket,
    # and 13:35 and 13:37 inside the same 900s epoch bucket.
    commence = datetime(2031, 4, 10, 13, 37, 0, tzinfo=timezone.utc)
    play_boundary = datetime(2031, 4, 10, 13, 30, 0, tzinfo=timezone.utc)
    finish = commence + timedelta(minutes=25)
    now = finish + timedelta(days=2)

    rows: list[tuple[int, str, float | None, float | None, float | None, datetime, datetime | None]] = []
    raw_readings: list[SnapshotReading] = []

    def _add(oid: int, ts: datetime, p: float) -> None:
        val = ts + timedelta(hours=4)
        rows.append((oid, "datagolf", p, None, None, ts, val))
        raw_readings.append(SnapshotReading(oid, ts, val, p, None, None))

    t = commence - timedelta(days=10)
    idx = 0
    while t < datetime(2031, 4, 10, 12, 0, 0, tzinfo=timezone.utc):
        shift = 0.01 * (idx % 4)
        _add(501, t, 0.45 + shift)
        _add(502, t, 0.35 - shift / 2.0)
        _add(503, t, 0.20 - shift / 2.0)
        t += timedelta(hours=2)
        idx += 1

    # Critical half-open boundary ticks inside [12:00, 14:00):
    # - t_1320 < play_boundary (Window 1: [cutoff, 13:30), 7200s bucket [12:00, 14:00))
    # - t_1330 == play_boundary, < play_start (Window 2: [13:30, 13:37), 900s bucket [13:30, 13:45))
    # - t_1337 == play_start (Window 3: [13:37, finish], 900s bucket [13:30, 13:45))
    t_1320 = play_boundary - timedelta(minutes=10)
    t_1330 = play_boundary
    t_1337 = commence
    for ts, p1, p2, p3 in (
        (t_1320, 0.30, 0.45, 0.25),
        (t_1330, 0.55, 0.25, 0.20),
        (t_1337, 0.65, 0.20, 0.15),
        (finish, 0.66, 0.19, 0.15),
    ):
        _add(501, ts, p1)
        _add(502, ts, p2)
        _add(503, ts, p3)

    async with _isolated_pg_schema() as session_factory:
        async with session_factory() as db:
            await _seed_rows(db, rows)
            await db.commit()

        async with session_factory() as db:
            async def _never_disconnected() -> bool:
                return False

            pg_readings, pg_first = await golf_route._load_golf_timeline_snapshots_pg(
                db,
                outcome_ids=[501, 502, 503],
                now=now,
                is_completed=True,
                hours=168,
                full_range=True,
                commence_dt=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                deadline_mono=time.monotonic() + 10.0,
                is_disconnected=_never_disconnected,
            )

    pairs_501 = [(r.captured_at, r.probability) for r in pg_readings if r.outcome_id == 501]
    stamps_501 = [ts for ts, _ in pairs_501]
    assert len(stamps_501) == len(set(stamps_501))  # Zero cross-window duplicate timestamps
    assert t_1320 in stamps_501
    assert t_1330 in stamps_501
    assert t_1337 in stamps_501

    raw_res = build_golf_blended_timeline(
        "masters",
        [m_dg],
        current_entry,
        raw_readings,
        evaluate_bucket=evaluator,
        match_key_fn=golf_route._match_key,
        top=10,
        hours=168,
        full_range=True,
        commence_time=commence,
        is_live=False,
        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
        now=finish,
    )
    pg_res = build_golf_blended_timeline(
        "masters",
        [m_dg],
        current_entry,
        pg_readings,
        evaluate_bucket=evaluator,
        match_key_fn=golf_route._match_key,
        top=10,
        hours=168,
        full_range=True,
        commence_time=commence,
        is_live=False,
        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
        now=now,
        window_first_snap_at=pg_first,
    )
    assert pg_res["timeline"] == raw_res["timeline"]


async def test_pg_loader_respects_disconnect_and_coarse_pre_tee_step():
    """Loader aborts promptly on client disconnect and uses coarser pre_step (>900s) pre-tee."""
    commence = datetime(2031, 5, 8, 12, 0, tzinfo=timezone.utc)
    finish = commence + timedelta(hours=4)
    oids = [601, 602, 603]
    rows = []
    # 12 days at 15m pre-tee (~1,152 raw rows per outcome -> 3,456 raw pre-tee rows)
    t = commence - timedelta(days=12)
    while t <= finish:
        for oid in oids:
            rows.append((oid, "datagolf", 0.33, None, None, t, t + timedelta(hours=2)))
        t += timedelta(minutes=15)

    async with _isolated_pg_schema() as session_factory:
        async with session_factory() as db:
            await _seed_rows(db, rows)
            await db.commit()

        # 1. Disconnect guard inside loader stops before completing SQL reads
        async with session_factory() as db:
            checks = {"n": 0}

            async def _disconnect_on_second() -> bool:
                checks["n"] += 1
                return checks["n"] >= 2

            with pytest.raises(GolfTimelineAbortedError) as exc_disc:
                await golf_route._load_golf_timeline_snapshots_pg(
                    db,
                    outcome_ids=oids,
                    now=finish + timedelta(days=1),
                    is_completed=True,
                    hours=168,
                    full_range=True,
                    commence_dt=commence,
                    is_live=False,
                    max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                    deadline_mono=time.monotonic() + 10.0,
                    is_disconnected=_disconnect_on_second,
                )
            assert exc_disc.value.reason == "client_disconnected"

        # 2. Pre-tee rows returned are coarsened to <=120 buckets per outcome (not 900s raw)
        async with session_factory() as db:
            async def _never_disconnected() -> bool:
                return False

            readings, _ = await golf_route._load_golf_timeline_snapshots_pg(
                db,
                outcome_ids=oids,
                now=finish + timedelta(days=1),
                is_completed=True,
                hours=168,
                full_range=True,
                commence_dt=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                deadline_mono=time.monotonic() + 10.0,
                is_disconnected=_never_disconnected,
            )
    pre_tee_returned = [r for r in readings if r.captured_at < commence]
    # Hardcoding step_s=900 would return ~3,456 rows; coarsened pre_step (~10800s) returns ~288 rows.
    assert len(pre_tee_returned) <= len(oids) * (GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS + 4)


async def test_pg_finished_benchmark_isolates_schema_and_refuses_non_empty_events():
    """Benchmark refuses databases with rows in `events` and never touches `public.futures_odds_snapshots`."""
    assert DB_URL
    parsed = urlparse(_raw_pg_url(DB_URL))
    admin_url = urlunparse(parsed._replace(path="/postgres"))
    guard_db = f"bl_golf_bench_guard_{uuid.uuid4().hex[:8]}"
    guard_url = urlunparse(parsed._replace(path=f"/{guard_db}"))

    admin_conn = await asyncpg.connect(admin_url)
    try:
        await admin_conn.execute(f'DROP DATABASE IF EXISTS "{guard_db}"')
        await admin_conn.execute(f'CREATE DATABASE "{guard_db}"')
    finally:
        await admin_conn.close()

    try:
        conn = await asyncpg.connect(guard_url)
        try:
            await conn.execute(
                """
                CREATE TABLE public.events (id INTEGER PRIMARY KEY);
                CREATE TABLE public.futures_odds_snapshots (
                    id SERIAL PRIMARY KEY,
                    outcome_id INTEGER NOT NULL,
                    bookmaker VARCHAR(50) NOT NULL,
                    probability NUMERIC(7,6) NOT NULL,
                    captured_at TIMESTAMPTZ NOT NULL,
                    reading_count INTEGER NOT NULL DEFAULT 1
                );
                """
            )
            await conn.copy_records_to_table(
                "events", records=[(1,)], columns=["id"], schema_name="public"
            )
            await conn.copy_records_to_table(
                "futures_odds_snapshots",
                records=[(777, "datagolf", 0.42, datetime.now(timezone.utc), 1)],
                columns=["outcome_id", "bookmaker", "probability", "captured_at", "reading_count"],
                schema_name="public",
            )
        finally:
            await conn.close()

        # 1. Refuses non-empty events before creating or dropping anything
        with pytest.raises(SystemExit):
            await run_pg_finished(guard_url, post_decoys=20, pre_decoys=20)

        # 2. Emptying events allows benchmark inside BENCH_SCHEMA while public sentinel stays untouched
        conn = await asyncpg.connect(guard_url)
        try:
            await conn.execute("DELETE FROM public.events")
        finally:
            await conn.close()

        result = await run_pg_finished(guard_url, post_decoys=20, pre_decoys=20)
        assert result["total_seconds"] < 10.0
        assert result["evaluated_buckets"] > 0

        conn = await asyncpg.connect(guard_url)
        try:
            sentinel = await conn.fetch(
                "SELECT outcome_id, probability FROM public.futures_odds_snapshots"
            )
            assert len(sentinel) == 1
            assert sentinel[0]["outcome_id"] == 777
            assert float(sentinel[0]["probability"]) == pytest.approx(0.42, abs=1e-6)
            bench_exists = await conn.fetchval(
                "SELECT schema_name FROM information_schema.schemata WHERE schema_name = $1",
                BENCH_SCHEMA,
            )
            assert bench_exists is None
        finally:
            await conn.close()
    finally:
        admin_conn = await asyncpg.connect(admin_url)
        try:
            await admin_conn.execute(f'DROP DATABASE IF EXISTS "{guard_db}" WITH (FORCE)')
        finally:
            await admin_conn.close()


async def test_pg_production_not_null_index_only_backward_and_null_captured_at():
    """On production schema (`probability NOT NULL`, `captured_at NULL`, VACUUM ANALYZE), probes use Index Only Scan Backward and LATEST skips NULL captured_at."""
    commence = datetime(2031, 6, 12, 12, 0, tzinfo=timezone.utc)
    finish = commence + timedelta(hours=6)
    oids = [701, 702, 703]
    rows: list[tuple[int, str, float | None, float | None, float | None, datetime | None, datetime | None]] = []
    t = commence - timedelta(hours=24)
    while t <= finish:
        for oid in oids:
            rows.append((oid, "datagolf", 0.30, None, None, t, t + timedelta(hours=4)))
        t += timedelta(minutes=30)

    assert DB_URL
    async with _isolated_pg_schema(prob_not_null=True) as session_factory:
        async with session_factory() as db:
            await _seed_rows(
                db,
                rows + [(701, "datagolf", 0.50, None, None, None, None)],
            )
            await db.commit()

        async with session_factory() as db:
            await _vacuum_analyze_current_schema(db)

            max_ts = (
                await db.execute(golf_route._TIMELINE_LATEST_SQL, {"outcome_ids": oids})
            ).scalar_one_or_none()
            assert max_ts == finish

            eval_ats = [commence + timedelta(minutes=15 * i) for i in range(1, 17)]
            plan_lines = [
                r[0]
                for r in (
                    await db.execute(
                        text(f"EXPLAIN (ANALYZE, BUFFERS) {golf_route._TIMELINE_PROBE_BUCKETS_SQL.text}"),
                        {
                            "outcome_ids": oids,
                            "eval_ats": eval_ats,
                            "min_fresh_floor": commence - golf_route.PREGAME_READING_MAX_AGE,
                            "max_rows": 10000,
                        },
                    )
                ).all()
            ]
            plan_text = "\n".join(plan_lines)
            probed_plan_text = plan_text.split("\n  ->  Sort", 1)[0].split("\n  ->  Nested Loop", 1)[0]
            assert "Index Only Scan Backward using idx_fos_outcome_captured" in probed_plan_text, plan_text
            assert "Heap Fetches: 0" in probed_plan_text, plan_text
            assert "Seq Scan" not in probed_plan_text, plan_text
            assert "ix_futures_odds_snapshots_captured_at" not in probed_plan_text, plan_text


async def test_pg_large_field_drawn_only_and_anchors_match_oracle_with_sunday_surge():
    """155-golfer multi-source tournament uses drawn+anchor probes accurately even during a Sunday leader surge."""
    rng = random.Random(134260)
    dg_outs = []
    kal_outs = []
    base_weights = [1.0 / ((i + 1) ** 0.85) for i in range(155)]
    tot_w = sum(base_weights)
    current_golfers = []
    for i in range(155):
        name = f"Golfer Test {i + 1:03d}"
        end_p = round(
            0.78 if i == 0 else (0.12 if i == 1 else (0.04 if i == 2 else 0.06 / 152)),
            6,
        )
        dg_outs.append(_outcome(1000 + i, name, end_p))
        kal_outs.append(_outcome(2000 + i, name, end_p, bid=round(max(0.01, end_p - 0.01), 4), ask=round(min(0.99, end_p + 0.01), 4)))
        current_golfers.append({
            "name": name,
            "probability": end_p,
            "rendered_percent": round(end_p * 100),
            "rank": i + 1,
        })

    m_dg = _market(4101, "datagolf", "datagolf:pga:rsm:win", dg_outs, name="The RSM Classic Winner")
    m_kal = _market(4102, "kalshi", "KXRSM-26", kal_outs, name="The RSM Classic Winner")
    markets = [detach_winner_market(m_dg), detach_winner_market(m_kal)]
    plain_entry = {
        "key": "rsm_classic",
        "name": "The RSM Classic",
        "market_ids": [4101, 4102],
        "market_sources": ["datagolf", "kalshi"],
        "golfers": current_golfers[:50],
        "_all_golfers": current_golfers,
    }

    commence = datetime(2031, 11, 19, 13, 0, tzinfo=timezone.utc)
    finish = commence + timedelta(days=3, hours=8)
    now = finish + timedelta(days=5)
    seed_rows: list[tuple[int, str, float | None, float | None, float | None, datetime, datetime | None]] = []

    def _prob_at(idx: int, frac: float, bk: str) -> float:
        p0 = base_weights[idx] / tot_w
        if idx == 0:
            p = p0 * (1.0 - frac) + 0.78 * frac
        elif idx == 1:
            p = p0 * (1.0 - frac) + 0.12 * frac
        elif idx == 2:
            p = p0 * (1.0 - frac) + 0.04 * frac
        elif idx < 20:
            p = max(0.002, p0 * (1.0 - 0.8 * frac))
        else:
            p = max(0.0005, p0 * (1.0 - 0.92 * frac))
        jitter = rng.uniform(-0.0005, 0.0005)
        out_p = round(min(0.95, max(0.0005, p + jitter)), 6)
        return round(out_p * 1.03, 6) if bk == "kalshi" else out_p

    timestamps = [commence - timedelta(hours=48 - 4 * i) for i in range(12)]
    timestamps += [commence + timedelta(hours=i) for i in range(81)]
    total_span = (finish - timestamps[0]).total_seconds()
    for ts in timestamps:
        frac = min(1.0, max(0.0, (ts - timestamps[0]).total_seconds() / total_span))
        for i in range(155):
            for out, bk in ((dg_outs[i], "datagolf"), (kal_outs[i], "kalshi")):
                p = _prob_at(i, frac, bk)
                bid = round(max(0.01, p - 0.01), 4) if bk == "kalshi" else None
                ask = round(min(0.99, p + 0.01), 4) if bk == "kalshi" else None
                seed_rows.append((out.id, bk, p, bid, ask, ts, ts + timedelta(hours=6)))

    drawn_ids, rest_ids = select_drawn_outcome_ids(
        markets,
        current_golfers,
        top=20,
        match_key_fn=golf_route._match_key,
        is_team_side_fn=golf_route.is_team_side_name,
        canonical_team_fn=golf_route.canonical_team_side_name,
        is_prop_outcome_fn=golf_route.is_prop_outcome,
    )
    all_ids = [o.id for m in markets for o in m.outcomes]
    assert len(drawn_ids) == 40
    assert len(rest_ids) == 270

    async with _isolated_pg_schema(prob_not_null=True) as session_factory:
        async with session_factory() as db:
            await _seed_rows(db, seed_rows)
            await db.commit()

        async with session_factory() as db:
            async def _never_disconnected() -> bool:
                return False

            oracle_readings, oracle_first = await golf_route._load_golf_timeline_snapshots_pg(
                db,
                outcome_ids=all_ids,
                now=now,
                is_completed=True,
                hours=168,
                full_range=True,
                commence_dt=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                deadline_mono=time.monotonic() + 20.0,
                is_disconnected=_never_disconnected,
            )

            stmt_log: list[tuple[str, int | str, float]] = []
            anchor_eval_ats: list[datetime] = []
            anchor_readings: list[SnapshotReading] = []
            drawn_readings, drawn_first = await golf_route._load_golf_timeline_snapshots_pg(
                db,
                outcome_ids=all_ids,
                now=now,
                is_completed=True,
                hours=168,
                full_range=True,
                commence_dt=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                deadline_mono=time.monotonic() + 20.0,
                is_disconnected=_never_disconnected,
                drawn_outcome_ids=drawn_ids,
                anchor_rest_outcome_ids=rest_ids,
                stmt_log=stmt_log,
                anchor_eval_ats_out=anchor_eval_ats,
                anchor_readings_out=anchor_readings,
            )

    assert len(all_ids) > golf_route.GOLF_TIMELINE_FULL_FIELD_OUTCOME_LIMIT
    stmt_names = [s[0] for s in stmt_log]
    assert "latest" in stmt_names
    assert "first" in stmt_names
    assert "probe_anchors" in stmt_names
    assert any(n == "range_play" or n.startswith("range_play_") for n in stmt_names)
    assert len(anchor_eval_ats) == GOLF_TIMELINE_DIVISOR_ANCHOR_COUNT == 6
    assert drawn_readings and {r.outcome_id for r in drawn_readings}.issubset(set(drawn_ids))
    assert anchor_readings and {r.outcome_id for r in anchor_readings}.issubset(set(rest_ids))

    eval_oracle = golf_route.prepare_golf_timeline_evaluator("rsm_classic", markets)
    res_oracle = build_golf_blended_timeline(
        "rsm_classic",
        markets,
        plain_entry,
        oracle_readings,
        evaluate_bucket=eval_oracle,
        match_key_fn=golf_route._match_key,
        top=20,
        hours=168,
        full_range=True,
        commence_time=commence,
        is_live=False,
        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
        now=now,
        window_first_snap_at=oracle_first,
    )

    anchors = golf_route.compute_golf_anchor_summaries(
        "rsm_classic",
        markets,
        anchor_eval_ats,
        drawn_readings,
        anchor_readings,
        drawn_ids,
        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
    )
    assert anchors
    eval_drawn = golf_route.prepare_golf_timeline_evaluator(
        "rsm_classic",
        markets,
        anchor_summaries=anchors,
        drawn_outcome_ids=drawn_ids,
    )
    res_drawn = build_golf_blended_timeline(
        "rsm_classic",
        markets,
        plain_entry,
        drawn_readings,
        evaluate_bucket=eval_drawn,
        match_key_fn=golf_route._match_key,
        top=20,
        hours=168,
        full_range=True,
        commence_time=commence,
        is_live=False,
        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
        now=now,
        window_first_snap_at=drawn_first,
        pass_eval_at=True,
    )

    assert len(res_drawn["timeline"]) == len(res_oracle["timeline"])
    by_ts_or = {pt["timestamp"]: pt["outcomes"] for pt in res_oracle["timeline"]}
    max_delta = 0.0
    for pt in res_drawn["timeline"]:
        om_or = by_ts_or[pt["timestamp"]]
        om_dr = pt["outcomes"]
        for k in set(om_or) | set(om_dr):
            max_delta = max(max_delta, abs(float(om_or.get(k, 0.0)) - float(om_dr.get(k, 0.0))))
    assert max_delta <= 0.015
    last_or = res_oracle["timeline"][-1]["outcomes"]
    last_dr = res_drawn["timeline"][-1]["outcomes"]
    for k in set(last_or) | set(last_dr):
        assert abs(float(last_or.get(k, 0.0)) - float(last_dr.get(k, 0.0))) < 1e-6


async def test_pg_ryder_cup_excludes_captain_markets_and_uses_start_date():
    """Ryder Cup excludes Captain markets before SQL and treats 2027 start_date as unstarted even with stale 2026 commence_time."""
    winner_eu = _outcome(8001, "Team Europe", 0.56)
    winner_us = _outcome(8002, "Team USA", 0.40)
    winner_tie = _outcome(8003, "Tie", 0.04)
    cap_us_1 = _outcome(8011, "Tiger Woods", 0.60)
    cap_us_2 = _outcome(8012, "Webb Simpson", 0.40)

    m_win = _market(4201, "kalshi", "KXRYDER-27", [winner_eu, winner_us, winner_tie], name="2027 Ryder Cup Winner")
    m_cap = _market(4202, "kalshi", "KXRYDERCAP-27", [cap_us_1, cap_us_2], name="U.S. Team Captain at 2027 Ryder Cup")
    side_1 = _outcome(8021, "Scottie Scheffler", 0.35)
    side_2 = _outcome(8022, "Rory McIlroy", 0.35)
    side_3 = _outcome(8023, "Jon Rahm", 0.30)
    m_side = _market(4203, "kalshi", "KXRYDERLEAD-27", [side_1, side_2, side_3], name="2027 Ryder Cup Top Point Scorer")
    assert golf_route._NON_WINNER_MARKET_RE.search(m_side.name) is None
    for o in m_win.outcomes:
        o.market_id = 4201
    for o in m_cap.outcomes:
        o.market_id = 4202
    for o in m_side.outcomes:
        o.market_id = 4203
    m_win.status = "open"
    m_cap.status = "open"
    m_side.status = "open"

    detached = [detach_winner_market(m_win), detach_winner_market(m_cap), detach_winner_market(m_side)]
    active = golf_route._active_timeline_markets("ryder_cup", detached)
    eligible_ids = [int(o.id) for m in active for o in m.outcomes]
    assert set(eligible_ids) == {8001, 8002, 8003}

    now = datetime(2026, 11, 28, 20, 0, tzinfo=timezone.utc)
    tourn_meta = {
        "key": "ryder_cup",
        "start_date": "2027-09-17",
        "commence_time": "2026-08-28T00:00:00+00:00",
        "schedule_status": None,
    }
    commence_dt = golf_route._resolve_golf_timeline_commence_dt(
        tourn_meta, now=now, is_completed=False
    )
    assert commence_dt is not None
    assert commence_dt > now

    rows = [
        (oid, "kalshi", p, None, None, now - timedelta(days=6 - d), now + timedelta(days=1))
        for d in range(7)
        for oid, p in ((8001, 0.56), (8002, 0.40), (8003, 0.04))
    ] + [
        (8011, "kalshi", 0.60, None, None, now - timedelta(hours=1), now + timedelta(days=1)),
    ]

    async with _isolated_pg_schema(prob_not_null=True) as session_factory:
        async with session_factory() as db:
            await _seed_rows(db, rows)
            await db.commit()

        async with session_factory() as db:
            async def _never_disconnected() -> bool:
                return False

            pg_readings, pg_first = await golf_route._load_golf_timeline_snapshots_pg(
                db,
                outcome_ids=eligible_ids,
                now=now,
                is_completed=False,
                hours=168,
                full_range=True,
                commence_dt=commence_dt,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                deadline_mono=time.monotonic() + 10.0,
                is_disconnected=_never_disconnected,
            )

    assert all(r.outcome_id in {8001, 8002, 8003} for r in pg_readings)
    plain_entry = {
        "key": "ryder_cup",
        "name": "Ryder Cup",
        "market_ids": [4201],
        "market_sources": ["kalshi"],
        "golfers": [
            {"name": "Team Europe", "probability": 0.56, "rendered_percent": 56},
            {"name": "Team USA", "probability": 0.40, "rendered_percent": 40},
        ],
        "_all_golfers": [
            {"name": "Team Europe", "probability": 0.56, "rendered_percent": 56},
            {"name": "Team USA", "probability": 0.40, "rendered_percent": 40},
            {"name": "Tie", "probability": 0.04, "rendered_percent": 4},
        ],
    }
    res = build_golf_blended_timeline(
        "ryder_cup",
        active,
        plain_entry,
        pg_readings,
        evaluate_bucket=golf_route.prepare_golf_timeline_evaluator("ryder_cup", active),
        match_key_fn=golf_route._match_key,
        top=20,
        hours=168,
        full_range=True,
        commence_time=commence_dt,
        is_live=False,
        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
        now=now,
        window_first_snap_at=pg_first,
    )
    assert res["timeline"]
    assert all("Tiger Woods" not in pt["outcomes"] for pt in res["timeline"])


async def test_pg_fast_tournament_resolver_prefers_winner_markets_and_resolves_open_and_completed(monkeypatch):
    """`_resolve_timeline_tournament_fast` resolves open and completed tournaments via winner-only lookup without loading prop/top-N markets."""
    now = datetime(2026, 11, 28, 20, 0, tzinfo=timezone.utc)
    fake_schedule = [
        {
            "key": "masters",
            "name": "The Masters",
            "start_date": "2027-04-08",
            "end_date": "2027-04-11",
            "status": "upcoming",
            "venue": "Augusta National",
        },
        {
            "key": "rsm_classic",
            "name": "The RSM Classic",
            "start_date": "2026-11-19",
            "end_date": "2026-11-22",
            "status": "completed",
            "venue": "Sea Island",
        },
    ]

    async def _fake_schedule():
        return fake_schedule

    monkeypatch.setattr(golf_route, "_get_golf_schedule", _fake_schedule)

    async with _isolated_pg_schema(prob_not_null=True, include_market_tables=True) as session_factory:
        async with session_factory() as db:
            m_masters_win = FuturesMarket(
                id=5001,
                source="kalshi",
                external_id="KXMASTERS-27",
                name="2027 Masters Winner",
                llm_sport_category="golf",
                status="open",
                mutually_exclusive=True,
                outcomes=[
                    FuturesOutcome(id=50011, external_id="m1", name="Scottie Scheffler", current_probability=0.22),
                    FuturesOutcome(id=50012, external_id="m2", name="Rory McIlroy", current_probability=0.14),
                    FuturesOutcome(id=50013, external_id="m3", name="Xander Schauffele", current_probability=0.10),
                    FuturesOutcome(id=50014, external_id="m4", name="Ludvig Aberg", current_probability=0.08),
                ],
            )
            m_masters_top5 = FuturesMarket(
                id=5002,
                source="kalshi",
                external_id="KXMASTERST5-27",
                name="The Masters Top 5 Finishers",
                llm_sport_category="golf",
                status="open",
                mutually_exclusive=False,
                outcomes=[
                    FuturesOutcome(id=50021, external_id="t1", name="Scottie Scheffler", current_probability=0.55),
                ],
            )
            m_rsm_win = FuturesMarket(
                id=5003,
                source="kalshi",
                external_id="KXPGATOUR-RSM26",
                name="The RSM Classic Winner",
                llm_sport_category="golf",
                status="resolved",
                mutually_exclusive=True,
                resolution_date=datetime(2026, 11, 22, 22, 0, tzinfo=timezone.utc),
                outcomes=[
                    FuturesOutcome(id=50031, external_id="r1", name="Maverick McNealy", current_probability=0.99, is_winner=True),
                    FuturesOutcome(id=50032, external_id="r2", name="Luke Clanton", current_probability=0.01, is_winner=False),
                ],
            )
            m_rsm_cut = FuturesMarket(
                id=5004,
                source="kalshi",
                external_id="KXPGATOUR-RSMCUT26",
                name="The RSM Classic Make Cut",
                llm_sport_category="golf",
                status="closed",
                mutually_exclusive=False,
                outcomes=[
                    FuturesOutcome(id=50041, external_id="c1", name="Maverick McNealy", current_probability=0.75),
                ],
            )
            m_fm_win = FuturesMarket(
                id=5005,
                source="kalshi",
                external_id="KXPGATOUR-FM26",
                name="FM Championship Winner",
                llm_sport_category="golf",
                status="resolved",
                mutually_exclusive=True,
                resolution_date=datetime(2026, 8, 30, 22, 0, tzinfo=timezone.utc),
                outcomes=[
                    FuturesOutcome(id=50051, external_id="f1", name="Miranda Wang", current_probability=0.99, is_winner=True),
                    FuturesOutcome(id=50052, external_id="f2", name="Jeeno Thitikul", current_probability=0.01, is_winner=False),
                ],
            )
            db.add_all([m_masters_win, m_masters_top5, m_rsm_win, m_rsm_cut, m_fm_win])
            await db.commit()

        async def _never_disconnected() -> bool:
            return False

        async with session_factory() as db:
            stmt_open: list[tuple[str, int | str, float]] = []
            active_open: dict = {}
            tourn_open, preloaded_open, comp_open = await golf_route._resolve_timeline_tournament_fast(
                "the-masters",
                db,
                now=now,
                deadline_mono=time.monotonic() + 10.0,
                is_disconnected=_never_disconnected,
                stmt_log=stmt_open,
                active_stmt=active_open,
            )
            assert tourn_open is not None
            assert comp_open is False
            assert set(preloaded_open.keys()) == {5001}
            assert [s[0] for s in stmt_open] == [
                "set_timeout",
                "lookup_schedule",
                "lookup_ident_narrow",
                "lookup_markets",
            ]

        async with session_factory() as db:
            stmt_closed: list[tuple[str, int | str, float]] = []
            active_closed: dict = {}
            tourn_closed, preloaded_closed, comp_closed = await golf_route._resolve_timeline_tournament_fast(
                "the-rsm-classic",
                db,
                now=now + timedelta(days=30),
                deadline_mono=time.monotonic() + 10.0,
                is_disconnected=_never_disconnected,
                stmt_log=stmt_closed,
                active_stmt=active_closed,
            )
            assert tourn_closed is not None
            assert comp_closed is True
            assert set(preloaded_closed.keys()) == {5003}
            assert [s[0] for s in stmt_closed] == [
                "set_timeout",
                "lookup_schedule",
                "lookup_ident_narrow",
                "lookup_markets",
                "reconcile_winner",
            ]

        async with session_factory() as db:
            stmt_fm: list[tuple[str, int | str, float]] = []
            active_fm: dict = {}
            tourn_fm, preloaded_fm, comp_fm = await golf_route._resolve_timeline_tournament_fast(
                "fm-championship",
                db,
                now=now + timedelta(days=30),
                deadline_mono=time.monotonic() + 10.0,
                is_disconnected=_never_disconnected,
                stmt_log=stmt_fm,
                active_stmt=active_fm,
            )
            assert tourn_fm is not None
            assert comp_fm is True
            assert set(preloaded_fm.keys()) == {5005}
            assert [s[0] for s in stmt_fm] == [
                "set_timeout",
                "lookup_schedule",
                "lookup_ident",
                "lookup_markets",
                "reconcile_winner",
            ]

        monkeypatch.setattr(
            golf_route,
            "_timeline_slug_name_patterns",
            lambda _s, _sbk: ["%nonexistent_sentinel%"],
        )
        async with session_factory() as db:
            stmt_fb: list[tuple[str, int | str, float]] = []
            active_fb: dict = {}
            tourn_fb, preloaded_fb, comp_fb = await golf_route._resolve_timeline_tournament_fast(
                "the-rsm-classic",
                db,
                now=now + timedelta(days=30),
                deadline_mono=time.monotonic() + 10.0,
                is_disconnected=_never_disconnected,
                stmt_log=stmt_fb,
                active_stmt=active_fb,
            )
            assert tourn_fb is not None
            assert comp_fb is True
            assert set(preloaded_fb.keys()) == {5003}
            assert [s[0] for s in stmt_fb] == [
                "set_timeout",
                "lookup_schedule",
                "lookup_ident_narrow",
                "lookup_ident",
                "lookup_markets",
                "reconcile_winner",
            ]


async def test_pg_finished_155_golfer_end_cap_peak_selection_and_range_play():
    """Real-PG finished 155-golfer test: latest_capped blocks post-end contamination, 10-anchor probe picks peak contenders, range_play loads 15m play ticks, and flatlined tail is trimmed."""
    names = [
        "Marco Winner",
        "A.J. Ewart",
        "Aaron Wise",
        "Adam Hadwin",
        "Ben Griffin",
        "Billy Horschel",
        "Brian Harman",
        "Cameron Young",
        "Chris Kirk",
        "Corey Conners",
        "Xander Leader",
        "Zach Contender",
        "Tommy Runnerup",
        "Viktor Mover",
    ]
    names.extend(f"Zzz Field {i:03d}" for i in range(1, 155 - len(names) + 1))
    assert len(names) == 155

    dg_outs = []
    kal_outs = []
    settled_golfers = []
    for idx, name in enumerate(names):
        settled_p = 1.0 if idx == 0 else 0.0
        dg_outs.append(_outcome(10_000 + idx, name, settled_p))
        kal_outs.append(
            _outcome(
                20_000 + idx,
                name,
                settled_p,
                bid=settled_p,
                ask=settled_p,
            )
        )
        settled_golfers.append({"name": name, "probability": settled_p, "won": idx == 0})

    m_dg = _market(6101, "datagolf", "datagolf:pga:rsm:win", dg_outs)
    m_kal = _market(6102, "kalshi", "KXPGATOUR-RSM25", kal_outs)
    m_dg.status = "resolved"
    m_kal.status = "resolved"
    m_dg.resolution_date = datetime(2026, 11, 22, 0, 0, tzinfo=timezone.utc)
    m_kal.resolution_date = datetime(2026, 11, 22, 0, 0, tzinfo=timezone.utc)
    markets = [detach_winner_market(m_dg), detach_winner_market(m_kal)]

    commence = datetime(2026, 11, 19, 13, 0, tzinfo=timezone.utc)
    end_day_start = datetime(2026, 11, 22, 0, 0, tzinfo=timezone.utc)
    settle_ts = datetime(2026, 11, 22, 21, 0, tzinfo=timezone.utc)
    end_cap_dt = end_day_start + timedelta(hours=77)  # 2026-11-25 05:00Z
    query_now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)

    tourn_meta = {
        "key": "rsm_classic",
        "name": "The RSM Classic",
        "start_date": "2026-11-19",
        "end_date": "2026-11-22",
        "schedule_status": "completed",
        "commence_time": commence.isoformat(),
    }
    resolved_cap, resolved_day = golf_route._resolve_golf_timeline_end_cap(
        tourn_meta, markets, commence_dt=commence, is_completed=True
    )
    assert resolved_cap == end_cap_dt
    assert resolved_day == end_day_start

    # Ensure market commence_time aligns with commence_dt so resolve_finished_winner_end_cap agrees.
    m_dg.commence_time = commence
    m_kal.commence_time = commence
    markets = [detach_winner_market(m_dg), detach_winner_market(m_kal)]

    db_rows: list[tuple[int, str, float, float | None, float | None, datetime, datetime]] = []

    def _add_tick(ts: datetime, probs_by_name: dict[str, float]) -> None:
        val = ts + timedelta(hours=4)
        for idx, name in enumerate(names):
            p = probs_by_name[name]
            db_rows.append((dg_outs[idx].id, "datagolf", p, None, None, ts, val))
            db_rows.append(
                (
                    kal_outs[idx].id,
                    "kalshi",
                    p,
                    round(max(0.001, p - 0.005), 4),
                    round(min(0.999, p + 0.005), 4),
                    ts,
                    val,
                )
            )

    def _dist(weights_special: dict[str, float]) -> dict[str, float]:
        used = sum(weights_special.values())
        rem = max(0.0, 1.0 - used)
        rest_count = len(names) - len(weights_special)
        per_rest = rem / max(1, rest_count)
        return {name: weights_special.get(name, per_rest) for name in names}

    # Pre-tee opening tick
    _add_tick(
        commence - timedelta(hours=12),
        _dist({"Xander Leader": 0.14, "Zach Contender": 0.11, "Tommy Runnerup": 0.09, "Viktor Mover": 0.08, "Marco Winner": 0.07}),
    )
    # 15m play ticks up to settle_ts, with mid-tournament peak for Xander/Zach/Tommy/Viktor, then Marco surge
    t = commence
    while t < settle_ts:
        frac = (t - commence).total_seconds() / (settle_ts - commence).total_seconds()
        if 0.35 <= frac <= 0.55:
            w = {"Xander Leader": 0.38, "Zach Contender": 0.26, "Tommy Runnerup": 0.15, "Viktor Mover": 0.14, "Marco Winner": 0.06}
        elif frac > 0.75:
            w = {"Marco Winner": 0.70, "Xander Leader": 0.10, "Zach Contender": 0.05, "Tommy Runnerup": 0.03, "Viktor Mover": 0.02}
        else:
            w = {"Xander Leader": 0.18, "Zach Contender": 0.13, "Tommy Runnerup": 0.10, "Viktor Mover": 0.08, "Marco Winner": 0.07}
        _add_tick(t, _dist(w))
        t += timedelta(minutes=15)

    # Settled >=99% victory tick + 4h of trailing flatlined 15m ticks (should be trimmed back to settle_ts)
    t_flat = settle_ts
    while t_flat <= settle_ts + timedelta(hours=4):
        w_settled = {"Marco Winner": 0.995}
        _add_tick(t_flat, _dist(w_settled))
        t_flat += timedelta(minutes=15)

    # Post-tournament DataGolf next-week contamination (Nov 27) — must be excluded by end_cap_dt
    _add_tick(
        end_cap_dt + timedelta(days=4),
        _dist({"A.J. Ewart": 0.55, "Aaron Wise": 0.25, "Marco Winner": 0.01}),
    )

    all_outcome_ids = [o.id for m in markets for o in m.outcomes]
    plain_entry = {
        "key": "rsm_classic",
        "name": "The RSM Classic",
        "market_ids": [6101, 6102],
        "market_sources": ["datagolf", "kalshi"],
        "golfers": settled_golfers[:50],
        "_all_golfers": settled_golfers,
    }

    async with _isolated_pg_schema(prob_not_null=True) as session_factory:
        async with session_factory() as db:
            await _seed_rows(db, db_rows)
            await db.commit()
            await _vacuum_analyze_current_schema(db)

        async with session_factory() as db:
            async def _never_disconnected() -> bool:
                return False

            stmt_log: list[tuple[str, int | str, float]] = []
            anchor_eval_ats: list[datetime] = []
            anchor_readings: list[SnapshotReading] = []
            selected_drawn: list[int] = []
            precomputed_anchors: list[golf_route._TimelineAnchorSummary] = []

            def _select_drawn(a_ats: list[datetime], a_rds: list[SnapshotReading]) -> tuple[list[int], list[int]]:
                peak_probs: dict[str, float] = {}
                golf_route.compute_golf_anchor_summaries(
                    "rsm_classic",
                    markets,
                    a_ats,
                    [],
                    a_rds,
                    [],
                    max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                    peak_probs_out=peak_probs,
                    peak_floor=commence - timedelta(hours=24),
                )
                ranked = golf_route._rank_golfers_by_peak(settled_golfers, peak_probs)
                plain_entry["_all_golfers"] = ranked
                plain_entry["golfers"] = ranked
                d_ids, r_ids = select_drawn_outcome_ids(
                    markets,
                    ranked,
                    top=5,
                    match_key_fn=golf_route._match_key,
                    is_team_side_fn=golf_route.is_team_side_name,
                    canonical_team_fn=golf_route.canonical_team_side_name,
                    is_prop_outcome_fn=golf_route.is_prop_outcome,
                )
                selected_drawn[:] = d_ids
                d_set = set(d_ids)
                precomputed_anchors[:] = golf_route.compute_golf_anchor_summaries(
                    "rsm_classic",
                    markets,
                    a_ats,
                    [r for r in a_rds if r.outcome_id in d_set],
                    [r for r in a_rds if r.outcome_id not in d_set],
                    d_ids,
                    max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                )
                return d_ids, r_ids

            readings, pg_first_ts = await golf_route._load_golf_timeline_snapshots_pg(
                db,
                outcome_ids=all_outcome_ids,
                now=query_now,
                is_completed=True,
                hours=168,
                full_range=True,
                commence_dt=commence,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                deadline_mono=time.monotonic() + 20.0,
                is_disconnected=_never_disconnected,
                stmt_log=stmt_log,
                anchor_eval_ats_out=anchor_eval_ats,
                anchor_readings_out=anchor_readings,
                end_cap_dt=end_cap_dt,
                finished_select_drawn_fn=_select_drawn,
            )

    stmt_names = [s[0] for s in stmt_log]
    assert "latest_capped" in stmt_names
    assert "probe_anchors" in stmt_names
    assert any(n == "range_play" or n.startswith("range_play_") for n in stmt_names)
    assert len(anchor_eval_ats) == GOLF_TIMELINE_FINISHED_ANCHOR_COUNT == 10
    assert len(selected_drawn) == 10  # top 5 golfers * 2 sources
    assert all(r.captured_at <= end_cap_dt for r in readings)

    evaluator_drawn = golf_route.prepare_golf_timeline_evaluator(
        "rsm_classic",
        markets,
        anchor_summaries=precomputed_anchors,
        drawn_outcome_ids=selected_drawn,
    )
    payload = build_golf_blended_timeline(
        "rsm_classic",
        markets,
        plain_entry,
        readings,
        evaluate_bucket=evaluator_drawn,
        match_key_fn=golf_route._match_key,
        top=5,
        hours=168,
        full_range=True,
        commence_time=commence,
        is_live=False,
        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
        now=query_now,
        window_first_snap_at=pg_first_ts,
        pass_eval_at=True,
        series_end_cap=end_cap_dt,
        rank_by_peak=True,
        trim_settled_after=end_day_start,
    )
    top_names = [o["name"] for o in payload["outcomes"] if o["name"] != "Field"]
    assert top_names == [
        "Marco Winner",
        "Xander Leader",
        "Zach Contender",
        "Tommy Runnerup",
        "Viktor Mover",
    ]
    assert "A.J. Ewart" not in top_names
    assert "Aaron Wise" not in top_names
    stamps = [datetime.fromisoformat(pt["timestamp"]) for pt in payload["timeline"]]
    assert stamps
    assert max(stamps) == settle_ts
    assert not any(ts > settle_ts for ts in stamps)


async def test_pg_masters_recovery_and_index_explain_plans():
    """#13426 finished-winner read recovery & indexed probe/pre-end plans on real PG."""
    async with _isolated_pg_schema(include_market_tables=True) as session_factory:
        async with session_factory() as db:
            await db.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_futures_odds_snapshots_outcome_bookmaker_captured "
                    "ON futures_odds_snapshots (outcome_id, bookmaker, captured_at DESC)"
                )
            )
            market = FuturesMarket(
                id=9230484,
                source="datagolf",
                external_id="datagolf:pga:14:win",
                name="Masters Tournament - Winner",
                category="golf",
                llm_sport_category="golf",
                status="resolved",
                mutually_exclusive=True,
                commence_time=datetime(2026, 4, 9, 0, 0, tzinfo=timezone.utc),
                resolution_date=datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc),
                settled_at=datetime(2026, 4, 20, 12, 0, tzinfo=timezone.utc),
                market_metadata={
                    "tour": "pga",
                    "datagolf_event_id": "14",
                    "leaderboard_updated_at": "2026-04-19T22:22:00+00:00",
                },
            )
            db.add(market)
            await db.flush()

            outcomes: list[FuturesOutcome] = []
            names = ["Matt Fitzpatrick", "Rory McIlroy", "Scottie Scheffler"] + [
                f"PGA Golfer {i:02d}" for i in range(1, 20)
            ]
            for idx, name in enumerate(names):
                is_fitz = name == "Matt Fitzpatrick"
                o = FuturesOutcome(
                    id=5000 + idx,
                    market_id=market.id,
                    external_id=f"dg_{5000 + idx}",
                    name=name,
                    current_probability=1.0 if is_fitz else 0.0,
                    opening_probability=0.09 if name == "Rory McIlroy" else 0.03,
                    is_winner=True if is_fitz else False,
                    resolution_source="leaderboard",
                )
                db.add(o)
                outcomes.append(o)

            rbc_only = FuturesOutcome(
                id=5999,
                market_id=market.id,
                external_id="dg_5999",
                name="RBC Only Golfer",
                current_probability=0.0,
                is_winner=False,
                resolution_source="leaderboard",
            )
            db.add(rbc_only)
            await db.flush()

            snap_rows = []
            base_ts = datetime(2026, 4, 6, 12, 0, tzinfo=timezone.utc)
            for o in outcomes:
                for step in range(60):
                    snap_rows.append(
                        {
                            "outcome_id": o.id,
                            "bookmaker": "datagolf_model",
                            "probability": 0.06 if o.name == "Rory McIlroy" else 0.02,
                            "captured_at": base_ts + timedelta(hours=step * 2),
                        }
                    )
                snap_rows.append(
                    {
                        "outcome_id": o.id,
                        "bookmaker": "datagolf_model",
                        "probability": 1.0 if o.name == "Rory McIlroy" else 0.0,
                        "captured_at": datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc),
                    }
                )
                snap_rows.append(
                    {
                        "outcome_id": o.id,
                        "bookmaker": "datagolf_model",
                        "probability": 1.0 if o.name == "Matt Fitzpatrick" else 0.0,
                        "captured_at": datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc),
                    }
                )
            # Null captured_at row on stored winner must be ignored safely.
            snap_rows.append(
                {
                    "outcome_id": outcomes[0].id,
                    "bookmaker": "datagolf_model",
                    "probability": 0.5,
                    "captured_at": None,
                }
            )
            snap_rows.append(
                {
                    "outcome_id": rbc_only.id,
                    "bookmaker": "datagolf_model",
                    "probability": 0.0,
                    "captured_at": datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc),
                }
            )
            await db.execute(FuturesOddsSnapshot.__table__.insert(), snap_rows)
            await db.commit()

        async with session_factory() as db:
            await _vacuum_analyze_current_schema(db)

        async with session_factory() as db:
            assert golf_route._is_postgresql_session(db) is True

            payload = await golf_route.get_golf_tournament(
                slug="the-masters",
                db=db,
                golf_data={
                    "tournaments": [],
                    "biggest_movers": [],
                    "pga_schedule": [
                        {
                            "key": "masters_tournament",
                            "name": "Masters Tournament",
                            "tour": "pga",
                            "status": "completed",
                            "start_date": "2026-04-09",
                            "end_date": "2026-04-12",
                        }
                    ],
                },
            )
            assert payload["tournament"]["champion"] == "Rory McIlroy"
            assert payload["golfers"][0]["name"] == "Rory McIlroy"
            assert payload["golfers"][0]["probability"] == 1.0
            assert payload["golfers"][0]["is_winner"] is True
            by_name = {g["name"]: g for g in payload["golfers"]}
            assert by_name["Matt Fitzpatrick"]["is_winner"] is False
            assert by_name["Matt Fitzpatrick"]["probability"] == 0.0
            assert "RBC Only Golfer" not in by_name

            db.expire_all()
            fitz_db = (
                await db.execute(
                    select(FuturesOutcome).where(FuturesOutcome.id == 5000)
                )
            ).scalar_one()
            rory_db = (
                await db.execute(
                    select(FuturesOutcome).where(FuturesOutcome.id == 5001)
                )
            ).scalar_one()
            assert fitz_db.is_winner is True
            assert rory_db.is_winner is False

            end_window = datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)
            probe_plan_lines = [
                r[0]
                for r in (
                    await db.execute(
                        text(f"EXPLAIN (ANALYZE, BUFFERS) {golf_route._FINISHED_WINNER_PROBE_SQL.text}"),
                        {
                            "outcome_ids": [5000],
                            "bookmaker": "datagolf_model",
                            "end_window": end_window,
                        },
                    )
                ).all()
            ]
            probe_plan = "\n".join(probe_plan_lines)
            assert "ix_futures_odds_snapshots_outcome_bookmaker_captured" in probe_plan, probe_plan
            assert "Seq Scan on futures_odds_snapshots" not in probe_plan, probe_plan
            assert "Sort Key:" not in probe_plan, probe_plan

            field_oids = [5000 + i for i in range(len(names))] + [5999]
            field_plan_lines = [
                r[0]
                for r in (
                    await db.execute(
                        text(f"EXPLAIN (ANALYZE, BUFFERS) {golf_route._FINISHED_FIELD_PRE_END_SQL.text}"),
                        {
                            "outcome_ids": field_oids,
                            "bookmaker": "datagolf_model",
                            "end_window": end_window,
                        },
                    )
                ).all()
            ]
            field_plan = "\n".join(field_plan_lines)
            assert "ix_futures_odds_snapshots_outcome_bookmaker_captured" in field_plan, field_plan
            assert "Seq Scan on futures_odds_snapshots" not in field_plan, field_plan
            assert "Sort Key:" not in field_plan, field_plan


async def test_pg_finished_winner_threshold_tie_promotion_and_lookback():
    """#13426 real-PG mutation pins: 0.95 threshold, two-1.0 tie, 0.97->1.0 promotion, 14d lookback."""
    async with _isolated_pg_schema(include_market_tables=True) as session_factory:
        start_dt = datetime(2026, 4, 9, 0, 0, tzinfo=timezone.utc)
        end_dt = datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc)
        in_win_ts = datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc)
        post_end_ts = datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc)

        async def _seed_case(
            db: AsyncSession,
            *,
            market_id: int,
            ext_id: str,
            name: str,
            stored_winner: str,
            snaps_by_name: dict[str, list[tuple[datetime, float]]],
        ) -> None:
            db.add(
                FuturesMarket(
                    id=market_id,
                    source="datagolf",
                    external_id=ext_id,
                    name=name,
                    category="golf",
                    llm_sport_category="golf",
                    status="resolved",
                    mutually_exclusive=True,
                    commence_time=start_dt,
                    resolution_date=end_dt,
                    settled_at=datetime(2026, 4, 20, 0, 0, tzinfo=timezone.utc),
                    market_metadata={
                        "tour": "pga",
                        "datagolf_event_id": ext_id.split(":")[2],
                        "leaderboard_updated_at": "2026-04-19T22:22:00+00:00",
                    },
                )
            )
            await db.flush()
            snap_rows = []
            for idx, (pname, snaps) in enumerate(snaps_by_name.items()):
                oid = market_id * 100 + idx
                is_w = pname == stored_winner
                db.add(
                    FuturesOutcome(
                        id=oid,
                        market_id=market_id,
                        external_id=f"dg_{oid}",
                        name=pname,
                        current_probability=1.0 if is_w else 0.0,
                        opening_probability=0.05,
                        is_winner=is_w,
                        resolution_source="leaderboard",
                    )
                )
                for ts, prob in snaps:
                    snap_rows.append(
                        {
                            "outcome_id": oid,
                            "bookmaker": "datagolf_model",
                            "probability": prob,
                            "captured_at": ts,
                        }
                    )
            await db.flush()
            await db.execute(FuturesOddsSnapshot.__table__.insert(), snap_rows)

        async with session_factory() as db:
            # Case 1 (Fault 1): 0.50 in-window peak must NOT crown a champion.
            await _seed_case(
                db,
                market_id=7101,
                ext_id="datagolf:pga:14:win",
                name="Masters Tournament - Winner",
                stored_winner="Next Week Champ",
                snaps_by_name={
                    "Half Peak Player": [(in_win_ts, 0.50), (post_end_ts, 0.0)],
                    "Next Week Champ": [(in_win_ts, 0.05), (post_end_ts, 1.0)],
                },
            )
            # Case 2 (Fault 2): Two players at 1.0 in-window -> neither crowned.
            await _seed_case(
                db,
                market_id=7102,
                ext_id="datagolf:pga:12:win",
                name="RBC Heritage - Winner",
                stored_winner="Next Week Champ",
                snaps_by_name={
                    "Tied Winner One": [(in_win_ts, 1.0), (post_end_ts, 0.0)],
                    "Tied Winner Two": [(in_win_ts, 1.0), (post_end_ts, 0.0)],
                    "Next Week Champ": [(in_win_ts, 0.0), (post_end_ts, 1.0)],
                },
            )
            # Case 3 (Faults 3 & 4): 0.97 promoted to 1.0; >14d-old entrant dropped.
            await _seed_case(
                db,
                market_id=7103,
                ext_id="datagolf:pga:41:win",
                name="Valero Texas Open - Winner",
                stored_winner="Next Week Champ",
                snaps_by_name={
                    "True Near Winner": [(in_win_ts, 0.97), (post_end_ts, 0.0)],
                    "Next Week Champ": [(in_win_ts, 0.03), (post_end_ts, 1.0)],
                    "Too Old Entrant": [(start_dt - timedelta(days=20), 0.04)],
                },
            )
            await db.commit()

        async with session_factory() as db:
            pga_sched = [
                {
                    "key": "masters_tournament",
                    "name": "Masters Tournament",
                    "tour": "pga",
                    "status": "completed",
                    "start_date": "2026-04-09",
                    "end_date": "2026-04-12",
                },
                {
                    "key": "rbc_heritage",
                    "name": "RBC Heritage",
                    "tour": "pga",
                    "status": "completed",
                    "start_date": "2026-04-09",
                    "end_date": "2026-04-12",
                },
                {
                    "key": "valero_texas_open",
                    "name": "Valero Texas Open",
                    "tour": "pga",
                    "status": "completed",
                    "start_date": "2026-04-09",
                    "end_date": "2026-04-12",
                },
            ]
            golf_data = {"tournaments": [], "biggest_movers": [], "pga_schedule": pga_sched}

            res_1 = await golf_route.get_golf_tournament(
                slug="the-masters", db=db, golf_data=golf_data
            )
            assert res_1["tournament"].get("champion") is None
            assert not any(g.get("is_winner") is True for g in res_1["golfers"])

            res_2 = await golf_route.get_golf_tournament(
                slug="rbc-heritage", db=db, golf_data=golf_data
            )
            assert res_2["tournament"].get("champion") is None
            assert not any(g.get("is_winner") is True for g in res_2["golfers"])

            res_3 = await golf_route.get_golf_tournament(
                slug="valero-texas-open", db=db, golf_data=golf_data
            )
            assert res_3["tournament"]["champion"] == "True Near Winner"
            by_name_3 = {g["name"]: g for g in res_3["golfers"]}
            assert by_name_3["True Near Winner"]["probability"] == 1.0
            assert by_name_3["True Near Winner"]["is_winner"] is True
            assert "Too Old Entrant" not in by_name_3


async def test_pg_fast_timeline_legend_recovers_finished_winner_from_in_window_readings(
    monkeypatch,
):
    """End-to-end PG route test: chart legend uses recovered winner and Field=0.0 across Branch A, Branch B, and multi-source finished tournaments without mutating stored DB rows."""
    from httpx import ASGITransport, AsyncClient
    from app.main import app
    from app.services import get_db
    from app.utils.golf_blended_timeline import reset_timeline_cache_for_tests

    fake_schedule = [
        {
            "key": "masters",
            "name": "Masters Tournament",
            "start_date": "2027-04-08",
            "end_date": "2027-04-11",
            "status": "upcoming",
            "venue": "Augusta National",
        },
        {
            "key": "the_players",
            "name": "THE PLAYERS Championship",
            "start_date": "2027-03-11",
            "end_date": "2027-03-14",
            "status": "upcoming",
            "venue": "TPC Sawgrass",
        },
        {
            "key": "rbc_heritage",
            "name": "RBC Heritage",
            "start_date": "2026-04-16",
            "end_date": "2026-04-19",
            "status": "completed",
            "venue": "Harbour Town",
        },
    ]

    async def _fake_sched():
        return fake_schedule

    monkeypatch.setattr(golf_route, "_get_golf_schedule", _fake_sched)
    monkeypatch.setattr(golf_route, "_get_datagolf_schedule", _fake_sched)

    async with _isolated_pg_schema(prob_not_null=True, include_market_tables=True) as session_factory:
        # Case 1 (Masters shape): 60 entrants so drawn-only/peak selection runs,
        # Matt Fitzpatrick overwritten at 1.0 on Apr 19, Rory McIlroy 1.0 on Apr 14 17:26Z.
        masters_start = datetime(2026, 4, 9, 12, 0, tzinfo=timezone.utc)
        masters_res = datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc)
        masters_pre = datetime(2026, 4, 11, 20, 0, tzinfo=timezone.utc)
        masters_win = datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc)
        masters_post = datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc)

        masters_names = [
            "Aaron Wise",
            "Ben Griffin",
            "Brian Harman",
            "Cameron Young",
            "Jon Rahm",
            "Ludvig Aberg",
            "Matt Fitzpatrick",
            "Rory McIlroy",
            "Sam Burns",
            "Scottie Scheffler",
            *[f"Field Entrant {i:02d}" for i in range(1, 51)],
        ]
        m1_id = 8101
        m1_oid_by_name = {name: 81_000 + idx for idx, name in enumerate(masters_names)}
        m1 = FuturesMarket(
            id=m1_id,
            source="datagolf",
            external_id="datagolf:pga:14:win",
            name="Masters Tournament - Winner",
            llm_sport_category="golf",
            status="resolved",
            mutually_exclusive=True,
            market_type="field",
            commence_time=masters_start,
            resolution_date=masters_res,
            settled_at=masters_post,
            market_metadata={"leaderboard_updated_at": masters_post.isoformat()},
            outcomes=[
                FuturesOutcome(
                    id=m1_oid_by_name[name],
                    external_id=f"dg:m:{idx}",
                    name=name,
                    current_probability=1.0 if name == "Matt Fitzpatrick" else 0.0,
                    opening_probability=0.04,
                    is_winner=(name == "Matt Fitzpatrick"),
                    resolution_source="leaderboard",
                )
                for idx, name in enumerate(masters_names)
            ],
        )

        # Case 2 (Players shape): contaminated DataGolf market (0 in-window snapshots, stored Fitzpatrick)
        # paired with clean resolved Kalshi market naming Cameron Young.
        players_start = datetime(2026, 3, 12, 12, 0, tzinfo=timezone.utc)
        players_res = datetime(2026, 3, 15, 0, 0, tzinfo=timezone.utc)
        players_pre = datetime(2026, 3, 15, 18, 0, tzinfo=timezone.utc)
        players_post = datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc)
        players_names = [
            "Cameron Young",
            "Matt Fitzpatrick",
            "Scottie Scheffler",
            "Rory McIlroy",
            *[f"Sawgrass Player {i:02d}" for i in range(1, 17)],
        ]
        m2_dg = FuturesMarket(
            id=8201,
            source="datagolf",
            external_id="datagolf:pga:11:win",
            name="THE PLAYERS Championship - Winner",
            llm_sport_category="golf",
            status="resolved",
            mutually_exclusive=True,
            market_type="field",
            commence_time=players_start,
            resolution_date=players_res,
            settled_at=players_post,
            outcomes=[
                FuturesOutcome(
                    id=82_100 + idx,
                    external_id=f"dg:p:{idx}",
                    name=name,
                    current_probability=1.0 if name == "Matt Fitzpatrick" else 0.0,
                    is_winner=(name == "Matt Fitzpatrick"),
                    resolution_source="leaderboard",
                )
                for idx, name in enumerate(players_names)
            ],
        )
        m2_kal = FuturesMarket(
            id=8202,
            source="kalshi",
            external_id="KXPGATOUR-TPC26",
            name="THE PLAYERS Championship Winner",
            llm_sport_category="golf",
            status="resolved",
            mutually_exclusive=True,
            market_type="field",
            commence_time=players_start,
            resolution_date=players_res,
            settled_at=datetime(2026, 3, 15, 22, 30, tzinfo=timezone.utc),
            outcomes=[
                FuturesOutcome(
                    id=82_200 + idx,
                    external_id=f"kal:p:{idx}",
                    name=name,
                    current_probability=0.995 if name == "Cameron Young" else 0.001,
                    current_yes_bid=0.99 if name == "Cameron Young" else 0.0,
                    current_yes_ask=1.0 if name == "Cameron Young" else 0.01,
                    is_winner=(name == "Cameron Young"),
                    resolution_source="api_settlement",
                )
                for idx, name in enumerate(players_names)
            ],
        )

        # Case 3 (Branch A recently-resolved shape): RBC Heritage within 7d of `now` override.
        rbc_start = datetime(2026, 4, 16, 12, 0, tzinfo=timezone.utc)
        rbc_res = datetime(2026, 4, 19, 0, 0, tzinfo=timezone.utc)
        rbc_win = datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc)
        rbc_post = datetime(2026, 4, 26, 22, 22, tzinfo=timezone.utc)
        rbc_names = ["Matt Fitzpatrick", "Rory McIlroy", "Wrong Later Champ", "Justin Thomas"]
        m3 = FuturesMarket(
            id=8301,
            source="datagolf",
            external_id="datagolf:pga:12:win",
            name="RBC Heritage - Winner",
            llm_sport_category="golf",
            status="resolved",
            mutually_exclusive=True,
            market_type="field",
            commence_time=rbc_start,
            resolution_date=rbc_res,
            settled_at=rbc_post,
            outcomes=[
                FuturesOutcome(
                    id=83_000 + idx,
                    external_id=f"dg:r:{idx}",
                    name=name,
                    current_probability=1.0 if name == "Wrong Later Champ" else 0.0,
                    is_winner=(name == "Wrong Later Champ"),
                    resolution_source="leaderboard",
                )
                for idx, name in enumerate(rbc_names)
            ],
        )

        snap_rows: list[dict] = []
        # Masters snapshots: mid-round prices + Rory 1.0 inside Apr 14 17:26Z + Fitzpatrick 1.0 post-end Apr 19
        for name in masters_names:
            oid = m1_oid_by_name[name]
            mid_p = (
                0.32
                if name == "Rory McIlroy"
                else (
                    0.30
                    if name == "Cameron Young"
                    else (
                        0.14
                        if name == "Sam Burns"
                        else (0.12 if name == "Scottie Scheffler" else (0.04 if name == "Matt Fitzpatrick" else 0.08 / 55))
                    )
                )
            )
            win_p = 1.0 if name == "Rory McIlroy" else 0.0
            post_p = 1.0 if name == "Matt Fitzpatrick" else 0.0
            snap_rows.extend([
                {
                    "outcome_id": oid,
                    "bookmaker": "datagolf_model",
                    "probability": mid_p,
                    "captured_at": masters_pre,
                    "valid_until": masters_pre + timedelta(hours=24),
                },
                {
                    "outcome_id": oid,
                    "bookmaker": "datagolf_model",
                    "probability": win_p,
                    "captured_at": masters_win,
                    "valid_until": masters_win + timedelta(hours=4),
                },
                {
                    "outcome_id": oid,
                    "bookmaker": "datagolf_model",
                    "probability": post_p,
                    "captured_at": masters_post,
                    "valid_until": masters_post + timedelta(hours=4),
                },
            ])

        # Players Kalshi snapshots (DataGolf intentionally has 0 pre-end snapshots)
        for idx, name in enumerate(players_names):
            oid = 82_200 + idx
            p_win = 0.995 if name == "Cameron Young" else 0.001
            snap_rows.append(
                {
                    "outcome_id": oid,
                    "bookmaker": "kalshi",
                    "probability": p_win,
                    "yes_bid": 0.99 if name == "Cameron Young" else 0.0,
                    "yes_ask": 1.0 if name == "Cameron Young" else 0.01,
                    "captured_at": players_pre,
                    "valid_until": players_pre + timedelta(hours=12),
                }
            )
            snap_rows.append(
                {
                    "outcome_id": 82_100 + idx,
                    "bookmaker": "datagolf_model",
                    "probability": 1.0 if name == "Matt Fitzpatrick" else 0.0,
                    "captured_at": players_post,
                    "valid_until": players_post + timedelta(hours=4),
                }
            )

        # RBC Heritage snapshots (within 7d when evaluated via _resolve_timeline_tournament_fast)
        for idx, name in enumerate(rbc_names):
            oid = 83_000 + idx
            snap_rows.extend([
                {
                    "outcome_id": oid,
                    "bookmaker": "datagolf_model",
                    "probability": 1.0 if name == "Matt Fitzpatrick" else 0.0,
                    "captured_at": rbc_win,
                    "valid_until": rbc_win + timedelta(hours=4),
                },
                {
                    "outcome_id": oid,
                    "bookmaker": "datagolf_model",
                    "probability": 1.0 if name == "Wrong Later Champ" else 0.0,
                    "captured_at": rbc_post,
                    "valid_until": rbc_post + timedelta(hours=4),
                },
            ])

        async with session_factory() as db:
            db.add_all([m1, m2_dg, m2_kal, m3])
            await db.flush()
            await db.execute(FuturesOddsSnapshot.__table__.insert(), snap_rows)
            await db.commit()

        async def _override_db():
            async with session_factory() as db:
                yield db

        app.dependency_overrides[get_db] = _override_db
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                for top_n in (4, 20):
                    reset_timeline_cache_for_tests()
                    r_m = await ac.get(
                        "/api/golf/tournaments/the-masters/probability-timeline",
                        params={"top": top_n, "hours": 168, "range": "full"},
                    )
                    assert r_m.status_code == 200
                    body_m = r_m.json()
                    out_m = {o["name"]: o["current_probability"] for o in body_m["outcomes"]}
                    assert out_m.get("Rory McIlroy") == 1.0, out_m
                    assert out_m.get("Field") == 0.0, out_m
                    assert out_m.get("Matt Fitzpatrick", 0.0) == 0.0, out_m

                reset_timeline_cache_for_tests()
                r_p = await ac.get(
                    "/api/golf/tournaments/the-players-championship/probability-timeline",
                    params={"top": 20, "hours": 168, "range": "full"},
                )
                assert r_p.status_code == 200
                body_p = r_p.json()
                out_p = {o["name"]: o["current_probability"] for o in body_p["outcomes"]}
                assert out_p.get("Cameron Young") == 1.0, out_p
                assert out_p.get("Field", 0.0) == 0.0, out_p
                assert out_p.get("Matt Fitzpatrick", 0.0) == 0.0, out_p
        finally:
            app.dependency_overrides.pop(get_db, None)

        # Verify Branch A (recent resolved) and verify DB stored rows remain untouched.
        async with session_factory() as db:
            async def _never_disc():
                return False

            tourn_rbc, _, from_comp_rbc = await golf_route._resolve_timeline_tournament_fast(
                "rbc-heritage",
                db,
                now=datetime(2026, 4, 20, 12, 0, tzinfo=timezone.utc),
                deadline_mono=time.monotonic() + 10.0,
                is_disconnected=_never_disc,
                stmt_log=[],
                active_stmt={},
            )
            assert tourn_rbc is not None
            assert from_comp_rbc is False
            assert tourn_rbc["champion"] == "Matt Fitzpatrick"
            rbc_by_name = {g["name"]: g for g in tourn_rbc["_all_golfers"]}
            assert rbc_by_name["Matt Fitzpatrick"]["probability"] == 1.0
            assert rbc_by_name["Wrong Later Champ"]["probability"] == 0.0

            stored_fitz = (
                await db.execute(
                    select(FuturesOutcome.is_winner).where(
                        FuturesOutcome.id == m1_oid_by_name["Matt Fitzpatrick"]
                    )
                )
            ).scalar_one()
            assert stored_fitz is True


async def test_pg_masters_end_window_covers_sunday_and_tuesday_settlement_excluding_rbc(
    monkeypatch,
):
    """Real-PG Masters route test: aligned +77h end window keeps Sunday final round and Apr 14 settlement while blocking Apr 16-19 RBC Heritage contamination."""
    from httpx import ASGITransport, AsyncClient
    from app.main import app
    from app.services import get_db
    from app.utils.golf_blended_timeline import reset_timeline_cache_for_tests

    fake_schedule = [
        {
            "key": "masters",
            "name": "Masters Tournament",
            "start_date": "2027-04-08",
            "end_date": "2027-04-11",
            "status": "upcoming",
            "venue": "Augusta National",
        }
    ]

    async def _fake_sched():
        return fake_schedule

    monkeypatch.setattr(golf_route, "_get_golf_schedule", _fake_sched)
    monkeypatch.setattr(golf_route, "_get_datagolf_schedule", _fake_sched)

    async with _isolated_pg_schema(prob_not_null=True, include_market_tables=True) as session_factory:
        masters_start = datetime(2026, 4, 9, 12, 0, tzinfo=timezone.utc)
        masters_res = datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc)
        r3_sat = datetime(2026, 4, 12, 2, 45, tzinfo=timezone.utc)
        r4_sun_early = datetime(2026, 4, 12, 18, 0, tzinfo=timezone.utc)
        r4_sun_late = datetime(2026, 4, 12, 22, 30, tzinfo=timezone.utc)
        tue_settle = datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc)
        rbc_thu = datetime(2026, 4, 16, 16, 0, tzinfo=timezone.utc)
        rbc_sun = datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc)

        names = [
            "Rory McIlroy",
            "Cameron Young",
            "Scottie Scheffler",
            "Justin Rose",
            "Matt Fitzpatrick",
            *[f"Tour Entrant {i:02d}" for i in range(1, 51)],
        ]
        oid_by_name = {name: 95_000 + idx for idx, name in enumerate(names)}
        m_masters = FuturesMarket(
            id=9501,
            source="datagolf",
            external_id="datagolf:pga:14:win",
            name="Masters Tournament - Winner",
            llm_sport_category="golf",
            status="resolved",
            mutually_exclusive=True,
            market_type="field",
            commence_time=masters_start,
            resolution_date=masters_res,
            settled_at=rbc_sun,
            market_metadata={"leaderboard_updated_at": rbc_sun.isoformat()},
            outcomes=[
                FuturesOutcome(
                    id=oid_by_name[name],
                    external_id=f"dg:ms:{idx}",
                    name=name,
                    current_probability=1.0 if name == "Matt Fitzpatrick" else 0.0,
                    opening_probability=0.05,
                    is_winner=(name == "Matt Fitzpatrick"),
                    resolution_source="leaderboard",
                )
                for idx, name in enumerate(names)
            ],
        )

        snap_rows: list[dict] = []

        def _add_all(ts: datetime, dist: dict[str, float]) -> None:
            rem = max(0.0, 1.0 - sum(dist.values()))
            rest = [n for n in names if n not in dist]
            per = rem / max(1, len(rest))
            for name in names:
                snap_rows.append(
                    {
                        "outcome_id": oid_by_name[name],
                        "bookmaker": "datagolf_model",
                        "probability": dist.get(name, per),
                        "captured_at": ts,
                        "valid_until": ts + timedelta(hours=36),
                    }
                )

        _add_all(r3_sat, {"Cameron Young": 0.32, "Rory McIlroy": 0.31, "Scottie Scheffler": 0.12})
        _add_all(r4_sun_early, {"Rory McIlroy": 0.45, "Justin Rose": 0.25, "Cameron Young": 0.15})
        _add_all(r4_sun_late, {"Rory McIlroy": 0.78, "Justin Rose": 0.18, "Scottie Scheffler": 0.02})
        _add_all(tue_settle, {"Rory McIlroy": 1.0, "Justin Rose": 0.0, "Matt Fitzpatrick": 0.0})
        _add_all(rbc_thu, {"Matt Fitzpatrick": 0.45, "Scottie Scheffler": 0.20, "Rory McIlroy": 0.01})
        _add_all(rbc_sun, {"Matt Fitzpatrick": 1.0, "Rory McIlroy": 0.0})

        async with session_factory() as db:
            db.add(m_masters)
            await db.flush()
            await db.execute(FuturesOddsSnapshot.__table__.insert(), snap_rows)
            await db.commit()

        async def _override_db():
            async with session_factory() as db:
                yield db

        app.dependency_overrides[get_db] = _override_db
        try:
            reset_timeline_cache_for_tests()
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                r = await ac.get(
                    "/api/golf/tournaments/the-masters/probability-timeline",
                    params={"top": 20, "hours": 168, "range": "full"},
                )
                assert r.status_code == 200
                body = r.json()
                stamps = [datetime.fromisoformat(pt["timestamp"]) for pt in body["timeline"]]
                assert stamps
                # Covers Sunday final round AND Tuesday Apr 14 17:26Z real win reading, never Apr 16+ RBC Heritage.
                assert any(r4_sun_early <= ts <= datetime(2026, 4, 12, 23, 0, tzinfo=timezone.utc) for ts in stamps)
                assert any(datetime(2026, 4, 14, 17, 0, tzinfo=timezone.utc) <= ts <= datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc) for ts in stamps)
                assert all(ts <= datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc) for ts in stamps)
                last_pt = body["timeline"][-1]["outcomes"]
                assert last_pt.get("Rory McIlroy") == pytest.approx(1.0, abs=1e-3)
                assert last_pt.get("Matt Fitzpatrick", 0.0) <= 0.001
                out_meta = {o["name"]: o["current_probability"] for o in body["outcomes"]}
                assert out_meta.get("Rory McIlroy") == 1.0
                assert out_meta.get("Field") == 0.0
        finally:
            app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_pg_rsm_155_outcomes_15m_monday_finish_chunks_range_play(monkeypatch):
    """Guard for #14004 follow-up: 155-outcome Monday-finish tournament chunks range_play,
    uses range_pre for short pre-tee history, early-stops post-settlement Tue/Wed flatlines,
    and returns Monday finish Marco Penge 100% matching the unchunked oracle."""
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import select as sa_select
    from app.main import app
    from app.services import get_db
    from app.utils.golf_blended_timeline import (
        GOLF_TIMELINE_FINISHED_ANCHOR_COUNT,
        SnapshotReading,
        plan_range_play_chunks,
        reset_timeline_cache_for_tests,
    )

    U = timezone.utc
    names = [
        "Marco Penge",
        "Michael Thorbjornsen",
        "Rasmus Hojgaard",
        "Max Greyserman",
        "Brian Harman",
        *[f"RSM Entrant {i:03d}" for i in range(1, 151)],
    ]
    assert len(names) == 155

    rsm_sched = [
        {
            "key": "rsm_classic",
            "name": "The RSM Classic",
            "start_date": "2026-11-19",
            "end_date": "2026-11-22",
            "status": "completed",
            "venue": "Sea Island",
        }
    ]

    async def _sched():
        return rsm_sched

    monkeypatch.setattr(golf_route, "_get_golf_schedule", _sched)
    monkeypatch.setattr(golf_route, "_get_datagolf_schedule", _sched)

    async with _isolated_pg_schema(prob_not_null=True, include_market_tables=True) as session_factory:
        oid_by_name = {n: 99_000 + i for i, n in enumerate(names)}
        m_rsm = FuturesMarket(
            id=9901,
            source="kalshi",
            external_id="KXPGARSM-26",
            name="The RSM Classic Winner",
            llm_sport_category="golf",
            status="resolved",
            mutually_exclusive=True,
            market_type="field",
            commence_time=datetime(2026, 11, 16, 19, 20, 1, tzinfo=U),
            resolution_date=datetime(2026, 12, 6, 0, 0, tzinfo=U),
            outcomes=[
                FuturesOutcome(
                    id=oid_by_name[n],
                    external_id=f"KXPGARSM-26:{i}",
                    name=n,
                    current_probability=1.0 if n == "Marco Penge" else 0.0,
                    opening_probability=0.05 if i < 20 else 0.004,
                    is_winner=(n == "Marco Penge"),
                    resolution_source="leaderboard",
                )
                for i, n in enumerate(names)
            ],
        )

        # Anchor Monday finish snapshots + Tuesday/Wednesday repeated flatlines.
        # Filler ticks for all 155 outcomes at 15m across Thu Nov 19..Mon Nov 23 19:45Z
        # are generated via SQL generate_series right below for fast realistic seeding.
        pre_start = datetime(2026, 11, 16, 2, 0, tzinfo=U)
        play_start = datetime(2026, 11, 19, 0, 0, tzinfo=U)
        sun_night = datetime(2026, 11, 23, 4, 48, tzinfo=U)
        mon_finish = datetime(2026, 11, 23, 20, 0, tzinfo=U)
        cap_tue_wed = datetime(2026, 11, 25, 4, 0, tzinfo=U)

        explicit_rows: list[dict] = []

        def _add_tick(ts: datetime, dist: dict[str, float]) -> None:
            rem = max(0.0, 1.0 - sum(dist.values()))
            per = rem / max(1, len(names) - len(dist))
            for n in names:
                p = dist.get(n, per)
                explicit_rows.append(
                    {
                        "outcome_id": oid_by_name[n],
                        "bookmaker": "kalshi",
                        "probability": p,
                        "yes_bid": max(0.001, p - 0.01) if p > 0.005 else None,
                        "yes_ask": min(0.999, p + 0.01) if p > 0.005 else 0.02,
                        "captured_at": ts,
                        "valid_until": ts + timedelta(hours=48),
                    }
                )

        # Pre-tee Nov 16..18 (every 2h = 35 ticks)
        cur = pre_start
        while cur < play_start:
            _add_tick(
                cur,
                {
                    "Marco Penge": 0.055,
                    "Michael Thorbjornsen": 0.08,
                    "Rasmus Hojgaard": 0.07,
                    "Max Greyserman": 0.06,
                },
            )
            cur += timedelta(hours=2)

        # Monday finish progression + Tuesday/Wednesday repeated 100% flatline ticks
        _add_tick(
            sun_night,
            {
                "Michael Thorbjornsen": 0.315,
                "Rasmus Hojgaard": 0.215,
                "Max Greyserman": 0.14,
                "Marco Penge": 0.064,
            },
        )
        _add_tick(
            datetime(2026, 11, 23, 17, 33, tzinfo=U),
            {"Marco Penge": 0.42, "Michael Thorbjornsen": 0.28, "Rasmus Hojgaard": 0.12},
        )
        _add_tick(
            datetime(2026, 11, 23, 19, 30, tzinfo=U),
            {"Marco Penge": 0.83, "Michael Thorbjornsen": 0.09, "Rasmus Hojgaard": 0.03},
        )
        _add_tick(mon_finish, {"Marco Penge": 1.0, "Michael Thorbjornsen": 0.0, "Rasmus Hojgaard": 0.0, "Max Greyserman": 0.0, "Brian Harman": 0.0})
        # Override remainder strictly to 0.0 at/after mon_finish so settlement is clean
        for row in explicit_rows[-len(names) :]:
            is_winner = row["outcome_id"] == oid_by_name["Marco Penge"]
            row["probability"] = 1.0 if is_winner else 0.0
            row["yes_bid"] = 0.99 if is_winner else 0.0
            row["yes_ask"] = 1.0 if is_winner else 0.01

        for extra_h in (2, 8, 16, 24, 32):
            ts_flat = mon_finish + timedelta(hours=extra_h)
            if ts_flat <= cap_tue_wed:
                for n in names:
                    is_w = n == "Marco Penge"
                    explicit_rows.append(
                        {
                            "outcome_id": oid_by_name[n],
                            "bookmaker": "kalshi",
                            "probability": 1.0 if is_w else 0.0,
                            "yes_bid": 0.99 if is_w else 0.0,
                            "yes_ask": 1.0 if is_w else 0.01,
                            "captured_at": ts_flat,
                            "valid_until": ts_flat + timedelta(hours=48),
                        }
                    )

        base_fill_dist = {
            "Marco Penge": 0.09,
            "Michael Thorbjornsen": 0.24,
            "Rasmus Hojgaard": 0.18,
            "Max Greyserman": 0.12,
            "Brian Harman": 0.05,
        }
        base_fill_vals = [
            (
                oid_by_name[n],
                base_fill_dist.get(n, 0.0021),
                0.04 if n in base_fill_dist else 0.001,
                0.26 if n in base_fill_dist else 0.01,
            )
            for n in names
        ]
        for g in range(462):
            ts_tick = play_start + timedelta(minutes=15 * g)
            vu_tick = ts_tick + timedelta(hours=48)
            for oid, p_val, b_val, a_val in base_fill_vals:
                explicit_rows.append(
                    {
                        "outcome_id": oid,
                        "bookmaker": "kalshi",
                        "probability": p_val,
                        "yes_bid": b_val,
                        "yes_ask": a_val,
                        "captured_at": ts_tick,
                        "valid_until": vu_tick,
                    }
                )

        async with session_factory() as db:
            db.add(m_rsm)
            await db.flush()
            for off in range(0, len(explicit_rows), 5000):
                await db.execute(
                    FuturesOddsSnapshot.__table__.insert(),
                    explicit_rows[off : off + 5000],
                )
            await db.commit()

            # Load full snapshot set for oracle parity check later
            oracle_rows = (
                await db.execute(
                    sa_select(
                        FuturesOddsSnapshot.outcome_id,
                        FuturesOddsSnapshot.captured_at,
                        FuturesOddsSnapshot.valid_until,
                        FuturesOddsSnapshot.probability,
                        FuturesOddsSnapshot.yes_bid,
                        FuturesOddsSnapshot.yes_ask,
                    )
                    .where(
                        FuturesOddsSnapshot.outcome_id.in_(list(oid_by_name.values())),
                        FuturesOddsSnapshot.captured_at <= datetime(2026, 11, 25, 5, 0, tzinfo=U),
                    )
                    .order_by(FuturesOddsSnapshot.captured_at)
                )
            ).all()
            oracle_readings = [
                SnapshotReading(
                    outcome_id=int(r.outcome_id),
                    captured_at=r.captured_at if r.captured_at.tzinfo else r.captured_at.replace(tzinfo=U),
                    valid_until=(
                        r.valid_until if r.valid_until.tzinfo else r.valid_until.replace(tzinfo=U)
                    )
                    if r.valid_until is not None
                    else None,
                    probability=float(r.probability),
                    yes_bid=float(r.yes_bid) if r.yes_bid is not None else None,
                    yes_ask=float(r.yes_ask) if r.yes_ask is not None else None,
                )
                for r in oracle_rows
            ]

            async def _never_disconnected() -> bool:
                return False

            tourn, _, _ = await golf_route._resolve_timeline_tournament_fast(
                "the-rsm-classic",
                db,
                now=datetime(2026, 11, 30, 0, 0, tzinfo=U),
                deadline_mono=time.monotonic() + 20.0,
                is_disconnected=_never_disconnected,
                stmt_log=[],
                active_stmt={},
            )
            assert tourn is not None
            detached = [golf_route.detach_winner_market(m_rsm)]
            commence_dt = golf_route._resolve_golf_timeline_commence_dt(
                tourn, now=datetime(2026, 11, 30, 0, 0, tzinfo=U), is_completed=True
            )
            end_cap_dt, end_day_start = golf_route._resolve_golf_timeline_end_cap(
                tourn, detached, commence_dt=commence_dt, is_completed=True
            )
            assert commence_dt == datetime(2026, 11, 19, 0, 0, tzinfo=U)
            assert end_cap_dt == datetime(2026, 11, 25, 5, 0, tzinfo=U)
            assert end_day_start == datetime(2026, 11, 22, 0, 0, tzinfo=U)

            stmt_log: list[tuple[str, int | str, float]] = []
            anchor_eval_ats: list[datetime] = []
            anchor_readings: list[SnapshotReading] = []
            selected_drawn: list[int] = []
            precomputed_anchors: list = []
            golfers_list = list(tourn["_all_golfers"])

            def _select_drawn(a_ats, a_rds):
                peak_probs: dict[str, float] = {}
                golf_route.compute_golf_anchor_summaries(
                    "rsm_classic",
                    detached,
                    a_ats,
                    [],
                    a_rds,
                    [],
                    max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                    peak_probs_out=peak_probs,
                    peak_floor=commence_dt - timedelta(hours=24),
                )
                ranked = golf_route._rank_golfers_by_peak(golfers_list, peak_probs)
                sel_d, sel_r = golf_route.select_drawn_outcome_ids(
                    detached,
                    ranked,
                    top=20,
                    match_key_fn=golf_route._match_key,
                    is_team_side_fn=golf_route.is_team_side_name,
                    canonical_team_fn=golf_route.canonical_team_side_name,
                    is_prop_outcome_fn=golf_route.is_prop_outcome,
                )
                selected_drawn[:] = sel_d
                drawn_set = set(sel_d)
                precomputed_anchors[:] = golf_route.compute_golf_anchor_summaries(
                    "rsm_classic",
                    detached,
                    a_ats,
                    [r for r in a_rds if r.outcome_id in drawn_set],
                    [r for r in a_rds if r.outcome_id not in drawn_set],
                    sel_d,
                    max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                )
                return sel_d, sel_r

            readings, _ = await golf_route._load_golf_timeline_snapshots_pg(
                db,
                outcome_ids=[o.id for o in m_rsm.outcomes],
                now=datetime(2026, 11, 30, 0, 0, tzinfo=U),
                is_completed=True,
                hours=168,
                full_range=True,
                commence_dt=commence_dt,
                is_live=False,
                max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                deadline_mono=time.monotonic() + 20.0,
                is_disconnected=_never_disconnected,
                stmt_log=stmt_log,
                anchor_eval_ats_out=anchor_eval_ats,
                anchor_readings_out=anchor_readings,
                end_cap_dt=end_cap_dt,
                finished_select_drawn_fn=_select_drawn,
                anchor_count=GOLF_TIMELINE_FINISHED_ANCHOR_COUNT,
                end_day_start=end_day_start,
                outcome_market_id_map={o.id: m_rsm.id for o in m_rsm.outcomes},
                settled_winner_ids=[oid_by_name["Marco Penge"]],
            )

        stmt_names = [name for name, _, _ in stmt_log]
        # Fail if range_play reverts to a single full-window statement!
        assert "range_play" not in stmt_names
        range_play_stmts = [entry for entry in stmt_log if entry[0].startswith("range_play_")]
        total_planned_chunks = len(plan_range_play_chunks(commence_dt, cap_tue_wed, outcome_count=20))
        assert len(range_play_stmts) >= 4
        assert len(range_play_stmts) < total_planned_chunks  # early-stop skipped Tue/Wed flatline chunks
        assert all(int(row_cnt) <= 2_000 for _, row_cnt, _ in range_play_stmts)
        assert "range_pre" in stmt_names
        assert "probe_pre" not in stmt_names

        # Verify loaded readings match unchunked full-table oracle after trimmed route build
        plain_entry = {
            "key": "rsm_classic",
            "name": "The RSM Classic",
            "market_ids": [m_rsm.id],
            "market_sources": ["kalshi"],
            "golfers": list(tourn["golfers"]),
            "_all_golfers": list(tourn["_all_golfers"]),
        }
        eval_chunked = golf_route.prepare_golf_timeline_evaluator(
            "rsm_classic",
            detached,
            anchor_summaries=precomputed_anchors,
            drawn_outcome_ids=selected_drawn,
        )
        res_chunked = golf_route.build_golf_blended_timeline(
            "rsm_classic",
            detached,
            plain_entry,
            readings,
            evaluate_bucket=eval_chunked,
            match_key_fn=golf_route._match_key,
            top=20,
            hours=168,
            full_range=True,
            commence_time=commence_dt,
            is_live=False,
            max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
            now=datetime(2026, 11, 30, 0, 0, tzinfo=U),
            pass_eval_at=True,
            series_end_cap=end_cap_dt,
            rank_by_peak=True,
            trim_settled_after=end_day_start,
        )
        drawn_set = set(selected_drawn)
        res_drawn_oracle = golf_route.build_golf_blended_timeline(
            "rsm_classic",
            detached,
            plain_entry,
            [r for r in oracle_readings if r.outcome_id in drawn_set],
            evaluate_bucket=eval_chunked,
            match_key_fn=golf_route._match_key,
            top=20,
            hours=168,
            full_range=True,
            commence_time=commence_dt,
            is_live=False,
            max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
            now=datetime(2026, 11, 30, 0, 0, tzinfo=U),
            pass_eval_at=True,
            series_end_cap=end_cap_dt,
            rank_by_peak=True,
            trim_settled_after=end_day_start,
        )
        # Bit-for-bit parity between chunked+early-stop SQL loader and full unchunked drawn oracle
        assert res_chunked["timeline"] == res_drawn_oracle["timeline"]

        eval_oracle = golf_route.prepare_golf_timeline_evaluator("rsm_classic", detached)
        res_oracle = golf_route.build_golf_blended_timeline(
            "rsm_classic",
            detached,
            plain_entry,
            oracle_readings,
            evaluate_bucket=eval_oracle,
            match_key_fn=golf_route._match_key,
            top=20,
            hours=168,
            full_range=True,
            commence_time=commence_dt,
            is_live=False,
            max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
            now=datetime(2026, 11, 30, 0, 0, tzinfo=U),
            pass_eval_at=True,
            series_end_cap=end_cap_dt,
            rank_by_peak=True,
            trim_settled_after=end_day_start,
        )
        assert [p["timestamp"] for p in res_chunked["timeline"]] == [p["timestamp"] for p in res_oracle["timeline"]]
        for pt_c, pt_o in zip(res_chunked["timeline"], res_oracle["timeline"]):
            for k in set(pt_c["outcomes"]) | set(pt_o["outcomes"]):
                assert pt_c["outcomes"].get(k, 0.0) == pytest.approx(pt_o["outcomes"].get(k, 0.0), abs=0.01)

        # End-to-end HTTP route verification
        async def _override_db():
            async with session_factory() as db:
                yield db

        app.dependency_overrides[get_db] = _override_db
        try:
            reset_timeline_cache_for_tests()
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get(
                    "/api/golf/tournaments/the-rsm-classic/probability-timeline",
                    params={"top": 20, "hours": 168, "range": "full"},
                )
                assert resp.status_code == 200
                body = resp.json()
                tl = body["timeline"]
                assert tl
                assert tl[-1]["timestamp"] == "2026-11-23T20:00:00+00:00"
                assert tl[-1]["outcomes"]["Marco Penge"] == pytest.approx(1.0, abs=1e-3)
                assert all(pt["timestamp"] <= "2026-11-23T20:00:00+00:00" for pt in tl)
                out_meta = {o["name"]: o["current_probability"] for o in body["outcomes"]}
                assert out_meta["Marco Penge"] == 1.0
                assert out_meta["Field"] == 0.0
        finally:
            app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_pg_s4_99c_for_a_day_then_swing_then_win_matches_early_stop_off(monkeypatch):
    """Guard for Fable S4 on #14020: 99c on Sunday for 26h, late swing down to 55%/40%,
    then 100% win Monday 05:00Z + repeated flatlines. Must preserve the swing and win and
    equal the same build with early stop disabled."""
    from app.utils.golf_blended_timeline import (
        GOLF_TIMELINE_FINISHED_ANCHOR_COUNT,
        plan_range_play_chunks,
    )

    U = timezone.utc
    names = [
        "Scottie Scheffler",
        "Jon Rahm",
        "Rory McIlroy",
        *[f"Tour Entrant {i:02d}" for i in range(1, 48)],
    ]
    assert len(names) == 50

    sched = [
        {
            "key": "rsm_classic",
            "name": "The RSM Classic",
            "start_date": "2026-11-19",
            "end_date": "2026-11-22",
            "status": "completed",
            "venue": "Sea Island",
        }
    ]

    async def _sched():
        return sched

    monkeypatch.setattr(golf_route, "_get_golf_schedule", _sched)
    monkeypatch.setattr(golf_route, "_get_datagolf_schedule", _sched)

    async with _isolated_pg_schema(prob_not_null=True, include_market_tables=True) as session_factory:
        oid_by_name = {n: 99_500 + i for i, n in enumerate(names)}
        m_s4 = FuturesMarket(
            id=9951,
            source="kalshi",
            external_id="KXPGARSM-S4-26",
            name="The RSM Classic Winner",
            llm_sport_category="golf",
            status="resolved",
            mutually_exclusive=True,
            market_type="field",
            commence_time=datetime(2026, 11, 19, 0, 0, tzinfo=U),
            resolution_date=datetime(2026, 12, 6, 0, 0, tzinfo=U),
            outcomes=[
                FuturesOutcome(
                    id=oid_by_name[n],
                    external_id=f"KXPGARSM-S4-26:{i}",
                    name=n,
                    current_probability=1.0 if n == "Scottie Scheffler" else 0.0,
                    opening_probability=0.10 if i < 5 else 0.005,
                    is_winner=(n == "Scottie Scheffler"),
                    resolution_source="leaderboard",
                )
                for i, n in enumerate(names)
            ],
        )

        # Thu Nov 19 00:00Z .. Sat Nov 21 23:45Z (72h * 4 = 288 ticks)
        # Sun Nov 22 00:00Z .. Mon Nov 23 01:45Z (26h * 4 = 104 ticks): 99c/1c live
        # Mon Nov 23 02:00Z .. Mon Nov 23 04:45Z (3h * 4 = 12 ticks): late swing 55%/40%
        # Mon Nov 23 05:00Z: result (Scottie Scheffler 1.0, all others 0.0)
        # Tue/Wed repeated 1.0/0.0 flatline ticks
        play_start = datetime(2026, 11, 19, 0, 0, tzinfo=U)
        sun_start = datetime(2026, 11, 22, 0, 0, tzinfo=U)
        swing_start = datetime(2026, 11, 23, 2, 0, tzinfo=U)
        win_ts = datetime(2026, 11, 23, 5, 0, tzinfo=U)
        rows: list[dict] = []

        def _append_tick(ts: datetime, dist: dict[str, float], *, bid_ask_live: bool = True) -> None:
            rem = max(0.0, 1.0 - sum(dist.values()))
            rem_n = len(names) - len(dist)
            per = rem / max(1, rem_n)
            for n in names:
                p = dist.get(n, per)
                rows.append(
                    {
                        "outcome_id": oid_by_name[n],
                        "bookmaker": "kalshi",
                        "probability": p,
                        "yes_bid": (
                            max(0.001, round(p - 0.005, 4))
                            if bid_ask_live and p > 0
                            else (1.0 if p == 1.0 else 0.0)
                        ),
                        "yes_ask": (min(0.999, round(p + 0.005, 4)) if bid_ask_live and p < 1.0 else (1.0 if p == 1.0 else 0.01)),
                        "captured_at": ts,
                        "valid_until": ts + timedelta(hours=48),
                    }
                )

        # Hourly during Thu-Sat (keeps fixture fast while still exercising 24h Thu/Fri/Sat chunks at full density around Sun/Mon)
        # Wait: seed 15m everywhere to match S4's exact 405-point shape! 50 outcomes * 405 ticks = 20,250 rows (~0.8s).
        for step_idx in range(288):
            _append_tick(
                play_start + timedelta(minutes=15 * step_idx),
                {"Scottie Scheffler": 0.42, "Jon Rahm": 0.25, "Rory McIlroy": 0.12},
            )
        for step_idx in range(104):
            _append_tick(
                sun_start + timedelta(minutes=15 * step_idx),
                {"Scottie Scheffler": 0.99, "Jon Rahm": 0.005, "Rory McIlroy": 0.002},
            )
        for step_idx in range(12):
            _append_tick(
                swing_start + timedelta(minutes=15 * step_idx),
                {"Scottie Scheffler": 0.55, "Jon Rahm": 0.40, "Rory McIlroy": 0.02},
            )
        _append_tick(win_ts, {"Scottie Scheffler": 1.0, **{n: 0.0 for n in names[1:]}}, bid_ask_live=False)
        for extra_h in (6, 12, 24, 36, 48):
            _append_tick(
                win_ts + timedelta(hours=extra_h),
                {"Scottie Scheffler": 1.0, **{n: 0.0 for n in names[1:]}},
                bid_ask_live=False,
            )

        async with session_factory() as db:
            db.add(m_s4)
            await db.flush()
            for off in range(0, len(rows), 5000):
                await db.execute(FuturesOddsSnapshot.__table__.insert(), rows[off : off + 5000])
            await db.commit()

            async def _never_disconnected() -> bool:
                return False

            tourn, _, _ = await golf_route._resolve_timeline_tournament_fast(
                "the-rsm-classic",
                db,
                now=datetime(2026, 11, 30, 0, 0, tzinfo=U),
                deadline_mono=time.monotonic() + 20.0,
                is_disconnected=_never_disconnected,
                stmt_log=[],
                active_stmt={},
            )
            assert tourn is not None
            detached = [golf_route.detach_winner_market(m_s4)]
            commence_dt = golf_route._resolve_golf_timeline_commence_dt(
                tourn, now=datetime(2026, 11, 30, 0, 0, tzinfo=U), is_completed=True
            )
            end_cap_dt, end_day_start = golf_route._resolve_golf_timeline_end_cap(
                tourn, detached, commence_dt=commence_dt, is_completed=True
            )
            assert end_day_start == datetime(2026, 11, 22, 0, 0, tzinfo=U)

            def _build_from_loader(*, with_early_stop: bool):
                stmt_log: list[tuple[str, int | str, float]] = []
                anchor_eval_ats: list[datetime] = []
                anchor_readings: list[SnapshotReading] = []
                selected_drawn: list[int] = []
                precomputed_anchors: list = []
                golfers_list = list(tourn["_all_golfers"])

                def _select_drawn(a_ats, a_rds):
                    peak_probs: dict[str, float] = {}
                    golf_route.compute_golf_anchor_summaries(
                        "rsm_classic",
                        detached,
                        a_ats,
                        [],
                        a_rds,
                        [],
                        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                        peak_probs_out=peak_probs,
                        peak_floor=commence_dt - timedelta(hours=24),
                    )
                    ranked = golf_route._rank_golfers_by_peak(golfers_list, peak_probs)
                    sel_d, sel_r = golf_route.select_drawn_outcome_ids(
                        detached,
                        ranked,
                        top=20,
                        match_key_fn=golf_route._match_key,
                        is_team_side_fn=golf_route.is_team_side_name,
                        canonical_team_fn=golf_route.canonical_team_side_name,
                        is_prop_outcome_fn=golf_route.is_prop_outcome,
                    )
                    selected_drawn[:] = sel_d
                    drawn_set = set(sel_d)
                    precomputed_anchors[:] = golf_route.compute_golf_anchor_summaries(
                        "rsm_classic",
                        detached,
                        a_ats,
                        [r for r in a_rds if r.outcome_id in drawn_set],
                        [r for r in a_rds if r.outcome_id not in drawn_set],
                        sel_d,
                        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                    )
                    return sel_d, sel_r

                async def _run():
                    rds, _ = await golf_route._load_golf_timeline_snapshots_pg(
                        db,
                        outcome_ids=[o.id for o in m_s4.outcomes],
                        now=datetime(2026, 11, 30, 0, 0, tzinfo=U),
                        is_completed=True,
                        hours=168,
                        full_range=True,
                        commence_dt=commence_dt,
                        is_live=False,
                        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                        deadline_mono=time.monotonic() + 20.0,
                        is_disconnected=_never_disconnected,
                        stmt_log=stmt_log,
                        anchor_eval_ats_out=anchor_eval_ats,
                        anchor_readings_out=anchor_readings,
                        end_cap_dt=end_cap_dt,
                        finished_select_drawn_fn=_select_drawn,
                        anchor_count=GOLF_TIMELINE_FINISHED_ANCHOR_COUNT,
                        end_day_start=end_day_start if with_early_stop else None,
                        outcome_market_id_map={o.id: m_s4.id for o in m_s4.outcomes},
                        settled_winner_ids=[oid_by_name["Scottie Scheffler"]],
                    )
                    plain_entry = {
                        "key": "rsm_classic",
                        "name": "The RSM Classic",
                        "market_ids": [m_s4.id],
                        "market_sources": ["kalshi"],
                        "golfers": list(tourn["golfers"]),
                        "_all_golfers": list(tourn["_all_golfers"]),
                    }
                    ev = golf_route.prepare_golf_timeline_evaluator(
                        "rsm_classic",
                        detached,
                        anchor_summaries=precomputed_anchors,
                        drawn_outcome_ids=selected_drawn,
                    )
                    tl_payload = golf_route.build_golf_blended_timeline(
                        "rsm_classic",
                        detached,
                        plain_entry,
                        rds,
                        evaluate_bucket=ev,
                        match_key_fn=golf_route._match_key,
                        top=20,
                        hours=168,
                        full_range=True,
                        commence_time=commence_dt,
                        is_live=False,
                        max_reading_age=golf_route.PREGAME_READING_MAX_AGE,
                        now=datetime(2026, 11, 30, 0, 0, tzinfo=U),
                        pass_eval_at=True,
                        series_end_cap=end_cap_dt,
                        rank_by_peak=True,
                        trim_settled_after=end_day_start,
                    )
                    return stmt_log, tl_payload

                return _run()

            stmts_early, res_early = await _build_from_loader(with_early_stop=True)
            stmts_off, res_off = await _build_from_loader(with_early_stop=False)

        assert res_early["timeline"] == res_off["timeline"]
        tl = res_early["timeline"]
        assert len(tl) == 405
        assert tl[-1]["timestamp"] == "2026-11-23T05:00:00+00:00"
        assert tl[-1]["outcomes"]["Scottie Scheffler"] == pytest.approx(1.0, abs=1e-4)
        assert tl[-1]["outcomes"]["Jon Rahm"] == pytest.approx(0.0, abs=1e-4)

        swing_pts = [
            pt
            for pt in tl
            if "2026-11-23T02:00:00" <= pt["timestamp"][:19] <= "2026-11-23T04:45:00"
        ]
        assert len(swing_pts) == 12
        assert min(pt["outcomes"]["Scottie Scheffler"] for pt in swing_pts) < 0.60
        assert max(pt["outcomes"]["Jon Rahm"] for pt in swing_pts) > 0.35

        # Early-stop still skips Tue/Wed post-settlement flatlines (chunks after Mon 05:00Z win)
        early_play_chunks = [s for s in stmts_early if s[0].startswith("range_play_")]
        off_play_chunks = [s for s in stmts_off if s[0].startswith("range_play_")]
        planned_total = len(plan_range_play_chunks(play_start, win_ts + timedelta(hours=48), outcome_count=20))
        assert len(early_play_chunks) < len(off_play_chunks) == planned_total


_FABLE_NAMES = [
    "Rory McIlroy",
    "Cameron Young",
    "Scottie Scheffler",
    "Justin Rose",
    "Jon Rahm",
    "Matt Fitzpatrick",
    *[f"Tour Entrant {i:02d}" for i in range(1, 51)],
]


def _fable_market(
    mid: int,
    base_oid: int,
    *,
    source: str,
    ext: str,
    name: str,
    commence: datetime,
    resolution: datetime,
    winner: str,
):
    oid_map = {n: base_oid + i for i, n in enumerate(_FABLE_NAMES)}
    mkt = FuturesMarket(
        id=mid,
        source=source,
        external_id=ext,
        name=name,
        llm_sport_category="golf",
        status="resolved",
        mutually_exclusive=True,
        market_type="field",
        commence_time=commence,
        resolution_date=resolution,
        outcomes=[
            FuturesOutcome(
                id=oid_map[n],
                external_id=f"{ext}:{i}",
                name=n,
                current_probability=1.0 if n == winner else 0.0,
                opening_probability=0.05,
                is_winner=(n == winner),
                resolution_source="leaderboard",
            )
            for i, n in enumerate(_FABLE_NAMES)
        ],
    )
    return mkt, oid_map


def _fable_rows(
    oid_map: dict[str, int],
    bookmaker: str,
    ts: datetime,
    dist: dict[str, float],
    *,
    valid_h: int = 36,
) -> list[dict]:
    rem = max(0.0, 1.0 - sum(dist.values()))
    rest = [n for n in _FABLE_NAMES if n not in dist]
    per = rem / max(1, len(rest))
    return [
        {
            "outcome_id": oid_map[n],
            "bookmaker": bookmaker,
            "probability": dist.get(n, per),
            "captured_at": ts,
            "valid_until": ts + timedelta(hours=valid_h),
        }
        for n in _FABLE_NAMES
    ]


async def _call_fable_chart(monkeypatch, session_factory, slug: str, schedule: list[dict]):
    from httpx import ASGITransport, AsyncClient
    from app.main import app
    from app.services import get_db
    from app.utils.golf_blended_timeline import reset_timeline_cache_for_tests

    async def _sched():
        return schedule

    monkeypatch.setattr(golf_route, "_get_golf_schedule", _sched)
    monkeypatch.setattr(golf_route, "_get_datagolf_schedule", _sched)

    async def _override_db():
        async with session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = _override_db
    try:
        reset_timeline_cache_for_tests()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            return await ac.get(
                f"/api/golf/tournaments/{slug}/probability-timeline",
                params={"top": 20, "hours": 168, "range": "full"},
            )
    finally:
        app.dependency_overrides.pop(get_db, None)


_MASTERS_SCHED_2027 = [
    {
        "key": "masters",
        "name": "Masters Tournament",
        "start_date": "2027-04-08",
        "end_date": "2027-04-11",
        "status": "upcoming",
        "venue": "Augusta National",
    }
]


async def test_pg_s1_masters_saturday_pre_tournament_step_back_excluded_and_win_preserved(monkeypatch):
    """Fable S1 (real PG route): Masters Saturday night 02:45Z pre-tournament step-back is excluded while Sunday/Monday gap & Tuesday 17:15Z win stay."""
    u = timezone.utc
    async with _isolated_pg_schema(prob_not_null=True, include_market_tables=True) as sf:
        m, oid = _fable_market(
            9601,
            96_000,
            source="datagolf",
            ext="datagolf:pga:14:win",
            name="Masters Tournament - Winner",
            commence=datetime(2026, 4, 9, tzinfo=u),
            resolution=datetime(2026, 4, 12, tzinfo=u),
            winner="Matt Fitzpatrick",
        )
        rows = []
        for h, d in [
            (datetime(2026, 4, 10, 22, 0, tzinfo=u), {"Scottie Scheffler": 0.2, "Rory McIlroy": 0.15}),
            (datetime(2026, 4, 11, 22, 30, tzinfo=u), {"Rory McIlroy": 0.41, "Cameron Young": 0.30}),
            (datetime(2026, 4, 12, 1, 45, tzinfo=u), {"Cameron Young": 0.32, "Rory McIlroy": 0.32}),
            (datetime(2026, 4, 12, 2, 45, tzinfo=u), {"Scottie Scheffler": 0.12, "Jon Rahm": 0.07, "Rory McIlroy": 0.06}),
            (datetime(2026, 4, 14, 17, 26, tzinfo=u), {"Rory McIlroy": 1.0, "Cameron Young": 0.0}),
            (datetime(2026, 4, 16, 16, 0, tzinfo=u), {"Matt Fitzpatrick": 0.45, "Scottie Scheffler": 0.2, "Rory McIlroy": 0.01}),
            (datetime(2026, 4, 19, 22, 22, tzinfo=u), {"Matt Fitzpatrick": 1.0, "Rory McIlroy": 0.0}),
        ]:
            rows += _fable_rows(oid, "datagolf_model", h, d)
        async with sf() as db:
            db.add(m)
            await db.flush()
            await db.execute(FuturesOddsSnapshot.__table__.insert(), rows)
            await db.commit()

        r = await _call_fable_chart(monkeypatch, sf, "the-masters", _MASTERS_SCHED_2027)
        assert r.status_code == 200
        body = r.json()
        legend = {o["name"]: o["current_probability"] for o in body["outcomes"] if o["name"] != "Field"}
        assert legend.get("Rory McIlroy") == pytest.approx(1.0)
        tl = body["timeline"]
        stamps = [pt["timestamp"][:16] for pt in tl]
        assert "2026-04-12T02:45" not in stamps
        assert stamps[-2] == "2026-04-12T01:45"
        assert stamps[-1] == "2026-04-14T17:15"
        assert tl[-1]["outcomes"]["Rory McIlroy"] == pytest.approx(1.0, abs=1e-4)
        assert not [s for s in stamps if "2026-04-12T03" <= s < "2026-04-14T17"]
        assert not any(s > "2026-04-15T05:00" for s in stamps)


async def test_pg_s2_monday_tuesday_next_week_rewrite_inside_wider_window_excluded(monkeypatch):
    """Fable S2 (real PG route): Monday/Tuesday next-week pre-tournament rewrites inside +77h without a win reading are excluded."""
    u = timezone.utc
    async with _isolated_pg_schema(prob_not_null=True, include_market_tables=True) as sf:
        m, oid = _fable_market(
            9602,
            97_000,
            source="datagolf",
            ext="datagolf:pga:14:win",
            name="Masters Tournament - Winner",
            commence=datetime(2026, 4, 9, tzinfo=u),
            resolution=datetime(2026, 4, 12, tzinfo=u),
            winner="Rory McIlroy",
        )
        rows = []
        for h, d in [
            (datetime(2026, 4, 11, 22, 30, tzinfo=u), {"Rory McIlroy": 0.41, "Cameron Young": 0.30}),
            (datetime(2026, 4, 12, 18, 0, tzinfo=u), {"Rory McIlroy": 0.45, "Justin Rose": 0.25}),
            (datetime(2026, 4, 12, 22, 30, tzinfo=u), {"Rory McIlroy": 0.78, "Justin Rose": 0.18}),
            (datetime(2026, 4, 13, 15, 0, tzinfo=u), {"Scottie Scheffler": 0.14, "Matt Fitzpatrick": 0.06, "Rory McIlroy": 0.01}),
            (datetime(2026, 4, 14, 15, 0, tzinfo=u), {"Scottie Scheffler": 0.15, "Matt Fitzpatrick": 0.06, "Rory McIlroy": 0.01}),
        ]:
            rows += _fable_rows(oid, "datagolf_model", h, d)
        async with sf() as db:
            db.add(m)
            await db.flush()
            await db.execute(FuturesOddsSnapshot.__table__.insert(), rows)
            await db.commit()

        r = await _call_fable_chart(monkeypatch, sf, "the-masters", _MASTERS_SCHED_2027)
        assert r.status_code == 200
        body = r.json()
        legend = {o["name"]: o["current_probability"] for o in body["outcomes"] if o["name"] != "Field"}
        assert legend.get("Rory McIlroy") == pytest.approx(1.0)
        tl = body["timeline"]
        stamps = [pt["timestamp"][:16] for pt in tl]
        assert stamps == ["2026-04-11T22:30", "2026-04-12T18:00", "2026-04-12T22:30"]
        assert tl[-1]["outcomes"]["Rory McIlroy"] >= 0.75
        assert tl[-1]["outcomes"]["Justin Rose"] >= 0.15


async def test_pg_s3_rsm_monday_finish_market_end_two_weeks_later_kills_b6(monkeypatch):
    """Fable S3 / #14004 follow-up B6 (real PG route): schedule end_date tightens market resolution_date two weeks later so Monday finish is kept and two-day 100% tail trims cleanly."""
    u = timezone.utc
    sched = [
        {
            "key": "rsm_classic",
            "name": "The RSM Classic",
            "start_date": "2026-11-19",
            "end_date": "2026-11-22",
            "status": "completed",
            "venue": "Sea Island",
        }
    ]
    async with _isolated_pg_schema(prob_not_null=True, include_market_tables=True) as sf:
        m, oid = _fable_market(
            9603,
            98_000,
            source="kalshi",
            ext="KXPGARSM-26",
            name="The RSM Classic Winner",
            commence=datetime(2026, 11, 16, 19, 20, 1, tzinfo=u),
            resolution=datetime(2026, 12, 6, tzinfo=u),
            winner="Cameron Young",
        )
        pts = [
            (datetime(2026, 11, 22, 20, 0, tzinfo=u), {"Rory McIlroy": 0.30, "Justin Rose": 0.22}),
            (datetime(2026, 11, 23, 4, 45, tzinfo=u), {"Rory McIlroy": 0.315, "Justin Rose": 0.215}),
            (datetime(2026, 11, 23, 16, 0, tzinfo=u), {"Cameron Young": 0.40, "Rory McIlroy": 0.20}),
            (datetime(2026, 11, 23, 19, 30, tzinfo=u), {"Cameron Young": 0.83, "Rory McIlroy": 0.05}),
            (datetime(2026, 11, 23, 20, 0, tzinfo=u), {"Cameron Young": 1.0}),
        ]
        pts += [
            (datetime(2026, 11, 23, 20, 0, tzinfo=u) + timedelta(hours=6 * k), {"Cameron Young": 1.0})
            for k in range(1, 9)
        ]
        rows = []
        for h, d in pts:
            dd = dict(d)
            if dd.get("Cameron Young") == 1.0:
                dd.update({n: 0.0 for n in _FABLE_NAMES if n != "Cameron Young"})
            rows += _fable_rows(oid, "kalshi", h, dd)
        async with sf() as db:
            db.add(m)
            await db.flush()
            await db.execute(FuturesOddsSnapshot.__table__.insert(), rows)
            await db.commit()

        r = await _call_fable_chart(monkeypatch, sf, "the-rsm-classic", sched)
        assert r.status_code == 200
        tl = r.json()["timeline"]
        assert len(tl) == 5
        assert tl[-1]["timestamp"] == "2026-11-23T20:00:00+00:00"
        assert tl[-1]["outcomes"]["Cameron Young"] == pytest.approx(1.0, abs=1e-4)


async def test_pg_fable_56_player_sunday_collapse_preserved_through_route(monkeypatch):
    """PR #14026 Fable CHANGES (real PG route): 56-player 8-batch Sunday collapse (60% -> 8x 16% -> 45% -> 100%) stays intact."""
    u = timezone.utc
    async with _isolated_pg_schema(prob_not_null=True, include_market_tables=True) as sf:
        m, oid = _fable_market(
            9604,
            99_000,
            source="datagolf",
            ext="datagolf:pga:14:win",
            name="Masters Tournament - Winner",
            commence=datetime(2026, 4, 9, 12, 0, tzinfo=u),
            resolution=datetime(2026, 4, 12, 0, 0, tzinfo=u),
            winner="Scottie Scheffler",
        )
        bunched = {
            "Rory McIlroy": 0.16,
            "Scottie Scheffler": 0.13,
            "Jon Rahm": 0.11,
            "Xander Schauffele": 0.05,
            "Sam Burns": 0.05,
        }
        pts: list[tuple[datetime, dict[str, float]]] = [
            (
                datetime(2026, 4, 8, 12, 0, tzinfo=u),
                {"Scottie Scheffler": 0.14, "Rory McIlroy": 0.08, "Jon Rahm": 0.07},
            ),
            (
                datetime(2026, 4, 12, 18, 0, tzinfo=u),
                {"Rory McIlroy": 0.60, "Scottie Scheffler": 0.15, "Jon Rahm": 0.08},
            ),
        ]
        for step in range(8):
            pts.append(
                (datetime(2026, 4, 12, 20, 0, tzinfo=u) + timedelta(minutes=15 * step), bunched)
            )
        pts.append(
            (
                datetime(2026, 4, 12, 22, 0, tzinfo=u),
                {"Scottie Scheffler": 0.45, "Rory McIlroy": 0.14, "Jon Rahm": 0.11},
            )
        )
        pts.append(
            (
                datetime(2026, 4, 13, 0, 15, tzinfo=u),
                {"Scottie Scheffler": 1.0, **{n: 0.0 for n in _FABLE_NAMES if n != "Scottie Scheffler"}},
            )
        )
        rows = []
        for h, d in pts:
            rows += _fable_rows(oid, "datagolf_live", h, d)
        async with sf() as db:
            db.add(m)
            await db.flush()
            await db.execute(FuturesOddsSnapshot.__table__.insert(), rows)
            await db.commit()

        r = await _call_fable_chart(monkeypatch, sf, "the-masters", _MASTERS_SCHED_2027)
        assert r.status_code == 200
        tl = r.json()["timeline"]
        by_ts = {pt["timestamp"][:16]: pt["outcomes"] for pt in tl}
        for step in range(8):
            stamp = (datetime(2026, 4, 12, 20, 0, tzinfo=u) + timedelta(minutes=15 * step)).strftime(
                "%Y-%m-%dT%H:%M"
            )
            assert stamp in by_ts, f"Collapsed Sunday live bucket {stamp} was wrongly dropped"
            assert by_ts[stamp]["Rory McIlroy"] == pytest.approx(0.16, abs=0.02)
            assert by_ts[stamp]["Scottie Scheffler"] == pytest.approx(0.13, abs=0.02)
        assert by_ts["2026-04-12T22:00"]["Scottie Scheffler"] >= 0.42
        assert tl[-1]["outcomes"]["Scottie Scheffler"] == pytest.approx(1.0, abs=1e-4)






