"""Uncovered-family container proposer (Decision 386: A, #12221 Item 10).

Discovers uncovered prediction-market families using ``grouping_families`` plus
frame/stem fallback clustering, ranks by interest, breadth and visual diversity,
and emits preview Kit pages plus a refusal audit.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Any, Iterable, Mapping, Sequence

from app.utils.discover_fun_scout import _SCOUT_NON_FUN_HARM_RE
from app.utils.discover_fun_tags import check_fun_taste_guard
from app.utils.grouping_families import (
    Atom,
    Family,
    build_families,
    uncovered_families,
)
from app.utils.kit_container_page_builder import (
    _parse_iso_dt,
    is_settled_market,
    propose_container_page_for_family,
    resolve_kicker,
)
from app.utils.market_interestingness import score_market_interestingness
from app.utils.market_shape import classify_market_shape
from app.utils.question_template_miner import (
    extract_question_shape,
    filter_podium_bundling,
    mine_question_shapes,
    podium_contest_and_place,
    split_podium_contests,
)

_QUESTION_STARTERS = frozenset({
    "will", "who", "what", "which", "when", "where", "why", "how",
    "does", "do", "did", "is", "are", "was", "were", "can", "could",
    "would", "should", "has", "have", "had",
})

_NON_ENTITY_PROPER = frozenset({
    "the", "a", "an", "another", "next", "before", "after", "by", "in", "on", "at",
    "from", "with", "during", "through", "into", "over", "under", "between", "end",
    "more", "than", "above", "below", "high", "low", "first", "second", "third", "last",
    "new", "top", "best", "big", "major", "any", "all", "yes", "no", "up", "down",
    "highest", "lowest", "largest", "biggest", "smallest", "most", "fewest",
    "longest", "shortest", "fastest", "slowest", "which", "where", "sectors",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "jan", "feb", "mar", "apr",
    "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
    "rotten", "tomatoes", "tomatometer", "metacritic", "arena", "leaderboard",
    "score", "price", "market", "model", "nominees", "winner", "beige", "book",
    "keynote", "act", "popular", "vote", "initiative", "series", "season",
    "edition", "final", "open", "total", "average", "rate", "rates", "index",
    "conditions", "week", "pure", "sales", "streams", "units", "equivalent",
})

_GENERIC_SINGLE_NOUNS = frozenset({
    "united", "states", "president", "world", "national", "global", "international",
    "year", "month", "week", "day", "company", "companies", "people", "person",
    "movie", "film", "song", "album", "game", "cup", "league", "award", "awards",
    "federal", "public", "government", "report", "market", "humanity",
    "highest", "lowest", "largest", "biggest", "smallest", "most", "fewest",
    "longest", "shortest", "fastest", "slowest", "sectors",
})

_ACRONYM_ENTITY_SKIP = frozenset({
    "IPO", "GDP", "CPI", "API", "CEO", "CFO", "USA", "USD", "ETF", "GPT", "ET", "PT", "UTC",
})

_LOCATION_PREPS = frozenset({"in", "at", "from", "near", "across"})

_HYPHEN_PAIR_SKIP = frozenset({
    "pre", "sub", "anti", "non", "multi", "semi", "co", "re", "ex", "pro",
    "mid", "all", "self", "full", "half", "well", "term", "year", "sci", "tech",
})

_STEM_STOPWORDS = frozenset({
    "will", "the", "a", "an", "be", "in", "on", "of", "to", "for", "by", "or",
    "and", "before", "after", "at", "from", "with", "what", "who", "which",
    "above", "below", "over", "under", "between", "end", "more", "than",
    "yes", "no", "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
    "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
    "another", "next", "during", "through", "least", "most", "other", "another",
    "its", "his", "her", "their", "our", "say", "make", "close", "get", "hit",
    "have", "has", "take", "keep", "hold", "score", "scores", "at", "into",
})


def _canonical_entity_pair(tokens: Sequence[str]) -> tuple[str, str]:
    clean_words = [w for w in tokens if w]
    norm_tokens = [re.sub(r"[^a-z0-9]", "", w.lower()) for w in clean_words]
    while len(norm_tokens) > 1 and norm_tokens[0] in {"the", "a", "an"}:
        norm_tokens.pop(0)
    canon = "_".join(t for t in norm_tokens if t)
    label = " ".join(clean_words[:4])
    return canon, label


def _passes_scout_taste_and_harm(title: str | None, description: str | None = None) -> bool:
    """Reuse the fun scout's taste and severe-harm guards verbatim (Condition 1 / #13696)."""
    ok, _ = check_fun_taste_guard(title, description)
    if not ok:
        return False
    combined = " ".join(part for part in (title or "", description or "") if part).strip()
    if combined and _SCOUT_NON_FUN_HARM_RE.search(combined):
        return False
    return True


def normalize_market_record(row: Any) -> dict[str, Any]:
    """Normalize a FuturesMarket ORM object or API dict into proposer format."""
    if isinstance(row, Mapping):
        data = dict(row)
    else:
        meta = getattr(row, "market_metadata", None) or {}
        outcomes_raw = getattr(row, "outcomes", None) or []
        outcomes = [
            {
                "id": getattr(o, "id", None),
                "name": getattr(o, "name", ""),
                "current_probability": (
                    float(o.current_probability)
                    if getattr(o, "current_probability", None) is not None
                    else None
                ),
                "is_winner": getattr(o, "is_winner", None),
                "resolution_source": getattr(o, "resolution_source", None),
                "last_updated": o.last_updated.isoformat() if hasattr(getattr(o, "last_updated", None), "isoformat") else getattr(o, "last_updated", None),
                "probability_change_24h": getattr(o, "probability_change_24h", None),
            }
            for o in outcomes_raw
        ]
        data = {
            "id": getattr(row, "id", None),
            "source": getattr(row, "source", "") or "",
            "external_id": getattr(row, "external_id", "") or "",
            "event_id": getattr(row, "event_id", None),
            "market_type": getattr(row, "market_type", None),
            "canonical_market_key": getattr(row, "canonical_market_key", None),
            "commence_time": getattr(row, "commence_time", None),
            "expiration_time": getattr(row, "expiration_time", None),
            "group_id": getattr(row, "group_id", None),
            "name": getattr(row, "name", "") or "",
            "description": getattr(row, "description", None),
            "event_title": meta.get("event_title") if isinstance(meta, Mapping) else None,
            "category": getattr(row, "category", None),
            "llm_sport_category": getattr(row, "llm_sport_category", None),
            "resolution_date": getattr(row, "resolution_date", None),
            "created_at": getattr(row, "created_at", None),
            "status": getattr(row, "status", "open") or "open",
            "settled_at": getattr(row, "settled_at", None),
            "mutually_exclusive": getattr(row, "mutually_exclusive", True),
            "volume_24h": getattr(row, "volume_24h", None),
            "max_movement_24h": getattr(row, "max_movement_24h", None),
            "market_metadata": meta,
            "outcomes": outcomes,
        }

    meta = data.get("market_metadata")
    if isinstance(meta, Mapping) and not data.get("frame"):
        llm_block = meta.get("discover_llm")
        if isinstance(llm_block, Mapping) and isinstance(llm_block.get("frame"), Mapping):
            data["frame"] = dict(llm_block["frame"])

    # Normalize public futures API shapes (`top_outcomes`, `probability`, `movement`, `source_count`)
    if not data.get("outcomes") and isinstance(data.get("top_outcomes"), Sequence):
        mapped_outcomes: list[dict[str, Any]] = []
        for outcome in data["top_outcomes"]:
            if not isinstance(outcome, Mapping):
                continue
            prob = outcome.get("current_probability")
            if prob is None:
                prob = outcome.get("probability")
            move = outcome.get("probability_change_24h")
            if move is None:
                move = outcome.get("movement")
            mapped_outcomes.append({
                "id": outcome.get("id"),
                "name": str(outcome.get("name") or ""),
                "current_probability": float(prob) if prob is not None else None,
                "is_winner": outcome.get("is_winner"),
                "resolution_source": outcome.get("resolution_source"),
                "last_updated": outcome.get("last_updated"),
                "probability_change_24h": float(move) if move is not None else None,
            })
        if mapped_outcomes:
            data["outcomes"] = mapped_outcomes

    if data.get("sources_count") is None and data.get("source_count") is not None:
        try:
            data["sources_count"] = int(data["source_count"])
        except (TypeError, ValueError):
            # Ignore non-numeric source_count metadata when normalizing preview payloads.
            data["sources_count"] = None

    if data.get("max_movement_24h") is None and isinstance(data.get("outcomes"), Sequence):
        moves = [
            abs(float(o["probability_change_24h"]))
            for o in data["outcomes"]
            if isinstance(o, Mapping) and o.get("probability_change_24h") is not None
        ]
        if moves:
            data["max_movement_24h"] = max(moves)

    return data


@dataclass(frozen=True)
class QuestionKindSpec:
    """Declarative specification for a cross-event question-kind collection."""

    kind: str
    slug: str
    title: str
    kicker: str
    include_re: re.Pattern[str]
    exclude_re: re.Pattern[str] | None = None
    matcher: Any = None
    allow_single_event: bool = False


_DELAY_VERB_RE = re.compile(
    r"\b(?:delay(?:ed|s)?|postpon(?:ed|e|es)|pushed\s+back)\b",
    re.IGNORECASE,
)
_RELEASE_PRODUCT_RE = re.compile(
    r"\b(?:release|launch|debut|premiere|rollout|memoir|book|novel|album|track|single|"
    r"movie|film|sequel|episode|season\s+\d+|(?:tv|new|next|anime)\s+(?:show|series|season)|"
    r"(?:video|new|upcoming|indie|pc|console|mobile)\s+game|gta|zelda|hollow\s+knight|batman|dune|avengers|"
    r"dlc|console|playstation|xbox|nintendo|switch|iphone|ipad|mac|pixel|phone|device|"
    r"hardware|software|app|update|patch|model|robotaxi|starship(?:\s+flight(?:\s+\d+)?)?|rocket|mission)\b",
    re.IGNORECASE,
)
_RELEASE_NON_MEDIA_RE = re.compile(
    r"\b(?:trial|court|decision|ruling|verdict|hearing|bankruptcy|indictment|lawsuit|"
    r"spending\s+bill|budget|government|shutdown|deadline|rate\s+cut|interest\s+rate|"
    r"tariff|senate|congress|parliament|fed|federal\s+reserve|central\s+bank|"
    r"weather|rain|lightning|commercial\s+flight|airline\s+flight|train|election|primary|vote|voting|ceasefire|treaty|sanction|"
    r"halftime|super\s+bowl|world\s+series|stanley\s+cup|nfl|nba|mlb|nhl|mls|ncaa|wnba)\b|"
    r"\b[a-z]+-[a-z]+\s+(?:game|match)\b",
    re.IGNORECASE,
)
_RELEASE_MEDIA_CATEGORIES = frozenset({
    "tech", "entertainment", "movies", "movie", "tv", "music", "gaming", "culture", "pop_culture", "science",
})
_RELEASE_SPORTS_CATEGORIES = frozenset({
    "sports", "basketball", "football", "baseball", "hockey", "soccer", "tennis", "golf",
    "mma", "boxing", "racing", "motorsport", "f1", "olympics", "cricket", "nfl", "nba",
    "mlb", "nhl", "mls", "ncaa", "wnba", "game_prop",
})

