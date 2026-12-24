"""Daily Discover real-card labeling set and per-helper category limits (#14562, 604: A).

Builds each day's "Keep, fix or drop" set from the latest captured signed-out
Discover ``RankingSlateSnapshot``, filters by any owner-assigned category limit,
never repeats a card a helper already answered, and mixes 2 planted-mistake and
2 known-clean hidden check cards from matching categories.
"""

from __future__ import annotations

import copy
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import re
from typing import Any, Iterable, Mapping, Sequence
import unicodedata
from zoneinfo import ZoneInfo

from app.utils.graded_card import rendered_percent as _shared_rendered_percent
from app.utils.label_batch_mixing import (
    extract_bundle_key_market_ids,
    extract_item_market_keys,
    mix_batch_items,
    parse_positive_int_id,
    separate_market_repeats,
)

MAX_DAILY_SLATE_AGE_HOURS = 48
STALE_SLATE_REFUSAL_MESSAGE = "No fresh cards to check yet"

LABEL_CATEGORY_OPTIONS: tuple[str, ...] = (
    "sports",
    "politics",
    "economics",
    "entertainment",
    "tech",
    "culture",
    "weather",
)

LABEL_CATEGORY_LABELS: dict[str, str] = {
    "sports": "Sports",
    "politics": "Politics",
    "economics": "Economics",
    "entertainment": "Entertainment",
    "tech": "Tech",
    "culture": "Culture",
    "weather": "Weather",
}

DAILY_TRIAGE_PREFIX = "label-triage-daily-"
DEFAULT_DAILY_REAL_LIMIT = 15
DEFAULT_DAILY_PLANTED_LIMIT = 2
DEFAULT_DAILY_CLEAN_LIMIT = 2

_DAILY_TZ = ZoneInfo("America/Los_Angeles")
_DATE_BATCH_RE = re.compile(r"^label-triage-daily-(\d{4}-\d{2}-\d{2})$")
_PLACEHOLDER_TOKEN_RE = re.compile(r"<(?:\s*/?\s*[A-Za-z!]|\s*>)[^<>]*>")
_HTML_LT_RE = re.compile(r"&lt;|&#0*60;|&#x0*3c;", re.IGNORECASE)
_HTML_GT_RE = re.compile(r"&gt;|&#0*62;|&#x0*3e;", re.IGNORECASE)
_NA_SLASH_RE = re.compile(r"(^|[^A-Za-z0-9])n\s*/\s*a(?=$|[^A-Za-z0-9])", re.IGNORECASE)
_SLASH_SEP_RE = re.compile(r"[\s/]+")
_FILLER_LO_CHARS: frozenset[str] = frozenset("\u115f\u1160\u3164\uffa0")
_PLACEHOLDER_WORDS: frozenset[str] = frozenset(
    {
        "tbd",
        "tba",
        "tbc",
        "na",
        "none",
        "null",
        "undefined",
        "nan",
        "empty",
        "placeholder",
        "untitled",
        "todo",
        "lorem",
        "ipsum",
        "loremipsum",
    }
)


def _strip_format_and_fillers(text: str) -> str:
    return "".join(
        ch
        for ch in text
        if unicodedata.category(ch) != "Cf" and ch not in _FILLER_LO_CHARS
    )


def _strip_bracket_tokens(text: str) -> str:
    current = text
    for _ in range(16):
        updated = _PLACEHOLDER_TOKEN_RE.sub(" ", current)
        if updated == current:
            return updated
        current = updated
    return current


def is_placeholder_card_text(value: Any) -> bool:
    """Return True when card text has no usable words by the Call 379 shared rule."""
    raw = str(value or "")
    step1 = _strip_bracket_tokens(raw)
    step2 = _strip_format_and_fillers(step1)
    normalized = unicodedata.normalize("NFKC", step2)
    decoded = _HTML_GT_RE.sub(">", _HTML_LT_RE.sub("<", normalized))
    step3 = _strip_bracket_tokens(_strip_format_and_fillers(decoded))
    if not any(unicodedata.category(ch)[0] in ("L", "N") for ch in step3):
        return True
    folded_slashes = _NA_SLASH_RE.sub(r"\1na", step3)
    words: list[str] = []
    for token in _SLASH_SEP_RE.split(folded_slashes):
        cleaned_word = "".join(
            ch for ch in token.lower() if unicodedata.category(ch)[0] in ("L", "N")
        )
        if cleaned_word:
            words.append(cleaned_word)
    if not words:
        return True
    if all(word in _PLACEHOLDER_WORDS for word in words):
        return True
    return "".join(words) in _PLACEHOLDER_WORDS


def item_lacks_card_words(item: Mapping[str, Any]) -> bool:
    """Return True when a labeling item's rendered card carries no usable words (Call 372)."""
    card = item.get("card")
    if not isinstance(card, Mapping):
        return True
    if "card_a" in card or "card_b" in card:
        for side_key in ("card_a", "card_b"):
            side = card.get(side_key)
            if not isinstance(side, Mapping):
                return True
            if is_placeholder_card_text(side.get("title")) and is_placeholder_card_text(
                side.get("headline")
            ):
                return True
        return False
    return is_placeholder_card_text(card.get("title")) and is_placeholder_card_text(
        card.get("headline")
    )

_SPORTS_TOKENS: frozenset[str] = frozenset(
    {
        "sport",
        "sports",
        "nfl",
        "nba",
        "mlb",
        "nhl",
        "wnba",
        "ncaab",
        "ncaaf",
        "ncaaw",
        "baseball",
        "basketball",
        "football",
        "hockey",
        "soccer",
        "golf",
        "pga",
        "lpga",
        "tennis",
        "atp",
        "wta",
        "mma",
        "ufc",
        "boxing",
        "f1",
        "nascar",
        "motorsport",
        "cricket",
        "rugby",
        "chess",
        "darts",
        "poker",
        "esports",
        "olympics",
    }
)
_CATEGORY_ALIASES: dict[str, str] = {
    "politics": "politics",
    "political": "politics",
    "election": "politics",
    "elections": "politics",
    "government": "politics",
    "us politics": "politics",
    "world": "politics",
    "geopolitics": "politics",
    "us": "politics",
    "economics": "economics",
    "economic": "economics",
    "economy": "economics",
    "finance": "economics",
    "financial": "economics",
    "business": "economics",
    "markets": "economics",
    "macro": "economics",
    "fed": "economics",
    "stocks": "economics",
    "entertainment": "entertainment",
    "movies": "entertainment",
    "movie": "entertainment",
    "film": "entertainment",
    "music": "entertainment",
    "tv": "entertainment",
    "television": "entertainment",
    "awards": "entertainment",
    "oscars": "entertainment",
    "grammys": "entertainment",
    "box_office": "entertainment",
    "box office": "entertainment",
    "tech": "tech",
    "technology": "tech",
    "ai": "tech",
    "science": "tech",
    "software": "tech",
    "space": "tech",
    "culture": "culture",
    "pop_culture": "culture",
    "pop culture": "culture",
    "celebrity": "culture",
    "lifestyle": "culture",
    "society": "culture",
    "weather": "weather",
    "climate": "weather",
}


def normalize_label_category(raw: str | None) -> str | None:
    """Map any category or sport tag string into one of the 7 helper categories."""
    cleaned = " ".join(str(raw or "").strip().lower().replace("_", " ").replace("-", " ").split())
    if not cleaned:
        return None
    if cleaned in _SPORTS_TOKENS or any(cleaned.startswith(f"{tok} ") for tok in _SPORTS_TOKENS):
        return "sports"
    underscored = cleaned.replace(" ", "_")
    if cleaned in _CATEGORY_ALIASES:
        return _CATEGORY_ALIASES[cleaned]
    if underscored in _CATEGORY_ALIASES:
        return _CATEGORY_ALIASES[underscored]
    for tok in cleaned.split():
        if tok in _SPORTS_TOKENS:
            return "sports"
    return None


def normalize_allowed_categories(
    raw: Any,
    *,
    strict: bool = False,
) -> list[str] | None:
    """Normalize a helper's allowed category list; empty/None means unrestricted."""
    if raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
            raw_seq = parsed if isinstance(parsed, list) else [p for p in text.split(",") if p.strip()]
        except json.JSONDecodeError:
            raw_seq = [p for p in text.split(",") if p.strip()]
    elif isinstance(raw, (list, tuple, set)):
        raw_seq = list(raw)
    else:
        if strict:
            raise ValueError("label_allowed_categories must be a list of categories or null")
        return None

    selected: set[str] = set()
    unknown: list[str] = []
    for entry in raw_seq:
        text = str(entry or "").strip()
        if not text:
            continue
        norm = normalize_label_category(text)
        if norm is None or norm not in LABEL_CATEGORY_OPTIONS:
            unknown.append(text)
        else:
            selected.add(norm)
    if strict and unknown:
        raise ValueError(
            f"Unknown label categories: {', '.join(unknown)}. "
            f"Allowed: {', '.join(LABEL_CATEGORY_OPTIONS)}"
        )
    if not selected:
        return None
    return [cat for cat in LABEL_CATEGORY_OPTIONS if cat in selected]


def utc_now() -> datetime:
    """Single UTC clock hook for daily set generation & tests."""
    return datetime.now(timezone.utc)


def today_daily_date_str(now: datetime | None = None) -> str:
    """Return today's Pacific date string (`YYYY-MM-DD`) for the daily card set."""
    current = now or utc_now()
    return current.astimezone(_DAILY_TZ).strftime("%Y-%m-%d")


