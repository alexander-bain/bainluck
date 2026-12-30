"""What tomorrow's Daily opens on, for the score of someone who has finished today's five cards (#15273).

The set for tomorrow is written in the evening and locks at midnight Pacific, so there are two
answers during a day:

- Once it is written, its own first card.
- Before that, the card picked by hand for the day (``daily_lead_questions.json``), when it passes
  the checks the writer makes before it puts that card first: live prices, never played before, and
  no story played in the last seven days.

Prices move until midnight, and a pair whose sides draw too close is dropped then. So a pair needs
``CLEAR_GAP`` points between its sides here, more than the game itself asks for. Whenever the
answer isn't clear it is None, and the score screen says nothing about tomorrow.

Only the card's one-line name is given out, never a percentage or which side is ahead.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from time import monotonic
from typing import Any, Mapping, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import GuessDailyEdition
from app.utils.guess_daily import (
    PT_TZ,
    VERSUS_GAP,
    _is_draft_edition,
    load_daily_schedule,
    load_site_market_details,
    resolve_card_from_markets,
)
from app.utils.guess_daily_lead_questions import (
    lead_card_for_writer,
    lead_question_market_ids,
    lead_question_refusal,
    load_daily_lead_questions,
)
from app.utils.guess_story_clusters import story_clusters

CLEAR_GAP = VERSUS_GAP + 4
KEPT_SECONDS = 300.0

logger = logging.getLogger(__name__)

_kept: Optional[tuple[date, float, Optional[str]]] = None
# What earlier days played, by the day it is asked for. It can't change before that day begins.
_played: Optional[tuple[date, Any]] = None
_reading = asyncio.Lock()


async def _played_before(db: AsyncSession, day: date) -> Any:
    """Every card played before ``day``, or None while the day before it has no locked set."""
    global _played
    if _played is not None and _played[0] == day:
        return _played[1]
    from app.utils.guess_daily_writer import collect_all_played_fingerprints

    played = await collect_all_played_fingerprints(db, day)
    if day - timedelta(days=1) not in played.values():
        return None
    _played = (day, played)
    return played


def _written_first_card(edition: GuessDailyEdition) -> Optional[Mapping[str, Any]]:
    if not _is_draft_edition(edition):
        return None
    entry = edition.pack_json.get("draft_day_entry")
    easy = (entry.get("step_cards") or {}).get("easy") if isinstance(entry, Mapping) else None
    return easy[0] if easy and isinstance(easy[0], Mapping) else None


async def _read(db: AsyncSession, day: date, now: datetime) -> Optional[str]:
    # A day in the repo's own schedule is played as scheduled, whatever was written for it.
    if day.isoformat() in load_daily_schedule()["days"]:
        return None
    edition = await db.scalar(select(GuessDailyEdition).where(GuessDailyEdition.day_pt == day))
    picked = load_daily_lead_questions().get(day) if edition is None else None
    card = picked if edition is None else _written_first_card(edition)
    if card is None or card.get("kind") != "versus":
        return None

    markets = await load_site_market_details(db, sorted(lead_question_market_ids(card)))
    if picked is not None:
        played = await _played_before(db, day)
        if played is None:
            return None
        refusal = lead_question_refusal(
            picked, day=day, market_details=markets, reference_time=now, played_fps=played
        )
        if refusal is None and not story_clusters(
            lead_card_for_writer(picked), markets
        ).isdisjoint(played.recent_clusters):
            refusal = "story_played_in_the_last_week"
        if refusal is not None:
            logger.info("guess_tomorrow day=%s refused=%s", day.isoformat(), refusal)
            return None

    resolved = resolve_card_from_markets(
        {"id": "tomorrow", **lead_card_for_writer(card)}, markets, now, day_seed=day.isoformat()
    )
    if resolved is None:
        return None
    first, second = (option["percent"] for option in resolved[0]["options"])
    if abs(first - second) < CLEAR_GAP:
        return None
    return str(card.get("short") or "").strip() or None


async def tomorrows_first_card(db: AsyncSession, now: datetime) -> tuple[date, Optional[str]]:
    """Return the next Pacific day and the one-line name of the card it opens on, or None."""
    global _kept
    day = now.astimezone(PT_TZ).date() + timedelta(days=1)
    async with _reading:
        if _kept is None or _kept[0] != day or monotonic() >= _kept[1]:
            _kept = (day, monotonic() + KEPT_SECONDS, await _read(db, day, now))
        return day, _kept[2]
