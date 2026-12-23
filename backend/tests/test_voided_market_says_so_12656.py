"""#12656 (175: A): a market the venue voided says so, and shows no chance.

A reader opened a match the venue had called off. The page called it settled,
printed 47% on one side, and said nothing about the void, although the sweep had
stored the venue's answer (``market_metadata.venue_voided``).

These drive the real page serializer, in both directions: a voided market is void
on every row with no chance, and every other settled market is served as it was.
All markets here are made up.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.routes.futures import _format_market_detail
from app.utils.kalshi_resolution_window import derive_venue_void
from app.utils.settlement_display import voided_market_display

STAMP = datetime(2020, 2, 14, 18, tzinfo=UTC)
VOID = {"verdict": "void", "basis": "venue_voided"}


def _leg(leg_id: int, name: str, price: str, winner=None, source=None):
    return SimpleNamespace(
        id=leg_id,
        name=name,
        external_id=f"KXMADEUPMATCH-20FEB14-{leg_id}",
        current_probability=Decimal(price),
        current_american_odds=None,
        rank=leg_id,
        rank_change_24h=None,
        probability_change_24h=Decimal("0.01"),
        opening_probability=Decimal("0.5"),
        opening_american_odds=None,
        is_winner=winner,
        resolution_source=source,
        last_updated=STAMP,
        price_changed_at=STAMP,
        team_id=None,
        team=None,
        current_yes_bid=None,
        current_yes_ask=None,
    )


def _market(
    *legs,
    ticker="KXMADEUPMATCH-20FEB14",
    status="resolved",
    source="kalshi",
    voided=True,
):
    return SimpleNamespace(
        id=12656,
        name="Harbor Gulls vs Pine Owls",
        description=None,
        category="sports",
        source=source,
        external_id=ticker,
        status=status,
        sport=SimpleNamespace(key="made_up", name="Made Up"),
        sport_id=None,
        event_id=None,
        market_type="winner",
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
        market_metadata=(
            {"shape": "duel", "venue_voided": True} if voided else {"shape": "duel"}
        ),
        outcomes=list(legs)
        or [_leg(1, "Harbor Gulls", "0.47"), _leg(2, "Pine Owls", "0.53")],
    )


def _rows(market) -> dict[str, dict]:
    served = _format_market_detail(market, None, set(), fleet_newest_observation=STAMP)
    return {row["name"]: row for row in served["outcomes"]}


def test_every_row_of_a_voided_market_is_void_and_has_no_chance():
    rows = _rows(_market())
    assert set(rows) == {"Harbor Gulls", "Pine Owls"}, "a void drops no row"
    for row in rows.values():
        assert row["settlement_display"] == VOID
        assert row["probability"] is None
        assert row["probability_change_24h"] is None
        assert row["source_mark"]["state"] == "none"
        assert row["is_winner"] is None


def test_the_same_market_without_the_venues_word_is_served_as_before():
    rows = _rows(_market(voided=False))
    assert rows["Harbor Gulls"]["probability"] == pytest.approx(0.47)
    assert rows["Pine Owls"]["probability"] == pytest.approx(0.53)
    assert all("settlement_display" not in row for row in rows.values())


def test_a_graded_market_keeps_its_winner():
    """A venue grade stored after the note is the newer answer."""
    rows = _rows(
        _market(
            _leg(1, "Harbor Gulls", "1", True, "api_settlement"),
            _leg(2, "Pine Owls", "0", False, "api_settlement"),
        )
    )
    assert rows["Harbor Gulls"]["is_winner"] is True
    assert rows["Harbor Gulls"]["probability"] == pytest.approx(1.0)
    assert all("settlement_display" not in row for row in rows.values())


@pytest.mark.parametrize("source", ["binary_higher_wins", "game_score"])
def test_a_grade_of_our_own_does_not_undo_the_void(source):
    rows = _rows(
        _market(
            _leg(1, "Harbor Gulls", "0.47", False, source),
            _leg(2, "Pine Owls", "0.53", True, source),
        )
    )
    for row in rows.values():
        assert row["settlement_display"] == VOID
        assert row["probability"] is None
        assert (
            row["source_mark"]["state"] == "none"
        ), "it must not say Won beside Voided"


@pytest.mark.parametrize("series", ["KXMADEUPESCALATORYDS", "KXMADEUPLADDERREC"])
def test_a_series_that_pays_in_steps_stays_unknown(series):
    """Naming no side may be how these pay, so they never say voided."""
    rows = _rows(_market(ticker=f"{series}-20FEB14"))
    for row in rows.values():
        assert row["settlement_display"] == {
            "verdict": "unknown",
            "basis": "stepped_payout_series",
        }
    assert rows["Harbor Gulls"]["probability"] == pytest.approx(0.47)


@pytest.mark.parametrize(
    "change",
    [
        {"status": "open"},
        {"source": "polymarket"},
        {"voided": False},
    ],
)
def test_only_a_settled_kalshi_market_with_the_note_is_void(change):
    market = _market(**change)
    assert voided_market_display(market, market.outcomes) is None


@pytest.mark.parametrize(
    "status, result, voided",
    [
        ("finalized", "scalar", True),
        ("closed", "", False),
        ("determined", "", False),
        ("active", "", False),
        ("finalized", None, False),
        ("finalized", "no", False),
    ],
)
def test_a_market_that_only_closed_never_gets_the_note(status, result, voided):
    """The writer's own rule, held here because a wrong note is now a wrong word on
    a page: trading has stopped and no result is in yet is not a void."""
    assert derive_venue_void([status, status], [result, result]).voided is voided


@pytest.mark.parametrize(
    "metadata", [None, [], {"venue_voided": "true"}, {"venue_voided": False}]
)
def test_the_note_must_be_exactly_true(metadata):
    market = _market()
    market.market_metadata = metadata
    assert voided_market_display(market, market.outcomes) is None
