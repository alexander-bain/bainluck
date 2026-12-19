"""Bounded background pre-warmer for live and upcoming `/related-futures` caches (#14074).

Readers opening an uncached or mirror-expired game pay an inline cold build on
`/api/events/{event_id}/related-futures`. Pre-warming live events and upcoming
scheduled events starting within 12 hours whose Redis slot is missing, expired,
or past half-life keeps shared L2/mirror slots warm before readers arrive
without modifying `/related-futures` cache TTLs or response shapes.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, case, or_, select

logger = logging.getLogger(__name__)

UPCOMING_HORIZON_HOURS = 12
RECENT_LIVE_LOOKBACK_HOURS = 1
RECENT_COMPLETED_LOOKBACK_HOURS = 12
MAX_CANDIDATE_EVENTS = 60
MAX_WARMS_PER_RUN = 20
DEADLINE_SECONDS = 35.0
PER_EVENT_TIMEOUT_SECONDS = 10.0
SCHEDULED_REFRESH_AGE_SECONDS = 240.0


def _needs_warm(event_status: str, cached_body: Any, cache_state: str) -> bool:
    """Return True when the shared slot for this event should be rebuilt."""
    if cache_state == "live":
        return False
    if cache_state != "stale_ok" or cached_body is None:
        return True
    if str(event_status or "").lower() != "scheduled":
        return True
    from app.utils import related_futures_cache as rfc

    age = rfc.payload_age_seconds(cached_body)
    return age is None or age >= SCHEDULED_REFRESH_AGE_SECONDS


async def _warm_related_futures(
    *,
    deadline_s: float = DEADLINE_SECONDS,
    max_warms: int = MAX_WARMS_PER_RUN,
    rc: Any = None,
) -> dict[str, Any]:
    """Select active/upcoming events needing warm `/related-futures` caches and rebuild."""
    from app.models.models import Event
    from app.routes import events as events_route
    from app.tasks.base import get_task_session
    from app.utils import related_futures_cache as rfc

    started = time.monotonic()
    now = datetime.now(timezone.utc)
    sync_rc = rc if rc is not None else await asyncio.to_thread(rfc.get_client)

    try:
        async with get_task_session() as db:
            rows = (
                await db.execute(
                    select(Event.id, Event.status, Event.commence_time)
                    .where(
                        or_(
                            Event.status == "live",
                            and_(
                                Event.commence_time
                                >= now - timedelta(hours=RECENT_LIVE_LOOKBACK_HOURS),
                                Event.commence_time
                                <= now + timedelta(hours=UPCOMING_HORIZON_HOURS),
                                (Event.status == "scheduled")
                            ),
                            and_(
                                Event.status == "completed",
                                Event.commence_time
                                >= now - timedelta(hours=RECENT_COMPLETED_LOOKBACK_HOURS),
                                Event.commence_time <= now,
                            ),
                        )
                    )
                    .order_by(
                        case(
                            {"live": 0, "scheduled": 1},
                            value=Event.status,
                            else_=2,
                        ),
                        case(
                            (Event.status == "completed", Event.commence_time),
                            else_=None,
                        ).desc().nullslast(),
                        Event.commence_time.asc(),
                    )
                    .limit(MAX_CANDIDATE_EVENTS)
                )
            ).all()
    except Exception:
        logger.warning("warm_related_futures: candidate query failed", exc_info=True)
        return {
            "terminal": "failed",
            "candidates": 0,
            "warmed": 0,
            "skipped_fresh": 0,
            "skipped_uncacheable": 0,
            "failed": 1,
            "budget_exhausted": False,
        }

    candidates = [(int(r.id), str(r.status or "")) for r in rows]
    warmed = 0
    skipped_fresh = 0
    skipped_uncacheable = 0
    failed = 0
    budget_exhausted = False

    for event_id, event_status in candidates:
        if warmed >= max_warms:
            break
        remaining = deadline_s - (time.monotonic() - started)
        if remaining < 2.0:
            budget_exhausted = True
            break

        if event_id in events_route._RELATED_FUTURES_INFLIGHT:
            skipped_fresh += 1
            continue

        cached_body, cache_state = await asyncio.to_thread(
            rfc.read, event_id, rc=sync_rc
        )
        if not _needs_warm(event_status, cached_body, cache_state):
            skipped_fresh += 1
            continue

        try:
            per_event_timeout = min(PER_EVENT_TIMEOUT_SECONDS, remaining)
            async with get_task_session() as build_db:
                async with asyncio.timeout(per_event_timeout):
                    response, source_status, market_ids, cacheable = (
                        await events_route._build_related_futures(
                            event_id, build_db
                        )
                    )
                    events_route._strip_related_futures_american_odds(response)
                    if not cacheable:
                        skipped_uncacheable += 1
                        continue
                    await events_route._publish_related_futures(
                        event_id, source_status, response, market_ids, build_db
                    )
            warmed += 1
        except Exception:
            failed += 1
            logger.warning(
                "warm_related_futures: failed for event %s", event_id, exc_info=True
            )

    discovery_warmed = 0
    if not budget_exhausted:
        remaining = deadline_s - (time.monotonic() - started)
        if remaining >= 3.0:
            try:
                from app.models.models import Sport

                async with get_task_session() as sport_db:
                    sport_rows = (
                        await sport_db.execute(
                            select(Sport.key)
                            .join(Event, Event.sport_id == Sport.id)
                            .where(
                                Event.commence_time >= now - timedelta(days=14),
                                Event.commence_time <= now + timedelta(days=14),
                            )
                            .distinct()
                            .limit(25)
                        )
                    ).all()
                    sport_keys = [
                        row.key
                        for row in sport_rows
                        if isinstance(getattr(row, "key", None), str) and row.key
                    ]
                for sport_key in sport_keys:
                    for is_finished in (False, True):
                        remaining = deadline_s - (time.monotonic() - started)
                        if remaining < 2.0:
                            budget_exhausted = True
                            break
                        try:
                            async with get_task_session() as disc_db:
                                async with asyncio.timeout(min(PER_EVENT_TIMEOUT_SECONDS, remaining)):
                                    if await events_route._warm_sport_discovery_slots(
                                        disc_db, sport_key, is_finished, rc=sync_rc
                                    ):
                                        discovery_warmed += 1
                        except Exception:
                            logger.warning(
                                "warm_related_futures: discovery warm failed for %s (finished=%s)",
                                sport_key,
                                is_finished,
                                exc_info=True,
                            )
                    if budget_exhausted:
                        break
            except Exception:
                logger.warning(
                    "warm_related_futures: active sport discovery lookup failed",
                    exc_info=True,
                )

    terminal = "partial" if budget_exhausted or failed else "complete"
    return {
        "terminal": terminal,
        "candidates": len(candidates),
        "warmed": warmed,
        "discovery_warmed": discovery_warmed,
        "skipped_fresh": skipped_fresh,
        "skipped_uncacheable": skipped_uncacheable,
        "failed": failed,
        "budget_exhausted": budget_exhausted,
        "duration_s": round(time.monotonic() - started, 2),
    }
