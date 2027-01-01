"""Pure-Python learned taste and relational synergy scorer (zero LLM/network calls).

Trained offline on founder single-market, combination, and Wave 11 judgments
(see ``tools/research_loop/train_live_taste_model.py``). Applies continuous soft
scoring — never brittle category hard-bans — so obscure standalone jargon
(e.g., ``Eli Lilly says 'ESMO'``, ``BAFTA Make Up & Hair``, obscure single-player
regular-season stat props) naturally sinks, while recognizable standalone stories
and witty relational comparisons (e.g., ``Apple mentions Google`` vs.
``Google mentions Apple``, or ``Netflix mentions football`` vs. ``Taylor Swift``)
rise cleanly.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Sequence

WEIGHTS_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "ranking"
    / "live_taste_weights_v1.json"
)
HASH_BUCKETS = 512
LIVE_TASTE_SCORING_ENABLED_ENV = "LIVE_TASTE_SCORING_ENABLED"


def is_live_taste_scoring_enabled() -> bool:
    """Read the default-on ranking switch each time so an opt-out takes effect immediately."""
    return os.getenv(LIVE_TASTE_SCORING_ENABLED_ENV, "").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }

# Broadly recognized household people, companies, franchises, leagues, awards, and topics.
# Used as a continuous familiarity feature (NOT a filter or allowlist).
_HOUSEHOLD_ENTITY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("apple", re.compile(r"\bapple\b", re.IGNORECASE)),
    ("google", re.compile(r"\b(?:google|alphabet|gemini)\b", re.IGNORECASE)),
    ("netflix", re.compile(r"\bnetflix\b", re.IGNORECASE)),
    ("openai", re.compile(r"\b(?:openai|chatgpt|sam altman)\b", re.IGNORECASE)),
    ("anthropic", re.compile(r"\b(?:anthropic|claude)\b", re.IGNORECASE)),
    ("nvidia", re.compile(r"\bnvidia\b", re.IGNORECASE)),
    ("tesla", re.compile(r"\btesla\b", re.IGNORECASE)),
    ("spacex", re.compile(r"\bspacex\b", re.IGNORECASE)),
    ("meta", re.compile(r"\b(?:meta|instagram|facebook|zuckerberg)\b", re.IGNORECASE)),
    ("amazon", re.compile(r"\bamazon\b", re.IGNORECASE)),
    ("microsoft", re.compile(r"\bmicrosoft\b", re.IGNORECASE)),
    ("disney", re.compile(r"\bdisney\b", re.IGNORECASE)),
    ("tiktok", re.compile(r"\btiktok\b", re.IGNORECASE)),
    ("uber", re.compile(r"\buber\b", re.IGNORECASE)),
    ("taylor_swift", re.compile(r"\btaylor swift\b", re.IGNORECASE)),
    ("elon_musk", re.compile(r"\b(?:elon musk|musk)\b", re.IGNORECASE)),
    ("trump", re.compile(r"\b(?:donald trump|trump)\b", re.IGNORECASE)),
    ("biden", re.compile(r"\bbiden\b", re.IGNORECASE)),
    ("harris", re.compile(r"\bkamala harris\b", re.IGNORECASE)),
    ("fed", re.compile(r"\b(?:federal reserve|fed rate|interest rate|jerome powell|fomc)\b", re.IGNORECASE)),
    ("recession", re.compile(r"\brecession\b", re.IGNORECASE)),
    ("inflation", re.compile(r"\binflation\b", re.IGNORECASE)),
    ("tariffs", re.compile(r"\btariffs?\b", re.IGNORECASE)),
    ("super_bowl", re.compile(r"\bsuper bowl\b", re.IGNORECASE)),
    ("nfl", re.compile(r"\bnfl\b", re.IGNORECASE)),
    ("nba", re.compile(r"\bnba\b", re.IGNORECASE)),
    ("mlb", re.compile(r"\b(?:mlb|world series)\b", re.IGNORECASE)),
    ("world_cup", re.compile(r"\bworld cup\b", re.IGNORECASE)),
    ("march_madness", re.compile(r"\b(?:march madness|final four)\b", re.IGNORECASE)),
    ("football", re.compile(r"\bfootball\b", re.IGNORECASE)),
    ("soccer", re.compile(r"\bsoccer\b", re.IGNORECASE)),
    ("basketball", re.compile(r"\bbasketball\b", re.IGNORECASE)),
    ("baseball", re.compile(r"\bbaseball\b", re.IGNORECASE)),
    ("olympics", re.compile(r"\bolympics?\b", re.IGNORECASE)),
    ("oscars", re.compile(r"\b(?:oscars?|academy awards?)\b", re.IGNORECASE)),
    ("grammys", re.compile(r"\bgrammys?\b", re.IGNORECASE)),
    ("emmys", re.compile(r"\bemmys?\b", re.IGNORECASE)),
    ("golden_globes", re.compile(r"\bgolden globes?\b", re.IGNORECASE)),
    ("gta", re.compile(r"\b(?:gta\s*(?:6|vi)|grand theft auto)\b", re.IGNORECASE)),
    ("artemis", re.compile(r"\b(?:artemis|moon landing|mars)\b", re.IGNORECASE)),
    ("christopher_nolan", re.compile(r"\b(?:christopher nolan|nolan|odyssey|dune)\b", re.IGNORECASE)),
    ("ohtani", re.compile(r"\bohtani\b", re.IGNORECASE)),
    ("mahomes", re.compile(r"\bmahomes\b", re.IGNORECASE)),
    ("lebron", re.compile(r"\blebron\b", re.IGNORECASE)),
    ("curry", re.compile(r"\bsteph(?:en)? curry\b", re.IGNORECASE)),
    ("wembanyama", re.compile(r"\bwembanyama\b", re.IGNORECASE)),
    ("jokic", re.compile(r"\bjoki[cć]\b", re.IGNORECASE)),
    ("messi", re.compile(r"\bmessi\b", re.IGNORECASE)),
    ("ronaldo", re.compile(r"\bronaldo\b", re.IGNORECASE)),
    ("star_wars", re.compile(r"\bstar wars\b", re.IGNORECASE)),
    ("marvel", re.compile(r"\bmarvel\b", re.IGNORECASE)),
    ("ipo", re.compile(r"\bipo\b", re.IGNORECASE)),
    ("ai", re.compile(r"\b(?:agi|ai model|superintelligence)\b", re.IGNORECASE)),
    ("buffalo_bills", re.compile(r"\bbuffalo bills\b", re.IGNORECASE)),
    ("stanley_cup", re.compile(r"\bstanley cup\b", re.IGNORECASE)),
    ("kansas_city", re.compile(r"\b(?:chiefs|kansas city)\b", re.IGNORECASE)),
    ("lakers", re.compile(r"\blakers\b", re.IGNORECASE)),
    ("celtics", re.compile(r"\bceltics\b", re.IGNORECASE)),
    ("yankees", re.compile(r"\byankees\b", re.IGNORECASE)),
    ("dodgers", re.compile(r"\bdodgers\b", re.IGNORECASE)),
    ("holiday", re.compile(r"\b(?:christmas|thanksgiving|halloween|new year)\b", re.IGNORECASE)),
    ("free_trial", re.compile(r"\bfree trial\b", re.IGNORECASE)),
    ("delivery", re.compile(r"\bdelivery\b", re.IGNORECASE)),
)

_HEADLINE_AWARD_RE = re.compile(
    r"\b(?:best picture|best film|best director|leading actor|leading actress|"
    r"best actor|best actress|supporting actor|supporting actress|album of the year|"
    r"song of the year|record of the year|most valuable player|mvp|champion|championship|"
    r"super bowl|world series|nba finals|stanley cup|heisman)\b",
    re.IGNORECASE,
)

_SUB_CRAFT_AWARD_RE = re.compile(
    r"\b(?:make[\s-]*up\s*(?:&|and)\s*hair|hairstyling|production design|costume design|"
    r"sound mixing|sound editing|best sound|film editing|british short|short film|"
    r"short animation|casting|special visual effects|visual effects|cinematography|"
    r"original score|documentary short|live action short|animated short|"
    r"makeup and hairstyling|technical achievement)\b",
    re.IGNORECASE,
)

_SPEAKER_CONNECTOR = r"(?:of|the|and|for|in|at|on|de|la|van|von)"
_SPEAKER_WORD = r"[A-Z][A-Za-z0-9'&.\-]*"
_SPEAKER_NAME = (
    rf"{_SPEAKER_WORD}(?:\s+(?:{_SPEAKER_CONNECTOR}\s+)?{_SPEAKER_WORD}){{0,11}}"
)

_MENTION_MARKET_RE = re.compile(
    rf"(?:^\s*(?:(?:will|does|did|would|could|can|might)\s+)?(?P<subject>{_SPEAKER_NAME})\s+"
    r"(?:mention|mentions|say|says|uttered?|reference|references)\s+"
    r"['\"“”‘’]?(?P<target>[A-Za-z0-9][A-Za-z0-9\s'&.\-]{1,60}?)['\"“”‘’]?"
    r"(?:\s+(?:on|during|in|at)\b|\?|$))"
    rf"|(?:^\s*['\"“”‘’]?(?P<lead_term>[A-Za-z0-9][A-Za-z0-9\s'&.\-]{1,60}?)['\"“”‘’]?\s*[—–-]\s*"
    rf"what\s+will\s+(?P<lead_subj>{_SPEAKER_NAME})\s+"
    r"(?:say|mention)\b)",
    re.IGNORECASE,
)

_EARNINGS_MENTION_RE = re.compile(
    r"\b(?:earnings call|what will .+ say during|mention(?:s|ed)?|say\s+['\"“‘])",
    re.IGNORECASE,
)

# Acronym or clinical/finance buzzword jargon (e.g., ESMO, EBITDA, ASCO, PDUFA).
_OBSCURE_JARGON_TERM_RE = re.compile(
    r"\b(?:ESMO|ASCO|EBITDA|CAPEX|OPEX|ARR|NRR|PDUFA|B2B|EMEA|APAC|GAAP|NTM|YOY|QOQ|"
    r"TAM|GLP-?1|SG&A|FX|ASP|CAC|LTV|MAU|DAU|GMV|REVPAR|ADR|ROIC|FCF|EPS)\b"
)

_PLAYER_STAT_PROP_RE = re.compile(
    r"(?:\b\d{1,3}\+?\s*(?:goals?|assists?|shutouts?|saves?|points?|rebounds?|yards?|"
    r"touchdowns?|strikeouts?|home runs?|hits?|wins?|blocks?|steals?|shots?|penalties)\b"
    r"|\b(?:over/under|o/u)\s+\d+(?:\.\d+)?\b)",
    re.IGNORECASE,
)

_NICHE_LEAGUE_RE = re.compile(
    r"\b(?:ahl|liiga|mestis|khl|echl|ohl|whl|qmjhl|shl|ncaa division ii|"
    r"d2|naia|itf|challenger tour|atp 250|wta 125|minor league|triple-a)\b",
    re.IGNORECASE,
)

_HOCKEY_SINGLE_PLAYER_RE = re.compile(
    r"\b(?:nhl|hockey|shutouts?|power[- ]play|hat trick|goals? in the \d{4})\b",
    re.IGNORECASE,
)

_CITY_BRIDGE_TERMS: tuple[str, ...] = (
    "new york",
    "los angeles",
    "chicago",
    "boston",
    "philadelphia",
    "san francisco",
    "buffalo",
    "miami",
    "seattle",
    "denver",
    "dallas",
    "houston",
    "atlanta",
    "detroit",
    "minneapolis",
    "kansas city",
    "austin",
    "london",
    "paris",
    "tokyo",
)

_STOP_WORDS = frozenset(
    {
        "will",
        "the",
        "a",
        "an",
        "in",
        "on",
        "at",
        "of",
        "for",
        "to",
        "by",
        "is",
        "are",
        "be",
        "or",
        "and",
        "during",
        "their",
        "its",
        "his",
        "her",
        "next",
        "this",
        "that",
        "with",
        "from",
        "as",
        "who",
        "what",
        "which",
        "more",
        "likely",
        "yes",
        "no",
    }
)

_DEFAULT_WEIGHTS: dict[str, Any] = {
    "version": "v1-default",
    "intercept": -0.35,
    "feature_weights": {
        "familiarity": 2.15,
        "headline_award": 0.90,
        "sub_craft_drag": -1.95,
        "earnings_mention_drag": -1.25,
        "jargon_drag": -1.85,
        "player_stat_drag": -1.40,
        "niche_league_drag": -1.50,
        "suspense": 0.55,
        "liquidity": 0.45,
        "multi_source": 0.45,
        "lexical_scale": 0.55,
    },
    "lexical_weights": {},
    "pair_weights": {
        "min_taste_weight": 0.58,
        "max_taste_weight": 0.42,
        "reciprocal_cross_mention_lift": 0.22,
        "same_subject_foil_lift": 0.17,
        "shared_city_bridge_lift": 0.15,
        "competitive_gap_lift": 0.05,
        "extreme_gap_drag": -0.10,
        "duplicate_gap_drag": -0.16,
    },
}


@lru_cache(maxsize=1)
def load_weights() -> dict[str, Any]:
    """Load frozen weights artifact once per process, falling back safely if missing."""
    try:
        if WEIGHTS_PATH.exists():
            data = json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("feature_weights"), dict):
                return data
    except (OSError, ValueError, TypeError):
        # Unreadable or malformed weights JSON; fall back safely to _DEFAULT_WEIGHTS.
        pass
    return _DEFAULT_WEIGHTS


def _sigmoid(x: float) -> float:
    if x >= 20.0:
        return 1.0
    if x <= -20.0:
        return 0.0
    return 1.0 / (1.0 + math.exp(-x))


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9']+", text.casefold()) if t not in _STOP_WORDS]


def hashed_lexical_features(
    text: str,
    *,
    buckets: int = HASH_BUCKETS,
    use_char_ngrams: bool = False,
) -> dict[int, float]:
    """Signed hashing trick over unigrams, bigrams, and optional char 3–4 grams."""
    if use_char_ngrams:
        toks = re.findall(r"[a-z0-9]+", str(text or "").casefold())[:40]
    else:
        toks = _tokens(text)[:36]
    if not toks:
        return {}
    grams = list(toks)
    grams.extend(f"{toks[i]}_{toks[i + 1]}" for i in range(len(toks) - 1))
    if use_char_ngrams:
        for w in toks:
            padded = f"<{w}>"
            for n in (3, 4):
                for i in range(len(padded) - n + 1):
                    grams.append(f"c:{padded[i : i + n]}")
    vec: dict[int, float] = {}
    for g in grams:
        digest = hashlib.blake2b(g.encode("utf-8"), digest_size=4).digest()
        h = int.from_bytes(digest, "little")
        bucket = h % buckets
        sign = 1.0 if ((h >> 16) & 1) else -1.0
        vec[bucket] = vec.get(bucket, 0.0) + sign
    norm = math.sqrt(sum(v * v for v in vec.values()))
    if norm > 0.0:
        for k in list(vec.keys()):
            vec[k] /= norm
    return vec


def _matched_household_entities(text: str) -> set[str]:
    return {
        name for name, pat in _HOUSEHOLD_ENTITY_PATTERNS if pat.search(text)
    }


def _term_familiarity(term: str) -> float:
    clean = term.strip(" '’\"“”.,?!:;-—")
    if not clean:
        return 0.0
    if _OBSCURE_JARGON_TERM_RE.search(clean):
        return 0.02
    if _matched_household_entities(clean):
        return 1.0
    # Short all-caps unknown ticker/conference acronym (e.g., ESMO, ASCO, PDUFA)
    if len(clean) <= 6 and clean.isupper() and clean.isalpha():
        return 0.08
    words = clean.split()
    if len(words) <= 3 and all(w.isalpha() for w in words):
        # Everyday recognizable words ("delivery", "free trial", "ai", "holiday")
        return 0.55
    return 0.35


def _clean_mention_subject(raw: str) -> str:
    cleaned = raw.strip(" '’\"“”.,?!:;-—")
    # Strip leading interrogative verb so "Will Apple mention Google?" yields "Apple".
    cleaned = re.sub(r"^(?:will|does|did|would|could|can|might)\s+", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip(" '’\"“”.,?!:;-—")


def _parse_mention_structure(title: str) -> tuple[str, str] | None:
    """Extract (speaker/host_entity, mentioned_target) if title is a mention market."""
    match = _MENTION_MARKET_RE.search(title)
    if not match:
        return None
    if match.group("subject") and match.group("target"):
        subj = _clean_mention_subject(match.group("subject"))
        targ = match.group("target").strip(" '’\"“”.,?!:;-—")
        if subj and targ:
            return subj, targ
    if match.group("lead_subj") and match.group("lead_term"):
        subj = _clean_mention_subject(match.group("lead_subj"))
        targ = match.group("lead_term").strip(" '’\"“”.,?!:;-—")
        if subj and targ:
            return subj, targ
    return None


def extract_standalone_features(
    title: str,
    category: str = "",
    *,
    top_prob: float | None = None,
    volume_24h: float | None = None,
    source_count: int = 1,
    outcome_labels: Sequence[str] = (),
) -> dict[str, float]:
    """Compute interpretable continuous features for one market (zero hard bans)."""
    clean_title = " ".join(str(title or "").split())
    combined = f"{clean_title} {' '.join(str(x or '') for x in outcome_labels[:6])}".strip()

    entities = _matched_household_entities(combined)
    familiarity = 0.42
    if entities:
        familiarity = min(1.0, 0.72 + 0.14 * min(2, len(entities)))
    cat_low = (category or "").strip().lower()
    if cat_low in {"politics", "economics", "tech", "technology", "culture", "entertainment"}:
        familiarity = max(familiarity, 0.48)

    headline_award = 1.0 if _HEADLINE_AWARD_RE.search(combined) else 0.0
    sub_craft_drag = 1.0 if _SUB_CRAFT_AWARD_RE.search(clean_title) else 0.0
    earnings_mention_drag = 1.0 if _EARNINGS_MENTION_RE.search(clean_title) else 0.0

    jargon_drag = 0.0
    if _OBSCURE_JARGON_TERM_RE.search(clean_title):
        jargon_drag = 1.0
    elif earnings_mention_drag > 0.0:
        mention = _parse_mention_structure(clean_title)
        if mention:
            subj_fam = _term_familiarity(mention[0])
            targ_fam = _term_familiarity(mention[1])
            if min(subj_fam, targ_fam) < 0.20:
                jargon_drag = 0.90
            elif subj_fam >= 0.90 and targ_fam >= 0.90:
                # Household entity mentioning a household concept is far more relatable.
                earnings_mention_drag = 0.35

    # Check single-player regular-season stat threshold props (soft drag, not ban).
    player_stat_drag = 0.0
    if _PLAYER_STAT_PROP_RE.search(clean_title):
        named_non_yes_no = [
            lbl for lbl in outcome_labels if str(lbl or "").strip().lower() not in {"", "yes", "no"}
        ]
        if len(named_non_yes_no) < 2:
            player_stat_drag = 1.0 if _HOCKEY_SINGLE_PLAYER_RE.search(clean_title) else 0.78

    niche_league_drag = 1.0 if _NICHE_LEAGUE_RE.search(clean_title) else 0.0

    suspense = 0.50
    if top_prob is not None and not isinstance(top_prob, bool):
        try:
            pf = float(top_prob)
        except (TypeError, ValueError):
            pf = float("nan")
        if math.isfinite(pf) and 0.0 <= pf <= 1.0:
            suspense = max(0.0, min(1.0, 4.0 * pf * (1.0 - pf)))

    liquidity = 0.35
    if volume_24h is not None and not isinstance(volume_24h, bool):
        try:
            vf = float(volume_24h)
        except (TypeError, ValueError):
            vf = float("nan")
        if math.isfinite(vf) and vf > 0.0:
            liquidity = min(1.0, math.log10(1.0 + vf) / 5.5)
        elif vf == 0.0:
            liquidity = 0.05

    multi_source = min(1.0, max(0.0, (int(source_count or 1) - 1) / 2.0))

    return {
        "familiarity": round(familiarity, 4),
        "headline_award": headline_award,
        "sub_craft_drag": sub_craft_drag,
        "earnings_mention_drag": earnings_mention_drag,
        "jargon_drag": jargon_drag,
        "player_stat_drag": player_stat_drag,
        "niche_league_drag": niche_league_drag,
        "suspense": round(suspense, 4),
        "liquidity": round(liquidity, 4),
        "multi_source": round(multi_source, 4),
    }


def score_standalone_taste(
    title: str,
    category: str = "",
    *,
    top_prob: float | None = None,
    volume_24h: float | None = None,
    source_count: int = 1,
    outcome_labels: Sequence[str] = (),
    include_lexical: bool = True,
    weights: Mapping[str, Any] | None = None,
) -> float:
    """Return learned standalone taste probability in ``[0.0, 1.0]``."""
    resolved = weights if weights is not None else load_weights()
    fw: Mapping[str, float] = resolved.get("feature_weights") or _DEFAULT_WEIGHTS["feature_weights"]
    lw: Mapping[str, float] = resolved.get("lexical_weights") or {}

    feats = extract_standalone_features(
        title,
        category,
        top_prob=top_prob,
        volume_24h=volume_24h,
        source_count=source_count,
        outcome_labels=outcome_labels,
    )
    z = float(resolved.get("intercept", _DEFAULT_WEIGHTS["intercept"]))
    for name, value in feats.items():
        z += float(fw.get(name, 0.0)) * value

    if include_lexical and lw:
        lex_scale = float(fw.get("lexical_scale", 0.55))
        lex_buckets = int(resolved.get("hash_buckets", HASH_BUCKETS))
        use_char = bool(resolved.get("use_char_ngrams", False))
        lex_clamp = float(resolved.get("lexical_clamp", 2.5))
        lex_dot = 0.0
        for bucket, val in hashed_lexical_features(
            title, buckets=lex_buckets, use_char_ngrams=use_char
        ).items():
            w = lw.get(str(bucket))
            if w:
                lex_dot += float(w) * val
        z += lex_scale * max(-lex_clamp, min(lex_clamp, lex_dot))

    return round(_sigmoid(z), 4)


def _extract_city_bridges(text: str) -> set[str]:
    low = text.casefold()
    return {c for c in _CITY_BRIDGE_TERMS if re.search(rf"\b{re.escape(c)}\b", low)}


# Whole-name corporate suffix aliases only (never substring/familiarity matching).
_EXPLICIT_SUBJECT_ALIASES: dict[str, str] = {
    "apple inc": "apple",
    "google llc": "google",
    "alphabet inc": "alphabet",
    "meta platforms": "meta",
    "meta platforms inc": "meta",
    "microsoft corp": "microsoft",
    "microsoft corporation": "microsoft",
    "nvidia corp": "nvidia",
    "nvidia corporation": "nvidia",
    "tesla inc": "tesla",
    "netflix inc": "netflix",
    "amazon com": "amazon",
}


def _normalize_subject_words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def _build_alias_map(subject_aliases: Mapping[str, str] | None = None) -> dict[str, str]:
    merged = dict(_EXPLICIT_SUBJECT_ALIASES)
    if subject_aliases:
        for raw_src, raw_dst in subject_aliases.items():
            src = _normalize_subject_words(str(raw_src))
            dst = _normalize_subject_words(str(raw_dst))
            if src and dst and src != dst:
                merged[src] = dst
    return merged


def _normalize_subject_key(
    text: str,
    *,
    subject_aliases: Mapping[str, str] | None = None,
) -> str:
    """Return full word-normalized entity key using exact whole-name aliases only."""
    norm = _normalize_subject_words(text)
    if not norm:
        return ""
    alias_map = _build_alias_map(subject_aliases)
    seen: set[str] = {norm}
    for _ in range(4):
        nxt = alias_map.get(norm)
        if not nxt or nxt in seen:
            break
        seen.add(nxt)
        norm = nxt
    return norm


def _normalized_explicit_entity_set(
    raw_entities: Any,
    *,
    subject_aliases: Mapping[str, str] | None = None,
) -> set[str] | None:
    if raw_entities is None:
        return None
    if isinstance(raw_entities, Sequence) and not isinstance(raw_entities, (str, bytes)):
        out = {
            _normalize_subject_key(str(e), subject_aliases=subject_aliases)
            for e in raw_entities
            if str(e or "").strip()
        }
        out.discard("")
        return out or None
    return None


def score_pair_taste(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    *,
    weights: Mapping[str, Any] | None = None,
    subject_aliases: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Score a pair/comparison with weakest-link anchor + relational synergy lift.

    Demonstrates why we don't hard-ban mention markets:
    - ``Apple mentions Google`` vs. ``Google mentions Apple`` -> high reciprocal synergy!
    - ``Netflix mentions football`` vs. ``Netflix mentions Taylor Swift`` -> high cultural foil lift!
    - ``Eli Lilly mentions 'ESMO'`` vs. ``Mastercard mentions 'Holiday'`` -> low familiarity, ~0 lift!
    """
    resolved = weights if weights is not None else load_weights()
    pw: Mapping[str, float] = resolved.get("pair_weights") or _DEFAULT_WEIGHTS["pair_weights"]

    l_title = str(left.get("title") or left.get("label") or left.get("prompt") or "")
    r_title = str(right.get("title") or right.get("label") or right.get("prompt") or "")
    l_cat = str(left.get("category") or left.get("topic") or "")
    r_cat = str(right.get("category") or right.get("topic") or "")
    l_prob = left.get("probability", left.get("top_prob"))
    r_prob = right.get("probability", right.get("top_prob"))

    left_taste = score_standalone_taste(
        l_title,
        l_cat,
        top_prob=l_prob,
        volume_24h=left.get("volume_24h"),
        source_count=int(left.get("source_count") or 1),
        outcome_labels=tuple(left.get("outcome_labels") or ()),
        weights=resolved,
    )
    right_taste = score_standalone_taste(
        r_title,
        r_cat,
        top_prob=r_prob,
        volume_24h=right.get("volume_24h"),
        source_count=int(right.get("source_count") or 1),
        outcome_labels=tuple(right.get("outcome_labels") or ()),
        weights=resolved,
    )

    min_t = min(left_taste, right_taste)
    max_t = max(left_taste, right_taste)
    base = float(pw.get("min_taste_weight", 0.58)) * min_t + float(
        pw.get("max_taste_weight", 0.42)
    ) * max_t

    l_mention = _parse_mention_structure(l_title)
    r_mention = _parse_mention_structure(r_title)
    l_exp = _normalized_explicit_entity_set(
        left.get("entities"), subject_aliases=subject_aliases
    )
    r_exp = _normalized_explicit_entity_set(
        right.get("entities"), subject_aliases=subject_aliases
    )
    synergy_lift = 0.0
    archetype = "unpaired"

    recip_details = reciprocal_mention_details(
        l_title,
        r_title,
        left_entities=left.get("entities"),
        right_entities=right.get("entities"),
        subject_aliases=subject_aliases,
    )
    if recip_details is not None and l_mention and r_mention:
        pair_fam = min(
            _term_familiarity(l_mention[0]),
            _term_familiarity(l_mention[1]),
            _term_familiarity(r_mention[0]),
            _term_familiarity(r_mention[1]),
        )
        # Reciprocal mirror: "Apple mentions Google" vs "Google mentions Apple"
        synergy_lift = float(pw.get("reciprocal_cross_mention_lift", 0.42)) * pair_fam
        archetype = "reciprocal_cross_mention"
    elif l_mention and r_mention:
        ls = _normalize_subject_key(l_mention[0], subject_aliases=subject_aliases)
        lt = _normalize_subject_key(l_mention[1], subject_aliases=subject_aliases)
        rs = _normalize_subject_key(r_mention[0], subject_aliases=subject_aliases)
        rt = _normalize_subject_key(r_mention[1], subject_aliases=subject_aliases)
        speaker_verified = (l_exp is None or ls in l_exp) and (
            r_exp is None or rs in r_exp
        )
        if ls and rs and ls == rs and lt != rt and speaker_verified:
            pair_fam = min(
                _term_familiarity(l_mention[0]),
                _term_familiarity(l_mention[1]),
                _term_familiarity(r_mention[0]),
                _term_familiarity(r_mention[1]),
            )
            # Same-host cultural foil: "Netflix mentions football" vs "Netflix mentions Taylor Swift"
            synergy_lift = float(pw.get("same_subject_foil_lift", 0.34)) * pair_fam
            archetype = "same_subject_cultural_foil"
    else:
        if l_exp is not None and r_exp is not None:
            shared_ents = l_exp & r_exp
        else:
            shared_ents = _matched_household_entities(l_title) & _matched_household_entities(
                r_title
            )
        if shared_ents and l_title.casefold() != r_title.casefold():
            # Same-subject contrasting fate (e.g., OpenAI IPO vs Sam Altman leaving OpenAI)
            synergy_lift = float(pw.get("same_subject_foil_lift", 0.34)) * min(
                0.85, 0.50 + 0.50 * min_t
            )
            archetype = "same_subject_fate_contrast"
        else:
            shared_cities = _extract_city_bridges(l_title) & _extract_city_bridges(r_title)
            if shared_cities:
                synergy_lift = float(pw.get("shared_city_bridge_lift", 0.22)) * (
                    0.45 + 0.55 * min_t
                )
                archetype = "shared_city_bridge"

    if archetype == "unpaired":
        shared_cities = _extract_city_bridges(l_title) & _extract_city_bridges(r_title)
        if shared_cities:
            synergy_lift = float(pw.get("shared_city_bridge_lift", 0.22)) * (
                0.45 + 0.55 * min_t
            )
            archetype = "shared_city_bridge"

    # Competitive spread shaping (8-30 pts sweet spot; gentle on high-familiarity 31-50 pts).
    if l_prob is not None and r_prob is not None:
        try:
            gap_pts = abs(float(l_prob) - float(r_prob)) * 100.0
        except (TypeError, ValueError):
            gap_pts = None
        if gap_pts is not None and math.isfinite(gap_pts):
            if gap_pts < 5.0:
                synergy_lift += float(pw.get("duplicate_gap_drag", -0.16))
            elif 8.0 <= gap_pts <= 30.0:
                synergy_lift += float(pw.get("competitive_gap_lift", 0.08))
            elif gap_pts > 45.0 and min_t < 0.65:
                synergy_lift += float(pw.get("extreme_gap_drag", -0.10))

    final_score = max(0.0, min(1.0, base + synergy_lift))
    return {
        "score": round(final_score, 4),
        "left_taste": left_taste,
        "right_taste": right_taste,
        "synergy_lift": round(synergy_lift, 4),
        "archetype": archetype,
    }


