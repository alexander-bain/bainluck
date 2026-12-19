"""Tests for #14971 Call 189 owner card ratings, Rodeo deck filter, and Labeling skip."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

import app.utils.owner_card_ratings as ocr
from app.models.models import (
    Base,
    Event,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    GuessDailyEdition,
    GuessRodeoCard,
    Sport,
    Team,
)
from app.utils import game_cards_label_batch as gcl
from app.utils import guess_rodeo_bank as bank_mod
from app.utils.guess_rodeo_bank import load_served_rodeo_cards
from app.utils.owner_card_ratings import (
    OWNER_CARD_RATINGS_PATH,
    is_owner_rated_statement,
    load_owner_card_ratings_map,
    owner_card_rating_for_statement,
    owner_statement_hash,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    def add(self, instance):
        self._session.add(instance)

    def add_all(self, instances):
        self._session.add_all(instances)

    async def commit(self):
        self._session.commit()

    async def execute(self, statement, params=None):
        return self._session.execute(statement, params or {})

    async def scalar(self, statement):
        return self._session.scalar(statement)

    async def scalars(self, statement):
        return self._session.scalars(statement)


def _make_rodeo_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            Sport.__table__,
            Event.__table__,
            Team.__table__,
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
            FuturesOddsSnapshot.__table__,
            GuessDailyEdition.__table__,
            GuessRodeoCard.__table__,
        ],
    )
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    sync_db = maker()
    return engine, _SyncAsyncSession(sync_db), sync_db


def test_committed_owner_card_ratings_file_matches_v1_spec():
    data = json.loads(OWNER_CARD_RATINGS_PATH.read_text(encoding="utf-8"))
    assert data["version"] == "owner-card-ratings/v1"
    rows = data["rows"]
    assert len(rows) == 160
    assert Counter(r["v"] for r in rows) == {"good": 96, "meh": 50, "bad": 14}
    assert sum(1 for r in rows if r["src"] == "rodeo_machine" and r["v"] == "good") == 25
    for r in rows:
        assert set(r.keys()) == {"h", "src", "topic", "v", "why"}
        assert len(r["h"]) == 16

    load_owner_card_ratings_map.cache_clear()
    loaded = load_owner_card_ratings_map()
    assert len(loaded) == len({r["h"] for r in rows}) == 159
    assert loaded["8df2ea4282c0a1c2"] == "meh"


def test_owner_statement_hash_normalization():
    sample = "  Harbor Falcons win the Metro Cup?!  "
    expected = hashlib.sha256(b"harbor falcons win the metro cup").hexdigest()[:16]
    assert owner_statement_hash(sample) == expected
    assert owner_statement_hash("harbor falcons win the metro cup") == expected


@pytest.mark.asyncio
async def test_rodeo_served_deck_follows_call_189_by_statement_hash(monkeypatch):
    monkeypatch.setattr(ocr, "load_owner_card_ratings_map", lambda: {
        owner_statement_hash("Daily stock so-so card rated meh"): "meh",
        owner_statement_hash("Daily stock bad card rated bad"): "bad",
        owner_statement_hash("Daily stock good card rated good"): "good",
        owner_statement_hash("Machine card rated good enters served deck"): "good",
        owner_statement_hash("Machine card rated meh stays excluded"): "meh",
    })
    assert bank_mod.RODEO_MACHINE_CARDS_CLEARED

    now = datetime(2025, 11, 15, 20, 0, tzinfo=timezone.utc)
    engine, db, sync_db = _make_rodeo_session()
    try:
        entries = [
            (1, "Daily stock so-so card rated meh", "daily_stock", True),
            (2, "Daily stock bad card rated bad", "daily_stock", True),
            (3, "Daily stock good card rated good", "daily_stock", True),
            (4, "Daily stock unrated stays dealt", "daily_stock", True),
            (5, "Machine card rated good enters served deck", "machine", True),
            (6, "Machine card unrated enters served deck", "machine", True),
            (7, "Machine card rated meh stays excluded", "machine", True),
        ]
        for idx, prompt, src, active in entries:
            mid = 700 + idx
            oid = mid * 10 + 1
            sync_db.add(
                FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=f"KX-CALL189-{mid}",
                    name=f"Will outcome {idx} occur in Harbor League?",
                    status="open",
                    llm_sport_category="sports",
                    resolution_date=now + timedelta(days=30),
                )
            )
            sync_db.add(
                FuturesOutcome(
                    id=oid,
                    market_id=mid,
                    external_id=f"out-{oid}",
                    name="Yes",
                    current_probability=0.62,
                    last_updated=now - timedelta(minutes=10),
                )
            )
            sync_db.add(
                FuturesOutcome(
                    id=oid + 1,
                    market_id=mid,
                    external_id=f"out-{oid}-no",
                    name="No",
                    current_probability=0.38,
                    last_updated=now - timedelta(minutes=10),
                )
            )
            sync_db.add(
                GuessRodeoCard(
                    id=mid,
                    card_kind="single_outcome",
                    market_id=mid,
                    outcome_id=oid,
                    card_key=f"call189:{mid}",
                    prompt=prompt,
                    sub="Based on open market odds.",
                    topic="Sports",
                    tags={"source": src},
                    active=active,
                )
            )
        sync_db.commit()

        payload = await load_served_rodeo_cards(db, now_utc=now, limit=50)
        served_prompts = {c["prompt"] for c in payload["cards"]}
        assert served_prompts == {
            "Daily stock good card rated good",
            "Daily stock unrated stays dealt",
            "Machine card rated good enters served deck",
            "Machine card unrated enters served deck",
        }

        monkeypatch.setattr(bank_mod, "RODEO_MACHINE_CARDS_CLEARED", False)
        un_cleared_payload = await load_served_rodeo_cards(db, now_utc=now, limit=50)
        assert {c["prompt"] for c in un_cleared_payload["cards"]} == {
            "Daily stock good card rated good",
            "Daily stock unrated stays dealt",
            "Machine card rated good enters served deck",
        }

        # include_all=True keeps inspecting all active rows regardless of verdict.
        all_payload = await load_served_rodeo_cards(
            db, now_utc=now, limit=50, include_all=True
        )
        assert len(all_payload["cards"]) == 7
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_labeling_batch_skips_cards_rated_in_owner_file(monkeypatch):
    rated_daily_prompt = "Metro Harbor wins the fictional November Classic"
    unrated_daily_prompt = "Comet Orbital launches before fictional midnight"
    rated_rodeo_prompt = "Harbor Falcons win the Metro Cup"
    unrated_rodeo_prompt = "Silver Harbor stays atop weekly charts"

    ratings = {
        owner_statement_hash(rated_daily_prompt): "good",
        owner_statement_hash(rated_rodeo_prompt): "meh",
    }
    monkeypatch.setattr(ocr, "load_owner_card_ratings_map", lambda: ratings)
    assert is_owner_rated_statement(rated_daily_prompt)
    assert owner_card_rating_for_statement(rated_rodeo_prompt) == "meh"
    assert not is_owner_rated_statement(unrated_daily_prompt)

    now = datetime(2025, 11, 15, 18, 0, tzinfo=timezone.utc)
    engine, db, sync_db = _make_rodeo_session()
    try:
        sync_db.add(
            GuessDailyEdition(
                day_pt=date(2025, 11, 14),
                edition_code="CAL89",
                frozen_at=datetime(2025, 11, 14, 12, 0, tzinfo=timezone.utc),
                pack_json={
                    "id": "2025-11-14",
                    "cards": [
                        {
                            "id": "w_e1",
                            "kind": "side",
                            "topic": "Sports",
                            "prompt": rated_daily_prompt,
                            "sub": "Already rated by owner.",
                            "answer": 62,
                            "extras": ["Yes 62%", "No 38%"],
                            "context": "Closed at 62 percent.",
                        },
                        {
                            "id": "w_e2",
                            "kind": "side",
                            "topic": "Tech",
                            "prompt": unrated_daily_prompt,
                            "sub": "Needs owner rating.",
                            "answer": 58,
                            "extras": ["Yes 58%", "No 42%"],
                            "context": "Closed at 58 percent.",
                        },
                    ],
                },
                source_snapshot=[],
            )
        )
        sync_db.add(
            FuturesMarket(
                id=950,
                source="kalshi",
                external_id="KX-CALL189-LBL",
                name="Labeling test market",
                status="open",
            )
        )
        sync_db.add_all(
            [
                GuessRodeoCard(
                    id=601,
                    card_kind="single_outcome",
                    market_id=950,
                    card_key="rodeo:601",
                    prompt=rated_rodeo_prompt,
                    sub="Already rated.",
                    topic="Sports",
                    tags={"source": "machine"},
                    active=True,
                ),
                GuessRodeoCard(
                    id=602,
                    card_kind="single_outcome",
                    market_id=950,
                    card_key="rodeo:602",
                    prompt=unrated_rodeo_prompt,
                    sub="Unrated Rodeo card.",
                    topic="Culture",
                    tags={"source": "machine"},
                    active=True,
                ),
            ]
        )
        sync_db.commit()

        spec = await gcl.load_game_cards_triage_spec(
            db, now_utc=now, machine_cards_cleared=False
        )
        keys = [it["item_key"] for it in spec["real_items"]]
        assert keys == ["daily:2025-11-14:w_e2", "rodeo:srv-602"]
    finally:
        engine.dispose()
