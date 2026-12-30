"""Recall and promote clean headline answers within existing Search inventory (#14073).

- For ``oscars`` and ``_ALTERNATIVES``: preserves exact ``rank_instant_answers``
  headline promotion, upstream volume tie-order (``volume=0``), and original
  source count expression.
- For all other queries: keeps sport-match-first (#7259), contested-before-decided
  (#8726 / #14522), name overrides (#14459), and outcome/game-line ordering
  (#14522 / #10230) strictly ahead of title cleanup, while applying two
  non-conflicting reader improvements:
  1. Stably demoting literal fill-in-the-blank template stems (``___``) only
     within consecutive runs sharing the same ``(sport_cohort, decided_band)``
     on first-page ``promote_market`` after top-10 page selection (leaving
     ``prioritize_window`` untouched for non-alias queries).
  2. Promoting exact major-league pro clubs ahead of college and other matched
     teams on every game page (``_order_teams``) without dropping any matched team.
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import UTC, datetime

from app.config.major_team_search import MAJOR_TEAM_QUERY_ALIASES
from app.utils.instant_answer_ranking import _SHORT, Candidate, rank_instant_answers
from app.utils.market_label_normalization import rewrite_venue_league_vocabulary
from app.utils.search_side_markets import SIDE_MARKET_ALIASES, lead_rows_first, lead_wordings
from app.utils.search_winner_first import (
    CHAMPION_BOARD_WORDINGS,
    as_shown,
    event_wordings,
    is_the_events_winner_board,
    phrase_alternatives,
    winner_rows_first,
)
from app.utils.sport_keys import SPORT_PREFIX_TO_LLM_CATEGORY

# Whole-query only. Preserve literal recall alongside each alternative. Short forms
# here must also reach titles that omit the city, given name or official subtitle.
_ALTERNATIVES = {
    "niners": ("49ers",),
    "wolves": ("timberwolves",),
    "mahommes": ("mahomes",),
    "wemby": ("wembanyama",),
    "gta 6": ("grand theft auto", "vi"),
    "gta vi": ("grand theft auto", "6"),
    "fed cut": ("federal reserve", "cut"),
}

# Match literal fill-in-the-blank underscores (e.g. "above ___ ?") without disturbing
# Polymarket "...?" date-ladder titles whose order #14522 explicitly pins.
_TEMPLATE_FRAGMENT_RE = re.compile(r"_{2,}")

# Route-equivalent query parsing and cohort priority constants (mirroring
# backend/app/routes/events.py so page-1 blank cleanup never swaps across
# title/option, tight/scattered, exact, scope, league, or weather-core tiers).
_MATCHUP_CONNECTORS: frozenset[str] = frozenset({"vs", "vs.", "v", "v.", "versus", "@"})
_SEARCH_EDGE_PUNCTUATION = "?!.,;:'\"()[]{}"
_SEARCH_SCAFFOLDING: frozenset[str] = frozenset({
    "who", "what", "when", "where", "which", "whose", "why", "how",
    "will", "would", "is", "are", "be", "does", "do", "did", "can", "could", "should",
    "the", "a", "an", "of", "to", "in", "on", "for", "by", "at", "with", "about",
    "go", "going", "get", "happen", "decision", "price", "odds", "chances",
})
_SEARCH_TERM_SYNONYMS: dict[str, str] = {
    "champion": "winner",
    "champions": "winner",
    "championship": "winner",
    "champ": "winner",
    "winner": "champion",
    "fired": "head coach",
    "superbowl": "super bowl",
    "emmys": "emmy",
    "emmy": "emmys",
    "grammys": "grammy",
    "grammy": "grammys",
    "oscars": "oscar",
    "tonys": "tony",
    "elections": "election",
    "president": "presidential",
}
_QUERY_PHRASE_ALIASES: dict[tuple[str, ...], tuple[tuple[str, ...], ...]] = {
    ("march", "madness"): (("college", "basketball"), ("ncaa", "tournament")),
    ("final", "four"): (("college", "basketball"), ("ncaa", "tournament")),
    ("big", "dance"): (("college", "basketball"), ("ncaa", "tournament")),
    ("ncaa", "tournament"): (("college", "basketball"),),
    ("ncaa", "basketball"): (("college", "basketball"),),
    ("division", "series"): (("alds",), ("nlds",)),
    ("championship", "series"): (("alcs",), ("nlcs",)),
    ("nba", "finals"): (("pro", "basketball", "champion"),),
    **SIDE_MARKET_ALIASES,  # #14073: the same entries as routes/events.py
}
_LEAGUE_TOKENS: frozenset[str] = frozenset({
    "nba", "wnba", "nfl", "nhl", "mlb", "mls", "epl", "ncaab", "ncaaf",
    "wncaab", "wncaaf",
})
_LEAGUE_SUPERSETS: dict[str, list[str]] = {
    "nba": ["wnba"],
    "ncaab": ["wncaab"],
    "ncaaf": ["wncaaf"],
}
_LEAGUE_FULL_PHRASES: dict[str, tuple[str, ...]] = {
    "wnba": ("women's pro basketball", "womens pro basketball"),
    "wncaab": ("women's college basketball", "womens college basketball"),
    "wncaaf": ("women's college football", "womens college football"),
}
_VENUE_VOCAB_EQUIVALENTS: tuple[tuple[str, str], ...] = (
    ("nba", "pro basketball"),
    ("wnba", "women's pro basketball"),
    ("nfl", "pro football"),
    ("nhl", "pro hockey"),
    ("mlb", "pro baseball"),
)
_SCOPE_QUALIFIERS: frozenset[str] = frozenset({
    "conference", "eastern", "western", "division", "divisional",
    "finals", "semifinal", "semifinals", "quarterfinal", "quarterfinals",
    "all-star", "all star", "allstar", "in-season", "play-in", "playin",
    "summer league", "preseason",
})
_WEATHER_CORE_RE = re.compile(
    r"\b(?:temperature|temperatures|rain|rains|raining|rainfall|"
    r"snow|snows|snowing|snowfall|storm|storms|stormy|"
    r"hurricane|hurricanes|cyclone|cyclones|"
    r"tornado|tornados|tornadoes|blizzard|blizzards)\b",
    re.IGNORECASE,
)
_SEARCH_WORD_RE = re.compile(r"[a-z0-9]+")

# Map normalized exact nickname/spelling aliases to matching major-league (sport_key, team_name) entries.
_MAJOR_ALIAS_LOOKUP: dict[str, list[tuple[str, str]]] = {}
for (_sport_key, _team_name), _aliases in MAJOR_TEAM_QUERY_ALIASES.items():
    for _alias in _aliases:
        _norm_alias = " ".join(_alias.casefold().split())
        _MAJOR_ALIAS_LOOKUP.setdefault(_norm_alias, []).append((_sport_key, _team_name))
    _norm_full = " ".join(_team_name.casefold().split())
    _MAJOR_ALIAS_LOOKUP.setdefault(_norm_full, []).append((_sport_key, _team_name))


def recall(terms: list[str]) -> tuple[str, ...] | None:
    values = _ALTERNATIVES.get(" ".join(terms).casefold())
    return values if values and len(values) == len(terms) else None


def _norm_words(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.casefold())
    return " ".join(
        "".join(
            c if c.isalnum() else " " for c in folded if not unicodedata.combining(c)
        ).split()
    )


def _normalize_query(query: str) -> str:
    return " ".join(query.casefold().split())


def _is_alias_query(query: str) -> bool:
    return query == "oscars" or query in _ALTERNATIVES


def _is_template_fragment(title: str) -> bool:
    return bool(_TEMPLATE_FRAGMENT_RE.search(title))


def _owned(text: str, query: str) -> bool:
    words = _norm_words(text)
    if not words:
        return False
    full = f" {words} "
    if query in ("gta vi", "gta 6"):
        return any(
            f" {name} {number} " in full
            for name in ("grand theft auto", "gta")
            for number in ("6", "vi")
        )
    if query == "fed cut":
        return (" fed " in full or " federal reserve " in full) and any(
            f" {word} " in full for word in ("cut", "cuts", "cutting")
        )
    if query == "oscars":
        # Keep the existing singular recall arm and awards twin folding.
        # Never promote a person solely for having the first name Oscar.
        return any(
            form in full for form in (" oscars ", " academy awards ", " oscar winner ")
        )
    if query in _ALTERNATIVES:
        alt = _norm_words(_ALTERNATIVES[query][0])
        return f" {alt} " in full
    return False


def _item_field(item: object, key: str) -> object:
    """Read a field from dicts, namespaces, or ORM rows without lazy loading."""
    if isinstance(item, dict):
        return item.get(key)
    d = getattr(item, "__dict__", None)
    if isinstance(d, dict):
        if key in d:
            return d[key]
        if "_sa_instance_state" in d:
            return None
    return getattr(item, key, None)


def _sport_cohort(item: object) -> str:
    """Return a normalized sport/category cohort key for safe template demotion."""
    llm_cat = str(_item_field(item, "llm_sport_category") or "").strip().casefold()
    if llm_cat and llm_cat not in {"other", "unknown", "none"}:
        return llm_cat
    sp = _item_field(item, "sport")
    if sp is not None and not isinstance(sp, str):
        sp = _item_field(sp, "key")
    sp_str = str(sp or _item_field(item, "sport_key") or "").strip().casefold()
    if sp_str:
        return SPORT_PREFIX_TO_LLM_CATEGORY.get(sp_str.split("_", 1)[0], sp_str)
    cat = str(_item_field(item, "category") or "").strip().casefold()
    if cat and cat not in {"other", "unknown", "none"}:
        return cat
    return ""


def _orm_outcome_prints_a_price(outcome: object) -> bool:
    """Mirror ``futures_market_snapshot.outcome_prints_a_price`` without cyclic import."""
    try:
        inst_dict = outcome.__dict__
    except AttributeError:
        return False
    value = inst_dict.get("current_probability")
    if value is None:
        return False
    try:
        float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return True


def _decided_band(item: object) -> int:
    """Match events.py::_search_board_decided_band (0=contested, 1/2/3=decided)."""
    printed: list[float] = []
    if isinstance(item, dict):
        outcomes = (
            item.get("top_outcomes")
            if item.get("top_outcomes") is not None
            else item.get("outcomes")
        )
        for o in outcomes or []:
            if not isinstance(o, dict):
                continue
            raw_p = o.get("probability") if "probability" in o else o.get("current_probability")
            if raw_p is None or isinstance(raw_p, bool):
                continue
            try:
                p = float(raw_p)
            except (TypeError, ValueError):
                return 0
            if not math.isfinite(p):
                return 0
            printed.append(p)
    else:
        for o in _item_field(item, "outcomes") or []:
            if isinstance(o, dict):
                raw_p = o.get("probability") if "probability" in o else o.get("current_probability")
                if raw_p is None or isinstance(raw_p, bool):
                    continue
                try:
                    p = float(raw_p)
                except (TypeError, ValueError):
                    return 0
            else:
                if not _orm_outcome_prints_a_price(o):
                    continue
                try:
                    p = float(_item_field(o, "current_probability"))
                except (TypeError, ValueError):
                    return 0
            if not math.isfinite(p):
                return 0
            printed.append(p)
    if not printed:
        return 0
    if all(p >= 0.98 or p <= 0.02 for p in printed):
        return 3
    if all(p >= 0.96 or p <= 0.04 for p in printed):
        return 2
    if all(p >= 0.95 or p <= 0.05 for p in printed):
        return 1
    return 0


def _build_query_context(raw_query: str) -> dict:
    """Mirror events.py query expansion so cohort keys match upstream route ranks."""
    q = " ".join((raw_query or "").split())
    if not q:
        return {
            "raw": "",
            "strict_q": "",
            "folded_q": "",
            "low": [],
            "choices": [],
            "alias_lows": [],
            "absent_scope_pats": [],
            "wrong_league_pats": [],
            "wrong_league_prefixes": (),
            "wrong_league_phrases": (),
            "is_weather": False,
        }
    words = q.split()
    kept_words = [
        w
        for i, w in enumerate(words)
        if not (
            0 < i < len(words) - 1
            and (w.casefold() in _MATCHUP_CONNECTORS or w.casefold() == "at")
        )
    ]
    subject = " ".join(kept_words) if kept_words else q
    raw_terms = subject.split()
    cleaned = [t.strip(_SEARCH_EDGE_PUNCTUATION) for t in raw_terms]
    cleaned = [t for t in cleaned if t] or raw_terms
    if len(cleaned) >= 3:
        stripped = [
            t
            for i, t in enumerate(cleaned)
            if any(ch.isalnum() for ch in t)
            and t.lower() not in _SEARCH_SCAFFOLDING
            and not (0 < i < len(cleaned) - 1 and t.lower() in _MATCHUP_CONNECTORS)
        ]
        terms = stripped if stripped else cleaned
    else:
        terms = cleaned

    low: list[tuple[str, str]] = [
        (t.lower(), (_SEARCH_TERM_SYNONYMS.get(t.lower()) or "").lower())
        for t in terms
    ]
    choices: list[list[list[str]]] = []
    for t, e in low:
        alts = [seq for seq in (_name_words(t), _name_words(e)) if seq]
        if alts:
            choices.append(alts)

    lowered_terms = [t.lower() for t in terms]
    alias_lows: list[list[tuple[str, str]]] = []
    for alias, canonicals in _QUERY_PHRASE_ALIASES.items():
        width = len(alias)
        for start in range(len(lowered_terms) - width + 1):
            if tuple(lowered_terms[start : start + width]) != alias:
                continue
            for canonical in canonicals:
                cand = terms[:start] + list(canonical) + terms[start + width :]
                cand_low = [
                    (c.lower(), (_SEARCH_TERM_SYNONYMS.get(c.lower()) or "").lower())
                    for c in cand
                ]
                if [c.lower() for c in cand] != lowered_terms and cand_low not in alias_lows:
                    alias_lows.append(cand_low)
            break

    query_blob = " ".join(t for t, _ in low)
    absent_scope_pats = [
        re.compile(rf"\b{re.escape(sq)}\b", re.IGNORECASE)
        for sq in _SCOPE_QUALIFIERS
        if sq not in query_blob
    ]

    query_leagues = {t for t, _ in low if t in _LEAGUE_TOKENS}
    demote_leagues = sorted(
        {
            sup
            for ql in query_leagues
            for sup in _LEAGUE_SUPERSETS.get(ql, [])
            if sup not in query_leagues
        }
    )
    wrong_league_pats = [re.compile(rf"\b{re.escape(d)}\b", re.IGNORECASE) for d in demote_leagues]
    wrong_league_prefixes = tuple(f"kx{d}" for d in demote_leagues)
    wrong_league_phrases = tuple(
        ph for d in demote_leagues for ph in _LEAGUE_FULL_PHRASES.get(d, ())
    )

    return {
        "raw": q,
        "strict_q": " ".join(q.lower().split()).rstrip("?!").strip(),
        "folded_q": " ".join(re.sub(r"[^a-z0-9]+", " ", q.lower()).split()),
        "low": low,
        "choices": choices,
        "alias_lows": alias_lows,
        "absent_scope_pats": absent_scope_pats,
        "wrong_league_pats": wrong_league_pats,
        "wrong_league_prefixes": wrong_league_prefixes,
        "wrong_league_phrases": wrong_league_phrases,
        "is_weather": len(low) == 1 and low[0][0] == "weather",
    }


def _name_words(text: str | None) -> list[str]:
    folded = (text or "").lower().replace("'", "").replace("’", "")
    return _SEARCH_WORD_RE.findall(folded)


def _text_matches_low(text: str, low: list[tuple[str, str]]) -> bool:
    if not low:
        return False
    n = text.lower()
    return all((t in n) or (bool(e) and e in n) for t, e in low)


def _name_holds_terms_tightly(name: str, choices: list[list[list[str]]]) -> bool:
    words = _name_words(name)

    def _phrase_from(i: int, k: int) -> bool:
        if k == len(choices):
            return True
        for seq in choices[k]:
            end = i + len(seq)
            if end <= len(words) and all(
                w.startswith(s) for w, s in zip(words[i:end], seq)
            ) and _phrase_from(end, k + 1):
                return True
        return False

    if any(_phrase_from(i, 0) for i in range(len(words))):
        return True

    def _whole(seq: list[str]) -> bool:
        n = len(seq)
        return any(words[i : i + n] == seq for i in range(len(words) - n + 1))

    return all(any(_whole(seq) for seq in alts) for alts in choices)


def _holds_every_term_at_a_word_start(text: str, low: list[tuple[str, str]]) -> bool:
    return all(
        any(
            bool(alt) and re.search(r"(?<![^\W_])" + re.escape(alt), text)
            for alt in (t, e)
        )
        for t, e in low
    )


def _item_outcomes(item: object) -> list:
    if isinstance(item, dict):
        raw = item.get("top_outcomes")
        if raw is None:
            raw = item.get("outcomes")
        return list(raw or [])
    return list(_item_field(item, "outcomes") or [])


def _title_candidate_forms(name: str) -> list[str]:
    forms = [name]
    low_name = name.casefold()
    rewritten = rewrite_venue_league_vocabulary(name)
    if rewritten != name:
        forms.append(rewritten)
    for league_tok, venue_phrase in _VENUE_VOCAB_EQUIVALENTS:
        if re.search(rf"\b{re.escape(league_tok)}\b", low_name):
            forms.append(re.sub(rf"\b{re.escape(league_tok)}\b", venue_phrase, name, flags=re.IGNORECASE))
        if venue_phrase in low_name:
            forms.append(re.sub(rf"\b{re.escape(venue_phrase)}\b", league_tok, name, flags=re.IGNORECASE))
    return forms


def _item_exact_title_tier(name: str, ctx: dict) -> int:
    strict_q = ctx["strict_q"]
    if not strict_q:
        return 2
    folded_q = ctx["folded_q"]
    for candidate in (name,):
        if " ".join(candidate.lower().split()).rstrip("?!").strip() == strict_q:
            return 0
    if folded_q and " ".join(re.sub(r"[^a-z0-9]+", " ", name.lower()).split()) == folded_q:
        return 1
    return 2


def _item_title_matches_query(item: object, name: str, ctx: dict) -> bool:
    low = ctx["low"]
    if not low:
        return False
    forms = _title_candidate_forms(name)
    for form in forms:
        if _text_matches_low(form, low):
            return True
    for alias_low in ctx["alias_lows"]:
        for form in forms:
            if _text_matches_low(form, alias_low):
                return True
    if ctx["is_weather"]:
        llm_cat = str(_item_field(item, "llm_sport_category") or "").strip().casefold()
        cat = str(_item_field(item, "category") or "").strip().casefold()
        if llm_cat == "weather" or cat == "weather":
            return True
    return False


def _item_is_interior_outcome_only(item: object, ctx: dict) -> bool:
    low = ctx["low"]
    if not low:
        return False
    names: list[str] = []
    for o in _item_outcomes(item):
        o_name = o.get("name") if isinstance(o, dict) else _item_field(o, "name")
        if o_name:
            names.append(str(o_name).lower())
    hits = [n for n in names if all((t in n) or (bool(e) and e in n) for t, e in low)]
    if not hits:
        return False
    return not any(_holds_every_term_at_a_word_start(n, low) for n in hits)


def _item_is_wrong_league(item: object, name: str, ctx: dict) -> bool:
    pats = ctx["wrong_league_pats"]
    if not pats:
        return False
    rewritten = rewrite_venue_league_vocabulary(name)
    for text in (name, rewritten):
        if any(p.search(text) for p in pats):
            return True
    low_name = name.casefold()
    if any(ph in low_name for ph in ctx["wrong_league_phrases"]):
        return True
    ticker = str(_item_field(item, "external_id") or "").lower()
    if ticker and ticker.startswith(ctx["wrong_league_prefixes"]):
        return True
    sp = _item_field(item, "sport")
    if sp is not None and not isinstance(sp, str):
        sp = _item_field(sp, "key")
    for meta in (
        str(sp or ""),
        str(_item_field(item, "sport_key") or ""),
        str(_item_field(item, "sport_name") or ""),
    ):
        if meta and any(p.search(meta) or meta.lower().endswith(f"_{p.pattern[2:-2]}") for p in pats):
            return True
    return False


def _run_cohort_key(item: object, ctx: dict) -> tuple:
    """Return full route-priority cohort key for safe consecutive-run blank cleanup."""
    name = str(_item_field(item, "name") or "")
    sport = _sport_cohort(item)
    band = _decided_band(item)
    exact_tier = _item_exact_title_tier(name, ctx)
    if not ctx["low"]:
        return (sport, band, exact_tier, False, True, False, False, False, False)

    title_hit = _item_title_matches_query(item, name, ctx)
    tight_hit = (
        any(_name_holds_terms_tightly(form, ctx["choices"]) for form in _title_candidate_forms(name))
        if title_hit and len(ctx["choices"]) >= 2
        else True
    )
    topic_core = (
        ctx["is_weather"]
        and band == 0
        and sport == "weather"
        and bool(_WEATHER_CORE_RE.search(name))
    )
    extra_scope = any(p.search(name) for p in ctx["absent_scope_pats"])
    interior_only = False if title_hit else _item_is_interior_outcome_only(item, ctx)
    wrong_league = _item_is_wrong_league(item, name, ctx)
    return (
        sport,
        band,
        exact_tier,
        title_hit,
        tight_hit,
        topic_core,
        extra_scope,
        interior_only,
        wrong_league,
    )


def _demote_template_stems_in_consecutive_runs(
    items: list, raw_query: str = ""
) -> list:
    """Stably demote ``___`` template stems inside equivalent consecutive runs."""
    n = len(items)
    if n < 2:
        return items
    ctx = _build_query_context(raw_query)
    keys = [_run_cohort_key(item, ctx) for item in items]
    out: list | None = None
    start = 0
    while start < n:
        cohort = keys[start]
        end = start + 1
        while end < n and keys[end] == cohort:
            end += 1
        if end - start >= 2:
            run = items[start:end]
            clean = [x for x in run if not _is_template_fragment(str(_item_field(x, "name") or ""))]
            stems = [x for x in run if _is_template_fragment(str(_item_field(x, "name") or ""))]
            if clean and stems:
                reordered = clean + stems
                if any(a is not b for a, b in zip(run, reordered)):
                    if out is None:
                        out = list(items)
                    out[start:end] = reordered
        start = end
    return items if out is None else out


def headline(query: str, cards: list[dict], *, dropdown: bool = False) -> dict | None:
    """Return the page's best eligible answer for alias queries, retaining all records.

    For general queries returns ``None`` so upstream dropdown ordering stays untouched.
    """
    if not query:
        return None
    query = _normalize_query(query)
    if not _is_alias_query(query):
        return None
    now = datetime.now(UTC)
    eligible: dict[str, dict] = {}
    seen: set[str] = set()
    tiers: dict[tuple[int, bool], list[Candidate]] = {}
    canonical = _SHORT.get(query) or _ALTERNATIVES[query][0]
    for index, card in enumerate(cards):
        if (
            not isinstance(card, dict)
            or card.get("no_recent_probability")
            or card.get("related_game_listing")
        ):
            continue
        title = card.get("text" if dropdown else "name")
        key = card.get("market_id" if dropdown else "id")
        if not isinstance(title, str) or not key or str(key) in seen:
            continue
        if card.get("status", "open" if dropdown else None) != "open":
            continue
        expiry = card.get("resolution_date")
        if expiry is not None:
            try:
                expiry = datetime.fromisoformat(expiry)
                if expiry.tzinfo is None or expiry <= now:
                    continue
            except (ValueError, TypeError):
                continue
        owns = _owned(title, query)
        if not owns and not any(
            isinstance(o, dict) and _owned(str(o.get("name", "")), query)
            for o in (card.get("top_outcomes") or [])
        ):
            continue
        # Preserve the upstream volume order within a tier. The serialized
        # result intentionally omits trade volume, so do not invent a price.
        tier = card.get("market_tier")
        priority = (0 if tier in (1, 2, 3) else 2 if tier in (4, 5) else 1, not owns)
        seen.add(str(key))
        order = f"{index:08d}"
        tiers.setdefault(priority, []).append(
            Candidate(
                key=order,
                name=title,
                status="open",
                volume=0,
                sources=len(card.get("contributing_sources") or (card.get("source"),)),
                entities=(canonical,),
                expires=expiry,
            )
        )
        eligible[order] = card
    if not tiers:
        return None
    winners = rank_instant_answers(query, tiers[min(tiers)], now=now)
    return eligible[winners[0].key] if winners else None


def prioritize_window(markets: list, expanded: list) -> list:
    """Reorder alias headline only; leave non-alias window selection intact."""
    query = _normalize_query(" ".join(term for term, _ in expanded))
    if len(markets) < 2 or not query or not _is_alias_query(query):
        return markets

    cards = []
    for m in markets:
        expiry = getattr(m, "resolution_date", None)
        cards.append(
            {
                "id": getattr(m, "id", None),
                "name": getattr(m, "name", None),
                "status": getattr(m, "status", None),
                "market_tier": getattr(m, "market_tier", None),
                "resolution_date": expiry.isoformat()
                if isinstance(expiry, datetime)
                else expiry,
            }
        )
    winner = headline(query, cards)
    if winner is None or winner is cards[0]:
        return markets
    index = cards.index(winner)
    return [markets[index], *markets[:index], *markets[index + 1 :]]


def _order_teams(query: str, teams: list) -> list:
    """Promote exact major-league pro clubs without dropping any matched team."""
    if len(teams) < 2:
        return teams
    norm_query = _normalize_query(query)
    major_hits = _MAJOR_ALIAS_LOOKUP.get(norm_query)
    if not major_hits:
        return teams
    target_pairs = {(sk.casefold(), name.casefold()) for sk, name in major_hits}
    has_major = any(
        isinstance(t, dict)
        and (
            str(t.get("sport_key") or "").casefold(),
            str(t.get("name") or "").casefold(),
        )
        in target_pairs
        for t in teams
    )
    if not has_major:
        return teams

    majors: list = []
    others: list = []
    for t in teams:
        if not isinstance(t, dict):
            others.append(t)
            continue
        sk = str(t.get("sport_key") or "").casefold()
        name = str(t.get("name") or "").casefold()
        if (sk, name) in target_pairs:
            majors.append(t)
        else:
            others.append(t)
    new_teams = majors + others
    if len(new_teams) == len(teams) and all(a is b for a, b in zip(new_teams, teams)):
        return teams
    return new_teams


def _has_dominant_top_outcome_match(card: object, ctx: dict) -> bool:
    """Return True if card's #1 leading outcome matches the query at >= 35%."""
    if not isinstance(card, dict):
        return False
    top_outcomes = card.get("top_outcomes") or []
    if not top_outcomes or not isinstance(top_outcomes[0], dict):
        return False
    lead = top_outcomes[0]
    lead_name = str(lead.get("name") or "")
    if not lead_name or not _text_matches_low(lead_name, ctx["low"]):
        return False
    prob = lead.get("probability")
    if isinstance(prob, (int, float)) and not isinstance(prob, bool) and prob >= 0.35:
        return True
    pct = lead.get("pct")
    if isinstance(pct, (int, float)) and not isinstance(pct, bool) and pct >= 35:
        return True
    return False


