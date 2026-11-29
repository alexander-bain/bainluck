"""Tests and real-Postgres equivalence proofs for #13573 search < 2s optimizations."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import Response
from sqlalchemy import text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from starlette.requests import Request

from app.models.models import Event, FuturesMarket, FuturesOutcome, OddsSnapshot, Sport, Team
from app.routes import events as events_route
from app.services.database import Base
from app.utils import pregame_projection as pp_mod
from app.utils import serve_fold_absorbed as sfa_mod
from app.utils import unified_game_read as ugr_mod

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")
_T0 = datetime(2026, 10, 15, 18, 0, tzinfo=timezone.utc)


def _fake_request(query: str = "lakers") -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/events/search",
        "query_string": f"q={query}&debug_timing=1".encode("utf-8"),
        "headers": [],
        "client": ("127.0.0.1", 12345),
    }
    return Request(scope)


# ── Fix 1: Narrow time-window list predicate + multi-group UNION CTE ──────────


def test_coalesced_list_time_predicate_preserves_up_to_64_windows():
    dates_25 = [_T0 + timedelta(days=i * 2) for i in range(25)]
    dates_50 = [_T0 + timedelta(days=i * 2) for i in range(50)]
    dates_65 = [_T0 + timedelta(days=i * 2) for i in range(65)]

    pred_25 = sfa_mod._coalesced_list_time_predicate(dates_25)
    pred_50 = sfa_mod._coalesced_list_time_predicate(dates_50)
    pred_65 = sfa_mod._coalesced_list_time_predicate(dates_65)

    # 25 and 50 distinct windows keep per-game BETWEEN clauses (>=25 / >=50 clauses + midnights)
    assert len(pred_25.clauses) >= 25
    assert len(pred_50.clauses) >= 50
    # 65 disjoint windows collapse cleanly to 1 envelope + midnight exact matches
    assert len(pred_65.clauses) == 2


@pytest.mark.asyncio
async def test_fetch_external_candidates_batch_uses_union_cte_only_on_pg_multi_group():
    executed_sql: list[str] = []

    class _FakeResult:
        def __init__(self, rows=None):
            self._rows = rows or []

        def all(self):
            return self._rows

        def scalars(self):
            return self

    async def _capture_execute(stmt, *args, **kwargs):
        sql = str(
            stmt.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            )
        )
        executed_sql.append(sql)
        if "FROM sports" in sql and "ugr_ext_cand" not in sql:
            return _FakeResult([(1, "basketball_nba"), (2, "icehockey_nhl")])
        return _FakeResult([])

    fake_sync = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    fake_db = SimpleNamespace(
        execute=_capture_execute,
        bind=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        sync_session=SimpleNamespace(bind=fake_sync),
    )

    page = [
        SimpleNamespace(
            id=1,
            sport_id=1,
            sport=SimpleNamespace(key="basketball_nba"),
            home_team_name="Los Angeles Lakers",
            away_team_name="Boston Celtics",
            commence_time=_T0,
        ),
        SimpleNamespace(
            id=2,
            sport_id=2,
            sport=SimpleNamespace(key="icehockey_nhl"),
            home_team_name="Los Angeles Kings",
            away_team_name="Boston Bruins",
            commence_time=_T0 + timedelta(days=5),
        ),
    ]
    # Pretend fake_db is AsyncSession for _is_postgres_session check
    with patch.object(ugr_mod, "_is_postgres_session", return_value=True):
        await ugr_mod._fetch_external_candidates_batch(
            fake_db, page, sport_key_fallback=None, include_same_league_external=True
        )

    assert len(executed_sql) == 2
    assert "ugr_ext_cand" in executed_sql[1]
    assert "UNION" in executed_sql[1]

    # Single group falls back cleanly without ugr_ext_cand CTE
    executed_sql.clear()
    single_page = [
        SimpleNamespace(
            id=1,
            sport_id=1,
            sport=SimpleNamespace(key="basketball_nba"),
            home_team_name="Los Angeles Lakers",
            away_team_name="Boston Celtics",
            commence_time=_T0,
        )
    ]
    with patch.object(ugr_mod, "_is_postgres_session", return_value=True):
        await ugr_mod._fetch_external_candidates_batch(
            fake_db,
            single_page,
            sport_key_fallback=None,
            include_same_league_external=True,
        )

    assert len(executed_sql) == 2
    assert "ugr_ext_cand" not in executed_sql[1]


# ── Fix 2: #12337 single-clock seek inside PREGAME_PROJECTION_SQL ─────────────


def test_pregame_projection_sql_uses_single_clock_seek_and_preserves_contracts():
    sql = pp_mod.PREGAME_PROJECTION_SQL
    assert "s.captured_at = (" in sql
    assert "ORDER BY s.captured_at DESC, s.id DESC" in sql
    assert "LIMIT 1" in sql
    # Both outer and inner WHERE keep exact `AND s.captured_at < k.cutoff` spelling
    # so `test_pregame_projection_pg_11296.py`'s `.replace(...)` removes both.
    assert sql.count("AND s.captured_at < k.cutoff") == 2
    assert "AND s.captured_at < k.cutoff" not in sql.replace(
        "AND s.captured_at < k.cutoff", ""
    )


# ── Fix 3: Finished TTL 6h + parallel cold odds chunks + pool headroom guard ──


def test_unified_finished_odds_cache_ttl_is_six_hours():
    assert ugr_mod.UNIFIED_ODDS_CACHE_TTL_FINISHED_SECONDS == 6 * 3600


def test_parallel_pool_headroom_ok_respects_reserve_and_missing_pool():
    ok_pool = SimpleNamespace(checkedout=lambda: 2, size=lambda: 10)
    full_pool = SimpleNamespace(checkedout=lambda: 7, size=lambda: 10)
    null_pool = SimpleNamespace()

    assert ugr_mod.parallel_pool_headroom_ok(
        SimpleNamespace(pool=ok_pool), needed=2, reserve=3
    )
    assert not ugr_mod.parallel_pool_headroom_ok(
        SimpleNamespace(pool=full_pool), needed=1, reserve=3
    )
    assert not ugr_mod.parallel_pool_headroom_ok(
        SimpleNamespace(pool=null_pool), needed=1, reserve=3
    )
    assert not ugr_mod.parallel_pool_headroom_ok(None, needed=1, reserve=3)


# ── Fix 4a: Container parent lookup scoped by group_id ────────────────────────


@pytest.mark.asyncio
async def test_search_container_parent_ids_scopes_queries_by_group_id():
    executed_sql: list[str] = []

    class _FakeRows:
        def all(self):
            return []

    class _FakeSavepoint:
        async def commit(self):
            return None

        async def rollback(self):
            return None

    class _FakeDB:
        async def begin_nested(self):
            return _FakeSavepoint()

        async def execute(self, stmt, *args, **kwargs):
            sql = str(
                stmt.compile(
                    dialect=postgresql.dialect(),
                    compile_kwargs={"literal_binds": True},
                )
            )
            executed_sql.append(sql)
            return _FakeRows()

    linked_container = SimpleNamespace(
        id=501,
        source="polymarket",
        group_id="polymarket:grp_a",
        event_id=99,
        mutually_exclusive=False,
        outcomes=[
            SimpleNamespace(external_id="0xleg_1", name="Team A"),
            SimpleNamespace(external_id="0xleg_2", name="Team B"),
        ],
    )
    unlinked_container = SimpleNamespace(
        id=502,
        source="polymarket",
        group_id="polymarket:grp_b",
        event_id=None,
        mutually_exclusive=False,
        outcomes=[
            SimpleNamespace(external_id="0xuleg_1", name="Team C"),
            SimpleNamespace(external_id="0xuleg_2", name="Team D"),
        ],
    )

    out = await events_route._search_container_parent_ids(
        _FakeDB(), [linked_container, unlinked_container], deadline=9e9
    )
    assert out == set()
    # timeout re-arm + linked + timeout re-arm + unlinked
    selects = [s for s in executed_sql if "SELECT" in s.upper()]
    assert len(selects) == 2
    assert "futures_markets.group_id IN ('polymarket:grp_a')" in selects[0]
    assert "futures_markets.external_id IN" in selects[0]
    assert "futures_markets.group_id IN ('polymarket:grp_b')" in selects[1]
    assert "JOIN futures_outcomes" in selects[1]


# ── Fix 4b: Batched withheld prices + monkeypatch bypass + fail-closed timeout ─


@pytest.mark.asyncio
async def test_batch_search_withheld_prices_monkeypatch_bypass_and_timeout_shed():
    m = SimpleNamespace(
        id=701,
        outcomes=[
            SimpleNamespace(id=1, resolution_source="official_api", last_updated=_T0),
            SimpleNamespace(id=2, resolution_source=None, last_updated=_T0),
        ],
    )

    # Monkeypatch detection falls back to per-market lookup
    assert events_route._can_batch_search_withheld_prices() is True
    with patch.object(events_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())):
        assert events_route._can_batch_search_withheld_prices() is False
        assert await events_route._batch_search_withheld_prices(SimpleNamespace(), [m]) == {}

    # Already-shed request fails closed without querying
    shed_out: list = [999]
    withheld = await events_route._batch_search_withheld_prices(
        SimpleNamespace(), [m], shed_out
    )
    assert withheld == {701: {2}}
    assert shed_out == [999, 701]

    # Timeout inside savepoint rolls back and fails closed on ungraded legs only
    class _TimeoutExc(Exception):
        pass

    class _TimeoutSP:
        def __init__(self):
            self.rolled_back = False

        async def commit(self):
            raise AssertionError("commit should not run on timeout")

        async def rollback(self):
            self.rolled_back = True

    sp = _TimeoutSP()

    class _TimeoutDB:
        async def begin_nested(self):
            return sp

    shed_fresh: list = []
    with (
        patch.object(events_route, "_is_query_timeout", return_value=True),
        patch(
            "app.utils.futures_price_screen.withheld_price_outcome_ids_for_markets",
            side_effect=_TimeoutExc("timeout"),
        ),
    ):
        timed = await events_route._batch_search_withheld_prices(
            _TimeoutDB(), [m], shed_fresh
        )

    assert sp.rolled_back is True
    assert timed == {701: {2}}
    assert shed_fresh == [701]


# ── Startup PG pool warm-up ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_warm_search_process_caches_includes_pg_pool():
    with (
        patch.object(events_route, "_rebuild_ei_percentiles", AsyncMock(return_value=None)),
        patch.object(events_route, "_warm_team_lookup_on_startup", AsyncMock(return_value="l2")),
        patch.object(events_route, "_ping_sync_redis_for_startup", return_value="ok"),
        patch.object(events_route, "_read_search_suggestions_state_for_startup", return_value="fresh"),
        patch.object(events_route, "_warm_pg_pool_on_startup", AsyncMock(return_value="ok")),
    ):
        outcomes = await events_route.warm_search_process_caches(timeout_seconds=2.0)

    assert outcomes["pg_pool"] == "ok"
    assert outcomes["ei"] == "ok"


# ── Real PostgreSQL equivalence & parallelism proofs (SEARCH_TEST_DATABASE_URL)


@pytest.fixture
async def pg_maker():
    if not DB_URL:
        pytest.skip("SEARCH_TEST_DATABASE_URL not set")
    import app.models.models  # noqa: F401

    engine = create_async_engine(DB_URL, pool_size=10, max_overflow=5)
    async with engine.begin() as conn:
        await conn.run_sync(lambda s: Base.metadata.create_all(s, checkfirst=True))
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_odds_snapshots_bookmaker_closing "
                "ON odds_snapshots (event_id, bookmaker, captured_at DESC)"
            )
        )
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield engine, maker
    await engine.dispose()


async def _cleanup_pg_fixture(maker, *, sport_id: int, ev_min: int, ev_max: int, fm_min: int, fm_max: int, team_ids: list[int]):
    async with maker() as s:
        await s.execute(text("DELETE FROM odds_snapshots WHERE event_id BETWEEN :a AND :b"), {"a": ev_min, "b": ev_max})
        await s.execute(text("DELETE FROM futures_outcomes WHERE market_id BETWEEN :a AND :b"), {"a": fm_min, "b": fm_max})
        await s.execute(text("DELETE FROM futures_markets WHERE id BETWEEN :a AND :b"), {"a": fm_min, "b": fm_max})
        await s.execute(text("DELETE FROM events WHERE id BETWEEN :a AND :b"), {"a": ev_min, "b": ev_max})
        if team_ids:
            await s.execute(text("DELETE FROM teams WHERE id = ANY(:tids)"), {"tids": team_ids})
        await s.execute(text("DELETE FROM sports WHERE id = :sid"), {"sid": sport_id})
        await s.commit()


@pytest.mark.asyncio
async def test_pg_parallel_ugr_odds_and_search_equivalence(pg_maker, monkeypatch):
    engine, maker = pg_maker
    sport_id = 9_135_731
    team_ids = [9_135_731, 9_135_732]
    ev_base = 9_135_7300
    fm_base = 9_135_7300
    await _cleanup_pg_fixture(
        maker, sport_id=sport_id, ev_min=ev_base, ev_max=ev_base + 30, fm_min=fm_base, fm_max=fm_base + 30, team_ids=team_ids
    )

    now = datetime.now(timezone.utc)
    try:
        async with maker() as s:
            s.add(Sport(id=sport_id, key="basketball_nba_s13573", name="NBA S13573", active=True))
            s.add(Team(id=team_ids[0], sport_id=sport_id, name="TestLakers 13573", slug="testlakers-13573"))
            s.add(Team(id=team_ids[1], sport_id=sport_id, name="TestCeltics 13573", slug="testceltics-13573"))

            events = []
            for i in range(16):
                settled = i < 8
                ct = now - timedelta(days=i + 1) if settled else now + timedelta(days=i + 1)
                ev = Event(
                    id=ev_base + i,
                    sport_id=sport_id,
                    home_team_id=team_ids[0],
                    away_team_id=team_ids[1],
                    home_team_name="TestLakers 13573",
                    away_team_name="TestCeltics 13573",
                    commence_time=ct,
                    status="completed" if settled else "scheduled",
                    home_score=110 if settled else None,
                    away_score=102 if settled else None,
                    win_probability_sources={"betting": 0.62, "betting_book_count": 3},
                    opening_home_probability=0.58,
                    opening_away_probability=0.42,
                    external_id=f"s13573_ev_{i}",
                )
                s.add(ev)
                events.append(ev)
            await s.flush()

            for i, ev in enumerate(events):
                for bk_idx, bk in enumerate(("draftkings", "fanduel", "betmgm")):
                    s.add(
                        OddsSnapshot(
                            event_id=ev.id,
                            bookmaker=bk,
                            captured_at=ev.commence_time - timedelta(minutes=30 + bk_idx * 10),
                            home_win_probability=0.60 + bk_idx * 0.01,
                            away_win_probability=0.40 - bk_idx * 0.01,
                            home_spread=-3.5,
                            over_under=222.5,
                            reading_count=1,
                        )
                    )

            fm = FuturesMarket(
                id=fm_base + 1,
                sport_id=sport_id,
                source="kalshi",
                external_id="KXS13573-TESTLAKERS",
                name="TestLakers 13573 Championship Winner",
                category="sports",
                status="open",
                mutually_exclusive=True,
                market_tier=1,
                volume=500_000.0,
            )
            s.add(fm)
            await s.flush()
            s.add(
                FuturesOutcome(
                    id=fm_base + 1,
                    market_id=fm.id,
                    external_id="OUT_TESTLAKERS",
                    name="TestLakers 13573",
                    current_probability=0.35,
                    last_updated=now - timedelta(minutes=5),
                )
            )
            s.add(
                FuturesOutcome(
                    id=fm_base + 2,
                    market_id=fm.id,
                    external_id="OUT_TESTCELTICS",
                    name="TestCeltics 13573",
                    current_probability=0.25,
                    last_updated=now - timedelta(minutes=5),
                )
            )
            await s.commit()

        # 1. Parallel ugr_odds chunks match serial ugr_odds identically
        ugr_mod.clear_unified_odds_snapshot_cache()
        monkeypatch.setenv(ugr_mod.UNIFIED_ODDS_SNAPSHOT_CACHE_ENV, "0")
        monkeypatch.setenv(ugr_mod.UNIFIED_ODDS_PARALLEL_CHUNKS_ENV, "0")
        async with maker() as db:
            evs_serial = (
                await db.execute(
                    text("SELECT 1")
                )
            )
            _ = evs_serial
            from sqlalchemy import select
            from sqlalchemy.orm import selectinload

            rows = (
                await db.execute(
                    select(Event)
                    .options(selectinload(Event.sport))
                    .where(Event.id.between(ev_base, ev_base + 15))
                    .order_by(Event.id)
                )
            ).scalars().all()
            serial_batch = await ugr_mod.load_unified_game_reads(db, rows, now=now)

        ugr_mod.clear_unified_odds_snapshot_cache()
        monkeypatch.setenv(ugr_mod.UNIFIED_ODDS_PARALLEL_CHUNKS_ENV, "1")
        async with maker() as db:
            rows = (
                await db.execute(
                    select(Event)
                    .options(selectinload(Event.sport))
                    .where(Event.id.between(ev_base, ev_base + 15))
                    .order_by(Event.id)
                )
            ).scalars().all()
            assert isinstance(ugr_mod.resolve_postgres_async_engine(db), AsyncEngine)
            parallel_batch = await ugr_mod.load_unified_game_reads(db, rows, now=now)

        assert sorted(serial_batch.odds_map.keys()) == sorted(parallel_batch.odds_map.keys())
        for eid in serial_batch.odds_map:
            assert serial_batch.odds_map[eid]["aggregated"] == parallel_batch.odds_map[eid]["aggregated"]
            assert serial_batch.odds_map[eid]["captured_at"] == parallel_batch.odds_map[eid]["captured_at"]
            s_snaps = sorted(
                (s.id, s.bookmaker, float(s.home_win_probability))
                for s in serial_batch.odds_map[eid]["snapshots"]
            )
            p_snaps = sorted(
                (s.id, s.bookmaker, float(s.home_win_probability))
                for s in parallel_batch.odds_map[eid]["snapshots"]
            )
            assert s_snaps == p_snaps
            assert (
                serial_batch.by_id[eid].bookmaker_count
                == parallel_batch.by_id[eid].bookmaker_count
            )

        # 2. Full search_events serial vs parallel yields identical payload & zero DetachedInstanceError
        monkeypatch.setenv("SEARCH_RESPONSE_CACHE_ENABLED", "0")
        monkeypatch.setattr(events_route, "attach_search_collections", AsyncMock(side_effect=lambda _db, p: p))
        monkeypatch.setattr(events_route, "_load_gei_percentiles", AsyncMock(return_value={}))
        monkeypatch.setattr(events_route, "_search_verified_titles", AsyncMock(return_value={}))

        monkeypatch.setenv(events_route.SEARCH_PARALLEL_STAGES_ENV, "0")
        async with maker() as db:
            serial_payload = await events_route.search_events(
                request=_fake_request("testlakers"),
                response=Response(),
                q="testlakers",
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=True,
                db=db,
                current_user=None,
            )

        monkeypatch.setenv(events_route.SEARCH_PARALLEL_STAGES_ENV, "1")
        async with maker() as db:
            parallel_payload = await events_route.search_events(
                request=_fake_request("testlakers"),
                response=Response(),
                q="testlakers",
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=True,
                db=db,
                current_user=None,
            )

        for section in ("results", "futures", "teams", "pagination", "sports"):
            assert parallel_payload[section] == serial_payload[section], f"Mismatch in {section}"
        assert "wall_ms" in parallel_payload["debug_timing"]
        p_ms = parallel_payload["debug_timing"]["parallel_ms"]
        assert "futures" in p_ms
        assert "prematch_odds" in p_ms
        assert "pregame_projection" in p_ms

        # 3. Pool exhaustion falls back cleanly to serial execution with identical output
        with patch.object(ugr_mod, "parallel_pool_headroom_ok", return_value=False):
            async with maker() as db:
                fallback_payload = await events_route.search_events(
                    request=_fake_request("testlakers"),
                    response=Response(),
                    q="testlakers",
                    sport=None,
                    tags=None,
                    page=1,
                    per_page=25,
                    days_back=30,
                    include_upcoming=True,
                    debug_timing=True,
                    db=db,
                    current_user=None,
                )
        for section in ("results", "futures", "teams", "pagination", "sports"):
            assert fallback_payload[section] == serial_payload[section]
        assert fallback_payload["debug_timing"]["parallel_ms"] == {}

        # 4. Multi-term query without events overlaps futures before event_count
        monkeypatch.setenv(events_route.SEARCH_PARALLEL_STAGES_ENV, "0")
        async with maker() as db:
            mt_serial = await events_route.search_events(
                request=_fake_request("testlakers+championship"),
                response=Response(),
                q="testlakers championship",
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=True,
                db=db,
                current_user=None,
            )
        monkeypatch.setenv(events_route.SEARCH_PARALLEL_STAGES_ENV, "1")
        async with maker() as db:
            mt_parallel = await events_route.search_events(
                request=_fake_request("testlakers+championship"),
                response=Response(),
                q="testlakers championship",
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=True,
                db=db,
                current_user=None,
            )
        for section in ("results", "futures", "teams", "pagination", "sports"):
            assert mt_parallel[section] == mt_serial[section]
        assert "futures" in mt_parallel["debug_timing"]["parallel_ms"]
    finally:
        await _cleanup_pg_fixture(
            maker, sport_id=sport_id, ev_min=ev_base, ev_max=ev_base + 30, fm_min=fm_base, fm_max=fm_base + 30, team_ids=team_ids
        )
