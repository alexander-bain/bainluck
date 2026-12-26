"""Real-PostgreSQL equivalence, planted faults, Condition 1 & 2 tests (#14002 Order #3)."""

from __future__ import annotations

import logging
import os
import uuid
from contextlib import asynccontextmanager, contextmanager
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
from app.services import futures_chart_cache as futures_cc_service
from app.services.futures_chart_cache import (
    bin_start_utc,
    decode_cached_rows_payload,
    encode_cached_rows_payload,
    enforce_futures_chart_cache_limits,
    ensure_utc,
    fill_futures_chart_cache_scope_async,
    maintain_futures_chart_cache_async,
    mark_futures_chart_cache_dirty,
    market_scope_key,
    read_cached_market_rows,
    read_cached_single_outcome_history,
    select_futures_chart_cache_candidates,
    single_outcome_scope_key,
)
from app.tasks.retention import _TABLE_CONFIG, _collapse_partition_sql
from app.utils import futures_single_outcome_history as futures_so_hist
from app.utils.folded_futures_snapshots import FoldedSnapshotPoint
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


def _extract_history_series(payload: dict, outcome_id: int) -> list[tuple[datetime, float]]:
    for o in payload["outcomes"]:
        if o["outcome_id"] == outcome_id:
            return sorted(
                (ensure_utc(datetime.fromisoformat(pt["timestamp"])), float(pt["probability"]))
                for pt in o["history"]
            )
    return []


def _extract_timeline_series(payload: dict, outcome_name: str) -> list[tuple[datetime, float]]:
    pts: list[tuple[datetime, float]] = []
    for entry in payload["timeline"]:
        if outcome_name in entry["outcomes"]:
            pts.append(
                (
                    ensure_utc(datetime.fromisoformat(entry["timestamp"])),
                    float(entry["outcomes"][outcome_name]),
                )
            )
    pts.sort(key=lambda item: item[0])
    return pts


def _eval_step_fn(pts: list[tuple[datetime, float]], ts: datetime) -> float:
    assert pts and ts >= pts[0][0], f"ts {ts} precedes chart start {pts[0][0] if pts else None}"
    val = pts[0][1]
    for pt_ts, pt_val in pts:
        if pt_ts <= ts:
            val = pt_val
        else:
            break
    return val


def _step_instants(
    pts: list[tuple[datetime, float]], *, tol: float = 0.005
) -> list[tuple[datetime, float]]:
    if not pts:
        return []
    steps = [pts[0]]
    last_val = pts[0][1]
    for ts, val in pts[1:]:
        if abs(val - last_val) > tol:
            steps.append((ts, val))
            last_val = val
    return steps


def _assert_same_chart_as_function(
    cached_pts: list[tuple[datetime, float]],
    live_pts: list[tuple[datetime, float]],
    *,
    max_err: float = 0.005,
    label: str = "",
) -> None:
    assert cached_pts and live_pts, f"{label}: empty series"
    assert cached_pts[0][0] == live_pts[0][0], (
        f"{label}: first instant mismatch cached={cached_pts[0][0]} live={live_pts[0][0]}"
    )
    assert cached_pts[-1][0] == live_pts[-1][0], (
        f"{label}: last instant mismatch cached={cached_pts[-1][0]} live={live_pts[-1][0]}"
    )
    for ts, live_val in live_pts:
        cached_val = _eval_step_fn(cached_pts, ts)
        assert abs(cached_val - live_val) <= max_err, (
            f"{label}: value mismatch at {ts}: cached={cached_val} live={live_val}"
        )
    cached_steps = _step_instants(cached_pts, tol=max_err)
    live_steps = _step_instants(live_pts, tol=max_err)
    assert [ts for ts, _ in cached_steps] == [ts for ts, _ in live_steps], (
        f"{label}: step instants differ:\n  cached={cached_steps}\n  live={live_steps}"
    )
    for (cts, cval), (lts, lval) in zip(cached_steps, live_steps):
        assert cts == lts
        assert abs(cval - lval) <= max_err


def _aligned_tail_and_collapse_window(real_now: datetime) -> tuple[datetime, datetime, datetime]:
    """Return ``(tail_from, collapse_cutoff, mismatch_a_end)`` on an exact 36h boundary.

    Guarantees ``tail_from < real_now`` with age < 48h (cache hits without staleness
    bypass), exact alignment with both 36h dense buckets and 1h market buckets, and
    headroom before ``real_now`` for folds strictly after ``tail_from``.
    """
    t_anchor = bin_start_utc(real_now, 129600)
    since_anchor = real_now - t_anchor
    if since_anchor >= timedelta(hours=14):
        tail_from = t_anchor
        return tail_from, real_now - timedelta(hours=1), tail_from + timedelta(hours=10)
    if since_anchor < timedelta(hours=11):
        tail_from = t_anchor - timedelta(hours=36)
        return tail_from, real_now - timedelta(hours=12), tail_from + timedelta(hours=12)
    tail_from = t_anchor
    return tail_from, real_now - timedelta(hours=1), tail_from + timedelta(hours=8)


