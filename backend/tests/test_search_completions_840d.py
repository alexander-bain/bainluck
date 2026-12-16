"""840: D — Search catalog title completions while typing (no model, no log write)."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.utils.search_completions import (
    CompletionCandidate,
    completion_match_tier,
    rank_catalog_completions,
)


def test_completion_ranking_prefers_prefix_over_word_start_and_drops_infix():
    assert completion_match_tier("Tav", "Tavora") == 0
    assert completion_match_tier("Tav", "Tavora Open Winner") == 0
    assert completion_match_tier("Tav", "New Tavora Athletic") == 1
    assert completion_match_tier("Tav", "Stavora Valley") is None
    assert completion_match_tier("T", "Tavora") is None

    ranked = rank_catalog_completions(
        "Tav",
        [
            CompletionCandidate(text="New Tavora Athletic", kind="team", team_slug="new-tavora"),
            CompletionCandidate(text="Stavora Valley", kind="futures", market_id=9),
            CompletionCandidate(text="Tavora Open Winner", kind="futures", market_id=12),
            CompletionCandidate(text="Tavora", kind="team", team_slug="tavora"),
            CompletionCandidate(text="tavora", kind="team", team_slug="tavora"),
        ],
        limit=8,
    )
    assert [row["text"] for row in ranked] == [
        "Tavora",
        "Tavora Open Winner",
        "New Tavora Athletic",
    ]


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


@pytest.mark.asyncio
async def test_search_completions_route_returns_catalog_titles_without_logging_or_model():
    from app.services import get_db
    from app.main import app
    from app.routes import events as events_route

    team_rows = [
        SimpleNamespace(name="Tavora", slug="tavora", sport_key="soccer_epl"),
        SimpleNamespace(name="North Tavora", slug="north-tavora", sport_key="basketball_nba"),
    ]
    futures_rows = [
        SimpleNamespace(id=301, name="Tavora Symphony Wins Award"),
    ]
    event_rows = [
        SimpleNamespace(
            id=401,
            away_team_name="Tavora",
            home_team_name="Harbor Rovers",
            sport_key="soccer_epl",
        ),
    ]

    executed_results = [
        None,  # SET LOCAL statement_timeout (team)
        _FakeResult(team_rows),
        None,  # SET LOCAL statement_timeout (futures)
        _FakeResult(futures_rows),
        None,  # SET LOCAL statement_timeout (events)
        _FakeResult(event_rows),
    ]
    mock_db = AsyncMock()
    mock_db.execute = AsyncMock(side_effect=executed_results)
    mock_db.begin_nested = AsyncMock(side_effect=lambda: AsyncMock())
    mock_db.add = MagicMock()
    mock_db.commit = AsyncMock()

    async def override_get_db():
        yield mock_db

    app.dependency_overrides[get_db] = override_get_db
    try:
        with (
            patch.object(events_route, "_record_search_query") as rec_search,
            patch.object(events_route, "_record_trending") as rec_trending,
        ):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                too_short = await client.get("/api/events/search/completions", params={"q": "T"})
                assert too_short.status_code == 422

                blank = await client.get("/api/events/search/completions", params={"q": "   "})
                assert blank.status_code == 200
                assert blank.json() == {"query": "", "completions": []}

                resp = await client.get("/api/events/search/completions", params={"q": "Tav"})
                assert resp.status_code == 200
                data = resp.json()
                assert data["query"] == "Tav"
                texts = [item["text"] for item in data["completions"]]
                assert texts == [
                    "Tavora",
                    "Tavora Symphony Wins Award",
                    "Tavora at Harbor Rovers",
                    "North Tavora",
                ]
                assert rec_search.call_count == 0
                assert rec_trending.call_count == 0
                assert mock_db.add.call_count == 0
                assert mock_db.commit.call_count == 0
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_completion_stage_caps_later_bounds_to_deadline_and_sheds_when_exhausted():
    from app.main import app
    from app.routes import events as events_route
    from app.services import get_db

    # Monotonic clock: deadline = 100.0 + 1.5 = 101.5.
    # Stage 1 starts at 100.00 (1500 ms left -> bound 1200),
    # Stage 2 starts at 101.25 (250 ms left -> bound 250),
    # Stage 3 starts at 101.47 (30 ms left < 50 ms -> shed, no DB call).
    clock_values = iter([100.00, 100.00, 101.25, 101.47])
    fake_time = SimpleNamespace(
        monotonic=lambda: next(clock_values),
        perf_counter=time.perf_counter,
    )
    applied_bounds: list[int] = []
    partial_logs: list[tuple[str, str]] = []

    async def fake_apply(db, deadline=None, bound_ms=None):
        applied_bounds.append(int(bound_ms))

    def fake_log_partial(*, part: str, reason: str, elapsed_ms: int, endpoint: str = "search"):
        partial_logs.append((part, reason))

    mock_db = AsyncMock()
    mock_db.execute = AsyncMock(
        side_effect=[
            _FakeResult([]),  # team stage
            _FakeResult([SimpleNamespace(id=301, name="Tavora Cup Winner")]),  # futures stage
        ]
    )
    mock_db.begin_nested = AsyncMock(side_effect=lambda: AsyncMock())

    async def override_get_db():
        yield mock_db

    app.dependency_overrides[get_db] = override_get_db
    try:
        with (
            patch.object(events_route, "time", fake_time),
            patch.object(events_route, "_apply_search_statement_timeout", side_effect=fake_apply),
            patch.object(events_route, "_log_search_partial_part", side_effect=fake_log_partial),
        ):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                resp = await client.get("/api/events/search/completions", params={"q": "Tav"})
                assert resp.status_code == 200
                assert [c["text"] for c in resp.json()["completions"]] == ["Tavora Cup Winner"]
                assert applied_bounds == [1200, 250]
                assert partial_logs == [("completions_events", "shed")]
                assert mock_db.execute.await_count == 2
    finally:
        app.dependency_overrides.pop(get_db, None)
