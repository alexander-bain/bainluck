"""A player's own chance on a card, and of beating one other player (#16674).

Past guesses in, numbers and plain words out. No database, network or model.

What it holds to:

* A chance cannot hint. Nothing here is given a card's answer, its options or how
  likely they are: only what sort of card it is and what it is about.
* A few guesses never make a big claim. Everyone starts at the rate the crowd gets
  that sort of card right, and that rate counts as ``CROWD_GUESSES`` guesses. Five
  right in a row says 70%, not 100%.
* Each past guess counts once, with the narrowest thing it shares with the card: who
  it is about, else its topic, else only its sort.
* A topic or a name is used, and named, only from ``MIN_GUESSES`` guesses. Below that
  many guesses of the sort there is no number at all.

``Card.subjects`` is the one place that says what a card is about. Content
Understanding links more markets to people, teams and leagues over time; each link is
one more subject here, so the numbers sharpen and the answer keeps its shape.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from app.utils.probability_radar import TOPIC_LABELS, topic_key

SCHEMA_VERSION = "play-chances/v1"

TWO, FOUR, SLIDER = "two", "four", "slider"
SORT_OF_KIND = {
    "side": TWO,
    "versus": TWO,
    "four": FOUR,
    "leader": FOUR,
    "chance": SLIDER,
}

#: A slider is right when it lands this close to the world's number.
WITHIN = 10

#: How often people get each sort of card right. Measured on the public day boards
#: of Nov 28 to Dec 24, 2026: 62% of two-way cards and 35% of four-way cards.
#: Sliders scored 5.9 points of 20 there, which is what ``CROWD_MISSES`` pays (6.1).
CROWD_MISSES = (4, 7, 9, 11, 13, 16, 19, 23, 28, 34)
CROWD_RATE = {
    TWO: 0.62,
    FOUR: 0.35,
    SLIDER: sum(miss <= WITHIN for miss in CROWD_MISSES) / len(CROWD_MISSES),
}
#: How many guesses the crowd's rate counts as. On the same boards, two-way scores
#: differ between players by more than luck alone, by as much as 22 would give.
CROWD_GUESSES = 20

#: Guesses of one sort before there is a number, and on one subject before it is used.
MIN_GUESSES = 5
#: Sliders each player needs before they are compared: one Showdown, or two Dailies.
MIN_DUEL_GUESSES = 10

#: The lowest and highest chance ever said, in percent.
LOWEST, HIGHEST = 5, 95

NONE, OVERALL, TOPIC, ENTITY = "none", "overall", "topic", "entity"

LABELS = {
    TWO: "Your chance of getting this right",
    FOUR: "Your chance of getting this right",
    SLIDER: f"Your chance of landing within {WITHIN}",
}
DUEL_TEXT = "Based on how close you have both guessed before"


@dataclass(frozen=True)
class Subject:
    """One thing a card is about: its topic, or somebody or something it names."""

    key: str
    label: str
    level: str = TOPIC


@dataclass(frozen=True)
class Card:
    """A card nobody has answered yet. There is deliberately no answer to read here."""

    card_id: str
    sort: str | None
    #: In any order: ``ladder`` says which is narrower.
    subjects: tuple[Subject, ...] = ()


@dataclass(frozen=True)
class Guess:
    """One past guess: its sort, whether it was right, how far off, and its subjects."""

    sort: str
    right: bool
    miss: int | None
    about: frozenset[str]


#: What the card calls a topic when that is not its stored name (#15557).
SHOWN_AS = {"Screen and music": TOPIC_LABELS["screen"]}


def topic_subject(raw_topic: Any) -> Subject:
    """The card's topic, called what the card calls it."""
    key = topic_key(raw_topic)
    name = " ".join(str(raw_topic or "").split())
    return Subject(f"topic:{key}", SHOWN_AS.get(name, name) or TOPIC_LABELS[key])


def entity_subject(entity_id: int, name: str) -> Subject:
    return Subject(f"entity:{int(entity_id)}", " ".join(name.split()), ENTITY)


def _miss(raw: Any) -> int | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    if not math.isfinite(raw) or not 0 <= raw <= 100:
        return None
    return round(raw)


def past_guess(row: Mapping[str, Any], entity_ids: Iterable[int] = ()) -> Guess | None:
    """One saved answer, or None when it has no result or is a sort without a chance."""
    sort = SORT_OF_KIND.get(str(row.get("card_kind") or "").strip().lower())
    if sort is None:
        return None
    miss = _miss(row.get("abs_error")) if sort == SLIDER else None
    right = (
        row.get("is_correct") if sort != SLIDER else miss is not None and miss <= WITHIN
    )
    if not isinstance(right, bool) or (sort == SLIDER and miss is None):
        return None
    about = {
        topic_subject(row.get("topic")).key,
        *(f"entity:{int(i)}" for i in entity_ids),
    }
    return Guess(sort, right, miss, frozenset(about))


Step = tuple[Subject | None, list[Guess]]


def ladder(card: Card, guesses: Iterable[Guess]) -> list[Step]:
    """Every past guess of the card's sort, once each, widest step first.

    A subject with too few guesses gets no step. Its guesses count one step wider.

    A name is narrower than the topic. Of two names, the one with fewer past guesses is
    the narrower, as a team is next to its league. It never matters which of them the
    card lists first.
    """
    left = [guess for guess in guesses if guess.sort == card.sort]
    seen = {s.key: sum(s.key in guess.about for guess in left) for s in card.subjects}
    steps: list[Step] = []
    for subject in sorted(
        card.subjects, key=lambda s: (s.level != ENTITY, seen[s.key], s.key)
    ):
        mine = [guess for guess in left if subject.key in guess.about]
        if len(mine) >= MIN_GUESSES:
            steps.append((subject, mine))
            left = [guess for guess in left if subject.key not in guess.about]
    return [(None, left), *reversed(steps)]