async def _seed_geometry_market(
    s: AsyncSession,
    *,
    market_id: int,
    step_points: list[tuple[datetime, float]],
    mutually_exclusive: bool = True,
    source: str = "odds_api",
) -> list[int]:
    end_ts = max(ts for ts, _ in step_points)
    market = FuturesMarket(
        id=market_id,
        source=source,
        external_id=f"m-{market_id}",
        name=f"Condition Market {market_id}",
        category="championship",
        status="open",
        mutually_exclusive=mutually_exclusive,
        volume=500_000,
    )
    s.add(market)
    await s.flush()
    oids = [market_id * 100 + 1, market_id * 100 + 2]
    for idx, oid in enumerate(oids):
        s.add(
            FuturesOutcome(
                id=oid,
                market_id=market_id,
                external_id=f"c-{market_id}-{idx}",
                name=f"Contender {idx}",
                current_probability=0.5,
                current_yes_bid=0.5,
                current_yes_ask=0.51,
                last_updated=end_ts,
            )
        )
    await s.flush()
    rows = []
    for ts, p0 in step_points:
        p1 = round(1.0 - p0, 6)
        for oid, p in ((oids[0], p0), (oids[1], p1)):
            rows.append(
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
    await s.execute(insert(FuturesOddsSnapshot), rows)
    await s.commit()
    return oids


@contextmanager
def _freeze_utc(fixed_now: datetime):
    target_now = ensure_utc(fixed_now)

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return datetime(
                    target_now.year,
                    target_now.month,
                    target_now.day,
                    target_now.hour,
                    target_now.minute,
                    target_now.second,
                    target_now.microsecond,
                )
            return datetime(
                target_now.year,
                target_now.month,
                target_now.day,
                target_now.hour,
                target_now.minute,
                target_now.second,
                target_now.microsecond,
                tzinfo=UTC,
            ).astimezone(tz)

    with (
        patch.object(futures_route, "datetime", _FrozenDatetime),
        patch.object(futures_cc_service, "datetime", _FrozenDatetime),
        patch.object(futures_so_hist, "datetime", _FrozenDatetime),
    ):
        yield


async def test_condition1_step_function_parity_all_fold_geometries_pg():
    """Condition 1 (Option A): cached-before-fold == live-after-fold AND cached-after-fold == live-after-fold
    as step functions across Mismatch A, <tail_from (with mid-bucket plateau), ==tail_from end,
    ==tail_from start, >tail_from, and crossing cutoff < tail_from on all three chart routes.
    """
    async with _isolated_pg_schema() as Session:
        real_now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        tail_from, collapse_cutoff, ma_end = _aligned_tail_and_collapse_window(real_now)
        horizon_cutoff = real_now - timedelta(hours=4320)
        ma_start = ma_end - timedelta(hours=22)  # 12 points @ 2h = 22h straddling tail_from

        def _bg_dense_points() -> list[tuple[datetime, float]]:
            pts: list[tuple[datetime, float]] = []
            first_b_end = bin_start_utc(horizon_cutoff, 129600) + timedelta(hours=36)
            # Crossing cutoff < tail_from: plateau spanning [cutoff - 4h .. first_b_end - 2h]
            # with explicit readings at cutoff - 4h and exact horizon_cutoff.
            t_p = horizon_cutoff - timedelta(hours=4)
            while t_p < first_b_end:
                pts.append((t_p, 0.18))
                t_p += timedelta(hours=4)
            # 380 distinct instants starting at first_b_end so single-outcome routes take dense mode (>360).
            for idx in range(380):
                p = 0.22 + ((idx % 17) * 0.004)
                pts.append((first_b_end + timedelta(hours=2 * idx), round(p, 6)))
            return pts

        # Scenario 1 (exclusive + non-exclusive):
        #   - crossing cutoff < tail_from
        #   - strictly < tail_from with mid-bucket plateau (0.30 -> 0.80 -> 0.50 inside ONE 36h bucket!)
        #   - Mismatch A (12 points / 22h straddling tail_from)
        #   - strictly > tail_from
        b_mid = tail_from - timedelta(hours=72)
        assert ma_end < collapse_cutoff
        sc1_pts = _bg_dense_points() + [
            (b_mid, 0.30),
            (b_mid + timedelta(hours=4), 0.80),
            (b_mid + timedelta(hours=8), 0.50),
            (b_mid + timedelta(hours=12), 0.50),
            (b_mid + timedelta(hours=16), 0.50),
            (b_mid + timedelta(hours=20), 0.50),
            (b_mid + timedelta(hours=24), 0.50),
            (b_mid + timedelta(hours=28), 0.62),
            *[
                (ma_start + timedelta(hours=2 * i), 0.44)
                for i in range(12)
            ],
            (ma_end + timedelta(hours=1), 0.67),
            (real_now - timedelta(minutes=20), 0.71),
        ]

        # Scenario 2: ending ON tail_from (valid_until == tail_from) + strictly > tail_from fold.
        sc2_pts = _bg_dense_points() + [
            (tail_from - timedelta(hours=12), 0.36),
            (tail_from - timedelta(hours=8), 0.36),
            (tail_from - timedelta(hours=4), 0.36),
            (tail_from, 0.36),
            (tail_from + timedelta(hours=2), 0.52),
            (tail_from + timedelta(hours=4), 0.52),
            (tail_from + timedelta(hours=6), 0.52),
            (tail_from + timedelta(hours=8), 0.52),
            (tail_from + timedelta(hours=10), 0.69),
            (real_now - timedelta(minutes=20), 0.73),
        ]

        # Scenario 3: starting ON tail_from (captured_at == tail_from).
        sc3_pts = _bg_dense_points() + [
            (tail_from - timedelta(hours=2), 0.25),
            (tail_from, 0.64),
            (tail_from + timedelta(hours=2), 0.64),
            (tail_from + timedelta(hours=4), 0.64),
            (tail_from + timedelta(hours=6), 0.64),
            (tail_from + timedelta(hours=8), 0.64),
            (tail_from + timedelta(hours=10), 0.35),
            (real_now - timedelta(minutes=20), 0.41),
        ]

        scenarios = [
            ("sc1_mismatchA_midbucket_cutoff", 8411, True, sc1_pts),
            ("sc1_non_exclusive", 8412, False, sc1_pts),
            ("sc2_end_on_tail_and_gt_tail", 8413, True, sc2_pts),
            ("sc3_start_on_tail", 8414, True, sc3_pts),
        ]

        for label, mid, me, pts in scenarios:
            async with Session() as s:
                oids = await _seed_geometry_market(
                    s,
                    market_id=mid,
                    step_points=pts,
                    mutually_exclusive=me,
                    source="kalshi" if not me else "odds_api",
                )
            target_oid = oids[0]
            mkt_scope = market_scope_key(hours=4320)
            so_scope = single_outcome_scope_key(target_oid, 4320)

            async with Session() as s:
                assert (await fill_futures_chart_cache_scope_async(s, mid, mkt_scope, now=tail_from))["terminal"] == "complete"
                assert (await fill_futures_chart_cache_scope_async(s, mid, so_scope, now=tail_from))["terminal"] == "complete"

            # Read cached BEFORE fold (without touching retention.py).
            with _freeze_utc(real_now):
                async with Session() as s:
                    before_mkt = await _run_history(s, mid, hours=4320, outcome_id=None, bypass_cache=False)
                    before_tl = await _run_timeline(s, mid, hours=4320, bypass_cache=False)
                    before_so = await _run_history(s, mid, hours=4320, outcome_id=target_oid, bypass_cache=False)

            # Collapse rows cleanly WITHOUT marking FuturesChartCache.dirty.
            async with Session() as s:
                total_deleted = 0
                for oid in oids:
                    deleted, updated = await _collapse_partition_sql(
                        s, _TABLE_CONFIG["futures"], oid, collapse_cutoff
                    )
                    total_deleted += deleted
                    _ = updated
                assert total_deleted > 0, f"{label}: expected collapse"
                await s.commit()

                cache_rows = (
                    await s.execute(select(FuturesChartCache).where(FuturesChartCache.market_id == mid))
                ).scalars().all()
                assert all(not cr.dirty for cr in cache_rows)

            with _freeze_utc(real_now):
                async with Session() as s:
                    after_live_mkt = await _run_history(s, mid, hours=4320, outcome_id=None, bypass_cache=True)
                    after_cached_mkt = await _run_history(s, mid, hours=4320, outcome_id=None, bypass_cache=False)

                    after_live_tl = await _run_timeline(s, mid, hours=4320, bypass_cache=True)
                    after_cached_tl = await _run_timeline(s, mid, hours=4320, bypass_cache=False)

                    after_live_so = await _run_history(s, mid, hours=4320, outcome_id=target_oid, bypass_cache=True)
                    after_cached_so = await _run_history(s, mid, hours=4320, outcome_id=target_oid, bypass_cache=False)

                # Confirm Condition 2 drops exact duplicates in Mismatch A while keeping Condition 1 equivalence.
                _assert_same_chart_as_function(
                    _extract_history_series(before_mkt, target_oid),
                    _extract_history_series(after_live_mkt, target_oid),
                    label=f"{label}: before_mkt vs live_mkt",
                )
                _assert_same_chart_as_function(
                    _extract_history_series(after_cached_mkt, target_oid),
                    _extract_history_series(after_live_mkt, target_oid),
                    label=f"{label}: after_cached_mkt vs live_mkt",
                )
                _assert_same_chart_as_function(
                    _extract_timeline_series(before_tl, "Contender 0"),
                    _extract_timeline_series(after_live_tl, "Contender 0"),
                    label=f"{label}: before_tl vs live_tl",
                )
                _assert_same_chart_as_function(
                    _extract_timeline_series(after_cached_tl, "Contender 0"),
                    _extract_timeline_series(after_live_tl, "Contender 0"),
                    label=f"{label}: after_cached_tl vs live_tl",
                )
                _assert_same_chart_as_function(
                    _extract_history_series(before_so, target_oid),
                    _extract_history_series(after_live_so, target_oid),
                    label=f"{label}: before_so vs live_so",
                )
                _assert_same_chart_as_function(
                    _extract_history_series(after_cached_so, target_oid),
                    _extract_history_series(after_live_so, target_oid),
                    label=f"{label}: after_cached_so vs live_so",
                )

                if mid == 8411:
                    # Explicit check that the mid-bucket plateau 0.50 step landed at b_mid + 8h (not bucket end).
                    so_steps = _step_instants(_extract_history_series(before_so, target_oid))
                    assert any(ts == b_mid + timedelta(hours=8) and abs(val - 0.50) <= 0.005 for ts, val in so_steps)


async def test_condition2_superseded_is_exact_planted_different_quote_survives_pg():
    """Condition 2 (Option A): a cached row inside a live keeper's span with a different
    probability OR same probability and different yes_bid MUST survive merge; exact duplicates drop.
    """
    async with _isolated_pg_schema() as Session:
        real_now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        tail_from, collapse_cutoff, ma_end = _aligned_tail_and_collapse_window(real_now)
        ma_start = ma_end - timedelta(hours=22)

        pts = [
            (tail_from - timedelta(days=5), 0.35),
            (tail_from - timedelta(days=3), 0.42),
            *[(ma_start + timedelta(hours=2 * i), 0.50) for i in range(12)],
            (ma_end + timedelta(hours=1), 0.60),
            (real_now - timedelta(minutes=15), 0.65),
        ]
        async with Session() as s:
            oids = await _seed_geometry_market(s, market_id=8420, step_points=pts)
        target_oid = oids[0]
        mkt_scope = market_scope_key(hours=4320)
        so_scope = single_outcome_scope_key(target_oid, 4320)

        async with Session() as s:
            assert (await fill_futures_chart_cache_scope_async(s, 8420, mkt_scope, now=tail_from))["terminal"] == "complete"
            assert (await fill_futures_chart_cache_scope_async(s, 8420, so_scope, now=tail_from))["terminal"] == "complete"

        async with Session() as s:
            for oid in oids:
                await _collapse_partition_sql(s, _TABLE_CONFIG["futures"], oid, collapse_cutoff)
            await s.commit()

        # Plant rows strictly INSIDE the collapsed keeper's [ma_start .. ma_end] prefix side (< tail_from):
        exact_dup = FoldedSnapshotPoint(
            id=990001,
            outcome_id=target_oid,
            bookmaker="book_a",
            probability=0.50,
            captured_at=tail_from - timedelta(hours=6),
            american_odds=None,
            yes_bid=0.50,
            yes_ask=0.51,
            last_price=0.50,
        )
        diff_prob = FoldedSnapshotPoint(
            id=990002,
            outcome_id=target_oid,
            bookmaker="book_a",
            probability=0.77,
            captured_at=tail_from - timedelta(hours=4),
            american_odds=None,
            yes_bid=0.50,
            yes_ask=0.51,
            last_price=0.50,
        )
        diff_bid = FoldedSnapshotPoint(
            id=990003,
            outcome_id=target_oid,
            bookmaker="book_a",
            probability=0.50,
            captured_at=tail_from - timedelta(hours=2),
            american_odds=None,
            yes_bid=0.41,
            yes_ask=0.51,
            last_price=0.50,
        )

        async with Session() as s:
            for skey in (mkt_scope, so_scope):
                cr = (
                    await s.execute(
                        select(FuturesChartCache).where(
                            FuturesChartCache.market_id == 8420,
                            FuturesChartCache.scope_key == skey,
                        )
                    )
                ).scalar_one()
                p = decode_cached_rows_payload(cr.rows_zlib)
                new_rows = list(p.rows) + [exact_dup, diff_prob, diff_bid]
                new_ts = list(p.target_timestamps) + [exact_dup.captured_at, diff_prob.captured_at, diff_bid.captured_at]
                cr.rows_zlib = encode_cached_rows_payload(
                    new_rows,
                    dense_mode=p.dense_mode,
                    bucket_sec=p.bucket_sec,
                    target_timestamps=new_ts,
                    fold_sig=p.fold_sig,
                    global_extremes=p.global_extremes,
                )
            await s.commit()

        async with Session() as s:
            m = await s.get(FuturesMarket, 8420)
            cutoff = datetime.now(UTC) - timedelta(hours=4320)
            mkt_res = await read_cached_market_rows(
                s, market=m, all_outcome_ids=oids, cutoff=cutoff, hours=4320, enqueue_on_miss=False
            )
            so_res = await read_cached_single_outcome_history(
                s,
                market=m,
                target_outcome_id=target_oid,
                all_outcome_ids=oids,
                cutoff=cutoff,
                hours=4320,
                enqueue_on_miss=False,
            )
            assert mkt_res.hit and so_res.hit
            for res_rows in (mkt_res.rows, so_res.field_rows):
                ids = {r.id for r in res_rows}
                assert 990001 not in ids  # exact duplicate dropped
                assert 990002 in ids      # different probability survived
                assert 990003 in ids      # same prob + different yes_bid survived


async def test_condition3_refresh_ends_spacing_difference_and_logs_count_pg(caplog):
    """Condition 3 (Option A): confirm pre-refresh Mismatch B dense spacing difference, then run
    the daily comparison (it marks 2) and the next run -> charts_brought_back_in_step == 2 and
    cached == live timestamp-for-timestamp on all 3 routes.
    """
    async with _isolated_pg_schema() as Session:
        real_now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        tail_from, collapse_cutoff, _ = _aligned_tail_and_collapse_window(real_now)

        # Build >360 instants both BEFORE and AFTER collapse (420 -> 391 distinct instants) with a
        # 58-hour constant plateau (< tail_from) spanning multiple 36h dense buckets (Mismatch B).
        pts: list[tuple[datetime, float]] = []
        base_start = tail_from - timedelta(hours=1700)
        for i in range(380):
            pts.append((base_start + timedelta(hours=4 * i), round(0.24 + ((i % 13) * 0.005), 6)))
        plateau_start = tail_from - timedelta(hours=110)
        for i in range(30):
            pts.append((plateau_start + timedelta(hours=2 * i), 0.50))
        pts.append((tail_from - timedelta(hours=20), 0.58))
        pts.append((real_now - timedelta(minutes=20), 0.62))

        async with Session() as s:
            oids = await _seed_geometry_market(s, market_id=8430, step_points=pts)
        target_oid = oids[0]
        mkt_scope = market_scope_key(hours=4320)
        so_scope = single_outcome_scope_key(target_oid, 4320)

        async with Session() as s:
            assert (await fill_futures_chart_cache_scope_async(s, 8430, mkt_scope, now=tail_from))["terminal"] == "complete"
            assert (await fill_futures_chart_cache_scope_async(s, 8430, so_scope, now=tail_from))["terminal"] == "complete"

        # Collapse the 30-point 58h plateau WITHOUT touching FuturesChartCache.dirty.
        async with Session() as s:
            for oid in oids:
                deleted, updated = await _collapse_partition_sql(
                    s, _TABLE_CONFIG["futures"], oid, collapse_cutoff
                )
                assert deleted > 0 and updated > 0
            await s.commit()

        # Pre-refresh: Mismatch B exists (cached dense 36h vs live 4h expanded spacing), while
        # step-function parity (Condition 1) already holds.
        async with Session() as s:
            pre_cached_so = await _run_history(s, 8430, hours=4320, outcome_id=target_oid, bypass_cache=False)
            pre_live_so = await _run_history(s, 8430, hours=4320, outcome_id=target_oid, bypass_cache=True)
            assert _history_points_by_outcome(pre_cached_so) != _history_points_by_outcome(pre_live_so)
            _assert_same_chart_as_function(
                _extract_history_series(pre_cached_so, target_oid),
                _extract_history_series(pre_live_so, target_oid),
                label="condition3 pre-refresh step parity",
            )

        # The comparison closes one run and marks both; the stored charts are still served.
        async with Session() as s:
            found = await maintain_futures_chart_cache_async(s, now=real_now, force_fold_check=True)
            assert (found["fold_check"], found["charts_found_out_of_step"]) == ("finished", 2)
            assert found["charts_brought_back_in_step"] == 0
            still_served = await _run_history(s, 8430, hours=4320, outcome_id=target_oid, bypass_cache=False)
            assert _history_points_by_outcome(still_served) == _history_points_by_outcome(pre_cached_so)

        # The next run rebuilds them, and the summary + log report 2 rebuilt charts.
        with caplog.at_level(logging.INFO, logger="app.services.futures_chart_cache"):
            async with Session() as s:
                summary = await maintain_futures_chart_cache_async(s, now=real_now)
                assert summary["terminal"] == "complete"
                assert summary["charts_brought_back_in_step"] == 2
                assert "'charts_brought_back_in_step': 2" in caplog.text

        # Post-refresh: cached == live exact timestamp-for-timestamp on ALL three routes!
        async with Session() as s:
            post_cached_mkt = await _run_history(s, 8430, hours=4320, outcome_id=None, bypass_cache=False)
            post_live_mkt = await _run_history(s, 8430, hours=4320, outcome_id=None, bypass_cache=True)
            assert _history_points_by_outcome(post_cached_mkt) == _history_points_by_outcome(post_live_mkt)

            post_cached_tl = await _run_timeline(s, 8430, hours=4320, bypass_cache=False)
            post_live_tl = await _run_timeline(s, 8430, hours=4320, bypass_cache=True)
            assert post_cached_tl["timeline"] == post_live_tl["timeline"]

            post_cached_so = await _run_history(s, 8430, hours=4320, outcome_id=target_oid, bypass_cache=False)
            post_live_so = await _run_history(s, 8430, hours=4320, outcome_id=target_oid, bypass_cache=True)
            assert _history_points_by_outcome(post_cached_so) == _history_points_by_outcome(post_live_so)

            summary2 = await maintain_futures_chart_cache_async(s, now=real_now, force_fold_check=True)
            assert summary2["charts_brought_back_in_step"] == 0
            assert (summary2["fold_check"], summary2["charts_found_out_of_step"]) == ("finished", 0)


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
            logging.getLogger(__name__).info("\n%s", "\n".join(lines))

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


@pytest.mark.parametrize("which", ["market", "single_outcome"])
async def test_late_write_between_two_slices_of_one_fill(monkeypatch, which):
    """Fable review race: a late historical write between fill slices is never lost."""
    svc = futures_cc_service
    async with _isolated_pg_schema() as Session:
        base_now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=3)
        mid = 8401 if which == "market" else 8402
        async with Session() as s:
            _, oids = await _seed_dense_market(
                s,
                market_id=mid,
                n_outcomes=6,
                n_instants=500,
                step_hours=8.0,
                end_ts=base_now - timedelta(hours=2),
                mutually_exclusive=True,
                source="odds_api",
            )
        target = oids[0]
        scope = (
            svc.market_scope_key(hours=4320)
            if which == "market"
            else svc.single_outcome_scope_key(target, 4320)
        )
        late_ts = base_now - timedelta(days=150)
        real_upsert = svc._upsert_cache_row
        seen = {"n": 0, "marked": None, "cursor_when_planted": None}

        async def racing_upsert(db, *, market_id, scope_key, values):
            seen["n"] += 1
            cur = values.get("fill_cursor_at")
            if (
                seen["marked"] is None
                and cur is not None
                and svc.ensure_utc(cur) > late_ts + timedelta(days=14)
            ):
                # The fill has checkpointed well past late_ts. A historical writer commits now.
                async with Session() as s2:
                    await s2.execute(
                        insert(FuturesOddsSnapshot),
                        [
                            {
                                "outcome_id": target,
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
                    seen["marked"] = await svc.mark_futures_chart_cache_dirty(
                        s2, [target], earliest_ts=late_ts
                    )
                    await s2.commit()
                seen["cursor_when_planted"] = cur
            return await real_upsert(db, market_id=market_id, scope_key=scope_key, values=values)

        monkeypatch.setattr(svc, "_upsert_cache_row", racing_upsert)
        async with Session() as s:
            res = await svc.fill_futures_chart_cache_scope_async(s, mid, scope, now=base_now)
        monkeypatch.setattr(svc, "_upsert_cache_row", real_upsert)

        async with Session() as s:
            row = (
                await s.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == mid,
                        FuturesChartCache.scope_key == scope,
                    )
                )
            ).scalar_one()
            state = (row.fill_status, bool(row.dirty), row.row_count)
            out_of_step = await svc._select_out_of_step_cache_scopes(s)
            oid_arg = None if which == "market" else target
            live = _history_points_by_outcome(
                await _run_history(s, mid, hours=4320, outcome_id=oid_arg, bypass_cache=True)
            )
            cached = _history_points_by_outcome(
                await _run_history(s, mid, hours=4320, outcome_id=oid_arg, bypass_cache=False)
            )
        diff = {o: (len(live[o]), len(cached.get(o, []))) for o in live if live[o] != cached.get(o)}
        has_088_live = any(abs(p - 0.88) < 1e-6 for _, p in live.get(target, []))
        has_088_cached = any(abs(p - 0.88) < 1e-6 for _, p in cached.get(target, []))
        logging.getLogger(__name__).info(
            "FABLE %s: terminal=%s upserts=%s marked=%s cas=%s row=%s out_of_step=%s live088=%s cached088=%s diff=%s",
            which,
            res.get("terminal"),
            seen["n"],
            seen["marked"],
            res.get("cas_conflicts"),
            state,
            (mid, scope) in [(int(a), str(b)) for a, b in out_of_step],
            has_088_live,
            has_088_cached,
            diff,
        )
        assert seen["marked"], "the late write was never planted"
        usable = state[0] == "ready" and not state[1]
        assert usable, f"expected clean ready rebuild after CAS recovery, got {state}"
        assert res.get("cas_conflicts", 0) >= 1
        assert cached == live, "stored chart differs from live chart after late-write recovery"


async def test_corrupt_cached_blob_falls_back_live_and_rebuilds_in_maintenance_pg(
    monkeypatch, caplog
):
    """Unreadable rows_zlib never crashes chart reads and is detected & rebuilt by maintenance."""
    async with _isolated_pg_schema() as Session:
        base_now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=2)
        async with Session() as s:
            mkt, oids = await _seed_dense_market(
                s,
                market_id=8701,
                n_outcomes=4,
                n_instants=80,
                step_hours=12.0,
                end_ts=base_now - timedelta(hours=1),
                mutually_exclusive=True,
                source="odds_api",
            )
        target = oids[0]
        scope = single_outcome_scope_key(target, 4320)
        async with Session() as s:
            r_fill = await fill_futures_chart_cache_scope_async(s, 8701, scope, now=base_now)
            assert r_fill["terminal"] == "complete"
            await s.execute(
                update(FuturesChartCache)
                .where(FuturesChartCache.market_id == 8701, FuturesChartCache.scope_key == scope)
                .values(rows_zlib=b"corrupt-not-zlib")
            )
            await s.commit()

        enqueued: list[tuple[int, str]] = []
        monkeypatch.setattr(futures_cc_service, "is_chart_cache_enabled", lambda: True)
        monkeypatch.setattr(
            futures_cc_service,
            "enqueue_futures_chart_cache_fill",
            lambda mid, skey: enqueued.append((mid, skey)) or True,
        )

        with caplog.at_level(logging.ERROR):
            async with Session() as s:
                cache_res = await read_cached_single_outcome_history(
                    s,
                    market=mkt,
                    target_outcome_id=target,
                    all_outcome_ids=oids,
                    cutoff=base_now - timedelta(hours=4320),
                    hours=4320,
                    enqueue_on_miss=True,
                )
                assert cache_res.hit is False
                assert cache_res.reason == "decode_error"
                live_res = await _run_history(s, 8701, hours=4320, outcome_id=target, bypass_cache=True)
                fallback_res = await _run_history(s, 8701, hours=4320, outcome_id=target, bypass_cache=False)
                assert _history_points_by_outcome(fallback_res) == _history_points_by_outcome(live_res)

        assert enqueued
        assert any("corrupt/unreadable rows_zlib" in rec.message for rec in caplog.records)

        monkeypatch.setattr(
            futures_cc_service, "flush_recorded_chart_cache_reads", AsyncMock(return_value=0)
        )
        async with Session() as s:
            found = await maintain_futures_chart_cache_async(s, now=base_now, force_fold_check=True)
            assert found["charts_found_out_of_step"] >= 1
            maint = await maintain_futures_chart_cache_async(s, now=base_now)
            assert maint["terminal"] == "complete"
            assert maint["charts_brought_back_in_step"] >= 1
            rebuilt = await read_cached_single_outcome_history(
                s,
                market=mkt,
                target_outcome_id=target,
                all_outcome_ids=oids,
                cutoff=base_now - timedelta(hours=4320),
                hours=4320,
                enqueue_on_miss=False,
            )
            assert rebuilt.hit is True


