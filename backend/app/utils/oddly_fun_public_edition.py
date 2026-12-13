"""Read-only public reminder edition builder & landing verifier (#15245 Child D).

Walks a served public Discover edition (`items[]`) in exact rank order, filters
through Discover's parity/staleness/visibility/settlement guards and two-day
game exclusions, verifies destination route + card ID + revision + first
visible answer against a landing snapshot, and produces one immutable public
edition record keyed by Pacific calendar day (`day_pt`).

Design invariants:
- Pure & deterministic: zero DB, Redis, network, or LLM calls.
- Never reads ``hook_description``, ``discover_llm``, ``headline``, or ``reason``.
- Settled/completed cards and unconfirmed results are excluded from reminder
  mail (even when fresh and confirmed).
- Strict freshness bounds (Choice A):
  - 6 hours for ordinary markets (``price_observed_at`` / outcome timestamp)
  - 2 hours before scheduled games (``hero_probability_observed_at``)
  - 2 minutes for live scores (``score_observed_at``) and live game chances
  - Rejects missing or future-dated timestamps (never uses cache/feed time as
    an observation timestamp).
- Matches Child F's ``/api/guess/reminder-edition/{day}`` response contract.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timezone
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from app.utils.container_presentation import normalize_container_web_href
from app.utils.draw_priced_winner import rendered_three_way_percents
from app.utils.graded_card import duel_percents_by_side, rendered_card_percents, rendered_percent
from app.utils.guess_daily_writer import is_disallowed_daily_subject
from app.utils.market_staleness import is_title_implied_stale

PACIFIC_TZ = ZoneInfo("America/Los_Angeles")

PUBLIC_EDITION_SCHEMA_VERSION = "oddly-fun-public-edition/v1"
PUBLIC_EDITION_IDENTITY_PREFIX = "oddly_fun_reminder_edition:"
# Keep saved public answers readable long after funnel counting closes (~10y).
PUBLIC_EDITION_MAX_AGE_S = 3650 * 86400

FIXED_MARKET_TAILS = (
    "The top answer was…",
    "The top two answers were…",
    "The more likely answer was…",
    "The chance was…",
    "The chance beside No was…",
    "The top answers were…",
)

VALID_STORY_SLOTS = ("of1", "of2", "of3")
DEFAULT_TARGET_SLOTS = 2
MIN_TARGET_SLOTS = 2
MAX_TARGET_SLOTS = 3

# Call 255 Choice A freshness bounds (seconds, inclusive: 0 <= age <= limit).
MARKET_FRESHNESS_LIMIT_S = 6 * 3600
PREGAME_FRESHNESS_LIMIT_S = 2 * 3600
LIVE_GAME_FRESHNESS_LIMIT_S = 2 * 60

_ISO_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ADMITTED_COLLECTION_ROUTE_RE = re.compile(r"^/(?:containers|collections)/[a-z0-9][a-z0-9_-]*$")
_ADMITTED_FUTURES_ROUTE_RE = re.compile(r"^/futures/[^/?#]+$")
_ADMITTED_EVENT_ROUTE_RE = re.compile(r"^/events/[^/?#]+$")

_SETTLED_STATUSES = frozenset(
    {
        "closed",
        "settled",
        "resolved",
        "completed",
        "final",
        "cancelled",
        "canceled",
        "postponed",
    }
)
_PREGAME_STATUSES = frozenset({"upcoming", "scheduled", "pregame", "open"})
_LIVE_STATUSES = frozenset({"live", "in_progress", "halftime", "delayed"})
_RESULT_TEMPLATES = frozenset({"result", "settled", "final"})

_WEATHER_HIGH_RE = re.compile(r"\bhigh(?:s|est)?\b|\bmax(?:imum)?\s+temp", re.IGNORECASE)
_WEATHER_LOW_RE = re.compile(r"\blow(?:s|est)?\b|\bmin(?:imum)?\s+temp", re.IGNORECASE)

_BANNED_VENUE_RE = re.compile(
    r"\b(?:kalshi|polymarket|draftkings|fanduel|betmgm|caesars|espn|odds\s*api)\b",
    re.IGNORECASE,
)
_BANNED_LANGUAGE_RE = re.compile(
    r"\b(?:bet|bets|betting|wager|wagers|wagering|gamble|gambling|question|questions)\b",
    re.IGNORECASE,
)
_BANNED_BAIT_RE = re.compile(
    r"\b(?:open\s+now|before\s+everyone\s+else\s+finds\s+out|hurry|don['’]t\s+miss|"
    r"last\s+chance|going\s+viral|act\s+now)\b",
    re.IGNORECASE,
)
_BANNED_JUST_RE = re.compile(r"\bjust\s+(?:settled|won|finished|closed)\b", re.IGNORECASE)

_EXCLUDED_CATEGORY_TOKENS = frozenset(
    {
        "politic",
        "politics",
        "political",
        "geopolitic",
        "geopolitics",
        "geopolitical",
        "election",
        "elections",
        "war",
        "wars",
        "warfare",
        "conflict",
        "conflicts",
    }
)
_CAT_TOKEN_RE = re.compile(r"[a-z0-9]+")

# Call 261: Daily reminder emails leave out the same subjects the Daily's writer
# leaves out (wars/ceasefires/attacks, elections/officeholders, criminal
# charges/trials, deaths/illness/disasters).
_EXCLUDED_WAR_RE = re.compile(
    r"(?:"
    r"(?<!star\s)(?<!tug\s)(?<!tug\sof\s)\b(?:war|wars|warfare)\b|"
    r"\b(?:ceasefire|cease-fire|airstrikes?|air\s+strikes?|missile\s+strikes?|"
    r"military\s+(?:action|strikes?|operations?|offensive)|armed\s+conflict|"
    r"invasion|invad(?:e|es|ed|ing)|bombing|bombardment|deploy\s+troops|"
    r"ground\s+offensive|peace\s+(?:deal|treaty)|middle\s+east)\b|"
    r"\b(?:military|drone|missile|cyber|nuclear|armed|terror|terrorist)\s+attacks?\b|"
    r"\battacks?\s+(?:on|against)\b|"
    r"\bstrikes?\s+(?:on|against)\s+(?:iran|israel|ukraine|russia|gaza|taiwan|china|lebanon|syria|yemen)\b"
    r")",
    re.IGNORECASE,
)
_EXCLUDED_ELECTION_OFFICE_RE = re.compile(
    r"(?:"
    r"\b(?:elections?|primaries|caucus(?:es)?|referendum|ballot|runoff|midterms?|electoral\s+(?:college|votes?))\b|"
    r"\b(?:democratic|republican|gop|party|presidential|senate|gubernatorial|mayoral|parliamentary)\s+"
    r"(?:nominee|nomination|nominations|primary|candidate|race|ticket)\b|"
    r"\bwin(?:s|ning)?\s+(?:the\s+)?(?:20\d{2}\s+)?(?:democratic|republican|gop|presidential|party)\b|"
    r"\b(?:prime\s+minister|chancellor|governor|senate|(?<!ottawa\s)senators?|congress(?:man|woman|ional)|parliament|mayor)\b|"
    r"\b(?:next|u\.s\.|us|presidential)\s+president\b|"
    r"\bpresident\s+of\s+(?:the\s+united\s+states|france|brazil|mexico|south\s+korea|russia|ukraine|israel|taiwan|germany|canada)\b|"
    r"\belected\s+(?:president|mayor|governor|senator|prime\s+minister)\b|"
    r"\b(?:us|u\.s\.)?\s*presidency\b|"
    r"\b(?:white\s+house|house\s+of\s+representatives|cabinet|supreme\s+court)\b|"
    r"\bcontrol\s+(?:of\s+)?(?:the\s+)?(?:house|senate|congress|parliament)\b|"
    r"\b(?:impeach(?:ed|ment)?|leave\s+office|step\s+down\s+as|resign(?:s|ation)?\s+as|"
    r"out\s+(?:as|before)\s+(?:president|prime\s+minister|chancellor|leader))\b|"
    r"\b(?:trump|biden|jd\s+vance|kamala\s+harris|gavin\s+newsom|ron\s+desantis|"
    r"xi\s+jinping|vladimir\s+putin|volodymyr\s+zelenskyy?|benjamin\s+netanyahu|"
    r"emmanuel\s+macron|keir\s+starmer|narendra\s+modi|mark\s+carney|"
    r"claudia\s+sheinbaum|javier\s+milei|lula\s+da\s+silva|kim\s+jong\s+un|ali\s+khamenei)\b"
    r")",
    re.IGNORECASE,
)
_EXCLUDED_CRIMINAL_RE = re.compile(
    r"\b(?:indict(?:ed|ment|ments)?|convict(?:ed|ion|ions)?|sentenc(?:ed|ing)|"
    r"prison|jail|guilty\s+verdict|criminal\s+(?:charges?|trial|case)|charged\s+with|"
    r"arrest(?:ed)?\s+for|extradit(?:ed|ion)|felony|murder|homicide|manslaughter|"
    r"fraud\s+trial|on\s+trial|plead(?:s|ed)?\s+guilty|acquitt(?:ed|al)|pardon(?:ed|s)?)\b",
    re.IGNORECASE,
)
_EXCLUDED_DEATH_ILLNESS_DISASTER_RE = re.compile(
    r"(?:"
    r"\b(?:death|deaths|die|dies|died|pass(?:es|ed)?\s+away|assassinat(?:e|ed|es|ion)|"
    r"suicide|overdose|cancer|hospitaliz(?:ed|ation)|illness|disease\s+outbreak|"
    r"epidemic|bird\s+flu|mpox|ebola|fatal(?:ity|ities))\b|"
    r"\b(?:earthquake|earthquakes|wildfire|wildfires|pandemic|tsunami|famine|"
    r"volcan(?:o|ic)\s+eruption|plane\s+crash|(?:natural|nuclear)\s+disaster)\b|"
    r"\bhurricane\s+[a-z]+\b|"
    r"(?<!carolina\s)(?<!miami\s)\bhurricanes?\b"
    r")",
    re.IGNORECASE,
)

_MON_ABBR = (
    "",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


def parse_utc_timestamp(value: Any) -> datetime | None:
    """Parse an ISO timestamp string or datetime into UTC."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_pacific_day(dt: datetime) -> str:
    """Return YYYY-MM-DD in America/Los_Angeles."""
    return dt.astimezone(PACIFIC_TZ).date().isoformat()


