"""Nightly model-driven daily card writer for /guess (#14482, Ruling 574: A).

Runs only inside the scheduled evening Celery task — never on any HTTP read
path (`GET /api/guess/today`). Every card emitted by the model must pass
code-enforced checks:

1. **Zero repeats across all earlier days**: refuses any card whose template or
   `(market_id, outcome_name)` claim appeared in any previous
   `GuessDailyEdition` or earlier `daily_schedule.json` entry.
2. **Code-enforced playability & language**: verifies open status, fresh <=48h
   market pricing, step probability gaps, banned product-language terms,
   Dec 2 roast-ending ban (`"world says"`/`"world said"`), and Nov 25
   subject-specific roast check.
3. **Hard spend ceiling**: enforces explicit per-night call, token, and USD
   budget limits via `app.services.llm_request.complete_chat_detailed`.
"""

from __future__ import annotations

import calendar
import copy
import hashlib
import json
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
import importlib
from itertools import combinations, product
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from sqlalchemy import and_, case, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket, FuturesOutcome, GuessDailyEdition
from app.services.llm_models import (
    _UNSET,
    MODELS,
    STRONGEST_MODEL,
    default_effort_for_task,
    effort_for_task,
    estimate_cost_usd,
    extract_advisor_iteration_tokens,
    resolve_model,
    validate_effort_override,
)
from app.services.llm_request import JobBudget, LLMCallRefused, complete_chat_detailed
from app.utils.guess_daily import (
    LONGEST_LINE,
    MAX_OUTCOME_AGE,
    PT_TZ,
    GuessEditionUnavailableError,
    _detail_is_open,
    _parse_utc_datetime,
    _read_outcome_percent,
    build_daily_pack,
    load_daily_schedule,
    leader_prompt_is_valid,
    recent_story_clusters,
    resolve_card_from_markets,
    today_pt,
    versus_prompt_is_valid,
)
from app.utils.guess_daily_templates import (
    _referenced_market_ids,
    required_template_families,
    template_family_key,
)
from app.utils.guess_day_rules import (
    _STOP_WORDS,
    _YES_NO_OUTCOMES,
    _card_subject_keys,
    _context_lines,
    _context_names_partial_options,
    _extract_market_rules_text,
)
from app.utils.guess_rodeo_rules import (
    has_banned_market_language,
    has_context_lean_language,
    has_disallowed_event_subject,
    subject_category_tokens,
    writer_context_requirement_faults,
)
from app.utils.guess_sheet_v3_pairings import (
    validate_sheet_v3_pair_card,
)
from app.utils.guess_sheet_v3_rules import daily_writer_sheet_v3_faults
from app.utils.guess_story_clusters import story_clusters
from app.utils.sport_keys import sport_family_key
from app.utils.league_classification import is_not_promoted_league

logger = logging.getLogger(__name__)

WRITER_BRIEF_PATH = Path(__file__).resolve().parents[2] / "data" / "guess" / "writer_brief.md"
_WRITER_BRIEF_TEXT = WRITER_BRIEF_PATH.read_text(encoding="utf-8").strip()

WRITER_TASK_NAME = "guess_daily_writer"
MAX_WRITER_CALLS_PER_NIGHT = 8
MAX_WRITER_TOKENS_PER_NIGHT = 400_000
MAX_WRITER_COST_USD_PER_NIGHT = 12.00
CHOOSE_MAX_OUTPUT_TOKENS = 64_000
WRITER_MAX_OUTPUT_TOKENS = 24_000
WRITER_STEP_MAX_OUTPUT_TOKENS: dict[str, int] = {
    "easy": 24_000,
    "medium": 28_000,
    "hard": 24_000,
}
WRITER_CUTOFF_RETRY_MAX_OUTPUT_TOKENS = 32_000
WRITER_TEMPERATURE = 0.4
MAX_CANDIDATES_PER_TOPIC = 60
SECOND_LOOK_MAX_OUTPUT_TOKENS = 16_000
# Call 187's "high second look". The value is the model registry's (#11042), where
# LLM_EFFORT_GUESS_DAILY_SECOND_LOOK can change it for a deploy without a code change;
# the two calls below send whatever the registry answers at that moment.
SECOND_LOOK_EFFORT = default_effort_for_task("guess_daily_second_look")
# Call 205 (amending Call 187): default writer calls start at high, with medium on cutoff retry;
# max leaves the default writer path until a levels run shows it finishing within room.
WRITER_PRIMARY_EFFORT = "high"
WRITER_RETRY_EFFORT = "medium"
WRITER_DEFAULT_EFFORT_ORDER: tuple[str, str] = (WRITER_PRIMARY_EFFORT, WRITER_RETRY_EFFORT)
WRITER_ANTHROPIC_READ_TIMEOUT_SECONDS = 300.0
WRITER_ANTHROPIC_TOTAL_TIMEOUT_SECONDS = 900.0


def _anthropic_http_lib() -> Any:
    """Return the HTTP client module (`httpx2` on anthropic>=2, else `httpx`) expected by the SDK."""
    import anthropic

    default_client = getattr(anthropic, "DefaultHttpxClient", None)
    if default_client is not None:
        for base in getattr(default_client, "__mro__", ())[1:]:
            mod_name = str(getattr(base, "__module__", "")).split(".", 1)[0]
            if mod_name in ("httpx2", "httpx"):
                return importlib.import_module(mod_name)
    base_client = getattr(anthropic, "_base_client", None)
    if getattr(base_client, "httpx", None) is not None:
        return base_client.httpx
    ver_major = 0
    try:
        ver_major = int(str(getattr(anthropic, "__version__", "0")).split(".", 1)[0])
    except (TypeError, ValueError):
        ver_major = 0
    return importlib.import_module("httpx2" if ver_major >= 2 else "httpx")


def build_writer_anthropic_client() -> Any:
    """Build a streaming-capable Anthropic SDK client for the nightly writer with sized timeouts."""
    import os
    import anthropic
    from app.utils.discover_fun_scout import FunScoutMissingKeyError, SCOUT_ANTHROPIC_API_KEY_ENV

    api_key = (os.getenv(SCOUT_ANTHROPIC_API_KEY_ENV) or "").strip()
    if not api_key:
        raise FunScoutMissingKeyError(
            f"{SCOUT_ANTHROPIC_API_KEY_ENV} is not set in this environment"
        )
    http_lib = _anthropic_http_lib()
    return anthropic.Anthropic(
        api_key=api_key,
        timeout=http_lib.Timeout(
            timeout=WRITER_ANTHROPIC_TOTAL_TIMEOUT_SECONDS,
            connect=30.0,
            read=WRITER_ANTHROPIC_READ_TIMEOUT_SECONDS,
            write=60.0,
            pool=60.0,
        ),
        max_retries=0,
    )

ALLOWED_TOPICS: tuple[str, ...] = ("Sports", "Stars", "Odd stuff")
ALLOWED_KINDS: frozenset[str] = frozenset({"side", "versus", "four", "leader", "chance"})
STEP_DESIRED_KINDS: dict[str, tuple[str, ...]] = {
    "easy": ("side", "versus", "side", "versus", "side"),
    "medium": ("four", "four", "four", "leader", "leader"),
    "hard": ("chance", "chance", "chance", "chance", "chance"),
}
DEFAULT_STEPS_META: list[dict[str, str]] = [
    {"name": "Easy", "how": "Above or below 50%? Which is more likely? One tap each."},
    {"name": "Medium", "how": "Pick one of four."},
    {"name": "Hard", "how": "Slide to the number. Closest wins."},
]

#: Dec 2 roast rule (`frontend/__tests__/guess/roastEndings.test.ts`).
_ENDS_ON_WORLD_RE = re.compile(r"\bworld\s+sa(?:ys|id)\b[^.!?]*[.!?]?\s*$", re.IGNORECASE)

#: Reader product-language ban: never surface gambling/venue jargon in /guess copy.
_BANNED_LANGUAGE_RE = re.compile(r"\bjuice\b|(?<!\w)[+\u2212-]\d{3,4}(?!\w)", re.IGNORECASE)

# Daily has a narrower officeholder exception than Rodeo (Call 179).
_DAILY_OFFICEHOLDER_RE = re.compile(
    r"\b(?:prime\s+minister|chancellor|governors?|senate|(?<!ottawa\s)senators?|"
    r"congress(?:man|woman|ional)|parliament)\b",
    re.IGNORECASE,
)
_DISALLOWED_ESPORTS_RE = re.compile(
    r"\b(?:esports?|e-sports?|counter[\s-]?strike|cs2|csgo|cs:go|valorant|league\s+of\s+legends|"
    r"dota\s*2?|overwatch\s+league|call\s+of\s+duty\s+league|rocket\s+league|blast\s+slam|"
    r"iem\s+(?:cologne|katowice|dallas|rio)|pgl\s+major)\b",
    re.IGNORECASE,
)
_DISALLOWED_CONTESTANT_PLACE_RE = re.compile(
    r"(?:"
    r"\b(?:what|which)\s+place\b[^?.!]{0,60}\b(?:finish(?:es|ed|ing)?|place(?:s|d)?|end\s+up|come\s+in)\b|"
    r"\b(?:the\s+voice|american\s+idol|got\s+talent|dancing\s+with\s+the\s+stars|masked\s+singer|"
    r"x\s+factor|drag\s+race|top\s+chef|masterchef|bake\s+off|survivor|big\s+brother|contestant)\b"
    r"[^?.!]{0,80}\b(?:(?:finish(?:es|ed|ing)?|places?|ranked?)\s+(?:in\s+)?(?:2nd|3rd|4th|5th|second|third|fourth|fifth|runner[\s-]?up)|"
    r"(?:2nd|3rd|4th|5th|second|third|fourth|fifth)\s+place|placement)\b|"
    r"\b(?:(?:finish(?:es|ed|ing)?|places?|ranked?)\s+(?:in\s+)?(?:2nd|3rd|4th|5th|second|third|fourth|fifth|runner[\s-]?up)|"
    r"(?:2nd|3rd|4th|5th|second|third|fourth|fifth)\s+place|placement)\b"
    r"[^?.!]{0,80}\b(?:the\s+voice|american\s+idol|got\s+talent|dancing\s+with\s+the\s+stars|"
    r"masked\s+singer|x\s+factor|drag\s+race|top\s+chef|masterchef|bake\s+off|survivor|big\s+brother|contestant)\b"
    r")",
    re.IGNORECASE,
)

_THRESHOLD_MARKER_RE = re.compile(
    r"(?:^\s*[<>≤≥]|\+\s*$|\b(?:above|over|more\s+than|at\s+least|under|below|less\s+than|fewer\s+than|"
    r"at\s+most|or\s+more|or\s+higher|or\s+above|or\s+greater|or\s+below|or\s+less|or\s+fewer|or\s+lower)\b)",
    re.IGNORECASE,
)
_NUMERIC_RANGE_RE = re.compile(
    r"(?<![A-Za-z0-9.-])"
    r"(?:between\s+\$?(\d[\d,]*(?:\.\d+)?)(?:\s*[kmbt]|million|billion|thousand)?\s+and\s+\$?(\d[\d,]*(?:\.\d+)?)(?:\s*[kmbt]|million|billion|thousand)?|"
    r"\$?(\d[\d,]*(?:\.\d+)?)\s*(?:[kmbt]|million|billion|thousand)?\s*(?:-|–|—|\bto\b)\s*\$?(\d[\d,]*(?:\.\d+)?)\s*(?:[kmbt]|million|billion|thousand)?)"
    r"(?![A-Za-z0-9.-])",
    re.IGNORECASE,
)


def _norm_text(value: Any) -> str:
    return " ".join(str(value or "").strip().casefold().split())


def card_market_claims(
    card_or_template: Mapping[str, Any],
    provenance: Optional[Sequence[Mapping[str, Any]]] = None,
) -> tuple[tuple[int, str], ...]:
    """Return canonical `(market_id, normalized_outcome_name)` pairs for a card."""
    pairs: list[tuple[int, str]] = []
    if isinstance(card_or_template.get("source"), Mapping):
        src = card_or_template["source"]
        if src.get("market_id") is not None:
            pairs.append((int(src["market_id"]), _norm_text(src.get("outcome_name"))))
    elif card_or_template.get("kind") == "versus":
        for opt in card_or_template.get("options") or ():
            if isinstance(opt, Mapping) and opt.get("market_id") is not None:
                pairs.append((int(opt["market_id"]), _norm_text(opt.get("outcome_name"))))
    elif card_or_template.get("kind") == "leader":
        top_mid = card_or_template.get("market_id")
        for opt in card_or_template.get("options") or ():
            if isinstance(opt, Mapping):
                raw_mid = opt.get("market_id") if opt.get("market_id") is not None else top_mid
                if raw_mid is not None:
                    pairs.append((int(raw_mid), _norm_text(opt.get("outcome_name"))))

    if not pairs and provenance:
        cid = str(card_or_template.get("id") or "")
        for p in provenance:
            if not isinstance(p, Mapping):
                continue
            if cid and str(p.get("card_id") or "") != cid:
                continue
            if p.get("market_id") is not None:
                pairs.append((int(p["market_id"]), _norm_text(p.get("outcome_name"))))

    pairs.sort()
    return tuple(pairs)


def card_claim_fingerprint(
    card_or_template: Mapping[str, Any],
    provenance: Optional[Sequence[Mapping[str, Any]]] = None,
) -> str:
    """Stable hash of market+claim identifying repeated cards across all earlier days."""
    pairs = card_market_claims(card_or_template, provenance=provenance)
    payload: Any
    if pairs:
        payload = {"claims": [[mid, oname] for mid, oname in pairs]}
    else:
        payload = {
            "kind": str(card_or_template.get("kind") or ""),
            "prompt": _norm_text(card_or_template.get("prompt")),
            "short": _norm_text(card_or_template.get("short")),
        }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def template_content_fingerprint(template: Mapping[str, Any]) -> str:
    """Content hash ignoring `id`, matching `_template_fingerprint` in `guess_daily`."""
    canonical = json.dumps(
        {k: v for k, v in template.items() if k != "id"},
        sort_keys=True,
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


class _PlayedFingerprints(dict[str, Optional[date]]):
    """Keep temporary story preferences out of the permanent claim blacklist."""

    recent_clusters: frozenset[str] = frozenset()


def _recent_keys(
    played_fps: Mapping[str, Any] | set[str] | None,
    recent_clusters: set[str] | frozenset[str],
) -> set[str] | frozenset[str]:
    if isinstance(played_fps, _PlayedFingerprints):
        return recent_clusters | played_fps.recent_clusters
    return recent_clusters


async def collect_all_played_fingerprints(
    db: AsyncSession,
    target_day: date,
    *,
    schedule: Optional[Mapping[str, Any]] = None,
) -> dict[str, Optional[date]]:
    """Map every previously played claim/template fingerprint to its most recent `day_pt`."""
    played_last_seen = _PlayedFingerprints()

    def _record(fp: str, seen_day: Optional[date]) -> None:
        if not fp:
            return
        prev = played_last_seen.get(fp)
        if prev is None or (seen_day is not None and seen_day > prev):
            played_last_seen[fp] = seen_day

    sched = schedule if schedule is not None else load_daily_schedule()
    for raw_k, day_obj in (sched.get("days") or {}).items():
        if not isinstance(day_obj, Mapping):
            continue
        try:
            sched_day = date.fromisoformat(str(raw_k))
        except ValueError:
            continue
        for tmpl in _iter_schedule_day_cards(day_obj, include_spares=(sched_day >= target_day)):
            _record(card_claim_fingerprint(tmpl), sched_day)
            _record(template_content_fingerprint(tmpl), sched_day)
            for mid, oname in card_market_claims(tmpl):
                if oname:
                    _record(
                        card_claim_fingerprint({"source": {"market_id": mid, "outcome_name": oname}}),
                        sched_day,
                    )

    editions = (
        await db.scalars(
            select(GuessDailyEdition).where(GuessDailyEdition.day_pt != target_day)
        )
    ).all()
    for edition in editions:
        pack = edition.pack_json
        if not isinstance(pack, Mapping) or pack.get("status") == "draft":
            continue
        snap = edition.source_snapshot
        prov = snap if isinstance(snap, Sequence) and not isinstance(snap, (str, bytes)) else ()
        for card in pack.get("cards") or ():
            if not isinstance(card, Mapping):
                continue
            _record(card_claim_fingerprint(card, provenance=prov), edition.day_pt)
            cid = str(card.get("id") or "")
            if cid.startswith("b_") and len(cid) >= 16:
                _record(cid.split("_", 2)[2].split("_", 1)[0], edition.day_pt)
            elif cid.startswith("w_") and len(cid) >= 16:
                _record(cid.split("_", 2)[2].split("_", 1)[0], edition.day_pt)

    played_last_seen.recent_clusters = frozenset(
        await recent_story_clusters(db, target_day, sched, editions)
    )
    return played_last_seen


def _iter_schedule_day_cards(
    day_obj: Mapping[str, Any], *, include_spares: bool = False
) -> list[Mapping[str, Any]]:
    buckets = ("step_cards", "spares") if include_spares else ("step_cards",)
    out: list[Mapping[str, Any]] = []
    for bucket_name in buckets:
        bucket = day_obj.get(bucket_name) or {}
        for step_key in ("easy", "medium", "hard"):
            for tmpl in bucket.get(step_key) or ():
                if isinstance(tmpl, Mapping):
                    out.append(tmpl)
    return out


def collect_scheduled_main_market_ids_near_day(
    target_day: date,
    *,
    window_days: int = 6,
    only_days: Optional[Sequence[date] | set[date] | frozenset[date]] = None,
    schedule: Optional[Mapping[str, Any]] = None,
) -> list[int]:
    """Return sorted main-card market IDs from written schedule days within ±window_days."""
    sched = schedule if schedule is not None else load_daily_schedule()
    allowed_days = set(only_days) if only_days is not None else None
    avoid: set[int] = set()
    for raw_k, day_obj in (sched.get("days") or {}).items():
        if not isinstance(day_obj, Mapping):
            continue
        try:
            sched_day = date.fromisoformat(str(raw_k))
        except ValueError:
            continue
        if allowed_days is not None and sched_day not in allowed_days:
            continue
        if abs((sched_day - target_day).days) > window_days:
            continue
        for tmpl in _iter_schedule_day_cards(day_obj, include_spares=False):
            avoid.update(_referenced_market_ids(tmpl))
    return sorted(avoid)


def has_banned_reader_language(text: str) -> bool:
    raw = str(text or "")
    return bool(_BANNED_LANGUAGE_RE.search(raw)) or has_banned_market_language(raw)


_INTERROGATIVE_START_RE = re.compile(
    r"^(?:"
    r"how\s+likely\b|"
    r"what\s+are\s+the\s+odds\b|"
    r"what\s+is\s+the\s+chance\b|"
    r"what(?:'s|s)\s+the\s+(?:chance|odds)\b|"
    r"will\s+(?!(?:smith|ferrell|power|zalatoris|arnett|forte|poulter|friedle|byers|mcmillan)\b)|"
    r"(?:would|could|should|does|do|did|is|are|was|were|has|have|can|who|what|which|when|where|why|how)\s+"
    r")",
    re.IGNORECASE,
)


def _prompt_is_question(prompt: str) -> bool:
    """Return True when `prompt` is phrased as a question rather than a statement."""
    cleaned = " ".join(str(prompt or "").split())
    if not cleaned:
        return False
    if cleaned.endswith("?"):
        return True
    return bool(_INTERROGATIVE_START_RE.match(cleaned))


def is_disallowed_daily_subject(
    *texts: str,
    category: str = "",
    skip_category_label: bool = False,
    label_category: str | None = None,
) -> bool:
    """Return True when card or market subject is off-limits under Call 179 (#14989)."""
    combined = " ".join(str(t or "").strip() for t in texts if str(t or "").strip())
    label_cat_low = str(category if label_category is None else label_category).casefold()
    if not combined:
        return False
    category_tokens = subject_category_tokens(category)
    sports_category = bool(category_tokens & {"nhl", "hockey", "ncaa", "college", "football", "basketball", "sports"})
    if has_disallowed_event_subject(combined, sports_category=sports_category):
        return True
    if _DAILY_OFFICEHOLDER_RE.search(combined):
        # Allow NHL Senators plural team name when hockey/NHL category confirms sports context.
        if not (
            re.search(r"\bsenators\b", combined, re.IGNORECASE)
            and category_tokens & {"nhl", "hockey"}
            and not re.search(
                r"\b(?:senate|vote|votes|voting|bill|bills|congress|republican|democratic|gop)\b",
                combined,
                re.IGNORECASE,
            )
            and not _DAILY_OFFICEHOLDER_RE.search(
                re.sub(r"\bsenators\b", "team", combined, flags=re.IGNORECASE)
            )
        ):
            return True
    if not skip_category_label and label_cat_low:
        cat_tokens = [tok for tok in re.split(r"[^a-z]+", label_cat_low) if tok]
        if any(
            tok in {"election", "elections", "electoral", "esport", "esports"}
            or tok.startswith(("politic", "geopolitic"))
            for tok in cat_tokens
        ):
            return True
    if _DISALLOWED_ESPORTS_RE.search(combined) or _DISALLOWED_CONTESTANT_PLACE_RE.search(combined):
        return True
    return False


_DAILY_MARQUEE_HOOK_RE = re.compile(
    r"\b("
    r"super\s+bowl|nba\s+finals|world\s+series|stanley\s+cup|march\s+madness|"
    r"oscars?|academy\s+awards?|grammys?|emmys?|golden\s+globes?|olympics?|world\s+cup|"
    r"taylor\s+swift|beyonc[eé]|drake|netflix|disney|pixar|apple|tesla|nvidia|amazon|google|openai|spacex|"
    r"fed(?:eral\s+reserve)?|interest\s+rate|rate\s+cut|recession|inflation|cpi|unemployment|"
    r"gta\s*(?:6|vi)|star\s+wars|marvel|batman|dune|lakers|yankees|dodgers|chiefs|celtics|cowboys|"
    r"lebron|mahomes|ohtani|messi|curry|jokic|wembanyama"
    r")\b",
    re.IGNORECASE,
)
_DAILY_BETWEEN_SLICE_RE = re.compile(
    r"\bbetween\s+\$?\d[\d,.]*%?\s+and\s+\$?\d[\d,.]*%?\b",
    re.IGNORECASE,
)
_DAILY_ENTITY_STOPWORDS = frozenset(
    {
        "Will", "Does", "What", "When", "Where", "Which", "Who", "More", "Less",
        "Over", "Under", "Most", "Best", "First", "Last", "Next", "Year", "Month",
        "Week", "Game", "Season", "Open", "Tour", "Cup", "Bowl", "Team", "Market",
        "Synthetic", "Fun", "Sports", "Tech", "Culture", "Money", "Stars", "Odd",
        "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
        "January", "February", "March", "April", "June", "July", "August",
        "September", "October", "November", "December", "The", "This", "That",
    }
)
_DAILY_CITY_FRANCHISE_TOKENS = frozenset(
    {
        "new york", "los angeles", "chicago", "boston", "miami", "dallas", "houston",
        "philadelphia", "san francisco", "seattle", "denver", "atlanta", "detroit",
        "las vegas", "phoenix", "lakers", "dodgers", "yankees", "mets", "knicks",
        "celtics", "red sox", "patriots", "chiefs", "cowboys", "eagles", "warriors",
        "giants", "bears", "bulls", "cubs", "heat", "dolphins", "packers",
        "apple", "tesla", "nvidia", "netflix", "disney", "google", "amazon", "openai",
    }
)
_DAILY_PROPER_ENTITY_RE = re.compile(r"\b[A-Z][a-zA-Z]{2,}(?:\s+[A-Z][a-zA-Z]{2,})?\b")


# Which sport a claim belongs to. A league, a college game and a women's league of one sport are one
# world, so a pair of them needs a real link like any other pair.
_DAILY_SPORT_WORDS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (sport, re.compile(rf"\b(?:{words})\b", re.IGNORECASE))
    for sport, words in (
        ("baseball", r"world\s+series(?!\s+of)|mlb|baseball|home\s+runs?|cy\s+young|yankees|dodgers|ohtani"),
        ("hockey", r"stanley\s+cup|nhl|iihf|hockey"),
        (
            "basketball",
            r"w?nba|fiba|basketball|march\s+madness|lakers|celtics|lebron|wembanyama|jokic|curry",
        ),
        (
            "football",
            r"super\s+bowl|nfl|cfp|(?:college|pro|american)\s+football|heisman|touchdowns?|mahomes|chiefs|cowboys",
        ),
        ("soccer", r"soccer|fifa|uefa|mls|messi"),
        ("golf", r"golf|pga|ryder\s+cup"),
        ("tennis", r"tennis|atp|wta|wimbledon"),
        ("racing", r"formula\s+(?:1|one)|f1|nascar|indy\s+500|indycar|motogp"),
        ("fighting", r"ufc|mma|boxing"),
    )
)
# Words that several sports share. They never name a claim's sport, but they can hint at a clash.
_DAILY_SHARED_SPORT_WORDS: tuple[tuple[frozenset[str], re.Pattern[str]], ...] = tuple(
    (frozenset(sports), re.compile(rf"\b(?:{words})\b", re.IGNORECASE))
    for sports, words in (
        (("soccer",), r"world\s+cup|champions\s+league|premier\s+league"),
        (("football", "soccer"), r"(?<!college )(?<!pro )(?<!american )football"),
        (("basketball", "football"), r"ncaa"),
        (("basketball",), r"final\s+four"),
        (("golf", "tennis"), r"masters"),
        (("racing",), r"grand\s+prix"),
        (("olympics",), r"olympics?"),
    )
)
# The sport in a market's stored category, by the category or the part before its first "_".
_DAILY_SPORT_CATEGORIES: dict[str, str] = {
    **{sport: sport for sport, _ in _DAILY_SPORT_WORDS},
    "americanfootball": "football",
    "icehockey": "hockey",
    "motorsport": "racing",
    "mma": "fighting",
    "ufc": "fighting",
    "boxing": "fighting",
}
# Prizes every casual fan knows, beside the names in ``_DAILY_MARQUEE_HOOK_RE``.
_DAILY_MARQUEE_PRIZE_RE = re.compile(
    r"\b(?:nba|mlb|nfl|nhl|pro\s+(?:basketball|baseball|football|hockey))\s+"
    r"(?:champion(?:ship)?|title|finals?|mvp)\b|\b(?:wimbledon|heisman)\b",
    re.IGNORECASE,
)


def _is_household_claim(text_str: str) -> bool:
    """True when the words name something a casual fan knows without looking it up."""
    return bool(_DAILY_MARQUEE_HOOK_RE.search(text_str) or _DAILY_MARQUEE_PRIZE_RE.search(text_str))


def _daily_claim_sports(text_str: str, category: str) -> tuple[bool, frozenset[str]]:
    """Return whether a claim's sport is known, and every sport it could be about.

    The market's category or a word only one sport uses makes it known. "World Cup" alone doesn't:
    basketball, cricket and soccer each play one.
    """
    known = {sport for sport, pattern in _DAILY_SPORT_WORDS if pattern.search(text_str)}
    if stored := _DAILY_SPORT_CATEGORIES.get(sport_family_key(category.strip().casefold()) or ""):
        known.add(stored)
    hinted = (sports for sports, pattern in _DAILY_SHARED_SPORT_WORDS if pattern.search(text_str))
    return bool(known), frozenset(known).union(*hinted)


def is_two_worlds_pair(
    text_a: str,
    topic_a: str,
    text_b: str,
    topic_b: str,
    *,
    category_a: str = "",
    category_b: str = "",
) -> bool:
    """True for two household claims from different worlds: two sports, or two Daily topics.

    ``Dodgers win the World Series`` beside ``Spurs win the NBA championship``, or either beside
    ``OpenAI files for bankruptcy``. These need no shared test or story; every other pair does.
    Two claims about sport count only when both sports are known and can't be the same one,
    whatever topics their markets were filed under.
    """
    if not topic_a or not topic_b:
        return False
    if not (_is_household_claim(text_a) and _is_household_claim(text_b)):
        return False
    known_a, sports_a = _daily_claim_sports(text_a, category_a)
    known_b, sports_b = _daily_claim_sports(text_b, category_b)
    if (sports_a or topic_a == "Sports") and (sports_b or topic_b == "Sports"):
        return known_a and known_b and sports_a.isdisjoint(sports_b)
    return topic_a != topic_b


def _extract_outcome_pct(outcome: Mapping[str, Any]) -> Optional[float]:
    for key in ("pct", "rendered_percent"):
        raw = outcome.get(key)
        if raw is not None:
            try:
                val = float(raw)
                if 0.0 <= val <= 100.0:
                    return val
            except (TypeError, ValueError):
                # Non-numeric percentage field; continue checking remaining keys.
                pass
    for key in ("probability", "current_probability"):
        raw = outcome.get(key)
        if raw is not None:
            try:
                val = float(raw)
                if 0.0 <= val <= 1.0:
                    return val * 100.0
            except (TypeError, ValueError):
                # Non-numeric probability field; continue checking remaining keys.
                pass
    return None


def _top_outcome_for_candidate(outcomes: Sequence[Mapping[str, Any]]) -> tuple[str, Optional[float]]:
    best_name = ""
    best_pct: Optional[float] = None
    for o in outcomes:
        if not isinstance(o, Mapping):
            continue
        pct = _extract_outcome_pct(o)
        if pct is None:
            continue
        oname = str(o.get("outcome_name") or o.get("name") or "").strip()
        if best_pct is None or pct > best_pct:
            best_pct = pct
            best_name = oname
    return best_name, best_pct


