"""Guard: same-day major-league games starting >6h out rank above recent finals and futures (#15184).

Matches the morning Sports "All" specimen from #15184: at 10:15 AM PT, a
4:00 PM PT NBA Cup semifinal sits inside `IMMINENT_UPCOMING_WINDOW` (6h), while
a 6:30 PM PT same-day NBA Cup semifinal starts 8h15m later and fell into
`later_upcoming_major` — behind every recent final and behind the entire futures
shelf (rank 76 of 90, past the iPhone app's 50-item main page).

Both directions are pinned:
1. A same-day major-league game past 6h sits after live and <6h imminent games,
   and strictly before recent finals and futures shelf cards.
2. A tomorrow major-league game and a same-day minor-league game past 6h stay in
   later upcoming behind recent finals and futures.
3. Quiet-day rules (#13095) stay intact when live and <6h imminent games are 0.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.utils.sports_all_order import order_sports_all_feed

# 10:15 AM PT on Jan 15, 2025 (18:15 UTC)
MORNING_NOW = datetime(2025, 1, 15, 18, 15, 0, tzinfo=timezone.utc)


def _event(
    event_id: int,
    *,
    sport: str = "basketball_nba",
    status: str = "scheduled",
    score: float = 50.0,
    commence_dt: datetime | None = None,
) -> dict:
    dt = commence_dt or MORNING_NOW
    return {
        "type": "event",
        "score": score,
        "_rank_score": score,
        "data": {
            "id": event_id,
            "sport": sport,
            "status": status,
            "home_team": f"Home {event_id}",
            "away_team": f"Away {event_id}",
            "commence_time": dt.isoformat(),
        },
    }


def _future(market_id: int, *, score: float = 90.0) -> dict:
    return {
        "type": "futures",
        "score": score,
        "_rank_score": score,
        "data": {"id": market_id, "name": f"Futures {market_id}"},
    }


def test_same_day_evening_major_game_ranks_above_recent_finals_and_futures_shelf():
    """At 10:15 AM PT, a 6:30 PM PT same-day NBA game beats finals & futures, while tomorrow & minor stay later."""
    live_game = _event(
        1, sport="basketball_nba", status="live", score=80.0, commence_dt=MORNING_NOW - timedelta(hours=1)
    )
    imminent_nba = _event(
        2,
        sport="basketball_nba",
        status="scheduled",
        score=50.0,
        commence_dt=datetime(2025, 1, 16, 0, 0, 0, tzinfo=timezone.utc),  # 4:00 PM PT (5h45m)
    )
    evening_nba = _event(
        3,
        sport="basketball_nba",
        status="scheduled",
        score=34.0,
        commence_dt=datetime(2025, 1, 16, 2, 30, 0, tzinfo=timezone.utc),  # 6:30 PM PT same PT day (8h15m)
    )
    recent_finals = [
        _event(
            100 + i,
            sport="icehockey_nhl",
            status="completed",
            score=70.0 - i,
            commence_dt=MORNING_NOW - timedelta(hours=3),
        )
        for i in range(10)
    ]
    futures_shelf = [_future(200 + i, score=95.0 - i) for i in range(15)]
    tomorrow_nba = _event(
        4,
        sport="basketball_nba",
        status="scheduled",
        score=90.0,
        commence_dt=datetime(2025, 1, 16, 18, 0, 0, tzinfo=timezone.utc),  # 10:00 AM PT next day
    )
    same_day_minor = _event(
        5,
        sport="icehockey_ahl",
        status="scheduled",
        score=85.0,
        commence_dt=datetime(2025, 1, 16, 2, 30, 0, tzinfo=timezone.utc),  # 6:30 PM PT same day, minor
    )

    pool = (
        futures_shelf
        + recent_finals
        + [tomorrow_nba, same_day_minor, evening_nba, imminent_nba, live_game]
    )
    ordered = order_sports_all_feed(pool, now=MORNING_NOW)
    ids = [it["data"]["id"] for it in ordered]

    assert len(ids) == len(pool)
    rank_live = ids.index(1)
    rank_imminent = ids.index(2)
    rank_evening = ids.index(3)
    first_final_rank = min(ids.index(100 + i) for i in range(10))
    first_future_rank = min(ids.index(200 + i) for i in range(15))
    rank_tomorrow = ids.index(4)
    rank_minor = ids.index(5)

    assert rank_live < rank_imminent < rank_evening < first_final_rank
    assert rank_evening < first_future_rank
    # Opposite direction (gotcha 43): tomorrow major & same-day minor stay after finals and futures.
    assert rank_tomorrow > first_final_rank and rank_tomorrow > first_future_rank
    assert rank_minor > first_final_rank and rank_minor > first_future_rank


def test_quiet_day_still_lets_futures_shelf_lead_when_no_live_or_imminent():
    """Ruling 256: B / #13095 quiet day still puts shelf_lead first when live + <6h imminent are empty."""
    evening_nba = _event(
        3,
        sport="basketball_nba",
        status="scheduled",
        score=34.0,
        commence_dt=datetime(2025, 1, 16, 2, 30, 0, tzinfo=timezone.utc),  # 6:30 PM PT same PT day
    )
    recent_final = _event(
        100,
        sport="basketball_nba",
        status="completed",
        score=90.0,
        commence_dt=MORNING_NOW - timedelta(hours=3),
    )
    futures_shelf = [_future(200, score=82.0), _future(201, score=75.0)]

    pool = [recent_final, evening_nba] + futures_shelf
    ordered = order_sports_all_feed(pool, now=MORNING_NOW)
    assert [it["data"]["id"] for it in ordered] == [200, 201, 100, 3]
