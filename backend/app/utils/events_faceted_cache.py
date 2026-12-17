"""L1/L2 serve-stale cache and pure facet helpers for ``GET /api/events/faceted``.

Speeds up both repeated and uncached reads on ``GET /api/events/faceted`` (#14074):
- Shared compressed Redis L2 + an isolated, bounded process-local L1 cache
  (never evicting ``request_cache._last_good`` used by feed/calibration/golf)
  with singleflight coalescing across concurrent cold misses and SWR refresh.
- Separately caches normalized tag facet distributions by ``(days, valid_tags)``
  so pagination (``page=2, ...`` or changing ``per_page``) skips the lateral
  ``jsonb_array_elements_text`` scan completely.
- Preserves the original ``built_at`` epoch across tiers (CERT-409) and stamps
  ``current_build_id()`` so deploys never re-warm from stale Redis entries (#6355).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import zlib
from collections import defaultdict
from typing import Any, Callable, Optional, Sequence

from app.utils.db_session_identity import current_build_id
from app.utils.request_cache import (
    bounded_redis_call,
    get_shared_async_redis,
    schedule_background,
)

logger = logging.getLogger(__name__)

RESPONSE_FRESH_TTL_S = 15.0
RESPONSE_STALE_TTL_S = 60.0

FACETS_FRESH_TTL_S = 30.0
FACETS_STALE_TTL_S = 120.0

_REDIS_PREFIX = "bainluck:events_faceted:"
_REDIS_DEADLINE_MS = 150
_REDIS_EXTRA_TTL_S = 15
_FACETED_L1_MAX = 32
_FACETED_L1: dict[str, tuple[float, dict[str, Any]]] = {}


def _remember_faceted_l1(key: str, envelope: dict[str, Any], *, built_at: float) -> None:
    if key not in _FACETED_L1 and len(_FACETED_L1) >= _FACETED_L1_MAX:
        oldest = min(_FACETED_L1.items(), key=lambda kv: kv[1][0])[0]
        _FACETED_L1.pop(oldest, None)
    _FACETED_L1[key] = (float(built_at), envelope)


def _recall_faceted_l1(key: str) -> Optional[dict[str, Any]]:
    hit = _FACETED_L1.get(key)
    return hit[1] if hit is not None else None


def _reset_for_tests() -> None:
    _FACETED_L1.clear()


def _tags_digest(valid_tags: Sequence[str]) -> str:
    canonical = sorted(set(str(t) for t in valid_tags if t))
    if not canonical:
        return "none"
    encoded = json.dumps(canonical, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:20]


def faceted_response_key(
    *,
    days: int,
    page: int,
    per_page: int,
    valid_tags: Sequence[str],
) -> str:
    """Stable cache key independent of parameter order or unknown filter tags."""
    return f"events:faceted:v1:{int(days)}:{int(page)}:{int(per_page)}:{_tags_digest(valid_tags)}"


def faceted_facets_key(*, days: int, valid_tags: Sequence[str]) -> str:
    """Cache key for facet counts (shared across every ``page`` / ``per_page``)."""
    return f"events:faceted:facets:v1:{int(days)}:{_tags_digest(valid_tags)}"


def _redis_l2_enabled() -> bool:
    """Skip live Redis in unrelated pytest runs unless a caller injects/patches it."""
    return bool(os.getenv("REDIS_URL")) and os.getenv("PYTEST_CURRENT_TEST") is None


def _encode_envelope(data: Any, *, built_at: float, build_id: str) -> bytes:
    raw = json.dumps(
        {"built_at": float(built_at), "build_id": build_id, "data": data},
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return zlib.compress(raw, level=6)


def _decode_envelope(blob: Any, *, expected_build_id: str) -> Optional[dict[str, Any]]:
    if not blob:
        return None
    try:
        raw_bytes = zlib.decompress(blob) if isinstance(blob, (bytes, bytearray)) else None
        if raw_bytes is None:
            return None
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    if parsed.get("build_id") != expected_build_id:
        return None
    built_at = parsed.get("built_at")
    if not isinstance(built_at, (int, float)):
        return None
    if "data" not in parsed:
        return None
    return parsed


async def _resolve_redis(redis_client: Any = None) -> Any:
    if redis_client is not None:
        return redis_client
    if not _redis_l2_enabled():
        return None
    try:
        return await get_shared_async_redis()
    except Exception:
        return None


async def read_cached_entry(
    key: str,
    *,
    fresh_ttl_s: float,
    stale_ttl_s: float,
    on_stale: Optional[Callable[[], Any]] = None,
    redis_client: Any = None,
    now: Optional[float] = None,
) -> Optional[Any]:
    """Read L1 then compressed Redis L2; trigger ``on_stale`` when serving stale_ok."""
    expected_build = current_build_id()
    current_time = time.time() if now is None else float(now)

    entry = _recall_faceted_l1(key)
    if isinstance(entry, dict) and entry.get("build_id") == expected_build:
        built_at = entry.get("built_at")
        if isinstance(built_at, (int, float)):
            age = current_time - float(built_at)
            if age <= stale_ttl_s:
                if age > fresh_ttl_s and on_stale is not None:
                    on_stale()
                return entry.get("data")

    client = await _resolve_redis(redis_client)
    if client is None:
        return None

    res = await bounded_redis_call(
        lambda: client.get(f"{_REDIS_PREFIX}{key}"),
        deadline_ms=_REDIS_DEADLINE_MS,
    )
    if not res.is_ok:
        return None

    parsed = _decode_envelope(res.value, expected_build_id=expected_build)
    if parsed is None:
        return None

    built_at = float(parsed["built_at"])
    age = current_time - built_at
    if age > stale_ttl_s:
        return None

    _remember_faceted_l1(key, parsed, built_at=built_at)
    if age > fresh_ttl_s and on_stale is not None:
        on_stale()
    return parsed.get("data")


async def _write_redis_entry(
    key: str,
    blob: bytes,
    *,
    ex_seconds: int,
    redis_client: Any = None,
) -> None:
    client = await _resolve_redis(redis_client)
    if client is None:
        return
    await bounded_redis_call(
        lambda: client.set(f"{_REDIS_PREFIX}{key}", blob, ex=ex_seconds),
        deadline_ms=_REDIS_DEADLINE_MS,
        treat_none_as_miss=False,
    )


def publish_cached_entry(
    key: str,
    data: Any,
    *,
    stale_ttl_s: float,
    redis_client: Any = None,
    built_at: Optional[float] = None,
) -> None:
    """Store payload in L1 immediately and schedule bounded gzip write to Redis L2."""
    stamp = time.time() if built_at is None else float(built_at)
    build_id = current_build_id()
    envelope = {"built_at": stamp, "build_id": build_id, "data": data}
    _remember_faceted_l1(key, envelope, built_at=stamp)

    if redis_client is None and not _redis_l2_enabled():
        return
    try:
        blob = _encode_envelope(data, built_at=stamp, build_id=build_id)
    except Exception:
        return
    ex_seconds = max(1, int(stale_ttl_s) + _REDIS_EXTRA_TTL_S)
    schedule_background(
        _write_redis_entry(
            key,
            blob,
            ex_seconds=ex_seconds,
            redis_client=redis_client,
        )
    )


def build_facets_from_tag_counts(rows: Sequence[Any]) -> dict[str, list[dict[str, Any]]]:
    """Fold ``(tag, cnt)`` rows into ``{namespace: [{tag, count}, ...]}`` sorted desc."""
    facets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        tag = row[0]
        cnt = int(row[1] or 0)
        if not isinstance(tag, str) or not tag:
            continue
        ns, _, _ = tag.partition(":")
        facets[ns].append({"tag": tag, "count": cnt})

    for items in facets.values():
        items.sort(key=lambda item: (-item["count"], item["tag"]))
    return dict(facets)
