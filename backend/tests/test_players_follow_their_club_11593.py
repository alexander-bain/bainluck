"""#11593 — a player who has moved is listed on the new club's page, not the old one's.

WHAT A READER SAW. A basketball club's page listed a player in this season's Most
Improved Player race who had already left for another club. Both stored rosters were
right: the old club's no longer had the player, the new club's did. The page reads
``futures_outcomes.team_id``, which was written from a roster match on the day the
leg was first linked, and nothing asked again after the move.

WHAT CHANGED. The hourly drain's in-league pass already moves a stored link its own
league contradicts, by club NAME (#9952). A player's name is one that matcher cannot
read, so it now asks the stored rosters, and moves a link only when both clubs agree:
the stored club's roster is on file without the player, and one other club has them.

Every way that could move a link that is right, or settled, is asserted not to.
Clubs and people are invented, except where a board names a real conference.
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.models.models import Event, FuturesMarket, FuturesOutcome, Sport, Team
from app.utils.team_linking import league_rosters, players_club_now
from tests.test_team_link_drain_advances_7307 import _make_engine
from tests.test_team_link_fcs_league_9663 import _drain, _links

NBA, MLB = (1, "basketball_nba"), (2, "baseball_mlb")

GULLS, OWLS, HERONS, OWLS_AGAIN, FOXES, PIKES = 11, 12, 13, 14, 15, 16
DODGERS, ATHLETICS = 21, 22


def _squad(tag: str, *players) -> list:
    """Twelve made-up names, plus the ones a test is about. ESPN's stored shape."""
    fillers = [f"{tag} Player{chr(65 + i)}" for i in range(12)]
    return [{"name": n, "espn_id": "1"} for n in [*fillers, *players]]


OWLS_SQUAD = _squad("Owl", "Milo Farrow", "Luka Petrović", "Byron Vance", "Otis Pell")

# id, sport_id, name, roster
TEAMS = [
    (GULLS, 1, "Harbor City Gulls", _squad("Gull", "Dane Whitlock", "Otis Pell")),
    (OWLS, 1, "Pine Ridge Owls", OWLS_SQUAD),
    (HERONS, 1, "Lake Town Herons", _squad("Heron", "Byron Vance")),
    # A second row for one club carries the same roster: one answer, not two.
    (OWLS_AGAIN, 1, "Pine Ridge Owls BC", OWLS_SQUAD),
    (FOXES, 1, "Mill Creek Foxes", None),
    (PIKES, 1, "Stone Bay Pikes", [{"name": "Rex Alder"}, {"name": "Sam Birch"}]),
    (DODGERS, 2, "Los Angeles Dodgers", _squad("Dodger")),
    (ATHLETICS, 2, "Athletics", _squad("Athletic", "Theo Marsh")),
]

SEASON_RACE, LAST_SEASON, ONE_GAME, NATIONAL_LEAGUE, BOTH_LEAGUES = range(1001, 1006)


def _run(*legs, runs=1):
    """Store ``legs`` as ``(market, outcome name, team_id)``, drain, return the links."""
    with Session(_make_engine()) as session:
        session.add_all(
            [Sport(id=i, key=k, name=k, active=True) for i, k in (NBA, MLB)]
        )
        for tid, sport_id, name, roster in TEAMS:
            session.add(
                Team(id=tid, sport_id=sport_id, name=name, roster_players=roster)
            )
        session.add(_game())
        for mid, ticker, category, status, event_id in [
            (SEASON_RACE, "KXNBAMIMP-27", "basketball", "open", None),
            (LAST_SEASON, "KXNBAMIMP-26", "basketball", "resolved", None),
            (ONE_GAME, "KXNBAPTS-20JUL12PROHCG", "basketball", "open", 501),
            (NATIONAL_LEAGUE, "KXMLBNLMVP-26", "baseball", "open", None),
            (BOTH_LEAGUES, "KXMLBWSMVP-26", "baseball", "open", None),
        ]:
            session.add(
                FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=ticker,
                    name=ticker,
                    category="award",
                    llm_sport_category=category,
                    status=status,
                    market_tier=3,
                    event_id=event_id,
                )
            )
        session.flush()
        for oid, (mid, name, team_id) in enumerate(legs, start=1):
            session.add(
                FuturesOutcome(
                    id=oid,
                    market_id=mid,
                    external_id=f"o{oid}",
                    name=name,
                    team_id=team_id,
                )
            )
        session.commit()
        for _ in range(runs):
            stats = _drain(session)
            assert stats["errors"] == []
            assert stats["units_rolled_back"] == []
        links = _links(session)
    return [links[i] for i in range(1, len(legs) + 1)], stats


