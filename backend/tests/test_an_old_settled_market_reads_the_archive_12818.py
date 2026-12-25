"""#12818: opening an old settled Kalshi market shows its history, not one point.

Two to three months after a market settles Kalshi moves it to an archive. The
address our fill reads then answers with nothing, so the chart held the result
alone. The fill now asks the archive for the contracts that came back empty.
Nothing here fetches: the venue is a stand-in.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

import app.tasks.futures_chart_series_fill as series_fill
import app.tasks.generic_market_history_fill as fill
import app.tasks.kalshi_cliff as cliff

NOW = datetime(2020, 6, 30, 12, 0, tzinfo=timezone.utc)
CUTOFF = NOW - timedelta(days=61)
SETTLED = NOW - timedelta(days=120)
LISTED = SETTLED - timedelta(days=10)


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    monkeypatch.setattr(series_fill, "REQUEST_PAUSE_SECONDS", 0)
    monkeypatch.setattr(cliff, "HISTORICAL_429_RETRY_S", 0)
    monkeypatch.setattr(cliff, "_now", lambda: NOW)


def candle(at, bid, ask, last=None):
    """One archive candle: prices are spelled without the `_dollars` ending."""
    return {
        "end_period_ts": int(at.timestamp()),
        "yes_bid": {"close": bid},
        "yes_ask": {"close": ask},
        "price": {"close": last, "previous": "0.0100"},
    }


def refusal(status):
    request = httpx.Request("GET", "https://example.invalid/")
    return httpx.HTTPStatusError(
        str(status), request=request, response=httpx.Response(status, request=request)
    )


class Venue:
    """Kalshi for an old market: the live address answers, and holds nothing."""

    def __init__(self, archive, *, live=None, cutoff=CUTOFF):
        self.archive, self.live, self.cutoff = archive, live or {}, cutoff
        self.archive_requests: list[tuple[str, int, int, int]] = []

    async def get_markets_candlesticks_raw(self, *, tickers, **_window):
        return {ticker: self.live.get(ticker, []) for ticker in tickers}

    async def get_historical_cutoff(self):
        if isinstance(self.cutoff, Exception):
            raise self.cutoff
        return {"market_settled_ts": self.cutoff.isoformat()}

    async def get_historical_market_candlesticks_raw(
        self, ticker, *, period_interval, start_ts, end_ts
    ):
        self.archive_requests.append((ticker, period_interval, start_ts, end_ts))
        answer = self.archive[ticker]
        if isinstance(answer, Exception):
            raise answer
        return [c for c in answer if start_ts <= c["end_period_ts"] <= end_ts]


def a_market(*names, status="resolved", settled=SETTLED, **over):
    fields = {
        "id": 7,
        "source": "kalshi",
        "external_id": "KXTOWN-20",
        "status": status,
        "created_at": LISTED,
        "resolution_date": settled,
        "settled_at": None,
        "mutually_exclusive": True,
        "outcomes": [
            SimpleNamespace(
                id=10 + i,
                name=name,
                external_id=f"KXTOWN-20-{name.upper()}",
                current_probability=0.9 - i / 10,
                is_winner=None,
            )
            for i, name in enumerate(names)
        ],
    }
    return SimpleNamespace(**{**fields, **over})


def journey(settled=SETTLED):
    """Two days of hourly prices, the last hour before settlement, and what the
    archive also holds from the settlement on."""
    hours = [settled - timedelta(hours=h) for h in range(48, 0, -1)]
    return [candle(at, "0.3000", "0.3200", "0.3100") for at in hours] + [
        candle(settled, "0.9900", "1.0000", "0.9900"),
        candle(settled + timedelta(hours=1), "0.9900", "1.0000", "0.9900"),
    ]


async def build(market, venue):
    return await fill.build_generic_history(None, market, kalshi_service=venue, now=NOW)


def drawn(payload, outcome_id=10):
    return payload["outcomes"][str(outcome_id)]["points"]


async def test_a_market_that_settled_long_ago_gets_its_prices_from_the_archive():
    venue = Venue({"KXTOWN-20-HARBOR": journey()})
    payload = await build(a_market("Harbor"), venue)

    points = drawn(payload)
    assert payload["status"] == "ok" and payload["stats"]["fetched_points"] == 48
    stamps = [datetime.fromisoformat(p[0]) for p in points]
    assert stamps[0] == SETTLED - timedelta(hours=48)
    assert max(stamps) < SETTLED, "nothing at or after the settlement"
    # The price, and the book beside it, which the chart asks for its support.
    assert points[0][1:6] == [0.31, 0.30, 0.32, 0.31, "kalshi_candle_60m"]
    # Hourly, from listing to settlement, in one request.
    assert venue.archive_requests == [
        ("KXTOWN-20-HARBOR", 60, int(LISTED.timestamp()), int(SETTLED.timestamp()))
    ]
    # And it is the answer: the market is not asked again for a week.
    assert fill.answers_a_settled_market({**payload, "market_settled": True})


async def test_a_carried_price_and_an_empty_book_are_not_points():
    at = SETTLED - timedelta(hours=5)
    only_previous = candle(at, None, None)
    nobody_there = candle(at + timedelta(hours=1), "0.0000", "0.9900")
    real = candle(at + timedelta(hours=2), "0.4000", "0.4200")
    venue = Venue({"KXTOWN-20-HARBOR": [only_previous, nobody_there, real]})
    payload = await build(a_market("Harbor"), venue)
    assert [p[1] for p in drawn(payload)] == [0.41]


async def test_a_market_after_the_cutoff_never_asks_the_archive():
    recent = CUTOFF + timedelta(minutes=1)
    venue = Venue({"KXTOWN-20-HARBOR": journey(recent)})
    payload = await build(a_market("Harbor", settled=recent), venue)
    assert venue.archive_requests == [] and payload["status"] == "empty"


async def test_an_open_market_never_asks_the_archive():
    venue = Venue({"KXTOWN-20-HARBOR": journey()})
    await build(a_market("Harbor", status="open"), venue)
    assert venue.archive_requests == []


@pytest.mark.parametrize("status", [429, 500])
async def test_a_refusal_at_the_usual_address_never_asks_the_archive(status):
    """Only a silence earns the second question: the next attempt starts over."""
    venue = Venue({"KXTOWN-20-HARBOR": journey()})

    async def refuse(**_window):
        raise refusal(status)

    venue.get_markets_candlesticks_raw = refuse
    payload = await build(a_market("Harbor"), venue)
    assert venue.archive_requests == [] and payload["status"] == "degraded"
    assert not fill.attempt_reached_the_venue(payload)


async def test_only_the_contracts_the_live_address_had_nothing_for_are_asked():
    at = SETTLED - timedelta(hours=3)
    live = {
        "end_period_ts": int(at.timestamp()),
        "yes_bid": {"close_dollars": "0.5000"},
        "yes_ask": {"close_dollars": "0.5200"},
        "price": {"close_dollars": "0.5100"},
    }
    venue = Venue({"KXTOWN-20-PINE": journey()}, live={"KXTOWN-20-HARBOR": [live]})
    payload = await build(a_market("Harbor", "Pine"), venue)
    assert [r[0] for r in venue.archive_requests] == ["KXTOWN-20-PINE"]
    assert [p[1] for p in drawn(payload, 10)] == [0.51]
    assert len(drawn(payload, 11)) == 48


async def test_a_contract_the_archive_does_not_hold_is_an_empty_answer():
    venue = Venue({"KXTOWN-20-HARBOR": refusal(404), "KXTOWN-20-PINE": journey()})
    payload = await build(a_market("Harbor", "Pine"), venue)
    assert payload["status"] == "ok" and list(payload["outcomes"]) == ["11"]
    assert fill.attempt_reached_the_venue(payload)

    alone = await build(a_market("Harbor"), Venue({"KXTOWN-20-HARBOR": refusal(404)}))
    assert alone["status"] == "empty" and alone["outcomes"] == {}
    # The venue answered, so this is one of the three empties that end the asking.
    assert fill.next_settled_empty_attempts(None, alone, settled=True) == 1


async def test_a_refusal_for_asking_too_often_is_an_error_and_stops_the_asking():
    venue = Venue(
        {
            "KXTOWN-20-HARBOR": journey(),
            "KXTOWN-20-PINE": refusal(429),
            "KXTOWN-20-ELM": journey(),
        }
    )
    payload = await build(a_market("Harbor", "Pine", "Elm"), venue)
    assert payload["status"] == "degraded" and list(payload["outcomes"]) == ["10"]
    assert "KXTOWN-20-ELM" not in {r[0] for r in venue.archive_requests}
    assert not fill.attempt_reached_the_venue(payload)
    assert fill.next_settled_empty_attempts(None, payload, settled=True) == 0


async def test_when_the_cutoff_cannot_be_read_sixty_one_days_stand_in():
    venue = Venue({"KXTOWN-20-HARBOR": journey()}, cutoff=refusal(500))
    assert (await build(a_market("Harbor"), venue))["status"] == "ok"
    recent = NOW - timedelta(days=60)
    venue = Venue({"KXTOWN-20-HARBOR": journey(recent)}, cutoff=refusal(500))
    await build(a_market("Harbor", settled=recent), venue)
    assert venue.archive_requests == []


async def test_a_market_that_beat_its_schedule_settled_when_we_saw_the_result():
    """The stored end is still ahead, so it cannot date the settlement."""
    ahead = NOW + timedelta(days=200)
    venue = Venue({"KXTOWN-20-HARBOR": journey()})
    seen = a_market("Harbor", settled=ahead, settled_at=SETTLED)
    assert len(drawn(await build(seen, venue))) == 48
    assert venue.archive_requests[0][3] == int(SETTLED.timestamp())

    # Nothing dates it: ask up to now, the archive holds only what was traded.
    venue = Venue({"KXTOWN-20-HARBOR": journey()[:48]})
    assert len(drawn(await build(a_market("Harbor", settled=ahead), venue))) == 48


async def test_a_row_first_stored_after_the_settlement_looks_back_from_it():
    venue = Venue({"KXTOWN-20-HARBOR": journey()})
    late = a_market("Harbor", created_at=SETTLED + timedelta(days=3))
    assert len(drawn(await build(late, venue))) == 48
    start = venue.archive_requests[0][2]
    assert start == int((SETTLED - timedelta(days=30)).timestamp())
