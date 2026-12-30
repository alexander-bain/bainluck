"""How the crowd does on the first ten cards of the Daily (#15273).

After card 10 a player is compared with the average of everyone who got that far.

- What is kept is one row per day: how many players got 0, 1, ... 10 of the first ten right.
  A browser sends that one number and the day of its cards. No person, device, session,
  address or answer is sent or stored (608: A), and any other field is refused.
- The average is always worked out from real games. Until ``MIN_PLAYERS`` people have got to
  card 10 that day it is the past week's, and the reply says which one it is. With too few
  games in the week too there is no average at all.
- A day from before this count existed is read from its finished games (``guess_group_entries``)
  instead, each game once, as the public board does. A day with a count never is: the board also
  holds games finished in a tab opened to look at a version, and nothing on them says so.
- The row lives in the existing ``durable_snapshots`` table. Each stored count writes one
  ``guess_crowd_count`` line with the day's totals to the private server log.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
import logging
import time
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import GuessDailyEdition, GuessGroupEntry
from app.routes import guess, guess_funnel
from app.services import get_db_rw
from app.services.durable_snapshots import (
    STATUS_CAS_MISS,
    publish_cas_snapshot,
    read_snapshot,
)
from app.utils.durable_state import DurableEnvelope, generation_for
from app.utils.guess_daily import full_points, is_tap, points_for

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/guess/crowd", tags=["Guess Crowd"])

CARDS = 10
#: Fewer players than this are not a crowd.
MIN_PLAYERS = 25
WEEK_DAYS = 7

SNAPSHOT_PREFIX = "guess-crowd:"
SCHEMA_VERSION = "1"
MAX_CAS_RETRIES = 6

#: One address may send this many counts in the window: a household, not a script.
SEND_LIMIT = 20
SEND_WINDOW_S = 600

REPLY_TTL_S = 60
FINISHED_TTL_S = 3600
_replies: dict[date, tuple[float, dict[str, Any]]] = {}
_finished: dict[date, tuple[float, dict[date, list[int]]]] = {}


def _reset_caches_for_tests() -> None:
    _replies.clear()
    _finished.clear()


class CrowdCountIn(BaseModel):
    """One player's first ten cards. Any other field is refused."""

    model_config = ConfigDict(extra="forbid")

    day: date
    cards: Literal[10]
    right: int = Field(ge=0, le=CARDS, strict=True)


def snapshot_identity(day: date) -> str:
    return f"{SNAPSHOT_PREFIX}{day.isoformat()}"


def _open_day(day: date) -> bool:
    """Today's cards, or yesterday's for a game that ran past midnight."""
    today = guess_funnel._today_pt()
    return today - timedelta(days=1) <= day <= today


def counts_of(payload: Any) -> list[int]:
    """How many players got each number right, from 0 to ten. Anything unreadable is nobody."""
    stored = payload.get("right_of_10") if isinstance(payload, Mapping) else None
    if not isinstance(stored, list) or len(stored) != CARDS + 1:
        return [0] * (CARDS + 1)
    return [n if type(n) is int and n > 0 else 0 for n in stored]


def right_in(counts: Sequence[int]) -> int:
    """Every right answer these players gave, together."""
    return sum(right * n for right, n in enumerate(counts))


def right_of_first_ten(pack: Any, answers: Any) -> Optional[int]:
    """How many of the first ten a finished game got, or None when that can't be read."""
    cards = pack.get("cards") if isinstance(pack, Mapping) else None
    if not isinstance(cards, list) or len(cards) < CARDS:
        return None
    if not isinstance(answers, list) or len(answers) != len(cards):
        return None
    first = cards[:CARDS]
    if not all(isinstance(card, Mapping) and is_tap(card) for card in first):
        return None
    return sum(points_for(card, guess) == full_points(card) for card, guess in zip(first, answers))


async def _stored_counts(db: AsyncSession, day: date) -> Optional[list[int]]:
    """The day's count, or None when that day has none. A count that can't be read ends the request:
    it is not a day without one, and an average that leaves it out would not be the crowd's."""
    read = await read_snapshot(
        db, snapshot_identity(day), expected_version=SCHEMA_VERSION, max_age_s=float("inf")
    )
    if read.missing:
        return None
    if not read.ok or read.envelope is None:
        raise HTTPException(status_code=503, detail="The crowd can't be read right now.")
    return counts_of(read.envelope.payload)


