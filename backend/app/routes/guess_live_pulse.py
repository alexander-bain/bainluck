"""What happened to the Daily's cards since the edition was made, and the games that a player can
call for tonight (#15273). Reads only.

Every answer is the same for everybody. It takes no cookie, account or address, and stores nothing
about the visit: a player's call stays in their browser. One build serves everyone for a while.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Event, FuturesMarket, FuturesOutcome, GuessDailyEdition
from app.routes import feed, feed_prices
from app.services import get_db
from app.utils.guess_daily import PT_TZ, load_site_market_details, today_pt
from app.utils.guess_live_pulse import (
    MAX_ITEMS,
    call_state,
    find_follow_ups,
    frozen_answers,
    is_settled,
    tonight_games,
    with_card_numbers,
)
from app.utils.rate_limit import _get_async_rl_redis

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/guess/daily", tags=["Guess Live Pulse"])

CACHE_SECONDS = 60
CACHE_PREFIX = "guess_pub:live_pulse:v2:"
TONIGHT_SECONDS = 300
TONIGHT_PREFIX = "guess_pub:live_calls:v1:"
CALL_SECONDS = 60
CALL_PREFIX = "guess_pub:live_call:v1:"
_NO_STORE = {"Cache-Control": "no-store"}

_Kept = dict[str, tuple[float, dict[str, Any]]]
_kept: _Kept = {}
_kept_games: _Kept = {}
_building: dict[str, asyncio.Lock] = {}


@dataclass(frozen=True)
class _Shelf:
    """Where one kind of answer is kept, for how long, and the field that a whole one has."""

    kept: _Kept
    most: int
    prefix: str
    seconds: int
    field: str


async def _cached(shelf: _Shelf, key: str) -> dict[str, Any] | None:
    kept = shelf.kept.get(key)
    if kept is not None and time.monotonic() < kept[0]:
        return kept[1]
    redis = _get_async_rl_redis()
    if redis is None:
        return None
    try:
        raw = await asyncio.wait_for(redis.get(f"{shelf.prefix}{key}"), timeout=1.0)
        payload = json.loads(raw) if raw else None
    except Exception as exc:
        logger.warning("guess live pulse: cache read failed (%s)", type(exc).__name__)
        return None
    return payload if isinstance(payload, dict) and shelf.field in payload else None


async def _keep(shelf: _Shelf, key: str, payload: dict[str, Any]) -> None:
    if len(shelf.kept) > shelf.most:
        shelf.kept.clear()
    shelf.kept[key] = (time.monotonic() + shelf.seconds, payload)
    redis = _get_async_rl_redis()
    if redis is None:
        return
    try:
        body = json.dumps(payload, separators=(",", ":"))
        await asyncio.wait_for(
            redis.set(f"{shelf.prefix}{key}", body, ex=shelf.seconds), 1.0
        )
    except Exception as exc:
        logger.warning("guess live pulse: cache write failed (%s)", type(exc).__name__)


async def _serve(
    shelf: _Shelf,
    key: str,
    build: Callable[[], Awaitable[dict[str, Any] | None]],
    response: Response,
    *,
    missing: str,
    unread: str,
) -> dict[str, Any]:
    """The kept answer, or one build of it for everybody who waits. 404 when there is none."""
    payload = await _cached(shelf, key)
    if payload is None:
        name = f"{shelf.prefix}{key}"
        lock = _building.setdefault(name, asyncio.Lock())
        try:
            async with lock:
                # Whoever waited here finds what the first one built.
                payload = await _cached(shelf, key)
                if payload is None:
                    try:
                        payload = await build()
                    except (
                        SQLAlchemyError,
                        HTTPException,
                        OSError,
                        asyncio.TimeoutError,
                    ) as exc:
                        logger.warning(
                            "guess live pulse: build failed (%s)", type(exc).__name__
                        )
                        raise HTTPException(503, unread, headers=_NO_STORE) from exc
                    if payload is None:
                        raise HTTPException(404, missing, headers=_NO_STORE)
                    await _keep(shelf, key, payload)
        finally:
            if not lock.locked():
                _building.pop(name, None)
    response.headers["Cache-Control"] = f"public, max-age={CACHE_SECONDS}"
    return payload


async def _stored_markets(
    db: AsyncSession, market_ids: Iterable[int]
) -> dict[int, dict[str, Any]]:
    """The stored rows that say whether a market is over, who won and which game it is about."""
    wanted = sorted(set(market_ids))
    if not wanted:
        return {}
    rows = await db.execute(
        select(
            FuturesMarket.id,
            FuturesMarket.name,
            FuturesMarket.source,
            FuturesMarket.external_id,
            FuturesMarket.status,
            FuturesMarket.settled_at,
            FuturesMarket.market_metadata,
            FuturesMarket.event_id,
            Event.commence_time.label("event_starts_at"),
        )
        .outerjoin(Event, Event.id == FuturesMarket.event_id)
        .where(FuturesMarket.id.in_(wanted))
    )
    markets = {row["id"]: {**row, "outcomes": []} for row in rows.mappings()}
    outcomes = await db.execute(
        select(
            FuturesOutcome.id,
            FuturesOutcome.market_id,
            FuturesOutcome.name,
            FuturesOutcome.is_winner,
            FuturesOutcome.resolution_source,
            FuturesOutcome.current_probability,
        )
        .where(FuturesOutcome.market_id.in_(list(markets)))
        .order_by(FuturesOutcome.id)
    )
    for row in outcomes.mappings():
        markets[row["market_id"]]["outcomes"].append(dict(row))
    return markets


async def _pages(
    db: AsyncSession, market_ids: list[int]
) -> tuple[dict[int, dict[str, Any]], Exception | None]:
    """What the page of each open market serves, and the last failure, if one failed.

    One page that fails does not cost the others.
    """
    pages: dict[int, dict[str, Any]] = {}
    failed: Exception | None = None
    for market_id in market_ids:
        try:
            pages.update(await load_site_market_details(db, [market_id]))
        except Exception as exc:
            failed = exc
            logger.warning(
                "guess live pulse: market %s could not be read (%s)",
                market_id,
                type(exc).__name__,
            )
            await db.rollback()
    return pages, failed


async def _build(
    db: AsyncSession, day_pt: date, now: datetime
) -> dict[str, Any] | None:
    edition = (
        await db.execute(
            select(
                GuessDailyEdition.frozen_at,
                GuessDailyEdition.source_snapshot,
                GuessDailyEdition.pack_json,
            ).where(GuessDailyEdition.day_pt == day_pt)
        )
    ).one_or_none()
    if edition is None or (edition.pack_json or {}).get("status") == "draft":
        return None
    frozen_at = edition.frozen_at
    if frozen_at.tzinfo is None:
        frozen_at = frozen_at.replace(tzinfo=timezone.utc)
    answers = frozen_answers(edition.source_snapshot)
    markets = await _stored_markets(db, (answer["market_id"] for answer in answers))
    pages, failed = await _pages(
        db, [i for i, market in markets.items() if not is_settled(market)]
    )
    found = find_follow_ups(answers, markets, pages, frozen_at=frozen_at, now=now)
    # A settled card needs no page. Only when no page could be read and nothing is left to show
    # is the answer unknown, and an empty list would say that nothing happened.
    if failed is not None and not pages and not found:
        raise failed
    return {
        "day": day_pt.isoformat(),
        "frozen_at": frozen_at.isoformat(),
        "checked_at": now.isoformat(),
        # As the cards print it. A day's set that was replaced has another one.
        "as_of": (edition.pack_json or {}).get("asOf"),
        "items": found[:MAX_ITEMS],
        "cards": with_card_numbers(found, edition.pack_json),
    }


async def _build_tonight(
    db: AsyncSession, request: Request, now: datetime
) -> dict[str, Any]:
    """The Sports tab's own lists for today and tomorrow, so its numbers and its order.

    One day that fails does not cost the other.
    """
    days: list[list[dict[str, Any]]] = []
    failed: Exception | None = None
    for day in (today_pt(now), today_pt(now) + timedelta(days=1)):
        try:
            listed = await feed.get_sports_day_feed(
                request=request,
                # Its headers are about its own cache, not about this answer.
                response=Response(),
                day=day.isoformat(),
                tz=PT_TZ.key,
                utc_offset_minutes=None,
                tz_offset_minutes=None,
                sport=None,
                db=db,
            )
            days.append(listed["items"])
        except Exception as exc:
            failed = exc
            logger.warning(
                "guess live calls: %s could not be read (%s)", day, type(exc).__name__
            )
            await db.rollback()
    games = tonight_games(days, now)
    # No games is an answer only when both days were read.
    if failed is not None and not games:
        raise HTTPException(503, "No day could be read.") from failed
    return {"checked_at": now.isoformat(), "games": games}


async def _build_call(
    db: AsyncSession, event_id: int, now: datetime
) -> dict[str, Any] | None:
    items, found = await feed_prices._event_cards(db, [event_id], now)
    if found.get(f"event-{event_id}") == "missing":
        return None
    return call_state(event_id, items[0] if items else None, now)


@router.get("/live-calls/tonight")
async def get_tonight_games(
    request: Request, response: Response, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    """Return up to twelve games that start soon, biggest first, each with both teams' chances.

    ``games`` is empty when there is nothing to call. 503 means that the games could not be read.
    """
    now = datetime.now(timezone.utc)
    return await _serve(
        _Shelf(_kept_games, 256, TONIGHT_PREFIX, TONIGHT_SECONDS, "games"),
        "tonight",
        lambda: _build_tonight(db, request, now),
        response,
        missing="There are no games.",
        unread="The games can't be read now.",
    )


@router.get("/live-calls/{event_id}")
async def get_live_call(
    response: Response,
    event_id: int = Path(..., ge=1, le=2147483647),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return how one game stands: not started, on now, over with its winner, or unknown.

    404 means that there is no such game, and 503 that it could not be read.
    """
    now = datetime.now(timezone.utc)
    return await _serve(
        _Shelf(_kept_games, 256, CALL_PREFIX, CALL_SECONDS, "status"),
        str(event_id),
        lambda: _build_call(db, event_id, now),
        response,
        missing="There is no such game.",
        unread="The game can't be read now.",
    )


@router.get("/{day_pt}/live-pulse")
async def get_live_pulse(
    day_pt: date, response: Response, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    """Return the day's cards that settled, moved or close soon, best first.

    ``items`` has up to three of them. ``cards`` has them all, each with its card's number. Both
    are empty when there is nothing to say. 404 means that no edition was published for the day,
    and 503 that the markets could not be read.
    """
    now = datetime.now(timezone.utc)
    missing = "No edition was published for this day."
    if day_pt > today_pt(now):
        raise HTTPException(404, missing, headers=_NO_STORE)
    return await _serve(
        _Shelf(_kept, 16, CACHE_PREFIX, CACHE_SECONDS, "cards"),
        day_pt.isoformat(),
        lambda: _build(db, day_pt, now),
        response,
        missing=missing,
        unread="The live markets can't be read now.",
    )
