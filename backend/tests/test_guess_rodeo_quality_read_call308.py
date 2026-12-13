"""Tests for Call 308 Part 3 & Call 309 weekly machine share on GET /api/guess/admin/quality."""

from __future__ import annotations

from datetime import date

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import GuessDailyEdition, GuessGroupEntry, GuessRodeoCard
from app.services.database import get_db
from app.utils.guess_quality import build_rodeo_bank_quality_summary


def test_build_rodeo_bank_quality_summary_splits_sources_retired_ids_and_weekly_share():
    cards = [
        {"id": 10, "topic": "Sports", "tags": '{"source": "daily_stock"}', "active": True},
        {
            "id": 21,
            "topic": "Weather",
            "tags": {"source": "machine", "archetype": "temp_threshold"},
            "active": True,
        },
        {
            "id": 22,
            "topic": "Stars & Shows",
            "tags": {"archetype": "award_winner"},
            "active": False,
        },
        {
            "id": 23,
            "topic": "Sports",
            "tags": {"source": "machine", "archetype": "player_milestone"},
            "active": True,
        },
    ]
    ratings = [
        {
            "day_pt": "2025-01-09",
            "card_id": "srv-10",
            "card_up": 1,
            "card_down": 3,
            "down_unknown_subject": 2,
            "down_too_hard": 1,
            "down_too_obvious": 0,
            "down_confusing": 0,
            "down_not_interesting": 0,
        },
        {
            "day_pt": date(2025, 1, 10),
            "card_id": "srv-21",
            "card_up": 9,
            "card_down": 1,
            "down_unknown_subject": 0,
            "down_too_hard": 0,
            "down_too_obvious": 0,
            "down_confusing": 1,
            "down_not_interesting": 0,
        },
        {
            "day_pt": date(2025, 1, 11),
            "card_id": "srv-22",
            "card_up": 1,
            "card_down": 4,
            "down_unknown_subject": 2,
            "down_too_hard": 0,
            "down_too_obvious": 0,
            "down_confusing": 1,
            "down_not_interesting": 1,
        },
        {
            "day_pt": date(2025, 1, 13),
            "card_id": "srv-23",
            "card_up": 5,
            "card_down": 0,
            "down_unknown_subject": 0,
            "down_too_hard": 0,
            "down_too_obvious": 0,
            "down_confusing": 0,
            "down_not_interesting": 0,
        },
    ]

    summary = build_rodeo_bank_quality_summary(cards, ratings)

    assert summary["active_total"] == 3
    assert summary["active_by_source"] == {"daily_stock": 1, "machine": 2}
    assert summary["active_by_topic"] == {"Sports": 2, "Weather": 1}

    assert summary["ratings_by_source"]["daily_stock"]["card_up"] == 1
    assert summary["ratings_by_source"]["daily_stock"]["card_down"] == 3
    assert summary["ratings_by_source"]["daily_stock"]["down_unknown_subject"] == 2
    assert summary["ratings_by_source"]["machine"]["card_up"] == 15
    assert summary["ratings_by_source"]["machine"]["card_down"] == 5
    assert summary["ratings_by_source"]["machine"]["down_unknown_subject"] == 2
    assert summary["ratings_by_source"]["machine"]["down_not_interesting"] == 1

    # Daily stock card srv-10 is never retired by thumbs-down; only machine card srv-22 is.
    assert summary["retired_cards_count"] == 1
    assert summary["retired_card_ids"] == ["srv-22"]
    assert summary["retired_cards"] == [
        {
            "card_id": "srv-22",
            "source": "machine",
            "topic": "Stars & Shows",
            "active": False,
            "card_up": 1,
            "card_down": 4,
        }
    ]

    assert summary["machine_all_time"] == {
        "card_up": 15,
        "card_down": 5,
        "ratings": 20,
        "thumbs_up_share": 0.75,
    }
    assert summary["machine_weekly_thumbs_up"] == [
        {
            "week_start": "2025-01-13",
            "card_up": 5,
            "card_down": 0,
            "ratings": 5,
            "thumbs_up_share": 1.0,
            "meets_90pct_bar": True,
        },
        {
            "week_start": "2025-01-06",
            "card_up": 10,
            "card_down": 5,
            "ratings": 15,
            "thumbs_up_share": round(10 / 15, 4),
            "meets_90pct_bar": False,
        },
    ]


