"""#14977 — real async Postgres guard for Rodeo bank refresh and served card load.

SQLite unit tests wrap a synchronous Session (where lazy loads silently succeed)
or pre-populate objects in the session identity map. Production uses an async
PG session where reading ``market.sport`` inside ``_format_market_detail``
raises ``MissingGreenlet`` unless loaded explicitly.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.models import (
    Event,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    GuessDailyEdition,
    GuessRodeoCard,
    Sport,
    Team,
)
from app.services.database import Base
from app.services.llm_request import MemoryBudgetLedger, set_ledger
from app.utils.guess_rodeo_bank import (
    load_served_rodeo_cards,
    refresh_guess_rodeo_cards_bank,
)

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

needs_postgres = pytest.mark.skipif(
    not DB_URL,
    reason="set SEARCH_TEST_DATABASE_URL to run real async Postgres #14977 guard",
)

_SPORT_KEY = "basketball_nba_14977_test"
_MARKET_ID = 997001
_OUTCOME_YES_ID = 9970011
_OUTCOME_NO_ID = 9970012
_EVENT_ID = 997009


@pytest.fixture(autouse=True)
def _budget_ledger():
    ledger = MemoryBudgetLedger()
    set_ledger(ledger)
    yield ledger
    set_ledger(None)


@pytest.fixture
async def pg_engine():
    seen: dict = {}
    pending = [
        Sport.__table__,
        Event.__table__,
        Team.__table__,
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
        FuturesOddsSnapshot.__table__,
        GuessDailyEdition.__table__,
        GuessRodeoCard.__table__,
    ]
    while pending:
        table = pending.pop()
        if table.key in seen:
            continue
        seen[table.key] = table
        pending.extend(fk.column.table for fk in table.foreign_keys)

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync: Base.metadata.create_all(
                sync, tables=list(seen.values()), checkfirst=True
            )
        )
    yield engine
    await engine.dispose()


def _fake_client():
    def _create(**_kwargs):
        payload = {
            "prompt": "San Antonio wins the title",
            "sub": "San Antonio competes for the pro basketball title.",
        }
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(payload))],
            usage=SimpleNamespace(input_tokens=60, output_tokens=20),
        )

    return SimpleNamespace(messages=SimpleNamespace(create=_create))


async def _cleanup(engine) -> None:
    async with engine.begin() as conn:
        await conn.execute(delete(GuessRodeoCard).where(GuessRodeoCard.market_id == _MARKET_ID))
        await conn.execute(delete(FuturesOutcome).where(FuturesOutcome.market_id == _MARKET_ID))
        await conn.execute(delete(FuturesMarket).where(FuturesMarket.id == _MARKET_ID))
        await conn.execute(delete(Event).where(Event.id == _EVENT_ID))
        await conn.execute(delete(Sport).where(Sport.key == _SPORT_KEY))


@needs_postgres
@pytest.mark.asyncio
async def test_refresh_and_load_served_rodeo_cards_with_sport_on_real_async_pg_14977(
    pg_engine,
):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    maker = async_sessionmaker(pg_engine, expire_on_commit=False)
    await _cleanup(pg_engine)
    try:
        async with maker() as seed_db:
            sport = await seed_db.scalar(select(Sport).where(Sport.key == _SPORT_KEY))
            if sport is None:
                sport = Sport(key=_SPORT_KEY, name="Pro Basketball Test", active=True)
                seed_db.add(sport)
                await seed_db.flush()

            seed_db.add(
                Event(
                    id=_EVENT_ID,
                    sport_id=sport.id,
                    home_team_name="San Antonio",
                    away_team_name="Houston",
                    commence_time=now + timedelta(days=7),
                    status="scheduled",
                )
            )
            seed_db.add(
                FuturesMarket(
                    id=_MARKET_ID,
                    sport_id=sport.id,
                    event_id=_EVENT_ID,
                    source="kalshi",
                    external_id=f"ext-{_MARKET_ID}",
                    name="San Antonio wins the title?",
                    category="championship",
                    status="open",
                    mutually_exclusive=True,
                    volume_24h=5000000.0,
                    resolution_date=now + timedelta(days=30),
                    market_metadata={
                        "payout_shape": "binary",
                        "count_basis": "total",
                        "date_basis": "publication",
                        "rules_primary": (
                            "Resolves strictly Yes or No upon settlement if "
                            "San Antonio wins the championship."
                        ),
                        "discover_llm": {
                            "schema_version": 1,
                            "topic": "sports",
                            "subtopic": "basketball",
                            "archetype": "championship",
                            "audience_scope": "broad",
                            "salience_score": 5,
                            "entities": ["San Antonio"],
                            "junk_flags": [],
                        }
                    },
                )
            )
            seed_db.add_all(
                [
                    FuturesOutcome(
                        id=_OUTCOME_YES_ID,
                        market_id=_MARKET_ID,
                        external_id="out-yes",
                        name="Yes",
                        current_probability=0.45,
                        current_yes_bid=0.44,
                        current_yes_ask=0.46,
                        last_updated=now,
                        is_winner=False,
                    ),
                    FuturesOutcome(
                        id=_OUTCOME_NO_ID,
                        market_id=_MARKET_ID,
                        external_id="out-no",
                        name="No",
                        current_probability=0.55,
                        current_yes_bid=0.54,
                        current_yes_ask=0.56,
                        last_updated=now,
                        is_winner=False,
                    ),
                ]
            )
            await seed_db.commit()

        # Fresh session 1 (empty identity map): refresh must complete without MissingGreenlet.
        async with maker() as session1:
            summary = await refresh_guess_rodeo_cards_bank(
                session1,
                now_utc=now,
                client=_fake_client(),
                market_scan_limit=20,
                max_new_cards=5,
            )
        assert summary["terminal"] == "complete"
        assert summary["llm_errors"] == 0
        assert summary["cards_written_new"] >= 1

        # Fresh session 2 (empty identity map): load_served_rodeo_cards must load sport cleanly.
        async with maker() as session2:
            served = await load_served_rodeo_cards(
                session2, now_utc=now, limit=50, include_all=True
            )
        matched = [c for c in served["cards"] if c["market_id"] == _MARKET_ID]
        assert len(matched) == 1
        assert matched[0]["answer"] == 45
    finally:
        await _cleanup(pg_engine)
