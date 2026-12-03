"""Served-window 6-topic Discover mix ranking candidate (#14083 Skill 3, 171: A).

Pure, swap-only pass over a composed Discover deck that nudges the first
``top_n`` served cards (grouped cards counted by topic) toward Alex's ruled
6-topic distribution (``odd`` 3 / ``entertainment`` 2.5 / ``sports`` 2 /
``tech_business`` 1.5 / ``politics_world`` 0.5 / ``money`` 0.5 per 10 slots),
with a hard guard so cards ruled down under 408: A / Nov 24 (#13645) or R2/R6/R8
are never moved up.

Gated OFF by default behind ``DISCOVER_SIX_TOPIC_MIX_CANDIDATE=1``.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from typing import Any, Mapping

from app.utils.discover_opening_mix import (
    is_opening_weather_excluded_roundup,
    is_same_deadline_roundup,
)
from app.utils.feed_market_quality import (
    _ASSET_CONTEXT_RE,
    _EQUITY_TICKER_PAREN_RE,
    _MACRO_EVENT_RE,
    _PRICE_THRESHOLD_RE,
    classify_market_quality,
)
from app.utils.feed_quality_debug import (
    ALEX_SIX_TOPIC_TARGET_PER_10,
    ALEX_SIX_TOPICS,
    classify_served_card_six_topic,
)
from app.utils.roundup_containers import _is_grouped_feed_card

SIX_TOPIC_CANDIDATE_ENV = "DISCOVER_SIX_TOPIC_MIX_CANDIDATE"

#: Quality reasons (408: A, Nov 24 #13645, R2/R8/R6, boring buckets) that
#: must NEVER be promoted into the opening window by topic-mix swaps.
RULED_DOWN_QUALITY_REASONS: frozenset[str] = frozenset(
    {
        "asset_price_level",
        "non_us_macro_downrank",
        "minor_conf_title_berth",
        "regional_conflict_operational",
        "runner_up_rank",
        "resolved_sports",
        "single_stock_earnings",
        "boring_numeric_bucket",
        "ladder_or_bucket",
    }
)

_PROMOTION_BLOCKED_TOPICS: frozenset[str] = frozenset({"politics_world", "money"})
_DEMOTION_PRIORITY: dict[str, int] = {
    "politics_world": 0,
    "money": 1,
}
_ASSET_HOW_HIGH_LOW_CLOSE_RE = re.compile(
    r"\bhow\s+(?:high|low)\s+will\b.*\b(?:close|trade|hit|reach|finish|end)\b",
    re.IGNORECASE,
)
_EQUITY_PRICE_CATEGORIES: frozenset[str] = frozenset(
    {"tech", "economics", "business", "finance", "stocks", "markets", "crypto", "commodities"}
)


def six_topic_candidate_enabled() -> bool:
    """Return True only when the opt-in 171: A candidate env flag is set."""
    return os.getenv(SIX_TOPIC_CANDIDATE_ENV, "").strip() == "1"


def _extract_quality(item: Mapping[str, Any]):
    data = item.get("data") if isinstance(item.get("data"), Mapping) else {}
    name = str(
        data.get("name") or data.get("title") or item.get("headline") or ""
    ).strip()
    cat = data.get("llm_sport_category") or data.get("category")
    outcomes = [
        str(o.get("name") or "")
        for o in (data.get("top_outcomes") or ())
        if isinstance(o, Mapping) and o.get("name")
    ]
    return classify_market_quality(
        name,
        sport_category=str(cat) if cat else None,
        outcome_names=outcomes,
        external_id=str(data.get("external_id") or "") or None,
        persisted_story_key=str(data.get("story_key") or "") or None,
    )


def is_ruled_down_for_promotion(item: Mapping[str, Any]) -> bool:
    """Return True if ``item`` is ruled down (408: A / Nov 24 / R2 / R6 / R8)."""
    if not isinstance(item, Mapping):
        return False
    if is_opening_weather_excluded_roundup(item) or is_same_deadline_roundup(item):
        return True

    item_type = str(item.get("type") or "").strip().lower()
    data = item.get("data") if isinstance(item.get("data"), Mapping) else {}
    if item_type == "futures":
        name = str(
            data.get("name") or data.get("title") or item.get("headline") or ""
        ).strip()
        cat = str(
            data.get("llm_sport_category") or data.get("category") or ""
        ).strip().lower()
        if _ASSET_HOW_HIGH_LOW_CLOSE_RE.search(name) and (
            _ASSET_CONTEXT_RE.search(name)
            or _EQUITY_TICKER_PAREN_RE.search(name)
            or cat in _EQUITY_PRICE_CATEGORIES
        ):
            return True
        if (
            not _MACRO_EVENT_RE.search(name)
            and _PRICE_THRESHOLD_RE.search(name)
            and (
                _ASSET_CONTEXT_RE.search(name)
                or _EQUITY_TICKER_PAREN_RE.search(name)
                or cat in _EQUITY_PRICE_CATEGORIES
            )
        ):
            return True
        quality = _extract_quality(item)
        if quality.quality_class in ("low_quality", "suppress"):
            return True
        if set(quality.reasons) & RULED_DOWN_QUALITY_REASONS:
            return True
        if (quality.story_key or "").startswith("story:equity_ticker:"):
            return True
        return False

    if _is_grouped_feed_card(item):
        for member in data.get("items") or ():
            if isinstance(member, Mapping) and is_ruled_down_for_promotion(member):
                return True

    return False


def _card_dedup_keys(item: Mapping[str, Any]) -> tuple[str | None, str | None]:
    data = item.get("data") if isinstance(item.get("data"), Mapping) else {}
    raw_story = data.get("story_key") or item.get("story_key")
    story_key = str(raw_story).strip() if raw_story else None
    item_type = str(item.get("type") or "").strip().lower()
    family_key: str | None = None
    if item_type == "futures":
        quality = _extract_quality(item)
        story_key = story_key or quality.story_key
        family_key = quality.family_key
    elif _is_grouped_feed_card(item):
        raw_id = str(data.get("id") or "").strip()
        if raw_id:
            family_key = raw_id
    return story_key, family_key


def balance_served_six_topic_mix(
    items: list[dict[str, Any]],
    *,
    top_n: int = 20,
    protected_prefix: int = 1,
) -> list[dict[str, Any]]:
    """Swap-only served-window balancer toward Alex's six-topic mix (#14083)."""
    if top_n <= 0 or protected_prefix >= min(top_n, len(items)) or len(items) <= top_n:
        return list(items)

    result = list(items)
    target_counts = {
        topic: round(weight * top_n / 10.0, 2)
        for topic, weight in ALEX_SIX_TOPIC_TARGET_PER_10.items()
    }

    for _ in range(top_n):
        window_topics = [classify_served_card_six_topic(it) for it in result[:top_n]]
        counts = Counter(window_topics)
        l1_before = round(
            sum(abs(counts.get(t, 0) - target_counts[t]) for t in ALEX_SIX_TOPICS), 2
        )

        demotable_indices = [
            idx
            for idx in range(protected_prefix, top_n)
            if counts.get(window_topics[idx], 0) > target_counts[window_topics[idx]]
        ]
        if not demotable_indices:
            break

        # Highest-priority over-target group first (politics_world -> money -> others),
        # taking the lowest-ranked card (largest index) within that group.
        demotable_indices.sort(
            key=lambda idx: (_DEMOTION_PRIORITY.get(window_topics[idx], 2), -idx)
        )

        swapped = False
        for demote_idx in demotable_indices:
            demote_topic = window_topics[demote_idx]
            window_stories: set[str] = set()
            window_families: set[str] = set()
            for w_idx, w_item in enumerate(result[:top_n]):
                if w_idx == demote_idx:
                    continue
                sk, fk = _card_dedup_keys(w_item)
                if sk:
                    window_stories.add(sk)
                if fk:
                    window_families.add(fk)

            for promote_idx in range(top_n, len(result)):
                cand = result[promote_idx]
                cand_topic = classify_served_card_six_topic(cand)
                if cand_topic in _PROMOTION_BLOCKED_TOPICS:
                    continue
                if counts.get(cand_topic, 0) >= target_counts[cand_topic]:
                    continue
                if cand_topic == demote_topic:
                    continue
                if is_ruled_down_for_promotion(cand):
                    continue

                cand_story, cand_family = _card_dedup_keys(cand)
                if cand_story and cand_story in window_stories:
                    continue
                if cand_family and cand_family in window_families:
                    continue

                new_counts = dict(counts)
                new_counts[demote_topic] = new_counts.get(demote_topic, 0) - 1
                new_counts[cand_topic] = new_counts.get(cand_topic, 0) + 1
                l1_after = round(
                    sum(
                        abs(new_counts.get(t, 0) - target_counts[t])
                        for t in ALEX_SIX_TOPICS
                    ),
                    2,
                )
                if l1_after >= l1_before:
                    continue

                result[demote_idx], result[promote_idx] = (
                    result[promote_idx],
                    result[demote_idx],
                )
                swapped = True
                break

            if swapped:
                break

        if not swapped:
            break

    return result


def maybe_apply_six_topic_candidate(
    items: list[dict[str, Any]],
    *,
    top_n: int = 20,
    protected_prefix: int = 1,
) -> list[dict[str, Any]]:
    """Apply ``balance_served_six_topic_mix`` only when candidate flag is enabled."""
    if not six_topic_candidate_enabled():
        return items
    return balance_served_six_topic_mix(
        items,
        top_n=top_n,
        protected_prefix=protected_prefix,
    )
