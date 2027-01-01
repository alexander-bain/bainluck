"""The rules of a friends-and-family round (#16556): what is dealt and how it is scored.

A round is six pairs, or as few as three when good cards run short. For each pair a
person taps a guess on both cards, sees the answers, then says which was more fun.

Every card is one live public market. ``card_explore_policy`` treats a pair as a
two-option card and has the last word on it, so this module holds no screen of its
own that could let a pair through:

* the main arm holds pairs 8 to 30 points apart;
* the explore arm holds wide pairs that people expect to be close. That needs to
  know what people guess, so ``crowd_guess`` reads it from guesses already saved.
  Until a card has enough of them it cannot be explored, and the 15% cap counts
  over a person's whole history, not one round.

Pure: no database, network, clock or model. Randomness comes from a seed.
"""

from __future__ import annotations

import random
import re
import unicodedata
from collections.abc import Collection, Iterable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from hashlib import sha256
from itertools import combinations
from typing import Any

from app.utils.card_explore_policy import (
    EXPLOIT_MAX_SPREAD,
    MIN_GAP,
    WIDE_MAX_SPREAD,
    WIDE_MIN_SPREAD,
    Arm,
    CardCandidate,
    CardLeg,
    CardSlot,
    allocate_slots,
    exposure_keys,
)
from app.utils.cu_junk_flags import cu_junk_flags
from app.utils.discover_llm_view import clean_profile_string_list, coerce_v2_rating

PAIRS_PER_ROUND = 6
#: Fewer good pairs than this is not a round. The person is told to come back.
MIN_PAIRS = 3

YES_NO = "yes_no"
NAMED = "named"

#: A card must be readable at a glance on a phone.
MAX_TITLE = 110
MAX_LABEL = 48
MAX_NAMED_OPTIONS = 4

#: How many of the best unseen cards one round is drawn from, and how many pairs
#: of them the policy is asked about. Enough for choice, few enough to be quick.
HAND = 48
MAX_CANDIDATES = 240

#: How many cards back a person's history goes.
MAX_SEEN = 2000

#: How hard ``_most_pairs`` looks: how many cards it may go over in all. Every way to
#: pair a few dozen cards fits in this. Hundreds of cards take under a quarter second.
SEARCH_WORK = 20_000

#: People who must have guessed on a card before their guesses say anything.
MIN_CROWD = 4

VERDICTS = ("a_better", "b_better", "both_great", "both_dull")

#: One card as it is saved and sent. ``public_card`` removes the answers.
Card = dict[str, Any]
#: What one person has been dealt so far. ``new_history`` is somebody who just came in.
History = MutableMapping[str, Any]


@dataclass(frozen=True)
class PoolCard:
    """A card that may be dealt, with the facts the policy judges it by."""

    card: Card
    leg: CardLeg
    #: What the radar tells a person about it (#16662): the niches it is in, who it
    #: names and how far each option moved in a day. Kept apart from ``card``, which is
    #: saved and sent before a guess, when a move would give the number away.
    about: Mapping[str, Any] = field(default_factory=dict)

    @property
    def market_id(self) -> int:
        return int(self.card["market_id"])


@dataclass(frozen=True)
class DealtPair:
    a: Card
    b: Card
    arm: str
    tier: str
    gap: int
    #: The stories and names on this pair, so the next round can change the subject.
    keys: tuple[str, ...]


def title_key(title: str) -> str:
    """The same words from two venues give the same key."""
    text = unicodedata.normalize("NFKC", title).casefold().replace("&", " and ")
    words = re.sub(r"[^a-z0-9]+", " ", text).strip()
    return sha256(words.encode()).hexdigest()[:12]


def interest(profile: Mapping[str, Any]) -> Decimal | None:
    """0 to 1: would a friend care? Reach first, then how odd it is, then the stakes.

    The three ratings (1 to 5) are already stored with the market. A market that
    was never rated has no answer here, and the policy refuses it.
    """
    ratings = [
        coerce_v2_rating(profile.get(key)) for key in ("breadth", "oddity", "stakes")
    ]
    if None in ratings:
        return None
    breadth, oddity, stakes = (Decimal(rating - 1) / 4 for rating in ratings)
    return (
        breadth * Decimal("0.45") + oddity * Decimal("0.40") + stakes * Decimal("0.15")
    ).quantize(Decimal("0.0001"))


