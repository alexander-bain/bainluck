"""#14071: a market on a league page or a hub arrives with the whole percents of its own page.

The website's cards print the percent that comes with each answer. `normalize_display_probs`
writes it onto the rows in place, after `_serialize_outcomes` has listed their fields, so that
list alone does not show it. These build the page over an in-memory database, as the route
does, and compare every answer with the market's own page. Every market is made up.
"""

import asyncio
import random
from datetime import UTC, datetime, timedelta
from itertools import permutations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.models import Base, FuturesMarket, FuturesOutcome
from app.routes import league_futures as route
from app.routes.futures import _format_market_detail, _withheld_price_outcome_ids
from tests.test_league_page_tag_fold_5853 import (
    _Session,  # brings its SQLite column shims
)

FOUR = {"Ashfern": 0.505, "Pinecrest": 0.255, "Lakeside": 0.145, "Hillside": 0.095}
FIVE = {
    "Ashfern": 0.305,
    "Pinecrest": 0.25,
    "Lakeside": 0.2,
    "Hillside": 0.125,
    "Riverton": 0.12,
}


def _market(id_, name, prices, *, ticker, sport, one_winner=True):
    now = datetime.now(UTC)
    return FuturesMarket(
        id=id_,
        name=name,
        source="kalshi",
        external_id=f"{ticker}MADEUP-{id_}",
        status="open",
        market_tier=6,
        category="season_prop",
        llm_sport_category=sport,
        mutually_exclusive=one_winner,
        resolution_date=now + timedelta(days=200),
        outcomes=[
            FuturesOutcome(
                id=id_ * 10 + i,
                name=answer,
                external_id=f"{ticker}MADEUP-{id_}-{i}",
                current_probability=price,
                current_yes_bid=round(price - 0.005, 3),
                current_yes_ask=round(price + 0.005, 3),
                rank=i + 1,
                last_updated=now,
            )
            for i, (answer, price) in enumerate(prices.items())
        ],
    )


def _percents(rows):
    return {row["name"]: row.get("rendered_percent") for row in rows}


@pytest.mark.parametrize(
    "sport_key, sport, ticker",
    [("basketball_nba", "basketball", "KXNBA"), ("esports", "esports", "KXESPORTS")],
)
def test_every_answer_arrives_with_the_percent_of_the_markets_own_page(
    sport_key, sport, ticker
):
    pairs = {
        half: {"Ashfern": half / 200, "Pinecrest": round(1 - half / 200, 3)}
        for half in range(101, 190, 14)
    }
    made = {
        1: ("Which town hosts the river games?", FOUR, True),
        2: ("Which town opens the harbor fair?", FIVE, True),
        3: (
            "Which towns keep a ferry all winter?",
            {"Ashfern": 0.795, "Pinecrest": 0.505, "Lakeside": 0.255},
            False,
        ),
        **{
            half: (f"Which town wins heat {half}?", prices, True)
            for half, prices in pairs.items()
        },
    }
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all(
            _market(i, name, prices, ticker=ticker, sport=sport, one_winner=one)
            for i, (name, prices, one) in made.items()
        )
        db.commit()
        served = asyncio.run(route.build_league(sport_key, _Session(db)))
        arrived = {
            row["id"]: _percents(row["top_outcomes"])
            for rows in served["sections"].values()
            for row in rows
        }
        pages = {
            market.id: _percents(_format_market_detail(market)["outcomes"])
            for market in db.query(FuturesMarket)
        }

    assert arrived == pages and set(arrived) == set(made)
    assert arrived[1] == {
        "Ashfern": 51,
        "Pinecrest": 25,
        "Lakeside": 14,
        "Hillside": 10,
    }
    # One winner: the percents share one hundred. Several winners: none is sent, and each price is rounded.
    for i, (_name, _prices, one_winner) in made.items():
        assert (
            (sum(arrived[i].values()) == 100)
            if one_winner
            else (set(arrived[i].values()) == {None})
        )


