"""Cache policy for the `/api/event/{key}` concept tier (#1107, LAT-P021).

Extracted out of `routes/event.py` under ruling 005 (extract-on-touch): this queue
changes the tier's serve decision, its fallback, and its write path, so the policy
comes out of the route and into a module that can be tested without a web request,
and the tier converts to the cache envelope (`docs/contracts/cache-envelope.md`)
on its way through.

WHAT WAS WRONG, measured in production 2026-08-09 (LAT-P021 Item 0):

    21:07:33  event:golf:pga-championship   200  10.977s   cold build; writes primary(60s)+stale(24h)
    21:08:09  event:golf:pga-championship   200   0.437s   t+36s, inside the 60s TTL
    21:09:18  event:golf:pga-championship   200  18.537s   t+105s, TTL expired

The third read is the defect. The primary had expired and a 96-second-old, complete,
healthy 24h snapshot was sitting one Redis key away — and the request walked straight
past it into a full rebuild. The 24h mirror was only ever consulted when the adapter
*raised*; a plain TTL expiry, which is the overwhelmingly common cache event, never
reached it. So every organic reader of a page not read once a minute paid 10-30s, and
`event:golf:the-open-championship` paid 30s and then a **503** at Heroku's H12 boundary
(the dyno finished the build ~35s in and warmed the cache for the *next* reader).

The fix is serve-stale-while-revalidate: a miss serves the mirror immediately and
schedules exactly one background rebuild. That is what makes the miss rate stop
mattering — a miss costs 0.44s instead of 30s.

Three further defects Codex C224 found in this tier are closed here too:
  * a malformed primary used to disable Redis for the whole request (the bare
    `except Exception: _rc = None`), so it skipped the healthy mirror AND the
    write-back. Decoding is tolerant now and never disarms the client.
  * no single-flight, so N concurrent readers past the TTL each ran a full build.
  * no age or status disclosure on a fallback that could serve 24h-old content.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from typing import Any, Iterable
from uuid import uuid4

from app.utils.log_safe import log_safe
from app.utils.cache_envelope_store import (
    AVAILABILITY_LIVE as AVAILABILITY_LIVE,
    AVAILABILITY_STALE_OK as AVAILABILITY_STALE_OK,
    AVAILABILITY_UNAVAILABLE as AVAILABILITY_UNAVAILABLE,
    AVAILABILITY_VALUES as AVAILABILITY_VALUES,
    CACHE_PREFIX as CACHE_PREFIX,
    ENVELOPE_FIELD as ENVELOPE_FIELD,
    ENVELOPE_FIELDS as ENVELOPE_FIELDS,
    ENVELOPE_TTL as ENVELOPE_TTL,
    GENERATION as GENERATION,
    QUALITY_DEGRADED as QUALITY_DEGRADED,
    QUALITY_FULL as QUALITY_FULL,
    QUALITY_PARTIAL as QUALITY_PARTIAL,
    QUALITY_VALUES as QUALITY_VALUES,
    STALE_TTL as STALE_TTL,
    ConceptCacheKeys as ConceptCacheKeys,
    _COMPRESS_LEVEL as _COMPRESS_LEVEL,
    _COMPRESS_MIN_BYTES as _COMPRESS_MIN_BYTES,
    _COMPRESS_PREFIX as _COMPRESS_PREFIX,
    _as_utc as _as_utc,
    _iso as _iso,
    _parse_iso as _parse_iso,
    _utcnow as _utcnow,
    cache_keys as cache_keys,
    decode_payload as decode_payload,
    encode_payload as encode_payload,
    envelope_defect as envelope_defect,
    get_client as get_client,
    is_current_generation as is_current_generation,
    is_servable_envelope as is_servable_envelope,
    payload_age_seconds as payload_age_seconds,
    payload_created_at as payload_created_at,
    read_slot as read_slot,
    read_slot_raw as read_slot_raw,
    stamp_envelope as stamp_envelope,
    with_availability as with_availability,
    write_payload as write_payload,
)

__all__ = [
    "AVAILABILITY_LIVE",
    "AVAILABILITY_STALE_OK",
    "AVAILABILITY_UNAVAILABLE",
    "AVAILABILITY_VALUES",
    "BUILD_LOSS_FIELD",
    "CACHE_PREFIX",
    "ConceptCacheKeys",
    "ENVELOPE_FIELD",
    "ENVELOPE_FIELDS",
    "ENVELOPE_TTL",
    "GENERATION",
    "INLINE_TOKEN_PREFIX",
    "INLINE_WAIT_POLL_SECONDS",
    "LIVE_INLINE_REBUILD_BUDGET",
    "LIVE_STALE_SERVE_CEILING",
    "LOSS_COSMETIC",
    "LOSS_DEGRADED",
    "LOSS_PARTIAL",
    "NEGATIVE_SENTINEL",
    "NEGATIVE_TTL",
    "QUALITY_DEGRADED",
    "QUALITY_FULL",
    "QUALITY_PARTIAL",
    "QUALITY_VALUES",
    "REFRESH_LOCK_TTL",
    "STALE_TTL",
    "_COMPRESS_LEVEL",
    "_COMPRESS_MIN_BYTES",
    "_COMPRESS_PREFIX",
    "_as_utc",
    "_iso",
    "_parse_iso",
    "_utcnow",
    "acquire_refresh_lock",
    "await_inline_build",
    "build_and_cache",
    "cache_keys",
    "collect_market_ids",
    "compute_watermark",
    "decode_payload",
    "encode_payload",
    "envelope_defect",
    "get_client",
    "has_negative",
    "is_current_generation",
    "is_live_payload",
    "is_servable_envelope",
    "live_mirror_past_ceiling",
    "note_build_loss",
    "payload_age_seconds",
    "payload_as_of",
    "payload_created_at",
    "publish_mirror_if_unchanged",
    "read_slot",
    "read_slot_raw",
    "release_refresh_lock",
    "serve_stale_and_refresh",
    "setex_if_unchanged",
    "stamp_envelope",
    "take_build_quality",
    "with_availability",
    "write_negative",
    "write_payload",
]

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Policy constants
# ---------------------------------------------------------------------------

# Re-exported from `cache_envelope_store`: ENVELOPE_TTL, STALE_TTL, GENERATION,
# CACHE_PREFIX, ENVELOPE_FIELD, AVAILABILITY_*, QUALITY_*.

# LAT-P014: a known-absent key short-circuits before the adapter runs. Kept short
# so a tournament that appears mid-window is at most this late.
NEGATIVE_TTL = 60
NEGATIVE_SENTINEL = "404"

# Single-flight window for the background revalidation. Longer than the slowest
# measured cold build (~35s for The Open) so a burst of readers behind one expiry
# triggers exactly one rebuild, and short enough that a worker that died holding
# it cannot wedge the key for long.
REFRESH_LOCK_TTL = 120

# #10114: how old a LIVE payload's mirror may be and still be handed over without
# first trying to rebuild it. `STALE_TTL` says how long the mirror may exist; it
# says nothing about how old a live leaderboard may be when it reaches a reader,
# and nothing else did either. Nothing warms a non-major golf tournament, so the
# first reader after a quiet spell was handed whatever the last reader left behind:
# on 2026-10-01 `event:golf:bank-of-utah-championship` served a 17:41Z envelope at
# 18:34Z ("not updating · 53m ago") with zero refresh runs in between, and the
# refresh that read dispatched then waited ~2 min behind 69 background jobs.
# Two primary TTLs: an actively-read live page never crosses it while its
# refresh-behind keeps up.
LIVE_STALE_SERVE_CEILING = 120

# Past the ceiling the request builds inline, bounded by this. The measured
# live-golf refresh is 3-5s (up to ~17s); a build that overruns is cancelled and
# the mirror is served with a refresh behind it, exactly as before this existed.
LIVE_INLINE_REBUILD_BUDGET = 8.0

# ---------------------------------------------------------------------------
# Build losses — how an adapter tells the tier that it could not build everything
# ---------------------------------------------------------------------------
#
# #1678 finding 3: the golf adapter wraps live fusion, competitor history and the
# commentary box in bare `except Exception: pass`. One of them even calls itself
# "honest degrade" in a comment — but nothing was recorded anywhere, `build_event`
# returned an envelope indistinguishable from a complete one, and `build_and_cache`
# took `stamp_envelope`'s `full` default. A page that could not fuse its live
# leaderboard published `quality: "full"` and served it for 24h.
#
# The producer is the only party that knows, so the producer records it. Severity
# is declared AT THE SWALLOW POINT, next to the thing that failed, because that is
# the only place where what-was-lost is actually known.

#: A headline capability of the page failed. The page still renders, but the
#: number a reader came for is missing or unfused.
LOSS_DEGRADED = "degraded"

#: Real content is missing, but the headline answer survived.
LOSS_PARTIAL = "partial"

#: An optional garnish is absent. Not a quality change — for most keys its absence
#: is the NORMAL state, so letting it set `partial` would make "partial" meaningless.
LOSS_COSMETIC = "cosmetic"

#: Private, build-scoped. Adapters append here; `build_and_cache` pops it before
#: stamping, so it never reaches Redis or the wire.
BUILD_LOSS_FIELD = "_build_losses"

_LOSS_TO_QUALITY = {
    LOSS_DEGRADED: QUALITY_DEGRADED,
    LOSS_PARTIAL: QUALITY_PARTIAL,
}


def note_build_loss(envelope: Any, reason: str, severity: str) -> None:
    """Record, at the point of failure, that this build lost something.

    Total by construction: this is called from inside `except` handlers on a page
    that is already the subject of a p0, so it must never be the thing that raises.
    """
    if not isinstance(envelope, dict):
        return
    losses = envelope.get(BUILD_LOSS_FIELD)
    if not isinstance(losses, list):
        losses = []
        envelope[BUILD_LOSS_FIELD] = losses
    losses.append({"reason": reason, "severity": severity})


def take_build_quality(result: Any) -> tuple[str, list[str]]:
    """Pop the recorded losses and reduce them to `(quality, reasons)`.

    Worst severity wins: any `degraded` loss makes the payload `degraded`.

    `reasons` lists ONLY the losses that drove the quality down. A cosmetic loss is
    deliberately not published — `quality_reasons` means "why this is not full",
    and a non-empty list on a `full` payload would invite exactly the misreading
    ("something is wrong here") that the enum is supposed to settle.
    """
    if not isinstance(result, dict):
        return QUALITY_FULL, []

    losses = result.pop(BUILD_LOSS_FIELD, None)
    if not isinstance(losses, list) or not losses:
        return QUALITY_FULL, []

    quality = QUALITY_FULL
    reasons: list[str] = []
    for loss in losses:
        if not isinstance(loss, dict):
            continue
        mapped = _LOSS_TO_QUALITY.get(loss.get("severity"))
        if mapped is None:
            continue
        reasons.append(str(loss.get("reason") or "unknown"))
        if mapped == QUALITY_DEGRADED:
            quality = QUALITY_DEGRADED
        elif quality != QUALITY_DEGRADED:
            quality = QUALITY_PARTIAL

    return quality, reasons


def is_live_payload(payload: Any) -> bool:
    """True when the stored payload says its event was in play when it was built."""
    event = payload.get("event") if isinstance(payload, dict) else None
    return isinstance(event, dict) and event.get("status") == "live"


def live_mirror_past_ceiling(payload: dict[str, Any], now: datetime | None = None) -> bool:
    """True when `payload` is a live one too old to serve without a rebuild attempt.

    Only live payloads: a settled or upcoming page's content does not age by the
    minute, and for those the mirror-first serve stays unconditional (LAT-P021).
    """
    if not is_live_payload(payload):
        return False
    age = payload_age_seconds(payload, now)
    return age is not None and age > LIVE_STALE_SERVE_CEILING


# ---------------------------------------------------------------------------
# Watermark
# ---------------------------------------------------------------------------


def collect_market_ids(result: dict[str, Any]) -> list[int]:
    """Every FuturesMarket id this payload was assembled from.

    Pure, so the watermark's input set is testable without a database.
    """
    ids: set[int] = set()

    for child in _as_list(result.get("children")):
        _add_int(ids, child.get("market_id") if isinstance(child, dict) else None)

    for section in _as_list(result.get("sections")):
        if not isinstance(section, dict):
            continue
        for mid in _as_list(section.get("market_ids")):
            _add_int(ids, mid)

    primary = result.get("primary")
    if isinstance(primary, dict):
        _add_int(ids, primary.get("evolution_market_id"))

    return sorted(ids)


def payload_as_of(result: dict[str, Any]) -> datetime | None:
    """The live-play `as_of` the golf fuse publishes, when there is one.

    Only populated during live play; settled and upcoming majors carry null.
    That is why it is one input to the watermark and not the whole of it.
    """
    event = result.get("event")
    if not isinstance(event, dict):
        return None
    return _parse_iso(event.get("as_of"))


async def compute_watermark(db, result: dict[str, Any]) -> datetime | None:
    """The newest upstream fact this payload reflects (contract field 5).

    `max(FuturesMarket.updated_at)` over exactly the markets in the payload,
    combined with the live `as_of` when the fuse published one. One indexed
    aggregate over ~30 primary keys — it runs only on a BUILD, which already
    costs 10-30s, never on a serve.

    Answers the question `created_at` cannot: whether a payload we recomputed a
    minute ago is reflecting a source that stopped updating yesterday.
    """
    candidates: list[datetime] = []

    as_of = payload_as_of(result)
    if as_of is not None:
        candidates.append(as_of)

    market_ids = collect_market_ids(result)
    if market_ids:
        try:
            from sqlalchemy import func, select

            from app.models.models import FuturesMarket

            newest = await db.scalar(
                select(func.max(FuturesMarket.updated_at)).where(
                    FuturesMarket.id.in_(market_ids)
                )
            )
            if isinstance(newest, datetime):
                candidates.append(_as_utc(newest))
            elif newest is not None:
                # Not a datetime, so not a watermark. Publishing null is the
                # honest answer; coercing whatever this is would put a fabricated
                # freshness claim on the payload, which is the exact failure the
                # field exists to prevent.
                logger.warning(
                    "event-concept cache: watermark query returned %s, not a datetime",
                    type(newest).__name__,
                )
        except Exception:
            # A watermark we could not compute must not cost the user the page.
            # It reads as null, and the contract's point is that a null we
            # published is still a published answer.
            logger.warning("event-concept cache: watermark query failed", exc_info=True)

    return max(candidates) if candidates else None


# ---------------------------------------------------------------------------
# Redis helpers — `read_slot_raw`, `read_slot`, `write_payload` live in `cache_envelope_store`.
# ---------------------------------------------------------------------------


# Compare-and-set, and it is the same lesson as `_RELEASE_IF_OWNER_LUA` below.
# "Publish the mirror only if what is stored is not already better" is a
# check-then-act, and a caller that spends one round trip on the check and
# another on the act has not implemented it: between the two, a concurrent
# COMPLETE build can land and be overwritten by this one's partial, downgrading
# the mirror for a full 24 hours. That is CERT-480 finding 1, and the ordering
# is legal on two web dynos with no lock between them:
#
#     partial worker   reads mirror -> absent/partial, decides "publish"
#     full worker                      writes primary + FULL mirror
#     partial worker   writes ------------------------> partial over the full
#
# The precondition compared here is the STORED BYTES, not a re-derived quality,
# for two reasons. It needs no knowledge of the payload codec, so this script
# cannot drift from `encode_payload`. And "nothing changed since I looked" is
# strictly STRONGER than "it is still not full" — it also declines to clobber a
# fresher partial, which is harmless, and that is the safe direction to err in.
_SETEX_IF_UNCHANGED_LUA = """
local current = redis.call('get', KEYS[1])
if ARGV[1] == '1' then
    if current then return 0 end
