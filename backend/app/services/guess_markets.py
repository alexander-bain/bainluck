"""Which markets a saved guess was about, whatever game it came from (#16662, #16674).

Each game keeps that in its own way:

* A Rodeo or Showdown answer is saved under its card's number in the bank
  ("srv-4501"). Until #16675 the website put that same number in the answer's market
  field too. A card number is a row of the bank and never a market, so a bank card is
  always looked up and its market field is never believed.
* A Daily answer is saved without a market at all. The edition of that day knows
  which markets each of its cards was made from.
* Any other answer names its market itself.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import GuessDailyEdition
from app.utils.guess_served_cards import bank_card_number, bank_card_targets


def _number(raw: Any) -> int | None:
    good = isinstance(raw, int) and not isinstance(raw, bool) and raw > 0
    return raw if good else None


def daily_card_markets(snapshot: Any) -> dict[str, list[int]]:
    """The markets behind each card of a Daily, from what it was made from."""
    markets: dict[str, list[int]] = {}
    for row in snapshot if isinstance(snapshot, list) else ():
        if not isinstance(row, Mapping) or row.get("_writer_meta"):
            continue
        card, market = row.get("card_id"), _number(row.get("market_id"))
        if isinstance(card, str) and market is not None:
            markets.setdefault(card, []).append(market)
    return markets


async def markets_behind(
    db: AsyncSession, answers: Sequence[Mapping[str, Any]]
) -> list[tuple[int, ...]]:
    """The markets behind each of these answers, in the same order.

    Each answer needs its ``card_id``, ``game_kind``, ``day_pt`` and ``market_id``. A
    bank card that is gone, or that is about a game, names no market.
    """
    numbers = [bank_card_number(answer["card_id"]) for answer in answers]
    targets = await bank_card_targets(db, (n for n in numbers if n is not None))
    days = sorted(
        {
            answer["day_pt"]
            for answer, number in zip(answers, numbers, strict=True)
            if number is None and answer["game_kind"] == "daily"
        }
    )
    daily: dict[date, dict[str, list[int]]] = {}
    if days:
        editions = (
            await db.execute(
                select(
                    GuessDailyEdition.day_pt, GuessDailyEdition.source_snapshot
                ).where(GuessDailyEdition.day_pt.in_(days))
            )
        ).all()
        daily = {day: daily_card_markets(snapshot) for day, snapshot in editions}
    found: list[tuple[int, ...]] = []
    for answer, number in zip(answers, numbers, strict=True):
        if number is not None:
            market = targets.get(number, (None, None))[0]
            found.append((market,) if market is not None else ())
            continue
        dealt = ()
        if answer["game_kind"] == "daily":
            dealt = daily.get(answer["day_pt"], {}).get(answer["card_id"], ())
        named = _number(answer["market_id"])
        found.append(tuple(dict.fromkeys(dealt)) or ((named,) if named else ()))
    return found
