"""Today's Calls Live Pulse: which of the day's cards settled, moved or close soon (#15273)."""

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
from app.routes import futures
from app.routes import guess_live_pulse as route
from app.services.database import get_db
from app.utils.futures_price_screen import zero_bid_outcome_ids
from app.utils.guess_live_pulse import build_live_pulse, frozen_answers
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
    monkeypatch.setattr(route, "_get_async_rl_redis", lambda: held.redis)

    async def db():
        yield held.db

    app.dependency_overrides[get_db] = db
    yield held
    app.dependency_overrides.pop(get_db, None)


async def _get(day: object = DAY, times: int = 1, **more) -> list[httpx.Response]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        path = f"/api/guess/daily/{day}/live-pulse"
        return await asyncio.gather(*(client.get(path, **more) for _ in range(times)))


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
    )
    (res,) = await _get()
    assert res.status_code == 200
    body = res.json()
    assert {key: body[key] for key in ("day", "frozen_at", "checked_at")} == {
        "day": "2024-07-15",
        "frozen_at": FROZEN.isoformat(),
        "checked_at": NOW.isoformat(),
    }
    assert [(i["card_id"], i["status"], i["href"]) for i in body["items"]] == [
        ("b", "settled", "/futures/2"),
        ("a", "moved", "/futures/1"),
        ("c", "closing_soon", "/events/55"),
    ]
    assert body["items"][2]["closes_at"] == (NOW + timedelta(hours=3)).isoformat()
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