def make_leg(
    card: Card,
    profile: Mapping[str, Any],
    *,
    volume_24h: Any,
    guess: Decimal | None = None,
) -> CardLeg:
    """The policy's view of one card. Missing facts stay missing, so it is refused."""
    names = [
        entity.get("name") if isinstance(entity, Mapping) else entity
        for entity in profile.get("entities") or ()
    ]
    labels = tuple(str(option["label"]) for option in card["options"])
    return CardLeg(
        market_id=str(card["market_id"]),
        title=str(card["title"]),
        probability=Decimal(leading_percent(card)) / 100,
        volume_24h=None if volume_24h is None else Decimal(str(volume_24h)),
        quality=interest(profile),
        story_key=str(profile.get("story_key") or ""),
        entities=frozenset(clean_profile_string_list(names)),
        topic=str(profile.get("topic") or ""),
        geography=str(profile.get("geography") or "") or None,
        unaided_prior=guess if card["kind"] == YES_NO else None,
        junk_flags=frozenset(cu_junk_flags(labels, profile.get("junk_flags"))),
        outcome_labels=labels,
    )


def leading_percent(card: Card) -> int:
    """The number a pair is matched on: the chance of Yes, or of the favorite."""
    if card["kind"] == YES_NO:
        return int(next(o["percent"] for o in card["options"] if o["id"] == "yes"))
    return max(int(option["percent"]) for option in card["options"])


def yes_no_options(yes_percent: int) -> list[dict[str, Any]]:
    return [
        {"id": "yes", "label": "Yes", "percent": int(yes_percent)},
        {"id": "no", "label": "No", "percent": 100 - int(yes_percent)},
    ]


def crowd_guess(guesses: Iterable[Any]) -> Decimal | None:
    """What people expect a Yes-or-No card to say, 0 to 1. One guess per person.

    A tap on Yes counts as 1, No as 0, and a number from the older pages as itself.
    Two make-believe people, one on each side, keep a small crowd from sounding sure.
    """
    values: list[Decimal] = []
    for guess in guesses:
        if guess in ("yes", "no"):
            values.append(Decimal(int(guess == "yes")))
        elif (
            isinstance(guess, int | float)
            and not isinstance(guess, bool)
            and 0 <= guess <= 100
        ):
            values.append(Decimal(str(guess)) / 100)
    if len(values) < MIN_CROWD:
        return None
    return ((sum(values, Decimal(0)) + 1) / (len(values) + 2)).quantize(
        Decimal("0.0001")
    )


# ── Dealing ────────────────────────────────────────────────────────────────


def _close(a: PoolCard, b: PoolCard) -> bool:
    """Whether the main arm could hold this pair."""
    gap = abs(a.leg.probability - b.leg.probability)
    return a.card["kind"] == b.card["kind"] and MIN_GAP <= gap <= EXPLOIT_MAX_SPREAD


def _in_reach(a: PoolCard, b: PoolCard) -> bool:
    """A cheap first look, so the policy is only asked about pairs it could allow."""
    if _close(a, b):
        return True
    return (
        a.card["kind"] == b.card["kind"]
        and WIDE_MIN_SPREAD
        <= abs(a.leg.probability - b.leg.probability)
        <= WIDE_MAX_SPREAD
        and a.leg.unaided_prior is not None
        and b.leg.unaided_prior is not None
    )


