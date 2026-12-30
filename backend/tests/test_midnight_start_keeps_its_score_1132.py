"""#1132: a game that starts at midnight Eastern keeps its live score and its final.

A 7 PM tip-off in Honolulu is 12:00 AM in New York. ESPN keeps that game on the board of
the evening before, and we asked only for the board of the new day. So its score was read
for ten minutes, until ESPN's undated board rolled over, and then never again: one Hawai'i
game sat at "suspended, 4-6" and another kept 3-0 as its final.

Invented teams and ids, dates in 2020.
"""

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services.espn_api import ESPNEvent, ESPNTeam
from app.tasks import espn_sync
from app.tasks.data_quality_watchdog import CHECKS
from app.utils.espn_helpers import match_event_to_espn, update_event_fields_from_espn
from app.utils.event_completion import (
    authority_board_day_has_rolled,
    espn_board_date,
    espn_board_days,
)
from scripts.repair_event_final_scores import _boards_for_slate

NCAAB = "basketball_ncaab"
TIP_OFF = datetime(2020, 12, 23, 5, 0, tzinfo=timezone.utc)  # 12:00 AM Eastern
EVENING, OWN_DAY = "20201222", "20201223"
GAME = "401900001"


def _utc(hour, minute=0, day=23):
    return datetime(2020, 12, day, hour, minute, tzinfo=timezone.utc)


# ── which boards a start may be on ───────────────────────────────────────────


@pytest.mark.parametrize(
    "start, days",
    [
        (TIP_OFF, (EVENING, OWN_DAY)),  # 12:00 AM Eastern
        (_utc(10, 59), (EVENING, OWN_DAY)),  # 5:59 AM
        (_utc(11), (OWN_DAY,)),  # 6:00 AM
        (_utc(4, 59), (EVENING,)),  # 11:59 PM the evening before
        (_utc(20), (OWN_DAY,)),
        (
            datetime(2020, 7, 1, 4, 0, tzinfo=timezone.utc),
            ("20200630", "20200701"),
        ),  # summer
        (datetime(2021, 1, 1, 5, 0, tzinfo=timezone.utc), ("20201231", "20210101")),
    ],
)
def test_the_board_days_of_a_start(start, days):
    assert espn_board_days(start) == days
    assert espn_board_date(start) == days[-1]


def test_the_undated_board_has_rolled_for_it_from_the_start():
    assert authority_board_day_has_rolled(TIP_OFF, TIP_OFF + timedelta(minutes=10))
    # An ordinary afternoon game is still on today's board.
    assert not authority_board_day_has_rolled(_utc(20), _utc(23))


# ── the live pass ────────────────────────────────────────────────────────────


def _team(name):
    return ESPNTeam(
        espn_id="1",
        name=name,
        abbreviation=name[:3].upper(),
        display_name=name,
        short_name=name,
        nickname=None,
        primary_color=None,
        secondary_color=None,
        logo_url=None,
        logo_url_dark=None,
        record=None,
    )


def _on_board(
    espn_id=GAME,
    home=41,
    away=38,
    status="in",
    start=TIP_OFF,
    teams=("Ridge Otters", "Harbor Gulls"),
):
    return ESPNEvent(
        espn_id=espn_id,
        name=" at ".join(teams),
        short_name=None,
        date=start,
        status=status,
        status_detail="Final" if status == "post" else "2nd Half",
        period=2,
        clock="0:00" if status == "post" else "9:30",
        home_team=_team(teams[1]),
        away_team=_team(teams[0]),
        home_score=home,
        away_score=away,
        venue=None,
        broadcasts=[],
        home_win_probability=None,
    )


def _row(
    status="live", espn_id=GAME, start=TIP_OFF, home=6, away=4, sport=NCAAB, event_id=1
):
    return SimpleNamespace(
        id=event_id,
        sport=SimpleNamespace(id=1, key=sport),
        sport_id=1,
        espn_id=espn_id,
        home_team_name="Harbor Gulls",
        away_team_name="Ridge Otters",
        home_team_normalized=None,
        away_team_normalized=None,
        home_team_alt_names=None,
        away_team_alt_names=None,
        home_team_id=None,
        away_team_id=None,
        commence_time=start,
        commence_time_source=None,
        status=status,
        home_score=home,
        away_score=away,
        period=None,
        game_clock=None,
        broadcast=None,
        broadcast_info=None,
        completed_at=None,
        llm_importance=None,
        win_probability_sources=None,
        espn_win_prob_home=None,
    )


