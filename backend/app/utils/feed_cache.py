"""Shared helpers for Discover feed response cache management."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)

FEED_RESPONSE_CACHE_PREFIX = "feed_cache"
FEED_RESPONSE_STALE_TTL_SECONDS = 300

# LAT-P001: ASGI-scope marker that tells ``GET /api/feed`` to skip the response
# cache READ and genuinely rebuild. Lives in the scope (not a header/query param)
# precisely so no HTTP caller can set it — see the note at its use site.
FEED_PREWARM_SCOPE_KEY = "bainluck_feed_prewarm"
FEED_STALE_REFRESH_ALLOW_MACHINERY_SCOPE_KEY = "bainluck_feed_stale_refresh_allow_machinery"

# Scope slot the route writes the RESOLVED cache key back into during a pre-warm,
# so the warmer publishes under the exact key the request path would read.
FEED_PREWARM_KEY_SCOPE_KEY = "bainluck_feed_prewarm_key"

# #12041: Scope slot the route writes the opening-seating withholding summary
# back into during a pre-warm, so the warmer reports and escalates held-back
# cards per shape without coupling the public response payload to internal state.
FEED_PREWARM_OPENING_SCOPE_KEY = "bainluck_feed_prewarm_opening"

# #12288: Scope slot the route writes the freshly built anonymous page-base deck
# and cache shape into during a pre-warm so the warmer can publish the
# `machinery=1` Discover response and `:machinery` page base from the same DB
# build in pure Python (<5 ms, zero duplicate DB queries) via sync Redis.
FEED_PREWARM_MACHINERY_BASE_SCOPE_KEY = "bainluck_feed_prewarm_machinery_base"

# Response-cache TTLs by principal (see ``feed_response_cache_ttl``).
FEED_RESPONSE_TTL_ANON_SECONDS = 60
FEED_RESPONSE_TTL_IDENTIFIED_SECONDS = 5
FEED_RESPONSE_TTL_MY_TEAMS_SECONDS = 30

# --- #2216: live-awareness -----------------------------------------------------
# The principal TTLs above ask WHO is reading. They never ask WHAT the page
# contains, so a page holding an in-progress game aged exactly as long as a page
# of futures: 30-60s fresh, +300s on the stale mirror, and an UNBOUNDED
# process-local last-good behind that. Alex's push alert said 1-0 while both My
# Stuff cards said 0-0; the DB and ``GET /api/events/{id}`` both had 0-1. The
# write side was right and the page cache served an older payload as current.
#
# ``GET /api/events/{id}`` has never had this bug because it stores the event's
# status beside the payload and picks its TTL FROM that status
# (``routes/events.py:1841`` / ``:5771-5773``). These constants are that same
# rule for the card path, with the state read off the payload instead of a
# single row — a feed page is "live" when any card on it is.
#
# THE NUMBER, written down and defended: **60 seconds is the live ceiling** —
# the oldest a payload containing a live card may be and still be served.
#   * 30s fresh mirrors ``_EVENT_DETAIL_LIVE_TTL`` exactly. The detail route and
#     the card route read the SAME ORM fields; two different answers about the
#     same score is the defect, so they get one staleness rule.
#   * 60s on the stale mirror and on last-good is the actual fix. Fresh was
#     never the problem (30s); 30 + 300 = 330s, unbounded on a Redis blip, was.
#   * Past the ceiling the page is REBUILT, not served older. A five-minute-old
#     score printed as current is the app lying quietly, and the reliability bar
#     is "the app does what it's supposed to do".
# Anti-stampede is preserved by the per-key singleflight, not by the ceiling:
# waiters coalesce onto one leader, so refusing a stale live page costs one
# build per key per process, never a herd.
FEED_RESPONSE_TTL_LIVE_SECONDS = 30
FEED_RESPONSE_STALE_TTL_LIVE_SECONDS = 60
FEED_LAST_GOOD_MAX_AGE_LIVE_SECONDS = 60

# Decision 346: A (#13443): Discover pages that are live ONLY through a
# grouping (bundle holding live child games, with no standalone live game card)
# use a 120s hard ceiling while `prewarm_live_feed_shapes` overruns its 30s
# slot. Tightens back to 60 when #13445 is done — one-line change here.
FEED_RESPONSE_STALE_TTL_LIVE_GROUPING_ONLY_SECONDS = 120

# --- #2236: the republish period lives beside the ceiling it must respect ------
# The ceiling above is a bound on how OLD a served live payload may be. A warmer
# is the thing that keeps a key from ever reaching it. Those are two halves of
# one contract, and #2236 happened because they were written in two files: the
# ceiling here at 60 s, the warm rail's period in
# `tasks/__init__.py`'s beat schedule at 120 s, and nothing anywhere compared
# them. Both numbers were individually correct and their PRODUCT was that every
# live-containing feed shape paid a full cold build once a minute, forever,
# while the warm rail reported success — because it had genuinely warmed a key
# that then died a full minute before its next chance to be refreshed.
#
# So the period is declared HERE, three lines under the ceiling, and the
# arithmetic that ties them is a function rather than a comment.
#
#: How often a live-containing shape is republished. Strictly below the ceiling.
#:
#: ⚠️ **THE ID `LAT-P182` IS AMBIGUOUS IN THIS TREE AND IS ALWAYS WRITTEN WITH ITS
#: ISSUE NUMBER FOR THAT REASON.** It also names the cycling-races queue in
#: `app/utils/event_cycling.py` (`#2482`, rolling race editions), which has
#: nothing to do with the feed cache. The latency lane numbered this queue from
#: its SESSION counter rather than the program counter, which had already reached
#: LAT-P257, and by the time the collision was found the sha was certified and
#: could not be renumbered without killing its token. Recorded rather than
#: quietly fixed, on the same reasoning as the Hot List / catalog id collision in
#: CLAUDE.md: **cite it only as `LAT-P182 (#3827)`**. `#3827` is unambiguous.
#:
#: 🔴 **40 -> 30, LAT-P182 (#3827).** The pair below summed to the ceiling
#: EXACTLY — 40 + 20 == 60 — and the file said so twice without ever saying that
#: a sum which only just fits is a sum that fits under no other condition. With
#: the warmer healthy and holding its schedule (LAT-P179: `prewarm_age_s` max
#: 41.4 s against a 40 s period, 21 samples), 12 of 132 measured front-page reads
#: still paid a 1.49-2.25 s cold build off a 0.26 s median, and the misses fell
#: only in the t=0/40/80 s read classes. Zero headroom is a rail with no
#: tolerance for its own lateness, and a beat has lateness.
#:
#: The ceiling did NOT move to buy this and must not: 60 s is #2216's product
#: rule (see the block above), and paying for latency with a staler score is the
#: trade that issue refused. The margin is bought on the refresh side, where it
#: costs passes rather than truth.
FEED_LIVE_REPUBLISH_PERIOD_S = 30
#: Wall budget for ONE republish pass. Not headroom — it is the second term of
#: the invariant: even a pass that burns its entire budget must still land
#: before the PREVIOUS publication's stale mirror expires.
FEED_LIVE_REPUBLISH_BUDGET_S = 20

#: The slack the #2236 invariant must carry, and what that slack IS FOR.
#:
#: `live_republish_headroom_s()` computes `CEILING - PERIOD - BUDGET`. Until
#: LAT-P182 (#3827) the guard on it asserted `>= 0`, which admitted the equality case —
#: and the equality case is not a satisfied invariant, it is an invariant that
#: holds only while every pass fires at its exact period. Restated with the term
#: the original derivation left implicit, the worst case is
#:
#:     PERIOD + lateness + (this pass's build - the previous pass's build)
#:         <= FEED_RESPONSE_STALE_TTL_LIVE_SECONDS
#:
#: so the headroom is not spare budget. **It is the number of seconds one fire of
#: this beat may run late before a reader eats a cold build**, and at 40 + 20 that
#: number was zero.
#:
#: 🔴 THE SHARPEST FORM, because it is provable from the constants alone and does
#: not depend on any measurement of lateness. The tolerated total is
#: `CEILING - PERIOD`. A build's own contribution to that total is bounded by
#: BUDGET, so:
#:   * at 40, the tolerance was 20 == BUDGET. A single pass that ran SLOWLY but
#:     entirely WITHIN its budget, following a fast one, spent the whole tolerance
#:     by itself — and then any lateness at all, one second, opened a hole. The
#:     rail was one slow database read away from a cold build, with every counter
#:     green and every constant obeyed.
#:   * at 30, the tolerance is 30 > BUDGET. The full budget swing is now absorbed
#:     by construction, and the 10 s below is what is left over for lateness.
#: That is the difference this change buys, and it is why the fix is the PERIOD
#: and not, say, a tighter budget: shrinking BUDGET would also lift the tolerance
#: above the swing, but `live_republish_target_headroom_s()` shows the pass cannot
#: serve its five shapes in less than 12 s of wall, so there is no room there.
#:
#: 10 s, sized against measurement rather than roundness: LAT-P179 measured this
#: rail's worst observed lateness on `realtime` at 1.4 s over 21 samples, so 10 s
#: is ~7x the observed maximum. Today's constants sit EXACTLY on this bound
#: (60 - 30 - 20 == 10), which is deliberate — the reserve is spent, and the next
#: change to any of the three numbers has to say where it is taking it back from.
FEED_LIVE_REPUBLISH_MIN_HEADROOM_S = 10


def warm_rail_max_shared_artifact_age_s() -> float:
    """The oldest shared artifact a WARM REBUILD may consume, in seconds.

    --- LAT-P271 (#2143): the invariant above, applied to the page base --------

    The reserve is derived for the response entry the warmer publishes itself,
    and that entry does NOT spend the artifact age (#3841: "recorded, never
    spent"). The PAGE BASE does — `routes/feed.py` publishes it with
    `oldest_artifact_age_s=_consumed_age_s`, correctly, because the base is the
    whole list and the total-age ceiling is a rule about served content. Nobody
    re-derived the cadence arithmetic for that second publication, so the rail
    has been republishing page one on a 30 s period while the base it publishes
    in the same request lives `CEILING - age`.

    MEASURED ON PRODUCTION 2026-09-18 03:49Z, `/api/admin/feed-live-prewarm/last`:
    `discover_native` reported `artifact_age_s: 31.3`, so its base was born with
    28.7 s of life under a rail that returns in 30 s + up to 20 s of budget. Ten
    samples of `offset=100` at 26 s spacing, fresh session each, took two full
    cold builds — 1.88 s and 2.15 s — while page one stayed warm throughout.

    So the bound is not a new number. Rearranged, the #2236 invariant
    `PERIOD + BUDGET + MIN_HEADROOM == CEILING` says the base clears its own
    republish exactly when `age <= CEILING - PERIOD - BUDGET`, and that quantity
    IS `FEED_LIVE_REPUBLISH_MIN_HEADROOM_S`. Computed from the three constants
    rather than written as 10, so a change to any of them moves this with it
    instead of leaving a stale literal behind — which is the failure mode the
    comment above ("the next change has to say where it is taking it back from")
    is already watching for.
    """
    return max(
        0.0,
        float(FEED_RESPONSE_STALE_TTL_LIVE_SECONDS)
        - float(FEED_LIVE_REPUBLISH_PERIOD_S)
        - float(FEED_LIVE_REPUBLISH_BUDGET_S),
    )

# --- #3233: the term the budget never counted — how much ONE build costs ------
# The two numbers above bound the pass. Neither says anything about the work
# inside it, and that gap is what #3233 measured: the pass ran its targets
# SEQUENTIALLY, each given `BUDGET / N`, and once N reached 5 that slice (4 s)
# fell below the cost of a single feed build. Every target was then started and
# killed — 1,322 passes a day, 290 timeouts in 24 h, nothing published, every
# counter green — and a reader opening the Sports tab paid a 4–6 s cold build
# once a minute.
#
# The generalisation, because this file has now hosted it twice (#2236 was a
# period and a ceiling nobody compared; LAT-P099 was a per-item deadline that
# tightened on every addition):
#
#     A per-item deadline obtained by dividing a wall by an item count drops
#     below the cost of one item as items are added, and at that moment the pass
#     stops doing anything at all rather than doing less.
#
# So the cost of one item is declared here, next to the wall it has to fit in,
# and `live_republish_target_headroom_s()` compares them.

#: What ONE feed build is assumed to cost, as a floor for "is it worth starting".
#: Measured on production 2026-09-05 (#3233): the 40 s rail's targets timed out
#: at slices of 3.5–5.0 s, so a build costs MORE than 5 s; the 120 s host pass
#: times out on `discover` at its own 11.4 s slice, so the tail runs past 11 s.
#: 6 s is deliberately the FLOOR of the observed range and not the tail — it is
#: used to decide whether starting a build can possibly pay, and a floor is the
#: honest bound for that question. A target with less than this left is skipped
#: rather than started, because a build that will be killed costs the same
#: database work as one that completes and publishes nothing.
FEED_PREWARM_MIN_VIABLE_BUILD_S = 6.0

#: How many republish targets may build AT ONCE.
#:
#: Concurrency is the only lever #2236 leaves. The wall cannot grow: it is the
#: BUDGET term of the invariant, and every second added to it comes out of
#: `FEED_LIVE_REPUBLISH_MIN_HEADROOM_S`, which LAT-P182 (#3827) has already spent on beat
#: lateness (`PERIOD + BUDGET + MIN_HEADROOM == 60` exactly, and before LAT-P182 (#3827)
#: it was `PERIOD + BUDGET == 60` with nothing held back at all). Meanwhile five
#: sequential 6 s builds need 30 s, which no ordering fits into 20 s.
#:
#: 3 is bounded by the task database pool, not chosen: `tasks/base.py` declares
#: `pool_size=3, max_overflow=2`. Three concurrent builds take the pooled slots
#: and leave the overflow entirely to co-resident tasks, so this is the largest
#: value that never reaches for overflow. `test_live_prewarm_concurrency.py`
#: reads that pool out of the source rather than restating it.
FEED_LIVE_REPUBLISH_CONCURRENCY = 3


def live_republish_target_headroom_s(target_count: int) -> float:
    """Spare wall seconds after serving ``target_count`` targets. Negative = cannot.

    The second invariant of the republish pass, stated once (#3233):

        ceil(N / CONCURRENCY) * MIN_VIABLE_BUILD_S <= BUDGET

    Read it as waves. With ``CONCURRENCY`` builds in flight at a time, N targets
    take ``ceil(N / CONCURRENCY)`` waves, and a wave cannot be assumed cheaper
    than one build. If the waves do not fit the wall, the pass is structurally
    unable to serve its targets no matter how the budget is divided — which is
    the state #3233 found, where the division itself was the mechanism.

    A function and not an import-time ``assert`` for the same reason as
    `live_republish_headroom_s()`: a guard test should fail loudly by name rather
    than take a dyno down. It is what makes a shape added past the pass's real
    capacity fail at the moment of the addition instead of a day later in
    production.

    At the numbers declared above that capacity is
    ``CONCURRENCY * floor(BUDGET / MIN_VIABLE_BUILD_S)`` = 9 shapes, and today's
    five sit at 8 s of headroom. The capacity is stated because it was NOT
    obvious: the first draft of #3233 asserted a sixth shape would trip this, and
    the arithmetic says the tenth does. A bound nobody has evaluated is a bound
    nobody knows the value of.
    """
    if target_count <= 0:
        return float(FEED_LIVE_REPUBLISH_BUDGET_S)
    waves = math.ceil(target_count / FEED_LIVE_REPUBLISH_CONCURRENCY)
    return FEED_LIVE_REPUBLISH_BUDGET_S - waves * FEED_PREWARM_MIN_VIABLE_BUILD_S


def live_republish_headroom_s() -> int:
    """Seconds of slack in the #2236 invariant. Negative means it is violated.

    The invariant, stated once so it cannot be re-derived differently by the
    next reader:

        PERIOD + BUDGET + MIN_HEADROOM <= FEED_RESPONSE_STALE_TTL_LIVE_SECONDS

    Read it as a worst case, not an average. A pass fires at t=0 and publishes a
    payload whose stale mirror dies at t=60. The next pass fires at t=PERIOD and
    may take up to BUDGET before it publishes. If PERIOD + BUDGET exceeds the
    ceiling there is a window in which the key is simply gone and a user eats a
    cold build — which is exactly the state #2236 measured, with PERIOD=120 and
    no budget term at all.

    🔴 **LAT-P182 (#3827): the third term, and why `<=` was the bug.** The two
    terms above are the whole worst case only if the beat is PUNCTUAL. It is not,
    and nothing makes it so — the pass fires at PERIOD *plus* whatever lateness
    the queue imposes. So the honest statement is

        PERIOD + lateness + (this build - the previous build) <= CEILING

    and since a build is bounded by BUDGET, what this function returns is exactly
    the LATENESS THIS RAIL TOLERATES. At 40 + 20 == 60 it returned zero: a rail
    that survived only a beat that never ran a second late. That is not a
    hypothetical — with the warmer measurably healthy, 12 of 132 front-page reads
    still paid a ~2 s cold build, in the read classes that fall on the period
    boundary. The guard therefore requires `>= FEED_LIVE_REPUBLISH_MIN_HEADROOM_S`
    and not `>= 0`; the `=` in the old assertion was the entire defect.

    It is a function and not a bare `assert` at import time because a guard test
    should FAIL, loudly and by name, rather than take the web dyno down.
    """
    return (
        FEED_RESPONSE_STALE_TTL_LIVE_SECONDS
        - FEED_LIVE_REPUBLISH_PERIOD_S
        - FEED_LIVE_REPUBLISH_BUDGET_S
    )


# --- LAT-P230 (#3144): the OTHER term the ceiling never counted ---------------
def live_total_age_headroom_s(
    oldest_artifact_age_s: float,
    *,
    ceiling_seconds: int = FEED_RESPONSE_STALE_TTL_LIVE_SECONDS,
) -> int:
    """Seconds a live payload may still be CACHED for, given its inputs' age.

    The ceiling above bounds how old a served live payload may be. It was written
    when a payload's age started at zero — the build read the database, and the
    only clock that then ran was the response cache's. Once a build can be
    assembled from a SHARED ARTIFACT that was already N seconds old
    (`principal_independent_cache`), the two ages ADD:

        artifact_age + response_age <= FEED_RESPONSE_STALE_TTL_LIVE_SECONDS

    Nothing anywhere compared them, which is #2236's shape exactly — two
    individually-correct numbers whose PRODUCT nobody computed. So the sum is a
    function beside the ceiling it protects rather than an assumption at a call
    site, on the same reasoning that put `live_republish_headroom_s()` here.

    This became load-bearing when LAT-P230 raised `market_load`'s TTL to 120s. It
    is deliberately NOT scoped to that artifact: `market_load` cannot itself make
    a payload live (see the guard in `test_shared_artifact_total_age_lat_p230.py`),
    so the term this function adds is today usually zero. It exists for the NEXT
    namespace given a long TTL — the one whose exemption nobody will re-derive.

    Returns 0 once the inputs alone have spent the ceiling. The payload is then
    not cached at all, so the next reader REBUILDS rather than being served
    something older — which is what #2216 requires ("past the ceiling the page is
    REBUILT, not served older").

    The age is rounded UP, not truncated. TTLs are whole seconds and artifact ages
    are not, so the fractional part has to go somewhere; `int()` would round the
    INPUT'S age down and hand the difference to the response, which is the
    generous direction on a correctness bound. A 59.9s-old artifact has spent 60
    seconds of the ceiling, not 59.
    """
    spent = math.ceil(max(0.0, oldest_artifact_age_s))
    return max(0, int(ceiling_seconds) - spent)


def nonlive_total_age_headroom_s(strict_artifact_age_s: float) -> int:
    """`live_total_age_headroom_s` for a page with no live card (#1480, N-strict).

    Spent only on the age of `principal_independent_cache.STRICT_AGE_NAMESPACES`
    artifacts — game readings a request used to read for itself — so a non-live
    page built from one stays within `FEED_RESPONSE_STALE_TTL_SECONDS` of the
    reading, exactly as when the request read it. Rounded up for the same reason.
    """
    spent = math.ceil(max(0.0, strict_artifact_age_s))
    return max(0, FEED_RESPONSE_STALE_TTL_SECONDS - spent)

# LAT-P089 operator kill switch for the inert-principal share.
FEED_INERT_PRINCIPAL_SHARE_ENV = "FEED_INERT_PRINCIPAL_SHARE"
_INERT_SHARE_OFF_VALUES = frozenset({"0", "false", "no", "off"})


def inert_principal_share_enabled() -> bool:
    """Whether an inert principal may read the anonymous cache entry.

    ``FEED_INERT_PRINCIPAL_SHARE=0`` turns the LAT-P089 share off process-wide
    without a code change, mirroring ``FEED_SHARED_BUILD_TTL_S=0`` for #2143's
    module.

    It exists because the correctness argument, though sound, is an EQUALITY
    ARGUMENT — if some future field makes a personalized context compare equal
    to the default one, identified users start receiving anonymous content, and
    the only other remedy is a full deploy cycle. An operator lever must be
    faster than a release when the failure mode is "the wrong person's feed".

    Unset (the normal state) means ENABLED. Anything unrecognised also means
    enabled, deliberately: a typo'd config value must not silently switch off a
    latency fix and leave everyone wondering why the cold builds came back.
    """
    raw = os.environ.get(FEED_INERT_PRINCIPAL_SHARE_ENV)
    if raw is None:
        return True
    return str(raw).strip().lower() not in _INERT_SHARE_OFF_VALUES


# --- LAT-P141: the page base ---------------------------------------------------
# ``GET /api/feed`` builds the WHOLE ranked list on every request and then does
# ``feed_items[offset : offset + limit]``. ``offset`` reaches the build at
# exactly one place — that slice. Every other stage (pools, scoring, the display
# chain) depends on ``limit`` and the shape, never on the offset.
#
# The response cache, however, keys on ``offset``. So page 2 is a different key
# holding the same build, nobody warms it, and it is a guaranteed cold build.
# Measured on production 2026-08-30, one fresh ``x-session-id`` per sample,
# native Discover shape (``limit=50&event_pct=0.15``):
#
#     offset=0    46 ms   shared_hit
#     offset=50   1,329 ms   miss
#     offset=100  1,232 ms   miss
#     web offset=20  1,033 ms   miss     offset=40  1,164 ms   miss
#
# ``total`` was 105, i.e. the entire feed is three native pages, and the second
# and third cost 28x the first for a list the server had already built and
# thrown away.
#
# The page base is that list, stored once. One entry per shape-minus-offset
# serves every page of it.
#
# 🔴 IT IS ALWAYS THE ANONYMOUS BUILD, AND THAT IS STRUCTURAL, NOT A CONVENTION.
# This key takes no ``user_id`` and no ``session_id`` — not "defaulted to None",
# ABSENT — so no caller can key a personalized list into it by passing the wrong
# argument. The route publishes and reads it only under LAT-P089's own equality
# predicate (``ctx == PersonalizationContext()``), which is the already-ratified
# proof that such a build is byte-identical to the anonymous one. This inherits
# that argument rather than inventing a second one.
FEED_PAGE_BASE_CACHE_PREFIX = f"{FEED_RESPONSE_CACHE_PREFIX}:pagebase"

# The prefix is deliberately UNDER ``feed_cache:`` so
# ``invalidate_feed_response_cache``'s ``feed_cache:*`` scan already deletes
# bases and their stale mirrors. An invalidation that cleared the pages but left
# the base behind would re-serve the pre-invalidation list on the next scroll.
FEED_PAGE_BASE_ENV = "FEED_PAGE_BASE"
_PAGE_BASE_OFF_VALUES = frozenset({"0", "false", "no", "off"})

#: Where a stored base keeps its CERT-409 build time. Not ``cache.built_at``,
#: because ``cache`` describes a serve and the base is never served as-is.
FEED_PAGE_BASE_BUILT_AT_FIELD = "_page_base_built_at"

# --- #11259: the base's durable last-good copy ---------------------------------
# A build that misses the request budget serves process-local last-good or a
# truthful `unavailable` (#10534). Process-local means a release wipes it on
# every dyno, and a reader can always land on a dyno that never held one. The
# Redis tiers above it last 300 s at most, so when every build fails for longer
# than that — measured twice on 2026-10-19: ~2.5 min after release v5793, ~3.3
# min under the 06:30Z retention collapse — a fresh reader is served an EMPTY
# Discover after a 25 s wait.
#
# So each published base also writes one longer-lived copy, read ONLY by the
# terminals that would otherwise serve `unavailable`. It is never a read tier:
# an ordinary request still builds once the stale mirror lapses.
#
# The age bound is on the CONTENT (the base's CERT-409 origin), not the copy:
#   * a base holding a live game: FEED_LAST_GOOD_MAX_AGE_LIVE_SECONDS, the same
#     ceiling every other last-good tier applies;
#   * otherwise: 30 minutes. Process-local last-good has NO age bound for a
#     page without a live game, so this is stricter than what is already
#     served, and covers both measured outages tenfold.
# Under the base's own key, so `invalidate_feed_response_cache`'s
# `feed_cache:*` scan deletes it with the base. Stored in the shared cache's
# zlib wire form: a web Discover deck is ~0.6 MB of JSON, held six times longer
# than its stale mirror in a 100 MB allkeys-lru Redis.
FEED_PAGE_BASE_LAST_GOOD_SUFFIX = ":last_good"
# #11259: durable emergency copy kept 6 hours in Redis (read ONLY by the
# incomplete-build emergency terminal when a cold build runs out of time).
# Stale live and already-started event cards are stripped past the 60s live
# ceiling so overnight or mid-game budget misses never serve an empty page
# and never serve a stale live score.
FEED_PAGE_BASE_LAST_GOOD_MAX_AGE_SECONDS = 21600
#: #16613: the oldest spare of the page WITH the week's groupings that a reader gets.
#: Past it the plain page's spare is served, as before. Shorter than the bound above,
#: because a grouping the owner takes off Discover has to leave it within minutes and
#: nobody filters a stored page for that. The pre-warm writes this spare every minute.
FEED_MACHINERY_SPARE_MAX_AGE_SECONDS = 900

#: #5105. Folded into BOTH cache keys when a build opted into opening seating
#: (``discover_opening_seating.seat_opening``). A seated deck and an unseated
#: deck are two different lists, so a page — or a whole-deck base — built under
#: one policy must never be read back under the other. The literal is the SAME
#: one `feed_editions.edition_policy_fingerprint` folds in, deliberately: the
#: cache entry and the edition minted from it then name one policy, not two
#: that merely agree today. Duplicated rather than imported because
#: `feed_editions` already imports this module; a test pins the two equal.
#: Bump the version (``-v2``) when the seating rule changes what it seats —
#: that is a new list, and the old pages must miss rather than be reused.
FEED_OPENING_SEATING_KEY_MARKER = "seat=opening-v1"


def feed_page_base_enabled() -> bool:
    """Whether the offset-independent page base may be read or published.

    Its own lever, not ``FEED_INERT_PRINCIPAL_SHARE``'s. The two share a
    soundness argument but not a failure mode: turning the inert share off is
    "stop letting sessions read the anonymous entry", turning this off is "stop
    serving pages from a stored list". An operator narrowing one should not have
    to accept the other.

    Unset means ENABLED, and an unrecognised value also means enabled — same
    reasoning as ``inert_principal_share_enabled``.
    """
    raw = os.environ.get(FEED_PAGE_BASE_ENV)
    if raw is None:
        return True
    return str(raw).strip().lower() not in _PAGE_BASE_OFF_VALUES


#: Explicit contract version for cross-limit anonymous page-base reuse (#13573).
#: Bump whenever ``limit`` begins altering ``apply_discover_display_chain`` or
#: built-deck order/membership outside the final slice.
FEED_PAGE_BASE_REUSE_VERSION: int = 1


def feed_page_base_fallback_limits(
    *,
    limit: int,
    include_events: bool = True,
    include_futures: bool = True,
) -> tuple[int, ...]:
    """Prewarmed page-base ``limit`` candidates that build the identical deck (#13573).

    Since #5101 (``DISCOVER_COMPOSITION_WINDOW = 20``), ``limit`` only slices the
    finished deck at pagination rather than changing what ``get_feed`` builds.
    Warming populates ``limit=50`` / ``limit=20`` (and ``limit=200`` for
    events-only shapes), so any non-prewarmed ``limit`` (e.g. ``limit=5``) can
    safely slice those warm bases instead of triggering a cold Discover build.
    """
    if include_futures:
        candidates = (50, 20)
    elif include_events:
        candidates = (200,)
    else:
        return ()
    return tuple(cand for cand in candidates if cand != int(limit))


def feed_page_base_cache_key(
    *,
    sport: Optional[str] = None,
    limit: int,
    include_events: bool = True,
    include_futures: bool = True,
    tags: Optional[str] = None,
    event_pct: Optional[float] = None,
    my_teams_only: bool = False,
    mode: Optional[str] = None,
    category: Optional[str] = None,
    collections: Optional[str] = None,
    opening_seating: bool = False,
    fun_admission: bool = False,
) -> str:
    """Key for one stored, offset-independent Discover build.

    Every parameter here is a build input. ``offset`` is absent because it is
    not one, and no principal appears because the base is only ever the
    anonymous build (see the block comment above).

    ``limit`` stays in the key for backward-compatible key isolation (and
    ``tests/test_feed_page_base_p141.py`` below pins this signature against
    ``get_feed``'s ``_cache_shape``), even though since #5101
    ``apply_discover_display_chain`` composes over a fixed window of 20
    independent of ``limit`` — so native (50) and web (20) produce the same
    ordered list (`#13445` Option 2 derives the ``limit=20`` sibling from the
    ``limit=50`` parent's page base).

    ``tests/test_feed_page_base_p141.py`` pins this signature against
    ``get_feed``'s ``_cache_shape`` so a build input added to the response key
    cannot be silently omitted here — omitting one would serve page 2 of the
    wrong list, which no latency test would catch.

    ``opening_seating`` (#5105, default ``False``) is a build input: seating
    reorders the whole deck, so a seated base and an unseated one are two
    lists. ``False`` hashes exactly what this function always hashed. The
    continuation boundary is NOT a parameter — it is the edition's layout,
    derived from the seated deck, not an input to building it.
    """
    parts = (
        f"pagebase:{sport or 'all'}:{limit}:"
        f"{include_events}:{include_futures}:{tags or ''}:{event_pct or ''}:"
        f"{my_teams_only}:{mode or 'discover'}"
    )
    if category:
        # Same prepended, length-delimited form as ``feed_response_cache_key``,
        # for the same two reasons. Here the docstring's warning is literal:
        # omitting `category` would serve page 2 of another category's list.
        parts = f"cat={len(category)}:{category}|{parts}"
    if collections:
        # #10003: the published-collection fingerprint is a build input — the
        # base carries the hubs `add_feed_collections` inserted. Same form and
        # same reason as on ``feed_response_cache_key``.
        parts = f"col={len(collections)}:{collections}|{parts}"
    if opening_seating:
        # #5105. Prepended under the `if`, like every segment above, so a
        # legacy build keeps its byte-identical key.
        parts = f"{FEED_OPENING_SEATING_KEY_MARKER}|{parts}"
    if fun_admission:
        # #13097 / Ruling 272: A. Prepended under the `if` so switch-OFF keys
        # stay byte-identical and toggling the switch never reads a stale build.
        parts = f"fun=1|{parts}"
    return f"{FEED_PAGE_BASE_CACHE_PREFIX}:{hashlib.md5(parts.encode()).hexdigest()}"


def feed_machinery_page_base_key(page_base_key: str) -> str:
    """Derived Redis key for the `machinery=1` spliced page base (#12288).

    Lives under the `feed:` invalidation prefix (`feed:machinery_pagebase:...`)
    distinct from `feed:pagebase:...` so `feed_page_base_cache_key` keeps its
    exact signature and 1.0.6/plain readers never read a machinery card, while
    `machinery=1` readers hit a pre-spliced base in ~15 ms with zero DB work.
    """
    prefix = f"{FEED_PAGE_BASE_CACHE_PREFIX}:"
    if page_base_key.startswith(prefix):
        return f"feed:machinery_pagebase:{page_base_key[len(prefix):]}"
    return f"feed:machinery_pagebase:{page_base_key}"


# #12886: Pre-personalization shared base for `mode=sports`.
# Under `FEED_RESPONSE_CACHE_PREFIX:` so `invalidate_feed_response_cache`'s
# `feed_cache:*` scan deletes it automatically alongside page bases and pages.
FEED_SPORTS_PERS_BASE_CACHE_PREFIX = f"{FEED_RESPONSE_CACHE_PREFIX}:sportspersbase"
FEED_SPORTS_PERS_BASE_ENV = "FEED_SPORTS_PERS_BASE"
_SPORTS_PERS_BASE_OFF_VALUES = frozenset({"0", "false", "no", "off"})


def feed_sports_pers_base_enabled() -> bool:
    """Whether signed-in `mode=sports` readers may personalize a shared base (#12886)."""
    raw = os.environ.get(FEED_SPORTS_PERS_BASE_ENV)
    if raw is None:
        return True
    return str(raw).strip().lower() not in _SPORTS_PERS_BASE_OFF_VALUES


def feed_sports_pers_base_cache_key(page_base_key: str) -> str:
    """Derived Redis key for a `mode=sports` pre-personalization shared base (#12886).

    Derived strictly from ``feed_page_base_cache_key(**shape)`` so every build
    input stays aligned with the anonymous page base and no principal can ever
    be keyed into it. Distinct prefix from ``pagebase`` so anonymous page-base
    readers never deserialize internal personalization inputs.
    """
    prefix = f"{FEED_PAGE_BASE_CACHE_PREFIX}:"
    if page_base_key.startswith(prefix):
        return f"{FEED_SPORTS_PERS_BASE_CACHE_PREFIX}:{page_base_key[len(prefix):]}"
    return f"{FEED_SPORTS_PERS_BASE_CACHE_PREFIX}:{page_base_key}"


def render_feed_page_from_base(
    base: Any, *, limit: int, offset: int, guest_sports: bool = False
) -> Optional[dict]:
    """Slice a stored page base into the payload ``get_feed`` would have built.

    Pure: no clock, no I/O, no Redis. That is the point — the serve-time half of
    this fix is testable without a cache, and gotcha #44's "a test anchor must
    not branch on the clock" cannot bite a function that has no clock to branch
    on.

    Returns ``None`` — meaning "fail closed, build it" — for anything it cannot
    vouch for:

    * a non-dict base, or one whose ``items`` is not a list;
    * ``len(items) != total``. The base is the WHOLE list by construction, so a
      disagreement means a truncated, legacy or half-written blob. Serving one
      would silently under-report ``has_more`` and end a user's scroll early —
      a wrong answer, not a slow one, and the reliability bar puts that first.

    ``has_more`` is recomputed as ``(offset + limit) < total`` because that is
    the exact expression the build uses and the native client mirrors
    (``DiscoverViewModel.swift`` advances by the server page boundary, not by
    the decoded count).

    The base's own ``built_at`` (CERT-409) is stripped from the rendered page
    rather than passed through: it is the BASE's provenance, it belongs in the
    served page's ``cache`` metadata and nowhere else, and a stray top-level
    key would change the public response shape. The caller reads it off the
    base — ``feed_page_base_built_at`` — and stamps it there.
    """
    if not isinstance(base, dict):
        return None
    items = base.get("items")
    if not isinstance(items, list):
        return None
    total = base.get("total")
    if not isinstance(total, int) or total != len(items):
        return None
    out = dict(base)
    if guest_sports and items:
        # The shared input stays in base order. The edition names the full
        # guest list that actually supplies this page, including on cache hits.
        from app.utils.feed_opening_explanations import order_guest_sports_opening

        items = order_guest_sports_opening(items)
        out[FEED_EDITION_FIELD] = feed_edition_token(items)
    out["items"] = items[offset : offset + limit]
    out["total"] = total
    out["limit"] = limit
    out["offset"] = offset
    out["has_more"] = (offset + limit) < total
    # Both describe THIS serve or the BASE, never the page. Cache metadata is
    # stamped by the caller; provenance travels via `feed_page_base_built_at`.
    out.pop("cache", None)
    out.pop(FEED_PAGE_BASE_BUILT_AT_FIELD, None)
    return out


def feed_page_base_built_at(base: Any) -> Optional[float]:
    """The epoch at which a stored page base's CONTENT was computed.

    CERT-409's rule is that every tier CARRIES the build time rather than
    minting its own — otherwise each hop silently restarts the clock the live
    ceiling is measured against. The base cannot keep it in ``cache`` (that
    field is per-serve and is dropped on store), so it keeps it here, and this
    is the only reader.

    ``None`` for a base written before this field existed, which is the same
    legitimate-unknown ``_payload_built_at`` returns and degrades the same way:
    ``remember_last_good`` falls back to read-time, no weaker than the
    pre-LAT-P141 behaviour, exact again on the next rebuild.
    """
    if not isinstance(base, dict):
        return None
    built_at = base.get(FEED_PAGE_BASE_BUILT_AT_FIELD)
    return float(built_at) if isinstance(built_at, (int, float)) else None


def feed_page_base_last_good_key(base_key: str) -> str:
    """#11259: where a page base keeps its durable last-good copy."""
    return f"{base_key}{FEED_PAGE_BASE_LAST_GOOD_SUFFIX}"


def feed_page_base_last_good_max_age_s(*, live: bool) -> int:
    """#11259: the oldest CONTENT the durable copy may serve, by liveness.

    Also its Redis TTL at publish: the base's origin can only be older than
    the publish, so a copy is never kept past the age it may be served at.
    """
    return (
        FEED_LAST_GOOD_MAX_AGE_LIVE_SECONDS
        if live
        else FEED_PAGE_BASE_LAST_GOOD_MAX_AGE_SECONDS
    )


def encode_base_last_good(base_json: str) -> bytes:
    """#11259: the bytes a durable copy is stored as (the shared wire form)."""
    from app.utils.principal_independent_cache import wire_encode

    return wire_encode(base_json)


def dumps_feed_cache(payload: Any) -> str:
    """#12334: the JSON text every feed Redis tier stores, which is the JSON the
    reader of a fresh build is served.

    WHAT A READER SAW. Discover cards printed `—` as their big number while the
    line under it read "7% chance": `GET /api/feed?limit=20&event_pct=0.15`, on
    every cached read of Nov 7-8 (`page_base_stale_hit`), carried 16 to 23
    `top_outcomes[].probability` values as strings (`"0.067500"`) beside 300+
    numbers. A `NUMERIC` column arrives in the payload as a `Decimal`. A fresh
    build goes out through FastAPI's `jsonable_encoder`, which writes a number;
    the cache tiers stored it through `json.dumps(..., default=str)`, which
    writes its text. So the first reader got a number and every cached reader
    got a string, and the card's `Number.isFinite` check refused the string.

    So any value plain JSON cannot hold is encoded the way FastAPI would serve
    it: a `Decimal` as a number (an integral one as an int), a datetime as
    ISO-8601. That is LAT-P121's rule (`routes/events.py`, "encode before
    storing"), applied per value. `json.dumps` calls the hook only for a value
    it cannot write natively, so a payload holding none of them is stored
    byte-for-byte as before, and the cost stays off the ordinary leaf.

    A value the encoder refuses is stored as its text, which is what the old
    codec did with every value. The publishes swallow their own failures, so a
    codec that could raise would turn the cache off without a word.
    """
    from fastapi.encoders import jsonable_encoder

    def _as_served(value: Any) -> Any:
        try:
            return jsonable_encoder(value)
        except Exception:  # noqa: BLE001 — the old codec's answer; see above
            return str(value)

    return json.dumps(payload, default=_as_served)


def _feed_start_epoch(raw: Any) -> Optional[float]:
    """A card's ``commence_time`` as epoch seconds, or ``None``.

    ISO-8601 as the feed serializes it; a trailing ``Z`` and a naive stamp are
    read as UTC. Anything else is ``None``.
    """
    from datetime import datetime, timezone

    if not isinstance(raw, str) or not raw:
        return None
    try:
        start = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    return start.timestamp()


def base_has_started_scheduled_game(base: Any, *, now: float) -> bool:
    """#11259: whether a stored base calls a game ``scheduled`` after its start.

    The copy was true when it was built. A game that has since kicked off still
    reads ``scheduled`` in it, with its pre-game prices, so the card is wrong
    from its start onward. Only cards whose start parses are counted: like
    ``payload_contains_live_event``, this only ever SHORTENS a bound, so an
    unparseable start keeps the ordinary one. Pure — ``now`` is the reader's.
    """
    if not isinstance(base, dict):
        return False
    items = base.get("items")
    if not isinstance(items, list):
        return False
    for item in items:
        if not isinstance(item, dict) or item.get("type") not in ("event", "bundle"):
            continue
        data = item.get("data")
        if not isinstance(data, dict):
            continue
        if item["type"] == "bundle":
            # A grouping holds games of its own, and they start too (#16613).
            if base_has_started_scheduled_game(data, now=now):
                return True
            continue
        if str(data.get("status") or "").strip().lower() != "scheduled":
            continue
        start = _feed_start_epoch(data.get("commence_time"))
        if start is not None and start <= now:
            return True
    return False


def _item_is_stale_live_or_started(item: Any, *, now: float) -> bool:
    """#11259: whether one feed card is live or a scheduled game past kickoff.

    Past ``FEED_LAST_GOOD_MAX_AGE_LIVE_SECONDS`` (60s), these cards are
    stripped from the durable emergency base instead of discarding the entire
    Discover deck. Bundles carrying any live or started event sub-item are
    stripped with the same rule so live matchup slates never serve stale scores.
    """
    if not isinstance(item, dict):
        return False
    data = item.get("data")
    if not isinstance(data, dict):
        return False
    status = str(data.get("status") or "").strip().lower()
    if status in {"live", "in_progress", "halftime"}:
        return True
    if item.get("type") == "event" and status == "scheduled":
        start = _feed_start_epoch(data.get("commence_time"))
        if start is not None and start <= now:
            return True
    if item.get("type") == "bundle":
        sub_items = data.get("items")
        if isinstance(sub_items, list) and any(
            _item_is_stale_live_or_started(sub, now=now) for sub in sub_items
        ):
            return True
    return False


def strip_live_and_started_items_for_last_good(
    base: Any, *, now: float | None = None
) -> Any:
    """#11259: strip live and already-started event cards BEFORE writing ``:last_good``.

    For a mixed Discover deck (non-live cards + one or more live/started games),
    stripping on write guarantees no live score is ever persisted into the 6h
    emergency Redis copy, while allowing ``feed_page_base_last_good_max_age_s(
    live=payload_contains_live_event(stripped))`` to derive the 6h TTL cleanly
    through the #2216 live-ceiling helper.

    When every item in the deck is live/started (a live-only deck), returns
    ``base`` unchanged so ``payload_contains_live_event`` remains ``True`` and
    the live-ceiling helper clamps retention to 60s.
    """
    if not isinstance(base, dict):
        return base
    items = base.get("items")
    if not isinstance(items, list) or not items:
        return base
    ts = time.time() if now is None else float(now)
    kept = [
        it for it in items if not _item_is_stale_live_or_started(it, now=ts)
    ]
    if not kept or len(kept) == len(items):
        return base
    return {**base, "items": kept, "total": len(kept)}


def base_from_last_good(
    raw: Any, *, now: float
) -> tuple[Optional[dict], Optional[float]]:
    """#11259: ``(base, origin)`` from a durable copy, or ``(None, None)``.

    Pure, so every refusal is testable without a cache. Fails closed on
    corrupted, truncated, or undated bases, and on anything older than
    ``FEED_PAGE_BASE_LAST_GOOD_MAX_AGE_SECONDS`` (6h).

    Within ``FEED_LAST_GOOD_MAX_AGE_LIVE_SECONDS`` (60s), the full base
    (including live and just-started games) is served intact. Past 60s and up
    to 6h, any live or already-started ``event`` cards (and bundles holding
    them) are stripped while preserving the rest of the Discover deck — so a
    single live game never causes an empty page while #2216's 60s live-score
    truth bound stays unbroken. If stripping leaves zero items, returns
    ``(None, None)``.
    """
    from app.utils.principal_independent_cache import wire_decode

    text = wire_decode(raw)
    if text is None:
        return None, None
    try:
        base = json.loads(text)
    except Exception:
        return None, None
    if not isinstance(base, dict):
        return None, None
    items = base.get("items")
    total = base.get("total")
    if not isinstance(items, list) or not isinstance(total, int) or total != len(items):
        return None, None
    origin = feed_page_base_built_at(base)
    if origin is None:
        return None, None
    age_s = now - origin
    if age_s > FEED_PAGE_BASE_LAST_GOOD_MAX_AGE_SECONDS:
        return None, None
    if age_s <= FEED_LAST_GOOD_MAX_AGE_LIVE_SECONDS:
        return base, origin
    if payload_contains_live_event(base) or base_has_started_scheduled_game(
        base, now=now
    ):
        kept = [
            it
            for it in items
            if not _item_is_stale_live_or_started(it, now=now)
        ]
        if not kept:
            return None, None
        filtered = {**base, "items": kept, "total": len(kept)}
        return filtered, origin
    return base, origin


#: KEYS: the spare, the moment its page is from. ARGV: that moment, seconds to keep, the spare.
#: The moment has a key of its own because the spare is compressed.
KEEP_NEWER_SPARE_LUA = """
if redis.call('EXISTS', KEYS[1]) == 1 then
  local held = tonumber(redis.call('GET', KEYS[2]) or '')
  if held and held > tonumber(ARGV[1]) then return 0 end
end
redis.call('SETEX', KEYS[1], ARGV[2], ARGV[3])
redis.call('SETEX', KEYS[2], ARGV[2], ARGV[1])
return 1
"""


def keep_newer_spare(client: Any, base_key: str, spare_json: str, *, origin: float, ttl_s: int):
    """Store the spare of the page with groupings, unless the one there is of a later page (#16613).

    Two writers share it: the job, and a reader's own full build. Either can finish after the
    other with an older page, and then one market in a grouping would go back to its old
    chance. So the comparison and the write are one step on the Redis server. Returns what the
    client returns: 1 or 0, or the awaitable of an async client.
    """
    key = feed_page_base_last_good_key(base_key)
    wire = encode_base_last_good(spare_json)
    return client.eval(
        KEEP_NEWER_SPARE_LUA, 2, key, f"{key}:origin", repr(float(origin)), int(ttl_s), wire
    )


# --- D1 clause (a) / #4110: the edition token ----------------------------------
# Alex, reading Discover on his phone 2026-09-08 3:30pm PT: "the feed re-rendered
# several times during load and a card I was reading disappeared." Unsettling, and
# not a race — native/072 measured the ordinary path. `DiscoverViewModel` assigns
# the WHOLE `items` array in three places (boot seed from last-good cache, fresh
# fetch, pagination merge) and re-derives order via `FeedInterleave.byCategory`
# each time. The cached body and the fresh body are different inputs, so they
# interleave to different orders: the boot paint is not a prefix of the fresh
# paint, and a card can move or vanish the moment the network answers.
#
# The client half is a reconcile (native's, #4110). The server half is this: a
# token that lets the client tell "the same list, repriced" from "a genuinely new
# list", so a wholesale reorder becomes legal only when the SERVER says so.
#
# THE TOKEN IS DERIVED FROM CONTENT, NOT MINTED PER REQUEST. That is the whole
# contract, and it is what a nonce or a build timestamp cannot do:
#
#   * it changes when, and only when, the ORDERED MEMBERSHIP changes. Prices,
#     probabilities, reasons and scores are not inputs, so the 2-minute live-price
#     poll moving every number on the page does not invalidate a reader's scroll
#     position. `_page_base_built_at` could not carry this: it changes on every
#     rebuild, including the overwhelmingly common one that reproduces the
#     identical list.
#   * it is STABLE ACROSS THE OFFSET PAGES of one edition, because it is computed
#     over the whole ranked list before `feed_items[offset : offset + limit]` and
#     rides the payload through `render_feed_page_from_base` (which copies every
#     non-per-serve key). Page 2 can therefore prove it belongs to the edition
#     page 1 painted, which is the property pagination-merge needs.
#   * it is reproducible across processes and across a cache eviction: two dynos
#     that build the same list emit the same token, so a cache miss does not
#     present as a new edition.
#
# THE CLIENT NEVER RECOMPUTES IT — it only compares two of them for equality. So
# this deliberately does NOT try to mirror `DiscoverViewModel.itemKey`'s string
# form; it uses the server's own identity for a card, and the only property that
# has to hold is that two lists get the same token iff they are the same cards in
# the same order.
FEED_EDITION_FIELD = "edition"

#: 16 hex chars = 64 bits. A collision would have to be between two DIFFERENT
#: orderings of the same feed within one reader's session, and its only
#: consequence is that the client keeps the order it already painted — the
#: pre-#4110 behaviour for that one refresh. Sized for a debuggable header, not
#: for adversarial resistance; nothing is authenticated by it.
_FEED_EDITION_HEX_LEN = 16


#: Which field carries a card's stable identity, PER KIND.
#:
#: CERT-2309 blocked the first cut of this file for reading ``data["id"]`` and
#: nothing else: `concept` and `tournament` cards do not have an ``id``, they
#: have a ``key``, so every one of them collapsed to ``"?"``. On the production
#: payload that was 3 of 40 cards — and because ``"?"`` is only positional, two
#: concepts could swap slots, or one be replaced outright, without the token
#: moving. The edition said "same list" across a change the reader could see,
#: which is the exact failure the token exists to prevent, inverted.
#:
#: The values mirror `DiscoverViewModel.itemKey` (the client's own notion of
#: which card is which): event/futures/bundle key on ``id``, while concept and
#: tournament fall through to ``FeedItem.id`` == ``"<kind>-<key>"``. This is a
#: correspondence, not a shared implementation — the client never recomputes the
#: token, so only the IDENTITY has to agree, never the string form (see the
#: header comment).
_FEED_EDITION_IDENT_FIELDS: dict[str, str] = {
    "event": "id",
    "futures": "id",
    "bundle": "id",
    "concept": "key",
    "tournament": "key",
}

#: Tried, in order, for a card kind this module has not been taught. A kind is
#: added to `routes/feed.py` far more often than this file is read, so the
#: unknown case degrades to a search instead of straight to ``"?"``: a new kind
#: carrying either conventional field still participates in the edition. The
#: guard test enumerates the kinds the route actually emits so a kind carrying
#: NEITHER is caught at the moment it is added, rather than silently costing the
#: token its resolution the way concept and tournament did.
_FEED_EDITION_IDENT_FALLBACK: tuple[str, ...] = ("id", "key")


def _feed_edition_member(item: Any) -> str:
    """One card's identity for edition purposes: its type and its own id.

    Never its price, probability, score or reason — those are exactly what must
    NOT roll the edition.

    "Its own id" is per-kind, because the payload has no single identity field:
    see `_FEED_EDITION_IDENT_FIELDS`.

    An item we cannot identify contributes ``"?"`` rather than being skipped.
    Skipping would make a list of three unidentifiable cards hash the same as an
    empty one, and would let a card appear or disappear without moving the token
    — the precise failure this exists to prevent. ``"?"`` is positional, so the
    count and the slot still register even when the identity does not; what it
    cannot register is a swap or a substitution among unidentified cards, which
    is why the map above matters and why ``"?"`` is a floor and not a strategy.
    """
    if not isinstance(item, dict):
        return "?"
    kind = item.get("type")
    data = item.get("data")
    if kind is None or not isinstance(data, dict):
        return "?"
    field = _FEED_EDITION_IDENT_FIELDS.get(kind)
    fields = (field,) if field else _FEED_EDITION_IDENT_FALLBACK
    for candidate in fields:
        ident = data.get(candidate)
        if ident is not None:
            return f"{kind}:{ident}"
    return "?"


#: Public name for the identity function above. `app/utils/feed_editions.py`
#: (T4-B2 / #5102) stores ordered MEMBERSHIP using the very same notion of
#: "which card is this", because a manifest that disagreed with the token naming
#: it would pin one order and advertise another. Exported rather than
#: re-implemented, and aliased rather than renamed so the private call sites and
#: the guard tests in this module keep reading as they did.
feed_edition_member = _feed_edition_member


def feed_edition_token(
    items: Any, continuation_start: Optional[int] = None
) -> Optional[str]:
    """Stable identifier for one ORDERED feed list.

    Pure: no clock, no I/O, no Redis, no randomness — the same list yields the
    same token in any process at any time, which is the reproducibility clause
    above and is what makes it testable without a cache (and immune to gotcha
    #44, having no clock to branch on).

    Returns ``None`` — "the server states no ordering opinion" — for a non-list
    and for the EMPTY list. The empty case is deliberate rather than an oversight
    hashing to a constant: every empty return in ``get_feed`` is a refusal
    (requires-auth, leader-unavailable, input-age-ceiling), not an edition, and a
    client that reconciled against a stable "empty edition" token would be
    treating three different failures as one authoritative ordering. Absent is
    also what an older backend sends, so the client needs that branch regardless.

    ``continuation_start`` (#5105, thin supply): the FULL-deck 0-based position
    where an ordinary-live continuation section begins. It is LAYOUT, so it is
    part of the edition: the same cards in the same order with the boundary
    moved are a different thing to paint, and must not reuse a token a client
    already reconciled against. ``None`` (the default) is "no section" and
    hashes exactly what this function always hashed — legacy tokens are
    byte-for-byte unchanged, not merely self-consistent. ``0`` is a real
    boundary (no eligible opening), never "missing". Anything else that is not
    an ``int`` inside the deck — ``bool``, negative, ``>= len(items)``, or any
    boundary on an empty/non-list deck — raises ``ValueError``: a malformed
    boundary is refused, never silently hashed as some other layout.
    """
    if continuation_start is not None and not (
        type(continuation_start) is int
        and isinstance(items, list)
        and 0 <= continuation_start < len(items)
    ):
        raise ValueError(
            f"continuation_start {continuation_start!r} is not a position in the "
            f"{len(items) if isinstance(items, list) else 'non-list'} card deck"
        )
    if not isinstance(items, list) or not items:
        return None
    joined = "\n".join(_feed_edition_member(item) for item in items)
    if continuation_start is not None:
        # A trailer line no member can produce (members are ``?`` or
        # ``kind:ident``, never NUL-led), so a bounded deck can never hash to
        # any unbounded deck's token.
        joined += f"\n\x00continuation_start={continuation_start}"
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:_FEED_EDITION_HEX_LEN]


def feed_response_cache_key(
    *,
    user_id: Any = None,
    session_id: Optional[str] = None,
    sport: Optional[str] = None,
    limit: int,
    offset: int,
    include_events: bool = True,
    include_futures: bool = True,
    tags: Optional[str] = None,
    event_pct: Optional[float] = None,
    my_teams_only: bool = False,
    mode: Optional[str] = None,
    category: Optional[str] = None,
    edition: Optional[str] = None,
    collections: Optional[str] = None,
    opening_seating: bool = False,
    machinery: bool | str = False,
    fun_admission: bool = False,
    prefs_rev: Optional[str] = None,
) -> str:
    """Build the Redis response-cache key for one ``GET /api/feed`` shape.

    LAT-P001: this is the SINGLE source of truth for the key. It used to be an
    inline f-string in ``routes/feed.py``, which was fine while the request path
    was the only writer. The pre-warm beat is a second writer, and a warmer that
    computes the key even slightly differently warms a key nobody reads — it
    fails silently and looks exactly like a warmer that is working. Both callers
    now go through this function, and ``test_feed_prewarm.py`` pins that the
    warmed shapes equal the keys the route derives from the real request params.

    A signed-in user or a session gets a private SHA-256 key. The anonymous
    shape keeps its legacy key so both apps can keep using the warmed copy
    during a rolling release.

    ``opening_seating`` (#5105) adds ``FEED_OPENING_SEATING_KEY_MARKER`` to
    the request shape when enabled.
    """
    parts = (
        f"feed:anon:{sport or 'all'}:{limit}:{offset}:"
        f"{include_events}:{include_futures}:{tags or ''}:{event_pct or ''}:"
        f"{my_teams_only}:{mode or 'discover'}"
    )
    if category:
        # PREPENDED and length-delimited, deliberately, on both counts.
        #
        # Prepended: every existing key begins ``feed:``, so a category-browse
        # key can never collide with a Discover / sports key — and a request
        # with no category hashes the byte-identical string it always did, so
        # shipping this does not cold-start the whole response cache.
        #
        # Length-delimited: `sport`, `tags` and `mode` are all free-form strings
        # in `parts`, so a bare separator is forgeable. `cat=<len>:<value>` is
        # not: two different categories cannot produce the same prefix.
        parts = f"cat={len(category)}:{category}|{parts}"
    if edition:
        # T4-B2 / #5102. A pinned page holds a DIFFERENT ORDER from the
        # unpinned page at the same offset, so the two cannot share an entry:
        # without this, one reader's pinned page two would be served to the next
        # reader as the current list, and a pinned reader would be served the
        # unpinned order they asked not to get. Prepended and length-delimited
        # for the reasons `category` gives directly above.
        #
        # 🔴 The `if` is what keeps this shippable. An unpinned request — every
        # request in production today, and every request from any client that
        # never learns about editions — hashes the byte-identical string it
        # always did, so this does not cold-start the response cache on deploy.
        parts = f"ed={len(edition)}:{edition}|{parts}"
    if collections:
        # #10003. A collection-bearing Discover page inserts published hubs,
        # and publication is live authority: a withdrawn hub must not outlive
        # its withdrawal in a cached page. The fingerprint names the published
        # root hubs and their ``membership_revision`` — bumped on every publish,
        # withdrawal and membership change, and never reused — so a page built
        # under one publication state can only be read back under that same
        # state. Any change is a miss by construction, with no invalidation
        # step to forget. Flag-off requests pass None and hash the
        # byte-identical string they always did.
        parts = f"col={len(collections)}:{collections}|{parts}"
    if opening_seating:
        # #5105. A page cut from a seated deck is not the legacy page at the
        # same offset. Same `if` as `edition` above: legacy keys are unchanged.
        parts = f"{FEED_OPENING_SEATING_KEY_MARKER}|{parts}"
    if machinery:
        # #12288 / Ruling 252: A. Website and iOS 1.0.7+ opt in via `machinery=1`;
        # older app versions (1.0.6) omit it and hash the byte-identical key they
        # always did, hitting the single 1.0.6-safe prewarmed base feed.
        # #13097: `machinery=preview` hashes under `mach=preview` so preview sets
        # never share a cached response with public `machinery=1` readers.
        mach_tag = "preview" if machinery == "preview" else "1"
        parts = f"mach={mach_tag}|{parts}"
    if fun_admission:
        # #13097 / Ruling 272: A. Prepended under the `if` so switch-OFF keys
        # stay byte-identical and toggling the switch never reads a stale build.
        parts = f"fun=1|{parts}"
    if prefs_rev:
        # #14346: per-user preference revision so tapping Hide/More/Less on
        # Preferences immediately misses stale cached Discover responses.
        parts = f"prev={len(prefs_rev)}:{prefs_rev}|{parts}"
    if user_id is None and not session_id:
        return f"{FEED_RESPONSE_CACHE_PREFIX}:{hashlib.md5(parts.encode()).hexdigest()}"

    # Keep the private identifier out of the legacy anonymous key material.
    principal = f"u:{user_id}" if user_id is not None else f"s:{session_id}"
    private_parts = f"{len(principal)}:{principal}|{parts}"
    return f"{FEED_RESPONSE_CACHE_PREFIX}:{hashlib.sha256(private_parts.encode()).hexdigest()}"


def feed_response_cache_ttl(
    *, my_teams_only: bool = False, identified: bool = False
) -> int:
    """Fresh-TTL for a feed response cache entry.

    Session/user feeds change as impressions are recorded, so they stay short.
    The anonymous key is deliberately the longest-lived: it is the one key a
    first-time visitor can hit, and it is the key the pre-warm beat keeps warm.
    """
    if my_teams_only:
        return FEED_RESPONSE_TTL_MY_TEAMS_SECONDS
    return (
        FEED_RESPONSE_TTL_IDENTIFIED_SECONDS
        if identified
        else FEED_RESPONSE_TTL_ANON_SECONDS
    )


def _item_is_direct_live_card(item: Any) -> bool:
    """Whether one non-bundle item declares itself live directly."""
    if not isinstance(item, dict) or item.get("type") == "bundle":
        return False
    data = item.get("data")
    return isinstance(data, dict) and data.get("status") == "live"


def _item_is_live_grouping(item: Any) -> bool:
    """Whether one bundle/grouping item is live or carries a live child game."""
    if not isinstance(item, dict) or item.get("type") != "bundle":
        return False
    data = item.get("data")
    if not isinstance(data, dict):
        return False
    if data.get("status") == "live":
        return True
    children = data.get("items")
    if isinstance(children, list):
        for child in children:
            if not isinstance(child, dict):
                continue
            cdata = child.get("data")
            if not isinstance(cdata, dict):
                continue
            cstatus = str(cdata.get("status") or "").strip().lower()
            if cstatus in ("live", "in_progress", "halftime"):
                return True
    return False


def payload_contains_live_event(payload: Any) -> bool:
    """Whether a built feed payload carries at least one live card (#2216).

    This is the feed's equivalent of the single ``event.status`` the detail
    route stores beside its cached response. A page is only as fresh as its
    fastest-moving card, so ONE live card makes the whole page live.

    Deliberately permissive in two ways, both toward freshness:

    * It does not filter on ``item["type"]``. Any card that declares itself
      ``status == "live"`` counts. A new card type that carries a live score
      should shorten the page's life on the day it ships, not on the day
      somebody remembers to add it to an allowlist here.
    * Anything it cannot parse — a non-dict payload, a missing or non-list
      ``items`` — returns ``False``, i.e. "not live", i.e. the ordinary TTL.
      That is the correct direction: this function only ever SHORTENS a TTL,
      so failing closed would mean a malformed payload silently gets the long
      one, while failing open would expire every unparseable page in 30s.

    Pure — no I/O, no clock. It is called on both the write and the read side
    precisely so the two cannot drift; the read path re-derives liveness from
    the payload rather than trusting a flag stamped into it, because a stamped
    flag can be dropped by any future serializer change without a test noticing.
    """
    if not isinstance(payload, dict):
        return False
    items = payload.get("items")
    if not isinstance(items, list):
        return False
    return any(
        _item_is_direct_live_card(item) or _item_is_live_grouping(item)
        for item in items
    )


def payload_is_live_only_via_grouping(payload: Any) -> bool:
    """Whether a payload is live exclusively through grouping/bundle cards (Decision 346: A)."""
    if not isinstance(payload, dict):
        return False
    items = payload.get("items")
    if not isinstance(items, list):
        return False
    has_live_grouping = False
    for item in items:
        if _item_is_direct_live_card(item):
            return False
        if _item_is_live_grouping(item):
            has_live_grouping = True
    return has_live_grouping


def live_stale_ceiling_seconds(payload: Any) -> int:
    """Hard age ceiling for a live payload: 120s if live only via grouping, else 60s."""
    return (
        FEED_RESPONSE_STALE_TTL_LIVE_GROUPING_ONLY_SECONDS
        if payload_is_live_only_via_grouping(payload)
        else FEED_RESPONSE_STALE_TTL_LIVE_SECONDS
    )


def feed_response_cache_ttls(
    *,
    my_teams_only: bool = False,
    identified: bool = False,
    live: bool = False,
    oldest_artifact_age_s: float = 0.0,
    strict_artifact_age_s: float = 0.0,
    live_stale_ceiling_s: Optional[int] = None,
) -> tuple[int, int]:
    """``(fresh_ttl, stale_ttl)`` for one feed response cache entry (#2216).

    The principal rule (``feed_response_cache_ttl``) is unchanged and still
    decides the baseline. ``live=True`` then applies the live ceiling as a
    ``min``, never a replacement: the 5s identified TTL must stay 5s, because a
    live-aware ceiling that LENGTHENED anybody's cache would be a latency fix
    wearing a correctness fix's clothes.

    ``oldest_artifact_age_s`` (LAT-P230) is how old the oldest SHARED ARTIFACT
    this payload was built from already was — the term the ceiling never counted.
    It applies on the same discipline: a ``min``, only when ``live``, and it can
    only ever SHORTEN. Defaulting to ``0.0`` keeps every existing caller's answer
    byte-identical, so an un-updated call site is conservative rather than wrong.

    ``strict_artifact_age_s`` (#1480) is the same term for the
    ``STRICT_AGE_NAMESPACES`` artifacts only, and it binds on EVERY page: on a
    page with no live card it shortens both TTLs to what is left of the 300 s
    stale window. Those artifacts are also in ``oldest_artifact_age_s``, so the
    live branch already counts them; ``max`` keeps that true for a caller that
    passes only this one. Same ``min``-only discipline, same ``0.0`` default.
    """
    fresh = feed_response_cache_ttl(
        my_teams_only=my_teams_only, identified=identified
    )
    stale = FEED_RESPONSE_STALE_TTL_SECONDS
    if live:
        ceiling_s = (
            FEED_RESPONSE_STALE_TTL_LIVE_SECONDS
            if live_stale_ceiling_s is None
            else int(live_stale_ceiling_s)
        )
        fresh = min(fresh, FEED_RESPONSE_TTL_LIVE_SECONDS)
        stale = min(stale, ceiling_s)
        # The inputs have already spent part of the ceiling.
        headroom = live_total_age_headroom_s(
            max(oldest_artifact_age_s, strict_artifact_age_s),
            ceiling_seconds=ceiling_s,
        )
        fresh = min(fresh, headroom)
        stale = min(stale, headroom)
    else:
        headroom = nonlive_total_age_headroom_s(strict_artifact_age_s)
        fresh = min(fresh, headroom)
        stale = min(stale, headroom)
    return fresh, stale


# --- #3941: which `cache.status` values mean THIS REQUEST built the page ------
#
# The warm rail republishes whatever ``GET /api/feed`` hands back. That is only
# safe for a payload the call itself BUILT. A payload the route recalled from a
# prior build carries the prior build's age, and republishing it starts a fresh
# window over content whose clock is already part-spent — which is how the
# input-age ceiling (CERT-1864) came to be defeated by the very rail that exists
# to keep pages under it: branch (b) returns a `last_good` page that is complete
# and non-empty, so it passes both of the rail's existing refusal gates.
#
# 🔴 THIS IS AN ALLOWLIST AND THAT IS THE POINT. The obvious spelling is
# "refuse `last_good`", and it is wrong for the reason a denylist of
# known-unknowns is always wrong: the route stamps this field at TWELVE sites
# today, and the thirteenth — whoever adds it — inherits permission to be
# republished without anyone deciding that it should be. An allowlist hands the
# new status the SAFE answer instead, which here is "keep last-good", the same
# answer the degraded gate and the empty gate already give.
# `test_feed_prewarm.py::test_every_cache_status_the_route_can_stamp_is_classified`
# reads both sets out of `routes/feed.py` and fails on a status neither names,
# so the classification cannot be skipped by forgetting it exists.
#
#: `cache.status` values that mean the responding request computed the page.
FEED_BUILT_CACHE_STATUSES = frozenset(
    {
        # The build path proper (`routes/feed.py`, `_cache_status` at the
        # publish stamp). All five are "the read did not serve it, so we built".
        "miss",
        "error",
        "disabled",
        "disabled_debug",
        "disabled_reviewed_filter",
        # A coalescing waiter's payload is the LEADER's fresh build, handed over
        # through the single-flight future. Built now, by this process, for this
        # key — the leader has already published it, so republishing is a
        # no-op rather than a lie.
        "coalesced",
    }
)

#: `cache.status` values that mean the page came from an EARLIER build. Named
#: rather than merely omitted, so the guard test above can prove the two sets
#: partition everything the route can stamp.
FEED_SERVED_FROM_PRIOR_CACHE_STATUSES = frozenset(
    {
        # The route's own Redis tiers.
        "hit",
        "stale_hit",
        # LAT-P089's inert-principal share: an IDENTIFIED reader served the
        # anonymous entry. Requires a user or session, so the anonymous rail
        # cannot reach it — classified anyway, because "unreachable today" is
        # not a classification.
        "shared_hit",
        "shared_stale_hit",
        # LAT-P141's offset-independent page base, re-rendered into a page.
        "page_base_hit",
        "page_base_stale_hit",
        # The process-local recall, including CERT-1864 branch (b) — the one
        # this whole gate exists for.
        "last_good",
        # A truthful empty page. Caught by the rail's `not items` gate first;
        # named here so the two sets partition, not because it is load-bearing.
        "unavailable",
    }
)


def feed_payload_was_built_by_this_request(payload: Any) -> bool:
    """True when ``payload`` says the request that returned it BUILT it (#3941).

    Fails CLOSED: a payload with no ``cache`` block, an unparseable one, or a
    status in neither set above returns ``False``. The caller's safe action is
    to publish nothing and leave the previous entry alone, so an unknown costs
    one warm pass — where guessing "publishable" costs a full fresh window
    stamped on a page the system has already refused as too old.
    """
    cache_meta = payload.get("cache") if isinstance(payload, dict) else None
    if not isinstance(cache_meta, dict):
        return False
    return cache_meta.get("status") in FEED_BUILT_CACHE_STATUSES


def build_feed_cache_metadata(
    status: str,
    *,
    ttl_seconds: int | None = None,
    stale_ttl_seconds: int | None = FEED_RESPONSE_STALE_TTL_SECONDS,
    reason: str | None = None,
    live: bool | None = None,
    built_at: float | None = None,
) -> dict[str, Any]:
    """Return stable cache metadata safe to expose in feed responses.

    ``live`` (#2216) is emitted only when known, so an untouched caller's
    payload shape is byte-identical to before. It is the field that makes the
    ceiling verifiable from outside the process: ``.cache.live == true`` with
    ``.cache.ttl_seconds`` still at 60 would mean the live rule did not fire,
    and that is a distinction no amount of reading ``status`` can make.

    ``built_at`` (CERT-409 [P1]) is the wall-clock epoch at which the payload's
    CONTENT was computed — not the moment some tier copied it. It travels with
    the payload through Redis and through every republication, because the live
    ceiling is a bound on how old a SCORE may be, and every tier that re-stamped
    its own read time was silently restarting that clock. Emitted only when
    known, on the same discipline as ``live``.
    """
    metadata: dict[str, Any] = {
        "status": status,
    }
    if built_at is not None:
        metadata["built_at"] = float(built_at)
    if ttl_seconds is not None:
        metadata["ttl_seconds"] = ttl_seconds
    if stale_ttl_seconds is not None:
        metadata["stale_ttl_seconds"] = stale_ttl_seconds
    if reason:
        metadata["reason"] = reason
    if live is not None:
        metadata["live"] = bool(live)
    return metadata


async def invalidate_feed_response_cache(reason: str) -> dict[str, Any]:
    """Delete cached Discover feed responses and stale fallbacks."""
    deleted = 0
    try:
        from app.tasks.redis_state import get_async_redis_client

        redis = get_async_redis_client()
        keys: list[Any] = []
        async for key in redis.scan_iter(
            match=f"{FEED_RESPONSE_CACHE_PREFIX}:*",
            count=100,
        ):
            keys.append(key)
            if len(keys) >= 100:
                deleted += await redis.delete(*keys) or 0
                keys = []
        if keys:
            deleted += await redis.delete(*keys) or 0
        await redis.aclose()
        return {"status": "ok", "deleted": deleted, "reason": reason}
    except Exception as exc:
        logger.warning("Failed to invalidate feed cache after %s: %s", reason, exc)
        return {"status": "error", "deleted": deleted, "reason": reason}


USER_FEED_PREFS_REV_PREFIX = f"{FEED_RESPONSE_CACHE_PREFIX}:user_prefs_rev"
USER_FEED_PREFS_REV_TTL_SECONDS = 3600


async def bump_user_feed_prefs_revision(
    user_id: Any, *, redis: Any = None
) -> Optional[str]:
    """Increment per-user feed preference revision using the shared client, failing open."""
    if user_id is None:
        return None
    try:
        from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

        client = redis if redis is not None else await get_shared_async_redis()
        if client is None:
            return None
        key = f"{USER_FEED_PREFS_REV_PREFIX}:{user_id}"
        res = await bounded_redis_call(lambda: client.incr(key))
        if not res.is_ok or res.value is None:
            return None
        await bounded_redis_call(
            lambda: client.expire(key, USER_FEED_PREFS_REV_TTL_SECONDS),
            treat_none_as_miss=False,
        )
        return str(res.value)
    except Exception as exc:
        logger.debug(
            "Unable to bump user feed prefs revision for user=%s: %s", user_id, exc
        )
        return None


async def get_user_feed_prefs_revision(
    user_id: Any, *, redis: Any = None
) -> Optional[str]:
    """Read per-user feed preference revision via the shared bounded client, failing open."""
    if user_id is None:
        return None
    try:
        from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

        client = redis if redis is not None else await get_shared_async_redis()
        if client is None:
            return None
        key = f"{USER_FEED_PREFS_REV_PREFIX}:{user_id}"
        res = await bounded_redis_call(lambda: client.get(key))
        if not res.is_ok or res.value is None:
            return None
        return res.value.decode() if isinstance(res.value, bytes) else str(res.value)
    except Exception as exc:
        logger.debug(
            "Unable to read user feed prefs revision for user=%s: %s", user_id, exc
        )
        return None


def build_feed_prewarm_request(*, allow_machinery: bool = False) -> Any:
    """Synthetic anonymous ASGI request carrying the internal pre-warm marker (#13573)."""
    from starlette.requests import Request as _StarletteRequest

    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/api/feed",
        "headers": [],
        "query_string": b"",
        FEED_PREWARM_SCOPE_KEY: True,
    }
    if allow_machinery:
        scope[FEED_STALE_REFRESH_ALLOW_MACHINERY_SCOPE_KEY] = True
    return _StarletteRequest(scope)
