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
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.routes import golf as golf_route
from app.utils.golf_blended_timeline import (
    GOLF_TIMELINE_MAX_BUCKETS,
    GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS,
    GolfTimelineAbortedError,
    SnapshotReading,
    build_golf_blended_timeline,
    resolve_timeline_window_bounds,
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
async def _isolated_pg_schema():
    assert DB_URL
    sa_url = _sa_asyncpg_url(DB_URL)
    raw_url = _raw_pg_url(DB_URL)
    schema = f"golf_tl_13426_{uuid.uuid4().hex[:12]}"

    conn = await asyncpg.connect(raw_url)
    try:
        await conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        await conn.execute(f"CREATE SCHEMA {schema}")
        await conn.execute(f"SET search_path TO {schema}")
        await conn.execute(
            """
            CREATE TABLE futures_odds_snapshots (
                id SERIAL PRIMARY KEY,
                outcome_id INTEGER NOT NULL,
                bookmaker VARCHAR(50) NOT NULL,
                probability NUMERIC(7,6) NULL,
                american_odds INTEGER NULL,
                yes_bid NUMERIC(5,4) NULL,
                yes_ask NUMERIC(5,4) NULL,
                last_price NUMERIC(5,4) NULL,
                captured_at TIMESTAMPTZ NOT NULL DEFAULT now(),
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


async def _seed_rows(db: AsyncSession, rows: list[tuple[int, str, float | None, float | None, float | None, datetime, datetime | None]]) -> None:
    if not rows:
        return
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

    seed_tuples: list[tuple[int, str, float | None, float | None, float | None, datetime, datetime | None]] = []
    raw_readings: list[SnapshotReading] = []

    def _add(oid: int, bk: str, ts: datetime, prob: float | None, valid_until: datetime | None) -> None:
        bid = round(max(0.01, prob - 0.01), 4) if (bk == "kalshi" and prob is not None) else None
        ask = round(min(0.99, prob + 0.01), 4) if (bk == "kalshi" and prob is not None) else None
        seed_tuples.append((oid, bk, prob, bid, ask, ts, valid_until))
        if prob is not None:
            raw_readings.append(SnapshotReading(oid, ts, valid_until, prob, bid, ask))

    all_outs = [(o, "datagolf") for o in dg_outs] + [(o, "kalshi") for o in kal_outs]
    base_probs = [p for _, p in names] * 2

    # Valid carry-in straddling carry_in_floor + newer NULL-probability row before cutoff for outcome 0;
    # expired carry-in before carry_in_floor for outcome 1.
    _add(
        all_outs[0][0].id,
        "datagolf",
        cutoff - timedelta(hours=52),
        0.37,
        carry_in_floor + timedelta(minutes=3),
    )
    _add(
        all_outs[0][0].id,
        "datagolf",
        cutoff - timedelta(minutes=20),
        None,
        cutoff + timedelta(hours=4),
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
        # Post-finish NULL row must not move read_anchor or enter timeline
        _add(out.id, bk, finish + timedelta(minutes=5), None, finish + timedelta(hours=2))

    pre_decoy_base = commence - timedelta(days=15)
    post_decoy_base = finish + timedelta(minutes=10)
    decoy_rows: list[tuple[int, str, float | None, float | None, float | None, datetime, datetime | None]] = [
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

    async with _isolated_pg_schema() as session_factory:
        async with session_factory() as db:
            await _seed_rows(db, seed_tuples + decoy_rows)
            await db.commit()

        async with session_factory() as db:
            await db.execute(text("ANALYZE futures_odds_snapshots"))
            outcome_ids = [o.id for o, _ in all_outs]
            window_floor = finish - timedelta(hours=hours)
            first_in_win = min(
                s.captured_at for s in raw_readings if window_floor <= s.captured_at <= finish
            )
            calc_cutoff, _ah, play_start, calc_play_boundary, pre_step, _us = (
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

            explain_queries = [
                (golf_route._TIMELINE_LATEST_SQL.text, {"outcome_ids": outcome_ids}),
                (
                    golf_route._TIMELINE_FIRST_SQL.text,
                    {"outcome_ids": outcome_ids, "window_floor": window_floor, "read_anchor": finish},
                ),
                (
                    golf_route._TIMELINE_CARRY_IN_SQL.text,
                    {
                        "outcome_ids": outcome_ids,
                        "cutoff": calc_cutoff,
                        "carry_in_floor": calc_cutoff - golf_route.PREGAME_READING_MAX_AGE,
                    },
                ),
                (
                    golf_route._TIMELINE_BUCKETED_LT_SQL.text,
                    {
                        "outcome_ids": outcome_ids,
                        "win_start": calc_cutoff,
                        "win_end": calc_play_boundary,
                        "step_s": int(pre_step),
                        "max_rows": 100000,
                    },
                ),
                (
                    golf_route._TIMELINE_BUCKETED_LE_SQL.text,
                    {
                        "outcome_ids": outcome_ids,
                        "win_start": play_start,
                        "win_end": finish,
                        "step_s": 900,
                        "max_rows": 100000,
                    },
                ),
            ]
            for sql_str, params in explain_queries:
                plan_lines = [
                    r[0]
                    for r in (await db.execute(text(f"EXPLAIN {sql_str}"), params)).all()
                ]
                plan_text = "\n".join(plan_lines)
                assert "idx_fos_outcome_captured" in plan_text, plan_text
                assert "Seq Scan" not in plan_text, plan_text
                assert "ix_futures_odds_snapshots_captured_at" not in plan_text, plan_text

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
    """Carry-in keeps valid rows under newer NULLs and drops expired rows strictly before carry_in_floor."""
    commence = datetime(2031, 5, 8, 12, 0, tzinfo=timezone.utc)
    finish = commence + timedelta(hours=4)
    cutoff = finish - timedelta(hours=24)
    carry_in_floor = cutoff - golf_route.PREGAME_READING_MAX_AGE

    rows = [
        # Outcome 401: valid carry-in + newer pre-cutoff NULL probability + later in-window row
        (401, "datagolf", 0.51, None, None, cutoff - timedelta(hours=50), carry_in_floor + timedelta(minutes=5)),
        (401, "datagolf", None, None, None, cutoff - timedelta(hours=1), cutoff + timedelta(hours=1)),
        (401, "datagolf", 0.55, None, None, finish, finish + timedelta(hours=1)),
        # Outcome 402: expired carry-in + later in-window row
        (402, "datagolf", 0.31, None, None, cutoff - timedelta(hours=60), carry_in_floor - timedelta(minutes=5)),
        (402, "datagolf", 0.30, None, None, finish, finish + timedelta(hours=1)),
        # Outcome 403: normal in-window rows
        (403, "datagolf", 0.18, None, None, cutoff + timedelta(hours=2), finish + timedelta(hours=1)),
        (403, "datagolf", 0.15, None, None, finish, finish + timedelta(hours=1)),
    ]

    async with _isolated_pg_schema() as session_factory:
        async with session_factory() as db:
            await _seed_rows(db, rows)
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
