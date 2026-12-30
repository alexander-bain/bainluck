"""#14432: a second copy of a game keeps its own start, and opens the real game.

Two of our rows are one ESPN game; only one may hold ESPN's id. The other used to be
refused the id and written to anyway: the pre-game pass gave it the held game's start,
the live pass (which never saw a held game) gave it the next look-alike's start hours
later, and the two took turns all day. It ended with no result, and its start, now
marked as ESPN's, also hid it from the rule that opens the real game.

The names are made up; "X State" is the shape that matters, because the recall matcher
says every "State" is every other "State". Both passes run for real over SQLite.
"""

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.models import (
    Base, ESPNSnapshot, Event, ScoreSnapshot, Sport, Team, WinProbSnapshot,
)
from app.services.anchor_channel import is_drain_candidate_row
from app.services.espn_api import ESPNEvent, ESPNTeam
from app.tasks import espn_sync
from app.utils import espn_helpers

from tests.test_market_born_duplicate_reads_as_canonical_q050 import (
    CANONICAL,
    GHOST,
    _connect,
    _plant_specimen,
    _resolve,
)
from tests.test_start_time_follows_the_registry_ranking_8653 import (
    _AsyncShim,
    _utc_on_load,
)

WOMENS = "basketball_wncaab"
MLB = "baseball_mlb"
VENUE = "polymarket_venue"
HOUR = timedelta(hours=1)


def _now():
    # Truncated, never branched on (gotcha #44).
    return datetime.now(timezone.utc).replace(second=0, microsecond=0)


def _team(school, mascot):
    return ESPNTeam(
        espn_id=f"t-{school}", name=mascot, abbreviation=school[:3].upper(),
        display_name=f"{school} {mascot}", short_name=school, nickname=mascot,
        primary_color=None, secondary_color=None, logo_url=None, logo_url_dark=None,
        record=None, location=school,
    )


ALDER, BIRCH = _team("Alder State", "Bears"), _team("Birch State", "Foxes")
CEDAR, DOGWOOD = _team("Cedar State", "Owls"), _team("Dogwood State", "Hawks")
ELM, FIR = _team("Elm State", "Rams"), _team("Fir State", "Lions")


def _game(espn_id, home, away, start, status="scheduled", score=None):
    return ESPNEvent(
        espn_id=espn_id, name="", short_name="", date=start, status=status,
        status_detail="", period=None, clock=None, home_team=home, away_team=away,
        home_score=score, away_score=score, venue=None, broadcasts=[],
        home_win_probability=None,
    )


class _World:
    """One sport's rows in SQLite, and ESPN's board for the day."""

    def __init__(self, sport_key, board):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine, tables=[
            m.__table__ for m in (
                Event, Sport, Team, ScoreSnapshot, ESPNSnapshot, WinProbSnapshot,
            )
        ])
        self.db = Session(engine, expire_on_commit=False)
        _utc_on_load(self.db)
        self.sport = Sport(key=sport_key, name=sport_key)
        self.db.add(self.sport)
        self.db.flush()
        self.board = board
        self.stats = defaultdict(int, errors=[])

    def row(self, home, away, start, **fields):
        fields.setdefault("status", "scheduled")
        fields.setdefault("commence_time_source", VENUE)
        event = Event(
            sport_id=self.sport.id, home_team_name=home, away_team_name=away,
            commence_time=start, win_probability_sources={}, **fields,
        )
        self.db.add(event)
        self.db.commit()
        return event.id

    def run(self, coroutine):
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(coroutine)
        finally:
            loop.close()
        self.db.commit()
        self.db.expunge_all()

    def pregame_pass(self):
        self.run(espn_helpers.sync_scheduled_events(
            _AsyncShim(self.db), self.sport.key, self.board, self.stats,
        ))

    def live_pass(self):
        async def none(*_a, **_k):
            return None

        now = datetime.now(timezone.utc)
        self.run(espn_sync._process_live_sport(
            _AsyncShim(self.db), self.sport.key, self.board, self.stats,
            now - 6 * HOUR, now - 5 * HOUR,
            espn_sync.espn_names_match, none, none,
            espn_helpers.match_event_to_espn,
            espn_helpers.update_event_fields_from_espn,
            none, none, none, observed_at=now,
        ))

    def get(self, event_id):
        return self.db.execute(select(Event).where(Event.id == event_id)).scalar_one()

    def facts(self, event_id):
        e = self.get(event_id)
        return e.commence_time, e.commence_time_source, e.status, e.espn_id