_CHAMPION_COMPETITIONS = (
    r"super\s+bowl(?:\s+[lxvi0-9]+)?|world\s+series|stanley\s+cup(?:\s+finals?)?|nba\s+finals?|"
    r"uefa\s+champions\s+league(?:\s+finals?)?|champions\s+league(?:\s+finals?)?|premier\s+league|"
    r"epl|mls\s+cup|fifa\s+world\s+cup|world\s+cup(?:\s+finals?)?|"
    r"college\s+football\s+playoff(?:\s+national\s+championship)?|ncaa\s+tournament|"
    r"(?:nba|nfl|mlb|nhl|mls|wnba|epl|ncaa)\s+(?:championship|title)|la\s+liga|serie\s+a|bundesliga|national\s+championship"
)
_CHAMPION_ABBRS = r"nba|nfl|mlb|nhl|mls|wnba|epl|ncaa|uefa"
_CHAMPION_WHOLE_RE = re.compile(
    rf"^(?:(?:{_CHAMPION_ABBRS})\s*:\s*)?(?:20\d{{2}}(?:[-/]\d{{2,4}})?\s+)?"
    rf"(?:{_CHAMPION_COMPETITIONS}|{_CHAMPION_ABBRS})(?:\s*:\s*|\s+)"
    rf"(?:20\d{{2}}(?:[-/]\d{{2,4}})?\s+)?(?:champions?|winners?)"
    rf"(?:\s+(?:in\s+)?20\d{{2}}(?:[-/]\d{{2,4}})?)?\s*\??$",
    re.IGNORECASE,
)
_CHAMPION_WIN_RE = re.compile(
    rf"^(?:(?:{_CHAMPION_COMPETITIONS}|{_CHAMPION_ABBRS})\s*:\s*)?"
    rf"(?:who\s+will\s+win|which\s+(?:team|club|country|nation|school|college|side)\s+will\s+win|"
    rf"will\s+(?:(?!\bif\b|\bwhen\b).)+?\s+win|(?:[a-z0-9'.&-]+\s+){{1,4}}to\s+win|winner\s+of)\s+"
    rf"(?:the\s+)?(?:20\d{{2}}(?:[-/]\d{{2,4}})?\s+)?(?:{_CHAMPION_COMPETITIONS})"
    rf"(?:\s+(?:national\s+championship|championship|finals?|title))?"
    rf"(?:\s+(?:this\s+(?:season|year)|in\s+20\d{{2}}))?\s*\??$",
    re.IGNORECASE,
)
_CHAMPION_EXCLUDE_RE = re.compile(
    r"\b(?:matchup|conference\s+to\s+win|seeded|seed|bracket|goalscorer|top\s+(?:goal)?scorer|golden\s+boot)\b",
    re.IGNORECASE,
)

_AWARD_SHOWS = r"oscars?|academy\s+awards?|grammys?|emmys?|golden\s+globes?|tony\s+awards?|tonys?|baftas?"
_AWARD_CATEGORIES = (
    r"best\s+(?:motion\s+picture|television\s+series)(?:\s*[-–—]\s*[a-z][a-z\s]{1,30})?|"
    r"best\s+(?:picture|actor|actress|director|supporting\s+actor|supporting\s+actress|"
    r"animated\s+feature|original\s+screenplay|adapted\s+screenplay|original\s+score|"
    r"original\s+song|musical|play|new\s+artist|comedy(?:\s+series)?|drama(?:\s+series)?|"
    r"limited\s+series|revival)|"
    r"outstanding\s+[a-z0-9][a-z0-9\s-]{2,45}|"
    r"album\s+of\s+the\s+year|song\s+of\s+the\s+year|record\s+of\s+the\s+year"
)
_AWARD_WHOLE_SHOW_CAT_RE = re.compile(
    rf"^(?:{_AWARD_SHOWS})(?:\s+20\d{{2}})?\s*(?::\s*|\s+)(?:{_AWARD_CATEGORIES})\s+winners?"
    rf"(?:\s+(?:in\s+)?20\d{{2}})?\s*\??$",
    re.IGNORECASE,
)
_AWARD_WHOLE_WINNER_FIRST_RE = re.compile(
    rf"^(?:{_AWARD_SHOWS})(?:\s+20\d{{2}})?\s+winners?\s*:\s*(?:{_AWARD_CATEGORIES})(?:\s*\([^)]+\))?\s*\??$",
    re.IGNORECASE,
)
_AWARD_WIN_QUESTION_RE = re.compile(
    rf"^(?:(?:{_AWARD_SHOWS})(?:\s+20\d{{2}})?\s*:\s*)?"
    rf"(?:who\s+will\s+win|which\s+.+?\s+will\s+win|will\s+(?:(?!\bif\b|\bwhen\b).)+?\s+win|winner\s+of)\s+"
    rf"(?:an?\s+|the\s+)?(?:\d{{4}}\s+)?"
    rf"(?:(?:{_AWARD_CATEGORIES})(?:\s+(?:at|for)\s+(?:the\s+)?(?:\d{{4}}\s+)?(?:{_AWARD_SHOWS}))?|"
    rf"(?:{_AWARD_SHOWS})(?:\s+(?:for|in)\s+(?:the\s+)?(?:{_AWARD_CATEGORIES}))?)"
    rf"(?:\s+(?:in\s+20\d{{2}}|this\s+year))?\s*\??$",
    re.IGNORECASE,
)
_AWARD_EXCLUDE_RE = re.compile(
    r"\b(?:best\s+casting|nomination|nominations|nominees?)\b",
    re.IGNORECASE,
)


def _strip_subordinate_condition(title: str) -> str:
    """Return main clause by dropping trailing 'if ...' / 'when ...' conditions."""
    cleaned = " ".join(title.strip().split())
    cleaned = re.split(r"\s+(?:if|when)\b", cleaned, maxsplit=1, flags=re.IGNORECASE)[0].strip()
    return cleaned


def _matches_release_delay(title: str, market: Mapping[str, Any]) -> bool:
    if not _DELAY_VERB_RE.search(title):
        return False
    cat_tokens = {
        tok
        for k in ("category", "llm_sport_category")
        for tok in re.findall(r"[a-z0-9_]+", str(market.get(k) or "").strip().lower())
        if tok
    }
    if cat_tokens & _RELEASE_SPORTS_CATEGORIES:
        return False
    if _RELEASE_NON_MEDIA_RE.search(title):
        return False
    if _RELEASE_PRODUCT_RE.search(title):
        return True
    return bool(cat_tokens & _RELEASE_MEDIA_CATEGORIES)


def _matches_league_champions(title: str, _market: Mapping[str, Any]) -> bool:
    main_clause = _strip_subordinate_condition(title)
    if not main_clause or _CHAMPION_EXCLUDE_RE.search(main_clause):
        return False
    return bool(_CHAMPION_WHOLE_RE.match(main_clause) or _CHAMPION_WIN_RE.match(main_clause))


_AI_MATH_PROBLEM_RE = re.compile(
    r"\b(?:millennium\s+(?:prize|solutions?)|riemann\s+hypothesis|p\s*(?:vs\.?|versus)\s*np|"
    r"navier[\s-]+stokes|yang[\s-]+mills|hodge\s+conjecture|birch\s+and\s+swinnerton[\s-]+dyer|"
    r"collatz|goldbach|twin\s+prime|erd[oő]s|open\s+math(?:ematical)?\s+problem|"
    r"math(?:ematical)?\s+conjecture)\b",
    re.IGNORECASE,
)
_AI_MATH_WITHOUT_RE = re.compile(
    r"\b(?:without|excluding|no|not|rather\s+than|instead\s+of)\s+(?:an?\s+|using\s+)?(?:ai|artificial\s+intelligence)\b",
    re.IGNORECASE,
)
_AI_MATH_SOLVER_ORG = (
    r"(?:an?\s+)?(?:ai(?:\s+labs?)?|artificial\s+intelligence(?:\s+labs?)?|anthropic|openai|deepmind|google(?:\s+deepmind)?)"
)
_AI_SOLVING_SHAPE_RE = re.compile(
    rf"(?:^(?:will|can|could|would|does)\s+(?:an?\s+)?(?:ai|artificial\s+intelligence)"
    rf"(?:\s+(?:system|model|agent|tool|lab))?\s+(?:prove|solve|resolve|find\s+a\s+proof|announce)\b"
    rf"|\b(?:proven|solved|resolved)\b[^?!]{{0,45}}\bby\s+(?:an?\s+)?(?:ai|artificial\s+intelligence)\b"
    rf"|\b(?:use[sd]?|using)\s+(?:an?\s+)?(?:ai|artificial\s+intelligence)\s+to\s+(?:prove|solve|resolve)\b"
    rf"|\bai[- ](?:generated|assisted|discovered|authored)\s+proof\b"
    rf"|\b{_AI_MATH_SOLVER_ORG}\s+(?:announces?|solves?|proves?|resolves?|will\s+(?:announce|solve|prove|resolve))\b"
    rf"|\bmillennium\s+solutions?\s+will\s+ai\s+labs?\s+announce\b"
    rf"|\b(?:an\s+)?ai\s+lab\s+(?:announces?\s+solved|to\s+solve)\b)",
    re.IGNORECASE,
)
_AI_MATH_EXCLUDE_RE = re.compile(
    r"\b(?:homework|sat|act|exam|quiz|grade|retract(?:s|ed|ing)?)\b",
    re.IGNORECASE,
)

