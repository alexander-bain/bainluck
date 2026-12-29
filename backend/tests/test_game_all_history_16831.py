"""#16831: "All" on a game that is not over is everything recorded, not 7 days.

The iPhone asks for a game's chart with `hours=168&range=all`. A finished game
answered with its whole record. A live or scheduled one answered with its last
168 hours, so the chart of a game listed five weeks ago and not yet started,
which draws everything it is sent, showed one week. `all` was also the route's
default, so it could not tell that client from one that named no range and wants
the hours it sent.

The rule these tests hold: by name, `all` (or `full`) is the window, drawn as it
is drawn alone, PLUS every reading before it. Naming no range, or any other
word, is the window alone.

The rows are real SQL rows in an in-memory database. Every name is invented and
the clock is pinned.
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.dialects import postgresql

from app.models.models import ESPNSnapshot, Event, OddsSnapshot, Sport, WinProbSnapshot
from app.routes import events as events_route
from app.services.anchor_channel import duplicate_tag
from app.services.database import get_db
from app.utils import event_history_cache as ehc
from app.utils.binary_spread import PROJECTED_FINAL_BLEND_ENV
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


def _half_a_minute_later(monkeypatch):
    """The window then opens inside a minute, and one point stands for the whole minute."""
    monkeypatch.setitem(globals(), "NOW", NOW + timedelta(seconds=30))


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


def _forecast(row):
    """The same price with a spread and a total, which is what a forecast is made of.
    They agree with the price, or the route would withhold the forecast."""
    margin = round(40 * (row.home_win_probability - 0.5), 2)
    row.home_spread, row.over_under = -margin, 220.0
    row.projected_home_score = 110 + margin / 2
    row.projected_away_score = 110 - margin / 2
    return row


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


def _duplicate(status, event_id):
    """Another record of the same game, labelled as its duplicate."""
    game = _game(status)
    game.id, game.external_id = event_id, f"ext_{event_id}"
    game.event_tags = [duplicate_tag(EVENT_ID)]
    return game


def _of(event_id, rows):
    for row in rows:
        row.event_id = event_id
    return rows


async def _rig(status, rows, duplicates=()):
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
                *(_duplicate(status, event_id) for event_id in duplicates),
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


def _until(point):
    end = point["valid_until"]
    return datetime.fromisoformat(end) if end else None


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


def _ends_as_the_window(whole, window, hours=WEEK):
    """The rule itself: each line of the window is the end of All's, point for
    point, and what stands before it is older than the window."""
    start = NOW - timedelta(hours=hours)
    for name, points in _series(window).items():
        line = _series(whole)[name]
        older = line[: len(line) - len(points)]
        assert line[len(older) :] == points, name
        assert all(_at(p) < start for p in older), name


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
        read = [_at(p) for p in line if p["kind"] == "recorded"]
        assert read[0] == FIRST
        assert len(read) == len(set(read)) == len(books) // len(BOOKS)
        start = [_at(p) for p in line if p["kind"] == "synthetic"]
        assert start == [NOW - timedelta(hours=WEEK)], "where the window opens"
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

    assert _since(window, start)["books"], "the window must hold something to compare"
    _ends_as_the_window(whole, window, hours)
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


# ── A game with a duplicate record ───────────────────────────────────────────

TWIN, THIRD = EVENT_ID + 1, EVENT_ID + 2
LINES = ("book:draftkings", "venue:polymarket")


def _both(times, prob):
    """One sportsbook and one venue, read at the same times. A price holds until
    the next reading, and the last one was never closed."""
    ends = [*times[1:], None]
    return [_book("draftkings", at, prob, end) for at, end in zip(times, ends)] + [
        _venue(at, prob) for at in times
    ]


def _every(hours, first, last=timedelta(0)):
    """Times from ``first`` before now to ``last`` before now, oldest first."""
    step, at, times = timedelta(hours=hours), NOW - first, []
    while at < NOW - last:
        times.append(at)
        at += step
    return times


def _drawn(payload, name):
    """Every point of a line but the live edge, which is the page's own."""
    return [
        (_at(p), p["home_probability"])
        for p in _series(payload)[name]
        if not p.get("live_edge")
    ]


