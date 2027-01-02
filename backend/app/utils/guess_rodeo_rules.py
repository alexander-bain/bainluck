"""Pure selection, band, topic, and copy rules for Stage 2 Rodeo cards (#14919, 671: A).

Pure module: no database, network, or model imports. Mirrors Call 174 and
``frontend/lib/copyBans.ts`` so every card entering or served from
``guess_rodeo_cards`` obeys one set of rules.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
import math
import re
from typing import Any, Mapping, Optional, Sequence, TypeVar

_T = TypeVar("_T")

SPREAD_DEAL_BLOCK = 10
SPREAD_DEAL_TOPIC_CAP = 3
SPREAD_DEAL_NEAR = 5

RODEO_MIN_PERCENT = 5
RODEO_MAX_PERCENT = 95
RODEO_STATEMENT_MAX_CHARS = 90
RODEO_SUB_MAX_CHARS = 200
RODEO_SUB_MAX_SENTENCES = 2
RODEO_MIN_LIVE_CARDS = 60
RODEO_MIN_PER_TOPIC = 10
RODEO_MAX_PER_TOPIC = 50
# Call 226 / 687: A: hold at most 6 new proposer cards per run until machine cards are
# cleared to be dealt, because Rodeo shares the card writers' daily stop (resetting
# at 4:00 PM PT) with the Daily nightly writer.
RODEO_MAX_NEW_CARDS_PER_RUN = 6
RODEO_MARKET_SCAN_LIMIT = 1500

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

_PERCENT_RE = re.compile(r"(%|per\s*cent|\bpercent(?:age)?\b)", re.I)
_DECIMAL_RE = re.compile(r"\b\d+\.\d+\b")
_VERSION_BEARING_NOUNS = (
    "Opus|Sonnet|Haiku|Claude|GPT|Gemini|Llama|Grok|Qwen|Mistral|DeepSeek|"
    "Sora|Veo|iOS|iPadOS|macOS|watchOS|visionOS|Android|Windows|Linux|Python|"
    "Swift|Starship|Falcon|FSD"
)
_VERSION_WORD_DECIMAL_RE = re.compile(
    r"\b(?:v|version\s+|numbered\s+|release\s+)\d+\.\d+\b"
    r"(?!\s*(?:%|per\s*cent|percent(?:age)?|goals|points|runs|million|billion|trillion)\b)",
    re.I,
)
_MODEL_VERSION_DECIMAL_RE = re.compile(
    rf"\b(?:{_VERSION_BEARING_NOUNS})[\s-]+\d+\.\d+\b"
    r"(?!\s*(?:%|per\s*cent|percent(?:age)?|goals|points|runs|million|billion|trillion)\b)",
    re.I,
)
_DASH_JOINER_RE = re.compile(r"[—–]")
_LEADING_NOT_COLON_RE = re.compile(r"^\s*not\s*:", re.I)
# Intentionally conservative: also drops real titles carrying a colon (e.g. "Avatar: Fire and Ash wins...")
# so no `Name: label` card can reach players (#14931).
_COLON_LABEL_RE = re.compile(r"^[^:]{1,60}:\s+\S")
_INTERROGATIVE_START_RE = re.compile(
    r"^\s*(?:will|would|could|should|can|do|does|did|is|are|was|were|has|have|had|"
    r"who|what|when|where|why|how|which)\b",
    re.I,
)
_SENTENCE_SPLIT_RE = re.compile(
    r"(?<!\bU\.S)(?<!\bU\.K)(?<!\bD\.C)(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bSt)"
    r"[.!]\s+[A-Za-z0-9\"'(]"
)

_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_RELATIVE_TIME_RE = re.compile(
    r"\b(?:this\s+(?:season|week|month|year)|next\s+(?:game|match|week|month|year|round)|tonight|today|tomorrow)\b",
    re.I,
)
_NOMINEE_MARKET_RE = re.compile(r"\bnominees?\b|\bnominated\b", re.I)
_ORDER_WORD_RE = re.compile(r"\b(first|again|another|only)\b", re.I)
_PAREN_NARROWING_INT_OR_V_RE = re.compile(
    r"\(\s*(?:(v\d+(?:\.\d+)?)|(\d+)\+)\s*\)", re.I
)
_SQUARE_BRACKET_INT_OR_V_RE = re.compile(
    r"\[\s*(?:(v\d+(?:\.\d+)?)|(\d+))\+?\s*\]", re.I
)
_MARKET_VERSION_WORD_RE = re.compile(
    r"\b(?:(v\d+(?:\.\d+)?)|(?:version|numbered|release)\s+(\d+(?:\.\d+)?))\b", re.I
)
_MARKET_MODEL_VERSION_RE = re.compile(
    rf"\b(?:{_VERSION_BEARING_NOUNS})(?:[\s-]+|\s*[\(\[]\s*)(\d+\.\d+)\b", re.I
)
_WINNER_MARKET_RE = re.compile(r"\bwins?\b|\bwinner\b", re.I)
_STAGE_PLAYOFFS_RE = re.compile(r"\bplayoffs?\b", re.I)
_STAGE_FINAL_RE = re.compile(r"\bfinals?\b", re.I)
_STAGE_CHAMPIONSHIP_RE = re.compile(r"\bchampionship\b", re.I)
_CHAMPION_IN_MARKET_RE = re.compile(r"\bchampion(?:ship)?\b", re.I)
_NAMED_TOURNAMENT_CHAMPIONSHIP_RE = re.compile(
    r"\b(?:open|pga)\s+championship\b",
    re.I,
)
_REASON_CONSEQUENCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r",\s*(?:leading\s+to|resulting\s+in|causing|triggering|sparking)\b", re.I),
    re.compile(r"\bbecause\s+of\b", re.I),
    re.compile(r"\bdue\s+to\b", re.I),
    re.compile(r"\bfor\s+(?:their|his|her|its)\s+[a-z]+\b", re.I),
)
_MONTH_TO_ALIASES: dict[str, tuple[str, ...]] = {
    "january": ("january", "jan"),
    "february": ("february", "feb"),
    "march": ("march", "mar"),
    "april": ("april", "apr"),
    "may": ("may",),
    "june": ("june", "jun"),
    "july": ("july", "jul"),
    "august": ("august", "aug"),
    "september": ("september", "sep", "sept"),
    "october": ("october", "oct"),
    "november": ("november", "nov"),
    "december": ("december", "dec"),
}
_MONTH_LOOKUP: dict[str, tuple[str, ...]] = {
    alias: aliases for aliases in _MONTH_TO_ALIASES.values() for alias in aliases
}
_CALENDAR_DATE_RE = re.compile(
    r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\.?\s+(\d{1,2})(?:\s*,?\s*(20\d{2}))?\b",
    re.I,
)
_AT_LEAST_RUNG_RE = re.compile(r"(?:\bat\s+least\b|\b\d+\+\b)", re.I)
_AT_LEAST_IN_PROMPT_RE = re.compile(r"(?:\bat\s+least\b|\bor\s+more\b)", re.I)
_BEFORE_RUNG_RE = re.compile(r"\bbefore\b", re.I)
_BY_RUNG_RE = re.compile(r"\b(?:by|through|until)\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|20\d{2})", re.I)
_BY_OR_BEFORE_PROMPT_RE = re.compile(r"\b(?:by|before|through|until)\b", re.I)
_ON_EXACT_DATE_RE = re.compile(
    r"\bon\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+\d{1,2}\b",
    re.I,
)

_UNDER_LINE_CONTEXT_RE = re.compile(
    r"\b(?:under|below|fewer\s+than|less\s+than|at\s+most)\b", re.I
)
_SUFFIX_COUNT_UNIT_RE = re.compile(
    r"^\s+(?:goals?|points?|pts|runs?|games?|wins?|sets?|rounds?|maps?|touchdowns?|tds?|"
    r"assists?|rebounds?|hits?|strikeouts?|ks?|corners?|cards?|sacks?|interceptions?|"
    r"saves?|fouls?|shots?|tackles?|home\s+runs?|threes?|receptions?)\b",
    re.I,
)
_SPREAD_MARKER_RE = re.compile(r"\b(?:spread|wins?\s+by|loses?\s+by)\b", re.I)
_COUNT_UNIT_PREFIX_RE = re.compile(
    r"\b(?:goals?|points?|pts|runs?|games?|wins?|sets?|rounds?|maps?|touchdowns?|tds?|"
    r"assists?|rebounds?|hits?|strikeouts?|ks?|corners?|cards?|sacks?|interceptions?|"
    r"saves?|fouls?|shots?|tackles?|home\s+runs?|threes?|receptions?)\b",
    re.I,
)
_MEASURE_NEAR_DECIMAL_RE = re.compile(
    r"(?:%|percent|°|degrees?|dollars?|cents?|million|billion|trillion|"
    r"\brate\b|\bprice\b|\bmagnitude\b|\btemperature\b|\banomaly\b|\bearthquakes?\b)",
    re.I,
)
_WHOLE_NUMBER_WORDS: dict[int, str] = {
    0: "zero",
    1: "one",
    2: "two",
    3: "three",
    4: "four",
    5: "five",
    6: "six",
    7: "seven",
    8: "eight",
    9: "nine",
    10: "ten",
    11: "eleven",
    12: "twelve",
    13: "thirteen",
    14: "fourteen",
    15: "fifteen",
    16: "sixteen",
    17: "seventeen",
    18: "eighteen",
    19: "nineteen",
    20: "twenty",
}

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
# The writer and Rodeo share betting vocabulary. Rodeo's other copy rules
# (including its narrow exceptions for ordinary books) stay specific to Rodeo.
_DASH_VARIANTS = "‐‑‒–—−"
_HYPHEN = f"[-{_DASH_VARIANTS}]"
_NORMALIZE_DASHES = str.maketrans(dict.fromkeys(_DASH_VARIANTS, "-"))

_BETTING_COPY_PATTERNS = (
    (
        "copy-price-family",
        re.compile(
            rf"\b(?:(?:un|mis|over|under|re){_HYPHEN}?)?pric(?:e[sd]?|ing)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "copy-sportsbook",
        re.compile(rf"\bsports(?:\s+|{_HYPHEN})?books?\b", re.IGNORECASE),
    ),
    ("copy-bookmaker", re.compile(r"\b(?:bookmakers?|bookies?)\b", re.IGNORECASE)),
    (
        "copy-moneyline",
        re.compile(rf"\bmoney(?:\s+|{_HYPHEN})?lines?\b", re.IGNORECASE),
    ),
    (
        "copy-over-under",
        re.compile(rf"\bover\s*(?:/|{_HYPHEN})\s*under\b|\bo/u\b", re.IGNORECASE),
    ),
    ("copy-parlay", re.compile(r"\bparlays?\b", re.IGNORECASE)),
    (
        "copy-market",
        re.compile(r"\b(?:betting|prediction|futures)\s+markets?\b", re.IGNORECASE),
    ),
    (
        "copy-odds",
        re.compile(
            r"\b(?:american\s+odds|implied\s+probabilit(?:y|ies)|vig)\b", re.IGNORECASE
        ),
    ),
)
_MARKET_LANGUAGE_PATTERNS = _VENUE_PATTERNS + _BETTING_COPY_PATTERNS


def has_banned_market_language(text: str) -> bool:
    return any(pattern.search(text) for _, pattern in _MARKET_LANGUAGE_PATTERNS)


_COPY_BAN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    *_BETTING_COPY_PATTERNS,
    ("copy-gone-dark", re.compile(r"\b(gone|goes|went)\s+dark\b", re.I)),
    ("copy-rotated-out", re.compile(r"\brotated\s+out\b", re.I)),
    ("copy-rotation", re.compile(r"\brotation\b", re.I)),
    ("copy-curation", re.compile(r"\bcurat(?:ed|ion)\b", re.I)),
    ("copy-registered", re.compile(r"\bregistered\b", re.I)),
    ("copy-the-register", re.compile(r"\bthe\s+register\b", re.I)),
    ("copy-census", re.compile(r"\bcensus(?:ed)?\b", re.I)),
    ("copy-blend", re.compile(r"\bblend(?:ed|s)?\b", re.I)),
    ("copy-stale", re.compile(r"\bstale\b", re.I)),
    (
        "copy-books",
        re.compile(
            r"(?<!\baddress\s)(?<!\bphone\s)(?<!\bnote\s)(?<!\brecord\s)"
            r"(?<!\bmatch\s)(?<!\brule\s)(?<!\btext\s)(?<!\bcomic\s)(?<!\bcook\s)"
            r"\bbooks?\b",
            re.I,
        ),
    ),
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
)

_RODEO_BETTING_WORD_RE = re.compile(
    r"\b(?:bets?|betting|bettors?|wagers?|wagered|wagering)\b",
    re.IGNORECASE,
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


_CONTEXT_LEAN_RE = re.compile(
    r"\b(?:"
    r"favou?r(?:ites?|ed)|"
    r"odds[\s-]on|shoo[\s-]?in|sure\s+thing|safe\s+bet|"
    r"too\s+close\s+to\s+call|even[\s-](?:odds|money)|"
    r"(?:all\s+but|almost|nearly|virtually)\s+certain|"
    r"(?:slim|outside|remote|strong)\s+chance|(?:little|no)\s+chance\s+(?:of|that)|"
    r"underdogs?|(?:projected|poised)\s+to\s+(?:win|advance|lose|take\s+the\s+lead)|"
    r"(?:widely|heavily)\s+(?:tipped|backed)\s+to|"
    r"odds\s+(?:are\s+)?in\s+(?:[\w’'-]+\s+){1,4}favou?r|"
    r"front[\s-]?runners?|"
    r"unlikely|"
    r"likely|"
    r"expected|"
    r"leads|"
    r"leading|"
    r"top\s+picks?|"
    r"long[\s-]?shots?|"
    r"(?:few|most)\s+think|"
    r"most\s+expect|"
    r"the\s+crowd|"
    r"a\s+lock|"
    r"a\s+done\s+deal|"
    r"toss[-\s]?up|"
    r"coin\s+(?:flip|toss)"
    r")\b|"
    r"(?<!\w)50\s*[-/]\s*50(?!\w)",
    re.IGNORECASE,
)

# Call 311: refuse context hints that name the market's probability, odds, or price
# while sparing unrelated historical percentages such as a team's win record.
_CONTEXT_PROBABILITY_NUMBER_RE = re.compile(
    r"(?:"
    r"\b\d+(?:\.\d+)?\s*(?:cents?\b|¢)|"
    r"\b\d+(?:\.\d+)?\s*(?:%|percent)\s+(?:chance|odds|probabilit(?:y|ies)|likely|unlikely|favorite|shot|to\s+win)\b|"
    r"\b(?:chance|odds|probabilit(?:y|ies)|priced?|implied|"
    r"(?:trading|trades)\s+(?:at|near|around|above|below|over|under)|"
    r"(?:markets?|traders?|bettors?|forecasters?)\s+(?:(?:now|still|currently)\s+)?"
    r"(?:puts?|rates?|gives?|says?|sees?|has|have|makes?|shows?|sits?|stands?|"
    r"peg(?:s|ged|ging)?|plac(?:e[sd]?|ing)|predict(?:s|ed|ing)?|"
    r"imply|implies|at|is|are|estimates?|consensus))"
    r"\b[^.]{0,35}?\b\d+(?:\.\d+)?\s*(?:%|percent\b)|"
    r"\b(?:chance|odds|probabilit(?:y|ies))\s+(?:are|is|sit(?:s)?|stand(?:s)?|run(?:s)?)\s+(?:around\s+|near\s+|about\s+|over\s+|under\s+|above\s+|below\s+|at\s+)?\d+(?:\.\d+)?\b|"
    r"\b(?:\d+|one|two|three|four|five|six|seven|eight|nine)[\s-]+(?:in|to)[\s-]+"
    r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand)"
    r"\s+(?:chance|odds|to\s+win)\b"
    r")",
    re.IGNORECASE,
)


def has_context_lean_language(text: Any) -> bool:
    """Return True when a card hint line gives away the answer or names the market number (#14989, Call 311)."""
    raw = str(text or "").translate(_NORMALIZE_DASHES)
    return bool(_CONTEXT_LEAN_RE.search(raw) or _CONTEXT_PROBABILITY_NUMBER_RE.search(raw))


def _has_disallowed_percent_or_decimal(text: str) -> bool:
    """Ban percentages and rate/odds decimals while sparing named software/model versions."""
    if _PERCENT_RE.search(text):
        return True
    stripped = _VERSION_WORD_DECIMAL_RE.sub(" ", text)
    stripped = _MODEL_VERSION_DECIMAL_RE.sub(" ", stripped)
    return bool(_DECIMAL_RE.search(stripped))


_QUOTED_SPAN_RE = re.compile(r'"([^"]+)"|“([^”]+)”')


def _source_contains_verbatim_phrase(phrase: str, source_text: str) -> bool:
    clean = re.sub(r"\s+", " ", phrase.strip()).lower()
    src = re.sub(r"\s+", " ", (source_text or "").strip()).lower()
    if not clean or not src or len(clean) < 3:
        return False
    return bool(re.search(rf"(?<!\w){re.escape(clean)}(?!\w)", src))


def _title_sources(market_name: str, outcome_name: str) -> tuple[str, ...]:
    """Return outcome_name plus only quoted spans (straight or curly) from market_name."""
    sources: list[str] = []
    if outcome_name:
        sources.append(outcome_name)
    if market_name:
        for straight, curly in _QUOTED_SPAN_RE.findall(market_name):
            span = (straight or curly).strip()
            if span:
                sources.append(span)
    return tuple(sources)


def _colon_belongs_to_source_title(
    prompt_clean: str, market_name: str, outcome_name: str
) -> bool:
    sources = _title_sources(market_name, outcome_name)
    if not sources or not _COLON_LABEL_RE.match(prompt_clean):
        return False
    colon_idx = prompt_clean.find(":")
    prefix_tokens = prompt_clean[:colon_idx].strip().split()
    after_tokens = prompt_clean[colon_idx + 1 :].strip().split()
    if not prefix_tokens or not after_tokens:
        return False
    for p_take in range(len(prefix_tokens), 0, -1):
        prefix = " ".join(prefix_tokens[-p_take:]).lstrip("\"'“‘(")
        for take in range(1, min(len(after_tokens), 8) + 1):
            snippet = f"{prefix}: {' '.join(after_tokens[:take])}".rstrip(".,!?;:\"'’”")
            if any(_source_contains_verbatim_phrase(snippet, src) for src in sources):
                return True
    return False


def _question_marks_belong_to_source_titles(
    text: str, market_name: str, outcome_name: str
) -> bool:
    if "?" not in text:
        return False
    sources = _title_sources(market_name, outcome_name)
    if not sources or _INTERROGATIVE_START_RE.match(text):
        return False
    cursor = 0
    while True:
        q_idx = text.find("?", cursor)
        if q_idx == -1:
            return True
        if q_idx == len(text.rstrip()) - 1 and "?" not in text[:-1]:
            if len(text[:q_idx].strip().split()) < 2:
                return False
        segment_start = max(
            0,
            max((text.rfind(sep, 0, q_idx) + 1 for sep in (".", "!", "\n", '"', "“")), default=0),
        )
        words = text[segment_start:q_idx].strip().split()
        matched_here = False
        for take in range(1, min(len(words), 8) + 1):
            candidate = f"{' '.join(words[-take:])}?".lstrip("\"'“‘(")
            if _INTERROGATIVE_START_RE.match(candidate) and take == len(words):
                continue
            if any(_source_contains_verbatim_phrase(candidate, src) for src in sources):
                if len(candidate) >= len(text.strip()) - 1:
                    continue
                matched_here = True
                break
        if not matched_here:
            return False
        cursor = q_idx + 1


_BANNED_SUB_LABEL_SUFFIX_RE = re.compile(
    r"\b(?:outcomes?|predictions?|competitions?|results?|conflicts?)\s*\.?\s*$",
    re.I,
)
_SUB_CLAUSE_VERB_RE = re.compile(
    r"\b(?:is|are|was|were|be|been|has|have|had|will|would|can|could|may|might|"
    r"do|does|did|win|wins|won|play|plays|played|settle|settles|settled|"
    r"open|opens|opened|close|closes|closed|run|runs|ran|end|ends|ended|"
    r"hold|holds|held|take|takes|took|decide|decides|decided|award|awards|"
    r"cover|covers|need|needs|require|requires|rank|ranks|score|scores|"
    r"finish|finishes|last|lasts|meet|meets|count|counts)\b",
    re.I,
)
_HANDED_DISALLOWED_SOURCE_TOKENS: frozenset[str] = frozenset(
    {"memory", "prior", "prior_knowledge", "background", "general_knowledge", "assumed", "none", "unknown"}
)

_NCAA_LEAGUES = frozenset(
    {"ncaab", "ncaaf", "ncaam", "ncaamb", "ncaaw", "wncaa", "wncaab", "wncaaf"}
)
_SPORTS_CATEGORY_TOKENS = (
    "nhl",
    "hockey",
    "ncaa",
    "college",
    "football",
    "basketball",
    "baseball",
    "mlb",
    "nfl",
    "nba",
    "soccer",
    "golf",
    "tennis",
    "sports",
    "athletics",
)
_EXEMPT_SPORTS_MASCOT_RE = re.compile(
    r"\b(?:(?:ottawa|belleville)\s+senators|(?:carolina|miami)\s+hurricanes?|"
    r"(?:austin\s+peay|missouri\s+state)\s+governors?)\b",
    re.I,
)
_RODEO_DISALLOWED_ELECTION_RE = re.compile(
    r"(?:"
    r"\b(?:(?:re-?)?elections?|re-?elect(?:ed|ing)?|primaries|caucus(?:es)?|"
    r"referend(?:ums?|a)|ballot|runoffs?|electoral\s+(?:college|votes?))\b|"
    r"\b(?:mail(?:-in)?|postal|absentee|provisional)\s+ballots\b|"
    r"\b(?:democratic|republican|gop|party|presidential|senate|gubernatorial|mayoral|parliamentary)\s+"
    r"(?:nominee|nomination|nominations|primary|candidate|race|ticket)\b|"
    r"\bwin(?:s|ning)?\s+(?:the\s+)?(?:20\d{2}\s+)?(?:democratic|republican|gop|presidential|party)\b|"
    r"\b(?:next|u\.s\.|us|presidential)\s+president\b|"
    r"\bpresident\s+of\s+(?:the\s+united\s+states|france|brazil|mexico|south\s+korea|russia|ukraine|israel|taiwan|germany|canada)\b|"
    r"\belected\s+(?:president|mayor|governor|senator|prime\s+minister)\b|"
    r"\b(?:us|u\.s\.)?\s*presidency\b"
    r")",
    re.I,
)
_RODEO_AMBIGUOUS_OFFICEHOLDER_RE = re.compile(
    r"\b(?:prime\s+minister|chancellor|governors?|senators?|congress(?:man|woman|ional)|parliament)\b",
    re.I,
)
_RODEO_DISALLOWED_WAR_RE = re.compile(
    r"(?:"
    r"(?<!star\s)(?<!tug\s)(?<!tug\sof\s)\b(?:war|wars|warfare)\b|"
    r"\b(?:cease(?:\s+|-)?fires?|air(?:\s+|-)?strikes?|missile(?:\s+|-)strikes?|"
    r"military\s+(?:action|strikes?|operations?|offensive)|armed\s+conflict|"
    r"invasion|invad(?:e|es|ed|ing)|bombing|bombardment|deploy\s+troops)\b|"
    r"\b(?:military|drone|missile|cyber|nuclear|armed|terror|terrorist)\s+attacks?\b|"
    r"\battacks?\s+(?:on|against)\b|"
    r"\bstrikes?\s+(?:on|against)\s+(?:iran|israel|ukraine|russia|gaza|taiwan|china|lebanon|syria|yemen)\b"
    r")",
    re.I,
)
_RODEO_DISALLOWED_DEATH_DISASTER_RE = re.compile(
    r"(?:"
    r"\b(?:deaths?|die|dies|died|pass(?:es|ed)?\s+away|assassinat(?:e|ed|es|ions?)|"
    r"fatalit(?:y|ies)|(?:civilian|military)\s+casualt(?:y|ies))\b|"
    r"\b(?:earthquake|earthquakes|wildfire|wildfires|pandemic|tsunami|famine|(?:natural|nuclear)\s+disaster)\b|"
    r"\bhurricane\s+[a-z]+\b|"
    r"(?<!carolina\s)(?<!miami\s)\bhurricanes?\b"
    r")",
    re.I,
)


_CRIMINAL_PROCEEDINGS_RE = re.compile(
    r"\b(?:criminal\s+(?:charges?|trials?|prosecutions?)|felony\s+(?:charges?|trials?|counts?)|"
    r"plead(?:s|ed|ing)?\s+(?:not\s+)?guilty|indictments?)\b",
    re.IGNORECASE,
)


def has_disallowed_event_subject(text: str, *, sports_category: bool) -> bool:
    """Check explicit event language independently of each game's category rules."""
    text = text.translate(_NORMALIZE_DASHES)
    if (
        _RODEO_DISALLOWED_ELECTION_RE.search(text)
        or _RODEO_DISALLOWED_WAR_RE.search(text)
        or _CRIMINAL_PROCEEDINGS_RE.search(text)
    ):
        return True
    # A mascot excuses just that word, never a second hit in the same card.
    if sports_category:
        text = re.sub(r"\bhurricanes?\b", "team", text, flags=re.IGNORECASE)
    return bool(_RODEO_DISALLOWED_DEATH_DISASTER_RE.search(text))


def subject_category_tokens(category: str) -> set[str]:
    """Fold college league codes into NCAA without matching sports inside esports."""
    tokens = re.findall(r"[a-z]+", str(category or "").casefold())
    return {"ncaa" if token in _NCAA_LEAGUES else token for token in tokens}


def is_disallowed_rodeo_subject(*texts: str, category: str = "") -> bool:
    """Screen Rodeo source text while allowing sports team names."""
    combined = " ".join(str(t or "").strip() for t in texts if str(t or "").strip())
    if not combined:
        return False
    categories = subject_category_tokens(category)
    is_sports_category = any(tok in _SPORTS_CATEGORY_TOKENS for tok in categories)
    scrubbed = _EXEMPT_SPORTS_MASCOT_RE.sub(" ", combined)
    if not is_sports_category and _RODEO_AMBIGUOUS_OFFICEHOLDER_RE.search(scrubbed):
        return True
    return has_disallowed_event_subject(scrubbed, sports_category=is_sports_category)


def rodeo_sub_label_faults(sub: Any) -> list[str]:
    """Turn away bare topic/label lines ('... outcome', '... competition', etc.) under Call 179."""
    if not isinstance(sub, str) or not sub.strip():
        return []
    sub_clean = re.sub(r"\s+", " ", sub.strip())
    if _BANNED_SUB_LABEL_SUFFIX_RE.search(sub_clean):
        words = sub_clean.split()
        if len(words) <= 8 and (len(words) <= 5 or not _SUB_CLAUSE_VERB_RE.search(sub_clean)):
            return ["sub_label"]
    return []


def machine_sub_faults(sub: Any) -> list[str]:
    """Require machine-proposed ``sub`` copy to be at least one sentence ending in ``.`` (Call 179)."""
    faults = list(rodeo_sub_label_faults(sub))
    if not isinstance(sub, str) or not sub.strip():
        faults.append("empty_sub")
        return faults
    sub_clean = re.sub(r"\s+", " ", sub.strip())
    words = sub_clean.split()
    if (
        not sub_clean.endswith(".")
        or len(words) < 2
        or not re.search(r"[A-Za-z]", sub_clean)
    ):
        faults.append("sub_not_sentence")
    return faults


def _format_handed_date_variants(val: Any) -> str:
    if isinstance(val, datetime):
        month_full = val.strftime("%B")
        month_abbr = val.strftime("%b")
        return f"{val.strftime('%Y-%m-%d')} {month_full} {val.day} {val.year} {month_abbr} {val.day} {val.year}"
    if isinstance(val, str) and val.strip():
        raw = val.strip()
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            month_full = dt.strftime("%B")
            month_abbr = dt.strftime("%b")
            return f"{raw} {dt.strftime('%Y-%m-%d')} {month_full} {dt.day} {dt.year} {month_abbr} {dt.day} {dt.year}"
        except ValueError:
            return raw
    return ""


def _split_sub_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", text.strip())
    if not cleaned:
        return []
    parts: list[str] = []
    start = 0
    for m in _SENTENCE_SPLIT_RE.finditer(cleaned):
        # `_SENTENCE_SPLIT_RE` matches `<punct><spaces><next_char>`
        split_at = m.start() + 1
        seg = cleaned[start:split_at].strip()
        if seg:
            parts.append(seg)
        start = m.end() - 1
    tail = cleaned[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _normalize_handed_inputs(handed_inputs: Mapping[str, Any]) -> tuple[dict[str, str], str]:
    alias_map = {
        "market_name": "market_name",
        "market": "market_name",
        "outcome_name": "outcome_name",
        "outcome": "outcome_name",
        "description": "description",
        "rules": "description",
        "resolution_date": "resolution_date",
        "end_date": "resolution_date",
        "commence_time": "commence_time",
        "game_start": "commence_time",
        "field_size": "field_size",
        "outcomes_count": "field_size",
        "facts": "facts",
        "review_score_facts": "facts",
    }
    normalized: dict[str, str] = {}
    for raw_key, raw_val in handed_inputs.items():
        canon = alias_map.get(str(raw_key or "").strip().lower(), str(raw_key or "").strip().lower())
        if not canon or raw_val is None:
            continue
        if canon in ("resolution_date", "commence_time"):
            formatted = _format_handed_date_variants(raw_val)
        elif canon == "field_size":
            try:
                cnt = int(raw_val)
            except (TypeError, ValueError):
                cnt = 0
            word = _WHOLE_NUMBER_WORDS.get(cnt, "")
            formatted = f"{cnt} {word}".strip() if cnt > 0 else ""
        else:
            formatted = str(raw_val).strip()
        if formatted:
            normalized[canon] = f"{normalized[canon]} {formatted}".strip() if canon in normalized else formatted
    combined = " ".join(normalized.values()).strip()
    return normalized, combined


_NUMBER_WORD_TO_DIGIT: dict[str, str] = {
    word: str(num) for num, word in _WHOLE_NUMBER_WORDS.items()
}
_NUMBER_WORD_RE = re.compile(
    r"\b(" + "|".join(_NUMBER_WORD_TO_DIGIT.keys()) + r")\b",
    re.I,
)


def _sentence_facts_are_grounded(sentence: str, source_text: str) -> bool:
    if not source_text:
        return False
    source_lower = source_text.lower()
    # Calendar dates ("April 12", "Dec. 31") must match month aliases + day in source text.
    for m_match in _CALENDAR_DATE_RE.finditer(sentence):
        month_tok = m_match.group(1).lower().rstrip(".")
        day_tok = str(int(m_match.group(2)))
        aliases = _MONTH_LOOKUP.get(month_tok, (month_tok,))
        if not any(
            re.search(rf"\b{re.escape(alias)}\.?\s+{day_tok}\b", source_lower)
            or re.search(rf"\b0?{day_tok}\b", source_lower)
            and any(re.search(rf"\b{re.escape(alias)}\b", source_lower) for alias in aliases)
            for alias in aliases
        ):
            return False

    # Every year and numeric figure in the sentence must appear in the handed source text.
    for num_match in re.finditer(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)(?!\.\d)(?![A-Za-z0-9])", sentence):
        num_tok = num_match.group(1)
        if re.search(rf"(?<!\d){re.escape(num_tok)}(?!\d)", source_lower):
            continue
        if num_tok.isdigit():
            word = _WHOLE_NUMBER_WORDS.get(int(num_tok))
            if word and re.search(rf"\b{re.escape(word)}\b", source_lower):
                continue
        return False

    # Written whole-number words ("zero".."twenty") must match the word or digit in handed inputs.
    for word_match in _NUMBER_WORD_RE.finditer(sentence):
        word_tok = word_match.group(1).lower()
        digit_tok = _NUMBER_WORD_TO_DIGIT[word_tok]
        if re.search(rf"\b{re.escape(word_tok)}\b", source_lower):
            continue
        if re.search(rf"(?<!\d){re.escape(digit_tok)}(?!\d)", source_lower):
            continue
        return False

    return True


def _source_keys_for_sentence(idx_one_based: int, sub_sources: Any) -> Optional[list[str]]:
    if not isinstance(sub_sources, list) or not sub_sources:
        return None
    for entry in sub_sources:
        if not isinstance(entry, Mapping):
            continue
        try:
            s_num = int(entry.get("sentence"))
        except (TypeError, ValueError):
            continue
        if s_num == idx_one_based:
            raw_inp = entry.get("inputs") if entry.get("inputs") is not None else entry.get("input")
            if isinstance(raw_inp, str):
                return [tok.strip().lower() for tok in re.split(r"[,+]", raw_inp) if tok.strip()]
            if isinstance(raw_inp, list):
                return [str(tok).strip().lower() for tok in raw_inp if str(tok).strip()]
    return None


def ground_rodeo_sub(
    sub: Any,
    *,
    sub_sources: Any = None,
    handed_inputs: Mapping[str, Any],
) -> str:
    """Keep only context sentences whose numbers, years, and dates appear in handed inputs (Call 179)."""
    if not isinstance(sub, str) or not sub.strip():
        return ""
    sub_clean = re.sub(r"\s+", " ", sub.strip())
    normalized_map, combined_inputs = _normalize_handed_inputs(handed_inputs)
    key_alias = {
        "market": "market_name",
        "market_name": "market_name",
        "outcome": "outcome_name",
        "outcome_name": "outcome_name",
        "description": "description",
        "rules": "description",
        "market_description": "description",
        "resolution_date": "resolution_date",
        "end_date": "resolution_date",
        "dates": "resolution_date",
        "commence_time": "commence_time",
        "game_start": "commence_time",
        "field_size": "field_size",
        "outcomes_count": "field_size",
        "facts": "facts",
        "review_score_facts": "facts",
    }

    sentences = _split_sub_sentences(sub_clean)
    kept: list[str] = []
    for idx, sent in enumerate(sentences, start=1):
        cited = _source_keys_for_sentence(idx, sub_sources)
        if cited is not None:
            if not cited or any(c in _HANDED_DISALLOWED_SOURCE_TOKENS for c in cited):
                continue
            resolved_chunks: list[str] = []
            unrecognized = False
            for c in cited:
                canon = key_alias.get(c)
                if canon is None or canon not in normalized_map:
                    unrecognized = True
                    break
                resolved_chunks.append(normalized_map[canon])
            if unrecognized or not resolved_chunks:
                continue
            check_text = " ".join(resolved_chunks)
        else:
            check_text = combined_inputs

        if _sentence_facts_are_grounded(sent, check_text):
            kept.append(sent)

    result = " ".join(kept).strip()
    if len(result) > RODEO_SUB_MAX_CHARS:
        if len(kept) > 1 and len(kept[0]) <= RODEO_SUB_MAX_CHARS:
            return kept[0]
        return ""
    return result


def statement_faults(
    prompt: Any,
    sub: Any = "",
    *,
    market_name: str = "",
    outcome_name: str = "",
) -> list[str]:
    """Return a list of faults for a Rodeo statement, or ``[]`` when publication-safe."""
    faults: list[str] = []
    if not isinstance(prompt, str) or not prompt.strip():
        return ["empty_prompt"]
    prompt_clean = re.sub(r"\s+", " ", prompt.strip())
    sub_clean = re.sub(r"\s+", " ", sub.strip()) if isinstance(sub, str) else ""

    if len(prompt_clean) > RODEO_STATEMENT_MAX_CHARS:
        faults.append("prompt_too_long")
    if sub_clean and len(sub_clean) > RODEO_SUB_MAX_CHARS:
        faults.append("sub_too_long")

    from app.utils.guess_review_score_cards import parse_review_sequel_prompt

    is_review_sequel = parse_review_sequel_prompt(prompt_clean) is not None
    combined = f"{prompt_clean} {sub_clean}".strip() if sub_clean else prompt_clean
    if "?" in combined and not (
        (is_review_sequel and prompt_clean.count("?") == 1 and "?" not in sub_clean)
        or _question_marks_belong_to_source_titles(combined, market_name, outcome_name)
    ):
        faults.append("question_mark")

    if "\n" in prompt.strip() or (not is_review_sequel and _SENTENCE_SPLIT_RE.search(prompt_clean)):
        faults.append("multiple_sentences")
    elif sub_clean and (
        "\n" in sub.strip()
        or len(_SENTENCE_SPLIT_RE.findall(sub_clean)) >= RODEO_SUB_MAX_SENTENCES
    ):
        faults.append("multiple_sentences")

    if _has_disallowed_percent_or_decimal(combined):
        faults.append("percent_or_decimal")

    if _DASH_JOINER_RE.search(combined):
        faults.append("dash_joiner")

    if _LEADING_NOT_COLON_RE.match(prompt_clean) or (
        sub_clean and _LEADING_NOT_COLON_RE.match(sub_clean)
    ):
        faults.append("leading_not_colon")

    if _COLON_LABEL_RE.match(prompt_clean) and not _colon_belongs_to_source_title(
        prompt_clean, market_name, outcome_name
    ):
        faults.append("colon_label")

    for rule_id, pattern in _VENUE_PATTERNS:
        if pattern.search(combined):
            faults.append(rule_id)

    for rule_id, pattern in _COPY_BAN_PATTERNS:
        if pattern.search(combined):
            faults.append(rule_id)

    source_titles = f"{market_name or ''} {outcome_name or ''}"
    seen_betting_words: set[str] = set()
    for match in _RODEO_BETTING_WORD_RE.finditer(combined):
        word = match.group(0).lower()
        if word in seen_betting_words:
            continue
        if not _source_contains_verbatim_phrase(word, source_titles):
            seen_betting_words.add(word)
            faults.append(f"betting_word:{word}")

    if sub_clean and has_context_lean_language(sub_clean):
        faults.append("context_gives_away_lean")

    faults.extend(rodeo_sub_label_faults(sub))

    return faults


def _half_point_covered_by_whole_number(
    num_str: str,
    prompt_clean: str,
    source_text: str,
) -> bool:
    """True when ``num_str`` is a count half-point line (e.g. 3.5 goals) expressed as a whole number."""
    if "." not in num_str:
        return False
    int_part, frac_part = num_str.split(".", 1)
    if not int_part.isdigit() or frac_part.rstrip("0") != "5":
        return False
    stripped = _VERSION_WORD_DECIMAL_RE.sub(" ", source_text)
    stripped = _MODEL_VERSION_DECIMAL_RE.sub(" ", stripped)
    stripped = _MARKET_MODEL_VERSION_RE.sub(" ", stripped)
    stripped = re.sub(r"\bv\d+\.\d+\b", " ", stripped, flags=re.I)
    has_spread_context = bool(_SPREAD_MARKER_RE.search(stripped))
    pattern = re.compile(rf"(?<![A-Za-z0-9.]){re.escape(num_str)}(?![0-9])")
    found_any = False
    for dec_match in pattern.finditer(stripped):
        found_any = True
        prefix_window = stripped[max(0, dec_match.start() - 12) : dec_match.start()]
        suffix_window = stripped[dec_match.end() : dec_match.end() + 28]
        nearby_window = stripped[max(0, dec_match.start() - 30) : dec_match.end() + 28]
        if (
            re.search(r"[$£€]\s*$", prefix_window)
            or re.match(r"^[A-Za-z%°]", suffix_window)
            or _MEASURE_NEAR_DECIMAL_RE.search(nearby_window)
        ):
            return False
        is_whole_count = bool(
            _COUNT_UNIT_PREFIX_RE.search(prefix_window)
            or _SUFFIX_COUNT_UNIT_RE.match(suffix_window)
            or has_spread_context
        )
        if not is_whole_count:
            return False
        floor_n = int(int_part)
        ceil_n = floor_n + 1
        ctx_window = stripped[max(0, dec_match.start() - 25) : dec_match.end() + 10]
        allowed_whole = (
            (floor_n, ceil_n) if _UNDER_LINE_CONTEXT_RE.search(ctx_window) else (ceil_n,)
        )
        matched_whole = False
        for whole_n in allowed_whole:
            if re.search(rf"(?<!\d){whole_n}(?!\d)", prompt_clean):
                matched_whole = True
                break
            word = _WHOLE_NUMBER_WORDS.get(whole_n)
            if word and re.search(rf"\b{word}\b", prompt_clean, re.I):
                matched_whole = True
                break
        if not matched_whole:
            return False
    return found_any


def _extract_entity_groups(source_title: str) -> list[list[str]]:
    """Return contiguous proper-name token groups from ``source_title`` (#17023)."""
    from app.utils.card_lines_writer import (
        _CAPITALIZED_WORD_RE,
        _ENTITY_STOPWORDS,
        _QUOTED_RE,
        _canonical_month,
        _fold_ascii,
    )

    folded = _fold_ascii(source_title)
    cleaned = re.sub(r"\((?:HIGH|LOW)\)", " ", folded)
    cleaned = re.sub(r"\b([A-Za-z][A-Za-z0-9&'.+-]{2,})\s*\([A-Z]{2,6}\)", r"\1", cleaned)

    groups: list[list[str]] = []
    current: list[str] = []
    clause_break_re = re.compile(r"[,;:?!/—–]")

    for raw in cleaned.split():
        parts = clause_break_re.split(raw)
        has_break = len(parts) > 1
        token = parts[0]
        base = re.sub(r"['’]s$", "", token).strip(".,:;!?()[]{}\"'")
        is_entity = False
        if base and not base.isdigit() and len(base) > 1 and _CAPITALIZED_WORD_RE.fullmatch(base):
            low = base.lower()
            if (
                low not in _ENTITY_STOPWORDS
                and _canonical_month(low) is None
                and not re.fullmatch(r"\d+(?:\.\d+)?[kmtb+%]+", low)
            ):
                is_entity = True
        if is_entity:
            current.append(base)
        elif current:
            groups.append(current)
            current = []
        if has_break and current:
            groups.append(current)
            current = []
    if current:
        groups.append(current)

    seen_single = {g[0].lower() for g in groups if len(g) == 1}
    for quoted in _QUOTED_RE.findall(folded):
        clean_q = quoted.strip()
        if clean_q and clean_q.lower() not in seen_single:
            groups.append([clean_q])
            seen_single.add(clean_q.lower())
    return groups


_COMPARATIVE_OPPONENT_RE = re.compile(
    r"\b(?:over|ahead\s+of|above|higher\s+than|better\s+than|in\s+front\s+of|"
    r"against|versus|vs\.?|beating|defeating|topping|edging|instead\s+of|rather\s+than)\b",
    re.IGNORECASE,
)
_INVERTED_COMPARATIVE_RE = re.compile(
    r"\b(?:below|behind|under|lower\s+than|worse\s+than|trails?|trailing|"
    r"loses?\s+to|lost\s+to|losing\s+to)\b",
    re.IGNORECASE,
)
_WIN_VERB_RE = re.compile(
    r"\b(?:beats?|defeats?|tops?|edges?|outlasts?|upsets?|sweeps?|eliminates?|knocks?\s+out|"
    r"outscores?|outperforms?|outpaces?|wins?\s+over|won\s+over|"
    r"finishes?\s+(?:ahead\s+of|above)|finished?\s+(?:ahead\s+of|above)|finish\s+(?:ahead\s+of|above)|"
    r"places?\s+(?:ahead\s+of|above)|placed?\s+(?:ahead\s+of|above)|"
    r"ranks?\s+(?:ahead\s+of|above)|ranked?\s+(?:ahead\s+of|above))\b",
    re.IGNORECASE,
)
_SUBJECT_VERB_RE = re.compile(
    r"\b(?:win|wins|won|take|takes|took|claim|claims|clinch|clinches|capture|captures|"
    r"finish|finishes|finished|place|places|placed|rank|ranks|ranked|lead|leads|reach|reaches|advance|advances)\b",
    re.IGNORECASE,
)
_LEADING_QUESTION_AUX_RE = re.compile(r"^(?:will|does|do|did|can|could|is|are|was|were)\s+", re.IGNORECASE)
_LEADING_EVENT_CLAUSE_RE = re.compile(
    r"^(?:in|on|at|for|during|after|before|by|throughout|across)\b[^,]{1,80},\s*",
    re.IGNORECASE,
)
_TRAILING_EVENT_CLAUSE_RE = re.compile(
    r"\s+(?:in|on|at|for|during|of)\s+(?:the\b|a\b|an\b|\d{4}\b).*$",
    re.IGNORECASE,
)


def _strip_role_event_phrases(left: str, right: str) -> tuple[str, str]:
    """Trim leading/trailing event phrases so participant role checks ignore event words (#17023)."""
    left_clean = _LEADING_EVENT_CLAUSE_RE.sub("", left.strip()).strip()
    right_clean = _TRAILING_EVENT_CLAUSE_RE.sub("", right.strip()).strip()
    return left_clean or left.strip(), right_clean or right.strip()


def _split_role_clause(text: str) -> Optional[tuple[str, str]]:
    """Split a claim into (primary/winner span, opponent/loser span) when comparative or match verbs appear."""
    cleaned = _LEADING_QUESTION_AUX_RE.sub("", text.strip()).rstrip("?.! ")
    match = _WIN_VERB_RE.search(cleaned) or _COMPARATIVE_OPPONENT_RE.search(cleaned)
    if match:
        left, right = cleaned[: match.start()].strip(), cleaned[match.end() :].strip()
        return _strip_role_event_phrases(left, right)
    inverted = _INVERTED_COMPARATIVE_RE.search(cleaned)
    if inverted:
        # Inverted comparative ("X finishes behind/below Y"): participant on the right is the winner.
        left, right = cleaned[: inverted.start()].strip(), cleaned[inverted.end() :].strip()
        l_clean, r_clean = _strip_role_event_phrases(left, right)
        return r_clean, l_clean
    return None


def _rodeo_primary_subject_role_faults(
    prompt_clean: str,
    *,
    market_clean: str,
    outcome_clean: str,
    handed_folded: str,
    handed_compact: str,
    prompt_foreign_entities: list[str],
) -> list[str]:
    """Reject contradictory foreign primary subjects and reversed winner/opponent roles (#17023)."""
    from app.utils.card_lines_writer import _extract_entities, _fold_ascii, _token_present_in_written

    faults: list[str] = []
    prompt_split = _split_role_clause(prompt_clean)
    if prompt_split is None:
        return faults

    p_left, p_right = prompt_split
    p_left_folded = _fold_ascii(p_left).lower()
    p_left_compact = re.sub(r"[^a-z0-9]+", "", p_left_folded)
    p_right_folded = _fold_ascii(p_right).lower()
    p_right_compact = re.sub(r"[^a-z0-9]+", "", p_right_folded)

    # 1. Any foreign entity in the prompt's primary/winner clause is contradictory even when the
    #    real handed subject appears later after "over the" / "ahead of the" / "beat".
    for ent in _extract_entities(p_left):
        if ent in prompt_foreign_entities or not _token_present_in_written(ent, handed_folded, handed_compact):
            faults.append(f"not_grounded:wrong_primary_subject:{ent}")

    # 2. Multi-outcome market: the selected outcome cannot move into the opponent/loser slot.
    if outcome_clean and outcome_clean.lower() not in {"yes", "no"}:
        out_ents = _extract_entities(outcome_clean)
        for ent in out_ents:
            in_left = _token_present_in_written(ent, p_left_folded, p_left_compact)
            in_right = _token_present_in_written(ent, p_right_folded, p_right_compact)
            if in_right and not in_left:
                faults.append(f"not_grounded:reversed_subject:{ent}")
        return faults

    # 3. Binary Yes/No market: compare winner/loser roles between market and prompt.
    if market_clean:
        market_split = _split_role_clause(market_clean)
        if market_split is not None:
            m_left, m_right = market_split
            m_win_ents = _extract_entities(m_left)
            m_lose_ents = _extract_entities(m_right)
            m_win_low = {e.lower() for e in m_win_ents}
            m_lose_low = {e.lower() for e in m_lose_ents}
            w_only = [e for e in m_win_ents if e.lower() not in m_lose_low]
            l_only = [e for e in m_lose_ents if e.lower() not in m_win_low]
            if w_only and l_only:
                opp_in_winner = [e for e in l_only if _token_present_in_written(e, p_left_folded, p_left_compact)]
                win_in_loser = [e for e in w_only if _token_present_in_written(e, p_right_folded, p_right_compact)]
                win_in_winner = [e for e in w_only if _token_present_in_written(e, p_left_folded, p_left_compact)]
                if opp_in_winner or (win_in_loser and not win_in_winner):
                    for ent in sorted(set(win_in_loser or opp_in_winner)):
                        faults.append(f"not_grounded:reversed_subject:{ent}")
        else:
            # Single-participant market (e.g. "Will the Quill Otters win...?"): the handed
            # subject must stay in the winner slot rather than moving after "over" / "ahead of" / "above".
            m_stripped = _LEADING_QUESTION_AUX_RE.sub("", market_clean.strip()).rstrip("?.! ")
            m_stripped = _LEADING_EVENT_CLAUSE_RE.sub("", m_stripped).strip()
            verb_match = _SUBJECT_VERB_RE.search(m_stripped)
            m_subj = m_stripped[: verb_match.start()].strip() if verb_match else m_stripped
            for ent in _extract_entities(m_subj):
                in_left = _token_present_in_written(ent, p_left_folded, p_left_compact)
                in_right = _token_present_in_written(ent, p_right_folded, p_right_compact)
                if in_right and not in_left:
                    faults.append(f"not_grounded:reversed_subject:{ent}")

    return faults


def rodeo_statement_grounding_faults(
    prompt: Any,
    sub: Any = "",
    *,
    market_name: str = "",
    outcome_name: str = "",
) -> list[str]:
    """Verify a Rodeo statement is grounded in the handed market and outcome (#17023)."""
    if not isinstance(prompt, str) or not prompt.strip():
        return []
    prompt_clean = re.sub(r"\s+", " ", prompt.strip())
    sub_clean = re.sub(r"\s+", " ", sub.strip()) if isinstance(sub, str) else ""
    handed: list[str] = []
    market_clean = str(market_name or "").strip()
    if market_clean:
        handed.append(market_clean)
    outcome_clean = str(outcome_name or "").strip()
    if outcome_clean.lower() not in {"yes", "no", ""}:
        handed.append(outcome_clean)
    if not handed:
        return []

    from app.utils.card_lines_writer import (
        _extract_entities,
        _fold_ascii,
        _token_present_in_written,
        written_title_preserves_market_facts,
    )

    sub_folded = _fold_ascii(sub_clean)
    prompt_folded = _fold_ascii(prompt_clean).lower()
    prompt_compact = re.sub(r"[^a-z0-9]+", "", prompt_folded)
    handed_folded = _fold_ascii(" ".join(handed)).lower()
    handed_compact = re.sub(r"[^a-z0-9]+", "", handed_folded)
    prompt_foreign_entities = [
        ent
        for ent in _extract_entities(prompt_clean)
        if not _token_present_in_written(ent, handed_folded, handed_compact)
    ]

    faults: list[str] = []
    faults.extend(
        _rodeo_primary_subject_role_faults(
            prompt_clean,
            market_clean=market_clean,
            outcome_clean=outcome_clean,
            handed_folded=handed_folded,
            handed_compact=handed_compact,
            prompt_foreign_entities=prompt_foreign_entities,
        )
    )
    for source in handed:
        entity_groups = _extract_entity_groups(source)
        _, reasons = written_title_preserves_market_facts(source, prompt_clean)
        for reason in reasons:
            kind, _, detail = reason.partition(":")
            if (
                kind == "missing_name"
                and not prompt_foreign_entities
                and sub_folded
                and re.search(
                    rf"(?<![A-Za-z0-9]){re.escape(detail)}(?![A-Za-z0-9])",
                    sub_folded,
                    re.IGNORECASE,
                )
            ):
                detail_low = detail.lower()
                # Only let the second line complete a shortened multi-word entity
                # whose sibling token already appears in the primary statement.
                has_sibling_in_prompt = any(
                    len(group) > 1
                    and any(tok.lower() == detail_low for tok in group)
                    and any(
                        tok.lower() != detail_low
                        and _token_present_in_written(tok, prompt_folded, prompt_compact)
                        for tok in group
                    )
                    for group in entity_groups
                )
                if has_sibling_in_prompt:
                    continue
            if kind in {"missing_number", "missing_name"} and _half_point_covered_by_whole_number(
                detail, prompt_clean, source
            ):
                continue
            faults.append(f"not_grounded:{reason}")
    return sorted(set(faults))


def _coerce_dt_year(value: Any) -> Optional[str]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value) if 2000 <= value <= 2099 else None
    if isinstance(value, datetime):
        return str(value.year)
    if isinstance(value, str) and value.strip():
        match = _YEAR_RE.search(value)
        if match:
            return match.group(1)
    return None


def statement_market_faults(
    prompt: Any,
    *,
    market_name: str,
    outcome_name: str = "",
    resolution_date: Any = None,
    event_commence_time: Any = None,
    edition_year: Any = None,
    is_cumulative_date_ladder: bool = False,
    fact_texts: Sequence[str] = (),
) -> list[str]:
    """Check statement facts against its market/outcome inputs (#14919, 6:39 PM PT)."""
    if not isinstance(prompt, str) or not prompt.strip():
        return []
    prompt_clean = re.sub(r"\s+", " ", prompt.strip())
    source_text = " ".join(
        p for p in (market_name or "", outcome_name or "", *(str(f) for f in (fact_texts or ()))) if p
    ).strip()
    faults: list[str] = []

    # 1. Every year in the statement must come from the market, outcome, edition year, resolution date, or event date.
    allowed_years = set(_YEAR_RE.findall(source_text))
    for dt_val in (edition_year, resolution_date, event_commence_time):
        yr = _coerce_dt_year(dt_val)
        if yr is not None:
            allowed_years.add(yr)
    for year in _YEAR_RE.findall(prompt_clean):
        if year not in allowed_years:
            faults.append("invented_year")
            break

    # 2. No relative time phrases ("this season", "next game", "tonight", "this week").
    if _RELATIVE_TIME_RE.search(prompt_clean):
        faults.append("relative_time")

    # 3. A dated market (or dated outcome) keeps its calendar month + day in the statement.
    prompt_lower = prompt_clean.lower()
    for m_match in _CALENDAR_DATE_RE.finditer(source_text):
        month_tok = m_match.group(1).lower().rstrip(".")
        day_tok = str(int(m_match.group(2)))
        aliases = _MONTH_LOOKUP.get(month_tok, (month_tok,))
        if not any(
            re.search(rf"\b{re.escape(alias)}\.?\s+{day_tok}\b", prompt_lower)
            for alias in aliases
        ):
            faults.append("missing_market_date")
            break

    # 4. Rung words ("at least", "before", "by") and date-ladder prepositions stay honest.
    if _AT_LEAST_RUNG_RE.search(source_text) and not _AT_LEAST_IN_PROMPT_RE.search(prompt_clean):
        faults.append("missing_rung_word")
    elif _BEFORE_RUNG_RE.search(source_text) and not _BEFORE_RUNG_RE.search(prompt_clean):
        faults.append("missing_rung_word")
    elif (
        _BY_RUNG_RE.search(source_text)
        or (is_cumulative_date_ladder and _CALENDAR_DATE_RE.search(outcome_name or ""))
    ):
        if _ON_EXACT_DATE_RE.search(prompt_clean):
            faults.append("wrong_rung_preposition")
        elif not _BY_OR_BEFORE_PROMPT_RE.search(prompt_clean):
            faults.append("missing_rung_word")

    # 5. Do not invent "playoffs", "final", or "championship" absent from the market/outcome name.
    if _STAGE_PLAYOFFS_RE.search(prompt_clean) and not _STAGE_PLAYOFFS_RE.search(source_text):
        faults.append("invented_stage")
    elif _STAGE_FINAL_RE.search(prompt_clean) and not _STAGE_FINAL_RE.search(source_text):
        faults.append("invented_stage")
    elif (
        _STAGE_CHAMPIONSHIP_RE.search(_NAMED_TOURNAMENT_CHAMPIONSHIP_RE.sub(" ", prompt_clean))
        and not _CHAMPION_IN_MARKET_RE.search(source_text)
    ):
        faults.append("invented_stage")

    # 6. No invented clause of reason or consequence.
    for pat in _REASON_CONSEQUENCE_PATTERNS:
        m = pat.search(prompt_clean)
        if m and m.group(0).strip(" ,").lower() not in source_text.lower():
            faults.append("added_reason_or_consequence")
            break

    # 7. Nomination markets ("Oscar nominees...") must not be written as winning the award.
    if (
        _NOMINEE_MARKET_RE.search(market_name or "")
        and not _WINNER_MARKET_RE.search(market_name or "")
        and _WINNER_MARKET_RE.search(prompt_clean)
    ):
        faults.append("nominee_written_as_winner")

    # 8. Preserve order/narrowing words from the market name ("first", "again", "another", "only").
    seen_order_words: list[str] = []
    for raw_word in _ORDER_WORD_RE.findall(market_name or ""):
        low = raw_word.lower()
        if low not in seen_order_words:
            seen_order_words.append(low)
    for word in seen_order_words:
        if not re.search(rf"\b{re.escape(word)}\b", prompt_clean, re.I):
            faults.append("missing_order_word")
            break

    # 9. Preserve named version numbers or integer/v-prefixed narrowing brackets.
    # Symmetric with statement_faults: non-version decimals (e.g. "Over 3.5 goals")
    # stay exempt here so statements can express them without decimals ("at least 4 goals").
    required_version_or_bracketed: list[str] = []
    market_text = market_name or ""
    for pat in (
        _PAREN_NARROWING_INT_OR_V_RE,
        _SQUARE_BRACKET_INT_OR_V_RE,
        _MARKET_VERSION_WORD_RE,
        _MARKET_MODEL_VERSION_RE,
    ):
        for m in pat.finditer(market_text):
            tok = next((g for g in m.groups() if g), "")
            if tok and tok not in required_version_or_bracketed:
                required_version_or_bracketed.append(tok)
    for tok in required_version_or_bracketed:
        if tok.lower().startswith("v"):
            has_tok = bool(
                re.search(rf"\b{re.escape(tok)}\b", prompt_clean, re.I)
                or re.search(rf"(?<!\d){re.escape(tok[1:])}(?!\d)", prompt_clean)
            )
        else:
            has_tok = bool(re.search(rf"(?<!\d){re.escape(tok)}(?!\d)", prompt_clean))
        if not has_tok:
            faults.append("missing_version_or_bracketed_number")
            break

    # 10. Decimal-line markets (#14972): non-version fractional decimals in the market/outcome
    #     either require their whole-number equal in the statement (half-point lines counting
    #     whole things like Over 3.5 goals or a spread -> 4) or have no whole-number equal at
    #     all (measures like 4.5%, 1.5°C, 7.5 magnitude, $3.50, 4.25%) and must be refused.
    stripped_decimal_source = _VERSION_WORD_DECIMAL_RE.sub(" ", source_text)
    stripped_decimal_source = _MODEL_VERSION_DECIMAL_RE.sub(" ", stripped_decimal_source)
    stripped_decimal_source = _MARKET_MODEL_VERSION_RE.sub(" ", stripped_decimal_source)
    stripped_decimal_source = re.sub(r"\bv\d+\.\d+\b", " ", stripped_decimal_source, flags=re.I)
    has_spread_context = bool(_SPREAD_MARKER_RE.search(stripped_decimal_source))
    for dec_match in re.finditer(r"(?<![A-Za-z0-9.])(\d+\.\d+)", stripped_decimal_source):
        int_part, frac_part = dec_match.group(0).split(".", 1)
        if not frac_part or int(frac_part) == 0:
            continue
        if frac_part.rstrip("0") != "5":
            faults.append("unexpressible_decimal_line")
            break
        prefix_window = stripped_decimal_source[max(0, dec_match.start() - 12) : dec_match.start()]
        suffix_window = stripped_decimal_source[dec_match.end() : dec_match.end() + 28]
        nearby_window = stripped_decimal_source[
            max(0, dec_match.start() - 30) : dec_match.end() + 28
        ]
        if (
            re.search(r"[$£€]\s*$", prefix_window)
            or re.match(r"^[A-Za-z%°]", suffix_window)
            or _MEASURE_NEAR_DECIMAL_RE.search(nearby_window)
        ):
            faults.append("unexpressible_decimal_line")
            break
        is_whole_count = bool(
            _COUNT_UNIT_PREFIX_RE.search(prefix_window)
            or _SUFFIX_COUNT_UNIT_RE.match(suffix_window)
            or has_spread_context
        )
        if not is_whole_count:
            faults.append("unexpressible_decimal_line")
            break
        floor_n = int(int_part)
        ceil_n = floor_n + 1
        ctx_window = stripped_decimal_source[max(0, dec_match.start() - 25) : dec_match.end() + 10]
        allowed_whole = (
            (floor_n, ceil_n) if _UNDER_LINE_CONTEXT_RE.search(ctx_window) else (ceil_n,)
        )
        matched_whole = False
        for whole_n in allowed_whole:
            if re.search(rf"(?<!\d){whole_n}(?!\d)", prompt_clean):
                matched_whole = True
                break
            word = _WHOLE_NUMBER_WORDS.get(whole_n)
            if word and re.search(rf"\b{word}\b", prompt_clean, re.I):
                matched_whole = True
                break
        if not matched_whole:
            faults.append("missing_decimal_line_whole_number")
            break

    return faults


_MONTH_YEAR_RE = re.compile(
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\.?\s+(?:of\s+)?(?:19|20)\d{2}\b",
    re.I,
)
_QUARTER_YEAR_RE = re.compile(r"\bQ[1-4]\s+(?:19|20)\d{2}\b", re.I)
_ISO_DATE_RE = re.compile(r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b")
_CONTEXT_READING_YEAR_RE = re.compile(
    r"\b(?:in|as\s+of|from|during|through|since|for|by|winter\s+of|spring\s+of|summer\s+of|fall\s+of)\s+"
    r"(?:19\d{2}|20\d{2})(?:-\d{2})?\b|"
    r"\b(?:19\d{2}|20\d{2})(?:-\d{2})?\s+"
    r"(?:revenue|sales|total|reading|score|rate|users|players|hours|snowfall|average|edition)\b",
    re.I,
)
_CLAIM_ORDINAL_RE = re.compile(r"\b\d+(?:st|nd|rd|th)\b|#[1-9]\d*", re.I)
_CLAIM_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}(?:-\d{2})?\b")
_CLAIM_VERSION_RE = re.compile(
    rf"\b(?:{_VERSION_BEARING_NOUNS}|v|version|release|part)[\s-]*\d+(?:\.\d+)?\+?\b",
    re.I,
)
_BAND_BETWEEN_RE = re.compile(
    r"\bbetween\s+(?:\$|€|£)?\d[\d,]*(?:\.\d+)?(?:\s*(?:%|°[CF]?|percent|per\s+cent|billion|million|thousand|inches?|degrees?|goals?|points?|bps|basis\s+points?))?\s+and\s+(?:\$|€|£)?\d[\d,]*(?:\.\d+)?",
    re.I,
)
_BAND_FROM_TO_RE = re.compile(
    r"\bfrom\s+(?:\$|€|£)?\d[\d,]*(?:\.\d+)?(?:\s*(?:%|°[CF]?|percent|per\s+cent|billion|million|thousand|inches?|degrees?|goals?|points?))\s+(?:to|through)\s+(?:\$|€|£)?\d[\d,]*(?:\.\d+)?",
    re.I,
)
_BAND_HYPHEN_UNIT_RE = re.compile(
    r"\b\d[\d,]*(?:\.\d+)?\s*(?:-|–|to)\s*\d[\d,]*(?:\.\d+)?\s*"
    r"(?:%|percent(?:age)?|per\s+cent|dollars?|billion|million|inches?|degrees?|°[CF]?|goals?|points?|wins?|basis\s+points?|bps)\b",
    re.I,
)
_BAND_EXPLANATION_RE = re.compile(
    r"\b(?:targets?|ceiling|floor|threshold|cutoffs?|fresh|rotten|recession|"
    r"benchmarks?|consensus|average|typical|records?|median|normal|"
    r"advisory|warning|watch|alert|"
    r"caps?|tiers?|brackets?|qualif\w*|playoffs?|championship|medal|podium|"
    r"forecast\w*|estimate\w*|projection\w*|prior|previous|currently|stood|peaked|historical\w*|"
    r"signals?|triggers?|separates?)\b",
    re.I,
)
_GAME_OR_SPORT_EVENT_RE = re.compile(
    r"\b(?:touchdowns?|tds?|yards?|yds?|assists?|rebounds?|saves?|sacks?|home\s+runs?|"
    r"threes?|receptions?|shots?|innings?|quarters?|halves|overtime|ejected|fouls?|"
    r"strokes?|birdies?|eagles?|bogeys?|(?:under|over|even)\s+par|make\s+the\s+cut|"
    r"miss(?:es)?\s+the\s+cut|shoot\s+(?:under|over|below|above)\s+\d+|"
    r"(?:final|opening|first|second|third|fourth)\s+round|marathon|"
    r"red\s+cards?|yellow\s+cards?|players?\s+(?:score|scored|ejected|foul|rebound)|"
    r"cup\s+final|title\s+game|playoff\s+game|finish\s+\d+(?:\.\d+)?\s*(?:meters?|metres?|yards?)|"
    r"(?:under|over|in)\s+\d+(?:\.\d+)?\s+seconds?)\b",
    re.I,
)
_BARE_FINANCIAL_LEVEL_RE = re.compile(
    r"\b(?:close[ds]?|finish(?:es)?|settle[ds]?|trad(?:e[ds]?|ing)|lands?|reaches?|passes?|tops?|exceeds?|above|over|below|under|at\s+least|at\s+most|cut|cuts|hike|hikes)\s+"
    r"(?:at\s+or\s+)?(?:above|over|below|under|at\s+least|at\s+most|by)?\s*(?:\$|€|£)?\d[\d,]*(?:\.\d+)?(?!:\d)\b",
    re.I,
)
_BARE_LEVEL_CLAIM_SHAPE_RE = re.compile(
    r"\b(?:close[ds]?|settle[ds]?|trad(?:e[ds]?|ing))\s+"
    r"(?:at\s+or\s+)?(?:above|over|below|under|at\s+least|at\s+most|higher\s+than|lower\s+than)\s+"
    r"(?:\$|€|£)?\d[\d,]*(?:\.\d+)?(?!:\d)\b",
    re.I,
)
_BARE_FINISH_END_LEVEL_SHAPE_RE = re.compile(
    r"\b(?:finish(?:es|ed)?|end(?:s|ed)?)"
    r"(?:\s+(?:the\s+)?(?:day|week|month|quarter|year|season|session))?\s+"
    r"(?:at\s+or\s+)?(?:above|over|below|under|at\s+least|at\s+most|higher\s+than|lower\s+than)\s+"
    r"(?:\$|€|£)?\d[\d,]*(?:\.\d+)?(?!:\d)\b",
    re.I,
)
_RELATIVE_CALENDAR_ANCHOR_RE = re.compile(
    r"\b(?:(?:end|close|finish)\s+the\s+(?:day|week|month|quarter|year|session)|"
    r"(?:at|by|before|through|for)\s+(?:the\s+)?(?:year[\s-]?end|quarter[\s-]?end|month[\s-]?end|day[\s-]?end))\b",
    re.I,
)
_FINANCIAL_SUBJECT_CUE_RE = re.compile(
    r"\b(?:price|index|stock|share|shares|coin|bitcoin|btc|eth|gold|oil|rate|rates|interest|"
    r"yield|fed|central\s+bank|treasury|dow|nasdaq|s&p|sp500|cpi|inflation)\b|"
    r"\b(?:rates?\s+(?:cut|cuts|hike|hikes)|"
    r"(?:cut|cuts|hike|hikes)\s+(?:interest\s+|policy\s+|federal\s+funds\s+|benchmark\s+)?rates?|"
    r"(?:cut|cuts|hike|hikes)\s+by\s+\d+(?:\.\d+)?\s*(?:points?|pts|basis\s+points?|bps|%))\b",
    re.I,
)
_POINTS_RATE_OR_INDEX_RE = re.compile(
    r"\b\d[\d,]*(?:\.\d+)?\s+(?:points?|pts)\b",
    re.I,
)
_PRIOR_DATE_WORD_CUE_RE = re.compile(
    r"\b(?:last\s+(?:month|week|year|quarter|reading|print|report)|"
    r"previous\s+(?:month|week|year|quarter|reading|print)|prior\s+(?:month|week|year|reading))\b",
    re.I,
)
_EQUAL_READING_STATE_VERB_RE = re.compile(
    r"\b(?:was|were|stood\s+at|sat\s+at|held\s+at|printed|averaged|matched|equaled|settled\s+at|closed\s+at)\b",
    re.I,
)
_SPORTS_COUNT_CLAIM_RE = re.compile(
    r"\b(?:scores?|gets?|throws?|rushes?\s+for|records?|hits?|strikes?\s+out|passes?\s+for|makes?|shoots?)?\s*"
    r"(?:(?:at\s+least|at\s+most|over|above|under|below|between)\s+)?"
    r"\d+(?:\.\d+)?(?:\s*(?:\+|or\s+(?:more|fewer|less|higher|lower)))?\s+"
    r"(?:points?|pts|goals?|runs?|hits?|strikeouts?|touchdowns?|tds?|yards?|yds?|"
    r"assists?|rebounds?|saves?|sacks?|home\s+runs?|threes?|receptions?|shots?|"
    r"strokes?|birdies?|eagles?|pars?)\b",
    re.I,
)
_MEASURED_MONEY_RE = re.compile(
    r"(?:\$|€|£)\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:thousand|million|billion|trillion|k|m|b|t))?\b|"
    r"\b\d[\d,]*(?:\.\d+)?\s*(?:dollars?|cents?|euros?|pounds?)\b",
    re.I,
)
_MEASURED_RATE_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:basis\s+points?|bps|percent(?:age)?|per\s+cent)\b|\d+(?:\.\d+)?%",
    re.I,
)
_MEASURED_SCORE_RE = re.compile(
    r"\b(?:(?:rotten\s+tomatoes|metacritic|imdb|tomatometer|popcornmeter|metascore|"
    r"critics?|audience)\s+(?:score|rating|scores)|"
    r"scores?\s+(?:above|over|under|below|at\s+least|at\s+most|between)?\s*\d{1,3}\s+"
    r"(?:with\s+critics|audience\s+score|on\s+(?:rotten\s+tomatoes|metacritic|imdb))|"
    r"(?:tomatometer|popcornmeter|metascore|imdb)\b[^.]{0,45}?\b\d{1,3}|"
    r"\b(?:rating|scores?)\b[^.]{0,30}?\b\d{1,3}\s*(?:%|percent|with\s+critics|on\s+(?:rotten\s+tomatoes|metacritic|imdb))?)\b|"
    r"\b(?:above|over|under|below|at\s+least|at\s+most)\s+\d{1,3}\s+"
    r"(?:with\s+critics|audience\s+score|on\s+(?:rotten\s+tomatoes|metacritic|imdb))\b",
    re.I,
)
_MEASURED_UNIT_GROUPS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("length", re.compile(r"\b(?:inches?|inch|feet|ft|meters?|metres?|km|kilometers?|miles?)\b", re.I)),
    ("temp", re.compile(r"(?:°\s*[CF]?(?![A-Za-z])|\d+(?:\.\d+)?\s*[CF]\b|\bdegrees?(?:\s+(?:fahrenheit|celsius|f|c))?\b|\bfahrenheit\b|\bcelsius\b)", re.I)),
    ("speed", re.compile(r"\b(?:mph|km/h)\b", re.I)),
    ("power", re.compile(r"\b(?:gw|gigawatts?|mw|megawatts?)\b", re.I)),
    ("mass_vol", re.compile(r"\b(?:tons?|tonnes?|barrels?)\b", re.I)),
    ("users", re.compile(r"\b(?:subscribers?|followers?|users?|dau|players?|daily\s+players?|viewers?|downloads?)\b", re.I)),
    ("units", re.compile(r"\b(?:copies|units?)\b", re.I)),
    ("hours", re.compile(r"\bhours?\b", re.I)),
    ("people", re.compile(r"\b(?:people|astronauts?)\b", re.I)),
)
_MEASURED_QTY_PREFIX = (
    r"\b(?:\d[\d,]*(?:\.\d+)?|zero|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|fifteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\b"
    r"(?:\s*(?:\+|or\s+(?:more|fewer|less|higher|lower)))?"
    r"(?:\s+(?:hundred|thousand|million|billion|trillion))?"
    r"(?:\s+(?:reported|daily|monthly|annual|total))*"
)
_TEMP_QTY_RE = re.compile(
    r"\b\d[\d,]*(?:\.\d+)?(?:\s*°(?:\s*[CF])?(?![A-Za-z])|\s*[CF]\b|"
    r"\s+degrees?(?:\s+(?:fahrenheit|celsius|f|c))?\b)|"
    + _MEASURED_QTY_PREFIX
    + r"\s+degrees?(?:\s+(?:fahrenheit|celsius|f|c))?\b",
    re.I,
)
_MEASURED_QTY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (
        group_name,
        _TEMP_QTY_RE
        if group_name == "temp"
        else re.compile(_MEASURED_QTY_PREFIX + r"\s+" + unit_pat.pattern, re.I),
    )
    for group_name, unit_pat in _MEASURED_UNIT_GROUPS
)
_MEASURED_UNIT_MATCHERS: dict[str, re.Pattern[str]] = {
    "money": re.compile(
        r"\$|€|£|\b(?:dollars?|cents?|euros?|pounds?|usd|eur|gbp)\b",
        re.I,
    ),
    "rate": re.compile(r"%|basis\s+points?|bps|percent(?:age)?|per\s+cent|points?|pts|rate|rates", re.I),
    "level": re.compile(
        r"\$|€|£|\b(?:dollars?|euros?|pounds?|usd|eur|gbp|yen|points?|pts|%|percent|bps|level|levels|price|prices|index|"
        r"close|closes|closed|closing|settle|settles|settled|trade|trades|traded|trading|sat|stood|reading)\b",
        re.I,
    ),
    "score": re.compile(
        r"\b(?:score|scored|scores|rating|ratings|points?|pts|%|percent|critics?|audience|"
        r"tomatometer|popcornmeter|metascore|imdb|rotten\s+tomatoes)\b",
        re.I,
    ),
    **dict(_MEASURED_UNIT_GROUPS),
}
_CONTEXT_SETTLEMENT_BOILERPLATE_RE = re.compile(
    r"(?:^\s*(?:(?:this|it|the\s+market|the\s+answer)\s+)?(?:settles|resolves|expires|is\s+decided|is\s+known|counts)\b|"
    r"^\s*(?:(?:this|it|the\s+market|the\s+answer|totals?|snowfall|temperatures?|prices?|scores?)\s+)?"
    r"(?:has|have|must|needs?)\s+to\s+(?:be|land|fall|stay|finish|end|close|settle)\b|"
    r"\bfor\s+(?:this|yes|no)\s+to\s+(?:count|come\s+true|win)\b|"
    r"\bcounts?\s+(?:for|as)\s+yes\b|"
    r"\blands?\s+in\s+(?:this|that|the)\s+range\b|"
    r"\bhas\s+to\s+be\s+(?:above|below|under|over|at\s+least|between)\b)",
    re.I,
)
_EXTENDED_NUMBER_WORDS_RE = re.compile(
    r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
    r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|"
    r"sixty|seventy|eighty|ninety|hundred|million|billion)\b",
    re.I,
)
_SCALED_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9.])(\d[\d,]*(?:\.\d+)?)(?:\s*(thousand|million|billion|trillion|k|m|b|t)\b)?",
    re.I,
)
_SCALE_MULTIPLIERS: dict[str, float] = {
    "k": 1_000.0,
    "thousand": 1_000.0,
    "m": 1_000_000.0,
    "million": 1_000_000.0,
    "b": 1_000_000_000.0,
    "billion": 1_000_000_000.0,
    "t": 1_000_000_000_000.0,
    "trillion": 1_000_000_000_000.0,
}


