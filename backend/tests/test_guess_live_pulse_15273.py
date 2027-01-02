"""Today's Calls Live Pulse: which of the day's cards settled, moved or close soon (#15273).

And the one live call for tonight: which games it offers, and how one of them stands.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from itertools import permutations
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import (
    Event,
    FuturesMarket,
    FuturesOutcome,
    GuessDailyEdition,
    Sport,
)
from app.routes import feed, feed_prices, futures
from app.routes import guess_live_pulse as route
from app.services.database import get_db
from app.utils.feed_scoring import format_event_data
from app.utils.futures_price_screen import zero_bid_outcome_ids
from app.utils.guess_live_pulse import (
    build_live_pulse,
    call_state,
    find_follow_ups,
    frozen_answers,
    tonight_games,
    with_card_numbers,
)
from app.utils.hero_probability import HeroReading
from app.utils.resolution_authority import (
    AUTHORITATIVE_SOURCES,
    CALIBRATION_TRUTH_ELIGIBLE_SOURCES,
    PRICE_DERIVED_SOURCES,
)


@compiles(JSONB, "sqlite")
def _jsonb(_type, _compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array(_type, _compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


DAY = date(2024, 7, 15)
FROZEN = datetime(2024, 7, 15, 8, 0, tzinfo=timezone.utc)
NOW = datetime(2024, 7, 15, 20, 0, tzinfo=timezone.utc)
FAR = NOW + timedelta(days=30)
GRADE = "api_settlement"
#: A grade of our own, which says who won but not what a voided market paid.
OWN_GRADE = min(CALIBRATION_TRUTH_ELIGIBLE_SOURCES - AUTHORITATIVE_SOURCES)
#: A grade that was read off the price.
PRICE_GRADE = min(PRICE_DERIVED_SOURCES)


def _card(
    card: str, market: int, percent: int, name: str = "Yes", place: int = 1
) -> dict:
    return {
        "card_id": card,
        "market_id": market,
        "outcome_id": market * 10 + place,
        "outcome_name": name,
        "probability": percent / 100,
        "percent": percent,
        "representation": "source",
        "outcome_last_updated": FROZEN.isoformat(),
    }


def _outcome(
    market: int, name: str, chance: float | None, place: int = 1, **more
) -> dict:
    return {
        "id": market * 10 + place,
        "market_id": market,
        "external_id": f"made-up-{market}-{place}",
        "name": name,
        "current_probability": chance,
        "is_winner": False,
        "resolution_source": None,
        "last_updated": NOW - timedelta(minutes=20),
        **more,
    }


def _market(market: int, *outcomes: dict, **more) -> dict:
    return {
        "id": market,
        "name": f"Made-up market {market}",
        "source": "polymarket",
        "external_id": f"made-up-{market}",
        "status": "open",
        "settled_at": None,
        "market_metadata": None,
        "event_id": None,
        "event_starts_at": None,
        "resolution_date": FAR,
        "mutually_exclusive": True,
        "outcomes": list(outcomes),
        **more,
    }


def _binary(market: int, chance: float, **more) -> dict:
    outcomes = (
        _outcome(market, "Yes", chance),
        _outcome(market, "No", round(1 - chance, 4), 2),
    )
    return _market(market, *outcomes, **more)


def _over(market: int, won: bool, **more) -> dict:
    grade = {"resolution_source": GRADE}
    return _market(
        market,
        _outcome(market, "Yes", float(won), is_winner=won, **grade),
        _outcome(market, "No", float(not won), 2, is_winner=not won, **grade),
        **{"status": "resolved", "settled_at": NOW - timedelta(hours=1), **more},
    )


def _row(market: dict) -> FuturesMarket:
    """The market as the page's own code reads it."""
    fields = {
        k: v for k, v in market.items() if k not in ("outcomes", "event_starts_at")
    }
    return FuturesMarket(
        **fields,
        category="other",
        outcomes=[FuturesOutcome(**out) for out in market["outcomes"]],
    )


def _page(market: dict) -> dict:
    row = _row(market)
    return futures._format_market_detail(row, [], zero_bid_outcome_ids(row))


def _pulse(
    cards: list[dict], *markets: dict, now: datetime = NOW, **pages: dict
) -> list[dict]:
    stored = {market["id"]: market for market in markets}
    served = {
        i: _page(market) for i, market in stored.items() if market["status"] == "open"
    }
    for key, change in pages.items():
        served[int(key.strip("_"))].update(change)
    return build_live_pulse(
        frozen_answers(cards), stored, served, frozen_at=FROZEN, now=now
    )


def test_a_card_that_moved():
    assert _pulse([_card("e1", 7, 40)], _binary(7, 0.58)) == [
        {
            "card_id": "e1",
            "market_id": 7,
            "outcome_name": "Yes",
            "title": "Made-up market 7",
            "status": "moved",
            "frozen_percent": 40,
            "frozen_display": "40%",
            "now_percent": 58,
            "now_display": "58%",
            "delta_pp": 18,
            "closes_at": FAR.isoformat(),
            "href": "/futures/7",
        }
    ]


@pytest.mark.parametrize(
    ("chance", "delta"),
    [(0.4, None), (0.41, None), (0.39, None), (0.42, 2), (0.38, -2)],
)
def test_two_points_are_a_move(chance, delta):
    found = _pulse([_card("e1", 7, 40)], _binary(7, chance))
    assert [item["delta_pp"] for item in found] == ([] if delta is None else [delta])


