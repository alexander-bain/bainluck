"""#16373: which market cards may be shown, and how many slots may explore.

Pure policy. No database, network, clock, randomness or model call, and nothing
imports it yet. Every spread is exact ``Decimal`` arithmetic on market chances.

Two arms, never mixed:

* ``exploit``: two options, 8 to 30 points apart.
* explore, a bounded share of slots, tagged so its results stay separate:
  ``explore_wide_spread`` (two options, 31 to 55 points apart, that readers would
  expect to be close) and ``explore_multiway`` (three or four options).

A card is only as good as its weakest option. Every option must clear every
check, so no average can hide a dull one. Missing facts refuse a card.

Every allowed card also says which surface may show it (``card_surfaces``). Three-way
and four-way cards are puzzles, for the games only. So is a pair of strangers.
``discover_slots`` is the only way from here to Discover.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Context, Decimal
from enum import Enum
from itertools import pairwise

from app.utils.card_surfaces import (
    Bridge,
    Decision,
    decide,
    one_claim_at_two_marks,
)
from app.utils.exceptional_discover_cards import is_discover_junk_v9

# Hard bounds, inclusive. A policy cannot loosen them. A spread between
# EXPLOIT_MAX_SPREAD and WIDE_MIN_SPREAD belongs to neither arm.
MIN_GAP = Decimal("0.08")
EXPLOIT_MAX_SPREAD = Decimal("0.30")
WIDE_MIN_SPREAD = Decimal("0.31")
WIDE_MAX_SPREAD = Decimal("0.55")
MAX_EXPLORE_SHARE = Decimal("0.15")

#: Profile topics where only a United States market is allowed.
POLITICAL_TOPICS = frozenset({"politics", "geopolitics", "elections"})
UNITED_STATES = frozenset({"us", "country:us"})

# Own context, so a caller's decimal settings cannot round a spread.
_MATH = Context(prec=50)
_ZERO, _ONE = Decimal(0), Decimal(1)


class Arm(str, Enum):
    EXPLOIT = "exploit"
    EXPLORE_WIDE_SPREAD = "explore_wide_spread"
    EXPLORE_MULTIWAY = "explore_multiway"


class DifficultyTier(str, Enum):
    TWO_WAY = "2-way"
    THREE_WAY = "3-way"
    FOUR_WAY = "4-way"


_TIERS = {
    2: DifficultyTier.TWO_WAY,
    3: DifficultyTier.THREE_WAY,
    4: DifficultyTier.FOUR_WAY,
}

#: The order explore slots are offered. Both arms get equal turns, and so do
#: three-way and four-way cards. An empty turn passes to the next kind.
_EXPLORE_TURNS = (
    (Arm.EXPLORE_WIDE_SPREAD, DifficultyTier.TWO_WAY),
    (Arm.EXPLORE_MULTIWAY, DifficultyTier.THREE_WAY),
    (Arm.EXPLORE_WIDE_SPREAD, DifficultyTier.TWO_WAY),
    (Arm.EXPLORE_MULTIWAY, DifficultyTier.FOUR_WAY),
)


class Reason(str, Enum):
    # One option
    MISSING_IDENTITY = "missing_identity"
    DULL_MARKET = "dull_market"
    DEAD_VOLUME = "dead_volume"
    FOREIGN_POLITICS = "foreign_politics"
    WEAK_LEG = "weak_leg"
    # The whole card
    OPTION_COUNT = "option_count"
    REPEATED_MARKET = "repeated_market"
    SHARED_STORY = "shared_story"
    SHARED_ENTITY = "shared_entity"
    MONOTONE_DEADLINE = "monotone_deadline"
    GAP_TOO_SMALL = "gap_too_small"
    BETWEEN_ARMS = "between_arms"
    SPREAD_TOO_WIDE = "spread_too_wide"
    MISSING_PRIOR = "missing_prior"
    OBVIOUS_BLOWOUT = "obvious_blowout"
    ALREADY_SHOWN = "already_shown"


def _unit(name: str, value: Decimal) -> None:
    if not isinstance(value, Decimal):
        raise TypeError(f"{name} must be a Decimal")
    if not value.is_finite() or not _ZERO <= value <= _ONE:
        raise ValueError(f"{name} must be between 0 and 1")


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


@dataclass(frozen=True)
class CardLeg:
    """One option. ``topic``, ``geography`` and ``junk_flags`` are the stored profile's."""

    market_id: str
    title: str
    probability: Decimal
    volume_24h: Decimal | None
    quality: Decimal | None  # 0 to 1, how interesting this option is on its own
    story_key: str
    entities: frozenset[str]
    topic: str
    geography: str | None = None
    unaided_prior: Decimal | None = None  # what a reader would guess, 0 to 1
    junk_flags: frozenset[str] = frozenset()
    outcome_labels: tuple[str, ...] = ()
    predicate_family: str = ""
    deadline_family: str = ""

    def __post_init__(self) -> None:
        _unit("probability", self.probability)
        if self.quality is not None:
            _unit("quality", self.quality)
        if self.unaided_prior is not None:
            _unit("unaided_prior", self.unaided_prior)
        if self.volume_24h is not None and not isinstance(self.volume_24h, Decimal):
            raise TypeError("volume_24h must be a Decimal")
        if isinstance(self.entities, str) or isinstance(self.junk_flags, str):
            raise TypeError("entities and junk_flags must be sets of names")