def _candidates(pool: Sequence[PoolCard], rng: random.Random) -> list[CardCandidate]:
    """Pairs of good cards, best first. The seed gives each person a different hand."""

    def luck(share: str) -> Decimal:
        return Decimal(rng.randrange(1000)) / 1000 * Decimal(share)

    hand = sorted(
        pool,
        key=lambda c: ((c.leg.quality or Decimal(0)) + luck("0.35"), c.market_id),
        reverse=True,
    )[:HAND]
    wide: list[CardCandidate] = []
    main: list[CardCandidate] = []
    for a, b in combinations(hand, 2):
        if not _in_reach(a, b):
            continue
        low, high = sorted((a.leg.quality or Decimal(0), b.leg.quality or Decimal(0)))
        # A pair is as good as its duller card. Two subjects beat one.
        score = (
            (low * 2 + high) / 3 * Decimal("0.7")
            + (Decimal("0.1") if a.leg.topic != b.leg.topic else Decimal(0))
            + luck("0.2")
        )
        explores = abs(a.leg.probability - b.leg.probability) >= WIDE_MIN_SPREAD
        (wide if explores else main).append(
            CardCandidate((a.leg, b.leg), score.quantize(Decimal("0.0001")))
        )
    # Cut each arm by itself, or the many main pairs would push the few wide ones out.
    return [
        pair
        for arm in (wide, main)
        for pair in sorted(arm, key=lambda p: p.score, reverse=True)[:MAX_CANDIDATES]
    ]


def _most_pairs(cards: Sequence[PoolCard], limit: int) -> list[CardCandidate]:
    """As many pairs as these cards can make for one round, up to ``limit``.

    ``_candidates`` goes for the best pairs, and one of those can use up the only card
    that two others needed. This pairs the card with the fewest partners first, and
    tries the other ways when that comes up short. No luck is involved: what it finds
    for one new person it finds for the next one too.
    """
    by_id = {card.market_id: card for card in cards}
    keys = {
        market_id: exposure_keys(CardCandidate((card.leg,), Decimal(0)))
        for market_id, card in by_id.items()
    }
    all_partners: dict[int, set[int]] = {market_id: set() for market_id in by_id}
    for a, b in combinations(by_id, 2):
        if _close(by_id[a], by_id[b]) and keys[a].isdisjoint(keys[b]):
            all_partners[a].add(b)
            all_partners[b].add(a)

    best: list[tuple[int, int]] = []
    work = SEARCH_WORK

    def look(partners: dict[int, set[int]], found: list[tuple[int, int]]) -> None:
        nonlocal best, work
        if len(found) > len(best):
            best = found
        free = [market_id for market_id, others in partners.items() if others]
        if len(best) >= limit or len(found) + len(free) // 2 <= len(best) or work <= 0:
            return
        work -= len(partners)

        def scarcest(market_id: int) -> tuple:
            quality = by_id[market_id].leg.quality or Decimal(0)
            return len(partners[market_id]), -quality, market_id

        first = min(free, key=scarcest)
        for second in sorted(partners[first], key=scarcest):
            # A round shows a market, a story or a name once, so these go together.
            used = keys[first] | keys[second]
            gone = {i for i in partners if not keys[i].isdisjoint(used)}
            left = {i: others - gone for i, others in partners.items() if i not in gone}
            look(left, [*found, (first, second)])
            if len(best) >= limit or work <= 0:
                return
        without = {i: others - {first} for i, others in partners.items() if i != first}
        look(without, found)

    look(all_partners, [])
    return [
        CardCandidate((by_id[a].leg, by_id[b].leg), Decimal(0)) for a, b in best[:limit]
    ]


def _unseen(
    pool: Sequence[PoolCard], seen: Collection[int], seen_titles: Collection[str]
) -> list[PoolCard]:
    known, titles = set(seen), set(seen_titles)
    fresh: list[PoolCard] = []
    for entry in pool:
        key = title_key(entry.card["title"])
        if entry.market_id not in known and key not in titles:
            titles.add(key)  # the same words from a second venue are not a second card
            fresh.append(entry)
    return fresh


def _dealt_card(card: Card, rng: random.Random) -> Card:
    """Named options in a random order, so the favorite is not always on top."""
    options = [dict(option) for option in card["options"]]
    if card["kind"] == NAMED:
        rng.shuffle(options)
    return {**card, "options": options}


