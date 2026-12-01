"""#14164 — exact `(outcome_id, bookmaker, captured_at)` copies never repeat on real Postgres.

Proves against real PostgreSQL 17 (`SEARCH_TEST_DATABASE_URL`) that:
1. `filter_new_snapshot_rows` + `pg_insert(FuturesOddsSnapshot).values(...)` collapses
   in-batch and previously stored timestamps per `(outcome_id, bookmaker, captured_at)`.
2. Re-running `_backfill_kalshi_price_history(..., mode="open_sparse")` and
   `_backfill_polymarket_price_history(..., mode="open_sparse")` and `kalshi_cliff._drain_one`
   with the same candle history writes 0 new rows on pass 2 (fixing the 13x Sep 4 bug).
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DB_URL,
    reason="set SEARCH_TEST_DATABASE_URL to run real-Postgres snapshot dedup integration tests",
)


def _engine():
    from sqlalchemy.ext.asyncio import create_async_engine

    import app.models.models  # noqa: F401 — register ORM metadata

    return create_async_engine(DB_URL)


async def _reset_schema() -> None:
    from app.services.database import Base

    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_filter_new_snapshot_rows_real_pg_idempotent_across_books():
    from sqlalchemy import select
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.utils.futures_snapshot_dedup import filter_new_snapshot_rows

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
        assert k1["snapshots_created"] == 3 and k2["snapshots_created"] == 0

        p1 = await pm_tasks._backfill_polymarket_price_history(limit=10, mode="open_sparse")
        p2 = await pm_tasks._backfill_polymarket_price_history(limit=10, mode="open_sparse")
        assert p1["snapshots_created"] == 2 and p2["snapshots_created"] == 0

        async def _run_cliff():
            run_stats = {
                "snapshots_created": 0,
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
        assert c1 == 3 and r1["snapshots_created"] == 3
        assert c2 == 0 and r2["snapshots_created"] == 0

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
