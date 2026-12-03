"""How long Kalshi keeps a settled market's price history — measured, not assumed.

CAL-P008 (#683). Gotcha #35 has said "~2-3 months" since May; that range was never
dated, so nothing in the code could act on it. This module turns it into a measured
constant with a re-runnable probe (``scripts/probe_kalshi_retention.py``), so the
horizon is falsifiable rather than folklore.

MEASUREMENT (2026-08-07, live public Kalshi API, no auth):

    settled          age    GET /markets/{ticker}   GET /markets/trades
    ---------------------------------------------------------------------
    2026-03-01..24   ~140d  404 x16                 200, 0 trades  x16
    2026-04-12..29   ~105d  404 x4                  200, 0 trades  x4
    2026-05-10..13    ~86d  404 x3                  200, 0 trades  x3
    2026-05-25..27    ~74d  200 x3                  200, 100 trades x3
    2026-06-19..27    ~45d  200 x3                  200, 100 trades x3
    2026-07-08..22    ~20d  200 x4                  200, 100/11/0 trades

MEASUREMENT (2026-12-02, ``scripts/probe_kalshi_retention.py`` + public Kalshi API):

    endpoint / window                                age    result
    --------------------------------------------------------------------------------
    GET /historical/cutoff (market_settled_ts)       60.8d  2026-10-03T00:00:00Z
    /markets/{ticker} (KXMLBHRR-26SEP25..., SEP28)   66-68d 200 (0-5 trades)
    /markets/{ticker} + /markets/candlesticks        85.9d  404 x30 / 200 empty x30
    /historical/markets/{ticker}/candlesticks        85.9d  200 x30 (28 usable 0<p<1)
    /historical/markets/{ticker}/candlesticks        5.4yr  200 (back to 2021-07-15)

So Kalshi moves settled markets off the live ``/markets/*`` tier between ~61d
(``market_settled_ts``) and 86d, with ``68d`` as the oldest live survivor in the
4-series probe; ``/historical/markets/{ticker}/candlesticks`` retains settled
candles across all tested ages back to 2021-07.

So live-tier retention is at least 68 days (in the 4-series probe) and less than
86. Both bounds are kept below, because which one is correct depends on the
question being asked:

* **Skipping live-only work** must use the UPPER bound. Only refuse a live-tier fetch
  that is *provably* off the live tier; a row in the uncertain 68–86 day band is still
  tried (or routed via ``GET /historical/cutoff`` to ``/historical/*``). Fail-open:
  we would rather spend a wasted call than silently abandon a recoverable price.
* **Warning** must use the LOWER bound, so the alarm fires while there is still time
  to act rather than on the day the market leaves the live tier.

THE TRAP THIS ENCODES. ``GET /markets/trades`` answers **HTTP 200 with an empty
list** for a market that no longer exists on the live tier — it does not 404.
So "no trades came back" is not evidence about trading; it is not evidence about
anything. Only the market lookup (or ``/historical/*`` fallback) distinguishes
*moved/purged from live tier* from *genuinely never traded*.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

#: Oldest age (days) at which a settled market was still reachable on ``/markets/*``.
#:
#: **A SURVIVOR OBSERVATION, NOT A FLOOR.** Re-measurement on 2026-08-24 proved a
#: younger sibling can already leave live while this one is present, and
#: 2026-12-02 ``scripts/probe_kalshi_retention.py`` observed 68d (2026-09-25).
OBSERVED_PRESENT_MAX_AGE_DAYS = 68

#: Youngest age (days) at which a settled market had provably left live ``/markets/*``.
#: Re-confirmed 2026-12-02 (30/30 settled 2026-09-07 at 85.9d were 404 on
#: ``/markets/{ticker}``, 200 on ``/historical/markets/{ticker}/candlesticks``).
OBSERVED_PURGED_MIN_AGE_DAYS = 86

#: Measured age (days) of Kalshi's ``GET /historical/cutoff`` ``market_settled_ts``
#: boundary (``2026-10-03T00:00:00Z`` measured 2026-12-02 = 60.8d). Used ONLY as
#: a fallback when ``GET /historical/cutoff`` cannot be read live at run start.
OBSERVED_HISTORICAL_CUTOFF_AGE_DAYS = 61

#: Skip-work horizon for live-only rails. A settled market older than this has
#: provably left the live ``/markets/*`` tier; historical candles live at
#: ``/historical/markets/{ticker}/candlesticks``. Deliberately the UPPER bound.
PROVABLY_PURGED_AGE_DAYS = OBSERVED_PURGED_MIN_AGE_DAYS

#: Warning horizon. Past this age a market may leave the live tier at any time,
#: so the warning precedes the live departure.
#:
#: 2026-08-24: was ``OBSERVED_PRESENT_MAX_AGE_DAYS``, which the re-measurement
#: showed fires AFTER the first confirmed live departure — an alarm that rings
#: too late. Held equal to :data:`OBSERVED_PURGED_MIN_AGE_DAYS_ANY_SERIES` (47).
AT_RISK_AGE_DAYS = 47

#: Date the constants below were last measured via ``scripts/probe_kalshi_retention.py``.
#: Re-run the probe and update both bounds together; never widen one alone.
#:
#: 2026-08-07 measured the initial 4-series table; 2026-08-24 re-measured the
#: population (47d earliest live departure); 2026-12-02 re-ran
#: ``scripts/probe_kalshi_retention.py`` + ``/historical/cutoff`` + 30-ticker
#: 85.9d live-vs-archive probe + multi-year ``/historical/*`` horizon check.
MEASURED_ON = "2026-12-02"


# ---------------------------------------------------------------------------
# 2026-08-21 — A COUNTER-SPECIMEN, and why it gets its own constant
# ---------------------------------------------------------------------------
#
# C-WINNER-TRUTH-2 probed market ``KXITFMATCH-26JUN14FONSZA`` at age **68 days**
# and got ``event_found_markets_empty`` — the purge shape. That is INSIDE the
# 74-day bound above, which claims 74d was still fully retrievable.
#
# The two readings are not actually in conflict, and the difference matters:
# ``OBSERVED_PRESENT_MAX_AGE_DAYS`` was measured on four high-volume series
# (KXNBAPTS/KXNHL/KXMLBHRR/KXNASDAQ100U). The counter-specimen is a low-volume ITF
# tennis match. So retention is very likely **not uniform across series**, and 74
# is the bound for the series it was measured on, not for the population.
#
# The honest response is NOT to retune the measured constants — they record a real
# measurement over a stated population, and quietly moving 74 to 68 would destroy
# that record while making the new number look equally well-founded. Instead the
# planning horizon gets its own name, its own value, and its own evidence, so a
# reader can see that one is measured and the other is chosen.

#: Age (days) of the youngest market ever observed purged. Falsifies nothing about
#: the four-series measurement above; it bounds the POPULATION rather than a series.
#:
#: 2026-08-24: was 68, **falsified at 47** by C-KALSHI-RETENTION-1 (see below).
OBSERVED_PURGED_MIN_AGE_DAYS_ANY_SERIES = 47

#: Series the counter-specimen came from, so the next measurement knows where to look.
COUNTER_SPECIMEN = (
    "KXNBAPLAYOFFWINS-26BOS (purged at 47d, 2026-08-24; market 404 + event 200 "
    "markets:[] through the shipping two-channel classifier). Prior specimen: "
    "KXITFMATCH-26JUN14FONSZA (ITF tennis, purged at 68d, 2026-08-21)."
)

# 2026-09-10 (CAL-P1082/1083) — a THIRD data point, recorded rather than acted on.
# Probing the 35 winner-less Kalshi golf round-leader markets venue-side, every
# cohort ticker aged 70 days or older was already gone (``KXPGAR1LEAD-JODC26``,
# 2026-07-03, ``markets: []``) while 63 days was still present — 17 of 35 reachable.
# That sits between the 47d counter-specimen and the 74d survivor observation and
# CONTRADICTS NEITHER, which is the point: it is the third independent confirmation
# that ``OBSERVED_PRESENT_MAX_AGE_DAYS`` (74) describes the markets that happened to
# live, not a floor anything may plan against. **No constant moves on this.** A
# survivor observation cannot be raised or lowered by another survivor observation;
# only a purge measured on a POPULATION can move ``*_ANY_SERIES``, and 70d does not
# beat 47d. Golf is a new family for this table (the four measured series are not
# golf), so the next re-measure has a fourth sport to sample.


# ---------------------------------------------------------------------------
# 2026-08-24 — RETENTION IS NON-MONOTONIC, AND AGE PROVES NOTHING
# ---------------------------------------------------------------------------
#
# C-KALSHI-RETENTION-1 (BLOCK) re-measured the population and broke the shape this
# module was built on. The finding is not "the number was wrong by 21 days"; it is
# that **no single age threshold can describe the population at all**:
#
#   * A market-level purge is CONFIRMED at 47 days, through the shipping
#     two-channel classifier, not a bare 404 (market 404 + event 200/markets:[]).
#   * Retention is non-monotonic INSIDE one series. `KXATPGTOTAL` has a purged
#     54-day market while a 68-day sibling is still present with trades.
#     `KXMLBRFI` has a purged 66-day market and a present 64-day one.
#   * Therefore "the oldest market still present" is NOT a lower bound on
#     retention. It is a survivor observation. A younger sibling can already be
#     permanently gone.
#
# WHAT THAT DOES TO THE CONSTANTS ABOVE. ``OBSERVED_PRESENT_MAX_AGE_DAYS`` (74)
# survives only as a survivor observation and must never again drive warning or
# capture policy. The 86-day skip-work pair is untouched: every definitive read at
# 85-86d was purged, so refusing to spend a call there is still fail-open, and the
# evidence does not refute it.
#
# THE CLAUSE THAT REPLACES THE HORIZON:
#
#     **Age prioritizes work. It never proves availability.**
#
# Both directions of that sentence are load-bearing, and the second one is why
# lowering the number below is not sufficient on its own. The report says so
# explicitly: "the safe operational conclusion is not 'change 66 to 45 and trust
# the new number'." A planner that reads a past-horizon row as *unsalvageable*
# gets WORSE as this constant drops, because every additional row it writes off is
# a row the measurement just proved might still be there. So this constant moving
# to 45 is paired with the ordering fix in ``settlement_sweep_plan`` that makes
# "past the horizon" mean MAXIMUM URGENCY rather than "expired, sorts last".
# Neither half is safe alone.

#: Whether a single age can be used as a retention bound. It cannot. Kept as a
#: named constant rather than prose so a predicate can consume it (gotcha #35).
RETENTION_IS_MONOTONIC = False

#: **A work-prioritization anchor, NOT an availability guarantee.** Derived from the
#: 47-day confirmed purge with the same two-day margin the old 66 used, so the
#: derivation is auditable — but the margin is now the least interesting thing about
#: it. Because retention is non-monotonic, a row INSIDE this horizon may already be
#: gone and a row well outside it may still be fully retrievable.
#:
#: It answers exactly one question: "which rows should we spend the next call on
#: first". It answers NEITHER "is this row still there" NOR "is this row worth a
#: call" — the second belongs to :data:`PROVABLY_PURGED_AGE_DAYS` (86), which is the
#: only constant here permitted to STOP work.
CAPTURE_PLANNING_AGE_DAYS = OBSERVED_PURGED_MIN_AGE_DAYS_ANY_SERIES - 2


def capture_deadline_days(settled_at: datetime | None, now: datetime | None = None) -> float | None:
    """Days left to CAPTURE this settlement before planning says it is unsafe.

    Distinct from :func:`days_until_purge`, which answers whether a price is likely
    still fetchable. This answers whether we should have already fetched it. A
    negative value means the sweep is late, not that the market is gone — the fetch
    is still attempted, because :func:`is_provably_purged` (the 86-day upper bound)
    is what governs skipping.
    """
    age = _age_days(settled_at, now)
    return None if age is None else CAPTURE_PLANNING_AGE_DAYS - age


def _age_days(settled_at: datetime | None, now: datetime | None = None) -> float | None:
    """Age of a settlement in days, or None when it cannot be established."""
    if settled_at is None:
        return None
    now = now or datetime.now(timezone.utc)
    if settled_at.tzinfo is None:
        settled_at = settled_at.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return (now - settled_at).total_seconds() / 86400.0


def is_provably_purged(settled_at: datetime | None, now: datetime | None = None) -> bool:
    """True only when Kalshi is *known* to no longer hold this market's prices.

    Fail-open by design: an unknown settlement time returns False, so a row with no
    date is still attempted rather than written off. A row this returns True for can
    be skipped without losing anything — every probe at this age came back 404.
    """
    age = _age_days(settled_at, now)
    return age is not None and age >= PROVABLY_PURGED_AGE_DAYS


def days_until_purge(settled_at: datetime | None, now: datetime | None = None) -> float | None:
    """Days of recovery time left before the price is expected to vanish.

    Measured against the LOWER bound, so it reaches 0 while the data is very likely
    still there. Negative means the window has already closed. None when unknown.
    """
    age = _age_days(settled_at, now)
    return None if age is None else AT_RISK_AGE_DAYS - age


def is_at_risk(
    settled_at: datetime | None,
    now: datetime | None = None,
    within_days: float = 14.0,
) -> bool:
    """True when a still-recoverable price is close enough to expiry to be urgent.

    Already-purged rows are NOT at risk — nothing is left to lose. This is the
    early-warning predicate: the population it counts is exactly the population a
    stalled backfill is about to turn into permanent loss.
    """
    remaining = days_until_purge(settled_at, now)
    if remaining is None:
        return False
    return -(PROVABLY_PURGED_AGE_DAYS - AT_RISK_AGE_DAYS) < remaining <= within_days


def recovery_window_start(now: datetime | None = None) -> datetime:
    """Earliest settlement time still worth fetching (the skip-work boundary)."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now - timedelta(days=PROVABLY_PURGED_AGE_DAYS)