def format_pacific_time_short(dt: datetime) -> str:
    """Format a Pacific clock time like '6:09 p.m.' or '7:00 a.m.'."""
    local = dt.astimezone(PACIFIC_TZ)
    hour_12 = local.hour % 12 or 12
    suffix = "a.m." if local.hour < 12 else "p.m."
    return f"{hour_12}:{local.minute:02d} {suffix}"


def format_pacific_observed_label(dt: datetime) -> str:
    """Format e.g. 'Jun 15 at 6:09 p.m. PT'."""
    local = dt.astimezone(PACIFIC_TZ)
    mon = _MON_ABBR[local.month]
    return f"{mon} {local.day} at {format_pacific_time_short(local)} PT"


def format_discover_dateline(as_of_utc: datetime) -> str:
    """Format the shared Discover edition dateline in Pacific time."""
    return f"From Discover on {format_pacific_observed_label(as_of_utc)}"


def normalize_story_route(route: Any) -> str:
    """Mirror Child F's `normalizeStoryRoute`: lowercase pathname, no query/hash/trailing slash."""
    if not isinstance(route, str):
        return ""
    trimmed = route.strip()
    if not trimmed:
        return ""
    if re.match(r"^https?://", trimmed, re.IGNORECASE):
        try:
            pathname = urlsplit(trimmed).path
        except ValueError:
            return ""
    else:
        pathname = trimmed.split("#", 1)[0].split("?", 1)[0]
    if not pathname:
        return ""
    if not pathname.startswith("/"):
        pathname = f"/{pathname}"
    collapsed = pathname.rstrip("/") or "/"
    return collapsed.lower()


def build_reminder_slot_url(
    route: str,
    *,
    day_pt: str,
    slot: str,
    base_url: str = "https://bainluck.com",
) -> str:
    """Append `c=<slot>&day=<day_pt>` cleanly via URL parser, preserving existing params."""
    if slot not in VALID_STORY_SLOTS:
        raise ValueError(f"Unsupported reminder story slot: {slot!r}")
    if not _ISO_DAY_RE.match(day_pt):
        raise ValueError(f"Invalid Pacific day: {day_pt!r}")
    raw = route.strip()
    if re.match(r"^https?://", raw, re.IGNORECASE):
        parts = urlsplit(raw)
    else:
        norm = raw if raw.startswith("/") else f"/{raw}"
        base_parts = urlsplit(base_url.rstrip("/"))
        norm_parts = urlsplit(norm)
        parts = norm_parts._replace(scheme=base_parts.scheme, netloc=base_parts.netloc)
    params = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in ("c", "day")]
    params.extend([("c", slot), ("day", day_pt)])
    return urlunsplit(parts._replace(query=urlencode(params), fragment=""))


def check_observation_freshness(
    observed_at: Any,
    *,
    now: datetime,
    max_age_s: float,
) -> tuple[datetime | None, str | None]:
    """Validate an observation timestamp against strict bounds (0 <= age <= max_age_s)."""
    dt = parse_utc_timestamp(observed_at)
    if dt is None:
        return None, "missing_observation_time"
    now_utc = parse_utc_timestamp(now)
    assert now_utc is not None
    age_s = (now_utc - dt).total_seconds()
    if age_s < 0:
        return None, "future_timestamp"
    if age_s > max_age_s:
        return None, "stale_observation"
    return dt, None


def validate_half_sentence(text: Any) -> str | None:
    """Validate standing voice, punctuation, and anti-bait rules on a half-sentence."""
    if not isinstance(text, str):
        return "missing_half_sentence"
    cleaned = text.strip()
    if not cleaned:
        return "empty_half_sentence"
    if not cleaned.endswith("…"):
        return "missing_trailing_ellipsis"
    if _BANNED_VENUE_RE.search(cleaned):
        return "banned_venue_name"
    if _BANNED_LANGUAGE_RE.search(cleaned):
        return "banned_language"
    if _BANNED_BAIT_RE.search(cleaned):
        return "banned_bait_language"
    if _BANNED_JUST_RE.search(cleaned):
        return "banned_just_language"
    return None


def _validate_dated_answer_voice(text: Any) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return "empty_dated_answer"
    if _BANNED_VENUE_RE.search(text):
        return "banned_venue_name"
    if _BANNED_BAIT_RE.search(text):
        return "banned_bait_language"
    if _BANNED_JUST_RE.search(text):
        return "banned_just_language"
    return None


def _unwrap_feed_entry(entry: Mapping[str, Any]) -> tuple[str | None, Mapping[str, Any]]:
    if "data" in entry and isinstance(entry["data"], Mapping):
        raw_type = entry.get("type")
        item_type = str(raw_type).lower() if raw_type is not None else None
        return item_type, entry["data"]
    raw_type = entry.get("type")
    item_type = str(raw_type).lower() if raw_type is not None else None
    return item_type, entry


def _has_settled_or_result_claim(d: Mapping[str, Any]) -> str | None:
    if str(d.get("template") or "").strip().lower() in _RESULT_TEMPLATES:
        return "settled_excluded"
    status = str(d.get("status") or "").strip().lower()
    if status in _SETTLED_STATUSES:
        return "settled_excluded"
    if d.get("resolved") or d.get("is_resolved") or d.get("settled"):
        return "settled_excluded"
    if d.get("settled_winner") is not None or d.get("completed_at") is not None:
        return "settled_excluded"
    if d.get("settled_at") is not None or d.get("resolved_at") is not None:
        return "settled_excluded"
    if d.get("is_finished") or d.get("claimed_result") or d.get("result_confirmed"):
        return "unfinished_result_excluded" if status in _LIVE_STATUSES or not status else "settled_excluded"
    for bucket_key in ("top_outcomes", "outcomes"):
        bucket = d.get(bucket_key)
        if isinstance(bucket, list):
            for o in bucket:
                if isinstance(o, Mapping) and o.get("is_winner"):
                    return "settled_excluded"
    return None


def _has_visibility_or_stale_flag(d: Mapping[str, Any], *, now: datetime) -> str | None:
    if d.get("hidden") or d.get("user_hidden") or d.get("suppressed"):
        return "hidden_card"
    if d.get("survived_current_discover") is False:
        return "not_in_current_discover"
    if d.get("partial_failure"):
        return "candidate_unverified"
    if d.get("quality") == "suppress":
        return "quality_suppressed"
    if d.get("is_stale") or d.get("price_stale"):
        return "stale"
    if d.get("withheld") or d.get("probability_withheld") or d.get("field_withheld"):
        return "withheld"
    if d.get("malformed_label"):
        return "malformed_label"

    res_dt = parse_utc_timestamp(d.get("resolution_date"))
    now_utc = parse_utc_timestamp(now)
    assert now_utc is not None
    if res_dt is not None and res_dt <= now_utc:
        return "stale"
    name = d.get("name") or d.get("title")
    if isinstance(name, str) and name.strip():
        category = d.get("llm_sport_category") or d.get("category") or d.get("sport_key")
        if is_title_implied_stale(name, category, now_utc, resolution_date=res_dt):
            return "stale"
    return None