async def test_a_signature_out_of_time_leaves_the_chart_and_the_callers_limit_alone_pg(monkeypatch):
    """The signature runs in a savepoint under its own 5 seconds (#14002).

    The database itself raises the "out of time" error here, so nothing waits: the outer
    transaction must survive it, store the chart as ready, and get its own limit back.
    """
    svc = futures_cc_service
    now = datetime(2020, 5, 1, 12, 0, tzinfo=UTC)
    async with _isolated_pg_schema() as Session:
        async with Session() as s:
            await _seed_dense_market(
                s, market_id=8811, n_outcomes=3, n_instants=20, step_hours=12.0, end_ts=now - timedelta(hours=1)
            )

        async def _limit(db) -> str:
            return (await db.execute(text("SELECT current_setting('statement_timeout')"))).scalar_one()

        inside: list[str] = []
        after: list[str] = []
        real_upsert = svc._upsert_cache_row

        async def _runs_out(db, **_kw):
            inside.append(await _limit(db))
            await db.execute(
                text(
                    "DO $$ BEGIN RAISE EXCEPTION 'canceling statement due to statement timeout'"
                    " USING ERRCODE = '57014'; END $$"
                )
            )

        async def _store(db, *, market_id, scope_key, values):
            if values.get("fill_status") == "ready":
                after.append(await _limit(db))
            return await real_upsert(db, market_id=market_id, scope_key=scope_key, values=values)

        monkeypatch.setattr(svc, "_compute_prefix_fold_signature", _runs_out)
        monkeypatch.setattr(svc, "_upsert_cache_row", _store)
        for scope in (market_scope_key(hours=720), market_scope_key(full_range=True)):
            async with Session() as s:
                res = await fill_futures_chart_cache_scope_async(s, 8811, scope, now=now)
                assert res["terminal"] == "complete", res
        assert inside == ["5s", "5s"]
        assert after == ["15s", "15s"]
        async with Session() as s:
            rows = (await s.execute(select(FuturesChartCache))).scalars().all()
            assert len(rows) == 2
            assert all(r.fill_status == "ready" and not r.dirty and r.row_count for r in rows)
            assert {r.fold_sig_text for r in rows} == {svc.FOLD_SIG_TOO_SLOW}


