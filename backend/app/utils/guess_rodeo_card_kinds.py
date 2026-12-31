"""Pure card-kind rules for Rodeo Card Machinery v1 (#14919, Decision 673).

Pure module: zero database, network, or LLM imports. Implements eligibility,
refusal predicates, two field/grouped tolerances, arithmetic (including
unrounded one-of-two), spoiler/plain-English/source-grounding context checks,
name-derived helpers, and the person-fact allow-list for Piece 1 of
"card kinds, version 1".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
from typing import Any, Callable, Mapping, Optional, Sequence
import unicodedata

from app.utils.guess_rodeo_rules import (
    _COPY_BAN_PATTERNS,
    _VENUE_PATTERNS,
    is_dealable,
)
from app.utils.ladder_monotonicity import cumulative_outcome_ladder, parse_cumulative_leg
from app.utils.outcome_display import (
    _FIELD_OUTCOME_RE,
    _FIELD_SUM_MAX,
    is_field_outcome,
    is_placeholder_outcome_name,
    row_carries_a_verdict,
)

CARD_KINDS: tuple[str, ...] = (
    "single_outcome",
    "sum_of_named_outcomes",
    "everyone_but_favorite",
    "one_of_two",
    "group_by_fact",
    "then_and_now",
    "tonights_games",
)

FIELD_COMPLETE_MIN_SUM_RP = 95
EVERYONE_BUT_FAV_EXACT_SUM_RP = 100
ONE_OF_TWO_MIN_COMBINED_RP = 20
GROUPED_MAX_UNKNOWN_SHARE_RP = 1
GROUPED_MIN_MATCHED_OUTCOMES = 2
THEN_AND_NOW_TARGET_DAYS = 30
THEN_AND_NOW_WINDOW_MIN_DAYS = 25
THEN_AND_NOW_WINDOW_MAX_DAYS = 35
THEN_AND_NOW_MIN_MOVE_POINTS = 3
CONTEXT_LINE_MAX_CHARS = 160

ALLOWED_PERSON_FACT_KEYS: frozenset[str] = frozenset(
    {
        "office_held",
        "party",
        "home_state",
        "age_dob",
        "gender",
        "country",
        "birth_metro",
        "alma_mater",
    }
)

ALLOWED_TEAM_AND_THING_FACT_KEYS: frozenset[str] = frozenset(
    {"nickname_not_plural", "home_state", "conference", "division", "country"}
)

ALLOWED_GROUP_FACT_KEYS: frozenset[str] = (
    ALLOWED_PERSON_FACT_KEYS | ALLOWED_TEAM_AND_THING_FACT_KEYS
)

FORBIDDEN_PERSON_FACT_KEYS: frozenset[str] = frozenset(
    {
        "religion",
        "race",
        "ethnicity",
        "health",
        "orientation",
        "sexual_orientation",
        "wealth",
        "net_worth",
        "immigration",
        "immigration_status",
        "criminal",
        "criminal_history",
    }
)

_DISALLOWED_FACT_SOURCE_TYPES: frozenset[str] = frozenset(
    {
        "model_inferred",
        "model_proposed",
        "model_name_guess",
        "model_photo_guess",
    }
)

_MULTI_WINNER_TITLE_RE = re.compile(
    r"(?:"
    r"\breach(?:es|ing)?\s+(?:the\s+)?(?:final|finals|super\s+bowl|world\s+series|stanley\s+cup|championship\s+game|playoffs?)\b"
    r"|\badvance\s+to\b"
    r"|\bmake\s+(?:the\s+)?playoffs?\b"
    r"|\bwin\s+a\s+seat\b"
    r"|\bnominat(?:ed|ions?)\b"
    r")",
    re.I,
)

# North American pro franchise nicknames whose trailing letters end in "-s"
# despite being singular/collective nouns, plus non-plural irregulars.
_SINGULAR_NICKNAMES: frozenset[str] = frozenset(
    {
        "avalanche",
        "heat",
        "jazz",
        "kraken",
        "lightning",
        "magic",
        "thunder",
        "wild",
        "crew",
        "union",
        "fc",
        "city sc",
        "sc",
        "united",
        "revolution",
        "galaxy",
        "impact",
        "fire",
        "sporting",
        "real",
    }
)

_PLURAL_EXCEPTION_ENDINGS = (
    "blues",
    "sox",
    "leafs",
    "senators",
    "capitals",
)

_CONTEXT_ARITHMETIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("context-sum-of", re.compile(r"\bsum\s+of\b", re.I)),
    (
        "context-combined-metric",
        re.compile(
            r"\bcombined\s+(?:[\w-]+\s+){0,3}(?:share|chances?|probability|odds|percent(?:age)?|total)\b",
            re.I,
        ),
    ),
    ("context-split", re.compile(r"\bsplit\b", re.I)),
    ("context-ratio", re.compile(r"\bratio\b", re.I)),
    ("context-100-minus", re.compile(r"\b100\s*(?:-|minus)\b", re.I)),
    ("context-divided-by", re.compile(r"\bdivided\s+by\b", re.I)),
    ("context-subtract", re.compile(r"\bsubtract(?:ed|ing)?\b", re.I)),
)

_ONE_OF_TWO_RANKING_RE = re.compile(
    r"\b(?:leads|trails|ahead\s+of|behind|favorite|underdog|the\s+likelier)\b",
    re.I,
)

_SPOILER_PERCENT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*%")
_RECORD_OR_TIME_RE = re.compile(r"\b\d{1,2}[:\-]\d{1,2}\b")
_STANDALONE_NUMBER_RE = re.compile(r"\b(\d+)\b")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_DEFAULT_FACTS_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "guess" / "rodeo_confirmed_facts.json"
)


class CardEligibilityError(ValueError):
    """Raised when a market, event, fact, or card violates v1 Rodeo rules."""

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}" if detail else reason)


@dataclass(frozen=True)
class ConfirmedFact:
    """One verified allow-listed attribute for a named subject."""

    subject: str
    fact_key: str
    value: str
    source_type: str
    source_url: str
    verified_at: str


def validate_person_fact(record: Mapping[str, Any]) -> ConfirmedFact:
    """Validate one person fact record against the Decision 673 allow-list."""
    if not isinstance(record, Mapping):
        raise CardEligibilityError("invalid_fact_record", "expected mapping")

    subject = str(record.get("subject") or "").strip()
    fact_key = str(record.get("fact_key") or "").strip().lower()
    value = str(record.get("value") or "").strip()
    source_type = str(record.get("source_type") or "").strip().lower()
    source_url = str(record.get("source_url") or "").strip()
    verified_at = str(record.get("verified_at") or "").strip()

    if not subject:
        raise CardEligibilityError("missing_fact_subject")
    if fact_key in FORBIDDEN_PERSON_FACT_KEYS:
        raise CardEligibilityError("forbidden_person_fact", fact_key)
    if fact_key not in ALLOWED_PERSON_FACT_KEYS:
        raise CardEligibilityError("unlisted_person_fact", fact_key)
    if not value:
        raise CardEligibilityError("missing_fact_value", fact_key)
    if not source_type or source_type in _DISALLOWED_FACT_SOURCE_TYPES:
        raise CardEligibilityError("disallowed_fact_source_type", source_type or "empty")
    if not source_url.startswith("https://"):
        raise CardEligibilityError("missing_https_source_url", source_url)
    if not _ISO_DATE_RE.match(verified_at):
        raise CardEligibilityError("invalid_verified_at", verified_at)

    return ConfirmedFact(
        subject=subject,
        fact_key=fact_key,
        value=value,
        source_type=source_type,
        source_url=source_url,
        verified_at=verified_at,
    )


def load_confirmed_facts(path: Path = _DEFAULT_FACTS_PATH) -> dict[tuple[str, str], ConfirmedFact]:
    """Load and validate checked-in person facts indexed by ``(subject_casefold, fact_key)``."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    facts_raw = raw.get("facts") if isinstance(raw, Mapping) else None
    if not isinstance(facts_raw, list):
        raise CardEligibilityError("invalid_facts_file", "missing facts list")

    indexed: dict[tuple[str, str], ConfirmedFact] = {}
    for entry in facts_raw:
        fact = validate_person_fact(entry)
        key = (fact.subject.casefold(), fact.fact_key)
        indexed[key] = fact
    return indexed


def is_nickname_not_plural(team_name: str) -> bool:
    """True for franchises whose team nickname is not a plural noun (e.g. Heat, Jazz)."""
    cleaned = str(team_name or "").strip()
    if not cleaned:
        return False
    lower = re.sub(r"\s+", " ", cleaned).lower()
    # Two-token league suffixes like "New York City FC"
    for suffix in (" city sc", " city fc", " fc", " sc"):
        if lower.endswith(suffix):
            return True
    last_word = lower.split()[-1]
    if last_word in _SINGULAR_NICKNAMES:
        return True
    if last_word in _PLURAL_EXCEPTION_ENDINGS or lower.endswith(("red sox", "white sox")):
        return False
    if last_word.endswith("s"):
        return False
    return True


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _outcome_prob(outcome: Any) -> Optional[float]:
    val = _get(outcome, "probability")
    if val is None:
        val = _get(outcome, "current_probability")
    if val is None:
        return None
    f = float(val)
    return f if math.isfinite(f) else None