_ENGAGEMENT_ALLOWED_CATEGORIES: frozenset[str] = frozenset(
    {"entertainment", "people", "culture", "pop culture", "pop-culture", "pop_culture", "celebrity", "celebrities"}
)
_PERSON_NAME = (
    r"[A-Z][A-Za-z\u00c0-\u024f'’.-]*"
    r"(?:\s+(?:de|la|del|van|von|el|al|di|da|du|mc|mac|o'|[A-Z][A-Za-z\u00c0-\u024f'’.-]*)){0,4}"
)
_ONE_OR_TWO_PEOPLE = rf"{_PERSON_NAME}(?:\s+(?i:and|&)\s+{_PERSON_NAME})?"
_ENGAGEMENT_DEADLINE = (
    r"(?i:(?:before|by|during)\s+(?:20\d{2}|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b"
    r"(?:\s+\d{1,2}(?:,\s*20\d{2})?)?|(?:the\s+)?end\s+of(?:\s+20\d{2}|\s+the\s+year)?|year\s+end\b)|"
    r"in\s+20\d{2}|this\s+(?:year|month|week)|next\s+(?:year|month))"
)
_ENGAGEMENTS_SHAPE_RE = re.compile(
    rf"^(?i:will\s+)?{_ONE_OR_TWO_PEOPLE}"
    rf"(?:"
    rf"\s+(?i:(?:get|gets|be)\s+engaged)(?:\s+(?i:to)\s+{_PERSON_NAME})?(?:\s+{_ENGAGEMENT_DEADLINE})?"
    rf"|(?:\s*:\s*|\s+)(?i:engaged)\s+{_ENGAGEMENT_DEADLINE}"
    rf"|\s+(?i:propose(?:\s+marriage)?\s+to)\s+{_PERSON_NAME}(?:\s+{_ENGAGEMENT_DEADLINE})?"
    rf"|\s+(?i:announce\s+(?:her|his|their)\s+engagement)(?:\s+(?i:to)\s+{_PERSON_NAME})?(?:\s+{_ENGAGEMENT_DEADLINE})?"
    rf")\s*\??$"
)


def _matches_ai_open_math(title: str, _market: Mapping[str, Any]) -> bool:
    if not _AI_MATH_PROBLEM_RE.search(title):
        return False
    if _AI_MATH_EXCLUDE_RE.search(title):
        return False
    if _AI_MATH_WITHOUT_RE.search(title):
        return False
    return bool(_AI_SOLVING_SHAPE_RE.search(" ".join(title.strip().split())))


def _matches_engagements(title: str, market: Mapping[str, Any]) -> bool:
    cats = {
        str(market.get(k) or "").strip().lower()
        for k in ("category", "llm_sport_category")
        if str(market.get(k) or "").strip()
    }
    if cats and not (cats & _ENGAGEMENT_ALLOWED_CATEGORIES):
        return False
    cleaned = " ".join(title.strip().split())
    return bool(_ENGAGEMENTS_SHAPE_RE.match(cleaned))


def _matches_award_winners(title: str, _market: Mapping[str, Any]) -> bool:
    main_clause = _strip_subordinate_condition(title)
    if not main_clause or _AWARD_EXCLUDE_RE.search(main_clause):
        return False
    return bool(
        _AWARD_WHOLE_SHOW_CAT_RE.match(main_clause)
        or _AWARD_WHOLE_WINNER_FIRST_RE.match(main_clause)
        or _AWARD_WIN_QUESTION_RE.match(main_clause)
    )


_ALBUM_RELEASE_INCLUDE_RE = re.compile(
    r"\b(?:release|drop)\s+(?:a|an|new|his|her|their|the)?\s*(?:new\s+)?(?:studio\s+)?album\b"
    r"|\bnew\s+(?:studio\s+)?album\b",
    re.IGNORECASE,
)
_ALBUM_RELEASE_EXCLUDE_RE = re.compile(
    r"\b(?:delay(?:ed|s)?|postpon(?:ed|e|es|ement)|pushed\s+back|album\s+of\s+the\s+year|"
    r"grammy|sales|copies|streams|billboard|chart|photo\s+album|stamp\s+album|"
    r"wedding\s+album|baby\s+album|scrapbook|sticker\s+album|cancel(?:ed|led)?)\b",
    re.IGNORECASE,
)
_RUSSIA_INCLUDE_RE = re.compile(r"\b(?:russia|russian|kremlin|moscow)\b", re.IGNORECASE)
_RUSSIA_ACTOR_RE = re.compile(
    r"^(?:will\s+)?(?:the\s+)?(?:(?:bank\s+of\s+)?(?:russia|kremlin|moscow)|"
    r"russian\s+(?:central\s+bank|government|parliament|duma|ministry|state))\b",
    re.IGNORECASE,
)
_RUSSIA_COMBAT_EXCLUDE_RE = re.compile(
    r"\b(?:combat|nato|war|invade|invasion|nuclear|nuke|attacks?|strikes?|airstrikes?|troops|"
    r"missiles?|rockets?|artillery|ceasefire|military|clash|battlefield|annex|capture|seize|"
    r"occupy|reclaim|retake|advance|encircle|shelling|bomb(?:ing|s)?|drones?|target(?:s|ed|ing)?|"
    r"mobilization|conscription|prisoner\s+exchange|cede\s+territory|sovereignty\s+over|"
    r"coup|plague|out\s+as\s+president|frontline|front\s+line|peace\s+combo)\b"
    r"|\bwhich\s+cities\s+will\s+russia\s+enter\b"
    r"|\bwill\s+(?:russia|russian\s+forces?)\s+enter\b",
    re.IGNORECASE,
)
_FESTIVAL_NAMES = (
    r"coachella|glastonbury|lollapalooza|bonnaroo|governors\s+ball|rolling\s+loud|"
    r"tomorrowland|primavera(?:\s+sound)?|austin\s+city\s+limits|stagecoach|"
    r"reading\s+(?:and|&)\s+leeds|electric\s+daisy\s+carnival|music\s+festival"
)
_FESTIVAL_INCLUDE_RE = re.compile(
    rf"\b(?:perform(?:er|s|ing)?|headline(?:r|s|d)?|headlining|lineup|setlist|"
    rf"open\s+for|play\s+(?:at\s+)?|appear\s+(?:at\s+)?|book(?:ed)?\s+for|sing\s+at|"
    rf"guest\s+at|reunite\s+at)\b[^?!]{{0,50}}\b(?:{_FESTIVAL_NAMES})\b"
    rf"|\b(?:{_FESTIVAL_NAMES})\b[^?!]{{0,40}}\b(?:perform(?:er|s|ing|ance)?|"
    rf"headline(?:r|s|d)?|headlining|lineup|setlist|act|artist|guest)\b",
    re.IGNORECASE,
)
_FESTIVAL_EXCLUDE_RE = re.compile(
    r"\b(?:super\s+bowl|halftime|film\s+festival|rain|weather|storm|wind|heat|"
    r"temp(?:erature)?|delay(?:ed)?|cancel(?:ed|led)?|postpon(?:ed)?|attendance|"
    r"ticket(?:s)?|price|pass(?:es)?|arrest|crime|security)\b",
    re.IGNORECASE,
)
_DOWNGRADE_INCLUDE_RE = re.compile(
    r"\b(?:credit(?:\s+rating)?|debt|bond|sovereign|stock|equity|analyst|rating|"
    r"moody'?s|s&p|fitch|investment[\s-]+grade|junk)\b[^?!]{0,40}\bdowngrad(?:ed|e|es|ing)\b"
    r"|\bdowngrad(?:ed|e|es|ing)\b[^?!]{0,40}\b(?:credit(?:\s+rating)?|rating|debt|bond|stock|"
    r"outlook|to\s+junk|below\s+investment[\s-]+grade|by\s+(?:moody'?s|s&p|fitch)|notch(?:es)?)\b",
    re.IGNORECASE,
)
_DOWNGRADE_EXCLUDE_RE = re.compile(
    r"\b(?:firmware|software|windows|ios|android|tropical\s+(?:storm|cyclone)|hurricane|"
    r"typhoon|depression|weather|storm|warning|advisory|alert|severity|injury|"
    r"status|questionable|doubtful)\b",
    re.IGNORECASE,
)
_BANKRUPTCY_INCLUDE_RE = re.compile(
    r"\b(?:file\s+for\s+bankruptcy|declare\s+bankruptcy|announce\s+bankruptcy|go\s+bankrupt|"
    r"chapter\s+(?:7|11|13)\s+bankruptcy|sovereign\s+default|default\s+on\s+(?:its\s+|their\s+|sovereign\s+)?debt)\b"
    r"|^will\s+[a-z][a-z\s.'-]{1,40}\s+default(?:\s+(?:before|by|in)\b[^?]*)?\s*\??$",
    re.IGNORECASE,
)
_BANKRUPTCY_EXCLUDE_RE = re.compile(
    r"\b(?:hearing|trial|lawsuit|court|by\s+default|default\s+setting|delay(?:ed)?|postponed|"
    r"password|browser|template|option|config|forfeit)\b",
    re.IGNORECASE,
)
_PRESIDENTIAL_RUN_RE = re.compile(
    r"\b(?:announce\s+(?:a\s+|his\s+|her\s+|their\s+)?(?:20\d{2}\s+)?(?:presidential\s+(?:run|campaign|bid)|run\s+for\s+president|candidacy\s+for\s+president)|"
    r"launch\s+(?:a\s+|his\s+|her\s+|their\s+)?(?:20\d{2}\s+)?presidential\s+(?:campaign|run|bid)|"
    r"enter\s+(?:the\s+)?(?:20\d{2}\s+)?presidential\s+race|"
    r"file\s+(?:paperwork\s+)?to\s+run\s+for\s+president|"
    r"declare\s+(?:a\s+|his\s+|her\s+|their\s+)?(?:20\d{2}\s+)?(?:presidential\s+run|candidacy\s+for\s+president))\b",
    re.IGNORECASE,
)
_PRESIDENTIAL_RUN_EXCLUDE_RE = re.compile(
    r"\b(?:board|hoa|club|union|student\s+body|fifa|ioc|company|"
    r"won't|will\s+not|not\s+to|decline(?:s|d)?|refuse(?:s|d)?|rule(?:s|d)?\s+out|"
    r"drop(?:s|ped)?\s+out|withdraw(?:s|n|al)?|suspend(?:s|ed)?|quit(?:s)?|"
    r"end(?:s|ed)?\s+(?:a|the|his|her|their)\s+(?:20\d{2}\s+)?(?:presidential\s+)?(?:bid|campaign|run|race)|"
    r"campaign\s+ends|"
    r"exit(?:s|ed)?\s+(?:the\s+)?(?:20\d{2}\s+)?presidential\s+race)\b",
    re.IGNORECASE,
)
_TIME_PERSON_RE = re.compile(r"\btime(?:'s|\u2019s)?\s+person\s+of\s+the\s+year\b", re.IGNORECASE)
_ACQUISITIONS_RE = re.compile(
    r"\b(?:acquir(?:e|ed|es|ing)|acquisition\s+of|acquihir(?:e|ed|es|ing))\b",
    re.IGNORECASE,
)
_ACQUISITIONS_CORP_CUE_RE = re.compile(
    r"\b(?:acquihir(?:e|ed)|be\s+acquir(?:ed|e)|"
    r"company|corp(?:oration)?|inc\.?|llc|ltd\.?|plc|"
    r"holdings?|firm|startup|studio|bank|airline|label|platform|network|business|"
    r"stake|majority\s+stake|subsidiary|brand)\b",
    re.IGNORECASE,
)
_ACQUISITIONS_EXCLUDE_RE = re.compile(
    r"\b(?:quarterback|coach|pitcher|forward|guard|center|roster|trade\s+deadline|draft\s+pick|"
    r"free\s+agent|player|painting|artwork|art|sculpture|artifact|fossil|collectible|"
    r"museum|gallery|collector|mansion|house|home|island|land|real\s+estate|"
    r"license|patent|visa|citizenship|degree|award|medal|trophy)\b",
    re.IGNORECASE,
)
_RELEGATION_RE = re.compile(r"\brelegat(?:ed|es|e|ing|ion)\b", re.IGNORECASE)
_RELEGATION_SPORTS_CUE_RE = re.compile(
    r"\b(?:premier\s+league|la\s+liga|serie\s+a|bundesliga|ligue\s+1|championship|"
    r"division|league|club|fc|united|city|rovers|wanderers|athletic|hotspur|albion|"
    r"relegation\s+zone|top\s+flight|drop\s+down)\b",
    re.IGNORECASE,
)
_RELEGATION_EXCLUDE_RE = re.compile(
    r"\b(?:role|background|committee|footnote|supporting|backup|second\s+fiddle|bench|g-league)\b",
    re.IGNORECASE,
)
_PODIUM_TRIGGER_RE = re.compile(
    r"\b(?:1st|first|2nd|second|3rd|third)\s+place\b|\bfinish(?:es|ing)?\s+(?:1st|2nd|3rd)\b|"
    r"\brunner[\s-]+up\b|\b(?:gold|silver|bronze)\s+medal\b",
    re.IGNORECASE,
)
_NON_FINANCIAL_CATEGORIES = frozenset({"weather", "culture", "entertainment", "music", "film", "sports"})
_NON_CULTURE_CATEGORIES = frozenset({"weather", "sports"})


