"""Real-PostgreSQL equivalence, spike-preservation, and cost guard for #14002.

Tests ``get_futures_history`` against an actual PostgreSQL database (no mocks
for the snapshot queries), isolated inside a disposable per-test schema:

1. Calling with ``outcome_id=None`` leaves dense charts completely unthinned
   and unchanged across 168h, 720h, 2160h, and 4320h windows (preserving every
   15-minute point and every short intra-bucket move).
2. Calling with ``outcome_id=<id>`` on a dense long window runs the indexed
   single-outcome timestamp selector + ``width_bucket`` / ``DISTINCT ON``
   field-carry query, returns a thinner series whose points equal the market's
   own series at every kept instant, AND retains both the highest and lowest
   values reached in the window — including a short 2-hour jump inside one
   4-hour bucket.
3. On a 50-outcome, 1,000-instant (50,000-row) 180-day market, the
   single-outcome path reads bounded carry rows fast while matching the
   full-field series point-for-point at every kept instant.
"""

from __future__ import annotations

import os
import random
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from time import perf_counter
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.models import Base, FuturesMarket, FuturesOutcome
from app.routes import futures as futures_route
from app.utils import futures_single_outcome_history as single_outcome_history
from app.utils.futures_single_outcome_history import (
    _MAX_FIELD_TS_SQL,
    _NEWEST_ROWS_TS_SQL,
    _SINGLE_OUTCOME_DENSE_SINGLE_PASS_SQL,
    _newest_reading,
    fetch_single_outcome_window_snapshots,
)
from app.utils.futures_snapshot_dedup import filter_new_snapshot_rows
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
            "#14002 real-Postgres contract"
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
    schema = f"futures_hist_14002_{uuid.uuid4().hex[:12]}"

    conn = await asyncpg.connect(raw_url)
    try:
        await conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        await conn.execute(f"CREATE SCHEMA {schema}")
    finally:
        await conn.close()

    engine = create_async_engine(
        sa_url,
        pool_size=1,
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
        yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    finally:
        await engine.dispose()
        drop_conn = await asyncpg.connect(raw_url)
        try:
            await drop_conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        finally:
            await drop_conn.close()


async def _run_history(session: AsyncSession, market_id: int, *, hours: int, outcome_id: int | None):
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
        return await futures_route.get_futures_history(
            market_id, outcome_id=outcome_id, hours=hours, top_n=12, champion=None, db=session
        )


def _walk_plan_nodes(node: dict):
    yield node
    for child in node.get("Plans") or ():
        yield from _walk_plan_nodes(child)


def _series_map(payload: dict, outcome_id: int) -> dict[str, float]:
    entry = next(o for o in payload["outcomes"] if o["outcome_id"] == outcome_id)
    return {pt["timestamp"]: pt["probability"] for pt in entry["history"]}


async def test_dense_market_unchanged_and_single_outcome_keeps_extrema_real_pg():
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)

        async with Session() as s:
            market = FuturesMarket(
                id=91001,
                source="odds_api",
                external_id="dense-spike-test",
                name="Dense Market Spike Contract",
                category="basketball",
                status="open",
                mutually_exclusive=True,
                volume=500000,
            )
            s.add(market)
            await s.flush()

            outcomes = []
            for idx in range(12):
                prob = 0.30 if idx == 0 else (0.70 / 11.0)
                o = FuturesOutcome(
                    id=91100 + idx,
                    market_id=market.id,
                    external_id=f"team-{idx}",
                    name=f"Contender {idx}",
                    current_probability=prob,
                    current_yes_bid=prob,
                    current_yes_ask=prob,
                    last_updated=now,
                )
                s.add(o)
                outcomes.append(o)
            await s.flush()

            leader_id = outcomes[0].id
            start = now - timedelta(days=30) + timedelta(minutes=15)
            spike_center = start + timedelta(days=20)
            bucket_sec = 720 * 3600 // 180
            spike_bucket = int(spike_center.timestamp() // bucket_sec)
            spike_start_epoch = spike_bucket * bucket_sec + 3600
            spike_end_epoch = spike_start_epoch + 7200

            rows = []
            for step in range(2879):
                ts = start + timedelta(minutes=15 * step)
                ts_epoch = ts.timestamp()
                in_spike = spike_start_epoch <= ts_epoch < spike_end_epoch
                leader_norm = 0.55 if in_spike else 0.30
                sibling_norm = (1.0 - leader_norm) / 11.0
                osc = (step % 3) * 1e-4 if not in_spike else 0.0
                leader_raw = (leader_norm + osc) * 1.25
                sibling_raw = (sibling_norm - osc / 11.0) * 1.25
                rows.append(
                    {
                        "outcome_id": leader_id,
                        "bookmaker": "draftkings",
                        "probability": leader_raw,
                        "captured_at": ts,
                        "reading_count": 1,
                    }
                )
                if step == 0 or in_spike or (step % 24 == 0) or (
                    abs(ts_epoch - spike_end_epoch) <= 1800
                ):
                    for sib in outcomes[1:]:
                        rows.append(
                            {
                                "outcome_id": sib.id,
                                "bookmaker": "draftkings",
                                "probability": sibling_raw,
                                "captured_at": ts,
                                "reading_count": 1,
                            }
                        )

            await s.execute(
                text(
                    """
                    INSERT INTO futures_odds_snapshots
                        (outcome_id, bookmaker, probability, captured_at, reading_count)
                    VALUES (:outcome_id, :bookmaker, :probability, :captured_at, :reading_count)
                    """
                ),
                rows,
            )
            await s.commit()

        async with Session() as s:
            for hours in (168, 720, 2160, 4320):
                full_payload = await _run_history(s, 91001, hours=hours, outcome_id=None)
                full_series = _series_map(full_payload, leader_id)
                if hours >= 720:
                    assert len(full_series) >= 2872
                else:
                    assert len(full_series) >= 665

                t0 = perf_counter()
                single_payload = await _run_history(s, 91001, hours=hours, outcome_id=leader_id)
                elapsed_ms = (perf_counter() - t0) * 1000.0
                single_series = _series_map(single_payload, leader_id)
                print(
                    f"[14002-pg dense] hours={hours} full_pts={len(full_series)} "
                    f"single_pts={len(single_series)} elapsed_ms={elapsed_ms:.1f}"
                )

                assert single_series, f"Empty single series for hours={hours}"
                if hours > 168:
                    assert len(single_series) < len(full_series)
                else:
                    assert len(single_series) == len(full_series)

                for ts_iso, single_p in single_series.items():
                    assert ts_iso in full_series
                    assert single_p == pytest.approx(full_series[ts_iso], abs=1e-9)

                assert max(single_series.keys()) == max(full_series.keys())
                assert min(single_series.keys()) == min(full_series.keys())

                full_max = max(full_series.values())
                full_min = min(full_series.values())
                assert max(single_series.values()) == pytest.approx(full_max, abs=1e-9)
                assert min(single_series.values()) == pytest.approx(full_min, abs=1e-9)
                if hours >= 720:
                    assert full_max == pytest.approx(0.55, abs=1e-4)
                    assert max(single_series.values()) == pytest.approx(0.55, abs=1e-4)

            # Structural EXPLAIN ANALYZE guard: no Nested Loop and every WindowAgg runs once.
            explain_rows = (
                await s.execute(
                    text(f"EXPLAIN (ANALYZE, FORMAT JSON) {_SINGLE_OUTCOME_DENSE_SINGLE_PASS_SQL.text}"),
                    {
                        "target_oid": leader_id,
                        "all_oids": [o.id for o in outcomes],
                        "cutoff": now - timedelta(hours=720),
                        "upper_bound": now + timedelta(days=1),
                        "bucket_sec": (720 * 3600) // 120,
                        "n_outcomes": len(outcomes),
                    },
                )
            ).all()
            plan_root = explain_rows[0][0][0]["Plan"]
            plan_nodes = list(_walk_plan_nodes(plan_root))
            # Allow only a 1-row CROSS JOIN thresholds; refuse quadratic WindowAgg loops / join filters.
            assert all(n.get("Rows Removed by Join Filter", 0) == 0 for n in plan_nodes), plan_root
            assert all(
                n.get("Actual Loops", 1) == 1
                for n in plan_nodes
                if n.get("Node Type") == "WindowAgg"
            ), plan_root


async def test_large_market_180d_cost_guard_and_sparse_retention_real_pg():
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)

        async with Session() as s:
            market = FuturesMarket(
                id=92001,
                source="polymarket",
                external_id="large-50-outcome",
                name="Large 50-Outcome 180d Board",
                category="politics",
                status="open",
                mutually_exclusive=True,
                volume=1000000,
            )
            s.add(market)
            await s.flush()

            outcomes = []
            for idx in range(50):
                p = 0.25 if idx == 0 else (0.75 / 49.0)
                o = FuturesOutcome(
                    id=92100 + idx,
                    market_id=market.id,
                    external_id=f"poly-{idx}",
                    name=f"Poly Contender {idx}",
                    current_probability=p,
                    current_yes_bid=p,
                    current_yes_ask=p,
                    last_updated=now,
                )
                s.add(o)
                outcomes.append(o)
            await s.flush()

            target_id = outcomes[0].id
            start = now - timedelta(days=175)
            rows = []
            for step in range(1000):
                ts = start + timedelta(hours=4 * step)
                if step == 400:
                    target_p = 0.62
                elif step == 401:
                    target_p = 0.11
                else:
                    target_p = 0.25 + ((step % 5) - 2) * 0.005
                sib_p = (1.0 - target_p) / 49.0
                for o_idx, o in enumerate(outcomes):
                    p = target_p if o_idx == 0 else sib_p
                    rows.append(
                        {
                            "outcome_id": o.id,
                            "bookmaker": "polymarket",
                            "probability": p,
                            "yes_bid": p,
                            "yes_ask": p,
                            "last_price": p,
                            "captured_at": ts,
                            "reading_count": 1,
                        }
                    )
            await s.execute(
                text(
                    """
                    INSERT INTO futures_odds_snapshots
                        (outcome_id, bookmaker, probability, yes_bid, yes_ask, last_price, captured_at, reading_count)
                    VALUES
                        (:outcome_id, :bookmaker, :probability, :yes_bid, :yes_ask, :last_price, :captured_at, :reading_count)
                    """
                ),
                rows,
            )
            await s.commit()

        async with Session() as s:
            full_payload = await _run_history(s, 92001, hours=4320, outcome_id=None)
            full_series = _series_map(full_payload, target_id)
            assert len(full_series) == 1000

            t0 = perf_counter()
            single_payload = await _run_history(s, 92001, hours=4320, outcome_id=target_id)
            single_ms = (perf_counter() - t0) * 1000.0
            single_series = _series_map(single_payload, target_id)
            print(
                f"[14002-pg 50x1000=50k rows] hours=4320 full_pts={len(full_series)} "
                f"single_pts={len(single_series)} elapsed_ms={single_ms:.1f}"
            )
            assert 0 < len(single_series) < len(full_series)
            for ts_iso, single_p in single_series.items():
                assert single_p == pytest.approx(full_series[ts_iso], abs=1e-9)
            assert max(single_series.keys()) == max(full_series.keys())
            assert min(single_series.keys()) == min(full_series.keys())
            assert max(single_series.values()) == pytest.approx(0.62, abs=1e-4)
            assert min(single_series.values()) == pytest.approx(0.11, abs=1e-4)