async def test_a_full_range_build_finds_its_first_reading_without_walking_the_table_pg():
    """``min(captured_at)`` over a list of outcomes read every older row of the table (#14002)."""
    svc = futures_cc_service
    now = datetime(2020, 5, 1, 12, 0, tzinfo=UTC)
    async with _isolated_pg_schema() as Session:
        async with Session() as s:
            _, old = await _seed_dense_market(
                s, market_id=8821, n_outcomes=4, n_instants=500, step_hours=8.0, end_ts=now - timedelta(days=30)
            )
            _, young = await _seed_dense_market(
                s, market_id=8822, n_outcomes=4, n_instants=20, step_hours=1.0, end_ts=now
            )
            await s.execute(text("ANALYZE futures_odds_snapshots"))
            await s.commit()
            for oids in (old, young):
                plain = (
                    await s.execute(
                        select(func.min(FuturesOddsSnapshot.captured_at)).where(
                            FuturesOddsSnapshot.outcome_id.in_(oids),
                            FuturesOddsSnapshot.probability.is_not(None),
                        )
                    )
                ).scalar_one()
                assert await svc._first_reading_at(s, oids) == plain
            assert await svc._first_reading_at(s, [987_654_321]) is None
            plan = "\n".join(
                r[0]
                for r in (
                    await s.execute(text(f"EXPLAIN {svc._FIRST_READING_SQL.text}"), {"oids": young})
                ).all()
            )
        assert "Seq Scan" not in plan, plan
        assert "ix_futures_odds_snapshots_captured_at" not in plan, plan
        assert "Index Scan using idx_fos_outcome_captured" in plan, plan
