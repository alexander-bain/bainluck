"""#11454 — the MLS playoff grid printed two clubs twice and a reserve side once.

WHAT A READER SAW on ``/playoffs/mls`` (production, 2026-10-23): "Saint Louis"
beside "St. Louis City SC", "New York RB" beside "New York Red Bulls",
"Columbus Crew 2" (the reserve side) in Columbus Crew's seat, the LA Galaxy
called "Los Angeles G", and no Real Salt Lake or Sporting Kansas City at all,
because the extra rows had used up two of the 30 seats.

THE CAUSE: Kalshi and Polymarket spell those clubs so differently that none of
the grid's name arms (prefix, single letter, word subset) can join them, and a
reserve side's row lists the first team's name among its own alternates.

THE FIX: the league's config declares the exact spellings, so only MLS reads
them ("Saint Louis" is also a college), and a numbered side may claim only
names that carry its number.

These drive the real ``get_playoff_grid`` over an in-memory session: the rows
are the issue's, the prices are made up.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.config.league_configs import LEAGUE_CONFIGS, get_league_config
from app.models import FuturesMarket, FuturesOutcome
from app.models.models import Sport, Team
from app.routes import playoffs
from app.routes.playoffs import _normalize_team_name
from app.services.league_context import build_league_context_from_grid
from app.utils.name_normalization import normalize_name

#: Relative to now: the grid drops a leg nobody has refreshed in seven days.
_SEEN = datetime.now(UTC) - timedelta(minutes=5)
_MLS = Sport(id=1, key="soccer_usa_mls", name="MLS")

STL, NYRB, GALAXY, LAFC, CREW, CREW_2, RSL, SKC = 1, 2, 2325, 4, 5, 14535, 7, 8


def _team(team_id, name, espn_id=None, abbreviation=None, alternates=None):
    return Team(
        id=team_id,
        name=name,
        sport=_MLS,
        sport_id=1,
        espn_id=espn_id,
        abbreviation=abbreviation,
        alternate_names=alternates,
    )


def _teams(galaxy_name="LA Galaxy"):
    crew_names = ["Columbus Crew", "Columbus"]
    return [
        _team(STL, "St. Louis City SC", "21812", "STL"),
        _team(NYRB, "New York Red Bulls", "190", "RBNY"),
        _team(GALAXY, galaxy_name, "187"),
        _team(LAFC, "Los Angeles FC", "18966", "LAFC"),
        _team(CREW, "Columbus Crew SC", "183", "CLB", crew_names),
        _team(CREW_2, "Columbus Crew 2", None, None, crew_names),
        _team(RSL, "Real Salt Lake", "4771", "RSL"),
        _team(SKC, "Sporting Kansas City", "186", "SKC"),
    ]


KALSHI = {
    "Saint Louis": 0.0666,
    "New York RB": 0.0088,
    "Los Angeles G": 0.05,
    "Los Angeles F": 0.12,
    "Columbus": 0.04,
    "Salt Lake": 0.003,
    "Kansas City": 0.002,
}
POLYMARKET = {
    "St. Louis City SC": 0.0631,
    "New York Red Bulls": 0.0013,
    "Los Angeles Galaxy": 0.06,
    "Los Angeles FC": 0.13,
    "Columbus Crew": 0.05,
    "Real Salt Lake": 0.0035,
    "Sporting Kansas City": 0.0025,
}


def _market(market_id, source, external_id, legs):
    market = FuturesMarket(
        id=market_id,
        source=source,
        external_id=external_id,
        name="MLS Cup 2026 Champion",
        category="championship",
        status="open",
        market_tier=1,
        llm_sport_category="soccer",
        mutually_exclusive=True,
    )
    market.outcomes = [
        FuturesOutcome(
            id=market_id * 100 + i,
            market_id=market_id,
            external_id=f"{external_id}-{i}",
            name=name,
            current_probability=p,
            current_yes_bid=p * 0.9,
            current_yes_ask=p * 1.1,
            is_winner=False,
            last_updated=_SEEN,
            price_changed_at=_SEEN,
        )
        for i, (name, p) in enumerate(legs.items())
    ]
    return market


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def unique(self):
        return self

    def all(self):
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)


class _Session:
    """Answers a whole-entity read of teams or markets; everything else is empty."""

    def __init__(self, teams, markets):
        self._rows = {Team: teams, FuturesMarket: markets}

    async def execute(self, stmt, *_args, **_kwargs):
        described = getattr(stmt, "column_descriptions", None) or []
        entity = described[0]["expr"] if len(described) == 1 else None
        if entity is FuturesOutcome:
            return _Result([o for m in self._rows[FuturesMarket] for o in m.outcomes])
        rows = self._rows.get(entity, []) if isinstance(entity, type) else []
        return _Result(rows)

    async def rollback(self):
        return None


@pytest.fixture
def grid(monkeypatch):
    async def _nothing(*_args, **_kwargs):
        return {}

    for reader in ("_compute_movers", "_espn_standings_reading", "_build_trend_chart"):
        monkeypatch.setattr(playoffs, reader, _nothing)

    async def _build(teams=None, kalshi=KALSHI, polymarket=POLYMARKET):
        session = _Session(
            teams or _teams(),
            [
                _market(1, "kalshi", "KXMLSCUP-26", kalshi),
                _market(2, "polymarket", "mls-cup-2026", polymarket),
            ],
        )
        body = await playoffs.get_playoff_grid(
            league_slug="mls", hours=None, top=50, debug=False, db=session
        )
        rows = list(body.get("teams") or [])
        for group in (body.get("grouped_teams") or {}).values():
            rows.extend(r for r in group if not any(r is seen for seen in rows))
        return rows

    return _build


def _sources(row):
    return sorted(s["source"] for s in row["cells"]["championship"]["sources"])


async def test_every_club_has_one_row_under_its_first_team_name(grid):
    rows = await grid()
    assert sorted((r["name"], r["team_id"]) for r in rows) == sorted(
        [
            ("St. Louis City SC", STL),
            ("New York Red Bulls", NYRB),
            ("LA Galaxy", GALAXY),
            ("Los Angeles FC", LAFC),
            ("Columbus Crew SC", CREW),
            ("Real Salt Lake", RSL),
            ("Sporting Kansas City", SKC),
        ]
    )


async def test_each_row_blends_both_venues(grid):
    """The ghost held Kalshi's number and the real row Polymarket's, so each
    printed one venue as if it were the blend."""
    rows = await grid()
    assert len(rows) == 7
    assert [r["name"] for r in rows if _sources(r) != ["kalshi", "polymarket"]] == []


async def test_the_extra_rows_no_longer_push_clubs_past_the_cap(grid, monkeypatch):
    """Seven clubs, seven seats: the two lowest-priced ones were the ones cut."""
    seven = replace(get_league_config("mls"), max_teams=7)
    monkeypatch.setattr(playoffs, "get_league_config", lambda _slug: seven)
    names = {r["name"] for r in await grid()}
    assert {"Real Salt Lake", "Sporting Kansas City"} <= names


async def test_a_galaxy_row_stored_under_the_cut_off_name_prints_the_club(grid):
    """``teams`` 2325 was served as "Los Angeles G" in October. Whichever name
    the row is stored under, the reader sees the club and its crest's row."""
    rows = await grid(teams=_teams(galaxy_name="Los Angeles G"))
    galaxy = [r for r in rows if r["team_id"] == GALAXY]
    assert [(r["name"], r["short_name"]) for r in galaxy] == [
        ("LA Galaxy", "LA Galaxy")
    ]


