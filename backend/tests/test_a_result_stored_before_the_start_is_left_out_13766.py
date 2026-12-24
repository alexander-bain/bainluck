"""#13766: a finished game's page never says a source knew the result beforehand.

Until Nov 26, 2026 the writer put a finished game's final number onto the newest
row it had and kept that row's time. For a source that wrote nothing during the
game that row was from before the start. The rows stay as they are; the chart and
the before-the-game number leave them out.
"""

import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.routes.events import get_event_odds_history
from app.services.finished_event_history import build_fingerprint
from app.utils.backdated_results import (
    NOT_A_BACKDATED_RESULT_SQL,
    OLD_WRITER_RETIRED_AT,
    result_written_before_start,
)
from app.utils.prematch_reading import PREMATCH_PRIOR_SQL, PREMATCH_PRIOR_TOP1_SQL
from tests.test_history_window_stale_open_event import (
    _datetime_params,
    _DispatchingSession,
    _Result,
)

START = datetime(2020, 3, 7, 20, 0, tzinfo=timezone.utc)
FINISH = START + timedelta(hours=3)


def row(minutes, home, closed, *, source="kalshi", start=START):
    """One stored row, `minutes` from the start, closed at `closed`."""
    return SimpleNamespace(
        id=1,
        event_id=13766,
        source=source,
        captured_at=start + timedelta(minutes=minutes),
        valid_until=closed,
        home_win_probability=home,
        away_win_probability=None if home is None else round(1 - home, 4),
        draw_probability=None,
        game_state=None,
    )


AFTER = FINISH + timedelta(minutes=12)


@pytest.mark.parametrize(
    "stored, damaged",
    [
        (row(-9, 0.999, AFTER), True),
        (row(-9, 0.001, AFTER), True),
        (row(-9, 1.0, AFTER), True),
        (row(0, 0.99, FINISH), True),
        # A true 99.5% favourite: the row ended when the game's first came in.
        (row(-9, 0.995, START - timedelta(minutes=2)), False),
        (row(-9, 0.995, START + timedelta(minutes=4)), False),
        # An honest number that was still the newest one when the game ended.
        (row(-9, 0.62, AFTER), False),
        # The result, at the time it was seen.
        (row(181, 0.999, AFTER), False),
        (row(-9, 0.999, None), False),
        (row(-9, None, AFTER), False),
    ],
)
def test_which_rows_are_results_wearing_an_earlier_time(stored, damaged):
    assert result_written_before_start(stored, START, FINISH) is damaged


def test_without_a_finish_time_half_an_hour_after_the_start_stands_in():
    late = row(-9, 0.999, START + timedelta(minutes=31))
    assert result_written_before_start(late, START) is True
    assert result_written_before_start(late, START, START - timedelta(days=1)) is True
    early = row(-9, 0.999, START + timedelta(minutes=29))
    assert result_written_before_start(early, START) is False
    assert result_written_before_start(late, None) is False


def test_a_row_the_new_writer_closed_keeps_its_place():
    """Since the fix a row from before the start is closed after the game too."""
    start = OLD_WRITER_RETIRED_AT - timedelta(hours=2)
    before = row(-9, 0.995, OLD_WRITER_RETIRED_AT - timedelta(seconds=1), start=start)
    after = row(-9, 0.995, OLD_WRITER_RETIRED_AT, start=start)
    assert result_written_before_start(before, start) is True
    assert result_written_before_start(after, start) is False


def _finished_game(**over):
    game = {
        "id": 13766,
        "status": "completed",
        "commence_time": START,
        "commence_time_source": "espn",
        "external_id": "espn-1",
        "completed_at": FINISH,
        "home_team_name": "Harbor City",
        "away_team_name": "Pine Ridge",
        "home_score": 71,
        "away_score": 64,
        "sport": SimpleNamespace(key="basketball_nba"),
        "sport_id": 1,
        "box_score_data": None,
        "win_probability_sources": {},
    }
    return SimpleNamespace(**{**game, **over})