def _other_wordings(words: list[str]) -> list[list[str]]:
    """The route's own other wordings, over this module's copy of the phrase table."""
    return phrase_alternatives(words, _QUERY_PHRASE_ALIASES, CHAMPION_BOARD_WORDINGS)


def _leads_a_winner_question(title: str, raw_query: str, ctx: dict) -> bool:
    """The card is the winner board of the event a winner question names (#14073).

    A served title is the reader's ("2030 NFL Champion"), so each other wording of a
    nickname ("pro football champion") is also tried as a reader is shown it.
    """
    wordings = event_wordings(
        [(t, e or None) for t, e in ctx["low"]],
        raw_query,
        synonyms=_SEARCH_TERM_SYNONYMS,
        other_wordings=_other_wordings,
    )
    if not wordings:
        return False
    return is_the_events_winner_board(
        [title], as_shown(wordings, rewrite_venue_league_vocabulary)
    )


def winner_board_first_in_the_dropdown(
    rows: list[dict],
    raw_query: str,
    expanded: list[tuple[str, str | None]],
    *,
    reviewed_board: int | None = None,
) -> list[dict]:
    """#14073: the dropdown of a winner question lists the board that says who wins
    ahead of its other market rows ("NBA Finals MVP Winner" holds every typed word of
    "nba finals winner", and the scorer reads that as the better match). Teams, games
    and tournament pages keep their places. Only a board that made the list is moved.

    ``reviewed_board`` (#16893) is the number of the market a review named the event's
    own board, when the caller knows one. It is counted as the event itself, whatever
    league word its title carries; with none given every board is counted by its words.
    """
    wordings = event_wordings(
        expanded, raw_query, synonyms=_SEARCH_TERM_SYNONYMS, other_wordings=_other_wordings
    )
    if not wordings:
        return rows
    return winner_rows_first(
        rows,
        as_shown(wordings, rewrite_venue_league_vocabulary),
        is_market=lambda row: row.get("type") == "futures",
        title_of=lambda row: row.get("text"),
        is_decided=lambda row: _decided_band(row) != 0,
        review_leads=lambda row: (
            reviewed_board is not None and row.get("market_id") == reviewed_board
        ),
    )


