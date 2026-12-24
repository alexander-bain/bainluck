"""#980: a finished game stored 0 to 0 is asked about once more, on a schedule.

The score job re-reads such a game ONCE and stamps `scores_checked_at` whatever
ESPN answered, so a game that was read before ESPN had called it final stayed
0 to 0 for good: 290 basketball, baseball and football finals at the last count.
The attended repair for them (`scripts/repair_980_boxed_zero_scores.py`) was
written and never run. This is a small page of the same work inside the scheduled
score job, with the repair's own guards IMPORTED, never restated:

* the summary is for this very ESPN id, the same two clubs the same way round,
  and starts within 12 hours of the stored start;
* no other row already holds this game's result;
* ESPN says it is finished, with a score that is not 0 to 0;
* `_corrected_final_score` decides, so a real score is never overwritten.

It writes the two scores and nothing else on the game, and its own mark once the
question is answered. ESPN not answering is never a mark: that game is asked
again next time.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any

from sqlalchemy import DateTime, String, bindparam, text

from app.tasks.base import get_task_session
from app.utils.event_completion import SETTLED_STATUSES
from app.utils.sport_keys import ESPN_SPORT_MAPPING

logger = logging.getLogger(__name__)

#: Games per run and the seconds they may take. 290 games is about six runs.
ZERO_FINAL_LIMIT = 50
ZERO_FINAL_SECONDS = 70
ESPN_PAUSE_S = 0.5

#: Sports in which a finished game cannot be 0 to 0.
_NEVER_SCORELESS = ("basketball_", "baseball_", "americanfootball_")
ZERO_FINAL_SPORTS = tuple(
    sorted(key for key in ESPN_SPORT_MAPPING if key.startswith(_NEVER_SCORELESS))
)

#: A game this young still belongs to the live pass and the ordinary score job.
SETTLED_FOR = timedelta(days=3)

#: `scores_checked_at` marks older than this are the ones that froze the games. An
#: ISO day, compared as text: both sides are ISO 8601 in UTC.
CHECKED_BEFORE = "2026-10-01"
MARK = "zero_final_rechecked_at"

#: Oldest first. Nothing here expires, and the mark is what moves the page on.
_PAGE_SQL = f"""
    SELECT e.id, e.status, e.home_score, e.away_score, e.espn_id,
           e.home_team_name, e.away_team_name, e.commence_time, e.sport_id,
           s.key AS sport_key
    FROM events e
    JOIN sports s ON s.id = e.sport_id
    WHERE e.status IN :settled
      AND s.key IN :sports
      AND e.espn_id IS NOT NULL
      AND e.commence_time < :settled_before
      AND COALESCE(e.home_score, 0) = 0
      AND COALESCE(e.away_score, 0) = 0
      AND jsonb_typeof(e.box_score_data) = 'object'
      AND COALESCE(e.box_score_data->>'scores_checked_at', '') < :checked_before
      AND e.box_score_data->>'{MARK}' IS NULL
    ORDER BY e.commence_time, e.id
    LIMIT :limit
"""

#: Merged inside the database, so a box score another pass writes in the meantime
#: is never replaced by an older copy.
_MARK_SQL = f"""
    UPDATE events
    SET box_score_data = box_score_data
        || jsonb_build_object('{MARK}', CAST(:marked_at AS text))
    WHERE id = :eid
      AND espn_id = :espn_id
      AND jsonb_typeof(box_score_data) = 'object'
