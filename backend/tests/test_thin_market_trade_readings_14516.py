"""The reported December 2027 comb must keep real moves and drop midpoint swings."""

import asyncio
import json
import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import Request, Response

from app.routes import feed, futures
from app.tasks import generic_market_history_fill
from app.utils import futures_market_snapshot, futures_price_screen, request_cache
from app.tasks.polymarket_token_topup import OUTCOME_TOKEN_METADATA_KEY
from app.utils.futures_dated_trades import (
    EXECUTIONS,
    TRADE_OUTCOMES,
    kalshi_trades,
    merge_executions,
    supported_trade_points,
    volatile_outcomes,
)
from app.utils.generic_market_history import (
    TRADE_EXECUTION_TIER,
    VenuePoint,
    as_snapshot_rows,
    build_payload,
    cache_key,
    polymarket_contract,
)
from tests.test_futures_page_and_chart_withheld_parity_14017 import (
    _market,
    _outcome,
    _patch_history_io,
    _Session,
    _snap,
)
from tests.test_futures_verified_title_9387 import _at as freeze_time


@pytest.fixture(autouse=True)
def freeze_trade_reading_clock():
    with freeze_time(datetime(2026, 12, 4, 4, 19, tzinfo=timezone.utc)):
        yield

# Public readings for market 112868 in the order posted on #14516.
READINGS = tuple(
    map(
        Decimal,
        (
            ".49",
            ".28",
            ".13",
            ".14",
            ".36",
            ".515",
            ".72",
            ".535",
            ".51",
            ".83",
            ".615",
            ".745",
            ".82",
            ".72",
            ".825",
            ".875",
            ".90",
            ".525",
            ".715",
            ".74",
            ".505",
        ),
    )
)


def _stub_polymarket_bank(monkeypatch, market, points, *, built_at, trade_ids=(1,)):
    outcome = market.outcomes[0]
    outcome.external_id = "0x1234_yes"
    market.market_metadata = {
        TRADE_OUTCOMES: {
            str(o.id): o.external_id for o in market.outcomes if o.id in trade_ids
        }
    }
    payload = build_payload(
        market,
        {
            outcome.id: {
                "contract": polymarket_contract(
                    outcome, token_id="123", resolved_via="fixture"
                ),
                "points": points,
            }
        },
        now=built_at,
        stats={},
        degraded=False,
    )

    async def read_banks(db, market_ids, *, now):
        assert market_ids == [market.id]
        return {market.id: payload}, set()

    monkeypatch.setattr(
        futures_price_screen, "_read_durable_histories", read_banks
    )


