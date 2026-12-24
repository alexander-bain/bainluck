"""Recall and promote clean headline answers within existing Search inventory (#14073).

- For ``oscars`` and ``_ALTERNATIVES``: preserves exact ``rank_instant_answers``
  headline promotion, upstream volume tie-order (``volume=0``), and original
  source count expression.
- For all other queries: keeps sport-match-first (#7259), contested-before-decided
  (#8726 / #14522), name overrides (#14459), and outcome/game-line ordering
  (#14522 / #10230) strictly ahead of title cleanup, while applying two
  non-conflicting reader improvements:
  1. Stably demoting literal fill-in-the-blank template stems (``___``) only
     within identical ``(sport_cohort, decided_band)`` slots in both
     ``prioritize_window`` and ``promote_market``.
  2. Promoting exact major-league pro clubs ahead of college and other matched
     teams on every game page (``_order_teams``) without dropping any matched team.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from datetime import UTC, datetime

from app.config.major_team_search import MAJOR_TEAM_QUERY_ALIASES
from app.utils.futures_market_snapshot import outcome_prints_a_price
from app.utils.instant_answer_ranking import _SHORT, Candidate, rank_instant_answers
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
                if not outcome_prints_a_price(o):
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


def _demote_template_stems_in_cohorts(items: list) -> list:
    """Stably demote ``___`` template stems only within identical (sport, band) slots."""
    if len(items) < 2:
        return items
    groups: dict[tuple[str, int], list[int]] = defaultdict(list)
    for i, item in enumerate(items):
        groups[(_sport_cohort(item), _decided_band(item))].append(i)

    out: list | None = None
    for indices in groups.values():
        if len(indices) < 2:
            continue
        clean_idx = [
            i for i in indices if not _is_template_fragment(str(_item_field(items[i], "name") or ""))
        ]
        stem_idx = [
            i for i in indices if _is_template_fragment(str(_item_field(items[i], "name") or ""))
        ]
        if not clean_idx or not stem_idx:
            continue
        reordered = clean_idx + stem_idx
        if reordered == indices:
            continue
        if out is None:
            out = list(items)
        for slot, src in zip(indices, reordered):
            out[slot] = items[src]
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
    """Reorder alias headline or stably demote template stems within (sport, band) cohorts."""
    query = _normalize_query(" ".join(term for term, _ in expanded))
    if len(markets) < 2 or not query:
        return markets

    if _is_alias_query(query):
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

    return _demote_template_stems_in_cohorts(markets)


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
        new_cards = _demote_template_stems_in_cohorts(cards)
        if new_cards is not cards:
            out = {**out, "futures": new_cards}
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