async def _finished_counts(db: AsyncSession, day: date) -> dict[date, list[int]]:
    """The seven days before ``day``, from the games people finished. Each game counts once."""
    held = _finished.get(day)
    if held is not None and time.monotonic() < held[0]:
        return held[1]
    since = day - timedelta(days=WEEK_DAYS)
    packs = {
        row.day_pt: row.pack_json
        for row in (
            await db.execute(
                select(GuessDailyEdition.day_pt, GuessDailyEdition.pack_json).where(
                    GuessDailyEdition.day_pt >= since, GuessDailyEdition.day_pt < day
                )
            )
        ).all()
    }
    rows = (
        await db.execute(
            select(
                GuessGroupEntry.day_pt, GuessGroupEntry.answers, GuessGroupEntry.step_times
            ).where(
                GuessGroupEntry.day_pt >= since,
                GuessGroupEntry.day_pt < day,
                GuessGroupEntry.hidden_at.is_(None),
            )
        )
    ).all()
    out: dict[date, list[int]] = defaultdict(lambda: [0] * (CARDS + 1))
    seen: set[tuple[date, str, str]] = set()
    for row in rows:
        # The same game is stored once for every group it was sent to.
        game = (row.day_pt, repr(row.answers), repr(row.step_times))
        if game in seen:
            continue
        seen.add(game)
        right = right_of_first_ten(packs.get(row.day_pt), row.answers)
        if right is not None:
            out[row.day_pt][right] += 1
    _finished.clear()
    _finished[day] = (time.monotonic() + FINISHED_TTL_S, dict(out))
    return _finished[day][1]


async def _week_counts(db: AsyncSession, day: date) -> list[int]:
    finished = await _finished_counts(db, day)
    week = [0] * (CARDS + 1)
    for back in range(1, WEEK_DAYS + 1):
        earlier = day - timedelta(days=back)
        counts = await _stored_counts(db, earlier)
        if counts is None:
            counts = finished.get(earlier, [0] * (CARDS + 1))
        week = [a + b for a, b in zip(week, counts)]
    return week


@router.get("")
async def get_crowd(
    response: Response,
    day: date = Query(),
    db: AsyncSession = Depends(get_db_rw),
) -> dict[str, Any]:
    """The average to beat on the first ten cards, and which games it is from.

    It is sent as its two whole numbers, all right answers and all players, so that a player who is
    just above or below it is never told they tied.
    """
    if not _open_day(day):
        raise HTTPException(status_code=404, detail="No crowd for that day.")
    held = _replies.get(day)
    if held is not None and time.monotonic() < held[0]:
        reply = held[1]
    else:
        source, counts = "today", await _stored_counts(db, day) or []
        if sum(counts) < MIN_PLAYERS:
            source, counts = "week", await _week_counts(db, day)
        if sum(counts) < MIN_PLAYERS:
            source, counts = "none", []
        reply = {
            "day": day.isoformat(),
            "cards": CARDS,
            "source": source,
            "players": sum(counts),
            "right": right_in(counts),
        }
        for old in [d for d in _replies if d < day - timedelta(days=1)]:
            _replies.pop(old, None)
        _replies[day] = (time.monotonic() + REPLY_TTL_S, reply)
    response.headers["Cache-Control"] = f"public, max-age={REPLY_TTL_S}"
    return reply


async def _enforce_send_limit(request: Request) -> None:
    now_s = int(time.time())
    salt = await guess._get_daily_rate_limit_salt(now_s)
    bucket = guess._ephemeral_client_bucket(request, salt)
    if await guess._hit_window(f"crowd:{bucket}", SEND_WINDOW_S, now_s) > SEND_LIMIT:
        raise HTTPException(status_code=429, detail="Too many counts from here right now.")


@router.post("", status_code=202)
async def add_to_crowd(
    body: CrowdCountIn,
    request: Request,
    db: AsyncSession = Depends(get_db_rw),
) -> dict[str, Any]:
    """Add one player's first ten cards to the day's totals."""
    if not _open_day(body.day):
        raise HTTPException(status_code=422, detail="That day is over.")
    await _enforce_send_limit(request)
    identity = snapshot_identity(body.day)
    status = "error"
    for _ in range(MAX_CAS_RETRIES):
        read = await read_snapshot(
            db, identity, expected_version=SCHEMA_VERSION, max_age_s=float("inf")
        )
        if not read.ok and not read.missing:
            # Unreachable or unreadable. Refuse the count rather than write over the day.
            status = read.status
            break
        held = read.envelope
        counts = counts_of(held.payload if held is not None else None)
        counts[body.right] += 1
        expected = held.generation if held is not None else None
        now = guess_funnel._now_utc()
        generation = generation_for(now)
        if expected is not None:
            generation = max(generation, expected + 1)
        result = await publish_cas_snapshot(
            db,
            DurableEnvelope.build(
                identity=identity,
                schema_version=SCHEMA_VERSION,
                payload={"right_of_10": counts},
                generated_at=now,
                generation=generation,
                complete=True,
                source="guess_crowd",
            ),
            expected_generation=expected,
        )
        status = str(result.get("status") or "error")
        if status == "ok":
            logger.info(
                "guess_crowd_count day_pt=%s players=%d right=%d",
                body.day.isoformat(),
                sum(counts),
                right_in(counts),
            )
            return {"accepted": True}
        if status != STATUS_CAS_MISS:
            break
    logger.warning("guess_crowd_refused day_pt=%s status=%s", body.day.isoformat(), status)
    raise HTTPException(status_code=503, detail="This count may not have been stored.")
