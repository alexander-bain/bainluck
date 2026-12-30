"""Within a competition, singles are seated before doubles — #11560.

`/sport/tennis/atp` gave each tournament's share to its earliest match, so an
Almaty or Lyon doubles match took the place of the singles semi-final.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.routes.league_futures import _yields_to_singles
from app.utils.rail_competition_share import equal_share_by_competition


@dataclass
class Row:
    home_team_name: str
    away_team_name: str
    competition: str | None
    status: str = "scheduled"


def _doubles(competition, status="scheduled"):
    return Row("Miedler / Oberleitner", "Balaji / King", competition, status)


def _singles(competition):
    return Row("Daniil Medvedev", "Alexander Bublik", competition)


def _share(rows, limit):
    return equal_share_by_competition(
        rows,
        limit=limit,
        competition_of=lambda r: r.competition,
        yields=_yields_to_singles,
    )


def test_each_tournament_seats_its_singles_semi_over_its_earlier_doubles():
    almaty_d, lyon_d = _doubles("ATP Almaty"), _doubles("ATP Lyon")
    almaty_s, lyon_s = _singles("ATP Almaty"), _singles("ATP Lyon")

    assert _share([almaty_d, lyon_d, almaty_s, lyon_s], 2) == [almaty_s, lyon_s]


def test_one_competition_alone_still_seats_the_singles():
    doubles, singles = _doubles("ATP Almaty"), _singles("ATP Almaty")

    assert _share([doubles, singles], 1) == [singles]


def test_doubles_backfill_free_slots_in_the_rails_order():
    doubles, singles = _doubles("ATP Almaty"), _singles("ATP Almaty")
    other = _singles("ATP Lyon")

    assert _share([doubles, other, singles], 3) == [doubles, other, singles]


def test_a_live_doubles_match_keeps_its_place():
    live, singles = _doubles("ATP Almaty", "live"), _singles("ATP Almaty")

    assert _share([live, singles], 1) == [live]


def test_an_unnamed_doubles_row_is_left_where_it_was():
    unnamed, singles = _doubles(None), _singles("ATP Almaty")

    assert _share([unnamed, singles], 1) == [unnamed]