def _readings(payload, name):
    """The same without the point a window opens with, which repeats a reading. Each at
    the second it was read, which a point's own minute leaves out."""
    points = [p for p in _series(payload)[name] if p.get("kind") != "synthetic"]
    return [
        (
            datetime.fromisoformat(p.get("observed_at") or p["timestamp"]),
            p["home_probability"],
        )
        for p in points
        if not p.get("live_edge")
    ]


@pytest.mark.parametrize("status", ["live", "scheduled"])
async def test_an_old_duplicate_never_replaces_the_prices_of_today(status):
    """One record per source is drawn: the one with the most readings. Asked over
    the whole past, that is a duplicate that stopped eight days ago."""
    then = [NOW - timedelta(days=d) for d in (10, 9, 8)]
    today = [NOW - timedelta(hours=2), NOW - timedelta(minutes=15)]
    gone = [
        *(_book("draftkings", at, 0.40, at + timedelta(hours=1)) for at in then),
        *(_venue(at, 0.40) for at in then),
    ]
    engine, maker = await _rig(status, [*_both(today, 0.60), *_of(TWIN, gone)], [TWIN])
    window, whole = await _read(maker), await _read(maker, "all")
    await engine.dispose()

    for name in LINES:
        assert _drawn(window, name) == [(at, 0.60) for at in today], name
        assert _drawn(whole, name) == [
            *((at, 0.40) for at in then),
            *((at, 0.60) for at in today),
        ], name
    assert whole["history"][-1] == window["history"][-1]


@pytest.mark.parametrize("status", ["live", "scheduled"])
async def test_no_two_records_of_a_game_speak_for_one_moment(status):
    """Two recordings of one price, side by side. A day is read from the one that
    holds more of it, or the line would jump between them."""
    midnight = timedelta(days=12, hours=18)
    ours = _every(2, midnight)
    beside = _every(3, timedelta(days=35), timedelta(days=5))
    rows = [*_both(ours, 0.60), *_of(TWIN, _both(beside, 0.40))]
    engine, maker = await _rig(status, rows, [TWIN])
    whole = await _read(maker, "all")
    await engine.dispose()

    alone = [at for at in beside if at < ours[0]]
    assert len(beside) > len(ours), "over the whole past the duplicate holds more"
    for name in LINES:
        assert _readings(whole, name) == [
            *((at, 0.40) for at in alone),
            *((at, 0.60) for at in ours),
        ], name


async def test_no_day_is_lost_to_a_record_that_has_nothing_for_it():
    """Three records, none of them whole, and ours with one stray reading from long
    before the rest of it. Whatever any of them has for a day is drawn."""
    ours = [FIRST, *_every(6, timedelta(days=5))]
    recent = _every(6, timedelta(days=20), timedelta(days=8))
    longest = _every(3, timedelta(days=34), timedelta(days=15))
    engine, maker = await _rig(
        "scheduled",
        [
            *_both(ours, 0.60),
            *_of(TWIN, _both(recent, 0.50)),
            *_of(THIRD, _both(longest, 0.40)),
        ],
        [TWIN, THIRD],
    )
    whole = await _read(maker, "all")
    await engine.dispose()

    recorded = {at.date() for at in [*ours, *recent, *longest]}
    for name in LINES:
        line = _readings(whole, name)
        assert {at.date() for at, _ in line} == recorded, name
        assert all(a < b for (a, _), (b, _) in pairwise(line)), name