# --- a tail nobody bids on (#14071, the server's part) ------------------------------------------
#
# Ruling 418-A gives an open Kalshi answer with a zero bid no number. Its own page then shares
# out what the bid answers hold, as whole percents. A league page used to call that board
# incomplete, send raw prices and no percents, and each card rounded for itself.

BID = {"Ashfern": 0.305, "Pinecrest": 0.26, "Lakeside": 0.205, "Hillside": 0.145, "Riverton": 0.055}
#: (stored price, ask) of answers with a zero bid. One never had a price stored at all.
UNBID = {"Marlow": (0.01, 0.02), "Stonebridge": (0.015, 0.03), "Elmwood": (None, 0.02)}


def _legs(bid=BID, unbid=UNBID):
    """(answer, price, bid, ask, days since it was read)."""
    return [
        *((answer, price, round(price - 0.005, 3), round(price + 0.005, 3), 0)
          for answer, price in bid.items()),
        *((answer, price, 0, ask, 0) for answer, (price, ask) in unbid.items()),
    ]


def _board(id_, legs, *, source="kalshi", one_winner=True, name=None):
    now = datetime.now(UTC)
    return FuturesMarket(
        id=id_,
        name=name or f"Which town wins heat {id_}?",
        source=source,
        external_id=f"KXNBAMADEUP-{id_}",
        status="open",
        market_tier=6,
        category="season_prop",
        llm_sport_category="basketball",
        mutually_exclusive=one_winner,
        resolution_date=now + timedelta(days=200),
        outcomes=[
            FuturesOutcome(
                id=id_ * 100 + i,
                name=answer,
                external_id=f"KXNBAMADEUP-{id_}-{i}",
                current_probability=price,
                current_yes_bid=bid,
                current_yes_ask=ask,
                rank=i + 1,
                last_updated=now - timedelta(days=days),
            )
            for i, (answer, price, bid, ask, days) in enumerate(legs)
        ],
    )


def _read(rows):
    return {row["name"]: (row.get("probability"), row.get("rendered_percent")) for row in rows}


def _both_pages(boards):
    """Each board as the league page serves it and as its own page prints it.

    The league page is the route. The market's page is its formatter handed the same
    refusals its route hands it (`get_futures_market`).
    """

    async def read(db):
        session = _Session(db)
        served = await route.build_league("basketball_nba", session)
        league = {
            row["id"]: row["top_outcomes"] for rows in served["sections"].values() for row in rows
        }
        pages = {}
        for market in db.query(FuturesMarket):
            screen = await _withheld_price_outcome_ids(session, market)
            pages[market.id] = _format_market_detail(market, None, screen)["outcomes"]
        return league, pages

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all(boards)
        db.commit()
        return asyncio.run(read(db))


def test_a_tail_nobody_bids_on_takes_no_share_and_the_rest_arrive_as_the_page_prints_them():
    league, pages = _both_pages([_board(1, _legs())])
    assert _read(league[1]) == _read(pages[1])
    assert {name: percent for name, (_price, percent) in _read(league[1]).items()} == {
        "Ashfern": 31,
        "Pinecrest": 26,
        "Lakeside": 21,
        "Hillside": 14,
        "Riverton": 5,
        # 418-A: no bid, no number. Not a share of the hundred, and not a hole in it.
        "Marlow": None,
        "Stonebridge": None,
        "Elmwood": None,
    }
    # What a card that rounds each price for itself would have printed.
    assert [round(price * 100 + 1e-9) for price in BID.values()] == [31, 26, 21, 15, 6]
    # The prices themselves are sent as they are: 97 hundredths are bid, and stay 97.
    assert [price for price, _ in _read(league[1]).values()][:5] == list(BID.values())


def test_the_order_the_answers_are_stored_in_changes_no_percent():
    legs = _legs()
    orders = [list(order) for order in permutations(legs)][::997]
    league, pages = _both_pages([_board(i + 1, order) for i, order in enumerate(orders)])
    assert len(orders) > 30 and set(league) == set(pages) == set(range(1, len(orders) + 1))
    first = _read(league[1])
    for id_ in league:
        assert _read(league[id_]) == _read(pages[id_]) == first, orders[id_ - 1]


