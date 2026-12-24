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
from app.utils.event_team_linking import (
    build_sport_team_index,
    link_event_sides_from_index,
)
from app.utils.tennis_player_identity import (
    anchored_tennis_players,
    bind_tennis_match_players,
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

    assert anchored_tennis_players(["Fils", "Michelsen"], match) == (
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

    assert anchored_tennis_players(["Fils", "Michelsen"], match) is None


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
