"""Offline Discover ranking over screened candidate dictionaries. Never reads grades."""

from collections import Counter
from itertools import product
from math import isfinite
import re


def number(v, default=0):
    return v if type(v) in (float, int) and isfinite(v) else default


def features(row):
    card = row.get("card") or {}
    d = card.get("data") or {}
    cu = d.get("discover_llm") or {}
    topic = str(
        cu.get("topic") or row.get("category") or row.get("type") or "unknown"
    ).lower()
    subject = (
        card.get("_quality_story_key")
        or d.get("story_key")
        or d.get("canonical_market_key")
        or row["item_key"]
    )
    sub = str(cu.get("subtopic") or "").strip().lower()
    bad = bool(
        cu.get("junk_flags")
        or card.get("_quality_ladder_or_bucket")
        or re.search(r"\b(spread|over/under|o/u)\b", str(row.get("title") or ""), re.I)
    )
    fresh = not row.get("stale") and 0 <= number(row.get("price_age_s"), -1) <= 172800
    prob = number(row.get("probability"), -1)
    backed = (fresh and 0 < prob < 1 and not row.get("blend_missing")) or (
        fresh and row.get("type") == "bundle" and number(d.get("item_count")) >= 3
    )
    quality = (
        2
        if row.get("settled") or row.get("settled_without_result") or bad
        else 0
        if backed
        else 1
    )
    scope = {"local": -2, "niche": -1, "mainstream": 1, "broad": 2}.get(
        cu.get("audience_scope"), 0
    )
    value = 2 * scope + max(-2, min(2, number(cu.get("salience_score"), 3) - 3))
    if backed:
        value += (1 if number(row.get("source_count")) >= 2 else 0) + (
            1 if 0.2 <= prob <= 0.8 else 0
        )
    return quality, value, topic, sub, str(subject)


def rank(rows):
    pool = {row["item_key"]: features(row) for row in rows}
    if len(pool) != len(rows):
        raise ValueError("duplicate item")
    topics, subs, stories = Counter(), Counter(), Counter()

    def order(k):
        tier, score, topic, sub, story = pool[k]
        return (
            tier,
            stories[story] > 0,
            -score + 2 * topics[topic] + (3 * subs[(topic, sub)] if sub else 0),
            k,
        )

    result = []
    while pool:
        k = min(pool, key=order)
        _, _, topic, sub, story = pool.pop(k)
        topics[topic] += 1
        subs[(topic, sub)] += 1
        stories[story] += 1
        result.append(k)
    return result


def comparison(order, grades):
    """Count within one slate. Unseen items never count as losses."""
    if len(set(order)) != len(order):
        raise ValueError("duplicate item")
    pos = {k: i for i, k in enumerate(order)}
    pairs = list(
        product(
            *(sorted(k for k in pos if grades.get(k) == v) for v in ("keep", "kill"))
        )
    )
    return {"correct": sum(pos[a] < pos[b] for a, b in pairs), "pairs": len(pairs)}
