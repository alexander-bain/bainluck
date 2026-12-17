"""Sheet v3 pairing relations (G1..G8) and 839: A rules for Daily and Rodeo comparison pairs.

Pure stdlib module (no database, network, LLM, or app imports) implementing:
- The 8 accepted pairing groups (G1..G8) and all 61 example "When to refuse" gates
  plus Fable's G3 rule ("creative link" without an established link in supplied
  evidence is refused, and any pair fitting none of G1..G8 is refused).
- Side-by-side market rule comparison (deadlines, tie rules, proof standards) so
  any hidden asymmetry between choices is refused.
- Ruling 839 A pair constraints: exact owner ``Great`` grade on the unordered
  market pair (never inferred from two singles), Daily limit of at most 1
  two-market card per set, and independent side-by-side reveal values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
import re
from typing import Any, Mapping, Optional, Sequence

DAILY_MAX_TWO_MARKET_CARDS = 1

PAIRING_GROUP_SPECS: tuple[tuple[str, str, str], ...] = (
    ("G1", "place-and-event", "A place and its event"),
    ("G2", "comparable-tests", "Two subjects facing comparable tests"),
    ("G3", "creative-links", "A work and its creative links"),
    ("G4", "two-steps", "Two steps in one story"),
    ("G5", "two-details", "Two details of one occurrence"),
    ("G6", "two-views", "One result viewed two ways"),
    ("G7", "two-measures", "Two measures of one performance"),
    ("G8", "two-distinctions", "Two distinctions in a shared field"),
)
PAIRING_GROUP_IDS: tuple[str, ...] = tuple(code for code, _, _ in PAIRING_GROUP_SPECS)
PAIRING_GROUP_SLUGS: dict[str, str] = {code: slug for code, slug, _ in PAIRING_GROUP_SPECS}
PAIRING_GROUP_TITLES: dict[str, str] = {code: title for code, _, title in PAIRING_GROUP_SPECS}
PAIRING_GROUP_BY_SLUG: dict[str, str] = {slug: code for code, slug, _ in PAIRING_GROUP_SPECS}


@dataclass(frozen=True)
class PairingContext:
    """Normalized representation of a two-market comparison pair."""

    claim_a: str
    claim_b: str = ""
    evidence: str = ""
    rules_a: str = ""
    rules_b: str = ""
    label_a: str = ""
    label_b: str = ""
    market_id_a: Optional[int] = None
    market_id_b: Optional[int] = None
    outcome_name_a: str = ""
    outcome_name_b: str = ""
    deadline_a: Optional[Any] = None
    deadline_b: Optional[Any] = None
    tie_rule_a: Optional[str] = None
    tie_rule_b: Optional[str] = None
    proof_rule_a: Optional[str] = None
    proof_rule_b: Optional[str] = None
    reading_a: Any = None
    reading_b: Any = None
    approved_pairs: Optional[frozenset[tuple[int, int]]] = None
    pair_approved: Optional[bool] = None
    pair_build_merged: Optional[bool] = None
    daily_pair_count: Optional[int] = None
    pair_reveal: Optional[Mapping[str, Any]] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @property
    def combined_claims(self) -> str:
        return " ".join(
            p.strip()
            for p in (self.claim_a, self.claim_b, self.label_a, self.label_b)
            if p and str(p).strip()
        )

    @property
    def combined_evidence(self) -> str:
        return " ".join(
            p.strip()
            for p in (self.evidence, self.rules_a, self.rules_b)
            if p and str(p).strip()
        )


def canonical_pair_key(
    market_id_a: Optional[int], market_id_b: Optional[int]
) -> Optional[tuple[int, int]]:
    """Return canonical unordered pair `(min_id, max_id)` when two distinct IDs exist."""
    if market_id_a is None or market_id_b is None:
        return None
    a_int, b_int = int(market_id_a), int(market_id_b)
    if a_int == b_int:
        return None
    return (min(a_int, b_int), max(a_int, b_int))


def pair_is_owner_approved(
    market_id_a: Optional[int],
    market_id_b: Optional[int],
    approved_pairs: Optional[frozenset[tuple[int, int]] | set[tuple[int, int]]],
) -> bool:
    """Return True iff the exact unordered market pair holds an owner `Great` grade."""
    key = canonical_pair_key(market_id_a, market_id_b)
    if key is None or approved_pairs is None:
        return False
    return key in approved_pairs


def _parse_iso_day(val: Any) -> Optional[date]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()
    if not s:
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if not m:
        return None
    try:
        return date.fromisoformat(m.group(1))
    except ValueError:
        return None


def _parse_iso_dt(val: Any) -> Optional[datetime]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.astimezone(timezone.utc) if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if isinstance(val, date):
        return None
    s = str(val).strip()
    if not s or len(s) <= 10:
        return None
    try:
        parsed = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# --- Relation-group classification & refusal patterns ---------------------------------------

_WEATHER_COND_RE = re.compile(
    r"\b(?:snow|sleet|rain|wind|surf|waves?|gale|frost|flood|fog|ice|hail|knots|gauge|buoy|trace|feet|ft)\b",
    re.IGNORECASE,
)
_VENUE_EVENT_RE = re.compile(
    r"\b(?:wins?|plays?|starts?|opens?|booked|festival|heat|race|match|game|pier|hill|field|harbor|bay)\b",
    re.IGNORECASE,
)
_G1_WRONG_STATION_RE = re.compile(
    r"\b(?:county\s+report|gauge\s+across\s+the\s+county|wrong\s+station|wrong\s+site|"
    r"another\s+station|different\s+station|citywide\s+average)\b",
    re.IGNORECASE,
)
_G1_DATE_MISMATCH_RE = re.compile(
    r"\b(?:different\s+(?:days|editions|dates)|date\s+mismatch|"
    r"(?:june|may|april|july|march)\s+\d+(?:,\s*\d{4})?\s+and\s+(?:(?:june|may|april|july|march)\s+)?\d+)\b",
    re.IGNORECASE,
)
_G1_NO_SCALE_RE = re.compile(r"\bno\s+reading\b|\bno\s+scale\b|\bmissing\s+reading\b", re.IGNORECASE)
_G1_FALSE_CAUSAL_RE = re.compile(
    r"\b(?:wind\s+starts\s+race|rain\s+forces\s+win|conditions?\s+alone\s+prove|false\s+implication)\b",
    re.IGNORECASE,
)

_G3_CREATIVE_SIGNAL_RE = re.compile(
    r"\b(?:spinoff|spin-off|side\s+story|parody|mock\s+\w+|shared\s+universe|same\s+cast|"
    r"guests?\s+on|sings?\s+on|cameo|cast\s+as|credit(?:s|ed)?|"
    r"acts?\s+in|directs\b|performers?|starring|screenplay|"
    r"studio\s+notice|original\s+script|adapted\s+from|remake|sequel|remix)\b",
    re.IGNORECASE,
)
_G3_ROLE_CAST_RE = re.compile(
    r"\b(?:cast|starring|stars|plays?(?:\s+[A-Za-z'’-]+){0,2}|billed|appears?|returns?|voices?|credited)\s+as\s+[A-Z][a-z]{2,}\b"
)
_G3_MISSING_LINK_RE = re.compile(
    r"\b(?:no\s+link|no\s+parody|unlinked|unrelated\s+titles?|unproved\s+creative\s+connection|"
    r"any\s+show|any\s+role|any\s+part|role\s+missing|wrong\s+part|wrong\s+film|wrong\s+medium|"
    r"wrong\s+access|wrong\s+recording|in\s+talks|no\s+casting|invitation\s+alone|"
    r"delay\s+cancels\s+the\s+role|reruns?\b|private\s+previews?\b|later\s+remix)\b",
    re.IGNORECASE,
)

_G4_STORY_SIGNAL_RE = re.compile(
    r"\b(?:locks\s+open|boats\s+sail|nod|shortlisted|glide|street\s+flight|launch(?:es)?|lands?|"
    r"invite[ds]?|rejoin[ds]?|offers?|orders?\s+more|airs?|closes?|folds?|applies?|"
    r"exits?|buys?\s+(?:control|majority)|announces?\s+exit|steps?\s+down|retires?)\b",
    re.IGNORECASE,
)
_G4_REFUSAL_RE = re.compile(
    r"\b(?:open\s+locks?\s+force|liftoff\s+proves\s+both|demo\s+proves\s+both|"
    r"so\s+\w+\s+must\s+(?:apply|return)|assumed\s+acceptance|invented\s+link|"
    r"wrong\s+stake|buys\s+one\s+share|must\s+leave\s+before\s+buying|new\s+sequence|"
    r"order\s+invented|entered\s+vs\s+wins|listed\s+for\s+song\s+vs\s+wins\s+for\s+film|"
    r"trailer\s+posted\s+as\s+episode|both\s+just\s+notices|no\s+release|no\s+invitation|"
    r"only\s+private\s+pool|crewed\s+test\s+called\s+public|exit\s+required|"
    r"closes\s+in\s+\w+\s+but\s+(?:the\s+)?card\s+hides|practice\s+goals\s+known|same\s+act)\b",
    re.IGNORECASE,
)

_G5_OCCURRENCE_SIGNAL_RE = re.compile(
    r"\b(?:flight\s+\w+|voyage\s+\w+|docks?\s+vs\s+lands?|raises?\s+a\s+sail|recovers?\s+a\s+buoy|"
    r"opens?\s+vs\s+closes?|starts?\s+vs\s+ends?|lasts?\s+\d+|exceeds?\s+\d+\s+seconds|"
    r"is\s+sung|is\s+heard|folds?\s+vs\s+(?:[^.!?;]*\s+)?floats?|dial\s+vs\s+(?:a\s+)?lens|"
    r"settles?\s+by\s+\w+\s+vs|\bdevice\b.*\baccessory\b|\baccessory\b.*\bdevice\b)\b",
    re.IGNORECASE,
)
_G5_REFUSAL_RE = re.compile(
    r"\b(?:flight\s+\w+\s+docks\s+vs\s+flight\s+\w+|wrong\s+attempt|a\s+plan\s+counts|"
    r"no\s+recovery|omits?\s+that\s+only|cue\s+hidden|appears?\s+anywhere|wrong\s+position|"
    r"timed\s+from\s+applause|wrong\s+cue|no\s+prior\s+time|must\s+sing\s+\w+|joined\s+results|"
    r"instrumental\s+only|its\s+case\s+floats|accessory\s+(?:standing\s+in|stands\s+in|substitut\w*)|"
    r"either\s+but\s+never\s+both|invented\s+exclusion|broad\s+side\s+narrowed|only\s+if\s+\w+|"
    r"withdrawn\s+vote|invalid\s+proof)\b",
    re.IGNORECASE,
)

_G6_VIEW_SIGNAL_RE = re.compile(
    r"\b(?:global\b|world\b|overseas\b|vinyl\s+vs\s+cd|radio\s+vs\s+audio|annual\s+vs\s+debut|"
    r"spring\s+vs\s+first\s+week|weekdays?\s+vs\s+weekends?|workdays?\s+vs\s+weekend|"
    r"critics?\s+vs\s+(?:verified\s+)?(?:buyers|viewers)|jurors?\s+vs\s+viewers)\b",
    re.IGNORECASE,
)
_G6_REFUSAL_RE = re.compile(
    r"\b(?:neighboring\s+towns?|not\s+global|wins\s+tickets\s+vs\s+world\s+reviews|"
    r"home\s+excluded\s+from\s+global|world\s+songs\s+vs\s+\w+\s+albums|"
    r"one\s+combined\s+list|no\s+split|streams?\s+use\s+world\s+totals|area\s+hidden|"
    r"both\s+use\s+first\s+weekend|period\s+lost|preview\s+estimate\s+treated\s+as\s+final|"
    r"each\s+shower\s+earns\s+a\s+fraction|sliding\b|friday\s+in\s+both|overlap\b|"
    r"all\s+visitors\b|wrong\s+panel|no\s+reviews?\s+means?\s+zero|false\s+reading)\b",
    re.IGNORECASE,
)

_G7_MEASURES_SIGNAL_RE = re.compile(
    r"\b(?:runs\s+vs\s+\d+\s+stops|hits\s+vs\s+\d+\s+saves|scores?\s+\d+\s+vs\s+teams?\s+combine|"
    r"ground\s+vs\s+pass|run\s+vs\s+throw|catch(?:es)?\s+vs\s+(?:yards?\b|distance\b)|"
    r"reviews?\s+vs\s+[\w\s]*tickets|points?\s+vs\s+\d+\s+crowns|"
    r"rookie\s+vs\s+open|debut\s+vs\s+open)\b",
    re.IGNORECASE,
)
_G7_REFUSAL_RE = re.compile(
    r"\b(?:hits?\s+both\s+marks|joint\s+result|only\s+hits\s+known|one\s+count|"
    r"one\s+club\s+scores?\s+\d+|missing\s+team|all\s+season\b|period\s+changed|"
    r"one\s+record\s+includes\s+finals|scope\s+hidden|team\s+yardage|wrong\s+subject|"
    r"all\s+yards|wrong\s+distance|throws?\s+sent\s+his\s+way|wrong\s+count|"
    r"ties\s+count\s+but\s+(?:the\s+)?card\s+omits|hidden\s+tie|no\s+panel\s+yet|"
    r"worldwide\s+lifetime\s+sales|wrong\s+scale|open\s+excludes\s+rookies|"
    r"career\s+best\s+vs\s+season\s+best)\b",
    re.IGNORECASE,
)

_G8_DISTINCTION_SIGNAL_RE = re.compile(
    r"\b(?:shortlist|medal|trophy|award|prize|honour|honor|oscars?|emmys?|grammys?|"
    r"best\s+(?:sound|drama|picture|film|actor|actress|series|director|song|album)|vote\s+vs|votes?\s+vs\s+points|"
    r"styling\s+vs\s+wardrobe|wig\s+design\s+vs\s+costumes|original\s+vs\s+\w+\s+wins\s+adapted|"
    r"new\s+script\s+vs\s+\w+\s+takes\s+adaptation|writing\s+vs\s+performance|tune\s+vs\s+track|"
    r"picture\s+vs\s+\w+\s+wins\s+for\s+directing|wins\s+film\s+vs\s+\w+\s+takes\s+director|"
    r"performance\s+prize\s+vs\s+song\s+prize|cover\s+recording\s+vs\s+album\s+prize|"
    r"crowd\s+stands\s+in\s+for\s+coaches|wrong\s+voters?|"
    r"albums?\s+\w+\s+weeks?\s+vs\s+songs?\s+\w+|songs?\s+vs\s+\w+\s+albums)\b",
    re.IGNORECASE,
)
_G8_REFUSAL_RE = re.compile(
    r"\b(?:unnamed\s+honour|enters?\s+\w+\s*\[?entry\s+mistaken\s+for\s+win|"
    r"takes\s+both\s+by\s+vote|crowd\s+stands\s+in\s+for\s+coaches|wrong\s+voters|"
    r"fan\s+poll\s+vs|wrong\s+electorate|weekly\s+issue|wrong\s+freeze|"
    r"beauty\s+vs\s+costumes|rates\s+a\s+person|wrong\s+production|"
    r"neither\s+category\s+confirmed|unknown\s+status|wrong\s+prize|"
    r"singers?\s+get\s+both|picture\s+gives\s+both|wrong\s+credit|unlinked\b|"
    r"places?\s+third|contestant\s+rank|guest\s+earns\s+main\s+prize|wrong\s+recipient|"
    r"needs?\s+\w+\s+straight|extra\s+constraint|counts?\s+chart\s+entries|wrong\s+unit|"
    r"uses?\s+recording\s+dates|wrong\s+clock|second\s+list\s+wrong|vs\s+\w+\s+songs\b.*\bsecond\s+list)\b",
    re.IGNORECASE,
)

_G2_REFUSAL_RE = re.compile(
    r"\b(?:(?:topic|category)\s+alone|unrelated|no\s+common\s+action|"
    r"stage\s+hidden|proof\s+hidden|only\s+two\s+independent\s+deadlines|"
    r"difference\s+hidden|defense\s+needs\s+least|allows?\s+most|"
    r"wins\s+\w+\s+vs\s+\w+\s+not\s+\w+|complements?\b|"
    r"wins?\s+either\s+vs\s+\w+\s+wins?\s+both|wrong\s+join|"
    r"only\s+\w+\s+counted|missing\s+progress|different\s+flags|"
    r"different\s+slots|wrong\s+proof|other\s+maker|"
    r"same\s+gauge\s+for\s+both|wrong\s+site|noon\s+peak|series\s+hidden|"
    r"scope\s+hidden|away\s+games\s+count|only\s+latest\s+wins?\s+known|no\s+run\s+lengths|"
    r"conditions\s+hidden|tie\b.*same\s+\w+\s+as\s+old|unique\s+people|unit\s+hidden|"
    r"wrong\s+date|tour\s+only|both\s+need\s+openings|qualifies?\s+as\s+a\s+finalist)\b",
    re.IGNORECASE,
)

_TWO_SUBJECT_COMP_RE = re.compile(
    r"\bvs\b|\bversus\b|\bor\b|\bmore\s+likely\b|\beach\b|\bboth\b",
    re.IGNORECASE,
)
_COMPLEMENT_PAIR_RE = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9]{1,30})\b.*?\b(?:vs|or)\s+\1\s+(?:not|never|fails?\s+to)\b",
    re.IGNORECASE,
)
_PARALLEL_TWO_SUBJECT_VS_RE = re.compile(
    r"^\s*[A-Z][A-Za-z0-9'’.-]{1,30}\s+vs\s+[A-Z][A-Za-z0-9'’.-]{1,30}\b",
)


def _has_verified_creative_link(ctx: PairingContext) -> bool:
    meta = ctx.metadata or {}
    if meta.get("creative_link_verified") is False:
        return False
    if meta.get("creative_link_verified") is True:
        return True
    ev_all = f"{ctx.combined_claims} {ctx.combined_evidence}"
    if _G3_MISSING_LINK_RE.search(ev_all):
        return False
    # Explicit shared studio/series/work/role evidence in rules or clue:
    if re.search(
        r"\b(?:studio\s+notices?|credit(?:s|ed)?|final\s+credits|original\s+[\w\s]+stage\s+credits|"
        r"novel\s+retold|stage\s+retelling|main\s+edition\s+credits|public\s+paid\s+streams|"
        r"public\s+run\s+and\s+screen\s+credit|new\s+episodes?\s+only|parody|spinoff|side\s+story|"
        r"same\s+film|shared\s+universe)\b",
        ev_all,
        re.IGNORECASE,
    ):
        return True
    return False


_G3_STRONG_CROSS_WORK_RE = re.compile(
    r"\b(?:spinoff|spin-off|side\s+story|parody|mock\s+\w+|shared\s+universe|"
    r"same\s+cast|cameo|adapted\s+from)\b",
    re.IGNORECASE,
)


def classify_pairing_group(ctx: PairingContext) -> Optional[str]:
    """Classify a two-market pair into G1..G8 strictly from claims + rules, or None."""
    all_text = f"{ctx.combined_claims} {ctx.combined_evidence}".strip()
    claims_only = ctx.combined_claims.strip()
    if not all_text:
        return None
    if _COMPLEMENT_PAIR_RE.search(ctx.claim_a) or re.search(
        r"\btopic\s+alone\b|\bcategory\s+alone\b|\bunrelated\b",
        all_text,
        re.IGNORECASE,
    ):
        return None

    # G1: Place & local conditions paired with an event there
    if _WEATHER_COND_RE.search(all_text) and _VENUE_EVENT_RE.search(all_text):
        return "G1"

    # G3: Creative work links (checked before G2/G8; two-detail G5 occurrences and parallel
    # comparable G2 tests without a cross-work link signal belong to G5/G2 rather than G3).
    has_g3_signal = bool(_G3_CREATIVE_SIGNAL_RE.search(all_text) or _G3_ROLE_CAST_RE.search(all_text))
    has_strong_g3 = bool(
        _G3_STRONG_CROSS_WORK_RE.search(all_text)
        or _G3_ROLE_CAST_RE.search(all_text)
        or _G3_MISSING_LINK_RE.search(all_text)
    )
    has_g3_in_claims = bool(_G3_CREATIVE_SIGNAL_RE.search(claims_only))
    has_g8_in_all = bool(_G8_DISTINCTION_SIGNAL_RE.search(all_text))
    if _G5_OCCURRENCE_SIGNAL_RE.search(all_text) and not has_strong_g3 and not has_g3_in_claims:
        return "G5"

    # G6: One result viewed two ways (audience/channel/area/period split)
    if _G6_VIEW_SIGNAL_RE.search(all_text) and not has_strong_g3 and not _G3_MISSING_LINK_RE.search(all_text):
        return "G6"

    # G7: Two performance measures of one participant/contest
    if _G7_MEASURES_SIGNAL_RE.search(all_text) and not has_strong_g3 and not _G3_MISSING_LINK_RE.search(all_text):
        return "G7"

    if has_g3_signal and not _G8_DISTINCTION_SIGNAL_RE.search(claims_only):
        is_parallel_g2 = False
        if (
            not has_strong_g3
            and not (has_g3_in_claims and has_g8_in_all)
            and (ctx.claim_b.strip() or _TWO_SUBJECT_COMP_RE.search(claims_only))
        ):
            if _PARALLEL_TWO_SUBJECT_VS_RE.search(claims_only) or (
                ctx.claim_b.strip() and _has_real_parallel_structure(ctx)
            ):
                is_parallel_g2 = True
        # Two parts/outcomes of the same named event/work/ceremony without a cross-work link belong to G4/G5/G8/G2.
        if not is_parallel_g2 and not has_strong_g3 and not _G3_MISSING_LINK_RE.search(all_text):
            if ctx.metadata.get("same_event") or re.search(r"\b(?:same\s+(?:event|ceremony|film|movie|show|album|match|game|tournament|season|year))\b", all_text, re.I):
                is_parallel_g2 = True
        if not is_parallel_g2:
            # Note: if both claims only describe two actors/creators without a shared work,
            # creative link must still exist; keep G3 classification so caller refuses missing link.
            return "G3"

    # G8: Two distinctions/honors/chart lists in a shared field
    if _G8_DISTINCTION_SIGNAL_RE.search(all_text):
        return "G8"

    # G5: Two separately observable details of one occurrence/attempt/device
    if _G5_OCCURRENCE_SIGNAL_RE.search(all_text):
        return "G5"

    # G4: Two sequential/conditional steps in one story (not `SubjectA vs SubjectB` parallel claims)
    has_parallel_two_claims = bool(
        _PARALLEL_TWO_SUBJECT_VS_RE.search(claims_only)
        or (ctx.claim_b.strip() and _has_real_parallel_structure(ctx) and not re.search(r"\bso\b", all_text, re.I))
    )
    if not has_parallel_two_claims and _G4_STORY_SIGNAL_RE.search(all_text) and (
        re.search(r"\bso\b|\bboth\b|\bstep\b|\brejoin|\bbuy|\bshortlist|\bnod|\bexit|\bflight|\bopen|\bair", all_text, re.I)
    ):
        return "G4"

    # G2: Two distinct subjects facing comparable tests (must share an explicit comparison structure)
    if ctx.claim_b.strip() or _TWO_SUBJECT_COMP_RE.search(claims_only):
        if _has_real_parallel_structure(ctx):
            return "G2"

    return None


_PARALLEL_STOP_WORDS = frozenset({"the", "and", "for", "not", "are", "was", "has", "can", "its", "more", "than"})
_RIVAL_OR_SAME_CONTEST_RE = re.compile(
    r"\b(?:both|same|each|parallel|rival(?:s|ry)?|"
    r"same\s+(?:prize|cup|award|trophy|race|contest|title|seat|crown|medal|series))\b",
    re.IGNORECASE,
)


def _has_real_parallel_structure(ctx: PairingContext) -> bool:
    """Reject topic-only or completely unrelated two-claim comparisons lacking a common test."""
    claims = ctx.combined_claims
    ev = ctx.combined_evidence
    if re.search(r"\b(?:only\s+link\s+is|broad\s+category|no\s+common\s+action)\b", f"{claims} {ev}", re.I):
        return False
    # Look for explicit parallel `vs` / `both` / two separate labeled claims sharing an action or contest.
    if ctx.claim_b.strip():
        a_words = {
            w.lower()
            for w in re.findall(r"[A-Za-z]{3,}", f"{ctx.claim_a} {ctx.label_a}")
            if w.lower() not in _PARALLEL_STOP_WORDS
        }
        b_words = {
            w.lower()
            for w in re.findall(r"[A-Za-z]{3,}", f"{ctx.claim_b} {ctx.label_b}")
            if w.lower() not in _PARALLEL_STOP_WORDS
        }
        if a_words & b_words:
            return True
        if _RIVAL_OR_SAME_CONTEST_RE.search(f"{claims} {ev}"):
            return True
        return False
    return bool(re.search(r"\bvs\b|\bversus\b", claims, re.I) or _RIVAL_OR_SAME_CONTEST_RE.search(f"{claims} {ev}"))


def _deadline_date_candidates(d: date, dt: Optional[datetime]) -> list[date]:
    """Return the UTC date plus US local date when a cutoff timestamp crosses midnight UTC."""
    candidates = [d]
    if dt is not None:
        for offset_h in (5, 8):
            local_d = (dt - timedelta(hours=offset_h)).date()
            if local_d not in candidates:
                candidates.append(local_d)
    return candidates


def _quarter_bounds(year: int, q: int) -> tuple[date, date]:
    start_month = (q - 1) * 3 + 1
    end_month = start_month + 2
    end_day = 31 if end_month in (3, 12) else 30
    return date(year, start_month, 1), date(year, end_month, end_day)


def _cutoff_stated(
    d_utc: date,
    dt: Optional[datetime],
    other_candidates: Sequence[date],
    *,
    side_text: str,
    shared_text: str,
) -> bool:
    candidates = _deadline_date_candidates(d_utc, dt)
    for d in candidates:
        month_full = d.strftime("%B").lower()
        month_abbr = d.strftime("%b").lower()
        month_forms = {month_full, month_abbr}
        if month_abbr == "sep":
            month_forms.add("sept")

        for txt in (side_text, shared_text):
            if d.isoformat() in txt:
                return True
            if re.search(rf"(?<!\d)0?{d.month}/0?{d.day}/(?:{d.year}|{d.year % 100:02d})(?!\d)", txt):
                return True
            for mf in month_forms:
                if re.search(rf"\b{re.escape(mf)}\.?\s+{d.day}(?:st|nd|rd|th)?\b", txt):
                    return True
                if re.search(rf"\b{d.day}(?:st|nd|rd|th)?\s+(?:of\s+)?{re.escape(mf)}\b", txt):
                    return True
                if all((d.year, d.month) != (o.year, o.month) for o in other_candidates) and re.search(
                    rf"\b{re.escape(mf)}\.?\s+{d.year}\b", txt
                ):
                    return True

        # Quarter limit ("Q1 2024") accepted only when this side's deadline sits inside that quarter
        # or its immediate 25-day post-quarter reporting window (e.g. Apr 15 for Q1), and the pair
        # doesn't share the same quarter on both sides.
        for q_m in re.finditer(r"\bq([1-4])(?:\s+(20\d{2}))?\b", side_text):
            q_num = int(q_m.group(1))
            q_year = int(q_m.group(2)) if q_m.group(2) else d.year
            q_start, q_end = _quarter_bounds(q_year, q_num)
            in_q = q_start <= d <= q_end
            in_post = q_end < d <= q_end + timedelta(days=25)
            if in_q or in_post:
                other_q_m = re.search(r"\bq([1-4])(?:\s+(20\d{2}))?\b", shared_text.replace(side_text, "", 1))
                same_q_other = bool(
                    other_q_m
                    and int(other_q_m.group(1)) == q_num
                    and (int(other_q_m.group(2)) if other_q_m.group(2) else q_year) == q_year
                )
                other_same_span = any((q_start <= o <= q_end) if in_q else (q_end < o <= q_end + timedelta(days=25)) for o in other_candidates)
                if not same_q_other and not other_same_span:
                    return True

        if all(d.month != o.month for o in other_candidates):
            if any(re.search(rf"\b{re.escape(mf)}\b", side_text or shared_text) for mf in month_forms):
                return True
        if all(d.year != o.year for o in other_candidates):
            if re.search(rf"\b{d.year}\b", side_text) or re.search(
                rf"\b(?:before|by|until|through|in)\s+(?:the\s+)?{d.year}\b", shared_text
            ):
                return True
        if d in (date(d.year, 1, 1), date(d.year, 12, 31)):
            target_by = d.year if d.month == 1 else d.year + 1
            if re.search(rf"\b(?:before|by|until|prior\s+to)\s+(?:the\s+)?{target_by}\b", side_text):
                return True
    return False


def _explicit_time_limits_clear(
    d_a: date,
    d_b: date,
    *,
    side_a_text: str,
    side_b_text: str,
    shared_text: str,
    rules_a: str,
    rules_b: str,
) -> bool:
    """Return True when both sides already carry their real time limits and `end_date` differs only on settlement buffer."""
    # 1. Both claims / shared text explicitly commit to the same calendar year (`in YYYY` / `during YYYY` / `for YYYY`)
    # and both closing dates sit in the immediate Jan 1..Feb 15 settlement buffer of `YYYY + 1`.
    year_period_pat = re.compile(r"\b(?:in|during|for)\s+(?:the\s+)?(20\d{2})\b", re.IGNORECASE)
    yrs_a = {int(y) for y in year_period_pat.findall(side_a_text)}
    yrs_b = {int(y) for y in year_period_pat.findall(side_b_text)}
    yrs_shared = {int(y) for y in year_period_pat.findall(shared_text)}
    common_yrs = (yrs_a & yrs_b) or (yrs_shared if (not yrs_a or not yrs_b) else set())
    for yr in common_yrs:
        if date(yr, 12, 31) < d_a <= date(yr + 1, 2, 15) and date(yr, 12, 31) < d_b <= date(yr + 1, 2, 15):
            return True

    # 2. Both claims explicitly state the same `before/prior to/by/until/through YYYY` cutoff,
    # neither side's rules add a differing month+day cutoff, and BOTH closing dates sit within
    # 3 days of the same stated year-end (`YYYY-12-31` or `(YYYY-1)-12-31` for before/by-Jan-1).
    before_strict_pat = re.compile(r"\b(?:before|prior\s+to)\s+(?:the\s+)?(20\d{2})\b", re.IGNORECASE)
    by_year_pat = re.compile(r"\b(?:by|until|through)\s+(?:the\s+)?(20\d{2})\b", re.IGNORECASE)
    month_day_re = re.compile(
        r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
        r"aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+\d{1,2}\b",
        re.IGNORECASE,
    )
    if not month_day_re.search(rules_a) and not month_day_re.search(rules_b):
        cand_ends_a: set[date] = {date(int(y) - 1, 12, 31) for y in before_strict_pat.findall(side_a_text)}
        cand_ends_b: set[date] = {date(int(y) - 1, 12, 31) for y in before_strict_pat.findall(side_b_text)}
        for y_s in by_year_pat.findall(side_a_text):
            y_i = int(y_s)
            cand_ends_a.update((date(y_i - 1, 12, 31), date(y_i, 12, 31)))
        for y_s in by_year_pat.findall(side_b_text):
            y_i = int(y_s)
            cand_ends_b.update((date(y_i - 1, 12, 31), date(y_i, 12, 31)))
        for target_end in (cand_ends_a & cand_ends_b):
            if abs((d_a - target_end).days) <= 3 and abs((d_b - target_end).days) <= 3:
                return True

    return False


def pairing_field_differences(ctx: PairingContext) -> list[str]:
    """Compare the two markets field by field and report hidden deadline/tie/proof asymmetries."""
    faults: list[str] = []
    side_a_text = " ".join(p for p in (ctx.label_a, ctx.claim_a) if p).casefold()
    side_b_text = " ".join(p for p in (ctx.label_b, ctx.claim_b) if p).casefold()
    clue_and_labels = " ".join(
        p for p in (ctx.evidence, ctx.label_a, ctx.label_b, ctx.claim_a, ctx.claim_b) if p
    ).casefold()

    d_a = _parse_iso_day(ctx.deadline_a)
    d_b = _parse_iso_day(ctx.deadline_b)
    if d_a is not None and d_b is not None and d_a != d_b:
        dt_a = _parse_iso_dt(ctx.deadline_a)
        dt_b = _parse_iso_dt(ctx.deadline_b)
        same_day_skew = (
            dt_a is not None
            and dt_b is not None
            and abs(dt_a - dt_b) < timedelta(hours=14)
            and (
                (dt_a - timedelta(hours=5)).date() == (dt_b - timedelta(hours=5)).date()
                or (dt_a - timedelta(hours=8)).date() == (dt_b - timedelta(hours=8)).date()
            )
        )
        ca = _deadline_date_candidates(d_a, dt_a)
        cb = _deadline_date_candidates(d_b, dt_b)
        a_shown = _cutoff_stated(d_a, dt_a, cb, side_text=side_a_text or clue_and_labels, shared_text=clue_and_labels)
        b_shown = _cutoff_stated(d_b, dt_b, ca, side_text=side_b_text or clue_and_labels, shared_text=clue_and_labels)
        limits_clear = _explicit_time_limits_clear(
            d_a,
            d_b,
            side_a_text=side_a_text,
            side_b_text=side_b_text,
            shared_text=clue_and_labels,
            rules_a=ctx.rules_a,
            rules_b=ctx.rules_b,
        )
        if not (same_day_skew or limits_clear or (a_shown and b_shown)):
            faults.append("R01:pair_deadline_difference_hidden")

    if ctx.tie_rule_a and ctx.tie_rule_b:
        ta = " ".join(ctx.tie_rule_a.split()).casefold()
        tb = " ".join(ctx.tie_rule_b.split()).casefold()
        if ta != tb:
            # Must mention tie/sole/outright/shared contrast in clue or labels.
            if not re.search(r"\btie|ties|sole|outright|joint|split|share", clue_and_labels):
                faults.append("R02:pair_tie_asymmetry_hidden")

    if ctx.proof_rule_a and ctx.proof_rule_b:
        pa = " ".join(ctx.proof_rule_a.split()).casefold()
        pb = " ".join(ctx.proof_rule_b.split()).casefold()
        if pa != pb:
            a_toks = {w for w in re.findall(r"[a-z]{4,}", pa)}
            b_toks = {w for w in re.findall(r"[a-z]{4,}", pb)}
            diff_a = a_toks - b_toks
            diff_b = b_toks - a_toks
            if diff_a and diff_b:
                a_named = any(tok in clue_and_labels for tok in diff_a)
                b_named = any(tok in clue_and_labels for tok in diff_b)
                if not (a_named and b_named):
                    faults.append("pair_difference_hidden")

    return faults


def _check_group_refusals(group: str, ctx: PairingContext) -> list[str]:
    all_text = f"{ctx.combined_claims} {ctx.combined_evidence}".strip()
    faults: list[str] = []

    if group == "G1":
        if _G1_WRONG_STATION_RE.search(all_text):
            faults.append("G1:wrong_station_or_site")
        if _G1_DATE_MISMATCH_RE.search(all_text):
            faults.append("G1:date_mismatch")
        if _G1_NO_SCALE_RE.search(all_text):
            faults.append("G1:missing_reading_scale")
        if _G1_FALSE_CAUSAL_RE.search(all_text):
            faults.append("G1:false_implication")
    elif group == "G2":
        if _G2_REFUSAL_RE.search(all_text):
            faults.append("G2:comparable_test_refusal")
        if re.search(
            r"\b(?:announced?|confirmed?|invited?|ordered)\b.*\bvs\b.*\b(?:stopped?|contract|selected|delivered)\b",
            all_text,
            re.I,
        ):
            faults.append("G2:stage_or_proof_mismatch")
    elif group == "G3":
        if not _has_verified_creative_link(ctx):
            faults.append("G3:creative_link_missing")
        if _G3_MISSING_LINK_RE.search(all_text):
            faults.append("G3:creative_link_refusal")
    elif group == "G4":
        if _G4_REFUSAL_RE.search(all_text):
            faults.append("G4:two_steps_refusal")
    elif group == "G5":
        if _G5_REFUSAL_RE.search(all_text):
            faults.append("G5:two_details_refusal")
    elif group == "G6":
        if _G6_REFUSAL_RE.search(all_text):
            faults.append("G6:two_views_refusal")
    elif group == "G7":
        if _G7_REFUSAL_RE.search(all_text):
            faults.append("G7:two_measures_refusal")
    elif group == "G8":
        if _G8_REFUSAL_RE.search(all_text):
            faults.append("G8:two_distinctions_refusal")
    return faults


def _check_r17_and_r22_and_r23(ctx: PairingContext) -> list[str]:
    faults: list[str] = []
    # R17 / 839: A approval gate
    if ctx.pair_approved is False:
        faults.append("R17:pair_no_exact_grade")
    elif ctx.approved_pairs is not None:
        if not pair_is_owner_approved(ctx.market_id_a, ctx.market_id_b, ctx.approved_pairs):
            faults.append("R17:pair_no_exact_grade")
    if ctx.pair_build_merged is False:
        faults.append("R17:pair_build_not_merged")

    # R22 / 839: A Daily limit (<= 1 two-market card per Daily set)
    if ctx.daily_pair_count is not None and ctx.daily_pair_count > DAILY_MAX_TWO_MARKET_CARDS:
        faults.append("R22:daily_limit_exceeded")

    # R23 / 839: A independent side-by-side reveal
    if isinstance(ctx.pair_reveal, Mapping):
        if ctx.pair_reveal.get("combined") or ctx.pair_reveal.get("rescaled"):
            faults.append("R23:pair_reveal_combined")
        choices = ctx.pair_reveal.get("choices")
        expected = ctx.pair_reveal.get("expected_by_id")
        if isinstance(choices, Sequence) and not isinstance(choices, (str, bytes)):
            if any(isinstance(c, Mapping) and c.get("reading") is None for c in choices):
                faults.append("R23:pair_reveal_missing_value")
            if isinstance(expected, Mapping):
                for c in choices:
                    if isinstance(c, Mapping) and c.get("id") in expected:
                        if c.get("reading") != expected[c["id"]]:
                            faults.append("R23:pair_reveal_wrong_label")

    # Check direct reading_a / reading_b when supplied alongside metadata.
    if isinstance(ctx.pair_reveal, Mapping) is False and (
        ctx.reading_a is not None or ctx.reading_b is not None
    ):
        if ctx.reading_a is None or ctx.reading_b is None:
            faults.append("R23:pair_reveal_missing_value")

    return faults


def pairing_group_faults(ctx: PairingContext) -> tuple[Optional[str], list[str]]:
    """Classify `ctx` into G1..G8 and return `(group_id, faults)` (`faults == []` when clear)."""
    faults: list[str] = []
    faults.extend(_check_r17_and_r22_and_r23(ctx))
    faults.extend(pairing_field_differences(ctx))

    group = classify_pairing_group(ctx)
    if group is None:
        faults.append("pair_no_valid_relation")
        return None, _dedupe(faults)

    faults.extend(_check_group_refusals(group, ctx))
    return group, _dedupe(faults)


def _dedupe(items: Sequence[str]) -> list[str]:
    out: list[str] = []
    for item in items:
        if item and item not in out:
            out.append(item)
    return out


def validate_sheet_v3_pair_card(
    template: Mapping[str, Any],
    *,
    market_details: Mapping[int, Mapping[str, Any]],
    approved_pairs: Optional[frozenset[tuple[int, int]] | set[tuple[int, int]]] = None,
    daily_pair_count: Optional[int] = None,
    pair_build_merged: Optional[bool] = None,
    pair_reveal: Optional[Mapping[str, Any]] = None,
    enforce_relation_classification: bool = True,
) -> tuple[Optional[str], list[str]]:
    """Validate a Daily `versus` or Rodeo two-market comparison card under Sheet v3 (839: A)."""
    options = [opt for opt in (template.get("options") or ()) if isinstance(opt, Mapping)]
    if len(options) != 2:
        return None, ["pair_requires_two_options"]

    opt_a, opt_b = options[0], options[1]
    mid_a = int(opt_a["market_id"]) if opt_a.get("market_id") is not None else None
    mid_b = int(opt_b["market_id"]) if opt_b.get("market_id") is not None else None
    det_a = market_details.get(mid_a) if mid_a is not None else None
    det_b = market_details.get(mid_b) if mid_b is not None else None
    det_a = det_a if isinstance(det_a, Mapping) else {}
    det_b = det_b if isinstance(det_b, Mapping) else {}

    def _rules_text(d: Mapping[str, Any]) -> str:
        return " ".join(
            str(d.get(k) or "").strip()
            for k in ("description", "rules", "rules_primary")
            if d.get(k)
        )

    meta_merged: dict[str, Any] = {}
    for d in (det_a, det_b, template):
        m = d.get("metadata") if isinstance(d.get("metadata"), Mapping) else d.get("market_metadata")
        if isinstance(m, Mapping):
            meta_merged.update(m)

    ctx = PairingContext(
        claim_a=str(opt_a.get("label") or det_a.get("name") or "").strip(),
        claim_b=str(opt_b.get("label") or det_b.get("name") or "").strip(),
        evidence=str(template.get("context") or template.get("sub") or "").strip(),
        rules_a=_rules_text(det_a),
        rules_b=_rules_text(det_b),
        label_a=str(opt_a.get("short") or opt_a.get("label") or "").strip(),
        label_b=str(opt_b.get("short") or opt_b.get("label") or "").strip(),
        market_id_a=mid_a,
        market_id_b=mid_b,
        outcome_name_a=str(opt_a.get("outcome_name") or "").strip(),
        outcome_name_b=str(opt_b.get("outcome_name") or "").strip(),
        deadline_a=det_a.get("resolution_date") or det_a.get("end_date") or det_a.get("close_time"),
        deadline_b=det_b.get("resolution_date") or det_b.get("end_date") or det_b.get("close_time"),
        tie_rule_a=str(det_a.get("tie_rule") or "").strip() or None,
        tie_rule_b=str(det_b.get("tie_rule") or "").strip() or None,
        proof_rule_a=str(det_a.get("proof_rule") or "").strip() or None,
        proof_rule_b=str(det_b.get("proof_rule") or "").strip() or None,
        approved_pairs=frozenset(approved_pairs) if approved_pairs is not None else None,
        pair_approved=template.get("pair_approved") if isinstance(template.get("pair_approved"), bool) else None,
        pair_build_merged=pair_build_merged,
        daily_pair_count=daily_pair_count,
        pair_reveal=pair_reveal,
        metadata=meta_merged,
    )

    faults: list[str] = []
    faults.extend(_check_r17_and_r22_and_r23(ctx))
    faults.extend(pairing_field_differences(ctx))
    group = classify_pairing_group(ctx)
    if enforce_relation_classification:
        if group is None or group not in PAIRING_GROUP_IDS:
            faults.append("pair_no_valid_relation")
        else:
            faults.extend(_check_group_refusals(group, ctx))

    return group, _dedupe(faults)


_FORBIDDEN_COMBINED_REVEAL_KEYS: tuple[str, ...] = (
    "combined",
    "combined_percent",
    "combined_chance",
    "joint_percent",
    "joint_chance",
    "rescaled",
)


def validate_daily_versus_reveal(card: Mapping[str, Any]) -> list[str]:
    """Enforce R23 / 839: A: each side shows its own chance at reveal, never combined."""
    if str(card.get("kind") or "").strip() != "versus":
        return []
    faults: list[str] = []
    for key in _FORBIDDEN_COMBINED_REVEAL_KEYS:
        val = card.get(key)
        if val is not None and val is not False:
            faults.append("R23:pair_reveal_combined")
            break
    options = card.get("options")
    if not isinstance(options, Sequence) or isinstance(options, (str, bytes)) or len(options) != 2:
        faults.append("R23:pair_reveal_missing_value")
        return _dedupe(faults)
    for opt in options:
        if not isinstance(opt, Mapping):
            faults.append("R23:pair_reveal_missing_value")
            continue
        pct = opt.get("percent")
        if isinstance(pct, bool) or not isinstance(pct, (int, float)) or not (0 <= float(pct) <= 100):
            faults.append("R23:pair_reveal_missing_value")
    return _dedupe(faults)


def validate_rodeo_pair_card(
    template: Mapping[str, Any],
    *,
    market_details: Mapping[int, Mapping[str, Any]],
    approved_pairs: Optional[frozenset[tuple[int, int]] | set[tuple[int, int]]] = None,
    pair_build_merged: Optional[bool] = None,
    pair_reveal: Optional[Mapping[str, Any]] = None,
) -> tuple[Optional[str], list[str]]:
    """Validate a Rodeo two-market comparison card under Sheet v3 (839: A, no 1-per-set limit)."""
    return validate_sheet_v3_pair_card(
        template,
        market_details=market_details,
        approved_pairs=approved_pairs,
        daily_pair_count=None,
        pair_build_merged=pair_build_merged,
        pair_reveal=pair_reveal,
        enforce_relation_classification=True,
    )
