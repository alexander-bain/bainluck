"""Tests for hierarchical player skill profile & GET /api/radar/skill (#16674)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles

from app.dependencies.auth import get_current_user
from app.routes.probability_radar import router as radar_router
from app.services import get_db
from app.services import probability_radar_service as service
from app.utils.guess_skill_profile import (
    MAX_OVERALL_MISSES,
    MIN_PICKS,
    SCHEMA_VERSION,
    SUBTOPICS,
    build_skill_profile,
    subtopic_key,
)
from app.utils.probability_radar import TOPIC_LABELS, TOPICS


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type, _compiler, **_kw) -> str:
    """`users` has a JSONB column. Said here so this file also passes when it runs alone."""
    return "JSON"


def _make_app(user_id: int | None = 42) -> TestClient:
    app = FastAPI()
    app.include_router(radar_router)
    if user_id is not None:
        user = SimpleNamespace(
            id=user_id, email="player@example.com", is_admin=False, role="user"
        )
        app.dependency_overrides[get_current_user] = lambda: user

    async def fake_db():
        yield AsyncMock()

    app.dependency_overrides[get_db] = fake_db
    return TestClient(app)


def test_topic_and_subtopic_keys_align_with_probability_radar():
    assert set(TOPIC_LABELS.keys()) == {key for key, _ in TOPICS}
    for sub_key, (_label, broad_key) in SUBTOPICS.items():
        assert broad_key in TOPIC_LABELS, f"{sub_key} maps to unknown broad key {broad_key}"
    assert subtopic_key("Politics") == "politics"
    assert subtopic_key("Geopolitics") == "politics"
    assert subtopic_key("Finance") == "economics"
    assert subtopic_key("Weather") == "weather"
    assert subtopic_key("Movies") == "entertainment"
    assert subtopic_key("Culture") == "culture"
    assert subtopic_key("AI") == "ai"
    assert subtopic_key("Space") == "space"
    assert subtopic_key("NBA") is None
    assert subtopic_key("") is None


def test_empty_history_produces_valid_zero_profile():
    prof = build_skill_profile([])
    assert prof["schema_version"] == SCHEMA_VERSION
    assert prof["min_picks"] == MIN_PICKS
    assert prof["total_picks"] == 0
    assert prof["overall"] == {
        "two": {"picks": 0, "hits": 0},
        "four": {"picks": 0, "hits": 0},
        "slider": {"picks": 0, "within_10": 0, "misses": []},
    }
    assert prof["topics"] == {}
    assert prof["subtopics"] == {}


def test_aggregates_two_four_and_slider_hierarchically_and_caps_misses():
    rows = [
        {"card_kind": "side", "topic": "politics", "is_correct": True},
        {"card_kind": "versus", "topic": "politics", "is_correct": False},
        {"card_kind": "four", "topic": "ai", "is_correct": True},
        {"card_kind": "leader", "topic": "sports", "is_correct": False},
        {"card_kind": "chance", "topic": "weather", "abs_error": 4},
        {"card_kind": "chance", "topic": "weather", "abs_error": 18},
        {"card_kind": "chance", "topic": "sports", "abs_error": 10},
        {"card_kind": "chance", "topic": "sports", "abs_error": None},  # ignored
        {"card_kind": "side", "topic": "sports", "is_correct": None},  # ignored
    ]
    prof = build_skill_profile(rows)
    assert prof["total_picks"] == 7
    assert prof["overall"]["two"] == {"picks": 2, "hits": 1}
    assert prof["overall"]["four"] == {"picks": 2, "hits": 1}
    assert prof["overall"]["slider"] == {"picks": 3, "within_10": 2, "misses": [4, 18, 10]}

    # Broad world aggregates politics + weather
    assert prof["topics"]["world"]["two"] == {"picks": 2, "hits": 1}
    assert prof["topics"]["world"]["slider"] == {"picks": 2, "within_10": 1, "misses": [4, 18]}
    # Fine subtopics stay distinct inside world
    assert prof["subtopics"]["politics"]["two"] == {"picks": 2, "hits": 1}
    assert prof["subtopics"]["politics"]["broad_key"] == "world"
    assert prof["subtopics"]["weather"]["slider"] == {"picks": 2, "within_10": 1, "misses": [4, 18]}
    assert prof["subtopics"]["ai"]["four"] == {"picks": 1, "hits": 1}
    assert prof["subtopics"]["ai"]["broad_key"] == "tech"

    many_sliders = [
        {"card_kind": "chance", "topic": "sports", "abs_error": i}
        for i in range(45)
    ]
    capped = build_skill_profile(many_sliders)
    assert capped["overall"]["slider"]["picks"] == 45
    assert len(capped["overall"]["slider"]["misses"]) == MAX_OVERALL_MISSES
    assert capped["overall"]["slider"]["misses"][0] == 0  # newest kept first


def test_skill_endpoint_requires_auth_and_sets_no_store_and_isolates_user():
    anon_client = _make_app(user_id=None)
    res_anon = anon_client.get("/api/radar/skill")
    assert res_anon.status_code in (401, 403)

    captured_calls: list[tuple[int, object]] = []

    async def fake_read_skill(db, *, user_id: int, exclude_day=None):
        captured_calls.append((user_id, exclude_day))
        return build_skill_profile(
            [{"card_kind": "side", "topic": "sports", "is_correct": True}]
            if user_id == 7 and exclude_day is None
            else []
        )

    with patch.object(service, "read_skill_profile", side_effect=fake_read_skill):
        c7 = _make_app(user_id=7)
        r7 = c7.get("/api/radar/skill")
        assert r7.status_code == 200
        assert r7.headers["cache-control"] == "no-store"
        assert r7.json()["total_picks"] == 1

        r7_excl = c7.get("/api/radar/skill?exclude_day=2025-11-15")
        assert r7_excl.status_code == 200
        assert r7_excl.headers["cache-control"] == "no-store"
        assert r7_excl.json()["total_picks"] == 0

        c8 = _make_app(user_id=8)
        r8 = c8.get("/api/radar/skill")
        assert r8.status_code == 200
        assert r8.json()["total_picks"] == 0

    from datetime import date
    assert captured_calls == [(7, None), (7, date(2025, 11, 15)), (8, None)]


def test_skill_endpoint_returns_503_on_unavailable():
    async def boom(db, *, user_id: int, exclude_day=None):
        raise service.RadarUnavailable("db down")

    with patch.object(service, "read_skill_profile", side_effect=boom):
        client = _make_app(user_id=9)
        r = client.get("/api/radar/skill")
        assert r.status_code == 503
        assert r.headers["cache-control"] == "no-store"


async def test_load_answers_exclude_day_cuts_off_edition_and_all_later_games():
    """Verify real SQLite execution of the exclude_day (answered_at, id) cutoff (#16694)."""
    from datetime import date, datetime, timezone
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.models.models import GuessUserAnswer, GuessUserGame, User
    from app.services.probability_radar_service import load_answers

    engine = create_engine("sqlite:///:memory:")
    User.__table__.create(engine)
    GuessUserGame.__table__.create(engine)
    GuessUserAnswer.__table__.create(engine)
    Session = sessionmaker(engine)

    class _AsyncSessionShim:
        def __init__(self, sync_sess):
            self._s = sync_sess

        async def execute(self, stmt):
            return self._s.execute(stmt)

    with Session() as sync_session:
        sync_session.add(User(id=1, email="p@example.com", firebase_uid="u1"))
        sync_session.add_all([
            GuessUserGame(
                id=1, user_id=1, game_kind="showdown", day_pt=date(2025, 11, 14),
                cards_count=1, score=10,
            ),
            GuessUserGame(
                id=2, user_id=1, game_kind="daily", day_pt=date(2025, 11, 15),
                cards_count=1, score=10,
            ),
            GuessUserGame(
                id=3, user_id=1, game_kind="showdown", day_pt=date(2025, 11, 15),
                cards_count=1, score=10,
            ),
            GuessUserGame(
                id=4, user_id=1, game_kind="showdown", day_pt=date(2025, 11, 15),
                cards_count=1, score=10,
            ),
        ])
        sync_session.add_all([
            GuessUserAnswer(
                id=10, game_id=1, user_id=1, game_kind="showdown", day_pt=date(2025, 11, 14),
                card_index=0, card_id="prior-1", card_kind="chance", topic="sports",
                categories_snapshot=[], guess_value=50, answer_value=55, abs_error=5,
                answered_at=datetime(2025, 11, 14, 18, 0, tzinfo=timezone.utc),
            ),
            GuessUserAnswer(
                id=20, game_id=2, user_id=1, game_kind="daily", day_pt=date(2025, 11, 15),
                card_index=0, card_id="daily-1", card_kind="chance", topic="politics",
                categories_snapshot=[], guess_value=50, answer_value=60, abs_error=10,
                answered_at=datetime(2025, 11, 15, 10, 0, tzinfo=timezone.utc),
            ),
            # Same timestamp as daily-1, higher id -> MUST be excluded too!
            GuessUserAnswer(
                id=25, game_id=3, user_id=1, game_kind="showdown", day_pt=date(2025, 11, 15),
                card_index=0, card_id="same-ts-later-1", card_kind="chance", topic="sports",
                categories_snapshot=[], guess_value=50, answer_value=52, abs_error=2,
                answered_at=datetime(2025, 11, 15, 10, 0, tzinfo=timezone.utc),
            ),
            GuessUserAnswer(
                id=30, game_id=4, user_id=1, game_kind="showdown", day_pt=date(2025, 11, 15),
                card_index=0, card_id="later-1", card_kind="chance", topic="weather",
                categories_snapshot=[], guess_value=50, answer_value=56, abs_error=6,
                answered_at=datetime(2025, 11, 15, 15, 0, tzinfo=timezone.utc),
            ),
        ])
        sync_session.commit()
        shim = _AsyncSessionShim(sync_session)

        # Without exclude_day: all 4 answers returned (newest first)
        all_rows = await load_answers(shim, 1)
        assert [r["card_id"] for r in all_rows] == [
            "later-1",
            "same-ts-later-1",
            "daily-1",
            "prior-1",
        ]

        # With exclude_day=2025-11-15: the Daily, same-second save, AND later Showdown are ALL excluded!
        pre_daily_rows = await load_answers(shim, 1, exclude_day=date(2025, 11, 15))
        assert [r["card_id"] for r in pre_daily_rows] == ["prior-1"]
        expected_profile = build_skill_profile(pre_daily_rows)
        assert expected_profile["total_picks"] == 1
        assert expected_profile["overall"]["slider"]["misses"] == [5]

        # Saving an even later 10-card Showdown must leave exclude_day=2025-11-15 profile identical.
        sync_session.add(
            GuessUserGame(
                id=5, user_id=1, game_kind="showdown", day_pt=date(2025, 11, 15),
                cards_count=10, score=80,
            )
        )
        sync_session.add_all([
            GuessUserAnswer(
                id=40 + i, game_id=5, user_id=1, game_kind="showdown", day_pt=date(2025, 11, 15),
                card_index=i, card_id=f"post-sd-{i}", card_kind="chance", topic="sports",
                categories_snapshot=[], guess_value=50, answer_value=57, abs_error=7,
                answered_at=datetime(2025, 11, 15, 19, 0, i, tzinfo=timezone.utc),
            )
            for i in range(10)
        ])
        sync_session.commit()

        after_sd_pre_daily_rows = await load_answers(shim, 1, exclude_day=date(2025, 11, 15))
        assert [r["card_id"] for r in after_sd_pre_daily_rows] == ["prior-1"]
        assert build_skill_profile(after_sd_pre_daily_rows) == expected_profile

        # Unfiltered query sees the newly saved Showdown (14 answers total).
        assert len(await load_answers(shim, 1)) == 14

        # Unplayed future day: no cutoff, so all 14 completed answers are visible.
        unplayed_rows = await load_answers(shim, 1, exclude_day=date(2025, 11, 16))
        assert len(unplayed_rows) == 14

    engine.dispose()