def test_the_percent_is_the_pages_share_of_the_whole_field():
    """62.5 and 41.5 are 104 together, so the page prints 60 and 40."""
    market = _market(7, _outcome(7, "Ash", 0.625), _outcome(7, "Birch", 0.415, 2))
    page_row, _ = _page(market)["outcomes"]
    (item,) = _pulse([_card("e1", 7, 50, "Ash")], market)
    assert item["now_percent"] == page_row["rendered_percent"] == 60
    assert item["now_display"] == "60%"


@pytest.mark.parametrize(
    ("chance", "frozen", "display"),
    [(0.996, 90, ">99%"), (0.004, 10, "<1%"), (0.99, 90, "99%")],
)
def test_an_open_price_is_never_a_result(chance, frozen, display):
    (item,) = _pulse([_card("e1", 7, frozen)], _binary(7, chance))
    assert (item["status"], item["now_display"]) == ("moved", display)


@pytest.mark.parametrize(
    ("won", "display", "delta"), [(True, "100%", 60), (False, "0%", -40)]
)
def test_a_result(won, display, delta):
    (item,) = _pulse([_card("e1", 7, 40)], _over(7, won))
    assert (item["status"], item["now_display"]) == ("settled", display)
    assert (item["delta_pp"], item["closes_at"]) == (delta, None)


def test_a_win_counts_before_the_market_is_marked_over():
    market = _over(7, True, status="open", settled_at=None)
    assert _pulse([_card("e1", 7, 40)], market)[0]["status"] == "settled"


def test_a_loss_counts_only_once_the_market_is_noted_as_settled():
    card = [_card("e1", 7, 40)]
    assert _pulse(card, _over(7, False, status="open"))[0]["now_display"] == "0%"
    assert _pulse(card, _over(7, False, status="open", settled_at=None)) == []


def test_a_grade_of_our_own_counts_when_nothing_was_voided():
    market = _regraded(resolution_source=OWN_GRADE) | {"source": "kalshi"}
    assert _pulse([_card("e1", 7, 40)], market)[0]["now_display"] == "100%"


def _regraded(**change) -> dict:
    market = _over(7, True)
    market["outcomes"][0].update(change)
    return market


@pytest.mark.parametrize(
    "market",
    [
        _over(7, True, settled_at=FROZEN),
        _over(7, True, settled_at=FROZEN - timedelta(days=1)),
        _over(7, True, status="cancelled"),
        _over(7, True, status="voided"),
        _over(7, True, source="kalshi", market_metadata={"venue_voided": True})
        | {
            "outcomes": [
                _outcome(7, "Yes", 1.0, is_winner=True, resolution_source=OWN_GRADE)
            ]
        },
        _regraded(resolution_source=PRICE_GRADE),
        _regraded(is_winner=None),
        _regraded(resolution_source=None),
        _regraded(resolution_source="ungradeable_result"),
        _regraded(current_probability=0.5),
        _regraded(current_probability=0.0),
        _regraded(current_probability=None),
    ],
)
def test_a_result_that_is_old_or_not_certain_is_left_out(market):
    assert _pulse([_card("e1", 7, 40)], market) == []


def test_a_result_with_no_settled_time_is_new():
    """The card was open when it was frozen, and an empty time means that nobody noted it."""
    assert len(_pulse([_card("e1", 7, 40)], _over(7, True, settled_at=None))) == 1


@pytest.mark.parametrize(
    ("bid", "ask", "shown"), [(0, 0.8, False), (0.65, 0.75, True), (None, None, True)]
)
def test_an_answer_that_nobody_bids_on_is_left_out(bid, ask, shown):
    market = _binary(7, 0.7, source="kalshi")
    market["outcomes"][0].update(current_yes_bid=bid, current_yes_ask=ask)
    market["outcomes"][1].update(current_yes_bid=0.25, current_yes_ask=0.35)
    assert bool(_pulse([_card("e1", 7, 40)], market)) is shown


@pytest.mark.parametrize(
    ("age", "shown"),
    [
        (timedelta(0), True),
        (timedelta(hours=24), True),
        (timedelta(hours=24, seconds=1), False),
        (timedelta(seconds=-1), False),
    ],
)
def test_an_old_price_is_left_out(age, shown):
    market = _binary(7, 0.7)
    for out in market["outcomes"]:
        out["last_updated"] = NOW - age
    assert bool(_pulse([_card("e1", 7, 40)], market)) is shown


@pytest.mark.parametrize(
    "change",
    [
        {"status": "resolved"},
        {"status": "withdrawn"},
        {"resolution_date": NOW.isoformat()},
        {"outcomes": []},
    ],
)
def test_a_page_with_no_live_price_is_left_out(change):
    assert _pulse([_card("e1", 7, 40)], _binary(7, 0.7), _7=change) == []


@pytest.mark.parametrize(
    "change",
    [
        {"probability": None},
        {"probability": 1.0},
        {"probability": 0.0},
        {"last_updated": None},
        {"is_out": True},
        {"is_winner": True},
        {"kalshi_no_bid": True},
        {"source_mark": {"state": "unsupported"}},
        {"rendered_percent": "70"},
        {"rendered_percent": 101},
    ],
)
def test_an_answer_that_the_page_holds_back_is_left_out(change):
    market = _binary(7, 0.7)
    rows = _page(market)["outcomes"]
    rows[0].update(change)
    assert _pulse([_card("e1", 7, 40)], market, _7={"outcomes": rows}) == []


def test_a_market_that_is_suspended_or_unread_is_left_out():
    market = _binary(7, 0.7)
    page = _page(market)
    cards = frozen_answers([_card("e1", 7, 40)])
    both = {"frozen_at": FROZEN, "now": NOW}
    assert build_live_pulse(cards, {7: market}, {7: page}, **both)
    for status in ("suspended", "withdrawn", ""):
        stopped = {7: market | {"status": status}}
        assert build_live_pulse(cards, stopped, {7: page}, **both) == []
    assert build_live_pulse(cards, {7: market}, {}, **both) == []
    assert build_live_pulse(cards, {}, {7: page}, **both) == []