def test_the_reported_comb_qualifies_only_through_the_venues_own_history():
    now = datetime(2026, 12, 4, 1, tzinfo=timezone.utc)
    rows = [
        _snap(
            1,
            now - timedelta(minutes=len(READINGS) - index),
            float(value),
            bookmaker="polymarket",
            yes_bid=None,
            yes_ask=None,
        )
        for index, value in enumerate(READINGS)
    ]
    for row in rows:
        assert row.yes_bid is None
    since = now - timedelta(hours=48)
    assert volatile_outcomes(rows, venue="polymarket", since=since, through=now) == {1}
    assert volatile_outcomes(rows, venue="kalshi", since=since, through=now) == set()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "trade_age, shown",
    [
        (timedelta(hours=47, minutes=59), True),
        (timedelta(hours=48), True),
        (timedelta(hours=48, minutes=1), False),
        (timedelta(days=21), False),
    ],
)
async def test_current_reading_agrees_on_detail_and_card(monkeypatch, trade_age, shown):
    observed = datetime(2026, 12, 4, 1, tzinfo=timezone.utc)
    market = _market(
        [
            _outcome(
                1, "Traded", 0.36, yes_bid=0.08, yes_ask=0.64, last_updated=observed
            ),
            _outcome(
                2, "Untraded", 0.52, yes_bid=0.25, yes_ask=0.79, last_updated=observed
            ),
            _outcome(
                3, "Tight", 0.6, yes_bid=0.59, yes_ask=0.61, last_updated=observed
            ),
            _outcome(
                4, "Tight sibling", 0.15,
                yes_bid=0.14, yes_ask=0.16, last_updated=observed,
            ),
        ],
        source="polymarket",
        name="Will Juniper Vale release an album?",
    )
    market.market_type = "field"
    market.mutually_exclusive = False
    executed = observed - trade_age
    trade = VenuePoint(executed, 0.23, tier=TRADE_EXECUTION_TIER)
    quote = VenuePoint(observed, 0.78, tier="polymarket_clob")
    future = VenuePoint(
        observed + timedelta(seconds=1), 0.81, tier=TRADE_EXECUTION_TIER
    )
    _stub_polymarket_bank(
        monkeypatch, market, [trade, quote, future], built_at=observed, trade_ids=(1, 2)
    )
    trade_read = await futures_price_screen.load_thin_midpoint_trades(
        None, [market], now=observed
    )
    assert trade_read.unavailable_market_ids == set()
    trades = trade_read.points
    assert trades == {1: trade if shown else None, 2: None}
    withheld = await futures_price_screen.withheld_price_outcome_ids_for_markets(
        None, [market], thin_midpoint_trades=trades
    )
    detail = futures._format_market_detail(
        market,
        unsupported_price_outcome_ids=withheld[market.id],
        thin_midpoint_trades=trades,
    )
    through_wire = futures_market_snapshot.to_plain(
        [market], withheld, thin_midpoint_trades=trades
    )
    (card_market,) = futures_market_snapshot.from_plain(through_wire)
    detail_rows = {row["id"]: row for row in detail["outcomes"]}
    if shown:
        source = detail_rows[1]["source_mark"]["sources"][0]
        assert source["probability"] == 0.23
        assert datetime.fromisoformat(source["observed_at"]) == executed
    else:
        assert detail_rows[1]["source_mark"]["reason"] == "no_probability"
    assert {oid: row["probability"] for oid, row in detail_rows.items()} == {
        1: 0.23 if shown else None,
        2: None,
        3: 0.6,
        4: 0.15,
    }
    assert {row.id: row.current_probability for row in card_market.outcomes} == {
        1: Decimal(".23") if shown else None,
        2: None,
        3: 0.6,
        4: 0.15,
    }
    stamp = int(executed.timestamp()) if shown else None
    assert card_market.outcomes[0].price_observed_epoch == stamp
    assert market.outcomes[0].current_probability == 0.36
    with freeze_time(observed):
        native_rows = await futures._verified_title_source_rows(None, market)
    native_quotes = {
        row.outcome_id: row for row in futures._title_quote_rows(market, native_rows)
    }
    assert native_quotes[1].probability == (0.23 if shown else None)
    assert native_quotes[1].observed_at == (executed if shown else None)
    assert native_quotes[2].probability is None


@pytest.mark.asyncio
async def test_only_served_trade_backed_cards_request_a_due_fill(monkeypatch):
    from app.tasks import fill_generic_market_history
    from app.tasks import redis_state

    monkeypatch.setattr(generic_market_history_fill, "datetime", futures.datetime)
    stamp = futures.datetime.now(timezone.utc)
    recent = stamp.isoformat()
    old = (stamp - timedelta(hours=4)).isoformat()
    tasks = []
    monkeypatch.setattr(
        request_cache, "schedule_background",
        lambda work: tasks.append(asyncio.create_task(work)),
    )
    redis = Mock()
    read_threads = []
    bank = None

    def read_bank(_key):
        read_threads.append(threading.get_ident())
        return bank

    redis.get.side_effect = read_bank
    redis.set.return_value = True
    redis_factory = Mock(return_value=redis)
    monkeypatch.setattr(redis_state, "get_redis_client", redis_factory)
    take_one = Mock(return_value=1)
    monkeypatch.setattr(generic_market_history_fill, "_take_one", take_one)
    sent = Mock()
    monkeypatch.setattr(fill_generic_market_history, "apply_async", sent)

    payload = {
        "items": [
            {"type": "futures", "data": {"id": market_id}}
            for market_id in (101, 102, 103)
        ],
        "_trade_refresh_candidates": {
            "101": ("polymarket", "yes-101", old),
            "102": ("polymarket", "yes-102", recent),
            "104": ("kalshi", "yes-104", old),
        },
    }
    assert feed._finish_trade_backed_feed(payload, refresh=True) == {
        "items": payload["items"],
    }
    await asyncio.gather(*tasks)
    redis.get.assert_called_once_with(cache_key(101))
    assert read_threads[0] != threading.get_ident()
    assert all(
        call.kwargs == {"socket_timeout": 0.5, "fast_fail": True}
        for call in redis_factory.call_args_list
    )
    take_one.assert_called_once()
    sent.assert_called_once_with(kwargs={"market_ids": [101]}, queue="background")

    # This cached page can still carry the old attempt even after the fill ends.
    bank = json.dumps({"attempted_at": recent})
    feed._finish_trade_backed_feed(payload, refresh=True)
    await asyncio.gather(*tasks)
    redis.set.assert_called_once()  # The new receipt suppresses another claim.
    sent.assert_called_once()