def deal(
    pool: Sequence[PoolCard],
    *,
    seed: str,
    seen: Collection[int] = (),
    seen_titles: Collection[str] = (),
    recent_keys: Collection[str] = (),
    prior_pairs: int = 0,
    prior_explore: int = 0,
    pairs: int = PAIRS_PER_ROUND,
) -> list[DealtPair]:
    """Up to ``pairs`` pairs this person has not seen. Empty when too few are left."""
    rng = random.Random(sha256(seed.encode()).digest())
    fresh = _unseen(pool, seen, seen_titles)

    def allowed(
        candidates: Iterable[CardCandidate], avoid: Collection[str] = ()
    ) -> tuple[CardSlot, ...]:
        return allocate_slots(
            candidates,
            pairs,
            prior_slots=prior_pairs,
            prior_explore_slots=prior_explore,
            exposed=frozenset(avoid),
        ).slots

    best = _candidates(fresh, rng)
    slots = allowed(best, avoid=recent_keys)
    if len(slots) < pairs:
        # A new subject each round when there are enough. If not, a repeat beats a stop,
        # and so does a plainer pair. The first of the longest is kept.
        slots = max(slots, allowed(best), allowed(_most_pairs(fresh, pairs)), key=len)
    if len(slots) < min(pairs, MIN_PAIRS):
        return []
    by_id = {str(entry.market_id): entry.card for entry in fresh}
    dealt = []
    for slot in slots:
        legs = list(slot.card.legs)
        rng.shuffle(legs)
        a, b = (_dealt_card(by_id[leg.market_id], rng) for leg in legs)
        dealt.append(
            DealtPair(
                a,
                b,
                arm=slot.arm.value,
                tier=slot.tier.value,
                gap=int(slot.min_gap * 100),
                keys=tuple(
                    sorted(
                        k
                        for k in exposure_keys(slot.card)
                        if not k.startswith("market:")
                    )
                ),
            )
        )
    # The policy lists its main pairs first. Mixed in, an explore pair does not stand out.
    rng.shuffle(dealt)
    return dealt


def is_explore(arm: str) -> bool:
    return arm != Arm.EXPLOIT.value


# ── One person's history ───────────────────────────────────────────────────


def new_history() -> dict[str, Any]:
    return {
        "pairs_dealt": 0,
        "explore_dealt": 0,
        "seen": [],
        "seen_titles": [],
        "recent_keys": [],
    }


def mark_seen(history: History, cards: Iterable[Card]) -> None:
    cards = list(cards)
    for key, new in (
        ("seen", [int(card["market_id"]) for card in cards]),
        ("seen_titles", [title_key(card["title"]) for card in cards]),
    ):
        history[key] = list(dict.fromkeys([*history[key], *new]))[-MAX_SEEN:]


def deal_next(
    pool: Sequence[PoolCard], history: History, *, seed: str
) -> list[DealtPair]:
    """The next round for the person with this ``history``, which is brought up to date."""
    known = set(history["seen"])
    # The practice pair is known by its ids alone. Its words may be back from a second venue.
    mark_seen(history, [entry.card for entry in pool if entry.market_id in known])
    dealt = deal(
        pool,
        seed=seed,
        seen=history["seen"],
        seen_titles=history["seen_titles"],
        recent_keys=history["recent_keys"],
        prior_pairs=history["pairs_dealt"],
        prior_explore=history["explore_dealt"],
    )
    if dealt:
        mark_seen(history, [card for pair in dealt for card in (pair.a, pair.b)])
        history["pairs_dealt"] += len(dealt)
        history["explore_dealt"] += sum(is_explore(pair.arm) for pair in dealt)
        history["recent_keys"] = sorted({key for pair in dealt for key in pair.keys})
    return dealt


def practice_pair(pool: Sequence[PoolCard], *, seed: str) -> DealtPair | None:
    """The pair to try before signing in. None when no round could follow it.

    The best pair there is, unless that uses up a card the first round needs. What is
    left has to make a round for anybody, whatever cards their luck would try first.
    """
    found, most = None, MIN_PAIRS - 1
    for pairs in (1, PAIRS_PER_ROUND + 1):
        for pair in deal(pool, seed=seed, pairs=pairs):
            seen = (pair.a, pair.b)
            left = _unseen(
                pool,
                [card["market_id"] for card in seen],
                [title_key(card["title"]) for card in seen],
            )
            sure = allocate_slots(
                _most_pairs(left, PAIRS_PER_ROUND), PAIRS_PER_ROUND
            ).slots
            if len(sure) > most:
                found, most = pair, len(sure)
            if most == PAIRS_PER_ROUND:
                return found
    return found


