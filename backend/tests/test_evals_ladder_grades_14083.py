"""Guard tests for #14083: public GET /api/evals/ladder-grades."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest

from app.main import app
from app.routes import evals_ladder as ladder_route
from app.services.database import get_db


class _FakeResult:
    def __init__(self, rows: list[object]):
        self._rows = rows

    def all(self) -> list[object]:
        return list(self._rows)


@pytest.mark.asyncio
async def test_public_evals_ladder_grades_returns_counts_and_latest_dates_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ladder_route._clear_evals_ladder_cache()

    async def _no_redis():
        return None

    monkeypatch.setattr(ladder_route._rc, "get_shared_async_redis", _no_redis)

    daily_rows = [
        SimpleNamespace(
            slate_id="label-triage-daily-2025-01-14",
            item_key="item-daily-1",
            graded_at=datetime(2025, 1, 14, 18, 0, tzinfo=timezone.utc),
        ),
        SimpleNamespace(
            slate_id="label-triage-daily-2025-01-15",
            item_key="item-daily-2",
            graded_at=datetime(2025, 1, 15, 20, 0, tzinfo=timezone.utc),
        ),
        # Duplicate (slate_id, item_key) should count once.
        SimpleNamespace(
            slate_id="label-triage-daily-2025-01-15",
            item_key="item-daily-2",
            graded_at=datetime(2025, 1, 15, 21, 0, tzinfo=timezone.utc),
        ),
    ]
    rodeo_rows = [
        SimpleNamespace(
            slate_id="label-rodeo-in-play-v1",
            item_key="rodeo:srv-901",
            graded_at=datetime(2025, 1, 15, 19, 0, tzinfo=timezone.utc),
        ),
        # Same key graded in another Rodeo set counts once across sets.
        SimpleNamespace(
            slate_id="label-game-cards-v1",
            item_key="rodeo:srv-901",
            graded_at=datetime(2025, 1, 15, 19, 5, tzinfo=timezone.utc),
        ),
        SimpleNamespace(
            slate_id="label-rodeo-pair-v2",
            item_key="pair:srv-902",
            graded_at=datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc),
        ),
    ]
    grouping_rows = [
        SimpleNamespace(
            slate_id="grouping-candidates-2026-11",
            item_key="item-grouping-1",
            graded_at=datetime(2025, 1, 12, 10, 0, tzinfo=timezone.utc),
        ),
        SimpleNamespace(
            slate_id="grouping-candidates-2026-11",
            item_key="item-grouping-2",
            graded_at=datetime(2025, 1, 13, 11, 0, tzinfo=timezone.utc),
        ),
    ]

    db_calls = {"count": 0}

    class _FakeDB:
        def __init__(self):
            self._idx = 0

        async def execute(self, _stmt):
            db_calls["count"] += 1
            self._idx += 1
            if self._idx == 1:
                return _FakeResult(daily_rows)
            if self._idx == 2:
                return _FakeResult(rodeo_rows)
            return _FakeResult(grouping_rows)

    async def _fake_db():
        yield _FakeDB()

    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/evals/ladder-grades")
            assert res.status_code == 200
            body = res.json()

            res2 = await client.get("/api/evals/ladder-grades")
            assert res2.status_code == 200
            assert db_calls["count"] == 3
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_evals_ladder_grades_filters_sets_and_splits_game_cards_by_kind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real SQLite WHERE-clause proof: Discover rows excluded from Daily, game-cards split by kind, duplicates counted once."""
    from sqlalchemy import create_engine, text as sa_text
    from sqlalchemy.orm import sessionmaker

    from app.models.models import RankingGrade

    ladder_route._clear_evals_ladder_cache()

    async def _no_redis():
        return None

    monkeypatch.setattr(ladder_route._rc, "get_shared_async_redis", _no_redis)

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(
            sa_text(
                """
                CREATE TABLE ranking_grades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slate_id VARCHAR(64) NOT NULL,
                    surface VARCHAR(32) NOT NULL,
                    grader VARCHAR(40) NOT NULL,
                    expert BOOLEAN NOT NULL,
                    position INTEGER NOT NULL,
                    item_key VARCHAR(120) NOT NULL,
                    grade VARCHAR(16) NOT NULL,
                    note VARCHAR(300),
                    graded_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
                )
                """
            )
        )
    Session = sessionmaker(bind=engine)
    session = Session()
    session.add_all(
        [
            # Discover daily labeling row: MUST NOT count as Daily game card.
            RankingGrade(
                slate_id="label-triage-daily-2025-01-15",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=1,
                item_key="futures:999",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc),
            ),
            # Game cards batch: Daily cards (daily: + daily-draft:), with one duplicate key.
            RankingGrade(
                slate_id="label-game-cards-v1",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=1,
                item_key="daily:2025-01-14:e1",
                grade="shareable",
                graded_at=datetime(2025, 1, 14, 18, 0, tzinfo=timezone.utc),
            ),
            RankingGrade(
                slate_id="label-game-cards-v1",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=2,
                item_key="daily-draft:2025-01-15:e2",
                grade="interesting",
                graded_at=datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc),
            ),
            RankingGrade(
                slate_id="label-game-cards-v1",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=2,
                item_key="daily-draft:2025-01-15:e2",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 13, 0, tzinfo=timezone.utc),
            ),
            # Game cards batch + in-play + pair sets: Rodeo cards.
            RankingGrade(
                slate_id="label-game-cards-v1",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=3,
                item_key="rodeo:srv-1",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 14, 0, tzinfo=timezone.utc),
            ),
            RankingGrade(
                slate_id="label-rodeo-in-play-v1",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=1,
                item_key="rodeo:srv-2",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 15, 0, tzinfo=timezone.utc),
            ),
            RankingGrade(
                slate_id="label-rodeo-pair-v1",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=1,
                item_key="rh2h-001",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 16, 0, tzinfo=timezone.utc),
            ),
            RankingGrade(
                slate_id="label-rodeo-pair-v2",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=1,
                item_key="rh2h2-001",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 17, 0, tzinfo=timezone.utc),
            ),
            # Groupings: expert=True counted, expert=False excluded.
            RankingGrade(
                slate_id="grouping-candidates-2026-11",
                surface="grouping",
                grader="owner",
                expert=True,
                position=1,
                item_key="g-1",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 11, 0, tzinfo=timezone.utc),
            ),
            RankingGrade(
                slate_id="grouping-candidates-2026-11",
                surface="grouping",
                grader="kid",
                expert=False,
                position=2,
                item_key="g-2",
                grade="neither",
                graded_at=datetime(2025, 1, 15, 11, 30, tzinfo=timezone.utc),
            ),
        ]
    )
    session.commit()

    class _AsyncSessionShim:
        async def execute(self, stmt):
            return session.execute(stmt)

    async def _fake_db():
        yield _AsyncSessionShim()

    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/evals/ladder-grades")
        assert res.status_code == 200
        body = res.json()
        assert body["daily_cards"]["graded"] == 2
        assert body["daily_cards"]["latest_at"] == "2025-01-15T13:00:00+00:00"
        assert body["rodeo_cards"]["graded"] == 4
        assert body["rodeo_cards"]["latest_at"] == "2025-01-15T17:00:00+00:00"
        assert body["groupings"]["graded"] == 1
        assert body["groupings"]["latest_at"] == "2025-01-15T11:00:00+00:00"
    finally:
        app.dependency_overrides.pop(get_db, None)
        session.close()

    assert body == {
        "daily_cards": {"graded": 2, "latest_at": "2025-01-15T21:00:00+00:00"},
        "rodeo_cards": {"graded": 2, "latest_at": "2025-01-15T19:05:00+00:00"},
        "groupings": {"graded": 2, "latest_at": "2025-01-13T11:00:00+00:00"},
    }

    raw = json.dumps(body)
    for forbidden in ("item-daily", "item-rodeo", "item-grouping", "label-triage"):
        assert forbidden not in raw


