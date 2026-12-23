"""#12512: a settled market's previous price is never drawn at its open time.

Kalshi's ``previous_price_dollars`` is read after trading ended. Both writers of
it (the settled-events pass and the previous-price backfill) used to stamp it at
``open_time``, so a chart drew a final price before the market had traded.
"""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services import kalshi_api
from app.tasks import kalshi as kalshi_tasks
from app.tasks import redis_state

OPEN = "2020-06-01T12:00:00Z"
CLOSE = "2020-06-05T01:00:00Z"
SETTLED = "2020-06-05T03:00:00Z"
NOW = datetime(2020, 7, 1, tzinfo=timezone.utc)


def _at(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


@pytest.mark.parametrize(
    "times, expected",
    [
        ({"close_time": CLOSE, "settlement_ts": SETTLED}, _at(CLOSE)),
        ({"settlement_ts": SETTLED}, _at(SETTLED)),
        (
            {"close_time": "2020-08-01T00:00:00Z", "settlement_ts": SETTLED},
            _at(SETTLED),
        ),
        ({"close_time": "not a time"}, None),
        ({"expiration_time": CLOSE}, None),
        ({}, None),
    ],
)
def test_the_stamp_is_the_close_or_nothing(times, expected):
    mkt = {"open_time": OPEN, **times}
    assert kalshi_tasks._previous_price_stamp(mkt, NOW) == expected


def _market(**times) -> dict:
    return {
        "ticker": "KXTEST-A-YES",
        "status": "finalized",
        "result": "yes",
        "volume_fp": 20,
        "previous_price_dollars": "0.99",
        "open_time": OPEN,
        **times,
    }


async def _run(monkeypatch, writer: str, market: dict) -> list:
    """Run one writer on one settled market; return the bound snapshot times."""
    stamps: list = []

    async def execute(statement, params=None):
        sql = str(statement)
        result = MagicMock()
        result.rowcount = 1
        result.all.return_value = []
        result.fetchall.return_value = []
        if "SELECT DISTINCT regexp_replace" in sql:
            result.fetchall.return_value = [("KXTEST",)]
        elif "AS series_prefix" in sql:
            result.all.return_value = [("KXTEST", True, False)]
        if "INSERT INTO futures_odds_snapshots" in sql:
            ts = params["ts"]
            stamps.extend(ts if isinstance(ts, list) else [ts])
        return result

    @asynccontextmanager
    async def session_ctx(**kwargs):
        session = AsyncMock()
        session.execute = execute
        yield session

    service = AsyncMock()
    service.get_events.return_value = ([{"markets": [market]}], None)

    redis = MagicMock()
    redis.get.return_value = None

    monkeypatch.setattr(kalshi_tasks, "get_task_session", session_ctx)
    monkeypatch.setattr(
        kalshi_tasks, "_ensure_futures_outcomes_external_id_index", AsyncMock()
    )
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: redis)
    monkeypatch.setattr(kalshi_api, "KalshiAPIService", lambda *a, **k: service)
    monkeypatch.setattr(
        "app.services.futures_chart_cache.mark_futures_chart_cache_dirty", AsyncMock()
    )
    monkeypatch.setattr("asyncio.sleep", AsyncMock())

    if writer == "settled_events":
        await kalshi_tasks._backfill_from_settled_events(
            limit=50, only_series=["KXTEST"]
        )
    else:
        await kalshi_tasks._backfill_candlestick_snapshots(limit=50)
    return stamps


@pytest.mark.asyncio
@pytest.mark.parametrize("writer", ["settled_events", "previous_price_backfill"])
async def test_settled_market_writes_no_snapshot_at_open_time(monkeypatch, writer):
    stamps = await _run(monkeypatch, writer, _market(close_time=CLOSE))
    assert stamps == [_at(CLOSE)]


@pytest.mark.asyncio
@pytest.mark.parametrize("writer", ["settled_events", "previous_price_backfill"])
async def test_no_close_or_settlement_time_writes_nothing(monkeypatch, writer):
    assert await _run(monkeypatch, writer, _market()) == []
