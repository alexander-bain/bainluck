"""#16536 — a playoff game is on our lists once, with the two teams that play it.

On Dec 23, 2026 each College Football Playoff quarterfinal stood on the list three
times: with the team that won the round before, with the team it beat (at an old
71% or 84%), and with "TBD".

The first class runs the rule on made-up teams, with everything it must leave alone.
The second reads a small database through the route that serves the list.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models import Event, FuturesMarket, Sport
from app.services import unplayable_listings as rule
from app.services.same_instant_refutation import same_instant_refuted_on_page
from app.services.unplayable_listings import Game, unplayable
from tests.test_golf_finished_winner_from_readings import _AsyncShim, _sqlite_session

NOW = datetime(2031, 12, 23, 22, tzinfo=timezone.utc)
FIRST_ROUND, QUARTER = NOW - timedelta(days=4), NOW + timedelta(days=9)
HARBOR, MILL, STONE, PINE = 1, 2, 3, 4  # Harbor waits; Mill beat Stone
NAMES = {HARBOR: "Harbor Gulls", MILL: "Mill City Foxes", STONE: "Stone Bay Rams"}
FOOTBALL, ICE = 10, 20


def game(gid, away, home, start, *, score=None, status=None, sport=FOOTBALL, **more):
    away_score, home_score = score or (None, None)
    return Game(
        id=gid,
        sport_id=sport,
        start=start,
        status=status or ("completed" if score else "scheduled"),
        home=home,
        away=away,
        home_name=NAMES.get(home, "TBD" if home is None else f"Team {home}"),
        away_name=NAMES.get(away, "TBD" if away is None else f"Team {away}"),
        home_score=home_score,
        away_score=away_score,
        **more,
    )


DECIDED = game(100, STONE, MILL, FIRST_ROUND, score=(24, 27))
REAL = game(1, MILL, HARBOR, QUARTER)
GONE = game(2, STONE, HARBOR, QUARTER)
STAND_IN = game(3, None, HARBOR, QUARTER)


def left_out(*games):
    return unplayable(games, games)


class TestTheRule:
    def test_the_team_that_lost_and_the_stand_in_leave_the_list(self):
        assert left_out(DECIDED, REAL, GONE, STAND_IN) == {2: (1, 100), 3: (1, 1)}

    def test_it_does_not_matter_who_is_at_home_or_what_row_came_first(self):
        real = game(9, HARBOR, MILL, QUARTER)
        gone = game(8, HARBOR, STONE, QUARTER + timedelta(minutes=30))
        assert left_out(gone, DECIDED, real) == {8: (9, 100)}

    def test_before_the_round_is_played_everything_stays(self):
        waiting = game(100, STONE, MILL, NOW + timedelta(hours=3))
        assert left_out(waiting, REAL, GONE, STAND_IN) == {}

    def test_the_newest_meeting_counts(self):
        """Stone won in September of a season that Mill has the last word in."""
        early = game(99, STONE, MILL, FIRST_ROUND - timedelta(days=9), score=(30, 3))
        assert left_out(early, DECIDED, REAL, GONE) == {2: (1, 100)}
        still_to_play = game(101, STONE, MILL, NOW + timedelta(days=2))
        assert left_out(early, DECIDED, still_to_play, REAL, GONE) == {}

    def test_a_result_from_another_part_of_the_season_says_nothing(self):
        long_ago = DECIDED._replace(start=QUARTER - timedelta(days=22))
        assert left_out(long_ago, REAL, GONE) == {}

    def test_a_team_that_lost_as_well_may_meet_the_other_loser(self):
        """The consolation games of a college tournament."""
        harbor_lost = game(
            102, PINE, HARBOR, FIRST_ROUND + timedelta(hours=3), score=(70, 61)
        )
        assert left_out(DECIDED, harbor_lost, REAL, GONE) == {}

    def test_two_games_at_different_hours_are_two_games(self):
        later = GONE._replace(start=QUARTER + timedelta(hours=3))
        assert left_out(DECIDED, REAL, later) == {}

    @pytest.mark.parametrize(
        "listing",
        [
            GONE._replace(espn_id="4018"),
            GONE._replace(status="live"),
            GONE._replace(status="completed", home_score=3, away_score=7),
        ],
        ids=["ESPN holds it", "live", "played"],
    )
    def test_a_row_with_better_evidence_is_never_judged(self, listing):
        assert 2 not in left_out(DECIDED, REAL, listing)

    def test_a_draw_or_a_game_without_a_score_settles_nothing(self):
        drawn = DECIDED._replace(home_score=24, away_score=24)
        unknown = DECIDED._replace(home_score=None, away_score=None)
        assert left_out(drawn, REAL, GONE) == left_out(unknown, REAL, GONE) == {}

    def test_after_the_game_its_two_shadows_stay_away(self):
        """The real game is over; the other two never started."""
        played = REAL._replace(status="completed", home_score=20, away_score=17)
        shadow = GONE._replace(status="suspended")
        assert set(left_out(DECIDED, played, shadow, STAND_IN)) == {2, 3}

    def test_a_stand_in_stays_while_two_named_games_are_possible(self):
        assert left_out(REAL, GONE, STAND_IN) == {}
        assert left_out(REAL, STAND_IN) == {3: (1, 1)}
        assert left_out(STAND_IN) == {}

    def test_other_leagues_do_not_mix(self):
        assert left_out(DECIDED._replace(sport_id=ICE), REAL, GONE) == {}
        assert left_out(DECIDED, REAL._replace(sport_id=ICE), GONE) == {}


# ---------------------------------------------------------------------------
# Through the database and the pages
# ---------------------------------------------------------------------------


class _Db(_AsyncShim):
    """The golf tests' small database, counting what is asked of it."""

    def __init__(self, session):
        super().__init__(session)
        self.session, self.calls = session, 0

    async def execute(self, statement, params=None):
        self.calls += 1
        return await super().execute(statement, params)


