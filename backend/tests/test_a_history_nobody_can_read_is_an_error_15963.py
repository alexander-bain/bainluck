"""#15963: a price history nobody can read is an error, not an empty history.

A venue that starts sending its times in milliseconds has every point dropped one by one.
The fill then said "nothing there" and closed as complete, so the hole in the chart stayed
and no alarm rang.
"""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.services.polymarket_api import PolymarketAPIService
from app.tasks import futures_chart_series_fill as ffill
from app.tasks import generic_market_history_fill as gfill
from app.utils.futures_chart_series import CandleCall
from app.utils.task_verdict import COMPLETE, FAILED, verdict_for
from tests.test_polymarket_v2_chart_hole_fill_15871 import (
    MARKET_ID,
    NOW,
    _FakeRedis,
    _market,
    _Result,
)

SECONDS = [int((NOW - timedelta(hours=h)).timestamp()) for h in range(1, 30)]


class _Session:
    """One market for the run to load; nothing is written (``dry_run``)."""

    def __init__(self, market):
        self.market = market

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def execute(self, *_a, **_k):
        return _Result(value=self.market)

    async def rollback(self):
        return None

    def begin_nested(self):
        return self


async def _run(monkeypatch, points):
    """The real run over one made-up market, the venue answering ``points``."""
    service = PolymarketAPIService()
    service.data_client = httpx.AsyncClient(
        base_url=PolymarketAPIService.DATA_BASE_URL,
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json={"data": points})
        ),
    )
    fill = gfill.fill_generic_market_history

    async def one_market(session, market_id, *, dry_run=False):
        return await fill(
            session,
            market_id,
            dry_run=dry_run,
            polymarket_service=service,
            now=NOW,
            rc=_FakeRedis(),
        )

    monkeypatch.setattr(ffill, "REQUEST_PAUSE_SECONDS", 0)
    monkeypatch.setattr(
        "app.tasks.base.get_task_session", lambda: _Session(_market(created_days=10))
    )
    monkeypatch.setattr(gfill, "fill_generic_market_history", one_market)
    try:
        summary = await gfill.run_generic_market_history_fill([MARKET_ID], dry_run=True)
    finally:
        await service.close()
    return summary, verdict_for("generic_market_history", summary).verdict


@pytest.mark.asyncio
async def test_times_in_milliseconds_fail_the_run_and_say_why(monkeypatch):
    summary, verdict = await _run(
        monkeypatch, [{"timestamp": ts * 1000, "price": 0.4} for ts in SECONDS]
    )

    assert (summary["terminal"], verdict) == ("failed", FAILED)
    assert "none could be read" in summary["errors"][0]
    stats = summary["results"][0]["stats"]
    assert stats["fetched_points"] == 0 and stats["unreadable_points"] >= len(SECONDS)


@pytest.mark.asyncio
@pytest.mark.parametrize("price", [None, "n/a", 40])
async def test_prices_nobody_can_read_fail_the_run_too(monkeypatch, price):
    summary, verdict = await _run(
        monkeypatch, [{"timestamp": ts, "price": price} for ts in SECONDS]
    )

    assert verdict == FAILED and "none could be read" in summary["errors"][0]


@pytest.mark.asyncio
async def test_a_history_that_can_be_read_is_complete(monkeypatch):
    summary, verdict = await _run(
        monkeypatch, [{"timestamp": ts, "price": 0.4} for ts in SECONDS]
    )

    assert (summary["terminal"], verdict) == ("complete", COMPLETE)
    assert summary["markets_with_history"] == 1


@pytest.mark.asyncio
async def test_a_venue_that_holds_nothing_is_still_an_answer(monkeypatch):
    summary, verdict = await _run(monkeypatch, [])

    assert (summary["errors"], verdict) == ([], COMPLETE)


def _candle(ts, price="0.4000"):
    book = {"close_dollars": price} if price else {}
    return {"end_period_ts": ts, "price": book, "yes_bid": book, "yes_ask": book}


async def _candles(monkeypatch, by_ticker):
    class _Venue:
        async def get_markets_candlesticks_raw(self, **_kw):
            return by_ticker

    monkeypatch.setattr(ffill, "REQUEST_PAUSE_SECONDS", 0)
    stats: dict = {}
    tier = await ffill.fetch_candle_tier(
        _Venue(),
        list(by_ticker),
        CandleCall(period_interval=60, lookback=timedelta(hours=48)),
        listed_at=None,
        now=datetime.fromtimestamp(SECONDS[0], tz=UTC),
        stats=stats,
    )
    return tier, stats


@pytest.mark.asyncio
async def test_kalshi_times_nobody_can_read_are_an_error(monkeypatch):
    tier, stats = await _candles(
        monkeypatch,
        {
            "KXMADEUP-A": [_candle(ts * 1000) for ts in SECONDS],
            "KXMADEUP-B": [_candle(ts) for ts in SECONDS],
        },
    )

    assert tier["KXMADEUP-A"] == [] and len(tier["KXMADEUP-B"]) == len(SECONDS)
    assert (stats["fetch_errors"], stats["unreadable_points"]) == (1, len(SECONDS))


@pytest.mark.asyncio
async def test_kalshi_candles_nobody_quoted_are_not_an_error(monkeypatch):
    """The venue sends a candle for every hour, priced or not."""
    tier, stats = await _candles(
        monkeypatch, {"KXMADEUP-A": [_candle(ts, None) for ts in SECONDS]}
    )

    assert tier["KXMADEUP-A"] == [] and "fetch_errors" not in stats
