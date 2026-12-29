"""How many of a day's new players come back the next day, by group (#15273).

A group is the link a browser first arrived from (an ad or a friend's link) and how
far it got on that first day. Whoever is in a group has the group's rate as their
odds of coming back.

- The browser keeps its own first day, that link's tags and how far it got, and works
  out by itself whether it came back the next day (569: A). It sends one count for each
  stage it reaches and one if it returns. It forgets all three on its first visit after
  that day.
- The server keeps only totals, one row per first day and link, in the existing
  ``durable_snapshots`` table: no cookie, no person, device, session or address, and not
  even the coarse device class the Daily funnel has (608: A).
- Tags go through the Daily funnel's own sanitizer, with a cap on rows per day.
- ``visit``, ``card_1``, ``card_5`` and ``finish`` are cumulative, each counted once per
  new browser. ``back_*`` is exact: a browser that got to card 5 and stopped adds one to
  ``back_card_5`` only. So the group that stopped at card 5 is ``card_5 - finish``
  players, and ``back_card_5`` of them returned.
- Both are stored under the first day, so one row holds a rate's two halves. A first day
  is closed once the Pacific day after it is over.
- Each stored count writes one ``guess_first_day_group`` line with the row's running
  totals to the private server log, like ``daily_funnel_count``.
"""

from __future__ import annotations

from datetime import date
import logging
from typing import Any, Dict, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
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

router = APIRouter(prefix="/api/guess/funnel", tags=["Guess Funnel"])

FIRST_DAY_EVENTS: Tuple[str, ...] = (
    "visit",
    "card_1",
    "card_5",
    "finish",
    "back_visit",
    "back_card_1",
    "back_card_5",
    "back_finish",
)
FirstDayEvent = Literal[
    "visit",
    "card_1",
    "card_5",
    "finish",
    "back_visit",
    "back_card_1",
    "back_card_5",
    "back_finish",
]

SNAPSHOT_PREFIX = "guess-first-day-group:"
SCHEMA_VERSION = "1"
MAX_LINKS_PER_DAY = 150
MAX_CAS_RETRIES = 6
_OVERFLOW_KEY = "|".join([OVERFLOW_TAG] * 4)


def snapshot_identity(first_day: date) -> str:
    return f"{SNAPSHOT_PREFIX}{first_day.isoformat()}"


class FirstDayEventIn(BaseModel):
    """One aggregate increment. Any other field is refused."""

    model_config = ConfigDict(extra="forbid")

    event: FirstDayEvent
    first_day: date
    utm_source: Optional[str] = Field(default=None, max_length=120)
    utm_medium: Optional[str] = Field(default=None, max_length=120)
    utm_campaign: Optional[str] = Field(default=None, max_length=120)
    utm_content: Optional[str] = Field(default=None, max_length=120)

    @field_validator("first_day")
    @classmethod
    def _near_today(cls, value: date) -> date:
        # A return is sent on the day after the first day, so yesterday has to pass. One
        # more day allows for a device clock on the other side of midnight.
        if not -1 <= (guess_funnel._today_pt() - value).days <= 2:
            raise ValueError("first_day must be today or yesterday (Pacific)")
        return value


def add_count(
    payload: Optional[Dict[str, Any]], *, key: str, event: str
) -> Tuple[Dict[str, Any], str]:
    """The day's rows with one more count, and the key of the row that took it."""
    stored = payload.get("rows") if isinstance(payload, dict) else None
    rows = {k: dict(v) for k, v in (stored or {}).items() if isinstance(v, dict)}
    if key not in rows and len(rows) >= MAX_LINKS_PER_DAY:
        key = _OVERFLOW_KEY
    row = rows.setdefault(key, {})
    row[event] = int(row.get(event, 0) or 0) + 1
    return {"rows": rows}, key


def _log_running_totals(*, first_day: date, key: str, event: str, row: Dict[str, int]) -> None:
    """Totals only rise, so a reader takes the highest value per row and never adds lines up."""
    source, medium, campaign, content = key.split("|")
    logger.info(
        "guess_first_day_group first_day=%s utm_source=%s utm_medium=%s utm_campaign=%s "
        "utm_content=%s event=%s %s",
        first_day.isoformat(),
        log_safe(source),
        log_safe(medium),
        log_safe(campaign),
        log_safe(content),
        log_safe(event),
        " ".join(f"{name}={int(row.get(name, 0) or 0)}" for name in FIRST_DAY_EVENTS),
    )


@router.post("/first-day", status_code=202)
async def record_first_day_event(
    body: FirstDayEventIn,
    db: AsyncSession = Depends(get_db_rw),
) -> Dict[str, Any]:
    """Add one to a first day's totals for the link a browser first came from."""
    key = "|".join(
        (
            sanitize_utm_tag(body.utm_source, DEFAULT_SOURCE),
            sanitize_utm_tag(body.utm_medium, DEFAULT_TAG),
            sanitize_utm_tag(body.utm_campaign, DEFAULT_TAG),
            sanitize_utm_tag(body.utm_content, DEFAULT_TAG),
        )
    )
    identity = snapshot_identity(body.first_day)
    status = "error"
    for _ in range(MAX_CAS_RETRIES):
        read = await read_snapshot(
            db, identity, expected_version=SCHEMA_VERSION, max_age_s=float("inf")
        )
        if not read.ok and not read.missing:
            # Unreachable or unreadable. Refuse the count rather than write over the day.
            status = read.status
            break
        held = read.envelope
        payload, stored_key = add_count(
            held.payload if held is not None else None, key=key, event=body.event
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
            source="guess_first_day",
        )
        result = await publish_cas_snapshot(db, envelope, expected_generation=expected)
        status = str(result.get("status") or "error")
        if status == "ok":
            _log_running_totals(
                first_day=body.first_day,
                key=stored_key,
                event=body.event,
                row=payload["rows"][stored_key],
            )
            return {"accepted": True}
        if status != STATUS_CAS_MISS:
            break
    logger.warning("guess first-day count not stored for %s (status=%s)", identity, status)
    raise HTTPException(status_code=503, detail="Could not store this count right now.")
