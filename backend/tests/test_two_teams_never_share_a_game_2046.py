"""#2046 — a row found by name takes a game only when the names can be one team.

`names_match` finds candidates, so it says yes to any two names that share half
their words: the Mets and the Yankees share "New York", Arizona State and Ohio State
share "State", Auburn and Clemson share "Tigers". When BOTH sides agree that loosely,
a row with no ESPN id takes a stranger's game. On master a Mets at Dodgers row took
Yankees at Angels, with its own game on the same board.

`names_match_one_team` is the check of the rails that write an id, a start, a score, a
live chance or a price onto a row found by name. It refuses a pair only when the words
the two names do NOT share prove two teams. `names_match` keeps its answers, and the
real aliases of `tests/test_names_match_authority_2046.py` hold in both.
"""

import gzip
import json
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace

import pytest

import app.utils.name_normalization as names
from app.services.mlb_api import is_same_team
from app.tasks import espn_sync
from app.tasks.espn_sync import espn_names_match, espn_team_matches
from app.tasks.mlb_sync import _match_mlb_game_to_event
from app.tasks.odds_polling import _orient_feed_to_row
from app.utils.espn_candidate_selection import select_espn_candidate
from app.utils.name_normalization import (
    names_match,
    names_match_one_team,
    two_teams_by_their_own_words,
)
from tests.test_event_registry import _FakeRegistrySession
from tests.test_names_match_authority_2046 import (
    ALL_PROTECTED,
)
from tests.test_names_match_authority_2046 import (
    TestTheProtectedSetContainsARealContradiction as Contradiction,
)
from tests.test_partial_school_name_15647 import KICKOFF, _game, _picked, _row, _team


def _full(name, nickname, short=None):
    school = name[: -len(nickname)].strip()
    return _team(name, short or nickname, nickname, school)


#: (our row, its own ESPN game, the game it took before): (home, away) each.
WRONG_GAME = {
    "same cities": (
        ("Los Angeles Dodgers", "New York Mets"),
        (_full("Los Angeles Dodgers", "Dodgers"), _full("New York Mets", "Mets")),
        (_full("Los Angeles Angels", "Angels"), _full("New York Yankees", "Yankees")),
    ),
    "same nicknames": (
        ("Kentucky Wildcats", "Auburn Tigers"),
        (
            _full("Kentucky Wildcats", "Wildcats", "Kentucky"),
            _full("Auburn Tigers", "Tigers", "Auburn"),
        ),
        (
            _full("Arizona Wildcats", "Wildcats", "Arizona"),
            _full("Clemson Tigers", "Tigers", "Clemson"),
        ),
    ),
    "a school's initials": (
        ("Kentucky Wildcats", "Auburn Tigers"),
        (
            _full("Kentucky Wildcats", "Wildcats", "Kentucky"),
            _full("Auburn Tigers", "Tigers", "Auburn"),
        ),
        (
            _full("Arizona Wildcats", "Wildcats", "Arizona"),
            _full("LSU Tigers", "Tigers", "LSU"),
        ),
    ),
    "two State schools": (
        ("Ohio St.", "Arizona St."),
        (
            _full("Ohio State Buckeyes", "Buckeyes", "Ohio St"),
            _full("Arizona State Sun Devils", "Sun Devils", "Arizona St"),
        ),
        (
            _full("Michigan State Spartans", "Spartans", "Michigan St"),
            _full("Penn State Nittany Lions", "Nittany Lions", "Penn State"),
        ),
    ),
}


@pytest.fixture
def rule_off(monkeypatch):
    """Master's answer: the same code with the new refusal switched off."""
    monkeypatch.setattr(names, "two_teams_by_their_own_words", lambda a, b: False)
    monkeypatch.setattr(espn_sync, "_two_teams_by_their_own_words", lambda a, b: False)


