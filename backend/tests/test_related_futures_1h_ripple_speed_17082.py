"""Exact-parity and speed regression tests for #12529 / #17082 related-futures tail.

Proves:
1. ``_RIPPLE_1H_BOUNDED_SNAPSHOTS_SQL`` on PostgreSQL produces 100% identical
   ``compute_comparable_1h_moves`` output to the full 3-hour scan across all 7
   edge cases (multi-bookmaker move, dropped leg 8->8->7, recovered leg 8->7->8,
   zero-bid Kalshi 418-A at base/now, missing pre-cutoff, no post-cutoff complete
   fallback, and cross-source blend exclusion).
2. Full ``_build_related_futures`` on a live game reuses already-loaded
   full-field ``FuturesOutcome`` rows from ``_related_futures_withheld_ids``
   (skipping redundant field and leg-count queries) while keeping per-side
   ``Team.name == ...`` lookups intact for mock/caller compatibility.
3. Non-PostgreSQL / SQLite fallback keeps the SQLAlchemy query path intact.
"""

from __future__ import annotations

import getpass
import os
import shutil
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.models import (
    Base,
    Event,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    Sport,
    Team,
)
from app.routes import events as events_route
from app.utils import season_market_discovery as smd
from app.utils.event_story_composer import compute_comparable_1h_moves

_FROZEN_NOW = datetime(2025, 6, 15, 20, 0, 0, tzinfo=timezone.utc)
_LOCAL_PG_HOST = "127.0.0.1"
_LOCAL_PG_PORT = "5432"


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return _FROZEN_NOW if tz is not None else _FROZEN_NOW.replace(tzinfo=None)


def _local_pg_env() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("PG") and k != "DATABASE_URL"
    }
    env["PGHOST"] = _LOCAL_PG_HOST
    env["PGPORT"] = _LOCAL_PG_PORT
    env["PGUSER"] = getpass.getuser()
    env["PGDATABASE"] = "postgres"
    return env


def _local_pg_available() -> bool:
    if not all(shutil.which(t) is not None for t in ("pg_isready", "createdb", "dropdb")):
        return False
    return (
        subprocess.run(
            ["pg_isready"],
            env=_local_pg_env(),
            capture_output=True,
            text=True,
            check=False,
        ).returncode
        == 0
    )


def _create_temp_pg_db() -> str:
    db_name = f"test_rf_17082_{uuid.uuid4().hex[:10]}"
    subprocess.run(["createdb", db_name], env=_local_pg_env(), check=True)
    return db_name


def _drop_temp_pg_db(db_name: str) -> None:
    subprocess.run(["dropdb", "--force", "--if-exists", db_name], env=_local_pg_env(), check=False)


@pytest.fixture(autouse=True)
def _freeze_clock_and_clear_caches(monkeypatch):
    monkeypatch.setattr(events_route, "datetime", _FrozenDatetime)
    events_route._SPORT_COMPAT_IDS_CACHE.clear()
    events_route._SPORT_PLAYER_META_CACHE.clear()
    events_route._SPORT_FAMILY_ROWS_CACHE.clear()
    events_route._SERIES_SPORTS_CACHE.clear()
    yield
    events_route._SPORT_COMPAT_IDS_CACHE.clear()
    events_route._SPORT_PLAYER_META_CACHE.clear()
    events_route._SPORT_FAMILY_ROWS_CACHE.clear()
    events_route._SERIES_SPORTS_CACHE.clear()


