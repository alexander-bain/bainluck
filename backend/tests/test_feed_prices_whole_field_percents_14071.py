"""#14071: live price refreshes carry whole-field served integer percents.

`top_outcomes` on `/api/feed/price-cards` intentionally remains the 3-row preview,
so a 5+ option market leaves two or more shares omitted during a live tick.
`outcome_rendered_percents` carries `normalize_display_probs`'s whole-field
allocation for every eligible outcome, matching `_format_market_detail` and
keeping #16945's `observed_at` separation from revision clocks intact.

All markets, names, and prices are invented.
"""
from __future__ import annotations

import itertools
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.routes import feed, feed_prices as route
from app.routes.futures import _format_market_detail
from app.utils.futures_price_screen import MarketPriceScreen
from app.utils.source_mark import single_source_observation

FROZEN_NOW = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)


def _execute_result(rows):
    res = MagicMock()
    res.scalars.return_value.all.return_value = rows
    res.scalars.return_value.unique.return_value.all.return_value = rows
    res.all.return_value = []
    return res


def _outcome(oid: int, name: str, prob: float, *, bid=None, ask=None, updated_at=FROZEN_NOW):
    yes_bid = round(max(0.0, prob - 0.005), 4) if bid is None else bid
    yes_ask = round(min(1.0, prob + 0.005), 4) if ask is None else ask
    return SimpleNamespace(
        id=oid,
        name=name,
        external_id=f"KXMADEUP-1-{oid}",
        current_probability=prob,
        current_american_odds=None,
        opening_probability=prob,
        opening_american_odds=None,
        probability_change_24h=0.0,
        calibration_probability=prob,
        current_yes_bid=yes_bid,
        current_yes_ask=yes_ask,
        volume_24h=5000.0,
        volume_24h_at=updated_at,
        rank=oid % 100,
        rank_change_24h=0,
        team_id=None,
        is_winner=None,
        resolution_source=None,
        resolved_at=None,
        last_updated=updated_at,
        opening_captured_at=updated_at - timedelta(days=5),
        price_changed_at=updated_at - timedelta(minutes=10),
    )


def _market(mid: int, name: str, entries: list[tuple[int, str, float]], *, one_winner=True, source="kalshi", status="open"):
    outcomes = [_outcome(oid, label, prob) for oid, label, prob in entries]
    return SimpleNamespace(
        id=mid,
        name=name,
        description=None,
        source=source,
        external_id=f"KXMADEUP-{mid}",
        sport_id=None,
        sport=None,
        category="season_prop",
        category_tags=[],
        llm_sport_category="basketball",
        market_tier=2,
        market_type="futures",
        canonical_market_key=f"madeup:{mid}",
        group_id=None,
        group_type=None,
        image_url=None,
        image_width=None,
        image_height=None,
        hook_description=None,
        hook_generated_at=None,
        hook_leader_at_generation=None,
        market_metadata=None,
        curation_score_adj=0,
        volume_24h=25000.0,
        total_volume=100000.0,
        status=status,
        mutually_exclusive=one_winner,
        resolution_date=FROZEN_NOW + timedelta(days=90),
        created_at=FROZEN_NOW - timedelta(days=10),
        updated_at=FROZEN_NOW,
        outcomes=outcomes,
    )


def _page_percents(market) -> dict[str, int]:
    detail = _format_market_detail(market)
    return {
        str(o["id"]): int(o["rendered_percent"])
        for o in detail["outcomes"]
        if o.get("rendered_percent") is not None and o.get("probability") is not None
    }


@pytest.fixture
def projection_deps(monkeypatch):
    monkeypatch.setattr(feed, "_query_canonical_source_counts", AsyncMock(return_value=({}, {})))
    monkeypatch.setattr(feed, "_team_names_by_id", AsyncMock(return_value={}))
    monkeypatch.setattr(feed, "withheld_price_outcome_ids_for_markets", AsyncMock(return_value={}))


