"""Guard tests for Call 308 Part 2: retire machine Rodeo cards when player card_down > card_up."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.models.models import (
    Base,
    Event,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    GuessCardRating,
    GuessDailyEdition,
    GuessRodeoCard,
    Sport,
    Team,
)
from app.utils import guess_rodeo_bank as bank_mod


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):
    return "JSON"


_RODEO_TABLES = [
    Sport.__table__,
    Event.__table__,
    Team.__table__,
    FuturesMarket.__table__,
    FuturesOutcome.__table__,
    FuturesOddsSnapshot.__table__,
    GuessDailyEdition.__table__,
    GuessRodeoCard.__table__,
    GuessCardRating.__table__,
]

NOW = datetime(2025, 1, 15, 18, 0, 0, tzinfo=timezone.utc)


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    def add(self, instance):
        self._session.add(instance)

    def in_transaction(self):
        return self._session.in_transaction()

    async def commit(self):
        self._session.commit()

    async def rollback(self):
        self._session.rollback()

    async def execute(self, statement, params=None):
        return self._session.execute(statement, params or {})

    async def scalar(self, statement):
        return self._session.scalar(statement)

    async def scalars(self, statement):
        return self._session.scalars(statement)


def _setup_dbs():
    sync_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(sync_engine, tables=_RODEO_TABLES)
    maker = sessionmaker(bind=sync_engine, expire_on_commit=False)
    sync_db = maker()
    return sync_engine, _SyncAsyncSession(sync_db), sync_db


def _seed_bank(s):
    res_date = NOW + timedelta(days=45)
    s.add(Sport(id=1, key="basketball_nba", name="NBA"))
    cards = [
        (101, 201, "Alpha One wins the championship", {"source": "machine_batch", "emoji": "🏆", "topics": ["Sports"], "proposer_version": bank_mod.PROPOSER_VERSION}),
        (102, 202, "Alpha Two wins the championship", {"source": "machine_batch", "emoji": "🏆", "topics": ["Sports"], "proposer_version": bank_mod.PROPOSER_VERSION}),
        (103, 203, "Alpha Three wins the championship", {"source": "machine_batch", "emoji": "🏆", "topics": ["Sports"], "proposer_version": bank_mod.PROPOSER_VERSION}),
        (104, 204, "Alpha Four wins the championship", {"source": bank_mod.DAILY_STOCK_TAG_SOURCE, "emoji": "🏆"}),
    ]
    for idx, (mid, oid, prompt, tags) in enumerate(cards, start=1):
        s.add(
            FuturesMarket(
                id=mid,
                sport_id=None,
                source="kalshi",
                external_id=f"KX-{mid}",
                name=f"Alpha {idx} Wins Championship",
                status="open",
                market_tier=1,
                llm_sport_category="Sports",
                resolution_date=res_date,
                volume_24h=1000.0,
                mutually_exclusive=True,
                market_metadata={"discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "major", "audience_scope": "broad", "salience_score": 4, "entities": [f"Alpha {idx}"], "junk_flags": []}},
            )
        )
        s.add(
            FuturesOutcome(
                id=oid,
                market_id=mid,
                external_id=f"OUT-{oid}",
                name="Yes",
                current_probability=0.35,
                current_yes_bid=0.34,
                current_yes_ask=0.36,
                last_updated=NOW,
            )
        )
        s.add(
            FuturesOutcome(
                id=oid + 50,
                market_id=mid,
                external_id=f"OUT-{oid}-NO",
                name="No",
                current_probability=0.65,
                current_yes_bid=0.64,
                current_yes_ask=0.66,
                last_updated=NOW,
            )
        )
        s.add(
            GuessRodeoCard(
                id=idx,
                market_id=mid,
                outcome_id=oid,
                prompt=prompt,
                sub="The league championship concludes next month.",
                topic="Sports",
                tags=tags,
                active=True,
                version=1,
                created_at=NOW,
                updated_at=NOW,
            )
        )

    # Card 1: 1 down, 0 up -> out
    s.add(GuessCardRating(day_pt=date(2025, 1, 15), card_id="srv-1", card_up=0, card_down=1))
    # Card 2: 1 down, 3 up -> stays
    s.add(GuessCardRating(day_pt=date(2025, 1, 14), card_id="srv-2", card_up=2, card_down=1))
    s.add(GuessCardRating(day_pt=date(2025, 1, 15), card_id="srv-2", card_up=1, card_down=0))
    # Card 3: 1 down, 1 up (tie) -> stays
    s.add(GuessCardRating(day_pt=date(2025, 1, 15), card_id="srv-3", card_up=1, card_down=1))
    # Card 4: daily_stock with 1 down, 0 up -> stays (machine-card rule only)
    s.add(GuessCardRating(day_pt=date(2025, 1, 15), card_id="srv-4", card_up=0, card_down=1))
    s.commit()


@pytest.mark.asyncio
async def test_machine_card_leaves_when_player_thumbs_down_outnumber_up(monkeypatch):
    sync_engine, db, sync_db = _setup_dbs()
    _seed_bank(sync_db)
    monkeypatch.setattr(bank_mod, "RODEO_MACHINE_CARDS_CLEARED", True)
    monkeypatch.setattr(bank_mod, "owner_card_rating_for_statement", lambda *_a, **_kw: None)
    try:
        with patch(
            "app.utils.guess_rodeo_bank.withheld_price_outcome_ids_for_markets",
            AsyncMock(return_value={101: set(), 102: set(), 103: set(), 104: set()}),
        ):
            served = await bank_mod.load_served_rodeo_cards(db, now_utc=NOW)
            served_ids = {int(c["card_id"]) for c in served["cards"]}
            assert served_ids == {2, 3, 4}

            res = await bank_mod.refresh_guess_rodeo_cards_bank(
                db, now_utc=NOW, client=None, max_per_topic=50, market_scan_limit=10
            )
            assert res["cards_deactivated"] == 1
            assert res["cards_deactivated_by_reason"]["thumbs_down_outnumber_up"] == 1
            assert res["thumbs_down_retired_ids"] == [1]

            rows = (
                await db.scalars(select(GuessRodeoCard).order_by(GuessRodeoCard.id.asc()))
            ).all()
            active_by_id = {int(r.id): bool(r.active) for r in rows}
            assert active_by_id == {1: False, 2: True, 3: True, 4: True}

            # Running a second refresh must keep card 1 inactive and not re-propose it.
            res2 = await bank_mod.refresh_guess_rodeo_cards_bank(
                db, now_utc=NOW, client=None, max_per_topic=50, market_scan_limit=10
            )
            assert res2["cards_reactivated"] == 0
            assert res2["llm_calls"] == 0
            row1 = await db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.id == 1))
            assert row1 is not None and row1.active is False
    finally:
        sync_db.close()
        sync_engine.dispose()


@pytest.mark.asyncio
async def test_missing_ratings_table_programming_error_uses_savepoint_and_returns_empty():
    from contextlib import asynccontextmanager
    from sqlalchemy.exc import ProgrammingError

    entered_savepoint = False

    class _MinimalPgDb:
        @asynccontextmanager
        async def begin_nested(self):
            nonlocal entered_savepoint
            entered_savepoint = True
            yield

        async def scalars(self, _stmt):
            raise ProgrammingError(
                'SELECT guess_card_ratings.card_id',
                {},
                Exception('relation "guess_card_ratings" does not exist'),
            )

    retired = await bank_mod._load_thumbs_down_retired_card_ids(_MinimalPgDb(), [1, 2])
    assert entered_savepoint is True
    assert retired == set()