class _Rows:
    rowcount = 1

    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return self

    def all(self):
        return self.rows


class _Session:
    """Answers the pass's first read with ``rows``; keeps what it writes."""

    def __init__(self, rows):
        self.rows, self.written = [rows], {}

    async def execute(self, statement, *_a, **_k):
        if str(statement).lstrip().upper().startswith("SELECT"):
            return _Rows(self.rows.pop(0) if self.rows else [])
        self.written.update(statement.compile().params)
        return _Rows([])

    def add(self, _obj):
        pass

    async def flush(self):
        pass


class _Espn:
    def __init__(self, boards):
        self.boards, self.asked = boards, []

    async def get_scoreboard(self, sport_key, date=None, groups=None):
        self.asked.append(date)
        return self.boards.get(date, [])


def _live_pass(row, boards):
    """One live pass over ``row``, the undated board already on the new day."""
    espn, stats, scored = (
        _Espn(boards),
        {"events_synced": 0, "events_updated": 0, "errors": []},
        [],
    )

    async def _nothing(*_a, **_k):
        return None

    async def _score(session, event, ee, claimed, stats, *, observed_at=None):
        scored.append((event.id, ee.espn_id, ee.home_score, ee.away_score))
        return True

    async def _dated(sport_key, day):
        return await espn.get_scoreboard(sport_key, date=day)

    asyncio.run(
        espn_sync._process_live_sport(
            _Session([row]),
            NCAAB,
            [
                _on_board(
                    "401900099", start=_utc(20), teams=("Mesa Foxes", "Cove Herons")
                )
            ],
            stats,
            TIP_OFF - timedelta(hours=6),
            TIP_OFF - timedelta(hours=5),
            espn_sync.espn_team_matches,
            _nothing,
            _nothing,
            match_event_to_espn,
            _score,
            _nothing,
            _nothing,
            _nothing,
            dated_board_fetcher=_dated,
        )
    )
    assert stats["errors"] == []
    return scored, espn.asked


def test_the_score_keeps_coming_after_the_board_rolls_over():
    scored, asked = _live_pass(_row(), {EVENING: [_on_board()], OWN_DAY: []})
    assert scored == [(1, GAME, 41, 38)]
    assert asked == [EVENING], "found on the evening's board, so one read and no more"


def test_a_morning_match_filed_under_its_own_day_is_still_found():
    scored, asked = _live_pass(_row(), {EVENING: [], OWN_DAY: [_on_board()]})
    assert scored == [(1, GAME, 41, 38)]
    assert asked == [EVENING, OWN_DAY]


def test_an_ordinary_game_still_costs_one_board():
    row = _row(start=_utc(20))
    scored, asked = _live_pass(row, {OWN_DAY: [_on_board(start=_utc(20))]})
    assert scored and asked == [OWN_DAY]


def test_an_earlier_game_of_the_same_two_teams_is_never_taken():
    """7 PM and midnight Eastern, one after the other: the evening's board holds the first."""
    first = _on_board("401900555", start=_utc(0), status="post")
    scored, _ = _live_pass(_row(), {EVENING: [first]})
    assert scored == []
    scored, asked = _live_pass(_row(espn_id=None), {EVENING: [first], OWN_DAY: []})
    assert scored == [] and asked == [
        OWN_DAY
    ], "no ESPN id, so the evening before is not asked"


# ── the late settle, soon after and days after ───────────────────────────────


def _settle(arm, rows, boards, now):
    session, espn = _Session(rows), _Espn(boards)
    stats = {"authority_dark_sports": 0, "errors": []}
    asyncio.run(arm(session, espn, now, stats, update_event_fields_from_espn))
    assert stats["errors"] == []
    return session, espn, stats


@pytest.mark.parametrize(
    "arm, hours",
    [
        (espn_sync._settle_authority_stragglers, 3),
        (espn_sync._settle_deep_authority_stragglers, 72),
    ],
)
def test_it_settles_at_espns_final(arm, hours):
    row = _row("suspended")
    boards = {EVENING: [_on_board(home=81, away=70, status="post")], OWN_DAY: []}
    session, espn, _ = _settle(arm, [row], boards, TIP_OFF + timedelta(hours=hours))
    assert row.status == "completed"
    assert (session.written["home_score"], session.written["away_score"]) == (81, 70)
    assert espn.asked == [EVENING, OWN_DAY]


