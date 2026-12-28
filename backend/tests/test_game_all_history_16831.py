"""#16831: "All" on a game that is not over is everything recorded, not 7 days.

The iPhone asks for a game's chart with `hours=168&range=all`. A finished game
answered with its whole record. A live or scheduled one answered with its last
168 hours, so a reader who tapped All on a game listed five weeks ago saw one
week. `all` was also the route's default, so it could not tell that reader from
a client that named no range and wants the hours it sent.

The rule these tests hold: by name, `all` (or `full`) is the window PLUS every
reading before it. Naming no range, or any other word, is the window alone.

The rows are real SQL rows in an in-memory database. Every name is invented and
the clock is pinned.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.dialects import postgresql

from app.models.models import ESPNSnapshot, Event, OddsSnapshot, Sport, WinProbSnapshot
from app.routes import events as events_route
from app.services.database import get_db
from app.utils import event_history_cache as ehc
from tests.test_finished_event_history_durable_13606 import (  # noqa: F401
    _sqlite_session_factory,
    _sqlite_utc_datetime_columns,
)

NOW = datetime(2025, 6, 15, 18, 0, tzinfo=UTC)
FIRST = NOW - timedelta(days=35)
WEEK = 168
EVENT_ID = 16831
BOOKS = ("draftkings", "fanduel", "betmgm")
BY_NAME = ("all", "full", " ALL ")
NOT_BY_NAME = (None, "", "everything")


class _RealDatetimesPass(type(datetime)):
    def __instancecheck__(cls, value):
        return isinstance(value, datetime)


class _Pinned(datetime, metaclass=_RealDatetimesPass):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def pinned(monkeypatch):
    monkeypatch.setattr(events_route, "datetime", _Pinned)
    monkeypatch.setattr(ehc, "datetime", _Pinned)
    ehc._reset_for_tests()
    yield
    ehc._reset_for_tests()


def _game(status):
    start = {
        "live": NOW - timedelta(hours=1),
        "scheduled": NOW + timedelta(days=2),
        "completed": NOW - timedelta(days=1),
    }[status]
    done = status == "completed"
    return Event(
        id=EVENT_ID,
        sport_id=1,
        external_id="ext_16831",
        home_team_name="Harbor Owls",
        away_team_name="Canyon Foxes",
        commence_time=start,
        commence_time_source="espn",
        status=status,
        home_score=101 if done else None,
        away_score=94 if done else None,
        completed_at=start + timedelta(hours=3) if done else None,
        win_probability_sources={},
        box_score_data={},
    )


def _book(book, at, prob, until=None):
    return OddsSnapshot(
        event_id=EVENT_ID,
        bookmaker=book,
        captured_at=at,
        valid_until=until,
        home_win_probability=prob,
        away_win_probability=round(1 - prob, 4),
    )


def _venue(at, prob):
    return WinProbSnapshot(
        event_id=EVENT_ID,
        source="polymarket",
        captured_at=at,
        home_win_probability=prob,
        away_win_probability=round(1 - prob, 4),
    )


def _books(first=FIRST, every=timedelta(hours=10)):
    """Three books repricing together. A price holds until the next, as stored."""
    times, at = [], first
    while at < NOW:
        times.append(at)
        at += every
    ends = [*times[1:], NOW - timedelta(minutes=1)]
    return [
        _book(book, at, round(0.40 + 0.002 * (i % 50) + 0.01 * n, 4), until)
        for n, book in enumerate(BOOKS)
        for i, (at, until) in enumerate(zip(times, ends))
    ]


def _venues(first=FIRST, every=timedelta(hours=7)):
    rows, at = [], first + timedelta(minutes=30)
    while at < NOW:
        rows.append(_venue(at, 0.46))
        at += every
    return rows


async def _rig(status, rows):
    engine, maker = await _sqlite_session_factory()
    async with maker() as db:
        db.add_all(
            [
                Sport(
                    id=1,
                    key="basketball_nba",
                    name="NBA",
                    group="Basketball",
                    active=True,
                ),
                _game(status),
            ]
        )
        await db.flush()
        db.add_all(rows)
        await db.commit()
    return engine, maker


async def _read(maker, chart_range=None, hours=WEEK, fresh=False):
    """The build itself. `None` is a caller that names no range."""
    named = {} if chart_range is None else {"chart_range": chart_range}
    async with maker() as db:
        return await events_route.get_event_odds_history(
            EVENT_ID, hours=hours, db=db, fresh=fresh, **named
        )


def _at(point):
    return datetime.fromisoformat(point["timestamp"])


def _series(payload):
    """Every line the chart can draw, as {name: points}."""
    lines = {f"book:{k}": v for k, v in payload["bookmaker_history"].items()}
    lines |= {f"venue:{k}": v for k, v in payload["win_prob_history"].items()}
    lines |= {"books": payload["history"], "espn": payload["espn_history"]}
    return lines


def _since(payload, start):
    return {
        name: [p for p in points if _at(p) > start]
        for name, points in _series(payload).items()
    }


# ── The reader's All ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("status", ["live", "scheduled"])
@pytest.mark.parametrize("word", BY_NAME)
async def test_all_by_name_is_every_reading_the_game_has(status, word):
    books, venues = _books(), _venues()
    engine, maker = await _rig(status, [*books, *venues])
    payload = await _read(maker, word)
    await engine.dispose()

    assert payload["snapshot_count"] == len(books)
    for book in BOOKS:
        line = payload["bookmaker_history"][book]
        assert _at(line[0]) == FIRST
        assert len(line) == len(books) // len(BOOKS)
        assert {p["kind"] for p in line} == {"recorded"}
    line = [
        p for p in payload["win_prob_history"]["polymarket"] if not p.get("live_edge")
    ]
    assert _at(line[0]) == FIRST + timedelta(minutes=30)
    assert len(line) == len(venues)
    assert _at(payload["history"][0]) == FIRST
    assert _at(payload["aggregate_line"][0]) == FIRST
    assert payload["served_range"] == "all"
    assert payload["pre_window_omitted"] is False


@pytest.mark.parametrize("status", ["live", "scheduled"])
@pytest.mark.parametrize("hours", [24, 48, WEEK])
async def test_all_is_the_window_plus_what_came_before_it(status, hours):
    """Nothing the window shows today may go missing. Asked with one price that
    was set before the window and still stands: the window draws it to now."""
    start = NOW - timedelta(hours=hours)
    rows = [
        *_books(),
        *_venues(),
        _book(
            "quiet", NOW - timedelta(days=20), 0.61, until=NOW - timedelta(minutes=1)
        ),
        _book(
            "dropped", NOW - timedelta(days=19), 0.33, until=NOW - timedelta(days=18)
        ),
        _book("seen_once", NOW - timedelta(days=15), 0.57),
        ESPNSnapshot(
            event_id=EVENT_ID,
            captured_at=NOW - timedelta(days=9),
            home_win_probability=0.51,
            away_win_probability=0.49,
        ),
        ESPNSnapshot(
            event_id=EVENT_ID,
            captured_at=NOW - timedelta(minutes=9),
            home_win_probability=0.52,
            away_win_probability=0.48,
        ),
    ]
    engine, maker = await _rig(status, rows)
    window, whole = await _read(maker, hours=hours), await _read(
        maker, "all", hours=hours
    )
    await engine.dispose()

    recent, both = _since(window, start), _since(whole, start)
    assert recent["books"], "the window must hold something to compare"
    for name, points in recent.items():
        assert both[name] == points, name
    assert _at(whole["history"][0]) == FIRST
    assert NOW - timedelta(days=18) not in [_at(p) for p in whole["history"]]
    assert len(whole["bookmaker_history"]["dropped"]) == 1
    assert "dropped" not in window["bookmaker_history"]
    assert len(whole["espn_history"]) == 2


async def test_the_axis_of_a_game_not_started_opens_at_its_first_reading():
    engine, maker = await _rig("scheduled", [*_books(), *_venues()])
    payload = await _read(maker, "all")
    await engine.dispose()

    assert payload["time_domain"]["start"] == FIRST.isoformat()
    assert payload["time_domain"]["end"] == NOW.isoformat()


@pytest.mark.parametrize("status", ["live", "scheduled"])
async def test_a_game_listed_three_days_ago_shows_three_days(status):
    """A short record is not a cut one: both requests get the same chart."""
    listed = NOW - timedelta(days=3)
    engine, maker = await _rig(status, [*_books(listed), *_venues(listed)])
    window, whole = await _read(maker), await _read(maker, "all")
    await engine.dispose()

    assert _at(whole["history"][0]) == listed
    assert whole == window


# ── Shorter windows are left alone ───────────────────────────────────────────


@pytest.mark.parametrize("status", ["live", "scheduled"])
@pytest.mark.parametrize("hours", [24, 48, WEEK])
async def test_a_request_that_names_no_range_gets_the_hours_it_sent(status, hours):
    engine, maker = await _rig(status, [*_books(), *_venues()])
    answers = [await _read(maker, word, hours=hours) for word in NOT_BY_NAME]
    await engine.dispose()

    start = NOW - timedelta(hours=hours)
    for payload in answers:
        assert min(_at(p) for line in _series(payload).values() for p in line) == start
        for name, line in _series(payload).items():
            assert line == _series(answers[0])[name], name
    assert answers[0]["served_range"] == "all", "today's payload, unchanged"


async def test_since_start_still_starts_at_the_start():
    engine, maker = await _rig(
        "live",
        [
            *_books(),
            *_venues(),
            *(_venue(NOW - timedelta(minutes=m), 0.5) for m in (50, 30, 10)),
        ],
    )
    payload = await _read(maker, "since_start")
    await engine.dispose()

    kickoff = NOW - timedelta(hours=1)
    assert min(_at(p) for line in _series(payload).values() for p in line) >= kickoff
    assert payload["pre_window_omitted"] is True
    assert payload["served_range"] == "since_start"


# ── A long record may not cost the newest readings ───────────────────────────


@pytest.mark.parametrize("status", ["live", "scheduled"])
async def test_a_long_record_has_no_gap_and_keeps_today(status):
    """More old prices than the old budget held. Read oldest first under it, a
    game that has not started would lose every price since the budget ran out."""
    old = events_route.EVENT_HISTORY_PRE_WINDOW_SNAPSHOT_CAP + 300
    step = timedelta(days=27) / old
    rows = [
        _book("draftkings", FIRST + step * i, 0.4, until=FIRST + step * (i + 1))
        for i in range(old)
    ]
    rows += [
        _book(
            "draftkings",
            NOW - timedelta(hours=h),
            0.6,
            until=NOW - timedelta(hours=h - 1),
        )
        for h in range(160, 0, -1)
    ]
    engine, maker = await _rig(status, rows)
    payload = await _read(maker, "all")
    await engine.dispose()

    line = [_at(p) for p in payload["bookmaker_history"]["draftkings"]]
    assert len(line) == len(rows)
    assert (line[0], line[-1]) == (FIRST, NOW - timedelta(hours=1))
    assert max(b - a for a, b in pairwise(line)) < timedelta(days=2)


async def test_a_long_record_leaves_the_game_itself_drawn_the_same():
    """#11105 leaves two lone sportsbooks out of the live blend, minute by
    minute, only where the read is known to be whole. A long record IS whole."""
    old = events_route.EVENT_HISTORY_PRE_WINDOW_SNAPSHOT_CAP + 300
    step = timedelta(days=27) / old
    kickoff = NOW - timedelta(hours=1)
    rows = [
        _book("draftkings", FIRST + step * i, 0.4, until=FIRST + step * (i + 1))
        for i in range(old)
    ]
    for book in ("draftkings", "fanduel"):
        rows += [
            _book(
                book,
                NOW - timedelta(minutes=m),
                0.80,
                until=NOW - timedelta(minutes=m - 5),
            )
            for m in range(90, 0, -5)
        ]
    rows += [_venue(NOW - timedelta(minutes=m), 0.30) for m in range(90, 0, -1)]
    engine, maker = await _rig("live", rows)
    window, whole = await _read(maker), await _read(maker, "all")
    await engine.dispose()

    def game(payload):
        return [
            (p["timestamp"], p["home_probability"])
            for p in payload["aggregate_line"]
            if _at(p) > kickoff
        ]

    assert len(game(window)) > 30
    assert {value for _, value in game(window)} == {0.30}, "the control: books left out"
    assert game(whole) == game(window)


async def test_a_runaway_record_is_bounded_and_never_costs_the_window(monkeypatch):
    monkeypatch.setattr(events_route, "EVENT_HISTORY_OLDER_SNAPSHOT_CAP", 40)
    rows = _books()
    engine, maker = await _rig("scheduled", rows)
    window, whole = await _read(maker), await _read(maker, "all")
    await engine.dispose()

    start = NOW - timedelta(hours=WEEK)
    recent = sum(row.captured_at >= start for row in rows)
    assert whole["snapshot_count"] == 40 + recent
    assert _at(whole["history"][0]) == FIRST
    for book in BOOKS:
        name = f"book:{book}"
        assert _since(whole, start)[name] == _since(window, start)[name]


async def test_a_read_cut_inside_the_window_is_still_known_to_be_cut(monkeypatch):
    """Over its own ceiling the window loses its newest prices. All has to know
    that too, or #11105 would count books in minutes that were never read."""
    monkeypatch.setattr(events_route, "EVENT_HISTORY_IN_WINDOW_SNAPSHOT_CAP", 30)
    count_books, trusted = events_route._sportsbook_floor_spans, []

    def _spy(snapshots, **known):
        trusted.append(known["trusted_until"])
        return count_books(snapshots, **known)

    monkeypatch.setattr(events_route, "_sportsbook_floor_spans", _spy)
    engine, maker = await _rig("live", [*_books(), *_venues()])
    await _read(maker)
    await _read(maker, "all")
    await engine.dispose()

    window, whole = trusted
    assert window is not None
    assert whole == window


