"""#15647 — a school whose name is only PART of another school's is another school.

The Dec 20 check on the issue: our row is South Dakota State at Kentucky with no
ESPN id, and ESPN's board holds South Dakota at Kentucky at the same start. The
opponent agrees, "South Dakota" is half of "South Dakota State", and the ESPN
matcher picked that game in 4 of 4 cases. What it picks is what the row takes: the
ESPN id, the start and the score.

Four rails write one game's facts onto a row found by name, and each is held here:
the live and scheduled ESPN passes (`espn_team_matches`), the registry join, the
sportsbook feed's ESPN lookup, and the score backfill. `names_match` still accepts
the pair: it finds candidates, and `tests/test_name_normalization.py` pins that.
"""

import gzip
import json
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace

import pytest

import app.utils.name_normalization as names
from app.models import Event
from app.services.event_registry import (
    EventClaim,
    EventIdentity,
    _sport_id_cache,
    find_or_create_event,
)
from app.tasks import espn_sync
from app.tasks.espn_sync import espn_names_match, espn_team_matches
from app.utils import espn_helpers
from app.utils.espn_candidate_selection import select_espn_candidate
from app.utils.espn_helpers import match_event_to_espn
from app.utils.name_normalization import (
    names_match,
    names_match_one_team,
    partial_school_name,
)
from tests import test_the_two_ungated_espn_team_doors_are_gated_4883 as doors
from tests.test_event_registry import _FakeRegistrySession

KICKOFF = datetime(2020, 11, 28, 20, 30, tzinfo=timezone.utc)


def _team(display_name, short_name, name, location):
    return SimpleNamespace(
        display_name=display_name, short_name=short_name, name=name, location=location
    )


KENTUCKY = _team("Kentucky Wildcats", "Kentucky", "Wildcats", "Kentucky")
SOUTH_DAKOTA = _team("South Dakota Coyotes", "South Dakota", "Coyotes", "South Dakota")
SOUTH_DAKOTA_STATE = _team(
    "South Dakota State Jackrabbits",
    "South Dakota St",
    "Jackrabbits",
    "South Dakota State",
)


def _row(home, away):
    return SimpleNamespace(
        id=1,
        espn_id=None,
        commence_time=KICKOFF,
        home_team_name=home,
        away_team_name=away,
        home_team_normalized=None,
        away_team_normalized=None,
        home_team_alt_names=None,
        away_team_alt_names=None,
    )


def _game(espn_id, home, away):
    return SimpleNamespace(
        espn_id=espn_id, date=KICKOFF, home_team=home, away_team=away
    )


def _picked(row, *games, matcher=espn_team_matches):
    game, _ = match_event_to_espn(
        row, games, {g.espn_id: g for g in games}, set(), matcher
    )
    return getattr(game, "espn_id", None)


@pytest.fixture
def rule_off(monkeypatch):
    """Master's answer: the same code with the new refusal switched off."""
    monkeypatch.setattr(names, "partial_school_name", lambda a, b: False)
    monkeypatch.setattr(espn_sync, "_partial_school_name", lambda a, b: False)


NAMESAKE = _game("namesake", KENTUCKY, SOUTH_DAKOTA)
OWN = _game("own", KENTUCKY, SOUTH_DAKOTA_STATE)
HARBOR = _team("Harbor Gulls", "Harbor", "Gulls", "Harbor")
MADE_UP_NAMESAKE = _game(
    "namesake", HARBOR, _team("Northfield Otters", "Northfield", "Otters", "Northfield")
)
MADE_UP_OWN = _game(
    "own",
    HARBOR,
    _team("Northfield State Herons", "Northfield St", "Herons", "Northfield State"),
)
STATE_SPELLINGS = [
    "South Dakota State Jackrabbits",
    "South Dakota State",
    "South Dakota St.",
]