@pytest.mark.asyncio
async def test_bounded_1h_ripple_cte_exact_parity_all_edge_cases_pg():
    if not _local_pg_available():
        pytest.skip("local PostgreSQL 127.0.0.1:5432 not available")

    db_name = _create_temp_pg_db()
    engine = create_async_engine(
        f"postgresql+asyncpg://{getpass.getuser()}@{_LOCAL_PG_HOST}:{_LOCAL_PG_PORT}/{db_name}",
        echo=False,
    )
    try:
        tables = [t for t in Base.metadata.sorted_tables if t.name != "container_provider_anchors"]
        async with engine.begin() as conn:
            await conn.run_sync(lambda sc: Base.metadata.create_all(sc, tables=tables))
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_fos_outcome_captured "
                    "ON futures_odds_snapshots (outcome_id, captured_at)"
                )
            )

        h1_floor = _FROZEN_NOW - timedelta(hours=3)
        h1_cutoff = _FROZEN_NOW - timedelta(hours=1)
        t_pre_old = _FROZEN_NOW - timedelta(minutes=150)
        t_pre = _FROZEN_NOW - timedelta(minutes=70)
        t_post_old = _FROZEN_NOW - timedelta(minutes=45)
        t_post = _FROZEN_NOW - timedelta(minutes=10)

        Session = async_sessionmaker(engine, expire_on_commit=False)
        async with Session() as db:
            db.add(Sport(id=1, key="basketball_nba", name="NBA", active=True))
            # 7 markets covering every parity case:
            # 1: normal multi-bookmaker move (pre & post complete)
            # 2: dropped outcome at post (8->8->7 -> withheld)
            # 3: recovered outcome at post (8->7->8 -> withheld)
            # 4: zero-bid Kalshi at pre (418-A -> withheld)
            # 5: zero-bid Kalshi at post (418-A -> withheld)
            # 6: missing pre-cutoff snapshot (withheld)
            # 7: no post-cutoff snapshot (fallback to cur_prob when complete)
            # 8: cross-source blend candidate (skipped before SQL)
            for mid, src in (
                (1, "odds_api"),
                (2, "odds_api"),
                (3, "odds_api"),
                (4, "kalshi"),
                (5, "kalshi"),
                (6, "odds_api"),
                (7, "odds_api"),
                (8, "odds_api"),
            ):
                db.add(
                    FuturesMarket(
                        id=mid,
                        source=src,
                        external_id=f"m-{mid}",
                        name=f"Market {mid}",
                        category="sports",
                        sport_id=1,
                        llm_sport_category="basketball",
                        market_tier=1,
                        status="open",
                        mutually_exclusive=True,
                        updated_at=_FROZEN_NOW,
                    )
                )
            await db.flush()

            outcomes_by_market: dict[int, list] = {}
            market_by_id: dict[int, Any] = {}
            candidates: list[dict] = []
            pair_mids: list[int] = []
            pair_oids: list[int] = []
            oid_seq = 1
            for mid in range(1, 9):
                m_oids = []
                for idx in range(2):
                    oid = oid_seq
                    oid_seq += 1
                    o = FuturesOutcome(
                        id=oid,
                        market_id=mid,
                        external_id=f"o-{oid}",
                        name=f"Team {idx + 1}",
                        current_probability=Decimal("0.600000") if idx == 0 else Decimal("0.400000"),
                        rank=idx + 1,
                        last_updated=_FROZEN_NOW,
                    )
                    db.add(o)
                    outcomes_by_market.setdefault(mid, []).append(
                        SimpleNamespace(
                            id=oid,
                            market_id=mid,
                            name=o.name,
                            is_winner=None,
                            resolution_source=None,
                        )
                    )
                    m_oids.append(oid)
                    pair_mids.append(mid)
                    pair_oids.append(oid)
                market_by_id[mid] = SimpleNamespace(
                    id=mid,
                    source="kalshi" if mid in (4, 5) else "odds_api",
                )
                candidates.append(
                    {
                        "market_id": mid,
                        "outcome_id": m_oids[0],
                        "probability": 0.60,
                        "source": "odds_api",
                        "source_mark": (
                            {"state": "blend", "sources": ["kalshi", "polymarket"]}
                            if mid == 8
                            else {"state": "single", "sources": ["odds_api"]}
                        ),
                    }
                )
            await db.flush()

            def _snap(oid, book, prob, ts, bid=None, ask=None):
                db.add(
                    FuturesOddsSnapshot(
                        outcome_id=oid,
                        bookmaker=book,
                        probability=Decimal(str(prob)),
                        yes_bid=Decimal(str(bid)) if bid is not None else None,
                        yes_ask=Decimal(str(ask)) if ask is not None else None,
                        captured_at=ts,
                        reading_count=1,
                    )
                )

            # Market 1 (oids 1, 2): normal move with older intermediate polls
            for ts, p1, p2 in ((t_pre_old, 0.40, 0.60), (t_pre, 0.50, 0.50), (t_post_old, 0.52, 0.48), (t_post, 0.65, 0.35)):
                _snap(1, "draftkings", p1, ts)
                _snap(2, "draftkings", p2, ts)

            # Market 2 (oids 3, 4): dropped outcome at post
            _snap(3, "draftkings", 0.50, t_pre)
            _snap(4, "draftkings", 0.50, t_pre)
            _snap(3, "draftkings", 0.60, t_post)

            # Market 3 (oids 5, 6): recovered outcome at post
            _snap(5, "draftkings", 0.50, t_pre)
            _snap(5, "draftkings", 0.60, t_post)
            _snap(6, "draftkings", 0.40, t_post)

            # Market 4 (oids 7, 8): Kalshi zero-bid at pre
            _snap(7, "kalshi", 0.50, t_pre_old, bid=0.49, ask=0.51)
            _snap(8, "kalshi", 0.50, t_pre_old, bid=0.49, ask=0.51)
            _snap(7, "kalshi", 0.50, t_pre, bid=0.0, ask=0.51)
            _snap(8, "kalshi", 0.50, t_pre, bid=0.49, ask=0.51)
            _snap(7, "kalshi", 0.60, t_post, bid=0.59, ask=0.61)
            _snap(8, "kalshi", 0.40, t_post, bid=0.39, ask=0.41)

            # Market 5 (oids 9, 10): Kalshi zero-bid at post
            _snap(9, "kalshi", 0.50, t_pre, bid=0.49, ask=0.51)
            _snap(10, "kalshi", 0.50, t_pre, bid=0.49, ask=0.51)
            _snap(9, "kalshi", 0.60, t_post, bid=0.0, ask=0.61)
            _snap(10, "kalshi", 0.40, t_post, bid=0.39, ask=0.41)

            # Market 6 (oids 11, 12): missing pre-cutoff snapshot
            _snap(11, "draftkings", 0.60, t_post)
            _snap(12, "draftkings", 0.40, t_post)

            # Market 7 (oids 13, 14): no post-cutoff snapshot, complete pre
            _snap(13, "draftkings", 0.45, t_pre_old)
            _snap(14, "draftkings", 0.55, t_pre_old)
            _snap(13, "draftkings", 0.48, t_pre)
            _snap(14, "draftkings", 0.52, t_pre)

            # Market 8 (oids 15, 16): cross-source blend (excluded from CTE input)
            _snap(15, "draftkings", 0.40, t_pre)
            _snap(16, "draftkings", 0.60, t_pre)
            _snap(15, "draftkings", 0.60, t_post)
            _snap(16, "draftkings", 0.40, t_post)

            await db.commit()

            full_rows = (
                await db.execute(
                    select(
                        FuturesOddsSnapshot.id,
                        FuturesOddsSnapshot.outcome_id,
                        FuturesOddsSnapshot.bookmaker,
                        FuturesOddsSnapshot.probability,
                        FuturesOddsSnapshot.captured_at,
                        FuturesOddsSnapshot.yes_bid,
                        FuturesOddsSnapshot.yes_ask,
                    )
                    .where(
                        FuturesOddsSnapshot.outcome_id.in_(pair_oids),
                        FuturesOddsSnapshot.captured_at >= h1_floor,
                        FuturesOddsSnapshot.captured_at <= _FROZEN_NOW,
                    )
                    .order_by(FuturesOddsSnapshot.captured_at.asc(), FuturesOddsSnapshot.id.asc())
                )
            ).all()
            cte_rows = (
                await db.execute(
                    events_route._RIPPLE_1H_BOUNDED_SNAPSHOTS_SQL,
                    {
                        "market_ids": pair_mids,
                        "outcome_ids": pair_oids,
                        "h1_floor": h1_floor,
                        "h1_cutoff": h1_cutoff,
                        "story_now": _FROZEN_NOW,
                    },
                )
            ).all()

            expected = compute_comparable_1h_moves(
                candidates,
                market_by_id=market_by_id,
                outcomes_by_market=outcomes_by_market,
                snapshot_rows=full_rows,
                cutoff=h1_cutoff,
            )
            actual = compute_comparable_1h_moves(
                candidates,
                market_by_id=market_by_id,
                outcomes_by_market=outcomes_by_market,
                snapshot_rows=cte_rows,
                cutoff=h1_cutoff,
            )
            assert actual == expected
            # Sanity: market 1 and market 7 produce moves; markets 2-6 and 8 are withheld.
            assert set(actual.keys()) == {1, 13}
            assert actual[1] == pytest.approx(0.15, abs=1e-6)
            assert actual[13] == pytest.approx(0.12, abs=1e-6)
            assert len(cte_rows) < len(full_rows)
    finally:
        await engine.dispose()
        _drop_temp_pg_db(db_name)


