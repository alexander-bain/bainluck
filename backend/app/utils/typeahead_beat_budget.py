"""Derive which `warm-typeahead` beat intervals are reachable, and refuse the rest.

⚠️⚠️ **READ THIS AMENDMENT FIRST — LAT-P075 (2026-08-19) moved two of the numbers
this docstring argues from, and left the argument itself intact.**

* **The cliff is 65 s, not 45 s.** Fable ratified the TTL raise (GO ruling 4).
  Every "45 s" below is historical. The quantiser table is still correct as
  arithmetic; its verdict column is not.
* **The worst pass wall is 66.365 s** — AMENDED LAT-P079 from 61.282, which
  amended 53.920, which amended 42.6. That is the FOURTH consecutive cycle in
  which a sampled maximum proved a prior sampled maximum too low, so
  `MEASURED_WALL_MAX_S` now carries an explicit `WALL_MAX_MARGIN_S` argued from
  the decay of those four corrections rather than being set to a point estimate
  for a fifth time.
* 🔴 **AND THE WALL NOW EXCEEDS THE TTL, so the live 10 s beat is MARGINAL, not
  SAFE.** `WALL_MAX_EXCEEDS_RESPONSE_TTL` is True: P(10) = 70 s against 65 s. No
  beat interval can fix a single pass that outlasts the cache it fills. LAT-P075's
  "SAFE for the first time in this program's history" is **withdrawn** — it was a
  property of a stale constant, not of production. See
  `test_the_defaults_grade_the_live_beat_MARGINAL_and_the_SAFE_result_is_WITHDRAWN`.
* **Consequence, and it is the uncomfortable one:** the 60 s W-move this module
  was written to refuse no longer grades UNSAFE at the new TTL, so
  `test_live_beat_interval_is_not_unsafe` — described below as the load-bearing
  test — **no longer covers the case it was built for.** The refusal was moved
  into `test_the_proposed_60s_w_move_is_still_refused_on_the_newest_measurement`,
  which grades on the quantity (a 120 s period at the worst wall) rather than on
  a verdict label that stopped carrying it. Do not read the paragraph below
  about "the load-bearing test" without reading that one too.
* **And the period regression is NOT a beat-interval problem at all.** It is
  `--concurrency=2` on `worker-background` shared by 57 beats, with this warmer
  now holding ~91 % of one of the two slots. See `background_slot_occupancy()`.

LAT-P072 (#1609, #1866). Fable's LAT-P072 item 2 rules the first W-move:
**`warm_typeahead`'s beat from 10 s to 60 s** — it is 72.0 % of everything published
into the `background` queue and ~82 % of its fires are 10-millisecond no-ops, so the
cut reads as nearly free.

**The arrival half of that reasoning is correct and is not disputed here.** What this
module adds is the half the arrival arithmetic cannot see: the beat interval is not
only a publish rate, it is also the **quantiser of the warmer's pass period**, and the
pass period is measured against a hard 45-second cliff. Cutting the publish rate with
this lever necessarily moves the period, and at 60 s it moves it over the cliff on
every single pass.

So this module exists for the same reason `turbo_collapse_budget.py` does, and it is
the same ruling-075 shape: a change derived from a measurement may not be shipped past
that measurement's own floor, and where the derivation refuses, the refusal is the
output — never a default number, never a rounded compromise.

## The cliff, and it is measured rather than reasoned

`/api/events/typeahead` writes its response cache with a **45-second** TTL
(`routes/events.py`, `setex(_cache_key, 45, ...)`; pinned below by `RESPONSE_CACHE_TTL_S`
and by a mirror-drift test). LAT-P063 ran a paired W sweep and graded every pass:

> 20 passes, **every** pass with `period_s > 45` lost entries (up to 39 of 40) and
> **not one** pass under 45 s lost any — 20 for 20. Crossing the TTL does not degrade
> the head gradually. It empties it.
> — `docs/audits/latency/lat-p063-wsweep-graded.md`

That is the whole safety property. It is a step function with a measured location, not
a gradient, so "a bit over" is not a bit worse — it is the failure.

## The arithmetic the arrival share cannot see

A pass may only START on a beat fire, and only if `MIN_PASS_PERIOD_SECONDS` has elapsed
since the last start (the floor) and the run-lock is free. So the period is the beat
interval **quantised up**:

    P(B) = B * ceil(max(measured_wall, MIN_PASS_PERIOD_SECONDS) / B)

This is not a model; it is what LAT-P062 measured when it removed the 30 s beat. At
B = 30 against a ~31 s wall, every other beat skipped and the period quantised up to
~60 s — measured duty cycle 17.5 of 24, period straddling the TTL. Shortening the beat
to 10 s is what un-quantised it.

Read the other way, the same equation says a LONGER beat re-quantises it, and the
coarser the beat the coarser the quantisation:

| B | P at the median wall (32.0 s) | P at the worst measured wall (42.6 s) |
|---|---|---|
| 10 s (today) | 40 s | **50 s** |
| 22 s | 44 s | 44 s |
| 30 s | **60 s** | **60 s** |
| **60 s (proposed)** | **60 s** | **60 s** |

**At B = 60 the period is 60 s for every reachable wall** — the quantiser has become
coarser than the whole distribution, so there is no branch in which a pass lands under
45 s. By LAT-P063's 20-for-20 result that empties the head on every cycle, and the cost
of an empty head is #1866's own number: a typeahead cache MISS is **1.16–2.29 s p50**
against a `<150 ms` budget.

⚠️ **And the honest reading of the same table indicts today's value too.** At B = 10 the
worst measured wall gives P = 50 s, which is over the cliff — and production has
measured the period at **42.5–51.7 s** (LAT-P062, two reads), i.e. the upper tail is
already crossing. Today is *marginal*; 60 s is *unconditional*. That distinction is the
verdict this module returns, and flattening it to a bool would lose the only part a
reader needs.

## Why no beat interval is the answer

The gap between the worst measured pass wall (**42.6 s**) and the TTL (**45 s**) is
**2.4 s**. Any beat interval large enough to cut arrivals meaningfully is far coarser
than 2.4 s, so it cannot land the period inside that gap for every wall in the measured
range. `B = 22` happens to arithmetically fit (P = 44 s on the whole range) — and it is
still refused here, because 1.4 s of headroom against a distribution whose maximum came
from a finite sample is not a margin, it is a coincidence.

**The lever is wrong, not the goal.** Raising the beat couples two quantities that are
currently independent: the *message rate* (which the W-move wants to cut) and the *pass
period* (which must stay under 45 s). The remedies that cut the first without touching
the second are on the **publish side** — the same place LAT-P071 §4's clause points:

> *a gate inside the task cannot protect the queue.* If the cheap answer is "no work",
> the cheapness is spent on the wrong side of the bottleneck.

A publish-side gate (a `celery.schedules.schedule` subclass whose `is_due()` consults
the warmer's own `_LAST_PASS_START_KEY` before the beat publishes) removes ~82 % of the
messages while leaving the 10 s firing opportunity — and therefore the period — exactly
as it is today. That is designed and costed in
`docs/audits/latency/lat-p072-w-move-derivation.md`; it is **not** shipped here, because
it is a second intervention and the window's one intervention budget is spent on
measuring the first.

## What this module does NOT claim

* It does not claim 60 s would fail to reduce depth. It would: background inflow falls
  8.33 → 3.33 msg/min, a 60 % cut. **Depth is not the thing the cliff protects.**
* It does not re-litigate `WARM_CONCURRENCY`, the TTL, or `MIN_PASS_PERIOD_SECONDS`.
  Raising the TTL or shortening the pass are the two levers that genuinely move the
  cliff, and both are separate interventions with their own predictions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil
from typing import Optional

# ---------------------------------------------------------------------------
# Mirrored constants. Each is pinned against its real definition by
# `tests/test_typeahead_beat_budget.py` — mirrored rather than imported for the
# same reason `typeahead_warmer._CACHE_KEY_PREFIX` is: importing `routes/events`
# at module scope would make this utility's import graph the route's, and this
# module is imported by admin surfaces that must not drag the route in.
#
# A drifted mirror here is a RED TEST, never a silently wrong derivation — the
# failure mode doctrine clause 2 exists for.
# ---------------------------------------------------------------------------

#: `/api/events/typeahead`'s response-cache TTL, in seconds. The cliff itself.
#: Mirrored from `routes/events.py`'s `setex(_cache_key, 65, ...)`.
#:
#: ⚠️ 45 -> 65, LAT-P075, on Fable's RATIFICATION of 2026-08-19 (GO ruling 4).
#: 65 is derived and not chosen: `derive_response_ttl_s()` returns it from the
#: LAT-P074 pass-only worst wall, and it is the first TTL the live 10 s beat has
#: ever graded SAFE against this module's own `SAFETY_MARGIN_S` — 59 and 60 both
#: return MARGINAL with zero headroom over the 60 s quantised period.
#:
#: 🔴 **AND THE TTL IS A FLOOR UNDER THE DAMAGE, NOT THE REPAIR.** Fable's ruling
#: states the limit of this number in the same breath as ratifying it: the TTL
#: buys 5.7 percentage points of the head's cold time, because the 196-547 s
#: period stalls lose all 40 entries regardless of any TTL, and zeroing that loss
#: needs TTL >= 553 s — a decision to serve stale data instead of fixing the
#: regression. The repair is a CAPACITY change on `worker-background`; see
#: `background_slot_occupancy()` at the foot of this module.
RESPONSE_CACHE_TTL_S = 65

#: The warmer's floor on how often a pass may START. Mirrored from
#: `tasks/typeahead_warmer.MIN_PASS_PERIOD_SECONDS`.
MIN_PASS_PERIOD_S = 30

#: The beat interval in force today. Mirrored from the `warm-typeahead` entry in
#: `tasks/__init__.py` (`"schedule": 15.0`). W-1 (2026-11-06): 10 -> 15 s, which
#: keeps the real-pass gap at or under 45 s on the 30 s floor; a 30 s beat on a
#: 30 s floor would skip to 60 s whenever a pass started late.
CURRENT_BEAT_INTERVAL_S = 15.0

# ---------------------------------------------------------------------------
# The measured pass wall. PROVENANCE, not folklore.
#
# Live W=4 production passes: 32 s median, 29.4-42.6 s range (LAT-P062/LAT-P063,
# `docs/audits/latency/lat-p063-wsweep-graded.md`). These are wall-clock durations
# of real passes over the 40-entry head, not projections — an earlier version of
# the warmer's own docstring carried PROJECTED figures ("W=4 gives 14.7s worst")
# that production refuted by better than 2x, which is why only measured values
# are admitted here.
# ---------------------------------------------------------------------------

#
# ⚠️ **SWAPPED TO THE PASS-ONLY TRIPLE, LAT-P075.** These were 32.0 / 29.4 / 42.6
# from LAT-P062/P063's mixed sweep. LAT-P074 measured the clean pass-only
# distribution and deliberately did NOT substitute it, because doing so flips the
# live beat's verdict and that flip required the TTL decision Fable held. He ruled
# on 2026-08-19 (GO ruling 4) and the TTL is now 65, so the halt is discharged and
# the honest numbers become the grader's inputs. This is the swap
# `test_the_pass_only_measurement_grades_the_live_beat_unsafe` existed to force.
MEASURED_WALL_MEDIAN_S = 40.991
MEASURED_WALL_MIN_S = 32.852

# ---------------------------------------------------------------------------
# LAT-P079 — `MEASURED_WALL_MAX_S` RE-DERIVED, and the sampling argument stated
# rather than implied (ruling 075's form). Owed for three cycles.
#
# THE FOUR OBSERVATIONS, each a sampled maximum that proved the previous one
# too low, and each taken with the same instrument on the same code path:
#
#     LAT-P063   42.6   s   (mixed sweep)
#     LAT-P074   53.920 s   +11.32   pass-only, n=17
#     LAT-P075   61.282 s   + 7.36   n=26, first read of the deployed instrument
#     LAT-P078   66.365 s   + 5.08   n=32, 15.6 h horizon, walls_over_response_ttl=1
#
# **A SAMPLED MAXIMUM IS A LOWER BOUND, SO THIS CONSTANT IS SET TO THE HIGHEST
# OBSERVED VALUE AND CARRIES AN EXPLICIT MARGIN** — the previous three cycles
# each set it to a point estimate and were each wrong within one cycle, which is
# the whole reason ruling 075 requires the margin to be argued.
#
# THE MARGIN, argued from this program's own four points rather than assumed.
# The increments decay geometrically at a strikingly stable ratio — 7.36/11.32 =
# 0.650, 5.08/7.36 = 0.690. Taking r = 0.69, the remaining tail sums to
# 5.08 * r/(1-r) = 11.3 s. So the true maximum is estimated at ~77.7 s.
#
# This is an EXTRAPOLATION FROM FOUR POINTS, not a bound, and it is labelled as
# one. What it is good for is refusing the next point estimate: any margin below
# ~11 s is smaller than the correction each of the last three cycles needed.
MEASURED_WALL_MAX_S = 66.365
WALL_MAX_MARGIN_S = 11.3
WALL_MAX_UPPER_ESTIMATE_S = MEASURED_WALL_MAX_S + WALL_MAX_MARGIN_S

def wall_max_exceeds_response_ttl(
    wall_max_s: float = MEASURED_WALL_MAX_S,
    ttl_s: float = RESPONSE_CACHE_TTL_S,
) -> bool:
    """Does a single worst-case pass outlast the cache it is filling?

    🔴 A FUNCTION, not a bare constant, and that is the second thing LAT-P079
    got wrong before getting it right. The first attempt was
    ``WALL_MAX_EXCEEDS_RESPONSE_TTL = MEASURED_WALL_MAX_S > RESPONSE_CACHE_TTL_S``
    with a test asserting ``flag == (MEASURED_WALL_MAX_S > RESPONSE_CACHE_TTL_S)``.
    **A mutation that hard-coded the flag to ``True`` SURVIVED that test**, because
    when the computed answer is also ``True`` the assertion cannot tell the two
    apart. A parameterised function can be shown to vary with its inputs, which
    is what "derived" has to mean if a test is going to pin it.
    """
    return wall_max_s > ttl_s


#: The honest maximum now EXCEEDS the response cache TTL — #1866's P4 risk
#: already realised on the pre-fix system: a pass that outlasts the TTL keeps
#: nothing warm. Computed, so it cannot be held at a comfortable value by
#: leaving one of its inputs stale, which is exactly how the old
#: `MEASURED_WALL_MAX_S < TTL` assertion stayed green for three cycles
#: (LAT-P075's wrong-gate lesson, applied to this module's own guard).
WALL_MAX_EXCEEDS_RESPONSE_TTL = wall_max_exceeds_response_ttl()

#: How many production passes stand behind the range above. Recorded because a
#: maximum drawn from a finite sample is a lower bound on the true maximum, and
#: every margin computed against it inherits that.
MEASURED_WALL_SAMPLE_PASSES = 32

# ---------------------------------------------------------------------------
# LAT-P270 / #3398 — THE PASS PERIOD, MEASURED, and why `quantised_period_s()`
# may not be substituted for it here.
#
# Read once from the warmer's own ring (`GET /api/admin/typeahead-warmer/last`),
# production `2629172a`, 32 passes spanning 1,233.7 s. `period_s` was checked
# against the start-to-start gap reconstructed from `at - seconds_wall` and
# agrees to 0.004 s, so the field is the real inter-pass period.
#
#     30.0  30.0  30.0  30.0  30.0  30.1  30.2  30.4  31.0  31.0  31.1
#     33.7  35.3  37.3  39.8  40.0  40.0  40.0  40.0  40.0  40.0  40.0
#     47.4  47.7  48.0  59.0                            139.7
#
# 🔴 `quantised_period_s(10, wall, 30)` PREDICTS 30 s for every wall this ring
# contains (max 19.156 s), and the ring contains 40 s eleven times and 48 s
# once. The helper models a beat grid aligned to pass starts; the live grid is
# not aligned to them, so the floor expires mid-beat and the pass waits a whole
# further beat. The helper is right about what it models and is left alone — but
# a threshold derived from it would be derived from a period production does not
# have, which is the LAT-P062 failure (a bound reasoned from the beat while the
# measured period was half again as long) repeated one module over.
#
# The lock-stretched outlier is carried SEPARATELY rather than folded into the
# max. 139.7 s is one pass, it is `_LOCK_TTL_SECONDS`-scale not cadence-scale,
# and no refresh-ahead threshold can be made safe against it (see
# `refresh_ahead_safe_floor_s()`); averaging it into the routine max would hide
# that by making the floor look like a tuning problem.
MEASURED_PERIOD_MAX_S = 48.0
MEASURED_PERIOD_MAX_WITH_LOCK_S = 139.728
MEASURED_PERIOD_MEDIAN_S = 40.0
MEASURED_PERIOD_SAMPLE_PASSES = 32


def refresh_ahead_safe_floor_s(
    period_max_s: float = MEASURED_PERIOD_MAX_S,
    wall_max_s: float = MEASURED_WALL_MAX_S,
) -> float:
    """The least refresh-ahead threshold whose `fresh` skip keeps its promise.

    The promise is written at the skip itself in `tasks/typeahead_warmer.py`:
    an entry is rebuilt "when it is close enough to expiry that it would not
    survive until the next pass". So a skip is only honest when the entry
    outlives the longest wait until something rewrites it.

    A skip at threshold ``T`` leaves an entry with more than ``T`` seconds. The
    pass that skipped it wrote nothing, so the next write is the NEXT pass —
    up to ``period_max`` away — and that pass may not reach this particular
    entry until ``wall_max`` into itself, because the head is re-ranked every
    pass and a query written first in one pass can be written last in the next.
    Hence ``T >= period_max + wall_max``.

    🔴 THE TERM THAT WAS MISSING IS ``wall_max``, and it is why the shipped 35
    was unsafe while looking safe. Reasoning with the period alone gives
    ``65 - 30 = 35`` and reads as exactly adequate; the entry an early pass
    observes was written LATE in the previous pass, so its remaining life is
    ``ttl - (period - wall)``, well above 35, and the skip fires.
    """
    return float(period_max_s) + float(wall_max_s)


def refresh_ahead_skip_is_reachable(
    refresh_ahead_s: float,
    ttl_s: float = RESPONSE_CACHE_TTL_S,
) -> bool:
    """Can the `fresh` skip fire at all at these constants?

    A cached entry's remaining life never exceeds the TTL it was written with,
    and the skip tests ``ttl_before > refresh_ahead``. At ``refresh_ahead >=
    ttl`` that comparison is unsatisfiable and every entry is rebuilt.

    A FUNCTION with both inputs open, for the reason
    `wall_max_exceeds_response_ttl()` is one: a bare
    ``REFRESH_AHEAD_SECONDS < RESPONSE_CACHE_TTL_S`` constant can be pinned by a
    test that cannot tell a computed answer from a hard-coded one.
    """
    return float(refresh_ahead_s) < float(ttl_s)


def derive_refresh_ahead_s(
    ttl_s: float = RESPONSE_CACHE_TTL_S,
    period_max_s: float = MEASURED_PERIOD_MAX_S,
    wall_max_s: float = MEASURED_WALL_MAX_S,
) -> int:
    """`tasks/typeahead_warmer.REFRESH_AHEAD_SECONDS`, derived rather than set.

    Two outcomes, and which one fires is arithmetic, not a preference:

    * a safe threshold exists (``floor < ttl``) — ship the floor, and the skip
      stays live and correct;
    * no safe threshold exists (``floor >= ttl``) — ship the TTL, which makes
      the skip unreachable and every pass rebuild. Slower, never cold.

    **Today it is the second**, at every wall this program has ever published:
    ``48.0 + 19.156 = 67.2 > 65`` on the ring measured for #3398, and
    ``48.0 + 66.365 = 114.4 > 65`` on `MEASURED_WALL_MAX_S`. The verdict does
    not depend on which wall constant is believed, which is the only reason a
    threshold can be retired here without first re-deriving the wall.

    🔴 WHY THIS IS DERIVED AND NOT A LITERAL. `REFRESH_AHEAD_SECONDS` was 35,
    argued in a docstring against a **45 s** TTL and never re-argued when the
    TTL became 65 (Fable's GO ruling 4, 2026-08-19). At 45 the skip really was
    unreachable — "inert, and inert in the SAFE direction" — and the module
    says so. At 65 the same 35 is live: it fired on 10 of 32 production passes,
    and every pass it fired on rebuilt nothing, so the interval between real
    rebuilds became ``30 + 40 = 70 s`` against a 65 s TTL and the whole 40-term
    head expired. Five of the seven total-head losses in that ring are this,
    one is the lock, and one is both. Deriving the value means the next TTL or
    cadence move re-argues it whether or not anyone remembers to.
    """
    floor = refresh_ahead_safe_floor_s(period_max_s, wall_max_s)
    if floor >= float(ttl_s):
        return int(ttl_s)
    return int(ceil(floor))


#: The shipped threshold, and the sole definition of it. `typeahead_warmer`
#: imports this rather than carrying a second copy — the drift between a
#: constant and the TTL it is argued against is the whole of #3398.
REFRESH_AHEAD_S = derive_refresh_ahead_s()

#: True when the line above has retired the skip. Reported by the warmer in its
#: pass summary so an operator reading `fresh: 0` can tell "nothing was fresh"
#: from "the skip cannot fire" — gotcha #53, two different facts that produce
#: the same zero.
REFRESH_AHEAD_SKIP_REACHABLE = refresh_ahead_skip_is_reachable(REFRESH_AHEAD_S)

# ---------------------------------------------------------------------------
# LAT-P074 — THE PASS-ONLY WALL, MEASURED. And why it is NOT substituted above.
#
# `MEASURED_WALL_MAX_S = 42.6` is a known underestimate (LAT-P073 §5 registered
# it as owed). It comes from LAT-P063's paired sweep, and the p95 LAT-P073
# reached for instead (44.6 s) was worse still: it is a percentile over a MIXED
# distribution of real passes and ~10 ms no-ops, and no-ops only drag a
# percentile DOWN. Substituting one for the other would have been the
# projected-vs-measured trap this module's docstring exists to prevent.
#
# LAT-P074 took the clean measurement. `warm_typeahead`'s duration history is
# BIMODAL with a 460x gap and no ambiguity whatsoever — 33 executions at
# <= 71 ms and 17 at >= 32,852 ms, nothing in between — so "which runs were real
# passes" needs no judgement call. Read 2026-08-20T00:15Z from
# `GET /api/admin/celery/task-metrics/warm_typeahead`, saturated 50-sample ring
# over a 1,261 s window, and corroborated by direct pass summaries sampled off
# `last_result_summary` (wall 47.776 s, 53.920 s):
#
#     pass-only wall   min 32.852 s   p50 40.991 s   p95 47.862 s   max 53.920 s
#     no-op            max 0.071 s    (n = 33)
#
# 🔴 **THESE ARE NOT SUBSTITUTED INTO `MEASURED_WALL_*` ABOVE, AND THAT IS A
# DECISION RATHER THAN AN OVERSIGHT.** Substituting the MEDIAN flips the LIVE
# 10 s beat's verdict from `MARGINAL` to `UNSAFE`: at a 40.991 s median,
# P(10) = 10 * ceil(40.991/10) = 50 s, over the 45 s TTL on a TYPICAL pass and
# not merely on the tail. That is a production finding requiring the TTL
# decision Fable holds (LAT-P074 item 3), not a constant edit smuggled in on a
# measurement commit — ruling 075's shape, where a derivation whose inputs have
# moved emits a visible refusal instead of quietly re-deriving.
#
# The consequence is PINNED, not merely written down:
# `test_the_pass_only_measurement_grades_the_live_beat_unsafe` asserts the flip,
# and `test_the_ttl_that_returns_the_live_beat_to_safe` asserts the number that
# undoes it. Swapping the constants is the FIRST thing to do once the TTL is
# ruled; until then the grader stays optimistic and the tests say by how much.
PASS_ONLY_WALL_MIN_S = 32.852
PASS_ONLY_WALL_MEDIAN_S = 40.991
PASS_ONLY_WALL_P95_S = 47.862
PASS_ONLY_WALL_MAX_S = 53.920

#: 17 real passes in the duration ring plus the directly-sampled summaries. A
#: maximum from a finite sample is a LOWER BOUND on the true maximum, and every
#: margin derived from it inherits that — which is exactly how 42.6 came to be
#: wrong by 11.3 s.
PASS_ONLY_WALL_SAMPLE_PASSES = 17

#: The measured no-op ceiling. Recorded because it is what makes the split
#: defensible: the two modes are 460x apart, so no threshold between 0.1 s and
#: 30 s changes a single classification.
PASS_ONLY_NOOP_MAX_S = 0.071

#: A derived period must clear the TTL by at least this much to be called SAFE.
#: 5 s is one half of today's beat and roughly twice the 2.4 s that separates the
#: worst measured wall from the TTL — deliberately larger than the gap it is
#: judging, so that "SAFE" cannot be reached by a coincidence of arithmetic.
SAFETY_MARGIN_S = 5.0

# ---------------------------------------------------------------------------
# LAT-P075 — THE FIRST READ OF THE DEPLOYED INSTRUMENT, and the input it moved.
#
# `GET /api/admin/typeahead-warmer/last` shipped on `program/latency-67` and
# deployed in `6e314028`. LAT-P075 took its first production read at
# 2026-08-20T02:5xZ: 26 real passes over a 2,196 s span, off the pass ring, which
# is pass-only BY CONSTRUCTION (skips are counted into `skips:<reason>`, never
# ringed) rather than by a bimodality argument over a mixed duration list.
#
#     ring wall   min 39.316 s   p50 45.687 s   p95 55.722 s   max 61.282 s   (n=26)
#
# 🔴 **THE WORST WALL MOVED AGAIN: 53.920 -> 61.282 s, +7.36 s.** This is the
# third time this program has watched a sampled maximum turn out to be a lower
# bound — 42.6 was wrong by 11.3 s, and 53.920 is now wrong by 7.36 s — and it is
# recorded here because the TTL that ships in this same commit was ratified
# against 53.920.
#
# ⚠️ **CONSEQUENCE, STATED AND PINNED RATHER THAN QUIETLY RE-DERIVED.** At the ring
# maximum the same `grade_beat_interval` returns **MARGINAL, not SAFE**, for the
# TTL that shipped: P(10) = 10 * ceil(61.282/10) = 70 s, which is over 65. The
# TTL that would return SAFE on these inputs is 75 s.
#
# **65 SHIPS ANYWAY, AND THAT IS THE RULING RATHER THAN AN OVERSIGHT.** Fable's
# GO ruling 4 closes TTL derivation explicitly — "do not spend another cycle
# deriving a TTL" — and forecloses exactly this move: a TTL raised to survive the
# regressed period is a decision to serve stale data instead of fixing the
# regression. Chasing 65 -> 75 on a moved maximum is that move. The repair is
# `derive_message_expiry_s()`; this block is the disclosure that the ratified
# number now stands on a thinner margin than the one it was ratified on.
#
# Pinned by `test_the_ring_wall_grades_the_ratified_ttl_marginal`.
RING_WALL_MIN_S = 39.316
RING_WALL_MEDIAN_S = 45.687
RING_WALL_P95_S = 55.722
RING_WALL_MAX_S = 61.282

#: Real passes behind the ring triple. Larger than `PASS_ONLY_WALL_SAMPLE_PASSES`
#: and cleaner in kind — but still a finite sample, so still a lower bound.
RING_WALL_SAMPLE_PASSES = 26

# ---------------------------------------------------------------------------
# THE MESSAGE-EXPIRY DERIVATION — LAT-P075.
#
# 🔴 NOT the period repair, though it was drafted as one and #2014 names it as the
# period's mechanism. It stops a measured two-thirds message discard and makes
# background saturation readable; the period's cause is `--concurrency=2` on
# `worker-background` shared by 57 beats. See `derive_message_expiry_s` below and
# `background_slot_occupancy()` at the bottom of this module.
#
#: Mirrored from `tasks/typeahead_warmer._LOCK_TTL_SECONDS`, and a MIRROR is all
#: it is — `test_the_mirrored_lock_ttl_equals_the_warmers_own_constant` asserts
#: the two agree, because for a month they did not and nothing said so.
#:
#: ⚠️ **WAS `120`, AND THE DRIFT IS THE REASON THIS COMMENT EXISTS.** #7510 took
#: the warmer's lock TTL 120 -> 45 (a killed child cannot release, and 120 against
#: a 65 s entry emptied the head on every recycle). This mirror did not follow,
#: so the module spent that month deriving from a lock TTL that had not existed
#: since the morning. Nothing caught it because nothing compared them.
LOCK_TTL_S = 45

#: How many of this beat's messages may be alive in the broker at once.
#: STRUCTURAL, not sampled: `expires / beat_s` of them coexist by construction and
#: all but one are destined for the lock- or floor-skip path, measured at <= 71 ms
#: (`PASS_ONLY_NOOP_MAX_S`). The cap is what keeps raising the bound a bounded act
#: rather than an open one. Same constant, same job, as
#: `search_head_warmer.MAX_LIVE_MESSAGES`; the two beats differ in period so the
#: seconds differ (12 x 10 s here, 9 x 20 s there).
#:
#: W-1 (2026-11-06): 12 -> 8 with the beat 10 -> 15 s, so the window a queued fire
#: may wait stays the 120 s it was (8 x 15 s) and the broker holds fewer of them.
MAX_LIVE_MESSAGES = 8


def derive_message_expiry_s(
    *,
    beat_s: float = CURRENT_BEAT_INTERVAL_S,
    worst_wall_s: float = RING_WALL_MAX_S,
    entry_life_s: float = RESPONSE_CACHE_TTL_S,
    margin_s: float = SAFETY_MARGIN_S,
    max_live: int = MAX_LIVE_MESSAGES,
) -> float:
    """How long a `warm-typeahead` message must be allowed to live. Derived.

    ## The defect this repairs, measured rather than argued

    `_EXPIRING_WARMER_BEATS["warm-typeahead"]` was **10**, equal to the beat
    period, on the reasoning that `expires` must never exceed the period or a
    superseded message survives its own replacement. That reasoning is sound for
    a task whose wall is SHORTER than its beat period. `warm_typeahead`'s is not:
    it runs 39.3-61.3 s against a 10 s beat.

    When the wall exceeds the period, the fires that land DURING a pass are not
    superseded messages — they are the only start opportunities that exist, and
    they are all held off by the run lock until the pass ends. Expiring them at
    one beat period destroys every one of them except those published in the
    final `expires` seconds of the pass.

    **The arithmetic is exact and production matches it.** Of the fires in one
    pass period, the fraction that can execute at all is::

        (expires + max(0, period - wall)) / period

    At the values measured 2026-08-20T02:5xZ — expires 10 s, wall p50 45.7 s,
    period p50 53.5 s — that predicts **32.7 %**. The deployed instrument's own
    counters said **30.5 %**: 26 ringed passes plus 41 counted skips = 67
    executions against ~220 beat fires over 2,196 s. Two thirds of the warmer's
    firing opportunities were being discarded unexecuted, by a bound whose stated
    purpose they did not fall under.

    ## The derived value

    The bound is `max_live * beat_s` — a structural cap on how many of this
    beat's messages may be alive at once — floored by two quantities it must
    clear, each a REFUSAL rather than a smaller number:

    * `worst_wall_s + margin_s`, so a message published during a pass survives to
      that pass's end. This is the safety property the whole derivation exists
      for, and it is now compared against the WALL directly.
    * `entry_life_s`, so a fire outlives the entries it was published for. Below
      one entry lifetime a queued fire can only ever arrive after the head it was
      scheduled to refresh has already gone.

    🔴 **THIS USED TO DERIVE FROM `LOCK_TTL_S` AND THIS SEVERS IT, WHICH IS THE
    POINT RATHER THAN A TIDY-UP.** The old argument ran: the only thing that can
    legitimately delay a message is the run lock, the lock cannot be held past its
    own TTL, so a message older than that TTL is provably not waiting on the lock
    and is genuinely superseded. **Both halves of that are now false.**

    1. #7510 gave the warmer a renewal holder (`_LOCK_RENEW_SECONDS`), so the lock
       is re-`expire`d for as long as the pass runs. A renewed lock is bounded by
       the PASS, not by its own TTL, and "held past its own TTL" is exactly what
       the holder exists to do. The premise was true until the holder shipped.
    2. The same change took the TTL 120 -> 45. Had this stayed coupled, the mirror
       correction three lines above would have cut the delivery bound 120 -> 45 as
       a silent side effect of a repair aimed at the residual-lock hole — on the
       one beat whose delivered-fire ratio #3364 MEASURED to track this exact
       number::

           expires 300 -> 0.87   warm-event-concepts
           expires 120 -> 0.37   warm-typeahead        <- this beat
           expires 110 -> 0.23   flush-search-gin-pending-lists
           expires  20 -> 0.03   warm-search-head

       So the "obvious" repair of the drift was a ~2.7x cut in warm-up delivery to
       the search box, arriving as tidying. It is the same trap #3655 severed on
       the sibling beat, left un-severed here because LAT-P075 wrote the coupled
       version and #3655 only ever touched `search_head_warmer`.

    The two constants answer two different questions — "how long may a residual
    lock suppress passes" and "how long is a queued fire still worth delivering" —
    and a congested `worker-background` is precisely when they pull apart. **The
    wired value does not move (120 = 12 x 10 s); what moves is what it is a fact
    ABOUT.**

    ⚠️ What the old argument still buys, kept because a reader will ask whether
    the new bound is permissive enough: 120 > 45, so every message this warmer
    could itself be holding off behind its own lock still survives.

    ⚠️ And why the bound is NOT one entry life, which is the shape the sibling
    settled on: `search_head_warmer`'s entry life (180 s) is above its old wired
    value, so deriving from it moved nothing. Typeahead's is 65 s, BELOW the wired
    120, so the same formula here would be the 2.7x cut arriving by a second road.
    The sibling's argument for capping at one entry life is redundancy — "one more
    recovery fire behind the nine already queued buys nothing" — and redundancy is
    bounded by `max_live`, which is therefore where this beat bounds it. Staleness
    is the wrong axis: once the head is cold a delivered fire is worth MORE, not
    less, because nothing else repopulates it.

    ## What it costs, stated

    Every fire now executes. The ones that cannot start a pass take the lock-skip
    path, measured at **<= 71 ms** (`PASS_ONLY_NOOP_MAX_S`). At 6 fires/min that
    is ~0.4 s of worker-slot time per minute, ~0.7 % of one slot. Publishes are
    unchanged — this bound touches delivery, never the publish rate — so #1609's
    background-queue arrival share is untouched in both directions.
    """
    if beat_s <= 0 or worst_wall_s <= 0 or entry_life_s <= 0 or max_live <= 0:
        raise ValueError("beat, wall, entry life and live-message cap must all be positive")
    if margin_s < 0:
        raise ValueError("margin must not be negative")

    expires_s = float(max_live) * float(beat_s)

    # Each of these is a REFUSAL, never a quietly raised value — ruling 075's
    # shape. A bound that cannot do its job must say so, not grow until it can.
    survives_a_pass = worst_wall_s + margin_s
    if expires_s < survives_a_pass:
        raise ValueError(
            f"expires {expires_s}s ({max_live} x {beat_s}s) is below the measured worst "
            f"pass wall plus margin ({survives_a_pass:.3f}s) — a message published during "
            f"a pass still cannot survive to the lock release, which is the discard this "
            f"bound exists to stop"
        )
    if expires_s < entry_life_s:
        raise ValueError(
            f"expires {expires_s}s ({max_live} x {beat_s}s) is below one entry lifetime "
            f"({entry_life_s}s) — a queued fire could only ever arrive after the head it "
            f"was scheduled to refresh had already expired"
        )
    return expires_s


def executable_fire_fraction(
    *, expires_s: float, wall_s: float, period_s: float, beat_s: float = CURRENT_BEAT_INTERVAL_S
) -> float:
    """The share of beat fires that can execute at all, given an `expires` bound.

    The model `derive_message_expiry_s` rests on, exposed so it can be graded
    against production rather than believed. Returns a fraction of fires, not of
    publishes — a discarded message was published and then thrown away, which is
    precisely the loss this quantity exists to make visible.
    """
    if period_s <= 0 or beat_s <= 0 or wall_s <= 0 or expires_s <= 0:
        raise ValueError("expires, wall, period and beat must all be positive")
    live_s = min(float(expires_s), float(period_s)) + max(0.0, float(period_s) - float(wall_s))
    return min(1.0, live_s / float(period_s))


class BeatVerdict:
    """Three-valued, because "unknown" and "unsafe" are not the same answer.

    Doctrine clause 1: a derivation that could not run must not render as one
    that ran and approved. `REFUSED` is reachable and is not a synonym for
    `UNSAFE` — it means the inputs did not support an answer at all.
    """

    SAFE = "safe"
    MARGINAL = "marginal"
    UNSAFE = "unsafe"
    REFUSED = "refused"


@dataclass(frozen=True)
class BeatGrade:
    """The full derivation for one candidate beat interval, with its own workings.

    Carries the intermediate periods rather than only the verdict: a reader who
    disagrees with the verdict needs to be able to see which wall produced it,
    and an instrument that reports a conclusion without the work is the shape
    ruling 074 asks us not to ship.
    """

    beat_s: float
    verdict: str
    reason: str
    period_at_median_s: Optional[float] = None
    period_at_worst_s: Optional[float] = None
    period_at_best_s: Optional[float] = None
    crosses_cliff_on_worst: Optional[bool] = None
    crosses_cliff_on_median: Optional[bool] = None
    arrivals_per_min: Optional[float] = None
    notes: tuple = field(default_factory=tuple)

    @property
    def is_shippable(self) -> bool:
        """Only `SAFE` ships. `MARGINAL` explicitly does not.

        `MARGINAL` describes today's live value, so this property is deliberately
        NOT "is the current config acceptable" — it is "may this be adopted as a
        change". Adopting a marginal value on purpose is a different decision
        from having inherited one, and it needs Alex, not a boolean.
        """
        return self.verdict == BeatVerdict.SAFE


def quantised_period_s(beat_s: float, wall_s: float, floor_s: float = MIN_PASS_PERIOD_S) -> float:
    """The pass period a given beat interval produces for a given pass wall.

    A pass can only start on a beat fire, and not before the floor has elapsed
    since the last start. So the effective period is the larger of (wall, floor)
    rounded UP to the next whole beat.

    This is the equation LAT-P062 measured directly when it removed the 30 s beat:
    a ~31 s pass inside a 30 s beat skipped every other fire and quantised to
    ~60 s. It is reproduced here so the same arithmetic cannot be done informally
    in a directive and come out differently.
    """
    if beat_s <= 0:
        raise ValueError("beat_s must be positive")
    if wall_s <= 0:
        raise ValueError("wall_s must be positive")
    binding = max(wall_s, floor_s)
    return beat_s * ceil(binding / beat_s)


def background_arrivals_per_min(beat_s: float) -> float:
    """Messages per minute this beat publishes into `background`.

    The half of the trade the W-move is buying, stated in the same units LAT-P071
    measured the queue in (8.33 msg/min total background inflow, of which
    `warm_typeahead` at a 10 s beat is 6.00/min = 72.0 %).
    """
    if beat_s <= 0:
        raise ValueError("beat_s must be positive")
    return 60.0 / beat_s


def grade_beat_interval(
    beat_s: float,
    *,
    wall_median_s: Optional[float] = None,
    wall_max_s: Optional[float] = None,
    wall_min_s: Optional[float] = None,
    ttl_s: int = RESPONSE_CACHE_TTL_S,
) -> BeatGrade:
    """Grade a candidate `warm-typeahead` beat interval against the 45 s cliff.

    Returns `REFUSED` — never a number, never a guess — when the measured wall
    inputs are absent or incoherent. That is ruling 075's shape: where the history
    cannot support a derivation, the answer is a visible refusal.
    """
    median = MEASURED_WALL_MEDIAN_S if wall_median_s is None else wall_median_s
    worst = MEASURED_WALL_MAX_S if wall_max_s is None else wall_max_s
    best = MEASURED_WALL_MIN_S if wall_min_s is None else wall_min_s

    if beat_s is None or beat_s <= 0:
        return BeatGrade(
            beat_s=beat_s,
            verdict=BeatVerdict.REFUSED,
            reason="beat interval must be a positive number of seconds",
        )
    if None in (median, worst, best) or min(median, worst, best) <= 0:
        return BeatGrade(
            beat_s=beat_s,
            verdict=BeatVerdict.REFUSED,
            reason="no measured pass wall available; a beat interval cannot be graded without one",
        )
    if not (best <= median <= worst):
        # An incoherent range is a refusal rather than a silent reorder: the
        # caller has passed something it does not understand, and quietly sorting
        # it would produce a confident answer from a confused input.
        return BeatGrade(
            beat_s=beat_s,
            verdict=BeatVerdict.REFUSED,
            reason=f"incoherent wall range: min={best} median={median} max={worst}",
        )
    if ttl_s <= 0:
        return BeatGrade(
            beat_s=beat_s,
            verdict=BeatVerdict.REFUSED,
            reason="response cache TTL must be positive",
        )

    p_median = quantised_period_s(beat_s, median)
    p_worst = quantised_period_s(beat_s, worst)
    p_best = quantised_period_s(beat_s, best)

    crosses_worst = p_worst > ttl_s
    crosses_median = p_median > ttl_s

    arrivals = background_arrivals_per_min(beat_s)
    notes = (
        f"period = beat * ceil(max(wall, {MIN_PASS_PERIOD_S}s floor) / beat)",
        f"cliff = {ttl_s}s response TTL; LAT-P063 measured 20/20 passes over it lost entries",
        f"publishes {arrivals:.2f} msg/min into background",
    )

    if crosses_median:
        # The median pass crosses. Every reachable wall at or above the median
        # empties the head, so this is not a tail risk, it is the normal case.
        verdict = BeatVerdict.UNSAFE
        reason = (
            f"period at the MEDIAN measured wall is {p_median:.0f}s, over the {ttl_s}s TTL — "
            f"the head is emptied on a typical pass, not merely on a bad one"
        )
    elif crosses_worst:
        verdict = BeatVerdict.MARGINAL
        reason = (
            f"period at the median wall is {p_median:.0f}s (inside {ttl_s}s) but "
            f"{p_worst:.0f}s at the worst measured wall — the upper tail crosses"
        )
    elif p_worst > ttl_s - SAFETY_MARGIN_S:
        verdict = BeatVerdict.MARGINAL
        reason = (
            f"period clears the TTL on the whole measured range (worst {p_worst:.0f}s) "
            f"but by less than the {SAFETY_MARGIN_S:.0f}s margin; the measured maximum is "
            f"a lower bound on the true maximum over {MEASURED_WALL_SAMPLE_PASSES} passes"
        )
    else:
        verdict = BeatVerdict.SAFE
        reason = (
            f"period is {p_worst:.0f}s even at the worst measured wall, clearing the "
            f"{ttl_s}s TTL by at least {SAFETY_MARGIN_S:.0f}s"
        )

    return BeatGrade(
        beat_s=beat_s,
        verdict=verdict,
        reason=reason,
        period_at_median_s=p_median,
        period_at_worst_s=p_worst,
        period_at_best_s=p_best,
        crosses_cliff_on_worst=crosses_worst,
        crosses_cliff_on_median=crosses_median,
        arrivals_per_min=arrivals,
        notes=notes,
    )


#: The interval Fable's LAT-P072 item 2 rules as the first W-move. Named as a
#: constant so the guard test asserts against the ACTUAL proposal rather than
#: against a number a future reader might assume it was.
PROPOSED_W_MOVE_BEAT_S = 60.0



# ---------------------------------------------------------------------------
# LAT-P074 item 3 — THE TTL DERIVATION. Fable, 2026-08-19:
#
#   "derive the TTL per ruling 075 — TTL >= measured worst pass wall + margin,
#    margin stated — and bring me the number with its registered prediction
#    (cache-entry loss goes to zero; staleness cost bounded and named)."
#
# 🔴 THE FORMULA AS RULED PRICES THE WRONG QUANTITY, AND THE ARITHMETIC SAYS SO
# RATHER THAN AN OPINION. An entry is rebuilt once per PASS, so what it has to
# survive is the gap from one rebuild to the next — the pass PERIOD — and the
# period is the wall QUANTISED UP to the next beat fire (`quantised_period_s`,
# the same equation LAT-P062 measured directly). At the live 10 s beat the worst
# measured wall of 53.920 s quantises to a 60 s period. So:
#
#     Fable's literal reading   TTL >= 53.920 + margin   ->  59 s at margin 5
#     the survival requirement  TTL >= 60.000 + margin   ->  65 s at margin 5
#
# and at 59 s (or at 60 s) `grade_beat_interval` returns MARGINAL with ZERO
# headroom, which is precisely the "coincidence of arithmetic" `SAFETY_MARGIN_S`
# was written to refuse. 65 s is the first value at which the live beat has ever
# graded SAFE.
#
# The margin is NOT a new number invented for this decision — it is
# `SAFETY_MARGIN_S`, the constant this module already uses to separate SAFE from
# MARGINAL. Reusing it is deliberate: a decision whose margin was chosen after
# seeing the answer is a decision whose margin is an output.
#
# Ruling 075's three required properties, in order: the shortfall is visible as
# a REFUSAL (`prediction_holds=False` with a distinct verdict, never an empty
# success); the record names the floor it measured AND the budget it derived,
# both numbers, together; and it marks the state as one to FIX rather than one
# to watch.
# ---------------------------------------------------------------------------


class TtlVerdict:
    """Four-valued. `REFUSED` is not a synonym for `INSUFFICIENT`."""

    #: The derived TTL clears the quantised period AND the measured period, so
    #: `cache-entry loss goes to zero` survives contact with production.
    SUFFICIENT = "sufficient"
    #: A real derived number whose attached prediction is false at the measured
    #: period. The number is not wrong; the claim about it is.
    INSUFFICIENT_FOR_PREDICTION = "insufficient_for_prediction"
    #: No measured period was supplied, so the prediction cannot be graded
    #: either way. Distinct from `INSUFFICIENT` on purpose: "I could not check"
    #: must never render as "I checked and it fails", any more than as a pass
    #: (ruling 075, second clause).
    PREDICTION_UNGRADED = "prediction_ungraded"
    #: The inputs did not support a derivation at all.
    REFUSED = "refused"


@dataclass(frozen=True)
class TtlDerivation:
    """The whole derivation, with its workings. Rulings 074 and 075."""

    verdict: str
    reason: str
    #: The recommendation: smallest integer TTL clearing the quantised period.
    derived_ttl_s: Optional[float] = None
    #: Fable's literal reading, carried so the departure is visible rather than
    #: silently substituted. A derivation that quietly answers a different
    #: question than the one asked is the shape doctrine clause 2 banks.
    wall_plus_margin_ttl_s: Optional[float] = None
    #: The floors, both named in the same record (ruling 075, property 2).
    measured_wall_floor_s: Optional[float] = None
    quantised_period_floor_s: Optional[float] = None
    margin_s: Optional[float] = None
    beat_s: Optional[float] = None
    #: The TTL that drives loss to zero at the OBSERVED period, when one is
    #: supplied. `None` means unmeasured, never zero.
    loss_free_ttl_s: Optional[float] = None
    measured_period_s: Optional[float] = None
    current_ttl_s: Optional[int] = None
    #: How stale an entry may become at the derived TTL — the cost Fable asked
    #: to have bounded and named.
    max_staleness_s: Optional[float] = None
    notes: tuple = field(default_factory=tuple)

    @property
    def prediction_holds(self) -> bool:
        """Does `cache-entry loss goes to zero` survive contact with the period?

        `False` for both `INSUFFICIENT_FOR_PREDICTION` and `PREDICTION_UNGRADED`,
        and those are different states — read `verdict`, never this alone. The
        property exists so no call site hand-writes `verdict == SUFFICIENT` and
        quietly grows a second definition of the same idea.
        """
        return self.verdict == TtlVerdict.SUFFICIENT


def derive_response_ttl_s(
    *,
    worst_pass_wall_s: Optional[float] = None,
    beat_s: float = CURRENT_BEAT_INTERVAL_S,
    margin_s: float = SAFETY_MARGIN_S,
    measured_period_s: Optional[float] = None,
    current_ttl_s: int = RESPONSE_CACHE_TTL_S,
) -> TtlDerivation:
    """Derive `/typeahead`'s response-cache TTL from the measured pass wall.

    Ruling 075, in the direction it was written for: the derived value may never
    fall below the phase's own measured floor, and where the inputs do not
    support the claim being made, the output is a refusal naming both numbers
    rather than a plausible default.

    `worst_pass_wall_s` defaults to the LAT-P074 pass-only maximum. Pass a fresher
    one from `GET /api/admin/typeahead-warmer/last` (`passes.seconds_wall.max`) —
    that endpoint exists so this derivation never has to run against a stale
    constant again, which is how 42.6 s survived being wrong by 11.3 s.
    """
    floor = PASS_ONLY_WALL_MAX_S if worst_pass_wall_s is None else worst_pass_wall_s

    if floor is None or floor <= 0:
        return TtlDerivation(
            verdict=TtlVerdict.REFUSED,
            reason="no measured pass wall; a TTL cannot be derived without a floor",
        )
    if margin_s is None or margin_s < 0:
        return TtlDerivation(
            verdict=TtlVerdict.REFUSED,
            reason=f"margin must be a non-negative number of seconds, got {margin_s!r}",
            measured_wall_floor_s=floor,
        )
    if beat_s is None or beat_s <= 0:
        return TtlDerivation(
            verdict=TtlVerdict.REFUSED,
            reason=f"beat interval must be positive to quantise a period, got {beat_s!r}",
            measured_wall_floor_s=floor,
        )
    if current_ttl_s is None or current_ttl_s <= 0:
        return TtlDerivation(
            verdict=TtlVerdict.REFUSED,
            reason="current response TTL must be positive",
            measured_wall_floor_s=floor,
        )

    period_floor = quantised_period_s(beat_s, floor)
    derived = float(ceil(period_floor + margin_s))
    wall_only = float(ceil(floor + margin_s))

    notes = (
        f"an entry must survive one PASS PERIOD, not one pass wall: "
        f"period = {beat_s:.0f}s * ceil(max({floor:.3f}s, {MIN_PASS_PERIOD_S}s) / "
        f"{beat_s:.0f}s) = {period_floor:.0f}s",
        f"TTL >= {period_floor:.0f}s + {margin_s:.0f}s margin = {derived:.0f}s "
        f"(vs current {current_ttl_s}s)",
        f"Fable's literal wall+margin reading gives {wall_only:.0f}s, at which "
        f"grade_beat_interval still returns MARGINAL with zero headroom",
        f"the wall floor is a max over {PASS_ONLY_WALL_SAMPLE_PASSES} passes and is "
        "a LOWER bound on the true maximum",
    )

    common = {
        "derived_ttl_s": derived,
        "wall_plus_margin_ttl_s": wall_only,
        "measured_wall_floor_s": floor,
        "quantised_period_floor_s": period_floor,
        "margin_s": margin_s,
        "beat_s": beat_s,
        "current_ttl_s": current_ttl_s,
        "max_staleness_s": derived,
        "notes": notes,
    }

    if measured_period_s is None:
        return TtlDerivation(
            verdict=TtlVerdict.PREDICTION_UNGRADED,
            reason=(
                f"derived {derived:.0f}s from a {period_floor:.0f}s quantised-period floor "
                f"+ {margin_s:.0f}s margin, but NO measured period was supplied. The "
                "prediction 'cache-entry loss goes to zero' is UNGRADED, which is not the "
                "same as met — the quantiser predicts the period, production measures it, "
                "and this program has already been wrong about that gap once"
            ),
            **common,
        )

    if measured_period_s <= 0:
        return TtlDerivation(
            verdict=TtlVerdict.REFUSED,
            reason=f"measured period must be positive, got {measured_period_s!r}",
            **common,
        )

    loss_free = float(ceil(measured_period_s + margin_s))

    if derived >= loss_free:
        return TtlDerivation(
            verdict=TtlVerdict.SUFFICIENT,
            reason=(
                f"derived {derived:.0f}s clears the {period_floor:.0f}s quantised period "
                f"floor and the {measured_period_s:.3f}s measured period; every entry "
                f"survives to its next rebuild, at a bounded staleness of {derived:.0f}s"
            ),
            loss_free_ttl_s=loss_free,
            measured_period_s=measured_period_s,
            **common,
        )

    return TtlDerivation(
        verdict=TtlVerdict.INSUFFICIENT_FOR_PREDICTION,
        reason=(
            f"derived {derived:.0f}s clears the quantised period floor, but the OBSERVED "
            f"period is {measured_period_s:.3f}s — an entry rebuilt at the start of one "
            f"pass is dead {measured_period_s - derived:.1f}s before the next pass reaches "
            f"it. Cache-entry loss does NOT go to zero at {derived:.0f}s; it goes to zero "
            f"at {loss_free:.0f}s, and a {loss_free:.0f}s TTL is a different conversation. "
            "When the observed period exceeds the quantiser's prediction, the defect is "
            "the period, not the TTL"
        ),
        loss_free_ttl_s=loss_free,
        measured_period_s=measured_period_s,
        **common,
    )


# ---------------------------------------------------------------------------
# LAT-P075 — THE PERIOD REGRESSION'S ACTUAL CAUSE, made checkable.
#
# This module exists because "a constant whose only defence is a paragraph will
# eventually be changed by someone who did not read the paragraph". The same is
# true of a finding: a cause that lives only in a report is a cause the next
# window re-derives. So the arithmetic behind the period tail goes here, next to
# the arithmetic behind the cliff, and its guard goes in the test suite.
# ---------------------------------------------------------------------------

#: `worker-background`'s celery `--concurrency`, from `backend/Procfile`.
#: Mirrored, and pinned against the Procfile by
#: `test_background_concurrency_mirror_matches_the_procfile`.
BACKGROUND_WORKER_CONCURRENCY = 2


def background_slot_occupancy(
    *, wall_s: float = RING_WALL_MEDIAN_S, period_s: float = 50.072
) -> float:
    """The share of ONE background worker slot that `warm_typeahead` holds.

    ## Why this number is the period regression

    The period was 42.5-51.7 s at LAT-P062 and is 40.1-547.2 s now, and nothing
    about the beat changed: it was 10 s then and it is 10 s now. What changed is
    the pass wall, 32.0 s -> 45.7 s median, against a period that barely moved.

    `worker-background` runs `--concurrency=2`. **103 beat entries route to that
    queue** (58 explicit + 45 fall-through, re-derived 2026-08-26 — the running
    count and every re-derivation live on `BACKGROUND_BEAT_COUNT` below; the
    numbered corrections that follow are dated history and keep the counts they
    were written with) and one of them is this warmer. At LAT-P062's numbers the warmer held
    32.0/50 = 64 % of one of the two slots; at today's it holds **91 %** —
    effectively a permanent resident of one slot.

    🔴 **LAT-P076 corrects two facts LAT-P075 stated here.** Both were wrong in
    the direction that makes the queue look emptier than it is, and both are
    pinned by tests now rather than left as prose:

    1. **It is 102 beats, not 57.** 57 is the count with an EXPLICIT
       ``options={"queue": "background"}``. A further **45** carry no queue at
       all and land here through ``task_default_queue = "background"`` — among
       them ``turbo_collapse_futures`` (mean **1,859 s**), ``backfill_winners``
       (868 s) and ``poll_polymarket_markets`` (304 s). The heaviest co-tenants
       on this queue are here BY DEFAULT, not by decision, which is the part
       that matters for the remedy: this is not a queue somebody sized, it is
       the fall-through.
    2. **``rebuild_typeahead_index`` is NOT a co-tenant.** It routes to
       ``heavy`` (``task_routes``, and its own beat ``options``). LAT-P075 named
       its p95 150 s as the thing that starves this warmer; it cannot, because
       it never contends for these two slots. The real observed starvers are
       ``discover_events`` and ``warm_event_concepts`` — and ``discover_events``
       is one of the 45 default-queue fall-throughs.

    The corrected mechanism is stronger than the one it replaces. It is not that
    a single unlucky long co-tenant occasionally lands in the free slot; it is
    that **demand exceeds capacity outright** — see `background_utilisation`.

    That is the whole regression, and it is a CAPACITY fact rather than a policy
    one. It is why neither of this cycle's two shipped changes claims to fix it:

    * the TTL is a floor under the damage (Fable's GO ruling 4 says so in the
      sentence that ratifies it), and
    * the `expires` bound governs delivery, not scheduling — during a stall the
      broker pile drains on the first free slot either way.

    The levers are all capacity or isolation — raise `--concurrency`, move the
    warmer to its own queue, or move the long backfills off `background` — and
    every one of them is a dyno-memory decision (`--max-memory-per-child=200000`
    against the dyno size) rather than a code change this lane can derive. So the
    number is brought, not spent, exactly as the TTL was.

    Returns a fraction of one slot; > 1.0 would mean the warmer alone cannot fit.
    """
    if wall_s <= 0 or period_s <= 0:
        raise ValueError("wall and period must both be positive")
    return wall_s / period_s


def free_background_slots(
    *,
    concurrency: int = BACKGROUND_WORKER_CONCURRENCY,
    wall_s: float = RING_WALL_MEDIAN_S,
    period_s: float = 50.072,
) -> float:
    """Slots left for the other 102 background beats once the warmer has its share.

    Below 1.0 means a single long co-tenant can starve the warmer completely.
    **This function answers the weaker question**, and LAT-P076 kept it only so
    the comparison with LAT-P062 stays readable. It measures the warmer against
    the pool at one instant; it cannot see that the pool is oversubscribed on
    average, which is what `background_utilisation` measures and what actually
    produces the 176.5 s p95 / 326.3 s max period tail.
    """
    return float(concurrency) - background_slot_occupancy(wall_s=wall_s, period_s=period_s)


# ---------------------------------------------------------------------------
# LAT-P076: the queue is oversubscribed, which is a stronger claim than "the
# warmer is unlucky in a FIFO". Measured 2026-08-20T04:0xZ from the live beat
# schedule (exact intervals) joined to `/api/admin/celery/schedule-adherence`
# and `/api/admin/task-metrics` durations. See
# `docs/audits/latency/lat-p076-background-capacity.md` for the derivation.
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# LAT-P076: `app/utils/typeahead_publish_gate.py` WAS DELETED, not wired. Its
# post-deploy payoff re-derived to 15.3 slot-s/h = 0.42 % of one slot (v3872:
# lock-skip p50 36 ms x 5.3 skips per period), confirming LAT-P075's ~0.2 %
# estimate and Fable's 2026-08-20 delete-on-that-condition directive. The bar to
# keep it was ~10 % of a slot. Record: `docs/audits/latency/lat-p073-publish-gate-plan.md`.
# Do not re-create it without re-deriving the payoff FIRST — it put `is_due()`
# inside the beat loop, where a fault freezes every beat in the system.
# ---------------------------------------------------------------------------

#: Beat entries whose EFFECTIVE queue is `background`. **58** name it
#: explicitly; **45** more fall through `task_default_queue`. Pinned by
#: `test_the_background_queue_carries_103_beats_and_45_are_fall_through`.
#:
#: 🔴 WAS 102 (57 explicit) UNTIL RULING 110, LAT-P077. Two explicitly-routed
#: beats — `backfill_market_shapes` and `precompute_backfill_progress` — moved
#: to `heavy` under a scoped two-task exception, so the EXPLICIT half fell
#: 57 -> 55 and the total 102 -> 100. The guard test going red on that move is
#: its designed behaviour, not a break: its own docstring reserved the case
#: ("someone giving the 45 an explicit home… the count should then be
#: re-derived"). Re-derived, not adjusted by delta.
#:
#: ⚠️ THE FALL-THROUGH DID NOT MOVE, and that is the number worth watching.
#: 45 beats are still on this queue because nobody chose a queue for them —
#: the split is the remedy question, and ruling 110 addressed the explicit
#: half only. The hygiene lever (give the 45 an explicit home) remains open.
#:
#: 🔴 RE-DERIVED AGAIN at INT-105 (2026-08-21): 100 -> **101**, explicit 55 -> **56**.
#: `program/calibration-81` (CAL-P084) added beat `calibration-beat-gauge-sampler`
#: (`crontab(minute="5,45")`) with an EXPLICIT `options={"queue": "background"}`.
#: Neither branch could see this alone: latency-72 asserts the census and
#: calibration-81 adds the beat, so each was green on its own base and the pair
#: is red. The merge is the first tree in which the number is measurable, which
#: is exactly the #1910 case — RE-DERIVED by running the census over the merged
#: `beat_schedule`, never adjusted by a delta and never resolved by taking a side.
#:
#: ✅ THE FALL-THROUGH HALF DID NOT MOVE: still **45**. That is the number this
#: test exists to watch, and the new beat named its queue rather than defaulting
#: into it — the benign direction the guard's own docstring reserves. The hygiene
#: lever (give the 45 an explicit home) remains open and untouched.
#:
#: 🔴 RE-DERIVED AGAIN at LAT-P090 (2026-08-25): 101 -> **102**, explicit 56 ->
#: **57**. This lane added `warm-search-head` (`schedule: 20.0`) with an EXPLICIT
#: `options={"queue": "background"}`. RE-DERIVED by running the census over the
#: assembled `beat_schedule`, never by adding one to the previous number (#1910).
#:
#: 🔴 AND THIS ONE IS THIS LANE'S OWN, SO IT IS DECLARED RATHER THAN NOTED. The
#: file directly below argues `background` is oversubscribed, and LAT-P090 has
#: just put another warmer on it. The mitigation is in the beat entry and it is
#: real but partial: the FIRE rate is 20 s while the PASS rate is floored at 45 s
#: inside the task, the head is 8 wide at concurrency 2, and the whole thing has
#: an env kill switch — so the added draw is ~4-8 slot-seconds per 45 s rather
#: than per fire. That is roughly 350-640 s/h against the 4,538-7,546 s/h bracket
#: below, i.e. an 8 % worst-case increase on the mean estimate. It is not zero,
#: it was a deliberate trade for a user-visible latency fix, and the Integrator
#: is told about it in the report rather than left to find it here.
#:
#: ✅ THE FALL-THROUGH HALF STILL DID NOT MOVE: **45**. The new beat named its
#: queue rather than defaulting into it — the benign direction the guard's own
#: docstring reserves.
#:
#: 🔴 MERGE RE-DERIVATION (Integrator INT-139, ux-122 fold x queue 419): the SAME
#: collision as the one directly below, one cycle later and for the third time on
#: this constant. The ux fold landed first and set 104 / explicit 59; queue 419
#: was certified against the PRE-fold master and independently set 103 /
#: explicit 58. Neither number is the merged one. Running the census over the
#: merged `beat_schedule` gives **105 / explicit 60 / fall-through still 45** —
#: and note that 104 + 103 - 102 = 105 only by luck, which is exactly the
#: arithmetic #1910 forbids and exactly why the census was run instead.
#:
#: The merged schedule carries all four of the beats the two lanes argued about:
#: `warm-search-head`, `refresh-registered-tournament-prices`,
#: `sync-tournament-results` (ux side) and `settlement-capture-sweep-nightly`
#: (queue 419). ✅ THE FALL-THROUGH HALF STILL DID NOT MOVE: **45**. All four
#: named their queue explicitly — the benign direction, four times over.
#:
#: 🔴 STANDING NOTE FOR THE NEXT LANE: this constant has now conflicted on three
#: consecutive integration cycles because every lane re-derives it from whatever
#: master it was certified against. A cert's "merge-tree is clean" is a statement
#: about a base, not about this file. Re-measure it at merge time, always.
#:
#: 🔴 Q426 RE-DERIVATION (lane1, 2026-08-28): **105 → 106, explicit 60 → 61.**
#: One beat added, `link-tournament-matchups` (`crontab(minute="*/10")`), which
#: re-asks whether a registered US Open fixture has a match market yet — the
#: question the draw census asked once at the ceremony and never again.
#: Census RUN over the assembled `beat_schedule` on this branch, not incremented
#: (#1910); base is `6010f4b4`, which already carries the INT-139 merge above,
#: so 105 was the correct starting reading and 106 is the measured one.
#: ✅ THE FALL-THROUGH HALF STILL DID NOT MOVE: **45**. The beat names its queue.
#: ⚠️ Heeding the standing note directly above: this branch is unmerged, and if
#: anything else lands a beat first this needs re-measuring at merge, not
#: adding to.
#:
#: 🔴 LAT-P109 RE-DERIVATION (latency, 2026-08-28): **106 → 107, explicit
#: 61 → 62.** One beat added, `flush-search-gin-pending-lists`
#: (`schedule: 120.0`, `queue: background`, `expires: 110`), which keeps the
#: search path's seven trigram GIN pending lists off the 4 MB sawtooth that
#: makes cold `/api/events/search` a coin flip between ~180 ms and ~1,900 ms
#: (#2255, `docs/audits/latency/lat-p109-the-gin-pending-list-sawtooth.md`).
#: Census RUN over the assembled `beat_schedule` on this branch, printed rather
#: than incremented (#1910); base is `0e2414cd`, so 106 was the correct starting
#: reading and 107 is the measured one.
#: ✅ THE FALL-THROUGH HALF STILL DID NOT MOVE: **45**. The beat names its queue.
#: ⚠️ The standing note above applies here too, and the note's OWN premise was
#: checked rather than inherited: Q426's warning that its branch was unmerged is
#: now STALE — `link-tournament-matchups` is present in `origin/master`
#: @ `0e2414cd`, so 106 was a correct reading of master and 107 is a correct
#: reading of this branch. What is still live is the contention: four unmerged
#: branches touch this file (`lane1/q419-settlement-beat`, `program/ux-120`,
#: `rescue/ux-121-prerebase-d4e510df`, `lane1/q342`), and `program/latency-92`
#: and `-93` are unmerged but add no beat. Re-measure at merge; do not add to it.
#:
#: 🔴 LAT-P137 RE-DERIVATION (latency, 2026-08-30): **107 → 108, explicit
#: 62 → 63.** One beat added, `warm-futures-categories` (`*/5`, `background`,
#: `expires: 300`) — the producer for the Search page's category census, which
#: LAT-P122 gave a shared slot and a 24 h mirror and nothing to rebuild it, so
#: the tier still costs 1,365 ms to whoever opens `/search` more than 25 minutes
#: after the last build (measured on production 2026-08-30,
#: `docs/audits/latency/lat-p137-the-census-with-no-producer.md`).
#: Census RUN over the assembled `beat_schedule` on this branch and PRINTED —
#: `explicit 63 implicit 45 total 108` — not incremented (#1910); base is
#: `64b7a034`, so 107 was the correct starting reading and 108 is the measured
#: one.
#: ✅ THE FALL-THROUGH HALF STILL DID NOT MOVE: **45**. The beat names its queue.
#: **COST, declared rather than left to the next re-derivation:** one census
#: build per period. The build is 1.37-1.59 s measured across three production
#: reads, so 288 fires a day is ~0.46 % of ONE `background` slot-day against the
#: two this queue has. It is the cheapest occupant added since this ledger
#: started counting, and it is on `background` rather than `realtime` for
#: LAT-P115's reason: a punctual rail is for payloads that go stale in seconds,
#: and this one is a census of open futures markets whose own ingest is hourly.
#: ⚠️ The standing note above applies: this branch is unmerged. Re-measure at
#: merge; do not add to it.
#: **LAT-P138 re-derivation: 107 → 108, explicit 62 → 63, fall-through still 45.**
#: One beat added, naming `background` explicitly: `warm-prop-families`
#: (`crontab(minute=43, hour="*/6")`), the producer for the team prop-families
#: tier. RE-DERIVED BY RUNNING THE CENSUS over the assembled `beat_schedule` and
#: printing all three numbers — never by adding one to 107 (#1910). The
#: fall-through half is UNMOVED at 45, which is the half this guard watches.
#:
#: Cost declaration: four fires a day. Each pass DISPATCHES rather than builds —
#: it selects the reachable set (82 teams on 2026-08-30, hard-capped at 200) and
#: sends one `refresh_prop_families` per team, each 2.6-16.8 s of database time.
#: Worst case at today's population is ~82 × 8.8 s p50 ≈ 12 min of background
#: work per pass, ~0.8 % of a slot-day, and `background` rather than `heavy`
#: because these are short bounded rebuilds, not a multi-minute compute.
#:
#: ⚠️ CONTENTION, and it is live: `program/latency-123` (LAT-P137) is unmerged
#: and moves this SAME constant 107 → 108 for `warm-futures-categories`. Both
#: readings are correct against their own base and the merged answer is 109,
#: which neither branch may write. At the merge, RE-RUN the census; do not take
#: either branch's number and do not add.
#:
#: 🔴 INTEGRATOR RE-DERIVATION AT THE MERGE (INT-158, 2026-08-30): LAT-P137 and
#: LAT-P138 each moved this constant 107 → 108 for a DIFFERENT beat, each
#: correct against its own base. Neither number survives the merge. The census
#: below was RUN over the assembled `beat_schedule` on the MERGED tree and its
#: printed value — `explicit 64 implicit 45 total 109` — is what stands here — it was not obtained by adding 1 + 1
#: (#1910). Both lanes' cost declarations above remain accurate as written.
#:
#: 🔴 RE-DERIVED at LAT-P193 (2026-09-01, #2614): 109 -> **110**, explicit
#: 64 -> **65**, fall-through UNMOVED at **45**. This lane added
#: `backfill-image-dimensions` (`crontab(minute=5, hour="*/6")`) with an
#: EXPLICIT `options={"queue": "background"}` — the benign direction this
#: constant reserves. RE-DERIVED by running the census over the assembled
#: `beat_schedule` and printing all three numbers, never by adding one to the
#: old value (#1910).
#:
#: Cost declaration: each pass fetches at most 150 distinct image URLs, reading
#: a ~4 KB prefix of each and closing the stream, with a 0.2 s pace between
#: them — so a full pass is bounded near 150 x (0.2 s + one small request) and
#: is dominated by deliberate idling, not work. It runs 4x/day against a
#: population of 6,034 distinct un-sized photos, so it DRAINS in ~10 days and
#: then returns `no_work` forever, costing one indexed query per fire. It is on
#: `background` rather than `heavy` because it holds no DB work of consequence:
#: the only statement per URL is a narrow indexed UPDATE.
#:
#: 🔵 live/035 RE-DERIVATION (against its own base, 2026-09-02): 109 → 110,
#: explicit 64 → 65, fall-through still 45. One beat added, naming `background`
#: explicitly: `backfill-thin-event-charts` (nightly 08:40 UTC, `limit=60`) —
#: the event-chart completeness sweep. It belongs to the 600-960s backfill
#: family the routing block keeps OFF `heavy`, for the same reason
#: `kalshi_cliff_drain` is: a multi-minute network sweep that would fill both
#: heavy slots and delay the hourly calibration warmer. Cost: ~1.9s selection +
#: up to 60 events × 2-3 upstream calls, ONCE a night, in the quiet window after
#: the morning sentinels.
#:
#: 🔴 RE-DERIVATION AT THE REBASE (live/040, 2026-09-02): INT-158's collision
#: repeated exactly. LAT-P193 and live/035 EACH moved this constant 109 → 110
#: for a DIFFERENT beat (`backfill-image-dimensions` and
#: `backfill-thin-event-charts`), each correct against its own base, and 110 is
#: the one number that is wrong on the merged tree — both beats are present.
#: Note the shape of the trap: the two branches also made the SAME edit to
#: `test_typeahead_beat_budget.py` (64→65, 109→110), so git auto-merged the
#: assertion without a conflict and the guard would have gone red pointing at
#: the constant rather than at the merge. The census below was RUN over the
#: assembled `beat_schedule` on the REBASED tree and its printed value —
#: `explicit 66 implicit 45 total 111` — is what stands here. It was not
#: obtained by adding 1 + 1 (#1910). Both lanes' cost declarations above remain
#: accurate as written; live/039's `backfill_thirty_day_charts` is deliberately
#: NOT on the beat schedule and correctly moves nothing here.
#:
#: 🔴 lane1/057 STEP 0 (2026-09-02): 110 -> 111. `sync-tennis-from-espn`,
#: `crontab(minute="*/10")`, explicitly routed here. Two ESPN scoreboard fetches
#: and one indexed query bounded to the tournament buckets on today's board; no
#: DB work of consequence, which is why `background` rather than `heavy`.
#:
#: 🔴 RE-DERIVATION AT THE MERGE (live/047 → master, 2026-09-03): INT-158's
#: collision for the THIRD time. live/035 and lane1/057 EACH moved this constant
#: 110 → 111 for a DIFFERENT beat (`backfill-thin-event-charts` and
#: `sync-tennis-from-espn`), each correct against its own base, and 111 is the
#: one number that is wrong on the merged tree — both beats are present. The
#: trap's usual second half repeated too: both branches made the SAME edit to
#: `test_typeahead_beat_budget.py` (65→66, 110→111), so git auto-merged the
#: assertion without a conflict while the constant conflicted loudly. The census
#: below was RUN over the assembled `beat_schedule` on the MERGED tree and its
#: printed value — `explicit 67 implicit 45 total 112` — is what stands here. It
#: was not obtained by adding 1 + 1 (#1910). Both lanes' cost declarations above
#: remain accurate as written.
#:
#: 🔴 RE-DERIVED at CAL-P998 / D47 (2026-09-04, #2771): 112 → **113**, explicit
#: 67 → **68**. This lane added `sweep-kalshi-resolution-window`
#: (`crontab(minute=20, hour=4)`, the nightly Kalshi resolution-date sweep) with
#: an EXPLICIT `options={"queue": "background"}`. RE-DERIVED by running the
#: census in `test_the_background_queue_carries_105_beats_and_45_are_fall_through`
#: over the assembled `beat_schedule` and printing all three numbers — it printed
#: `explicit 68 implicit 45 total 113` — never by adding one to 112 (#1910). The
#: fall-through half is UNMOVED at **45**: the new beat names its queue rather
#: than defaulting into it, the benign direction the guard reserves.
#:
#: 🔴 THIS COUNT WAS FOUND BY CERT-863, not by this lane, and that is worth
#: recording: the beat was added without re-deriving here, and the census guard
#: is what caught it — on CI backend shard 1, as `68 != 67`, which is exactly the
#: job this constant exists to do.
#:
#: COST, declared: ONE fire a night. The batch is bounded at
#: `SWEEP_BATCH_LIMIT = 500` venue reads at concurrency 6; the two attended
#: production runs of the same code path on 2026-09-03 covered 500 rows in well
#: under two minutes each, so ~120 s once per 24 h = **~0.14 % of one slot-day**,
#: the smallest occupant added to this queue in the numbered history above.
#: `background` rather than `heavy` because the work is network-bound against
#: Kalshi and issues at most 500 single-row UPDATEs — it does not compete for the
#: two `heavy` slots the calibration lane holds, and starving the hourly
#: `/calibration` warmer to save 0.14 % of a background slot-day is the wrong
#: trade. Not `realtime` for the obvious reason: nothing on a page waits for it.
#:
#: 🔴 RE-DERIVATION AT THE REBASE (authority/009 → master, 2026-09-04): **INT-158's
#: collision for the FOURTH time, and the first where both halves are on record
#: above.** CAL-P998 and authority/009 EACH moved this constant 112 → 113 for a
#: DIFFERENT beat — `sweep-kalshi-resolution-window` and
#: `stamp-nfl-statpal-fixtures-hourly` — each correct against its own base, and
#: **113 is the one number that is wrong on the composed tree**, because both
#: beats exist there. The two are not in tension: both name `background`
#: explicitly, neither touches the fall-through half, and their costs are
#: additive and tiny. They simply both counted from 112.
#:
#: The trap's usual second half repeated for the fourth time too, and it is worth
#: naming because it is what makes this class survive review: the CONSTANT
#: conflicted loudly while `test_typeahead_beat_budget.py`'s assertion — edited to
#: the same `67 → 68` / `112 → 113` on both sides — is the half git would happily
#: auto-merge if the two edits ever land byte-identical. The guard and the thing
#: it guards fail in opposite directions.
#:
#: The census below was RUN over the assembled `beat_schedule` on the REBASED
#: tree and printed `explicit 69 implicit 45 total 114`. That is what stands
#: here. It was not obtained by adding 1 + 1 (#1910), and the run is quoted in
#: the rebase's commit message. Both lanes' cost declarations above remain
#: accurate as written.
#:
#: authority/009's beat, for the record: `stamp-nfl-statpal-fixtures-hourly`,
#: `crontab(minute=23)`, explicitly routed here. Cost, declared rather than
#: assumed: TWO HTTP reads (StatPal `season-schedule` — the whole season in one
#: call, 374 games measured — and `livescores`) plus ONE indexed candidate query
#: bounded to a window of one hour either side of the outermost kickoff StatPal
#: served. It does not walk the events table and its cost does not grow with the
#: season. `background` rather than `heavy` because there is no multi-minute
#: compute here, and rather than `realtime` because NOTHING READS THE STAMP YET —
#: it is identity written dark under D50, and a beat with no reader has no claim
#: on the live queue.
#:
#: 🔴 live/059's beat, carried here by live/061's SPLIT of the chart work off its
#: migration-bearing tennis base (2026-09-04): `fill-futures-chart-series`,
#: `crontab(minute=13)`, `limit=12`, explicitly routed to `background`.
#:
#: ITS COST, declared here because this is where costs are declared. One indexed
#: query over tier-1 open Kalshi/Polymarket winner fields resolving inside 30
#: days (107 rows, measured 2026-09-04, against 1,113 unfiltered), one Redis
#: `ZMSCORE`, then at most 12 markets × ~34 paced HTTP reads to Polymarket's CLOB
#: and Kalshi's candlestick endpoint. NO DB WRITES AT ALL — the result is a Redis
#: cache, deliberately not `futures_odds_snapshots`, whose 38 readers include the
#: calibration build. `background` rather than `heavy` for the same reason
#: `sync-tennis-from-espn` is: the wall is network latency, not database work,
#: and it holds no connection while it waits.
#:
#: 🔴 RE-DERIVATION AT THE SPLIT (live/059 chart work → current master, 2026-09-04):
#: **INT-158's collision for the FIFTH time.** live/059 counted 112 → 113 against
#: its own base; master had meanwhile reached 114 via CAL-P998 and authority/009.
#: 113 is the number that is wrong on the composed tree, because all three beats
#: exist there. The census below was RUN over the assembled `beat_schedule` on the
#: SPLIT tree and printed `explicit 70 implicit 45 total 115`. That is what stands
#: here. It was not obtained by adding 1 to 114 (#1910), and the run is quoted in
#: the split commit's message. The fall-through half is UNMOVED at **45** — the
#: chart beat names its queue rather than defaulting into it, the benign
#: direction this guard reserves. All prior lanes' cost declarations above remain
#: accurate as written.
#: 🔴 RE-DERIVED at authority/015 (2026-09-04, #2867 / D50 step 3): **115 → 117,
#: explicit 70 → 72.** Two beats, one per sport, both explicitly routed here:
#: `stamp-nba-statpal-fixtures-hourly` at `crontab(minute=17)` and
#: `stamp-nhl-statpal-fixtures-hourly` at `crontab(minute=19)`. RE-DERIVED by
#: RUNNING the census in `test_typeahead_beat_budget.py` over the assembled
#: `beat_schedule`, which printed `explicit 72 implicit 45 total 117` — not by
#: adding 2 to 115 (#1910), which would have been right only by luck. The
#: fall-through half is UNMOVED at **45**: both beats name their queue rather
#: than defaulting into it, the benign direction this guard reserves.
#:
#: THEIR COST, declared here because this is where costs are declared. Per pass,
#: per sport: TWO HTTP reads (StatPal `season-schedule` — the whole season in one
#: call, 1206 NBA and 1404 NHL games measured 2026-09-04 — and `livescores`,
#: which is legitimately empty until the seasons open 9/19 and 10/3), plus ONE
#: indexed candidate query bounded to one hour either side of the outermost start
#: StatPal served. Measured against production the same day, that query returns
#: **41 NBA rows and 32 NHL rows**; it does not walk the events table and its cost
#: does not grow with the season.
#:
#: `background` rather than `heavy` because there is no multi-minute compute here,
#: and rather than `realtime` for the same reason as the NFL stamper above:
#: NOTHING READS THE STAMP YET. It is identity written dark under D50, and a beat
#: with no reader has no claim on the live queue.
#:
#: The two minutes were chosen by running the minute census over the assembled
#: schedule (CERT-418's lesson), not by reading the file: `:17` and `:19` each
#: carry zero other crontab fires, sit outside the settlement sweep's `:31`–`:47`
#: window, and share a minute with neither each other nor the NFL stamper at
#: `:23` — so no two StatPal readers ever run together.
#:
#: 🔴 RE-DERIVED at authority/017 (2026-09-04, #2867 / D50 step 5): **117 → 118,
#: explicit 72 → 73.** One beat, explicitly routed here:
#: `stamp-mlb-statpal-fixtures-hourly` at `crontab(minute=21)`. RE-DERIVED by
#: RUNNING the census in `test_typeahead_beat_budget.py` over the assembled
#: `beat_schedule`, which printed `explicit 73 implicit 45 total 118` — not by
#: adding 1 to 117 (#1910). The fall-through half is UNMOVED at **45**: the beat
#: names its queue rather than defaulting into it, the benign direction this
#: guard reserves.
#:
#: **And this guard caught the omission, which is the reserved red working.** The
#: beat was pushed without the re-derivation and CI backend shard 2 went red on
#: `73 != 72`. The lane's focused local run (D40) had missed it because this file
#: is named after `typeahead` and the `-k` band was named after the feature — the
#: census lives nowhere near the words a StatPal change would think to select.
#:
#: ITS COST, declared here because this is where costs are declared. Per pass:
#: TWO HTTP reads (StatPal `season-schedule` and `livescores`) plus ONE indexed
#: candidate query bounded to one hour either side of the outermost start StatPal
#: served. Two things make MLB's cost different from its two siblings' and both
#: make it SMALLER: its `season-schedule` is a rolling ~17-day window rather than
#: a whole season (227 games measured 2026-09-04, against NBA's 1206 and NHL's
#: 1404), so the read and the candidate window are both bounded by a fortnight.
#: Against production the same day the candidate query returns **252 rows**.
#:
#: MLB is, however, the first of the four whose season is IN PROGRESS, so it is
#: the first for which the `livescores` read returns anything (16 rows) rather
#: than a legitimate empty. That is one more parsed payload per pass, not one
#: more request.
#:
#: `background` rather than `heavy` because there is no multi-minute compute, and
#: rather than `realtime` for the same reason as the three stampers above:
#: NOTHING READS THE STAMP YET. Identity written dark under D50, and a beat with
#: no reader has no claim on the live queue.
#:
#: `:21` was chosen by RUNNING the minute census over the assembled schedule
#: (CERT-418's lesson), not by reading the file: of 154 beat entries it carries
#: zero other crontab fires, sits outside the settlement sweep's `:31`–`:47`, is
#: 19 minutes after `sync-statpal-schedules-mlb` at `:02`, and is two minutes
#: clear of the NHL stamper at `:19` and the NFL one at `:23` — so the four
#: StatPal readers sit at `:17`/`:19`/`:21`/`:23` and no two ever run together.
#:
#: 🔴 RE-DERIVED at #3811 (2026-09-07): 118 → **119**, explicit 73 → **74**,
#: fall-through UNMOVED at 45 — the benign direction. Obtained by RUNNING the
#: census in `test_the_background_queue_carries_105_beats_and_45_are_fall_through`
#: over the assembled `beat_schedule`, which printed `explicit 74 implicit 45
#: total 119`, never by adding one to 118 (#1910).
#:
#: The beat is `tennis-twin-sweep` (`crontab(minute="27,57")`, EXPLICIT
#: `options={"queue": "background"}`), which feeds the #2693 twin fold — the
#: `provenance:duplicate-of:` tag it reads had no scheduled writer at all, so a
#: twin that formed at 03:03Z reached a US Open semi-final page untagged and
#: marketless 92 minutes later.
#:
#: ITS COST, declared here because this is where costs are declared. Per pass:
#: ONE paged indexed read of the ±(10/5)-day tennis window — **1,546 rows
#: measured on production 2026-09-07** — then a pure in-memory plan (998 blocks,
#: no I/O), then ZERO writes in the steady state. Measured at the same moment:
#: 158 pairs found, all 158 already labelled, so the first scheduled run writes
#: nothing. A write pass is one INSERT and one UPDATE per new twin, single-row
#: and idempotent in the database, and new twins arrive at single digits a day.
#: No third-party call, no LLM, no unbounded scan. `background` rather than
#: `heavy` because there is no multi-minute compute — the whole pass is one
#: query and a dictionary — and rather than `realtime` because a 30-minute
#: cadence is the point of it, not a latency requirement.
#:
#: `:27/:57` was chosen by RUNNING the per-minute census over the assembled
#: schedule (CERT-418's lesson), not by reading the file. The first draft was
#: `:08/:38` and `test_settlement_sweep_beat`'s G8 guard rejected it — `:38`
#: falls inside the settlement sweep's `10:31+13m` window, taking it to 18
#: background fires against a ceiling of 17. `:27` and `:57` are the ONLY
#: 30-minute pair carrying zero other crontab fires; they clear that window,
#: clear `reconcile-unanchored-events` at `:18/:48`, and sit three minutes ahead
#: of the `:00` (36 fires) and `:30` (29 fires) pile-ups instead of immediately
#: before them, which is what separates them from the equally-empty `:29/:59`.
#:
#: 🔴 RE-DERIVED at lane1b/053 (2026-09-07, #2927 Phase 2): **119 → 120,
#: explicit 74 → 75.** One beat, explicitly routed here:
#: `assemble-containers-hourly` at `crontab(minute=47)`, the event-container
#: assembly pass. RE-DERIVED by RUNNING the census in
#: `test_typeahead_beat_budget.py` over the assembled `beat_schedule`, which
#: printed `explicit 75 implicit 45 total 120` — not by adding 1 to 119 (#1910).
#: The fall-through half is UNMOVED at **45**: the beat names its queue rather
#: than defaulting into it, the benign direction this guard reserves.
#:
#: 🔴 **AND THIS ENTRY WAS 119 UNTIL THE REBASE, WHICH IS INT-158'S COLLISION
#: FOR THE FIFTH TIME AND THE MOST DANGEROUS SHAPE OF IT YET.** The `#3811`
#: block immediately above and this one were written against the same base and
#: each measured its own beat honestly: `tennis-twin-sweep` made it 119, and
#: `assemble-containers-hourly` made it 119. Both were right about their own
#: branch and 119 is the one number wrong on the composed tree, which is 120.
#:
#: What makes this instance worth reading rather than just counting: **the two
#: prose blocks conflicted and the CONSTANT DID NOT.** `git merge` flagged only
#: the docstrings, because both sides had written the identical
#: `BACKGROUND_BEAT_COUNT = 119` and a textual merge cannot see that two
#: authors meant different 119s. `merge-tree` exit 0 would have called the tree
#: clean. It was integrator/243 running the census on the composed tree — not
#: reading it — that produced `assert 75 == 74` and bounced it.
#:
#: The rule that follows is stronger than "re-derive when you add a beat": **a
#: REBASE of a branch that adds a beat re-derives too, because the number can
#: auto-merge into a value that is false of the tree it now lives in.** The
#: earlier `authority/009` note below records the same trap one level down, on
#: the assertion rather than the constant. Both halves can go quiet at once.
#:
#: **And the guard caught the original omission too, exactly as the MLB
#: stamper's note above predicts.** The beat first shipped without any
#: re-derivation; the lane's focused local run (D40) selected on `receipt or
#: container` and this file matches neither word, so it went red only in CI
#: backend shard 1 on `74 != 73`. That is now three times in four days that the
#: census was missed by a `-k` band named after the feature. The lesson is on
#: the band, not the guard: a change that adds — or rebases — a `beat_schedule`
#: entry runs THIS file, whatever it is about.
#:
#: ITS COST, declared here because this is where costs are declared — and
#: **updated at the rebase, because the sentence that used to be here is now
#: false.** It read "for as long as #2927 Phase 1's migration is unapplied —
#: which is TODAY, and is the case Alex is still deciding", and described a
#: pass whose whole cost was FOUR `to_regclass` catalogue lookups and a
#: `skipped` terminal. **Phase 1 is applied.** Alex ruled D76 = A, CERT-2199
#: `4eff82a6` merged, and the four tables are live on production
#: (`alembic_version = containers_phase1`, `market_match_receipts.container_id`
#: present as a nullable `bigint` with 0 non-null of 63,504 rows). So the free
#: arm is history and the first scheduled `:47` after this deploys does real
#: work. That is the ship, not a regression — but a cost note a reader trusts
#: must not describe an arm that can no longer be taken.
#:
#: The real per-pass cost, from here on: per declared edition, ONE indexed read
#: per declared venue id (the US Open edition declares 6), each bounded to the
#: edition's own date window, plus the edge writes for whatever those ids
#: gather. There is no scan over `futures_markets` and no LLM call. NO HTTP AT
#: ALL — the assembly pass reads ids we already hold and never asks a venue.
#: The `to_regclass` guard stays in the code and is not dead: it is what makes
#: the pass `skipped` rather than crashing on a database whose migration has
#: not run, which is every review app and every fresh local checkout.
#:
#: `background` rather than `heavy` because there is no multi-minute compute,
#: and rather than `realtime` because NOTHING READS THE OUTPUT YET:
#: `/api/containers/{slug}` is behind `CONTAINERS_READ_ENABLED` and the hub
#: still renders from the register. A producer with no reader has no claim on
#: the live queue — the same reason the four StatPal stampers above sit here.
#:
#: `:47` was chosen by RUNNING the minute census over the assembled schedule
#: (CERT-418's lesson), not by reading the file, and the census was RE-RUN at
#: the rebase rather than carried forward: of **161** beat entries (157 before
#: master took `tennis-twin-sweep` and three siblings) `:47` still carries ZERO
#: other crontab fires — the only fire there is this beat's own. The new
#: neighbour sits at `:27/:57` and does not reach it. It is the last minute of the settlement sweep's
#: `:31`–`:47` band, whose only other occupant is `settlement-capture-sweep-
#: nightly` at `:31`; it is clear of the two 15-and-17-entry pile-ups at `:45`
#: and `:40`, and one minute after `precompute-discover-candidate-base` at
#: `:46`.
#:
#: 🔴 RE-DERIVED at authority/066 (2026-09-08, #3366 / D50): **120 → 121,
#: explicit 75 → 76.** One beat, explicitly routed here:
#: `stamp-soccer-statpal-fixtures-hourly` at `crontab(minute=6)`, the fifth
#: StatPal stamper. RE-DERIVED by RUNNING the census in
#: `test_typeahead_beat_budget.py` over the assembled `beat_schedule`, which
#: printed `explicit 76 implicit 45 total 121` — not by adding 1 to 120 (#1910).
#: The fall-through half is UNMOVED at **45**: the beat names its queue rather
#: than defaulting into it, the benign direction this guard reserves.
#:
#: Cost: four HTTP reads per pass rather than the siblings' two — three
#: `matches/daily` boards plus the live one — a bounded candidate query across
#: the `soccer%` sport-key prefix, and writes bounded by the fixtures not
#: already anchored. The first pass wrote 116; steady state is the daily
#: arrivals, because a row already stamped is `already_linked` and writes
#: nothing. `background` rather than `heavy` (no multi-minute compute) and
#: rather than `realtime` for the reason the four stampers above give: NOTHING
#: READS THE ANCHOR YET. A producer with no reader has no claim on the live
#: queue.
#:
#: `:06` by the minute census RUN over the assembled schedule (CERT-418), with
#: one correction worth carrying: **the census must EXPAND `*/N`.** Read as
#: literals `:06` looks empty; expanded it carries
#: `precompute-discover-candidate-base` at `*/2`, which is inside every window
#: in the hour by construction. And because this pass's soft limit is 300s
#: rather than the siblings' 240s, the unit scored was the six-minute WINDOW,
#: not the minute: `:06`–`:11` carries no StatPal reader of any kind and is
#: clear of the settlement sweep's `:31`–`:47`. It is not the lowest-load
#: window outright — `:24` is, at 11 — and `:24` is excluded because
#: `link-tennis-statpal-fixtures-10min` fires in it.
#: 🔴 RE-DERIVED at latency/271 (2026-09-08, #3322 / LAT-P271): **121 → 122,
#: explicit 76 → 77.** One beat, explicitly routed here: `refresh-oscars-previews`
#: at `crontab(minute=7)`. RE-DERIVED by RUNNING the census over the assembled
#: `beat_schedule`, which printed `explicit 77 implicit 45 total 122` — not by
#: adding 1 to 121 (#1910). The fall-through half is UNMOVED at **45**: the beat
#: names its queue, the benign direction this guard reserves.
#:
#: Cost: one Oscars aggregation query an hour, and six small-model calls when
#: there is anything to preview — the beat self-gates on DATA, so if the markets
#: go away it costs the query alone and no OpenAI call. It is here rather than on
#: the request path because that is where it was: `GET /api/oscars` measured
#: **10.83s** cold on production, six synchronous LLM calls parking the event loop
#: for every other request on the same worker process (#3322).
#:
#: `crontab`, NOT an interval, and that was the settlement-sweep guard's ruling
#: rather than a preference: an interval beat slower than 180s is not a continuous
#: floor and has to be visible to the co-fire census as a crontab entry. Scheduling
#: it as `3600.0` put it in `BACKGROUND_INTERVAL_FLOOR` and turned that guard red
#: in CI, correctly. `:07` by the minute census RUN over the assembled schedule: it
#: is one of 14 minutes carrying ZERO background crontab beats, it is clear of the
#: settlement sweep's `:31`+13m window, and it is outside the `:28`–`:47`
#: accuracy-page rebuild window.
#:
#: ⚠️ **MERGE HAZARD, and it is INT-158's collision shape (see the `#3811` block
#: above).** Any other lane adding a background beat this week writes the
#: IDENTICAL `BACKGROUND_BEAT_COUNT = 122` line, and `git merge` sees no conflict
#: because the two sides' text agrees — while the composed tree is 123. The prose
#: blocks conflict; the constant does not. **Re-run the census on the composed
#: tree after any rebase and before any merge**, and do not trust a clean merge.
#: 🔴 RE-DERIVED at discover/043g (2026-09-11, #4920): 120 → **121**, explicit
#: **77 → 78**, fall-through UNMOVED at 43. RUN over the assembled schedule on
#: this tree, not incremented — the census printed
#: `explicit 78 implicit 43 total 121`.
#:
#: The beat is `warm-tag-counts`, `*/12` on `background`, EXPLICITLY routed. It
#: measures what each Browse category actually renders so `/categories` can stop
#: advertising 4,995 tennis markets for a page that draws 11 — all 28 visible
#: tiles over-promised on production 2026-09-11, worst 784x.
#:
#: ITS COST, declared here because this is where costs are declared: ~28
#: category measurements at 0.9–1.2 s each (measured on production), so **~30 s
#: of wall per pass against a 720 s period** — ~4 % of one of the two
#: `--concurrency=2` slots, and it is not a resident. It holds no slot between
#: passes, it issues no external HTTP (it reads our own pipeline through
#: `get_feed`), and it is bounded twice: `PER_CATEGORY_TIMEOUT_SECONDS=25` on
#: the one uninterrupted op and `PASS_BUDGET_SECONDS=240` on the pass, so its
#: worst case is bounded well under its own period rather than by the task
#: limit. A pass that cannot finish is superseded exactly by the next one — it
#: re-measures the same categories through the same route.
#:
#: The `*/12` is DERIVED, not chosen: `tag_counts_cache.FRESH_TTL_SECONDS //
#: (MISSED_DELIVERY_ALLOWANCE + 1)`, so four consecutive lost deliveries still
#: cannot uncover a reader, and a queue editing that TTL moves this beat with
#: it. 12 divides 60, so `*/12` fires evenly at :00 :12 :24 :36 :48 rather than
#: the uneven `:00 :07 … :00` shape an arbitrary period produces.
#:
#: ⚠️ THE MERGE HAZARD ABOVE APPLIES TO THIS LINE. Any other lane adding a
#: background beat this week writes the IDENTICAL `BACKGROUND_BEAT_COUNT = 121`
#: and `git merge` sees no conflict while the composed tree is 122. Re-run the
#: census on the composed tree before merging this.
#:
#: 🔴 RE-DERIVED at live/176 (2026-09-12, #5612): 121 → **122**, explicit
#: **78 → 79**, fall-through UNMOVED at 43. RUN over the assembled schedule on
#: this tree, not incremented — the census printed
#: `explicit 79 implicit 43 total 122`. The fall-through half is unmoved in the
#: benign direction: the new beat names `background` explicitly rather than
#: defaulting into it.
#:
#: The beat is `backfill-kalshi-pregame-openings`, `crontab(minute=20,
#: hour="2,8,14,20")` on `background`, EXPLICITLY routed. It is the third mode
#: of `backfill_kalshi_history` and it exists because a prop we first saw
#: mid-game has no pregame price in any column we hold, so the event page's
#: "opened at" renders blank or quotes an in-play number. It asks Kalshi for
#: the candle window ENDING at first pitch and writes that window's last
#: candle.
#:
#: ITS COST, declared here because this is where costs are declared: one
#: candlesticks call per OUTCOME — the batch endpoint does not apply, because
#: the pregame window is per-event and these outcomes span many events — at
#: `limit=200` per pass with a deliberate `asyncio.sleep(0.05)` between calls.
#: That is a floor of ~10 s of sleep plus ~200 round trips, so **~60–90 s of
#: wall against a 21,600 s period** — well under 1 % of one of the two
#: `--concurrency=2` slots, and it is not a resident. It holds no slot between
#: passes. It issues no Odds API quota (Kalshi is a separate, unmetered budget).
#: A pass that cannot finish is superseded exactly by the next one: the
#: candidate query is re-run each pass and is sorted oldest-first inside the
#: retention floor, so partial progress is banked and the expiring edge is
#: reached before it crosses Kalshi's candlestick cliff rather than after.
#:
#: The `:20` is by the minute census RUN over the assembled schedule, not
#: chosen: `minute=20` at hours `2,8,14,20` carried zero background crontab
#: beats, and it is clear of the `:15`/`:10` entries already at those hours and
#: outside the `:28`–`:47` accuracy-page rebuild window.
#:
#: ⚠️ THE MERGE HAZARD APPLIES TO THIS LINE TOO. Any other lane adding a
#: background beat this week writes the IDENTICAL `BACKGROUND_BEAT_COUNT = 122`
#: and `git merge` sees no conflict while the composed tree is 123. Re-run the
#: census on the composed tree before merging this.
#:
#: 🔴 RE-DERIVED at lane1/402 (2026-09-17, #5821): 123 → **124**, explicit
#: 80 → **81**, fall-through UNMOVED at 43. One beat added,
#: `polymarket-container-twin-sweep` (`crontab(minute=27)`) with an EXPLICIT
#: `options={"queue": "background"}` — the Polymarket-container arm of the
#: #2693 duplicate fold, the repair CERT-2793 required. On 2026-09-17 it had
#: 180 split families holding 1,544 markets off the page they belong to.
#:
#: RE-DERIVED by running the census over the assembled `beat_schedule`, which
#: printed `explicit 81 implicit 43 total 124`, never by adding one to 123
#: (#1910). The benign direction again: the fall-through half — the half this
#: guard exists to watch — is untouched.
#:
#: Cost shape, declared because this file is where `background` gets argued
#: about: ONE fire an hour, not two. Each pass is one bounded read of 11,391
#: market rows over 1,845 events (measured ±45d, 2026-09-17) and, once the
#: legacy backlog is drained, zero writes forever — the forward fix
#: `_polymarket_container_sibling_event_id` stops the population refilling, so
#: this converges on `no_work` rather than running hot. `:27` collides with
#: `tennis-twin-sweep` (`:27/:57`) on the hour, which is why this one is
#: HOURLY rather than half-hourly and why the third sweep,
#: `soccer-ghost-twin-sweep`, sits at `:9/:49`: at most two of the three ever
#: want the queue's two slots in the same minute. `:27` is also clear of the
#: `:15` accuracy-page rebuild start.
#:
#: ⚠️ The merge hazard applies to THIS line: another lane adding a background
#: beat this week writes the identical `BACKGROUND_BEAT_COUNT = 124` against a
#: base of 123 while this branch writes 124, and the composed tree is 125 with
#: no textual conflict. Re-run the census after any rebase.
#:
#: 🔴 RE-DERIVED at authority/865 (2026-09-20, #7501): 124 → **125**, explicit
#: 81 → **82**, fall-through UNMOVED at 43. One beat added,
#: `backfill-team-slugs` (`crontab(minute="5,25,45")`) with an EXPLICIT
#: `options: {"queue": "background"}`, which is why the explicit half is the
#: one that moved. Counted by RUNNING the census in this file's own test
#: against the assembled schedule on the composed tree, not by adding one to
#: the line above.
#:
#: Cost shape, declared because this file is where `background` gets argued
#: about: THREE fires an hour, each one indexed `SELECT … WHERE slug IS NULL
#: ORDER BY id DESC LIMIT 500` plus up to 500 single-row UPDATEs inside their
#: own savepoints. It is a DRAINING beat, not a standing one: 4,004 rows on
#: 2026-09-20, ~1,500/hour, so it converges inside three hours to one empty
#: indexed read per fire and stays there for as long as `upsert_team` keeps
#: minting pageless clubs (a handful a day). `:05/:25/:45` is not a rounding —
#: those minutes sit outside the settlement sweep's `10:31`+13m window, so
#: `SWEEP_WINDOW_COFIRE_CEILING` is untouched, and crontab rather than an
#: interval because `BACKGROUND_INTERVAL_FLOOR` rules that a background
#: interval beat slower than 180 s is a co-fire, not a floor.
#:
#: ⚠️ The merge hazard applies to THIS line in turn: another lane adding a
#: background beat this week writes the identical `BACKGROUND_BEAT_COUNT = 125`
#: against a base of 124, and the composed tree is 126 with no textual
#: conflict. Re-run the census after any rebase.
#:
#: 🔴 THAT HAZARD THEN FIRED, and the record is worth more than the number:
#: this block and the one above were written the same morning against the same
#: base of 124, each honestly saying 124 → 125. They collided ONLY because both
#: lanes happened to write a paragraph in the same place. The assignment line
#: itself was textually common to both sides and sat OUTSIDE the conflict
#: markers, so a tidier pair of diffs would have merged silently at 125 on a
#: tree whose true count is 126. The comment block is not decoration here — it
#: is the only thing that made the collision visible.
#:
#: 🔴 RE-DERIVED at live/455, RE-DERIVED AGAIN after the rebase at live/458
#: (2026-09-20, #7260): against the new base of 125 this is 125 → **126**,
#: explicit 82 → **83**, fall-through UNMOVED at 43. One beat added,
#: `revive-retired-future-starts` at `crontab(minute="0,10,20,30,45,55")` — the
#: arm that gives back a #5532-retired row whose start has since moved into the
#: future, so 135 upcoming games (the NHL's opening week among them) stop being
#: absent from the site. RE-DERIVED by RUNNING the census over the assembled
#: `beat_schedule` on the REBASED tree, which printed
#: `explicit 83 implicit 43 total 126` — not by adding 1 to 125, and not by
#: copying the number the desk measured in its own scratch tree (#1910). The
#: fall-through half is unmoved because the beat names its queue in
#: `task_routes` rather than defaulting into it, which is the benign direction
#: this guard reserves.
#:
#: ITS COST, declared here because this is where costs are declared: when the
#: backlog is drained — which it is, permanently, a few hours after this ships —
#: a pass is ONE `to_regclass` catalogue lookup plus ONE indexed recall that
#: returns zero rows, and then it returns. No HTTP, no LLM, no scan. While the
#: backlog drains it also runs, per candidate and capped at 25 a pass, one
#: bounded `events` read narrowed in SQL to the ±30h window AND the name
#: containment (measured: the window alone would return up to 940 rows for a
#: `soccer_other` candidate, which is why the containment is in the WHERE clause
#: and not only in Python). A revived row leaves the population for good, so the
#: cost is a one-off drain and then near-nothing.
#:
#: WHY THESE MINUTES rather than `*/10`: `settlement-capture-sweep-nightly`
#: fires 10:31 and holds a background slot for `SWEEP_DEADLINE_S`, so minutes
#: 31-44 are protected and a plain `*/10` put a fire at `:40`, taking the
#: sweep's measured co-fire count from 18 to 19 against a ceiling declared
#: "re-derive, do not increment". This beat has no reason to want `:40`, so it
#: dodges the window instead and the ceiling is left untouched at 18.
#:
#: ⚠️ The merge hazard applies to THIS line in turn — and having now fired
#: once, it is a measured risk rather than a theoretical one: another lane
#: adding a background beat this week writes the identical
#: `BACKGROUND_BEAT_COUNT = 126` against a base of 125 while this branch writes
#: 126, and the composed tree is 127. Re-run the census after any rebase; a
#: clean merge is NOT evidence the number survived it.
#:
#: 🔴 RE-DERIVED at calibration/2678 (2026-09-21, #7665): 126 → **127**, explicit
#: 83 → **84**, fall-through UNMOVED at **43**.
#: `repair-openings-from-first-snapshot` (`crontab(minute=48, hour="4,10,16,22")`)
#: names `background` explicitly, which is the benign direction this guard
#: reserves. RE-DERIVED by RUNNING the census over the assembled `beat_schedule`,
#: which printed `explicit 84 implicit 43 total 127`, never by adding one to 126
#: (#1910).
#:
#: Cost shape, declared because this file is where `background` gets argued
#: about. Four fires a day against a 480 s self-imposed wall inside a 720 s soft
#: limit, so the WORST case is 4 × 480 s = ~2.2 % of a slot-day. Each batch is
#: one bounded keyset read of 50,000 outcome ids and one UPDATE restricted to
#: exactly those ids — the cursor makes the work per run a function of the scan
#: size and not of the 3.4 M-row `opening_probability IS NULL` population, which
#: is the whole reason this is a beat and not a hoist (#5128 warns that hoisting
#: Phase 0c into the un-guarded prologue charges its cost to the phases the gates
#: protect). It converges: every promoted row leaves the population permanently,
#: and once the walk wraps, later runs re-examine a population that only the
#: history backfills can refill.
#:
#: WHY `background` AND NOT `heavy`: the ship is "Phase 0c-repair actually runs".
#: `bainluck-heavy` converges to master on its own cadence (notice 48), so
#: routing this there would swap a budget gate for a deployment lag and starve
#: the same clause a second way.
#:
#: WHY `:48` rather than a minute a sibling already holds: `backfill_winners`
#: fires `:45 @ 3,9,15,21` against an 840 s wall and is done by ~:59 of the
#: previous hour; `recover-datagolf-participation` fires `:30` in THESE hours
#: against a 660 s hard limit and is done by :41; the `:40-:58` integrity beats
#: are in hours 5,11,17,23. No exact-minute beat in the schedule fires at `:48`,
#: and the only every-N beats that reach it are the `*/2` realtime poller. The
#: background worker has two slots, and a long co-scheduled beat is how three of
#: this beat's four siblings starved before it (gotcha #12/#39).
#:
#: ⚠️ The merge hazard applies to THIS line in turn: another lane adding a
#: background beat writes the identical `BACKGROUND_BEAT_COUNT = 127` against a
#: base of 126 while this branch writes 127, and the composed tree is 128 with no
#: textual conflict. Re-run the census AFTER the rebase, not before it.
#:
#: 🔴 RE-DERIVED at discover/430 (2026-09-23, #4485): 127 → **128**, explicit
#: 84 → **85**, fall-through UNMOVED at **43**. `refresh-espn-combat-cards`
#: (`crontab(minute=5, hour="*/6")`) names `background` explicitly, which is the
#: benign direction this guard reserves. RE-DERIVED by RUNNING the census over
#: the assembled `beat_schedule`, which printed `explicit 85 implicit 43 total
#: 128`, never by adding one to 127 (#1910).
#:
#: Cost shape, declared because this file is where `background` gets argued
#: about. FOUR FIRES A DAY, and each one is a single ~26 KB HTTP GET of ESPN's
#: MMA board plus a parse of at most a few dozen cards and one Redis `SETEX` —
#: no database read, no write, no row scan. Measured end-to-end against the live
#: venue at 14 cards: well under a second. It is the cheapest beat on this queue
#: by some distance, and the 120 s soft limit exists only so a dark venue comes
#: back as this task's own "published nothing" verdict rather than as a kill.
#:
#: WHY THE CADENCE IS SLOW ON PURPOSE. The consumer is a NAME, not a price. A
#: card is announced once and keeps its name, and the stored listing lives 7
#: days — an order of magnitude longer than the period — so what this must
#: survive is a run of missed deliveries, not a stale value. Polling faster
#: would buy nothing a reader could see.
#:
#: WHY `background` AND NOT `heavy`: nothing here is heavy, and the serve path
#: that reads the published listing is the main app's. Routing it to heavy would
#: put a deployment lag (notice 48) in front of a beat that costs one HTTP GET.
#:
#: 🔴 RE-DERIVED at lane1/664 (2026-09-25, #8422): 128 → **129**, explicit
#: 85 → **86**, fall-through UNMOVED at **43**. `odds-api-reissued-twin-sweep`
#: (`crontab(minute="51")`) names `background` explicitly — the benign
#: direction. RE-DERIVED by RUNNING the census over the assembled
#: `beat_schedule`, which printed `explicit 86 implicit 43 total 129`, never by
#: adding one to 128 (#1910). Cost shape: one bounded read of ~800 rows an hour
#: (measured 799 on 2026-09-25) and, only when a same-pair block exists, one
#: free `/events` GET per affected sport; writes are a handful of tags a week.
#: ⚠️ The merge hazard applies: another lane adding a background beat writes
#: the IDENTICAL `= 129`. Re-run the census on the composed tree.
#:
#: 🔴 RE-DERIVED at lane1 (2026-09-25, #8547): 128 → **129**, explicit
#: 85 → **86**, fall-through UNMOVED at **43**. `mlb-reschedule-ghost-sweep`
#: (`crontab(minute="52")`) names `background` explicitly, the benign direction.
#: RE-DERIVED by RUNNING the census over the assembled `beat_schedule` after the
#: rebase onto `2ae5c500ad`, which printed `explicit 86 implicit 43 total 129`,
#: never by adding one to 128 (#1910). CI shard 2 caught the missed pin on the
#: first head (`f4a26eb9d9`) — this branch's band was the #8547 suite plus
#: `test_tasks_wiring.py`, not `grep -rl beat_schedule tests/`.
#:
#: Cost shape: HOURLY, and each fire is one bounded window read of MLB rows
#: (the module's lookback/lookahead) plus a label write only on a proven ghost,
#: under the soccer sweep's 300 s soft limit. `:52` is an unused minute clear of
#: the settlement sweep's `:31-:44` window. WHY `background` AND NOT `heavy`: the
#: ship is "the ghost stops being listed" on the main app; heavy would add a
#: deployment lag (notice 48) in front of a sweep its sibling runs here.
#:
#: ⚠️ #8511 (#8422) also adds a background beat against this base. Whichever
#: lands second writes the identical `129` and the composed tree is 130 with no
#: textual conflict. Re-run the census AFTER the rebase.
#:
#: 🔴 RE-DERIVED at lane1/818 (2026-09-25, #7993): 128 → **129**, explicit
#: 85 → **86**, fall-through UNMOVED at **43**. `odds-api-remint-sweep`
#: (`crontab(minute=13)`) names `background` explicitly. RE-DERIVED by RUNNING
#: the census over the assembled `beat_schedule`, which printed `explicit 86
#: implicit 43 total 129`, never by adding one to 128 (#1910).
#:
#: Cost shape: ONE FIRE AN HOUR. One indexed read of upcoming combat rows that
#: carry an Odds API id (156 rows on 2026-09-25), a pure in-memory plan, and a
#: provider `/events` GET only for sports holding a same-pair group (0–2 a run,
#: no quota). Writes happen only when the provider has re-minted a bout: 15 on
#: the first run, then usually 0.
#:
#: ⚠️ The merge hazard applies to this line too: re-run the census on the
#: composed tree after any rebase.
#:
#: 🔴 COMPOSED RE-DERIVATION (lane1, 2026-09-25, #8578 + #8660 on `a4cdc15c61`):
#: the three blocks above each printed `129` against a master that carried
#: none of the others, so NONE is the composed number. #8511 (#8422) was already
#: live at 129; this composition adds `mlb-reschedule-ghost-sweep` (:52) and
#: `odds-api-remint-sweep` (:13), both naming `background`. The census RUN over
#: the composed `beat_schedule` printed `explicit 88 implicit 43 total 131`.
#:
#: 🔴 RE-DERIVED at authority/1284 (2026-09-27, #8981): 131 → 132, explicit
#: 88 → 89, fall-through UNMOVED at 43. One beat added,
#: `mark-espn-start-placeholders-hourly` (`crontab(minute=29)`, the only
#: zero-fire minute outside the settlement sweep's :31–:47 window), naming
#: `background` explicitly. Cost: one bounded candidate query plus at most 40
#: ESPN board reads (8 on 2026-09-27, all NCAAF/NFL), no quota. The census RUN
#: over the assembled `beat_schedule` printed `explicit 89 implicit 43 total 132`.
#:
#: 🔴 RE-DERIVED at calibration (2026-09-27, #8905): 132 → 131, explicit
#: 89 → 88, fall-through UNMOVED at 43. `precompute-bookmaker-calibration` LEAVES
#: this queue for `heavy`: every main-app release SIGTERMs `worker-background`
#: and killed all three ~332 s writer runs after the durable survivor shipped.
#: Background sheds ~66 min/day. The census RUN over the tree rebased onto
#: `d5749e5772` printed `explicit 88 implicit 43 total 131`.
#:
#: 🔴 RE-DERIVED at lane1 (2026-09-27, #9187): 131 → 132, explicit 88 → 89,
#: fall-through UNMOVED at 43. `nhl-adjacent-day-ghost-sweep`
#: (`crontab(minute="56")`) names `background` explicitly. Cost: HOURLY, one
#: bounded window read of NHL rows (74 on 2026-09-27) plus one ESPN board read
#: per ET day in the window (11, no quota), a label write only on a proven
#: phantom. The census RUN over the assembled `beat_schedule` printed
#: `explicit 89 implicit 43 total 132`.
#:
#: 🔴 RE-DERIVED at lane1 (2026-09-28, #9216): 132 → 133, explicit 89 → 90,
#: fall-through UNMOVED at 43. `create-certain-postseason-games-hourly`
#: (`crontab(minute=11)`) names `background` explicitly. Cost: HOURLY, at most
#: 12 ESPN board reads (next 3 dated boards × MLB/NBA/WNBA/NHL playoffs, no
#: quota), a write only for a series-certain game. The census RUN over the
#: assembled `beat_schedule` rebased onto `35e6fda727` printed
#: `explicit 90 implicit 43 total 133`.
#:
#: 🔴 RE-DERIVED at lane1b (2026-09-30, #5184): 133 → 140, explicit 90 → 98,
#: fall-through 43 → 42. `sync-rosters-daily` (one all-sports run, default-queue
#: fall-through) is replaced by eight per-sport `sync-rosters-<sport>` beats at
#: 10:00/:05/:20/:25/:45/:50/:55/:57 UTC, each naming `background` explicitly and
#: clear of the settlement sweep's 10:31–10:44 window. Cost: DAILY, the same
#: ~536 ESPN roster reads (no quota) the single run attempted — ~9 min of the
#: slot in total, where the old run held it 270 s and then rolled everything
#: back. The census RUN over the tree branched from `5c3ba39503` printed
#: `explicit 98 implicit 42 total 140`.
#:
#: 🔴 RE-DERIVED at latency (2026-10-02, #9982): 140 → 141, explicit 98 → 99,
#: fall-through UNMOVED at 42. `warm-container-hubs` (every 60 s) names
#: `background` explicitly. Cost: a skip-path fire is one discovery read plus one
#: Redis GET per published hub (at most 4); a build (~4.5 s for NFL Week 4) runs
#: only for a hub with no entry for its current revision or under 150 s of
#: servable life — about every 2.5-3 min per idle hub, ~0 with readers present.
#: The census RUN over the tree branched from `c2126222ff` printed
#: `explicit 99 implicit 42 total 141`.
#:
#: 🔴 RE-DERIVED at latency (2026-10-02, #9982 after-check): 141 → 140, explicit
#: 99 → 98, fall-through UNMOVED at 42. `warm-container-hubs` LEFT this queue for
#: `realtime`: `background` held its 60 s beat to a ~4-minute hole in production
#: (08:49:37 → 08:53:46Z), past an idle hub's 300 s life. Its cost moves with it
#: and is declared at the beat entry. The census RUN over the tree branched from
#: `0a348dffd5` printed `explicit 98 implicit 42 total 140`.
#:
#: 🔴 RE-DERIVED at latency/1724 (2026-10-02, #3481): 140 → 138, explicit
#: UNMOVED at 98, fall-through 42 → 40. `turbo-collapse-futures` and
#: `turbo-collapse-odds` were RETIRED — both default-queue fall-through, both
#: measured writing 0 rows per 5,000-partition pass. Cost removed, not added: up to
#: ~35 min of one background slot each, four times a day. The census RUN over the
#: tree branched from `81f8b97dba` printed `explicit 98 implicit 40 total 138`.
#: Re-derived on root #9935 atomic composition 05bf6059d0 (2026-10-04):
#: explicit 99, fall-through 40, total 139, from the assembled schedule.
#: assemble-theme-collections-hourly explicitly names background at minute59.
#: Cost: one dispatch/hour; flag-off exits before DB/Redis writes. When enabled,
#: one bounded theme pass has a200s budget /240s soft limit; publication remains
#: separate. This count describes scheduled arrivals, not active theme work.
#: 🔴 RE-DERIVED at live (2026-10-16, #11152): 139 → 140, explicit 99 → 100,
#: fall-through UNMOVED at 40. `unplayed-series-game-sweep`
#: (`crontab(minute="54")`) names `background` explicitly. Cost: hourly, one
#: indexed MLB window read; ESPN boards (11 reads, no quota) only when the
#: window holds an unanchored, unscored row. The census RUN over the tree
#: branched from `8c641f6f48` printed `explicit 100 implicit 40 total 140`.
#: 🔴 RE-DERIVED at speed (2026-11-05, #12108): 140 → 141, explicit 100 → 101,
#: fall-through UNMOVED at 40. `probability-publication-coverage`
#: (`crontab(minute=37, hour="*/6")`) names `background` explicitly. Cost: four
#: fires a day, inert (one env read) while PROBABILITY_PUBLICATION_RECORDING is
#: off; on, one indexed EXISTS per event started in the last 24 h with a line,
#: one `pg_total_relation_size`, one Redis GET+SET — no table scan. ⚠️ #12100
#: also writes 141 against the same base of 140: whichever merges second
#: re-runs the census (142), never adds one. The census RUN over the tree
#: branched from `b65d0573bf` printed `explicit 101 implicit 40 total 141`.
#: 🔴 RE-DERIVED at speed (2026-11-05, #12095, merged after #12108): 141 → 142,
#: explicit 101 → 102, fall-through UNMOVED at 40. `snapshot-ranking-slate-daily`
#: (`crontab(minute=15, hour=15)`) names `background` explicitly. Cost: one fire
#: a night, inert (one env read) while `RANKING_SNAPSHOTS` is off; on, one
#: anonymous Discover deck read (usually a cache hit), the futures scoring pass
#: #142's 2:05 AM snapshot already runs, one primary-key market read and one
#: insert. The census RUN over the tree merged with `80b7a1605c` printed
#: `explicit 102 implicit 40 total 142`.
#: 🔴 RE-DERIVED at speed (2026-11-06, #12042 L-1): 142 → 141, explicit 102 →
#: 101, fall-through UNMOVED at 40. `precompute-discover-candidate-base` left
#: `background` for its own `discover_base` lane, which `worker-background`
#: serves FIRST (`--queues=discover_base,background`, `queue_order_strategy=
#: priority`). The same worker still runs it, so the slot count is unchanged.
#: What changes is the order: the base no longer waits behind the warmers.
#: The census RUN over the tree branched from `9247e7f5ca` printed
#: `explicit 101 implicit 40 total 141`.
#: 🔴 RE-DERIVED at speed (2026-11-06, B-5 over L-1): 141 → 142, explicit
#: 101 → 102, fall-through UNMOVED at 40. `update-max-movement-heavy`
#: (`crontab(minute=20)`) names `background` explicitly; it is the :20 run of
#: `update_max_movement`, taken out of `update-max-movement`, so arrivals on the
#: queue are unchanged (six an hour). W-1 #12222 writes against an older base:
#: whichever merges after another re-runs the census, never adds one. The census
#: RUN over the tree merged with `7cf2c6561a` printed `explicit 102 implicit 40 total 142`.
#: 🔴 RE-DERIVED at speed (2026-11-06, W-1 over L-1 + B-5): 142 → 143, explicit 102 → 103,
#: fall-through UNMOVED at 40. `warm-typeahead-gold-set`
#: (`crontab(hour=7, minute=5)`) names `background` explicitly. Cost: one fire a
#: day, one typeahead pass over the Flow Sentinel's 32 gold-set terms (~the
#: old 40-term pass, ~20 s) — against W-1 taking the every-15 s pass from 40
#: terms to 8. The census RUN over the tree merged with `8e7a2135ff` (L-1 and
#: B-5 both on master) printed `explicit 103 implicit 40 total 143`.
#: 🔴 RE-DERIVED at speed (2026-11-06, C-1 over L-1 + B-5 + W-1): 143 → 141,
#: explicit 103 → 102, fall-through 40 → 39. Two beats retired: B-7's
#: `check-tier1-coverage` (hourly, default queue; its only output was one log
#: line) and B-12's `backfill-kalshi-price-history` (the `resolved_zero` mode,
#: explicit `background`; no watermark, so it cannot drain, and
#: `kalshi-cliff-drain` covers its cohort hourly). The census RUN over the tree
#: merged with `ce54f96e3c` (W-1 on master) printed `explicit 102 implicit 39
#: total 141`.
#: 🔴 RE-DERIVED at Builder E (2026-11-07, #12231 over C-1): 141 → 142, explicit
#: 102 → 103, fall-through UNMOVED at 39. `grouping-sentinel-weekly`
#: (`crontab(minute=0, hour=16, day_of_week=4)`) names `background` explicitly.
#: Fable's answer on #12231 said 144 against a base of 143; C-1 retired two beats
#: before this landed, so the census was re-run, not offset. Cost: one fire a
#: week. It pages the 59,249 open markets by primary key (12 pages of 5,000
#: rows, ~4–5 s each, measured 2026-11-07), reads the graph twice, evaluates the 18
#: round-up definitions live (each bounded at 60 s, all at 600 s), then one
#: GitHub read and one comment, one Redis ZADD NX and one claim key. It holds a
#: background slot for minutes once a week, inside an 840 s soft limit. The
#: census RUN over the tree rebased onto `f3798ba3b0` (C-1 on master) printed
#: `explicit 103 implicit 39 total 142`.
#: 🔴 RE-DERIVED at speed (2026-11-08, #4437 Decide 89-A): 142 → 143, explicit
#: 103 → 104, fall-through UNMOVED at 39. `refresh-open-futures-outcomes`
#: (`crontab(minute="2-59/5")`) names `background` explicitly. Cost: twelve fires
#: an hour, each ~5 s of database time (one 1/12 slice of open markets' outcomes,
#: ~22 k rows in 2.4 s measured 2026-11-08; a delta by primary-key range; one
#: anti-join over the ~262 k-row copy), about 60 s of a slot an hour. Its
#: lateness is safe by construction: readers stop using the copy 15 minutes
#: after its last pass. The census RUN over the tree branched from `dfb64a5dd5`
#: printed `explicit 104 implicit 39 total 143`.
#: #11935, 2026-11-08. The assembled configuration on the owned branch based
#: on 46851401d3 reads explicit 105, implicit 39, total 144. The hourly
#: refresh-awards-occasions fire names background. Disabled ceremony definitions
#: return before Redis or database access. Enabled passes have a 90-second source
#: budget, a 1 MiB evidence limit, the existing bounded durable read/CAS writer
#: and a Redis publication. Model cost is $0. Task soft/hard limits are 120/150 s.
#: 🔴 RE-DERIVED at Atlas (2026-11-08, #12372): 143 → 142, explicit UNMOVED at
#: 104, fall-through 39 → 38. `generate-discover-comparison-candidates` (a
#: default-queue fall-through beat) was taken off its timer per #12372 / #12221
#: Part 1 §2. The census RUN over the tree rebased onto `ec6b8b3f04` printed
#: `explicit 104 implicit 38 total 142`.
#: #11935 composed with master `a68d05abe1`: the assembled configuration reads
#: explicit 105, implicit 38, total 143. The ceremony refresh remains explicit
#: background and #12372's retired comparison timer remains absent.
#: 🔴 RE-DERIVED at speed (2026-11-12, #12042): 143 → 150, explicit 105 → 112,
#: fall-through UNMOVED at 38. The seven sections of the hourly category
#: precompute, which ran inside the one :25 task, are now their own entries
#: (`precompute-category-section-*`, :26–:30, :32, :33), each naming
#: `background`. Cost: the SAME seven section builds an hour as before (a whole
#: run measured 298.4 s on Nov 12, 9:26 AM PT; the five non-grid sections 49.5 s
#: on Aug 29), now seven fires instead of one, so other background work can run
#: between sections; the :25 fire becomes a report write of milliseconds. The
#: worker was killed (R15) with the one-task form in flight at 2:28, 5:26 and
#: 7:27 AM PT Nov 12. The census RUN over the tree branched from `62522482aa`
#: printed `explicit 112 implicit 38 total 150`.
#: 🔴 RE-DERIVED at speed (2026-11-15, ruling 179-A): 150 → 148, explicit
#: 112 → 110, fall-through UNMOVED at 38. Alex switched off the two old push
#: jobs: `daily-challenge-push` (14:00 UTC daily) and `big-move-alerts` (every
#: 30 min), both named `background`. Their tasks stay registered. Cost: 49 fewer
#: background fires a day. The census RUN over the tree branched from
#: `c9f17454d0` printed `explicit 110 implicit 38 total 148`.
#: 🔴 RE-DERIVED at speed (2026-11-17, #12824): 148 → 149, explicit 110 → 111,
#: fall-through UNMOVED at 38. `refresh-espn-predictor` names `background` at
#: :01/:16/:34/:49, minutes no other background crontab uses (daily ones
#: included). Cost per fire: one ESPN board read per (league, Eastern day)
#: holding a candidate plus one predictor read per matched game, no DB session
#: held across the reads, then one small JSONB write per game; soft limit 300 s
#: and a single-flight lease, so a run never laps the next. Composed with 179-A
#: (#12767): the census RUN over the tree merged with `2e276ac262` printed
#: `explicit 111 implicit 38 total 149`.
#: 🔴 RE-DERIVED at builder-e (2026-11-19, #13102, Ruling 276: B): 149 → 150,
#: explicit 111 → 112, fall-through UNMOVED at 38. `discover-fun-scout-nightly`
#: names `background` once daily at 09:00 UTC (1:00 AM PT, off-peak), on the
#: same `bainluck` worker where `ANTHROPIC_API_KEY_SCOUT` and `grouping_sentinel`
#: live; gated OFF by default behind `DISCOVER_FUN_SCOUT_ENABLED`. Cost: 1 fire
#: per day (0.04/hr), no-op while disabled. Census over assembled `beat_schedule`
#: prints `explicit 112 implicit 38 total 150`.
#: 🔴 RE-DERIVED at speed (2026-11-20, #13241): 150 → 151, explicit 112 → 113,
#: fall-through UNMOVED at 38. `sync-espn-standings-records`
#: (`crontab(minute=23, hour="*/2")`) names `background` every 2 hours outside
#: the `:31-:44` settlement sweep window (2 tiny ESPN standings GETs +
#: existing-row `current_record` update, <0.5 s/fire, 12 fires/day). Census over
#: assembled `beat_schedule` prints `explicit 113 implicit 38 total 151`.
#: #13338 adds a daily onboarding membership refresh on background.
#: #13606 Part 1: `materialize-finished-event-charts`
#: (`crontab(minute="*/10")`) names `background` every 10 minutes (bounded 5-event
#: batch via `FINISHED_EVENT_HISTORY_BATCH_SIZE`, fast materialization for
#: finished-game durable charts). Explicit 114 -> 115, implicit 38, total 153.
#: #12619 / 443: A: `guess-daily-maintenance` (`crontab(minute=5, hour=8)`) names
#: `background` once daily to delete >30d `/guess` rows and pre-freeze the PT
#: daily pack (two DELETEs + <=20 indexed DB rows/day). Explicit 115 -> 116,
#: implicit 38, total 154.
#: 🔴 RE-DERIVED at atlas/12221-kit-container-pages (2026-11-27, #12221 / #13696):
#: 154 → 155, explicit 116 → 117, fall-through UNMOVED at 38.
#: `propose-uncovered-containers-nightly` (`crontab(minute=35, hour=9)`, daily
#: 09:35 UTC = 1:35 AM PT) names `options={"queue": "background"}` (1 fire/day,
#: bounded 2,500-market read into Redis-only preview deck). Census RUN over
#: assembled `beat_schedule` prints `explicit 117 implicit 38 total 155`.
#: 🔴 RE-DERIVED at builder-e/13102-scout-lane-and-loud-watchdog (2026-11-28,
#: #13102): 155 → 154, explicit 117 → 116, fall-through UNMOVED at 38.
#: `discover-fun-scout-nightly` (`crontab(minute=0, hour=9)`, daily 09:00 UTC
#: = 1:00 AM PT) moved off `background` FIFO onto its dedicated `scout_nightly`
#: priority lane (`discover_base,scout_nightly,background`); the 09:25 UTC
#: missing-report watchdog runs on `heavy`. Assembled census:
#: `explicit 116 implicit 38 total 154`.
#: 🔴 RE-DERIVED at speed/retention-collapse-watermark-14164 (2026-12-01,
#: Decision 68 / #14185): 154 -> 153, explicit UNMOVED at 116, fall-through
#: 38 -> 37 (`collapse-futures-snapshots-daily` removed until charts read
#: `valid_until`). Census over assembled `beat_schedule`:
#: `explicit 116 implicit 37 total 153`.
#: 🔴 RE-DERIVED at atlas/chart-cache-14002 (2026-12-02, #14002 Order #3):
#: 153 -> 154, explicit 116 -> 117, fall-through UNMOVED at 37
#: (`maintain-futures-chart-cache`, every 30 min on `background`, bounded
#: `<= 20` fills / `<= 150s` wall / `<= 120s` DB). Census over assembled
#: `beat_schedule`: `explicit 117 implicit 37 total 154`.
#: 🔴 RE-DERIVED at builder-e/12031-search-log-retention (2026-12-03, #12031):
#: 154 -> 155, explicit 117 -> 118, fall-through UNMOVED at 37
#: (`enforce-search-log-retention-daily`, `crontab(minute=35, hour=8)` on
#: `background`, 1 fire/day, behind `SEARCH_LOG_RETENTION_ENABLED`, bounded to
#: `<= 14` days per pass). Census RUN over assembled `beat_schedule`:
#: `explicit 118 implicit 37 total 155`.
#: RE-DERIVED at builder-e/14482-guess-daily-writer-part1 (#14482, 574: A):
#: 155 -> 156, explicit 118 -> 119, fall-through UNMOVED at 37
#: (`write-guess-daily-cards`, daily 03:00 UTC = evening PT on `background`,
#: bounded `<= 4` LLM calls / `<= 24k` tokens / `<= $0.25` per night).
#: RE-DERIVED at builder-e/14564-return-forecast (#14564, 606: A):
#: 156 -> 158, explicit 119 -> 121, fall-through UNMOVED at 37
#: (`compute-guess-return-forecast` daily 03:15 UTC on `background`, bounded
#: `<= 1` LLM call / `$0.50` daily cap, skipped until `>= 20` settled outcomes;
#: `grade-guess-return-forecast` daily 15:15 UTC on `background`, pure SQL
#: grading + 60d retention prune). Census over assembled `beat_schedule`:
#: `explicit 121 implicit 37 total 158`.
#: RE-DERIVED at builder-e/11527-calibration-examples-speed-and-prewarm (#11527):
#: 158 -> 159, explicit 121 -> 122, fall-through UNMOVED at 37
#: (`prewarm-calibration-examples` hourly at `:03` on `background` — moved
#: clear of both `:15–:37` calibration rebuild and `:38–:58` heavy-sync window in `#14836`,
#: `soft_time_limit=150` / `time_limit=180` / `expires=1800`, 120s budget,
#: single-flight guarded, `skip_warm=True`). Census over assembled
#: `beat_schedule`: `explicit 122 implicit 37 total 159`.
#: RE-DERIVED at atlas/14919-guess-rodeo-bank (#14919, #14931):
#: 159 -> 160, explicit 122 -> 123, fall-through UNMOVED at 37
#: (`refresh-guess-rodeo-cards` `crontab(minute=20, hour="*/2")` on `background`,
#: `soft_time_limit=120` / `time_limit=180`, 90s loop wall budget, `<= 40` new
#: card LLM calls/run, `SoftTimeLimitExceeded` exits cleanly as `partial`).
#: Census over assembled `beat_schedule`: `explicit 123 implicit 37 total 160`.
#: RE-DERIVED at atlas/15080-bug-fixed-email (#15080):
#: 160 -> 161, explicit 123 -> 124, fall-through UNMOVED at 37
#: (`sync-resolved-bug-reports-and-notify` `crontab(minute="*/30")` on `background`,
#: bounded `<= 50` row scan and `<= 10` emails/run with `2026-12-08T00:00:00Z` cutoff).
#: RE-DERIVED at speed/684a-weekly-model-check (#15015, Decision 684: A item 6):
#: 161 -> 162, explicit 124 -> 125, fall-through UNMOVED at 37
#: (`check-strongest-model-updates-weekly` weekly Monday 15:15 UTC on `background`,
#: `soft_time_limit=120` / `time_limit=180`, 1 paginated `models.list()` + Postgres/GitHub dedup).
#: RE-DERIVED at speed/15228-bet-check-yes-pct (#15228, Decision 725: D):
#: 162 -> 163, explicit 125 -> 126, fall-through UNMOVED at 37
#: (`refresh-guess-bet-check-yes-pct` `crontab(minute="4,19,34,49")` on `background`,
#: single SUM/GROUP BY aggregate on `funnel_step_counters` + Redis write/delete).
#: RE-DERIVED at atlas/provider-account-deletion-15370 (#15370 Row 2):
#: 163 -> 164, explicit 126 -> 127, fall-through UNMOVED at 37
#: (`retry-provider-account-deletions` `crontab(minute="2,7,12,17,22,27,47,52,57")`
#: on `background`, bounded <= 25 pending-deletion rows per sweep).
#: RE-DERIVED at speed/14074-related-futures-prewarm (#14074):
#: 164 -> 165, explicit 127 -> 128, fall-through UNMOVED at 37
#: (`warm-related-futures` `crontab(minute="2,7,12,17,22,27,47,52,57")` on
#: `background`, 35s deadline / <= 20 events / <= 10s per event / single_flight).
#: RE-DERIVED at speed/call341-heavy-writer (#15676, Decision 794: A, Call 341 Item 5):
#: 165 -> 164, explicit 128 -> 127, fall-through UNMOVED at 37
#: (`write-guess-daily-cards`, daily 03:07 UTC, moved from `background` to `heavy`).
#: RE-DERIVED at speed/daily-night-before-guard (#15846, #15843 Fault 3):
#: 164 -> 165, explicit 127 -> 128, fall-through UNMOVED at 37
#: (`precheck-tomorrow-guess-daily`, daily 03:25 & 05:25 UTC = 7:25 & 9:25 PM PST on
#: `background`, read-only builder check of tomorrow's 22 market pages + Call 116 stock
#: fallback + one deduped `alert-intake` issue update).
#: Census over assembled `beat_schedule`: `explicit 128 implicit 37 total 165`.
#: RE-DERIVED at speed/860a-daily-ranking-scorer (#14083, Call 447):
#: 165 -> 166, explicit 128 -> 129, fall-through UNMOVED at 37
#: (`score-fun-night`, daily 08:20 UTC = 00:20 PST / 01:20 PDT on `background`,
#: read + 2 slate writes for the closed Pacific day).
#: Census over assembled `beat_schedule`: `explicit 129 implicit 37 total 166`.
#: RE-DERIVED at fable/history-and-results-jobs (#1912):
#: 166 -> 167, explicit 129 -> 130, fall-through UNMOVED at 37
#: (`clob-never-graded-forward`, 02:41, 08:41, 14:41 & 20:41 UTC on `background`,
#: at most 300 CLOB reads a run, two at a time, 840 s soft limit; it stops by
#: itself after its first 2,000 graded markets).
#: Census over assembled `beat_schedule`: `explicit 130 implicit 37 total 167`.
#: #16719 / 900 A: `warm-related-futures-hour-10` added on `background`
#: (hour 10 UTC outside 10:30–10:44 UTC, restoring the 22 sends dropped by hour-10 exclusion).
#: Census over assembled `beat_schedule`: `explicit 131 implicit 37 total 168`.
#: RE-DERIVED for `freshness_warmers` priority queue isolation (2026-12-25):
#: six short-cadence Search & Related-Markets warmer beats (`warm-typeahead`,
#: `warm-typeahead-gold-set`, `warm-search-head`, `flush-search-gin-pending-lists`,
#: `warm-related-futures`, `warm-related-futures-hour-10`) moved off `background`
#: to the `freshness_warmers` lane served ahead of `background` on
#: `worker-background`: explicit 131 -> 125, fall-through UNMOVED at 37,
#: total 168 -> 162.
#: RE-DERIVED for the Daily's AI bots (#15273): 162 -> 163
#: (`play-guess-bots`, 08:12, 10:12 & 13:12 UTC on `background`: at most three
#: LLM requests a day, mostly waiting on the network; the two later runs do
#: nothing once all three bots have played).
#: RE-DERIVED when they moved to `scout_nightly` (#15273): 163 -> 162. On
#: `background` the 08:12 run was still queued hours into the day.
#: RE-DERIVED when `precheck-tomorrow-guess-daily` followed them (#15273):
#: 162 -> 161. Its 03:25 & 05:25 UTC runs came about seven hours late.
BACKGROUND_BEAT_COUNT = 161
#: 🔴 RE-DERIVED at lane1/282 (2026-09-13, #5896): 122 → **123**, explicit
#: 79 → **80**, fall-through UNMOVED at 43. One beat added,
#: `soccer-ghost-twin-sweep` (`crontab(minute="9,49")`) with an EXPLICIT
#: `options={"queue": "background"}` — the soccer arm of the #2693 duplicate
#: fold, which on 2026-09-13 had ten rows advertising matches that had already
#: been played.
#:
#: RE-DERIVED by running the census over the assembled `beat_schedule`, which
#: printed `explicit 80 implicit 43 total 123`, never by adding one to 122
#: (#1910). The benign direction again: the fall-through half — the half this
#: guard exists to watch — is untouched.
#:
#: Cost shape, declared because this file is where `background` gets argued
#: about: two fires an hour, each one paged read of ~1,500 soccer rows and, on
#: the overwhelming majority of passes, zero writes (measured: ten pairs on one
#: evening, zero in the preceding thirty days). Its sibling
#: `tennis-twin-sweep` is the same shape at `:27/:57` and the two minutes are
#: disjoint, so the two never occupy the queue's two slots together.
#:
#: ⚠️ The merge hazard above applies to THIS line: another lane adding a
#: background beat this week writes the identical `BACKGROUND_BEAT_COUNT = 123`
#: against a base of 122 while this branch writes 123, and the composed tree is
#: 124 with no textual conflict. Re-run the census after any rebase.
#:
#: 🔴 RE-DERIVED at authority/083 (2026-09-09, #2907): 122 → **120**, explicit
#: UNMOVED at 77, fall-through **45 → 43**. And this is the FIRST entry in this
#: whole block that moves the number DOWN — every other re-derivation here adds a
#: beat. Two beats were RETIRED: `sync-statpal-rosters-daily` and
#: `sync-statpal-team-stats-weekly`, both default-queue fall-through, both asking
#: StatPal for paths the venue does not publish (`{sport}/teams`,
#: `{sport}/teams/{id}/roster`, `{sport}/teams/{id}/stats`). A third,
#: `sync-statpal-live-plays`, was retired in the same change and does NOT appear
#: in either half of this census — it named `realtime`, so it was never on this
#: queue. That asymmetry is why the number had to be RUN and not reasoned about:
#: three beats were deleted and the total fell by two.
#:
#: RE-DERIVED by running the census over the assembled `beat_schedule`, which
#: printed `explicit 77 implicit 43 total 120`, never by subtracting from 122
#: (#1910 cuts both ways — arithmetic is forbidden in the shrinking direction for
#: the same reason it is forbidden in the growing one).
#:
#: The direction is the benign one this guard reserves: the fall-through half —
#: the half the test exists to watch — got smaller, and nothing was moved onto
#: the default. The merge hazard flagged below still applies and is SHARPER here:
#: a lane adding a background beat this week writes `BACKGROUND_BEAT_COUNT = 123`
#: against a base of 122 while this branch writes 120, and the composed answer is
#: 121 — a number neither side's text contains. Re-run the census after any
#: rebase; a clean textual merge means nothing here.
#:
#: **UX-P139 re-derivation: 101 → 103, explicit 56 → 58, fall-through still 45.**
#: Two beats added, both naming `background` explicitly:
#: `refresh-registered-tournament-prices` (every 10 min, ~11 bounded Gamma calls
#: — the register's 336 reach markets are the whole bracket grid and the
#: scanning poll cannot reach them under Gamma's offset-2000 cap) and
#: `sync-tournament-results` (every 180 s, two ESPN scoreboard reads, so the hub
#: route never makes a third-party call inside a GET). Again the benign
#: direction: the fall-through half is untouched at 45, which is the half this
#: guard exists to watch. Re-derived by running the census over the merged
#: `beat_schedule`, not by adding two to the old number.
#:
#: 🔴 RE-DERIVED AGAIN at queue 419 (2026-08-26, #2077): 102 -> **103**, explicit
#: 57 -> **58**. This lane added `settlement-capture-sweep-nightly`
#: (`crontab(minute=31, hour=10)`) with an EXPLICIT
#: `options={"queue": "background"}`. RE-DERIVED by running the census over the
#: assembled `beat_schedule` and printing all three numbers, never by adding one
#: to the previous number (#1910).
#:
#: 🔴 THIS ONE IS ALSO THIS LANE'S OWN, SO IT IS DECLARED, and the cost shape is
#: the OPPOSITE of LAT-P090's above — that was a 20 s warmer, this is one fire a
#: night. Worst case is the task's own 780 s deadline once per 24 h = **~0.9 %
#: of one slot-day**; observed is ~420 s (both production runs covered 3,000
#: markets at concurrency 4 in ~7 minutes) = ~0.5 %. Against the 4,538-7,546 s/h
#: bracket below that is under a third of one percent on the mean estimate.
#:
#: The placement is argued rather than defaulted, because this file is the
#: reason `background` gets argued about: the alternative was `heavy`, and
#: `heavy` is where a multi-minute network sweep does the most damage — the
#: routing block in `app/tasks/__init__.py` keeps the whole 600-960 s backfill
#: family off it precisely because that class fills both heavy slots for
#: ten-minute stretches and delays the hourly calibration warmer. So this task
#: is DECLARED in `_HEAVY_KEEP_ON_BACKGROUND` alongside `kalshi_cliff_drain`,
#: which is the same shape (a resumable sweep over an EXPIRING population).
#: 10:31 UTC is likewise chosen, not defaulted — and this file is why the first
#: choice was wrong. :10 was picked by reading hour 10's DAILY beats (:00, :05)
#: and calling the rest clear; CERT-418 BLOCKed it, because `*/2`, `*/5` and two
#: `*/10` background beats fire at :10 and this queue has ~one effective slot.
#: The correction is enumerative, not editorial: :31 is one of 22 minutes in the
#: hour with zero other background crontab fires, and it has the lightest
#: 13-minute run window of them. The three pure-interval background beats
#: (10 s / 20 s / 180 s) fire during every minute and are unavoidable at any
#: placement; they are named, not filtered. Enforced by
#: `TestG8TheFireMinuteIsClearOnItsOwnQueue`.
#:
#: ✅ THE FALL-THROUGH HALF STILL DID NOT MOVE: **45**. The new beat named its
#: queue rather than defaulting into it — the benign direction again.
#: (Queue 419's own number, 103, was superseded at merge — see the merge
#: re-derivation above; the live constant is 105.)

#: Demand on `background` in slot-seconds per hour, EXCLUDING `warm_typeahead`
#: (which is self-gated by its run lock, so its 360 fires/h are not 360 passes).
#: Bracketed by the duration estimator, because a p95-weighted sum is an upper
#: bound and a mean-weighted sum is the lower one. **Both are reported and
#: neither is presented as the number** — the conclusion below survives the
#: whole bracket, which is the only reason it is safe to act on.
#:
#: 🔵 **UX-P139 added ~170 s/h to this, and these constants do NOT include it.**
#: They are a measured census, not a running total, and quietly incrementing a
#: measurement is how a number stops meaning what its name says. The addition,
#: stated so the next re-census starts from the right place:
#: `refresh_registered_tournament_prices` at 6 fires/h x ~15 s (11 batched Gamma
#: reads plus a bounded write) ~= 90 s/h, and `sync_tournament_results` at
#: 20 fires/h x ~4 s (two ESPN scoreboard reads) ~= 80 s/h. Against a two-slot
#: 7,200 s/h capacity that is **~2.4 %**, inside the gap between the mean and
#: p95 estimators and well inside the 90 %-busy census the docstring below says
#: to believe over the model. Neither beat is self-gated, so both are priced at
#: a full run — which is the direction that overstates.
BACKGROUND_DEMAND_EX_WARMER_MEAN_S_PER_H = 4538.0
BACKGROUND_DEMAND_EX_WARMER_P95_S_PER_H = 7546.0
UX_P139_ADDED_DEMAND_S_PER_H = 170.0

#: The warmer's own measured draw: 91 % of one slot, continuously.
WARMER_DEMAND_S_PER_H = 3276.0


def background_utilisation(
    *,
    concurrency: int = BACKGROUND_WORKER_CONCURRENCY,
    demand_s_per_h: float = BACKGROUND_DEMAND_EX_WARMER_P95_S_PER_H,
    include_warmer: bool = True,
) -> float:
    """Offered load / capacity on the `background` queue. >= 1.0 has NO steady state.

    ## Why this, and not "the warmer sits behind a long task"

    A FIFO-position story implies the wait is a fluctuation: sometimes the
    warmer is behind something long, sometimes it is not, and the p50 is fine
    because usually it is not. That story is consistent with the p50 (46.5 s)
    and it is what LAT-P075 wrote. It does not explain a 326 s max, and it
    quietly predicts that adding one slot fixes everything.

    The utilisation says something different. With the warmer included, offered
    load is **1.09x capacity on the mean estimator and 1.50x on the p95
    estimator**. A queue at rho >= 1 does not have a long tail; it has no steady
    state at all — the backlog grows until something sheds it, and on this queue
    the thing that sheds it is `expires` discarding warmer messages.

    🔴 **A DIRECT MEASUREMENT DISAGREES WITH THIS MODEL. Read this before
    quoting the numbers above.** A 26-sample occupancy census of the same queue
    (2026-08-20T04:07-04:36Z, pre-deploy, 50 slot-observations) measured **90 %
    of slot-observations busy** — five idle, both slots busy in 80 % of samples.
    **A queue truly at rho >= 1 shows ~100 % busy.** 90 % is near-saturation,
    not permanent deficit.

    So the model **overstates**, and the likely reason is structural: it prices
    every scheduled fire at a full run, while many background beats no-op or
    self-gate cheaply. `warm_typeahead` is corrected for that by hand; the other
    102 are not.

    **Believe the census.** It is a direct count of what happened; the model is a
    product of two estimates. The honest load is **~0.90 measured, with a model
    bracket of 1.09-1.50 known to run high** — a queue at or just under
    saturation, where ordinary co-tenant bursts produce multi-minute waits,
    rather than one in permanent deficit.

    The post-deploy period supports the census and not the model: with `expires`
    120 live the period reads p50 40.5-45.2 s and p95 74.9-82.4 s, which a queue
    genuinely at 1.5x capacity could not produce.

    The constants below are retained as the MODEL's output, not as the load.
    They remain the right input to a capacity decision — a lever should clear
    the UPPER bracket to be safe — but they must not be quoted as "the queue is
    50 % over capacity".

    ## What it says about adding a slot

    At `concurrency=3` the bracket is **0.72 .. 1.00** — it straddles 1.0. So
    LAT-P075's R4 ("period p95 < 90 s at concurrency 3") is **NOT SUPPORTED by
    this measurement**: on the upper estimator, three slots leave the queue
    exactly at capacity, which is still no steady state. At `concurrency=4` the
    bracket is 0.54 .. 0.75 and clears under both.

    This is reported as a refusal to predict, not as a prediction of failure.
    R4 may still hold — the mean estimator may be the right one. What cannot be
    said is that measurement supports it.
    """
    if concurrency <= 0:
        raise ValueError("concurrency must be positive")
    demand = float(demand_s_per_h)
    if include_warmer:
        demand += WARMER_DEMAND_S_PER_H
    return demand / (concurrency * 3600.0)
