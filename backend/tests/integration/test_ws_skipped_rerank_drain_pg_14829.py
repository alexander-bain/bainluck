"""#14829 / #12281 — Real-Postgres skipped-sibling rerank tracking and quiet-book convergence.

Proves against real Postgres under `SET LOCAL lock_timeout = '50ms'` that when
a concurrent transaction holds a sibling leg, `execute_rerank_with_tracking`
re-derives the unlocked leg, reports the held market in `skipped_market_ids`,
and converges cleanly from `pending_rerank_markets` once the holder commits and
no further price writes arrive.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text, update

DB_URL = os.environ.get("BLEND_DEADLOCK_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set BLEND_DEADLOCK_DATABASE_URL to run real-Postgres #14829 skipped-rerank "
            "verification (CI job `database-integration` provisions one)"
        ),
    ),
]


async def test_held_sibling_rerank_tracked_and_converges_when_market_goes_quiet_on_pg():
    """#12281/#14790: skipped sibling keeps market in pending set until quiet-market retry or final drain."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.database import Base
    from app.tasks.polymarket_ws import pm_rerank_skip_locked_tracking_execution
    from app.utils.futures_rank import execute_rerank_with_tracking

    engine = create_async_engine(DB_URL, pool_size=2, max_overflow=0)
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
                        id=9247754,
                        name="PG Quiet Market Held Sibling",
                        source="polymarket",
                        external_id="0xpg12281",
                        status="open",
                        mutually_exclusive=True,
                        market_tier=1,
                    ),
                    FuturesOutcome(
                        id=92477541,
                        market_id=9247754,
                        name="Unlocked Riser",
                        external_id="0xpg12281-1",
                        current_probability=0.80,
                        rank=2,
                        last_updated=now,
                        price_changed_at=now,
                    ),
                    FuturesOutcome(
                        id=92477542,
                        market_id=9247754,
                        name="Held Sibling",
                        external_id="0xpg12281-2",
                        current_probability=0.55,
                        rank=1,
                        last_updated=now - timedelta(seconds=60),
                        price_changed_at=now - timedelta(seconds=60),
                    ),
                ]
            )
            await seed_db.commit()

        pending_rerank_markets: set[int] = set()

        # Pass 1 while sibling 92477542 is locked elsewhere: riser moves to rank 1,
        # sibling stays rank 1 temporarily, and tracking reports market 9247754 skipped.
        async with maker() as holder:
            await holder.execute(
                update(FuturesOutcome)
                .where(FuturesOutcome.id == 92477542)
                .values(last_updated=now)
            )
            async with maker() as writer:
                await writer.execute(text("SET LOCAL lock_timeout = '50ms'"))
                updated_cnt, skipped = await execute_rerank_with_tracking(
                    writer,
                    [9247754],
                    skip_locked=True,
                    skip_tracking_execution=pm_rerank_skip_locked_tracking_execution,
                )
                assert updated_cnt == 1
                assert skipped == {9247754}
                await writer.commit()
            pending_rerank_markets.update(skipped)

            async with maker() as mid_check:
                mid_rows = {
                    row.id: row
                    for row in (
                        await mid_check.execute(
                            select(FuturesOutcome).where(FuturesOutcome.market_id == 9247754)
                        )
                    ).scalars()
                }
                assert mid_rows[92477541].rank == 1
                assert mid_rows[92477542].rank == 1  # temporarily skipped while held

            await holder.commit()

        # Market now goes completely quiet (no further price writes). Retrying from
        # pending_rerank_markets converges the held sibling to rank 2 and clears the queue.
        async with maker() as quiet_writer:
            await quiet_writer.execute(text("SET LOCAL lock_timeout = '50ms'"))
            updated_cnt, still_skipped = await execute_rerank_with_tracking(
                quiet_writer,
                sorted(pending_rerank_markets),
                skip_locked=True,
                skip_tracking_execution=pm_rerank_skip_locked_tracking_execution,
            )
            assert updated_cnt == 1
            assert still_skipped == set()
            await quiet_writer.commit()
        pending_rerank_markets.difference_update({9247754} - still_skipped)
        assert pending_rerank_markets == set()

        async with maker() as verify_end:
            end_rows = {
                row.id: row
                for row in (
                    await verify_end.execute(
                        select(FuturesOutcome).where(FuturesOutcome.market_id == 9247754)
                    )
                ).scalars()
            }
            assert end_rows[92477541].rank == 1
            assert end_rows[92477542].rank == 2
    finally:
        await engine.dispose()
