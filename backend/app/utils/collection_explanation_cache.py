"""Bounded cache and anti-regurgitation guards for Discover collection explanations (#16555).

PILLAR: DISCOVER, TRUTH · SHIP: grouped Discover collections show a crisp
2-sentence plain-English explanation of why the leaders lead, precomputed
offline with zero LLM calls and zero DB reads inside ``GET /api/feed``.

Opt-in gate: ``DISCOVER_COLLECTION_EXPLANATIONS_ENABLED`` (default ``false``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections.abc import Mapping
from typing import Any

from app.utils.comparison_caption import COMPARISON_KIND, MAX_FACT_AGE

logger = logging.getLogger(__name__)

DISCOVER_COLLECTION_EXPLANATIONS_ENV = "DISCOVER_COLLECTION_EXPLANATIONS_ENABLED"
EXPLANATION_CACHE_PREFIX = "discover_collection_explanation:v1:"
EXPLANATION_CACHE_TTL_SECONDS = int(MAX_FACT_AGE.total_seconds())
_MEM_CACHE_MAX_ENTRIES = 256
_MEM_CACHE_HIT_TTL_S = 300.0
_MEM_CACHE_MISS_TTL_S = 60.0
_MEM_CACHE: dict[str, tuple[float, dict[str, Any] | None]] = {}
_INFLIGHT_SLUGS: set[str] = set()
_BG_TASKS: set[asyncio.Task[Any]] = set()

_TRUTHY = frozenset({"1", "true", "yes", "on"})

_DIGIT_OR_PERCENT_RE = re.compile(r"[\d%]")
_SPELLED_NUMBER_WORD = (
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|"
    r"thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)"
)
_SPELLED_NUMBER_RE = re.compile(
    rf"\b{_SPELLED_NUMBER_WORD}(?:[-\s]+{_SPELLED_NUMBER_WORD})*\s+"
    r"(?:percent|pct|percentage\s+points?|points?)\b",
    re.IGNORECASE,
)
_NUMBER_TALK_RE = re.compile(
    r"\b(?:percent|percentage\s+points?|pct|pts?\s+(?:ahead|behind|higher|lower|up|down)|"
    r"points?\s+(?:ahead|behind|higher|lower|above|below|apart))\b",
    re.IGNORECASE,
)
_RANK_ONLY_WORD_RE = re.compile(
    r"\b(?:leads?|leading|ahead|behind|trails?|trailing|first|second|third|fourth|fifth|"
    r"last|top|bottom|ranks?|ranked|ranking|higher|lower|above|below)\b",
    re.IGNORECASE,
)
_EXPLANATORY_REASON_RE = re.compile(
    r"\b(?:only\s+one|can\s+win|more\s+than\s+half|less\s+than\s+half|nearly\s+all|"
    r"very\s+little|clears?|stays?\s+under|early\s+date|later\s+one|latest\s+date|"
    r"earliest|bigger\s+share|smaller\s+share|games?\s+so\s+far|records?|matches?\s+their|"
    r"because|since|means?|covers?|includes?|every\s+(?:lower|higher|earlier)|"
    r"leaves?|put\s+together|exclusive|mutually|same\s+time|deadline|threshold|"
    r"won\s+a|schedule|streak|division|nomination|votes?|margin|outperforms?)\b",
    re.IGNORECASE,
)


def discover_collection_explanations_enabled() -> bool:
    """Return True only when Discover collection explanations are explicitly opted in."""
    raw = os.getenv(DISCOVER_COLLECTION_EXPLANATIONS_ENV, "")
    return raw.strip().lower() in _TRUTHY


def explanation_cache_key(slug: str) -> str:
    """Canonical Redis key for a collection's precomputed explanation."""
    return f"{EXPLANATION_CACHE_PREFIX}{str(slug).strip().lower()}"


def explanation_repeats_card_numbers(commentary: str) -> bool:
    """Return True if commentary leaks numbers or only restates rank order.

    Rejects:
    - Any digit or ``%`` symbol.
    - Spelled-out percentages or point-gap restatements (e.g. "fifty-eight percent",
      "points ahead").
    - Pure rank tautologies that mention rank/lead terms without offering any
      structural or factual reason (e.g. "A is first. B is second.").
    """
    text = " ".join(str(commentary or "").split())
    if not text:
        return True
    if _DIGIT_OR_PERCENT_RE.search(text):
        return True
    if _SPELLED_NUMBER_RE.search(text) or _NUMBER_TALK_RE.search(text):
        return True
    if _RANK_ONLY_WORD_RE.search(text) and not _EXPLANATORY_REASON_RE.search(text):
        return True
    return False


def _validate_cache_payload(payload: Any) -> dict[str, Any] | None:
    if not isinstance(payload, Mapping):
        return None
    if payload.get("kind") != COMPARISON_KIND:
        return None
    commentary = str(payload.get("commentary") or "").strip()
    if not commentary or explanation_repeats_card_numbers(commentary):
        return None
    return dict(payload)


def clear_explanation_memory_cache_for_tests() -> None:
    """Reset the bounded in-process explanation cache."""
    _MEM_CACHE.clear()
    _INFLIGHT_SLUGS.clear()
    for task in list(_BG_TASKS):
        task.cancel()
    _BG_TASKS.clear()