@dataclass(frozen=True)
class CardCandidate:
    legs: tuple[CardLeg, ...]
    score: Decimal  # the caller's ranking score, 0 to 1. Never a reason to admit.

    def __post_init__(self) -> None:
        _unit("score", self.score)

    @property
    def key(self) -> tuple[str, ...]:
        return tuple(sorted(_norm(leg.market_id) for leg in self.legs))


@dataclass(frozen=True)
class CardPolicy:
    explore_share: Decimal = MAX_EXPLORE_SHARE  # may be lowered, never raised
    #: Same floor as `select_odd_and_culture_sleepers`.
    min_leg_quality: Decimal = Decimal("0.30")
    wide_min_leg_quality: Decimal = Decimal("0.50")
    #: A wide pair must look like a normal contest to a reader ...
    wide_max_expected_gap: Decimal = EXPLOIT_MAX_SPREAD
    #: ... and the market must disagree by at least this much.
    wide_min_surprise: Decimal = Decimal("0.15")

    def __post_init__(self) -> None:
        for name, value in vars(self).items():
            _unit(name, value)
        if self.explore_share > MAX_EXPLORE_SHARE:
            raise ValueError(f"explore_share cannot exceed {MAX_EXPLORE_SHARE}")


DEFAULT_POLICY = CardPolicy()


@dataclass(frozen=True)
class CardVerdict:
    """``arm`` is None exactly when ``reasons`` is not empty."""

    arm: Arm | None
    tier: DifficultyTier | None
    reasons: tuple[Reason, ...]
    min_gap: Decimal | None = None
    weakest_quality: Decimal | None = None
    #: Discover or the games. None when the card is refused altogether.
    surface: Decision | None = None


@dataclass(frozen=True)
class CardSlot:
    card: CardCandidate
    arm: Arm
    tier: DifficultyTier
    min_gap: Decimal
    weakest_quality: Decimal
    surface: Decision


@dataclass(frozen=True)
class Allocation:
    """Exploit slots first, then explore. ``unfilled`` slots had no allowed card."""

    slots: tuple[CardSlot, ...]
    unfilled: int
    rejected: tuple[tuple[CardCandidate, tuple[Reason, ...]], ...]


def exposure_keys(card: CardCandidate) -> frozenset[str]:
    """Everything that may appear only once: each market, story and entity."""
    return frozenset(
        key
        for leg in card.legs
        for key in (
            f"market:{_norm(leg.market_id)}",
            f"story:{_norm(leg.story_key)}",
            *(f"entity:{_norm(entity)}" for entity in leg.entities),
        )
    )


def _shown(exposed: Collection[str]) -> frozenset[str]:
    if isinstance(exposed, str):
        raise TypeError("exposed must be a collection of keys")
    return frozenset(map(_norm, exposed))


