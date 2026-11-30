"""Pure cache-envelope serialization and Redis slot storage primitives.

Shared by `/api/event/{key}` (`app/utils/event_concept_cache.py`) and
`/api/events/{id}/game-markets` (`app/utils/game_markets_cache.py`).

Kept free of `app.utils.event_concept` and `app.tasks` package imports so
route modules importing `game_markets_cache` never inherit a cyclic import
path through `app.utils.event_concept -> app.tasks -> app.routes.events`.
The only `app` import is the bounded `get_redis_client` helper lazily inside
`get_client()`.
"""

from __future__ import annotations

import json
import logging
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable

logger = logging.getLogger(__name__)

# Primary TTL. Unchanged at 60s: governs how fresh a live hit is.
ENVELOPE_TTL = 60

# The mirror: outlives outages across tiers.
STALE_TTL = 86400

# Envelope `generation` (contract field 1).
GENERATION = 3

CACHE_PREFIX: str = "bainluck:" + "event_concept:"

ENVELOPE_FIELD = "cache"

AVAILABILITY_LIVE = "live"
AVAILABILITY_STALE_OK = "stale_ok"
AVAILABILITY_UNAVAILABLE = "unavailable"

QUALITY_FULL = "full"
QUALITY_PARTIAL = "partial"
QUALITY_DEGRADED = "degraded"

ENVELOPE_FIELDS = (
    "generation",
    "created_at",
    "quality",
    "availability",
    "lifecycle_watermark",
)

QUALITY_VALUES = frozenset({QUALITY_FULL, QUALITY_PARTIAL, QUALITY_DEGRADED})
AVAILABILITY_VALUES = frozenset(
    {AVAILABILITY_LIVE, AVAILABILITY_STALE_OK, AVAILABILITY_UNAVAILABLE}
)

_COMPRESS_MIN_BYTES = 2048
_COMPRESS_LEVEL = 1
_COMPRESS_PREFIX = b"z1:"


@dataclass(frozen=True)
class ConceptCacheKeys:
    """Every Redis key a cache-envelope tier owns for one entity key."""

    primary: str
    stale: str
    negative: str
    refresh_lock: str


def cache_keys(key: str, prefix: str = CACHE_PREFIX) -> ConceptCacheKeys:
    """Every Redis key one cached entity owns, under `prefix`."""
    base = f"{prefix}{key}"
    return ConceptCacheKeys(
        primary=base,
        stale=f"{base}:stale",
        negative=f"{base}:404",
        refresh_lock=f"{base}:refreshing",
    )


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if not isinstance(value, datetime):
        return None
    return _as_utc(value).isoformat()


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return _as_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except Exception:
        return None


def stamp_envelope(
    result: dict[str, Any],
    *,
    created_at: datetime,
    lifecycle_watermark: datetime | None,
    quality: str = QUALITY_FULL,
    quality_reasons: Iterable[str] = (),
) -> dict[str, Any]:
    """Attach the producer half of the cache envelope to a freshly built payload."""
    enveloped = dict(result)
    enveloped[ENVELOPE_FIELD] = {
        "generation": GENERATION,
        "created_at": _iso(created_at),
        "quality": quality,
        "availability": None,
        "lifecycle_watermark": _iso(lifecycle_watermark),
        "quality_reasons": list(quality_reasons),
    }
    return enveloped


def with_availability(payload: dict[str, Any], availability: str) -> dict[str, Any]:
    """Publish the serve decision inside the response envelope."""
    out = dict(payload)
    envelope = dict(out.get(ENVELOPE_FIELD) or {})
    envelope["availability"] = availability
    out[ENVELOPE_FIELD] = envelope
    return out


def is_current_generation(payload: Any) -> bool:
    """True only for a payload stamped with the current envelope generation."""
    if not isinstance(payload, dict):
        return False
    envelope = payload.get(ENVELOPE_FIELD)
    if not isinstance(envelope, dict):
        return False
    return envelope.get("generation") == GENERATION


