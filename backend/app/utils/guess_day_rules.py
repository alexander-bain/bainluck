"""The writers' countable rules, counted over a whole Daily day (#15070).

``writer_brief.md`` says them in words. The nightly writer's door counts most of them
card by card while it writes; a day written by hand in ``daily_schedule.json`` met
nobody who counted. ``day_rule_faults`` reads one day in that shape, whoever wrote it.

A fault names its rule and the card slots, never a card's words, league or show ("one
kind" is awards shows). Pure: no database, no network, no model.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from app.utils.guess_daily import leader_prompt_is_valid
from app.utils.guess_daily_writer import (
    _card_subject_keys,
    _context_lines,
    _context_names_partial_options,
    _referenced_market_ids,
)
from app.utils.guess_rodeo_rules import has_context_lean_language
from app.utils.nfl_team_matching import NFL_TEAM_NAMES
from app.utils.statpal_league_rosters import LEAGUE_TEAM_NAMES

STEPS = ("easy", "medium", "hard")
MAX_FROM_ONE_LEAGUE_OR_SHOW = 2
MAX_FROM_ONE_TEMPLATE_FAMILY = 1
MAX_AWARDS_SHOW_CARDS = 3

_LEAGUE_WORDS: dict[str, str] = {
    "nfl": r"nfl|super bowl|afc|nfc|pro football",
    "nba": r"nba|pro basketball",
    "nhl": r"nhl|stanley cup|pro hockey",
    "mlb": r"mlb|world series|pro baseball",
    "college_football": r"college football|heisman",
    "premier_league": r"premier league",
    "champions_league": r"champions league",
}
_SHOW_WORDS: dict[str, str] = {
    "oscars": r"oscars?|academy awards?",
    "grammys": r"grammys?",
    "golden_globes": r"golden globes?",
    "emmys": r"emmys?",
    "game_awards": r"the game awards",
    "baftas": r"baftas?",
}
_NAMED = {
    key: re.compile(rf"\b(?:{words})\b", re.IGNORECASE)
    for key, words in {**_LEAGUE_WORDS, **_SHOW_WORDS}.items()
}


def _team_words() -> dict[str, str]:
    """``bears`` → ``nfl`` for the last word of each team name that one league owns."""
    rosters = {
        "nfl": NFL_TEAM_NAMES,
        "nba": LEAGUE_TEAM_NAMES["basketball_nba"],
        "nhl": LEAGUE_TEAM_NAMES["icehockey_nhl"],
        "mlb": LEAGUE_TEAM_NAMES["baseball_mlb"],
    }
    owners: dict[str, set[str]] = defaultdict(set)
    for league, names in rosters.items():
        for name in names:
            owners[name.split()[-1].lower()].add(league)
    return {
        word: next(iter(leagues))
        for word, leagues in owners.items()
        if len(leagues) == 1
    }


_TEAM_WORDS = _team_words()


def _card_text(card: Mapping[str, Any]) -> str:
    parts = [card.get(key) for key in ("prompt", "short", "context", "sub")]
    for option in card.get("options") or ():
        if isinstance(option, Mapping):
            parts += [option.get("label"), option.get("outcome_name")]
    return " ".join(str(part) for part in parts if part)


# Keep the measure and action, replacing the variable subject, rung and deadline.
# Merely sharing an opener, a topic or a set of choices is not enough.
_COUNT_PROP = re.compile(
    r"\bhow (?:many|much) (?P<measure>\w+(?: \w+){0,5}?) "
    r"(?:will|can|could|do|does|did|would) (?:\w+ ){1,10}?"
    r"(?P<action>\w+(?: (?:at|in|on|for|against|from|with) .+)?)$"
)
_RUNG_PROP = re.compile(
    r"\b(?:will|can|could|did|would) (?:\w+ ){1,10}?(?P<action>\w+) "
    r"(?:(?:at least|at most|more than|fewer than|over|under) \d+ "
    r"|\d+ or (?:more|fewer|less) |\d+ (?=\w+s\b))"
    r"(?P<measure>[^\W\d_]+(?: \w+){0,5})$"
)
_DEADLINE = re.compile(r" (?:by|before|through|until|during|this|next|in \d{4})\b")


def _prop_stem(text: Any) -> str | None:
    if not isinstance(text, str):
        return None
    # An unqualified number can be part of an entity's name or edition.
    text = re.sub(r"(?<=\d)\+", " or more ", text.casefold())
    words = " ".join(re.findall(r"\w+", text))
    stem = _DEADLINE.split(words, maxsplit=1)[0]
    match = _COUNT_PROP.search(stem) or _RUNG_PROP.search(stem)
    if not match:
        return None
    return f"{match['action']}:{match['measure']}"


def template_family_key(
    card: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> str | None:
    """Return an internal prop identity. Never put its text in a fault."""
    for field in ("prompt", "short", "name"):
        if key := _prop_stem(card.get(field)):
            return key
    if market_details:
        ids = set(_referenced_market_ids(card))
        if len(ids) == 1:
            detail = market_details.get(next(iter(ids)))
            if isinstance(detail, Mapping):
                return _prop_stem(detail.get("name"))
    return None


def required_template_families(
    later_steps: Sequence[Sequence[str | None]], used: set[str]
) -> set[str]:
    """Save a later step's last distinct options when the current step has a choice."""
    required: set[str] = set()
    for keys in later_steps:
        available = {key for key in keys if key and key not in used}
        if len(available) + keys.count(None) <= 5:
            required.update(available)
    return required