def _percent(share: float) -> int:
    return max(LOWEST, min(HIGHEST, round(share * 100)))


def card_chance(card: Card, guesses: Sequence[Guess]) -> dict[str, Any]:
    """One card of the answer. ``player_hit_chance`` is None until there is enough."""
    steps = ladder(card, guesses) if card.sort else []
    behind = sum(len(mine) for _subject, mine in steps)
    if card.sort is None or behind < MIN_GUESSES:
        return {
            "card_id": card.card_id,
            "player_hit_chance": None,
            "label": None,
            "confidence_basis": {
                "level": NONE,
                "topic": None,
                "guesses": behind,
                "text": None,
            },
        }
    rate = CROWD_RATE[card.sort]
    for _subject, mine in steps:
        rate = (CROWD_GUESSES * rate + sum(g.right for g in mine)) / (
            CROWD_GUESSES + len(mine)
        )
    subject, mine = steps[-1]
    return {
        "card_id": card.card_id,
        "player_hit_chance": _percent(rate),
        "label": LABELS[card.sort],
        "confidence_basis": {
            "level": subject.level if subject else OVERALL,
            "topic": subject.label if subject else None,
            "guesses": len(mine) if subject else behind,
            "text": (
                f"Based on your past {subject.label} calls"
                if subject
                else "Based on your past calls"
            ),
        },
    }


# ── Two players, card by card ───────────────────────────────────────────────

#: How likely each miss is, as (miss, share) pairs.
Misses = tuple[tuple[int, float], ...]


def _misses(card: Card, guesses: Sequence[Guess]) -> Misses:
    """How far off this player tends to be on this card, by the same ladder."""
    shares = {miss: 1 / len(CROWD_MISSES) for miss in CROWD_MISSES}
    for _subject, mine in ladder(card, guesses):
        weight = CROWD_GUESSES + len(mine)
        seen = Counter(guess.miss for guess in mine if guess.miss is not None)
        shares = {
            miss: (CROWD_GUESSES * shares.get(miss, 0.0) + seen.get(miss, 0)) / weight
            for miss in {*shares, *seen}
        }
    return tuple(sorted(shares.items()))


@lru_cache(maxsize=256)
def _one_card(mine: Misses, theirs: Misses) -> tuple[tuple[float, float, float], ...]:
    """For me closer, level, and them closer: how likely, and the miss difference then."""
    out = [[0.0, 0.0, 0.0] for _ in range(3)]
    for my_miss, my_share in mine:
        for their_miss, their_share in theirs:
            gap, share = my_miss - their_miss, my_share * their_share
            part = out[(gap > 0) - (gap < 0) + 1]
            part[0] += share
            part[1] += share * gap
            part[2] += share * gap * gap
    return tuple(tuple(part) for part in out)  # type: ignore[return-value]


def chance_of_beating(
    cards: Sequence[Card], mine: Sequence[Guess], theirs: Sequence[Guess]
) -> float:
    """How likely the first player is to finish ahead over these cards.

    By the Showdown's own rule (743: A): the closer guess wins a card, a level card
    counts for both, the most cards wins, and the smaller total miss breaks a tie.
    Worked out card by card, not played out at random, so everyone sees one number.
    Only the last tie-break is rounded off: it takes the total miss as a bell curve.
    """
    # Cards ahead -> how likely, and the first two moments of the total miss gap then.
    lead: dict[int, tuple[float, float, float]] = {0: (1.0, 0.0, 0.0)}
    for card in cards:
        after: dict[int, list[float]] = {}
        parts = _one_card(_misses(card, mine), _misses(card, theirs))
        for ahead, (p, m, s) in lead.items():
            for step, (q, n, t) in zip((1, 0, -1), parts, strict=True):
                spot = after.setdefault(ahead + step, [0.0, 0.0, 0.0])
                spot[0] += p * q
                spot[1] += m * q + p * n
                spot[2] += s * q + 2 * m * n + p * t
        lead = {ahead: (spot[0], spot[1], spot[2]) for ahead, spot in after.items()}

    won = sum(p for ahead, (p, _m, _s) in lead.items() if ahead > 0)
    level, m, s = lead.get(0, (0.0, 0.0, 0.0))
    if level > 0:
        mean = m / level
        spread = math.sqrt(max(0.0, s / level - mean * mean))
        won += level * (
            0.5 * math.erfc(mean / (spread * math.sqrt(2))) if spread else 0.5
        )
    return won


def duel(
    cards: Sequence[Card], mine: Sequence[Guess], theirs: Sequence[Guess]
) -> int | None:
    """The first player's chance in percent, or None unless both have enough sliders."""
    if not cards or any(card.sort != SLIDER for card in cards):
        return None
    for guesses in (mine, theirs):
        if sum(guess.sort == SLIDER for guess in guesses) < MIN_DUEL_GUESSES:
            return None
    return _percent(chance_of_beating(cards, mine, theirs))


def answer(
    cards: Sequence[Card], guesses: Sequence[Guess], *, win: int | None = None
) -> dict[str, Any]:
    """What the page is sent. Percentages are whole numbers, 5 to 95, or None."""
    return {
        "schema_version": SCHEMA_VERSION,
        "cards": [card_chance(card, guesses) for card in cards],
        "win_probability_vs_opponent": win,
        "win_basis": None if win is None else DUEL_TEXT,
    }