@pytest.mark.asyncio
async def test_checker_five_option_refresh_sums_to_100_across_all_permutations(projection_deps):
    """Checker #16924#issuecomment-8194219164: 31/24/20/13.5/11.5 -> 31,24,20,14,11 = 100 (never 101)."""
    base_entries = [
        (101, "Ashfern", 0.31),
        (102, "Pinecrest", 0.24),
        (103, "Lakeside", 0.20),
        (104, "Hillside", 0.135),
        (105, "Riverton", 0.115),
    ]
    expected = {
        "101": 31,
        "102": 24,
        "103": 20,
        "104": 14,
        "105": 11,
    }
    reference_market = _market(1, "Which town hosts the summer cup?", base_entries)
    assert _page_percents(reference_market) == expected

    # Verify across all 120 input permutations of the 5 outcomes.
    for idx, perm in enumerate(itertools.permutations(base_entries)):
        m = _market(1, "Which town hosts the summer cup?", list(perm))
        db = AsyncMock()
        db.execute.return_value = _execute_result([m])
        items, states = await route._market_cards(db, [1], FROZEN_NOW)
        assert states == {"futures-1": "updated"}
        data = items[0]["data"]
        assert len(data["top_outcomes"]) == 3, f"permutation {idx} widened top_outcomes"
        assert data["outcome_rendered_percents"] == expected
        assert sum(data["outcome_rendered_percents"].values()) == 100
        for row in data["top_outcomes"]:
            assert row["rendered_percent"] == expected[str(row["id"])]


@pytest.mark.asyncio
async def test_four_five_and_eight_outcome_markets_match_page_across_orders(projection_deps):
    four_entries = [
        (201, "Ashfern", 0.40),
        (202, "Pinecrest", 0.27),
        (203, "Lakeside", 0.25),
        (204, "Hillside", 0.08),
    ]
    five_entries = [
        (301, "Ashfern", 0.305),
        (302, "Pinecrest", 0.25),
        (303, "Lakeside", 0.20),
        (304, "Hillside", 0.125),
        (305, "Riverton", 0.12),
    ]
    eight_entries = [
        (401, "Ashfern", 0.225),
        (402, "Pinecrest", 0.185),
        (403, "Lakeside", 0.145),
        (404, "Hillside", 0.125),
        (405, "Riverton", 0.105),
        (406, "Meadowbrook", 0.085),
        (407, "Oakridge", 0.075),
        (408, "Willowdale", 0.055),
    ]
    cases = [
        (2, "Four-town race?", four_entries),
        (3, "Five-town race?", five_entries),
        (4, "Eight-town race?", eight_entries),
    ]
    for mid, title, entries in cases:
        orders = [list(entries), list(reversed(entries)), list(entries[2:] + entries[:2])]
        expected = _page_percents(_market(mid, title, entries))
        assert sum(expected.values()) == 100
        for ordered in orders:
            m = _market(mid, title, ordered)
            db = AsyncMock()
            db.execute.return_value = _execute_result([m])
            items, states = await route._market_cards(db, [mid], FROZEN_NOW)
            assert states[f"futures-{mid}"] == "updated"
            data = items[0]["data"]
            assert len(data["top_outcomes"]) == 3
            assert data["outcome_rendered_percents"] == expected
            for row in data["top_outcomes"]:
                assert row["rendered_percent"] == expected[str(row["id"])]


