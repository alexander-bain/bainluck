"""Savepoint-safe read helper for tomorrow's Oddly Fun mail reservation (#15245 Child C).

Kept strictly independent of ``app.utils.guess_daily`` so ``guess_daily`` and
``tasks.guess_daily`` can read reservations inside Postgres advisory-locked
transactions without forming an import cycle or aborting the outer transaction
when a minimal test schema omits ``durable_state_snapshots``.
"""

from __future__ import annotations

import contextlib
from datetime import date, datetime
from typing import Mapping

from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.durable_snapshots import read_snapshot
from app.utils.oddly_fun_spoiler_guard import (
    GAME_DAY_RESERVATION_IDENTITY_PREFIX,
    GAME_DAY_RESERVATION_MAX_AGE_S,
    GAME_DAY_RESERVATION_SCHEMA_VERSION,
    PublicStoryReservation,
)


class _SavepointRollback(Exception):
    """Internal control-flow signal to roll back the nested savepoint cleanly."""


def reservation_identity(target_day: date | str) -> str:
    """Canonical ``durable_state_snapshots.identity`` for one game day's mail reservation."""
    day_str = target_day.isoformat() if isinstance(target_day, date) else str(target_day).strip()
    return f"{GAME_DAY_RESERVATION_IDENTITY_PREFIX}{day_str}"


async def read_game_day_reservation_with_generation(
    db: AsyncSession,
    target_day: date | str,
    *,
    now: datetime | None = None,
) -> tuple[PublicStoryReservation | None, int | None]:
    """Read a game day's reserved public stories plus snapshot generation inside a savepoint."""
    identity = reservation_identity(target_day)
    begin_nested = getattr(db, "begin_nested", None)
    scope = begin_nested() if callable(begin_nested) else contextlib.nullcontext()
    try:
        async with scope:
            read = await read_snapshot(
                db,
                identity,
                expected_version=GAME_DAY_RESERVATION_SCHEMA_VERSION,
                max_age_s=GAME_DAY_RESERVATION_MAX_AGE_S,
                now=now,
            )
            if read.unavailable:
                raise _SavepointRollback()
    except (_SavepointRollback, OperationalError, ProgrammingError):
        return None, None

    if read.missing or not read.ok or read.envelope is None:
        return None, None
    payload = read.envelope.payload
    if not isinstance(payload, Mapping):
        return None, None
    parsed = PublicStoryReservation.from_dict(payload)
    if parsed is None:
        return None, None
    return parsed, read.envelope.generation


async def read_game_day_reservation(
    db: AsyncSession,
    target_day: date | str,
    *,
    now: datetime | None = None,
) -> PublicStoryReservation | None:
    """Read a game day's reserved public stories, or ``None`` when absent/unreadable."""
    reservation, _ = await read_game_day_reservation_with_generation(db, target_day, now=now)
    return reservation