async def test_postgres_is_given_the_same_budget(monkeypatch):
    """Production reads through its own statement, so the budget is asked of it."""
    asked = []

    class _Nothing:
        def scalars(self):
            return self

        def all(self):
            return []

    class _Session:
        async def execute(self, statement):
            asked.append(
                str(
                    statement.compile(
                        dialect=postgresql.dialect(),
                        compile_kwargs={"literal_binds": True},
                    )
                )
            )
            return _Nothing()

    monkeypatch.setattr(events_route, "_is_postgresql_session", lambda db: True)
    for older in (None, events_route.EVENT_HISTORY_OLDER_SNAPSHOT_CAP):
        await events_route._snapshots_with_split_budget(
            _Session(),
            None,
            split_at=NOW,
            event_id=EVENT_ID,
            pre_window_cap=older,
        )
    short, whole = asked
    recent = f"LIMIT {events_route.EVENT_HISTORY_IN_WINDOW_SNAPSHOT_CAP}"
    usual = f"LIMIT {events_route.EVENT_HISTORY_PRE_WINDOW_SNAPSHOT_CAP}"
    longer = f"LIMIT {events_route.EVENT_HISTORY_OLDER_SNAPSHOT_CAP}"
    assert recent in short and usual in short and longer not in short
    assert recent in whole and longer in whole and usual not in whole