@pytest.mark.parametrize(
    ("close", "game", "expected"),
    [
        (timedelta(hours=48), None, timedelta(hours=48)),
        (timedelta(hours=48, seconds=1), None, None),
        (timedelta(days=9), timedelta(hours=3), timedelta(hours=3)),
        (timedelta(hours=9), timedelta(hours=-3), timedelta(hours=9)),
        (timedelta(days=9), timedelta(hours=-3), None),
        (timedelta(hours=2), timedelta(hours=3), timedelta(hours=2)),
    ],
)
def test_an_unmoved_card_that_closes_or_starts_soon(close, game, expected):
    market = _binary(7, 0.41, resolution_date=NOW + close)
    if game is not None:
        market |= {"event_id": 55, "event_starts_at": NOW + game}
    found = _pulse([_card("e1", 7, 40)], market)
    assert [(i["status"], i["closes_at"]) for i in found] == (
        [("closing_soon", (NOW + expected).isoformat())] if expected else []
    )


def test_the_link_goes_to_the_game_or_to_the_market():
    card = [_card("e1", 7, 40)]
    market = _binary(7, 0.7)
    assert _pulse(card, market | {"event_id": 55})[0]["href"] == "/events/55"
    assert (
        _pulse(card, market, _7={"canonical_market_id": 9})[0]["href"] == "/futures/9"
    )
    assert _pulse(card, _over(7, True, event_id=55))[0]["href"] == "/events/55"


def test_the_order_is_results_then_moves_then_deadlines_whatever_the_input_order():
    soon = {"resolution_date": NOW + timedelta(hours=5)}
    sooner = {"resolution_date": NOW + timedelta(hours=2)}
    cards = [
        _card("a", 1, 40),
        _card("b", 2, 40),
        _card("c", 3, 40),
        _card("d", 4, 40),
        _card("e", 5, 95),
    ]
    markets = [
        _binary(1, 0.41, **soon),
        _binary(2, 0.41, **sooner),
        _binary(3, 0.5),
        _binary(4, 0.1),
        _over(5, True),
    ]
    for order in permutations(range(5)):
        found = _pulse([cards[i] for i in order], *(markets[i] for i in order))
        assert [item["card_id"] for item in found] == ["e", "d", "c"]
    quiet = _pulse(cards[:3], *markets[:3])
    assert [item["card_id"] for item in quiet] == ["c", "b", "a"]


def test_equal_moves_go_by_deadline_and_then_by_the_cards_order():
    cards = [_card("a", 1, 40), _card("b", 2, 60), _card("c", 3, 40)]
    markets = [
        _binary(1, 0.5),
        _binary(2, 0.5),
        _binary(3, 0.5, resolution_date=FAR - timedelta(days=1)),
    ]
    assert [item["card_id"] for item in _pulse(cards, *markets)] == ["c", "a", "b"]


def test_a_point_does_not_go_before_a_sooner_deadline():
    cards = [_card("a", 1, 40), _card("b", 2, 41)]
    later, sooner = (NOW + timedelta(hours=hours) for hours in (5, 2))
    markets = [
        _binary(1, 0.41, resolution_date=later),
        _binary(2, 0.41, resolution_date=sooner),
    ]
    found = [(item["card_id"], item["delta_pp"]) for item in _pulse(cards, *markets)]
    assert found == [("b", 0), ("a", 1)]


def test_one_follow_up_for_a_card_with_two_markets():
    cards = [_card("versus", 1, 40), _card("versus", 2, 20)]
    (item,) = _pulse(cards, _binary(1, 0.6), _binary(2, 0.7))
    assert item["market_id"] == 2


def test_one_follow_up_for_a_card_and_for_a_page():
    field = _market(7, _outcome(7, "Ash", 0.6), _outcome(7, "Birch", 0.4, 2))
    cards = [
        _card("lead", 7, 30, "Ash"),
        _card("lead", 7, 65, "Birch", 2),
        _card("x", 7, 45, "Ash"),
    ]
    (item,) = _pulse(cards, field)
    assert (item["card_id"], item["outcome_name"], item["delta_pp"]) == (
        "lead",
        "Ash",
        30,
    )
    game = {"event_id": 55}
    cards = [_card("a", 1, 40), _card("b", 2, 40)]
    assert len(_pulse(cards, _binary(1, 0.6, **game), _binary(2, 0.7, **game))) == 1


def test_an_answer_is_found_by_number_and_else_by_a_name_that_only_one_has():
    market = _market(7, _outcome(7, "Ash", 0.6), _outcome(7, "Birch", 0.4, 2))
    renumbered = _card("e1", 7, 40, " ash ", place=9)
    assert _pulse([renumbered], market)[0]["now_percent"] == 60
    assert _pulse([_card("e1", 7, 40, "Old name")], market)[0]["now_percent"] == 60
    assert _pulse([_card("e1", 7, 40, "Cedar", place=9)], market) == []
    twins = _market(7, _outcome(7, "Ash", 0.6), _outcome(7, "Ash", 0.4, 2))
    assert _pulse([renumbered], twins) == []


