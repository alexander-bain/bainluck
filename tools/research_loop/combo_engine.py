"""Semantic combination engine for the Bain Luck discovery research loop.

Implements:
- Stage 0 hard anti-redundancy veto (``forbidden_pair``)
- 5 inverted indices + 6 candidate-generation operators (G1, G1b, G2, G3, G4, G5a/b, G6)
- Two-stage scoring & entity/atom diversity selection
- Bain Luck copy-ban-compliant card compiler (no leaked percentages in prompts!)
- Builder B / E ``W1`` 5-button rubric forecast (#14083)
- Historical combination redundancy auditor
"""

from __future__ import annotations

import itertools
import json
import math
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Optional

from .schema import ComboCandidate, sha256_text

# ---------------------------------------------------------------------------
# Copy-ban & lexical constants
# ---------------------------------------------------------------------------

_COPY_BAN_WORDS_RE = re.compile(
    r"\b(?:questions?|kalshi|polymarket|venues?|bets?|betting|traders?|stale|odds|wagers?|gambl(?:e|ing))\b",
    re.IGNORECASE,
)

_PCT_TOKEN_RE = re.compile(r"\s*\(?\s*\d+(?:\.\d+)?\s*%\s*\)?")

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "before", "between", "by",
        "can", "did", "do", "does", "during", "end", "for", "from", "get", "go",
        "has", "have", "he", "her", "his", "how", "in", "into", "is", "it",
        "its", "jan", "january", "feb", "february", "mar", "march", "apr",
        "april", "may", "jun", "june", "jul", "july", "aug", "august", "sep",
        "september", "oct", "october", "nov", "november", "dec", "december",
        "more", "next", "no", "not", "of", "on", "or", "out", "over", "per",
        "she", "than", "that", "the", "their", "them", "they", "this", "to",
        "under", "up", "us", "was", "were", "what", "when", "where", "which",
        "who", "will", "with", "year", "yes", "2024", "2025", "2026", "2027",
        "2028", "2029", "2030", "31", "30", "1", "market", "u.s.", "united",
        "states",
    }
)

_SPORTS_HIERARCHY_PREDICATES = frozenset({"playoff_qualification", "championship_winner"})
_SPORTS_HIERARCHY_RE = re.compile(
    r"\b(?:playoffs?|postseason|conference|division|afc|nfc|al\s+pennant|nl\s+pennant|"
    r"finals|super\s+bowl|world\s+series|stanley\s+cup|championship|title)\b",
    re.IGNORECASE,
)

_AWARD_BODY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("oscar", re.compile(r"\b(?:oscar|academy\s+award)\b", re.IGNORECASE)),
    ("golden_globe", re.compile(r"\bgolden\s+globe\b", re.IGNORECASE)),
    ("bafta", re.compile(r"\bbafta\b", re.IGNORECASE)),
    ("sag", re.compile(r"\b(?:sag\s+award|actor\s+award|screen\s+actors\s+guild)\b", re.IGNORECASE)),
    ("emmy", re.compile(r"\bemmy\b", re.IGNORECASE)),
    ("grammy", re.compile(r"\bgrammy\b", re.IGNORECASE)),
    ("tony", re.compile(r"\btony\s+award\b", re.IGNORECASE)),
    ("nobel", re.compile(r"\bnobel\b", re.IGNORECASE)),
    ("pulitzer", re.compile(r"\bpulitzer\b", re.IGNORECASE)),
    ("heisman", re.compile(r"\bheisman\b", re.IGNORECASE)),
    ("mvp", re.compile(r"\bmvp\b", re.IGNORECASE)),
    ("cy_young", re.compile(r"\bcy\s+young\b", re.IGNORECASE)),
    ("ballon_dor", re.compile(r"\bballon\s+d'?or\b", re.IGNORECASE)),
]

_AMBIGUOUS_CITY_RE = re.compile(r"\b(?:george\s+washington|washington\s+state|jordan\s+love|michael\s+jordan|miami\s*\(?oh)\b", re.IGNORECASE)
_TECH_JARGON_RE = re.compile(
    r"\b(?:h100|h200|b200|gb200|gpu|mmlu|gpqa|swe[\s-]bench|lmarena|bps|basis\s+points|"
    r"ebitda|gaap|pce|pmi|jolts|rotten\s+tomatoes|metacritic|arr\s*>|eps\b|yield\s+spread)\b",
    re.IGNORECASE,
)

# Founder-priority predicate labels for G1 cards
_PREDICATE_LABELS: dict[str, tuple[str, str]] = {
    "company_bankruptcy_distress": ("Which company faces bankruptcy first?", "Corporate distress watch"),
    "album_release": ("Which album drops first?", "Long-awaited album releases"),
    "celebrity_engagement": ("Which engagement happens first?", "Celebrity engagement watch"),
    "celebrity_pregnancy": ("Which baby announcement comes first?", "Celebrity family watch"),
    "movie_or_game_delay": ("Which release gets delayed?", "Release-date delay watch"),
    "award_win": ("Which award win is most likely?", "Major awards race"),
    "super_bowl_halftime_performer": ("Who is most likely to headline the halftime show?", "Super Bowl halftime contenders"),
    "presidential_campaign_launch": ("Who is most likely to launch a presidential run?", "2028 campaign launch watch"),
    "company_acquisition": ("Which acquisition is most likely to happen?", "Dealmaking watch"),
    "athlete_retirement": ("Which star is most likely to retire?", "Retirement watch"),
    "time_person_of_year": ("Who is most likely to be named Person of the Year?", "Year-end honors watch"),
    "math_conjecture_solved": ("Which unsolved math problem cracks first?", "Unsolved math milestones"),
    "artist_auction_record": ("Which artist is most likely to set an auction record?", "Fine-art auction watch"),
    "ipo_listing": ("Which company goes public first?", "IPO watch"),
    "ceo_or_coach_exit": ("Who is most likely to exit their top job?", "Leadership turnover watch"),
    "box_office_milestone": ("Which movie hits its box-office mark?", "Box-office milestones"),
    "space_mission": ("Which space milestone lands first?", "Space exploration watch"),
    "fed_rate_move": ("Which central bank move is most likely?", "Rate-decision watch"),
    "ai_model_leader": ("Which AI lab holds the top spot?", "AI frontier race"),
    "championship_winner": ("Which champion is most likely?", "Championship outlook"),
    "playoff_qualification": ("Which team makes the postseason?", "Playoff race"),
    "sports_player_milestone": ("Which player milestone lands?", "Star milestone watch"),
    "consumer_price_threshold": ("Which everyday price mark hits first?", "Checkout-lane price watch"),
    "city_snow_or_temp": ("Which city hits its weather mark?", "City weather watch"),
    "tax_or_bill_passed": ("Which law is most likely to pass?", "Policy & law watch"),
    "religion_or_absurd_tail": ("Which wild long shot is least unlikely?", "Extreme long-shot board"),
}

_GEO_DISPLAY_OVERRIDES = {
    "us:ny:nyc": "New York City",
    "us:ny:buffalo": "Buffalo",
    "us:ca:la": "Los Angeles",
    "us:ca:sf": "San Francisco",
    "us:ca:san_diego": "San Diego",
    "us:ca:sacramento": "Sacramento",
    "us:dc:washington": "Washington, D.C.",
    "us:nv:las_vegas": "Las Vegas",
    "us:mo:kansas_city": "Kansas City",
    "us:mo:st_louis": "St. Louis",
    "us:la:new_orleans": "New Orleans",
    "us:wi:green_bay": "Green Bay",
    "us:tn:nashville": "Nashville",
    "us:ut:salt_lake_city": "Salt Lake City",
    "us:ok:oklahoma_city": "Oklahoma City",
    "us:tx:san_antonio": "San Antonio",
    "us:ny": "New York",
    "us:ca": "California",
    "us:tx": "Texas",
    "us:fl": "Florida",
    "us:il": "Illinois",
    "us:pa": "Pennsylvania",
    "us:oh": "Ohio",
    "us:mi": "Michigan",
    "us:ga": "Georgia",
    "us:ma": "Massachusetts",
    "us:wa": "Washington",
    "us:co": "Colorado",
    "us:az": "Arizona",
    "us:mn": "Minnesota",
    "us:wi": "Wisconsin",
    "us:or": "Oregon",
    "us:tn": "Tennessee",
    "us:nv": "Nevada",
    "us:nc": "North Carolina",
    "us:nj": "New Jersey",
    "us:va": "Virginia",
    "us:ut": "Utah",
    "us:md": "Maryland",
    "us:in": "Indiana",
    "us:mo": "Missouri",
    "us:la": "Louisiana",
}

