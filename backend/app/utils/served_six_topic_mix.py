"""Classify and tally Alex's six served Discover topics (#14083 Skill 3)."""

from __future__ import annotations

from typing import Any

from app.utils.discover_card_topics import (
    _card_display_name,
    classify_served_card_six_topic,
)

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
