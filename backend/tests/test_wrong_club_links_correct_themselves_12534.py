"""#12534: a wrong club link is not made, and a stored one corrects itself.

Two merged guards stopped some wrong links, but in the Nov 23 rehearsal ordinary jobs
made four of them again, and a wrong link already stored went on answering every time,
because it was read back as an exact match. The four cases, the stored links and the six
controls run here through the real service over real tables (SQLite).
"""

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.models.models import Base, Sport, Team, TeamIdentityMapping
from app.services.team_identity import TeamIdentityService

# Importing it registers the JSONB/ARRAY-on-SQLite compilers.
from tests import test_start_time_follows_the_registry_ranking_8653 as _sqlite  # noqa: F401

EPL, LIGUE_1, BUNDESLIGA = "soccer_epl", "soccer_france_ligue_one", "soccer_germany_bundesliga"
WOMENS, MENS, NBA = "basketball_wncaab", "basketball_ncaab", "basketball_nba"
WOMENS_CL, EFL_CUP = "soccer_uefa_champs_league_women", "soccer_england_efl_cup"
SERIE_A = "soccer_italy_serie_a"

#: id, name, aliases, league, ESPN id.
CLUBS = [
    (1, "Wolverhampton Wanderers", ["Wolves"], EPL, "380"),
    (2, "West Ham United", ["West Ham"], EPL, "371"),
    (3, "Tottenham Hotspur", ["Tottenham"], EPL, "367"),
    (133, "Arsenal", [], EPL, "359"),
    (1826, "Arsenal", [], EFL_CUP, None),
    (11857, "Arsenal", [], WOMENS_CL, None),
    (5, "Hamburger SV", ["Hamburg"], BUNDESLIGA, "127"),
    (14520, "Paris", ["Paris FC"], LIGUE_1, None),
    (14072, "PSG", ["Paris Saint-Germain"], LIGUE_1, "160"),
    (669, "Villanova Wildcats", [], WOMENS, "222"),
    (2832, "Providence Friars", [], WOMENS, "2507"),
    (1669, "Villanova Wildcats", [], MENS, "222"),
    (12832, "Providence Friars", [], MENS, "2507"),
    (174, "Miami (OH) RedHawks", ["Miami (OH)"], MENS, "193"),
    (49, "Los Angeles Lakers", ["Lakers"], NBA, "13"),
    (110, "Internazionale", [], SERIE_A, "110"),
    (111, "AC Milan", ["Milan"], SERIE_A, "103"),
]