def _extract_candidate_outcomes(cand: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw_outs = cand.get("outcomes")
    if isinstance(raw_outs, Sequence) and not isinstance(raw_outs, (str, bytes)):
        return [dict(o) for o in raw_outs if isinstance(o, Mapping)]
    compact = cand.get("o")
    out: list[dict[str, Any]] = []
    if isinstance(compact, Sequence) and not isinstance(compact, (str, bytes)):
        for entry in compact:
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                out.append({"outcome_name": str(entry[0]), "pct": entry[1]})
    return out


def score_daily_candidate_salience(
    name: str,
    outcomes: Sequence[Mapping[str, Any]],
    *,
    topic: str = "",
    is_fun_flagged: bool = False,
    market_metadata: Optional[Mapping[str, Any]] = None,
) -> float:
    """Pure, zero-LLM, strictly non-fresh cultural salience score for Daily candidate pooling.

    Rewards owner fun-flagged markets, guessable ``15 <= top_pct <= 85`` odds, and
    household marquee hooks. Penalizes ``>= 93`` / ``<= 7`` locks and dry
    ``"between X and Y"`` slices. Takes zero ``is_fresh`` or ``created_at`` input.
    """
    _ = topic  # reserved for future topic-calibrated scoring without freshness
    text_str = str(name or "").strip()
    score = 0.0
    if is_fun_flagged:
        score += 40.0

    _, top_pct = _top_outcome_for_candidate(outcomes)
    if top_pct is not None:
        if 15.0 <= top_pct <= 85.0:
            # Peak tension at 50%, smoothly rewarding guessable odds
            tension = 1.0 - (abs(top_pct - 50.0) / 35.0)
            score += 6.0 + 16.0 * max(0.0, tension)
        elif top_pct >= 93.0 or top_pct <= 7.0:
            score -= 20.0
        else:
            score -= 4.0

    if text_str:
        marquee_hits = len({m.group(0).casefold() for m in _DAILY_MARQUEE_HOOK_RE.finditer(text_str)})
        if marquee_hits == 1:
            score += 10.0
        elif marquee_hits >= 2:
            score += 14.0
        if _DAILY_BETWEEN_SLICE_RE.search(text_str):
            score -= 18.0
    from app.utils.live_taste_model import (
        is_live_taste_scoring_enabled,
        score_standalone_taste,
    )

    if is_live_taste_scoring_enabled():
        outcome_labels = tuple(
            str(o.get("outcome_name") or o.get("name") or "").strip()
            for o in outcomes
            if isinstance(o, Mapping)
            and str(o.get("outcome_name") or o.get("name") or "").strip()
        )
        taste = score_standalone_taste(text_str, topic, outcome_labels=outcome_labels)
        score += 36.0 * (taste - 0.50)
        if isinstance(market_metadata, Mapping):
            from app.utils.discover_llm_view import get_discover_llm_view

            profile = get_discover_llm_view(dict(market_metadata))
            if isinstance(profile, Mapping):
                score += 3.5 * (int(profile.get("salience_score") or 3) - 3)
                if profile.get("junk_flags"):
                    score -= 10.0
                if str(profile.get("audience_scope") or "").lower() in ("niche", "local"):
                    score -= 6.0
    return round(score, 4)


def _extract_entity_tokens(text_str: str) -> set[str]:
    out: set[str] = set()
    for m in _DAILY_PROPER_ENTITY_RE.finditer(text_str or ""):
        phrase = m.group(0).strip()
        if phrase in _DAILY_ENTITY_STOPWORDS:
            continue
        words = [w for w in phrase.split() if w not in _DAILY_ENTITY_STOPWORDS]
        if words:
            out.add(" ".join(words).casefold())
    return out


def _extract_city_franchise_tokens(text_str: str) -> set[str]:
    low = (text_str or "").casefold()
    found: set[str] = set()
    for tok in _DAILY_CITY_FRANCHISE_TOKENS:
        if re.search(rf"\b{re.escape(tok)}\b", low):
            found.add(tok)
    return found


# Ranks a pair from two worlds well above one that only shares a name or a city.
_TWO_WORLDS_BONUS = 40.0
# The faults that say "these two share no test or story", which a pair from two worlds needn't.
_PAIR_RELATION_FAULTS = frozenset({"pair_no_valid_relation", "G3:creative_link_missing"})


def _without_relation_faults(pair_faults: Sequence[str]) -> list[str]:
    return [f for f in pair_faults if f not in _PAIR_RELATION_FAULTS]


def suggest_daily_relational_versus_pairs(
    candidates: Sequence[Mapping[str, Any]],
    *,
    approved_pairs: Optional[frozenset[tuple[int, int]]] = None,
    min_spread_pts: int = 8,
    max_spread_pts: int = 30,
    max_pairs: int = 12,
    require_sheet_v3_relation: bool = False,
    market_details: Optional[Mapping[int, Mapping[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """Surface family-safe ``8–30 pt`` relational pairs for Daily ``easy`` step ``versus`` slots.

    Strictly enforces ``is_disallowed_daily_subject`` on every candidate and prioritizes
    ``approved_pairs`` from ``load_owner_great_pairings``, then pairs from two different worlds
    (``is_two_worlds_pair``), which need no shared test or story.
    """
    if max_pairs <= 0 or len(candidates) < 2:
        return []
    approved_set = approved_pairs or frozenset()

    usable: list[dict[str, Any]] = []
    for cand in candidates:
        if not isinstance(cand, Mapping):
            continue
        try:
            mid = int(cand["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if mid <= 0:
            continue
        title = str(cand.get("q") or cand.get("name") or "").strip()
        cat = str(cand.get("cat") or cand.get("category") or "").strip()
        if is_disallowed_daily_subject(title, category=cat):
            continue
        outs = _extract_candidate_outcomes(cand)
        # A yes-or-no market's claim is its "Yes", also when "No" is likelier.
        yes = [o for o in outs if str(o.get("outcome_name") or o.get("name") or "").strip().casefold() == "yes"]
        oname, top_pct = _top_outcome_for_candidate(yes or outs)
        if top_pct is None or not oname:
            continue
        topic = str(cand.get("t") or cand.get("topic") or "").strip()
        salience = score_daily_candidate_salience(
            title,
            outs,
            topic=topic,
            is_fun_flagged=bool(cand.get("is_fun_flagged") or cand.get("owner_great")),
        )
        usable.append(
            {
                "id": mid,
                "title": title,
                "topic": topic,
                "category": cat,
                "outcome_name": oname,
                "pct": int(round(top_pct)),
                "salience": salience,
                "entities": _extract_entity_tokens(title),
                "cities": _extract_city_franchise_tokens(title),
                "raw_cand": cand,
            }
        )

    from app.utils.live_taste_model import (
        is_live_taste_scoring_enabled,
        score_pair_taste,
    )

    taste_enabled = is_live_taste_scoring_enabled()
    _SYNERGY_BRIDGES = ("reciprocal_cross_mention", "same_subject_foil", "shared_city_bridge")

    suggestions: list[dict[str, Any]] = []
    seen_pairs: set[tuple[int, int]] = set()
    for i in range(len(usable)):
        a = usable[i]
        for j in range(i + 1, len(usable)):
            b = usable[j]
            if a["id"] == b["id"]:
                continue
            pair_key = (min(a["id"], b["id"]), max(a["id"], b["id"]))
            if pair_key in seen_pairs:
                continue
            spread = abs(a["pct"] - b["pct"])
            if spread < min_spread_pts or spread > max_spread_pts:
                continue

            pt: Optional[dict[str, Any]] = None
            if taste_enabled:
                pt = score_pair_taste(
                    {"title": a["title"], "category": a["topic"]},
                    {"title": b["title"], "category": b["topic"]},
                )

            is_approved = pair_key in approved_set
            shared_entities = sorted(a["entities"] & b["entities"])
            shared_cities = sorted(a["cities"] & b["cities"])
            two_worlds = is_two_worlds_pair(
                a["title"], a["topic"], b["title"], b["topic"], category_a=a["category"], category_b=b["category"]
            )

            if is_approved:
                bridge_kind = "owner_approved"
                bridge_bonus = 100.0
                shared_tokens = shared_entities or shared_cities
            elif shared_entities:
                bridge_kind = "same_entity"
                bridge_bonus = 24.0
                shared_tokens = shared_entities
            elif shared_cities:
                bridge_kind = "city_or_franchise"
                bridge_bonus = 18.0
                shared_tokens = shared_cities
            elif two_worlds:
                bridge_kind = "cross_topic_marquee"
                bridge_bonus = 12.0
                shared_tokens = []
            elif pt is not None:
                matched_synergy = next(
                    (r for r in pt.get("synergy_reasons", ()) if r in _SYNERGY_BRIDGES),
                    None,
                )
                if matched_synergy is None:
                    continue
                bridge_kind = matched_synergy
                bridge_bonus = 22.0
                shared_tokens = []
            else:
                continue

            relation_bonus = 0.0
            if require_sheet_v3_relation and not is_approved:
                probe_label_a = re.sub(r"^(?:will|does|do|is|are|can)\s+", "", a["title"], flags=re.IGNORECASE).strip()
                probe_label_b = re.sub(r"^(?:will|does|do|is|are|can)\s+", "", b["title"], flags=re.IGNORECASE).strip()
                probe_template = {
                    "kind": "versus",
                    "prompt": "Which is more likely?",
                    "short": f"{probe_label_a[:45]} vs {probe_label_b[:45]}",
                    "context": "",
                    "options": [
                        {
                            "market_id": a["id"],
                            "outcome_name": a["outcome_name"],
                            "label": probe_label_a,
                            "short": probe_label_a[:40],
                        },
                        {
                            "market_id": b["id"],
                            "outcome_name": b["outcome_name"],
                            "label": probe_label_b,
                            "short": probe_label_b[:40],
                        },
                    ],
                }
                probe_details: dict[int, Mapping[str, Any]] = {}
                for item in (a, b):
                    detail = market_details.get(item["id"]) if isinstance(market_details, Mapping) else None
                    if isinstance(detail, Mapping):
                        probe_details[item["id"]] = detail
                    else:
                        raw_cand = item["raw_cand"]
                        probe_details[item["id"]] = {
                            "id": item["id"],
                            "name": item["title"],
                            "description": str(raw_cand.get("desc") or ""),
                            "rules": str(raw_cand.get("rules") or ""),
                        }
                group_id, pair_faults = validate_sheet_v3_pair_card(
                    probe_template,
                    market_details=probe_details,
                    approved_pairs=None,
                    enforce_relation_classification=True,
                )
                if two_worlds:
                    pair_faults = _without_relation_faults(pair_faults)
                elif group_id is None:
                    continue
                hard_faults = [f for f in pair_faults if not f.startswith("R01:")]
                if hard_faults:
                    continue
                if not pair_faults:
                    relation_bonus = 4.0

            seen_pairs.add(pair_key)
            # Favor crisp ~18pt spread inside 8..30 window
            spread_bonus = max(0.0, 6.0 - 0.3 * abs(spread - 18.0))
            pair_score = bridge_bonus + relation_bonus + spread_bonus + 0.5 * (a["salience"] + b["salience"])
            if two_worlds:
                pair_score += _TWO_WORLDS_BONUS
            if pt is not None:
                pair_score += 28.0 * (float(pt["score"]) - 0.50)
            pair_score = round(pair_score, 4)
            suggestions.append(
                {
                    "pair_key": pair_key,
                    "left_market_id": a["id"],
                    "right_market_id": b["id"],
                    "left_outcome": a["outcome_name"],
                    "right_outcome": b["outcome_name"],
                    "left_pct": a["pct"],
                    "right_pct": b["pct"],
                    "spread_pts": spread,
                    "bridge_kind": bridge_kind,
                    "shared_tokens": shared_tokens,
                    "owner_approved": is_approved,
                    "two_worlds": two_worlds,
                    "score": pair_score,
                }
            )

    suggestions.sort(
        key=lambda row: (
            0 if row["owner_approved"] else 1,
            -row["score"],
            row["pair_key"][0],
            row["pair_key"][1],
        )
    )
    # A few famous names make many two-worlds pairs: keep a third of the list for the other kinds.
    room = max_pairs - max_pairs // 3
    kept: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    for row in suggestions:
        if row["two_worlds"] and not row["owner_approved"]:
            if room <= 0:
                held.append(row)
                continue
            room -= 1
        kept.append(row)
    return (kept[:max_pairs] + held)[:max_pairs]


def _is_year_or_season_span(lo_raw: str, hi_raw: str) -> bool:
    if "." in lo_raw or "." in hi_raw or "," in lo_raw or "," in hi_raw:
        return False
    try:
        lo_num = int(lo_raw)
        hi_num = int(hi_raw)
    except ValueError:
        return False
    if 1990 <= lo_num <= 2099:
        if hi_num == lo_num + 1:
            return True
        if 0 <= hi_num <= 99 and hi_num == (lo_num % 100) + 1:
            return True
    return False


def _is_numeric_middle_bracket(text: str) -> bool:
    """Return True when `text` names a closed numeric count bracket (never a threshold or season span)."""
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        return False
    if _THRESHOLD_MARKER_RE.search(cleaned):
        return False
    for match in _NUMERIC_RANGE_RE.finditer(cleaned):
        lo_raw = match.group(1) or match.group(3) or ""
        hi_raw = match.group(2) or match.group(4) or ""
        if _is_year_or_season_span(lo_raw, hi_raw):
            continue
        return True
    return False


def _is_top_of_rank_list_bucket(
    text: str,
    *,
    market_name: str,
    outcome_names: Sequence[str],
) -> bool:
    """Return True when `text` is the #1-anchored top bucket (`Rank 1 to 2`, `#1-#5`, etc.)."""
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        return False
    if any(re.search(r"(?<!\d)0(?!\d)", n) for n in outcome_names):
        return False
    m = _NUMERIC_RANGE_RE.search(cleaned)
    if not m:
        return False
    lo_raw = (m.group(1) or m.group(3) or "").replace(",", "")
    if lo_raw != "1":
        return False
    return bool(
        re.search(
            r"\b(?:rank|ranks|ranking|rankings|spot|spots|place|places|seed|seeds|position|positions|top)\b",
            cleaned,
            re.I,
        )
    )


def _is_ladder_slice_claim(detail: Mapping[str, Any], outcome_name: str) -> bool:
    """Return True when `(detail, outcome_name)` targets a single middle bracket of a count ladder (#15015)."""
    oname = str(outcome_name or "").strip()
    if not oname:
        return False
    if _THRESHOLD_MARKER_RE.search(oname):
        return False
    market_name = str(detail.get("name") or "").strip()
    if oname.casefold() in _YES_NO_OUTCOMES:
        return _is_numeric_middle_bracket(market_name)
    if not _is_numeric_middle_bracket(oname):
        return False

    outcome_names = [
        str(row.get("name") or "").strip()
        for row in (detail.get("outcomes") or ())
        if isinstance(row, Mapping) and row.get("name")
    ]
    if _is_top_of_rank_list_bucket(
        oname, market_name=market_name, outcome_names=outcome_names
    ):
        return False
    if not outcome_names:
        return True
    bracket_count = sum(1 for n in outcome_names if _is_numeric_middle_bracket(n))
    threshold_count = sum(1 for n in outcome_names if _THRESHOLD_MARKER_RE.search(n))
    return (
        bracket_count >= 2
        or (bracket_count >= 1 and threshold_count >= 1)
        or _is_numeric_middle_bracket(market_name)
    )


def validate_roast_line(line: str, *, prompt: str = "", short: str = "") -> Optional[str]:
    """Validate exact mechanical `roastHigh`/`roastLow` invariants (specificity judged by second look)."""
    cleaned = str(line or "").strip()
    if not cleaned:
        return "roast_empty"
    if len(cleaned) > LONGEST_LINE:
        return "roast_too_long"
    if "{n}" not in cleaned and "{g}" not in cleaned:
        return "roast_missing_placeholder"
    if _ENDS_ON_WORLD_RE.search(cleaned):
        return "roast_ends_on_world_says"
    if has_banned_reader_language(cleaned):
        return "roast_banned_language"
    return None


def _all_card_strings(template: Mapping[str, Any]) -> list[str]:
    texts = [
        str(template.get("prompt") or ""),
        str(template.get("short") or ""),
        str(template.get("context") or ""),
        str(template.get("sub") or ""),
        str(template.get("roastHigh") or ""),
        str(template.get("roastLow") or ""),
        str(template.get("emoji") or ""),
    ]
    extras = template.get("extras")
    if isinstance(extras, (list, tuple)):
        texts.extend(str(extra) for extra in extras if extra)
    for opt in template.get("options") or ():
        if isinstance(opt, Mapping):
            texts.append(str(opt.get("label") or ""))
            texts.append(str(opt.get("short") or ""))
            texts.append(str(opt.get("emoji") or ""))
    return [t for t in texts if t]


_MONTH_TOKEN_TO_NUM: dict[str, int] = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}
_FULL_AND_ABBR_MONTH_RE = re.compile(
    r"\b(?:january|jan|february|feb|march|mar|april|apr|june|jun|july|jul|"
    r"august|aug|september|sept|sep|october|oct|november|nov|december|dec)\b",
    re.IGNORECASE,
)
_MONTH_DAY_RE = re.compile(
    r"\b(january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|"
    r"august|aug|september|sept|sep|october|oct|november|nov|december|dec)\.?\s+(\d{1,2})\b",
    re.IGNORECASE,
)
_YEAR_MENTION_RE = re.compile(r"\b(20\d{2})\b")


def _extract_mentioned_months_and_years(text: str) -> tuple[set[int], set[int]]:
    src = str(text or "")
    months: set[int] = set()
    for match in _FULL_AND_ABBR_MONTH_RE.findall(src):
        num = _MONTH_TOKEN_TO_NUM.get(match.casefold())
        if num:
            months.add(num)
    if re.search(r"\bMay\b", src) or re.search(
        r"\b(?:by|in|on|before|after|until|through|during|end\s+of|month\s+of)\s+may\b",
        src,
        re.IGNORECASE,
    ):
        months.add(5)
    years = {int(y) for y in _YEAR_MENTION_RE.findall(src)}
    return months, years


def _extract_mentioned_month_days(text: str) -> dict[int, set[int]]:
    """Return `{month_num: {day_num, ...}}` for explicit `<Month> <day>` mentions."""
    out: dict[int, set[int]] = {}
    for m_tok, day_tok in _MONTH_DAY_RE.findall(str(text or "")):
        m_num = 5 if m_tok.casefold() == "may" else _MONTH_TOKEN_TO_NUM.get(m_tok.casefold())
        try:
            d_num = int(day_tok)
        except ValueError:
            continue
        if m_num and 1 <= d_num <= 31:
            out.setdefault(m_num, set()).add(d_num)
    return out


def _market_supported_dates(
    detail: Mapping[str, Any], *, outcome_name: str = ""
) -> tuple[set[int], set[int], set[tuple[int, int]], Optional[date]]:
    """Collect supported months, years, `(month, day)` deadlines, and resolution date."""
    meta = detail.get("market_metadata")
    text_blobs: list[str] = [
        str(detail.get("name") or ""),
        str(detail.get("description") or ""),
        _extract_market_rules_text(detail),
        str(detail.get("group_title") or ""),
        str(outcome_name or ""),
    ]
    if isinstance(meta, Mapping):
        for k in ("event_title", "title", "subtitle"):
            if meta.get(k):
                text_blobs.append(str(meta[k]))
    combined_market_text = " ".join(b for b in text_blobs if b)
    supported_months, supported_years = _extract_mentioned_months_and_years(combined_market_text)
    market_month_days = _extract_mentioned_month_days(combined_market_text)
    supported_month_days: set[tuple[int, int]] = {
        (m, d) for m, ds in market_month_days.items() for d in ds
    }

    end_d = _market_end_date(detail)
    if end_d is not None:
        supported_months.add(end_d.month)
        supported_years.add(end_d.year)
        supported_month_days.add((end_d.month, end_d.day))
        # Midnight UTC/next-day resolution (e.g. "by June 30, 2027" vs resolution_date 2027-07-01)
        prev_d = end_d - timedelta(days=1)
        supported_months.add(prev_d.month)
        supported_years.add(prev_d.year)
        supported_month_days.add((prev_d.month, prev_d.day))
    return supported_months, supported_years, supported_month_days, end_d


def _market_end_date(detail: Mapping[str, Any]) -> Optional[date]:
    raw = detail.get("resolution_date") or detail.get("end_date")
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc).date() if raw.tzinfo else raw.date()
    if isinstance(raw, date):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        try:
            if len(s) == 10:
                return date.fromisoformat(s)
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            return dt.astimezone(timezone.utc).date() if dt.tzinfo else dt.date()
        except ValueError:
            return None
    return None


def _distinctive_words(text: str) -> set[str]:
    words: set[str] = set()
    for tok in re.findall(r"[A-Za-z0-9]+", str(text or "")):
        low = tok.casefold()
        if low in _STOP_WORDS or low in {"will", "yes", "no", "the", "and", "for", "with"}:
            continue
        if len(low) >= 3 or tok.isupper():
            words.add(low)
    return words


_COUNT_OR_THRESHOLD_OUTCOME_RE = re.compile(
    r"^\s*(?:[<>≤≥]?\s*\d+(?:\.\d+)?\s*\+?|\d+(?:\.\d+)?\s*(?:\+|or\s+(?:more|higher|greater|less|fewer|lower)|to\s+\d+|-\s*\d+)|(?:rank|top|place|seed|spot)s?\s+\d+(?:\.\d+)?(?:\s*(?:to|-)\s*\d+)?)\b",
    re.IGNORECASE,
)
_SIBILANT_ES_RE = re.compile(r"(?:ch|sh|x|z|ss|o)es$")


def _fold_plural_variants(words: set[str]) -> set[str]:
    """Return `words` plus singular, common verb-inflection stems, and shorthand equivalents for grounding."""
    folded = set(words)
    for w in words:
        if len(w) <= 3 or w.endswith(("ss", "us", "is")):
            continue
        if _SIBILANT_ES_RE.search(w):
            folded.add(w[:-2])
        elif w.endswith("s"):
            folded.add(w[:-1])
        if len(w) >= 5 and w.endswith("ies"):
            folded.add(w[:-3] + "y")
        if len(w) >= 5 and w.endswith("ied"):
            folded.add(w[:-3] + "y")
        if len(w) >= 5 and w.endswith("ed"):
            folded.add(w[:-2])
            folded.add(w[:-1])
        if len(w) >= 6 and w.endswith("ing"):
            folded.add(w[:-3])
            folded.add(w[:-3] + "e")
        if w == "advertisement":
            folded.add("ad")
        elif w == "ad":
            folded.add("advertisement")
        elif w == "audioclip":
            folded.update(("audio", "clip"))
    return folded


_YES_RESOLUTION_CLAUSE_RE = re.compile(
    r'(?:resolves?|will\s+resolve)\s+(?:to\s+)?["“\']?yes["”\']?\s+(?:if|when)\s+'
    r'(.+?)(?=(?:(?<!\b(?:No|Dr|Mr|Ms|St))\.(?=\s+(?:[A-Z]|$)|$)|[;\n]|$))',
    re.IGNORECASE,
)
_YES_CLAUSE_SOURCE_LEAD_RE = re.compile(
    r"^\s*(?:according\s+to|as\s+reported\s+by|reported\s+by|per)\s+[^,]+,\s*",
    re.IGNORECASE,
)
_YES_CLAUSE_TRAILING_CUT_RE = re.compile(
    r"\b(?:resolves?\s+(?:to\s+)?[\"“']?no[\"”']?|otherwise|according\s+to|as\s+reported\s+by|per\s+|source\s*:)",
    re.IGNORECASE,
)
_YES_CLAUSE_PREDICATE_RE = re.compile(
    r"\b(?:is|are|was|were|be|will|shall|would|could|should|has|have|had|does|do|"
    r"wins|win|won|loses|lose|lost|defeats|defeat|beats|beat|advances|advance|"
    r"reaches|reach|qualifies|qualify|finishes|finish|places|place|"
    r"announces|announce|signs|sign|releases|release|launches|launch|publishes|publish|"
    r"hits|hit|scores|score|breaks|break|tops|top|leads|lead|claims|claim|"
    r"captures|capture|secures|secure|takes|take|makes|make|gets|get|becomes|become|"
    r"completes|complete|passes|pass|opens|open|closes|close|plays|play|starts|start|"
    r"enters|enter|joins|join|leaves|leave|retires|retire|cuts|cut|raises|raise|"
    r"hikes|hike|holds|hold|exceeds|exceed|reports|report|confirms|confirm|"
    r"outpaces|outpace|surpasses|surpass|eclipses|eclipse|overtakes|overtake|"
    r"upsets|upset|eliminates|eliminate|edges|edge|earns|earn|receives|receive|"
    r"retains|retain|keeps|keep|attains|attain|acquires|acquire|posts|post|"
    r"records|record|matches|match|bests|best|dethrones|dethrone|unseats|unseat)\b",
    re.IGNORECASE,
)
_YES_CLAUSE_MULTISIDE_RE = re.compile(
    r"\bvs\.?\b|\bversus\b|\s/\s|\s[–—]\s|\bor\b",
    re.IGNORECASE,
)
_YES_CLAUSE_NEGATION_OR_EXCLUSION_RE = re.compile(
    r"\b(?:not|no(?!\.\s*\d)|neither|nor|other\s+than|except|excluding|besides|fails?\s+to|unable\s+to|"
    r"loses?|lost|falls?\s+to|behind|misses?|missed|forfeits?|forfeited|withdraws?|withdrew|"
    r"defaults?|defaulted|never|without|unless|doesn['’]t|don['’]t|won['’]t|cannot|can['’]t)\b",
    re.IGNORECASE,
)
_YES_CLAUSE_POSSESSIVE_ROLE_RE = re.compile(
    r"(?:'s|’s|’)\s+[a-z]",
)
_YES_CLAUSE_NAME_PARTICLE_PATTERN = r"(?:of|the|de|van|von|la|el)"
_BARE_MONTH_NAME_CONTINUATION_RE = re.compile(
    rf"^\s+(?:{_YES_CLAUSE_NAME_PARTICLE_PATTERN}\s+)?[A-Z]",
)
_YES_CLAUSE_JOINT_SUBJECT_RE = re.compile(
    r"\b(?:and|both)\b|&",
    re.IGNORECASE,
)
_YES_CLAUSE_EVENT_OR_GENERIC_NOUNS: frozenset[str] = frozenset(
    {
        "cup",
        "open",
        "awards",
        "award",
        "prize",
        "prizes",
        "trophy",
        "championship",
        "championships",
        "final",
        "finals",
        "semifinal",
        "semifinals",
        "quarterfinal",
        "quarterfinals",
        "tournament",
        "series",
        "league",
        "tour",
        "ceremony",
        "festival",
        "season",
        "match",
        "matchup",
        "game",
        "derby",
        "classic",
        "bowl",
        "masters",
        "slam",
        "duel",
        "contest",
        "event",
        "market",
        "contract",
        "source",
        "official",
        "winner",
        "champion",
        "title",
        "outcome",
        "question",
    }
)


_YES_CLAUSE_CARD_AUX_WORDS: frozenset[str] = frozenset(
    {
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "will",
        "shall",
        "would",
        "could",
        "should",
        "has",
        "have",
        "had",
        "does",
        "do",
        "did",
        "can",
        "may",
        "might",
        "must",
        "also",
        "both",
        "still",
        "already",
    }
)
_YES_CLAUSE_AUX_OR_PREP_WORDS: frozenset[str] = _YES_CLAUSE_CARD_AUX_WORDS | frozenset(
    {
        "get",
        "gets",
        "got",
        "ever",
        "officially",
        "formally",
        "jointly",
        "each",
    }
)
_YES_CLAUSE_PREDICATE_FILLERS: frozenset[str] = _YES_CLAUSE_AUX_OR_PREP_WORDS | frozenset(
    {
        "a",
        "an",
        "the",
        "of",
        "in",
        "on",
        "at",
        "by",
        "for",
        "to",
        "from",
        "with",
        "into",
        "onto",
        "until",
        "through",
        "during",
        "prior",
        "than",
        "that",
        "this",
        "it",
    }
)
_YES_CLAUSE_DATE_SPAN_RE = re.compile(
    r"(?:\b(?:(?:on\s+or\s+)?(?:before|after|by|until|prior\s+to|in|on))\s+)?"
    r"(?:the\s+end\s+of\s+)?"
    r"(?:\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:\s*,?\s*20\d{2})?|"
    r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|"
    r"may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"(?:\s*,?\s*20\d{2})?|\b20\d{2}\b)",
    re.IGNORECASE,
)
_YES_CLAUSE_ORDINAL_EQUIVS: dict[str, frozenset[str]] = {
    "first": frozenset({"first", "1st"}),
    "1st": frozenset({"first", "1st"}),
    "second": frozenset({"second", "2nd"}),
    "2nd": frozenset({"second", "2nd"}),
    "third": frozenset({"third", "3rd"}),
    "3rd": frozenset({"third", "3rd"}),
    "fourth": frozenset({"fourth", "4th"}),
    "4th": frozenset({"fourth", "4th"}),
    "fifth": frozenset({"fifth", "5th"}),
    "5th": frozenset({"fifth", "5th"}),
    "sixth": frozenset({"sixth", "6th"}),
    "6th": frozenset({"sixth", "6th"}),
    "seventh": frozenset({"seventh", "7th"}),
    "7th": frozenset({"seventh", "7th"}),
    "eighth": frozenset({"eighth", "8th"}),
    "8th": frozenset({"eighth", "8th"}),
    "ninth": frozenset({"ninth", "9th"}),
    "9th": frozenset({"ninth", "9th"}),
    "tenth": frozenset({"tenth", "10th"}),
    "10th": frozenset({"tenth", "10th"}),
}


def _yes_clause_pred_signature(
    predicate_span: str,
    *,
    aux_words: frozenset[str],
) -> Optional[tuple[str, tuple[frozenset[str], ...]]]:
    """Return `(main_verb, content_alt_sets)` for a predicate string after stripping calendar dates."""
    pred_no_dates = _YES_CLAUSE_DATE_SPAN_RE.sub(" ", predicate_span.strip())
    pred_no_dates = re.sub(r"\bno\.\s*(?=\d)", " ", pred_no_dates, flags=re.IGNORECASE)
    if not pred_no_dates.strip():
        return None
    main_verb = ""
    for w_m in re.finditer(r"\b([A-Za-z]+)\b", pred_no_dates):
        tok = w_m.group(1).casefold()
        if tok in aux_words:
            continue
        main_verb = tok
        break
    if not main_verb:
        return None

    content_sets: list[frozenset[str]] = []
    seen_sets: set[frozenset[str]] = set()
    for tok_m in re.finditer(r"\b([A-Za-z0-9]+)\b", pred_no_dates):
        tok_low = tok_m.group(1).casefold()
        if tok_low in _YES_CLAUSE_PREDICATE_FILLERS:
            continue
        if tok_low in _YES_CLAUSE_ORDINAL_EQUIVS:
            alts = _YES_CLAUSE_ORDINAL_EQUIVS[tok_low]
        else:
            alts = frozenset(_fold_plural_variants({tok_low}))
        if alts not in seen_sets:
            seen_sets.add(alts)
            content_sets.append(alts)
    return (main_verb, tuple(content_sets))


def _extract_yes_clause_grounding_clauses(
    detail: Mapping[str, Any],
) -> list[tuple[tuple[tuple[str, ...], ...], str, tuple[frozenset[str], ...]]]:
    """Extract `(ordered_subject_groups, main_verb, content_alt_sets)` from 'Resolves Yes if ...' clauses."""
    if not isinstance(detail, Mapping):
        return []
    meta = detail.get("market_metadata")
    blobs: list[str] = [
        _extract_market_rules_text(detail),
        str(detail.get("description") or "").strip(),
    ]
    if isinstance(meta, Mapping) and meta.get("description"):
        blobs.append(str(meta["description"]).strip())

    extracted: list[tuple[tuple[tuple[str, ...], ...], str, tuple[frozenset[str], ...]]] = []
    seen: set[tuple[tuple[tuple[str, ...], ...], str, tuple[frozenset[str], ...]]] = set()
    for blob in blobs:
        if not blob:
            continue
        for match in _YES_RESOLUTION_CLAUSE_RE.finditer(blob):
            clause = re.sub(r"\([^)]*\)", " ", match.group(1))
            clause = _YES_CLAUSE_SOURCE_LEAD_RE.sub("", clause)
            clause = _YES_CLAUSE_TRAILING_CUT_RE.split(clause, maxsplit=1)[0]
            if _YES_CLAUSE_NEGATION_OR_EXCLUSION_RE.search(clause):
                continue
            pred_m = _YES_CLAUSE_PREDICATE_RE.search(clause)
            pred_start = pred_m.start() if pred_m else len(clause)
            subj_span = clause[:pred_start].strip()
            if (
                not subj_span
                or _YES_CLAUSE_MULTISIDE_RE.search(subj_span)
                or _YES_CLAUSE_POSSESSIVE_ROLE_RE.search(subj_span)
            ):
                continue
            is_joint = bool(_YES_CLAUSE_JOINT_SUBJECT_RE.search(subj_span))
            if not is_joint:
                lead_m = re.match(
                    rf"^(?:the|an|a)?\s*([A-Z][A-Za-z'’.-]+(?:\s+(?:{_YES_CLAUSE_NAME_PARTICLE_PATTERN}\s+)?[A-Z][A-Za-z'’.-]+)*)\b(?:\s+([a-z][a-z'’-]*))?",
                    subj_span,
                )
                if lead_m and lead_m.group(2) and lead_m.group(2) not in {"of", "the", "for", "by", "from", "in", "on", "at"}:
                    pred_start = min(pred_start, lead_m.start(2))
                    subj_span = subj_span[: lead_m.end(1)]
            pred_sig = _yes_clause_pred_signature(clause[pred_start:], aux_words=_YES_CLAUSE_AUX_OR_PREP_WORDS)
            if pred_sig is None:
                continue
            clause_verb, clause_content = pred_sig

            clause_subj_tuples: list[tuple[str, ...]] = []
            for cand_m in re.finditer(
                rf"\b[A-Z][A-Za-z'’.-]+(?:\s+(?:{_YES_CLAUSE_NAME_PARTICLE_PATTERN}\s+)?[A-Z][A-Za-z'’.-]+)*\b",
                subj_span,
            ):
                phrase = cand_m.group(0).strip()
                phrase = re.sub(r"^(?:The|An|A)\s+", "", phrase)
                words = _distinctive_words(phrase)
                if not words or (words & _YES_CLAUSE_EVENT_OR_GENERIC_NOUNS):
                    continue
                ordered_toks = tuple(t.casefold() for t in re.findall(r"[A-Za-z0-9]+", phrase))
                if ordered_toks:
                    clause_subj_tuples.append(ordered_toks)
            if is_joint:
                if len(clause_subj_tuples) < 2:
                    continue
                subj_candidates = [tuple(clause_subj_tuples)]
            else:
                subj_candidates = [(st,) for st in clause_subj_tuples]
            for subj_tuple in subj_candidates:
                entry = (subj_tuple, clause_verb, clause_content)
                if entry not in seen:
                    seen.add(entry)
                    extracted.append(entry)
    return extracted


def _card_predicate_after_subject(
    text: str,
    subj_groups: tuple[tuple[str, ...], ...],
) -> Optional[str]:
    """Return the trailing predicate if `text` starts directly with the ordered Yes-clause subject."""
    if len(subj_groups) == 1:
        g_pat = r"\s+".join(re.escape(t) for t in subj_groups[0])
        subj_pat = rf"^\s*(?:will\s+)?(?:the\s+|an?\s+)?{g_pat}\b(?:\s+(?P<pred>.+))?$"
    elif len(subj_groups) == 2:
        g0 = r"\s+".join(re.escape(t) for t in subj_groups[0])
        g1 = r"\s+".join(re.escape(t) for t in subj_groups[1])
        subj_pat = (
            rf"^\s*(?:will\s+)?(?:the\s+|an?\s+)?"
            rf"(?:{g0}\s+(?:and|&)\s+{g1}|{g1}\s+(?:and|&)\s+{g0})"
            rf"\b(?:\s+(?:both\s+)?(?P<pred>.+))?$"
        )
    else:
        return None
    m = re.match(subj_pat, str(text or "").strip(), re.IGNORECASE)
    if not m:
        return None
    pred = (m.group("pred") or "").strip()
    return pred or None


def _yes_clause_matches_card(
    candidate_texts: Sequence[str],
    clauses: Sequence[tuple[tuple[tuple[str, ...], ...], str, tuple[frozenset[str], ...]]],
) -> bool:
    texts = [str(t or "").strip() for t in candidate_texts if str(t or "").strip()]
    if not texts:
        return False
    for subj_groups, clause_verb, clause_content in clauses:
        all_ok = True
        for txt in texts:
            pred = _card_predicate_after_subject(txt, subj_groups)
            if pred is None:
                all_ok = False
                break
            sig = _yes_clause_pred_signature(pred, aux_words=_YES_CLAUSE_CARD_AUX_WORDS)
            if sig is None:
                all_ok = False
                break
            c_verb, c_content = sig
            if not (_fold_plural_variants({c_verb}) & _fold_plural_variants({clause_verb})):
                all_ok = False
                break
            if not (
                all(any(ca & ta for ta in c_content) for ca in clause_content)
                and all(any(ta & ca for ca in clause_content) for ta in c_content)
            ):
                all_ok = False
                break
        if all_ok:
            return True
    return False


def _is_count_or_threshold_outcome(outcome_name: str) -> bool:
    return bool(_THRESHOLD_MARKER_RE.search(outcome_name) or _COUNT_OR_THRESHOLD_OUTCOME_RE.search(outcome_name))


def _text_grounds_target(
    text: str,
    *,
    outcome_name: str,
    market_name: str,
    market_detail: Optional[Mapping[str, Any]] = None,
    candidate_texts: Sequence[str] = (),
) -> bool:
    low_text = str(text or "").casefold()
    oname = str(outcome_name or "").strip()
    if not oname:
        return False
    is_yes_no = oname.casefold() in _YES_NO_OUTCOMES
    text_words = _fold_plural_variants(set(re.findall(r"[a-z0-9]+", low_text)))
    if not is_yes_no and not _is_count_or_threshold_outcome(oname):
        out_words = _fold_plural_variants(_distinctive_words(oname))
        if out_words:
            return any(w in text_words for w in out_words)
        return oname.casefold() in low_text

    # Binary Yes/No and count/threshold outcomes: ground against market words (+ count noun if any).
    target_words = _distinctive_words(market_name)
    if not is_yes_no:
        target_words = target_words | _distinctive_words(oname)
    target_words = _fold_plural_variants(target_words)
    yes_candidates = candidate_texts if candidate_texts else (text,)
    if target_words:
        if any(w in text_words for w in target_words):
            return True
        if is_yes_no and market_detail is not None:
            clauses = _extract_yes_clause_grounding_clauses(market_detail)
            if clauses and _yes_clause_matches_card(yes_candidates, clauses):
                return True
        return False
    if is_yes_no and market_detail is not None:
        clauses = _extract_yes_clause_grounding_clauses(market_detail)
        if clauses:
            return _yes_clause_matches_card(yes_candidates, clauses)
    return True


_MONTH_TOKEN_PATTERN = (
    r"(?:january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|"
    r"august|aug|september|sept|sep|october|oct|november|nov|december|dec)"
)
_DIR_BEFORE_PATTERN = r"(?:on\s+or\s+before|before|prior\s+to|no\s+later\s+than|by|until|through)"
_DIR_AFTER_PATTERN = r"(?:on\s+or\s+after|after|since|starting(?:\s+on)?|beginning(?:\s+on)?|from)"
_BOUNDED_MONTH_DATE_RE = re.compile(
    rf"\b(?P<dir>{_DIR_AFTER_PATTERN}|{_DIR_BEFORE_PATTERN})\s+"
    rf"(?:(?P<end_of>the\s+end\s+of)\s+)?"
    rf"(?:(?P<day_first>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?)?"
    rf"(?P<month>{_MONTH_TOKEN_PATTERN})\.?"
    rf"(?:\s+(?P<day_second>\d{{1,2}})(?:st|nd|rd|th)?)?"
    rf"(?:,?\s+(?P<year>20\d{{2}}))?\b",
    re.IGNORECASE,
)
_BOUNDED_YEAR_ONLY_RE = re.compile(
    rf"\b(?P<dir>{_DIR_AFTER_PATTERN}|{_DIR_BEFORE_PATTERN})\s+"
    rf"(?:(?P<end_of>the\s+end\s+of)\s+|the\s+start\s+of\s+)?"
    rf"(?P<year>20\d{{2}})\b",
    re.IGNORECASE,
)
_STRICT_BEFORE_YEAR_RE = re.compile(
    r"\b(?:before|prior\s+to)\s+(?:the\s+start\s+of\s+)?(20\d{2})\b",
    re.IGNORECASE,
)
_END_OF_YEAR_BOUND_RE = re.compile(
    r"\b(?:by|before|until|through|at)\s+the\s+end\s+of\s+(20\d{2})\b",
    re.IGNORECASE,
)


def _strip_resolves_no_sentences(text: str) -> str:
    return re.sub(
        r'\bresolves?\s+(?:to\s+)?["“\']?no["”\']?\s+(?:if|when)\b[^.;\n]*[.;\n]?',
        " ",
        str(text or ""),
        flags=re.IGNORECASE,
    )


def _direction_label(raw_dir: str) -> str:
    low = " ".join(raw_dir.casefold().split())
    if low.startswith(("on or after", "after", "since", "starting", "beginning", "from")):
        return "after"
    return "before"


def _extract_bounded_date_anchors(
    text: str,
) -> tuple[list[tuple[str, int, Optional[int], Optional[int], bool]], list[tuple[str, int, bool]]]:
    """Return month-level `(dir, month, day, year, end_of)` and year-only `(dir, year, end_of)` bounds."""
    src = str(text or "")
    month_bounds: list[tuple[str, int, Optional[int], Optional[int], bool]] = []
    consumed_spans: list[tuple[int, int]] = []
    for m in _BOUNDED_MONTH_DATE_RE.finditer(src):
        m_tok = m.group("month").casefold()
        day_str = m.group("day_first") or m.group("day_second")
        day_num = int(day_str) if day_str and 1 <= int(day_str) <= 31 else None
        yr_num = int(m.group("year")) if m.group("year") else None
        if day_num is None and yr_num is None:
            if m_tok == "may" and m.group("month") != "May" and not re.search(
                r"\b(?:month|end)\s+of\s+may\b", m.group(0), re.I
            ):
                continue
            if _BARE_MONTH_NAME_CONTINUATION_RE.match(src[m.end() :]):
                continue
        m_num = 5 if m_tok == "may" else _MONTH_TOKEN_TO_NUM.get(m_tok)
        if not m_num:
            continue
        month_bounds.append(
            (_direction_label(m.group("dir")), m_num, day_num, yr_num, bool(m.group("end_of")))
        )
        consumed_spans.append((m.start(), m.end()))

    year_bounds: list[tuple[str, int, bool]] = []
    for m in _BOUNDED_YEAR_ONLY_RE.finditer(src):
        if any(s <= m.start() and m.end() <= e for s, e in consumed_spans):
            continue
        year_bounds.append((_direction_label(m.group("dir")), int(m.group("year")), bool(m.group("end_of"))))
    return month_bounds, year_bounds


def _has_deadline_direction_mismatch(
    card_text: str,
    *,
    positive_market_text: str,
    end_d: Optional[date],
) -> bool:
    """Return True iff `card_text` reverses a directional deadline stated in `positive_market_text`."""
    c_months, c_years = _extract_bounded_date_anchors(card_text)
    m_months, m_years = _extract_bounded_date_anchors(positive_market_text)

    for c_dir, cm, cd, cy, c_end_of in c_months:
        matching_dirs = {
            m_dir
            for m_dir, mm, md, my, m_end_of in m_months
            if mm == cm
            and (cd is None or md is None or cd == md)
            and (cy is None or my is None or cy == my)
        }
        if matching_dirs and c_dir not in matching_dirs:
            return True
        if c_dir == "before" and not c_end_of:
            has_end_of_month = any(
                mm == cm and m_end_of and (cy is None or my is None or cy == my)
                for _, mm, _, my, m_end_of in m_months
            )
            has_same_strict = any(
                m_dir == "before" and not m_end_of and mm == cm and (cy is None or my is None or cy == my)
                for m_dir, mm, _, my, m_end_of in m_months
            )
            if has_end_of_month and not has_same_strict and cd is None:
                return True

    for c_dir, cy, _ in c_years:
        matching_y_dirs = {m_dir for m_dir, my, _ in m_years if my == cy}
        if matching_y_dirs and c_dir not in matching_y_dirs:
            return True

    # Strictly "< YYYY-01-01" (`before 2025` / `prior to 2025`) conflicts with `by the end of 2025`.
    mkt_strict_before_years = {int(y) for y in _STRICT_BEFORE_YEAR_RE.findall(positive_market_text)}
    mkt_end_of_years = {int(y) for y in _END_OF_YEAR_BOUND_RE.findall(positive_market_text)}
    for by_str in _STRICT_BEFORE_YEAR_RE.findall(card_text):
        by = int(by_str)
        if by in mkt_end_of_years and by not in mkt_strict_before_years:
            prev_end = (end_d - timedelta(days=1)) if end_d is not None else None
            if end_d is None or (end_d > date(by - 1, 12, 31) and (prev_end is None or prev_end > date(by - 1, 12, 31))):
                return True

    return False


def _check_date_grounding_for_text(
    text: str,
    *,
    detail: Mapping[str, Any],
    outcome_name: str = "",
) -> Optional[str]:
    """Verify every month/year in `text` is supported by market words, end_date, or end_date - 1 day."""
    months, years = _extract_mentioned_months_and_years(text)
    if not (months or years):
        return None
    supported_months, supported_years, supported_month_days, end_d = _market_supported_dates(
        detail, outcome_name=outcome_name
    )
    has_any_anchor = end_d is not None or bool(supported_months or supported_years)
    if not has_any_anchor:
        return "deadline_unverified_no_end_date"

    mentioned_month_days = _extract_mentioned_month_days(text)
    before_years = {
        int(m.group(1))
        for m in re.finditer(r"\b(?:before|prior\s+to)\s+(20\d{2})\b", text, re.IGNORECASE)
    }
    supported_years_for_text = set(supported_years)
    for by in before_years:
        if end_d is not None and end_d == date(by - 1, 12, 31):
            supported_years_for_text.add(by)
    if end_d is None:
        if any(y not in supported_years_for_text for y in years) or any(m not in supported_months for m in months):
            return "deadline_unverified_no_end_date"
    else:
        if any(y not in supported_years_for_text for y in years) or any(m not in supported_months for m in months):
            return "deadline_mismatch_end_date"

    meta = detail.get("market_metadata")
    positive_market_text = " ".join(
        str(x or "")
        for x in (
            detail.get("name"),
            _strip_resolves_no_sentences(str(detail.get("description") or "")),
            _strip_resolves_no_sentences(_extract_market_rules_text(detail)),
            detail.get("group_title"),
            outcome_name,
            (meta or {}).get("event_title") if isinstance(meta, Mapping) else "",
        )
        if x
    )
    if _has_deadline_direction_mismatch(text, positive_market_text=positive_market_text, end_d=end_d):
        return "deadline_mismatch_end_date" if end_d is not None else "deadline_unverified_no_end_date"

    prev_d = (end_d - timedelta(days=1)) if end_d is not None else None
    text_only_months, _ = _extract_mentioned_months_and_years(
        " ".join(
            str(x or "")
            for x in (
                detail.get("name"),
                detail.get("description"),
                _extract_market_rules_text(detail),
                detail.get("group_title"),
                outcome_name,
                (detail.get("market_metadata") or {}).get("event_title")
                if isinstance(detail.get("market_metadata"), Mapping)
                else "",
            )
            if x
        )
    )
    for m, days in mentioned_month_days.items():
        if m in text_only_months:
            continue
        if end_d is not None and m == end_d.month:
            continue
        # Only matched via day-before resolution date (e.g. June 30 vs July 1): require exact day.
        if prev_d is not None and m == prev_d.month:
            if any((m, d) not in supported_month_days for d in days):
                return "deadline_mismatch_end_date"
    return None


def _check_date_grounding_for_versus_shared(
    text: str,
    *,
    options_details: Sequence[tuple[Mapping[str, Any], str]],
) -> Optional[str]:
    """Check shared `versus` prompt/short dates against the union of both choices' markets."""
    months, years = _extract_mentioned_months_and_years(text)
    if not (months or years) or not options_details:
        return None
    union_months: set[int] = set()
    union_years: set[int] = set()
    union_month_days: set[tuple[int, int]] = set()
    text_only_months_union: set[int] = set()
    end_months: set[int] = set()
    prev_months: set[int] = set()
    has_any_end_d = False
    has_any_anchor = False
    for detail, oname in options_details:
        sm, sy, smd, end_d = _market_supported_dates(detail, outcome_name=oname)
        union_months |= sm
        union_years |= sy
        union_month_days |= smd
        if end_d is not None:
            has_any_end_d = True
            end_months.add(end_d.month)
            prev_months.add((end_d - timedelta(days=1)).month)
        if end_d is not None or sm or sy:
            has_any_anchor = True
        tm, _ = _extract_mentioned_months_and_years(
            " ".join(
                str(x or "")
                for x in (
                    detail.get("name"),
                    detail.get("description"),
                    _extract_market_rules_text(detail),
                    detail.get("group_title"),
                    oname,
                    (detail.get("market_metadata") or {}).get("event_title")
                    if isinstance(detail.get("market_metadata"), Mapping)
                    else "",
                )
                if x
            )
        )
        text_only_months_union |= tm
    if not has_any_anchor:
        return "deadline_unverified_no_end_date"
    if any(y not in union_years for y in years) or any(m not in union_months for m in months):
        return "deadline_mismatch_end_date" if has_any_end_d else "deadline_unverified_no_end_date"
    mentioned_month_days = _extract_mentioned_month_days(text)
    for m, days in mentioned_month_days.items():
        if m in text_only_months_union or m in end_months:
            continue
        if m in prev_months and any((m, d) not in union_month_days for d in days):
            return "deadline_mismatch_end_date"
    return None


def _check_truth_grounding(
    template: Mapping[str, Any],
    *,
    prompt: str,
    short: str,
    market_details: Mapping[int, Mapping[str, Any]],
) -> Optional[str]:
    """Point 1 (TRUTH): tie prompt dates and outcome words to the underlying market."""
    kind = str(template.get("kind") or "")
    combined_copy = f"{prompt} {short}"
    if kind in ("side", "four", "chance"):
        src = template.get("source")
        if isinstance(src, Mapping) and src.get("market_id") is not None:
            mid = int(src["market_id"])
            oname = str(src.get("outcome_name") or "")
            date_err = _check_date_grounding_for_text(
                combined_copy, detail=market_details.get(mid) or {}, outcome_name=oname
            )
            if date_err:
                return date_err
    elif kind == "versus":
        versus_pairs: list[tuple[Mapping[str, Any], str]] = []
        for opt in template.get("options") or ():
            if not isinstance(opt, Mapping) or opt.get("market_id") is None:
                continue
            mid = int(opt["market_id"])
            detail = market_details.get(mid) or {}
            oname = str(opt.get("outcome_name") or "")
            versus_pairs.append((detail, oname))
            opt_copy = f"{opt.get('label') or ''} {opt.get('short') or ''}"
            date_err = _check_date_grounding_for_text(opt_copy, detail=detail, outcome_name=oname)
            if date_err:
                return date_err
        shared_err = _check_date_grounding_for_versus_shared(
            combined_copy, options_details=versus_pairs
        )
        if shared_err:
            return shared_err
    elif kind == "leader":
        top_mid = template.get("market_id")
        for opt in template.get("options") or ():
            if not isinstance(opt, Mapping):
                continue
            raw_mid = opt.get("market_id") if opt.get("market_id") is not None else top_mid
            if raw_mid is None:
                continue
            detail = market_details.get(int(raw_mid)) or {}
            opt_copy = f"{combined_copy} {opt.get('label') or ''} {opt.get('short') or ''}"
            date_err = _check_date_grounding_for_text(
                opt_copy, detail=detail, outcome_name=str(opt.get("outcome_name") or "")
            )
            if date_err:
                return date_err

    if kind in ("side", "four", "chance"):
        src = template.get("source")
        if isinstance(src, Mapping) and src.get("market_id") is not None:
            mid = int(src["market_id"])
            detail = market_details.get(mid) or {}
            if not _text_grounds_target(
                combined_copy,
                outcome_name=str(src.get("outcome_name") or ""),
                market_name=str(detail.get("name") or ""),
                market_detail=detail,
                candidate_texts=(prompt, short),
            ):
                return "outcome_not_grounded"
    elif kind == "versus":
        for opt in template.get("options") or ():
            if not isinstance(opt, Mapping) or opt.get("market_id") is None:
                continue
            mid = int(opt["market_id"])
            detail = market_details.get(mid) or {}
            opt_text = f"{opt.get('label') or ''} {opt.get('short') or ''}"
            if not _text_grounds_target(
                opt_text,
                outcome_name=str(opt.get("outcome_name") or ""),
                market_name=str(detail.get("name") or ""),
                market_detail=detail,
                candidate_texts=(str(opt.get("label") or ""), str(opt.get("short") or "")),
            ):
                return "outcome_not_grounded"
    elif kind == "leader":
        top_mid = template.get("market_id")
        for opt in template.get("options") or ():
            if not isinstance(opt, Mapping):
                continue
            raw_mid = opt.get("market_id") if opt.get("market_id") is not None else top_mid
            if raw_mid is None:
                continue
            detail = market_details.get(int(raw_mid)) or {}
            market_name = str(detail.get("name") or "")
            opt_text = f"{opt.get('label') or ''} {opt.get('short') or ''}"
            if not _text_grounds_target(
                opt_text,
                outcome_name=str(opt.get("outcome_name") or ""),
                market_name=market_name,
                market_detail=detail,
                candidate_texts=(str(opt.get("label") or ""), str(opt.get("short") or "")),
            ):
                return "outcome_not_grounded"

    return None


def _check_exact_outcome_names(
    template: Mapping[str, Any],
    *,
    market_details: Mapping[int, Mapping[str, Any]],
    allowed_candidate_outcomes: Optional[Mapping[int, set[str]]] = None,
) -> Optional[str]:
    """Require every written card's outcome_name to match an exact verified candidate outcome."""
    pairs: list[tuple[int, str]] = []
    kind = str(template.get("kind") or "")
    if kind in ("side", "four", "chance"):
        src = template.get("source")
        if isinstance(src, Mapping) and src.get("market_id") is not None:
            pairs.append((int(src["market_id"]), str(src.get("outcome_name") or "")))
    elif kind == "versus":
        for opt in template.get("options") or ():
            if isinstance(opt, Mapping) and opt.get("market_id") is not None:
                pairs.append((int(opt["market_id"]), str(opt.get("outcome_name") or "")))
    elif kind == "leader":
        top_mid = template.get("market_id")
        for opt in template.get("options") or ():
            if isinstance(opt, Mapping):
                raw_mid = opt.get("market_id") if opt.get("market_id") is not None else top_mid
                if raw_mid is not None:
                    pairs.append((int(raw_mid), str(opt.get("outcome_name") or "")))

    for mid, oname in pairs:
        detail = market_details.get(mid)
        if not isinstance(detail, Mapping):
            return f"market_not_playable:{mid}"
        exact_names = {
            str(o.get("name"))
            for o in (detail.get("outcomes") or ())
            if isinstance(o, Mapping) and o.get("name") is not None
        }
        if allowed_candidate_outcomes is not None and mid in allowed_candidate_outcomes:
            valid_names = allowed_candidate_outcomes[mid] & exact_names
        else:
            valid_names = exact_names
        if oname not in valid_names:
            return f"outcome_not_found:{mid}:{oname}"
    return None


_HISTORICAL_YEAR_RE = re.compile(r"\b(1[89]\d{2}|20\d{2})\b")
_STANDALONE_NUMBER_RE = re.compile(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b")
_FACTUAL_STOP_WORDS: frozenset[str] = frozenset(
    {
        "the",
        "was",
        "were",
        "is",
        "are",
        "be",
        "been",
        "being",
        "has",
        "have",
        "had",
        "a",
        "an",
        "in",
        "on",
        "at",
        "of",
        "to",
        "for",
        "by",
        "and",
        "or",
        "with",
        "from",
        "as",
        "it",
        "its",
        "this",
        "that",
        "they",
        "them",
        "their",
        "he",
        "she",
        "his",
        "her",
        "since",
        "until",
        "before",
        "after",
        "during",
        "between",
        "over",
        "under",
        "above",
        "below",
        "through",
        "into",
        "said",
        "think",
        "thinks",
        "one",
        "just",
        "could",
        "might",
        "may",
        "can",
        "would",
        "should",
        "whether",
        "decided",
        "either",
        "way",
        "still",
        "yet",
        "very",
        "too",
        "bit",
        "really",
        "likely",
        "unlikely",
        "possible",
        "chances",
        "chance",
        "while",
        "where",
        "when",
        "both",
        "each",
        "more",
        "than",
        "also",
        "about",
        "means",
        "mean",
        "comes",
        "come",
        "counts",
        "count",
        "counted",
        "counting",
        "measured",
        "measure",
        "measures",
        "measuring",
        "decides",
        "decide",
        "appears",
        "appear",
        "appearing",
        "happens",
        "happen",
        "then",
    }
)
# Structural resolution/market framing terms allowed inside `context` (never
# external trivia or roasts; dates, numbers, entities, and factual claims still
# require exact support in the market's supplied text/deadlines).
_CONTEXT_FRAMING_STOP_WORDS: frozenset[str] = frozenset(
    {
        "market",
        "markets",
        "question",
        "outcome",
        "outcomes",
        "resolves",
        "resolve",
        "resolved",
        "resolving",
        "resolution",
        "settles",
        "settle",
        "settled",
        "settling",
        "settlement",
        "closes",
        "close",
        "closed",
        "closing",
        "deadline",
        "ends",
        "end",
        "ended",
        "ending",
        "scheduled",
        "schedule",
        "rules",
        "rule",
    }
)
_NON_ENTITY_TITLE_WORDS: frozenset[str] = frozenset(
    {
        *_FACTUAL_STOP_WORDS,
        *[m.lower() for m in calendar.month_name if m],
        "will",
        "yes",
        "no",
        "pro",
        "football",
        "basketball",
        "hockey",
        "baseball",
        "cup",
        "open",
        "mvp",
        "champion",
        "champions",
        "winner",
        "winners",
        "east",
        "west",
        "north",
        "south",
        "finals",
        "season",
        "seasons",
        "week",
        "month",
        "year",
        "years",
        "trophy",
        "award",
        "title",
        "conference",
        "division",
        "league",
        "eastern",
        "western",
        "northern",
        "southern",
        "nba",
        "nfl",
        "nhl",
        "mlb",
    }
)
_PRESENT_FACT_CLAIM_RE = re.compile(
    r"\b(?:is|are|was|were|has|have|had|became|remains|serves|plays|coaches|leads|holds|owns|runs)\s+"
    r"(?:a|an|the|in|on|at|for|with|currently|now|still|free|former|current)\b",
    re.IGNORECASE,
)
_ROAST_FACT_CLAIM_RE = re.compile(
    r"\b(?:is|are|was|were)\s+(?:a|an|the)?\s*"
    r"(?:free\s+agent|former|defending|reigning|all-star|mvp|champion|rookie|veteran|coach|manager|captain|founder|ceo|director|owner|president|senator|governor|mayor)\b",
    re.IGNORECASE,
)
_FACTUAL_CLAIM_PREDICATE_RE = re.compile(
    r"\b(?:"
    r"(?:was|were)\s+(?:built|founded|created|invented|born|elected|drafted|traded|named|opened|closed|launched|released|directed|written|designed|constructed|established|formed|signed|hired|fired|banned|suspended|inducted|crowned|awarded)"
    r"|(?:built|founded|created|invented|directed|written|designed|constructed|established|starred|coached)\s+by"
    r"|(?:born|founded|established|opened|closed|launched|released|debuted|retired|created)\s+(?:in|on|at)"
    r"|(?:starred|played|coached|competed|appeared)\s+(?:in|for)"
    r"|(?:set|sets|holds|held|broke|broken)\s+(?:the\s+)?(?:all-time\s+)?record"
    r"|last\s+(?:won|reached|appeared|hosted|made|finished|played|met|beat|lost)"
    r"|previously|formerly|historically|in\s+history|on\s+record|all-time|career\s+(?:high|low|total|record|wins|goals|points|titles)"
    r"|(?:won|lost|scored|threw|rushed|ran|hit|averaged|recorded|tallied|posted|claimed|captured|earned)\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|several|multiple|many|straight|consecutive|back-to-back)\b"
    r"|went\s+\d+\s*-\s*\d+"
    r"|turned\s+\d+|aged\s+\d+|\d+\s+years?\s+old|\d+\s+(?:years?|seasons?|decades?)\s+ago|since\s+\d{4}"
    r")\b",
    re.IGNORECASE,
)


_NUMBER_WORD_TO_DIGIT: dict[str, str] = {
    "zero": "0",
    "one": "1",
    "single": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "eleven": "11",
    "twelve": "12",
    "thirteen": "13",
    "fourteen": "14",
    "fifteen": "15",
    "sixteen": "16",
    "seventeen": "17",
    "eighteen": "18",
    "nineteen": "19",
    "twenty": "20",
    "thirty": "30",
    "forty": "40",
    "fifty": "50",
    "sixty": "60",
    "seventy": "70",
    "eighty": "80",
    "ninety": "90",
    "hundred": "100",
    "thousand": "1000",
    "twice": "2",
    "thrice": "3",
}
_ORDINAL_DIGIT_TO_WORD: dict[str, str] = {
    "1st": "first",
    "2nd": "second",
    "3rd": "third",
    "4th": "fourth",
    "5th": "fifth",
    "6th": "sixth",
    "7th": "seventh",
    "8th": "eighth",
    "9th": "ninth",
    "10th": "tenth",
}
_MULTIPLIER_OR_SCALE_NUMBER_WORDS: frozenset[str] = frozenset(
    {
        "zero",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "eleven",
        "twelve",
        "thirteen",
        "fourteen",
        "fifteen",
        "sixteen",
        "seventeen",
        "eighteen",
        "nineteen",
        "twenty",
        "thirty",
        "forty",
        "fifty",
        "sixty",
        "seventy",
        "eighty",
        "ninety",
        "hundred",
        "thousand",
        "million",
        "billion",
        "trillion",
        "dozen",
        "dozens",
        "twice",
        "thrice",
        "double",
        "triple",
        "quadruple",
        "half",
        "halves",
        "quarter",
    }
)
_CLAIM_UNIT_TOKENS: frozenset[str] = frozenset(
    {
        "degree",
        "degrees",
        "fahrenheit",
        "celsius",
        "kelvin",
        "percent",
        "percentage",
        "basis",
        "bps",
        "inch",
        "inches",
        "foot",
        "feet",
        "yard",
        "yards",
        "mile",
        "miles",
        "meter",
        "meters",
        "metre",
        "metres",
        "kilometer",
        "kilometers",
        "kilometre",
        "kilometres",
        "millimeter",
        "millimeters",
        "centimeter",
        "centimeters",
        "cm",
        "mm",
        "km",
        "mph",
        "pound",
        "pounds",
        "lb",
        "lbs",
        "kilogram",
        "kilograms",
        "kg",
        "ounce",
        "ounces",
        "oz",
        "gram",
        "grams",
        "ton",
        "tons",
        "gallon",
        "gallons",
        "liter",
        "liters",
        "litre",
        "litres",
        "dollar",
        "dollars",
        "cent",
        "cents",
        "euro",
        "euros",
        "yen",
        "watt",
        "watts",
        "megawatt",
        "megawatts",
        "gigawatt",
        "gigawatts",
        "point",
        "points",
        "pts",
        "vote",
        "votes",
        "seat",
        "seats",
        "delegate",
        "delegates",
        "share",
        "shares",
        "goal",
        "goals",
        "touchdown",
        "touchdowns",
        "inning",
        "innings",
        "episode",
        "episodes",
        "chapter",
        "chapters",
        "week",
        "weeks",
        "hour",
        "hours",
        "minute",
        "minutes",
        "seconds",
        "decade",
        "decades",
        "century",
        "centuries",
    }
)
_QUANTITY_PAIRED_UNIT_WORDS = (
    "year|years|month|months|day|days|season|seasons|game|games|match|matches|round|rounds|"
    "title|titles|medal|medals|trophy|trophies|award|awards|win|wins|run|runs|hit|hits|"
    "appearance|appearances|nomination|nominations|film|films|album|albums|"
    "vote|votes|point|points|goal|goals|seat|seats|week|weeks|hour|hours|minute|minutes|second|seconds|"
    "degree|degrees|percent|dollar|dollars|mile|miles"
)
_SECOND_TIME_UNIT_RE = re.compile(
    r"\b(?:\d[\d,]*(?:\.\d+)?|a|one|single|half|per|each|every)\s+second(?!\s+tie\b)\b",
    re.IGNORECASE,
)
_SHARE_RULE_VERB_PRECEDERS: frozenset[str] = frozenset(
    {
        "to",
        "can",
        "could",
        "may",
        "might",
        "must",
        "will",
        "would",
        "should",
        "cannot",
        "cant",
        "dont",
        "doesnt",
        "didnt",
        "wont",
        "wouldnt",
        "couldnt",
        "shouldnt",
        "mustnt",
        "not",
        "never",
        "they",
        "both",
        "all",
        "who",
        "also",
        "still",
        "often",
        "normally",
        "usually",
        "typically",
        "winners",
        "cowinners",
        "entrants",
        "contenders",
        "finalists",
        "runners",
        "players",
        "teams",
        "candidates",
        "nominees",
        "entries",
        "clubs",
        "sides",
        "competitors",
        "participants",
        "leaders",
        "champions",
        "champs",
        "actors",
        "films",
        "movies",
        "songs",
        "albums",
        "artists",
        "studios",
        "countries",
        "nations",
        "states",
        "cities",
        "people",
        "voters",
        "members",
        "ties",
    }
)
_SHARE_RULE_VERB_FOLLOW_RE = re.compile(
    r"^\s+(?:the|a|an|this|that|their|his|her|its|our|first|top|equal|joint|full|same|"
    r"most|all|some|any|in|with|between|among|it|them|honors?|honours?|credit|prize|"
    r"award|title|crown|medal|trophy|spot|seat|stage|screen|lead|record|win|victory|"
    r"podium|payout|place|points?|votes?|seats?|billing|duties|power|control)\b",
    re.IGNORECASE,
)
_SHARE_CLAUSE_NEGATED_RE = re.compile(
    r"(?:\b(?:cannot|can['’]?t|can\s+not|do\s+not|does\s+not|did\s+not|"
    r"don['’]?t|doesn['’]?t|didn['’]?t|"
    r"will\s+not|won['’]?t|would\s+not|wouldn['’]?t|"
    r"may\s+not|might\s+not|must\s+not|mustn['’]?t|"
    r"should\s+not|shouldn['’]?t|could\s+not|couldn['’]?t|"
    r"never|not)\s+(?:(?:also|still|ever|normally|usually|typically|jointly|equally)\s+)*\Z)"
    r"|(?:\b(?:no(?:\s+two)?\s+(?:winners?|co-?winners?|entrants?|contenders?|finalists?|players?|teams?|candidates?|nominees?)|neither|nobody|none)\b)",
    re.IGNORECASE,
)
_SOURCE_TIEBREAKER_SPLIT_RE = re.compile(
    r"\b(?:playoffs?|tiebreakers?)\s+(?:that\s+|which\s+|to\s+)?splits?\b",
    re.IGNORECASE,
)
_SOURCE_SHARE_NEGATIVE_RE = re.compile(
    r"\b(?:cannot|can['’]?t|can\s+not|do\s+not|does\s+not|did\s+not|"
    r"don['’]?t|doesn['’]?t|didn['’]?t|"
    r"will\s+not|won['’]?t|would\s+not|wouldn['’]?t|"
    r"may\s+not|might\s+not|must\s+not|mustn['’]?t|"
    r"should\s+not|shouldn['’]?t|could\s+not|couldn['’]?t|"
    r"never|not)\s+(?:\w+\s+){0,2}(?:split|splits|share|shares|divide|divides|shared|jointly\s+held)\b"
    r"|\bno\s+(?:co-?winners?|co-?champions?|joint\s+winners?|shared\s+\w+|split\s+\w+|ties?)\b"
    r"|\b(?:shared|split|tied|joint)\s+(?:win|finish|title|crown|award|prize|spot|seat|first|top|place)?\s*"
    r"(?:do\s+not|does\s+not|won['’]?t|cannot|can['’]?t|will\s+not|would\s+not)\s+(?:count|win|qualify|resolve\s+yes)\b"
    r"|\b(?:only\s+one|one\s+sole|a\s+single|single|sole)\s+"
    r"(?:winner|champion|recipient|entrant|finalist|contender|player|team|nominee|actor|film)\b"
    r"|\b(?:selects?|chooses?|decides?|determines?|crowns?|names?|resolves?\s+to)\s+"
    r"(?:only\s+)?(?:one|a\s+single|the\s+sole)\s+"
    r"(?:winner|champion|recipient|entrant|finalist|contender|player|team)\b"
    r"|\bmust\s+win\s+(?:outright|alone|solely)\b"
    r"|\b(?:outright|sole|exclusive)\s+(?:winner|champion|title|award|crown)\b"
    r"|\bno\s+more\s+than\s+one\s+winner\b",
    re.IGNORECASE,
)
_SOURCE_SHARE_POSITIVE_RE = re.compile(
    r"\bco-?winners?\b"
    r"|\bco-?champions?\b"
    r"|\bjoint\s+(?:winners?|champions?|titles?|awards?|crowns?|honors?|honours?)\b"
    r"|\bawarded\s+(?:jointly|to\s+both|to\s+all\s+tied)\b"
    r"|\bmultiple\s+winners?\b"
    r"|\bdead\s+heat\b"
    r"|\b(?:split|splits|splitting|divide|divides|dividing|share|shares|sharing|shared)\s+"
    r"(?:the|a|an|their|equal)?\s*"
    r"(?:title|award|crown|prize|medal|trophy|spot|seat|honors?|honours?|credit|win|victory|podium|payout|pot|first\s+place|top\s+spot)\b"
    r"|\b(?:tie|ties|tied)\b[^.;!?]*\b(?:both|all)\s+(?:win|resolve\s+yes|qualify|count|advance)\b",
    re.IGNORECASE,
)


def _source_share_polarity(corpus_text: str) -> str:
    if not corpus_text:
        return "none"
    has_positive = False
    has_negative = False
    for sent in re.split(r"[.!?\n]+", corpus_text):
        sent = sent.strip()
        if not sent:
            continue
        if _SOURCE_SHARE_NEGATIVE_RE.search(sent):
            has_negative = True
            continue
        cleaned = _SOURCE_TIEBREAKER_SPLIT_RE.sub(" ", sent)
        if _SOURCE_SHARE_POSITIVE_RE.search(cleaned):
            has_positive = True
    if has_positive and not has_negative:
        return "positive"
    if has_negative and not has_positive:
        return "negative"
    return "none"
_ONE_WITH_UNIT_RE = re.compile(
    rf"\bone\s+(?:[a-z]+\s+)?({_QUANTITY_PAIRED_UNIT_WORDS})\b",
    re.IGNORECASE,
)
_QUANTIFIER_WITH_PERIOD_UNIT_RE = re.compile(
    rf"\b(?:\d+|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
    rf"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|several|multiple|many|"
    rf"every|first|second|third|fourth|fifth|last|consecutive|straight|all)\s+"
    rf"(?:[A-Za-z-]+\s+)?({ _QUANTITY_PAIRED_UNIT_WORDS })\b",
    re.IGNORECASE,
)
_CLAIM_RANKING_AND_QUALIFIER_WORDS: frozenset[str] = frozenset(
    {
        "first",
        "third",
        "fourth",
        "fifth",
        "sixth",
        "seventh",
        "eighth",
        "ninth",
        "tenth",
        "last",
        "latest",
        "earliest",
        "record",
        "most",
        "fewest",
        "least",
        "best",
        "worst",
        "top",
        "bottom",
        "highest",
        "lowest",
        "longest",
        "shortest",
        "largest",
        "smallest",
        "biggest",
        "fastest",
        "slowest",
        "oldest",
        "youngest",
        "richest",
        "poorest",
        "majority",
        "plurality",
        "consecutive",
        "straight",
        "unanimous",
        "outright",
        "shared",
        "tied",
        "solo",
        "sole",
        "never",
        "none",
        "ever",
        "always",
        "previously",
        "formerly",
        "historically",
        "yesterday",
        "ago",
        "neither",
        "nor",
        "without",
    }
)
_QUALIFIED_LIMITER_RE = re.compile(
    r"\b(?:"
    r"(?:not|cannot|can't|won't|didn't|doesn't|isn't|aren't|wasn't|weren't|hasn't|haven't|hadn't)\s+"
    r"(?:at\s+least\s+|more\s+than\s+|less\s+than\s+|under\s+|over\s+|above\s+|below\s+|the\s+)?"
    r"(?:(?!(?:every|only)\b)[a-z]+\s+)?"
    r"(?:\d[\d,]*|first|second|third|fourth|fifth|last|record|most|least|best|highest|lowest|single|once|twice|"
    r"title|titles|final|finals|cup|award|medal|prize|trophy)"
    r"|(?:not|cannot|can't|won't|didn't|doesn't|isn't|aren't|wasn't|weren't|hasn't|haven't|hadn't)\s+"
    r"(?:ever\s+)?(?:win|won|lose|lost|beat|beats|defeat|defeated|qualify|qualified|finish|finished|break|broken|sweep|swept|"
    r"take|took|edge|edged|triumph|triumphed|lift|lifted|capture|captured|claim|claimed|fall|fell)"
    r"|(?:only|every)\s+(?:at\s+least\s+|the\s+)?"
    r"(?:\d[\d,]*|two|three|four|five|six|seven|eight|nine|ten|first|second|third|fourth|fifth|last|record|"
    r"title|titles|game|games|match|matches|season|seasons|year|years|race|races|round|rounds|vote|votes|medal|medals|trophy|trophies|award|awards|meeting|time|contest|championship)"
    r"|second\s+(?:in|on|place|seed|overall|most|highest|lowest|largest|biggest|longest|fastest|best|worst|time|round|half|consecutive|straight|title|crown|medal|trophy)"
    r")\b",
    re.IGNORECASE,
)
_RESULT_CLAIM_VERBS: frozenset[str] = frozenset(
    {
        "won",
        "lost",
        "beat",
        "beats",
        "defeated",
        "clinched",
        "swept",
        "eliminated",
        "took",
        "edged",
        "triumphed",
        "lifted",
        "captured",
        "claimed",
        "seized",
        "fell",
        "crowned",
    }
)
_NON_RESULT_PRE_OUTCOME_WORDS: frozenset[str] = frozenset(
    {
        *_FACTUAL_STOP_WORDS,
        *_CONTEXT_FRAMING_STOP_WORDS,
        "decides",
        "decide",
        "determines",
        "determine",
        "counts",
        "count",
        "wins",
        "win",
        "hosts",
        "host",
        "plays",
        "play",
        "reaches",
        "reach",
        "enters",
        "enter",
        "makes",
        "make",
        "settles",
        "settle",
        "share",
        "resolves",
        "resolve",
        "awaits",
        "await",
    }
)
_OUTCOME_NOUN_OBJECT_RE = re.compile(
    r"(?<![A-Za-z'’])\b([A-Za-z]+)\s+(?:(?:the|a|an|this|that|its|their|his|her)\s+|(?=(?:19|20)\d{2}\b))"
    r"(?:(?:[A-Z0-9][A-Za-z0-9'’-]*|last|first|next|annual|opening|closing)\s+){0,3}"
    r"(?:final|finals|cup|title|trophy|crown|championship|series)\b",
)
_NEGATED_SUFFICIENCY_PREDICATE_RE = re.compile(
    r"^\s*(?:(?:alone|by\s+itself|on\s+its\s+own|either\s+way|"
    r"(?:in|on|during|before|after)\s+(?:regulation|qualifying|semifinals?|heats?|group\s+play|overtime|extra\s+time))\s+)*"
    r"(?:"
    r"(?:is|are|isn['’]t|aren['’]t)\s+(?:not\s+(?:enough|sufficient|decisive|a\s+win)|insufficient)|"
    r"(?:does|do|will|can)\s+not\s+(?:count|qualify|suffice|settle|decide|determine|win)|"
    r"(?:doesn['’]t|don['’]t|won['’]t|cannot|can['’]t|never)\s+(?:counts?|qualif(?:y|ies)|suffices?|settles?|decides?|determines?|wins?)"
    r")\b",
    re.IGNORECASE,
)


def _is_gerund_negated_sufficiency_clause(src: str, out_m: re.Match[str]) -> bool:
    """Return True when a clause-start `-ing` phrase states a present negated sufficiency rule."""
    if src[: out_m.start()].strip():
        return False
    verb_tok = out_m.group(1).casefold()
    if len(verb_tok) < 5 or not verb_tok.endswith("ing"):
        return False
    return bool(_NEGATED_SUFFICIENCY_PREDICATE_RE.match(src[out_m.end() :]))
_COPULA_RESULT_ROLE_RE = re.compile(
    r"(?:['’]s|\b(?:is|are|was|were))\s+the\s+(?:\S+\s+){0,3}"
    r"(?:title|cup|crown|trophy|championship|final)\s+(?:holder|winner|defender)s?\b",
    re.IGNORECASE,
)
_COMPLETED_OUTCOME_CLAIM_RE = re.compile(
    rf"\b(?:went\s+to|(?:are|were|is|already)\s+champions?|(?:were|are|was|is)\s+crowned)\b"
    rf"|{_COPULA_RESULT_ROLE_RE.pattern}",
    re.IGNORECASE,
)
_SENTENCE_LEAD_ENTITY_PREDICATE_RE = re.compile(
    r"^\s*([A-Z][A-Za-z'’-]{2,})(?:'s|’s)?(?:\s+(?:(?:leads?|wins?|won|loses?|lost|beats?|defeated|"
    r"clinched|swept|scores?|scored|plays?|played|coaches?|coached|manages?|managed|directs?|directed|"
    r"stars?|starred|signed|joins?|joined|left|retired|holds?|held|sets?|broke|runs?|ran|backs?|backed|"
    r"cleared|took|takes|earns?|earned|hosts?|hosted|faces?|faced|meets?|met|enters?|entered|claims?|"
    r"claimed|announced?|confirmed|ruled|voted)\b)|(?:'s|’s)\s)",
)
_COMMON_NON_NAME_STARTERS: frozenset[str] = frozenset(
    {
        "selling",
        "not",
        "only",
        "every",
        "second",
        "no",
        "some",
        "many",
        "several",
        "other",
        "another",
        "both",
        "neither",
    }
)
_HYPHEN_RANKING_RE = re.compile(r"\b(all-time|back-to-back)\b", re.IGNORECASE)
_ORDINAL_DIGIT_RE = re.compile(r"\b(\d+)(st|nd|rd|th)\b", re.IGNORECASE)
_WEEKDAY_NAMES: frozenset[str] = frozenset(d.lower() for d in calendar.day_name if d)
# Calendar claims beyond a month name or a year (#15962): a weekday, a season, or a date
# placed relative to the day the card is played. "Spring" and "fall" count only in a
# calendar position, never as verbs ("would fall short", "could spring a surprise").
_WEEKDAY_CLAIM_RE = re.compile(rf"\b({'|'.join(sorted(_WEEKDAY_NAMES))})s?\b", re.IGNORECASE)
_SEASON_CLAIM_RE = re.compile(
    r"\b(summer|autumn|winter)s?\b"
    r"|\b(?:this|next|last|each|every|early|late|in|into|by|for|from|of|come|before|after"
    r"|during|until|through|throughout|over|since)\s+(?:the\s+)?(spring|fall)\b"
    r"(?!\s+(?:short|behind|apart|back|off|out|flat|below|under|into|to|of|training)\b)"
    r"|\b(spring|fall)\s+(?:of\s+)?(?:19|20)\d{2}\b",
    re.IGNORECASE,
)
# "This week" is left to the unit check below, which knows weekly markets.
_RELATIVE_DATE_CLAIM_RE = re.compile(
    r"\b(today|tonight|tomorrow|(?:this|next)\s+(?:weekend|month|year)|next\s+week)\b",
    re.IGNORECASE,
)
_FULL_DATE_RE = re.compile(
    rf"\b({_MONTH_TOKEN_PATTERN})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(20\d{{2}})\b",
    re.IGNORECASE,
)
# The months that lie at least partly in each northern season, by either convention.
_SEASON_MONTHS: dict[str, frozenset[int]] = {
    "spring": frozenset({3, 4, 5, 6}),
    "summer": frozenset({6, 7, 8, 9}),
    "autumn": frozenset({9, 10, 11, 12}),
    "fall": frozenset({9, 10, 11, 12}),
    "winter": frozenset({12, 1, 2, 3}),
}
_BIOGRAPHICAL_CLAIM_RE = re.compile(
    r"\b(?:was|were)\s+(built|founded|created|invented|born|drafted|traded|inducted)\b"
    r"|\b(built|founded|created|invented|directed|written|designed|constructed)\s+by\b"
    r"|\b(drafted|astronaut)\b",
    re.IGNORECASE,
)


def _augment_tokens_from_symbols_and_numbers(
    text: str,
    corpus_tokens: set[str],
    supported_numbers: set[str],
) -> None:
    """Fold currency/temperature/percent symbols and digit/word equivalents into grounding sets."""
    src = str(text or "")
    if re.search(r"°\s*[Ff]|℉", src):
        corpus_tokens.update({"f", "fahrenheit", "degree", "degrees"})
    if re.search(r"°\s*[Cc]|℃", src):
        corpus_tokens.update({"c", "celsius", "degree", "degrees"})
    if "°" in src:
        corpus_tokens.update({"degree", "degrees"})
    if "%" in src:
        corpus_tokens.update({"percent", "percentage"})
    if "$" in src:
        corpus_tokens.update({"dollar", "dollars"})
    if "€" in src:
        corpus_tokens.update({"euro", "euros"})
    if "£" in src:
        corpus_tokens.update({"pound", "pounds"})
    for pat, aliases in (
        (r"\bU\.S\.A\.?", ("usa", "us", "u.s.a", "u.s")),
        (r"\bU\.S\.?", ("us", "u.s")),
        (r"\bUnited\s+States\b", ("us",)),
        (r"\bU\.K\.?", ("uk", "u.k")),
        (r"\bE\.U\.?", ("eu", "e.u")),
        (r"\bU\.N\.?", ("un", "u.n")),
        (r"\bD\.C\.?", ("dc", "d.c")),
    ):
        if re.search(pat, src, re.I if "United" in pat else 0):
            corpus_tokens.update(aliases)
    if corpus_tokens & {"championship", "championships"}:
        corpus_tokens.update({"trophy", "trophies"})
    if corpus_tokens & {"owner", "owners"}:
        corpus_tokens.add("ownership")
    if "used" in corpus_tokens and re.search(r"\b(?:primary\s+)?resolution\s+source\b", src, re.IGNORECASE):
        corpus_tokens.add("use")
    if re.search(r"\b(?:above|more\s+than|over)\s+50%", src, re.IGNORECASE):
        corpus_tokens.add("_over_50_pct_context")
    if re.search(
        r"\b(?:ties?|dead\s+heat|shared\s+(?:win|award|prize|title|first))\b[^.;\n]{0,60}"
        r"\b(?:resolves?\s+(?:to\s+)?no|does\s+not\s+count|do\s+not\s+count|doesn['’]t\s+count|"
        r"does\s+not\s+qualify|do\s+not\s+qualify|not\s+qualify|loses?)\b",
        src,
        re.IGNORECASE,
    ):
        corpus_tokens.add("_tie_loss_rule_context")
    if re.search(r"\b(?:two[\s-]+legs?|first\s+leg|second\s+leg|return\s+leg|aggregate)\b", src, re.IGNORECASE):
        corpus_tokens.add("_return_leg_context")
    for hyph in re.findall(r"\b[A-Za-z]+-[A-Za-z-]+\b", src):
        corpus_tokens.add(hyph.casefold())
    for apos in re.findall(r"\b[A-Za-z]+['’][A-Za-z]+\b", src):
        corpus_tokens.add(apos.replace("'", "").replace("’", "").casefold())
    if "tie" in corpus_tokens or "ties" in corpus_tokens:
        corpus_tokens.add("tied")
    for word, digit in _NUMBER_WORD_TO_DIGIT.items():
        if digit in supported_numbers:
            corpus_tokens.add(word)
        if word in corpus_tokens:
            supported_numbers.add(digit)
    for ord_tok, ord_word in _ORDINAL_DIGIT_TO_WORD.items():
        if ord_tok in corpus_tokens:
            corpus_tokens.add(ord_word)
        if ord_word in corpus_tokens:
            corpus_tokens.add(ord_tok)


def _extract_fact_text_entries(raw: Any) -> list[str]:
    out: list[str] = []
    if isinstance(raw, str):
        s = " ".join(raw.split())
        if s:
            out.append(s)
    elif isinstance(raw, (list, tuple, set)):
        for item in raw:
            out.extend(_extract_fact_text_entries(item))
    elif isinstance(raw, Mapping):
        for key in ("text", "span", "fact", "value", "summary", "claim"):
            if key in raw:
                out.extend(_extract_fact_text_entries(raw.get(key)))
    return out


def _card_entity_tokens(
    template: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]],
) -> set[str]:
    """Extract proper-name entity tokens from the card's prompt, short line, and market names/outcomes."""
    raw_tokens: set[str] = set()
    for key in _card_subject_keys(template, market_details):
        for tok in re.findall(r"[A-Za-z]+", key):
            low = tok.casefold()
            if len(low) >= 3 and low not in _NON_ENTITY_TITLE_WORDS:
                raw_tokens.add(low)

    texts: list[str] = [
        str(template.get("prompt") or ""),
        str(template.get("short") or ""),
    ]
    for mid in _referenced_market_ids(template):
        detail = market_details.get(mid)
        if not isinstance(detail, Mapping):
            continue
        if detail.get("name"):
            texts.append(str(detail["name"]))
        for out in detail.get("outcomes") or ():
            if isinstance(out, Mapping) and out.get("name"):
                oname = str(out["name"]).strip()
                if oname.casefold() not in _YES_NO_OUTCOMES:
                    texts.append(oname)

    for txt in texts:
        for phrase in re.findall(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b", txt):
            for tok in re.findall(r"[A-Za-z]+", phrase):
                low = tok.casefold()
                if len(low) >= 3 and low not in _NON_ENTITY_TITLE_WORDS:
                    raw_tokens.add(low)
    return _fold_plural_variants(raw_tokens)


def _card_supplied_fact_corpus(
    template: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]],
) -> tuple[set[str], set[int], set[int], set[str], set[str], set[tuple[int, int]], str]:
    """Collect grounded tokens, years, months, numbers, and entity tokens from supplied market facts."""
    text_blobs: list[str] = []
    supported_years: set[int] = set()
    supported_months: set[int] = set()
    supported_numbers: set[str] = set()
    supported_month_days: set[tuple[int, int]] = set()
    end_dates: set[date] = set()

    for mid in _referenced_market_ids(template):
        detail = market_details.get(mid)
        if not isinstance(detail, Mapping):
            continue
        for key in ("name", "description", "group_title"):
            if detail.get(key):
                text_blobs.append(str(detail[key]))
        rules_text = _extract_market_rules_text(detail)
        if rules_text:
            text_blobs.append(rules_text)
        from app.utils.guess_review_score_cards import extract_review_score_fact_lines

        text_blobs.extend(_extract_fact_text_entries(detail.get("facts")))
        text_blobs.extend(extract_review_score_fact_lines(detail))
        text_blobs.extend(_extract_fact_text_entries(detail.get("source_spans")))

        meta = detail.get("market_metadata")
        if isinstance(meta, Mapping):
            for key in ("event_title", "title", "subtitle", "description"):
                if meta.get(key):
                    text_blobs.append(str(meta[key]))
            text_blobs.extend(_extract_fact_text_entries(meta.get("facts")))
            text_blobs.extend(_extract_fact_text_entries(meta.get("source_spans")))

        for out in detail.get("outcomes") or ():
            if isinstance(out, Mapping) and out.get("name"):
                oname = str(out["name"])
                text_blobs.append(oname)
                m, y, md, _ = _market_supported_dates(detail, outcome_name=oname)
                supported_months.update(m)
                supported_years.update(y)
                supported_month_days.update(md)

        m, y, md, end_d = _market_supported_dates(detail, outcome_name="")
        supported_months.update(m)
        supported_years.update(y)
        supported_month_days.update(md)
        if end_d is not None:
            end_dates.update({end_d, end_d - timedelta(days=1)})

    combined = " ".join(text_blobs)
    months_from_text, years_from_text = _extract_mentioned_months_and_years(combined)
    supported_months.update(months_from_text)
    supported_years.update(years_from_text)
    for m_day_mo, m_day_vals in _extract_mentioned_month_days(combined).items():
        for d_val in m_day_vals:
            supported_month_days.add((m_day_mo, d_val))
    for y in supported_years:
        supported_numbers.add(str(y))
    for _, day in supported_month_days:
        supported_numbers.add(str(day))
    for num in _STANDALONE_NUMBER_RE.findall(combined):
        supported_numbers.add(num.replace(",", ""))

    corpus_tokens = _fold_plural_variants(
        {tok.casefold() for tok in re.findall(r"[A-Za-z0-9]+", combined)}
    )
    _augment_tokens_from_symbols_and_numbers(combined, corpus_tokens, supported_numbers)
    if len(_referenced_market_ids(template)) == 2 and "return" in corpus_tokens:
        corpus_tokens.add("_pair_return_word")
    for m in supported_months:
        if 1 <= m <= 12:
            corpus_tokens.add(calendar.month_name[m].lower())
    corpus_tokens.update(
        f"_calendar:{claim}"
        for claim in _supported_calendar_claims(
            combined, months=supported_months, end_dates=end_dates
        )
    )
    entity_tokens = _card_entity_tokens(template, market_details)
    return (
        corpus_tokens,
        supported_years,
        supported_months,
        supported_numbers,
        entity_tokens,
        supported_month_days,
        combined,
    )


def _strip_roast_placeholders(text: str) -> str:
    cleaned = str(text or "")
    cleaned = cleaned.replace("{n}", " ").replace("{g}%", " ").replace("{g}", " ").replace("{has}", " ")
    cleaned = cleaned.replace("{s}", "s")
    return " ".join(cleaned.split())


def _calendar_claims(text: str) -> list[str]:
    """Return each weekday, season and relative date that `text` names, in lower case."""
    src = str(text or "")
    claims = [
        next(group for group in m.groups() if group)
        for pattern in (_WEEKDAY_CLAIM_RE, _SEASON_CLAIM_RE, _RELATIVE_DATE_CLAIM_RE)
        for m in pattern.finditer(src)
    ]
    return [" ".join(claim.casefold().split()) for claim in claims]


def _supported_calendar_claims(
    market_text: str, *, months: set[int], end_dates: set[date]
) -> set[str]:
    """Return the weekdays, seasons and relative dates the market's own words or dates support."""
    supported = set(_calendar_claims(market_text))
    supported.update(w.casefold() for w in re.findall(r"\b(?:Spring|Fall)\b", market_text))
    supported.update(name for name, span in _SEASON_MONTHS.items() if span & months)
    if supported & {"autumn", "fall"}:
        supported.update({"autumn", "fall"})
    dates = set(end_dates)
    for month_tok, day_tok, year_tok in _FULL_DATE_RE.findall(market_text):
        month = 5 if month_tok.casefold() == "may" else _MONTH_TOKEN_TO_NUM[month_tok.casefold()]
        try:
            dates.add(date(int(year_tok), month, int(day_tok)))
        except ValueError:
            continue
    supported.update(calendar.day_name[d.weekday()].lower() for d in dates)
    return supported


def _clause_states_external_fact(
    clause: str,
    *,
    entity_tokens: Optional[set[str]] = None,
    is_roast: bool = False,
) -> bool:
    src = _strip_roast_placeholders(clause) if is_roast else str(clause or "").strip()
    if not src:
        return False
    if _HISTORICAL_YEAR_RE.search(src):
        return True
    if _STANDALONE_NUMBER_RE.search(src):
        return True
    if _extract_mentioned_months_and_years(src)[0] or (not is_roast and _calendar_claims(src)):
        return True
    if _FACTUAL_CLAIM_PREDICATE_RE.search(src):
        return True
    if is_roast:
        if _ROAST_FACT_CLAIM_RE.search(src):
            return True
    elif _PRESENT_FACT_CLAIM_RE.search(src):
        return True
    if not is_roast:
        if entity_tokens:
            clause_tokens = _fold_plural_variants(
                {tok.casefold() for tok in re.findall(r"[A-Za-z]+", src)}
            )
            if clause_tokens & entity_tokens:
                return True
        elif re.search(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b", src):
            return True
    return False


def _token_in_corpus(tok: str, corpus_tokens: set[str], entity_tokens: set[str]) -> bool:
    low = tok.casefold()
    no_apos = low.replace("'", "").replace("’", "")
    if low in entity_tokens or low in corpus_tokens or no_apos in entity_tokens or no_apos in corpus_tokens:
        return True
    return bool(_fold_plural_variants({low, no_apos}) & corpus_tokens)


_SI_MIXED_CASE_UNITS: frozenset[str] = frozenset({"kwh", "mwh", "gwh", "twh", "ph", "ml", "dl", "cl"})


def _clause_grounding_gaps(
    clause: str,
    *,
    corpus: tuple[Any, ...],
    is_roast: bool = False,
) -> list[str]:
    """Return ungrounded claims (numbers, dates, names, units, rankings, bio roles) in `clause`."""
    corpus_tokens = corpus[0]
    supported_years = corpus[1]
    supported_months = corpus[2]
    supported_numbers = corpus[3]
    entity_tokens = corpus[4] if len(corpus) >= 5 else set()
    supported_month_days = corpus[5] if len(corpus) >= 6 else set()
    corpus_text = corpus[6] if len(corpus) >= 7 else ""

    src = _strip_roast_placeholders(clause) if is_roast else str(clause or "").strip()
    if not src:
        return []
    gaps: list[str] = []

    def _add_gap(label: str) -> None:
        if label and label not in gaps:
            gaps.append(label)

    # 1. Dates (years, months, explicit month+day deadlines).
    mentioned_months, mentioned_years = _extract_mentioned_months_and_years(src)
    for yr_str in _HISTORICAL_YEAR_RE.findall(src):
        mentioned_years.add(int(yr_str))
    for yr in sorted(mentioned_years - supported_years):
        _add_gap(str(yr))
    for mo in sorted(mentioned_months - supported_months):
        if 1 <= mo <= 12:
            _add_gap(calendar.month_name[mo])
    if supported_month_days:
        for mo, days in _extract_mentioned_month_days(src).items():
            if mo not in supported_months:
                continue
            for day in sorted(days):
                if (mo, day) not in supported_month_days:
                    _add_gap(f"{calendar.month_name[mo]} {day}")
    if not is_roast:
        for claim in _calendar_claims(src):
            if f"_calendar:{claim}" not in corpus_tokens:
                _add_gap(claim.capitalize() if claim in _WEEKDAY_NAMES else claim)

    # 2. Numbers (digits, ordinal suffixes, number words, multipliers).
    for num_str in _STANDALONE_NUMBER_RE.findall(src):
        norm = num_str.replace(",", "")
        if norm not in supported_numbers:
            _add_gap(norm)
    for m in _ORDINAL_DIGIT_RE.finditer(src):
        digit, suffix = m.group(1), m.group(2).lower()
        full_ord = f"{digit}{suffix}"
        ord_word = _ORDINAL_DIGIT_TO_WORD.get(full_ord, "")
        try:
            ord_int = int(digit)
        except ValueError:
            ord_int = None
        after_ord = src[m.end() :]
        is_hypothetical_boundary = bool(
            ord_int is not None
            and ord_int >= 2
            and (str(ord_int - 1) in supported_numbers or str(ord_int - 1) in corpus_tokens)
            and re.match(
                r"^\s*(?:place|finish|spot|rank|seed)?\s*(?:would\s+(?:leave|miss)\b|is\s+on\s+the\s+outside\b)",
                after_ord,
                re.I,
            )
        )
        if is_hypothetical_boundary:
            continue
        if digit not in supported_numbers and not _token_in_corpus(full_ord, corpus_tokens, entity_tokens):
            _add_gap(full_ord)
        elif (
            not _token_in_corpus(full_ord, corpus_tokens, entity_tokens)
            and (not ord_word or not _token_in_corpus(ord_word, corpus_tokens, entity_tokens))
        ):
            _add_gap(full_ord)

    # Keep "won't" intact so it is not split into "won" (past result verb),
    # while leaving possessives like "week's"/"month's" split as on master.
    src_for_lower = re.sub(r"\bwon['’]t\b", "wont", src, flags=re.IGNORECASE)
    lower_words = [w.casefold() for w in re.findall(r"[A-Za-z]+", src_for_lower)]
    for idx_w, w in enumerate(lower_words):
        if w in _MULTIPLIER_OR_SCALE_NUMBER_WORDS and not _token_in_corpus(w, corpus_tokens, entity_tokens):
            if w == "half":
                prev_hw = lower_words[idx_w - 1] if idx_w > 0 else ""
                next_hw = lower_words[idx_w + 1] if idx_w + 1 < len(lower_words) else ""
                if (
                    prev_hw == "return"
                    and next_hw not in {"percent", "a", "an"}
                    and (
                        "_return_leg_context" in corpus_tokens
                        or (
                            "_pair_return_word" in corpus_tokens
                            and re.search(r"\bthe\s+return\s+half\s+of\s+the\s+story\b", src, re.I)
                        )
                    )
                ) or (
                    prev_hw == "over"
                    and next_hw not in {"percent", "a", "an"}
                    and "_over_50_pct_context" in corpus_tokens
                ):
                    continue
            if (
                w == "two"
                and "_tie_loss_rule_context" in corpus_tokens
                and ({"win", "wins", "won", "winner", "winners"} & corpus_tokens)
                and re.search(
                    r"\btwo\s+(?:winners|teams|players|entries|sides|songs|films|movies|artists|candidates|contestants)\s+"
                    r"sharing\b[^,;.]{0,80}\b(?:would\s+(?:leave\b[^.;]{0,40}\bshort\b|miss\b|fail\b|not\s+(?:count|win|qualify)\b)"
                    r"|won['’]t\s+(?:count|win|qualify)\b|does\s+not\s+count\b|doesn['’]t\s+count\b)",
                    src,
                    re.I,
                )
                and not re.search(r"\b(?:can\s+share|both\s+count)\b", src, re.I)
            ):
                continue
            _add_gap(w)
    for m in _ONE_WITH_UNIT_RE.finditer(src):
        if "1" not in supported_numbers and not _token_in_corpus("one", corpus_tokens, entity_tokens):
            _add_gap("one")
            break

    # 3. Units (symbols and measurement/currency/count unit words).
    for sym_pat, required_tok, label in (
        (r"°\s*[Ff]|℉", "fahrenheit", "Fahrenheit"),
        (r"°\s*[Cc]|℃", "celsius", "Celsius"),
        (r"°(?!\s*[FfCc])", "degree", "degrees"),
        (r"%", "percent", "percent"),
        (r"\$", "dollar", "dollars"),
        (r"€", "euro", "euros"),
        (r"£", "pound", "pounds"),
    ):
        if re.search(sym_pat, src) and not _token_in_corpus(required_tok, corpus_tokens, entity_tokens):
            _add_gap(label)

    weekly_ok_spans = (
        [
            (sm.start(), sm.end())
            for sm in re.finditer(
                r"\b(?:this|that|each|every|the\s+same)\s+week(?:'s|’s)?\b|"
                r"\b(?:separate|different)\s+weeks\b[^.?!]*?\b"
                r"(?:won['’]t\s+do|not\s+(?:count|enough)|doesn['’]t\s+count|miss(?:es)?)\b",
                src,
                re.IGNORECASE,
            )
        ]
        if "weekly" in corpus_tokens
        else []
    )

    def _is_grounded_weekly_unit(tok: str) -> bool:
        if tok not in ("week", "weeks") or not weekly_ok_spans:
            return False
        matches = list(re.finditer(rf"\b{tok}\b", src, re.IGNORECASE))
        return bool(matches) and all(
            any(s <= m.start() and m.end() <= e for s, e in weekly_ok_spans)
            for m in matches
        )

    demo_anaphor_matches = list(
        re.finditer(
            r"\b(?:that|the\s+same)\s+(week|hour|minute|decade|century)(?:'s|’s)?\b",
            src,
            re.IGNORECASE,
        )
    )

    def _has_demo_time_antecedent(unit_tok: str, match_start: int) -> bool:
        prior = src[:match_start]
        if unit_tok == "week":
            return (
                "weekly" in corpus_tokens
                or bool({"week", "weeks"} & corpus_tokens)
                or bool(_MONTH_DAY_RE.search(prior))
            )
        if unit_tok in ("hour", "minute"):
            return bool(
                {"hourly", "hour", "hours", "minute", "minutes"} & corpus_tokens
            ) or bool(re.search(r"\b(?:\d{1,2}:\d{2}|\d{1,2}\s*(?:am|pm))\b", prior, re.I))
        if unit_tok in ("decade", "century"):
            return bool({unit_tok, unit_tok + "s"} & corpus_tokens) or bool(
                re.search(r"\b(?:19|20)\d0s\b", prior, re.I)
            )
        return False

    demo_anaphor_spans = [
        (sm.start(), sm.end())
        for sm in demo_anaphor_matches
        if _has_demo_time_antecedent(sm.group(1).casefold(), sm.start())
    ]

    def _is_grounded_demonstrative_unit(tok: str) -> bool:
        if tok not in ("week", "hour", "minute", "decade", "century") or not demo_anaphor_spans:
            return False
        matches = list(re.finditer(rf"\b{tok}\b", src, re.IGNORECASE))
        return bool(matches) and all(
            any(s <= m.start() and m.end() <= e for s, e in demo_anaphor_spans)
            for m in matches
        )

    def _is_grounded_share_verb(tok: str) -> bool:
        if tok != "share":
            return False
        source_polarity = _source_share_polarity(corpus_text)
        if source_polarity == "none":
            return False
        matches = list(re.finditer(r"\bshare\b", src, re.IGNORECASE))
        if not matches:
            return False
        for m in matches:
            prev_m = re.search(r"([A-Za-z][A-Za-z'’-]*)\s+\Z", src[: m.start()])
            if not prev_m:
                return False
            prev_norm = re.sub(r"[-'’]", "", prev_m.group(1).casefold())
            if prev_norm not in _SHARE_RULE_VERB_PRECEDERS:
                return False
            if _SHARE_RULE_VERB_FOLLOW_RE.match(src[m.end() :]) is None:
                return False
            clause_prefix = re.split(
                r"[.;:!?]|,\s*(?:and|but|while|whereas|though|although)\b",
                src[: m.start()],
                flags=re.IGNORECASE,
            )[-1]
            claim_negated = bool(_SHARE_CLAUSE_NEGATED_RE.search(clause_prefix))
            expected_polarity = "negative" if claim_negated else "positive"
            if source_polarity != expected_polarity:
                return False
        return True

    for w in lower_words:
        if (
            w in _CLAIM_UNIT_TOKENS
            and not _token_in_corpus(w, corpus_tokens, entity_tokens)
            and not _is_grounded_weekly_unit(w)
            and not _is_grounded_demonstrative_unit(w)
            and not _is_grounded_share_verb(w)
        ):
            _add_gap(w)
    for m in _QUANTIFIER_WITH_PERIOD_UNIT_RE.finditer(src):
        unit_w = m.group(1).casefold()
        if not _token_in_corpus(unit_w, corpus_tokens, entity_tokens) and not _is_grounded_weekly_unit(unit_w):
            _add_gap(unit_w)
    if _SECOND_TIME_UNIT_RE.search(src) and not _token_in_corpus("second", corpus_tokens, entity_tokens):
        _add_gap("second")

    # 4. Ranking, extreme, exclusivity, historical-order & negation claim words.
    for m in _HYPHEN_RANKING_RE.finditer(src):
        hyph = m.group(1).casefold()
        if hyph not in corpus_tokens and not all(p in corpus_tokens for p in hyph.split("-")):
            _add_gap(hyph)
    for idx_w, w in enumerate(lower_words):
        prev_w = lower_words[idx_w - 1] if idx_w > 0 else ""
        if w in _CLAIM_RANKING_AND_QUALIFIER_WORDS and not _token_in_corpus(w, corpus_tokens, entity_tokens):
            if (
                w in {"shared", "split", "tied"}
                and ({"tie", "ties", "tied"} & corpus_tokens)
                and re.search(
                    r"\b(?:shared|split|tied)\s+(?:win|finish|title|crown|spot|seat|first|top|place)?\s*"
                    r"(?:would\s+(?:miss|fail|not\s+(?:count|win|qualify))|won['’]t\s+(?:count|win|qualify)|"
                    r"does\s+not\s+count|doesn['’]t\s+count)\b",
                    src,
                    re.I,
                )
            ):
                continue
            _add_gap(w)
        if w in _RESULT_CLAIM_VERBS and not _token_in_corpus(w, corpus_tokens, entity_tokens):
            if w == "beat" and prev_w == "could":
                continue
            _add_gap(w)
    if not is_roast:
        for out_m in _OUTCOME_NOUN_OBJECT_RE.finditer(src):
            verb_tok = out_m.group(1).casefold()
            if verb_tok in _NON_RESULT_PRE_OUTCOME_WORDS:
                continue
            if _is_gerund_negated_sufficiency_clause(src, out_m):
                continue
            if not _token_in_corpus(verb_tok, corpus_tokens, entity_tokens):
                _add_gap(verb_tok)
        if _COMPLETED_OUTCOME_CLAIM_RE.search(src):
            if re.search(r"\bwent\s+to\b", src, re.I) and not _token_in_corpus("went", corpus_tokens, entity_tokens):
                _add_gap("went")
            if re.search(r"\bchampions?\b", src, re.I) and not _token_in_corpus("champions", corpus_tokens, entity_tokens):
                _add_gap("champions")
            if re.search(r"\bcrowned\b", src, re.I) and not _token_in_corpus("crowned", corpus_tokens, entity_tokens):
                _add_gap("crowned")
            copula_role_m = _COPULA_RESULT_ROLE_RE.search(src)
            if copula_role_m is not None:
                local_prefix = re.split(r"[,;:]", src[: copula_role_m.start()])[-1]
                prefix_toks = re.findall(r"[A-Za-z]+", local_prefix.casefold())
                last_prefix = prefix_toks[-1] if prefix_toks else ""
                if (
                    last_prefix not in {"that", "who", "which", "whoever", "whichever", "what"}
                    and not re.search(
                        r"\b(?:if|whether|when|unless|until|not|never)\b",
                        local_prefix,
                        re.I,
                    )
                ):
                    _add_gap(copula_role_m.group(0).casefold())
    for lim_m in _QUALIFIED_LIMITER_RE.finditer(src):
        phrase_toks = [t.casefold() for t in re.findall(r"[A-Za-z]+", lim_m.group(0))]
        lead_tok = phrase_toks[0] if phrase_toks else ""
        if lead_tok in ("only", "every", "second", "not", "cannot") or lead_tok.endswith("nt"):
            norm_lead = "not" if lead_tok.endswith("nt") or lead_tok == "cannot" else lead_tok
            if not _token_in_corpus(norm_lead, corpus_tokens, entity_tokens):
                _add_gap(norm_lead)

    # 5. Names (proper nouns, multi-word capitalized phrases, acronyms, camel-case brands).
    masked = _ABBREV_DOT_MASK_RE.sub(lambda m: m.group(0).replace(".", "\x00"), src)
    for acro_pat, acro_tok, acro_label in (
        (r"\bU\x00S\x00A\x00?", "usa", "U.S.A."),
        (r"\bU\x00S\x00?", "us", "U.S."),
        (r"\bU\x00K\x00?", "uk", "U.K."),
        (r"\bE\x00U\x00?", "eu", "E.U."),
        (r"\bU\x00N\x00?", "un", "U.N."),
        (r"\bD\x00C\x00?", "dc", "D.C."),
    ):
        if re.search(acro_pat, masked) and not _token_in_corpus(acro_tok, corpus_tokens, entity_tokens):
            _add_gap(acro_label)

    framing = _CONTEXT_FRAMING_STOP_WORDS if not is_roast else frozenset()
    month_names_low = {m.lower() for m in calendar.month_name if m} | {m.lower() for m in calendar.month_abbr if m}

    multi_cap_indices: set[int] = set()
    for phrase_m in re.finditer(
        r"\b[A-Z][A-Za-z'’.-]+(?:\s+(?:(?:of|the|and|for|de|van|von)\s+)?[A-Z][A-Za-z'’.-]+)+\b",
        masked,
    ):
        phrase_words = list(re.finditer(r"[A-Za-z][A-Za-z'’-]*", phrase_m.group(0)))
        cap_words = [w_m for w_m in phrase_words if w_m.group(0)[0].isupper()]
        if len(cap_words) < 2:
            continue
        # Drop clause-initial capitalization ONLY when the word is an ordinary English
        # starter (e.g. "Selling Portland short"), never an invented first name ("Milo Rovers").
        if phrase_m.start() == 0:
            first_clean = re.sub(r"(?:'s|’s)$", "", cap_words[0].group(0)).strip(".").casefold()
            rest_all_known = all(
                _token_in_corpus(
                    re.sub(r"(?:'s|’s)$", "", cw.group(0)), corpus_tokens, entity_tokens
                )
                for cw in cap_words[1:]
            )
            if rest_all_known and first_clean in _COMMON_NON_NAME_STARTERS:
                cap_words = cap_words[1:]
        for w_m in cap_words:
            multi_cap_indices.add(phrase_m.start() + w_m.start())

    lead_pred_m = _SENTENCE_LEAD_ENTITY_PREDICATE_RE.match(masked)
    lead_entity_word = lead_pred_m.group(1).casefold() if lead_pred_m else ""

    first_word_seen = False
    for w_m in re.finditer(r"\b([A-Za-z][A-Za-z'’.-]*)", masked):
        raw_tok = w_m.group(1)
        is_first = not first_word_seen
        first_word_seen = True
        if "\x00" in raw_tok:
            continue
        clean = re.sub(r"(?:'s|’s|'re|’re)$", "", raw_tok).strip(".")
        if not clean or len(clean) < 2:
            continue
        low = clean.casefold()
        if (
            low in _FACTUAL_STOP_WORDS
            or low in framing
            or low in _NON_ENTITY_TITLE_WORDS
            or low in month_names_low
            or low in _WEEKDAY_NAMES
            or low in _SI_MIXED_CASE_UNITS
            or low in {"yes", "no"}
        ):
            continue
        subparts = [p for p in clean.split("-") if p]
        is_all_caps = (
            "-" not in clean
            and len(clean) >= 2
            and clean.isalpha()
            and clean.isupper()
        )
        has_internal_cap = any(
            len(p) >= 2
            and p.isalpha()
            and p.casefold() not in _SI_MIXED_CASE_UNITS
            and any(ch.isupper() for ch in p[1:])
            and any(ch.islower() for ch in p)
            for p in subparts
        )
        in_multi_cap = w_m.start() in multi_cap_indices
        is_mid_cap = (not is_first) and clean[0].isupper()
        is_sentence_lead_name = (
            is_first
            and clean[0].isupper()
            and low == lead_entity_word
            and low not in _COMMON_NON_NAME_STARTERS
        )
        if is_all_caps or has_internal_cap or in_multi_cap or is_mid_cap or is_sentence_lead_name:
            alnum_m = re.match(r"[A-Za-z]+\d+[A-Za-z0-9]*", masked[w_m.start() :])
            if (
                alnum_m
                and len(alnum_m.group(0)) > len(raw_tok)
                and _token_in_corpus(alnum_m.group(0).casefold(), corpus_tokens, entity_tokens)
            ):
                continue
            if not _token_in_corpus(low, corpus_tokens, entity_tokens):
                if (
                    "-" in clean
                    and len(subparts) == 2
                    and subparts[1].casefold()
                    in {
                        "approved",
                        "backed",
                        "based",
                        "certified",
                        "eligible",
                        "funded",
                        "led",
                        "licensed",
                        "owned",
                        "regulated",
                        "run",
                        "sanctioned",
                    }
                    and all(_token_in_corpus(p.casefold(), corpus_tokens, entity_tokens) for p in subparts)
                ):
                    continue
                _add_gap(clean)

    # 6. Explicit biographical role/trivia claims (kept targeted to role/bio phrases).
    if _ROAST_FACT_CLAIM_RE.search(src):
        for role_m in _ROAST_FACT_CLAIM_RE.finditer(src):
            for tok in re.findall(r"[A-Za-z]+", role_m.group(0)):
                low = tok.casefold()
                if low in _FACTUAL_STOP_WORDS or low in framing:
                    continue
                if not _token_in_corpus(low, corpus_tokens, entity_tokens):
                    _add_gap(low)
    for bio_m in _BIOGRAPHICAL_CLAIM_RE.finditer(src):
        for grp in bio_m.groups():
            if grp:
                low = grp.casefold()
                if not _token_in_corpus(low, corpus_tokens, entity_tokens):
                    _add_gap(low)

    return gaps


def _is_factual_clause_grounded(
    clause: str,
    *,
    corpus: tuple[Any, ...],
    is_roast: bool = False,
) -> bool:
    return not _clause_grounding_gaps(clause, corpus=corpus, is_roast=is_roast)


_ABBREV_DOT_MASK_RE = re.compile(
    r"\b(?:(?:No|Inc|Ltd|Co|Corp|St|Mr|Mrs|Ms|Dr|Prof|Rev|Jr|Sr|Jan|Feb|Mar|Apr|Aug|Sept?|Oct|Nov|Dec|U\.S\.A|U\.S|U\.K|E\.U|U\.N|D\.C)|(?:vs|etc|approx|e\.g|i\.e|a\.m|p\.m))\.",
)


def _split_grounding_clauses(text: str) -> list[str]:
    """Split context/roast text into sentences without breaking inside abbreviations."""
    raw = str(text or "").strip()
    if not raw:
        return []
    masked = _ABBREV_DOT_MASK_RE.sub(lambda m: m.group(0).replace(".", "\x00"), raw)
    return [c.replace("\x00", ".").strip() for c in re.split(r"(?<=[.!?])\s+|\n+", masked) if c.strip()]


def _check_ancillary_fact_grounding(
    template: Mapping[str, Any],
    *,
    market_details: Mapping[int, Mapping[str, Any]],
) -> Optional[str]:
    """Ensure factual claims in context/sub and roasts are grounded in supplied facts."""
    corpus = _card_supplied_fact_corpus(template, market_details)
    # Refuse context that asserts a completed result on the market's own subject/target
    # (e.g., "The Rovers won the Tavora Cup on December 20, 2025." for an open win market).
    for mid in _referenced_market_ids(template):
        detail = market_details.get(mid)
        if not isinstance(detail, Mapping):
            continue
        m_name = str(detail.get("name") or "")
        m_year_m = _HISTORICAL_YEAR_RE.search(m_name)
        m_entities = {
            t.casefold()
            for t in re.findall(r"[A-Za-z]{4,}", m_name)
            if t.casefold() not in _NON_ENTITY_TITLE_WORDS
        }
        for line in _context_lines(template):
            for clause_str in _split_grounding_clauses(line):
                spoiler_clause_str = re.sub(
                    r"\b(?:(?:last|never|previously|formerly)\s+(?:"
                    + "|".join(sorted(_RESULT_CLAIM_VERBS))
                    + r")|(?:has|have|had)\s+(?:not|never)\s+(?:"
                    + "|".join(sorted(_RESULT_CLAIM_VERBS))
                    + r"))\b",
                    " ",
                    clause_str,
                    flags=re.I,
                )
                clause_tokens = {
                    t.casefold() for t in re.findall(r"[A-Za-z]+", spoiler_clause_str)
                }
                outcome_verb_hit = any(
                    m.group(1).casefold() not in _NON_RESULT_PRE_OUTCOME_WORDS
                    and not _is_gerund_negated_sufficiency_clause(spoiler_clause_str, m)
                    for m in _OUTCOME_NOUN_OBJECT_RE.finditer(spoiler_clause_str)
                )
                outcome_claim_m = (
                    _COMPLETED_OUTCOME_CLAIM_RE.search(spoiler_clause_str)
                    or outcome_verb_hit
                )
                if (clause_tokens & _RESULT_CLAIM_VERBS) or outcome_claim_m:
                    c_years = set(_HISTORICAL_YEAR_RE.findall(spoiler_clause_str))
                    entity_hits = len(clause_tokens & m_entities)
                    same_target = entity_hits >= (1 if outcome_claim_m else 2)
                    target_year_claim = (not c_years) or (
                        m_year_m is not None and m_year_m.group(0) in c_years
                    )
                    if same_target and target_year_claim:
                        return "context_ungrounded_fact"

    for line in _context_lines(template):
        for clause_str in _split_grounding_clauses(line):
            if not _is_factual_clause_grounded(
                clause_str, corpus=corpus, is_roast=False
            ):
                return "context_ungrounded_fact"

    if str(template.get("kind") or "").strip() == "chance":
        for field_name in ("roastHigh", "roastLow"):
            raw = str(template.get(field_name) or "").strip()
            if not raw:
                continue
            for clause_str in _split_grounding_clauses(raw):
                if not _is_factual_clause_grounded(
                    clause_str, corpus=corpus, is_roast=True
                ):
                    return "roast_ungrounded_fact"
    return None


def _fallback_decided_by_context(
    template: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]],
) -> Optional[str]:
    """Build a plain date-based context line from supplied resolution dates, or return None."""
    end_dates: list[date] = []
    for mid in _referenced_market_ids(template):
        detail = market_details.get(mid)
        if not isinstance(detail, Mapping):
            return None
        end_d = _market_end_date(detail)
        if end_d is None:
            return None
        end_dates.append(end_d)
    if not end_dates or len(set(end_dates)) != 1:
        return None
    end_d = end_dates[0]
    return f"Decided by {calendar.month_name[end_d.month]} {end_d.day}, {end_d.year}."


_DATE_ONLY_FALLBACK_CONTEXT_RE = re.compile(
    r"^decided\s+by\s+[a-z]+\s+\d{1,2},\s+\d{4}\.?$", re.IGNORECASE
)


def _ungrounded_context_clauses(
    template: Mapping[str, Any],
    *,
    market_details: Mapping[int, Mapping[str, Any]],
) -> list[str]:
    """Return ungrounded factual clauses in `template['context']`."""
    corpus = _card_supplied_fact_corpus(template, market_details)
    context_raw = str(template.get("context") or "").strip()
    if not context_raw:
        return []
    return [
        clause_str
        for clause_str in _split_grounding_clauses(context_raw)
        if not _is_factual_clause_grounded(clause_str, corpus=corpus, is_roast=False)
    ]


def ground_ancillary_copy(
    template: Mapping[str, Any],
    *,
    market_details: Mapping[int, Mapping[str, Any]],
    allow_date_fallback: bool = False,
) -> Optional[dict[str, Any]]:
    """Return a copy with nonfactual fallback for ungrounded roasts; reject ungrounded context by default."""
    updated = dict(template)
    corpus = _card_supplied_fact_corpus(updated, market_details)
    kind = str(updated.get("kind") or "").strip()

    if _ungrounded_context_clauses(updated, market_details=market_details):
        if not allow_date_fallback:
            return None
        fallback_context = _fallback_decided_by_context(updated, market_details)
        if fallback_context is None:
            return None
        updated["context"] = fallback_context

    sub_raw = str(updated.get("sub") or "").strip()
    if sub_raw and any(
        not _is_factual_clause_grounded(clause_str, corpus=corpus, is_roast=False)
        for clause_str in _split_grounding_clauses(sub_raw)
    ):
        updated.pop("sub", None)

    if kind == "chance":
        fallback_roasts = {
            "roastHigh": "{n} said {g}%. Bold call on this one.",
            "roastLow": "{n} said {g}%. Not buying the hype on this one.",
        }
        for field_name, fallback in fallback_roasts.items():
            raw = str(updated.get(field_name) or "").strip()
            if raw and any(
                not _is_factual_clause_grounded(clause_str, corpus=corpus, is_roast=True)
                for clause_str in _split_grounding_clauses(raw)
            ):
                updated[field_name] = fallback
    return updated


def _cross_market_pair_ids(template: Mapping[str, Any]) -> Optional[tuple[int, int]]:
    """Return `(mid_a, mid_b)` when `template` is a cross-market `versus` card, else None."""
    if str(template.get("kind") or "").strip() != "versus":
        return None
    opts = template.get("options") or ()
    if not isinstance(opts, Sequence) or isinstance(opts, (str, bytes)) or len(opts) != 2:
        return None
    mids: list[int] = []
    for opt in opts:
        if not isinstance(opt, Mapping) or opt.get("market_id") is None:
            return None
        try:
            mids.append(int(opt["market_id"]))
        except (TypeError, ValueError):
            return None
    if len(set(mids)) != 2:
        return None
    return mids[0], mids[1]


def _is_two_worlds_card(
    template: Mapping[str, Any], market_details: Mapping[int, Mapping[str, Any]]
) -> bool:
    """True when a two-market ``versus`` card sets two household claims from different worlds side by side.

    Reads the markets' own names and categories, never the card's copy, so wording can't earn it.
    """
    pair = _cross_market_pair_ids(template)
    if pair is None:
        return False
    sides: list[str] = []
    categories: list[str] = []
    for mid in pair:
        detail = market_details.get(mid)
        if not isinstance(detail, Mapping):
            return False
        name = str(detail.get("name") or "")
        category = str(detail.get("category") or "")
        sport_category = str(detail.get("llm_sport_category") or detail.get("sport_category") or "")
        sides.extend((name, _classify_market_topic(name, category, sport_category)))
        categories.append(sport_category or category)
    return is_two_worlds_pair(*sides, category_a=categories[0], category_b=categories[1])


def _normalize_versus_options_market_id(template: Mapping[str, Any]) -> dict[str, Any]:
    """Copy top-level ``market_id`` onto ``versus`` options that omit it."""
    card = dict(template)
    if str(card.get("kind") or "").strip() != "versus" or card.get("market_id") is None:
        return card
    try:
        top_mid = int(card["market_id"])
    except (TypeError, ValueError):
        return card
    raw_opts = card.get("options")
    if not isinstance(raw_opts, Sequence) or isinstance(raw_opts, (str, bytes)):
        return card
    norm_opts: list[Any] = []
    for opt in raw_opts:
        if isinstance(opt, Mapping) and opt.get("market_id") is None:
            norm_opts.append({**dict(opt), "market_id": top_mid})
        else:
            norm_opts.append(opt)
    card["options"] = norm_opts
    return card


def validate_written_card(
    template: Mapping[str, Any],
    *,
    expected_step: str,
    market_details: Mapping[int, Mapping[str, Any]],
    reference_time: datetime,
    day_seed: str,
    played_fps: Mapping[str, Any] | set[str],
    allowed_candidate_outcomes: Optional[Mapping[int, set[str]]] = None,
    used_market_ids: Optional[set[int]] = None,
    used_subject_keys: Optional[set[str]] = None,
    recent_clusters: set[str] | frozenset[str] = frozenset(),
    allow_recent: bool = False,
    reasons_out: Optional[list[str]] = None,
    reserved_stories: Optional[Any] = None,
    approved_pairs: Optional[frozenset[tuple[int, int]] | set[tuple[int, int]]] = None,
    enforce_pairing_groups: bool = False,
) -> bool:
    """Validate a primary, or a reserve with only the prior-days cooldown relaxed."""
    template = _normalize_versus_options_market_id(template)

    def _reject(reason: str) -> bool:
        if reasons_out is not None:
            reasons_out.append(reason)
        return False

    kind = str(template.get("kind") or "").strip()
    if kind not in ALLOWED_KINDS:
        return _reject("invalid_kind")
    allowed_for_step = {
        "easy": {"side", "versus"},
        "medium": {"four", "leader"},
        "hard": {"chance"},
    }.get(expected_step, set())
    if kind not in allowed_for_step:
        return _reject("wrong_step_kind")

    topic = str(template.get("topic") or "").strip()
    if topic not in ALLOWED_TOPICS:
        return _reject("invalid_topic")

    prompt = str(template.get("prompt") or "").strip()
    short = str(template.get("short") or "").strip()
    context = str(template.get("context") or "").strip()
    emoji = str(template.get("emoji") or "").strip()
    if not prompt or not short or not context or not emoji:
        return _reject("missing_copy_field")
    if len(prompt) > LONGEST_LINE or len(short) > LONGEST_LINE:
        return _reject("copy_too_long")
    from app.utils.guess_review_score_cards import (
        is_low_end_review_leader_prompt,
        parse_review_sequel_prompt,
        validate_review_score_card,
    )

    if kind in ("side", "four", "chance") and _prompt_is_question(prompt):
        if parse_review_sequel_prompt(prompt) is None:
            return _reject("statement_is_a_question")
    if kind == "leader":
        if not leader_prompt_is_valid(prompt):
            return _reject("leader_prompt_wrong_form")
        if not is_low_end_review_leader_prompt(prompt):
            top_mid = template.get("market_id")
            if top_mid is None:
                return _reject("missing_leader_market_id")
            for opt in template.get("options") or ():
                if (
                    isinstance(opt, Mapping)
                    and opt.get("market_id") is not None
                    and int(opt["market_id"]) != int(top_mid)
                ):
                    return _reject("leader_cross_market_not_allowed")
    if kind == "versus" and not versus_prompt_is_valid(prompt):
        return _reject("versus_prompt_wrong_form")
    if kind == "versus" and _cross_market_pair_ids(template) is None:
        v_opts = [o for o in (template.get("options") or ()) if isinstance(o, Mapping)]
        if len(v_opts) == 2:
            o0 = str(v_opts[0].get("outcome_name") or "").strip()
            o1 = str(v_opts[1].get("outcome_name") or "").strip()
            if o0 and o1 and o0.casefold() == o1.casefold():
                return _reject("duplicate_versus_outcome")
            if {o0.casefold(), o1.casefold()} == {"yes", "no"}:
                return _reject("versus_complement_outcomes")
    if (enforce_pairing_groups or approved_pairs is not None) and _cross_market_pair_ids(template) is not None:
        _, pair_faults = validate_sheet_v3_pair_card(
            template,
            market_details=market_details,
            approved_pairs=approved_pairs,
            enforce_relation_classification=enforce_pairing_groups,
        )
        if _is_two_worlds_card(template, market_details):
            pair_faults = _without_relation_faults(pair_faults)
        if pair_faults:
            first_fault = pair_faults[0]
            if first_fault == "R17:pair_no_exact_grade":
                return _reject("pair_not_owner_approved")
            if first_fault.startswith("R01:"):
                return _reject("pair_deadline_difference_hidden")
            if first_fault.startswith("R02:"):
                return _reject("pair_tie_asymmetry_hidden")
            return _reject(first_fault)

    subject_texts = _all_card_strings(template)
    if any(has_banned_reader_language(txt) for txt in subject_texts):
        return _reject("banned_reader_language")

    for line in _context_lines(template):
        if _DATE_ONLY_FALLBACK_CONTEXT_RE.match(line.strip()):
            return _reject("context_date_only_fallback")
        if has_context_lean_language(line):
            return _reject("context_gives_away_lean")
        if _context_names_partial_options(template, line, market_details=market_details):
            return _reject("context_names_partial_options")

    ref_mids = _referenced_market_ids(template)
    subject_cats: list[str] = []
    ungraded_subject_cats: list[str] = []
    for mid in ref_mids:
        detail = market_details.get(mid)
        if isinstance(detail, Mapping):
            if detail.get("name"):
                subject_texts.append(str(detail["name"]))
            cat = " ".join(
                str(detail.get(k) or "").strip()
                for k in ("llm_sport_category", "sport_category", "category")
                if detail.get(k)
            )
            if cat:
                subject_cats.append(cat)
                if not bool(detail.get("owner_great")):
                    ungraded_subject_cats.append(cat)
    if is_disallowed_daily_subject(
        *subject_texts,
        category=" ".join(subject_cats),
        skip_category_label=False,
        label_category=" ".join(ungraded_subject_cats),
    ):
        return _reject("disallowed_subject")
    if reserved_stories is not None:
        from app.utils.oddly_fun_spoiler_guard import template_conflicts_with_reservation

        if template_conflicts_with_reservation(
            template, reserved_stories, market_details=market_details
        ):
            return _reject("reserved_by_reminder_mail")

    if kind in ("side", "four", "chance"):
        src = template.get("source")
        if isinstance(src, Mapping) and src.get("market_id") is not None:
            mid = int(src["market_id"])
            if _is_ladder_slice_claim(market_details.get(mid) or {}, str(src.get("outcome_name") or "")):
                return _reject("ladder_slice")
    elif kind == "versus":
        for opt in template.get("options") or ():
            if isinstance(opt, Mapping) and opt.get("market_id") is not None:
                mid = int(opt["market_id"])
                if _is_ladder_slice_claim(market_details.get(mid) or {}, str(opt.get("outcome_name") or "")):
                    return _reject("ladder_slice")

    if used_market_ids and any(mid in used_market_ids for mid in ref_mids):
        return _reject("duplicate_day_market")
    if used_subject_keys:
        subj_keys = _card_subject_keys(template, market_details)
        if subj_keys & used_subject_keys:
            return _reject("duplicate_day_subject")
    if used_market_ids:
        keys = story_clusters(template, market_details)
        if any(
            not keys.isdisjoint(story_clusters({"market_id": mid}, market_details))
            for mid in used_market_ids
        ):
            return _reject("duplicate_day_cluster")

    claim_fp = card_claim_fingerprint(template)
    tmpl_fp = template_content_fingerprint(template)
    if claim_fp in played_fps or tmpl_fp in played_fps:
        return _reject("already_played_card")
    recent_clusters = _recent_keys(played_fps, recent_clusters)
    if (
        not allow_recent
        and recent_clusters
        and not story_clusters(template, market_details).isdisjoint(recent_clusters)
    ):
        return _reject("recent_story_cluster")

    if kind == "chance":
        high_err = validate_roast_line(
            str(template.get("roastHigh") or ""), prompt=prompt, short=short
        )
        if high_err:
            return _reject(high_err)
        low_err = validate_roast_line(
            str(template.get("roastLow") or ""), prompt=prompt, short=short
        )
        if low_err:
            return _reject(low_err)

    truth_err = _check_truth_grounding(
        template, prompt=prompt, short=short, market_details=market_details
    )
    if truth_err:
        return _reject(truth_err)

    ancillary_err = _check_ancillary_fact_grounding(
        template, market_details=market_details
    )
    if ancillary_err:
        return _reject(ancillary_err)

    exact_err = _check_exact_outcome_names(
        template,
        market_details=market_details,
        allowed_candidate_outcomes=allowed_candidate_outcomes,
    )
    if exact_err:
        return _reject(exact_err)

    sheet_v3_errs = daily_writer_sheet_v3_faults(
        template,
        market_details=market_details,
    )
    if sheet_v3_errs:
        return _reject(sheet_v3_errs[0])

    live_reasons: list[str] = []
    template_with_id = (
        template
        if template.get("id")
        else {**dict(template), "id": f"w_{expected_step[0]}_{tmpl_fp}"}
    )
    outcome = resolve_card_from_markets(
        template_with_id,
        market_details,
        reference_time,
        day_seed=day_seed,
        refusal_reasons_out=live_reasons,
    )
    if outcome is None:
        return _reject(live_reasons[0] if live_reasons else "unplayable_market")

    review_err = validate_review_score_card(template, market_details=market_details)
    if review_err:
        return _reject(review_err)

    option_claims = [
        str(opt.get("label") or "").strip()
        for opt in (template.get("options") or ())
        if isinstance(opt, Mapping) and str(opt.get("label") or "").strip()
    ]
    ctx_req_faults = writer_context_requirement_faults(
        prompt, context, extra_claim_texts=option_claims
    )
    if ctx_req_faults:
        return _reject(ctx_req_faults[0])

    return True


def is_our_card_design(template: Mapping[str, Any]) -> bool:
    """Return True when the card is an original Bain Luck angle (not plain restatement)."""
    kind = str(template.get("kind") or "")
    if kind in ("versus", "leader"):
        return True
    if bool(template.get("ours")):
        return True
    angle = str(template.get("angle") or "").strip().casefold()
    return angle in ("comparison", "which_is_higher")


def compute_restatement_share(day_entry: Mapping[str, Any]) -> tuple[float, int, int]:
    """Return `(plain_restatement_share, our_cards_count, total_primaries)` for `day_entry`."""
    step_cards = day_entry.get("step_cards") or {}
    total = 0
    ours = 0
    for step_key in ("easy", "medium", "hard"):
        for tmpl in step_cards.get(step_key) or ():
            if not isinstance(tmpl, Mapping):
                continue
            total += 1
            if is_our_card_design(tmpl):
                ours += 1
    if total == 0:
        return 1.0, 0, 0
    return round((total - ours) / total, 4), ours, total


def _uncovered_floor_topics(day_entry: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    """Return missing same-step reserves for topics with exactly three primaries."""
    mains = day_entry.get("step_cards") or {}
    spares = day_entry.get("spares") or {}
    counts = {topic: 0 for topic in ALLOWED_TOPICS}
    for cards in mains.values():
        for card in cards:
            topic = card.get("topic")
            if topic in counts:
                counts[topic] += 1

    missing: dict[str, tuple[str, ...]] = {}
    for step, kinds in STEP_DESIRED_KINDS.items():
        slots = [c.get("topic") for c in mains.get(step, ())]
        covered = {
            c.get("topic") for c in spares.get(step, ()) if c.get("kind") in kinds
        }
        gaps = [
            topic
            for topic, count in counts.items()
            if count == 3 and topic in slots and topic not in covered
        ]
        if gaps:
            missing[step] = tuple(sorted(gaps, key=slots.count, reverse=True))
    return missing


def _prioritize_spare_topics(
    entries: Sequence[dict[str, Any]],
    topics: Sequence[str],
    *,
    candidates_by_id: Mapping[int, Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Bring one eligible entry per gap forward, keeping all other choices in order."""
    remaining = list(entries)
    preferred = []
    for topic in topics:
        for idx, entry in enumerate(remaining):
            if candidates_by_id is None:
                match = entry.get("topic") == topic
            else:
                match = any(
                    (candidate.get("t") or candidate.get("topic")) == topic
                    for mid in _plan_entry_market_ids(entry)
                    if (candidate := candidates_by_id.get(mid))
                )
            if match:
                preferred.append(remaining.pop(idx))
                break
    return preferred + remaining


def _assemble_day_entry(
    validated_by_step: Mapping[str, list[dict[str, Any]]],
    *,
    day_pt: date,
    market_details: Mapping[int, Mapping[str, Any]],
    reference_time: datetime,
    failure_out: Optional[dict[str, str]] = None,
    avoid_main_market_ids: Optional[set[int]] = None,
    max_daily_pairs: Optional[int] = None,
    approved_pairs: Optional[frozenset[tuple[int, int]]] = None,
    lead_card_id: Optional[str] = None,
    recent_clusters: set[str] | frozenset[str] = frozenset(),
) -> Optional[dict[str, Any]]:
    """Select 15 primaries + spares from `validated_by_step` satisfying pack invariants.

    The day's two-market card is, in this order: a pair in ``approved_pairs`` (the owner's Great
    grades), then a pair from two different worlds. A pair from two worlds is card 1. When no set
    holds together with such a pair in it, the set is built as if none had been written.
    ``lead_card_id`` names a card picked by hand for the day, which is card 1 ahead of all these.
    """
    avoid_main_set = avoid_main_market_ids or set()
    pairs = {
        str(c["id"]): (tuple(sorted(ids)), _is_two_worlds_card(c, market_details))
        for c in validated_by_step.get("easy") or ()
        if c.get("id") and (ids := _cross_market_pair_ids(c)) and not avoid_main_set.intersection(ids)
    }
    great_ids = {cid for cid, (ids, _) in pairs.items() if ids in (approved_pairs or ())}
    two_worlds_ids = {cid for cid, (_, two_worlds) in pairs.items() if two_worlds}
    preferences = (
        ({lead_card_id} if lead_card_id else set(), True),
        (great_ids & two_worlds_ids, True),
        (great_ids, False),
        (two_worlds_ids - great_ids, True),
    )
    # A short step must not lift the cooldown on another step. Start with
    # fresh mains wherever five are available. If topic or pack constraints
    # prevent that, retry with recent stories last and all hard checks intact.
    fresh_steps: set[str] = set()
    if recent_clusters:
        for step, cards in validated_by_step.items():
            fresh = sum(story_clusters(c, market_details).isdisjoint(recent_clusters) for c in cards)
            if 5 <= fresh < len(cards):
                fresh_steps.add(step)
    for protected in ((fresh_steps, set()) if fresh_steps else (set(),)):
        for wanted_ids, leads in (*preferences, (None, False)):
            if wanted_ids is not None and not wanted_ids:
                continue
            entry = _build_day_entry(
                validated_by_step,
                day_pt=day_pt,
                market_details=market_details,
                reference_time=reference_time,
                failure_out=failure_out if wanted_ids is None and not protected else None,
                avoid_main_market_ids=avoid_main_market_ids,
                max_daily_pairs=max_daily_pairs,
                wanted_pair_ids=frozenset(wanted_ids or ()),
                pair_leads=leads,
                recent_clusters=recent_clusters,
                fresh_steps=protected,
            )
            if entry is not None:
                return entry
    return None


def _build_day_entry(
    validated_by_step: Mapping[str, list[dict[str, Any]]],
    *,
    day_pt: date,
    market_details: Mapping[int, Mapping[str, Any]],
    reference_time: datetime,
    failure_out: Optional[dict[str, str]] = None,
    avoid_main_market_ids: Optional[set[int]] = None,
    max_daily_pairs: Optional[int] = None,
    wanted_pair_ids: frozenset[str] = frozenset(),
    pair_leads: bool = False,
    recent_clusters: set[str] | frozenset[str] = frozenset(),
    fresh_steps: set[str] | frozenset[str] = frozenset(),
) -> Optional[dict[str, Any]]:
    """Build one set. With ``wanted_pair_ids``, one of those pairs is in the finished set, and is
    card 1 when ``pair_leads``; None when the set can't hold it.
    """
    avoid_main_set = avoid_main_market_ids or set()
    day_str = day_pt.isoformat()
    pools: dict[str, list[dict[str, Any]]] = {
        step_key: [copy.deepcopy(c) for c in validated_by_step.get(step_key) or ()]
        for step_key in ("easy", "medium", "hard")
    }
    clusters = {id(c): story_clusters(c, market_details) for pool in pools.values() for c in pool}
    cooling = {key for key, tags in clusters.items() if not tags.isdisjoint(recent_clusters)}
    reserve_only_ids = {id(c) for step in fresh_steps for c in pools[step] if id(c) in cooling}
    for step_key in ("easy", "medium", "hard"):
        eligible_primary_count = sum(
            1
            for c in pools[step_key]
            if not (avoid_main_set and any(mid in avoid_main_set for mid in _referenced_market_ids(c)))
            and id(c) not in reserve_only_ids
        )
        if eligible_primary_count < 5:
            if failure_out is not None:
                failure_out["step"] = step_key
                failure_out["reason"] = (
                    f"pack builder needs at least 5 validated cards for step '{step_key}'"
                )
            return None

    chosen_primaries: dict[str, list[dict[str, Any]]] = {"easy": [], "medium": [], "hard": []}
    used_claim_fps: set[str] = set()
    used_market_ids: set[int] = set()
    used_subject_keys: set[str] = set()
    used_clusters: set[str] = set()
    families = {id(c): template_family_key(c, market_details) for pool in pools.values() for c in pool}
    used_families: set[str] = set()
    selected_cross_market_pairs = 0
    topic_counts = {t: 0 for t in ALLOWED_TOPICS}

    def _cand_is_fresh(cand: Mapping[str, Any], allowed_kinds: set[str]) -> bool:
        if clusters[id(cand)] & used_clusters or id(cand) in reserve_only_ids:
            return False
        if families[id(cand)] in used_families or card_claim_fingerprint(cand) in used_claim_fps:
            return False
        if cand.get("kind") not in allowed_kinds:
            return False
        if max_daily_pairs is not None and _cross_market_pair_ids(cand) is not None:
            if selected_cross_market_pairs >= max_daily_pairs:
                return False
        mids = _referenced_market_ids(cand)
        if avoid_main_set and any(mid in avoid_main_set for mid in mids):
            return False
        if any(mid in used_market_ids for mid in mids):
            return False
        if _card_subject_keys(cand, market_details) & used_subject_keys:
            return False
        return True

    from app.utils.live_taste_model import (
        is_live_taste_scoring_enabled,
        score_daily_card_taste,
    )

    taste_enabled = is_live_taste_scoring_enabled()

    step_families = [[families[id(c)] for c in pool] for pool in pools.values()]
    for step_index, step_key in enumerate(pools):
        desired_kinds = list(STEP_DESIRED_KINDS[step_key])
        if step_key == "easy" and wanted_pair_ids:
            # Take the wanted pair first, so no other card can use up its markets or subjects.
            desired_kinds.remove("versus")
            desired_kinds.insert(0, "versus")
        for target_kind in desired_kinds:
            allowed = (
                {"side", "versus"}
                if step_key == "easy"
                else ({"four", "leader"} if step_key == "medium" else {"chance"})
            )
            required = required_template_families(step_families[step_index + 1:], used_families)
            available = [c for c in pools[step_key] if _cand_is_fresh(c, allowed)]
            if required:
                available = [c for c in available if families[id(c)] not in required] or available
            candidates = [c for c in available if c.get("kind") == target_kind] or available
            if step_key == "easy" and wanted_pair_ids and not chosen_primaries["easy"]:
                candidates = [c for c in available if str(c.get("id") or "") in wanted_pair_ids]
            if not candidates:
                if failure_out is not None:
                    failure_out["step"] = step_key
                    failure_out["reason"] = f"pack builder needs distinct cards for step '{step_key}'"
                return None

            min_tc = min(topic_counts.values())
            candidates.sort(
                key=lambda c: (
                    0 if topic_counts.get(str(c.get("topic")), 0) < 3 else 1,
                    id(c) in cooling,
                    topic_counts.get(str(c.get("topic")), 0) - min_tc,
                    -round(score_daily_card_taste(c), 4) if taste_enabled else 0.0,
                    str(c.get("id") or ""),
                )
            )
            pick = candidates[0]
            if family := families[id(pick)]:
                used_families.add(family)
            used_claim_fps.add(card_claim_fingerprint(pick))
            used_market_ids.update(_referenced_market_ids(pick))
            used_clusters.update(clusters[id(pick)])
            used_subject_keys.update(_card_subject_keys(pick, market_details))
            if _cross_market_pair_ids(pick) is not None:
                selected_cross_market_pairs += 1
            chosen_primaries[step_key].append(pick)
            t = str(pick.get("topic") or "")
            if t in topic_counts:
                topic_counts[t] += 1

    # Under R22 / 839: A, count mains + spares together when capping cross-market pairs in the Daily set.
    floor_topics = _uncovered_floor_topics({"step_cards": chosen_primaries})
    spares_out: dict[str, list[dict[str, Any]]] = {}
    # Reserve families across the whole set. A spare must not block its
    # own promotion when we check it against the primaries below.
    reserved_families = used_families.copy()
    reserved_clusters = used_clusters.copy()
    total_pairs_in_set = selected_cross_market_pairs
    for step_key in ("easy", "medium", "hard"):
        prim_fps = {card_claim_fingerprint(c) for c in chosen_primaries[step_key]}
        eligible = [
            c
            for c in pools[step_key]
            if c.get("kind") in STEP_DESIRED_KINDS[step_key]
            and families[id(c)] not in reserved_families
            and clusters[id(c)].isdisjoint(reserved_clusters)
            and card_claim_fingerprint(c) not in prim_fps
        ]
        eligible.sort(key=lambda c: id(c) in cooling)
        # Spend scarce pair slots on uncovered topics before duplicating other coverage.
        floor = floor_topics.get(step_key, ())
        if floor:
            singles = {
                c.get("topic") for c in eligible if _cross_market_pair_ids(c) is None
            }
            priority = sorted(floor, key=lambda topic: topic in singles)
            eligible = _prioritize_spare_topics(eligible, priority)
        kept_spares: list[dict[str, Any]] = []
        for c in eligible:
            if families[id(c)] in reserved_families or clusters[id(c)] & reserved_clusters:
                continue
            if max_daily_pairs is not None and _cross_market_pair_ids(c) is not None:
                if total_pairs_in_set >= max_daily_pairs:
                    continue
                total_pairs_in_set += 1
            if family := families[id(c)]:
                reserved_families.add(family)
            reserved_clusters.update(clusters[id(c)])
            kept_spares.append(c)
        spares_out[step_key] = kept_spares

    wanted_id = ""
    if wanted_pair_ids:
        easy = chosen_primaries["easy"]
        wanted_id = str(easy[0]["id"])
        if not pair_leads:
            # Its usual place: a step has one-market cards on both sides of each `versus`.
            easy[0], easy[1] = easy[1], easy[0]

    # Ensure consecutive `ours` cards do not collide in order.
    candidate_entry = {
        "steps": copy.deepcopy(DEFAULT_STEPS_META),
        "topics": list(ALLOWED_TOPICS),
        "step_cards": chosen_primaries,
        "spares": spares_out,
    }
    if wanted_id:
        arranged = _entry_holding_pair(
            candidate_entry,
            wanted_id,
            leads=pair_leads,
            day_pt=day_pt,
            market_details=market_details,
            reference_time=reference_time,
            card_score=score_daily_card_taste if taste_enabled else None,
            skip_spares=reserve_only_ids,
        )
        if arranged is None:
            return None
        candidate_entry = arranged
        chosen_primaries, spares_out = arranged["step_cards"], arranged["spares"]
        # A spare may have stood in for a main, so count the mains again.
        topic_counts = {t: 0 for t in ALLOWED_TOPICS}
        for main in (c for cards in chosen_primaries.values() for c in cards):
            topic_counts[main["topic"]] += 1
            used_claim_fps.add(card_claim_fingerprint(main))
            used_market_ids.update(_referenced_market_ids(main))
            used_subject_keys.update(_card_subject_keys(main, market_details))
    try:
        build_daily_pack(day_pt, candidate_entry, market_details, reference_time)
    except Exception as exc:
        msg = str(exc)
        logger.info("Written candidate pack for %s did not satisfy pack invariants: %s", day_str, msg)
        if failure_out is not None:
            match = re.search(r"step '(easy|medium|hard)'", msg)
            failed_step = match.group(1) if match else ("easy" if "Easy step" in msg else "")
            if failed_step == "medium":
                plain_reason = (
                    "pack builder could not fit step 'medium': include a playable 'leader' and spread 'four' card answers "
                    "across >10%, >20%, and >30% (not clustered at <=10%) so cards can take different answer positions"
                )
            elif failed_step == "easy" and "<50" in msg:
                plain_reason = (
                    "pack builder could not fit step 'easy': include 'side' cards on both "
                    "sides of 50% (at least one <50% and one >50%)"
                )
            elif "ours count" in msg or "ours cards" in msg:
                failed_step = "easy"
                plain_reason = (
                    "pack builder could not fit step 'easy': include at least one valid 'versus' card "
                    "(>= 8 pts gap, comparing 2 distinct named contenders in one multi-outcome market "
                    "or at most 1 comparable two-market pair)"
                )
            else:
                label = f"step '{failed_step}'" if failed_step else "the pack"
                plain_reason = f"pack builder could not fit {label}: {msg}"
            failure_out["step"] = failed_step
            failure_out["reason"] = plain_reason
        return None
    # A spare in a different step cannot fill the missing slot. Where possible,
    # promote it in its own step instead, leaving four primaries in that topic.
    # The displaced primary stays in the set, so the whole-set pair cap holds.
    gaps = _uncovered_floor_topics(candidate_entry)
    for topic in dict.fromkeys(t for missing in gaps.values() for t in missing):
        options = [
            (step, spare_idx, slot)
            for step, cards in spares_out.items()
            for spare_idx, spare in enumerate(cards)
            if spare.get("topic") == topic
            and _cand_is_fresh(spare, set(STEP_DESIRED_KINDS[step]))
            for slot, main in enumerate(chosen_primaries[step])
            if topic_counts[main["topic"]] > 3 and str(main.get("id") or "") != wanted_id
        ]

        def _promotion_order(option: tuple[str, int, int]) -> tuple[bool, int, int]:
            step, spare_idx, slot = option
            main = chosen_primaries[step][slot]
            return (
                main["kind"] != spares_out[step][spare_idx]["kind"],
                -topic_counts[main["topic"]],
                -slot,
            )

        for step, spare_idx, slot in sorted(options, key=_promotion_order):
            mains = list(chosen_primaries[step])
            reserves = list(spares_out[step])
            mains[slot], reserves[spare_idx] = reserves[spare_idx], mains[slot]
            trial = {
                **candidate_entry,
                "step_cards": {**chosen_primaries, step: mains},
                "spares": {**spares_out, step: reserves},
            }
            # Never shift an uncovered floor to the donor topic, or let a
            # second spare silently undo the proposed change during validation.
            donor_topic = reserves[spare_idx]["topic"]
            if any(
                donor_topic in missing
                for missing in _uncovered_floor_topics(trial).values()
            ):
                continue
            try:
                build_daily_pack(
                    day_pt,
                    {**trial, "spares": {}, "_check_writing": True},
                    market_details,
                    reference_time,
                )
            except GuessEditionUnavailableError:
                continue
            chosen_primaries[step] = mains
            spares_out[step] = reserves
            topic_counts[topic] += 1
            topic_counts[donor_topic] -= 1
            used_claim_fps.add(card_claim_fingerprint(mains[slot]))
            used_market_ids.update(_referenced_market_ids(mains[slot]))
            used_subject_keys.update(_card_subject_keys(mains[slot], market_details))
            break

    if taste_enabled and not wanted_id and len(chosen_primaries["easy"]) > 1:
        easy_cards = chosen_primaries["easy"]
        opener_taste = score_daily_card_taste(easy_cards[0])
        ranked_indices = sorted(
            range(1, len(easy_cards)),
            key=lambda idx: (-score_daily_card_taste(easy_cards[idx]), idx),
        )
        for idx in ranked_indices:
            if score_daily_card_taste(easy_cards[idx]) <= opener_taste:
                break
            # Two-worlds openers have their own path above. A taste swap must
            # still respect the relationship check for an ordinary pair.
            if _cross_market_pair_ids(easy_cards[idx]) is not None:
                _, faults = validate_sheet_v3_pair_card(easy_cards[idx], market_details=market_details)
                if faults:
                    continue
            trial_easy = list(easy_cards)
            trial_easy[0], trial_easy[idx] = trial_easy[idx], trial_easy[0]
            trial_entry = {
                **candidate_entry,
                "step_cards": {**chosen_primaries, "easy": trial_easy},
            }
            try:
                build_daily_pack(day_pt, trial_entry, market_details, reference_time)
            except Exception:
                continue
            candidate_entry = trial_entry
            break
    return candidate_entry


def _entry_holding_pair(
    entry: dict[str, Any],
    pair_id: str,
    *,
    leads: bool,
    day_pt: date,
    market_details: Mapping[int, Mapping[str, Any]],
    reference_time: datetime,
    card_score: Optional[Callable[[Mapping[str, Any]], float]],
    skip_spares: set[int] | frozenset[int] = frozenset(),
) -> Optional[dict[str, Any]]:
    """Arrange the easy step so the finished set keeps ``pair_id``, or None when nothing does.

    The final check can drop a card for its neighbour (two ``versus`` in a row) or refuse the step
    (every side on one side of 50%). So card 1 is settled first: the pair when it ``leads``, else
    the card with the best score. Then two of the four cards after it change places until the pair
    stays. When no order works, a spare stands in for one other card and the orders are tried again.
    """
    chosen = entry["step_cards"]["easy"]
    spares = entry["spares"]["easy"]
    lineups = [(chosen, spares)]
    for slot, spare in product(range(len(chosen)), range(len(spares))):
        if id(spares[spare]) in skip_spares:
            continue
        if str(chosen[slot]["id"]) != pair_id:
            lineups.append(
                (
                    [spares[spare] if idx == slot else card for idx, card in enumerate(chosen)],
                    [chosen[slot] if idx == spare else card for idx, card in enumerate(spares)],
                )
            )
    for easy, easy_spares in lineups:
        openers = [0]
        if card_score is not None and not leads:
            scores = [card_score(card) for card in easy]
            better = [idx for idx in range(1, len(easy)) if scores[idx] > scores[0]]
            openers = sorted(better, key=lambda idx: (-scores[idx], idx)) + [0]
        for opener in openers:
            opened = list(easy)
            opened[0], opened[opener] = opened[opener], opened[0]
            for i, j in ((0, 0), *combinations(range(1, len(opened)), 2)):
                order = list(opened)
                order[i], order[j] = order[j], order[i]
                trial = {
                    **entry,
                    "step_cards": {**entry["step_cards"], "easy": order},
                    "spares": {**entry["spares"], "easy": easy_spares},
                }
                try:
                    pack, _ = build_daily_pack(day_pt, trial, market_details, reference_time)
                except Exception:
                    continue
                ids = [str(card["id"]) for card in pack["cards"]]
                if ids[0] == pair_id if leads else pair_id in ids:
                    return trial
    return None


_SPORTS_CAT_TOKENS: frozenset[str] = frozenset(
    {
        "sport",
        "sports",
        "basketball",
        "football",
        "baseball",
        "hockey",
        "soccer",
        "tennis",
        "golf",
        "mma",
        "ufc",
        "boxing",
        "racing",
        "f1",
        "olympic",
        "olympics",
        "ncaa",
        "nba",
        "nfl",
        "mlb",
        "nhl",
        "wnba",
        "pga",
        "premier league",
    }
)
_STARS_CAT_TOKENS: frozenset[str] = frozenset(
    {
        "entertainment",
        "culture",
        "pop culture",
        "oscar",
        "oscars",
        "academy award",
        "grammy",
        "emmy",
        "golden globe",
        "film",
        "movie",
        "movies",
        "box office",
        "music",
        "album",
        "celebrity",
        "tv",
        "television",
        "actor",
        "actress",
    }
)


def _classify_market_topic(name: str, category: str, llm_sport_category: str) -> str:
    raw_cat = f"{llm_sport_category or ''} {category or ''}".casefold()
    raw_all = f"{raw_cat} {name or ''}".casefold()
    if any(tok in raw_cat for tok in _SPORTS_CAT_TOKENS) or any(
        re.search(rf"\b{re.escape(tok)}\b", raw_all)
        for tok in ("nba", "nfl", "mlb", "nhl", "wnba", "ufc", "pga", "champions league")
    ):
        return "Sports"
    if any(tok in raw_all for tok in _STARS_CAT_TOKENS):
        return "Stars"
    return "Odd stuff"


_STEP_EXAMPLE_QUOTAS: dict[str, tuple[tuple[str, int], ...]] = {
    "easy": (("side", 2), ("versus", 2)),
    "medium": (("four", 2), ("leader", 2)),
    "hard": (("chance", 4),),
}


def _sanitize_example_card(card: Mapping[str, Any]) -> dict[str, Any]:
    """Strip ids and market ids so weekly schedule cards act strictly as form examples."""
    cleaned: dict[str, Any] = {}
    for key in (
        "kind",
        "topic",
        "prompt",
        "short",
        "context",
        "sub",
        "emoji",
        "extras",
        "roastHigh",
        "roastLow",
    ):
        if key in card and card[key] is not None:
            cleaned[key] = copy.deepcopy(card[key])
    if isinstance(card.get("options"), Sequence) and not isinstance(card.get("options"), (str, bytes)):
        cleaned_opts: list[dict[str, Any]] = []
        for opt in card["options"]:
            if not isinstance(opt, Mapping):
                continue
            row = {
                k: opt[k]
                for k in ("outcome_name", "label", "short", "emoji")
                if k in opt and opt[k] is not None
            }
            if row:
                cleaned_opts.append(row)
        if cleaned_opts:
            cleaned["options"] = cleaned_opts
    return cleaned


def _select_schedule_examples(target_day: date, target_step: str) -> list[dict[str, Any]]:
    """Pick 4 real hand-written cards for `target_step` strictly >=7 days before `target_day`."""
    quotas = _STEP_EXAMPLE_QUOTAS.get(target_step)
    if not quotas:
        return []
    try:
        schedule = load_daily_schedule()
    except Exception:
        return []
    days_map = schedule.get("days") if isinstance(schedule, Mapping) else None
    if not isinstance(days_map, Mapping):
        return []

    cutoff_day = target_day - timedelta(days=7)
    eligible_days: list[tuple[date, str]] = []
    for raw_day in days_map:
        try:
            parsed = date.fromisoformat(str(raw_day))
        except ValueError:
            continue
        if parsed <= cutoff_day:
            eligible_days.append((parsed, str(raw_day)))
    eligible_days.sort(reverse=True)
    if not eligible_days:
        return []

    pools_by_kind: dict[str, list[dict[str, Any]]] = {}
    for _parsed, day_key in eligible_days:
        day_entry = days_map.get(day_key)
        if not isinstance(day_entry, Mapping):
            continue
        step_cards = (day_entry.get("step_cards") or {}).get(target_step) or ()
        for raw_card in step_cards:
            if not isinstance(raw_card, Mapping):
                continue
            k = str(raw_card.get("kind") or "").strip()
            if not k:
                continue
            pools_by_kind.setdefault(k, []).append(_sanitize_example_card(raw_card))

    selected: list[dict[str, Any]] = []
    used_indices: dict[str, int] = {}
    for kind, want in quotas:
        pool = pools_by_kind.get(kind, [])
        take = pool[:want]
        selected.extend(take)
        used_indices[kind] = len(take)
    if len(selected) < 4:
        for kind, pool in pools_by_kind.items():
            idx = used_indices.get(kind, 0)
            while idx < len(pool) and len(selected) < 4:
                selected.append(pool[idx])
                idx += 1
    return selected[:4]


# Cards an earlier try for the same day wrote and passed, kept for the next try. The limits leave every
# step and topic room for new ones, so a lopsided set can still be balanced.
_KEPT_CARDS_PER_STEP = 5
_KEPT_CARDS_PER_TOPIC = 6
_KEPT_CARDS_CHOOSE_RULE = (
    "\n\nSome of this day's cards are already written. `already_written_topics` counts them by topic. Count "
    "them in the balance of >= 3 Sports / Stars / Odd stuff cards, and plan the topics with the fewest first."
)

# The day holds one two-market card (839: A). A hand-picked first question that is one leaves no room
# for another, so a second can never be played, as a main or as a spare.
_DAY_PAIR_TAKEN_CHOOSE_RULE = (
    "\n\nTODAY ONLY, ahead of the two-market advice above: the day's one two-market `\"versus\"` card is "
    "already written. Plan NO two-market entries. In `\"easy\"` plan only `\"side\"` entries and "
    "single-market `\"versus\"` entries."
)
_DAY_PAIR_TAKEN_WRITE_RULE = (
    "\n\nTODAY ONLY, ahead of the two-market advice above: the day's one two-market `\"versus\"` card is "
    "already written. Write NO two-market cards: only `\"side\"` cards and single-market `\"versus\"` cards."
)


def _build_writer_messages(
    *,
    target_day: date,
    target_step: str,
    needed_count: int,
    candidates: Sequence[Mapping[str, Any]],
    planned_cards: Sequence[Mapping[str, Any]] = (),
    already_accepted_market_ids: Sequence[int] = (),
    already_accepted_subjects: Sequence[str] = (),
    recent_rejections: Optional[Mapping[str, int]] = None,
    recent_refused_cards: Sequence[Mapping[str, Any]] = (),
    retry_missing_only: bool = False,
    existing_step_count: int = 0,
    spare_topics_needed: Sequence[str] = (),
    day_pair_taken: bool = False,
) -> list[dict[str, str]]:
    from app.utils.guess_review_score_cards import find_review_score_pair_hints

    step_guidance = {
        "easy": (
            'Write ONLY "easy" step cards: write ALL `count_requested` cards (5 primary + 2 spares = 7 on first call; '
            '4 `"side"` cards — MUST include at least 2 clearly above 58% AND at least 2 clearly below 42% — '
            'and 3 `"versus"` cards with 2 `options` and >= 8 pts gap, `prompt`: `"Which is more likely?"` '
            'or for two films sharing a review-score threshold `"Which has the higher chance of beating N?"` / '
            '`"Which has the higher chance of scoring below N?"` using exact `"Yes"` or `"No"` outcome_name as the threshold math demands). '
            'Write at least 2 single-market head-to-head `"versus"` cards comparing 2 distinct named outcomes from the SAME multi-outcome market '
            '(both `options` carrying the same `"market_id"`, never `"Yes"` vs `"No"`), and at most 1 two-market `"versus"` card '
            '(when `planned_cards` lists 2, write both in that order: the second is a backup), '
            'which opens the day when it sets 2 claims every casual fan knows from different worlds side by side: two different sports, or two different topics '
            '(form only: `"The Dodgers win the 2027 World Series"` beside `"The Spurs win the 2027 NBA championship"`, or a team\'s title beside `"OpenAI files for bankruptcy"`). '
            'Such a pair needs no shared test or story, so never invent a link in `context`; say in one crisp sentence what decides each side. '
            'Any other two-market pair needs a real shared test or story. For every two-market card, state both close dates with month, day and year in `context` if their deadlines differ, and any difference in tie rules or definitions. '
            'Examples: '
            '{"kind":"side","topic":"Sports","prompt":"...","short":"...","context":"One crisp sentence.","emoji":"🏀","extras":["🔥","🏆"],"source":{"market_id":1,"outcome_name":"Yes"}} '
            'or single-market {"kind":"versus","topic":"Stars","prompt":"Which is more likely?","short":"...","context":"One crisp sentence.","emoji":"🏆","options":[{"market_id":4,"outcome_name":"Contender A","label":"...","short":"...","emoji":"🎬"},{"market_id":4,"outcome_name":"Contender B","label":"...","short":"...","emoji":"🎭"}]} '
            'or two-market {"kind":"versus","topic":"Stars","prompt":"Which is more likely?","short":"...","context":"One crisp sentence.","emoji":"🎬","options":[{"market_id":2,"outcome_name":"Yes","label":"...","short":"...","emoji":"🎬"},{"market_id":3,"outcome_name":"Yes","label":"...","short":"...","emoji":"🎤"}]}.'
        ),
        "medium": (
            'Write ONLY "medium" step cards: write ALL `count_requested` cards (5 primary + 2 spares = 7 on first call; '
            '4 `"four"` cards with `source {market_id, outcome_name}` '
            'and 3 `"leader"` cards with 4 distinct `options`, either sharing top-level `market_id` or supplying per-option `market_id` '
            'for 4-film low-end review comparisons). '
            'Every `"leader"` `prompt` MUST ask which option is most likely (using `"most likely"`, `"likeliest"`, '
            '`"the highest chance"`, or `"the best chance"` — e.g. `"Which has the highest chance of scoring below 30?"` '
            'for 4 independent film options with `"independent": true`), never which one happens — e.g. '
            '`"Which of these teams is most likely to win the 2027 cup?"`. '
            'Examples: '
            '{"kind":"four","topic":"Odd stuff","prompt":"...","short":"...","context":"One crisp sentence.","emoji":"📈","extras":["📊","💼"],"source":{"market_id":1,"outcome_name":"Yes"}} '
            'or {"kind":"leader","topic":"Sports","prompt":"Which of these teams is most likely to win the 2027 cup?","short":"...","context":"One crisp sentence.","emoji":"🏆","market_id":4,"options":[{"outcome_name":"A","label":"...","short":"...","emoji":"🥇"},{"outcome_name":"B","label":"...","short":"...","emoji":"🥈"},{"outcome_name":"C","label":"...","short":"...","emoji":"🥉"},{"outcome_name":"D","label":"...","short":"...","emoji":"🏅"}]}.'
        ),
        "hard": (
            'Write ONLY "hard" step cards: write ALL `count_requested` `"chance"` cards (5 primary + 2 spares = 7 on first call; '
            '`source: {market_id, outcome_name}`, `roastHigh`, `roastLow`; when verified `facts` give the prior film\'s exact score `N` '
            'and the sequel market tests beating `N`, you may ask `"The first film scored N. What are the chances the sequel scores higher?"` '
            'with `N` and the scale in `context`). '
            'Example: {"kind":"chance","topic":"Sports","prompt":"...","short":"...","context":"One crisp sentence.","emoji":"🎯","extras":["🔥","👀"],"source":{"market_id":1,"outcome_name":"Yes"},"roastHigh":"... {g} ...","roastLow":"... {n} ..."}.'
        ),
    }[target_step]
    system_prompt = (
        _WRITER_BRIEF_TEXT
        + "\n\n## Step JSON shape (code-enforced)\n\n"
        + 'Return compact strict JSON ONLY (no markdown fences, no commentary): {"cards":[...]}.\n'
        + f"1. Step focus: {step_guidance}\n"
        + '2. REQUIRED keys on EVERY card: `"kind"` (NEVER `"type"`, omit `"step"`), `"topic"` (`"Sports" | "Stars" | "Odd stuff"`), `"prompt"` (<= 110 chars), `"short"` (<= 110 chars), `"context"` (1 crisp sentence <= 120 chars), `"emoji"` (1 emoji), plus step fields (`"extras"` + `"source"`, or `"options"` / `"market_id"`, plus `"roastHigh"`/`"roastLow"` for `"chance"`).\n'
        + "3. Candidate keys: `id` (market_id), `t` (topic), `cat` (stored category), `q` (market title), `group` (parent event title when present), `desc` (first 300 chars of description), `rules` (first 300 chars of rules), `facts` (supplied fact lines when present), `end` (YYYY-MM-DD end date or null), `o` (`[[outcome_name, pct], ...]`). Balance across all 3 topics using `t`.\n"
        + "4. Code-door grounding checks: every `outcome_name` MUST copy an EXACT verbatim outcome string from that market's `o` list; use the named `outcome_name`'s own words in `prompt`/`short` (or option `label`/`short` for `versus`/`leader`), or key words from `q` for Yes/No; keep the market's exact edition/year/month/deadline as written in `q`/`desc`/`rules`/`end`. STRICT `context` GROUNDING: code rejects `context_ungrounded_fact` (and `roast_ungrounded_fact`) for ANY unsupported number, date, name, unit, ranking/qualifier, or factual claim in `context` (or factual roast claim) not present in this candidate's supplied `q`/`group`/`desc`/`rules`/`facts`/`o`/`end` — NEVER invent or pull external stats, history, or trivia from memory even if true; write 1 crisp sentence strictly summarizing what is stated in those supplied fields (never a bare `Decided by <Date>.` fallback). CALL 397 CONTEXT RULE: a measured-number card MUST state a prior or current reading, its unit, and its date in `context` when needed to understand it, and a band/range card MUST state why its endpoints matter; if that fact is missing from the candidate's supplied fields, DO NOT write that card or invent a reading.\n"
        + '5. Roast code checks for `"chance"`: BOTH `roastHigh` AND `roastLow` MUST be specific to this card (not reusable under a different card unchanged), include `{n}` or `{g}`, and NEVER end on "world says" or "world said".\n'
        + "6. Pool & history fields: do not repeat `already_accepted_market_ids` or `already_accepted_subjects`; when `form_examples_do_not_reuse` is included, treat those 4 cards as FORM EXAMPLES ONLY (voice, sentence rhythm, form, and length — NEVER copy, paraphrase, or reuse any of their subjects, phrasing, or markets, and unlike human schedule cards your automated `context` must stick strictly to supplied candidate fields)."
    )
    if retry_missing_only:
        system_prompt += (
            f"\n7. CUT-OFF RETRY: The previous answer for `{target_step}` was cut off; "
            f"{int(existing_step_count)} valid card(s) already exist. Write ONLY the remaining "
            f"{int(needed_count)} missing card(s) for `{target_step}` and keep wording tight."
        )
    if day_pair_taken and target_step == "easy":
        system_prompt += _DAY_PAIR_TAKEN_WRITE_RULE
    primaries_remaining = max(0, int(needed_count) - 2) if int(needed_count) > 2 else 0
    spares_remaining = int(needed_count) - primaries_remaining
    user_payload: dict[str, Any] = {
        "target_day": target_day.isoformat(),
        "stage": "write",
        "step": target_step,
        "count_requested": int(needed_count),
        "primaries_needed": primaries_remaining,
        "spares_needed": spares_remaining,
        "candidates": list(candidates),
    }
    if spare_topics_needed:
        user_payload["spare_topics_needed"] = list(spare_topics_needed)
    review_pair_hints = find_review_score_pair_hints(candidates)
    if review_pair_hints:
        user_payload["review_score_pair_hints"] = review_pair_hints
    if planned_cards:
        user_payload["planned_cards"] = list(planned_cards)
    form_examples = _select_schedule_examples(target_day, target_step)
    if form_examples:
        user_payload["form_examples_do_not_reuse"] = form_examples
    if retry_missing_only:
        user_payload["retry_missing_only"] = True
        user_payload["existing_step_cards"] = int(existing_step_count)
    if already_accepted_market_ids:
        user_payload["already_accepted_market_ids"] = sorted({int(m) for m in already_accepted_market_ids})
    if already_accepted_subjects:
        user_payload["already_accepted_subjects"] = sorted(
            {str(s).strip() for s in already_accepted_subjects if str(s).strip()}
        )
    if recent_rejections:
        user_payload["previous_rejection_reasons"] = dict(recent_rejections)
    if recent_refused_cards:
        user_payload["previous_refused_cards"] = list(recent_refused_cards)[-12:]
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=True, separators=(",", ":"))},
    ]


def _extract_json_cards(raw_content: str) -> list[dict[str, Any]]:
    """Parse JSON card array, salvaging any complete card objects if output truncated mid-card."""
    text = str(raw_content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, Mapping) and isinstance(parsed.get("cards"), list):
        return [dict(c) for c in parsed["cards"] if isinstance(c, Mapping)]
    if isinstance(parsed, list):
        return [dict(c) for c in parsed if isinstance(c, Mapping)]

    # Point 3: salvage complete objects from a truncated `{"cards": [{...}, {...` reply.
    cards_key = re.search(r'"cards"\s*:\s*\[', text)
    if cards_key:
        pos = cards_key.end()
    else:
        bracket = text.find("[")
        pos = bracket + 1 if bracket != -1 else text.find("{")
        if pos < 0:
            return []

    decoder = json.JSONDecoder()
    salvaged: list[dict[str, Any]] = []
    n = len(text)
    while pos < n:
        while pos < n and text[pos] in " \t\r\n,":
            pos += 1
        if pos >= n or text[pos] == "]":
            break
        if text[pos] != "{":
            next_brace = text.find("{", pos)
            if next_brace == -1:
                break
            pos = next_brace
        try:
            obj, end_pos = decoder.raw_decode(text, pos)
        except json.JSONDecodeError:
            break
        if isinstance(obj, Mapping):
            salvaged.append(dict(obj))
        pos = end_pos
    return salvaged


def _target_day_cutoff_utc(target_day: date) -> datetime:
    """Return UTC instant of midnight ending `target_day` in Pacific Time."""
    next_day = target_day + timedelta(days=1)
    return datetime(next_day.year, next_day.month, next_day.day, 0, 0, 0, tzinfo=PT_TZ).astimezone(
        timezone.utc
    )


def _detail_end_date_iso(detail: Mapping[str, Any]) -> Optional[str]:
    for key in ("resolution_date", "end_date"):
        dt = _parse_utc_datetime(detail.get(key))
        if dt is not None:
            return dt.astimezone(timezone.utc).date().isoformat()
    return None


def _cooling(mid: int, detail: Any, recent_clusters: set[str] | frozenset[str]) -> bool:
    return bool(recent_clusters) and not recent_clusters.isdisjoint(
        story_clusters({"market_id": mid}, {mid: detail})
    )


def filter_candidate_pool_for_day(
    candidates: Sequence[Mapping[str, Any]],
    *,
    market_details: Mapping[int, Mapping[str, Any]],
    target_day: date,
    reference_time: datetime,
    played_fps: Optional[Mapping[str, Any] | set[str]] = None,
    recent_clusters: set[str] | frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    """Keep only candidates + exact outcomes that pass the pack validator for `target_day`.

    Runs `_detail_is_open` at both `reference_time` and end-of-`target_day` PT
    (so games starting/ending on or before `target_day`, stale titles, and
    deadlines on/before `target_day` are excluded), and validates every outcome
    through `_read_outcome_percent` (blocking settled, inactive, no-bid,
    unsupported, stale, and extreme <1% / >99% / 0 / 100 markets).
    """
    ref_utc = reference_time if reference_time.tzinfo is not None else reference_time.replace(tzinfo=timezone.utc)
    day_end_utc = _target_day_cutoff_utc(target_day)
    played_set: set[str] = (
        set(played_fps.keys())
        if isinstance(played_fps, Mapping)
        else (set(played_fps) if played_fps else set())
    )

    filtered: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for raw_cand in candidates:
        raw_mid = raw_cand.get("id") if raw_cand.get("id") is not None else raw_cand.get("market_id")
        if raw_mid is None:
            continue
        try:
            mid = int(raw_mid)
        except (TypeError, ValueError):
            continue
        if mid in seen_ids:
            continue
        detail = market_details.get(mid)
        if not isinstance(detail, Mapping):
            continue
        detail_cat = " ".join(
            str(detail.get(k) or "").strip()
            for k in ("llm_sport_category", "sport_category", "category")
            if detail.get(k)
        )
        if is_disallowed_daily_subject(
            str(detail.get("name") or raw_cand.get("q") or ""),
            category=detail_cat,
            skip_category_label=bool(detail.get("owner_great")),
        ):
            continue
        if _is_numeric_middle_bracket(str(detail.get("name") or raw_cand.get("q") or "")):
            outcome_names_only = {
                str(r.get("name") or "").strip().casefold()
                for r in (detail.get("outcomes") or ())
                if isinstance(r, Mapping) and r.get("name")
            }
            if outcome_names_only and outcome_names_only <= _YES_NO_OUTCOMES:
                continue
        if not _detail_is_open(detail, ref_utc) or not _detail_is_open(detail, day_end_utc):
            continue
        has_future_resolution = False
        for rkey in ("end_date", "resolution_date"):
            rdt = _parse_utc_datetime(detail.get(rkey))
            if rdt is not None and rdt > day_end_utc:
                has_future_resolution = True
                break
        blocked_by_commence = False
        for key in ("event_commence_time", "game_start_time"):
            dt = _parse_utc_datetime(detail.get(key))
            if dt is not None and dt <= day_end_utc:
                blocked_by_commence = True
                break
        if not blocked_by_commence and not has_future_resolution:
            for key in ("commence_time", "start_time"):
                dt = _parse_utc_datetime(detail.get(key))
                if dt is not None and dt <= day_end_utc:
                    blocked_by_commence = True
                    break
        if blocked_by_commence:
            continue

        valid_outcomes: list[tuple[str, int]] = []
        seen_names: set[str] = set()
        for row in detail.get("outcomes") or ():
            if not isinstance(row, Mapping):
                continue
            exact_name = str(row.get("name") or "")
            if not exact_name or exact_name in seen_names:
                continue
            if played_set:
                fp = card_claim_fingerprint({"source": {"market_id": mid, "outcome_name": exact_name}})
                if fp in played_set:
                    continue
            resolved = _read_outcome_percent(market_details, mid, exact_name, ref_utc)
            if resolved is None:
                continue
            seen_names.add(exact_name)
            valid_outcomes.append((exact_name, int(resolved[0])))

        if not valid_outcomes:
            continue
        valid_outcomes.sort(key=lambda item: (-item[1], item[0]))
        seen_ids.add(mid)
        cand_out = copy.deepcopy(dict(raw_cand))
        cand_out["id"] = mid
        cand_out["q"] = str(cand_out.get("q") or detail.get("name") or "")[:120]
        if not cand_out.get("t"):
            cand_out["t"] = _classify_market_topic(
                str(detail.get("name") or cand_out["q"]),
                str(detail.get("category") or ""),
                str(detail.get("llm_sport_category") or detail.get("sport_category") or ""),
            )
        raw_cat = (
            cand_out.get("cat")
            or detail.get("llm_sport_category")
            or detail.get("sport_category")
            or detail.get("category")
            or ""
        )
        cat_clean = " ".join(str(raw_cat).split())[:60]
        if cat_clean:
            cand_out["cat"] = cat_clean
        raw_desc = cand_out.get("desc") or detail.get("description") or ""
        desc_clean = " ".join(str(raw_desc).split())[:300]
        if desc_clean:
            cand_out["desc"] = desc_clean
        raw_rules = cand_out.get("rules") or _extract_market_rules_text(detail)
        rules_clean = " ".join(str(raw_rules).split())[:300]
        if rules_clean:
            cand_out["rules"] = rules_clean
        raw_group = cand_out.get("group") or detail.get("group_title") or ""
        group_clean = " ".join(str(raw_group).split())[:120]
        if group_clean:
            cand_out["group"] = group_clean
        from app.utils.guess_review_score_cards import extract_review_score_fact_lines

        raw_facts = cand_out.get("facts") or extract_review_score_fact_lines(detail) or detail.get("facts")
        facts_clean = [
            f[:200]
            for f in _extract_fact_text_entries(raw_facts)[:3]
            if f
        ]
        if facts_clean:
            cand_out["facts"] = facts_clean
        cand_out["end"] = _detail_end_date_iso(detail)
        cand_out["o"] = [[name, pct] for name, pct in valid_outcomes[:8]]
        filtered.append(cand_out)
    recent_clusters = _recent_keys(played_fps, recent_clusters)
    if recent_clusters:
        filtered.sort(key=lambda c: _cooling(c["id"], market_details[c["id"]], recent_clusters))
    return filtered


_MATURE_MARKET_CATEGORIES: tuple[str, ...] = (
    "championship",
    "entertainment",
    "weather",
    "tech",
    "other",
    "awards",
    "culture",
    "science",
    "space",
)
_SINGLE_GAME_MARKET_TYPES: tuple[str, ...] = (
    "game_prop",
    "player_prop",
    "single_game",
)


def _row_kind_label(row: Any) -> str:
    raw = (
        getattr(row, "_kind", None)
        or getattr(row, "llm_sport_category", None)
        or getattr(row, "category", None)
        or "other"
    )
    cleaned = " ".join(str(raw).split())[:60]
    return cleaned or "other"


CANDIDATE_LOAD_STATEMENT_TIMEOUT_MS = 15_000


def is_candidate_load_statement_timeout(exc: BaseException) -> bool:
    """Return True when an exception chain represents a Postgres statement timeout."""
    seen: set[int] = set()
    stack: list[BaseException] = [exc]
    while stack:
        cur = stack.pop()
        if id(cur) in seen:
            continue
        seen.add(id(cur))
        cls_name = type(cur).__name__
        if cls_name == "QueryCanceledError":
            return True
        if getattr(cur, "pgcode", None) == "57014" or getattr(cur, "sqlstate", None) == "57014":
            return True
        msg = str(cur).lower()
        if "statement timeout" in msg or "canceling statement due to statement timeout" in msg:
            return True
        for attr in ("orig", "__cause__", "__context__"):
            nxt = getattr(cur, attr, None)
            if isinstance(nxt, BaseException):
                stack.append(nxt)
    return False


DAILY_WRITER_POOL_LIMIT = 1500
DAILY_WRITER_PER_KIND_LIMIT = 40
OUTCOME_LOAD_CHUNK_SIZE = 100


async def load_candidate_markets_for_writer(
    db: AsyncSession,
    *,
    reference_time: datetime,
    target_day: Optional[date] = None,
    limit: int = DAILY_WRITER_POOL_LIMIT,
    per_kind_limit: int = DAILY_WRITER_PER_KIND_LIMIT,
    played_fps: Optional[Mapping[str, Any] | set[str]] = None,
    only_market_ids: Optional[set[int]] = None,
    recent_clusters: set[str] | frozenset[str] = frozenset(),
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
    """Load kind-diverse, maturity-ordered, validator-verified candidate markets for `target_day`."""
    if only_market_ids is not None and not only_market_ids:
        return [], {}
    from app.utils.fun_flag import load_fun_flagged_market_ids
    from app.utils.guess_daily import load_site_market_details

    fun_ids = await load_fun_flagged_market_ids(db)
    recent_clusters = _recent_keys(played_fps, recent_clusters)

    ref_utc = reference_time if reference_time.tzinfo is not None else reference_time.replace(tzinfo=timezone.utc)
    effective_day = target_day or (today_pt(ref_utc) + timedelta(days=1))
    day_end_utc = _target_day_cutoff_utc(effective_day)
    fresh_cutoff = ref_utc - MAX_OUTCOME_AGE
    open_market_filter = FuturesMarket.status == "open"
    played_set: set[str] = (
        set(played_fps.keys())
        if isinstance(played_fps, Mapping)
        else (set(played_fps) if played_fps else set())
    )
    try:
        bind = db.get_bind() if hasattr(db, "get_bind") else None
        if bind is not None and getattr(getattr(bind, "dialect", None), "name", None) == "postgresql":
            await db.execute(text(f"SET LOCAL statement_timeout = '{CANDIDATE_LOAD_STATEMENT_TIMEOUT_MS}'"))
    except Exception as exc:
        logger.warning("guess_daily_writer_pool statement_timeout_skipped err=%s", type(exc).__name__)

    kind_expr = func.coalesce(
        func.nullif(func.trim(FuturesMarket.llm_sport_category), ""),
        func.nullif(func.trim(FuturesMarket.category), ""),
        "other",
    )
    cat_low = func.lower(func.coalesce(FuturesMarket.category, ""))
    mtype_low = func.lower(func.coalesce(FuturesMarket.market_type, ""))
    maturity_expr = case(
        (
            and_(
                cat_low.in_(_MATURE_MARKET_CATEGORIES),
                mtype_low.not_in(_SINGLE_GAME_MARKET_TYPES),
            ),
            0,
        ),
        else_=1,
    )
    if only_market_ids is not None:
        id_ranked = (
            select(
                FuturesMarket.id.label("id"),
                FuturesMarket.volume_24h.label("volume_24h"),
                maturity_expr.label("_maturity_rank"),
                func.row_number()
                .over(
                    partition_by=kind_expr,
                    order_by=[
                        maturity_expr.asc(),
                        FuturesMarket.volume_24h.desc().nullslast(),
                        FuturesMarket.id.asc(),
                    ],
                )
                .label("_rn"),
            )
            .where(open_market_filter)
            .subquery()
        )
        in_pool_ids = list(
            (
                await db.execute(
                    select(id_ranked.c.id)
                    .where(id_ranked.c._rn <= int(per_kind_limit))
                    .order_by(
                        id_ranked.c._rn.asc(),
                        id_ranked.c._maturity_rank.asc(),
                        id_ranked.c.volume_24h.desc().nullslast(),
                        id_ranked.c.id.asc(),
                    )
                    .limit(limit)
                )
            ).scalars().all()
        )
        in_pool_rank = {int(mid): idx for idx, mid in enumerate(in_pool_ids)}
        scoped_rows = list(
            (
                await db.execute(
                    select(
                        FuturesMarket.id.label("id"),
                        FuturesMarket.name.label("name"),
                        FuturesMarket.event_id,
                        FuturesMarket.group_id,
                        FuturesMarket.external_id,
                        FuturesMarket.llm_sport_category.label("llm_sport_category"),
                        FuturesMarket.category.label("category"),
                        FuturesMarket.market_type.label("market_type"),
                        FuturesMarket.resolution_date.label("resolution_date"),
                        FuturesMarket.volume_24h.label("volume_24h"),
                        FuturesMarket.description.label("description"),
                        FuturesMarket.market_metadata.label("market_metadata"),
                        kind_expr.label("_kind"),
                        maturity_expr.label("_maturity_rank"),
                    )
                    .where(
                        open_market_filter,
                        FuturesMarket.id.in_(sorted(only_market_ids)),
                    )
                )
            ).all()
        )
        late_rows = sorted(
            [r for r in scoped_rows if int(r.id) not in in_pool_rank and int(r.id) in fun_ids],
            key=lambda r: int(r.id),
        )
        in_pool_rows = sorted(
            [r for r in scoped_rows if int(r.id) in in_pool_rank],
            key=lambda r: in_pool_rank[int(r.id)],
        )
        rows = late_rows + in_pool_rows
    else:
        ranked = (
            select(
                FuturesMarket.id.label("id"),
                FuturesMarket.name.label("name"),
                FuturesMarket.event_id,
                FuturesMarket.group_id,
                FuturesMarket.external_id,
                FuturesMarket.llm_sport_category.label("llm_sport_category"),
                FuturesMarket.category.label("category"),
                FuturesMarket.market_type.label("market_type"),
                FuturesMarket.resolution_date.label("resolution_date"),
                FuturesMarket.volume_24h.label("volume_24h"),
                FuturesMarket.description.label("description"),
                FuturesMarket.market_metadata.label("market_metadata"),
                kind_expr.label("_kind"),
                maturity_expr.label("_maturity_rank"),
                func.row_number()
                .over(
                    partition_by=kind_expr,
                    order_by=[
                        maturity_expr.asc(),
                        FuturesMarket.volume_24h.desc().nullslast(),
                        FuturesMarket.id.asc(),
                    ],
                )
                .label("_rn"),
            )
            .where(open_market_filter)
            .subquery()
        )
        rows = list(
            (
                await db.execute(
                    select(ranked)
                    .where(ranked.c._rn <= int(per_kind_limit))
                    .order_by(
                        ranked.c._rn.asc(),
                        ranked.c._maturity_rank.asc(),
                        ranked.c.volume_24h.desc().nullslast(),
                        ranked.c.id.asc(),
                    )
                    .limit(limit)
                )
            ).all()
        )
        if fun_ids:
            seen_ids = {int(r.id) for r in rows}
            missing_fun_ids = fun_ids - seen_ids
            if missing_fun_ids:
                extra_rows = (
                    await db.execute(
                        select(
                            FuturesMarket.id.label("id"),
                            FuturesMarket.name.label("name"),
                            FuturesMarket.event_id,
                            FuturesMarket.group_id,
                            FuturesMarket.external_id,
                            FuturesMarket.llm_sport_category.label("llm_sport_category"),
                            FuturesMarket.category.label("category"),
                            FuturesMarket.market_type.label("market_type"),
                            FuturesMarket.resolution_date.label("resolution_date"),
                            FuturesMarket.volume_24h.label("volume_24h"),
                            FuturesMarket.description.label("description"),
                            FuturesMarket.market_metadata.label("market_metadata"),
                            kind_expr.label("_kind"),
                            maturity_expr.label("_maturity_rank"),
                        )
                        .where(FuturesMarket.status == "open", FuturesMarket.id.in_(missing_fun_ids))
                        .order_by(FuturesMarket.id.asc())
                    )
                ).all()
                rows = list(extra_rows) + rows
    if not rows:
        logger.info(
            "guess_daily_writer_pool day=%s pulled=0 pulled_by_kind={} survived_subject=0 survived_outcomes=0 survived_horizon=0 survived_detail=0 final=0 final_by_kind={}",
            effective_day.isoformat(),
        )
        return [], {}

    pulled_by_kind: dict[str, int] = {}
    for r in rows:
        rk = _row_kind_label(r)
        pulled_by_kind[rk] = pulled_by_kind.get(rk, 0) + 1

    subject_ok_rows: list[Any] = []
    for r in rows:
        mid = int(r.id)
        if is_disallowed_daily_subject(
            str(r.name or ""),
            category=f"{getattr(r, 'llm_sport_category', '') or ''} {getattr(r, 'category', '') or ''}",
            skip_category_label=(mid in fun_ids),
        ):
            continue
        subject_ok_rows.append(r)

    survived_subject = len(subject_ok_rows)
    market_ids = [int(r.id) for r in subject_ok_rows]
    # Keep each IN-list small so Postgres stays on Index Scan ix_futures_outcomes_market_id
    # instead of choosing a >500k-row BitmapAnd scan over ix_futures_outcomes_last_updated.
    outcome_rows: list[Any] = []
    chunk_size = max(1, int(OUTCOME_LOAD_CHUNK_SIZE))
    for start in range(0, len(market_ids), chunk_size):
        chunk_ids = market_ids[start : start + chunk_size]
        chunk_res = await db.execute(
            select(
                FuturesOutcome.market_id,
                FuturesOutcome.name,
                FuturesOutcome.current_probability,
                FuturesOutcome.last_updated,
            ).where(
                FuturesOutcome.market_id.in_(chunk_ids),
                FuturesOutcome.last_updated >= fresh_cutoff,
                FuturesOutcome.current_probability.is_not(None),
            )
        )
        outcome_rows.extend(chunk_res.all())

    by_market: dict[int, list[dict[str, Any]]] = {}
    for o in outcome_rows:
        mid = int(o.market_id)
        prob = float(o.current_probability)
        if not (0.0 < prob < 1.0):
            continue
        oname = str(o.name)
        if played_set:
            fp = card_claim_fingerprint({"source": {"market_id": mid, "outcome_name": oname}})
            if fp in played_set:
                continue
        by_market.setdefault(mid, []).append(
            {"outcome_name": oname, "pct": int(round(prob * 100))}
        )

    survived_outcomes = 0
    survived_horizon = 0
    pre_by_topic_kind: dict[str, dict[str, list[tuple[Any, list[dict[str, Any]]]]]] = {
        t: {} for t in ALLOWED_TOPICS
    }
    for r in subject_ok_rows:
        mid = int(r.id)
        outs = by_market.get(mid) or []
        if not outs:
            continue
        survived_outcomes += 1
        res_dt = _parse_utc_datetime(getattr(r, "resolution_date", None))
        if res_dt is not None and res_dt <= day_end_utc:
            continue
        survived_horizon += 1
        outs.sort(key=lambda item: (-item["pct"], item["outcome_name"]))
        topic = _classify_market_topic(
            str(r.name or ""),
            str(r.category or ""),
            str(r.llm_sport_category or ""),
        )
        rk = _row_kind_label(r)
        pre_by_topic_kind[topic].setdefault(rk, []).append((r, outs))

    # Interleave kinds round-robin inside each topic (mature categories already lead each kind).
    pre_by_topic: dict[str, list[tuple[Any, list[dict[str, Any]]]]] = {t: [] for t in ALLOWED_TOPICS}
    for topic in ALLOWED_TOPICS:
        kind_map = pre_by_topic_kind[topic]
        kind_keys = sorted(kind_map.keys())
        max_len = max((len(kind_map[k]) for k in kind_keys), default=0)
        for pos in range(max_len):
            for rk in kind_keys:
                if pos < len(kind_map[rk]):
                    pre_by_topic[topic].append(kind_map[rk][pos])
        pre_by_topic[topic].sort(
            key=lambda pair: (
                _cooling(int(pair[0].id), pair[0], recent_clusters),
                0 if int(pair[0].id) in fun_ids else 1,
                -score_daily_candidate_salience(
                    str(getattr(pair[0], "name", "") or ""),
                    pair[1],
                    topic=topic,
                    is_fun_flagged=(int(pair[0].id) in fun_ids),
                    market_metadata=getattr(pair[0], "market_metadata", None),
                ),
            )
        )

    per_topic_kind: dict[str, dict[str, list[dict[str, Any]]]] = {t: {} for t in ALLOWED_TOPICS}
    per_topic_count: dict[str, int] = {t: 0 for t in ALLOWED_TOPICS}
    details: dict[int, dict[str, Any]] = {}
    topic_cursors = {t: 0 for t in ALLOWED_TOPICS}
    inspected = 0
    survived_detail = 0
    max_detail_checks = min(limit, 540)

    while inspected < max_detail_checks and not all(
        per_topic_count[t] >= MAX_CANDIDATES_PER_TOPIC for t in ALLOWED_TOPICS
    ):
        batch_stubs: list[dict[str, Any]] = []
        batch_res_dt: dict[int, Any] = {}
        batch_extra: dict[int, dict[str, Any]] = {}
        batch_kind: dict[int, str] = {}
        while len(batch_stubs) < 24 and inspected < max_detail_checks:
            progressed = False
            for topic in ALLOWED_TOPICS:
                if per_topic_count[topic] >= MAX_CANDIDATES_PER_TOPIC:
                    continue
                queue = pre_by_topic[topic]
                idx = topic_cursors[topic]
                if idx >= len(queue):
                    continue
                r, outs = queue[idx]
                topic_cursors[topic] = idx + 1
                progressed = True
                inspected += 1
                mid = int(r.id)
                res_dt = getattr(r, "resolution_date", None)
                end_iso = (
                    res_dt.astimezone(timezone.utc).date().isoformat()
                    if res_dt is not None and getattr(res_dt, "tzinfo", None)
                    else (res_dt.date().isoformat() if res_dt is not None else None)
                )
                batch_res_dt[mid] = res_dt
                row_meta = getattr(r, "market_metadata", None)
                row_desc = getattr(r, "description", None)
                row_rules = _extract_market_rules_text({"market_metadata": row_meta})
                row_cat = " ".join(
                    str(getattr(r, "llm_sport_category", None) or getattr(r, "category", None) or "").split()
                )[:60]
                batch_kind[mid] = _row_kind_label(r)
                batch_extra[mid] = {
                    "description": row_desc,
                    "market_metadata": row_meta,
                    "rules": row_rules,
                    "event_id": getattr(r, "event_id", None),
                    "group_id": getattr(r, "group_id", None),
                    "external_id": getattr(r, "external_id", None),
                }
                stub: dict[str, Any] = {
                    "id": mid,
                    "t": topic,
                    "q": str(r.name or "")[:120],
                    "end": end_iso,
                    "o": [[item["outcome_name"], item["pct"]] for item in outs[:8]],
                }
                if row_cat:
                    stub["cat"] = row_cat
                desc_clean = " ".join(str(row_desc or "").split())[:300]
                if desc_clean:
                    stub["desc"] = desc_clean
                if row_rules:
                    stub["rules"] = row_rules[:300]
                batch_stubs.append(stub)
                if len(batch_stubs) >= 24 or inspected >= max_detail_checks:
                    break
            if not progressed:
                break
        if not batch_stubs:
            break

        batch_details = await load_site_market_details(db, [int(c["id"]) for c in batch_stubs])
        for mid, res_dt in batch_res_dt.items():
            if mid in batch_details and res_dt is not None and not batch_details[mid].get("resolution_date"):
                batch_details[mid]["resolution_date"] = res_dt.isoformat()
        for mid, extra in batch_extra.items():
            detail_row = batch_details.get(mid)
            if not isinstance(detail_row, dict):
                continue
            for field in ("event_id", "group_id", "external_id"):
                if extra[field] is not None and detail_row.get(field) is None:
                    detail_row[field] = extra[field]
            if extra.get("description") and not detail_row.get("description"):
                detail_row["description"] = extra["description"]
            if extra.get("market_metadata") and not detail_row.get("market_metadata"):
                detail_row["market_metadata"] = extra["market_metadata"]
            if extra.get("rules") and not detail_row.get("rules"):
                detail_row["rules"] = extra["rules"]
            meta = extra.get("market_metadata")
            if isinstance(meta, Mapping) and meta.get("event_title") and not detail_row.get("group_title"):
                detail_row["group_title"] = meta["event_title"]
            if mid in fun_ids:
                detail_row["owner_great"] = True
        # Ruling 645 (#14727): the game never uses a league the product does not promote.
        batch_stubs = [
            stub
            for stub in batch_stubs
            if not is_not_promoted_league(
                (batch_details.get(int(stub["id"])) or {}).get("sport")
            )
        ]
        verified_batch = filter_candidate_pool_for_day(
            batch_stubs,
            market_details=batch_details,
            target_day=effective_day,
            reference_time=ref_utc,
            played_fps=played_set,
            recent_clusters=recent_clusters,
        )
        for cand in verified_batch:
            topic = str(cand.get("t") or "")
            if topic in per_topic_count and per_topic_count[topic] < MAX_CANDIDATES_PER_TOPIC:
                mid = int(cand["id"])
                rk = batch_kind.get(mid) or str(cand.get("cat") or "other")
                per_topic_kind[topic].setdefault(rk, []).append(cand)
                per_topic_count[topic] += 1
                survived_detail += 1
                if mid in batch_details:
                    details[mid] = batch_details[mid]

    per_topic: dict[str, list[dict[str, Any]]] = {t: [] for t in ALLOWED_TOPICS}
    for topic in ALLOWED_TOPICS:
        kind_map = per_topic_kind[topic]
        kind_keys = sorted(kind_map.keys())
        max_len = max((len(kind_map[k]) for k in kind_keys), default=0)
        for pos in range(max_len):
            for rk in kind_keys:
                if pos < len(kind_map[rk]) and len(per_topic[topic]) < MAX_CANDIDATES_PER_TOPIC:
                    per_topic[topic].append(kind_map[rk][pos])
        per_topic[topic].sort(
            key=lambda c: (
                _cooling(c["id"], details[c["id"]], recent_clusters),
                0 if int(c["id"]) in fun_ids else 1,
                -score_daily_candidate_salience(
                    str(c.get("q") or c.get("name") or ""),
                    _extract_candidate_outcomes(c),
                    topic=topic,
                    is_fun_flagged=(int(c["id"]) in fun_ids),
                ),
            )
        )

    # Call 399: fun-flagged markets lead their topic's slots, capped at 1 per topic and 3 total in Daily.
    fun_topics_used: set[str] = set()
    fun_total_used = 0
    if fun_ids:
        for topic in ALLOWED_TOPICS:
            filtered_topic: list[dict[str, Any]] = []
            for cand in per_topic[topic]:
                mid = int(cand["id"])
                if mid in fun_ids:
                    if topic in fun_topics_used or fun_total_used >= 3:
                        continue
                    fun_topics_used.add(topic)
                    fun_total_used += 1
                filtered_topic.append(cand)
            per_topic[topic] = filtered_topic

    candidates: list[dict[str, Any]] = []
    final_by_kind: dict[str, int] = {}
    for idx in range(MAX_CANDIDATES_PER_TOPIC):
        for topic in ALLOWED_TOPICS:
            if idx < len(per_topic[topic]):
                cand = per_topic[topic][idx]
                candidates.append(cand)
                rk = str(cand.get("cat") or "other")
                final_by_kind[rk] = final_by_kind.get(rk, 0) + 1

    logger.info(
        "guess_daily_writer_pool day=%s pulled=%d pulled_by_kind=%s survived_subject=%d survived_outcomes=%d survived_horizon=%d survived_detail=%d final=%d final_by_kind=%s",
        effective_day.isoformat(),
        len(rows),
        json.dumps(dict(sorted(pulled_by_kind.items())), separators=(",", ":")),
        survived_subject,
        survived_outcomes,
        survived_horizon,
        survived_detail,
        len(candidates),
        json.dumps(dict(sorted(final_by_kind.items())), separators=(",", ":")),
    )

    return candidates, details


def _response_stop_reason(resp: Any) -> Optional[str]:
    choices = getattr(resp, "choices", None) or []
    if choices:
        finish = getattr(choices[0], "finish_reason", None)
        return str(finish) if finish is not None else None
    stop = getattr(resp, "stop_reason", None)
    return str(stop) if stop is not None else None


def _is_response_truncated(resp: Any) -> bool:
    reason = (_response_stop_reason(resp) or "").strip().lower()
    return reason in ("max_tokens", "length")


def _extract_response_text(resp: Any) -> str:
    choices = getattr(resp, "choices", None) or []
    if choices:
        msg = getattr(choices[0], "message", None)
        return str(getattr(msg, "content", "") or "")
    content_blocks = getattr(resp, "content", None) or []
    parts: list[str] = []
    for block in content_blocks:
        txt = getattr(block, "text", None) if not isinstance(block, Mapping) else block.get("text")
        if txt:
            parts.append(str(txt))
    return "\n".join(parts)


def _extract_thinking_chars(resp: Any) -> int:
    """Return total character length of any thinking blocks on an Anthropic message."""
    total = 0
    for block in getattr(resp, "content", None) or ():
        if isinstance(block, Mapping):
            btype = block.get("type")
            ttext = block.get("thinking")
        else:
            btype = getattr(block, "type", None)
            ttext = getattr(block, "thinking", None)
        if btype == "thinking" or ttext:
            total += len(str(ttext or ""))
    return total


def _log_writer_call(
    target_day: date,
    *,
    stage: str,
    step: str,
    model: str,
    effort: Optional[str],
    input_tokens: int,
    output_tokens: int,
    thinking_chars: int,
    answer_chars: int,
    elapsed_seconds: float,
    stop_reason: Optional[str],
) -> None:
    """Log per-call thinking vs answer breakdown, latency, and stop_reason (Call 187)."""
    logger.info(
        "guess_daily_writer_call day=%s stage=%s step=%s model=%s effort=%s input_tokens=%d output_tokens=%d thinking_chars=%d answer_chars=%d seconds=%.3f stop_reason=%s",
        target_day.isoformat(),
        stage,
        step,
        model,
        effort or "none",
        input_tokens,
        output_tokens,
        thinking_chars,
        answer_chars,
        round(max(0.0, elapsed_seconds), 3),
        stop_reason or "unknown",
    )


def _extract_card_market_and_outcome_summary(card: Mapping[str, Any]) -> tuple[str, str]:
    """Return `(market_ids_str, outcome_names_str)` with zero percentages."""
    if isinstance(card.get("source"), Mapping):
        src = card["source"]
        mid = str(src.get("market_id") if src.get("market_id") is not None else "")
        oname = str(src.get("outcome_name") or "")
        return mid or "none", oname or "none"
    if card.get("kind") == "versus":
        mids: list[str] = []
        onames: list[str] = []
        for opt in card.get("options") or ():
            if isinstance(opt, Mapping):
                if opt.get("market_id") is not None:
                    mids.append(str(opt["market_id"]))
                if opt.get("outcome_name"):
                    onames.append(str(opt["outcome_name"]))
        return ",".join(mids) or "none", ",".join(onames) or "none"
    if card.get("kind") == "leader":
        mid = str(card.get("market_id") if card.get("market_id") is not None else "") or "none"
        onames = [
            str(opt.get("outcome_name"))
            for opt in (card.get("options") or ())
            if isinstance(opt, Mapping) and opt.get("outcome_name")
        ]
        return mid, ",".join(onames) or "none"
    return "none", "none"


_CREDENTIAL_REDACT_RE = re.compile(
    r"(?:sk-ant-[A-Za-z0-9_-]+|sk-[A-Za-z0-9_-]{12,}|Bearer\s+[A-Za-z0-9._-]+|x-api-key[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9_-]+)",
    re.IGNORECASE,
)


def _sanitize_log_text(value: Any) -> str:
    """Strip any stray '%' and normalize whitespace so logs never display percentages."""
    return " ".join(str(value or "").replace("%", "pct").split())


def _sanitize_provider_error(exc: BaseException) -> str:
    """Return a single-line provider/refusal message with any credential redacted."""
    body = getattr(exc, "body", None)
    detail = ""
    if isinstance(body, Mapping):
        err_obj = body.get("error")
        if isinstance(err_obj, Mapping) and err_obj.get("message"):
            detail = str(err_obj["message"])
        elif body.get("message"):
            detail = str(body["message"])
    raw = f"{type(exc).__name__}: {detail or str(exc)}".strip()
    redacted = _CREDENTIAL_REDACT_RE.sub("[REDACTED]", raw)
    return " ".join(redacted.replace("%", "pct").split())[:280]


def _log_writer_card(
    target_day: date,
    *,
    status: str,
    step: str,
    card: Mapping[str, Any],
    reason: Optional[str] = None,
) -> None:
    """Log one line per model-written card (no percentages) for log-only inspection."""
    kind = str(card.get("kind") or "unknown")
    topic = str(card.get("topic") or "unknown")
    market_id_str, outcome_str = _extract_card_market_and_outcome_summary(card)
    prompt = _sanitize_log_text(card.get("prompt"))
    short = _sanitize_log_text(card.get("short"))
    context = _sanitize_log_text(card.get("context"))
    roast_fmt = ""
    roast_args: tuple[Any, ...] = ()
    if kind == "chance":
        raw_high = card.get("roastHigh") if card.get("roastHigh") is not None else card.get("roast_high")
        raw_low = card.get("roastLow") if card.get("roastLow") is not None else card.get("roast_low")
        roast_fmt = " roast_high=%r roast_low=%r"
        roast_args = (_sanitize_log_text(raw_high), _sanitize_log_text(raw_low))
    if reason:
        logger.info(
            "guess_daily_writer_card day=%s status=%s step=%s kind=%s topic=%s market_id=%s outcome=%r prompt=%r short=%r context=%r"
            + roast_fmt
            + " reason=%s",
            target_day.isoformat(),
            status,
            step,
            kind,
            topic,
            market_id_str,
            outcome_str,
            prompt,
            short,
            context,
            *roast_args,
            reason,
        )
    else:
        logger.info(
            "guess_daily_writer_card day=%s status=%s step=%s kind=%s topic=%s market_id=%s outcome=%r prompt=%r short=%r context=%r"
            + roast_fmt,
            target_day.isoformat(),
            status,
            step,
            kind,
            topic,
            market_id_str,
            outcome_str,
            prompt,
            short,
            context,
            *roast_args,
        )


def _extract_usage_tokens(resp: Any) -> tuple[int, int]:
    usage = getattr(resp, "usage", None)
    if usage is None:
        return 0, 0
    p_tok = getattr(usage, "prompt_tokens", None)
    c_tok = getattr(usage, "completion_tokens", None)
    if p_tok is None and c_tok is None:
        p_tok = getattr(usage, "input_tokens", None)
        c_tok = getattr(usage, "output_tokens", None)
    p = int(p_tok) if isinstance(p_tok, int) and p_tok >= 0 else 0
    c = int(c_tok) if isinstance(c_tok, int) and c_tok >= 0 else 0
    return p, c


def _extract_json_payload(raw_content: str) -> Optional[dict[str, Any]]:
    """Parse a JSON object response, stripping optional markdown fences."""
    text = str(raw_content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    return dict(parsed) if isinstance(parsed, Mapping) else None


def _build_second_look_card_summary(
    idx: int,
    card: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    """Summarize one card and its ground-truth market facts (ZERO probabilities/percentages)."""
    summary: dict[str, Any] = {
        "idx": idx,
        "kind": str(card.get("kind") or ""),
        "topic": str(card.get("topic") or ""),
        "prompt": str(card.get("prompt") or ""),
        "short": str(card.get("short") or ""),
        "context": _sanitize_log_text(card.get("context")),
    }
    if card.get("sub"):
        summary["sub"] = _sanitize_log_text(card.get("sub"))
    if summary["kind"] == "chance":
        raw_high = card.get("roastHigh") if card.get("roastHigh") is not None else card.get("roast_high")
        raw_low = card.get("roastLow") if card.get("roastLow") is not None else card.get("roast_low")
        summary["roast_high"] = _sanitize_log_text(raw_high)
        summary["roast_low"] = _sanitize_log_text(raw_low)
    src = card.get("source")
    if isinstance(src, Mapping):
        try:
            mid = int(src.get("market_id"))
        except (TypeError, ValueError):
            mid = 0
        detail = market_details.get(mid, {})
        summary["target"] = {
            "market_id": mid,
            "market_name": detail.get("name"),
            "description": _sanitize_log_text(detail.get("description"))[:300],
            "rules": _sanitize_log_text(_extract_market_rules_text(detail))[:300],
            "outcome_name": src.get("outcome_name"),
            "end_date": detail.get("resolution_date"),
        }
    else:
        opts = card.get("options")
        fallback_mid = card.get("market_id")
        option_rows: list[dict[str, Any]] = []
        if isinstance(opts, Sequence) and not isinstance(opts, (str, bytes)):
            for opt in opts:
                if not isinstance(opt, Mapping):
                    continue
                raw_mid = opt.get("market_id") if opt.get("market_id") is not None else fallback_mid
                try:
                    opt_mid = int(raw_mid)
                except (TypeError, ValueError):
                    opt_mid = 0
                detail = market_details.get(opt_mid, {})
                option_rows.append(
                    {
                        "label": opt.get("label"),
                        "short": opt.get("short"),
                        "market_id": opt_mid,
                        "market_name": detail.get("name"),
                        "description": _sanitize_log_text(detail.get("description"))[:300],
                        "rules": _sanitize_log_text(_extract_market_rules_text(detail))[:300],
                        "outcome_name": opt.get("outcome_name"),
                        "end_date": detail.get("resolution_date"),
                    }
                )
        summary["options"] = option_rows
    return summary


def _extract_json_verdicts_salvaged(raw_content: str) -> list[dict[str, Any]]:
    """Salvage any complete verdict objects from a truncated `{"verdicts": [...]}` reply."""
    text_str = str(raw_content or "").strip()
    if text_str.startswith("```"):
        text_str = re.sub(r"^```(?:json)?\s*|\s*```$", "", text_str, flags=re.IGNORECASE | re.DOTALL).strip()
    verdicts_key = re.search(r'"verdicts"\s*:\s*\[', text_str)
    if not verdicts_key:
        return []
    pos = verdicts_key.end()
    decoder = json.JSONDecoder()
    salvaged: list[dict[str, Any]] = []
    n = len(text_str)
    while pos < n:
        while pos < n and text_str[pos] in " \t\r\n,":
            pos += 1
        if pos >= n or text_str[pos] == "]":
            break
        if text_str[pos] != "{":
            next_brace = text_str.find("{", pos)
            if next_brace == -1:
                break
            pos = next_brace
        try:
            obj, end_pos = decoder.raw_decode(text_str, pos)
        except json.JSONDecodeError:
            break
        if isinstance(obj, Mapping):
            salvaged.append(dict(obj))
        pos = end_pos
    return salvaged


def _build_second_look_messages(
    cards: Sequence[Mapping[str, Any]],
    market_details: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, str]]:
    """Build prompt-vs-outcome grounding, context-lean, roast-specificity, and casual-fan check messages (zero percentages sent)."""
    system_prompt = (
        "You verify factual grounding, edition/condition completeness, clue neutrality, casual-fan recognition, and "
        "roast specificity of /guess prediction cards against their underlying market titles, descriptions, rules, "
        "outcome names, and end dates.\n"
        "For each item in `cards`, answer all four checks:\n"
        "1. `ok` (boolean): true iff `prompt`, `short`, any option `label`/`short`, mentioned dates, and any "
        "`roast_high`/`roast_low` accurately match `outcome_name`, `market_name`, `description`, `rules`, and `end_date` "
        "without inverting Yes/No, swapping winners/teams, or adding unsupported facts. Set `ok`: false if the market "
        "carries an edition (year, season, or deadline) that the statement leaves out, or drops/changes a condition "
        "(such as `at least`, `more than`, `before`, or `by`).\n"
        "2. `context_leans` (boolean): true if `context` (or `sub`) gives away, hints at, or leans toward the "
        "answer, favorite, or underdog rather than giving neutral background; false when neutral.\n"
        "3. `casual_fan_knows` (boolean): true if a casual fan knows what the main subject/person/event is without "
        "Googling; false if obscure, niche insider jargon, or an unknown figure.\n"
        "4. `roast_specific` (boolean): for `chance` cards (those with `roast_high`/`roast_low`), answer whether "
        "each roast belongs to THIS card (false if `roast_high` or `roast_low` could be put under a different card "
        "unchanged; true if clearly tied to this card's subject/domain; always true for non-`chance` cards).\n"
        'Return strict JSON ONLY: {"verdicts": [{"idx": 0, "ok": true, "context_leans": false, "casual_fan_knows": true, "roast_specific": true, "reason": "ok"}, ...]}.\n'
        'Set `ok`: false, `context_leans`: true, `casual_fan_knows`: false, or `roast_specific`: false with a brief reason whenever a card fails that check.'
    )
    payload = {
        "cards": [
            _build_second_look_card_summary(idx, card, market_details)
            for idx, card in enumerate(cards)
        ]
    }
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=True, separators=(",", ":"))},
    ]


def _run_second_look_check(
    cards: Sequence[Mapping[str, Any]],
    *,
    market_details: Mapping[int, Mapping[str, Any]],
    second_look_client: Any,
    budget: JobBudget,
    call_day: date,
    target_day: date,
    step_label: str,
) -> tuple[dict[int, tuple[Optional[str], str]], tuple[int, int, Optional[float]], Optional[str]]:
    """Run the second-look model on mechanically valid cards and return per-idx verdicts."""
    messages = _build_second_look_messages(cards, market_details)
    call_started = time.monotonic()
    try:
        chat_res = complete_chat_detailed(
            "guess_daily_second_look",
            second_look_client,
            messages=messages,
            max_output_tokens=SECOND_LOOK_MAX_OUTPUT_TOKENS,
            temperature=0.0,
            max_retries=0,
            job_budget=budget,
            today=call_day,
            stream=True,
            response_format={"type": "json_object"},
        )
    except LLMCallRefused as exc:
        err_msg = _sanitize_provider_error(exc)
        logger.error(
            "guess_daily_second_look_error day=%s step=%s err=%s",
            target_day.isoformat(),
            step_label,
            err_msg,
        )
        return {}, (0, 0, 0.0), err_msg
    except Exception as exc:
        err_msg = _sanitize_provider_error(exc)
        logger.error(
            "guess_daily_second_look_error day=%s step=%s err=%s",
            target_day.isoformat(),
            step_label,
            err_msg,
        )
        return {}, (0, 0, 0.0), err_msg

    resp = chat_res.response
    p_tok, c_tok = _extract_usage_tokens(resp)
    cost_delta: Optional[float]
    if chat_res.cost_usd is not None:
        cost_delta = chat_res.cost_usd
    else:
        cost_delta = estimate_cost_usd(chat_res.model, getattr(resp, "usage", None))

    raw_text = _extract_response_text(resp)
    _log_writer_call(
        target_day,
        stage="second_look",
        step=step_label,
        model=chat_res.model,
        effort=effort_for_task("guess_daily_second_look", chat_res.model),
        input_tokens=p_tok,
        output_tokens=c_tok,
        thinking_chars=_extract_thinking_chars(resp),
        answer_chars=len(raw_text),
        elapsed_seconds=time.monotonic() - call_started,
        stop_reason=_response_stop_reason(resp),
    )
    truncated = _is_response_truncated(resp)
    payload = _extract_json_payload(raw_text)
    raw_verdicts = payload.get("verdicts") if isinstance(payload, Mapping) else None
    if not isinstance(raw_verdicts, list):
        salvaged = _extract_json_verdicts_salvaged(raw_text)
        if salvaged:
            raw_verdicts = salvaged
        else:
            err_label = "second_look_cut_off" if truncated else "invalid_verdicts_json"
            logger.error(
                "guess_daily_second_look_error day=%s step=%s err=%s",
                target_day.isoformat(),
                step_label,
                err_label,
            )
            return {}, (p_tok, c_tok, cost_delta), err_label

    verdicts: dict[int, tuple[Optional[str], str]] = {}
    for item in raw_verdicts:
        if not isinstance(item, Mapping):
            continue
        raw_idx = item.get("idx")
        if isinstance(raw_idx, bool) or not isinstance(raw_idx, int):
            continue
        ok = bool(item.get("ok"))
        raw_leans = item.get("context_leans")
        context_leans = bool(raw_leans) if raw_leans is not None else False
        raw_known = item.get("casual_fan_knows")
        casual_fan_knows = bool(raw_known) if raw_known is not None else True
        raw_roast_spec = item.get("roast_specific")
        roast_specific = bool(raw_roast_spec) if raw_roast_spec is not None else True

        reject_code: Optional[str] = None
        if not ok:
            reject_code = "second_look_mismatch"
        elif context_leans:
            reject_code = "second_look_context_leans"
        elif not casual_fan_knows:
            reject_code = "second_look_obscure_subject"
        elif not roast_specific:
            reject_code = "second_look_roast_too_general"

        reason = _sanitize_log_text(item.get("reason")) or (reject_code or "ok")
        verdicts[raw_idx] = (reject_code, reason)
    sl_err = "second_look_cut_off" if (truncated and len(verdicts) < len(cards)) else None
    if sl_err:
        logger.warning(
            "guess_daily_second_look_cut_off day=%s step=%s verified=%d total=%d",
            target_day.isoformat(),
            step_label,
            len(verdicts),
            len(cards),
        )
    return verdicts, (p_tok, c_tok, cost_delta), sl_err


def _run_day_subject_overlap_check(
    day_cards: Sequence[Mapping[str, Any]],
    *,
    market_details: Mapping[int, Mapping[str, Any]],
    second_look_client: Any,
    budget: JobBudget,
    call_day: date,
    target_day: date,
) -> tuple[list[tuple[int, int, str]], tuple[int, int, Optional[float]], Optional[str]]:
    """Ask the judge once after drafting which pairs of cards share a subject (8:00 AM PT)."""
    items = [
        {
            "idx": idx,
            "kind": str(c.get("kind") or ""),
            "prompt": str(c.get("prompt") or ""),
            "short": str(c.get("short") or ""),
            "market_ids": _referenced_market_ids(c),
            "market_names": [
                str((market_details.get(mid) or {}).get("name") or "")
                for mid in _referenced_market_ids(c)
            ],
        }
        for idx, c in enumerate(day_cards)
    ]
    messages = [
        {
            "role": "system",
            "content": (
                "Which pairs of cards in this drafted /guess day share a subject?\n"
                "Rules: no person, team, film, show, award, or event twice anywhere in the day; "
                "a sports league or an awards show may appear at most twice in different awards/competitions.\n"
                'Return strict JSON ONLY: {"duplicate_pairs": [[idx_a, idx_b, "brief reason"], ...]}. '
                'If no pair violates the rules, return {"duplicate_pairs": []}.'
            ),
        },
        {"role": "user", "content": json.dumps({"cards": items}, ensure_ascii=True, separators=(",", ":"))},
    ]
    call_started = time.monotonic()
    try:
        chat_res = complete_chat_detailed(
            "guess_daily_second_look",
            second_look_client,
            messages=messages,
            max_output_tokens=SECOND_LOOK_MAX_OUTPUT_TOKENS,
            temperature=0.0,
            max_retries=0,
            job_budget=budget,
            today=call_day,
            stream=True,
            response_format={"type": "json_object"},
        )
    except Exception as exc:
        err_msg = _sanitize_provider_error(exc)
        logger.warning("guess_daily_subject_overlap_error day=%s err=%s", target_day.isoformat(), err_msg)
        return [], (0, 0, 0.0), err_msg

    resp = chat_res.response
    p_tok, c_tok = _extract_usage_tokens(resp)
    cost_delta = (
        chat_res.cost_usd
        if chat_res.cost_usd is not None
        else estimate_cost_usd(chat_res.model, getattr(resp, "usage", None))
    )
    raw_text = _extract_response_text(resp)
    _log_writer_call(
        target_day,
        stage="day_overlap",
        step="all",
        model=chat_res.model,
        effort=effort_for_task("guess_daily_second_look", chat_res.model),
        input_tokens=p_tok,
        output_tokens=c_tok,
        thinking_chars=_extract_thinking_chars(resp),
        answer_chars=len(raw_text),
        elapsed_seconds=time.monotonic() - call_started,
        stop_reason=_response_stop_reason(resp),
    )
    payload = _extract_json_payload(raw_text)
    raw_pairs = payload.get("duplicate_pairs") if isinstance(payload, Mapping) else None
    pairs: list[tuple[int, int, str]] = []
    if isinstance(raw_pairs, list):
        for row in raw_pairs:
            if isinstance(row, (list, tuple)) and len(row) >= 2:
                try:
                    a, b = int(row[0]), int(row[1])
                except (TypeError, ValueError):
                    continue
                if 0 <= a < len(day_cards) and 0 <= b < len(day_cards) and a != b:
                    lo, hi = min(a, b), max(a, b)
                    why = _sanitize_log_text(row[2]) if len(row) >= 3 else "shared_subject"
                    pairs.append((lo, hi, why or "shared_subject"))
    return pairs, (p_tok, c_tok, cost_delta), None


def _coerce_plan_market_id(value: Any) -> Optional[int]:
    """Coerce a plan entry market identifier to int, returning None when invalid."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _plan_entry_market_ids(entry: Mapping[str, Any]) -> list[int]:
    """Extract referenced integer market IDs from a Stage-1 plan entry."""
    raw_values: list[Any] = []
    raw_list = entry.get("market_ids")
    if isinstance(raw_list, Sequence) and not isinstance(raw_list, (str, bytes)):
        raw_values.extend(raw_list)
    raw_values.append(entry.get("market_id"))
    src = entry.get("source")
    if isinstance(src, Mapping):
        raw_values.append(src.get("market_id"))
    for opt in entry.get("options") or ():
        if isinstance(opt, Mapping):
            raw_values.append(opt.get("market_id"))

    deduped: list[int] = []
    seen: set[int] = set()
    for raw in raw_values:
        mid = _coerce_plan_market_id(raw)
        if mid is not None and mid not in seen:
            seen.add(mid)
            deduped.append(mid)
    return deduped


def _build_choose_messages(
    *,
    target_day: date,
    candidates: Sequence[Mapping[str, Any]],
    steps: Sequence[str] = ("easy", "medium", "hard"),
    per_step_count: int = 7,
    already_accepted_market_ids: Sequence[int] = (),
    already_accepted_subjects: Sequence[str] = (),
    recent_refused_cards: Sequence[Mapping[str, Any]] = (),
    approved_pairs: Optional[frozenset[tuple[int, int]]] = None,
    enforce_pairing_groups: bool = False,
    market_details: Optional[Mapping[int, Mapping[str, Any]]] = None,
    spare_topics_needed: Mapping[str, Sequence[str]] | None = None,
    cooling_ids: set[int] | frozenset[int] = frozenset(),
    day_pair_taken: bool = False,
    already_written_topics: Optional[Mapping[str, int]] = None,
) -> list[dict[str, str]]:
    """Build Stage-1 `choose` prompt asking ONLY for the day's planned markets (Call 187)."""
    step_list = [s for s in steps if s in ("easy", "medium", "hard")]
    steps_shape = ", ".join(f'"{s}":[...]' for s in step_list)
    system_prompt = (
        _WRITER_BRIEF_TEXT
        + "\n\n## Stage 1: CHOOSE ONLY — Return the day's market plan (Call 187)\n\n"
        + f'Return compact strict JSON ONLY (no card copy, no markdown fences): {{"plan":{{{steps_shape}}}}}.\n'
        + f"1. For each requested step ({', '.join(step_list)}), list {int(per_step_count)} planned entries (5 primaries + 2 spares).\n"
        + '2. Entry shape: `{"kind":"side|versus|four|leader|chance","market_id":123,"outcome_name":"Yes","reason":"brief reason"}` '
        + '(for single-market head-to-head `"versus"`, use `"market_id":id` and `"outcome_names":[out_a,out_b]` comparing 2 distinct named contenders from one 3+ outcome market with >= 8 pts gap, never `"Yes"` vs `"No"`; '
        + 'for a two-market `"versus"` pair, use `"market_ids":[id_a,id_b]` and `"outcome_names":[out_a,out_b]`; '
        + 'plan 2 single-market `"versus"` entries and at most 1 two-market `"versus"` entry in `"easy"` so the step always lands a valid `"versus"` card; '
        + 'aim to fill that 1 two-market entry every day: when any of `suggested_easy_versus_pairs` is marked `"owner_great":true`, plan the first of those, ahead of every other pair; '
        + 'otherwise set 2 claims every casual fan knows from different worlds side by side to open the day, two different sports or two different topics, 8 to 30 pts apart '
        + '(a baseball team winning the World Series beside a basketball team winning the NBA championship, or beside a famous company going bankrupt), with no shared story needed; '
        + 'take that from `suggested_easy_versus_pairs` marked `"two_worlds":true` when any are present, else use another suggested pair, else a pair with a real shared test or story, else leave it out; '
        + 'for `"leader"`, `"market_id":id` and 4 `"outcome_names"`).\n'
        + "3. Choose ONLY `id`s present in `candidates`. Balance Sports / Stars / Odd stuff (>= 3 of each across the 15 primaries) and ensure ZERO repeated subjects anywhere in the day.\n"
        + "4. Check every `end`, `q`, `desc`, `rules`, and `facts` now, preferring markets whose supplied text gives clear qualifying/timing rules so Stage 2 (`write`) writes grounded `context` strictly from supplied fields with zero substitutions or external trivia."
    )
    user_payload: dict[str, Any] = {
        "target_day": target_day.isoformat(),
        "stage": "choose",
        "steps_needed": {s: int(per_step_count) for s in step_list},
        "candidates": list(candidates),
    }
    fresh_candidates = [c for c in candidates if c["id"] not in cooling_ids]
    if len(fresh_candidates) != len(candidates):
        system_prompt += (
            "\n5. Reserve cooldown_market_ids for a step or topic you cannot fill otherwise."
            " Never repeat a competition across venues or sets of choices."
        )
        user_payload["cooldown_market_ids"] = [c["id"] for c in candidates if c["id"] in cooling_ids]
    if day_pair_taken:
        system_prompt += _DAY_PAIR_TAKEN_CHOOSE_RULE
    if already_written_topics:
        system_prompt += _KEPT_CARDS_CHOOSE_RULE
        user_payload["already_written_topics"] = dict(already_written_topics)
    if spare_topics_needed:
        user_payload["spare_topics_needed"] = {
            step: list(spare_topics_needed[step])
            for step in step_list
            if step in spare_topics_needed
        }
    if already_accepted_market_ids:
        user_payload["already_accepted_market_ids"] = sorted({int(m) for m in already_accepted_market_ids})
    if already_accepted_subjects:
        user_payload["already_accepted_subjects"] = sorted(
            {str(s).strip() for s in already_accepted_subjects if str(s).strip()}
        )
    if recent_refused_cards:
        user_payload["previous_refused_cards"] = list(recent_refused_cards)[-12:]
    from app.utils.live_taste_model import is_live_taste_scoring_enabled

    if is_live_taste_scoring_enabled() and "easy" in step_list and not day_pair_taken:
        pair_suggestions = suggest_daily_relational_versus_pairs(
            fresh_candidates,
            approved_pairs=approved_pairs,
            max_pairs=8,
            require_sheet_v3_relation=enforce_pairing_groups,
            market_details=market_details,
        )
        if pair_suggestions:
            user_payload["suggested_easy_versus_pairs"] = [
                {
                    "market_ids": [p["left_market_id"], p["right_market_id"]],
                    "outcome_names": [p["left_outcome"], p["right_outcome"]],
                    "spread_pts": p["spread_pts"],
                    "bridge_kind": p["bridge_kind"],
                    "two_worlds": p["two_worlds"],
                    "owner_great": p["owner_approved"],
                }
                for p in pair_suggestions
            ]
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=True, separators=(",", ":"))},
    ]


