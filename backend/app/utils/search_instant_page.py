"""Recall and promote clean headline answers within existing Search inventory (#14073).

- For ``oscars`` and ``_ALTERNATIVES``: preserves exact ``rank_instant_answers``
  headline promotion and ownership guards.
- For all other queries: strictly preserves upstream ordering among clean markets
  (protecting #7259 sport-match-first, #8726 contested-before-decided, #14459 name
  overrides, #14522 outcome/game-line ordering, and #10230), while applying two
  non-conflicting reader improvements:
  1. Demoting raw venue fill-in-the-blank template stems (``by...?``,
     ``above ___ ?``, trailing ``...``) behind clean human-readable markets.
  2. Disambiguating exact major-league team nickname searches (e.g., ``lakers``)
     by promoting the pro club and dropping college namesake mascots whose school
     prefix was not typed (full college queries like ``mercyhurst lakers`` stay intact).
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

# Match literal fill-in-the-blank underscores (e.g. "above ___ ?") without disturbing
# Polymarket "...?" date-ladder titles whose order #14522 explicitly pins.
_TEMPLATE_FRAGMENT_RE = re.compile(r"_{2,}")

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
        tier = card.get("market_tier")
        priority = (0 if tier in (1, 2, 3) else 2 if tier in (4, 5) else 1, not owns)
        seen.add(str(key))
        order = f"{index:08d}"
        tiers.setdefault(priority, []).append(
            Candidate(
                key=order,
                name=title,
                status="open",
                volume=_numeric_volume(card),
                sources=_source_count(card),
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
    """Reorder alias headline or stably demote raw template stems only."""
    query = _normalize_query(" ".join(term for term, _ in expanded))
    if len(markets) < 2 or not query:
        return markets

    if _is_alias_query(query):
        cards = []
        for m in markets:
            expiry = getattr(m, "resolution_date", None)
            d = getattr(m, "__dict__", {})
            cards.append(
                {
                    "id": getattr(m, "id", None),
                    "name": getattr(m, "name", None),
                    "status": getattr(m, "status", None),
                    "market_tier": getattr(m, "market_tier", None),
                    "resolution_date": expiry.isoformat()
                    if isinstance(expiry, datetime)
                    else expiry,
                    "volume_24h": d.get("volume_24h"),
                    "source": d.get("source"),
                }
            )
        winner = headline(query, cards)
        if winner is None or winner is cards[0]:
            return markets
        index = cards.index(winner)
        return [markets[index], *markets[:index], *markets[index + 1 :]]

    # 2-bucket stable partition: clean titles (0) keep EXACT upstream order ahead
    # of raw fill-in-the-blank template stems (1).
    buckets = [
        1 if _is_template_fragment(str(getattr(m, "name", "") or "")) else 0
        for m in markets
    ]
    if all(b == buckets[0] for b in buckets) or buckets == sorted(buckets):
        return markets
    order = sorted(range(len(markets)), key=lambda i: buckets[i])
    return [markets[i] for i in order]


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
        if "ncaa" in sk or "college" in sk:
            team_tokens = set(_norm_words(name).split())
            if team_tokens - query_tokens:
                continue
        others.append(t)
    new_teams = majors + others
    if len(new_teams) == len(teams) and all(a is b for a, b in zip(new_teams, teams)):
        return teams
    return new_teams


def promote_market(payload: dict) -> dict:
    """Copy on write. Keep pagination, member counts, and clean upstream order intact."""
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

    if not _is_alias_query(norm_query):
        # 2-bucket stable partition: clean titles (0) keep exact upstream order
        # ahead of raw venue template stems (1).
        buckets = [
            1 if (isinstance(c, dict) and _is_template_fragment(str(c.get("name") or ""))) else 0
            for c in cards
        ]
        if buckets != sorted(buckets):
            order = sorted(range(len(cards)), key=lambda i: buckets[i])
            out = {**out, "futures": [cards[i] for i in order]}
        return out

    leader = headline(norm_query, cards)
    if leader is None:
        return out
    if cards[0] is not leader:
        out = {**out, "futures": [leader, *(r for r in cards if r is not leader)]}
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
