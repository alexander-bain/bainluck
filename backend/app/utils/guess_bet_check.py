"""Off-request calculation and cache helpers for the card-1 bet-check share (#15228, 725: D).

Computes the whole-percent share of ``bet_check_yes`` among
``bet_check_yes + bet_check_no`` across all funnel doors (``G``, ``S``, ``E``)
over the trailing 30 Pacific days inside a scheduled background task, and stores
it in Redis with a 1-hour TTL. ``GET /api/guess/today`` reads ONLY the cached
Redis value (never querying ``funnel_step_counters`` on the request path). On a
DB error during refresh, the cached Redis key is deleted so an error never
serves an old number.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import date, datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FunnelStepCounter

logger = logging.getLogger(__name__)

_PT_TZ = ZoneInfo("America/Los_Angeles")

BET_CHECK_YES_PCT_CACHE_KEY = "bainluck:guess:bet_check_yes_pct:v1"
BET_CHECK_YES_PCT_CACHE_TTL_S = 3600
BET_CHECK_WINDOW_DAYS = 30
BET_CHECK_MIN_ANSWERS = 30
BET_CHECK_MIN_PCT = 10
BET_CHECK_DOORS = ("G", "S", "E")
BET_CHECK_STEPS = ("bet_check_yes", "bet_check_no")


def today_pt() -> date:
    """Return the current calendar date in America/Los_Angeles."""
    return datetime.now(_PT_TZ).date()


def compute_bet_check_yes_pct(yes_count: int, no_count: int) -> Optional[int]:
    """Return the whole-percent ``yes`` share, or ``None`` below display thresholds.

    Returns ``None`` when either count is negative, when total answers are under
    30, or when the rounded share is under 10%.
    """
    if yes_count < 0 or no_count < 0:
        return None
    total = yes_count + no_count
    if total < BET_CHECK_MIN_ANSWERS:
        return None
    pct = int(round(100 * yes_count / total))
    if pct < BET_CHECK_MIN_PCT:
        return None
    return min(100, pct)


def parse_cached_bet_check_yes_pct(raw: object) -> Optional[int]:
    """Decode and range-check a cached ``bet_check_yes_pct`` Redis payload."""
    if isinstance(raw, (bytes, bytearray)):
        text = raw.decode("utf-8", errors="replace").strip()
    elif isinstance(raw, str):
        text = raw.strip()
    else:
        return None
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except Exception:
        return None
    if not isinstance(parsed, dict) or "pct" not in parsed:
        return None
    pct = parsed["pct"]
    if isinstance(pct, bool) or not isinstance(pct, int):
        return None
    if pct < BET_CHECK_MIN_PCT or pct > 100:
        return None
    return pct


def _delete_cache_key_best_effort(redis_cli: Any) -> None:
    if redis_cli is None:
        return
    try:
        redis_cli.delete(BET_CHECK_YES_PCT_CACHE_KEY)
    except Exception:
        logger.warning(
            "Failed to clear cached bet_check_yes_pct key %s",
            BET_CHECK_YES_PCT_CACHE_KEY,
            exc_info=True,
        )


async def refresh_bet_check_yes_pct_cache(
    db: AsyncSession,
    redis_cli: Any = None,
    *,
    target_end: Optional[date] = None,
) -> dict[str, Any]:
    """Recompute the 30-day ``bet_check_yes_pct`` off-request and update Redis.

    Deletes any prior Redis key if reading from Postgres fails so a subsequent
    ``GET /api/guess/today`` never serves a stale percentage.
    """
    if redis_cli is None:
        from app.tasks.redis_state import get_redis_client

        redis_cli = get_redis_client()

    end_day = target_end or today_pt()
    start_day = end_day - timedelta(days=BET_CHECK_WINDOW_DAYS - 1)

    yes_total = 0
    no_total = 0
    try:
        rows = (
            await db.execute(
                select(
                    FunnelStepCounter.step,
                    func.coalesce(func.sum(FunnelStepCounter.count), 0),
                )
                .where(
                    FunnelStepCounter.day_pt >= start_day,
                    FunnelStepCounter.day_pt <= end_day,
                    FunnelStepCounter.door.in_(BET_CHECK_DOORS),
                    FunnelStepCounter.step.in_(BET_CHECK_STEPS),
                )
                .group_by(FunnelStepCounter.step)
            )
        ).all()
        for step, total_val in rows:
            if step == "bet_check_yes":
                yes_total = int(total_val or 0)
            elif step == "bet_check_no":
                no_total = int(total_val or 0)
    except Exception as exc:
        logger.warning(
            "Failed to read 30-day bet-check funnel counts; clearing cached pct: %s",
            exc,
            exc_info=True,
        )
        _delete_cache_key_best_effort(redis_cli)
        return {
            "status": "error",
            "bet_check_yes_pct": None,
            "start_day": start_day.isoformat(),
            "end_day": end_day.isoformat(),
        }

    pct = compute_bet_check_yes_pct(yes_total, no_total)
    if redis_cli is not None:
        try:
            redis_cli.set(
                BET_CHECK_YES_PCT_CACHE_KEY,
                json.dumps({"pct": pct}, separators=(",", ":")),
                ex=BET_CHECK_YES_PCT_CACHE_TTL_S,
            )
        except Exception:
            logger.warning(
                "Failed to write bet_check_yes_pct to Redis; deleting prior key",
                exc_info=True,
            )
            _delete_cache_key_best_effort(redis_cli)
            return {
                "status": "error",
                "bet_check_yes_pct": None,
                "start_day": start_day.isoformat(),
                "end_day": end_day.isoformat(),
            }

    return {
        "status": "ok",
        "bet_check_yes_pct": pct,
        "yes_total": yes_total,
        "no_total": no_total,
        "start_day": start_day.isoformat(),
        "end_day": end_day.isoformat(),
    }


async def run_refresh_bet_check_yes_pct(
    *,
    target_end: Optional[date] = None,
    redis_cli: Any = None,
) -> dict[str, Any]:
    """Celery task entry point: refresh Redis, then log the daily return totals."""
    from app.tasks.base import get_task_session
    from app.utils.guess_return_forecast import log_daily_return_counts

    async with get_task_session() as db:
        result = await refresh_bet_check_yes_pct_cache(
            db,
            redis_cli=redis_cli,
            target_end=target_end,
        )
        # Same table, same 15 minutes: also write the next-day return totals to the
        # private log. It runs last, so a failure here never touches the share above.
        if result["status"] == "ok":
            try:
                await log_daily_return_counts(db, as_of_day=target_end or today_pt())
            except Exception:
                logger.warning("Could not log the daily return counts", exc_info=True)
        return result


async def get_cached_bet_check_yes_pct(
    redis_cli: Any = None,
    *,
    timeout_s: float = 0.25,
) -> Optional[int]:
    """Read ``bet_check_yes_pct`` from Redis without touching Postgres.

    Returns ``None`` on cache miss, timeout, or Redis read failure.
    """
    if redis_cli is None:
        from app.utils.rate_limit import _get_async_rl_redis

        redis_cli = _get_async_rl_redis()
    if redis_cli is None:
        return None
    try:
        raw = await asyncio.wait_for(
            redis_cli.get(BET_CHECK_YES_PCT_CACHE_KEY),
            timeout=timeout_s,
        )
    except Exception:
        logger.debug("Redis read for bet_check_yes_pct failed; returning None", exc_info=True)
        return None
    return parse_cached_bet_check_yes_pct(raw)
