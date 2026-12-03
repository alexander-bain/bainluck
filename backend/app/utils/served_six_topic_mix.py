"""Classify and tally Alex's six served Discover topics (#14083 Skill 3)."""

from __future__ import annotations

from collections import Counter
from typing import Any, Mapping

from app.utils.discover_odd_filter import (
    CONFLICT_PWM_KEYWORDS,
    PWM_MONEY_CATEGORIES,
)
from app.utils.discover_opening_mix import (
    classify_discover_opening_topic,
    classify_discover_pwm_subtopic,
)
from app.utils.feed_market_quality import _SPORTS_CATEGORIES
from app.utils.roundup_containers import _is_grouped_feed_card

ALEX_SIX_TOPICS: tuple[str, ...] = (
    "odd",
    "entertainment",
    "sports",
    "tech_business",
    "politics_world",
    "money",
)

ALEX_SIX_TOPIC_TARGET_PER_10: dict[str, float] = {
    "odd": 3.0,
    "entertainment": 2.5,
    "sports": 2.0,
    "tech_business": 1.5,
    "politics_world": 0.5,
    "money": 0.5,
}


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


def classify_served_card_six_topic(
    item: Mapping[str, Any], *, _depth: int = 0
) -> str:
    """Classify one served Discover card into Alex's six topics (#14083)."""
    item_type = str(item.get("type") or "").strip().lower()
    if item_type in ("event", "tournament"):
        return "sports"

    topic = classify_discover_opening_topic(item)
    if topic in ("odd", "entertainment", "sports", "tech_business"):
        return topic

    data = item.get("data") if isinstance(item.get("data"), Mapping) else {}
    if not _is_grouped_feed_card(item):
        cat = str(
            data.get("llm_sport_category") or data.get("category") or ""
        ).strip().lower()
        title = _card_display_name(item).lower()
        if (cat == "olympics" or cat in _SPORTS_CATEGORIES) and not any(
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
        members = [
            m for m in (data.get("items") or ()) if isinstance(m, Mapping)
        ]
        if members:
            member_topics = [
                classify_served_card_six_topic(member, _depth=1)
                for member in members
            ]
            counts = Counter(member_topics)
            max_count = max(counts.values())
            for candidate in member_topics:
                if counts[candidate] == max_count:
                    return candidate

    return "politics_world"


def served_six_topic_mix(
    served_items: list[dict[str, Any]], *, top_n: int = 20
) -> dict[str, Any]:
    """Count Alex's 6 topics across the first ``top_n`` served Discover cards."""
    window = served_items[:top_n]
    cards = [
        {
            "rank": idx,
            "type": item.get("type"),
            "name": _card_display_name(item),
            "topic": classify_served_card_six_topic(item),
        }
        for idx, item in enumerate(window, start=1)
    ]
    counts = {
        topic: sum(1 for card in cards if card["topic"] == topic)
        for topic in ALEX_SIX_TOPICS
    }
    target_counts = {
        topic: round(weight * len(window) / 10.0, 2)
        for topic, weight in ALEX_SIX_TOPIC_TARGET_PER_10.items()
    }
    deltas = {
        topic: round(counts[topic] - target_counts[topic], 2)
        for topic in ALEX_SIX_TOPICS
    }
    l1_distance = round(sum(abs(delta) for delta in deltas.values()), 2)
    pwm_total = counts["politics_world"] + counts["money"]
    return {
        "slots": len(window),
        "top_n": top_n,
        "target_per_10": dict(ALEX_SIX_TOPIC_TARGET_PER_10),
        "target_counts": target_counts,
        "counts": counts,
        "deltas": deltas,
        "l1_distance": l1_distance,
        "pwm_total": pwm_total,
        "cards": cards,
    }
