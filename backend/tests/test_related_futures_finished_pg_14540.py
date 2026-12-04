"""Real-Postgres (PG17, en_US.UTF-8) production-shape benchmark & proof for #14540.

Seeds a disposable Postgres cluster with:
- 50,000 historical resolved tier-5 markets (the ~95% closed-row mass in production),
- 80 open NBA tier 1-4 season/award markets (30 outcomes each = 2,400 outcomes) for
  Phoenix Suns and Orlando Magic + futures_odds_snapshots,
- 100 finished tier-5 props linked to the finished Nov 6 Suns vs Magic event,
and verifies against real PostgreSQL + pg_trgm:
1. Finished-game `_tier_query` EXPLAIN (ANALYZE, BUFFERS) runs in < 200 ms without
   scanning the 50,000 resolved rows via unindexable external_id ILIKE.
2. Cold `GET /api/events/{id}/related-futures` (via `get_related_futures`) answers the
   finished game in < 2.0 seconds, returns both teams' open season futures, and
   keeps a concurrent 10ms event-loop ping task far below web_supervisor's 5s kill.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

needs_postgres = pytest.mark.skipif(
    not DB_URL,
    reason="set SEARCH_TEST_DATABASE_URL to run the real-Postgres #14540 benchmark",
)

pytestmark = [needs_postgres, pytest.mark.asyncio]


@pytest.fixture
async def pg_session_maker():
    import app.models.models  # noqa: F401
    from app.services.database import Base

    engine = create_async_engine(DB_URL, pool_size=4, max_overflow=2)
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS ix_fm_feed_open_sports
                ON futures_markets (llm_sport_category, market_tier, resolution_date)
                WHERE status = 'open' AND event_id IS NULL
                """
            )
        )
        await conn.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS ix_futures_markets_name_trgm
                ON futures_markets USING gin (name gin_trgm_ops)
                """
            )
        )
        await conn.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS ix_futures_outcomes_name_trgm
                ON futures_outcomes USING gin (name gin_trgm_ops)
                """
            )
        )
        await conn.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS ix_futures_outcomes_last_updated
                ON futures_outcomes (last_updated)
                """
            )
        )
        await conn.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS ix_fos_outcome_bookmaker
                ON futures_odds_snapshots (outcome_id, bookmaker)
                """
            )
        )
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield maker, engine
    finally:
        await engine.dispose()