@pytest.mark.asyncio
async def test_internal_prewarm_keeps_trade_refresh_candidates_for_republication():
    page = {
        "items": [],
        "_trade_refresh_candidates": {"101": ["polymarket", "yes-101", None]},
    }

    @feed._public_feed_response
    async def build(response, request):
        return page

    http = Request({"type": "http"})
    prewarm = Request({"type": "http", feed.FEED_PREWARM_SCOPE_KEY: True})
    assert await build(Response(), http) == {"items": []}
    assert await build(Response(), prewarm) is page


@pytest.mark.asyncio
async def test_exact_polymarket_condition_uses_one_tape_and_inverts_only_its_partner():
    condition = "0x" + "ab" * 32
    yes_token, no_token = "111", "222"
    market = SimpleNamespace(
        source="polymarket",
        external_id=condition,
        market_metadata={"clob_token_ids": [yes_token, no_token]},
    )
    contracts = {
        oid: {"condition_id": condition, "token_id": token}
        for oid, token in ((1, yes_token), (2, no_token))
    }
    at = datetime(2026, 12, 4, 4, 18, 25, tzinfo=timezone.utc)
    fill = {
        "conditionId": condition,
        "asset": no_token,
        "timestamp": int(at.timestamp()),
        "transactionHash": "observed-fill",
        "price": 0.41,
        "size": 2.85,
    }
    service = SimpleNamespace(
        get_market_trades=AsyncMock(
            return_value=[
                fill,
                dict(fill),
                dict(fill, conditionId="some-other-condition"),
                dict(fill, asset="unproved-token"),
                dict(fill, timestamp=None),
            ]
        )
    )
    tapes = await generic_market_history_fill._fetch_trade_tapes(
        service, market, contracts, {}, 0
    )
    service.get_market_trades.assert_awaited_once_with(condition)
    yes = merge_executions(tapes[1], tapes[1], now=at)
    no = merge_executions([], tapes[2], now=at)
    assert len(yes) == len(no) == 1
    assert yes[0].executed_value == Decimal("1.1685")
    assert supported_trade_points(yes) == [
        VenuePoint(at, 0.59, tier=TRADE_EXECUTION_TIER)
    ]
    assert supported_trade_points(no) == [
        VenuePoint(at, 0.41, tier=TRADE_EXECUTION_TIER)
    ]


def test_the_109296_dust_execution_is_kept_without_replacing_the_7_percent_reading():
    ticker = "KXPODCASTGUESTCALLHERDADDY-27JAN-TAY"
    until = datetime(2026, 12, 2, 11, 40, tzinfo=timezone.utc)
    recorded = [
        {
            "ticker": ticker,
            "trade_id": "large",
            "taker_side": "yes",
            "yes_price_dollars": "0.07",
            "count_fp": "200",
            "created_time": "2026-12-02T11:39:33Z",
        },
        {
            "ticker": ticker,
            "trade_id": "dust",
            "taker_side": "yes",
            "yes_price_dollars": "0.48",
            "count_fp": "0.02",
            "created_time": "2026-12-02T11:39:39Z",
        },
    ]
    wrong = dict(recorded[0], ticker="KXPODCASTGUESTCALLHERDADDY-27JAN-OTHER")
    trades = merge_executions([], kalshi_trades([wrong, *recorded], ticker), now=until)
    assert [trade.executed_value for trade in trades] == [
        Decimal("14"),
        Decimal("0.0096"),
    ]
    assert [trade.probability for trade in trades] == [Decimal("0.07"), Decimal("0.48")]
    (point,) = supported_trade_points(trades)
    assert (point.probability, point.observed_at.isoformat()) == (
        0.07,
        "2026-12-02T11:39:33+00:00",
    )