def _is_game_card_claim(text: str) -> bool:
    s = str(text or "")
    if _FINANCIAL_SUBJECT_CUE_RE.search(s):
        return False
    return bool(_GAME_OR_SPORT_EVENT_RE.search(s) or re.search(r"\b(?:beats?\s+the|against\s+the)\b", s, re.I))


def _scrub_claim_non_measurements(text: str) -> str:
    cleaned = _CALENDAR_DATE_RE.sub(" ", str(text or ""))
    if _is_game_card_claim(text) or not _FINANCIAL_SUBJECT_CUE_RE.search(cleaned):
        # Remove sports counts ("points" etc.) ONLY when not a financial/rate/index card.
        if not _FINANCIAL_SUBJECT_CUE_RE.search(str(text or "")):
            cleaned = _SPORTS_COUNT_CLAIM_RE.sub(" ", cleaned)
    cleaned = _CLAIM_YEAR_RE.sub(" ", cleaned)
    cleaned = _CLAIM_ORDINAL_RE.sub(" ", cleaned)
    cleaned = _CLAIM_VERSION_RE.sub(" ", cleaned)
    return cleaned


def _extract_scaled_numbers(text: str) -> set[float]:
    values: set[float] = set()
    for match in _SCALED_NUMBER_RE.finditer(text):
        raw_num = match.group(1).replace(",", "")
        try:
            num = float(raw_num)
        except ValueError:
            continue
        suffix = (match.group(2) or "").lower()
        values.add(num * _SCALE_MULTIPLIERS.get(suffix, 1.0))
    return values