async def _run_rival_cap_flip_scenario(
    *,
    market_id: int,
    current_probs: list[float],
) -> tuple[dict[str, float], dict[str, float], datetime]:
    """Seed Fable's rival-move scenario on Postgres and return ``(full, single, trailing_ts)``."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)

        async with Session() as s:
            market = FuturesMarket(
                id=market_id,
                source="kalshi",
                external_id=f"rival-move-{market_id}",
                name="Rival Move Normalization Contract",
                category="politics",
                status="open",
                mutually_exclusive=True,
                volume=750000,
            )
            s.add(market)
            await s.flush()

            init_probs = [0.385, 0.185, 0.25, 0.20, 0.18, 0.18]
            outcomes = []
            for idx, p in enumerate(current_probs):
                o = FuturesOutcome(
                    id=market_id * 10 + idx,
                    market_id=market.id,
                    external_id=f"kalshi-rival-{market_id}-{idx}",
                    name=f"Rival Field Contender {idx}",
                    current_probability=p,
                    current_yes_bid=p,
                    current_yes_ask=p,
                    last_updated=now,
                )
                s.add(o)
                outcomes.append(o)
            await s.flush()

            leader_id = outcomes[0].id
            rival_id = outcomes[1].id
            start = now - timedelta(days=29, hours=22)
            bucket_sec = 720 * 3600 // 180

            # Window A (day 20): rival jumps 0.185 -> 0.60 for 2h (field_sum = 1.795 > 1.60).
            spike_bucket = int((start + timedelta(days=20)).timestamp() // bucket_sec)
            spike_start = spike_bucket * bucket_sec + 3600
            spike_end = spike_start + 7200

            # Window B (day 10): rival drops 0.185 -> 0.05 for 2h (field_sum = 1.245 <= 1.60 -> 0.3092).
            drop_bucket = int((start + timedelta(days=10)).timestamp() // bucket_sec)
            drop_start = drop_bucket * bucket_sec + 3600
            drop_end = drop_start + 7200

            rows = []
            for step in range(2870):
                ts = start + timedelta(minutes=15 * step)
                ts_epoch = ts.timestamp()
                in_spike = spike_start <= ts_epoch < spike_end
                in_drop = drop_start <= ts_epoch < drop_end
                rival_p = 0.60 if in_spike else (0.05 if in_drop else 0.185)

                # Leader's own reading stays completely flat at 0.385 at every instant.
                rows.append(
                    {
                        "outcome_id": leader_id,
                        "bookmaker": "kalshi",
                        "probability": 0.385,
                        "yes_bid": 0.385,
                        "yes_ask": 0.385,
                        "last_price": 0.385,
                        "captured_at": ts,
                        "reading_count": 1,
                    }
                )
                is_spike_edge = abs(ts_epoch - spike_end) <= 1800
                is_drop_edge = abs(ts_epoch - drop_end) <= 1800
                if step == 0 or in_spike or in_drop or is_spike_edge or is_drop_edge:
                    rows.append(
                        {
                            "outcome_id": rival_id,
                            "bookmaker": "kalshi",
                            "probability": rival_p,
                            "yes_bid": rival_p,
                            "yes_ask": rival_p,
                            "last_price": rival_p,
                            "captured_at": ts,
                            "reading_count": 1,
                        }
                    )
                if step == 0:
                    for sib_idx in range(2, len(outcomes)):
                        sp = init_probs[sib_idx]
                        rows.append(
                            {
                                "outcome_id": outcomes[sib_idx].id,
                                "bookmaker": "kalshi",
                                "probability": sp,
                                "yes_bid": sp,
                                "yes_ask": sp,
                                "last_price": sp,
                                "captured_at": ts,
                                "reading_count": 1,
                            }
                        )

            trailing_ts = start + timedelta(minutes=15 * 2870)
            rows.append(
                {
                    "outcome_id": rival_id,
                    "bookmaker": "kalshi",
                    "probability": 0.05,
                    "yes_bid": 0.05,
                    "yes_ask": 0.05,
                    "last_price": 0.05,
                    "captured_at": trailing_ts,
                    "reading_count": 1,
                }
            )

            await s.execute(
                text(
                    """
                    INSERT INTO futures_odds_snapshots
                        (outcome_id, bookmaker, probability, yes_bid, yes_ask, last_price, captured_at, reading_count)
                    VALUES
                        (:outcome_id, :bookmaker, :probability, :yes_bid, :yes_ask, :last_price, :captured_at, :reading_count)
                    """
                ),
                rows,
            )
            await s.commit()

        async with Session() as s:
            full_payload = await _run_history(s, market_id, hours=720, outcome_id=None)
            full_series = _series_map(full_payload, leader_id)

            t0 = perf_counter()
            single_payload = await _run_history(s, market_id, hours=720, outcome_id=leader_id)
            elapsed_ms = (perf_counter() - t0) * 1000.0
            single_series = _series_map(single_payload, leader_id)
            print(
                f"[14002-pg own_rival:{market_id}] hours=720 full_pts={len(full_series)} "
                f"single_pts={len(single_series)} elapsed_ms={elapsed_ms:.1f}"
            )
            return full_series, single_series, trailing_ts


async def test_rival_move_cap_flip_and_denominator_shift_extrema_real_pg():
    """On a scaled 1.38 board (#14043), >1.60 spike instants omit cleanly and Window B extrema match."""
    full_series, single_series, trailing_ts = await _run_rival_cap_flip_scenario(
        market_id=93001,
        current_probs=[0.385, 0.185, 0.25, 0.20, 0.18, 0.18],
    )
    assert len(full_series) >= 2860
    assert 0 < len(single_series) < len(full_series)
    for ts_iso, single_p in single_series.items():
        assert single_p == pytest.approx(full_series[ts_iso], abs=1e-9)

    assert all(p < 0.35 for p in full_series.values())
    assert all(p < 0.35 for p in single_series.values())
    full_max = max(full_series.values())
    full_min = min(full_series.values())
    assert full_max == pytest.approx(0.385 / 1.245, abs=1e-4)
    assert full_min == pytest.approx(0.385 / 1.38, abs=1e-4)
    assert max(single_series.values()) == pytest.approx(full_max, abs=1e-9)
    assert min(single_series.values()) == pytest.approx(full_min, abs=1e-9)
    assert trailing_ts.isoformat() in full_series
    assert trailing_ts.isoformat() in single_series
    assert max(single_series.keys()) == trailing_ts.isoformat()
    assert single_series[trailing_ts.isoformat()] == pytest.approx(
        full_series[trailing_ts.isoformat()], abs=1e-9
    )


async def test_rival_move_cap_flip_unscaled_board_keeps_raw_peak_real_pg():
    """Gotcha 43 (#14043): an unscaled >1.60 current board retains >1.60 raw extrema on both arms."""
    full_series, single_series, trailing_ts = await _run_rival_cap_flip_scenario(
        market_id=93002,
        current_probs=[0.385, 0.60, 0.25, 0.20, 0.18, 0.18],
    )
    assert len(full_series) >= 2868
    assert 0 < len(single_series) < len(full_series)
    for ts_iso, single_p in single_series.items():
        assert single_p == pytest.approx(full_series[ts_iso], abs=1e-9)

    full_max = max(full_series.values())
    full_min = min(full_series.values())
    assert full_max == pytest.approx(0.385, abs=1e-5)
    assert full_min == pytest.approx(0.385 / 1.38, abs=1e-4)
    assert max(single_series.values()) == pytest.approx(full_max, abs=1e-9)
    assert min(single_series.values()) == pytest.approx(full_min, abs=1e-9)
    assert trailing_ts.isoformat() in single_series
    assert any(abs(p - (0.385 / 1.245)) < 1e-4 for p in single_series.values())


async def test_non_exclusive_50_outcome_single_outcome_parity_real_pg():
    """Non-exclusive (me=False, e.g. 58420055) skips sibling rows while keeping tail parity."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)

        async with Session() as s:
            market = FuturesMarket(
                id=94001,
                source="polymarket",
                external_id="non-me-50-outcome",
                name="Team to Make Championship",
                category="football",
                status="open",
                mutually_exclusive=False,
                volume=900000,
            )
            s.add(market)
            await s.flush()

            outcomes = []
            for idx in range(50):
                o = FuturesOutcome(
                    id=94100 + idx,
                    market_id=market.id,
                    external_id=f"make-cfp-{idx}",
                    name=f"Contender {idx}",
                    current_probability=0.45 if idx == 0 else 0.12,
                    current_yes_bid=0.45 if idx == 0 else 0.12,
                    current_yes_ask=0.45 if idx == 0 else 0.12,
                    last_updated=now,
                )
                s.add(o)
                outcomes.append(o)
            await s.flush()

            target_id = outcomes[0].id
            start = now - timedelta(days=170)
            rows = []
            for step in range(900):
                ts = start + timedelta(hours=4 * step)
                for o_idx, o in enumerate(outcomes):
                    p = (0.78 if step == 420 else (0.14 if step == 421 else 0.45)) if o_idx == 0 else 0.12
                    rows.append(
                        {
                            "outcome_id": o.id,
                            "bookmaker": "polymarket",
                            "probability": p,
                            "yes_bid": p,
                            "yes_ask": p,
                            "last_price": p,
                            "captured_at": ts,
                            "reading_count": 1,
                        }
                    )
            # Sibling prints one extra observation after target's last snapshot -> carried_endpoint parity.
            trailing_ts = start + timedelta(hours=4 * 900)
            rows.append(
                {
                    "outcome_id": outcomes[1].id,
                    "bookmaker": "polymarket",
                    "probability": 0.13,
                    "yes_bid": 0.13,
                    "yes_ask": 0.13,
                    "last_price": 0.13,
                    "captured_at": trailing_ts,
                    "reading_count": 1,
                }
            )
            await s.execute(
                text(
                    """
                    INSERT INTO futures_odds_snapshots
                        (outcome_id, bookmaker, probability, yes_bid, yes_ask, last_price, captured_at, reading_count)
                    VALUES
                        (:outcome_id, :bookmaker, :probability, :yes_bid, :yes_ask, :last_price, :captured_at, :reading_count)
                    """
                ),
                rows,
            )
            await s.commit()

        async with Session() as s:
            full_payload = await _run_history(s, 94001, hours=4320, outcome_id=None)
            full_series = _series_map(full_payload, target_id)
            assert len(full_series) == 900
            assert trailing_ts.isoformat() not in full_series

            orig_fetch = futures_route._fetch_single_outcome_window_snapshots
            seen_call: dict[str, object] = {}

            async def _spy_fetch(*args, **kwargs):
                seen_call["mutually_exclusive"] = kwargs.get("mutually_exclusive")
                rows_out, target_ts_out = await orig_fetch(*args, **kwargs)
                seen_call["field_rows"] = len(rows_out)
                return rows_out, target_ts_out

            t0 = perf_counter()
            with patch.object(futures_route, "_fetch_single_outcome_window_snapshots", side_effect=_spy_fetch):
                single_payload = await _run_history(s, 94001, hours=4320, outcome_id=target_id)
            single_ms = (perf_counter() - t0) * 1000.0
            single_series = _series_map(single_payload, target_id)
            print(
                f"[14002-pg non_me 50x900] single_pts={len(single_series)} elapsed_ms={single_ms:.1f}"
            )
            assert seen_call["mutually_exclusive"] is False
            assert seen_call["field_rows"] < 600
            assert 0 < len(single_series) < len(full_series)
            assert trailing_ts.isoformat() not in single_series
            assert max(single_series.keys()) == max(full_series.keys())
            assert min(single_series.keys()) == min(full_series.keys())
            for ts_iso, single_p in single_series.items():
                assert single_p == pytest.approx(full_series[ts_iso], abs=1e-9)
            assert max(single_series.values()) == pytest.approx(0.78, abs=1e-4)
            assert min(single_series.values()) == pytest.approx(0.14, abs=1e-4)


async def test_single_outcome_dense_query_uses_outcome_captured_index_real_pg():
    """Verify PG picks idx_fos_outcome_captured rather than scanning global captured_at."""
    from app.utils.futures_single_outcome_history import (
        _SINGLE_OUTCOME_DENSE_SINGLE_PASS_SQL,
        _TARGET_INSTANTS_SQL,
    )

    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)

        async with Session() as s:
            # Create the remaining production indexes on futures_odds_snapshots in this temp schema.
            await s.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_futures_odds_snapshots_captured_at "
                    "ON futures_odds_snapshots (captured_at)"
                )
            )
            await s.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_futures_odds_snapshots_outcome_id "
                    "ON futures_odds_snapshots (outcome_id)"
                )
            )
            await s.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_fos_outcome_bookmaker "
                    "ON futures_odds_snapshots (outcome_id, bookmaker)"
                )
            )

            target_mkt = FuturesMarket(
                id=95001, source="kalshi", external_id="idx-target", name="Target Mkt", status="open"
            )
            other_mkt = FuturesMarket(
                id=95002, source="kalshi", external_id="idx-other", name="Other Mkt", status="open"
            )
            s.add_all([target_mkt, other_mkt])
            await s.flush()

            target_oids = [95100 + i for i in range(10)]
            other_oids = [95200 + i for i in range(40)]
            for oid in target_oids:
                s.add(
                    FuturesOutcome(
                        id=oid, market_id=95001, external_id=f"t-{oid}", name=f"T {oid}", current_probability=0.1
                    )
                )
            for oid in other_oids:
                s.add(
                    FuturesOutcome(
                        id=oid, market_id=95002, external_id=f"o-{oid}", name=f"O {oid}", current_probability=0.02
                    )
                )
            await s.flush()

            # Insert 25k target rows + 120k background rows across 360 days so global captured_at is much wider.
            rows = []
            start = now - timedelta(days=360)
            for step in range(2500):
                ts = start + timedelta(hours=3 * step)
                for oid in target_oids:
                    rows.append(
                        {
                            "outcome_id": oid,
                            "bookmaker": "kalshi",
                            "probability": 0.1,
                            "captured_at": ts,
                            "reading_count": 1,
                        }
                    )
            for step in range(3000):
                ts = start + timedelta(hours=3 * step)
                for oid in other_oids:
                    rows.append(
                        {
                            "outcome_id": oid,
                            "bookmaker": "kalshi",
                            "probability": 0.025,
                            "captured_at": ts,
                            "reading_count": 1,
                        }
                    )

            insert_stmt = text(
                """
                INSERT INTO futures_odds_snapshots
                    (outcome_id, bookmaker, probability, captured_at, reading_count)
                VALUES
                    (:outcome_id, :bookmaker, :probability, :captured_at, :reading_count)
                """
            )
            for offset in range(0, len(rows), 25000):
                await s.execute(insert_stmt, rows[offset : offset + 25000])
            await s.commit()

        async with Session() as s:
            await s.execute(text("ANALYZE futures_odds_snapshots"))
            cutoff = now - timedelta(days=180)
            upper_bound = now + timedelta(days=1)

            inst_plan_rows = (
                await s.execute(
                    text(f"EXPLAIN {_TARGET_INSTANTS_SQL.text}"),
                    {
                        "target_oid": target_oids[0],
                        "cutoff": cutoff,
                        "upper_bound": upper_bound,
                        "dense_limit": 361,
                    },
                )
            ).all()
            inst_plan = "\n".join(r[0] for r in inst_plan_rows)
            assert "idx_fos_outcome_captured" in inst_plan, inst_plan
            assert "ix_futures_odds_snapshots_captured_at" not in inst_plan, inst_plan
            assert "ix_futures_odds_snapshots_outcome_id" not in inst_plan, inst_plan

            dense_plan_rows = (
                await s.execute(
                    text(f"EXPLAIN {_SINGLE_OUTCOME_DENSE_SINGLE_PASS_SQL.text}"),
                    {
                        "target_oid": target_oids[0],
                        "all_oids": target_oids,
                        "cutoff": cutoff,
                        "upper_bound": upper_bound,
                        "bucket_sec": (4320 * 3600) // 120,
                        "n_outcomes": len(target_oids),
                    },
                )
            ).all()
            dense_plan = "\n".join(r[0] for r in dense_plan_rows)
            assert "idx_fos_outcome_captured" in dense_plan, dense_plan
            assert "ix_futures_odds_snapshots_captured_at" not in dense_plan, dense_plan
            assert "ix_futures_odds_snapshots_outcome_id" not in dense_plan, dense_plan


async def test_null_mutually_exclusive_treated_as_one_winner_real_pg():
    """mutually_exclusive=None must stay on the one-winner path (reads siblings + scales)."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)

        async with Session() as s:
            market = FuturesMarket(
                id=96001,
                source="kalshi",
                external_id="null-me-14002",
                name="Null Flag Market",
                category="politics",
                status="open",
                mutually_exclusive=None,
                volume=500000,
            )
            s.add(market)
            await s.flush()

            init_probs = [0.385, 0.345, 0.34, 0.31]  # sum 1.38 -> normalized 0.27899
            outcomes = []
            for idx, p in enumerate(init_probs):
                o = FuturesOutcome(
                    id=96100 + idx,
                    market_id=market.id,
                    external_id=f"null-me-{idx}",
                    name=f"Contender {idx}",
                    current_probability=p,
                    current_yes_bid=p,
                    current_yes_ask=p,
                    last_updated=now,
                )
                s.add(o)
                outcomes.append(o)
            await s.flush()

            target_id = outcomes[0].id
            start = now - timedelta(days=20)
            rows = []
            for step in range(420):  # > 360 -> dense branch
                ts = start + timedelta(hours=step)
                for idx, p in enumerate(init_probs):
                    val = (0.50 if step == 200 else p) if idx == 0 else p
                    rows.append(
                        {
                            "outcome_id": outcomes[idx].id,
                            "bookmaker": "kalshi",
                            "probability": val,
                            "yes_bid": val,
                            "yes_ask": val,
                            "last_price": val,
                            "captured_at": ts,
                            "reading_count": 1,
                        }
                    )
            await s.execute(
                text(
                    """
                    INSERT INTO futures_odds_snapshots
                        (outcome_id, bookmaker, probability, yes_bid, yes_ask, last_price, captured_at, reading_count)
                    VALUES
                        (:outcome_id, :bookmaker, :probability, :yes_bid, :yes_ask, :last_price, :captured_at, :reading_count)
                    """
                ),
                rows,
            )
            await s.commit()

        async with Session() as s:
            field_rows, _ = await fetch_single_outcome_window_snapshots(
                s,
                target_outcome_id=target_id,
                all_outcome_ids=[o.id for o in outcomes],
                cutoff=now - timedelta(hours=720),
                hours=720,
                mutually_exclusive=None,
            )
            assert {r.outcome_id for r in field_rows} == {o.id for o in outcomes}

            full_payload = await _run_history(s, 96001, hours=720, outcome_id=None)
            single_payload = await _run_history(s, 96001, hours=720, outcome_id=target_id)
            full_series = _series_map(full_payload, target_id)
            single_series = _series_map(single_payload, target_id)
            for ts_iso, single_p in single_series.items():
                assert single_p == pytest.approx(full_series[ts_iso], abs=1e-9)
            assert min(single_series.values()) == pytest.approx(0.385 / 1.38, abs=1e-4)
            assert max(single_series.values()) == pytest.approx(0.50 / 1.495, abs=1e-4)


async def test_kalshi_zero_bid_field_parity_and_stretch_bound_real_pg():
    """Zero-bid Kalshi snapshots keep 0-diff parity at kept instants and tight stretch extrema."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)

        async with Session() as s:
            market = FuturesMarket(
                id=97001,
                source="kalshi",
                external_id="zero-bid-stretch-14002",
                name="Zero Bid Dense Board",
                category="politics",
                status="open",
                mutually_exclusive=True,
                volume=800000,
            )
            s.add(market)
            await s.flush()

            specs = [
                ("Leader", 0.40, 0.39, 0.41),
                ("Second", 0.35, 0.34, 0.36),
                ("Third", 0.25, 0.24, 0.26),
                ("Fourth", 0.15, 0.14, 0.16),
                ("ZeroBidA", 0.005, 0.0, 0.01),
                ("ZeroBidB", 0.005, 0.0, 0.01),
            ]
            outcomes = []
            for idx, (name, prob, bid, ask) in enumerate(specs):
                o = FuturesOutcome(
                    id=97100 + idx,
                    market_id=market.id,
                    external_id=f"zb-{idx}",
                    name=name,
                    current_probability=prob,
                    current_yes_bid=bid,
                    current_yes_ask=ask,
                    last_updated=now,
                )
                s.add(o)
                outcomes.append(o)
            await s.flush()

            leader_id = outcomes[0].id
            start = now - timedelta(days=12)
            rows = []
            for step in range(900):  # > 360 -> dense branch over 720h window
                ts = start + timedelta(minutes=15 * step)
                bump = 0.04 if (step % 45) == 10 else (-0.03 if (step % 45) == 25 else 0.0)
                leader_p = 0.40 + bump
                rows.append(
                    {
                        "outcome_id": leader_id,
                        "bookmaker": "kalshi",
                        "probability": leader_p,
                        "yes_bid": leader_p - 0.01,
                        "yes_ask": leader_p + 0.01,
                        "last_price": leader_p,
                        "captured_at": ts,
                        "reading_count": 1,
                    }
                )
                for idx in range(1, 4):
                    _, prob, bid, ask = specs[idx]
                    rows.append(
                        {
                            "outcome_id": outcomes[idx].id,
                            "bookmaker": "kalshi",
                            "probability": prob,
                            "yes_bid": bid,
                            "yes_ask": ask,
                            "last_price": prob,
                            "captured_at": ts,
                            "reading_count": 1,
                        }
                    )
                for idx in (4, 5):
                    # Unsupported zero-bid price spikes for a stretch while remaining rows stay valid.
                    refused = 300 <= step <= 420
                    prob = 0.025 if refused else 0.005
                    rows.append(
                        {
                            "outcome_id": outcomes[idx].id,
                            "bookmaker": "kalshi",
                            "probability": prob,
                            "yes_bid": 0.0,
                            "yes_ask": 0.01,
                            "last_price": None if refused else 0.005,
                            "captured_at": ts,
                            "reading_count": 1,
                        }
                    )
            for offset in range(0, len(rows), 10000):
                await s.execute(
                    text(
                        """
                        INSERT INTO futures_odds_snapshots
                            (outcome_id, bookmaker, probability, yes_bid, yes_ask, last_price, captured_at, reading_count)
                        VALUES
                            (:outcome_id, :bookmaker, :probability, :yes_bid, :yes_ask, :last_price, :captured_at, :reading_count)
                        """
                    ),
                    rows[offset : offset + 10000],
                )
            await s.commit()

        async with Session() as s:
            full_payload = await _run_history(s, 97001, hours=720, outcome_id=None)
            single_payload = await _run_history(s, 97001, hours=720, outcome_id=leader_id)
            full_series = _series_map(full_payload, leader_id)
            single_series = _series_map(single_payload, leader_id)

            assert 0 < len(single_series) < len(full_series)
            for ts_iso, single_p in single_series.items():
                assert single_p == pytest.approx(full_series[ts_iso], abs=1e-9)
            assert max(single_series.keys()) == max(full_series.keys())
            assert min(single_series.keys()) == min(full_series.keys())
            assert max(single_series.values()) == pytest.approx(max(full_series.values()), abs=1e-9)
            assert min(single_series.values()) == pytest.approx(min(full_series.values()), abs=1e-9)

            bucket_sec = (720 * 3600) // 120
            full_buckets: dict[int, list[float]] = {}
            single_buckets: dict[int, list[float]] = {}
            for ts_iso, val in full_series.items():
                b = int(datetime.fromisoformat(ts_iso).timestamp() // bucket_sec)
                full_buckets.setdefault(b, []).append(val)
            for ts_iso, val in single_series.items():
                b = int(datetime.fromisoformat(ts_iso).timestamp() // bucket_sec)
                single_buckets.setdefault(b, []).append(val)
            for b, s_vals in single_buckets.items():
                f_vals = full_buckets[b]
                assert abs(max(f_vals) - max(s_vals)) <= 0.025
                assert abs(min(f_vals) - min(s_vals)) <= 0.025


def _aligned_dense_start(now: datetime, *, hours: int = 720, days_back: int = 20) -> tuple[datetime, int]:
    """Return a bucket-aligned start timestamp at least ``days_back`` before ``now``."""
    bucket_sec = max(3600, int((hours * 3600) // 120))
    raw_epoch = int((now - timedelta(days=days_back)).timestamp())
    aligned_epoch = (raw_epoch // bucket_sec) * bucket_sec
    return datetime.fromtimestamp(aligned_epoch, tz=UTC), bucket_sec


def _row(
    oid: int,
    bookmaker: str,
    prob: float,
    ts: datetime,
    *,
    yes_bid: float | None = None,
    yes_ask: float | None = None,
) -> dict:
    return {
        "outcome_id": oid,
        "bookmaker": bookmaker,
        "probability": prob,
        "yes_bid": yes_bid,
        "yes_ask": yes_ask,
        "last_price": prob if (yes_bid is None or yes_bid > 0) else None,
        "captured_at": ts,
        "reading_count": 1,
    }


async def _seed_market_and_rows(
    session: AsyncSession,
    *,
    market_id: int,
    source: str,
    mutually_exclusive: bool,
    outcome_probs: list[float],
    rows: list[dict],
    now: datetime,
) -> list[int]:
    market = FuturesMarket(
        id=market_id,
        source=source,
        external_id=f"fault-{market_id}",
        name=f"Fault Regression Market {market_id}",
        category="politics",
        status="open",
        mutually_exclusive=mutually_exclusive,
        volume=500000,
    )
    session.add(market)
    await session.flush()

    oids: list[int] = []
    for idx, prob in enumerate(outcome_probs):
        oid = market_id * 100 + idx
        session.add(
            FuturesOutcome(
                id=oid,
                market_id=market.id,
                external_id=f"ext-{oid}",
                name=f"Outcome {idx}",
                current_probability=prob,
                current_yes_bid=prob,
                current_yes_ask=prob,
                last_updated=now,
            )
        )
        oids.append(oid)
    await session.flush()

    insert_stmt = text(
        """
        INSERT INTO futures_odds_snapshots
            (outcome_id, bookmaker, probability, yes_bid, yes_ask, last_price, captured_at, reading_count)
        VALUES
            (:outcome_id, :bookmaker, :probability, :yes_bid, :yes_ask, :last_price, :captured_at, :reading_count)
        """
    )
    for offset in range(0, len(rows), 10000):
        await session.execute(insert_stmt, rows[offset : offset + 10000])
    await session.commit()
    return oids


async def test_14117_fault1_incomplete_field_not_divided_before_late_entrant_real_pg():
    """Fault 1 (#14117): removing ``seen_outcomes >= :n_outcomes`` must fail."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)
        start, _ = _aligned_dense_start(now)
        rows: list[dict] = []
        a_id, b_id, c_id = 9800100, 9800101, 9800102

        # Bucket 0 (incomplete, only A & B -> stay raw) vs Bucket >= 1 (A, B, C present).
        bucket0_specs = [
            (0.36, 0.44),  # +0h: div 0.45, raw 0.36
            (0.45, 0.70),  # +1h (t_raw_hi): div 0.3913, raw 0.45 (bucket-0 raw max!)
            (0.44, 0.44),  # +2h: div 0.50, raw 0.44
            (0.15, 0.60),  # +3h: div 0.20, raw 0.15
            (0.30, 0.50),  # +4h: div 0.375, raw 0.30
            (0.36, 0.44),  # +5h: div 0.45, raw 0.36
        ]
        t_raw_hi = start + timedelta(hours=1)
        for step in range(420):
            ts = start + timedelta(hours=step)
            if step < 6:
                pa, pb = bucket0_specs[step]
                rows.append(_row(a_id, "draftkings", pa, ts, yes_bid=pa))
                rows.append(_row(b_id, "draftkings", pb, ts, yes_bid=pb))
                continue
            if step == 6:  # Global max_p, sup_max_p, max_field_sum
                pa, pb, pc = 0.60, 0.70, 0.70
            elif step == 7:  # Global max avg_ratio = 0.96
                pa, pb, pc = 0.48, 0.01, 0.01
            elif step == 8:  # Global min_p, min_field_sum
                pa, pb, pc = 0.05, 0.20, 0.15
            elif step == 9:  # Global min avg_ratio
                pa, pb, pc = 0.10, 0.90, 0.90
            else:
                pa, pb, pc = 0.30, 0.35, 0.35
            rows.append(_row(a_id, "draftkings", pa, ts, yes_bid=pa))
            rows.append(_row(b_id, "draftkings", pb, ts, yes_bid=pb))
            rows.append(_row(c_id, "draftkings", pc, ts, yes_bid=pc))

        async with Session() as s:
            await _seed_market_and_rows(
                s,
                market_id=98001,
                source="kalshi",
                mutually_exclusive=True,
                outcome_probs=[0.30, 0.35, 0.35],
                rows=rows,
                now=now,
            )
        async with Session() as s:
            full_s = _series_map(await _run_history(s, 98001, hours=720, outcome_id=None), a_id)
            single_s = _series_map(await _run_history(s, 98001, hours=720, outcome_id=a_id), a_id)
            assert t_raw_hi.isoformat() in full_s
            assert t_raw_hi.isoformat() in single_s
            assert single_s[t_raw_hi.isoformat()] == pytest.approx(full_s[t_raw_hi.isoformat()], abs=1e-9)


async def test_14117_fault2_cap_160_percent_not_relaxed_to_1600_percent_real_pg():
    """Fault 2 (#14117): relaxing ``field_sum <= 1.6`` to ``<= 16.0`` must fail."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)
        start, _ = _aligned_dense_start(now)
        rows: list[dict] = []
        a_id, b_id, c_id = 9800200, 9800201, 9800202

        # Target Bucket 2 (steps 12..17) interior +1h has sum=1.80 > 1.60 -> raw 0.45 beats +2h (0.42).
        b2_specs = [
            (0.38, 0.31, 0.31),  # +0h: sum=1.00, est=0.38
            (0.45, 0.70, 0.65),  # +1h (t_over): sum=1.80 -> raw=0.45, Fault2 est=0.25!
            (0.42, 0.30, 0.28),  # +2h: sum=1.00, est=0.42
            (0.15, 0.45, 0.40),  # +3h: sum=1.00, est=0.15 (< 0.25)
            (0.32, 0.34, 0.34),  # +4h: sum=1.00, est=0.32
            (0.38, 0.31, 0.31),  # +5h: sum=1.00, est=0.38
        ]
        t_over = start + timedelta(hours=13)
        for step in range(420):
            ts = start + timedelta(hours=step)
            if 12 <= step < 18:
                pa, pb, pc = b2_specs[step - 12]
            elif step == 2:  # Global max_p, max_field_sum
                pa, pb, pc = 0.65, 0.75, 0.70
            elif step == 3:  # Global max avg_ratio
                pa, pb, pc = 0.45, 0.03, 0.02
            elif step == 4:  # Global min_p, min_field_sum
                pa, pb, pc = 0.05, 0.20, 0.15
            elif step == 5:  # Global min avg_ratio
                pa, pb, pc = 0.10, 0.90, 0.90
            else:
                pa, pb, pc = 0.30, 0.35, 0.35
            rows.append(_row(a_id, "kalshi", pa, ts, yes_bid=pa, yes_ask=pa))
            rows.append(_row(b_id, "kalshi", pb, ts, yes_bid=pb, yes_ask=pb))
            rows.append(_row(c_id, "kalshi", pc, ts, yes_bid=pc, yes_ask=pc))

        async with Session() as s:
            await _seed_market_and_rows(
                s,
                market_id=98002,
                source="kalshi",
                mutually_exclusive=True,
                # Gotcha 43 (#14043): current board itself sums to 1.80 > 1.60,
                # so history stays on raw scale and exercises field_sum <= 1.6.
                outcome_probs=[0.60, 0.60, 0.60],
                rows=rows,
                now=now,
            )
        async with Session() as s:
            full_s = _series_map(await _run_history(s, 98002, hours=720, outcome_id=None), a_id)
            single_s = _series_map(await _run_history(s, 98002, hours=720, outcome_id=a_id), a_id)
            assert t_over.isoformat() in full_s
            assert t_over.isoformat() in single_s
            assert single_s[t_over.isoformat()] == pytest.approx(0.45, abs=1e-9)


async def test_14117_fault3_lag_partitioned_by_outcome_and_book_real_pg():
    """Fault 3 (#14117): dropping ``bookmaker`` from ``LAG PARTITION BY`` must fail."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)
        start, _ = _aligned_dense_start(now)
        rows: list[dict] = []
        a_id, b_id, c_id = 9800300, 9800301, 9800302

        # Step 0 has book1 ("draftkings"); Bucket 2 (steps 12..17) has only book2 ("fanduel").
        # Dropping book from LAG gives fanduel prev_p from draftkings -> seen_outcomes=0 -> stays raw,
        # so +2h (raw 0.48, norm 0.32) falsely beats +1h (norm 0.45) on fanduel!
        b2_specs = [
            (0.38, 0.31, 0.31),  # +0h: sum=1.00, norm=0.38
            (0.45, 0.27, 0.28),  # +1h (t_norm_hi): sum=1.00, norm=0.45
            (0.48, 0.52, 0.50),  # +2h: sum=1.50, norm=0.32, raw=0.48!
            (0.20, 0.40, 0.40),  # +3h: sum=1.00, norm=0.20
            (0.30, 0.35, 0.35),  # +4h: sum=1.00, norm=0.30
            (0.38, 0.31, 0.31),  # +5h: sum=1.00, norm=0.38
        ]
        t_norm_hi = start + timedelta(hours=13)
        for step in range(420):
            ts = start + timedelta(hours=step)
            if step == 0:
                for oid, p in ((a_id, 0.05), (b_id, 0.05), (c_id, 0.05)):
                    rows.append(_row(oid, "draftkings", p, ts, yes_bid=p))
                continue
            if 12 <= step < 18:
                pa, pb, pc = b2_specs[step - 12]
            elif step == 2:
                pa, pb, pc = 0.65, 0.70, 0.70  # global max_p & max_field_sum
            elif step == 3:
                pa, pb, pc = 0.46, 0.02, 0.02  # global max avg_ratio = 0.92
            elif step == 4:
                pa, pb, pc = 0.06, 0.20, 0.14  # global min_p & min_field_sum = 0.40
            elif step == 5:
                pa, pb, pc = 0.10, 0.90, 0.90  # global min avg_ratio
            else:
                pa, pb, pc = 0.30, 0.35, 0.35
            for oid, p in ((a_id, pa), (b_id, pb), (c_id, pc)):
                rows.append(_row(oid, "fanduel", p, ts, yes_bid=p))

        async with Session() as s:
            await _seed_market_and_rows(
                s,
                market_id=98003,
                source="odds_api",
                mutually_exclusive=True,
                outcome_probs=[0.30, 0.35, 0.35],
                rows=rows,
                now=now,
            )
        async with Session() as s:
            full_s = _series_map(await _run_history(s, 98003, hours=720, outcome_id=None), a_id)
            single_s = _series_map(await _run_history(s, 98003, hours=720, outcome_id=a_id), a_id)
            assert t_norm_hi.isoformat() in full_s
            assert t_norm_hi.isoformat() in single_s
            assert single_s[t_norm_hi.isoformat()] == pytest.approx(0.45, abs=1e-9)


async def test_14117_fault4_running_field_sum_partitioned_by_book_real_pg():
    """Fault 4 (#14117): removing ``PARTITION BY book`` from ``running_field`` must fail."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)
        start, _ = _aligned_dense_start(now)
        rows: list[dict] = []
        a_id, b_id, c_id = 9800400, 9800401, 9800402

        # Both books quote at every step. Without PARTITION BY book, combined field_sum ~2.0+ > 1.60,
        # forcing est_printed to fall back to raw -> +2h (raw 0.48, norm 0.32) beats +1h (norm 0.45).
        b2_specs = [
            (0.38, 0.31, 0.31),  # +0h: per-book sum=1.00, norm=0.38
            (0.45, 0.27, 0.28),  # +1h (t_norm_hi): per-book sum=1.00, norm=0.45
            (0.48, 0.52, 0.50),  # +2h: per-book sum=1.50, norm=0.32, raw=0.48!
            (0.20, 0.40, 0.40),  # +3h: per-book sum=1.00, norm=0.20
            (0.30, 0.35, 0.35),  # +4h: per-book sum=1.00, norm=0.30
            (0.38, 0.31, 0.31),  # +5h: per-book sum=1.00, norm=0.38
        ]
        t_norm_hi = start + timedelta(hours=13)
        for step in range(420):
            ts = start + timedelta(hours=step)
            if 12 <= step < 18:
                pa, pb, pc = b2_specs[step - 12]
            elif step == 2:
                pa, pb, pc = 0.65, 0.70, 0.70
            elif step == 3:
                pa, pb, pc = 0.46, 0.02, 0.02
            elif step == 4:
                pa, pb, pc = 0.06, 0.20, 0.14
            elif step == 5:
                pa, pb, pc = 0.10, 0.90, 0.90
            else:
                pa, pb, pc = 0.30, 0.35, 0.35
            for book in ("draftkings", "fanduel"):
                for oid, p in ((a_id, pa), (b_id, pb), (c_id, pc)):
                    rows.append(_row(oid, book, p, ts, yes_bid=p))

        async with Session() as s:
            await _seed_market_and_rows(
                s,
                market_id=98004,
                source="odds_api",
                mutually_exclusive=True,
                outcome_probs=[0.30, 0.35, 0.35],
                rows=rows,
                now=now,
            )
        async with Session() as s:
            full_s = _series_map(await _run_history(s, 98004, hours=720, outcome_id=None), a_id)
            single_s = _series_map(await _run_history(s, 98004, hours=720, outcome_id=a_id), a_id)
            assert t_norm_hi.isoformat() in full_s
            assert t_norm_hi.isoformat() in single_s
            assert single_s[t_norm_hi.isoformat()] == pytest.approx(0.45, abs=1e-9)


async def test_14117_fault5_stretch_high_of_estimate_preserved_real_pg():
    """Fault 5 (#14117): dropping per-bucket ``avg_est_printed DESC`` must fail."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)
        start, _ = _aligned_dense_start(now)
        rows: list[dict] = []
        a_id, b_id, c_id = 9800500, 9800501, 9800502

        # +1h has yes_bid=0 so sup_avg_est_printed is NULL; only avg_est_printed DESC picks it.
        t_est_hi = start + timedelta(hours=13)
        for step in range(420):
            ts = start + timedelta(hours=step)
            bid_a = 0.30
            if step == 13:
                pa, pb, pc, bid_a = 0.45, 0.275, 0.275, 0.0
            elif 12 <= step < 18:
                pa = 0.35 if step in (12, 17) else (0.18 if step == 15 else 0.32)
                pb = pc = (1.0 - pa) / 2.0
                bid_a = pa
            elif step == 2:
                pa, pb, pc, bid_a = 0.65, 0.70, 0.70, 0.65
            elif step == 3:
                pa, pb, pc, bid_a = 0.48, 0.01, 0.01, 0.48
            elif step == 4:
                pa, pb, pc, bid_a = 0.05, 0.20, 0.15, 0.05
            elif step == 5:
                pa, pb, pc, bid_a = 0.10, 0.90, 0.90, 0.10
            else:
                pa, pb, pc = 0.30, 0.35, 0.35
            rows.append(_row(a_id, "draftkings", pa, ts, yes_bid=bid_a))
            rows.append(_row(b_id, "draftkings", pb, ts, yes_bid=pb))
            rows.append(_row(c_id, "draftkings", pc, ts, yes_bid=pc))

        async with Session() as s:
            await _seed_market_and_rows(
                s,
                market_id=98005,
                source="odds_api",
                mutually_exclusive=True,
                outcome_probs=[0.30, 0.35, 0.35],
                rows=rows,
                now=now,
            )
        async with Session() as s:
            _, target_ts = await fetch_single_outcome_window_snapshots(
                s,
                target_outcome_id=a_id,
                all_outcome_ids=[a_id, b_id, c_id],
                cutoff=now - timedelta(hours=720),
                hours=720,
                mutually_exclusive=True,
            )
            assert t_est_hi in target_ts


async def test_14117_fault6_stretch_low_of_estimate_preserved_real_pg():
    """Fault 6 (#14117): dropping per-bucket ``avg_est_printed ASC`` must fail."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)
        start, _ = _aligned_dense_start(now)
        rows: list[dict] = []
        a_id, b_id, c_id = 9800600, 9800601, 9800602

        # +1h has yes_bid=0 so sup_avg_est_printed is NULL; only avg_est_printed ASC picks it.
        t_est_lo = start + timedelta(hours=13)
        for step in range(420):
            ts = start + timedelta(hours=step)
            bid_a = 0.30
            if step == 13:
                pa, pb, pc, bid_a = 0.14, 0.43, 0.43, 0.0
            elif 12 <= step < 18:
                pa = 0.32 if step in (12, 17) else (0.45 if step == 15 else 0.25)
                pb = pc = (1.0 - pa) / 2.0
                bid_a = pa
            elif step == 2:
                pa, pb, pc, bid_a = 0.65, 0.70, 0.70, 0.65
            elif step == 3:
                pa, pb, pc, bid_a = 0.48, 0.01, 0.01, 0.48
            elif step == 4:
                pa, pb, pc, bid_a = 0.05, 0.20, 0.15, 0.05
            elif step == 5:
                pa, pb, pc, bid_a = 0.10, 0.90, 0.90, 0.10
            else:
                pa, pb, pc = 0.30, 0.35, 0.35
            rows.append(_row(a_id, "draftkings", pa, ts, yes_bid=bid_a))
            rows.append(_row(b_id, "draftkings", pb, ts, yes_bid=pb))
            rows.append(_row(c_id, "draftkings", pc, ts, yes_bid=pc))

        async with Session() as s:
            await _seed_market_and_rows(
                s,
                market_id=98006,
                source="odds_api",
                mutually_exclusive=True,
                outcome_probs=[0.30, 0.35, 0.35],
                rows=rows,
                now=now,
            )
        async with Session() as s:
            _, target_ts = await fetch_single_outcome_window_snapshots(
                s,
                target_outcome_id=a_id,
                all_outcome_ids=[a_id, b_id, c_id],
                cutoff=now - timedelta(hours=720),
                hours=720,
                mutually_exclusive=True,
            )
            assert t_est_lo in target_ts


async def test_14117_fault7_window_raw_high_one_winner_preserved_real_pg():
    """Fault 7 (#14117): dropping global ``max_p DESC`` in one-winner dense SQL must fail."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)
        start, _ = _aligned_dense_start(now)
        rows: list[dict] = []
        a_id, b_id, c_id = 9800700, 9800701, 9800702

        # At step 13 (+1h): draftkings=0.72, fanduel=0.10, both yes_bid=0 -> avg=0.25625 (interior),
        # sup_max_p=NULL, max_p=0.72 (global raw high!).
        t_raw_hi = start + timedelta(hours=13)
        for step in range(420):
            ts = start + timedelta(hours=step)
            if step == 13:
                for oid, p in ((a_id, 0.72), (b_id, 0.44), (c_id, 0.44)):
                    rows.append(_row(oid, "draftkings", p, ts, yes_bid=0.0))
                for oid, p in ((a_id, 0.10), (b_id, 0.75), (c_id, 0.75)):
                    rows.append(_row(oid, "fanduel", p, ts, yes_bid=0.0))
                continue
            if 12 <= step < 18:
                pa = 0.32 if step in (12, 17) else (0.45 if step == 15 else 0.14)
                pb = pc = (1.0 - pa) / 2.0
            elif step == 2:
                pa, pb, pc = 0.62, 0.64, 0.64  # global sup_max_p=0.62 < 0.72, max_field_sum=1.90
            elif step == 3:
                pa, pb, pc = 0.48, 0.01, 0.01  # global max avg_ratio=0.96
            elif step == 4:
                pa, pb, pc = 0.05, 0.20, 0.15  # global min_p, min_field_sum
            elif step == 5:
                pa, pb, pc = 0.10, 0.90, 0.90  # global min avg_ratio
            else:
                pa, pb, pc = 0.30, 0.35, 0.35
            for book in ("draftkings", "fanduel"):
                for oid, p in ((a_id, pa), (b_id, pb), (c_id, pc)):
                    rows.append(_row(oid, book, p, ts, yes_bid=p))

        async with Session() as s:
            await _seed_market_and_rows(
                s,
                market_id=98007,
                source="odds_api",
                mutually_exclusive=True,
                outcome_probs=[0.30, 0.35, 0.35],
                rows=rows,
                now=now,
            )
        async with Session() as s:
            _, target_ts = await fetch_single_outcome_window_snapshots(
                s,
                target_outcome_id=a_id,
                all_outcome_ids=[a_id, b_id, c_id],
                cutoff=now - timedelta(hours=720),
                hours=720,
                mutually_exclusive=True,
            )
            assert t_raw_hi in target_ts


async def test_14117_fault8_window_ratio_high_preserved_real_pg():
    """Fault 8 (#14117): dropping global ``avg_ratio DESC`` must fail."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)
        start, _ = _aligned_dense_start(now)
        rows: list[dict] = []
        a_id, b_id, c_id = 9800800, 9800801, 9800802

        # Bucket 0 (incomplete, only A & B -> est_printed=raw): step 1 has A=0.45, B=0.05 ->
        # avg_ratio=0.90 (global max!), while step 2 has A=0.48 (bucket-0 avg_est_printed max) and
        # step 3 has A=0.20 (bucket-0 avg_est_printed min).
        bucket0_specs = [
            (0.32, 0.28),  # +0h
            (0.45, 0.05),  # +1h (t_ratio_hi): ratio=0.90, field_sum=0.50, raw=0.45
            (0.48, 0.12),  # +2h: ratio=0.80, raw=0.48
            (0.20, 0.25),  # +3h: raw=0.20
            (0.30, 0.30),  # +4h: raw=0.30
            (0.32, 0.28),  # +5h
        ]
        t_ratio_hi = start + timedelta(hours=1)
        for step in range(420):
            ts = start + timedelta(hours=step)
            if step < 6:
                pa, pb = bucket0_specs[step]
                rows.append(_row(a_id, "draftkings", pa, ts, yes_bid=pa))
                rows.append(_row(b_id, "draftkings", pb, ts, yes_bid=pb))
                continue
            if step == 6:
                pa, pb, pc = 0.65, 0.65, 0.65  # global max_p, sup_max_p, max_field_sum
            elif step == 7:
                pa, pb, pc = 0.04, 0.18, 0.18  # global min_p, min_field_sum=0.40, ratio=0.10
            elif step == 8:
                pa, pb, pc = 0.10, 0.90, 0.90  # global min avg_ratio
            else:
                pa, pb, pc = 0.30, 0.35, 0.35
            rows.append(_row(a_id, "draftkings", pa, ts, yes_bid=pa))
            rows.append(_row(b_id, "draftkings", pb, ts, yes_bid=pb))
            rows.append(_row(c_id, "draftkings", pc, ts, yes_bid=pc))

        async with Session() as s:
            await _seed_market_and_rows(
                s,
                market_id=98008,
                source="odds_api",
                mutually_exclusive=True,
                outcome_probs=[0.30, 0.35, 0.35],
                rows=rows,
                now=now,
            )
        async with Session() as s:
            _, target_ts = await fetch_single_outcome_window_snapshots(
                s,
                target_outcome_id=a_id,
                all_outcome_ids=[a_id, b_id, c_id],
                cutoff=now - timedelta(hours=720),
                hours=720,
                mutually_exclusive=True,
            )
            assert t_ratio_hi in target_ts


async def test_14117_fault9_stretch_supported_high_preserved_real_pg():
    """Fault 9 (#14117): dropping per-bucket ``sup_avg_est_printed DESC`` must fail."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)
        start, _ = _aligned_dense_start(now)
        rows: list[dict] = []
        a_id, b_id, c_id = 9800900, 9800901, 9800902

        # Bucket 2 has supported high +1h (0.40, yes_bid=0.39) shadowed in avg_est_printed DESC
        # by unsupported +2h (0.50, yes_bid=0.0).
        t_sup_hi = start + timedelta(hours=13)
        for step in range(420):
            ts = start + timedelta(hours=step)
            bid_a = 0.30
            if step == 13:
                pa, pb, pc, bid_a = 0.40, 0.30, 0.30, 0.39
            elif step == 14:
                pa, pb, pc, bid_a = 0.50, 0.25, 0.25, 0.0
            elif 12 <= step < 18:
                pa = 0.32 if step in (12, 17) else (0.15 if step == 15 else 0.28)
                pb = pc = (1.0 - pa) / 2.0
                bid_a = pa - 0.01
            elif step == 2:
                pa, pb, pc, bid_a = 0.65, 0.65, 0.65, 0.64  # global max_p, sup_max_p, max_field_sum
            elif step == 3:
                pa, pb, pc, bid_a = 0.48, 0.01, 0.01, 0.47  # global max avg_ratio
            elif step == 4:
                pa, pb, pc, bid_a = 0.05, 0.20, 0.15, 0.04  # global min_p, min_field_sum
            elif step == 5:
                pa, pb, pc, bid_a = 0.10, 0.90, 0.90, 0.09  # global min avg_ratio
            else:
                pa, pb, pc, bid_a = 0.30, 0.35, 0.35, 0.29
            rows.append(_row(a_id, "kalshi", pa, ts, yes_bid=bid_a, yes_ask=pa + 0.01))
            rows.append(_row(b_id, "kalshi", pb, ts, yes_bid=pb - 0.01, yes_ask=pb + 0.01))
            rows.append(_row(c_id, "kalshi", pc, ts, yes_bid=pc - 0.01, yes_ask=pc + 0.01))

        async with Session() as s:
            await _seed_market_and_rows(
                s,
                market_id=98009,
                source="kalshi",
                mutually_exclusive=True,
                outcome_probs=[0.30, 0.35, 0.35],
                rows=rows,
                now=now,
            )
        async with Session() as s:
            full_s = _series_map(await _run_history(s, 98009, hours=720, outcome_id=None), a_id)
            single_s = _series_map(await _run_history(s, 98009, hours=720, outcome_id=a_id), a_id)
            assert t_sup_hi.isoformat() in full_s
            assert t_sup_hi.isoformat() in single_s
            assert single_s[t_sup_hi.isoformat()] == pytest.approx(0.40, abs=1e-9)


async def test_14117_fault10_non_exclusive_window_raw_high_preserved_real_pg():
    """Fault 10 (#14117): dropping global ``max_p DESC`` in ``_NON_EXCLUSIVE_TARGET_DENSE_SQL`` must fail."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)
        start, _ = _aligned_dense_start(now)
        rows: list[dict] = []
        a_id, b_id = 9801000, 9801001

        # Non-exclusive dense branch: step 13 has draftkings=0.78 (bid=0), fanduel=0.10 (bid=0) ->
        # max_p=0.78 (global high), avg_p=0.44 (interior to bucket [0.15, 0.55]), sup_*=NULL.
        t_raw_hi = start + timedelta(hours=13)
        for step in range(420):
            ts = start + timedelta(hours=step)
            if step == 13:
                rows.append(_row(a_id, "draftkings", 0.78, ts, yes_bid=0.0))
                rows.append(_row(a_id, "fanduel", 0.10, ts, yes_bid=0.0))
                rows.append(_row(b_id, "draftkings", 0.20, ts, yes_bid=0.20))
                continue
            if 12 <= step < 18:
                pa = 0.30 if step in (12, 17) else (0.55 if step == 15 else 0.15)
            elif step == 2:
                pa = 0.65  # global sup_max_p < 0.78
            elif step == 3:
                pa = 0.05  # global min_p & sup_min_p
            else:
                pa = 0.25
            rows.append(_row(a_id, "draftkings", pa, ts, yes_bid=pa))
            rows.append(_row(a_id, "fanduel", pa, ts, yes_bid=pa))
            rows.append(_row(b_id, "draftkings", 0.20, ts, yes_bid=0.20))

        async with Session() as s:
            await _seed_market_and_rows(
                s,
                market_id=98010,
                source="odds_api",
                mutually_exclusive=False,
                outcome_probs=[0.25, 0.20],
                rows=rows,
                now=now,
            )
        async with Session() as s:
            _, target_ts = await fetch_single_outcome_window_snapshots(
                s,
                target_outcome_id=a_id,
                all_outcome_ids=[a_id, b_id],
                cutoff=now - timedelta(hours=720),
                hours=720,
                mutually_exclusive=False,
            )
            assert t_raw_hi in target_ts


def _linear_eval_iso(points: list[dict], target: datetime) -> float:
    parsed = sorted(
        ((datetime.fromisoformat(p["timestamp"]), float(p["probability"])) for p in points),
        key=lambda item: item[0],
    )
    assert parsed, "expected non-empty series"
    assert parsed[0][0] <= target <= parsed[-1][0], (
        f"target {target.isoformat()} outside [{parsed[0][0].isoformat()}, {parsed[-1][0].isoformat()}]"
    )
    for idx in range(len(parsed) - 1):
        t0, y0 = parsed[idx]
        t1, y1 = parsed[idx + 1]
        if t0 == target:
            return y0
        if t0 <= target <= t1:
            if t1 == t0:
                return y1
            frac = (target - t0).total_seconds() / (t1 - t0).total_seconds()
            return y0 + frac * (y1 - y0)
    return parsed[-1][1]


def _ios_gap_bridges(timestamps: list[datetime]) -> int:
    from statistics import median

    ts = sorted(timestamps)
    if len(ts) < 4:
        return 0
    gaps = [(ts[i + 1] - ts[i]).total_seconds() for i in range(len(ts) - 1)]
    threshold = max(7200.0, 6.0 * median(gaps))
    return sum(1 for g in gaps if g > threshold)


async def _run_timeline(session: AsyncSession, market_id: int, *, hours: int):
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_unsupported_opening_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "add_timeline_steps", AsyncMock()),
        patch.object(futures_route, "out_legs_by_market", AsyncMock(return_value={})),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
    ):
        return await futures_route.get_probability_timeline(
            market_id=market_id,
            top=10,
            hours=hours,
            db=session,
            representation=futures_route.REPRESENTATION_SOURCE,
            history_range=None,
        )


def _timeline_series_for(payload: dict, outcome_id: int) -> list[dict]:
    name = next(o["name"] for o in payload["outcomes"] if o["id"] == outcome_id)
    out = []
    for entry in payload["timeline"]:
        if name in entry["outcomes"]:
            out.append({"timestamp": entry["timestamp"], "probability": entry["outcomes"][name]})
    return out


@pytest.mark.parametrize("anchor_hour_utc", [1, 3])
async def test_14185_folded_flat_stretch_stays_flat_across_chart_routes_and_planted_fault_real_pg(
    anchor_hour_utc: int,
):
    """#14185 Done-when 2 & 4 on real Postgres: folded 30d flat + 27d jump stays flat."""
    from app.services import finished_event_history
    from app.tasks import retention
    from app.utils import folded_futures_snapshots as ffs
    from app.utils import futures_single_outcome_history as so_hist

    async with _isolated_pg_schema() as Session:
        now_floor = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        now = now_floor - timedelta(hours=(now_floor.hour - anchor_hour_utc) % 24)
        start = now - timedelta(days=57)
        jump_idx = 360  # 30 days * 12 two-hour readings/day
        total_steps = jump_idx + 324  # 57 days total, ends 2h before now
        oid_a, oid_b = 9818500, 9818501

        rows: list[dict] = []
        for step in range(total_steps):
            ts = start + timedelta(hours=2 * step)
            pa = 0.30 if step < jump_idx else 0.50
            # Keep rival moving slightly on each interval so non-folded rows exist too,
            # while testing both before and after folding outcome A.
            pb = 0.70 if step < jump_idx else 0.50
            rows.append(_row(oid_a, "kalshi", pa, ts, yes_bid=pa - 0.01, yes_ask=pa + 0.01))
            rows.append(_row(oid_b, "kalshi", pb, ts, yes_bid=pb - 0.01, yes_ask=pb + 0.01))

        mid_flat = start + timedelta(days=15)
        pre_bucket_flat = start + timedelta(days=29)
        pre_jump = start + timedelta(hours=2 * (jump_idx - 1))
        at_jump = start + timedelta(hours=2 * jump_idx)
        end_ts = start + timedelta(hours=2 * (total_steps - 1))

        async with Session() as s:
            await _seed_market_and_rows(
                s,
                market_id=98185,
                source="kalshi",
                mutually_exclusive=True,
                outcome_probs=[0.50, 0.50],
                rows=rows,
                now=now,
            )

        def _assert_flat_chart(
            pts: list[dict],
            *,
            label: str,
            end_tol_s: float = 0.0,
            check_2h_pre_jump: bool = True,
            check_gap_bridges: bool = True,
        ):
            assert len(pts) > 10, f"{label}: expected non-sparse (>10 pts), got {len(pts)}"
            first_t = datetime.fromisoformat(pts[0]["timestamp"])
            last_t = datetime.fromisoformat(pts[-1]["timestamp"])
            assert abs((last_t - end_ts).total_seconds()) <= end_tol_s, (
                f"{label}: last point moved earlier: {last_t.isoformat()} vs {end_ts.isoformat()}"
            )
            assert first_t <= mid_flat
            assert _linear_eval_iso(pts, mid_flat) == pytest.approx(0.30, abs=0.005), label
            assert _linear_eval_iso(pts, pre_bucket_flat) == pytest.approx(0.30, abs=0.005), label
            if check_2h_pre_jump:
                assert _linear_eval_iso(pts, pre_jump) == pytest.approx(0.30, abs=0.005), label
            assert _linear_eval_iso(pts, at_jump) == pytest.approx(0.50, abs=0.005), label
            if check_gap_bridges:
                assert _ios_gap_bridges([datetime.fromisoformat(p["timestamp"]) for p in pts]) == 0, label

        async with Session() as s:
            pre_multi = await _run_history(s, 98185, hours=2160, outcome_id=None)
            pre_single = await _run_history(s, 98185, hours=2160, outcome_id=oid_a)
            pre_tl = await _run_timeline(s, 98185, hours=2160)
            assert not pre_multi.get("sparse")
            assert not pre_single.get("sparse")
            _assert_flat_chart(
                next(o["history"] for o in pre_multi["outcomes"] if o["outcome_id"] == oid_a),
                label="pre_fold_multi",
            )
            pre_single_pts = next(
                o["history"] for o in pre_single["outcomes"] if o["outcome_id"] == oid_a
            )
            _assert_flat_chart(
                pre_single_pts,
                label="pre_fold_single",
                # Pre-fold dense query groups into 18h buckets before thinning, so the
                # boundary bucket across the step interpolates the final 2h point and
                # 16h intra-bucket pairs vs 2h transitions shift the median gap by hour;
                # full flat-stretch equivalence up to pre_bucket_flat still holds.
                check_2h_pre_jump=False,
                check_gap_bridges=False,
            )
            pre_single_bridges = _ios_gap_bridges(
                [datetime.fromisoformat(p["timestamp"]) for p in pre_single_pts]
            )
            _assert_flat_chart(
                _timeline_series_for(pre_tl, oid_a),
                label="pre_fold_timeline",
                end_tol_s=3600.0,
            )

        async with Session() as s:
            with patch.object(
                finished_event_history, "invalidate_finished_event_history", AsyncMock()
            ):
                deleted, updated = await retention._collapse_partition_sql(
                    s, retention._TABLE_CONFIG["futures"], oid_a, now + timedelta(hours=1)
                )
                await s.commit()
            assert updated == 2
            assert deleted == total_steps - 2
            count_after = (
                await s.execute(
                    text("SELECT count(*) FROM futures_odds_snapshots WHERE outcome_id = :oid"),
                    {"oid": oid_a},
                )
            ).scalar_one()
            assert count_after == 2

        async with Session() as s:
            post_multi = await _run_history(s, 98185, hours=2160, outcome_id=None)
            post_single = await _run_history(s, 98185, hours=2160, outcome_id=oid_a)
            post_tl = await _run_timeline(s, 98185, hours=2160)
            assert not post_multi.get("sparse")
            assert not post_single.get("sparse")
            _assert_flat_chart(
                next(o["history"] for o in post_multi["outcomes"] if o["outcome_id"] == oid_a),
                label="post_fold_multi",
            )
            post_single_pts = next(
                o["history"] for o in post_single["outcomes"] if o["outcome_id"] == oid_a
            )
            _assert_flat_chart(
                post_single_pts,
                label="post_fold_single",
            )
            post_single_bridges = _ios_gap_bridges(
                [datetime.fromisoformat(p["timestamp"]) for p in post_single_pts]
            )
            assert post_single_bridges <= pre_single_bridges
            _assert_flat_chart(
                _timeline_series_for(post_tl, oid_a),
                label="post_fold_timeline",
                end_tol_s=3600.0,
            )

            # Straddling shorter window (`hours=720`, 30d): the 0.30 keeper's captured_at is
            # 27 days before cutoff (57d ago), yet its valid_until spans up to 27d ago (3d
            # inside the 30d window). Both the straddling 0.30 run and the 0.50 run render.
            straddle_single = await _run_history(s, 98185, hours=720, outcome_id=oid_a)
            straddle_pts = next(
                o["history"] for o in straddle_single["outcomes"] if o["outcome_id"] == oid_a
            )
            assert not straddle_single.get("sparse")
            assert len(straddle_pts) > 10
            assert datetime.fromisoformat(straddle_pts[-1]["timestamp"]) == end_ts
            assert _linear_eval_iso(straddle_pts, now - timedelta(days=28)) == pytest.approx(0.30, abs=0.005)
            assert _linear_eval_iso(straddle_pts, pre_jump) == pytest.approx(0.30, abs=0.005)
            assert _linear_eval_iso(straddle_pts, at_jump) == pytest.approx(0.50, abs=0.005)
            assert _linear_eval_iso(straddle_pts, end_ts) == pytest.approx(0.50, abs=0.005)

            # Shorter straddle (`hours=600`, 25d): only the 0.50 keeper straddles cutoff.
            straddle_post_jump = await _run_history(s, 98185, hours=600, outcome_id=oid_a)
            spj_pts = next(
                o["history"] for o in straddle_post_jump["outcomes"] if o["outcome_id"] == oid_a
            )
            assert len(spj_pts) > 10
            assert datetime.fromisoformat(spj_pts[-1]["timestamp"]) == end_ts
            assert all(abs(p["probability"] - 0.50) < 0.005 for p in spj_pts)

            # Planted fault (Done-when #4): disabling folded expansion reproduces the broken slope.
            noop_expand = lambda rows, **_kw: list(rows)
            noop_straddle = AsyncMock(return_value=[])
            with (
                patch.object(so_hist, "expand_folded_snapshot_rows", noop_expand),
                patch.object(so_hist, "fetch_straddling_folded_rows", noop_straddle),
                patch.object(futures_route, "_expand_folded_snapshot_rows", noop_expand),
                patch.object(futures_route, "_fetch_straddling_folded_rows", noop_straddle),
                patch.object(ffs, "expand_folded_snapshot_rows", noop_expand),
            ):
                broken_single = await _run_history(s, 98185, hours=2160, outcome_id=oid_a)
                broken_pts = next(
                    o["history"] for o in broken_single["outcomes"] if o["outcome_id"] == oid_a
                )
                assert len(broken_pts) == 2
                assert _linear_eval_iso(broken_pts, mid_flat) > 0.35


async def test_14185_dense_single_pass_folded_plus_unfolded_and_bridge_isolation_real_pg():
    """#14185: dense single-pass path keeps folded flat stretch, uses index, and ignores rc=1 bridge."""
    from app.services import finished_event_history
    from app.tasks import retention
    from app.utils import folded_futures_snapshots as ffs
    from app.utils import futures_single_outcome_history as so_hist

    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        start = now - timedelta(days=50)
        oid_a, oid_b, oid_c = 9818600, 9818601, 9818602

        rows: list[dict] = []
        # Days 0..29 (360 two-hour readings): flat 0.30 (collapses to 1 keeper row, rc=360)
        for step in range(360):
            ts = start + timedelta(hours=2 * step)
            rows.append(_row(oid_a, "kalshi", 0.30, ts, yes_bid=0.29, yes_ask=0.31))
            rows.append(_row(oid_b, "kalshi", 0.60, ts, yes_bid=0.59, yes_ask=0.61))
            rows.append(_row(oid_c, "kalshi", 0.10, ts, yes_bid=0.09, yes_ask=0.11))

        # Days 30..49 (>380 hourly varying readings -> forces is_dense=True in single-pass SQL)
        dense_start = start + timedelta(days=30)
        for step in range(420):
            ts = dense_start + timedelta(hours=step)
            pa = 0.50 + (step % 5) * 0.01
            pb = 0.90 - pa
            rows.append(_row(oid_a, "kalshi", pa, ts, yes_bid=pa - 0.01, yes_ask=pa + 0.01))
            rows.append(_row(oid_b, "kalshi", pb, ts, yes_bid=pb - 0.01, yes_ask=pb + 0.01))
            rows.append(_row(oid_c, "kalshi", 0.10, ts, yes_bid=0.09, yes_ask=0.11))

        # Seed a separate outcome/market with ONLY a single rc=1 closure-bridged row
        # (`reading_count=1`, `valid_until=t0 + 10d`) to prove PG never expands rc=1.
        bridge_mkt_id = 98187
        bridge_oid_a, bridge_oid_b = 9818700, 9818701
        b_t0 = now - timedelta(days=15)
        b_t1 = now - timedelta(days=5)
        bridge_rows = [
            _row(bridge_oid_a, "kalshi", 0.25, b_t0, yes_bid=0.24, yes_ask=0.26),
            _row(bridge_oid_a, "kalshi", 0.65, b_t1, yes_bid=0.64, yes_ask=0.66),
            _row(bridge_oid_b, "kalshi", 0.75, b_t0, yes_bid=0.74, yes_ask=0.76),
            _row(bridge_oid_b, "kalshi", 0.35, b_t1, yes_bid=0.34, yes_ask=0.36),
        ]

        # Add realistic background cardinality (25 extra outcomes) so PG's planner
        # tests _STRADDLING_KNOWN_BOOKS_SQL against real outcome selectivity.
        bg_rows: list[dict] = []
        bg_oids = list(range(9818800, 9818825))

        mid_flat = start + timedelta(days=15)
        pre_jump = start + timedelta(hours=2 * 359)

        async with Session() as s:
            await _seed_market_and_rows(
                s,
                market_id=98186,
                source="kalshi",
                mutually_exclusive=True,
                outcome_probs=[0.50, 0.40, 0.10],
                rows=rows,
                now=now,
            )
            for bg_oid in bg_oids:
                for h_step in range(30):
                    bg_rows.append(
                        _row(bg_oid, "kalshi", 0.04, start + timedelta(days=h_step))
                    )
            await _seed_market_and_rows(
                s,
                market_id=98188,
                source="kalshi",
                mutually_exclusive=False,
                outcome_probs=[0.04] * len(bg_oids),
                rows=bg_rows,
                now=now,
            )
            await _seed_market_and_rows(
                s,
                market_id=bridge_mkt_id,
                source="kalshi",
                mutually_exclusive=True,
                outcome_probs=[0.65, 0.35],
                rows=bridge_rows,
                now=now,
            )
            await s.execute(
                text(
                    "UPDATE futures_odds_snapshots SET valid_until = :vu "
                    "WHERE outcome_id IN (:a, :b) AND captured_at = :t0"
                ),
                {"vu": b_t1, "a": bridge_oid_a, "b": bridge_oid_b, "t0": b_t0},
            )
            with patch.object(
                finished_event_history, "invalidate_finished_event_history", AsyncMock()
            ):
                # Collapse only through day 30 so dense days stay uncollapsed (>360 instants).
                await retention._collapse_partition_sql(
                    s, retention._TABLE_CONFIG["futures"], oid_a, dense_start - timedelta(minutes=1)
                )
                await s.commit()

        async with Session() as s:
            await s.execute(text("ANALYZE futures_odds_snapshots"))
            cutoff = now - timedelta(hours=2160)
            upper_bound = now

            tf_plan = "\n".join(
                r[0]
                for r in (
                    await s.execute(
                        text(f"EXPLAIN {so_hist._TARGET_FOLDED_WINDOW_SQL.text}"),
                        {"target_oid": oid_a, "cutoff": cutoff, "upper_bound": upper_bound},
                    )
                ).all()
            )
            assert "Seq Scan" not in tf_plan, tf_plan
            assert "ix_futures_odds_snapshots_captured_at" not in tf_plan, tf_plan
            assert (
                "idx_fos_outcome_captured" in tf_plan
                or "ix_futures_odds_snapshots_outcome_id" in tf_plan
            ), tf_plan

            await s.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_fos_outcome_bookmaker "
                    "ON futures_odds_snapshots (outcome_id, bookmaker)"
                )
            )
            await s.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_futures_odds_snapshots_outcome_bookmaker_captured "
                    "ON futures_odds_snapshots (outcome_id, bookmaker, captured_at DESC)"
                )
            )
            await s.execute(text("ANALYZE futures_odds_snapshots"))

            straddle_plan = "\n".join(
                r[0]
                for r in (
                    await s.execute(
                        text(f"EXPLAIN {ffs._STRADDLING_FOLDED_LOOSE_SCAN_SQL.text}"),
                        {"oids": [oid_a, oid_b], "cutoff": dense_start},
                    )
                ).all()
            )
            assert "Seq Scan on futures_odds_snapshots" not in straddle_plan, straddle_plan
            assert "ix_futures_odds_snapshots_captured_at" not in straddle_plan, straddle_plan
            assert (
                "ix_fos_outcome_bookmaker" in straddle_plan
                or "ix_futures_odds_snapshots_outcome_bookmaker_captured" in straddle_plan
            ), straddle_plan
            assert (
                "ix_futures_odds_snapshots_outcome_bookmaker_captured" in straddle_plan
                or "idx_fos_outcome_captured" in straddle_plan
            ), straddle_plan

            dense_single = await _run_history(s, 98186, hours=2160, outcome_id=oid_a)
            pts = next(o["history"] for o in dense_single["outcomes"] if o["outcome_id"] == oid_a)
            assert not dense_single.get("sparse")
            assert len(pts) > 50
            assert _linear_eval_iso(pts, mid_flat) == pytest.approx(0.30, abs=0.005)
            assert _linear_eval_iso(pts, pre_jump) == pytest.approx(0.30, abs=0.005)
            assert _linear_eval_iso(pts, dense_start) == pytest.approx(0.50, abs=0.005)

            bridge_single = await _run_history(s, bridge_mkt_id, hours=2160, outcome_id=bridge_oid_a)
            bridge_pts = next(
                o["history"] for o in bridge_single["outcomes"] if o["outcome_id"] == bridge_oid_a
            )
            assert len(bridge_pts) == 2
            assert _linear_eval_iso(bridge_pts, b_t0) == pytest.approx(0.25, abs=0.005)
            assert _linear_eval_iso(bridge_pts, b_t1) == pytest.approx(0.65, abs=0.005)


async def test_pg_straddling_two_sources_quiet_keeper_14185():
    """#14202 Change 1 (real PG): straddling fetch + 7d chart include every quiet source."""
    from app.utils import folded_futures_snapshots as ffs

    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        cutoff_7d = now - timedelta(hours=168)
        old_start = now - timedelta(days=40)
        valid_end = now - timedelta(hours=1)
        mid_7d = now - timedelta(days=3)

        async with Session() as s:
            await s.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_fos_outcome_bookmaker "
                    "ON futures_odds_snapshots (outcome_id, bookmaker)"
                )
            )
            await s.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_futures_odds_snapshots_outcome_bookmaker_captured "
                    "ON futures_odds_snapshots (outcome_id, bookmaker, captured_at DESC)"
                )
            )

            # Case A: Source 1 moves every 2h for 10 days; Source 2 has ONE 40d->1h kept row (zero in-window rows).
            mkt_a = 98189
            s1_start = now - timedelta(days=10)
            rows_a: list[dict] = []
            for step in range(120):
                ts = s1_start + timedelta(hours=2 * step)
                if ts > valid_end:
                    break
                rows_a.append(_row(mkt_a * 100 + 0, "kalshi", 0.40, ts, yes_bid=0.39, yes_ask=0.41))
                rows_a.append(_row(mkt_a * 100 + 1, "kalshi", 0.60, ts, yes_bid=0.59, yes_ask=0.61))
            oids_a = await _seed_market_and_rows(
                s,
                market_id=mkt_a,
                source="kalshi",
                mutually_exclusive=True,
                outcome_probs=[0.50, 0.50],
                rows=rows_a,
                now=now,
            )

            # Case B: Two sources, NEITHER moved for 40 days (one 40d->1h kept row each, zero in-window rows).
            mkt_b = 98190
            oids_b = await _seed_market_and_rows(
                s,
                market_id=mkt_b,
                source="kalshi",
                mutually_exclusive=True,
                outcome_probs=[0.50, 0.50],
                rows=[],
                now=now,
            )

            # Control: One source, one 40d->1h kept row.
            mkt_c = 98191
            oids_c = await _seed_market_and_rows(
                s,
                market_id=mkt_c,
                source="kalshi",
                mutually_exclusive=True,
                outcome_probs=[0.45, 0.55],
                rows=[],
                now=now,
            )

            keeper_rows = [
                # Case A Source 2 (polymarket)
                {
                    "outcome_id": oids_a[0],
                    "bookmaker": "polymarket",
                    "probability": 0.60,
                    "yes_bid": 0.59,
                    "yes_ask": 0.61,
                    "last_price": 0.60,
                    "captured_at": old_start,
                    "valid_until": valid_end,
                    "reading_count": 500,
                },
                {
                    "outcome_id": oids_a[1],
                    "bookmaker": "polymarket",
                    "probability": 0.40,
                    "yes_bid": 0.39,
                    "yes_ask": 0.41,
                    "last_price": 0.40,
                    "captured_at": old_start,
                    "valid_until": valid_end,
                    "reading_count": 500,
                },
                # Case B both quiet keepers
                {
                    "outcome_id": oids_b[0],
                    "bookmaker": "kalshi",
                    "probability": 0.30,
                    "yes_bid": 0.29,
                    "yes_ask": 0.31,
                    "last_price": 0.30,
                    "captured_at": old_start,
                    "valid_until": valid_end,
                    "reading_count": 500,
                },
                {
                    "outcome_id": oids_b[1],
                    "bookmaker": "kalshi",
                    "probability": 0.70,
                    "yes_bid": 0.69,
                    "yes_ask": 0.71,
                    "last_price": 0.70,
                    "captured_at": old_start,
                    "valid_until": valid_end,
                    "reading_count": 500,
                },
                {
                    "outcome_id": oids_b[0],
                    "bookmaker": "polymarket",
                    "probability": 0.70,
                    "yes_bid": 0.69,
                    "yes_ask": 0.71,
                    "last_price": 0.70,
                    "captured_at": old_start,
                    "valid_until": valid_end,
                    "reading_count": 500,
                },
                {
                    "outcome_id": oids_b[1],
                    "bookmaker": "polymarket",
                    "probability": 0.30,
                    "yes_bid": 0.29,
                    "yes_ask": 0.31,
                    "last_price": 0.30,
                    "captured_at": old_start,
                    "valid_until": valid_end,
                    "reading_count": 500,
                },
                # Control single quiet keeper
                {
                    "outcome_id": oids_c[0],
                    "bookmaker": "kalshi",
                    "probability": 0.45,
                    "yes_bid": 0.44,
                    "yes_ask": 0.46,
                    "last_price": 0.45,
                    "captured_at": old_start,
                    "valid_until": valid_end,
                    "reading_count": 500,
                },
                {
                    "outcome_id": oids_c[1],
                    "bookmaker": "kalshi",
                    "probability": 0.55,
                    "yes_bid": 0.54,
                    "yes_ask": 0.56,
                    "last_price": 0.55,
                    "captured_at": old_start,
                    "valid_until": valid_end,
                    "reading_count": 500,
                },
            ]
            await s.execute(
                text(
                    """
                    INSERT INTO futures_odds_snapshots
                        (outcome_id, bookmaker, probability, yes_bid, yes_ask, last_price,
                         captured_at, valid_until, reading_count)
                    VALUES
                        (:outcome_id, :bookmaker, :probability, :yes_bid, :yes_ask, :last_price,
                         :captured_at, :valid_until, :reading_count)
                    """
                ),
                keeper_rows,
            )
            await s.commit()

        async with Session() as s:
            # Verify straddling fetch includes every source on each market.
            strad_a = await ffs.fetch_straddling_folded_rows(s, oids_a, cutoff_7d)
            assert {(r.outcome_id, r.bookmaker) for r in strad_a} == {
                (oids_a[0], "polymarket"),
                (oids_a[1], "polymarket"),
            }
            strad_b = await ffs.fetch_straddling_folded_rows(s, oids_b, cutoff_7d)
            assert {(r.outcome_id, r.bookmaker) for r in strad_b} == {
                (oids_b[0], "kalshi"),
                (oids_b[0], "polymarket"),
                (oids_b[1], "kalshi"),
                (oids_b[1], "polymarket"),
            }
            strad_c = await ffs.fetch_straddling_folded_rows(s, oids_c, cutoff_7d)
            assert {(r.outcome_id, r.bookmaker) for r in strad_c} == {
                (oids_c[0], "kalshi"),
                (oids_c[1], "kalshi"),
            }

            # Case A routes: Source 2 (polymarket 0.60, 40d->1h, count=500) is present across
            # the whole 7d window alongside Source 1 (kalshi 0.40 every 2h, 85 pts):
            # at cutoff_7d both land together (blended ~0.50), and intermediate instants
            # include Source 2's 0.60 points as well as Source 1's 0.40 points.
            for label, pts in (
                (
                    "case_a_multi",
                    next(
                        o["history"]
                        for o in (await _run_history(s, mkt_a, hours=168, outcome_id=None))["outcomes"]
                        if o["outcome_id"] == oids_a[0]
                    ),
                ),
                (
                    "case_a_single",
                    next(
                        o["history"]
                        for o in (await _run_history(s, mkt_a, hours=168, outcome_id=oids_a[0]))["outcomes"]
                        if o["outcome_id"] == oids_a[0]
                    ),
                ),
                (
                    "case_a_timeline",
                    _timeline_series_for(await _run_timeline(s, mkt_a, hours=168), oids_a[0]),
                ),
            ):
                probs = [float(p["probability"]) for p in pts]
                assert len(pts) >= 85, f"{label}: got {len(pts)}"
                assert datetime.fromisoformat(pts[0]["timestamp"]) <= cutoff_7d + timedelta(hours=2), label
                assert any(p >= 0.49 for p in probs), f"{label}: missing Source 2 contribution: {probs[:5]}"
                assert datetime.fromisoformat(pts[-1]["timestamp"]) >= valid_end - timedelta(hours=1), label
                if label != "case_a_timeline":
                    assert sum(1 for p in probs if abs(p - 0.60) < 0.01) >= 70, label
                    assert sum(1 for p in probs if abs(p - 0.40) < 0.01) >= 70, label
                    assert len(pts) > 150, label

            # Case B routes: blended ~0.50 (Source 1 0.30 + Source 2 0.70), NOT 0.30 or 0.70.
            for label, pts in (
                (
                    "case_b_multi",
                    next(
                        o["history"]
                        for o in (await _run_history(s, mkt_b, hours=168, outcome_id=None))["outcomes"]
                        if o["outcome_id"] == oids_b[0]
                    ),
                ),
                (
                    "case_b_single",
                    next(
                        o["history"]
                        for o in (await _run_history(s, mkt_b, hours=168, outcome_id=oids_b[0]))["outcomes"]
                        if o["outcome_id"] == oids_b[0]
                    ),
                ),
                (
                    "case_b_timeline",
                    _timeline_series_for(await _run_timeline(s, mkt_b, hours=168), oids_b[0]),
                ),
            ):
                assert len(pts) > 10, f"{label}: expected expanded points"
                assert _linear_eval_iso(pts, mid_7d) == pytest.approx(0.50, abs=0.03), label

            # Control routes: flat 0.45 across 7d through now - 1h.
            for label, pts in (
                (
                    "ctrl_multi",
                    next(
                        o["history"]
                        for o in (await _run_history(s, mkt_c, hours=168, outcome_id=None))["outcomes"]
                        if o["outcome_id"] == oids_c[0]
                    ),
                ),
                (
                    "ctrl_single",
                    next(
                        o["history"]
                        for o in (await _run_history(s, mkt_c, hours=168, outcome_id=oids_c[0]))["outcomes"]
                        if o["outcome_id"] == oids_c[0]
                    ),
                ),
                (
                    "ctrl_timeline",
                    _timeline_series_for(await _run_timeline(s, mkt_c, hours=168), oids_c[0]),
                ),
            ):
                assert len(pts) > 10, f"{label}: expected expanded points"
                assert _linear_eval_iso(pts, mid_7d) == pytest.approx(0.45, abs=0.01), label

            # Single-outcome window > 168h exercises fetch_single_outcome_window_snapshots.
            so_a_pts = next(
                o["history"]
                for o in (await _run_history(s, mkt_a, hours=336, outcome_id=oids_a[0]))["outcomes"]
                if o["outcome_id"] == oids_a[0]
            )
            so_a_probs = [float(p["probability"]) for p in so_a_pts]
            assert sum(1 for p in so_a_probs if abs(p - 0.60) < 0.01) >= 70
            assert sum(1 for p in so_a_probs if abs(p - 0.40) < 0.01) >= 70

            so_b_pts = next(
                o["history"]
                for o in (await _run_history(s, mkt_b, hours=336, outcome_id=oids_b[0]))["outcomes"]
                if o["outcome_id"] == oids_b[0]
            )
            assert len(so_b_pts) > 10
            assert _linear_eval_iso(so_b_pts, mid_7d) == pytest.approx(0.50, abs=0.03)

            so_c_pts = next(
                o["history"]
                for o in (await _run_history(s, mkt_c, hours=336, outcome_id=oids_c[0]))["outcomes"]
                if o["outcome_id"] == oids_c[0]
            )
            assert len(so_c_pts) > 10
            assert _linear_eval_iso(so_c_pts, mid_7d) == pytest.approx(0.45, abs=0.01)