@pytest.mark.asyncio
async def test_public_evals_ladder_grades_returns_503_on_db_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ladder_route._clear_evals_ladder_cache()

    async def _no_redis():
        return None

    monkeypatch.setattr(ladder_route._rc, "get_shared_async_redis", _no_redis)

    class _BrokenDB:
        async def execute(self, _stmt):
            raise RuntimeError("db down")

    async def _fake_db():
        yield _BrokenDB()

    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/evals/ladder-grades")
        assert res.status_code == 503
        assert ladder_route._cache["data"] is None
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_evals_ladder_grades_filters_sets_and_splits_game_cards_by_kind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real SQLite WHERE-clause proof: Discover rows excluded from Daily, game-cards split by kind, duplicates counted once."""
    from sqlalchemy import create_engine, text as sa_text
    from sqlalchemy.orm import sessionmaker

    from app.models.models import RankingGrade

    ladder_route._clear_evals_ladder_cache()

    async def _no_redis():
        return None

    monkeypatch.setattr(ladder_route._rc, "get_shared_async_redis", _no_redis)

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(
            sa_text(
                """
                CREATE TABLE ranking_grades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slate_id VARCHAR(64) NOT NULL,
                    surface VARCHAR(32) NOT NULL,
                    grader VARCHAR(40) NOT NULL,
                    expert BOOLEAN NOT NULL,
                    position INTEGER NOT NULL,
                    item_key VARCHAR(120) NOT NULL,
                    grade VARCHAR(16) NOT NULL,
                    note VARCHAR(300),
                    graded_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
                )
                """
            )
        )
    Session = sessionmaker(bind=engine)
    session = Session()
    session.add_all(
        [
            # Discover daily labeling row: MUST NOT count as Daily game card.
            RankingGrade(
                slate_id="label-triage-daily-2025-01-15",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=1,
                item_key="futures:999",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc),
            ),
            # Game cards batch: Daily cards (daily: + daily-draft:), with one duplicate key.
            RankingGrade(
                slate_id="label-game-cards-v1",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=1,
                item_key="daily:2025-01-14:e1",
                grade="shareable",
                graded_at=datetime(2025, 1, 14, 18, 0, tzinfo=timezone.utc),
            ),
            RankingGrade(
                slate_id="label-game-cards-v1",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=2,
                item_key="daily-draft:2025-01-15:e2",
                grade="interesting",
                graded_at=datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc),
            ),
            RankingGrade(
                slate_id="label-game-cards-v1",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=2,
                item_key="daily-draft:2025-01-15:e2",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 13, 0, tzinfo=timezone.utc),
            ),
            # Game cards batch + in-play + pair sets: Rodeo cards.
            RankingGrade(
                slate_id="label-game-cards-v1",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=3,
                item_key="rodeo:srv-1",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 14, 0, tzinfo=timezone.utc),
            ),
            RankingGrade(
                slate_id="label-rodeo-in-play-v1",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=1,
                item_key="rodeo:srv-2",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 15, 0, tzinfo=timezone.utc),
            ),
            RankingGrade(
                slate_id="label-rodeo-pair-v1",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=1,
                item_key="rh2h-001",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 16, 0, tzinfo=timezone.utc),
            ),
            RankingGrade(
                slate_id="label-rodeo-pair-v2",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=1,
                item_key="rh2h2-001",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 17, 0, tzinfo=timezone.utc),
            ),
            # Groupings: expert=True counted, expert=False excluded.
            RankingGrade(
                slate_id="grouping-candidates-2026-11",
                surface="grouping",
                grader="owner",
                expert=True,
                position=1,
                item_key="g-1",
                grade="shareable",
                graded_at=datetime(2025, 1, 15, 11, 0, tzinfo=timezone.utc),
            ),
            RankingGrade(
                slate_id="grouping-candidates-2026-11",
                surface="grouping",
                grader="kid",
                expert=False,
                position=2,
                item_key="g-2",
                grade="neither",
                graded_at=datetime(2025, 1, 15, 11, 30, tzinfo=timezone.utc),
            ),
        ]
    )
    session.commit()

    class _AsyncSessionShim:
        async def execute(self, stmt):
            return session.execute(stmt)

    async def _fake_db():
        yield _AsyncSessionShim()

    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/evals/ladder-grades")
        assert res.status_code == 200
        body = res.json()
        assert body["daily_cards"]["graded"] == 2
        assert body["daily_cards"]["latest_at"] == "2025-01-15T13:00:00+00:00"
        assert body["rodeo_cards"]["graded"] == 4
        assert body["rodeo_cards"]["latest_at"] == "2025-01-15T17:00:00+00:00"
        assert body["groupings"]["graded"] == 1
        assert body["groupings"]["latest_at"] == "2025-01-15T11:00:00+00:00"
    finally:
        app.dependency_overrides.pop(get_db, None)
        session.close()
