"""#15292: a next-team board's page names the board Search folded under it.

Read over a real in-memory database, so the query's own filters are under test
and not a mock of them. Both directions: the pair name each other, and every
board Search would not have folded is left out.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.models.models import Base, Event, FuturesMarket, FuturesOutcome, Sport
from app.routes import futures as futures_route
from app.routes.futures import _related_next_team_board

NOW = datetime(2020, 2, 14, 12, 0, tzinfo=timezone.utc)
SOON = NOW + timedelta(days=30)
LATER = NOW + timedelta(days=500)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(element, compiler, **kw):
    return "JSON"


class _Db:
    """The two calls the helper makes, over a plain SQLite session."""

    def __init__(self, sync_session):
        self._s = sync_session
        self.reads = 0
        self.fail = False

    async def begin_nested(self):
        nested = self._s.begin_nested()

        async def commit():
            nested.commit()

        async def rollback():
            nested.rollback()

        return SimpleNamespace(commit=commit, rollback=rollback)

    async def execute(self, stmt):
        self.reads += 1
        if self.fail:
            raise RuntimeError("the read failed")
        return self._s.execute(stmt)


def _board(market_id, source, name, closes=LATER, **over):
    fields = {
        "external_id": f"listing-{market_id}",
        "category": "prop",
        "market_type": "field",
        "mutually_exclusive": True,
        "status": "open",
        **over,
    }
    return FuturesMarket(
        id=market_id, source=source, name=name, resolution_date=closes, **fields
    )


@pytest.fixture
def store():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(
        engine,
        tables=[
            model.__table__ for model in (Sport, Event, FuturesMarket, FuturesOutcome)
        ],
    )
    with sessionmaker(bind=engine, future=True)() as session:

        def save(*markets):
            session.add_all(markets)
            session.commit()
            return _Db(session)

        yield save


@pytest.mark.asyncio
async def test_the_two_boards_for_one_player_name_each_other(store):
    """The names are spelled the way two venues spell them, accent and all."""
    first = _board(1, "kalshi", "Luka Marović's Next Team", SOON)
    second = _board(2, "polymarket", "Pro Basketball: Luka Marovic Next Team", LATER)
    db = store(first, second)

    from_first = await _related_next_team_board(db, first, now=NOW)
    from_second = await _related_next_team_board(db, second, now=NOW)

    assert from_first["id"] == 2 and from_first["closes"].startswith("2021-06-28")
    assert from_second["id"] == 1 and from_second["closes"].startswith("2020-03-15")


@pytest.mark.asyncio
async def test_the_board_that_closes_first_is_named_and_a_missing_date_comes_last(
    store,
):
    here = _board(1, "kalshi", "Jo Fairwater's Next Team")
    db = store(
        here,
        _board(2, "polymarket", "Jo Fairwater Next Team", None),
        _board(3, "polymarket", "Jo Fairwater Next Team?", LATER),
        _board(4, "polymarket", "Basketball: Jo Fairwater Next Team", SOON),
    )
    assert (await _related_next_team_board(db, here, now=NOW))["id"] == 4


@pytest.mark.asyncio
async def test_a_board_with_no_closing_date_is_still_named(store):
    here = _board(1, "kalshi", "Jo Fairwater's Next Team")
    db = store(here, _board(2, "polymarket", "Jo Fairwater Next Team", None))
    assert await _related_next_team_board(db, here, now=NOW) == {
        "id": 2,
        "closes": None,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "other",
    [
        {"name": "Sam Fairwater Next Team"},
        {"source": "kalshi"},
        {"status": "resolved"},
        {"closes": NOW - timedelta(days=1)},
        {"mutually_exclusive": False},
        {"market_type": "winner"},
        {"name": "Jo Fairwater Next Team to Score"},
    ],
    ids=[
        "another-player",
        "same-venue",
        "settled",
        "already-closed",
        "yes-no-legs",
        "not-a-board",
        "a-game-prop",
    ],
)
async def test_a_board_search_would_not_have_folded_is_not_named(store, other):
    here = _board(1, "kalshi", "Jo Fairwater's Next Team")
    fields = {"source": "polymarket", "name": "Jo Fairwater Next Team", **other}
    db = store(here, _board(2, **fields))
    assert await _related_next_team_board(db, here, now=NOW) is None
    assert db.reads == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "here",
    [
        _board(1, "kalshi", "Who wins the title?"),
        _board(1, "kalshi", "Jo Fairwater's Next Team", status="resolved"),
    ],
    ids=["any-other-market", "a-settled-board"],
)
async def test_any_other_page_costs_no_read(here):
    db = SimpleNamespace(execute=AsyncMock(), begin_nested=AsyncMock())
    assert await _related_next_team_board(db, here, now=NOW) is None
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_failed_read_costs_the_line_and_not_the_page(store):
    here = _board(1, "kalshi", "Jo Fairwater's Next Team")
    db = store(here, _board(2, "polymarket", "Jo Fairwater Next Team"))
    db.fail = True
    assert await _related_next_team_board(db, here, now=NOW) is None
    db.fail = False
    # The savepoint was rolled back, so the request's session still reads.
    assert (await _related_next_team_board(db, here, now=NOW))["id"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("found", [{"id": 2, "closes": SOON.isoformat()}, None])
async def test_the_market_reply_carries_the_board_only_when_there_is_one(
    found, monkeypatch
):
    market = _board(1, "kalshi", "Jo Fairwater's Next Team")
    market.sport = None
    market.outcomes = []
    empty = SimpleNamespace(
        scalar_one_or_none=lambda: market,
        scalar=lambda: None,
        first=lambda: None,
        all=lambda: [],
        scalars=lambda: SimpleNamespace(all=lambda: [], first=lambda: None),
    )
    db = SimpleNamespace(
        execute=AsyncMock(return_value=empty), begin_nested=AsyncMock()
    )
    monkeypatch.setattr(
        futures_route, "_related_next_team_board", AsyncMock(return_value=found)
    )
    detail = await futures_route.get_futures_market(
        market_id=1, db=db, representation=futures_route.REPRESENTATION_SOURCE
    )
    assert detail["id"] == 1
    if found is None:
        assert "related_board" not in detail
    else:
        assert detail["related_board"] == found
