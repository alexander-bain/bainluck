"""#14071: a board with a tail nobody bids on, read off a real server by both pages.

The unit file builds these boards in memory. What it cannot show is the part of the
answer that is a query: which answers each page refuses is decided by five arms, two of
which read the snapshot table, and the league page loads its boards and their answers
with its own statement. Here the same made-up boards are written to Postgres, the league
route serves them, and the market's own page is formatted with the refusals its route
would hand it. Every answer must arrive on the league page with the percent of its own
page.

The control: the unbid answers given a bid. Nothing else changes, and the same boards
then share one hundred on both pages, so the first reading is the tail's and nothing
else's.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

needs_postgres = pytest.mark.skipif(
    not DB_URL,
    reason=(
        "set SEARCH_TEST_DATABASE_URL to run the real-Postgres #14071 league "
        "percent gate (CI's search-recall job provides it)"
    ),
)

#: Made-up ids, far above anything stored and inside the column's 32 bits.
FIRST_ID = 914_071_001
FIRST_ANSWER_ID = 2_140_710_000
SPORT = "esports"
BID = {"Ashfern": 0.305, "Pinecrest": 0.26, "Lakeside": 0.205, "Hillside": 0.145, "Riverton": 0.055}
UNBID = {"Marlow": (0.01, 0.02), "Stonebridge": (0.015, 0.03), "Elmwood": (None, 0.02)}


def _boards(*, tail_has_a_bid: bool):
    from app.models.models import FuturesMarket, FuturesOutcome

    now = datetime.now(timezone.utc)
    legs = [
        *(
            (name, price, round(price - 0.005, 3), round(price + 0.005, 3))
            for name, price in BID.items()
        ),
        *(
            (name, price or 0.01, 0.005 if tail_has_a_bid else 0, ask)
            if tail_has_a_bid
            else (name, price, 0, ask)
            for name, (price, ask) in UNBID.items()
        ),
    ]
    # The same answers stored in three orders: as listed, reversed, and tail first.
    orders = [legs, legs[::-1], legs[5:] + legs[:5]]
    return [
        FuturesMarket(
            id=FIRST_ID + n,
            name=f"Which town wins made-up heat {n}?",
            source="kalshi",
            external_id=f"KXESPORTSMADEUP-14071-{n}",
            status="open",
            market_tier=6,
            category="season_prop",
            llm_sport_category=SPORT,
            mutually_exclusive=True,
            resolution_date=now + timedelta(days=200),
            outcomes=[
                FuturesOutcome(
                    id=FIRST_ANSWER_ID + n * 20 + i,
                    name=name,
                    external_id=f"KXESPORTSMADEUP-14071-{n}-{i}",
                    current_probability=price,
                    current_yes_bid=bid,
                    current_yes_ask=ask,
                    rank=i + 1,
                    last_updated=now,
                )
                for i, (name, price, bid, ask) in enumerate(order)
            ],
        )
        for n, order in enumerate(orders)
    ]


@pytest.fixture
async def pg_sessions():
    """Function-scoped: `pytest.ini` leaves the fixture loop scope unset."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.database import Base

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    ids = [FIRST_ID + n for n in range(3)]

    async def clear():
        async with maker() as session:
            await session.execute(delete(FuturesOutcome).where(FuturesOutcome.market_id.in_(ids)))
            await session.execute(delete(FuturesMarket).where(FuturesMarket.id.in_(ids)))
            await session.commit()

    await clear()
    yield maker
    await clear()
    await engine.dispose()


async def _both_pages(maker, boards):
    from app.models.models import FuturesMarket
    from app.routes import league_futures as route
    from app.routes.futures import _format_market_detail, _withheld_price_outcome_ids

    def read(rows):
        return {r["name"]: (r.get("probability"), r.get("rendered_percent")) for r in rows}

    async with maker() as session:
        session.add_all(boards)
        await session.commit()
    ids = [board.id for board in boards]
    async with maker() as session:
        served = await route.build_league(SPORT, session)
        league = {
            row["id"]: read(row["top_outcomes"])
            for rows in served["sections"].values()
            for row in rows
            if row["id"] in ids
        }
        loaded = (
            (
                await session.execute(
                    select(FuturesMarket)
                    .where(FuturesMarket.id.in_(ids))
                    .options(selectinload(FuturesMarket.outcomes))
                )
            )
            .scalars()
            .all()
        )
        pages = {}
        for market in loaded:
            screen = await _withheld_price_outcome_ids(session, market)
            pages[market.id] = read(_format_market_detail(market, None, screen)["outcomes"])
    return ids, league, pages


@needs_postgres
async def test_the_league_page_serves_the_percents_of_each_boards_own_page(pg_sessions):
    ids, league, pages = await _both_pages(pg_sessions, _boards(tail_has_a_bid=False))

    # Non-vacuity: the route really served all three cards, and the page formatted them.
    assert set(league) == set(pages) == set(ids)
    for id_, rows in league.items():
        assert rows == pages[id_], id_
        assert {name: percent for name, (_price, percent) in rows.items()} == {
            "Ashfern": 31,
            "Pinecrest": 26,
            "Lakeside": 21,
            "Hillside": 14,
            "Riverton": 5,
            "Marlow": None,
            "Stonebridge": None,
            "Elmwood": None,
        }
    # Stored in three orders, printed one way.
    assert len({tuple(sorted(page.items(), key=str)) for page in pages.values()}) == 1


@needs_postgres
async def test_with_a_bid_on_the_tail_the_same_boards_share_one_hundred(pg_sessions):
    """The control. The reading above is the unbid tail's and nothing else's."""
    ids, league, pages = await _both_pages(pg_sessions, _boards(tail_has_a_bid=True))

    assert set(league) == set(pages) == set(ids)
    for id_, rows in league.items():
        assert rows == pages[id_], id_
        percents = [percent for _price, percent in rows.values()]
        assert None not in percents and sum(percents) == 100, rows
