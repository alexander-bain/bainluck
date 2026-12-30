"""The question a paid ad asked, for the people who tapped that ad (#15273).

An ad can ask something that isn't among the day's fifteen cards, such as a Boston question shown
around Boston. Its link carries the name of one two-choice card in ``data/guess/ad_openers.json``,
and the game asks that card first, then plays the day's cards as they are. The card is in nobody's
Daily, so no score, streak or board can move.

Percentages are never stored. They are read live, by the same reader and under the same rules as a
hand-picked card 1 (``guess_daily_lead_questions.py``). A card that can't be asked now is None, and
the visitor starts on the day's own card 1.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.guess_daily import load_site_market_details, resolve_card_from_markets
from app.utils.guess_daily_lead_questions import (
    lead_card_for_writer,
    lead_question_market_ids,
    lead_question_refusal,
)

AD_OPENERS_PATH = Path(__file__).resolve().parents[2] / "data" / "guess" / "ad_openers.json"

# A playable card is read again after ten minutes, and one that can't be asked after one.
PLAYABLE_SECONDS = 600.0
REFUSED_SECONDS = 60.0

logger = logging.getLogger(__name__)

_kept: dict[str, tuple[float, Optional[dict[str, Any]]]] = {}
_reading = asyncio.Lock()


def load_ad_openers(path: Optional[Path] = None) -> dict[str, dict[str, Any]]:
    """Return the ads' cards by link name. A missing or broken file means none."""
    target = path or AD_OPENERS_PATH
    try:
        openers = json.loads(target.read_text(encoding="utf-8"))["openers"]
        return {str(name): dict(card) for name, card in openers.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        logger.exception("guess_ad_opener file could not be read: %s", target)
        return {}


async def _read_opener(
    db: AsyncSession, name: str, card: dict[str, Any], now: datetime
) -> Optional[dict[str, Any]]:
    market_ids = sorted(lead_question_market_ids(card))
    markets = await load_site_market_details(db, market_ids)
    refusal = lead_question_refusal(
        card, day=now.date(), market_details=markets, reference_time=now
    )
    if refusal is not None:
        logger.warning("guess_ad_opener markets=%s refused=%s", market_ids, refusal)
        return None
    resolved = resolve_card_from_markets(
        {"id": f"ad_{name}", **lead_card_for_writer(card)}, markets, now, day_seed=name
    )
    return resolved[0] if resolved else None


async def ad_opener_card(db: AsyncSession, name: str, now: datetime) -> Optional[dict[str, Any]]:
    """Return the named ad's card at live prices, or None when it can't be asked now."""
    card = load_ad_openers().get(name)
    if card is None:
        return None
    async with _reading:
        kept = _kept.get(name)
        if kept is not None and monotonic() < kept[0]:
            return kept[1]
        opener = await _read_opener(db, name, card, now)
        _kept[name] = (monotonic() + (PLAYABLE_SECONDS if opener else REFUSED_SECONDS), opener)
        return opener