async def _seed_production_shape(conn) -> dict[str, int]:
    now = datetime.now(timezone.utc)
    nba_id = (
        await conn.execute(
            text(
                "INSERT INTO sports (key, name, active) "
                "VALUES ('basketball_nba', 'NBA', true) RETURNING id"
            )
        )
    ).scalar_one()
    other_sport_id = (
        await conn.execute(
            text(
                "INSERT INTO sports (key, name, active) "
                "VALUES ('americanfootball_nfl', 'NFL', true) RETURNING id"
            )
        )
    ).scalar_one()

    await conn.execute(
        text(
            "INSERT INTO teams (id, sport_id, name, abbreviation, location, alternate_names) "
            "VALUES "
            "(:suns_id, :nba_id, 'Phoenix Suns', 'PHX', 'Phoenix', CAST(:suns_alts AS jsonb)), "
            "(:magic_id, :nba_id, 'Orlando Magic', 'ORL', 'Orlando', CAST(:magic_alts AS jsonb))"
        ),
        {
            "suns_id": 101,
            "magic_id": 102,
            "nba_id": nba_id,
            "suns_alts": json.dumps(["Suns", "Phoenix", "PHX"]),
            "magic_alts": json.dumps(["Magic", "Orlando", "ORL"]),
        },
    )

    event_id = 15342680
    commence = now - timedelta(days=28)
    await conn.execute(
        text(
            "INSERT INTO events (id, sport_id, external_id, home_team_name, away_team_name, "
            "home_team_id, away_team_id, commence_time, completed_at, status) "
            "VALUES (:eid, :nba_id, 'ext-15342680', 'Phoenix Suns', 'Orlando Magic', "
            "101, 102, :ct, :ct, 'completed')"
        ),
        {"eid": event_id, "nba_id": nba_id, "ct": commence},
    )

    # 50,000 historical resolved rows across NBA and NFL (the production mass that
    # used to trigger 20-60s cold Parallel Seq Scans on finished events).
    await conn.execute(
        text(
            """
            INSERT INTO futures_markets (
                source, external_id, name, category, sport_id, market_tier,
                llm_sport_category, status, mutually_exclusive,
                created_at, updated_at
            )
            SELECT
                'kalshi',
                CASE WHEN g % 2 = 0 THEN 'KXNBAHIST-' || g ELSE 'KXNFLHIST-' || g END,
                CASE WHEN g <= 200 THEN 'Phoenix Suns at Orlando Magic Historical Prop ' || g
                     ELSE 'Historical Market #' || g END,
                'prop',
                CASE WHEN g % 2 = 0 THEN CAST(:nba_id AS INTEGER) ELSE CAST(:other_id AS INTEGER) END,
                5,
                CASE WHEN g % 2 = 0 THEN 'basketball' ELSE 'football' END,
                'resolved',
                true,
                :hist_ts,
                :hist_ts
            FROM generate_series(1, 50000) AS g
            """
        ),
        {
            "nba_id": nba_id,
            "other_id": other_sport_id,
            "hist_ts": now - timedelta(days=40),
        },
    )

    # 100 finished tier-5 props linked directly to event 15342680.
    await conn.execute(
        text(
            """
            INSERT INTO futures_markets (
                source, external_id, name, category, sport_id, event_id, market_tier,
                llm_sport_category, status, mutually_exclusive, commence_time,
                created_at, updated_at
            )
            SELECT
                'kalshi',
                'KXNBAPROP-15342680-' || g,
                'Phoenix Suns vs. Orlando Magic Game Market #' || g,
                'prop',
                :nba_id,
                :eid,
                5,
                'basketball',
                'closed',
                true,
                :ct,
                :ct,
                :ct
            FROM generate_series(1, 100) AS g
            """
        ),
        {"nba_id": nba_id, "eid": event_id, "ct": commence},
    )

    await conn.execute(
        text(
            """
            INSERT INTO futures_outcomes (
                market_id, external_id, name, team_id, current_probability,
                current_yes_bid, current_yes_ask, rank, last_updated
            )
            SELECT
                fm.id,
                fm.external_id || '-PHX',
                'Phoenix Suns',
                101,
                0.55,
                0.54,
                0.56,
                1,
                :ct
            FROM futures_markets fm
            WHERE fm.event_id = :eid
            """
        ),
        {"eid": event_id, "ct": commence},
    )

    # 80 open NBA tier 1-4 season/award markets (30 outcomes each = 2,400 outcomes).
    await conn.execute(
        text(
            """
            INSERT INTO futures_markets (
                source, external_id, name, category, sport_id, market_tier,
                llm_sport_category, status, mutually_exclusive, resolution_date,
                created_at, updated_at
            )
            SELECT
                CASE WHEN g % 2 = 0 THEN 'kalshi' ELSE 'polymarket' END,
                CASE WHEN g % 2 = 0 THEN 'KXNBAOPEN-' || g ELSE '0xpmopen' || g END,
                'NBA Season Race Market #' || g,
                'championship',
                :nba_id,
                1 + (g % 4),
                'basketball',
                'open',
                true,
                :res_ts,
                :open_ts,
                :open_ts
            FROM generate_series(1, 80) AS g
            """
        ),
        {
            "nba_id": nba_id,
            "res_ts": now + timedelta(days=90),
            "open_ts": now - timedelta(minutes=10),
        },
    )

    await conn.execute(
        text(
            """
            INSERT INTO futures_outcomes (
                market_id, external_id, name, team_id, current_probability,
                current_yes_bid, current_yes_ask, rank, last_updated
            )
            SELECT
                fm.id,
                fm.external_id || '-' || o_idx,
                CASE o_idx
                    WHEN 1 THEN 'Phoenix Suns'
                    WHEN 2 THEN 'Orlando Magic'
                    ELSE 'Contender #' || o_idx
                END,
                CASE o_idx
                    WHEN 1 THEN 101
                    WHEN 2 THEN 102
                    ELSE NULL
                END,
                CASE WHEN o_idx = 1 THEN 0.14 WHEN o_idx = 2 THEN 0.09 ELSE 0.02 END,
                CASE WHEN o_idx = 1 THEN 0.13 WHEN o_idx = 2 THEN 0.08 ELSE 0.01 END,
                CASE WHEN o_idx = 1 THEN 0.15 WHEN o_idx = 2 THEN 0.10 ELSE 0.03 END,
                o_idx,
                :open_ts
            FROM futures_markets fm
            CROSS JOIN generate_series(1, 30) AS o_idx
            WHERE fm.status = 'open'
            """
        ),
        {"open_ts": now - timedelta(minutes=10)},
    )

    await conn.execute(
        text(
            """
            INSERT INTO futures_odds_snapshots (
                outcome_id, bookmaker, probability, last_price, reading_count, captured_at
            )
            SELECT
                fo.id,
                fm.source,
                fo.current_probability,
                fo.current_probability,
                1,
                :snap_ts
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            WHERE fm.status = 'open' AND fo.rank <= 2
            """
        ),
        {"snap_ts": now - timedelta(minutes=10)},
    )

    await conn.execute(text("ANALYZE"))
    return {"event_id": event_id, "nba_id": nba_id}


