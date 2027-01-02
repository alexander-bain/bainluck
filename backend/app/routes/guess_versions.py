"""How far ad visitors get on each version of a screen, side by side (#15273).

The browser draws a version at random for a visit and keeps it until the tab closes. The
server adds to one row of totals per Pacific day, test, version and ad: no cookie, no person,
device, session or address, and no answer (608: A). Any other field is refused.

- Totals live in the existing ``durable_snapshots`` table, apart from the Daily funnel's own
  rows, so the per-ad counts read as they always have.
- Tests, versions and steps come from closed lists or shapes. The ad's tags go through the
  Daily funnel's own sanitizer, with a cap on rows per day.
- All of a message's steps are stored or none. 409 means that nothing was stored.
- Each stored message writes one ``guess_version_count`` line with the row's running totals to
  the private server log, like ``daily_funnel_count``.
- ``share_2`` counts ``surprise``, a miss by ten points or more on one of the first five cards, and
  ``question_share``, one card sent to a friend before the score.
- ``share_4`` counts the same two names on cards 6 to 15: ``surprise`` is a miss by 25 points or
  more, or a bold call that came off. It is drawn there, so its rows have no step before that.
  In the Daily funnel, friends who open its link land on ``utm_content=dare_ad``.
- Only ``share_3`` counts ``rival_share``, an ad's own question sent to a friend.
- Only ``card_one_3`` counts ``nudge_due``: a first card still unanswered after the nudge's wait,
  in the version that nudges and in the one that doesn't. ``card_1_waited`` is how many of those
  then answered it.
"""

from __future__ import annotations

from datetime import date
import logging
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes import guess_funnel
from app.routes.guess_funnel import DEFAULT_SOURCE, DEFAULT_TAG, OVERFLOW_TAG, sanitize_utm_tag
from app.services import get_db_rw
from app.services.durable_snapshots import (
    STATUS_CAS_MISS,
    publish_cas_snapshot,
    read_snapshot,
)
from app.utils.durable_state import DurableEnvelope, generation_for
from app.utils.log_safe import log_safe

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/guess/versions", tags=["Guess Versions"])

VERSION_STEPS: Tuple[str, ...] = (
    "landing",
    "card_1",
    "card_2",
    "card_3",
    "card_4",
    "card_5",
    "five_card_result",
    "five_card_share",
    "card_6",
    "card_10",
    "card_15_finish",
    "surprise",
    "question_share",
    "rival_share",
    "nudge_due",
    "card_1_waited",
)
VersionStep = Literal[
    "landing",
    "card_1",
    "card_2",
    "card_3",
    "card_4",
    "card_5",
    "five_card_result",
    "five_card_share",
    "card_6",
    "card_10",
    "card_15_finish",
    "surprise",
    "question_share",
    "rival_share",
    "nudge_due",
    "card_1_waited",
]

SNAPSHOT_PREFIX = "guess-versions:"
SCHEMA_VERSION = "1"
MAX_ROWS_PER_DAY = 250
MAX_CAS_RETRIES = 6


class VersionStepsIn(BaseModel):
    """What one visit adds to its version's totals. Any other field is refused."""

    model_config = ConfigDict(extra="forbid")

    # A new test takes the next number, so its counts never mix with an earlier one's.
    test: str = Field(pattern=r"^(card_one|after_five|share|tomorrow)_[1-9][0-9]?$")
    version: Literal["a", "b", "c", "d"]
    steps: List[VersionStep] = Field(min_length=1, max_length=len(VERSION_STEPS))
    utm_source: Optional[str] = Field(default=None, max_length=120)
    utm_content: Optional[str] = Field(default=None, max_length=120)


def add_steps(
    payload: Optional[Dict[str, Any]], *, key: Tuple[str, str, str, str], steps: List[str]
) -> Tuple[Dict[str, Any], str]:
    """The day's rows with one more of each step, and the key of the row that took them."""
    stored = payload.get("rows") if isinstance(payload, dict) else None
    rows = {k: dict(v) for k, v in (stored or {}).items() if isinstance(v, dict)}
    row_key = "|".join(key)
    if row_key not in rows and len(rows) >= MAX_ROWS_PER_DAY:
        # Made-up ad names share a row, and each version still keeps its own.
        row_key = "|".join((*key[:2], OVERFLOW_TAG, OVERFLOW_TAG))
    row = rows.setdefault(row_key, {})
    for step in dict.fromkeys(steps):
        row[step] = int(row.get(step, 0) or 0) + 1
    return {"rows": rows}, row_key


def _log_running_totals(*, day_pt: date, row_key: str, row: Dict[str, int]) -> None:
    """Totals only rise, so a reader takes the highest value per row and never adds lines up."""
    test, version, source, content = row_key.split("|")
    logger.info(
        "guess_version_count day_pt=%s test=%s version=%s utm_source=%s utm_content=%s %s",
        day_pt.isoformat(),
        log_safe(test),
        log_safe(version),
        log_safe(source),
        log_safe(content),
        " ".join(f"{step}={int(row.get(step, 0) or 0)}" for step in VERSION_STEPS),
    )


@router.post("/step", status_code=202)
async def record_version_steps(
    body: VersionStepsIn,
    db: AsyncSession = Depends(get_db_rw),
) -> Dict[str, Any]:
    """Add one visit's steps to its version's totals for the day."""
    key = (
        body.test,
        body.version,
        sanitize_utm_tag(body.utm_source, DEFAULT_SOURCE),
        sanitize_utm_tag(body.utm_content, DEFAULT_TAG),
    )
    day_pt = guess_funnel._today_pt()
    identity = f"{SNAPSHOT_PREFIX}{day_pt.isoformat()}"
    status = "error"
    sure = True
    for _ in range(MAX_CAS_RETRIES):
        read = await read_snapshot(
            db, identity, expected_version=SCHEMA_VERSION, max_age_s=float("inf")
        )
        if not read.ok and not read.missing:
            # Unreachable or unreadable. Refuse the count rather than write over the day.
            status = read.status
            break
        held = read.envelope
        payload, row_key = add_steps(
            held.payload if held is not None else None, key=key, steps=body.steps
        )
        expected = held.generation if held is not None else None
        now = guess_funnel._now_utc()
        generation = generation_for(now)
        if expected is not None:
            generation = max(generation, expected + 1)
        envelope = DurableEnvelope.build(
            identity=identity,
            schema_version=SCHEMA_VERSION,
            payload=payload,
            generated_at=now,
            generation=generation,
            complete=True,
            source="guess_versions",
        )
        result = await publish_cas_snapshot(db, envelope, expected_generation=expected)
        status = str(result.get("status") or "error")
        if status == "ok":
            _log_running_totals(day_pt=day_pt, row_key=row_key, row=payload["rows"][row_key])
            return {"accepted": True}
        if status != STATUS_CAS_MISS:
            # The write may have landed before its confirmation was lost.
            sure = False
            break
    logger.warning("guess_version_refused day_pt=%s status=%s", day_pt.isoformat(), status)
    if sure:
        raise HTTPException(status_code=409, detail="Nothing was stored. Send it again.")
    raise HTTPException(status_code=503, detail="This count may not have been stored.")