def _market_cats(market: Mapping[str, Any]) -> set[str]:
    return {
        str(market.get(k) or "").strip().lower()
        for k in ("category", "llm_sport_category")
        if str(market.get(k) or "").strip()
    }


def _matches_what_russia_will_do(title: str, market: Mapping[str, Any]) -> bool:
    if not _RUSSIA_INCLUDE_RE.search(title):
        return False
    if not _RUSSIA_ACTOR_RE.search(title.strip()):
        return False
    if _RUSSIA_COMBAT_EXCLUDE_RE.search(title):
        return False
    if _market_cats(market) & _RELEASE_SPORTS_CATEGORIES:
        return False
    return _passes_scout_taste_and_harm(title, str(market.get("description") or "") or None)


def _matches_album_releases(title: str, market: Mapping[str, Any]) -> bool:
    if not _ALBUM_RELEASE_INCLUDE_RE.search(title) or _ALBUM_RELEASE_EXCLUDE_RE.search(title):
        return False
    return not (_market_cats(market) & _NON_CULTURE_CATEGORIES)


def _matches_relegation(title: str, market: Mapping[str, Any]) -> bool:
    if not _RELEGATION_RE.search(title) or _RELEGATION_EXCLUDE_RE.search(title):
        return False
    return bool((_market_cats(market) & _RELEASE_SPORTS_CATEGORIES) or _RELEGATION_SPORTS_CUE_RE.search(title))


def _matches_festival_performers(title: str, market: Mapping[str, Any]) -> bool:
    if not _FESTIVAL_INCLUDE_RE.search(title) or _FESTIVAL_EXCLUDE_RE.search(title):
        return False
    return "weather" not in _market_cats(market)


def _matches_downgrades(title: str, market: Mapping[str, Any]) -> bool:
    if not _DOWNGRADE_INCLUDE_RE.search(title) or _DOWNGRADE_EXCLUDE_RE.search(title):
        return False
    return not (_market_cats(market) & _NON_CULTURE_CATEGORIES)


def _matches_acquisitions(title: str, market: Mapping[str, Any]) -> bool:
    if not _ACQUISITIONS_RE.search(title) or _ACQUISITIONS_EXCLUDE_RE.search(title):
        return False
    if _market_cats(market) & _NON_FINANCIAL_CATEGORIES:
        return False
    return bool(_ACQUISITIONS_CORP_CUE_RE.search(title))


def _matches_podium_chances(title: str, market: Mapping[str, Any]) -> bool:
    return podium_contest_and_place({"name": title, **dict(market)}) is not None


QUESTION_KIND_SPECS: tuple[QuestionKindSpec, ...] = (
    QuestionKindSpec(
        kind="release_delays",
        slug="release-delays",
        title="Release Delays",
        kicker="ENTERTAINMENT & TECH",
        include_re=_DELAY_VERB_RE,
        exclude_re=_RELEASE_NON_MEDIA_RE,
        matcher=_matches_release_delay,
    ),
    QuestionKindSpec(
        kind="casting",
        slug="casting-outlook",
        title="Casting",
        kicker="ENTERTAINMENT",
        include_re=re.compile(
            r"\b(?:cast\s+(?:as|in|for|to\s+play)|best\s+casting|play\s+(?:the\s+next\s+)?james\s+bond|next\s+james\s+bond)\b",
            re.IGNORECASE,
        ),
        exclude_re=re.compile(r"\b(?:forecast|weather|vote|ballot)\b", re.IGNORECASE),
    ),
    QuestionKindSpec(
        kind="stat_leaders",
        slug="stat-leaders",
        title="Stat Leaders",
        kicker="SPORTS",
        include_re=re.compile(
            r"\b(?:stat\s+leader|points?\s+leader|yards?\s+leader|goals?\s+leader|assists?\s+leader|"
            r"rebounds?\s+leader|touchdowns?\s+leader|home\s+runs?\s+leader|scoring\s+leader|"
            r"rushing\s+leader|passing\s+leader|receiving\s+leader|"
            r"top\s+(?:goal)?scorer|golden\s+boot|"
            r"most\s+(?:points|goals|assists|rebounds|yards|touchdowns|home\s+runs|strikeouts|sacks|steals|blocks))\b",
            re.IGNORECASE,
        ),
    ),
    QuestionKindSpec(
        kind="league_champions",
        slug="league-champions",
        title="League Champions",
        kicker="SPORTS",
        include_re=_CHAMPION_WIN_RE,
        exclude_re=_CHAMPION_EXCLUDE_RE,
        matcher=_matches_league_champions,
    ),
    QuestionKindSpec(
        kind="ai_open_math",
        slug="ai-math-problems",
        title="AI Math Problems",
        kicker="TECH & SCIENCE",
        include_re=_AI_MATH_PROBLEM_RE,
        exclude_re=_AI_MATH_EXCLUDE_RE,
        matcher=_matches_ai_open_math,
    ),
    QuestionKindSpec(
        kind="engagements",
        slug="celebrity-engagements",
        title="Celebrity Engagements",
        kicker="ENTERTAINMENT",
        include_re=_ENGAGEMENTS_SHAPE_RE,
        matcher=_matches_engagements,
    ),
    QuestionKindSpec(
        kind="award_winners",
        slug="award-winners",
        title="Award Winners",
        kicker="ENTERTAINMENT",
        include_re=_AWARD_WIN_QUESTION_RE,
        exclude_re=_AWARD_EXCLUDE_RE,
        matcher=_matches_award_winners,
    ),
    QuestionKindSpec(
        kind="ipo_and_launches",
        slug="public-offerings",
        title="Public Offerings",
        kicker="TECH",
        include_re=re.compile(
            r"\b(?:ipo|go\s+public|publicly\s+traded|initial\s+public\s+offering)\b",
            re.IGNORECASE,
        ),
    ),
    QuestionKindSpec(
        kind="album_releases",
        slug="album-releases",
        title="Album Releases",
        kicker="ENTERTAINMENT",
        include_re=_ALBUM_RELEASE_INCLUDE_RE,
        exclude_re=_ALBUM_RELEASE_EXCLUDE_RE,
        matcher=_matches_album_releases,
    ),
    QuestionKindSpec(
        kind="what_russia_will_do",
        slug="what-russia-will-do",
        title="What Russia Will Do",
        kicker="WORLD",
        include_re=_RUSSIA_INCLUDE_RE,
        matcher=_matches_what_russia_will_do,
        allow_single_event=True,
    ),
    QuestionKindSpec(
        kind="relegation",
        slug="relegation",
        title="Relegation Outlook",
        kicker="SPORTS",
        include_re=_RELEGATION_RE,
        exclude_re=_RELEGATION_EXCLUDE_RE,
        matcher=_matches_relegation,
    ),
    QuestionKindSpec(
        kind="festival_performers",
        slug="festival-performers",
        title="Festival Performers",
        kicker="ENTERTAINMENT",
        include_re=_FESTIVAL_INCLUDE_RE,
        exclude_re=_FESTIVAL_EXCLUDE_RE,
        matcher=_matches_festival_performers,
        allow_single_event=True,
    ),
    QuestionKindSpec(
        kind="downgrades",
        slug="rating-downgrades",
        title="Rating Downgrades",
        kicker="ECONOMICS",
        include_re=_DOWNGRADE_INCLUDE_RE,
        exclude_re=_DOWNGRADE_EXCLUDE_RE,
        matcher=_matches_downgrades,
    ),
    QuestionKindSpec(
        kind="defaults_and_bankruptcies",
        slug="defaults-and-bankruptcies",
        title="Default Bankruptcy Watch",
        kicker="ECONOMICS",
        include_re=_BANKRUPTCY_INCLUDE_RE,
        exclude_re=_BANKRUPTCY_EXCLUDE_RE,
    ),
    QuestionKindSpec(
        kind="presidential_run_announcements",
        slug="presidential-run-announcements",
        title="Presidential Run Announcements",
        kicker="POLITICS",
        include_re=_PRESIDENTIAL_RUN_RE,
        exclude_re=_PRESIDENTIAL_RUN_EXCLUDE_RE,
    ),
    QuestionKindSpec(
        kind="time_person_of_the_year",
        slug="time-person-of-the-year",
        title="Time Person Award",
        kicker="CULTURE",
        include_re=_TIME_PERSON_RE,
        allow_single_event=True,
    ),
    QuestionKindSpec(
        kind="acquisitions",
        slug="acquisitions",
        title="Corporate Acquisitions",
        kicker="ECONOMICS",
        include_re=_ACQUISITIONS_RE,
        exclude_re=_ACQUISITIONS_EXCLUDE_RE,
        matcher=_matches_acquisitions,
    ),
    QuestionKindSpec(
        kind="podium_chances",
        slug="podium-chances",
        title="Contest Podium Finishers",
        kicker="SPORTS",
        include_re=_PODIUM_TRIGGER_RE,
        matcher=_matches_podium_chances,
        allow_single_event=True,
    ),
)

