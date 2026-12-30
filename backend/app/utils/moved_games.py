"""#15307: an old link to a game that was merged away leads to that game.

**SHIP: a person who opens an old link to a game that was moved lands on the
game, not on "Event not found".** (Pillar: MATCHING.)

When two rows are proven to be one game, the merge moves everything onto the
survivor and deletes the other row. A link to the deleted id then answered 404,
although the game was on the site under its new id.

Nothing here compares teams, names or times (ruling 048). The record is the merge's
own: ``market_link_changes`` rows with outcome ``superseded_by_twin_merge``, one for
each market a merge moved, with the old and the new game id. Every merge that moves a
market writes them, old and new alike. A merge of a game without any market leaves no
record, and its old link stays "not found".

A market that was only RELINKED to another game is no such record: it moves when
its first link was wrong, which says the two games are different.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Event, MarketLinkChange
from app.utils.event_completion import is_retired_event_status
from app.utils.match_receipts import OUTCOME_SUPERSEDED_BY_TWIN_MERGE

#: A survivor can itself be merged later. Real chains are one or two long.
MAX_MOVES = 5

#: The one link #15307 was opened for, in case its merge left no record. ESPN's
#: own game id joins the pair (401817088, "Rescheduled from Sep. 26"; #8547).
#: Asked last.
CONFIRMED_BEFORE_THE_RECORD = {15316409: 15318575}


def merged_into_statement(event_id: int):
    """Every game a merge moved ``event_id``'s markets to."""
    return (
        select(MarketLinkChange.new_event_id)
        .where(
            MarketLinkChange.previous_event_id == event_id,
            MarketLinkChange.outcome == OUTCOME_SUPERSEDED_BY_TWIN_MERGE,
            MarketLinkChange.new_event_id.is_not(None),
        )
        .distinct()
    )


async def _status(db: AsyncSession, event_id: int) -> tuple[bool, Optional[str]]:
    row = (
        await db.execute(select(Event.id, Event.status).where(Event.id == event_id))
    ).first()
    return (False, None) if row is None else (True, row[1])


async def _survivor_of(db: AsyncSession, event_id: int) -> Optional[int]:
    ids = list((await db.execute(merged_into_statement(event_id))).scalars().all())
    if len(ids) == 1:
        return int(ids[0])
    if ids:
        return None  # two answers are no answer
    return CONFIRMED_BEFORE_THE_RECORD.get(event_id)


async def moved_game_id(db: AsyncSession, event_id: int) -> Optional[int]:
    """The id a removed game is served under now, or None.

    None when the game is still here (its own page is the right one), when no
    merge recorded it, when the records disagree, or when the survivor is gone
    or taken off the schedule too.
    """
    exists, _ = await _status(db, event_id)
    if exists:
        return None
    seen = {event_id}
    current = event_id
    for _ in range(MAX_MOVES):
        survivor = await _survivor_of(db, current)
        if survivor is None or survivor in seen:
            return None
        exists, status = await _status(db, survivor)
        if exists:
            return None if is_retired_event_status(status) else survivor
        seen.add(survivor)
        current = survivor
    return None