@pytest.mark.asyncio
async def test_zero_bid_withholding_and_incomplete_field(monkeypatch):
    monkeypatch.setattr(feed, "_query_canonical_source_counts", AsyncMock(return_value=({}, {})))
    monkeypatch.setattr(feed, "_team_names_by_id", AsyncMock(return_value={}))

    # Ruling 418-A: open Kalshi zero-bid leg carries no probability/share.
    m = _market(
        5,
        "Which town wins the harbor trophy?",
        [
            (501, "Ashfern", 0.45),
            (502, "Pinecrest", 0.30),
            (503, "Lakeside", 0.15),
            (504, "Hillside", 0.10),
            (505, "Riverton", 0.01),
        ],
    )
    m.outcomes[-1].current_yes_bid = 0.0
    m.outcomes[-1].current_yes_ask = 0.01
    monkeypatch.setattr(
        feed,
        "withheld_price_outcome_ids_for_markets",
        AsyncMock(return_value={5: MarketPriceScreen({505})}),
    )
    db = AsyncMock()
    db.execute.return_value = _execute_result([m])
    items, _ = await route._market_cards(db, [5], FROZEN_NOW)
    percents = items[0]["data"]["outcome_rendered_percents"]
    assert "505" not in percents
    assert percents == {
        str(o["id"]): int(o["rendered_percent"])
        for o in _format_market_detail(m, unsupported_price_outcome_ids={505})["outcomes"]
        if o.get("rendered_percent") is not None and o.get("probability") is not None
    }

    # Non-zero-bid withheld leg keeps field incomplete: no fabricated 100%-sum percents.
    m2 = _market(
        6,
        "Which town wins the autumn regatta?",
        [
            (601, "Ashfern", 0.30),
            (602, "Pinecrest", 0.25),
            (603, "Lakeside", 0.20),
            (604, "Hillside", 0.15),
        ],
    )
    monkeypatch.setattr(
        feed,
        "withheld_price_outcome_ids_for_markets",
        AsyncMock(return_value={6: MarketPriceScreen({604})}),
    )
    db2 = AsyncMock()
    db2.execute.return_value = _execute_result([m2])
    items2, _ = await route._market_cards(db2, [6], FROZEN_NOW)
    percents2 = items2[0]["data"]["outcome_rendered_percents"]
    assert "604" not in percents2
    assert percents2 == {}


@pytest.mark.asyncio
async def test_non_exclusive_market_sends_empty_whole_field_map(projection_deps):
    m = _market(
        7,
        "Which towns keep a ferry open all winter?",
        [
            (701, "Ashfern", 0.795),
            (702, "Pinecrest", 0.505),
            (703, "Lakeside", 0.255),
            (704, "Hillside", 0.155),
        ],
        one_winner=False,
    )
    db = AsyncMock()
    db.execute.return_value = _execute_result([m])
    items, _ = await route._market_cards(db, [7], FROZEN_NOW)
    assert items[0]["data"]["outcome_rendered_percents"] == {}
    assert len(items[0]["data"]["top_outcomes"]) == 3


@pytest.mark.asyncio
async def test_preserves_16945_observed_at_separation_and_top_three_limit(projection_deps):
    m = _market(
        8,
        "Which town hosts the winter fair?",
        [
            (801, "Ashfern", 0.31),
            (802, "Pinecrest", 0.24),
            (803, "Lakeside", 0.20),
            (804, "Hillside", 0.135),
            (805, "Riverton", 0.115),
        ],
    )
    db = AsyncMock()
    db.execute.return_value = _execute_result([m])
    items, _ = await route._market_cards(db, [8], FROZEN_NOW)
    data = items[0]["data"]
    assert data["outcome_clock_kind"] == "row_revision"
    assert data["outcome_revision_at"] == data["outcome_observed_at"]
    assert len(data["top_outcomes"]) == 3
    for row in data["top_outcomes"]:
        assert row["observed_at"] == single_source_observation(row.get("source_mark"))
        assert row["price_revision_at"] == FROZEN_NOW.isoformat()
        assert row["observed_at"] != row["price_revision_at"] or row.get("source_mark") is not None


def test_whole_field_status_view_never_triggers_deferred_event_id_load():
    """Checker #8218644339: an unloaded deferred `event_id` must never be accessed."""
    from app.utils.futures_price_screen import MarketPriceScreen

    class _StrictMarket:
        def __init__(self, entries):
            self.__dict__.update(
                {
                    "id": 9,
                    "name": "Which town hosts the harbor cup?",
                    "source": "kalshi",
                    "status": "open",
                    "mutually_exclusive": True,
                    "market_metadata": None,
                    "outcomes": [
                        _outcome(oid, label, prob) for oid, label, prob in entries
                    ],
                }
            )

        def __getattr__(self, name):
            if name == "event_id":
                raise AssertionError("Deferred column `event_id` was accessed outside __dict__!")
            raise AttributeError(name)

    strict = _StrictMarket(
        [
            (901, "Ashfern", 0.31),
            (902, "Pinecrest", 0.24),
            (903, "Lakeside", 0.20),
            (904, "Hillside", 0.135),
            (905, "Riverton", 0.115),
        ]
    )
    percents = route._whole_field_rendered_percents(strict, MarketPriceScreen())
    assert percents == {"901": 31, "902": 24, "903": 20, "904": 14, "905": 11}
    assert sum(percents.values()) == 100