def _template_text_parts(card_or_template: Mapping[str, Any]) -> tuple[str, list[str]]:
    prompt = " ".join(
        str(x or "").strip()
        for x in (
            card_or_template.get("prompt"),
            card_or_template.get("short"),
            card_or_template.get("title"),
        )
        if x
    ).strip()
    option_texts: list[str] = []
    for opt in card_or_template.get("options") or ():
        if isinstance(opt, Mapping):
            lbl = str(
                opt.get("label")
                or opt.get("outcome_name")
                or opt.get("title")
                or opt.get("text")
                or ""
            ).strip()
            if lbl:
                option_texts.append(lbl)
        elif isinstance(opt, str) and opt.strip():
            option_texts.append(opt.strip())
    return prompt, option_texts


def score_daily_card_taste(card_or_template: Mapping[str, Any]) -> float:
    """Score a Daily card/template (``side``, ``versus``, ``four``, ``leader``, ``chance``)."""
    kind = str(card_or_template.get("kind") or "").lower()
    topic = str(card_or_template.get("topic") or card_or_template.get("category") or "")
    prompt, opts = _template_text_parts(card_or_template)
    context = str(card_or_template.get("context") or "")

    # For bare synthetic templates without real reader text, return neutral 0.5
    # so existing deterministic hash tests remain unchanged.
    if len(prompt) < 12 and not opts:
        return 0.5

    if kind == "versus" and len(opts) == 2:
        res = score_pair_taste(
            {"title": f"{opts[0]} ({context})".strip() if context else opts[0], "category": topic},
            {"title": f"{opts[1]} ({context})".strip() if context else opts[1], "category": topic},
        )
        return res["score"]

    if kind in {"four", "leader"} and len(opts) >= 3:
        # Weakest-link weighting across 3/4-way cards so one dull option sinks the whole card.
        scores = [
            score_standalone_taste(f"{prompt} — {opt}", topic) for opt in opts[:4]
        ]
        weakest = min(scores)
        mean_s = sum(scores) / len(scores)
        return round(max(0.0, min(1.0, 0.55 * weakest + 0.45 * mean_s)), 4)

    full_text = f"{prompt} {context}".strip()
    return score_standalone_taste(
        full_text,
        topic,
        outcome_labels=tuple(opts),
    )