@pytest.mark.parametrize("unbid", range(0, 7))
def test_any_length_of_tail_arrives_as_the_page_prints_it(unbid):
    """None, one, and more than the ten rows a card lists. Three bid answers lead."""
    tail = {f"Quarry {i}": (0.01, 0.02) for i in range(unbid * 2)}
    bid = {"Ashfern": 0.465, "Pinecrest": 0.335, "Lakeside": 0.165}
    league, pages = _both_pages([_board(1, _legs(bid, tail))])
    assert len(league[1]) == min(10, 3 + unbid * 2)
    assert _read(league[1]) == {
        name: reading for name, reading in _read(pages[1]).items() if name in _read(league[1])
    }
    percents = [row["rendered_percent"] for row in league[1][:3]]
    # With no tail the three share one hundred. With one, they share what is bid: 96.
    assert sum(percents) == (100 if unbid == 0 else 96)


def test_a_board_with_a_bid_on_every_answer_shares_one_hundred_as_its_page_does():
    """Not only the tail. A venue's own bid is the evidence the page scales on, so a
    board whose prices add to 103 is shared out to 100 on its page. The league page
    waited for 105 and sent raw prices below it."""
    prices = {"Ashfern": 0.515, "Pinecrest": 0.265, "Lakeside": 0.155, "Hillside": 0.095}
    league, pages = _both_pages([_board(1, _legs(prices, {}))])
    assert _read(league[1]) == _read(pages[1])
    assert [row["rendered_percent"] for row in league[1]] == [50, 26, 15, 9]


@pytest.mark.parametrize(
    "at, unpriced",
    [
        # A bid answer read twenty days behind the rest of its board is refused as stale.
        (1, 4),
        # An unbid answer read twenty days ago is not a fresh zero bid.
        (5, 3),
    ],
)
def test_an_answer_refused_for_any_other_reason_still_leaves_the_board_raw(at, unpriced):
    """#7103 stands: a board with a hole in it is not shared out, on either page."""
    legs = _legs()
    legs[at] = (*legs[at][:4], 20)
    league, pages = _both_pages([_board(1, legs)])
    assert _read(league[1]) == _read(pages[1])
    assert {percent for _price, percent in _read(league[1]).values()} == {None}
    assert sum(price is None for price, _ in _read(league[1]).values()) == unpriced


def test_another_venues_board_is_read_as_it_was():
    """Only Kalshi records the bid this rests on. A zero there is 418-A's; elsewhere
    the same columns say nothing."""
    league, pages = _both_pages(
        [_board(1, _legs(), source="polymarket"), _board(2, _legs(BID, {}), source="polymarket")]
    )
    for id_ in (1, 2):
        assert _read(league[id_]) == _read(pages[id_])
    assert all(price is not None for price, _ in list(_read(league[1]).values())[:5])


def test_a_board_of_several_winners_gets_no_percents_and_no_markers():
    league, pages = _both_pages([_board(1, _legs(), one_winner=False), _board(2, _legs())])
    assert _read(league[1]) == _read(pages[1])
    assert {percent for _price, percent in _read(league[1]).values()} == {None}
    for rows in league.values():
        for row in rows:
            # The evidence the allocation read. No card reads it, so none is sent.
            assert "kalshi_no_bid" not in row and "ask_ceiling" not in row


def test_a_one_cent_ask_nobody_bids_under_is_a_bound_as_on_the_page():
    """Read without the refusals, as the formatter's other callers read it: the page
    turns an open one-cent ask with no bid into "under 1%", and so does the card."""
    legs = [*_legs(BID, {}), ("Marlow", 0.01, 0, 0.01, 0)]
    market = _board(1, legs)
    rows = route._serialize_outcomes(route._sorted_outcomes(market), market, None)
    page = _format_market_detail(market)["outcomes"]
    assert _read(rows) == _read(page)
    price, percent = _read(rows)["Marlow"]
    assert 0 < price < 0.01 and percent == 0


# --- the rule, asked of made-up boards at random -------------------------------------------------

