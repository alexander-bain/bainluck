"""Guard tests for #15604 duplicate finished events."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils.duplicate_finished_events_guard import (
    check_no_new_duplicate_finished_events,
    duplicate_finished_events_sql,
    find_duplicate_finished_event_pairs,
)


def _ev(
    eid: int,
    *,
    sport_id: int = 10,
    home_team_id: int = 100,
    away_team_id: int = 200,
    commence_time: datetime | None = None,
    status: str = "completed",
    event_tags: list[str] | None = None,
):
    return SimpleNamespace(
        id=eid,
        sport_id=sport_id,
        home_team_id=home_team_id,
        away_team_id=away_team_id,
        commence_time=commence_time or datetime(2026, 6, 1, 18, 0, tzinfo=timezone.utc),
        status=status,
        event_tags=event_tags or [],
    )


def test_duplicate_finished_events_guard_detects_5m_window_and_swapped_teams():
    t0 = datetime(2026, 6, 1, 18, 0, tzinfo=timezone.utc)
    events = [
        _ev(1, commence_time=t0),
        _ev(2, commence_time=t0 + timedelta(minutes=5)),  # exact 5m boundary -> caught
        _ev(3, commence_time=t0 + timedelta(minutes=5, seconds=1)),  # 5m+1s -> not a dup of 1 (but dup of 2)
        _ev(4, home_team_id=200, away_team_id=100, commence_time=t0, sport_id=11),  # different league -> separate
        _ev(5, home_team_id=200, away_team_id=100, commence_time=t0 + timedelta(minutes=2), sport_id=11),  # swapped teams, same league -> caught
        _ev(6, commence_time=t0, event_tags=["provenance:duplicate-of:1"]),  # already tagged -> excluded
        _ev(7, commence_time=t0, status="upcoming"),  # non-completed -> excluded
    ]
    pairs = find_duplicate_finished_event_pairs(events)
    assert pairs == [(1, 2), (2, 3), (4, 5)]


def test_duplicate_finished_events_guard_fails_above_zero_for_new_rows():
    t0 = datetime(2026, 6, 1, 18, 0, tzinfo=timezone.utc)
    events = [_ev(10, commence_time=t0), _ev(11, commence_time=t0 + timedelta(minutes=1))]

    # Allowlisted pair passes and reports count.
    total, new_pairs = check_no_new_duplicate_finished_events(events, allowlisted_pairs=[(10, 11)])
    assert total == 1
    assert new_pairs == []

    # Any new un-allowlisted pair fails above zero.
    with pytest.raises(AssertionError, match="Found 1 new duplicate finished event pair"):
        check_no_new_duplicate_finished_events(events)

    assert "ABS(EXTRACT(EPOCH FROM (a.commence_time - b.commence_time))) <= 300" in duplicate_finished_events_sql()
