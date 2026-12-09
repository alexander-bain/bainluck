"""O5: the futures list fills its top five with prices the detail page supports."""

from datetime import datetime, timezone

import pytest

from app.routes import futures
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
