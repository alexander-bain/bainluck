"""#15604 — a finished game the guard counts as stored twice is served once.

`duplicate_finished_events_guard` counts two finished rows of one league, bound to
the same two teams, that start within five minutes. The rows stay stored (ruling 048
joins stored rows by a shared provider id only), so the list is where a reader stops
seeing the game twice. Both halves are run here on the same made-up rows.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils.duplicate_finished_events_guard import (
    check_no_new_duplicate_finished_events,
    find_duplicate_finished_event_pairs,
)
from app.utils.event_twin_fold import fold_twin_events

START = datetime(2020, 11, 24, 23, 0, tzinfo=timezone.utc)
HARBOR, NORTHFIELD = 501, 502


def _row(
    event_id, home, away, *, minutes=0, teams=(HARBOR, NORTHFIELD), score=(96, 50), **kw
):
    return SimpleNamespace(
        id=event_id,
        sport_id=1,
        sport=SimpleNamespace(key=kw.get("league", "basketball_ncaab")),
        home_team_name=home,
        away_team_name=away,
        home_team_id=teams[0],
        away_team_id=teams[1],
        commence_time=START + timedelta(minutes=minutes),
        commence_time_source=None,
        status=kw.get("status", "completed"),
        home_score=score[0] if score else None,
        away_score=score[1] if score else None,
        espn_id=kw.get("espn_id"),
        external_id=kw.get("external_id"),
        statpal_fixture_id=None,
        opening_home_probability=None,
        opening_away_probability=None,
        win_probability_sources=kw.get("sources") or {},
        event_tags=[],
    )


def _espn(**kw):
    return _row(
        1, "Harbor Gulls", "NF State Herons", espn_id="401", sources={"espn": 0.9}, **kw
    )


def _book(home="Harbor Gulls", away="Northfield St Herons", **kw):
    kw = {"external_id": "book-1", "sources": {"stat_model": 0.8}, **kw}
    return _row(2, home, away, **kw)


@pytest.mark.parametrize(
    "league", ["basketball_ncaab", "soccer_italy_serie_a", "icehockey_nhl"]
)
@pytest.mark.parametrize("minutes", [0, 1, 5])
def test_a_pair_the_guard_counts_is_served_once(league, minutes):
    rows = [_espn(league=league), _book(league=league, minutes=minutes)]
    assert find_duplicate_finished_event_pairs(rows) == [(1, 2)]
    with pytest.raises(AssertionError, match="1 new duplicate finished event pair"):
        check_no_new_duplicate_finished_events(rows)

    result = fold_twin_events(rows)
    assert [event.id for event in result.events] == [1]
    assert set(result.merged_sources[1]) == {"espn", "stat_model"}
    assert check_no_new_duplicate_finished_events(result.events) == (0, [])


def test_the_feed_listing_one_final_twice_is_served_once():
    """One feed, two ids for one finished game: the same teams, start and final."""
    rows = [
        _book(),
        _row(3, "Harbor", "Northfield State", external_id="book-2", minutes=1),
    ]
    assert find_duplicate_finished_event_pairs(rows) == [(2, 3)]
    assert [event.id for event in fold_twin_events(rows).events] == [2]


def test_sides_listed_the_other_way_round_turn_their_numbers_with_them():
    away_first = _book(
        "Northfield St Herons",
        "Harbor Gulls",
        teams=(NORTHFIELD, HARBOR),
        score=(50, 96),
        sources={"kalshi": {"value": 0.2, "updated_at": START.isoformat()}},
    )
    rows = [_espn(), away_first]
    assert find_duplicate_finished_event_pairs(rows) == [(1, 2)]
    result = fold_twin_events(rows)
    assert [event.id for event in result.events] == [1]
    assert result.flipped_loser_ids == {2}
    assert result.merged_sources[1]["kalshi"]["value"] == pytest.approx(0.8)


@pytest.mark.parametrize(
    "other",
    [
        {"minutes": 6},
        {"teams": (HARBOR, 503)},
        {"teams": (HARBOR, None)},
        {"league": "basketball_wncaab"},
        {"score": (96, 51)},
        {"away": "Riverton Owls"},
        {"espn_id": "402"},
        # The other way round with a score that does not turn into ours.
        {"teams": (NORTHFIELD, HARBOR)},
        {"teams": (NORTHFIELD, HARBOR), "score": (50, 96), "status": "live"},
    ],
    ids=[
        "six minutes apart",
        "another opponent",
        "an opponent with no team id",
        "another league",
        "another final",
        "a row bound to the wrong team",
        "another ESPN game",
        "reversed, same digits",
        "reversed, still running",
    ],
)
def test_rows_that_are_not_proven_one_game_stay_two_cards(other):
    assert [e.id for e in fold_twin_events([_espn(), _book(**other)]).events] == [1, 2]


def test_before_and_during_the_game_it_is_one_card_too():
    before = {"status": "scheduled", "score": None}
    assert [
        e.id for e in fold_twin_events([_espn(**before), _book(**before)]).events
    ] == [1]
    live = _espn(status="live", score=(40, 20)), _book(status="live", score=(38, 20))
    assert [e.id for e in fold_twin_events(live).events] == [1]
