"""The whole percent that a grouped card's row shares with the page it opens (#14071).

A grouped card that rounds a chance by itself prints another number than the page
whenever the answers of the market share 100: at 52 / 30 / 21 the page prints 50, and a
second rounding prints 52. The page's own rule (``normalize_display_probs``) runs here on
the market's whole list, so the row and the page agree.

A chance that is blended from several venues is on no single page. It is rounded the usual
way, a half up, and never with Python's ``round()``, which takes a half to the even number.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from typing import Any, NamedTuple

from app.utils.graded_card import rendered_duel_percents, rendered_percent
from app.utils.outcome_display import normalize_display_probs

#: Stored prices have six decimals. Two readings closer than this are one price.
_SAME_PRICE = 5e-7


def _chance(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def whole_percent(probability: float) -> int:
    """A chance on its own as a whole percent, a half rounded up like every other surface."""
    return int(rendered_percent(probability) or 0)


def percent_text(probability: float, percent: int) -> str:
    """The percent in words: an open chance never reads 0% or 100%."""
    if percent <= 0 and probability > 0:
        return "<1%"
    if percent >= 100 and probability < 1:
        return ">99%"
    return f"{percent}%"


class PagePrice(NamedTuple):
    probability: float
    percent: int


def price_on_its_page(
    probability: float,
    markets: Iterable[Mapping[str, Any]],
    is_the_answer: Callable[[str], bool],
) -> PagePrice:
    """The chance and percent on the page of the first market pricing this answer so.

    ``markets`` come in the order the card would link to them. Name and price must both
    match: two answers at one price can print two numbers, and a blended chance belongs to
    no page.
    """
    for market in markets:
        listed = market.get("outcomes")
        answers = listed or market.get("top_outcomes") or ()
        rows = [
            {**row, "probability": price, "rendered_percent": None}
            for row in answers
            if isinstance(row, Mapping)
            and (price := _chance(row.get("probability"))) is not None
        ]
        answer = next(
            (
                row
                for row in rows
                if abs(row["probability"] - probability) < _SAME_PRICE
                and is_the_answer(str(row.get("name") or ""))
            ),
            None,
        )
        if answer is None:
            continue
        # A short list, or one with an unpriced answer, is never scaled up to 100.
        normalize_display_probs(
            rows,
            mutually_exclusive=market.get("mutually_exclusive") is True,
            field_complete=bool(listed) and len(rows) == len(answers),
            question=str(market.get("name") or market.get("title") or "") or None,
        )
        shared = answer.get("rendered_percent")
        if shared is not None:
            return PagePrice(float(answer["probability"]), int(shared))
        break
    return PagePrice(probability, whole_percent(probability))


def percent_on_its_page(
    probability: float,
    markets: Iterable[Mapping[str, Any]],
    is_the_answer: Callable[[str], bool],
) -> int:
    """The whole percent of :func:`price_on_its_page`."""
    return price_on_its_page(probability, markets, is_the_answer).percent


def game_side_percent(side: float, other: float) -> int:
    """One side of a game, rounded together with the other so that the two add up to 100."""
    percents = rendered_duel_percents(side, other)
    return int(percents[0] or 0)
