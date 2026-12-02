"""Leaf predicate and seat deferral for ``Odd`` Discover cards (#14204, Decision 528: A).

Kept dependency-free (stdlib only) so both ``discover_opening_edition`` and
``roundup_containers`` / ``routes/feed`` can import it without forming cycles
through ``discover_opening_mix``.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

NEW_READER_ODD_PROTECTED_SEATS = 3

PURE_ODD_SLUGS: frozenset[str] = frozenset(
    {
        "machinery-elon-musk-side-quests",
        "machinery-long-shots",
        "machinery-google-year-in-search-2026",
        "machinery-pop-culture-oddities",
    }
)
ODD_SLUGS: frozenset[str] = frozenset(
    {
        *PURE_ODD_SLUGS,
        "machinery-white-christmas",
    }
)
ODD_SINGLE_KEYWORDS: tuple[str, ...] = (
    "alien",
    "ufo",
    "uap",
    "white christmas",
    "bigfoot",
    "loch ness",
)

PWM_POLITICS_WORLD_CATEGORIES: frozenset[str] = frozenset(
    {"politics", "geopolitics", "world"}
)
PWM_MONEY_CATEGORIES: frozenset[str] = frozenset(
    {"economics", "money", "macro", "economy"}
)
PWM_CATEGORIES: frozenset[str] = PWM_POLITICS_WORLD_CATEGORIES | PWM_MONEY_CATEGORIES

CONFLICT_PWM_KEYWORDS: tuple[str, ...] = (
    "ceasefire",
    "invade",
    "invasion",
    "military strike",
    "strike on",
    "missile",
    "nuclear weapon",
    "nato",
    "ukraine",
    "russia",
    "iran",
    "israel",
    "gaza",
    "hamas",
    "hezbollah",
    "taiwan",
    "war ",
    "conflict",
    "sanctions",
    "prime minister",
    "election",
    "presidential",
    "nominee",
    "congress",
    "senate",
    "recession",
    "fed ",
    "fomc",
    "interest rate",
    "rate cut",
    "inflation",
    "tariff",
    "treasury",
    "trump",
    "biden",
    "spain",
)

SAME_DEADLINE_SLUG_RE = re.compile(
    r"^(?:roundup-|machinery-)?by-"
    r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
    r"-\d{1,2}(?:-\d{4})?$"
)


def _item_slug(item: Mapping[str, Any]) -> str:
    data = item.get("data")
    if not isinstance(data, Mapping):
        return ""
    cref = data.get("collection_ref")
    if isinstance(cref, Mapping):
        cref_slug = str(cref.get("slug") or "").strip()
        if cref_slug:
            return cref_slug
    raw_id = str(data.get("id") or "").strip()
    if raw_id.startswith("roundup:"):
        return raw_id[len("roundup:") :].strip()
    return str(data.get("slug") or "").strip()


def _item_title(item: Mapping[str, Any]) -> str:
    data = item.get("data")
    if not isinstance(data, Mapping):
        return str(item.get("headline") or "")
    return str(
        data.get("title")
        or data.get("name")
        or data.get("question")
        or item.get("headline")
        or data.get("id")
        or ""
    )


def _is_grouped_bundle(item: Mapping[str, Any]) -> bool:
    if not isinstance(item, Mapping) or item.get("type") != "bundle":
        return False
    data = item.get("data")
    if not isinstance(data, Mapping):
        return False
    kind = str(data.get("kind") or "").strip().lower()
    if kind in ("roundup", "comparison", "theme"):
        return True
    if isinstance(data.get("roundup"), Mapping):
        return True
    raw_id = str(data.get("id") or "").strip().lower()
    return raw_id.startswith(("roundup:", "theme:", "comparison:"))


def _is_same_deadline_bundle(item: Mapping[str, Any], slug: str, kicker: str) -> bool:
    if slug and SAME_DEADLINE_SLUG_RE.match(slug):
        return True
    data = item.get("data") if isinstance(item.get("data"), Mapping) else {}
    data_rule = data.get("rule")
    if isinstance(data_rule, Mapping) and data_rule.get("producer") == "same_deadline_board":
        return True
    roundup = data.get("roundup") if isinstance(data.get("roundup"), Mapping) else {}
    if roundup.get("producer") == "same_deadline_board":
        return True
    relations = roundup.get("relations")
    if isinstance(relations, (list, tuple, set)) and "by_when" in relations:
        return True
    return kicker == "same deadline" or kicker.startswith(
        ("same deadline ", "same deadline·", "same deadline ·")
    )


def is_odd_discover_card(item: Mapping[str, Any]) -> bool:
    """Return True when ``item`` is marked as the ``Odd`` kind (#14204, 528: A)."""
    if not isinstance(item, Mapping):
        return False
    data = item.get("data") if isinstance(item.get("data"), Mapping) else {}
    roundup = data.get("roundup") if isinstance(data.get("roundup"), Mapping) else {}
    kicker = str(roundup.get("kicker") or data.get("kicker") or "").strip().lower()
    tag = str(roundup.get("tag") or data.get("tag") or "").strip().lower()
    if tag == "odd" or kicker == "odd" or kicker.startswith(("odd ", "odd·", "odd ·")):
        return True

    cat = str(data.get("llm_sport_category") or data.get("category") or "").strip().lower()
    if _is_grouped_bundle(item):
        slug = _item_slug(item).lower()
        if _is_same_deadline_bundle(item, slug, kicker):
            return False
        return (
            slug in ODD_SLUGS
            or kicker.startswith(("odd ", "weather "))
            or tag in ("odd", "weather")
            or cat in ("odd", "weather")
        )

    title = _item_title(item).lower()
    if cat == "odd":
        return True
    if cat in PWM_CATEGORIES or any(k in title for k in CONFLICT_PWM_KEYWORDS):
        return False
    return cat in ("weather", "health", "odd") or any(k in title for k in ODD_SINGLE_KEYWORDS)


def defer_odd_cards_from_first_seats(
    items: Sequence[dict[str, Any]],
    *,
    protected_seats: int = NEW_READER_ODD_PROTECTED_SEATS,
) -> list[dict[str, Any]]:
    """Defer ``Odd`` cards out of the first ``protected_seats`` positions without dropping any card (#14204)."""
    item_list = list(items)
    if protected_seats <= 0 or len(item_list) <= 1:
        return item_list
    window_end = min(protected_seats, len(item_list))
    if not any(is_odd_discover_card(card) for card in item_list[:window_end]):
        return item_list

    leading: list[dict[str, Any]] = []
    deferred_odd: list[dict[str, Any]] = []
    rest_start = len(item_list)
    for idx, card in enumerate(item_list):
        if is_odd_discover_card(card):
            deferred_odd.append(card)
        else:
            leading.append(card)
            if len(leading) >= window_end:
                rest_start = idx + 1
                break
    return [*leading, *deferred_odd, *item_list[rest_start:]]
