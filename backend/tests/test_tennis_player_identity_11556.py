from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models import Event, Sport, Team
from app.routes import events, teams
from app.routes.events import _team_for_event
from app.services.database import Base
from app.services.espn_tennis import scoreboard_competitions
from app.utils import tennis_player_identity
from app.utils.espn_tennis_anchor import anchor_receipt, same_kind_competitions
from app.utils.event_team_linking import (
    build_sport_team_index,
    link_event_sides_from_index,
)
from app.utils.player_names import names_agree, names_identify
from app.utils.tennis_player_identity import (
    anchored_tennis_players,
    bind_tennis_match_players,
    event_sport_keys,
    tour_of_sport,
    tour_player_rows,
)
from tests import test_espn_tennis_anchor as anchor_harness
from tests import test_search_club_short_forms_9834 as search_harness


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kwargs):
    return "JSON"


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

    assert anchored_tennis_players(
        ["Fils", "Michelsen"], match, "tennis_atp_brussels"
    ) == (
        "atp",
        ((101, "Arthur Fils"), (102, "Alex Michelsen")),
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
    match = _competition(
        draw, [_athlete(101, "Arthur Fils"), _athlete(competing_id, other_name)]
    )

    assert (
        anchored_tennis_players(["Fils", "Michelsen"], match, "tennis_atp_brussels")
        is None
    )


def test_a_bound_player_beats_the_namesake_tournament_row():
    tour_player = SimpleNamespace(id=51, slug="atp-player-101")
    namesake = SimpleNamespace(id=7110, slug="arthur-fils")

    class Lookup(dict):
        by_id = {51: tour_player}

    lookup = Lookup({"Arthur Fils": namesake})
    assert (
        _team_for_event(lookup, "Arthur Fils", "tennis_atp_miami", team_id=51)
        is tour_player
    )


def test_a_name_match_alone_does_not_link_to_the_tour_player():
    player = events.TeamSnapshot(
        id=51,
        sport_key="tennis_atp",
        name="Arthur Fils",
        slug="atp-player-101",
    )
    lookup = events.TeamNameLookup({"Arthur Fils": player})

    assert _team_for_event(lookup, "Arthur Fils", "tennis_atp") is None


@pytest.mark.asyncio
async def test_tournament_pages_load_unbranded_player_by_event_id(monkeypatch):
    namesake = SimpleNamespace(id=7110, slug="arthur-fils")
    media = events.TeamNameLookup({"Fils": namesake}, by_id={namesake.id: namesake})
    monkeypatch.setattr(events, "_build_team_lookup", AsyncMock(return_value=media))
    player = Team(
        id=51, sport_id=7, espn_id="101", name="Arthur Fils", slug="atp-player-101"
    )
    wrong_identity = Team(
        id=52,
        sport_id=7,
        espn_id="102",
        name="Other player",
        slug="atp-player-103",
    )
    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(
        all=lambda: [(player, "tennis_atp"), (wrong_identity, "tennis_atp")]
    )
    matches = [
        SimpleNamespace(
            sport=SimpleNamespace(key=sport),
            home_team_name="Fils",
            away_team_name="Michelsen",
            home_team_id=51,
            away_team_id=52,
        )
        for sport in ("tennis_atp_brussels", "tennis_atp_indian_wells")
    ]

    lookup = await events._build_event_team_lookup(db, matches)

    db.execute.assert_awaited_once()
    bound_query = db.execute.await_args.args[0]
    assert [51, 52] in bound_query.compile().params.values()
    for match in matches:
        bound = _team_for_event(lookup, "Fils", match.sport.key, team_id=51)
        assert bound.slug == "atp-player-101"
        assert bound.primary_color is None and bound.logo_url_small is None
    assert 52 not in lookup.by_id
    assert media.by_id == {namesake.id: namesake}


@pytest.mark.asyncio
async def test_unbound_tennis_match_uses_name_lookup_without_an_athlete_query(
    monkeypatch,
):
    media = events.TeamNameLookup()
    monkeypatch.setattr(events, "_build_team_lookup", AsyncMock(return_value=media))
    db = AsyncMock()
    match = SimpleNamespace(
        sport=SimpleNamespace(key="tennis_atp_brussels"),
        home_team_name="Fils",
        away_team_name="Michelsen",
        home_team_id=None,
        away_team_id=None,
    )

    assert await events._build_event_team_lookup(db, [match]) is media
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_player_row_is_written_when_the_match_anchor_changed():
    session = AsyncMock()
    session.scalar.return_value = None

    assert not await bind_tennis_match_players(
        session, 11, "9021", ("atp", ((101, "Arthur Fils"), (102, "Alex Michelsen")))
    )
    session.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_two_tournaments_share_one_player_record_even_when_retried():
    engine = create_engine("sqlite:///:memory:")
    try:
        Base.metadata.create_all(
            engine, tables=[Sport.__table__, Team.__table__, Event.__table__]
        )
        with Session(engine) as db:
            db.add_all(
                [
                    Sport(id=1, key="tennis_atp", name="ATP"),
                    Sport(id=2, key="tennis_atp_brussels", name="Brussels"),
                    Sport(id=3, key="tennis_atp_indian_wells", name="Indian Wells"),
                    Event(
                        id=21,
                        sport_id=2,
                        espn_id="9021",
                        home_team_name="Fils",
                        away_team_name="Michelsen",
                        commence_time=datetime(2020, 1, 1, tzinfo=timezone.utc),
                    ),
                    Event(
                        id=31,
                        sport_id=3,
                        espn_id="9031",
                        home_team_name="De Minaur",
                        away_team_name="Fils",
                        commence_time=datetime(2020, 1, 2, tzinfo=timezone.utc),
                    ),
                ]
            )
            db.commit()

            session = SimpleNamespace(
                scalar=AsyncMock(side_effect=db.scalar),
                execute=AsyncMock(side_effect=db.execute),
            )
            brussels = ("atp", ((101, "Arthur Fils"), (102, "Alex Michelsen")))
            indian_wells = ("atp", ((103, "Alex de Minaur"), (101, "Arthur Fils")))
            assert await bind_tennis_match_players(session, 21, "9021", brussels)
            assert await bind_tennis_match_players(session, 31, "9031", indian_wells)
            assert await bind_tennis_match_players(session, 21, "9021", brussels)
            db.commit()

            (fils_id,) = db.scalars(select(Team.id).where(Team.espn_id == "101")).all()
            links = db.execute(
                select(Event.home_team_id, Event.away_team_id).order_by(Event.id)
            ).all()
            assert links[0].home_team_id == links[1].away_team_id == fils_id
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_a_side_already_tied_to_someone_else_is_left_alone():
    engine = create_engine("sqlite:///:memory:")
    try:
        Base.metadata.create_all(
            engine, tables=[Sport.__table__, Team.__table__, Event.__table__]
        )
        with Session(engine) as db:
            db.add_all(
                [
                    Sport(id=1, key="tennis_atp", name="ATP"),
                    Event(
                        id=21,
                        sport_id=1,
                        espn_id="9021",
                        home_team_id=77,
                        home_team_name="Fils",
                        away_team_name="Michelsen",
                        commence_time=datetime(2020, 1, 1, tzinfo=timezone.utc),
                    ),
                ]
            )
            db.commit()
            session = SimpleNamespace(
                scalar=AsyncMock(side_effect=db.scalar),
                execute=AsyncMock(side_effect=db.execute),
            )

            assert not await bind_tennis_match_players(
                session,
                21,
                "9021",
                ("atp", ((101, "Arthur Fils"), (102, "Alex Michelsen"))),
            )
            assert db.execute(select(Event.home_team_id, Event.away_team_id)).one() == (
                77,
                None,
            )
    finally:
        engine.dispose()


# The discovery job makes a row for every player of a listed tournament, from the name
# alone, and ties the matches to it (#13144). Such a row is not a player.


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "slug, tied",
    [("arthur-fils-open", True), (None, True), ("atp-player-555", False)],
    ids=["a row made from the name", "the same without an address", "another player"],
)
async def test_only_a_row_made_from_the_name_gives_way_to_the_player(slug, tied):
    engine = create_engine("sqlite:///:memory:")
    try:
        Base.metadata.create_all(
            engine, tables=[Sport.__table__, Team.__table__, Event.__table__]
        )
        with Session(engine) as db:
            db.add_all(
                [
                    Sport(id=1, key="tennis_atp", name="ATP"),
                    Sport(id=2, key="tennis_atp_brussels", name="Brussels"),
                    Team(id=77, sport_id=2, name="Arthur Fils", slug=slug),
                    Team(id=78, sport_id=2, name="Alex Michelsen"),
                    Event(
                        id=21,
                        sport_id=2,
                        espn_id="9021",
                        home_team_id=77,
                        home_team_name="Arthur Fils",
                        away_team_id=78,
                        away_team_name="Alex Michelsen",
                        commence_time=datetime(2020, 1, 1, tzinfo=timezone.utc),
                    ),
                ]
            )
            db.commit()
            session = SimpleNamespace(
                scalar=AsyncMock(side_effect=db.scalar),
                execute=AsyncMock(side_effect=db.execute),
            )
            match = db.get(Event, 21)
            held = await tour_player_rows(session, [match])
            assert held == (set() if tied else {77})

            assert tied is await bind_tennis_match_players(
                session,
                21,
                "9021",
                ("atp", ((101, "Arthur Fils"), (102, "Alex Michelsen"))),
            )
            db.commit()
            sides = db.execute(select(Event.home_team_id, Event.away_team_id)).one()
            if not tied:
                assert sides == (77, 78)
                return
            slugs = [db.get(Team, side).slug for side in sides]
            assert slugs == ["atp-player-101", "atp-player-102"]
            db.refresh(match)
            assert await tour_player_rows(session, [match]) == set(sides)
    finally:
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("players, asked", [(set(), 1), ({1, 2}, 0)])
async def test_the_pass_skips_a_match_only_when_both_sides_are_players(
    monkeypatch, players, asked
):
    """Both sides are filled. Whether they hold players decides, not that they are filled."""
    from app.tasks.espn_sync import _sync_tennis_from_espn

    board = {
        "events": [
            {
                "name": "US Open",
                "groupings": [
                    {
                        "grouping": {"slug": "mens-singles"},
                        "competitions": [
                            {
                                "id": "9021",
                                "date": "2026-09-06T15:00Z",
                                "status": {"type": {"state": "pre"}},
                                "competitors": [
                                    _athlete(101, "Arthur Fils"),
                                    _athlete(102, "Alex Michelsen"),
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
    }
    match = anchor_harness._Event(
        21,
        "Arthur Fils",
        "Alex Michelsen",
        "scheduled",
        anchor_harness._at("2026-09-06T15:00Z"),
    )
    match.espn_id, match.home_team_id, match.away_team_id = "9021", 1, 2
    anchor_harness._install(
        monkeypatch,
        payloads=[board],
        errors=[],
        sport_keys=["tennis_atp_us_open"],
        events=[match],
    )
    monkeypatch.setattr(
        tennis_player_identity, "tour_player_rows", AsyncMock(return_value=players)
    )
    monkeypatch.setattr(
        tennis_player_identity,
        "event_sport_keys",
        AsyncMock(return_value={21: "tennis_atp_us_open"}),
    )
    bind = AsyncMock(return_value=True)
    monkeypatch.setattr(tennis_player_identity, "bind_tennis_match_players", bind)

    stats = await _sync_tennis_from_espn()

    assert stats["already_anchored"] == 1, stats
    assert bind.await_count == asked


def test_no_step_ties_a_match_to_a_player_by_the_name_alone():
    """Two men can share a name, and this match is not on ESPN's board."""
    player = SimpleNamespace(
        id=51, sport_id=1, name="Arthur Fils", slug="atp-player-101"
    )
    old_row = SimpleNamespace(id=60, sport_id=1, name="Quill", slug="quill")
    match = SimpleNamespace(
        id=21,
        sport_id=1,
        home_team_id=None,
        home_team_name="Arthur Fils",
        away_team_id=None,
        away_team_name="Quill",
    )

    link_event_sides_from_index(
        match, build_sport_team_index(1, [player, old_row]), source="test"
    )

    assert (match.home_team_id, match.away_team_id) == (None, 60)


# A player's row sits in the table that holds the clubs. No list of clubs may show it.


def _found(row_id, name, slug, sport_key):
    return SimpleNamespace(
        id=row_id,
        name=name,
        slug=slug,
        sport_key=sport_key,
        sport_id=1,
        team_rank=1.0,
        abbreviation=None,
        alternate_names=None,
        current_record=None,
        logo_url=None,
        logo_url_small=None,
        standings_updated_at=None,
    )


@pytest.fixture
def a_player_and_a_club_share_a_word(monkeypatch):
    """The real search routes, over a database whose team reads return both rows."""
    rows = [
        _found(51, "Marlow Finch", "atp-player-101", "tennis_atp"),
        _found(60, "Finch Town", "finch-town", "soccer_epl"),
    ]
    empty_db = search_harness._recording_db

    def database(seen):
        db = empty_db(seen)
        read = db.execute.side_effect

        async def execute(statement, *args, **kwargs):
            result = await read(statement, *args, **kwargs)
            sql = str(statement).lower()
            if "from teams" in sql and "teams.slug" in sql:
                result.all.return_value = list(rows)
            return result

        db.execute = AsyncMock(side_effect=execute)
        return db

    monkeypatch.setattr(search_harness, "_recording_db", database)


@pytest.mark.asyncio
async def test_search_never_lists_a_player_as_a_club(a_player_and_a_club_share_a_word):
    payload = await search_harness._search("finch", [])

    assert [team["name"] for team in payload["teams"]] == ["Finch Town"]


@pytest.mark.asyncio
async def test_suggestions_never_list_a_player_as_a_club(
    a_player_and_a_club_share_a_word,
):
    payload = await search_harness._typeahead("finch", [])

    assert [row["text"] for row in payload["suggestions"]] == ["Finch Town"]


@pytest.mark.asyncio
async def test_title_completions_leave_player_rows_in_the_database():
    asked = []

    async def execute(statement, *_args, **_kwargs):
        asked.append(statement)
        return MagicMock(all=MagicMock(return_value=[]))

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=execute)
    db.begin_nested = AsyncMock(side_effect=lambda: AsyncMock())
    await events.get_search_completions(q="finch", limit=8, db=db)

    (teams,) = [q for q in asked if "from teams" in str(q).lower()]
    sql = str(
        teams.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "coalesce(teams.slug, '') !~ '^(?:atp|wta)-player-[1-9][0-9]*$'" in sql, sql


@pytest.mark.parametrize(
    "home_team_id,slug", [(51, "atp-player-101"), (None, None), (77, None)]
)
def test_a_card_carries_the_address_of_the_player_its_match_is_tied_to(
    home_team_id, slug
):
    player = events.TeamSnapshot(
        id=51,
        sport_key="tennis_atp",
        name="Marlow Finch",
        slug="atp-player-101",
        primary_color="#0A5C8F",
    )
    match = SimpleNamespace(home_team_id=home_team_id, away_team_id=None)

    assert events._event_side_team_data(match, "home", player)["slug"] == slug


def test_a_tied_player_with_no_picture_or_colour_is_still_served():
    player = events.TeamSnapshot(
        id=51, sport_key="tennis_atp", name="Marlow Finch", slug="atp-player-101"
    )
    tied = SimpleNamespace(home_team_id=51, away_team_id=None)

    assert (
        events._event_side_team_data(tied, "home", player)["slug"] == "atp-player-101"
    )
    assert events._event_side_team_data(tied, "away", player) is None


# Two players can share a name. The page of one never gathers the matches of the other.


def _page_row(row_id, slug, sport_key):
    return SimpleNamespace(
        id=row_id,
        name="Marlow Finch",
        slug=slug,
        sport=SimpleNamespace(key=sport_key),
    )


@pytest.mark.asyncio
async def test_a_players_page_is_never_widened_by_name():
    db = AsyncMock()
    player = _page_row(51, "atp-player-101", "tennis_atp")

    assert await teams._club_row_identity(db, player, [1, 2]) == (
        {51},
        {"Marlow Finch"},
    )
    db.execute.assert_not_awaited()


@pytest.mark.parametrize(
    "sport_key,leaves_players_out",
    [("tennis_atp_saltmarsh_open", True), ("soccer_epl", False)],
)
@pytest.mark.asyncio
async def test_an_old_page_of_the_same_name_leaves_tour_players_out(
    sport_key, leaves_players_out
):
    db = AsyncMock()
    db.execute.return_value = MagicMock(
        all=MagicMock(return_value=[(60, "Marlow Finch"), (61, "Someone Else")])
    )
    old = _page_row(59, "marlow-finch", sport_key)

    ids, _ = await teams._club_row_identity(db, old, [1, 2])

    assert ids == {59, 60}
    asked = str(db.execute.await_args.args[0].compile(dialect=postgresql.dialect()))
    assert ("!~" in asked) is leaves_players_out


# --- who someone is asks more than what the score is (from the review of this change) -------------------
#
# Every name below is invented. Two ways a match could be tied to the wrong athlete, each in
# both side orders: the score read is kept, the player link is withheld.

VALE, MARSH, REED = "Tobin Vale", "Alex Marsh", "Alex Reed"


def _board(*draws):
    """One tournament's matches: (draw, match id, (athlete id, name), (athlete id, name))."""
    groupings = {}
    for draw, match_id, one, two in draws:
        groupings.setdefault(draw, []).append(
            {
                "id": match_id,
                "date": "2026-09-06T15:00Z",
                "status": {"type": {"state": "pre"}},
                "competitors": [_athlete(*one), _athlete(*two)],
            }
        )
    return {
        "events": [
            {
                "name": "Saltmarsh Open",
                "groupings": [
                    {"grouping": {"slug": draw}, "competitions": matches}
                    for draw, matches in groupings.items()
                ],
            }
        ]
    }


def _matches(board):
    return scoreboard_competitions([board], slugs=["mens-singles", "womens-singles"])


def _read(ours, board, sport_key):
    """What the pass does for one row: the match it anchors to, and the players it would tie."""
    receipt = anchor_receipt(ours, same_kind_competitions(ours, _matches(board)))
    by_id = {match["espn_competition_id"]: match for match in _matches(board)}
    match = by_id.get(receipt["espn_competition_id"])
    players = match and anchored_tennis_players(ours, match, sport_key, _matches(board))
    return receipt["method"], players


@pytest.mark.parametrize("ours", [[VALE, MARSH], [MARSH, VALE]], ids=["home", "away"])
def test_a_changed_opponent_keeps_the_score_and_gets_no_player(ours):
    """Marsh withdrew and Reed took his place. Only the first name is the same."""
    board = _board(("mens-singles", "9021", (101, VALE), (199, REED)))

    method, players = _read(ours, board, "tennis_atp_saltmarsh_open")

    assert method == "pairing-anchored", "the score is still read from this match"
    assert players is None, "Marsh's name must not open Reed's page"


@pytest.mark.parametrize("ours", [[VALE, MARSH], [MARSH, VALE]], ids=["home", "away"])
def test_the_same_opponent_is_still_tied(ours):
    board = _board(("mens-singles", "9021", (101, VALE), (102, MARSH)))

    method, players = _read(ours, board, "tennis_atp_saltmarsh_open")

    assert method == "exact-pair-key"
    assert players == (
        "atp",
        tuple((101, VALE) if n == VALE else (102, MARSH) for n in ours),
    )


@pytest.mark.parametrize(
    "ours", [["Vale", "Marsh"], ["Marsh", "Vale"]], ids=["home", "away"]
)
def test_a_mens_row_is_never_tied_to_the_womens_draw(ours):
    """Two surnames, and at the same tournament two women who have them."""
    women = ("womens-singles", "9500", (301, "Ines Vale"), (302, "Cora Marsh"))
    other_men = ("mens-singles", "9022", (111, "Otto Brandt"), (112, "Piet Lund"))
    board = _board(other_men, women)

    method, players = _read(ours, board, "tennis_atp_saltmarsh_open")
    assert method == "names-agree", "the anchor is not changed here"
    assert players is None, "a men's match does not open two women's pages"

    # The same board for a women's row ties them, and so does the men's own match.
    _method, players = _read(ours, board, "tennis_wta_saltmarsh_open")
    assert players == (
        "wta",
        tuple((301, "Ines Vale") if n == "Vale" else (302, "Cora Marsh") for n in ours),
    )
    men = _board(other_men, ("mens-singles", "9021", (101, VALE), (102, MARSH)))
    _method, players = _read(ours, men, "tennis_atp_saltmarsh_open")
    assert players == (
        "atp",
        tuple((101, VALE) if n == "Vale" else (102, MARSH) for n in ours),
    )


@pytest.mark.parametrize(
    "sport_key, tour",
    [
        ("tennis_atp", "atp"),
        ("tennis_wta", "wta"),
        ("tennis_atp_saltmarsh_open", "atp"),
        ("tennis_wta_saltmarsh_open", "wta"),
        ("tennis_other", None),
        ("tennis_atpx", None),
        ("tennis", None),
        ("", None),
        (None, None),
    ],
)
def test_only_a_sport_that_names_its_tour_can_tie_a_player(sport_key, tour):
    assert tour_of_sport(sport_key) == tour
    match = _matches(_board(("mens-singles", "9021", (101, VALE), (102, MARSH))))[0]
    tied = anchored_tennis_players([VALE, MARSH], match, sport_key)
    assert (tied is not None) is (tour == "atp")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ours, board, tied",
    [
        ([VALE, MARSH], _board(("mens-singles", "9021", (101, VALE), (102, MARSH))), 1),
        ([VALE, MARSH], _board(("mens-singles", "9021", (101, VALE), (199, REED))), 0),
        ([MARSH, VALE], _board(("mens-singles", "9021", (101, VALE), (199, REED))), 0),
        (
            ["Vale", "Marsh"],
            _board(("womens-singles", "9021", (301, "Ines Vale"), (302, "Cora Marsh"))),
            0,
        ),
        (
            ["Marsh", "Vale"],
            _board(("womens-singles", "9021", (301, "Ines Vale"), (302, "Cora Marsh"))),
            0,
        ),
    ],
    ids=[
        "same two",
        "new opponent",
        "new opponent, sides swapped",
        "other tour",
        "other tour, swapped",
    ],
)
async def test_the_whole_pass_anchors_the_match_and_ties_only_the_right_players(
    monkeypatch, ours, board, tied
):
    """The real pass on a made-up board. The match keeps its ESPN id either way."""
    from app.tasks.espn_sync import _sync_tennis_from_espn

    match = anchor_harness._Event(
        21, ours[0], ours[1], "scheduled", anchor_harness._at("2026-09-06T15:00Z")
    )
    match.home_team_id = match.away_team_id = None
    anchor_harness._install(
        monkeypatch,
        payloads=[board],
        errors=[],
        sport_keys=["tennis_atp_saltmarsh_open"],
        events=[match],
    )
    monkeypatch.setattr(
        tennis_player_identity,
        "event_sport_keys",
        AsyncMock(return_value={21: "tennis_atp_saltmarsh_open"}),
    )
    bind = AsyncMock(return_value=True)
    monkeypatch.setattr(tennis_player_identity, "bind_tennis_match_players", bind)

    stats = await _sync_tennis_from_espn()

    assert stats["anchored"] == 1 and match.espn_id == "9021", stats
    assert bind.await_count == tied
    assert stats.get("player_links_written", 0) == tied


def _tennis_db(db, *, event_sport):
    db.add_all(
        [
            Sport(id=1, key="tennis_atp", name="ATP"),
            Sport(id=2, key="tennis_wta", name="WTA"),
            Sport(id=3, key="tennis_atp_saltmarsh_open", name="Saltmarsh Open"),
            Sport(id=4, key="tennis_wta_saltmarsh_open", name="Saltmarsh Open (W)"),
            Sport(id=5, key="tennis_other", name="Tennis"),
            Event(
                id=21,
                sport_id=event_sport,
                espn_id="9500",
                home_team_name="Vale",
                away_team_name="Marsh",
                commence_time=datetime(2020, 1, 1, tzinfo=timezone.utc),
            ),
        ]
    )
    db.commit()
    return SimpleNamespace(
        scalar=AsyncMock(side_effect=db.scalar),
        execute=AsyncMock(side_effect=db.execute),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "event_sport, tied", [(1, False), (3, False), (5, False), (2, True), (4, True)]
)
async def test_the_database_step_refuses_players_of_another_tour(event_sport, tied):
    """Asked again where the rows are written, so no caller can hand in the wrong two.

    Refused, nothing is left behind: no player row, no side tied, so neither woman's
    page lists this match and the match's names open nobody's page.
    """
    women = ("wta", ((301, "Ines Vale"), (302, "Cora Marsh")))
    engine = create_engine("sqlite:///:memory:")
    try:
        Base.metadata.create_all(
            engine, tables=[Sport.__table__, Team.__table__, Event.__table__]
        )
        with Session(engine) as db:
            session = _tennis_db(db, event_sport=event_sport)
            assert await event_sport_keys(session, [SimpleNamespace(id=21)]) == {
                21: db.get(Sport, event_sport).key
            }

            assert await bind_tennis_match_players(session, 21, "9500", women) is tied
            db.commit()

            match = db.get(Event, 21)
            players = db.scalars(select(Team)).all()
            listed = db.scalars(
                select(Event.id).where(
                    (Event.home_team_id.in_([p.id for p in players]))
                    | (Event.away_team_id.in_([p.id for p in players]))
                )
            ).all()
            if tied:
                assert {p.slug for p in players} == {"wta-player-301", "wta-player-302"}
                assert listed == [21]
                return
            assert players == [] and listed == []
            assert (match.home_team_id, match.away_team_id) == (None, None)
            card = events.TeamSnapshot(
                id=51, sport_key="tennis_wta", name="Ines Vale", slug="wta-player-301"
            )
            drawn = events._event_side_team_data(match, "home", card)
            assert (drawn or {}).get("slug") is None
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_asking_for_no_matches_sport_sends_no_statement():
    session = AsyncMock()
    assert await event_sport_keys(session, []) == {}
    session.execute.assert_not_awaited()


# --- a changed surname is not an abbreviation (second review) ---------------------------------


@pytest.mark.parametrize(
    "ours, theirs",
    [
        ("Marsh", "Tess Marshall"),
        ("Alex Marsh", "Alex Marshall"),
        ("Marshall", "Alex Marsh"),
        (
            "Alex Marsh",
            "Alexander Marsh",
        ),  # a shortened given name: the cost of the rule
        ("Li", "Xin Lin"),
        ("Xin Li", "Xin Lin"),
        ("A. Marsh", "Bo Marsh"),
        ("M. Marsh", "Alex Marsh"),  # the initial is not the surname's own
        ("V. Vale", "Tobin Vale"),
        ("M Marsh", "Marsh Alex"),
        ("Tobin Vale", "Emil Vale"),
        ("T. V.", "Tobin Vale"),  # initials alone name nobody
        ("", "Tobin Vale"),
        (None, "Tobin Vale"),
    ],
)
def test_these_two_names_do_not_identify_one_person(ours, theirs):
    assert not names_identify(ours, theirs) and not names_identify(theirs, ours)


@pytest.mark.parametrize(
    "ours, theirs",
    [
        ("Marsh", "Alex Marsh"),
        ("Alex Marsh", "Alex Marsh"),
        ("T. Vale", "Tobin Vale"),
        ("J.J. Marsh", "JJ Marsh"),
        ("T. E. Vale", "Tobin Emil Vale"),
        ("T. E. Vale", "Tobin Vale"),  # a middle initial the other side drops
        ("M. Marsh", "Mika Marsh"),
        ("M. Marsh", "Marsh"),  # the side with less says nothing against the initial
        ("Tobin Vale", "Tobin Emil Vale"),
        ("Vale Tobin", "Tobin Vale"),
        ("Wu", "Ru Xi Wu"),
        ("Tobin Valé", "Tobin Vale"),
        ("De Ruyter", "Sam de Ruyter"),
    ],
)
def test_these_two_names_identify_one_person(ours, theirs):
    assert names_identify(ours, theirs) and names_identify(theirs, ours)
    assert names_agree(ours, theirs), "and the looser rule the score uses agrees too"


def test_the_score_rule_is_as_loose_as_it_was():
    """Nothing about the anchor changes: there, a part may still stand for a longer one."""
    assert names_agree("Marsh", "Tess Marshall") and names_agree("Tobi", "Tobin Vale")


@pytest.mark.parametrize(
    "ours, sport, draw",
    [
        (["Vale", "Marsh"], "tennis_atp_saltmarsh_open", "mens-singles"),
        (["Marsh", "Vale"], "tennis_atp_saltmarsh_open", "mens-singles"),
        (["Vale", "Marsh"], "tennis_wta_saltmarsh_open", "womens-singles"),
        (["Tobin Vale", "Alex Marsh"], "tennis_atp_saltmarsh_open", "mens-singles"),
        (["Alex Marsh", "Tobin Vale"], "tennis_atp", "mens-singles"),
    ],
    ids=[
        "surnames",
        "sides swapped",
        "other tour",
        "same given name",
        "swapped, tour bucket",
    ],
)
def test_marsh_does_not_open_marshalls_page(ours, sport, draw):
    """The only singles match that day: Vale against Marshall, who is not Marsh."""
    board = _board((draw, "9021", (101, VALE), (198, "Alex Marshall")))

    method, players = _read(ours, board, sport)

    assert method == "names-agree", "the score is still read from this match"
    assert players is None

    # Both scorecard orders, and the real Marsh on the same line is still tied.
    flipped = _board((draw, "9021", (198, "Alex Marshall"), (101, VALE)))
    assert _read(ours, flipped, sport)[1] is None
    real = _board((draw, "9021", (101, VALE), (102, MARSH)))
    assert _read(ours, real, sport)[1] is not None


@pytest.mark.parametrize(
    "ours, tied",
    [
        (["Vale", "Marsh"], False),  # which Vale?
        (["Marsh", "Vale"], False),
        (["Tobin Vale", "Marsh"], True),
        (["T. Vale", "Marsh"], True),
    ],
)
def test_a_surname_two_players_in_the_draw_share_names_neither(ours, tied):
    """Brothers, both still playing. A full name or an initial says which."""
    board = _board(
        ("mens-singles", "9021", (101, VALE), (102, MARSH)),
        ("mens-singles", "9022", (150, "Emil Vale"), (111, "Otto Brandt")),
    )

    method, players = _read(ours, board, "tennis_atp_saltmarsh_open")

    assert method is not None, "the match is still anchored"
    assert (players is not None) is tied


@pytest.mark.parametrize(
    "ours, tied",
    [
        (["T. Vale", "M. Marsh"], False),  # M is not Alex
        (["M. Marsh", "T. Vale"], False),
        (["T. Vale", "A. Marsh"], True),
        (["A. Marsh", "T. Vale"], True),
        (["V. Vale", "A. Marsh"], False),
    ],
)
def test_an_initial_answers_to_the_given_name_not_to_the_surname_again(ours, tied):
    board = _board(("mens-singles", "9021", (101, VALE), (102, MARSH)))

    method, players = _read(ours, board, "tennis_atp_saltmarsh_open")

    assert method is not None, "the match is still anchored"
    assert (players is not None) is tied


def test_a_namesake_in_the_other_draw_or_another_tournament_does_not_count():
    here = _board(
        ("mens-singles", "9021", (101, VALE), (102, MARSH)),
        ("womens-singles", "9500", (301, "Ines Vale"), (302, "Cora Brandt")),
    )
    assert _read(["Vale", "Marsh"], here, "tennis_atp_saltmarsh_open")[1] is not None

    match = _matches(_board(("mens-singles", "9021", (101, VALE), (102, MARSH))))[0]
    elsewhere = dict(
        _matches(
            _board(("mens-singles", "9022", (150, "Emil Vale"), (111, "Otto Brandt")))
        )[0],
        event_name="Another Open",
    )
    tied = anchored_tennis_players(
        ["Vale", "Marsh"], match, "tennis_atp_saltmarsh_open", [match, elsewhere]
    )
    assert tied == ("atp", ((101, VALE), (102, MARSH)))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "board, tied",
    [
        (_board(("mens-singles", "9021", (101, VALE), (198, "Alex Marshall"))), 0),
        (
            _board(
                ("mens-singles", "9021", (101, VALE), (102, MARSH)),
                ("mens-singles", "9022", (150, "Emil Vale"), (111, "Otto Brandt")),
            ),
            0,
        ),
        (_board(("mens-singles", "9021", (101, VALE), (102, MARSH))), 1),
    ],
    ids=["a different surname", "two of the surname", "the same two"],
)
async def test_the_whole_pass_hands_the_days_board_to_the_identity_check(
    monkeypatch, board, tied
):
    from app.tasks.espn_sync import _sync_tennis_from_espn

    match = anchor_harness._Event(
        21, "Vale", "Marsh", "scheduled", anchor_harness._at("2026-09-06T15:00Z")
    )
    match.home_team_id = match.away_team_id = None
    anchor_harness._install(
        monkeypatch,
        payloads=[board],
        errors=[],
        sport_keys=["tennis_atp_saltmarsh_open"],
        events=[match],
    )
    monkeypatch.setattr(
        tennis_player_identity,
        "event_sport_keys",
        AsyncMock(return_value={21: "tennis_atp_saltmarsh_open"}),
    )
    bind = AsyncMock(return_value=True)
    monkeypatch.setattr(tennis_player_identity, "bind_tennis_match_players", bind)

    stats = await _sync_tennis_from_espn()

    assert stats["anchored"] == 1 and match.espn_id == "9021", stats
    assert (
        bind.await_count == tied
    ), "no player row, so no player's page lists this match"
