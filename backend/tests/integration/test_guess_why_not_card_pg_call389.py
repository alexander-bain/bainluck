"""Real-Postgres parity test for Call 389 (#15676): why-not-card vs Daily/Rodeo writers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.models import (
    Event,
    FuturesMarket,
    FuturesOutcome,
    GuessCardRating,
    GuessDailyEdition,
    GuessRodeoCard,
    RankingGrade,
    Sport,
)
from app.services.database import Base
from app.utils.guess_daily import today_pt
from app.utils.guess_daily_writer import load_candidate_markets_for_writer
from app.utils.guess_rodeo_bank import scan_rodeo_open_markets
from app.utils.guess_why_not_card import diagnose_market_why_not_card

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL") or ""

pytestmark = pytest.mark.skipif(
    not DB_URL,
    reason="SEARCH_TEST_DATABASE_URL required for real-Postgres Call 389 parity test",
)


def _async_pg_url(raw_url: str) -> str:
    if raw_url.startswith("postgres://"):
        return raw_url.replace("postgres://", "postgresql+asyncpg://", 1)
    if raw_url.startswith("postgresql://"):
        return raw_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return raw_url


@pytest.mark.asyncio
async def test_call389_matches_daily_and_rodeo_writers_on_real_postgres(monkeypatch) -> None:
    """60 made-up open markets over 3 kinds: check and writers agree on every market."""
    import app.utils.guess_daily as guess_daily_mod
    import app.utils.guess_why_not_card as why_mod

    engine = create_async_engine(_async_pg_url(DB_URL), echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(
                sync_conn,
                tables=[
                    Sport.__table__,
                    Event.__table__,
                    FuturesMarket.__table__,
                    FuturesOutcome.__table__,
                    GuessDailyEdition.__table__,
                    GuessRodeoCard.__table__,
                    RankingGrade.__table__,
                    GuessCardRating.__table__,
                ],
                checkfirst=True,
            )
        )
    maker = async_sessionmaker(engine, expire_on_commit=False)

    now = datetime(2025, 6, 10, 18, 0, tzinfo=timezone.utc)
    target_day = today_pt(now) + timedelta(days=1)

    outcomes_by_mid: dict[int, list[dict]] = {}
    markets_by_mid: dict[int, dict] = {}

    async def _fake_load_site_details(_db, mids, **_kw):
        return {
            int(mid): {
                "id": int(mid),
                "source": "kalshi",
                "status": "open",
                "name": markets_by_mid[int(mid)]["name"],
                "resolution_date": markets_by_mid[int(mid)]["resolution_date"],
                "outcomes": outcomes_by_mid[int(mid)],
            }
            for mid in mids
            if int(mid) in markets_by_mid
        }

    async def _no_withheld(*_a, **_kw):
        return {}

    monkeypatch.setattr(guess_daily_mod, "load_site_market_details", _fake_load_site_details)
    monkeypatch.setattr(why_mod, "withheld_price_outcome_ids_for_markets", _no_withheld)

    kinds = [
        ("sports", "basketball", "futures"),
        ("entertainment", "entertainment", "futures"),
        ("tech", "science", "futures"),
    ]
    created_market_ids: list[int] = []

    try:
        async with maker() as db:
            for k_idx, (cat, llm_cat, mtype) in enumerate(kinds):
                for j in range(20):
                    idx = k_idx * 20 + j
                    if j in (14, 15):
                        vol = None
                    elif j in (3, 4):
                        vol = 5000.0
                    else:
                        vol = float(10000 - j * 250 - k_idx * 10)

                    res_dt = now + timedelta(hours=2) if j == 1 else now + timedelta(days=30)
                    out_updated = now - timedelta(hours=72) if j == 2 else now - timedelta(hours=1)
                    m_name = f"Will Harbor Squad {idx} win the 2026 event?"

                    m = FuturesMarket(
                        source="kalshi",
                        external_id=f"CALL389-PG-{idx}",
                        name=m_name,
                        category=cat,
                        llm_sport_category=llm_cat,
                        market_type=mtype,
                        status="open",
                        volume_24h=vol,
                        market_tier=1 if j % 2 == 0 else 2,
                        resolution_date=res_dt,
                        market_metadata={
                            "discover_llm": {
                                "schema_version": 1,
                                "topic": (
                                    "Sports"
                                    if cat == "sports"
                                    else ("Stars" if cat == "entertainment" else "Space and tech")
                                ),
                                "audience_scope": "broad",
                                "breadth": 5,
                                "junk_flags": [],
                            }
                        },
                    )
                    db.add(m)
                    await db.flush()
                    mid = int(m.id)
                    created_market_ids.append(mid)
                    markets_by_mid[mid] = {
                        "name": m_name,
                        "resolution_date": res_dt.isoformat(),
                    }
                    outcomes_by_mid[mid] = [
                        {
                            "name": "Yes",
                            "probability": 0.45,
                            "last_updated": out_updated.isoformat(),
                        }
                    ]

                    out = FuturesOutcome(
                        market_id=mid,
                        external_id=f"CALL389-PG-OUT-{idx}",
                        name="Yes",
                        current_probability=0.45,
                        last_updated=out_updated,
                    )
                    db.add(out)
            await db.commit()

        per_kind_cut = 6
        daily_pool_cut = 18
        rodeo_scan_cut = 18

        async with maker() as db:
            daily_pool, _ = await load_candidate_markets_for_writer(
                db,
                reference_time=now,
                target_day=target_day,
                limit=daily_pool_cut,
                per_kind_limit=per_kind_cut,
            )
            daily_kept_ids = {int(c["id"]) for c in daily_pool}

            rodeo_scan_markets = await scan_rodeo_open_markets(
                db,
                market_scan_limit=rodeo_scan_cut,
            )
            rodeo_scan_ids = {int(m.id) for m in rodeo_scan_markets}

            for mid in created_market_ids:
                diag = await diagnose_market_why_not_card(
                    db,
                    mid,
                    now_utc=now,
                    daily_per_kind_limit=per_kind_cut,
                    rodeo_scan_limit=rodeo_scan_cut,
                )
                d = diag["daily"]
                if mid in daily_kept_ids:
                    assert d["steps"]["band_and_horizon"]["status"] == "passed", mid
                    assert d["steps"]["volume_rank"]["status"] == "passed", mid
                    assert d["steps"]["parked_or_refused"]["status"] == "not_applicable", mid
                else:
                    assert d["first_drop"] in ("band_and_horizon", "volume_rank"), (mid, d)

                r = diag["rodeo"]
                if mid in rodeo_scan_ids:
                    if r["steps"]["band_and_horizon"]["status"] == "passed":
                        assert r["steps"]["volume_rank"]["status"] == "passed", mid
                else:
                    if r["steps"]["band_and_horizon"]["status"] == "passed":
                        assert r["first_drop"] == "volume_rank", (mid, r)
    finally:
        if created_market_ids:
            async with maker() as db:
                await db.execute(
                    delete(FuturesOutcome).where(FuturesOutcome.market_id.in_(created_market_ids))
                )
                await db.execute(
                    delete(FuturesMarket).where(FuturesMarket.id.in_(created_market_ids))
                )
                await db.commit()
        await engine.dispose()
