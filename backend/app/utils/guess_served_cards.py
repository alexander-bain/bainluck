"""Which market a served Rodeo or Showdown card is about (#16675).

A card the Rodeo bank serves is named by its own number: ``srv-4501`` is CARD 4501,
a row of ``guess_rodeo_cards``. Its market is whatever that row points to, and the
two numbers have nothing to do with each other.

Until #16675 the website parsed the card number out of ``srv-4501`` and saved it in
the answer's ``market_id``. So every signed-in Rodeo and Showdown answer named the
wrong market: the subject snapshot kept with the answer was read from whichever
market happened to share the card's number, and anything matching "markets this
person has played" matched the wrong ones. Rows saved that way stay as they are;
``card_id`` still says which card it was, and that is how a reader recovers the
market for them (``probability_radar.played_refs``).

This module is the one place that says what ``srv-<n>`` means, and the one place
the save asks the bank for the truth.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterable, Sequence, TypeVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_BANK_CARD = re.compile(r"^srv-(\d{1,9})$", re.IGNORECASE)

#: (market_id, outcome_id) of a bank card. Either can be missing: a card about a
#: game has no market, and a card built from several outcomes names no single one.
Target = tuple[int | None, int | None]

AnswerT = TypeVar("AnswerT")


def bank_card_number(card_id: Any) -> int | None:
    """The bank card a saved ``card_id`` names, or None when it is not a bank card."""
    match = _BANK_CARD.match(str(card_id or "").strip())
    if not match:
        return None
    number = int(match.group(1))
    return number if number > 0 else None


async def bank_card_targets(
    db: AsyncSession, numbers: Iterable[int]
) -> dict[int, Target]:
    """What each of these bank cards is about. A card not in the bank is left out."""
    wanted = sorted({int(n) for n in numbers})
    if not wanted:
        return {}
    # Here, not at the top: the pure readers of this module do not need the models.
    from app.models.models import GuessRodeoCard

    rows = (
        await db.execute(
            select(
                GuessRodeoCard.id, GuessRodeoCard.market_id, GuessRodeoCard.outcome_id
            ).where(GuessRodeoCard.id.in_(wanted))
        )
    ).all()
    return {
        int(card): (
            int(market) if market is not None else None,
            int(outcome) if outcome is not None else None,
        )
        for card, market, outcome in rows
    }


def true_target(
    card_number: int,
    sent: Target,
    targets: dict[int, Target],
) -> Target:
    """The market and outcome to save for a bank card's answer.

    The bank is the authority: when it knows the card, what the client sent is not
    used at all. When it does not (the card was removed, or the bank could not be
    read), what the client sent is kept, with one exception: a market equal to the
    card's own number is the old habit of saving the card number, and is dropped.
    Nothing is ever saved that is known to be a card number.
    """
    if card_number in targets:
        return targets[card_number]
    market, outcome = sent
    if market is None or int(market) == int(card_number):
        return (None, None)
    return (int(market), int(outcome) if outcome is not None else None)


async def with_bank_card_markets(
    db: AsyncSession, answers: Sequence[AnswerT]
) -> list[AnswerT]:
    """These answers, with every bank card's answer naming its real market.

    ``answers`` are the save's own models (``card_id``, ``market_id``,
    ``outcome_id``, pydantic ``model_copy``). Answers that are not bank cards are
    returned untouched. One read of the bank by key; if it fails the save goes on.
    """
    numbers = {
        number
        for answer in answers
        if (number := bank_card_number(getattr(answer, "card_id", None))) is not None
    }
    if not numbers:
        return list(answers)
    targets: dict[int, Target] = {}
    try:
        # Its own savepoint: a failed read must not spoil the save around it.
        async with db.begin_nested():
            targets = await bank_card_targets(db, numbers)
    except Exception as exc:
        logger.warning(
            "guess save: the card bank could not be read for %d served cards (%s)",
            len(numbers),
            type(exc).__name__,
        )
    fixed: list[AnswerT] = []
    for answer in answers:
        number = bank_card_number(getattr(answer, "card_id", None))
        if number is None:
            fixed.append(answer)
            continue
        market, outcome = true_target(
            number,
            (getattr(answer, "market_id", None), getattr(answer, "outcome_id", None)),
            targets,
        )
        fixed.append(
            answer.model_copy(update={"market_id": market, "outcome_id": outcome})  # type: ignore[attr-defined]
        )
    return fixed