def test_the_whole_edition_has_the_same_order_and_the_three_are_its_first():
    numbers = range(1, 7)
    cards = [_card(f"c{i}", i, 40) for i in numbers]
    cards += [_card("c1", 7, 30), _card("twin", 8, 20)]
    markets = {i: _binary(i, 0.4 + i / 20) for i in numbers}
    # A second market of card 1, and a card whose market is about the same game as card 6.
    markets |= {7: _binary(7, 0.9), 8: _binary(8, 0.5, event_id=55)}
    markets[6] |= {"event_id": 55}
    pages = {i: _page(market) for i, market in markets.items()}
    both = (frozen_answers(cards), markets, pages)
    found = find_follow_ups(*both, frozen_at=FROZEN, now=NOW)
    assert [item["card_id"] for item in found] == ["c1", "c6", "c5", "c4", "c3", "c2"]
    assert build_live_pulse(*both, frozen_at=FROZEN, now=NOW) == found[:3]


def test_a_follow_up_has_its_cards_place_in_the_published_pack():
    found = [{"card_id": "b", "title": "B"}, {"card_id": "a"}, {"card_id": "gone"}]
    pack = {"cards": [{"id": "a"}, "no card", {"id": "b"}, {"id": "b"}, {}]}
    assert with_card_numbers(found, pack) == [
        {"card_id": "b", "title": "B", "card_number": 3},
        {"card_id": "a", "card_number": 1},
    ]
    assert "card_number" not in found[0]
    for broken in (None, "text", {}, {"cards": None}, {"cards": {"a": 1}}):
        assert with_card_numbers(found, broken) == []


@pytest.mark.parametrize(
    "snapshot",
    [
        None,
        "text",
        {},
        [
            None,
            4,
            {"_writer_meta": True, "card_id": "a", "market_id": 7, "percent": 40},
        ],
        [_card("", 7, 40)],
        [_card("a", 7, 40) | {"market_id": True}],
        [_card("a", 7, 40) | {"market_id": 0}],
        [_card("a", 7, 40) | {"percent": None}],
        [_card("a", 7, 40) | {"percent": 100}],
        [_card("a", 7, 40) | {"percent": 0}],
        [_card("a", 7, 40) | {"percent": "40"}],
    ],
)
def test_a_snapshot_row_without_a_card_is_skipped(snapshot):
    assert frozen_answers(snapshot) == []


# --- the address ---------------------------------------------------------------------------


class _Session:
    """The app's session over a SQLite one, with its queries counted."""

    def __init__(self, session):
        self.session = session
        self.rolled_back = 0

    async def execute(self, statement, params=None):
        return self.session.execute(statement, params or {})

    async def rollback(self):
        self.rolled_back += 1