def _extract_day_plan(
    raw_content: str,
    *,
    candidates_by_id: Mapping[int, Mapping[str, Any]],
    steps: Sequence[str],
    blocked_market_ids: set[int] | frozenset[int] = frozenset(),
) -> dict[str, list[dict[str, Any]]]:
    """Parse Stage-1 `{"plan": {...}}` and keep only entries referencing available pool markets."""
    payload = _extract_json_payload(raw_content)
    plan_src: Mapping[str, Any] = {}
    if isinstance(payload, Mapping):
        inner = payload.get("plan")
        plan_src = inner if isinstance(inner, Mapping) else payload
    used_mids: set[int] = set(blocked_market_ids)
    extracted: dict[str, list[dict[str, Any]]] = {s: [] for s in steps}
    for step_key in steps:
        raw_entries = plan_src.get(step_key) if isinstance(plan_src, Mapping) else None
        if not isinstance(raw_entries, Sequence) or isinstance(raw_entries, (str, bytes)):
            continue
        for raw_entry in raw_entries:
            if not isinstance(raw_entry, Mapping):
                continue
            mids = _plan_entry_market_ids(raw_entry)
            if not mids:
                continue
            if any(mid not in candidates_by_id or mid in used_mids for mid in mids):
                continue
            entry = copy.deepcopy(dict(raw_entry))
            used_mids.update(mids)
            extracted[step_key].append(entry)
    return extracted


