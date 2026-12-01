"""Real-PostgreSQL equivalence, planted faults, Condition 1 & 2 tests (#14002 Order #3)."""

from __future__ import annotations

import os
import pathlib
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from time import perf_counter
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.models import (
    Base,
    FuturesChartCache,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
)
from app.routes import futures as futures_route
from app.services.futures_chart_cache import (
    CHART_CACHE_SCHEMA_VERSION,
    bin_start_utc,
    enforce_futures_chart_cache_limits,
    fill_futures_chart_cache_scope_async,
    maintain_futures_chart_cache_async,
    mark_futures_chart_cache_dirty,
    market_scope_key,
    read_cached_market_rows,
    read_cached_single_outcome_history,
    select_futures_chart_cache_candidates,
    single_outcome_bucket_seconds,
    single_outcome_scope_key,
)
from app.tasks.retention import _TABLE_CONFIG, _collapse_partition_sql
from app.utils.kalshi_archive_reader import ArchiveHistory

DB_URL = (
    os.environ.get("SEARCH_TEST_DATABASE_URL")
    or os.environ.get("TEST_DATABASE_URL")
)
UTC = timezone.utc

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL / TEST_DATABASE_URL to run the "
            "#14002 futures_chart_cache real-Postgres tests"
        ),
    ),
]

_WANTED_TABLES = [
    Base.metadata.tables[name]
    for name in (
        "sports",
        "teams",
        "venues",
        "events",
        "futures_markets",
        "futures_outcomes",
        "futures_odds_snapshots",
        "futures_chart_cache",
    )
]


def _sa_asyncpg_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://") :]
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url[len("postgres://") :]
    return url


def _raw_pg_url(url: str) -> str:
    return _sa_asyncpg_url(url).replace("postgresql+asyncpg://", "postgresql://", 1)


@asynccontextmanager
async def _isolated_pg_schema():
    assert DB_URL
    sa_url = _sa_asyncpg_url(DB_URL)
    raw_url = _raw_pg_url(DB_URL)
    schema = f"futures_cc_14002_{uuid.uuid4().hex[:12]}"

    conn = await asyncpg.connect(raw_url)
    try:
        await conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        await conn.execute(f"CREATE SCHEMA {schema}")
    finally:
        await conn.close()

    engine = create_async_engine(
        sa_url,
        pool_size=2,
        max_overflow=0,
        connect_args={"server_settings": {"search_path": schema}},
    )
    try:
        async with engine.begin() as sa_conn:
            await sa_conn.run_sync(
                lambda sync_conn: Base.metadata.create_all(sync_conn, tables=_WANTED_TABLES)
            )
            await sa_conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_fos_outcome_captured "
                    "ON futures_odds_snapshots (outcome_id, captured_at)"
                )
            )
            await sa_conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS "
                    "ix_futures_odds_snapshots_outcome_bookmaker_captured "
                    "ON futures_odds_snapshots (outcome_id, bookmaker, captured_at)"
                )
            )
        yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    finally:
        await engine.dispose()
        drop_conn = await asyncpg.connect(raw_url)
        try:
            await drop_conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        finally:
            await drop_conn.close()


async def _run_history(
    session: AsyncSession,
    market_id: int,
    *,
    hours: int,
    outcome_id: int | None,
    history_range: str | None = None,
    bypass_cache: bool = False,
):
    async def _no_so_cache(*args, **kwargs):
        _ = (args, kwargs)
        from app.services.futures_chart_cache import SingleOutcomeCacheReadResult

        return SingleOutcomeCacheReadResult(
            hit=False, reason="bypass", field_rows=[], target_ts=set()
        )

    async def _no_mkt_cache(*args, **kwargs):
        _ = (args, kwargs)
        from app.services.futures_chart_cache import MarketRowsCacheReadResult

        return MarketRowsCacheReadResult(hit=False, reason="bypass", rows=[])

    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "add_history_steps", AsyncMock()),
        patch.object(futures_route, "out_legs_by_market", AsyncMock(return_value={})),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
    ):
        if bypass_cache:
            with (
                patch.object(futures_route, "_read_cached_single_outcome_history", _no_so_cache),
                patch.object(futures_route, "_read_cached_market_rows", _no_mkt_cache),
            ):
                return await futures_route.get_futures_history(
                    market_id,
                    outcome_id=outcome_id,
                    hours=hours,
                    top_n=12,
                    champion=None,
                    db=session,
                    history_range=history_range,
                )
        return await futures_route.get_futures_history(
            market_id,
            outcome_id=outcome_id,
            hours=hours,
            top_n=12,
            champion=None,
            db=session,
            history_range=history_range,
        )


