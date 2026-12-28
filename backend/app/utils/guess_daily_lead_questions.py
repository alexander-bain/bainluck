"""Card 1 chosen by hand for a given day of the Daily.

``data/guess/daily_lead_questions.json`` maps a Pacific day to one two-choice card. The nightly
writer puts that card first and writes the other fourteen around it. Percentages are never
stored: the card reads live prices when the set is drafted and again when it locks, and a card
that can't be played then gives way to the usual opener.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping, Optional

LEAD_QUESTIONS_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "guess" / "daily_lead_questions.json"
)

logger = logging.getLogger(__name__)


def load_daily_lead_questions(path: Optional[Path] = None) -> dict[date, dict[str, Any]]:
    """Return the hand-picked first cards by day. A missing or broken file means none."""
    target = path or LEAD_QUESTIONS_PATH
    try:
        days = json.loads(target.read_text(encoding="utf-8"))["days"]
        return {date.fromisoformat(day): dict(card) for day, card in days.items()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        logger.exception("guess_daily_lead_question file could not be read: %s", target)
        return {}


def lead_question_market_ids(card: Mapping[str, Any]) -> set[int]:
    return {int(opt["market_id"]) for opt in card.get("options") or ()}


def markets_held_for_other_days(
    leads: Mapping[date, Mapping[str, Any]], day: date
) -> set[int]:
    """Markets that lead a later day, which `day` must not use up first."""
    held: set[int] = set()
    for lead_day, card in leads.items():
        if lead_day > day:
            held |= lead_question_market_ids(card)
    return held


def lead_question_refusal(
    card: Mapping[str, Any],
    *,
    day: date,
    market_details: Mapping[int, Mapping[str, Any]],
    reference_time: datetime,
    played_fps: Any = (),
) -> Optional[str]:
    """Return why `card` can't lead `day` at live prices, or None when it can."""
    from app.utils.guess_daily import resolve_card_from_markets
    from app.utils.guess_daily_writer import card_claim_fingerprint

    if card.get("kind") != "versus":
        return "lead_not_a_two_choice_card"
    if card_claim_fingerprint(card) in played_fps:
        return "already_played_card"
    reasons: list[str] = []
    resolved = resolve_card_from_markets(
        {"id": "lead", **card},
        market_details,
        reference_time,
        day_seed=day.isoformat(),
        refusal_reasons_out=reasons,
    )
    if resolved is None:
        return reasons[0] if reasons else "unplayable_market"
    return None