def _mem_cache_get(slug: str) -> tuple[bool, dict[str, Any] | None]:
    """Return ``(hit, value)`` from the in-process cache without blocking."""
    key = str(slug or "").strip().lower()
    if not key:
        return True, None
    entry = _MEM_CACHE.get(key)
    if entry is None:
        return False, None
    expires_at, value = entry
    if time.monotonic() >= expires_at:
        _MEM_CACHE.pop(key, None)
        return False, None
    return True, (dict(value) if value is not None else None)


def _mem_cache_set(slug: str, value: dict[str, Any] | None) -> None:
    key = str(slug or "").strip().lower()
    if not key:
        return
    if key not in _MEM_CACHE and len(_MEM_CACHE) >= _MEM_CACHE_MAX_ENTRIES:
        oldest = next(iter(_MEM_CACHE))
        _MEM_CACHE.pop(oldest, None)
    ttl = _MEM_CACHE_HIT_TTL_S if value is not None else _MEM_CACHE_MISS_TTL_S
    _MEM_CACHE[key] = (time.monotonic() + ttl, dict(value) if value is not None else None)


def read_collection_explanation_cached_nowait(slug: str) -> dict[str, Any] | None:
    """Non-blocking in-process lookup for hot feed/card composition.

    Never touches Redis, any DB, or any LLM. Returns ``None`` on cold miss.
    """
    hit, value = _mem_cache_get(slug)
    return value if hit else None


def store_collection_explanation_sync(
    slug: str,
    caption: Mapping[str, Any],
    *,
    redis_client: Any = None,
    ttl_seconds: int = EXPLANATION_CACHE_TTL_SECONDS,
) -> bool:
    """Store a precomputed, verified comparison explanation in Redis (offline job only)."""
    clean_slug = str(slug or "").strip()
    if not clean_slug:
        return False
    valid = _validate_cache_payload(caption)
    if valid is None:
        return False
    try:
        client = redis_client
        if client is None:
            from app.tasks.redis_state import get_redis_client

            client = get_redis_client(fast_fail=True)
        if client is None:
            return False
        raw = json.dumps(valid, ensure_ascii=False, separators=(",", ":"))
        client.set(
            explanation_cache_key(clean_slug),
            raw,
            ex=max(60, int(ttl_seconds)),
        )
        _mem_cache_set(clean_slug, valid)
        return True
    except Exception:
        logger.debug(
            "collection_explanation_cache: write failed for %s",
            clean_slug,
            exc_info=True,
        )
        return False


def read_collection_explanation_sync(
    slug: str,
    *,
    redis_client: Any = None,
) -> dict[str, Any] | None:
    """Read a cached comparison explanation without touching any DB or LLM.

    Populates the bounded in-process cache for both hits and misses.
    Fail-silent: returns ``None`` on cache miss, Redis outage, or invalid payload.
    """
    clean_slug = str(slug or "").strip()
    if not clean_slug:
        return None
    try:
        client = redis_client
        if client is None:
            from app.tasks.redis_state import get_redis_client

            client = get_redis_client(fast_fail=True)
        if client is None:
            _mem_cache_set(clean_slug, None)
            return None
        raw = client.get(explanation_cache_key(clean_slug))
        if not raw:
            _mem_cache_set(clean_slug, None)
            return None
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        decoded = json.loads(raw)
        valid = _validate_cache_payload(decoded)
        _mem_cache_set(clean_slug, valid)
        return valid
    except Exception:
        logger.debug(
            "collection_explanation_cache: read failed for %s",
            clean_slug,
            exc_info=True,
        )
        _mem_cache_set(clean_slug, None)
        return None


async def prefetch_collection_explanation(
    slug: str,
    *,
    redis_client: Any = None,
) -> dict[str, Any] | None:
    """Fetch once off the event loop when not already fresh in memory.

    Caches both hits and misses in ``_MEM_CACHE`` so paired composers
    (container + feed card) never double-read the same Redis key and never
    block the asyncio event loop.
    """
    hit, value = _mem_cache_get(slug)
    if hit:
        return value
    return await asyncio.to_thread(
        read_collection_explanation_sync,
        slug,
        redis_client=redis_client,
    )


async def _bg_prefetch(slug: str, *, redis_client: Any = None) -> None:
    await asyncio.to_thread(
        read_collection_explanation_sync,
        slug,
        redis_client=redis_client,
    )


def schedule_collection_explanation_prefetch(
    slug: str,
    *,
    redis_client: Any = None,
) -> bool:
    """Schedule a deduplicated non-blocking cold Redis fetch outside the feed wait.

    Returns ``True`` if a background task was started, ``False`` if already
    cached, already in flight, or no running asyncio loop exists.
    """
    clean_slug = str(slug or "").strip().lower()
    if not clean_slug:
        return False
    hit, _ = _mem_cache_get(clean_slug)
    if hit or clean_slug in _INFLIGHT_SLUGS:
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    _INFLIGHT_SLUGS.add(clean_slug)
    task = loop.create_task(_bg_prefetch(clean_slug, redis_client=redis_client))
    _BG_TASKS.add(task)

    def _done(finished: asyncio.Task[Any]) -> None:
        _INFLIGHT_SLUGS.discard(clean_slug)
        _BG_TASKS.discard(finished)
        if not finished.cancelled():
            finished.exception()

    task.add_done_callback(_done)
    return True