@pytest.fixture
def site(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    waiting, made = [GuessDailyEdition.__table__, FuturesOutcome.__table__], {}
    while waiting:
        table = waiting.pop()
        if table.key not in made:
            made[table.key] = table
            waiting += [key.column.table for key in table.foreign_keys]
    for table in made.values():
        table.create(engine, checkfirst=True)
    held = SimpleNamespace(pages={}, reads=[], broken=set(), queries=[], redis=None)
    held.db = _Session(sessionmaker(bind=engine)())
    event.listen(engine, "before_cursor_execute", lambda *a: held.queries.append(a[2]))

    def store(*markets, day=DAY, cards=(), pack=None):
        for market in markets:
            held.db.session.add(_row(market))
            held.pages[market["id"]] = _page(market)
        held.db.session.add(
            GuessDailyEdition(
                day_pt=day,
                edition_code=f"T{day:%m%d}",
                frozen_at=FROZEN,
                pack_json=pack or {"cards": []},
                source_snapshot=list(cards),
            )
        )
        held.db.session.commit()
        held.queries.clear()

    async def read(_db, market_ids):
        held.reads += market_ids
        await asyncio.sleep(0)
        if held.broken & set(market_ids):
            raise OperationalError("read", {}, Exception("down"))
        return {i: held.pages[i] for i in market_ids}

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    held.store, held.clock = store, 1000.0
    monkeypatch.setattr(route, "load_site_market_details", read)
    monkeypatch.setattr(route, "datetime", _Clock)
    monkeypatch.setattr(route, "time", SimpleNamespace(monotonic=lambda: held.clock))
    monkeypatch.setattr(route, "_kept", {})
    monkeypatch.setattr(route, "_kept_games", {})
    monkeypatch.setattr(route, "_get_async_rl_redis", lambda: held.redis)

    async def db():
        yield held.db

    app.dependency_overrides[get_db] = db
    yield held
    app.dependency_overrides.pop(get_db, None)


async def _read(*paths: str, **more) -> list[httpx.Response]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        paths = [f"/api/guess/daily/{path}" for path in paths]
        return await asyncio.gather(*(client.get(path, **more) for path in paths))


async def _get(day: object = DAY, times: int = 1, **more) -> list[httpx.Response]:
    return await _read(*[f"{day}/live-pulse"] * times, **more)


@pytest.mark.asyncio
async def test_the_address_serves_the_follow_ups_and_reads_no_page_of_a_market_that_is_over(
    site,
):
    site.db.session.add(Sport(id=1, key="made_up", name="Made up"))
    site.db.session.add(
        Event(
            id=55,
            sport_id=1,
            home_team_name="Ash",
            away_team_name="Birch",
            commence_time=NOW + timedelta(hours=3),
        )
    )
    site.store(
        _binary(1, 0.6),
        _over(2, True),
        _binary(3, 0.4, event_id=55),
        cards=[
            _card("a", 1, 40),
            _card("b", 2, 30),
            _card("c", 3, 40),
            {"_writer_meta": True},
        ],
        pack={
            "asOf": "Mon Jul 15, 9:00 AM PT",
            "cards": [{"id": "a"}, {"id": "b"}, {"id": "z"}],
        },
    )
    (res,) = await _get()
    assert res.status_code == 200
    body = res.json()
    assert {key: body[key] for key in ("day", "frozen_at", "checked_at", "as_of")} == {
        "day": "2024-07-15",
        "frozen_at": FROZEN.isoformat(),
        "checked_at": NOW.isoformat(),
        # The phone keeps this line with its answers, and so knows a replaced set.
        "as_of": "Mon Jul 15, 9:00 AM PT",
    }
    assert [(i["card_id"], i["status"], i["href"]) for i in body["items"]] == [
        ("b", "settled", "/futures/2"),
        ("a", "moved", "/futures/1"),
        ("c", "closing_soon", "/events/55"),
    ]
    assert body["items"][2]["closes_at"] == (NOW + timedelta(hours=3)).isoformat()
    # Card "c" is not in the pack, so nobody can have answered it.
    assert body["cards"] == [
        {**body["items"][0], "card_number": 2},
        {**body["items"][1], "card_number": 1},
    ]
    assert all("card_number" not in item for item in body["items"])
    assert site.reads == [1, 3]
    assert len(site.queries) == 3
    assert all(query.lstrip().upper().startswith("SELECT") for query in site.queries)


@pytest.mark.asyncio
async def test_one_build_serves_everyone_for_a_minute(site):
    site.store(_binary(1, 0.6), cards=[_card("a", 1, 40)])
    answers = await _get(times=20)
    assert {res.text for res in answers} == {answers[0].text}
    site.clock += 59.9
    await _get()
    assert (site.reads, len(site.queries)) == ([1], 3)
    site.clock += 0.2
    await _get()
    assert (site.reads, len(site.queries)) == ([1, 1], 6)


@pytest.mark.asyncio
async def test_the_minute_is_shared_through_redis_and_each_day_has_its_own(site):
    kept = {}

    class _Redis:
        async def get(self, key):
            return kept.get(key)

        async def set(self, key, body, ex):
            assert ex == 60
            kept[key] = body.encode()

    site.redis = _Redis()
    before = DAY - timedelta(days=1)
    site.store(_binary(1, 0.6), cards=[_card("a", 1, 40)])
    site.store(day=before)
    (first,) = await _get()
    route._kept.clear()  # another server process
    (second,) = await _get()
    assert (
        first.json() == second.json() == json.loads(kept[f"{route.CACHE_PREFIX}{DAY}"])
    )
    assert site.reads == [1]
    assert (await _get(before))[0].json()["items"] == []


@pytest.mark.asyncio
async def test_the_address_lists_every_follow_up_and_an_older_kept_answer_is_not_served(
    site,
):
    numbers = range(1, 8)
    site.store(
        *(_binary(i, 0.5 + i / 20) for i in numbers),
        cards=[_card(f"c{i}", i, 40) for i in numbers],
        pack={"cards": [{"id": f"c{i}"} for i in numbers]},
    )

    class _Redis:
        async def get(self, key):
            """What a server that has no ``cards`` yet kept, at this address or the last."""
            return json.dumps({"day": str(DAY), "items": []})

        async def set(self, *_args, **_more):
            pass

    site.redis = _Redis()
    body = (await _get())[0].json()
    assert [card["card_number"] for card in body["cards"]] == [7, 6, 5, 4, 3, 2, 1]
    assert [item["card_id"] for item in body["items"]] == ["c7", "c6", "c5"]
    assert route.CACHE_PREFIX == "guess_pub:live_pulse:v2:"


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", ["get", "set", "body"])
async def test_a_broken_redis_does_not_break_the_address(site, broken):
    class _Redis:
        async def get(self, _key):
            if broken == "get":
                raise ConnectionError
            return b"{" if broken == "body" else None

        async def set(self, *_args, **_more):
            if broken == "set":
                raise ConnectionError

    site.redis = _Redis()
    site.store(_binary(1, 0.6), cards=[_card("a", 1, 40)])
    for _ in range(2):
        (res,) = await _get()
        assert len(res.json()["items"]) == 1
    assert site.reads == [1]


@pytest.mark.asyncio
async def test_it_is_the_same_for_everybody_and_sets_no_cookie(site):
    site.store(_binary(1, 0.6), cards=[_card("a", 1, 40)])
    (plain,) = await _get()
    route._kept.clear()
    (known,) = await _get(
        headers={
            "Authorization": "Bearer made-up",
            "Cookie": "who=me",
            "X-Forwarded-For": "1.2.3.4",
        }
    )
    assert plain.text == known.text
    for res in (plain, known):
        assert res.headers["cache-control"] == "public, max-age=60"
        assert "set-cookie" not in res.headers
    (operation,) = app.openapi()["paths"][
        "/api/guess/daily/{day_pt}/live-pulse"
    ].items()
    assert operation[0] == "get"
    assert [(p["name"], p["in"]) for p in operation[1]["parameters"]] == [
        ("day_pt", "path")
    ]


@pytest.mark.asyncio
async def test_a_day_without_a_published_edition_is_not_an_empty_day(site):
    site.store(pack={"status": "draft"}, cards=[_card("a", 1, 40)])
    site.store(day=DAY + timedelta(days=1))
    site.store(day=DAY - timedelta(days=1))
    for day in (DAY, DAY + timedelta(days=1), DAY - timedelta(days=2)):
        (res,) = await _get(day)
        assert (res.status_code, res.headers["cache-control"]) == (404, "no-store")
    (res,) = await _get(DAY - timedelta(days=1))
    assert (res.status_code, res.json()["items"]) == (200, [])
    assert (await _get("yesterday"))[0].status_code == 422
    assert route._kept.keys() == {"2024-07-14"}


@pytest.mark.asyncio
async def test_one_market_that_cannot_be_read_does_not_cost_the_others(site):
    site.store(
        _binary(1, 0.6), _binary(2, 0.7), cards=[_card("a", 1, 40), _card("b", 2, 40)]
    )
    site.broken = {1}
    (res,) = await _get()
    assert [item["card_id"] for item in res.json()["items"]] == ["b"]
    assert site.db.rolled_back == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("won", [True, False])
@pytest.mark.parametrize("open_first", [True, False])
@pytest.mark.parametrize("settled", [1, 2, 14])
async def test_results_are_shown_when_no_open_market_can_be_read(
    site, settled, open_first, won
):
    """A result is stored, so it does not wait for the page of another market."""
    over = [_over(i, won) for i in range(2, settled + 2)]
    cards = [_card(f"s{market['id']}", market["id"], 40) for market in over]
    still_open = _card("open", 1, 40)
    cards = [still_open, *cards] if open_first else [*cards, still_open]
    site.store(_binary(1, 0.6), *over, cards=cards)
    site.broken = {1}
    (res,) = await _get()
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) == min(settled, 3)
    assert {item["status"] for item in items} == {"settled"}
    assert {item["now_display"] for item in items} == {"100%" if won else "0%"}
    assert site.reads == [1]