def slate_captured_at(slate: Mapping[str, Any] | None) -> datetime | None:
    """Parse ``slate['captured_at']`` as timezone-aware UTC ``datetime``, or ``None``."""
    if not isinstance(slate, Mapping):
        return None
    raw = str(slate.get("captured_at") or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def slate_age_ok(
    slate: Mapping[str, Any] | None,
    *,
    now: datetime | None = None,
    max_age_hours: int = MAX_DAILY_SLATE_AGE_HOURS,
) -> bool:
    """Return True iff the slate has a valid capture time within ``max_age_hours``."""
    cap_dt = slate_captured_at(slate)
    if cap_dt is None:
        return False
    now_utc = (now or utc_now()).astimezone(timezone.utc)
    return (now_utc - cap_dt) <= timedelta(hours=max_age_hours)


def slate_day_str(slate: Mapping[str, Any] | None, fallback_day: str) -> str:
    """Return the slate's own Pacific ``YYYY-MM-DD`` date, falling back only when absent."""
    cap_dt = slate_captured_at(slate)
    if cap_dt is None:
        return fallback_day
    return cap_dt.astimezone(_DAILY_TZ).strftime("%Y-%m-%d")


def daily_triage_batch_id(day: date | datetime | str) -> str:
    """Format canonical daily batch id ``label-triage-daily-YYYY-MM-DD``."""
    if isinstance(day, datetime):
        day_str = day.astimezone(_DAILY_TZ).strftime("%Y-%m-%d")
    elif isinstance(day, date):
        day_str = day.strftime("%Y-%m-%d")
    else:
        day_str = str(day).strip()
    return f"{DAILY_TRIAGE_PREFIX}{day_str}"


def parse_daily_triage_date(batch_id: str | None) -> str | None:
    """Extract ``YYYY-MM-DD`` from a daily batch id, or return ``None``."""
    match = _DATE_BATCH_RE.match(str(batch_id or "").strip())
    if not match:
        return None
    raw_date = match.group(1)
    try:
        datetime.strptime(raw_date, "%Y-%m-%d")
    except ValueError:
        return None
    return raw_date


def _make_daily_triage_item(
    *,
    item_key: str,
    title: str,
    headline: str | None,
    category: str,
    date_line: str,
    layout: str,
    preview_rows: list[dict[str, Any]],
    what_to_check: list[str],
    source: str = "",
    **extra: Any,
) -> dict[str, Any]:
    return {
        "item_key": item_key,
        "kind": "keep_fix_drop",
        "prompt": "Great, keep, fix, dull, or drop this card?",
        "card": {
            "title": title,
            "headline": headline,
            "source": source,
            "category": category,
            "date_line": date_line,
            "layout": layout,
            "preview_rows": preview_rows,
            "footer_note": None,
            "probability_text": None,
            "outcomes": [row["label"] for row in preview_rows],
            "issue_context": "",
            "what_to_check": what_to_check,
        },
        **extra,
    }


def _row(label: str, pct: int) -> dict[str, Any]:
    return {"label": label, "percent": pct}


REAL_CARD_WHAT_TO_CHECK_FUTURES = (
    "Check if title, headline, and printed percentages read cleanly for a casual reader."
)



# Planted-mistake and known-clean hidden checks covering every helper category so
# even single-category accounts receive 2 planted + 2 known-clean checks.
DAILY_TRIAGE_PLANTED_CHECKS: tuple[dict[str, Any], ...] = (
    _make_daily_triage_item(
        item_key="triage:daily_nba_west_conference",
        title="NBA Western Conference Winner",
        headline="Oklahoma City surged to 48% after",
        category="Sports",
        date_line="2027 Playoffs",
        layout="rows",
        preview_rows=[_row("Oklahoma City", 48), _row("Denver", 24)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="fix",
        accepted_catch_answers=("fix", "drop"),
        check_explanation="Planted mistake: sports headline cuts off mid-sentence ('...after').",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_nfl_sunday_gossip",
        title="NFL player engagement announcement before Sunday kickoff?",
        headline="31% chance this week",
        category="Sports",
        date_line="Dec 2026",
        layout="binary",
        preview_rows=[_row("Yes", 31), _row("No", 69)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="drop",
        accepted_catch_answers=("drop", "fix"),
        check_explanation="Planted mistake: relationship gossip does not belong in Discover sports cards.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_house_infrastructure",
        title="House floor vote on infrastructure bill?",
        headline="House passage odds climbed to 61% after",
        category="Politics",
        date_line="Dec 31, 2026",
        layout="binary",
        preview_rows=[_row("Yes", 61), _row("No", 39)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="fix",
        accepted_catch_answers=("fix", "drop"),
        check_explanation="Planted mistake: truncated headline ('...after') needs fixing.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_social_poll_replies",
        title="Will a random social poll hit 1,000 replies before midnight?",
        headline="Low-signal online poll question",
        category="Politics",
        date_line="Dec 2026",
        layout="binary",
        preview_rows=[_row("Yes", 50), _row("No", 50)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="drop",
        accepted_catch_answers=("drop", "fix"),
        check_explanation="Planted mistake: social poll filler does not belong in Discover.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_fed_june_cutoff",
        title="Federal Reserve June Decision",
        headline="Rate cut odds jumped to 64% after",
        category="Economics",
        date_line="June 2027",
        layout="binary",
        preview_rows=[_row("Yes", 64), _row("No", 36)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="fix",
        accepted_catch_answers=("fix", "drop"),
        check_explanation="Planted mistake: headline cuts off mid-sentence ('...after').",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_rates_vague",
        title="Will something happen to interest rates?",
        headline="Yes vs No",
        category="Economics",
        date_line="2027",
        layout="binary",
        preview_rows=[_row("Yes", 50), _row("No", 50)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="drop",
        accepted_catch_answers=("drop", "fix"),
        check_explanation="Planted mistake: vague question with no central bank, meeting, or threshold.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_award_season_breakup",
        title="Celebrity breakup rumored before award season?",
        headline="29% chance before Dec 31",
        category="Entertainment",
        date_line="Dec 31, 2026",
        layout="binary",
        preview_rows=[_row("Yes", 29), _row("No", 71)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="drop",
        accepted_catch_answers=("drop", "fix"),
        check_explanation="Planted mistake: celebrity breakup gossip should be caught for Drop (or Fix).",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_oscars_best_picture_2027",
        title="Oscars Best Picture Winner",
        headline="Front-runner odds rose to 53% after",
        category="Entertainment",
        date_line="2027 Oscars",
        layout="rows",
        preview_rows=[_row("The Odyssey", 53), _row("Hamnet", 21)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="fix",
        accepted_catch_answers=("fix", "drop"),
        check_explanation="Planted mistake: headline ends mid-sentence ('...after').",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_chip_export_match_act",
        title="China Chip Manufacturing Export Restrictions become law?",
        headline="China Chip Manufacturing Export Restrictions (MATCH... shifted since Nov 19",
        category="Tech",
        date_line="Jan 1, 2028",
        layout="binary",
        preview_rows=[_row("Yes", 56), _row("No", 44)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="fix",
        accepted_catch_answers=("fix", "drop"),
        check_explanation="Planted mistake: truncated ellipsis headline ('MATCH...') needs fixing.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_memecoin_ai_bio",
        title="Will a meme coin mention AI in its bio today?",
        headline="Trivial micro-token filler",
        category="Tech",
        date_line="Dec 2026",
        layout="binary",
        preview_rows=[_row("Yes", 12), _row("No", 88)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="drop",
        accepted_catch_answers=("drop", "fix"),
        check_explanation="Planted mistake: trivial token chatter should be dropped.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_reunion_unfollow",
        title="Reality TV contestant Instagram unfollow before reunion?",
        headline="34% chance this week",
        category="Culture",
        date_line="Dec 2026",
        layout="binary",
        preview_rows=[_row("Yes", 34), _row("No", 66)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="drop",
        accepted_catch_answers=("drop", "fix"),
        check_explanation="Planted mistake: social-media unfollow gossip should be dropped.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_time_person_2026",
        title="TIME Person of the Year 2026",
        headline="Top nominee climbed to 41% following",
        category="Culture",
        date_line="Dec 2026",
        layout="rows",
        preview_rows=[_row("AI Researchers", 41), _row("Nvidia CEO", 22)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="fix",
        accepted_catch_answers=("fix", "drop"),
        check_explanation="Planted mistake: headline cuts off mid-thought ('...following').",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_nyc_snowfall_weekend",
        title="New York City Snowfall Above 4 Inches This Weekend",
        headline="Snowstorm odds rose to 58% after",
        category="Weather",
        date_line="Dec 2026",
        layout="binary",
        preview_rows=[_row("Yes", 58), _row("No", 42)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="fix",
        accepted_catch_answers=("fix", "drop"),
        check_explanation="Planted mistake: truncated headline ('...after') needs fixing.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_rain_somewhere_vague",
        title="Will it rain somewhere?",
        headline="50% chance",
        category="Weather",
        date_line="Dec 2026",
        layout="binary",
        preview_rows=[_row("Yes", 50), _row("No", 50)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="drop",
        accepted_catch_answers=("drop", "fix"),
        check_explanation="Planted mistake: missing location and timeframe makes card unfit for Discover.",
    ),
)

DAILY_TRIAGE_CLEAN_CHECKS: tuple[dict[str, Any], ...] = (
    _make_daily_triage_item(
        item_key="triage:daily_major_awards_2027",
        title="Major Championships 2027",
        headline="Jeremiah Smith for the Heisman Trophy is at 86%, with Victor Wembanyama for NBA MVP at 51%",
        category="Sports",
        date_line="2027 Awards",
        layout="rows",
        preview_rows=[
            _row("Jeremiah Smith · Heisman", 86),
            _row("Victor Wembanyama · NBA MVP", 51),
        ],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: crisp sports awards summary with clear names and percentages.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_stanley_cup_2027",
        title="Team to win the 2027 Stanley Cup?",
        headline="Colorado Avalanche lead at 18%",
        category="Sports",
        date_line="Jun 2027",
        layout="rows",
        preview_rows=[_row("Colorado Avalanche", 18), _row("Florida Panthers", 15)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: plain championship contenders and rounded percentages.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_spain_general_election",
        title="Spain General Election Winner",
        headline="PSOE leads at 98%",
        category="Politics",
        date_line="2027 Election",
        layout="rows",
        preview_rows=[_row("PSOE", 98), _row("PP", 2)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: clear election title, contenders, and plain percentages.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_house_control_2028",
        title="Which party wins the House in 2028?",
        headline="Democrats lead at 56% vs Republicans at 44%",
        category="Politics",
        date_line="Nov 2028",
        layout="binary",
        preview_rows=[_row("Democrats", 56), _row("Republicans", 44)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: straightforward chamber control market with named date.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_us_cpi_2027",
        title="US Annual Inflation Below 2.5% in Q1 2027?",
        headline="Yes leads at 62%",
        category="Economics",
        date_line="Mar 2027",
        layout="binary",
        preview_rows=[_row("Yes", 62), _row("No", 38)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: clear macro threshold with specific period.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_us_recession_2027",
        title="US Recession Declared in 2027?",
        headline="No leads at 73%",
        category="Economics",
        date_line="Dec 31, 2027",
        layout="binary",
        preview_rows=[_row("Yes", 27), _row("No", 73)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: concrete economic outlook market with clean probabilities.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_stage_screen_2027",
        title="Stage & Screen Milestones",
        headline="Tame Impala headlining Coachella 2027 is at 99%, with Timothée Chalamet hosting SNL at 98%",
        category="Entertainment",
        date_line="2027 Season",
        layout="rows",
        preview_rows=[
            _row("Tame Impala headlines Coachella", 99),
            _row("Timothée Chalamet hosts SNL", 98),
        ],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: crisp entertainment roundup with exact names and probabilities.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_taylor_album_2027",
        title="Taylor Swift releases a studio album in 2027?",
        headline="Yes leads at 67%",
        category="Entertainment",
        date_line="Dec 31, 2027",
        layout="binary",
        preview_rows=[_row("Yes", 67), _row("No", 33)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: unambiguous music release market with plain percentages.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_chatbot_arena_2026",
        title="Which AI lab leads Chatbot Arena at year end?",
        headline="Anthropic leads at 44% ahead of OpenAI at 37%",
        category="Tech",
        date_line="Dec 31, 2026",
        layout="rows",
        preview_rows=[_row("Anthropic", 44), _row("OpenAI", 37), _row("Google DeepMind", 19)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: clear tech benchmark market with plain contenders.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_starship_orbital_2027",
        title="SpaceX Starship completes orbital refueling test in 2027?",
        headline="Yes leads at 68%",
        category="Tech",
        date_line="Dec 31, 2027",
        layout="binary",
        preview_rows=[_row("Yes", 68), _row("No", 32)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: specific space milestone with clean binary odds.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_fide_world_chess_2027",
        title="FIDE World Chess Champion 2027",
        headline="Gukesh Dommaraju leads at 55%",
        category="Culture",
        date_line="2027 Championship",
        layout="rows",
        preview_rows=[_row("Gukesh Dommaraju", 55), _row("Fabiano Caruana", 23)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: crisp championship card with plain names and percentages.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_oxford_word_2026",
        title="Oxford Word of the Year 2026",
        headline="Top shortlist contender leads at 46%",
        category="Culture",
        date_line="Dec 2026",
        layout="rows",
        preview_rows=[_row("Slop", 46), _row("Brain rot", 28)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: engaging cultural market with clean percentages.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_nyc_high_temp_dec15",
        title="New York City High Temperature on Dec 15 Exceeds 45°F?",
        headline="Yes leads at 61%",
        category="Weather",
        date_line="Dec 15, 2026",
        layout="binary",
        preview_rows=[_row("Yes", 61), _row("No", 39)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: exact city, temperature threshold, and calendar date.",
    ),
    _make_daily_triage_item(
        item_key="triage:daily_atlantic_hurricane_2027",
        title="Above-average 2027 Atlantic hurricane season?",
        headline="Yes leads at 54%",
        category="Weather",
        date_line="Nov 30, 2027",
        layout="binary",
        preview_rows=[_row("Yes", 54), _row("No", 46)],
        what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: standard seasonal climate outlook with clear probabilities.",
    ),
)


def extract_item_categories(item: Mapping[str, Any]) -> list[str]:
    """Extract normalized canonical category strings from any unified label card item."""
    card = item.get("card")
    if not isinstance(card, Mapping):
        return []
    raw_values: list[str] = []
    if card.get("category"):
        raw_values.append(str(card["category"]))
    for nested_key in ("card_a", "card_b"):
        nested = card.get(nested_key)
        if isinstance(nested, Mapping) and nested.get("category"):
            raw_values.append(str(nested["category"]))
    cats: list[str] = []
    for raw in raw_values:
        norm = normalize_label_category(raw)
        if norm and norm not in cats:
            cats.append(norm)
    return cats


def item_matches_allowed_categories(
    item: Mapping[str, Any],
    allowed_categories: Iterable[str] | None,
) -> bool:
    """Return True iff the item has no restricted categories outside ``allowed_categories``."""
    allowed = normalize_allowed_categories(list(allowed_categories) if allowed_categories else None)
    if not allowed:
        return True
    item_cats = extract_item_categories(item)
    if not item_cats:
        return False
    allowed_set = set(allowed)
    return all(cat in allowed_set for cat in item_cats)


def filter_batch_spec_by_categories(
    spec: Mapping[str, Any],
    allowed_categories: Iterable[str] | None,
) -> dict[str, Any]:
    """Return a copy of a static batch spec filtered to ``allowed_categories``."""
    allowed = normalize_allowed_categories(list(allowed_categories) if allowed_categories else None)
    if not allowed:
        return dict(spec)
    out = dict(spec)
    for list_key in ("real_items", "planted_items", "known_clean_items"):
        out[list_key] = [
            item
            for item in (spec.get(list_key) or ())
            if item_matches_allowed_categories(item, allowed)
        ]
    return out


def _as_percent(raw_prob: Any, raw_percent: Any = None) -> int | None:
    if isinstance(raw_percent, (int, float)) and not isinstance(raw_percent, bool):
        rp = float(raw_percent)
        if math.isfinite(rp):
            return max(0, min(100, int(math.floor(rp + 0.5))))
    if isinstance(raw_prob, (int, float)) and not isinstance(raw_prob, bool):
        val = float(raw_prob)
        if not math.isfinite(val):
            return None
        if val <= 1.0 + 1e-6:
            return _shared_rendered_percent(max(0.0, min(1.0, val)))
        return max(0, min(100, int(math.floor(val + 0.5))))
    return None


def _short_date_line(raw: Any, fallback: str = "Discover") -> str:
    text = str(raw or "").strip()
    if not text:
        return fallback
    if len(text) >= 10 and text[4:5] == "-" and text[7:8] == "-":
        return text[:10]
    return text[:40]


# Matches frontend/components/discover/FuturesCard.tsx (`AT_LEAST_RUNG_RE` & `HEATMAP_MAX_RUNGS`).
_AT_LEAST_RUNG_RE = re.compile(
    r"^(?:above|over|at\s+least|more\s+than|≥|>)\s*\S|\+$|\bor\s+(?:more|higher|above)$",
    re.IGNORECASE,
)
_HEATMAP_MAX_RUNGS = 8

# Matches frontend/lib/discover/heroOutcome.ts (`NEGATION_PREFIX`, `MIN_RESTATEMENT_CHARS`,
# `TITLE_DEADLINE`, `OUTCOME_DATE`).
_NEGATION_PREFIX_RE = re.compile(r"^\s*(?:no|not)\s*[:\-–—]?\s+", re.IGNORECASE)
_MIN_RESTATEMENT_CHARS = 4
_MONTHS_PATTERN = (
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)
_PREPS_PATTERN = r"on\s+or\s+before|prior\s+to|before|by|through"
_TITLE_LEAD_PATTERN = rf"({_PREPS_PATTERN})\s+(?:(?:the\s+)?end\s+of\s+|the\s+)?"
_YEAR_TOKEN_PATTERN = r"(?:19|20)\d{2}"
_EXPLICIT_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_MONTH_NUM_ABBR = ("", "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH_INDEX_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_TITLE_DEADLINE_ISO_RE = re.compile(
    rf"\b{_TITLE_LEAD_PATTERN}({_YEAR_TOKEN_PATTERN})[-/](0?[1-9]|1[0-2])[-/](0?[1-9]|[12]\d|3[01])\b",
    re.IGNORECASE,
)
_TITLE_DEADLINE_DAY_RE = re.compile(
    rf"\b{_TITLE_LEAD_PATTERN}({_MONTHS_PATTERN})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s*(\d{{4}}))?\b",
    re.IGNORECASE,
)
_TITLE_DEADLINE_DAY_FIRST_RE = re.compile(
    rf"\b{_TITLE_LEAD_PATTERN}(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTHS_PATTERN})\.?(?:,?\s*({_YEAR_TOKEN_PATTERN}))?\b",
    re.IGNORECASE,
)
_YEAR_FLEX_PATTERN = r"(?:19|20)\d{2}|\d{2}"
_TITLE_DEADLINE_SLASH_RE = re.compile(
    rf"\b{_TITLE_LEAD_PATTERN}(\d{{1,2}})/(\d{{1,2}})(?:/({_YEAR_FLEX_PATTERN}))?(?!\s*%)(?![/\d])\b",
    re.IGNORECASE,
)
_TITLE_DEADLINE_NUM_HYPHEN_RE = re.compile(
    rf"\b{_TITLE_LEAD_PATTERN}(\d{{1,2}})-(\d{{1,2}})-({_YEAR_FLEX_PATTERN})(?![-\d])\b",
    re.IGNORECASE,
)
_TITLE_DEADLINE_ISO_YM_RE = re.compile(
    rf"\b{_TITLE_LEAD_PATTERN}({_YEAR_TOKEN_PATTERN})-(0?[1-9]|1[0-2])(?![-/]\d)\b",
    re.IGNORECASE,
)
_TITLE_DEADLINE_MONTH_RE = re.compile(
    rf"\b{_TITLE_LEAD_PATTERN}({_MONTHS_PATTERN})\.?(?:,?\s*({_YEAR_TOKEN_PATTERN}))?(?!\s+\d{{1,2}}\b)\b",
    re.IGNORECASE,
)
_TITLE_DEADLINE_YEAR_RE = re.compile(
    rf"\b{_TITLE_LEAD_PATTERN}({_YEAR_TOKEN_PATTERN})(?![-/]\d)\b",
    re.IGNORECASE,
)
_OUTCOME_DATE_ISO_RE = re.compile(
    rf"^\s*(?:({_PREPS_PATTERN})\s+)?({_YEAR_TOKEN_PATTERN})[-/](0?[1-9]|1[0-2])[-/](0?[1-9]|[12]\d|3[01])(?:\s+(or\s+earlier|or\s+before))?\s*$",
    re.IGNORECASE,
)
_OUTCOME_DATE_DAY_RE = re.compile(
    rf"^\s*(?:({_PREPS_PATTERN})\s+)?({_MONTHS_PATTERN})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:\s*,?\s*(\d{{4}}))?(?:\s+(or\s+earlier|or\s+before))?\s*$",
    re.IGNORECASE,
)
_OUTCOME_DATE_DAY_FIRST_RE = re.compile(
    rf"^\s*(?:({_PREPS_PATTERN})\s+)?(?:the\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTHS_PATTERN})\.?(?:\s*,?\s*({_YEAR_TOKEN_PATTERN}))?(?:\s+(or\s+earlier|or\s+before))?\s*$",
    re.IGNORECASE,
)
_OUTCOME_DATE_SLASH_RE = re.compile(
    rf"^\s*(?:({_PREPS_PATTERN})\s+)?(\d{{1,2}})/(\d{{1,2}})(?:/({_YEAR_FLEX_PATTERN}))?(?:\s+(or\s+earlier|or\s+before))?\s*$",
    re.IGNORECASE,
)
_OUTCOME_DATE_NUM_HYPHEN_RE = re.compile(
    rf"^\s*(?:({_PREPS_PATTERN})\s+)?(\d{{1,2}})-(\d{{1,2}})-({_YEAR_FLEX_PATTERN})(?:\s+(or\s+earlier|or\s+before))?\s*$",
    re.IGNORECASE,
)
_OUTCOME_DATE_ISO_YM_RE = re.compile(
    rf"^\s*(?:({_PREPS_PATTERN})\s+)?({_YEAR_TOKEN_PATTERN})-(0?[1-9]|1[0-2])(?:\s+(or\s+earlier|or\s+before))?\s*$",
    re.IGNORECASE,
)
_OUTCOME_DATE_MONTH_RE = re.compile(
    rf"^\s*(?:({_PREPS_PATTERN})\s+)?({_MONTHS_PATTERN})\.?(?:\s*,?\s*({_YEAR_TOKEN_PATTERN}))?(?:\s+(or\s+earlier|or\s+before))?\s*$",
    re.IGNORECASE,
)
_OUTCOME_DATE_YEAR_RE = re.compile(
    rf"^\s*(?:({_PREPS_PATTERN})\s+)?({_YEAR_TOKEN_PATTERN})(?:\s+(or\s+earlier|or\s+before))?\s*$",
    re.IGNORECASE,
)
_TITLE_DEADLINE_RE = _TITLE_DEADLINE_DAY_RE
_OUTCOME_DATE_RE = _OUTCOME_DATE_DAY_RE
_INCLUSIVE_DEADLINE_QUALIFIERS = frozenset({"by", "on or before", "through", "or earlier", "or before"})
_STRICT_DEADLINE_QUALIFIERS = frozenset({"before", "prior to"})
_AMBIGUOUS_DATE_LEG: Mapping[str, Any] = {"__ambiguous_date_leg__": True}


def _qualifiers_compatible(title_prep: str, outcome_prep: str | None, outcome_tail: str | None = None) -> bool:
    quals = [q for q in (outcome_prep, outcome_tail) if q]
    if not quals:
        return True
    for raw_q in quals:
        norm_out = " ".join(raw_q.lower().split())
        if title_prep in _INCLUSIVE_DEADLINE_QUALIFIERS:
            if norm_out not in _INCLUSIVE_DEADLINE_QUALIFIERS:
                return False
        elif title_prep in _STRICT_DEADLINE_QUALIFIERS:
            if norm_out not in _STRICT_DEADLINE_QUALIFIERS:
                return False
        elif norm_out != title_prep:
            return False
    return True


def _normalize_outcome_name(name: Any) -> str:
    return re.sub(r"\s*(?:\.{3}|…)\s*$", "", str(name or "")).strip().lower()


def _negates_outcome(negative: Mapping[str, Any], affirmative: Mapping[str, Any]) -> bool:
    neg = _normalize_outcome_name(negative.get("name") or negative.get("label"))
    aff = _normalize_outcome_name(affirmative.get("name") or affirmative.get("label"))
    if not neg or not aff:
        return False
    if neg == "no" and aff == "yes":
        return True
    marker = _NEGATION_PREFIX_RE.match(neg)
    if not marker:
        return False
    restatement = neg[marker.end():].strip()
    if len(restatement) < _MIN_RESTATEMENT_CHARS:
        return False
    return restatement.startswith(aff) or aff.startswith(restatement)


def _month_day_key(month: str, day: str) -> str:
    return f"{month[:3].lower()} {int(day)}"


def _expand_year(raw: str) -> int:
    n = int(raw)
    if len(raw) == 2:
        return 2000 + n if n <= 69 else 1900 + n
    return n


def _parse_slash_parts(raw_a: str, raw_b: str) -> tuple[int, int] | None:
    a, b = int(raw_a), int(raw_b)
    if 1 <= a <= 12 and 1 <= b <= 31:
        return (a, b)
    if 13 <= a <= 31 and 1 <= b <= 12:
        return (b, a)
    return None


def _parse_title_deadline(title: str | None) -> dict[str, Any] | None:
    s = re.sub(r"\s*\(\s*((?:19|20)\d{2})\s*\)", r" \1", str(title or ""))
    m = _TITLE_DEADLINE_ISO_RE.search(s)
    if m:
        year, month, day = int(m.group(2)), int(m.group(3)), int(m.group(4))
        return {"prep": m.group(1), "key": f"{_MONTH_NUM_ABBR[month]} {day}", "month": month, "day": day, "year": year}
    m = _TITLE_DEADLINE_DAY_RE.search(s)
    if m:
        day = int(m.group(3))
        if 1 <= day <= 31:
            abbr = m.group(2)[:3].lower()
            return {
                "prep": m.group(1),
                "key": _month_day_key(m.group(2), m.group(3)),
                "month": _MONTH_INDEX_MAP.get(abbr, 0),
                "day": day,
                "year": int(m.group(4)) if m.group(4) else None,
            }
    m = _TITLE_DEADLINE_DAY_FIRST_RE.search(s)
    if m:
        day = int(m.group(2))
        if 1 <= day <= 31:
            abbr = m.group(3)[:3].lower()
            return {
                "prep": m.group(1),
                "key": _month_day_key(m.group(3), m.group(2)),
                "month": _MONTH_INDEX_MAP.get(abbr, 0),
                "day": day,
                "year": int(m.group(4)) if m.group(4) else None,
            }
    m = _TITLE_DEADLINE_SLASH_RE.search(s)
    if m:
        slash = _parse_slash_parts(m.group(2), m.group(3))
        if slash is not None:
            month, day = slash
            return {
                "prep": m.group(1),
                "key": f"{_MONTH_NUM_ABBR[month]} {day}",
                "month": month,
                "day": day,
                "year": _expand_year(m.group(4)) if m.group(4) else None,
            }
    m = _TITLE_DEADLINE_NUM_HYPHEN_RE.search(s)
    if m:
        slash = _parse_slash_parts(m.group(2), m.group(3))
        if slash is not None:
            month, day = slash
            return {
                "prep": m.group(1),
                "key": f"{_MONTH_NUM_ABBR[month]} {day}",
                "month": month,
                "day": day,
                "year": _expand_year(m.group(4)),
            }
    m = _TITLE_DEADLINE_ISO_YM_RE.search(s)
    if m:
        year, month = int(m.group(2)), int(m.group(3))
        return {"prep": m.group(1), "key": f"month:{_MONTH_NUM_ABBR[month]}", "month": month, "day": 0, "year": year}
    m = _TITLE_DEADLINE_MONTH_RE.search(s)
    if m:
        abbr = m.group(2)[:3].lower()
        return {
            "prep": m.group(1),
            "key": f"month:{abbr}",
            "month": _MONTH_INDEX_MAP.get(abbr, 0),
            "day": 0,
            "year": int(m.group(3)) if m.group(3) else None,
        }
    m = _TITLE_DEADLINE_YEAR_RE.search(s)
    if m:
        y = int(m.group(2))
        return {"prep": m.group(1), "key": f"year:{y}", "month": 0, "day": 0, "year": y}
    return None


def _parse_outcome_date(name: Any) -> dict[str, Any] | None:
    s = str(name or "")
    m = _OUTCOME_DATE_ISO_RE.match(s)
    if m:
        year, month, day = int(m.group(2)), int(m.group(3)), int(m.group(4))
        return {"prep": m.group(1), "tail": m.group(5), "key": f"{_MONTH_NUM_ABBR[month]} {day}", "month": month, "day": day, "year": year}
    m = _OUTCOME_DATE_DAY_RE.match(s)
    if m:
        day = int(m.group(3))
        if 1 <= day <= 31:
            abbr = m.group(2)[:3].lower()
            return {
                "prep": m.group(1),
                "tail": m.group(5),
                "key": _month_day_key(m.group(2), m.group(3)),
                "month": _MONTH_INDEX_MAP.get(abbr, 0),
                "day": day,
                "year": int(m.group(4)) if m.group(4) else None,
            }
    m = _OUTCOME_DATE_DAY_FIRST_RE.match(s)
    if m:
        day = int(m.group(2))
        if 1 <= day <= 31:
            abbr = m.group(3)[:3].lower()
            return {
                "prep": m.group(1),
                "tail": m.group(5),
                "key": _month_day_key(m.group(3), m.group(2)),
                "month": _MONTH_INDEX_MAP.get(abbr, 0),
                "day": day,
                "year": int(m.group(4)) if m.group(4) else None,
            }
    m = _OUTCOME_DATE_SLASH_RE.match(s)
    if m:
        slash = _parse_slash_parts(m.group(2), m.group(3))
        if slash is not None:
            month, day = slash
            return {
                "prep": m.group(1),
                "tail": m.group(5),
                "key": f"{_MONTH_NUM_ABBR[month]} {day}",
                "month": month,
                "day": day,
                "year": _expand_year(m.group(4)) if m.group(4) else None,
            }
    m = _OUTCOME_DATE_NUM_HYPHEN_RE.match(s)
    if m:
        slash = _parse_slash_parts(m.group(2), m.group(3))
        if slash is not None:
            month, day = slash
            return {
                "prep": m.group(1),
                "tail": m.group(5),
                "key": f"{_MONTH_NUM_ABBR[month]} {day}",
                "month": month,
                "day": day,
                "year": _expand_year(m.group(4)),
            }
    m = _OUTCOME_DATE_ISO_YM_RE.match(s)
    if m:
        year, month = int(m.group(2)), int(m.group(3))
        return {"prep": m.group(1), "tail": m.group(4), "key": f"month:{_MONTH_NUM_ABBR[month]}", "month": month, "day": 0, "year": year}
    m = _OUTCOME_DATE_MONTH_RE.match(s)
    if m:
        abbr = m.group(2)[:3].lower()
        return {
            "prep": m.group(1),
            "tail": m.group(4),
            "key": f"month:{abbr}",
            "month": _MONTH_INDEX_MAP.get(abbr, 0),
            "day": 0,
            "year": int(m.group(3)) if m.group(3) else None,
        }
    m = _OUTCOME_DATE_YEAR_RE.match(s)
    if m:
        y = int(m.group(2))
        return {"prep": m.group(1), "tail": m.group(3), "key": f"year:{y}", "month": 0, "day": 0, "year": y}
    return None


def _extract_value_date_tuple(value: Any) -> tuple[int, int, int] | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    if not math.isfinite(float(value)) or int(value) != value:
        return None
    iv = int(value)
    if iv < 19000000 or iv > 21999999:
        return None
    return (iv // 10000, (iv % 10000) // 100, iv % 100)


def _yearless_placed_outside_year(
    label: str,
    parsed: Mapping[str, Any],
    title_year: int,
    threshold_points: Sequence[Mapping[str, Any]] | None,
    has_any_explicit_year_in_ladder: bool,
) -> bool:
    if not threshold_points:
        return False
    norm = label.strip().lower()
    ci = -1
    for idx, pt in enumerate(threshold_points):
        if isinstance(pt, Mapping) and str(pt.get("label") or "").strip().lower() == norm:
            ci = idx
            break
    if ci < 0:
        return has_any_explicit_year_in_ladder
    pt_val = _extract_value_date_tuple(threshold_points[ci].get("value"))
    if has_any_explicit_year_in_ladder and pt_val is not None and pt_val[0] != title_year:
        return True
    cand_tuple = (title_year, int(parsed["month"]), int(parsed["day"]))
    for oi, other in enumerate(threshold_points):
        if oi == ci or not isinstance(other, Mapping):
            continue
        other_parsed = _parse_outcome_date(other.get("label"))
        other_tuple: tuple[int, int, int] | None = None
        if other_parsed is not None and other_parsed["year"] is not None:
            other_tuple = (int(other_parsed["year"]), int(other_parsed["month"]), int(other_parsed["day"]))
        elif has_any_explicit_year_in_ladder:
            other_tuple = _extract_value_date_tuple(other.get("value"))
        if other_tuple is None:
            continue
        if oi < ci and other_tuple > cand_tuple:
            return True
        if oi > ci and other_tuple < cand_tuple:
            return True
    return False


def _title_named_date_leg(
    outcomes: Sequence[Mapping[str, Any]],
    title: str | None,
    discover_card: Mapping[str, Any] | None = None,
    *,
    outcome_count: int | None = None,
) -> Mapping[str, Any] | None:
    named = _parse_title_deadline(title)
    if not named or not named.get("prep"):
        return None
    raw_pts = discover_card.get("threshold_points") if isinstance(discover_card, Mapping) else None
    threshold_points: Sequence[Mapping[str, Any]] | None = (
        raw_pts if isinstance(raw_pts, (list, tuple)) else None
    )
    candidates: list[Mapping[str, Any]] = []
    seen_keys: set[str] = set()
    for outcome in outcomes:
        o_name = str(outcome.get("name") or outcome.get("label") or "").strip()
        if o_name:
            seen_keys.add(o_name.lower())
        candidates.append(outcome)
    if threshold_points:
        for pt in threshold_points:
            if not isinstance(pt, Mapping):
                continue
            p_label = str(pt.get("label") or "").strip()
            if not p_label:
                continue
            p_key = p_label.lower()
            if p_key in seen_keys:
                continue
            seen_keys.add(p_key)
            candidates.append({"name": p_label, "probability": pt.get("probability")})
    title_prep = " ".join(str(named["prep"]).lower().split())
    key = str(named["key"])
    title_year: int | None = named["year"]
    dup_md_raw = discover_card.get("duplicate_date_month_days") if isinstance(discover_card, Mapping) else None
    has_dup_md_meta = isinstance(dup_md_raw, (list, tuple))
    if (
        title_year is None
        and has_dup_md_meta
        and key in {str(x).strip().lower() for x in dup_md_raw}
    ):
        return _AMBIGUOUS_DATE_LEG
    is_truncated = bool(
        isinstance(discover_card, Mapping) and discover_card.get("threshold_points_truncated") is True
    )
    has_date_bucket_ladder = bool(
        threshold_points
        and sum(
            1
            for pt in threshold_points
            if isinstance(pt, Mapping) and pt.get("source") == "date_bucket"
        ) >= 2
    )
    # Older pre-fix captures lack duplicate_date_month_days even when outcome_count > served rungs;
    # withhold yearless matches when coverage is incomplete instead of risking a hidden second year.
    coverage_incomplete = (
        isinstance(outcome_count, int)
        and not isinstance(outcome_count, bool)
        and outcome_count > len(candidates)
    )
    raw_dist = discover_card.get("distribution_outcomes") if isinstance(discover_card, Mapping) else None
    has_any_explicit_year_in_ladder = any(
        _EXPLICIT_YEAR_RE.search(str(c.get("name") or c.get("label") or ""))
        for c in candidates
    )
    if not has_any_explicit_year_in_ladder and isinstance(raw_dist, (list, tuple)):
        has_any_explicit_year_in_ladder = any(
            isinstance(d, Mapping) and _EXPLICIT_YEAR_RE.search(str(d.get("name") or d.get("label") or ""))
            for d in raw_dist
        )
    if not has_any_explicit_year_in_ladder and threshold_points:
        for pt in threshold_points:
            if not isinstance(pt, Mapping):
                continue
            if _EXPLICIT_YEAR_RE.search(str(pt.get("label") or "")):
                has_any_explicit_year_in_ladder = True
                break
            if pt.get("source") == "date_bucket":
                pt_tuple = _extract_value_date_tuple(pt.get("value"))
                if pt_tuple is not None and pt_tuple[0] != 2000:
                    has_any_explicit_year_in_ladder = True
                    break
    md_matches: list[tuple[Mapping[str, Any], int | None]] = []
    parsed_date_legs = 0
    incompatible_md_matches = 0
    for candidate in candidates:
        cand_label = str(candidate.get("name") or candidate.get("label") or "")
        p = _parse_outcome_date(cand_label)
        if not p:
            continue
        parsed_date_legs += 1
        if p["key"] == key:
            if not _qualifiers_compatible(title_prep, p["prep"], p["tail"]):
                incompatible_md_matches += 1
                continue
            cand_year = p["year"]
            if (
                title_year is not None
                and cand_year is None
                and _yearless_placed_outside_year(
                    cand_label, p, title_year, threshold_points, has_any_explicit_year_in_ladder
                )
            ):
                continue
            md_matches.append((candidate, cand_year))
    is_date_ladder = parsed_date_legs >= 2 or has_date_bucket_ladder or (is_truncated and parsed_date_legs >= 1)
    if title_year is None and coverage_incomplete and is_date_ladder:
        return _AMBIGUOUS_DATE_LEG
    if not md_matches and incompatible_md_matches > 0:
        return _AMBIGUOUS_DATE_LEG
    has_explicit_year = any(y is not None for _, y in md_matches)
    if title_year is not None and has_explicit_year:
        matches = [c for c, y in md_matches if y == title_year]
        # Mismatched explicit year against date legs with explicit years -> withhold.
        if not matches:
            return _AMBIGUOUS_DATE_LEG
    elif title_year is not None and not md_matches and is_date_ladder:
        # Date-leg ladder whose legs don't match the requested explicit year -> withhold.
        return _AMBIGUOUS_DATE_LEG
    else:
        matches = [c for c, _ in md_matches]
    if len(matches) > 1:
        return _AMBIGUOUS_DATE_LEG
    if len(matches) == 0:
        # Unmatched deadline against a date-leg ladder (truncated, price-filtered, or absent day/year)
        # must withhold rather than falling through to a different deadline.
        if is_date_ladder:
            return _AMBIGUOUS_DATE_LEG
        return None
    leg = matches[0]
    prob = leg.get("probability")
    if not isinstance(prob, (int, float)) or isinstance(prob, bool) or not math.isfinite(float(prob)):
        # Matched deadline whose quote is missing/non-finite must withhold rather than fall through.
        return _AMBIGUOUS_DATE_LEG
    return leg


def _resolve_rung_date_iso(
    label: str,
    sort_val: float,
    source: Any,
    unit: Any,
    now: datetime,
) -> str | None:
    """Match ``resolveRungDateIso`` in ``frontend/components/discover/FuturesCard.tsx``."""
    if source != "date_bucket" and unit != "date":
        return None
    if not math.isfinite(sort_val) or int(sort_val) != sort_val:
        return None
    v = int(sort_val)
    year = v // 10000
    month = (v // 100) % 100
    day = v % 100
    if 2001 <= year <= 2999:
        if month == 0:
            return f"{year:04d}-01-01" if label.strip().lower().startswith("before") else f"{year:04d}-12-31"
        if not (1 <= month <= 12):
            return None
        if day == 0:
            next_m = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
            resolved_day = (next_m - timedelta(days=1)).day
        elif 1 <= day <= 31:
            resolved_day = day
        else:
            return None
        try:
            return date(year, month, resolved_day).isoformat()
        except ValueError:
            return None
    if year == 2000 and 1 <= month <= 12 and 1 <= day <= 31:
        now_year = now.astimezone(timezone.utc).year
        now_ts = now.astimezone(timezone.utc).timestamp()
        best_iso: str | None = None
        best_diff: float | None = None
        for cand_y in (now_year - 1, now_year, now_year + 1):
            try:
                cand_dt = datetime(cand_y, month, day, tzinfo=timezone.utc)
            except ValueError:
                continue
            diff = abs(cand_dt.timestamp() - now_ts)
            if best_diff is None or diff < best_diff:
                best_diff = diff
                best_iso = cand_dt.date().isoformat()
        return best_iso
    return None


def _prints_a_percent(raw_prob: Any) -> bool:
    """Match ``printsAPercent`` in ``frontend/lib/discover/leaderOrder.ts``."""
    return (
        isinstance(raw_prob, (int, float))
        and not isinstance(raw_prob, bool)
        and math.isfinite(float(raw_prob))
        and float(raw_prob) > 0
    )


def _select_threshold_ladder_rung(
    outcomes: Sequence[Mapping[str, Any]],
    discover_card: Mapping[str, Any] | None = None,
    *,
    now: datetime | None = None,
) -> tuple[Mapping[str, Any], str] | None:
    """Match Discover's ``FuturesCompactRow`` / ``ladderMarks`` ``ruleRung``.

    Reads ``discover_card.threshold_points`` when ``suggested_format == 'threshold_heatmap'``
    (preserving rungs beyond ``top_outcomes[:3]``), compares raw ``probability >= 0.5``
    (never rounded integer percents), handles both at-least ladders (last rung >= 0.5) and
    date ladders (earliest upcoming rung >= 0.5, matching ``compactLadderHeadlineRung``),
    and returns ``None`` for non-heatmap, below, mixed, or sub-even ladders so callers keep
    ``outcomes[0]``.
    """
    if not isinstance(discover_card, Mapping):
        return None
    if discover_card.get("suggested_format") != "threshold_heatmap":
        return None
    raw_points = discover_card.get("threshold_points")
    if not isinstance(raw_points, (list, tuple)) or not raw_points:
        return None

    effective_now = now if now is not None else utc_now()
    outcomes_by_key: dict[str, Mapping[str, Any]] = {}
    for outcome in outcomes:
        o_name = str(outcome.get("name") or outcome.get("label") or "").strip()
        if o_name:
            outcomes_by_key[o_name.lower()] = outcome

    by_label: dict[str, dict[str, Any]] = {}
    for point in raw_points:
        if not isinstance(point, Mapping):
            continue
        label = str(point.get("label") or "").strip()
        if not label:
            continue
        key = label.lower()
        raw_val = point.get("value")
        if not isinstance(raw_val, (int, float)) or isinstance(raw_val, bool):
            continue
        sort_val = float(raw_val)
        matched = outcomes_by_key.get(key)
        p_prob = point.get("probability")
        if p_prob is None and matched is not None:
            p_prob = matched.get("probability")
        src = point.get("source")
        date_iso = _resolve_rung_date_iso(label, sort_val, src, point.get("unit"), effective_now)
        existing = by_label.get(key)
        if existing is None:
            by_label[key] = {
                "key": key,
                "label": label,
                "probability": p_prob,
                "sort_value": sort_val,
                "source": src,
                "date_iso": date_iso,
            }
        else:
            existing["sort_value"] = min(existing["sort_value"], sort_val)
            if existing["probability"] is None:
                existing["probability"] = p_prob
            if existing["source"] is None:
                existing["source"] = src
            if existing["date_iso"] is None:
                existing["date_iso"] = date_iso

    all_rows = sorted(by_label.values(), key=lambda r: r["sort_value"])
    priced = [r for r in all_rows if _prints_a_percent(r["probability"])]
    min_rows = 1 if (len(all_rows) >= 2 and len(priced) < 2) else 2
    if len(priced) < min_rows:
        return None

    chosen: dict[str, Any] | None = None
    if all(r["source"] == "date_bucket" for r in priced):
        today_iso = effective_now.astimezone(timezone.utc).date().isoformat()
        upcoming = [r for r in priced if not r["date_iso"] or r["date_iso"] >= today_iso]
        if not upcoming:
            above_50 = [r for r in priced if float(r["probability"]) >= 0.5]
            chosen = above_50[0] if above_50 else None
        else:
            upcoming_above_50 = [r for r in upcoming if float(r["probability"]) >= 0.5]
            if upcoming_above_50:
                chosen = upcoming_above_50[0]
            else:
                hero_key = str(outcomes[0].get("name") or outcomes[0].get("label") or "").strip().lower() if outcomes else ""
                past_controls = any(
                    r["date_iso"] is not None
                    and r["date_iso"] < today_iso
                    and (float(r["probability"]) >= 0.5 or (hero_key != "" and r["key"] == hero_key))
                    for r in priced
                )
                if past_controls:
                    chosen = max(upcoming, key=lambda r: float(r["probability"]))
    else:
        shown = priced[:_HEATMAP_MAX_RUNGS]
        if len(shown) < 2 or not all(
            r["source"] != "date_bucket" and _AT_LEAST_RUNG_RE.search(r["label"].strip())
            for r in shown
        ):
            return None
        # Match FuturesCard.tsx:1422: raw probability >= 0.5, NOT rounded percent >= 50.
        above_50 = [r for r in shown if float(r["probability"]) >= 0.5]
        if above_50:
            chosen = above_50[-1]

    if chosen is None:
        return None
    matched_outcome = outcomes_by_key.get(chosen["key"])
    if matched_outcome is not None:
        m_name = str(matched_outcome.get("name") or matched_outcome.get("label") or chosen["label"]).strip()
        return matched_outcome, m_name
    return {"name": chosen["label"], "probability": chosen["probability"]}, chosen["label"]


def _bundle_member_hero_outcome(
    outcomes: Sequence[Mapping[str, Any]],
    *,
    title: str | None = None,
    discover_card: Mapping[str, Any] | None = None,
    now: datetime | None = None,
    outcome_count: int | None = None,
) -> tuple[Mapping[str, Any] | None, str]:
    """Select a roundup member's hero outcome and display qualifier.

    - Binary Yes/No members always use the affirmative ``Yes`` side regardless of sort order
      (no label suffix needed).
    - Lone ``No`` (missing ``Yes``) or empty outcomes return ``(None, "")`` so the group is
      withheld instead of showing an unlabeled opposite side or partial preview.
    - Explicit deadline named in ``title`` (matching ``heroOutcome.ts`` ``titleNamedDateLeg``)
      wins over the default ladder/headline pick.
    - Two-outcome members whose first outcome explicitly negates its sibling
      (e.g. ``"No: <restatement>"`` / ``"Not <restatement>"``) use the affirmative sibling.
    - Threshold-heatmap at-least and date ladders match Discover's ``FuturesCompactRow`` /
      ``ladderMarks`` ``ruleRung`` (raw ``probability >= 0.5``; missing heatmap, below ladders,
      or sub-even ladders keep ``outcomes[0]``).
    - Other non-Yes/No members keep ``outcomes[0]`` alongside its outcome name so leader swaps
      remain distinguishable.
    """
    if not outcomes:
        return None, ""
    has_no = False
    for outcome in outcomes:
        label = str(outcome.get("name") or outcome.get("label") or "").strip().lower()
        if label == "yes":
            return outcome, ""
        if label == "no":
            has_no = True
    if has_no:
        return None, ""
    dated = _title_named_date_leg(outcomes, title, discover_card=discover_card, outcome_count=outcome_count)
    if dated is _AMBIGUOUS_DATE_LEG:
        return None, ""
    if dated is not None:
        dated_name = str(dated.get("name") or dated.get("label") or "").strip()
        return dated, dated_name
    if len(outcomes) == 2 and _negates_outcome(outcomes[0], outcomes[1]):
        other = outcomes[1]
        other_prob = other.get("probability")
        if isinstance(other_prob, (int, float)) and not isinstance(other_prob, bool) and math.isfinite(float(other_prob)):
            other_name = str(other.get("name") or other.get("label") or "").strip()
            return other, other_name
    ladder_pick = _select_threshold_ladder_rung(outcomes, discover_card=discover_card, now=now)
    if ladder_pick is not None:
        return ladder_pick
    first = outcomes[0]
    first_name = str(first.get("name") or first.get("label") or "").strip()
    return first, first_name


def feed_candidate_to_triage_card(
    candidate: Mapping[str, Any],
    *,
    reference_now: datetime | None = None,
) -> dict[str, Any] | None:
    """Convert a ``RankingSlateSnapshot`` candidate (or served feed item) to a triage card."""
    card_payload = candidate.get("card") if isinstance(candidate.get("card"), Mapping) else candidate
    if not isinstance(card_payload, Mapping):
        return None
    kind = str(card_payload.get("type") or candidate.get("type") or "").strip().lower()
    data = card_payload.get("data")
    if not isinstance(data, Mapping):
        return None

    item_key = str(candidate.get("item_key") or "").strip()
    if not item_key:
        ident = data.get("id") if data.get("id") is not None else data.get("key")
        if ident is None:
            return None
        item_key = f"{kind or 'card'}:{ident}"

    headline_raw = card_payload.get("headline") if card_payload.get("headline") is not None else candidate.get("headline")
    headline = str(headline_raw).strip() if headline_raw is not None and str(headline_raw).strip() else None

    if kind == "futures":
        title = str(data.get("name") or candidate.get("title") or "").strip()
        if not title:
            return None
        raw_cat = (
            data.get("llm_sport_category")
            or data.get("sport_name")
            or data.get("sport")
            or candidate.get("category")
            or ""
        )
        canonical_cat = normalize_label_category(str(raw_cat))
        display_cat = (
            LABEL_CATEGORY_LABELS.get(canonical_cat)
            if canonical_cat and str(raw_cat).strip().lower() == canonical_cat
            else (str(data.get("sport_name") or raw_cat or "").strip() or (LABEL_CATEGORY_LABELS.get(canonical_cat, "Other") if canonical_cat else "Other"))
        )
        outcomes = [o for o in (data.get("top_outcomes") or data.get("outcomes") or ()) if isinstance(o, Mapping)]
        preview_rows: list[dict[str, Any]] = []
        for o in outcomes[:4]:
            label = str(o.get("name") or o.get("label") or "").strip()
            pct = _as_percent(o.get("probability"), o.get("rendered_percent"))
            if label and pct is not None:
                preview_rows.append(_row(label, pct))
        if not preview_rows:
            return None
        layout = (
            "binary"
            if len(preview_rows) == 2 and {r["label"].lower() for r in preview_rows} == {"yes", "no"}
            else "rows"
        )
        sources = ", ".join(str(s) for s in (data.get("sources") or ()) if s)[:60]
        return _make_daily_triage_item(
            item_key=item_key,
            title=title,
            headline=headline,
            category=display_cat,
            date_line=_short_date_line(data.get("resolution_date")),
            layout=layout,
            preview_rows=preview_rows,
            what_to_check=[REAL_CARD_WHAT_TO_CHECK_FUTURES],
            source=sources,
        )

    if kind == "event":
        home = str(data.get("home_team") or "").strip()
        away = str(data.get("away_team") or "").strip()
        title = str(candidate.get("title") or (f"{away} @ {home}" if away and home else home or away)).strip()
        if not title:
            return None
        raw_cat = str(data.get("sport_label") or data.get("sport_name") or data.get("sport") or candidate.get("category") or "Sports")
        home_pct = _as_percent(data.get("hero_probability") if data.get("hero_probability") is not None else candidate.get("probability"))
        preview_rows = []
        if away and home and home_pct is not None:
            preview_rows = [_row(away, max(0, 100 - home_pct)), _row(home, home_pct)]
        elif home_pct is not None:
            preview_rows = [_row(title, home_pct)]
        if not preview_rows:
            return None
        return _make_daily_triage_item(
            item_key=item_key,
            title=title,
            headline=headline,
            category=raw_cat or "Sports",
            date_line=_short_date_line(data.get("commence_time")),
            layout="binary" if len(preview_rows) == 2 else "rows",
            preview_rows=preview_rows,
            what_to_check=["Check if matchup, headline, and win odds make clear sense on a phone."],
            source=str(data.get("sport_label") or data.get("sport_name") or ""),
        )

    if kind == "bundle":
        title = str(data.get("title") or candidate.get("title") or "").strip()
        if not title:
            return None
        members = [m for m in (data.get("items") or ()) if isinstance(m, Mapping)]
        raw_cat = str(candidate.get("category") or data.get("category") or "")
        if not raw_cat:
            for member in members:
                m_cat = (member.get("data") or {}).get("llm_sport_category")
                if m_cat:
                    raw_cat = str(m_cat)
                    break
        canonical_cat = normalize_label_category(raw_cat)
        display_cat = LABEL_CATEGORY_LABELS.get(canonical_cat, raw_cat or "Other") if canonical_cat else (raw_cat or "Other")
        roundup_obj = data.get("roundup")
        if isinstance(roundup_obj, Mapping) and roundup_obj.get("paired_metric_set"):
            return None
        raw_structured_rows = (
            roundup_obj.get("rows")
            if isinstance(roundup_obj, Mapping) and isinstance(roundup_obj.get("rows"), (list, tuple))
            else data.get("rows")
        )
        structured_rows = [r for r in (raw_structured_rows or ()) if isinstance(r, Mapping)]
        member_market_key_set: set[str] = set(extract_bundle_key_market_ids(item_key))
        row_market_ids: set[int] = set()
        seen_row_identities: set[int] = set()
        preview_rows = []
        if structured_rows:
            for row in structured_rows:
                # Paired/two-stage rows (e.g. awards wins + nominations) carry secondary
                # chances whose supporting nomination identities are not carried on the
                # feed card's member list yet; withhold rather than drop half the card.
                if (
                    row.get("secondary_probability") is not None
                    or row.get("secondary_rendered_percent") is not None
                    or row.get("secondary_bar_label")
                    or row.get("primary_bar_label")
                ):
                    return None
                r_label = str(row.get("label") or "").strip()
                raw_row_prob = row.get("probability")
                # Match roundupCard.ts:153-156: structured rows require finite raw probability in [0, 1].
                if (
                    not isinstance(raw_row_prob, (int, float))
                    or isinstance(raw_row_prob, bool)
                    or not math.isfinite(float(raw_row_prob))
                    or float(raw_row_prob) < 0.0
                    or float(raw_row_prob) > 1.0
                ):
                    return None
                rendered_hint = (
                    row.get("unfloored_percent")
                    if row.get("unfloored_percent") is not None
                    else row.get("rendered_percent")
                )
                r_pct = _as_percent(raw_row_prob, rendered_hint)
                if not r_label or r_pct is None:
                    return None
                preview_rows.append(_row(r_label, r_pct))
                parsed_row_mid: int | None = None
                if "market_id" in row and row["market_id"] is not None:
                    parsed_row_mid = parse_positive_int_id(row["market_id"])
                    if parsed_row_mid is not None:
                        if parsed_row_mid in row_market_ids:
                            return None
                        row_market_ids.add(parsed_row_mid)
                        member_market_key_set.add(f"mid:{parsed_row_mid}")
                # Match roundupCard.ts:139-163: row identity is outcome_id when present, else market_id.
                parsed_oid: int | None = None
                if "outcome_id" in row and row["outcome_id"] is not None:
                    parsed_oid = parse_positive_int_id(row["outcome_id"])
                    if parsed_oid is None:
                        return None
                row_identity = parsed_oid if parsed_oid is not None else parsed_row_mid
                if row_identity is not None:
                    if row_identity in seen_row_identities:
                        return None
                    seen_row_identities.add(row_identity)
            if members and len(preview_rows) != len(members):
                return None
        else:
            if not members:
                return None
            for member in members:
                m_data = member.get("data") or {}
                m_title = str(m_data.get("name") or "").strip()
                m_outcomes = [o for o in (m_data.get("top_outcomes") or ()) if isinstance(o, Mapping)]
                m_dc = m_data.get("discover_card") if isinstance(m_data.get("discover_card"), Mapping) else None
                m_count = m_data.get("outcome_count")
                hero, hero_label = _bundle_member_hero_outcome(
                    m_outcomes,
                    title=m_title,
                    discover_card=m_dc,
                    now=reference_now,
                    outcome_count=m_count if isinstance(m_count, int) and not isinstance(m_count, bool) else None,
                )
                m_pct = (
                    _as_percent(hero.get("probability"), hero.get("rendered_percent"))
                    if hero is not None
                    else None
                )
                if not m_title or hero is None or m_pct is None:
                    return None
                row_label = (
                    f"{m_title} · {hero_label}"
                    if (hero_label and hero_label.lower() != m_title.lower())
                    else m_title
                )
                preview_rows.append(_row(row_label, m_pct))
            if len(preview_rows) != len(members):
                return None
        member_item_ids: set[int] = set()
        for member in members:
            m_data = member.get("data")
            if not isinstance(m_data, Mapping):
                continue
            if str(member.get("type") or "futures").strip().lower() == "event":
                continue
            if "id" in m_data and m_data["id"] is not None:
                parsed_id = parse_positive_int_id(m_data["id"])
                if parsed_id is not None:
                    if parsed_id in member_item_ids:
                        return None
                    member_item_ids.add(parsed_id)
                    member_market_key_set.add(f"mid:{parsed_id}")
        raw_member_ids = data.get("member_ids")
        parsed_member_ids: set[int] = set()
        if isinstance(raw_member_ids, (list, tuple)):
            for raw_mid in raw_member_ids:
                parsed_id = parse_positive_int_id(raw_mid)
                if parsed_id is not None:
                    if parsed_id in parsed_member_ids:
                        return None
                    parsed_member_ids.add(parsed_id)
                    member_market_key_set.add(f"mid:{parsed_id}")
        if parsed_member_ids:
            if member_item_ids and member_item_ids != parsed_member_ids:
                return None
            if structured_rows:
                if row_market_ids and row_market_ids != parsed_member_ids:
                    return None
                if not row_market_ids and len(preview_rows) != len(parsed_member_ids):
                    return None
            elif len(preview_rows) != len(parsed_member_ids):
                return None
        if structured_rows and row_market_ids and member_item_ids and row_market_ids != member_item_ids:
            return None
        member_market_keys = sorted(member_market_key_set)
        return _make_daily_triage_item(
            item_key=item_key,
            title=title,
            headline=headline,
            category=display_cat,
            date_line="Roundup",
            layout="rows",
            preview_rows=preview_rows,
            what_to_check=["Check if this grouped roundup belongs together and reads clearly."],
            **({"_market_keys": member_market_keys} if member_market_keys else {}),
        )

    if kind == "tournament":
        title = str(data.get("name") or candidate.get("title") or "").strip()
        if not title:
            return None
        golfers = [g for g in (data.get("golfers") or ()) if isinstance(g, Mapping)]
        preview_rows = []
        for golfer in golfers[:3]:
            g_name = str(golfer.get("name") or "").strip()
            g_pct = _as_percent(golfer.get("probability") if golfer.get("probability") is not None else golfer.get("win_probability"))
            if g_name and g_pct is not None:
                preview_rows.append(_row(g_name, g_pct))
        if not preview_rows:
            return None
        return _make_daily_triage_item(
            item_key=item_key,
            title=title,
            headline=headline,
            category="Golf",
            date_line=_short_date_line(data.get("start_date") or data.get("commence_time")),
            layout="rows",
            preview_rows=preview_rows,
            what_to_check=["Check if tournament contenders and percentages read cleanly."],
        )

    return None


def _deterministic_check_rank(day_str: str, grader: str | None, item_key: str) -> str:
    seed = f"dynchk:{day_str}:{(grader or '').strip().lower()}:{item_key}"
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def _opaque_daily_item_key(day_str: str, salt: str, orig_key: str) -> str:
    """Return an opaque deterministic key with zero check/mutation leaks."""
    digest = hashlib.sha256(f"{day_str}:{salt}:{orig_key}".encode("utf-8")).hexdigest()[:12]
    return f"triage:{day_str}:{digest}"


def _preserve_source_market_keys(
    source_item: Mapping[str, Any], clone: dict[str, Any]
) -> None:
    """Carry source market/event keys across opaque check rewrites (#14562)."""
    src_keys = sorted(
        k for k in extract_item_market_keys(source_item) if not k.startswith("title:")
    )
    if src_keys:
        clone["_market_keys"] = src_keys


def plant_cut_headline_mistake(
    card_item: Mapping[str, Any],
    *,
    day_str: str,
) -> dict[str, Any] | None:
    """Create a synthetic Fix check by cutting a real card's headline short mid-thought."""
    src_card = card_item.get("card")
    if not isinstance(src_card, Mapping):
        return None
    headline = str(src_card.get("headline") or "").strip()
    orig_key = str(card_item.get("item_key") or "").strip()
    if not orig_key:
        return None
    words = headline.split()
    if len(words) >= 4:
        cut_count = max(2, min(len(words) - 2, len(words) // 2))
        truncated = " ".join(words[:cut_count]).rstrip(",.;:!?")
    elif len(headline) >= 16:
        truncated = headline[: max(10, len(headline) // 2)].rstrip(",.;:!? ")
    else:
        title_words = str(src_card.get("title") or "").split()
        if len(title_words) < 4:
            return None
        cut_count = max(2, len(title_words) // 2)
        truncated = " ".join(title_words[:cut_count]).rstrip(",.;:!?")

    clone = copy.deepcopy(dict(card_item))
    clone["item_key"] = _opaque_daily_item_key(day_str, "h", orig_key)
    _preserve_source_market_keys(card_item, clone)
    clone["card"]["headline"] = truncated
    clone["expected_answer"] = "fix"
    clone["accepted_catch_answers"] = ("fix", "drop")
    clone["check_explanation"] = (
        f"The headline cuts off mid-sentence ({truncated!r})."
    )
    return clone


def plant_number_disagrees_mistake(
    card_item: Mapping[str, Any],
    *,
    day_str: str,
) -> dict[str, Any] | None:
    """Create a synthetic Fix check by altering a headline percentage to disagree with row 0.

    Keeps the original headline verbatim and skips any card whose headline does
    not already state row 0's percentage.
    """
    src_card = card_item.get("card")
    if not isinstance(src_card, Mapping):
        return None
    headline = str(src_card.get("headline") or "").strip()
    preview_rows = src_card.get("preview_rows")
    orig_key = str(card_item.get("item_key") or "").strip()
    if not orig_key or not headline or not isinstance(preview_rows, Sequence) or not preview_rows:
        return None
    row0 = preview_rows[0]
    if not isinstance(row0, Mapping):
        return None
    raw_pct = row0.get("percent")
    if not isinstance(raw_pct, int) or isinstance(raw_pct, bool):
        return None

    wrong_pct = 100 - raw_pct
    if abs(wrong_pct - raw_pct) < 30:
        wrong_pct = 88 if raw_pct < 60 else 14

    pct_pattern = re.compile(
        rf"(?<!\d){re.escape(str(raw_pct))}(?=\s*(?:%|percent\b))",
        re.IGNORECASE,
    )
    mutated_headline, matches = pct_pattern.subn(str(wrong_pct), headline, count=1)
    if matches == 0 or mutated_headline == headline:
        return None

    clone = copy.deepcopy(dict(card_item))
    clone["item_key"] = _opaque_daily_item_key(day_str, "n", orig_key)
    _preserve_source_market_keys(card_item, clone)
    clone["card"]["headline"] = mutated_headline
    clone["expected_answer"] = "fix"
    clone["accepted_catch_answers"] = ("fix", "drop")
    clone["check_explanation"] = (
        f"The headline says {wrong_pct}%, while the row below shows {raw_pct}%."
    )
    return clone


def make_owner_kept_clean_check(
    card_item: Mapping[str, Any],
    *,
    day_str: str,
) -> dict[str, Any]:
    """Turn an owner-Kept real card into a known-clean check card."""
    orig_key = str(card_item.get("item_key") or "").strip()
    clone = copy.deepcopy(dict(card_item))
    clone["item_key"] = _opaque_daily_item_key(day_str, "k", orig_key)
    _preserve_source_market_keys(card_item, clone)
    clone["expected_answer"] = "keep"
    clone["false_alarm_answers"] = ("fix", "drop")
    clone["check_explanation"] = ""
    return clone


def _cycle_static_check(
    chk: Mapping[str, Any],
    *,
    day_str: str,
    prior_done: set[str],
) -> dict[str, Any]:
    """Return an unused static check or an opaque day-keyed copy so checks never exhaust."""
    raw_key = str(chk["item_key"])
    if raw_key not in prior_done:
        return copy.deepcopy(dict(chk))
    copy_item = copy.deepcopy(dict(chk))
    copy_item["item_key"] = _opaque_daily_item_key(day_str, "s", raw_key)
    return copy_item


def compute_daily_completion_streak(
    completed_days: Iterable[str],
    *,
    today_str: str | None = None,
    offered_days: Iterable[str] | None = None,
) -> int:
    """Count consecutive finished sets across days a set was offered (gaps without a set never break)."""
    done_dates: set[date] = set()
    for raw in completed_days:
        try:
            done_dates.add(date.fromisoformat(str(raw).strip()))
        except ValueError:
            continue
    if not done_dates:
        return 0
    anchor_str = today_str or today_daily_date_str()
    try:
        today_dt = date.fromisoformat(anchor_str)
    except ValueError:
        return 0

    if offered_days is not None:
        offered_set: set[date] = set(done_dates)
        for raw in offered_days:
            try:
                offered_set.add(date.fromisoformat(str(raw).strip()))
            except ValueError:
                continue
        ordered = sorted((d for d in offered_set if d <= today_dt), reverse=True)
        streak = 0
        for day_dt in ordered:
            if day_dt == today_dt and day_dt not in done_dates:
                continue
            if day_dt in done_dates:
                streak += 1
            else:
                break
        return streak

    cursor = today_dt if today_dt in done_dates else (today_dt - timedelta(days=1))
    streak = 0
    while cursor in done_dates:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def build_daily_triage_spec(
    slate: Mapping[str, Any] | None,
    *,
    day_str: str,
    today_str: str | None = None,
    grader: str | None = None,
    allowed_categories: Iterable[str] | None = None,
    prior_answered_keys: Iterable[str] | None = None,
    owner_kept_cards: Sequence[Mapping[str, Any]] | None = None,
    real_limit: int = DEFAULT_DAILY_REAL_LIMIT,
    planted_limit: int = DEFAULT_DAILY_PLANTED_LIMIT,
    clean_limit: int = DEFAULT_DAILY_CLEAN_LIMIT,
) -> dict[str, Any]:
    """Cut a Keep/Fix/Drop set from a Discover slate, filtered & deduplicated per helper."""
    effective_today = today_str or today_daily_date_str()
    is_today = day_str == effective_today
    batch_id = daily_triage_batch_id(day_str)
    allowed = normalize_allowed_categories(list(allowed_categories) if allowed_categories else None)
    prior_done = {str(k) for k in (prior_answered_keys or ()) if str(k)}

    slate_map = slate or {}
    by_key = {
        str(cand.get("item_key")): cand
        for cand in (slate_map.get("candidates") or ())
        if isinstance(cand, Mapping) and cand.get("item_key")
    }
    ordered_keys = [str(k) for k in (slate_map.get("served_order") or ()) if str(k)]
    slate_ref_now = slate_captured_at(slate_map)
    seen_order: set[str] = set()
    all_eligible_cards: list[dict[str, Any]] = []
    real_items: list[dict[str, Any]] = []

    for key in ordered_keys:
        if key in seen_order:
            continue
        seen_order.add(key)
        cand = by_key.get(key)
        if cand is None:
            continue
        card_item = feed_candidate_to_triage_card(cand, reference_now=slate_ref_now)
        if card_item is None or item_lacks_card_words(card_item):
            continue
        if not item_matches_allowed_categories(card_item, allowed):
            continue
        all_eligible_cards.append(card_item)
        if key not in prior_done and len(real_items) < real_limit:
            real_items.append(card_item)

    used_source_keys = {str(item["item_key"]) for item in real_items}
    used_market_keys: set[str] = set()
    for item in real_items:
        used_market_keys.update(extract_item_market_keys(item))

    spare_cards = [
        c
        for c in all_eligible_cards
        if str(c["item_key"]) not in used_source_keys
        and not (extract_item_market_keys(c) & used_market_keys)
    ]
    # Never fall back to all_eligible_cards on a thin slate: reusing real_items creates
    # same-market repeats within 12 cards; static checks supply distinct markets below.
    donor_pool = sorted(
        spare_cards,
        key=lambda item: _deterministic_check_rank(day_str, grader, str(item["item_key"])),
    )

    planted_items: list[dict[str, Any]] = []
    planted_src_keys: set[str] = set()
    makers = (plant_cut_headline_mistake, plant_number_disagrees_mistake)
    for maker_idx, maker in enumerate(makers):
        if len(planted_items) >= planted_limit:
            break
        for card_item in donor_pool:
            src_key = str(card_item["item_key"])
            if src_key in planted_src_keys:
                continue
            item_keys = extract_item_market_keys(card_item)
            if item_keys & used_market_keys:
                continue
            mutated = maker(card_item, day_str=day_str)
            if mutated is None:
                continue
            if mutated["item_key"] in prior_done:
                continue
            planted_items.append(mutated)
            planted_src_keys.add(src_key)
            used_source_keys.add(src_key)
            used_market_keys.update(item_keys)
            break
    if len(planted_items) < planted_limit:
        # Fallback: try either mistake maker over unused spare donor pool before static checks
        for card_item in donor_pool:
            if len(planted_items) >= planted_limit:
                break
            src_key = str(card_item["item_key"])
            if src_key in planted_src_keys:
                continue
            item_keys = extract_item_market_keys(card_item)
            if item_keys & used_market_keys:
                continue
            for maker in makers:
                mutated = maker(card_item, day_str=day_str)
                if mutated is not None and mutated["item_key"] not in prior_done:
                    planted_items.append(mutated)
                    planted_src_keys.add(src_key)
                    used_source_keys.add(src_key)
                    used_market_keys.update(item_keys)
                    break
    if len(planted_items) < planted_limit:
        eligible_static_planted = [
            chk
            for chk in DAILY_TRIAGE_PLANTED_CHECKS
            if item_matches_allowed_categories(chk, allowed)
            and not (extract_item_market_keys(chk) & used_market_keys)
        ]
        # Prefer unused static checks first, then deterministic day-cycled copies so checks never exhaust.
        for chk in sorted(eligible_static_planted, key=lambda c: c["item_key"] in prior_done):
            if len(planted_items) >= planted_limit:
                break
            chk_keys = extract_item_market_keys(chk)
            if chk_keys & used_market_keys:
                continue
            cycled = _cycle_static_check(chk, day_str=day_str, prior_done=prior_done)
            if cycled["item_key"] not in {x["item_key"] for x in planted_items}:
                planted_items.append(cycled)
                used_market_keys.update(chk_keys)

    clean_items: list[dict[str, Any]] = []
    eligible_kept = sorted(
        (
            c
            for c in (owner_kept_cards or ())
            if item_matches_allowed_categories(c, allowed)
            and str(c.get("item_key") or "") not in used_source_keys
            and not (extract_item_market_keys(c) & used_market_keys)
        ),
        key=lambda item: _deterministic_check_rank(day_str, grader, str(item["item_key"])),
    )
    for kept in eligible_kept:
        if len(clean_items) >= clean_limit:
            break
        kept_keys = extract_item_market_keys(kept)
        if kept_keys & used_market_keys:
            continue
        clean_chk = make_owner_kept_clean_check(kept, day_str=day_str)
        if clean_chk["item_key"] not in prior_done:
            clean_items.append(clean_chk)
            used_source_keys.add(str(kept["item_key"]))
            used_market_keys.update(kept_keys)

    if len(clean_items) < clean_limit:
        eligible_static_clean = [
            chk
            for chk in DAILY_TRIAGE_CLEAN_CHECKS
            if item_matches_allowed_categories(chk, allowed)
            and not (extract_item_market_keys(chk) & used_market_keys)
        ]
        for chk in sorted(eligible_static_clean, key=lambda c: c["item_key"] in prior_done):
            if len(clean_items) >= clean_limit:
                break
            chk_keys = extract_item_market_keys(chk)
            if chk_keys & used_market_keys:
                continue
            cycled = _cycle_static_check(chk, day_str=day_str, prior_done=prior_done)
            if cycled["item_key"] not in {x["item_key"] for x in clean_items}:
                clean_items.append(cycled)
                used_market_keys.update(chk_keys)

    from app.utils.outside_test_set import KEEP_FIX_DROP_CHOICES, KEEP_FIX_DROP_INSTRUCTIONS

    title_prefix = "Today's Discover cards" if is_today else "Discover cards"
    return {
        "batch_id": batch_id,
        "day": day_str,
        "surface": "label_triage",
        "question_kind": "keep_fix_drop",
        "title": f"{title_prefix} ({day_str})",
        "short_label": "Daily Discover",
        "used_for": "Your answers tell us which of today's Discover cards are good, which need fixing, and which should not be shown.",
        "intro": (
            f"{title_prefix} ({day_str}): decide whether each real card is "
            "great, one to keep for readers, needs wording/detail fixed, is dull, or should be dropped."
        ),
        "instructions": list(KEEP_FIX_DROP_INSTRUCTIONS),
        "choices": [dict(c) for c in KEEP_FIX_DROP_CHOICES],
        "allowed_categories": allowed,
        "real_items": real_items,
        "planted_items": planted_items,
        "known_clean_items": clean_items,
    }


def mix_spec_items(spec: Mapping[str, Any], *, seed_override: str | None = None) -> list[dict[str, Any]]:
    """Deterministically mix any batch spec's real and hidden check cards."""
    batch_id = str(spec["batch_id"])
    mixed = mix_batch_items(
        spec.get("real_items") or (),
        planted_items=spec.get("planted_items") or (),
        known_clean_items=spec.get("known_clean_items") or (),
        seed=seed_override or f"506a:{batch_id}",
        first_slot_real=True,
    )
    if spec.get("allow_market_repeats"):
        return mixed
    spaced = separate_market_repeats(mixed, keep_first_fixed=True)
    return [{**item, "position": idx} for idx, item in enumerate(spaced, start=1)]


def _dialect_name(db: Any) -> str:
    bind = getattr(db, "bind", None)
    if bind is None and hasattr(db, "get_bind"):
        try:
            bind = db.get_bind()
        except Exception:  # noqa: BLE001
            bind = None
    name = getattr(getattr(bind, "dialect", None), "name", "") if bind is not None else ""
    if name:
        return str(name)
    sync_sess = getattr(db, "_s", None)
    if sync_sess is not None:
        sync_bind = getattr(sync_sess, "bind", None) or (
            sync_sess.get_bind() if hasattr(sync_sess, "get_bind") else None
        )
        return str(getattr(getattr(sync_bind, "dialect", None), "name", "") or "")
    return ""


async def users_label_categories_column_exists(db: Any) -> bool:
    """Safely detect whether ``users.label_allowed_categories`` exists without poisoning transactions."""
    from sqlalchemy import text

    try:
        if _dialect_name(db) == "postgresql":
            row = (
                await db.execute(
                    text(
                        "SELECT 1 FROM information_schema.columns "
                        "WHERE table_name = 'users' AND column_name = 'label_allowed_categories' "
                        "LIMIT 1"
                    )
                )
            ).first()
            return row is not None
        rows = (await db.execute(text("PRAGMA table_info(users)"))).fetchall()
        return any(len(r) > 1 and str(r[1]) == "label_allowed_categories" for r in rows)
    except Exception:  # noqa: BLE001
        return False


async def read_users_label_allowed_categories(
    db: Any,
    user_ids: Iterable[int],
) -> dict[int, list[str] | None]:
    """Read normalized ``users.label_allowed_categories`` defensively across schemas."""
    clean_ids = sorted({int(uid) for uid in user_ids if uid is not None})
    if not clean_ids:
        return {}
    out: dict[int, list[str] | None] = {uid: None for uid in clean_ids}
    if not await users_label_categories_column_exists(db):
        return out

    from sqlalchemy import text

    placeholders = ", ".join(f":id_{idx}" for idx in range(len(clean_ids)))
    params = {f"id_{idx}": uid for idx, uid in enumerate(clean_ids)}
    rows = (
        await db.execute(
            text(f"SELECT id, label_allowed_categories FROM users WHERE id IN ({placeholders})"),
            params,
        )
    ).fetchall()
    for uid, raw_cats in rows:
        out[int(uid)] = normalize_allowed_categories(raw_cats)
    return out


async def write_user_label_allowed_categories(
    db: Any,
    user_id: int,
    categories: list[str] | None,
) -> bool:
    """Persist ``users.label_allowed_categories`` when the column is present; return False if missing."""
    if not await users_label_categories_column_exists(db):
        return False

    from sqlalchemy import text

    serialized = json.dumps(categories) if categories is not None else None
    if _dialect_name(db) == "postgresql":
        await db.execute(
            text(
                "UPDATE users SET label_allowed_categories = CAST(:cats AS jsonb) WHERE id = :uid"
            ),
            {"cats": serialized, "uid": int(user_id)},
        )
    else:
        await db.execute(
            text("UPDATE users SET label_allowed_categories = :cats WHERE id = :uid"),
            {"cats": serialized, "uid": int(user_id)},
        )
    return True
