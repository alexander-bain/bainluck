"""Bounded cache and anti-regurgitation guards for Discover collection explanations (#16555).

PILLAR: DISCOVER, TRUTH · SHIP: grouped Discover collections show a crisp
2-sentence plain-English explanation of why the leaders lead, precomputed
offline with zero LLM calls and zero DB reads inside ``GET /api/feed``.

Opt-in gate: ``DISCOVER_COLLECTION_EXPLANATIONS_ENABLED`` (default ``false``).
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Mapping
from typing import Any

from app.utils.comparison_caption import COMPARISON_KIND, MAX_FACT_AGE

logger = logging.getLogger(__name__)

DISCOVER_COLLECTION_EXPLANATIONS_ENV = "DISCOVER_COLLECTION_EXPLANATIONS_ENABLED"
EXPLANATION_CACHE_PREFIX = "discover_collection_explanation:v1:"
EXPLANATION_CACHE_TTL_SECONDS = int(MAX_FACT_AGE.total_seconds())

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
            return None
        raw = client.get(explanation_cache_key(clean_slug))
        if not raw:
            return None
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        decoded = json.loads(raw)
        return _validate_cache_payload(decoded)
    except Exception:
        logger.debug(
            "collection_explanation_cache: read failed for %s",
            clean_slug,
            exc_info=True,
        )
        return None