def leg_reasons(leg: CardLeg, min_quality: Decimal) -> frozenset[Reason]:
    """Every reason this one option may not appear on any card."""
    reasons: set[Reason] = set()
    topic = _norm(leg.topic)
    names = (leg.market_id, leg.title, leg.story_key, topic, *leg.entities)
    if not leg.entities or not all(_norm(name) for name in names):
        reasons.add(Reason.MISSING_IDENTITY)
    if leg.junk_flags or is_discover_junk_v9(
        leg.title, topic, outcome_labels=leg.outcome_labels
    ):
        reasons.add(Reason.DULL_MARKET)
    # `is_discover_junk_v9` lets an unknown volume through. This policy does not.
    volume = leg.volume_24h
    if volume is None or not volume.is_finite() or volume <= 0:
        reasons.add(Reason.DEAD_VOLUME)
    if topic in POLITICAL_TOPICS and _norm(leg.geography or "") not in UNITED_STATES:
        reasons.add(Reason.FOREIGN_POLITICS)
    if leg.quality is None or leg.quality < min_quality:
        reasons.add(Reason.WEAK_LEG)
    return frozenset(reasons)


def _overlaps(sets: Sequence[frozenset[str]]) -> bool:
    return len(frozenset().union(*sets)) != sum(map(len, sets))


def _is_monotone_deadline_pair(a: CardLeg, b: CardLeg) -> bool:
    """True when two legs look like the same ladder/threshold/deadline question."""
    da, db = _norm(a.deadline_family), _norm(b.deadline_family)
    if da and db and da == db:
        return True
    return one_claim_at_two_marks(a.title, b.title)


def _allows_fate_paradox(legs: Sequence[CardLeg]) -> bool:
    """A 2-way pair sharing a subject is allowed only as contrasting fates."""
    if len(legs) != 2:
        return False
    pa, pb = _norm(legs[0].predicate_family), _norm(legs[1].predicate_family)
    return bool(pa and pb and pa != pb and not _is_monotone_deadline_pair(legs[0], legs[1]))


def _surface(legs: Sequence[CardLeg]) -> Decision:
    """Which surface may show an allowed card.

    Entities are already checked: legs share one only as two fates of one subject.
    """
    if len(legs) != 2:
        return decide("policy_multiway", len(legs))
    shared = sorted(
        frozenset(map(_norm, legs[0].entities)) & frozenset(map(_norm, legs[1].entities))
    )
    if not shared:
        return decide("policy_pair", 2)
    return decide(
        "policy_pair", 2, bridge=Bridge.SAME_SUBJECT, bridge_name=shared[0]
    )


def _wide_pair_reasons(
    low: CardLeg, high: CardLeg, spread: Decimal, policy: CardPolicy
) -> set[Reason]:
    """A wide pair is only worth showing if readers would not see it coming."""
    if low.unaided_prior is None or high.unaided_prior is None:
        return {Reason.MISSING_PRIOR}
    # Negative when a reader would pick the market's underdog.
    expected = _MATH.subtract(high.unaided_prior, low.unaided_prior)
    if (
        expected > policy.wide_max_expected_gap
        or _MATH.subtract(spread, expected) < policy.wide_min_surprise
    ):
        return {Reason.OBVIOUS_BLOWOUT}
    return set()


def evaluate_card(
    card: CardCandidate,
    policy: CardPolicy = DEFAULT_POLICY,
    *,
    exposed: Collection[str] = frozenset(),
) -> CardVerdict:
    """The one arm this card may use, or every reason it may use none.

    ``exposed`` holds ``exposure_keys`` of cards already shown, in any case.
    """
    return _evaluate(card, policy, _shown(exposed))