class TestTheEspnPass:
    @pytest.mark.parametrize("matcher", [espn_team_matches, espn_names_match])
    @pytest.mark.parametrize("case", WRONG_GAME)
    def test_a_strangers_game_is_left_alone(self, case, matcher):
        ours, own, other = WRONG_GAME[case]
        own, other = _game("own", *own), _game("other", *other)
        assert _picked(_row(*ours), other, matcher=matcher) is None
        assert _picked(_row(*ours), own, matcher=matcher) == "own"
        assert _picked(_row(*ours), other, own, matcher=matcher) == "own"
        assert _picked(_row(*ours), own, other, matcher=matcher) == "own"

    @pytest.mark.parametrize("case", WRONG_GAME)
    def test_it_was_taken_before(self, rule_off, case):
        ours, _own, other = WRONG_GAME[case]
        assert _picked(_row(*ours), _game("other", *other)) == "other"

    @pytest.mark.parametrize(
        "home, away",
        [
            ("LA Dodgers", "NY Mets"),
            ("Los Angeles D", "New York M"),
            ("Los Angeles", "New York"),
            ("Dodgers", "Mets"),
        ],
    )
    def test_a_short_form_still_finds_its_own_game(self, home, away):
        _ours, own, _other = WRONG_GAME["same cities"]
        assert _picked(_row(home, away), _game("own", *own)) == "own"

    def test_a_club_named_after_a_saint_still_finds_its_own_game(self):
        """The sportsbooks write "FC St. Pauli", ESPN "St. Pauli": one club."""
        own = _game(
            "own",
            _full("St. Pauli", "St. Pauli", "St. Pauli"),
            _full("Borussia Dortmund", "Borussia Dortmund", "Borussia Dortmund"),
        )
        assert _picked(_row("FC St. Pauli", "Borussia Dortmund"), own) == "own"


class TestTheOtherRails:
    def test_the_sportsbook_listing_takes_no_start_from_a_stranger(self):
        ours, own, other = WRONG_GAME["same cities"]
        own, other = _game("own", *own), _game("other", *other)
        assert select_espn_candidate([other], *ours, KICKOFF) == (None, None)
        assert select_espn_candidate([other, own], *ours, KICKOFF) == (KICKOFF, "own")

    def test_the_live_chance_of_a_baseball_game(self):
        """MLB's list pairs a game by both names, and both cities agree here."""
        ours = names_row("Los Angeles Dodgers", "New York Mets")

        def theirs(home, away):
            return SimpleNamespace(home_team=home, away_team=away, game_datetime=None)

        other = theirs("Los Angeles Angels", "New York Yankees")
        own = theirs("Los Angeles Dodgers", "New York Mets")
        turned = theirs("New York Mets", "Los Angeles Dodgers")
        assert _match_mlb_game_to_event(other, [ours], {})[0] is None
        assert _match_mlb_game_to_event(own, [ours], {}) == (ours, False)
        assert _match_mlb_game_to_event(turned, [ours], {}) == (ours, True)
        assert is_same_team("ny mets", "new york mets")
        assert not is_same_team("new york mets", "new york yankees")

    def test_each_price_stays_with_its_team_when_two_clubs_share_a_city(self):
        """The feed lists the sides the other way round, in its own short names."""
        feed = {"home_team": "LA Clippers", "away_team": "LA Lakers"}
        turned = _orient_feed_to_row(feed, "Los Angeles Lakers", "Los Angeles Clippers")
        assert (turned["home_team"], turned["away_team"]) == (
            "LA Lakers",
            "LA Clippers",
        )
        same = _orient_feed_to_row(feed, "Los Angeles Clippers", "Los Angeles Lakers")
        assert same == feed

    async def _claim(self):
        """ESPN's Yankees at Angels asks the registry which of our rows it is."""
        row = names_row(*WRONG_GAME["same cities"][0])
        return row, await claim(row, "Los Angeles Angels", "New York Yankees")

    @pytest.mark.asyncio
    async def test_the_registry_makes_its_own_row_for_a_stranger(self):
        row, (event, created) = await self._claim()
        assert created and event is not row
        assert (row.espn_id, row.home_team_name) == (None, "Los Angeles Dodgers")

    @pytest.mark.asyncio
    async def test_the_registry_joined_ours_before(self, rule_off):
        row, (event, created) = await self._claim()
        assert not created and event is row