@pytest.mark.asyncio
async def test_one_page_that_was_read_and_did_not_move_is_an_answer(site):
    site.store(
        _binary(1, 0.6), _binary(2, 0.4), cards=[_card("a", 1, 40), _card("b", 2, 40)]
    )
    site.broken = {1}
    (res,) = await _get()
    assert (res.status_code, res.json()["items"]) == (200, [])


@pytest.mark.asyncio
async def test_an_old_result_does_not_pass_for_an_answer(site):
    """Nothing to show and no page read: that is unknown, and not "nothing happened"."""
    old = _over(2, True, settled_at=FROZEN - timedelta(days=1))
    site.store(_binary(1, 0.6), old, cards=[_card("open", 1, 40), _card("old", 2, 40)])
    site.broken = {1}
    (res,) = await _get()
    assert (res.status_code, res.headers["cache-control"]) == (503, "no-store")
    assert route._kept == {}
    site.broken = set()
    assert [i["card_id"] for i in (await _get())[0].json()["items"]] == ["open"]


@pytest.mark.asyncio
async def test_a_failed_read_is_not_kept(site):
    site.store(_binary(1, 0.6), cards=[_card("a", 1, 40)])
    site.broken = {1}
    (res,) = await _get()
    assert (res.status_code, res.headers["cache-control"]) == (503, "no-store")
    site.broken = set()
    assert len((await _get())[0].json()["items"]) == 1


# --- the one live call ----------------------------------------------------------------------


def _game(
    number: int = 1,
    chance: float | None = 0.61,
    starts_in: timedelta = timedelta(hours=3),
    *,
    sport: str = "basketball_nba",
    source: str = "blend",
    result: str | None = None,
    **change,
) -> dict:
    """One game's card, as the feed's own serializer builds it."""
    hero = (
        HeroReading(chance, round(1 - chance, 6), source, result)
        if chance is not None
        else None
    )
    fields = {
        "event_id": number,
        "external_id": None,
        "sport_key": sport,
        "sport_name": "NBA",
        "home_team": f"Ash {number}",
        "away_team": f"Birch {number}",
        "commence_time": NOW + starts_in,
        "status": "scheduled",
        "home_score": None,
        "away_score": None,
        "current_home_prob": chance,
        "current_away_prob": hero.away_probability if hero else None,
        "current_draw_prob": None,
        "opening_home_prob": 0.5,
        "opening_away_prob": 0.5,
        "opening_favorite": None,
        "win_probability_sources": None,
        "prob_source": None,
        "game_clock": None,
        "period": None,
        "broadcast_info": None,
        "highlight_label": None,
        "raw_ei": None,
        "inline_tags": [],
        "ended_at": None,
        "hero": hero,
    }
    data = format_event_data(**{k: change.pop(k, v) for k, v in fields.items()})
    return {"type": "event", "score": 50, "data": data | change}


def test_a_game_for_tonight_has_the_sports_tabs_numbers():
    card = _game(7, 0.614)
    assert tonight_games([[card]], NOW) == [
        {
            "event_id": 7,
            "sport": "basketball_nba",
            "sport_name": "NBA",
            "starts_at": (NOW + timedelta(hours=3)).isoformat(),
            "home": {"name": "Ash 7", "percent": 61, "display": "61%"},
            "away": {"name": "Birch 7", "percent": 39, "display": "39%"},
            "href": "/events/7",
        }
    ]


def test_a_sport_is_never_shown_by_its_machine_key():
    card = _game(sport="tennis_other", sport_name="tennis_other")
    assert tonight_games([[card]], NOW)[0]["sport_name"] == "Other Tennis"


@pytest.mark.parametrize(
    ("chance", "home", "away"),
    [(0.9966, ">99%", "<1%"), (0.0021, "<1%", ">99%"), (0.5, "50%", "50%")],
)
def test_a_games_chance_is_never_printed_as_a_result(chance, home, away):
    (game,) = tonight_games([[_game(1, chance)]], NOW)
    assert (game["home"]["display"], game["away"]["display"]) == (home, away)


@pytest.mark.parametrize(
    ("starts_in", "offered"),
    [
        (timedelta(minutes=9, seconds=59), False),
        (timedelta(minutes=10), True),
        (timedelta(hours=36), True),
        (timedelta(hours=36, seconds=1), False),
        (timedelta(hours=-1), False),
    ],
)
def test_a_game_is_offered_between_ten_minutes_and_a_day_and_a_half_before_it_starts(
    starts_in, offered
):
    assert bool(tonight_games([[_game(1, 0.6, starts_in)]], NOW)) is offered