def _required_measurement_families(claim_texts: Sequence[str]) -> list[str]:
    needed: list[str] = []
    combined_raw = " ".join(str(r or "") for r in claim_texts)
    is_game_card = _is_game_card_claim(combined_raw)
    is_financial = bool(_FINANCIAL_SUBJECT_CUE_RE.search(combined_raw))
    for raw in claim_texts:
        scrubbed = _scrub_claim_non_measurements(raw)
        if not scrubbed.strip():
            continue
        if _MEASURED_MONEY_RE.search(scrubbed) and "money" not in needed:
            needed.append("money")
        if (
            _MEASURED_RATE_RE.search(scrubbed)
            or (is_financial and re.search(r"\b(?:rate|rates|cut|cuts|hike|hikes)\b", raw, re.I) and _POINTS_RATE_OR_INDEX_RE.search(scrubbed))
        ) and "rate" not in needed:
            needed.append("rate")
        has_calendar_anchor = bool(
            _CALENDAR_DATE_RE.search(raw)
            or _MONTH_YEAR_RE.search(raw)
            or _QUARTER_YEAR_RE.search(raw)
            or _RELATIVE_CALENDAR_ANCHOR_RE.search(raw)
        )
        if (
            (
                (is_financial and (_BARE_FINANCIAL_LEVEL_RE.search(scrubbed) or _POINTS_RATE_OR_INDEX_RE.search(scrubbed)))
                or (not is_game_card and _BARE_LEVEL_CLAIM_SHAPE_RE.search(scrubbed))
                or (not is_game_card and (is_financial or has_calendar_anchor) and _BARE_FINISH_END_LEVEL_SHAPE_RE.search(raw))
            )
            and "money" not in needed
            and "rate" not in needed
        ) and "level" not in needed:
            needed.append("level")
        if _MEASURED_SCORE_RE.search(scrubbed) and "score" not in needed:
            needed.append("score")
        for group_name, qty_pat in _MEASURED_QTY_PATTERNS:
            if is_game_card and group_name in ("users", "people", "length"):
                continue
            if qty_pat.search(scrubbed) and group_name not in needed:
                needed.append(group_name)
    return needed


