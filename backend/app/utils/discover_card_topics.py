"""What a Discover card is about, read from the card alone.

These helpers and the round-up registry sit at the bottom of the import graph: this module
imports only other modules that import nothing back. The grouped-card builder
(``roundup_containers``), the opening mix and the first-page order all read topics from
here, so none of them needs to import another one for it.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Mapping, Optional

from app.utils.discover_odd_filter import (
    CONFLICT_PWM_KEYWORDS,
    ODD_SINGLE_KEYWORDS,
    ODD_SLUGS,
    PWM_CATEGORIES,
    PWM_MONEY_CATEGORIES,
    PWM_POLITICS_WORLD_CATEGORIES,
    SAME_DEADLINE_SLUG_RE,
)
from app.utils.feed_market_quality import _SPORTS_CATEGORIES as _FEED_SPORTS_CATEGORIES

#: Every round-up by slug. ``roundup_containers`` fills it as it loads.
ROUNDUP_PRODUCERS: dict[str, Any] = {}


_CLIENT_SPORT_CATEGORIES: frozenset[str] = frozenset(
    {
        "basketball",
        "football",
        "baseball",
        "hockey",
        "soccer",
        "golf",
        "mma",
        "boxing",
        "tennis",
        "cricket",
        "motorsports",
        "americanfootball",
        "icehockey",
        "cycling",
    }
)


def _is_roundup_bundle_card(card: Any) -> bool:
    if type(card) is not dict and not isinstance(card, Mapping):
        return False
    if card.get("type") != "bundle":
        return False
    data = card.get("data")
    return (type(data) is dict or isinstance(data, Mapping)) and data.get(
        "kind"
    ) == "roundup"


def _is_grouped_feed_card(item: Any) -> bool:
    """Return True when ``item`` is any grouped feed card (bundle, collection, or round-up)."""
    if type(item) is not dict and not isinstance(item, Mapping):
        return False
    if item.get("type") in ("bundle", "collection"):
        return True
    return _is_roundup_bundle_card(item)


def _roundup_item_slug(item: Mapping[str, Any]) -> str:
    data = item.get("data")
    if not isinstance(data, Mapping):
        return ""
    cref = data.get("collection_ref")
    if isinstance(cref, Mapping):
        slug = str(cref.get("slug") or "").strip()
        if slug:
            return slug
    raw_id = str(data.get("id") or "").strip()
    if raw_id.startswith("roundup:"):
        return raw_id.removeprefix("roundup:")
    return raw_id


PWM_SUBTOPIC_POLITICS_WORLD = "politics_or_world"


PWM_SUBTOPIC_MONEY = "money"


TOPIC_ODD = "odd"


TOPIC_ENTERTAINMENT = "entertainment"


TOPIC_SPORTS = "sports"


TOPIC_TECH_BUSINESS = "tech_business"


TOPIC_PWM = "politics_world_money"


_ENTERTAINMENT_SLUGS: frozenset[str] = frozenset(
    {
        "machinery-2026-summed-up",
        "machinery-who-gets-engaged",
        "machinery-next-james-bond",
        "machinery-stage-and-cover",
        "machinery-oscars-best-picture",
        "machinery-cast-delayed-cancelled",
        "machinery-game-awards-2026",
        "machinery-long-awaited",
        "machinery-2026-box-office-showdown",
        "machinery-golden-globes-2027",
        "roundup-opening-weekend",
        "gta-vi-album-features",
    }
)


_SPORTS_SLUGS: frozenset[str] = frozenset(
    {
        "machinery-big-championships-2027",
        "machinery-march-madness-2027",
        "machinery-nhl-100-point-club",
        "machinery-nba-night",
        "machinery-nfl-week",
        "roundup-cfp-picture",
        "roundup-nfl-division-front-runners",
        "roundup-closest-games-tonight",
        "closest-games-tonight",
        "liga-profesional-relegation-2026",
        "nhl-playoffs-2026-27",
        "golf-this-week",
        "celtics-next-3-games",
        "lakers-next-3-games",
    }
)


_TECH_BUSINESS_SLUGS: frozenset[str] = frozenset(
    {
        "machinery-ai-and-big-tech-race",
        "machinery-ai-model-leaderboard-2026",
        "machinery-big-tech-deals-hardware",
        "machinery-space-race",
        "machinery-unsolved-big-problems",
    }
)


# ---------------------------------------------------------------------------
# Decision 333: A — Single-place split between "politics_or_world" and "money"
# ---------------------------------------------------------------------------
_PWM_POLITICS_WORLD_SLUGS: frozenset[str] = frozenset(
    {
        "machinery-2028-presidential",
        "roundup-closest-races",
        "who-announces-before-2027",
    }
)


_PWM_MONEY_SLUGS: frozenset[str] = frozenset(
    {
        "machinery-fed-and-macro",
        "for-scale-us-recession-2026",
        "roundup-this-weeks-economic-data",
    }
)


# Same-deadline boards stay excluded from seats 1..9 via is_same_deadline_roundup()
# without claiming politics_or_world or money for Seat 10.
_PWM_SLUGS: frozenset[str] = _PWM_POLITICS_WORLD_SLUGS | _PWM_MONEY_SLUGS


_PWM_POLITICS_WORLD_STORY_KEYS: frozenset[str] = frozenset(
    {
        "story:middle_east_conflict",
        "story:russia_ukraine",
        "story:us_2028_election",
        "story:regional_us_elections",
        "story:us_state_races",
        "story:foreign_local_elections",
        "story:us_federal_power",
        "story:us_government_stakes",
    }
)


_PWM_MONEY_STORY_KEYS: frozenset[str] = frozenset(
    {
        "story:macro_rates",
        "story:oil",
        "story:daily_equity_direction",
    }
)


_PWM_POLITICS_WORLD_KICKER_PREFIXES: tuple[str, ...] = (
    "politics",
    "world",
    "geopolitics",
    "elections",
    "conflict",
)


_PWM_MONEY_KICKER_PREFIXES: tuple[str, ...] = (
    "economics",
    "money",
    "macro",
    "economy",
    "markets",
    "fed",
)


_PWM_MONEY_KEYWORDS: tuple[str, ...] = (
    "recession",
    "fed ",
    "fomc",
    "interest rate",
    "rate cut",
    "rate hike",
    "inflation",
    "tariff",
    "treasury",
    "gdp",
    "cpi",
    "unemployment",
    "oil",
)


_PWM_POLITICS_WORLD_KEYWORDS: tuple[str, ...] = (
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
    "trump",
    "biden",
    "middle east",
    "spain",
)


_ENTERTAINMENT_CATEGORIES: frozenset[str] = frozenset(
    {"entertainment", "culture", "movies", "music", "tv", "awards"}
)


_TECH_CATEGORIES: frozenset[str] = frozenset(
    {"tech", "business", "finance", "science", "space", "ai"}
)


_SPORTS_LEAGUE_TAGS: frozenset[str] = frozenset(
    {
        "mlb",
        "nba",
        "nfl",
        "nhl",
        "ncaaf",
        "ncaab",
        "ufc",
        "wwe",
        "pga",
        "lpga",
        "f1",
        "atp",
        "wta",
    }
)


_SPORTS_CATEGORIES: frozenset[str] = frozenset(
    _CLIENT_SPORT_CATEGORIES | _SPORTS_LEAGUE_TAGS | {"sports"}
)


_SPORTS_STORY_KEYS: frozenset[str] = frozenset(
    {
        "story:ufc_events",
        "story:fifa_world_cup",
        "story:basketball_finals_path",
        "story:grand_slam_tennis",
        "story:golf_truist_championship",
        "story:niche_low_signal_sports",
        "story:minor_soccer_leagues",
    }
)


def _card_title(item: Mapping[str, Any]) -> str:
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


def _card_slug(item: Mapping[str, Any]) -> str:
    slug = _roundup_item_slug(item)
    if slug:
        return slug
    data = item.get("data")
    if isinstance(data, Mapping):
        return str(data.get("slug") or "")
    return ""


def is_same_deadline_roundup(item: Mapping[str, Any]) -> bool:
    """Return True for any ``same_deadline_board`` / 'SAME DEADLINE' round-up card."""
    if not _is_grouped_feed_card(item):
        return False
    slug = _card_slug(item).lower()
    if slug and SAME_DEADLINE_SLUG_RE.match(slug):
        return True
    prod = ROUNDUP_PRODUCERS.get(slug) if slug else None
    prod_rule = getattr(prod, "rule", None)
    if (
        isinstance(prod_rule, Mapping)
        and prod_rule.get("producer") == "same_deadline_board"
    ):
        return True
    data = item.get("data") if isinstance(item.get("data"), Mapping) else {}
    data_rule = data.get("rule")
    if (
        isinstance(data_rule, Mapping)
        and data_rule.get("producer") == "same_deadline_board"
    ):
        return True
    roundup = data.get("roundup") if isinstance(data.get("roundup"), Mapping) else {}
    if roundup.get("producer") == "same_deadline_board":
        return True
    relations = (
        roundup.get("relations")
        if isinstance(roundup.get("relations"), (list, tuple, set))
        else ()
    )
    if "by_when" in relations:
        return True
    kicker = str(roundup.get("kicker") or "").strip().lower()
    if not kicker and prod is not None:
        kicker = str(getattr(prod, "kicker", "") or "").strip().lower()
    return kicker == "same deadline" or kicker.startswith(
        ("same deadline ", "same deadline·", "same deadline ·")
    )


def classify_discover_opening_topic(item: Mapping[str, Any]) -> str:
    """Classify a Discover feed card into one of the 5 opening-mix topic buckets."""
    data = item.get("data") if isinstance(item.get("data"), Mapping) else {}
    slug = _card_slug(item).lower()
    raw_id = str(data.get("id") or "").strip().lower()
    story_key = (
        str(data.get("story_key") or item.get("story_key") or "").strip().lower()
    )
    roundup = data.get("roundup") if isinstance(data.get("roundup"), Mapping) else {}
    kicker = str(roundup.get("kicker") or "").strip().lower()
    tag = str(roundup.get("tag") or "").strip().lower()
    title = _card_title(item).lower()

    prod = ROUNDUP_PRODUCERS.get(slug) if slug else None
    prod_cat = str(getattr(prod, "category", "") or "").strip().lower()
    if not kicker and prod is not None:
        kicker = str(getattr(prod, "kicker", "") or "").strip().lower()

    if _is_grouped_feed_card(item):
        if is_same_deadline_roundup(item):
            return TOPIC_PWM
        if (
            slug in ODD_SLUGS
            or kicker.startswith(("odd ", "weather "))
            or prod_cat in ("odd", "weather")
            or tag in ("odd", "weather")
        ):
            return TOPIC_ODD
        if slug in _PWM_SLUGS or kicker.startswith(
            (*_PWM_POLITICS_WORLD_KICKER_PREFIXES, *_PWM_MONEY_KICKER_PREFIXES)
        ):
            return TOPIC_PWM
        if (
            slug in _ENTERTAINMENT_SLUGS
            or kicker.startswith(("entertainment", "culture", "the oscars"))
            or prod_cat in _ENTERTAINMENT_CATEGORIES
            or tag in _ENTERTAINMENT_CATEGORIES
            or "oscars" in kicker
            or "oscars" in story_key
            or "oscars" in raw_id
        ):
            return TOPIC_ENTERTAINMENT
        if (
            slug in _SPORTS_SLUGS
            or story_key in _SPORTS_STORY_KEYS
            or any(raw_id.startswith(f"theme:{k}") for k in _SPORTS_STORY_KEYS)
            or prod_cat in _SPORTS_CATEGORIES
            or tag in _SPORTS_CATEGORIES
            or any(
                k in kicker
                for k in ("sports", "nba", "nfl", "nhl", "mlb", "soccer", "golf", "ufc")
            )
        ):
            return TOPIC_SPORTS
        if (
            slug in _TECH_BUSINESS_SLUGS
            or kicker.startswith(("tech", "business", "science"))
            or prod_cat in _TECH_CATEGORIES
            or tag in _TECH_CATEGORIES
            or raw_id.startswith(
                ("theme:story:ai", "theme:story:ipo", "comparison:ipo")
            )
            or story_key in ("ai", "story:ai", "story:ipo_markets")
            or slug == "ai"
        ):
            return TOPIC_TECH_BUSINESS
        if (
            prod_cat in PWM_CATEGORIES
            or tag in PWM_CATEGORIES
            or "conflict" in story_key
            or "macro" in story_key
            or "rates" in story_key
            or "election" in story_key
        ):
            return TOPIC_PWM
        if any(k in title for k in CONFLICT_PWM_KEYWORDS):
            return TOPIC_PWM
        return TOPIC_PWM

    cat = (
        str(data.get("llm_sport_category") or data.get("category") or "")
        .strip()
        .lower()
    )
    # Conflict / geopolitics / macro / politics keywords take precedence over
    # generic categories so war/election markets never enter as the non-conflict single.
    if cat in PWM_CATEGORIES or any(k in title for k in CONFLICT_PWM_KEYWORDS):
        return TOPIC_PWM
    if cat in ("weather", "health", "odd") or any(
        k in title for k in ODD_SINGLE_KEYWORDS
    ):
        return TOPIC_ODD
    if cat in _ENTERTAINMENT_CATEGORIES:
        return TOPIC_ENTERTAINMENT
    if cat in _SPORTS_CATEGORIES:
        return TOPIC_SPORTS
    if cat in _TECH_CATEGORIES:
        return TOPIC_TECH_BUSINESS
    return TOPIC_PWM


def classify_discover_pwm_subtopic(item: Mapping[str, Any]) -> Optional[str]:
    """Split a PWM grouped card into ``politics_or_world``, ``money``, or ``None``."""
    if classify_discover_opening_topic(item) != TOPIC_PWM:
        return None
    if is_same_deadline_roundup(item):
        return None
    data = item.get("data") if isinstance(item.get("data"), Mapping) else {}
    slug = _card_slug(item).lower()
    if slug in _PWM_MONEY_SLUGS:
        return PWM_SUBTOPIC_MONEY
    if slug in _PWM_POLITICS_WORLD_SLUGS:
        return PWM_SUBTOPIC_POLITICS_WORLD

    raw_id = str(data.get("id") or "").strip().lower()
    story_key = (
        str(data.get("story_key") or item.get("story_key") or "").strip().lower()
    )
    if story_key in _PWM_MONEY_STORY_KEYS or any(
        raw_id.startswith(f"theme:{k}") for k in _PWM_MONEY_STORY_KEYS
    ):
        return PWM_SUBTOPIC_MONEY
    if story_key in _PWM_POLITICS_WORLD_STORY_KEYS or any(
        raw_id.startswith(f"theme:{k}") for k in _PWM_POLITICS_WORLD_STORY_KEYS
    ):
        return PWM_SUBTOPIC_POLITICS_WORLD

    roundup = data.get("roundup") if isinstance(data.get("roundup"), Mapping) else {}
    kicker = str(roundup.get("kicker") or "").strip().lower()
    tag = str(roundup.get("tag") or "").strip().lower()
    prod = ROUNDUP_PRODUCERS.get(slug) if slug else None
    prod_cat = str(getattr(prod, "category", "") or "").strip().lower()
    if not kicker and prod is not None:
        kicker = str(getattr(prod, "kicker", "") or "").strip().lower()

    if (
        kicker.startswith(_PWM_MONEY_KICKER_PREFIXES)
        or prod_cat in PWM_MONEY_CATEGORIES
        or tag in PWM_MONEY_CATEGORIES
    ):
        return PWM_SUBTOPIC_MONEY
    if (
        kicker.startswith(_PWM_POLITICS_WORLD_KICKER_PREFIXES)
        or prod_cat in PWM_POLITICS_WORLD_CATEGORIES
        or tag in PWM_POLITICS_WORLD_CATEGORIES
    ):
        return PWM_SUBTOPIC_POLITICS_WORLD

    if any(
        tok in story_key
        for tok in (
            "macro",
            "rates",
            "oil",
            "recession",
            "inflation",
            "tariff",
            "equity",
        )
    ):
        return PWM_SUBTOPIC_MONEY
    if any(
        tok in story_key
        for tok in (
            "conflict",
            "election",
            "ukraine",
            "middle_east",
            "federal_power",
            "government",
        )
    ):
        return PWM_SUBTOPIC_POLITICS_WORLD

    title = _card_title(item).lower()
    if any(k in title for k in _PWM_MONEY_KEYWORDS):
        return PWM_SUBTOPIC_MONEY
    if any(k in title for k in _PWM_POLITICS_WORLD_KEYWORDS):
        return PWM_SUBTOPIC_POLITICS_WORLD
    return None


def _card_display_name(item: Mapping[str, Any]) -> str:
    data = item.get("data") if isinstance(item.get("data"), Mapping) else {}
    if str(item.get("type") or "").strip().lower() == "event":
        home = str(data.get("home_team") or "").strip()
        away = str(data.get("away_team") or "").strip()
        if away or home:
            return f"{away} at {home}".strip()
    return str(
        data.get("name")
        or data.get("title")
        or item.get("headline")
        or data.get("id")
        or ""
    ).strip()


def classify_served_card_six_topic(item: Mapping[str, Any], *, _depth: int = 0) -> str:
    """Classify one served Discover card into Alex's six topics (#14083)."""
    item_type = str(item.get("type") or "").strip().lower()
    if item_type in ("event", "tournament"):
        return "sports"

    topic = classify_discover_opening_topic(item)
    if topic in ("odd", "entertainment", "sports", "tech_business"):
        return topic

    data = item.get("data") if isinstance(item.get("data"), Mapping) else {}
    if not _is_grouped_feed_card(item):
        cat = (
            str(data.get("llm_sport_category") or data.get("category") or "")
            .strip()
            .lower()
        )
        title = _card_display_name(item).lower()
        if (cat == "olympics" or cat in _FEED_SPORTS_CATEGORIES) and not any(
            kw in title for kw in CONFLICT_PWM_KEYWORDS
        ):
            return "sports"

        sub = classify_discover_pwm_subtopic(item)
        if sub == "money":
            return "money"
        if sub == "politics_or_world":
            return "politics_world"
        if cat in PWM_MONEY_CATEGORIES or cat == "finance":
            return "money"
        return "politics_world"

    sub = classify_discover_pwm_subtopic(item)
    if sub == "money":
        return "money"
    if sub == "politics_or_world":
        return "politics_world"

    if _depth == 0:
        members = [m for m in (data.get("items") or ()) if isinstance(m, Mapping)]
        if members:
            member_topics = [
                classify_served_card_six_topic(member, _depth=1) for member in members
            ]
            counts = Counter(member_topics)
            max_count = max(counts.values())
            for candidate in member_topics:
                if counts[candidate] == max_count:
                    return candidate

    return "politics_world"
