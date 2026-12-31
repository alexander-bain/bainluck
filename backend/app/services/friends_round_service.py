"""Friends-and-family rounds: joining by link, dealing pairs, saving every pick (#16556).

Rulings this file keeps:

* **1A, no money.** Nothing here knows a rate, a balance or a payout. A person's
  rounds are saved apart from the paid helpers' Arena profile, which this file
  never reads or writes, so no balance can grow from a link.
* **2A, public cards only.** Cards come from live public markets, screened by
  ``card_explore_policy``. The owner's private draft sets are never read here.
* **3A, one person per pick.** Every saved pick carries the account number of the
  person who made it. Without an account nothing is saved.

One document per person holds their rounds, changed by compare-and-swap. A pick and
the round it belongs to are saved in one transaction, so a lost reply can be sent
again and is never counted twice.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import random
import secrets
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.models.models import DurableStateSnapshot, FuturesMarket, RankingGrade, User
from app.services import grader_invites
from app.services import taste_arena_service as arena
from app.services.durable_snapshots import (
    STATUS_CAS_MISS,
    STATUS_OK,
    publish_cas_snapshot_in_txn,
    read_snapshot,
)
from app.utils import friends_round as rules
from app.utils.card_explore_policy import DEFAULT_POLICY, leg_reasons
from app.utils.discover_image_policy import filter_refused_image_url
from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY, get_cu_v2_profile
from app.utils.durable_state import DurableEnvelope, generation_for
from app.utils.fun_label_batch import FUN_SINGLES, fun_item_key, fun_reserved
from app.utils.futures_liveness import ENTITY_LINKS_METADATA_KEY
from app.utils.graded_card import rendered_percent
from app.utils.radar_niches import market_facts
from app.utils.ranking_grade_card import build_ranking_grade, snapshot_card_or_marker

logger = logging.getLogger(__name__)

IDENTITY_PREFIX = "friends-round:"
SCHEMA_VERSION = "friends-round/v1"
MAX_AGE_S = 50 * 365 * 86_400
#: The access level a link gives. It opens these rounds and nothing else.
FRIEND = "friend"
#: Marks these picks apart from private sets and paid practice on the same surface.
DECK_MODE = "friends_round"

PT = ZoneInfo("America/Los_Angeles")

POOL_TTL_S = 300.0
#: How long yesterday's pool may stand in when a fresh one cannot be read.
POOL_STALE_S = 3600.0
SCAN_LIMIT = 1200
PRICED_LIMIT = 300
CROWD_ROWS = 4000
#: A market about to be decided would be over before the round is.
MIN_TIME_LEFT = timedelta(hours=36)

#: The owner is told how many rounds somebody new could play, up to this many.
ROUNDS_COUNTED = 10
MAX_PLAY_MS = 600_000
CHECK_SHARE = 0.15
_CAS_TRIES = 4

State = dict[str, Any]
T = TypeVar("T")


class RoundUnavailable(RuntimeError):
    """The cards or the saved rounds could not be read. Nothing was changed."""


class LinkClosed(LookupError):
    """No link that is switched on has that code."""


class RoundRefused(ValueError):
    """The request does not fit the round. The message is for the person to read."""


class TakenOff(PermissionError):
    """The owner took this account off the rounds. A link does not undo that."""


def identity(user_id: int) -> str:
    return f"{IDENTITY_PREFIX}{int(user_id)}"


def _days(now: datetime | None = None) -> tuple[str, str]:
    """Today and yesterday in Pacific time."""
    today = (now or datetime.now(UTC)).astimezone(PT).date()
    return today.isoformat(), (today - timedelta(days=1)).isoformat()


# ── The cards ──────────────────────────────────────────────────────────────

_pool: tuple[float, list[rules.PoolCard]] | None = None
#: A link sent to a group is opened by several people at once. One of them reads.
_pool_lock = asyncio.Lock()


def _site_card(
    market: FuturesMarket,
    withheld: set[int] | None,
    moves: dict[int, dict[str, int]] | None = None,
) -> rules.Card | None:
    """One market as a card, with the name and the numbers its own page shows.

    The numbers come from the site's card for the market, never from the stored
    row, so somebody who looks the market up finds what the round told them.

    ``moves`` is filled with how far each option moved in a day, in points. That is
    not put on the card: a card is sent before the guess is made.
    """
    from app.routes.events import _format_futures_for_search

    outcomes = list(market.outcomes or [])
    # The Arena's own checks on shape: no mixed fields, ladders or player lines.
    if (
        arena._build_card_record_from_market(market, outcomes, enforce_quality=True)
        is None
    ):
        return None
    site = _format_futures_for_search(market, withheld)
    title = " ".join(str(site.get("name") or "").split())
    if not title or len(title) > rules.MAX_TITLE or site.get("no_recent_probability"):
        return None

    rows: list[tuple[str, int, Any]] = []
    moved: dict[str, int] = {}
    for row in site.get("top_outcomes") or ():
        chance = row.get("probability")
        if chance is None:
            continue
        shown = row.get("rendered_percent")
        percent = shown if isinstance(shown, int) else rendered_percent(float(chance))
        if percent is not None:
            rows.append(
                (
                    " ".join(str(row.get("name") or "").split()),
                    int(percent),
                    row.get("id"),
                )
            )
            if (change := row.get("movement")) is not None:
                moved[rows[-1][0].casefold()] = round(100 * float(change))

    by_name = {name.casefold(): percent for name, percent, _id in rows}
    if by_name and set(by_name) <= {"yes", "no"}:
        yes = by_name.get("yes", 100 - by_name.get("no", 0))
        if not 8 <= yes <= 92:
            return None
        kind, options = rules.YES_NO, rules.yes_no_options(yes)
        up = moved.get("yes", -moved["no"] if "no" in moved else None)
        moved = {} if up is None else {"yes": up}
    else:
        rows = sorted(rows, key=lambda row: row[1], reverse=True)[
            : rules.MAX_NAMED_OPTIONS
        ]
        if (
            len(rows) < 2
            or not 10 <= rows[0][1] <= 88
            or rows[-1][1] < 1
            or any(not name or len(name) > rules.MAX_LABEL for name, _p, _id in rows)
        ):
            return None
        kind = rules.NAMED
        options = [
            {"id": f"o{outcome_id}", "label": name, "percent": percent}
            for name, percent, outcome_id in rows
        ]
        moved = {
            option["id"]: moved[option["label"].casefold()]
            for option in options
            if option["label"].casefold() in moved
        }
    if moves is not None:
        moves[int(market.id)] = moved
    return {
        "market_id": int(market.id),
        "title": title,
        "kind": kind,
        "options": options,
        "category": market.category,
        "llm_sport_category": market.llm_sport_category,
        "image_url": filter_refused_image_url(market.image_url),
        "resolution_date": (
            market.resolution_date.isoformat() if market.resolution_date else None
        ),
    }


async def price_cards(
    db: AsyncSession,
    market_ids: Iterable[int],
    *,
    about: dict[int, dict[str, Any]] | None = None,
) -> dict[int, rules.Card]:
    """These markets as cards, at the numbers the site shows now.

    ``about`` is filled with what is stored with each of them that no card carries.
    """
    from app.routes.futures import withheld_price_outcome_ids_for_markets

    ids = sorted({int(i) for i in market_ids})
    if not ids:
        return {}
    markets = (
        (
            await db.execute(
                select(FuturesMarket)
                .options(
                    joinedload(FuturesMarket.sport),
                    selectinload(FuturesMarket.outcomes),
                )
                .where(FuturesMarket.id.in_(ids), FuturesMarket.status == "open")
            )
        )
        .scalars()
        .all()
    )
    withheld = (
        await withheld_price_outcome_ids_for_markets(db, markets) if markets else {}
    )
    cards: dict[int, rules.Card] = {}
    moves: dict[int, dict[str, int]] = {}
    for market in markets:
        try:
            card = _site_card(market, withheld.get(market.id), moves)
        except Exception:  # one bad market must not empty the round
            logger.exception("friends round: market %s could not be drawn", market.id)
            continue
        if card is None:
            continue
        cards[int(market.id)] = card
        if about is not None:
            links = (market.market_metadata or {}).get(ENTITY_LINKS_METADATA_KEY)
            about[int(market.id)] = {
                "moves": moves.get(int(market.id)) or {},
                "league": market.llm_league,
                "shape": market.market_type,
                "linked": links.get("title") if isinstance(links, Mapping) else None,
            }
    return cards


async def _shortlist(
    db: AsyncSession, now: datetime
) -> list[tuple[int, Mapping[str, Any], Any]]:
    """The most interesting live markets: id, stored facts, volume. Not priced yet."""
    rows = (
        await db.execute(
            select(
                FuturesMarket.id,
                FuturesMarket.name,
                FuturesMarket.category,
                FuturesMarket.llm_sport_category,
                FuturesMarket.source,
                FuturesMarket.external_id,
                FuturesMarket.volume_24h,
                FuturesMarket.market_metadata[DISCOVER_LLM_METADATA_KEY],
            )
            .where(
                FuturesMarket.status == "open",
                FuturesMarket.event_id.is_(None),
                FuturesMarket.volume_24h > 0,
                or_(
                    FuturesMarket.resolution_date.is_(None),
                    FuturesMarket.resolution_date > now + MIN_TIME_LEFT,
                ),
            )
            .order_by(FuturesMarket.volume_24h.desc(), FuturesMarket.id)
            .limit(SCAN_LIMIT)
        )
    ).all()
    kept = []
    for market_id, name, category, topic, source, external_id, volume, stored in rows:
        profile = get_cu_v2_profile({DISCOVER_LLM_METADATA_KEY: stored})
        if profile is None or arena._is_disallowed_arena_market_title(
            name or "", topic or category or ""
        ):
            continue
        # Kept back for the owner's own blind test, so nobody else is shown it first.
        if (
            source
            and external_id
            and fun_reserved(
                FUN_SINGLES, fun_item_key((source.strip().lower(), external_id.strip()))
            )
        ):
            continue
        score = rules.interest(profile)
        if score is not None and score >= DEFAULT_POLICY.min_leg_quality:
            kept.append((score, int(market_id), profile, volume))
    kept.sort(key=lambda row: row[0], reverse=True)  # stable: ties stay in volume order
    return [
        (market_id, profile, volume)
        for _s, market_id, profile, volume in kept[:PRICED_LIMIT]
    ]


async def _crowd_guesses(db: AsyncSession, market_ids: set[int]) -> dict[int, Decimal]:
    """What people have guessed on these markets so far. The newest guess per person."""
    saved = RankingGrade.served_card_json
    rows = (
        await db.execute(
            select(
                saved["user_id"].astext,
                saved["card_a_id"].astext,
                saved["guess_a"],
                saved["card_b_id"].astext,
                saved["guess_b"],
            )
            .where(RankingGrade.surface == arena.TASTE_ARENA_SURFACE)
            .order_by(RankingGrade.graded_at.desc())
            .limit(CROWD_ROWS)
        )
    ).all()
    guesses: dict[int, dict[str, Any]] = defaultdict(dict)
    for person, a, guess_a, b, guess_b in rows:
        for card, guess in ((a, guess_a), (b, guess_b)):
            if (
                person
                and card
                and card.isdigit()
                and int(card) in market_ids
                and guess is not None
            ):
                guesses[int(card)].setdefault(person, guess)
    crowd = {
        card: rules.crowd_guess(by_person.values())
        for card, by_person in guesses.items()
    }
    return {card: guess for card, guess in crowd.items() if guess is not None}


async def build_pool(
    db: AsyncSession, now: datetime | None = None
) -> list[rules.PoolCard]:
    """Every card that may be dealt now. The policy's rule for one card decides."""
    shortlist = await _shortlist(db, now or datetime.now(UTC))
    about: dict[int, dict[str, Any]] = {}
    cards = await price_cards(
        db, [market_id for market_id, _p, _v in shortlist], about=about
    )
    crowd = await _crowd_guesses(db, set(cards))
    pool = []
    for market_id, profile, volume in shortlist:
        card = cards.get(market_id)
        if card is None:
            continue
        leg = rules.make_leg(
            card, profile, volume_24h=volume, guess=crowd.get(market_id)
        )
        if not leg_reasons(leg, DEFAULT_POLICY.min_leg_quality):
            stored = about.get(market_id) or {}
            facts = market_facts(
                profile,
                category=card["llm_sport_category"] or card["category"],
                league=stored.get("league"),
                shape=stored.get("shape"),
                linked=stored.get("linked"),
            )
            pool.append(
                rules.PoolCard(
                    card, leg, {"facts": facts, "moves": stored.get("moves") or {}}
                )
            )
    return pool


