"""#8022: once the venue's winner is recorded, no page or card calls the market live.

A nominee market printed 99%, a resolve date a year away and "Prices update every 1-2
hours" above its own row reading "Won", because the stored status was still open.
One decision, `served_market_status`, now answers for the page and for the cards.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timezone

import pytest

from app.routes import events, futures
from app.utils.futures_liveness import served_market_status
from tests.test_futures_page_and_chart_withheld_parity_14017 import _market, _outcome

SEEN = datetime(2020, 6, 3, tzinfo=timezone.utc)


def _leg(oid, name, price, won=None, source=None):
    leg = _outcome(oid, name, price, yes_bid=None, yes_ask=None, last_updated=SEEN)
    leg.is_winner = won
    leg.resolution_source = source
    return leg


def _decided(**overrides):
    market = _market(
        [
            _leg(1, "River Stone", 0.99, True, "api_settlement"),
            _leg(2, "Hill Meadow", 0.01, False, "api_settlement"),
        ],
        source="kalshi",
        name="Town council nominee?",
    )
    market.status = "open"
    market.mutually_exclusive = True
    market.event_id = None
    market.market_metadata = None
    market.hook_description = "The town votes next week."
    market.market_tier = 3
    for key, value in overrides.items():
        setattr(market, key, value)
    return market


def _legs(*legs):
    return [_leg(i, f"Name {i}", 0.5, *leg) for i, leg in enumerate(legs, start=1)]


VENUE = "api_settlement"


class TestTheOneDecision:
    def test_the_venues_winner_on_a_one_winner_market_ends_it(self):
        assert served_market_status(_decided()) == "resolved"
        # Our own other legs need no grade for that to be true.
        legs = _legs((True, VENUE), (None, None))
        assert served_market_status(_decided(outcomes=legs)) == "resolved"

    @pytest.mark.parametrize(
        "difference",
        [
            {"mutually_exclusive": False},
            {"mutually_exclusive": None},
            {"market_metadata": {"shape": {"expected_winners": 2}}},
            {"event_id": 7},
            {"outcomes": _legs((True, "clean_resolution"), (False, VENUE))},
            {"outcomes": _legs((True, None), (False, None))},
            {"outcomes": _legs((True, VENUE), (True, VENUE))},
            {"outcomes": _legs((False, VENUE), (False, VENUE))},
            {"outcomes": []},
        ],
        ids=[
            "independent legs trade on",
            "exclusivity unknown",
            "two can win",
            "a game decides its own markets",
            "a winner read off a price",
            "a winner nobody signed",
            "two winners contradict",
            "losses only",
            "no options",
        ],
    )
    def test_one_difference_keeps_the_stored_word(self, difference):
        assert served_market_status(_decided(**difference)) == "open"

    @pytest.mark.parametrize("status", ["resolved", "withdrawn", None])
    def test_a_status_that_is_not_open_is_never_rewritten(self, status):
        assert served_market_status(_decided(status=status)) == status


class TestEverySurfaceAsksIt:
    @pytest.mark.parametrize(
        ("exclusive", "said"), [(True, "resolved"), (False, "open")]
    )
    def test_the_page_the_list_card_and_the_search_card_agree(self, exclusive, said):
        market = _decided(mutually_exclusive=exclusive)
        page = futures._format_market_detail(market)
        assert page["status"] == said
        assert futures._format_market_summary(market)["status"] == said
        assert events._format_futures_for_search(market)["status"] == said
        if said == "resolved":
            winner = next(o for o in page["outcomes"] if o["name"] == "River Stone")
            assert winner["is_winner"] is True
            assert page["hook_description"] is None, "written while it was open"

    def test_the_group_page_asks_it_too(self):
        assert '"status": served_market_status(m)' in inspect.getsource(
            futures.get_group
        )
