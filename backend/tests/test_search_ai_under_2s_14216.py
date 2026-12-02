"""#14216 — Search under two seconds for non-trigram and zero-hit queries (\"AI\")."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Boolean, literal
from sqlalchemy.dialects import postgresql

from app.routes import events as events_route
from app.routes.events import (
    _SEARCH_BRIDGE_GHOST_LOOKBACK_SLACK_DAYS,
    _can_resolved_team_rewrite_futures,
)
from app.utils.proven_duplicates import bridged_canonical_ids


pytestmark = pytest.mark.usefixtures("offline_redis_no_retry_sleep")


def _compile_sql(stmt) -> str:
    if hasattr(stmt, "compile"):
        return " ".join(
            str(
                stmt.compile(
                    dialect=postgresql.dialect(),
                    compile_kwargs={"literal_binds": True},
                )
            ).split()
        )
    return " ".join(str(stmt).split())


def _empty_result() -> MagicMock:
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    result.scalars.return_value.first.return_value = None
    result.scalar_one_or_none.return_value = None
    result.scalar.return_value = None
    result.fetchall.return_value = []
    result.all.return_value = []
    result.first.return_value = None
    return result


class _RecordingDB:
    """Async DB stub recording compiled SQL statements for search route contracts."""

    def __init__(self, *, on_execute=None) -> None:
        self.executed_sqls: list[str] = []
        self._on_execute = on_execute

    async def execute(self, stmt, *args, **kwargs):
        sql = _compile_sql(stmt)
        self.executed_sqls.append(sql)
        if self._on_execute is not None:
            custom = self._on_execute(stmt, sql)
            if custom is not None:
                return custom
        return _empty_result()

    async def scalar(self, stmt, *args, **kwargs):
        sql = _compile_sql(stmt)
        self.executed_sqls.append(sql)
        return False

    async def rollback(self) -> None:
        return None

    async def begin_nested(self):
        return AsyncMock()


@pytest.mark.parametrize(
    "terms,expanded,expected",
    [
        (["AI"], [("AI", None)], False),
        (["us"], [("us", None)], False),
        (["la"], [("la", None)], False),
        (["boston", "college"], [("boston", None), ("college", None)], False),
        (["alds"], [("alds", None)], False),
        (["ALDS"], [("ALDS", None)], False),
        (["lakers"], [], False),
        (["lakers", "today"], [("lakers", None), ("today", None)], False),
        (["yank"], [("yank", None)], True),
        (["dodg"], [("dodg", None)], True),
        (["lakers"], [("lakers", None)], True),
    ],
)
def test_can_resolved_team_rewrite_futures(terms, expanded, expected):
    assert _can_resolved_team_rewrite_futures(terms, expanded) is expected


@pytest.mark.asyncio
async def test_bridged_canonical_ids_compiles_optional_commence_cutoff():
    dummy_recall = literal(True, type_=Boolean())
    cutoff = datetime(2026, 9, 8, 0, 0, tzinfo=timezone.utc)

    db_bounded = _RecordingDB()
    await bridged_canonical_ids(db_bounded, dummy_recall, limit=64, commence_cutoff=cutoff)
    assert len(db_bounded.executed_sqls) == 1
    bounded_sql = db_bounded.executed_sqls[0]
    assert "events.commence_time >=" in bounded_sql
    assert "2026-09-08" in bounded_sql
    assert "provenance:duplicate-of:%" in bounded_sql

    db_unbounded = _RecordingDB()
    await bridged_canonical_ids(db_unbounded, dummy_recall, limit=64)
    assert len(db_unbounded.executed_sqls) == 1
    assert "commence_time" not in db_unbounded.executed_sqls[0]


@pytest.mark.asyncio
async def test_search_events_passes_commence_cutoff_and_emits_granular_timings(monkeypatch):
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services.database import get_db, get_db_rw

    monkeypatch.setenv("BYPASS_RATE_LIMITS", "1")
    recorded_db = _RecordingDB()
    bridge_calls: list[dict] = []

    async def _spy_bridge(db, recall_filter, *, limit: int, commence_cutoff=None):
        bridge_calls.append({"limit": limit, "commence_cutoff": commence_cutoff})
        return []

    async def _override_db():
        yield recorded_db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    app.dependency_overrides[get_optional_user] = lambda: None
    try:
        with (
            patch.object(events_route, "bridged_canonical_ids", side_effect=_spy_bridge),
            patch("app.tasks.redis_state.get_redis_client", side_effect=RuntimeError("no redis")),
        ):
            before = datetime.now(timezone.utc)
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                resp = await http.get("/api/events/search", params={"q": "AI", "debug_timing": 1})
            after = datetime.now(timezone.utc)
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    assert len(bridge_calls) == 1
    commence_cutoff = bridge_calls[0]["commence_cutoff"]
    assert isinstance(commence_cutoff, datetime)
    # Default search window is days_back=30 + _SEARCH_BRIDGE_GHOST_LOOKBACK_SLACK_DAYS (7)
    expected_delta = timedelta(days=30 + _SEARCH_BRIDGE_GHOST_LOOKBACK_SLACK_DAYS)
    assert before - expected_delta - timedelta(seconds=5) <= commence_cutoff <= after - expected_delta + timedelta(seconds=5)

    timings = resp.json()["debug_timing"]
    for stage in (
        "proven_duplicate_bridge",
        "substring_guard",
        "resolved_team_rescue",
        "fuzzy_fallback",
        "bye_finals_probe",
        "event_page",
        "total_ms",
    ):
        assert stage in timings, f"missing granular timing stage {stage!r}"
        assert isinstance(timings[stage], int) and timings[stage] >= 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query,expected_early_set",
    [
        ("AI", True),
        ("Boston College", True),
        ("yank", False),
    ],
)
async def test_search_events_phase_a_early_release_gate(monkeypatch, query, expected_early_set):
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services.database import get_db, get_db_rw

    monkeypatch.setenv("BYPASS_RATE_LIMITS", "1")
    recorded_db = _RecordingDB()
    captured: dict[str, bool] = {}

    async def _spy_facets(db, conditions):
        if "gate_obj" in captured:
            captured["at_event_count"] = captured["gate_obj"].is_set()
        return 0, []

    def _spy_parallel_futures(**kwargs):
        gate = kwargs["phase_a_ready"]
        captured["gate_obj"] = gate
        captured["at_parallel_spawn"] = gate.is_set()

        async def _noop():
            return None

        return _noop()

    async def _override_db():
        yield recorded_db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    app.dependency_overrides[get_optional_user] = lambda: None
    try:
        with (
            patch.object(events_route, "search_parallel_stages_enabled", return_value=True),
            patch("app.utils.unified_game_read.resolve_postgres_async_engine", return_value=object()),
            patch("app.utils.unified_game_read.parallel_pool_headroom_ok", return_value=True),
            patch.object(events_route, "_run_parallel_search_futures", new=_spy_parallel_futures),
            patch.object(events_route, "_search_sport_facets", side_effect=_spy_facets),
            patch("app.tasks.redis_state.get_redis_client", side_effect=RuntimeError("no redis")),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                resp = await http.get("/api/events/search", params={"q": query})
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    assert captured["at_parallel_spawn"] is expected_early_set
    assert captured["at_event_count"] is expected_early_set
    assert captured["gate_obj"].is_set() is True


@pytest.mark.asyncio
async def test_search_events_skips_event_page_when_zero_and_not_degraded_but_runs_when_degraded(monkeypatch):
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services.database import get_db, get_db_rw

    monkeypatch.setenv("BYPASS_RATE_LIMITS", "1")

    def _is_paginated_event_page(sql: str) -> bool:
        return "FROM events JOIN sports" in sql and "OFFSET " in sql and "LIMIT " in sql

    # Case 1: healthy empty result (`total_count == 0` and `not degraded`) skips `event_page` query.
    healthy_db = _RecordingDB()

    async def _override_healthy():
        yield healthy_db

    app.dependency_overrides[get_db] = _override_healthy
    app.dependency_overrides[get_db_rw] = _override_healthy
    app.dependency_overrides[get_optional_user] = lambda: None
    try:
        with patch("app.tasks.redis_state.get_redis_client", side_effect=RuntimeError("no redis")):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                healthy_resp = await http.get("/api/events/search", params={"q": "AI"})
    finally:
        app.dependency_overrides.clear()

    assert healthy_resp.status_code == 200
    assert not any(_is_paginated_event_page(s) for s in healthy_db.executed_sqls)

    # Case 2: degraded `event_count` (`total_count == 0` with `"event_count" in degraded`)
    # still executes the fallback paginated `event_page` query.
    class QueryCanceledError(Exception):
        pass

    degraded_db = _RecordingDB()

    async def _override_degraded():
        yield degraded_db

    app.dependency_overrides[get_db] = _override_degraded
    app.dependency_overrides[get_db_rw] = _override_degraded
    app.dependency_overrides[get_optional_user] = lambda: None
    try:
        with (
            patch.object(events_route, "_search_sport_facets", side_effect=QueryCanceledError("canceling statement due to statement timeout")),
            patch("app.tasks.redis_state.get_redis_client", side_effect=RuntimeError("no redis")),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                degraded_resp = await http.get("/api/events/search", params={"q": "AI"})
    finally:
        app.dependency_overrides.clear()

    assert degraded_resp.status_code == 200
    assert "event_count" in degraded_resp.json().get("degraded", [])
    assert any(_is_paginated_event_page(s) for s in degraded_db.executed_sqls)