def rounds_ahead(pool: Sequence[PoolCard], *, seed: str, limit: int) -> list[int]:
    """The pairs in each round that somebody new would be dealt after their practice."""
    practice = practice_pair(pool, seed=seed)
    if practice is None:
        return []
    history = new_history()
    mark_seen(history, (practice.a, practice.b))
    rounds: list[int] = []
    while len(rounds) < limit:
        dealt = deal_next(pool, history, seed=f"{seed}:{len(rounds)}")
        if not dealt:
            break
        rounds.append(len(dealt))
    return rounds


# ── Guessing and scoring ───────────────────────────────────────────────────


def public_card(card: Card) -> Card:
    """What may be sent before a guess: everything except the numbers."""
    return {
        **{key: value for key, value in card.items() if key != "options"},
        "options": [{"id": o["id"], "label": o["label"]} for o in card["options"]],
    }


def score_guess(card: Card, option_id: str) -> dict[str, Any]:
    """The answer to one card. Raises ``ValueError`` for an option it does not have."""
    options = {option["id"]: option for option in card["options"]}
    if option_id not in options:
        raise ValueError("That is not one of the choices on this card.")
    picked = options[option_id]
    best = max(card["options"], key=lambda option: option["percent"])
    off = int(best["percent"]) - int(picked["percent"])
    return {
        "picked": option_id,
        "picked_label": picked["label"],
        "picked_percent": int(picked["percent"]),
        "favorite_label": best["label"],
        "favorite_percent": int(best["percent"]),
        "off": off,
        # A tie at the top has two right answers.
        "right": off == 0,
        "options": [dict(option) for option in card["options"]],
    }


def round_result(
    answers: Sequence[Mapping[str, Any]], *, pairs: int, streak: int
) -> dict[str, Any]:
    """What the last screen says. ``answers`` holds one ``score_guess`` per guess."""
    right = [answer for answer in answers if answer["right"]]
    missed = [answer for answer in answers if not answer["right"]]
    return {
        "pairs": pairs,
        "guesses": len(answers),
        "right": len(right),
        "closest_miss": min((int(a["off"]) for a in missed), default=None),
        "streak": streak,
        "line": closing_line(answers),
    }


def closing_line(answers: Sequence[Mapping[str, Any]]) -> str:
    """One friendly sentence that is true of this round."""
    if not answers:
        return "Thanks for playing."
    right = [answer for answer in answers if answer["right"]]
    if len(right) == len(answers):
        return "Every guess right. That almost never happens."
    if len(right) * 2 < len(answers):
        return "You have a nose for underdogs."
    tight = []
    for answer in right:
        others = [
            int(o["percent"]) for o in answer["options"] if o["id"] != answer["picked"]
        ]
        lead = int(answer["picked_percent"]) - max(others)
        if 0 < lead <= 10 and answer["picked_label"] not in ("Yes", "No"):
            tight.append((lead, str(answer["picked_label"])))
    if tight:
        lead, label = min(tight)
        points = "1 point" if lead == 1 else f"{lead} points"
        return f"Good eye on {label}. It is only {points} ahead."
    if len(right) * 4 >= len(answers) * 3:
        return "You read the world well tonight."
    return "You and the world mostly agree."


def next_streak(streak: int, last_day: str | None, today: str, yesterday: str) -> int:
    """Days in a row with a finished round, counted once a day."""
    if last_day == today:
        return max(1, streak)
    return streak + 1 if last_day == yesterday else 1


def shown_streak(streak: int, last_day: str | None, today: str, yesterday: str) -> int:
    """The streak as it stands now. A missed day ends it."""
    return streak if last_day in (today, yesterday) else 0