def _claim_measured_numbers(claim_texts: Sequence[str]) -> set[float]:
    nums: set[float] = set()
    for raw in claim_texts:
        scrubbed = _scrub_claim_non_measurements(raw)
        nums.update(_extract_scaled_numbers(scrubbed))
    return nums


def _is_band_claim(claim_texts: Sequence[str]) -> bool:
    for raw in claim_texts:
        txt = str(raw or "")
        if (
            _BAND_BETWEEN_RE.search(txt)
            or _BAND_FROM_TO_RE.search(txt)
            or _BAND_HYPHEN_UNIT_RE.search(txt)
        ):
            return True
    return False


def _context_has_reading_unit_and_date(
    context_text: str,
    families: Sequence[str],
    claim_numbers: set[float] | None = None,
    claim_texts: Sequence[str] = (),
) -> bool:
    own_numbers = claim_numbers or set()
    claim_joined = " ".join(str(c or "") for c in claim_texts)
    claim_cal_dates = {
        m.group(0).casefold()
        for pat in (_CALENDAR_DATE_RE, _MONTH_YEAR_RE, _QUARTER_YEAR_RE, _ISO_DATE_RE)
        for m in pat.finditer(claim_joined)
    }
    for sent in _split_sub_sentences(context_text):
        if _CONTEXT_SETTLEMENT_BOILERPLATE_RE.search(sent):
            continue
        sent_explicit_dates = [
            m.group(0).casefold()
            for pat in (_CALENDAR_DATE_RE, _MONTH_YEAR_RE, _QUARTER_YEAR_RE, _ISO_DATE_RE)
            for m in pat.finditer(sent)
        ]
        has_date = bool(
            sent_explicit_dates
            or _CONTEXT_READING_YEAR_RE.search(sent)
            or _PRIOR_DATE_WORD_CUE_RE.search(sent)
        )
        if not has_date:
            continue
        s_clean = _CALENDAR_DATE_RE.sub(" ", sent)
        s_clean = _QUARTER_YEAR_RE.sub(" ", s_clean)
        s_clean = _ISO_DATE_RE.sub(" ", s_clean)
        s_clean = _CLAIM_YEAR_RE.sub(" ", s_clean)
        s_clean = _CLAIM_ORDINAL_RE.sub(" ", s_clean)
        reading_nums = _extract_scaled_numbers(s_clean)
        if not reading_nums:
            continue
        has_different_num = any(val not in own_numbers for val in reading_nums)
        # Accept an equal digit reading ONLY when it states an actual reading ("was 3%") with its own
        # non-target date (never a bare restatement like "crossed $100,000 three times last year").
        sent_has_non_target_date = any(d not in claim_cal_dates for d in sent_explicit_dates) or bool(
            _PRIOR_DATE_WORD_CUE_RE.search(sent)
        )
        has_equal_dated_reading = bool(
            not has_different_num
            and sent_has_non_target_date
            and _EQUAL_READING_STATE_VERB_RE.search(sent)
        )
        if not (has_different_num or has_equal_dated_reading):
            continue
        if any(_MEASURED_UNIT_MATCHERS[fam].search(sent) for fam in families):
            return True
    return False