def side_market_board_first_in_the_dropdown(rows: list[dict], terms: list[str]) -> list[dict]:
    """#14073: the dropdown of "super bowl ads" or "super bowl halftime" lists the board
    of the whole question ahead of its yes-or-no slices, as the results page does
    (`search_side_markets`). Teams, games and tournament pages keep their places, and
    only a board that made the list is moved. The same list for every other search."""
    wordings = lead_wordings(terms)
    if not wordings:
        return rows
    # A served title is the reader's ("NFL Championship Halftime Show"), not the
    # venue's ("Pro Football Championship Halftime Show"): ask for both.
    shown = [rewrite_venue_league_vocabulary(" ".join(wording)).lower().split() for wording in wordings]
    return lead_rows_first(
        rows,
        [*wordings, *shown],
        is_market=lambda row: row.get("type") == "futures",
        title_of=lambda row: row.get("text"),
    )


def _promote_entity_title_over_minor_outcome(
    cards: list, raw_query: str
) -> tuple[list, dict | None]:
    """Promote the first open, contested title-owned market over a non-title outcome hit."""
    if len(cards) < 2:
        return cards, None
    norm_query = _normalize_query(raw_query)
    if not norm_query or _is_alias_query(norm_query) or norm_query in _MAJOR_ALIAS_LOOKUP:
        return cards, None
    ctx = _build_query_context(raw_query)
    if not ctx["low"] or ctx["is_weather"]:
        return cards, None
    if any(t in _LEAGUE_TOKENS for t, _ in ctx["low"]):
        return cards, None
    words = raw_query.split()
    if any(
        w.casefold() in _MATCHUP_CONNECTORS or w.casefold() == "at"
        for w in words[1:-1]
    ):
        return cards, None

    top = cards[0]
    top_cohort = _sport_cohort(top)
    top_name = str(_item_field(top, "name") or "")
    if _item_title_matches_query(top, top_name, ctx):
        return cards, None
    # #14073: the route opened a winner question with the board that says who wins.
    # Its title need not hold a typed word ("superbowl winner" opens with "2030 NFL
    # Champion"), which this promotion would read as a card that is not about the search.
    if _leads_a_winner_question(top_name, raw_query, ctx):
        return cards, None
    if _has_dominant_top_outcome_match(top, ctx):
        return cards, None

    for idx in range(1, len(cards)):
        card = cards[idx]
        if not isinstance(card, dict):
            continue
        if (
            card.get("status") != "open"
            or card.get("no_recent_probability")
            or card.get("related_game_listing")
        ):
            continue
        if _decided_band(card) != 0 or _sport_cohort(card) != top_cohort:
            continue
        name = str(card.get("name") or "")
        if _is_template_fragment(name) or _item_is_wrong_league(card, name, ctx):
            continue
        if not _item_title_matches_query(card, name, ctx):
            continue
        if len(ctx["choices"]) >= 2 and not any(
            _name_holds_terms_tightly(form, ctx["choices"])
            for form in _title_candidate_forms(name)
        ):
            continue
        return [card, *cards[:idx], *cards[idx + 1 :]], card
    return cards, None


