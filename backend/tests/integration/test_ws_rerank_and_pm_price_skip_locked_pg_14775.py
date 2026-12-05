"""#14775 — Real-Postgres two-leg lock tests for WS rerank and PM single-unit writes.

Proves against real Postgres under `SET LOCAL lock_timeout = '50ms'` that:
1. `rerank_market_fields_stmt([m1, m2], skip_locked=True)` updates every unlocked
   leg's `rank` without raising `LockNotAvailableError` when another transaction
   holds a sibling leg in `m1`, then finishes the skipped leg once the holder
   commits.
2. Polymarket WS single-row standalone `chunk_price_update_execution(..., skip_units=...)`
   and `pm_rerank_market_fields_execution(..., skip_locked=True)` yield cleanly
   when the outcome is locked elsewhere, commit `0.62` and re-derive rank once
   the holder commits.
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
            "set BLEND_DEADLOCK_DATABASE_URL to run real-Postgres #14775 WS lock-yield "
            "verification (CI job `database-integration` provisions one)"
        ),
    ),
]


async def test_rerank_market_fields_skip_locked_yields_held_leg_and_converges_on_pg():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.database import Base
    from app.utils.futures_rank import rerank_market_fields_stmt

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
                        id=9247751,
                        name="PG Rerank Yield Market 1",
                        source="kalshi",
                        external_id="KXPG-14775-1",
                        status="open",
                        mutually_exclusive=True,
                        market_tier=1,
                    ),
                    FuturesMarket(
                        id=9247752,
                        name="PG Rerank Yield Market 2",
                        source="kalshi",
                        external_id="KXPG-14775-2",
                        status="open",
                        mutually_exclusive=True,
                        market_tier=1,
                    ),
                    FuturesOutcome(
                        id=92477511,
                        market_id=9247751,
                        name="Free Fav",
                        external_id="KXPG-14775-1A",
                        current_probability=0.70,
                        rank=2,
                        last_updated=now - timedelta(seconds=60),
                        price_changed_at=now - timedelta(seconds=60),
                    ),
                    FuturesOutcome(
                        id=92477512,
                        market_id=9247751,
                        name="Held Dog",
                        external_id="KXPG-14775-1B",
                        current_probability=0.30,
                        rank=1,
                        last_updated=now - timedelta(seconds=60),
                        price_changed_at=now - timedelta(seconds=60),
                    ),
                    FuturesOutcome(
                        id=92477521,
                        market_id=9247752,
                        name="Other Free",
                        external_id="KXPG-14775-2A",
                        current_probability=0.80,
                        rank=3,
                        last_updated=now - timedelta(seconds=60),
                        price_changed_at=now - timedelta(seconds=60),
                    ),
                ]
            )
            await seed_db.commit()

        # Connection A holds Held Dog (92477512) while Connection B reranks [9247751, 9247752].
        async with maker() as holder:
            await holder.execute(
                update(FuturesOutcome)
                .where(FuturesOutcome.id == 92477512)
                .values(last_updated=now)
            )
            async with maker() as writer:
                await writer.execute(text("SET LOCAL lock_timeout = '50ms'"))
                res = await writer.execute(
                    rerank_market_fields_stmt([9247751, 9247752], skip_locked=True)
                )
                assert res.rowcount == 2
                await writer.commit()
            await holder.commit()

        async with maker() as verify_mid:
            rows = {
                row.id: row.rank
                for row in (
                    await verify_mid.execute(
                        select(FuturesOutcome).where(
                            FuturesOutcome.market_id.in_([9247751, 9247752])
                        )
                    )
                ).scalars()
            }
            assert rows == {92477511: 1, 92477512: 1, 92477521: 1}

        async with maker() as writer_after:
            await writer_after.execute(text("SET LOCAL lock_timeout = '50ms'"))
            res_after = await writer_after.execute(
                rerank_market_fields_stmt([9247751, 9247752], skip_locked=True)
            )
            assert res_after.rowcount == 1
            await writer_after.commit()

        async with maker() as verify_end:
            rows_end = {
                row.id: row.rank
                for row in (
                    await verify_end.execute(
                        select(FuturesOutcome).where(
                            FuturesOutcome.market_id.in_([9247751, 9247752])
                        )
                    )
                ).scalars()
            }
            assert rows_end == {92477511: 1, 92477512: 2, 92477521: 1}
    finally:
        await engine.dispose()


async def test_pm_standalone_single_row_price_and_rerank_skip_locked_on_pg():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.database import Base
    from app.tasks.polymarket_ws import (
        chunk_price_update_execution,
        pm_rerank_market_fields_execution,
    )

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
                        id=9247753,
                        name="PG PM Standalone Yield",
                        source="polymarket",
                        external_id="0xpg14775",
                        status="open",
                        mutually_exclusive=True,
                        market_tier=1,
                    ),
                    FuturesOutcome(
                        id=92477531,
                        market_id=9247753,
                        name="Standalone Held",
                        external_id="0xpg14775-1",
                        current_probability=0.35,
                        rank=2,
                        last_updated=now - timedelta(seconds=60),
                        price_changed_at=now - timedelta(seconds=60),
                    ),
                    FuturesOutcome(
                        id=92477532,
                        market_id=9247753,
                        name="Standalone Rival",
                        external_id="0xpg14775-2",
                        current_probability=0.50,
                        rank=1,
                        last_updated=now - timedelta(seconds=60),
                        price_changed_at=now - timedelta(seconds=60),
                    ),
                ]
            )
            await seed_db.commit()

        stmt, params = chunk_price_update_execution(
            {92477531: 0.62}, force_ids={92477531}, skip_units={92477531: None}
        )
        rank_stmt, rank_params = pm_rerank_market_fields_execution(
            [9247753], skip_locked=True
        )

        # Holder locks 92477531; standalone skip_units yields cleanly without 55P03.
        async with maker() as holder:
            await holder.execute(
                update(FuturesOutcome)
                .where(FuturesOutcome.id == 92477531)
                .values(last_updated=now)
            )
            async with maker() as writer:
                await writer.execute(text("SET LOCAL lock_timeout = '50ms'"))
                rows_held = (await writer.execute(stmt, params)).mappings().all()
                assert len(rows_held) == 1
                assert rows_held[0]["id"] == 92477531
                assert rows_held[0]["skipped"] is True
                await writer.execute(rank_stmt, rank_params)
                await writer.commit()
            await holder.commit()

        # Once holder releases, next pass writes 0.62 and promotes rank to 1.
        async with maker() as writer_after:
            await writer_after.execute(text("SET LOCAL lock_timeout = '50ms'"))
            rows_written = (await writer_after.execute(stmt, params)).mappings().all()
            assert len(rows_written) == 1
            assert rows_written[0]["id"] == 92477531
            assert rows_written[0]["skipped"] is False
            await writer_after.execute(rank_stmt, rank_params)
            await writer_after.commit()

        async with maker() as verify_end:
            rows_end = {
                row.id: row
                for row in (
                    await verify_end.execute(
                        select(FuturesOutcome).where(FuturesOutcome.market_id == 9247753)
                    )
                ).scalars()
            }
            assert float(rows_end[92477531].current_probability) == pytest.approx(0.62)
            assert rows_end[92477531].rank == 1
            assert rows_end[92477532].rank == 2
    finally:
        await engine.dispose()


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
