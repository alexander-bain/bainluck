"""#13573 — Real Postgres verification of `_query_team_futures` Q1 rewrite & equivalence.

Verifies on live PostgreSQL:
1. Entertainment FK links (e.g. Madden cover) and NULL-category links are preserved,
   while cross-sport FK and name false positives are filtered cleanly even inside SQL.
2. Tail outcomes created above `reader_floor` (missing from `open_futures_outcomes`) are
   still returned identically under active and stale fallback modes.
3. Multi-spelling collapsed clubs ("Montreal Canadiens" / "Montréal Canadiens") match.
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import insert, text, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.models import Event, FuturesMarket, FuturesOutcome, OpenFuturesOutcome, Sport, Team, User, UserFavorite
from app.routes import user as user_route
from app.routes.teams import get_team
from app.routes.user import _query_team_futures
from app.services.database import Base
from app.utils import open_futures_outcomes as ofo_mod
from app.utils import team_futures_shared_cache as sc_mod
from app.utils import team_page_cache

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.skipif(
        not DB_URL,
        reason="set SEARCH_TEST_DATABASE_URL to run the #13573 Q1 real-Postgres tests",
    ),
    pytest.mark.asyncio,
]


@pytest.fixture
async def q1_pg_session():
    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield maker
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()


async def test_q1_pg_preserves_semantics_and_handles_tail_and_entertainment_fk(q1_pg_session):
    now = datetime.now(timezone.utc)
    async with q1_pg_session() as db:
        s_nba = Sport(id=1, key="basketball_nba", name="NBA", group="Basketball", active=True)
        s_nhl = Sport(id=2, key="icehockey_nhl", name="NHL", group="Ice Hockey", active=True)
        t_lak = Team(id=49, sport_id=1, name="Los Angeles Lakers", slug="los-angeles-lakers", espn_id="13")
        t_mtl1 = Team(id=568, sport_id=2, name="Montreal Canadiens", slug="montreal-canadiens", espn_id="10")
        t_mtl2 = Team(id=3706, sport_id=2, name="Montréal Canadiens", slug="montreal-canadiens-dup", espn_id="10")
        db.add_all([s_nba, s_nhl, t_lak, t_mtl1, t_mtl2])

        # Open markets: NBA (keeps), entertainment FK (keeps), NULL cat (keeps), NHL wrong-sport (rejects), closed (rejects)
        markets = [
            FuturesMarket(id=1, source="kalshi", external_id="k1", sport_id=1, name="NBA Championship", llm_sport_category="basketball", market_tier=1, status="open", updated_at=now),
            FuturesMarket(id=2, source="kalshi", external_id="k2", sport_id=None, name="Madden Athlete Cover", llm_sport_category="entertainment", market_tier=5, status="open", updated_at=now),
            FuturesMarket(id=3, source="polymarket", external_id="p3", sport_id=None, name="Special Uncategorized Winner", llm_sport_category=None, market_tier=5, status="open", updated_at=now),
            FuturesMarket(id=4, source="kalshi", external_id="k4", sport_id=2, name="NHL Cross-Sport Wrong Link", llm_sport_category="hockey", market_tier=1, status="open", updated_at=now),
            FuturesMarket(id=5, source="kalshi", external_id="k5", sport_id=1, name="Closed Historical Board", llm_sport_category="basketball", market_tier=1, status="resolved", updated_at=now - timedelta(days=30)),
            FuturesMarket(id=6, source="kalshi", external_id="k6", sport_id=2, name="Stanley Cup", llm_sport_category="hockey", market_tier=1, status="open", updated_at=now),
        ]
        db.add_all(markets)

        outcomes = [
            FuturesOutcome(id=10, market_id=1, external_id="o10", name="Los Angeles Lakers", team_id=49, current_probability=0.40, current_yes_bid=0.39, current_yes_ask=0.41, volume_24h=100, volume_24h_at=now, last_updated=now),
            FuturesOutcome(id=20, market_id=2, external_id="o20", name="LeBron Cover", team_id=49, current_probability=0.30, current_yes_bid=0.29, current_yes_ask=0.31, volume_24h=100, volume_24h_at=now, last_updated=now),
            FuturesOutcome(id=30, market_id=3, external_id="o30", name="Los Angeles Lakers", team_id=None, current_probability=0.25, current_yes_bid=0.24, current_yes_ask=0.26, volume_24h=100, volume_24h_at=now, last_updated=now),
            FuturesOutcome(id=40, market_id=4, external_id="o40", name="Los Angeles Lakers", team_id=49, current_probability=0.90, current_yes_bid=0.89, current_yes_ask=0.91, volume_24h=100, volume_24h_at=now, last_updated=now),
            FuturesOutcome(id=50, market_id=5, external_id="o50", name="Los Angeles Lakers", team_id=49, current_probability=0.80, current_yes_bid=0.79, current_yes_ask=0.81, volume_24h=100, volume_24h_at=now - timedelta(days=30), last_updated=now - timedelta(days=30)),
            FuturesOutcome(id=60, market_id=6, external_id="o60", name="Montréal Canadiens", team_id=None, current_probability=0.12, current_yes_bid=0.11, current_yes_ask=0.13, volume_24h=100, volume_24h_at=now, last_updated=now),
        ]
        db.add_all(outcomes)
        # Put only outcome 10 & 60 into open_futures_outcomes; outcome 30 sits above reader_floor=25 in tail_scan.
        db.add_all([
            OpenFuturesOutcome(outcome_id=10, market_id=1, name="Los Angeles Lakers"),
            OpenFuturesOutcome(outcome_id=60, market_id=6, name="Montréal Canadiens"),
        ])
        await db.commit()

        executed = []
        orig_exec = db.execute

        async def spy_exec(stmt, *a, **k):
            if hasattr(stmt, "compile"):
                executed.append(str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})))
            return await orig_exec(stmt, *a, **k)

        db.execute = spy_exec  # type: ignore[method-assign]

        ofo_mod._memo["at"] = None
        ofo_mod._memo["state"] = None
        with patch.object(
            ofo_mod,
            "_fetch_state",
            lambda: {"reader_floor": 25, "pass_at": now.timestamp(), "cycle_complete": True},
        ):
            res_ofo = await _query_team_futures([49], db, limit=30)

        active_sqls = list(executed)
        executed.clear()

        ofo_mod._memo["at"] = None
        ofo_mod._memo["state"] = None
        with patch.object(ofo_mod, "_fetch_state", lambda: None):
            res_fb = await _query_team_futures([49], db, limit=30)

        fb_sqls = list(executed)

        assert {it["market_id"] for it in res_ofo["items"]} == {1, 2, 3}
        assert {it["market_id"] for it in res_fb["items"]} == {1, 2, 3}

        fk_active = [s for s in active_sqls if "futures_outcomes.team_id IN" in s]
        name_active = [s for s in active_sqls if "Los Angeles Lakers" in s]
        assert len(fk_active) == 1 and "WITH fk_hits AS MATERIALIZED" in fk_active[0]
        assert len(name_active) == 1
        assert "WITH ofo_raw AS MATERIALIZED" in name_active[0]
        assert "ofo_hits AS MATERIALIZED" in name_active[0]
        assert "tail_scan AS MATERIALIZED" in name_active[0]
        tail_scan_block = name_active[0].split("tail_scan AS MATERIALIZED", 1)[1].split(")", 1)[0]
        assert "ILIKE" not in tail_scan_block.upper()

        name_fb = [s for s in fb_sqls if "Los Angeles Lakers" in s]
        assert len(name_fb) == 1 and "open_futures_outcomes" not in name_fb[0]

        # Collapsed multi-spelling club check
        ofo_mod._memo["at"] = None
        ofo_mod._memo["state"] = None
        with patch.object(
            ofo_mod,
            "_fetch_state",
            lambda: {"reader_floor": 25, "pass_at": now.timestamp(), "cycle_complete": True},
        ):
            res_mtl = await _query_team_futures([568, 3706], db, limit=30)
        assert [it["market_id"] for it in res_mtl["items"]] == [6]

    await _verify_14011_chunking_bitmap_and_timeout_503(q1_pg_session, now)
    await _verify_14011_open_fk_index_parity(q1_pg_session, now)
    await _verify_14011_pr3_top_cuts_and_award_fallback_pg(q1_pg_session, now)


async def _verify_14011_chunking_bitmap_and_timeout_503(q1_pg_session, now: datetime) -> None:
    """#14011 real-PG guard: chunked BitmapAnd/market_id without ix_fo_team_market_id and 503 on timeout."""
    user_route._award_outcomes_cache.clear()
    user_route._team_futures_cache.clear()
    user_route._shared_team_futures_cache.clear()
    sc_mod.clear_team_futures_shared_cache()

    async with q1_pg_session() as db:
        await db.execute(text("DROP INDEX IF EXISTS ix_fo_team_market_id"))
        await db.execute(
            insert(Sport),
            [
                {"id": 103, "key": "baseball_mlb", "name": "MLB", "group": "Baseball", "active": True},
                {"id": 104, "key": "americanfootball_nfl", "name": "NFL", "group": "Football", "active": True},
                {"id": 105, "key": "soccer_epl", "name": "EPL", "group": "Soccer", "active": True},
            ],
        )
        sport_cycle = [1, 2, 103, 104, 105]
        cat_cycle = ["basketball", "hockey", "baseball", "football", "soccer"]
        await db.execute(
            insert(Team),
            [
                {
                    "id": 1000 + i,
                    "sport_id": sport_cycle[i % 5],
                    "name": f"Club Alpha {i}",
                    "slug": f"club-alpha-{i}",
                    "espn_id": str(1000 + i),
                }
                for i in range(1, 21)
            ],
        )
        # Seed > _FK_MARKET_ID_CHUNK_SIZE (6,000 open + 10,000 resolved) markets via SQLAlchemy Core batch insert.
        await db.execute(
            insert(FuturesMarket),
            [
                {
                    "id": 10000 + g,
                    "source": "kalshi",
                    "external_id": f"K14011-{g}",
                    "sport_id": sport_cycle[g % 5],
                    "name": f"League Future {g}",
                    "category": "championship",
                    "llm_sport_category": cat_cycle[g % 5],
                    "market_tier": 1 if g <= 100 else 5,
                    "status": "open" if g <= 6000 else "resolved",
                    "mutually_exclusive": True,
                    "created_at": now,
                    "updated_at": now,
                }
                for g in range(1, 16001)
            ],
        )
        old_ts = now - timedelta(days=60)
        await db.execute(
            insert(FuturesOutcome),
            [
                {
                    "id": 10000 + g,
                    "market_id": 10000 + (g if g <= 40 else 6001 + ((g - 41) % 10000)),
                    "external_id": f"O14011-{g}",
                    "name": f"Club Alpha {1 + ((g - 1) % 20)}",
                    "team_id": 1001 + ((g - 1) % 20),
                    "current_probability": 0.25,
                    "current_yes_bid": 0.24,
                    "current_yes_ask": 0.26,
                    "probability_change_24h": 0.01,
                    "rank": 1,
                    "is_winner": False,
                    "last_updated": now if g <= 40 else old_ts,
                    "volume_24h": 500 if g <= 40 else None,
                    "volume_24h_at": now if g <= 40 else None,
                }
                for g in range(1, 16001)
            ],
        )
        await db.execute(
            insert(OpenFuturesOutcome),
            [
                {
                    "outcome_id": 10000 + g,
                    "market_id": 10000 + g,
                    "name": f"Club Alpha {1 + ((g - 1) % 20)}",
                }
                for g in range(1, 41)
            ],
        )
        await db.execute(insert(User), [{"id": 9001, "email": "u14011@example.com"}])
        await db.execute(
            insert(UserFavorite),
            [
                {"user_id": 9001, "team_id": 1000 + i, "relation_type": "follow"}
                for i in range(1, 21)
            ],
        )
        await db.commit()
        await db.execute(text("ANALYZE futures_markets"))
        await db.execute(text("ANALYZE futures_outcomes"))

    team_ids = [1000 + i for i in range(1, 21)]
    captured_fk_sql: list[str] = []

    ofo_mod._memo["at"] = None
    ofo_mod._memo["state"] = None
    with patch.object(
        ofo_mod,
        "_fetch_state",
        lambda: {"reader_floor": 1000000, "pass_at": now.timestamp(), "cycle_complete": True},
    ):
        async with q1_pg_session() as db:
            orig_exec = db.execute

            async def spy_exec(stmt, *a, **k):
                if hasattr(stmt, "compile"):
                    s = str(
                        stmt.compile(
                            dialect=postgresql.dialect(),
                            compile_kwargs={"literal_binds": True},
                        )
                    )
                    if "WITH fk_hits AS MATERIALIZED" in s:
                        captured_fk_sql.append(s)
                return await orig_exec(stmt, *a, **k)

            db.execute = spy_exec  # type: ignore[method-assign]
            t0 = time.perf_counter()
            cold_res = await _query_team_futures(team_ids, db, limit=100)
            cold_elapsed = time.perf_counter() - t0
            assert len(cold_res["items"]) > 0
            assert cold_elapsed < 2.0

        fake_user = SimpleNamespace(id=9001)
        async with q1_pg_session() as db:
            await user_route.get_team_futures(limit=100, user=fake_user, db=db)
            t1 = time.perf_counter()
            warm_res = await user_route.get_team_futures(limit=100, user=fake_user, db=db)
            warm_elapsed = time.perf_counter() - t1
            assert warm_res["items"]
            assert warm_elapsed < 1.0

        assert len(captured_fk_sql) == 1
        assert "UNION ALL" in captured_fk_sql[0]
        async with q1_pg_session() as db:
            await db.execute(text("SET LOCAL enable_seqscan = off"))
            explain_rows = (
                await db.execute(text("EXPLAIN (ANALYZE, BUFFERS) " + captured_fk_sql[0]))
            ).scalars().all()
        plan_text = "\n".join(explain_rows)
        fk_hits_block = plan_text.split("CTE top_fo", 1)[0]
        assert (
            "BitmapAnd" in fk_hits_block or "ix_futures_outcomes_market_id" in fk_hits_block
        ), f"Expected BitmapAnd or market_id index drive in chunked plan:\n{plan_text}"
        assert "Seq Scan on futures_outcomes" not in fk_hits_block
        if "ix_futures_outcomes_team_id" in fk_hits_block:
            assert "BitmapAnd" in fk_hits_block

        user_route._team_futures_cache.clear()
        sc_mod.clear_team_futures_shared_cache()
        # #14426: trigger deterministic 50ms PG timeouts inside _pg_capped_tx (outer caller 5s)
        # across 20 cycles so savepoint rollback never races a 1ms subtransaction cancellation.
        async with q1_pg_session() as db:
            await db.execute(text("SET LOCAL statement_timeout = '5000ms'"))
            orig_exec = db.execute

            async def timeout_spy_exec(stmt, *a, **k):
                sql_text = str(stmt)
                if "futures_outcomes" in sql_text or "futures_markets" in sql_text:
                    return await orig_exec(text("SELECT pg_sleep(0.2)"), *a, **k)
                return await orig_exec(stmt, *a, **k)

            db.execute = timeout_spy_exec  # type: ignore[method-assign]
            try:
                with patch.object(user_route, "_TEAM_FUTURES_PG_QUERY_TIMEOUT_MS", 50):
                    for _ in range(20):
                        user_route._team_futures_cache.clear()
                        sc_mod.clear_team_futures_shared_cache()
                        with pytest.raises(HTTPException) as exc_info:
                            await user_route.get_team_futures(limit=100, user=fake_user, db=db)
                        assert exc_info.value.status_code == 503
                        assert isinstance(exc_info.value.detail, str) and exc_info.value.detail
                        assert (await orig_exec(text("SELECT 1"))).scalar_one() == 1
                        assert (
                            await orig_exec(text("SHOW statement_timeout"))
                        ).scalar_one() == "5s"
            finally:
                db.execute = orig_exec  # type: ignore[method-assign]


