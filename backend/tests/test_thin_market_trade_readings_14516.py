"""The reported December 2027 comb must keep real moves and drop midpoint swings."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.routes import futures
from app.utils import futures_market_snapshot, futures_price_screen
from app.utils.futures_unsupported_price import (
    is_ungraded_thin_midpoint,
    thin_midpoint_trade,
)
from tests.test_futures_page_and_chart_withheld_parity_14017 import (
    _market,
    _outcome,
    _patch_history_io,
    _Session,
    _snap,
)
from tests.test_the_chart_table_reads_the_board_7284 import _at


# Public readings for market 112868 in the order posted on #14516.
READINGS = tuple(map(Decimal, (
    ".49", ".28", ".13", ".14", ".36", ".515",
    ".72", ".535", ".51", ".83", ".615", ".745",
    ".82", ".72", ".825", ".875", ".90", ".525", ".715", ".74", ".505",
)))


@pytest.mark.parametrize("bookmaker", ["polymarket", "kalshi"])
def test_thin_midpoint_comb_preserves_both_trade_readings(bookmaker):
    # The issue gives the displayed values. The books and trade evidence here
    # are test controls, with two actual trades for the selector to keep.
    trades = {Decimal(".36"): 0.36, Decimal(".83"): 0.83}
    kept = []
    for reading in READINGS:
        # Keep each book inside [0, 1] while leaving it above the wide-book bar.
        half_spread = min(Decimal(".12"), reading, 1 - reading)
        # Venue prices round to ticks. At 90% a 79.99 to 100 book
        # still rounds to the recorded midpoint and is wider than 20 points.
        bid = float(max(Decimal(0), reading - half_spread - Decimal(".0001")))
        ask = float(reading + half_spread)
        assert is_ungraded_thin_midpoint(bookmaker, None, None, float(reading), bid, ask)
        trade = thin_midpoint_trade(bid, ask, trades.get(reading))
        if trade is not None:
            kept.append(trade)
    assert kept == [0.36, 0.83]


@pytest.mark.parametrize("bid,ask,last_price", [
    (0.08, 0.64, None),
    (0.08, 0.64, 0.0),
    (0.08, 0.64, 0.91),
    (0.08, 0.64, float("nan")),
])
def test_missing_or_refuted_trade_cannot_fill_a_wide_midpoint(bid, ask, last_price):
    assert thin_midpoint_trade(bid, ask, last_price) is None


@pytest.mark.parametrize("bookmaker,grade,winner,bid,ask", [
    ("polymarket", None, None, 0.33, 0.39),
    ("polymarket", None, None, None, None),
    ("polymarket", "api_settlement", False, 0.08, 0.64),
    ("polymarket", None, True, 0.08, 0.64),
    ("sportsbook", None, None, 0.08, 0.64),
])
def test_tight_unknown_graded_and_other_source_values_are_outside_the_rule(
    bookmaker, grade, winner, bid, ask
):
    assert not is_ungraded_thin_midpoint(bookmaker, grade, winner, 0.36, bid, ask)


@pytest.mark.asyncio
async def test_current_reading_agrees_on_detail_and_card(monkeypatch):
    observed = datetime(2026, 12, 4, 1, tzinfo=timezone.utc)
    market = _market([
        _outcome(1, "Traded", 0.36, yes_bid=0.08, yes_ask=0.64, last_updated=observed),
        _outcome(2, "Untraded", 0.52, yes_bid=0.25, yes_ask=0.79, last_updated=observed),
        _outcome(3, "Tight", 0.6, yes_bid=0.59, yes_ask=0.61, last_updated=observed),
    ], source="polymarket", name="Taylor Swift pregnant?")
    market.market_type = "field"
    market.mutually_exclusive = False
    trade_reads = []

    async def read_trades(db, venue, outcome_ids):
        trade_reads.append((venue, outcome_ids))
        return [(1, Decimal(".23")), (2, None)]

    monkeypatch.setattr(futures_price_screen, "_newest_venue_trade_rows", read_trades)
    trades = await futures_price_screen.load_thin_midpoint_trades(None, [market])
    assert trades == {1: 0.23, 2: None}
    assert trade_reads == [("polymarket", [1, 2])]
    withheld = await futures_price_screen.withheld_price_outcome_ids_for_markets(
        None, [market], thin_midpoint_trades=trades
    )
    detail = futures._format_market_detail(
        market, unsupported_price_outcome_ids=withheld[market.id], thin_midpoint_trades=trades
    )
    through_wire = futures_market_snapshot.to_plain(
        [market], withheld, thin_midpoint_trades=trades
    )
    card_market, = futures_market_snapshot.from_plain(through_wire)
    detail_rows = {row["id"]: row for row in detail["outcomes"]}
    assert detail_rows[1]["source_mark"]["sources"][0]["probability"] == 0.23
    assert {oid: row["probability"] for oid, row in detail_rows.items()} == {
        1: 0.23, 2: None, 3: 0.6,
    }
    assert {row.id: row.current_probability for row in card_market.outcomes} == {
        1: Decimal(".23"), 2: None, 3: 0.6,
    }
    assert market.outcomes[0].current_probability == 0.36


def test_chart_projects_trade_values_without_replacing_unaffected_readings():
    observed = datetime(2026, 12, 4, 1, tzinfo=timezone.utc)
    market = SimpleNamespace(
        source="polymarket", status="open",
        outcomes=[SimpleNamespace(id=1), SimpleNamespace(id=2)],
    )
    snapshots = []
    for index, reading in enumerate(READINGS):
        half_spread = min(Decimal(".12"), reading, 1 - reading)
        snapshots.append(SimpleNamespace(
            outcome_id=1, bookmaker="polymarket", probability=float(reading),
            captured_at=observed + timedelta(minutes=index),
            yes_bid=float(max(Decimal(0), reading - half_spread - Decimal(".0001"))),
            yes_ask=float(reading + half_spread),
            last_price=0.24 if reading == Decimal(".36") else 0.89 if reading == Decimal(".83") else None,
        ))
    sibling = SimpleNamespace(outcome_id=2, bookmaker="polymarket", probability=0.22)
    result, thin_windows = futures._project_thin_history_reads(market, [*snapshots, sibling])
    assert thin_windows == {1: [(observed, None)]}
    assert [(row.outcome_id, row.probability) for row in result] == [
        (1, 0.24), (1, 0.89), (2, 0.22),
    ]
    assert result[-1] is sibling


def test_venue_series_resumes_when_a_later_tight_book_is_observed():
    observed = datetime(2026, 12, 4, 1, tzinfo=timezone.utc)
    market = SimpleNamespace(
        source="polymarket", status="open", outcomes=[SimpleNamespace(id=1)],
    )
    wide = SimpleNamespace(
        outcome_id=1, bookmaker="polymarket", probability=0.43,
        yes_bid=0.1, yes_ask=0.76, last_price=None, captured_at=observed,
    )
    tight = SimpleNamespace(
        outcome_id=1, bookmaker="polymarket", probability=0.72,
        yes_bid=0.71, yes_ask=0.73, captured_at=observed + timedelta(minutes=2),
    )
    _, windows = futures._project_thin_history_reads(market, [wide, tight])
    venue = [
        SimpleNamespace(outcome_id=1, captured_at=observed + timedelta(minutes=offset))
        for offset in (-1, 1, 3)
    ]
    assert futures._without_unproved_thin_venue_quotes(venue, windows) == [venue[0], venue[2]]


@pytest.mark.asyncio
@pytest.mark.parametrize("last_trade", [0.89, None], ids=["traded", "untraded"])
async def test_both_chart_routes_keep_real_moves_and_share_the_boards_current_price(
    monkeypatch, last_trade
):
    _patch_history_io(monkeypatch)
    now = datetime(2026, 12, 4, 1, 58, tzinfo=timezone.utc)
    market = _market(
        [
            _outcome(
                1, "December 31, 2027", 0.83, yes_bid=0.71, yes_ask=0.95,
                last_updated=now,
            ),
            _outcome(
                2, "December 31, 2026", 0.22, yes_bid=0.21, yes_ask=0.23,
                last_updated=now,
            ),
        ],
        source="polymarket", name="Taylor Swift pregnant by...?",
    )
    market.market_type = "field"
    market.mutually_exclusive = False
    for outcome in market.outcomes:
        outcome.team = None
    first = now - timedelta(minutes=40)
    midpoint = now - timedelta(minutes=30)
    last = now - timedelta(minutes=20)
    snapshots = [
        _snap(1, first, 0.36, bookmaker="polymarket", yes_bid=0.23, yes_ask=0.49,
              last_price=0.24),
        _snap(1, midpoint, 0.72, bookmaker="polymarket", yes_bid=0.60, yes_ask=0.84),
        _snap(1, last, 0.83, bookmaker="polymarket", yes_bid=0.71, yes_ask=0.95,
              last_price=last_trade),
        _snap(2, last, 0.22, bookmaker="polymarket", yes_bid=0.21, yes_ask=0.23),
    ]

    async def read_trades(db, venue, outcome_ids):
        assert venue == "polymarket"
        assert outcome_ids == [1]
        return [(1, last_trade)]

    monkeypatch.setattr(futures_price_screen, "_newest_venue_trade_rows", read_trades)
    db = _Session(market, snapshots)
    with _at(now):
        timeline = await futures.get_probability_timeline(market.id, hours=48, db=db)
        history = await futures.get_futures_history(
            market.id, hours=48, top_n=10, champion=None, outcome_id=None, db=db,
        )

    name = "December 31, 2027"
    assert next(row for row in timeline["outcomes"] if row["name"] == name)[
        "current_probability"
    ] == last_trade
    wanted = {first.isoformat(): 0.24}
    if last_trade is not None:
        wanted[last.isoformat()] = last_trade
    assert {
        row["timestamp"]: row["outcomes"][name]
        for row in timeline["timeline"]
        if name in row["outcomes"]
    } == wanted
    assert {
        point["timestamp"]: point["probability"]
        for row in history["outcomes"]
        if row["name"] == name
        for point in row["history"]
    } == wanted
