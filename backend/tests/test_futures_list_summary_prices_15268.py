"""O5: the futures list fills its top five with prices the detail page supports."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from app.routes import futures
from app.utils.futures_price_screen import MarketPriceScreen
from app.utils.generic_market_history import TRADE_EXECUTION_TIER, VenuePoint
from tests.test_futures_page_and_chart_withheld_parity_14017 import (
    _Result,
    _Session,
    _market,
    _outcome,
    freeze_time,
)
from tests.test_futures_page_and_chart_withheld_parity_14017 import (
    TestUnscaledOneWinnerRenderedPercent14017 as _DetailRouteHarness,
)


class _ListSession(_Session):
    async def execute(self, statement):
        result = await super().execute(statement)
        if result.scalar_one_or_none() is self._market:
            return _Result(rows=(self._market,))
        return result


@pytest.mark.asyncio
@pytest.mark.parametrize("supported_count", [5, 4])
async def test_list_ranks_supported_outcomes_from_detail(monkeypatch, supported_count):
    observed = datetime(2026, 12, 9, 15, tzinfo=timezone.utc)
    unsupported = _outcome(
        1, "Oak Harbor", 0.99, yes_bid=0.47, yes_ask=0.49, last_updated=observed
    )
    unsupported.current_american_odds = -9900
    unsupported.probability_change_24h = 0.72
    supported = [
        _outcome(
            oid,
            f"Club {oid}",
            price,
            yes_bid=price - 0.01,
            yes_ask=price + 0.01,
            last_updated=observed,
        )
        for oid, price in enumerate(
            (0.35, 0.25, 0.20, 0.12, 0.08)[:supported_count], start=2
        )
    ]
    supported[0].current_american_odds = 186
    supported[0].probability_change_24h = 0.02
    market = _market([unsupported, *supported], name="National Club Championship Winner")

    with freeze_time(observed):
        detail = await _DetailRouteHarness._route_detail(monkeypatch, market)
        listing = await futures.list_futures_markets(
            sport=None, status="open", source=None, db=_ListSession(market)
        )

    assert detail["prices_withheld"] == 1
    detail_rows = {row["id"]: row for row in detail["outcomes"]}
    blank = detail_rows[unsupported.id]
    assert blank["probability"] is None
    assert blank["american_odds"] is None
    assert blank["probability_change_24h"] is None
    assert all(detail_rows[outcome.id]["probability"] is not None for outcome in supported)

    (summary,) = listing["markets"]
    expected = [
        (
            outcome.id,
            outcome.current_probability,
            outcome.current_american_odds,
            outcome.probability_change_24h,
        )
        for outcome in supported
    ]
    if supported_count == 4:
        expected.append((unsupported.id, None, None, None))
    assert [
        (row["id"], row["probability"], row["american_odds"], row["movement"])
        for row in summary["top_outcomes"]
    ] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("other_price", [0.35, None])
async def test_list_uses_the_dated_trade_price_and_observation(monkeypatch, other_price):
    observed = datetime(2026, 12, 9, 15, tzinfo=timezone.utc)
    executed = observed - timedelta(hours=4)
    traded = _outcome(
        1, "Oak Harbor", 0.91, yes_bid=0.08, yes_ask=0.94, last_updated=observed
    )
    traded.current_american_odds = -1011
    traded.probability_change_24h = 0.68
    other = _outcome(
        2, "Red Hills", other_price, yes_bid=None, yes_ask=None, last_updated=observed
    )
    unpriced = _outcome(
        3, "Pine Valley", None, yes_bid=None, yes_ask=None, last_updated=observed
    )
    market = _market(
        [traded, other, unpriced], source="polymarket", name="National Club Cup Winner"
    )
    screen = MarketPriceScreen(
        trades={traded.id: VenuePoint(executed, 0.23, tier=TRADE_EXECUTION_TIER)}
    )
    batch_screen = AsyncMock(return_value={market.id: screen})
    monkeypatch.setattr(futures, "withheld_price_outcome_ids_for_markets", batch_screen)
    monkeypatch.setattr(
        futures, "_withheld_price_outcome_ids", AsyncMock(return_value=screen)
    )
    list_db = _ListSession(market)

    with freeze_time(observed):
        detail = await _DetailRouteHarness._route_detail(monkeypatch, market)
        listing = await futures.list_futures_markets(
            sport=None, status="open", source=None, db=list_db
        )

    batch_screen.assert_awaited_once_with(list_db, [market])
    detail_row = next(row for row in detail["outcomes"] if row["id"] == traded.id)
    (summary,) = listing["markets"]
    top = summary["top_outcomes"]
    traded_row = next(row for row in top if row["id"] == traded.id)
    assert detail_row["probability"] == traded_row["probability"] == 0.23
    assert top[0]["id"] == (traded.id if other_price is None else other.id)
    for row in (detail_row, traded_row):
        reading = row["source_mark"]["sources"][0]
        assert datetime.fromisoformat(reading["observed_at"]) == executed
    assert traded_row["american_odds"] is None
    assert traded_row["movement"] is None
    assert traded.current_probability == 0.91