def _plan_great_pair_first(
    plan: dict[str, list[dict[str, Any]]],
    *,
    candidates: Sequence[Mapping[str, Any]],
    approved_pairs: Optional[frozenset[tuple[int, int]]],
    market_details: Optional[Mapping[int, Mapping[str, Any]]] = None,
) -> dict[str, list[dict[str, Any]]]:
    """Put a pair the owner graded Great first in the easy step, when one can be played.

    The chooser is told to plan it. This makes sure, so the pair is always written and checked.
    A two-market entry the chooser planned stays behind it, for a night when the checks refuse it.
    """
    if not approved_pairs or "easy" not in plan:
        return plan
    if any(tuple(sorted(_plan_entry_market_ids(entry))) in approved_pairs for entry in plan["easy"]):
        return plan
    graded = {mid for pair in approved_pairs for mid in pair}
    great = next(
        (
            row
            for row in suggest_daily_relational_versus_pairs(
                [c for c in candidates if _coerce_plan_market_id(c.get("id")) in graded],
                approved_pairs=approved_pairs,
                max_pairs=1,
                market_details=market_details,
            )
            if row["owner_approved"]
        ),
        None,
    )
    if great is None:
        return plan
    mids = [great["left_market_id"], great["right_market_id"]]
    planned = {
        step_key: [
            entry for entry in entries if not set(mids).intersection(_plan_entry_market_ids(entry))
        ]
        for step_key, entries in plan.items()
    }
    planned["easy"].insert(
        0,
        {
            "kind": "versus",
            "market_ids": mids,
            "outcome_names": [great["left_outcome"], great["right_outcome"]],
            "reason": "A pair the owner graded Great.",
        },
    )
    return planned