def _context_explains_band_endpoints(context_text: str) -> bool:
    for sent in _split_sub_sentences(context_text):
        if _CONTEXT_SETTLEMENT_BOILERPLATE_RE.search(sent):
            continue
        words = sent.split()
        if len(words) >= 5 and _BAND_EXPLANATION_RE.search(sent):
            return True
    return False


def writer_context_requirement_faults(
    prompt: Any,
    context: Any = "",
    *,
    extra_claim_texts: Sequence[str] = (),
) -> list[str]:
    """Enforce Call 397 (#15676) measured-number and band context rules on newly written cards."""
    claims = [str(prompt or "").strip(), *(str(t or "").strip() for t in extra_claim_texts)]
    claims = [c for c in claims if c]
    if not claims:
        return []
    ctx = re.sub(r"\s+", " ", str(context or "").strip())
    if _is_band_claim(claims):
        return [] if (ctx and _context_explains_band_endpoints(ctx)) else ["missing_band_context"]
    needed_families = _required_measurement_families(claims)
    if needed_families:
        own_numbers = _claim_measured_numbers(claims)
        return (
            []
            if (ctx and _context_has_reading_unit_and_date(ctx, needed_families, own_numbers, claims))
            else ["missing_measured_context"]
        )
    return []


def resolve_card_cluster(
    card: Any = None,
    market: Any = None,
    *,
    market_id: int | None = None,
    card_id: int | None = None,
) -> str:
    """Opaque cluster key for Call 384 dealing: event > market group > market."""

    def _get(obj: Any, key: str) -> Any:
        if obj is None:
            return None
        if isinstance(obj, Mapping):
            return obj.get(key)
        return getattr(obj, key, None)

    ev_id = _get(card, "event_id")
    if ev_id is None:
        ev_id = _get(market, "event_id")
    if ev_id is not None:
        return f"event:{int(ev_id)}"

    group_id = _get(market, "group_id")
    if group_id is None:
        group_id = _get(card, "group_id")
    if group_id is not None and str(group_id).strip():
        return f"group:{str(group_id).strip()}"

    mid = market_id if market_id is not None else _get(card, "market_id")
    if mid is None:
        mid = _get(market, "id")
    if mid is not None:
        return f"market:{int(mid)}"

    cid = card_id if card_id is not None else _get(card, "id")
    return f"card:{cid}" if cid is not None else ""