def _outcome_rp(outcome: Any) -> Optional[int]:
    val = _get(outcome, "rendered_percent")
    if isinstance(val, bool) or val is None:
        return None
    return int(val)


def _outcome_is_no_bid(outcome: Any) -> bool:
    if bool(_get(outcome, "kalshi_no_bid")):
        return True
    return False


def check_single_winner_market(
    market: Any,
    outcomes: Optional[Sequence[Any]] = None,
    *,
    require_exact_100: bool = False,
) -> list[str]:
    """Return ordered refusal reasons if ``market`` is unsafe for built-card math."""
    faults: list[str] = []
    status = str(_get(market, "status") or "").strip().lower()
    if status not in {"open", "active"}:
        faults.append("not_open")

    if _get(market, "mutually_exclusive") is not True:
        faults.append("not_mutually_exclusive")

    if _get(market, "outcome_prices_are_independent") is True:
        faults.append("independent_prices")

    name = str(_get(market, "name") or "")
    if _MULTI_WINNER_TITLE_RE.search(name):
        faults.append("multi_winner_market")

    raw_outcomes = list(outcomes if outcomes is not None else (_get(market, "outcomes") or ()))
    if len(raw_outcomes) < 2:
        faults.append("too_few_outcomes")
        return faults

    if cumulative_outcome_ladder(
        [{"name": str(_get(o, "name") or "")} for o in raw_outcomes],
        dates=True,
        question=name,
    ):
        faults.append("cumulative_ladder")

    if any(
        _get(o, "is_winner") is True or row_carries_a_verdict(_get(o, "resolution_source"))
        for o in raw_outcomes
    ):
        faults.append("already_resolved")

    priced_probs: list[float] = []
    priced_rps: list[int] = []
    missing_priced = False
    for o in raw_outcomes:
        if _outcome_is_no_bid(o):
            continue
        p = _outcome_prob(o)
        rp = _outcome_rp(o)
        if p is None or rp is None or not (0.0 <= p <= 1.0):
            missing_priced = True
        else:
            priced_probs.append(p)
            priced_rps.append(rp)

    if missing_priced or len(priced_rps) < 2:
        faults.append("incomplete_field")
        return faults

    raw_mass = math.fsum(priced_probs)
    if raw_mass > _FIELD_SUM_MAX:
        faults.append("over_field_sum_cap")

    rp_sum = sum(priced_rps)
    if rp_sum < FIELD_COMPLETE_MIN_SUM_RP:
        faults.append("field_sum_below_floor")
    if require_exact_100 and rp_sum != EVERYONE_BUT_FAV_EXACT_SUM_RP:
        faults.append("field_sum_not_100")

    return faults


def _require_eligible_market(
    market: Any, *, require_exact_100: bool = False
) -> dict[int, Any]:
    outcomes = list(_get(market, "outcomes") or ())
    faults = check_single_winner_market(
        market, outcomes, require_exact_100=require_exact_100
    )
    if faults:
        raise CardEligibilityError(faults[0], ", ".join(faults))
    return {int(_get(o, "id")): o for o in outcomes}


def compute_sum_of_named(market: Any, outcome_ids: Sequence[int]) -> int:
    """Sum displayed ``rendered_percent`` across ``outcome_ids`` on a single-winner market."""
    if len(outcome_ids) < 2 or len(set(outcome_ids)) != len(outcome_ids):
        raise CardEligibilityError("invalid_outcome_subset")
    by_id = _require_eligible_market(market, require_exact_100=False)
    total = 0
    for oid in outcome_ids:
        row = by_id.get(int(oid))
        if row is None or _outcome_is_no_bid(row):
            raise CardEligibilityError("missing_or_unpriced_outcome", str(oid))
        rp = _outcome_rp(row)
        if rp is None:
            raise CardEligibilityError("missing_or_unpriced_outcome", str(oid))
        total += rp
    if not is_dealable(total):
        raise CardEligibilityError("answer_outside_band", str(total))
    return total


def compute_everyone_but_favorite(market: Any) -> tuple[int, int, str]:
    """Return ``(answer, favorite_id, favorite_name)`` on a 100%-complete field."""
    by_id = _require_eligible_market(market, require_exact_100=True)
    priced = [
        o for o in by_id.values() if not _outcome_is_no_bid(o) and _outcome_rp(o) is not None
    ]
    top_rp = max(_outcome_rp(o) or 0 for o in priced)
    top_rows = [o for o in priced if _outcome_rp(o) == top_rp]
    # Break exact integer display ties using unrounded probability if unique; refuse true ties.
    if len(top_rows) > 1:
        top_p = max(_outcome_prob(o) or 0.0 for o in top_rows)
        top_rows = [o for o in top_rows if (_outcome_prob(o) or 0.0) == top_p]
        if len(top_rows) != 1:
            raise CardEligibilityError("tied_favorite")
    fav = top_rows[0]
    answer = EVERYONE_BUT_FAV_EXACT_SUM_RP - (_outcome_rp(fav) or 0)
    if not is_dealable(answer):
        raise CardEligibilityError("answer_outside_band", str(answer))
    return answer, int(_get(fav, "id")), str(_get(fav, "name") or "")


def compute_one_of_two(market: Any, id_a: int, id_b: int) -> int:
    """Conditional share from unrounded ``probability``, rounded once (Change 5)."""
    if int(id_a) == int(id_b):
        raise CardEligibilityError("duplicate_outcomes")
    by_id = _require_eligible_market(market, require_exact_100=False)
    row_a = by_id.get(int(id_a))
    row_b = by_id.get(int(id_b))
    if (
        row_a is None
        or row_b is None
        or _outcome_is_no_bid(row_a)
        or _outcome_is_no_bid(row_b)
    ):
        raise CardEligibilityError("missing_or_unpriced_outcome")
    rp_a = _outcome_rp(row_a)
    rp_b = _outcome_rp(row_b)
    p_a = _outcome_prob(row_a)
    p_b = _outcome_prob(row_b)
    if rp_a is None or rp_b is None or p_a is None or p_b is None:
        raise CardEligibilityError("missing_or_unpriced_outcome")
    if rp_a + rp_b < ONE_OF_TWO_MIN_COMBINED_RP or (p_a + p_b) <= 0.0:
        raise CardEligibilityError("pair_mass_below_floor", f"{rp_a}+{rp_b}")
    answer = int(round(100.0 * p_a / (p_a + p_b)))
    if not is_dealable(answer):
        raise CardEligibilityError("answer_outside_band", str(answer))
    return answer


def compute_group_by_fact(
    market: Any,
    *,
    fact_key: str,
    target_value: str,
    resolver: Callable[[Any, str], Optional[str]],
) -> tuple[int, list[int], int]:
    """Sum ``rendered_percent`` over confirmed matching outcomes (Change 4 & 7).

    Returns ``(answer, matched_outcome_ids, unknown_share)``. Refuses if
    ``fact_key`` is not allow-listed, any catch-all row shows ``>= 1%``, or
    total unknown/unconfirmed share exceeds ``GROUPED_MAX_UNKNOWN_SHARE_RP`` (1).
    """
    norm_key = str(fact_key or "").strip().lower()
    if norm_key in FORBIDDEN_PERSON_FACT_KEYS:
        raise CardEligibilityError("forbidden_person_fact", norm_key)
    if norm_key not in ALLOWED_GROUP_FACT_KEYS:
        raise CardEligibilityError("unlisted_group_fact", norm_key)
    by_id = _require_eligible_market(market, require_exact_100=False)

    matched_ids: list[int] = []
    answer = 0
    unknown_share = 0
    for oid, o in by_id.items():
        if _outcome_is_no_bid(o):
            continue
        rp = _outcome_rp(o) or 0
        name = str(_get(o, "name") or "").strip()
        if _FIELD_OUTCOME_RE.match(name) or "other /" in name.lower() or "anyone else" in name.lower():
            if rp >= 1:
                raise CardEligibilityError("catchall_outcome_priced", name)
            unknown_share += rp
            continue
        resolved = resolver(o, norm_key)
        if resolved is None:
            unknown_share += rp
            continue
        if str(resolved).strip().casefold() == str(target_value).strip().casefold():
            matched_ids.append(oid)
            answer += rp

    if unknown_share > GROUPED_MAX_UNKNOWN_SHARE_RP:
        raise CardEligibilityError("unknown_share_exceeded", str(unknown_share))
    if len(matched_ids) < GROUPED_MIN_MATCHED_OUTCOMES:
        raise CardEligibilityError("too_few_matched_outcomes", str(len(matched_ids)))
    if not is_dealable(answer):
        raise CardEligibilityError("answer_outside_band", str(answer))
    return answer, matched_ids, unknown_share


def _parse_ts(ts: Any) -> Optional[datetime]:
    if isinstance(ts, datetime):
        return ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
    if isinstance(ts, str) and ts.strip():
        raw = ts.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return None


