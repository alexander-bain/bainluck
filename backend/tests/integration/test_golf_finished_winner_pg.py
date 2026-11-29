"""#13426 — Real-PostgreSQL verification for finished-golf-winner reconciliation & index plans.

Runs against ``SEARCH_TEST_DATABASE_URL`` (auto-skips on SQLite shards when
``SEARCH_TEST_DATABASE_URL`` is unset, identical to
``test_golf_blended_timeline_13426_pg.py``). Verifies:

* Real PostgreSQL execution of ``_FINISHED_WINNER_PROBE_SQL`` and
  ``_FINISHED_FIELD_PRE_END_SQL`` with ``unnest(CAST(:outcome_ids AS integer[]))``
  and nullable ``captured_at`` (including ``NULL`` ``captured_at`` rows).
* End-to-end ``get_golf_tournament(slug="the-masters", ...)`` recovery of Rory
  McIlroy without modifying any stored DB rows.
* ``EXPLAIN (ANALYZE, BUFFERS)`` plans for both queries use
  ``ix_futures_odds_snapshots_outcome_bookmaker_captured`` with zero
  ``Seq Scan on futures_odds_snapshots`` and zero ``Sort``.
"""

from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import asyncpg
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.models import Base, FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
from app.routes import golf as golf_route

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.skipif(
        not DB_URL,
        reason="set SEARCH_TEST_DATABASE_URL to run #13426 real-Postgres finished-winner gates",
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


@asynccontextmanager
async def _isolated_pg_schema():
    assert DB_URL
    sa_url = _sa_asyncpg_url(DB_URL)
    raw_url = _raw_pg_url(DB_URL)
    schema = f"golf_fw_13426_{uuid.uuid4().hex[:12]}"

    conn = await asyncpg.connect(raw_url)
    try:
        await conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        await conn.execute(f"CREATE SCHEMA {schema}")
    finally:
        await conn.close()

    engine = create_async_engine(
        sa_url,
        pool_size=1,
        max_overflow=0,
        connect_args={"server_settings": {"search_path": schema}},
    )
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
                "CREATE INDEX IF NOT EXISTS ix_futures_odds_snapshots_outcome_bookmaker_captured "
                "ON futures_odds_snapshots (outcome_id, bookmaker, captured_at DESC)"
            )
        )
        await sa_conn.execute(
            text(
                "ALTER TABLE futures_odds_snapshots "
                "ALTER COLUMN captured_at DROP NOT NULL"
            )
        )

    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    try:
        yield session_factory, schema
    finally:
        await engine.dispose()
        drop_conn = await asyncpg.connect(raw_url)
        try:
            await drop_conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        finally:
            await drop_conn.close()


async def _analyze_futures_snapshots(schema: str) -> None:
    assert DB_URL
    conn = await asyncpg.connect(_raw_pg_url(DB_URL))
    try:
        schema_q = schema.replace('"', '""')
        await conn.execute(f'VACUUM ANALYZE "{schema_q}".futures_odds_snapshots')
    finally:
        await conn.close()


async def test_pg_masters_recovery_and_index_explain_plans():
    async with _isolated_pg_schema() as (session_factory, schema):
        async with session_factory() as db:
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

            # Seed realistic snapshot density (1,500+ rows) so PG chooses index scans naturally,
            # plus explicit NULL captured_at rows matching production nullable DDL.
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
            # Null captured_at row on stored winner (Fitzpatrick) must be safely ignored.
            snap_rows.append(
                {
                    "outcome_id": outcomes[0].id,
                    "bookmaker": "datagolf_model",
                    "probability": 0.5,
                    "captured_at": None,
                }
            )
            # Post-end-only entrant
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

        await _analyze_futures_snapshots(schema)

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

            # Stored DB rows remain unmutated.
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

            # EXPLAIN plans must use the targeted index with zero Seq Scan or Sort.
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