async def _verify_14011_open_fk_index_parity(q1_pg_session, now: datetime) -> None:
    """#14011 real-PG parity: shared open_fk_index vs DB fallback across live mutations."""
    user_route._award_outcomes_cache.clear()
    user_route._team_futures_cache.clear()
    user_route._shared_team_futures_cache.clear()
    sc_mod.clear_team_futures_shared_cache()

    async with q1_pg_session() as db:
        await db.execute(
            insert(Team),
            [
                {
                    "id": 2001,
                    "sport_id": 1,
                    "name": "Boston Celtics",
                    "slug": "boston-celtics-idx",
                    "espn_id": "2",
                    "roster_players": [{"name": "Jayson Tatum"}],
                },
                {
                    "id": 2002,
                    "sport_id": 104,
                    "name": "Kansas City Chiefs",
                    "slug": "kc-chiefs-idx",
                    "espn_id": "12",
                    "roster_players": [],
                },
                {
                    "id": 2003,
                    "sport_id": 1,
                    "name": "Orlando Magic",
                    "slug": "orlando-magic-idx",
                    "espn_id": "19",
                    "roster_players": [],
                },
            ],
        )
        await db.execute(
            insert(FuturesMarket),
            [
                {
                    "id": 200101,
                    "source": "kalshi",
                    "external_id": "IDX-M1",
                    "sport_id": 1,
                    "name": "2027 Pro Basketball Champion",
                    "llm_sport_category": "basketball",
                    "market_tier": 1,
                    "status": "open",
                    "created_at": now,
                    "updated_at": now,
                },
                {
                    "id": 200102,
                    "source": "kalshi",
                    "external_id": "IDX-M2-CLOSE",
                    "sport_id": 1,
                    "name": "2027 Eastern Conference Seed",
                    "llm_sport_category": "basketball",
                    "market_tier": 2,
                    "status": "open",
                    "created_at": now,
                    "updated_at": now,
                },
                {
                    "id": 200103,
                    "source": "kalshi",
                    "external_id": "IDX-M3-INPLACE",
                    "sport_id": 104,
                    "name": "AFC West Champion",
                    "llm_sport_category": "football",
                    "market_tier": 1,
                    "status": "open",
                    "created_at": now,
                    "updated_at": now,
                },
                {
                    "id": 200104,
                    "source": "kalshi",
                    "external_id": "IDX-AWD-KEEP",
                    "sport_id": 1,
                    "name": "2027 Pro Basketball MVP",
                    "llm_sport_category": "basketball",
                    "market_tier": 1,
                    "status": "open",
                    "created_at": now,
                    "updated_at": now,
                },
                {
                    "id": 200105,
                    "source": "kalshi",
                    "external_id": "IDX-AWD-CLOSE",
                    "sport_id": 1,
                    "name": "2027 Sixth Man Award",
                    "llm_sport_category": "basketball",
                    "market_tier": 2,
                    "status": "open",
                    "created_at": now,
                    "updated_at": now,
                },
            ],
        )
        await db.execute(
            insert(FuturesOutcome),
            [
                {
                    "id": 300101,
                    "market_id": 200101,
                    "external_id": "IDX-O1",
                    "name": "Boston Celtics",
                    "team_id": 2001,
                    "current_probability": 0.45,
                    "current_yes_bid": 0.44,
                    "current_yes_ask": 0.46,
                    "last_updated": now,
                    "volume_24h": 500,
                    "volume_24h_at": now,
                },
                {
                    "id": 300102,
                    "market_id": 200102,
                    "external_id": "IDX-O2",
                    "name": "Boston Celtics",
                    "team_id": 2001,
                    "current_probability": 0.90,
                    "current_yes_bid": 0.89,
                    "current_yes_ask": 0.91,
                    "last_updated": now,
                    "volume_24h": 500,
                    "volume_24h_at": now,
                },
                {
                    # Initially unlinked (`team_id=None`, short name so name_stmt won't match).
                    "id": 300103,
                    "market_id": 200103,
                    "external_id": "IDX-O3",
                    "name": "KC",
                    "team_id": None,
                    "current_probability": 0.55,
                    "current_yes_bid": 0.54,
                    "current_yes_ask": 0.56,
                    "last_updated": now,
                    "volume_24h": 500,
                    "volume_24h_at": now,
                },
                {
                    "id": 300104,
                    "market_id": 200104,
                    "external_id": "IDX-O4",
                    "name": "Jayson Tatum",
                    "team_id": None,
                    "current_probability": 0.28,
                    "current_yes_bid": 0.27,
                    "current_yes_ask": 0.29,
                    "last_updated": now,
                    "volume_24h": 500,
                    "volume_24h_at": now,
                },
                {
                    "id": 300105,
                    "market_id": 200105,
                    "external_id": "IDX-O5",
                    "name": "Jayson Tatum",
                    "team_id": None,
                    "current_probability": 0.82,
                    "current_yes_bid": 0.81,
                    "current_yes_ask": 0.83,
                    "last_updated": now,
                    "volume_24h": 500,
                    "volume_24h_at": now,
                },
            ],
        )
        await db.commit()

        # Build index snapshot BEFORE closing markets 200102/200105 and BEFORE inserting tail rows.
        snap_before, counts_before = await sc_mod.build_open_fk_index(db)
        assert counts_before["team_outcomes"] >= 2
        assert 200104 in snap_before.award_mids and 200105 in snap_before.award_mids

        # Now apply live DB changes after the index snapshot was built:
        # 1) Close one indexed team market (200102) and one indexed award market (200105).
        await db.execute(
            update(FuturesMarket)
            .where(FuturesMarket.id.in_([200102, 200105]))
            .values(status="resolved")
        )
        # 2) Add a brand-new post-watermark team market & outcome for team 2001 (id > outcome_watermark).
        await db.execute(
            insert(FuturesMarket),
            [
                {
                    "id": 200106,
                    "source": "kalshi",
                    "external_id": "IDX-M6-TAIL",
                    "sport_id": 1,
                    "name": "Atlantic Division Champion",
                    "llm_sport_category": "basketball",
                    "market_tier": 2,
                    "status": "open",
                    "created_at": now,
                    "updated_at": now,
                },
                {
                    "id": 200107,
                    "source": "kalshi",
                    "external_id": "IDX-AWD-TAIL",
                    "sport_id": 1,
                    "name": "2027 Pro Basketball Clutch Player",
                    "llm_sport_category": "basketball",
                    "market_tier": 2,
                    "status": "open",
                    "created_at": now,
                    "updated_at": now,
                },
                {
                    "id": 200108,
                    "source": "kalshi",
                    "external_id": "IDX-M8-ORL-TAIL",
                    "sport_id": 1,
                    "name": "Southeast Division Champion",
                    "llm_sport_category": "basketball",
                    "market_tier": 2,
                    "status": "open",
                    "created_at": now,
                    "updated_at": now,
                },
            ],
        )
        await db.execute(
            insert(FuturesOutcome),
            [
                {
                    "id": 300201,
                    "market_id": 200106,
                    "external_id": "IDX-O6",
                    "name": "Celtics Tag",
                    "team_id": 2001,
                    "current_probability": 0.62,
                    "current_yes_bid": 0.61,
                    "current_yes_ask": 0.63,
                    "last_updated": now,
                    "volume_24h": 500,
                    "volume_24h_at": now,
                },
                {
                    "id": 300202,
                    "market_id": 200107,
                    "external_id": "IDX-O7",
                    "name": "Jayson Tatum",
                    "team_id": None,
                    "current_probability": 0.34,
                    "current_yes_bid": 0.33,
                    "current_yes_ask": 0.35,
                    "last_updated": now,
                    "volume_24h": 500,
                    "volume_24h_at": now,
                },
                {
                    # Tail-only team (2003 had 0 indexed outcomes when snap_before ran)
                    "id": 300203,
                    "market_id": 200108,
                    "external_id": "IDX-O8",
                    "name": "ORL",
                    "team_id": 2003,
                    "current_probability": 0.51,
                    "current_yes_bid": 0.50,
                    "current_yes_ask": 0.52,
                    "last_updated": now,
                    "volume_24h": 500,
                    "volume_24h_at": now,
                },
            ],
        )
        # 3) Add an in-place team_id link to pre-existing outcome 300103 (id <= outcome_watermark).
        await db.execute(
            update(FuturesOutcome).where(FuturesOutcome.id == 300103).values(team_id=2002)
        )
        await db.commit()

        async def _run_mode(*, snap: sc_mod.OpenFkIndexSnapshot | None, tids: list[int]):
            user_route._award_outcomes_cache.clear()
            sc_mod.clear_team_futures_shared_cache()
            timings: dict = {}
            ofo_mod._memo["at"] = None
            ofo_mod._memo["state"] = None
            with patch.object(
                ofo_mod,
                "_fetch_state",
                lambda: {"reader_floor": 1_000_000, "pass_at": now.timestamp(), "cycle_complete": True},
            ), patch.object(
                user_route,
                "read_open_fk_index_cache",
                return_value=(snap, "l1" if snap is not None else "absent"),
            ):
                res = await _query_team_futures(tids, db, limit=50, timings=timings)
            return res, timings

        # Before refresh: teams [2001] match identically (closed 200102/200105 dropped, tail 200106/200107 included).
        res_idx_1, tim_idx_1 = await _run_mode(snap=snap_before, tids=[2001])
        res_fb_1, tim_fb_1 = await _run_mode(snap=None, tids=[2001])
        assert res_idx_1["items"] == res_fb_1["items"]
        assert [it["market_id"] for it in res_idx_1["items"]] == [200106, 200101, 200107, 200104]
        assert tim_idx_1["fk_path"] == "index"
        assert tim_idx_1["award_mids_path"] == "index"
        assert tim_fb_1["fk_path"] == "db_fallback"
        assert tim_fb_1["award_mids_path"] == "db_fallback"

        # Tail-only path check: team 2003 had 0 indexed outcomes, sees 200108 via tail_only.
        res_tail_only, tim_tail_only = await _run_mode(snap=snap_before, tids=[2003])
        res_tail_fb, _ = await _run_mode(snap=None, tids=[2003])
        assert res_tail_only["items"] == res_tail_fb["items"]
        assert [it["market_id"] for it in res_tail_only["items"]] == [200108]
        assert tim_tail_only["fk_path"] == "tail_only"

        # In-place team_id update on pre-existing row 300103 is absent before refresh, then appears cleanly after refresh.
        res_before_refresh, _ = await _run_mode(snap=snap_before, tids=[2002])
        assert res_before_refresh["items"] == []

        snap_after, _ = await sc_mod.build_open_fk_index(db)
        res_idx_all, tim_idx_all = await _run_mode(snap=snap_after, tids=[2001, 2002, 2003])
        res_fb_all, _ = await _run_mode(snap=None, tids=[2001, 2002, 2003])
        assert res_idx_all["items"] == res_fb_all["items"]
        assert {it["market_id"] for it in res_idx_all["items"]} == {
            200101,
            200103,
            200104,
            200106,
            200107,
            200108,
        }
        assert tim_idx_all["fk_path"] == "index"

        # Verify index fk_stmt plan on PG uses CTE Scan + PK lookups (zero Seq Scan on futures_outcomes).
        captured_idx_sql: list[str] = []
        orig_exec = db.execute

        async def spy_exec(stmt, *a, **k):
            if hasattr(stmt, "compile"):
                s = str(
                    stmt.compile(
                        dialect=postgresql.dialect(),
                        compile_kwargs={"literal_binds": True},
                    )
                )
                if "WITH fk_hits AS MATERIALIZED" in s and "unnest(" in s:
                    captured_idx_sql.append(s)
            return await orig_exec(stmt, *a, **k)

        db.execute = spy_exec  # type: ignore[method-assign]
        await _run_mode(snap=snap_after, tids=[2001, 2002, 2003])
        db.execute = orig_exec  # type: ignore[method-assign]
        assert len(captured_idx_sql) == 1
        explain_idx = "\n".join(
            (await db.execute(text("EXPLAIN (ANALYZE, BUFFERS) " + captured_idx_sql[0]))).scalars().all()
        )
        assert "Seq Scan on futures_outcomes" not in explain_idx


