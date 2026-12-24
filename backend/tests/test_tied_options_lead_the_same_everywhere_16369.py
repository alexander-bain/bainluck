"""#16369: when two options are tied for first, every surface leads with the same one.

Options at one price share a rank on purpose, and the database hands tied rows back in any
order. The two feed builders, the feed trace, the market page and the entertainment page
sorted by chance alone, so the option a card led with could change between two loads, and a
hook written about one tied option was hidden whenever the card picked the other. All of
them now sort ties by option id, the order the hook writer reads them in (its own test runs
on Postgres, in the integration file for the enrichment writers).

Every market, town and hook here is made up.
"""

from __future__ import annotations

import random
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.routes.entertainment import _market_row
from app.routes.feed import (
    _score_futures,
    _score_sports_mode_futures,
    _top_outcomes_for_trace,
)
from app.routes.futures import _format_market_detail
from app.utils.hook_staleness import (
    CURRENT_HOOK_POLICY_VERSION,
    HOOK_POLICY_METADATA_KEY,
    HOOK_PROB_METADATA_KEY,
)
from app.utils.outcome_display import chance_order_key
from app.utils.personalization import PersonalizationContext
from app.utils.principal_independent_cache import clear_shared_builds
from tests.test_card_and_page_share_the_withheld_set_7632 import (
    _sports_db,
    _SportsBoard,
    _SportsLeg,
)
from tests.test_feed_score_futures_resilience import _Market, _mock_db, _Outcome
from tests.test_futures_detail_drops_the_grid_out_division_11493 import _board, _outcome

BOARD = 990369
NAME = "Who wins the Harbor Cup?"
HOOK = "Northpier hosts the Harbor Cup final."
#: (id, name, chance). Three towns are tied for first; the lowest id is Northpier.
TOWNS = [
    (990003, "Northpier", 0.28),
    (990007, "Eastvale", 0.28),
    (990012, "Oakmont", 0.28),
    (990001, "Riverton", 0.09),
    (990005, "Westbrook", 0.07),
]
EXPECTED = ["Northpier", "Eastvale", "Oakmont", "Riverton", "Westbrook"]
ARRIVALS = 40


def _arrivals():
    towns, rng = list(TOWNS), random.Random(16369)
    for _ in range(ARRIVALS):
        rng.shuffle(towns)
        yield list(towns)


def _with_hook(market):
    """The hook writer's stored fields for a hook about Northpier."""
    market.id, market.name = BOARD, NAME
    market.hook_description = HOOK
    market.hook_generated_at = datetime.now(timezone.utc)
    market.hook_leader_at_generation = "Northpier"
    market.market_metadata = {
        HOOK_POLICY_METADATA_KEY: CURRENT_HOOK_POLICY_VERSION,
        HOOK_PROB_METADATA_KEY: 0.28,
    }
    return market


def _discover_market(towns):
    market = _Market(BOARD)
    market.outcomes = [_Outcome(i, n, p) for i, n, p in towns]
    return _with_hook(market)


def _sports_market(towns):
    market = _SportsBoard(BOARD, NAME, [_SportsLeg(i, n, p) for i, n, p in towns])
    market.canonical_market_key = None
    return _with_hook(market)


async def _serve(builder, db):
    # Discover keeps one copy of a market for two minutes; each load here reads its own rows.
    clear_shared_builds()
    none = AsyncMock(return_value={})
    with (
        patch(
            "app.routes.feed._external_curator_recall_market_ids",
            new=AsyncMock(return_value=[]),
        ),
        patch("app.routes.feed._get_canonical_source_counts", new=none),
        patch("app.routes.feed._team_names_by_id", new=none),
        patch("app.routes.feed.withheld_price_outcome_ids_for_markets", new=none),
        patch("app.routes.feed.out_legs_by_market", new=none),
        patch("app.routes.feed.graded_out_leg_ids_by_market", new=none),
        patch(
            "app.tasks.redis_state.get_async_redis_client",
            side_effect=Exception("no redis in test"),
        ),
    ):
        items = await builder(
            db, datetime.now(timezone.utc), None, PersonalizationContext()
        )
    (card,) = [i for i in items if i["type"] == "futures" and i["data"]["id"] == BOARD]
    return card["data"]


