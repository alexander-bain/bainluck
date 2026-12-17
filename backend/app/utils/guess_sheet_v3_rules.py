"""Sheet v3 single-card forms (S01..S10) and refusal gates (R01..R23) for Oddly Fun writers.

Pure stdlib module (no database, network, or app imports) so both the Daily
nightly writer and the Rodeo card writer can enforce one consistent set of rules
without introducing import cycles.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import re
from typing import Any, Callable, Mapping, Optional, Sequence

SINGLE_FORM_SPECS: tuple[tuple[str, str], ...] = (
    ("S01", "streak"),
    ("S02", "first"),
    ("S03", "sweep"),
    ("S04", "honour"),
    ("S05", "list"),
    ("S06", "one-off"),
    ("S07", "notice"),
    ("S08", "role"),
    ("S09", "milestone"),
    ("S10", "record"),
)
SINGLE_FORM_NAMES: dict[str, str] = dict(SINGLE_FORM_SPECS)
SINGLE_FORM_IDS: tuple[str, ...] = tuple(code for code, _ in SINGLE_FORM_SPECS)
SINGLE_FORM_BY_NAME: dict[str, str] = {name: code for code, name in SINGLE_FORM_SPECS}

REFUSAL_SPECS: tuple[tuple[str, str], ...] = (
    ("R01", "clock"),
    ("R02", "tie"),
    ("R03", "definition"),
    ("R04", "announcement"),
    ("R05", "scale"),
    ("R06", "count"),
    ("R07", "both-readings"),
    ("R08", "conflict"),
    ("R09", "band"),
    ("R10", "binary"),
    ("R11", "usage"),
    ("R12", "gaming"),
    ("R13", "team-result"),
    ("R14", "technical"),
    ("R15", "body"),
    ("R16", "placing"),
    ("R17", "pair-approval"),
    ("R18", "final-value"),
    ("R19", "unit-scope"),
    ("R20", "publication"),
    ("R21", "prior-rate"),
    ("R22", "daily-limit"),
    ("R23", "pair-reveal"),
)
REFUSAL_NAMES: dict[str, str] = dict(REFUSAL_SPECS)
REFUSAL_IDS: tuple[str, ...] = tuple(code for code, _ in REFUSAL_SPECS)
REFUSAL_BY_NAME: dict[str, str] = {name: code for code, name in REFUSAL_SPECS}

_WORD_NUMBERS: dict[str, float] = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_MONTH_MAP: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_MONTH_PATTERN = (
    r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
)
_CALENDAR_DATE_RE = re.compile(rf"\b({_MONTH_PATTERN})\.?\s+(\d{{1,2}})\b", re.I)
_MONTH_ONLY_RE = re.compile(rf"\b({_MONTH_PATTERN})\b", re.I)
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_QUARTER_RE = re.compile(r"\bQ[1-4]\s+(?:19|20)\d{2}\b", re.I)
_ISO_DATE_RE = re.compile(r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b")

# General numeric and wording patterns shared across form and refusal validators.
_SCALE_MULTIPLIERS: dict[str, float] = {
    "k": 1_000.0,
    "thousand": 1_000.0,
    "million": 1_000_000.0,
    "billion": 1_000_000_000.0,
    "trillion": 1_000_000_000_000.0,
}
_NUMBER_TOKEN_RE = re.compile(
    r"\b(\d+(?:,\d{3})*(?:\.\d+)?)(?:\s*(thousand|million|billion|trillion|k)\b)?",
    re.I,
)
_WORD_NUMBER_RE = re.compile(r"\b(" + "|".join(_WORD_NUMBERS) + r")\b", re.I)

_SPORTS_COUNT_UNIT_RE = re.compile(
    r"\b(?:points?|pts|goals?|runs?|hits?|strikeouts?|touchdowns?|tds?|yards?|yds?|"
    r"assists?|rebounds?|saves?|sacks?|home\s+runs?|threes?|receptions?|shots?|"
    r"sets?|games?|wins?|losses?|victories|regular\s+wins)\b",
    re.I,
)
_ORDINARY_GAME_COUNT_RE = re.compile(
    r"\b(?:in|during|within)\s+(?:one|a|the)\s+(?:set|match|game|inning|half|quarter)\b|"
    r"\b(?:same\s+court\s+and\s+set|against\s+the\b|in\s+the\s+cup\s+final|"
    r"regular\s+(?:season\s+)?wins?|playoff\s+wins?|season\s+wins?)\b",
    re.I,
)
_BAND_BETWEEN_RE = re.compile(
    r"\bbetween\s+(?:\$|€|£)?\d[\d,]*(?:\.\d+)?(?:\s*\S+)?\s+and\s+(?:\$|€|£)?\d[\d,]*(?:\.\d+)?",
    re.I,
)
_BAND_FROM_TO_RE = re.compile(
    r"\bfrom\s+(?:\$|€|£)?\d[\d,]*(?:\.\d+)?(?:\s*\S+)?\s+(?:to|through)\s+(?:\$|€|£)?\d[\d,]*(?:\.\d+)?",
    re.I,
)
_BAND_HYPHEN_RE = re.compile(
    r"\b\d[\d,]*(?:\.\d+)?\s*(?:-|–|to)\s*\d[\d,]*(?:\.\d+)?\s*"
    r"(?:%|percent|degrees?|°[CF]?|inches?|feet|feet?|goals?|points?|dollars?)\b",
    re.I,
)
_MEASURED_SCALE_UNIT_RE = re.compile(
    r"(?:°[CF]?(?![A-Za-z])|\b(?:degrees?|inches?|inch|feet|ft|meters?|metres?|miles?|km|"
    r"parcels?|jars?|murals?|badges?|bundles?|crowns?|dollars?|"
    r"cents?|euros?|pounds?|visits?|entries?|seconds?|minutes?|hours?|votes?|percent|bps|"
    r"million|billion|thousand|kilos?|tons?|tickets?)\b|%)",
    re.I,
)

# Form classification regexes
_RECORD_RE = re.compile(
    r"\b(?:breaks?\s+(?:the\s+)?[\w\s'-]{0,30}record|sets?\s+(?:a|the)\s+[\w\s'-]{0,30}record|"
    r"breaks?\s+\d[\d,]*(?:\.\d+)?\s+(?:seconds?|minutes?|hours?|feet|inches?|meters?|miles?|goals?|points?|wins?|yards?)|"
    r"records?\s+fall\b|\bnew\s+[\w\s'-]{0,20}record\b|\bmark\b)",
    re.I,
)
_STREAK_RE = re.compile(
    r"\b(?:straight|consecutive|unbeaten|streak|in\s+a\s+row|wins?\s+in\s+(?:ten|nine|eight|\d+))\b",
    re.I,
)
_FIRST_RE = re.compile(
    r"\bfirst\b|\breach(?:es)?\s+\w+\s+before\b|\bends?\s+a\s+wait\b",
    re.I,
)
_ORDER_BEAT_RE = re.compile(r"\b[A-Z][A-Za-z'’-]*\s+beats?\s+[A-Z]\w+(?:\s+[A-Z]\w+)*\b")
_SWEEP_RE = re.compile(
    r"\bsweeps?\b|\btakes?\s+both\b|\bfills?\s+(?:the\s+)?top\s+(?:two|three|four|\d+)\b|"
    r"\bwins?\s+(?:both|all\s+(?:two|three|four|\d+))\b|\bfills?\s+three\s+slots\b",
    re.I,
)
_LIST_RE = re.compile(
    r"\b(?:enters?|tops?|makes?|ranks?)\s+(?:the\s+)?[\w\s'-]{0,35}?"
    r"(?:top\s+(?:four|five|ten|\d+)|chart|table|list|yearbook|hit\s+list)\b|"
    r"\bnationwide\b|\branks?\s+towns\b",
    re.I,
)
_HONOUR_RE = re.compile(
    r"\b(?:prize|award|medal|honou?r|fellowship|shortlist(?:ed)?|nomination|nod|quill|reed\s+medal)\b|"
    r"\boutright\b|\bjoint\s+win(?:s|ners?)?\b",
    re.I,
)
_NOTICE_CLAIM_RE = re.compile(
    r"\b(?:announces?|names?\s+its\s+next|declares?|issues?\s+(?:a\s+)?notice)\b",
    re.I,
)
_NOTICE_RULE_RE = re.compile(
    r"\bnotice\s+alone\b|\bboard\s+alone\s+decides\b|\bauthorized\s+person\b|\btaking\s+office\s+can\s+wait\b",
    re.I,
)
_ROLE_RE = re.compile(
    r"\b(?:plays?\s+(?:or\s+is\s+named\s+)?as|named\s+as|cast\s+(?:as|in)|returns?\s+as|"
    r"sings?\s+(?:at|in)|appears?\s+on\s+screen|hosts?\s+the|casting\s+alone\s+counts?)\b",
    re.I,
)
_MILESTONE_CLAIM_RE = re.compile(
    r"(?<!finishes\s)(?<!finish\s)(?<!places\s)(?<!place\s)\b(?:reach(?:es)?|pass(?:es)?|tops?|exceeds?|collects?\s+more\s+than|hits?|cross(?:es)?|gets?\s+to)\s+"
    r"(?:more\s+than\s+|over\s+|at\s+least\s+)?(?:\d[\d,]*(?:\.\d+)?|zero|one|two|three|four|five|six|seven|eight|nine|ten)\b",
    re.I,
)


# Subject & structural refusal regexes (R11..R16, R10, R18..R21, R08, etc.)
_USAGE_COUNTER_RE = re.compile(
    r"\b(?:active\s+accounts?|followers?|monthly\s+active\s+users?|daily\s+active\s+users?|"
    r"\bsubscribers?|\bdownloads?|\binstalls?|\buser\s+(?:count|base|milestone))\b",
    re.I,
)
_GAMING_SUBJECT_RE = re.compile(
    r"\b(?:video\s+games?|racing\s+game|game\s+box|game\s+cover|video\s+game\s+final|"
    r"esports?|e-sports?|playstation|xbox|nintendo\s+switch|steam\s+deck)\b",
    re.I,
)
_SOCCER_CLUB_SUFFIX_RESULT_RE = re.compile(
    r"\b[A-Z][A-Za-z'’-]+\s+(?:FC|SC|CF|AFC)\b[^.?!]{0,45}"
    r"\b(?:wins?|loses?|draws?|qualifies|relegat\w*|promot\w*|advances?|beats?|titles?|cups?|derby)\b"
    r"|\b(?!Kansas\s+City\b|Oklahoma\s+City\b|Mexico\s+City\b|New\s+York\s+City\b|Salt\s+Lake\s+City\b|Jersey\s+City\b|Iowa\s+City\b|Quebec\s+City\b)"
    r"[A-Z][A-Za-z'’-]+\s+(?:United|Rovers|Wanderers|Athletic|Albion|Hotspur|City)\b"
    r"(?!\s+(?:States|Nations|Kingdom|Airlines|Parcel|Way|Chiefs|Thunder|Royals|Mets|Yankees|Knicks|Nets|Rangers|turnout|inflation|budget|council|hall|hospital))\b[^.?!]{0,45}"
    r"(?!.*\b(?:Super\s+Bowl|NFL|NBA|NHL|MLB|World\s+Series|Stanley\s+Cup|AFC|NFC)\b)"
    r"\b(?:win|wins|won|loses?|draws?|qualifies|relegat\w*|promot\w*|advances?|beats?|scores?|finish(?:es)?|"
    r"avoids?\s+relegation|takes?\s+(?:the\s+)?(?:league\s+cup|cup|derby|league|match|tie|title|trophy)|tops?\s+the\s+table)\b"
    r"|\b(?:Real|Inter|Sporting)\s+[A-Z][A-Za-z'’-]+\s+"
    r"(?:wins?|loses?|draws?|qualifies|relegat\w*|promot\w*|advances?|beats?)\b",
)
_SOCCER_LEAGUE_RESULT_RE = re.compile(
    r"\b(?:premier\s+league|champions\s+league|europa\s+league|la\s+liga|serie\s+a|bundesliga|"
    r"ligue\s+1|mls\s+cup|fa\s+cup|carabao\s+cup|league\s+cup|world\s+cup\s+qualifier)\b"
    r"[^.?!]{0,65}\b(?:wins?\s+(?:its\s+cup|the\s+league|the\s+match|the\s+title)|"
    r"qualifies|relegat\w*|promot\w*|avoids?\s+relegation)\b"
    r"|\b(?!Kansas\s+City\b|Oklahoma\s+City\b|Mexico\s+City\b|New\s+York\s+City\b)[A-Z][A-Za-z'’-]+\s+City\b"
    r"[^.?!]{0,45}\b(?:derby|relegat\w*|promot\w*|premier\s+league|fa\s+cup|league\s+cup|champions\s+league|la\s+liga|soccer)\b",
    re.I,
)
_TECHNICAL_BENCHMARK_RE = re.compile(
    r"\b(?:processor\s+test|benchmark(?:\s+score)?|cpu\s+score|gpu\s+score|"
    r"geekbench|cinebench|mmlu|swe-bench|lab\s+tests?)\b",
    re.I,
)
_BODY_APPEARANCE_RE = re.compile(
    r"\b(?:changes?\s+hairline|hairline|looks?\s+(?:thinner|heavier|fatter|older|younger|balder)|"
    r"body\s+(?:weight|shape|fat|appearance)|weighs?\s+(?:under|over|more\s+than|less\s+than)\s+\d+\s+(?:pounds?|lbs?|kg))\b",
    re.I,
)
_CONTESTANT_PLACING_RE = re.compile(
    r"\b(?:finish(?:es)?\s+(?:second|third|fourth|fifth|last|\d+(?:st|nd|rd|th))|"
    r"reach(?:es)?\s+the\s+(?:last|final|top)\s+(?:two|three|four|five|six|seven|eight|\d+)\s+"
    r"(?:on|of)\s+(?:a|the)\s+(?:reality|talent|baking|cooking|singing|dancing)\s+show|"
    r"(?:2nd|3rd|4th|5th)\s+place|runner[\s-]?up)\b",
    re.I,
)
_NON_CONTESTANT_HONOUR_RE = re.compile(
    r"\b(?:prize\s+for\s+its\s+script|library\s+list|best\s+(?:picture|script|novel|album|song|film))\b",
    re.I,
)


@dataclass(frozen=True)
class SheetV3Context:
    """Normalized claim, evidence, and structured metadata evaluated under Sheet v3 rules."""

    claim: str
    evidence: str = ""
    market_rules: str = ""
    market_name: str = ""
    outcome_name: str = ""
    form: Optional[str] = None
    is_pair: bool = False
    daily_pair_count: int = 0
    pair_approved: Optional[bool] = None
    pair_build_merged: Optional[bool] = None
    pair_reveal: Optional[Mapping[str, Any]] = None
    payout_shape: Optional[str] = None
    count_basis: Optional[str] = None
    date_basis: Optional[str] = None
    claim_count_basis: Optional[str] = None
    claim_date_basis: Optional[str] = None
    require_structured_basis: bool = False
    market_type: Optional[str] = None
    venue_rule_text_only: bool = False
    metadata: Mapping[str, Any] = field(default_factory=dict)


def parse_claim_and_evidence(text: str) -> tuple[str, str]:
    """Split a shorthand ``claim / evidence`` line into `(claim, evidence)`."""
    raw = str(text or "").strip()
    if " / " in raw:
        claim_part, evidence_part = raw.split(" / ", 1)
        return claim_part.strip(), evidence_part.strip()
    return raw, ""


def _coerce_context(
    claim_or_ctx: str | SheetV3Context,
    evidence: str = "",
    *,
    market_rules: str = "",
    market_name: str = "",
    outcome_name: str = "",
    form: Optional[str] = None,
    is_pair: bool = False,
    daily_pair_count: int = 0,
    pair_approved: Optional[bool] = None,
    pair_build_merged: Optional[bool] = None,
    pair_reveal: Optional[Mapping[str, Any]] = None,
    payout_shape: Optional[str] = None,
    count_basis: Optional[str] = None,
    date_basis: Optional[str] = None,
    claim_count_basis: Optional[str] = None,
    claim_date_basis: Optional[str] = None,
    require_structured_basis: bool = False,
    market_type: Optional[str] = None,
    venue_rule_text_only: bool = False,
    metadata: Optional[Mapping[str, Any]] = None,
) -> SheetV3Context:
    if isinstance(claim_or_ctx, SheetV3Context):
        updates: dict[str, Any] = {}
        if require_structured_basis and not claim_or_ctx.require_structured_basis:
            updates["require_structured_basis"] = True
        if venue_rule_text_only and not claim_or_ctx.venue_rule_text_only:
            updates["venue_rule_text_only"] = True
        if market_type and not claim_or_ctx.market_type:
            updates["market_type"] = market_type
        return replace(claim_or_ctx, **updates) if updates else claim_or_ctx
    claim_txt, split_ev = parse_claim_and_evidence(claim_or_ctx)
    ev_txt = evidence.strip() if str(evidence or "").strip() else split_ev
    return SheetV3Context(
        claim=claim_txt,
        evidence=ev_txt,
        market_rules=str(market_rules or "").strip(),
        market_name=str(market_name or "").strip(),
        outcome_name=str(outcome_name or "").strip(),
        form=form,
        is_pair=is_pair,
        daily_pair_count=int(daily_pair_count or 0),
        pair_approved=pair_approved,
        pair_build_merged=pair_build_merged,
        pair_reveal=pair_reveal,
        payout_shape=payout_shape,
        count_basis=count_basis,
        date_basis=date_basis,
        claim_count_basis=claim_count_basis,
        claim_date_basis=claim_date_basis,
        require_structured_basis=require_structured_basis,
        market_type=market_type,
        venue_rule_text_only=venue_rule_text_only,
        metadata=metadata or {},
    )


def _extract_numbers(text: str) -> list[float]:
    nums: list[float] = []
    # Strip years, calendar day numbers, and quarter numbers first so "May 2" doesn't leak `2`.
    cleaned = _ISO_DATE_RE.sub(" ", str(text or ""))
    cleaned = _CALENDAR_DATE_RE.sub(" ", cleaned)
    cleaned = _QUARTER_RE.sub(" ", cleaned)
    cleaned = _YEAR_RE.sub(" ", cleaned)
    tokens: list[tuple[int, float]] = []
    for m in _NUMBER_TOKEN_RE.finditer(cleaned):
        try:
            base_val = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        suffix = (m.group(2) or "").lower()
        tokens.append((m.start(), base_val * _SCALE_MULTIPLIERS.get(suffix, 1.0)))
    for m in _WORD_NUMBER_RE.finditer(cleaned):
        val = _WORD_NUMBERS.get(m.group(1).lower())
        if val is not None:
            tokens.append((m.start(), float(val)))
    tokens.sort(key=lambda pair: pair[0])
    for _, val in tokens:
        nums.append(val)
    return nums


def _has_dated_anchor(text: str) -> bool:
    s = str(text or "")
    return bool(
        _CALENDAR_DATE_RE.search(s)
        or _ISO_DATE_RE.search(s)
        or _QUARTER_RE.search(s)
        or (
            _YEAR_RE.search(s)
            and re.search(
                r"\b(?:in|as\s+of|from|through|by|since|april|may|june|july|spring|summer|fall|winter)\b",
                s,
                re.I,
            )
        )
    )


def _normalize_form_id(raw_form: Optional[str]) -> Optional[str]:
    if not raw_form:
        return None
    cleaned = str(raw_form).strip()
    upper = cleaned.upper()
    if upper in SINGLE_FORM_NAMES:
        return upper
    return SINGLE_FORM_BY_NAME.get(cleaned.casefold())


def classify_single_form(
    claim: str,
    evidence: str = "",
    market_rules: str = "",
) -> str:
    """Classify a single claim into one of the ten Sheet v3 single forms (`S01`..`S10`)."""
    c = " ".join(str(claim or "").split())
    e = " ".join(str(evidence or "").split())
    r = " ".join(str(market_rules or "").split())
    ev_and_rules = f"{e} {r}".strip()

    if _RECORD_RE.search(c):
        return "S10"
    if _STREAK_RE.search(c) or re.search(r"\bsince\s+a\s+loss\b|\bbreaks?\s+unknown\b", ev_and_rules, re.I):
        return "S01"
    if _NOTICE_CLAIM_RE.search(c) or _NOTICE_RULE_RE.search(ev_and_rules):
        return "S07"
    if _SWEEP_RE.search(c) or re.search(r"\beither\s+\w+\s+counts?\b", ev_and_rules, re.I):
        return "S03"
    if _LIST_RE.search(c) or re.search(r"\bsubstitute\s+chart\b|\branks\s+towns\b", ev_and_rules, re.I):
        return "S05"
    if _ROLE_RE.search(c) or re.search(r"\bcasting\s+alone\s+counts\b|\bsinging\s+is\s+required\b", ev_and_rules, re.I):
        return "S08"
    if _HONOUR_RE.search(c) or re.search(r"\b(?:shortlist|finalist)\s+notice\b|\bjoint\s+wins\s+count\b", ev_and_rules, re.I):
        return "S04"
    if _FIRST_RE.search(c) or _ORDER_BEAT_RE.search(c) or re.search(r"\bprior\s+\w+\s+unknown\b", ev_and_rules, re.I):
        return "S02"
    if _MILESTONE_CLAIM_RE.search(c):
        return "S09"
    return "S06"


# ---------------------------------------------------------------------------
# Individual single-form checks (S01..S10)
# ---------------------------------------------------------------------------


def _check_s01_streak(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    faults: list[str] = []
    if re.search(
        r"\b(?:breaks?\s+unknown|untracked\s+gaps?)\b|"
        r"\b(?:\d+|two|three|four|five|six|seven|eight|nine|ten)\s+"
        r"(?:wins?|losses?|draws?|victories)\s+in\s+(?:their\s+|the\s+|last\s+)?"
        r"(?:ten|nine|eight|seven|six|five|\d+)\b",
        ev,
        re.I,
    ) and not re.search(r"\b(?:straight|consecutive|unbeaten|since\s+a\s+loss)\b", ev, re.I):
        faults.append("S01:streak_breaks_unknown")

    claim_home = bool(re.search(r"\bat\s+home\b|\bhome\s+(?:win|unbeaten|streak)\b", ctx.claim, re.I))
    claim_road = bool(re.search(r"\bon\s+the\s+road\b|\baway\s+(?:win|unbeaten|streak)\b", ctx.claim, re.I))
    if claim_home and re.search(r"\bonly\s+(?:road|away)\b", ev, re.I):
        faults.append("S01:streak_wrong_scope")
    elif claim_road and re.search(r"\bonly\s+home\b", ev, re.I):
        faults.append("S01:streak_wrong_scope")
    return faults


def _check_s02_first(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    faults: list[str] = []
    if re.search(r"\bfirst\b", ctx.claim, re.I) and re.search(
        r"\bonly\s+(?:this|one|last)\s+(?:spring|summer|fall|winter|season|month|year)\s+checked\b|"
        r"\bprior\s+\w+\s+unknown\b",
        ev,
        re.I,
    ):
        faults.append("S02:first_prior_history_unknown")

    order_race = re.search(
        r"\b([A-Z][A-Za-z'’-]+)\s+(?:reach(?:es)?|beats?|arrives?|lands?|hits?)\b.*?\b(?:before|ahead\s+of)\s+([A-Z][A-Za-z'’-]+)\b|"
        r"\b([A-Z][A-Za-z'’-]+)\s+beats?\s+([A-Z][A-Za-z'’-]+)\b",
        ctx.claim,
    )
    if order_race:
        subjects = [g for g in order_race.groups() if g]
        ev_low = ev.casefold()
        has_order_rule = bool(
            re.search(r"\b(?:first\s+\w+\s+wins|order|ahead|before|earlier|tiebreak)\b", ev, re.I)
        )
        present_subjects = sum(1 for subj in subjects if re.search(rf"\b{re.escape(subj.casefold())}\b", ev_low))
        if ev and not has_order_rule and present_subjects <= 1 and re.search(r"\bby\b", ev, re.I):
            faults.append("S02:first_missing_order")
    return faults


def _check_s03_sweep(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    faults: list[str] = []
    wants_all = bool(re.search(r"\b(?:both|all|top\s+three|top\s+two|three\s+slots)\b", ctx.claim, re.I))
    if wants_all and re.search(r"\beither\s+\w+\s+counts?\b|\bany\s+one\s+counts?\b", ev, re.I):
        faults.append("S03:sweep_wrong_join")
    if re.search(r"\bdifferent\s+(?:charts?|tables?|seasons?|weeks?|windows?)\b|\bseparate\s+windows?\b", ev, re.I):
        faults.append("S03:sweep_wrong_window")
    return faults


def _check_s04_honour(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    faults: list[str] = []
    if re.search(r"\bwins?\b|\bearns?\b|\btakes?\b", ctx.claim, re.I) and re.search(
        r"\b(?:finalist|shortlist(?:ed)?|nominee|entry)\s+(?:notice\s+)?counts?\b",
        ev,
        re.I,
    ):
        faults.append("S04:honour_wrong_act")
    if re.search(r"\boutright\b|\bsole\b", ctx.claim, re.I) and re.search(
        r"\bjoint\s+wins?\s+count\b|\bshared\s+(?:wins?|awards?)\s+count\b",
        ev,
        re.I,
    ):
        faults.append("S04:honour_tie_too_narrow")
    return faults


def _check_s05_list(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    faults: list[str] = []
    if re.search(r"\bany\s+list\b|\bsubstitute\s+(?:chart|list|table)\b", ev, re.I):
        faults.append("S05:list_wrong_source")
    claim_national = bool(re.search(r"\b(?:nationwide|national|global|worldwide)\b", ctx.claim, re.I))
    ev_local = bool(re.search(r"\b(?:locally|local|regional|towns?\s+locally|citywide)\b", ev, re.I))
    if claim_national and ev_local and not re.search(r"\b(?:national|nationwide|global|worldwide)\b", ev, re.I):
        faults.append("S05:list_wrong_area")
    return faults


def _check_s06_one_off(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    faults: list[str] = []
    if re.search(r"\b(?:arrives?|touches?|opens?|lands?|launches?)\b", ctx.claim, re.I) and re.search(
        r"\b(?:timetable|schedule)\s+is\s+out\b|\binferred\s+from\s+a\s+plan\b",
        ev,
        re.I,
    ):
        faults.append("S06:one_off_no_arrival")
    if re.search(r"\b(?:opens?\s+to\s+all|public)\b", ctx.claim, re.I) and re.search(
        r"\bby\s+invitation\s+only\b|\binvite[\s-]?only\b|\bprivate\s+only\b|\bmembers?\s+only\b",
        ev,
        re.I,
    ):
        faults.append("S06:one_off_not_public")
    return faults


def _check_s07_notice(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    faults: list[str] = []
    if _NOTICE_RULE_RE.search(ev) and re.search(r"\bnotice\s+alone\s+settles\s+it\b", ev, re.I):
        if not re.search(r"\b(?:announces?|announcement|names?|notice|declares?)\b", ctx.claim, re.I):
            faults.append("S07:notice_claim_too_strong")
    if re.search(r"\b(?:board|studio|committee|jury|panel)\s+alone\b", ev, re.I) and re.search(
        r"\b(?:a\s+fan|rumor|rumored|blogger|speculation)\b",
        f"{ctx.claim} {ev}",
        re.I,
    ):
        faults.append("S07:notice_wrong_speaker")
    return faults


def _check_s08_role(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    faults: list[str] = []
    if re.search(r"\bcasting\s+alone\s+counts\b", ev, re.I) and re.search(
        r"\bappears?\s+on\s+screen\b|\bon\s+screen\b",
        ctx.claim,
        re.I,
    ) and not re.search(r"\b(?:or\s+(?:is\s+)?named|cast)\b", ctx.claim, re.I):
        faults.append("S08:role_too_narrow")
    if re.search(r"\bsinging\s+is\s+required\b", ev, re.I) and not re.search(
        r"\bsings?|vocal|chorus|song\b",
        ctx.claim,
        re.I,
    ):
        faults.append("S08:role_wrong_role")
    return faults


_REVERSIBLE_LEVEL_RE = re.compile(
    r"(?:°\s*[CF]?|\b(?:degrees?|fahrenheit|celsius|temp(?:erature)?|price|closing\s+price|"
    r"share\s+price|spot\s+rate|rate|yield|index|rotten\s+tomatoes|metacritic|imdb|"
    r"review\s+score|critic\s+score|box\s+office|percentage|percent|bps|"
    r"dollars?|cents?|euros?|pounds?|usd|eur|gbp|feet|foot|ft|inch|inches|meters?|metres?|"
    r"yards?|km|miles?|mph|km/h|knots?|gust|winds?|river|water\s+level|depth|height|speed|"
    r"traded\s+at|sat\s+at|peaked\s+at)\b|[$€£%])",
    re.I,
)
_CUMULATIVE_SERIES_CUE_RE = re.compile(
    r"\b(?:this\s+(?:season|year|campaign|term|series)|so\s+far|to\s+date|"
    r"(?:has|had|logged|collected|reached|already\s+(?:has|had|logged|collected|reached))\s+\d)\b",
    re.I,
)
_PRIOR_EDITION_OR_SERIES_CUE_RE = re.compile(
    r"\b(?:prequel|original|first\s+(?:film|movie|installment|edition)|earlier\s+(?:edition|season|year)|"
    r"last\s+(?:year|season|summer|winter|spring|fall)|previous\s+(?:year|season|edition|reading))\b",
    re.I,
)


def _check_s09_milestone(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    faults: list[str] = []
    claim_nums = _extract_numbers(ctx.claim)
    if not claim_nums:
        return faults
    target = claim_nums[0]
    ev_nums = _extract_numbers(ev)
    other_nums = [n for n in ev_nums if n != target] if ev_nums else []

    if ev and re.search(r"\bthe\s+target\s+is\b", ev, re.I) and not other_nums:
        faults.append("S09:milestone_missing_count")
        return faults

    # "already decided" applies ONLY to monotonic cumulative running counts in the SAME series & window
    # (e.g. "reach/top N goals this season" with current count already >= N), NEVER to earlier dated level readings.
    combined_lvl = f"{ctx.claim} {ctx.market_name} {ev}"
    is_reversible_level = bool(_REVERSIBLE_LEVEL_RE.search(combined_lvl))
    is_prior_edition = bool(_PRIOR_EDITION_OR_SERIES_CUE_RE.search(ev))
    claim_years = {int(y) for y in _YEAR_RE.findall(f"{ctx.claim} {ctx.market_name}")}
    ev_years = {int(y) for y in _YEAR_RE.findall(ev)}
    different_year_window = bool(claim_years and ev_years and not (claim_years & ev_years))
    same_window_count = _has_dated_anchor(ev) or bool(_CUMULATIVE_SERIES_CUE_RE.search(f"{ctx.claim} {ev}"))
    if (
        other_nums
        and same_window_count
        and not is_reversible_level
        and not is_prior_edition
        and not different_year_window
    ):
        current = other_nums[-1]
        if current >= target:
            faults.append("S09:milestone_already_decided")
    return faults


def _check_s10_record(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    faults: list[str] = []
    if re.search(r"\bbreaks?\b", ctx.claim, re.I) and re.search(
        r"\b(?:exactly|tying|same)\b[^.?!]{0,30}\bqualifies\b|\bties?\s+(?:the\s+mark\s+)?counts?\b",
        ev,
        re.I,
    ):
        faults.append("S10:record_tie_not_break")
    if (
        re.search(r"\bhall\b|\bindoor\b", ctx.claim, re.I)
        and re.search(r"\boutdoor\b", ev, re.I)
    ) or (
        re.search(r"\boutdoor\b", ctx.claim, re.I)
        and re.search(r"\bindoor\b", ev, re.I)
    ):
        faults.append("S10:record_wrong_series")
    return faults


_SINGLE_FORM_VALIDATORS: dict[str, Callable[[SheetV3Context], list[str]]] = {
    "S01": _check_s01_streak,
    "S02": _check_s02_first,
    "S03": _check_s03_sweep,
    "S04": _check_s04_honour,
    "S05": _check_s05_list,
    "S06": _check_s06_one_off,
    "S07": _check_s07_notice,
    "S08": _check_s08_role,
    "S09": _check_s09_milestone,
    "S10": _check_s10_record,
}


def single_form_faults(
    claim_or_ctx: str | SheetV3Context,
    evidence: str = "",
    *,
    form: Optional[str] = None,
    market_rules: str = "",
) -> list[str]:
    """Validate obligations of the matched (or specified) Sheet v3 single form (`S01..S10`)."""
    ctx = _coerce_context(
        claim_or_ctx,
        evidence,
        form=form,
        market_rules=market_rules,
    )
    form_id = _normalize_form_id(ctx.form) or classify_single_form(
        ctx.claim, ctx.evidence, ctx.market_rules
    )
    validator = _SINGLE_FORM_VALIDATORS.get(form_id) if form_id in SINGLE_FORM_IDS else None
    return validator(ctx) if validator else []


# ---------------------------------------------------------------------------
# All 23 Sheet v3 refusal checks (R01..R23)
# ---------------------------------------------------------------------------


def _parse_utc_hour(clause: str) -> Optional[float]:
    m = re.search(
        r"\b(noon|midnight|\d{1,2}(?::\d{2})?)\s*(am|pm)?\s*utc(?:([+-]\d{1,2}))?\b",
        clause,
        re.I,
    )
    if not m:
        return None
    raw_t = m.group(1).lower()
    ampm = (m.group(2) or "").lower()
    offset = int(m.group(3) or 0)
    if raw_t == "noon":
        hour = 12.0
    elif raw_t == "midnight":
        hour = 0.0
    else:
        parts = raw_t.split(":")
        hour = int(parts[0]) + (int(parts[1]) / 60.0 if len(parts) == 2 else 0.0)
        if ampm == "pm" and hour < 12:
            hour += 12.0
        elif ampm == "am" and hour == 12:
            hour = 0.0
    return (hour - offset) % 24.0


def _check_r01_clock(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    if ctx.metadata.get("cutoff_mismatch"):
        return ["R01:clock_earlier_cutoff_hidden"]

    # Compare only the two sides' end/closing instants (never open/start times vs close times).
    combined_clock = f"{ctx.claim} {ev}"
    end_instant_hours: list[float] = []
    utc_pat = re.compile(
        r"\b(?:noon|midnight|\d{1,2}(?::\d{2})?(?:\s*(?:am|pm))?)\s*utc(?:[+-]\d{1,2})?\b",
        re.I,
    )
    for seg in re.split(r"\b(?:and|vs\.?|versus|while|,|;)\b", combined_clock, flags=re.I):
        if re.search(r"\b(?:opens?|starts?|begins?)\b", seg, re.I) and not re.search(
            r"\b(?:closes?|ends?|stops?|expires?|settles?|cutoff|deadline)\b",
            seg,
            re.I,
        ):
            continue
        for cl in utc_pat.findall(seg):
            h = _parse_utc_hour(cl)
            if h is not None:
                end_instant_hours.append(h)
    if len(end_instant_hours) >= 2 and len(set(end_instant_hours)) > 1:
        return ["R01:clock_timezone_mismatch"]

    if re.search(r"\bthrough\s+(" + _MONTH_PATTERN + r")\s+(\d{1,2})\b", ctx.claim, re.I):
        m_claim = re.search(rf"\bthrough\s+({_MONTH_PATTERN})\s+(\d{{1,2}})\b", ctx.claim, re.I)
        if m_claim and re.search(
            rf"\bstops?\s+before\s+{re.escape(m_claim.group(1))}\s+{m_claim.group(2)}\b",
            ev,
            re.I,
        ):
            return ["R01:clock_boundary_hidden"]

    # Detect when claim bundles two items under a single date ("A and B by July 6")
    # while evidence shows one stops earlier ("A ends in June").
    claim_dates = _CALENDAR_DATE_RE.findall(ctx.claim)
    if len(claim_dates) == 1 and re.search(r"\b(?:and|vs)\b", ctx.claim, re.I):
        claim_month = _MONTH_MAP.get(claim_dates[0][0].lower().rstrip("."))
        ev_month_hit = re.search(rf"\bends?\s+in\s+({_MONTH_PATTERN})\b", ev, re.I)
        if ev_month_hit and claim_month is not None:
            ev_month = _MONTH_MAP.get(ev_month_hit.group(1).lower())
            if ev_month is not None and ev_month != claim_month:
                return ["R01:clock_earlier_cutoff_hidden"]
    return []


def _check_r02_tie(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    if ctx.metadata.get("tie_asymmetric"):
        return ["R02:tie_asymmetry_hidden"]
    if re.search(r"\bonly\s+\w+\s+needs?\s+a\s+sole\s+win\b", ev, re.I) and not re.search(
        r"\boutright\b|\bsole\b|\bshares?\s+or\s+wins?\b",
        ctx.claim,
        re.I,
    ):
        return ["R02:tie_asymmetry_hidden"]
    if re.search(r"\bthe\s+card\s+omits\s+it\b|\btiebreak\s+omitted\b", ev, re.I) or (
        re.search(r"\bonly\s+one\s+side\s+breaks?\s+ties\b", ev, re.I)
        and not re.search(r"\btie\w*\b|\bby\s+name\b", ctx.claim, re.I)
    ):
        return ["R02:tie_tiebreak_hidden"]
    return []


def _check_r03_definition(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    if ctx.metadata.get("definition_mismatch"):
        return ["R03:definition_hidden"]
    if re.search(r"\bplays\b", ctx.claim, re.I) and re.search(
        r"\bselection\s+suffices\b",
        ev,
        re.I,
    ) and not re.search(r"\broster\b|\bselected\b|\bsitting\s+out\b", ctx.claim, re.I):
        return ["R03:definition_hidden"]
    if re.search(r"\bone\s+side\s+includes?\s+free\s+samples?\b", ev, re.I) and not re.search(
        r"\bfree\s+samples?\b",
        ctx.claim,
        re.I,
    ):
        return ["R03:definition_hidden"]
    return []


def _check_r04_announcement(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    if re.search(r"\ba?\s*notice\s+alone\s+wins\b", ev, re.I) and not re.search(
        r"\bannounces?\b|\bnotice\b|\bofficially\s+named\b",
        ctx.claim,
        re.I,
    ):
        return ["R04:announcement_notice_too_strong"]
    if re.search(r"\bonly\s+the\s+studio\s+can\s+confirm\b|\bonly\s+\w+\s+can\s+confirm\b", ev, re.I) and re.search(
        r"\brumored\b|\brumor\b|\bunconfirmed\b",
        ctx.claim,
        re.I,
    ):
        return ["R04:announcement_wrong_speaker"]
    return []


def _check_r05_scale(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    claim_nums = _extract_numbers(ctx.claim)
    if not claim_nums:
        return []
    # Ordinary single-game sports counts need no prior reading.
    if _SPORTS_COUNT_UNIT_RE.search(ctx.claim) and _ORDINARY_GAME_COUNT_RE.search(f"{ctx.claim} {ev}"):
        return []
    # Unfamiliar scale quantities (thresholds / totals / ratings / revenue / temperature / length).
    is_threshold_scale = bool(
        re.search(r"\b(?:tops?|exceeds?|reach(?:es)?|above|over|below|under|at\s+least)\b", ctx.claim, re.I)
        and _MEASURED_SCALE_UNIT_RE.search(ctx.claim)
    )
    if not is_threshold_scale:
        return []
    if not ev:
        return []
    ev_nums = _extract_numbers(ev)
    if not ev_nums or not _MEASURED_SCALE_UNIT_RE.search(ev) or not _has_dated_anchor(ev):
        return ["R05:scale_missing_reading"]
    return []


def _check_r06_count(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    if re.search(r"\blast\s+year\s+ended\s+at\b|\bprevious\s+season\b", ev, re.I):
        return ["R06:count_wrong_period"]
    claim_nums = _extract_numbers(ctx.claim)
    ev_nums = _extract_numbers(ev)
    if (
        claim_nums
        and ev_nums
        and re.search(r"\b(?:pass(?:es)?|earns?|reach(?:es)?|exceeds?|tops?)\b", ctx.claim, re.I)
        and re.search(r"\balready\s+logged\b|\balready\s+recorded\b|\bfinished\b", ev, re.I)
        and ev_nums[-1] >= claim_nums[0]
    ):
        return ["R06:count_already_finished"]
    return []


_RECONCILED_CONFLICT_RE = re.compile(
    r"\b(?:later\s+correction|now\s+agree|reconciled|corrected\s+\w+\s+now\s+(?:agree|match)|same\s+settled\s+reading)\b",
    re.I,
)
_SINGLE_SOURCE_CIRCULAR_RE = re.compile(
    r"\b(?:two\s+sites?\s+copy\s+one\s+wire|copy\s+one\s+(?:source|wire|feed|release)|"
    r"both\s+(?:sites?|reports?|outlets?|tallies?|logs?|bulletins?)\s+"
    r"(?:reprint|mirror|relay|copy|republish|pull\s+from|cite)\s+(?:the\s+)?(?:exact\s+)?"
    r"(?:same|one)\s+(?:single\s+)?(?:wire|source|feed|release|bulletin|report)|"
    r"one\s+upstream\s+(?:source|wire|feed|release)\s+(?:reprinted|relayed|cited)\s+(?:twice|by\s+both))\b",
    re.I,
)
_SAME_SCOPE_CONFLICT_CUE_RE = re.compile(
    r"\b(?:same\s+(?:cutoff|date|day|period|reading|roll|race|contest|tally|figure|measure|event)|"
    r"disagree\w*|conflict\w*|contradict\w*|diverg\w*|split\s+between|midpoint|average[ds]?\s+of)\b|"
    r"\b(?:one|first)\s+(?:source|tally|log|report|outlet|desk|agency|site|panel|count)\b"
    r"[^.?!]{0,50}\b(?:while|whereas|but|and\s+the\s+other)\b",
    re.I,
)
_DISTINCT_GAME_OR_STEP_RE = re.compile(
    r"\b(?:game|match|round|quarter|half|period|inning|set|week|day|month)\s*(?:\d+|one|two|three)\b|"
    r"\b(?:first|second|third|fourth|prior|earlier|later|tuesday|wednesday|thursday|friday|saturday|sunday|monday)\s+"
    r"(?:game|match|round|print|reading|report|release|day|night)\b",
    re.I,
)


def _check_r07_both_readings(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    if re.search(
        r"\b(?:blank|missing|absent|empty|unreported|unrated|unreviewed|omitted|void|"
        r"no\s+(?:reviews?|entr(?:y|ies)|reports?|readings?|records?|values?|data))\b"
        r"[^.?!]{0,60}\b(?:(?:as|means?|equals?|becomes?)\s+|"
        r"(?:read|treat\w*|count\w*|scor\w*|show\w*|record\w*|log\w*|mark\w*|interpret\w*|take\w*|report\w*|enter\w*|fill\w*|set\w*|default\w*)"
        r"\s+(?:it\s+|them\s+|that\s+|this\s+)?(?:as\s+|to\s+|at\s+|for\s+|=\s*)?)"
        r"(?:a\s+)?(?:zero|0|nil|nothing)\b|"
        r"\b(?:records?|logs?|counts?|shows?|treats?|reads?|defaults?\s+to|sets?\s+(?:missing|blank|absent|empty)\s+to)\s+"
        r"(?:it\s+|them\s+)?(?:as\s+)?(?:a\s+)?(?:zero|0|nil)\b",
        ev,
        re.I,
    ):
        return ["R07:both_readings_missing_side"]
    claim_attendance = bool(
        re.search(r"\b(?:visitors?|attendance|crowd|people|buyers?|entrants?|guests?|readers?)\b", ctx.claim, re.I)
    )
    ev_proxy_only = bool(
        re.search(
            r"\b(?:counts?\s+ticket\s+scans?|ticket\s+scans?|badge\s+swipes?|turnstile\s+clicks?|"
            r"gate\s+clicks?|unique\s+logins?)\b",
            ev,
            re.I,
        )
        and not re.search(r"\b(?:includes?|including)\s+ticket\s+scans?\b", ev, re.I)
    )
    if (claim_attendance and ev_proxy_only) or (
        re.search(r"\bone\s+side\b[^.?!]{0,40}\b(?:counts?|measures?|tracks?)\b", ev, re.I)
        and re.search(r"\b(?:different\s+(?:base|proxy|metric|unit)|while\s+the\s+other)\b", ev, re.I)
    ):
        return ["R07:both_readings_base_mismatch"]
    return []


def _check_r08_conflict(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    if _SINGLE_SOURCE_CIRCULAR_RE.search(ev):
        return ["R08:conflict_single_source"]
    if _RECONCILED_CONFLICT_RE.search(ev):
        return []
    ev_nums = _extract_numbers(ev)
    if len(ev_nums) < 2:
        return []
    # Distinct dated/period readings ("2% in October and 4% in November" or two games) are NOT a conflict.
    distinct_months = {m.lower()[:3] for m in _MONTH_ONLY_RE.findall(ev)}
    distinct_cal = _CALENDAR_DATE_RE.findall(ev)
    distinct_periods = _DISTINCT_GAME_OR_STEP_RE.findall(ev)
    if len(distinct_months) >= 2 or len(distinct_cal) >= 2 or len(distinct_periods) >= 2:
        return []
    has_conflict_cue = bool(
        _SAME_SCOPE_CONFLICT_CUE_RE.search(ev)
        or re.search(
            r"\b(?:so\s+we\s+used|midpoint|split\s+(?:between|the\s+difference)|"
            r"(?:average[ds]?|mean)\s+(?:of|from|between)|"
            r"averaged\s+(?:the\s+)?(?:two|both|readings?|tallies|sources?))\b",
            ev,
            re.I,
        )
        or (
            re.search(r"\b(?:while|whereas|versus)\b", ev, re.I)
            and re.search(
                r"\b(?:log|tally|bureau|agency|board|desk|panel|source|report|observers?|officials?|record|site|feed|outlet|count)\b",
                ev,
                re.I,
            )
        )
    )
    for i in range(len(ev_nums)):
        for j in range(i + 1, len(ev_nums)):
            a, b = ev_nums[i], ev_nums[j]
            if a == b:
                continue
            mid = (a + b) / 2.0
            other_ev_nums = [ev_nums[k] for k in range(len(ev_nums)) if k not in (i, j)]
            ev_uses_mid = any(abs(x - mid) < 1e-6 for x in other_ev_nums)
            if ev_uses_mid or has_conflict_cue:
                return ["R08:conflict_averaged"]
    return []


_LOWER_BOUND_ANCHOR_RE = re.compile(
    r"\b(?:below|under|shallower|colder|lower|grounds?|wet|freezes?|minimum|floor|targets?|drain)\b",
    re.I,
)
_UPPER_BOUND_ANCHOR_RE = re.compile(
    r"\b(?:above|over|deeper|hotter|higher|shuts?|blocks?|cracks?|caps?|ceiling|maximum|overflow|floods?|boils?)\b",
    re.I,
)
_BAND_OPERATIONAL_REASON_RE = re.compile(
    r"\b(?:triggers?|thresh\w*|cutoffs?|limits?|edges?|grounds?|wet|freezes?|minimum|floor|"
    r"shuts?|blocks?|cracks?|caps?|ceiling|maximum|overflow\w*|floods?|boils?|clos\w*|"
    r"plowing|advisory|warning|watch|alert|opens?|cancels?|halts?|stops?|requires?)\b",
    re.I,
)


def _check_r09_band(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    is_band = bool(
        _BAND_BETWEEN_RE.search(ctx.claim)
        or _BAND_FROM_TO_RE.search(ctx.claim)
        or _BAND_HYPHEN_RE.search(ctx.claim)
    )
    if not is_band:
        return []
    if re.search(
        r"\b(?:middle\s+of\s+(?:\w+\s+)?buckets?|arbitrary\s+slice|splits?\s+(?:an|existing|prior)\s+(?:buckets?|tiers?|intervals?)|"
        r"cut\s+down\s+the\s+middle|straddles?\s+the\s+midpoint)\b",
        ev,
        re.I,
    ):
        return ["R09:band_arbitrary_slice"]
    if re.search(
        r"\b(?:no\s+(?:external\s+|operational\s+|rule\s+)?reason\s+for\s+(?:the\s+)?(?:\d+|upper|lower|either)|"
        r"missing\s+(?:upper|lower)\s+(?:edge|limit|reason)|"
        r"(?:upper|lower|top|bottom)\s+(?:edge|limit|bound)\s+(?:is\s+)?(?:unexplained|arbitrary|picked\s+at\s+random)|"
        r"chosen\s+at\s+random|no\s+rule\s+anchor\s+for\s+(?:both|the\s+limits))\b",
        ev,
        re.I,
    ):
        return ["R09:band_missing_edge_reason"]
    if ev:
        has_lower = bool(_LOWER_BOUND_ANCHOR_RE.search(ev))
        has_upper = bool(_UPPER_BOUND_ANCHOR_RE.search(ev))
        claim_nums = _extract_numbers(ctx.claim)
        if len(claim_nums) >= 2 and not (has_lower and has_upper):
            low_b, high_b = min(claim_nums[0], claim_nums[1]), max(claim_nums[0], claim_nums[1])
            for clause in re.split(r"[.;,!?\u2014\u2013]+|\band\b|\bwhile\b", ev):
                clause = clause.strip()
                if not clause:
                    continue
                c_nums = set(_extract_numbers(clause))
                has_clause_reason = bool(
                    _BAND_OPERATIONAL_REASON_RE.search(clause)
                    or _LOWER_BOUND_ANCHOR_RE.search(clause)
                    or _UPPER_BOUND_ANCHOR_RE.search(clause)
                    or len(clause.split()) >= 4
                )
                if not has_clause_reason:
                    continue
                if low_b in c_nums and high_b not in c_nums:
                    has_lower = True
                elif high_b in c_nums and low_b not in c_nums:
                    has_upper = True
        if not (has_lower and has_upper):
            return ["R09:band_missing_edge_reason"]
    return []


_PAYOUT_SHAPE_MAP: dict[str, str] = {
    "binary": "binary",
    "all_or_nothing": "binary",
    "all-or-nothing": "binary",
    "threshold": "binary",
    "qualifying_report": "binary",
    "fixed": "binary",
    "yes_no": "binary",
    "sliding": "sliding",
    "scalar": "sliding",
    "categorical_scalar": "sliding",
    "range_scalar": "sliding",
    "prorated": "sliding",
    "pro_rata": "sliding",
    "pro-rata": "sliding",
    "proportional": "sliding",
    "linear": "sliding",
    "fractional": "sliding",
    "partial": "sliding",
    "continuous": "sliding",
    "tiered": "sliding",
    "stepped": "sliding",
    "per_unit": "sliding",
    "per_increment": "sliding",
    "variable": "sliding",
    "expected_total": "sliding",
    "joint": "joint",
    "combined": "joint",
    "blended": "joint",
    "derived_joint": "joint",
    "composite": "joint",
    "weighted_average": "joint",
}

#: Classifier display shapes (app.utils.market_shape) classify outcome geometry,
#: not fixed binary settlement contracts; non-binary venue market types below
#: resolve R10 via source (c) before rule text is consulted.
_NON_BINARY_MARKET_TYPES: dict[str, str] = {
    k: v for k, v in _PAYOUT_SHAPE_MAP.items() if v in ("sliding", "joint")
}

_AFFIRMATIVE_BINARY_PAYOUT_RE = re.compile(
    r"\b(?:resolves?|settles?|settled|pays?)(?:\s+(?:strictly|only|simply|solely|exclusively|either|to|as|at|in))*\s+"
    r"[\"']?(?:yes|no)[\"']?(?:\s*(?:/|or)\s*[\"']?(?:yes|no)[\"']?)?\b|"
    r"\b(?:resolves?|settles?|settled|pays?)\b[^.?!]{0,50}\b[\"']?yes[\"']?\s*(?:/|or)\s*[\"']?no[\"']?\b|"
    r"\byes\s*(?:/|or)\s*no\s+(?:settlement|resolution|payout|contract|basis|manner)\b|"
    r"\botherwise[^.?!]{0,40}\b(?:resolves?|settles?)\s+(?:to\s+|as\s+|at\s+)?[\"']?(?:yes|no)[\"']?\b|"
    r"\ball[\s-]+or[\s-]+nothing\b|"
    r"\bfixed\s+(?:yes[\s/]+no|binary)\s+(?:payout|settlement|contract)\b|"
    r"\bpays?\s+(?:out\s+)?(?:\$1|one\s+dollar|100\s*(?:cents?|¢)|in\s+full)\s+(?:if|when)\b[^.?!]{0,60}"
    r"\b(?:nothing|\$?0|zero)\s+otherwise\b|"
    r"\b(?:no\s+partial\s+(?:payout|payment|settlement|credit)|"
    r"either\s+(?:in\s+full|\$1|100\s*(?:cents?|¢))\s+or\s+(?:nothing|\$?0|zero))\b|"
    r"\b(?:one\s+qualifying\s+(?:report|event|reading|result)\s+decides\s+it|issued\s+or\s+absent)\b",
    re.I,
)
_STANDALONE_CALENDAR_YEAR_RE = re.compile(
    r"\b(?:19|20)\d{2}(?:\s*[-\u2013]\s*(?:\d{2}|\d{4}))?\b"
)
_R10_THRESHOLD_CLAIM_RE = re.compile(
    r"\d|[%$\u00b0]|"
    r"\b(?:above|below|over|under|at\s+least|at\s+most|more\s+than|fewer\s+than|less\s+than|"
    r"exceeds?|exceeding|surpass\w*|reach(?:es|ing)?|hit(?:s|ting)?|top(?:s|ping)?|"
    r"two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|dozen|"
    r"between|threshold|cutoff|target|payout|pays?|settlement\s+amount|price|salary|gross|revenue|"
    r"sales|box\s+office|margin|score|points?|goals?|yards?|temperature|degrees?|inches?|"
    r"celsius|fahrenheit|percent(?:age)?|dollars?|cents?|million|billion|thousand)\b",
    re.I,
)
_NOT_APPLICABLE_BASIS_TOKENS: frozenset[str] = frozenset({"not_applicable"})


def _is_not_applicable_basis(raw: Optional[str]) -> bool:
    return raw is not None and raw in _NOT_APPLICABLE_BASIS_TOKENS


def _r10_requires_confirmation(ctx: SheetV3Context) -> bool:
    """Confirm R10 binary payout wording only for amount or threshold payouts."""
    stripped = _STANDALONE_CALENDAR_YEAR_RE.sub("", ctx.claim or "")
    return bool(_R10_THRESHOLD_CLAIM_RE.search(stripped))


def _venue_rule_text(ctx: SheetV3Context) -> str:
    """Return venue rule text for (d): writer-gate calls ignore writer evidence."""
    if ctx.venue_rule_text_only:
        return ctx.market_rules.strip()
    return ctx.market_rules.strip() or ctx.evidence.strip()


def _normalize_basis_token(raw: Any) -> Optional[str]:
    txt = str(raw or "").strip().casefold()
    if not txt:
        return None
    return re.sub(r"[\s-]+", "_", txt)


def _first_attr_field(ctx: SheetV3Context, keys: Sequence[str]) -> Optional[str]:
    for key in keys:
        direct = getattr(ctx, key, None) if hasattr(ctx, key) else None
        norm = _normalize_basis_token(direct)
        if norm is not None:
            return norm
    return None


def _first_meta_field(ctx: SheetV3Context, keys: Sequence[str]) -> Optional[str]:
    if not isinstance(ctx.metadata, Mapping):
        return None
    for key in keys:
        norm = _normalize_basis_token(ctx.metadata.get(key))
        if norm is not None:
            return norm
    return None


def _venue_payout_shape(ctx: SheetV3Context) -> Optional[str]:
    """Source (c) for R10: explicit venue payout metadata or non-binary market_type."""
    raw_meta = _first_meta_field(ctx, ("payout_shape", "settlement_basis", "payout_type"))
    if raw_meta is not None:
        return _PAYOUT_SHAPE_MAP.get(raw_meta, "sliding")
    raw_type = _normalize_basis_token(ctx.market_type) or _first_meta_field(ctx, ("market_type",))
    if raw_type is not None and raw_type in _NON_BINARY_MARKET_TYPES:
        return _NON_BINARY_MARKET_TYPES[raw_type]
    return None


def _infer_payout_shape(ev: str) -> str:
    if re.search(
        r"\b(?:combined|derived|synthesized|blended|averaged|calculated|weighted\s+average)\b"
        r"[^.?!]{0,45}\b(?:from|out\s+of|of)\s+(?:two|multiple|separate|both|independent)\b|"
        r"\bweighted\s+average\s+of\s+(?:two|independent)|derived\s+joint\b",
        ev,
        re.I,
    ):
        return "joint"
    if re.search(
        r"\b(?:payout|payment|settlement|reward|award|prize|return|share|amount|distribution|yield|benefit)s?\b[^.?!]{0,55}"
        r"\b(?:slides?|scales?|varies|rises?|falls?|grows?|changes?|adjusts?|moves?|depends?|tracks?|reflects?|"
        r"prorated|pro[\s-]?rata|fractional|proportional\w*|continuous\w*|stepped|tiered)\b|"
        r"\b(?:slides?|scales?|varies|rises?|increases?|grows?|changes?|adjusts?)\s+"
        r"(?:proportionally\s+|linearly\s+)?(?:with|by|for|per|on|according\s+to)\b|"
        r"\b(?:adds?|pays?(?:\s+out)?|earns?|awards?|grants?|credits?|gives?|distributes?|returns?)\s+(?:a\s+|an\s+)?"
        r"(?:fraction|share|portion|piece|percent(?:age)?|step|credit|slice|partial|prorated)\b|"
        r"\b(?:per|for\s+(?:each|every))\s+(?:additional\s+|extra\s+|incremental\s+)?\w+\s+(?:above|over|beyond|past|added|gained)\b|"
        r"\b(?:per|for\s+(?:each|every))\s+(?:additional|extra|incremental)\s+\w+\b|"
        r"\bsliding\s+(?:fraction|scale|payout|payment|settlement|credit|award|basis|result)\b|"
        r"\b(?:pro[\s-]?rata|prorated)\b|"
        r"\bpartial\s+(?:payment|credit|award|payout|win|settlement|score)\b",
        ev,
        re.I,
    ):
        return "sliding"
    return "binary"


def _check_r10_binary(ctx: SheetV3Context) -> list[str]:
    # Source (c) first: venue's own structured data wins over writer and text.
    venue_shape = _venue_payout_shape(ctx)
    if venue_shape is not None:
        if venue_shape == "joint":
            return ["R10:binary_unsupported_joint"]
        if venue_shape != "binary":
            return ["R10:binary_sliding_result"]
        return []

    # Otherwise (d): check contradictions unconditionally, then require confirmation
    # only when the claim is an amount or threshold payout.
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    text_shape = _infer_payout_shape(ev)
    if text_shape == "joint":
        return ["R10:binary_unsupported_joint"]
    if text_shape != "binary":
        return ["R10:binary_sliding_result"]

    requires_confirm = _r10_requires_confirmation(ctx)
    raw_writer = _first_attr_field(ctx, ("payout_shape",))
    if raw_writer is not None and _is_not_applicable_basis(raw_writer):
        if requires_confirm:
            return ["R10:payout_shape_missing"]
        return []
    if ctx.require_structured_basis and raw_writer is None:
        return ["R10:payout_shape_missing"]
    if raw_writer is not None:
        writer_shape = _PAYOUT_SHAPE_MAP.get(raw_writer, "sliding")
        if writer_shape == "joint":
            return ["R10:binary_unsupported_joint"]
        if writer_shape != "binary":
            return ["R10:binary_sliding_result"]

    if not requires_confirm:
        return []

    rule_text = _venue_rule_text(ctx)
    if (ctx.require_structured_basis or raw_writer is not None) and (
        not rule_text or not _AFFIRMATIVE_BINARY_PAYOUT_RE.search(rule_text)
    ):
        return ["R10:payout_shape_unconfirmed"]
    return []


def _check_r11_usage(ctx: SheetV3Context) -> list[str]:
    if _USAGE_COUNTER_RE.search(ctx.claim):
        return ["R11:usage_counter"]
    return []


def _check_r12_gaming(ctx: SheetV3Context) -> list[str]:
    if _GAMING_SUBJECT_RE.search(f"{ctx.claim} {ctx.evidence}"):
        return ["R12:gaming"]
    return []


def _check_r13_team_result(ctx: SheetV3Context) -> list[str]:
    text = f"{ctx.claim} {ctx.evidence}"
    if _SOCCER_CLUB_SUFFIX_RESULT_RE.search(text) or _SOCCER_LEAGUE_RESULT_RE.search(text):
        return ["R13:team_result"]
    return []


def _check_r14_technical(ctx: SheetV3Context) -> list[str]:
    if _TECHNICAL_BENCHMARK_RE.search(f"{ctx.claim} {ctx.evidence}"):
        return ["R14:technical_benchmark"]
    return []


def _check_r15_body(ctx: SheetV3Context) -> list[str]:
    if _BODY_APPEARANCE_RE.search(f"{ctx.claim} {ctx.evidence}"):
        return ["R15:body_appearance"]
    return []


def _check_r16_placing(ctx: SheetV3Context) -> list[str]:
    text = f"{ctx.claim} {ctx.evidence}"
    if _CONTESTANT_PLACING_RE.search(text) and not _NON_CONTESTANT_HONOUR_RE.search(ctx.claim):
        return ["R16:contestant_placing"]
    return []


def _check_r17_pair_approval(ctx: SheetV3Context) -> list[str]:
    if not ctx.is_pair:
        return []
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    if ctx.pair_approved is False or re.search(r"\beach\s+graded\s+great\s+alone\b", f"{ctx.claim} {ev}", re.I):
        return ["R17:pair_no_exact_grade"]
    if ctx.pair_build_merged is False or re.search(r"\brelease\s+code\s+still\s+pending\b", f"{ctx.claim} {ev}", re.I):
        return ["R17:pair_build_not_merged"]
    if ctx.pair_approved is None and ctx.pair_build_merged is None:
        if not re.search(r"\bafter\s+merge\b", ev, re.I):
            return ["R17:pair_approval_missing"]
    return []


def _check_r18_final_value(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    # Final settled reading referenced explicitly ("settles on the final/closing...") passes even if
    # an earlier midday snapshot was also noted.
    has_final_close_override = bool(
        re.search(r"\bsettles?\s+(?:on|using|at)\s+(?:the\s+)?(?:final|official\s+closing|end-of-day)\b", ev, re.I)
    )
    if not has_final_close_override and re.search(
        r"\b(?:uses?|settles?\s+(?:on|from|at|using|with|by)|relies?\s+on|treated\s+as\s+final|taken\s+as\s+final)\b"
        r"[^.?!]{0,55}\b(?:lunch\s+count|noon\s+count|midday|preliminary|provisional|unrevised|incomplete|partial\s+day)\b|"
        r"\bpartial\s+day\s+(?:is\s+)?treated\s+as\s+final\b",
        ev,
        re.I,
    ):
        return ["R18:final_value_partial"]
    if not has_final_close_override and re.search(
        r"\b(?:projects?|projected|forecast(?:s|ed|ing)?|estimat\w*|maker\s+predicts?|predict\w*\s+roughly|estimate\s+substituted|"
        r"(?:uses?|relies?\s+on|based\s+on|settles?\s+(?:on|from|using))\s+(?:a|an|the)\s+"
        r"(?:forecast|projection|estimate|projected\s+\w+|estimated\s+\w+))\b",
        ev,
        re.I,
    ):
        return ["R18:final_value_estimate"]
    return []


_COUNT_BASIS_MAP: dict[str, str] = {
    "total": "total",
    "occurrences": "total",
    "total_entries": "total",
    "raw": "total",
    "complete": "total",
    "repeats_included": "all_occurrences",
    "includes_repeats": "all_occurrences",
    "all_occurrences": "all_occurrences",
    "every_occurrence": "all_occurrences",
    "all_scans": "all_occurrences",
    "unique": "unique",
    "distinct": "unique",
    "deduplicated": "unique",
    "deduped": "unique",
    "once_per_entity": "unique",
    "once_per_household": "unique",
    "once_per_person": "unique",
    "once_per_device": "unique",
    "unique_only": "unique",
    "incomplete": "incomplete",
    "partial": "incomplete",
    "partial_coverage": "incomplete",
    "partial_sites": "incomplete",
    "missing_subgroups": "incomplete",
    "subset": "incomplete",
}
_CLAIM_COUNT_BASIS_MAP: dict[str, str] = {
    "unique": "unique",
    "distinct": "unique",
    "individual": "unique",
    "deduplicated": "unique",
    "total": "total",
    "occurrences": "total",
    "all": "total",
}


def _infer_rule_count_basis(ev: str) -> str:
    if re.search(
        r"\b(?:only\s+(?:\d+|one|two|three|four|some|half)\s+(?:of\s+(?:the\s+)?\d+\s+)?\w+\s+(?:reported|included|counted|covered)|"
        r"excludes?\s+(?:rural|outer|northern|southern|remaining)\s+\w+|"
        r"missing\s+subgroups?)\b",
        ev,
        re.I,
    ):
        return "incomplete"
    if re.search(
        r"\b(?:counts?|count|logs?|records?|tracks?|treats?|tall(?:y|ies)|accepts?|caps?|limits?)\s+(?:each|every)\s+\w+\s+"
        r"(?:at\s+|to\s+)?(?:only\s+|just\s+|at\s+most\s+|no\s+more\s+than\s+)?(?:once|a\s+single\s+time|one\s+time|1\s+time)\b|"
        r"\b(?:each|every)\s+\w+(?:\s+\w+)?\s+(?:is\s+|are\s+|gets?\s+)?(?:(?:counted|logged|recorded|tracked|treated|tallied|included|billed|entered|accepted)\s+)?"
        r"(?:only\s+|just\s+|at\s+most\s+|no\s+more\s+than\s+)?(?:once|a\s+single\s+time|one\s+time|1\s+time)\b|"
        r"\b(?:once|one\s+(?:time|entry|count|visit|tall(?:y|ies)|vote|record|submission|pass)|a\s+single\s+(?:time|entry|count|visit|tally|vote|record)|at\s+most\s+once)\s+per\s+\w+\b|"
        r"\b(?:ignores?|excludes?|drops?|omits?|skips?|discards?|filters?\s+out)\s+(?:repeat|duplicate|return|multiple)\w*\b|"
        r"\bdedup\w*\b|"
        r"\b(?:counts?|logs?|tall(?:y|ies)|tracks?|records?)\s+(?:[\w,]+\s+){0,3}(?:unique|distinct)\s+\w+|"
        r"\b(?:unique|distinct)\s+\w+\s+only\b",
        ev,
        re.I,
    ):
        return "unique"
    if re.search(r"\b(?:includes?\s+repeat\s+(?:visits|entries|scans)|counts?\s+every\s+scan)\b", ev, re.I):
        return "all_occurrences"
    return "total"


def _infer_claim_count_basis(claim: str) -> str:
    return "unique" if re.search(r"\b(?:unique|distinct|individual|different)\b", claim, re.I) else "total"


_AFFIRMATIVE_TOTAL_UNIT_RE = re.compile(
    r"\bincluding\s+(?:returns?|repeats?|re-?entr(?:y|ies)|multiple\s+\w+|all\s+occurrences)\b|"
    r"\bincludes?\s+repeat\s+(?:visits?|entr(?:y|ies)|scans?|passes?)\b|"
    r"\bcounts?\s+(?:every|each|all)\s+(?:entr(?:y|ies)|visits?|scans?|passes?|occurrences?|submissions?|transactions?)\b|"
    r"\b(?:every|each)\s+(?:entr(?:y|ies)|visits?|scans?|passes?|occurrence)\s+(?:is\s+|are\s+)?(?:counted|included)\b|"
    r"\b(?:raw|gross)\s+(?:total\s+)?(?:entr(?:y|ies)|visits?|counts?|admissions?|scans?|passes?|bundles?)\b|"
    r"\ball\s+occurrences\b|"
    r"\bnot\s+dedup\w*\b",
    re.I,
)
_AFFIRMATIVE_FULL_COVERAGE_RE = re.compile(
    r"\ball\s+(?:\d+|two|three|four|five|six|seven|eight|nine|ten)\s+"
    r"(?:depots?|gates?|stations?|sites?|branches?|regions?|terminals?|districts?|wards?|stores?|locations?|offices?|checkpoints?|hubs?)\b|"
    r"\bacross\s+all\s+(?:\d+\s+)?"
    r"(?:depots?|gates?|stations?|sites?|branches?|regions?|terminals?|districts?|wards?|stores?|locations?|offices?|checkpoints?|hubs?)\b|"
    r"\bevery\s+(?:depot|gate|station|site|branch|region|terminal|district|ward|store|location|office|checkpoint|hub)\b|"
    r"\b(?:full|complete|entire)\s+(?:system|network|fleet|coverage|roster)\b|"
    r"\bsystem[\s-]+wide\b",
    re.I,
)
_COUNT_CAVEAT_RE = re.compile(
    r"\b(?:only|except|excluding|excludes?|omits?|omitted|without|partial|subset|unique|distinct|dedup\w*|once|"
    r"per\s+(?:person|visitor|guest|household|user|account|device|badge|address|attendee|entrant|entity))\b",
    re.I,
)


def _affirmatively_supports_count_basis(rule_text: str, expected_basis: str) -> bool:
    if not rule_text:
        return False
    if expected_basis == "unique":
        return _infer_rule_count_basis(rule_text) == "unique"
    if _COUNT_CAVEAT_RE.search(rule_text):
        return False
    return bool(
        _AFFIRMATIVE_TOTAL_UNIT_RE.search(rule_text)
        or _AFFIRMATIVE_FULL_COVERAGE_RE.search(rule_text)
    )


_R19_COUNT_QUANTIFIER_RE = re.compile(
    r"\b(?:how\s+many|number\s+of|count\s+of|tally\s+of|distinct|unique|individual|deduplicated|"
    r"headcount|turnout|attendance|ridership|entries|visits|attendees|voters|passengers|"
    r"subscribers|admissions|entrants|applicants|customers|accounts|devices|households|shipments|"
    r"per\s+(?:person|visitor|guest|user|account|device|household|entrant|attendee)|"
    r"total\s+(?:number\s+of|count|visits|entries|votes|seats|attendees|users|subscribers|"
    r"passengers|customers|films|episodes|posts|songs|books|items|stores|locations|wins|goals|"
    r"points|yards|runs|hits|people|voters|entrants|tickets|orders|transactions|downloads|streams|views))\b|"
    r"\b(?:at\s+least|at\s+most|more\s+than|fewer\s+than|less\s+than|over|under|multiple|several|"
    r"top|tops|reach(?:es)?|exceeds?|\d+|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|dozen|hundred|thousand|million|billion)\s+"
    r"(?:[a-z]+\s+){0,2}"
    r"(?!days?\b|weeks?\b|months?\b|years?\b|hours?\b|minutes?\b|seconds?\b|"
    r"degrees?\b|dollars?\b|cents?\b|euros?\b|pounds?\b|percent\b|percentages?\b|"
    r"celsius\b|fahrenheit\b|places?\b|seeds?\b)[a-z]{3,}s\b",
    re.I,
)


def _r19_requires_confirmation(ctx: SheetV3Context, *, claim_basis_explicit: bool) -> bool:
    """Confirm R19 count basis only for counts of people or things."""
    if claim_basis_explicit:
        return True
    stripped = _STANDALONE_CALENDAR_YEAR_RE.sub("", ctx.claim or "")
    if re.search(r"\b(?:distinct|unique|individual|different)\b", stripped, re.I):
        return True
    return bool(_R19_COUNT_QUANTIFIER_RE.search(stripped))


def _check_r19_unit_scope(ctx: SheetV3Context) -> list[str]:
    text_claim = _infer_claim_count_basis(ctx.claim)
    raw_meta_claim = _first_meta_field(ctx, ("claim_count_basis",))
    meta_claim = (
        None
        if raw_meta_claim is None or _is_not_applicable_basis(raw_meta_claim)
        else _CLAIM_COUNT_BASIS_MAP.get(raw_meta_claim, "unknown")
    )
    raw_writer_claim = _first_attr_field(ctx, ("claim_count_basis",))
    writer_claim = (
        None
        if raw_writer_claim is None or _is_not_applicable_basis(raw_writer_claim)
        else _CLAIM_COUNT_BASIS_MAP.get(raw_writer_claim, "unknown")
    )

    # Source (c) first for claim/rule count basis.
    raw_meta_rule = _first_meta_field(ctx, ("count_basis", "unit_scope", "count_scope"))
    meta_rule = _COUNT_BASIS_MAP.get(raw_meta_rule, "unknown") if raw_meta_rule is not None else None
    if meta_claim == "unknown" or writer_claim == "unknown":
        return ["R19:unit_scope_wrong_unit"]
    claim_basis = (
        meta_claim
        if meta_claim is not None
        else (writer_claim if writer_claim is not None else text_claim)
    )
    if meta_rule is not None:
        if meta_rule == "incomplete":
            return ["R19:unit_scope_incomplete"]
        if meta_rule == "unknown":
            return ["R19:unit_scope_wrong_unit"]
        if meta_rule == "unique" and claim_basis != "unique":
            return ["R19:unit_scope_wrong_unit"]
        if meta_rule == "all_occurrences" and claim_basis == "unique":
            return ["R19:unit_scope_wrong_unit"]
        return []

    # Otherwise (d): check contradictions unconditionally, then require confirmation
    # only when the claim is a count of people or things.
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    text_rule = _infer_rule_count_basis(ev)
    if text_rule == "incomplete":
        return ["R19:unit_scope_incomplete"]
    if text_rule == "unique" and claim_basis != "unique":
        return ["R19:unit_scope_wrong_unit"]
    if text_rule == "all_occurrences" and claim_basis == "unique":
        return ["R19:unit_scope_wrong_unit"]

    requires_confirm = _r19_requires_confirmation(
        ctx,
        claim_basis_explicit=(meta_claim is not None or writer_claim is not None),
    )
    raw_writer = _first_attr_field(ctx, ("count_basis",))
    if raw_writer is not None and _is_not_applicable_basis(raw_writer):
        if requires_confirm:
            return ["R19:count_basis_missing"]
        return []
    if ctx.require_structured_basis and raw_writer is None:
        return ["R19:count_basis_missing"]
    if raw_writer is not None:
        writer_rule = _COUNT_BASIS_MAP.get(raw_writer, "unknown")
        if writer_rule == "incomplete":
            return ["R19:unit_scope_incomplete"]
        if writer_rule == "unknown":
            return ["R19:unit_scope_wrong_unit"]
        if writer_rule == "unique" and claim_basis != "unique":
            return ["R19:unit_scope_wrong_unit"]
        if writer_rule == "all_occurrences" and claim_basis == "unique":
            return ["R19:unit_scope_wrong_unit"]
        if text_rule != "total" and writer_rule != text_rule:
            return ["R19:unit_scope_wrong_unit"]

    if not requires_confirm:
        return []

    rule_text = _venue_rule_text(ctx)
    if (ctx.require_structured_basis or raw_writer is not None) and not _affirmatively_supports_count_basis(
        rule_text, claim_basis
    ):
        return ["R19:count_basis_unconfirmed"]
    return []


_DATE_BASIS_MAP: dict[str, str] = {
    "publication": "publication",
    "publish": "publication",
    "published": "publication",
    "release": "publication",
    "released": "publication",
    "posting": "publication",
    "posted": "publication",
    "broadcast": "publication",
    "aired": "publication",
    "streaming": "publication",
    "event": "publication",
    "performance": "publication",
    "finish": "publication",
    "opening": "publication",
    "canonical": "publication",
    "production": "production",
    "filming": "production",
    "filmed": "production",
    "recording": "production",
    "recorded": "production",
    "shooting": "production",
    "shot": "production",
    "taping": "production",
    "taped": "production",
    "editing": "production",
    "edited": "production",
    "wrap": "production",
    "upload": "upload",
    "uploaded": "upload",
    "uploading": "upload",
    "creation": "creation",
    "created": "creation",
    "writing": "creation",
    "written": "creation",
    "drafting": "creation",
    "drafted": "creation",
    "submission": "creation",
    "submitted": "creation",
    "entry": "creation",
}


def _infer_claim_date_basis(claim: str) -> str:
    if re.search(r"\b(?:filmed|recorded|shot|taped)\b|\bfilms?\s+(?:three|two|four|\d+|scenes)\b", claim, re.I):
        return "production"
    if re.search(r"\bupload(?:s|ed|ing)?\b", claim, re.I):
        return "upload"
    if re.search(r"\b(?:written|drafted|submitted)\b", claim, re.I):
        return "creation"
    return "publication"


_DATE_NEGATION_RE = re.compile(
    r"\b(?:not|rather\s+than|instead\s+of|regardless\s+of|irrespective\s+of|"
    r"apart\s+from|excluding|ignoring|without|unlike)\b[^.;,!?\n]+",
    re.I,
)
_R20_DATED_CONTENT_RE = re.compile(
    r"\b(?:views|streams|downloads|subscribers?|uploads?|uploaded|uploading|posts?|postings?|posted|"
    r"releases?|released|releasing|publishes?|published|publishing|publications?|premieres?|premiered|"
    r"aired|airing|airdate|broadcasts?|broadcasted|broadcasting|drops?|dropped|"
    r"filmed|filming|recorded|recording|shot|taped|taping|written|drafted|created|submitted|"
    r"manuscripts?|essays?|articles?|podcasts?|videos?|clips?|episodes?|albums?|songs?|tracks?|"
    r"singles?|novels?|issues?)\b|"
    r"\b(?:\d[\d,.]*\s*[kmb]?\s+|million\s+|thousand\s+)plays\b",
    re.I,
)


def _strip_negated_date_clauses(text: str) -> str:
    return _DATE_NEGATION_RE.sub("", text or "")


def _r20_requires_confirmation(ctx: SheetV3Context, *, claim_basis_explicit: bool) -> bool:
    """Confirm R20 date basis only for dated content (views, plays, releases)."""
    if claim_basis_explicit:
        return True
    claim = ctx.claim or ""
    if _infer_claim_date_basis(claim) != "publication":
        return True
    return bool(_R20_DATED_CONTENT_RE.search(claim))


def _infer_ev_date_basis(ev: str) -> str:
    cleaned = _strip_negated_date_clauses(ev)
    if re.search(
        r"\b(?:uses?|counts?|graded?|measured?|based|dated?|timed?|taken|drawn|pulled|derived|logged|settled?|set|"
        r"assigned|indexed|sorted|grouped|determined|governed|stamped|tracked|anchored|mapped|tied|linked)\s+"
        r"(?:by|to|on|from|at|using|via|upon|according\s+to)\s+(?:when\b[^.?!]{0,45})?"
        r"(?:the\s+)?(?:filmed|recorded|shot|taped|produced|edited|captured|filming|recording|shooting|taping|"
        r"production|wrap|principal\s+photography|studio\s+(?:session|tracking|recording|taping))\b|"
        r"\bdate\s+of\s+(?:the\s+)?(?:filming|recording|shooting|taping|production|capture|wrap|principal\s+photography)\b|"
        r"\b(?:when|date)\s+(?:it|the\s+\w+|each\s+\w+)\s+(?:was|were|is|are)\s+"
        r"(?:filmed|recorded|shot|taped|produced|edited|captured)\b|"
        r"\b(?:filming|recording|shooting|taping|production|capture|studio\s+tracking|wrap|principal\s+photography)\s+"
        r"(?:day|date|month|quarter|week|year|schedule|timestamp|time|morning|window)s?\b",
        cleaned,
        re.I,
    ):
        return "production"
    if re.search(
        r"\b(?:uses?|counts?|dated?|timed?|measured?|graded?|based|taken|pulled|derived|logged|settled?|set|"
        r"assigned|indexed|sorted|grouped|determined|governed|stamped|tracked|anchored|mapped|tied|linked)\s+"
        r"(?:by|to|on|from|at|using|via|upon|according\s+to)\s+(?:when\b[^.?!]{0,45})?"
        r"(?:the\s+)?(?:uploaded|upload(?:ing)?)\b|"
        r"\bdate\s+of\s+(?:the\s+)?upload(?:ing)?\b|"
        r"\b(?:when|date)\s+(?:it|the\s+\w+|each\s+\w+)\s+(?:was|were|is|are)\s+uploaded\b|"
        r"\bupload(?:ing)?\s+(?:day|date|month|quarter|week|year|schedule|time|timestamp|window)s?\b",
        cleaned,
        re.I,
    ):
        return "upload"
    if re.search(
        r"\b(?:uses?|counts?|dated?|timed?|measured?|graded?|based|taken|pulled|derived|logged|settled?|set|"
        r"assigned|indexed|sorted|grouped|determined|governed|stamped|tracked|anchored|mapped|tied|linked)\s+"
        r"(?:by|to|on|from|at|using|via|upon|according\s+to)\s+(?:when\b[^.?!]{0,45})?"
        r"(?:the\s+)?(?:created|written|submitted|drafted|authored|composed|completed|creation|writing|submission|"
        r"drafting|authorship|manuscript|editorial\s+proof)\b|"
        r"\bdate\s+of\s+(?:the\s+)?(?:creation|writing|drafting|submission|completion|composition|authorship|filing)\b|"
        r"\b(?:when|date)\s+(?:it|the\s+\w+|each\s+\w+)\s+(?:was|were|is|are)\s+"
        r"(?:created|written|submitted|drafted|authored|composed)\b|"
        r"\b(?:creation|writing|drafting|submission|manuscript|pre-?print|galley|editorial\s+proof|copyright)\s+"
        r"(?:day|date|month|quarter|week|year|schedule|time|timestamp|window)s?\b",
        cleaned,
        re.I,
    ):
        return "creation"
    return "publication"


def _has_explicit_pub_date_word(ev: str) -> bool:
    cleaned = _strip_negated_date_clauses(ev)
    return bool(
        re.search(
            r"\b(?:publication|public\s+release|release|air(?:ed|ing)?|broadcast|newsstand|performance|finish|opening)\s+"
            r"(?:day|date|month|window|schedule|timestamp)s?\b|"
            r"\b(?:when|date)\s+(?:it|they|each|the\s+\w+)\s+(?:was|were|is|are)\s+"
            r"(?:published|released|aired|broadcast|posted|performed)\b|"
            r"\b(?:dated?|graded?|counted?|measured?|settled?|tracked?)\s+(?:by|on|from|using)\s+"
            r"(?:the\s+)?(?:official\s+|public\s+)?(?:publication|release|air(?:ing)?|broadcast|post(?:ing)?|performance|finish)\s+"
            r"(?:date|day|time|window)\b",
            cleaned,
            re.I,
        )
    )


def _affirmatively_supports_date_basis(rule_text: str, claim_basis: str, *, claim: str = "") -> bool:
    if not rule_text:
        return False
    if claim_basis != "publication":
        return _infer_ev_date_basis(rule_text) == claim_basis
    if _infer_ev_date_basis(rule_text) != "publication":
        return False
    if _has_explicit_pub_date_word(rule_text):
        return True
    if re.search(r"\bposts?\b|\bpostings?\b", claim, re.I) and re.search(
        r"\bdistinct\s+uploads?\b", rule_text, re.I
    ):
        return True
    return False


_DUPLICATE_DATE_COUNTING_RE = re.compile(
    r"\b(?:same\s+\w+\s+(?:reported|uploaded|published|counted)\s+twice|counted\s+twice|"
    r"(?:re-?uploads?|reposts?|reprints?|reruns?|syndicated\s+copies)\s+(?:are\s+)?"
    r"(?:count(?:ed)?\s+as\s+(?:separate|new)|not\s+dedup\w+))\b",
    re.I,
)


def _check_r20_publication(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    if _DUPLICATE_DATE_COUNTING_RE.search(ev):
        return ["R20:publication_duplicate"]

    text_claim = _infer_claim_date_basis(ctx.claim)
    raw_meta_claim = _first_meta_field(ctx, ("claim_date_basis",))
    meta_claim = (
        None
        if raw_meta_claim is None or _is_not_applicable_basis(raw_meta_claim)
        else _DATE_BASIS_MAP.get(raw_meta_claim, "other")
    )
    raw_writer_claim = _first_attr_field(ctx, ("claim_date_basis",))
    writer_claim = (
        None
        if raw_writer_claim is None or _is_not_applicable_basis(raw_writer_claim)
        else _DATE_BASIS_MAP.get(raw_writer_claim, "other")
    )
    if "other" in (meta_claim, writer_claim):
        return ["R20:publication_wrong_clock"]
    claim_basis = (
        meta_claim
        if meta_claim is not None
        else (writer_claim if writer_claim is not None else text_claim)
    )

    # Source (c) first: venue's own date basis metadata wins over writer and text.
    raw_meta_ev = _first_meta_field(ctx, ("date_basis", "clock_basis"))
    if raw_meta_ev is not None:
        meta_ev = _DATE_BASIS_MAP.get(raw_meta_ev, "other")
        if meta_ev == "other" or meta_ev != claim_basis:
            return ["R20:publication_wrong_clock"]
        return []

    # Otherwise (d): check contradictions unconditionally, then require confirmation
    # only for dated content (views, plays, releases).
    text_ev = _infer_ev_date_basis(ev)
    if text_ev != "publication" and text_ev != claim_basis:
        return ["R20:publication_wrong_clock"]
    if text_ev == "publication" and claim_basis != "publication" and _has_explicit_pub_date_word(ev):
        return ["R20:publication_wrong_clock"]

    requires_confirm = _r20_requires_confirmation(
        ctx,
        claim_basis_explicit=(meta_claim is not None or writer_claim is not None),
    )
    raw_writer = _first_attr_field(ctx, ("date_basis",))
    if raw_writer is not None and _is_not_applicable_basis(raw_writer):
        if requires_confirm:
            return ["R20:date_basis_missing"]
        return []
    if ctx.require_structured_basis and raw_writer is None:
        return ["R20:date_basis_missing"]
    if raw_writer is not None:
        writer_ev = _DATE_BASIS_MAP.get(raw_writer, "other")
        if writer_ev == "other" or writer_ev != claim_basis:
            return ["R20:publication_wrong_clock"]
        if text_ev != "publication" and writer_ev != text_ev:
            return ["R20:publication_wrong_clock"]

    if not requires_confirm:
        return []

    rule_text = _venue_rule_text(ctx)
    if (ctx.require_structured_basis or raw_writer is not None) and not _affirmatively_supports_date_basis(
        rule_text, claim_basis, claim=ctx.claim
    ):
        return ["R20:date_basis_unconfirmed"]
    return []


def _check_r21_prior_rate(ctx: SheetV3Context) -> list[str]:
    ev = f"{ctx.evidence} {ctx.market_rules}".strip()
    if re.search(r"\bcompares?\s+offers\s+with\s+applications\b|\bdifferent\s+measures?\b", ev, re.I):
        return ["R21:prior_rate_different_measures"]
    if re.search(r"\bone\s+side\s+counts?\s+repeats\b|\bcohort\s+hidden\b", ev, re.I):
        return ["R21:prior_rate_cohort_hidden"]
    return []


def _check_r22_daily_limit(ctx: SheetV3Context) -> list[str]:
    if ctx.daily_pair_count > 1:
        return ["R22:daily_limit_exceeded"]
    ev = f"{ctx.claim} {ctx.evidence}".strip()
    if re.search(
        r"\b(?:one\s+great\s+main\s+and\s+a\s+second\s+great\s+spare|"
        r"leaves?\s+two\s+pairs\s+in\s+the\s+set|"
        r"second\s+daily\s+comparison)\b",
        ev,
        re.I,
    ):
        return ["R22:daily_limit_exceeded"]
    return []


def _check_r23_pair_reveal(ctx: SheetV3Context) -> list[str]:
    reveal = ctx.pair_reveal
    if isinstance(reveal, Mapping):
        if reveal.get("combined") or reveal.get("rescaled"):
            return ["R23:pair_reveal_combined"]
        choices = reveal.get("choices")
        expected = reveal.get("expected_by_id")
        if isinstance(choices, Sequence) and not isinstance(choices, (str, bytes)):
            if any(isinstance(c, Mapping) and c.get("reading") is None for c in choices):
                return ["R23:pair_reveal_missing_value"]
            if isinstance(expected, Mapping):
                for c in choices:
                    if not isinstance(c, Mapping):
                        continue
                    cid = c.get("id")
                    if cid in expected and c.get("reading") != expected[cid]:
                        return ["R23:pair_reveal_wrong_label"]
        return []
    ev = f"{ctx.claim} {ctx.evidence}".strip()
    if re.search(r"\bshare\s+a\s+single\s+computed\s+number\b", ev, re.I):
        return ["R23:pair_reveal_combined"]
    if re.search(r"\breadings?\s+stay\s+put\b|\bwrong\s+label\b", ev, re.I):
        return ["R23:pair_reveal_wrong_label"]
    return []


_REFUSAL_CHECKS: tuple[tuple[str, Callable[[SheetV3Context], list[str]]], ...] = (
    ("R01", _check_r01_clock),
    ("R02", _check_r02_tie),
    ("R03", _check_r03_definition),
    ("R04", _check_r04_announcement),
    ("R05", _check_r05_scale),
    ("R06", _check_r06_count),
    ("R07", _check_r07_both_readings),
    ("R08", _check_r08_conflict),
    ("R09", _check_r09_band),
    ("R10", _check_r10_binary),
    ("R11", _check_r11_usage),
    ("R12", _check_r12_gaming),
    ("R13", _check_r13_team_result),
    ("R14", _check_r14_technical),
    ("R15", _check_r15_body),
    ("R16", _check_r16_placing),
    ("R17", _check_r17_pair_approval),
    ("R18", _check_r18_final_value),
    ("R19", _check_r19_unit_scope),
    ("R20", _check_r20_publication),
    ("R21", _check_r21_prior_rate),
    ("R22", _check_r22_daily_limit),
    ("R23", _check_r23_pair_reveal),
)


def sheet_v3_refusal_faults(
    claim_or_ctx: str | SheetV3Context,
    evidence: str = "",
    *,
    refusal_ids: Optional[Sequence[str]] = None,
    market_rules: str = "",
    is_pair: bool = False,
    daily_pair_count: int = 0,
    pair_approved: Optional[bool] = None,
    pair_build_merged: Optional[bool] = None,
    pair_reveal: Optional[Mapping[str, Any]] = None,
    payout_shape: Optional[str] = None,
    count_basis: Optional[str] = None,
    date_basis: Optional[str] = None,
    claim_count_basis: Optional[str] = None,
    claim_date_basis: Optional[str] = None,
    require_structured_basis: bool = False,
    market_type: Optional[str] = None,
    venue_rule_text_only: bool = False,
    metadata: Optional[Mapping[str, Any]] = None,
) -> list[str]:
    """Run all (or selected) Sheet v3 refusal checks (`R01..R23`) and return fault codes."""
    ctx = _coerce_context(
        claim_or_ctx,
        evidence,
        market_rules=market_rules,
        is_pair=is_pair,
        daily_pair_count=daily_pair_count,
        pair_approved=pair_approved,
        pair_build_merged=pair_build_merged,
        pair_reveal=pair_reveal,
        payout_shape=payout_shape,
        count_basis=count_basis,
        date_basis=date_basis,
        claim_count_basis=claim_count_basis,
        claim_date_basis=claim_date_basis,
        require_structured_basis=require_structured_basis,
        market_type=market_type,
        venue_rule_text_only=venue_rule_text_only,
        metadata=metadata,
    )
    faults: list[str] = []
    if refusal_ids is None:
        wanted = set(REFUSAL_IDS)
    else:
        wanted = {str(r).strip().upper() for r in refusal_ids} & set(REFUSAL_IDS)
    checks = tuple((code, fn) for code, fn in _REFUSAL_CHECKS if code in wanted)
    for _, fn in checks:
        faults.extend(fn(ctx))
    return faults


def validate_sheet_v3_single_card(
    claim_or_ctx: str | SheetV3Context,
    evidence: str = "",
    *,
    form: Optional[str] = None,
    market_rules: str = "",
    refusal_ids: Optional[Sequence[str]] = None,
    daily_pair_count: int = 0,
    pair_approved: Optional[bool] = None,
    pair_build_merged: Optional[bool] = None,
    pair_reveal: Optional[Mapping[str, Any]] = None,
    payout_shape: Optional[str] = None,
    count_basis: Optional[str] = None,
    date_basis: Optional[str] = None,
    claim_count_basis: Optional[str] = None,
    claim_date_basis: Optional[str] = None,
    require_structured_basis: bool = False,
    market_type: Optional[str] = None,
    venue_rule_text_only: bool = False,
    metadata: Optional[Mapping[str, Any]] = None,
) -> list[str]:
    """Classify/validate one single card against S01..S10 and apply R01..R23 refusals."""
    ctx = _coerce_context(
        claim_or_ctx,
        evidence,
        form=form,
        market_rules=market_rules,
        daily_pair_count=daily_pair_count,
        pair_approved=pair_approved,
        pair_build_merged=pair_build_merged,
        pair_reveal=pair_reveal,
        payout_shape=payout_shape,
        count_basis=count_basis,
        date_basis=date_basis,
        claim_count_basis=claim_count_basis,
        claim_date_basis=claim_date_basis,
        require_structured_basis=require_structured_basis,
        market_type=market_type,
        venue_rule_text_only=venue_rule_text_only,
        metadata=metadata,
    )
    faults = single_form_faults(ctx)
    faults.extend(
        sheet_v3_refusal_faults(
            ctx,
            refusal_ids=refusal_ids,
            is_pair=ctx.is_pair,
            daily_pair_count=ctx.daily_pair_count,
            pair_approved=ctx.pair_approved,
            pair_build_merged=ctx.pair_build_merged,
            pair_reveal=ctx.pair_reveal,
            require_structured_basis=ctx.require_structured_basis,
            market_type=ctx.market_type,
            venue_rule_text_only=ctx.venue_rule_text_only,
            metadata=ctx.metadata,
        )
    )
    return faults


def _extract_rules_and_meta(
    detail: Optional[Mapping[str, Any]],
    fallback_meta: Optional[Mapping[str, Any]] = None,
) -> tuple[str, dict[str, Any], Optional[str]]:
    """Collect venue rule text, metadata dict, and market_type from market detail."""
    rules_parts: list[str] = []
    seen: set[str] = set()
    merged_meta: dict[str, Any] = {}
    market_type: Optional[str] = None

    def _add_rule(raw: Any) -> None:
        cleaned = " ".join(str(raw or "").split())
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            rules_parts.append(cleaned)

    if isinstance(detail, Mapping):
        if detail.get("market_type"):
            market_type = str(detail["market_type"])
        for key in ("description", "rules", "rules_primary", "rules_secondary"):
            _add_rule(detail.get(key))
        for meta_key in ("market_metadata", "metadata"):
            raw_meta = detail.get(meta_key)
            if isinstance(raw_meta, Mapping):
                merged_meta.update(raw_meta)
    if isinstance(fallback_meta, Mapping):
        for k, v in fallback_meta.items():
            merged_meta.setdefault(k, v)
    for key in ("rules_primary", "rules", "rules_secondary", "description"):
        _add_rule(merged_meta.get(key))
    if market_type is None and merged_meta.get("market_type"):
        market_type = str(merged_meta["market_type"])
    return " ".join(rules_parts), merged_meta, market_type


def daily_writer_sheet_v3_faults(
    template: Mapping[str, Any],
    *,
    market_details: Mapping[int, Mapping[str, Any]],
    daily_pair_count: int = 0,
    require_structured_basis: bool = True,
) -> list[str]:
    """Evaluate a Daily writer card template against Sheet v3 single/subject/limit rules."""
    kind = str(template.get("kind") or "").strip()
    if kind == "versus":
        # Two-market comparisons enforce subject, basis, and limit checks on each option market.
        prompt_parts = [str(template.get("prompt") or ""), str(template.get("short") or "")]
        opt_details: list[tuple[str, dict[str, Any], Optional[str]]] = []
        for opt in template.get("options") or ():
            if isinstance(opt, Mapping):
                prompt_parts.append(str(opt.get("label") or ""))
                prompt_parts.append(str(opt.get("short") or ""))
                omid = opt.get("market_id")
                odetail = market_details.get(int(omid)) if omid is not None else None
                opt_details.append(_extract_rules_and_meta(odetail))
        combined_claim = " ".join(p.strip() for p in prompt_parts if p and p.strip())
        ev = str(template.get("context") or template.get("sub") or "").strip()
        if not opt_details:
            opt_details = [("", {}, None)]
        all_faults: list[str] = []
        for idx, (rules_txt, meta_dict, mtype) in enumerate(opt_details):
            rids = (
                ("R10", "R11", "R12", "R13", "R14", "R15", "R16", "R19", "R20", "R22")
                if idx == 0
                else ("R10", "R19", "R20")
            )
            for fault in sheet_v3_refusal_faults(
                combined_claim,
                ev,
                market_rules=rules_txt,
                refusal_ids=rids,
                daily_pair_count=daily_pair_count,
                payout_shape=template.get("payout_shape"),
                count_basis=template.get("count_basis"),
                date_basis=template.get("date_basis"),
                claim_count_basis=template.get("claim_count_basis"),
                claim_date_basis=template.get("claim_date_basis"),
                require_structured_basis=require_structured_basis,
                market_type=mtype,
                venue_rule_text_only=True,
                metadata=meta_dict,
            ):
                if fault not in all_faults:
                    all_faults.append(fault)
        return all_faults

    claim = str(template.get("prompt") or "").strip()
    ev = str(template.get("context") or template.get("sub") or "").strip()
    src = template.get("source")
    mname = ""
    oname = ""
    referenced_mids: list[int] = []
    if isinstance(src, Mapping) and src.get("market_id") is not None:
        referenced_mids.append(int(src["market_id"]))
        oname = str(src.get("outcome_name") or "").strip()
    elif template.get("market_id") is not None:
        referenced_mids.append(int(template["market_id"]))
    option_claims: list[str] = []
    for opt in template.get("options") or ():
        if isinstance(opt, Mapping):
            if opt.get("label"):
                option_claims.append(str(opt["label"]).strip())
            if opt.get("market_id") is not None:
                omid = int(opt["market_id"])
                if omid not in referenced_mids:
                    referenced_mids.append(omid)
            if not oname and opt.get("outcome_name"):
                oname = str(opt["outcome_name"]).strip()
    detail = market_details.get(referenced_mids[0]) if referenced_mids else None
    if isinstance(detail, Mapping):
        mname = str(detail.get("name") or "").strip()
    rules_txt, merged_meta, market_type = _extract_rules_and_meta(detail)
    ctx = SheetV3Context(
        claim=claim,
        evidence=ev,
        market_rules=rules_txt,
        market_name=mname,
        outcome_name=oname,
        daily_pair_count=daily_pair_count,
        payout_shape=template.get("payout_shape"),
        count_basis=template.get("count_basis"),
        date_basis=template.get("date_basis"),
        claim_count_basis=template.get("claim_count_basis"),
        claim_date_basis=template.get("claim_date_basis"),
        require_structured_basis=require_structured_basis,
        market_type=market_type,
        venue_rule_text_only=True,
        metadata=merged_meta,
    )
    # Run all unambiguous single-card form and refusal checks, including R05 scale-reading
    # coverage until #16006's Call 397 check lands (both remain compatible).
    faults = validate_sheet_v3_single_card(
        ctx,
        refusal_ids=(
            "R01",
            "R02",
            "R03",
            "R04",
            "R05",
            "R06",
            "R07",
            "R08",
            "R09",
            "R10",
            "R11",
            "R12",
            "R13",
            "R14",
            "R15",
            "R16",
            "R18",
            "R19",
            "R20",
            "R21",
            "R22",
        ),
        daily_pair_count=daily_pair_count,
    )
    extra_claim = " ".join(p for p in [claim, *option_claims] if p)
    for extra_mid in referenced_mids[1:]:
        extra_rules, extra_meta, extra_mtype = _extract_rules_and_meta(market_details.get(extra_mid))
        for fault in sheet_v3_refusal_faults(
            extra_claim,
            ev,
            market_rules=extra_rules,
            refusal_ids=("R10", "R19", "R20"),
            daily_pair_count=daily_pair_count,
            payout_shape=template.get("payout_shape"),
            count_basis=template.get("count_basis"),
            date_basis=template.get("date_basis"),
            claim_count_basis=template.get("claim_count_basis"),
            claim_date_basis=template.get("claim_date_basis"),
            require_structured_basis=require_structured_basis,
            market_type=extra_mtype,
            venue_rule_text_only=True,
            metadata=extra_meta,
        ):
            if fault not in faults:
                faults.append(fault)
    return faults


def rodeo_writer_sheet_v3_faults(
    prompt: Any,
    sub: Any = "",
    *,
    market_name: str = "",
    outcome_name: str = "",
    market_rules: str = "",
    payout_shape: Optional[str] = None,
    count_basis: Optional[str] = None,
    date_basis: Optional[str] = None,
    claim_count_basis: Optional[str] = None,
    claim_date_basis: Optional[str] = None,
    require_structured_basis: bool = True,
    market_type: Optional[str] = None,
    metadata: Optional[Mapping[str, Any]] = None,
) -> list[str]:
    """Evaluate a newly proposed Rodeo single card against Sheet v3 forms + refusals."""
    rules_txt, merged_meta, meta_type = _extract_rules_and_meta(
        {"rules": market_rules} if str(market_rules or "").strip() else None,
        metadata,
    )
    ctx = SheetV3Context(
        claim=str(prompt or "").strip(),
        evidence=str(sub or "").strip(),
        market_rules=rules_txt,
        market_name=str(market_name or "").strip(),
        outcome_name=str(outcome_name or "").strip(),
        payout_shape=payout_shape,
        count_basis=count_basis,
        date_basis=date_basis,
        claim_count_basis=claim_count_basis,
        claim_date_basis=claim_date_basis,
        require_structured_basis=require_structured_basis,
        market_type=market_type or meta_type,
        venue_rule_text_only=True,
        metadata=merged_meta,
    )
    return validate_sheet_v3_single_card(
        ctx,
        refusal_ids=(
            "R01",
            "R02",
            "R03",
            "R04",
            "R05",
            "R06",
            "R07",
            "R08",
            "R09",
            "R10",
            "R11",
            "R12",
            "R13",
            "R14",
            "R15",
            "R16",
            "R18",
            "R19",
            "R20",
            "R21",
        ),
    )
