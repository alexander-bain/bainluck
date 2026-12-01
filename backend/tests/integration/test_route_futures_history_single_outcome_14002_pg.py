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
from app.utils.futures_single_outcome_history import (
    _SINGLE_OUTCOME_DENSE_SINGLE_PASS_SQL,
    fetch_single_outcome_window_snapshots,
)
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
                    assert elapsed_ms < 1000.0, (
                        f"Dense single-outcome read regressed to quadratic plan: {elapsed_ms:.1f}ms"
                    )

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
            assert explain_rows[0][0][0].get("Execution Time", 0.0) < 500.0, explain_rows[0][0][0]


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
            assert single_ms < 2000.0


async def test_rival_move_cap_flip_and_denominator_shift_extrema_real_pg():
    """Fable's own_rival scenario + converse denominator-drop extrema must appear on one contender."""
    async with _isolated_pg_schema() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(minutes=15)

        async with Session() as s:
            market = FuturesMarket(
                id=93001,
                source="kalshi",
                external_id="rival-move-14002",
                name="Rival Move Normalization Contract",
                category="politics",
                status="open",
                mutually_exclusive=True,
                volume=750000,
            )
            s.add(market)
            await s.flush()

            # Raw field sums to 1.38: leader 0.385 (0.279 normalized), rival 0.185, rest 0.81 across 4 siblings.
            init_probs = [0.385, 0.185, 0.25, 0.20, 0.18, 0.18]
            outcomes = []
            for idx, p in enumerate(init_probs):
                o = FuturesOutcome(
                    id=93100 + idx,
                    market_id=market.id,
                    external_id=f"kalshi-rival-{idx}",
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

            # Window A (day 20): rival jumps 0.185 -> 0.60 for 2h (field_sum = 1.795 > 1.60 -> raw 0.385).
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
                # Write rival at baseline boundaries and during both 2h rival moves (write-dedup style).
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

            # Trailing sibling-only move after target's final snapshot -> keeps latest field instant.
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
            full_payload = await _run_history(s, 93001, hours=720, outcome_id=None)
            full_series = _series_map(full_payload, leader_id)
            assert len(full_series) >= 2860

            t0 = perf_counter()
            single_payload = await _run_history(s, 93001, hours=720, outcome_id=leader_id)
            elapsed_ms = (perf_counter() - t0) * 1000.0
            single_series = _series_map(single_payload, leader_id)
            print(
                f"[14002-pg own_rival] hours=720 full_pts={len(full_series)} "
                f"single_pts={len(single_series)} elapsed_ms={elapsed_ms:.1f}"
            )

            assert 0 < len(single_series) < len(full_series)
            for ts_iso, single_p in single_series.items():
                assert single_p == pytest.approx(full_series[ts_iso], abs=1e-9)

            full_max = max(full_series.values())
            full_min = min(full_series.values())
            assert full_max == pytest.approx(0.385, abs=1e-5)
            assert full_min == pytest.approx(0.385 / 1.38, abs=1e-4)
            assert max(single_series.values()) == pytest.approx(full_max, abs=1e-9)
            assert min(single_series.values()) == pytest.approx(full_min, abs=1e-9)
            # Trailing sibling instant and converse continuous shift peak must be retained.
            assert trailing_ts.isoformat() in full_series
            assert trailing_ts.isoformat() in single_series
            assert max(single_series.keys()) == trailing_ts.isoformat()
            assert single_series[trailing_ts.isoformat()] == pytest.approx(
                full_series[trailing_ts.isoformat()], abs=1e-9
            )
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
            assert single_ms < 1000.0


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