QUESTION_KIND_BY_KEY: dict[str, QuestionKindSpec] = {
    spec.kind: spec for spec in QUESTION_KIND_SPECS
}
QUESTION_KIND_BY_SLUG: dict[str, QuestionKindSpec] = {
    spec.slug: spec for spec in QUESTION_KIND_SPECS
}


_OPEN_MATH_SUMMARIES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (
        re.compile(r"\briemann\s+hypothesis\b", re.IGNORECASE),
        "Asks whether every nontrivial zero of the Riemann zeta function lies on the critical line with real part 1/2.",
        "Clay Mathematics Institute",
    ),
    (
        re.compile(r"\bp\s*(?:vs\.?|versus)\s*np\b", re.IGNORECASE),
        "Asks whether every problem whose solution can be quickly checked can also be quickly solved.",
        "Clay Mathematics Institute",
    ),
    (
        re.compile(r"\bnavier[\s-]+stokes\b", re.IGNORECASE),
        "Asks whether smooth, physically reasonable solutions always exist for the 3D Navier-Stokes fluid equations.",
        "Clay Mathematics Institute",
    ),
    (
        re.compile(r"\byang[\s-]+mills\b", re.IGNORECASE),
        "Asks whether quantum Yang-Mills fields have a rigorous mathematical foundation and a positive mass gap.",
        "Clay Mathematics Institute",
    ),
    (
        re.compile(r"\bhodge\s+conjecture\b", re.IGNORECASE),
        "Asks whether certain topological shapes inside complex projective varieties come from algebraic subvarieties.",
        "Clay Mathematics Institute",
    ),
    (
        re.compile(r"\bbirch\s+and\s+swinnerton[\s-]+dyer\b", re.IGNORECASE),
        "Asks whether the number of rational solutions to an elliptic curve is determined by its L-function at 1.",
        "Clay Mathematics Institute",
    ),
    (
        re.compile(r"\bcollatz\b", re.IGNORECASE),
        "Asks whether halving even numbers and tripling odd numbers plus one always reaches 1 for every positive integer.",
        "American Mathematical Society",
    ),
    (
        re.compile(r"\bgoldbach\b", re.IGNORECASE),
        "Asks whether every even integer greater than 2 can be written as the sum of two prime numbers.",
        "Encyclopedia of Mathematics",
    ),
    (
        re.compile(r"\btwin\s+prime\b", re.IGNORECASE),
        "Asks whether there are infinitely many pairs of prime numbers that differ by 2.",
        "Encyclopedia of Mathematics",
    ),
    (
        re.compile(r"\berd[oő]s\b", re.IGNORECASE),
        "An unsolved question in combinatorics or number theory tracked in Paul Erdos's open problems catalog.",
        "Erdos Problems",
    ),
)


_OPEN_MATH_CLASS_SUMMARIES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (
        re.compile(r"\bmillennium\s+(?:prize|solutions?)\b", re.IGNORECASE),
        "Asks whether AI can solve one of the seven Millennium Prize Problems selected in 2000.",
        "Clay Mathematics Institute",
    ),
)


def build_math_problem_sentence(market: Mapping[str, Any]) -> dict[str, str] | None:
    """Return one curated plain sentence and source_name iff the title names one problem or class."""
    title = str(market.get("name") or market.get("title") or "").strip()
    title_matches = [
        {"sentence": sentence, "source_name": source_name}
        for pat, sentence, source_name in _OPEN_MATH_SUMMARIES
        if pat.search(title)
    ]
    if len(title_matches) == 1:
        return title_matches[0]
    if len(title_matches) > 1:
        return None
    for pat, sentence, source_name in _OPEN_MATH_CLASS_SUMMARIES:
        if pat.search(title):
            return {"sentence": sentence, "source_name": source_name}
    return None


def _attach_math_problem_notes(
    page: dict[str, Any],
    members_by_id: Mapping[int, Mapping[str, Any]],
) -> None:
    """Attach one plain-sentence problem note with named source to each member card and page."""
    notes: dict[str, dict[str, str]] = {}
    for sec in page.get("sections") or ():
        body = sec.get("body") if isinstance(sec, Mapping) else None
        if not isinstance(body, Mapping):
            continue
        for key in ("items", "rows", "cells"):
            entries = body.get(key)
            if not isinstance(entries, list):
                continue
            for item in entries:
                if not isinstance(item, dict):
                    continue
                prov = item.get("provenance")
                mid = prov.get("market_id") if isinstance(prov, Mapping) else None
                if mid is None:
                    continue
                market = members_by_id.get(int(mid))
                if market is None:
                    continue
                info = build_math_problem_sentence(market)
                if info is None:
                    continue
                item["note"] = info["sentence"]
                item["source_name"] = info["source_name"]
                notes[str(int(mid))] = info
    if notes:
        page["member_notes"] = notes


def classify_question_kind(market: Mapping[str, Any]) -> QuestionKindSpec | None:
    """Return the first matching cross-event QuestionKindSpec for `market`, or None."""
    title = str(market.get("name") or market.get("title") or "").strip()
    if not title:
        return None
    for spec in QUESTION_KIND_SPECS:
        if spec.matcher is not None:
            if spec.matcher(title, market):
                return spec
            continue
        if not spec.include_re.search(title):
            continue
        if spec.exclude_re is not None and spec.exclude_re.search(title):
            continue
        return spec
    return None


def _distinct_event_key(market: Mapping[str, Any]) -> str:
    """Return a coarse event/subject key to verify a question-kind spans multiple events."""
    gid = str(market.get("group_id") or "").strip()
    if gid:
        return gid
    ev = str(market.get("event_title") or "").strip().lower()
    if ev:
        return ev
    stem = _generic_stem_key(market)
    if stem is not None:
        return f"stem:{stem[0]}"
    return f"market:{market.get('id')}"


def _generic_stem_key(market: Mapping[str, Any]) -> tuple[str, str] | None:
    """Generic cluster key from #1809 content frame or primary entity phrase (zero hardcoded topics)."""
    frame = market.get("frame")
    if isinstance(frame, Mapping):
        topic = str(frame.get("topic_key") or frame.get("topic") or "").strip().lower()
        entity = str(frame.get("entity_key") or frame.get("subject_key") or "").strip().lower()
        if topic and len(re.split(r"[\s_]+", topic)) >= 2:
            return (topic.replace(" ", "_"), topic.replace("_", " ").title())
        if entity and len(re.split(r"[\s_]+", entity)) >= 1:
            return (entity.replace(" ", "_"), entity.replace("_", " ").title())

    title = str(market.get("name") or market.get("title") or "").strip()
    if not title:
        return None

    # Priority 2a: Explicit structured separator prefix ("Subject: Detail" or "Subject · Metric")
    m_dot = re.match(r"^([^?]{3,42}?)\s+·\s+", title)
    if m_dot:
        prefix = m_dot.group(1).strip(" \"'")
        words = prefix.split()
        if words and words[0].lower() not in _QUESTION_STARTERS and "$" not in prefix:
            canon, label = _canonical_entity_pair(words)
            if canon and canon not in _GENERIC_SINGLE_NOUNS:
                return (canon, label)

    m_col = re.match(
        r"^([^:?]{3,42}(?::\s+(?:Part|Vol\.?|Chapter|Season|Episode)\s+[A-Za-z0-9]+)?):\s+(.+)$",
        title,
    )
    if m_col:
        prefix = m_col.group(1).strip(" \"'")
        words = prefix.split()
        if words and words[0].lower() not in _QUESTION_STARTERS and "$" not in prefix:
            canon, label = _canonical_entity_pair(words)
            if canon and canon not in _GENERIC_SINGLE_NOUNS:
                return (canon, label)

    # Priority 2b: Quoted primary title subject (double quotes only — never split on apostrophe possessives)
    for m_q in re.finditer(r'["\u201c]([^"\u201d]{4,42})["\u201d]', title):
        before = title[:m_q.start()].lower()
        if re.search(r"\b(?:say|contain)\s*$", before):
            continue
        inner = m_q.group(1).strip()
        words = inner.split()
        if len(words) >= 2 or (len(words) == 1 and len(inner) >= 6 and words[0][0].isupper()):
            canon, label = _canonical_entity_pair(words)
            if canon and canon not in _GENERIC_SINGLE_NOUNS:
                return (canon, label)

    # Priority 3a: Bilateral entity pair ("EntityA x EntityB", "Will EntityA and EntityB", or "EntityA-EntityB")
    m_bilat = re.search(r"\b([A-Z][A-Za-z]{1,})\s+x\s+([A-Z][A-Za-z]{1,})\b", title)
    if not m_bilat:
        m_bilat = re.search(r"^(?:Will|Do|Does)\s+([A-Z][A-Za-z]{2,})\s+and\s+([A-Z][A-Za-z]{2,})\b", title)
    if not m_bilat:
        for cand_h in re.finditer(r"\b([A-Z][A-Za-z]{1,})-([A-Z][A-Za-z]{2,})\b", title):
            h1, h2 = cand_h.group(1), cand_h.group(2)
            if (
                h1.lower() not in _NON_ENTITY_PROPER
                and h2.lower() not in _NON_ENTITY_PROPER
                and h1.lower() not in _HYPHEN_PAIR_SKIP
                and h2.lower() not in _HYPHEN_PAIR_SKIP
            ):
                m_bilat = cand_h
                break
    if m_bilat:
        e1, e2 = m_bilat.group(1), m_bilat.group(2)
        if e1.lower() not in _NON_ENTITY_PROPER and e2.lower() not in _NON_ENTITY_PROPER:
            canon = "_".join(sorted([e1.lower(), e2.lower()]))
            return (canon, f"{e1}\u2013{e2}")

    # Priority 3b: First strong capitalized proper-noun span (ignoring question starters & prep-locations)
    raw_words = title.split()
    cleaned_words: list[str] = []
    for w in raw_words:
        tok = re.sub(r"^(?:['\"\u201c(]+)|(?:['\"\u201d),:;?!]+)$", "", w)
        if tok.endswith(".") and not re.search(r"(?:^|[.\s])(?:[A-Za-z]\.){2,}$", tok):
            tok = tok.rstrip(".")
        tok = re.sub(r"[\'\u2019]s$", "", tok)
        cleaned_words.append(tok)

    spans: list[list[str]] = []
    cur: list[str] = []
    for idx, tok in enumerate(cleaned_words):
        if not tok or not tok[0].isalpha():
            if cur:
                spans.append(cur)
                cur = []
            continue
        low = tok.lower()
        prev_low = cleaned_words[idx - 1].lower() if idx > 0 else ""
        is_cap = tok[0].isupper()
        is_roman = bool(re.fullmatch(r"(?:II|III|IV|VI|VII|VIII|IX|X)", tok))
        is_excluded = (
            low in _QUESTION_STARTERS
            or low in _NON_ENTITY_PROPER
            or (idx == 0 and low in {"another", "next", "will", "the", "a", "an"})
            or (tok in _ACRONYM_ENTITY_SKIP)
            or (not cur and prev_low in _LOCATION_PREPS and len(cleaned_words) > 4)
        )
        if (is_cap or is_roman) and not is_excluded and len(tok) >= 2:
            cur.append(tok)
            if len(cur) >= 3:
                spans.append(cur)
                cur = []
        else:
            if cur:
                spans.append(cur)
                cur = []
    if cur:
        spans.append(cur)

    # Strip stray punctuation from subtitle colons inside entity tokens cleanly
    if spans:
        pass
    for span in spans:
        span = [t.rstrip(":") for t in span if t.rstrip(":")]
        if len(span) == 1 and (span[0].lower() in _GENERIC_SINGLE_NOUNS or len(span[0]) < 3):
            continue
        canon, label = _canonical_entity_pair(span)
        if canon and canon not in _GENERIC_SINGLE_NOUNS:
            return (canon, label)

    # Priority 3c: Predicate noun fallback for lowercase natural-phenomena/event series
    tokens = [
        tok for tok in re.findall(r"[a-z]{4,}", title.lower())
        if tok not in _STEM_STOPWORDS
    ]
    if len(tokens) < 2:
        return None
    key_tokens = tokens[:2]
    return ("_".join(sorted(key_tokens)), " ".join(w.capitalize() for w in key_tokens))