def compute_then_and_now(
    market: Any,
    outcome_id: int,
    history_points: Sequence[Mapping[str, Any]],
    *,
    now: Optional[datetime] = None,
) -> tuple[int, str, datetime]:
    """Compute live ``now`` % and dynamic month-ago context without storing ``then_percent``."""
    by_id = _require_eligible_market(market, require_exact_100=False)
    row = by_id.get(int(outcome_id))
    if row is None or _outcome_is_no_bid(row):
        raise CardEligibilityError("missing_or_unpriced_outcome", str(outcome_id))
    now_rp = _outcome_rp(row)
    if now_rp is None or not is_dealable(now_rp):
        raise CardEligibilityError("answer_outside_band", str(now_rp))

    ref_now = now or datetime.now(timezone.utc)
    target_ts = ref_now - timedelta(days=THEN_AND_NOW_TARGET_DAYS)
    win_start = ref_now - timedelta(days=THEN_AND_NOW_WINDOW_MAX_DAYS)
    win_end = ref_now - timedelta(days=THEN_AND_NOW_WINDOW_MIN_DAYS)

    best: Optional[tuple[float, datetime, int]] = None
    for pt in history_points:
        dt = _parse_ts(pt.get("timestamp"))
        if dt is None or not (win_start <= dt <= win_end):
            continue
        rp_raw = pt.get("rendered_percent")
        if isinstance(rp_raw, bool):
            continue
        if rp_raw is not None:
            then_rp = int(rp_raw)
        else:
            prob = pt.get("probability")
            if prob is None or not math.isfinite(float(prob)) or not (0.0 <= float(prob) <= 1.0):
                continue
            then_rp = int(round(float(prob) * 100))
        dist = abs((dt - target_ts).total_seconds())
        if best is None or (dist, dt) < (best[0], best[1]):
            best = (dist, dt, then_rp)

    if best is None:
        raise CardEligibilityError("missing_month_ago_point")
    _, chosen_dt, then_rp = best
    if abs(now_rp - then_rp) < THEN_AND_NOW_MIN_MOVE_POINTS:
        raise CardEligibilityError("insufficient_30d_move", f"{then_rp}->{now_rp}")
    return now_rp, f"It was {then_rp}% a month ago.", chosen_dt


def compute_tonights_game(
    event: Any,
    *,
    side: str,
    now: Optional[datetime] = None,
) -> int:
    """Return pre-game blended percent for ``home`` or ``away``; retire once started."""
    status = str(_get(event, "status") or "").strip().lower()
    if status != "scheduled":
        raise CardEligibilityError("event_not_scheduled", status)
    commence = _parse_ts(_get(event, "commence_time"))
    ref_now = now or datetime.now(timezone.utc)
    if commence is None or commence <= ref_now:
        raise CardEligibilityError("event_already_started")

    if side not in {"home", "away"}:
        raise CardEligibilityError("invalid_side", side)
    odds = _get(event, "current_odds") or {}
    key = "home_rendered_percent" if side == "home" else "away_rendered_percent"
    rp = _get(odds, key)
    if isinstance(rp, bool) or rp is None:
        raise CardEligibilityError("missing_event_percent", key)
    ans = int(rp)
    if not is_dealable(ans):
        raise CardEligibilityError("answer_outside_band", str(ans))
    return ans


def _extract_context_numbers(line: str) -> tuple[list[str], list[str]]:
    """Return ``(percent_numbers, structured_and_bare_numbers)`` for context validation."""
    percents = _SPOILER_PERCENT_RE.findall(line)
    # Remove W-L records and H:MM clock times first, keeping them as explicit tokens
    # so "5-6" or "5:20" never collides with bare card percentages or spoilers.
    structured = _RECORD_OR_TIME_RE.findall(line)
    masked = _RECORD_OR_TIME_RE.sub(" ", line)
    bare = _STANDALONE_NUMBER_RE.findall(masked)
    return percents, structured + bare


def context_line_faults(
    line: Any,
    *,
    card_kind: str,
    answer: Optional[int] = None,
    component_percents: Sequence[int] = (),
    allowed_numbers: Sequence[Any] = (),
    then_percent: Optional[int] = None,
) -> list[str]:
    """Validate Change 1 (no spoilers), Change 2 (plain English), and Change 3 (grounded claims)."""
    if not isinstance(line, str) or not line.strip():
        return ["empty_context"]
    clean = re.sub(r"\s+", " ", line.strip())
    faults: list[str] = []

    if len(clean) > CONTEXT_LINE_MAX_CHARS:
        faults.append("context_too_long")
    if "?" in clean or re.search(r"\bquestions?\b", clean, re.I):
        faults.append("question_forbidden")

    for rule_id, pat in _VENUE_PATTERNS:
        if pat.search(clean):
            faults.append(rule_id)
    for rule_id, pat in _COPY_BAN_PATTERNS:
        if pat.search(clean):
            faults.append(rule_id)
    for rule_id, pat in _CONTEXT_ARITHMETIC_PATTERNS:
        if pat.search(clean):
            faults.append(rule_id)

    if card_kind == "one_of_two" and _ONE_OF_TWO_RANKING_RE.search(clean):
        faults.append("one_of_two_ranking_leak")

    percents, tokens = _extract_context_numbers(clean)
    if card_kind == "then_and_now":
        if then_percent is None or not percents:
            faults.append("then_and_now_missing_historical_percent")
        elif any(int(round(float(p))) != int(then_percent) for p in percents):
            faults.append("spoiler_percent")
    elif percents:
        faults.append("spoiler_percent")

    # Spoiler check across numeric tokens outside records/clock times.
    masked_no_records = _RECORD_OR_TIME_RE.sub(" ", clean)
    bare_nums = [int(n) for n in _STANDALONE_NUMBER_RE.findall(masked_no_records)]
    spoiler_set: set[int] = set()
    if answer is not None:
        spoiler_set.add(int(answer))
    spoiler_set.update(int(x) for x in component_percents)
    if card_kind == "then_and_now" and then_percent is not None:
        spoiler_set.discard(int(then_percent))

    for num in bare_nums:
        if num in spoiler_set:
            faults.append("spoiler_number")
            break

    allowed_set = {str(x).strip() for x in allowed_numbers if x is not None and str(x).strip()}
    if card_kind == "then_and_now" and then_percent is not None:
        allowed_set.add(str(int(then_percent)))
    for tok in tokens:
        if tok not in allowed_set:
            faults.append("ungrounded_number")
            break

    return faults


@dataclass(frozen=True)
class DerivedRodeoCardSpec:
    """Validated specification for a derived single-market Rodeo card."""

    card_kind: str
    formula: dict[str, Any]
    default_prompt: str
    default_sub: str
    answer_rp: int