async def load_pool() -> list[rules.PoolCard]:
    """The pool, read again every few minutes. It is the same for everybody."""
    if _pool and time.monotonic() - _pool[0] < POOL_TTL_S:
        return _pool[1]
    async with _pool_lock:
        return await _read_pool()


async def _read_pool() -> list[rules.PoolCard]:
    """Has its own session: reading a person's rounds sets a short time limit on their
    transaction, which would cut this longer read off."""
    global _pool
    age = time.monotonic() - _pool[0] if _pool else None
    if _pool and age is not None and age < POOL_TTL_S:
        return _pool[1]
    try:
        from app.services.database import async_session_maker

        async with async_session_maker() as db:
            fresh = await build_pool(db)
    except Exception as exc:  # told apart from an empty pool below
        logger.exception("friends round: the pool could not be read")
        if _pool and age is not None and age < POOL_STALE_S:
            return _pool[1]
        raise RoundUnavailable("cards") from exc
    if not fresh:
        logger.warning("friends round: no live market passed the screen")
    _pool = (time.monotonic(), fresh)
    return fresh


def pool_in_hand() -> list[rules.PoolCard] | None:
    """The pool as it was last read, for a page that must not wait for one (#16662).

    None when it was never read here, or so long ago that ``load_pool`` would refuse
    it too.
    """
    if _pool and time.monotonic() - _pool[0] < POOL_STALE_S:
        return _pool[1]
    return None


