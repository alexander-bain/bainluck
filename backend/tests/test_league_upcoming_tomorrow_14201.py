"""#14201 (Call 78 Change 2) — the league page's Upcoming rail keeps tomorrow-only
teams on busy two-day slates.

With `UPCOMING_GAMES_LIMIT = 8`, a 10-game today slate plus a 9-game tomorrow
slate dropped tomorrow's games from the league Upcoming rail and `"Show all"`
sheet (measured real PostgreSQL `build_league` median at limit=24: 24.93ms
vs 26.54ms NBA, 26.99ms vs 24.70ms NHL; SQL statements unchanged at 24/25).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.models.models import Event
from app.routes.league_futures import (
    RESULTS_LIMIT,
    UPCOMING_GAMES_LIMIT,
    UPCOMING_TWIN_FOLD_HEADROOM,
    _folded_upcoming,
    upcoming_games_query,
)

NOW = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)


def _scheduled_event(
    event_id: int,
    home: str,
    away: str,
    commence_time: datetime,
    *,
    sport_id: int = 1,
) -> Event:
    return Event(
        id=event_id,
        sport_id=sport_id,
        home_team_name=home,
        away_team_name=away,
        commence_time=commence_time,
        status="scheduled",
        win_probability_sources={
            "betting": {"value": 0.54, "display_name": "Consensus Odds", "type": "betting"},
            "kalshi": {"value": 0.55, "display_name": "Kalshi", "type": "market"},
        },
    )


def _team_names(events: list[Event]) -> set[str]:
    names: set[str] = set()
    for ev in events:
        names.add(ev.home_team_name)
        names.add(ev.away_team_name)
    return names


def test_upcoming_cap_and_twin_fold_headroom_raised_for_two_day_slates():
    assert UPCOMING_GAMES_LIMIT == 24
    assert UPCOMING_TWIN_FOLD_HEADROOM == 24
    assert RESULTS_LIMIT == 8


def test_upcoming_games_query_limit_carries_new_cap_and_headroom():
    bare_sql = str(
        upcoming_games_query("basketball_nba", NOW).compile(
            compile_kwargs={"literal_binds": True}
        )
    )
    headroom_sql = str(
        upcoming_games_query(
            "basketball_nba",
            NOW,
            fold_headroom=UPCOMING_TWIN_FOLD_HEADROOM,
        ).compile(compile_kwargs={"literal_binds": True})
    )
    assert f"LIMIT {UPCOMING_GAMES_LIMIT + 1}" in bare_sql
    assert (
        f"LIMIT {UPCOMING_GAMES_LIMIT + 1 + UPCOMING_TWIN_FOLD_HEADROOM}"
        in headroom_sql
    )


def test_ten_game_today_plus_nine_game_tomorrow_keeps_tomorrow_only_team():
    rows: list[Event] = []
    # 10 distinct games today (indices 1..10)
    for i in range(10):
        rows.append(
            _scheduled_event(
                1000 + i,
                f"Today Home {i + 1}",
                f"Today Away {i + 1}",
                NOW + timedelta(hours=2, minutes=20 * i),
            )
        )
    # 9 distinct games tomorrow (indices 11..19), with Boston Celtics playing ONLY in #19
    for i in range(9):
        if i == 8:
            home, away = "Miami Heat", "Boston Celtics"
        else:
            home, away = f"Tomorrow Home {i + 1}", f"Tomorrow Away {i + 1}"
        rows.append(
            _scheduled_event(
                2000 + i,
                home,
                away,
                NOW + timedelta(hours=24, minutes=20 * i),
            )
        )

    folded = _folded_upcoming(rows)
    assert len(folded) == 19

    # Control: old 8-game cap dropped tomorrow's Boston Celtics game.
    assert "Boston Celtics" not in _team_names(folded[:8])

    rail = folded[:UPCOMING_GAMES_LIMIT]
    has_more = len(folded) > UPCOMING_GAMES_LIMIT
    assert len(rail) == 19
    assert has_more is False
    assert "Boston Celtics" in _team_names(rail)


def test_slate_larger_than_cap_truncates_at_24_and_sets_has_more():
    rows = [
        _scheduled_event(
            3000 + i,
            f"Club A{i}",
            f"Club B{i}",
            NOW + timedelta(hours=2, minutes=15 * i),
        )
        for i in range(25)
    ]
    folded = _folded_upcoming(rows)
    rail = folded[:UPCOMING_GAMES_LIMIT]
    has_more = len(folded) > UPCOMING_GAMES_LIMIT
    assert len(rail) == 24
    assert has_more is True