async def test_pg_straddling_loose_scan_bounded_plan_14185():
    """#14202 Change 2 (real PG): straddling query never scans absent/in-window-only sources."""
    from app.utils import folded_futures_snapshots as ffs

    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        cutoff = now - timedelta(days=7)

        async with Session() as s:
            await s.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_fos_outcome_bookmaker "
                    "ON futures_odds_snapshots (outcome_id, bookmaker)"
                )
            )
            await s.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_futures_odds_snapshots_outcome_bookmaker_captured "
                    "ON futures_odds_snapshots (outcome_id, bookmaker, captured_at DESC)"
                )
            )

            oids_main = [9819200 + i for i in range(5)]
            oid_other = 9819205
            rows: list[dict] = []
            pre_start = cutoff - timedelta(days=90)
            for oid in oids_main:
                for step in range(2000):
                    ts = pre_start + timedelta(minutes=step)
                    rows.append(_row(oid, "source_a", 0.40, ts))
                # Source c appears ONLY inside the window (>= cutoff), mimicking worst-case skew.
                rows.append(_row(oid, "source_c", 0.35, cutoff + timedelta(hours=1)))
            # Absent source_b lives only on outcome 6, never on oids_main.
            rows.append(_row(oid_other, "source_b", 0.25, cutoff - timedelta(days=5)))

            await _seed_market_and_rows(
                s,
                market_id=98192,
                source="kalshi",
                mutually_exclusive=False,
                outcome_probs=[0.40] * 6,
                rows=rows,
                now=now,
            )

        async with Session() as s:
            await s.execute(text("ANALYZE futures_odds_snapshots"))
            plan_json = (
                await s.execute(
                    text(
                        "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "
                        f"{ffs._STRADDLING_FOLDED_LOOSE_SCAN_SQL.text}"
                    ),
                    {"oids": oids_main, "cutoff": cutoff},
                )
            ).scalar_one()
            root = plan_json[0]["Plan"]
            nodes = list(_walk_plan_nodes(root))
            index_names = {n.get("Index Name") for n in nodes if n.get("Index Name")}
            assert "ix_fos_outcome_bookmaker" in index_names, index_names
            assert (
                "ix_futures_odds_snapshots_outcome_bookmaker_captured" in index_names
            ), index_names
            assert "idx_fos_outcome_captured" not in index_names, index_names
            for n in nodes:
                assert n.get("Node Type") != "Seq Scan", n
                if n.get("Relation Name") == "futures_odds_snapshots":
                    assert n.get("Rows Removed by Filter", 0) == 0, n
            total_buffers = root.get("Shared Hit Blocks", 0) + root.get("Shared Read Blocks", 0)
            assert total_buffers < 500, f"unexpected buffers={total_buffers}"


