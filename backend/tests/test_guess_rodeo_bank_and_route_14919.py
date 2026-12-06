"""Tests for #14919 Stage 2 Rodeo bank refresh task and GET /api/guess/rodeo/cards."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import (
    Base,
    Event,
    FuturesMarket,
    FuturesOutcome,
    GuessRodeoCard,
    Sport,
    Team,
)
from app.services.database import get_db
from app.utils import guess_rodeo_bank as bank_mod
from app.utils.guess_rodeo_bank import (
    RodeoBankUnavailableError,
    load_served_rodeo_cards,
    refresh_guess_rodeo_cards_bank,
)
from app.utils.task_verdict import COMPLETE, verdict_for


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    def add(self, instance):
        self._session.add(instance)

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


def _make_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            Sport.__table__,
            Event.__table__,
            Team.__table__,
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
            GuessRodeoCard.__table__,
        ],
    )
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    sync_db = maker()
    return _SyncAsyncSession(sync_db), sync_db


def _profile(topic: str, *, scope: str = "broad", junk: list[str] | None = None) -> dict:
    return {
        "discover_llm": {
            "schema_version": 1,
            "topic": topic,
            "subtopic": "major",
            "archetype": "race",
            "audience_scope": scope,
            "salience_score": 4,
            "entities": ["specimen"],
            "junk_flags": junk or [],
        }
    }


def _seed_market(
    sync_db,
    *,
    market_id: int,
    name: str,
    probability: float,
    metadata: dict | None,
    status: str = "open",
    sport_cat: str | None = None,
    outcome_name: str = "Yes",
    last_updated: datetime,
    volume: float = 1000.0,
) -> FuturesOutcome:
    market = FuturesMarket(
        id=market_id,
        source="kalshi",
        external_id=f"ext-{market_id}",
        name=name,
        status=status,
        llm_sport_category=sport_cat,
        volume_24h=volume,
        market_metadata=metadata,
    )
    outcome = FuturesOutcome(
        id=market_id * 10 + 1,
        market_id=market_id,
        external_id=f"out-{market_id}",
        name=outcome_name,
        current_probability=probability,
        last_updated=last_updated,
    )
    sync_db.add(market)
    sync_db.add(outcome)
    sync_db.commit()
    return outcome


@pytest.mark.asyncio
async def test_refresh_task_filters_stores_write_once_words_and_deactivates_retired():
    now = datetime(2026, 12, 6, 22, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()

    try:
        # Eligible open markets (1 per topic here)
        _seed_market(
            sync_db,
            market_id=1,
            name="Will Arsenal win the Premier League title?",
            probability=0.42,
            metadata=_profile("sports"),
            last_updated=now - timedelta(hours=1),
            volume=9000,
        )
        _seed_market(
            sync_db,
            market_id=2,
            name="Will Dune win Best Picture?",
            probability=0.31,
            metadata=_profile("entertainment"),
            last_updated=now - timedelta(hours=1),
            volume=8000,
        )
        # Ineligible: out of 5..95 band (4% and 96%), junk flag, niche scope, crypto, venue name
        _seed_market(
            sync_db,
            market_id=3,
            name="Will an underdog shock the league?",
            probability=0.04,
            metadata=_profile("sports"),
            last_updated=now,
        )
        _seed_market(
            sync_db,
            market_id=4,
            name="Will the heavy favorite advance?",
            probability=0.96,
            metadata=_profile("sports"),
            last_updated=now,
        )
        _seed_market(
            sync_db,
            market_id=5,
            name="Will local school board pass measure?",
            probability=0.55,
            metadata=_profile("politics", scope="local"),
            last_updated=now,
        )
        _seed_market(
            sync_db,
            market_id=6,
            name="Will junk ladder hit bucket?",
            probability=0.50,
            metadata=_profile("economics", junk=["ladder"]),
            last_updated=now,
        )
        _seed_market(
            sync_db,
            market_id=7,
            name="Will Bitcoin pass milestone?",
            probability=0.50,
            metadata=_profile("crypto"),
            sport_cat="crypto",
            last_updated=now,
        )
        _seed_market(
            sync_db,
            market_id=8,
            name="Will Kalshi trader win the vote?",
            probability=0.50,
            metadata=_profile("politics"),
            last_updated=now,
        )

        summary = await refresh_guess_rodeo_cards_bank(db, now_utc=now)
        assert summary["terminal"] == "complete"
        assert summary["cards_active"] == 2
        assert summary["cards_upserted"] == 2
        assert summary["by_topic"]["Sports"] == 1
        assert summary["by_topic"]["Screen and music"] == 1

        stored = sync_db.scalars(select(GuessRodeoCard).order_by(GuessRodeoCard.market_id)).all()
        assert [row.market_id for row in stored] == [1, 2]
        assert stored[0].prompt == "Arsenal win the Premier League title"
        assert stored[0].topic == "Sports"
        assert verdict_for("refresh_guess_rodeo_cards", summary).verdict == COMPLETE

        # Mutate stored prompt slightly (write-once wording) and close market 2; prompt on market 1 stays intact and market 2 deactivates.
        stored[0].prompt = "Arsenal wins Premier League crown"
        m2 = sync_db.get(FuturesMarket, 2)
        m2.status = "resolved"
        sync_db.commit()

        summary2 = await refresh_guess_rodeo_cards_bank(db, now_utc=now + timedelta(minutes=5))
        assert summary2["cards_active"] == 1
        assert summary2["cards_deactivated"] == 1
        sync_db.expire_all()
        refreshed_rows = sync_db.scalars(select(GuessRodeoCard).order_by(GuessRodeoCard.market_id)).all()
        assert refreshed_rows[0].active is True
        assert refreshed_rows[0].prompt == "Arsenal wins Premier League crown"
        assert refreshed_rows[1].active is False
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_route_reads_fresh_live_probability_enforces_band_and_503s_when_empty(monkeypatch):
    now = datetime(2026, 12, 6, 22, 0, 0, tzinfo=timezone.utc)

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz is not None else now.replace(tzinfo=None)

    monkeypatch.setattr(bank_mod, "datetime", _FrozenDatetime)
    db, sync_db = _make_session()

    try:
        out1 = _seed_market(
            sync_db,
            market_id=11,
            name="Will NASA launch the Artemis crew mission?",
            probability=0.40,
            metadata=_profile("tech"),
            last_updated=now - timedelta(minutes=10),
            volume=5000,
        )
        out2 = _seed_market(
            sync_db,
            market_id=12,
            name="Will the Fed cut rates next meeting?",
            probability=0.62,
            metadata=_profile("economics"),
            last_updated=now - timedelta(minutes=10),
            volume=4000,
        )
        await refresh_guess_rodeo_cards_bank(db, now_utc=now)

        # Ensure the GET route never invokes the bank builder.
        def _forbid_builder(*_a, **_kw):  # pragma: no cover - assertion guard
            raise AssertionError("GET /api/guess/rodeo/cards must never run builder")

        monkeypatch.setattr(bank_mod, "refresh_guess_rodeo_cards_bank", _forbid_builder)

        # Move out1's live probability AFTER the bank ran; out2 moves outside 5..95 (0.97 -> 97%).
        out1.current_probability = 0.73
        out2.current_probability = 0.97
        sync_db.commit()

        async def _override_get_db():
            yield db

        app.dependency_overrides[get_db] = _override_get_db
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.get("/api/guess/rodeo/cards")
                assert resp.status_code == 200
                assert "max-age=60" in resp.headers.get("cache-control", "")
                body = resp.json()
                assert body["min_percent"] == 5
                assert body["max_percent"] == 95
                assert body["read_at"]
                assert body["count"] == 1
                assert body["cards"][0]["market_id"] == 11
                assert body["cards"][0]["answer"] == 73
                assert body["cards"][0]["topic"] == "Space and tech"

                # Settle the last remaining card -> must return 503 with no-store, NEVER empty 200.
                m1 = sync_db.get(FuturesMarket, 11)
                m1.status = "resolved"
                sync_db.commit()
                resp_empty = await client.get("/api/guess/rodeo/cards")
                assert resp_empty.status_code == 503
                assert resp_empty.headers.get("cache-control") == "no-store"

                # DB operational error must also return 503 with no-store.
                async def _boom(*_a, **_kw):
                    raise OperationalError("SELECT 1", {}, Exception("db down"))

                monkeypatch.setattr("app.routes.guess.load_served_rodeo_cards", _boom)
                resp_err = await client.get("/api/guess/rodeo/cards")
                assert resp_err.status_code == 503
                assert resp_err.headers.get("cache-control") == "no-store"
        finally:
            app.dependency_overrides.pop(get_db, None)

        with pytest.raises(RodeoBankUnavailableError):
            await load_served_rodeo_cards(db, now_utc=now)
    finally:
        sync_db.close()