async def _verify_14011_pr3_top_cuts_and_award_fallback_pg(q1_pg_session, now: datetime) -> None:
    """#14011 PR 3 real-PG parity: fk_stmt top_fo cut & fallback, award top_award_fo cut & fallback, and build_open_fk_index join."""
    user_route._award_outcomes_cache.clear()
    user_route._team_futures_cache.clear()
    user_route._shared_team_futures_cache.clear()
    sc_mod.clear_team_futures_shared_cache()

    async with q1_pg_session() as db:
        await db.execute(
            insert(Team),
            [{"id": 3001, "sport_id": 1, "name": "Portland Trail Blazers", "slug": "blazers-pr3", "abbreviation": "POR", "espn_id": "22"}],
        )
        # Seed 80 markets (> limit*5 + 64 = 74 when limit=2): top 70 closed after index build, bottom 10 open -> exercises BOTH top_fo cut & buffer-exhaustion fallback!
        # Plus 6 award markets holding 575 outcomes (> 564 cap) with top 75 closed -> exercises BOTH top_award_fo cut & award fallback!
        mkt_rows = []
        out_rows = []
        for idx in range(80):
            mid = 300001 + idx
            mkt_rows.append({
                "id": mid,
                "source": "polymarket",
                "external_id": f"PR3-FK-{mid}",
                "sport_id": 1,
                "event_id": None,
                "name": f"POR Futures {idx}",
                "llm_sport_category": "basketball",
                "market_tier": 1,
                "status": "open",  # starts open so build_open_fk_index captures all 80
                "updated_at": now,
            })
            prob = round(0.95 - idx * 0.01, 4)
            out_rows.append({
                "id": 400001 + idx,
                "market_id": mid,
                "external_id": f"PR3-FO-{idx}",
                "name": "Portland Trail Blazers",
                "team_id": 3001,
                "current_probability": prob,
                "current_yes_bid": round(prob - 0.01, 4),
                "current_yes_ask": round(prob + 0.01, 4),
                "last_updated": now,
                "volume_24h": 500,
                "volume_24h_at": now,
            })
        # Extra closed / game-linked / past-resolution markets linked to team 3001 to verify build_open_fk_index excludes all non-eligible rows.
        await db.execute(
            insert(Event),
            [
                {
                    "id": 39001,
                    "sport_id": 1,
                    "external_id": "pr3-ev-39001",
                    "home_team_name": "Portland Trail Blazers",
                    "away_team_name": "Denver Nuggets",
                    "commence_time": now + timedelta(days=1),
                    "status": "scheduled",
                }
            ],
        )
        extra_invalid_mkts = [
            {
                "id": 300999,
                "source": "polymarket",
                "external_id": "PR3-VS-999",
                "sport_id": 1,
                "event_id": None,
                "name": "Trail Blazers vs Lakers",
                "llm_sport_category": "basketball",
                "market_tier": 1,
                "status": "open",
                "updated_at": now,
            },
            {
                "id": 300998,
                "source": "polymarket",
                "external_id": "PR3-CLOSED-998",
                "sport_id": 1,
                "event_id": None,
                "name": "Blazers Closed Board",
                "llm_sport_category": "basketball",
                "market_tier": 1,
                "status": "closed",
                "updated_at": now,
            },
            {
                "id": 300997,
                "source": "polymarket",
                "external_id": "PR3-EV-997",
                "sport_id": 1,
                "event_id": 39001,
                "name": "Blazers Game Tied Board",
                "llm_sport_category": "basketball",
                "market_tier": 1,
                "status": "open",
                "updated_at": now,
            },
        ]
        extra_invalid_outs = [
            {
                "id": 400999 - idx,
                "market_id": 300999 - idx,
                "external_id": f"PR3-INV-FO-{idx}",
                "name": "Portland Trail Blazers",
                "team_id": 3001,
                "current_probability": 0.99,
                "current_yes_bid": 0.98,
                "current_yes_ask": 0.99,
                "last_updated": now,
                "volume_24h": 500,
                "volume_24h_at": now,
            }
            for idx in range(3)
        ]
        mkt_rows.extend(extra_invalid_mkts)
        out_rows.extend(extra_invalid_outs)
        await db.execute(insert(FuturesMarket), mkt_rows)
        await db.execute(insert(FuturesOutcome), out_rows)
        # Seed stale closed/game-tied rows into open_futures_outcomes to prove name_stmt excludes them.
        await db.execute(
            insert(OpenFuturesOutcome),
            [
                {"outcome_id": 400998, "market_id": 300998, "name": "Portland Trail Blazers"},
                {"outcome_id": 400997, "market_id": 300997, "name": "Portland Trail Blazers"},
            ],
        )
        await db.commit()

        # 1) Normal top_fo path (limit=2 -> limit*5+64 = 74 < 80): matches db_fallback and excludes invalid markets.
        snap_all, _ = await sc_mod.build_open_fk_index(db)
        indexed_mids = {mid for _oid, mid in snap_all.team_outcomes.get(3001, ())}
        assert indexed_mids.isdisjoint({300997, 300998, 300999})
        assert len(snap_all.team_outcomes.get(3001, ())) == 80

        sql_normal: list[str] = []
        orig_exec = db.execute

        async def _spy_exec(stmt, *a, **k):
            if hasattr(stmt, "compile"):
                s = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
                if "WITH fk_hits AS MATERIALIZED" in s:
                    sql_normal.append(s)
            return await orig_exec(stmt, *a, **k)

        async def _run_blazers(*, snap, lim: int, tids: list[int] | None = None):
            user_route._award_outcomes_cache.clear()
            sc_mod.clear_team_futures_shared_cache()
            ofo_mod._memo["at"] = None
            ofo_mod._memo["state"] = None
            with patch.object(
                ofo_mod,
                "_fetch_state",
                lambda: {"reader_floor": 1_000_000, "pass_at": now.timestamp(), "cycle_complete": True},
            ), patch.object(
                user_route,
                "read_open_fk_index_cache",
                return_value=(snap, "l1" if snap is not None else "absent"),
            ):
                return await _query_team_futures(tids or [3001], db, limit=lim)

        db.execute = _spy_exec  # type: ignore[method-assign]
        res_top = await _run_blazers(snap=snap_all, lim=2)
        db.execute = orig_exec  # type: ignore[method-assign]
        res_fb_1 = await _run_blazers(snap=None, lim=2)
        assert res_top["items"] == res_fb_1["items"]
        assert {it["market_id"] for it in res_top["items"]}.isdisjoint({300997, 300998, 300999})
        assert len(sql_normal) == 1
        assert "top_fo AS MATERIALIZED" in sql_normal[0]

        # 2a) +64 margin check: close top 60 of 80 -> remaining 20 include 14 inside limit*5+64 (74), 0 inside limit*5 (10).
        # With +64 margin preserved, a single top_fo query suffices (no fallback query runs).
        await db.execute(
            update(FuturesMarket).where(FuturesMarket.id.in_([300001 + i for i in range(60)])).values(status="closed")
        )
        await db.commit()
        sql_normal.clear()
        db.execute = _spy_exec  # type: ignore[method-assign]
        res_margin = await _run_blazers(snap=snap_all, lim=2)
        db.execute = orig_exec  # type: ignore[method-assign]
        assert len(sql_normal) == 1
        assert [it["market_id"] for it in res_margin["items"]] == [300061, 300062]

        # 2b) Exhaust top_fo (< limit open rows remain in top 74): close top 73 -> fallback recovers the 2nd open row.
        await db.execute(
            update(FuturesMarket).where(FuturesMarket.id.in_([300001 + i for i in range(60, 73)])).values(status="closed")
        )
        await db.commit()
        sql_normal.clear()
        db.execute = _spy_exec  # type: ignore[method-assign]
        res_stale_cut = await _run_blazers(snap=snap_all, lim=2)
        db.execute = orig_exec  # type: ignore[method-assign]
        res_fb_stale = await _run_blazers(snap=None, lim=2)
        assert len(sql_normal) == 2
        assert res_stale_cut["items"] == res_fb_stale["items"]
        assert [it["market_id"] for it in res_stale_cut["items"]] == [300074, 300075]

        # 3) Award Q2 top_award_fo cut + fallback check with 4 award markets (Fable's <5 markets seed: 575 outcomes across 4 award markets total).
        await db.execute(
            insert(Team),
            [{"id": 3002, "sport_id": 1, "name": "Utah Jazz", "slug": "jazz-pr3", "abbreviation": "UTA", "espn_id": "26", "roster_players": [{"name": "Award Star 570"}]}],
        )
        aw_mkts = []
        aw_outs = []
        for am_idx in range(2):
            amid = 310001 + am_idx
            aw_mkts.append({
                "id": amid,
                "source": "polymarket",
                "external_id": f"PR3-AW-{amid}",
                "sport_id": 1,
                "event_id": None,
                "name": f"2027 NBA MVP Award {am_idx}",
                "llm_sport_category": "basketball",
                "market_tier": 1,
                "status": "open",
                "updated_at": now,
            })
        for ao_idx in range(575):
            am_idx = 0 if ao_idx < 100 else 1
            amid = 310001 + am_idx
            p = round(0.98 - ao_idx * 0.001, 4)
            aw_outs.append({
                "id": 410001 + ao_idx,
                "market_id": amid,
                "external_id": f"PR3-AO-{ao_idx}",
                "name": "Award Star 570" if ao_idx == 570 else f"Player {ao_idx}",
                "team_id": None,
                "current_probability": p,
                "current_yes_bid": round(p - 0.01, 4),
                "current_yes_ask": round(p + 0.01, 4),
                "last_updated": now,
                "volume_24h": 500,
                "volume_24h_at": now,
            })
        await db.execute(insert(FuturesMarket), aw_mkts)
        await db.execute(insert(FuturesOutcome), aw_outs)
        await db.commit()

        snap_with_awards, _ = await sc_mod.build_open_fk_index(db)
        assert len(snap_with_awards.award_mids) == 4
        # Close top award market 310001 (top 100 rows) -> top_award_fo (564) drops below 500 -> fallback recovers "Award Star 570"!
        await db.execute(update(FuturesMarket).where(FuturesMarket.id == 310001).values(status="closed"))
        await db.commit()
        res_award_fb = await _run_blazers(snap=snap_with_awards, lim=20, tids=[3002])
        assert any(it["outcome_id"] == 410001 + 570 for it in res_award_fb["items"])


