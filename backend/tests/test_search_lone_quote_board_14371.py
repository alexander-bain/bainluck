"""#14371 — Search does not print the one quote left on a multi-choice board.

A 31-choice board with one priced choice read as a 92% answer. The market's
page and the team lists already refuse that number; these pin search: the
dropdown does not offer the board, and the results page prints no number.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.utils.futures_price_screen as screen_mod
from app.models.models import FuturesMarket, FuturesOutcome
from app.routes import events as ev

LONE_ID = 8101
HEALTHY_ID = 8102


def _market(market_id: int, name: str, prices: list) -> FuturesMarket:
    market = FuturesMarket(
        id=market_id,
        source="kalshi",
        external_id=f"KXNEXTTEAM-{market_id}",
        name=name,
        category="championship",
        market_type="field",
        market_tier=5,
        llm_sport_category="basketball",
        status="open",
        mutually_exclusive=True,
    )
    market.outcomes = [
        FuturesOutcome(
            id=market_id * 100 + i,
            name=f"Club {i}",
            current_probability=price,
            external_id=f"{market_id}-{i}",
        )
        for i, price in enumerate(prices)
    ]
    return market


def _lone() -> FuturesMarket:
    return _market(LONE_ID, "Sample Guard Next Team", [0.92] + [None] * 30)


def _healthy() -> FuturesMarket:
    return _market(HEALTHY_ID, "Sample Forward Next Team", [0.60, 0.30, None])


def _empty_result():
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    result.scalars.return_value.unique.return_value.all.return_value = []
    result.fetchall.return_value = []
    result.all.return_value = []
    result.scalar.return_value = 0
    result.scalar_one_or_none.return_value = None
    result.first.return_value = None
    result.mappings.return_value.all.return_value = []
    return result


def _db():
    db = AsyncMock()
    db.begin_nested = AsyncMock(return_value=AsyncMock())
    db.execute = AsyncMock(side_effect=lambda *a, **k: _empty_result())
    return db


async def _dropdown_ids(pool: list) -> list:
    cache = MagicMock()
    cache.get.return_value = None
    request = MagicMock()
    request.headers = {}
    with (
        patch("app.tasks.redis_state.get_redis_client", return_value=cache),
        patch("app.routes.events._record_trending", new=MagicMock()),
        patch("app.routes.events._apply_search_statement_timeout", new=AsyncMock()),
        patch(
            "app.routes.events._rerank_search_futures",
            side_effect=lambda rows, *a, **k: list(pool),
        ),
    ):
        payload = await ev.typeahead_search(
            q="sample",
            debug_evidence=False,
            debug_timing=False,
            db=_db(),
            request=request,
        )
    return [
        s.get("market_id") for s in payload["suggestions"] if s.get("type") == "futures"
    ]


@pytest.mark.asyncio
async def test_dropdown_does_not_offer_a_one_quote_board():
    ids = await _dropdown_ids([_lone(), _healthy()])
    assert ids == [HEALTHY_ID]


@pytest.mark.asyncio
async def test_dropdown_drops_a_board_the_screens_leave_with_one_quote(monkeypatch):
    market = _healthy()

    async def _refuse_second_leg(_db_, m):
        return {m.outcomes[1].id}

    monkeypatch.setattr(ev, "_withheld_price_outcome_ids", _refuse_second_leg)
    assert await _dropdown_ids([market]) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("batched", [False, True])
async def test_results_page_keeps_the_board_and_prints_no_number(monkeypatch, batched):
    market = _lone()
    now = datetime.now(timezone.utc)
    for outcome in market.outcomes:
        outcome.last_updated = now
    db = SimpleNamespace(
        execute=AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: now)),
        begin_nested=AsyncMock(return_value=AsyncMock()),
    )

    if batched:

        async def _no_batch_arms(_db_, _markets):
            return {}

        monkeypatch.setattr(
            screen_mod, "withheld_price_outcome_ids_for_markets", _no_batch_arms
        )
        withheld = (await ev._batch_search_withheld_prices(db, [market]))[market.id]
    else:

        async def _no_arms(_db_, _m):
            return set()

        monkeypatch.setattr(ev, "_withheld_price_outcome_ids", _no_arms)
        withheld = await ev._search_withheld_price_ids(db, market)

    assert set(withheld) == {market.outcomes[0].id}
    card = ev._format_futures_for_search(market, withheld=withheld)
    assert card["top_outcomes"] == []
    assert card["no_recent_probability"] is True
