"""#13776 / #14888: a ranked team row carries the team's logo and colour.

The real card builders run here (Discover and Sports, straight from the database and
from the shared snapshot); only their reads are pinned. Every team is made up.
"""

import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import tests.test_feed_futures_source_marks_12581 as harness
from app.routes import feed
from app.routes.title_feed_projection import _with_title_projection
from app.utils.principal_independent_cache import clear_shared_builds
from app.utils.ranked_row_team_art import ranked_row_team_art, team_art_by_id
from tests.test_feed_broaden_pass_reuse import _CountingDB, _Outcome

LOGOS = "https://logos.example.com/"

#: id: (name, abbreviation, other names, small logo, large logo, colour)
TEAMS = {
    11: (
        "Harbor City Gulls",
        "hcg",
        ["Harbor City", "Gulls"],
        LOGOS + "gulls.png",
        None,
        "#0A5C8F",
    ),
    12: (
        "Lakeside Comets",
        "LAC",
        ["Comets"],
        LOGOS + "default.png",
        LOGOS + "comets.png",
        None,
    ),
    13: ("Northfield Owls", "NFO", ["Northfield"], LOGOS + "owls.png", None, "#333333"),
    14: (
        "Rivermouth Kings",
        "RVK",
        ["Rivermouth"],
        LOGOS + "default.png",
        None,
        "#770000",
    ),
}

GULLS = {
    "url": LOGOS + "gulls.png",
    "kind": "team_logo",
    "detail": "HCG",
    "accent_color": "#0A5C8F",
}
COMETS = {
    "url": LOGOS + "comets.png",
    "kind": "team_logo",
    "detail": "LAC",
    "accent_color": "",
}


class _TeamsDB(_CountingDB):
    """The feed's fake session, which also answers the two reads of the teams table."""

    async def execute(self, query):
        result = await super().execute(query)
        text = str(query).lower()
        if "from teams" in text:
            result.all.return_value = [
                (team_id, *row[1:]) if "logo_url_small" in text else (team_id, row[0])
                for team_id, row in TEAMS.items()
            ]
        return result


@pytest.fixture(autouse=True)
def feed_io(monkeypatch):
    for name in ("out_legs_by_market", "graded_out_leg_ids_by_market"):
        monkeypatch.setattr(feed, name, AsyncMock(return_value={}))
    monkeypatch.setattr(
        feed, "withheld_price_outcome_ids_for_markets", AsyncMock(return_value={})
    )
    monkeypatch.setattr(
        "app.utils.held_final_dates.load_held_final_dates", AsyncMock(return_value={})
    )
    monkeypatch.setattr(
        feed, "_get_canonical_source_counts", AsyncMock(return_value={})
    )
    monkeypatch.setattr(harness, "_CountingDB", _TeamsDB)
    monkeypatch.setenv("FEED_SPORTS_METADATA_REUSE", "0")
    yield
    clear_shared_builds()


def _board(rows):
    """A ranked card of four `(name, linked team)` rows."""
    market = harness.board()
    market.name = "Coastal Division winner"
    market.category = market.llm_sport_category = "hockey"
    chances = (0.4, 0.3, 0.2, 0.1)
    for outcome, (name, team_id), chance in zip(
        market.outcomes, rows, chances, strict=True
    ):
        outcome.name = name
        outcome.team_id = team_id
        outcome.current_probability = chance
        outcome.opening_probability = chance - 0.05
    return market


async def _pictures(monkeypatch, rows, mode, *, cached=False):
    item, queries = await harness.serve(monkeypatch, _board(rows), mode, cached=cached)
    served = item["data"]["discover_card"]["distribution_outcomes"]
    assert [row["label"] for row in served] == [name for name, _ in rows]
    return [row.get("art") for row in served], queries