_PUBLIC_SET_GENERIC_TOKENS = frozenset({
    "the", "and", "for", "of", "in", "by", "to", "on", "at", "with", "from", "into",
    "machinery", "roundup", "theme", "story", "polymarket", "kalshi", "deadline", "family",
    "next", "big", "new", "top", "all", "this", "year", "years", "race", "races",
    "showdown", "deals", "long", "shots", "shot", "awaited", "tech", "ai", "us", "uk",
    "day", "days", "week", "month", "months", "november", "december", "january", "nov",
    "dec", "jan", "movers", "oddities", "problems", "math", "data", "centers", "stage",
    "cover", "music", "film", "box", "office", "macro", "rates", "conflict", "best",
    "picture", "actor", "actress", "game", "awards", "summed", "world", "cup", "cups",
    "playoffs", "division", "conference", "league", "titles", "grand", "slam", "tennis",
    "white", "christmas", "extreme", "earth", "climate", "water", "energy", "storms",
    "quakes", "highs", "tomorrows", "tomorrow", "opening", "weekend", "celtics", "lakers",
    "games", "afc", "nfl", "nhl", "nba", "cfp", "high", "side", "quests", "end",
})


def _extract_public_set_tokens(names: Iterable[str]) -> frozenset[str]:
    out: set[str] = set()
    for name in names:
        for tok in re.findall(r"[a-z]{3,}", str(name or "").lower()):
            if tok not in _PUBLIC_SET_GENERIC_TOKENS and tok not in _STEM_STOPWORDS:
                out.add(tok)
    return frozenset(out)


def discover_candidate_families(
    markets: Iterable[Any],
    *,
    covered_ids: frozenset[int] | set[int] = frozenset(),
    covered_public_set_names: Iterable[str] = (),
    now: datetime | None = None,
    min_markets: int = 5,
    min_age_hours: float = 0.0,
    refusals_out: list[tuple[Family, dict[str, Any]]] | None = None,
) -> tuple[list[Family], dict[int, dict[str, Any]]]:
    """Build uncovered candidate families via ``grouping_families`` plus generic frame/stem groups.

    Refuses any family (series or topic_stem) whose core is already covered by a live
    public set instead of proposing a leftover remainder page (#13696 Point 5).
    """
    ref_now = _parse_iso_dt(now) or datetime.now(timezone.utc)
    normalized: dict[int, dict[str, Any]] = {}
    atoms: list[Atom] = []
    eligible_ids: set[int] = set()

    for raw in markets:
        m = normalize_market_record(raw)
        mid = m.get("id")
        if mid is None:
            continue
        title_str = str(m.get("name") or m.get("title") or "")
        desc_str = str(m.get("description") or "") if m.get("description") else None
        if not _passes_scout_taste_and_harm(title_str, desc_str):
            continue
        if (
            str(m.get("category") or "").lower() == "game_prop"
            or m.get("event_id") is not None
            or re.search(r"\bvs\.?\s+", title_str, re.IGNORECASE)
        ):
            continue
        mid_int = int(mid)
        normalized[mid_int] = m

        outcomes = m.get("outcomes") or []
        has_price = any(
            (o.get("current_probability") if isinstance(o, Mapping) else None) is not None
            for o in outcomes
        ) or m.get("current_probability") is not None or m.get("probability") is not None
        if not has_price:
            continue
        created_dt = _parse_iso_dt(m.get("created_at")) or ref_now
        if min_age_hours > 0 and (ref_now - created_dt).total_seconds() < min_age_hours * 3600:
            continue
        eligible_ids.add(mid_int)

        out_names = tuple(
            str(o.get("name") or "") for o in outcomes if isinstance(o, Mapping) and o.get("name")
        )[:40]
        atoms.append(Atom(
            market_id=mid_int,
            source=str(m.get("source") or "kalshi").lower(),
            external_id=str(m.get("external_id") or ""),
            group_id=str(m.get("group_id")) if m.get("group_id") else None,
            title=str(m.get("name") or m.get("title") or ""),
            event_title=str(m.get("event_title")) if m.get("event_title") else None,
            outcome_names=out_names,
            created_at=created_dt,
        ))

    grouping = build_families(atoms)
    candidates = uncovered_families(
        grouping.families,
        covered=covered_ids,
        eligible=eligible_ids,
        min_markets=min_markets,
    )

    covered_series_stems: dict[str, set[int]] = defaultdict(set)
    refused_overlap_ids: set[int] = set()
    for fam in grouping.families:
        fam_eligible = [mid for mid in fam.member_ids if mid in eligible_ids]
        fam_covered = [mid for mid in fam_eligible if mid in covered_ids]
        if not fam_covered:
            continue
        # Record stem keys from covered grouping families so leftover siblings
        # are never swept into a brand-new `topic_stem` page without their core.
        for mid in fam_eligible:
            refused_overlap_ids.add(mid)
            stem = _generic_stem_key(normalized[mid])
            if stem is not None and mid in covered_ids:
                covered_series_stems[stem[0]].add(mid)
        if refusals_out is not None and len(fam_eligible) >= min_markets:
            refusals_out.append((
                fam,
                {
                    "refusal_reason": "refused_core_already_in_public_set",
                    "covered_member_count": len(fam_covered),
                    "total_member_count": len(fam_eligible),
                },
            ))

    claimed_ids = {mid for fam in candidates for mid in fam.member_ids} | refused_overlap_ids
    # Build second-pass stem buckets across ALL remaining eligible markets (including
    # covered markets) so covered cores refuse leftover pages cleanly (#13696 Point 5).
    stem_buckets_all: dict[str, list[dict[str, Any]]] = defaultdict(list)
    stem_labels: dict[str, str] = {}
    for mid_int in sorted(eligible_ids):
        if mid_int in claimed_ids:
            continue
        m = normalized[mid_int]
        stem = _generic_stem_key(m)
        if stem is None:
            continue
        skey, slabel = stem
        stem_buckets_all[skey].append(m)
        stem_labels.setdefault(skey, slabel)

    public_set_tokens = _extract_public_set_tokens(covered_public_set_names)
    global_covered_stem_tokens: dict[str, set[int]] = defaultdict(set)
    for cov_mid in sorted(covered_ids & eligible_ids):
        cov_stem = _generic_stem_key(normalized[cov_mid])
        if cov_stem is not None:
            for tok in cov_stem[0].split("_"):
                if len(tok) >= 3 and tok not in _PUBLIC_SET_GENERIC_TOKENS and tok not in _STEM_STOPWORDS:
                    global_covered_stem_tokens[tok].add(cov_mid)

    covered_core_anchors: set[str] = set()
    for skey, rows in sorted(stem_buckets_all.items()):
        uncovered_rows = [r for r in rows if int(r["id"]) not in covered_ids]
        covered_rows = [r for r in rows if int(r["id"]) in covered_ids]
        series_covered_ids = covered_series_stems.get(skey, set())
        total_covered = len(covered_rows) + len(series_covered_ids)
        total_members = len(rows) + len(series_covered_ids)
        stem_toks = [
            t for t in skey.split("_")
            if len(t) >= 3 and t not in _PUBLIC_SET_GENERIC_TOKENS and t not in _STEM_STOPWORDS
        ]
        sibling_token_covered = max(
            (len(global_covered_stem_tokens.get(t, set())) for t in stem_toks),
            default=0,
        )
        name_overlap = bool(stem_toks and (set(stem_toks) & public_set_tokens)) and (
            total_covered >= 1 or sibling_token_covered >= 1
        )
        if len(uncovered_rows) < min_markets and len(rows) < min_markets:
            continue
        covered_share = total_covered / max(1, total_members)
        top_two_covered = False
        if covered_rows:
            ranked_rows = sorted(
                rows,
                key=lambda r: (
                    -float(r.get("volume_24h") or 0),
                    -score_market_interestingness(dict(r), now=ref_now).score,
                    int(r["id"]),
                ),
            )
            top_two_ids = {int(r["id"]) for r in ranked_rows[:2]}
            covered_id_set = {int(r["id"]) for r in covered_rows}
            top_two_covered = bool(top_two_ids & covered_id_set)

        anchor_overlap = bool(stem_toks and (set(stem_toks) & covered_core_anchors) and total_covered >= 1)
        core_covered = (
            name_overlap
            or anchor_overlap
            or covered_share >= 0.20
            or (top_two_covered and covered_share >= 0.15)
            or (len(series_covered_ids) >= 2 and covered_share >= 0.15)
        )
        if core_covered:
            covered_core_anchors.update(stem_toks)
            if refusals_out is not None and (len(uncovered_rows) >= min_markets or name_overlap):
                combined_ids = sorted({int(r["id"]) for r in rows} | series_covered_ids)
                members = tuple(combined_ids)
                first_dt = min(
                    (_parse_iso_dt(normalized[mid].get("created_at")) or ref_now)
                    for mid in members
                )
                refusals_out.append((
                    Family(
                        kind="topic_stem",
                        key=skey,
                        label=stem_labels[skey],
                        member_ids=members,
                        first_created_at=first_dt,
                    ),
                    {
                        "refusal_reason": "refused_core_already_in_public_set",
                        "covered_member_count": max(total_covered, sibling_token_covered if name_overlap else total_covered),
                        "total_member_count": len(members),
                    },
                ))
            continue

        if len(uncovered_rows) < min_markets:
            continue
        members = tuple(sorted(int(r["id"]) for r in uncovered_rows))
        first_dt = min((_parse_iso_dt(r.get("created_at")) or ref_now) for r in uncovered_rows)
        candidates.append(Family(
            kind="topic_stem",
            key=skey,
            label=stem_labels[skey],
            member_ids=members,
            first_created_at=first_dt,
        ))

    # Third pass: cross-event question-kind families (including 10 new NOW 2.3 kinds + podium bundling).
    kind_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    explicit_kind_ids: set[int] = set()
    for mid_int in sorted(eligible_ids):
        if mid_int in covered_ids:
            continue
        m = normalized[mid_int]
        if is_settled_market(m, ref_now):
            continue
        spec = classify_question_kind(m)
        if spec is not None:
            kind_buckets[spec.kind].append(m)
            explicit_kind_ids.add(mid_int)

    min_distinct_events = min(3, max(1, int(min_markets)))
    for kind_key, rows in sorted(kind_buckets.items()):
        spec = QUESTION_KIND_BY_KEY[kind_key]
        if kind_key == "podium_chances":
            bundled_rows, _ = split_podium_contests(rows)
            rows = bundled_rows
        else:
            rows = filter_podium_bundling(rows)
        if len(rows) < min_markets:
            continue
        if not spec.allow_single_event:
            distinct_events = {_distinct_event_key(r) for r in rows}
            if len(distinct_events) < min_distinct_events:
                continue
        members = tuple(sorted(int(r["id"]) for r in rows))
        first_dt = min((_parse_iso_dt(r.get("created_at")) or ref_now) for r in rows)
        candidates.append(
            Family(
                kind="question_kind",
                key=spec.kind,
                label=spec.title,
                member_ids=members,
                first_created_at=first_dt,
            )
        )

    # Fourth pass: general template miner across remaining uncovered open markets (#14353 NOW 2.3 grows).
    template_pool = [
        normalized[mid_int]
        for mid_int in sorted(eligible_ids)
        if mid_int not in covered_ids
        and mid_int not in explicit_kind_ids
        and not is_settled_market(normalized[mid_int], ref_now)
    ]
    template_groups = mine_question_shapes(
        template_pool,
        min_markets=min_markets,
        min_slots=max(3, min(4, int(min_markets))),
        min_events=min_distinct_events,
        distinct_event_fn=_distinct_event_key,
        kicker_fn=resolve_kicker,
        now=ref_now,
    )
    for tpl in template_groups:
        fam_tpl = Family(
            kind="question_template",
            key=str(tpl["slug"]),
            label=str(tpl["title"]),
            member_ids=tuple(tpl["member_ids"]),
            first_created_at=tpl["first_created_at"],
        )
        candidates.append(fam_tpl)

    # Enforce podium bundling across all non-question-kind families as well (2nd/3rd never stand alone).
    guarded_candidates: list[Family] = []
    for fam in candidates:
        if fam.kind == "question_kind":
            guarded_candidates.append(fam)
            continue
        raw_members = [normalized[mid] for mid in fam.member_ids if mid in normalized]
        safe_members = filter_podium_bundling(raw_members)
        if len(safe_members) < min_markets:
            continue
        if len(safe_members) == len(raw_members):
            guarded_candidates.append(fam)
        else:
            guarded_candidates.append(
                Family(
                    kind=fam.kind,
                    key=fam.key,
                    label=fam.label,
                    member_ids=tuple(sorted(int(m["id"]) for m in safe_members)),
                    first_created_at=fam.first_created_at,
                )
            )

    return guarded_candidates, normalized


