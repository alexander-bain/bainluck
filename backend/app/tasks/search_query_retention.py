"""90-day retention and daily aggregation for ``search_query_logs`` (#12031).

Alex ruling A (2026-11-04): keep raw search query text for 90 days, aggregate
after, and disclose on ``/privacy``.

Nothing deletes on its own at import or on Celery Beat until the owner's own
line sets ``SEARCH_LOG_RETENTION_ENABLED=1`` and invokes ``dry_run=False``.
"""

from __future__ import annotations

import logging
import os
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import and_, delete, func, or_, select

from app.tasks.base import get_task_session

logger = logging.getLogger(__name__)

SEARCH_LOG_RETENTION_DAYS = 90
SEARCH_LOG_AGGREGATE_ORIGIN = "daily_aggregate"
SEARCH_LOG_RETENTION_ENV = "SEARCH_LOG_RETENTION_ENABLED"


def _utc_day(ts: datetime) -> date:
    if ts.tzinfo is None:
        return ts.date()
    return ts.astimezone(timezone.utc).date()


async def _collect_oldest_eligible_days(
    session: Any,
    eligible_where: Any,
    max_collect: Optional[int],
) -> tuple[list[date], bool]:
    """Discover distinct eligible UTC days via indexed MIN(created_at) seeks.

    Avoids loading raw query rows into memory just to find which days need work.
    """
    from app.models.models import SearchQueryLog

    days: list[date] = []
    probe_start: Optional[datetime] = None
    while True:
        cond = eligible_where if probe_start is None else and_(eligible_where, SearchQueryLog.created_at >= probe_start)
        next_ts = (
            await session.execute(select(func.min(SearchQueryLog.created_at)).where(cond))
        ).scalar_one_or_none()
        if next_ts is None:
            return days, False
        day = _utc_day(next_ts)
        if max_collect is not None and len(days) >= max_collect:
            return days, True
        days.append(day)
        probe_start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc) + timedelta(days=1)


