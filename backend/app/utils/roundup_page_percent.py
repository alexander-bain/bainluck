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
from collections.abc import Callable, Iterable, Mapping, Sequence
from types import SimpleNamespace
from typing import Any, NamedTuple

from app.utils.graded_card import rendered_duel_percents, rendered_percent
from app.utils.outcome_display import (
    mark_kalshi_ask_ceilings,
    normalize_display_probs,
    open_kalshi_yes_bid,
)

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


def book_columns(market: Any, outcome: Any) -> dict[str, float]:
    """The bid and ask that decide whether the page gives this stored answer a share.

    An open Kalshi answer that nobody bids on has a share of zero, also when it has no
    price. Without its bid it looks like an answer whose price is unknown, and the page's
    rule then leaves the other answers as they are.
    """
    bid = _chance(open_kalshi_yes_bid(market, outcome))
    if bid is None:
        return {}
    ask = _chance(getattr(outcome, "current_yes_ask", None))
    book = {"current_yes_bid": bid}
    return book if ask is None else {**book, "current_yes_ask": ask}


def nobody_bids(market: Mapping[str, Any], answer: Any) -> bool:
    """Whether the page prints no number for this answer, whatever price is stored (418-A)."""
    if not isinstance(answer, Mapping):
        return False
    listing = SimpleNamespace(source=market.get("source"), status=market.get("status"))
    book = SimpleNamespace(
        current_yes_bid=_chance(answer.get("current_yes_bid")),
        is_winner=answer.get("is_winner"),
        resolution_source=answer.get("resolution_source"),
    )
    return open_kalshi_yes_bid(listing, book) == 0


def as_on_their_pages(markets: Iterable[Any]) -> list[Any]:
    """The markets a card picks from, without the prices that their pages hold back.

    Every selector starts here, so an answer that nobody bids on can't be a row, a leader or
    a move. It stays in its list, where it takes no share.
    """
    screened = []
    for market in markets:
        if isinstance(market, Mapping):
            market = {
                **market,
                **{
                    field: [
                        {**a, "probability": None} if nobody_bids(market, a) else a
                        for a in market[field]
                    ]
                    for field in ("outcomes", "top_outcomes")
                    if isinstance(market.get(field), (list, tuple))
                },
            }
        screened.append(market)
    return screened


def _rows_of(market: Mapping[str, Any], answers: Iterable[Any]) -> list[dict]:
    """The answers as the page prepares them for its rule, unpriced ones included."""
    listing = SimpleNamespace(source=market.get("source"), status=market.get("status"))
    rows = []
    for place, answer in enumerate(answers):
        if not isinstance(answer, Mapping):
            continue
        row = {
            "id": place,
            **answer,
            "probability": _chance(answer.get("probability")),
            "rendered_percent": None,
        }
        book = SimpleNamespace(
            current_yes_bid=_chance(answer.get("current_yes_bid")),
            current_yes_ask=_chance(answer.get("current_yes_ask")),
            is_winner=answer.get("is_winner"),
            resolution_source=answer.get("resolution_source"),
        )
        mark_kalshi_ask_ceilings(listing, [row], {row["id"]: book})
        rows.append(row)
    return rows


def _price_in(
    probability: float,
    market: Mapping[str, Any],
    is_the_answer: Callable[[str], bool],
) -> tuple[dict | None, PagePrice | None]:
    """The answer that the market prices so, and its share of 100 if it has one."""
    listed = market.get("outcomes")
    answers = listed or market.get("top_outcomes") or ()
    rows = _rows_of(market, answers)
    priced_so = [
        row
        for row in rows
        if row["probability"] is not None
        and abs(row["probability"] - probability) < _SAME_PRICE
        and is_the_answer(str(row.get("name") or ""))
    ]
    if not priced_so:
        return None, None
    answer = min(priced_so, key=lambda row: bool(row.get("kalshi_no_bid")))
    if answer.get("kalshi_no_bid"):
        return answer, None
    # A short list, or one with an answer of unknown price, is never scaled up to 100.
    normalize_display_probs(
        rows,
        mutually_exclusive=market.get("mutually_exclusive") is True,
        field_complete=bool(listed) and len(rows) == len(answers),
        question=str(market.get("name") or market.get("title") or "") or None,
    )
    shared = answer.get("rendered_percent")
    if shared is None:
        return answer, None
    return answer, PagePrice(float(answer["probability"]), int(shared))


def price_on_its_page(
    probability: float,
    markets: Iterable[Mapping[str, Any]],
    is_the_answer: Callable[[str], bool],
) -> PagePrice | None:
    """The chance and percent on the page of the first market pricing this answer so.

    ``markets`` come in the order the card would link to them. Name and price must both
    match: two answers at one price can print two numbers, and a blended chance belongs to
    no page. ``None`` when the only page with this price holds it back: nobody bids on it.
    """
    withheld = False
    for market in markets:
        answer, shared = _price_in(probability, market, is_the_answer)
        if shared is not None:
            return shared
        if answer is None:
            continue
        if not answer.get("kalshi_no_bid"):
            break
        withheld = True
    else:
        if withheld:
            return None
    return PagePrice(probability, whole_percent(probability))


class Move(NamedTuple):
    then: int
    now: int


def move_on_its_page(
    then: float,
    now: float,
    market: Mapping[str, Any],
    is_the_answer: Callable[[str], bool],
    *,
    answers_then: Sequence[Mapping[str, Any]] | None = None,
) -> Move | None:
    """Two readings of an answer as percents of one kind, or ``None`` when they are not.

    A share of 100 and a plain reading are two scales: from 55 in a list of 131 to 61 in a
    list of 124 is up 7 in shares (42 to 49), and never 55 to 49. So both ends are what the
    page printed: its share of the list then (``answers_then``) and now. How near a share is
    to its reading does not matter, as the other end can be far from its own. Only when the
    earlier list is not known are both ends readings, and only while the page prints that
    reading, give or take its rounding. A share and a page that shares nothing are no move,
    and neither are two shares that go against the readings. Neither end may be a price that
    nobody bid on.
    """
    percent = percent_on_its_page(now, (market,), is_the_answer)
    if percent is None:
        return None
    _, shared = _price_in(now, market, is_the_answer)
    answer, earlier = _price_in(
        then, {**market, "outcomes": answers_then, "top_outcomes": None}, is_the_answer
    )
    if answer is not None and answer.get("kalshi_no_bid"):
        return None
    if earlier is None:
        # The page then is not known. A reading can stand in while the page still prints one.
        near = abs(percent - now * 100) < 1
        return Move(whole_percent(then), percent) if near else None
    if shared is None and earlier.percent != whole_percent(then):
        return None
    if (percent - earlier.percent) * (now - then) < 0:
        return None
    return Move(earlier.percent, percent)


def percent_on_its_page(
    probability: float,
    markets: Iterable[Mapping[str, Any]],
    is_the_answer: Callable[[str], bool],
) -> int | None:
    """The whole percent of :func:`price_on_its_page`."""
    price = price_on_its_page(probability, markets, is_the_answer)
    return None if price is None else price.percent


def game_side_percent(side: float, other: float) -> int:
    """One side of a game, rounded together with the other so that the two add up to 100."""
    percents = rendered_duel_percents(side, other)
    return int(percents[0] or 0)
