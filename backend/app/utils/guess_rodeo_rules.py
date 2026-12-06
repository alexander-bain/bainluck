"""Pure selection, band, topic, and copy rules for Stage 2 Rodeo cards (#14919, 671: A).

Pure module: no database, network, or model imports. Mirrors Call 174 and
``frontend/lib/copyBans.ts`` so every card entering or served from
``guess_rodeo_cards`` obeys one set of rules.
"""

from __future__ import annotations

import math
import re
from typing import Any, Mapping, Optional

RODEO_MIN_PERCENT = 5
RODEO_MAX_PERCENT = 95
RODEO_STATEMENT_MAX_CHARS = 90
RODEO_MIN_LIVE_CARDS = 60
RODEO_MIN_PER_TOPIC = 10

RODEO_TOPICS: tuple[str, ...] = (
    "Sports",
    "Screen and music",
    "Space and tech",
    "World and money",
)

_DISALLOWED_AUDIENCE_SCOPES = frozenset({"niche", "local", "specialist"})

_TOPIC_MAP: dict[str, str] = {
    "sports": "Sports",
    "entertainment": "Screen and music",
    "culture": "Screen and music",
    "screen_and_music": "Screen and music",
    "music": "Screen and music",
    "film": "Screen and music",
    "tv": "Screen and music",
    "movies": "Screen and music",
    "tech": "Space and tech",
    "technology": "Space and tech",
    "science": "Space and tech",
    "space": "Space and tech",
    "space_and_tech": "Space and tech",
    "ai": "Space and tech",
    "politics": "World and money",
    "geopolitics": "World and money",
    "economics": "World and money",
    "economy": "World and money",
    "business": "World and money",
    "finance": "World and money",
    "markets": "World and money",
    "world": "World and money",
    "weather": "World and money",
    "world_and_money": "World and money",
}

_PERCENT_OR_DECIMAL_RE = re.compile(r"(%|per\s*cent|\bpercent(?:age)?\b|\d+\.\d+)", re.I)
_SENTENCE_SPLIT_RE = re.compile(
    r"(?<!\bU\.S)(?<!\bU\.K)(?<!\bD\.C)(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bSt)"
    r"[.!]\s+[A-Za-z0-9\"'(]"
)

_VENUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("venue-kalshi", re.compile(r"\bKalshi\b", re.I)),
    ("venue-polymarket", re.compile(r"\bPolymarket\b", re.I)),
    ("venue-metaculus", re.compile(r"\bMetaculus\b", re.I)),
    ("venue-predictit", re.compile(r"\bPredictIt\b", re.I)),
    ("venue-manifold", re.compile(r"\bManifold\b", re.I)),
    ("venue-draftkings", re.compile(r"\bDraftKings\b", re.I)),
    ("venue-fanduel", re.compile(r"\bFanDuel\b", re.I)),
    ("venue-betmgm", re.compile(r"\bBetMGM\b", re.I)),
    ("venue-caesars", re.compile(r"\bCaesars\b", re.I)),
    ("venue-pinnacle", re.compile(r"\bPinnacle\b", re.I)),
    ("venue-bet365", re.compile(r"\bBet365\b", re.I)),
    ("venue-odds-api", re.compile(r"\b(?:The\s+)?Odds\s*API\b", re.I)),
    ("venue-datagolf", re.compile(r"\bDataGolf\b", re.I)),
    ("venue-bovada", re.compile(r"\bBovada\b", re.I)),
    ("venue-betrivers", re.compile(r"\bBetRivers\b", re.I)),
    ("venue-espnbet", re.compile(r"\bESPN\s*BET\b", re.I)),
)

