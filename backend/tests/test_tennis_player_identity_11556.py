from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models import Event, Sport, Team
from app.routes import events
from app.routes.events import _team_for_event
from app.services.database import Base
from app.services.espn_tennis import scoreboard_competitions
from app.utils.tennis_player_identity import (
    anchored_tennis_players,
    bind_tennis_match_players,
)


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
