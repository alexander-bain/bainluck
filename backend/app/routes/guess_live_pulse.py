"""What happened to the Daily's cards since the edition was made (#15273). Reads only.

The answer is the same for everybody. It takes no cookie, account or address, and stores nothing
about the visit. One build serves everyone for a minute.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Iterable
from datetime import date, datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Event, FuturesMarket, FuturesOutcome, GuessDailyEdition
from app.services import get_db
from app.utils.guess_daily import load_site_market_details, today_pt
from app.utils.guess_live_pulse import build_live_pulse, frozen_answers, is_settled
from app.utils.rate_limit import _get_async_rl_redis

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/guess/daily", tags=["Guess Live Pulse"])

CACHE_SECONDS = 60
CACHE_PREFIX = "guess_pub:live_pulse:v1:"
_NO_STORE = {"Cache-Control": "no-store"}

_kept: dict[str, tuple[float, dict[str, Any]]] = {}
_building = asyncio.Lock()


async def _cached(day: str) -> dict[str, Any] | None:
    kept = _kept.get(day)
    if kept is not None and time.monotonic() < kept[0]:
        return kept[1]
    redis = _get_async_rl_redis()
    if redis is None:
        return None
    try:
        raw = await asyncio.wait_for(redis.get(f"{CACHE_PREFIX}{day}"), timeout=1.0)
        payload = json.loads(raw) if raw else None
    except Exception as exc:
        logger.warning("guess live pulse: cache read failed (%s)", type(exc).__name__)
        return None
    return payload if isinstance(payload, dict) and "items" in payload else None


async def _keep(day: str, payload: dict[str, Any]) -> None:
    if len(_kept) > 16:
        _kept.clear()
    _kept[day] = (time.monotonic() + CACHE_SECONDS, payload)
    redis = _get_async_rl_redis()
    if redis is None:
        return
    try:
        body = json.dumps(payload, separators=(",", ":"))
        await asyncio.wait_for(
            redis.set(f"{CACHE_PREFIX}{day}", body, ex=CACHE_SECONDS), 1.0
        )
    except Exception as exc:
        logger.warning("guess live pulse: cache write failed (%s)", type(exc).__name__)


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
    items = build_live_pulse(answers, markets, pages, frozen_at=frozen_at, now=now)
    # A settled card needs no page. Only when no page could be read and nothing is left to show
    # is the answer unknown, and an empty list would say that nothing happened.
    if failed is not None and not pages and not items:
        raise failed
    return {
        "day": day_pt.isoformat(),
        "frozen_at": frozen_at.isoformat(),
        "checked_at": now.isoformat(),
        "items": items,
    }


@router.get("/{day_pt}/live-pulse")
async def get_live_pulse(
    day_pt: date, response: Response, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    """Return up to three of the day's cards that settled, moved or close soon.

    ``items`` is empty when there is nothing to say. 404 means that no edition was published for
    the day, and 503 that the markets could not be read.
    """
    now = datetime.now(timezone.utc)
    if day_pt > today_pt(now):
        raise HTTPException(
            404, "No edition was published for this day.", headers=_NO_STORE
        )
    day = day_pt.isoformat()
    payload = await _cached(day)
    if payload is None:
        async with _building:
            # Whoever waited here finds what the first one built.
            payload = await _cached(day)
            if payload is None:
                try:
                    payload = await _build(db, day_pt, now)
                except (
                    SQLAlchemyError,
                    HTTPException,
                    OSError,
                    asyncio.TimeoutError,
                ) as exc:
                    logger.warning(
                        "guess live pulse: build failed (%s)", type(exc).__name__
                    )
                    raise HTTPException(
                        503, "The live markets can't be read now.", headers=_NO_STORE
                    ) from exc
                if payload is None:
                    raise HTTPException(
                        404, "No edition was published for this day.", headers=_NO_STORE
                    )
                await _keep(day, payload)
    response.headers["Cache-Control"] = f"public, max-age={CACHE_SECONDS}"
    return payload