def display_shape(market: dict) -> str:
    """Use the same shape for variety scoring and rendering."""
    meta = market.get("market_metadata")
    contract = meta.get("shape") if isinstance(meta, dict) else None
    winners = market.get("expected_winners")
    if isinstance(contract, dict) and winners is None:
        winners = contract.get("expected_winners")
    shape, _ = classify_market_shape(
        outcome_names=[
            str(o.get("name") or "") for o in market.get("outcomes") or () if isinstance(o, dict)
        ],
        expected_winners=winners if isinstance(winners, int) else None,
        source_kind=str(market.get("source_kind") or ""),
    )
    if shape in ("field", "duel") and (
        market.get("mutually_exclusive") is False or market.get("market_type") == "participation"
    ):
        return "participation"
    return shape


def score_family_interest(
    family: Family,
    markets_by_id: Mapping[int, Mapping[str, Any]],
    *,
    now: datetime | None = None,
    dismissed_keys: Iterable[str] = (),
) -> float:
    """Interest leads. Cap the rewards for breadth and distinct visual forms."""
    ref_now = _parse_iso_dt(now) or datetime.now(timezone.utc)
    members = [markets_by_id[mid] for mid in family.member_ids if mid in markets_by_id]
    if not members:
        return 0.0

    member_scores: list[float] = []
    sources: set[str] = set()
    max_move = 0.0
    near_catalyst = False

    for m in members:
        sources.add(str(m.get("source") or "").lower())
        if int(m.get("sources_count") or 1) >= 2:
            sources.update({"kalshi", "polymarket"})
        res = score_market_interestingness(dict(m), now=ref_now)
        member_scores.append(res.score)

        mv = float(m.get("max_movement_24h") or 0.0)
        if abs(mv) > max_move:
            max_move = abs(mv)

        res_dt = _parse_iso_dt(m.get("resolution_date") or m.get("close_time"))
        if res_dt is not None:
            days = (res_dt - ref_now).total_seconds() / 86400.0
            if 1.0 <= days <= 30.0:
                near_catalyst = True

    top_k = sorted(member_scores, reverse=True)[:5]
    base_mean = sum(top_k) / max(1, len(top_k))
    cross_venue_bonus = 8.0 if len({s for s in sources if s}) >= 2 else 0.0
    move_bonus = min(12.0, (max_move * 100.0 if max_move <= 1.0 else max_move) * 0.8)
    catalyst_bonus = 6.0 if near_catalyst else 0.0

    shapes = {display_shape(m) for m in members} - {"unshaped"}
    breadth = min(8, len(members)) * 0.75
    variety = min(3, max(0, len(shapes) - 1)) * 3.0
    cross_event_bonus = 18.0 if family.kind in ("question_kind", "question_template") else 0.0

    dismissed = {str(k).strip().lower() for k in dismissed_keys if k}
    dismiss_penalty = (
        -25.0
        if (family.fingerprint.lower() in dismissed or family.key.lower() in dismissed)
        else 0.0
    )

    total = (
        base_mean
        + cross_venue_bonus
        + move_bonus
        + catalyst_bonus
        + breadth
        + variety
        + cross_event_bonus
        + dismiss_penalty
    )
    return round(max(0.0, total), 2)