def _sync_winner_family(payload: dict, leader: dict) -> dict:
    """Keep grouped ``futures_families`` aligned when a leader market moves to #1."""
    out = payload
    for i, family in enumerate(payload.get("futures_families") or []):
        old = family.get("headline") or {}
        members = family.get("members") or []
        if old.get("id") != leader["id"]:
            if not any(r.get("id") == leader["id"] for r in members):
                continue
            family = {
                **family,
                "headline": leader,
                "members": [old if r.get("id") == leader["id"] else r for r in members],
            }
        if i or old.get("id") != leader["id"]:
            families = payload["futures_families"]
            out = {
                **out,
                "futures_families": [family, *families[:i], *families[i + 1 :]],
            }
        break
    return out


def promote_market(payload: dict) -> dict:
    """Copy on write. Keep teams consistent across pages and pagination intact."""
    query = payload.get("query")
    if not isinstance(query, str):
        return payload

    out = payload
    norm_query = _normalize_query(query)

    teams = payload.get("teams")
    if isinstance(teams, list) and len(teams) > 1:
        new_teams = _order_teams(norm_query, teams)
        if new_teams is not teams:
            out = {**out, "teams": new_teams}

    if (payload.get("pagination") or {}).get("page", 1) != 1:
        return out

    cards = payload.get("futures")
    if not cards or not isinstance(cards, list):
        return out

    if not _is_alias_query(norm_query):
        new_cards = _demote_template_stems_in_consecutive_runs(cards, query)
        promoted_cards, promoted_leader = _promote_entity_title_over_minor_outcome(
            new_cards, query
        )
        if promoted_cards is not cards:
            out = {**out, "futures": promoted_cards}
        if promoted_leader is not None:
            out = _sync_winner_family(out, promoted_leader)
        return out

    leader = headline(norm_query, cards)
    if leader is None:
        return out
    if cards[0] is not leader:
        out = {**out, "futures": [leader, *(r for r in cards if r is not leader)]}
    return _sync_winner_family(out, leader)
