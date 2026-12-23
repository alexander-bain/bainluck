"""#11654 — yesterday afternoon's result is still lifted the next morning.

Seen in production on a Monday in late October (#11654): `Buccaneers` printed 10 upcoming games above
Sunday's 43–13 win (kickoff 1:00 PM ET), because #10186's 18-hour window let it
go at 7 AM ET Monday. The window now opens at the previous Eastern midnight.
Every clock here is pinned, on 2020-21 dates with the same weekdays (#12252).
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.routes import events as ev


def _utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=timezone.utc)


SUNDAY_1PM_ET = _utc(2020, 10, 25, 17, 0)
MONDAY_8AM_ET = _utc(2020, 10, 26, 12, 0)


def _in_window(now: datetime, kickoff: datetime) -> bool:
    return ev._recent_final_window_start(now) <= kickoff <= now


def test_sunday_afternoon_final_is_lifted_monday_morning():
    assert _in_window(MONDAY_8AM_ET, SUNDAY_1PM_ET)


def test_it_stays_until_monday_ends_and_then_lets_go():
    assert _in_window(_utc(2020, 10, 27, 3, 59), SUNDAY_1PM_ET)  # 11:59 PM Mon
    assert not _in_window(_utc(2020, 10, 27, 4, 1), SUNDAY_1PM_ET)  # 12:01 AM Tue


def test_an_older_final_is_not_lifted():
    assert not _in_window(MONDAY_8AM_ET, _utc(2020, 10, 25, 3, 0))  # Sat 11 PM ET


@pytest.mark.parametrize(
    "now, opens",
    [
        # The day after clocks fall back: yesterday's midnight is still EDT.
        (_utc(2020, 11, 2, 13, 0), "2020-11-01T00:00:00-04:00"),
        # The day after clocks spring forward: yesterday's midnight is EST.
        (_utc(2021, 3, 15, 13, 0), "2021-03-14T00:00:00-05:00"),
    ],
)
def test_the_window_opens_at_eastern_midnight_across_clock_changes(now, opens):
    assert ev._recent_final_window_start(now).isoformat() == opens