def _todays_practice() -> str:
    """The seed of the warm-up pair. Everybody gets the same one all day."""
    return f"warm-up:{_days()[0]}"


async def cards_ready() -> dict[str, Any] | None:
    """How many cards could be dealt now, and what somebody new would get out of them.

    The rounds are dealt, not worked out from the number of cards: cards that are all
    alike make no pair, however many there are. None when the cards could not be read,
    which is not the same as none.
    """
    try:
        pool = await load_pool()
    except RoundUnavailable:
        return None
    rounds = await asyncio.to_thread(
        rules.rounds_ahead, pool, seed=_todays_practice(), limit=ROUNDS_COUNTED
    )
    return {
        "ready": len(pool),
        "explorable": sum(entry.leg.unaided_prior is not None for entry in pool),
        "rounds": rounds,
        "more": len(rounds) == ROUNDS_COUNTED,
    }


# ── The warm-up, before signing in ─────────────────────────────────────────

#: Why there is no round. Too few good cards for anybody is not "you are done".
TOO_FEW = "too_few"
PLAYED = "played"


async def open_link(db: AsyncSession, code: str) -> grader_invites.Invite:
    """The link with this code, if it is switched on."""
    try:
        invites, _generation = await grader_invites.load_invites(db)
    except grader_invites.InvitesUnavailable as exc:
        raise RoundUnavailable("links") from exc
    found = None
    for invite in invites:
        # Every code is compared, in constant time, so the answer leaks nothing.
        if (
            hmac.compare_digest(invite["code"].encode(), code.encode())
            and invite["active"]
        ):
            found = invite
    if found is None:
        raise LinkClosed
    return found