def propose_top_containers(
    markets: Iterable[Any],
    *,
    covered_ids: frozenset[int] | set[int] = frozenset(),
    covered_public_set_names: Iterable[str] = (),
    now: datetime | None = None,
    max_proposals: int = 22,
    audit_top_n: int = 15,
    min_markets: int = 5,
    dismissed_keys: Iterable[str] = (),
    excluded_slugs: Iterable[str] = (),
) -> dict[str, Any]:
    """Rank uncovered families by interest and compose top ``preview`` Kit pages + full audit."""
    ref_now = _parse_iso_dt(now) or datetime.now(timezone.utc)
    excluded_slug_set = {str(s).strip().lower() for s in excluded_slugs if str(s).strip()}
    overlap_refusals: list[tuple[Family, dict[str, Any]]] = []
    families, by_id = discover_candidate_families(
        markets,
        covered_ids=covered_ids,
        covered_public_set_names=covered_public_set_names,
        now=ref_now,
        min_markets=min_markets,
        refusals_out=overlap_refusals,
    )

    scored: list[tuple[float, Family]] = [
        (score_family_interest(fam, by_id, now=ref_now, dismissed_keys=dismissed_keys), fam)
        for fam in families
    ]
    # Kinds first, then discovered templates, then strict descending interest score (NEVER size-first)
    def _family_priority(fam: Family) -> int:
        if fam.kind == "question_kind":
            return 0
        if fam.kind == "question_template":
            return 1
        return 2

    scored.sort(
        key=lambda item: (
            _family_priority(item[1]),
            -item[0],
            item[1].fingerprint,
            item[1].label,
        )
    )

    pages: list[dict[str, Any]] = []
    audit: list[dict[str, Any]] = []
    unlinked_twins: list[dict[str, Any]] = []
    seen_unlinked_twins: set[tuple[Any, Any, Any]] = set()
    used_slugs: set[str] = set()
    used_subject_tokens: list[set[str]] = []
    _subj_noise = frozenset({"outlook", "timeline", "updates", "the", "part", "and", "for", "of", "in", "by", "on", "to"})

    audit_limit = max(audit_top_n, max_proposals * 3)
    for rank_idx, (interest, fam) in enumerate(scored, 1):
        if len(pages) >= max_proposals and rank_idx > audit_limit:
            break
        members = [by_id[mid] for mid in fam.member_ids if mid in by_id]
        kicker = resolve_kicker(members)
        if not _passes_scout_taste_and_harm(fam.label):
            outcome = {
                "accepted": False,
                "refusal_reason": "refused_scout_taste_or_harm_guard",
                "sections_built": 0,
                "variants": [],
            }
        elif any(is_settled_market(m, ref_now) for m in members):
            outcome: dict[str, Any] = {
                "accepted": False,
                "refusal_reason": "refused_contains_settled_member",
                "sections_built": 0,
                "variants": [],
            }
        else:
            outcome = propose_container_page_for_family(
                fam.label,
                members,
                now=ref_now,
                kicker=kicker,
                family_fingerprint=fam.fingerprint,
                slug_override=fam.key if fam.kind == "question_template" else None,
            )

        for tw in outcome.get("unlinked_twins") or ():
            tw_key = (tw.get("kind"), tw.get("lead_market_id"), tw.get("dropped_market_id"))
            if tw_key not in seen_unlinked_twins:
                seen_unlinked_twins.add(tw_key)
                unlinked_twins.append({"family_key": fam.key, **dict(tw)})

        entry: dict[str, Any] = {
            "rank": rank_idx,
            "family_fingerprint": fam.fingerprint,
            "kind": fam.kind,
            "key": fam.key,
            "label": fam.label,
            "kicker": kicker,
            "interest_score": interest,
            "family_size": fam.size,
            "accepted": bool(outcome.get("accepted")),
            "selected_for_preview": False,
            "refusal_reason": outcome.get("refusal_reason"),
            "variants": outcome.get("variants") or (outcome.get("page", {}).get("variants") or []),
        }
        if outcome.get("accepted") and len(pages) < max_proposals:
            page = dict(outcome["page"])
            page["interest_score"] = interest
            page["kind"] = fam.kind
            if fam.kind == "question_kind":
                page["question_kind"] = fam.key
            elif fam.kind == "question_template":
                # Preserve full template identity instead of truncating to the short headline slug.
                page["slug"] = fam.key
                page["template_slug"] = fam.key
            subj_toks = {
                t.lower() for t in re.findall(r"[A-Za-z0-9]{2,}", str(page.get("title") or ""))
                if t.lower() not in _subj_noise
            }
            dup_subj = (
                fam.kind != "question_template"
                and bool(subj_toks)
                and any(
                    subj_toks <= prev or prev <= subj_toks
                    for prev in used_subject_tokens
                )
            )
            page_slug_low = str(page.get("slug") or "").strip().lower()
            spec_excluded = False
            if fam.kind == "question_kind":
                q_spec = QUESTION_KIND_BY_KEY.get(fam.key)
                if q_spec is not None and (_spec_kept_aliases(q_spec) & excluded_slug_set):
                    spec_excluded = True
            if page["slug"] in used_slugs:
                entry["accepted"] = False
                entry["refusal_reason"] = "refused_duplicate_page_slug"
            elif (
                spec_excluded
                or page_slug_low in excluded_slug_set
                or f"roundup:machinery-{page_slug_low}" in excluded_slug_set
            ):
                entry["accepted"] = False
                entry["refusal_reason"] = "refused_already_answered"
            elif dup_subj:
                entry["accepted"] = False
                entry["refusal_reason"] = "refused_duplicate_page_subject"
            else:
                if fam.kind == "question_kind" and fam.key == "ai_open_math":
                    _attach_math_problem_notes(page, {int(m["id"]): m for m in members if m.get("id") is not None})
                if fam.kind == "question_template":
                    for m in members:
                        ext = extract_question_shape(str(m.get("name") or m.get("title") or ""))
                        if ext is not None:
                            page["question_shape"] = ext[0]
                            entry["question_shape"] = ext[0]
                            break
                used_slugs.add(page["slug"])
                if fam.kind != "question_template":
                    used_subject_tokens.append(subj_toks)
                pages.append(page)
                entry["selected_for_preview"] = True
                entry["slug"] = page["slug"]
                entry["headline"] = page["title"]
        audit.append(entry)

    scored_refusals = [
        (score_family_interest(fam, by_id, now=ref_now, dismissed_keys=dismissed_keys), fam, meta)
        for fam, meta in overlap_refusals
    ]
    scored_refusals.sort(key=lambda item: (-item[0], item[1].fingerprint, item[1].label))
    for interest, fam, meta in scored_refusals:
        members = [by_id[mid] for mid in fam.member_ids if mid in by_id]
        audit.append({
            "rank": None,
            "family_fingerprint": fam.fingerprint,
            "kind": fam.kind,
            "key": fam.key,
            "label": fam.label,
            "kicker": resolve_kicker(members),
            "interest_score": interest,
            "family_size": fam.size,
            "accepted": False,
            "selected_for_preview": False,
            "refusal_reason": meta["refusal_reason"],
            "covered_member_count": meta["covered_member_count"],
            "total_member_count": meta["total_member_count"],
            "variants": [],
        })

    return {
        "kit_page_version": 1,
        "snapshot_captured_at": ref_now.isoformat(),
        "uncovered_family_count": len(families),
        "count": len(pages),
        "pages": pages,
        "ranked_audit": audit,
        "unlinked_twins": unlinked_twins,
    }


def _market_has_price(market: Mapping[str, Any]) -> bool:
    """Return True iff the normalized market has at least one priced outcome."""
    outcomes = market.get("outcomes")
    if isinstance(outcomes, Sequence) and not isinstance(outcomes, (str, bytes)):
        for outcome in outcomes:
            if isinstance(outcome, Mapping) and outcome.get("current_probability") is not None:
                return True
    return market.get("probability") is not None or market.get("yes_probability") is not None


def _spec_kept_aliases(spec: QuestionKindSpec) -> set[str]:
    """Return every accepted kept/excluded key form for a question-kind spec.

    Preview proposals derive their page slug from ``spec.title`` (e.g.
    ``relegation-outlook``), while earlier configs/saved keys used ``spec.slug``
    (e.g. ``relegation``) or ``spec.kind``. Accept all forms so past and new
    keys refill identically.
    """
    cfg_slug = spec.slug.strip().lower()
    title_slug = re.sub(r"[^a-z0-9]+", "-", spec.title.strip().lower()).strip("-")
    aliases = {
        spec.kind.strip().lower(),
        cfg_slug,
        f"roundup:machinery-{cfg_slug}",
    }
    if title_slug:
        aliases.add(title_slug)
        aliases.add(f"roundup:machinery-{title_slug}")
    return aliases


def build_live_kept_collections(
    markets: Iterable[Any],
    *,
    kept_keys: Iterable[str] = (),
    now: datetime | None = None,
    min_markets: int = 5,
) -> dict[str, Any]:
    """Refill every owner-kept question-kind collection from tonight's open markets."""
    ref_now = _parse_iso_dt(now) or datetime.now(timezone.utc)
    kept_set = {str(k).strip().lower() for k in kept_keys if str(k).strip()}
    if not kept_set:
        return {
            "kit_page_version": 1,
            "status": "empty",
            "refilled_at": ref_now.isoformat(),
            "count": 0,
            "collections": [],
        }

    # Match kept specs by kind, configured slug, page title slug, or roundup:machinery-* forms.
    active_specs = [
        spec
        for spec in QUESTION_KIND_SPECS
        if _spec_kept_aliases(spec) & kept_set
    ]
    has_kept_templates = any("tpl-" in k or k.startswith("roundup:machinery-") for k in kept_set)
    if not active_specs and not has_kept_templates:
        return {
            "kit_page_version": 1,
            "status": "empty",
            "refilled_at": ref_now.isoformat(),
            "count": 0,
            "collections": [],
        }

    by_kind: dict[str, list[dict[str, Any]]] = defaultdict(list)
    active_kinds = {s.kind for s in active_specs}
    kept_eligible: list[dict[str, Any]] = []
    for raw in markets:
        m = normalize_market_record(raw)
        if m.get("id") is None:
            continue
        title_str = str(m.get("name") or m.get("title") or "")
        desc_str = str(m.get("description") or "") if m.get("description") else None
        if not _passes_scout_taste_and_harm(title_str, desc_str):
            continue
        if (
            str(m.get("category") or "").lower() == "game_prop"
            or m.get("event_id") is not None
            or re.search(r"\bvs\.?\s+", title_str, re.IGNORECASE)
        ):
            continue
        if is_settled_market(m, ref_now):
            continue
        if not _market_has_price(m):
            continue
        kept_eligible.append(m)
        spec = classify_question_kind(m)
        if spec is not None and spec.kind in active_kinds:
            by_kind[spec.kind].append(m)

    collections: list[dict[str, Any]] = []
    used_collection_slugs: set[str] = set()
    for spec in active_specs:
        members = by_kind.get(spec.kind, [])
        if spec.kind == "podium_chances":
            members, _ = split_podium_contests(members)
        else:
            members = filter_podium_bundling(members)
        if len(members) < min_markets:
            continue
        fam = Family(
            kind="question_kind",
            key=spec.kind,
            label=spec.title,
            member_ids=tuple(sorted(int(m["id"]) for m in members)),
            first_created_at=ref_now,
        )
        outcome = propose_container_page_for_family(
            spec.title,
            members,
            now=ref_now,
            kicker=spec.kicker,
            family_fingerprint=fam.fingerprint,
        )
        if not outcome.get("accepted"):
            continue
        page = dict(outcome["page"])
        page["state"] = "live"
        page["kind"] = "question_kind"
        page["question_kind"] = spec.kind
        page["refilled_at"] = ref_now.isoformat()
        page["interest_score"] = score_family_interest(
            fam,
            {int(m["id"]): m for m in members},
            now=ref_now,
        )
        if spec.kind == "ai_open_math":
            _attach_math_problem_notes(page, {int(m["id"]): m for m in members if m.get("id") is not None})
        used_collection_slugs.add(str(page.get("slug") or ""))
        collections.append(page)

    if has_kept_templates and kept_eligible:
        min_ev = min(3, max(1, int(min_markets)))
        for tpl in mine_question_shapes(
            kept_eligible,
            min_markets=min_markets,
            min_slots=max(3, min(4, int(min_markets))),
            min_events=min_ev,
            skip_market=lambda mk: classify_question_kind(mk) is not None,
            distinct_event_fn=_distinct_event_key,
            kicker_fn=resolve_kicker,
            now=ref_now,
        ):
            tpl_slug = str(tpl["slug"]).lower()
            # Match kept templates strictly on full template identity, never the truncated headline slug.
            if not ({tpl_slug, f"roundup:machinery-{tpl_slug}"} & kept_set):
                continue
            members = tpl["members"]
            fam = Family(
                kind="question_template",
                key=str(tpl["slug"]),
                label=str(tpl["title"]),
                member_ids=tuple(tpl["member_ids"]),
                first_created_at=ref_now,
            )
            outcome = propose_container_page_for_family(
                str(tpl["title"]),
                members,
                now=ref_now,
                kicker=str(tpl["kicker"]),
                family_fingerprint=fam.fingerprint,
                slug_override=str(tpl["slug"]),
            )
            if not outcome.get("accepted"):
                continue
            page = dict(outcome["page"])
            page["slug"] = str(tpl["slug"])
            page["template_slug"] = str(tpl["slug"])
            if str(page.get("slug") or "") in used_collection_slugs:
                continue
            page["state"] = "live"
            page["kind"] = "question_template"
            page["question_shape"] = tpl["shape"]
            page["refilled_at"] = ref_now.isoformat()
            page["interest_score"] = score_family_interest(
                fam,
                {int(m["id"]): m for m in members},
                now=ref_now,
            )
            used_collection_slugs.add(str(page.get("slug") or ""))
            collections.append(page)

    collections.sort(key=lambda p: (-float(p.get("interest_score") or 0.0), str(p.get("slug") or "")))
    return {
        "kit_page_version": 1,
        "status": "live" if collections else "empty",
        "refilled_at": ref_now.isoformat(),
        "count": len(collections),
        "collections": collections,
    }