elseif current ~= ARGV[2] then
    return 0
end
redis.call('setex', KEYS[1], ARGV[3], ARGV[4])
return 1
"""


def setex_if_unchanged(rc, key: str, expected: Any, ttl: int, value: Any) -> bool:
    """`SETEX key ttl value`, but only while `key` still holds exactly `expected`.

    `expected=None` means "only while `key` is still ABSENT". That is a distinct
    precondition from "holds empty bytes" and is carried in its own ARGV rather
    than by an in-band sentinel, because a sentinel that a stored value could
    ever equal is not a precondition, it is a coincidence waiting to happen.

    Returns True only when this call actually wrote.

    Fails CLOSED, exactly like `release_refresh_lock`. False covers both "somebody
    changed it under us" — the point — and "the compare-and-set could not run at
    all", and both leave the stored value ALONE. Declining to publish costs at
    most one rebuild's worth of staleness; publishing on a check we could not
    verify is the downgrade this function exists to prevent.
    """
    if rc is None:
        return False
    try:
        return bool(
            rc.eval(
                _SETEX_IF_UNCHANGED_LUA,
                1,
                key,
                "1" if expected is None else "0",
                b"" if expected is None else expected,
                int(ttl),
                value,
            )
        )
    except Exception:
        logger.warning(
            "event-concept cache: conditional write failed for %s; leaving it alone",
            log_safe(key),
        )
        return False


def publish_mirror_if_unchanged(
    rc, keys: ConceptCacheKeys, payload: dict[str, Any], expected: Any
) -> bool:
    """Write the 24h mirror iff it still holds exactly the bytes `expected`.

    The conditional counterpart to `write_payload(mirror=True)`, for the one
    caller-side rule that cannot be expressed by a boolean decided in advance:
    "store this unless something better is already there" is only true at the
    instant it is written.

    `expected` must be the `raw` half of a `read_slot_raw` on `keys.stale` — the
    bytes the caller's own judgement was taken on. `STALE_TTL` and the codec stay
    in here, unparameterised, for the same reason `write_payload` keeps them: the
    mirror's job is to outlive an outage, and that is the same job for every tier.
    """
    if rc is None:
        return False
    try:
        encoded = encode_payload(payload)
    except Exception:
        logger.warning("event-concept cache: could not encode mirror for %s", keys.stale)
        return False
    return setex_if_unchanged(rc, keys.stale, expected, STALE_TTL, encoded)


def write_negative(rc, keys: ConceptCacheKeys) -> None:
    """A key has been REFUSED: arm the negative and drop the mirror behind it.

    The mirror drop is the other half of `write_payload`'s `delete(keys.negative)`
    (#6733). That line says "a key that now resolves must not keep a negative
    entry behind it"; this one says the converse, and without it the pair only
    turns one way — a refused key keeps a 24h mirror the route will serve the
    moment the 60s negative lapses, so the page FLAPS instead of going away.

    `build_and_cache`'s `envelope is None` branch is the only production caller,
    so the blast radius is exactly "an adapter refused a key".
    Measured on production 2026-09-17 before the fix: `event:ufc:27jan01` served
    `stale_ok` at every TTL boundary and `live` in between, so the mirror path is
    hot, not theoretical, and a refusal that left it standing would have been
    ~98% inert at the reader for 24 hours.

    Safe because the mirror's job is to rescue a build that RAISED, and this is
    not that path: `build_and_cache` reaches here only on a clean `None` return —
    the adapter's considered "no such key" — while an exception propagates to the
    route, which re-reads the mirror and is untouched by this. A `None` already
    blinds the mirror for `NEGATIVE_TTL` today (the route reads the negative
    BEFORE the mirror, deliberately, "so a key that has since stopped resolving
    404s instead of serving a day-old tournament"); this makes that decision
    durable rather than something that lapses every 60 seconds.

    Best-effort in the same way the rest of the module is: a Redis failure here
    degrades to today's behaviour and never fails a request.
    """
    if rc is None:
        return
    try:
        rc.setex(keys.negative, NEGATIVE_TTL, NEGATIVE_SENTINEL)
    except Exception:
        logger.warning("event-concept cache: negative write failed for %s", keys.negative)
    try:
        rc.delete(keys.stale)
    except Exception:
        logger.warning("event-concept cache: mirror drop failed for %s", keys.stale)


def has_negative(rc, keys: ConceptCacheKeys) -> bool:
    if rc is None:
        return False
    try:
        return bool(rc.get(keys.negative))
    except Exception:
        return False


# Compare-and-delete. The lock's VALUE is its owner token, so "am I the holder?"
# and "delete it" are one atomic step — a plain GET-then-DELETE is the same
# check-then-act race this primitive exists to close (the holder's lock can expire
# and be re-taken by someone else between the two calls).
#
# The token lives IN the lock's own value rather than in a sibling key, per gotcha
# #120: a second key with its own lifetime cannot stay in phase with the first, and
# `SET NX` is exactly what stops it ever re-syncing. One key, one value, one TTL.
_RELEASE_IF_OWNER_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


#: #10426. Prefix of a token held by a REQUEST building inline past the ceiling,
#: as opposed to a dispatched refresh. It is the only thing a reader that loses
#: the single-flight can use to decide whether waiting is worth it: an inline
#: build finishes inside `LIVE_INLINE_REBUILD_BUDGET`, a dispatched refresh waits
#: behind the background queue for minutes. Carried IN the token, not in a sibling
#: key, for the reason `_RELEASE_IF_OWNER_LUA` gives below.
INLINE_TOKEN_PREFIX = "inline:"

#: How often a waiting reader re-reads the (tiny) lock key. Only the lock is
#: polled; the payload is read once, after the holder lets go (gotcha #38: a
#: 550 KB decode holds the GIL, so it must not run every tick).
INLINE_WAIT_POLL_SECONDS = 0.2


def acquire_refresh_lock(rc, keys: ConceptCacheKeys, *, inline: bool = False) -> str | None:
    """Single-flight. Returns an owner TOKEN for exactly one caller per
    REFRESH_LOCK_TTL window, or None if somebody else already holds it.

    Returns a token rather than a bool so the holder can prove ownership on
    release. Truthiness is preserved for existing callers: a token is truthy and
    None is falsy, so `if not acquire_refresh_lock(...)` still reads correctly.

    `inline=True` marks the token as a request building inline (#10426), so a
    concurrent reader can wait for it instead of taking the mirror.
    """
    if rc is None:
        return None
    token = (INLINE_TOKEN_PREFIX if inline else "") + uuid4().hex
    try:
        if rc.set(keys.refresh_lock, token, nx=True, ex=REFRESH_LOCK_TTL):
            return token
        return None
    except Exception:
        return None


def release_refresh_lock(rc, keys: ConceptCacheKeys, token: str | None) -> bool:
    """Release the refresh lock, but ONLY if `token` still owns it.

    Returns True when this call actually removed the lock.

    `token` is required — there is no "just release it" form on purpose. The
    defect this closes (#1678 finding 1) was an unconditional `delete` in a
    `finally`: the scheduled warmer, which never acquired anything, deleted the
    live lock of a route-dispatched refresh and admitted a third concurrent
    builder. A producer that cannot name the token does not get to release.

    Fails CLOSED. If the compare-and-delete cannot run, the lock is LEFT to expire
    on its own TTL: the cost is one delayed refresh (<= REFRESH_LOCK_TTL), whereas
    deleting on a failed check is the stampede this function exists to prevent.
    """
    if rc is None or not token:
        return False
    try:
        return bool(rc.eval(_RELEASE_IF_OWNER_LUA, 1, keys.refresh_lock, token))
    except Exception:
        logger.warning(
            "event-concept cache: could not release %s; leaving it to expire",
            keys.refresh_lock,
        )
        return False


async def await_inline_build(
    rc, keys: ConceptCacheKeys, stale: dict[str, Any], budget: float
) -> dict[str, Any] | None:
    """#10426: wait for ANOTHER request's inline rebuild, return what it wrote.

    The reader that loses the past-ceiling single-flight used to take the mirror at
    once. On a page load that loser is usually the browser: the site's server
    fetches this same key for the page title a moment earlier, wins the lock,
    builds in ~2-3s, and the reader is handed the old leaderboard anyway and keeps
    it, because the page does not re-fetch. Measured 2026-10-04 10:05Z on
    `event:golf:alfred-dunhill-links-championship`: two reads 0.3s apart, the first
    rebuilt in 2.2s, the second got a 2.4-minute-old mirror in 107ms.

    Waits only while the holder is an INLINE build — its token carries
    `INLINE_TOKEN_PREFIX` and its build is bounded by `budget`. A dispatched
    refresh can sit behind the background queue for minutes, so a reader behind
    one returns None at once and keeps the mirror-first serve. Returns None too
    when the holder lets go without writing anything newer than `stale` (it raised,
    overran, or refused the key). Never raises.
    """
    if rc is None:
        return None
    try:
        held = rc.get(keys.refresh_lock)
    except Exception:
        return None
    if isinstance(held, bytes):
        held = held.decode("utf-8", "replace")
    if not isinstance(held, str) or not held.startswith(INLINE_TOKEN_PREFIX):
        return None

    deadline = time.monotonic() + budget
    while time.monotonic() < deadline:
        await asyncio.sleep(INLINE_WAIT_POLL_SECONDS)
        try:
            now_held = rc.get(keys.refresh_lock)
        except Exception:
            return None
        if isinstance(now_held, bytes):
            now_held = now_held.decode("utf-8", "replace")
        if now_held != held:
            break
    else:
        return None

    fresh = read_slot(rc, keys.primary)
    if fresh is None:
        return None
    fresh_at, stale_at = payload_created_at(fresh), payload_created_at(stale)
    if fresh_at is None or (stale_at is not None and fresh_at <= stale_at):
        return None
    return fresh


# `get_client` is re-exported from `cache_envelope_store`.


# ---------------------------------------------------------------------------
# Serve-stale: hand back the mirror, put exactly one rebuild behind it
# ---------------------------------------------------------------------------

#: Strong references to the refresh tasks in flight. `asyncio` holds only a weak
#: reference to a bare `create_task` result, so without this set a rebuild can be
#: garbage-collected mid-flight and the mirror never gets replaced — the failure
#: mode where serve-stale quietly becomes serve-stale-forever.
_REFRESH_TASKS: set = set()


def serve_stale_and_refresh(keys: ConceptCacheKeys, rebuild, rc=None) -> bool:
    """Kick `rebuild()` onto the loop and tell the caller it may serve the mirror.

    Returns True when the stale value may be served (a rebuild is now running, or
    another process already holds the lock and one is running there). Returns
    False when the caller must build synchronously — there is no running loop, so
    nothing could run behind the response and serving stale would mean serving it
    forever.

    `rebuild` is a ZERO-ARG coroutine function that opens its OWN session. The
    request's `AsyncSession` is not the caller's to hold past the response, and
    reusing it is how a background task ends up writing into a closed session.

    WHY THIS LIVES HERE AND NOT IN A ROUTE. `routes/events.py` grew a
    `_serve_stale_and_refresh` for LAT-P116 and LAT-P121 found the tier forty
    lines below it ignoring it — "a fix scoped to the surface that surfaced the
    bug is how a class survives its own repair". Ruling 005 makes this module the
    policy home for cache-envelope tiers, so the second customer puts the helper
    here rather than making a third copy.

    AND IT IS SINGLE-FLIGHT ACROSS THE FLEET, not just this process. The route
    copy guards with a process-global `set`, which admits one rebuild per Uvicorn
    worker per dyno — with `WEB_CONCURRENCY=2` that is already 2N rebuilds for one
    expiry. This takes `acquire_refresh_lock`, so the whole fleet produces one.
    The lock is released by owner token in a `finally` (#1678 finding 1: an
    unconditional delete lets a non-holder release somebody else's lock).
    """
    import asyncio

    client = rc if rc is not None else get_client()
    token = acquire_refresh_lock(client, keys)
    if token is None:
        # Somebody already holds it — either another process is rebuilding, or
        # Redis is unreachable. Both are "do not start a second one"; the mirror
        # is still the right answer and the lock's own TTL bounds the wait.
        return client is not None

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # No loop (sync test harness, script import). Nothing can run behind the
        # caller, so refuse — and give the lock back rather than parking it for
        # REFRESH_LOCK_TTL on a rebuild that was never started.
        release_refresh_lock(client, keys, token)
        return False

    async def _run() -> None:
        try:
            await rebuild()
        except Exception as exc:  # noqa: BLE001
            # Leave the existing value ALONE. A failed rebuild must not poison the
            # cache; the mirror's own age ceiling is what stops a persistent
            # failure being invisible.
            logger.warning(
                "cache refresh-behind failed for %s: %s", keys.primary, exc
            )
        finally:
            release_refresh_lock(client, keys, token)

    task = loop.create_task(_run())
    _REFRESH_TASKS.add(task)
    task.add_done_callback(_REFRESH_TASKS.discard)
    return True


# ---------------------------------------------------------------------------
# The shared build path — one implementation for the route and the warmer
# ---------------------------------------------------------------------------


async def build_and_cache(key: str, db, rc=None, adapter=None) -> dict[str, Any] | None:
    """Build the concept envelope for `key`, stamp it, and write both slots.

    Returns the stamped payload, or None when the key resolves to nothing (in
    which case the negative is recorded). Raises whatever the adapter raises —
    the caller decides whether a stale mirror can rescue it.

    Shared by `routes/event.py` and the warmer task so the two can never drift
    on TTL, envelope, or key shape. `adapter` is passed in by the route, which
    has already resolved it to answer the unknown-domain 404; the warmer leaves
    it None and this resolves it.
    """
    from app.utils.event_concept import (
        get_adapter,
        parse_event_key,
        strip_competitor_wire_leaks,
    )

    domain, slug = parse_event_key(key)
    if adapter is None:
        adapter = get_adapter(domain)
    if adapter is None:
        return None

    keys = cache_keys(key)

    envelope = await adapter.build_event(slug, db)
    if envelope is None:
        write_negative(rc, keys)
        return None

    # L2-48/L2-118: probability-only product — strip odds from the wire before
    # anything is stamped or stored.
    result = strip_competitor_wire_leaks(envelope)

    # UX-P065 (#1744 step 2a): the standing competition this edition belongs to.
    # Attached HERE rather than per-adapter so every domain gets it from one place
    # and none of them has to know the register exists. Absolute dates only — this
    # payload is mirrored for 24h and served stale on a miss, so a countdown baked
    # in at build time would be wrong for most of its life; the client owns "in 240
    # days". Best-effort: a bad register edit must never fail a page build.
    try:
        from app.utils.competition_identity import competition_block

        block = competition_block(key)
        if block:
            result["competition"] = block
    except Exception:  # pragma: no cover - defensive, config-driven
        logger.warning("event-concept: competition block failed for %s", key, exc_info=True)

    # Take the adapter's own account of what it could not build BEFORE stamping.
    # This also pops the private marker, so it never reaches Redis or the wire.
    quality, quality_reasons = take_build_quality(result)
    if quality != QUALITY_FULL:
        logger.info(
            "event-concept cache: %s built %s (%s)", key, quality, ", ".join(quality_reasons)
        )

    watermark = await compute_watermark(db, result)
    stamped = stamp_envelope(
        result,
        created_at=_utcnow(),
        lifecycle_watermark=watermark,
        quality=quality,
        quality_reasons=quality_reasons,
    )

    write_payload(rc, keys, stamped)
    return stamped


# ---------------------------------------------------------------------------
# small helpers (`_utcnow`, `_iso`, `_as_utc`, `_parse_iso` re-exported above)
# ---------------------------------------------------------------------------


def _as_list(value: Any) -> Iterable[Any]:
    return value if isinstance(value, list) else ()


def _add_int(target: set[int], value: Any) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, int):
        target.add(value)
    elif isinstance(value, str) and value.isdigit():
        target.add(int(value))