def _evaluate_market_parity(d: Mapping[str, Any], outcomes: list[Mapping[str, Any]], *, now: datetime) -> str | None:
    settled_reason = _has_settled_or_result_claim(d)
    if settled_reason:
        return settled_reason
    status = str(d.get("status") or "").strip().lower()
    if status != "open":
        return "not_open"
    vis_reason = _has_visibility_or_stale_flag(d, now=now)
    if vis_reason:
        return vis_reason

    probs = [
        float(o["probability"])
        for o in outcomes
        if o.get("probability") is not None and not o.get("withheld") and not o.get("probability_withheld")
    ]
    if not probs or max(probs, default=0.0) < 0.005:
        return "no_real_price"

    leader = max(probs)
    movement = abs(float(d.get("max_abs_movement_24h") or 0.0))
    volume = float(d.get("volume_24h") or 0.0)
    if (leader >= 0.99 or leader <= 0.01) and movement < 0.10 and volume < 25000.0:
        return "locked_near_certain"
    return None


def _collect_family_keys(d: Mapping[str, Any]) -> set[str]:
    keys: set[str] = set()
    for field_name in ("canonical_market_key", "group_id", "story_key"):
        val = d.get(field_name)
        if isinstance(val, str) and val.strip():
            keys.add(f"{field_name}:{val.strip().lower()}")
    if d.get("event_id") is not None:
        keys.add(f"event:{d['event_id']}")
    if d.get("id") is not None:
        keys.add(f"id:{d['id']}")
    return keys


def _is_candidate_excluded(
    d: Mapping[str, Any],
    *,
    excluded_market_ids: set[int] | None = None,
    excluded_event_ids: set[int] | None = None,
    excluded_story_keys: set[str] | None = None,
    exclusion_check: Callable[[Mapping[str, Any]], Any] | None = None,
) -> str | None:
    cid = d.get("id")
    mid = d.get("market_id")
    ev_id = d.get("event_id")
    if excluded_market_ids:
        for raw_id in (mid, cid if "outcomes" in d or "top_outcomes" in d or "away_team" not in d else None):
            if isinstance(raw_id, int) and raw_id in excluded_market_ids:
                return "excluded_by_game_day"
    if excluded_event_ids:
        for raw_id in (ev_id, cid if "away_team" in d or "home_team" in d else None):
            if isinstance(raw_id, int) and raw_id in excluded_event_ids:
                return "excluded_by_game_day"
    if excluded_story_keys:
        norm_excl = {k.strip().lower() for k in excluded_story_keys if isinstance(k, str) and k.strip()}
        for k in _collect_family_keys(d):
            raw_val = k.split(":", 1)[1]
            if k in norm_excl or raw_val in norm_excl:
                return "excluded_by_game_day"
        for field_name in ("name", "title", "story_key", "canonical_market_key", "group_id"):
            val = d.get(field_name)
            if isinstance(val, str) and val.strip().lower() in norm_excl:
                return "excluded_by_game_day"

    for member in d.get("member_ids") or ():
        if isinstance(member, int) and (
            (excluded_market_ids and member in excluded_market_ids)
            or (excluded_event_ids and member in excluded_event_ids)
        ):
            return "excluded_by_game_day_member"

    for child in d.get("items") or ():
        if isinstance(child, Mapping):
            _, child_data = _unwrap_feed_entry(child)
            reason = _is_candidate_excluded(
                child_data,
                excluded_market_ids=excluded_market_ids,
                excluded_event_ids=excluded_event_ids,
                excluded_story_keys=excluded_story_keys,
                exclusion_check=exclusion_check,
            )
            if reason:
                return "excluded_by_game_day_member"

    for row in ((d.get("roundup") or {}).get("rows") or ()) if isinstance(d.get("roundup"), Mapping) else ():
        if isinstance(row, Mapping):
            r_mid = row.get("market_id")
            r_eid = row.get("event_id")
            if excluded_market_ids and isinstance(r_mid, int) and r_mid in excluded_market_ids:
                return "excluded_by_game_day_member"
            if excluded_event_ids and isinstance(r_eid, int) and r_eid in excluded_event_ids:
                return "excluded_by_game_day_member"

    if exclusion_check is not None:
        hit = exclusion_check(d)
        if hit:
            return str(hit) if isinstance(hit, str) else "excluded_by_game_day"
    return None


def _join_name_and_tail(raw_name: str, tail: str) -> str:
    """Keep a market or list name verbatim and append a fixed sentence tail."""
    cleaned = " ".join(str(raw_name or "").split()).strip()
    if not cleaned:
        return tail
    if cleaned[-1] in ".?!":
        return f"{cleaned} {tail}"
    return f"{cleaned}. {tail}"


def _tokenize_category(val: str) -> set[str]:
    return set(_CAT_TOKEN_RE.findall(val.lower()))


def check_disallowed_email_subject(d: Mapping[str, Any]) -> str | None:
    """Call 261: reject Discover cards on subjects the Daily's writer leaves out."""
    cat_tokens: list[str] = []
    for cat_key in ("llm_sport_category", "category", "sport_key", "topic", "section", "slug"):
        val = d.get(cat_key)
        if isinstance(val, str) and val.strip():
            cat_tokens.append(val.strip().lower())
    cat_blob = " ".join(cat_tokens)
    if _tokenize_category(cat_blob) & _EXCLUDED_CATEGORY_TOKENS:
        return "excluded_subject_politics_or_war"

    text_parts: list[str] = []
    for txt_key in ("name", "title", "away_team", "home_team"):
        val = d.get(txt_key)
        if isinstance(val, str) and val.strip():
            text_parts.append(val.strip())
    roundup = d.get("roundup")
    if isinstance(roundup, Mapping):
        for row in roundup.get("rows") or ():
            if isinstance(row, Mapping):
                lbl = row.get("label")
                if isinstance(lbl, str) and lbl.strip():
                    text_parts.append(lbl.strip())
    for child in d.get("items") or ():
        if isinstance(child, Mapping):
            _, cd = _unwrap_feed_entry(child)
            for txt_key in ("name", "title"):
                val = cd.get(txt_key)
                if isinstance(val, str) and val.strip():
                    text_parts.append(val.strip())
            c_cat = " ".join(
                str(cd.get(k) or "").strip().lower()
                for k in ("llm_sport_category", "category", "sport_key", "topic", "section", "slug")
                if cd.get(k)
            )
            if c_cat:
                cat_blob = f"{cat_blob} {c_cat}".strip()
                if _tokenize_category(c_cat) & _EXCLUDED_CATEGORY_TOKENS:
                    return "excluded_subject_politics_or_war"

    combined = " ".join(text_parts)
    if not combined:
        return None
    if _EXCLUDED_WAR_RE.search(combined):
        return "excluded_subject_war"
    if _EXCLUDED_ELECTION_OFFICE_RE.search(combined):
        if not (
            re.search(r"\bsenators\b", combined, re.IGNORECASE)
            and (_tokenize_category(cat_blob) & {"nhl", "hockey"})
            and not re.search(
                r"\b(?:senate|vote|votes|voting|bill|bills|congress|republican|democratic|gop)\b",
                combined,
                re.IGNORECASE,
            )
            and not _EXCLUDED_ELECTION_OFFICE_RE.search(
                re.sub(r"\bsenators\b", "team", combined, flags=re.IGNORECASE)
            )
        ):
            return "excluded_subject_election_or_office"
    if _EXCLUDED_CRIMINAL_RE.search(combined):
        return "excluded_subject_criminal"
    if _EXCLUDED_DEATH_ILLNESS_DISASTER_RE.search(combined):
        # Preserve Carolina Hurricanes / Miami Hurricanes sports cards.
        if re.search(r"\bhurricanes?\b", combined, re.IGNORECASE) and not re.search(
            r"\b(?:death|deaths|die|dies|died|pass(?:es|ed)?\s+away|assassinat|suicide|overdose|cancer|"
            r"hospitaliz|illness|epidemic|earthquake|wildfire|pandemic|tsunami|famine|disaster)\b",
            combined,
            re.IGNORECASE,
        ):
            if _tokenize_category(cat_blob) & {"nhl", "hockey", "ncaa", "college", "football", "basketball", "sports"}:
                return None
        return "excluded_subject_death_illness_disaster"
    if is_disallowed_daily_subject(*text_parts, category=cat_blob):
        return "excluded_subject_daily_writer_disallowed"
    return None