def _without(key: str) -> dict:
    card = _game()
    del card["data"][key]
    return card


@pytest.mark.parametrize(
    "card",
    [
        _game(start_is_tbd=True),
        _without("start_is_tbd"),
        _without("commence_time"),
        _game(status="suspended"),
        _game(status="postponed"),
        _game(status="live"),
        _game(status="completed"),
        # A draw is a third result, whether or not the card has its chance.
        _game(sport="soccer_epl", current_draw_prob=0.2),
        _game(sport="soccer_epl"),
        # Not a chance that the site gives now.
        _game(chance=None),
        _game(chance=None, current_home_prob=0.6, current_away_prob=0.4),
        _game(source="final_unresolved"),
        _game(source="opening"),
        _without("hero_probability_source"),
        _game(source="settled", result="home"),
        # One side only.
        _game(home_team=None),
        _game(away_team="  "),
        _game(hero_probability_away=None),
        _game(current_odds=None),
        _game(
            current_odds={"home_rendered_percent": 61, "away_rendered_percent": None}
        ),
        _game(
            current_odds={"home_rendered_percent": 61.5, "away_rendered_percent": 39}
        ),
        _game(id=None),
        _game() | {"type": "concept"},
        {"type": "event"},
        None,
    ],
)
def test_a_game_that_cannot_be_called_fairly_is_left_out(card):
    assert tonight_games([[card, _game(2)]], NOW)[0]["event_id"] == 2


def test_the_biggest_games_stay_first_each_day_and_twelve_are_enough():
    today = [_game(i) for i in (5, 3, 9)]
    tomorrow = [_game(i, starts_in=timedelta(hours=30)) for i in (3, *range(20, 40))]
    found = [game["event_id"] for game in tonight_games([today, tomorrow], NOW)]
    assert found == [5, 3, 9, *range(20, 29)]


def _final(result: str, chance: float, **change) -> dict:
    return _game(
        1,
        chance,
        timedelta(hours=-5),
        source="settled",
        result=result,
        status="completed",
        **change,
    )


@pytest.mark.parametrize(
    ("card", "winner"),
    [
        (_final("home", 1.0), "home"),
        (_final("away", 0.0), "away"),
        (_final("draw", 0.5), "draw"),
        (_final("draw", 0.5, sport="soccer_epl"), "draw"),
        (_final("home", 1.0, venue_settled=True), "home"),
    ],
)
def test_a_winner_is_the_one_that_the_site_names(card, winner):
    state = call_state(1, card, NOW)
    assert (state["status"], state["winner"]) == ("settled", winner)
    assert state["home"] == {"name": "Ash 1", "percent": None, "display": None}


def test_a_game_that_has_not_started_and_one_that_is_on():
    assert call_state(1, _game(), NOW) == {
        "event_id": 1,
        "status": "scheduled",
        "starts_at": (NOW + timedelta(hours=3)).isoformat(),
        "home": {"name": "Ash 1", "percent": 61, "display": "61%"},
        "away": {"name": "Birch 1", "percent": 39, "display": "39%"},
        "winner": None,
        "href": "/events/1",
        "checked_at": NOW.isoformat(),
    }
    on_now = _game(1, 0.997, timedelta(hours=-1), status="live")
    state = call_state(1, on_now, NOW)
    assert (state["status"], state["home"]["display"]) == ("live", ">99%")
    moved = call_state(1, _game(start_is_tbd=True), NOW)
    assert (moved["status"], moved["starts_at"]) == ("scheduled", None)


@pytest.mark.parametrize(
    "card",
    [
        None,
        {"type": "event"},
        # Over, and nobody can say who won.
        _game(
            starts_in=timedelta(hours=-5), status="completed", source="final_unresolved"
        ),
        _game(
            starts_in=timedelta(hours=-5), status="closed", source="final_unresolved"
        ),
        _game(source="settled", result=None, status="completed"),
        _game(source="settled", result="maybe", status="completed"),
        # A result without the site's own word for one.
        _game(hero_settled_result="away", starts_in=timedelta(hours=-5)),
        # Called off, stopped, or only the venue is done with it.
        _game(starts_in=timedelta(hours=-5), status="suspended"),
        _game(starts_in=timedelta(hours=-5), status="voided"),
        _game(starts_in=timedelta(hours=-5), status="merged"),
        _game(starts_in=timedelta(hours=-5), status="live", venue_settled=True),
        # It should have started by now, and nobody has said so.
        _game(starts_in=timedelta(0)),
    ],
)
def test_what_is_not_certain_is_unknown_and_never_a_loss(card):
    state = call_state(1, card, NOW)
    assert (state["status"], state["winner"]) == ("unknown", None)
    for side in ("home", "away"):
        assert state[side] is None or state[side]["percent"] is None


@pytest.fixture
def games(site, monkeypatch):
    """The Sports tab's lists and the one-game reader, with their calls noted."""
    held = SimpleNamespace(days={}, one={}, asked=[], broken=set())
    site.games = held

    async def sports_day(**asked):
        held.asked.append(asked["day"])
        await asyncio.sleep(0)
        assert asked["tz"] == "America/Los_Angeles"
        asked["response"].headers["X-Feed-Stages"] = "made-up"
        if asked["day"] in held.broken:
            raise OperationalError("read", {}, Exception("down"))
        return {"items": held.days.get(asked["day"], [])}

    async def event_cards(_db, ids, now):
        held.asked += ids
        await asyncio.sleep(0)
        assert now == NOW
        if held.broken & set(ids):
            raise OperationalError("read", {}, Exception("down"))
        found = {i: held.one[i] for i in ids if i in held.one}
        states = {f"event-{i}": "updated" if i in held.one else "missing" for i in ids}
        return [card for card in found.values() if card is not None], states

    monkeypatch.setattr(feed, "get_sports_day_feed", sports_day)
    monkeypatch.setattr(feed_prices, "_event_cards", event_cards)
    return site


