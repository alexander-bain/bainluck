"""Nightly Fun Scout (#13102, Ruling 276: B, under Decide 60-A / 61-A / 73-A / 32-C).

Finds fun single markets and novel cross-family sets every night on the
``bainluck`` background worker — never called during a page load:

1. **Read** open non-sports titles from both venues (Kalshi + Polymarket) plus
   the grouping sentinel's uncovered families.
2. **Propose** in two model passes, both routed through
   ``app.services.llm_request.complete_chat_detailed`` and ``llm_models``:
   - ``fun_scout_tag`` on the small OpenAI model (~2 cents/night) tags fun
     singles and set hints.
   - ``fun_scout_sets`` on Claude (``claude-sonnet-5-5`` or
     ``claude-opus-5-5``; under 40 cents/night) writes sets with a name,
     members, one-line rationale, look (``map`` / ``faces`` / ``bars``), and
     selector. Reads ``ANTHROPIC_API_KEY_SCOUT`` only.
3. **Check in code, never by the model:** every member exists and is open,
   clears the real-trading volume bar, passes the taste guard (273: B), is
   still ahead, deduplicates Kalshi/Polymarket twins to one row per market,
   and every surviving set keeps at least three live members.
4. **Write** each surviving set as a Decide 60-A / 73-A rule file (with a
   ``selector`` — ``fun_tag`` for cross-family sets — never a bare typed list
   of IDs) and its declared ``look`` (``faces`` requires credited images,
   195-A).
5. **Ship** at most two new sets per day into the returning-reader novelty seat
   (32-C). First seven clean days ship only after Fable's look (61-A licence);
   one wrong card served suspends auto-shipping immediately.
6. **Learn** from Alex's approved sets, morning grades, and retired sets.

Hard spend caps (Decide 61-A / 276: B): **$5.00 per run**, **$30.00 monthly**
(December ceiling). The estimated spend line prints before any model call.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

from app.services.llm_models import (
    MODELS,
    default_model_for_task,
    resolve_model,
)
from app.services.llm_request import JobBudget, complete_chat_detailed
from app.utils.discover_fun_tags import (
    FUN_TAG_DEFAULT_MIN_LIFETIME_VOLUME,
    FunMarketEntry,
    check_fun_real_trading,
    check_fun_still_ahead,
    check_fun_taste_guard,
    fun_market_ids_for_sub_tag,
    load_fun_markets_registry,
)
from app.utils.roundup_containers import (
    CONTAINERS_DATA_DIR,
    validate_roundup_definition,
)

logger = logging.getLogger(__name__)

#: Dedicated Anthropic key for the scout on Heroku app ``bainluck`` (#13102).
#: Read from this variable and nothing else (never ``ANTHROPIC_API_KEY``).
SCOUT_ANTHROPIC_API_KEY_ENV = "ANTHROPIC_API_KEY_SCOUT"
#: Feature gate for the scheduled nightly task.
SCOUT_ENABLED_ENV = "DISCOVER_FUN_SCOUT_ENABLED"

#: Decide 61-A / Ruling 276: B hard caps.
SCOUT_RUN_CAP_USD = 5.0
SCOUT_MONTHLY_CAP_USD = 30.0

#: Ruling 385: A (#13102) daily staging cap and minimum set size.
SCOUT_MAX_NEW_SETS_PER_DAY = 10
SCOUT_MIN_LIVE_MEMBERS = 3
#: #13544: target minimum size before stopping missing-member catalog lookup.
SCOUT_PREFERRED_MIN_MEMBERS = 4

#: Ruling 385: A (#13102): staged scout sets NEVER auto-promote to public;
#: promotion happens only after Alex grades "Keep".
SCOUT_AUTO_PROMOTE_TO_PUBLIC = False
SCOUT_PUBLIC_PROMOTION_GATE = "alex_keep"

#: Clean-day counter retained for telemetry; auto-promotion is permanently off.
SCOUT_CLEAN_DAYS_FOR_LICENCE = 7
LICENCE_AWAITING_LOOK = "awaiting_fable_look"
LICENCE_AUTO = "licensed_auto"
LICENCE_SUSPENDED = "suspended"

#: Visual looks a scout rule file may declare (#13102).
SCOUT_ALLOWED_LOOKS: frozenset[str] = frozenset({"map", "faces", "bars"})

SCOUT_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "discover"
SCOUT_STAGED_SETS_DIR = SCOUT_DATA_DIR / "scout_sets"
SCOUT_RETIRED_SETS_PATH = SCOUT_DATA_DIR / "scout_retired_sets.json"
SCOUT_GRADED_SETS_PATH = SCOUT_DATA_DIR / "scout_graded_sets.json"
SCOUT_LICENCE_STATE_PATH = SCOUT_DATA_DIR / "scout_licence_state.json"

#: Maximum un-truncated length of a scout card kicker (#13102 Fable Thu 1:15 AM look).
SCOUT_KICKER_MAX_CHARS = 32

#: Additional severe-harm guard layered on top of 273: B taste guard so violent
#: or geopolitical catastrophe markets (e.g. nuclear weapons, mass casualty)
#: are never proposed as "fun" sets even if a model suggests them.
_SCOUT_NON_FUN_HARM_RE = re.compile(
    r"\b("
    r"nuclear\s+weapon|nuke|detonat(?:e|ion)|dirty\s+bomb|"
    r"terror(?:ist|ism)|mass\s+shooting|genocide|assassination|"
    r"suicide|overdose|school\s+shooting"
    r")\b",
    re.IGNORECASE,
)

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9]+")
_NORM_TITLE_RE = re.compile(r"[^a-z0-9]+")

_TAG_BATCH_SIZE = 45
_DEFAULT_TOKENS_PER_TITLE = 22
_DEFAULT_TAG_PROMPT_OVERHEAD_PER_BATCH = 900
_DEFAULT_TAG_OUTPUT_TOKENS_PER_BATCH = 350
_TAG_MAX_OUTPUT_TOKENS_PER_BATCH = 4_000
_DEFAULT_SET_INPUT_TOKENS = 25_000
_DEFAULT_SET_OUTPUT_TOKENS = 16_000

_SCOUT_BANNED_VOICE_RE = re.compile(r"\b(?:traders?|bets?|betting)\b", re.IGNORECASE)
_SCOUT_FORBIDDEN_QUESTION_RE = re.compile(r"\bquestions?\b", re.IGNORECASE)
_LADDER_SCORE_RE = re.compile(
    r"(?:\b(?:rotten\s+tomatoes|metacritic|imdb)\s+score\b|"
    r"\bscore\s+on\s+(?:rotten\s+tomatoes|metacritic|imdb)\b)",
    re.IGNORECASE,
)
_LADDER_DATE_RE = re.compile(
    r"(?:\bwhen\s+will\b|"
    r"\bin\s+what\s+(?:month|year|quarter)\b|"
    r"\bby\s*(?:\.\.\.|…)\s*\??\s*$|"
    r"\brelease\s+date\b|"
    r"\bid?entity\s+be\s+proven\s+by\b|"
    r"\bbe\s+(?:announced|released|launched|proven)\s+by\s*(?:\.\.\.|…)?\s*\??\s*$)",
    re.IGNORECASE,
)
_LADDER_VALUE_RE = re.compile(
    r"(?:\bnet\s+worth\b|"
    r"\bhow\s+(?:low|high|much|many)\b|"
    r"\bbox\s+office\b|"
    r"\bfirst\s+week\s+sales\b|"
    r"\b(?:total\s+)?snowfall(?:\s+total)?\b|"
    r"\bpeak\s+(?:roni|temp|temperature|price)\b|"
    r"#\s*(?:of\s+)?(?:tweets|views|streams)\b|"
    r"\bhigher\s+strikes\b)",
    re.IGNORECASE,
)
_SCOUT_MECHANICAL_FAMILY_RE = re.compile(
    r"(?:point[\s-]+of[\s-]+sale\s+growth|\bpos\s+growth\b|\bsales\s+growth\b|"
    r"\bapp\s+downloads?\b|\bdownload\s+counts?\b|"
    r"\bdownloads?\s+in\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
    r"jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b|"
    r"\bmonthly\s+(?:sales|revenue|downloads?|installs?)\b)",
    re.IGNORECASE,
)
_SCOUT_POLITICAL_CATEGORIES: frozenset[str] = frozenset(
    {"politics", "geopolitics", "elections", "government"}
)
_SCOUT_POLITICAL_GOVERNANCE_RE = re.compile(
    r"\b(?:trump\s+administration|cabinet|prime\s+minister|vice\s+president|"
    r"president\s+of|presidential|senate|congress(?:man|woman)?|"
    r"house\s+of\s+representatives|governor|mayor|parliament|election|"
    r"primary|nominee|impeach(?:ment)?|tariffs?|supreme\s+court|referendum|"
    r"coalition|legislation|government\s+shutdown|"
    r"(?:out|resign(?:s|ing)?)\s+as\s+(?:prime\s+minister|president|vice\s+president|"
    r"minister|governor|chancellor|mayor))\b",
    re.IGNORECASE,
)
_SCOUT_POP_CULTURE_CROSSOVER_RE = re.compile(
    r"\b(?:snl|saturday\s+night\s+live|pope|vatican|aliens?|ufo|"
    r"taylor\s+swift|miss\s+universe|nobel|elon\s+musk|satoshi|"
    r"world\s+happiness|time\s+person|mrbeast|spotify|nuclear\s+fusion)\b",
    re.IGNORECASE,
)


class FunScoutSpendCapExceededError(RuntimeError):
    """Raised when a fun scout run would exceed Decide 61-A / 276: B caps."""


class FunScoutMissingKeyError(RuntimeError):
    """Raised when ``ANTHROPIC_API_KEY_SCOUT`` (or ``OPENAI_API_KEY``) is unset."""


@dataclass(frozen=True)
class ScoutMarketRow:
    """One open non-sports market presented to the scout."""

    market_id: int
    source: str
    title: str
    status: str = "open"
    category: Optional[str] = None
    resolution_date: Optional[datetime] = None
    volume: Optional[float] = None
    volume_24h: Optional[float] = None
    canonical_market_key: Optional[str] = None
    group_id: Optional[str] = None
    market_metadata: Optional[dict[str, Any]] = None
    event_date: Optional[str] = None


@dataclass(frozen=True)
class ScoutUncoveredFamily:
    """One uncovered family reported by ``grouping_sentinel``."""

    family_key: str
    sample_title: str
    open_count: int
    source: Optional[str] = None


@dataclass(frozen=True)
class ScoutTaggedMarket:
    """One market selected by the small-model tagging pass."""

    market_id: int
    fun_group: str
    reason: str
    is_fun_single: bool = False
    set_hint: Optional[str] = None


@dataclass(frozen=True)
class ScoutProposedSet:
    """Raw set proposal returned by the Claude set-writing pass."""

    slug: str
    name: str
    kicker: str
    category: str
    why_better_together: str
    look: str
    member_ids: tuple[int, ...]
    selector_kind: str = "fun_tag"
    title_ilike: Optional[str] = None
    template: Optional[str] = None
    footer: Optional[str] = None
    narrowed_name: Optional[str] = None
    narrowed_why_better_together: Optional[str] = None
    row_answers: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class ScoutSplitSetFinding:
    """Detected split-set fault where a subset shares a subject the rest lack (#13544)."""

    reason: str
    shared_feature: str
    coherent_indices: tuple[int, ...]
    outlier_indices: tuple[int, ...]
    trimmable: bool = True


@dataclass(frozen=True)
class ScoutKnownSet:
    """Already-graded or already-public set checked so the scout never duplicates work (#13102)."""

    source: str  # "graded" | "public"
    slug: str
    name: str
    member_ids: tuple[int, ...] = ()
    member_titles: tuple[str, ...] = ()
    grade: Optional[str] = None
    note: str = ""
    deck_id: Optional[str] = None
    graded_at: Optional[str] = None


@dataclass(frozen=True)
class ScoutKnownSetOverlap:
    """Detected overlap between a candidate scout set and a graded/public set (#13102)."""

    known_set: ScoutKnownSet
    matched_by_name: bool
    matched_by_slug: bool
    shared_member_ids: tuple[int, ...]
    shared_count: int
    candidate_count: int


@dataclass(frozen=True)
class ScoutValidatedSet:
    """Code-verified set ready to be written as a 60-A / 73-A rule file."""

    slug: str
    name: str
    kicker: str
    category: str
    why_better_together: str
    look: str
    members: tuple[ScoutMarketRow, ...]
    selector_kind: str
    title_ilike: Optional[str]
    template: Optional[str]
    footer: str
    dropped_members: tuple[tuple[int, str], ...] = ()
    deduped_members: tuple[tuple[int, int], ...] = ()
    trimmed_members: tuple[tuple[int, str], ...] = ()
    added_member_ids: tuple[int, ...] = ()
    trimmed_member_details: tuple[dict[str, Any], ...] = ()
    added_members: tuple[dict[str, Any], ...] = ()
    row_answers: tuple[tuple[int, str], ...] = ()


@dataclass
class ScoutLicenceState:
    """Decide 61-A licence tracker for scout-written sets."""

    status: str = LICENCE_AWAITING_LOOK
    clean_days: int = 0
    last_clean_day: Optional[str] = None
    suspended_reason: Optional[str] = None
    suspended_at: Optional[str] = None
    suspended_slug: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "clean_days": self.clean_days,
            "last_clean_day": self.last_clean_day,
            "suspended_reason": self.suspended_reason,
            "suspended_at": self.suspended_at,
            "suspended_slug": self.suspended_slug,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ScoutLicenceState":
        status = str(data.get("status") or LICENCE_AWAITING_LOOK)
        if status not in {LICENCE_AWAITING_LOOK, LICENCE_AUTO, LICENCE_SUSPENDED}:
            status = LICENCE_AWAITING_LOOK
        return cls(
            status=status,
            clean_days=max(0, int(data.get("clean_days") or 0)),
            last_clean_day=str(data["last_clean_day"]) if data.get("last_clean_day") else None,
            suspended_reason=(
                str(data["suspended_reason"]) if data.get("suspended_reason") else None
            ),
            suspended_at=str(data["suspended_at"]) if data.get("suspended_at") else None,
            suspended_slug=(
                str(data["suspended_slug"]) if data.get("suspended_slug") else None
            ),
        )


def is_fun_scout_enabled() -> bool:
    """Return True only when ``DISCOVER_FUN_SCOUT_ENABLED`` is explicitly on."""
    raw = os.getenv(SCOUT_ENABLED_ENV, "false").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def check_scout_anthropic_key_status() -> dict[str, Any]:
    """Report whether ``ANTHROPIC_API_KEY_SCOUT`` is set and its character count.

    Never returns, copies, or logs any character of the secret itself.
    """
    raw_value = os.environ.get(SCOUT_ANTHROPIC_API_KEY_ENV)
    cleaned = raw_value.strip() if isinstance(raw_value, str) else ""
    char_count = sum(1 for _ in cleaned)
    return {
        "env": SCOUT_ANTHROPIC_API_KEY_ENV,
        "is_set": char_count > 0,
        "length": char_count,
    }


def build_scout_anthropic_client() -> Any:
    """Build an Anthropic SDK client reading ONLY ``ANTHROPIC_API_KEY_SCOUT``."""
    api_key = (os.getenv(SCOUT_ANTHROPIC_API_KEY_ENV) or "").strip()
    if not api_key:
        raise FunScoutMissingKeyError(
            f"{SCOUT_ANTHROPIC_API_KEY_ENV} is not set in this environment"
        )
    import anthropic

    return anthropic.Anthropic(api_key=api_key, timeout=240.0, max_retries=0)


def build_scout_openai_client() -> Any:
    """Build an OpenAI SDK client with finite timeout and ``max_retries=0``."""
    api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        raise FunScoutMissingKeyError("OPENAI_API_KEY is not set in this environment")
    import openai

    return openai.OpenAI(api_key=api_key, timeout=60.0, max_retries=0)


# ---------------------------------------------------------------------------
# Decide 61-A / Ruling 276: B spend estimate & cap enforcement
# ---------------------------------------------------------------------------


def estimate_fun_scout_spend(
    title_count: int,
    *,
    tag_model: Optional[str] = None,
    set_model: Optional[str] = None,
    prior_monthly_spend_usd: float = 0.0,
    tokens_per_title: int = _DEFAULT_TOKENS_PER_TITLE,
    set_input_tokens: int = _DEFAULT_SET_INPUT_TOKENS,
    set_output_tokens: int = _DEFAULT_SET_OUTPUT_TOKENS,
    run_cap_usd: float = SCOUT_RUN_CAP_USD,
    monthly_cap_usd: float = SCOUT_MONTHLY_CAP_USD,
) -> dict[str, Any]:
    """Estimate token usage and USD cost before any model call (Decide 61-A)."""
    t_model = tag_model or resolve_model("fun_scout_tag")
    s_model = set_model or resolve_model("fun_scout_sets")
    t_spec = MODELS[t_model]
    s_spec = MODELS[s_model]

    count = max(0, int(title_count))
    batches = max(1, (count + _TAG_BATCH_SIZE - 1) // _TAG_BATCH_SIZE) if count else 0
    tag_in = count * max(1, int(tokens_per_title)) + batches * _DEFAULT_TAG_PROMPT_OVERHEAD_PER_BATCH
    tag_out = batches * _DEFAULT_TAG_OUTPUT_TOKENS_PER_BATCH
    tag_cost = (tag_in * t_spec.input_per_m + tag_out * t_spec.output_per_m) / 1_000_000.0

    set_in = max(0, int(set_input_tokens)) if count else 0
    set_out = max(0, int(set_output_tokens)) if count else 0
    set_cost = (set_in * s_spec.input_per_m + set_out * s_spec.output_per_m) / 1_000_000.0

    est_run = round(tag_cost + set_cost, 6)
    prior = round(float(prior_monthly_spend_usd), 6)
    projected = round(prior + est_run, 6)
    within_run = est_run <= float(run_cap_usd)
    within_month = projected <= float(monthly_cap_usd)

    return {
        "tag_model": t_model,
        "set_model": s_model,
        "title_count": count,
        "tag_batches": batches,
        "tag_input_tokens": tag_in,
        "tag_output_tokens": tag_out,
        "tag_cost_usd": round(tag_cost, 6),
        "set_input_tokens": set_in,
        "set_output_tokens": set_out,
        "set_cost_usd": round(set_cost, 6),
        "estimated_run_cost_usd": est_run,
        "run_cap_usd": float(run_cap_usd),
        "prior_monthly_spend_usd": prior,
        "projected_monthly_spend_usd": projected,
        "monthly_cap_usd": float(monthly_cap_usd),
        "within_caps": bool(within_run and within_month),
    }


def format_fun_scout_pre_run_spend_line(estimate: Mapping[str, Any]) -> str:
    """Format the mandatory Decide 61-A pre-run spend line."""
    return (
        f"[discover-fun-scout] tag_model={estimate.get('tag_model')} "
        f"set_model={estimate.get('set_model')} "
        f"titles={int(estimate.get('title_count') or 0)} "
        f"est_run_cost=${float(estimate.get('estimated_run_cost_usd') or 0.0):.4f} "
        f"(tag=${float(estimate.get('tag_cost_usd') or 0.0):.4f}, "
        f"sets=${float(estimate.get('set_cost_usd') or 0.0):.4f}, "
        f"cap=${float(estimate.get('run_cap_usd') or SCOUT_RUN_CAP_USD):.2f}) "
        f"projected_month=${float(estimate.get('projected_monthly_spend_usd') or 0.0):.4f} "
        f"(cap=${float(estimate.get('monthly_cap_usd') or SCOUT_MONTHLY_CAP_USD):.2f})"
    )


def assert_fun_scout_within_caps(estimate: Mapping[str, Any]) -> str:
    """Log the mandatory pre-run spend line and refuse if either cap is breached."""
    line = format_fun_scout_pre_run_spend_line(estimate)
    logger.info(line)
    if not estimate.get("within_caps"):
        raise FunScoutSpendCapExceededError(
            f"Fun scout run exceeds Decide 61-A / 276: B spend cap: {line}"
        )
    return line


# ---------------------------------------------------------------------------
# Step 3: Code-enforced member & set verification (never trusted to a model)
# ---------------------------------------------------------------------------


def _slugify(value: str) -> str:
    slug = _SLUG_CLEAN_RE.sub("-", (value or "").strip().lower()).strip("-")
    return slug[:72]


def _normalized_title_key(title: str) -> str:
    cleaned = (title or "").strip().lower()
    cleaned = re.sub(r"\b(will|the|a|an|by|in|on|of|for|to|be)\b", " ", cleaned)
    return _NORM_TITLE_RE.sub(" ", cleaned).strip()


def _parse_optional_date(raw: Optional[str | date]) -> Optional[date]:
    if raw is None:
        return None
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    if isinstance(raw, datetime):
        return raw.date()
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return None


def check_scout_member(
    market: Optional[ScoutMarketRow],
    *,
    min_volume: float = FUN_TAG_DEFAULT_MIN_LIFETIME_VOLUME,
    now: Optional[datetime] = None,
) -> tuple[bool, Optional[str]]:
    """Verify one candidate market purely in code."""
    if market is None:
        return False, "market_missing"
    if (market.status or "").strip().lower() != "open":
        return False, f"not_open:{market.status}"

    vol_ok, vol_reason = check_fun_real_trading(
        market.volume, min_lifetime_volume=int(min_volume)
    )
    if not vol_ok:
        return False, vol_reason

    taste_ok, taste_reason = check_fun_taste_guard(market.title)
    if not taste_ok:
        return False, taste_reason

    if _SCOUT_NON_FUN_HARM_RE.search(market.title or ""):
        return False, "taste_guard:severe_harm"

    check_now = now or datetime.now(timezone.utc)
    ahead_ok, ahead_reason = check_fun_still_ahead(
        title=market.title,
        status=market.status,
        resolution_date=market.resolution_date,
        sport_category=market.category,
        market_metadata=market.market_metadata,
        now=check_now,
        event_date=_parse_optional_date(market.event_date),
    )
    if not ahead_ok:
        return False, ahead_reason

    return True, None


def dedupe_cross_venue_members(
    members: Sequence[ScoutMarketRow],
) -> tuple[list[ScoutMarketRow], list[tuple[int, int]]]:
    """Keep at most one row when Kalshi and Polymarket list the same market.

    Returns ``(kept_rows, deduped_pairs)`` where each deduped pair is
    ``(dropped_market_id, kept_market_id)``.
    """
    ordered = sorted(
        members,
        key=lambda m: (
            -(float(m.volume) if m.volume is not None else -1.0),
            -(float(m.volume_24h) if m.volume_24h is not None else -1.0),
            m.market_id,
        ),
    )
    kept: list[ScoutMarketRow] = []
    seen_canonical: dict[str, int] = {}
    seen_title: dict[str, int] = {}
    deduped: list[tuple[int, int]] = []

    for row in ordered:
        ckey = (row.canonical_market_key or "").strip().lower()
        tkey = _normalized_title_key(row.title)
        if ckey and ckey in seen_canonical:
            deduped.append((row.market_id, seen_canonical[ckey]))
            continue
        if tkey and tkey in seen_title:
            deduped.append((row.market_id, seen_title[tkey]))
            continue
        kept.append(row)
        if ckey:
            seen_canonical[ckey] = row.market_id
        if tkey:
            seen_title[tkey] = row.market_id
    return kept, deduped


_BLURB_NUMBER_WORDS: dict[str, int] = {
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}
_BLURB_LEADING_STARTERS: frozenset[str] = frozenset(
    {
        "a",
        "across",
        "add",
        "adding",
        "after",
        "all",
        "alongside",
        "an",
        "before",
        "between",
        "both",
        "combine",
        "combining",
        "compare",
        "comparing",
        "count",
        "counting",
        "during",
        "each",
        "even",
        "every",
        "everyday",
        "everything",
        "fans",
        "few",
        "fill",
        "five",
        "follow",
        "following",
        "for",
        "four",
        "from",
        "grouped",
        "grouping",
        "guess",
        "guessing",
        "here",
        "how",
        "in",
        "many",
        "most",
        "near",
        "next",
        "no",
        "on",
        "once",
        "one",
        "over",
        "point",
        "put",
        "putting",
        "read",
        "reading",
        "rumors",
        "seeing",
        "several",
        "side",
        "six",
        "some",
        "the",
        "there",
        "these",
        "this",
        "those",
        "three",
        "together",
        "track",
        "tracking",
        "two",
        "watch",
        "watching",
        "what",
        "when",
        "where",
        "whether",
        "which",
        "who",
        "why",
        "will",
        "with",
        "your",
    }
)
_BLURB_GENERIC_PHRASES: frozenset[str] = frozenset(
    {
        "all star",
        "big game",
        "billboard hot",
        "box office",
        "cabinet departures",
        "fan forum",
        "first week",
        "golden globe",
        "golden globes",
        "hall of fame",
        "hip hop",
        "hot 100",
        "millennium prize",
        "mother nature",
        "new year",
        "nobel prize",
        "opening weekend",
        "pacific northwest",
        "point of sale",
        "pop and r&b",
        "prime minister",
        "r&b",
        "rap and r&b",
        "rock and roll",
        "rotten tomatoes",
        "super bowl",
        "united states",
        "vice president",
        "white house",
        "world cup",
        "world happiness",
        "year in search",
    }
)
_BLURB_CONNECTORS: frozenset[str] = frozenset({"of", "the", "in", "and", "vs"})
_MAP_GENERIC_NON_PLACES: frozenset[str] = frozenset(
    {
        "us",
        "usa",
        "united states",
        "america",
        "atlantic",
        "pacific",
        "earth",
        "world",
        "global",
        "planet",
        "north america",
        "south america",
        "europe",
        "asia",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "dec",
        "jan",
        "nov",
    }
)
_MAP_KNOWN_PLACES: frozenset[str] = frozenset(
    {
        "amsterdam",
        "arizona",
        "aspen",
        "atlanta",
        "austin",
        "barcelona",
        "beijing",
        "berlin",
        "big bear",
        "big sky",
        "boston",
        "brazil",
        "breckenridge",
        "brooklyn",
        "california",
        "canada",
        "charlotte",
        "chicago",
        "china",
        "colorado",
        "dallas",
        "denver",
        "detroit",
        "dubai",
        "florida",
        "france",
        "germany",
        "hong kong",
        "houston",
        "india",
        "italy",
        "jackson hole",
        "japan",
        "killington",
        "lake tahoe",
        "las vegas",
        "london",
        "los angeles",
        "madrid",
        "mammoth",
        "manhattan",
        "melbourne",
        "mexico",
        "mexico city",
        "miami",
        "minneapolis",
        "montana",
        "montreal",
        "nashville",
        "nevada",
        "new orleans",
        "new york",
        "new york city",
        "nyc",
        "orlando",
        "park city",
        "paris",
        "philadelphia",
        "phoenix",
        "portland",
        "rio de janeiro",
        "rome",
        "salt lake city",
        "san diego",
        "san francisco",
        "seattle",
        "seoul",
        "shanghai",
        "singapore",
        "south korea",
        "spain",
        "steamboat",
        "stowe",
        "sun valley",
        "sydney",
        "tahoe",
        "telluride",
        "texas",
        "tokyo",
        "toronto",
        "united kingdom",
        "utah",
        "vail",
        "vancouver",
        "vermont",
        "washington",
        "whistler",
    }
)
_MAP_FEATURE_RE = re.compile(
    r"\b(Lake\s+[A-Z][a-z]+|[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s+"
    r"(?:Mountain(?:\s+Resort)?|Ski\s+Resort|Resort|Peak|Lake|River|Valley|Harbor|Bay|Island))\b"
)
_MAP_WEATHER_IN_RE = re.compile(
    r"\b(?:snow|snowfall|rain|rainfall|temperatures?|weather|landfall|flood(?:ing)?|"
    r"heat\s*wave|freeze)\s+in\s+([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})?)"
)
_DROPPED_GENERIC_TOKENS: frozenset[str] = frozenset(
    {
        "after",
        "before",
        "best",
        "big",
        "billion",
        "day",
        "dec",
        "first",
        "game",
        "global",
        "how",
        "jan",
        "last",
        "main",
        "month",
        "more",
        "most",
        "new",
        "next",
        "nov",
        "open",
        "score",
        "season",
        "set",
        "show",
        "the",
        "top",
        "tour",
        "what",
        "when",
        "which",
        "who",
        "will",
        "winner",
        "world",
        "year",
    }
)


def _fold_text(text: str) -> str:
    cleaned = (text or "").replace("\u2019", "'").replace("\u2018", "'")
    decomposed = unicodedata.normalize("NFKD", cleaned)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def _blurb_tokens_present(
    phrase_tokens: Sequence[str],
    member_text_folded: str,
    member_words: set[str],
    member_initials: set[str] | frozenset[str] = frozenset(),
    acronym_tokens: frozenset[str] = frozenset(),
) -> bool:
    for tok in phrase_tokens:
        if tok in acronym_tokens and tok in member_initials:
            continue
        if len(tok) <= 2:
            if tok not in member_words:
                return False
        elif tok not in member_text_folded and tok not in member_words:
            return False
    return True


def _extract_sig_tokens_and_acronyms(
    words: Sequence[str],
) -> tuple[list[str], frozenset[str]]:
    sig_tokens: list[str] = []
    acronyms: set[str] = set()
    for raw in words:
        stripped = raw.strip(".,\"'()")
        folded = _fold_text(stripped)
        if not folded or folded in _BLURB_CONNECTORS or len(stripped) < 2:
            continue
        sig_tokens.append(folded)
        if sum(1 for ch in stripped if ch.isupper()) >= 2:
            acronyms.add(folded)
    return sig_tokens, frozenset(acronyms)


def _extract_member_initials(members: Sequence[ScoutMarketRow]) -> set[str]:
    initials: set[str] = set()

    def _emit_run(run: list[str]) -> None:
        n = len(run)
        if 2 <= n <= 5:
            initials.add("".join(run))
        if n >= 3:
            for start in range(n):
                for end in range(start + 3, min(n, start + 5) + 1):
                    initials.add("".join(run[start:end]))

    for row in members:
        words = re.findall(r"[A-Za-z][A-Za-z.]*", row.title or "")
        cap_runs: list[str] = []
        for w in words:
            clean_w = w.replace(".", "")
            if clean_w.isupper() and 2 <= len(clean_w) <= 5:
                initials.add(clean_w.lower())
            if w[0].isupper():
                cap_runs.append(w[0].lower())
            else:
                _emit_run(cap_runs)
                cap_runs = []
        _emit_run(cap_runs)
    return initials


def check_scout_voice_words(
    name: str,
    kicker: str,
    why_better_together: str,
    footer: str,
) -> Optional[str]:
    """Rule 3.1: Reject betting/gambling voice (`traders`, `bets`, `betting`)."""
    for field in (name, kicker, why_better_together, footer):
        match = _SCOUT_BANNED_VOICE_RE.search(field or "")
        if match:
            return f"banned_voice_word:{match.group(0).lower()}"
    return None


def check_scout_no_question_word(
    name: str,
    kicker: str,
    why_better_together: str,
    footer: str,
) -> Optional[str]:
    """Fable Thu 1:15 AM look (c): never refer to a market as a 'question'."""
    for field in (name, kicker, why_better_together, footer):
        match = _SCOUT_FORBIDDEN_QUESTION_RE.search(field or "")
        if match:
            return f"forbidden_word:{match.group(0).lower()}"
    return None


def normalize_scout_kicker(
    raw_kicker: Optional[str],
    *,
    max_chars: int = SCOUT_KICKER_MAX_CHARS,
) -> str:
    """Fable Thu 1:15 AM look (b): keep valid short kickers whole, or omit (`\"\"`) — never slice."""
    cleaned = re.sub(r"\s+", " ", (raw_kicker or "").strip()).upper()
    if not cleaned or len(cleaned) > max(1, int(max_chars)):
        return ""
    return cleaned


def normalize_scout_row_answers(
    raw_answers: Any,
) -> tuple[tuple[int, str], ...]:
    """Normalize per-member stated ladder answers (`{market_id: answer}` or pairs)."""
    pairs: dict[int, str] = {}
    if isinstance(raw_answers, Mapping):
        items: Iterable[tuple[Any, Any]] = raw_answers.items()
    elif isinstance(raw_answers, Sequence) and not isinstance(raw_answers, (str, bytes)):
        items = (
            (item[0], item[1])
            for item in raw_answers
            if isinstance(item, (tuple, list)) and len(item) >= 2
        )
    else:
        return ()
    for raw_id, raw_ans in items:
        try:
            mid = int(raw_id)
        except (TypeError, ValueError):
            continue
        ans = re.sub(r"\s+", " ", str(raw_ans or "").strip())
        if mid > 0 and ans:
            pairs[mid] = ans
    return tuple(sorted(pairs.items()))


def classify_scout_member_shape(row: ScoutMarketRow) -> str:
    """Classify a scout member as ``yes_no`` vs ``score_ladder`` / ``date_ladder`` / ``value_ladder``."""
    meta = row.market_metadata if isinstance(row.market_metadata, Mapping) else {}
    hint = str(meta.get("row_shape") or meta.get("market_shape") or "").strip().lower()
    if hint in {"yes_no", "score_ladder", "date_ladder", "value_ladder"}:
        return hint
    title = str(row.title or "").strip()
    if _LADDER_SCORE_RE.search(title):
        return "score_ladder"
    if _LADDER_DATE_RE.search(title):
        return "date_ladder"
    if _LADDER_VALUE_RE.search(title):
        return "value_ladder"
    return "yes_no"


def _stated_ladder_answer_for_row(
    row: ScoutMarketRow,
    answers_map: Mapping[int, str],
) -> str:
    meta = row.market_metadata if isinstance(row.market_metadata, Mapping) else {}
    raw = (
        answers_map.get(int(row.market_id))
        or str(meta.get("row_answer") or "")
        or str(meta.get("ladder_answer") or "")
        or str(meta.get("context_line") or "")
    )
    cleaned = re.sub(r"\s+", " ", str(raw or "").strip())
    if not cleaned:
        return ""
    if _normalized_title_key(cleaned) == _normalized_title_key(row.title):
        return ""
    return cleaned


def check_scout_mixed_ladder_answers(
    members: Sequence[ScoutMarketRow],
    *,
    row_answers: Mapping[int, str] | Sequence[tuple[int, str]] = (),
) -> Optional[str]:
    """Fable Thu 1:15 AM look (d): mixed yes/no + ladder/score sets must state each ladder row's answer."""
    if not members:
        return None
    answers_map = dict(normalize_scout_row_answers(row_answers))
    shapes = [classify_scout_member_shape(row) for row in members]
    has_yes_no = "yes_no" in shapes
    ladder_rows = [row for row, shape in zip(members, shapes) if shape != "yes_no"]
    if not has_yes_no or not ladder_rows:
        return None
    missing = [
        str(row.market_id)
        for row in ladder_rows
        if not _stated_ladder_answer_for_row(row, answers_map)
    ]
    if missing:
        return f"mixed_ladder_missing_row_answer:{','.join(missing)}"
    return None


def check_scout_blurb_matches_members(
    why_better_together: str,
    members: Sequence[ScoutMarketRow],
    dropped_rows: Sequence[tuple[ScoutMarketRow, str]] = (),
) -> Optional[str]:
    """Rule 3.2: Blurb mentions only entities/counts present in the surviving set."""
    blurb_norm = (why_better_together or "").replace("\u2019", "'").replace("\u2018", "'")
    blurb_folded = _fold_text(blurb_norm)
    blurb_words = set(re.findall(r"[a-z0-9]+", blurb_folded))

    count_match = re.search(
        r"\b(?:these|all|the)\s+(two|three|four|five|six|seven|eight|nine|ten|\d+)\s+"
        r"(?:markets?|questions?)\b",
        blurb_folded,
    )
    if count_match:
        raw_num = count_match.group(1)
        stated = _BLURB_NUMBER_WORDS.get(raw_num)
        if stated is None and raw_num.isdigit():
            stated = int(raw_num)
        if stated is not None and stated != len(members):
            return f"blurb_member_count_mismatch:{stated}!={len(members)}"

    member_text_folded = _fold_text(" ".join(m.title for m in members))
    member_words = set(re.findall(r"[a-z0-9]+", member_text_folded))
    member_initials = _extract_member_initials(members)

    # Reject any distinctive entity from a dropped/filtered candidate left in the blurb
    for dropped_row, _reason in dropped_rows:
        for cap_word in re.findall(r"\b[A-Z][a-z]{2,}\b", dropped_row.title or ""):
            folded_tok = _fold_text(cap_word)
            if (
                folded_tok in _DROPPED_GENERIC_TOKENS
                or folded_tok in member_text_folded
                or folded_tok in member_words
            ):
                continue
            if folded_tok in blurb_words:
                return f"blurb_mentions_dropped_member:{cap_word}"

    # Split on sentence punctuation and possessives ('s) so "Jordan Peele's Marvel debut"
    # isolates "Jordan Peele" cleanly instead of merging across the possessive.
    clauses = re.split(r"[.!?;:\n]+|'s\b", blurb_norm)
    phrase_re = re.compile(
        r"\b[A-Z][A-Za-z0-9+&-]+(?:\s+(?:(?:of|the|in|and|vs\.?)\s+)?[A-Z][A-Za-z0-9+&-]+){1,4}\b"
    )
    for clause in clauses:
        for match in phrase_re.finditer(clause):
            words = match.group(0).split()
            while len(words) > 1 and _fold_text(words[0]) in _BLURB_LEADING_STARTERS:
                words.pop(0)
            if len(words) < 2:
                continue
            cleaned = " ".join(words)
            folded_phrase = _fold_text(cleaned)
            if folded_phrase in _BLURB_GENERIC_PHRASES:
                continue
            sig_tokens, acronym_tokens = _extract_sig_tokens_and_acronyms(words)
            if len(sig_tokens) < 2:
                continue
            if not _blurb_tokens_present(
                sig_tokens, member_text_folded, member_words, member_initials, acronym_tokens
            ):
                return f"blurb_mentions_unlisted_member:{cleaned}"

    # Check single proper names inside 3+ proper-name comma lists (e.g. "Drake, Kendrick, Travis, Ye and Don Toliver")
    list_re = re.compile(
        r"\b([A-Z][A-Za-z0-9+&-]+(?:\s+[A-Z][A-Za-z0-9+&-]+)*"
        r"(?:\s*,\s*(?:the\s+)?[A-Z][A-Za-z0-9+&-]+(?:\s+[A-Z][A-Za-z0-9+&-]+)*)+"
        r"\s+(?:and|or)\s+(?:the\s+)?[A-Z][A-Za-z0-9+&-]+(?:\s+[A-Z][A-Za-z0-9+&-]+)*)"
    )
    for lmatch in list_re.finditer(blurb_norm):
        items = re.split(r"\s*,\s*|\s+(?:and|or)\s+", lmatch.group(1))
        if len(items) < 3:
            continue
        for item in items:
            words = item.split()
            while words and _fold_text(words[0]) in _BLURB_LEADING_STARTERS:
                words.pop(0)
            if not words:
                continue
            cleaned = " ".join(words)
            folded_item = _fold_text(cleaned)
            if folded_item in _BLURB_GENERIC_PHRASES:
                continue
            if len(words) == 1:
                tok = folded_item
                if (
                    tok in _DROPPED_GENERIC_TOKENS
                    or tok in member_words
                    or tok in member_text_folded
                    or tok in member_initials
                ):
                    continue
                return f"blurb_mentions_unlisted_member:{cleaned}"
            sig_tokens, acronym_tokens = _extract_sig_tokens_and_acronyms(words)
            if sig_tokens and not _blurb_tokens_present(
                sig_tokens, member_text_folded, member_words, member_initials, acronym_tokens
            ):
                return f"blurb_mentions_unlisted_member:{cleaned}"

    return None


def _extract_specific_places(title: str) -> set[str]:
    """Extract specific geographic pin candidates from a market title for `map` validation."""
    places: set[str] = set()
    clean_title = (title or "").replace("\u2019", "'")
    folded = _fold_text(re.sub(r"new\s+york\s+times", " ", _fold_text(clean_title)))

    for feat in _MAP_FEATURE_RE.findall(clean_title):
        key = _fold_text(feat).strip()
        if key and key not in _MAP_GENERIC_NON_PLACES:
            places.add(key)

    for weather_loc in _MAP_WEATHER_IN_RE.findall(clean_title):
        key = _fold_text(weather_loc).strip()
        if key and key not in _MAP_GENERIC_NON_PLACES:
            places.add(key)

    for place in _MAP_KNOWN_PLACES:
        if re.search(r"\b" + re.escape(place) + r"\b", folded):
            canonical = "new york" if place in {"nyc", "new york city"} else place
            places.add(canonical)

    # Collapse overlapping spans (e.g. "big bear" + "big bear mountain resort" -> 1 pin).
    collapsed: set[str] = set()
    for p in sorted(places, key=len):
        if any(existing in p for existing in collapsed):
            continue
        collapsed.add(p)
    return collapsed


def check_scout_map_look_places(
    look: str,
    members: Sequence[ScoutMarketRow],
) -> Optional[str]:
    """Rule 3.3: `look='map'` is permitted only when members are distinct specific places."""
    if (look or "").strip().lower() != "map":
        return None
    members_with_place = 0
    distinct_places: set[str] = set()
    for row in members:
        found = _extract_specific_places(row.title)
        if found:
            members_with_place += 1
            distinct_places.update(found)
    required_members = max(SCOUT_MIN_LIVE_MEMBERS, math.ceil(len(members) * 0.6))
    if members_with_place < required_members or len(distinct_places) < SCOUT_MIN_LIVE_MEMBERS:
        return f"map_look_requires_places:{members_with_place}/{len(members)}"
    return None


def check_scout_no_mechanical_sales_downloads(
    name: str,
    why_better_together: str,
    members: Sequence[ScoutMarketRow],
) -> Optional[str]:
    """Rule 3.4: Reject monthly POS/sales-growth and app-download-count families."""
    for text in [name, why_better_together, *(m.title for m in members)]:
        if _SCOUT_MECHANICAL_FAMILY_RE.search(text or ""):
            return "mechanical_sales_or_downloads_family"
    return None


def _is_political_market(row: ScoutMarketRow) -> bool:
    title = row.title or ""
    if _SCOUT_POP_CULTURE_CROSSOVER_RE.search(title):
        return False
    if _SCOUT_POLITICAL_GOVERNANCE_RE.search(title):
        return True
    cat = (row.category or "").strip().lower()
    return cat in _SCOUT_POLITICAL_CATEGORIES


def check_scout_no_politics_only_set(
    category: str,
    name: str,
    members: Sequence[ScoutMarketRow],
) -> Optional[str]:
    """Rule 3.5: Reject politics-only or routine government/election sets."""
    if (category or "").strip().lower() in _SCOUT_POLITICAL_CATEGORIES:
        return "politics_only_set:category"
    if not members:
        return None
    political_count = sum(1 for row in members if _is_political_market(row))
    if political_count >= max(1, math.ceil(len(members) * 0.6)):
        return "politics_only_set:members"
    return None


_CONSUMER_PRICE_SET_TITLE_RE = re.compile(
    r"\b(?:what\s+(?:things|stuff)\s+costs?|everyday\s+prices?)\b",
    re.IGNORECASE,
)
_CONSUMER_PRICE_MEMBER_RE = re.compile(
    r"(?:\b(?:ticket\s+price|eggs?\s+price|gas\s+prices?|diesel\s+price|"
    r"hot\s+dog\s+combo\s+price|big\s+mac\s+price|burrito\s+price)\b|"
    r":\s*price\s+in\s+20\d\d\b)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# #13544: Split-set coherence gate and <4-member missing-member fill
# ---------------------------------------------------------------------------

_SPLIT_QUOTED_RE = re.compile(r'["\u201c][^"\u201d]{2,140}["\u201d]')
_SPLIT_UNIFIED_ANCHOR_STOP: frozenset[str] = frozenset(
    {
        "a", "an", "the", "in", "on", "at", "to", "of", "for", "by", "or", "and",
        "is", "are", "be", "will", "who", "what", "when", "where", "which", "how",
        "many", "more", "most", "this", "that", "his", "her", "their", "its", "with",
        "from", "as", "before", "after", "during", "next", "new", "first", "last",
        "best", "year", "years", "2025", "2026", "2027", "2028", "2029", "2030",
        "1", "2", "3", "2nd", "3rd", "vs", "get", "gets", "make", "makes", "hit",
        "hits", "win", "wins", "winner", "winners", "does", "do", "have", "has",
        "one", "two", "three", "four", "five", "six", "other", "another", "any",
        "all", "over", "under", "into", "out", "up", "about", "among", "highest",
        "biggest", "total", "show", "movie", "film", "game", "work", "season",
        "series", "person", "time",
    }
)
_SPLIT_TITLE_SUBJECT_STOP: frozenset[str] = _SPLIT_UNIFIED_ANCHOR_STOP | frozenset(
    {
        "pure", "long", "shot", "shots", "hardest", "problem", "problems",
        "science", "earth", "rattled", "gavel", "drop", "summed", "title",
        "titles", "still", "big", "minus", "football", "wild", "card", "cards",
        "stuff", "thing", "things", "cost", "costs", "now", "ever", "come",
        "never", "finale", "week", "night", "countdown", "showdown", "fresh",
        "rotten", "put", "ring", "take", "takes", "home", "gold", "nomination",
        "nominations", "opening", "weekend", "box", "office", "america", "top",
        "song", "songs", "album", "albums", "chart", "music", "tv", "back",
        "release", "released", "announce", "announced",
    }
)
_SPLIT_SUBJECT_ALIASES: dict[str, tuple[str, ...]] = {
    "gta": ("gta vi", "grand theft auto vi", "grand theft auto 6", "gta 6"),
    "elon": ("elon musk", "elon", "tesla", "spacex", "xai", "neuralink"),
    "record": ("record", "album", "selling", "sales", "cd", "vinyl"),
    "moon": ("moon", "lunar"),
    "taylor": ("taylor swift", "taylor"),
    "cast": ("cast",),
    "festival": ("festival",),
    "headliner": ("headliner", "headliners"),
    "ai": ("ai", "agi"),
}
_TEMPLATE_SUFFIX_ROLE_FAMILIES: dict[str, tuple[str, ...]] = {
    "cast": ("cast", "actor", "actress"),
}
_QUESTION_STEM_EQUIVALENT_TERMS: dict[str, tuple[str, ...]] = {
    "movie": ("movie", "film", "box office", "opening weekend", "gross", "grossing"),
}
_SPLIT_CLAUSE_STARTERS: frozenset[str] = frozenset(
    {
        "will", "who", "what", "when", "where", "which", "how", "is", "are",
        "does", "do", "can", "could", "should", "would", "top", "next",
        "major", "human", "best", "most", "first", "last", "new", "another",
        "two", "three",
    }
)
_SPLIT_PERSON_NON_NAMES: frozenset[str] = frozenset(
    {
        "united states", "new york", "los angeles", "san francisco", "new orleans",
        "golden globe", "golden globes", "rotten tomatoes", "box office", "big game",
        "world cup", "super bowl", "hall of fame", "year in search", "game awards",
        "the game awards", "millennium prize", "best picture", "best actor",
        "best actress", "best director", "best supporting", "best original",
        "best narrative", "best audio", "best mobile", "best television",
        "opening weekend", "top spotify", "top us", "sport illustrated",
        "sports illustrated", "swimsuit issue", "saturday night", "night live",
        "human moon", "first week", "album equivalent", "equivalent units",
        "physical and", "digital sales", "sales combined", "cover models",
        "cover model", "new episode", "stranger things", "hunger games",
        "angry birds", "open world", "cliff booth", "miami vice",
        "miles morales", "iron man", "dune part", "avengers doomsday",
        "grand theft", "theft auto", "nuclear fusion", "merriam webster",
        "oxford word", "time person", "sports personality", "bbc sports",
        "critics choice", "choice awards", "the voice", "dancing with",
        "minnesota yacht", "yacht club", "club festival", "jazz heritage",
        "largest company", "searched person", "spotify artist", "spotify song",
        "spotify album", "motion picture", "sale growth", "sales growth",
        "billboard hot",
    }
)
_SPLIT_PLATFORM_BRANDS: tuple[str, ...] = (
    "spotify",
    "billboard",
    "apple music",
    "netflix",
    "youtube",
    "tiktok",
    "instagram",
    "twitch",
    "hbo",
    "disney+",
    "hulu",
    "amazon",
    "vogue",
    "espn",
    "pitchfork",
    "rolling stone",
    "metacritic",
    "rotten tomatoes",
)
_AWAITED_RELEASE_PATTERN_RE = re.compile(
    r"(?:\bwhen\s+will\b.*\brelease\b"
    r"|\bnew\s+(?:album|episode|season|trailer|game|book)\b"
    r"|\bannounced?\s+(?:before|in\s+202\d)\b"
    r"|\breleased?\s+(?:by|before|in\s+202\d)\b)",
    re.IGNORECASE,
)
_AWAITED_TITLE_HINT_RE = re.compile(
    r"\b(?:come\s+out|ever|await(?:ed|ing)|release\s+date|this\s+year\s+or\s+never|countdown)\b",
    re.IGNORECASE,
)


def check_scout_price_set_context(
    name: str,
    members: Sequence[ScoutMarketRow | Mapping[str, Any]],
) -> Optional[str]:
    """Rule 3.7 (#13544 Ask 4): Keep consumer price sets off Discover without per-row context."""
    if not members:
        return None
    titles: list[str] = []
    missing_context = 0
    price_hits = 0
    for m in members:
        if isinstance(m, Mapping):
            t = str(m.get("title") or "")
            meta = m.get("market_metadata")
            has_ctx = bool(
                str(m.get("context_line") or "").strip()
                or (isinstance(meta, Mapping) and str(meta.get("context_line") or "").strip())
            )
        else:
            t = str(m.title or "")
            meta = m.market_metadata
            has_ctx = bool(
                isinstance(meta, Mapping) and str(meta.get("context_line") or "").strip()
            )
        titles.append(t)
        if _CONSUMER_PRICE_MEMBER_RE.search(t):
            price_hits += 1
        if not has_ctx:
            missing_context += 1

    is_price_set = (
        bool(_CONSUMER_PRICE_SET_TITLE_RE.search(name or "")) and price_hits >= 2
    ) or (price_hits >= max(2, math.ceil(len(members) * 0.5)))
    if is_price_set and missing_context > 0:
        return f"price_set_missing_row_context:{missing_context}/{len(members)}"
    return None


def _split_fold(text: str) -> str:
    folded = _fold_text(text)
    return re.sub(r"\bu\.s\.\b", "us", folded)


def _split_singularize(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _split_norm_tokens(text: str) -> set[str]:
    return {
        _split_singularize(tok)
        for tok in re.findall(r"[a-z0-9]+", _split_fold(text))
        if not tok.isdigit() and len(tok) > 2
    }


def _strip_quoted_substrings(text: str) -> str:
    return _SPLIT_QUOTED_RE.sub(" ", text or "")


def _has_unified_parent_frame(set_title: str, member_titles: Sequence[str]) -> bool:
    """Return True when every member belongs to one explicit unifying frame."""
    if len(member_titles) < 2:
        return True
    folded = [_split_fold(t) for t in member_titles]

    vs_m = re.search(
        r"\b([a-z0-9][a-z0-9\s'&-]{1,24}?)\s+vs\.?\s+([a-z0-9][a-z0-9\s'&-]{1,24})\b",
        _split_fold(set_title),
    )
    if vs_m:
        left_toks = _split_norm_tokens(vs_m.group(1)) - _SPLIT_UNIFIED_ANCHOR_STOP
        right_toks = _split_norm_tokens(vs_m.group(2)) - _SPLIT_UNIFIED_ANCHOR_STOP
        combined = left_toks | right_toks
        if left_toks and right_toks and all(_split_norm_tokens(t) & combined for t in member_titles):
            return True

    if all(f.startswith("top us ") for f in folded):
        return True
    if all(re.search(r"\bwhen will\b.*\brelease\b", f) for f in folded):
        return True

    title_toks = _split_norm_tokens(set_title)
    if "album" in title_toks and all(
        "album" in f or ("release" in f and "song" not in f) for f in folded
    ):
        return True
    for key, variants in _SPLIT_SUBJECT_ALIASES.items():
        # "elon" in title allows Elon-company sets (e.g. Elon + Tesla); never bypass Taylor sets.
        if key == "taylor":
            continue
        if key == "elon" and "elon" not in title_toks:
            continue
        if all(any(re.search(rf"\b{re.escape(v)}s?\b", f) for v in variants) for f in folded):
            return True

    shows = [_extract_show_season(_strip_quoted_substrings(t)) for t in member_titles]
    if shows and shows[0] and all(s == shows[0] for s in shows):
        return True

    if all("big game" in f for f in folded):
        return True
    return False


def _extract_split_named_persons(text: str) -> set[str]:
    persons: set[str] = set()
    for clause in re.split(r"[:\u00b7?!.;]+", _strip_quoted_substrings(text)):
        for match in re.finditer(r"\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){1,3})\b", clause):
            words = match.group(1).split()
            while words and _split_fold(words[0]) in _SPLIT_CLAUSE_STARTERS:
                words.pop(0)
            if len(words) < 2:
                continue
            cand = _split_fold(" ".join(words[:2]))
            if cand not in _SPLIT_PERSON_NON_NAMES:
                persons.add(cand)
    return persons


def _compound_title_other_clause_covers_outliers(
    set_title: str,
    matched_word: str,
    outlier_folded: Sequence[str],
    outlier_tok_sets: Sequence[set[str]],
) -> bool:
    """Return True when an `A & B` title's other clause coherently covers >=2 outliers."""
    if len(outlier_folded) < 2:
        return False
    clauses = [c.strip() for c in re.split(r"\s*&\s*", _split_fold(set_title)) if c.strip()]
    if len(clauses) != 2:
        return False
    clause_tokens = [
        {
            _split_singularize(w)
            for w in re.findall(r"[a-z0-9]+", c)
            if (len(w) > 2 or w == "ai") and not w.isdigit() and w not in _SPLIT_TITLE_SUBJECT_STOP
        }
        for c in clauses
    ]
    in_first = matched_word in clause_tokens[0]
    in_second = matched_word in clause_tokens[1]
    if in_first == in_second:
        return False
    other_tokens = clause_tokens[1] if in_first else clause_tokens[0]
    if not other_tokens:
        return False
    return all(
        any(
            tok in ts
            or any(
                re.search(rf"\b{re.escape(v)}s?\b", sf)
                for v in _SPLIT_SUBJECT_ALIASES.get(tok, (tok,))
            )
            for tok in other_tokens
        )
        for sf, ts in zip(outlier_folded, outlier_tok_sets)
    )


def detect_scout_split_set(
    set_title: str,
    members: Sequence[ScoutMarketRow],
) -> Optional[ScoutSplitSetFinding]:
    """Detect when a strict subset (2 <= k < N) shares a narrower subject (#13544)."""
    n = len(members)
    if n < 3:
        return None
    titles = [m.title or "" for m in members]
    if _has_unified_parent_frame(set_title, titles):
        return None

    stripped = [_strip_quoted_substrings(t) for t in titles]
    stripped_folded = [_split_fold(t) for t in stripped]
    tok_sets = [_split_norm_tokens(t) for t in stripped]

    # Detector A: Title concrete subject token fits strict subset (2 <= k < N)
    title_words = [
        _split_singularize(w)
        for w in re.findall(r"[a-z0-9]+", _split_fold(set_title))
        if len(w) > 2 and not w.isdigit()
    ]
    for tw in title_words:
        if tw in _SPLIT_TITLE_SUBJECT_STOP:
            continue
        variants = _SPLIT_SUBJECT_ALIASES.get(tw, (tw,))
        matched = tuple(
            i
            for i, (sf, ts) in enumerate(zip(stripped_folded, tok_sets))
            if tw in ts or any(re.search(rf"\b{re.escape(v)}s?\b", sf) for v in variants)
        )
        if 2 <= len(matched) < n:
            outliers = tuple(i for i in range(n) if i not in matched)
            if _compound_title_other_clause_covers_outliers(
                set_title,
                tw,
                [stripped_folded[i] for i in outliers],
                [tok_sets[i] for i in outliers],
            ):
                continue
            return ScoutSplitSetFinding(
                reason="title_subject_split",
                shared_feature=tw,
                coherent_indices=matched,
                outlier_indices=outliers,
                trimmable=True,
            )

    # Detector B1: Structured colon/middot series prefix shared by >= half (2 <= k < N)
    prefix_map: dict[str, list[int]] = defaultdict(list)
    for i, raw in enumerate(stripped):
        m = re.match(r"^\s*([A-Z][A-Za-z0-9&'.\-\s]{3,40}?)\s*(?::|\u00b7)\s+\S", raw)
        if m:
            pfx = re.sub(r"\s+", " ", _split_fold(m.group(1))).strip()
            if len(pfx) >= 4 and pfx not in {"next", "top", "who", "what"}:
                prefix_map[pfx].append(i)
    for pfx, idxs in sorted(prefix_map.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if 2 <= len(idxs) < n and len(idxs) * 2 >= n:
            matched = tuple(idxs)
            outliers = tuple(i for i in range(n) if i not in idxs)
            return ScoutSplitSetFinding(
                reason="series_prefix_split",
                shared_feature=pfx,
                coherent_indices=matched,
                outlier_indices=outliers,
                trimmable=True,
            )

    # Detector B2: TV show with "Season N" shared by 2 <= k < N
    show_names: set[str] = set()
    for raw in stripped:
        m = re.search(
            r"\b([A-Z][A-Za-z0-9'&]+(?:\s+(?:the|with|of|and|[A-Z][A-Za-z0-9'&]+)){0,4})\s+Season\s+\d+\b",
            raw,
        )
        if m:
            show = re.sub(r"^(?:who will (?:win|host)|will)\s+", "", _split_fold(m.group(1))).strip()
            if len(show) >= 4:
                show_names.add(show)
    for show in sorted(show_names):
        matched = tuple(
            i for i, sf in enumerate(stripped_folded) if re.search(rf"\b{re.escape(show)}\b", sf)
        )
        if 2 <= len(matched) < n:
            outliers = tuple(i for i in range(n) if i not in matched)
            return ScoutSplitSetFinding(
                reason="show_season_split",
                shared_feature=show,
                coherent_indices=matched,
                outlier_indices=outliers,
                trimmable=True,
            )

    # Detector B3: Named person outside quotes shared by 2 <= k < N
    person_map: dict[str, list[int]] = defaultdict(list)
    for i, raw in enumerate(titles):
        for person in _extract_split_named_persons(raw):
            person_map[person].append(i)
    for person, idxs in sorted(person_map.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if 2 <= len(idxs) < n and len(idxs) * 2 >= n:
            matched = tuple(idxs)
            outliers = tuple(i for i in range(n) if i not in idxs)
            return ScoutSplitSetFinding(
                reason="named_person_split",
                shared_feature=person,
                coherent_indices=matched,
                outlier_indices=outliers,
                trimmable=True,
            )

    # Detector B4: Platform / chart brand shared by 2 <= k < N
    set_title_tokens = _split_norm_tokens(set_title)
    for brand in _SPLIT_PLATFORM_BRANDS:
        matched = tuple(
            i for i, sf in enumerate(stripped_folded) if re.search(rf"\b{re.escape(brand)}\b", sf)
        )
        if 2 <= len(matched) < n:
            outliers = tuple(i for i in range(n) if i not in matched)
            if len(outliers) >= 2 and all(
                re.search(r"\bof\s+the\s+year\b", stripped_folded[i]) for i in outliers
            ):
                continue
            if brand == "billboard" and "chart" in set_title_tokens and len(outliers) >= 2:
                continue
            return ScoutSplitSetFinding(
                reason="platform_brand_split",
                shared_feature=brand,
                coherent_indices=matched,
                outlier_indices=outliers,
                trimmable=True,
            )

    # Detector C: Trailing structured colon template suffix shared by 2 <= k < N
    suffix_map: dict[str, list[int]] = defaultdict(list)
    for i, raw in enumerate(stripped):
        m = re.search(r":\s*([A-Za-z][A-Za-z\s]{1,28})\s*$", raw)
        if m:
            words = [_split_singularize(w) for w in re.findall(r"[a-z]+", _split_fold(m.group(1)))]
            key = " ".join(words)
            if key and key not in {"2026", "2027", "year"}:
                suffix_map[key].append(i)
    for sfx, idxs in sorted(suffix_map.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if 2 <= len(idxs) < n:
            outliers = tuple(i for i in range(n) if i not in idxs)
            role_terms = _TEMPLATE_SUFFIX_ROLE_FAMILIES.get(sfx)
            if role_terms and all(
                any(re.search(rf"\b{re.escape(term)}s?\b", stripped_folded[i]) for term in role_terms)
                for i in outliers
            ):
                continue
            matched = tuple(idxs)
            return ScoutSplitSetFinding(
                reason="template_suffix_split",
                shared_feature=sfx,
                coherent_indices=matched,
                outlier_indices=outliers,
                trimmable=True,
            )

    # Detector D1: Skipped ordinal rank (e.g. biggest/1st and 3rd without 2nd)
    ranks_found: dict[int, int] = {}
    for i, sf in enumerate(stripped_folded):
        if re.search(r"\b(?:1st|first)\s+(?:biggest|highest|place|largest)\b|\b(?:has|be)\s+(?:the\s+)?biggest\b", sf):
            ranks_found[1] = i
        elif re.search(r"\b(?:2nd|second)\s+(?:biggest|highest|place|largest)\b", sf):
            ranks_found[2] = i
        elif re.search(r"\b(?:3rd|third)\s+(?:biggest|highest|place|largest)\b", sf):
            ranks_found[3] = i
    if 1 in ranks_found and 3 in ranks_found and 2 not in ranks_found:
        matched = tuple(sorted(ranks_found.values()))
        outliers = tuple(i for i in range(n) if i not in matched)
        return ScoutSplitSetFinding(
            reason="skipped_ordinal_rank",
            shared_feature="1_and_3_missing_2",
            coherent_indices=matched,
            outlier_indices=outliers,
            trimmable=False,
        )

    # Detector D2: Question stem shared by 2 <= k < N
    stem_map: dict[str, list[int]] = defaultdict(list)
    for i, sf in enumerate(stripped_folded):
        m = re.match(r"^(which\s+[a-z]+\s+has)\b", sf)
        if m:
            stem_map[m.group(1)].append(i)
    for stem, idxs in sorted(stem_map.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if 2 <= len(idxs) < n:
            outliers = tuple(i for i in range(n) if i not in idxs)
            stem_parts = stem.split()
            stem_noun = _split_singularize(stem_parts[1]) if len(stem_parts) >= 2 else ""
            stem_terms = _QUESTION_STEM_EQUIVALENT_TERMS.get(
                stem_noun, (stem_noun,) if stem_noun else ()
            )
            if stem_terms and all(
                any(re.search(rf"\b{re.escape(term)}s?\b", stripped_folded[i]) for term in stem_terms)
                for i in outliers
            ):
                continue
            matched = tuple(idxs)
            return ScoutSplitSetFinding(
                reason="question_stem_split",
                shared_feature=stem,
                coherent_indices=matched,
                outlier_indices=outliers,
                trimmable=True,
            )

    coherence_finding = _detect_member_coherence_split(set_title, stripped_folded)
    if coherence_finding is not None:
        return coherence_finding

    return None


_SPLIT_MUTUAL_CELESTIAL_BODIES: dict[str, tuple[str, ...]] = {
    "moon": ("moon", "lunar"),
    "mars": ("mars", "martian"),
    "venus": ("venus",),
    "jupiter": ("jupiter",),
    "saturn": ("saturn",),
    "mercury": ("mercury",),
}
_SPLIT_SUBTOPIC_PHRASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("gas_price", ("gas price", "gas prices")),
    ("cover_model", ("cover model", "cover models")),
    ("critics_choice", ("critics choice",)),
    ("the_voice", ("the voice",)),
    ("golden_globe", ("golden globe", "golden globes")),
    ("dancing_with_the_stars", ("dancing with the stars",)),
    ("saturday_night_live", ("saturday night live", "snl")),
    ("taylor_swift", ("taylor swift",)),
)


def _detect_member_coherence_split(
    set_title: str,
    stripped_folded: Sequence[str],
) -> Optional[ScoutSplitSetFinding]:
    """Catch partial-entity / incompatible-destination splits even without title hints (#14083).

    Runs after the title/prefix/season/person detectors inside
    :func:`detect_scout_split_set`:

    - If ``2 <= k < N`` members target one celestial destination (e.g. Moon)
      while ``>= 1`` member targets another (e.g. Mars) and the set title does
      not contrast them, flag the minority destination as an outlier even when
      the set title omits the destination.
    - If ``2 <= k < N`` members share a concrete show/franchise/commodity
      sub-topic phrase regardless of colon syntax or title wording, flag it.
    """
    n = len(stripped_folded)
    if n < 3:
        return None
    title_folded = _split_fold(set_title)

    # E1: Mutually exclusive celestial destination subsets (title-independent)
    body_hits: dict[str, list[int]] = {}
    for body, aliases in _SPLIT_MUTUAL_CELESTIAL_BODIES.items():
        idxs = [
            i
            for i, sf in enumerate(stripped_folded)
            if any(re.search(rf"\b{re.escape(alias)}\b", sf) for alias in aliases)
        ]
        if idxs:
            body_hits[body] = idxs
    if len(body_hits) >= 2:
        for body, idxs in sorted(body_hits.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            if 2 <= len(idxs) < n:
                other_bodies = [b for b in body_hits if b != body]
                # Only treat as unified if the title explicitly names the contrasting body.
                title_mentions_other = any(
                    re.search(rf"\b{re.escape(a)}\b", title_folded)
                    for ob in other_bodies
                    for a in _SPLIT_MUTUAL_CELESTIAL_BODIES[ob]
                )
                if title_mentions_other:
                    continue
                matched = tuple(idxs)
                outliers = tuple(i for i in range(n) if i not in idxs)
                return ScoutSplitSetFinding(
                    reason="celestial_destination_split",
                    shared_feature=body,
                    coherent_indices=matched,
                    outlier_indices=outliers,
                    trimmable=True,
                )

    # E2: Title/punctuation-independent repeated sub-topic phrase in a strict subset
    for feature, phrases in _SPLIT_SUBTOPIC_PHRASES:
        matched = tuple(
            i
            for i, sf in enumerate(stripped_folded)
            if any(re.search(rf"\b{re.escape(phrase)}\b", sf) for phrase in phrases)
        )
        if 2 <= len(matched) < n:
            if feature == "taylor_swift" and len(matched) * 2 < n:
                continue
            outliers = tuple(i for i in range(n) if i not in matched)
            return ScoutSplitSetFinding(
                reason="member_coherence_split",
                shared_feature=feature,
                coherent_indices=matched,
                outlier_indices=outliers,
                trimmable=True,
            )

    return None

def trim_scout_split_set(
    set_title: str,
    members: Sequence[ScoutMarketRow],
) -> tuple[list[ScoutMarketRow], list[tuple[ScoutMarketRow, str]], Optional[ScoutSplitSetFinding]]:
    """Trim a split set down to its coherent narrower core when trimmable (#13544)."""
    finding = detect_scout_split_set(set_title, members)
    if finding is None:
        return list(members), [], None
    reason_str = f"split_set:{finding.reason}:{finding.shared_feature}"
    if not finding.trimmable:
        return [], [(m, reason_str) for m in members], finding
    trim_reason = f"split_set_trimmed:{finding.reason}:{finding.shared_feature}"
    kept = [members[i] for i in finding.coherent_indices]
    trimmed = [(members[i], trim_reason) for i in finding.outlier_indices]
    return kept, trimmed, finding


def _token_list(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(str(tok).strip().lower() for tok in raw if str(tok or "").strip())


def _matches_atom_query_title(title: str, query: Mapping[str, Any]) -> bool:
    folded = _fold_text(title)
    all_toks = _token_list(query.get("title_all_tokens"))
    any_toks = _token_list(query.get("any_tokens"))
    excl_toks = _token_list(query.get("exclude_tokens"))
    if all_toks and not all(tok in folded for tok in all_toks):
        return False
    if any_toks and not any(tok in folded for tok in any_toks):
        return False
    if excl_toks and any(tok in folded for tok in excl_toks):
        return False
    return bool(all_toks or any_toks)


def _load_curated_entry_titles() -> dict[int, str]:
    """Read known short titles from curated grouping files so sub_tag members always carry titles."""
    titles: dict[int, str] = {}
    groupings_dir = SCOUT_DATA_DIR.parent / "groupings"
    for path in sorted(groupings_dir.glob("batch*_curated_sets.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        sets_map = payload.get("sets") if isinstance(payload, Mapping) else None
        if not isinstance(sets_map, Mapping):
            continue
        for entry_wrap in sets_map.values():
            entries = entry_wrap.get("entries") if isinstance(entry_wrap, Mapping) else None
            if not isinstance(entries, Sequence):
                continue
            for item in entries:
                if not isinstance(item, Mapping):
                    continue
                try:
                    mid = int(item.get("id"))
                except (TypeError, ValueError):
                    continue
                label = str(item.get("short_label") or "").strip()
                if mid > 0 and label and mid not in titles:
                    titles[mid] = label
    return titles


def load_graded_scout_sets(path: Path = SCOUT_GRADED_SETS_PATH) -> list[ScoutKnownSet]:
    """Load committed graded sets newest-first so carried grades never re-stage (#13102)."""
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows = raw.get("graded_sets") if isinstance(raw, Mapping) else raw
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        return []
    out: list[ScoutKnownSet] = []
    for item in rows:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or "").strip()
        slug = _slugify(str(item.get("slug") or name))
        grade = str(item.get("grade") or "").strip()
        if not name or not slug or grade not in {"Keep", "Fix", "Drop"}:
            continue
        mids: list[int] = []
        for raw_mid in item.get("member_ids") or ():
            try:
                mid = int(raw_mid)
            except (TypeError, ValueError):
                continue
            if mid > 0 and mid not in mids:
                mids.append(mid)
        titles = tuple(
            str(t).strip()
            for t in (item.get("member_titles") or ())
            if str(t or "").strip()
        )
        out.append(
            ScoutKnownSet(
                source="graded",
                slug=slug,
                name=name,
                member_ids=tuple(mids),
                member_titles=titles,
                grade=grade,
                note=str(item.get("note") or "").strip(),
                deck_id=str(item.get("deck_id") or "").strip() or None,
                graded_at=str(item.get("graded_at") or "").strip() or None,
            )
        )
    out.sort(key=lambda ks: ks.graded_at or "", reverse=True)
    return out


def _collect_cached_public_members(
    slug: str,
    redis_client: Any,
) -> tuple[list[int], list[str]]:
    if redis_client is None:
        return [], []
    try:
        raw = redis_client.get(f"roundup:feed_card:v1:{slug}")
    except Exception:
        return [], []
    if not raw:
        return [], []
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(raw)
    except Exception:
        return [], []
    mids: list[int] = []
    titles: list[str] = []
    for row in parsed.get("members") or () if isinstance(parsed, Mapping) else ():
        if not isinstance(row, Mapping):
            continue
        try:
            mid = int(row.get("id") or row.get("market_id"))
        except (TypeError, ValueError):
            mid = 0
        title = str(row.get("name") or row.get("title") or "").strip()
        if mid > 0:
            mids.append(mid)
        if title:
            titles.append(title)
    return mids, titles


def load_public_scout_sets(
    *,
    catalog_by_id: Optional[Mapping[int, ScoutMarketRow]] = None,
    redis_client: Any = None,
) -> list[ScoutKnownSet]:
    """Read live ``stage == 'public'`` container & machinery sets and their members (#13102)."""
    from app.utils.container_machinery import (
        discover_machinery_candidate_paths,
        load_machinery_definition,
    )
    from app.utils.roundup_containers import load_roundup_definitions_from_dir

    fun_reg = load_fun_markets_registry().markets
    curated_titles = _load_curated_entry_titles()
    pool_rows: list[tuple[int, str]] = []
    seen_pool_ids: set[int] = set()
    if catalog_by_id:
        for mid, row in catalog_by_id.items():
            seen_pool_ids.add(int(mid))
            pool_rows.append((int(mid), str(row.title or "")))
    for mid, entry in fun_reg.items():
        if int(mid) not in seen_pool_ids:
            seen_pool_ids.add(int(mid))
            pool_rows.append((int(mid), str(entry.title or "")))

    defs: list[Mapping[str, Any]] = []
    seen_slugs: set[str] = set()
    for path in discover_machinery_candidate_paths():
        try:
            defn = load_machinery_definition(path)
        except Exception:
            continue
        slug = _slugify(str(defn.get("slug") or ""))
        if not slug or slug in seen_slugs or defn.get("stage", "public") != "public":
            continue
        seen_slugs.add(slug)
        defs.append(defn)
    for defn in load_roundup_definitions_from_dir(CONTAINERS_DATA_DIR):
        slug = _slugify(str(defn.get("slug") or ""))
        if not slug or slug in seen_slugs or defn.get("stage", "public") != "public":
            continue
        seen_slugs.add(slug)
        defs.append(defn)

    out: list[ScoutKnownSet] = []
    for defn in defs:
        slug = _slugify(str(defn.get("slug") or ""))
        name = str(defn.get("name") or defn.get("section_title") or slug).strip()
        rule = defn.get("rule") if isinstance(defn.get("rule"), Mapping) else {}
        mids_list, titles_list = _collect_cached_public_members(slug, redis_client)
        seen_mids: set[int] = set(mids_list)
        seen_titles: set[str] = {t for t in titles_list if t}

        def _add_mid(mid_val: Any) -> None:
            try:
                mid_int = int(mid_val)
            except (TypeError, ValueError):
                return
            if mid_int <= 0 or mid_int in seen_mids:
                return
            seen_mids.add(mid_int)
            mids_list.append(mid_int)
            title = ""
            if catalog_by_id and mid_int in catalog_by_id:
                title = str(catalog_by_id[mid_int].title or "").strip()
            elif mid_int in fun_reg:
                title = str(fun_reg[mid_int].title or "").strip()
            elif mid_int in curated_titles:
                title = curated_titles[mid_int]
            if title and title not in seen_titles:
                seen_titles.add(title)
                titles_list.append(title)

        for key in ("candidates", "market_ids"):
            for raw_id in rule.get(key) or ():
                _add_mid(raw_id)

        title_ilike = str(rule.get("title_ilike") or "").strip()
        if title_ilike:
            for pool_mid, pool_title in pool_rows:
                if _matches_title_ilike(pool_title, title_ilike):
                    _add_mid(pool_mid)

        sections = rule.get("sections") or defn.get("sections") or ()
        if isinstance(sections, Sequence) and not isinstance(sections, (str, bytes)):
            for sec in sections:
                if not isinstance(sec, Mapping):
                    continue
                for key in ("candidates", "market_ids"):
                    for raw_id in sec.get(key) or ():
                        _add_mid(raw_id)
                aq = sec.get("atom_query")
                if not isinstance(aq, Mapping):
                    continue
                sub_tag = str(aq.get("fun_sub_tag") or "").strip()
                excl_toks = _token_list(aq.get("exclude_tokens"))
                if sub_tag:
                    for tag_mid in fun_market_ids_for_sub_tag(sub_tag):
                        candidate_title = ""
                        if catalog_by_id and tag_mid in catalog_by_id:
                            candidate_title = catalog_by_id[tag_mid].title
                        elif tag_mid in fun_reg:
                            candidate_title = fun_reg[tag_mid].title
                        if (
                            candidate_title
                            and excl_toks
                            and any(tok in _fold_text(candidate_title) for tok in excl_toks)
                        ):
                            continue
                        _add_mid(tag_mid)
                elif aq.get("title_all_tokens") or aq.get("any_tokens"):
                    for pool_mid, pool_title in pool_rows:
                        if _matches_atom_query_title(pool_title, aq):
                            _add_mid(pool_mid)

        out.append(
            ScoutKnownSet(
                source="public",
                slug=slug,
                name=name,
                member_ids=tuple(mids_list),
                member_titles=tuple(titles_list),
            )
        )
    return out


async def load_db_graded_scout_sets(
    db: Any,
    *,
    redis_client: Any = None,
    committed_path: Path = SCOUT_GRADED_SETS_PATH,
    decks_dir: Path = SCOUT_DATA_DIR,
) -> list[ScoutKnownSet]:
    """Read live DB morning/deck ``RankingJudgment`` grades merged ahead of committed decks."""
    from sqlalchemy import desc, select

    from app.models.models import RankingJudgment

    committed = load_graded_scout_sets(committed_path)
    deck_cards_by_id: dict[tuple[str, str], dict[str, Any]] = {}
    for deck_file in (
        decks_dir / "fun_scout_blind_40_deck_v2_2026_11_23.json",
        decks_dir / "fun_scout_blind_40_deck_2026_11_23.json",
    ):
        if not deck_file.exists():
            continue
        try:
            payload = json.loads(deck_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        did = str(payload.get("deck_id") or "").strip()
        for card in payload.get("cards") or ():
            if isinstance(card, Mapping) and card.get("card_id"):
                deck_cards_by_id[(did, str(card["card_id"]))] = dict(card)

    deck_keys_cache: dict[str, dict[str, Any]] = {}
    run_sets_cache: dict[str, dict[str, dict[str, Any]]] = {}

    def _redis_json(key: str) -> Optional[dict[str, Any]]:
        if redis_client is None:
            return None
        try:
            raw = redis_client.get(key)
        except Exception:
            return None
        if not raw:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            return None
        return parsed if isinstance(parsed, dict) else None

    stmt = (
        select(RankingJudgment)
        .where(
            RankingJudgment.surface.in_(
                ("grade_scout_morning_deck", "grade_sets_v2_deck", "grade_sets_deck")
            )
        )
        .order_by(desc(RankingJudgment.created_at), desc(RankingJudgment.id))
        .limit(500)
    )
    rows = (await db.execute(stmt)).scalars().all()
    dynamic: list[ScoutKnownSet] = []
    seen_keys: set[tuple[str, str]] = set()
    for row in rows:
        meta = row.label_metadata if isinstance(row.label_metadata, Mapping) else {}
        grade = str(meta.get("grade") or row.label or "").strip()
        if grade not in {"Keep", "Fix", "Drop"}:
            continue
        item_id = str(meta.get("item_id") or row.market_name or "").strip()
        deck_date = str(meta.get("deck_date") or "").strip()
        surface = str(getattr(row, "surface", "") or "").strip()
        note = str(meta.get("note") or row.notes or "").strip()
        created_at = getattr(row, "created_at", None)
        graded_at = (
            str(meta.get("timestamp") or "").strip()
            or (created_at.astimezone(timezone.utc).isoformat() if created_at else "")
        )

        name = ""
        slug = ""
        member_ids: list[int] = []
        member_titles: list[str] = []
        deck_id: Optional[str] = None

        if surface == "grade_scout_morning_deck" and deck_date and item_id:
            if deck_date not in deck_keys_cache:
                dk = _redis_json(f"bainluck:fun_scout:deck_key:{deck_date}") or {}
                deck_keys_cache[deck_date] = (
                    dict(dk.get("entries") or {})
                    if isinstance(dk.get("entries"), Mapping)
                    else {}
                )
            if deck_date not in run_sets_cache:
                run_obj = (
                    _redis_json(f"bainluck:fun_scout:run:{deck_date}")
                    or _redis_json("bainluck:fun_scout:latest")
                    or {}
                )
                by_slug: dict[str, dict[str, Any]] = {}
                for s in run_obj.get("staged_sets") or ():
                    if isinstance(s, Mapping) and s.get("slug"):
                        by_slug[str(s["slug"]).strip().lower()] = dict(s)
                run_sets_cache[deck_date] = by_slug

            key_entry = deck_keys_cache[deck_date].get(item_id)
            if isinstance(key_entry, Mapping):
                slug = _slugify(str(key_entry.get("slug") or key_entry.get("name") or ""))
                name = str(key_entry.get("name") or "").strip()
                deck_id = f"scout-morning-{deck_date}"
                staged = run_sets_cache[deck_date].get(slug)
                if staged:
                    for m in staged.get("members") or ():
                        if not isinstance(m, Mapping):
                            continue
                        try:
                            mid = int(m.get("market_id"))
                        except (TypeError, ValueError):
                            mid = 0
                        if mid > 0:
                            member_ids.append(mid)
                        mt = str(m.get("title") or "").strip()
                        if mt:
                            member_titles.append(mt)
                if not member_ids:
                    for raw_mid in key_entry.get("member_ids") or ():
                        try:
                            mid = int(raw_mid)
                        except (TypeError, ValueError):
                            mid = 0
                        if mid > 0 and mid not in member_ids:
                            member_ids.append(mid)
        elif item_id:
            target_deck = (
                "discover-blind-40-v2-2026-11-23"
                if surface == "grade_sets_v2_deck"
                else "discover-blind-40-2026-11-23"
            )
            card = deck_cards_by_id.get((target_deck, item_id))
            if card:
                deck_id = target_deck
                name = str(card.get("title") or "").strip()
                slug = _slugify(name)
                for m in card.get("members") or ():
                    if not isinstance(m, Mapping):
                        continue
                    try:
                        mid = int(m.get("market_id"))
                    except (TypeError, ValueError):
                        mid = 0
                    if mid > 0:
                        member_ids.append(mid)
                    mt = str(m.get("title") or "").strip()
                    if mt:
                        member_titles.append(mt)

        if not name or not slug:
            continue
        dedup_k = (deck_id or "", item_id or slug)
        if dedup_k in seen_keys:
            continue
        seen_keys.add(dedup_k)
        dynamic.append(
            ScoutKnownSet(
                source="graded",
                slug=slug,
                name=name,
                member_ids=tuple(member_ids),
                member_titles=tuple(member_titles),
                grade=grade,
                note=note,
                deck_id=deck_id,
                graded_at=graded_at or None,
            )
        )

    merged = dynamic + committed
    merged.sort(key=lambda ks: ks.graded_at or "", reverse=True)
    return merged


def load_known_sets_for_scout(
    *,
    catalog_by_id: Optional[Mapping[int, ScoutMarketRow]] = None,
    graded_sets: Optional[Sequence[ScoutKnownSet]] = None,
    public_sets: Optional[Sequence[ScoutKnownSet]] = None,
    redis_client: Any = None,
) -> list[ScoutKnownSet]:
    """Combine graded sets and public sets into a single lookup list."""
    graded = (
        list(graded_sets) if graded_sets is not None else load_graded_scout_sets()
    )
    public = (
        list(public_sets)
        if public_sets is not None
        else load_public_scout_sets(catalog_by_id=catalog_by_id, redis_client=redis_client)
    )
    return graded + public


def _canonical_public_slug(slug: str) -> str:
    cleaned = _slugify(slug)
    return cleaned.removeprefix("machinery-")


def find_scout_known_set_overlap(
    name: str,
    slug: str,
    members: Sequence[ScoutMarketRow],
    known_sets: Sequence[ScoutKnownSet],
) -> Optional[ScoutKnownSetOverlap]:
    """Return the highest-priority graded/public overlap (exact name/slug or >= 50% members)."""
    if not known_sets:
        return None
    cand_name_key = _normalized_title_key(name)
    cand_slug = _canonical_public_slug(slug or name)
    cand_count = len(members)
    best: Optional[ScoutKnownSetOverlap] = None
    best_rank: Optional[tuple[int, str, int, int, int]] = None

    for ks in known_sets:
        ks_name_key = _normalized_title_key(ks.name)
        ks_slug = _canonical_public_slug(ks.slug or ks.name)
        matched_by_name = bool(cand_name_key and cand_name_key == ks_name_key)
        matched_by_slug = bool(cand_slug and cand_slug == ks_slug)
        ks_ids = frozenset(ks.member_ids)
        ks_titles = frozenset(
            k for t in ks.member_titles if (k := _normalized_title_key(t))
        )
        shared_ids: list[int] = []
        for m in members:
            if int(m.market_id) in ks_ids or (
                ks_titles and _normalized_title_key(m.title) in ks_titles
            ):
                shared_ids.append(int(m.market_id))
        shared_count = len(shared_ids)
        half_or_more = cand_count > 0 and shared_count * 2 >= cand_count
        if not (matched_by_name or matched_by_slug or half_or_more):
            continue
        graded_day = (ks.graded_at or "")[:10]
        rank = (
            1 if ks.source == "graded" else 0,
            graded_day,
            shared_count,
            1 if matched_by_slug else 0,
            1 if matched_by_name else 0,
            ks.graded_at or "",
        )
        if best_rank is None or rank > best_rank:
            best_rank = rank
            best = ScoutKnownSetOverlap(
                known_set=ks,
                matched_by_name=matched_by_name,
                matched_by_slug=matched_by_slug,
                shared_member_ids=tuple(shared_ids),
                shared_count=shared_count,
                candidate_count=cand_count,
            )
    return best


def _matches_title_ilike(title: str, pattern: Optional[str]) -> bool:
    raw_pat = (pattern or "").strip()
    if not raw_pat:
        return False
    regex_parts = [re.escape(part) for part in raw_pat.split("%")]
    regex_str = "^" + ".*".join(regex_parts) + "$"
    if "%" not in raw_pat:
        regex_str = re.escape(raw_pat)
    return bool(re.search(regex_str, title or "", re.IGNORECASE))


_STRUCTURED_PREFIX_RE = re.compile(
    r"^\s*([A-Z][A-Za-z0-9&'.\-\s]{3,40}?)\s*(?::|\u00b7)\s+\S"
)
_STRUCTURED_SUFFIX_RE = re.compile(r":\s*([A-Za-z][A-Za-z\s]{1,28})\s*$")
_SHOW_SEASON_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9'&]+(?:\s+(?:the|with|of|and|[A-Z][A-Za-z0-9'&]+)){0,4}\s+Season\s+\d+)\b"
)
_GENERIC_PREFIXES = frozenset({"next", "top", "who", "what"})
_TEMPLATE_PHRASE_BOILERPLATE_RE = re.compile(
    r"\b(?:released?\s+by|announced?\s+(?:by|before|this)|this\s+year|before\s+202\d|in\s+202\d)\b"
)


def _extract_structured_prefix(stripped_title: str) -> tuple[str, str]:
    match = _STRUCTURED_PREFIX_RE.match(stripped_title or "")
    if not match:
        return "", ""
    raw_pfx = re.sub(r"\s+", " ", match.group(1)).strip()
    folded_pfx = re.sub(r"\s+", " ", _split_fold(raw_pfx)).strip()
    if len(folded_pfx) < 4 or folded_pfx in _GENERIC_PREFIXES:
        return "", ""
    return folded_pfx, raw_pfx


def _extract_structured_suffix(stripped_title: str) -> str:
    match = _STRUCTURED_SUFFIX_RE.search(stripped_title or "")
    if not match:
        return ""
    words = [_split_singularize(w) for w in re.findall(r"[a-z]+", _split_fold(match.group(1)))]
    key = " ".join(words)
    if key in {"", "2026", "2027", "year"}:
        return ""
    return key


def _extract_show_season(stripped_title: str) -> str:
    match = _SHOW_SEASON_RE.search(stripped_title or "")
    if not match:
        return ""
    cleaned = re.sub(r"^(?:who will (?:win|host)|will)\s+", "", _split_fold(match.group(1))).strip()
    return re.sub(r"\s+", " ", cleaned)


def _extract_shared_template_phrase(stripped_titles: Sequence[str]) -> Optional[str]:
    """Find the longest non-person 3+-word contiguous template phrase shared by all members."""
    if len(stripped_titles) < 2:
        return None
    norm_lists: list[list[str]] = []
    for raw in stripped_titles:
        words = re.findall(r"[a-z0-9]+", _split_fold(raw))
        if len(words) < 3:
            return None
        norm_lists.append(words)

    first = norm_lists[0]
    rest_joined = [" ".join(w) for w in norm_lists[1:]]
    best: Optional[str] = None
    best_score = (0, 0)
    for start in range(len(first)):
        for end in range(len(first), start + 2, -1):
            span = first[start:end]
            phrase = " ".join(span)
            if len(phrase) < 12 or _TEMPLATE_PHRASE_BOILERPLATE_RE.search(phrase):
                continue
            content = [w for w in span if w not in _SPLIT_UNIFIED_ANCHOR_STOP and not w.isdigit()]
            if len(content) < 2:
                continue
            pattern = re.compile(rf"(?:^|\s){re.escape(phrase)}(?:$|\s)")
            if not all(pattern.search(joined) for joined in rest_joined):
                continue
            title_case = " ".join(w.capitalize() for w in span)
            if _extract_split_named_persons(title_case):
                continue
            score = (len(content), len(span))
            if score > best_score:
                best_score = score
                best = phrase
    return best


def _is_templated_title_ilike(pattern: str) -> bool:
    cleaned = re.sub(r"%+", " ", (pattern or "").strip()).strip()
    if not cleaned:
        return False
    if ":" in cleaned or re.search(r"\bseason\s+\d+\b", cleaned, re.IGNORECASE):
        return not bool(_extract_split_named_persons(cleaned))
    words = [
        w
        for w in re.findall(r"[a-z0-9]+", _split_fold(cleaned))
        if w not in _SPLIT_UNIFIED_ANCHOR_STOP and not w.isdigit()
    ]
    return len(words) >= 3 and not bool(_extract_split_named_persons(cleaned))


def _compound_title_has_dropped_facet(
    set_title: str, kept_rows: Sequence[ScoutMarketRow]
) -> Optional[str]:
    """Return missing side label if a trimmed compound 'A & B' title lost a side."""
    parts = re.split(r"\s+(?:&|and|vs\.?)\s+", set_title.strip(), flags=re.IGNORECASE)
    if len(parts) < 2:
        return None
    kept_tokens: set[str] = set()
    for row in kept_rows:
        kept_tokens |= _split_norm_tokens(row.title or "")
    for part in parts:
        part_tokens = _split_norm_tokens(part) - _SPLIT_TITLE_SUBJECT_STOP
        if part_tokens and not (part_tokens & kept_tokens):
            return part.strip()
    return None


def _fill_missing_scout_members_with_details(
    name: str,
    category: str,
    look: str,
    members: Sequence[ScoutMarketRow],
    catalog_by_id: Mapping[int, ScoutMarketRow],
    *,
    title_ilike: Optional[str] = None,
    tagged_by_id: Optional[Mapping[int, ScoutTaggedMarket]] = None,
    target_min_members: int = SCOUT_PREFERRED_MIN_MEMBERS,
    max_members: int = 6,
    min_volume: float = FUN_TAG_DEFAULT_MIN_LIFETIME_VOLUME,
    now: Optional[datetime] = None,
) -> tuple[list[ScoutMarketRow], list[dict[str, Any]]]:
    """Search the catalog using only structural title templates (#13544 / #13703)."""
    del tagged_by_id  # Template-only fill: never expand solely by tagging group.
    out = list(members)
    if len(out) >= target_min_members or len(out) >= max_members:
        return out, []
    if len(out) < 2 and not (title_ilike or "").strip():
        return out, []

    existing_ids = {m.market_id for m in out}
    existing_tkeys = {_normalized_title_key(m.title) for m in out if m.title}
    existing_ckeys = {
        (m.canonical_market_key or "").strip().lower()
        for m in out
        if (m.canonical_market_key or "").strip()
    }

    titles = [m.title or "" for m in out]
    stripped = [_strip_quoted_substrings(t) for t in titles]

    # Derive strict template anchors shared by ALL existing members.
    shared_prefix: Optional[str] = None
    pfx_pairs = [_extract_structured_prefix(raw) for raw in stripped]
    if pfx_pairs and pfx_pairs[0][0] and all(p == pfx_pairs[0][0] for p, _ in pfx_pairs):
        raw_pfx_sample = pfx_pairs[0][1]
        if not _extract_split_named_persons(f"{raw_pfx_sample}: Placeholder"):
            shared_prefix = pfx_pairs[0][0]

    shared_suffix: Optional[str] = None
    suffixes = [_extract_structured_suffix(raw) for raw in stripped]
    if suffixes and suffixes[0] and all(s == suffixes[0] for s in suffixes):
        shared_suffix = suffixes[0]

    shared_show_season: Optional[str] = None
    shows = [_extract_show_season(raw) for raw in stripped]
    if shows and shows[0] and all(s == shows[0] for s in shows):
        shared_show_season = shows[0]

    shared_phrase = _extract_shared_template_phrase(stripped)

    raw_ilike = (title_ilike or "").strip()
    ilike_pat = raw_ilike if raw_ilike and _is_templated_title_ilike(raw_ilike) else None

    if not any([ilike_pat, shared_prefix, shared_suffix, shared_show_season, shared_phrase]):
        return out, []

    anchor_parts: list[str] = []
    if shared_suffix:
        anchor_parts.append(f"template_suffix:{shared_suffix}")
    if shared_prefix:
        anchor_parts.append(f"template_prefix:{shared_prefix}")
    if shared_show_season:
        anchor_parts.append(f"show_season:{shared_show_season}")
    if shared_phrase:
        anchor_parts.append(f"template_phrase:{shared_phrase}")
    if ilike_pat:
        anchor_parts.append(f"title_ilike:{ilike_pat}")
    fill_reason = "+".join(anchor_parts)

    phrase_re = (
        re.compile(rf"(?:^|\s){re.escape(shared_phrase)}(?:$|\s)")
        if shared_phrase
        else None
    )

    non_political_set = (category or "").strip().lower() not in _SCOUT_POLITICAL_CATEGORIES
    scored_candidates: list[tuple[tuple[float, float, int], ScoutMarketRow]] = []
    for cand in catalog_by_id.values():
        if cand.market_id in existing_ids:
            continue
        tkey = _normalized_title_key(cand.title)
        ckey = (cand.canonical_market_key or "").strip().lower()
        if (tkey and tkey in existing_tkeys) or (ckey and ckey in existing_ckeys):
            continue
        ok, _ = check_scout_member(cand, min_volume=min_volume, now=now)
        if not ok:
            continue
        if non_political_set and _is_political_market(cand):
            continue
        if _SCOUT_MECHANICAL_FAMILY_RE.search(cand.title or ""):
            continue
        if look == "map" and not _extract_specific_places(cand.title or ""):
            continue

        cand_stripped = _strip_quoted_substrings(cand.title or "")
        cand_word_str = " ".join(re.findall(r"[a-z0-9]+", _split_fold(cand_stripped)))

        relevance = 0.0
        if ilike_pat:
            if not _matches_title_ilike(cand.title or "", ilike_pat):
                continue
            relevance += 5.0
        if shared_prefix:
            cand_pfx, _ = _extract_structured_prefix(cand_stripped)
            if cand_pfx != shared_prefix:
                continue
            relevance += 4.0
        if shared_suffix:
            cand_sfx = _extract_structured_suffix(cand_stripped)
            if cand_sfx != shared_suffix:
                continue
            relevance += 4.0
        if shared_show_season:
            cand_show = _extract_show_season(cand_stripped)
            if cand_show != shared_show_season:
                continue
            relevance += 4.0
        if phrase_re is not None:
            if not phrase_re.search(cand_word_str):
                continue
            relevance += 3.5

        if relevance <= 0.0:
            continue
        if (cand.category or "").strip().lower() == (category or "").strip().lower():
            relevance += 0.5
        vol = float(cand.volume) if cand.volume is not None else 0.0
        scored_candidates.append(((-relevance, -vol, cand.market_id), cand))

    scored_candidates.sort(key=lambda pair: pair[0])
    added_details: list[dict[str, Any]] = []
    limit = min(target_min_members, max_members)
    for _, cand in scored_candidates:
        if len(out) >= limit:
            break
        tkey = _normalized_title_key(cand.title)
        ckey = (cand.canonical_market_key or "").strip().lower()
        if (tkey and tkey in existing_tkeys) or (ckey and ckey in existing_ckeys):
            continue
        trial = out + [cand]
        if detect_scout_split_set(name, trial) is not None:
            continue
        out = trial
        added_details.append(
            {
                "market_id": cand.market_id,
                "title": cand.title,
                "reason": fill_reason,
            }
        )
        existing_ids.add(cand.market_id)
        if tkey:
            existing_tkeys.add(tkey)
        if ckey:
            existing_ckeys.add(ckey)

    return out, added_details


def fill_missing_scout_members(
    name: str,
    category: str,
    look: str,
    members: Sequence[ScoutMarketRow],
    catalog_by_id: Mapping[int, ScoutMarketRow],
    *,
    title_ilike: Optional[str] = None,
    tagged_by_id: Optional[Mapping[int, ScoutTaggedMarket]] = None,
    target_min_members: int = SCOUT_PREFERRED_MIN_MEMBERS,
    max_members: int = 6,
    min_volume: float = FUN_TAG_DEFAULT_MIN_LIFETIME_VOLUME,
    now: Optional[datetime] = None,
) -> tuple[list[ScoutMarketRow], list[int]]:
    """Search the full live catalog for missing siblings when a set has <4 members (#13544)."""
    out, details = _fill_missing_scout_members_with_details(
        name,
        category,
        look,
        members,
        catalog_by_id,
        title_ilike=title_ilike,
        tagged_by_id=tagged_by_id,
        target_min_members=target_min_members,
        max_members=max_members,
        min_volume=min_volume,
        now=now,
    )
    return out, [int(item["market_id"]) for item in details]


def validate_scout_proposed_set(
    proposal: ScoutProposedSet,
    catalog_by_id: Mapping[int, ScoutMarketRow],
    *,
    retired_slugs: frozenset[str] = frozenset(),
    retired_title_keys: frozenset[str] = frozenset(),
    existing_slugs: frozenset[str] = frozenset(),
    known_sets: Sequence[ScoutKnownSet] = (),
    min_volume: float = FUN_TAG_DEFAULT_MIN_LIFETIME_VOLUME,
    min_members: int = SCOUT_MIN_LIVE_MEMBERS,
    preferred_min_members: int = SCOUT_PREFERRED_MIN_MEMBERS,
    tagged_by_id: Optional[Mapping[int, ScoutTaggedMarket]] = None,
    fill_missing_members: bool = True,
    now: Optional[datetime] = None,
) -> tuple[Optional[ScoutValidatedSet], Optional[str]]:
    """Run all code-enforced checks on one model-proposed set."""
    slug = _slugify(proposal.slug or proposal.name)
    if not slug:
        return None, "invalid_slug"
    if slug in retired_slugs or _normalized_title_key(proposal.name) in retired_title_keys:
        return None, f"retired_set:{slug}"
    if slug in existing_slugs:
        return None, f"already_exists:{slug}"

    name = (proposal.name or "").strip()
    why = (proposal.why_better_together or "").strip()
    if not name or not why:
        return None, "missing_name_or_rationale"

    taste_ok, taste_reason = check_fun_taste_guard(name)
    if not taste_ok:
        return None, f"set_title_{taste_reason}"
    if _SCOUT_NON_FUN_HARM_RE.search(name):
        return None, "set_title_taste_guard:severe_harm"

    look = (proposal.look or "bars").strip().lower()
    if look not in SCOUT_ALLOWED_LOOKS:
        return None, f"invalid_look:{look}"

    selector_kind = (proposal.selector_kind or "fun_tag").strip().lower()
    if selector_kind not in {"fun_tag", "title_ilike"}:
        selector_kind = "fun_tag"
    if selector_kind == "title_ilike" and not (proposal.title_ilike or "").strip():
        return None, "missing_title_ilike_selector"

    kicker = normalize_scout_kicker(proposal.kicker)
    row_answers = normalize_scout_row_answers(proposal.row_answers)
    category = (proposal.category or "culture").strip().lower()
    footer = (
        (proposal.footer or "").strip()
        or "Separate markets grouped together. They do not add up to 100%."
    )

    passing: list[ScoutMarketRow] = []
    dropped: list[tuple[int, str]] = []
    dropped_rows: list[tuple[ScoutMarketRow, str]] = []
    seen_ids: set[int] = set()
    for mid in proposal.member_ids:
        if mid in seen_ids:
            continue
        seen_ids.add(mid)
        row = catalog_by_id.get(mid)
        ok, reason = check_scout_member(row, min_volume=min_volume, now=now)
        if ok and row is not None:
            passing.append(row)
        else:
            reason_str = reason or "rejected"
            dropped.append((mid, reason_str))
            if row is not None:
                dropped_rows.append((row, reason_str))

    deduped_rows, deduped_pairs = dedupe_cross_venue_members(passing)

    initial_overlap = find_scout_known_set_overlap(name, slug, deduped_rows, known_sets)
    if initial_overlap is not None:
        if initial_overlap.known_set.source == "graded":
            return (
                None,
                f"graded_set_carried:{initial_overlap.known_set.grade}:{initial_overlap.known_set.slug}",
            )
        return None, f"public_set_overlap:{initial_overlap.known_set.slug}"

    early_mech_err = check_scout_no_mechanical_sales_downloads(name, why, deduped_rows)
    if early_mech_err is not None:
        return None, early_mech_err

    trimmed_members: list[tuple[int, str]] = []
    trimmed_member_details: list[dict[str, Any]] = []
    narrowed_rows, trimmed_outliers, split_finding = trim_scout_split_set(name, deduped_rows)
    if split_finding is not None and not split_finding.trimmable:
        return (
            None,
            f"split_set:{split_finding.reason}:{split_finding.shared_feature}",
        )
    if split_finding is not None:
        # Never lean on missing-member fill to rescue a trim that dropped below min_members.
        if len(narrowed_rows) < min_members:
            return (
                None,
                f"split_set_too_small_after_trim:{split_finding.reason}:"
                f"{split_finding.shared_feature}:{len(narrowed_rows)}<{min_members}",
            )
        deduped_rows = narrowed_rows
        for out_row, out_reason in trimmed_outliers:
            trimmed_members.append((out_row.market_id, out_reason))
            trimmed_member_details.append(
                {
                    "market_id": out_row.market_id,
                    "title": out_row.title,
                    "reason": out_reason,
                }
            )
            dropped.append((out_row.market_id, out_reason))
            dropped_rows.append((out_row, out_reason))

        dropped_facet = (
            _compound_title_has_dropped_facet(name, deduped_rows)
            if split_finding.reason == "title_subject_split"
            else None
        )
        if split_finding.reason != "title_subject_split" or dropped_facet is not None:
            narrow_name = (proposal.narrowed_name or "").strip()
            narrow_why = (proposal.narrowed_why_better_together or "").strip()
            if (
                not narrow_name
                or not narrow_why
                or _normalized_title_key(narrow_name) == _normalized_title_key(name)
            ):
                return (
                    None,
                    f"split_set_needs_narrow_title:{split_finding.reason}:{split_finding.shared_feature}",
                )
            narrow_ok, narrow_taste_reason = check_fun_taste_guard(narrow_name)
            if not narrow_ok:
                return None, f"set_title_{narrow_taste_reason}"
            if _SCOUT_NON_FUN_HARM_RE.search(narrow_name):
                return None, "set_title_taste_guard:severe_harm"
            if detect_scout_split_set(narrow_name, deduped_rows) is not None:
                return (
                    None,
                    f"split_set_needs_narrow_title:{split_finding.reason}:{split_finding.shared_feature}",
                )
            name = narrow_name
            why = narrow_why
    elif len(deduped_rows) < min_members:
        return (
            None,
            f"too_few_live_members:{len(deduped_rows)}<{min_members}",
        )

    added_details: list[dict[str, Any]] = []
    if fill_missing_members and len(deduped_rows) < preferred_min_members:
        deduped_rows, added_details = _fill_missing_scout_members_with_details(
            name,
            category,
            look,
            deduped_rows,
            catalog_by_id,
            title_ilike=(proposal.title_ilike or "").strip() or None,
            tagged_by_id=tagged_by_id,
            target_min_members=preferred_min_members,
            min_volume=min_volume,
            now=now,
        )
    added_member_ids = [int(item["market_id"]) for item in added_details]

    if len(deduped_rows) < min_members:
        return (
            None,
            f"too_few_live_members:{len(deduped_rows)}<{min_members}",
        )

    recheck_split = detect_scout_split_set(name, deduped_rows)
    if recheck_split is not None:
        return (
            None,
            f"split_set:{recheck_split.reason}:{recheck_split.shared_feature}",
        )

    recheck_overlap = find_scout_known_set_overlap(name, slug, deduped_rows, known_sets)
    if recheck_overlap is not None:
        if recheck_overlap.known_set.source == "graded":
            return (
                None,
                f"graded_set_carried:{recheck_overlap.known_set.grade}:{recheck_overlap.known_set.slug}",
            )
        return None, f"public_set_overlap:{recheck_overlap.known_set.slug}"

    for rule_err in (
        check_scout_voice_words(name, kicker, why, footer),
        check_scout_no_question_word(name, kicker, why, footer),
        check_scout_no_mechanical_sales_downloads(name, why, deduped_rows),
        check_scout_no_politics_only_set(category, name, deduped_rows),
        check_scout_map_look_places(look, deduped_rows),
        check_scout_price_set_context(name, deduped_rows),
        check_scout_mixed_ladder_answers(deduped_rows, row_answers=row_answers),
        check_scout_blurb_matches_members(why, deduped_rows, dropped_rows),
    ):
        if rule_err is not None:
            return None, rule_err

    return (
        ScoutValidatedSet(
            slug=slug,
            name=name,
            kicker=kicker,
            category=category,
            why_better_together=why,
            look=look,
            members=tuple(deduped_rows),
            selector_kind=selector_kind,
            title_ilike=(proposal.title_ilike or "").strip() or None,
            template=(proposal.template or "").strip() or None,
            footer=footer,
            dropped_members=tuple(dropped),
            deduped_members=tuple(deduped_pairs),
            trimmed_members=tuple(trimmed_members),
            added_member_ids=tuple(added_member_ids),
            trimmed_member_details=tuple(trimmed_member_details),
            added_members=tuple(added_details),
            row_answers=row_answers,
        ),
        None,
    )


# ---------------------------------------------------------------------------
# Step 4: Decide 60-A / 73-A rule file generation
# ---------------------------------------------------------------------------


def build_scout_rule_file_definition(
    validated_set: ScoutValidatedSet,
    *,
    model_used: str,
    created_at: datetime,
    licence_state: str = LICENCE_AWAITING_LOOK,
) -> dict[str, Any]:
    """Build a Decide 60-A / 73-A validated container JSON definition.

    Cross-family sets select members by ``rule.selector = {"fun_tag": slug}``
    (never a bare hand list of market IDs). ``look == "faces"`` enforces
    ``image_credit_required: true`` per Ruling 195-A.
    """
    rule: dict[str, Any] = {
        "producer": "fun_scout_set",
        "min_numbered_members": SCOUT_MIN_LIVE_MEMBERS,
        "card_rows": min(5, len(validated_set.members)),
        "twins": "dedupe",
        "normalize": False,
        "relation": "same_subject",
        "refusal": "min-members",
        "materialize": "read-time",
        "look": validated_set.look,
        "image_credit_required": validated_set.look == "faces",
    }
    if validated_set.selector_kind == "title_ilike" and validated_set.title_ilike:
        rule["title_ilike"] = validated_set.title_ilike
        if validated_set.template:
            rule["template"] = validated_set.template
    else:
        rule["selector"] = {"fun_tag": validated_set.slug}

    trimmed_records = [dict(item) for item in validated_set.trimmed_member_details]
    if not trimmed_records and validated_set.trimmed_members:
        trimmed_records = [
            {"market_id": int(mid), "title": "", "reason": str(reason)}
            for mid, reason in validated_set.trimmed_members
        ]
    added_records = [dict(item) for item in validated_set.added_members]
    if not added_records and validated_set.added_member_ids:
        member_titles = {int(m.market_id): m.title for m in validated_set.members}
        added_records = [
            {
                "market_id": int(mid),
                "title": member_titles.get(int(mid), ""),
                "reason": "catalog_fill",
            }
            for mid in validated_set.added_member_ids
        ]

    definition: dict[str, Any] = {
        "slug": validated_set.slug,
        "stage": "preview",
        "membership": "computed-produced",
        "kind": "roundup",
        "relations": ["same_subject"],
        "level": "related",
        "kicker": validated_set.kicker,
        "name": validated_set.name,
        "category": validated_set.category,
        "tag": validated_set.category.upper(),
        "section_title": validated_set.name,
        "footer": validated_set.footer,
        "why_better_together": validated_set.why_better_together,
        "look": validated_set.look,
        "image_credit_required": validated_set.look == "faces",
        "novelty_seat": True,
        "scout": {
            "origin": "discover_fun_scout",
            "model": model_used,
            "licence_state": licence_state,
            "requires_fable_look": True,
            "auto_promote": SCOUT_AUTO_PROMOTE_TO_PUBLIC,
            "requires_keep_to_publish": True,
            "public_promotion_gate": SCOUT_PUBLIC_PROMOTION_GATE,
            "created_at": created_at.astimezone(timezone.utc).isoformat(),
            "verified_member_count": len(validated_set.members),
            "fun_tag": validated_set.slug,
            "trimmed_members": trimmed_records,
            "added_members": added_records,
            **(
                {"row_answers": {str(mid): ans for mid, ans in validated_set.row_answers}}
                if validated_set.row_answers
                else {}
            ),
        },
        "rule": rule,
    }
    return validate_roundup_definition(definition)


def _assert_staged_output_is_non_public(output_dir: Path) -> None:
    """Refuse writing staged scout sets into the public containers dir."""
    resolved_out = output_dir.resolve()
    containers_dir = CONTAINERS_DATA_DIR.resolve()
    if resolved_out == containers_dir or containers_dir in resolved_out.parents:
        raise ValueError(
            f"Refusing to stage scout sets inside public containers dir {containers_dir}; "
            "promotion requires explicit Alex Keep."
        )


def _assert_staged_definition(defn: Mapping[str, Any]) -> None:
    """Enforce Ruling 385: A invariant: no staged set may self-publish."""
    scout_meta = defn.get("scout") or {}
    if (
        defn.get("stage") != "preview"
        or scout_meta.get("auto_promote") is not False
        or scout_meta.get("requires_keep_to_publish") is not True
    ):
        raise ValueError(
            f"Staged scout definition {defn.get('slug')!r} must stay preview with explicit Keep gate"
        )


def write_scout_rule_files(
    validated_sets: Sequence[ScoutValidatedSet],
    output_dir: Path,
    *,
    model_used: str,
    created_at: datetime,
    licence_state: ScoutLicenceState,
    max_new_per_day: int = SCOUT_MAX_NEW_SETS_PER_DAY,
) -> list[Path]:
    """Write at most ``max_new_per_day`` staged preview rule files."""
    if licence_state.status == LICENCE_SUSPENDED:
        logger.warning(
            "Fun scout is suspended (%s); writing 0 rule files",
            licence_state.suspended_reason or "wrong card served",
        )
        return []

    _assert_staged_output_is_non_public(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for vset in validated_sets[: max(0, int(max_new_per_day))]:
        defn = build_scout_rule_file_definition(
            vset,
            model_used=model_used,
            created_at=created_at,
            licence_state=licence_state.status,
        )
        _assert_staged_definition(defn)
        target = output_dir / f"{vset.slug}.json"
        target.write_text(json.dumps(defn, indent=2) + "\n", encoding="utf-8")
        written.append(target)
    return written


# ---------------------------------------------------------------------------
# Step 5 & 6: Licence state & retired-sets learning store
# ---------------------------------------------------------------------------


def advance_scout_licence_clean_day(
    state: ScoutLicenceState, day_iso: str
) -> ScoutLicenceState:
    """Record one clean day without auto-promoting (Ruling 385: A requires Keep)."""
    if state.status == LICENCE_SUSPENDED:
        return state
    if state.last_clean_day == day_iso:
        return state
    state.clean_days += 1
    state.last_clean_day = day_iso
    return state


def suspend_scout_licence_on_wrong_card(
    state: ScoutLicenceState,
    *,
    slug: str,
    reason: str,
    at: datetime,
) -> ScoutLicenceState:
    """One wrong card served suspends the scout immediately (Decide 61-A)."""
    state.status = LICENCE_SUSPENDED
    state.suspended_slug = slug
    state.suspended_reason = reason
    state.suspended_at = at.astimezone(timezone.utc).isoformat()
    return state


def load_retired_scout_sets(path: Path = SCOUT_RETIRED_SETS_PATH) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return [dict(item) for item in raw if isinstance(item, Mapping)]
    if isinstance(raw, Mapping) and isinstance(raw.get("retired_sets"), list):
        return [dict(item) for item in raw["retired_sets"] if isinstance(item, Mapping)]
    return []


def retire_scout_set(
    retired_sets: list[dict[str, Any]],
    *,
    slug: str,
    name: str,
    reason: str,
    retired_at: datetime,
) -> list[dict[str, Any]]:
    """Record a set Alex graded down so future scout runs learn not to repeat it."""
    clean_slug = _slugify(slug or name)
    entry = {
        "slug": clean_slug,
        "name": name.strip(),
        "reason": reason.strip(),
        "retired_at": retired_at.astimezone(timezone.utc).isoformat(),
    }
    updated = [r for r in retired_sets if _slugify(str(r.get("slug") or "")) != clean_slug]
    updated.append(entry)
    return updated


def normalize_retired_scout_sets(
    retired_sets: Iterable[Mapping[str, Any] | str] = (),
) -> list[dict[str, Any]]:
    """Normalize any iterable of retired set mappings or slugs into a deterministic list.

    Prevents ``TypeError`` when callers pass an unordered ``set`` or bare slugs
    where prompt builders slice ``retired_sets[:N]`` and read ``r.get(...)``.
    """
    is_unordered = isinstance(retired_sets, (set, frozenset))
    by_key: dict[str, dict[str, Any]] = {}
    ordered_keys: list[str] = []

    for item in retired_sets:
        if isinstance(item, Mapping):
            raw_slug = str(item.get("slug") or "").strip()
            raw_name = str(item.get("name") or "").strip()
            raw_reason = str(item.get("reason") or "").strip()
            raw_retired_at = str(item.get("retired_at") or "").strip()
            slug = _slugify(raw_slug or raw_name)
            name = raw_name or raw_slug
            if not slug and not name:
                continue
            entry: dict[str, Any] = {
                "slug": slug,
                "name": name,
                "reason": raw_reason,
            }
            if raw_retired_at:
                entry["retired_at"] = raw_retired_at
        elif isinstance(item, str):
            cleaned = item.strip()
            slug = _slugify(cleaned)
            if not slug:
                continue
            entry = {"slug": slug, "name": cleaned, "reason": ""}
        else:
            continue

        key = entry["slug"] or entry["name"].lower()
        existing = by_key.get(key)
        if existing is None:
            by_key[key] = entry
            ordered_keys.append(key)
        else:
            for field in ("name", "reason", "retired_at"):
                if not existing.get(field) and entry.get(field):
                    existing[field] = entry[field]

    normalized = [by_key[k] for k in ordered_keys]
    if is_unordered:
        normalized.sort(key=lambda r: (str(r.get("slug") or ""), str(r.get("name") or "")))
    return normalized


def _normalize_reader_dismissed_sets(
    reader_dismissed_sets: Mapping[str, int] | Sequence[Mapping[str, Any]] = (),
) -> dict[str, int]:
    """Normalize reader bundle dismissals (`{set_id: count}`) for scout prompts."""
    if isinstance(reader_dismissed_sets, Mapping):
        out: dict[str, int] = {}
        for k, v in reader_dismissed_sets.items():
            clean_id = str(k or "").strip()
            try:
                cnt = int(v)
            except (TypeError, ValueError):
                cnt = 0
            if clean_id and cnt > 0:
                out[clean_id] = cnt
        return out
    out = {}
    for row in reader_dismissed_sets:
        if not isinstance(row, Mapping):
            continue
        clean_id = str(row.get("item_id") or row.get("set_id") or "").strip()
        try:
            cnt = int(row.get("dismiss_count") or row.get("count") or 0)
        except (TypeError, ValueError):
            cnt = 0
        if clean_id and cnt > 0:
            out[clean_id] = out.get(clean_id, 0) + cnt
    return out


async def load_reader_dismissed_sets(
    db: Any,
    *,
    lookback_days: int = 30,
    now: Optional[datetime] = None,
) -> dict[str, int]:
    """Read user-provenance grouped-card ('not for me') dismissals by set (#13644).

    Queries ``DiscoverInteraction`` rows written by the grouped card ``✕`` button
    (``item_type == 'bundle'``, ``action in ('dismiss', 'unlike')``,
    ``provenance == 'user'``) so the scout (385: A) can read per-set dismissals.
    """
    from sqlalchemy import func, select

    from app.models.models import DiscoverInteraction

    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = ref_now - timedelta(days=max(1, int(lookback_days)))
    stmt = (
        select(
            DiscoverInteraction.item_id,
            func.count(DiscoverInteraction.id).label("dismiss_count"),
        )
        .where(
            DiscoverInteraction.item_type == "bundle",
            DiscoverInteraction.action.in_(("dismiss", "unlike")),
            DiscoverInteraction.provenance == "user",
            DiscoverInteraction.created_at >= cutoff,
        )
        .group_by(DiscoverInteraction.item_id)
        .order_by(
            func.count(DiscoverInteraction.id).desc(),
            DiscoverInteraction.item_id.asc(),
        )
    )
    rows = (await db.execute(stmt)).all()
    counts: dict[str, int] = {}
    for raw_id, count in rows:
        clean_id = str(raw_id or "").strip()
        if clean_id and int(count or 0) > 0:
            counts[clean_id] = int(count)
    return counts


# ---------------------------------------------------------------------------
# Step 2: Model prompts, response parsing, and two-stage runner
# ---------------------------------------------------------------------------


def _extract_response_text(response: Any) -> str:
    """Extract text from either an OpenAI ChatCompletion or Anthropic Message."""
    choices = getattr(response, "choices", None)
    if choices:
        msg = getattr(choices[0], "message", None)
        content = getattr(msg, "content", None)
        if isinstance(content, str):
            return content
    content_blocks = getattr(response, "content", None)
    if isinstance(content_blocks, list):
        parts = [
            getattr(block, "text", "")
            for block in content_blocks
            if isinstance(getattr(block, "text", None), str)
        ]
        if parts:
            return "\n".join(parts)
    if isinstance(content_blocks, str):
        return content_blocks
    return ""


_SCOUT_BLOCK_TYPE_RE = re.compile(r"^[a-z_]{1,32}$")


def _non_neg_int_or_none(value: Any) -> Optional[int]:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _summarize_response_diagnostics(response: Any) -> dict[str, Any]:
    """Return non-payload shape counts for a scout LLM response (#14644).

    Never returns prompt, reply, or thinking text — only block type names,
    thinking character count, and provider token counts so an empty reply can
    be distinguished from a cut-off or thinking-only reply on the next run.
    """
    content_blocks = getattr(response, "content", None)
    block_types: list[str] = []
    seen_types: set[str] = set()
    thinking_chars = 0
    if isinstance(content_blocks, (list, tuple)):
        for block in content_blocks:
            raw_type = (
                block.get("type")
                if isinstance(block, Mapping)
                else getattr(block, "type", None)
            )
            btype = (
                raw_type
                if isinstance(raw_type, str) and _SCOUT_BLOCK_TYPE_RE.fullmatch(raw_type)
                else "other"
            )
            if btype not in seen_types and len(block_types) < 8:
                seen_types.add(btype)
                block_types.append(btype)
            raw_thinking = (
                block.get("thinking")
                if isinstance(block, Mapping)
                else getattr(block, "thinking", None)
            )
            if isinstance(raw_thinking, str):
                thinking_chars += len(raw_thinking)
    usage = getattr(response, "usage", None)
    input_tokens = _non_neg_int_or_none(
        usage.get("input_tokens")
        if isinstance(usage, Mapping)
        else getattr(usage, "input_tokens", None)
    )
    output_tokens = _non_neg_int_or_none(
        usage.get("output_tokens")
        if isinstance(usage, Mapping)
        else getattr(usage, "output_tokens", None)
    )
    return {
        "content_block_types": block_types,
        "thinking_chars": thinking_chars,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
    }


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        return {}
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


_SCOUT_SET_START_RE = re.compile(r'\{\s*"slug"\s*:')


def _read_proposed_sets(raw_text: str) -> tuple[list[Any], bool, int]:
    """Read a set-writing reply as `(sets, whole, broken)`.

    A reply that is not one whole JSON object (cut off at the length limit, or with one
    bad set in it) used to cost the whole night: 8 of the 9 nights to Dec 23 staged
    nothing (#14644). Each set is now read by itself. Complete ones are kept, a broken or
    unfinished one is skipped and counted, and `whole` is False so the report says so.
    """
    sets = _parse_json_object(raw_text).get("sets")
    if isinstance(sets, list):
        return sets, True, 0
    text = str(raw_text or "")
    decoder = json.JSONDecoder()
    kept: list[Any] = []
    broken = pos = 0
    while (match := _SCOUT_SET_START_RE.search(text, pos)) is not None:
        try:
            found, pos = decoder.raw_decode(text, match.start())
        except json.JSONDecodeError:
            broken += 1
            pos = match.end()
        else:
            kept.append(found)
    return kept, False, broken


def _approved_examples_summary(
    seed_entries: Sequence[FunMarketEntry],
    sub_tag_descriptions: Optional[Mapping[str, str]] = None,
) -> list[dict[str, Any]]:
    by_group: dict[str, list[str]] = {}
    for entry in seed_entries:
        tags = entry.sub_tags or (entry.fun_bucket,)
        for group in tags:
            by_group.setdefault(group, []).append(entry.title)
    if sub_tag_descriptions is None:
        try:
            sub_tag_descriptions = load_fun_markets_registry().sub_tags
        except OSError:
            sub_tag_descriptions = {}
    return [
        {
            "group": group,
            "description": str(sub_tag_descriptions.get(group) or ""),
            "sample_titles": titles[:8],
            "count": len(titles),
        }
        for group, titles in sorted(by_group.items())
    ]


def _tag_chunk_recursive(
    chunk: Sequence[ScoutMarketRow],
    *,
    openai_client: Any,
    system_prompt: str,
    job_budget: Optional[JobBudget],
    depth: int = 0,
) -> tuple[list[ScoutTaggedMarket], float]:
    lines = [f"{m.market_id} | {m.source} | {m.category or ''} | {m.title}" for m in chunk]
    user_prompt = f"Markets ({len(chunk)}):\n" + "\n".join(lines)
    result = complete_chat_detailed(
        "fun_scout_tag",
        openai_client,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        max_output_tokens=_TAG_MAX_OUTPUT_TOKENS_PER_BATCH,
        temperature=0.2,
        job_budget=job_budget,
        response_format={"type": "json_object"},
    )
    cost = float(result.cost_usd or 0.0)
    choices = getattr(result.response, "choices", None)
    finish_reason = getattr(choices[0], "finish_reason", None) if choices else None
    if finish_reason == "length" and len(chunk) > 1 and depth < 4:
        mid = len(chunk) // 2
        left_tagged, left_cost = _tag_chunk_recursive(
            chunk[:mid],
            openai_client=openai_client,
            system_prompt=system_prompt,
            job_budget=job_budget,
            depth=depth + 1,
        )
        right_tagged, right_cost = _tag_chunk_recursive(
            chunk[mid:],
            openai_client=openai_client,
            system_prompt=system_prompt,
            job_budget=job_budget,
            depth=depth + 1,
        )
        return left_tagged + right_tagged, cost + left_cost + right_cost

    raw_text = _extract_response_text(result.response)
    payload = _parse_json_object(raw_text)
    if not payload and (raw_text or "").strip():
        logger.warning(
            "[discover-fun-scout] tagging pass returned unparseable JSON on model %s (%d chars)",
            result.model,
            len(raw_text),
        )
    items_out: list[ScoutTaggedMarket] = []
    for item in payload.get("tagged") or []:
        if not isinstance(item, Mapping):
            continue
        try:
            mid = int(item["market_id"])
        except (KeyError, TypeError, ValueError):
            continue
        items_out.append(
            ScoutTaggedMarket(
                market_id=mid,
                fun_group=str(item.get("fun_group") or "fun").strip().lower(),
                reason=str(item.get("reason") or "").strip()[:120],
                is_fun_single=bool(item.get("is_fun_single")),
                set_hint=(
                    str(item["set_hint"]).strip()[:80]
                    if item.get("set_hint")
                    else None
                ),
            )
        )
    return items_out, cost


def run_scout_tagging_pass(
    markets: Sequence[ScoutMarketRow],
    *,
    openai_client: Any,
    approved_examples: Sequence[FunMarketEntry],
    retired_sets: Iterable[Mapping[str, Any] | str] = (),
    job_budget: Optional[JobBudget] = None,
    batch_size: int = _TAG_BATCH_SIZE,
) -> tuple[list[ScoutTaggedMarket], float]:
    """Run the small-model high-recall tagging pass over open non-sports titles."""
    examples_json = json.dumps(_approved_examples_summary(approved_examples))
    normalized_retired = normalize_retired_scout_sets(retired_sets)
    retired_json = json.dumps(
        [{"name": r.get("name"), "reason": r.get("reason")} for r in normalized_retired[:12]]
    )
    system_prompt = (
        "You are filtering prediction markets for Bain Luck's Discover feed. "
        "Keep EVERY market that belongs to any approved theme OR could anchor a clever, "
        "conversation-worthy set (pop culture, movies, music, awards, TV finales, games, "
        "Christmas/snow cities, Taylor Swift, Elon Musk, James Bond, Pope Leo XIV, space, "
        "science/unsolved mysteries, celebrity engagements, internet lore, everyday food/gas "
        "prices, year-end Super Bowl/Google/Spotify/TIME lists).\n"
        f"Approved themes and example titles (all must be represented): {examples_json}\n"
        f"Retired sets (do NOT pick sets matching these): {retired_json}\n"
        "High-recall rules:\n"
        "- Inspect EVERY numbered market in this batch one by one and return EVERY match — "
        "do NOT cap or cherry-pick only a few per batch (batches often contain 8–20 valid matches).\n"
        "- Pay special attention to frequently missed approved themes: `elon-musk`, `space`, "
        "`unsolved-problems`, `james-bond`, `long-awaited`, `year-end`, `who-shows-up`, "
        "`pope-leo-xiv`, `engagements`, `everyday-prices`, `christmas`, `white-christmas`, "
        "`tv-finales`, and `taylor-swift`.\n"
        "- If a market fits ANY approved theme — even a modest city weather question, movie RT score, "
        "TV winner, music album/song, Pope/Taylor Swift/Bond/Space market, or Costco/fast-food price — "
        "ALWAYS include it and set `fun_group` to that theme slug (e.g. `taylor-swift`, `white-christmas`, "
        "`christmas`, `james-bond`, `space`, `unsolved-problems`, `tv-finales`, `engagements`, `pope-leo-xiv`, "
        "`everyday-prices`, `super-bowl-culture`, `year-end`, `movies`, `long-awaited`, `long-shot`, `who-shows-up`, `elon-musk`).\n"
        "- EXCLUDE routine sports, Fed/CPI/GDP/unemployment prints, monthly point-of-sale or sales-growth "
        "series, monthly app download counts, routine elections/cabinet/head-of-state/geopolitical conflict markets "
        "(NOTE: keep non-political curiosity markets misfiled under politics like Pope Leo XIV, aliens/UFOs, "
        "Miss Universe, World Happiness, Nobel Peace Prize), and any named person's health (including miscarriage)/"
        "death or violence/war/nuclear weapons (engagements, weddings, pregnancy, baby, divorce, affairs, arrest, and "
        "trial ARE allowed under Ruling 623: B).\n"
        "- Keep `reason` to <= 6 words.\n"
        'Return strict JSON: {"tagged": [{"market_id": int, "fun_group": str, '
        '"is_fun_single": bool, "set_hint": str|null, "reason": str}]}.'
    )

    tagged_by_id: dict[int, ScoutTaggedMarket] = {}
    total_cost = 0.0
    step = max(1, int(batch_size))
    for i in range(0, len(markets), step):
        chunk = markets[i : i + step]
        chunk_tagged, chunk_cost = _tag_chunk_recursive(
            chunk,
            openai_client=openai_client,
            system_prompt=system_prompt,
            job_budget=job_budget,
        )
        total_cost += chunk_cost
        for item in chunk_tagged:
            if item.market_id not in tagged_by_id:
                tagged_by_id[item.market_id] = item
    return list(tagged_by_id.values()), round(total_cost, 6)


def run_scout_set_writing_pass(
    tagged_markets: Sequence[ScoutTaggedMarket],
    catalog_by_id: Mapping[int, ScoutMarketRow],
    uncovered_families: Sequence[ScoutUncoveredFamily],
    *,
    anthropic_client: Any,
    approved_examples: Sequence[FunMarketEntry],
    retired_sets: Iterable[Mapping[str, Any] | str] = (),
    known_sets: Sequence[ScoutKnownSet] = (),
    morning_grades: Sequence[Mapping[str, Any]] = (),
    reader_dismissed_sets: Mapping[str, int] | Sequence[Mapping[str, Any]] = (),
    job_budget: Optional[JobBudget] = None,
    min_volume: float = FUN_TAG_DEFAULT_MIN_LIFETIME_VOLUME,
    now: Optional[datetime] = None,
    parse_status: Optional[dict[str, Any]] = None,
) -> tuple[list[ScoutProposedSet], str, float]:
    """Run the Claude set-writing pass to propose novel Discover sets."""
    system_prompt = (
        "You are Bain Luck's nightly Fun Scout. Your job is to invent 20 to 26 crisp, "
        "shareable sets of prediction markets that are genuinely better together "
        'than alone — the kind a person texts to a friend (e.g. "Will it ever '
        'come out?", "White Christmas", "How 2026 gets summed up").\n'
        "Coverage rule: FIRST write one strong set for EVERY non-empty `group` listed in "
        "`Tagged group counts` below that has >= 3 live candidates (explicitly covering present "
        "approved themes like `taylor-swift`, `engagements`, `james-bond`, `pope-leo-xiv`, `space`, "
        "`unsolved-problems`, `tv-finales`, `movies`, `long-awaited`, `long-shot`, `who-shows-up`, "
        "`elon-musk`, `year-end`, `super-bowl-culture`, `everyday-prices`, `christmas`, "
        "`white-christmas`), BEFORE spending extra slots on duplicate topics or bonus ideas.\n"
        "Rules (enforced automatically in code — any violation drops the set):\n"
        "1. Every set needs at least 3 distinct live markets from `Live tagged fun candidates`; "
        "prefer 4 to 6 `member_ids` whenever a theme has >= 4 candidates so every set has depth.\n"
        "2. Never put two venues' copies of the same market in one set.\n"
        "3. Voice & copy ban: NEVER use the words `trader`, `traders`, `bet`, `bets`, `betting`, "
        "`question`, or `questions` in the set name, kicker, why_better_together, or footer. "
        "Call them markets, never questions. Write for casual readers.\n"
        "4. Kicker length: keep `kicker` <= 32 characters in whole words (never cut mid-word), or use `\"\"` to omit it.\n"
        "5. Blurb honesty & brevity: keep `why_better_together` to ONE crisp sentence (<= 25 words) "
        "and mention ONLY markets, people, couples, albums, books, movies, or facts whose exact "
        "`market_id` is in `member_ids` — NEVER cite an `Approved examples` sample or outside title "
        "unless its exact `market_id` is in `member_ids`.\n"
        '6. Visual look: choose `"map"` ONLY when EVERY market title in `member_ids` explicitly names '
        "a specific city, state, ski resort, mountain, or lake; choose `faces` for specific people "
        "(requires credited portraits); otherwise choose `bars` (including global storms/volcanoes).\n"
        "7. No mechanical financial metrics (never group monthly sales growth, POS growth, or app downloads).\n"
        "8. No politics-only, cabinet/government-exit, or routine election sets.\n"
        "9. Taste & novelty guard: no named person's health (including miscarriage) or death "
        "(engagements, weddings, pregnancy, baby, divorce, affairs, arrest, and trial are allowed under Ruling 623: B); "
        "no war/violence/nukes. "
        "NEVER repeat a retired set or overlap >= 50% of members "
        "with (or reuse the name of) any set in `Already graded sets` or `Already public sets`.\n"
        "10. Set unity (#13544): NEVER bundle a subset sharing a narrower person, show, platform, award, "
        "or template (e.g. 2 Taylor Swift or Critics Choice or Spotify rows) alongside unrelated filler rows; "
        "if a strong set has fewer than 4 members, include all available matching sibling markets from the catalog "
        "(never skip an ordinal rank like 2nd when 1st and 3rd are included).\n"
        "11. Mixed yes/no + ladder or score rows: prefer one kind of market per set; if a set mixes yes-or-no rows "
        "with 'When will...'/'by...?' ladders or review/value scores, include `row_answers` mapping each ladder "
        "market_id to its stated answer (date, band, or score range), or do not propose it.\n"
        "Return strict JSON only:\n"
        '{"sets": [{"slug": str, "name": str, "kicker": str, "category": str, '
        '"why_better_together": str, "look": "map"|"faces"|"bars", '
        '"selector_kind": "fun_tag"|"title_ilike", "title_ilike": str|null, '
        '"template": str|null, "footer": str|null, "row_answers": {str: str}|null, '
        '"member_ids": [int, ...]}]}'
    )

    live_rows_raw: list[tuple[ScoutTaggedMarket, ScoutMarketRow]] = []
    for t in tagged_markets:
        row = catalog_by_id.get(t.market_id)
        if row is None:
            continue
        ok, _ = check_scout_member(row, min_volume=min_volume, now=now)
        if not ok:
            continue
        live_rows_raw.append((t, row))

    deduped_rows, _ = dedupe_cross_venue_members([row for _t, row in live_rows_raw])
    kept_ids = {row.market_id for row in deduped_rows}
    live_candidates = [pair for pair in live_rows_raw if pair[1].market_id in kept_ids]

    live_candidates.sort(
        key=lambda pair: (
            pair[0].fun_group,
            -(float(pair[1].volume) if pair[1].volume is not None else -1.0),
            pair[1].market_id,
        )
    )
    group_counts: dict[str, int] = {}
    for t, _row in live_candidates:
        group_counts[t.fun_group] = group_counts.get(t.fun_group, 0) + 1
    candidate_lines = [
        f"{row.market_id} | {row.source} | {row.category or ''} | "
        f"group={t.fun_group} | hint={t.set_hint or ''} | {row.title}"
        for t, row in live_candidates
    ]
    family_lines = [
        f"{f.family_key} (open={f.open_count}, sample={f.sample_title})"
        for f in uncovered_families[:80]
    ]
    normalized_retired = normalize_retired_scout_sets(retired_sets)
    normalized_reader_dismissed = _normalize_reader_dismissed_sets(reader_dismissed_sets)
    top_reader_dismissed = sorted(
        normalized_reader_dismissed.items(), key=lambda kv: (-kv[1], kv[0])
    )[:20]
    graded_summary = [
        {
            "name": ks.name,
            "grade": ks.grade,
            **({"note": ks.note} if ks.note else {}),
        }
        for ks in known_sets
        if ks.source == "graded"
    ][:60]
    public_summary = [
        ks.name for ks in known_sets if ks.source == "public"
    ][:60]
    user_prompt = (
        f"Approved examples: {json.dumps(_approved_examples_summary(approved_examples))}\n"
        f"Retired sets (do NOT repeat): {json.dumps(normalized_retired[:20])}\n"
        f"Already graded sets (do NOT repeat or overlap >=50%): {json.dumps(graded_summary)}\n"
        f"Already public sets (do NOT repeat or overlap >=50%): {json.dumps(public_summary)}\n"
        f"Recent morning grades: {json.dumps(list(morning_grades)[:20])}\n"
        f"Reader dismissed sets ('not for me'): {json.dumps(dict(top_reader_dismissed))}\n"
        f"Uncovered sentinel families ({len(family_lines)}):\n"
        + "\n".join(family_lines)
        + f"\n\nTagged group counts ({len(group_counts)} themes): "
        + json.dumps(dict(sorted(group_counts.items())))
        + f"\nLive tagged fun candidates ({len(candidate_lines)}, grouped by theme):\n"
        + "\n".join(candidate_lines)
    )

    result = complete_chat_detailed(
        "fun_scout_sets",
        anthropic_client,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        max_output_tokens=_DEFAULT_SET_OUTPUT_TOKENS,
        temperature=0.3,
        job_budget=job_budget,
    )
    stop_reason = getattr(result.response, "stop_reason", None)
    if stop_reason == "max_tokens":
        logger.warning(
            "[discover-fun-scout] set-writing pass hit max_tokens (%d) on model %s; "
            "JSON output may be truncated",
            _DEFAULT_SET_OUTPUT_TOKENS,
            result.model,
        )
    raw_text = _extract_response_text(result.response)
    diag = _summarize_response_diagnostics(result.response)
    raw_sets, whole, broken = _read_proposed_sets(raw_text)
    if not whole:
        logger.warning(
            "[discover-fun-scout] set-writing reply was not whole JSON on model %s "
            "(%d chars, stop_reason=%s, blocks=%s, thinking_chars=%d, "
            "input_tokens=%s, output_tokens=%s): kept %d complete sets, skipped %d",
            result.model,
            len(raw_text),
            stop_reason,
            diag["content_block_types"],
            diag["thinking_chars"],
            diag["input_tokens"],
            diag["output_tokens"],
            len(raw_sets),
            broken,
        )
    if parse_status is not None:
        parse_status["parse_failed"] = not whole
        parse_status["stop_reason"] = stop_reason
        parse_status["raw_chars"] = len(raw_text)
        parse_status["broken_sets"] = broken
        parse_status["content_block_types"] = list(diag["content_block_types"])
        parse_status["thinking_chars"] = diag["thinking_chars"]
        parse_status["input_tokens"] = diag["input_tokens"]
        parse_status["output_tokens"] = diag["output_tokens"]
    proposals: list[ScoutProposedSet] = []
    for raw_set in raw_sets:
        if not isinstance(raw_set, Mapping):
            continue
        raw_ids = raw_set.get("member_ids") or []
        member_ids: list[int] = []
        for mid in raw_ids:
            try:
                member_ids.append(int(mid))
            except (TypeError, ValueError):
                continue
        proposals.append(
            ScoutProposedSet(
                slug=str(raw_set.get("slug") or ""),
                name=str(raw_set.get("name") or ""),
                kicker=str(raw_set["kicker"]) if raw_set.get("kicker") is not None else "",
                category=str(raw_set.get("category") or "culture"),
                why_better_together=str(raw_set.get("why_better_together") or ""),
                look=str(raw_set.get("look") or "bars"),
                member_ids=tuple(member_ids),
                selector_kind=str(raw_set.get("selector_kind") or "fun_tag"),
                title_ilike=(
                    str(raw_set["title_ilike"]) if raw_set.get("title_ilike") else None
                ),
                template=str(raw_set["template"]) if raw_set.get("template") else None,
                footer=str(raw_set["footer"]) if raw_set.get("footer") else None,
                row_answers=normalize_scout_row_answers(raw_set.get("row_answers")),
            )
        )
    return proposals, result.model, round(result.cost_usd or 0.0, 6)


def _rejected_proposal_record(
    prop: ScoutProposedSet,
    err: Optional[str],
    catalog_by_id: Mapping[int, ScoutMarketRow],
    known_sets: Sequence[ScoutKnownSet],
    *,
    min_volume: float,
    now: datetime,
) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    rec: dict[str, Any] = {"slug": prop.slug, "name": prop.name, "reason": err}
    if not err or not (
        err.startswith("graded_set_carried:") or err.startswith("public_set_overlap:")
    ):
        return rec, None
    passing: list[ScoutMarketRow] = []
    for mid in dict.fromkeys(prop.member_ids):
        row = catalog_by_id.get(mid)
        ok, _ = check_scout_member(row, min_volume=min_volume, now=now)
        if ok and row is not None:
            passing.append(row)
    deduped_rows, _ = dedupe_cross_venue_members(passing)
    overlap = find_scout_known_set_overlap(
        (prop.name or "").strip(),
        _slugify(prop.slug or prop.name),
        deduped_rows,
        known_sets,
    )
    if overlap is None:
        return rec, None
    ks = overlap.known_set
    rec["matched_set"] = ks.name
    rec["matched_slug"] = ks.slug
    rec["matched_source"] = ks.source
    rec["shared_members"] = overlap.shared_count
    rec["candidate_count"] = overlap.candidate_count
    if ks.source == "graded" and ks.grade:
        rec["carried_grade"] = ks.grade
        if ks.note:
            rec["carried_note"] = ks.note
        if ks.deck_id:
            rec["matched_deck_id"] = ks.deck_id
        carried = {
            "proposed_name": prop.name,
            "proposed_slug": prop.slug,
            "matched_set": ks.name,
            "matched_slug": ks.slug,
            "deck_id": ks.deck_id,
            "grade": ks.grade,
            "note": ks.note,
            "shared_members": overlap.shared_count,
            "candidate_count": overlap.candidate_count,
        }
        return rec, carried
    return rec, None


def run_nightly_fun_scout(
    markets: Sequence[ScoutMarketRow],
    uncovered_families: Sequence[ScoutUncoveredFamily],
    *,
    openai_client: Any,
    anthropic_client: Any,
    output_dir: Optional[Path] = None,
    approved_examples: Optional[Sequence[FunMarketEntry]] = None,
    retired_sets: Iterable[Mapping[str, Any] | str] = (),
    known_sets: Optional[Sequence[ScoutKnownSet]] = None,
    morning_grades: Sequence[Mapping[str, Any]] = (),
    reader_dismissed_sets: Mapping[str, int] | Sequence[Mapping[str, Any]] = (),
    existing_slugs: frozenset[str] = frozenset(),
    licence_state: Optional[ScoutLicenceState] = None,
    prior_monthly_spend_usd: float = 0.0,
    min_volume: float = FUN_TAG_DEFAULT_MIN_LIFETIME_VOLUME,
    max_new_per_day: int = SCOUT_MAX_NEW_SETS_PER_DAY,
    now: Optional[datetime] = None,
    pretagged: Optional[tuple[Sequence[ScoutTaggedMarket], float]] = None,
) -> dict[str, Any]:
    """Run the full end-to-end Nightly Fun Scout pipeline under 61-A caps."""
    run_now = now or datetime.now(timezone.utc)
    examples = (
        list(approved_examples)
        if approved_examples is not None
        else list(load_fun_markets_registry().markets.values())
    )
    lic = licence_state or ScoutLicenceState()

    estimate = estimate_fun_scout_spend(
        len(markets),
        prior_monthly_spend_usd=prior_monthly_spend_usd,
    )
    spend_line = assert_fun_scout_within_caps(estimate)

    job_budget = JobBudget(SCOUT_RUN_CAP_USD)
    catalog_by_id = {m.market_id: m for m in markets}

    normalized_retired = normalize_retired_scout_sets(retired_sets)
    effective_known_sets = (
        list(known_sets)
        if known_sets is not None
        else load_known_sets_for_scout(catalog_by_id=catalog_by_id)
    )
    if pretagged is not None:
        tagged = list(pretagged[0])
        tag_cost = round(float(pretagged[1]), 6)
    else:
        tagged, tag_cost = run_scout_tagging_pass(
            markets,
            openai_client=openai_client,
            approved_examples=examples,
            retired_sets=normalized_retired,
            job_budget=job_budget,
        )
    normalized_reader_dismissed = _normalize_reader_dismissed_sets(reader_dismissed_sets)
    set_parse_status: dict[str, Any] = {}
    proposals, set_model_used, set_cost = run_scout_set_writing_pass(
        tagged,
        catalog_by_id,
        uncovered_families,
        anthropic_client=anthropic_client,
        approved_examples=examples,
        retired_sets=normalized_retired,
        known_sets=effective_known_sets,
        morning_grades=morning_grades,
        reader_dismissed_sets=normalized_reader_dismissed,
        job_budget=job_budget,
        min_volume=min_volume,
        now=run_now,
        parse_status=set_parse_status,
    )

    retired_slugs = frozenset(
        s
        for r in normalized_retired
        if (s := _slugify(str(r.get("slug") or r.get("name") or "")))
    )
    retired_title_keys = frozenset(
        k
        for r in normalized_retired
        if (k := _normalized_title_key(str(r.get("name") or "")))
    )

    validated: list[ScoutValidatedSet] = []
    rejected: list[dict[str, Any]] = []
    carried_grades: list[dict[str, Any]] = []
    seen_slugs = set(existing_slugs)
    tagged_by_id = {t.market_id: t for t in tagged}
    for prop in proposals:
        vset, err = validate_scout_proposed_set(
            prop,
            catalog_by_id,
            retired_slugs=retired_slugs,
            retired_title_keys=retired_title_keys,
            existing_slugs=frozenset(seen_slugs),
            known_sets=effective_known_sets,
            min_volume=min_volume,
            tagged_by_id=tagged_by_id,
            now=run_now,
        )
        if vset is not None:
            validated.append(vset)
            seen_slugs.add(vset.slug)
        else:
            rec, carried = _rejected_proposal_record(
                prop,
                err,
                catalog_by_id,
                effective_known_sets,
                min_volume=min_volume,
                now=run_now,
            )
            rejected.append(rec)
            if carried is not None:
                carried_grades.append(carried)

    written_files: list[str] = []
    if output_dir is not None:
        paths = write_scout_rule_files(
            validated,
            output_dir,
            model_used=set_model_used,
            created_at=run_now,
            licence_state=lic,
            max_new_per_day=max_new_per_day,
        )
        written_files = [str(p) for p in paths]

    # Verify fun singles in code as well
    verified_singles = []
    for t in tagged:
        if not t.is_fun_single:
            continue
        row = catalog_by_id.get(t.market_id)
        ok, _ = check_scout_member(row, min_volume=min_volume, now=run_now)
        if ok and row is not None:
            verified_singles.append(
                {
                    "market_id": row.market_id,
                    "title": row.title,
                    "fun_group": t.fun_group,
                    "reason": t.reason,
                }
            )

    return {
        "spend_line": spend_line,
        "estimate": estimate,
        "actual_tag_cost_usd": tag_cost,
        "actual_set_cost_usd": set_cost,
        "actual_total_cost_usd": round(tag_cost + set_cost, 6),
        "set_model": set_model_used,
        "tagged_count": len(tagged),
        "verified_singles": verified_singles,
        "proposed_set_count": len(proposals),
        "set_writing_parse_failed": bool(set_parse_status.get("parse_failed", False)),
        "set_writing_stop_reason": set_parse_status.get("stop_reason"),
        "set_writing_raw_chars": set_parse_status.get("raw_chars"),
        "set_writing_broken_sets": int(set_parse_status.get("broken_sets") or 0),
        "set_writing_content_block_types": list(
            set_parse_status.get("content_block_types") or []
        ),
        "set_writing_thinking_chars": set_parse_status.get("thinking_chars"),
        "set_writing_input_tokens": set_parse_status.get("input_tokens"),
        "set_writing_output_tokens": set_parse_status.get("output_tokens"),
        "validated_sets": validated,
        "rejected_sets": rejected,
        "carried_grades": carried_grades,
        "written_rule_files": written_files,
        "licence_state": lic.to_dict(),
    }


# ---------------------------------------------------------------------------
# Benchmark comparison against Fable's 17 hand-made seed sets (#13102)
# ---------------------------------------------------------------------------


def evaluate_scout_against_seed_sets(
    validated_sets: Sequence[ScoutValidatedSet],
    seed_entries: Optional[Mapping[int, FunMarketEntry]] = None,
    *,
    min_overlap_members: int = 2,
) -> dict[str, Any]:
    """Measure how many of Fable's 17 hand-made sets the scout rebuilt."""
    entries = seed_entries if seed_entries is not None else load_fun_markets_registry().markets
    seed_groups: dict[str, set[int]] = {}
    for mid, entry in entries.items():
        for tag in entry.sub_tags or (entry.fun_bucket,):
            seed_groups.setdefault(tag, set()).add(mid)

    scout_sets_by_slug = {
        v.slug: {m.market_id for m in v.members} for v in validated_sets
    }
    matched_seed_groups: list[dict[str, Any]] = []
    missed_seed_groups: list[str] = []
    matched_scout_slugs: set[str] = set()

    for group_name, seed_ids in sorted(seed_groups.items()):
        best_slug = None
        best_overlap = 0
        for slug, scout_ids in scout_sets_by_slug.items():
            overlap = len(seed_ids & scout_ids)
            if overlap > best_overlap:
                best_overlap = overlap
                best_slug = slug
        threshold = min(min_overlap_members, len(seed_ids))
        if best_slug is not None and best_overlap >= threshold:
            matched_scout_slugs.add(best_slug)
            matched_seed_groups.append(
                {
                    "seed_group": group_name,
                    "scout_slug": best_slug,
                    "overlap": best_overlap,
                    "seed_size": len(seed_ids),
                    "recall": round(best_overlap / max(1, len(seed_ids)), 3),
                }
            )
        else:
            missed_seed_groups.append(group_name)

    novel_scout_sets = [
        {"slug": v.slug, "name": v.name, "member_count": len(v.members)}
        for v in validated_sets
        if v.slug not in matched_scout_slugs
    ]
    return {
        "seed_group_count": len(seed_groups),
        "matched_seed_count": len(matched_seed_groups),
        "matched_seed_groups": matched_seed_groups,
        "missed_seed_groups": missed_seed_groups,
        "novel_scout_sets": novel_scout_sets,
        "default_set_model": default_model_for_task("fun_scout_sets"),
    }


def evaluate_tagging_pass_against_seed_sets(
    tagged_markets: Sequence[ScoutTaggedMarket],
    input_markets: Sequence[ScoutMarketRow],
    seed_entries: Optional[Mapping[int, FunMarketEntry]] = None,
) -> dict[str, Any]:
    """Measure per-seed-group input presence vs first-pass tagging survival (#13102)."""
    entries = seed_entries if seed_entries is not None else load_fun_markets_registry().markets
    input_ids = {m.market_id for m in input_markets}
    tagged_ids = {t.market_id for t in tagged_markets}

    seed_groups: dict[str, set[int]] = {}
    unique_seed_ids: set[int] = set()
    for mid, entry in entries.items():
        unique_seed_ids.add(mid)
        for tag in entry.sub_tags or (entry.fun_bucket,):
            seed_groups.setdefault(tag, set()).add(mid)

    groups_report: list[dict[str, Any]] = []
    for group_name, seed_ids in sorted(seed_groups.items()):
        in_input = len(seed_ids & input_ids)
        survived = len(seed_ids & tagged_ids)
        groups_report.append(
            {
                "seed_group": group_name,
                "seed_size": len(seed_ids),
                "in_input": in_input,
                "survived_first_pass": survived,
            }
        )

    return {
        "tagged_count": len(tagged_ids),
        "input_count": len(input_ids),
        "unique_seed_total": len(unique_seed_ids),
        "unique_seed_in_input": len(unique_seed_ids & input_ids),
        "unique_seed_survived": len(unique_seed_ids & tagged_ids),
        "groups": groups_report,
    }


def build_fun_scout_set_producer(definition: Mapping[str, Any]) -> Any:
    """Build a ``RoundupProducer`` from a Nightly Fun Scout rule definition (#13102)."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models.models import FuturesMarket
    from app.utils.container_presentation import market_destination
    from app.utils.discover_fun_tags import fun_market_ids_for_sub_tag
    from app.utils.roundup_containers import (
        RoundupMembers,
        RoundupProducer,
        RoundupRefusal,
    )

    validated = validate_roundup_definition(dict(definition))
    if isinstance(validated.get("sections"), Sequence) and not isinstance(
        validated.get("sections"), (str, bytes)
    ) and len(validated["sections"]) > 0:
        from app.utils.container_machinery import build_container_machinery_producer

        return build_container_machinery_producer(validated)

    rule = dict(validated.get("rule") or {})
    selector = rule.get("selector") if isinstance(rule.get("selector"), Mapping) else {}
    fun_tag = str(selector.get("fun_tag") or "").strip()
    title_ilike = str(rule.get("title_ilike") or selector.get("title_ilike") or "").strip()
    scout_meta = validated.get("scout") if isinstance(validated.get("scout"), Mapping) else {}
    row_answers_map = dict(normalize_scout_row_answers(scout_meta.get("row_answers") or {}))
    graded_ids = [
        int(mid)
        for mid in (scout_meta.get("graded_member_ids") or ())
        if isinstance(mid, int) and mid > 0
    ]
    allow_rule_additions = bool(rule.get("allow_rule_additions"))
    min_members = max(1, int(rule.get("min_numbered_members") or SCOUT_MIN_LIVE_MEMBERS))
    card_rows = max(1, int(rule.get("card_rows") or 4))
    open_status = "open"

    async def _produce(db: Any) -> RoundupMembers | RoundupRefusal:
        if graded_ids:
            graded_stmt = (
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.outcomes))
                .where(
                    FuturesMarket.status == open_status,
                    FuturesMarket.id.in_(graded_ids),
                )
            )
            graded_rows = list((await db.execute(graded_stmt)).scalars().all())
            graded_order = {mid: idx for idx, mid in enumerate(graded_ids)}
            graded_rows.sort(
                key=lambda m: (
                    graded_order.get(int(getattr(m, "id", 0) or 0), len(graded_order)),
                    int(getattr(m, "id", 0) or 0),
                )
            )
            market_rows = list(graded_rows)
            if allow_rule_additions and (title_ilike or fun_tag):
                detector = globals().get("detect_scout_split_set")
                row_cls = globals().get("ScoutMarketRow")
                if callable(detector) and row_cls is not None:
                    extra_rows: list[Any] = []
                    if title_ilike:
                        extra_stmt = (
                            select(FuturesMarket)
                            .options(selectinload(FuturesMarket.outcomes))
                            .where(
                                FuturesMarket.status == open_status,
                                FuturesMarket.name.ilike(title_ilike),
                            )
                            .limit(50)
                        )
                        extra_rows = list((await db.execute(extra_stmt)).scalars().all())
                    elif fun_tag:
                        extra_ids = [int(mid) for mid in fun_market_ids_for_sub_tag(fun_tag)]
                        if extra_ids:
                            extra_stmt = (
                                select(FuturesMarket)
                                .options(selectinload(FuturesMarket.outcomes))
                                .where(
                                    FuturesMarket.status == open_status,
                                    FuturesMarket.id.in_(extra_ids),
                                )
                            )
                            extra_rows = list((await db.execute(extra_stmt)).scalars().all())
                    seen_mids = {int(getattr(m, "id")) for m in market_rows}
                    default_cat = str(validated.get("category") or "culture")
                    extra_rows.sort(
                        key=lambda m: (
                            -(float(getattr(m, "volume", None) or 0.0)),
                            int(getattr(m, "id", 0) or 0),
                        )
                    )
                    for extra in extra_rows:
                        eid = int(getattr(extra, "id"))
                        if eid in seen_mids:
                            continue
                        trial_markets = market_rows + [extra]
                        trial_scout_rows = [
                            row_cls(
                                market_id=int(getattr(m, "id")),
                                title=str(getattr(m, "question", None) or getattr(m, "name", None) or "").strip(),
                                category=str(getattr(m, "category", None) or default_cat),
                                source=str(getattr(m, "source", None) or "kalshi"),
                            )
                            for m in trial_markets
                        ]
                        if detector(str(validated["name"]), trial_scout_rows) is None:
                            market_rows = trial_markets
                            seen_mids.add(eid)
        elif title_ilike:
            stmt = (
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.outcomes))
                .where(
                    FuturesMarket.status == open_status,
                    FuturesMarket.name.ilike(title_ilike),
                )
                .limit(50)
            )
            market_rows = list((await db.execute(stmt)).scalars().all())
            market_rows.sort(
                key=lambda m: (
                    -(float(getattr(m, "volume", None) or 0.0)),
                    int(getattr(m, "id", 0) or 0),
                )
            )
        elif fun_tag:
            candidate_ids = [int(mid) for mid in fun_market_ids_for_sub_tag(fun_tag)]
            if not candidate_ids:
                return RoundupRefusal(("empty_fun_scout_selector",))
            stmt = (
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.outcomes))
                .where(
                    FuturesMarket.status == open_status,
                    FuturesMarket.id.in_(candidate_ids),
                )
            )
            market_rows = list((await db.execute(stmt)).scalars().all())
            market_rows.sort(
                key=lambda m: (
                    -(float(getattr(m, "volume", None) or 0.0)),
                    int(getattr(m, "id", 0) or 0),
                )
            )
        else:
            return RoundupRefusal(("missing_fun_scout_selector",))

        if len(market_rows) < min_members:
            return RoundupRefusal(
                (f"too_few_live_members:{len(market_rows)}<{min_members}",)
            )

        member_cards: list[dict[str, Any]] = []
        rows_out: list[dict[str, Any]] = []
        default_category = str(validated.get("category") or "culture")
        for m in market_rows:
            mid = int(getattr(m, "id"))
            title = str(getattr(m, "question", None) or getattr(m, "name", None) or "").strip()
            if not title:
                continue
            outs = sorted(
                list(getattr(m, "outcomes", None) or ()),
                key=lambda o: (
                    getattr(o, "rank", None) or 9999,
                    -(float(getattr(o, "current_probability", None) or 0.0)),
                ),
            )
            # No made-up numbers (196-A): never invent 0.5 / "Yes" for missing prices/outcomes.
            lead = None
            prob: float | None = None
            lead_name = ""
            delta: float | None = None
            for cand_out in outs:
                cand_name = str(getattr(cand_out, "name", None) or "").strip()
                raw_prob = getattr(cand_out, "current_probability", None)
                if not cand_name or raw_prob is None:
                    continue
                try:
                    p_val = float(raw_prob)
                except (TypeError, ValueError):
                    continue
                if not math.isfinite(p_val) or not (0.0 <= p_val <= 1.0):
                    continue
                lead = cand_out
                prob = p_val
                lead_name = cand_name
                raw_delta = getattr(cand_out, "probability_change_24h", None)
                if raw_delta is not None:
                    try:
                        d_val = float(raw_delta)
                        if math.isfinite(d_val):
                            delta = d_val
                    except (TypeError, ValueError):
                        delta = None
                break
            if lead is None or prob is None or not lead_name:
                continue
            row_answer = row_answers_map.get(mid)
            member_card: dict[str, Any] = {
                "id": mid,
                "name": title,
                "question": title,
                "category": str(getattr(m, "category", None) or default_category),
                "top_outcomes": [
                    {
                        "name": lead_name,
                        "probability": round(prob, 4),
                        "movement": round(delta, 4) if delta is not None else None,
                    }
                ],
                "destination": market_destination(mid),
            }
            row_entry: dict[str, Any] = {
                "label": title,
                "probability": round(prob, 4),
                "rendered_percent": round(prob * 100),
                "movement": round(delta, 4) if delta is not None else None,
                "destination_href": f"/markets/{mid}",
            }
            if row_answer:
                member_card["context_line"] = row_answer
                member_card["row_answer"] = row_answer
                row_entry["context_line"] = row_answer
                row_entry["row_answer"] = row_answer
            member_cards.append(member_card)
            rows_out.append(row_entry)

        if len(member_cards) < min_members:
            return RoundupRefusal(
                (f"too_few_live_members:{len(member_cards)}<{min_members}",)
            )

        raw_kicker = validated.get("kicker")
        resolved_kicker = str(raw_kicker) if raw_kicker is not None else "CURIOSITIES"
        return RoundupMembers(
            member_cards,
            rows_out[:card_rows],
            footer=str(validated.get("footer") or ""),
            title=str(validated["name"]),
            kicker=resolved_kicker,
            destination_href=validated.get("destination_href"),
        )

    top_kicker_raw = validated.get("kicker")
    top_kicker = str(top_kicker_raw) if top_kicker_raw is not None else "CURIOSITIES"
    return RoundupProducer(
        slug=str(validated["slug"]),
        name=str(validated["name"]),
        kind=str(validated.get("kind") or "roundup"),
        category=str(validated.get("category") or "culture"),
        section_title=validated.get("section_title") or str(validated["name"]),
        footer=str(validated.get("footer") or ""),
        produce=_produce,
        membership=str(validated.get("membership") or "computed-produced"),
        relations=tuple(validated["relations"]),
        level=str(validated["level"]),
        rule=rule,
        tag=validated.get("tag"),
        kicker=top_kicker,
        destination_href=validated.get("destination_href"),
        stage=str(validated.get("stage") or "preview"),
        look=str(validated.get("look") or "bars"),
        enabled=(lambda: bool(validated["enabled"])) if "enabled" in validated else None,
    )