@pytest.mark.asyncio
async def test_failed_tape_refresh_carries_saved_executions_without_a_quote_fallback(
    monkeypatch,
):
    now = datetime(2026, 12, 4, 4, 19, tzinfo=timezone.utc)
    condition = "0x" + "ab" * 32
    outcome = _outcome(
        1,
        "December 31, 2027",
        0.78,
        yes_bid=0.72,
        yes_ask=0.80,
        last_updated=now,
    )
    outcome.external_id = condition + "_yes"
    market = _market([outcome], source="polymarket")
    market.external_id = condition
    market.market_metadata = {
        "clob_token_ids": ["111", "222"],
        OUTCOME_TOKEN_METADATA_KEY: {"1": "111"},
    }
    monkeypatch.setattr("app.tasks.futures_chart_series_fill.REQUEST_PAUSE_SECONDS", 0)
    trade = {
        "conditionId": condition,
        "asset": "222",
        "timestamp": int(now.timestamp()) - 35,
        "transactionHash": "observed-fill",
        "price": 0.41,
        "size": 2.85,
    }
    url = httpx.Request("GET", "https://data-api.polymarket.com/trades")
    gone = httpx.HTTPStatusError(
        "gone", request=url, response=httpx.Response(410, request=url)
    )
    service = SimpleNamespace(
        get_prices_history=AsyncMock(return_value=[]),
        get_market_trades=AsyncMock(side_effect=[[trade], gone, gone]),
    )
    first = await generic_market_history_fill.build_generic_history(
        None, market, polymarket_service=service, now=now, trade_outcome_ids={1}
    )
    later = now + timedelta(days=9)
    restored = await generic_market_history_fill.build_generic_history(
        None,
        market,
        polymarket_service=service,
        now=later,
        trade_outcome_ids={1},
        prior_trade_bank=first,
    )
    assert restored["stats"]["trade_errors"] == 1
    assert restored["outcomes"]["1"][EXECUTIONS] == first["outcomes"]["1"][EXECUTIONS]
    assert restored["outcomes"]["1"]["points"] == first["outcomes"]["1"]["points"]
    cold = await generic_market_history_fill.build_generic_history(
        None, market, polymarket_service=service, now=later, trade_outcome_ids={1}
    )
    assert cold["outcomes"] == {}


def test_chart_discards_snapshot_prices_without_an_execution_time():
    observed = datetime(2026, 12, 4, 1, tzinfo=timezone.utc)
    market = SimpleNamespace(
        source="polymarket",
        status="open",
        outcomes=[SimpleNamespace(id=1), SimpleNamespace(id=2)],
    )
    snapshots = []
    for index, reading in enumerate(READINGS):
        half_spread = min(Decimal(".12"), reading, 1 - reading)
        snapshots.append(
            SimpleNamespace(
                outcome_id=1,
                bookmaker="polymarket",
                probability=float(reading),
                captured_at=observed + timedelta(minutes=index),
                yes_bid=float(
                    max(Decimal(0), reading - half_spread - Decimal(".0001"))
                ),
                yes_ask=float(reading + half_spread),
                last_price=(
                    0.24
                    if reading == Decimal(".36")
                    else 0.89 if reading == Decimal(".83") else None
                ),
            )
        )
    sibling = SimpleNamespace(outcome_id=2, bookmaker="polymarket", probability=0.22)
    result, thin_windows = futures._project_thin_history_reads(
        market, [*snapshots, sibling], now=observed + timedelta(hours=1)
    )
    assert set(thin_windows) == {1}
    assert result == [sibling]


def test_a_single_wide_book_does_not_select_an_outcome_for_dated_trades():
    observed = datetime(2026, 12, 4, 1, tzinfo=timezone.utc)
    market = SimpleNamespace(
        source="polymarket",
        status="open",
        outcomes=[SimpleNamespace(id=1)],
    )
    wide = SimpleNamespace(
        outcome_id=1,
        bookmaker="polymarket",
        probability=0.43,
        yes_bid=0.1,
        yes_ask=0.76,
        last_price=None,
        captured_at=observed,
    )
    tight = SimpleNamespace(
        outcome_id=1,
        bookmaker="polymarket",
        probability=0.72,
        yes_bid=0.71,
        yes_ask=0.73,
        captured_at=observed + timedelta(minutes=2),
    )
    quotes, windows = futures._project_thin_history_reads(
        market, [wide, tight], now=tight.captured_at
    )
    venue = [
        SimpleNamespace(outcome_id=1, captured_at=observed + timedelta(minutes=offset))
        for offset in (-1, 1, 3)
    ]
    assert quotes == [wide, tight]
    assert windows == set()
    assert futures._without_unproved_thin_venue_quotes(venue, windows) == venue


