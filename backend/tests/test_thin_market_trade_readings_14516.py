"""The reported December 2027 comb must keep real moves and drop midpoint swings."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.routes import futures
from app.tasks import generic_market_history_fill
from app.utils import futures_market_snapshot, futures_price_screen
from app.utils.futures_unsupported_price import is_ungraded_thin_midpoint
from app.utils.generic_market_history import (
    TRADE_EXECUTION_TIER,
    VenuePoint,
    as_snapshot_rows,
    build_payload,
    polymarket_contract,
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


def _stub_polymarket_bank(monkeypatch, market, points, *, built_at):
    outcome = market.outcomes[0]
    outcome.external_id = "0x1234_yes"
    payload = build_payload(market, {outcome.id: {
        "contract": polymarket_contract(outcome, token_id="123", resolved_via="fixture"),
        "points": points,
    }}, now=built_at, stats={}, degraded=False)

    async def read_banks(db, market_ids, *, now):
        assert market_ids == [market.id]
        return {market.id: payload}

    monkeypatch.setattr(generic_market_history_fill, "read_durable_histories", read_banks)


@pytest.mark.parametrize("bookmaker", ["polymarket", "kalshi"])
def test_reported_comb_matches_the_thin_midpoint_shape(bookmaker):
    # The issue gives the displayed values. These books are control inputs.
    for reading in READINGS:
        # Keep each book inside [0, 1] while leaving it above the wide-book bar.
        half_spread = min(Decimal(".12"), reading, 1 - reading)
        # Venue prices round to ticks. At 90% a 79.99 to 100 book
        # still rounds to the recorded midpoint and is wider than 20 points.
        bid = float(max(Decimal(0), reading - half_spread - Decimal(".0001")))
        ask = float(reading + half_spread)
        assert is_ungraded_thin_midpoint(bookmaker, None, None, float(reading), bid, ask)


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
    executed = observed - timedelta(minutes=19)
    trade = VenuePoint(executed, 0.23, tier=TRADE_EXECUTION_TIER)
    quote = VenuePoint(observed, 0.78, tier="polymarket_clob")
    future = VenuePoint(observed + timedelta(seconds=1), 0.81, tier=TRADE_EXECUTION_TIER)
    _stub_polymarket_bank(monkeypatch, market, [trade, quote, future], built_at=observed)
    trades = await futures_price_screen.load_thin_midpoint_trades(None, [market], now=observed)
    assert trades == {1: trade, 2: None}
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
    assert datetime.fromisoformat(detail_rows[1]["source_mark"]["sources"][0]["observed_at"]) == executed
    assert {oid: row["probability"] for oid, row in detail_rows.items()} == {
        1: 0.23, 2: None, 3: 0.6,
    }
    assert {row.id: row.current_probability for row in card_market.outcomes} == {
        1: Decimal(".23"), 2: None, 3: 0.6,
    }
    assert card_market.outcomes[0].price_observed_epoch == int(executed.timestamp())
    assert market.outcomes[0].current_probability == 0.36


def test_chart_discards_snapshot_prices_without_an_execution_time():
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
    assert result == [sibling]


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
@pytest.mark.parametrize("last_trade", [0.59, None], ids=["traded", "untraded"])
async def test_both_chart_routes_keep_real_moves_and_share_the_boards_current_price(
    monkeypatch, last_trade
):
    now = datetime(2026, 12, 4, 4, 19, tzinfo=timezone.utc)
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
    first = now - timedelta(hours=5)
    midpoint = now - timedelta(hours=1)
    last = now - timedelta(minutes=5)
    # Dec 3 public tape, converted to Yes, at 3:55:03, 6:16:40 and 8:18:25 PM PT.
    first_execution = datetime(2026, 12, 3, 23, 55, 3, tzinfo=timezone.utc)
    middle_execution = datetime(2026, 12, 4, 2, 16, 40, tzinfo=timezone.utc)
    last_execution = datetime(2026, 12, 4, 4, 18, 25, tzinfo=timezone.utc)
    points = []
    wanted = {}
    if last_trade is not None:
        tape = [(first_execution, 0.957), (middle_execution, 0.729), (last_execution, last_trade)]
        points = [VenuePoint(at, price, tier=TRADE_EXECUTION_TIER) for at, price in tape]
        wanted = {at.isoformat(): price for at, price in tape}
    points.append(VenuePoint(last_execution + timedelta(seconds=5), 0.78, tier="polymarket_clob"))
    venue = futures._GenericVenueHistory()
    venue.applicable = True
    venue.state = "warm"
    venue.rows = {1: as_snapshot_rows(1, "polymarket", points)}
    _patch_history_io(monkeypatch, venue=venue)
    _stub_polymarket_bank(monkeypatch, market, points, built_at=now)
    snapshots = [
        _snap(1, first, 0.36, bookmaker="polymarket", yes_bid=0.23, yes_ask=0.49,
              last_price=0.24),
        _snap(1, midpoint, 0.72, bookmaker="polymarket", yes_bid=0.60, yes_ask=0.84),
        _snap(1, last, 0.83, bookmaker="polymarket", yes_bid=0.71, yes_ask=0.95,
              last_price=0.78),
        _snap(2, last, 0.22, bookmaker="polymarket", yes_bid=0.21, yes_ask=0.23),
    ]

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
