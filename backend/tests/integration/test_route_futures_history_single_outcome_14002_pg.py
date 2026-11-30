"""Real-PostgreSQL equivalence, spike-preservation, and cost guard for #14002.

Tests ``get_futures_history`` against an actual PostgreSQL database (no mocks
for the snapshot queries):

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
from datetime import datetime, timedelta, timezone
from time import perf_counter
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.models import Base, FuturesMarket, FuturesOutcome
from app.routes import futures as futures_route
from app.utils.kalshi_archive_reader import ArchiveHistory

DB_URL = (
    os.environ.get("TEST_DATABASE_URL")
    or os.environ.get("SEARCH_TEST_DATABASE_URL")
    or os.environ.get("DELAY_CONTRACT_DATABASE_URL")
)
UTC = timezone.utc

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set TEST_DATABASE_URL / SEARCH_TEST_DATABASE_URL / "
            "DELAY_CONTRACT_DATABASE_URL to run the #14002 real-Postgres contract"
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


def _series_map(payload: dict, outcome_id: int) -> dict[str, float]:
    entry = next(o for o in payload["outcomes"] if o["outcome_id"] == outcome_id)
    return {pt["timestamp"]: pt["probability"] for pt in entry["history"]}


async def test_dense_market_unchanged_and_single_outcome_keeps_extrema_real_pg():
    engine = create_async_engine(DB_URL, future=True)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.drop_all(c, tables=_WANTED_TABLES))
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=_WANTED_TABLES))

        Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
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
            # 2,879 instants (15-min spacing across 30 days) with vig sum = 1.25.
            # Put a 2-hour jump on leader from 0.30 -> 0.55 -> back to 0.30 inside ONE
            # 4-hour bucket (~10 days ago), and write-time dedup sibling updates.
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
                # Leader writes every 15m (subtle 1e-4 oscillation outside spike so
                # write-time dedup still produces dense instants), plus vig 1.25.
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
                # Siblings update at start, whenever spike transitions, and every 6h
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
                    assert len(full_series) >= 2875
                else:
                    assert len(full_series) >= 668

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

                # Every kept instant equals the market's own normalized series at that instant.
                for ts_iso, single_p in single_series.items():
                    assert ts_iso in full_series
                    assert single_p == pytest.approx(full_series[ts_iso], abs=1e-9)

                # Window max and min (including the 2h 0.55 intra-bucket spike!) must be present.
                full_max = max(full_series.values())
                full_min = min(full_series.values())
                assert max(single_series.values()) == pytest.approx(full_max, abs=1e-9)
                assert min(single_series.values()) == pytest.approx(full_min, abs=1e-9)
                if hours >= 720:
                    assert full_max == pytest.approx(0.55, abs=1e-4)
                    assert max(single_series.values()) == pytest.approx(0.55, abs=1e-4)
    finally:
        await engine.dispose()


async def test_large_market_180d_cost_guard_and_sparse_retention_real_pg():
    engine = create_async_engine(DB_URL, future=True)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.drop_all(c, tables=_WANTED_TABLES))
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=_WANTED_TABLES))

        Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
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
            # 1,000 instants across 175 days (50 * 1,000 = 50,000 rows), with a valley + peak
            rows = []
            for step in range(1000):
                ts = start + timedelta(hours=4 * step)
                target_p = 0.25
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
            assert max(single_series.values()) == pytest.approx(0.62, abs=1e-4)
            assert min(single_series.values()) == pytest.approx(0.11, abs=1e-4)
            assert single_ms < 2000.0
    finally:
        await engine.dispose()