class _World:
    """The service's session: the real statements, run and counted."""

    def __init__(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(
            engine, tables=[m.__table__ for m in (Sport, Team, TeamIdentityMapping)]
        )
        self.db = Session(engine, expire_on_commit=False)
        # The two partial unique indexes production has (they live in a migration).
        for column in ("source_id", "source_name"):
            self.db.execute(text(
                f"CREATE UNIQUE INDEX uq_{column} ON team_identity_mapping "
                f"(source, {column}, sport_key) WHERE {column} IS NOT NULL"
            ))
        sports = {}
        for tid, name, aliases, league, espn_id in CLUBS:
            if league not in sports:
                sports[league] = Sport(key=league, name=league)
                self.db.add(sports[league])
                self.db.flush()
            self.db.add(Team(
                id=tid, name=name, alternate_names=aliases, espn_id=espn_id,
                sport_id=sports[league].id,
            ))
        self.db.commit()
        self.service = TeamIdentityService()
        self.reads = self.writes = 0

    async def get(self, model, pk):
        return self.db.get(model, pk)

    async def execute(self, statement):
        if statement.is_insert:
            self.writes += 1
        else:
            self.reads += 1
        return self.db.execute(statement)

    def store(self, source, league, name, team_id, source_id=None):
        self.db.add(TeamIdentityMapping(
            source=source, sport_key=league, source_name=name, source_id=source_id,
            team_id=team_id,
        ))
        self.db.commit()

    def warm(self):
        """The right links other feeds have already stored for the same clubs."""
        for tid, name, aliases, league, espn_id in CLUBS:
            self.store("espn", league, (aliases or [name])[0], tid, espn_id)
            self.store("odds_api", league, name, tid)

    def links(self, source):
        rows = self.db.execute(
            select(TeamIdentityMapping.source_name, TeamIdentityMapping.team_id)
            .where(TeamIdentityMapping.source == source)
        ).all()
        return {name: tid for name, tid in rows}

    async def ask(self, source, league, name, **kwargs):
        team = await self.service.resolve_team(
            self, source, league, source_name=name, **kwargs
        )
        self.db.commit()
        return team.id if team is not None else None


@pytest.fixture(params=["cold", "warm"])
def world(request):
    made = _World()
    if request.param == "warm":
        made.warm()
    return made


@pytest.mark.asyncio
class TestNoWrongLinkIsMade:
    @pytest.mark.parametrize("league, name", [
        (EPL, "Wynnum Wolves"),            # an Australian side, was Wolverhampton
        (EPL, "West Ham U21"),             # the under-21s, was the first team
        (EPL, "Tottenham Hotspur U21"),
        (BUNDESLIGA, "HEBC Hamburg"),      # another Hamburg club, was Hamburger SV
    ])
    async def test_a_side_we_do_not_hold_is_left_without_a_club(self, world, league, name):
        assert await world.ask("statpal", league, name) is None
        assert world.links("statpal") == {}

    async def test_a_squad_mark_is_never_dropped_to_find_a_club(self, world):
        # No short alias to trip over: the loose form alone would read "west ham".
        world.db.get(Team, 2).alternate_names = []
        world.db.execute(text("DELETE FROM team_identity_mapping WHERE team_id = 2"))
        world.db.commit()
        assert await world.ask("statpal", EPL, "West Ham U21") is None

    @pytest.mark.parametrize("league, name, club", [
        (EPL, "West Ham", 2), (EPL, "Wolves", 1), (EPL, "Arsenal", 133),
        (EPL, "Tottenham", 3), (BUNDESLIGA, "Hamburger SV", 5), (NBA, "Lakers", 49),
    ])
    async def test_plain_and_short_names_still_find_their_club(self, league, name, club):
        # One "Arsenal" per league: only the full-sport tie of three is cold.
        world = _World()
        if name == "Arsenal":
            world.store("statpal", EPL, "Arsenal", 133)
        assert await world.ask("statpal", league, name) == club

    async def test_psgs_espn_id_is_not_filed_under_paris_fc(self, world):
        async def file(team_id, name="Paris Saint-Germain"):
            return await world.service.register_team_identity(
                world, team_id, "espn", LIGUE_1, source_id="160", source_name=name
            )

        before = world.links("espn")
        assert await file(14520) is False
        assert world.links("espn") == before
        assert await file(14072) is True
        assert world.links("espn")["Paris Saint-Germain"] == 14072

    async def test_a_club_wearing_a_foreign_id_does_not_block_the_right_one(self):
        # #7419's shape: Arsenal's row holds this id, but the payload is not Arsenal.
        world = _World()
        admitted = await world.service.register_team_identity(
            world, 14520, "espn", EPL, source_id="359", source_name="Leeds United"
        )
        assert admitted is True


@pytest.mark.asyncio
class TestAStoredWrongLinkCorrectsItself:
    @pytest.mark.parametrize("source", ["kalshi", "polymarket", "futures", "statpal", "odds_api"])
    async def test_the_named_club_answers_and_the_link_moves_once(self, source):
        # The men's sides carry the same names, so a sport-wide search ties.
        world = _World()
        world.store(source, WOMENS, "Providence Friars", 669)
        assert await world.ask(source, WOMENS, "Providence Friars") == 2832
        assert world.links(source) == {"Providence Friars": 2832}
        assert world.writes == 1
        world.reads = 0
        assert await world.ask(source, WOMENS, "Providence Friars") == 2832
        assert (world.reads, world.writes) == (1, 1), "a right link costs its one lookup"

    async def test_a_link_nobody_else_answers_to_stays_for_a_person(self):
        # Without a club that carries the name there is nothing to correct it WITH.
        world = _World()
        world.store("statpal", EPL, "Wynnum Wolves", 1)
        assert await world.ask("statpal", EPL, "Wynnum Wolves") == 1
        assert world.writes == 0

    async def test_the_league_list_is_read_once_an_hour(self):
        world = _World()
        world.store("polymarket", SERIE_A, "Inter Milan", 110)  # right, but unexplained
        for _ in range(3):
            assert await world.ask("polymarket", SERIE_A, "Inter Milan") == 110
        assert world.reads == 4, "three lookups and one read of the league"
        held = world.service._link_checks
        for key, (checked_at, answer) in held.items():
            held[key] = (checked_at - 3601, answer)
        await world.ask("polymarket", SERIE_A, "Inter Milan")
        assert world.reads == 6

    async def test_two_clubs_with_the_name_are_not_guessed_between(self):
        world = _World()
        world.db.get(Team, 3).alternate_names = ["Tottenham", "London"]
        world.db.get(Team, 133).alternate_names = ["London"]
        world.db.commit()
        world.store("kalshi", EPL, "London", 1)
        assert await world.ask("kalshi", EPL, "London") is None
        assert world.links("kalshi") == {"London": 1}


@pytest.mark.asyncio
@pytest.mark.parametrize("source, league, name, source_id, club", [
    ("polymarket", MENS, "Miami (OH)", None, 174),
    ("polymarket", WOMENS_CL, "Arsenal", None, 11857),
    ("kalshi", EPL, "Arsenal", None, 133),
    ("espn", NBA, "Los Angeles Lakers", "13", 49),
    ("odds_api", EFL_CUP, "Arsenal", None, 1826),
    ("odds_api", EPL, "Arsenal", None, 133),
])
async def test_the_six_controls_keep_their_clubs(source, league, name, source_id, club):
    world = _World()
    world.store(source, league, name, club, source_id)
    assert await world.ask(source, league, name, source_id=source_id) == club
    assert (world.reads, world.writes) == (1, 0)