@pytest.mark.asyncio
async def test_admin_quality_endpoint_exposes_rodeo_bank_without_card_wording(monkeypatch):
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", "r" * 40)
    monkeypatch.setenv("ADMIN_TOKEN", "a" * 40)

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    GuessDailyEdition.__table__.create(engine)
    GuessGroupEntry.__table__.create(engine)
    GuessRodeoCard.__table__.create(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE guess_card_ratings (
                    day_pt TEXT NOT NULL,
                    card_id TEXT NOT NULL,
                    card_up INTEGER NOT NULL DEFAULT 0,
                    card_down INTEGER NOT NULL DEFAULT 0,
                    roast_no INTEGER NOT NULL DEFAULT 0,
                    roast_okay INTEGER NOT NULL DEFAULT 0,
                    roast_good INTEGER NOT NULL DEFAULT 0,
                    roast_funny INTEGER NOT NULL DEFAULT 0,
                    roast_too_good INTEGER NOT NULL DEFAULT 0,
                    down_unknown_subject INTEGER NOT NULL DEFAULT 0,
                    down_too_hard INTEGER NOT NULL DEFAULT 0,
                    down_too_obvious INTEGER NOT NULL DEFAULT 0,
                    down_confusing INTEGER NOT NULL DEFAULT 0,
                    down_not_interesting INTEGER NOT NULL DEFAULT 0
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY,
                    email TEXT,
                    access_level TEXT
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE guess_card_user_ratings (
                    day_pt TEXT NOT NULL,
                    user_id INTEGER
                )
                """
            )
        )
    maker = sessionmaker(bind=engine, expire_on_commit=False)

    class _SyncDbWrapper:
        def __init__(self, session):
            self._session = session

        async def scalars(self, statement):
            return self._session.scalars(statement)

        async def scalar(self, statement):
            return self._session.scalar(statement)

        async def execute(self, statement, params=None):
            return self._session.execute(statement, params or {})

        async def rollback(self):
            self._session.rollback()

    db = maker()
    db.add_all(
        [
            GuessRodeoCard(
                id=101,
                card_kind="single_outcome",
                market_id=9001,
                outcome_id=90011,
                card_key="single:9001:90011",
                prompt="Unique secret card text one",
                sub="Context one",
                topic="Sports",
                tags={"source": "daily_stock"},
                active=True,
            ),
            GuessRodeoCard(
                id=102,
                card_kind="single_outcome",
                market_id=9002,
                outcome_id=90021,
                card_key="single:9002:90021",
                prompt="Unique secret card text two",
                sub="Context two",
                topic="Weather",
                tags={"source": "machine", "archetype": "city_high"},
                active=False,
            ),
        ]
    )
    db.execute(
        text(
            """
            INSERT INTO guess_card_ratings
                (day_pt, card_id, card_up, card_down, down_unknown_subject)
            VALUES
                ('2025-01-11', 'srv-101', 4, 1, 1),
                ('2025-01-11', 'srv-102', 1, 3, 2)
            """
        )
    )
    db.commit()

    async def _override_db():
        yield _SyncDbWrapper(db)

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            res = await client.get(
                "/api/guess/admin/quality?days=7&end_day=2025-01-12",
                headers={"Authorization": f"Bearer {'r' * 40}"},
            )
    finally:
        app.dependency_overrides.pop(get_db, None)
        db.close()
        engine.dispose()

    assert res.status_code == 200
    body = res.json()
    assert body["rodeo_available"] is True
    assert body["rodeo_error"] is None
    rb = body["rodeo_bank"]
    assert rb["active_by_source"] == {"daily_stock": 1}
    assert rb["retired_card_ids"] == ["srv-102"]
    assert rb["ratings_by_source"]["machine"]["card_down"] == 3
    assert rb["ratings_by_source"]["machine"]["down_unknown_subject"] == 2
    serialized = str(rb)
    assert "Unique secret card text" not in serialized
    assert "Context" not in serialized


@pytest.mark.asyncio
async def test_admin_quality_endpoint_flags_rodeo_table_missing_and_query_error(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "a" * 40)

    class _FallbackDb:
        def __init__(self, exc: Exception):
            self._exc = exc
            self._calls = 0

        async def scalars(self, _stmt):
            class _Empty:
                def all(self):
                    return []

            return _Empty()

        async def execute(self, stmt, _params=None):
            self._calls += 1
            if "guess_rodeo_cards" in str(stmt):
                raise self._exc

            class _EmptyMappings:
                def mappings(self):
                    return []

            return _EmptyMappings()

        async def rollback(self):
            return None

    async def _override_missing():
        yield _FallbackDb(
            ProgrammingError("SELECT ...", {}, Exception('relation "guess_rodeo_cards" does not exist'))
        )

    app.dependency_overrides[get_db] = _override_missing
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            res_missing = await client.get(
                "/api/guess/admin/quality?days=7&end_day=2025-01-12",
                headers={"Authorization": f"Bearer {'a' * 40}"},
            )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert res_missing.status_code == 200
    assert res_missing.json()["rodeo_available"] is False
    assert res_missing.json()["rodeo_error"] == "table_missing"

    async def _override_timeout():
        yield _FallbackDb(
            OperationalError("SELECT ...", {}, Exception("statement timeout"))
        )

    app.dependency_overrides[get_db] = _override_timeout
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            res_err = await client.get(
                "/api/guess/admin/quality?days=7&end_day=2025-01-12",
                headers={"Authorization": f"Bearer {'a' * 40}"},
            )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert res_err.status_code == 200
    assert res_err.json()["rodeo_available"] is False
    assert res_err.json()["rodeo_error"] == "query_failed"
