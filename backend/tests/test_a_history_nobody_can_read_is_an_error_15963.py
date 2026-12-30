"""#15963: a price history nobody can read is an error, not an empty history.

A venue that starts sending its times in milliseconds has every point dropped one by one.
The fill then said "nothing there" and closed as complete, so the hole in the chart stayed
and no alarm rang.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from app.services.polymarket_api import PolymarketAPIService
from app.tasks import futures_chart_series_fill as ffill
from app.tasks import generic_market_history_fill as gfill
from app.utils.futures_chart_series import CandleCall
from app.utils.task_verdict import COMPLETE, FAILED, PARTIAL, verdict_for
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
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={"data": points})),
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
    summary, verdict = await _run(monkeypatch, [{"timestamp": ts, "price": 0.4} for ts in SECONDS])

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
    tier, stats = await _candles(monkeypatch, {"KXMADEUP-A": [_candle(ts, None) for ts in SECONDS]})

    assert tier["KXMADEUP-A"] == [] and "fetch_errors" not in stats


# ── the tournament charts: the second job behind the same two tiers ──────────

HOURS = [int((NOW - timedelta(hours=h)).timestamp()) for h in range(1, 30)]


def _tournament(market_id, status="open"):
    """A made-up tournament with four contracts at one venue."""
    outcomes = [
        SimpleNamespace(
            id=market_id * 10 + i,
            name=f"Made-up Player {i}",
            external_id=f"KXMADEUP{market_id}-{i}",
            current_probability=0.4 - i / 10,
        )
        for i in range(4)
    ]
    return SimpleNamespace(
        id=market_id,
        name="Made-up Open Winner",
        source="kalshi",
        status=status,
        outcomes=outcomes,
        created_at=NOW - timedelta(days=10),
        market_metadata={},
    )


async def _tournament_run(monkeypatch, markets, unreadable=(), *, dry_run=True, silent=()):
    """The real job over made-up tournaments; ``unreadable`` contracts send milliseconds."""

    class _Venue:
        async def get_markets_candlesticks_raw(self, *, tickers, **_kw):
            return {
                t: (
                    []
                    if t in silent
                    else [_candle(ts * (1000 if t in unreadable else 1)) for ts in HOURS]
                )
                for t in tickers
            }

        async def close(self):
            return None

    by_id = {m.id: m for m in markets}
    saved: dict[int, tuple[dict, bool]] = {}

    async def legs(_session, market, *, stats=None):
        return [market]

    async def no_captures(_session, _ids):
        return {}

    async def nothing_eligible(_session, **_kw):
        return []

    class _OneAtATime(_Session):
        def __init__(self):
            self.ids = iter(by_id)

        async def execute(self, *_a, **_k):
            return _Result(value=by_id.get(next(self.ids)))

    monkeypatch.setattr(ffill, "REQUEST_PAUSE_SECONDS", 0)
    monkeypatch.setattr(ffill, "find_venue_legs", legs)
    monkeypatch.setattr(ffill, "capture_series_by_name", no_captures)
    monkeypatch.setattr(ffill, "eligible_market_ids", nothing_eligible)
    monkeypatch.setattr(
        ffill,
        "write_cached_series",
        lambda market_id, payload, *, settled: not saved.update({market_id: (payload, settled)}),
    )
    monkeypatch.setattr(ffill, "note_fill", lambda _market_id: None)
    monkeypatch.setattr("app.services.kalshi_api.KalshiAPIService", _Venue)
    monkeypatch.setattr("app.tasks.base.get_task_session", _OneAtATime)
    summary = await ffill.run_futures_chart_series_fill(list(by_id), dry_run=dry_run)
    return summary, verdict_for("futures_chart_series", summary), saved


@pytest.fixture(autouse=True)
def _the_clock(monkeypatch):
    class _Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(ffill, "datetime", _Now)


@pytest.mark.asyncio
async def test_a_tournament_nobody_can_read_fails_its_job(monkeypatch):
    cup = _tournament(1)
    summary, verdict, _ = await _tournament_run(
        monkeypatch, [cup], {o.external_id for o in cup.outcomes}
    )

    assert (summary["terminal"], verdict.verdict) == ("failed", FAILED)
    assert summary["results"][0]["status"] == "empty"
    assert summary["results"][0]["unreadable_points"] >= 4 * len(HOURS)
    assert summary["errors"][0].startswith("market:1: ")
    assert "none could be read" in summary["errors"][0]


@pytest.mark.asyncio
async def test_one_contract_nobody_can_read_warns_and_the_other_three_stay(monkeypatch):
    cup = _tournament(1)
    summary, verdict, _ = await _tournament_run(monkeypatch, [cup], {cup.outcomes[0].external_id})

    assert (summary["terminal"], verdict.verdict) == ("partial", PARTIAL)
    assert summary["results"][0]["status"] == "built"
    assert summary["results"][0]["outcomes_built"] == 3
    assert "none could be read" in summary["errors"][0]


@pytest.mark.asyncio
async def test_one_tournament_nobody_can_read_does_not_hide_the_next(monkeypatch):
    lost, good = _tournament(1), _tournament(2)
    summary, verdict, _ = await _tournament_run(
        monkeypatch, [lost, good], {o.external_id for o in lost.outcomes}
    )

    assert (summary["terminal"], verdict.verdict) == ("partial", PARTIAL)
    assert [r["status"] for r in summary["results"]] == ["empty", "built"]
    assert len(summary["errors"]) >= 1 and "market:2" not in " ".join(summary["errors"])


@pytest.mark.asyncio
async def test_a_tournament_that_can_be_read_and_one_without_history_are_complete(monkeypatch):
    good, quiet = _tournament(1), _tournament(2)
    summary, verdict, _ = await _tournament_run(
        monkeypatch, [good, quiet], silent={o.external_id for o in quiet.outcomes}
    )

    assert [r["status"] for r in summary["results"]] == ["built", "empty"]
    assert (summary["terminal"], summary["errors"]) == ("complete", [])
    assert verdict.verdict == COMPLETE


@pytest.mark.asyncio
@pytest.mark.parametrize("readable", [True, False])
async def test_a_finished_tournament_is_final_only_when_it_could_be_read(monkeypatch, readable):
    cup = _tournament(1, status="settled")
    lost = set() if readable else {cup.outcomes[0].external_id}
    _, _, saved = await _tournament_run(monkeypatch, [cup], lost, dry_run=False)

    payload, kept_as_final = saved[1]
    assert len(payload["outcomes"]) == (4 if readable else 3)
    assert kept_as_final is readable


@pytest.mark.asyncio
async def test_no_tournament_to_ask_is_no_success_and_no_failure(monkeypatch):
    summary, verdict, _ = await _tournament_run(monkeypatch, [])

    assert summary["terminal"] == "no_work" and verdict.verdict not in (COMPLETE, FAILED)