def _game():
    from datetime import datetime, timezone

    return Event(
        id=501,
        sport_id=1,
        home_team_name="Harbor City Gulls",
        away_team_name="Pine Ridge Owls",
        home_team_id=GULLS,
        away_team_id=OWLS,
        commence_time=datetime(2020, 7, 12, 23, tzinfo=timezone.utc),
        status="scheduled",
    )


def test_a_player_who_moved_is_linked_to_the_new_club():
    links, stats = _run((SEASON_RACE, "Milo Farrow", GULLS))
    assert links == [OWLS]
    assert stats["outcomes_relinked_to_players_new_club"] == 1
    assert stats["outcomes_relinked_in_league"] == 1


def test_a_second_run_has_nothing_left_to_move():
    links, stats = _run((SEASON_RACE, "Milo Farrow", GULLS), runs=2)
    assert links == [OWLS]
    assert stats["outcomes_relinked_to_players_new_club"] == 0


def test_a_venues_spelling_without_the_accent_is_the_same_player():
    links, _ = _run(
        (SEASON_RACE, "Luka Petrovic", GULLS), (SEASON_RACE, "LUKA PETROVIĆ", GULLS)
    )
    assert links == [OWLS, OWLS]


@pytest.mark.parametrize(
    "name,stored",
    [
        ("Dane Whitlock", GULLS),  # still there
        ("Otis Pell", GULLS),  # still there, and a namesake plays for the Owls
        ("Rory Quill", GULLS),  # on no roster: a player without a club
        ("Byron Vance", GULLS),  # two clubs carry the name: no answer
        ("Milo Farrow", FOXES),  # the stored club has no roster on file
        ("Milo Farrow", PIKES),  # two names are not a roster that can say no
        ("Milo Farrow Over 20.5", GULLS),  # not a player's name
        ("Milo Farrows", GULLS),  # another name that only starts like it
        ("Farrow", GULLS),  # a surname alone names nobody
    ],
)
def test_a_link_the_rosters_do_not_contradict_stays(name, stored):
    links, stats = _run((SEASON_RACE, name, stored))
    assert links == [stored]
    assert stats["outcomes_relinked_to_players_new_club"] == 0


def test_a_settled_race_and_a_single_game_keep_the_club_of_the_day():
    """Last season's race was run at the old club. One game's props belong to its box."""
    links, stats = _run((LAST_SEASON, "Milo Farrow", GULLS))
    assert links == [GULLS]
    assert stats["outcomes_relinked_to_players_new_club"] == 0

    _, stats = _run((ONE_GAME, "Milo Farrow", GULLS))
    assert stats["outcomes_relinked_to_players_new_club"] == 0


def test_a_board_for_one_league_half_is_left_to_the_conference_pass():
    """The new club is an American League club and the board is the National League's.
    The conference pass would take the link straight back off it."""
    links, stats = _run(
        (NATIONAL_LEAGUE, "Theo Marsh", DODGERS), (BOTH_LEAGUES, "Theo Marsh", DODGERS)
    )
    assert links == [DODGERS, ATHLETICS]
    assert stats["outcomes_relinked_to_players_new_club"] == 1


def test_club_names_are_still_read_by_name_and_never_by_roster():
    rosters = league_rosters(
        [{"id": tid, "roster_players": r} for tid, s, _n, r in TEAMS if s == 1]
    )
    assert set(rosters) == {GULLS, OWLS, HERONS, OWLS_AGAIN, PIKES}
    for name in ("Pine Ridge Owls", "Yes", "", None):
        assert players_club_now(name, GULLS, rosters) is None


def test_a_stale_second_row_of_the_same_club_is_not_a_move():
    """Two rows, one club, one of them read before the signing. Nobody moved."""
    rosters = league_rosters(
        [
            {"id": OWLS, "roster_players": _squad("Owl", "Otis Pell")},
            {"id": OWLS_AGAIN, "roster_players": _squad("Owl", "Milo Farrow")},
        ]
    )
    assert players_club_now("Milo Farrow", OWLS, rosters) is None


def test_odd_roster_entries_are_skipped():
    rosters = league_rosters(
        [
            {"id": 1, "roster_players": [{"name": None}, {}, 7, "Ana Reyes", "Pelé"]},
            {"id": 2, "roster_players": {"name": "Ana Reyes"}},
            {"id": 3},
        ]
    )
    assert rosters == {1: {"ana reyes"}}
