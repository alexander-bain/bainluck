"""Async Celery task runners for ``futures_chart_cache`` (#14002, Ruling 517: A)."""

from __future__ import annotations

import logging
from typing import Any

from app.services.futures_chart_cache import (
    _release_fill_lock,
    fill_futures_chart_cache_scope_async,
    maintain_futures_chart_cache_async,
)
from app.tasks.base import get_task_session

logger = logging.getLogger(__name__)


async def run_maintain_futures_chart_cache() -> dict[str, Any]:
    """Run the 30-min beat coordinator (refreshes, pre-warm, 24h LRU/byte prune)."""
    try:
        async with get_task_session() as session:
            return await maintain_futures_chart_cache_async(session)
    except Exception as exc:  # noqa: BLE001 — surface structured failure to _tracked_run
        logger.exception("maintain_futures_chart_cache failed: %s", exc)
        return {
            "terminal": "failed",
            "status": "failed",
            "errors": [f"{type(exc).__name__}: {str(exc)[:200]}"],
            "fills_started": 0,
            "fills_finished": 0,
            "charts_brought_back_in_step": 0,
            "charts_found_out_of_step": 0,
            "slices_completed": 0,
            "fills_timed_out": 0,
            "scopes_failed_after_3_tries": 0,
            "evicted_cache_rows": 0,
            "db_statement_seconds": 0.0,
            "table_rows": 0,
            "table_bytes": 0,
        }


async def run_fill_futures_chart_cache_scope(
    market_id: int, scope_key: str
) -> dict[str, Any]:
    """Build or resume a single ``(market_id, scope_key)`` prefix in 14d slices."""
    try:
        async with get_task_session() as session:
            return await fill_futures_chart_cache_scope_async(
                session, int(market_id), str(scope_key)
            )
    except Exception as exc:  # noqa: BLE001
        logger.exception(
            "fill_futures_chart_cache_scope failed market=%s scope=%s: %s",
            market_id,
            scope_key,
            exc,
        )
        return {
            "terminal": "failed",
            "status": "failed",
            "errors": [f"{type(exc).__name__}: {str(exc)[:200]}"],
            "market_id": int(market_id),
            "scope_key": str(scope_key),
            "slices_completed": 0,
            "fills_timed_out": 0,
            "scopes_failed_after_3_tries": 0,
            "db_statement_seconds": 0.0,
        }
    finally:
        _release_fill_lock(int(market_id), str(scope_key))
