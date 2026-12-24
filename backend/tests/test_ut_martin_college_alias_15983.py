"""Guard: UT Martin Skyhawks / Tenn-Martin Skyhawks is one game in matching and display (#15983).

Call 449: ESPN lists ``UT Martin Skyhawks`` while The Odds API lists
``Tenn-Martin Skyhawks``. Schedule Sentinel already folds ``ut martin`` ->
``tenn martin`` (#12083), but ``name_normalization._CLUB_NAME_ALIASES`` and
``venue_club_spellings.VENUE_CLUB_SPELLINGS`` lacked the whole-name entry, so:

* anchored ESPN Step 3 matching (``event_registry._structured_matches``) could
  not join onto an existing Odds API row, and
* display-side twin folding (``fold_twin_events``) kept both rows visible.

Ruling 048 stays unchanged: an unanchored claim (``schedule_derived=False``)
still skips Step 3 inside ``event_registry._find_existing``.

All fixtures use invented IDs and a past date (2025-12-16 23:30Z).
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services import event_registry
from app.services.event_registry import EventClaim, EventIdentity
from app.tasks.espn_sync import espn_team_matches
from app.utils import event_twin_fold, name_normalization
from app.utils.event_twin_fold import fold_twin_events
from app.utils.name_normalization import names_match

TIP_OFF = datetime(2025, 12, 16, 23, 30, tzinfo=timezone.utc)

NCAAB = "basketball_ncaab"
WNCAAB = "basketball_wncaab"

HOME_TEAM = "Penn State Nittany Lions"
ESPN_UTM = "UT Martin Skyhawks"
ODDS_UTM = "Tenn-Martin Skyhawks"


class _Sport:
    def __init__(self, sport_id: int, key: str):
        self.id = sport_id
        self.key = key


class _Row:
    """Minimal subset of ``Event`` read by ``_structured_matches`` and ``fold_twin_events``."""

    def __init__(
        self,
        event_id: int,
        *,
        sport_key: str,
        home: str,
        away: str,
        commence_time: datetime,
        espn_id: str | None = None,
        external_id: str | None = None,
        sources: dict | None = None,
        status: str = "scheduled",
    ):
        self.id = event_id
        self.sport_id = {NCAAB: 8201, WNCAAB: 8202}[sport_key]
        self.sport = _Sport(self.sport_id, sport_key)
        self.home_team_name = home
        self.away_team_name = away
        self.commence_time = commence_time
        self.home_score = None
        self.away_score = None
        self.espn_id = espn_id
        self.statpal_fixture_id = None
        self.external_id = external_id
        self.win_probability_sources = dict(sources or {})
        self.event_tags: list[str] = []
        self.status = status
        self.opening_home_probability = None
        self.opening_away_probability = None


class _StubResult:
    def __init__(self, rows: list):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _StubSession:
    def __init__(self, rows: list):
        self._rows = rows
        self.execute_calls = 0

    async def execute(self, _stmt):
        self.execute_calls += 1
        # First call in _structured_matches is pg_advisory_xact_lock; second selects candidates.
        if self.execute_calls == 1:
            return _StubResult([])
        return _StubResult(self._rows)


def _espn_ut_martin_team():
    return SimpleNamespace(
        display_name=ESPN_UTM,
        short_name="UT Martin",
        name="Skyhawks",
        location="UT Martin",
        abbreviation="UTM",
        espn_id="2630",
    )


def _pair(
    *,
    home_a: str = HOME_TEAM,
    away_a: str = ESPN_UTM,
    sport_a: str = NCAAB,
    start_a: datetime = TIP_OFF,
    home_b: str = HOME_TEAM,
    away_b: str = ODDS_UTM,
    sport_b: str = NCAAB,
    start_b: datetime = TIP_OFF,
):
    espn_row = _Row(
        9001,
        sport_key=sport_a,
        home=home_a,
        away=away_a,
        commence_time=start_a,
        espn_id="espn-fake-9001",
        sources={"espn": {"home_prob": 0.85}},
    )
    odds_row = _Row(
        9002,
        sport_key=sport_b,
        home=home_b,
        away=away_b,
        commence_time=start_b,
        external_id="odds-fake-9002",
        sources={"betting": {"home_prob": 0.84}},
    )
    return espn_row, odds_row


class TestMatching:
    def test_names_match_both_directions(self):
        assert names_match(ODDS_UTM, ESPN_UTM) is True
        assert names_match(ESPN_UTM, ODDS_UTM) is True

    def test_espn_team_matches_odds_spelling(self):
        assert espn_team_matches([ODDS_UTM], _espn_ut_martin_team()) is True

    def test_without_alias_names_match_is_false(self, monkeypatch):
        without = {
            k: v
            for k, v in name_normalization._CLUB_NAME_ALIASES.items()
            if k != "ut martin skyhawks"
        }
        monkeypatch.setattr(name_normalization, "_CLUB_NAME_ALIASES", without)
        assert names_match(ODDS_UTM, ESPN_UTM) is False
        assert names_match(ESPN_UTM, ODDS_UTM) is False


class TestArrivalOrdersAndRuling048:
    @pytest.mark.asyncio
    async def test_odds_first_then_anchored_espn_matches_one_row(self):
        _espn_row, odds_row = _pair()
        session = _StubSession([odds_row])
        claim = EventClaim("espn", "espn-fake-9001", schedule_derived=True)

        matches = await event_registry._structured_matches(
            session,
            odds_row.sport_id,
            HOME_TEAM,
            ESPN_UTM,
            TIP_OFF,
            claim=claim,
            same_game_only=True,
        )

        assert [m.id for m in matches] == [odds_row.id]

    @pytest.mark.asyncio
    async def test_espn_first_then_unanchored_odds_preserves_ruling_048(self, monkeypatch):
        called = False

        async def _no_step1(*_args, **_kwargs):
            return None

        async def _no_step2(*_args, **_kwargs):
            return None

        async def _should_not_run(*_args, **_kwargs):
            nonlocal called
            called = True
            return []

        monkeypatch.setattr(event_registry, "_find_by_source_id", _no_step1)
        monkeypatch.setattr(event_registry, "_find_by_anchor", _no_step2)
        monkeypatch.setattr(event_registry, "_structured_matches", _should_not_run)

        identity = EventIdentity(
            sport_key=NCAAB,
            home_team_name=HOME_TEAM,
            away_team_name=ODDS_UTM,
            commence_time=TIP_OFF,
            claim=EventClaim("odds_api", "odds-fake-9002", schedule_derived=False),
        )
        found, also_matched = await event_registry._find_existing(
            session=_StubSession([]),
            identity=identity,
            sport_id=8201,
        )

        assert found is None
        assert also_matched == []
        assert called is False

    @pytest.mark.parametrize("espn_first", [True, False])
    def test_display_fold_collapses_both_orders_and_merges_sources(self, espn_first: bool):
        espn_row, odds_row = _pair()
        rows = [espn_row, odds_row] if espn_first else [odds_row, espn_row]

        result = fold_twin_events(rows)

        assert len(result.events) == 1
        assert len(result.dropped_ids) == 1
        survivor_id = result.events[0].id
        merged = result.merged_sources[survivor_id]
        assert "espn" in merged
        assert "betting" in merged

    def test_without_venue_table_display_fold_leaves_two_games(self, monkeypatch):
        monkeypatch.setattr(event_twin_fold, "_VENUE_SQUASHED", {})
        espn_row, odds_row = _pair()

        result = fold_twin_events([espn_row, odds_row])

        assert sorted(e.id for e in result.events) == [9001, 9002]
        assert result.dropped_ids == []


class TestDistinctEntitiesStaySeparate:
    @pytest.mark.parametrize(
        "other_school",
        [
            "Tennessee Volunteers",
            "UT Arlington Mavericks",
            "Tennessee Tech Golden Eagles",
            "Middle Tennessee Blue Raiders",
            "Martin Methodist RedHawks",
        ],
    )
    def test_distinct_schools_do_not_match_or_fold(self, other_school: str):
        assert names_match(ESPN_UTM, other_school) is False
        assert names_match(ODDS_UTM, other_school) is False

        espn_row, other_row = _pair(away_b=other_school)
        result = fold_twin_events([espn_row, other_row])

        assert sorted(e.id for e in result.events) == [9001, 9002]
        assert result.dropped_ids == []

    def test_distinct_opponents_stay_two_games(self):
        espn_row, odds_row = _pair(home_b="Ohio State Buckeyes")

        result = fold_twin_events([espn_row, odds_row])

        assert sorted(e.id for e in result.events) == [9001, 9002]
        assert result.dropped_ids == []

    def test_distinct_competitions_stay_two_games(self):
        espn_row, odds_row = _pair(sport_b=WNCAAB)

        result = fold_twin_events([espn_row, odds_row])

        assert sorted(e.id for e in result.events) == [9001, 9002]
        assert result.dropped_ids == []

    @pytest.mark.parametrize(
        "delta",
        [
            timedelta(days=1),
            timedelta(hours=-5, minutes=-30),
        ],
    )
    def test_distinct_start_times_stay_two_games(self, delta: timedelta):
        espn_row, odds_row = _pair(start_b=TIP_OFF + delta)

        result = fold_twin_events([espn_row, odds_row])

        assert sorted(e.id for e in result.events) == [9001, 9002]
        assert result.dropped_ids == []