class TestTheDecember20Case:
    @pytest.mark.parametrize("matcher", [espn_team_matches, espn_names_match])
    @pytest.mark.parametrize("away", STATE_SPELLINGS)
    def test_a_shared_opponent_does_not_make_it_our_game(self, away, matcher):
        row = _row("Kentucky Wildcats", away)
        assert _picked(row, NAMESAKE, matcher=matcher) is None
        assert _picked(row, OWN, matcher=matcher) == "own"

    @pytest.mark.parametrize("away", STATE_SPELLINGS)
    def test_the_wrong_game_was_picked_before(self, rule_off, away):
        assert _picked(_row("Kentucky Wildcats", away), NAMESAKE) == "namesake"

    @pytest.mark.parametrize("away", ["South Dakota Coyotes", "South Dakota"])
    def test_the_other_way_round(self, away):
        """The plain school's row does not take the State school's game either."""
        row = _row("Kentucky Wildcats", away)
        assert _picked(row, OWN) is None
        assert _picked(row, NAMESAKE) == "namesake"

    @pytest.mark.parametrize("board", [(NAMESAKE, OWN), (OWN, NAMESAKE)])
    def test_with_both_games_on_the_board_the_order_does_not_decide(self, board):
        assert _picked(_row("Kentucky Wildcats", STATE_SPELLINGS[0]), *board) == "own"

    def test_made_up_schools_get_the_same_answer(self):
        """No list knows these schools or nicknames: ESPN states the school itself."""
        row = _row("Harbor", "Northfield State")
        assert _picked(row, MADE_UP_NAMESAKE) is None
        assert _picked(row, MADE_UP_OWN) == "own"

    def test_the_made_up_schools_were_mixed_up_before(self, rule_off):
        row = _row("Harbor", "Northfield State")
        assert _picked(row, MADE_UP_NAMESAKE) == "namesake"

    def test_saint_written_out_is_the_same_word_as_st(self):
        """ESPN writes "Saint Mary's", our row "Mount St. Mary's": two schools."""
        gaels = _team("Saint Mary's Gaels", "Saint Mary's", "Gaels", "Saint Mary's")
        lions = _team("Loyola Marymount Lions", "LMU", "Lions", "Loyola Marymount")
        game = _game("namesake", lions, gaels)
        assert _picked(_row("Loyola Maryland", "Mount St. Mary's"), game) is None
        assert _picked(_row("Loyola Marymount", "St. Mary's"), game) == "namesake"

    def test_one_nickname_is_one_school_written_two_ways(self):
        """ "Northfield State Otters" is ESPN's Northfield Otters, as it was."""
        row = _row("Harbor", "Northfield State Otters")
        assert _picked(row, MADE_UP_NAMESAKE) == "namesake"