@pytest.fixture
def db():
    session = _sqlite_session()
    session.add_all(
        [
            Sport(id=FOOTBALL, key="americanfootball_ncaaf", name="College football"),
            Sport(id=ICE, key="icehockey_nhl", name="Ice hockey"),
        ]
    )
    session.commit()
    rule.clear_unplayable_listings()
    yield _Db(session)
    rule.clear_unplayable_listings()
    session.close()


def store(db, *games):
    for g in games:
        db.session.add(
            Event(
                id=g.id,
                sport_id=g.sport_id,
                external_id=f"ext-{g.id}",
                home_team_id=g.home,
                away_team_id=g.away,
                home_team_name=g.home_name,
                away_team_name=g.away_name,
                commence_time=g.start,
                status=g.status,
                home_score=g.home_score,
                away_score=g.away_score,
                espn_id=g.espn_id,
            )
        )
    db.session.commit()


def page(db):
    rows = select(Event).options(selectinload(Event.sport)).order_by(Event.id)
    return list(db.session.execute(rows).scalars())


def ids(events):
    return [e.id for e in events]


class TestThePages:
    async def test_the_page_keeps_the_game_that_is_played(self, db):
        store(db, DECIDED, REAL, GONE, STAND_IN)
        rows = page(db)
        assert await rule.unplayable_on_page(db, rows, NOW) == {2: (1, 100), 3: (1, 1)}
        # Its team's own page holds only the listing: the sibling is not needed there.
        alone = [e for e in rows if e.id == 2]
        assert set(await rule.unplayable_on_page(db, alone, NOW)) == {2}

    async def test_one_read_serves_many_pages(self, db):
        store(db, DECIDED, REAL, GONE)
        rows = page(db)
        for _ in range(5):
            await rule.unplayable_on_page(db, rows, NOW)
        assert db.calls == 2

    async def test_while_one_page_reads_again_the_others_use_the_last_answer(
        self, db, monkeypatch
    ):
        store(db, DECIDED, REAL, GONE)
        rows = page(db)
        await rule.unplayable_on_page(db, rows, NOW)
        reads, go_on = [], asyncio.Event()

        async def _slow(*_args):
            reads.append(1)
            await go_on.wait()
            return {}

        monkeypatch.setattr(rule, "_read", _slow)
        monkeypatch.setattr(rule, "_kept", (0.0, rule._kept[1]))
        first = asyncio.create_task(rule.unplayable_on_page(db, rows, NOW))
        await asyncio.sleep(0)
        assert set(await rule.unplayable_on_page(db, rows, NOW)) == {2}
        go_on.set()
        assert await first == {} and reads == [1]

    async def test_a_page_without_such_a_row_asks_nothing(self, db):
        store(
            db,
            DECIDED,
            game(5, MILL, HARBOR, QUARTER, sport=ICE),
            game(6, STONE, HARBOR, QUARTER, sport=ICE),
        )
        assert await rule.unplayable_on_page(db, page(db), NOW) == {}
        assert db.calls == 0

    async def test_a_stand_in_with_markets_stays(self, db):
        store(db, DECIDED, REAL, GONE, STAND_IN)
        db.session.add(
            FuturesMarket(
                id=7,
                event_id=3,
                source="kalshi",
                external_id="K7",
                name="Who wins?",
                category="sports",
                status="open",
            )
        )
        db.session.commit()
        assert set(await rule.unplayable_on_page(db, page(db), NOW)) == {2}

    async def test_the_four_pages_that_drop_refuted_listings_drop_these(self, db):
        store(db, DECIDED, REAL, GONE, STAND_IN)
        gone = await same_instant_refuted_on_page(db, page(db), NOW)
        assert set(gone) == {2, 3}

    async def test_a_failed_check_serves_the_page(self, db, monkeypatch):
        store(db, DECIDED, REAL, GONE)
        rows = page(db)

        async def _broken(*_args):
            raise RuntimeError("no database")

        monkeypatch.setattr(rule, "_read", _broken)
        monkeypatch.setattr(rule, "datetime", _Clock)
        assert ids(await rule.without_unplayable(db, rows)) == ids(rows)

    async def test_the_feed_and_the_suggestions_ask_the_same_rule(
        self, db, monkeypatch
    ):
        monkeypatch.setattr(rule, "datetime", _Clock)
        store(db, DECIDED, REAL, GONE, STAND_IN)
        assert ids(await rule.without_unplayable(db, page(db))) == [1, 100]


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


def test_a_row_whose_sport_was_not_loaded_is_not_asked_about():
    bare = SimpleNamespace(
        id=2,
        status="scheduled",
        home_score=None,
        away_score=None,
        commence_time=QUARTER,
    )
    assert asyncio.run(rule.unplayable_on_page(None, [bare], NOW)) == {}
