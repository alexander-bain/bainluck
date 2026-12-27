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
    monkeypatch.setattr(ladder_route, "load_owner_card_ratings_rows", lambda: ())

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
    monkeypatch.setattr(ladder_route, "load_owner_card_ratings_rows", lambda: ())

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


@pytest.mark.asyncio
async def test_evals_ladder_grades_are_every_admins_and_count_a_shared_card_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The grading inbox says whose grades these are, in words that hold only while this does (#14562).

    The owner is one card short of 200. A card that both the owner and another admin graded
    does not get there. One that only the other admin graded does. A helper's never counts.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.orm import sessionmaker

    from app.models.models import RankingGrade

    async def _no_redis():
        return None

    monkeypatch.setattr(ladder_route._rc, "get_shared_async_redis", _no_redis)
    monkeypatch.setattr(ladder_route, "load_owner_card_ratings_rows", lambda: ())

    engine = create_engine("sqlite:///:memory:")
    columns = ", ".join(
        f"{column.name} {'TEXT' if isinstance(column.type, JSONB) else column.type.compile(engine.dialect)}"
        for column in RankingGrade.__table__.columns
        if column.name != "id"
    )
    with engine.begin() as conn:
        conn.exec_driver_sql(f"CREATE TABLE ranking_grades (id INTEGER PRIMARY KEY, {columns})")
    session = sessionmaker(bind=engine)()

    def grade(grader: str, card: int, *, expert: bool = True) -> None:
        session.add(
            RankingGrade(
                slate_id="label-game-cards-v1",
                surface="label_triage",
                grader=grader,
                expert=expert,
                position=card,
                item_key=f"daily:2025-01-14:e{card}",
                grade="shareable",
                graded_at=datetime(2025, 1, 14, 18, 0, tzinfo=timezone.utc),
            )
        )

    class _AsyncSessionShim:
        async def execute(self, stmt):
            return session.execute(stmt)

    async def _fake_db():
        yield _AsyncSessionShim()

    async def counted() -> int:
        session.commit()
        ladder_route._clear_evals_ladder_cache()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/evals/ladder-grades")
        assert res.status_code == 200
        assert set(res.json()["daily_cards"]) == {"graded", "latest_at"}
        return res.json()["daily_cards"]["graded"]

    app.dependency_overrides[get_db] = _fake_db
    try:
        for card in range(1, 200):
            grade("owner", card)
        assert await counted() == 199
        grade("another admin", 7)
        grade("a helper", 500, expert=False)
        assert await counted() == 199
        grade("another admin", 501)
        assert await counted() == 200
    finally:
        app.dependency_overrides.pop(get_db, None)
        ladder_route._clear_evals_ladder_cache()
        session.close()


@pytest.mark.asyncio
async def test_evals_ladder_grades_counts_owner_file_rows_once_per_statement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """File rows in owner_card_ratings.json count once per card, deduplicated against server grades by statement hash."""
    from sqlalchemy import create_engine, text as sa_text
    from sqlalchemy.orm import sessionmaker

    from app.models.models import RankingGrade, RankingSlateSnapshot
    from app.utils.game_cards_label_batch import _game_card_triage_item
    from app.utils.owner_card_ratings import owner_statement_hash
    from app.utils.rodeo_in_play_label_batch import _item_from_served_rodeo_card

    ladder_route._clear_evals_ladder_cache()

    async def _no_redis():
        return None

    monkeypatch.setattr(ladder_route._rc, "get_shared_async_redis", _no_redis)

    stmt_overlap = "Made up harbor statement graded on both server and file"
    stmt_in_play_overlap = "Made up harbor in-play statement graded on both server and file"
    stmt_file_only = "Made up harbor statement graded only in older file"
    h_overlap = owner_statement_hash(stmt_overlap)
    h_in_play_overlap = owner_statement_hash(stmt_in_play_overlap)
    h_file_only = owner_statement_hash(stmt_file_only)

    monkeypatch.setattr(
        ladder_route,
        "load_owner_card_ratings_rows",
        lambda: (
            {"h": h_overlap, "src": "hand", "topic": "Sports", "v": "good", "why": []},
            {"h": h_in_play_overlap, "src": "rodeo_machine", "topic": "Tech", "v": "good", "why": []},
            {"h": h_file_only, "src": "daily_machine", "topic": "Tech", "v": "great", "why": []},
        ),
    )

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
                    note TEXT,
                    graded_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(
            sa_text(
                """
                CREATE TABLE ranking_slate_snapshots (
                    id VARCHAR(36) PRIMARY KEY,
                    surface VARCHAR(32) NOT NULL,
                    slate_id VARCHAR(64) NOT NULL,
                    captured_at DATETIME NOT NULL,
                    ranker_version VARCHAR(64) NOT NULL,
                    served_order JSON NOT NULL,
                    candidates JSON NOT NULL,
                    summary JSON NOT NULL
                )
                """
            )
        )

    game_card_cand = _game_card_triage_item(
        item_key="daily:2025-01-14:e1",
        category="Sports",
        date_line="2025-01-14 · e1",
        prompt_text=stmt_overlap,
        sub_text="Harbor sub line",
        preview_rows=[{"label": "Yes", "percent": 55}],
    )
    in_play_cand = _item_from_served_rodeo_card(
        {
            "card_id": 771,
            "card_slug": "harbor-771",
            "version": 1,
            "source": "rodeo_machine",
            "topic": "Tech",
            "prompt": stmt_in_play_overlap,
            "sub": "",
            "market_id": 9901,
            "pct": 42,
        }
    )
    assert in_play_cand is not None

    Session = sessionmaker(bind=engine)
    session = Session()
    session.add(
        RankingSlateSnapshot(
            id="snap-1",
            surface="label_triage",
            slate_id="label-game-cards-v1",
            captured_at=datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc),
            ranker_version="v1",
            served_order=["daily:2025-01-14:e1"],
            candidates=[game_card_cand],
            summary={},
        )
    )
    session.add(
        RankingSlateSnapshot(
            id="snap-2",
            surface="label_triage",
            slate_id="label-rodeo-in-play-v1",
            captured_at=datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc),
            ranker_version="v1",
            served_order=[in_play_cand["item_key"]],
            candidates=[in_play_cand],
            summary={},
        )
    )
    session.add(
        RankingGrade(
            slate_id="label-game-cards-v1",
            surface="label_triage",
            grader="owner",
            expert=True,
            position=1,
            item_key="daily:2025-01-14:e1",
            grade="shareable",
            graded_at=datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc),
        )
    )
    session.add(
        RankingGrade(
            slate_id="label-rodeo-in-play-v1",
            surface="label_triage",
            grader="owner",
            expert=True,
            position=1,
            item_key=in_play_cand["item_key"],
            grade="good",
            graded_at=datetime(2025, 1, 15, 12, 5, tzinfo=timezone.utc),
        )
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
        # Daily: overlap statement (in card.headline) counts 1 + file-only counts 1 = 2.
        # Rodeo: in-play overlap statement (in card.title) counts 1.
        assert body["daily_cards"]["graded"] == 2
        assert body["rodeo_cards"]["graded"] == 1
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
    monkeypatch.setattr(ladder_route, "load_owner_card_ratings_rows", lambda: ())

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
    monkeypatch.setattr(ladder_route, "load_owner_card_ratings_rows", lambda: ())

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


@pytest.mark.asyncio
async def test_evals_ladder_grades_counts_owner_file_rows_once_per_statement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """File rows in owner_card_ratings.json count once per card, deduplicated against server grades by statement hash."""
    from sqlalchemy import create_engine, text as sa_text
    from sqlalchemy.orm import sessionmaker

    from app.models.models import RankingGrade, RankingSlateSnapshot
    from app.utils.game_cards_label_batch import _game_card_triage_item
    from app.utils.owner_card_ratings import owner_statement_hash
    from app.utils.rodeo_in_play_label_batch import _item_from_served_rodeo_card

    ladder_route._clear_evals_ladder_cache()

    async def _no_redis():
        return None

    monkeypatch.setattr(ladder_route._rc, "get_shared_async_redis", _no_redis)

    stmt_overlap = "Made up harbor statement graded on both server and file"
    stmt_in_play_overlap = "Made up harbor in-play statement graded on both server and file"
    stmt_file_only = "Made up harbor statement graded only in older file"
    h_overlap = owner_statement_hash(stmt_overlap)
    h_in_play_overlap = owner_statement_hash(stmt_in_play_overlap)
    h_file_only = owner_statement_hash(stmt_file_only)

    monkeypatch.setattr(
        ladder_route,
        "load_owner_card_ratings_rows",
        lambda: (
            {"h": h_overlap, "src": "hand", "topic": "Sports", "v": "good", "why": []},
            {"h": h_in_play_overlap, "src": "rodeo_machine", "topic": "Tech", "v": "good", "why": []},
            {"h": h_file_only, "src": "daily_machine", "topic": "Tech", "v": "great", "why": []},
        ),
    )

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
                    note TEXT,
                    graded_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(
            sa_text(
                """
                CREATE TABLE ranking_slate_snapshots (
                    id VARCHAR(36) PRIMARY KEY,
                    surface VARCHAR(32) NOT NULL,
                    slate_id VARCHAR(64) NOT NULL,
                    captured_at DATETIME NOT NULL,
                    ranker_version VARCHAR(64) NOT NULL,
                    served_order JSON NOT NULL,
                    candidates JSON NOT NULL,
                    summary JSON NOT NULL
                )
                """
            )
        )

    game_card_cand = _game_card_triage_item(
        item_key="daily:2025-01-14:e1",
        category="Sports",
        date_line="2025-01-14 · e1",
        prompt_text=stmt_overlap,
        sub_text="Harbor sub line",
        preview_rows=[{"label": "Yes", "percent": 55}],
    )
    in_play_cand = _item_from_served_rodeo_card(
        {
            "card_id": 771,
            "card_slug": "harbor-771",
            "version": 1,
            "source": "rodeo_machine",
            "topic": "Tech",
            "prompt": stmt_in_play_overlap,
            "sub": "",
            "market_id": 9901,
            "pct": 42,
        }
    )
    assert in_play_cand is not None

    Session = sessionmaker(bind=engine)
    session = Session()
    session.add(
        RankingSlateSnapshot(
            id="snap-1",
            surface="label_triage",
            slate_id="label-game-cards-v1",
            captured_at=datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc),
            ranker_version="v1",
            served_order=["daily:2025-01-14:e1"],
            candidates=[game_card_cand],
            summary={},
        )
    )
    session.add(
        RankingSlateSnapshot(
            id="snap-2",
            surface="label_triage",
            slate_id="label-rodeo-in-play-v1",
            captured_at=datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc),
            ranker_version="v1",
            served_order=[in_play_cand["item_key"]],
            candidates=[in_play_cand],
            summary={},
        )
    )
    session.add(
        RankingGrade(
            slate_id="label-game-cards-v1",
            surface="label_triage",
            grader="owner",
            expert=True,
            position=1,
            item_key="daily:2025-01-14:e1",
            grade="shareable",
            graded_at=datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc),
        )
    )
    session.add(
        RankingGrade(
            slate_id="label-rodeo-in-play-v1",
            surface="label_triage",
            grader="owner",
            expert=True,
            position=1,
            item_key=in_play_cand["item_key"],
            grade="good",
            graded_at=datetime(2025, 1, 15, 12, 5, tzinfo=timezone.utc),
        )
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
        # Daily: overlap statement (in card.headline) counts 1 + file-only counts 1 = 2.
        # Rodeo: in-play overlap statement (in card.title) counts 1.
        assert body["daily_cards"]["graded"] == 2
        assert body["rodeo_cards"]["graded"] == 1
    finally:
        app.dependency_overrides.pop(get_db, None)
        session.close()
