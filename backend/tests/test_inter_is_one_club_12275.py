"""#12275 — "Inter" and "Internazionale" are one Serie A club, so one game is one card.

Kalshi's "Cagliari vs Inter" made a row at a placeholder midnight, `suspended`, no
score, and every market of the game hung on it. The schedule's "Cagliari v
Internazionale" held the 0-1 and no market. The display fold joins such a pair by
the league's own spelling table; the table knew "Internazionale" and not "Inter".
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils.event_twin_fold import fold_twin_events
from app.utils.venue_club_spellings import venue_spellings_of

KICKOFF = datetime(2020, 8, 30, 18, 45, tzinfo=timezone.utc)
MIDNIGHT = datetime(2020, 8, 30, tzinfo=timezone.utc)
SERIE_A = "soccer_italy_serie_a"


def _row(
    event_id, home, away, *, start, source, league=SERIE_A, status, score=None, ext=None
):
    return SimpleNamespace(
        id=event_id,
        sport_id=1,
        sport=SimpleNamespace(key=league),
        home_team_name=home,
        away_team_name=away,
        commence_time=start,
        commence_time_source=source,
        status=status,
        home_score=score[0] if score else None,
        away_score=score[1] if score else None,
        espn_id=None,
        external_id=ext,
        statpal_fixture_id=None,
        opening_home_probability=None,
        opening_away_probability=None,
        win_probability_sources={},
    )


def _schedule(home="Cagliari", away="Internazionale", *, start=KICKOFF, league=SERIE_A):
    return _row(
        1,
        home,
        away,
        start=start,
        source="odds_api",
        league=league,
        status="closed",
        score=(0, 1),
        ext="schedule-1",
    )


def _market(home="Cagliari", away="Inter", *, start=MIDNIGHT, league=SERIE_A):
    return _row(
        2,
        home,
        away,
        start=start,
        source="kalshi_ticker",
        league=league,
        status="suspended",
    )


def _served(*rows):
    return [event.id for event in fold_twin_events(rows).events]


@pytest.mark.parametrize("league", [SERIE_A, "soccer_uefa_champs_league"])
def test_the_market_row_joins_the_game_that_was_played(league):
    result = fold_twin_events([_market(league=league), _schedule(league=league)])
    assert [event.id for event in result.events] == [1]
    assert result.survivor_of == {2: 1}


@pytest.mark.parametrize(
    "schedule",
    [
        {"away": "AC Milan"},
        {"home": "Torino"},
        {"home": "Internazionale", "away": "Cagliari"},
        {"start": KICKOFF + timedelta(days=1)},
    ],
    ids=["the other Milan club", "another opponent", "sides swapped", "the next day"],
)
def test_another_game_stays_its_own_card(schedule):
    assert _served(_schedule(**schedule), _market()) == [1, 2]


def test_equal_names_do_not_loosen_the_clock():
    """Two rows with real kick-offs an hour apart are still two games."""
    late = _market(start=KICKOFF + timedelta(hours=1))
    late.commence_time_source = "kalshi"
    assert _served(_schedule(), late) == [1, 2]


@pytest.mark.parametrize(
    "stored, asked",
    [
        ("Internazionale", "inter"),
        ("Internazionale", "inter milan"),
        ("Inter Milan", "inter"),
    ],
)
def test_a_new_market_reaches_the_stored_club(stored, asked):
    assert asked in venue_spellings_of(stored, sport_key=SERIE_A)
    assert asked not in venue_spellings_of(stored)
    assert asked not in venue_spellings_of("AC Milan", sport_key=SERIE_A)
