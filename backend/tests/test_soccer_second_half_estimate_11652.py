"""#11652: the estimated soccer "2H" mark is the second-half kickoff, not half-time."""

from datetime import datetime, timedelta, timezone

import pytest

from app.utils.period_markers import SOURCE_ESTIMATED, estimated_period_markers


@pytest.mark.parametrize("sport_key", ["soccer_epl", "soccer_uefa_champs_league"])
def test_second_half_is_estimated_after_the_interval(sport_key: str) -> None:
    kickoff = datetime(2026, 10, 24, 14, 0, tzinfo=timezone.utc)

    second_half = estimated_period_markers(sport_key, kickoff)[1]

    assert second_half["period"] == "2H"
    assert second_half["source"] == SOURCE_ESTIMATED
    offset = datetime.fromisoformat(second_half["timestamp"]) - kickoff
    # 45 minutes of play plus a 15-minute break is the earliest it can start.
    assert timedelta(minutes=60) <= offset <= timedelta(minutes=68)