class _FinishedSession(_DispatchingSession):
    """A finished game's chart read is capped at the end, not cut at the start."""

    async def execute(self, statement, *args, **kwargs):
        if "FROM win_prob_snapshots" in str(statement):
            caps = _datetime_params(statement)
            assert caps, "a finished game's read must keep its end cap"
            return _Result(r for r in self.win_prob_rows if r.captured_at <= min(caps))
        return await super().execute(statement, *args, **kwargs)


async def _chart(game, rows):
    return await get_event_odds_history(
        event_id=game.id,
        hours=48,
        response=MagicMock(headers={}),
        db=_FinishedSession(game, rows),
    )


def _drawn(payload, source):
    """The source's line up to the finish, where the page puts the result itself."""
    return [
        point["home_probability"]
        for point in payload["win_prob_history"][source]
        if datetime.fromisoformat(point["timestamp"]) < FINISH
    ]


async def test_the_full_chart_draws_the_reading_before_it_instead():
    rows = [
        # A source that wrote nothing during the game: its last row took the result.
        row(-600, 0.58, START - timedelta(minutes=30), source="stat_model"),
        row(-30, 0.999, AFTER, source="stat_model"),
        # A source that followed the game: its result stands at the finish.
        row(-60, 0.60, START + timedelta(minutes=1)),
        row(60, 0.71, FINISH),
        row(180, 0.999, AFTER),
    ]
    stored = [(r.captured_at, r.home_win_probability) for r in rows]

    payload = await _chart(_finished_game(), rows)

    assert _drawn(payload, "stat_model") == [0.58]
    assert _drawn(payload, "kalshi") == [0.60, 0.71]
    assert payload["win_prob_history"]["kalshi"][-1]["home_probability"] >= 0.99
    assert [(r.captured_at, r.home_win_probability) for r in rows] == stored


async def test_a_heavy_favourites_own_reading_stays_on_the_chart():
    rows = [
        row(-60, 0.995, START + timedelta(minutes=1)),
        row(60, 0.997, FINISH),
        row(180, 0.999, AFTER),
    ]
    payload = await _chart(_finished_game(), rows)
    assert _drawn(payload, "kalshi") == [0.995, 0.997]


async def test_a_start_that_is_really_the_expected_end_keeps_the_games_last_point():
    """Kalshi's stand-in start is when the contract should resolve, so the last
    honest points of the game are stored before it."""
    from app.routes.events import (
        KALSHI_OCCURRENCE_TIMED_SOURCES,
        _commence_time_is_venue_expiration,
    )

    game = _finished_game(
        external_id=None,
        commence_time_source=min(KALSHI_OCCURRENCE_TIMED_SOURCES),
    )
    assert _commence_time_is_venue_expiration(game)
    rows = [row(-60, 0.71, START - timedelta(minutes=9)), row(-9, 0.999, AFTER)]
    payload = await _chart(game, rows)
    assert _drawn(payload, "kalshi")[:2] == [0.71, 0.999]


def test_both_statements_carry_the_rule_and_no_new_bind():
    for statement in (PREMATCH_PRIOR_SQL, PREMATCH_PRIOR_TOP1_SQL):
        inside = statement.split("CROSS JOIN LATERAL", 1)[1].split("ORDER BY", 1)[0]
        assert NOT_A_BACKDATED_RESULT_SQL in inside
        assert set(re.findall(r":(\w+)", statement)) == {"ids", "cutoffs", "sources"}
    epoch = int(re.search(r"to_timestamp\((\d+)\)", NOT_A_BACKDATED_RESULT_SQL)[1])
    assert datetime.fromtimestamp(epoch, timezone.utc) == OLD_WRITER_RETIRED_AT


def test_only_a_chart_that_can_hold_such_a_row_is_rebuilt():
    def key(start):
        game = _finished_game(commence_time=start, completed_at=start)
        return build_fingerprint(game, [], [13766], {})

    old, new = key(START), key(OLD_WRITER_RETIRED_AT)
    assert old["backdated_results"] == "left_out"
    assert "backdated_results" not in new
