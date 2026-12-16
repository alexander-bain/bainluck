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
            item_key="secret-daily-item-1",
            graded_at=datetime(2025, 1, 14, 18, 0, tzinfo=timezone.utc),
        ),
        SimpleNamespace(
            slate_id="label-triage-daily-2025-01-15",
            item_key="secret-daily-item-2",
            graded_at=datetime(2025, 1, 15, 20, 0, tzinfo=timezone.utc),
        ),
        # Duplicate (slate_id, item_key) should count once.
        SimpleNamespace(
            slate_id="label-triage-daily-2025-01-15",
            item_key="secret-daily-item-2",
            graded_at=datetime(2025, 1, 15, 21, 0, tzinfo=timezone.utc),
        ),
    ]
    rodeo_rows = [
        SimpleNamespace(
            slate_id="label-rodeo-in-play-v1",
            item_key="secret-rodeo-item-1",
            graded_at=datetime(2025, 1, 15, 19, 0, tzinfo=timezone.utc),
        ),
    ]
    grouping_rows = [
        SimpleNamespace(
            slate_id="grouping-candidates-2026-11",
            item_key="secret-grouping-slug-1",
            graded_at=datetime(2025, 1, 12, 10, 0, tzinfo=timezone.utc),
        ),
        SimpleNamespace(
            slate_id="grouping-candidates-2026-11",
            item_key="secret-grouping-slug-2",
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

    assert body == {
        "daily_cards": {"graded": 2, "latest_at": "2025-01-15T21:00:00+00:00"},
        "rodeo_cards": {"graded": 1, "latest_at": "2025-01-15T19:00:00+00:00"},
        "groupings": {"graded": 2, "latest_at": "2025-01-13T11:00:00+00:00"},
    }

    raw = json.dumps(body)
    for forbidden in ("secret-daily", "secret-rodeo", "secret-grouping", "label-triage"):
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