"""


def _page_statement():
    return text(_PAGE_SQL).bindparams(
        bindparam("settled", expanding=True, type_=String),
        bindparam("sports", expanding=True, type_=String),
        bindparam("settled_before", type_=DateTime(timezone=True)),
    )


async def recheck_zero_finals(
    limit: int = ZERO_FINAL_LIMIT,
    max_seconds: float = ZERO_FINAL_SECONDS,
    clock: Callable[[], float] = monotonic,
) -> dict[str, Any]:
    """One page. Never raises: the score job it rides in must still run."""
    out: dict[str, Any] = {
        "selected": 0,
        "asked": 0,
        "corrected": 0,
        "corrected_ids": [],
        "left_as_stored": 0,
        "absent_at_espn": 0,
        "espn_did_not_answer": 0,
        "changed_meanwhile": 0,
        "stopped_on_time": False,
        "errors": [],
    }
    started = clock()
    espn = None
    try:
        # Loaded inside the try: a worker that cannot load the repair's rules
        # (they live in scripts/) must still run the score job.
        from app.services.espn_api import ESPNAPIService
        from scripts.repair_980_boxed_zero_scores import (
            _WRITE_SQL,
            VERDICT_ERROR,
            VERDICT_NO_ANSWER,
            VERDICT_WRITE,
            adjudicate,
            fixture_params,
            typed,
        )

        espn = ESPNAPIService()
        async with get_task_session() as session:
            rows = (
                await session.execute(
                    _page_statement(),
                    {
                        "settled": sorted(SETTLED_STATUSES),
                        "sports": list(ZERO_FINAL_SPORTS),
                        "settled_before": datetime.now(timezone.utc) - SETTLED_FOR,
                        "checked_before": CHECKED_BEFORE,
                        "limit": limit,
                    },
                )
            ).all()
            out["selected"] = len(rows)
            for row in rows:
                if clock() - started > max_seconds:
                    out["stopped_on_time"] = True
                    break
                out["asked"] += 1
                try:
                    verdict = await adjudicate(session, espn, row)
                    if verdict["verdict"] == VERDICT_ERROR:
                        out["espn_did_not_answer"] += 1
                        await session.rollback()
                        continue
                    if verdict["verdict"] == VERDICT_WRITE:
                        written = await session.execute(
                            typed(_WRITE_SQL),
                            {
                                "eid": row.id,
                                "home_score": verdict["home_score"],
                                "away_score": verdict["away_score"],
                                "status": row.status,
                                "espn_id": row.espn_id,
                                **fixture_params(row),
                            },
                        )
                        if written.rowcount != 1:
                            # The game moved since the page was read: not ours.
                            out["changed_meanwhile"] += 1
                            await session.rollback()
                            continue
                    await session.execute(
                        text(_MARK_SQL),
                        {
                            "eid": row.id,
                            "espn_id": row.espn_id,
                            "marked_at": datetime.now(timezone.utc).isoformat(),
                        },
                    )
                    # The score and its mark are one transaction.
                    await session.commit()
                except Exception as exc:  # noqa: BLE001 — one game, not the page
                    await session.rollback()
                    out["errors"].append(f"{row.id}: {str(exc)[:120]}")
                    continue
                if verdict["verdict"] == VERDICT_WRITE:
                    out["corrected"] += 1
                    out["corrected_ids"].append(row.id)
                elif verdict["verdict"] == VERDICT_NO_ANSWER:
                    out["absent_at_espn"] += 1
                else:
                    out["left_as_stored"] += 1
                await asyncio.sleep(ESPN_PAUSE_S)
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"page: {str(exc)[:200]}")
        logger.warning("zero finals: page failed: %s", exc)
    finally:
        if espn is not None:
            await espn.close()
    logger.info(
        "zero finals: %d asked of %d selected, %d corrected from ESPN %s, "
        "%d left as stored, %d absent at ESPN, %d ESPN did not answer, "
        "%d changed meanwhile, %d errors, stopped on time=%s",
        out["asked"],
        out["selected"],
        out["corrected"],
        out["corrected_ids"],
        out["left_as_stored"],
        out["absent_at_espn"],
        out["espn_did_not_answer"],
        out["changed_meanwhile"],
        len(out["errors"]),
        out["stopped_on_time"],
    )
    return out


#: The score job's share of the 300 s hard limit (`task_time_limit`) when the schedule
#: runs it. With the page above and one slow ESPN read after each, it ends in time.
SCHEDULED_BOX_SCORE_SECONDS = 140


async def run_scheduled_score_job(limit: int, priority_calibration: bool) -> dict[str, Any]:
    """The score job as the schedule runs it (#980).

    First one page of old finals still stored 0 to 0, then the ordinary pass. The page
    goes first because it is the bounded one: it asks about at most 50 games, and once
    they are answered it costs one query.
    """
    from app.tasks import espn_sync

    zero_finals = await recheck_zero_finals()
    stats = await espn_sync._backfill_box_scores(
        limit=limit,
        priority_calibration=priority_calibration,
        max_seconds=SCHEDULED_BOX_SCORE_SECONDS,
    )
    stats["zero_finals"] = zero_finals
    logger.info(
        "Box score backfill: %d checked, %d box scores stored, %d scores filled, "
        "%d with nothing at ESPN, %d ESPN did not answer, %d errors, stopped on time=%s",
        stats["checked"], stats["fetched"], stats["scores_backfilled"],
        stats["skipped_no_data"], stats.get("authority_dark", 0), stats["errors"],
        bool(stats.get("stopped_on_time")),
    )
    return stats