def _leagues_and_shows(card: Mapping[str, Any]) -> set[str]:
    text = _card_text(card)
    found = {key for key, words in _NAMED.items() if words.search(text)}
    if card.get("topic") == "Sports":
        # A team's name as a name: "Bears", not "bears".
        for word in re.findall(r"\b[A-Z0-9][A-Za-z0-9]+\b", text):
            if word.lower() in _TEAM_WORDS:
                found.add(_TEAM_WORDS[word.lower()])
    return found


def day_rule_faults(
    day_entry: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> list[str]:
    """Every countable rule the day's fifteen scheduled cards break, as ``rule:slots``."""
    scheduled = day_entry.get("step_cards") or {}
    cards = [
        card
        for step in STEPS
        for card in scheduled.get(step) or ()
        if isinstance(card, Mapping)
    ]
    faults: list[str] = []
    slots_by_group: dict[str, list[str]] = defaultdict(list)
    slots_by_family: dict[str, list[str]] = defaultdict(list)
    slot_by_market: dict[int, str] = {}
    slot_by_subject: dict[str, str] = {}

    for card in cards:
        slot = str(card.get("id") or "?")
        if family := template_family_key(card, market_details):
            slots_by_family[family].append(slot)
        for group in _leagues_and_shows(card):
            slots_by_group[group].append(slot)
        if card.get("kind") == "leader" and not leader_prompt_is_valid(
            str(card.get("prompt") or "")
        ):
            faults.append(f"leader_question_in_the_wrong_form:{slot}")
        for line in _context_lines(card):
            if has_context_lean_language(line):
                faults.append(f"line_tells_what_people_expect:{slot}")
            if _context_names_partial_options(card, line, market_details):
                faults.append(f"line_names_some_choices_only:{slot}")
        twins = {
            slot_by_market[mid]
            for mid in _referenced_market_ids(card)
            if mid in slot_by_market
        } | {
            slot_by_subject[key]
            for key in _card_subject_keys(card, market_details)
            if key in slot_by_subject
        }
        faults += [
            f"same_subject_twice:{twin},{slot}" for twin in sorted(twins - {slot})
        ]
        for mid in _referenced_market_ids(card):
            slot_by_market.setdefault(mid, slot)
        for key in _card_subject_keys(card, market_details):
            slot_by_subject.setdefault(key, slot)

    # The evening check files these in public. Never emit keys or card text.
    for slots in slots_by_family.values():
        if len(slots) > MAX_FROM_ONE_TEMPLATE_FAMILY:
            faults.append(f"repeated_template_family:{','.join(slots)}")
    for _group, slots in sorted(slots_by_group.items()):
        if len(slots) > MAX_FROM_ONE_LEAGUE_OR_SHOW:
            faults.append(f"more_than_two_from_one_league_or_show:{','.join(slots)}")
    awards = [
        str(card.get("id") or "?")
        for card in cards
        if _leagues_and_shows(card) & _SHOW_WORDS.keys()
    ]
    if len(awards) > MAX_AWARDS_SHOW_CARDS:
        faults.append(f"more_than_three_of_one_kind:{','.join(awards)}")
    return faults
