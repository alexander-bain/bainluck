"""#14049: the NBA player slate reaches ingest and gaps turn the watchdog red."""

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import create_engine

from app.services.kalshi_api import KalshiAPIService
from app.tasks import base, watchdog
from app.tasks.kalshi import _floor_series_first


def _event(ticker: str, status: str) -> dict:
    return {
        "event_ticker": ticker,
        "title": "Denver vs Detroit: Player Stat",
        "category": "Sports",
        "markets": [
            {
                "ticker": f"{ticker}-DETNPLAYER3-20",
                "event_ticker": ticker,
                "yes_sub_title": "N. Player: 20+",
                "status": status,
                "yes_bid_dollars": "0.38",
                "yes_ask_dollars": "0.42",
            }
        ],
    }


@pytest.mark.asyncio
async def test_open_player_slate_reaches_ingest_even_when_history_has_the_series(
    monkeypatch, caplog
):
    series_tickers = ("KXNBAPTS", "KXNBAREB", "KXNBAAST")
    game_keys = ("24JAN15DENDET", "24JAN15PHXSAC")
    history = [
        _event(f"{series}-24JAN13DENDET", "finalized") for series in series_tickers
    ]
    history.append(_event(f"KXNBAPTS-{game_keys[0]}", "active") | {"markets": []})
    calls = []

    async def get_events(**kwargs):
        series = kwargs.get("series_ticker")
        if series is None:
            return history, None
        calls.append((series, kwargs["status"], kwargs["with_nested_markets"]))
        if (
            series in series_tickers
            and kwargs["status"] == "open"
            and kwargs["with_nested_markets"]
        ):
            return [_event(f"{series}-{key}", "active") for key in game_keys], None
        return [], None

    client = KalshiAPIService()
    monkeypatch.setattr(client, "get_events", get_events)
    monkeypatch.setattr(client, "get_markets", AsyncMock(return_value=([], None)))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    try:
        with caplog.at_level(logging.INFO, logger="app.services.kalshi_api"):
            events = await client.get_all_events(deadline=time.monotonic() + 400)
    finally:
        await client.close()

    assert calls[:3] == [(series, "open", True) for series in series_tickers]
    assert not any(
        series.endswith("PROT") or series == "KXNBA3PT" for series, *_ in calls
    )
    ordered = _floor_series_first(events)
    assert {event.event_ticker for event in ordered[:6]} == {
        f"{series}-{key}" for series in series_tickers for key in game_keys
    }
    assert all(
        event.markets and event.markets[0].yes_bid == 0.38 for event in ordered[:6]
    )
    assert all(event.markets[0].status == "finalized" for event in ordered[6:])
    for series in series_tickers:
        request_line = next(
            line
            for line in caplog.messages
            if f"NBA player lines requested for {series}:" in line
        )
        assert all(f"{series}-{key}" in request_line for key in game_keys)


