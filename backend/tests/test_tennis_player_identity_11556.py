from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.routes.events import _team_for_event
from app.services.espn_tennis import scoreboard_competitions
from app.utils.tennis_player_identity import anchored_tennis_players, bind_tennis_match_players


def _competition(draw, competitors):
    grouping = {
        "grouping": {"slug": draw},
        "competitions": [{"id": "9021", "competitors": competitors}],
    }
    return scoreboard_competitions(
        [{"events": [{"name": "Brussels", "groupings": [grouping]}]}],
        slugs=[draw],
    )[0]


def _athlete(athlete_id, name):
    return {"id": str(athlete_id), "type": "athlete", "athlete": {"displayName": name}}


def test_the_anchored_singles_match_keeps_espn_athlete_ids_in_our_side_order():
    match = _competition(
        "mens-singles",
        [_athlete(102, "Alex Michelsen"), _athlete(101, "Arthur Fils")],
    )

    assert anchored_tennis_players(["Fils", "Michelsen"], match) == (
        "atp", ((101, "Arthur Fils"), (102, "Alex Michelsen"))
    )


@pytest.mark.parametrize(
    "draw,competing_id,other_name",
    [
        ("mens-doubles", 102, "Alex Michelsen"),
        ("mens-singles", 101, "Alex Michelsen"),
        ("mens-singles", -7, "Alex Michelsen"),
        ("mens-singles", 102, "Alexander Fils"),
    ],
)
def test_a_pair_or_an_ambiguous_identity_does_not_become_a_player_link(
    draw, competing_id, other_name
):
    match = _competition(draw, [_athlete(101, "Arthur Fils"), _athlete(competing_id, other_name)])

    assert anchored_tennis_players(["Fils", "Michelsen"], match) is None


def test_a_bound_player_beats_the_namesake_tournament_row():
    tour_player = SimpleNamespace(id=51, slug="atp-player-101")
    namesake = SimpleNamespace(id=7110, slug="arthur-fils")
    class Lookup(dict):
        by_id = {51: tour_player}

    lookup = Lookup({"Arthur Fils": namesake})
    assert _team_for_event(lookup, "Arthur Fils", "tennis_atp_miami", team_id=51) is tour_player


@pytest.mark.asyncio
async def test_no_player_row_is_written_when_the_match_anchor_changed():
    session = AsyncMock()
    session.scalar.return_value = None

    assert not await bind_tennis_match_players(
        session, 11, "9021", ("atp", ((101, "Arthur Fils"), (102, "Alex Michelsen")))
    )
    session.execute.assert_not_awaited()