async def test_get_team_pg_cache_miss_hit_and_expiry(q1_pg_session, monkeypatch):
    """Real PG exercise of `get_team` cache miss -> warm hit -> debug bypass -> 60s/15s expiry."""
    now = datetime.now(timezone.utc)
    monkeypatch.delenv("REDIS_URL", raising=False)
    team_page_cache.clear_team_page_l1_cache()
    clock = [1000.0]
    monkeypatch.setattr(team_page_cache.time, "monotonic", lambda: clock[0])

    async with q1_pg_session() as db:
        s_nba = Sport(id=1, key="basketball_nba", name="NBA", group="Basketball", active=True)
        t_lak = Team(
            id=49,
            sport_id=1,
            name="Los Angeles Lakers",
            slug="los-angeles-lakers",
            abbreviation="LAL",
            espn_id="13",
        )
        m_champ = FuturesMarket(
            id=1,
            source="kalshi",
            external_id="k1",
            sport_id=1,
            name="2027 Pro Basketball Champion",
            llm_sport_category="basketball",
            market_tier=1,
            status="open",
            resolution_date=now + timedelta(days=90),
            volume_24h=15000.0,
            updated_at=now,
        )
        o_lak = FuturesOutcome(
            id=10,
            market_id=1,
            external_id="o10",
            name="Los Angeles Lakers",
            team_id=49,
            current_probability=0.40,
            current_yes_bid=0.39,
            current_yes_ask=0.41,
            volume_24h=100,
            volume_24h_at=now,
            last_updated=now,
        )
        db.add_all([s_nba, t_lak, m_champ, o_lak])
        await db.commit()

        sql_count = 0
        orig_exec = db.execute

        async def spy_exec(stmt, *a, **kw):
            nonlocal sql_count
            sql_count += 1
            return await orig_exec(stmt, *a, **kw)

        db.execute = spy_exec  # type: ignore[method-assign]

        try:
            # 1) Cold miss (t = 1000s, default 60s TTL)
            resp1 = await get_team("los-angeles-lakers", debug_timing=False, db=db)
            assert sql_count > 0
            assert resp1["team"]["slug"] == "los-angeles-lakers"
            assert len(resp1["championship_path"]) == 1
            assert resp1["championship_path"][0]["probability"] == pytest.approx(0.40, abs=0.01)

            # 2) Warm hit inside 60s TTL (t = 1030s -> 0 SQLs)
            clock[0] = 1030.0
            sql_count = 0
            resp2 = await get_team("los-angeles-lakers", debug_timing=False, db=db)
            assert sql_count == 0
            assert resp2 == resp1

            # 3) debug_timing=True bypasses cache even while entry is hot
            clock[0] = 1031.0
            sql_count = 0
            resp_dbg = await get_team("los-angeles-lakers", debug_timing=True, db=db)
            assert sql_count > 0
            assert "_timings_ms" in resp_dbg

            # 4) Expiry after 60s TTL (t = 1061s -> rebuilds and sees updated Postgres row)
            await orig_exec(
                update(FuturesOutcome)
                .where(FuturesOutcome.id == 10)
                .values(current_probability=0.55, current_yes_bid=0.54, current_yes_ask=0.56)
            )
            await db.commit()

            clock[0] = 1061.0
            sql_count = 0
            resp3 = await get_team("los-angeles-lakers", debug_timing=False, db=db)
            assert sql_count > 0
            assert resp3["championship_path"][0]["probability"] == pytest.approx(0.55, abs=0.01)

            # 5) Live game narrows TTL to 15s (hit at +10s -> 0 SQLs, expired at +16s -> rebuilds)
            team_page_cache.clear_team_page_l1_cache()
            db.add(
                Event(
                    id=5001,
                    sport_id=1,
                    external_id="ev-live-5001",
                    home_team_id=49,
                    away_team_id=None,
                    home_team_name="Los Angeles Lakers",
                    away_team_name="Boston Celtics",
                    commence_time=now - timedelta(minutes=20),
                    status="live",
                )
            )
            await db.commit()

            clock[0] = 2000.0
            sql_count = 0
            resp_live1 = await get_team("los-angeles-lakers", debug_timing=False, db=db)
            assert sql_count > 0
            assert any(ev.get("status") == "live" for ev in resp_live1["upcoming_events"])

            clock[0] = 2010.0
            sql_count = 0
            resp_live2 = await get_team("los-angeles-lakers", debug_timing=False, db=db)
            assert sql_count == 0
            assert resp_live2 == resp_live1

            clock[0] = 2016.0
            sql_count = 0
            resp_live3 = await get_team("los-angeles-lakers", debug_timing=False, db=db)
            assert sql_count > 0
            assert resp_live3["championship_path"][0]["probability"] == pytest.approx(0.55, abs=0.01)
        finally:
            team_page_cache.clear_team_page_l1_cache()