@pytest.fixture(autouse=True)
def _no_team_writes(monkeypatch):
    async def none(*_a, **_k):
        return None

    monkeypatch.setattr(espn_helpers, "upsert_team", none)
    monkeypatch.setattr(espn_helpers, "register_espn_team_identities", none)


class TestTheSecondCopyIsLeftAlone:
    def test_both_jobs_run_three_times_and_its_start_never_moves(self):
        start = _now() - HOUR / 2
        world = _World(WOMENS, [
            _game("E1", ALDER, BIRCH, start, status="in", score=20),
            _game("E2", CEDAR, DOGWOOD, start + 5 * HOUR),
            _game("E3", ELM, FIR, start + 5.5 * HOUR),
        ])
        real = world.row(
            "Alder State Bears", "Birch State Foxes", start,
            espn_id="E1", status="live", commence_time_source="espn",
        )
        copy = world.row("Alder State", "Birch State", start)
        before = world.facts(copy)
        for _ in range(3):
            world.live_pass()
            assert world.facts(copy) == before
            world.pregame_pass()
            assert world.facts(copy) == before
        assert world.get(copy).home_score is None
        assert world.stats["scheduled_second_copies"] == 3
        # The control: the row that IS the game goes on hearing from ESPN.
        assert world.get(real).home_score == 20

    def test_a_copy_due_before_the_real_row_does_not_take_its_start(self):
        # The venue said ten minutes ago; ESPN says in twenty. The live pass has not
        # loaded the real row yet, so the game looks free to it.
        now = _now()
        world = _World(WOMENS, [_game("E1", ALDER, BIRCH, now + HOUR / 3)])
        world.row(
            "Alder State Bears", "Birch State Foxes", now + HOUR / 3,
            espn_id="E1", commence_time_source="espn",
        )
        copy = world.row("Alder State", "Birch State", now - HOUR / 6)
        before = world.facts(copy)
        world.live_pass()
        world.pregame_pass()
        assert world.facts(copy) == before
        assert world.stats["live_second_copies"] == 1

    @pytest.mark.parametrize("days_away, status", [(1, "scheduled"), (0, "voided")])
    def test_a_wrongly_kept_id_does_not_starve_the_real_game(self, days_away, status):
        # #1947's class: the holder is another day's game, or a row already retired.
        start = _now() + 6 * HOUR
        world = _World(WOMENS, [_game("E1", ALDER, BIRCH, start)])
        world.row(
            "Alder State Bears", "Birch State Foxes", start + days_away * 24 * HOUR,
            espn_id="E1", status=status, commence_time_source="statpal_authority",
        )
        real = world.row("Alder State", "Birch State", start - HOUR)
        world.pregame_pass()
        assert world.facts(real) == (start, "espn", "scheduled", None)