async def test_pg_folded_upper_bound_clamp_and_rc2_gap_14185():
    """#14202 Change 3 (real PG): route clamps at now and keeps rc=2 30-day gap un-inflated."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        past_future_vu = now + timedelta(days=3)

        # Part A: valid_until past now on sparse & dense markets must not emit points > now + 10s.
        mkt_clamp_sparse = 98193
        mkt_clamp_dense = 98196
        dense_rows: list[dict] = []
        dense_start = now - timedelta(days=60)
        for step in range(400):
            ts = dense_start + timedelta(hours=3 * step)
            if ts > now - timedelta(days=5):
                break
            pa = 0.45 + (step % 4) * 0.01
            dense_rows.append(_row(mkt_clamp_dense * 100 + 0, "kalshi", pa, ts, yes_bid=pa - 0.01, yes_ask=pa + 0.01))
            dense_rows.append(_row(mkt_clamp_dense * 100 + 1, "kalshi", 1.0 - pa, ts, yes_bid=0.99 - pa, yes_ask=1.01 - pa))

        # Part B: reading_count=2 spanning 30 days (sparse & dense single-outcome markets).
        gap_start = now - timedelta(days=35)
        gap_end = now - timedelta(days=5)
        mkt_gap_sparse = 98194
        gap_sparse_rows = [
            _row(mkt_gap_sparse * 100 + 0, "kalshi", 0.55, now - timedelta(days=2), yes_bid=0.54, yes_ask=0.56),
            _row(mkt_gap_sparse * 100 + 1, "kalshi", 0.45, now - timedelta(days=2), yes_bid=0.44, yes_ask=0.46),
        ]
        mkt_gap_dense = 98195
        gap_dense_rows: list[dict] = []
        for step in range(420):
            ts = now - timedelta(days=75) + timedelta(hours=2 * step)
            pa = 0.30 + (step % 3) * 0.01
            gap_dense_rows.append(_row(mkt_gap_dense * 100 + 0, "kalshi", pa, ts, yes_bid=pa - 0.01, yes_ask=pa + 0.01))
            gap_dense_rows.append(_row(mkt_gap_dense * 100 + 1, "kalshi", 1.0 - pa, ts, yes_bid=0.99 - pa, yes_ask=1.01 - pa))

        async with Session() as s:
            await s.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_fos_outcome_bookmaker "
                    "ON futures_odds_snapshots (outcome_id, bookmaker)"
                )
            )
            await s.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_futures_odds_snapshots_outcome_bookmaker_captured "
                    "ON futures_odds_snapshots (outcome_id, bookmaker, captured_at DESC)"
                )
            )
            oids_cs = await _seed_market_and_rows(
                s, market_id=mkt_clamp_sparse, source="kalshi", mutually_exclusive=True,
                outcome_probs=[0.60, 0.40], rows=[], now=now,
            )
            oids_cd = await _seed_market_and_rows(
                s, market_id=mkt_clamp_dense, source="kalshi", mutually_exclusive=True,
                outcome_probs=[0.60, 0.40], rows=dense_rows, now=now,
            )
            oids_gs = await _seed_market_and_rows(
                s, market_id=mkt_gap_sparse, source="kalshi", mutually_exclusive=True,
                outcome_probs=[0.55, 0.45], rows=gap_sparse_rows, now=now,
            )
            oids_gd = await _seed_market_and_rows(
                s, market_id=mkt_gap_dense, source="kalshi", mutually_exclusive=True,
                outcome_probs=[0.55, 0.45], rows=gap_dense_rows, now=now,
            )

            extra_keepers = [
                # Part A keepers extending 3d into the future
                {
                    "outcome_id": oids_cs[0], "bookmaker": "kalshi", "probability": 0.60,
                    "yes_bid": 0.59, "yes_ask": 0.61, "last_price": 0.60,
                    "captured_at": now - timedelta(days=5), "valid_until": past_future_vu, "reading_count": 120,
                },
                {
                    "outcome_id": oids_cs[1], "bookmaker": "kalshi", "probability": 0.40,
                    "yes_bid": 0.39, "yes_ask": 0.41, "last_price": 0.40,
                    "captured_at": now - timedelta(days=5), "valid_until": past_future_vu, "reading_count": 120,
                },
                {
                    "outcome_id": oids_cd[0], "bookmaker": "kalshi", "probability": 0.60,
                    "yes_bid": 0.59, "yes_ask": 0.61, "last_price": 0.60,
                    "captured_at": now - timedelta(days=4), "valid_until": past_future_vu, "reading_count": 120,
                },
                {
                    "outcome_id": oids_cd[1], "bookmaker": "kalshi", "probability": 0.40,
                    "yes_bid": 0.39, "yes_ask": 0.41, "last_price": 0.40,
                    "captured_at": now - timedelta(days=4), "valid_until": past_future_vu, "reading_count": 120,
                },
                # Part B rc=2 30-day gap keepers
                {
                    "outcome_id": oids_gs[0], "bookmaker": "kalshi", "probability": 0.35,
                    "yes_bid": 0.34, "yes_ask": 0.36, "last_price": 0.35,
                    "captured_at": gap_start, "valid_until": gap_end, "reading_count": 2,
                },
                {
                    "outcome_id": oids_gs[1], "bookmaker": "kalshi", "probability": 0.65,
                    "yes_bid": 0.64, "yes_ask": 0.66, "last_price": 0.65,
                    "captured_at": gap_start, "valid_until": gap_end, "reading_count": 2,
                },
                {
                    "outcome_id": oids_gd[0], "bookmaker": "kalshi", "probability": 0.35,
                    "yes_bid": 0.34, "yes_ask": 0.36, "last_price": 0.35,
                    "captured_at": gap_start, "valid_until": gap_end, "reading_count": 2,
                },
                {
                    "outcome_id": oids_gd[1], "bookmaker": "kalshi", "probability": 0.65,
                    "yes_bid": 0.64, "yes_ask": 0.66, "last_price": 0.65,
                    "captured_at": gap_start, "valid_until": gap_end, "reading_count": 2,
                },
            ]
            await s.execute(
                text(
                    """
                    INSERT INTO futures_odds_snapshots
                        (outcome_id, bookmaker, probability, yes_bid, yes_ask, last_price,
                         captured_at, valid_until, reading_count)
                    VALUES
                        (:outcome_id, :bookmaker, :probability, :yes_bid, :yes_ask, :last_price,
                         :captured_at, :valid_until, :reading_count)
                    """
                ),
                extra_keepers,
            )
            await s.commit()

        async with Session() as s:
            ceiling = datetime.now(UTC) + timedelta(seconds=10)
            for label, mkt_id, oid in (
                ("clamp_multi", mkt_clamp_sparse, oids_cs[0]),
                ("clamp_sparse_single", mkt_clamp_sparse, oids_cs[0]),
                ("clamp_dense_single", mkt_clamp_dense, oids_cd[0]),
            ):
                arg_oid = None if label == "clamp_multi" else oid
                payload = await _run_history(s, mkt_id, hours=720, outcome_id=arg_oid)
                pts = next(o["history"] for o in payload["outcomes"] if o["outcome_id"] == oid)
                assert pts
                assert all(datetime.fromisoformat(p["timestamp"]) <= ceiling for p in pts), label

            tl_payload = await _run_timeline(s, mkt_clamp_sparse, hours=720)
            tl_pts = _timeline_series_for(tl_payload, oids_cs[0])
            assert tl_pts
            assert all(datetime.fromisoformat(p["timestamp"]) <= ceiling for p in tl_pts)

            hole_lo = now - timedelta(days=34)
            hole_hi = now - timedelta(days=6)
            for label, mkt_id, oid, arg_oid, exp_sparse in (
                ("gap_multi", mkt_gap_sparse, oids_gs[0], None, True),
                ("gap_sparse_single", mkt_gap_sparse, oids_gs[0], oids_gs[0], True),
                ("gap_dense_single", mkt_gap_dense, oids_gd[0], oids_gd[0], False),
            ):
                payload = await _run_history(s, mkt_id, hours=4320, outcome_id=arg_oid)
                if not exp_sparse:
                    assert not payload.get("sparse"), label
                pts = next(o["history"] for o in payload["outcomes"] if o["outcome_id"] == oid)
                ts_list = [datetime.fromisoformat(p["timestamp"]) for p in pts]
                assert gap_start in ts_list, label
                assert gap_end in ts_list, label
                assert not any(hole_lo < ts < hole_hi for ts in ts_list), (
                    f"{label}: rc=2 row inflated points into 30d hole: "
                    f"{[t.isoformat() for t in ts_list if hole_lo < t < hole_hi]}"
                )


async def test_14043_scaled_board_omits_over_160_and_keeps_real_bucket_high_real_pg():
    """#14043 on real PG: same-bucket high survives omission; incomplete >160% column stays drawn."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)
        start, _ = _aligned_dense_start(now)
        rows: list[dict] = []
        a_id, b_id, c_id = 9801100, 9801101, 9801102

        # Bucket 0 ([+0h, +2h)): only outcomes a and b exist yet (c starts at +4h, so
        # seen_outcomes = 2 < 3). t_incomplete_over sums to 1.67 > 1.60, so SQL must NOT
        # mask it out as a complete >160% instant; both arms draw it raw at 0.85.
        t_incomplete_over = start + timedelta(minutes=40)
        b0_specs = [
            (0, 0.30, 0.30),
            (20, 0.20, 0.20),
            (40, 0.85, 0.82),  # t_incomplete_over: field_sum=1.67, seen_outcomes=2 < 3
            (60, 0.50, 0.50),
            (80, 0.30, 0.30),
        ]
        for mins, pa, pb in b0_specs:
            ts = start + timedelta(minutes=mins)
            rows.append(_row(a_id, "kalshi", pa, ts, yes_bid=pa, yes_ask=pa))
            rows.append(_row(b_id, "kalshi", pb, ts, yes_bid=pb, yes_ask=pb))

        # Bucket 6 ([+12h, +14h)): all 3 outcomes exist in one 7200s bucket.
        # t_over (sum=1.80 > 1.60, raw=0.55) sits inside the SAME 2h bucket as t_real_hi
        # (sum=1.00, 0.42), so omitting the SQL WHEN branch picks t_over and loses t_real_hi.
        t_over = start + timedelta(hours=12, minutes=40)
        t_real_hi = start + timedelta(hours=13)
        b6_specs = [
            (0, 0.30, 0.35, 0.35),
            (20, 0.15, 0.45, 0.40),
            (40, 0.55, 0.65, 0.60),  # t_over: field_sum = 1.80 > 1.60
            (60, 0.42, 0.30, 0.28),  # t_real_hi: valid scaled bucket high = 0.42
            (80, 0.30, 0.35, 0.35),
        ]
        for mins, pa, pb, pc in b6_specs:
            ts = start + timedelta(hours=12, minutes=mins)
            rows.append(_row(a_id, "kalshi", pa, ts, yes_bid=pa, yes_ask=pa))
            rows.append(_row(b_id, "kalshi", pb, ts, yes_bid=pb, yes_ask=pb))
            rows.append(_row(c_id, "kalshi", pc, ts, yes_bid=pc, yes_ask=pc))

        for step in range(420):
            if step in (0, 1, 12, 13):
                continue
            ts = start + timedelta(hours=step)
            if step < 4:
                rows.append(_row(a_id, "kalshi", 0.30, ts, yes_bid=0.30, yes_ask=0.30))
                rows.append(_row(b_id, "kalshi", 0.30, ts, yes_bid=0.30, yes_ask=0.30))
                continue
            if step == 20:
                # Global valid peak (0.90 > 0.85 and 0.42) so neither test instant leaks via global max.
                pa, pb, pc = 0.90, 0.05, 0.05
            else:
                pa, pb, pc = 0.30, 0.35, 0.35
            rows.append(_row(a_id, "kalshi", pa, ts, yes_bid=pa, yes_ask=pa))
            rows.append(_row(b_id, "kalshi", pb, ts, yes_bid=pb, yes_ask=pb))
            rows.append(_row(c_id, "kalshi", pc, ts, yes_bid=pc, yes_ask=pc))

        async with Session() as s:
            await _seed_market_and_rows(
                s,
                market_id=98011,
                source="kalshi",
                mutually_exclusive=True,
                outcome_probs=[0.30, 0.35, 0.35],
                rows=rows,
                now=now,
            )
        async with Session() as s:
            full_s = _series_map(await _run_history(s, 98011, hours=720, outcome_id=None), a_id)
            single_s = _series_map(await _run_history(s, 98011, hours=720, outcome_id=a_id), a_id)
            assert t_over.isoformat() not in full_s
            assert t_over.isoformat() not in single_s
            assert t_real_hi.isoformat() in full_s
            assert t_real_hi.isoformat() in single_s
            assert single_s[t_real_hi.isoformat()] == pytest.approx(0.42, abs=1e-9)
            assert t_incomplete_over.isoformat() in full_s
            assert t_incomplete_over.isoformat() in single_s
            assert single_s[t_incomplete_over.isoformat()] == pytest.approx(0.85, abs=1e-9)