async def test_each_source_is_read_from_a_record_of_its_own():
    """The usual pair: one book on our record, another on the duplicate, and the
    duplicate repriced more often. Its days may not cost ours their readings."""
    ours = _every(12, timedelta(days=20))
    theirs = _every(3, timedelta(days=20))
    rows = [_book("draftkings", at, 0.60) for at in ours]
    rows += _of(TWIN, [_book("fanduel", at, 0.40) for at in theirs])
    engine, maker = await _rig("scheduled", rows, [TWIN])
    whole = await _read(maker, "all")
    await engine.dispose()

    assert _readings(whole, "book:draftkings") == [(at, 0.60) for at in ours]
    assert _readings(whole, "book:fanduel") == [(at, 0.40) for at in theirs]


@pytest.mark.parametrize("status", ["live", "scheduled"])
async def test_the_window_is_drawn_the_same_beside_a_duplicate(status):
    """Our record starts inside the window, and the duplicate runs into it with a
    price nobody closed. The window leaves that out, so All does too."""
    start = NOW - timedelta(hours=WEEK)
    ours = _every(1, timedelta(days=3))
    theirs = _every(12, timedelta(days=35), timedelta(days=2))
    rows = [*_both(ours, 0.60), *_of(TWIN, _both(theirs, 0.40))]
    engine, maker = await _rig(status, rows, [TWIN])
    window, whole = await _read(maker), await _read(maker, "all")
    await engine.dispose()

    _ends_as_the_window(whole, window)
    for name in LINES:
        assert [p for p in _drawn(whole, name) if p[0] < start] == [
            (at, 0.40) for at in theirs if at < start
        ], name


@pytest.mark.parametrize("status", ["live", "scheduled"])
@pytest.mark.parametrize("over", ["seen a minute ago", "never closed", "replaced"])
@pytest.mark.parametrize("hours", [24, WEEK])
async def test_a_price_standing_when_the_window_opens_is_drawn_from_there(
    status, over, hours
):
    """Checker's second case. Our price was set half an hour before the window and
    still stands. The duplicate holds more of that day, so the day is read from it,
    and our price is only drawn where the window draws it: from its start."""
    opens = NOW - timedelta(hours=hours)
    end = {
        "seen a minute ago": NOW - timedelta(minutes=1),
        "never closed": None,
        "replaced": opens + timedelta(hours=3),
    }[over]
    ours = [_book("draftkings", opens - timedelta(minutes=30), 0.60, end)]
    if over == "replaced":
        ours.append(_book("draftkings", end, 0.62))
    then = [opens - timedelta(hours=3), opens - timedelta(hours=2)]
    gone = [
        _book("draftkings", at, prob, at + timedelta(hours=1))
        for at, prob in zip(then, (0.43, 0.40))
    ]
    engine, maker = await _rig(status, [*ours, *_of(TWIN, gone)], [TWIN])
    window = await _read(maker, hours=hours)
    whole, full = [await _read(maker, word, hours=hours) for word in ("all", "full")]
    await engine.dispose()

    assert _drawn(window, "book:draftkings")[0] == (opens, 0.60)
    _ends_as_the_window(whole, window, hours)
    assert _drawn(whole, "book:draftkings")[:3] == [
        (then[0], 0.43),
        (then[1], 0.40),
        (opens, 0.60),
    ]
    assert full == whole


async def test_a_quiet_price_does_not_hide_what_the_duplicate_saw():
    """Ours was set weeks ago and stands. The duplicate repriced for days
    after that. Its days are drawn, then the window, which draws ours."""
    moved = _every(6, timedelta(days=20), timedelta(days=8))
    ends = [*moved[1:], NOW - timedelta(days=8)]
    ours = [_book("draftkings", moved[2], 0.60, NOW - timedelta(minutes=1))]
    theirs = [_book("draftkings", at, 0.40, end) for at, end in zip(moved, ends)]
    engine, maker = await _rig("scheduled", [*ours, *_of(TWIN, theirs)], [TWIN])
    window, whole = await _read(maker), await _read(maker, "all")
    await engine.dispose()

    opens = NOW - timedelta(hours=WEEK)
    assert _drawn(window, "book:draftkings") == [(opens, 0.60)]
    assert _drawn(whole, "book:draftkings") == [
        *((at, 0.40) for at in moved),
        (opens, 0.60),
    ]
    _ends_as_the_window(whole, window)