async def warm_up(db: AsyncSession, code: str) -> dict[str, Any]:
    """One pair to try before signing in. Nothing about it is saved.

    When no round could follow it, that is said here, and not to somebody who has
    already practiced and signed in for one.
    """
    await open_link(db, code)
    pair = await asyncio.to_thread(
        rules.practice_pair, await load_pool(), seed=_todays_practice()
    )
    if pair is None:
        return {"no_cards": TOO_FEW}
    return {"a": rules.public_card(pair.a), "b": rules.public_card(pair.b)}


async def answer_warm_up(
    db: AsyncSession, code: str, picks: Mapping[str, tuple[int, str]]
) -> dict[str, Any]:
    """The answers to the warm-up pair, at the numbers the site shows now."""
    await open_link(db, code)
    cards = await price_cards(db, [market_id for market_id, _option in picks.values()])
    if any(market_id not in cards for market_id, _option in picks.values()):
        # It closed after it was dealt. The number it was dealt at still answers it.
        cards = {entry.market_id: entry.card for entry in await load_pool()} | cards
    answers = {}
    for side, (market_id, option_id) in picks.items():
        if market_id not in cards:
            raise RoundRefused("That card has closed. Open the link again.")
        answers[side] = _scored(cards[market_id], option_id)
    return answers


# ── One person's rounds ────────────────────────────────────────────────────