async def _run_timeline(
    session: AsyncSession,
    market_id: int,
    *,
    hours: int,
    history_range: str | None = None,
    bypass_cache: bool = False,
):
    async def _no_mkt_cache(*args, **kwargs):
        _ = (args, kwargs)
        from app.services.futures_chart_cache import MarketRowsCacheReadResult

        return MarketRowsCacheReadResult(hit=False, reason="bypass", rows=[])

    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_unsupported_opening_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
    ):
        if bypass_cache:
            with patch.object(futures_route, "_read_cached_market_rows", _no_mkt_cache):
                return await futures_route.get_probability_timeline(
                    market_id,
                    top=10,
                    hours=hours,
                    db=session,
                    history_range=history_range,
                )
        return await futures_route.get_probability_timeline(
            market_id,
            top=10,
            hours=hours,
            db=session,
            history_range=history_range,
        )


async def _seed_dense_market(
    s: AsyncSession,
    *,
    market_id: int,
    n_outcomes: int,
    n_instants: int,
    step_hours: float,
    end_ts: datetime,
    mutually_exclusive: bool = True,
    source: str = "odds_api",
) -> tuple[FuturesMarket, list[int]]:
    market = FuturesMarket(
        id=market_id,
        source=source,
        external_id=f"m-{market_id}",
        name=f"Synthetic Futures Market {market_id}",
        category="championship",
        status="open",
        mutually_exclusive=mutually_exclusive,
        volume=1_000_000,
        volume_24h=100_000,
    )
    s.add(market)
    await s.flush()

    oids: list[int] = []
    for idx in range(n_outcomes):
        oid = market_id * 1000 + idx + 1
        prob = 0.28 if idx == 0 else (0.72 / max(1, n_outcomes - 1))
        s.add(
            FuturesOutcome(
                id=oid,
                market_id=market_id,
                external_id=f"{market_id}-o-{idx}",
                name=f"Contender {idx}",
                current_probability=prob,
                current_yes_bid=prob,
                current_yes_ask=prob,
                last_updated=end_ts,
            )
        )
        oids.append(oid)
    await s.flush()

    start_ts = end_ts - timedelta(hours=step_hours * max(1, n_instants - 1))
    batch: list[dict] = []
    for step in range(n_instants):
        ts = start_ts + timedelta(hours=step_hours * step)
        bump = 0.12 if (n_instants // 3 <= step < n_instants // 3 + 3) else 0.0
        drop = 0.08 if (2 * n_instants // 3 <= step < 2 * n_instants // 3 + 3) else 0.0
        drift = ((step % 11) - 5) * 0.002
        p0 = max(0.05, min(0.80, 0.28 + bump - drop + drift))
        rem = (1.0 - p0) / max(1, n_outcomes - 1)
        scale = 1.15 if mutually_exclusive else 1.0
        for idx, oid in enumerate(oids):
            p = (p0 if idx == 0 else rem) * scale
            batch.append(
                {
                    "outcome_id": oid,
                    "bookmaker": "book_a",
                    "probability": round(p, 6),
                    "yes_bid": round(p, 4),
                    "yes_ask": round(min(0.99, p + 0.01), 4),
                    "last_price": round(p, 4),
                    "captured_at": ts,
                    "reading_count": 1,
                }
            )
            if len(batch) >= 5000:
                await s.execute(insert(FuturesOddsSnapshot), batch)
                batch.clear()
    if batch:
        await s.execute(insert(FuturesOddsSnapshot), batch)
    await s.commit()
    return market, oids


def _history_points_by_outcome(payload: dict) -> dict[int, list[tuple[str, float]]]:
    return {
        o["outcome_id"]: [(pt["timestamp"], round(float(pt["probability"]), 6)) for pt in o["history"]]
        for o in payload["outcomes"]
    }


async def test_cached_equals_live_single_outcome_exclusive_and_non_exclusive_180d_pg():
    """Verify point-for-point cached == live and <2s cold read on 50-outcome 180d markets."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=20)
        for idx, me in enumerate((True, False)):
            market_id = 8100 + idx
            async with Session() as s:
                _, oids = await _seed_dense_market(
                    s,
                    market_id=market_id,
                    n_outcomes=50,
                    n_instants=710,  # 6h cadence across 177.5 days (>360 dense)
                    step_hours=6.0,
                    end_ts=now,
                    mutually_exclusive=me,
                    source="kalshi" if not me else "odds_api",
                )
            leader_oid = oids[0]
            scope_key = single_outcome_scope_key(leader_oid, 4320)

            async with Session() as s:
                live = await _run_history(
                    s, market_id, hours=4320, outcome_id=leader_oid, bypass_cache=True
                )

            async with Session() as s:
                fill_summary = await fill_futures_chart_cache_scope_async(
                    s, market_id, scope_key, now=now + timedelta(minutes=5)
                )
                assert fill_summary["terminal"] == "complete"
                assert fill_summary["slices_completed"] >= 1

            async with Session() as s:
                t0 = perf_counter()
                cached = await _run_history(
                    s, market_id, hours=4320, outcome_id=leader_oid, bypass_cache=False
                )
                elapsed_s = perf_counter() - t0
                assert elapsed_s < 2.0, f"cold cached read took {elapsed_s:.3f}s (>=2s)"
                assert _history_points_by_outcome(cached) == _history_points_by_outcome(live)


async def test_cached_equals_live_sparse_and_whole_market_history_and_timeline_pg():
    """Verify sparse single-outcome plus market:h168, market:h4320, & market:full parity."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=20)
        async with Session() as s:
            _, oids = await _seed_dense_market(
                s,
                market_id=8201,
                n_outcomes=12,
                n_instants=120,  # <= 360 sparse across 175 days (35h cadence)
                step_hours=35.0,
                end_ts=now,
                mutually_exclusive=True,
                source="odds_api",
            )
        target_oid = oids[0]
        fill_now = now + timedelta(minutes=5)

        scopes = [
            single_outcome_scope_key(target_oid, 4320),
            market_scope_key(hours=168),
            market_scope_key(hours=4320),
            market_scope_key(full_range=True),
        ]
        async with Session() as s:
            for sk in scopes:
                res = await fill_futures_chart_cache_scope_async(s, 8201, sk, now=fill_now)
                assert res["terminal"] == "complete"

        async with Session() as s:
            live_so = await _run_history(s, 8201, hours=4320, outcome_id=target_oid, bypass_cache=True)
            cached_so = await _run_history(s, 8201, hours=4320, outcome_id=target_oid, bypass_cache=False)
            assert _history_points_by_outcome(cached_so) == _history_points_by_outcome(live_so)

            for hours, h_range in ((168, None), (4320, None), (168, "full")):
                live_h = await _run_history(
                    s, 8201, hours=hours, outcome_id=None, history_range=h_range, bypass_cache=True
                )
                cached_h = await _run_history(
                    s, 8201, hours=hours, outcome_id=None, history_range=h_range, bypass_cache=False
                )
                assert _history_points_by_outcome(cached_h) == _history_points_by_outcome(live_h)

            for hours, h_range in ((4320, None), (168, "full")):
                live_tl = await _run_timeline(
                    s, 8201, hours=hours, history_range=h_range, bypass_cache=True
                )
                cached_tl = await _run_timeline(
                    s, 8201, hours=hours, history_range=h_range, bypass_cache=False
                )
                assert cached_tl["timeline"] == live_tl["timeline"]


async def test_planted_faults_live_tail_fingerprint_and_late_historical_write_pg():
    """Verify all 3 drift guards: live tail stitching, fingerprint bypass, dirty late write."""
    async with _isolated_pg_schema() as Session:
        base_now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=3)
        async with Session() as s:
            _, oids = await _seed_dense_market(
                s,
                market_id=8301,
                n_outcomes=6,
                n_instants=500,
                step_hours=8.0,
                end_ts=base_now - timedelta(hours=2),
                mutually_exclusive=True,
                source="odds_api",
            )
        target_oid = oids[0]
        so_scope = single_outcome_scope_key(target_oid, 4320)
        mkt_scope = market_scope_key(hours=4320)

        async with Session() as s:
            assert (await fill_futures_chart_cache_scope_async(s, 8301, so_scope, now=base_now))["terminal"] == "complete"
            assert (await fill_futures_chart_cache_scope_async(s, 8301, mkt_scope, now=base_now))["terminal"] == "complete"

        # Planted Fault 1: new live snapshots written AFTER cache tail_from.
        tail_ts = base_now + timedelta(minutes=30)
        async with Session() as s:
            rows = []
            for idx, oid in enumerate(oids):
                p = 0.62 if idx == 0 else (0.38 / (len(oids) - 1))
                rows.append(
                    {
                        "outcome_id": oid,
                        "bookmaker": "book_a",
                        "probability": p,
                        "yes_bid": p,
                        "yes_ask": p + 0.01,
                        "last_price": p,
                        "captured_at": tail_ts,
                        "reading_count": 1,
                    }
                )
            await s.execute(insert(FuturesOddsSnapshot), rows)
            await s.commit()

            live_so = await _run_history(s, 8301, hours=4320, outcome_id=target_oid, bypass_cache=True)
            cached_so = await _run_history(s, 8301, hours=4320, outcome_id=target_oid, bypass_cache=False)
            assert _history_points_by_outcome(cached_so) == _history_points_by_outcome(live_so)
            live_mkt = await _run_history(s, 8301, hours=4320, outcome_id=None, bypass_cache=True)
            cached_mkt = await _run_history(s, 8301, hours=4320, outcome_id=None, bypass_cache=False)
            assert _history_points_by_outcome(cached_mkt) == _history_points_by_outcome(live_mkt)

        # Planted Fault 2: late historical row behind watermark + mark_futures_chart_cache_dirty.
        late_ts = base_now - timedelta(days=20)
        async with Session() as s:
            await s.execute(
                insert(FuturesOddsSnapshot),
                [
                    {
                        "outcome_id": target_oid,
                        "bookmaker": "book_a",
                        "probability": 0.88,
                        "yes_bid": 0.88,
                        "yes_ask": 0.89,
                        "last_price": 0.88,
                        "captured_at": late_ts,
                        "reading_count": 1,
                    }
                ],
            )
            marked = await mark_futures_chart_cache_dirty(s, [target_oid], earliest_ts=late_ts)
            await s.commit()
            assert marked == 2

            res_dirty = await read_cached_market_rows(
                s,
                market=await s.get(FuturesMarket, 8301),
                all_outcome_ids=oids,
                cutoff=base_now - timedelta(hours=4320),
                hours=4320,
                enqueue_on_miss=False,
            )
            assert res_dirty.hit is False
            assert res_dirty.reason == "dirty"

            # Rebuild dirty caches incrementally and confirm restored parity.
            assert (await fill_futures_chart_cache_scope_async(s, 8301, so_scope))["terminal"] == "complete"
            assert (await fill_futures_chart_cache_scope_async(s, 8301, mkt_scope))["terminal"] == "complete"
            live_after = await _run_history(s, 8301, hours=4320, outcome_id=target_oid, bypass_cache=True)
            cached_after = await _run_history(s, 8301, hours=4320, outcome_id=target_oid, bypass_cache=False)
            assert _history_points_by_outcome(cached_after) == _history_points_by_outcome(live_after)

        # Planted Fault 3: board fingerprint changed post-cache (mutually_exclusive flipped).
        async with Session() as s:
            await s.execute(
                update(FuturesMarket).where(FuturesMarket.id == 8301).values(mutually_exclusive=False)
            )
            await s.commit()
            res_fp = await read_cached_single_outcome_history(
                s,
                market=await s.get(FuturesMarket, 8301),
                target_outcome_id=target_oid,
                all_outcome_ids=oids,
                cutoff=base_now - timedelta(hours=4320),
                hours=4320,
                enqueue_on_miss=False,
            )
            assert res_fp.hit is False
            assert res_fp.reason == "fingerprint_mismatch"


async def test_condition1_before_and_after_nightly_collapse_without_dirty_mark_pg():
    """Condition 1 (#14185): verify cached-before-fold vs live-after-fold WITHOUT retention dirty mark."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=10)
        # Seed a 500-instant series (180d, ~8.5h spacing) including flat runs older than 48h.
        async with Session() as s:
            market = FuturesMarket(
                id=8401,
                source="odds_api",
                external_id="m-8401",
                name="Collapse Condition 1 Market",
                category="championship",
                status="open",
                mutually_exclusive=True,
                volume=500_000,
            )
            s.add(market)
            await s.flush()
            oids = [84010, 84011]
            for idx, oid in enumerate(oids):
                s.add(
                    FuturesOutcome(
                        id=oid,
                        market_id=8401,
                        external_id=f"c1-{idx}",
                        name=f"Contender {idx}",
                        current_probability=0.5,
                        current_yes_bid=0.5,
                        current_yes_ask=0.5,
                        last_updated=now,
                    )
                )
            await s.flush()

            # Build 400 regular 4h instants ending 10h before `now` so the middle run [180h..50h ago] is flat.
            rows = []
            start = now - timedelta(hours=1600)
            for i in range(400):
                ts = start + timedelta(hours=4 * i)
                # Step price at index 0..49 -> 0.40, 50..349 -> 0.50 (300 identical!), 350..399 -> 0.60
                if i < 50:
                    p0 = 0.40
                elif i < 350:
                    p0 = 0.50
                else:
                    p0 = 0.60
                p1 = 1.0 - p0
                for oid, p in ((oids[0], p0), (oids[1], p1)):
                    rows.append(
                        {
                            "outcome_id": oid,
                            "bookmaker": "book_a",
                            "probability": p,
                            "yes_bid": p,
                            "yes_ask": round(p + 0.01, 4),
                            "last_price": p,
                            "captured_at": ts,
                            "reading_count": 1,
                        }
                    )
            await s.execute(insert(FuturesOddsSnapshot), rows)
            await s.commit()

        # Fill both market:h4320 and single-outcome outcome:84010:h4320 BEFORE collapse.
        async with Session() as s:
            assert (await fill_futures_chart_cache_scope_async(s, 8401, market_scope_key(hours=4320), now=now))["terminal"] == "complete"
            assert (await fill_futures_chart_cache_scope_async(s, 8401, single_outcome_scope_key(84010, 4320), now=now))["terminal"] == "complete"

        # Now run real retention collapse SQL across ALL older rows (< now - 48h) WITHOUT dirty marking.
        collapse_cutoff = now - timedelta(hours=48)
        async with Session() as s:
            for oid in oids:
                deleted, updated = await _collapse_partition_sql(
                    s, _TABLE_CONFIG["futures"], oid, collapse_cutoff
                )
                assert deleted > 0
                assert updated > 0
            await s.commit()

        # Compare cached-before-fold vs live-after-fold across all three surfaces!
        async with Session() as s:
            cached_mkt = await _run_history(s, 8401, hours=4320, outcome_id=None, bypass_cache=False)
            live_mkt = await _run_history(s, 8401, hours=4320, outcome_id=None, bypass_cache=True)
            assert _history_points_by_outcome(cached_mkt) == _history_points_by_outcome(live_mkt)

            cached_tl = await _run_timeline(s, 8401, hours=4320, bypass_cache=False)
            live_tl = await _run_timeline(s, 8401, hours=4320, bypass_cache=True)
            assert cached_tl["timeline"] == live_tl["timeline"]

            cached_so = await _run_history(s, 8401, hours=4320, outcome_id=84010, bypass_cache=False)
            live_so = await _run_history(s, 8401, hours=4320, outcome_id=84010, bypass_cache=True)
            assert _history_points_by_outcome(cached_so) == _history_points_by_outcome(live_so)


async def test_resumable_stop_refresh_settled_and_lru_eviction_pg():
    """Verify settled >24h stops scheduled refreshes & LRU enforces scope/byte caps safely."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        async with Session() as s:
            m1, oids1 = await _seed_dense_market(
                s, market_id=8501, n_outcomes=3, n_instants=20, step_hours=12.0, end_ts=now - timedelta(hours=25)
            )
            await s.execute(
                update(FuturesMarket)
                .where(FuturesMarket.id == 8501)
                .values(status="resolved", settled_at=now - timedelta(hours=30))
            )
            await s.commit()
            assert (await fill_futures_chart_cache_scope_async(s, 8501, market_scope_key(hours=4320), now=now))["terminal"] == "complete"
            # Mark watermark older than 6h refresh threshold (8h ago), yet >= settled_at (30h ago):
            await s.execute(
                update(FuturesChartCache)
                .where(FuturesChartCache.market_id == 8501)
                .values(watermark_captured_at=now - timedelta(hours=8))
            )
            await s.commit()

            candidates = await select_futures_chart_cache_candidates(s, now=now)
            assert (8501, "market:h4320") not in candidates

            # Add extra scope and test byte-ceiling eviction never deletes futures_odds_snapshots.
            assert (await fill_futures_chart_cache_scope_async(s, 8501, market_scope_key(hours=168), now=now))["terminal"] == "complete"
            await s.execute(
                update(FuturesChartCache)
                .where(FuturesChartCache.market_id == 8501, FuturesChartCache.scope_key == "market:h168")
                .values(last_read_at=now - timedelta(hours=2))
            )
            await s.commit()
            snap_before = (await s.execute(select(func.count(FuturesOddsSnapshot.id)))).scalar_one()
            ev = await enforce_futures_chart_cache_limits(s, now=now, max_scopes=1, max_payload_bytes=10_000_000)
            snap_after = (await s.execute(select(func.count(FuturesOddsSnapshot.id)))).scalar_one()
            assert ev["evicted_cache_rows"] == 1
            assert ev["table_rows"] == 1
            assert snap_after == snap_before


async def test_condition2_measure_compressed_bytes_realistic_180d_scopes_pg():
    """Condition 2: measure realistic 180d compressed bytes + project 2,500-scope ceiling."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)
        lines: list[str] = ["Condition 2 — Realistic 180-Day futures_chart_cache Byte Measurements (PG14):"]

        # Scenario A: 50-outcome, 180d (2,160 2h instants = 108,000 raw snapshots)
        async with Session() as s:
            _, oids50 = await _seed_dense_market(
                s, market_id=8601, n_outcomes=50, n_instants=2160, step_hours=2.0, end_ts=now
            )
            r_so50 = await fill_futures_chart_cache_scope_async(
                s, 8601, single_outcome_scope_key(oids50[0], 4320), now=now
            )
            r_mkt50 = await fill_futures_chart_cache_scope_async(
                s, 8601, market_scope_key(hours=4320), now=now
            )
            assert r_so50["terminal"] == "complete"
            assert r_mkt50["terminal"] == "complete"
            lines.append(
                f"- 50-outcome 180d single-outcome (dense): {r_so50['payload_bytes']:,} B compressed "
                f"({r_so50['row_count']:,} thinned rows kept)"
            )
            lines.append(
                f"- 50-outcome 180d market:h4320 (unthinned): {r_mkt50['payload_bytes']:,} B compressed "
                f"({r_mkt50['row_count']:,} raw rows)"
            )

        # Scenario B: 240-outcome dense single-outcome (Market #3 scale: 500 instants = 120,000 raw snapshots)
        async with Session() as s:
            _, oids240 = await _seed_dense_market(
                s, market_id=8602, n_outcomes=240, n_instants=500, step_hours=8.5, end_ts=now
            )
            r_so240 = await fill_futures_chart_cache_scope_async(
                s, 8602, single_outcome_scope_key(oids240[0], 4320), now=now
            )
            assert r_so240["terminal"] == "complete"
            lines.append(
                f"- 240-outcome 180d single-outcome (Market #3 scale): {r_so240['payload_bytes']:,} B compressed "
                f"({r_so240['row_count']:,} thinned rows kept)"
            )

            rel_bytes = (
                await s.execute(text("SELECT pg_total_relation_size('futures_chart_cache')"))
            ).scalar_one()
            max_scope_bytes = max(r_so50["payload_bytes"], r_mkt50["payload_bytes"], r_so240["payload_bytes"])
            projected_2500_so50_mib = (r_so50["payload_bytes"] * 2500) / (1024 * 1024)
            projected_2500_so240_mib = (r_so240["payload_bytes"] * 2500) / (1024 * 1024)
            lines.append(f"- Measured test relation pg_total_relation_size (3 scopes): {int(rel_bytes):,} B")
            lines.append(f"- Largest measured single scope: {max_scope_bytes:,} B ({max_scope_bytes / (1024*1024):.3f} MiB)")
            lines.append(f"- Projected 2,500 x typical 50-outcome 180d single-outcome scope: {projected_2500_so50_mib:.1f} MiB compressed")
            lines.append(
                f"- Uncapped 2,500 x 240-outcome scope would be {projected_2500_so240_mib:.1f} MiB, "
                "so byte cap (<= 256 MiB payload) evicts oldest rows first"
            )
            lines.append("- Enforced global ceiling: <= 2,500 scopes AND <= 256 MiB compressed payload (< 512 MiB total relation)")

            out_path = pathlib.Path(
                "/Users/bain/.gemini/antigravity/brain/50ef0617-299c-4bf1-b2bf-7857bc018968/scratch/14002_order3_bytes.txt"
            )
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text("\n".join(lines) + "\n")

            assert max_scope_bytes < 2 * 1024 * 1024
            assert projected_2500_so50_mib < 256.0

            snap_before = (
                await s.execute(select(func.count(FuturesOddsSnapshot.id)))
            ).scalar_one()
            ev = await enforce_futures_chart_cache_limits(
                s, now=now, max_scopes=2500, max_payload_bytes=500_000
            )
            snap_after = (
                await s.execute(select(func.count(FuturesOddsSnapshot.id)))
            ).scalar_one()
            assert ev["table_bytes"] <= 500_000
            assert ev["evicted_cache_rows"] >= 1
            assert snap_after == snap_before
