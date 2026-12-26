"""One person's own chance on the cards of one game (#16674).

The numbers and the words come from ``app.utils.play_chances``. This file reads what
they are worked out from: the cards of a Daily, of a Showdown round or of a deck the
page dealt, and that person's own past guesses.

What it holds to:

* It only reads. No Daily is frozen, no round is touched and no model is asked.
* A card's answer is never read out of the edition, the round or the bank.
* A Daily's own guesses, and anything guessed after them, stay out of that Daily's
  chances. They read the same before it, during it and a week later.
* The one other player in a Showdown is only ever a single number. Their guesses on
  this round are left out of it, because they would hint at how the round went.
* "Could not be read" is an error, never "has not played enough".
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    Entity,
    FuturesMarket,
    GuessDailyEdition,
    GuessShowdownRound,
    GuessShowdownSeat,
    GuessUserAnswer,
    GuessUserGame,
)
from app.services.probability_radar_service import MAX_ANSWERS, RadarUnavailable
from app.utils import play_chances as chances
from app.utils.futures_liveness import ENTITY_LINKS_METADATA_KEY
from app.utils.guess_daily import today_pt
from app.utils.guess_served_cards import bank_card_number, bank_card_targets

#: Cards one request may ask about: a Showdown is ten, a Daily fifteen.
MAX_CARDS = 20
#: The newest past guesses whose markets are looked up for the people they are about.
MAX_LINKED_ANSWERS = 400
#: What the website names a finished link Showdown when it saves it to an account
#: (``buildShowdownSyncPayload`` in ``frontend/lib/guess/sync.ts``).
SAVED_ROUND_PREFIX = "web-showdown-"

Names = dict[int, tuple[chances.Subject, ...]]


class NoSuchGame(LookupError):
    """There is no Daily that day, or no open round by that code."""


# ── What the cards are about ────────────────────────────────────────────────


async def _linked_ids(
    db: AsyncSession, market_ids: Iterable[int]
) -> dict[int, tuple[int, ...]]:
    """Who or what each market names in its title, as far as it has been linked."""
    ids = sorted({int(i) for i in market_ids})
    if not ids:
        return {}
    links = FuturesMarket.market_metadata[ENTITY_LINKS_METADATA_KEY]
    rows = (
        await db.execute(
            select(FuturesMarket.id, links).where(FuturesMarket.id.in_(ids))
        )
    ).all()
    out: dict[int, tuple[int, ...]] = {}
    for market_id, stored in rows:
        title = stored.get("title") if isinstance(stored, Mapping) else None
        if isinstance(title, list):
            named = tuple(
                i for i in title if isinstance(i, int) and not isinstance(i, bool)
            )
            if named:
                out[int(market_id)] = named
    return out


async def _names(db: AsyncSession, market_ids: Iterable[int]) -> Names:
    linked = await _linked_ids(db, market_ids)
    wanted = sorted({i for named in linked.values() for i in named})
    if not wanted:
        return {}
    rows = (
        await db.execute(
            select(Entity.id, Entity.canonical_name).where(Entity.id.in_(wanted))
        )
    ).all()
    called = {int(i): str(name) for i, name in rows if str(name or "").strip()}
    return {
        market: tuple(
            chances.entity_subject(i, called[i]) for i in named if i in called
        )
        for market, named in linked.items()
    }


def _card(
    card_id: str, sort: str | None, topic: Any, markets: Sequence[int], names: Names
) -> chances.Card:
    about = dict.fromkeys(name for market in markets for name in names.get(market, ()))
    return chances.Card(card_id, sort, (chances.topic_subject(topic), *about))


def _market_ids(snapshot: Any) -> dict[str, list[int]]:
    """The markets behind each card of a Daily, from what it was made from."""
    markets: dict[str, list[int]] = {}
    for row in snapshot if isinstance(snapshot, list) else ():
        if not isinstance(row, Mapping) or row.get("_writer_meta"):
            continue
        card, market = row.get("card_id"), row.get("market_id")
        if (
            isinstance(card, str)
            and isinstance(market, int)
            and not isinstance(market, bool)
        ):
            markets.setdefault(card, []).append(market)
    return markets


async def daily_cards(db: AsyncSession, day: date) -> list[chances.Card]:
    """The cards of a Daily that is out. One that is still to come is not given away."""
    row = None
    if day <= today_pt():
        row = (
            await db.execute(
                select(
                    GuessDailyEdition.pack_json, GuessDailyEdition.source_snapshot
                ).where(GuessDailyEdition.day_pt == day)
            )
        ).first()
    if row is None:
        raise NoSuchGame("No Daily for that day.")
    pack, snapshot = row
    markets = _market_ids(snapshot)
    names = await _names(db, (m for found in markets.values() for m in found))
    return [
        _card(
            str(card.get("id") or ""),
            chances.SORT_OF_KIND.get(str(card.get("kind") or "")),
            card.get("topic"),
            markets.get(str(card.get("id") or ""), ()),
            names,
        )
        for card in (pack or {}).get("cards") or ()
        if isinstance(card, Mapping)
    ][:MAX_CARDS]


async def _sliders(
    db: AsyncSession, cards: Sequence[tuple[str, str | None]]
) -> list[chances.Card]:
    """Showdown cards, as (card id, topic). Every one of them is a slider."""
    numbers = {card_id: bank_card_number(card_id) for card_id, _topic in cards}
    targets = await bank_card_targets(
        db, (n for n in numbers.values() if n is not None)
    )
    markets = {
        card_id: [market]
        for card_id, number in numbers.items()
        if number is not None
        and (market := targets.get(number, (None, None))[0]) is not None
    }
    names = await _names(db, (m for found in markets.values() for m in found))
    return [
        # A card without a topic is not in the bank, so nothing is known about it.
        (
            _card(card_id, chances.SLIDER, topic, markets.get(card_id, ()), names)
            if topic is not None
            else chances.Card(card_id, None)
        )
        for card_id, topic in cards
    ]


async def dealt_cards(db: AsyncSession, card_ids: Sequence[str]) -> list[chances.Card]:
    """Cards the page dealt itself, by their numbers in the bank."""
    from app.models.models import GuessRodeoCard

    numbers = {
        n for card_id in card_ids if (n := bank_card_number(card_id)) is not None
    }
    topics: dict[int, str] = {}
    if numbers:
        rows = (
            await db.execute(
                select(GuessRodeoCard.id, GuessRodeoCard.topic).where(
                    GuessRodeoCard.id.in_(sorted(numbers))
                )
            )
        ).all()
        topics = {int(number): str(topic) for number, topic in rows}
    return await _sliders(
        db,
        [(card_id, topics.get(bank_card_number(card_id) or 0)) for card_id in card_ids],
    )


# ── Past guesses ────────────────────────────────────────────────────────────


async def _markets_of(db: AsyncSession, rows: Sequence[Any]) -> list[tuple[int, ...]]:
    """The markets behind each saved answer, however the game it came from kept them."""
    cards = {n for row in rows if (n := bank_card_number(row.card_id)) is not None}
    targets = await bank_card_targets(db, cards)
    days = sorted({row.day_pt for row in rows if row.game_kind == "daily"})
    daily: dict[date, dict[str, list[int]]] = {}
    if days:
        editions = (
            await db.execute(
                select(
                    GuessDailyEdition.day_pt, GuessDailyEdition.source_snapshot
                ).where(GuessDailyEdition.day_pt.in_(days))
            )
        ).all()
        daily = {day: _market_ids(snapshot) for day, snapshot in editions}
    found: list[tuple[int, ...]] = []
    for row in rows:
        number = bank_card_number(row.card_id)
        if number is not None:
            market = targets.get(number, (None, None))[0]
            found.append((market,) if market is not None else ())
        elif row.game_kind == "daily":
            found.append(tuple(daily.get(row.day_pt, {}).get(row.card_id, ())))
        else:
            found.append((row.market_id,) if row.market_id else ())
    return found


async def past_guesses(
    db: AsyncSession,
    user_id: int,
    *,
    cards: Sequence[chances.Card] = (),
    before_daily: date | None = None,
    except_game: int | None = None,
) -> list[chances.Guess]:
    """This account's guesses with a result, newest first.

    ``cards`` are the ones to come. Who a past guess was about is looked up only when
    one of them names somebody, so it costs nothing where nothing is linked.
    """
    saved = GuessUserAnswer
    stmt = select(
        saved.card_kind,
        saved.topic,
        saved.is_correct,
        saved.abs_error,
        saved.card_id,
        saved.market_id,
        saved.game_kind,
        saved.day_pt,
    ).where(saved.user_id == user_id)
    if before_daily is not None:
        first = (
            select(func.min(saved.answered_at))
            .where(
                saved.user_id == user_id,
                saved.game_kind == "daily",
                saved.day_pt == before_daily,
            )
            .scalar_subquery()
        )
        stmt = stmt.where(or_(first.is_(None), saved.answered_at < first))
    if except_game is not None:
        stmt = stmt.where(saved.game_id != except_game)
    rows = (
        await db.execute(
            stmt.order_by(saved.answered_at.desc(), saved.id.desc()).limit(MAX_ANSWERS)
        )
    ).all()

    wanted = {
        s.key for card in cards for s in card.subjects if s.level == chances.ENTITY
    }
    named: list[set[int]] = [set() for _ in rows]
    if wanted:
        markets = await _markets_of(db, rows[:MAX_LINKED_ANSWERS])
        linked = await _linked_ids(db, (m for found in markets for m in found))
        for index, found in enumerate(markets):
            named[index] = {i for market in found for i in linked.get(market, ())}
    guesses = (
        chances.past_guess(row._mapping, ids)
        for row, ids in zip(rows, named, strict=True)
    )
    return [guess for guess in guesses if guess is not None]


# ── The one other player ────────────────────────────────────────────────────


async def _opponent(
    db: AsyncSession, round_id: int, round_code: str, user_id: int
) -> tuple[int, int] | None:
    """The other player's account and their saved game of this round.

    Only when one person has played it, was signed in, and is not the one asking. A
    seat holds no account, on purpose: the account is known only from the game that
    person saved to it.
    """
    seats = (
        await db.execute(
            select(GuessShowdownSeat.hidden_at)
            .where(GuessShowdownSeat.round_id == round_id)
            .limit(2)
        )
    ).all()
    if len(seats) != 1 or seats[0][0] is not None:
        return None
    games = (
        await db.execute(
            select(GuessUserGame.user_id, GuessUserGame.id)
            .where(
                GuessUserGame.game_kind == "showdown",
                GuessUserGame.client_game_id == f"{SAVED_ROUND_PREFIX}{round_code}",
            )
            .limit(2)
        )
    ).all()
    if len(games) != 1 or int(games[0][0]) == user_id:
        return None
    return int(games[0][0]), int(games[0][1])


# ── The three things a page may ask about ───────────────────────────────────


async def read_daily(db: AsyncSession, *, user_id: int, day: date) -> dict[str, Any]:
    try:
        cards = await daily_cards(db, day)
        mine = await past_guesses(db, user_id, cards=cards, before_daily=day)
    except NoSuchGame:
        raise
    except Exception as exc:
        raise RadarUnavailable("chances") from exc
    return chances.answer(cards, mine)


async def read_dealt(
    db: AsyncSession, *, user_id: int, card_ids: Sequence[str]
) -> dict[str, Any]:
    try:
        cards = await dealt_cards(db, card_ids)
        mine = await past_guesses(db, user_id, cards=cards)
    except Exception as exc:
        raise RadarUnavailable("chances") from exc
    return chances.answer(cards, mine)


async def read_showdown(
    db: AsyncSession, *, user_id: int, round_code: str
) -> dict[str, Any]:
    """The ten cards of a link round, and the chance of beating whoever sent it."""
    try:
        row = (
            await db.execute(
                select(
                    GuessShowdownRound.id,
                    GuessShowdownRound.cards_json,
                    GuessShowdownRound.expires_at,
                ).where(GuessShowdownRound.round_code == round_code)
            )
        ).first()
        if row is None or _utc(row.expires_at) <= datetime.now(UTC):
            raise NoSuchGame("Showdown round not found.")
        cards = await _sliders(
            db, [(str(card["id"]), str(card["topic"])) for card in row.cards_json]
        )
        mine = await past_guesses(db, user_id, cards=cards)
        win = None
        other = await _opponent(db, int(row.id), round_code, user_id)
        if other is not None:
            their_id, their_game = other
            theirs = await past_guesses(
                db, their_id, cards=cards, except_game=their_game
            )
            win = chances.duel(cards, mine, theirs)
    except NoSuchGame:
        raise
    except Exception as exc:
        raise RadarUnavailable("chances") from exc
    return chances.answer(cards, mine, win=win)


def _utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
