"""Recall and promote clean headline answers within existing Search inventory (#14073).

Works for all queries (not only the original alias list):
- Preserves literal recall and exact ownership rules for ``oscars`` and ``_ALTERNATIVES``.
- Ranks clean, non-prop markets whose TITLE owns the query ahead of outcome-only
  passenger markets (e.g., ``trump`` leads with Trump presidency markets ahead of
  ``Nobel Peace Prize Winner``).
- Demotes raw venue template stems (``by...?``, ``above ___ ?``) and single-game
  matchup/line listings (``Nuggets vs. Lakers``, ``Stanford vs Oregon St.: Spread``)
  behind clean season/championship/storyline futures.
- Disambiguates major-league team nickname searches (e.g., ``lakers``) by promoting
  the matching pro club and dropping college namesake mascots whose school prefix
  was not typed.
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import UTC, datetime

from app.config.major_team_search import MAJOR_TEAM_QUERY_ALIASES
from app.utils.instant_answer_ranking import _SHORT, Candidate, rank_instant_answers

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

_STOPWORDS = frozenset(
    {
        "will",
        "the",
        "a",
        "an",
        "in",
        "of",
        "for",
        "to",
        "by",
        "on",
        "at",
        "is",
        "are",
        "be",
        "who",
        "what",
        "when",
        "next",
        "odds",
        "chance",
        "chances",
    }
)

_TOKEN_SYNONYMS: dict[str, tuple[str, ...]] = {
    "fed": ("fed", "federal reserve", "fomc"),
    "rate": ("rate", "rates", "interest rate"),
    "cut": ("cut", "cuts", "cutting"),
    "ipo": ("ipo", "initial public offering", "public offering"),
}

_SINGLE_GAME_RE = re.compile(
    r"(?:\bvs\.?\s+|\s+@\s+|:\s*(?:spread|total|moneyline|o/u|over/under)\b)",
    re.IGNORECASE,
)

_TEMPLATE_FRAGMENT_RE = re.compile(
    r"(?:_{2,}|\.{3}\s*\??$|\b(?:by|on|in|before|after|above|below)\s*(?:\.\.\.|_{2,})\s*\??$)",
    re.IGNORECASE,
)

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


def _is_usable_query(query: str) -> bool:
    if not query:
        return False
    norm = _norm_words(query)
    if not norm:
        return False
    tokens = norm.split()
    return any(len(t) >= 2 or t.isdigit() for t in tokens)


def _query_subject_groups(query: str) -> list[tuple[str, ...]]:
    tokens = _norm_words(query).split()
    if not tokens:
        return []
    substantive = [t for t in tokens if t not in _STOPWORDS]
    chosen = substantive if substantive else tokens
    return [_TOKEN_SYNONYMS.get(t, (t,)) for t in chosen]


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

    # General ownership: if the query matches a major-league team alias, matching
    # the full canonical team name also counts as ownership.
    major_hits = _MAJOR_ALIAS_LOOKUP.get(query)
    if major_hits and any(
        f" {_norm_words(team_name)} " in full for _, team_name in major_hits
    ):
        return True

    groups = _query_subject_groups(query)
    if not groups:
        return False
    return all(any(f" {form} " in full for form in group) for group in groups)


def _is_single_game_listing(title: str) -> bool:
    return bool(_SINGLE_GAME_RE.search(title))


def _is_template_fragment(title: str) -> bool:
    return bool(_TEMPLATE_FRAGMENT_RE.search(title))


def _canonical_entities(query: str) -> tuple[str, ...]:
    if query in _SHORT:
        return (_SHORT[query],)
    if query in _ALTERNATIVES:
        return (_ALTERNATIVES[query][0],)
    groups = _query_subject_groups(query)
    if not groups:
        return ()
    return tuple(dict.fromkeys(form for g in groups for form in g))


def _numeric_volume(card: dict) -> float:
    for field in ("volume_24h", "volume"):
        val = card.get(field)
        if val is None or isinstance(val, bool):
            continue
        try:
            f = float(val)
        except (TypeError, ValueError):
            continue
        if math.isfinite(f) and f >= 0.0:
            return f
    return 0.0


def _source_count(card: dict) -> int:
    contrib = card.get("contributing_sources")
    if isinstance(contrib, (list, tuple, set)):
        return len([s for s in contrib if s])
    src = card.get("source")
    return 1 if src else 0


def _card_priority(title: str, card: dict, owns_title: bool) -> tuple[int, int, int, int]:
    is_game = _is_single_game_listing(title)
    is_template = _is_template_fragment(title)
    tier = card.get("market_tier")
    tier_bucket = 0 if tier in (1, 2, 3) else (2 if tier in (4, 5) else 1)
    # Clean non-prop markets whose TITLE owns the query beat outcome-only passengers
    # (e.g., Trump presidency beats Nobel Peace Prize Winner where Trump is 1 of 30).
    # Tier-4/5 props still yield to Tier-1..3 headlines (e.g., Mahomes MVP > prop).
    subject_rank = (
        0
        if (owns_title and tier not in (4, 5))
        else 1
        if (not owns_title and tier in (1, 2, 3))
        else 2
        if owns_title
        else 3
    )
    return (
        1 if is_game else 0,
        1 if is_template else 0,
        subject_rank,
        tier_bucket,
    )


def _score_and_bucket_cards(
    query: str,
    cards: list[dict],
    *,
    dropdown: bool = False,
    now: datetime | None = None,
) -> tuple[dict[tuple[int, int, int, int], list[Candidate]], dict[str, dict], set[str]]:
    clock = now or datetime.now(UTC)
    eligible: dict[str, dict] = {}
    seen: set[str] = set()
    tiers: dict[tuple[int, int, int, int], list[Candidate]] = {}
    entities = _canonical_entities(query)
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
                if expiry.tzinfo is None or expiry <= clock:
                    continue
            except (ValueError, TypeError):
                continue
        owns_title = _owned(title, query)
        if not owns_title and not any(
            isinstance(o, dict) and _owned(str(o.get("name", "")), query)
            for o in (card.get("top_outcomes") or [])
        ):
            continue
        seen.add(str(key))
        priority = _card_priority(title, card, owns_title)
        order = f"{index:08d}"
        tiers.setdefault(priority, []).append(
            Candidate(
                key=order,
                name=title,
                status="open",
                volume=_numeric_volume(card),
                sources=_source_count(card),
                entities=entities,
                expires=expiry,
            )
        )
        eligible[order] = card
    return tiers, eligible, seen


def _rank_eligible_cards(
    query: str,
    cards: list[dict],
    *,
    dropdown: bool = False,
    now: datetime | None = None,
) -> list[dict]:
    """Return all cards ordered by clean priority tier, preserving unmatched tail order."""
    if not query or len(cards) < 2 or not _is_usable_query(query):
        return list(cards)
    clock = now or datetime.now(UTC)
    tiers, eligible, _ = _score_and_bucket_cards(
        query, cards, dropdown=dropdown, now=clock
    )
    if not tiers:
        return list(cards)
    ranked_cards: list[dict] = []
    ranked_ids: set[int] = set()
    for priority in sorted(tiers.keys()):
        winners = rank_instant_answers(query, tiers[priority], now=clock)
        for cand in winners:
            card = eligible[cand.key]
            if id(card) not in ranked_ids:
                ranked_cards.append(card)
                ranked_ids.add(id(card))
        # Preserve any candidate in this tier not returned by rank_instant_answers
        # (e.g., alias-matched titles without matching literal query tokens).
        for cand in tiers[priority]:
            card = eligible[cand.key]
            if id(card) not in ranked_ids:
                ranked_cards.append(card)
                ranked_ids.add(id(card))
    for card in cards:
        if id(card) not in ranked_ids:
            ranked_cards.append(card)
    return ranked_cards


def headline(query: str, cards: list[dict], *, dropdown: bool = False) -> dict | None:
    """Return the page's best eligible answer, retaining all original records.

    The dropdown calls this before caching, directly after the route's open,
    unexpired SQL admission. The full page rechecks expiry even on cache hits.
    """
    if not query:
        return None
    query = _normalize_query(query)
    if not _is_usable_query(query):
        return None
    now = datetime.now(UTC)
    tiers, eligible, _ = _score_and_bucket_cards(
        query, cards, dropdown=dropdown, now=now
    )
    if not tiers:
        return None
    best_priority = min(tiers)
    if dropdown and best_priority[0] == 1:
        # Never promote a single-game matchup/spread line as a futures dropdown headline.
        return None
    winners = rank_instant_answers(query, tiers[best_priority], now=now)
    if winners:
        return eligible[winners[0].key]
    return eligible[tiers[best_priority][0].key]


def _extract_model_outcomes(market: object) -> list[dict]:
    # Read strictly from __dict__ so SQLAlchemy never triggers a lazy load here.
    raw = getattr(market, "__dict__", {}).get("outcomes")
    if not raw:
        return []
    out: list[dict] = []
    for o in raw:
        name = getattr(o, "name", None)
        if isinstance(name, str) and name:
            out.append({"name": name})
    return out


def prioritize_window(markets: list, expanded: list) -> list:
    """Reorder loaded candidates cleanly, leaving admission and dedup to the route."""
    query = _normalize_query(" ".join(term for term, _ in expanded))
    if len(markets) < 2 or not _is_usable_query(query):
        return markets

    cards: list[dict] = []
    by_card_id: dict[int, object] = {}
    for m in markets:
        expiry = getattr(m, "resolution_date", None)
        d = getattr(m, "__dict__", {})
        card = {
            "id": getattr(m, "id", None),
            "name": getattr(m, "name", None),
            "status": getattr(m, "status", None),
            "market_tier": getattr(m, "market_tier", None),
            "resolution_date": expiry.isoformat()
            if isinstance(expiry, datetime)
            else expiry,
            "volume_24h": d.get("volume_24h"),
            "source": d.get("source"),
            "top_outcomes": _extract_model_outcomes(m),
        }
        cards.append(card)
        by_card_id[id(card)] = m

    ordered_cards = _rank_eligible_cards(query, cards)
    if all(new is old for new, old in zip(ordered_cards, cards)):
        return markets
    return [by_card_id[id(card)] for card in ordered_cards]


def _filter_and_order_teams(query: str, teams: list) -> list:
    """Promote exact major-league pro clubs and drop unrelated college namesakes."""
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

    query_tokens = set(_norm_words(norm_query).split())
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
            continue
        # Drop college namesake rows (e.g., "Mercyhurst Lakers") when the user typed
        # only the major-league nickname ("lakers") and not the school prefix.
        if "ncaa" in sk or "college" in sk:
            team_tokens = set(_norm_words(name).split())
            extra_tokens = team_tokens - query_tokens
            if extra_tokens:
                continue
        others.append(t)
    new_teams = majors + others
    if len(new_teams) == len(teams) and all(a is b for a, b in zip(new_teams, teams)):
        return teams
    return new_teams


def promote_market(payload: dict) -> dict:
    """Copy on write. Keep pagination, member counts, and game order intact."""
    query = payload.get("query")
    if (
        not isinstance(query, str)
        or (payload.get("pagination") or {}).get("page", 1) != 1
    ):
        return payload

    out = payload
    norm_query = _normalize_query(query)

    teams = payload.get("teams")
    if isinstance(teams, list) and len(teams) > 1:
        new_teams = _filter_and_order_teams(norm_query, teams)
        if new_teams is not teams:
            out = {**out, "teams": new_teams}

    cards = payload.get("futures")
    if not cards or not isinstance(cards, list):
        return out

    leader = headline(norm_query, cards)
    ranked = _rank_eligible_cards(norm_query, cards)
    if leader is not None and ranked and ranked[0] is not leader:
        ranked = [leader, *(r for r in ranked if r is not leader)]

    if len(ranked) != len(cards) or any(a is not b for a, b in zip(ranked, cards)):
        out = {**out, "futures": ranked}

    if leader is not None:
        for i, family in enumerate(payload.get("futures_families") or []):
            old = family.get("headline") or {}
            members = family.get("members") or []
            if old.get("id") != leader["id"]:
                if not any(r.get("id") == leader["id"] for r in members):
                    continue
                family = {
                    **family,
                    "headline": leader,
                    "members": [
                        old if r.get("id") == leader["id"] else r for r in members
                    ],
                }
            if i or old.get("id") != leader["id"]:
                families = payload["futures_families"]
                out = {
                    **out,
                    "futures_families": [family, *families[:i], *families[i + 1 :]],
                }
            break
    return out
