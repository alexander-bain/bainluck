"""Prepare the NFL week leaders inside the existing hub warmer's budget."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from app.models.models import Event, FuturesMarket
from app.utils import game_markets_cache
from app.utils.cache_envelope_store import payload_created_at
from app.utils.container_nfl_leaders import WeekGameProps, build_week_leaders
from app.utils.container_nfl_leaders_cache import (
    WEEK_LEADERS_TTL_S,
    WeekLeaders,
    unavailable_week_leaders,
)
from app.utils.lifecycle import event_is_playable, served_event_status

logger = logging.getLogger(__name__)

WEEK_LEADER_BUILD_BUDGET_S = 6.0
_MAX_GAME_BUILDS_IN_FLIGHT = 2
# A regular weekly slate holds at most 16 games. Retain the denominator if
# extra members are present, and surface any inputs the budget leaves unread.
_MAX_GAMES = 16


async def _read_game_markets(
    event_id: int, kickoff: datetime, status: str, client: Any
) -> tuple[dict[str, Any], float]:
    from app.routes.events import _build_game_markets
    from app.services.database import async_session_maker

    # Redis is synchronous in the worker. Do not block sibling games or the
    # async deadline on a remote cache read.
    body, _ = await asyncio.to_thread(game_markets_cache.read, event_id, client)
    now = datetime.now(timezone.utc)
    created_at = payload_created_at(body) if body is not None else None
    if (
        body is not None
        and created_at is not None
        and body.get("status") == served_event_status(status, kickoff, now)
    ):
        deadline = (
            created_at.timestamp()
            + game_markets_cache.stale_serve_ceiling_seconds(
                game_markets_cache.source_status_of(body),
                body,
            )
        )
        if deadline > now.timestamp():
            return body, deadline

    # Only the worker takes a cache miss through the game's real builder.
    async with async_session_maker() as session:
        body, source_status, _ = await _build_game_markets(event_id, session)
    return body, now.timestamp() + game_markets_cache.stale_serve_ceiling_seconds(
        source_status,
        body,
    )


async def prepare_week_leaders(
    game_ids: set[int],
    client: Any,
    *,
    budget_s: float,
) -> WeekLeaders:
    from app.services.database import async_session_maker

    if budget_s <= 0:
        return unavailable_week_leaders(game_ids)

    games: dict[int, WeekGameProps] = {}
    slots = asyncio.Semaphore(_MAX_GAME_BUILDS_IN_FLIGHT)

    async def capture(event_id, kickoff, status, linked_market_ids):
        async with slots:
            try:
                if linked_market_ids and event_is_playable(status):
                    body, valid_until = await _read_game_markets(
                        event_id, kickoff, status, client
                    )
                else:
                    body = {"event_id": event_id, "status": status, "player_props": []}
                    valid_until = (
                        datetime.now(timezone.utc).timestamp() + WEEK_LEADERS_TTL_S
                    )
                games[event_id] = WeekGameProps(
                    kickoff, body, linked_market_ids, valid_until
                )
            except Exception:  # An unavailable game is explicit in the week's reply.
                logger.warning("NFL week leader game input failed", exc_info=True)

    try:
        async with asyncio.timeout(min(budget_s, WEEK_LEADER_BUILD_BUDGET_S)):
            async with async_session_maker() as session:
                fixtures = (
                    await session.execute(
                        select(Event.id, Event.commence_time, Event.status)
                        .where(Event.id.in_(game_ids))
                        .order_by(Event.commence_time, Event.id)
                        .limit(_MAX_GAMES)
                    )
                ).all()
                linked = (
                    await session.execute(
                        select(FuturesMarket.id, FuturesMarket.event_id).where(
                            FuturesMarket.event_id.in_([row.id for row in fixtures])
                        )
                    )
                ).all()
            markets_by_game: dict[int, set[int]] = defaultdict(set)
            for market_id, event_id in linked:
                markets_by_game[event_id].add(market_id)
            await asyncio.gather(
                *(
                    capture(event_id, kickoff, status, markets_by_game[event_id])
                    for event_id, kickoff, status in fixtures
                    if kickoff is not None
                )
            )
    except TimeoutError:
        logger.info(
            "NFL week leader read reached its deadline with %d of %d games",
            len(games),
            len(game_ids),
        )
    except Exception:
        logger.warning("NFL week leader input read failed", exc_info=True)

    return build_week_leaders(
        game_ids, games, now=datetime.now(timezone.utc).timestamp()
    )