def _outcome_display_percent(outcome: Mapping[str, Any], *, pair_percents: list[int | None] | None = None, idx: int = 0) -> int | None:
    if pair_percents is not None and idx < len(pair_percents) and pair_percents[idx] is not None:
        return int(pair_percents[idx])
    explicit = outcome.get("rendered_percent")
    if isinstance(explicit, int) and not isinstance(explicit, bool):
        return explicit
    return rendered_percent(outcome.get("probability"))


def _resolve_binary_yes_no(outcomes: list[Mapping[str, Any]]) -> tuple[Mapping[str, Any], Mapping[str, Any], int, int] | None:
    by_name: dict[str, Mapping[str, Any]] = {}
    for o in outcomes:
        nm = str(o.get("name") or "").strip().lower()
        if nm in ("yes", "no") and nm not in by_name:
            by_name[nm] = o
    if "yes" not in by_name or "no" not in by_name:
        return None
    yes_o, no_o = by_name["yes"], by_name["no"]
    if yes_o.get("probability") is None or no_o.get("probability") is None:
        return None
    if yes_o.get("withheld") or no_o.get("withheld"):
        return None
    ordered = [yes_o, no_o] if float(yes_o["probability"]) >= float(no_o["probability"]) else [no_o, yes_o]
    pair = rendered_card_percents([ordered[0]["probability"], ordered[1]["probability"]])
    if pair[0] is None or pair[1] is None:
        return None
    if ordered[0] is yes_o:
        yes_pct, no_pct = int(pair[0]), int(pair[1])
    else:
        no_pct, yes_pct = int(pair[0]), int(pair[1])
    return yes_o, no_o, yes_pct, no_pct


