"""#14164 — exact `(outcome_id, bookmaker, captured_at)` copies never repeat on real Postgres.

Proves against real PostgreSQL (`SEARCH_TEST_DATABASE_URL`) that:
1. `filter_new_snapshot_rows` + `pg_insert(FuturesOddsSnapshot).values(...)` collapses
   in-batch and previously stored timestamps per `(outcome_id, bookmaker, captured_at)`
   via exact-key `unnest(...) WHERE EXISTS (...)` probes (`idx_fos_outcome_captured`),
   never scanning `[min_ts, max_ts]` across dense history.
2. All 7 futures snapshot backfill writers produce zero duplicate rows when re-run on the
   same input on real PostgreSQL and report `snapshots_skipped_duplicate`:
   - `_backfill_kalshi_price_history(..., mode="open_sparse")`
   - `_backfill_polymarket_price_history(..., mode="open_sparse")`
   - `kalshi_cliff._drain_one`
   - `_backfill_from_settled_events` Phase 2 chunked writer (`filter_new_snapshot_rows` + `pg_insert`)
   - `_backfill_from_settled_events` Phase 2.5 unnest raw-SQL `INSERT ... WHERE NOT EXISTS`
   - `_backfill_trade_history` raw-SQL `INSERT ... WHERE NOT EXISTS`
   - `_backfill_candlestick_snapshots` raw-SQL `INSERT ... WHERE NOT EXISTS`
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest

_RAW_DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")
if _RAW_DB_URL and _RAW_DB_URL.startswith("postgres://"):
    DB_URL = "postgresql+asyncpg://" + _RAW_DB_URL[len("postgres://") :]
elif _RAW_DB_URL and _RAW_DB_URL.startswith("postgresql://"):
    DB_URL = "postgresql+asyncpg://" + _RAW_DB_URL[len("postgresql://") :]
else:
    DB_URL = _RAW_DB_URL

pytestmark = pytest.mark.skipif(
    not DB_URL,
    reason="set SEARCH_TEST_DATABASE_URL to run real-Postgres snapshot dedup integration tests",
)


class _MemRedis:
    def __init__(self):
        self.store: dict[str, str | bytes] = {}

    def get(self, key: str):
        return self.store.get(key)

    def set(self, key: str, value: str, ex: int | None = None):
        self.store[key] = value
        return True

    def setex(self, key: str, ttl: int, value: str):
        self.store[key] = value
        return True

    def delete(self, *keys: str):
        removed = 0
        for key in keys:
            if key in self.store:
                del self.store[key]
                removed += 1
        return removed


def _engine():
    from sqlalchemy.ext.asyncio import create_async_engine

    import app.models.models  # noqa: F401 — register ORM metadata

    return create_async_engine(DB_URL)


def _wanted_tables():
    import app.models.models  # noqa: F401 — register ORM metadata
    from app.services.database import Base

    return [
        Base.metadata.tables[name]
        for name in (
            "sports",
            "teams",
            "venues",
            "events",
            "futures_markets",
            "futures_outcomes",
            "futures_odds_snapshots",
        )
    ]


async def _reset_schema() -> None:
    from sqlalchemy import text

    from app.services.database import Base

    tables = _wanted_tables()
    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sc: Base.metadata.drop_all(sc, tables=tables))
            await conn.run_sync(lambda sc: Base.metadata.create_all(sc, tables=tables))
            await conn.execute(
                text(
                    "ALTER TABLE futures_odds_snapshots "
                    "ALTER COLUMN reading_count SET DEFAULT 1"
                )
            )
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_fos_outcome_captured "
                    "ON futures_odds_snapshots (outcome_id, captured_at)"
                )
            )
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_fos_outcome_bookmaker "
                    "ON futures_odds_snapshots (outcome_id, bookmaker)"
                )
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_filter_new_snapshot_rows_real_pg_idempotent_and_uses_exact_key_index():
    from sqlalchemy import select, text
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.utils.futures_snapshot_dedup import (
        _EXISTING_SNAPSHOT_KEYS_SQL,
        filter_new_snapshot_rows,
    )

    await _reset_schema()
    engine = _engine()
    maker = async_sessionmaker(engine, expire_on_commit=False)

    t1 = datetime(2026, 9, 4, 15, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 9, 4, 16, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 9, 4, 17, 0, tzinfo=timezone.utc)

    try:
        async with maker() as session:
            m = FuturesMarket(
                source="kalshi",
                external_id="KXDEDUP-1",
                name="Dedup market",
                category="futures",
                market_tier=1,
                status="open",
            )
            session.add(m)
            await session.flush()
            o1 = FuturesOutcome(
                market_id=m.id, external_id="KXDEDUP-1-YES", name="Yes", is_winner=False,
            )
            o2 = FuturesOutcome(
                market_id=m.id, external_id="KXDEDUP-1-NO", name="No", is_winner=False,
            )
            session.add_all([o1, o2])
            await session.commit()
            oid1, oid2 = o1.id, o2.id

        batch1 = [
            {"outcome_id": oid1, "bookmaker": "kalshi", "probability": 0.40, "captured_at": t1},
            {"outcome_id": oid1, "bookmaker": "kalshi", "probability": 0.40, "captured_at": t1},
            {"outcome_id": oid1, "bookmaker": "kalshi", "probability": 0.42, "captured_at": t2},
            {"outcome_id": oid2, "bookmaker": "kalshi", "probability": 0.60, "captured_at": t1},
        ]
        async with maker() as session:
            new1 = await filter_new_snapshot_rows(session, batch1)
            assert len(new1) == 3
            await session.execute(pg_insert(FuturesOddsSnapshot).values(new1))
            await session.commit()

        batch2 = [
            {"outcome_id": oid1, "bookmaker": "kalshi", "probability": 0.40, "captured_at": t1},
            {"outcome_id": oid1, "bookmaker": "kalshi", "probability": 0.42, "captured_at": t2},
            {"outcome_id": oid1, "bookmaker": "kalshi", "probability": 0.45, "captured_at": t3},
            {"outcome_id": oid1, "bookmaker": "polymarket", "probability": 0.41, "captured_at": t1},
        ]
        async with maker() as session:
            new2 = await filter_new_snapshot_rows(session, batch2)
            assert [(r["bookmaker"], r["captured_at"]) for r in new2] == [
                ("kalshi", t3),
                ("polymarket", t1),
            ]
            await session.execute(pg_insert(FuturesOddsSnapshot).values(new2))
            await session.commit()

        async with maker() as session:
            await session.execute(text("SET LOCAL enable_seqscan = off"))
            plan_rows = (
                await session.execute(
                    text(f"EXPLAIN (FORMAT TEXT) {_EXISTING_SNAPSHOT_KEYS_SQL.text}"),
                    {"oids": [oid1], "bms": ["kalshi"], "ts": [t1]},
                )
            ).scalars().all()
            plan_text = "\n".join(plan_rows)
            assert (
                "idx_fos_outcome_captured" in plan_text
                or "ix_fos_outcome_bookmaker" in plan_text
            ), plan_text
            assert "Seq Scan on futures_odds_snapshots" not in plan_text, plan_text

            stored = (
                await session.execute(
                    select(
                        FuturesOddsSnapshot.outcome_id,
                        FuturesOddsSnapshot.bookmaker,
                        FuturesOddsSnapshot.captured_at,
                    )
                )
            ).all()
            assert len(stored) == 5
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_kalshi_pm_open_sparse_and_cliff_write_zero_duplicates_on_repeat_real_pg(monkeypatch):
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    import app.services.kalshi_api as kalshi_api
    import app.services.polymarket_api as pm_api
    import app.tasks.kalshi as kalshi_tasks
    import app.tasks.kalshi_cliff as cliff_tasks
    import app.tasks.polymarket as pm_tasks
    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome

    await _reset_schema()
    engine = _engine()
    maker = async_sessionmaker(engine, expire_on_commit=False)

    now = datetime.now(timezone.utc)
    # Old (>7d) timestamps ensure open_sparse re-selects the outcomes on run 2.
    old_base = (now - timedelta(days=30)).replace(minute=0, second=0, microsecond=0)
    t1 = old_base
    t2 = old_base + timedelta(hours=1)
    t3 = old_base + timedelta(hours=2)

    @asynccontextmanager
    async def _task_session(*a, **k):
        async with maker() as s:
            yield s

    async def _no_sleep(_):
        return None

    class _FakeKalshi:
        async def get_market_candlesticks(self, ticker, period_interval=60, **kw):
            return [
                {"t": int(t1.timestamp()), "yes_price": 0.35},
                {"t": int(t2.timestamp()), "yes_price": 0.36},
                {"t": int(t3.timestamp()), "yes_price": 0.37},
            ]

        async def close(self):
            return None

    class _FakePM:
        async def get_event_by_id(self, event_id):
            return {
                "markets": [
                    {"conditionId": "0xpm1", "clobTokenIds": '["tok_yes","tok_no"]'}
                ]
            }

        async def get_prices_history(self, token_id, interval, fidelity):
            return [
                {"t": int(t1.timestamp()), "p": 0.51},
                {"t": int(t2.timestamp()), "p": 0.52},
            ]

        async def close(self):
            return None

    try:
        async with maker() as session:
            km = FuturesMarket(
                source="kalshi",
                external_id="KXOPEN-EVT",
                name="Kalshi open sparse",
                category="futures",
                market_tier=1,
                status="open",
                hook_description="Discover hook",
            )
            pmm = FuturesMarket(
                source="polymarket",
                external_id="pm-evt-1",
                group_id="polymarket:pm-evt-1",
                name="PM open sparse",
                category="futures",
                market_tier=1,
                status="open",
                hook_description="Discover hook",
            )
            cm = FuturesMarket(
                source="kalshi",
                external_id="KXCLIFF-EVT",
                name="Kalshi cliff market",
                category="futures",
                market_tier=1,
                status="resolved",
                resolution_date=now - timedelta(days=20),
            )
            session.add_all([km, pmm, cm])
            await session.flush()

            ko = FuturesOutcome(
                market_id=km.id, external_id="KXOPEN-EVT-YES", name="Yes", is_winner=False,
            )
            pmo = FuturesOutcome(
                market_id=pmm.id, external_id="0xpm1_yes", name="Yes", is_winner=False,
            )
            co = FuturesOutcome(
                market_id=cm.id, external_id="KXCLIFF-EVT-YES", name="Yes", is_winner=False,
            )
            session.add_all([ko, pmo, co])
            await session.commit()
            ko_id, pmo_id, co_id = ko.id, pmo.id, co.id

        monkeypatch.setattr(kalshi_tasks, "get_task_session", _task_session)
        monkeypatch.setattr(pm_tasks, "get_task_session", _task_session)
        monkeypatch.setattr(kalshi_api, "KalshiAPIService", lambda *a, **k: _FakeKalshi())
        monkeypatch.setattr(pm_api, "PolymarketAPIService", lambda *a, **k: _FakePM())
        monkeypatch.setattr("asyncio.sleep", _no_sleep)

        k1 = await kalshi_tasks._backfill_kalshi_price_history(limit=10, mode="open_sparse")
        k2 = await kalshi_tasks._backfill_kalshi_price_history(limit=10, mode="open_sparse")
        assert k1["snapshots_created"] == 3 and k1["snapshots_skipped_duplicate"] == 0
        assert k2["snapshots_created"] == 0 and k2["snapshots_skipped_duplicate"] == 3

        p1 = await pm_tasks._backfill_polymarket_price_history(limit=10, mode="open_sparse")
        p2 = await pm_tasks._backfill_polymarket_price_history(limit=10, mode="open_sparse")
        assert p1["snapshots_created"] == 2 and p1["snapshots_skipped_duplicate"] == 0
        assert p2["snapshots_created"] == 0 and p2["snapshots_skipped_duplicate"] == 2

        async def _run_cliff():
            run_stats = {
                "snapshots_created": 0,
                "snapshots_skipped_duplicate": 0,
                "outcomes_with_history": 0,
                "degenerate_candles": 0,
                "fetch_errors": 0,
                "empty_unprobed": 0,
                "empty_purged": 0,
                "empty_present": 0,
            }
            errs: list[str] = []
            async with maker() as s:
                wrote = await cliff_tasks._drain_one(
                    session=s,
                    service=_FakeKalshi(),
                    outcome_id=co_id,
                    ticker="KXCLIFF-EVT-YES",
                    resolution_date=now - timedelta(days=20),
                    run=run_stats,
                    errors=errs,
                    probe_empties=False,
                )
                await s.commit()
            return wrote, run_stats

        c1, r1 = await _run_cliff()
        c2, r2 = await _run_cliff()
        assert c1 == 3 and r1["snapshots_created"] == 3 and r1["snapshots_skipped_duplicate"] == 0
        assert c2 == 0 and r2["snapshots_created"] == 0 and r2["snapshots_skipped_duplicate"] == 3

        async with maker() as session:
            counts = dict(
                (
                    await session.execute(
                        select(FuturesOddsSnapshot.outcome_id, func.count())
                        .where(FuturesOddsSnapshot.outcome_id.in_([ko_id, pmo_id, co_id]))
                        .group_by(FuturesOddsSnapshot.outcome_id)
                    )
                ).all()
            )
            assert counts == {ko_id: 3, pmo_id: 2, co_id: 3}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_kalshi_settled_chunked_and_raw_sql_writers_real_pg_idempotent(monkeypatch):
    """Proves the 4 remaining Kalshi backfill writers never duplicate rows on real PG:

    - `_backfill_from_settled_events` Phase 2 chunked `pg_insert` writer
    - `_backfill_from_settled_events` Phase 2.5 unnest raw SQL (`INSERT ... WHERE NOT EXISTS`)
    - `_backfill_trade_history` raw SQL (`INSERT ... WHERE NOT EXISTS`)
    - `_backfill_candlestick_snapshots` raw SQL (`INSERT ... WHERE NOT EXISTS`)
    """
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    import app.services.kalshi_api as kalshi_api
    import app.tasks.kalshi as kalshi_tasks
    import app.tasks.redis_state as redis_state
    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome

    await _reset_schema()
    engine = _engine()
    maker = async_sessionmaker(engine, expire_on_commit=False)
    fake_redis = _MemRedis()

    now = datetime.now(timezone.utc).replace(microsecond=0)
    commence_at = now - timedelta(days=5)
    t_open = (commence_at - timedelta(hours=6)).isoformat()
    t_close = (commence_at - timedelta(hours=1)).isoformat()
    t_trade = (commence_at - timedelta(hours=2)).isoformat()

    @asynccontextmanager
    async def _task_session(*a, **k):
        async with maker() as s:
            yield s

    async def _no_sleep(_):
        return None

    async def _noop_ensure():
        return None

    class _FakeSettledAndTradeKalshi:
        async def get_events(self, **kw):
            series = kw.get("series_ticker")
            if series == "KXSET":
                mkt_dup = {
                    "ticker": "KXSET-26-YES",
                    "status": "finalized",
                    "result": "yes",
                    "volume_fp": 150,
                    "last_price_dollars": "0.62",
                    "close_time": t_close,
                    "previous_price_dollars": "0.48",
                    "open_time": t_open,
                }
                # Returning two events with the same market ticker on the page exercises
                # Phase 2's intra-batch filter_new_snapshot_rows guard, while Phase 2.5
                # shares Phase 2's close_time instant, so it writes nothing.
                return (
                    [
                        {"event_ticker": "KXSET-26", "markets": [dict(mkt_dup)]},
                        {"event_ticker": "KXSET-26", "markets": [dict(mkt_dup)]},
                    ],
                    None,
                )
            if series == "KXCAND":
                return (
                    [
                        {
                            "event_ticker": "KXCAND-26",
                            "markets": [
                                {
                                    "ticker": "KXCAND-26-YES",
                                    "status": "finalized",
                                    "result": "yes",
                                    "volume_fp": 200,
                                    "previous_price_dollars": "0.41",
                                    "open_time": t_open,
                                    "close_time": t_close,
                                }
                            ],
                        }
                    ],
                    None,
                )
            return ([], None)

        async def get_market_trades(self, ticker, limit=100, cursor=None):
            if ticker == "KXTRD-26-YES":
                return (
                    [{"yes_price_dollars": "0.37", "created_time": t_trade}],
                    None,
                )
            return ([], None)

        async def close(self):
            return None

    try:
        async with maker() as session:
            m_set = FuturesMarket(
                source="kalshi",
                external_id="KXSET-26",
                name="Settled phase 2 + 2.5 market",
                category="futures",
                market_tier=1,
                status="open",
                resolution_date=commence_at,
            )
            m_trd = FuturesMarket(
                source="kalshi",
                external_id="KXTRD-26",
                name="Trade backfill market",
                category="futures",
                market_tier=1,
                status="resolved",
                commence_time=commence_at,
                resolution_date=commence_at,
            )
            m_cnd = FuturesMarket(
                source="kalshi",
                external_id="KXCAND-26",
                name="Candlestick settled market",
                category="futures",
                market_tier=1,
                status="resolved",
                resolution_date=commence_at,
            )
            session.add_all([m_set, m_trd, m_cnd])
            await session.flush()

            o_set = FuturesOutcome(
                market_id=m_set.id, external_id="KXSET-26-YES", name="Yes", is_winner=False,
            )
            o_trd = FuturesOutcome(
                market_id=m_trd.id, external_id="KXTRD-26-YES", name="Yes", is_winner=False,
            )
            o_cnd = FuturesOutcome(
                market_id=m_cnd.id,
                external_id="KXCAND-26-YES",
                name="Yes",
                is_winner=False,
                opening_probability=0.41,
            )
            session.add_all([o_set, o_trd, o_cnd])
            await session.commit()
            o_set_id, o_trd_id, o_cnd_id = o_set.id, o_trd.id, o_cnd.id

        monkeypatch.setattr(kalshi_tasks, "get_task_session", _task_session)
        monkeypatch.setattr(
            kalshi_tasks, "_ensure_futures_outcomes_external_id_index", _noop_ensure
        )
        monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)
        monkeypatch.setattr(
            kalshi_api, "KalshiAPIService", lambda *a, **k: _FakeSettledAndTradeKalshi()
        )
        monkeypatch.setattr("asyncio.sleep", _no_sleep)

        # 1. Writers #4 & #5: _backfill_from_settled_events Phase 2 + Phase 2.5
        s1 = await kalshi_tasks._backfill_from_settled_events(limit=50, only_series=["KXSET"])
        assert s1["snapshots_created"] == 1
        assert s1["prev_price_snaps"] == 0
        assert s1["snapshots_skipped_duplicate"] >= 2

        s2 = await kalshi_tasks._backfill_from_settled_events(limit=50, only_series=["KXSET"])
        assert s2["snapshots_created"] == 0
        assert s2["prev_price_snaps"] == 0
        assert s2["snapshots_skipped_duplicate"] >= 2

        # 2. Writer #6: _backfill_trade_history (pass 1 writes; pass 2 wraps cursor; pass 3 re-scans same outcome)
        t1 = await kalshi_tasks._backfill_trade_history(limit=10)
        assert t1["pregame_snaps"] == 1
        assert t1["snapshots_skipped_duplicate"] == 0
        t_wrap = await kalshi_tasks._backfill_trade_history(limit=10)
        assert t_wrap["candidates"] == 0
        t2 = await kalshi_tasks._backfill_trade_history(limit=10)
        assert t2["candidates"] >= 1
        assert t2["pregame_snaps"] == 0
        assert t2["snapshots_skipped_duplicate"] == 1

        # 3. Writer #7: _backfill_candlestick_snapshots (re-selects KXCAND + KXSET on pass 2)
        cnd1 = await kalshi_tasks._backfill_candlestick_snapshots(limit=50)
        assert cnd1["snaps"] == 1
        cnd2 = await kalshi_tasks._backfill_candlestick_snapshots(limit=50)
        assert cnd2["snaps"] == 0
        assert cnd2["snapshots_skipped_duplicate"] >= 1

        async with maker() as session:
            counts = dict(
                (
                    await session.execute(
                        select(FuturesOddsSnapshot.outcome_id, func.count())
                        .where(FuturesOddsSnapshot.outcome_id.in_([o_set_id, o_trd_id, o_cnd_id]))
                        .group_by(FuturesOddsSnapshot.outcome_id)
                    )
                ).all()
            )
            # o_set has the 1 Phase-2 close_time row; Phase 2.5 adds none (#12512).
            # o_trd has 1 pregame row; o_cnd has 1 previous_price row.
            assert counts == {o_set_id: 1, o_trd_id: 1, o_cnd_id: 1}
    finally:
        await engine.dispose()


class _DayWalkQueryCanceledError(Exception):
    def __init__(self, msg: str = "canceling statement due to statement timeout") -> None:
        super().__init__(msg)
        self.sqlstate = "57014"


def _make_day_walk_session_ctx(session_factory):
    @asynccontextmanager
    async def _pg_session(statement_timeout_ms: int | None = None):
        from app.tasks import retention

        async with session_factory() as session:
            try:
                if statement_timeout_ms:
                    await session.execute(
                        retention.text(
                            f"SET LOCAL statement_timeout = {int(statement_timeout_ms)}"
                        )
                    )
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    return _pg_session


@pytest.mark.asyncio
async def test_day_walk_folds_aged_runs_chronologically_and_is_idempotent(monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.tasks import redis_state, retention

    await _reset_schema()
    engine = _engine()
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    fake_redis = _MemRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(
        retention, "get_task_session", _make_day_walk_session_ctx(session_factory)
    )

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    cutoff = now - timedelta(hours=48)
    day1_t0 = cutoff - timedelta(days=2)
    day1_t1 = day1_t0 + timedelta(minutes=10)
    day1_t2 = day1_t0 + timedelta(minutes=20)
    day1_t3 = day1_t0 + timedelta(minutes=30)
    day1_t4 = day1_t0 + timedelta(minutes=40)
    day2_t0 = cutoff - timedelta(hours=18)
    day2_t1 = day2_t0 + timedelta(minutes=15)
    fresh_t0 = cutoff + timedelta(hours=1)
    fresh_t1 = cutoff + timedelta(hours=2)

    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is None else now.astimezone(tz)

    monkeypatch.setattr(retention, "datetime", _FixedDateTime)

    try:
        async with session_factory() as seed:
            market = FuturesMarket(
                source="kalshi",
                external_id="KX-DAYWALK-14164",
                name="Day walk integration test",
            )
            seed.add(market)
            await seed.flush()

            outcome_a = FuturesOutcome(
                market_id=market.id,
                external_id="OUT-A",
                name="Outcome A",
            )
            outcome_b = FuturesOutcome(
                market_id=market.id,
                external_id="OUT-B",
                name="Outcome B",
            )
            seed.add_all([outcome_a, outcome_b])
            await seed.flush()

            # Insert out-of-order IDs vs captured_at on Outcome A so keeper must be earliest
            # captured_at (day1_t0), NOT smallest id.
            seed.add_all(
                [
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.400000,
                        captured_at=day1_t2,
                        reading_count=2,
                        valid_until=day1_t2 + timedelta(minutes=5),
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.400000,
                        captured_at=day1_t0,
                        reading_count=1,
                        valid_until=None,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.400000,
                        captured_at=day1_t1,
                        reading_count=3,
                        valid_until=None,
                    ),
                    # Distinct value breaks the run.
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.450000,
                        captured_at=day1_t3,
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.450000,
                        captured_at=day1_t4,
                        reading_count=1,
                    ),
                    # Separate bookmaker stays independent on the same outcome.
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="polymarket",
                        probability=0.400000,
                        captured_at=day1_t0,
                        reading_count=1,
                    ),
                    # Day 2 aged run on Outcome B.
                    FuturesOddsSnapshot(
                        outcome_id=outcome_b.id,
                        bookmaker="kalshi",
                        probability=0.600000,
                        captured_at=day2_t0,
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome_b.id,
                        bookmaker="kalshi",
                        probability=0.600000,
                        captured_at=day2_t1,
                        reading_count=2,
                    ),
                    # Fresh rows >= cutoff must remain untouched even though identical.
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.450000,
                        captured_at=fresh_t0,
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.450000,
                        captured_at=fresh_t1,
                        reading_count=1,
                    ),
                ]
            )
            await seed.commit()

        # Pass 1: drain first 24 hours (`max_days=1.0`), leaving Day 2 untouched.
        out_day1 = await retention._collapse_snapshots_impl(
            table="futures",
            mode="day_walk",
            max_days=1.0,
            slice_hours=6.0,
            time_budget_seconds=60.0,
        )
        assert out_day1["terminal"] == "complete"
        assert out_day1["caught_up"] is False
        assert out_day1["rows_deleted"] == 3
        assert out_day1["keepers_updated"] == 2

        async with session_factory() as verify1:
            day2_rows = (
                await verify1.execute(
                    select(FuturesOddsSnapshot).where(
                        FuturesOddsSnapshot.outcome_id == outcome_b.id
                    )
                )
            ).scalars().all()
            assert len(day2_rows) == 2

        # Pass 2: resume from Redis cursor and drain through cutoff.
        out_day2 = await retention._collapse_snapshots_impl(
            table="futures",
            mode="day_walk",
            slice_hours=6.0,
            time_budget_seconds=60.0,
        )
        assert out_day2["terminal"] == "complete"
        assert out_day2["resumed_from"] == "redis"
        assert out_day2["caught_up"] is True
        assert out_day2["rows_deleted"] == 1
        assert out_day2["keepers_updated"] == 1

        async with session_factory() as verify2:
            rows_a = (
                await verify2.execute(
                    select(FuturesOddsSnapshot)
                    .where(FuturesOddsSnapshot.outcome_id == outcome_a.id)
                    .order_by(
                        FuturesOddsSnapshot.bookmaker, FuturesOddsSnapshot.captured_at
                    )
                )
            ).scalars().all()
            kalshi_a = [r for r in rows_a if r.bookmaker == "kalshi"]
            poly_a = [r for r in rows_a if r.bookmaker == "polymarket"]

            assert [float(r.probability) for r in kalshi_a] == [0.4, 0.45, 0.45, 0.45]
            assert kalshi_a[0].captured_at == day1_t0
            assert kalshi_a[0].reading_count == 6
            assert kalshi_a[0].valid_until == day1_t2 + timedelta(minutes=5)
            assert kalshi_a[1].captured_at == day1_t3
            assert kalshi_a[1].reading_count == 2
            assert kalshi_a[1].valid_until == day1_t4
            assert [r.captured_at for r in kalshi_a[2:]] == [fresh_t0, fresh_t1]

            assert len(poly_a) == 1
            assert poly_a[0].captured_at == day1_t0

            rows_b = (
                await verify2.execute(
                    select(FuturesOddsSnapshot).where(
                        FuturesOddsSnapshot.outcome_id == outcome_b.id
                    )
                )
            ).scalars().all()
            assert len(rows_b) == 1
            assert rows_b[0].captured_at == day2_t0
            assert rows_b[0].reading_count == 3
            assert rows_b[0].valid_until == day2_t1

        # Pass 3: second run over the same window is a strict no-op.
        out_noop = await retention._collapse_snapshots_impl(
            table="futures",
            mode="day_walk",
            slice_hours=6.0,
            time_budget_seconds=60.0,
        )
        assert out_noop["terminal"] == "complete"
        assert out_noop["caught_up"] is True
        assert out_noop["rows_deleted"] == 0
        assert out_noop["keepers_updated"] == 0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_day_walk_statement_timeout_rolls_back_bisects_and_commits_sub_slices(
    monkeypatch,
):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.tasks import redis_state, retention

    await _reset_schema()
    engine = _engine()
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    fake_redis = _MemRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(
        retention, "get_task_session", _make_day_walk_session_ctx(session_factory)
    )

    win_start = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
    cutoff = win_start + timedelta(hours=1)

    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            fixed = cutoff + timedelta(hours=48)
            return fixed if tz is None else fixed.astimezone(tz)

    monkeypatch.setattr(retention, "datetime", _FixedDateTime)

    real_collapse_window = retention._collapse_window_sql
    attempts: list[tuple[datetime, datetime]] = []

    async def _timeout_then_real(session, cfg, w_start, w_end):
        attempts.append((w_start, w_end))
        if (w_end - w_start) > timedelta(minutes=30):
            # Mutate within the transaction and then fail with 57014 so rollback must undo it.
            await session.execute(
                retention.text("DELETE FROM futures_odds_snapshots WHERE probability = 0.3")
            )
            raise _DayWalkQueryCanceledError()
        return await real_collapse_window(session, cfg, w_start, w_end)

    monkeypatch.setattr(retention, "_collapse_window_sql", _timeout_then_real)

    try:
        async with session_factory() as seed:
            market = FuturesMarket(
                source="kalshi",
                external_id="KX-TIMEOUT-14164",
                name="Day walk timeout rollback test",
            )
            seed.add(market)
            await seed.flush()
            outcome = FuturesOutcome(
                market_id=market.id,
                external_id="OUT-T",
                name="Outcome T",
            )
            seed.add(outcome)
            await seed.flush()
            seed.add_all(
                [
                    FuturesOddsSnapshot(
                        outcome_id=outcome.id,
                        bookmaker="kalshi",
                        probability=0.300000,
                        captured_at=win_start + timedelta(minutes=5),
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome.id,
                        bookmaker="kalshi",
                        probability=0.300000,
                        captured_at=win_start + timedelta(minutes=15),
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome.id,
                        bookmaker="kalshi",
                        probability=0.500000,
                        captured_at=win_start + timedelta(minutes=35),
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome.id,
                        bookmaker="kalshi",
                        probability=0.500000,
                        captured_at=win_start + timedelta(minutes=45),
                        reading_count=1,
                    ),
                ]
            )
            await seed.commit()

        out = await retention._collapse_snapshots_impl(
            table="futures",
            mode="day_walk",
            slice_hours=1.0,
            time_budget_seconds=60.0,
        )
        assert out["terminal"] == "complete"
        assert out["caught_up"] is True
        assert out["slices_bisected"] == 1
        assert out["slices_processed"] == 2
        assert out["rows_deleted"] == 2
        assert out["keepers_updated"] == 2
        assert attempts == [
            (win_start, cutoff),
            (win_start, win_start + timedelta(minutes=30)),
            (win_start + timedelta(minutes=30), cutoff),
        ]

        async with session_factory() as verify:
            rows = (
                await verify.execute(
                    select(FuturesOddsSnapshot)
                    .where(FuturesOddsSnapshot.outcome_id == outcome.id)
                    .order_by(FuturesOddsSnapshot.captured_at)
                )
            ).scalars().all()
            assert [float(r.probability) for r in rows] == [0.3, 0.5]
            assert [r.reading_count for r in rows] == [2, 2]
            assert rows[0].valid_until == win_start + timedelta(minutes=15)
            assert rows[1].valid_until == win_start + timedelta(minutes=45)
    finally:
        await engine.dispose()


async def _setup_day_walk_pg(monkeypatch, cutoff: datetime):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.tasks import redis_state, retention

    await _reset_schema()
    engine = _engine()
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    fake_redis = _MemRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(
        retention, "get_task_session", _make_day_walk_session_ctx(session_factory)
    )

    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            fixed = cutoff + timedelta(hours=48)
            return fixed if tz is None else fixed.astimezone(tz)

    monkeypatch.setattr(retention, "datetime", _FixedDateTime)
    return engine, session_factory, fake_redis


@pytest.mark.asyncio
async def test_day_walk_interleaved_outcomes_of_same_source_never_merge_runs(
    monkeypatch,
):
    from sqlalchemy import select

    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.tasks import retention

    win_start = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
    cutoff = win_start + timedelta(hours=1)
    engine, session_factory, _fake_redis = await _setup_day_walk_pg(monkeypatch, cutoff)

    try:
        async with session_factory() as seed:
            market = FuturesMarket(
                source="kalshi",
                external_id="KX-INTERLEAVE-14164",
                name="Day walk interleaved outcomes test",
            )
            seed.add(market)
            await seed.flush()
            outcome_a = FuturesOutcome(
                market_id=market.id,
                external_id="OUT-A",
                name="Outcome A",
            )
            outcome_b = FuturesOutcome(
                market_id=market.id,
                external_id="OUT-B",
                name="Outcome B",
            )
            seed.add_all([outcome_a, outcome_b])
            await seed.flush()
            seed.add_all(
                [
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.500000,
                        captured_at=win_start + timedelta(minutes=10),
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome_b.id,
                        bookmaker="kalshi",
                        probability=0.300000,
                        captured_at=win_start + timedelta(minutes=20),
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome_a.id,
                        bookmaker="kalshi",
                        probability=0.300000,
                        captured_at=win_start + timedelta(minutes=30),
                        reading_count=1,
                    ),
                ]
            )
            await seed.commit()

        out = await retention._collapse_snapshots_impl(
            table="futures",
            mode="day_walk",
            slice_hours=1.0,
            time_budget_seconds=60.0,
        )
        assert out["terminal"] == "complete"
        assert out["alert_reason"] == "zero_rows_collapsed"
        assert out["slices_processed"] == 1
        assert out["rows_deleted"] == 0
        assert out["keepers_updated"] == 0
        assert out["caught_up"] is True

        async with session_factory() as verify:
            rows_a = (
                await verify.execute(
                    select(FuturesOddsSnapshot)
                    .where(FuturesOddsSnapshot.outcome_id == outcome_a.id)
                    .order_by(FuturesOddsSnapshot.captured_at)
                )
            ).scalars().all()
            rows_b = (
                await verify.execute(
                    select(FuturesOddsSnapshot)
                    .where(FuturesOddsSnapshot.outcome_id == outcome_b.id)
                    .order_by(FuturesOddsSnapshot.captured_at)
                )
            ).scalars().all()
            assert [float(r.probability) for r in rows_a] == [0.5, 0.3]
            assert [r.reading_count for r in rows_a] == [1, 1]
            assert [float(r.probability) for r in rows_b] == [0.3]
            assert [r.reading_count for r in rows_b] == [1]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_day_walk_max_days_exceeding_cutoff_stops_at_cutoff_and_preserves_fresh_rows(
    monkeypatch,
):
    from sqlalchemy import select

    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.tasks import retention

    win_start = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
    cutoff = win_start + timedelta(hours=6)
    engine, session_factory, _fake_redis = await _setup_day_walk_pg(monkeypatch, cutoff)

    try:
        async with session_factory() as seed:
            market = FuturesMarket(
                source="kalshi",
                external_id="KX-CUTOFF-CAP-14164",
                name="Day walk max_days cutoff guard test",
            )
            seed.add(market)
            await seed.flush()
            outcome = FuturesOutcome(
                market_id=market.id,
                external_id="OUT-CUTOFF",
                name="Outcome Cutoff",
            )
            seed.add(outcome)
            await seed.flush()
            seed.add_all(
                [
                    FuturesOddsSnapshot(
                        outcome_id=outcome.id,
                        bookmaker="kalshi",
                        probability=0.400000,
                        captured_at=win_start + timedelta(hours=1),
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome.id,
                        bookmaker="kalshi",
                        probability=0.400000,
                        captured_at=win_start + timedelta(hours=2),
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome.id,
                        bookmaker="kalshi",
                        probability=0.400000,
                        captured_at=cutoff + timedelta(hours=1),
                        reading_count=1,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=outcome.id,
                        bookmaker="kalshi",
                        probability=0.400000,
                        captured_at=cutoff + timedelta(hours=2),
                        reading_count=1,
                    ),
                ]
            )
            await seed.commit()

        out = await retention._collapse_snapshots_impl(
            table="futures",
            mode="day_walk",
            max_days=10.0,
            slice_hours=6.0,
            time_budget_seconds=60.0,
        )
        assert out["terminal"] == "complete"
        assert out["caught_up"] is True
        assert out["cursor_at"] == cutoff.isoformat()
        assert out["rows_deleted"] == 1
        assert out["keepers_updated"] == 1

        async with session_factory() as verify:
            rows = (
                await verify.execute(
                    select(FuturesOddsSnapshot)
                    .where(FuturesOddsSnapshot.outcome_id == outcome.id)
                    .order_by(FuturesOddsSnapshot.captured_at)
                )
            ).scalars().all()
            assert [r.captured_at for r in rows] == [
                win_start + timedelta(hours=1),
                cutoff + timedelta(hours=1),
                cutoff + timedelta(hours=2),
            ]
            assert [r.reading_count for r in rows] == [2, 1, 1]
    finally:
        await engine.dispose()


#: One made-up quote per letter: what the venue said at that moment, not only the chance.
_QUOTES = {
    "a": {"probability": 0.41, "yes_bid": 0.40, "yes_ask": 0.42, "last_price": 0.41},
    "b": {"probability": 0.45, "yes_bid": 0.44, "yes_ask": 0.46, "last_price": 0.45},
    # The same chance as "a", from another book.
    "A": {"probability": 0.41, "yes_bid": 0.39, "yes_ask": 0.43, "last_price": 0.41},
    # A chance with nobody bidding, and the same chance with a real quote.
    "e": {"probability": 0.02, "yes_bid": 0, "yes_ask": 0.04, "last_price": 0},
    "q": {"probability": 0.02, "yes_bid": 0.01, "yes_ask": 0.03, "last_price": 0},
    "n": {"probability": 0.41, "yes_bid": None, "yes_ask": None, "last_price": None},
}


async def _seed_quotes(session_factory, start, series) -> dict[str, int]:
    """``series``: outcome name -> [(minutes after start, letter, bookmaker), ...]."""
    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome

    ids = {}
    async with session_factory() as seed:
        market = FuturesMarket(source="kalshi", external_id="KX-RUNS-14164", name="Runs test")
        seed.add(market)
        await seed.flush()
        for name in series:
            outcome = FuturesOutcome(market_id=market.id, external_id=f"OUT-{name}", name=name)
            seed.add(outcome)
            await seed.flush()
            ids[name] = outcome.id
        for name, readings in series.items():
            for minutes, letter, book in readings:
                seed.add(
                    FuturesOddsSnapshot(
                        outcome_id=ids[name],
                        bookmaker=book,
                        captured_at=start + timedelta(minutes=minutes),
                        reading_count=1,
                        **_QUOTES[letter],
                    )
                )
        await seed.commit()
    return ids


async def _stored(session_factory, start) -> dict[str, list[tuple]]:
    """Outcome name -> its rows as (minutes, letter, bookmaker, last confirmed, readings)."""
    from sqlalchemy import select

    from app.models.models import FuturesOddsSnapshot, FuturesOutcome

    letters = {
        tuple(None if v is None else round(float(v), 4) for v in quote.values()): letter
        for letter, quote in _QUOTES.items()
    }
    out: dict[str, list[tuple]] = {}
    async with session_factory() as session:
        rows = await session.execute(
            select(FuturesOddsSnapshot, FuturesOutcome.name)
            .join(FuturesOutcome, FuturesOutcome.id == FuturesOddsSnapshot.outcome_id)
            .order_by(FuturesOddsSnapshot.captured_at, FuturesOddsSnapshot.id)
        )
        for row, name in rows:
            quote = (row.probability, row.yes_bid, row.yes_ask, row.last_price)
            letter = letters[tuple(None if v is None else round(float(v), 4) for v in quote)]
            at = int((row.captured_at - start).total_seconds() // 60)
            # A row of one reading can carry a "next reading at" there; it confirms nothing.
            until = row.valid_until if row.reading_count > 1 else row.captured_at
            confirmed = int((until - start).total_seconds() // 60)
            out.setdefault(name, []).append((at, letter, row.bookmaker, confirmed, row.reading_count))
    return out


async def _day_walk(**kwargs):
    from app.tasks import retention

    return await retention._collapse_snapshots_impl(
        table="futures", mode="day_walk", time_budget_seconds=60.0, **kwargs
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("slice_hours", [1.0, 6.0])
async def test_a_value_that_stands_still_for_days_becomes_one_row(monkeypatch, slice_hours):
    """The polls write one reading every two hours: in a slice of one hour each is alone."""
    start = datetime(2026, 6, 1, 0, 10, tzinfo=timezone.utc)
    cutoff = start + timedelta(days=4)
    engine, session_factory, redis = await _setup_day_walk_pg(monkeypatch, cutoff)
    polls = [(120 * n, "a" if n < 30 else "b" if n < 33 else "a", "kalshi") for n in range(40)]
    try:
        await _seed_quotes(session_factory, start, {"one": polls})
        out = await _day_walk(slice_hours=slice_hours)
        assert (out["terminal"], out["caught_up"], out["rows_deleted"]) == ("complete", True, 37)
        kept = {
            "one": [
                (0, "a", "kalshi", 120 * 29, 30),
                (120 * 30, "b", "kalshi", 120 * 32, 3),
                (120 * 33, "a", "kalshi", 120 * 39, 7),
            ]
        }
        assert await _stored(session_factory, start) == kept
        # Walked again from the start, nothing moves.
        redis.store.clear()
        again = await _day_walk(slice_hours=slice_hours)
        assert (again["rows_deleted"], again["keepers_updated"]) == (0, 0)
        assert await _stored(session_factory, start) == kept
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_run_is_not_joined_to_another_books_or_answers_reading(monkeypatch):
    start = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
    engine, session_factory, _redis = await _setup_day_walk_pg(
        monkeypatch, start + timedelta(hours=6)
    )
    series = {
        # The last reading before the second hour is another book's.
        "books": [(5, "a", "kalshi"), (50, "a", "draftkings"), (65, "b", "kalshi")],
        # It says "a" two readings back, not in the last one.
        "moved": [(5, "a", "kalshi"), (50, "b", "kalshi"), (65, "a", "kalshi")],
        "other": [(65, "b", "kalshi")],
    }
    try:
        await _seed_quotes(session_factory, start, series)
        out = await _day_walk(slice_hours=1.0)
        assert (out["rows_deleted"], out["keepers_updated"]) == (0, 0)
        assert await _stored(session_factory, start) == {
            name: [(at, letter, book, at, 1) for at, letter, book in rows]
            for name, rows in series.items()
        }
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_walk_by_day_keeps_the_same_rows_as_the_walk_by_answer(monkeypatch):
    """One rule, two orders of work. 12 answers, two books, quotes that move and stand still."""
    import random

    from app.tasks import retention

    start = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    cutoff = start + timedelta(days=2)
    rng = random.Random(14164)
    series = {}
    for n in range(12):
        readings, letter = [], "a"
        for minutes in sorted(rng.sample(range(2 * 24 * 60), 90)):
            if rng.random() < 0.3:
                letter = rng.choice("abAn")
            readings.append((minutes, letter, rng.choice(["kalshi", "kalshi", "draftkings"])))
        series[f"answer {n}"] = readings
    kept = {}
    for walk in ("day", "answer"):
        engine, session_factory, _redis = await _setup_day_walk_pg(monkeypatch, cutoff)
        try:
            await _seed_quotes(session_factory, start, series)
            if walk == "day":
                out = await _day_walk(slice_hours=1.0)
            else:
                out = await retention._collapse_snapshots_impl(table="futures", mode="id_walk")
            assert out["terminal"] == "complete" and out["rows_deleted"] > 200
            kept[walk] = await _stored(session_factory, start)
        finally:
            await engine.dispose()
    assert kept["day"] == kept["answer"]
    assert sum(r[4] for rows in kept["day"].values() for r in rows) == 12 * 90


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["day_walk", "id_walk"])
async def test_the_accuracy_curve_reads_the_same_before_and_after(monkeypatch, mode):
    """The curve asks an answer's old readings for a bid, a trade and a narrow spread."""
    from sqlalchemy import text

    from app.tasks import retention
    from app.tasks.precompute_calibration import (
        kalshi_liquidity_exists_sql,
        kalshi_writer_bar_met_sql,
    )

    start = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
    engine, session_factory, _redis = await _setup_day_walk_pg(
        monkeypatch, start + timedelta(hours=6)
    )
    series = {
        "empty, then quoted": [(5, "e", "kalshi"), (20, "q", "kalshi"), (90, "q", "kalshi")],
        "never quoted": [(5, "e", "kalshi"), (20, "e", "kalshi"), (90, "e", "kalshi")],
    }
    question = text(
        "SELECT fo.name, "
        f"{kalshi_liquidity_exists_sql('fm.source', 'fo.id')}, "
        f"{kalshi_writer_bar_met_sql('fm.source', 'fo.id')} "
        "FROM futures_outcomes fo JOIN futures_markets fm ON fm.id = fo.market_id"
    )
    try:
        await _seed_quotes(session_factory, start, series)
        async with session_factory() as session:
            before = {r[0]: tuple(r[1:]) for r in await session.execute(question)}
        out = await retention._collapse_snapshots_impl(table="futures", mode=mode)
        assert out["rows_deleted"] == 3
        async with session_factory() as session:
            after = {r[0]: tuple(r[1:]) for r in await session.execute(question)}
        assert before == {"empty, then quoted": (True, True), "never quoted": (False, False)}
        assert after == before
    finally:
        await engine.dispose()
