"""One game's newest sportsbook rows, read from that game's rows only (#14141).

The plain way to ask, ``WHERE event_id = X ORDER BY captured_at DESC LIMIT 1``, leaves PostgreSQL
a choice: read the game's own rows, or walk the whole table back through time until a row of that
game turns up. For a game no sportsbook has priced none ever does. In one December day 46 of those
walks took 6.5 hours of the database's time, up to 30 minutes each.

A ``MATERIALIZED`` read of the game's rows takes the second choice away. Lookups that also name
the book do not need this: ``(event_id, bookmaker, captured_at)`` is an index.
"""

from __future__ import annotations

from sqlalchemy import CTE, Select, select

from app.models.models import OddsSnapshot


def _rows_of_one_game(event_id: int, *columns, priced_only: bool) -> CTE:
    rows = select(OddsSnapshot.captured_at, *columns).where(
        OddsSnapshot.event_id == event_id
    )
    if priced_only:
        rows = rows.where(OddsSnapshot.home_win_probability.isnot(None))
    return rows.cte("event_prices").prefix_with("MATERIALIZED", dialect="postgresql")


def newest_book_price_query(event_id: int) -> Select[tuple[float]]:
    """The home chance on the game's newest row that has one. No such row, no result."""
    rows = _rows_of_one_game(
        event_id, OddsSnapshot.home_win_probability, priced_only=True
    )
    return (
        select(rows.c.home_win_probability).order_by(rows.c.captured_at.desc()).limit(1)
    )


def newest_book_rows_query(event_id: int, *, limit: int) -> Select[tuple[OddsSnapshot]]:
    """The game's ``limit`` newest rows, newest first."""
    rows = _rows_of_one_game(event_id, OddsSnapshot.id, priced_only=False)
    newest = select(rows.c.id).order_by(rows.c.captured_at.desc()).limit(limit)
    return (
        select(OddsSnapshot)
        .where(OddsSnapshot.id.in_(newest))
        .order_by(OddsSnapshot.captured_at.desc())
    )
