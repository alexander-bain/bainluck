"""Cross-worker sharing for the principal-INDEPENDENT half of a feed build.

#2143 / LAT-P084 (Fable addendum, 2026-08-24, pasted and reviewed by Alex).
Cross-worker tier added by LAT-P103 (2026-08-27) — see "The second tier" below.

## The measurement

Two distinct principals, back to back against production slug v3886 on
2026-08-24, both cache misses, both paying a full cold build:

    A  4447.89ms   futures=2732.76 concepts=1249.04 canonical_counts=702.33
                   market_load=566.86 scoring_loop=321.80 events=279.98
                   personalization=105.60 golf=52.45
    B  4033.75ms   futures=2774.62 concepts=865.02  canonical_counts=683.04
                   market_load=616.50 scoring_loop=304.76 events=280.84
                   personalization=35.09  golf=52.06

Bit-identical output: `returned=20,total=103,type_bundle=5,type_concept=1,
type_event=2,type_futures=12` for both. `personalization` — 35ms and 106ms —
is the only substantially principal-dependent stage. Better than a third (the
decontaminated 2026-08-24 headline says 53.8%) of feed requests are misses, so
this duplicated work is what half of real users wait on.

## What this module is

A bounded, TTL'd, process-local cache for build artifacts that are a pure
function of principal-INDEPENDENT inputs. It is deliberately NOT Redis: the
artifacts are per-worker-cheap and the point is to remove work from the request
path, not to add a network hop to it (a Redis round trip inside the miss path is
how #1459 was made worse once already).

Three properties make it safe to put on the hot path:

1. **Only plain data may be shared.** `assert_plain_data` walks the value and
   refuses anything that is not None/bool/int/float/str/datetime/date/Decimal or
   a list/tuple/dict of those. A hydrated ORM row therefore CANNOT enter this
   cache. That is not a stylistic preference — #2107 (`DetachedInstanceError` on
   a cross-request cached ORM row) is a live P0 whose seven-day watch opened at
   T0 = 2026-08-24T17:23:50Z with zero days banked. This is the mechanical form
   of "we are not doing that again", and it is why `futures.market_load`
   (567-617ms of hydrated rows) was left on the table by this change.

   **LAT-P174 took `market_load` WITHOUT relaxing this rule** (#2143 residual,
   2026-08-31). An ORM row still cannot enter here; what enters is a plain
   table of the loaded COLUMN VALUES, and the hydrated objects are rebuilt per
   request as inert snapshots (`app/utils/futures_market_snapshot.py`). The
   refusal above is the reason that module exists, not an obstacle it went
   around: the guard is what forced the carrier to change.

2. **Copies in, copies out.** The stored artifact is deep-copied on store and on
   every read. The feed's display chain mutates items in place (`_rank_score`,
   bundling, pin flags), so handing out a reference would let one principal
   scribble on the next principal's cards. This is the same mutable-by-reference
   class as the C-2107-R1 `season_stats` P3 fixed earlier in this queue; that
   one was found by review, this one is closed by construction.

3. **Fail-open on the response, fail-closed on the sharing.** Every failure mode
   here — a non-plain value, a bad key, a lock timeout — degrades to "build it
   the way we build it today" and returns the caller's value. A cache that can
   500 the endpoint it was added to speed up is a net loss at any hit rate.

Singleflight is included because the production miss pattern is a BURST (one
burst supplied 13 of the 28 misses in the decontaminated headline window).
Without it, concurrent cold principals each pay the full build and the shared
cache saves nothing for exactly the requests that hurt most. The lock wait is
bounded, so a coalesced caller is never worse off than a caller that just built.

## The second tier (LAT-P103, #2143 residual, 2026-08-27)

#2203 fixed the *inert* principal — a fresh install now reads the anonymous
entry instead of building. It could not fix Alex: user 364 has 139 rows in the
30-day affinity window and 13 in the 14-day dismiss window, so his
`PersonalizationContext` is NOT structurally equal to a default one, the
short-circuit does not apply, and every open pays a build. #2203's own closing
paragraph names the remedy: *"That residual needs the principal-independent
stage artifacts to survive a cold worker — #2143's module is process-local by
design."* This is that change.

Process-local was never enough on its own. Production runs several web dynos at
`WEB_CONCURRENCY=2`, so an artifact built by one worker is invisible to every
other worker and to every worker that restarts. With a 60s TTL, a single
principal's request has a small chance of landing on the one worker that
happens to hold a warm copy; the other workers rebuild it from scratch. The
artifact is a pure function of principal-independent inputs — which means it
was always shareable *across processes*; the module simply had nowhere to put
it.

The paragraph above says this cache is "deliberately NOT Redis", and that
sentence is still right about the thing it was arguing against: a Redis round
trip on the HIT path. Nothing about that path changed. The tiering is:

    L1  process-local dict     read first, unchanged, zero added latency
    L2  Redis                  read ONLY when L1 misses and the alternative is
                               a 683-1249ms rebuild, bounded at 250ms
    L3  build

An L1 hit never touches Redis. An L1 miss trades a bounded ~1ms `GET` against
work measured at 683-1249ms per artifact. That is the same tiering
`candidate_base.py` already runs on this exact route, on this exact request.

Four properties keep the second tier from being able to serve a wrong answer:

4. **The wire format is exactly invertible.** `assert_plain_data` admits
   `datetime`, `date`, `Decimal` and `tuple`, and dict keys that are not
   strings — none of which survive a naive JSON round trip. So the codec tags
   them, and a payload the codec cannot represent is REFUSED for publication
   rather than published lossily. L1 (deepcopy) and L2 (encode/decode) must
   hand out the same object, or a request would silently get a different feed
   depending on which worker it landed on.

5. **The envelope carries its own key and is verified on read.** The Redis key
   is a digest, and a digest is a hash: two different cache keys COULD map to
   one Redis key. The envelope stores the original key's `repr` and a reader
   that does not match it treats the entry as a miss. A collision therefore
   costs a rebuild, never a wrong artifact.

6. **Age is bounded by the reader's wall clock, not only by Redis `EX`.** L1
   ages on `time.monotonic`, which is meaningless in another process, so the
   envelope carries `stored_wall` and the reader applies the same TTL it would
   apply locally. `EX` is the backstop, not the bound.

7. **Every L2 failure degrades to L1's behaviour.** A stall, a connection
   error, a malformed envelope, an over-cap payload, a codec refusal: each one
   returns the caller to "build it the way we build it today". A cache that can
   500 the endpoint it was added to speed up is a net loss at any hit rate —
   the second tier inherits that rule verbatim from the first.

Kill switches: `FEED_SHARED_BUILD_TTL_S=0` turns ALL sharing off process-wide
without a code change; every call then builds, exactly as before this module
existed. `FEED_SHARED_BUILD_CROSS_WORKER=0` turns off the Redis tier ALONE,
leaving the process-local tier exactly as it shipped in LAT-P084 — so a
rollback of this change needs no deploy and does not give back #2143's original
win.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import hashlib
import json
import logging

try:
    import orjson as _orjson
except ImportError:  # pragma: no cover
    _orjson = None
import os
import re
import time
import zlib
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Awaitable, Callable, Iterable, Iterator, Optional

logger = logging.getLogger(__name__)


class NotPlainData(TypeError):
    """A value (or a cache key) is not safe to share across requests."""


# The ONLY namespaces whose reuse may be named on the public `X-Feed-Shared`
# response header. A fixed allowlist of fixed strings — never a key, never a
# principal, never a query parameter. Anything else shares silently.
SHARED_ARTIFACT_NAMES: frozenset[str] = frozenset(
    {"concepts", "canonical_counts", "market_load", "sports_metadata"}
)

#: Per-namespace entry cap. Concepts key on (sport_filter, hour-bucket) and
#: canonical counts on a digest of the candidate key set, so the live cardinality
#: is small; the cap exists so an unexpected key explosion cannot grow a
#: process-global dict without bound.
MAX_ENTRIES_PER_NAMESPACE = 64

#: Namespaces whose entries are big enough that the count cap has to be a MEMORY
#: bound rather than a key-explosion backstop (LAT-P174).
#:
#: The default 64 is sized for artifacts of a few kilobytes. `market_load` holds
#: the loaded column values of the whole candidate base — measured at ~1.2 MB
#: encoded for 700 markets / 2,223 outcomes, and several times that as live
#: Python lists. Sixty-four of those is hundreds of megabytes on a dyno, so the
#: cap that is a formality for a small artifact is the whole safety property for
#: a large one.
#:
#: Six, because the live key cardinality is the number of distinct candidate
#: bases in flight within one TTL — one per `(sport_filter, static_tag_filter)`
#: shape the surfaces actually request — and an entry rotates when the base's ID
#: set changes. Undershooting costs a rebuild, which is exactly today's
#: behaviour; overshooting costs resident memory on the flagship route, which is
#: not recoverable by failing open.
MAX_ENTRIES_BY_NAMESPACE: dict[str, int] = {
    "market_load": 6,
    "sports_metadata": 6,
    "events_scored": 6,
    "sports_futures_scored": 6,
    "review_decisions": 4,
}

#: Namespaces whose L1 dict entries hold large nested graphs that would pin
#: tens of MB per worker; L1 stores zlib-compressed codec bytes instead of raw
#: Python object trees (``sports_metadata`` stays plain because integration
#: tests inspect ``_store["sports_metadata"]`` directly).
_COMPRESSED_L1_NAMESPACES: frozenset[str] = frozenset(
    {"market_load", "events_scored", "sports_futures_scored"}
)
_PREENCODED_PUBLISH_PAYLOAD_VAR: ContextVar[Optional[str]] = ContextVar(
    "pic_preencoded_publish_payload", default=None
)
_CROSS_WORKER_PAYLOAD_VAR: ContextVar[Optional[list[Optional[str]]]] = ContextVar(
    "pic_cross_worker_payload", default=None
)


@dataclass(frozen=True, slots=True)
class _CompressedL1Entry:
    """Compact compressed L1 carrier replacing large deep-copied Python graphs."""

    data: bytes


def _compress_l1_payload_str(payload_str: str) -> _CompressedL1Entry:
    return _CompressedL1Entry(
        zlib.compress(payload_str.encode("utf-8", "replace"), WIRE_COMPRESS_LEVEL)
    )


def _materialize_l1_value(value: Any) -> Any:
    if isinstance(value, _CompressedL1Entry):
        raw_bytes = zlib.decompress(value.data)
        if _orjson is not None:
            return decode_shared_payload(raw_bytes)
        return decode_shared_payload(raw_bytes.decode("utf-8"))
    return copy.deepcopy(value)

#: Default staleness bound. The concept build embeds `now`-derived text and pin
#: state, so the TTL is what bounds how wrong that can be. 60s is far below the
#: coarsest boundary those values move on (marquee pin windows are hours).
DEFAULT_TTL_S = 60.0

# --- LAT-P230 (#3144): the cadences a shared artifact's TTL is DERIVED from ---
#
# `market_load` died at 60s while its own KEY lived for ~120s, so the second half
# of every key generation was thrown away. Measured 2026-09-05 by the LAT-P229 gap
# sweep: the artifact shares at a 45s gap (4/4, zero pairs dropped) and not at 75s,
# and the cost tracks it directly — 2,632ms median elapsed shared against 5,140ms
# unshared.
#
# Both cadences are declared HERE, beside the TTL they bound, on the #2236
# precedent: that incident was a 120 in the beat file and a 60 in `feed_cache.py`
# with nothing comparing them, and a literal in one file would rebuild that
# arrangement exactly. `test_shared_artifact_total_age_lat_p230.py` reads the REAL
# beat schedule and fails if either drifts.
#: `precompute-discover-candidate-base`, `crontab(minute="*/2")`.
CANDIDATE_BASE_REPUBLISH_PERIOD_S = 120.0
#: `poll_live_prediction_markets`, `schedule: 120.0`.
LIVE_MARKET_POLL_PERIOD_S = 120.0


def market_load_ttl_ceiling_s() -> float:
    """The longest TTL `market_load` may be given before it buys nothing.

    Two independent bounds, and the TTL must respect the tighter of them:

    * `CANDIDATE_BASE_REPUBLISH_PERIOD_S` — the artifact's key is a membership
      digest of the candidate base. Past one republish period the key rotates,
      so a longer TTL holds entries nobody will ask for again. Against a
      six-entry cap that is not merely wasteful, it EVICTS live ones.
    * `LIVE_MARKET_POLL_PERIOD_S` — past it the artifact would be staler than
      the source's own update cadence, which is the point where a cache stops
      being a copy of the data and starts being a different answer.

    The two agreeing on 120s is the reason to trust the number; neither was
    chosen for being round.

    A function and not a bare `assert` at import time for the reason
    `live_republish_headroom_s()` gives: a guard should FAIL loudly and by name
    rather than take the web dyno down.
    """
    return min(CANDIDATE_BASE_REPUBLISH_PERIOD_S, LIVE_MARKET_POLL_PERIOD_S)


#: Per-namespace TTL default, for artifacts whose key outlives `DEFAULT_TTL_S`.
#: `market_load`'s value is DERIVED — see `market_load_ttl_ceiling_s()`.
TTL_S_BY_NAMESPACE: dict[str, float] = {"market_load": 120.0}


def market_load_ttl_headroom_s() -> float:
    """Slack in the LAT-P230 invariant. Negative means it is violated.

        TTL_S_BY_NAMESPACE["market_load"] <= market_load_ttl_ceiling_s()

    Whoever next shortens either cadence will be editing this function's
    neighbours, and the guard test fails if they do not also lower the TTL.
    """
    return market_load_ttl_ceiling_s() - TTL_S_BY_NAMESPACE["market_load"]


# --- LAT-P261 (#3904): a COUNTED artifact may not spend the whole ceiling -----
#
# LAT-P230 made artifact age COUNT against the #2216 live ceiling. It never
# bounded how much of that ceiling one artifact is allowed to eat, and the answer
# was "all of it": `DEFAULT_TTL_S` is 60.0 and the ceiling is 60. So at the end
# of every generation of `concepts` / `canonical_counts` the headroom is zero,
# `routes/feed.py` takes the CERT-1864 refusal branch, and the build is thrown
# away — the caller gets a truthful but EMPTY page and the warm rail reports
# `outcome: empty` and publishes nothing.
#
# MEASURED ON PRODUCTION, 2026-09-08 09:12-10:02Z, 182 forced builds on a novel
# `limit` (a novel response-cache key, same code path, same shared artifacts):
#
#     5/182 = 2.7% returned `X-Feed-Cache: unavailable`,
#     `cache.reason: input_age_ceiling`, ZERO items, `total_age_ceiling` in
#     X-Feed-Stages, `build_quality` complete — a blank Discover front page.
#     `concepts` was consumed on 5/5. 51% of builds carried an artifact age
#     above the bound this function sets; the age at the ceiling check ran
#     min 0s, p50 40s, p90 55s, max 60s, on a payload that was live 182/182.
#
# Five events is small — read 2.7% as roughly 1-6%, not as three significant
# figures. What the five DO establish, because each carries the full diagnostic
# signature above, is that the mechanism is real, is firing on production, and
# produces a blank front page rather than a slow one.
#
# ⚠️ READ `cache.stale_ttl_seconds`, NOT `cache.ttl_seconds`. Only the stale TTL
# is the raw headroom. The fresh TTL is additionally clamped by
# `FEED_RESPONSE_TTL_LIVE_SECONDS` (30), so it SATURATES: every artifact younger
# than 30s reads back as exactly 30 and a naive `60 - ttl_seconds` invents a
# floor at 30s that is an artifact of the instrument, not of the fleet.
#
# and it is the same event the warm rail counts as `empty` on 13-17% of passes
# per shape (#3904's own table), which is what opens the mirror holes #3827 was
# chasing.
#
# 🔴 THE SYMMETRY IS THE RULE, and it is the thing to keep. A namespace either
# has its age COUNTED against the live ceiling or it does not:
#
#   * counted (everything not in `LIVENESS_INERT_NAMESPACES`) — then its TTL
#     must fit UNDER the ceiling with room for the build that consumes it, or it
#     can refuse the very page it exists to make faster;
#   * not counted (`market_load`) — then its own cadence bounds it and
#     `market_load_ttl_ceiling_s()` is that bound. It is deliberately NOT
#     clamped here: clamping an artifact whose age nobody counts would undo
#     LAT-P230's ship for no correctness gain at all.
#
# Neither half held for `concepts` / `canonical_counts`: their age was counted
# AND they were free to spend every second of the ceiling.
def live_artifact_ttl_ceiling_s() -> float:
    """The longest TTL an artifact whose age is COUNTED may be given.

    Derived, not chosen, from two constants that are already declared and
    already guarded in `feed_cache` — on the same reasoning as
    `market_load_ttl_ceiling_s()`, and for the same reason as #2236: a literal
    here would be a fourth number nobody compares to the other three.

    The refusal at `routes/feed.py` fires once
    ``live_total_age_headroom_s(age) <= 0``, and that function rounds the age UP,
    so the true trigger is ``age > CEILING - 1``. The age it is handed is the
    age at the CHECK, which is the age at consumption plus however long the rest
    of the build took::

        artifact_age_at_check  <=  TTL + (consumption -> ceiling check)

    The only hard bound in the system on that span is the live rail's own pass
    budget — `_prewarm_feed_shape` runs the route under
    ``asyncio.wait_for(timeout=FEED_LIVE_REPUBLISH_BUDGET_S)``, so a build that
    reaches the ceiling check at all took less than it. Hence::

        TTL + FEED_LIVE_REPUBLISH_BUDGET_S <= FEED_RESPONSE_STALE_TTL_LIVE_SECONDS - 1

    Conservative in the safe direction twice over: it charges every build the
    WHOLE pass budget when the measured span is ~1-3s, and it spends a whole
    second on a rounding term worth at most one. Both make the bound smaller.

    WHAT THIS BUYS, AND ITS EXACT SCOPE — stated so it can be checked rather than
    believed, because "no more refusals" would be a bigger claim than the
    arithmetic supports (CERT-2242 follow-up `LAT-P261-REQUEST-BUDGET-PARITY`).

    Guaranteed: **any build that completes within `FEED_LIVE_REPUBLISH_BUDGET_S`
    cannot be refused for artifact age.** That covers the live republish rail by
    construction — `_prewarm_live_feed_shapes` passes a deadline bounded by that
    constant — which is the rail whose passes must publish for the mirror to
    survive, and it is the rail #3904 is about.

    NOT guaranteed, deliberately, and here is each one's arithmetic:

    * **The request path** budgets `request_cache.FEED_TOTAL_BUDGET_MS` (25s,
      env-overridable), spent at `routes/feed.py:2074`. `39 + 25 = 64`, so a
      request build that spends its WHOLE budget can still land over the ceiling.
      Covering it would need `60 - 25 - 1 = 34`.
    * **The 120s warm rail** budgets `FEED_PREWARM_PASS_BUDGET_S` (80s), so a
      shape that turns out live and spends it can too. Covering THAT would need a
      negative TTL: `60 - 80 - 1 < 0`. It cannot be covered at any bound.

    That last line is why this is scoped rather than universal — **no single TTL
    can guarantee every path**, so the bound is set against the rail whose passes
    must publish for the mirror to survive, which is the rail #3904 is about.
    Widening it toward 34 would buy the request path a guarantee it does not need
    and still leave the 80s rail uncovered.

    And neither gap is one to close by widening at all: a live page assembled over
    forty-odd seconds genuinely IS too stale to serve, which is what #2216 says.
    Both are also far outside measured behaviour — 182 production builds ran
    p50 1.19s / p95 1.92s / max 7.89s against the 20s this bound charges them, so
    the worst build actually observed lands at `39 + 7.89 = 47s` against a 59s
    trigger. The blank pages this ship removes were never caused by slow builds;
    they were caused by the artifact reaching 60s on its own.

    It also says nothing about `timeout`/`error`/`no_key`, which are different
    outcomes with different causes, and it does not touch the ceiling itself —
    #2216 and CERT-1864 are unchanged. The refusal stays exactly as correct as it
    was; what changes is that the system stops manufacturing the condition that
    trips it.

    WHAT IT COSTS. `concepts` rebuilds ~1.5x as often. LAT-P104 recorded that
    stage at 865-1249ms, but that number is from 2026-08 and is NOT today's: in
    the 182 production builds measured for this ship the `concepts` stage never
    once exceeded 103ms, so the cost being bought here is a fraction of what the
    older figure would suggest. (Quoted rather than dropped because the two are
    worth comparing — but do not spend the old number as if it were current.)
    That cost is paid once per generation FLEET-WIDE, not per request —
    `get_or_build` holds a per-key lock — and the live rail alone
    consumes these artifacts every `FEED_LIVE_REPUBLISH_PERIOD_S`, far inside
    this TTL, so the sharing LAT-P229 measured is not affected. `CLOCK_BUCKET_S`
    is 3600, so no key rotates faster than this and LAT-P104's "the key never
    discards a fresh entry" is untouched.

    A function and not a bare `assert` at import time, for the reason
    `live_republish_headroom_s()` gives: a guard should FAIL loudly and by name
    rather than take the web dyno down.
    """
    from app.utils.feed_cache import (
        FEED_LIVE_REPUBLISH_BUDGET_S,
        FEED_RESPONSE_STALE_TTL_LIVE_SECONDS,
    )

    return float(
        FEED_RESPONSE_STALE_TTL_LIVE_SECONDS
        - FEED_LIVE_REPUBLISH_BUDGET_S
        - _LIVE_CEILING_ROUNDING_RESERVE_S
    )


#: The one second `live_total_age_headroom_s()` spends rounding the age UP.
#: Named rather than inlined so the next reader of the arithmetic above can see
#: which term is the `math.ceil` and which are real cadences.
_LIVE_CEILING_ROUNDING_RESERVE_S = 1


def live_artifact_ttl_headroom_s(namespace: str) -> float:
    """Slack in the LAT-P261 bound for `namespace`. Negative means it is violated.

    Reads the TTL the namespace would actually be GIVEN, so an operator override
    or a future entry in `TTL_S_BY_NAMESPACE` is measured rather than assumed —
    the failure mode `market_load_ttl_headroom_s()` was written against, one
    namespace over.
    """
    if namespace in LIVENESS_INERT_NAMESPACES:
        return float("inf")
    return live_artifact_ttl_ceiling_s() - shared_build_ttl_s(namespace)


#: The clock-bucket width for a shared key that carries one (LAT-P104).
#:
#: **A key that rotates faster than the TTL discards entries that are still
#: fresh.** The concept key bucketed on 30s against this 60s TTL, so the fleet
#: rebuilt a 865-1249ms stage TWICE per TTL when once is the floor. The natural
#: experiment is already in LAT-P103's production read: across the same ten cold
#: requests, `canonical_counts` — which carries no clock component at all —
#: was reused 10/10, and `concepts` — which carried the 30s bucket — 6/10.
#:
#: **Why a bucket at all, rather than letting the TTL be the only bound.** Its
#: remaining job is BOUNDARY ALIGNMENT, not staleness: an entry is served only
#: while `age < TTL` *and* the bucket has not turned, so staleness is already
#: `min(TTL, bucket)` and the TTL binds at any width >= 60s. What the bucket
#: still buys is that the key turns AT a content boundary instead of up to a
#: TTL after it.
#:
#: **Why an hour.** Every `now`-derived branch in the concept build sits on a
#: grid no finer than 12 hours, and all three are enumerated rather than
#: assumed — `_score_event_concept` and `_concept_headline` read `now.date()`,
#: and `marquee_pin_state`'s windows open at UTC midnight and expire at UTC
#: 12:00 (`list_all_concepts`, the fourth input, takes no clock at all). An
#: hourly bucket lands exactly on all of them. `test_feed_concept_stage_key_
#: bucket_p104.py` executes that enumeration, so an hour-granularity branch
#: added later goes red here rather than shipping stale text.
#:
#: **Why not 12 hours, which those same boundaries would permit.** The rebuild
#: rate is `1/TTL + 1/bucket`, so once the bucket clears the TTL the TTL
#: dominates and 12h saves under 2% over 1h. Against that: `datetime.timestamp()`
#: reads a NAIVE datetime as local time, and every zone this product runs in is
#: a whole number of hours from UTC — so an hourly grid stays aligned under that
#: mistake and a 12-hour grid silently would not.
CLOCK_BUCKET_S = 3600

#: How long a coalesced caller waits for the in-flight build before giving up
#: and building for itself. A waiter must never end up SLOWER than a solo
#: builder, and a shared build that wedges must not wedge the endpoint.
LOCK_WAIT_S = 8.0

# --------------------------------------------------------------------------
# cross-worker tier (LAT-P103)
# --------------------------------------------------------------------------

#: Which tier served a reused artifact. A CLOSED vocabulary, because these
#: strings reach a public response header — the point of naming the tier at all
#: is that "the share still works" and "the share still works ACROSS WORKERS"
#: are different claims and only the second one closes #2143's residual.
SHARED_TIER_LOCAL = "local"
SHARED_TIER_CROSS_WORKER = "cross_worker"
SHARED_TIER_NAMES: frozenset[str] = frozenset(
    {SHARED_TIER_LOCAL, SHARED_TIER_CROSS_WORKER}
)

#: Redis key prefix. The version segment is bumped whenever the envelope or the
#: wire codec changes shape, so a deploy that changes either cannot read a
#: predecessor's entries — the old keys simply expire under their own `EX`.
REDIS_KEY_PREFIX = "feed:pic:v2"

#: Bounds on the Redis hop. Deliberately tighter than the shared 600ms
#: `REQUEST_REDIS_OP_DEADLINE_MS`: this hop is speculative (it is trying to
#: AVOID work, and losing it only costs the work we were going to do anyway),
#: so it must fail fast rather than add a visible tax to the miss path.
REDIS_READ_DEADLINE_MS = 250
REDIS_PUBLISH_DEADLINE_MS = 250

# --- LAT-P221 (#2971): ONE CAP WAS SERVING TWO UNRELATED BOUNDS -------------
#
# A single `MAX_ENVELOPE_BYTES = 2 MB` was checked against the JSON envelope and
# used as both "how long may the decode hold the GIL" and "how much of Redis may
# one artifact occupy". Those are different quantities with different units, and
# conflating them is what silently un-shared the feed's most expensive artifact.
#
# MEASURED IN PRODUCTION, 2026-09-04. The `market_load` snapshot — the hydrated
# Discover candidate base — encodes to a **2.79 MB envelope** (700 markets /
# 6,904 outcomes, sized with this module's own codec on real sampled rows). So
# `_publish_cross_worker` refused it on EVERY build, and the artifact never left
# the worker that made it. Production agreed: `x-feed-shared` listed
# `canonical_counts,concepts` and never `market_load`, and the only reuse ever
# observed for it was `x-feed-shared-tier: local`.
#
# The cost of that refusal is the whole cold feed. `futures.market_load` is
# 692-775 ms of a 1,537-1,982 ms cache-miss request; on the requests that did
# reuse it from L1 the same stage cost 68-71 ms and the whole request cost
# 735-774 ms. 47% of production feed requests miss.
#
# It rotted rather than broke: LAT-P174 sized this artifact at ~1.2 MB for 2,223
# outcomes. The outcome population is now 6,904 — 3.1x — and nothing compared
# the artifact against its own cap. `test_market_load_publishes_at_production_scale`
# is that comparison, and it is why this cannot rot again in silence.
#
#: The DECODE bound: how much JSON one reader may parse in one go. The parse
#: holds the GIL for its whole C-level run (gotcha #38), so this is an
#: event-loop-stall budget, not a memory budget. Measured on the real artifact:
#: decompress + `json.loads` + `_decode` costs ~10.4 ms/MB, so 6 MB is ~62 ms
#: locally and ~150 ms on a Standard-2X dyno — weighed, as LAT-P103 requires,
#: not against a hit but against the 692-775 ms rebuild it replaces, which holds
#: the GIL longer than the parse does. Enforced on BOTH sides: the publisher
#: refuses to write more than this, and `wire_decode` refuses to inflate past it
#: so a foreign or corrupt entry cannot stall a worker either.
MAX_ENVELOPE_BYTES = 6 * 1024 * 1024

#: The STORAGE bound: how much of Redis one artifact may occupy. Redis is a
#: shared 100 MB LRU — Celery's state lives in the same instance — so an
#: artifact that fits the decode budget can still be antisocial. This keeps the
#: old 2 MB number, because 2 MB was always the defensible answer to THIS
#: question; it was only ever the wrong answer to the other one.
MAX_STORED_BYTES = 2 * 1024 * 1024

#: The stored wire form is a zlib stream, not the raw JSON. Level 1, because the
#: ratio is what matters and the last 20% of it is not worth 2x the CPU:
#: measured on the real `market_load` envelope, L1 gives 4.2x (2.79 MB -> 0.59 MB)
#: for 9.3 ms compress / 1.9 ms decompress, against L6's 5.0x for 20.6 ms.
#: Compression is what lets the storage bound stay at 2 MB while the decode bound
#: rises — the artifact's Redis footprint goes DOWN, not up.
WIRE_COMPRESS_LEVEL = 1

_PLAIN_SCALARS = (bool, int, float, str, datetime, date, Decimal)
_MAX_DEPTH = 16

# --- LAT-P273 (#2143 residual): THE SAFETY CAP MUST NOT BITE BEFORE THE WIRE --
#
# This was 200,000, and at 200,000 it was the FIRST of the three caps to fire on
# `market_load` — the one artifact any of them actually governs in production.
# Measured 2026-09-18 on `test_feed_market_load_fits_the_shared_wire_lat_p221`'s
# fixture, against a live population of 9,326 candidate-base outcomes:
#
#     outcomes    nodes     envelope       cap reached
#      9,326    156,690     3.77 MB        (today)
#     12,421    200,000     4.70 MB        node cap
#     17,631    272,886     6.29 MB        MAX_ENVELOPE_BYTES
#
# Those two failures are not interchangeable. A BYTE breach stops the Redis
# publish: the artifact still lands in L1, a warm worker still reuses it, and
# `cross_worker_publish_refused` counts it PER NAMESPACE, which
# `/api/admin/shared-build-stats` computes into `publish_refused_namespaces`. A
# NODE breach raises inside `get_or_build` before the `entries[key] = ...` store,
# so the artifact is not cached at all, local tier included, on every single
# build — and the only trace is a `logger.warning` plus a namespace-less
# top-level `refused` counter. The failure with no instrument was arriving 5,210
# outcomes first, and the population moved 6,904 -> 9,326 in the fortnight to
# 2026-09-18.
#
# "Narrow the row form", which is this module's answer to a byte breach, is not
# available for a node count: nodes are scalars, `market_load` is a table of
# (rows x columns) scalars with every column load-bearing, and column-major,
# compaction and a tighter text form all leave the cell count identical.
#
# So the number is re-derived from what it actually bounds — the cost of
# `assert_plain_data`'s walk — rather than left where it happened to be.
# Measured on the same fixture, ~0.13 us/node: 15.7 ms at 122,749 nodes, 32.0 ms
# at 250,045. The `json.dumps` of the SAME value, which `MAX_ENVELOPE_BYTES`
# already permits, costs 45.3 ms and 59.9 ms on those two shapes — the walk is
# 2-3x cheaper than the dump it was capping tighter than. Weighed as LAT-P103
# requires, not against a hit but against the rebuild it protects: unshared
# `futures.market_load` measured 1,037 ms against 105 ms reused (#2143, lat520).
#
# 300,000: above the 272,886 that `MAX_ENVELOPE_BYTES` admits, so the loud,
# partial, per-namespace failure always fires first; ~39 ms of walk here, ~100 ms
# on a Standard-2X dyno, against the ~930 ms that breaching it silently forfeits
# on every cold `/api/feed`. Recursion is safe at any node count — the walk's
# depth is bounded by `_MAX_DEPTH`, not by the number of cells.
#
# 🔴 THIS IS THE SAFETY BOUND, NOT THE GROWTH ALARM. "The artifact is getting
# big" is a different question with a different answer, and the guard file keeps
# the old 200,000 under its own name (`NODE_GROWTH_ALARM`) to ask it — written
# as a constant rather than a fraction of this one, precisely so that raising
# this number can never be a way of quieting that one.
#
# ── 2026-09-18, SAME DAY: the compact codec moves this again, and NARROWS the
#    argument above rather than repeating it ──────────────────────────────────
#
# 300,000 was set against a decode budget that admitted 18,839 outcomes. The
# compact scalar tags took the envelope to 0.722x, so the SAME 6 MB now admits
# 29,869 outcomes — and 29,869 outcomes is 444,271 nodes. The ordering invariant
# (`test_the_node_cap_never_refuses_what_the_decode_budget_accepts`) therefore
# broke in the direction it was written to catch: narrowing the wire lets more
# rows through the byte cap, while the walk that the node cap bounds does not
# shrink at all, because nodes are scalars and the codec does not touch them.
#
# So it goes to 500,000, and the honest part is that the margin it rests on is
# THINNER than the one recorded above. Re-measured on the re-pointed fixture,
# with `_MAX_NODES` lifted for the probe so the scales being priced are the ones
# the cap refuses:
#
#     outcomes    nodes     walk      encode (the dump)    dump/walk
#      9,325    156,640    25.6 ms         34.3 ms           1.3x
#     18,000    278,141    46.2 ms         65.8 ms           1.4x
#     28,000    418,138    63.5 ms         86.5 ms           1.4x
#     29,869    444,271    59.0 ms         72.1 ms           1.2x   <- the crossing
#
# The recorded 2-3x is now 1.2-1.4x, and this change is the reason: the encode is
# exactly what got cheaper. The DIRECTION still decides it — the walk is never
# the most expensive thing done to the value, because `_publish_cross_worker`
# encodes before either cap is consulted, so refusing at the walk saves work the
# caller has already spent. But a future narrowing of the wire would eventually
# invert this, and at that point the answer is chunking the publish, not another
# raise here. Whoever reads this next: re-run the table before moving the number.
#
# WHY 500,000 AND NOT 450,000, which also holds today. 450,000 clears the 444,271
# by 1.3%, and the note this block replaces says in as many words that a thin
# margin here is what goes red the moment the outcome row grows a column back.
# One column per outcome at this scale is ~30,000 nodes, so 450,000 would be
# re-broken by the very next one; 500,000 absorbs it. That is the whole argument
# and it is arithmetic, not taste.
#
# `NODE_GROWTH_ALARM` is untouched at 200,000 and is now the FIRST of the three
# alarms to fire (~11,900 outcomes, against the byte alarm's ~17,500) — which is
# the anti-ratchet working: this raise bought no silence.
_MAX_NODES = 500_000

_KEY_SCALARS = (bool, int, float, str)


# --------------------------------------------------------------------------
# guards
# --------------------------------------------------------------------------


def assert_plain_data(value: Any) -> int:
    """Raise `NotPlainData` unless `value` is safe to hold across requests.

    "Safe" means: no ORM instances, no live sessions, no objects with identity
    or lazy-loading behaviour — only inert data a JSON encoder would accept
    (plus datetime/date/Decimal, which the feed's own card dicts carry).

    Returns the number of nodes walked. LAT-P274: the walk has always had to
    count (that is how `_MAX_NODES` is enforced) and always threw the count
    away, which left every size guard over this cache depending on a constant
    someone had to re-measure by hand. Returning it costs nothing and is the
    only production-truthful answer to "how big is this artifact now?".
    Callers that ignore the return are unaffected.
    """
    nodes = 0

    def _walk_fast(node: Any, depth: int) -> None:
        nonlocal nodes
        nodes += 1
        if nodes > _MAX_NODES or depth > _MAX_DEPTH:
            raise NotPlainData("bounds")
        if node is None or isinstance(node, _PLAIN_SCALARS):
            return
        if isinstance(node, dict):
            for k, v in node.items():
                if k is not None and not isinstance(k, _KEY_SCALARS):
                    raise NotPlainData("key")
                if v is None or isinstance(v, _PLAIN_SCALARS):
                    nodes += 1
                    if nodes > _MAX_NODES or depth + 1 > _MAX_DEPTH:
                        raise NotPlainData("bounds")
                else:
                    _walk_fast(v, depth + 1)
            return
        if isinstance(node, (list, tuple)):
            for v in node:
                if v is None or isinstance(v, _PLAIN_SCALARS):
                    nodes += 1
                    if nodes > _MAX_NODES or depth + 1 > _MAX_DEPTH:
                        raise NotPlainData("bounds")
                else:
                    _walk_fast(v, depth + 1)
            return
        raise NotPlainData("type")

    def _walk_with_path(node: Any, depth: int, path: str, counter: list[int]) -> None:
        counter[0] += 1
        if counter[0] > _MAX_NODES:
            raise NotPlainData(f"value too large to validate at {path}")
        if depth > _MAX_DEPTH:
            raise NotPlainData(f"value nested deeper than {_MAX_DEPTH} at {path}")
        if node is None or isinstance(node, _PLAIN_SCALARS):
            return
        if isinstance(node, dict):
            for k, v in node.items():
                if k is not None and not isinstance(k, _KEY_SCALARS):
                    raise NotPlainData(f"dict key of type {type(k).__name__} at {path}")
                _walk_with_path(v, depth + 1, f"{path}[{k!r}]", counter)
            return
        if isinstance(node, (list, tuple)):
            for i, v in enumerate(node):
                _walk_with_path(v, depth + 1, f"{path}[{i}]", counter)
            return
        raise NotPlainData(
            f"{type(node).__name__} at {path} is not shareable across requests"
        )

    try:
        _walk_fast(value, 0)
    except NotPlainData:
        _walk_with_path(value, 0, "value", [0])
        raise
    return nodes


def assert_shared_key(key: Any) -> None:
    """Raise `NotPlainData` unless `key` is a tuple of hashable scalars.

    The cache cannot know what a principal IS — but a user object, a session
    dict, or a `PersonalizationContext` would all have to be smuggled in as a
    non-scalar, and this refuses all of them. It is a structural bound on the
    only way principal identity could reach a key by accident.
    """
    if not isinstance(key, tuple):
        raise NotPlainData(f"shared key must be a tuple, got {type(key).__name__}")

    def _walk(node: Any, depth: int) -> None:
        if depth > 4:
            raise NotPlainData("shared key nested too deeply")
        if node is None or isinstance(node, _KEY_SCALARS):
            return
        if isinstance(node, tuple):
            for v in node:
                _walk(v, depth + 1)
            return
        raise NotPlainData(
            f"{type(node).__name__} is not allowed in a shared cache key"
        )

    _walk(key, 0)


def _parse_ttl(raw: Optional[str]) -> Optional[float]:
    """`raw` as a non-negative TTL, or `None` if it is absent or unparseable.

    `None` rather than a fallback value so the caller can tell "not set" from
    "set to something", which is the whole of the precedence order below. An
    unparseable value reads as absent so a typo falls through to the next rule
    rather than to zero, which would silently disable the cache.
    """
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return None


def _namespace_ttl_env(namespace: str) -> str:
    """The per-namespace TTL env var name, e.g. `FEED_SHARED_BUILD_TTL_S_MARKET_LOAD`."""
    return f"FEED_SHARED_BUILD_TTL_S_{namespace.upper()}"


def shared_build_ttl_s(namespace: Optional[str] = None) -> float:
    """The staleness bound for `namespace`, in seconds. 0 disables sharing.

    Was one number for every namespace until LAT-P230. `market_load`'s key
    outlives `DEFAULT_TTL_S` by 2x, so one process-wide number meant the flagship
    artifact was thrown away halfway through its own key's life.

    Precedence, in order, and the order is the whole contract:

    1. ``FEED_SHARED_BUILD_TTL_S=0`` — the operator kill switch, and it stays
       ABSOLUTE. A per-namespace default that could outlive it would mean the one
       lever that turns sharing off no longer turns sharing off.
    2. ``FEED_SHARED_BUILD_TTL_S_<NAMESPACE>`` — a per-namespace operator override.
    3. ``FEED_SHARED_BUILD_TTL_S`` — an explicit process-wide operator choice binds
       every namespace, including ones carrying a built-in default. An operator who
       sets the global expects it to bind, and a built-in that quietly outranked it
       would be a lever that lies.
    4. ``TTL_S_BY_NAMESPACE[namespace]`` — the built-in per-namespace default.
    5. ``DEFAULT_TTL_S``.

    LAT-P261 (#3904) then applies `live_artifact_ttl_ceiling_s()` as a CLAMP over
    2-5, for any namespace whose age is counted against the live ceiling. It is
    not a sixth precedence level and it is not a preference: it can only ever
    SHORTEN, which is the same discipline `feed_response_cache_ttls()` applies to
    the ceiling itself. An operator may still turn sharing off or shorten it —
    every lever that made things safer still works — they simply cannot lengthen
    a counted artifact past the point where it refuses the page it feeds. The
    kill switch keeps outranking everything, including this.

    Called with no `namespace` it is the process-wide value, byte-identical to the
    pre-LAT-P230 behaviour and deliberately UNCLAMPED — which is what
    `clock_bucket_s()` still wants. That call is asking "how wide is the bucket",
    not "how long may this artifact live", and no artifact is ever handed this
    answer: every `get_or_build` passes its namespace.
    """
    global_raw = os.environ.get("FEED_SHARED_BUILD_TTL_S")
    global_ttl = _parse_ttl(global_raw)

    # (1) The kill switch, before anything else can outrank it.
    if global_ttl == 0.0:
        return 0.0

    resolved: float
    if namespace is not None and (
        (namespace_ttl := _parse_ttl(os.environ.get(_namespace_ttl_env(namespace))))
        is not None
    ):
        resolved = namespace_ttl  # (2)
    elif global_ttl is not None:
        resolved = global_ttl  # (3)
    elif namespace is not None and namespace in TTL_S_BY_NAMESPACE:
        resolved = TTL_S_BY_NAMESPACE[namespace]  # (4)
    else:
        resolved = DEFAULT_TTL_S  # (5)

    # LAT-P261: the clamp. `LIVENESS_INERT_NAMESPACES` is defined further down
    # the module and read here at CALL time, never at import time.
    if namespace is not None and namespace not in LIVENESS_INERT_NAMESPACES:
        return min(resolved, live_artifact_ttl_ceiling_s())
    return resolved


def clock_bucket_s() -> float:
    """The clock-bucket width to key on, never finer than the live TTL.

    `CLOCK_BUCKET_S` is the chosen width; this clamp is what makes "the key
    never discards a fresh entry" hold BY CONSTRUCTION rather than by an
    assertion a reviewer has to notice. `FEED_SHARED_BUILD_TTL_S` can be raised
    at runtime with no deploy, and the one thing that must not happen when it is
    is the defect LAT-P104 removed coming back one env var later.

    Widening the bucket past the TTL is free: staleness is `min(TTL, bucket)`,
    so the TTL keeps binding and only the wasted rotation goes away.
    """
    return max(float(CLOCK_BUCKET_S), shared_build_ttl_s())


def cross_worker_enabled() -> bool:
    """Whether the Redis tier is live, from `FEED_SHARED_BUILD_CROSS_WORKER`.

    Default ON — this IS the ship, so it must not need a config var set at
    deploy to take effect. Only an explicit "0"/"false"/"off" disables it, and
    doing so leaves the process-local tier exactly as LAT-P084 shipped it.
    """
    raw = os.environ.get("FEED_SHARED_BUILD_CROSS_WORKER")
    if raw is None:
        return True
    return raw.strip().lower() not in {"0", "false", "off", "no"}


# --------------------------------------------------------------------------
# wire codec — exactly invertible over the plain-data type space
# --------------------------------------------------------------------------
#
# `assert_plain_data` admits four things JSON cannot represent: `datetime`,
# `date`, `Decimal`, and `tuple` — plus dicts whose keys are not strings. The
# process-local tier round-trips all of them for free (it deepcopies). If the
# Redis tier lost them, one principal would get `datetime` and the next would
# get `str` for the same artifact, depending on which worker answered. That is
# a WORSE failure than not sharing at all, because it is invisible.
#
# So: tag them, and refuse to publish anything the codec cannot represent. The
# codec is the inverse of itself by construction and `test_..._cold_worker.py`
# proves it over the whole admitted type space, including the sentinel-key
# escape hatch below.
#
# ── LAT-P221 next ship (2026-09-18): THE TAG WAS THE ARTIFACT ────────────────
#
# The three SCALAR tags used to be two-key dicts, and that is where
# `futures.market_load` — the biggest shared artifact we have — was spending its
# wire. `{"__pic__":"dec","v":"0.155000"}` is 32 bytes to express 8 characters,
# and it is nested inside the envelope as a JSON *string*, so every quote is
# escaped on the way out and the real cost is 44. The outcome row carries SIX
# `Decimal` columns (`current_probability`, `probability_change_24h`,
# `opening_probability`, `calibration_probability`, `current_yes_bid`,
# `current_yes_ask`) over ~9,300 outcomes.
#
# So a scalar tag is now a PREFIXED STRING: `"~D0.155000"`, 14 bytes escaped.
# Measured on the LAT-P221 production-shape fixture, same seed, same run:
#
#     envelope        3,785,526 B -> 2,734,169 B   (0.722x, -27.8%)
#     per outcome         259.7 B ->     157.5 B   (-39%)
#     per market        1,922.0 B ->   1,790.5 B   (-7%)
#     stored (zlib)   1,069,487 B -> 1,007,473 B   (0.942x — see below)
#     inflate + parse      20.9 ms ->     11.5 ms   (-45%, and it holds the GIL)
#
# The last two lines are the point and the caveat. STORAGE barely moves, because
# zlib was already eating the repetition — a tag repeated 56,000 times is the
# most compressible thing on the wire. What it could not eat is the DECODE: the
# reader inflates and then parses the whole thing, and `json.loads` holds the GIL
# for the entire C-level parse (gotcha #38), so those 9.4 ms are 9.4 ms the
# worker's event loop is stopped on every cross-worker read. Compression hid the
# cost exactly where it was cheapest to look.
#
# WHY A PREFIXED STRING AND NOT A SHORTER KEY. `{"~":"dec","v":…}` would have
# saved 6 bytes of the 22 and kept the shape; the string form saves 20 because it
# deletes the dict, both its keys, and (escaped) eight of its quotes. The cost is
# that the codec now has to reserve a prefix in the STRING space rather than the
# dict-key space, so a genuine string that starts with `~` is escaped by doubling
# it. That keeps the codec a bijection over the whole string space — which is the
# only thing that licenses this at all — and costs one byte on a string shape we
# do not have. `test_a_payload_whose_strings_start_with_the_scalar_sentinel...`
# is the guard.
#
# DICT KEYS ARE NOT TOUCHED, in either direction, and that is load-bearing: the
# decoder never walks a key, so a key that starts with `~` needs no escape and
# gets none. The `map`/`tup` tags keep the old dict form — they are rare, a list
# form would be ambiguous against a data list, and neither is where the bytes are.
#
# ROLLOUT. `WIRE_ENVELOPE_VERSION` goes to 2 in the same commit, so a worker
# running either build reads only its own wire and a mixed fleet cannot produce
# the invisible failure at the top of this block. The cost is one TTL of extra
# rebuilds per namespace at release, which is what a cold worker already does.

_TAG = "__pic__"

#: The scalar sentinel. One byte in JSON (a control character would be ``,
#: six), and `~` leads no string this codec has ever been handed.
_SCALAR = "~"
_SCALAR_DATETIME = "T"
_SCALAR_DATE = "E"
_SCALAR_DECIMAL = "D"


#: Bumped whenever the CODEC changes shape, so the two builds of a mid-release
#: fleet read only their own wire. A reader that met a wire it half-understood
#: would produce the invisible failure this whole block is about; a reader that
#: declines one simply rebuilds, which is what a cold worker does anyway.
#:
#: v1 — scalar tags as two-key dicts (`{"__pic__":"dec","v":"0.15"}`).
#: v2 — scalar tags as prefixed strings (`"~D0.15"`), LAT-P221's next ship.
WIRE_ENVELOPE_VERSION = 2


class _CodecRefused(TypeError):
    """A value cannot be represented on the wire without loss."""


def _encode_key(key: Any) -> Any:
    """Encode one dict key. Keys are scalars (`assert_plain_data` enforces it)."""
    if key is None or isinstance(key, (bool, int, float, str)):
        return key
    raise _CodecRefused(f"dict key of type {type(key).__name__}")


def _decode_key(key: Any) -> Any:
    return key


def _encode(node: Any) -> Any:
    if node is None or isinstance(node, (bool, int, float)):
        return node
    if isinstance(node, str):
        # The only string the wire cannot carry as itself is one that would read
        # back as a scalar tag. Doubling is the escape, and it is checked before
        # anything else because strings are most of the nodes.
        return _SCALAR + node if node.startswith(_SCALAR) else node
    # `datetime` is a subclass of `date`, so it MUST be tested first or every
    # timestamp comes back with its time-of-day silently truncated.
    if isinstance(node, datetime):
        return _SCALAR + _SCALAR_DATETIME + node.isoformat()
    if isinstance(node, date):
        return _SCALAR + _SCALAR_DATE + node.isoformat()
    if isinstance(node, Decimal):
        return _SCALAR + _SCALAR_DECIMAL + str(node)
    if isinstance(node, tuple):
        return {_TAG: "tup", "v": [v if (v is None or isinstance(v, (bool, int, float))) else _encode(v) for v in node]}
    if isinstance(node, list):
        return [v if (v is None or isinstance(v, (bool, int, float))) else _encode(v) for v in node]
    if isinstance(node, dict):
        # Fast path: a plain string-keyed dict is itself on the wire — which is
        # every dict the feed's cards actually contain. The escaped form exists
        # so the RARE case cannot corrupt anything, not because it is expected.
        if all(isinstance(k, str) for k in node) and _TAG not in node:
            return {
                k: (v if (v is None or isinstance(v, (bool, int, float))) else _encode(v))
                for k, v in node.items()
            }
        return {
            _TAG: "map",
            "v": [[_encode_key(k), _encode(v)] for k, v in node.items()],
        }
    raise _CodecRefused(f"{type(node).__name__} is not representable on the wire")


_LONG_DIGIT_RUN_RE = re.compile(r"[0-9]{19,}")
_LONG_DIGIT_RUN_BYTES_RE = re.compile(rb"[0-9]{19,}")


def _has_long_digit_run(raw: Any) -> bool:
    if isinstance(raw, str):
        return _LONG_DIGIT_RUN_RE.search(raw) is not None
    if isinstance(raw, (bytes, bytearray, memoryview)):
        return _LONG_DIGIT_RUN_BYTES_RE.search(raw) is not None
    return True


def _loads_json(raw: str | bytes) -> Any:
    """Parse JSON via ``orjson`` when safe, falling back to ``json.loads`` so int types match."""
    if _orjson is not None and not _has_long_digit_run(raw):
        try:
            return _orjson.loads(raw)
        except (_orjson.JSONDecodeError, TypeError):
            pass
    if isinstance(raw, (bytes, bytearray, memoryview)):
        raw = bytes(raw).decode("utf-8")
    return json.loads(raw)


def _decode(node: Any) -> Any:
    t = type(node)
    if t is str:
        if not node.startswith(_SCALAR):
            return node
        kind, rest = node[1:2], node[2:]
        if kind == _SCALAR:
            return node[1:]  # an escaped real string, un-doubled
        if kind == _SCALAR_DATETIME:
            return datetime.fromisoformat(rest)
        if kind == _SCALAR_DATE:
            return date.fromisoformat(rest)
        if kind == _SCALAR_DECIMAL:
            return Decimal(rest)
        # Not silently passed through as a string. An unknown scalar tag means
        # the writer had a vocabulary this reader does not, and passing it on
        # would be the exact invisible type failure this codec exists to stop.
        raise _CodecRefused(f"unknown scalar tag {node[:2]!r}")
    if t is list:
        return [_decode(v) if type(v) in (str, list, dict) else v for v in node]
    if t is not dict:
        return node
    tag = node.get(_TAG)
    if tag is None:
        return {k: (_decode(v) if type(v) in (str, list, dict) else v) for k, v in node.items()}
    raw = node.get("v")
    if tag == "tup":
        return tuple(_decode(v) if type(v) in (str, list, dict) else v for v in raw)
    if tag == "map":
        return {_decode_key(k): _decode(v) for k, v in raw}
    raise _CodecRefused(f"unknown wire tag {tag!r}")


def encode_shared_payload(value: Any) -> str:
    """Serialize `value` losslessly, or raise `_CodecRefused`.

    `allow_nan` is left at its default so a non-finite float round-trips as
    itself rather than becoming `null`. Non-finite scores are a bug elsewhere,
    but this codec's job is to be a mirror, not a filter.
    """
    return json.dumps(_encode(value), separators=(",", ":"), ensure_ascii=False)


def decode_shared_payload(raw: str | bytes) -> Any:
    """Inverse of `encode_shared_payload`."""
    return _decode(_loads_json(raw))


def wire_encode(envelope_json: str) -> bytes:
    """The bytes that go into Redis for one envelope."""
    return zlib.compress(envelope_json.encode("utf-8", "replace"), WIRE_COMPRESS_LEVEL)


def _wire_decode_bytes(raw: Any) -> Optional[bytes]:
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        return None
    try:
        inflated = zlib.decompressobj().decompress(bytes(raw), MAX_ENVELOPE_BYTES + 1)
    except zlib.error:
        return None
    if len(inflated) > MAX_ENVELOPE_BYTES:
        return None
    return inflated


def wire_decode(raw: Any) -> Optional[str]:
    """Inverse of `wire_encode`, or `None` for anything that is not our wire form.

    `None` covers every way a Redis value can fail to be one of ours — a
    predecessor's uncompressed JSON, another lane's typo, a truncated write, a
    stream that inflates past the decode budget. The caller treats all of them
    as a miss and builds, which is what it would have done anyway.

    The inflation is BOUNDED, not just checked afterwards: `decompressobj`
    stops at `MAX_ENVELOPE_BYTES + 1` bytes, so a foreign entry cannot spend a
    worker's event loop expanding before we get the chance to reject it.
    """
    inflated = _wire_decode_bytes(raw)
    if inflated is None:
        return None
    try:
        return inflated.decode("utf-8")
    except UnicodeDecodeError:
        return None


# --------------------------------------------------------------------------
# store
# --------------------------------------------------------------------------

# namespace -> {key: (stored_at, value)}
_store: dict[str, dict[tuple, tuple[float, Any]]] = {}
# namespace -> {key: asyncio.Lock}
_locks: dict[str, dict[tuple, asyncio.Lock]] = {}
_stats: dict[str, int] = {
    "hits": 0,
    "builds": 0,
    "refused": 0,
    "coalesced": 0,
    # CERT-1864: entries evicted for being too old to feed a LIVE page, which is
    # a different (and stricter) bound than the namespace TTL they died inside.
    "dropped_over_age": 0,
    # CERT-1885: the Redis half of that eviction. Split from `dropped_over_age`
    # because a local drop with no matching invalidation is the defect CERT-1885
    # found, and two counters are what make that visible from outside.
    "cross_worker_invalidated": 0,
    # LAT-P103 cross-worker tier. Split from `hits` on purpose: `hits` answers
    # "did sharing work", these answer "did sharing survive a cold worker",
    # which is the whole claim #2143's residual turns on.
    "cross_worker_hits": 0,
    "cross_worker_misses": 0,
    "cross_worker_failures": 0,
    "cross_worker_publishes": 0,
    "cross_worker_publish_refused": 0,
    # LAT-P271: a read that FOUND its artifact, intact and inside the namespace
    # TTL, and declined it for being older than the caller's own bound. Its own
    # counter and not `cross_worker_misses`, because the two have opposite
    # readings: a miss says sharing did not reach this worker, this says sharing
    # reached it and the warm rail chose to refresh instead. Folding it into
    # misses would make the fix that closes the page-two hole look, on every
    # dashboard, exactly like the tier degrading.
    "cross_worker_declined_age": 0,
    # LAT-P277 (#2143): the SAME decline, in the tier that is read FIRST.
    #
    # The bound is enforced by a byte-identical predicate in two places —
    # `_read_cross_worker` (counted above) and `_read_fresh` (this one) — and
    # only the Redis half was ever instrumented. L1 is consulted first, and the
    # warm rail republishes every `FEED_LIVE_REPUBLISH_PERIOD_S` inside a
    # process that just stored the artifact, so on a warm worker the decline
    # happens HERE and the Redis hop is never reached: the counter that existed
    # covered the rarer path. Absorbed into `builds`, the rail refreshing its
    # own inputs is indistinguishable from a cold worker rebuilding them, which
    # is the reading the comment above exists to prevent.
    #
    # Counted per READ, not per request: `get_or_build` re-reads under the
    # coalescing lock, so a request that declines on both sides of the lock
    # counts twice — and that pair is itself the signal that whoever it queued
    # behind did not refresh the artifact either.
    "declined_age": 0,
}

# --- LAT-P223 (#2143 residual): THE AGGREGATE CANNOT NAME THE ARTIFACT ------
#
# Every counter above is summed across namespaces, and the failure this module
# has actually suffered is per-namespace: LAT-P221's `market_load` was refused
# on EVERY publish while `concepts` and `canonical_counts` published fine. On
# the aggregate that reads as a nonzero `cross_worker_publish_refused` beside a
# large `cross_worker_publishes` — i.e. indistinguishable from healthy churn,
# which is why it went unseen until the feed was probed end-to-end.
#
# So the same counters are ALSO kept per namespace. The aggregates are written
# byte-for-byte as before (tests assert them directly); this is a second, finer
# view of the identical events, never a replacement.
_ns_stats: dict[str, dict[str, int]] = {}

#: A long-lived worker must not accumulate a counter bucket per arbitrary
#: string. The real namespace set is small and fixed (`SHARED_ARTIFACT_NAMES`
#: plus a handful of page-base names), so this cap is far above it; anything
#: past it folds into `_NS_OVERFLOW_BUCKET` rather than growing without bound.
MAX_TRACKED_NAMESPACES = 64
_NS_OVERFLOW_BUCKET = "_other"


# --- LAT-P274 (#2143 residual): THE SIZE GUARD HAD NOTHING RE-MEASURING IT ---
#
# `test_feed_market_load_fits_the_shared_wire_lat_p221` asks the right question
# of every size guard — "what re-measures the number it is comparing to?" — and
# does not answer it for ITSELF. Its `PROD_OUTCOMES` is hand-copied from a
# production query, so the alarm can only ever be as fresh as the last person to
# run that query by hand. It has already failed exactly that way once: copied on
# 2026-09-04 and never re-read, it was still sizing 6,904 outcomes two weeks
# later while production carried 9,325 — a 35% blind spot in the guard itself.
#
# 🔴 THE COUNT IT NEEDS IS ALREADY COMPUTED, ON EVERY BUILD, AND THROWN AWAY.
# `assert_plain_data` walks the whole artifact counting nodes (it must, to
# enforce `_MAX_NODES`) and then discards `nodes` when it returns. So production
# has measured the real number on every cold `/api/feed` this cache has ever
# served, and never once recorded it.
#
# Measured 2026-09-18 11:59Z, the same query that file documents: the population
# is 9,818 outcomes against the 9,325 that file records — 5.3% stale within a
# day of being written, and ~19% of the remaining runway to the node alarm
# already spent. Not a crisis; precisely the drift the constant cannot see.
#
# So: record what the walk already counted. This is a GAUGE, not a counter, and
# that is why it does NOT live in `_ns_stats`/`by_namespace` — the LAT-P272
# fleet rail SUMS those across workers, and the sum of per-worker maxima is a
# number with no meaning. A fleet view of this needs MAX semantics and is
# deliberately not built here.
NODE_GROWTH_ALARM = 200_000
#: The growth alarm, owned here so the fixture guard and production compare
#: against ONE number (`test_..._lat_p221` imports it).
#:
#: Deliberately a constant and NOT `_MAX_NODES / HEADROOM_FACTOR`, preserving
#: LAT-P273's separation: an alarm expressed as a fraction of the cap it warns
#: about RISES with that cap, so raising the safety cap would silently relax the
#: alarm in the same commit. `_MAX_NODES` is the SAFETY bound ("is it unsafe to
#: walk?"); this is the GROWTH bound ("is this artifact getting big?"). One
#: number served both until LAT-P273 and that is why neither was trustworthy.
#:
#: When this fires the answer is fewer rows or chunking the publish. Nodes are
#: scalars, so compacting the row form cannot answer it — the compact codec of
#: 2026-09-18 moved the envelope 0.722x and the node count by +174, which is
#: noise. DO NOT answer it by raising this number.

#: Per-namespace HIGH-WATER node count for this process. High-water and not last
#: -seen because the artifact's size churns with its composition (the top-700
#: population reshuffles between builds) and the question being asked is "how
#: big has this ever got here", which a last-write gauge answers wrongly at
#: exactly the moment it matters.
#:
#: 🪤 Per-PROCESS, so every release zeroes it and a Heroku pid is not an identity
#: across one. The durable signal is the `logger.warning` below, which lands in
#: the log stream; this map is the cheap read.
_ns_nodes: dict[str, int] = {}

#: Namespaces that have already logged the crossing in THIS process. The alarm
#: is worth saying once and worth not saying on every cold feed thereafter.
_ns_node_alarmed: set[str] = set()


def _note_nodes(namespace: str, nodes: int) -> None:
    """Record the node count `assert_plain_data` just walked, and alarm on growth.

    Fail-OPEN by construction: crossing the growth alarm changes nothing about
    whether the artifact is shared. `_MAX_NODES` is what refuses; this only
    speaks. An alarm that also degraded the cache would make the operator's
    incentive to silence it the opposite of the one we want.
    """
    bucket_name = namespace
    if bucket_name not in _ns_nodes and len(_ns_nodes) >= MAX_TRACKED_NAMESPACES:
        bucket_name = _NS_OVERFLOW_BUCKET
    if nodes > _ns_nodes.get(bucket_name, 0):
        _ns_nodes[bucket_name] = nodes

    if nodes > NODE_GROWTH_ALARM and namespace not in _ns_node_alarmed:
        _ns_node_alarmed.add(namespace)
        logger.warning(
            "shared artifact namespace=%s validated to %d nodes, past the %d "
            "growth alarm (safety cap %d — the share still WORKS, and that is "
            "the point: this fires while there is still room). Nodes are "
            "scalars, so narrowing the row form cannot answer it; fewer rows or "
            "chunking the publish can. Do not answer it by raising the alarm.",
            namespace,
            nodes,
            NODE_GROWTH_ALARM,
            _MAX_NODES,
        )


def _bump(namespace: str, counter: str) -> None:
    """Record `counter` for `namespace` on both the aggregate and the per-namespace view."""
    _stats[counter] += 1
    bucket = _ns_stats.get(namespace)
    if bucket is None:
        if len(_ns_stats) >= MAX_TRACKED_NAMESPACES:
            namespace = _NS_OVERFLOW_BUCKET
            bucket = _ns_stats.get(namespace)
        if bucket is None:
            bucket = _ns_stats.setdefault(namespace, {})
    bucket[counter] = bucket.get(counter, 0) + 1


# --- LAT-P225 (#2143 residual): A FAILURE COUNTER THAT NAMES ITS CAUSE -------
#
# `cross_worker_failures` is ONE counter standing for ten distinct events, on
# both sides of the tier: no client, a read that stalled past
# `REDIS_READ_DEADLINE_MS`, a read that raised, four separate ways an envelope
# can fail to be one of ours, an undecodable payload, and the publish half of
# the first three. They have nothing in common except that the caller then
# builds — which is the one thing an operator already knows.
#
# MEASURED ON PRODUCTION, 2026-09-18 02:50-03:01Z, through
# `/api/admin/shared-build-stats` (54 samples, 12 minutes, two web workers):
#
#     pid 11 (busy)  cross_worker_hits 25->31  misses 16->20  FAILURES 0 -> 0
#     pid 10 (quiet) cross_worker_hits 12->14  misses  8->10  FAILURES 4 -> 5
#
# So it is real, it is still accruing, and it is worker-asymmetric: ~1 in 6 of
# the quiet worker's cross-worker reads failed while the busy worker's 51 reads
# failed none. Every one of those costs its reader the rebuild the tier exists
# to avoid, and on `market_load` that rebuild is 692-775 ms of a cold Discover
# build. What the operator CANNOT do with today's number is say which of the ten
# it is, and the remedies are opposite: a stall says widen the deadline or shrink
# the artifact, a connection error on an idle worker says retry once, a bad
# envelope says a writer and a reader disagree about the wire.
#
# 🔴 THE INFORMATION ALREADY EXISTS AND IS THROWN AWAY. `RedisResult` carries
# `TIMEOUT` and `ERROR` as separate states and `is_failure` folds them; the four
# envelope branches are four distinct `if`s. This adds no new detection — it
# stops discarding what the call sites already knew.
#
# The aggregate is written byte-for-byte as before (its tests assert it
# directly), on the same discipline as `_ns_stats`: a finer view of identical
# events, never a replacement.
#: Read side.
FAIL_NO_CLIENT = "no_client"
FAIL_READ_TIMEOUT = "read_timeout"
FAIL_READ_ERROR = "read_error"
FAIL_UNDECODABLE_WIRE = "undecodable_wire"
FAIL_BAD_JSON = "bad_json"
FAIL_BAD_ENVELOPE = "bad_envelope"
FAIL_BAD_STORED_WALL = "bad_stored_wall"
FAIL_UNDECODABLE_PAYLOAD = "undecodable_payload"
#: Publish side. Kept distinct from the read side with the same causes, because
#: a worker that cannot PUBLISH starves every OTHER worker while reading fine
#: itself — the two are one number today and they are not one defect.
FAIL_PUBLISH_NO_CLIENT = "publish_no_client"
FAIL_PUBLISH_TIMEOUT = "publish_timeout"
FAIL_PUBLISH_ERROR = "publish_error"

CROSS_WORKER_FAILURE_REASONS: frozenset[str] = frozenset(
    {
        FAIL_NO_CLIENT,
        FAIL_READ_TIMEOUT,
        FAIL_READ_ERROR,
        FAIL_UNDECODABLE_WIRE,
        FAIL_BAD_JSON,
        FAIL_BAD_ENVELOPE,
        FAIL_BAD_STORED_WALL,
        FAIL_UNDECODABLE_PAYLOAD,
        FAIL_PUBLISH_NO_CLIENT,
        FAIL_PUBLISH_TIMEOUT,
        FAIL_PUBLISH_ERROR,
    }
)

# namespace -> {reason: count}. Same buckets, same cap, same overflow name as
# `_ns_stats` — a namespace that folds into `_other` there must fold into
# `_other` here, or the two views name different artifacts.
_ns_failure_reasons: dict[str, dict[str, int]] = {}


def _bump_failure(namespace: str, reason: str) -> None:
    """Record one cross-worker failure, by namespace AND by cause.

    The ONLY way to record one: `cross_worker_failures` is no longer reachable
    through `_bump`, so a cause added later cannot be counted without being
    named (`test_shared_cache_failure_reasons.py` holds that line by reading
    this module's own source — the eleventh cause is the one this exists for).
    """
    if reason not in CROSS_WORKER_FAILURE_REASONS:  # pragma: no cover - guarded by test
        raise ValueError(f"unknown cross-worker failure reason: {reason!r}")
    _bump(namespace, "cross_worker_failures")
    # `_bump` may have folded an over-cap namespace into the overflow bucket;
    # follow it rather than re-deciding, so one event is never filed under two
    # names.
    bucket_name = namespace if namespace in _ns_stats else _NS_OVERFLOW_BUCKET
    bucket = _ns_failure_reasons.setdefault(bucket_name, {})
    bucket[reason] = bucket.get(reason, 0) + 1


def clear_shared_builds(namespace: Optional[str] = None) -> None:
    """Drop shared artifacts. Test hygiene and an operational escape hatch.

    Process-local ONLY. It deliberately does not (and cannot cheaply) delete the
    Redis tier: a test that clears this is simulating a COLD WORKER, and a cold
    worker is exactly the process that still sees Redis.
    """
    global _rail_last_flush_at, _rail_reaped

    if namespace is None:
        _store.clear()
        _locks.clear()
        for k in _stats:
            _stats[k] = 0
        # The per-namespace view is the same events as the aggregates, so it
        # resets with them — a cold worker starts with cold counters on BOTH
        # or the two views disagree about the same worker boundary.
        _ns_stats.clear()
        _ns_failure_reasons.clear()
        # LAT-P274: the node gauge is the same worker boundary as the counters.
        # The once-per-process alarm latch resets with it, or one test's crossing
        # silences the next test's — the cross-test leak that makes an alarm look
        # like it never fires.
        _ns_nodes.clear()
        _ns_node_alarmed.clear()
        # LAT-P272: the rail's rate limit and its once-per-process reap are part
        # of what "this is a cold worker" means. Leaving them set would let one
        # test's flush suppress the next test's — the class of cross-test leak
        # that makes a rail look like it never publishes.
        _rail_last_flush_at = 0.0
        _rail_reaped = False
        return
    _store.pop(namespace, None)
    _locks.pop(namespace, None)


def drop_entries_older_than(
    max_age_s: float, *, clock=None
) -> list[tuple[str, tuple]]:
    """Evict every process-local artifact already older than `max_age_s`.

    Returns the `(namespace, key)` of each entry dropped — the IDENTITIES, not a
    count, because the caller's next move is `forget_stale_cross_worker` on
    exactly these (CERT-1885). A count cannot say WHICH artifact to invalidate,
    and re-deriving the list would mean scanning a store the drop just emptied.

    CERT-1864. A shared artifact may legitimately live longer than a live feed
    payload may (`market_load`'s TTL is 120s against a 60s live ceiling), so an
    artifact can reach an age at which it is still a valid CACHE ENTRY and no
    longer a valid INPUT to a live page. The route refuses to serve a payload
    built from one — and if the entry stays, the next request consumes exactly
    the same too-old artifact and is refused in turn, every request until the
    TTL expires. One refused response is the ceiling working; a minute of them
    is an outage. Dropping the entry is what makes the next build a rebuild
    WITHOUT the shared artifact, which is the first of the three outcomes #2216
    allows past the ceiling.

    Deliberately generic — an age bound, not a feed concept. This module knows
    nothing about liveness and must not learn: the caller owns the policy and
    passes the number, exactly as `get_or_build` takes its TTL rather than
    deriving one.

    Process-local ONLY. **On its own this does not stop the repeat**
    (CERT-1885): the cross-worker tier is default-ON, its bound is the namespace
    TTL, and the next request re-promotes the identical artifact from Redis at
    the identical age. The local drop is half a repair; `forget_stale_cross_worker`
    over the returned identities is the other half.
    """
    _clock = clock or time.monotonic
    now = _clock()
    dropped: list[tuple[str, tuple]] = []
    for namespace, entries in list(_store.items()):
        for key, stored in list(entries.items()):
            stored_at = stored[0]
            if (now - stored_at) > max_age_s:
                entries.pop(key, None)
                dropped.append((namespace, key))
        if not entries:
            _store.pop(namespace, None)
    _stats["dropped_over_age"] += len(dropped)
    return dropped


async def forget_stale_cross_worker(
    entries: Iterable[tuple[str, tuple]], max_age_s: float
) -> int:
    """Delete the Redis copy of each `(namespace, key)` that is ALSO over `max_age_s`.

    Returns how many keys were deleted. Never raises — an invalidation that
    cannot reach Redis must not turn a degraded response into a 500.

    CERT-1885 is why this exists, and the finding was exact: evicting the
    process-local copy of an over-ceiling artifact leaves the Redis copy
    readable at its namespace TTL, so the very next request promotes the same
    70-second-old artifact back into the same worker, is refused in turn, and
    the empty `unavailable` repeats. Half a repair reads exactly like a whole
    one in a single-request test.

    **It reads before it deletes**, and deletes only what is genuinely over the
    bound. A sibling worker may have republished a FRESH artifact under this key
    since this worker read its own copy; deleting that would cost every worker a
    rebuild to fix a staleness that no longer exists. The read is the envelope's
    own `stored_wall`, which is the same number `_read_cross_worker` bounds on,
    so the two cannot disagree about what "too old" means.

    Deliberately generic, like `drop_entries_older_than`: an age bound, not a
    feed concept. The caller owns the policy and passes the number.
    """
    identities = [e for e in (entries or ())]
    if not identities or not cross_worker_enabled():
        return 0
    from app.utils import request_cache as _rc

    try:
        client = await _shared_redis_client()
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.debug("shared build: no redis client for invalidation", exc_info=True)
        return 0

    deleted = 0
    for namespace, key in identities:
        redis_key = redis_key_for(namespace, key)
        result = await _rc.bounded_redis_call(
            lambda k=redis_key: client.get(k), deadline_ms=REDIS_READ_DEADLINE_MS
        )
        if result.is_failure or not result.is_ok:
            continue
        raw = _wire_decode_bytes(result.value)
        if raw is None:
            continue
        try:
            envelope = _loads_json(raw)
        except (ValueError, TypeError, UnicodeDecodeError):
            continue
        if not isinstance(envelope, dict) or envelope.get("ns") != namespace:
            continue
        stored_wall = envelope.get("stored_wall")
        if not isinstance(stored_wall, (int, float)) or isinstance(stored_wall, bool):
            continue
        if max(0.0, time.time() - float(stored_wall)) <= max_age_s:
            # A sibling republished it since we read ours. Leave it alone.
            continue
        drop = await _rc.bounded_redis_call(
            lambda k=redis_key: client.delete(k), deadline_ms=REDIS_READ_DEADLINE_MS
        )
        if not drop.is_failure:
            deleted += 1
    if deleted:
        _stats["cross_worker_invalidated"] += deleted
    return deleted


def peek_shared_build(namespace: str) -> Any:
    """Return the most recently stored value in `namespace`, BY REFERENCE.

    Introspection for tests and diagnostics only — production readers must go
    through `get_or_build`, which copies. Returning the reference here is what
    lets a test prove that scribbling on the stored artifact cannot reach the
    next reader.
    """
    entries = _store.get(namespace)
    if not entries:
        return None
    newest = max(entries.values(), key=lambda kv: kv[0])
    return (
        _materialize_l1_value(newest[1])
        if isinstance(newest[1], _CompressedL1Entry)
        else newest[1]
    )


def shared_build_stats() -> dict[str, Any]:
    """Counters for the admin/latency panel. Identity-free integers only.

    `by_namespace` carries the same cross-worker events split by artifact,
    because the aggregate cannot answer the one question this cache is asked —
    *which* artifact stopped being shared (see `_ns_stats`). Namespaces with no
    cross-worker event yet are simply absent; an absent namespace and a
    zero-valued one both mean "nothing happened here in this process".

    `failure_reasons` is the third view and answers the question the other two
    raise but cannot settle: a nonzero `cross_worker_failures` says sharing
    broke, not WHY, and the ten causes have opposite remedies (see
    `_bump_failure`). It is a separate top-level key rather than a nested entry
    inside `by_namespace`, whose values are integers and have integer-shaped
    readers.
    """
    out: dict[str, Any] = dict(_stats)
    out["entries"] = sum(len(v) for v in _store.values())
    out["namespaces"] = len(_store)
    out["cross_worker_enabled"] = int(cross_worker_enabled())
    out["by_namespace"] = {ns: dict(c) for ns, c in _ns_stats.items()}
    out["failure_reasons"] = {ns: dict(c) for ns, c in _ns_failure_reasons.items() if c}
    # LAT-P274. A top-level key of its own, NOT a `by_namespace` entry: the
    # LAT-P272 fleet rail sums `by_namespace` across workers, and the sum of
    # per-worker high-water marks is a number with no meaning. `node_alarm` ships
    # beside the gauge so a reader never has to guess what the values are being
    # judged against.
    out["node_high_water"] = dict(_ns_nodes)
    out["node_alarm"] = NODE_GROWTH_ALARM
    return out


# --- LAT-P272 (#2143 residual): THE SPLIT HAS NO DYNO-INDEPENDENT READ -------
#
# LAT-P225 made a cross-worker failure name its cause. It did not make that name
# READABLE. `shared_build_stats()` is a plain in-memory dict, so
# `/api/admin/shared-build-stats` answers from whichever of
# (dynos x WEB_CONCURRENCY) processes the router happened to land the request
# on, and the endpoint's own docstring says so: "a zero here cannot show that
# nothing is being refused fleet-wide".
#
# 🔴 THAT IS NOT A CAVEAT, IT IS THE MEASUREMENT. The defect this rail exists to
# size is ITSELF worker-asymmetric — measured 2026-09-18 02:50-03:01Z, the quiet
# web worker failed ~1 in 6 of its cross-worker reads while the busy one failed
# none of 51. An instrument that samples one unidentified worker at random
# cannot measure a per-worker asymmetry: N samples of the endpoint are N draws
# from an unknown mixture, and Heroku pids repeat across dynos, so even
# `worker_pid` cannot tell two workers apart with certainty. The same window
# proved the cost concretely — `cross_worker_declined_age` was PRESENT after the
# release (so the code was live) and its VALUE was never readable.
#
# So each process publishes its own counters to one shared Redis hash, keyed by
# an identity that is unique across dynos, and the admin route merges them. The
# precedent is the warm rail's status key
# (`bainluck:precompute:feed_live_prewarm:last`): a shared rail is how a
# per-process fact becomes an operator-readable one in this codebase.
#
# FOUR PROPERTIES, each paid for by a trap already banked on this issue:
#
# 1. **A SNAPSHOT, NEVER A DELTA.** Each field holds that worker's LIFETIME
#    counters, so a flush that never happens (no client, a stall) loses nothing
#    — the next successful flush carries the failures the lost one would have.
#    A delta rail would silently under-count exactly on the workers whose Redis
#    is worst, which is the population the rail exists to find.
# 2. **IT RIDES THE FAILURE IT REPORTS.** The flush is attempted only after a
#    cross-worker read that did NOT hit, i.e. on a request that is already
#    paying the rebuild (692-775 ms for `market_load`). It can never appear on
#    the fast path, and it is rate-limited to one attempt per
#    `FAILURE_RAIL_FLUSH_PERIOD_S` per process on top of that.
# 3. **IT NEVER TOUCHES THE COUNTERS IT CARRIES.** No `_bump`, no
#    `_bump_failure`, on any branch. An instrument that books its own Redis
#    failures into `failure_reasons` would manufacture the readings it exists to
#    report — and would do it hardest on the broken workers.
# 4. **BOUNDED, AND IT REAPS ITS OWN DEAD.** One field per live process is a few
#    hundred bytes; a restarted dyno leaves its field behind. The first flush of
#    each process (and only the first) drops fields older than
#    `FAILURE_RAIL_STALE_S`, which is exactly when a new field appears, so the
#    hash cannot grow across restarts. The reader ALSO ignores stale fields, so
#    a reaped-but-not-yet-overwritten field can never be summed into a live
#    total.
#
# WHAT IT STILL CANNOT DO, stated because a silent hole here is the whole
# failure mode of the thing it replaces: a worker that has never taken a
# non-hit cross-worker read has no field, and is invisible. Under real traffic
# that window is seconds (a miss is routine and counts), but the reader reports
# `workers` by name and age rather than a bare total so an operator can see how
# many reported rather than assume a denominator.
FAILURE_RAIL_KEY = "bainluck:sharedcache:failure_reasons"

#: Refreshed on every flush. Long enough that a worker flushing on a quiet night
#: keeps the hash alive, short enough that a fleet which stops flushing entirely
#: stops being described by an hour-old picture.
FAILURE_RAIL_TTL_S = 3600

#: Minimum seconds between flush ATTEMPTS in one process. The rail's whole cost.
FAILURE_RAIL_FLUSH_PERIOD_S = 30.0

# TWO WINDOWS, NOT ONE, AND THE REASON WAS MEASURED RATHER THAN REASONED.
#
# Sampling production 05:37-05:42Z on 2026-09-18, release v4713 landed mid-run
# and the counters did this:
#
#     05:40:33  pid 11  hits 34  misses 14  publishes 14
#     05:41:10  pid 11  hits  0  misses  0  publishes  0
#
# Same pid, two different process generations, 37 seconds apart — and v4712 had
# landed only 37 MINUTES before v4713. So on this fleet a worker's whole counter
# history is "since the last release", releases are frequent, and a dead
# generation's field sits in the hash looking perfectly fresh.
#
# With one window that is a silent over-count: if the replacement process comes
# up under a different pid, the dead generation's LIFETIME counters are summed
# beside the live one's for the whole window — worst in the minutes right after
# every deploy, which is exactly when someone is looking. So:
#
#: Arithmetic window. Only fields at least this fresh are summed into the fleet
#: totals. Tight, because the cost of including a dead generation is a wrong
#: number, while the cost of excluding a merely-quiet worker is a missing row
#: that is still PRINTED (see `read_failure_rail` — stale fields stay in
#: `workers` with `stale: true`, so nothing becomes invisible, it only stops
#: being added up).
FAILURE_RAIL_FRESH_S = 180.0

#: Deletion window, deliberately an order of magnitude wider. Reaping is
#: destructive — a quiet worker's field holds real counters that no longer exist
#: anywhere else once the row is gone — so the reaper waits until a field is
#: beyond any doubt abandoned. Nothing requires these two to be equal, and
#: making them equal would either over-count or delete live data.
FAILURE_RAIL_STALE_S = 3600.0

#: Fields the reader will parse. A guard against a key that somehow grew past
#: its reaper — the reader stays bounded rather than trusting the writer.
FAILURE_RAIL_MAX_FIELDS = 256

_rail_last_flush_at: float = 0.0
_rail_reaped = False
_rail_process_started_at = time.time()


def worker_identity() -> str:
    """This process's identity, unique across dynos.

    `DYNO` ("web.1") is what makes it unique: Heroku pids repeat across dynos,
    so a pid alone collides and two workers would share one field — the rail
    would then report the fleet as smaller than it is and overwrite one worker's
    counters with another's. Falls back to the hostname, then to a literal, so a
    local process still gets a stable name.
    """
    host = os.environ.get("DYNO") or os.environ.get("HOSTNAME") or "local"
    return f"{host}:{os.getpid()}"


def failure_rail_snapshot(*, now: Optional[float] = None) -> dict[str, Any]:
    """This process's contribution to the shared rail. Pure, no I/O.

    Carries the aggregate cross-worker counters BESIDE the failure split,
    because "quiet worker vs busy worker" is the reading the split has to be
    interpreted against: four failures means one thing in 12 reads and another
    in 51. The split alone cannot express a rate, and a rate computed across
    merged workers would average away the asymmetry it exists to show.
    """
    at = time.time() if now is None else now
    reasons_total: dict[str, int] = {}
    for _reasons in _ns_failure_reasons.values():
        for _reason, _count in _reasons.items():
            reasons_total[_reason] = reasons_total.get(_reason, 0) + _count
    # LAT-P278: the two halves are a PARTITION of `_stats`, not a filter over it.
    #
    # This selected `cross_worker_*` by prefix and published nothing else, so a
    # counter whose name broke the convention was dropped from every worker's
    # field, from `workers[]` and from `cross_worker_total` — silently, at the
    # instrument, with no error anywhere. LAT-P277's `declined_age` (#2143) was
    # added on 2026-09-21 and was unreadable fleet-wide the moment it shipped:
    # PRESENT in the code, absent from the rail. That is the exact failure this
    # module's comment above cites for `cross_worker_declined_age` — the rail
    # was built to remove it and then reproduced it on its own input.
    #
    # A prefix test fails CLOSED on the counter it has never seen, which is
    # always the new one. So the split is total by construction: every key in
    # `_stats` lands in exactly one of the two dicts, and adding a counter
    # publishes it whatever it is called. `cross_worker` keeps its exact
    # membership and name (the reader and its tests are keyed on it); the
    # complement rides beside it rather than inside it, because a `builds` count
    # under a key named `cross_worker` would be a second, quieter lie.
    return {
        "at": at,
        "started_at": _rail_process_started_at,
        "pid": os.getpid(),
        "dyno": os.environ.get("DYNO") or "",
        "cross_worker": {
            k: v for k, v in _stats.items() if k.startswith("cross_worker_")
        },
        "local": {
            k: v for k, v in _stats.items() if not k.startswith("cross_worker_")
        },
        "failure_reasons": {ns: dict(c) for ns, c in _ns_failure_reasons.items() if c},
        "failure_reasons_total": dict(sorted(reasons_total.items())),
    }


def _rail_flush_due(now: float) -> bool:
    """True when this process may attempt a flush. Rate limit only, no I/O."""
    return (now - _rail_last_flush_at) >= FAILURE_RAIL_FLUSH_PERIOD_S


async def _reap_stale_rail_fields(client, now: float) -> int:
    """Drop fields whose snapshot is older than `FAILURE_RAIL_STALE_S`.

    Called on a process's FIRST flush and never again: that is the moment this
    process's own field appears, so reaping there keeps the hash's size a
    function of the LIVE fleet rather than of how many times it has restarted.
    Never raises; a reap that cannot run costs a few stale bytes, which the
    reader ignores anyway.

    IT DOES NOT EXCLUDE THIS PROCESS'S OWN FIELD, and the omission is
    deliberate. Heroku reuses both dyno names and pids, so after a restart
    `web.1:10` can legitimately find a field under its own identity — left by
    the process it replaced. Reaping that is correct, and it is also harmless
    when it is not stale-by-accident, because the caller writes a fresh snapshot
    under the same name microseconds later, in the same function, on the same
    connection. A self-exclusion check here would be code no test could ever
    fail, which is worse than no check: it reads as a guard and guards nothing.
    """
    from app.utils import request_cache as _rc

    result = await _rc.bounded_redis_call(
        lambda: client.hgetall(FAILURE_RAIL_KEY),
        deadline_ms=REDIS_PUBLISH_DEADLINE_MS,
    )
    if result.is_failure or not result.is_ok or not isinstance(result.value, dict):
        return 0
    dead: list[str] = []
    for raw_field, raw_value in list(result.value.items())[:FAILURE_RAIL_MAX_FIELDS]:
        field = _as_text(raw_field)
        if field is None:
            continue
        parsed = _parse_rail_field(raw_value)
        # An unparseable field is dead by definition — nothing can read it, and
        # leaving it would make the hash grow on exactly the writer that is
        # broken.
        if (
            parsed is None
            or (now - float(parsed.get("at") or 0.0)) > FAILURE_RAIL_STALE_S
        ):
            dead.append(field)
    if not dead:
        return 0
    drop = await _rc.bounded_redis_call(
        lambda: client.hdel(FAILURE_RAIL_KEY, *dead),
        deadline_ms=REDIS_PUBLISH_DEADLINE_MS,
        treat_none_as_miss=False,
    )
    return len(dead) if not drop.is_failure else 0


def _as_text(raw: Any) -> Optional[str]:
    if isinstance(raw, (bytes, bytearray)):
        try:
            return raw.decode("utf-8")
        except Exception:
            return None
    if isinstance(raw, str):
        return raw
    return None


def _parse_rail_field(raw: Any) -> Optional[dict[str, Any]]:
    """One field's JSON, or None. Never raises — a bad field is skipped, not fatal."""
    text = _as_text(raw)
    if text is None:
        return None
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


async def flush_failure_rail(*, force: bool = False) -> bool:
    """Publish this process's snapshot to the shared hash. Never raises.

    Returns True only when Redis accepted the write, so a caller (and the test
    that matters) can tell "published" from "attempted and could not".

    Deliberately bumps NOTHING. A flush that times out must not appear in
    `failure_reasons` as a `publish_timeout`: that counter describes the CACHE
    failing to share an artifact a reader wanted, and conflating the instrument
    with its subject would inflate the exact number this rail reports, worst on
    the workers whose Redis is worst.
    """
    global _rail_last_flush_at, _rail_reaped

    if not cross_worker_enabled():
        return False
    now = time.time()
    if not force and not _rail_flush_due(now):
        return False
    # Stamped BEFORE the I/O, not after: a stalling Redis must not let the
    # rate limit lapse and turn one 250 ms attempt per 30 s into one per
    # non-hit read.
    _rail_last_flush_at = now

    from app.utils import request_cache as _rc

    try:
        client = await _shared_redis_client()
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.debug("failure rail: no redis client", exc_info=True)
        return False

    if not _rail_reaped:
        # Once per process, whatever the outcome — a reap that fails must not be
        # retried on every flush for the life of the dyno.
        _rail_reaped = True
        try:
            await _reap_stale_rail_fields(client, now)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("failure rail: reap failed", exc_info=True)

    try:
        blob = json.dumps(
            failure_rail_snapshot(now=now), separators=(",", ":"), ensure_ascii=False
        )
    except (TypeError, ValueError):  # pragma: no cover - snapshot is plain ints
        logger.debug("failure rail: unserialisable snapshot", exc_info=True)
        return False

    result = await _rc.bounded_redis_call(
        lambda: client.hset(FAILURE_RAIL_KEY, worker_identity(), blob),
        deadline_ms=REDIS_PUBLISH_DEADLINE_MS,
        treat_none_as_miss=False,
    )
    if result.is_failure:
        return False
    # The TTL rides every flush, so the hash outlives a single worker's silence
    # but not the whole fleet's. Its failure is not the write's failure: the
    # snapshot is already stored and readable.
    await _rc.bounded_redis_call(
        lambda: client.expire(FAILURE_RAIL_KEY, FAILURE_RAIL_TTL_S),
        deadline_ms=REDIS_PUBLISH_DEADLINE_MS,
        treat_none_as_miss=False,
    )
    return True


async def read_failure_rail(*, now: Optional[float] = None) -> dict[str, Any]:
    """Merge every FRESH worker's snapshot into one fleet reading. Never raises.

    `available` is the first thing a reader must check and the reason this
    returns a dict rather than a total: an empty hash and an unreachable Redis
    produce the same zeros, and reporting those zeros as a fleet total would
    recreate — on a wider surface — the "reads zero, therefore clean" error this
    rail was built to remove.

    STALE FIELDS ARE PRINTED AND NOT ADDED UP, which is a deliberately different
    treatment from "dropped". A field left by a process that a release replaced
    holds real failures that really happened, and summing it would make every
    deploy look like a regression that never heals (see `FAILURE_RAIL_FRESH_S`
    for the measurement that forced the split). But DROPPING it would hide a
    worker, and a rail whose whole purpose is that a zero must not read as
    "clean" cannot afford an invisible row. So every parseable field appears in
    `workers` with its `age_s` and a `stale` flag; only the fresh ones reach
    `failure_reasons_total`, `by_namespace`, `cross_worker_total` and
    `local_total`.

    An operator reading in the minutes after a deploy therefore sees two
    generations side by side — one with a small `uptime_s`, one going stale —
    instead of one silently inflated total.
    """
    at = time.time() if now is None else now
    out: dict[str, Any] = {
        "available": False,
        "reason": None,
        "key": FAILURE_RAIL_KEY,
        "workers": [],
        "worker_count": 0,
        "fresh_worker_count": 0,
        "stale_worker_count": 0,
        "unparseable_field_count": 0,
        "fresh_after_s": FAILURE_RAIL_FRESH_S,
        "stale_after_s": FAILURE_RAIL_STALE_S,
        "totals_scope": (
            "fresh workers only — a `stale: true` row is printed but never summed"
        ),
        "failure_reasons_total": {},
        "by_namespace": {},
        "cross_worker_total": {},
        # LAT-P278: the non-`cross_worker_*` counters, summed the same way. A
        # field written before that change carries no `local` key at all, and
        # that reads here as an empty dict — an older generation contributes
        # nothing rather than making the whole read unparseable.
        "local_total": {},
    }
    if not cross_worker_enabled():
        out["reason"] = "cross-worker tier disabled"
        return out

    from app.utils import request_cache as _rc

    try:
        client = await _shared_redis_client()
    except asyncio.CancelledError:
        raise
    except Exception:
        out["reason"] = "no redis client"
        return out

    result = await _rc.bounded_redis_call(
        lambda: client.hgetall(FAILURE_RAIL_KEY), deadline_ms=REDIS_READ_DEADLINE_MS
    )
    if result.is_failure:
        out["reason"] = f"redis {result.status}"
        return out
    raw = result.value if isinstance(result.value, dict) else {}

    # From here the read SUCCEEDED, so an empty hash is a real (if uninformative)
    # answer and must be distinguishable from the failures above.
    out["available"] = True
    reasons_total: dict[str, int] = {}
    by_ns: dict[str, dict[str, int]] = {}
    cw_total: dict[str, int] = {}
    loc_total: dict[str, int] = {}
    stale = 0
    unparseable = 0
    workers: list[dict[str, Any]] = []

    for raw_field, raw_value in list(raw.items())[:FAILURE_RAIL_MAX_FIELDS]:
        field = _as_text(raw_field)
        parsed = _parse_rail_field(raw_value)
        # Counted separately from `stale`: a field nothing can decode is a
        # WRITER defect, and folding it into the age bucket would file a bug as
        # an expected restart.
        if field is None or parsed is None:
            unparseable += 1
            continue
        stamped = parsed.get("at")
        age_s = (
            max(0.0, at - float(stamped))
            if isinstance(stamped, (int, float)) and not isinstance(stamped, bool)
            else None
        )
        # An unstampable field cannot be shown to be current, so it is never
        # summed — but it is still printed, with `age_s: null` saying why.
        is_fresh = age_s is not None and age_s <= FAILURE_RAIL_FRESH_S
        cw = parsed.get("cross_worker")
        cw = cw if isinstance(cw, dict) else {}
        loc = parsed.get("local")
        loc = loc if isinstance(loc, dict) else {}
        totals = parsed.get("failure_reasons_total")
        totals = totals if isinstance(totals, dict) else {}
        per_ns = parsed.get("failure_reasons")
        per_ns = per_ns if isinstance(per_ns, dict) else {}

        if is_fresh:
            for name, count in cw.items():
                if isinstance(count, int) and not isinstance(count, bool):
                    cw_total[str(name)] = cw_total.get(str(name), 0) + count
            for name, count in loc.items():
                if isinstance(count, int) and not isinstance(count, bool):
                    loc_total[str(name)] = loc_total.get(str(name), 0) + count
            for reason, count in totals.items():
                if isinstance(count, int) and not isinstance(count, bool):
                    reasons_total[str(reason)] = (
                        reasons_total.get(str(reason), 0) + count
                    )
            for ns, ns_reasons in per_ns.items():
                if not isinstance(ns_reasons, dict):
                    continue
                bucket = by_ns.setdefault(str(ns), {})
                for reason, count in ns_reasons.items():
                    if isinstance(count, int) and not isinstance(count, bool):
                        bucket[str(reason)] = bucket.get(str(reason), 0) + count
        else:
            stale += 1

        reads = (
            int(cw.get("cross_worker_hits") or 0)
            + int(cw.get("cross_worker_misses") or 0)
            + int(cw.get("cross_worker_failures") or 0)
        )
        workers.append(
            {
                "worker": field,
                "stale": not is_fresh,
                "age_s": round(age_s, 1) if age_s is not None else None,
                "uptime_s": (
                    round(
                        max(0.0, float(parsed["at"]) - float(parsed["started_at"])), 1
                    )
                    if isinstance(parsed.get("started_at"), (int, float))
                    and not isinstance(parsed.get("started_at"), bool)
                    else None
                ),
                "cross_worker": {str(k): v for k, v in cw.items()},
                "local": {str(k): v for k, v in loc.items()},
                # The per-worker rate is the whole point of splitting by worker:
                # a merged rate averages the quiet worker's 1-in-6 into the busy
                # one's 0-in-51 and reports a healthy fleet.
                "cross_worker_reads": reads,
                "failure_rate": (
                    round(int(cw.get("cross_worker_failures") or 0) / reads, 4)
                    if reads
                    else None
                ),
                "failure_reasons_total": {str(k): v for k, v in totals.items()},
            }
        )

    # Fresh first, then worst rate first inside each group: the operator's eye
    # must land on a worker that is failing NOW, not on a dead generation whose
    # lifetime rate happens to be higher.
    workers.sort(key=lambda w: (w["stale"], -(w["failure_rate"] or 0.0), w["worker"]))
    out["workers"] = workers
    out["worker_count"] = len(workers)
    out["fresh_worker_count"] = len(workers) - stale
    out["stale_worker_count"] = stale
    out["unparseable_field_count"] = unparseable
    out["failure_reasons_total"] = dict(sorted(reasons_total.items()))
    out["by_namespace"] = {
        ns: dict(sorted(c.items())) for ns, c in sorted(by_ns.items())
    }
    out["cross_worker_total"] = dict(sorted(cw_total.items()))
    out["local_total"] = dict(sorted(loc_total.items()))
    return out


def max_entries_for(namespace: str) -> int:
    """The entry cap for `namespace` — the per-namespace override, else default."""
    return MAX_ENTRIES_BY_NAMESPACE.get(namespace, MAX_ENTRIES_PER_NAMESPACE)


def _evict_if_needed(
    entries: dict[tuple, tuple[float, Any]], namespace: Optional[str] = None
) -> None:
    cap = MAX_ENTRIES_PER_NAMESPACE
    if namespace is not None:
        cap = max_entries_for(namespace)
    while len(entries) > cap:
        oldest = min(entries.items(), key=lambda kv: kv[1][0])[0]
        entries.pop(oldest, None)


def _lock_for(namespace: str, key: tuple) -> asyncio.Lock:
    ns = _locks.setdefault(namespace, {})
    lock = ns.get(key)
    if lock is None:
        lock = asyncio.Lock()
        ns[key] = lock
        # Prune idle locks so a key explosion cannot grow this dict forever.
        if len(ns) > MAX_ENTRIES_PER_NAMESPACE * 2:
            for k, lk in list(ns.items()):
                if k != key and not lk.locked():
                    ns.pop(k, None)
    return lock


def _read_fresh(
    namespace: str,
    key: tuple,
    ttl_s: float,
    now: float,
    read_bound: Optional[float] = None,
    count_decline: bool = True,
) -> tuple[bool, Any, float]:
    """`(hit, value, age_s)` from the process-local tier.

    `age_s` (LAT-P230) is how old the entry already was — the first term of the
    total-age sum in `feed_cache.live_total_age_headroom_s()`. A miss reports
    `0.0`, which is never read: the caller only consults the age on a hit.

    🔴 TWO BOUNDS, AND ONLY ONE OF THEM EVICTS (LAT-P271). `ttl_s` is the
    namespace's own expiry and an entry past it is dead for everybody, so it is
    dropped. `read_bound` is one CALLER declining an artifact that is still
    perfectly valid for its siblings — the warm rail refusing inputs old enough
    to shorten the page base below the republish period. Evicting on that would
    let one narrow reader delete a live process's shared tier out from under
    every other request in it, which is the herd this parameter exists to avoid.
    """
    entries = _store.get(namespace)
    if not entries:
        return False, None, 0.0
    hit = entries.get(key)
    if hit is None:
        return False, None, 0.0
    stored_at, value = hit
    age_s = now - stored_at
    if age_s > ttl_s:
        entries.pop(key, None)
        return False, None, 0.0
    if read_bound is not None and age_s > read_bound:
        # LAT-P277: counted, for the same reason the cross-worker half is. This
        # branch is only reachable when a caller asked for a bound NARROWER than
        # the namespace TTL — an equal bound is already spent by the eviction
        # above — so the counter can only ever mean "the warm rail declined a
        # still-valid artifact", never "something expired".
        #
        # `count_decline` exists because `get_or_build` reads this tier TWICE
        # per call, on both sides of the coalescing lock, and a decline never
        # evicts — so the second read is GUARANTEED to decline the same entry
        # again. Counting both would report exactly double the requests the
        # bound actually sent to the builder, every time, which is the kind of
        # constant factor an operator silently divides by or, worse, does not.
        if count_decline:
            _bump(namespace, "declined_age")
        return False, None, 0.0
    return True, value, max(0.0, age_s)


# The ambient reuse sink for one request. A contextvar rather than a threaded
# parameter because the second shared artifact (`canonical_counts`) is resolved
# three call frames below the route, inside `_score_futures`, and threading a
# diagnostic through a scoring signature is how a diagnostic ends up omitted on
# one of the paths (which is exactly what Queue 275 had to go back and fix for
# the stage headers).
_reuse_sink_var: ContextVar[Optional[list]] = ContextVar(
    "feed_shared_reuse_sink", default=None
)

# The tier sink is separate from the name sink rather than folded into it: the
# name sink's contents are filtered against `SHARED_ARTIFACT_NAMES` on the way
# to `X-Feed-Shared`, so smuggling a tier through it as a decorated string would
# mean loosening that filter. Two closed vocabularies, two sinks, two headers.
_tier_sink_var: ContextVar[Optional[list]] = ContextVar(
    "feed_shared_tier_sink", default=None
)

# LAT-P230: how old the shared artifacts this request CONSUMED already were.
#
# Artifact age and response age ADD. `feed_response_cache_ttls()` could see the
# second term and not the first, so a payload could pass a 60s response TTL while
# carrying 60s-old inputs — the exact shape of #2236, two individually-correct
# numbers whose PRODUCT nobody computed. This is the missing term.
#
# A third sink rather than a field on the tier sink, for the reason written above
# it: the tier sink's contents are a closed vocabulary filtered on the way to a
# header, and smuggling a float through it would mean loosening that filter.
# Three closed vocabularies, three sinks.
_age_sink_var: ContextVar[Optional[list]] = ContextVar(
    "feed_shared_age_sink", default=None
)
# #1480: the origins of `STRICT_AGE_NAMESPACES` artifacts only. Kept apart from
# `_age_sink_var` because the route spends it on pages with NO live card, where
# the counted sink above is deliberately not spent.
_strict_age_sink_var: ContextVar[Optional[list]] = ContextVar(
    "feed_shared_strict_age_sink", default=None
)


def bind_reuse_sink(
    sink: list,
    tier_sink: Optional[list] = None,
    age_sink: Optional[list] = None,
) -> None:
    """Bind `sink` (and optionally `tier_sink` / `age_sink`) for this context."""
    _reuse_sink_var.set(sink)
    if tier_sink is not None:
        _tier_sink_var.set(tier_sink)
    if age_sink is not None:
        _age_sink_var.set(age_sink)


def bind_strict_age_sink(sink: list) -> None:
    """Bind `sink` to collect `STRICT_AGE_NAMESPACES` origins for this context."""
    _strict_age_sink_var.set(sink)


# LAT-P271 (#2143): the oldest artifact THIS context is willing to consume.
#
# Not a fourth sink — a sink records what happened, this decides what may. It is
# here for the same reason the sinks are: `canonical_counts` is resolved three
# frames below the route and threading a bound through a scoring signature is
# how the stage headers came to be missing from five return paths.
#
# 🔴 IT BOUNDS THE READ AND NEVER THE WRITE, and that asymmetry is the whole
# design. A context that declines a 31s-old artifact BUILDS a fresh one and
# publishes it on the namespace's normal TTL, so every other worker is handed
# the younger artifact instead of the older one. Spelling this as a shorter
# `ttl_s` instead would shorten the PUBLISHED life too and make the decliner's
# freshness everybody's expiry — a herd, not a refresh.
#
# `None` means "the namespace TTL", which is the only bound there has ever been,
# so an unbound context is byte-for-byte the behaviour that shipped.
_max_shared_age_var: ContextVar[Optional[float]] = ContextVar(
    "feed_shared_max_age", default=None
)


def bind_max_shared_age(max_age_s: Optional[float]) -> None:
    """Refuse shared artifacts older than `max_age_s` for this context.

    `None` clears the bound. A value <= 0 means "consume nothing shared", which
    is a rebuild, not an error — `get_or_build` still publishes what it builds.
    """
    _max_shared_age_var.set(max_age_s)


def max_shared_age_s() -> Optional[float]:
    """The bound bound by `bind_max_shared_age`, or `None`."""
    return _max_shared_age_var.get()


def _shared_read_bound(ttl_s: float, max_age_s: Optional[float]) -> float:
    """The age a stored artifact may have and still be READ, in seconds.

    The namespace TTL unless a narrower bound is asked for; never wider, because
    a caller may only ever decline an artifact the TTL already allows, never
    admit one it does not.
    """
    if max_age_s is None:
        return ttl_s
    return min(ttl_s, max(0.0, float(max_age_s)))


@contextlib.contextmanager
def max_shared_age_scope(max_age_s: Optional[float]) -> Iterator[None]:
    """Apply `bind_max_shared_age` for the duration of this scope."""
    token = _max_shared_age_var.set(max_age_s)
    try:
        yield
    finally:
        _max_shared_age_var.reset(token)


@contextlib.contextmanager
def reuse_scope(
    sink: list,
    tier_sink: Optional[list] = None,
    age_sink: Optional[list] = None,
    strict_age_sink: Optional[list] = None,
) -> Iterator[None]:
    """Collect shared-artifact reuse into `sink` for the duration of this scope."""
    token = _reuse_sink_var.set(sink)
    tier_token = _tier_sink_var.set(tier_sink) if tier_sink is not None else None
    age_token = _age_sink_var.set(age_sink) if age_sink is not None else None
    strict_token = (
        _strict_age_sink_var.set(strict_age_sink)
        if strict_age_sink is not None
        else None
    )
    try:
        yield
    finally:
        _reuse_sink_var.reset(token)
        if tier_token is not None:
            _tier_sink_var.reset(tier_token)
        if age_token is not None:
            _age_sink_var.reset(age_token)
        if strict_token is not None:
            _strict_age_sink_var.reset(strict_token)


#: Namespaces whose artifacts CANNOT carry live state — measured, then guarded.
#:
#: LAT-P231 / CERT-1886 follow-up, and the number that forced it is a production
#: one. Within an hour of the ceiling shipping, 5 of 40 anonymous `/api/feed`
#: polls came back EMPTY (`X-Feed-Cache: unavailable`, `input_age_ceiling`), and
#: every single refusal had `X-Feed-Shared: …,market_load` while the builds that
#: reused only `canonical_counts,concepts` were served normally. So the artifact
#: emptying Discover was the one that provably cannot make a page live.
#:
#: `market_load` carries `FuturesMarket` rows. `FuturesMarket.status` takes
#: `open`/`closed`/`resolved`/`active`; every `status="live"` write in the tree
#: targets `Event.status`; a futures card's `data["status"]` is `market.status`,
#: and `payload_contains_live_event` reads exactly that key. Its prices are also
#: not the thing the 60s ceiling bounds: the live-market poll is 2 minutes, and a
#: page with no live card is already cacheable for 60s fresh + 300s stale.
#:
#: 🔴 The exemption is per-NAMESPACE and it is a GUARD, not an argument.
#: CERT-1856's lesson stands verbatim — "an exemption argued about ONE input is
#: not an exemption for the mechanism that input travels through" — which is why
#: the clamp itself is unchanged and still counts every namespace NOT named here.
#: `concepts` is not named here and must never be: `_score_event_concepts` copies
#: a concept's `status`, `live` included. The day a futures card can render
#: `status == "live"`,
#: `test_shared_artifact_total_age_lat_p230.py::TestMarketLoadCannotItselfAgeALivePrice`
#: goes red and this set has to shrink before that card can ship.
LIVENESS_INERT_NAMESPACES = frozenset({"market_load"})

#: Namespaces whose age is counted on EVERY page, live or not (#1480, N-strict).
#:
#: Both hold `win_prob_snapshots` readings that a game card prints: the fallback
#: is a card's current number when the blend has none, and the prematch prior is
#: a settled card's "before the match" number. Before they were shared, each was
#: read by the request that served it, so a page with no live card was at most
#: `FEED_RESPONSE_STALE_TTL_SECONDS` old from its own build. Sharing them for up
#: to `live_artifact_ttl_ceiling_s()` would add that much on top. Counting their
#: origin on a non-live page too keeps that page at most 300 s old, as before.
#:
#: Every name here is ALSO counted on live pages, so none may be in
#: `LIVENESS_INERT_NAMESPACES`; `concepts` / `canonical_counts` keep the
#: live-only rule they shipped with.
STRICT_AGE_NAMESPACES = frozenset({"event_snapshot_fallback", "event_prematch_prior"})


def _note_age(namespace: str, age_s: float) -> None:
    """Record ONE shared artifact this request consumed, as an ORIGIN.

    A `LIVENESS_INERT_NAMESPACES` artifact is NOT recorded: its age is real but
    it is not an age the LIVE ceiling is about, and counting it refused live
    pages that were carrying perfectly current scores (see that set's note).
    The reuse sink still names it, so `X-Feed-Shared` is unchanged and nobody
    loses the ability to see that it was consumed.

    A freshly-built artifact records its origin rather than nothing,
    deliberately: it makes "this request touched a shared artifact and it was
    new" distinguishable from "this request touched none at all". An empty sink
    then means the latter, and a reader cannot mistake a silent instrument for a
    fresh payload.

    CERT-1862: what is stored is the monotonic instant the artifact was BORN
    (`monotonic() - age`), not the age it happened to have when we looked at it.
    An age is a measurement frozen at the moment of consumption; an origin keeps
    aging by itself. The distinction is the whole defect: consumption happens
    early in a request and the ceiling is applied late, so a stored age is
    already wrong by however long the build took. Measured against the shipping
    arithmetic: an artifact consumed at 50s with a 20s build still read 50s, and
    a live payload was served at 79s true age against a 60s ceiling.

    Monotonic, not wall-clock, because this is an elapsed-time question and must
    not be moved by an NTP step mid-request.
    """
    if namespace in LIVENESS_INERT_NAMESPACES:
        return
    origin = time.monotonic() - max(0.0, float(age_s))
    sink = _age_sink_var.get()
    if sink is not None:
        sink.append(origin)
    if namespace in STRICT_AGE_NAMESPACES:
        strict_sink = _strict_age_sink_var.get()
        if strict_sink is not None:
            strict_sink.append(origin)


def oldest_consumed_artifact_age_s(origin_sink: Optional[Iterable[float]]) -> float:
    """Age NOW of the OLDEST shared artifact a request consumed. `0.0` if none.

    The oldest artifact is the one with the EARLIEST origin, hence `min` here
    against the `max` this function used when the sink held ages — a payload is
    only as fresh as its stalest input, and averaging would let one fresh
    artifact pay for an ancient one.

    Re-derived from `time.monotonic()` on every call (CERT-1862), so the answer
    grows as the request does. Callers may therefore ask at any point — at TTL
    selection, at publication, anywhere later — and get the age as of the asking
    rather than as of the consumption.
    """
    if not origin_sink:
        return 0.0
    origins = [float(o) for o in origin_sink]
    if not origins:
        return 0.0
    return max(0.0, time.monotonic() - min(origins))


def note_validated_metadata_reuse(tiers: Iterable[str], observed_at: float) -> None:
    """Publish a Sports metadata hit only after its fresh row proof passes.

    get_or_build already counted the hit inside a provisional reuse_scope.
    Its storage age is not the data's age after current-version validation;
    use the monotonic instant before that probe, without resetting other ages.
    """
    sink = _reuse_sink_var.get()
    if sink is not None and "sports_metadata" not in sink:
        sink.append("sports_metadata")
    tier_sink = _tier_sink_var.get()
    if tier_sink is not None:
        for tier in tiers:
            if tier in SHARED_TIER_NAMES and tier not in tier_sink:
                tier_sink.append(tier)
    age_sink = _age_sink_var.get()
    if age_sink is not None:
        age_sink.append(float(observed_at))


def _note_reuse(
    namespace: str,
    reuse_sink: Optional[list],
    tier: str = SHARED_TIER_LOCAL,
) -> None:
    _stats["hits"] += 1
    sink = reuse_sink if reuse_sink is not None else _reuse_sink_var.get()
    tier_sink = _tier_sink_var.get()
    if tier_sink is not None and tier in SHARED_TIER_NAMES and tier not in tier_sink:
        tier_sink.append(tier)
    if sink is None:
        return
    # Only allowlisted names may reach the public header.
    if namespace in SHARED_ARTIFACT_NAMES and namespace not in sink:
        sink.append(namespace)


# --------------------------------------------------------------------------
# cross-worker read / publish
# --------------------------------------------------------------------------


def redis_key_for(namespace: str, key: tuple) -> str:
    """The Redis key for one `(namespace, key)` pair.

    A digest, because a candidate-set key carries a 32-char hash and a concept
    key carries a tag tuple; neither belongs verbatim in a Redis key name. The
    digest is not trusted for identity — `_read_cross_worker` re-checks the
    envelope's stored key repr, so a collision costs a rebuild, never a wrong
    artifact.
    """
    digest = hashlib.md5(repr(key).encode("utf-8", "replace")).hexdigest()
    return f"{REDIS_KEY_PREFIX}:{namespace}:{digest}"


async def _shared_redis_client() -> Any:
    from app.utils import request_cache as _rc

    return await _rc.get_shared_async_redis()


async def _read_cross_worker(
    namespace: str, key: tuple, ttl_s: float, read_bound: Optional[float] = None
) -> tuple[bool, Any, float]:
    """`_read_cross_worker_inner`, plus the shared-rail flush on a non-hit.

    THE FLUSH IS BEHIND `not hit` AND NOTHING ELSE, which is the whole latency
    argument (LAT-P272). A non-hit means this caller is about to rebuild — 692-775 ms
    for `market_load` — so a bounded 250 ms write, rate-limited to one attempt
    per `FAILURE_RAIL_FLUSH_PERIOD_S` per process, cannot be the slow part of any
    request it can appear on. On a hit the rail is not touched at all, so the
    fast path this cache exists to protect is byte-for-byte what it was.

    It is a WRAPPER rather than a call at each of the seven return sites
    deliberately: an eighth branch added later inherits the flush instead of
    being the one that silently stops reporting.
    """
    hit, value, age_s = await _read_cross_worker_inner(
        namespace, key, ttl_s, read_bound
    )
    if not hit:
        await flush_failure_rail()
    return hit, value, age_s


async def _read_cross_worker_inner(
    namespace: str, key: tuple, ttl_s: float, read_bound: Optional[float] = None
) -> tuple[bool, Any, float]:
    """Return `(hit, value, age_s)` from the Redis tier. Never raises.

    Bounded, and every failure mode — disabled, no client, stall, malformed
    envelope, wrong namespace/key, too old — returns `(False, None, 0.0)`, i.e.
    the caller builds exactly as it does today.

    `age_s` is how old the artifact ALREADY was when this worker read it, and it
    is returned rather than discarded because the caller promotes the value into
    the local tier. A promotion that forgets the age restarts the TTL (LAT-P229)
    — see the promotion site.
    """
    if not cross_worker_enabled():
        return False, None, 0.0
    from app.utils import request_cache as _rc

    try:
        client = await _shared_redis_client()
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.debug("shared build: no redis client", exc_info=True)
        _bump_failure(namespace, FAIL_NO_CLIENT)
        return False, None, 0.0

    redis_key = redis_key_for(namespace, key)
    result = await _rc.bounded_redis_call(
        lambda: client.get(redis_key), deadline_ms=REDIS_READ_DEADLINE_MS
    )
    if result.is_failure:
        # The two states `is_failure` folds are the two remedies: a stall is the
        # deadline against the artifact's size, an error is the connection.
        _bump_failure(
            namespace,
            FAIL_READ_TIMEOUT if result.status == _rc.TIMEOUT else FAIL_READ_ERROR,
        )
        return False, None, 0.0
    if not result.is_ok:
        _bump(namespace, "cross_worker_misses")
        return False, None, 0.0

    raw = _wire_decode_bytes(result.value)
    if raw is None:
        _bump_failure(namespace, FAIL_UNDECODABLE_WIRE)
        return False, None, 0.0

    try:
        envelope = _loads_json(raw)
    except UnicodeDecodeError:
        _bump_failure(namespace, FAIL_UNDECODABLE_WIRE)
        return False, None, 0.0
    except (ValueError, TypeError):
        _bump_failure(namespace, FAIL_BAD_JSON)
        return False, None, 0.0
    if not isinstance(envelope, dict):
        _bump_failure(namespace, FAIL_BAD_ENVELOPE)
        return False, None, 0.0
    version = envelope.get("v")
    if version != WIRE_ENVELOPE_VERSION:
        # A well-formed envelope of ANOTHER version is the other half of a
        # mid-release fleet, not corruption — so it is a MISS, on the same
        # reading as the namespace/key mismatch below. Counting it as a failure
        # would light the failure rail on every deploy for one TTL and teach
        # everyone to ignore it. A `v` that is not an int at all is malformed.
        if isinstance(version, int) and not isinstance(version, bool):
            _bump(namespace, "cross_worker_misses")
        else:
            _bump_failure(namespace, FAIL_BAD_ENVELOPE)
        return False, None, 0.0

    # A digest is a hash. Identity is the stored key repr, checked here, so a
    # collision between two distinct cache keys can only cost a rebuild.
    if envelope.get("ns") != namespace or envelope.get("k") != repr(key):
        _bump(namespace, "cross_worker_misses")
        return False, None, 0.0

    stored_wall = envelope.get("stored_wall")
    if not isinstance(stored_wall, (int, float)) or isinstance(stored_wall, bool):
        _bump_failure(namespace, FAIL_BAD_STORED_WALL)
        return False, None, 0.0
    # Wall clock, because L1's monotonic clock means nothing in the process that
    # wrote this. A negative age is a writer whose clock runs ahead: the entry is
    # YOUNGER than it looks, so clamping to 0 is the conservative reading.
    age_s = max(0.0, time.time() - float(stored_wall))
    if age_s > ttl_s:
        _bump(namespace, "cross_worker_misses")
        return False, None, 0.0
    # LAT-P271. Checked AFTER the TTL so the two stay distinguishable, and the
    # entry is left in Redis: this caller is declining it, not condemning it.
    if read_bound is not None and age_s > read_bound:
        _bump(namespace, "cross_worker_declined_age")
        return False, None, 0.0

    try:
        raw_payload = envelope["payload"]
        value = decode_shared_payload(raw_payload)
    except Exception:
        logger.warning(
            "shared build: undecodable payload for namespace=%s — building", namespace
        )
        _bump_failure(namespace, FAIL_UNDECODABLE_PAYLOAD)
        return False, None, 0.0

    sink = _CROSS_WORKER_PAYLOAD_VAR.get()
    if sink is not None and isinstance(raw_payload, str):
        sink.append(raw_payload)
    _bump(namespace, "cross_worker_hits")
    return True, value, age_s


async def _publish_cross_worker(
    namespace: str, key: tuple, value: Any, ttl_s: float
) -> None:
    """Publish `value` to the Redis tier. Best-effort, bounded, never raises.

    Called AFTER the singleflight lock is released, so a slow publish delays
    nobody: the value is already in L1 and already returned to its builder.
    """
    if not cross_worker_enabled() or ttl_s <= 0:
        return
    from app.utils import request_cache as _rc

    preencoded = _PREENCODED_PUBLISH_PAYLOAD_VAR.get()
    if isinstance(preencoded, str):
        payload = preencoded
    else:
        try:
            payload = encode_shared_payload(value)
        except Exception as exc:
            # Fail-closed on sharing. A payload we cannot represent losslessly is
            # never published half-right — the next worker rebuilds instead.
            logger.warning(
                "shared build: namespace=%s not publishable (%s) — local tier only",
                namespace,
                exc,
            )
            _bump(namespace, "cross_worker_publish_refused")
            return

    envelope = json.dumps(
        {
            "v": WIRE_ENVELOPE_VERSION,
            "ns": namespace,
            "k": repr(key),
            "stored_wall": time.time(),
            "payload": payload,
        },
        separators=(",", ":"),
        ensure_ascii=False,
    )
    # Two bounds, two reasons (LAT-P221). The decode budget is checked on the
    # JSON, because that is what a reader has to parse; the storage budget is
    # checked on the compressed blob, because that is what Redis has to hold.
    size = len(envelope.encode("utf-8", "replace"))
    if size > MAX_ENVELOPE_BYTES:
        logger.warning(
            "shared build: namespace=%s envelope %s bytes over decode cap %s "
            "— local tier only",
            namespace,
            size,
            MAX_ENVELOPE_BYTES,
        )
        _bump(namespace, "cross_worker_publish_refused")
        return

    blob = wire_encode(envelope)
    if len(blob) > MAX_STORED_BYTES:
        logger.warning(
            "shared build: namespace=%s stored %s bytes over storage cap %s "
            "(envelope %s) — local tier only",
            namespace,
            len(blob),
            MAX_STORED_BYTES,
            size,
        )
        _bump(namespace, "cross_worker_publish_refused")
        return

    try:
        client = await _shared_redis_client()
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.debug("shared build: no redis client for publish", exc_info=True)
        _bump_failure(namespace, FAIL_PUBLISH_NO_CLIENT)
        return

    redis_key = redis_key_for(namespace, key)
    # `EX` is the backstop; the reader's own age check against `stored_wall` is
    # the bound. Ceil so a sub-second TTL still produces a legal expiry.
    expire_s = max(1, int(ttl_s) + 1)
    result = await _rc.bounded_redis_call(
        lambda: client.set(redis_key, blob, ex=expire_s),
        deadline_ms=REDIS_PUBLISH_DEADLINE_MS,
        treat_none_as_miss=False,
    )
    if result.is_failure:
        _bump_failure(
            namespace,
            (
                FAIL_PUBLISH_TIMEOUT
                if result.status == _rc.TIMEOUT
                else FAIL_PUBLISH_ERROR
            ),
        )
        return
    _bump(namespace, "cross_worker_publishes")


async def get_or_build(
    namespace: str,
    key: tuple,
    builder: Callable[[], Awaitable[Any]],
    *,
    ttl_s: Optional[float] = None,
    max_age_s: Optional[float] = None,
    reuse_sink: Optional[list] = None,
    clock: Optional[Callable[[], float]] = None,
    publish_if: Optional[Callable[[Any], bool]] = None,
) -> Any:
    """Return the shared artifact for `(namespace, key)`, building it if needed.

    `key` must contain ONLY principal-independent inputs; `builder` must be a
    pure function of them. Every guard failure degrades to calling `builder`.

    Tiers, in order (LAT-P103): process-local dict → Redis → `builder`. The
    Redis hop happens only after the local tier has already missed, so a warm
    worker pays nothing for it and a cold one trades ~1ms against the rebuild.

    `max_age_s` (LAT-P271) narrows what may be READ without touching what is
    written: an artifact older than it is declined, rebuilt, and republished on
    the namespace's own TTL. Defaults to the ambient `bind_max_shared_age`
    bound, which is `None` — the namespace TTL — for every caller that has not
    asked for a narrower one.

    A caller may use `publish_if` to serve a usable partial build to this
    request while keeping both shared tiers reserved for complete builds.
    """
    _clock = clock or time.monotonic
    _ttl = shared_build_ttl_s(namespace) if ttl_s is None else ttl_s
    _read_bound = _shared_read_bound(
        _ttl, _max_shared_age_var.get() if max_age_s is None else max_age_s
    )

    if _ttl <= 0:
        _stats["builds"] += 1
        return await builder()

    try:
        assert_shared_key(key)
    except NotPlainData:
        logger.warning(
            "shared build key refused for namespace=%s — building unshared", namespace
        )
        _stats["refused"] += 1
        _stats["builds"] += 1
        return await builder()

    ok, value, age_s = _read_fresh(namespace, key, _ttl, _clock(), _read_bound)
    if ok:
        # L1 hit — the Redis tier is never consulted here. This is the path the
        # module docstring's "deliberately NOT Redis" sentence is about, and it
        # is byte-for-byte the path LAT-P084 shipped.
        _note_reuse(namespace, reuse_sink, SHARED_TIER_LOCAL)
        _note_age(namespace, age_s)
        return _materialize_l1_value(value)

    lock = _lock_for(namespace, key)
    acquired = False
    if lock.locked():
        _stats["coalesced"] += 1
    try:
        await asyncio.wait_for(lock.acquire(), timeout=LOCK_WAIT_S)
        acquired = True
    except (asyncio.TimeoutError, RuntimeError):
        # A wedged or cross-loop lock must never wedge the endpoint. Build
        # unshared — exactly today's behaviour.
        logger.warning(
            "shared build lock unavailable for namespace=%s — building unshared",
            namespace,
        )
        _stats["builds"] += 1
        return await builder()

    preencoded_for_publish: Optional[str] = None
    try:
        # Re-read under the lock: the caller we queued behind may have just
        # stored it, which is the whole point of coalescing.
        #
        # LAT-P277: this request's decline, if it declines, was already counted
        # by the read above — see `count_decline` in `_read_fresh`.
        ok, value, age_s = _read_fresh(
            namespace, key, _ttl, _clock(), _read_bound, count_decline=False
        )
        if ok:
            _note_reuse(namespace, reuse_sink, SHARED_TIER_LOCAL)
            _note_age(namespace, age_s)
            return _materialize_l1_value(value)

        # LAT-P103: L1 missed, so the alternative is a 683-1249ms rebuild.
        # THAT is what the bounded Redis hop is being weighed against — not
        # against a hit. A cold worker (fresh dyno, restarted worker, or simply
        # one of the other `WEB_CONCURRENCY` processes) reaches the artifact
        # here instead of rebuilding it.
        cw_payloads: list[Optional[str]] = []
        cw_token = _CROSS_WORKER_PAYLOAD_VAR.set(cw_payloads)
        try:
            ok, value, age_s = await _read_cross_worker(namespace, key, _ttl, _read_bound)
        finally:
            _CROSS_WORKER_PAYLOAD_VAR.reset(cw_token)
        if ok:
            # Promote into L1 so this worker's NEXT request skips the hop too.
            #
            # BACKDATED BY THE AGE IT ARRIVED WITH (LAT-P229). Storing `_clock()`
            # here — which is what this line did — reset the artifact's age to
            # zero, so an entry read from Redis at 59s under a 60s TTL got a
            # second full TTL locally and the real staleness bound was 2 x TTL.
            # The promotion is still right; only the timestamp was.
            #
            # `age_s` is a DURATION measured on the wall clock, and `_clock()` is
            # monotonic. Subtracting one from the other is sound because only the
            # difference is ever read (`_read_fresh` compares `now - stored_at`),
            # and durations are the same quantity on both clocks.
            stored_entry: Any
            if namespace in _COMPRESSED_L1_NAMESPACES:
                cw_raw = cw_payloads[0] if cw_payloads else None
                if isinstance(cw_raw, str):
                    stored_entry = _compress_l1_payload_str(cw_raw)
                else:
                    try:
                        stored_entry = _compress_l1_payload_str(
                            encode_shared_payload(value)
                        )
                    except Exception:
                        stored_entry = copy.deepcopy(value)
            else:
                stored_entry = copy.deepcopy(value)
            entries = _store.setdefault(namespace, {})
            entries[key] = (_clock() - age_s, stored_entry)
            _evict_if_needed(entries, namespace)
            _note_reuse(namespace, reuse_sink, SHARED_TIER_CROSS_WORKER)
            _note_age(namespace, age_s)
            return value

        _stats["builds"] += 1
        built = await builder()

        if publish_if is not None and not publish_if(built):
            _stats["refused"] += 1
            return built

        try:
            # LAT-P274: the count this walk has always taken and always discarded.
            _note_nodes(namespace, assert_plain_data(built))
        except NotPlainData as exc:
            # Fail-closed on sharing, fail-open on the response.
            logger.warning(
                "shared build for namespace=%s refused (%s) — returning unshared",
                namespace,
                exc,
            )
            _stats["refused"] += 1
            return built

        built_entry: Any
        if namespace in _COMPRESSED_L1_NAMESPACES:
            try:
                preencoded_for_publish = encode_shared_payload(built)
                built_entry = _compress_l1_payload_str(preencoded_for_publish)
            except Exception:
                preencoded_for_publish = None
                built_entry = copy.deepcopy(built)
        else:
            built_entry = copy.deepcopy(built)
        entries = _store.setdefault(namespace, {})
        entries[key] = (_clock(), built_entry)
        _evict_if_needed(entries, namespace)
        # Age zero — this request BUILT it. Recorded rather than skipped so an
        # empty age sink means "no shared artifact was consumed at all" and not
        # "the instrument was silent" (LAT-P230).
        _note_age(namespace, 0.0)
    finally:
        if acquired:
            lock.release()

    # Reached ONLY by the build-and-store path — every other path above returns
    # inside the `try`. Publishing HERE, outside the lock, is what keeps a slow
    # or stalled Redis write from holding a coalescing waiter: the value is
    # already in L1 and already owed to its builder.
    pub_token = _PREENCODED_PUBLISH_PAYLOAD_VAR.set(preencoded_for_publish)
    try:
        await _publish_cross_worker(namespace, key, built, _ttl)
    except asyncio.CancelledError:
        raise
    except Exception:  # pragma: no cover - publish is best-effort by contract
        logger.debug("shared build publish failed", exc_info=True)
    finally:
        _PREENCODED_PUBLISH_PAYLOAD_VAR.reset(pub_token)
    return built


# --------------------------------------------------------------------------
# key helpers
# --------------------------------------------------------------------------


def time_bucket(now: datetime, seconds: float) -> int:
    """A coarse, principal-independent time component for a shared key.

    Bucketing on the clock — NOT on an offset from a per-request `now` — is what
    makes two principals arriving 200ms apart land on the SAME key.

    It is NOT a staleness bound (LAT-P104 corrects the sentence that used to
    stand here). An entry is served only while `age < TTL` *and* the bucket has
    not turned, so staleness is `min(TTL, bucket)` and a bucket wider than the
    TTL changes nothing about how stale a reader can get. What the width does
    govern is how much still-fresh work the key throws away: pass
    `clock_bucket_s()` rather than a literal unless you have enumerated the
    boundaries your build actually moves on.
    """
    return int(now.timestamp()) // max(1, int(seconds))


def digest_of(values: Iterable[str]) -> str:
    """A short, order-independent digest of a string set, for use in a key.

    The candidate canonical-key set can hold thousands of entries; hashing it
    keeps the cache key a single scalar instead of a multi-thousand-element
    tuple that would be re-hashed on every lookup.
    """
    import hashlib

    h = hashlib.md5()
    for v in sorted(values):
        h.update(v.encode("utf-8", "replace"))
        h.update(b"\x00")
    return h.hexdigest()