def _planned_candidates_for_step(
    step_plan: Sequence[Mapping[str, Any]],
    *,
    candidates_by_id: Mapping[int, Mapping[str, Any]],
    accepted_market_ids: set[int],
    blocked_market_ids: Optional[set[int]] = None,
    preferred_topics: Sequence[str] = (),
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ONLY candidate stubs & plan entries belonging to `step_plan` (excluding accepted/blocked)."""
    blocked = blocked_market_ids or set()
    step_candidates: list[dict[str, Any]] = []
    active_entries: list[dict[str, Any]] = []
    seen_mids: set[int] = set()
    for entry in step_plan:
        mids = _plan_entry_market_ids(entry)
        if not mids or any(mid in accepted_market_ids or mid in blocked or mid not in candidates_by_id for mid in mids):
            continue
        active_entries.append(dict(entry))
    if preferred_topics:
        active_entries = _prioritize_spare_topics(
            active_entries, preferred_topics, candidates_by_id=candidates_by_id
        )
    for entry in active_entries:
        for mid in _plan_entry_market_ids(entry):
            if mid not in seen_mids:
                seen_mids.add(mid)
                step_candidates.append(dict(candidates_by_id[mid]))
    return step_candidates, active_entries


def _floor_spare_plan(
    day_entry: Mapping[str, Any],
    needed: Mapping[str, int],
    plan_by_step: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    candidates_by_id: Mapping[int, Mapping[str, Any]],
    accepted_market_ids: set[int],
    blocked_market_ids: set[int],
    max_daily_pairs: int | None = None,
) -> tuple[str, tuple[str, ...], list[dict[str, Any]], list[dict[str, Any]]] | None:
    """Choose the single spare write that can protect the most floor slots."""
    best = None
    best_score = (0, 0, 0)
    for step, gaps in _uncovered_floor_topics(day_entry).items():
        if not needed[step]:
            continue
        eligible = [
            entry
            for entry in plan_by_step[step]
            if not entry.get("kind") or entry["kind"] in STEP_DESIRED_KINDS[step]
        ]
        if step == "easy" and max_daily_pairs is not None:
            pairs = sum(
                _cross_market_pair_ids(c) is not None
                for c in day_entry["step_cards"][step]
            )
            if pairs >= max_daily_pairs:
                eligible = [e for e in eligible if len(_plan_entry_market_ids(e)) == 1]
        candidates, entries = _planned_candidates_for_step(
            eligible,
            candidates_by_id=candidates_by_id,
            accepted_market_ids=accepted_market_ids,
            blocked_market_ids=blocked_market_ids,
            preferred_topics=gaps,
        )
        offered = {c.get("t") or c.get("topic") for c in candidates}
        matches = tuple(t for t in gaps if t in offered)[: needed[step]]
        if not matches:
            continue
        slots = sum(c["topic"] in matches for c in day_entry["step_cards"][step])
        score = (slots, len(matches), needed[step])
        if score > best_score:
            best_score = score
            best = (step, matches, candidates, entries)
    return best


def _extract_advisor_tool_results(resp: Any) -> list[str]:
    """Return text payloads from any ``advisor_tool_result`` blocks in ``resp.content`` (Call 188)."""
    notes: list[str] = []
    for block in getattr(resp, "content", None) or ():
        btype = block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
        if btype != "advisor_tool_result":
            continue
        raw = block.get("content") if isinstance(block, dict) else getattr(block, "content", None)
        if isinstance(raw, str):
            text_val = raw.strip()
            if text_val:
                notes.append(text_val)
            continue
        if isinstance(raw, dict):
            txt = raw.get("text")
            if isinstance(txt, str) and txt.strip():
                notes.append(txt.strip())
            continue
        if isinstance(raw, (list, tuple)):
            parts: list[str] = []
            for item in raw:
                txt = item.get("text") if isinstance(item, dict) else getattr(item, "text", None)
                if isinstance(txt, str) and txt.strip():
                    parts.append(txt.strip())
            if parts:
                notes.append("\n".join(parts))
            continue
        txt = getattr(raw, "text", None)
        if isinstance(txt, str) and txt.strip():
            notes.append(txt.strip())
    return notes


async def write_guess_daily_day(
    *,
    target_day: date,
    candidates: Sequence[Mapping[str, Any]],
    market_details: Mapping[int, Mapping[str, Any]],
    played_fps: Mapping[str, Any] | set[str],
    reference_time: datetime,
    client: Any,
    second_look_client: Any = None,
    second_look_enabled: bool = True,
    max_calls: int = MAX_WRITER_CALLS_PER_NIGHT,
    max_tokens: int = MAX_WRITER_TOKENS_PER_NIGHT,
    max_cost_usd: float = MAX_WRITER_COST_USD_PER_NIGHT,
    today: Optional[date] = None,
    fixed_plan: Optional[Mapping[str, Any]] = None,
    model_override: Optional[str] = None,
    effort_override: Any = _UNSET,
    advisor_config: Optional[Mapping[str, Any]] = None,
    reserved_stories: Optional[Any] = None,
    avoid_main_market_ids: Optional[Sequence[int] | set[int]] = None,
    approved_pairs: Optional[frozenset[tuple[int, int]] | set[tuple[int, int]]] = None,
    max_daily_pairs: Optional[int] = None,
    enforce_pairing_groups: bool = False,
    require_owner_pair_approval: bool = False,
    lead_card: Optional[Mapping[str, Any]] = None,
    recent_clusters: set[str] | frozenset[str] = frozenset(),
    kept_cards: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    passed_cards_out: Optional[dict[str, list[dict[str, Any]]]] = None,
    dropped_card_ids_out: Optional[set[str]] = None,
) -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
    """Two-stage daily writer: choose planned markets once, then write step cards on those markets.

    ``lead_card`` is a card picked by hand for this day. It counts as one of the easy cards, and
    the day leads with it.

    ``kept_cards`` are cards an earlier try for this same day wrote and passed, by step. Each one that
    still passes every check at today's prices counts, so this try only writes what is missing.
    ``passed_cards_out`` holds the passed cards as they come in, for the next try if this one fails.
    ``dropped_card_ids_out`` collects the cards the whole-day review took out, so no later try keeps them.
    """
    ranking_approved_pairs = frozenset(approved_pairs) if approved_pairs else None
    validation_approved_pairs = approved_pairs if require_owner_pair_approval else None
    effective_enforce_pairing_groups = enforce_pairing_groups
    effective_max_daily_pairs = max_daily_pairs
    call_day_early = today or reference_time.date()
    resolved_writer_model = resolve_model(
        WRITER_TASK_NAME, today=call_day_early, model_override=model_override
    )
    resolved_writer_effort = (
        MODELS[resolved_writer_model].effort
        if effort_override is _UNSET
        else validate_effort_override(resolved_writer_model, effort_override)
    )
    resolved_advisor_model: Optional[str] = None
    if advisor_config is not None:
        resolved_advisor_model = resolve_model(
            WRITER_TASK_NAME,
            today=call_day_early,
            model_override=advisor_config.get("model") or STRONGEST_MODEL,
        )
    validated_by_step: dict[str, list[dict[str, Any]]] = passed_cards_out if passed_cards_out is not None else {}
    validated_by_step.update(easy=[], medium=[], hard=[])
    accepted_fps: set[str] = set(played_fps.keys() if isinstance(played_fps, Mapping) else played_fps)
    accepted_market_ids: set[int] = set()
    accepted_subject_keys: set[str] = set()
    rejection_counts: dict[str, int] = {}
    refused_cards_feedback: list[dict[str, Any]] = []
    seen_refused_fb: set[tuple[str, tuple[int, ...], str]] = set()
    refused_market_ids: set[int] = set()
    market_refusal_counts: dict[int, int] = {}
    twice_refused_market_ids: set[int] = set()
    day_subject_overlap_checked = False
    spare_write_call_used = False

    def _record_refused_card(step_key: str, card: Mapping[str, Any], reason: str) -> None:
        mids = tuple(_referenced_market_ids(card))
        refused_market_ids.update(mids)
        for mid in mids:
            market_refusal_counts[mid] = market_refusal_counts.get(mid, 0) + 1
            if market_refusal_counts[mid] >= 2:
                twice_refused_market_ids.add(mid)
        sig = (step_key, mids, reason)
        if sig not in seen_refused_fb:
            seen_refused_fb.add(sig)
            refused_cards_feedback.append({"step": step_key, "market_ids": list(mids), "reason": reason})

    recent_clusters = _recent_keys(played_fps, recent_clusters)
    lead_card_id: Optional[str] = None
    day_pair_taken = False
    if lead_card is not None:
        lead = {**copy.deepcopy(dict(lead_card)), "id": f"w_e_{template_content_fingerprint(lead_card)}"}
        validated_by_step["easy"].append(lead)
        accepted_fps.update({card_claim_fingerprint(lead), template_content_fingerprint(lead)})
        # A recent opener remains a reserve. Its other leg must not claim
        # a fresh market that could complete an entirely fresh set.
        if story_clusters(lead, market_details).isdisjoint(recent_clusters):
            lead_card_id = lead["id"]
            day_pair_taken = (
                effective_max_daily_pairs is not None
                and effective_max_daily_pairs <= 1
                and _cross_market_pair_ids(lead) is not None
            )
            lead_market_ids = set(_referenced_market_ids(lead))
            accepted_market_ids.update(lead_market_ids)
            accepted_subject_keys.update(_card_subject_keys(lead, market_details))
            candidates = [c for c in candidates if int(c["id"]) not in lead_market_ids]

    candidates = filter_candidate_pool_for_day(
        candidates,
        market_details=market_details,
        target_day=target_day,
        reference_time=reference_time,
        played_fps=accepted_fps,
        recent_clusters=recent_clusters,
    )
    if reserved_stories is not None:
        from app.utils.oddly_fun_spoiler_guard import template_conflicts_with_reservation

        candidates = [
            cand
            for cand in candidates
            if template_conflicts_with_reservation(
                {
                    "market_id": cand.get("id"),
                    "name": cand.get("n") or cand.get("name"),
                },
                reserved_stories,
                market_details=market_details,
            )
            is None
        ]
    candidates_by_id: dict[int, Mapping[str, Any]] = {int(c["id"]): c for c in candidates}
    cooling_ids = {
        mid for mid in candidates_by_id if _cooling(mid, market_details[mid], recent_clusters)
    }
    avoid_main_set: set[int] = {int(mid) for mid in (avoid_main_market_ids or ())}
    avoid_main_candidates_excluded = (
        sum(1 for cid in candidates_by_id if cid in avoid_main_set) if avoid_main_set else 0
    )
    allowed_candidate_outcomes: dict[int, set[str]] = {
        int(cand["id"]): {
            str(item[0])
            for item in (cand.get("o") or ())
            if isinstance(item, (list, tuple)) and len(item) >= 1
        }
        for cand in candidates
    }

    kept_count = 0
    topics_written = {t: 0 for t in ALLOWED_TOPICS}
    for card in validated_by_step["easy"]:
        topics_written[str(card.get("topic"))] = topics_written.get(str(card.get("topic")), 0) + 1
    for step_key in ("easy", "medium", "hard"):
        for raw_card in (kept_cards or {}).get(step_key) or ():
            card = copy.deepcopy(dict(raw_card))
            card["topic"] = str(card.get("topic") or "").strip()
            market_ids = _referenced_market_ids(card)
            is_pair = _cross_market_pair_ids(card) is not None
            pairs_kept = sum(_cross_market_pair_ids(c) is not None for c in validated_by_step["easy"])
            if (
                len(validated_by_step[step_key]) >= _KEPT_CARDS_PER_STEP
                or topics_written.get(card["topic"], 0) >= _KEPT_CARDS_PER_TOPIC
                or not market_ids
                or any(mid not in candidates_by_id or mid in avoid_main_set for mid in market_ids)
                or (is_pair and effective_max_daily_pairs is not None and pairs_kept >= effective_max_daily_pairs)
                or not validate_written_card(
                    card,
                    expected_step=step_key,
                    market_details=market_details,
                    reference_time=reference_time,
                    day_seed=target_day.isoformat(),
                    played_fps=accepted_fps,
                    allowed_candidate_outcomes=allowed_candidate_outcomes,
                    used_market_ids=accepted_market_ids,
                    used_subject_keys=accepted_subject_keys,
                    recent_clusters=recent_clusters,
                    allow_recent=True,
                    reserved_stories=reserved_stories,
                    approved_pairs=validation_approved_pairs,
                    enforce_pairing_groups=effective_enforce_pairing_groups,
                )
            ):
                continue
            accepted_fps.update({card_claim_fingerprint(card), template_content_fingerprint(card)})
            accepted_market_ids.update(market_ids)
            accepted_subject_keys.update(_card_subject_keys(card, market_details))
            validated_by_step[step_key].append(card)
            topics_written[card["topic"]] = topics_written.get(card["topic"], 0) + 1
            kept_count += 1
            if is_pair and effective_max_daily_pairs is not None and effective_max_daily_pairs <= 1:
                day_pair_taken = True
            _log_writer_card(target_day, status="kept", step=step_key, card=card)

    candidate_pool_per_topic: dict[str, int] = {t: 0 for t in ALLOWED_TOPICS}
    for cand in candidates:
        t = str(cand.get("t") or cand.get("topic") or "")
        if t in candidate_pool_per_topic:
            candidate_pool_per_topic[t] += 1

    llm_calls = 0
    choose_calls = 0
    write_calls = 0
    truncated_calls = 0
    truncated_before_any_card = 0
    truncated_between_cards = 0
    last_second_look_error: Optional[str] = None
    second_look_calls = 0
    second_look_checked = 0
    second_look_refused = 0
    second_look_errors = 0
    writer_prompt_tokens = 0
    writer_completion_tokens = 0
    writer_total_tokens = 0
    writer_cost_usd = 0.0
    advisor_input_tokens = 0
    advisor_output_tokens = 0
    advisor_notes: list[dict[str, Any]] = []
    second_look_prompt_tokens = 0
    second_look_completion_tokens = 0
    second_look_total_tokens = 0
    second_look_cost_usd = 0.0
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    estimated_cost_usd = 0.0
    unknown_cost = False
    stopped_reason: Optional[str] = None
    built_day_entry: Optional[dict[str, Any]] = None
    builder_retry_step: Optional[str] = None
    truncated_steps: set[str] = set()
    truncated_between_cards_steps: set[str] = set()
    write_effort_stepped_down = False
    write_high_cutoff_retry_step: Optional[str] = None
    budget = JobBudget(max_cost_usd)
    call_day = today or reference_time.date()
    step_cycle = ("easy", "medium", "hard")

    def _writer_extra_kwargs(model_name: str) -> dict[str, Any]:
        extra_kwargs: dict[str, Any] = {"response_format": {"type": "json_object"}}
        if (
            advisor_config is not None
            and resolved_advisor_model is not None
            and MODELS[model_name].provider == "anthropic"
        ):
            extra_kwargs["tools"] = [
                {
                    "type": "advisor_20260301",
                    "name": "advisor",
                    "model": resolved_advisor_model,
                    "max_uses": int(advisor_config.get("max_uses", 2)),
                    "max_tokens": int(advisor_config.get("max_tokens", 2048)),
                }
            ]
            extra_kwargs["extra_headers"] = {
                "anthropic-beta": str(
                    advisor_config.get("beta_header") or "advisor-tool-2026-03-01"
                )
            }
        return extra_kwargs

    def _book_writer_chat(chat_res: Any, *, stage: str, step: str, effort: Optional[str], call_elapsed: float) -> tuple[str, Optional[str], bool]:
        nonlocal llm_calls, writer_prompt_tokens, writer_completion_tokens, writer_total_tokens
        nonlocal prompt_tokens, completion_tokens, total_tokens, writer_cost_usd, estimated_cost_usd, unknown_cost
        nonlocal advisor_input_tokens, advisor_output_tokens
        llm_calls += 1
        resp = chat_res.response
        p_tok, c_tok = _extract_usage_tokens(resp)
        usage = getattr(resp, "usage", None)
        adv_in, adv_out = extract_advisor_iteration_tokens(usage)
        advisor_input_tokens += adv_in
        advisor_output_tokens += adv_out
        for note_text in _extract_advisor_tool_results(resp):
            advisor_notes.append({"stage": stage, "step": step, "text": note_text})
        in_with_adv = p_tok + adv_in
        out_with_adv = c_tok + adv_out
        writer_prompt_tokens += p_tok
        writer_completion_tokens += c_tok
        writer_total_tokens += p_tok + c_tok
        prompt_tokens += in_with_adv
        completion_tokens += out_with_adv
        total_tokens += in_with_adv + out_with_adv
        if chat_res.cost_usd is None:
            cost_fallback = estimate_cost_usd(
                chat_res.model, usage, advisor_model=resolved_advisor_model
            )
            if cost_fallback is None:
                unknown_cost = True
            else:
                writer_cost_usd += cost_fallback
                estimated_cost_usd += cost_fallback
        else:
            writer_cost_usd += chat_res.cost_usd
            estimated_cost_usd += chat_res.cost_usd
        content = _extract_response_text(resp)
        stop_reason = _response_stop_reason(resp)
        truncated = _is_response_truncated(resp)
        _log_writer_call(
            target_day,
            stage=stage,
            step=step,
            model=chat_res.model,
            effort=effort,
            input_tokens=in_with_adv,
            output_tokens=out_with_adv,
            thinking_chars=_extract_thinking_chars(resp),
            answer_chars=len(content),
            elapsed_seconds=call_elapsed,
            stop_reason=stop_reason,
        )
        return content, stop_reason, truncated

    def _run_choose(
        steps_to_plan: Sequence[str],
        *,
        blocked_mids: set[int],
        per_step_count: int = 7,
        spare_topics_needed: Mapping[str, Sequence[str]] | None = None,
    ) -> Optional[dict[str, list[dict[str, Any]]]]:
        nonlocal choose_calls, truncated_calls, stopped_reason
        if not candidates or total_tokens >= max_tokens:
            return None
        step_label = "all" if tuple(steps_to_plan) == step_cycle else ",".join(steps_to_plan)
        pool_for_choose = [c for c in candidates if int(c["id"]) not in blocked_mids]
        if not pool_for_choose:
            stopped_reason = "no_candidate_markets"
            return None
        choose_msgs = _build_choose_messages(
            target_day=target_day,
            candidates=pool_for_choose,
            cooling_ids=cooling_ids,
            steps=steps_to_plan,
            per_step_count=per_step_count,
            spare_topics_needed=spare_topics_needed,
            already_accepted_market_ids=sorted(accepted_market_ids),
            already_accepted_subjects=sorted(accepted_subject_keys),
            recent_refused_cards=refused_cards_feedback,
            approved_pairs=ranking_approved_pairs,
            enforce_pairing_groups=effective_enforce_pairing_groups,
            market_details=market_details,
            day_pair_taken=day_pair_taken,
            already_written_topics=topics_written if kept_count else None,
        )
        choose_efforts: tuple[Optional[str], ...] = (
            WRITER_DEFAULT_EFFORT_ORDER if effort_override is _UNSET else (resolved_writer_effort,)
        )
        for effort_choice in choose_efforts:
            if total_tokens >= max_tokens:
                stopped_reason = "token_ceiling_reached"
                return None
            choose_room = min(CHOOSE_MAX_OUTPUT_TOKENS, max(1, max_tokens - total_tokens))
            choose_model = resolve_model(
                "guess_daily_writer", today=call_day, model_override=model_override
            )
            choose_effort = (
                (effort_choice if effort_override is _UNSET else effort_override)
                if MODELS[choose_model].provider == "anthropic"
                else _UNSET
            )
            call_started = time.monotonic()
            try:
                chat_res = complete_chat_detailed(
                    "guess_daily_writer",
                    client,
                    messages=choose_msgs,
                    max_output_tokens=choose_room,
                    temperature=WRITER_TEMPERATURE,
                    max_retries=0,
                    job_budget=budget,
                    today=call_day,
                    stream=True,
                    model_override=model_override,
                    effort_override=choose_effort,
                    **_writer_extra_kwargs(choose_model),
                )
            except LLMCallRefused as exc:
                err_msg = _sanitize_provider_error(exc)
                logger.error("guess_daily_writer_refused day=%s stage=choose step=%s effort=%s err=%s", target_day.isoformat(), step_label, effort_choice, err_msg)
                stopped_reason = f"llm_refused:{err_msg}"
                return None
            except Exception as exc:
                err_msg = _sanitize_provider_error(exc)
                logger.error("guess_daily_writer_refused day=%s stage=choose step=%s effort=%s err=%s", target_day.isoformat(), step_label, effort_choice, err_msg)
                stopped_reason = f"provider_refused:{err_msg}"
                return None
            choose_calls += 1
            content, stop_reason, truncated = _book_writer_chat(
                chat_res,
                stage="choose",
                step=step_label,
                effort=effort_choice,
                call_elapsed=time.monotonic() - call_started,
            )
            extracted_plan = _extract_day_plan(
                content,
                candidates_by_id=candidates_by_id,
                steps=steps_to_plan,
                blocked_market_ids=blocked_mids,
            )
            if day_pair_taken and "easy" in extracted_plan:
                extracted_plan["easy"] = [
                    entry
                    for entry in extracted_plan["easy"]
                    if len(set(_plan_entry_market_ids(entry))) < 2
                ]
            day_pair_is_settled = lead_card_id is not None or day_pair_taken or any(
                tuple(sorted(_cross_market_pair_ids(card) or ())) in (ranking_approved_pairs or ())
                for card in validated_by_step["easy"]
            )
            if any(extracted_plan.values()) and not day_pair_is_settled:
                extracted_plan = _plan_great_pair_first(
                    extracted_plan,
                    candidates=[c for c in pool_for_choose if c["id"] not in cooling_ids],
                    approved_pairs=ranking_approved_pairs,
                    market_details=market_details,
                )
            has_usable_plan = any(extracted_plan.get(s) for s in steps_to_plan)
            if total_tokens >= max_tokens:
                if has_usable_plan:
                    return extracted_plan
                stopped_reason = "token_ceiling_reached"
                return None
            if truncated and not has_usable_plan:
                truncated_calls += 1
                logger.warning(
                    "guess_daily_writer_answer_cut_off day=%s stage=choose step=%s effort=%s stop_reason=%s cutoff_kind='cut off before any plan was written'",
                    target_day.isoformat(),
                    step_label,
                    effort_choice,
                    stop_reason or "max_tokens",
                )
                if effort_override is _UNSET and effort_choice == WRITER_PRIMARY_EFFORT:
                    continue
                stopped_reason = "cut off before any plan was written"
                return None
            if not has_usable_plan:
                stopped_reason = "empty_day_plan"
                return None
            return extracted_plan
        return None

    def _review_whole_day(day: dict[str, Any], failure_out: dict[str, str]) -> Optional[dict[str, Any]]:
        """Ask once per try which cards share a subject, drop the later of each two, and build again.

        Without a reviewer there is no day. Kept cards can make one before this try writes anything.
        """
        nonlocal day_subject_overlap_checked, second_look_calls, second_look_refused
        nonlocal second_look_prompt_tokens, second_look_completion_tokens, second_look_total_tokens
        nonlocal prompt_tokens, completion_tokens, total_tokens, unknown_cost
        nonlocal second_look_cost_usd, estimated_cost_usd, stopped_reason
        if not second_look_enabled or day_subject_overlap_checked:
            return day
        if second_look_client is None:
            stopped_reason = "second_look_unavailable"
            return None
        day_subject_overlap_checked = True
        drafted_pairs: list[tuple[str, dict[str, Any]]] = [
            (sk, c)
            for sk in step_cycle
            for c in (day.get("step_cards", {}).get(sk) or ())
        ]
        dup_pairs, (ov_p, ov_c, ov_cost), _ov_err = _run_day_subject_overlap_check(
            [c for _sk, c in drafted_pairs],
            market_details=market_details,
            second_look_client=second_look_client,
            budget=budget,
            call_day=call_day,
            target_day=target_day,
        )
        second_look_calls += 1
        second_look_prompt_tokens += ov_p
        second_look_completion_tokens += ov_c
        second_look_total_tokens += ov_p + ov_c
        prompt_tokens += ov_p
        completion_tokens += ov_c
        total_tokens += ov_p + ov_c
        if ov_cost is None:
            unknown_cost = True
        else:
            second_look_cost_usd += ov_cost
            estimated_cost_usd += ov_cost
        if dup_pairs:
            drop_ids: set[str] = set()
            for _lo, hi, why in dup_pairs:
                sk_drop, c_drop = drafted_pairs[hi]
                cid_drop = str(c_drop.get("id") or "")
                if cid_drop and cid_drop not in drop_ids:
                    drop_ids.add(cid_drop)
                    if dropped_card_ids_out is not None:
                        dropped_card_ids_out.add(cid_drop)
                    second_look_refused += 1
                    rejection_counts["second_look_duplicate_subject"] = (
                        rejection_counts.get("second_look_duplicate_subject", 0) + 1
                    )
                    _record_refused_card(sk_drop, c_drop, f"second_look_duplicate_subject:{why}")
                    _log_writer_card(
                        target_day,
                        status="refused",
                        step=sk_drop,
                        card=c_drop,
                        reason="second_look_duplicate_subject",
                    )
            if drop_ids:
                for sk in step_cycle:
                    validated_by_step[sk] = [
                        c for c in validated_by_step[sk] if str(c.get("id") or "") not in drop_ids
                    ]
                day = _assemble_day_entry(
                    validated_by_step,
                    day_pt=target_day,
                    market_details=market_details,
                    reference_time=reference_time,
                    failure_out=failure_out,
                    avoid_main_market_ids=avoid_main_set,
                    max_daily_pairs=effective_max_daily_pairs,
                    approved_pairs=ranking_approved_pairs,
                    lead_card_id=lead_card_id,
                    recent_clusters=recent_clusters,
                )
        return day

    plan_by_step: dict[str, list[dict[str, Any]]] = {s: [] for s in step_cycle}
    follow_up_choose_used = False
    if fixed_plan is not None:
        raw_fixed = fixed_plan.get("plan") if isinstance(fixed_plan.get("plan"), Mapping) else fixed_plan
        used_fixed: set[int] = set()
        for sk in step_cycle:
            entries = raw_fixed.get(sk) if isinstance(raw_fixed, Mapping) else None
            if isinstance(entries, Sequence) and not isinstance(entries, (str, bytes)):
                for ent in entries:
                    if not isinstance(ent, Mapping):
                        continue
                    mids = _plan_entry_market_ids(ent)
                    if mids and all(mid in candidates_by_id and mid not in used_fixed for mid in mids):
                        used_fixed.update(mids)
                        plan_by_step[sk].append(dict(ent))
    elif candidates:
        initial_plan = _run_choose(step_cycle, blocked_mids=avoid_main_set | accepted_market_ids)
        if initial_plan is None:
            max_calls = 0
        else:
            plan_by_step = initial_plan
    else:
        stopped_reason = "no_candidate_markets"
        max_calls = 0

    write_attempts_by_step: dict[str, int] = {s: 0 for s in step_cycle}
    spare_choose_used = False
    for attempt_idx in range(max_calls):
        needed = {
            step_key: max(0, 7 - len(validated_by_step[step_key]))
            for step_key in step_cycle
        }
        if all(v == 0 for v in needed.values()):
            day_entry = _assemble_day_entry(
                validated_by_step,
                day_pt=target_day,
                market_details=market_details,
                reference_time=reference_time,
                avoid_main_market_ids=avoid_main_set,
                max_daily_pairs=effective_max_daily_pairs,
                approved_pairs=ranking_approved_pairs,
                lead_card_id=lead_card_id,
                recent_clusters=recent_clusters,
            )
            if day_entry is not None:
                built_day_entry = day_entry
                break
        spare_only_pass = (
            built_day_entry is not None
            and all(len(validated_by_step[s]) >= 5 for s in step_cycle)
            and builder_retry_step is None
        )
        if spare_only_pass and spare_write_call_used:
            day_entry = _assemble_day_entry(
                validated_by_step,
                day_pt=target_day,
                market_details=market_details,
                reference_time=reference_time,
                avoid_main_market_ids=avoid_main_set,
                max_daily_pairs=effective_max_daily_pairs,
                approved_pairs=ranking_approved_pairs,
                lead_card_id=lead_card_id,
                recent_clusters=recent_clusters,
            )
            if day_entry is not None:
                built_day_entry = day_entry
                break
        if total_tokens >= max_tokens:
            stopped_reason = "token_ceiling_reached"
            break
        if not candidates:
            stopped_reason = "no_candidate_markets"
            break

        blocked_for_call = (
            refused_market_ids if spare_only_pass else twice_refused_market_ids
        ) | (avoid_main_set if not spare_only_pass else set())

        # Pick high-effort cutoff retry step or builder-named retry step first,
        # then primaries (<5), then spares (<7).
        if write_high_cutoff_retry_step in step_cycle:
            target_step = write_high_cutoff_retry_step
            write_high_cutoff_retry_step = None
        elif builder_retry_step in step_cycle:
            target_step = builder_retry_step
        elif attempt_idx < len(step_cycle) and needed[step_cycle[attempt_idx]] > 0:
            target_step = step_cycle[attempt_idx]
        else:
            cutoff_incomplete = [s for s in step_cycle if s in truncated_steps and len(validated_by_step[s]) < 5]
            incomplete_primaries = [s for s in step_cycle if len(validated_by_step[s]) < 5]
            if cutoff_incomplete:
                target_step = max(cutoff_incomplete, key=lambda s: needed[s])
            elif incomplete_primaries:
                target_step = max(incomplete_primaries, key=lambda s: needed[s])
            else:
                target_step = max(step_cycle, key=lambda s: needed[s])
        if needed[target_step] == 0 and builder_retry_step != target_step:
            target_step = min(step_cycle, key=lambda s: len(validated_by_step[s]))

        # Adjust primary-vs-spare block list once a valid 15-card day has been built
        # (`built_day_entry is not None`); while no day exists, every card obeys `avoid_main_set` (Call 321).
        if built_day_entry is not None:
            blocked_for_call = refused_market_ids if spare_only_pass else twice_refused_market_ids
        step_candidates, step_plan_entries = _planned_candidates_for_step(
            plan_by_step[target_step],
            candidates_by_id=candidates_by_id,
            accepted_market_ids=accepted_market_ids,
            blocked_market_ids=blocked_for_call,
        )
        # If this step was already attempted and still lacks 5 primaries with no remaining
        # unaccepted planned candidates (or only previously-refused ones), allow ONE follow-up choose.
        step_unblocked_mids = {
            mid
            for ent in step_plan_entries
            for mid in _plan_entry_market_ids(ent)
            if mid not in refused_market_ids
        }
        # Five individually valid cards can still compete for the same slots.
        # Spend the existing single follow-up on the step the builder rejected.
        short_or_rejected = len(validated_by_step[target_step]) < 5 or builder_retry_step == target_step
        needs_more_plan = short_or_rejected and (
            not step_candidates or (write_attempts_by_step[target_step] > 0 and not step_unblocked_mids)
        )
        if needs_more_plan and not follow_up_choose_used and fixed_plan is None:
            follow_up_choose_used = True
            short_steps = [s for s in step_cycle if len(validated_by_step[s]) < 5] or [target_step]
            already_planned_mids = {
                mid
                for s in step_cycle
                for ent in plan_by_step[s]
                for mid in _plan_entry_market_ids(ent)
            }
            extra_plan = _run_choose(
                short_steps,
                blocked_mids=accepted_market_ids | refused_market_ids | already_planned_mids | avoid_main_set,
                per_step_count=5,
            )
            if extra_plan:
                for sk in short_steps:
                    plan_by_step[sk].extend(extra_plan.get(sk) or ())
                step_candidates, step_plan_entries = _planned_candidates_for_step(
                    plan_by_step[target_step],
                    candidates_by_id=candidates_by_id,
                    accepted_market_ids=accepted_market_ids,
                    blocked_market_ids=blocked_for_call,
                )
        elif (
            spare_only_pass
            and avoid_main_set
            and not step_candidates
            and not spare_choose_used
            and fixed_plan is None
        ):
            spare_choose_used = True
            spare_steps = [s for s in step_cycle if needed[s] > 0] or [target_step]
            already_planned_mids = {
                mid
                for s in step_cycle
                for ent in plan_by_step[s]
                for mid in _plan_entry_market_ids(ent)
            }
            extra_spare_plan = _run_choose(
                spare_steps,
                blocked_mids=accepted_market_ids | refused_market_ids | already_planned_mids,
                per_step_count=2,
                spare_topics_needed=_uncovered_floor_topics(built_day_entry) if built_day_entry else None,
            )
            if extra_spare_plan:
                for sk in spare_steps:
                    plan_by_step[sk].extend(extra_spare_plan.get(sk) or ())
                step_candidates, step_plan_entries = _planned_candidates_for_step(
                    plan_by_step[target_step],
                    candidates_by_id=candidates_by_id,
                    accepted_market_ids=accepted_market_ids,
                    blocked_market_ids=blocked_for_call,
                )

        if not step_candidates:
            other_ready = [
                s
                for s in step_cycle
                if needed[s] > 0
                and _planned_candidates_for_step(
                    plan_by_step[s],
                    candidates_by_id=candidates_by_id,
                    accepted_market_ids=accepted_market_ids,
                    blocked_market_ids=blocked_for_call,
                )[0]
            ]
            if not other_ready:
                if spare_only_pass:
                    day_entry = _assemble_day_entry(
                        validated_by_step,
                        day_pt=target_day,
                        market_details=market_details,
                        reference_time=reference_time,
                        avoid_main_market_ids=avoid_main_set,
                        max_daily_pairs=effective_max_daily_pairs,
                        approved_pairs=ranking_approved_pairs,
                        lead_card_id=lead_card_id,
                        recent_clusters=recent_clusters,
                    )
                    if day_entry is not None:
                        built_day_entry = day_entry
                break
            target_step = max(other_ready, key=lambda s: needed[s]) if spare_only_pass else other_ready[0]
            step_candidates, step_plan_entries = _planned_candidates_for_step(
                plan_by_step[target_step],
                candidates_by_id=candidates_by_id,
                accepted_market_ids=accepted_market_ids,
                blocked_market_ids=blocked_for_call,
            )

        spare_topics: tuple[str, ...] = ()
        if spare_only_pass and built_day_entry is not None:
            spare_write_call_used = True
            floor_plan = _floor_spare_plan(
                built_day_entry,
                needed,
                plan_by_step,
                candidates_by_id=candidates_by_id,
                accepted_market_ids=accepted_market_ids,
                blocked_market_ids=blocked_for_call,
                max_daily_pairs=effective_max_daily_pairs,
            )
            if floor_plan:
                target_step, spare_topics, step_candidates, step_plan_entries = (
                    floor_plan
                )

        step_was_between_cards_cutoff = target_step in truncated_between_cards_steps
        if cooling_ids:
            step_candidates.sort(key=lambda c: c["id"] in cooling_ids)
            step_plan_entries.sort(
                key=lambda e: not cooling_ids.isdisjoint(_plan_entry_market_ids(e))
            )
        step_existing = len(validated_by_step[target_step])
        if step_was_between_cards_cutoff or step_existing > 0:
            needed_count = max(1, needed[target_step])
        else:
            needed_count = max(5, needed[target_step])

        step_max_output_tokens = (
            WRITER_CUTOFF_RETRY_MAX_OUTPUT_TOKENS
            if step_was_between_cards_cutoff
            else WRITER_STEP_MAX_OUTPUT_TOKENS.get(target_step, WRITER_MAX_OUTPUT_TOKENS)
        )
        remaining_token_budget = max(1, max_tokens - total_tokens)
        step_max_output_tokens = min(step_max_output_tokens, remaining_token_budget)

        messages = _build_writer_messages(
            target_day=target_day,
            target_step=target_step,
            needed_count=needed_count,
            candidates=step_candidates,
            planned_cards=step_plan_entries,
            already_accepted_market_ids=sorted(accepted_market_ids),
            already_accepted_subjects=sorted(accepted_subject_keys),
            recent_rejections=rejection_counts if write_calls > 0 else None,
            recent_refused_cards=refused_cards_feedback if write_calls > 0 else (),
            retry_missing_only=step_was_between_cards_cutoff,
            existing_step_count=step_existing,
            spare_topics_needed=spare_topics,
            day_pair_taken=day_pair_taken,
        )
        write_model = resolve_model(
            "guess_daily_writer", today=call_day, model_override=model_override
        )
        if effort_override is _UNSET:
            current_write_effort: Optional[str] = (
                WRITER_RETRY_EFFORT if (write_effort_stepped_down or spare_only_pass) else WRITER_PRIMARY_EFFORT
            )
            write_effort_arg = (
                current_write_effort if MODELS[write_model].provider == "anthropic" else _UNSET
            )
        else:
            current_write_effort = resolved_writer_effort
            write_effort_arg = (
                effort_override if MODELS[write_model].provider == "anthropic" else _UNSET
            )
        call_started = time.monotonic()
        try:
            chat_res = complete_chat_detailed(
                "guess_daily_writer",
                client,
                messages=messages,
                max_output_tokens=step_max_output_tokens,
                temperature=WRITER_TEMPERATURE,
                max_retries=0,
                job_budget=budget,
                today=call_day,
                stream=True,
                model_override=model_override,
                effort_override=write_effort_arg,
                **_writer_extra_kwargs(write_model),
            )
        except LLMCallRefused as exc:
            err_msg = _sanitize_provider_error(exc)
            logger.error(
                "guess_daily_writer_refused day=%s step=%s attempt=%d err=%s",
                target_day.isoformat(),
                target_step,
                attempt_idx + 1,
                err_msg,
            )
            stopped_reason = f"llm_refused:{err_msg}"
            break
        except Exception as exc:
            err_msg = _sanitize_provider_error(exc)
            logger.error(
                "guess_daily_writer_refused day=%s step=%s attempt=%d err=%s",
                target_day.isoformat(),
                target_step,
                attempt_idx + 1,
                err_msg,
            )
            stopped_reason = f"provider_refused:{err_msg}"
            break

        write_calls += 1
        write_attempts_by_step[target_step] += 1
        resp = chat_res.response
        c_tok = _extract_usage_tokens(resp)[1]
        content, stop_reason, truncated = _book_writer_chat(
            chat_res,
            stage="write",
            step=target_step,
            effort=current_write_effort,
            call_elapsed=time.monotonic() - call_started,
        )
        extracted_cards = _extract_json_cards(content)
        if recent_clusters:
            # Give fresh cards first claim on a market or subject even when
            # the response starts with a cross-market pair on cooldown.
            extracted_cards.sort(
                key=lambda c: not story_clusters(c, market_details).isdisjoint(recent_clusters)
            )
        cutoff_reason: Optional[str] = None
        if truncated:
            truncated_calls += 1
            truncated_steps.add(target_step)
            if extracted_cards:
                truncated_between_cards += 1
                truncated_between_cards_steps.add(target_step)
                cutoff_reason = "cut off between cards"
                logger.warning(
                    "guess_daily_writer_answer_cut_off day=%s step=%s effort=%s stop_reason=%s cutoff_kind=%r output_tokens=%d",
                    target_day.isoformat(),
                    target_step,
                    current_write_effort,
                    stop_reason or "max_tokens",
                    cutoff_reason,
                    c_tok,
                )
            else:
                truncated_before_any_card += 1
                cutoff_reason = "cut off before any card was written"
                rejection_counts[cutoff_reason] = rejection_counts.get(cutoff_reason, 0) + 1
                logger.warning(
                    "guess_daily_writer_answer_cut_off day=%s step=%s effort=%s stop_reason=%s cutoff_kind=%r output_tokens=%d",
                    target_day.isoformat(),
                    target_step,
                    current_write_effort,
                    stop_reason or "max_tokens",
                    cutoff_reason,
                    c_tok,
                )
                if effort_override is _UNSET and current_write_effort == WRITER_PRIMARY_EFFORT:
                    write_effort_stepped_down = True
                    write_high_cutoff_retry_step = target_step
                    continue
                stopped_reason = cutoff_reason
                break
        cutoff_reported_this_call = False
        if truncated and not extracted_cards and cutoff_reason is not None:
            rejection_counts[cutoff_reason] = rejection_counts.get(cutoff_reason, 0) + 1
            cutoff_reported_this_call = True
        batch_seen_fps = set(accepted_fps)
        batch_seen_market_ids = set(accepted_market_ids)
        batch_seen_subjects = set(accepted_subject_keys)
        batch_step_counts = {s: len(validated_by_step[s]) for s in step_cycle}
        pending_batch: list[tuple[str, dict[str, Any], str, str]] = []
        for raw_card in extracted_cards:
            card = _normalize_versus_options_market_id(copy.deepcopy(dict(raw_card)))
            # Validation reads the topic trimmed, and everything after it counts the topic as stored.
            card["topic"] = str(card.get("topic") or "").strip()
            kind = str(card.get("kind") or "")
            step_key = (
                "easy"
                if kind in ("side", "versus")
                else ("medium" if kind in ("four", "leader") else ("hard" if kind == "chance" else ""))
            )
            if not step_key:
                r_missing = cutoff_reason if (truncated and cutoff_reason) else "invalid_kind"
                rejection_counts[r_missing] = rejection_counts.get(r_missing, 0) + 1
                if truncated and r_missing == cutoff_reason:
                    cutoff_reported_this_call = True
                _log_writer_card(
                    target_day,
                    status="refused",
                    step="unknown",
                    card=card,
                    reason=r_missing,
                )
                continue
            claim_fp = card_claim_fingerprint(card)
            tmpl_fp = template_content_fingerprint(card)
            card["id"] = f"w_{step_key[0]}_{tmpl_fp}"
            reasons: list[str] = []
            # Call 321: while no day has been built, every card obeys `avoid_main_set`;
            # once a day is built, extra spares may draw from it.
            if (
                built_day_entry is None
                and avoid_main_set
                and any(mid in avoid_main_set for mid in _referenced_market_ids(card))
            ):
                passed = False
                reasons = ["avoid_main_market"]
            elif day_pair_taken and _cross_market_pair_ids(card) is not None:
                # Counting it as one of the five easy cards would end the step one card short.
                passed = False
                reasons = ["day_pair_taken"]
            else:
                passed = validate_written_card(
                    card,
                    expected_step=step_key,
                    market_details=market_details,
                    reference_time=reference_time,
                    day_seed=target_day.isoformat(),
                    played_fps=batch_seen_fps,
                    allowed_candidate_outcomes=allowed_candidate_outcomes,
                    used_market_ids=batch_seen_market_ids,
                    used_subject_keys=batch_seen_subjects,
                    recent_clusters=recent_clusters,
                    allow_recent=True,  # Validate reserves too. Assembly tries fresh mains first.
                    reasons_out=reasons,
                    reserved_stories=reserved_stories,
                    approved_pairs=validation_approved_pairs,
                    enforce_pairing_groups=effective_enforce_pairing_groups,
                )
            if not passed and reasons and set(reasons).issubset(
                {"context_ungrounded_fact", "roast_ungrounded_fact"}
            ):
                if "context_ungrounded_fact" in reasons:
                    bad_clauses = _ungrounded_context_clauses(
                        card, market_details=market_details
                    )
                    logger.info(
                        "guess_daily_writer_grounding_refused day=%s step=%s id=%s market_ids=%s reason=context_ungrounded_fact context=%r ungrounded=%r",
                        target_day.isoformat(),
                        step_key,
                        card.get("id"),
                        _referenced_market_ids(card),
                        str(card.get("context") or ""),
                        bad_clauses,
                    )
                else:
                    bad_clauses = []
                sanitized_card = ground_ancillary_copy(
                    card,
                    market_details=market_details,
                    allow_date_fallback=False,
                )
                if sanitized_card is not None:
                    for rf in ("roastHigh", "roastLow"):
                        if str(sanitized_card.get(rf) or "") != str(card.get(rf) or ""):
                            rejection_counts["roast_ungrounded_fallback"] = (
                                rejection_counts.get("roast_ungrounded_fallback", 0) + 1
                            )
                            break
                    claim_fp = card_claim_fingerprint(sanitized_card)
                    tmpl_fp = template_content_fingerprint(sanitized_card)
                    sanitized_card["id"] = f"w_{step_key[0]}_{tmpl_fp}"
                    reasons = []
                    passed = validate_written_card(
                        sanitized_card,
                        expected_step=step_key,
                        market_details=market_details,
                        reference_time=reference_time,
                        day_seed=target_day.isoformat(),
                        played_fps=batch_seen_fps,
                        allowed_candidate_outcomes=allowed_candidate_outcomes,
                        used_market_ids=batch_seen_market_ids,
                        used_subject_keys=batch_seen_subjects,
                        recent_clusters=recent_clusters,
                        allow_recent=True,
                        reasons_out=reasons,
                        reserved_stories=reserved_stories,
                        approved_pairs=validation_approved_pairs,
                        enforce_pairing_groups=effective_enforce_pairing_groups,
                    )
                    if passed:
                        card = sanitized_card
            if passed:
                batch_seen_fps.add(claim_fp)
                batch_seen_fps.add(tmpl_fp)
                batch_seen_market_ids.update(_referenced_market_ids(card))
                batch_seen_subjects.update(_card_subject_keys(card, market_details))
                batch_step_counts[step_key] += 1
                pending_batch.append((step_key, card, claim_fp, tmpl_fp))
            else:
                r = reasons[0] if reasons else "rejected"
                if truncated and cutoff_reason and r in ("invalid_kind", "missing_copy_field", "missing_roast_line"):
                    r = cutoff_reason
                    cutoff_reported_this_call = True
                rejection_counts[r] = rejection_counts.get(r, 0) + 1
                if r != "avoid_main_market":
                    fb_reason = r
                    if r == "context_ungrounded_fact":
                        bad_clauses = _ungrounded_context_clauses(
                            card, market_details=market_details
                        )
                        clause_note = (
                            f": {bad_clauses[0][:80]}" if bad_clauses else ""
                        )
                        gaps = (
                            _clause_grounding_gaps(
                                bad_clauses[0],
                                corpus=_card_supplied_fact_corpus(card, market_details),
                                is_roast=False,
                            )
                            if bad_clauses
                            else []
                        )
                        gap_note = f" (ungrounded={gaps[:6]})" if gaps else ""
                        fb_reason = (
                            f"context_ungrounded_fact{clause_note}{gap_note} — remove/replace ungrounded words using ONLY supplied q/desc/rules/facts/end, never bare date"
                        )
                    _record_refused_card(step_key, card, fb_reason)
                _log_writer_card(
                    target_day,
                    status="refused",
                    step=step_key,
                    card=card,
                    reason=r,
                )
        if truncated and not cutoff_reported_this_call and cutoff_reason is not None:
            rejection_counts[cutoff_reason] = rejection_counts.get(cutoff_reason, 0) + 1

        if pending_batch:
            if not second_look_enabled:
                for step_key, card, claim_fp, tmpl_fp in pending_batch:
                    accepted_fps.add(claim_fp)
                    accepted_fps.add(tmpl_fp)
                    accepted_market_ids.update(_referenced_market_ids(card))
                    accepted_subject_keys.update(_card_subject_keys(card, market_details))
                    validated_by_step[step_key].append(card)
                    _log_writer_card(
                        target_day,
                        status="accepted",
                        step=step_key,
                        card=card,
                    )
            elif second_look_client is None:
                # Fail closed whenever second look is expected but no client could be built.
                second_look_errors += 1
                logger.error(
                    "guess_daily_second_look_error second_look_unavailable day=%s step=%s",
                    target_day.isoformat(),
                    target_step,
                )
                for step_key, card, _claim_fp, _tmpl_fp in pending_batch:
                    second_look_refused += 1
                    rejection_counts["second_look_unverified"] = (
                        rejection_counts.get("second_look_unverified", 0) + 1
                    )
                    _log_writer_card(
                        target_day,
                        status="refused",
                        step=step_key,
                        card=card,
                        reason="second_look_unverified",
                    )
                stopped_reason = "second_look_unavailable"
                break
            else:
                # Second-look calls are counted in `second_look_calls` separately from
                # writer `max_calls` (at most 1 batch check per writer call, shared JobBudget).
                verdicts, (sl_p, sl_c, sl_cost), sl_err = _run_second_look_check(
                    [item[1] for item in pending_batch],
                    market_details=market_details,
                    second_look_client=second_look_client,
                    budget=budget,
                    call_day=call_day,
                    target_day=target_day,
                    step_label=target_step,
                )
                second_look_calls += 1
                second_look_checked += len(pending_batch)
                if sl_err:
                    second_look_errors += 1
                    last_second_look_error = sl_err
                second_look_prompt_tokens += sl_p
                second_look_completion_tokens += sl_c
                second_look_total_tokens += sl_p + sl_c
                prompt_tokens += sl_p
                completion_tokens += sl_c
                total_tokens += sl_p + sl_c
                if sl_cost is None:
                    unknown_cost = True
                else:
                    second_look_cost_usd += sl_cost
                    estimated_cost_usd += sl_cost

                for idx, (step_key, card, claim_fp, tmpl_fp) in enumerate(pending_batch):
                    verdict = verdicts.get(idx)
                    if verdict is None:
                        r = "second_look_unverified"
                        second_look_refused += 1
                        rejection_counts[r] = rejection_counts.get(r, 0) + 1
                        _record_refused_card(step_key, card, r)
                        _log_writer_card(
                            target_day,
                            status="refused",
                            step=step_key,
                            card=card,
                            reason=r,
                        )
                    elif verdict[0] is not None:
                        r = verdict[0]
                        second_look_refused += 1
                        rejection_counts[r] = rejection_counts.get(r, 0) + 1
                        _record_refused_card(step_key, card, r)
                        logger.info(
                            "guess_daily_second_look_mismatch day=%s step=%s id=%s reason=%s detail=%r",
                            target_day.isoformat(),
                            step_key,
                            card.get("id"),
                            r,
                            verdict[1],
                        )
                        _log_writer_card(
                            target_day,
                            status="refused",
                            step=step_key,
                            card=card,
                            reason=r,
                        )
                    else:
                        accepted_fps.add(claim_fp)
                        accepted_fps.add(tmpl_fp)
                        accepted_market_ids.update(_referenced_market_ids(card))
                        accepted_subject_keys.update(_card_subject_keys(card, market_details))
                        validated_by_step[step_key].append(card)
                        _log_writer_card(
                            target_day,
                            status="accepted",
                            step=step_key,
                            card=card,
                        )

        if all(len(validated_by_step[s]) >= 5 for s in step_cycle):
            failure_info: dict[str, str] = {}
            candidate_day = _assemble_day_entry(
                validated_by_step,
                day_pt=target_day,
                market_details=market_details,
                reference_time=reference_time,
                failure_out=failure_info,
                avoid_main_market_ids=avoid_main_set,
                max_daily_pairs=effective_max_daily_pairs,
                approved_pairs=ranking_approved_pairs,
                lead_card_id=lead_card_id,
                recent_clusters=recent_clusters,
            )
            if candidate_day is not None:
                candidate_day = _review_whole_day(candidate_day, failure_info)
            if candidate_day is not None:
                built_day_entry = candidate_day
                builder_retry_step = None
                if all(len(validated_by_step[s]) >= 7 for s in step_cycle) or spare_write_call_used:
                    break
            else:
                if stopped_reason == "second_look_unavailable":
                    break
                builder_retry_step = failure_info.get("step") or None
                reason_txt = failure_info.get("reason")
                if reason_txt:
                    rejection_counts[reason_txt] = rejection_counts.get(reason_txt, 0) + 1

        if total_tokens >= max_tokens:
            stopped_reason = "token_ceiling_reached"
            break

    final_failure: dict[str, str] = {}
    day_entry = _assemble_day_entry(
        validated_by_step,
        day_pt=target_day,
        market_details=market_details,
        reference_time=reference_time,
        failure_out=final_failure,
        avoid_main_market_ids=avoid_main_set,
        max_daily_pairs=max_daily_pairs,
        approved_pairs=ranking_approved_pairs,
        lead_card_id=lead_card_id,
        recent_clusters=recent_clusters,
    )
    if day_entry is not None and built_day_entry is None and not day_subject_overlap_checked:
        day_entry = _review_whole_day(day_entry, final_failure)
    if day_entry is None and built_day_entry is not None:
        day_entry = built_day_entry
    if day_entry is not None and stopped_reason == "token_ceiling_reached":
        stopped_reason = None
    if day_entry is None and stopped_reason is None and last_second_look_error is not None:
        stopped_reason = f"second_look_refused:{last_second_look_error}"
    if day_entry is None and stopped_reason is None and truncated_calls > 0:
        stopped_reason = (
            "cut off before any card was written"
            if (truncated_before_any_card > 0 and truncated_between_cards == 0)
            else "cut off between cards"
        )
    if day_entry is not None:
        restatement_share, our_count, total_primaries = compute_restatement_share(day_entry)
    else:
        restatement_share = "not measured"
        our_count = "not measured"
        total_primaries = 0
    spares_written = (
        sum(len(day_entry["spares"][k]) for k in ("easy", "medium", "hard"))
        if day_entry is not None
        else 0
    )
    cards_per_topic: dict[str, int] = {t: 0 for t in ALLOWED_TOPICS}
    if day_entry is not None:
        for sk in step_cycle:
            for c in day_entry["step_cards"][sk]:
                t = str(c.get("topic") or "")
                if t in cards_per_topic:
                    cards_per_topic[t] += 1
    else:
        for sk in step_cycle:
            for c in validated_by_step[sk]:
                _log_writer_card(
                    target_day,
                    status="passed_on_failed_night",
                    step=sk,
                    card=c,
                )
                t = str(c.get("topic") or "")
                if t in cards_per_topic:
                    cards_per_topic[t] += 1

    logger.info(
        "guess_daily_writer_tokens day=%s writer_prompt_tokens=%d writer_completion_tokens=%d writer_total_tokens=%d writer_cost_usd=%.6f second_look_prompt_tokens=%d second_look_completion_tokens=%d second_look_total_tokens=%d second_look_cost_usd=%.6f total_tokens=%d total_cost_usd=%.6f",
        target_day.isoformat(),
        writer_prompt_tokens,
        writer_completion_tokens,
        writer_total_tokens,
        writer_cost_usd,
        second_look_prompt_tokens,
        second_look_completion_tokens,
        second_look_total_tokens,
        second_look_cost_usd,
        total_tokens,
        estimated_cost_usd,
    )

    metrics = {
        "llm_calls": llm_calls,
        "choose_calls": choose_calls,
        "write_calls": write_calls,
        "kept_cards": kept_count,
        "plan_market_ids": sorted(
            {
                mid
                for sk in step_cycle
                for ent in plan_by_step[sk]
                for mid in _plan_entry_market_ids(ent)
            }
        ),
        "truncated_calls": truncated_calls,
        "second_look_calls": second_look_calls,
        "second_look_checked": second_look_checked,
        "second_look_refused": second_look_refused,
        "second_look_errors": second_look_errors,
        "max_calls": max_calls,
        "writer_prompt_tokens": writer_prompt_tokens,
        "writer_completion_tokens": writer_completion_tokens,
        "writer_total_tokens": writer_total_tokens,
        "advisor_input_tokens": advisor_input_tokens,
        "advisor_output_tokens": advisor_output_tokens,
        "advisor_notes": advisor_notes,
        "writer_cost_usd": None if unknown_cost else round(writer_cost_usd, 6),
        "second_look_prompt_tokens": second_look_prompt_tokens,
        "second_look_completion_tokens": second_look_completion_tokens,
        "second_look_total_tokens": second_look_total_tokens,
        "second_look_cost_usd": None if unknown_cost else round(second_look_cost_usd, 6),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "max_tokens": max_tokens,
        "estimated_cost_usd": None if unknown_cost else round(estimated_cost_usd, 6),
        "max_cost_usd": max_cost_usd,
        "cards_written": total_primaries if day_entry is not None else sum(len(v) for v in validated_by_step.values()),
        "spares_written": spares_written,
        "our_cards_count": our_count,
        "plain_restatement_share": restatement_share,
        "cards_per_topic": cards_per_topic,
        "candidate_pool_per_topic": candidate_pool_per_topic,
        "rejections": rejection_counts,
        "avoid_main_candidates_excluded": avoid_main_candidates_excluded,
        "stopped_reason": stopped_reason,
    }
    if day_entry is None and final_failure.get("step") in step_cycle:
        metrics["assembly_failed_step"] = final_failure["step"]
    return day_entry, metrics
