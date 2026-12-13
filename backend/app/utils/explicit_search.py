"""Literal requests for a game's title market, upcoming team set, or number search."""

import re
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ExplicitSearch:
    subject: str
    next_games: int | None = None


@dataclass(frozen=True)
class NumberSearchIntent:
    kind: Literal["close_races", "around_chance", "big_leads", "long_shots"]
    target_pct: int | None = None
    category: str | None = None


_COUNTS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_COUNTS.update({str(value): value for value in range(1, 6)})

_WHOLE_PERCENT_RE = re.compile(r"([0-9]{1,3})%")

NUMBER_SEARCH_CATEGORY_ALIASES: dict[str, str] = {
    "sport": "sports",
    "sports": "sports",
    "politic": "politics",
    "politics": "politics",
    "econ": "economics",
    "economic": "economics",
    "economics": "economics",
    "tech": "tech",
    "technology": "tech",
    "weather": "weather",
    "entertainment": "entertainment",
    "culture": "culture",
    "geopolitics": "geopolitics",
    "crypto": "crypto",
    "business": "business",
    "other": "other",
}


def number_search_intent(query: str) -> NumberSearchIntent | None:
    """Recognize the four chance-based Search intents apart from team/title searches."""
    words = query.split()
    if not words:
        return None
    lowered = [word.casefold() for word in words]
    if lowered[-1].endswith("?") and not lowered[-1].endswith("??"):
        lowered[-1] = lowered[-1][:-1]
        if not lowered[-1]:
            lowered.pop()
    if not lowered:
        return None

    category: str | None = None
    if "in" in lowered:
        in_idx = lowered.index("in")
        cat_tokens = lowered[in_idx + 1 :]
        if not cat_tokens:
            return None
        raw_category = " ".join(cat_tokens)
        category = NUMBER_SEARCH_CATEGORY_ALIASES.get(raw_category)
        if category is None:
            return None
        phrase_tokens = lowered[:in_idx]
    else:
        phrase_tokens = lowered

    if phrase_tokens == ["close", "races"]:
        return NumberSearchIntent(kind="close_races", category=category)
    if phrase_tokens == ["big", "leads"]:
        return NumberSearchIntent(kind="big_leads", category=category)
    if phrase_tokens == ["long", "shots"]:
        return NumberSearchIntent(kind="long_shots", category=category)
    if len(phrase_tokens) == 2 and phrase_tokens[0] in ("around", "near"):
        match = _WHOLE_PERCENT_RE.fullmatch(phrase_tokens[1])
        if match is None:
            return None
        target = int(match.group(1))
        if not (0 <= target <= 100):
            return None
        return NumberSearchIntent(
            kind="around_chance", target_pct=target, category=category
        )
    return None


def explicit_search(query: str) -> ExplicitSearch | None:
    words = query.split()
    lowered = [word.casefold() for word in words]
    # A fixed suffix keeps this linear even for a long, untrusted query.
    if (len(words) >= 4 and lowered[-3] == "next"
            and lowered[-2] in _COUNTS and lowered[-1] in {"game", "games"}):
        return ExplicitSearch(" ".join(words[:-3]), _COUNTS[lowered[-2]])
    if lowered and lowered[-1].endswith("?"):
        lowered[-1] = lowered[-1][:-1]
    if lowered in (["who", "will", "win", "the", "super", "bowl"],
                   ["who", "will", "win", "super", "bowl"]):
        return ExplicitSearch("super bowl")
    return None