async def test_the_first_team_is_found_when_only_the_reserves_list_its_short_name(grid):
    teams = [t for t in _teams() if t.id != CREW] + [
        _team(CREW, "Columbus Crew SC", "183", "CLB")
    ]
    crew = [r for r in await grid(teams=teams) if "Columbus" in r["name"]]
    assert [(r["name"], r["team_id"]) for r in crew] == [("Columbus Crew SC", CREW)]


async def test_one_venue_alone_still_prints_the_club(grid):
    rows = await grid(polymarket={"Los Angeles FC": 0.13})
    names = {r["name"] for r in rows}
    assert {
        "St. Louis City SC",
        "New York Red Bulls",
        "LA Galaxy",
        "Columbus Crew SC",
    } <= names
    assert not names & {
        "Saint Louis",
        "New York RB",
        "Los Angeles G",
        "Columbus Crew 2",
    }


async def test_the_event_page_finds_the_clubs_by_their_own_names(grid):
    """An event page looks its two teams up in this grid by name. The Galaxy's
    games never found "Los Angeles G", and St. Louis read one venue alone."""
    context = build_league_context_from_grid("mls", {"teams": await grid()})
    assert {normalize_name("LA Galaxy"), normalize_name("St. Louis City SC")} <= set(
        context.teams
    )


# --- the reserve-side rule on its own --------------------------------------


@pytest.mark.parametrize("name", ["Columbus Crew 2", "San Jose Earthquakes II"])
def test_a_numbered_side_claims_only_names_that_carry_its_number(name):
    first_team = name.rsplit(" ", 1)[0]
    side = _team(9, name, abbreviation="ABC", alternates=[first_team, name])
    assert playoffs._secondary_claims(side) == [name]


@pytest.mark.parametrize(
    "name", ["Columbus Crew SC", "Philadelphia 76ers", "Hannover 96"]
)
def test_every_other_team_keeps_its_claims(name):
    team = _team(9, name, abbreviation="ABC", alternates=["Short"])
    assert playoffs._secondary_claims(team) == ["ABC", "Short"]


# --- the declared spellings are exact, unique and MLS's own ------------------


def test_a_college_grid_never_reads_an_mls_spelling():
    """ "Saint Louis" is a college in every NCAA grid, so the list is per league."""
    assert (
        playoffs._declared_clubs(get_league_config("mls"))["saint louis"]
        == "St. Louis City SC"
    )
    for slug, config in LEAGUE_CONFIGS.items():
        if slug.startswith("ncaa"):
            assert "saint louis" not in playoffs._declared_clubs(config), slug


@pytest.mark.parametrize("slug", sorted(LEAGUE_CONFIGS))
def test_no_spelling_names_two_clubs(slug):
    declared = LEAGUE_CONFIGS[slug].club_spellings
    keys = [
        _normalize_team_name(n)
        for club, others in declared.items()
        for n in (club, *others)
    ]
    assert len(keys) == len(set(keys))