def test_a_game_on_neither_board_is_left_alone():
    row = _row("suspended")
    boards = {EVENING: [_on_board("401900555", home=9, away=1, status="post")]}
    _settle(
        espn_sync._settle_authority_stragglers,
        [row],
        boards,
        TIP_OFF + timedelta(hours=3),
    )
    assert row.status == "suspended" and (row.home_score, row.away_score) == (6, 4)


def test_the_late_settle_keeps_its_board_limit():
    """Two boards for a late start count as two against the limit of the pass."""
    rows = [
        _row(
            "suspended",
            espn_id=f"4019{i:05d}",
            start=TIP_OFF - timedelta(days=i),
            event_id=i,
        )
        for i in range(4)
    ]
    now = TIP_OFF + timedelta(days=5)
    _, espn, _ = _settle(espn_sync._settle_deep_authority_stragglers, rows, {}, now)
    assert len(espn.asked) == espn_sync.MAX_DEEP_STRAGGLER_BOARDS_PER_PASS


# ── the attended score repair ────────────────────────────────────────────────


def test_the_score_repair_finds_the_game_on_the_evening_board():
    other = _on_board("401900555", status="post")
    espn = _Espn(
        {EVENING: [_on_board(home=81, away=70, status="post"), other], OWN_DAY: []}
    )
    board = asyncio.run(
        _boards_for_slate(espn, NCAAB, TIP_OFF.date(), [_row("completed")])
    )
    # Only the game this bucket holds the id of: nothing else can be proposed by name.
    assert [(game.espn_id, game.home_score) for game in board] == [(GAME, 81)]


def test_the_score_repair_reads_one_board_for_an_ordinary_slate():
    espn = _Espn({OWN_DAY: [_on_board(start=_utc(20), status="post")]})
    row = _row("completed", espn_id="401900777", start=_utc(20))
    asyncio.run(_boards_for_slate(espn, NCAAB, TIP_OFF.date(), [row]))
    assert espn.asked == [OWN_DAY]


def test_the_score_repair_claims_nothing_when_a_board_is_dark():
    espn = _Espn({OWN_DAY: [], EVENING: None})
    assert (
        asyncio.run(_boards_for_slate(espn, NCAAB, TIP_OFF.date(), [_row("completed")]))
        is None
    )


# ── the alarm ────────────────────────────────────────────────────────────────


def _alarm(*readings, now=datetime(2020, 12, 23, 6, 0, tzinfo=timezone.utc)):
    """The check's own SQL over one live game. Each reading: source, first, last seen."""
    sql = next(
        check["query"] for check in CHECKS if check["name"] == "espn_capture_gap"
    )
    stamp = "%Y-%m-%d %H:%M:%S"
    sql = sql.replace(
        "NOW() - INTERVAL '15 minutes'", f"'{now - timedelta(minutes=15):{stamp}}'"
    )
    sql = sql.replace("GREATEST(", "MAX(")  # SQLite's two-value MAX
    assert "NOW()" not in sql and "INTERVAL" not in sql
    db = sqlite3.connect(":memory:")
    db.executescript(
        "CREATE TABLE sports (id, key); CREATE TABLE events (id, sport_id, status, espn_id);"
        "CREATE TABLE win_prob_snapshots (event_id, source, captured_at, valid_until);"
        f"INSERT INTO sports VALUES (1, '{NCAAB}');"
        f"INSERT INTO events VALUES (1, 1, 'live', '{GAME}');"
    )
    for source, first, last in readings:
        seen = [
            None if minutes is None else f"{now - timedelta(minutes=minutes):{stamp}}"
            for minutes in (first, last)
        ]
        db.execute(
            "INSERT INTO win_prob_snapshots VALUES (1, ?, ?, ?)", (source, *seen)
        )
    return db.execute(sql).fetchone()[0]


def test_espn_going_quiet_while_we_still_read_the_game_is_no_alarm():
    assert _alarm(("espn", 50, None), ("stat_model", 1, None)) == 0


def test_a_number_that_holds_still_is_no_alarm():
    assert _alarm(("espn", 40, 1)) == 0


def test_a_game_nobody_reads_any_more_is_an_alarm():
    assert _alarm(("espn", 50, 49), ("stat_model", 50, None)) == 1
    # A venue's price is not a reading of the game.
    assert _alarm(("espn", 50, None), ("kalshi", 1, None)) == 1


def test_a_game_espn_never_covered_is_not_counted():
    assert _alarm(("stat_model", 50, None)) == 0
