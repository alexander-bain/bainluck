"""#14071: a market on a league page or a hub arrives with the whole percents of its own page.

The website's cards print the percent that comes with each answer. `normalize_display_probs`
writes it onto the rows in place, after `_serialize_outcomes` has listed their fields, so that
list alone does not show it. These build the page over an in-memory database, as the route
does, and compare every answer with the market's own page. Every market is made up.
"""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.models import Base, FuturesMarket, FuturesOutcome
from app.routes import league_futures as route
from app.routes.futures import _format_market_detail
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