_TOWNS = [
    "Ashfern", "Pinecrest", "Lakeside", "Hillside", "Riverton", "Marlow", "Stonebridge",
    "Elmwood", "Harbor", "Pier", "Gull", "Cedar", "Quarry", "Mill",
]  # fmt: skip


def _drawn(rng, id_):
    count = rng.choice([2, 3, 4, 5, 6, 8, 11, 14])
    total = rng.choice([0.9, 0.95, 0.97, 1.0, 1.02, 1.04, 1.08, 1.3, 1.7])
    step = rng.choice([0.005, 0.01, 0.001])
    cuts = sorted(rng.random() for _ in range(count - 1))
    legs = []
    for town, low, high in zip(_TOWNS, [0, *cuts], [*cuts, 1]):
        price = min(0.99, round(max(step, round((high - low) * total / step) * step), 4))
        low_bid, high_ask = round(max(price - 0.005, 0.001), 4), round(min(price + 0.005, 0.999), 4)
        leg = (town, price, low_bid, high_ask, 0)
        kinds = {
            "bid": 70, "unbid": 8, "unbid floor": 3, "unbid unpriced": 3,
            "floor": 3, "stale": 2, "stale unbid": 1, "no book": 1,
        }  # fmt: skip
        kind = rng.choices(list(kinds), list(kinds.values()))[0]
        if kind == "unbid":
            leg = (town, rng.choice([0.01, 0.015, 0.02]), 0, rng.choice([0.02, 0.03, 0.05]), 0)
        elif kind == "unbid floor":
            leg = (town, 0.01, 0, 0.01, 0)
        elif kind == "unbid unpriced":
            leg = (town, None, 0, rng.choice([0.01, 0.02, 0.04]), 0)
        elif kind == "floor":
            leg = (town, 0.01, 0.005, 0.015, 0)
        elif kind == "stale":
            leg = (*leg[:4], 20)
        elif kind == "stale unbid":
            leg = (town, 0.02, 0, 0.03, 20)
        elif kind == "no book":
            leg = (town, price, None, None, 0)
        legs.append(leg)
    rng.shuffle(legs)
    return _board(
        id_,
        legs,
        source=rng.choice(["kalshi"] * 4 + ["polymarket"]),
        one_winner=rng.choice([True] * 9 + [False]),
    )


@pytest.mark.parametrize("seed", range(6))
def test_every_percent_a_league_row_carries_is_the_one_its_own_page_prints(seed):
    """Boards of 2 to 14 answers in a shuffled order, adding to 90 through 170, with
    unbid, one-cent, stale and bookless answers among them. Asked of the serializer and
    the page's formatter with each one's own refusals, as their routes hand them."""

    async def read(db):
        session = _Session(db)
        seen = []
        for market in db.query(FuturesMarket):
            refused = await route._page_withheld_outcome_ids(session, market)
            rows = route._serialize_outcomes(route._sorted_outcomes(market), market, refused)
            screen = await _withheld_price_outcome_ids(session, market)
            printed = _format_market_detail(market, None, screen)["outcomes"]
            page = {row["id"]: row for row in printed}
            seen.append((market, rows, page))
        return seen

    rng = random.Random(seed)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all(_drawn(rng, id_) for id_ in range(1, 61))
        db.commit()
        shared_out = with_a_tail = 0
        for market, rows, page in asyncio.run(read(db)):
            assert rows and all(row["id"] in page for row in rows)
            for row in rows:
                on_page = page[row["id"]]
                assert row.get("rendered_percent") == on_page.get("rendered_percent"), market.id
                if row["probability"] != on_page["probability"]:
                    # The one difference left, and it is not a percent: the page prints no
                    # number for a lone usable price on a board of three or more (559 A),
                    # and a league page still serves that card with its one price (#3980).
                    priced = [r for r in rows if r["probability"] is not None]
                    assert on_page["probability"] is None and priced == [row], market.id
                    assert len(market.outcomes) >= 3 and row.get("rendered_percent") is None
            shared_out += any(row.get("rendered_percent") is not None for row in rows)
            with_a_tail += market.source == "kalshi" and any(
                o.current_yes_bid == 0 for o in market.outcomes
            )
    assert shared_out > 20 and with_a_tail > 15
