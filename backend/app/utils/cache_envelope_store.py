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

# Primary TTL. Unchanged at 60s: it still governs how fresh a *live* hit is, and
# the underlying live polling runs every ~2 min. What changed is that expiry no
# longer costs the user a rebuild, so this number stopped being a latency knob.
ENVELOPE_TTL = 60

# The mirror. Now a first-class serve path rather than an error handler.
STALE_TTL = 86400

# Envelope `generation` (contract field 1). BUMP THIS when the payload shape
# changes: a cached payload built by a generation that is no longer deployed is
# refused on read and rebuilt, which is also what makes the very first deploy of
# this module self-healing — every pre-envelope payload already in Redis reads as
# a miss rather than being served without disclosure.
#
# 2 -> 3 (#1678 finding 3): `quality` changed MEANING, not just shape. Every
# generation-2 payload was stamped `full` unconditionally, including the degraded
# ones — so the mirror can hold a 24h-lived payload that claims a live fusion it
# never managed. Those are exactly the lying payloads this queue exists to stop
# serving, and a bump is what retires them AT DEPLOY instead of up to 24h later.
# Cost is one cold rebuild per key, which is what the warmer is for.
GENERATION = 3

CACHE_PREFIX: str = "bainluck:" + "event_concept:"

# The envelope lives under this top-level key. Additive: no existing key of the
# concept payload changes name, type, or meaning.
ENVELOPE_FIELD = "cache"

AVAILABILITY_LIVE = "live"
AVAILABILITY_STALE_OK = "stale_ok"
AVAILABILITY_UNAVAILABLE = "unavailable"

QUALITY_FULL = "full"
QUALITY_PARTIAL = "partial"
QUALITY_DEGRADED = "degraded"


@dataclass(frozen=True)
class ConceptCacheKeys:
    """Every Redis key this tier owns for one concept key."""

    primary: str
    stale: str
    negative: str
    refresh_lock: str


def cache_keys(key: str, prefix: str = CACHE_PREFIX) -> ConceptCacheKeys:
    """Every Redis key one cached entity owns, under `prefix`.

    `prefix` defaults to this tier's own, so every existing caller is unchanged.
    It exists because the competition hub (#1651) is this module's SECOND
    customer and its keys are already live in production under
    `bainluck:hub:<slug>` — a second tier adopting the policy must not have to
    move its keys to get it, and re-deriving the same four-key layout at the new
    call site is the duplication ruling 005 says to stop.
    """
    base = f"{prefix}{key}"
    return ConceptCacheKeys(
        primary=base,
        stale=f"{base}:stale",
        negative=f"{base}:404",
        refresh_lock=f"{base}:refreshing",
    )


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    # Total by construction. The envelope is stamped on the response path of a
    # page that is already the subject of a p0, so a surprising value here must
    # publish a null rather than raise on the way out.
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


# ---------------------------------------------------------------------------
# Envelope
# ---------------------------------------------------------------------------


def stamp_envelope(
    result: dict[str, Any],
    *,
    created_at: datetime,
    lifecycle_watermark: datetime | None,
    quality: str = QUALITY_FULL,
    quality_reasons: Iterable[str] = (),
) -> dict[str, Any]:
    """Attach the producer half of the cache envelope to a freshly built payload.

    `availability` is deliberately NOT set here. It is the *serve* decision, and
    the same stored payload is `live` when read inside the TTL and `stale_ok`
    when read from the mirror — so it is stamped on the way out, by
    `with_availability`, not on the way in.

    `created_at` is when the CONTENT was computed, per the contract. It is baked
    into the stored bytes, so a payload served from the 24h mirror reports the
    age of the content and not the age of the read.
    """
    enveloped = dict(result)
    enveloped[ENVELOPE_FIELD] = {
        "generation": GENERATION,
        "created_at": _iso(created_at),
        "quality": quality,
        # Filled in at serve time; present here so the field is never absent.
        "availability": None,
        "lifecycle_watermark": _iso(lifecycle_watermark),
        # Additive 6th field, outside the contract's five: WHICH losses pushed
        # `quality` below `full`. The enum tells a consumer how much to trust the
        # payload; this tells a human which adapter step to go and fix. Empty on a
        # full payload, never absent.
        "quality_reasons": list(quality_reasons),
    }
    return enveloped


def with_availability(payload: dict[str, Any], availability: str) -> dict[str, Any]:
    """Publish the serve decision (contract rule 1: the producer decides, the
    consumer reads — a client must never re-derive freshness from `created_at`)."""
    out = dict(payload)
    envelope = dict(out.get(ENVELOPE_FIELD) or {})
    envelope["availability"] = availability
    out[ENVELOPE_FIELD] = envelope
    return out