async def test_chart_timeout_cancels_statement_on_real_postgres_14002(monkeypatch):
    """#14002 Order #1: real PostgreSQL cancels the timed-out chart query and cleans the session."""
    from fastapi import HTTPException
    from app.utils import futures_chart_budget as chart_budget

    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)
        rows = [
            _row(9900100, "kalshi", 0.55, now - timedelta(hours=2), yes_bid=0.54, yes_ask=0.56),
            _row(9900101, "kalshi", 0.45, now - timedelta(hours=2), yes_bid=0.44, yes_ask=0.46),
        ]
        async with Session() as s:
            oids = await _seed_market_and_rows(
                s,
                market_id=99001,
                source="kalshi",
                mutually_exclusive=True,
                outcome_probs=[0.55, 0.45],
                rows=rows,
                now=now,
            )
            default_timeout = (await s.execute(text("SHOW statement_timeout"))).scalar_one()

        monkeypatch.setattr(chart_budget, "FUTURES_CHART_TIMEOUT_MS", 150)

        for requested_outcome, hours in ((oids[0], 4320), (None, 720)):
            async with Session() as s:
                orig_execute = s.execute

                async def _slow_snapshot_execute(stmt, *args, _orig=orig_execute, **kwargs):
                    if "futures_odds_snapshots" in str(stmt):
                        return await _orig(text("SELECT pg_sleep(5) /* chart_timeout_14002_probe */"))
                    return await _orig(stmt, *args, **kwargs)

                monkeypatch.setattr(s, "execute", _slow_snapshot_execute)
                t0 = perf_counter()
                with pytest.raises(HTTPException) as exc_info:
                    await _run_history(s, 99001, hours=hours, outcome_id=requested_outcome)
                elapsed_s = perf_counter() - t0
                assert exc_info.value.status_code == 504
                assert elapsed_s < 2.5

                monkeypatch.undo()
                # Re-pin budget for second iteration if needed, after verifying session state.
                monkeypatch.setattr(chart_budget, "FUTURES_CHART_TIMEOUT_MS", 150)
                active_probes = (
                    await s.execute(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE state = 'active' AND query LIKE '%chart_timeout_14002_probe%' "
                            "AND pid <> pg_backend_pid()"
                        )
                    )
                ).scalar_one()
                assert active_probes == 0
                current_timeout = (await s.execute(text("SHOW statement_timeout"))).scalar_one()
                assert current_timeout == default_timeout

        monkeypatch.setattr(chart_budget, "FUTURES_CHART_TIMEOUT_MS", 5_000)
        async with Session() as s:
            ok_payload = await _run_history(s, 99001, hours=720, outcome_id=None)
            assert ok_payload["market_id"] == 99001
            assert len(ok_payload["outcomes"]) == 2


