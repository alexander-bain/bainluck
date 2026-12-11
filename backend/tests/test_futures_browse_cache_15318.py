"""Cold browse pages screen price evidence in a fixed number of reads (#15318)."""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from app.routes import futures
from app.services import database, get_db
from app.utils import futures_page_cache as cache
from app.utils.futures_dated_trades import TRADE_DISPLAY_MAX_AGE
from tests.test_futures_browse_faceted_withhold_6993 import _BrowseDB, _legs, _market


class _QueryCountingBrowseDB(_BrowseDB):
    def __init__(self, markets):
        super().__init__(markets)
        self.statements = []
        self.trade_rows = [
            (market.outcomes[0].id, 0.01) for market in markets
        ]

    async def execute(self, statement, *args, **kwargs):
        self.statements.append(str(statement))
        if "futures_odds_snapshots" in self.statements[-1]:
            return _TradeRows(self.trade_rows)
        return await super().execute(statement, *args, **kwargs)


class _TradeRows:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


def _market_with_a_midpoint_to_check(market_id):
    midpoint, supported = _legs()[:2]
    midpoint.id = market_id * 10
    midpoint.name = "North Harbor"
    midpoint.external_id = f"benchmark_{midpoint.id}"
    midpoint.current_probability = 0.49
    midpoint.current_yes_bid = 0.20
    midpoint.current_yes_ask = 0.78
    supported.id = market_id * 10 + 1
    supported.name = "Pine Valley"
    supported.external_id = f"benchmark_{supported.id}"
    supported.current_probability = 0.30
    supported.current_yes_bid = 0.28
    supported.current_yes_ask = 0.32
    market = _market([midpoint, supported])
    market.id = market_id
    market.name = f"Regional Club Championship {market_id}"
    market.source = "polymarket"
    market.mutually_exclusive = False
    return market


@pytest.mark.asyncio
@pytest.mark.parametrize("page_size", [1, 30])
async def test_cold_page_does_not_add_a_query_per_market(page_size):
    markets = [_market_with_a_midpoint_to_check(i) for i in range(1, page_size + 1)]
    db = _QueryCountingBrowseDB(markets)

    page = await futures.browse_futures(
        category=None, q=None, sort=None, limit=page_size, offset=0, db=db
    )

    assert len(page["items"]) == page_size
    assert len(db.statements) == 2  # The page statement and one venue snapshot read.
    assert "futures_odds_snapshots" not in db.statements[0]
    assert "futures_odds_snapshots" in db.statements[1]
    for item in page["items"]:
        assert [(row["name"], row["probability"]) for row in item["top_outcomes"]] == [
            ("Pine Valley", 0.30),
            ("North Harbor", None),
        ]



@pytest.mark.asyncio
async def test_default_page_cancels_a_snapshot_read_at_the_screen_deadline(monkeypatch):
    market = _market_with_a_midpoint_to_check(1)
    db = _QueryCountingBrowseDB([market])
    execute = db.execute
    started, stopped = asyncio.Event(), asyncio.Event()

    async def stall_snapshot(statement, *args, **kwargs):
        if "futures_odds_snapshots" not in str(statement):
            return await execute(statement, *args, **kwargs)
        started.set()
        try:
            await asyncio.Future()
        finally:
            stopped.set()

    monkeypatch.setattr(db, "execute", stall_snapshot)
    monkeypatch.setattr(futures, "_BROWSE_PRICE_SCREEN_TIMEOUT_SECONDS", 0.0)

    with pytest.raises(HTTPException) as error:
        await asyncio.wait_for(
            futures.browse_futures(None, None, None, 30, 0, db),
            timeout=2,
        )

    assert error.value.status_code == 504
    assert started.is_set()
    assert stopped.is_set()