def is_current_generation(payload: Any) -> bool:
    """True only for a payload this deploy is willing to serve.

    A pre-envelope payload (no `cache` block) and a payload from another
    generation both read as False, so both are rebuilt rather than served
    without disclosure.
    """
    if not isinstance(payload, dict):
        return False
    envelope = payload.get(ENVELOPE_FIELD)
    if not isinstance(envelope, dict):
        return False
    return envelope.get("generation") == GENERATION


#: The five contract fields, by name. Presence is checked separately from value
#: because, per the contract, "an absent field and a null field read identically
#: to a consumer, and that ambiguity is the bug this envelope exists to remove".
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


def envelope_defect(payload: Any) -> str | None:
    """Return None if `payload` is a servable envelope, else a short reason.

    `is_current_generation` answers only "was this built by code we still run".
    That is one of five fields, and #1678 finding 2 is that it was the ONLY one
    checked: `{"cache": {"generation": 2}}` — a single field — passed `read_slot`
    and was served as a complete envelope. Every consumer then read `created_at`,
    `quality` and `availability` as null and could not tell a malformed payload
    from an honestly-unknown one, which is precisely the ambiguity the contract
    exists to remove.

    A malformed CURRENT-generation payload is refused as a miss, not repaired. We
    cannot know what a missing `quality` should have been, and guessing `full` is
    the fabrication this whole queue is about.

    The one deliberate asymmetry: `lifecycle_watermark` may be null. It is an
    explicit "we do not know how far into reality this payload got" — a real,
    publishable answer (contract rule 2, and `compute_watermark` returns None by
    design when a payload references no markets). `availability` may also be null,
    but only at REST: it is stamped on the way out by `with_availability`, and
    `stamp_envelope` writes the key with a null so the field is never absent.
    """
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


# ---------------------------------------------------------------------------
# Tolerant codec
# ---------------------------------------------------------------------------


#: #7563. Values at or above this many encoded bytes are stored zlib-compressed.
#:
#: This tier is the largest tenant of a 100 MB `allkeys-lru` Redis, and on
#: `allkeys-lru` A DECLARED TTL IS NOT A RESIDENCY GUARANTEE — the evictor takes
#: the least-recently-*used* key regardless of how long its TTL still had to run.
#: So this module's own footprint is what decides whether OTHER tiers survive
#: their stated lifetime, and the venue-history bank of #7351 (36 h declared,
#: measured under 4 h, 646,869 `evicted_keys`) is the tier that was paying.
#:
#: Measured on five real production payloads 2026-09-20 (`/api/events/{id}/
#: game-markets` and `/related-futures`, 3.7 KB .. 1.24 MB, 3.58 MB in total):
#: level 1 gives **9.2x**, level 6 gives 12.3x. Level 1 is chosen because the
#: extra 1.3x costs 2.2x the CPU (5.5 ms vs 2.5 ms to compress the 1.24 MB NFL
#: payload) and this tier is on the read path of the event page.
#:
#: The read path gets FASTER, not slower: decompressing the largest payload costs
#: 0.45 ms, against ~1.1 MB of Heroku Redis network transfer it no longer has to
#: do. The floor exists because below it the 3-byte header and the CPU are real
#: while the saving is not — the classes this tier actually stores are 7 MB and
#: 7.2 MB, and they are all far above it.
_COMPRESS_MIN_BYTES = 2048
_COMPRESS_LEVEL = 1

#: The sentinel that says "the rest of these bytes are deflate, not JSON".
#:
#: Sniffed rather than assumed, because BOTH shapes are live at once and neither
#: is a migration: on the deploy that ships this, every stored value is plain
#: JSON and must keep reading; on a rollback, every compressed value must read as
#: a MISS rather than an exception, which it does — `decode_payload` is total and
#: a miss costs a rebuild. An explicit prefix, not a zlib magic-byte check: JSON
#: from `json.dumps` of a dict always begins `{`, so the two spaces cannot
#: collide, and a sentinel a stored value could never equal is the same rule
#: `setex_if_unchanged` already applies to its own `expected=None`.
_COMPRESS_PREFIX = b"z1:"


def decode_payload(raw: Any) -> dict[str, Any] | None:
    """Decode a cached value, returning None for anything unusable.

    Deliberately total. The old route wrapped the decode in the same
    `except Exception` that owned the Redis handle, so one corrupt primary
    disarmed the client for the rest of the request — skipping a perfectly
    healthy mirror on the read side and dropping the write-back on the way out
    (Codex C224). A corrupt value is a miss, nothing more.

    Reads both codecs (#7563): `_COMPRESS_PREFIX` bytes are inflated first, and
    anything else is parsed as it always was.
    """
    if raw is None:
        return None
    try:
        data = raw if isinstance(raw, (bytes, bytearray)) else str(raw).encode()
        if bytes(data[: len(_COMPRESS_PREFIX)]) == _COMPRESS_PREFIX:
            data = zlib.decompress(bytes(data[len(_COMPRESS_PREFIX) :]))
        # `json.loads` takes bytes directly, so the utf-8 round trip the old
        # `raw.decode()` did on every read is gone along with it.
        value = json.loads(data)
    except Exception:
        logger.warning("event-concept cache: discarding undecodable cached value")
        return None
    return value if isinstance(value, dict) else None