def propose_derived_market_rodeo_specs(
    market: Any,
    *,
    fact_resolver: Optional[Callable[[Any, str], Optional[str]]] = None,
    verified_facts_snapshot: Optional[Mapping[int, Mapping[str, Any]]] = None,
    group_fact_targets: Sequence[tuple[str, str, str]] = (),
    win_target: Optional[str] = None,
    nameable: Optional[Callable[[Any], bool]] = None,
    max_prompt_chars: int = 120,
) -> list[DerivedRodeoCardSpec]:
    """Deterministically propose validated derived Rodeo card specs for one market.

    Returns specs for ``everyone_but_favorite``, ``sum_of_named_outcomes``,
    ``one_of_two``, and (when ``fact_resolver`` and ``group_fact_targets`` are
    provided) ``group_by_fact`` — each passing ``context_line_faults`` and
    copy-ban/spoiler guards.

    The last three arguments are for the offline stager, and their defaults keep
    the live bank's output as it was. ``win_target`` replaces ``"the <name>"``,
    ``nameable`` says which rows may be written into a card, and
    ``max_prompt_chars`` lets a named sum fall back from three names to two.
    """
    specs: list[DerivedRodeoCardSpec] = []
    market_name = str(_get(market, "name") or "").strip().rstrip("?").strip()
    if not market_name:
        return specs
    target = win_target or f"the {market_name}"

    outcomes = list(_get(market, "outcomes") or ())
    priced = [
        o
        for o in outcomes
        if not _outcome_is_no_bid(o) and _outcome_rp(o) is not None and _get(o, "id") is not None
    ]
    priced.sort(key=lambda o: (-int(_outcome_rp(o) or 0), -float(_outcome_prob(o) or 0.0), int(_get(o, "id"))))

    # 1. everyone_but_favorite (requires exact 100%-complete field).
    try:
        ans_ebf, fav_id, fav_name = compute_everyone_but_favorite(market)
        fav_clean = fav_name.strip()
        fav_pcts = tuple(
            int(_outcome_rp(o) or 0) for o in priced if int(_get(o, "id")) == fav_id
        )
        prompt_ebf = f"Someone other than {fav_clean} wins {target}"
        sub_ebf = f"Every other contender in the field besides {fav_clean}."
        if nameable is not None:
            sub_ebf = re.sub(r"\.\.$", ".", sub_ebf)
            if not any(nameable(o) for o in priced if int(_get(o, "id")) == fav_id):
                fav_clean = ""
        ebf_allowed = tuple(
            t
            for t in _extract_context_numbers(fav_clean)[1]
            if not t.isdigit() or int(t) not in {ans_ebf, *fav_pcts}
        )
        if (
            fav_clean
            and len(prompt_ebf) <= max_prompt_chars
            and not context_line_faults(
                sub_ebf,
                card_kind="everyone_but_favorite",
                answer=ans_ebf,
                component_percents=fav_pcts,
                allowed_numbers=ebf_allowed,
            )
        ):
            specs.append(
                DerivedRodeoCardSpec(
                    card_kind="everyone_but_favorite",
                    formula={"favorite_outcome_id": fav_id},
                    default_prompt=prompt_ebf,
                    default_sub=sub_ebf,
                    answer_rp=ans_ebf,
                )
            )
    except CardEligibilityError:
        # Market ineligible for everyone_but_favorite; continue proposing other kinds.
        pass

    # Rows such as "Other" keep their share of the field but are never named.
    if nameable is not None:
        priced = [o for o in priced if nameable(o)]

    # 2. one_of_two (top two priced contenders).
    if len(priced) >= 2:
        id_a = int(_get(priced[0], "id"))
        id_b = int(_get(priced[1], "id"))
        name_a = str(_get(priced[0], "name") or "").strip()
        name_b = str(_get(priced[1], "name") or "").strip()
        comp_a = int(_outcome_rp(priced[0]) or 0)
        comp_b = int(_outcome_rp(priced[1]) or 0)
        try:
            ans_oot = compute_one_of_two(market, id_a, id_b)
            prompt_oot = f"Between {name_a} and {name_b}, {name_a} finishes ahead"
            sub_oot = f"{name_a} against {name_b} in {market_name}."
            oot_allowed = tuple(
                t
                for t in _extract_context_numbers(f"{name_a} {name_b} {market_name}")[1]
                if not t.isdigit() or int(t) not in {ans_oot, comp_a, comp_b}
            )
            if (
                name_a
                and name_b
                and len(prompt_oot) <= max_prompt_chars
                and not context_line_faults(
                    sub_oot,
                    card_kind="one_of_two",
                    answer=ans_oot,
                    component_percents=(comp_a, comp_b),
                    allowed_numbers=oot_allowed,
                )
            ):
                specs.append(
                    DerivedRodeoCardSpec(
                        card_kind="one_of_two",
                        formula={"outcome_a_id": id_a, "outcome_b_id": id_b},
                        default_prompt=prompt_oot,
                        default_sub=sub_oot,
                        answer_rp=ans_oot,
                    )
                )
        except CardEligibilityError:
            # Market ineligible for one_of_two; continue proposing other kinds.
            pass

    # 3. sum_of_named_outcomes (ranks #2-#4 contenders together, or #2-#3 if sum exceeds 95).
    if len(priced) >= 3:
        subset = priced[1:4] if sum(int(_outcome_rp(o) or 0) for o in priced[1:4]) <= 95 else priced[1:3]
        if nameable is not None and len(subset) == 3:
            names = ", ".join(str(_get(o, "name") or "").strip() for o in subset)
            if len(f"{names} or wins {target}") > max_prompt_chars:
                subset = priced[1:3]
        subset_ids = [int(_get(o, "id")) for o in subset]
        subset_names = [str(_get(o, "name") or "").strip() for o in subset]
        subset_pcts = tuple(int(_outcome_rp(o) or 0) for o in subset)
        try:
            ans_sum = compute_sum_of_named(market, subset_ids)
            joined = (
                f"{subset_names[0]} or {subset_names[1]}"
                if len(subset_names) == 2
                else f"{', '.join(subset_names[:-1])}, or {subset_names[-1]}"
            )
            prompt_sum = f"{joined} wins {target}"
            sub_sum = f"Any of {joined} in {market_name}."
            sum_allowed = tuple(
                t
                for t in _extract_context_numbers(f"{joined} {market_name}")[1]
                if not t.isdigit() or int(t) not in {ans_sum, *subset_pcts}
            )
            if (
                all(subset_names)
                and len(prompt_sum) <= max_prompt_chars
                and not context_line_faults(
                    sub_sum,
                    card_kind="sum_of_named_outcomes",
                    answer=ans_sum,
                    component_percents=subset_pcts,
                    allowed_numbers=sum_allowed,
                )
            ):
                specs.append(
                    DerivedRodeoCardSpec(
                        card_kind="sum_of_named_outcomes",
                        formula={"outcome_ids": subset_ids},
                        default_prompt=prompt_sum,
                        default_sub=sub_sum,
                        answer_rp=ans_sum,
                    )
                )
        except CardEligibilityError:
            # Market ineligible for sum_of_named_outcomes; continue proposing other kinds.
            pass

    # 4. group_by_fact (only when explicit verified fact resolver is supplied).
    if fact_resolver is not None and group_fact_targets:
        for fact_key, target_value, label in group_fact_targets:
            try:
                ans_grp, matched_ids, unknown_share = compute_group_by_fact(
                    market,
                    fact_key=fact_key,
                    target_value=target_value,
                    resolver=fact_resolver,
                )
                clean_label = str(label or target_value).strip()
                prompt_grp = f"{clean_label} the {market_name}"
                sub_grp = f"Contenders verified from {target_value} in {market_name}."
                grp_allowed = tuple(
                    t
                    for t in _extract_context_numbers(f"{target_value} {market_name}")[1]
                    if not t.isdigit() or int(t) != ans_grp
                )
                if (
                    clean_label
                    and len(prompt_grp) <= 120
                    and not context_line_faults(
                        sub_grp,
                        card_kind="group_by_fact",
                        answer=ans_grp,
                        allowed_numbers=grp_allowed,
                    )
                ):
                    formula_grp: dict[str, Any] = {
                        "fact_key": fact_key,
                        "target_value": target_value,
                        "matched_outcome_ids": matched_ids,
                        "unknown_share": unknown_share,
                    }
                    if verified_facts_snapshot is not None:
                        formula_grp["entity_metadata_by_outcome_id"] = {
                            str(int(k)): dict(v)
                            for k, v in verified_facts_snapshot.items()
                            if isinstance(v, Mapping)
                        }
                    specs.append(
                        DerivedRodeoCardSpec(
                            card_kind="group_by_fact",
                            formula=formula_grp,
                            default_prompt=prompt_grp,
                            default_sub=sub_grp,
                            answer_rp=ans_grp,
                        )
                    )
            except CardEligibilityError:
                continue

    return specs


# --- Offline catalog titles and outcome labels (#16813) ---------------------
#
# A built card says "<name> wins the <title>". That is only true when the title
# names one contest with one winner. Contest names are open-ended, so everything
# around the name is a closed list: how a title may say "winner", which nouns end
# a contest, what may follow that noun, and which award categories exist. Any
# other word is refused with a reason. These are pure text rules for the offline
# stager. The live bank never calls them.