async def test_a_price_is_over_when_the_next_one_drawn_begins():
    """The duplicate saw its price stand for days after our record took over. The
    window's own prices keep the ends they have, even one that runs over the next."""
    ours = _every(6, timedelta(days=9, hours=18))
    then = [NOW - timedelta(days=12), NOW - timedelta(days=11)]
    stood = [_book("draftkings", at, 0.40, NOW - timedelta(days=1)) for at in then]
    rows = _both(ours, 0.60)
    late = next(row for row in rows if row.captured_at > NOW - timedelta(days=5))
    late.valid_until += timedelta(hours=9)
    engine, maker = await _rig("scheduled", [*rows, *_of(TWIN, stood)], [TWIN])
    window, whole = await _read(maker), await _read(maker, "all")
    await engine.dispose()

    line = whole["bookmaker_history"]["draftkings"]
    assert _readings(whole, "book:draftkings") == [
        *((at, 0.40) for at in then),
        *((at, 0.60) for at in ours),
    ]
    assert [_until(p) for p in line[:2]] == [then[1], ours[0]]
    opens = NOW - timedelta(hours=WEEK)
    older = [(p, after) for p, after in pairwise(line) if _at(p) < opens]
    assert all(_until(p) <= _at(after) for p, after in older)
    _ends_as_the_window(whole, window)


def _random_game(seed):
    """Up to three records of one game, overlapping as they like. Each has a price
    level of its own, so a point tells which record it was read from."""
    draw = random.Random(seed)
    rows, read = [], defaultdict(set)
    records = [EVENT_ID, TWIN, THIRD][: draw.choice([1, 2, 2, 3])]
    for level, record in enumerate(records):
        for source in ("draftkings", "fanduel", "polymarket"):
            first = draw.uniform(10, 900)
            last = timedelta(hours=draw.choice([0, draw.uniform(0, first)]))
            times = _every(draw.choice([3, 11, 26, 70]), timedelta(hours=first), last)
            read[source] |= {(record, at) for at in times}
            for at, until in zip(times, [*times[1:], None]):
                price = 0.2 + 0.2 * level
                if source == "polymarket":
                    rows += _of(record, [_venue(at, price)])
                else:
                    end = draw.choice([until, until, at + timedelta(minutes=20)])
                    row = _forecast(_book(source, at, price, end))
                    rows += _of(record, [row])
    return records[1:], rows, read


def _crowd_the_minute(seed, duplicates, rows, read, opens):
    """The same game with readings on both sides of the second its window opens in."""
    draw = random.Random(seed)
    for level, record in enumerate([EVENT_ID, *duplicates]):
        for source in ("draftkings", "fanduel", "betmgm", "polymarket"):
            for second in sorted(draw.sample(range(60), draw.choice([0, 1, 2]))):
                at, price = opens.replace(second=second), 0.2 + 0.2 * level
                read[source].add((record, at))
                if source == "polymarket":
                    rows += _of(record, [_venue(at, price)])
                    continue
                row = _book(source, at, price, at + timedelta(seconds=9))
                row.valid_until = draw.choice([None, row.valid_until])
                rows += _of(record, [draw.choice([_forecast, lambda same: same])(row)])
    return rows


def _had_every_book_stopped(rows, read, opens):
    """The same game, with no sportsbook price left once the window opens."""
    kept = [
        row
        for row in rows
        if isinstance(row, WinProbSnapshot) or row.captured_at < opens
    ]
    for row in kept:
        if isinstance(row, OddsSnapshot):
            end = min(row.valid_until or opens, opens - timedelta(minutes=1))
            row.valid_until = max(row.captured_at, end)
    for source in ("draftkings", "fanduel"):
        read[source] = {pair for pair in read[source] if pair[1] < opens}
    return kept