@pytest.mark.parametrize("mode", ["discover", "sports"])
@pytest.mark.parametrize("cached", [False, True])
async def test_a_team_row_carries_its_logo_and_colour(monkeypatch, mode, cached):
    pictures, _ = await _pictures(
        monkeypatch,
        [
            ("Harbor City Gulls", 11),
            ("Lakeside", 12),
            ("Rivermouth Kings", 14),
            ("Saltmarsh Herons", None),
        ],
        mode,
        cached=cached,
    )
    # The full name and the city alone both name their team. A team with no stored
    # colour says so. The stand-in picture and an unlinked row draw nothing.
    assert pictures == [GULLS, COMETS, None, None]


@pytest.mark.parametrize("mode", ["discover", "sports"])
async def test_a_player_and_a_row_on_the_wrong_club_get_no_logo(monkeypatch, mode):
    pictures, _ = await _pictures(
        monkeypatch,
        [
            ("Marlow Finch", 11),
            ("Harbor City Terns", 11),
            ("Harbor City G", 11),
            ("Northfield Owls", 13),
        ],
        mode,
    )
    assert pictures[0] is None  # a Gulls player: linked to the club, not the club
    assert pictures[1] is None  # another club of the same city
    assert pictures[2] == GULLS  # the city and an initial, as one venue prints it
    assert pictures[3]["url"] == LOGOS + "owls.png"


async def test_a_pool_with_no_teams_reads_no_teams(monkeypatch):
    pictures, queries = await _pictures(
        monkeypatch,
        [
            ("Marlow Finch", None),
            ("Ada Reed", None),
            ("Ines Vale", None),
            ("Tom Orr", None),
        ],
        "discover",
    )
    assert pictures == [None] * 4
    assert not any("teams" in query.lower() for query in queries)


async def test_only_a_secure_real_picture_is_served():
    rows = [
        (1, None, None, None, None, None),
        (2, "TWO", ["Two"], "http://logos.example.com/two.png", None, "#123456"),
        (3, "THR", None, "", LOGOS + "default.png", "#123456"),
        (4, "FOU", {"not": "a list"}, LOGOS + "four.png", None, "#123456"),
    ]
    result = MagicMock()
    result.all.return_value = rows
    db = SimpleNamespace(execute=AsyncMock(return_value=result))
    art = await team_art_by_id(db, {n: f"Team {n}" for n in (1, 2, 3, 4)})
    assert set(art) == {4}
    outcome = _Outcome(9, "Team 4", 0.5)
    outcome.team_id = 4
    assert ranked_row_team_art(outcome, art)["url"] == LOGOS + "four.png"


def test_a_title_board_keeps_the_picture_when_its_rows_are_replaced():
    card = {
        "type": "futures",
        "data": {
            "id": 1,
            "outcome_count": 3,
            "discover_card": {
                "suggested_format": "outcome_distribution",
                "distribution_outcomes": [
                    {"label": "Harbor City Gulls", "probability": 0.4, "art": GULLS},
                    {"label": "Northfield Owls", "probability": 0.2},
                ],
            },
        },
    }
    before = copy.deepcopy(card)
    projection = {
        "top_outcomes": [{"id": 5, "name": "Northfield Owls", "probability": 0.5}],
        "distribution_outcomes": [
            {"label": "Northfield Owls", "probability": 0.5},
            {"label": "Harbor City Gulls", "probability": 0.3},
            {"label": "Saltmarsh Herons", "probability": 0.2},
        ],
        "sources": ["kalshi", "polymarket"],
    }
    once = _with_title_projection(card, projection)
    twice = _with_title_projection(once, projection)
    for projected in (once, twice):
        rows = projected["data"]["discover_card"]["distribution_outcomes"]
        assert [(r["label"], r["probability"], r.get("art")) for r in rows] == [
            ("Northfield Owls", 0.5, None),
            ("Harbor City Gulls", 0.3, GULLS),
            ("Saltmarsh Herons", 0.2, None),
        ]
    assert card == before