_MACRO_DISPLAY = {
    "sports": "Sports",
    "entertainment_celebrity": "Culture",
    "tech_ai": "Tech & AI",
    "politics_law": "Politics & Law",
    "economy_weather": "Economy & Weather",
    "science_weird_religion": "Science & Wild Cards",
}

_PREDICATE_G1_BLOCKLIST = frozenset({
    "general",
    "sports_general",
    "sports_player_milestone",
    "city_snow_or_temp",
})

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _tokens(text: str) -> set[str]:
    if not text:
        return set()
    raw = re.findall(r"[a-z0-9]+", text.lower())
    return {t for t in raw if len(t) >= 2 and t not in _STOPWORDS}


def _token_jaccard(t1: str, t2: str) -> float:
    s1 = _tokens(t1)
    s2 = _tokens(t2)
    if not s1 or not s2:
        return 0.0
    return len(s1 & s2) / len(s1 | s2)


def _award_body(text: str) -> Optional[str]:
    for name, pat in _AWARD_BODY_PATTERNS:
        if pat.search(text):
            return name
    return None


def _norm_entity(val: Optional[str]) -> str:
    return (val or "").strip().lower()


def _sanitize_copy(text: str, *, strip_pct: bool = False) -> str:
    s = (text or "").strip()
    if strip_pct:
        s = _PCT_TOKEN_RE.sub("", s)
    # Replace any banned word cleanly without leaving broken grammar.
    replacements = {
        "questions": "picks",
        "question": "pick",
        "kalshi": "market",
        "polymarket": "market",
        "venues": "sources",
        "venue": "source",
        "betting": "forecasting",
        "bets": "calls",
        "bet": "call",
        "traders": "forecasters",
        "trader": "forecaster",
        "stale": "dated",
        "odds": "chances",
        "wagers": "calls",
        "wager": "call",
        "gambling": "forecasting",
        "gamble": "forecast",
    }

    def _sub(match: re.Match[str]) -> str:
        w = match.group(0)
        rep = replacements.get(w.lower(), "")
        if not rep:
            return ""
        return rep.capitalize() if w[0].isupper() else rep

    s = _COPY_BAN_WORDS_RE.sub(_sub, s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


_NON_ENTITY_LEG_RE = re.compile(
    r"^(?:[\$\d<>≥≤+\-%]|\d+\s*[-–/]\s*\d+|"
    r"(?:at\s+least|at\s+most|more\s+than|less\s+than|above|below|over|under|"
    r"between|before|after|by|in|on|during|through|until)\s+|"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b|"
    r"q[1-4]\b|20\d{2}\b|acquired\b|acquisition\b|ipo\b|bankrupt(?:cy)?\b|"
    r"no\s+(?:cut|change|hike|winner|one)\b)",
    re.IGNORECASE,
)

_STOCK_STRIKE_RE = re.compile(
    r"\b(?:close|finish|trade|hit)\s+(?:above|below|\(high\)|\(low\))\s+\$|"
    r"\([A-Z]{2,5}\)\s*(?:close|hit|above|below|in\s+)",
    re.IGNORECASE,
)

_ARREST_RE = re.compile(r"\barrest(?:ed)?\b", re.IGNORECASE)

_GAME_SPREAD_OR_MATCHUP_RE = re.compile(
    r"\b(?:spread|o/u|over/under|1h\b|2h\b|halftime\s+result|moneyline|btts)\b|\bvs\.?\s+",
    re.IGNORECASE,
)

_EARNINGS_CALL_RE = re.compile(
    r"what\s+will\s+.+\s+say\s+during\s+their\s+next\s+earnings\s+call",
    re.IGNORECASE,
)


def _display_title(m: dict[str, Any]) -> str:
    """Return a self-contained display proposition (never bare single-word leg names)."""
    raw = str(m.get("raw_title") or "").strip()
    canon = str(m.get("canonical_proposition") or "").strip()
    if m.get("atom_kind") == "field_outcome_leg" and canon:
        if " — " in canon:
            leg, parent = canon.split(" — ", 1)
            parent_clean = parent.strip().rstrip("?").strip()
            leg_clean = leg.strip()
            if leg_clean and parent_clean:
                return f"{leg_clean} ({parent_clean})"
        return canon
    return raw or canon


def _clean_member_label(m: dict[str, Any], *, max_len: int = 86) -> str:
    raw = _display_title(m)
    # Strip trailing question mark only when embedding inside a phrase; keep neat.
    clean = _sanitize_copy(raw, strip_pct=True)
    if len(clean) > max_len:
        cut = clean[: max_len - 1].rsplit(" ", 1)[0]
        clean = cut + "…"
    return clean


def _short_phrase(m: dict[str, Any]) -> str:
    """Compact declarative phrase stripped of leading 'Will ' and trailing '?'."""
    s = _clean_member_label(m, max_len=78)
    s = re.sub(r"^Will\s+", "", s, flags=re.IGNORECASE)
    s = s.rstrip("?").strip()
    return s


def _format_geo(geo_key: Optional[str]) -> str:
    if not geo_key:
        return "the same place"
    if geo_key in _GEO_DISPLAY_OVERRIDES:
        return _GEO_DISPLAY_OVERRIDES[geo_key]
    tail = geo_key.split(":")[-1].replace("_", " ").title()
    return tail


def _format_salient_num(unit: Optional[str], val: Optional[float]) -> str:
    if val is None or not unit:
        return "the same number"
    is_int = abs(val - round(val)) < 1e-6
    if unit == "usd_per_unit":
        return f"${int(round(val))}" if is_int else f"${val:.2f}"
    if unit == "usd_major_milestone":
        if val >= 1e12:
            t = val / 1e12
            return f"${int(round(t))}T" if abs(t - round(t)) < 1e-6 else f"${t:.1f}T"
        if val >= 1e9:
            b = val / 1e9
            return f"${int(round(b))}B" if abs(b - round(b)) < 1e-6 else f"${b:.1f}B"
        if val >= 1e6:
            mm = val / 1e6
            return f"${int(round(mm))}M" if abs(mm - round(mm)) < 1e-6 else f"${mm:.1f}M"
        return f"${int(round(val)):,}"
    if unit == "usd_price":
        return f"${int(round(val)):,}" if is_int else f"${val:,.2f}"
    label_num = f"{int(round(val)):,}" if is_int else f"{val:g}"
    unit_map = {
        "touchdowns": "touchdowns",
        "home_runs": "home runs",
        "points": "points",
        "goals": "goals",
        "oscars": "Oscars",
        "grammys": "Grammys",
        "emmys": "Emmys",
        "games_won": "wins",
        "inches": "inches",
        "degrees": "degrees",
        "bps": "bps",
        "rate_cuts": "rate cuts",
        "seats": "seats",
        "percent": "%",
    }
    u = unit_map.get(unit, "")
    return f"{label_num}{u}" if u == "%" else f"{label_num} {u}".strip()


def _atom_prob(m: dict[str, Any]) -> float:
    p = m.get("p_market")
    if p is None:
        return 0.5
    return float(p)


def _atom_fam(m: dict[str, Any]) -> float:
    f = m.get("familiarity_score")
    return float(f) if f is not None else 1.5


def _atom_stakes(m: dict[str, Any]) -> float:
    s = m.get("stakes_score")
    return float(s) if s is not None else 1.5


def _atom_prior(m: dict[str, Any]) -> float:
    p = m.get("unaided_prior_p")
    return float(p) if p is not None else 0.35


# ---------------------------------------------------------------------------
# Stage 0 Hard Anti-Redundancy Veto
# ---------------------------------------------------------------------------


def forbidden_pair(
    a: dict[str, Any],
    b: dict[str, Any],
    *,
    allow_parallel_same_predicate: bool = False,
) -> tuple[bool, str]:
    """Return ``(is_forbidden, reason)`` for pairing atoms ``a`` and ``b``."""
    aid_a = a.get("atom_id")
    aid_b = b.get("atom_id")
    if aid_a and aid_b and aid_a == aid_b:
        return True, "same_atom"

    twin_a = a.get("twin_equivalence_id")
    twin_b = b.get("twin_equivalence_id")
    if twin_a and twin_b and twin_a == twin_b:
        return True, "same_twin"

    ent_a = a.get("entailment_group_id")
    ent_b = b.get("entailment_group_id")
    if ent_a and ent_b and ent_a == ent_b:
        return True, "same_entailment_ladder"

    sc_a = a.get("story_cluster_id")
    sc_b = b.get("story_cluster_id")
    if sc_a and sc_b and sc_a == sc_b:
        return True, "same_story_cluster"

    pg_a = a.get("parent_group_id")
    pg_b = b.get("parent_group_id")
    if pg_a and pg_b and pg_a == pg_b:
        return True, "same_mutually_exclusive_event"

    pe_a = _norm_entity(a.get("primary_entity"))
    pe_b = _norm_entity(b.get("primary_entity"))
    pred_a = (a.get("predicate_family") or "").strip()
    pred_b = (b.get("predicate_family") or "").strip()
    title_a = _display_title(a)
    title_b = _display_title(b)

    # Sports hierarchy & subset entailment on the same team
    if pe_a and pe_a == pe_b:
        et_a = a.get("primary_entity_type")
        et_b = b.get("primary_entity_type")
        if et_a == "sports_team" or et_b == "sports_team":
            a_hier = (pred_a in _SPORTS_HIERARCHY_PREDICATES) or bool(_SPORTS_HIERARCHY_RE.search(title_a))
            b_hier = (pred_b in _SPORTS_HIERARCHY_PREDICATES) or bool(_SPORTS_HIERARCHY_RE.search(title_b))
            if a_hier and b_hier:
                return True, "sports_hierarchy_entailment"

        # Same (primary_entity, predicate_family) across dates or numeric thresholds
        if pred_a and pred_a == pred_b and pred_a not in ("general", "sports_general"):
            if allow_parallel_same_predicate and pred_a == "award_win":
                aw_a = _award_body(title_a)
                aw_b = _award_body(title_b)
                if aw_a and aw_b and aw_a != aw_b:
                    pass  # G1b multi-honor distinct award bodies allowed!
                else:
                    return True, "same_entity_same_predicate"
            else:
                return True, "same_entity_same_predicate"

    # High lexical overlap guard for heterogeneous pairs (relaxed for parallel G1 / G1b frames)
    jacc = _token_jaccard(title_a, title_b)
    if jacc > 0.48:
        is_parallel_g1 = (
            allow_parallel_same_predicate and pe_a and pe_b and pe_a != pe_b and pred_a == pred_b
        )
        is_distinct_award_g1b = (
            allow_parallel_same_predicate
            and pe_a
            and pe_a == pe_b
            and pred_a == "award_win"
            and pred_b == "award_win"
            and bool(_award_body(title_a))
            and bool(_award_body(title_b))
            and _award_body(title_a) != _award_body(title_b)
        )
        if is_parallel_g1 or is_distinct_award_g1b:
            pass
        else:
            return True, "high_lexical_overlap"

    return False, ""


# ---------------------------------------------------------------------------
# Card Compiler & W1 5-Button Forecast
# ---------------------------------------------------------------------------


def compile_combo_card(
    generator: str, members: list[dict[str, Any]]
) -> tuple[str, str, str, str]:
    """Return ``(prompt, headline, bridge_reason, context_line)``.

    Strictly enforces Bain Luck copy bans and never leaks ``%`` probabilities
    inside ``prompt``.
    """
    gen = generator or ""
    if not members:
        return ("", "", "", "")

    if gen == "G1_parallel_family":
        pred = members[0].get("predicate_family") or ""
        prompt, headline = _PREDICATE_LABELS.get(
            pred, ("Which of these is most likely to happen?", "Parallel lineup")
        )
        ents = [str(m.get("primary_entity") or _short_phrase(m)) for m in members]
        bridge = f"Parallel {pred.replace('_', ' ')} lineup across {len(members)} distinct subjects ({', '.join(ents[:4])})."
        ctx = f"{len(members)} independent contenders — pick the one with the strongest real-world chance."
    elif gen == "G1b_multi_honor":
        ent = str(members[0].get("primary_entity") or "this contender")
        awards = [_award_body(str(m.get("raw_title") or "")) or "award" for m in members]
        award_names = ", ".join(a.replace("_", " ").title() for a in awards)
        prompt = f"Which honor is {ent} most likely to take home?"
        headline = f"{ent}: multi-honor sweep check"
        bridge = f"Same subject ({ent}) compared across {len(members)} distinct honors ({award_names})."
        ctx = "Compare recognition across separate voting bodies — no duplicate races."
    elif gen == "G2_persona_crossroads" and len(members) >= 2:
        a, b = members[0], members[1]
        ent = str(a.get("primary_entity") or b.get("primary_entity") or "This name")
        prompt = f"More likely for {ent}: {_short_phrase(a)} — or {_short_phrase(b)}?"
        headline = f"{ent} at a crossroads"
        if (a.get("polarity") or 0) * (b.get("polarity") or 0) == -1:
            bridge = f"Same subject ({ent}) pulled between triumph and setback across two separate outcomes."
        else:
            ld_a = (a.get("life_domain") or "one lane").replace("_", " ")
            ld_b = (b.get("life_domain") or "another lane").replace("_", " ")
            bridge = f"Same subject ({ent}) bridging {ld_a} and {ld_b}."
        ctx = "One name, two completely different chapters."
    elif gen == "G3_civic_collision" and len(members) >= 2:
        a, b = members[0], members[1]
        geo_key = (
            a.get("geo_anchor")
            if a.get("geo_anchor") and a.get("geo_anchor") == b.get("geo_anchor")
            else (a.get("geo_state") or b.get("geo_state"))
        )
        geo_label = _format_geo(geo_key)
        dom_a = _MACRO_DISPLAY.get(a.get("macro_domain") or "", "one world")
        dom_b = _MACRO_DISPLAY.get(b.get("macro_domain") or "", "another world")
        prompt = f"In {geo_label}, which happens first: {_short_phrase(a)} — or {_short_phrase(b)}?"
        headline = f"{geo_label}: {dom_a} meets {dom_b}"
        bridge = f"Shared civic anchor ({geo_label}) colliding {dom_a} with {dom_b}."
        ctx = f"Same hometown, two totally different headlines."
    elif gen == "G4_numeric_rhyme" and len(members) >= 2:
        a, b = members[0], members[1]
        num_label = _format_salient_num(a.get("salient_unit"), a.get("salient_number"))
        prompt = f"Same {num_label} bar — which is more likely: {_short_phrase(a)} or {_short_phrase(b)}?"
        headline = f"The {num_label} showdown"
        bridge = f"Exact salient numeric rhyme ({num_label}) across unrelated subjects."
        ctx = f"Two unrelated milestones sharing one number people recognize instantly."
    elif gen in ("G5_orthogonal_yardstick", "G5a_contested_yardstick", "G5b_longshot_yardstick") and len(members) >= 2:
        a, b = members[0], members[1]
        dom_a = _MACRO_DISPLAY.get(a.get("macro_domain") or "", "One world")
        dom_b = _MACRO_DISPLAY.get(b.get("macro_domain") or "", "Another world")
        if gen == "G5b_longshot_yardstick":
            prompt = f"Two long shots, completely different worlds — which is actually more likely: {_short_phrase(a)} or {_short_phrase(b)}?"
            headline = f"Long-shot yardstick: {dom_a} vs {dom_b}"
            bridge = f"Orthogonal long-shot pair colliding {dom_a} and {dom_b} in a tight low-probability band."
            ctx = "Neither feels likely — yet intuition rarely ranks these two cleanly."
        else:
            prompt = f"Which one is actually more likely: {_short_phrase(a)} — or {_short_phrase(b)}?"
            headline = f"Cross-world toss-up: {dom_a} vs {dom_b}"
            bridge = f"Contested orthogonal pair pitting {dom_a} against {dom_b} at nearly matched chances."
            ctx = "Two completely separate stories sitting neck and neck."
    elif gen == "G6_llm_scout" and len(members) >= 2:
        a, b = members[0], members[1]
        prompt = f"Which happens: {_short_phrase(a)} — or {_short_phrase(b)}?"
        headline = f"{str(a.get('primary_entity') or 'Story A')} vs {str(b.get('primary_entity') or 'Story B')}"
        bridge = str(a.get("_g6_bridge") or "Scouted editorial pairing with distinct underlying outcomes.")
        ctx = "Side-by-side comparison across two independent storylines."
    elif gen == "matched_random_control" and len(members) >= 2:
        a, b = members[0], members[1]
        prompt = f"Which is more likely: {_short_phrase(a)} — or {_short_phrase(b)}?"
        headline = "Side-by-side comparison"
        bridge = "Matched baseline pair without a structured narrative bridge."
        ctx = "Two separate outcomes compared straight up."
    else:
        phrases = [_short_phrase(m) for m in members[:2]]
        prompt = f"Which is more likely: {' — or '.join(phrases)}?"
        headline = "Side-by-side matchup"
        bridge = "Comparative matchup across distinct outcomes."
        ctx = "Pick the side you think carries the higher real-world chance."

    prompt = _sanitize_copy(prompt, strip_pct=True)
    headline = _sanitize_copy(headline, strip_pct=True)
    bridge = _sanitize_copy(bridge, strip_pct=False)
    ctx = _sanitize_copy(ctx, strip_pct=True)
    return prompt, headline, bridge, ctx


def compute_w1_forecast(
    generator: str, members: list[dict[str, Any]], bridge_reason: str
) -> tuple[int, dict[str, int], str]:
    """Builder B / E ``W1`` 5-button rubric forecast (#14083).

    Checks:
      a: two independently recognizable subjects
      b: precise relationship beyond topic/date
      c: credible intuitive case for two different leaders
      d: vivid consequence or reversal
      e: understood in one reading with no specialist terms

    Returns ``(total_score, vector_dict, predicted_grade)`` where
    ``5->great, 4->keep, 3->dull, <=2->drop``.
    """
    if len(members) < 2:
        vec = {"a": 0, "b": 0, "c": 0, "d": 0, "e": 0}
        return 0, vec, "drop"

    fams = [_atom_fam(m) for m in members]
    probs = [_atom_prob(m) for m in members]
    stakes = [_atom_stakes(m) for m in members]
    arbs = [float(m.get("is_arbitrary_line") or 0.0) for m in members]
    entities = [_norm_entity(m.get("primary_entity")) for m in members]
    titles = [_display_title(m) for m in members]

    distinct_ents = {e for e in entities if e}
    # a: two independently recognizable subjects (for G2/G1b same entity counts if two distinct lanes/awards)
    if generator in ("G2_persona_crossroads", "G1b_multi_honor"):
        check_a = 1 if (min(fams) >= 2.2 and len(distinct_ents) >= 1) else 0
    else:
        check_a = 1 if (len(distinct_ents) >= 2 and min(fams) >= 2.2) else 0

    # b: precise relationship beyond generic topic/date
    structured_gens = {
        "G1_parallel_family",
        "G1b_multi_honor",
        "G2_persona_crossroads",
        "G3_civic_collision",
        "G4_numeric_rhyme",
        "G5_orthogonal_yardstick",
        "G5a_contested_yardstick",
        "G5b_longshot_yardstick",
        "G6_llm_scout",
    }
    check_b = 1 if (generator in structured_gens and len(bridge_reason.strip()) >= 16) else 0

    # c: credible intuitive case for two different leaders
    probs_sorted = sorted(probs, reverse=True)
    p1, p2 = probs_sorted[0], probs_sorted[1]
    spread = p1 - p2
    if generator == "G5b_longshot_yardstick":
        check_c = 1 if spread <= 0.04 else 0
    elif len(members) >= 3:
        check_c = 1 if (p1 <= 0.65 or (p1 > 0 and p2 / p1 >= 0.30)) else 0
    else:
        check_c = 1 if spread <= 0.25 else 0

    # d: vivid consequence or reversal
    pols = {int(m.get("polarity") or 0) for m in members}
    has_polarity_reversal = (1 in pols and -1 in pols)
    stakes_contrast = max(stakes) - min(stakes)
    check_d = 1 if (max(stakes) >= 2.4 or has_polarity_reversal or stakes_contrast >= 1.2) else 0

    # e: understood in one reading with no specialist terms
    has_jargon = any(bool(_TECH_JARGON_RE.search(t)) for t in titles)
    max_title_len = max(len(t) for t in titles)
    check_e = 1 if (max(arbs) <= 2.0 and not has_jargon and max_title_len <= 115) else 0

    vec = {"a": check_a, "b": check_b, "c": check_c, "d": check_d, "e": check_e}
    total = sum(vec.values())
    if total == 5:
        grade = "great"
    elif total == 4:
        grade = "keep"
    elif total == 3:
        grade = "dull"
    else:
        grade = "drop"
    return total, vec, grade


# ---------------------------------------------------------------------------
# Scoring helper -> ComboCandidate
# ---------------------------------------------------------------------------


def _build_candidate(
    generator: str,
    members: list[dict[str, Any]],
    *,
    single_scores: dict[str, float] | None = None,
    group_cohesion: float = 1.0,
    odd_member_out_penalty: float = 0.0,
    g6_bridge: Optional[str] = None,
) -> ComboCandidate:
    if g6_bridge:
        members = [dict(m, _g6_bridge=g6_bridge) if i == 0 else m for i, m in enumerate(members)]

    ordered = sorted(members, key=lambda m: (str(m.get("atom_id") or "")))
    atom_ids = tuple(str(m["atom_id"]) for m in ordered)
    combo_id = f"{generator}:{sha256_text('|'.join(atom_ids))[:14]}"

    # Present members sorted slightly nicely (higher familiarity/stakes first for pairs)
    display_members = sorted(
        members, key=lambda m: (-_atom_fam(m), -_atom_stakes(m), str(m.get("atom_id")))
    )
    titles = tuple(_display_title(m) for m in display_members)
    probs = tuple(round(_atom_prob(m), 4) for m in display_members)
    entities = tuple(str(m.get("primary_entity") or "Unknown") for m in display_members)
    life_domains = tuple(str(m.get("life_domain") or "general") for m in display_members)

    prompt, headline, bridge_reason, context_line = compile_combo_card(generator, display_members)
    w1_score, w1_vec, w1_grade = compute_w1_forecast(generator, display_members, bridge_reason)

    fams = [_atom_fam(m) for m in display_members]
    stakes = [_atom_stakes(m) for m in display_members]
    priors = [_atom_prior(m) for m in display_members]
    fam_floor = min(fams)
    fam_mean = sum(fams) / len(fams)

    probs_desc = sorted([_atom_prob(m) for m in display_members], reverse=True)
    if len(display_members) >= 3:
        prob_tension = math.exp(-abs(probs_desc[0] - probs_desc[1]) / 0.12)
    else:
        prob_tension = math.exp(-abs(probs_desc[0] - probs_desc[1]) / 0.12)

    # Intuition inversion: unaided prior ordering disagrees with market ordering on top two members
    intuition_inversion = 0
    if len(display_members) >= 2:
        pa, pb = _atom_prob(display_members[0]), _atom_prob(display_members[1])
        ra, rb = priors[0], priors[1]
        if (pa - pb) * (ra - rb) < -0.0005:
            intuition_inversion = 1

    stakes_contrast = max(stakes) - min(stakes)
    pols = [int(m.get("polarity") or 0) for m in display_members]
    antipodal_bonus = 1.0 if (len(display_members) == 2 and pols[0] * pols[1] == -1) else 0.0

    # ordinary_ingredients: 1 if every leg is outside standalone top-150 / < 0.30 standalone score
    ordinary_ingredients = 1
    if single_scores:
        top_cutoff = sorted(single_scores.values(), reverse=True)[149] if len(single_scores) >= 150 else 0.30
        threshold = max(0.30, top_cutoff)
        for m in display_members:
            sc = single_scores.get(str(m["atom_id"]))
            if sc is not None and sc >= threshold:
                ordinary_ingredients = 0
                break
    else:
        for m in display_members:
            inc = m.get("discover_incumbent_score")
            dr = m.get("discover_rank")
            if (dr is not None and int(dr) <= 150) or (inc is not None and float(inc) >= 0.30 and float(inc) <= 1.0):
                ordinary_ingredients = 0
                break

    # Generator-specific synergy term
    gen_prior = {
        "G2_persona_crossroads": 0.90,
        "G3_civic_collision": 0.85,
        "G4_numeric_rhyme": 0.88,
        "G5b_longshot_yardstick": 0.92,
        "G5a_contested_yardstick": 0.78,
        "G1_parallel_family": 0.82,
        "G1b_multi_honor": 0.80,
        "G6_llm_scout": 0.86,
        "matched_random_control": 0.10,
    }.get(generator, 0.50)

    synergy_score = (
        0.35 * gen_prior
        + 0.22 * prob_tension
        + 0.16 * min(1.0, fam_floor / 3.5)
        + 0.12 * group_cohesion
        + 0.10 * antipodal_bonus
        + 0.08 * min(1.0, stakes_contrast / 2.5)
        + 0.07 * float(intuition_inversion)
        - 0.20 * odd_member_out_penalty
    )
    score = (
        0.36 * (fam_floor / 4.0)
        + 0.12 * (fam_mean / 4.0)
        + 0.20 * prob_tension
        + 0.18 * synergy_score
        + 0.10 * (w1_score / 5.0)
        + 0.04 * float(ordinary_ingredients)
        - 0.18 * odd_member_out_penalty
    )

    feats = {
        "fam_floor": round(fam_floor, 3),
        "fam_mean": round(fam_mean, 3),
        "prob_tension": round(prob_tension, 4),
        "intuition_inversion": float(intuition_inversion),
        "stakes_contrast": round(stakes_contrast, 3),
        "antipodal_bonus": antipodal_bonus,
        "ordinary_ingredients": float(ordinary_ingredients),
        "group_cohesion": round(group_cohesion, 3),
        "odd_member_out_penalty": round(odd_member_out_penalty, 3),
        "synergy_score": round(synergy_score, 4),
        "k": float(len(display_members)),
        "p_max": round(max(probs), 4),
        "p_min": round(min(probs), 4),
        "p_spread": round(max(probs) - min(probs), 4),
    }

    return ComboCandidate(
        combo_id=combo_id,
        generator=generator,
        atom_ids=atom_ids,
        titles=titles,
        probabilities=probs,
        entities=entities,
        life_domains=life_domains,
        prompt=prompt,
        headline=headline,
        bridge_reason=bridge_reason,
        context_line=context_line,
        score=round(score, 5),
        synergy_score=round(synergy_score, 5),
        familiarity_floor=round(fam_floor, 3),
        prob_tension=round(prob_tension, 4),
        intuition_inversion=intuition_inversion,
        stakes_contrast=round(stakes_contrast, 3),
        ordinary_ingredients=ordinary_ingredients,
        w1_score=w1_score,
        w1_vector=w1_vec,
        w1_predicted_grade=w1_grade,
        feature_dict=feats,
    )


# ---------------------------------------------------------------------------
# Data Loading
# ---------------------------------------------------------------------------


def _load_valid_atoms(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            m.atom_id, m.market_id, m.source, m.external_id, m.parent_group_id,
            m.atom_kind, m.raw_title, m.canonical_proposition, m.category,
            m.llm_sport_category, m.p_market, m.volume_24h, m.lifetime_volume,
            m.event_linked, m.outcome_count, m.days_to_resolution,
            m.old_1450_eligible, m.discover_incumbent_score, m.discover_rank,
            m.twin_equivalence_id, m.entailment_group_id, m.story_cluster_id,
            m.alias_subject_id, m.cv_fold, m.is_sealed_eval,
            s.primary_entity, s.primary_entity_type, s.secondary_entity,
            s.geo_anchor, s.geo_state, s.macro_domain, s.life_domain,
            s.predicate_family, s.polarity, s.salient_number, s.salient_unit,
            s.horizon_bucket, s.is_arbitrary_line, s.familiarity_score,
            s.stakes_score, s.unaided_prior_p
        FROM market_atoms m
        LEFT JOIN atom_semantics s ON s.atom_id = m.atom_id
        WHERE m.book_valid = 1
          AND m.taste_valid = 1
          AND m.p_market IS NOT NULL
          AND m.p_market >= 0.002
          AND m.p_market <= 0.998
        """
    ).fetchall()
    out = [dict(r) for r in rows]
    return [
        a for a in out
        if not (
            a.get("atom_kind") == "field_outcome_leg"
            and _NON_ENTITY_LEG_RE.search(str(a.get("raw_title") or "").strip())
        )
        and not _EARNINGS_CALL_RE.search(_display_title(a))
        and not _GAME_SPREAD_OR_MATCHUP_RE.search(_display_title(a))
    ]


def _pick_representative_per_twin(atoms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the highest-familiarity / highest-volume representative per twin cluster."""
    best: dict[str, dict[str, Any]] = {}
    for a in atoms:
        key = a.get("twin_equivalence_id") or a["atom_id"]
        cur = best.get(key)
        if cur is None:
            best[key] = a
            continue
        score_a = (_atom_fam(a), float(a.get("volume_24h") or 0.0), float(a.get("lifetime_volume") or 0.0))
        score_c = (_atom_fam(cur), float(cur.get("volume_24h") or 0.0), float(cur.get("lifetime_volume") or 0.0))
        if score_a > score_c:
            best[key] = a
    return list(best.values())


# ---------------------------------------------------------------------------
# Candidate Generators (5 Inverted Indices + 6 Operators)
# ---------------------------------------------------------------------------


def _all_pairs_valid(
    members: list[dict[str, Any]], *, allow_parallel_same_predicate: bool = False
) -> bool:
    for a, b in itertools.combinations(members, 2):
        veto, _ = forbidden_pair(
            a, b, allow_parallel_same_predicate=allow_parallel_same_predicate
        )
        if veto:
            return False
    return True


def _gen_g1_parallel_family(
    idx_predicate: dict[str, list[dict[str, Any]]],
    *,
    single_scores: dict[str, float] | None,
    limit: int = 500,
) -> list[ComboCandidate]:
    out: list[ComboCandidate] = []
    for pred, bucket in idx_predicate.items():
        if pred in _PREDICATE_G1_BLOCKLIST:
            continue
        # Clean pool: distinct recognizable entities, non-arbitrary, p >= 0.015, no game props
        clean = [
            a
            for a in bucket
            if a.get("primary_entity")
            and _atom_fam(a) >= 1.8
            and _atom_prob(a) >= 0.015
            and float(a.get("is_arbitrary_line") or 0.0) <= 2.0
            and not _TECH_JARGON_RE.search(str(a.get("raw_title") or ""))
        ]
        # One best atom per primary_entity
        by_ent: dict[str, dict[str, Any]] = {}
        for a in clean:
            ek = _norm_entity(a.get("primary_entity"))
            prev = by_ent.get(ek)
            if prev is None or (_atom_fam(a), float(a.get("volume_24h") or 0.0)) > (
                _atom_fam(prev),
                float(prev.get("volume_24h") or 0.0),
            ):
                by_ent[ek] = a
        ent_pool = sorted(
            by_ent.values(),
            key=lambda a: (-_atom_fam(a), -_atom_stakes(a), -_atom_prob(a)),
        )
        if len(ent_pool) < 3:
            continue

        # Take top slices of size 4, 3, 5 prioritizing coherent familiarity and macro_domain
        by_dom: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for a in ent_pool:
            by_dom[a.get("macro_domain") or "general"].append(a)
        pools_to_try = list(by_dom.values()) + [ent_pool]

        seen_sets: set[tuple[str, ...]] = set()
        for sub_pool in pools_to_try:
            if len(sub_pool) < 3:
                continue
            for start in range(0, min(len(sub_pool), 16), 2):
                window = sub_pool[start : start + 6]
                for k in (4, 3, 5):
                    if len(window) < k:
                        continue
                    grp = window[:k]
                    if not _all_pairs_valid(grp, allow_parallel_same_predicate=True):
                        continue
                    ps = sorted([_atom_prob(m) for m in grp], reverse=True)
                    p1, p2 = ps[0], ps[1]
                    if not (p1 <= 0.65 or (p1 > 0 and p2 / p1 >= 0.30)):
                        continue
                    dom_set = {m.get("macro_domain") for m in grp}
                    odd_pen = 0.25 if len(dom_set) > 2 else (0.10 if len(dom_set) == 2 else 0.0)
                    fams = [_atom_fam(m) for m in grp]
                    if max(fams) - min(fams) >= 1.5:
                        odd_pen += 0.25
                    key = tuple(sorted(m["atom_id"] for m in grp))
                    if key in seen_sets:
                        continue
                    seen_sets.add(key)
                    out.append(
                        _build_candidate(
                            "G1_parallel_family",
                            grp,
                            single_scores=single_scores,
                            group_cohesion=1.0 if len(dom_set) == 1 else 0.78,
                            odd_member_out_penalty=odd_pen,
                        )
                    )
                    if len(out) >= limit:
                        return out
    return out


def _gen_g1b_multi_honor(
    idx_entity: dict[str, list[dict[str, Any]]],
    *,
    single_scores: dict[str, float] | None,
    limit: int = 250,
) -> list[ComboCandidate]:
    out: list[ComboCandidate] = []
    for _ent, bucket in idx_entity.items():
        awards: dict[str, dict[str, Any]] = {}
        for a in bucket:
            if a.get("predicate_family") != "award_win" or _atom_fam(a) < 1.8:
                continue
            body = _award_body(str(a.get("raw_title") or ""))
            if not body:
                continue
            prev = awards.get(body)
            if prev is None or _atom_fam(a) > _atom_fam(prev):
                awards[body] = a
        if len(awards) < 2:
            continue
        grp = sorted(awards.values(), key=lambda x: -_atom_prob(x))[:4]
        if not _all_pairs_valid(grp, allow_parallel_same_predicate=True):
            continue
        out.append(
            _build_candidate(
                "G1b_multi_honor",
                grp,
                single_scores=single_scores,
                group_cohesion=0.95,
            )
        )
        if len(out) >= limit:
            break
    return out


def _gen_g2_persona_crossroads(
    idx_entity: dict[str, list[dict[str, Any]]],
    *,
    single_scores: dict[str, float] | None,
    limit: int = 600,
) -> list[ComboCandidate]:
    out: list[ComboCandidate] = []
    arrest_count = 0
    for _ent, bucket in idx_entity.items():
        if len(bucket) < 2:
            continue
        clean = [
            a
            for a in bucket
            if _atom_fam(a) >= 2.0
            and not _TECH_JARGON_RE.search(_display_title(a))
        ]
        if len(clean) < 2:
            continue
        # Cap per-entity pairs so mega-entities (Trump, Elon) don't swamp generation time.
        clean.sort(key=lambda a: (-_atom_stakes(a), -_atom_fam(a)))
        sub = clean[:18]
        ent_added = 0
        for a, b in itertools.combinations(sub, 2):
            ld_a, ld_b = a.get("life_domain"), b.get("life_domain")
            pol_a, pol_b = int(a.get("polarity") or 0), int(b.get("polarity") or 0)
            if not ((ld_a != ld_b) or (pol_a * pol_b == -1)):
                continue
            # Avoid trivial sports league vs division pairs
            if {a.get("predicate_family"), b.get("predicate_family")} <= {
                "championship_winner", "playoff_qualification", "sports_general"
            }:
                continue
            # Require primary_entity to appear cleanly in both leg titles
            ent_tok = _norm_entity(a.get("primary_entity")).split()[0] if a.get("primary_entity") else ""
            if ent_tok and len(ent_tok) >= 3:
                if ent_tok not in _display_title(a).lower() or ent_tok not in _display_title(b).lower():
                    continue
            has_arrest = bool(
                _ARREST_RE.search(_display_title(a)) or _ARREST_RE.search(_display_title(b))
            )
            if has_arrest and arrest_count >= 1:
                continue
            veto, _ = forbidden_pair(a, b)
            if veto:
                continue
            if has_arrest:
                arrest_count += 1
            out.append(
                _build_candidate(
                    "G2_persona_crossroads",
                    [a, b],
                    single_scores=single_scores,
                    group_cohesion=0.96,
                )
            )
            ent_added += 1
            if ent_added >= 12 or len(out) >= limit:
                break
        if len(out) >= limit:
            break
    return out


def _gen_g3_civic_collision(
    idx_geo: dict[tuple[str, str], list[dict[str, Any]]],
    *,
    single_scores: dict[str, float] | None,
    limit: int = 500,
) -> list[ComboCandidate]:
    out: list[ComboCandidate] = []
    # Cities first, then states with stricter familiarity bar.
    keys_sorted = sorted(idx_geo.keys(), key=lambda kv: (0 if kv[0] == "city" else 1, kv[1]))
    for level, geo_key in keys_sorted:
        bucket = idx_geo[(level, geo_key)]
        if len(bucket) < 2:
            continue
        fam_bar = 2.0 if level == "city" else 2.5
        clean = [
            a
            for a in bucket
            if _atom_fam(a) >= fam_bar
            and not _AMBIGUOUS_CITY_RE.search(str(a.get("raw_title") or ""))
        ]
        if len(clean) < 2:
            continue
        by_dom: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for a in clean:
            by_dom[a.get("macro_domain") or "general"].append(a)
        if len(by_dom) < 2:
            continue
        for d in by_dom:
            by_dom[d].sort(key=lambda x: (-_atom_fam(x), -_atom_stakes(x)))
            by_dom[d] = by_dom[d][:8]

        geo_added = 0
        dom_keys = sorted(by_dom.keys())
        for d1, d2 in itertools.combinations(dom_keys, 2):
            for a in by_dom[d1]:
                for b in by_dom[d2]:
                    # Never pair two generic temperature/weather markets
                    if a.get("predicate_family") == "city_snow_or_temp" and b.get("predicate_family") == "city_snow_or_temp":
                        continue
                    veto, _ = forbidden_pair(a, b)
                    if veto:
                        continue
                    cohesion = 0.95 if level == "city" else 0.78
                    out.append(
                        _build_candidate(
                            "G3_civic_collision",
                            [a, b],
                            single_scores=single_scores,
                            group_cohesion=cohesion,
                        )
                    )
                    geo_added += 1
                    if geo_added >= 10 or len(out) >= limit:
                        break
                if geo_added >= 10 or len(out) >= limit:
                    break
            if geo_added >= 10 or len(out) >= limit:
                break
        if len(out) >= limit:
            break
    return out


def _gen_g4_numeric_rhyme(
    idx_salient_num: dict[tuple[str, float], list[dict[str, Any]]],
    *,
    single_scores: dict[str, float] | None,
    limit: int = 400,
) -> list[ComboCandidate]:
    priority_units = {"usd_per_unit": 0, "usd_major_milestone": 1, "usd_price": 2, "touchdowns": 3, "count_milestone": 4}
    keys_sorted = sorted(
        idx_salient_num.keys(),
        key=lambda uv: (priority_units.get(uv[0], 9), uv[1]),
    )
    out: list[ComboCandidate] = []
    for unit, val in keys_sorted:
        if unit in ("percent", "degrees", "bps"):
            continue
        bucket = idx_salient_num[(unit, val)]
        clean = [
            a
            for a in bucket
            if _atom_fam(a) >= 1.8
            and float(a.get("is_arbitrary_line") or 0.0) <= 2.0
            and a.get("primary_entity")
            and not _STOCK_STRIKE_RE.search(_display_title(a))
        ]
        if len(clean) < 2:
            continue
        clean.sort(key=lambda a: (-_atom_fam(a), -_atom_stakes(a)))
        sub = clean[:18]
        added = 0
        for a, b in itertools.combinations(sub, 2):
            if _norm_entity(a.get("primary_entity")) == _norm_entity(b.get("primary_entity")):
                continue
            # Cross-domain / cross-phenomenon requirement so G4 never pairs two NFL TD props
            if (a.get("macro_domain") == b.get("macro_domain")) and (a.get("life_domain") == b.get("life_domain")):
                continue
            if abs(_atom_prob(a) - _atom_prob(b)) > 0.38:
                continue
            veto, _ = forbidden_pair(a, b)
            if veto:
                continue
            out.append(
                _build_candidate(
                    "G4_numeric_rhyme",
                    [a, b],
                    single_scores=single_scores,
                    group_cohesion=0.92 if unit in ("usd_per_unit", "usd_major_milestone") else 0.82,
                )
            )
            added += 1
            if added >= 12 or len(out) >= limit:
                break
        if len(out) >= limit:
            break
    return out


def _gen_g5_orthogonal_yardstick(
    atoms: list[dict[str, Any]],
    *,
    single_scores: dict[str, float] | None,
    limit_contested: int = 350,
    limit_longshot: int = 350,
) -> list[ComboCandidate]:
    out_a: list[ComboCandidate] = []
    out_b: list[ComboCandidate] = []

    contested = [
        a
        for a in atoms
        if 0.22 <= _atom_prob(a) <= 0.78
        and _atom_fam(a) >= 3.0
        and a.get("primary_entity")
        and float(a.get("is_arbitrary_line") or 0.0) <= 2.0
        and not _TECH_JARGON_RE.search(_display_title(a))
    ]
    contested.sort(key=lambda a: _atom_prob(a))
    # Two-pointer window for |p_a - p_b| <= 0.035
    for i, a in enumerate(contested):
        if len(out_a) >= limit_contested:
            break
        pa = _atom_prob(a)
        da = a.get("macro_domain")
        tried = 0
        for j in range(i + 1, len(contested)):
            b = contested[j]
            if _atom_prob(b) - pa > 0.035:
                break
            if b.get("macro_domain") == da:
                continue
            if _token_jaccard(str(a.get("raw_title") or ""), str(b.get("raw_title") or "")) >= 0.12:
                continue
            veto, _ = forbidden_pair(a, b)
            if veto:
                continue
            out_a.append(
                _build_candidate(
                    "G5a_contested_yardstick",
                    [a, b],
                    single_scores=single_scores,
                    group_cohesion=0.72,
                )
            )
            tried += 1
            if tried >= 3 or len(out_a) >= limit_contested:
                break

    longshots = [
        a
        for a in atoms
        if 0.008 <= _atom_prob(a) <= 0.12
        and _atom_fam(a) >= 3.0
        and a.get("primary_entity")
        and float(a.get("is_arbitrary_line") or 0.0) <= 2.0
        and not _TECH_JARGON_RE.search(_display_title(a))
    ]
    # Prioritize vivid stakes contrast in longshots (e.g. sports futility vs sacred/absurd/global tail)
    longshots.sort(key=lambda a: _atom_prob(a))
    for i, a in enumerate(longshots):
        if len(out_b) >= limit_longshot:
            break
        pa = _atom_prob(a)
        da = a.get("macro_domain")
        tried = 0
        for j in range(i + 1, len(longshots)):
            b = longshots[j]
            if _atom_prob(b) - pa > 0.03:
                break
            if b.get("macro_domain") == da:
                continue
            veto, _ = forbidden_pair(a, b)
            if veto:
                continue
            stakes_gap = abs(_atom_stakes(a) - _atom_stakes(b))
            out_b.append(
                _build_candidate(
                    "G5b_longshot_yardstick",
                    [a, b],
                    single_scores=single_scores,
                    group_cohesion=0.80 if stakes_gap >= 0.8 else 0.70,
                )
            )
            tried += 1
            if tried >= 4 or len(out_b) >= limit_longshot:
                break

    return out_a + out_b


def _gen_g6_llm_scout(
    atom_map: dict[str, dict[str, Any]],
    g6_proposals: list[dict[str, Any]] | None,
    *,
    single_scores: dict[str, float] | None,
) -> list[ComboCandidate]:
    if not g6_proposals:
        return []
    out: list[ComboCandidate] = []
    for prop in g6_proposals:
        raw_ids = prop.get("atom_ids") or []
        if not isinstance(raw_ids, list) or len(raw_ids) < 2:
            continue
        members = [atom_map[aid] for aid in raw_ids if aid in atom_map]
        if len(members) != len(raw_ids):
            continue
        if not _all_pairs_valid(members):
            continue
        bridge = prop.get("bridge_reason") or prop.get("reason")
        out.append(
            _build_candidate(
                "G6_llm_scout",
                members,
                single_scores=single_scores,
                group_cohesion=0.88,
                g6_bridge=str(bridge) if bridge else None,
            )
        )
    return out


# ---------------------------------------------------------------------------
# Public Ranking & Diversity Selection
# ---------------------------------------------------------------------------


def generate_and_rank_combinations(
    warehouse_db_path: Path,
    *,
    max_candidates: int = 2000,
    top_k: int = 60,
    single_scores: dict[str, float] | None = None,
    g6_proposals: list[dict[str, Any]] | None = None,
) -> list[ComboCandidate]:
    """Generate, score, and diversity-select top combinations from the warehouse."""
    conn = sqlite3.connect(str(warehouse_db_path))
    conn.row_factory = sqlite3.Row
    try:
        all_atoms = _load_valid_atoms(conn)
    finally:
        conn.close()

    if len(all_atoms) < 2:
        return []

    atom_map = {a["atom_id"]: a for a in all_atoms}
    rep_atoms = _pick_representative_per_twin(all_atoms)

    # Build 5 inverted indices
    idx_predicate: dict[str, list[dict[str, Any]]] = defaultdict(list)
    idx_entity: dict[str, list[dict[str, Any]]] = defaultdict(list)
    idx_geo: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    idx_salient_num: dict[tuple[str, float], list[dict[str, Any]]] = defaultdict(list)

    for a in rep_atoms:
        pred = (a.get("predicate_family") or "").strip()
        if pred:
            idx_predicate[pred].append(a)
        ent = _norm_entity(a.get("primary_entity"))
        if ent:
            idx_entity[ent].append(a)
        ga = a.get("geo_anchor")
        gs = a.get("geo_state")
        if ga and ga.count(":") >= 2:
            idx_geo[("city", ga)].append(a)
        if gs:
            idx_geo[("state", gs)].append(a)
        su = a.get("salient_unit")
        sn = a.get("salient_number")
        if su and sn is not None:
            key_val = round(float(sn), 2)
            idx_salient_num[(su, key_val)].append(a)

    # Run all 6+ operators
    candidates: list[ComboCandidate] = []
    candidates.extend(_gen_g1_parallel_family(idx_predicate, single_scores=single_scores))
    candidates.extend(_gen_g1b_multi_honor(idx_entity, single_scores=single_scores))
    candidates.extend(_gen_g2_persona_crossroads(idx_entity, single_scores=single_scores))
    candidates.extend(_gen_g3_civic_collision(idx_geo, single_scores=single_scores))
    candidates.extend(_gen_g4_numeric_rhyme(idx_salient_num, single_scores=single_scores))
    candidates.extend(_gen_g5_orthogonal_yardstick(rep_atoms, single_scores=single_scores))
    candidates.extend(_gen_g6_llm_scout(atom_map, g6_proposals, single_scores=single_scores))

    # Deduplicate by exact atom_id tuple keeping highest score
    best_by_key: dict[tuple[str, ...], ComboCandidate] = {}
    for c in candidates:
        prev = best_by_key.get(c.atom_ids)
        if prev is None or c.score > prev.score:
            best_by_key[c.atom_ids] = c

    ranked = sorted(best_by_key.values(), key=lambda c: (-c.score, -c.w1_score, c.combo_id))
    ranked = ranked[:max_candidates]

    # Diversity selection: soft cap max_appearances_per_entity = 2 in top 50,
    # max 1 atom reused across top 50, plus balanced generator quota on pass 1.
    selected: list[ComboCandidate] = []
    selected_ids: set[str] = set()
    ent_counts: Counter[str] = Counter()
    atom_counts: Counter[str] = Counter()
    gen_counts: Counter[str] = Counter()

    per_gen_soft_cap = max(6, top_k // 5)

    def _try_pass(max_ent: int, max_atom: int, enforce_gen_cap: bool) -> None:
        for c in ranked:
            if len(selected) >= top_k:
                return
            if c.combo_id in selected_ids:
                continue
            if enforce_gen_cap and gen_counts[c.generator] >= per_gen_soft_cap:
                continue
            if any(atom_counts[aid] >= max_atom for aid in c.atom_ids):
                continue
            unique_ents = {_norm_entity(e) for e in c.entities if _norm_entity(e) and _norm_entity(e) != "unknown"}
            if any(ent_counts[e] >= max_ent for e in unique_ents):
                continue
            selected.append(c)
            selected_ids.add(c.combo_id)
            gen_counts[c.generator] += 1
            for aid in c.atom_ids:
                atom_counts[aid] += 1
            for e in unique_ents:
                ent_counts[e] += 1

    # Pass 1: strict diversity (disjoint atoms, max 2 per entity, balanced generators)
    _try_pass(max_ent=2, max_atom=1, enforce_gen_cap=True)
    # Pass 2: drop generator cap, keep strict entity & atom caps
    _try_pass(max_ent=2, max_atom=1, enforce_gen_cap=False)
    # Pass 3: relax entity/atom caps slightly only if pool is small
    _try_pass(max_ent=4, max_atom=2, enforce_gen_cap=False)
    # Pass 4: fill remaining by score if requested top_k still not reached
    for c in ranked:
        if len(selected) >= top_k:
            break
        if c.combo_id not in selected_ids:
            selected.append(c)
            selected_ids.add(c.combo_id)

    return selected


# ---------------------------------------------------------------------------
# Historical Combination Redundancy Audit
# ---------------------------------------------------------------------------


def audit_historical_combos_redundancy(
    conn: sqlite3.Connection, combo_rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """Run Stage 0 ``forbidden_pair`` over historical combinations to measure veto rates."""
    atom_ids: set[str] = set()
    for row in combo_rows:
        ids = row.get("atom_ids")
        if not ids and row.get("atom_ids_json"):
            try:
                ids = json.loads(row["atom_ids_json"])
            except Exception:
                ids = []
        if isinstance(ids, (list, tuple)):
            for aid in ids:
                if isinstance(aid, str) and aid:
                    atom_ids.add(aid)

    atom_map: dict[str, dict[str, Any]] = {}
    id_list = sorted(atom_ids)
    for i in range(0, len(id_list), 900):
        sub = id_list[i : i + 900]
        ph = ",".join("?" for _ in sub)
        rows = conn.execute(
            f"""
            SELECT m.atom_id, m.parent_group_id, m.raw_title, m.canonical_proposition,
                   m.twin_equivalence_id, m.entailment_group_id, m.story_cluster_id,
                   s.primary_entity, s.primary_entity_type, s.predicate_family
            FROM market_atoms m
            LEFT JOIN atom_semantics s ON s.atom_id = m.atom_id
            WHERE m.atom_id IN ({ph})
            """,
            sub,
        ).fetchall()
        for r in rows:
            atom_map[r[0]] = {
                "atom_id": r[0],
                "parent_group_id": r[1],
                "raw_title": r[2],
                "canonical_proposition": r[3],
                "twin_equivalence_id": r[4],
                "entailment_group_id": r[5],
                "story_cluster_id": r[6],
                "primary_entity": r[7],
                "primary_entity_type": r[8],
                "predicate_family": r[9],
            }

    total_checked = 0
    vetoed_combos = 0
    reason_counts: Counter[str] = Counter()
    pair_reason_counts: Counter[str] = Counter()
    samples: list[dict[str, Any]] = []

    for row in combo_rows:
        ids = row.get("atom_ids")
        if not ids and row.get("atom_ids_json"):
            try:
                ids = json.loads(row["atom_ids_json"])
            except Exception:
                ids = []
        if not isinstance(ids, (list, tuple)):
            continue
        members = [atom_map[aid] for aid in ids if aid in atom_map]
        if len(members) < 2:
            continue
        total_checked += 1
        reasons: list[str] = []
        for a, b in itertools.combinations(members, 2):
            veto, reason = forbidden_pair(a, b)
            if veto:
                reasons.append(reason)
                pair_reason_counts[reason] += 1
        if reasons:
            vetoed_combos += 1
            reason_counts[reasons[0]] += 1
            if len(samples) < 15:
                samples.append(
                    {
                        "item_key": row.get("item_key") or row.get("combo_id"),
                        "primary_reason": reasons[0],
                        "all_reasons": sorted(set(reasons)),
                        "titles": [m.get("raw_title") for m in members],
                    }
                )

    return {
        "total_combos_checked": total_checked,
        "vetoed_combos": vetoed_combos,
        "veto_rate": round(vetoed_combos / max(1, total_checked), 4),
        "primary_reason_counts": dict(reason_counts.most_common()),
        "pair_reason_counts": dict(pair_reason_counts.most_common()),
        "sample_vetoed": samples,
    }


# ---------------------------------------------------------------------------
# Supervised E2_ComboRanker (trained on real graded combinations!)
# ---------------------------------------------------------------------------

_COMBO_GENS = (
    "G1_parallel_family",
    "G1b_multi_honor",
    "G2_persona_crossroads",
    "G3_civic_collision",
    "G4_numeric_rhyme",
    "G5a_contested_yardstick",
    "G5b_longshot_yardstick",
    "G6_llm_scout",
    "matched_random_control",
)


def _combo_feature_vector(
    generator: str,
    feats: dict[str, Any],
    w1_score: float = 0.0,
) -> list[float]:
    vec = [1.0 if generator == g else 0.0 for g in _COMBO_GENS]
    for key, scale in (
        ("fam_floor", 4.0),
        ("fam_mean", 4.0),
        ("prob_tension", 1.0),
        ("intuition_inversion", 1.0),
        ("stakes_contrast", 4.0),
        ("antipodal_bonus", 1.0),
        ("ordinary_ingredients", 1.0),
        ("group_cohesion", 1.0),
        ("synergy_score", 1.0),
        ("tier2_snap", 4.0),
        ("tier2_humor", 4.0),
        ("tier2_lift", 4.0),
        ("tier2_play", 4.0),
    ):
        raw = feats.get(key)
        vec.append(float(raw) / scale if raw is not None else 0.0)
    vec.append(float(w1_score) / 5.0)
    return vec


class E2_ComboRanker:
    """L2-regularized ridge synergy ranker fitted on live combination grades."""

    def __init__(self, *, l2: float = 2.0) -> None:
        self.l2 = l2
        self.weights: list[float] = []
        self.bias: float = 0.5
        self.cv_r2_or_auc: float | None = None

    def _target(self, answer: str) -> float:
        return {"great": 1.0, "keep": 0.55, "fix": 0.40, "dull": 0.0, "drop": 0.0}.get(
            (answer or "").strip().lower(), 0.0
        )

    def fit(self, labeled_rows: list[dict[str, Any]]) -> dict[str, Any]:
        if len(labeled_rows) < 6:
            return {"status": "insufficient_data", "n": len(labeled_rows)}
        X = [
            _combo_feature_vector(
                str(r.get("generator") or ""),
                r.get("feature_dict") or {},
                float(r.get("w1_score") or 0.0),
            )
            for r in labeled_rows
        ]
        y = [self._target(str(r.get("answer") or "")) for r in labeled_rows]
        d = len(X[0])
        n = len(X)
        # Solve closed-form ridge (X^T X + l2 I) w = X^T (y - mean) via numpy if present
        y_mean = sum(y) / n
        try:
            import numpy as np  # type: ignore

            Xn = np.asarray(X, dtype=np.float64)
            yn = np.asarray(y, dtype=np.float64) - y_mean
            A = Xn.T @ Xn + self.l2 * np.eye(d, dtype=np.float64)
            b = Xn.T @ yn
            w = np.linalg.solve(A, b)
            self.weights = [float(v) for v in w]
            self.bias = float(y_mean)

            # Quick leave-one-out ranking AUC (great vs non-great)
            y_bin = [1 if str(r.get("answer") or "").lower() == "great" else 0 for r in labeled_rows]
            loo_preds: list[float] = []
            for i in range(n):
                mask = [j for j in range(n) if j != i]
                Xm = Xn[mask]
                ym = yn[mask]
                wm = np.linalg.solve(Xm.T @ Xm + self.l2 * np.eye(d), Xm.T @ ym)
                loo_preds.append(float(Xn[i] @ wm + y_mean))
            n_pos = sum(y_bin)
            n_neg = n - n_pos
            if n_pos > 0 and n_neg > 0:
                wins = 0.0
                for i in range(n):
                    if y_bin[i] != 1:
                        continue
                    for j in range(n):
                        if y_bin[j] != 0:
                            continue
                        if loo_preds[i] > loo_preds[j]:
                            wins += 1.0
                        elif loo_preds[i] == loo_preds[j]:
                            wins += 0.5
                self.cv_r2_or_auc = wins / float(n_pos * n_neg)
        except Exception:
            self.weights = [0.0] * d
            self.bias = y_mean
        return {
            "status": "ok",
            "n": n,
            "n_great": sum(1 for r in labeled_rows if str(r.get("answer") or "").lower() == "great"),
            "loo_auc_great": round(self.cv_r2_or_auc, 4) if self.cv_r2_or_auc is not None else None,
        }

    def score(self, cand: ComboCandidate) -> float:
        if not self.weights:
            return cand.score
        x = _combo_feature_vector(cand.generator, cand.feature_dict, float(cand.w1_score))
        raw = self.bias + sum(wi * xi for wi, xi in zip(self.weights, x))
        return max(0.0, min(1.0, float(raw)))

    def rerank(self, candidates: list[ComboCandidate], *, alpha: float = 0.55) -> list[ComboCandidate]:
        if not self.weights:
            return candidates
        from dataclasses import replace as _dc_replace

        out: list[ComboCandidate] = []
        for c in candidates:
            e2_s = self.score(c)
            blended = round(alpha * e2_s + (1.0 - alpha) * c.score, 5)
            fd = dict(c.feature_dict)
            fd["e2_combo_pred"] = round(e2_s, 4)
            out.append(_dc_replace(c, score=blended, feature_dict=fd))
        out.sort(key=lambda c: (-c.score, -c.w1_score, c.combo_id))
        return out