# Execute the watchdog's actual bound statement against a small database.
# A result mocked by hand cannot catch a missing cutoff or venue predicate.
TIP = datetime(2024, 1, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def readings(monkeypatch):
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        for ddl in (
            "CREATE TABLE sports (id INTEGER, key TEXT)",
            "CREATE TABLE events (id INTEGER, sport_id INTEGER, status TEXT, commence_time DATETIME)",
            "CREATE TABLE futures_markets (id INTEGER, event_id INTEGER, source TEXT, "
            "created_at DATETIME, external_id TEXT)",
            "CREATE TABLE futures_outcomes (id INTEGER, market_id INTEGER)",
            "CREATE TABLE futures_odds_snapshots (id INTEGER, outcome_id INTEGER, bookmaker TEXT, "
            "captured_at DATETIME, probability NUMERIC)",
        ):
            connection.exec_driver_sql(ddl)

        @asynccontextmanager
        async def reader(**kwargs):
            yield Mock(execute=AsyncMock(side_effect=connection.execute))

        monkeypatch.setattr(base, "get_task_session", reader)
        yield connection
    engine.dispose()


def _stamp(at: datetime) -> str:
    return at.strftime("%Y-%m-%d %H:%M:%S.%f")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "series",
        "venue",
        "book",
        "minutes",
        "created_minutes",
        "probability",
        "event_id",
        "red",
    ),
    [
        ("KXNBAREB", "kalshi", "kalshi", -5, -10, 0.4, 1, False),
        ("KXNBAAST", "kalshi", "kalshi", 0, -10, 0.4, 1, True),
        ("KXNBAAST", "kalshi", "kalshi", 1, -10, 0.4, 1, True),
        ("KXNBAPTS", "kalshi", "kalshi", -5, 1, 0.4, 1, True),
        ("KXNBAPTS", "kalshi", "kalshi", -5, -10, 0.0, 1, True),
        ("KXNBAPTS", "kalshi", "kalshi", -5, -10, 1.0, 1, True),
        ("KXNBAPTS", "kalshi", "kalshi", -5, -10, 0.4, None, True),
        ("KXNBAPTS", "polymarket", "kalshi", -5, -10, 0.4, 1, True),
        ("KXNBAPTS", "kalshi", "polymarket", -5, -10, 0.4, 1, True),
        ("KXNBAGAME", "kalshi", "kalshi", -5, -10, 0.4, 1, True),
        ("KXNBAPTSPROT", "kalshi", "kalshi", -5, -10, 0.4, 1, True),
    ],
    ids=[
        "pregame",
        "at-tip",
        "live-only",
        "late-ingest",
        "zero",
        "one",
        "unlinked",
        "polymarket",
        "other-book",
        "winner",
        "protected",
    ],
)
async def test_watchdog_requires_a_linked_standard_reading_before_tip(
    readings,
    monkeypatch,
    series,
    venue,
    book,
    minutes,
    created_minutes,
    probability,
    event_id,
    red,
):
    readings.exec_driver_sql(
        "INSERT INTO sports VALUES (1, 'basketball_nba'), (2, 'basketball_ncaab')"
    )
    readings.exec_driver_sql(
        "INSERT INTO events VALUES (?, ?, ?, ?)",
        (1, 1, "scheduled", _stamp(TIP)),
    )
    readings.exec_driver_sql(
        "INSERT INTO futures_markets VALUES (?, ?, ?, ?, ?)",
        (
            1,
            event_id,
            venue,
            _stamp(TIP + timedelta(minutes=created_minutes)),
            f"{series}-24JAN15DENDET",
        ),
    )
    readings.exec_driver_sql("INSERT INTO futures_outcomes VALUES (1, 1)")
    readings.exec_driver_sql(
        "INSERT INTO futures_odds_snapshots VALUES (?, ?, ?, ?, ?)",
        (1, 1, book, _stamp(TIP + timedelta(minutes=minutes)), probability),
    )
    alert = Mock()
    monkeypatch.setattr(watchdog, "_alert", alert)

    result = await watchdog._run_nba_kalshi_pregame_watchdog(
        TIP + timedelta(minutes=10)
    )

    assert result == {
        "status": "red" if red else "ok",
        "games_checked": 1,
        "missing_event_ids": [1] if red else [],
    }
    if red:
        alert.assert_called_once()
        assert alert.call_args.args[:2] == ("nba_player_lines_missing", "kalshi")
        assert "[1]" in alert.call_args.args[2]
    else:
        alert.assert_not_called()


@pytest.mark.asyncio
async def test_watchdog_checks_each_nba_game_as_it_reaches_tip(readings, monkeypatch):
    readings.exec_driver_sql(
        "INSERT INTO sports VALUES (1, 'basketball_nba'), (2, 'basketball_ncaab')"
    )
    for game_id, sport_id, status, offset in (
        (1, 1, "scheduled", 0),
        (2, 1, "scheduled", 10),
        (3, 1, "cancelled", 0),
        (4, 2, "live", 0),
        (5, 1, "completed", -24 * 60),
        (6, 1, "live", 0),
    ):
        readings.exec_driver_sql(
            "INSERT INTO events VALUES (?, ?, ?, ?)",
            (game_id, sport_id, status, _stamp(TIP + timedelta(minutes=offset))),
        )
    alert = Mock()
    monkeypatch.setattr(watchdog, "_alert", alert)

    before_tip = await watchdog._run_nba_kalshi_pregame_watchdog(
        TIP - timedelta(seconds=1)
    )
    assert before_tip == {
        "status": "no_games",
        "games_checked": 0,
        "missing_event_ids": [],
    }
    alert.assert_not_called()

    monkeypatch.setattr(watchdog, "datetime", Mock(now=Mock(return_value=TIP)))
    redis = Mock()
    monkeypatch.setattr(watchdog, "_bounded_rc", Mock(return_value=redis))
    monkeypatch.setattr(
        watchdog, "_run_creation_freshness_watchdog", AsyncMock(return_value={})
    )
    monkeypatch.setattr(
        watchdog, "_run_phase_heartbeat_watchdog", Mock(return_value={})
    )
    monkeypatch.setattr(
        watchdog, "_run_bookmaker_curve_watchdog", Mock(return_value={})
    )
    monkeypatch.setattr(watchdog, "_read_vacuum_signals", AsyncMock())
    monkeypatch.setattr(watchdog, "_run_vacuum_block_watchdog", Mock(return_value={}))
    monkeypatch.setattr(
        watchdog,
        "_run_sports_tab_completeness_watchdog",
        AsyncMock(return_value={"status": "ok"}),
    )

    at_tip = await watchdog._run_freshness_watchdog()
    assert at_tip["nba_kalshi_pregame"] == {
        "status": "red",
        "games_checked": 2,
        "missing_event_ids": [1, 6],
    }
    redis.setex.assert_called_once()
    assert (
        json.loads(redis.setex.call_args.args[2])["nba_kalshi_pregame"]
        == at_tip["nba_kalshi_pregame"]
    )
    alert.assert_called_once()
