"""#14011 — Real Postgres guard tests for 20-team My Stuff `_query_team_futures` plan stability and timeout handling."""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.models import UserFavorite
from app.routes import user as user_route
from app.services.database import Base
from app.utils import open_futures_outcomes as ofo_mod
from app.utils import team_futures_shared_cache as sc_mod

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.skipif(
        not DB_URL,
        reason="set SEARCH_TEST_DATABASE_URL to run #14011 real-Postgres tests",
    ),
    pytest.mark.asyncio,
]


@pytest.fixture
async def pg_14011_session():
    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
        # Drop attended index to prove SQL safety even when only single-column indexes exist.
        await conn.execute(text("DROP INDEX IF EXISTS ix_fo_team_market_id"))
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield maker, engine
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()


async def test_20_team_my_stuff_uses_bitmap_and_chunks_stays_fast_and_timeouts_answer_503(pg_14011_session):
    """Ensure 20-team multi-sport read chunks open_fk_ids into BitmapAnd (never full historical team scan), stays fast, and maps timeouts to 503."""
    maker, _engine = pg_14011_session
    now = datetime.now(timezone.utc)
    user_route._award_outcomes_cache.clear()
    user_route._team_futures_cache.clear()
    user_route._shared_team_futures_cache.clear()
    sc_mod.clear_team_futures_shared_cache()

    async with maker() as db:
        await db.execute(
            text(
                """
                INSERT INTO sports (id, key, name, "group", active) VALUES
                  (1, 'basketball_nba', 'NBA', 'Basketball', true),
                  (2, 'americanfootball_nfl', 'NFL', 'American Football', true),
                  (3, 'baseball_mlb', 'MLB', 'Baseball', true),
                  (4, 'icehockey_nhl', 'NHL', 'Ice Hockey', true),
                  (5, 'soccer_epl', 'EPL', 'Soccer', true)
                """
            )
        )
        await db.execute(
            text(
                """
                INSERT INTO teams (id, sport_id, name, slug, espn_id)
                SELECT g, 1 + ((g - 1) % 5), 'Club Alpha ' || g, 'club-alpha-' || g, g::text
                FROM generate_series(1, 20) AS g
                """
            )
        )
        # Seed > _FK_MARKET_ID_CHUNK_SIZE (6,000) open standalone markets + 12,000 resolved historical markets.
        await db.execute(
            text(
                """
                INSERT INTO futures_markets (
                    id, source, external_id, sport_id, name, category, llm_sport_category,
                    market_tier, status, mutually_exclusive, created_at, updated_at
                )
                SELECT
                    g,
                    'kalshi',
                    'K14011-' || g,
                    1 + ((g - 1) % 5),
                    'League Future ' || g,
                    'championship',
                    (ARRAY['basketball', 'football', 'baseball', 'hockey', 'soccer'])[1 + ((g - 1) % 5)],
                    CASE WHEN g <= 100 THEN 1 ELSE 5 END,
                    CASE WHEN g <= 6000 THEN 'open' ELSE 'resolved' END,
                    true,
                    :now,
                    :now
                FROM generate_series(1, 18000) AS g
                """
            ),
            {"now": now},
        )
        # Heavy historical closed rows for followed teams 1..20 + open rows on markets 1..40.
        await db.execute(
            text(
                """
                INSERT INTO futures_outcomes (
                    id, market_id, external_id, name, team_id, current_probability,
                    current_yes_bid, current_yes_ask, probability_change_24h, rank, is_winner,
                    last_updated, volume_24h, volume_24h_at
                )
                SELECT
                    g,
                    CASE WHEN g <= 40 THEN g ELSE 6001 + ((g - 41) % 12000) END,
                    'O14011-' || g,
                    'Club Alpha ' || (1 + ((g - 1) % 20)),
                    1 + ((g - 1) % 20),
                    0.25,
                    0.24,
                    0.26,
                    0.01,
                    1,
                    false,
                    CASE WHEN g <= 40 THEN CAST(:now AS timestamptz) ELSE CAST(:old AS timestamptz) END,
                    CASE WHEN g <= 40 THEN 500 ELSE NULL END,
                    CASE WHEN g <= 40 THEN CAST(:now AS timestamptz) ELSE NULL END
                FROM generate_series(1, 18000) AS g
                """
            ),
            {"now": now, "old": now - timedelta(days=60)},
        )
        await db.execute(
            text(
                """
                INSERT INTO open_futures_outcomes (outcome_id, market_id, name)
                SELECT id, market_id, name FROM futures_outcomes WHERE id <= 40
                """
            )
        )
        await db.execute(text("INSERT INTO users (id, email) VALUES (9001, 'u14011@example.com')"))
        for tid in range(1, 21):
            db.add(UserFavorite(user_id=9001, team_id=tid, relation_type="follow"))
        await db.commit()
        await db.execute(text("ANALYZE futures_markets"))
        await db.execute(text("ANALYZE futures_outcomes"))

    team_ids = list(range(1, 21))
    captured_fk_sql: list[str] = []

    ofo_mod._memo["at"] = None
    ofo_mod._memo["state"] = None
    with patch.object(
        ofo_mod,
        "_fetch_state",
        lambda: {"reader_floor": 1000000, "pass_at": now.timestamp(), "cycle_complete": True},
    ):
        async with maker() as db:
            orig_exec = db.execute

            async def spy_exec(stmt, *a, **k):
                if hasattr(stmt, "compile"):
                    s = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
                    if "WITH fk_hits AS MATERIALIZED" in s:
                        captured_fk_sql.append(s)
                return await orig_exec(stmt, *a, **k)

            db.execute = spy_exec  # type: ignore[method-assign]
            t0 = time.perf_counter()
            cold_res = await user_route._query_team_futures(team_ids, db, limit=100)
            cold_elapsed = time.perf_counter() - t0
            assert len(cold_res["items"]) > 0
            assert cold_elapsed < 2.0

        # Verify warm route read (populating & hitting route cache) is < 1.0s.
        fake_user = SimpleNamespace(id=9001)
        async with maker() as db:
            await user_route.get_team_futures(limit=100, user=fake_user, db=db)
            t1 = time.perf_counter()
            warm_res = await user_route.get_team_futures(limit=100, user=fake_user, db=db)
            warm_elapsed = time.perf_counter() - t1
            assert warm_res["items"]
            assert warm_elapsed < 1.0

        # Inspect EXPLAIN of the chunked fk_stmt without ix_fo_team_market_id.
        assert len(captured_fk_sql) == 1
        assert "UNION ALL" in captured_fk_sql[0]
        async with maker() as db:
            # Force index-based plans on a small 18k-row CI fixture so we verify
            # Postgres picks BitmapAnd over a team_id-only Bitmap Heap Scan.
            await db.execute(text("SET LOCAL enable_seqscan = off"))
            explain_rows = (
                await db.execute(text("EXPLAIN (ANALYZE, BUFFERS) " + captured_fk_sql[0]))
            ).scalars().all()
        plan_text = "\n".join(explain_rows)
        fk_hits_block = plan_text.split("CTE top_fo", 1)[0]
        assert "BitmapAnd" in fk_hits_block or "ix_futures_outcomes_market_id" in fk_hits_block, (
            f"Expected BitmapAnd or market_id index drive in chunked plan:\n{plan_text}"
        )
        assert "Seq Scan on futures_outcomes" not in fk_hits_block
        if "ix_futures_outcomes_team_id" in fk_hits_block:
            assert "BitmapAnd" in fk_hits_block

        # Force real Postgres QueryCanceledError via 1ms statement_timeout -> 503 (never 500), session stays healthy.
        user_route._team_futures_cache.clear()
        sc_mod.clear_team_futures_shared_cache()
        async with maker() as db:
            await db.execute(text("SET LOCAL statement_timeout = '1ms'"))
            with patch.object(user_route, "_TEAM_FUTURES_PG_QUERY_TIMEOUT_MS", 1):
                with pytest.raises(HTTPException) as exc_info:
                    await user_route.get_team_futures(limit=100, user=fake_user, db=db)
            assert exc_info.value.status_code == 503
            assert isinstance(exc_info.value.detail, str) and exc_info.value.detail
            assert (await db.execute(text("SELECT 1"))).scalar_one() == 1
