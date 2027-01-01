"""A closed market is "Final Results" only when somebody is confirmed to have won.

What a reader saw: a season-long board that our own clock had closed on a wrong
date. Nobody was graded, and the page still read "Final Results". The answer now
says which kind of closed market it is in `result_state`, and the website prints
from that.

The cases are in `contracts/futures_result_state.json`, which the website's tests
read too. Every market here is made up.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.routes import futures as futures_route
from app.utils.settlement_display import RESULT_STATES, market_result_state

CASES = json.loads(
    (Path(__file__).resolve().parents[2] / "contracts" / "futures_result_state.json").read_text()
)["cases"]
STAMP = datetime(2020, 2, 14, 18, tzinfo=UTC)


def _answer(case: dict) -> dict:
    return {**case["market"], "outcomes": case["outcomes"]}


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_each_case_of_the_shared_table(case):
    assert market_result_state(_answer(case)) == case["result_state"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_order_of_the_rows_changes_nothing(case):
    answer = _answer(case)
    answer["outcomes"] = answer["outcomes"][::-1]
    assert market_result_state(answer) == case["result_state"]


def test_the_table_reaches_every_state():
    assert {c["result_state"] for c in CASES} == {None, *RESULT_STATES}


def test_a_table_case_name_is_used_once():
    names = [c["name"] for c in CASES]
    assert len(names) == len(set(names))


# --- the answer itself, from stored rows ---------------------------------------


def _leg(leg_id, price, won=False, source=None):
    return SimpleNamespace(
        id=leg_id,
        name=["Harbor Gulls", "Pine Owls", "Copper Foxes"][leg_id - 1],
        external_id=f"made-up-{leg_id}",
        current_probability=Decimal(price),
        current_american_odds=None,
        rank=leg_id,
        rank_change_24h=None,
        probability_change_24h=None,
        opening_probability=None,
        opening_american_odds=None,
        is_winner=won,
        resolution_source=source,
        last_updated=STAMP,
        price_changed_at=STAMP,
        team_id=None,
        team=None,
        current_yes_bid=None,
        current_yes_ask=None,
    )


def _stored(*legs, status="resolved", source="polymarket", metadata=None):
    return SimpleNamespace(
        id=4242,
        name="Harbor League Passing Yards Leader",
        description=None,
        category="sports",
        source=source,
        external_id="made-up-board",
        status=status,
        sport=SimpleNamespace(key="made_up", name="Made Up"),
        sport_id=None,
        event_id=None,
        market_type="field",
        market_tier=None,
        llm_sport_category=None,
        mutually_exclusive=True,
        commence_time=STAMP,
        resolution_date=STAMP,
        created_at=STAMP,
        updated_at=STAMP,
        group_id=None,
        canonical_market_key=None,
        hook_description=None,
        image_url=None,
        category_tags=[],
        market_metadata=metadata or {},
        outcomes=list(legs),
    )


@pytest.fixture
def served(monkeypatch):
    """The public page route over one stored market, with its side reads empty."""
    for name, result in (
        ("grammy_nominee_fields", {}),
        ("grammy_pre_nomination_board", None),
        ("_load_market_sources", ([], [])),
        ("_trade_supported_market_prices", set()),
        ("load_unsupported_opening_ids", set()),
        ("_fleet_newest_observation", None),
        ("_game_container_leg_sides", {}),
        ("_game_container_lead_leg", None),
        ("_game_container_of_event_id", None),
        ("_container_member_parent_ladder", None),
        ("out_legs_by_market", {}),
        ("_related_next_team_board", None),
        ("_resolve_verified_title", None),
    ):
        monkeypatch.setattr(futures_route, name, AsyncMock(return_value=result))
    monkeypatch.setattr(
        futures_route, "_apply_verified_title_to_detail", lambda detail, verdict, market: None
    )

    async def get(market, representation=futures_route.REPRESENTATION_SOURCE):
        found = SimpleNamespace(
            scalar_one_or_none=lambda: market,
            all=list,
            scalars=lambda: SimpleNamespace(all=list, first=lambda: None),
        )
        found.unique = lambda: found
        db = SimpleNamespace(execute=AsyncMock(return_value=found))
        return await futures_route.get_futures_market(
            market_id=market.id, db=db, representation=representation
        )

    return get


BOTH = [futures_route.REPRESENTATION_SOURCE, futures_route.REPRESENTATION_VERIFIED_TITLE]


@pytest.mark.asyncio
@pytest.mark.parametrize("representation", BOTH)
async def test_the_board_the_clock_closed_says_no_winner_is_confirmed(served, representation):
    """The reported page: closed, still priced, and every row at the ungraded default."""
    detail = await served(
        _stored(_leg(1, "0.41"), _leg(2, "0.33"), _leg(3, "0.26")), representation
    )

    assert detail["status"] == "resolved"
    assert detail["result_state"] == "unconfirmed"
    assert {o["settlement_display"]["verdict"] for o in detail["outcomes"]} == {"unknown"}


@pytest.mark.asyncio
@pytest.mark.parametrize("representation", BOTH)
async def test_a_graded_board_says_its_winner_is_confirmed(served, representation):
    detail = await served(
        _stored(
            _leg(1, "1", True, "api_settlement"),
            _leg(2, "0", False, "api_settlement"),
            _leg(3, "0", False, "api_settlement"),
        ),
        representation,
    )

    assert detail["result_state"] == "winner_confirmed"


@pytest.mark.asyncio
async def test_a_board_whose_every_option_lost_says_so(served):
    detail = await served(_stored(*[_leg(i, "0", False, "api_settlement") for i in (1, 2, 3)]))

    assert detail["result_state"] == "none_won"


@pytest.mark.asyncio
async def test_a_voided_match_says_so(served):
    detail = await served(
        _stored(_leg(1, "0.47"), _leg(2, "0.53"), source="kalshi", metadata={"venue_voided": True})
    )

    assert detail["result_state"] == "voided"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["open", "withdrawn"])
async def test_a_market_that_is_not_closed_has_the_field_and_no_state(served, status):
    """Always present, so a missing field can only mean an older server."""
    detail = await served(_stored(_leg(1, "0.41"), _leg(2, "0.33"), _leg(3, "0.26"), status=status))

    assert detail["status"] == status
    assert "result_state" in detail and detail["result_state"] is None


@pytest.mark.asyncio
async def test_the_state_describes_the_rows_the_reader_is_sent(served, monkeypatch):
    """A joined page is edited after it is formatted. The state must see the edit."""

    def grade_the_first(detail, verdict, market):
        detail["outcomes"][0].update(
            is_winner=True,
            resolution_source="api_settlement",
            settlement_display={"verdict": "won", "basis": "stored_terminal_agreement"},
        )

    monkeypatch.setattr(futures_route, "_apply_verified_title_to_detail", grade_the_first)
    detail = await served(
        _stored(_leg(1, "0.41"), _leg(2, "0.33"), _leg(3, "0.26")),
        futures_route.REPRESENTATION_VERIFIED_TITLE,
    )

    assert detail["result_state"] == "winner_confirmed"