class TestADoubleheaderStillGetsItsTwoGames:
    @pytest.mark.parametrize("listed", ["first game first", "second game first"])
    def test_before_the_games(self, listed):
        first, second = _now() + 2 * HOUR, _now() + 7 * HOUR
        board = [_game("G1", ALDER, BIRCH, first), _game("G2", ALDER, BIRCH, second)]
        world = _World(MLB, board if listed == "first game first" else board[::-1])
        one = world.row("Alder State Bears", "Birch State Foxes", first)
        two = world.row("Alder State Bears", "Birch State Foxes", second)
        for _ in range(2):
            world.pregame_pass()
        assert (world.get(one).espn_id, world.get(two).espn_id) == ("G1", "G2")
        assert (world.get(one).commence_time, world.get(two).commence_time) == (first, second)

    def _match(self, sport_key, minutes_after_first=30):
        first = _now() - 2 * HOUR
        free = _game("G2", ALDER, BIRCH, first + 2 * HOUR)
        world = _World(sport_key, [_game("G1", ALDER, BIRCH, first), free])
        row = world.get(world.row(
            "Alder State", "Birch State", first + timedelta(minutes=minutes_after_first)
        ))
        assert row.sport.key == sport_key
        matched, _ = espn_helpers.match_event_to_espn(
            row, world.board, {}, {"G1"}, espn_sync.espn_names_match
        )
        return matched, free

    def test_a_baseball_row_waiting_on_game_two_is_still_given_game_two(self):
        matched, free = self._match(MLB)
        assert matched is free

    def test_the_same_numbers_in_basketball_are_a_second_copy(self):
        matched, _ = self._match(WOMENS)
        assert matched is None

    def test_a_row_nearer_the_free_game_still_gets_it(self):
        matched, free = self._match(WOMENS, minutes_after_first=90)
        assert matched is free


def test_a_held_look_alike_does_not_cost_a_row_its_own_game():
    """The held game starts nearer, but only the free one names both our teams."""
    start = _now()
    own = _game("E1", ALDER, BIRCH, start + HOUR / 4)
    world = _World(WOMENS, [_game("E2", CEDAR, DOGWOOD, start), own])
    row = world.get(world.row("Alder State", "Birch State", start))
    assert row.sport.key == WOMENS
    matched, _ = espn_helpers.match_event_to_espn(
        row, world.board, {}, {"E2"}, espn_sync.espn_names_match
    )
    assert matched is own


class TestTheCopyOpensTheRealGame:
    """The reader rule, over the resolver's own SQL (the q050 harness)."""

    KALSHI = ["provenance:source:kalshi", "provenance:unanchored"]

    def _ask(self, *, tags=KALSHI, own_market=False, **ids):
        conn = _connect()
        _plant_specimen(conn, ghost_provenance="espn")
        ids = {k: ids.get(k) for k in ("espn_id", "external_id", "statpal_fixture_id")}
        conn.execute(
            "UPDATE events SET event_tags = ?, espn_id = ?, external_id = ?, "
            "statpal_fixture_id = ? WHERE id = ?",
            (json.dumps(tags) if tags is not None else None, *ids.values(), GHOST),
        )
        if own_market:
            conn.execute(
                "INSERT INTO futures_markets (source, external_id, event_id) "
                "VALUES ('kalshi', 'KXATPSETWINNER-26AUG30VALMON-1', ?)", (GHOST,),
            )
        conn.commit()
        gate = is_drain_candidate_row(
            commence_time_source="espn", home_score=None, away_score=None,
            completed_at=None, event_tags=tags, **ids,
        )
        return gate, _resolve(conn)

    @pytest.mark.parametrize("venue", ["kalshi", "polymarket"])
    def test_a_venue_made_copy_whose_start_espn_rewrote(self, venue):
        assert self._ask(tags=[f"provenance:source:{venue}"]) == (True, CANONICAL)

    @pytest.mark.parametrize("held", ["espn_id", "external_id", "statpal_fixture_id"])
    def test_a_row_a_schedule_named_is_a_fixture(self, held):
        assert self._ask(**{held: "77"}) == (False, None)

    @pytest.mark.parametrize("tags", [None, [], ["provenance:source:espn"]])
    def test_a_row_no_venue_made_is_a_fixture(self, tags):
        assert self._ask(tags=tags) == (False, None)

    def test_a_copy_that_still_holds_its_own_market_is_never_redirected(self):
        gate, served = self._ask(own_market=True)
        assert gate and served is None

    def test_a_caller_that_does_not_say_where_the_row_came_from_gets_a_no(self):
        assert not is_drain_candidate_row(
            commence_time_source="espn", home_score=None, away_score=None,
        )
