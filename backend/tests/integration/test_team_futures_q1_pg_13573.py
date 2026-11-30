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
        assert "WITH ofo_hits AS MATERIALIZED" in name_active[0]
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
        async with q1_pg_session() as db:
            await db.execute(text("SET LOCAL statement_timeout = '1ms'"))
            with patch.object(user_route, "_TEAM_FUTURES_PG_QUERY_TIMEOUT_MS", 1):
                with pytest.raises(HTTPException) as exc_info:
                    await user_route.get_team_futures(limit=100, user=fake_user, db=db)
            assert exc_info.value.status_code == 503
            assert isinstance(exc_info.value.detail, str) and exc_info.value.detail
            assert (await db.execute(text("SELECT 1"))).scalar_one() == 1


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