def _page(*, first_probability=0.30, closes=None, trade_at=None):
    return {
        "items": [{
            "id": 42,
            "resolution_date": closes.isoformat() if closes else None,
            "top_outcomes": [
                {
                    "id": 421,
                    "probability": first_probability,
                    "source_mark": {
                        "sources": [{"observed_at": trade_at.isoformat()}] if trade_at else [],
                    },
                },
                {"id": 422, "probability": None, "movement": None},
            ],
        }],
        "total": 1,
        "limit": 30,
        "offset": 0,
        "has_more": False,
    }


@pytest.mark.asyncio
async def test_expired_page_is_served_while_one_new_session_refreshes(monkeypatch):
    clock = {"monotonic": 100.0}
    monkeypatch.setattr(cache, "time", SimpleNamespace(monotonic=lambda: clock["monotonic"]))
    request_db, refresh_db = object(), object()
    started, release = asyncio.Event(), asyncio.Event()
    original, updated = _page(), _page(first_probability=0.35)
    tasks = []
    sessions = []

    def schedule_background(coro):
        tasks.append(asyncio.create_task(coro))

    @asynccontextmanager
    async def session_maker():
        yield refresh_db

    async def build(_category, _q, _sort, _limit, _offset, db):
        sessions.append(db)
        if db is request_db:
            return original
        assert db is refresh_db
        started.set()
        await release.wait()
        return updated

    monkeypatch.setattr(cache._rc, "schedule_background", schedule_background)
    monkeypatch.setattr(database, "async_session_maker", session_maker)
    monkeypatch.setattr(futures, "browse_futures", build)
    app = FastAPI()
    app.include_router(futures.router, prefix="/api/futures")
    app.dependency_overrides[get_db] = lambda: request_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        url = "/api/futures/browse?limit=30"
        first = await client.get(url)
        assert first.headers["X-Feed-Cache"] == "miss"
        assert first.json() == original

        clock["monotonic"] += futures._BROWSE_FRESH_SECONDS
        try:
            # The rebuild cannot finish until all three stale readers have returned.
            responses = await asyncio.wait_for(
                asyncio.gather(*(client.get(url) for _ in range(3))), timeout=2
            )
            await asyncio.wait_for(started.wait(), timeout=2)
            assert all(response.headers["X-Feed-Cache"] == "stale_hit" for response in responses)
            assert all(response.headers["Cache-Control"] == "private, no-store" for response in responses)
            assert all(response.content == first.content for response in responses)
            assert sessions == [request_db, refresh_db]
            assert len(tasks) == 1
        finally:
            release.set()
            await asyncio.gather(*tasks)

        refreshed = await client.get(url)
        assert refreshed.headers["X-Feed-Cache"] == "hit"
        assert refreshed.json() == updated
        assert sessions == [request_db, refresh_db]


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["market close", "dated trade", "last-good age"])
async def test_browse_cache_does_not_serve_a_page_after_its_deadline(monkeypatch, boundary):
    start = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)
    elapsed = 0.0

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (start + timedelta(seconds=elapsed)).astimezone(tz)

    monkeypatch.setattr(futures, "datetime", Clock)
    monkeypatch.setattr(cache, "time", SimpleNamespace(monotonic=lambda: elapsed))
    bound = 20.0
    withhold = _page(first_probability=None)
    if boundary == "market close":
        original = _page(closes=start + timedelta(seconds=bound))
    elif boundary == "dated trade":
        original = _page(trade_at=start - TRADE_DISPLAY_MAX_AGE + timedelta(seconds=bound))
    else:
        original = _page()
        bound = futures._BROWSE_LAST_GOOD_SECONDS
    pages = iter([original, withhold])

    async def build(*_args):
        return next(pages)

    monkeypatch.setattr(futures, "browse_futures", build)
    initial = await futures.browse_futures_cached(None, None, None, 30, 0, object())
    assert json.loads(initial.body) == original

    elapsed = bound
    rebuilt = await futures.browse_futures_cached(None, None, None, 30, 0, object())
    assert rebuilt.headers["X-Feed-Cache"] == "miss"
    assert json.loads(rebuilt.body) == withhold