async def _enforce_search_log_retention(
    retention_days: int = SEARCH_LOG_RETENTION_DAYS,
    dry_run: Optional[bool] = None,
    max_days: int = 14,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Summarize raw ``search_query_logs`` older than ``retention_days`` and delete raw text.

    Summarizes complete UTC calendar days strictly before the UTC midnight
    boundary of ``now - timedelta(days=retention_days)`` so each day is
    aggregated once, atomically, with zero raw query text retained.

    When ``dry_run`` is ``None`` (the daily Beat schedule default), runs a dry
    run unless ``SEARCH_LOG_RETENTION_ENABLED=1`` is set.
    """
    from app.models.models import SearchQueryLog

    if retention_days < 1:
        return {
            "terminal": "failed",
            "reason": "invalid_retention_days",
            "retention_days": retention_days,
            "dry_run": bool(dry_run) if dry_run is not None else os.getenv(SEARCH_LOG_RETENTION_ENV) != "1",
            "deleted_rows": 0,
            "aggregated_days": 0,
        }

    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff_instant = ref_now - timedelta(days=retention_days)
    cutoff_day_start = datetime(
        cutoff_instant.year,
        cutoff_instant.month,
        cutoff_instant.day,
        tzinfo=timezone.utc,
    )

    env_enabled = os.getenv(SEARCH_LOG_RETENTION_ENV) == "1"
    effective_dry_run = (not env_enabled) if dry_run is None else dry_run

    if not effective_dry_run and not env_enabled:
        return {
            "terminal": "skipped",
            "reason": f"{SEARCH_LOG_RETENTION_ENV}_unset",
            "retention_days": retention_days,
            "cutoff_utc": cutoff_day_start.isoformat(),
            "dry_run": False,
            "deleted_rows": 0,
            "aggregated_days": 0,
        }

    raw_origin_filter = or_(
        SearchQueryLog.origin.is_(None),
        SearchQueryLog.origin != SEARCH_LOG_AGGREGATE_ORIGIN,
    )
    eligible_where = and_(
        SearchQueryLog.created_at < cutoff_day_start,
        raw_origin_filter,
    )

    day_limit = max(1, max_days)
    async with get_task_session() as session:
        eligible_rows = int(
            (
                await session.execute(
                    select(func.count(SearchQueryLog.id)).where(eligible_where)
                )
            ).scalar_one()
            or 0
        )

        if eligible_rows == 0:
            res = {
                "terminal": "no_work",
                "reason": "no_rows_older_than_retention_window",
                "retention_days": retention_days,
                "cutoff_utc": cutoff_day_start.isoformat(),
                "dry_run": effective_dry_run,
                "eligible_rows": 0,
                "eligible_days": 0,
                "aggregated_days": 0,
                "deleted_rows": 0,
            }
            logger.info(
                "search_log_retention (%s): cutoff=%s eligible_rows=0 eligible_days=0 deleted_rows=0",
                "dry_run" if effective_dry_run else "apply",
                cutoff_day_start.isoformat(),
            )
            return res

        if effective_dry_run:
            all_days, _ = await _collect_oldest_eligible_days(
                session, eligible_where, max_collect=None
            )
            logger.info(
                "search_log_retention (dry_run): cutoff=%s eligible_rows=%d eligible_days=%d deleted_rows=0",
                cutoff_day_start.isoformat(),
                eligible_rows,
                len(all_days),
            )
            return {
                "terminal": "complete",
                "reason": "dry_run",
                "retention_days": retention_days,
                "cutoff_utc": cutoff_day_start.isoformat(),
                "dry_run": True,
                "eligible_rows": eligible_rows,
                "eligible_days": len(all_days),
                "aggregated_days": 0,
                "deleted_rows": 0,
            }

        days_to_process, truncated = await _collect_oldest_eligible_days(
            session, eligible_where, max_collect=day_limit
        )
        total_deleted = 0
        aggregate_rows_written = 0

        for day in days_to_process:
            day_start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
            day_end = min(day_start + timedelta(days=1), cutoff_day_start)

            day_rows = (
                await session.execute(
                    select(
                        SearchQueryLog.origin,
                        SearchQueryLog.query,
                        SearchQueryLog.result_count,
                    )
                    .where(
                        SearchQueryLog.created_at >= day_start,
                        SearchQueryLog.created_at < day_end,
                        raw_origin_filter,
                    )
                    .order_by(SearchQueryLog.created_at.asc(), SearchQueryLog.id.asc())
                )
            ).all()

            grouped: dict[str, dict[str, Any]] = {}
            for origin, query_text, result_count in day_rows:
                orig_label = (origin or "unknown")[:64]
                bucket = grouped.setdefault(
                    orig_label,
                    {"total": 0, "zero": 0, "distinct": set()},
                )
                bucket["total"] += 1
                if result_count == 0:
                    bucket["zero"] += 1
                norm_q = (query_text or "").strip().lower()
                if norm_q:
                    bucket["distinct"].add(norm_q)

            async with session.begin_nested():
                for orig_label, stats in sorted(grouped.items()):
                    summary_text = (
                        f"__agg__:{day.isoformat()}:{orig_label}"
                        f":total={stats['total']}:zero={stats['zero']}:distinct={len(stats['distinct'])}"
                    )[:300]
                    session.add(
                        SearchQueryLog(
                            user_id=None,
                            session_id=None,
                            query=summary_text,
                            result_count=stats["total"],
                            top_result_id=None,
                            origin=SEARCH_LOG_AGGREGATE_ORIGIN,
                            top_result_kind="aggregate",
                            created_at=day_start,
                        )
                    )
                    aggregate_rows_written += 1

                del_result = await session.execute(
                    delete(SearchQueryLog).where(
                        SearchQueryLog.created_at >= day_start,
                        SearchQueryLog.created_at < day_end,
                        raw_origin_filter,
                    )
                )
                total_deleted += int(del_result.rowcount or 0)

        await session.commit()

    logger.info(
        "search_log_retention (apply): cutoff=%s eligible_rows=%d aggregated_days=%d deleted_rows=%d truncated=%s",
        cutoff_day_start.isoformat(),
        eligible_rows,
        len(days_to_process),
        total_deleted,
        truncated,
    )
    return {
        "terminal": "partial" if truncated else "complete",
        "reason": "max_days_cap_reached" if truncated else "complete",
        "retention_days": retention_days,
        "cutoff_utc": cutoff_day_start.isoformat(),
        "dry_run": False,
        "eligible_rows": eligible_rows,
        "eligible_days": len(days_to_process) + (1 if truncated else 0),
        "aggregated_days": len(days_to_process),
        "aggregate_rows_written": aggregate_rows_written,
        "deleted_rows": total_deleted,
    }