def _blank_state() -> State:
    return {
        "joined_at": None,
        "invite_id": None,
        "streak": 0,
        "last_day": None,
        "rounds": 0,
        **rules.new_history(),
        "round": None,
    }


async def load_state(db: AsyncSession, user_id: int) -> tuple[State, int | None]:
    read = await read_snapshot(
        db, identity(user_id), expected_version=SCHEMA_VERSION, max_age_s=MAX_AGE_S
    )
    if read.missing:
        return _blank_state(), None
    if not read.ok or read.envelope is None:
        # "Could not be read" is never "has never played".
        raise RoundUnavailable(read.status)
    return {**_blank_state(), **read.envelope.payload}, read.envelope.generation


async def _change(
    db: AsyncSession, user_id: int, edit: Callable[[State], Awaitable[T]]
) -> T:
    """Apply ``edit`` to one person's rounds and save, with any rows it adds, at once."""
    for _ in range(_CAS_TRIES):
        state, generation = await load_state(db, user_id)
        result = await edit(state)
        now = datetime.now(UTC)
        saved = await publish_cas_snapshot_in_txn(
            db,
            DurableEnvelope.build(
                identity=identity(user_id),
                schema_version=SCHEMA_VERSION,
                payload=state,
                generated_at=now,
                source="friends_round",
                generation=max(generation_for(now), (generation or 0) + 1),
            ),
            expected_generation=generation,
        )
        if saved["status"] == STATUS_OK:
            await db.commit()
            return result
        await db.rollback()
        if saved["status"] != STATUS_CAS_MISS:
            raise RoundUnavailable(saved["status"])
    raise RoundUnavailable("too many changes at once")


async def join(
    db: AsyncSession, *, user_id: int, level: str, code: str, seen: Sequence[int]
) -> None:
    """Let this account in through a link that is on. A higher level is left alone."""
    invite = await open_link(db, code)

    async def edit(state: State) -> None:
        if state["joined_at"] and level == "reader":
            # Joining raised this account's level, so only the owner can have lowered it.
            raise TakenOff
        if state["joined_at"] is None:
            state["joined_at"] = datetime.now(UTC).isoformat()
            state["invite_id"] = invite["id"]
            # The warm-up pair should not come back as somebody's first real pair.
            state["seen"] = [int(i) for i in seen][:2]
        if level == "reader":
            await db.execute(
                update(User)
                .where(User.id == user_id, User.access_level.in_(("reader", "")))
                .values(access_level=FRIEND)
            )

    await _change(db, user_id, edit)
    logger.info("friends round: account %d joined by link %s", user_id, invite["id"])


async def joined_by_link(db: AsyncSession) -> dict[str, int] | None:
    """How many accounts came in by each link, or None when it could not be read."""
    link = DurableStateSnapshot.payload["invite_id"].astext
    try:
        rows = await db.execute(
            select(link, func.count())
            .where(
                DurableStateSnapshot.identity.startswith(IDENTITY_PREFIX),
                link.is_not(None),
            )
            .group_by(link)
        )
        return {invite_id: int(count) for invite_id, count in rows.all()}
    except Exception:  # the links themselves are worth showing without it
        logger.exception("friends round: could not count who joined")
        return None


def _page(state: State) -> dict[str, Any]:
    """What the page needs to draw a round. No number leaves before its guess."""
    today, yesterday = _days()
    current = state["round"]
    page: dict[str, Any] = {
        "streak": rules.shown_streak(
            state["streak"], state["last_day"], today, yesterday
        ),
        "rounds": state["rounds"],
        "round": None,
    }
    if current is not None:
        page["round"] = {
            "id": current["id"],
            "number": current["number"],
            "pairs": [
                {
                    "id": pair["id"],
                    "a": rules.public_card(pair["a"]),
                    "b": rules.public_card(pair["b"]),
                    "answers": pair["answers"],
                    "verdict": pair["verdict"],
                }
                for pair in current["pairs"]
            ],
            "result": _result(state) if _finished(current) else None,
        }
    return page


def _finished(current: Mapping[str, Any]) -> bool:
    return all(pair["verdict"] for pair in current["pairs"])


def _result(state: State) -> dict[str, Any]:
    pairs = state["round"]["pairs"]
    answers = [pair["answers"][side] for pair in pairs for side in ("a", "b")]
    return rules.round_result(answers, pairs=len(pairs), streak=state["streak"])