def reciprocal_mention_details(
    left_title: str,
    right_title: str,
    *,
    left_entities: Any = None,
    right_entities: Any = None,
    subject_aliases: Mapping[str, str] | None = None,
) -> tuple[tuple[str, str], tuple[str, str]] | None:
    """Return ``((key1, key2), (label1, label2))`` for true reciprocal mentions.

    Uses full word-normalized identities (and optional whole-name aliases) plus
    explicit entity validation when supplied. Never collapses distinct namesakes
    sharing one familiar word, and returns an order-invariant canonical pair.
    """
    lm = _parse_mention_structure(left_title)
    rm = _parse_mention_structure(right_title)
    if not lm or not rm:
        return None
    ls = _normalize_subject_key(lm[0], subject_aliases=subject_aliases)
    lt = _normalize_subject_key(lm[1], subject_aliases=subject_aliases)
    rs = _normalize_subject_key(rm[0], subject_aliases=subject_aliases)
    rt = _normalize_subject_key(rm[1], subject_aliases=subject_aliases)
    if not (ls and lt and rs and rt and ls == rt and lt == rs and ls != lt):
        return None

    l_exp = _normalized_explicit_entity_set(left_entities, subject_aliases=subject_aliases)
    if l_exp is not None and not ({ls, lt} <= l_exp):
        return None
    r_exp = _normalized_explicit_entity_set(right_entities, subject_aliases=subject_aliases)
    if r_exp is not None and not ({rs, rt} <= r_exp):
        return None

    trim_chars = " '’\"“”.,?!:;-—"
    c_lm0 = lm[0].strip(trim_chars)
    c_lm1 = lm[1].strip(trim_chars)
    c_rm0 = rm[0].strip(trim_chars)
    c_rm1 = rm[1].strip(trim_chars)
    if not (c_lm0 and c_lm1 and c_rm0 and c_rm1):
        return None

    surfaces: dict[str, list[str]] = {
        ls: [c_lm0, c_rm1],
        lt: [c_lm1, c_rm0],
    }
    k1, k2 = sorted((ls, lt))
    s1 = min(surfaces[k1], key=lambda s: (s.casefold(), s))
    s2 = min(surfaces[k2], key=lambda s: (s.casefold(), s))
    return (k1, k2), (s1, s2)


def reciprocal_mention_subjects(
    left_title: str,
    right_title: str,
    *,
    left_entities: Any = None,
    right_entities: Any = None,
    subject_aliases: Mapping[str, str] | None = None,
) -> tuple[str, str] | None:
    """Return the two sorted reciprocal speaker/target labels, or ``None``."""
    details = reciprocal_mention_details(
        left_title,
        right_title,
        left_entities=left_entities,
        right_entities=right_entities,
        subject_aliases=subject_aliases,
    )
    return details[1] if details is not None else None


def has_reciprocal_cross_mention(
    left_title: str,
    right_title: str,
    *,
    left_entities: Any = None,
    right_entities: Any = None,
    subject_aliases: Mapping[str, str] | None = None,
) -> bool:
    """True iff two markets form a symmetric cross-mention mirror (e.g., Apple<->Google)."""
    return (
        reciprocal_mention_details(
            left_title,
            right_title,
            left_entities=left_entities,
            right_entities=right_entities,
            subject_aliases=subject_aliases,
        )
        is not None
    )
