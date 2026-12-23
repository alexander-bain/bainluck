"""#13872: two snow markets with different rules say so in their titles.

One counts a trace of snow and the other needs a tenth of an inch, so their numbers
for the same city differ. The titles read as if they asked the same thing.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.routes import events, futures
from app.utils.market_display_name import (
    NYC_SNOW_ANY_TRACE_ID,
    SNOW_BY_CITY_TENTH_INCH_ID,
    clean_market_display_name,
    futures_reader_name,
)
from tests import test_futures_browse_faceted_withhold_6993 as browse
from tests.test_a_recorded_winner_settles_the_served_market_8022 import _decided

SNOW = [
    (NYC_SNOW_ANY_TRACE_ID, "kalshi", "Will it snow in NYC?", "even a trace"),
    (
        SNOW_BY_CITY_TENTH_INCH_ID,
        "polymarket",
        "Where will it snow?",
        "at least 0.1 inch",
    ),
]


@pytest.mark.parametrize("market_id, source, stored, rule", SNOW)
def test_the_page_the_list_and_search_all_name_the_rule(
    market_id, source, stored, rule
):
    market = _decided(id=market_id, source=source, name=stored)
    served = [
        futures._format_market_detail(market)["name"],
        futures._format_market_summary(market)["name"],
        events._format_futures_for_search(market, [], set())["name"],
    ]
    assert len(set(served)) == 1
    # A phone list cuts a title after about 47 letters.
    assert 0 < served[0].index(rule) < 47 - len(rule)
    assert clean_market_display_name(served[0]) == served[0]


@pytest.mark.parametrize("read", [browse._browse, browse._faceted])
async def test_the_category_lists_name_the_rule_too(monkeypatch, read):
    monkeypatch.setattr(browse, "MARKET_ID", NYC_SNOW_ANY_TRACE_ID)
    item = await read(monkeypatch, set())
    assert "even a trace" in item["name"]


def test_the_same_number_at_another_source_keeps_its_own_name():
    other = SimpleNamespace(id=NYC_SNOW_ANY_TRACE_ID, source="polymarket", name="Rain?")
    assert futures_reader_name(other) == "Rain?"