async def _assert_every_arrival_serves_one_card(builder, db_of, market_of):
    served = [await _serve(builder, db_of([market_of(t)])) for t in _arrivals()]
    leaders = {data["top_outcomes"][0]["name"] for data in served}
    assert leaders == {"Northpier"}, f"the leader depends on row order: {leaders}"
    assert {tuple(o["name"] for o in data["top_outcomes"]) for data in served} == {
        tuple(EXPECTED[: len(served[0]["top_outcomes"])])
    }
    hooks = [data["hook_description"] for data in served]
    assert hooks == [HOOK] * ARRIVALS, f"{hooks.count(None)} of {ARRIVALS} hid the hook"


@pytest.mark.asyncio
async def test_discover_card_leads_with_the_same_tied_option_and_keeps_its_hook():
    await _assert_every_arrival_serves_one_card(
        _score_futures, _mock_db, _discover_market
    )


@pytest.mark.asyncio
async def test_sports_feed_card_leads_with_the_same_tied_option_and_keeps_its_hook():
    await _assert_every_arrival_serves_one_card(
        _score_sports_mode_futures, _sports_db, _sports_market
    )


def test_feed_trace_names_the_leader_the_card_shows():
    for towns in _arrivals():
        rows, leader, chance = _top_outcomes_for_trace(_discover_market(towns))
        assert ([r["name"] for r in rows], leader, chance) == (
            EXPECTED,
            "Northpier",
            0.28,
        )


def test_market_page_lists_tied_options_in_one_order_and_keeps_its_hook():
    for towns in _arrivals():
        market = _with_hook(_board(key=None))
        market.outcomes = [_outcome(i, n, p, None, None) for i, n, p in towns]
        detail = _format_market_detail(market, [], set())
        assert [o["name"] for o in detail["outcomes"]] == EXPECTED
        assert detail["hook_description"] == HOOK


def test_a_settled_board_keeps_its_tied_rows_in_the_order_they_came_in():
    """#698 and #2077 pin this: a settled board prints results, so nothing moves there."""
    orders = set()
    for towns in _arrivals():
        market = _with_hook(_board(key=None))
        market.status = "resolved"
        market.outcomes = [_outcome(i, n, p, None, None) for i, n, p in towns]
        served = [
            o["name"] for o in _format_market_detail(market, [], set())["outcomes"]
        ]
        assert served == [n for _, n, _ in sorted(towns, key=lambda t: -t[2])]
        orders.add(tuple(served))
    assert len(orders) > 1


def test_entertainment_row_lists_tied_options_in_one_order_and_keeps_its_hook():
    for towns in _arrivals():
        row = _market_row(_discover_market(towns), max_outcomes=5)
        assert [o["name"] for o in row["top_outcomes"]] == EXPECTED
        assert row["hook"] == HOOK


def test_the_key_puts_chance_before_id_and_a_missing_price_last():
    options = [
        SimpleNamespace(id=1, current_probability=None),
        SimpleNamespace(id=2, current_probability=0.1),
        SimpleNamespace(id=9, current_probability=0.6),
        SimpleNamespace(id=4, current_probability=0.1),
        SimpleNamespace(id=3, current_probability=0.0),
    ]
    assert [o.id for o in sorted(options, key=chance_order_key)] == [9, 2, 4, 1, 3]
    # A reduced fixture with no id keeps the order it came in.
    bare = [SimpleNamespace(name=n, current_probability=0.5) for n in "ba"]
    assert [o.name for o in sorted(bare, key=chance_order_key)] == ["b", "a"]