async def deal_round(
    db: AsyncSession, *, user_id: int, level: str, by_link: bool = False
) -> dict[str, Any]:
    """The page for this person: their round, and whether another page is theirs too."""
    whose = {"owner": level == "owner", "helper": level == "labeler"}
    if whose["helper"] and not by_link:
        # A paid helper belongs on the page that pays. These rounds never do, so only a
        # link opens one, each time. A round they once played by link is no reason to
        # start the next one for them, or to go on with it, when they just came by.
        return whose
    return {**await _round_page(db, user_id=user_id), **whose}


async def _round_page(db: AsyncSession, *, user_id: int) -> dict[str, Any]:
    """The round that is under way, or a new one. Asking twice gives the same round."""
    state, _generation = await load_state(db, user_id)
    if state["round"] and not _finished(state["round"]):
        return _page(state)
    await db.rollback()  # do not hold the read open while the cards are read
    pool = await load_pool()

    async def edit(state: State) -> dict[str, Any]:
        if state["round"] and not _finished(state["round"]):
            return _page(state)
        number = state["rounds"] + 1
        dealt = await asyncio.to_thread(
            rules.deal_next, pool, state, seed=f"{user_id}:{number}:{_days()[0]}"
        )
        if not dealt:
            # They are done only if they have played, and if somebody who had not would
            # be dealt a round now. Otherwise it is the cards that are short.
            done = state["pairs_dealt"] > 0 and await asyncio.to_thread(
                rules.deal, pool, seed="anybody"
            )
            why = PLAYED if done else TOO_FEW
            return {**_page(state), "round": None, "no_cards": why}
        chance = random.Random(secrets.token_bytes(8))
        state["round"] = {
            "id": f"round_{secrets.token_hex(8)}",
            "number": number,
            "dealt_at": datetime.now(UTC).isoformat(),
            "pairs": [
                {
                    "id": f"pair_{secrets.token_hex(8)}",
                    "a": pair.a,
                    "b": pair.b,
                    "arm": pair.arm,
                    "tier": pair.tier,
                    "gap": pair.gap,
                    # A quiet look at whether people read before they tap.
                    "check": chance.random() < CHECK_SHARE,
                    "answers": None,
                    "play_ms": None,
                    "verdict": None,
                }
                for pair in dealt
            ],
        }
        return _page(state)

    return await _change(db, user_id, edit)


def _scored(card: rules.Card, option_id: str) -> dict[str, Any]:
    try:
        return rules.score_guess(card, option_id)
    except ValueError as not_a_choice:
        raise RoundRefused(str(not_a_choice)) from not_a_choice


def _pair(state: State, pair_id: str) -> tuple[int, dict[str, Any]]:
    for index, pair in enumerate((state["round"] or {}).get("pairs", ())):
        if pair["id"] == pair_id:
            return index, pair
    raise RoundRefused("That round is over. Start a new one.")


def _same_card(dealt: rules.Card, now: rules.Card | None) -> bool:
    return now is not None and {o["id"] for o in now["options"]} == {
        o["id"] for o in dealt["options"]
    }


async def save_guesses(
    db: AsyncSession,
    *,
    user_id: int,
    pair_id: str,
    picks: Mapping[str, str],
    play_ms: int,
) -> dict[str, Any]:
    """Keep both guesses and give the answers. The first guesses stand."""
    state, _generation = await load_state(db, user_id)
    _index, pair = _pair(state, pair_id)
    if pair["answers"]:
        return pair["answers"]
    # A round can wait for hours. The answer is the number on the site now, or the
    # number it was dealt at when the market has since closed or changed its choices.
    now = await price_cards(db, [pair[side]["market_id"] for side in ("a", "b")])
    fresh: dict[str, rules.Card] = {}
    for side in ("a", "b"):
        dealt, live = pair[side], now.get(pair[side]["market_id"])
        numbers = (
            {o["id"]: o["percent"] for o in live["options"]}
            if _same_card(dealt, live)
            else {}
        )
        fresh[side] = {
            **dealt,
            "options": [
                {**o, "percent": numbers.get(o["id"], o["percent"])}
                for o in dealt["options"]
            ],
        }
    answers = {side: _scored(fresh[side], picks[side]) for side in ("a", "b")}

    async def edit(state: State) -> dict[str, Any]:
        _i, current = _pair(state, pair_id)
        if current["answers"]:
            return current["answers"]
        current.update(
            fresh, answers=answers, play_ms=max(0, min(MAX_PLAY_MS, int(play_ms)))
        )
        return answers

    return await _change(db, user_id, edit)