# Mirrors the prose/trading/jargon/price-format bans in frontend/lib/copyBans.ts.
_COPY_BAN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("copy-gone-dark", re.compile(r"\b(gone|goes|went)\s+dark\b", re.I)),
    ("copy-rotated-out", re.compile(r"\brotated\s+out\b", re.I)),
    ("copy-rotation", re.compile(r"\brotation\b", re.I)),
    ("copy-curation", re.compile(r"\bcurat(?:ed|ion)\b", re.I)),
    ("copy-registered", re.compile(r"\bregistered\b", re.I)),
    ("copy-the-register", re.compile(r"\bthe\s+register\b", re.I)),
    ("copy-census", re.compile(r"\bcensus(?:ed)?\b", re.I)),
    ("copy-blend", re.compile(r"\bblend(?:ed|s)?\b", re.I)),
    ("copy-stale", re.compile(r"\bstale\b", re.I)),
    ("copy-price-family", re.compile(r"\b(?:un)?pric(?:e|es|ed|ing)\b", re.I)),
    ("copy-sportsbook", re.compile(r"\bsportsbooks?\b", re.I)),
    (
        "copy-books",
        re.compile(
            r"(?<!\baddress\s)(?<!\bphone\s)(?<!\bnote\s)(?<!\brecord\s)"
            r"(?<!\bmatch\s)(?<!\brule\s)(?<!\btext\s)(?<!\bcomic\s)(?<!\bcook\s)"
            r"\bbooks?\b",
            re.I,
        ),
    ),
    ("copy-bookmaker", re.compile(r"\bbookmakers?\b", re.I)),
    ("copy-check-back", re.compile(r"\bcheck\s+back\b", re.I)),
    ("copy-coming-soon", re.compile(r"\bcoming\s+soon\b", re.I)),
    ("copy-are-coming", re.compile(r"\b(?:are|is)\s+coming\b", re.I)),
    ("copy-stay-tuned", re.compile(r"\bstay\s+tuned\b", re.I)),
    ("copy-watch-this-space", re.compile(r"\bwatch\s+this\s+space\b", re.I)),
    ("copy-appear-here", re.compile(r"\bappear\s+here\b", re.I)),
    ("copy-show-up-here", re.compile(r"\bshow\s+up\s+here\b", re.I)),
    ("copy-live-here-later", re.compile(r"\bwill\s+(?:be|live|go|sit)\s+here\b", re.I)),
    ("copy-comes-later", re.compile(r"\bcomes?\s+later\b", re.I)),
    (
        "copy-as-soon-as",
        re.compile(r"\bas\s+soon\s+as\s+(?:anyone|someone|they|we|it|a|the|there)\b", re.I),
    ),
    (
        "copy-once-the",
        re.compile(r"\bonce\s+the\s+.{1,40}\s+(?:starts|opens|begins)\b", re.I),
    ),
    (
        "copy-will-populate",
        re.compile(
            r"\bwill\s+(?:appear|show|list|open|arrive|populate|update|fill|carry)\b",
            re.I,
        ),
    ),
    (
        "copy-betting-spread",
        re.compile(
            r"\b(?:point|pregame|pre-game|projected|game|the|full[- ]game|closing|opening|against\s+the)\s+spreads?\b",
            re.I,
        ),
    ),
    ("copy-handicap-notation", re.compile(r"\b[A-Z]{2,4}\s[+\u2212-]\d+(?:\.\d+)?\b")),
    ("copy-over-under", re.compile(r"\bover\s*[/-]\s*under\b|\bo/u\b", re.I)),
    ("copy-moneyline", re.compile(r"\bmoney\s?line\b", re.I)),
)


def is_dealable(percent: Any) -> bool:
    """True iff ``percent`` is a whole percentage inside ``5..95`` inclusive."""
    if isinstance(percent, bool) or percent is None:
        return False
    if isinstance(percent, int):
        whole = percent
    elif isinstance(percent, float):
        if not math.isfinite(percent) or not percent.is_integer():
            return False
        whole = int(percent)
    else:
        return False
    return RODEO_MIN_PERCENT <= whole <= RODEO_MAX_PERCENT


