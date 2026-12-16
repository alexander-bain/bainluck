"""840: D — Search catalog title completions while typing (no model, no log write)."""

from __future__ import annotations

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