class TestTheOtherRailsThatWrite:
    async def _claim_the_namesake(self):
        """ESPN's South Dakota game asks the registry which of our rows it is."""
        row = Event(
            id=1,
            sport_id=1,
            status="live",
            commence_time=KICKOFF,
            commence_time_source="polymarket",
            home_team_name="Kentucky Wildcats",
            away_team_name="South Dakota State Jackrabbits",
        )
        _sport_id_cache.clear()
        event, created = await find_or_create_event(
            _FakeRegistrySession(structured_candidates=[row]),
            EventIdentity(
                sport_key="basketball_ncaab",
                home_team_name="Kentucky Wildcats",
                away_team_name="South Dakota Coyotes",
                commence_time=KICKOFF,
                claim=EventClaim("espn", "namesake", schedule_derived=True),
                commence_time_source="espn",
                status="live",
            ),
        )
        return row, event, created

    @pytest.mark.asyncio
    async def test_the_registry_makes_a_second_game_instead_of_joining_ours(self):
        row, event, created = await self._claim_the_namesake()
        assert created and event is not row
        assert (row.espn_id, row.away_team_name) == (
            None,
            "South Dakota State Jackrabbits",
        )

    @pytest.mark.asyncio
    async def test_the_registry_joined_ours_before(self, rule_off):
        row, event, created = await self._claim_the_namesake()
        assert not created and event is row
        assert (row.espn_id, row.away_team_name) == ("namesake", "South Dakota Coyotes")

    def test_the_sportsbook_listing_takes_no_start_from_the_namesake(self):
        listing = ("Kentucky Wildcats", "South Dakota State Jackrabbits", KICKOFF)
        assert select_espn_candidate([NAMESAKE], *listing) == (None, None)
        assert select_espn_candidate([NAMESAKE, OWN], *listing) == (KICKOFF, "own")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "opponent, filled",
        [(SOUTH_DAKOTA, (None, None)), (SOUTH_DAKOTA_STATE, (92, 60))],
        ids=["namesake", "own"],
    )
    async def test_the_score_backfill_leaves_the_namesakes_score_alone(
        self, monkeypatch, opponent, filled
    ):
        row = doors._Event(
            1,
            doors._Sport(1, "basketball_ncaab"),
            "Kentucky Wildcats",
            "South Dakota State Jackrabbits",
            commence_time=KICKOFF,
            status="completed",
        )
        final = SimpleNamespace(
            espn_id="g",
            date=KICKOFF,
            home_team=KENTUCKY,
            away_team=opponent,
            home_score=92,
            away_score=60,
            status_detail="Final",
        )
        monkeypatch.setattr(doors._FakeESPNService, "events", [final])
        monkeypatch.setattr(
            doors.espn_api_mod, "ESPNAPIService", doors._FakeESPNService
        )
        monkeypatch.setattr(
            espn_helpers, "stamp_espn_id_if_unheld", lambda *a, **k: doors._stamped()
        )
        doors._resolver(monkeypatch, None, None)
        stats = {"errors": []}
        await espn_helpers.backfill_missing_scores(doors._FakeSession([row], []), stats)
        assert stats["errors"] == []
        assert (row.home_score, row.away_score) == filled


#: Ordinary games, each picked today and still picked: (our home, our away, ESPN's two).
ORDINARY = [
    ("Kentucky Wildcats", "South Dakota Coyotes", KENTUCKY, SOUTH_DAKOTA),
    ("Kentucky", "South Dakota St.", KENTUCKY, SOUTH_DAKOTA_STATE),
    (
        "Lamar Cardinals",
        "McNeese State Cowboys",
        _team("Lamar Cardinals", "Lamar", "Cardinals", "Lamar"),
        _team("McNeese Cowboys", "McNeese", "Cowboys", "McNeese"),
    ),
    (
        "Lamar",
        "McNeese State",
        _team("Lamar Cardinals", "Lamar", "Cardinals", "Lamar"),
        _team("McNeese Cowboys", "McNeese", "Cowboys", "McNeese"),
    ),
    (
        "Golden State Warriors",
        "LA Clippers",
        _team("Golden State Warriors", "Golden State", "Warriors", "Golden State"),
        _team("LA Clippers", "Clippers", "Clippers", "LA"),
    ),
    (
        "Warriors",
        "Celtics",
        _team("Golden State Warriors", "Golden State", "Warriors", "Golden State"),
        _team("Boston Celtics", "Celtics", "Celtics", "Boston"),
    ),
    (
        "Chesterfield FC",
        "Newport County",
        _team("Chesterfield", "Chesterfield", "Chesterfield", "Chesterfield"),
        _team("Newport County", "Newport", "Newport County", "Newport County"),
    ),
]


@pytest.mark.parametrize("home, away, espn_home, espn_away", ORDINARY)
def test_ordinary_games_match_as_before(home, away, espn_home, espn_away):
    assert _picked(_row(home, away), _game("g", espn_home, espn_away)) == "g"