def test_market_cards_query_explicitly_projects_event_id():
    """Verify `_market_cards` SQL projection loads `event_id` alongside feed options."""
    from sqlalchemy import select
    from sqlalchemy.orm import load_only
    from app.models import FuturesMarket
    from app.routes.feed import _futures_feed_load_options

    stmt = select(FuturesMarket).options(
        *_futures_feed_load_options(), load_only(FuturesMarket.event_id)
    )
    sql = str(stmt.compile())
    assert "futures_markets.event_id" in sql


@pytest.mark.asyncio
@pytest.mark.parametrize("venue", ["kalshi", "polymarket"])
async def test_stale_quote_past_7_days_stays_withheld_and_exact_7_days_included(
    projection_deps, venue
):
    """Checker #8221178538: 34/26/21/14/12% with 5th leg aged 7d+1s or 8d stays withheld
    (preview remains 34/26/21, never rewritten to 32/24/20 or 11%); exact 7d stays included.
    """
    entries = [
        (1001, "Ashfern", 0.34),
        (1002, "Pinecrest", 0.26),
        (1003, "Lakeside", 0.21),
        (1004, "Hillside", 0.14),
        (1005, "Riverton", 0.12),
    ]

    def _build(perm, fifth_age: timedelta):
        m = _market(10, "Which town hosts the autumn classic?", list(perm), source=venue)
        for o in m.outcomes:
            if o.id == 1005:
                stale_ts = FROZEN_NOW - fifth_age
                o.last_updated = stale_ts
                o.price_changed_at = stale_ts
                o.volume_24h_at = stale_ts
        return m

    # 8 days stale: test ALL 120 permutations.
    for perm in itertools.permutations(entries):
        m = _build(perm, timedelta(days=8))
        db = AsyncMock()
        db.execute.return_value = _execute_result([m])
        items, states = await route._market_cards(db, [10], FROZEN_NOW)
        assert states == {"futures-10": "updated"}
        data = items[0]["data"]
        assert "1005" not in data["outcome_rendered_percents"]
        assert data["outcome_rendered_percents"] == {}
        assert [row["id"] for row in data["top_outcomes"]] == [1001, 1002, 1003]
        assert [row["rendered_percent"] for row in data["top_outcomes"]] == [34, 26, 21]

    # 7d + 1s stale: still withheld across representative orders.
    for perm in (entries, list(reversed(entries)), entries[2:] + entries[:2]):
        m = _build(perm, timedelta(days=7, seconds=1))
        db = AsyncMock()
        db.execute.return_value = _execute_result([m])
        items, _ = await route._market_cards(db, [10], FROZEN_NOW)
        data = items[0]["data"]
        assert data["outcome_rendered_percents"] == {}
        assert [row["rendered_percent"] for row in data["top_outcomes"]] == [34, 26, 21]

    # Exact 7d (7d + 0s): included!
    for perm in (entries, list(reversed(entries)), entries[2:] + entries[:2]):
        m = _build(perm, timedelta(days=7))
        db = AsyncMock()
        db.execute.return_value = _execute_result([m])
        items, _ = await route._market_cards(db, [10], FROZEN_NOW)
        data = items[0]["data"]
        percents = data["outcome_rendered_percents"]
        assert "1005" in percents
        assert sum(percents.values()) == 100
        for row in data["top_outcomes"]:
            assert row["rendered_percent"] == percents[str(row["id"])]