_SEASON = r"20\d{2}(?:-\d{2})?"
_SEASON_SPAN_RE = re.compile(r"\b(20\d{2})\s?[-–/]\s?((?:20)?\d{2})\b")
_SEASON_TOKEN_RE = re.compile(
    rf"(?:\s+in)?\s*\(?\b{_SEASON}\b\)?(?![\d-])", re.IGNORECASE
)
_TITLE_SEPARATOR_RE = re.compile(r"\s*:\s+|\s+[-–—]\s+")
# Every way a title may say that it asks for the winner.
_WINNER_PHRASE_RES = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^(?:who|(?:which|what)\s+(?P<noun>[a-z]+))\s+(?:will\s+win|wins)\s+(?P<x>.+?)\s*\??$",
        r"^(?:who|(?:which|what)\s+(?P<noun>[a-z]+))\s+will\s+(?:be(?:\s+crowned)?|become)\s+(?P<x>.+?)\s+(?P<role>champion|winner)\s*\??$",
        r"^(?P<noun>[a-z]+)\s+to\s+win\s+(?P<x>.+?)\s*\??$",
        r"^winner(?:\s+of|\s*:|\s+[-–—])\s+(?P<x>.+?)\s*\??$",
        r"^(?P<x>.+?)\s*:\s+who\s+(?:will\s+win|wins)\s*\?$",
        (
            rf"^(?P<x>.+?)(?:(?:\s*:\s+|\s+[-–—]\s+)(?:(?P<before>{_SEASON})\s+)?(?:(?P<part>race|tournament)\s+)?"
            rf"|\s+(?:(?P<early>{_SEASON})\s+)?)(?:overall\s+)?"
            rf"(?P<role>winner|champion)(?:\s+\(?(?P<after>{_SEASON})\)?)?\s*\??$"
        ),
    )
)
_EVENT = (
    r"(?:cup|trophy|prize|award|championship(?: game)?|open|masters|classic|invitational|derby|"
    r"grand prix|tournament|league|contest|challenge|competition|bowl|stakes|marathon|shield|"
    r"pennant|regatta|series|finals?|premiership|tour|conference|division|all-star game|main event|"
    r"players championship|college football playoff|gold medal|title(?: race)?|"
    r"(?:men's|women's|mixed) (?:singles|doubles))"
)
_COMPASS = (
    r"(?:north|south|east|west|central|northern|southern|eastern|western|northeast|northwest|"
    r"southeast|southwest|midwest|atlantic|pacific|metropolitan|coastal)"
)
_AFTER_EVENT = (
    rf"(?:{_EVENT}|{_COMPASS}|250|500|1000|world|national|international|european|asian|african|american|"
    r"men's|women's|mixed|boys'|girls'|junior|senior|youth|super|grand|premier|champions|"
    r"singles|doubles|group [a-l]|[ivxlc]+|playoffs|regular season)"
)
_EVENT_RE = re.compile(rf"\b{_EVENT}\b")
_AFTER_EVENT_RE = re.compile(rf"(?: {_AFTER_EVENT})*")
_MAY_END_RE = re.compile(
    rf"\b(?:{_EVENT}|{_COMPASS}|250|500|1000|singles|doubles|group [a-l]|[ivxlc]+|playoffs|regular season)$"
)
_NAMED_FOR_A_PLACE_RE = re.compile(
    r"^(?:tour|league|cup|open|trophy|grand prix|series|championship|tournament|masters|derby|"
    r"marathon|stakes) (?:of|de|du|di) (?P<place>.+)$"
)
_DIVISION_RE = re.compile(r"(?:^|(?P<before>\S+) )(?:conference|division)\b")
_NOT_A_DIVISION_NAME_RE = re.compile(
    rf"^(?:{_EVENT}|nba|wnba|nfl|mlb|nhl|mls|nwsl|ncaa|cfl|ahl|\S*ball|hockey|soccer|the|a|each)$"
)
_MEDAL_RE = re.compile(
    r"\b(?:men's|women's|mixed) (?:ice hockey|field hockey|hockey|basketball|football|soccer|"
    r"volleyball|handball|curling|water polo|softball|baseball|singles|doubles|marathon) gold medal$"
)
# "Harbor Grand Prix: Race Winner" is one contest. "Harbor Series: Race Winner" is one of many.
_WHOLE_CONTEST_RES = {
    "race": re.compile(r"\b(?:grand prix|derby|classic|open|stakes|marathon|\d{3,4})$"),
    "tournament": re.compile(r"\b(?:cup|open|classic|invitational|masters)$"),
}
# Words that turn a contest's name into a different claim: a part of the contest,
# a fact about the winner, a role beside it, or a state such as "reigning".
_NOT_PART_OF_A_NAME = frozenset(
    """top leading leader leaders lead first second third fourth fifth last next best worst most
    fewest more less highest lowest longest shortest biggest largest smallest fastest slowest oldest
    youngest earliest latest reigning defending current former interim undisputed unified repeat
    host hosts hosting opponent opponents nationality winner winners winning champion champions loser
    losers losing score scores scorer goalscorer scoring goal goals points margin total number
    date length runtime duration half halfway quarter period inning innings set round rounds
    week weekend weekly day days matchday month lap laps pole qualifying qualifier qualifiers heat
    heats stage stages leg legs session presenter performer performers performance headliner
    halftime announcer broadcaster commentator referee umpire officiating captain coach manager
    caddie mascot sponsor venue location stadium snub attendance viewers viewership ratings guest
    opener opening closing entrance walkout jersey kit colour color anthem singer act leaving
    joining missing skipping retiring withdrawing playing transfer signing signings draft drafted
    pick seed seeds seeded trade relegation relegated promotion promoted eliminated elimination
    cancelled canceled postponed gross net nil without excluding except including regular overtime
    extra penalties penalty shootout knockout ko tko decision submission method result results
    outcome exact correct sweep treble slam triple undefeated unbeaten amateur low semi semifinal
    semifinals quarterfinal quarterfinals lineup roster squad vote votes voting poll prediction
    predicted projected simulated nominee finalist podium medal medals bronze silver wildcard
    regional regionals preliminary prelim toss coin map non all heavyweight cruiserweight
    middleweight welterweight lightweight featherweight bantamweight flyweight strawweight
    presenting player players team teams country nation batter bowler fielder keeper scorers live
    at in for on by from to with before after until through between during against versus the a an
    is are was will has have be or not over back rider riders mountain mountains prologue trial
    classification quarterback pitcher starting commissioner emcee headline headlines headlining
    attend attends attending join joins leave leaves skip skips boycott boycotts boycotting
    commercial expansion election elections primary runoff midterm mayor governor senate president
    presidential parliament parliamentary congress council conclave speaker speakership leadership
    chair chairman chairwoman assembly caucus court judge minister chancellor
    buy buying sell selling sold relocate relocating ban banned banning quit quits misses enter
    enters return returns returning announce announces announcing ad ads dj rapper streamer
    broadcasting press peace earnings developer legal airport farewell reunion fantasy virtual
    unofficial preseason""".split()
)
# Extra words refused when nothing but "winner" says that the name is a contest.
_NOT_A_CONTEST = frozenset(
    """award awards game games match matches fight bout mayoral house seat ward county premier
    playoff playoffs jury televote immunity veto district debate lawsuit trial hearing case war race chart charts office gold medal glove
    lottery bracket auction bid contract referendum bill streaming hall fame grant slot
    genius number one sprint constructor constructors song album film movie picture state
    hundred voters rights tender merger acquisition arbitration raffle jackpot sweepstakes cut
    undercard front mix two just cups trophies titles leagues championships bowls opens""".split()
)
# Fixed names whose own words are refused above.
_KNOWN_NAMES = frozenset(
    {
        "serie a",
        "dancing with the stars",
        "top chef",
        "major league baseball",
        "major league soccer",
    }
)
# "Harbordon and Lake Open" may be two contests, so "and" is not a joiner.
_JOINERS = frozenset("of de du des del di da la le el".split())
# Without the word "winner" these nouns also name news, a show or a business deal.
_NEEDS_A_WINNER_OR_YEAR_RE = re.compile(
    r"\b(?:league|tour|series|conference|challenge|division|contest|competition)$"
)
_SMALL_TITLE_WORD_RE = re.compile(r"(?<![\w'’.-])[a-z]+(?:['’]s)?(?![\w'’.-])")
_MAY_COME_BEFORE_OF = frozenset(
    """tour cup league king queen prince princess duke duchess battle tournament series city
    university isle bank trophy championship prix open bay lord house game masters""".split()
)
_AWARDS_SHOW = r"(?:awards|oscars|emmys|grammys|golden globes|tonys|baftas|festival)"
_AWARD_KIND = (
    r"(?:(?:offensive|defensive|comeback|breakout|clutch|sixth|international|national|american|world|"
    r"european|african|asian|men's|women's|male|female|young|freshman) )*"
    r"(?:player|rookie|coach|manager|artist|album|song|record|film|movie|novel|game|person|man|"
    r"woman|word|car|driver|rider|golfer|athlete|goal|actor|actress|show|podcast|designer|product|"
    r"company|defender|goalkeeper|freshman|newcomer|performer|entertainer|songwriter|producer|"
    r"country|city|startup|photo|photograph|horse|dog) of the (?:year|season|tournament|decade|century)"
)
_LEAGUE_AWARD_RE = re.compile(
    rf"^(?:(?P<of>.+?) )??(?P<award>{_AWARD_KIND}|mvp|most (?:valuable|improved) player|"
    r"golden (?:boot|glove|ball)|ballon d'or|cy young(?: award)?|heisman(?: trophy)?)$"
)
_CATEGORY_STYLE = (
    r"(?:original|adapted|supporting|animated|international|foreign|language|new|male|female|visual|"
    r"live|action|short|drama|dramatic|comedy|musical|lead|leading|documentary|feature|limited|"
    r"anthology|costume|production|film|motion|television|tv|variety|talk|reality|competition|pop|"
    r"rock|rap|country|r&b|latin|alternative|dance|electronic|jazz|folk|metal|vocal|solo|group|duo|"
    r"global|debut|contemporary|traditional|guest)"
)
_CATEGORY_RE = re.compile(
    rf"^(?:(?:best|outstanding) (?:{_CATEGORY_STYLE} )*(?:picture|director|actor|actress|screenplay|"
    r"song|score|album|artist|feature|film|series|cinematography|editing|effects|design|short|"
    r"documentary|sound|casting|makeup and hairstyling|performance|musical|play|video|game|program|"
    r"directing|writing|ensemble)(?: by an (?:actor|actress))?"
    rf"(?: in an? (?:{_CATEGORY_STYLE} )*(?:drama|comedy|musical|role|series|film|picture|play))?"
    rf"|{_AWARD_KIND})$"
)
# "Best Picture" is won by a film. A person who shares its name is someone else.
_WORK_TITLE_RE = re.compile(
    r"\b(?:picture|films?|movies?|albums?|songs?|records?|books?|novels?|plays?|musicals?|series|"
    r"shows?|screenplays?|scores?|games?|features?|shorts?|documentar(?:y|ies)|soundtracks?|videos?|"
    r"podcasts?|cars?|products?|compan(?:y|ies)|startups?|horses?|dogs?|puppets?)\b"
    r"|^(?:best|outstanding)\b|\bof the year\b"
)
_PERSON_TITLE_RE = re.compile(
    r"\b(?:actors?|actress|directors?|artists?|performers?|performance|hosts?|authors?|writers?|"
    r"players?|persons?|man|woman|singers?|songwriters?|producers?|composers?|designers?|coach|"
    r"manager|rookie|newcomer|freshman|entertainer|driver|rider|golfer|athlete|defender|goalkeeper|"
    r"golden (?:boot|glove|ball)|mvp)\b"
)
_NATIONS_CONTEST_RE = re.compile(
    r"\b(?:world cup|nations|euro|eurovision|song contest|copa)\b"
)
_WORKS = frozenset("film movie song album show".split())
_PEOPLE = frozenset(
    "player driver rider golfer athlete contestant artist actor actress director horse".split()
)
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_UNITS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_NUMBER_WORDS = (
    {word: n for n, word in enumerate(_UNITS)}
    | {word: 10 * n for n, word in enumerate(_TENS, 2)}
    | {word + "th": n for n, word in enumerate(_UNITS)}
    | {word[:-1] + "ieth": 10 * n for n, word in enumerate(_TENS, 2)}
    | {
        "first": 1,
        "second": 2,
        "third": 3,
        "fifth": 5,
        "eighth": 8,
        "ninth": 9,
        "twelfth": 12,
    }
    | {"dozen": 12, "thirds": 67, "quarters": 75, "hundred": 100}
)
_NUMBER_WORD = f"(?:{'|'.join(_UNITS[:13])})"
_TITLE_JARGON_RE = re.compile(
    r"\b(?:odds|futures?|outrights?|bet(?:s|ting|tors?|ted|slips?)?|wager(?:s|ed|ing)?|"
    r"handicap(?:s|ped|ping|per)?|each[\s-]way|e/w|o/u|payouts?|punt(?:s|ers?|ing)?|ante-?post|"
    r"over[\s/-]+under|probabilit(?:y|ies)|yes(?:\s*/\s*no)?|money\s?lines?|ml|ats|sgp|"
    r"parlay(?:s|ed)?|spreads?|props?|juice|vig(?:orish)?|implied|markets?|contracts?|"
    r"trad(?:e[sd]?|ers?|ing)|liquidity|order\s?book|payoffs?|settle(?:s|d|ment)?|tipsters?|"
    r"accumulators?|acca|teasers?|bankroll|sharps?|picks?|locks?|long\s?shots?|cash\s?out|lines?|"
    r"fav(?:e|es|s|ou?rites?)?|dark horses?|chalk|dead heat|double chance|trifecta|exacta|quinella|"
    r"tricast|forecast(?:s|ed)?|hedg(?:e|es|ing)|arb(?:s|itrage)?|consensus|boost(?:ed|s)?|"
    r"book(?:ies?|makers?)|sportsbooks?|evens|evs|resol(?:ves?|ution)|expiry|exchange|volume|"
    r"open interest|in-?play|value play)\b|\((?:yes|no)\)"
)
# Checked in order. The first hit names the refusal.
_NOT_ONE_WIN_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("head_to_head_title", re.compile(r"\bversus\b|\bvs\b|\sv\.?\s|\bagainst\b|\s@\s")),
    (
        "not_a_win_title",
        re.compile(
            r"\b(?:(?:last|second|third|fourth)[\s-]+place|worst|bottom|eliminat\w*|fired|sacked|"
            r"wooden spoon|runners?-?\s?up|losing|losers?|fewest|lowest|bust)\b"
        ),
    ),
    (
        "multi_winner_market",
        re.compile(
            r"\b(?:finalists?|(?:semi|quarter)-?\s?final(?:s|ists?)?|qualif\w*|relegat\w*|"
            r"promot(?:ed|ion)|clinch\w*|reach(?:es|ed|ing)?|advanc(?:e|es|ing)|"
            r"mak(?:e|es|ing) (?:the|it)|wild-? ?cards?|winners|co-?champions?|"
            r"champions(?! (?:league|cup|trophy|tour|classic|series|bowl))|"
            r"medal(?:s|ists?|lists?)|podium|nominees?|nominat\w*|(?:short|long)-?\s?list\w*|"
            r"participants?|entrants|appearances?|match-?\s?ups?|top[\s-]+(?:\d+|two|three|four|five|"
            r"six|eight|ten|half|flight)|last (?:four|eight|sixteen|16)|"
            r"play-?\s?offs? (?:berths?|spots?|teams?|field|seeds?|games?)|any|each|every|either|both|"
            r"all (?:of|the)|at least|or more|multiple|teams|players(?! championship)|clubs|countries|"
            r"companies|(?:and|or) the|team of the|weekly|monthly|daily|of the (?:month|week|day)|"
            r"nobel|peace prize|prize (?:in|for)|physics|physiology|chemistry|medicine|economics|"
            r"bravery|scholarships?|fellowships?|lifetime achievement|gold glove|silver slugger|regionals?|"
            r"(?:heat|round|week|matchday|stage|leg|session)s?)\b"
            r"|(?<!gold )\bmedal\b|\bgames gold medal$|\b(?:wins?|winner of) an? |^an? "
        ),
    ),
    (
        "superlative_or_state_title",
        re.compile(
            r"^(?:(?:largest|biggest|smallest|highest|hottest|coldest|fastest|richest|next|first|last|"
            r"more|current|only|another)\b|most (?!valuable player|improved player))"
            rf"|\bend of\b|\byear[\s-]end\b|\b(?:on|by|before|after|until|through) {_MONTH}\b"
            r"|\b(?:this|these|that|their|his|her|its|today|tonight|tomorrow|yesterday|"
            r"(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b"
            r"|\b(?:\w+weight|undisputed|interim|unified|reigning|defending)\b"
        ),
    ),
    (
        "measure_or_count_title",
        re.compile(
            r"^(?:number|margin|total|length|duration|attendance|score|final score|date|time|location|"
            r"host|site|venue|referee|captain|sponsor|winning \w+)\s+(?:of|for|in|at)\b"
            r"|\bhow (?:many|much|high|low|long)\b"
            r"|\b(?:index|nasdaq|dow jones|fortune 500|s&p|ftse|nikkei|russell)\b"
        ),
    ),
    (
        "interrogative_title",
        re.compile(
            r"^(?:will|would|could|should|can|do|does|did|is|are|was|were|has|have|had|who|what|when|"
            r"where|why|how|which)\b|\?"
        ),
    ),
)
_LEXICAL_NUMBER_RE = re.compile(
    r"\b(?:formula|ligue|f)\s+([1-3])\b(?!\.)|\bbig\s+(10|12)\b|\bpac[\s-](12)\b|"
    r"\bseason\s+(\d{1,2})\b|\b[a-z]{3,}\s+([1-9][05]0|1000)\b"
)
_ROMAN_RE = re.compile(r"\b(?=[IVXLC]{2})(?:C|XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})\b")
# Letters that Unicode does not decompose, and the marks people type for one another.
_LETTER_FOLD = str.maketrans(
    {"ø": "o", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "æ": "ae", "œ": "oe"}
    | dict.fromkeys("‐‑‒–—−", "-")
    | dict.fromkeys("’‘ʻʼ", "'")
)
_NAME_SUFFIXES = {
    **{word: "fc" for word in ("fc", "cf", "sc", "afc")},
    **{
        "jr": "jr",
        "junior": "jr",
        "sr": "sr",
        "senior": "sr",
        "ii": "ii",
        "iii": "iii",
        "iv": "iv",
    },
}
_PLAIN_MARKS = frozenset(" .,'’ʻ&:()?!/-‐‑–—0123456789")


