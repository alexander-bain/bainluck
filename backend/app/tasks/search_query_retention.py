"""90-day retention and daily aggregation for ``search_query_logs`` (#12031).

Alex ruling A (2026-11-04): keep raw search query text for 90 days, aggregate
after, and disclose on ``/privacy``.

Nothing deletes on its own at import or on Celery Beat until the owner's own
line sets ``SEARCH_LOG_RETENTION_ENABLED=1`` and invokes ``dry_run=False``.
"""

from __future__ import annotations

import logging
import os
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import and_, delete, or_, select

from app.tasks.base import get_task_session

logger = logging.getLogger(__name__)

SEARCH_LOG_RETENTION_DAYS = 90
SEARCH_LOG_AGGREGATE_ORIGIN = "daily_aggregate"
SEARCH_LOG_RETENTION_ENV = "SEARCH_LOG_RETENTION_ENABLED"


def _utc_day(ts: datetime) -> date:
    if ts.tzinfo is None:
        return ts.date()
    return ts.astimezone(timezone.utc).date()


async def _enforce_search_log_retention(
    retention_days: int = SEARCH_LOG_RETENTION_DAYS,
    dry_run: bool = True,
    max_days: int = 14,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Summarize raw ``search_query_logs`` older than ``retention_days`` and delete raw text.

    Summarizes complete UTC calendar days strictly before the UTC midnight
    boundary of ``now - timedelta(days=retention_days)`` so each day is
    aggregated once, atomically, with zero raw query text retained.
    """
    from app.models.models import SearchQueryLog

    if retention_days < 1:
        return {
            "terminal": "failed",
            "reason": "invalid_retention_days",
            "retention_days": retention_days,
            "dry_run": dry_run,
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

    if not dry_run and os.getenv(SEARCH_LOG_RETENTION_ENV) != "1":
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

    async with get_task_session() as session:
        rows = (
            await session.execute(
                select(
                    SearchQueryLog.id,
                    SearchQueryLog.created_at,
                    SearchQueryLog.origin,
                    SearchQueryLog.query,
                    SearchQueryLog.result_count,
                )
                .where(eligible_where)
                .order_by(SearchQueryLog.created_at.asc(), SearchQueryLog.id.asc())
            )
        ).all()

        if not rows:
            return {
                "terminal": "no_work",
                "reason": "no_rows_older_than_retention_window",
                "retention_days": retention_days,
                "cutoff_utc": cutoff_day_start.isoformat(),
                "dry_run": dry_run,
                "eligible_rows": 0,
                "eligible_days": 0,
                "aggregated_days": 0,
                "deleted_rows": 0,
            }

        by_day: dict[date, list[tuple[int, Optional[str], str, Optional[int]]]] = defaultdict(list)
        for row_id, created_at, origin, query, result_count in rows:
            by_day[_utc_day(created_at)].append((row_id, origin, query or "", result_count))

        sorted_days = sorted(by_day.keys())
        if dry_run:
            return {
                "terminal": "complete",
                "reason": "dry_run",
                "retention_days": retention_days,
                "cutoff_utc": cutoff_day_start.isoformat(),
                "dry_run": True,
                "eligible_rows": len(rows),
                "eligible_days": len(sorted_days),
                "aggregated_days": 0,
                "deleted_rows": 0,
            }

        days_to_process = sorted_days[: max(1, max_days)]
        total_deleted = 0
        aggregate_rows_written = 0

        for day in days_to_process:
            day_start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
            day_end = day_start + timedelta(days=1)

            grouped: dict[str, dict[str, Any]] = {}
            for _rid, origin, query_text, result_count in by_day[day]:
                orig_label = (origin or "unknown")[:64]
                bucket = grouped.setdefault(
                    orig_label,
                    {"total": 0, "zero": 0, "distinct": set()},
                )
                bucket["total"] += 1
                if result_count == 0:
                    bucket["zero"] += 1
                norm_q = query_text.strip().lower()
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
                        SearchQueryLog.created_at < min(day_end, cutoff_day_start),
                        raw_origin_filter,
                    )
                )
                total_deleted += int(del_result.rowcount or 0)

        await session.commit()

    truncated = len(sorted_days) > len(days_to_process)
    return {
        "terminal": "partial" if truncated else "complete",
        "reason": "max_days_cap_reached" if truncated else "complete",
        "retention_days": retention_days,
        "cutoff_utc": cutoff_day_start.isoformat(),
        "dry_run": False,
        "eligible_rows": len(rows),
        "eligible_days": len(sorted_days),
        "aggregated_days": len(days_to_process),
        "aggregate_rows_written": aggregate_rows_written,
        "deleted_rows": total_deleted,
    }