def encode_payload(payload: dict[str, Any]) -> bytes:
    """Encode a payload for storage. Compressed above `_COMPRESS_MIN_BYTES`.

    Returns `bytes` — ONE type, on both arms. redis-py utf-8 encodes a `str`
    before it ever reaches the socket, so a small payload stores byte-for-byte
    what it stored before this change; returning `str` on one arm and `bytes` on
    the other would instead hand `setex_if_unchanged` two types to compare
    against the `bytes` that `rc.get` always returns, and that comparison decides
    whether the 24 h mirror may be published at all.
    """
    raw = json.dumps(payload, default=str).encode()
    if len(raw) < _COMPRESS_MIN_BYTES:
        return raw
    return _COMPRESS_PREFIX + zlib.compress(raw, _COMPRESS_LEVEL)


# ---------------------------------------------------------------------------
# Redis helpers — every one of these is best-effort by construction
# ---------------------------------------------------------------------------


def read_slot_raw(rc, key: str) -> tuple[Any, dict[str, Any] | None]:
    """`read_slot`'s verdict, PLUS the exact bytes that verdict was taken on.

    A caller that intends to *conditionally overwrite* a slot needs both halves
    and needs them from ONE read: the payload to make the decision, and the bytes
    to prove at write time that the thing it judged is still the thing it is about
    to replace. Fetching them separately would reintroduce, one level down, the
    very race the compare-and-set below exists to close (CERT-480 finding 1).

    `raw` is None both when the key is absent and when the read itself failed.
    They are deliberately not distinguished: both mean "I hold no bytes I can
    honestly claim are current", and both route to the strictest arm of the CAS
    ("write only if still absent"), which declines the moment any concurrent
    writer has published anything at all.
    """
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
        # A pre-envelope payload has no `cache` block at all and is the ordinary,
        # expected case on the first deploy of a generation — logged at debug so
        # it does not drown the real signal. Anything else claiming to be current
        # generation but failing validation is a producer bug, and stays a warning.
        if defect in ("no_envelope", "generation_mismatch", "not_a_dict"):
            logger.debug("event-concept cache: %s reads as a miss (%s)", key, defect)
        else:
            logger.warning(
                "event-concept cache: refusing malformed payload for %s (%s)", key, defect
            )
        return raw, None
    return raw, payload


def read_slot(rc, key: str) -> dict[str, Any] | None:
    """Read one cache slot, returning a usable current-generation payload or None.

    The whole of the validation lives in `read_slot_raw`, so the payload a reader
    accepts and the payload a conditional writer judges can never drift apart.
    """
    return read_slot_raw(rc, key)[1]


def write_payload(
    rc,
    keys: ConceptCacheKeys,
    payload: dict[str, Any],
    primary_ttl: int = ENVELOPE_TTL,
    mirror: bool = True,
) -> None:
    """Write both slots and clear any negative. Never raises.

    `primary_ttl` is per-customer because it means "how fresh is a *live* hit",
    which is a property of how fast the underlying data moves, not of the caching
    policy. Concepts poll every ~2 min and use 60s; the hub's futures sections
    move far more slowly and have used 180s in production since it shipped.
    `STALE_TTL` is deliberately NOT parameterized — the mirror's job is to outlive
    an outage, and that is the same job for every tier.

    `mirror=False` writes the 15-minute-ish primary and LEAVES THE 24h MIRROR
    ALONE. It exists for one caller-side rule (LAT-P145): a `partial` build is a
    fine thing to serve for a TTL and a bad thing to freeze for a day next to a
    `full` answer that is already stored. This is the same ordering the module
    already applies to an empty build — "an empty build never overwrites a good
    mirror" — extended one notch, from "has no content" to "has less content".
    The caller decides, because the caller is the only party that knows what the
    stored mirror's quality is.
    """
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
    """The bounded shared client, or None. Never raises (gotcha #39: a sync Redis
    client with no socket timeout can freeze the event loop; `get_redis_client(fast_fail=True)`
    avoids multi-retry stalls on the request path while tolerating zero-arg test doubles)."""
    try:
        from app.tasks.redis_state import get_redis_client

        try:
            return get_redis_client(fast_fail=True)
        except TypeError:
            return get_redis_client()
    except Exception:
        return None