def _evaluate(
    card: CardCandidate, policy: CardPolicy, shown: frozenset[str]
) -> CardVerdict:
    tier = _TIERS.get(len(card.legs))
    if tier is None:
        return CardVerdict(None, None, (Reason.OPTION_COUNT,))

    legs = sorted(card.legs, key=lambda leg: (leg.probability, leg.market_id))
    gaps = [
        _MATH.subtract(high.probability, low.probability)
        for low, high in pairwise(legs)
    ]
    min_gap = min(gaps)
    multiway = tier is not DifficultyTier.TWO_WAY
    spread = _MATH.subtract(legs[-1].probability, legs[0].probability)
    wide = not multiway and spread >= WIDE_MIN_SPREAD

    floor = policy.min_leg_quality
    if wide:
        floor = max(floor, policy.wide_min_leg_quality)
    # The weakest option decides. There is no average anywhere in this module.
    reasons: set[Reason] = set().union(*(leg_reasons(leg, floor) for leg in legs))

    if len(set(card.key)) != len(legs):
        reasons.add(Reason.REPEATED_MARKET)
    if _overlaps([frozenset({_norm(leg.story_key)}) for leg in legs]):
        reasons.add(Reason.SHARED_STORY)
    if _overlaps([frozenset(map(_norm, leg.entities)) for leg in legs]):
        if not multiway and _is_monotone_deadline_pair(legs[0], legs[1]):
            reasons.add(Reason.MONOTONE_DEADLINE)
        elif not multiway and _allows_fate_paradox(legs):
            # Contrasting-fate pair on the same subject (#16373, Wave 9's best type).
            # Shared story, repeated market, cross-card entity overlap, and monotone
            # deadline/strike ladders remain strictly rejected.
            pass
        else:
            reasons.add(Reason.SHARED_ENTITY)
    if min_gap < MIN_GAP:
        reasons.add(Reason.GAP_TOO_SMALL)
    if not exposure_keys(card).isdisjoint(shown):
        reasons.add(Reason.ALREADY_SHOWN)

    arm = Arm.EXPLOIT
    if multiway:
        arm = Arm.EXPLORE_MULTIWAY
    elif wide:
        arm = Arm.EXPLORE_WIDE_SPREAD
        if spread > WIDE_MAX_SPREAD:
            reasons.add(Reason.SPREAD_TOO_WIDE)
        reasons |= _wide_pair_reasons(legs[0], legs[-1], spread, policy)
    elif spread > EXPLOIT_MAX_SPREAD:
        reasons.add(Reason.BETWEEN_ARMS)

    qualities = [leg.quality for leg in legs if leg.quality is not None]
    weakest = min(qualities) if len(qualities) == len(legs) else None
    ordered = tuple(reason for reason in Reason if reason in reasons)
    if ordered:
        return CardVerdict(None, tier, ordered, min_gap, weakest)
    return CardVerdict(arm, tier, (), min_gap, weakest, _surface(legs))


def explore_quota(slots: int, policy: CardPolicy = DEFAULT_POLICY) -> int:
    """How many of the first ``slots`` slots may explore, rounded down."""
    share = _MATH.multiply(policy.explore_share, Decimal(slots))
    return int(share.to_integral_value(rounding=ROUND_FLOOR))


def _rank(slot: CardSlot) -> tuple[Decimal, Decimal, tuple[str, ...]]:
    # Larger cards rank by their weakest option first, pairs by the caller's score.
    if slot.arm is Arm.EXPLORE_MULTIWAY:
        return -slot.weakest_quality, -slot.card.score, slot.card.key
    return -slot.card.score, _ZERO, slot.card.key


def _take(ranked: Iterable[CardSlot], limit: int, used: set[str]) -> list[CardSlot]:
    """Best first, skipping any card that repeats a market, story or entity."""
    taken: list[CardSlot] = []
    for slot in ranked:
        if len(taken) >= limit:
            break
        keys = exposure_keys(slot.card)
        if used.isdisjoint(keys):
            used |= keys
            taken.append(slot)
    return taken


def _take_explore(
    ranked: Sequence[CardSlot], limit: int, used: set[str], first_turn: int
) -> list[CardSlot]:
    queues = {
        turn: [slot for slot in ranked if (slot.arm, slot.tier) == turn]
        for turn in _EXPLORE_TURNS
    }
    taken: list[CardSlot] = []
    while len(taken) < limit:
        start = first_turn + len(taken)
        for offset in range(len(_EXPLORE_TURNS)):
            turn = _EXPLORE_TURNS[(start + offset) % len(_EXPLORE_TURNS)]
            picked = _take(queues[turn], 1, used)
            if picked:
                taken += picked
                break
        else:
            break
    return taken