def envelope_defect(payload: Any) -> str | None:
    """Return None if `payload` is a servable envelope, else a short reason."""
    if not isinstance(payload, dict):
        return "not_a_dict"

    envelope = payload.get(ENVELOPE_FIELD)
    if not isinstance(envelope, dict):
        return "no_envelope"

    missing = [f for f in ENVELOPE_FIELDS if f not in envelope]
    if missing:
        return f"missing_fields:{','.join(missing)}"

    if envelope.get("generation") != GENERATION:
        return "generation_mismatch"

    if _parse_iso(envelope.get("created_at")) is None:
        return "created_at_unparseable"

    if envelope.get("quality") not in QUALITY_VALUES:
        return "quality_invalid"

    availability = envelope.get("availability")
    if availability is not None and availability not in AVAILABILITY_VALUES:
        return "availability_invalid"

    watermark = envelope.get("lifecycle_watermark")
    if watermark is not None and _parse_iso(watermark) is None:
        return "lifecycle_watermark_unparseable"

    return None


def is_servable_envelope(payload: Any) -> bool:
    return envelope_defect(payload) is None


def payload_created_at(payload: dict[str, Any]) -> datetime | None:
    envelope = payload.get(ENVELOPE_FIELD) if isinstance(payload, dict) else None
    if not isinstance(envelope, dict):
        return None
    return _parse_iso(envelope.get("created_at"))


def payload_age_seconds(payload: dict[str, Any], now: datetime | None = None) -> float | None:
    created = payload_created_at(payload)
    if created is None:
        return None
    return ((now or _utcnow()) - created).total_seconds()


def decode_payload(raw: Any) -> dict[str, Any] | None:
    """Decode a cached value, returning None for anything unusable."""
    if raw is None:
        return None
    try:
        data = raw if isinstance(raw, (bytes, bytearray)) else str(raw).encode()
        if bytes(data[: len(_COMPRESS_PREFIX)]) == _COMPRESS_PREFIX:
            data = zlib.decompress(bytes(data[len(_COMPRESS_PREFIX) :]))
        value = json.loads(data)
    except Exception:
        logger.warning("event-concept cache: discarding undecodable cached value")
        return None
    return value if isinstance(value, dict) else None


def encode_payload(payload: dict[str, Any]) -> bytes:
    """Encode a payload for storage. Compressed above `_COMPRESS_MIN_BYTES`."""
    raw = json.dumps(payload, default=str).encode()
    if len(raw) < _COMPRESS_MIN_BYTES:
        return raw
    return _COMPRESS_PREFIX + zlib.compress(raw, _COMPRESS_LEVEL)


def read_slot_raw(rc, key: str) -> tuple[Any, dict[str, Any] | None]:
    """`read_slot`'s verdict, PLUS the exact bytes that verdict was taken on."""
    if (rc is None):
        return None, None
    try:
        raw = rc.get(key)
    except Exception:
        logger.warning("event-concept cache: read failed for %s", key)
        return None, None
    payload = decode_payload(raw)
    if payload is None:
        return raw, None
    defect = envelope_defect(payload)
    if defect is not None:
        if defect in ("no_envelope", "generation_mismatch", "not_a_dict"):
            logger.debug("event-concept cache: %s reads as a miss (%s)", key, defect)
        else:
            logger.warning(
                "event-concept cache: refusing malformed payload for %s (%s)", key, defect
            )
        return raw, None
    return raw, payload


def read_slot(rc, key: str) -> dict[str, Any] | None:
    """Read one cache slot, returning a usable current-generation payload or None."""
    return read_slot_raw(rc, key)[1]


def write_payload(
    rc,
    keys: ConceptCacheKeys,
    payload: dict[str, Any],
    primary_ttl: int = ENVELOPE_TTL,
    mirror: bool = True,
) -> None:
    """Write both slots and clear any negative. Never raises."""
    if (rc is None):
        return
    try:
        encoded = encode_payload(payload)
        rc.setex(keys.primary, primary_ttl, encoded)
        if mirror:
            rc.setex(keys.stale, STALE_TTL, encoded)
        # A key that now resolves must not keep a negative entry behind it.
        rc.delete(keys.negative)
    except Exception:
        logger.warning("event-concept cache: write failed for %s", keys.primary)


def get_client():
    """The bounded shared client, or None. Never raises."""
    try:
        from app.tasks.redis_state import get_redis_client

        return get_redis_client()
    except Exception:
        return None
