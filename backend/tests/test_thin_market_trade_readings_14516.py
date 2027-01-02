"""The reported December 2027 comb must keep real moves and drop midpoint swings."""

import asyncio
import ast
import json
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import Request, Response

from app.routes import feed, futures
from app.services.polymarket_api import PolymarketAPIService
from app.tasks import generic_market_history_fill
from app.utils import futures_market_snapshot, futures_price_screen, request_cache
from app.tasks.polymarket_token_topup import OUTCOME_TOKEN_METADATA_KEY
from app.utils.futures_dated_trades import (
    EXECUTIONS,
    TRADE_OUTCOMES,
    kalshi_trades,
    merge_executions,
    polymarket_trades,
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
from tests.test_futures_verified_title_9387 import _at, patch_attr


@contextmanager
def freeze_time(instant):
    with _at(instant), patch_attr(futures_price_screen, "datetime", futures.datetime):
        yield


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
    with freeze_time(observed):
        withheld = await futures_price_screen.withheld_price_outcome_ids_for_markets(None, [market])
    detail = futures._format_market_detail(
        market,
        unsupported_price_outcome_ids=withheld[market.id],
    )
    through_wire = futures_market_snapshot.to_plain([market], withheld)
    (card_market,) = futures_market_snapshot.from_plain(through_wire)
    assert card_market.has_dated_trade_prices is True
    assert "_snapshot_dated_trade_prices" not in card_market.market_metadata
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


def test_threshold_board_drops_stale_withheld_rung_and_keeps_dated_trade():
    now = futures.datetime.now(timezone.utc)
    executed = now - timedelta(hours=30)
    stale = _outcome(
        1,
        "1.5+ rushing TDs",
        0.60,
        yes_bid=None,
        yes_ask=None,
        last_updated=now - timedelta(days=2),
    )
    traded = _outcome(
        2, "3.5+ rushing TDs", 0.52, yes_bid=None, yes_ask=None, last_updated=now
    )
    recent = _outcome(
        3, "5.5+ rushing TDs", 0.11, yes_bid=None, yes_ask=None, last_updated=now
    )
    market = _market(
        [stale, traded, recent],
        source="polymarket",
        name="Pro Football: Test Rushing Touchdowns",
    )
    market.market_type = "field"
    market.mutually_exclusive = False
    screen = futures_price_screen.MarketPriceScreen(
        {stale.id, recent.id},
        trades={traded.id: VenuePoint(executed, 0.23, tier=TRADE_EXECUTION_TIER)},
    )

    detail = futures._format_market_detail(market, unsupported_price_outcome_ids=screen)

    rows = {row["id"]: row for row in detail["outcomes"]}
    assert rows[traded.id]["probability"] == 0.23
    assert rows[traded.id]["last_updated"] == executed.isoformat()
    assert rows[recent.id]["probability"] is None
    assert list(rows) == [traded.id, recent.id]
    assert detail["prices_withheld"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("recent", [True, False])
async def test_discover_refresh_search_and_rodeo_agree_on_the_same_marked_leg(
    monkeypatch, recent
):
    from app.models.models import FuturesMarket, GuessRodeoCard
    from app.routes import events, feed_prices, guess
    from app.utils import guess_rodeo_bank
    from tests.test_guess_rodeo_bank_and_route_14919 import _make_session, _profile, _seed_market

    now = futures.datetime.now(timezone.utc)
    db, sync_db = _make_session()
    try:
        oid = _seed_market(
            sync_db, market_id=127, name="Will Juniper Vale release an album?",
            probability=0.61, no_probability=0.39, metadata=_profile("entertainment"),
            last_updated=now, source="polymarket", external_id="0x1234",
            resolution_date=now + timedelta(days=90),
        ).id
        card = GuessRodeoCard(
            id=1270, market_id=127, outcome_id=oid, topic="Screen and music",
            prompt="Juniper Vale will release an album",
            sub="The artist last released an album in 2023.",
            tags={"source": guess_rodeo_bank.DAILY_STOCK_TAG_SOURCE},
            active=True, version=1,
        )
        sync_db.add(card)
        sync_db.commit()
        market = sync_db.get(FuturesMarket, 127)
        # Both sides are marked so an expired tape clears an already visible card.
        for outcome in market.outcomes:
            outcome.external_id = f"0x1234_{outcome.name.lower()}"
        stamp = now - timedelta(hours=2 if recent else 49)
        _stub_polymarket_bank(
            monkeypatch, market, [VenuePoint(stamp, 0.23, tier=TRADE_EXECUTION_TIER)],
            built_at=now, trade_ids=tuple(o.id for o in market.outcomes),
        )
        # The venue bank is the only I/O under test. Keep the branch's usual
        # scorers and card formatters on all three reader paths.
        monkeypatch.setattr(futures, "request_served_trade_refreshes", Mock())
        monkeypatch.setattr(feed, "_query_canonical_source_counts", AsyncMock(return_value=({}, {})))
        monkeypatch.setattr(feed, "_team_names_by_id", AsyncMock(return_value={}))
        from tests.test_feed_price_cards_9515 import result

        refresh_db = AsyncMock()
        refresh_db.execute.return_value = result([market])
        leaves, dispositions = await feed_prices._market_cards(refresh_db, [market.id], now)
        retained = await events._batch_search_withheld_prices(db, [market])
        search = events._format_futures_for_search(market, retained[market.id])
        with patch_attr(guess_rodeo_bank, "datetime", futures.datetime):
            rodeo = await guess.get_guess_rodeo_cards(Response(), limit=120, include_all=True, db=db)

        def displayed(rows):
            probability = next((o["probability"] for o in rows if o["id"] == oid), None)
            return float(probability) if probability is not None else None

        assert displayed(leaves[0]["data"]["top_outcomes"]) == (0.23 if recent else None)
        assert displayed(search["top_outcomes"]) == (0.23 if recent else None)
        if recent:
            assert dispositions[f"futures-{market.id}"] in {"updated", "withheld"}
            projected = next(o for o in leaves[0]["data"]["top_outcomes"] if o["id"] == oid)
            assert projected["price_observed_at"] == stamp.isoformat()
            assert projected["price_revision_at"] == now.isoformat()
            assert rodeo["cards"][0]["answer"] == 23
        else:
            assert dispositions[f"futures-{market.id}"] == "withheld"
            assert rodeo.status_code == 503
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_an_unreadable_tape_keeps_other_markets_and_a_refill_restores_its_price(
    monkeypatch, caplog,
):
    from fastapi import FastAPI
    from app.services.database import get_db
    from tests.test_futures_browse_faceted_withhold_6993 import _BrowseDB, _FacetedDB, _market
    from tests.test_feed_price_cards_9515 import result

    now = futures.datetime.now(timezone.utc)
    bad, healthy = _market(), _market()
    bad.source = "polymarket"
    healthy.id += 1
    healthy.source = "polymarket"
    for market in (bad, healthy):
        market.group_id = "test-board"
        market.group_type = "field"
        market.group_position = 0
        market.canonical_market_key = f"test-{market.id}"
        market.commence_time = None
        for index, outcome in enumerate(market.outcomes):
            outcome.id = market.id * 100 + index
            outcome.external_id = f"0x{market.id:x}-{index}_yes"
            outcome.last_updated = now
            outcome.current_probability = Decimal("0.4")
            outcome.current_yes_bid = Decimal("0.39")
            outcome.current_yes_ask = Decimal("0.41")
    marked = bad.outcomes[0]
    bad.market_metadata = {TRADE_OUTCOMES: {str(marked.id): marked.external_id}}
    saved = {}

    async def read(_db, ids, *, now):
        assert ids == [bad.id]
        return saved, set() if saved else {bad.id}

    monkeypatch.setattr(futures_price_screen, "_read_durable_histories", read)
    refill = Mock()
    monkeypatch.setattr(futures, "request_served_trade_refreshes", refill)
    rows = [bad, healthy]
    group_db = AsyncMock()
    group_db.execute.return_value = result(rows)

    async def get_test_db(request: Request):
        if request.url.path.endswith("/browse"):
            yield _BrowseDB(rows)
        elif request.url.path.endswith("/faceted"):
            yield _FacetedDB(rows)
        else:
            yield group_db

    app = FastAPI()
    app.include_router(futures.router, prefix="/futures")
    app.dependency_overrides[get_db] = get_test_db
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        for path, key in (("/browse", "items"), ("/faceted", "markets"), ("/groups/test-board", "markets")):
            reply = await http.get(f"/futures{path}")
            assert reply.status_code == 200, reply.text
            markets = {m["id"]: m for m in reply.json()[key]}
            assert {bad.id, healthy.id} <= markets.keys()
            prices = markets[bad.id].get("top_outcomes", markets[bad.id].get("outcomes"))
            assert all(o["probability"] is None for o in prices if o["id"] == marked.id)
        assert f"unreadable history for market {bad.id}" in caplog.text
        refill.assert_any_call({bad.id: ("polymarket", marked.external_id, None)})

        good = VenuePoint(now - timedelta(minutes=1), 0.47, tier=TRADE_EXECUTION_TIER)
        saved[bad.id] = build_payload(
            bad, {marked.id: {
                "contract": polymarket_contract(marked, token_id="123", resolved_via="fixture"),
                "points": [good],
            }}, now=now, stats={}, degraded=False
        )
        reply = await http.get("/futures/groups/test-board", params={"fresh": "true"})
        assert reply.status_code == 200
        outcomes = {
            o["id"]: o for m in reply.json()["markets"] for o in m["outcomes"]
        }
        assert outcomes[marked.id]["probability"] == 0.47
        assert outcomes[marked.id]["observed_at"] == good.observed_at.isoformat()


_APP_PATH = Path(__file__).resolve().parents[1] / "app"
_SCREEN_NAMES = {"withheld_price_outcome_ids_for_markets", "_withheld_price_outcome_ids"}
_PRICE_SCREEN_READERS = [
    ("routes.futures", "browse_futures", "served_outcome_probability"),
    ("routes.futures", "faceted_futures_search", "served_outcome_probability"),
    ("routes.futures", "list_futures_markets", "_format_market_summary"),
    ("routes.futures", "_format_market_summary", "project_dated_trade_market"),
    ("routes.futures", "get_group", "served_outcome_probability"),
    ("routes.futures", "_format_market_detail", "served_outcome_probability"),
    ("routes.futures", "_withheld_price_outcome_ids", "load_thin_midpoint_trades"),
    ("routes.feed_prices", "_market_cards", "to_plain"),
    ("utils.futures_market_snapshot", "to_plain", "project_dated_trade_outcome"),
    ("routes.feed", "_score_sports_mode_futures", "project_dated_trade_market"),
    ("routes.events", "_build_search_top_outcomes", "project_dated_trade_market"),
    ("routes.events", "_build_related_futures", "served_outcome_probability"),
    ("routes.user", "_team_outcome_prices", "project_dated_trade_outcome"),
    ("routes.user", "_query_team_futures", "project_dated_trade_outcome"),
    ("routes.containers", "_hydrate_market_cards", "_format_futures_for_search"),
    ("routes.entertainment", "_market_row", "project_dated_trade_market"),
    ("routes.league_futures", "_serialize_outcomes", "project_dated_trade_outcome"),
    ("routes.prop_families", "_withhold_refused_prices", "served_outcome_probability"),
    ("utils.discover_bundles", "produce_nfl_division_roundup", "project_dated_trade_market"),
    ("utils.container_machinery", "_load_snapshot_from_db", "_format_market_detail"),
    ("utils.same_deadline_board", "_load_markets_from_db", "project_dated_trade_market"),
    ("utils.sibling_family", "_load_markets_from_db", "project_dated_trade_market"),
    ("utils.field_band", "_load_markets_from_db", "project_dated_trade_market"),
    ("utils.field_leaders", "_load_field_leaders_from_db", "project_dated_trade_market"),
    ("utils.register_closest", "produce_register_closest", "project_dated_trade_market"),
    ("utils.yardstick_pair", "_load_markets_from_db", "project_dated_trade_market"),
    ("services.friends_round_service", "price_cards", "_site_card"),
    ("services.friends_round_service", "_site_card", "_format_futures_for_search"),
    ("services.midterms_collection", "load_midterms_cards", "project_dated_trade_market"),
    ("services.paired_metric_register", "load_live_paired_metric_sets", "project_dated_trade_market"),
    ("utils.event_awards", "AwardsEventAdapter.build_event", "project_dated_trade_market"),
    ("utils.guess_rodeo_bank", "_market_route_outcome_percents", "_format_market_detail"),
    ("utils.guess_rodeo_history", "_build_market_outcome_series", "dated_trade_points"),
    ("utils.futures_price_screen", "project_dated_trade_outcome", "served_outcome_probability"),
    ("utils.futures_price_screen", "withheld_price_outcome_ids_for_markets", "load_thin_midpoint_trades"),
    ("routes.entertainment", "get_entertainment", "_market_row"),
    ("routes.events", "_batch_search_withheld_prices", "dated_trade_points"),
    ("routes.events", "_related_futures_withheld_ids", "project_dated_trade_market"),
    ("routes.events", "_search_withheld_price_ids", "dated_trade_points"),
    ("routes.feed", "_score_futures._build_market_rows", "to_plain"),
    ("routes.futures", "_trade_supported_market_prices", "request_served_trade_refreshes"),
    ("routes.league_futures", "_page_withheld_outcome_ids", "dated_trade_points"),
    ("routes.user", "_query_team_futures._screen_db_miss_wave", "dated_trade_points"),
    ("utils.futures_price_screen", "withheld_price_outcome_ids", "withheld_price_outcome_ids_for_markets"),
    ("utils.guess_rodeo_bank", "load_served_rodeo_cards", "_market_route_outcome_percents"),
    ("utils.guess_rodeo_bank", "refresh_guess_rodeo_cards_bank", "_market_route_outcome_percents"),
    ("utils.guess_rodeo_history", "load_rodeo_outcome_history", "_build_market_outcome_series"),
    ("utils.guess_why_not_card", "diagnose_market_why_not_card", "_select_market_outcome"),
    ("utils.movement_readings", "pages_now", "dated_trade_points"),
]


class _ReaderCalls(ast.NodeVisitor):
    """Keep each call with its enclosing function, including nested readers."""

    def __init__(self):
        self.scope = []
        self.by_reader = {}
        self.screen_names = set(_SCREEN_NAMES)

    def _visit_scope(self, node):
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _visit_scope

    def visit_ImportFrom(self, node):
        self.screen_names.update(
            name.asname for name in node.names
            if name.name in _SCREEN_NAMES and name.asname
        )

    def visit_Call(self, node):
        if self.scope:
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name:
                self.by_reader.setdefault(".".join(self.scope), set()).add(name)
        self.generic_visit(node)


@lru_cache
def _module_reader_calls(path: Path) -> _ReaderCalls:
    calls = _ReaderCalls()
    calls.visit(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
    return calls


@pytest.mark.parametrize("module_name, reader, price_reader", _PRICE_SCREEN_READERS)
def test_readers_take_trade_prices_through_the_shared_screen(module_name, reader, price_reader):
    path = _APP_PATH.joinpath(*module_name.split(".")).with_suffix(".py")
    assert price_reader in _module_reader_calls(path).by_reader[reader]


def test_every_price_screen_caller_has_a_trade_price_guard():
    guarded = {(module, reader) for module, reader, _ in _PRICE_SCREEN_READERS}
    missing = []
    for path in _APP_PATH.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if not any(name in source for name in _SCREEN_NAMES):
            continue
        module = ".".join(path.relative_to(_APP_PATH).with_suffix("").parts)
        calls = _module_reader_calls(path)
        for reader, names in calls.by_reader.items():
            if names & calls.screen_names and (module, reader) not in guarded:
                missing.append(f"app.{module}.{reader}")
    assert not missing, f"Add a dated-trade guard for these price screen callers: {sorted(missing)}"


def test_rodeo_history_uses_execution_times_and_ignores_the_marked_quote():
    from app.utils.guess_rodeo_history import _build_market_outcome_series

    now = futures.datetime.now(timezone.utc)
    stamp = now - timedelta(hours=4)
    execution = VenuePoint(stamp, 0.23, tier=TRADE_EXECUTION_TIER)
    screened = futures_price_screen.MarketPriceScreen(
        trades={1: execution}, history={1: (execution,)}
    )
    market = _market([
        _outcome(1, "Yes", 0.64, yes_bid=0.63, yes_ask=0.65, last_updated=now)
    ], source="polymarket")
    quote = _snap(1, stamp + timedelta(hours=2), 0.64, bookmaker="polymarket")
    series = _build_market_outcome_series(
        market, [quote], [1], market_withheld_ids=screened, now=now,
        window_start=now - timedelta(days=2), bucket_seconds=3600,
    )
    assert series == {1: [(stamp, 0.23, 23)]}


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
        "condition_id": condition,
        "token_id": no_token,
        "timestamp": int(at.timestamp()),
        "transaction_hash": "observed-fill",
        "price": 0.41,
        "size": 2.85,
    }
    service = SimpleNamespace(
        get_market_trades=AsyncMock(
            return_value=[
                fill,
                dict(fill),
                dict(fill, condition_id="some-other-condition"),
                dict(fill, token_id="unproved-token"),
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


@pytest.mark.asyncio
async def test_polymarket_client_accepts_the_captured_v2_page_and_reads_it_once():
    # Field names, types, and pagination from Fable's sanitized Dec 8 capture.
    # https://github.com/alexander-bain/bainluck/pull/14694#issuecomment-7531298209
    path = Path(__file__).parent / "fixtures" / "polymarket_v2_trades_14516.json"
    captured = json.loads(path.read_text())
    yes, no = captured["data"]
    calls = []

    def venue(request):
        calls.append(request)
        assert request.url.path == "/v2/trades"
        assert dict(request.url.params) == {"condition": yes["condition_id"], "limit": "100"}
        return httpx.Response(200, json=captured)

    async with httpx.AsyncClient(transport=httpx.MockTransport(venue)) as http:
        service = PolymarketAPIService.__new__(PolymarketAPIService)
        service.gamma_client = http
        rows = await service.get_market_trades(yes["condition_id"])
    # The refresh is bounded to the first, newest page even when a cursor exists.
    assert len(calls) == 1
    tape = polymarket_trades(rows, yes["condition_id"], yes["token_id"], no["token_id"])
    assert [fill.at for fill in tape] == [
        datetime.fromtimestamp(row["timestamp"], timezone.utc) for row in captured["data"]
    ]
    assert [fill.probability for fill in tape] == [Decimal("0.41"), Decimal("0.4100000067")]
    (point,) = supported_trade_points(tape)
    assert point.observed_at == datetime.fromtimestamp(no["timestamp"], timezone.utc)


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
@pytest.mark.parametrize("provider_status", [410, 429])
async def test_failed_tape_refresh_carries_saved_executions_without_a_quote_fallback(
    monkeypatch, provider_status,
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
        "condition_id": condition,
        "token_id": "222",
        "timestamp": int(now.timestamp()) - 35,
        "transaction_hash": "observed-fill",
        "price": 0.41,
        "size": 2.85,
    }
    url = httpx.Request("GET", "https://data-api.polymarket.com/v2/trades")
    error = httpx.HTTPStatusError(
        "trade request failed", request=url, response=httpx.Response(provider_status, request=url)
    )
    unparseable = [dict(trade, token_id=None)]
    service = SimpleNamespace(
        get_prices_history=AsyncMock(return_value=[]),
        get_market_trades=AsyncMock(side_effect=[[trade], error, unparseable, []]),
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
    confirmed: set[int] = set()
    cold = await generic_market_history_fill.build_generic_history(
        None, market, polymarket_service=service, now=later, trade_outcome_ids={1},
        confirmed_trade_outcomes=confirmed,
    )
    assert cold["outcomes"] == {}
    assert cold["stats"]["trade_errors"] == 1
    assert confirmed == set()

    empty = await generic_market_history_fill.build_generic_history(
        None, market, polymarket_service=service, now=later, trade_outcome_ids={1},
        confirmed_trade_outcomes=confirmed,
    )
    assert empty["outcomes"]["1"][EXECUTIONS] == []
    assert confirmed == {1}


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
