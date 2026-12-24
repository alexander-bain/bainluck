"""Discover or the games: which surface may show a card made of several markets (#16373).

PILLAR: DISCOVER · SHIP: a group on Discover always belongs together. A card that
sets two strangers side by side, or asks the player to pick one of three or four,
stays in the Daily and the Rodeo.

Discover shows three kinds of card and nothing else:

1. A collection from one world. Its members share a story, a show, a league, a
   race, an award season, or one test they all face.
2. A pair about one subject with two different fates.
3. Members joined by one place, one person or one moment.

The rest is ``game_only``: two famous things that share only a famous stage, a long
shot set beside a stranger for scale, a giant beside an underdog, and a puzzle.

The games may use every card. This module only ever says no to Discover.

A maker is named here or Discover refuses it. ``decide`` answers ``game_only`` for a
name it does not know, and ``tests/test_card_surfaces_16373.py`` fails until a new
maker is listed.

Pure: no database, network, clock or model, and no import from the app.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any


class Surface(str, Enum):
    DISCOVER = "discover"
    GAME_ONLY = "game_only"


class Bridge(str, Enum):
    """What joins the members of a card."""

    SAME_WORLD = "same_world"
    SAME_SUBJECT = "same_subject"
    SAME_PERSON = "same_person"
    SAME_CITY = "same_city"
    SAME_MOMENT = "same_moment"
    # These three join nothing. They say what a card of strangers has instead.
    ARENA = "arena"
    YARDSTICK = "yardstick"
    NONE = "none"


#: The only bridges Discover accepts.
TRUE_BRIDGES: frozenset[Bridge] = frozenset(
    {
        Bridge.SAME_WORLD,
        Bridge.SAME_SUBJECT,
        Bridge.SAME_PERSON,
        Bridge.SAME_CITY,
        Bridge.SAME_MOMENT,
    }
)


class Form(str, Enum):
    """What a card does with its members. Their number alone never decides it."""

    COLLECTION = "collection"  # lists every member with its own chance
    PAIR = "pair"  # two members side by side
    PUZZLE = "puzzle"  # hides the chances and asks which is likeliest


class Reason(str, Enum):
    # Discover may show it
    ONE_WORLD = "one_world"
    TWO_FATES = "two_fates_of_one_subject"
    SHARED_CONTEXT = "shared_place_person_or_moment"
    # Only the games may show it
    UNKNOWN_MAKER = "unknown_maker"
    TOO_FEW_MEMBERS = "too_few_members"
    YARDSTICK = "yardstick"
    PUZZLE = "puzzle"
    ARENA_ONLY = "only_a_stage_in_common"
    NO_BRIDGE = "no_bridge"
    ONE_FATE = "one_fate_at_two_marks"
    STAMPED = "stamped_game_only"


@dataclass(frozen=True)
class Maker:
    """What one maker can promise about every card it makes."""

    proves: Bridge
    form: Form = Form.COLLECTION
    #: A yardstick by design. No bridge that a caller claims can bring it to Discover.
    games_only: bool = False


@dataclass(frozen=True)
class Decision:
    surface: Surface
    reason: Reason
    maker: str
    form: Form
    bridge: Bridge
    bridge_name: str = ""

    @property
    def on_discover(self) -> bool:
        return self.surface is Surface.DISCOVER

    def stamp(self) -> dict[str, Any]:
        """What a finished card carries, so that any door can read the answer."""
        return {
            "surface": self.surface.value,
            "surface_reason": self.reason.value,
            "form": self.form.value,
            "bridge": {"kind": self.bridge.value, "name": self.bridge_name or None},
        }


#: Generators of ``exceptional_discover_cards``. G3, G4 and G6 prove no bridge by
#: themselves: a shared number, a shared stage and a model's idea are not one. Their
#: card reaches Discover only when the caller names the true bridge.
COMBINATION_MAKERS: dict[str, Maker] = {
    "G1_parallel_family": Maker(Bridge.SAME_WORLD),
    "G1_same_entity_fate": Maker(Bridge.SAME_SUBJECT, Form.PAIR),
    "G2_persona_crossroads": Maker(Bridge.SAME_PERSON, Form.PAIR),
    "G2_same_city_state_bridge": Maker(Bridge.SAME_CITY, Form.PAIR),
    "G3_shared_numeric_timeline": Maker(Bridge.NONE, Form.PAIR),
    "G4_cross_arena_marquee": Maker(Bridge.ARENA, Form.PAIR),
    "G5b_longshot_yardstick": Maker(Bridge.YARDSTICK, Form.PAIR, games_only=True),
    "G5_david_vs_goliath_foil": Maker(Bridge.YARDSTICK, Form.PAIR, games_only=True),
    "G6_llm_scout": Maker(Bridge.NONE, Form.PAIR),
}

#: Arms of ``card_explore_policy``. Its cards ask the player which is likelier.
POLICY_MAKERS: dict[str, Maker] = {
    "policy_pair": Maker(Bridge.NONE, Form.PAIR),
    "policy_multiway": Maker(Bridge.NONE, Form.PUZZLE),
}

#: Bundles folded out of the ranked deck by ``discover_bundles``, and published hubs.
FEED_MAKERS: dict[str, Maker] = {
    "comparison": Maker(Bridge.SAME_WORLD),
    "story_theme": Maker(Bridge.SAME_WORLD),
    "awards_theme": Maker(Bridge.SAME_WORLD),
    "deadline_family": Maker(Bridge.SAME_WORLD),
    "swings": Maker(Bridge.SAME_MOMENT),
    "published_collection": Maker(Bridge.SAME_WORLD),
}

#: Kinds of round-up. Each definition also declares its relations, and a finished
#: round-up is judged by those (``decide_relations``).
ROUNDUP_MAKERS: dict[str, Maker] = {
    "awards_category_roundup": Maker(Bridge.SAME_WORLD),
    "awards_ceremony": Maker(Bridge.SAME_WORLD),
    "big_movers_today": Maker(Bridge.SAME_MOMENT),
    "biggest_movers": Maker(Bridge.SAME_MOMENT),
    "ceremony_award_categories": Maker(Bridge.SAME_WORLD),
    "container_machinery": Maker(Bridge.SAME_WORLD),
    "cross_domain_yardsticks": Maker(Bridge.YARDSTICK, games_only=True),
    "field_band": Maker(Bridge.SAME_WORLD),
    "field_leaders": Maker(Bridge.SAME_WORLD),
    "field_selection": Maker(Bridge.SAME_WORLD),
    "fun_scout_set": Maker(Bridge.SAME_SUBJECT),
    "headliners_and_hosts": Maker(Bridge.SAME_WORLD),
    "league_award_ladders": Maker(Bridge.SAME_WORLD),
    "league_division_races": Maker(Bridge.SAME_WORLD),
    "long_shot_movers": Maker(Bridge.SAME_MOMENT),
    "nfl_division_roundup": Maker(Bridge.SAME_WORLD),
    "opening_weekend_slate": Maker(Bridge.SAME_WORLD),
    "register_closest": Maker(Bridge.SAME_WORLD),
    "same_deadline_board": Maker(Bridge.SAME_MOMENT),
    "series_hub": Maker(Bridge.SAME_WORLD),
    "sibling_family": Maker(Bridge.SAME_WORLD),
    "subject_sequence": Maker(Bridge.SAME_SUBJECT),
    "team_active_streaks": Maker(Bridge.SAME_WORLD),
    "tech_ai_race": Maker(Bridge.SAME_WORLD),
    "week_events": Maker(Bridge.SAME_WORLD),
    "week_prop_leaders": Maker(Bridge.SAME_WORLD),
    "window_events_closest": Maker(Bridge.SAME_MOMENT),
    "window_events_upsets": Maker(Bridge.SAME_MOMENT),
    "yardstick_pair": Maker(Bridge.YARDSTICK, games_only=True),
}

MAKERS: dict[str, Maker] = {
    **COMBINATION_MAKERS,
    **POLICY_MAKERS,
    **FEED_MAKERS,
    **ROUNDUP_MAKERS,
}

#: The relations a round-up may declare (``CLOSED_GROUPING_RELATIONS``), and the
#: bridge each one gives. ``yardstick`` is the one that joins nothing.
RELATION_BRIDGES: dict[str, Bridge] = {
    "same_subject": Bridge.SAME_SUBJECT,
    "same_event": Bridge.SAME_WORLD,
    "same_series": Bridge.SAME_WORLD,
    "same_measure": Bridge.SAME_WORLD,
    "sibling": Bridge.SAME_WORLD,
    "twin": Bridge.SAME_WORLD,
    "implies": Bridge.SAME_WORLD,
    "path": Bridge.SAME_WORLD,
    "same_window": Bridge.SAME_MOMENT,
    "movement": Bridge.SAME_MOMENT,
    "by_when": Bridge.SAME_MOMENT,
    "yardstick": Bridge.YARDSTICK,
}

#: The type of a finished card that only the games may show. Discover draws a
#: ``bundle``. It has no drawing for this one.
GAME_CARD_TYPE = "game_card"


def _admit(maker: str, form: Form, bridge: Bridge, name: str, members: int) -> Decision:
    if bridge is Bridge.SAME_SUBJECT and members == 2:
        reason = Reason.TWO_FATES
    elif bridge in (Bridge.SAME_WORLD, Bridge.SAME_SUBJECT):
        reason = Reason.ONE_WORLD
    else:
        reason = Reason.SHARED_CONTEXT
    return Decision(Surface.DISCOVER, reason, maker, form, bridge, name)


def decide(
    maker: str,
    members: int,
    *,
    bridge: Bridge | str | None = None,
    bridge_name: str = "",
    form: Form | str | None = None,
    fates_differ: bool | None = None,
) -> Decision:
    """Which surface may show a card of ``members`` markets made by ``maker``.

    ``bridge`` is what the caller says joins them. Without it the maker's own promise
    counts. A maker that proves no bridge needs one that also has a ``bridge_name``.

    ``form`` says what the card does with its members. Without it a maker of pairs
    that hands over three or more has made a puzzle, not a collection.

    ``fates_differ`` is ``False`` when both members make one claim about their subject
    at two dates or two amounts. That is a ladder. It is not two fates.
    """
    rule = MAKERS.get(maker)
    stated = None if bridge is None else Bridge(bridge)
    name = " ".join(str(bridge_name or "").split())
    if form is not None:
        shape = Form(form)
    elif rule is not None and rule.form is Form.PAIR and members > 2:
        shape = Form.PUZZLE
    else:
        shape = rule.form if rule is not None else Form.PUZZLE
    joined = stated or (rule.proves if rule is not None else Bridge.NONE)

    def refuse(reason: Reason) -> Decision:
        return Decision(Surface.GAME_ONLY, reason, maker, shape, joined, name)

    if rule is None:
        return refuse(Reason.UNKNOWN_MAKER)
    if members < 2:
        return refuse(Reason.TOO_FEW_MEMBERS)
    if rule.games_only or joined is Bridge.YARDSTICK:
        return refuse(Reason.YARDSTICK)
    if shape is Form.PUZZLE:
        return refuse(Reason.PUZZLE)
    if joined is Bridge.ARENA:
        return refuse(Reason.ARENA_ONLY)
    if joined not in TRUE_BRIDGES or (rule.proves not in TRUE_BRIDGES and not name):
        return refuse(Reason.NO_BRIDGE)
    if fates_differ is False and joined in (Bridge.SAME_SUBJECT, Bridge.SAME_PERSON):
        return refuse(Reason.ONE_FATE)
    return _admit(maker, shape, joined, name, members)


def decide_relations(
    relations: Iterable[str], members: int, *, maker: str = ""
) -> Decision:
    """The same answer for a round-up, from the relations its definition declares.

    A ``yardstick`` stays one whatever else is declared beside it.
    """
    declared = {str(relation).strip() for relation in relations}
    found = {RELATION_BRIDGES[name] for name in declared if name in RELATION_BRIDGES}
    joined = next(
        (
            candidate
            for candidate in (
                Bridge.YARDSTICK,
                Bridge.SAME_SUBJECT,
                Bridge.SAME_WORLD,
                Bridge.SAME_MOMENT,
            )
            if candidate in found
        ),
        Bridge.NONE,
    )
    rule = MAKERS.get(maker)
    if joined is Bridge.YARDSTICK or (rule is not None and rule.games_only):
        reason = Reason.YARDSTICK
    elif joined is Bridge.NONE:
        reason = Reason.NO_BRIDGE
    elif members < 2:
        reason = Reason.TOO_FEW_MEMBERS
    else:
        return _admit(maker, Form.COLLECTION, joined, "", members)
    return Decision(Surface.GAME_ONLY, reason, maker, Form.COLLECTION, joined)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _member_count(card: Mapping[str, Any], data: Mapping[str, Any]) -> int:
    for listed in (
        card.get("members"),
        data.get("member_ids"),
        data.get("items"),
        _mapping(data.get("roundup")).get("rows"),
    ):
        if (
            isinstance(listed, Sequence)
            and not isinstance(listed, (str, bytes))
            and listed
        ):
            return len(listed)
    count = data.get("item_count")
    return count if type(count) is int else 0


def _feed_maker(card: Mapping[str, Any], data: Mapping[str, Any]) -> str | None:
    """Which maker of ``FEED_MAKERS`` made this card. ``None`` when it does not say."""
    if card.get("type") == "collection":
        return "published_collection"
    kind = data.get("kind")
    if kind == "theme":
        if data.get("story_key") == "swings":
            return "swings"
        if data.get("deadline_family"):
            return "deadline_family"
        return "awards_theme" if data.get("group_id") else "story_theme"
    if kind == "roundup" or not kind:
        return None
    return str(kind)


def card_decision(card: Any) -> Decision | None:
    """The answer for a finished card, read from what the card itself says.

    ``None`` when there is nothing to judge: a card of one market or one event, or a
    round-up that does not repeat its relations. A test holds the list of makers, so
    such a card can only come from a maker that is already judged here.

    A card that names a maker or a kind this module does not know is refused.
    """
    if not isinstance(card, Mapping):
        return None
    data = _mapping(card.get("data"))
    if card.get("type") not in ("bundle", "collection", GAME_CARD_TYPE):
        return None
    members = _member_count(card, data)
    generator = card.get("source_generator") or data.get("source_generator")
    if generator or data.get("kind") == "combination":
        stated = _mapping(card.get("bridge"))
        try:
            decision = decide(
                str(generator or ""),
                members,
                bridge=stated.get("kind"),
                bridge_name=stated.get("name") or "",
                form=card.get("form"),
            )
        except ValueError:
            # A word this module does not know. One such card is refused. It must not
            # stop the check of the cards beside it.
            decision = Decision(
                Surface.GAME_ONLY,
                Reason.NO_BRIDGE,
                str(generator or ""),
                Form.PUZZLE,
                Bridge.NONE,
            )
    else:
        roundup = _mapping(data.get("roundup"))
        relations = roundup.get("relations") or data.get("relations")
        maker = _feed_maker(card, data)
        if isinstance(relations, (list, tuple)) and relations:
            decision = decide_relations(
                relations, members, maker=str(roundup.get("producer") or "")
            )
        elif maker is None:
            return None
        else:
            decision = decide(maker, members)
        if decision.reason is Reason.TOO_FEW_MEMBERS:
            return None
    stamped = Surface.GAME_ONLY.value in (card.get("surface"), data.get("surface"))
    if decision.on_discover and (stamped or card.get("type") == GAME_CARD_TYPE):
        # A stamp may tighten the answer. It can never loosen it.
        return Decision(
            Surface.GAME_ONLY,
            Reason.STAMPED,
            decision.maker,
            decision.form,
            decision.bridge,
            decision.bridge_name,
        )
    return decision


def discover_refusal(card: Any) -> Decision | None:
    """Why Discover may not show this finished card, or ``None`` when it may."""
    decision = card_decision(card)
    return None if decision is None or decision.on_discover else decision


# ── One claim at two marks ──────────────────────────────────────────────────

_MONTH_WORDS = frozenset(
    {
        "jan",
        "january",
        "feb",
        "february",
        "mar",
        "march",
        "apr",
        "april",
        "may",
        "jun",
        "june",
        "jul",
        "july",
        "aug",
        "august",
        "sep",
        "sept",
        "september",
        "oct",
        "october",
        "nov",
        "november",
        "dec",
        "december",
    }
)


#: Letters that only number a part of a year: "Q3", "H1", "FY27".
_PERIOD_LETTERS = frozenset({"q", "h", "fy"})


def _claim_and_marks(title: str) -> tuple[str, tuple[str, ...]]:
    """Split a title into its words and its dates or amounts.

    Letters in front of a number are a name, so they stay with the words. "Rocket9"
    and "Glider4" are two things. "Rocket9" and "Rocket10" are one thing at two marks.
    """
    words: list[str] = []
    marks: list[str] = []
    for raw in title.casefold().split():
        cleaned = raw.strip(".,?!:;()[]\"'$%")
        if not cleaned:
            continue
        digit = next((i for i, ch in enumerate(cleaned) if ch.isdigit()), None)
        if digit is None and cleaned not in _MONTH_WORDS:
            words.append(cleaned)
            continue
        name = "".join(ch for ch in cleaned[: digit or 0] if ch.isalpha())
        if name and name not in _PERIOD_LETTERS:
            words.append(name)
        marks.append(cleaned)
    return " ".join(words), tuple(marks)


def one_claim_at_two_marks(title_a: str, title_b: str) -> bool:
    """True when two titles say the same thing and differ only in a date or an amount."""
    claim_a, marks_a = _claim_and_marks(title_a)
    claim_b, marks_b = _claim_and_marks(title_b)
    return bool(
        claim_a and claim_a == claim_b and marks_a and marks_b and marks_a != marks_b
    )
