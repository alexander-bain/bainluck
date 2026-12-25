"""#13873: an old trade on a wide, quiet book is dated by its own day.

One coach's exit read 91% in one market and 27% in another, both stamped minutes ago.
The book ran from 24 to 91 with no trade in a day, so each number was an old trade.
The number stays on its page, under the day it was set.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.routes import futures
from tests.test_futures_page_and_chart_withheld_parity_14017 import _market, _outcome

SEEN = datetime(2020, 6, 13, 9, 0, tzinfo=timezone.utc)
SET = SEEN - timedelta(days=9)


def _page(source="kalshi", status="open", **leg):
    row = _outcome(
        1,
        "River Stone",
        leg.pop("price", 0.27),
        yes_bid=leg.pop("bid", 0.24),
        yes_ask=leg.pop("ask", 0.91),
        last_updated=SEEN,
        price_changed_at=leg.pop("since", SET),
        resolution_source=leg.pop("graded", None),
    )
    row.volume_24h = leg.pop("volume", 0)
    row.volume_24h_at = leg.pop("volume_read", SEEN)
    assert not leg
    market = _market([row], source=source, name="Who will leave first?")
    market.status = status
    market.event_id = None
    (served,) = futures._format_market_detail(market)["outcomes"]
    return served["probability"], served["last_updated"]


def test_the_number_stays_and_carries_the_day_it_was_set():
    assert _page() == (0.27, SET.isoformat())


@pytest.mark.parametrize(
    "difference",
    [
        {"bid": 0.24, "ask": 0.73},
        {"bid": None},
        {"volume": 3},
        {"volume": None},
        {"volume_read": SEEN - timedelta(hours=1)},
        {"since": None},
        {"source": "polymarket"},
    ],
    ids=[
        "sides under 50 points apart",
        "a side never read",
        "traded today",
        "trading never read",
        "an older reading of the trading",
        "no recorded change",
        "another source's book",
    ],
)
def test_one_difference_keeps_the_rows_own_date(difference):
    _price, dated = _page(**difference)
    assert dated == SEEN.isoformat()