def clean_label(value: Any) -> str:
    """Normalize spelling only: composed accents and ordinary spaces. Never drop a character."""
    if not isinstance(value, str):
        return ""
    text = "".join(
        " " if unicodedata.category(c) == "Zs" else c
        for c in unicodedata.normalize("NFC", value)
    )
    return re.sub(" +", " ", text).strip(" ")


def fold_label(value: Any) -> str:
    """Accent-free lower-case view for matching word lists. Never shown and never an identity."""
    text = unicodedata.normalize("NFKD", clean_label(value)).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.translate(_LETTER_FOLD)


def name_parts(value: Any) -> tuple[str, str, str]:
    """Split a name into its core spelling, a suffix such as Jr. or FC, and a note in brackets."""
    # "Miami (OH)" is its own school. "(Eastland)" beside a name is only a note.
    text = re.sub(r"\((?=[A-Z]{2}\)$)|(?<=\([A-Z]{2})\)$", " ", clean_label(value))
    folded = fold_label(text)
    note = re.search(r"\s*\(([^)]*)\)$", folded)
    words = (
        (folded[: note.start()] if note else folded)
        .replace(".", "")
        .replace("-", " ")
        .split()
    )
    suffix = ""
    if len(words) > 1 and words[-1] in _NAME_SUFFIXES:
        suffix = _NAME_SUFFIXES[words.pop()]
    if len(words) > 1 and words[0] in ("fc", "ac", "afc"):
        suffix = words.pop(0)
    core = re.sub(r"[^a-z0-9]", "", "".join(words)) or folded
    return core, suffix, note[1] if note else ""


def may_be_same_name(a: tuple[str, str, str], b: tuple[str, str, str]) -> bool:
    """Whether two split names could be one contender. Use it only to refuse a card.

    Two people can share a name, so this must never join a market row to a fact.
    A different suffix or note on each side means two contenders.
    """
    return a[0] == b[0] and all(x == y or not x or not y for x, y in zip(a[1:], b[1:]))


def is_plain_latin(text: str) -> bool:
    """Refuse hidden characters, symbols and look-alike letters."""
    return all(
        c in _PLAIN_MARKS
        or (
            unicodedata.name(c, "").startswith("LATIN")
            and re.fullmatch("[a-z]+", fold_label(c))
        )
        for c in text
    )


def has_market_jargon(text: Any) -> bool:
    """Betting language, including words broken up with periods or hyphens."""
    folded = fold_label(text)
    joined = re.sub(r"(?<=\w)[-.'](?=\w)", "", folded)
    return any(_TITLE_JARGON_RE.search(view) for view in (folded, joined))