def rodeo_topic(profile: Any) -> Optional[str]:
    """Map a market's Discover profile to one Rodeo topic, or ``None`` if ineligible."""
    if not isinstance(profile, Mapping):
        return None

    junk_flags = profile.get("junk_flags")
    if isinstance(junk_flags, (list, tuple, set)):
        if any(str(flag or "").strip() for flag in junk_flags):
            return None
    elif junk_flags:
        return None

    scope = str(profile.get("audience_scope") or "").strip().lower()
    if scope in _DISALLOWED_AUDIENCE_SCOPES:
        return None

    geography = str(profile.get("geography") or "").strip().lower()
    if geography == "local":
        return None

    if "breadth" in profile and profile.get("breadth") is not None and not scope:
        try:
            breadth_val = int(round(float(profile["breadth"])))
        except (TypeError, ValueError):
            breadth_val = 0
        if breadth_val <= 2:
            return None

    raw_topic = str(profile.get("topic") or "").strip().lower().replace(" ", "_")
    mapped = _TOPIC_MAP.get(raw_topic)
    if mapped is not None:
        return mapped

    subtopic = str(profile.get("subtopic") or "").strip().lower().replace(" ", "_")
    if subtopic in {"space", "nasa", "ai", "technology", "tech", "science"} and raw_topic != "crypto":
        return "Space and tech"
    return None


def statement_faults(prompt: Any, sub: Any = "") -> list[str]:
    """Return a list of faults for a Rodeo statement, or ``[]`` when publication-safe."""
    faults: list[str] = []
    if not isinstance(prompt, str) or not prompt.strip():
        return ["empty_prompt"]
    prompt_clean = re.sub(r"\s+", " ", prompt.strip())
    sub_clean = re.sub(r"\s+", " ", sub.strip()) if isinstance(sub, str) else ""

    if len(prompt_clean) > RODEO_STATEMENT_MAX_CHARS:
        faults.append("prompt_too_long")

    combined = f"{prompt_clean} {sub_clean}".strip() if sub_clean else prompt_clean
    if "?" in combined:
        faults.append("question_mark")

    if "\n" in prompt.strip() or _SENTENCE_SPLIT_RE.search(prompt_clean):
        faults.append("multiple_sentences")
    elif sub_clean and _SENTENCE_SPLIT_RE.search(sub_clean):
        faults.append("multiple_sentences")

    if _PERCENT_OR_DECIMAL_RE.search(combined):
        faults.append("percent_or_decimal")

    for rule_id, pattern in _VENUE_PATTERNS:
        if pattern.search(combined):
            faults.append(rule_id)

    for rule_id, pattern in _COPY_BAN_PATTERNS:
        if pattern.search(combined):
            faults.append(rule_id)

    return faults


def build_rodeo_statement(
    market_name: str, outcome_name: str
) -> tuple[str, str]:
    """Derive a candidate ``(prompt, sub)`` statement pair from market and outcome names."""
    market_clean = re.sub(r"\s+", " ", (market_name or "").strip()).rstrip("?")
    outcome_clean = re.sub(r"\s+", " ", (outcome_name or "").strip()).rstrip("?")

    if outcome_clean.lower() in {"yes", "no"}:
        if outcome_clean.lower() == "yes":
            # Turn a leading auxiliary question like "Will X happen" into a plain statement.
            prompt = re.sub(r"^(?:Will|Is|Are|Does|Do|Can)\s+", "", market_clean, flags=re.I)
            if prompt and prompt[0].islower():
                prompt = prompt[0].upper() + prompt[1:]
        else:
            prompt = f"Not: {market_clean}"
        return prompt, ""

    if not market_clean:
        return outcome_clean, ""
    if not outcome_clean or outcome_clean.lower() == market_clean.lower():
        return market_clean, ""

    lower_market = market_clean.lower()
    if any(
        token in lower_market
        for token in ("champion", "championship", "winner", "win ", "mvp", "award", "nominee")
    ):
        prompt = f"{outcome_clean}: {market_clean}"
    else:
        prompt = f"{outcome_clean} — {market_clean}"

    if len(prompt) <= RODEO_STATEMENT_MAX_CHARS:
        return prompt, ""
    return outcome_clean, market_clean