def allocate_slots(
    candidates: Iterable[CardCandidate],
    total_slots: int,
    policy: CardPolicy = DEFAULT_POLICY,
    *,
    prior_slots: int = 0,
    prior_explore_slots: int | None = None,
    exposed: Collection[str] = frozenset(),
) -> Allocation:
    """Fill up to ``total_slots``, with explore never above its share.

    * Exploit cards are always the best ones from an exploit-only run, so
      exploring can use up slots but cannot change which exploit cards win them.
    * Unused explore slots go to exploit. Unused exploit slots stay empty.
    * No market, story or entity appears on two cards, in either arm.
    * ``prior_slots`` counts slots already given out in the same series, so
      small sets still reach the share over time (15% of a set of 5 is zero).
    * ``prior_explore_slots`` carries the actual number of exploratory cards
      already issued in the series. When omitted, prior use is conservatively
      reserved at ``MAX_EXPLORE_SHARE`` so lowering the rate mid-series pauses
      new exploration instead of exceeding the cap.
    """
    for name, count in (("total_slots", total_slots), ("prior_slots", prior_slots)):
        if type(count) is not int or count < 0:
            raise ValueError(f"{name} must be a whole number, zero or more")
    if prior_explore_slots is not None:
        if type(prior_explore_slots) is not int or prior_explore_slots < 0:
            raise ValueError("prior_explore_slots must be a whole number, zero or more")
        if prior_explore_slots > prior_slots:
            raise ValueError("prior_explore_slots cannot exceed prior_slots")

    shown = _shown(exposed)
    allowed: list[CardSlot] = []
    rejected: list[tuple[CardCandidate, tuple[Reason, ...]]] = []
    for card in candidates:
        verdict = _evaluate(card, policy, shown)
        if (
            verdict.arm is None
            or verdict.tier is None
            or verdict.min_gap is None
            or verdict.weakest_quality is None
            or verdict.surface is None
        ):
            rejected.append((card, verdict.reasons))
            continue
        allowed.append(
            CardSlot(
                card,
                verdict.arm,
                verdict.tier,
                verdict.min_gap,
                verdict.weakest_quality,
                verdict.surface,
            )
        )
    allowed.sort(key=_rank)
    rejected.sort(key=lambda row: (row[0].key, row[0].score))
    exploit = _take(
        (slot for slot in allowed if slot.arm is Arm.EXPLOIT), total_slots, set()
    )
    explore = [slot for slot in allowed if slot.arm is not Arm.EXPLOIT]
    if prior_explore_slots is None:
        prior_explore_used = explore_quota(prior_slots, DEFAULT_POLICY)
    else:
        prior_explore_used = prior_explore_slots
    turn = prior_explore_used

    slots: tuple[CardSlot, ...] = ()
    for filled in range(total_slots, 0, -1):
        window_allowance = explore_quota(prior_slots + filled, policy) - explore_quota(
            prior_slots, policy
        )
        series_allowance = explore_quota(prior_slots + filled, policy) - prior_explore_used
        wanted = max(0, min(filled, window_allowance, series_allowance))
        # Fewer explore cards need more exploit cards, which can block more
        # explore cards. `wanted` only falls, so this ends.
        while 0 <= filled - wanted <= len(exploit):
            kept = exploit[: filled - wanted]
            used = {key for slot in kept for key in exposure_keys(slot.card)}
            found = _take_explore(explore, wanted, used, turn)
            if len(found) == wanted:
                slots = (*kept, *found)
                break
            wanted = len(found)
        if slots:
            break
    return Allocation(slots, total_slots - len(slots), tuple(rejected))


def exploit_pool(
    slots: Iterable[CardSlot], *, include_explore: bool = False
) -> tuple[CardSlot, ...]:
    """Slots for the main 8 to 30 point comparison. Explore needs an explicit opt-in."""
    return tuple(slot for slot in slots if include_explore or slot.arm is Arm.EXPLOIT)


def discover_slots(slots: Iterable[CardSlot]) -> tuple[CardSlot, ...]:
    """The slots whose card Discover may show too. The games use every slot."""
    return tuple(slot for slot in slots if slot.surface.on_discover)