def _market_outcome_list(d: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw = d.get("top_outcomes")
    if isinstance(raw, list) and raw:
        return [o for o in raw if isinstance(o, Mapping)]
    raw_alt = d.get("outcomes")
    if isinstance(raw_alt, list):
        return [o for o in raw_alt if isinstance(o, Mapping)]
    return []


def _check_market_timestamps(
    d: Mapping[str, Any],
    target_outcomes: Iterable[Mapping[str, Any]],
    *,
    now: datetime,
) -> tuple[datetime | None, str | None]:
    obs_dt, err = check_observation_freshness(
        d.get("price_observed_at"),
        now=now,
        max_age_s=MARKET_FRESHNESS_LIMIT_S,
    )
    if err:
        return None, err
    assert obs_dt is not None
    oldest_or_target = obs_dt
    for o in target_outcomes:
        o_ts = o.get("observed_at") or o.get("last_updated")
        if o_ts is not None:
            o_dt, o_err = check_observation_freshness(
                o_ts,
                now=now,
                max_age_s=MARKET_FRESHNESS_LIMIT_S,
            )
            if o_err:
                return None, o_err
            assert o_dt is not None
            if o_dt < oldest_or_target:
                oldest_or_target = o_dt
    return oldest_or_target, None


def _build_market_candidate(
    d: Mapping[str, Any],
    *,
    now: datetime,
    feed_rank: int,
    parent_card_id: Any,
    member_position: int | None,
) -> tuple[dict[str, Any] | None, str | None]:
    card_id = d.get("id")
    if card_id is None:
        return None, "missing_card_id"

    outcomes = _market_outcome_list(d)
    parity_err = _evaluate_market_parity(d, outcomes, now=now)
    if parity_err:
        return None, parity_err

    email_slots = d.get("email_slots") if isinstance(d.get("email_slots"), Mapping) else {}
    requested_template = str(
        email_slots.get("template") or d.get("email_template") or ""
    ).strip().lower()
    if requested_template in _RESULT_TEMPLATES:
        return None, "settled_excluded"

    comparable = [
        o for o in outcomes
        if o.get("probability") is not None and not o.get("withheld") and not o.get("probability_withheld")
    ]
    if not comparable:
        return None, "no_real_price"

    route = normalize_story_route(d.get("route") or f"/futures/{card_id}")
    if not _ADMITTED_FUTURES_ROUTE_RE.match(route):
        return None, "invalid_market_route"

    has_any_withheld = any(
        o.get("withheld") or o.get("probability_withheld") or o.get("probability") is None
        for o in outcomes
    )
    binary = _resolve_binary_yes_no(outcomes)

    # Decide between `leader` (rank/first/tie) vs `level` (level/side/shown_no).
    wants_leader = requested_template in ("rank", "first", "tie") or (
        not requested_template
        and binary is None
        and len(comparable) >= 2
        and d.get("field_is_a_race") is not False
        and d.get("distribution_order") != "date_ladder"
    )

    if wants_leader:
        if d.get("field_price_coverage_incomplete"):
            return None, "incomplete_field"
        if has_any_withheld:
            return None, "partial_or_withheld_field"
        if len(comparable) < 2:
            return None, "insufficient_comparable_outcomes"
        if d.get("field_is_a_race") is False or d.get("distribution_order") == "date_ladder":
            return None, "not_a_comparable_race"

        ranked = sorted(
            comparable,
            key=lambda o: (-float(o["probability"]), int(o.get("rank") or 999999)),
        )
        first_o, second_o = ranked[0], ranked[1]
        pct1 = _outcome_display_percent(first_o)
        pct2 = _outcome_display_percent(second_o)
        if pct1 is None or pct2 is None:
            return None, "no_real_price"

        obs_dt, obs_err = _check_market_timestamps(d, [first_o, second_o], now=now)
        if obs_err:
            return None, obs_err
        assert obs_dt is not None

        raw1 = float(first_o["probability"])
        raw2 = float(second_o["probability"])
        name1 = str(first_o.get("name") or "").strip()
        name2 = str(second_o.get("name") or "").strip()
        if not name1 or not name2:
            return None, "malformed_label"

        raw_name = str(d.get("name") or "").strip()
        if pct1 == pct2:
            if not math.isclose(raw1, raw2, rel_tol=0.0, abs_tol=1e-9):
                return None, "rounded_tie_not_sole_leader"
            landing_raw = d.get("landing_check") if isinstance(d.get("landing_check"), Mapping) else {}
            if landing_raw and landing_raw.get("both_tie_names_visible") is False:
                return None, "tie_not_visible_first_glance"
            if email_slots.get("actors") and email_slots.get("scope"):
                actors = str(email_slots["actors"]).strip()
                scope = str(email_slots["scope"]).strip()
                half_sentence = f"The two {actors} tied at the top {scope} were…"
            else:
                if not raw_name:
                    return None, "malformed_label"
                half_sentence = _join_name_and_tail(raw_name, "The top two answers were…")
            template = "tie"
            dated_answer = f"{name1} and {name2} ({pct1}% each)."
            first_on_landing = f"{name1}, {pct1}% / {name2}, {pct2}%."
            visible_label = f"{name1} / {name2}"
            feed_reading = [
                {"id": first_o.get("id"), "label": name1, "percent": pct1},
                {"id": second_o.get("id"), "label": name2, "percent": pct2},
            ]
        else:
            if requested_template == "first" and email_slots.get("scope"):
                scope = str(email_slots["scope"]).strip()
                half_sentence = f"First on the list {scope} was…"
                template = "first"
            elif email_slots.get("actor") and email_slots.get("goal"):
                actor = str(email_slots["actor"]).strip()
                goal = str(email_slots["goal"]).strip()
                half_sentence = f"The {actor} with the best chance {goal} was…"
                template = "rank"
            else:
                if not raw_name:
                    return None, "malformed_label"
                half_sentence = _join_name_and_tail(raw_name, "The top answer was…")
                template = "first" if requested_template == "first" else "rank"
            dated_answer = f"{name1}."
            first_on_landing = f"{name1}, {pct1}%."
            visible_label = name1
            feed_reading = {"label": name1, "percent": pct1}

        voice_err = validate_half_sentence(half_sentence)
        if voice_err:
            return None, voice_err

        return {
            "kind": "leader",
            "template": template,
            "feed_rank": feed_rank,
            "member_position": member_position,
            "card_id": card_id,
            "parent_card_id": parent_card_id,
            "route": route,
            "half_sentence": half_sentence,
            "dated_answer": dated_answer,
            "first_on_landing": first_on_landing,
            "visible_label": visible_label,
            "observed_at": obs_dt.isoformat(),
            "observed_label": format_pacific_observed_label(obs_dt),
            "outcome_id": first_o.get("id"),
            "feed_reading": feed_reading,
            "collection_revision": None,
            "rows": None,
            "away": None,
            "home": None,
            "draw_percent": None,
            "family_keys": _collect_family_keys(d),
            "landing_check": d.get("landing_check"),
            "verification_inputs": {
                "kind": "leader",
                "template": template,
                "route": route,
                "card_id": card_id,
                "outcome_id": first_o.get("id"),
                "top_two_raw": [raw1, raw2],
                "top_two_percents": [pct1, pct2],
                "field_is_a_race": d.get("field_is_a_race"),
                "field_price_coverage_incomplete": bool(d.get("field_price_coverage_incomplete")),
            },
        }, None

    # Kind "level" (templates: side, shown_no, level)
    raw_name = str(d.get("name") or "").strip()
    if not raw_name and not email_slots.get("claim"):
        return None, "malformed_label"

    if binary is not None and requested_template in ("side", "shown_no", ""):
        yes_o, no_o, yes_pct, no_pct = binary
        target_o = no_o if (requested_template == "shown_no" or (requested_template != "level" and no_pct > yes_pct)) else yes_o
        obs_dt, obs_err = _check_market_timestamps(d, [yes_o, no_o], now=now)
        if obs_err:
            return None, obs_err
        assert obs_dt is not None

        authored_claim = str(email_slots.get("claim") or "").strip()
        if requested_template == "shown_no":
            half_sentence = (
                f"For {authored_claim}, the chance beside No was…"
                if authored_claim
                else _join_name_and_tail(raw_name, "The chance beside No was…")
            )
            dated_answer = f"No, {no_pct}%."
            first_on_landing = f"No, {no_pct}%."
            visible_label = "No"
            template = "shown_no"
            target_o = no_o
            target_pct = no_pct
        elif requested_template == "side" or (requested_template == "" and yes_pct != no_pct):
            if yes_pct == no_pct:
                return None, "tied_side_ambiguous"
            winning_o = yes_o if yes_pct > no_pct else no_o
            winning_label = "Yes" if yes_pct > no_pct else "No"
            winning_pct = max(yes_pct, no_pct)
            half_sentence = (
                f"For {authored_claim}, the more likely answer was…"
                if authored_claim
                else _join_name_and_tail(raw_name, "The more likely answer was…")
            )
            dated_answer = f"{winning_label}."
            first_on_landing = f"{winning_label}, {winning_pct}%."
            visible_label = winning_label
            template = "side"
            target_o = winning_o
            target_pct = winning_pct
        else:
            if authored_claim:
                c_phrase = authored_claim if authored_claim.lower().startswith(("of ", "that ")) else f"of {authored_claim}"
                half_sentence = f"The chance {c_phrase} was…"
            else:
                half_sentence = _join_name_and_tail(raw_name, "The chance was…")
            dated_answer = f"Yes, {yes_pct}%."
            first_on_landing = f"Yes, {yes_pct}%."
            visible_label = "Yes"
            template = "level"
            target_o = yes_o
            target_pct = yes_pct
    else:
        # Plain "level" on a target outcome (first/specified outcome).
        target_id = email_slots.get("outcome_id")
        target_o = comparable[0]
        if target_id is not None:
            matched = [o for o in comparable if o.get("id") == target_id]
            if not matched:
                return None, "target_outcome_missing"
            target_o = matched[0]
        target_pct = _outcome_display_percent(target_o)
        if target_pct is None:
            return None, "no_real_price"
        obs_dt, obs_err = _check_market_timestamps(d, [target_o], now=now)
        if obs_err:
            return None, obs_err
        assert obs_dt is not None

        label = str(target_o.get("name") or "").strip()
        if not label:
            return None, "malformed_label"
        authored_claim = str(email_slots.get("claim") or "").strip()
        if authored_claim:
            c_phrase = authored_claim if authored_claim.lower().startswith(("of ", "that ")) else f"of {authored_claim}"
            half_sentence = f"The chance {c_phrase} was…"
        else:
            half_sentence = _join_name_and_tail(raw_name, "The chance was…")
        dated_answer = f"{label}, {target_pct}%."
        first_on_landing = dated_answer
        visible_label = label
        template = "level"

    voice_err = validate_half_sentence(half_sentence)
    if voice_err:
        return None, voice_err

    return {
        "kind": "level",
        "template": template,
        "feed_rank": feed_rank,
        "member_position": member_position,
        "card_id": card_id,
        "parent_card_id": parent_card_id,
        "route": route,
        "half_sentence": half_sentence,
        "dated_answer": dated_answer,
        "first_on_landing": first_on_landing,
        "visible_label": visible_label,
        "observed_at": obs_dt.isoformat(),
        "observed_label": format_pacific_observed_label(obs_dt),
        "outcome_id": target_o.get("id"),
        "feed_reading": {"label": visible_label, "percent": target_pct},
        "collection_revision": None,
        "rows": None,
        "away": None,
        "home": None,
        "draw_percent": None,
        "family_keys": _collect_family_keys(d),
        "landing_check": d.get("landing_check"),
        "verification_inputs": {
            "kind": "level",
            "template": template,
            "route": route,
            "card_id": card_id,
            "outcome_id": target_o.get("id"),
            "percent": target_pct,
        },
    }, None


def _group_measure_mismatch(d: Mapping[str, Any], members: list[Mapping[str, Any]], rows: list[Mapping[str, Any]]) -> str | None:
    group_title = str(d.get("title") or d.get("name") or "")
    group_measure = str(d.get("measure") or "").strip().lower()
    expects_high = bool(_WEATHER_HIGH_RE.search(group_title) or group_measure == "high")
    expects_low = bool(_WEATHER_LOW_RE.search(group_title) or group_measure == "low")
    if expects_high and expects_low:
        return "incoherent_group_measure"

    seen_measures: set[str] = set()
    for entry in [*members, *rows]:
        title = str(entry.get("title") or entry.get("name") or entry.get("label") or "")
        m_val = str(entry.get("measure") or entry.get("unit") or "").strip().lower()
        if m_val:
            seen_measures.add(m_val)
        if expects_high and (m_val == "low" or _WEATHER_LOW_RE.search(title)):
            return "incoherent_group_measure"
        if expects_low and (m_val == "high" or _WEATHER_HIGH_RE.search(title)):
            return "incoherent_group_measure"
    if len(seen_measures) > 1:
        return "incoherent_group_measure"
    return None


def _build_group_candidate(
    d: Mapping[str, Any],
    *,
    now: datetime,
    feed_rank: int,
) -> tuple[dict[str, Any] | None, str | None]:
    settled_reason = _has_settled_or_result_claim(d)
    if settled_reason:
        return None, settled_reason
    vis_reason = _has_visibility_or_stale_flag(d, now=now)
    if vis_reason:
        return None, vis_reason

    cref = d.get("collection_ref")
    raw_href = cref.get("href") if isinstance(cref, Mapping) else None
    revision = cref.get("revision") if isinstance(cref, Mapping) else d.get("revision")
    route = normalize_story_route(raw_href)
    if not _ADMITTED_COLLECTION_ROUTE_RE.match(route):
        return None, "missing_admitted_collection_route"
    route = normalize_container_web_href(route, route.rsplit("/", 1)[-1])
    if not isinstance(revision, int) or isinstance(revision, bool) or revision <= 0:
        return None, "missing_collection_revision"

    raw_members = [
        _unwrap_feed_entry(m)[1]
        for m in (d.get("items") or [])
        if isinstance(m, Mapping)
    ]
    roundup = d.get("roundup") if isinstance(d.get("roundup"), Mapping) else {}
    raw_rows = [r for r in (roundup.get("rows") or []) if isinstance(r, Mapping)]

    # Check every member (including collapsed ones) for hidden/settled/withheld flags.
    for member in raw_members:
        m_settled = _has_settled_or_result_claim(member)
        if m_settled:
            return None, m_settled
        m_vis = _has_visibility_or_stale_flag(member, now=now)
        if m_vis:
            return None, m_vis

    for row in raw_rows:
        row_settled = _has_settled_or_result_claim(row)
        if row_settled:
            return None, row_settled

    measure_err = _group_measure_mismatch(d, raw_members, raw_rows)
    if measure_err:
        return None, measure_err

    if not raw_rows:
        return None, "missing_group_rows"

    email_slots = d.get("email_slots") if isinstance(d.get("email_slots"), Mapping) else {}
    template = str(email_slots.get("template") or d.get("email_template") or "pair").strip().lower()
    if template not in ("pair", "group_lead", "group_top", "group_number"):
        template = "pair"

    if template == "group_top":
        if not d.get("all_candidates_covered", True) or d.get("field_price_coverage_incomplete"):
            return None, "group_not_complete_sorted"
        units = {str(r.get("unit") or r.get("measure") or "chance").strip().lower() for r in raw_rows}
        seasons = {str(r.get("season") or "").strip().lower() for r in raw_rows}
        conditions = {str(r.get("condition") or "").strip().lower() for r in raw_rows}
        if len(units) > 1 or len(seasons) > 1 or len(conditions) > 1:
            return None, "incoherent_group_measure"

    needed_rows = 1 if template in ("group_lead", "group_number") else 2
    if len(raw_rows) < needed_rows:
        return None, "insufficient_group_rows"

    normalized_rows: list[dict[str, Any]] = []
    earliest_obs: datetime | None = None
    for idx, r in enumerate(raw_rows[:2] if len(raw_rows) >= 2 and needed_rows == 2 else raw_rows[:needed_rows]):
        row_label = str(r.get("label") or "").strip()
        row_pct = r.get("percent")
        if not row_label or not isinstance(row_pct, int) or isinstance(row_pct, bool):
            return None, "malformed_group_row"
        row_kind = str(r.get("kind") or ("game" if r.get("event_id") is not None else "market")).lower()
        limit_s = LIVE_GAME_FRESHNESS_LIMIT_S if row_kind == "live_game" else (
            PREGAME_FRESHNESS_LIMIT_S if row_kind == "pregame" else MARKET_FRESHNESS_LIMIT_S
        )
        obs_dt, obs_err = check_observation_freshness(r.get("observed_at") or r.get("at"), now=now, max_age_s=limit_s)
        if obs_err:
            return None, obs_err
        assert obs_dt is not None
        if earliest_obs is None or obs_dt < earliest_obs:
            earliest_obs = obs_dt
        normalized_rows.append(
            {
                "label": row_label,
                "percent": row_pct,
                "market_id": r.get("market_id"),
                "event_id": r.get("event_id"),
                "outcome_id": r.get("outcome_id"),
                "observed_at": obs_dt.isoformat(),
            }
        )

    if template == "group_top" and normalized_rows[0]["percent"] < normalized_rows[1]["percent"]:
        return None, "group_not_complete_sorted"

    assert earliest_obs is not None
    raw_list_name = str(d.get("title") or d.get("name") or "").strip()
    authored_list = str(email_slots.get("list") or "").strip()
    if template == "group_lead":
        half_sentence = (
            f"At the top of {authored_list} was…"
            if authored_list
            else _join_name_and_tail(raw_list_name or "This list", "The top answer was…")
        )
        dated_answer = f"{normalized_rows[0]['label']} ({normalized_rows[0]['percent']}%)."
    elif template == "group_top":
        if email_slots.get("goal"):
            goal = str(email_slots["goal"]).strip()
            half_sentence = f"The teams with the best chance {goal} were…"
        else:
            half_sentence = _join_name_and_tail(raw_list_name or "This list", "The top answers were…")
        dated_answer = " / ".join(f"{r['label']} ({r['percent']}%)" for r in normalized_rows) + "."
    elif template == "group_number":
        if email_slots.get("team") and email_slots.get("goal"):
            team = str(email_slots["team"]).strip()
            goal = str(email_slots["goal"]).strip()
            half_sentence = f"The chance for {team} to reach {goal} was…"
        else:
            half_sentence = _join_name_and_tail(raw_list_name or "This list", "The chance was…")
        dated_answer = f"{normalized_rows[0]['label']} ({normalized_rows[0]['percent']}%)."
    else:
        if email_slots.get("things") and authored_list:
            things = str(email_slots["things"]).strip()
            half_sentence = f"The first two {things} on {authored_list} were…"
        else:
            half_sentence = _join_name_and_tail(raw_list_name or "This list", "The top two answers were…")
        dated_answer = " / ".join(f"{r['label']} ({r['percent']}%)" for r in normalized_rows) + "."

    voice_err = validate_half_sentence(half_sentence)
    if voice_err:
        return None, voice_err

    card_id = d.get("id") or route.rsplit("/", 1)[-1]
    return {
        "kind": "group",
        "template": template,
        "feed_rank": feed_rank,
        "member_position": None,
        "card_id": card_id,
        "parent_card_id": None,
        "route": route,
        "half_sentence": half_sentence,
        "dated_answer": dated_answer,
        "first_on_landing": dated_answer,
        "visible_label": " / ".join(r["label"] for r in normalized_rows),
        "observed_at": earliest_obs.isoformat(),
        "observed_label": format_pacific_observed_label(earliest_obs),
        "outcome_id": normalized_rows[0].get("outcome_id"),
        "feed_reading": normalized_rows,
        "collection_revision": revision,
        "rows": normalized_rows,
        "away": None,
        "home": None,
        "draw_percent": None,
        "family_keys": _collect_family_keys(d) | {f"collection:{route}"},
        "landing_check": d.get("landing_check"),
        "verification_inputs": {
            "kind": "group",
            "template": template,
            "route": route,
            "card_id": card_id,
            "collection_revision": revision,
            "row_ids": [r.get("market_id") or r.get("event_id") for r in normalized_rows],
            "row_labels": [r["label"] for r in normalized_rows],
        },
    }, None


def _build_game_candidate(
    d: Mapping[str, Any],
    *,
    now: datetime,
    feed_rank: int,
    parent_card_id: Any,
    member_position: int | None,
) -> tuple[dict[str, Any] | None, str | None]:
    settled_reason = _has_settled_or_result_claim(d)
    if settled_reason:
        return None, settled_reason
    vis_reason = _has_visibility_or_stale_flag(d, now=now)
    if vis_reason:
        return None, vis_reason
    if d.get("known_score_failure") or d.get("score_unavailable"):
        return None, "known_score_failure"

    subj_reason = check_disallowed_email_subject(d)
    if subj_reason:
        return None, subj_reason

    card_id = d.get("id")
    if card_id is None:
        return None, "missing_card_id"
    route = normalize_story_route(d.get("route") or f"/events/{card_id}")
    if not _ADMITTED_EVENT_ROUTE_RE.match(route):
        return None, "invalid_event_route"

    away_team = str(d.get("away_team") or "").strip()
    home_team = str(d.get("home_team") or "").strip()
    if not away_team or not home_team:
        return None, "missing_teams"

    status = str(d.get("status") or "").strip().lower()
    if status not in _PREGAME_STATUSES and status not in _LIVE_STATUSES:
        return None, "unsupported_game_status"

    email_slots = d.get("email_slots") if isinstance(d.get("email_slots"), Mapping) else {}
    away_short = str(email_slots.get("away") or d.get("away_short_name") or away_team).strip()
    home_short = str(email_slots.get("home") or d.get("home_short_name") or home_team).strip()
    match_phrase = str(email_slots.get("match") or f"the {away_short} and {home_short} game").strip()

    sport_key = str(d.get("sport_key") or "").strip().lower()
    allows_draw = bool(d.get("allows_draw") or d.get("draw_probability") is not None or sport_key.startswith("soccer"))

    def _compute_side_percents() -> tuple[int, int, int | None] | None:
        home_p = d.get("hero_probability")
        away_p = d.get("hero_probability_away")
        draw_p = d.get("draw_probability")
        if home_p is None or away_p is None:
            return None
        if allows_draw:
            if draw_p is None:
                return None
            h_pct, d_pct, a_pct = rendered_three_way_percents(float(home_p), float(draw_p), float(away_p))
            return a_pct, h_pct, d_pct
        by_side = duel_percents_by_side(away_probability=away_p, home_probability=home_p)
        if by_side["away"] is None or by_side["home"] is None:
            return None
        return int(by_side["away"]), int(by_side["home"]), None

    if status in _PREGAME_STATUSES:
        if d.get("start_is_tbd"):
            return None, "start_is_tbd"
        commence_dt = parse_utc_timestamp(d.get("commence_time"))
        if commence_dt is None:
            return None, "missing_commence_time"
        now_utc = parse_utc_timestamp(now)
        assert now_utc is not None
        if commence_dt <= now_utc:
            return None, "pregame_already_started"

        obs_dt, obs_err = check_observation_freshness(
            d.get("hero_probability_observed_at"),
            now=now,
            max_age_s=PREGAME_FRESHNESS_LIMIT_S,
        )
        if obs_err:
            return None, obs_err
        assert obs_dt is not None

        pcts = _compute_side_percents()
        if pcts is None:
            return None, "missing_game_probabilities"
        away_pct, home_pct, draw_pct = pcts
        if away_pct == home_pct:
            return None, "tied_game_chance"
        if draw_pct is not None and max(away_pct, home_pct) <= draw_pct:
            return None, "draw_or_tie_unclear"

        fav_name, fav_pct = (away_team, away_pct) if away_pct > home_pct else (home_team, home_pct)
        day_label = format_pacific_day(commence_dt)
        day_phrase = email_slots.get("day") or f"{_MON_ABBR[commence_dt.astimezone(PACIFIC_TZ).month]} {commence_dt.astimezone(PACIFIC_TZ).day}"
        half_sentence = f"In the {day_phrase} game between {away_short} and {home_short}, the team with the higher chance was…"
        dated_answer = f"{fav_name}, {fav_pct}%."
        template = "pregame"
        away_obj = {"name": away_team, "percent": away_pct, "score": None}
        home_obj = {"name": home_team, "percent": home_pct, "score": None}
        visible_label = fav_name
        feed_reading: Any = {"team": fav_name, "percent": fav_pct, "day": day_label}
    else:
        # Live game
        requested_template = str(email_slots.get("template") or d.get("email_template") or "").strip().lower()
        away_score = d.get("away_score")
        home_score = d.get("home_score")
        has_scores = (
            isinstance(away_score, int)
            and not isinstance(away_score, bool)
            and isinstance(home_score, int)
            and not isinstance(home_score, bool)
        )
        if requested_template in ("game_chance", "team_chance") or (not has_scores and d.get("score_observed_at") is None):
            obs_dt, obs_err = check_observation_freshness(
                d.get("hero_probability_observed_at"),
                now=now,
                max_age_s=LIVE_GAME_FRESHNESS_LIMIT_S,
            )
            if obs_err:
                return None, obs_err
            assert obs_dt is not None
            pcts = _compute_side_percents()
            if pcts is None:
                return None, "missing_game_probabilities"
            away_pct, home_pct, draw_pct = pcts
            if away_pct == home_pct or (draw_pct is not None and max(away_pct, home_pct) <= draw_pct):
                return None, "tied_game_chance"
            fav_name, fav_pct = (away_team, away_pct) if away_pct > home_pct else (home_team, home_pct)
            t_str = format_pacific_time_short(obs_dt)
            half_sentence = f"In {match_phrase}, the team with the better chance at {t_str} PT was…"
            dated_answer = f"{fav_name}, {fav_pct}%."
            template = "game_chance"
            away_obj = {"name": away_team, "percent": away_pct, "score": None}
            home_obj = {"name": home_team, "percent": home_pct, "score": None}
            visible_label = fav_name
            feed_reading = {"team": fav_name, "percent": fav_pct}
        else:
            if not has_scores:
                return None, "missing_live_score"
            obs_dt, obs_err = check_observation_freshness(
                d.get("score_observed_at"),
                now=now,
                max_age_s=LIVE_GAME_FRESHNESS_LIMIT_S,
            )
            if obs_err:
                return None, obs_err
            assert obs_dt is not None

            # Optional live win prob attached only if itself strictly within 2m.
            away_pct_opt: int | None = None
            home_pct_opt: int | None = None
            draw_pct = None
            if d.get("hero_probability_observed_at") is not None:
                prob_dt, prob_err = check_observation_freshness(
                    d.get("hero_probability_observed_at"),
                    now=now,
                    max_age_s=LIVE_GAME_FRESHNESS_LIMIT_S,
                )
                if prob_err is None and prob_dt is not None:
                    pcts = _compute_side_percents()
                    if pcts is not None:
                        away_pct_opt, home_pct_opt, draw_pct = pcts

            t_str = format_pacific_time_short(obs_dt)
            if away_score == home_score:
                template = "score_tie"
                half_sentence = f"In {match_phrase} at {t_str} PT, each team had…"
                visible_label = f"{away_team} {away_score}, {home_team} {home_score}"
            elif requested_template == "score_lead":
                template = "score_lead"
                half_sentence = f"The team ahead in {match_phrase} at {t_str} PT was…"
                visible_label = away_team if away_score > home_score else home_team
            else:
                template = "score"
                half_sentence = f"The score in {match_phrase} at {t_str} PT was…"
                visible_label = f"{away_team} {away_score}, {home_team} {home_score}"
            dated_answer = f"{away_team} {away_score}, {home_team} {home_score}."
            away_obj = {"name": away_team, "percent": away_pct_opt, "score": away_score}
            home_obj = {"name": home_team, "percent": home_pct_opt, "score": home_score}
            feed_reading = {
                "away": away_team,
                "away_score": away_score,
                "home": home_team,
                "home_score": home_score,
            }

    voice_err = validate_half_sentence(half_sentence)
    if voice_err:
        return None, voice_err

    return {
        "kind": "game",
        "template": template,
        "feed_rank": feed_rank,
        "member_position": member_position,
        "card_id": card_id,
        "parent_card_id": parent_card_id,
        "route": route,
        "half_sentence": half_sentence,
        "dated_answer": dated_answer,
        "first_on_landing": dated_answer,
        "visible_label": visible_label,
        "observed_at": obs_dt.isoformat(),
        "observed_label": format_pacific_observed_label(obs_dt),
        "outcome_id": None,
        "feed_reading": feed_reading,
        "collection_revision": None,
        "rows": None,
        "away": away_obj,
        "home": home_obj,
        "draw_percent": draw_pct,
        "family_keys": _collect_family_keys(d),
        "landing_check": d.get("landing_check"),
        "verification_inputs": {
            "kind": "game",
            "template": template,
            "route": route,
            "card_id": card_id,
            "status": status,
            "away": away_obj,
            "home": home_obj,
            "draw_percent": draw_pct,
        },
    }, None


def verify_candidate_against_landing(
    candidate: Mapping[str, Any],
    *,
    landing_resolver: Callable[[Mapping[str, Any]], Mapping[str, Any] | None] | None = None,
) -> str | None:
    """Validate that the destination page still serves this card's route, ID, label, and first answer."""
    voice_err = validate_half_sentence(candidate.get("half_sentence"))
    if voice_err:
        return voice_err
    ans_err = _validate_dated_answer_voice(candidate.get("dated_answer"))
    if ans_err:
        return ans_err

    landing: Mapping[str, Any] | None = None
    if landing_resolver is not None:
        landing = landing_resolver(candidate)
        if landing is None:
            return "landing_missing"
    elif isinstance(candidate.get("landing_check"), Mapping):
        landing = candidate["landing_check"]

    if landing is None:
        return None

    if landing.get("exists") is False:
        return "landing_missing"
    if landing.get("settled") or str(landing.get("status") or "").strip().lower() in _SETTLED_STATUSES:
        return "landing_settled"

    expected_route = normalize_story_route(candidate.get("route"))
    if "route" in landing:
        if normalize_story_route(landing.get("route")) != expected_route:
            return "landing_route_changed"

    if "card_id" in landing and landing["card_id"] is not None:
        if str(landing["card_id"]) != str(candidate.get("card_id")):
            return "landing_card_id_mismatch"

    if candidate.get("kind") == "group":
        expected_rev = candidate.get("collection_revision")
        if "revision" in landing and landing["revision"] != expected_rev:
            return "landing_revision_changed"
        landing_rows = landing.get("rows")
        promised_rows = candidate.get("rows") or []
        if isinstance(landing_rows, list):
            if len(landing_rows) < len(promised_rows):
                return "landing_first_answer_mismatch"
            for idx, p_row in enumerate(promised_rows):
                l_row = landing_rows[idx]
                if not isinstance(l_row, Mapping):
                    return "landing_first_answer_mismatch"
                if str(l_row.get("label") or "").strip().lower() != str(p_row.get("label") or "").strip().lower():
                    return "landing_label_mismatch"
                for id_key in ("market_id", "event_id"):
                    if p_row.get(id_key) is not None and l_row.get(id_key) is not None:
                        if str(l_row[id_key]) != str(p_row[id_key]):
                            return "landing_card_id_mismatch"

    if "visible_label" in landing and landing["visible_label"] is not None:
        expected_label = str(candidate.get("visible_label") or "").strip().lower()
        actual_label = str(landing["visible_label"]).strip().lower()
        if actual_label != expected_label:
            return "landing_label_mismatch"

    if "first_on_landing" in landing and landing["first_on_landing"] is not None:
        expected_first = str(candidate.get("first_on_landing") or "").strip().lower()
        actual_first = str(landing["first_on_landing"]).strip().lower()
        if not actual_first.startswith(expected_first.rstrip(".")) and actual_first != expected_first:
            return "landing_first_answer_mismatch"

    return None


def _finalize_slot(
    candidate: Mapping[str, Any],
    *,
    slot_code: str,
    day_pt: str,
    base_url: str,
) -> dict[str, Any]:
    route = str(candidate["route"])
    return {
        "slot": slot_code,
        "kind": candidate["kind"],
        "template": candidate["template"],
        "feed_rank": candidate["feed_rank"],
        "member_position": candidate["member_position"],
        "card_id": candidate["card_id"],
        "parent_card_id": candidate["parent_card_id"],
        "route": route,
        "href": build_reminder_slot_url(route, day_pt=day_pt, slot=slot_code, base_url=base_url),
        "prompt_line": candidate["half_sentence"],
        "half_sentence": candidate["half_sentence"],
        "dated_answer": candidate["dated_answer"],
        "first_on_landing": candidate["first_on_landing"],
        "observed_label": candidate["observed_label"],
        "observed_at": candidate["observed_at"],
        "collection_revision": candidate["collection_revision"],
        "outcome_id": candidate["outcome_id"],
        "feed_reading": candidate["feed_reading"],
        "rows": candidate["rows"],
        "away": candidate["away"],
        "home": candidate["home"],
        "draw_percent": candidate["draw_percent"],
        "verification_inputs": candidate["verification_inputs"],
    }


def extract_public_edition_payload(edition: Mapping[str, Any]) -> dict[str, Any]:
    """Strip internal diagnostics so only public edition fields are stored/served."""
    return {
        "day": edition["day"],
        "day_pt": edition["day_pt"],
        "edition_code": edition.get("edition_code"),
        "feed_as_of_utc": edition.get("feed_as_of_utc"),
        "dateline": edition.get("dateline"),
        "schema_version": edition.get("schema_version", PUBLIC_EDITION_SCHEMA_VERSION),
        "slots": list(edition.get("slots") or []),
    }


def build_public_reminder_edition(
    feed_payload: Mapping[str, Any],
    *,
    now: datetime,
    day_pt: date | str | None = None,
    target_slots: int = DEFAULT_TARGET_SLOTS,
    base_url: str = "https://bainluck.com",
    excluded_market_ids: set[int] | None = None,
    excluded_event_ids: set[int] | None = None,
    excluded_story_keys: set[str] | None = None,
    exclusion_check: Callable[[Mapping[str, Any]], Any] | None = None,
    landing_resolver: Callable[[Mapping[str, Any]], Mapping[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Walk served Discover `items[]` in order and build the public reminder edition."""
    now_utc = parse_utc_timestamp(now)
    if now_utc is None:
        raise ValueError("`now` must be a valid datetime")
    if target_slots < MIN_TARGET_SLOTS or target_slots > MAX_TARGET_SLOTS:
        raise ValueError(f"target_slots must be between {MIN_TARGET_SLOTS} and {MAX_TARGET_SLOTS}")

    if isinstance(day_pt, date):
        day_str = day_pt.isoformat()
    elif isinstance(day_pt, str) and day_pt.strip():
        day_str = day_pt.strip()
        if not _ISO_DAY_RE.match(day_str):
            raise ValueError(f"Invalid day_pt: {day_pt!r}")
    else:
        day_str = format_pacific_day(now_utc)

    as_of_dt = parse_utc_timestamp(feed_payload.get("as_of") or feed_payload.get("as_of_utc") or feed_payload.get("feed_as_of_utc")) or now_utc
    edition_code = feed_payload.get("edition") or feed_payload.get("edition_code")

    picked: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    used_parents: set[str] = set()
    used_families: set[str] = set()

    def _try_accept(candidate: dict[str, Any] | None, err: str | None, *, card_id: Any, rank: int) -> bool:
        if err or candidate is None:
            skipped.append({"feed_rank": rank, "card_id": card_id, "reason": err or "rejected"})
            return False
        parent_key = str(candidate["parent_card_id"]).lower() if candidate.get("parent_card_id") is not None else None
        if parent_key and parent_key in used_parents:
            skipped.append({"feed_rank": rank, "card_id": card_id, "reason": "duplicate_parent"})
            return False
        fam_keys = set(candidate.get("family_keys") or set())
        if fam_keys & used_families:
            skipped.append({"feed_rank": rank, "card_id": card_id, "reason": "duplicate_family"})
            return False
        landing_err = verify_candidate_against_landing(candidate, landing_resolver=landing_resolver)
        if landing_err:
            skipped.append({"feed_rank": rank, "card_id": card_id, "reason": landing_err})
            return False

        slot_code = VALID_STORY_SLOTS[len(picked)]
        picked.append(_finalize_slot(candidate, slot_code=slot_code, day_pt=day_str, base_url=base_url))
        if parent_key:
            used_parents.add(parent_key)
        used_families.update(fam_keys)
        return True

    raw_items = feed_payload.get("items") or []
    for feed_rank, raw_item in enumerate(raw_items, start=1):
        if len(picked) >= target_slots:
            break
        if not isinstance(raw_item, Mapping):
            continue

        item_type, d = _unwrap_feed_entry(raw_item)
        subj_reason = check_disallowed_email_subject(d)
        if subj_reason:
            skipped.append({"feed_rank": feed_rank, "card_id": d.get("id"), "reason": subj_reason})
            continue

        excl_reason = _is_candidate_excluded(
            d,
            excluded_market_ids=excluded_market_ids,
            excluded_event_ids=excluded_event_ids,
            excluded_story_keys=excluded_story_keys,
            exclusion_check=exclusion_check,
        )
        if excl_reason:
            skipped.append({"feed_rank": feed_rank, "card_id": d.get("id"), "reason": excl_reason})
            continue

        # 1) Bundle / roundup / theme card
        is_bundle = item_type in ("theme", "roundup", "collection", "group") or isinstance(d.get("items"), list) or isinstance(d.get("roundup"), Mapping)
        if is_bundle:
            group_cand, group_err = _build_group_candidate(d, now=now_utc, feed_rank=feed_rank)
            if _try_accept(group_cand, group_err, card_id=d.get("id"), rank=feed_rank):
                continue

            parent_id = d.get("id")
            children = d.get("items") or []
            for member_pos, raw_child in enumerate(children, start=1):
                if not isinstance(raw_child, Mapping):
                    continue
                child_type, cd = _unwrap_feed_entry(raw_child)
                c_subj = check_disallowed_email_subject(cd)
                if c_subj:
                    skipped.append({"feed_rank": feed_rank, "member_position": member_pos, "card_id": cd.get("id"), "reason": c_subj})
                    continue
                c_excl = _is_candidate_excluded(
                    cd,
                    excluded_market_ids=excluded_market_ids,
                    excluded_event_ids=excluded_event_ids,
                    excluded_story_keys=excluded_story_keys,
                    exclusion_check=exclusion_check,
                )
                if c_excl:
                    skipped.append({"feed_rank": feed_rank, "member_position": member_pos, "card_id": cd.get("id"), "reason": c_excl})
                    continue
                is_event = child_type == "event" or ("away_team" in cd and "home_team" in cd)
                if is_event:
                    cand, err = _build_game_candidate(
                        cd, now=now_utc, feed_rank=feed_rank, parent_card_id=parent_id, member_position=member_pos
                    )
                else:
                    cand, err = _build_market_candidate(
                        cd, now=now_utc, feed_rank=feed_rank, parent_card_id=parent_id, member_position=member_pos
                    )
                if _try_accept(cand, err, card_id=cd.get("id"), rank=feed_rank):
                    break
            continue

        # 2) Direct event or market card
        is_event = item_type == "event" or ("away_team" in d and "home_team" in d)
        if is_event:
            cand, err = _build_game_candidate(
                d, now=now_utc, feed_rank=feed_rank, parent_card_id=None, member_position=None
            )
        else:
            cand, err = _build_market_candidate(
                d, now=now_utc, feed_rank=feed_rank, parent_card_id=None, member_position=None
            )
        _try_accept(cand, err, card_id=d.get("id"), rank=feed_rank)

    status = "ready" if len(picked) >= MIN_TARGET_SLOTS else "insufficient_stories"
    return {
        "day": day_str,
        "day_pt": day_str,
        "edition_code": edition_code,
        "feed_as_of_utc": as_of_dt.isoformat(),
        "dateline": format_discover_dateline(as_of_dt),
        "schema_version": PUBLIC_EDITION_SCHEMA_VERSION,
        "status": status,
        "slots": picked if status == "ready" else [],
        "skipped": skipped,
    }