def names_row(home, away):
    from app.models import Event

    return Event(
        id=1,
        sport_id=1,
        status="live",
        commence_time=KICKOFF,
        commence_time_source="polymarket",
        home_team_name=home,
        away_team_name=away,
    )


async def claim(row, home, away):
    from app.services import event_registry as registry

    registry._sport_id_cache.clear()
    return await registry.find_or_create_event(
        _FakeRegistrySession(structured_candidates=[row]),
        registry.EventIdentity(
            sport_key="baseball_mlb",
            home_team_name=home,
            away_team_name=away,
            commence_time=KICKOFF,
            claim=registry.EventClaim("espn", "other", schedule_derived=True),
            commence_time_source="espn",
            status="live",
        ),
    )


#: The 17 wrong yeses measured on the issue (2026-08-20), in its order.
MEASURED_17 = [
    ("New York Mets", "New York Yankees"),
    ("New York Giants", "New York Jets"),
    ("Los Angeles Lakers", "Los Angeles Clippers"),
    ("Los Angeles Dodgers", "Los Angeles Angels"),
    ("Chicago Bears", "Chicago Bulls"),
    ("San Francisco Giants", "San Francisco 49ers"),
    ("Kansas City Chiefs", "Kansas City Royals"),
    ("Manchester United", "Manchester City"),
    ("Real Madrid", "Real Sociedad"),
    ("Atletico Madrid", "Real Madrid"),
    ("North Carolina State", "North Carolina"),
    ("Miami Heat", "Miami Marlins"),
    ("Miami (OH)", "Miami (FL)"),
    ("Texas Rangers", "Texas Longhorns"),
    ("Washington Nationals", "Washington Commanders"),
    ("St. Louis Cardinals", "St. Louis Blues"),
    ("Tampa Bay Rays", "Tampa Bay Buccaneers"),
]

#: One team under two names, each close to something the rule refuses.
ONE_TEAM = [
    ("Man City", "Manchester City"),
    ("Sheff United", "Sheffield United"),
    ("D.C. United", "DC United"),
    ("Borussia M'gladbach", "Borussia Monchengladbach"),
    ("Hertha BSC", "Hertha Berlin"),
    ("Sporting CP", "Sporting Lisbon"),
    ("Red Bull New York", "New York Red Bulls"),
    ("Portland Blazers", "Portland Trail Blazers"),
    ("Vegas Knights", "Vegas Golden Knights"),
    ("Miss. State", "Mississippi State"),
    ("Kansas St Wildcats", "Kansas State"),
    ("App State Mountaineers", "Appalachian State Mountaineers"),
    ("NC State Wolfpack", "North Carolina State Wolfpack"),
    ("UConn Huskies", "Connecticut Huskies"),
    ("UMass Minutemen", "Massachusetts Minutemen"),
    ("OK State Cowboys", "Oklahoma State Cowboys"),
    ("UT Martin Skyhawks", "Tennessee-Martin Skyhawks"),
    ("VU of Lynchburg Dragons", "Virginia Lynchburg Dragons"),
    ("Oklahoma State Cowboys", "Oklahoma State Cowgirls"),
    ("Louisiana Tech Bulldogs", "Louisiana Tech Lady Techsters"),
    ("George Washington Colonials", "George Washington Revolutionaries"),
    ("Sergei Pavlovich", "Sergey Pavlovich"),
    ("Central Stags", "Central Districts"),
    ("atletico mg", "Atletico Mineiro"),
]


