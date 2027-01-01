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
from typing import Any, Callable, Collection, Mapping, Optional, Sequence

from app.utils.guess_rodeo_rules import (
    _COPY_BAN_PATTERNS,
    _VENUE_PATTERNS,
    is_dealable,
)
from app.utils.ladder_monotonicity import cumulative_outcome_ladder
from app.utils.outcome_display import (
    _FIELD_OUTCOME_RE,
    _FIELD_SUM_MAX,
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


def propose_contest_specs(
    market: Any, phrase: str, *, unnameable: Collection[int] = ()
) -> list[DerivedRodeoCardSpec]:
    """Single-market cards whose sentence settles exactly as the source market does.

    ``phrase`` completes "wins ..." and carries its own article. The arithmetic is the
    same as :func:`propose_derived_market_rodeo_specs`; only the sentences differ:

    - *everyone but the favourite* is "X will not win ...". "Someone other than X wins"
      is false when nobody wins, and wrong English for a film or a country. "Will" reads
      the same for one player and for a plural team name.
    - *one of two* is "If A or B wins ..., it is A". The number is A's share given that
      one of them wins. Who "finishes ahead" is a different event in a table or a draw.
    - *named outcomes* is "B, C, or D will win ...".

    An option in ``unnameable`` still counts in the arithmetic. No card names it.
    """
    specs: list[DerivedRodeoCardSpec] = []
    priced = [
        o
        for o in _get(market, "outcomes") or ()
        if not _outcome_is_no_bid(o) and _outcome_rp(o) is not None
    ]
    priced.sort(key=lambda o: (-int(_outcome_rp(o) or 0), -float(_outcome_prob(o) or 0.0), int(_get(o, "id"))))
    names = {int(_get(o, "id")): str(_get(o, "name") or "").strip() for o in priced}

    def nameable(ids: Sequence[int], *, listed: bool = False) -> bool:
        # "A or B" as one option's own name cannot sit in an "A or B" sentence, nor a
        # name with a comma in a list.
        return all(
            names[i]
            and i not in unnameable
            and not re.search(r"\bor\b|/", names[i], re.I)
            and not (listed and "," in names[i])
            for i in ids
        )

    def add(kind: str, formula: dict[str, Any], prompt: str, sub: str, answer: int) -> None:
        specs.append(DerivedRodeoCardSpec(kind, formula, prompt, sub, answer))

    try:
        answer, favorite, _ = compute_everyone_but_favorite(market)
        if nameable([favorite]):
            add(
                "everyone_but_favorite",
                {"favorite_outcome_id": favorite},
                f"{names[favorite]} will not win {phrase}",
                "Any other result counts.",
                answer,
            )
    except CardEligibilityError:
        pass  # this kind only; the others have their own arithmetic
    order = [int(_get(o, "id")) for o in priced]
    raw = {int(_get(o, "id")): _outcome_prob(o) for o in priced}
    # A pair or a set chosen by price is only well defined where the prices differ.
    if len(order) >= 2 and raw[order[0]] != raw[order[1]] and nameable(order[:2]):
        a, b = order[:2]
        if len(order) == 2 or raw[b] != raw[order[2]]:
            try:
                add(
                    "one_of_two",
                    {"outcome_a_id": a, "outcome_b_id": b},
                    f"If {names[a]} or {names[b]} wins {phrase}, it is {names[a]}",
                    "This is only about those two.",
                    compute_one_of_two(market, a, b),
                )
            except CardEligibilityError:
                pass  # this kind only
    if len(order) >= 4 and nameable(order[1:4], listed=True):
        b, c, d = order[1:4]
        try:
            add(
                "sum_of_named_outcomes",
                {"outcome_ids": [b, c, d]},
                f"{names[b]}, {names[c]}, or {names[d]} will win {phrase}",
                "Any one of the three counts.",
                compute_sum_of_named(market, [b, c, d]),
            )
        except CardEligibilityError:
            pass  # this kind only
    return specs


def propose_derived_market_rodeo_specs(
    market: Any,
    *,
    fact_resolver: Optional[Callable[[Any, str], Optional[str]]] = None,
    verified_facts_snapshot: Optional[Mapping[int, Mapping[str, Any]]] = None,
    group_fact_targets: Sequence[tuple[str, str, str]] = (),
) -> list[DerivedRodeoCardSpec]:
    """Deterministically propose validated derived Rodeo card specs for one market.

    Returns specs for ``everyone_but_favorite``, ``sum_of_named_outcomes``,
    ``one_of_two``, and (when ``fact_resolver`` and ``group_fact_targets`` are
    provided) ``group_by_fact`` — each passing ``context_line_faults`` and
    copy-ban/spoiler guards.
    """
    specs: list[DerivedRodeoCardSpec] = []
    market_name = str(_get(market, "name") or "").strip().rstrip("?").strip()
    if not market_name:
        return specs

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
        prompt_ebf = f"Someone other than {fav_clean} wins the {market_name}"
        sub_ebf = f"Every other contender in the field besides {fav_clean}."
        ebf_allowed = tuple(
            t
            for t in _extract_context_numbers(fav_clean)[1]
            if not t.isdigit() or int(t) not in {ans_ebf, *fav_pcts}
        )
        if (
            fav_clean
            and len(prompt_ebf) <= 120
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
                and len(prompt_oot) <= 120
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
            prompt_sum = f"{joined} wins the {market_name}"
            sub_sum = f"Any of {joined} in {market_name}."
            sum_allowed = tuple(
                t
                for t in _extract_context_numbers(f"{joined} {market_name}")[1]
                if not t.isdigit() or int(t) not in {ans_sum, *subset_pcts}
            )
            if (
                all(subset_names)
                and len(prompt_sum) <= 120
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