@pytest.mark.parametrize("crowded", [False, True], ids=["", "opens inside a minute"])
@pytest.mark.parametrize("stopped", [False, True], ids=["as drawn", "books stopped"])
@pytest.mark.parametrize("seed", range(24))
async def test_the_rule_holds_for_games_nobody_thought_of(
    monkeypatch, seed, stopped, crowded
):
    status, hours = ("live", "scheduled")[seed % 2], (24, 48, WEEK)[seed % 3]
    if crowded:
        _half_a_minute_later(monkeypatch)
    duplicates, rows, read = _random_game(seed)
    if stopped:
        rows = _had_every_book_stopped(rows, read, NOW - timedelta(hours=hours))
    if crowded:
        _crowd_the_minute(seed, duplicates, rows, read, NOW - timedelta(hours=hours))
    engine, maker = await _rig(status, rows, duplicates)
    window = await _read(maker, hours=hours)
    whole = await _read(maker, "all", hours=hours)
    await engine.dispose()

    opens = NOW - timedelta(hours=hours)
    if not window["win_prob_history"].get("polymarket"):
        # One reading cannot draw a line, so the window leaves it out. All has more.
        window["win_prob_history"].pop("polymarket", None)
    _ends_as_the_window(whole, window, hours)
    # The blend may know more than the window about its first hours: what a venue said
    # before it. Where it stands now is one number, once the window has a line at all.
    if window["aggregate_line"]:
        assert whole["aggregate_line"][-1] == window["aggregate_line"][-1]
    assert whole["pm_spread_data"] == window["pm_spread_data"]
    for source, pairs in read.items():
        name = "venue:polymarket" if source == "polymarket" else f"book:{source}"
        if len(pairs) < 4:
            continue
        levels = defaultdict(set)
        for at, price in _readings(whole, name):
            if at < opens:
                levels[at.date()].add(price)
        assert set(levels) == {at.date() for _, at in pairs if at < opens}, name
        assert all(len(level) == 1 for level in levels.values()), name


# ── What the page says about now ─────────────────────────────────────────────


def _says_the_same_about_now(whole, window):
    """Every field but the lines themselves and what counts or dates their points."""
    lines = {"history", "bookmaker_history", "win_prob_history", "espn_history"}
    lines |= {"aggregate_line", "time_domain"}
    counts = {"points", "snapshot_count", "bookmaker_count", "win_prob_sources"}
    refill = {"on_demand_backfill"}
    for field in window.keys() - lines - counts - refill:
        assert whole[field] == window[field], field


@pytest.mark.parametrize("switch", ["", "1"])
@pytest.mark.parametrize("duplicates", [(), (TWIN,)])
@pytest.mark.parametrize("status", ["live", "scheduled"])
async def test_older_prices_say_nothing_about_now(
    monkeypatch, status, switch, duplicates
):
    """A book that dropped out weeks ago is history. The projected final counts each
    book's latest price, so it must not find that one."""
    monkeypatch.setenv(PROJECTED_FINAL_BLEND_ENV, switch)
    rows = [_forecast(row) for row in _books()] + _venues()
    dropped = _book("dropped", NOW - timedelta(days=19), 0.95, NOW - timedelta(days=18))
    rows.append(_forecast(dropped))
    if duplicates:
        rows += _of(TWIN, _both(_every(5, timedelta(days=40), timedelta(days=8)), 0.4))
    engine, maker = await _rig(status, rows, duplicates)
    window, whole = await _read(maker), await _read(maker, "all")
    await engine.dispose()

    assert "dropped" in whole["bookmaker_history"]
    assert window["pm_spread_data"]["projected_final"], "a forecast to compare"
    _says_the_same_about_now(whole, window)