@pytest.mark.parametrize("a, b", MEASURED_17)
def test_the_measured_wrong_yeses_are_refused(a, b):
    assert names_match(a, b), "it finds candidates, and that has not changed"
    assert not names_match_one_team(a, b)
    assert not names_match_one_team(b, a)


@pytest.mark.parametrize("a, b", ALL_PROTECTED)
def test_the_protected_aliases_still_match(a, b):
    assert names_match_one_team(a, b)
    assert names_match_one_team(b, a)


@pytest.mark.parametrize("bare, one, two", Contradiction.CONTESTED)
def test_a_cut_off_name_is_not_proof_of_two_teams(bare, one, two):
    assert names_match_one_team(bare, one)
    assert names_match_one_team(bare, two)


@pytest.mark.parametrize("a, b", ONE_TEAM)
def test_one_team_under_two_names_is_not_refused(a, b):
    assert not two_teams_by_their_own_words(a, b)
    assert not two_teams_by_their_own_words(b, a)


@pytest.mark.parametrize(
    "a, b", [("Bristol Rovers", "Tranmere Rovers"), ("Crawley Town", "Swindon Town")]
)
def test_a_shared_club_word_is_left_to_the_league_two_rule(a, b):
    """#8810 pins that a lone rival is still taken; this rule does not change that."""
    assert names_match_one_team(a, b)


@pytest.mark.parametrize("a, b", [("", "New York Mets"), (None, "New York Mets")])
def test_a_missing_name_proves_nothing(a, b):
    assert not two_teams_by_their_own_words(a, b)


def test_every_name_production_held_paired_within_its_sport():
    """The four big leagues lose exactly these pairs, and tennis loses none."""
    path = Path(__file__).parent / "fixtures"
    path /= "authority_team_name_corpus_20260903.json.gz"
    corpus = json.loads(gzip.decompress(path.read_bytes()))

    def refused(sport):
        return {
            tuple(sorted(pair))
            for pair in combinations(corpus[sport], 2)
            if two_teams_by_their_own_words(*pair) and names_match(*pair)
        }

    assert refused("americanfootball_nfl") == {
        ("Los Angeles Chargers", "Los Angeles Rams"),
        ("New York Giants", "New York Jets"),
    }
    assert refused("baseball_mlb") == {
        ("Los Angeles Angels", "Los Angeles Dodgers"),
        ("New York Mets", "New York Yankees"),
    }
    assert refused("basketball_nba") == {
        ("Los Angeles Clippers", "Los Angeles Lakers"),
        ("New Orleans", "New York"),
    }
    assert refused("icehockey_nhl") == {
        ("New Jersey", "New York I"),
        ("New Jersey", "New York R"),
        ("New York Islanders", "New York Rangers"),
    }
    assert refused("tennis_wta") == set()


class TestStIsSaintAtTheFrontOfAName:
    """#2318: "St." is State only after a school's name."""

    @pytest.mark.parametrize(
        "saint, state",
        [
            ("St. Louis", "Louisiana State"),
            ("St. John's", "Ohio State"),
            ("St Bonaventure", "Penn State"),
            ("St. Cloud State", "Bemidji State"),
        ],
    )
    def test_a_saint_is_not_a_state(self, saint, state):
        assert not names_match(saint, state)

    @pytest.mark.parametrize(
        "a, b",
        [
            ("St. Louis", "St. Louis Cardinals"),
            ("St Louis Blues", "St. Louis Blues"),
            ("Saint Louis Billikens", "St. Louis Billikens"),
            ("Mt. St. Mary's", "Mount St. Mary's Mountaineers"),
            ("FC St. Pauli", "St. Pauli"),
            ("St Gallen", "FC St. Gallen"),
            ("Ohio St.", "Ohio State Buckeyes"),
            ("Kansas St Wildcats", "Kansas State"),
        ],
    )
    def test_both_kinds_still_find_their_own(self, a, b):
        assert names_match(a, b)
        assert names_match_one_team(a, b)
