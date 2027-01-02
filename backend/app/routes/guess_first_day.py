"""How many of a day's new players come back the next day, by group (#15273).

A group is the link a browser first arrived from (an ad or a friend's link) and how
far it got on that first day. Whoever is in a group has the group's rate as their
odds of coming back.

- The browser keeps its own first day, that link's tags and how far it got, and works
  out by itself whether it came back the next day (569: A). It forgets them on its first
  visit after that day, once its counts are stored.
- One message carries every stage the browser has reached that was not confirmed yet, and
  all of it is stored or none. A refused save can't leave a browser at card 5 but not at
  card 1. A browser asks again after a failure, and sets ``unsure`` unless it was told
  that nothing was stored. So ``unsure`` is how many browsers may be counted twice.
- The server keeps only totals, one row per first day and link, in the existing
  ``durable_snapshots`` table: no cookie, no person, device, session or address, and not
  even the coarse device class the Daily funnel has (608: A).
- Tags go through the Daily funnel's own sanitizer, with a cap on rows per day.
- ``visit``, ``card_1``, ``card_5`` and ``finish`` are cumulative, each counted once per
  new browser. ``back_*`` is exact: a browser that got to card 5 and stopped adds one to
  ``back_card_5`` only. So the group that stopped at card 5 is ``card_5 - finish``
  players, and ``back_card_5`` of them returned.
- ``back_by_ad`` is how many of a row's returns opened on a paid ad's link: a new tap on
  an ad, or the ad's page reopened. The rest came back without a new tap.
- ``back_tomorrow_a`` and ``back_tomorrow_b`` are the returns of browsers whose stop after card 10
  left out or had the line about the AI bots playing the next game. ``guess_versions.py``
  counts how many had each (test ``tomorrow_2``), and only browsers on their first day are drawn,
  so its ``card_10`` is what these are divided by. Until then the line was on the five-card
  score (test ``tomorrow_1``, divided by ``five_card_result``).
- Both halves are stored under the first day, so one row holds a rate's two halves. A first day
  is closed once the Pacific day after it is over.
- Each stored count writes one ``guess_first_day_group`` line with the row's running
  totals to the private server log, like ``daily_funnel_count``.
"""

from __future__ import annotations

from datetime import date
import logging
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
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

STAGES: Tuple[str, ...] = ("visit", "card_1", "card_5", "finish")
Stage = Literal["visit", "card_1", "card_5", "finish"]
COUNTS: Tuple[str, ...] = (
    *STAGES,
    *(f"back_{stage}" for stage in STAGES),
    "back_by_ad",
    "unsure",
    "back_tomorrow_a",
    "back_tomorrow_b",
)

SNAPSHOT_PREFIX = "guess-first-day-group:"
SCHEMA_VERSION = "1"
MAX_LINKS_PER_DAY = 150
MAX_CAS_RETRIES = 6
_OVERFLOW_KEY = "|".join([OVERFLOW_TAG] * 4)


def snapshot_identity(first_day: date) -> str:
    return f"{SNAPSHOT_PREFIX}{first_day.isoformat()}"


class FirstDayEventIn(BaseModel):
    """What one browser adds to its first day's totals. Any other field is refused."""

    model_config = ConfigDict(extra="forbid")

    first_day: date
    utm_source: Optional[str] = Field(default=None, max_length=120)
    utm_medium: Optional[str] = Field(default=None, max_length=120)
    utm_campaign: Optional[str] = Field(default=None, max_length=120)
    utm_content: Optional[str] = Field(default=None, max_length=120)
    # The furthest stage already stored for this browser, and the furthest it has reached.
    after: Optional[Stage] = None
    reached: Stage
    returned: bool = False
    # The return opened on a paid ad's link: a new tap on an ad, or the ad's page reopened.
    returned_by_ad: bool = False
    # Which stop after card 10 it had: with the line about the next game (b) or without (a).
    tomorrow: Optional[Literal["a", "b"]] = None
    unsure: bool = False

    @field_validator("first_day")
    @classmethod
    def _near_today(cls, value: date) -> date:
        # A return is sent on the day after the first day. One more day lets a refused one
        # be sent again. Tomorrow allows for a device clock past midnight.
        if not -1 <= (guess_funnel._today_pt() - value).days <= 2:
            raise ValueError("first_day must be today or the two days before (Pacific)")
        return value

    @model_validator(mode="after")
    def _adds_something(self) -> "FirstDayEventIn":
        if not self.counts():
            raise ValueError("nothing to count")
        return self

    def counts(self) -> List[str]:
        done = STAGES.index(self.after) + 1 if self.after else 0
        added = list(STAGES[done : STAGES.index(self.reached) + 1])
        if self.returned:
            added.append(f"back_{self.reached}")
            if self.returned_by_ad:
                added.append("back_by_ad")
            if self.tomorrow:
                added.append(f"back_tomorrow_{self.tomorrow}")
        if added and self.unsure:
            added.append("unsure")
        return added


def add_counts(
    payload: Optional[Dict[str, Any]], *, key: str, counts: List[str]
) -> Tuple[Dict[str, Any], str]:
    """The day's rows with one more of each count, and the key of the row that took it."""
    stored = payload.get("rows") if isinstance(payload, dict) else None
    rows = {k: dict(v) for k, v in (stored or {}).items() if isinstance(v, dict)}
    if key not in rows and len(rows) >= MAX_LINKS_PER_DAY:
        key = _OVERFLOW_KEY
    row = rows.setdefault(key, {})
    for name in counts:
        row[name] = int(row.get(name, 0) or 0) + 1
    return {"rows": rows}, key


def _log_running_totals(*, first_day: date, key: str, row: Dict[str, int]) -> None:
    """Totals only rise, so a reader takes the highest value per row and never adds lines up."""
    source, medium, campaign, content = key.split("|")
    logger.info(
        "guess_first_day_group first_day=%s utm_source=%s utm_medium=%s utm_campaign=%s "
        "utm_content=%s %s",
        first_day.isoformat(),
        log_safe(source),
        log_safe(medium),
        log_safe(campaign),
        log_safe(content),
        " ".join(f"{name}={int(row.get(name, 0) or 0)}" for name in COUNTS),
    )


@router.post("/first-day", status_code=202)
async def record_first_day_event(
    body: FirstDayEventIn,
    db: AsyncSession = Depends(get_db_rw),
) -> Dict[str, Any]:
    """Add one browser's progress to the totals for its first day and first link."""
    key = "|".join(
        (
            sanitize_utm_tag(body.utm_source, DEFAULT_SOURCE),
            sanitize_utm_tag(body.utm_medium, DEFAULT_TAG),
            sanitize_utm_tag(body.utm_campaign, DEFAULT_TAG),
            sanitize_utm_tag(body.utm_content, DEFAULT_TAG),
        )
    )
    counts = body.counts()
    identity = snapshot_identity(body.first_day)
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
        payload, stored_key = add_counts(
            held.payload if held is not None else None, key=key, counts=counts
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
                first_day=body.first_day, key=stored_key, row=payload["rows"][stored_key]
            )
            return {"accepted": True}
        if status != STATUS_CAS_MISS:
            # The write may have landed before its confirmation was lost.
            sure = False
            break
    logger.warning(
        "guess_first_day_refused first_day=%s status=%s", body.first_day.isoformat(), status
    )
    # 409 only when nothing was stored. The browser treats any other failure as unsure.
    if sure:
        raise HTTPException(status_code=409, detail="Nothing was stored. Send it again.")
    raise HTTPException(status_code=503, detail="This count may not have been stored.")