def shown_numbers(text: Any) -> set[int]:
    """Every number a reader could take from a line: digits, words and Roman numerals."""
    folded = fold_label(text)
    found = {int(n) for n in re.findall(r"\d+", folded)}
    for match in _ROMAN_RE.finditer(clean_label(text)):
        values = [{"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}[c] for c in match[0]]
        found.add(sum(-v if v < max(values[i:]) else v for i, v in enumerate(values)))
    if lone := re.search(
        r"\b(?:[Bb]owl|[Ss]eason|[Pp]art) ([VXLC])\b", clean_label(text)
    ):
        found.add({"V": 5, "X": 10, "L": 50, "C": 100}[lone[1]])
    words = re.split(r"[\s-]+", folded)
    for word, following in zip(words, [*words[1:], ""]):
        if word in _NUMBER_WORDS:
            value = _NUMBER_WORDS[word]
            found.add(value)
            if value >= 20 and 0 < _NUMBER_WORDS.get(following, 0) < 10:
                found.add(value + _NUMBER_WORDS[following])
    return found


def _is_season(match: re.Match[str]) -> bool:
    first, last = int(match[1]), match[2]
    return int(last) == first + 1 if len(last) == 4 else int(last) == (first + 1) % 100


def title_numbers(title: str) -> set[str]:
    """Numbers that belong to a contest's name: its year, season or fixed label."""
    folded = fold_label(title)
    found = set(re.findall(r"\b20\d{2}\b", folded))
    found.update(m[2] for m in _SEASON_SPAN_RE.finditer(folded) if _is_season(m))
    found.update(
        n for groups in _LEXICAL_NUMBER_RE.findall(folded) for n in groups if n
    )
    return found


def is_work_title(title: str) -> bool:
    """Whether the winner is a film, album or other work, or could be one."""
    folded = fold_label(title)
    return bool(_WORK_TITLE_RE.search(folded)) and not _PERSON_TITLE_RE.search(folded)


def _is_plain_name(words: Sequence[str], *, alone: bool = False) -> bool:
    """Whether folded words can be a contest's own name. ``alone`` means no event noun follows."""
    if (
        " ".join(words) in _KNOWN_NAMES
        or " ".join(words[:-2]) in _KNOWN_NAMES
        and words[-2] == "season"
    ):
        return True
    if (
        not 1 <= len(words) <= 6
        or words[0] in _JOINERS - {"la", "le", "el"}
        or words[-1] in _JOINERS
    ):
        return False
    banned = _NOT_PART_OF_A_NAME | _NOT_A_CONTEST if alone else _NOT_PART_OF_A_NAME
    for before, word in zip(["", *words], words):
        if word == "of" and before not in _MAY_COME_BEFORE_OF:
            return False
        if word in _JOINERS:
            continue
        if not re.fullmatch(r"[a-z0-9][a-z0-9'.&-]*", word) or banned & {
            word,
            *word.split("-"),
        }:
            return False
    return True


def _is_event(folded: str) -> str | None:
    """Return ``""`` when the words name one contest, else the refusal."""
    if folded in _KNOWN_NAMES:
        return None
    for match in _DIVISION_RE.finditer(folded):
        if not match["before"] or _NOT_A_DIVISION_NAME_RE.match(match["before"]):
            return "multi_winner_market"
    if folded.endswith("gold medal"):
        sport = _MEDAL_RE.search(folded)
        if sport and _is_plain_name(folded[: sport.start()].split()):
            return ""
        return "multi_winner_market"
    if match := _NAMED_FOR_A_PLACE_RE.match(folded):
        return (
            ""
            if _is_plain_name(match["place"].split(), alone=True)
            else "title_not_contest"
        )
    first = _EVENT_RE.search(folded)
    if not first:
        return None
    name, rest = folded[: first.start()].split(), folded[first.end() :]
    known = first[0] in (
        "open",
        "masters",
        "players championship",
        "college football playoff",
    )
    if name[-1:] == ["champions"]:  # "Champions League" is a name, not several winners.
        name, known = name[:-1], True
    if first[0].startswith("title") and name[-1:] not in (
        ["world"],
        ["national"],
        ["championship"],
    ):
        return "title_not_contest"
    place = re.match(r" (?:of|de|du|di) (.+)$", rest)
    if name and not _is_plain_name(name):
        return "title_not_contest"
    if not name and not known:
        return "title_not_contest"
    if place:
        named = _NAMED_FOR_A_PLACE_RE.match(first[0] + rest) and _is_plain_name(
            place[1].split()
        )
        return "" if named else "title_not_contest"
    if not _AFTER_EVENT_RE.fullmatch(rest) or not _MAY_END_RE.search(folded):
        return "title_not_contest"
    return ""


def _name_the_contest(body: str, season: str, role: str) -> tuple[str, bool, str] | str:
    """Return ``(title, takes "the", kind)`` or a refusal for a title without its winner words."""
    lead = f"{season} " if season else ""
    show = re.match(
        rf"^(?P<show>.*?\b{_AWARDS_SHOW})(?:\s*:|\s+[-–—])?\s+(?P<category>.+)$",
        body,
        re.IGNORECASE,
    ) or re.match(
        rf"^(?P<category>.+?)\s+at\s+(?:the\s+)?(?P<show>.*\b{_AWARDS_SHOW})$",
        body,
        re.IGNORECASE,
    )
    if show:
        host = re.sub(rf"\s*\b{_AWARDS_SHOW}$", "", fold_label(show["show"])).split()
        if not _CATEGORY_RE.match(fold_label(show["category"])) or (
            host and not _is_plain_name(host)
        ):
            return "title_not_contest"
        return f"{show['category']} at the {lead}{show['show']}", False, "category"
    if _CATEGORY_RE.match(fold_label(body)) and not fold_label(body).endswith(
        "of the year"
    ):
        return f"{body} {season}".strip(), False, "category"

    parts = _TITLE_SEPARATOR_RE.split(body)
    title = " ".join(parts)
    folded = fold_label(title)
    if award := _LEAGUE_AWARD_RE.match(folded):
        of = award["of"]
        if of and not (_is_event(of) == "" or _is_plain_name(of.split())):
            return "title_not_contest"
        named_prize = re.match(r"golden|ballon|cy |heisman", award["award"])
        return lead + title, bool(season or named_prize), "award"
    # "Halftime Performer - Harbor Bowl" is about the performer, not the bowl.
    if len(parts) > 1 and not (
        _EVENT_RE.search(fold_label(parts[0]))
        or re.fullmatch(r"[A-Z]{2,5}", parts[0])
        or (role and re.fullmatch(r"season \d{1,2}", fold_label(parts[1])))
    ):
        return "title_not_contest"

    if half := re.match(
        r"^(?P<x>.+?)\s+(?P<who>men['’]s|women['’]s)$", title, re.IGNORECASE
    ):
        title, folded = half["x"], fold_label(half["x"])
        if re.search(r"\b(?:wo)?men's\b", folded):
            return "title_not_contest"
        lead += half["who"].casefold() + " "
    refusal = _is_event(folded)
    if refusal is None and role:
        named = re.search(r"[A-Z][A-Za-z]*[a-z]{2}|\b[A-Z]{2,5}\b", title)
        if not named or not _is_plain_name(folded.split(), alone=True):
            return "title_not_contest"
        if role == "champion":
            return f"{lead}{title} Championship", True, "event"
        fixed = (
            re.search(rf"\b(?:{_COMPASS}|\d{{3,4}})$", folded) or folded[0].isdigit()
        )
        return lead + title, bool(lead or fixed), "event"
    if refusal != "":
        return refusal or "title_not_contest"
    if not role and (
        folded.endswith(("playoffs", "regular season"))
        or (not season and _NEEDS_A_WINNER_OR_YEAR_RE.search(folded))
    ):
        return "title_not_contest"
    if role == "champion" and folded.endswith(("league", "season")):
        title += " Championship"
    return lead + title, True, "event"


def _asks_for_that_winner(noun: str, title: str, kind: str) -> bool:
    """ "Which country will win the Open?" is about a passport. Keep the noun or refuse."""
    folded, work = fold_label(title), is_work_title(title)
    if noun in ("team", "club"):
        return kind == "event"
    if noun in _PEOPLE:
        return not work
    if noun in _WORKS:
        return (kind != "event" and work) or bool(re.search(rf"\b{noun}\b", folded))
    return noun in ("country", "nation") and bool(_NATIONS_CONTEST_RE.search(folded))


def contest_title(name: Any) -> tuple[str | None, str | None, str | None]:
    """Return ``(title, "the title", None)`` or ``(None, None, reason)``. Fails closed."""

    def refuse(reason: str) -> tuple[None, None, str]:
        return None, None, reason

    raw = clean_label(name)
    if not raw or not is_plain_latin(raw):
        return refuse("unsafe_title")
    if any(not _is_season(m) for m in _SEASON_SPAN_RE.finditer(raw)):
        return refuse("unsafe_title")
    body = _SEASON_SPAN_RE.sub(lambda m: f"{m[1]}-{m[2][-2:]}", raw)
    role, noun, part, seasons = "", "", "", []
    for pattern in _WINNER_PHRASE_RES:
        if match := pattern.match(body):
            found = match.groupdict()
            body, role = found["x"], (found.get("role") or "winner").casefold()
            noun = (found.get("noun") or "").casefold()
            part = (found.get("part") or "").casefold()
            seasons = [s for s in map(found.get, ("before", "early", "after")) if s]
            break
    seasons += re.findall(rf"\b{_SEASON}\b", body)
    # A year in the middle is only a season after the event: "Harbor 2050 Prize" is a name.
    inside = re.search(rf"^(?P<x>.*[^\s:–—-])\s+\(?{_SEASON}\)?\s+[^\s:–—-]", body)
    if inside and not re.search(
        rf"\b(?:the|{_EVENT}|{_AWARDS_SHOW})$", fold_label(inside["x"])
    ):
        return refuse("unsafe_title")
    body = _SEASON_TOKEN_RE.sub("", f" {body}").strip()
    said_the = bool(re.match(r"the\s", body, re.IGNORECASE))
    body = re.sub(r"^the\s+", "", body, flags=re.IGNORECASE)
    folded = fold_label(body)
    # Betting words are refused wherever they were, even in a part that was dropped.
    if has_market_jargon(raw):
        return refuse("betting_jargon_title")
    for reason, pattern in _NOT_ONE_WIN_RES:
        if pattern.search(folded):
            return refuse(reason)
    if len(seasons) > 1 or set(_STANDALONE_NUMBER_RE.findall(folded)) - title_numbers(
        body
    ):
        return refuse("unsafe_title")
    if not body or (part and not _WHOLE_CONTEST_RES[part].search(folded)):
        return refuse("title_not_contest")
    read = _name_the_contest(body, seasons[0] if seasons else "", role)
    if isinstance(read, str):
        return refuse(read)
    title, takes_the, kind = read
    # "Harbordon again" and "two Harbor Cups" say more than a contest's name.
    if (
        kind == "event"
        and fold_label(body) not in _KNOWN_NAMES
        and any(
            w not in _JOINERS and not re.fullmatch(_AFTER_EVENT, w)
            for w in map(fold_label, _SMALL_TITLE_WORD_RE.findall(title))
        )
    ):
        return refuse("title_not_contest")
    takes_the |= said_the and kind == "event"  # "The Voice" keeps its article.
    if noun and not _asks_for_that_winner(noun, title, kind):
        return refuse("title_not_contest")
    return title, f"the {title}" if takes_the else title, None


_CONTENDER_NOUN = (
    r"(?:player|option|candidate|contestant|entrant|outcome|choice|answer|person|nominee|horse|team|"
    r"film|movie|song|album|show|club|driver|rider|golfer|athlete|actor|actress|director|artist|"
    r"country|nation|company|city|state|entry|name|competitor|opponent)"
)
_CATCHALL_LABEL_RE = re.compile(
    r"^(?:(?:(?:any|an|all|the|every) )?(?:others?|rest|remaining|field)\b.*|"
    r"(?:any|anyone|anybody|someone|somebody|everyone|everybody|another|different|not|non)\b.*|"
    r"(?:un)?listed\b.*|.*\bnot listed|(?:unknown|unnamed|unseeded|misc)\b.*|n/a|tb[acd]|"
    r".*\bto be (?:named|announced|determined|decided|confirmed)|write-?ins?\b.*|independent|amateur|"
    rf"(?:an?|some|mystery) (?:.* )?(?:{_CONTENDER_NOUN}|rookie|amateur|newcomer)|"
    r"(?:\S+ )?(?:player|contestant|candidate|entrant|nominee|competitor|golfer|athlete))$"
)
_NO_WINNER_LABEL_RE = re.compile(
    r"^(?:none|no one|noone|nobody|neither|both|never|won't|will not)\b|^not (?!listed\b)|"
    rf"^no \w+$|^no (?:.* )?(?:{_EVENT}|winner|champion|recipient|result|event|season|title holder)\b|"
    r"\b(?:do|does|did|is|was|has|have)(?:n't| not)\b|\bnot (?:completed|finished|given|awarded|held|played)\b|"
    r"\b(?:annulled|voided|suspended|deferred|discontinued|inconclusive|walkover)\b|\bcalled off\b|"
    r"\brained out\b|\b(?:joint|equal|tied) first\b|^(?:joint|shared|two|multiple) \w+$|"
    r"\bun(?:resolved|settled|decided|determined)\b|^(?:(?:the|a|it's a|(?:it )?ends in a) )?(?:tie|draw|tied|drawn)\b|"
    r"\b(?:two|three|\d)[ -]way tie\b|\bcancel|\bvaca(?:nt|ted)\b|\bpostponed\b|\babandoned\b|\bwithheld\b|"
    r"\bdead heat\b|\bstalemate\b|\babstain\b|"
    r"\b(?:co[ -]?|joint |multiple |shared )(?:winners?|champions?)\b|^(?:shared|void|washout|"
    r"deadlock|hung|multiple|several|unawarded|forfeit|refund|push|lockout|strike|incomplete|null)$|"
    r"^ends early$"
)
_SLOT_LABEL_RE = re.compile(
    rf"^{_CONTENDER_NOUN} (?:#?\d{{1,3}}|[a-z]|{_NUMBER_WORD}|alpha|beta)$|"
    r"^(?:group [a-z] )?winner\b|^(?:qualifier|(?:top )?seed|wild ?card|lucky loser)\b|^bye$"
)
_ONE_WORD_NAME_RE = re.compile(
    rf"^(?:{_MONTH}|{_NUMBER_WORD}|up|down|never|pause|\d{{4}})$"
)
_RANGE_LABEL_RE = re.compile(
    rf"^(?:yes|no|up|down|higher|lower|same|unchanged|over|under|cut|hold|hike|pause|no change|never|"
    rf"{_NUMBER_WORD}|{_MONTH}|q[1-4]|h[12])(?: 20\d{{2}})?$|"
    rf"\d[\w.,%]*\s*(?:-|to)\s*[$£€]?\d|\b{_NUMBER_WORD} (?:to|or) {_NUMBER_WORD}\b|"
    r"\bor (?:more|fewer|less|later|earlier|above|below|higher|lower)\b|"
    r"^(?:above|below|over|under|at least|at most|more than|less than|fewer than|before|after|by|"
    rf"between|exactly)\s+(?:[$£€]?\d|{_NUMBER_WORD}\b|{_MONTH}\b|the end\b|q[1-4]\b)|"
    r"^\d+(?:st|nd|rd|th)\b|^[$£€]?\d[\d,.]*\s*(?:[kmbt]|bn|bps|thousand|million|billion|trillion)?\+?$|"
    r"\b\d+\s*bps\b|°"
)
# A result, a role or a tip written beside a name.
_STATUS_LABEL_RE = re.compile(
    r"\b(?:out|injured|withdrawn|withdrew|wd|eliminated|won|wins?|winner|winning|lost|loses|losing|"
    r"leads?|leading|leader|incumbent|defending|reigning|champions?|runner-?up|scratched|retire[sd]|"
    r"has|dnf|dns|dq|doubtful|suspended|disqualified|qualified|beats?|\d+(?:st|nd|rd|th)|by (?:ko|tko|decision|submission)|in (?:four|five|six|seven)|even|outsider)\b|\bno$|(?<!\w)[-+]\d"
)
# "Ari Vale clinches": a small word after a name is news, except the ones names use.
_SMALL_WORD_AFTER_A_NAME_RE = re.compile(
    r"(?<=[A-Za-z.] )(?!(?:of|the|a|an|in|on|to|for|at|by|with|from|as|de|da|do|das|dos|del|della|des|"
    r"di|du|e|y|i|la|le|les|las|los|el|al|bin|ibn|bint|ben|van|von|der|den|ter|ten|zu|af|av)\b)"
    r"[a-z]+\b|\b(?:MC|CUT|T\d{1,2})$"
)
_NAME_MARKS_RE = re.compile(r"[^,:()?/&–—]+")


def outcome_label_class(name: Any) -> str:
    """Classify a row that is not one named contender. ``""`` means it reads as a name.

    ``catchall`` and ``no_winner`` rows keep their share of the field but are
    never written into a card. The other classes are not contenders at all.
    """
    clean, folded = clean_label(name), fold_label(name)
    if _NO_WINNER_LABEL_RE.search(folded.replace("-", " ")) and not is_one_word_name(
        clean
    ):
        return "no_winner"
    if is_placeholder_outcome_name(clean) or _SLOT_LABEL_RE.match(folded):
        return "placeholder"
    if is_field_outcome(clean) or _CATCHALL_LABEL_RE.match(folded):
        return "catchall"
    if re.search(r"\bversus\b|\bvs\b|\sv\.?\s|\s@\s", folded):
        return "matchup"
    if (
        _RANGE_LABEL_RE.search(folded)
        or parse_cumulative_leg(clean, dates=True) is not None
    ):
        return "range"
    return ""


def is_one_word_name(name: Any) -> bool:
    """A lone "April" or "Seven" among names is a contestant or a film, not a range."""
    return bool(_ONE_WORD_NAME_RE.match(fold_label(name)))


def is_printable_name(name: str) -> bool:
    """Whether a name can stand inside a sentence without adding a claim of its own."""
    return bool(
        not outcome_label_class(name)
        and is_plain_latin(name)
        and _NAME_MARKS_RE.fullmatch(name)
        and not re.search(r"\b(?:and|or)\b|\s-\s", fold_label(name))
        and not _STATUS_LABEL_RE.search(fold_label(name))
        and not _SMALL_WORD_AFTER_A_NAME_RE.search(name)
        and not has_market_jargon(name)
    )