@pytest.mark.parametrize("switch", ["", "1"])
@pytest.mark.parametrize("hours", [48, WEEK])
@pytest.mark.parametrize("status", ["live", "scheduled"])
async def test_books_that_all_stopped_forecast_nothing(
    monkeypatch, status, hours, switch
):
    """Coordinator's case. Every book's last price ran out ten days ago and a venue goes
    on. The window has no book left to forecast with. All draws the old prices, and has
    none either, on the first answer and on the stored one."""
    monkeypatch.setenv(PROJECTED_FINAL_BLEND_ENV, switch)
    monkeypatch.setattr(ehc.time, "time", lambda: 1_000.0)
    set_at = [NOW - timedelta(days=12), NOW - timedelta(days=11)]
    over = [set_at[1], NOW - timedelta(days=10)]
    rows = [
        _forecast(_book(book, at, 0.55, until))
        for book in BOOKS
        for at, until in zip(set_at, over)
    ]
    engine, maker = await _rig(status, [*rows, *_venues()])
    window = await _read(maker, hours=hours)
    wholes = [await _read(maker, word, hours=hours) for word in ("all", "full")]
    async with _client(maker) as client:
        asked = [f"hours={hours}&range={w}" for w in ("all", "all", "full")]
        answers = [
            await client.get(f"/api/events/{EVENT_ID}/history?{q}") for q in asked
        ]
    await engine.dispose()

    assert window["history"] == [] and not window["bookmaker_history"]
    assert window["pm_spread_data"]["projected_final"] is None
    stored = "hit" if status == "scheduled" else "miss"  # a live answer never is
    assert [a.headers["x-feed-cache"] for a in answers] == ["miss", stored, stored]
    for whole in [*wholes, *(json.loads(a.content) for a in answers)]:
        for book in BOOKS:
            assert [at for at, _ in _readings(whole, f"book:{book}")] == set_at
        _says_the_same_about_now(whole, window)


@pytest.mark.parametrize("first", ["older", "newer"])
@pytest.mark.parametrize("both", [False, True], ids=["one forecasts", "both forecast"])
@pytest.mark.parametrize("prices", [(0.55, 0.55), (0.4, 0.55)])
@pytest.mark.parametrize("status", ["live", "scheduled"])
async def test_a_price_over_seconds_before_the_window_opens_says_nothing_about_now(
    monkeypatch, status, prices, both, first
):
    """Checker's case. The window opens half way through a minute. In that minute one
    book's price ended and another book set one, and no book has moved since. One point
    stands for the minute, and it is the window's."""
    monkeypatch.setattr(ehc.time, "time", lambda: 1_000.0)
    _half_a_minute_later(monkeypatch)
    opens = NOW - timedelta(hours=24)
    set_at, over = opens - timedelta(seconds=25), opens - timedelta(seconds=10)
    older = _forecast(_book("draftkings", set_at, prices[0], over))
    newer = _book("fanduel", opens + timedelta(seconds=10), prices[1])
    if both:
        newer = _forecast(newer)
    rows = [older, newer] if first == "older" else [newer, older]
    engine, maker = await _rig(status, [*rows, *_venues()])
    window = await _read(maker, hours=24)
    wholes = [await _read(maker, word, hours=24) for word in ("all", "full")]
    async with _client(maker) as client:
        for word in ("all", "all", "full"):
            q = f"hours=24&range={word}"
            answer = await client.get(f"/api/events/{EVENT_ID}/history?{q}")
            wholes.append(json.loads(answer.content))
    await engine.dispose()

    assert [p["bookmaker_count"] for p in window["history"]] == [1]
    assert bool(window["pm_spread_data"]["projected_final"]) == both
    for whole in wholes:
        _says_the_same_about_now(whole, window)
        _ends_as_the_window(whole, window, 24)
        kept = _readings(whole, "book:draftkings")
        assert kept == [(set_at, prices[0])], "the chart loses no reading"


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