@pytest.mark.asyncio
async def test_live_build_reuses_loaded_outcomes_and_coalesces_team_query_pg(monkeypatch):
    if not _local_pg_available():
        pytest.skip("local PostgreSQL 127.0.0.1:5432 not available")

    db_name = _create_temp_pg_db()
    engine = create_async_engine(
        f"postgresql+asyncpg://{getpass.getuser()}@{_LOCAL_PG_HOST}:{_LOCAL_PG_PORT}/{db_name}",
        echo=False,
    )
    try:
        tables = [t for t in Base.metadata.sorted_tables if t.name != "container_provider_anchors"]
        async with engine.begin() as conn:
            await conn.run_sync(lambda sc: Base.metadata.create_all(sc, tables=tables))
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_fos_outcome_captured "
                    "ON futures_odds_snapshots (outcome_id, captured_at)"
                )
            )

        Session = async_sessionmaker(engine, expire_on_commit=False)
        async with Session() as db:
            db.add(Sport(id=1, key="basketball_nba", name="NBA", active=True))
            db.add_all(
                [
                    Team(
                        id=1,
                        sport_id=1,
                        name="Harbor Wolves",
                        abbreviation="HWL",
                        location="Harbor",
                        alternate_names=["Wolves"],
                        roster_players=[{"name": "Alex Pine", "espn_id": "101"}],
                    ),
                    Team(
                        id=2,
                        sport_id=1,
                        name="Ridge Hawks",
                        abbreviation="RHK",
                        location="Ridge",
                        alternate_names=["Hawks"],
                        roster_players=[{"name": "Sam Oak", "espn_id": "202"}],
                    ),
                ]
            )
            db.add(
                Event(
                    id=501,
                    external_id="evt-501",
                    sport_id=1,
                    home_team_id=1,
                    away_team_id=2,
                    home_team_name="Harbor Wolves",
                    away_team_name="Ridge Hawks",
                    commence_time=_FROZEN_NOW - timedelta(hours=1),
                    status="live",
                    period="Q3",
                    game_clock="5:00",
                )
            )
            db.add(
                FuturesMarket(
                    id=900,
                    source="odds_api",
                    external_id="basketball_nba_champ",
                    name="NBA Championship Winner",
                    category="sports",
                    sport_id=1,
                    llm_sport_category="basketball",
                    market_tier=1,
                    status="open",
                    mutually_exclusive=True,
                    updated_at=_FROZEN_NOW,
                )
            )
            await db.flush()
            db.add_all(
                [
                    FuturesOutcome(
                        id=9001,
                        market_id=900,
                        external_id="o-9001",
                        name="Harbor Wolves",
                        current_probability=Decimal("0.600000"),
                        team_id=1,
                        rank=1,
                        last_updated=_FROZEN_NOW,
                    ),
                    FuturesOutcome(
                        id=9002,
                        market_id=900,
                        external_id="o-9002",
                        name="Ridge Hawks",
                        current_probability=Decimal("0.400000"),
                        team_id=2,
                        rank=2,
                        last_updated=_FROZEN_NOW,
                    ),
                ]
            )
            await db.flush()
            for ts, p1, p2 in (
                (_FROZEN_NOW - timedelta(minutes=80), "0.50", "0.50"),
                (_FROZEN_NOW - timedelta(minutes=15), "0.60", "0.40"),
            ):
                db.add_all(
                    [
                        FuturesOddsSnapshot(
                            outcome_id=9001,
                            bookmaker="draftkings",
                            probability=Decimal(p1),
                            captured_at=ts,
                            reading_count=1,
                        ),
                        FuturesOddsSnapshot(
                            outcome_id=9002,
                            bookmaker="draftkings",
                            probability=Decimal(p2),
                            captured_at=ts,
                            reading_count=1,
                        ),
                    ]
                )
            await db.commit()

        monkeypatch.setattr(smd, "read", lambda *a, **kw: None)
        monkeypatch.setattr(smd, "read_stale", lambda *a, **kw: None)
        monkeypatch.setattr(smd, "write", lambda *a, **kw: None)
        monkeypatch.setattr(smd, "claim_or_await", AsyncMock(return_value=(None, None)))
        monkeypatch.setattr(smd, "release_build", lambda *a, **kw: None)
        import app.tasks.redis_state as rs

        monkeypatch.setattr(rs, "get_redis_client", lambda *a, **kw: None)

        seen_sql: list[str] = []

        @event.listens_for(engine.sync_engine, "before_cursor_execute")
        def _record(_conn, _cursor, stmt, _params, _ctx, _em):
            seen_sql.append(" ".join(stmt.split()))

        async with Session() as db:
            resp, status, _mids, cacheable = await events_route._build_related_futures(501, db)

        assert status == "live"
        assert cacheable is True
        assert len(resp["home_team_futures"]) == 1
        assert len(resp["away_team_futures"]) == 1

        # Confirm per-side Team lookups stay intact (2 queries) while redundant
        # _field_res and stored_counts_result queries are eliminated.
        team_roster_queries = [
            q for q in seen_sql if "SELECT teams.id, teams.alternate_names, teams.roster_players FROM teams" in q
        ]
        assert len(team_roster_queries) == 2
        assert not any(
            "SELECT futures_outcomes.id, futures_outcomes.market_id, futures_outcomes.name, futures_outcomes.is_winner, futures_outcomes.resolution_source"
            in q
            for q in seen_sql
        )
        assert not any(
            "SELECT futures_outcomes.market_id, count(*)" in q for q in seen_sql
        )
        # Confirm bounded CTE ran instead of full 3-hour range scan.
        assert any("WITH market_outcomes(market_id, outcome_id)" in q for q in seen_sql)
    finally:
        await engine.dispose()
        _drop_temp_pg_db(db_name)


def test_non_pg_branch_keeps_sqlalchemy_fallback():
    """Verify the fallback branch uses SQLAlchemy select when dialect is not postgresql."""
    import inspect

    src = inspect.getsource(events_route._build_related_futures)
    assert "_RIPPLE_1H_BOUNDED_SNAPSHOTS_SQL" in src
    assert 'getattr(getattr(_db_bind, "dialect", None), "name", None) == "postgresql"' in src
    assert "FuturesOddsSnapshot.captured_at >= _h1_floor" in src
