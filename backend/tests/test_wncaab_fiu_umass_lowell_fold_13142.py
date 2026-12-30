"""#13142 — two more women's college basketball schools spelled two ways.

One row holds the ESPN id and the other the sportsbook id, so only the name
keeps them apart. Each pair must fold to one row; a near-miss name must not.
"""

from datetime import datetime, timezone

import pytest

from app.models.models import Event, Sport
from app.utils.event_twin_fold import fold_twin_events

WNCAAB = Sport(
    id=42, key="basketball_wncaab", name="WNCAAB", group="Basketball", active=True
)
COMMENCE = datetime(2020, 1, 15, 21, 30, tzinfo=timezone.utc)


def _event(event_id: int, away: str, home: str, **ids: str) -> Event:
    event = Event(
        id=event_id,
        sport_id=WNCAAB.id,
        away_team_name=away,
        home_team_name=home,
        commence_time=COMMENCE,
        status="scheduled",
        win_probability_sources={},
        **ids,
    )
    event.sport = WNCAAB
    return event


@pytest.mark.parametrize(
    "espn_names,book_names",
    [
        (
            ("Florida Atlantic Owls", "Florida International Panthers"),
            ("Florida Atlantic Owls", "Florida Int'l Golden Panthers"),
        ),
        (
            ("UMass Lowell River Hawks", "Stonehill Skyhawks"),
            ("Massachusetts-Lowell River Hawks", "Stonehill Skyhawks"),
        ),
    ],
)
def test_both_anchored_spelling_pair_is_one_row(espn_names, book_names):
    espn = _event(1, *espn_names, espn_id="espn-1")
    book = _event(2, *book_names, external_id="odds-2")

    assert len(fold_twin_events([espn, book]).events) == 1


@pytest.mark.parametrize(
    "left,right",
    [
        ("Florida Int'l Golden Panthers", "Florida Atlantic Owls"),
        ("Massachusetts-Lowell River Hawks", "Massachusetts Minutewomen"),
    ],
)
def test_a_different_school_stays_a_separate_row(left, right):
    one = _event(1, left, "Stonehill Skyhawks", espn_id="espn-1")
    other = _event(2, right, "Stonehill Skyhawks", external_id="odds-2")

    assert len(fold_twin_events([one, other]).events) == 2