# ── #14466: the newest reading of a market is looked up, not searched for ──────────────

_PRODUCTION_SNAPSHOT_INDEXES = (
    "CREATE INDEX ix_fos_outcome_bookmaker ON futures_odds_snapshots (outcome_id, bookmaker)",
    "CREATE INDEX ix_futures_odds_snapshots_outcome_bookmaker_captured "
    "ON futures_odds_snapshots (outcome_id, bookmaker, captured_at)",
)

_INSERT_ROWS = text(
    "INSERT INTO futures_odds_snapshots (outcome_id, bookmaker, probability, captured_at, "
    "reading_count, valid_until) VALUES (:outcome_id, :bookmaker, :probability, :captured_at, "
    ":reading_count, :valid_until)"
)


def _reading(oid: int, book: str, at: datetime, price: float, readings: int = 1, until=None) -> dict:
    return {
        "outcome_id": oid, "bookmaker": book, "probability": price,
        "captured_at": at, "reading_count": readings, "valid_until": until,
    }


class _AnyDatetime(type):
    def __instancecheck__(cls, value):
        return isinstance(value, datetime)


def _code_reads(now: datetime):
    """The lookup's own clock stands at ``now``, the instant the rows were made for.

    With the real clock, how many spans a backfill hides hung on the minute of the run.
    """

    class _Clock(datetime, metaclass=_AnyDatetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    return patch.object(single_outcome_history, "datetime", _Clock)


def _at(minute: int) -> datetime:
    return datetime(2025, 3, 12, 12, minute, 7, tzinfo=UTC)


async def _seed_market(
    s: AsyncSession, *, market_id: int, answers: int, now: datetime | None = None
) -> list[int]:
    now = now or datetime.now(UTC)
    s.add(
        FuturesMarket(
            id=market_id, source="kalshi", external_id=f"streams-{market_id}",
            name="Teams to reach the last 32", category="basketball", status="open",
            mutually_exclusive=False,
        )
    )
    await s.flush()
    ids = [market_id * 100 + i for i in range(answers)]
    for i, oid in enumerate(ids):
        s.add(
            FuturesOutcome(
                id=oid, market_id=market_id, external_id=f"T{oid}", name=f"Harbor {i}",
                current_probability=0.4, last_updated=now,
            )
        )
    await s.flush()
    return ids


def _late_candles(rng: random.Random, keeper: dict) -> list[dict]:
    """What a backfill leaves inside a span that was folded before it ran.

    Hourly candles, and on the next night's fold runs of equal ones become rows with a
    span of their own, so neither the newest row nor the newest folded row is the last word.
    """
    start = keeper["captured_at"].replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    hours = int((keeper["valid_until"] - start).total_seconds() // 3600)
    rows, h = [], 0
    while h <= hours:
        run = rng.choice([0, 0, 1, 5])
        end = min(h + run, hours)
        at, until = start + timedelta(hours=h), start + timedelta(hours=end)
        rows.append(
            _reading(
                keeper["outcome_id"], keeper["bookmaker"], at, round(rng.uniform(0.02, 0.98), 4),
                end - h + 1, until if end > h else None,
            )
        )
        h = end + rng.randint(1, 6)
    return rows


async def _seed_streams(
    s: AsyncSession, *, market_id: int, answers: int, seed: int, now: datetime, quiet: bool = False
) -> list[int]:
    """Made-up price streams as the writers leave them.

    A folded row spans a run of equal readings and never ends within the last day. Every
    fifth answer has one stream, and a backfill has put candles inside its last folded span;
    the same happened to about every sixth stream of the others.
    ``quiet``: nobody has seen any answer of the market for two days or more.
    """
    rng = random.Random(seed)
    ids = await _seed_market(s, market_id=market_id, answers=answers, now=now)
    rows = []
    for i, oid in enumerate(ids):
        if i % 11 == 10:
            continue  # an answer nobody has priced yet
        filled = i % 5 == 2
        books = ["book_a", "book_b", "kalshi", "polymarket"]
        for book in rng.sample(books, 1 if filled else rng.randint(1, 3)):
            at = now - timedelta(days=200, minutes=rng.randint(0, 5000))
            ages = [2900, 5000, 60000] if quiet else [1, 30, 600, 60000]
            last = now - timedelta(minutes=rng.choice(ages))
            stream = []
            while at < last:
                readings = rng.choice([1, 1, 2, 40])
                until = min(at + timedelta(minutes=rng.randint(5, 4000)), last)
                if readings == 1 or until > now - timedelta(days=1):
                    readings, until = 1, None
                price = round(rng.uniform(0.02, 0.98), 4)
                stream.append(_reading(oid, book, at, price, readings, until))
                at = (until or at) + timedelta(minutes=rng.randint(1, 900))
            if filled or rng.random() < 0.17:
                spans = [k for k, r in enumerate(stream) if r["reading_count"] > 1]
                stream = stream[: spans[-1] + 1]
                stream += _late_candles(rng, stream[-1])
            rows += stream
    await s.execute(_INSERT_ROWS, rows)
    await s.commit()
    return ids


async def _newest(s: AsyncSession, ids: list[int], cutoff: datetime, upper_bound: datetime):
    """(what the chart now gets, what reading every row gives)"""
    params = {"all_outcome_ids": ids, "cutoff": cutoff, "upper_bound": upper_bound}
    got = await _newest_reading(s, None, **params)
    want = await s.execute(
        _MAX_FIELD_TS_SQL, {"all_oids": ids, "cutoff": cutoff, "upper_bound": upper_bound}
    )
    return got, want.scalar_one_or_none()


@pytest.mark.parametrize("quiet, minute", [(False, 0), (False, 31), (False, 59), (True, 31)])
async def test_the_newest_reading_is_the_same_as_the_full_scan_finds_real_pg(quiet, minute):
    now = _at(minute)
    async with _isolated_pg_schema() as Session:
        async with Session() as s:
            checked = hidden = 0
            for seed in range(1, 7):
                ids = await _seed_streams(
                    s, market_id=94000 + seed, answers=25, seed=seed, now=now, quiet=quiet
                )
                for asked in (ids, *([oid] for oid in ids), ids[3:9]):
                    for days, end in ((180, now), (180, now - timedelta(days=9)), (7, now), (1, now)):
                        cutoff = now - timedelta(days=days)
                        with _code_reads(now):
                            got, want = await _newest(s, asked, cutoff, end)
                        assert got == want, (seed, asked, days)
                        newest_row = await s.execute(
                            _NEWEST_ROWS_TS_SQL,
                            {"all_oids": asked, "cutoff": cutoff, "upper_bound": end},
                        )
                        hidden += newest_row.scalar_one_or_none() != want
                        checked += want is not None
            # The comparison saw real readings, and spans that the newest row alone would miss.
            assert checked > 300 and hidden > 20


@pytest.mark.parametrize("one_can_win", [False, True])
@pytest.mark.parametrize("hours", [720, 4320])
async def test_a_candle_filled_into_a_confirmed_span_does_not_shorten_the_chart_real_pg(
    hours, one_can_win
):
    """A quiet market: one row confirmed for nine days, then a backfill puts a candle inside it."""
    async with _isolated_pg_schema() as Session:
        async with Session() as s:
            now = datetime.now(UTC)
            target, quiet = await _seed_market(s, market_id=97001, answers=2)
            confirmed = (now - timedelta(days=3)).replace(minute=38, second=12)
            await s.execute(
                _INSERT_ROWS,
                [
                    _reading(target, "kalshi", now - timedelta(days=20), 0.31),
                    _reading(target, "kalshi", now - timedelta(days=8), 0.33),
                    _reading(quiet, "kalshi", now - timedelta(days=12), 0.62, 212, confirmed),
                ],
            )
            candles = [
                {
                    "outcome_id": quiet, "bookmaker": "kalshi", "probability": 0.61,
                    "captured_at": confirmed.replace(minute=0, second=0, microsecond=0),
                }
            ]
            admitted = await filter_new_snapshot_rows(s, candles)
            assert admitted == candles  # nothing at that exact time, so the backfill keeps it
            await s.execute(
                _INSERT_ROWS,
                [_reading(quiet, "kalshi", c["captured_at"], c["probability"]) for c in admitted],
            )
            await s.commit()

            got, want = await _newest(s, [target, quiet], now - timedelta(hours=hours), now)
            assert got == want == confirmed

            _rows, times = await fetch_single_outcome_window_snapshots(
                s, target_outcome_id=target, all_outcome_ids=[target, quiet], hours=hours,
                mutually_exclusive=one_can_win, cutoff=now - timedelta(hours=hours),
            )
            assert max(times) == confirmed


async def test_the_newest_reading_costs_a_few_rows_per_price_stream_real_pg():
    async with _isolated_pg_schema() as Session:
        async with Session() as s:
            for statement in _PRODUCTION_SNAPSHOT_INDEXES:
                await s.execute(text(statement))
            now = _at(31)
            ids = await _seed_streams(s, market_id=95001, answers=60, seed=14466, now=now)
            await s.execute(text("ANALYZE futures_odds_snapshots"))
            streams, held = (
                await s.execute(
                    text(
                        "SELECT count(DISTINCT (outcome_id, bookmaker)), count(*) "
                        "FROM futures_odds_snapshots"
                    )
                )
            ).one()
            asked = []
            execute = s.execute

            async def _noted(statement, params=None):
                asked.append((statement, params))
                return await execute(statement, params)

            with patch.object(s, "execute", _noted), _code_reads(now):
                got = await _newest_reading(
                    s, None, all_outcome_ids=ids, cutoff=now - timedelta(days=180), upper_bound=now
                )
            assert got is not None
            # Seen in the last day, so the question to every row is never asked.
            assert [statement for statement, _ in asked] == [_NEWEST_ROWS_TS_SQL]

            rows_read = {}
            for name, statement in (("scan", _MAX_FIELD_TS_SQL), ("lookup", _NEWEST_ROWS_TS_SQL)):
                plan = (
                    await s.execute(
                        text(f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.text}"), asked[0][1]
                    )
                ).scalar_one()[0]["Plan"]
                rows_read[name] = sum(
                    n.get("Actual Rows", 0) * n.get("Actual Loops", 1)
                    for n in _walk_plan_nodes(plan)
                    if n.get("Relation Name") == "futures_odds_snapshots"
                )
            print(f"[14466-pg] streams={streams} rows held={held} rows read={rows_read}")
            assert held > 100 * streams
            assert rows_read["scan"] > 80 * streams
            assert rows_read["lookup"] <= 4 * streams


@pytest.mark.parametrize("quiet", [False, True])
@pytest.mark.parametrize("hours", [720, 4320])
async def test_one_answers_chart_has_the_same_readings_either_way_real_pg(hours, quiet):
    """A market whose answers do not exclude each other: what its one-answer chart is drawn from."""

    async def _every_row(db, deadline, *, all_outcome_ids, cutoff, upper_bound):
        params = {"all_oids": all_outcome_ids, "cutoff": cutoff, "upper_bound": upper_bound}
        return (await db.execute(_MAX_FIELD_TS_SQL, params)).scalar_one_or_none()

    async with _isolated_pg_schema() as Session:
        async with Session() as s:
            now = _at(31)
            ids = await _seed_streams(s, market_id=96001, answers=12, seed=7, now=now, quiet=quiet)
            asked = {
                "all_outcome_ids": ids, "hours": hours, "mutually_exclusive": False,
                "cutoff": now - timedelta(hours=hours),
            }
            drawn = 0
            for oid in ids:
                with _code_reads(now):
                    with patch.object(single_outcome_history, "_newest_reading", _every_row):
                        want = await fetch_single_outcome_window_snapshots(
                            s, target_outcome_id=oid, **asked
                        )
                    got = await fetch_single_outcome_window_snapshots(
                        s, target_outcome_id=oid, **asked
                    )
                assert got == want
                drawn += bool(got[0])
            assert drawn >= 8