# ── Over the wire, through the cache ─────────────────────────────────────────


def _client(maker):
    app = FastAPI()
    app.include_router(events_route.router, prefix="/api/events")

    async def _db():
        async with maker() as db:
            yield db

    app.dependency_overrides[get_db] = _db
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )


async def _get(client, query):
    answer = await client.get(f"/api/events/{EVENT_ID}/history?{query}")
    assert answer.status_code == 200, answer.text
    body = json.loads(answer.content)
    return min(_at(p) for p in body["history"]), answer.headers["x-feed-cache"]


async def test_the_two_views_never_answer_for_each_other(monkeypatch):
    monkeypatch.setattr(ehc.time, "time", lambda: 1_000.0)
    start = NOW - timedelta(hours=WEEK)
    engine, maker = await _rig("scheduled", [*_books(), *_venues()])
    async with _client(maker) as client:
        seen = [
            await _get(client, q)
            for q in (
                "hours=168",
                "hours=168&range=all",
                "hours=168",
                "hours=168&range=full",
                "hours=168&range=since_start",
                "hours=168&range=all",
                "hours=48",
            )
        ]
    await engine.dispose()

    assert seen == [
        (start, "miss"),
        (FIRST, "miss"),
        (start, "hit"),
        (FIRST, "hit"),
        (start, "miss"),
        (FIRST, "hit"),
        (NOW - timedelta(hours=48), "miss"),
    ]


async def test_a_reread_asks_for_the_same_view(monkeypatch):
    """`fresh=true` is what an open page sends when a price moves."""
    engine, maker = await _rig("live", [*_books(), *_venues()])
    async with _client(maker) as client:
        seen = [
            await _get(client, f"hours=168&fresh=true{q}") for q in ("", "&range=all")
        ]
    await engine.dispose()

    assert seen == [(NOW - timedelta(hours=WEEK), "bypass"), (FIRST, "bypass")]


async def test_a_finished_game_is_still_one_chart_kept_once(monkeypatch):
    monkeypatch.setattr(ehc.time, "time", lambda: 1_000.0)
    engine, maker = await _rig("completed", [*_books(), *_venues()])
    async with _client(maker) as client:
        seen = [
            await _get(client, q)
            for q in (
                "hours=48",
                "hours=168&range=all",
                "hours=24&range=full",
            )
        ]
    await engine.dispose()

    assert seen == [(FIRST, "miss"), (FIRST, "hit"), (FIRST, "hit")]
