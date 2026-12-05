"""#14651 — Kalshi WS ``flush_ask_ceilings`` against real Postgres.

Proves the shipped ``SET_LOCK_TIMEOUT_SQL`` + ``record_kalshi_ask_ceilings`` +
``rerank_market_field_skip_locked_stmt`` sequence runs end-to-end on real Postgres
when ``final_drain=False`` and commits ``current_yes_bid = 0``.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

DB_URL = os.environ.get("BLEND_DEADLOCK_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set BLEND_DEADLOCK_DATABASE_URL to run real-Postgres #14651 ask-ceiling "
            "flush verification (CI job `database-integration` provisions one)"
        ),
    ),
]


async def test_periodic_flush_ask_ceilings_commits_on_real_postgres():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.database import Base
    from app.tasks.kalshi_ws import _KalshiPriceOwner

    engine = create_async_engine(DB_URL, pool_size=1, max_overflow=0)
    wanted = [
        Base.metadata.tables[name]
        for name in (
            "sports",
            "teams",
            "venues",
            "events",
            "futures_markets",
            "futures_outcomes",
            "win_prob_snapshots",
        )
    ]
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all, tables=wanted, checkfirst=True)
            await conn.run_sync(Base.metadata.create_all, tables=wanted)

        maker = async_sessionmaker(engine, expire_on_commit=False)
        now = datetime.now(timezone.utc)
        async with maker() as seed_db:
            seed_db.add_all(
                [
                    FuturesMarket(
                        id=924651,
                        name="PG Ask Ceiling Test",
                        source="kalshi",
                        external_id="KXPG-14651",
                        status="open",
                        mutually_exclusive=True,
                        market_tier=1,
                    ),
                    FuturesOutcome(
                        id=9246511,
                        market_id=924651,
                        name="Contender PG",
                        external_id="KXPG-14651-A",
                        current_probability=0.38,
                        current_yes_bid=0.36,
                        current_yes_ask=0.40,
                        last_updated=now - timedelta(seconds=60),
                        price_changed_at=now - timedelta(seconds=60),
                        is_winner=None,
                        resolution_source=None,
                        calibration_probability=None,
                    ),
                ]
            )
            await seed_db.commit()

        @contextlib.asynccontextmanager
        async def _get_task_session():
            async with maker() as sess:
                try:
                    yield sess
                    await sess.commit()
                except BaseException:
                    await sess.rollback()
                    raise

        class _NoopRefresher:
            async def publish_market_changes(self, _sess):
                pass

        prices = _KalshiPriceOwner()
        prices.ask_ceilings[9246511] = (924651, "KXPG-14651-A", 0.05)
        stats = defaultdict(int)
        await prices.flush_ask_ceilings(
            _get_task_session, asyncio.Lock(), _NoopRefresher(), stats, final_drain=False
        )

        assert stats["errors"] == 0
        assert prices.ask_ceilings == {}

        async with maker() as verify_db:
            row = (
                await verify_db.execute(
                    select(FuturesOutcome).where(FuturesOutcome.id == 9246511)
                )
            ).scalar_one()
            assert row.current_yes_bid == 0
            assert float(row.current_yes_ask) == pytest.approx(0.05)
            assert row.current_probability is None
    finally:
        await engine.dispose()
