"""Call 320: ``/api/feed/price-cards`` must preserve venue-settlement fields.

When ``/api/feed`` attaches ``venue_settled`` and ``venue_settled_result`` via
``_attach_feed_venue_settlement`` on an event whose DB ``status`` is still
open/scheduled/suspended, refreshing that card via ``/api/feed/price-cards``
must attach the same fields so clients adopting the fresh body do not regress
a venue-settled card back to live.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.routes import feed_prices as route
from app.utils.proven_duplicates import FoldedBlendView

NOW = datetime(2026, 12, 13, 20, 0, tzinfo=timezone.utc)


def _scalar_result(rows):
    res = MagicMock()
    res.scalars.return_value.all.return_value = rows
    return res


def _mapping_result(rows):
    res = MagicMock()
    res.all.return_value = rows
    return res


@pytest.mark.asyncio
async def test_price_cards_event_attaches_venue_settlement_and_marks_updated():
    """An askable event settled at the venue keeps venue_settled/result in price-cards."""
    sport = SimpleNamespace(key="tennis_atp", name="ATP", league="ATP")
    commence = NOW - timedelta(hours=10)
    ev = SimpleNamespace(
        id=15320966,
        external_id="ev-15320966",
        sport=sport,
        home_team_id=None,
        away_team_id=None,
        home_team_name="Dario Bell",
        away_team_name="Felix Soto",
        commence_time=commence,
        status="scheduled",
        home_score=None,
        away_score=None,
        period=None,
        game_clock=None,
        win_probability_sources={"betting": {"value": 0.45, "updated_at": NOW.isoformat()}},
        excitement_index=None,
        excitement_reasons=None,
        opening_win_prob=None,
        prematch_win_prob=None,
    )
    view = FoldedBlendView(ev, {"betting": {"value": 0.45, "updated_at": NOW.isoformat()}})
    uread = SimpleNamespace(
        event=ev,
        blend_view=view,
        blend_fold_revision={"betting": {"revision": "rev-1"}},
        canonical_sources={"betting": {"value": 0.45, "updated_at": NOW.isoformat()}},
    )
    batch = SimpleNamespace(by_id={ev.id: uread})

    class _Row:
        def __init__(self, mapping):
            self._mapping = mapping
            for k, v in mapping.items():
                setattr(self, k, v)

    venue_row = _Row(
        {
            "id": ev.id,
            "status": "scheduled",
            "commence_time": commence,
            "home_team_name": "Dario Bell",
            "away_team_name": "Felix Soto",
            "home_score": None,
            "away_score": None,
            "win_probability_sources": ev.win_probability_sources,
        }
    )

    db = AsyncMock()
    db.execute.side_effect = [
        _scalar_result([ev]),
        _mapping_result([venue_row]),
    ]

    async def _fake_attach(_db, _rows, briefs, _now):
        for brief in briefs:
            if brief["id"] == ev.id:
                brief["venue_settled"] = True
                brief["venue_settled_result"] = "Felix Soto wins"

    scored_item = {
        "type": "event",
        "score": 80,
        "data": {
            "id": ev.id,
            "status": "scheduled",
            "commence_time": commence.isoformat(),
            "home_score": None,
            "away_score": None,
        },
    }

    with (
        patch("app.utils.unified_game_read.load_unified_game_reads", AsyncMock(return_value=batch)),
        patch("app.routes.feed._score_events", AsyncMock(return_value=[scored_item])),
        patch("app.routes.feed.enrich_event_team_data", AsyncMock(return_value=None)),
        patch(
            "app.utils.venue_settlement_reader.attach_venue_settlement",
            AsyncMock(side_effect=_fake_attach),
        ),
    ):
        items, dispositions = await route._event_cards(db, [ev.id], NOW)

    assert len(items) == 1
    data = items[0]["data"]
    assert data["venue_settled"] is True
    assert data["venue_settled_result"] == "Felix Soto wins"
    assert dispositions[f"event-{ev.id}"] == "updated"


@pytest.mark.asyncio
async def test_price_cards_promotes_withheld_event_with_venue_settlement_to_updated():
    """Even with no active hero, a venue-settled card adopts with venue_settled intact."""
    sport = SimpleNamespace(key="tennis_atp", name="ATP", league="ATP")
    commence = NOW - timedelta(hours=10)
    ev = SimpleNamespace(
        id=15320967,
        external_id="ev-15320967",
        sport=sport,
        home_team_id=None,
        away_team_id=None,
        home_team_name="Marco Vance",
        away_team_name="Julian Cho",
        commence_time=commence,
        status="suspended",
        home_score=None,
        away_score=None,
        period=None,
        game_clock=None,
        win_probability_sources={},
        excitement_index=None,
        excitement_reasons=None,
        opening_win_prob=None,
        prematch_win_prob=None,
    )
    view = FoldedBlendView(ev, {})
    uread = SimpleNamespace(
        event=ev,
        blend_view=view,
        blend_fold_revision={"betting": {"revision": "rev-0"}},
        canonical_sources={},
    )
    batch = SimpleNamespace(by_id={ev.id: uread})

    class _Row:
        def __init__(self, mapping):
            self._mapping = mapping
            for k, v in mapping.items():
                setattr(self, k, v)

    venue_row = _Row(
        {
            "id": ev.id,
            "status": "suspended",
            "commence_time": commence,
            "home_team_name": "Marco Vance",
            "away_team_name": "Julian Cho",
            "home_score": None,
            "away_score": None,
            "win_probability_sources": {},
        }
    )

    db = AsyncMock()
    db.execute.side_effect = [
        _scalar_result([ev]),
        _mapping_result([venue_row]),
    ]

    async def _fake_attach(_db, _rows, briefs, _now):
        for brief in briefs:
            if brief["id"] == ev.id:
                brief["venue_settled"] = True
                brief["venue_settled_result"] = "Marco Vance wins"

    scored_item = {
        "type": "event",
        "score": 50,
        "data": {
            "id": ev.id,
            "status": "suspended",
            "commence_time": commence.isoformat(),
            "home_score": None,
            "away_score": None,
        },
    }

    with (
        patch("app.utils.unified_game_read.load_unified_game_reads", AsyncMock(return_value=batch)),
        patch("app.routes.feed._score_events", AsyncMock(return_value=[scored_item])),
        patch("app.routes.feed.enrich_event_team_data", AsyncMock(return_value=None)),
        patch(
            "app.utils.venue_settlement_reader.attach_venue_settlement",
            AsyncMock(side_effect=_fake_attach),
        ),
    ):
        items, dispositions = await route._event_cards(db, [ev.id], NOW)

    assert len(items) == 1
    assert items[0]["data"]["venue_settled"] is True
    assert items[0]["data"]["venue_settled_result"] == "Marco Vance wins"
    assert dispositions[f"event-{ev.id}"] == "updated"
