"""Hierarchical player skill profile for live hit-chance and win odds (#16674).

Pure math only: zero database access, zero network calls, zero LLM calls.
Builds compact per-sort (``two``, ``four``, ``slider``) accuracy and recent
slider-miss distributions across:

* overall history,
* the five canonical Probability Radar topics (``sports``, ``screen``, ``tech``,
  ``world``, ``odd`` — imported straight from ``probability_radar`` so the two
  can never drift), and
* finer subtopics (``politics``, ``economics``, ``weather``, ``entertainment``,
  ``culture``, ``ai``, ``space``).

Anti-leak guarantee: only historical answered rows are summarized. Nothing in
this module ever reads an upcoming card's answer or favored side.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

from app.utils.probability_radar import TOPIC_LABELS, TOPICS, topic_key

SCHEMA_VERSION = "guess-skill/v1"
MIN_PICKS = 5

MAX_OVERALL_MISSES = 30
MAX_TOPIC_MISSES = 25
MAX_SUBTOPIC_MISSES = 20

_TWO_WAY_KINDS = frozenset({"side", "versus"})
_FOUR_WAY_KINDS = frozenset({"four", "leader"})
_SLIDER_KINDS = frozenset({"chance"})

#: Fine subtopic definitions: key -> (label, broad_radar_topic_key).
SUBTOPICS: dict[str, tuple[str, str]] = {
    "politics": ("Politics", "world"),
    "economics": ("Economics", "world"),
    "weather": ("Weather", "world"),
    "entertainment": ("Entertainment", "screen"),
    "culture": ("Culture", "screen"),
    "ai": ("AI", "tech"),
    "space": ("Space and science", "tech"),
}

#: Normalized raw topic string -> fine subtopic key.
SUBTOPIC_KEYS: dict[str, str] = {
    "politics": "politics",
    "geopolitics": "politics",
    "economics": "economics",
    "economy": "economics",
    "business": "economics",
    "finance": "economics",
    "markets": "economics",
    "crypto": "economics",
    "weather": "weather",
    "entertainment": "entertainment",
    "film": "entertainment",
    "tv": "entertainment",
    "movies": "entertainment",
    "music": "entertainment",
    "screen_and_music": "entertainment",
    "stars": "entertainment",
    "culture": "culture",
    "ai": "ai",
    "space": "space",
    "science": "space",
}


def subtopic_key(raw: Any) -> str | None:
    """Return the fine subtopic key for a stored topic label, or None."""
    cleaned = str(raw or "").strip().lower()
    if not cleaned:
        return None
    normalized = "_".join(
        part for part in "".join(ch if ch.isalnum() else " " for ch in cleaned).split()
    )
    return SUBTOPIC_KEYS.get(normalized)


def _blank_bucket(max_misses: int) -> dict[str, Any]:
    return {
        "two": {"picks": 0, "hits": 0},
        "four": {"picks": 0, "hits": 0},
        "slider": {"picks": 0, "within_10": 0, "misses": []},
        "_max_misses": max_misses,
    }


def _strip_bucket(bucket: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        **extra,
        "two": bucket["two"],
        "four": bucket["four"],
        "slider": bucket["slider"],
    }


def _record_tap(bucket: dict[str, Any], sort: str, is_correct: bool) -> None:
    bucket[sort]["picks"] += 1
    if is_correct:
        bucket[sort]["hits"] += 1


def _record_slider(bucket: dict[str, Any], miss: int) -> None:
    slider = bucket["slider"]
    slider["picks"] += 1
    if miss <= 10:
        slider["within_10"] += 1
    if len(slider["misses"]) < bucket["_max_misses"]:
        slider["misses"].append(miss)


def _parse_miss(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    miss = int(round(num))
    return miss if 0 <= miss <= 100 else None


def build_skill_profile(answers: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Summarize newest-first answered rows into a hierarchical skill profile.

    Rows should be ordered newest-first (as ``load_answers`` returns them) so
    the capped ``misses`` lists capture recent slider accuracy.
    """
    overall = _blank_bucket(MAX_OVERALL_MISSES)
    topics: dict[str, dict[str, Any]] = {}
    subtopics: dict[str, dict[str, Any]] = {}
    total_picks = 0

    for answer in answers:
        kind = str(answer.get("card_kind") or "").strip().lower()
        raw_topic = answer.get("topic")
        broad = topic_key(raw_topic)
        sub = subtopic_key(raw_topic)

        if kind in _TWO_WAY_KINDS or kind in _FOUR_WAY_KINDS:
            right = answer.get("is_correct")
            if not isinstance(right, bool):
                continue
            sort = "two" if kind in _TWO_WAY_KINDS else "four"
            total_picks += 1
            _record_tap(overall, sort, right)
            t_bucket = topics.setdefault(broad, _blank_bucket(MAX_TOPIC_MISSES))
            _record_tap(t_bucket, sort, right)
            if sub is not None:
                s_bucket = subtopics.setdefault(sub, _blank_bucket(MAX_SUBTOPIC_MISSES))
                _record_tap(s_bucket, sort, right)
        elif kind in _SLIDER_KINDS:
            miss = _parse_miss(answer.get("abs_error"))
            if miss is None:
                continue
            total_picks += 1
            _record_slider(overall, miss)
            t_bucket = topics.setdefault(broad, _blank_bucket(MAX_TOPIC_MISSES))
            _record_slider(t_bucket, miss)
            if sub is not None:
                s_bucket = subtopics.setdefault(sub, _blank_bucket(MAX_SUBTOPIC_MISSES))
                _record_slider(s_bucket, miss)

    ordered_topics = {
        key: _strip_bucket(topics[key], label=TOPIC_LABELS[key])
        for key, _label in TOPICS
        if key in topics
    }
    ordered_subtopics = {
        key: _strip_bucket(subtopics[key], label=label, broad_key=broad_key)
        for key, (label, broad_key) in SUBTOPICS.items()
        if key in subtopics
    }

    return {
        "schema_version": SCHEMA_VERSION,
        "min_picks": MIN_PICKS,
        "total_picks": total_picks,
        "overall": _strip_bucket(overall),
        "topics": ordered_topics,
        "subtopics": ordered_subtopics,
    }