#: Two schools. Every pair is one `names_match` accepts, so each was reachable.
TWO_SCHOOLS = [
    ("South Dakota", "South Dakota State"),
    ("South Dakota Coyotes", "South Dakota St Jackrabbits"),
    ("Kentucky", "Eastern Kentucky"),
    ("E Kentucky", "Kentucky Wildcats"),
    ("Virginia", "West Virginia"),
    ("Miami", "Miami (OH)"),
    ("Miami (OH)", "Miami Hurricanes"),
    ("Indiana", "Southern Indiana"),
    ("North Carolina", "North Carolina Central"),
    ("Texas", "Texas Tech"),
    ("Texas A&M", "Texas A&M-CC"),
    ("Houston", "Sam Houston"),
    ("Washington", "George Washington"),
    ("Kansas", "Kansas City"),
    ("San Diego", "UC San Diego"),
    ("Southern", "Texas Southern"),
    ("Northwestern Wildcats", "Northwestern St."),
    ("Tennessee St.", "East Tennessee State"),
    ("Mississippi State", "Mississippi Valley State"),
    ("St. Mary's", "Mount St. Mary's"),
    ("Saint Mary's Gaels", "Mount St. Mary's"),
    ("Saint Mary's", "Mt. St. Mary's Mountaineers"),
]

#: One team written two ways, each with a word that could be mistaken for a school's.
ONE_TEAM = [
    ("South Dakota St.", "South Dakota State Jackrabbits"),
    ("Saint Mary's Gaels", "St. Mary's"),
    ("McNeese", "McNeese State"),
    ("Nicholls Colonels", "Nicholls St."),
    ("Sam Houston", "Sam Houston State Bearkats"),
    ("Southeast Missouri", "Southeast Missouri St."),
    ("North Carolina A&T Aggies", "North Carolina A&T State"),
    ("Miami (FL)", "Miami Hurricanes"),
    ("N Colorado Bears", "Northern Colorado"),
    ("Bakersfield", "Cal State Bakersfield"),
    ("Purdue Fort Wayne", "Fort Wayne Mastodons"),
    ("Alaska", "Alaska Fairbanks"),
    ("Southern", "Southern University"),
    ("Pacific", "Pacific FC"),
    ("Kansas City", "Kansas City Chiefs"),
    ("Golden State", "Golden State Warriors"),
    ("Utah", "Utah Mammoth"),
    ("New York", "New York Red Bulls"),
]


@pytest.mark.parametrize("a, b", TWO_SCHOOLS)
def test_part_of_a_name_is_another_school(a, b):
    assert names_match(a, b)
    assert not names_match_one_team(a, b)
    assert not names_match_one_team(b, a)


@pytest.mark.parametrize("a, b", ONE_TEAM)
def test_one_team_written_two_ways_still_matches(a, b):
    assert names_match_one_team(a, b)
    assert names_match_one_team(b, a)


def test_no_professional_or_soccer_or_tennis_name_is_touched():
    """Every team name production held on 2026-09-03, paired within its own sport."""
    path = (
        Path(__file__).parent
        / "fixtures"
        / "authority_team_name_corpus_20260903.json.gz"
    )
    corpus = json.loads(gzip.decompress(path.read_bytes()))
    refused = {}
    for sport, listed in corpus.items():
        by_word = {}
        for name in listed:
            for word in set(names.normalize_name(name).split()):
                by_word.setdefault(word, []).append(name)
        refused[sport] = {
            frozenset(pair)
            for same_word in by_word.values()
            if len(same_word) <= 1500
            for pair in combinations(same_word, 2)
            if partial_school_name(*pair) and names_match(*pair)
        }
    assert (
        len(refused["basketball_ncaab"]) > 200
    ), "the corpus is the guard; it must bite"
    assert {sport for sport, pairs in refused.items() if pairs} == {
        "americanfootball_ncaaf",
        "baseball_ncaa",
        "basketball_ncaab",
        "basketball_wncaab",
        "lacrosse_ncaa",
    }