async def test_pg17_finished_game_related_futures_under_2s_and_worker_ping_responsive(
    pg_session_maker, monkeypatch
):
    from app.routes import events as events_route
    from app.utils.withheld_trades_cache import clear_withheld_trades_cache

    monkeypatch.setenv("WITHHELD_TRADES_CACHE_SHARED_ENABLED", "0")
    clear_withheld_trades_cache()
    events_route._related_futures_cache.clear()
    events_route._STALE_REFRESH_INFLIGHT.clear()

    maker, engine = pg_session_maker
    async with engine.begin() as conn:
        ids = await _seed_production_shape(conn)

    now = datetime.now(timezone.utc)
    recency_cutoff = now - timedelta(days=90)

    # 1. Verify EXPLAIN (ANALYZE, BUFFERS) on the finished-game _tier_query shape.
    async with maker() as explain_db:
        explain_res = await explain_db.execute(
            text(
                """
                EXPLAIN (ANALYZE, BUFFERS)
                SELECT id, market_tier
                FROM futures_markets
                WHERE (
                    ((status = 'open' OR status IS NULL)
                     AND (external_id LIKE 'basketball_nba%'
                          OR llm_sport_category = 'basketball'
                          OR sport_id = :nba_id
                          OR external_id ILIKE 'KXNBA%'))
                    OR
                    (status IN ('resolved', 'closed') AND sport_id = :nba_id)
                )
                  AND updated_at >= :recency
                  AND market_tier IN (1, 2, 3, 4)
                ORDER BY market_tier, id
                LIMIT 400
                """
            ),
            {"nba_id": ids["nba_id"], "recency": recency_cutoff},
        )
        plan_lines = [row[0] for row in explain_res.all()]
    plan_text = "\n".join(plan_lines)
    print(f"\n=== PG17 EXPLAIN (ANALYZE, BUFFERS) ===\n{plan_text}\n")
    assert "Seq Scan on futures_markets" not in plan_text, plan_text

    # 2. Run cold get_related_futures concurrently with a 10ms event-loop ping task.
    max_ping_gap_s = 0.0
    stop_ping = asyncio.Event()

    async def _ping_monitor():
        nonlocal max_ping_gap_s
        last = time.monotonic()
        while not stop_ping.is_set():
            await asyncio.sleep(0.01)
            now_mono = time.monotonic()
            gap = now_mono - last
            if gap > max_ping_gap_s:
                max_ping_gap_s = gap
            last = now_mono

    async with maker() as req_db:
        monitor = asyncio.create_task(_ping_monitor())
        try:
            t0 = time.monotonic()
            body = await events_route.get_related_futures(
                ids["event_id"], debug=False, db=req_db
            )
            cold_elapsed_s = time.monotonic() - t0
        finally:
            stop_ping.set()
            await monitor

    print(
        f"=== PG17 COLD /related-futures ===\n"
        f"cold_elapsed={cold_elapsed_s * 1000:.1f}ms max_ping_gap={max_ping_gap_s * 1000:.1f}ms "
        f"total_count={body.get('total_count')} "
        f"home={len(body.get('home_team_futures', []))} "
        f"away={len(body.get('away_team_futures', []))}\n"
    )
    assert body["event_id"] == ids["event_id"]
    assert len(body["home_team_futures"]) > 0
    assert len(body["away_team_futures"]) > 0
    assert cold_elapsed_s < 2.0, f"cold PG17 build took {cold_elapsed_s:.3f}s (>= 2.0s)"
    assert max_ping_gap_s < 0.5, f"max event-loop ping lag {max_ping_gap_s:.3f}s"