def _saved_pick(
    state: State,
    index: int,
    *,
    user_id: int,
    level: str,
    now: datetime,
    first_at: str | None,
) -> dict[str, Any]:
    """The record of one pick, in the shape every reader of Arena picks already knows."""
    current = state["round"]
    pair = current["pairs"][index]
    a, b = pair["a"], pair["b"]
    return {
        "duel_id": pair["id"],
        "user_id": user_id,
        "grader_id": user_id,
        "grader_level": level,
        "audience": "owner" if level == "owner" else "friends",
        "invite_id": state["invite_id"],
        "round_id": current["id"],
        "round_number": current["number"],
        "pair_number": index + 1,
        "arm": pair["arm"],
        "tier": pair["tier"],
        "gap": pair["gap"],
        "card_a_id": a["market_id"],
        "card_b_id": b["market_id"],
        "card_a_title": a["title"],
        "card_b_title": b["title"],
        "guess_a": pair["answers"]["a"]["picked"],
        "guess_b": pair["answers"]["b"]["picked"],
        "actual_a": rules.leading_percent(a),
        "actual_b": rules.leading_percent(b),
        "surprise_a": pair["answers"]["a"]["off"],
        "surprise_b": pair["answers"]["b"]["off"],
        "verdict": pair["verdict"],
        "issue_tags": [],
        "play_ms": pair["play_ms"],
        "first_play_ms": pair["play_ms"],
        "is_check": pair["check"],
        "deck_mode": DECK_MODE,
        # "Practice" is how readers of these rows tell public cards from the owner's
        # own sets. A pick here never sets his fun flag.
        "is_practice": True,
        # The paid Arena asks for the pick first. Here the answers are on screen.
        "saw_answers_first": True,
        "revised": first_at is not None,
        "first_answered_at": first_at or now.isoformat(),
    }


async def _find_pick(db: AsyncSession, pair_id: str) -> RankingGrade | None:
    return (
        await db.execute(
            select(RankingGrade)
            .where(
                RankingGrade.surface == arena.TASTE_ARENA_SURFACE,
                RankingGrade.slate_id == pair_id,
            )
            .limit(1)
        )
    ).scalar_one_or_none()


async def save_pick(
    db: AsyncSession, *, user_id: int, level: str, pair_id: str, verdict: str
) -> dict[str, Any]:
    """Save which card was more fun. Sending it again changes the pick, never adds one."""

    async def edit(state: State) -> dict[str, Any]:
        index, pair = _pair(state, pair_id)
        if not pair["answers"]:
            raise RoundRefused("Tap a guess on both cards first.")
        was_finished = _finished(state["round"])
        pair["verdict"] = verdict

        now = datetime.now(UTC)
        row = await _find_pick(db, pair_id)
        first_at = None
        if row is not None:
            earlier = (
                row.served_card_json if isinstance(row.served_card_json, dict) else {}
            )
            first_at = earlier.get("first_answered_at") or row.graded_at.isoformat()
        record = _saved_pick(
            state, index, user_id=user_id, level=level, now=now, first_at=first_at
        )
        grade = arena.VERDICT_TO_RANKING_GRADE[verdict]
        if row is None:
            db.add(
                build_ranking_grade(
                    slate_id=pair_id,
                    surface=arena.TASTE_ARENA_SURFACE,
                    grader=f"user:{user_id}",
                    expert=level == "owner",
                    position=1,
                    item_key=f"{pair['a']['market_id']}:{pair['b']['market_id']}",
                    grade=grade,
                    served_card=record,
                    graded_at=now,
                )
            )
        else:
            # A Core update: assigning a changed document to the row can be missed.
            await db.execute(
                update(RankingGrade)
                .where(RankingGrade.id == row.id)
                .values(
                    grade=grade,
                    served_card_json=snapshot_card_or_marker(record),
                    graded_at=now,
                )
            )

        if _finished(state["round"]) and not was_finished:
            today, yesterday = _days(now)
            state["rounds"] += 1
            state["streak"] = rules.next_streak(
                state["streak"], state["last_day"], today, yesterday
            )
            state["last_day"] = today
        return {"result": _result(state) if _finished(state["round"]) else None}

    return await _change(db, user_id, edit)
