"""Is an outcome's label a name, or an answer to "how many", "when" or "yes or no"?

The container builder and the futures page both ask. The rules sit in a module that
imports nothing of ours, so that neither has to load the other to use them.
"""

from __future__ import annotations

import re

_NUMERIC_RANGE_OUTCOME_RE = re.compile(r"\d+(?:\s*(?:[-–]|to)\s*\d+)?%?")
_NON_ENTITY_EXACT_LABELS: frozenset[str] = frozenset(
    {
        "yes",
        "no",
        "rock",
        "pop",
        "country",
        "rap",
        "hip-hop",
        "hip hop",
        "r&b",
        "jazz",
        "metal",
        "electronic",
        "indie",
        "folk",
        "latin",
        "classical",
        "alternative",
    }
)
_NON_ENTITY_PREFIXES: tuple[str, ...] = (
    "before ",
    "after ",
    "by ",
    "in ",
    "rank ",
    "top ",
    "<",
    ">",
)

_MONTH_TOKEN_PATTERN = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
PREP_DATE_OUTCOME_RE = re.compile(r"^(before|by|after)\s+(.+)$", re.IGNORECASE)
BARE_MONTH_DAY_RE = re.compile(
    rf"^{_MONTH_TOKEN_PATTERN}\s+\d{{1,2}}(?:,\s*\d{{4}})?$",
    re.IGNORECASE,
)
BARE_MONTH_YEAR_OR_YEAR_RE = re.compile(
    rf"^(?:{_MONTH_TOKEN_PATTERN}\s+20\d{{2}}|20\d{{2}})$",
    re.IGNORECASE,
)
_COUNT_ANSWER_RE = re.compile(
    r"^(?:\d+\+?|none|zero|\d+\s*(?:\+|or more|or fewer))$",
    re.IGNORECASE,
)
_RANGE_ANSWER_RE = re.compile(
    r"^(?:[<>]=?\s*[$€£]?\d"
    r"|[$€£]?\d[\d,.]*\s*[TBMK%°FC]?\s*(?:-|–|—|\bto\b)\s*[$€£]?\d"
    r"|(?:under|over|below|above|between|at least|at most|fewer than|more than)\s+[$€£]?\d"
    r"|Rank\s+\d+(?:\s+to\s+\d+|\s+or\s+(?:lower|higher|worse|better)))",
    re.IGNORECASE,
)


def is_non_entity_outcome_label(label: str) -> bool:
    """True when a label is structural (Yes/No, date, rank, genre) and not a named entity."""
    cleaned = str(label or "").strip().lower()
    if not cleaned or cleaned in _NON_ENTITY_EXACT_LABELS:
        return True
    if cleaned.startswith(_NON_ENTITY_PREFIXES):
        return True
    return bool(_NUMERIC_RANGE_OUTCOME_RE.fullmatch(cleaned))


def is_count_range_or_date_answer(ans: str) -> bool:
    """True when ``ans`` is a numeric count, numeric/rank range, or date-ladder outcome."""
    cleaned = ans.strip().rstrip("?").strip()
    if not cleaned:
        return False
    return bool(
        _COUNT_ANSWER_RE.match(cleaned)
        or _RANGE_ANSWER_RE.match(cleaned)
        or PREP_DATE_OUTCOME_RE.match(cleaned)
        or BARE_MONTH_DAY_RE.match(cleaned)
        or BARE_MONTH_YEAR_OR_YEAR_RE.match(cleaned)
    )
