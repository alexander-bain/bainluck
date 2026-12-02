"""Scheduled maintenance for the daily /guess challenge (#12619, 443: A, 470: A).

Keeps finished group entries and frozen daily packs permanently (470: A) and
best-effort pre-freezes today's PT daily pack shortly after midnight PT
(08:05 UTC).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from app.tasks.base import get_task_session
from app.utils.guess_daily import (
    GuessEditionUnavailableError,
    get_or_freeze_daily_edition,
    sweep_expired_guess_data,
    today_pt,
)

logger = logging.getLogger(__name__)


async def run_guess_daily_maintenance(
    *,
    now_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    """Keep historical /guess rows intact (470: A) and freeze today's PT edition."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    today = today_pt(now)

    async with get_task_session() as db:
        swept = await sweep_expired_guess_data(db, today=today)
        edition_frozen = False
        edition_error: Optional[str] = None
        try:
            await get_or_freeze_daily_edition(db, today, now_utc=now)
            edition_frozen = True
        except GuessEditionUnavailableError as exc:
            edition_error = str(exc)
            logger.warning("guess_daily_maintenance could not freeze %s: %s", today, exc)

    if edition_frozen:
        from app.utils.heartbeat import ping_heartbeat_async

        await ping_heartbeat_async("HEARTBEAT_URL_GUESS_DAILY")

    return {
        "day_pt": today.isoformat(),
        "edition_frozen": edition_frozen,
        "edition_error": edition_error,
        **swept,
    }
