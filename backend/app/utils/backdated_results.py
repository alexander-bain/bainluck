"""Stored chance rows that hold a game's RESULT at a time before its start (#13766).

Until the release of #13850 (Nov 26, 2026) the writer put a finished game's
final number onto the newest ``win_prob_snapshots`` row it already had, and kept
that row's time. When a source had written nothing during the game, that row was
from before the start, so the stored history says the source knew the result in
advance: the full chart jumps to 99.9% before the game begins, and a settled
card can print it as the chance the market gave beforehand.

That writer left an exact mark, and all three parts are needed:

* the row's time is at or before the start;
* its end time (``valid_until``) is after the game, and from before the release;
* its number is a result: 99% or more, or 1% or less.

The release date is part of the rule. Since then an honest row from before the
start is also closed after the game, but it keeps the number it had.

Readers leave such a row out, so the reading before it is used. Stored rows are
not changed.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

#: The release that stopped the old writer finished at 21:55 UTC.
OLD_WRITER_RETIRED_AT = datetime(2026, 11, 26, 22, 0, tzinfo=timezone.utc)

#: "After the game" where a reader holds only the start. An honest row from
#: before the start is closed by the first reading of the game, minutes in.
CLOSED_AFTER_THE_GAME = timedelta(minutes=30)

RESULT_CHANCE = 0.99


def _utc(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def old_writer_reached(start: Any) -> bool:
    """Whether a game with this start can hold such a row at all."""
    start = _utc(start)
    return start is not None and start < OLD_WRITER_RETIRED_AT


def result_written_before_start(row: Any, start: Any, finished: Any = None) -> bool:
    """Whether this stored row is a result wearing a time from before the start."""
    start = _utc(start)
    captured = _utc(getattr(row, "captured_at", None))
    closed = _utc(getattr(row, "valid_until", None))
    home = getattr(row, "home_win_probability", None)
    if start is None or captured is None or closed is None or home is None:
        return False
    finished = _utc(finished)
    if finished is None or finished <= start:
        finished = start + CLOSED_AFTER_THE_GAME
    return (
        captured <= start
        and finished <= closed < OLD_WRITER_RETIRED_AT
        and not 1 - RESULT_CHANCE < float(home) < RESULT_CHANCE
    )


#: The same rule for the two statements in ``prematch_reading``, over ``s`` (the
#: stored row) and ``t.cutoff`` (the start). ``IS NOT TRUE`` keeps a row whose
#: end time is NULL. It reads only the row the seek has already fetched, so the
#: index seek is unchanged; at most one row per game and source is stepped over.
NOT_A_BACKDATED_RESULT_SQL = f"""(
              s.valid_until > t.cutoff + interval '{int(CLOSED_AFTER_THE_GAME.total_seconds())} seconds'
              AND s.valid_until < to_timestamp({int(OLD_WRITER_RETIRED_AT.timestamp())})
              AND (s.home_win_probability >= {RESULT_CHANCE}
                   OR s.home_win_probability <= {1 - RESULT_CHANCE:.2f})
          ) IS NOT TRUE"""