TONIGHT = "live-calls/tonight"


@pytest.mark.asyncio
async def test_tonights_games_come_from_the_sports_tab_and_are_kept_for_five_minutes(
    games,
):
    games.games.days = {
        "2024-07-15": [_game(2), _game(1)],
        "2024-07-16": [_game(3, starts_in=timedelta(hours=20))],
    }
    answers = await _read(*[TONIGHT] * 20)
    assert {res.text for res in answers} == {answers[0].text}
    body = answers[0].json()
    assert body["checked_at"] == NOW.isoformat()
    assert [game["event_id"] for game in body["games"]] == [2, 1, 3]
    assert games.games.asked == ["2024-07-15", "2024-07-16"]
    games.clock += 299.9
    await _read(TONIGHT)
    assert len(games.games.asked) == 2
    games.clock += 0.2
    await _read(TONIGHT)
    assert len(games.games.asked) == 4
    assert route._building == {}


@pytest.mark.asyncio
async def test_one_day_that_fails_does_not_cost_the_other(games):
    games.games.days = {"2024-07-15": [_game(1)], "2024-07-16": [_game(2)]}
    for broken, left in (("2024-07-15", [2]), ("2024-07-16", [1])):
        route._kept_games.clear()
        games.games.broken = {broken}
        (res,) = await _read(TONIGHT)
        assert [game["event_id"] for game in res.json()["games"]] == left
    assert games.db.rolled_back == 2


@pytest.mark.asyncio
async def test_no_games_is_an_answer_only_when_both_days_were_read(games):
    assert (await _read(TONIGHT))[0].json()["games"] == []
    route._kept_games.clear()
    for broken in ({"2024-07-15"}, {"2024-07-15", "2024-07-16"}):
        games.games.broken = broken
        (res,) = await _read(TONIGHT)
        assert (res.status_code, res.headers["cache-control"]) == (503, "no-store")
    assert route._kept_games == {}


@pytest.mark.asyncio
async def test_one_call_is_graded_and_kept_for_a_minute(games):
    games.games.one = {1: _final("away", 0.0), 2: _game(2)}
    first, second = await _read("live-calls/1", "live-calls/2")
    assert (first.json()["winner"], second.json()["status"]) == ("away", "scheduled")
    games.clock += 59.9
    await _read("live-calls/1", "live-calls/1")
    assert sorted(games.games.asked) == [1, 2]
    games.clock += 0.2
    await _read(*["live-calls/1"] * 9)
    assert sorted(games.games.asked) == [1, 1, 2]


@pytest.mark.asyncio
async def test_a_game_that_does_not_exist_and_one_that_cannot_be_read(games):
    games.games.one = {2: None, 3: _game(3)}
    games.games.broken = {3}
    gone, unread, broken = await _read(*(f"live-calls/{i}" for i in (1, 2, 3)))
    assert (gone.status_code, gone.headers["cache-control"]) == (404, "no-store")
    assert (unread.status_code, unread.json()["status"]) == (200, "unknown")
    assert (broken.status_code, broken.headers["cache-control"]) == (503, "no-store")
    assert route._kept_games.keys() == {"2"}
    for path in ("0", "-1", "2147483648", "1.5", "live-pulse"):
        assert (await _read(f"live-calls/{path}"))[0].status_code == 422


@pytest.mark.asyncio
async def test_the_kept_games_are_shared_through_redis_and_do_not_grow_without_end(
    games,
):
    kept = {}

    class _Redis:
        async def get(self, key):
            return kept.get(key)

        async def set(self, key, body, ex):
            kept[key] = body.encode()
            kept[f"{key} seconds"] = ex

    games.redis = _Redis()
    games.games.one = {1: _game(1)}
    games.games.days = {"2024-07-15": [_game(1)]}
    await _read(TONIGHT, "live-calls/1")
    assert kept[f"{route.TONIGHT_PREFIX}tonight seconds"] == 300
    assert kept[f"{route.CALL_PREFIX}1 seconds"] == 60
    route._kept_games.clear()  # another server process
    asked = len(games.games.asked)
    await _read(TONIGHT, "live-calls/1")
    assert len(games.games.asked) == asked
    shelf = route._Shelf(
        route._kept_games, 256, route.CALL_PREFIX, route.CALL_SECONDS, "status"
    )
    for number in range(2, 600):
        await route._keep(shelf, str(number), {"status": "live"})
        assert len(route._kept_games) <= 257


@pytest.mark.asyncio
async def test_the_games_are_the_same_for_everybody_and_nothing_is_written(games):
    games.games.one = {1: _game()}
    games.games.days = {"2024-07-15": [_game()]}
    paths = (TONIGHT, "live-calls/1")
    plain = await _read(*paths)
    route._kept_games.clear()
    known = await _read(
        *paths, headers={"Authorization": "Bearer made-up", "Cookie": "who=me"}
    )
    assert [res.text for res in plain] == [res.text for res in known]
    for res in (*plain, *known):
        assert res.headers["cache-control"] == "public, max-age=60"
        assert "set-cookie" not in res.headers
        # The Sports tab's own headers are about its own cache.
        assert "x-feed-stages" not in res.headers
    assert games.queries == []
    for path, names in (("tonight", []), ("{event_id}", ["event_id"])):
        (operation,) = app.openapi()["paths"][
            f"/api/guess/daily/live-calls/{path}"
        ].items()
        assert operation[0] == "get"
        assert [p["name"] for p in operation[1].get("parameters", [])] == names