def _deal_card_fields(item: Any) -> tuple[str, str]:
    if isinstance(item, Mapping):
        clu = item.get("cluster")
        if clu is None or str(clu).strip() == "":
            clu = item.get("market_id")
        if clu is None or str(clu).strip() == "":
            clu = item.get("id")
        return str(clu or ""), str(item.get("topic") or "")
    return str(item[1]), str(item[2])


def _spread_take(
    pool: list[_T],
    chosen: list[_T],
    seen: set[str],
    topics: Counter[str],
    recent: set[str],
    size: int,
) -> None:
    for level in (1, 2, 3, 4):
        i = 0
        while len(chosen) < size and i < len(pool):
            clu, topic = _deal_card_fields(pool[i])
            if level == 1:
                ok = clu not in seen and clu not in recent and topics[topic] < SPREAD_DEAL_TOPIC_CAP
            elif level == 2:
                ok = clu not in seen and topics[topic] < SPREAD_DEAL_TOPIC_CAP
            elif level == 3:
                ok = clu not in seen
            else:
                ok = True
            if ok:
                chosen.append(pool.pop(i))
                seen.add(clu)
                topics[topic] += 1
            else:
                i += 1
        if len(chosen) == size or not pool:
            return


def spread_deal(first: Sequence[_T], rest: Sequence[_T] = ()) -> list[_T]:
    """Deal ``first`` before ``rest`` in blocks of 10 with cluster/topic spread (Call 384)."""
    a, b, out = list(first), list(rest), []
    while a or b:
        chosen: list[_T] = []
        seen: set[str] = set()
        topics: Counter[str] = Counter()
        recent = {_deal_card_fields(c)[0] for c in out[-SPREAD_DEAL_NEAR:]}
        size = min(SPREAD_DEAL_BLOCK, len(a) + len(b))
        _spread_take(a, chosen, seen, topics, recent, size)
        if len(chosen) < size:
            _spread_take(b, chosen, seen, topics, recent, size)
        out.extend(chosen)
    return out