@pytest.mark.asyncio
async def test_quote_swings_trigger_the_bounded_fill_before_a_tape_exists(monkeypatch):
    now = datetime(2026, 12, 4, 4, 19, tzinfo=timezone.utc)
    condition = "0x" + "ab" * 32
    thin = _outcome(
        1, "December 31, 2027", 0.76, yes_bid=0.72, yes_ask=0.80, last_updated=now
    )
    busy = _outcome(
        2, "December 31, 2026", 0.22, yes_bid=0.21, yes_ask=0.23, last_updated=now
    )
    thin.external_id, busy.external_id = f"{condition}_yes", "0x" + "cd" * 32 + "_yes"
    thin.team = busy.team = None
    market = _market([thin, busy], source="polymarket")
    market.market_type = "field"
    market.mutually_exclusive = False
    snapshots = [
        _snap(
            thin.id,
            now - timedelta(minutes=len(READINGS) - index),
            float(prob),
            bookmaker="polymarket",
            yes_bid=None,
            yes_ask=None,
        )
        for index, prob in enumerate(READINGS)
    ]
    snapshots.append(
        _snap(busy.id, now, 0.22, bookmaker="polymarket", yes_bid=0.21, yes_ask=0.23)
    )
    venue = futures._GenericVenueHistory()
    venue.applicable = True
    venue.state = "cold"
    _patch_history_io(monkeypatch, venue=venue)
    requested = []

    def dispatch(
        market_ref, _outcomes, _payload, chart_is_thin, _chart_is_coarse, headline_moved
    ):
        requested.append((market_ref.id, chart_is_thin, headline_moved))
        return "requested"

    monkeypatch.setattr(futures, "_plan_and_dispatch_generic_history_fill", dispatch)
    db = _Session(market, snapshots)
    with freeze_time(now):
        timeline = await futures.get_probability_timeline(market.id, hours=48, db=db)
        history = await futures.get_futures_history(
            market.id,
            hours=48,
            top_n=10,
            champion=None,
            outcome_id=None,
            db=db,
        )
    assert requested == [(market.id, True, True), (market.id, True, True)]
    headline = next(row for row in timeline["outcomes"] if row["id"] == thin.id)
    assert headline["current_probability"] is None
    assert all(thin.name not in row["outcomes"] for row in timeline["timeline"])
    assert not any(
        row["outcome_id"] == thin.id and row["history"] for row in history["outcomes"]
    )
    assert any(
        row["outcome_id"] == busy.id and row["history"] for row in history["outcomes"]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("last_trade", [0.59, None], ids=["traded", "untraded"])
async def test_both_chart_routes_keep_real_moves_and_share_the_boards_current_price(
    monkeypatch, last_trade
):
    now = datetime(2026, 12, 4, 4, 19, tzinfo=timezone.utc)
    market = _market(
        [
            _outcome(
                1,
                "December 31, 2027",
                0.76,
                yes_bid=0.72,
                yes_ask=0.80,
                last_updated=now,
            ),
            _outcome(
                2,
                "December 31, 2026",
                0.22,
                yes_bid=0.21,
                yes_ask=0.23,
                last_updated=now,
            ),
        ],
        source="polymarket",
        name="Will Juniper Vale release an album by December?",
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
        tape = [
            (first_execution, 0.957),
            (middle_execution, 0.729),
            (last_execution, last_trade),
        ]
        points = [
            VenuePoint(at, price, tier=TRADE_EXECUTION_TIER) for at, price in tape
        ]
        wanted = {at.isoformat(): price for at, price in tape}
    points.append(
        VenuePoint(last_execution + timedelta(seconds=5), 0.78, tier="polymarket_clob")
    )
    venue = futures._GenericVenueHistory()
    venue.applicable = True
    venue.state = "warm"
    venue.rows = {1: as_snapshot_rows(1, "polymarket", points)}
    _patch_history_io(monkeypatch, venue=venue)
    _stub_polymarket_bank(monkeypatch, market, points, built_at=now)
    snapshots = [
        _snap(
            1,
            first,
            0.36,
            bookmaker="polymarket",
            yes_bid=0.23,
            yes_ask=0.49,
            last_price=0.24,
        ),
        _snap(1, midpoint, 0.72, bookmaker="polymarket", yes_bid=0.60, yes_ask=0.84),
        _snap(
            1,
            last,
            0.83,
            bookmaker="polymarket",
            yes_bid=0.71,
            yes_ask=0.95,
            last_price=0.78,
        ),
        _snap(2, last, 0.22, bookmaker="polymarket", yes_bid=0.21, yes_ask=0.23),
    ]

    db = _Session(market, snapshots)
    with freeze_time(now):
        timeline = await futures.get_probability_timeline(market.id, hours=48, db=db)
        history = await futures.get_futures_history(
            market.id,
            hours=48,
            top_n=10,
            champion=None,
            outcome_id=None,
            db=db,
        )

    name = "December 31, 2027"
    assert (
        next(row for row in timeline["outcomes"] if row["name"] == name)[
            "current_probability"
        ]
        == last_trade
    )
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
