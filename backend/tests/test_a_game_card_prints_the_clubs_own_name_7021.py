"""#7021: a game card prints the club's own name, whichever feed made the game.

StatPal writes "St.Louis Cardinals". One club row answers to it since September, but a
game StatPal creates kept the feed's spelling, so search showed "St.Louis Cardinals" one
line under "St. Louis Cardinals". The next season's games would have done it again.

This drives StatPal's real schedule pass over a real table.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from app.utils.team_binding_invariant import club_own_spelling
from sqlalchemy import event as sa_event
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles

MLB = "baseball_mlb"
CLUBS = ["St. Louis Cardinals", "Washington Nationals", "Toronto Blue Jays"]


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


class _AsyncShim:
    def __init__(self, inner):
        self._s = inner

    async def execute(self, *a, **kw):
        return self._s.execute(*a, **kw)

    async def get(self, *a, **kw):
        return self._s.get(*a, **kw)

    async def flush(self, *a, **kw):
        return self._s.flush(*a, **kw)

    async def commit(self):
        return self._s.commit()

    async def rollback(self):
        return self._s.rollback()

    def add(self, obj):
        return self._s.add(obj)

    def __getattr__(self, name):
        return getattr(self._s, name)


def _names_after_the_pass(monkeypatch, rows):
    """``rows``: (row's home, row's away, StatPal's home, StatPal's away)."""
    import app.services.statpal_api as statpal_api
    import app.tasks.base as task_base
    from app.models.models import Base, Event, Sport, Team, TeamIdentityMapping
    from app.tasks.statpal_sync import _sync_statpal_schedules
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    engine = create_engine("sqlite://")
    tables = [m.__table__ for m in (Event, Sport, Team, TeamIdentityMapping)]
    Base.metadata.create_all(engine, tables=tables)
    session = Session(engine, expire_on_commit=False)
    # Production has this index from a migration; the mapping write names it.
    session.execute(
        text(
            "CREATE UNIQUE INDEX uq_7021 ON team_identity_mapping "
            "(source, source_name, sport_key) WHERE source_name IS NOT NULL"
        )
    )
    sport = Sport(key=MLB, name="MLB")
    session.add(sport)
    session.flush()
    session.add_all([Team(name=name, sport_id=sport.id) for name in CLUBS])
    # A game that has begun, so the pass finds it by its fixture id. Offset first,
    # then truncate (gotcha #44).
    start = (datetime.now(timezone.utc) - timedelta(hours=3)).replace(
        second=0, microsecond=0
    )
    ids, fixtures = [], []
    for i, (home, away, said_home, said_away) in enumerate(rows):
        row = Event(
            sport_id=sport.id,
            home_team_name=home,
            away_team_name=away,
            commence_time=start + timedelta(minutes=i),
            commence_time_source="statpal",
            status="live",
            statpal_fixture_id=str(9000 + i),
        )
        session.add(row)
        session.flush()
        ids.append(row.id)
        fixtures.append(
            statpal_api.StatPalFixture(
                fixture_id=str(9000 + i),
                home_team=said_home,
                away_team=said_away,
                start_time=start + timedelta(minutes=i),
                status="live",
            )
        )
    session.commit()

    @sa_event.listens_for(session, "loaded_as_persistent")
    def _reattach_utc(_sess, instance):  # pragma: no cover - test rail
        for attr, value in list(instance.__dict__.items()):
            if isinstance(value, datetime) and value.tzinfo is None:
                instance.__dict__[attr] = value.replace(tzinfo=timezone.utc)

    class _Ctx:
        async def __aenter__(self_inner):
            return _AsyncShim(session)

        async def __aexit__(self_inner, exc_type, *_):
            session.rollback() if exc_type is not None else session.commit()
            return False

    class _Service:
        async def get_fixtures_result(self, sport):
            return statpal_api.StatPalFixtureFetch(
                list(fixtures), "ok", sport, "season-schedule"
            )

        async def get_live_scores(self, sport):
            return []

        async def close(self):
            return None

    monkeypatch.setattr(task_base, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr(
        "app.tasks.statpal_sync.get_task_session", lambda: _Ctx(), raising=False
    )
    monkeypatch.setattr(statpal_api, "is_available", lambda: True)
    monkeypatch.setattr(statpal_api, "StatPalAPIService", lambda *a, **kw: _Service())
    asyncio.run(_sync_statpal_schedules(MLB))
    session.expunge_all()
    got = [session.get(Event, i) for i in ids]
    return [(e.home_team_name, e.away_team_name) for e in got]


def test_a_game_in_the_feeds_spelling_takes_the_clubs(monkeypatch):
    spaceless, cardinals = "St.Louis Cardinals", "St. Louis Cardinals"
    nats, jays = "Washington Nationals", "Toronto Blue Jays"
    assert _names_after_the_pass(
        monkeypatch,
        [
            (spaceless, nats, spaceless, nats),
            (jays, spaceless, jays, spaceless),
            (cardinals, nats, spaceless, nats),
        ],
    ) == [(cardinals, nats), (jays, cardinals), (cardinals, nats)]


def test_a_name_another_feed_wrote_is_left_alone(monkeypatch):
    """The Odds API's own spelling is not StatPal's to touch."""
    row = ("St Louis Cardinals", "Washington Nationals")
    assert _names_after_the_pass(
        monkeypatch, [(*row, "St.Louis Cardinals", "Washington Nationals")]
    ) == [row]


@pytest.mark.parametrize(
    "said,club,own",
    [
        ("St.Louis Cardinals", "St. Louis Cardinals", "St. Louis Cardinals"),
        ("Paris Saint Germain", "Paris Saint-Germain", "Paris Saint-Germain"),
        ("FC KOPER", "FC Koper", "FC Koper"),
        # Nothing to change, or nothing to compare with.
        ("St. Louis Cardinals", "St. Louis Cardinals", None),
        ("St.Louis Cardinals", None, None),
        ("", "St. Louis Cardinals", None),
        # A word, a digit or an accent is never punctuation: another club, or a
        # spelling a different rule decides.
        ("St.Louis Blues", "St. Louis Cardinals", None),
        ("Mainz", "Mainz 05", None),
        ("Getafe", "Getafe CF", None),
        ("Montreal Canadiens", "Montréal Canadiens", None),
        ("日本", "中国", None),
    ],
)
def test_only_dots_hyphens_spaces_and_capitals_are_spelling(said, club, own):
    assert club_own_spelling(said, SimpleNamespace(name=club)) == own


def test_no_club_found_changes_nothing():
    assert club_own_spelling("St.Louis Cardinals", None) is None


# --- The row's name is also how the live board finds its game (every 30 seconds) ---


@pytest.mark.asyncio
async def test_a_renamed_game_keeps_its_live_score(monkeypatch):
    """The row says "St. Louis Cardinals" now, the live board still says "St.Louis"."""
    from tests.test_statpal_live_anchor_entrypoint_3094 import _Fixture, _run_livescores

    board = _Fixture(
        datetime.now(timezone.utc) - timedelta(hours=1),
        "St.Louis Cardinals",
        "Washington Nationals",
        fixture_id="1329190539",
        odds_id="354453",
        home_score=4,
        away_score=0,
        raw_status="Bottom 5th",
    )
    result, (row,) = await _run_livescores(
        monkeypatch,
        sport_key=MLB,
        fixtures=[board],
        events=[("St. Louis Cardinals", "Washington Nationals")],
    )
    assert (row.home_score, row.away_score, row.period) == (4, 0, "Bottom 5th"), result


@pytest.mark.parametrize(
    "said,own",
    [
        ("St.Louis Cardinals", "St. Louis Cardinals"),
        ("St Louis Cardinals", "St. Louis Cardinals"),
        ("Paris Saint Germain", "Paris Saint-Germain"),
        ("Hapoel Beer Sheva", "Hapoel Be'er Sheva"),
        ("DC United", "D.C. United"),
        ("FC KOPER", "FC Koper"),
    ],
)
def test_every_name_the_pass_changes_still_meets_the_live_board(said, own):
    from app.tasks.statpal_sync import _fixture_match_key

    assert club_own_spelling(said, SimpleNamespace(name=own)) == own
    assert _fixture_match_key(own, "Lakers") == _fixture_match_key(said, "Lakers")


@pytest.mark.parametrize(
    "one,other",
    [
        ("St. Louis Cardinals", "St. Louis Blues"),
        ("Manchester City", "Manchester United"),
        ("Mainz", "Mainz 05"),
        ("Getafe", "Getafe CF"),
        ("Real Madrid", "Madrid"),
        ("Inter Miami", "Inter Milan"),
        ("日本", "中国"),
    ],
)
def test_two_clubs_never_share_a_key_on_the_live_board(one, other):
    from app.tasks.statpal_sync import _fixture_match_key

    assert _fixture_match_key(one, "Lakers") != _fixture_match_key(other, "Lakers")
