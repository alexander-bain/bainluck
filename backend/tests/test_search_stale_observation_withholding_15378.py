"""#15378 Faults 1 & 2: search applies ``stale_observation_keys`` and keeps no-number open rows.

Specimens use made-up titles, option names, and numbers strictly — zero text
or probabilities from production market 70239553 appear anywhere in this file.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import app.routes.events as events_module
from app.routes.events import (
    _batch_search_withheld_prices,
    _build_search_top_outcomes,
    _format_futures_for_search,
    _futures_card_has_no_answer,
    _search_open_market_has_no_recent_probability,
    _search_withheld_price_ids,
)
from app.routes.futures import get_futures_market


def _outcome(
    oid: int,
    name: str,
    prob: float | None,
    *,
    last_updated: datetime,
    bid: float | None = 0.25,
    ask: float | None = 0.35,
    resolution_source: str | None = None,
    is_winner: bool = False,
):
    return SimpleNamespace(
        id=oid,
        external_id=f"ext-{oid}",
        name=name,
        current_probability=prob,
        current_yes_bid=bid,
        current_yes_ask=ask,
        current_american_odds=None,
        probability_change_24h=None,
        opening_probability=None,
        rank=oid,
        is_winner=is_winner,
        resolution_source=resolution_source,
        last_updated=last_updated,
        price_changed_at=last_updated,
    )


def _open_stale_with_settled_losers_market(*, now: datetime) -> SimpleNamespace:
    stale_ts = now - timedelta(days=25)
    fresh_ts = now - timedelta(days=1)
    earlier_settled_ts = now - timedelta(days=2)

    outcomes = [
        _outcome(9001, "Alpha Song", 0.30, last_updated=stale_ts, bid=0.02, ask=0.95),
        _outcome(9002, "Bravo Song", 0.25, last_updated=stale_ts, bid=0.02, ask=0.95),
        _outcome(9003, "Charlie Song", 0.20, last_updated=stale_ts, bid=0.02, ask=0.95),
        _outcome(9004, "Delta Song", 0.15, last_updated=stale_ts, bid=0.02, ask=0.95),
        _outcome(
            9005,
            "Echo Song",
            0.0,
            last_updated=fresh_ts,
            bid=0.0,
            ask=0.01,
            resolution_source="api_settlement",
        ),
        _outcome(
            9006,
            "Foxtrot Song",
            0.0,
            last_updated=fresh_ts,
            bid=0.0,
            ask=0.01,
            resolution_source="api_settlement",
        ),
        _outcome(
            9007,
            "Golf Song",
            None,
            last_updated=earlier_settled_ts,
            bid=None,
            ask=None,
            resolution_source="api_settlement",
        ),
        _outcome(
            9008,
            "Hotel Song",
            None,
            last_updated=earlier_settled_ts,
            bid=None,
            ask=None,
            resolution_source="api_settlement",
        ),
        _outcome(
            9009,
            "India Song",
            None,
            last_updated=earlier_settled_ts,
            bid=None,
            ask=None,
            resolution_source="api_settlement",
        ),
        _outcome(
            9010,
            "Juliet Song",
            None,
            last_updated=earlier_settled_ts,
            bid=None,
            ask=None,
            resolution_source="api_settlement",
        ),
    ]
    return SimpleNamespace(
        id=990001,
        name="Harbor Awards Song of the Year",
        source="kalshi",
        external_id="KXHARBORSONG-27",
        canonical_market_key=None,
        category="entertainment",
        llm_sport_category="entertainment",
        market_tier=3,
        market_type="field",
        status="open",
        mutually_exclusive=True,
        resolution_date=now + timedelta(days=45),
        updated_at=fresh_ts,
        created_at=now - timedelta(days=90),
        sport_id=None,
        sport=None,
        group_id=None,
        group_type=None,
        event_id=None,
        market_tags=[],
        hook_description=None,
        outcomes=outcomes,
    )


class _FleetDB:
    def __init__(self, fleet_stamp: datetime):
        self.fleet_stamp = fleet_stamp

    async def execute(self, _stmt):
        return SimpleNamespace(scalar_one_or_none=lambda: self.fleet_stamp)

    async def begin_nested(self):
        return SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())


@pytest.mark.asyncio
async def test_search_withholds_stale_open_outcomes_in_single_and_batch(monkeypatch):
    now = datetime.now(timezone.utc)
    market = _open_stale_with_settled_losers_market(now=now)
    db = _FleetDB(now)

    async def _no_other_arms(_db, _m):
        return set()

    with monkeypatch.context() as mp:
        mp.setattr(events_module, "_withheld_price_outcome_ids", _no_other_arms)
        single_withheld = await _search_withheld_price_ids(db, market)

    async def _no_batch_arms(_db, _markets):
        return {}

    import app.utils.futures_price_screen as screen_mod

    monkeypatch.setattr(
        screen_mod, "withheld_price_outcome_ids_for_markets", _no_batch_arms
    )
    batch_withheld = (await _batch_search_withheld_prices(db, [market]))[market.id]

    assert {9001, 9002, 9003, 9004} <= set(single_withheld)
    assert {9001, 9002, 9003, 9004} <= set(batch_withheld)
    assert 9005 not in single_withheld
    assert 9006 not in single_withheld


@pytest.mark.asyncio
async def test_open_stale_market_stays_in_search_with_no_numbers_and_honest_flag(
    monkeypatch,
):
    now = datetime.now(timezone.utc)
    market = _open_stale_with_settled_losers_market(now=now)
    db = _FleetDB(now)

    async def _no_other_arms(_db, _m):
        return set()

    monkeypatch.setattr(events_module, "_withheld_price_outcome_ids", _no_other_arms)
    withheld = await _search_withheld_price_ids(db, market)

    assert _futures_card_has_no_answer(market, withheld) is False
    top = _build_search_top_outcomes(market, limit=5, withheld=withheld)
    assert top == []

    card = _format_futures_for_search(market, withheld=withheld)
    assert card["top_outcomes"] == []
    assert card["prices_withheld"] >= 4
    assert card["no_recent_probability"] is True


@pytest.mark.asyncio
async def test_search_and_detail_agree_on_which_outcomes_have_numbers(monkeypatch):
    now = datetime.now(timezone.utc)
    stale_market = _open_stale_with_settled_losers_market(now=now)

    empty_book_market = _open_stale_with_settled_losers_market(now=now)
    empty_book_market.id = 990002
    empty_book_market.name = "Silver Anchor Empty Book Award"
    for o in empty_book_market.outcomes:
        o.last_updated = now - timedelta(hours=1)
        o.resolution_source = None
        o.current_probability = 0.50 if o.id in (9001, 9002) else 0.0
        o.current_yes_bid = 0.0
        o.current_yes_ask = 1.0

    dead_board_market = _open_stale_with_settled_losers_market(now=now)
    dead_board_market.id = 990004
    dead_board_market.name = "Ancient Purged Season Award"
    dead_ts = now - timedelta(days=90)
    dead_board_market.updated_at = dead_ts
    for o in dead_board_market.outcomes:
        o.last_updated = dead_ts
        o.resolution_source = None
        o.current_probability = 0.40 if o.id == 9001 else 0.10

    settled_market = _open_stale_with_settled_losers_market(now=now)
    settled_market.id = 990003
    settled_market.name = "Settled Brass Medal"
    settled_market.status = "resolved"
    for o in settled_market.outcomes:
        o.resolution_source = "api_settlement"
        o.is_winner = o.id == 9001
        o.current_probability = 1.0 if o.id == 9001 else 0.0

    async def _screen_by_market(_db, m):
        if m.id == empty_book_market.id:
            return {o.id for o in m.outcomes}
        return set()

    monkeypatch.setattr(events_module, "_withheld_price_outcome_ids", _screen_by_market)

    # 1. Stale open market and live empty-book open market stay in search with no numbers.
    for open_no_num in (stale_market, empty_book_market):
        withheld = await _search_withheld_price_ids(_FleetDB(now), open_no_num)
        assert _futures_card_has_no_answer(open_no_num, withheld) is False
        top = _build_search_top_outcomes(open_no_num, limit=5, withheld=withheld)
        assert top == []
        card = _format_futures_for_search(open_no_num, withheld=withheld)
        assert card["no_recent_probability"] is True
        assert card["prices_withheld"] >= 4

    # 2. Dead/unobserved board stays withdrawn (#8661 preservation).
    dead_withheld = await _search_withheld_price_ids(_FleetDB(now), dead_board_market)
    assert getattr(dead_withheld, "board_unobserved", False) is True
    assert _futures_card_has_no_answer(dead_board_market, dead_withheld) is True

    # 3. Settled market keeps its winner priced in search.
    settled_withheld = await _search_withheld_price_ids(_FleetDB(now), settled_market)
    assert _futures_card_has_no_answer(settled_market, settled_withheld) is False
    settled_top = _build_search_top_outcomes(
        settled_market, limit=5, withheld=settled_withheld
    )
    priced_in_search = {
        o["id"] for o in settled_top if o.get("probability") is not None
    }
    assert 9001 in priced_in_search


@pytest.mark.asyncio
async def test_partially_stale_board_still_renders_fresh_legs(monkeypatch):
    now = datetime.now(timezone.utc)
    market = _open_stale_with_settled_losers_market(now=now)
    fresh_ts = now - timedelta(hours=1)
    # Two live options stay stale (9001, 9002); two live options have fresh reads (9003, 9004).
    for o in market.outcomes:
        if o.id in (9003, 9004):
            o.last_updated = fresh_ts
            o.price_changed_at = fresh_ts

    async def _no_other_arms(_db, _m):
        return set()

    monkeypatch.setattr(events_module, "_withheld_price_outcome_ids", _no_other_arms)
    withheld = await _search_withheld_price_ids(_FleetDB(now), market)

    assert {9001, 9002} <= set(withheld)
    assert 9003 not in withheld
    assert 9004 not in withheld
    assert _search_open_market_has_no_recent_probability(market, withheld) is False
    assert _futures_card_has_no_answer(market, withheld) is False

    top = _build_search_top_outcomes(market, limit=5, withheld=withheld)
    priced_ids = {o["id"] for o in top if o.get("probability") is not None}
    assert {9003, 9004} <= priced_ids
    assert 9001 not in priced_ids
    assert 9002 not in priced_ids

    card = _format_futures_for_search(market, withheld=withheld)
    assert "no_recent_probability" not in card


def test_plain_set_withheld_defaults_board_unobserved_fail_closed():
    now = datetime.now(timezone.utc)
    market = _open_stale_with_settled_losers_market(now=now)
    # Remove settled losers so every unpriced/priced leg is covered by the plain set.
    market.outcomes = [o for o in market.outcomes if o.resolution_source is None]
    plain_withheld = {o.id for o in market.outcomes}

    assert (
        _search_open_market_has_no_recent_probability(market, plain_withheld) is False
    )
    assert _futures_card_has_no_answer(market, plain_withheld) is True
