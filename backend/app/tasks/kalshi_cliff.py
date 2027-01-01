"""The Kalshi cliff drain — fetch-now-or-never price history (#1586, queue 355).

What this is for
----------------
Kalshi keeps a settled market's price history for a measured 74–86 days and then
deletes it permanently (gotcha #35, ``app/utils/kalshi_retention.py``, measured
2026-08-07). Roughly **7,800 markets a week** cross that horizon. Measured
2026-08-14: 99,228 resolved Kalshi outcomes still sit inside the window, 15,293
of them in the at-risk 74–86 day band, and 76,644 are already past it and gone
for good.

Everything past the cliff is unrecoverable by any means. Everything inside it is
recoverable *today and not tomorrow*. That asymmetry is the entire design brief:
this rail is ordered by what expires soonest, and it is resumable so that no
run's work has to be redone.

Why a new rail rather than a bigger limit on the old one
--------------------------------------------------------
``_backfill_kalshi_price_history`` already selects oldest-first inside the
retention floor (CAL-P009 put the floor there). It cannot drain the cohort, for
three reasons that are properties of its shape rather than of its budget:

1. **It has no watermark.** Its predicate is "resolved outcomes with no
   snapshots", ordered oldest-first, ``LIMIT n``. An outcome the API has no
   history for stays in that predicate forever, so the next run re-selects the
   same head rows and re-fetches them. A cohort whose leading edge is mostly
   empty is a cohort the rail cannot page past — gotcha #41's shape one level
   down: the ordering is right and the sweep still never arrives.
2. **Its candlestick window is wrong for old markets.** The API call defaults to
   ``now-90d .. now``. For a market that settled 80 days ago, that window
   overlaps the market's life by about ten days and is otherwise empty — the
   fetch "succeeds", returns almost nothing, and the outcome is written off. The
   drain asks for the window around the market's OWN settlement instead.
3. **It cannot tell an empty answer from a dead one.** ``if not candles:
   api_empty += 1`` conflates "Kalshi purged this" with "this market genuinely
   had no trades" with "the request failed and the client swallowed it" — gotcha
   #53 exactly. Those three demand different responses and the counter that
   would tell them apart did not exist.

The addressing path
-------------------
Per-ticker, through ``KalshiAPIService`` (``https://api.elections.kalshi.com/
trade-api/v2``) — the path the retention probe validated at 200 for 61–68 day
markets. Note what this deliberately is NOT: the settled-events pagination
(``GET /events?status=settled&series_ticker=X``) is far shallower than the cliff
— KXNBAPTS reached back only 74 days — so markets near the edge are reachable
only from tickers we already hold in our own database. We hold them. That is the
whole opening.

A window's ad-hoc probe read all-404 against a different addressing path and
concluded the cohort was already purged; the control (live OPEN markets, which
404'd identically) disproved it. Hence the rule this module keeps: **a negative
result about upstream is only believable next to a positive control.**

Two passes, and why the drain alone was not enough (#1892, queue 359)
---------------------------------------------------------------------
The one-way watermark is the right shape for throughput and the wrong shape for
an expiring population, because the watermark and the floor move in the same
direction with the watermark in front. A row examined at 20 days old is never
looked at again and dies at 86 whether or not that one look was conclusive.
Measured 2026-08-17: **15,712** uncovered outcomes sit behind the main
watermark inside the window, matching this rail's own
``empty_present + empty_unprobed`` (15,792) to within 80 rows — i.e. the
residue is the entire population behind the cursor, and nothing revisits it.

So there is a second, smaller pass over the ``AT_RISK_AGE_DAYS``–``PROVABLY_PURGED_AGE_DAYS``
band on its own watermark, taken FIRST. It gives every outcome exactly one more look in its
final days. The band is a sliding window, so a cursor walking it in
resolution_date ASC order takes the closest-to-death first and can never
revisit — the rows only ever leave at the old end, behind the cursor.

Convergence, not liveness (#1892, #1586)
----------------------------------------
Both of this rail's cap defects read HEALTHY from every instrument that asked
whether the task was *moving*: runs incrementing, cursors distinct,
``fetch_errors`` zero, ``wraps`` advancing. Movement is not progress. So the
summary carries ``convergence`` (is ``remaining`` FALLING, over a ring of runs)
and ``saturation`` (``outcomes_seen == limit``, and for how many runs running),
and says both out loud in ``notes``. A rail pinned at its cap and a rail
comfortably keeping up are otherwise the same reading.

MEASURED RATES, 2026-08-17 (re-measure before trusting these)
--------------------------------------------------------------
Uncovered Kalshi resolved outcomes by age, from ``/api/admin/db-query``::

    5–10d  25,964 / 45,625 (57%)     45–50d    798 / 43,168 (1.8%)
   10–15d  32,663 / 51,115 (64%)     55–60d     43 / 37,220 (0.1%)
   15–20d  24,031 / 59,717 (40%)     65–70d      0 / 35,405
   20–25d  13,713 / 53,361 (26%)     74–86d      0   <- the AT-RISK band
   25–30d   4,548 / 48,860 (9.3%)

The at-risk band is EMPTY of uncovered outcomes, so the cliff is losing ~0/day
today and the 1,100/day framing is historical. The whole backlog is young
(0–30d) and the race that matters is against INFLOW, not against the cliff:
~5,200–6,500 uncovered outcomes/day arrive, against 400/run × ~17–20 runs/day
= 6,800–8,000/day of throughput. That margin is thin, and it gets thinner the
moment #1586's capture gap closes — which is the argument for the cap, not the
cliff clock.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.models.models import FuturesOddsSnapshot
from app.tasks.base import get_task_session
from app.utils.futures_chart_series import KALSHI_MAX_CANDLES_PER_REQUEST
from app.utils.kalshi_archive_history import (
    archive_candle_price,
    archive_settled_cutoff,
)
from app.utils.kalshi_retention import (
    AT_RISK_AGE_DAYS,
    OBSERVED_HISTORICAL_CUTOFF_AGE_DAYS,
    PROVABLY_PURGED_AGE_DAYS,
)

logger = logging.getLogger(__name__)

#: Redis key holding the resumable watermark + running totals.
STATE_KEY = "bainluck:kalshi:cliff_drain:state"
_STATE_TTL_S = 86400 * 30

#: Commit + checkpoint every N outcomes. Small enough that a SIGKILL costs at
#: most this many outcomes of re-work, large enough not to thrash Redis.
CHECKPOINT_EVERY = 25

#: Per-run ceiling on existence probes. Disambiguating an empty answer costs a
#: second API call, and on a run that is mostly empty that would double the
#: request count for a fact we only need a sample of. Unprobed empties are
#: reported as their own bucket — never folded into either explanation.
MAX_EXISTENCE_PROBES = 200

#: How much of a market's life to ask for, anchored on ITS settlement rather
#: than on now. Kalshi's candlestick endpoint is happy with a wide range.
LOOKBACK_DAYS = 120

#: Share of the per-run budget reserved for the AT-RISK live-tier pass
#: (``3 * limit // 4 = 1,200/hr = 28,800/day`` at the scheduled ``limit=1600``),
#: beating both ~3,240/day current edge inflow and historical 5,200–6,500/day
#: peaks while still leaving headroom for the main pass.
AT_RISK_BUDGET_NUMERATOR = 3
AT_RISK_BUDGET_DENOMINATOR = 4
MIN_AT_RISK_LIMIT = 25

#: Minimum live-tier lead window (days) ahead of Kalshi's live cutoff so the
#: at-risk pass stays populated even when ``market_settled_ts`` moves younger
#: than ``AT_RISK_AGE_DAYS``.
AT_RISK_LIVE_LEAD_DAYS = 14

#: How close to leaving Kalshi's live tier an unexamined outcome has to be
#: before its live-tier departure is flagged as urgent.
AT_RISK_GRACE_DAYS = 2

#: Max age gap before ``market_settled_ts`` where a market's stored
#: ``resolution_date`` (from ``close_time``) can lag its venue ``settlement_ts``,
#: leaving it on Kalshi's live tier when ``/historical/*`` returns 404 (#14296).
HISTORICAL_TO_LIVE_FALLBACK_DAYS = 7

#: Gentle API pacing between requests (matches archive pacing, <=4 req/s).
LIVE_PACING_S = 0.25
LIVE_CANDLE_BATCH_SIZE = 10
CONSECUTIVE_FETCH_ERROR_STOP = 3
HISTORICAL_PACING_S = 0.25
HISTORICAL_429_RETRY_S = 1.0

#: #683 — the older pass: outcomes that settled BEFORE the 86-day line, which the
#: two passes above never select. The line was the reach of Kalshi's live address;
#: its archive answers for markets back to 2021-07 (`app/utils/kalshi_retention`,
#: measured 2026-12-02), and `_drain_one` already sends old rows there.
#: Outcomes per run, and the time a run must still have left to spend on one.
OLDER_LIMIT = 400
OLDER_MIN_TIME_LEFT_S = 150
#: Runs in which the same outcome may fail to read, while the venue answers other
#: reads, before the pass moves past it. The pass walks one way and nobody watches
#: it, so one address the archive always refuses must not hold every outcome behind
#: it. In an outage nothing else is answered either, and nothing is counted.
OLDER_MAX_TRIES = 3
#: One statement looks at one week. Settled markets have no index on their date, so
#: ordering the whole history in one go would sort every outcome ever stored; a week
#: keeps each statement small. Empty weeks are stepped over, this many a run.
OLDER_SLICE_DAYS = 7
OLDER_MAX_SLICES = 6
#: Before Kalshi listed anything: the walk is finished once it gets here.
OLDER_FLOOR = datetime(2021, 6, 1, tzinfo=timezone.utc)

#: How many runs of (remaining, cursor) the convergence check looks back over.
#: Liveness is what made both #1892 and #1586 read healthy; a derivative needs
#: a span, and a span needs a ring.
CONVERGENCE_RING = 24

#: Lead window (days) before ``AT_RISK_AGE_DAYS`` for Part 2b's early-look band.
EARLY_LOOK_LEAD_DAYS = 14

#: Rolling window (days) past ``PROVABLY_PURGED_AGE_DAYS`` for the crossed-line readout.
CROSSED_LINE_WINDOW_DAYS = 7

#: Caps on post-drain bounded counts (kept compact so missing-index LATERAL
#: scans fail fast instead of burning 250k probes per run).
_AT_RISK_COUNT_CAP = 10_000

#: Per-probe statement budget when a HUMAN is waiting (the admin endpoint).
#: Heroku's router hard-caps a request at 30s and ``cliff_drain_progress``
#: fires three counts back to back; at the task path's 25s each, any two slow
#: ones H12 the endpoint — this issue's own instrument went dark that way.
PROGRESS_PROBE_TIMEOUT_S = 7

#: Soft-limit drain cutoff matching ``kalshi_cliff_drain`` (``soft_time_limit=900``).
DRAIN_DEADLINE_S = 780

#: Total shared budget for ALL post-drain counts & diagnostics so even a
#: deadline-saturated drain (780s) finishes checkpointing & verdict alerting well
#: before Celery's ``soft_time_limit=900``.
POST_DRAIN_COUNT_BUDGET_S = 90

#: Per-probe statement ceiling inside the task (`3 * 30 == POST_DRAIN_COUNT_BUDGET_S`).
TASK_PROBE_TIMEOUT_S = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _monotonic() -> float:
    return time.monotonic()


# --------------------------------------------------------------------------
# Resumable state
# --------------------------------------------------------------------------


def _default_state() -> dict[str, Any]:
    return {
        "cursor_date": None,     # ISO resolution_date of the last outcome processed
        "cursor_id": 0,          # its outcome id — ties broken deterministically
        # The at-risk pass keeps its OWN watermark. Sharing the main one would
        # make the two passes fight over the same position and each would undo
        # the other's progress.
        "at_risk_cursor_date": None,
        "at_risk_cursor_id": 0,
        # #683: the older pass walks BACK from the 86-day line on its own place.
        # None means "not started": it begins at the line, never at the epoch.
        "older_cursor_date": None,
        "older_cursor_id": 0,
        "older_stuck_id": None,
        "older_stuck_runs": 0,
        "older_outcomes_seen": 0,
        "older_with_history": 0,
        "older_snapshots_created": 0,
        "older_fetch_errors": 0,
        "outcomes_seen": 0,
        "snapshots_created": 0,
        "snapshots_skipped_duplicate": 0,
        "outcomes_with_history": 0,
        "empty_purged": 0,
        "empty_present": 0,
        "empty_unprobed": 0,
        # An empty answer and a degenerate one are different facts (gotcha #53
        # one level down): "Kalshi returned no candles" is about the market,
        # "every candle was 0 or 1" is about the price. Folding the second into
        # `empty_present` overstated how many markets genuinely never traded.
        "degenerate_candles": 0,
        "at_risk_outcomes_seen": 0,
        "at_risk_with_history": 0,
        "live_tier_outcomes": 0,
        "live_tier_with_history": 0,
        "historical_tier_outcomes": 0,
        "historical_tier_with_history": 0,
        "live_fallback_to_historical": 0,
        "historical_fallback_to_live": 0,
        "opening_probabilities_set": 0,
        "fetch_errors": 0,
        "runs": 0,
        # Consecutive runs that examined exactly `limit` outcomes. A rail
        # pinned at its cap looks identical to one comfortably keeping up.
        "cap_bound_streak": 0,
        # Bounded ring of (run, at, remaining, cursor) — the only thing that
        # can answer "is the backlog FALLING", which is the question liveness
        # cannot answer.
        "history": [],
        "last_run_at": None,
        "started_at": None,
    }


def load_state() -> dict[str, Any]:
    """Current drain state. A Redis miss starts a fresh drain, never a crash."""
    try:
        from app.tasks.redis_state import get_redis_client

        raw = get_redis_client().get(STATE_KEY)
        if not raw:
            return _default_state()
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        state = _default_state()
        state.update(json.loads(raw))
        return state
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("cliff drain: state load failed (%s) — starting fresh", exc)
        return _default_state()


def save_state(state: dict[str, Any]) -> bool:
    """Persist the watermark. Returns whether it actually landed.

    The return value matters: a drain whose checkpoint silently fails is a drain
    that re-grinds its head every run while reporting progress. The caller
    downgrades its own terminal when this is False rather than claiming a
    resumable sweep it cannot resume.
    """
    try:
        from app.tasks.redis_state import get_redis_client

        get_redis_client().setex(STATE_KEY, _STATE_TTL_S, json.dumps(state))
        return True
    except Exception as exc:
        logger.warning("cliff drain: checkpoint write FAILED: %s", exc)
        return False


def reset_state() -> dict[str, Any]:
    """Rewind the watermark to the start of the window (admin escape hatch)."""
    fresh = _default_state()
    save_state(fresh)
    return fresh


# --------------------------------------------------------------------------
# Cohort
# --------------------------------------------------------------------------

# Both bounds, per gotcha #41. The FLOOR (`>= now - purge_days`) keeps the sweep
# off the ~76K rows that are provably gone; without it, oldest-first spends the
# whole run on the already-dead and never reaches the dying. The ORDER
# (oldest-first) then means "oldest still-recoverable", which is exactly the
# at-risk band. The WATERMARK (`> cursor`) is what makes it a drain rather than
# a rescan: rows that yield nothing are still passed, permanently.
#
# Note the watermark direction is safe against cohort churn. Rows AGE IN at the
# young end (resolution_date near now), which is ahead of the watermark in ASC
# order, so they are picked up on a later run. Rows FALL OUT at the old end,
# behind the watermark, and are correctly never revisited.
_COHORT_SQL = """
    SELECT fo.id                AS outcome_id,
           fo.external_id       AS ticker,
           fm.resolution_date   AS resolution_date
    FROM futures_outcomes fo
    JOIN futures_markets fm ON fo.market_id = fm.id
    WHERE fm.source = 'kalshi'
      AND fm.status = 'resolved'
      AND fo.external_id IS NOT NULL
      AND fm.resolution_date IS NOT NULL
      AND fm.resolution_date >= now() - make_interval(days => :purge_days)
      AND fm.resolution_date >= :cursor_date
      AND fm.resolution_date <= now()
      AND NOT EXISTS (
          SELECT 1 FROM futures_odds_snapshots fos
          WHERE fos.outcome_id = fo.id
      )
      AND (fm.resolution_date, fo.id) > (:cursor_date, :cursor_id)
    ORDER BY fm.resolution_date ASC, fo.id ASC
    LIMIT :limit
"""

# The same predicate, counted, bounded so it can never become the slow query
# that makes operators stop asking for progress.
#
# Materializing Kalshi resolved markets first and probing outcomes via
# `CROSS JOIN LATERAL` forces an index scan on `ix_futures_outcomes_market_id`
# + index-only anti-join on `ix_futures_odds_snapshots_outcome_id`, avoiding
# full-table Hash Right Anti Joins over `futures_outcomes` / `futures_odds_snapshots`.
_REMAINING_SQL = """
    WITH matched_markets AS MATERIALIZED (
        SELECT fm.id, fm.resolution_date
        FROM futures_markets fm
        WHERE fm.source = 'kalshi'
          AND fm.status = 'resolved'
          AND fm.resolution_date IS NOT NULL
          AND fm.resolution_date >= now() - make_interval(days => :purge_days)
          AND fm.resolution_date >= :cursor_date
          AND fm.resolution_date <= now()
    )
    SELECT count(*) FROM (
        SELECT 1
        FROM matched_markets fm
        CROSS JOIN LATERAL (
            SELECT fo.id
            FROM futures_outcomes fo
            WHERE fo.market_id = fm.id
              AND fo.external_id IS NOT NULL
              AND (fm.resolution_date, fo.id) > (:cursor_date, :cursor_id)
              AND NOT EXISTS (
                  SELECT 1 FROM futures_odds_snapshots fos
                  WHERE fos.outcome_id = fo.id
              )
        ) sub
        LIMIT :cap
    ) t
"""

#: Cap on the remaining-count probe. Reported honestly as `>= cap` when hit —
#: a truncated count presented as a total is the silent-cap failure.
_REMAINING_CAP = 25_000

# --------------------------------------------------------------------------
# The AT-RISK pass (#1892 §3)
# --------------------------------------------------------------------------
#
# The main watermark is a one-way drain: an outcome that yields nothing is
# passed PERMANENTLY. That is the right shape for throughput and the wrong
# shape for an expiring population, because the two bounds move in opposite
# directions. The watermark walks FORWARD through resolution_date (younger),
# while the retention floor walks forward behind it — so a row the main pass
# examined at 20 days old is never looked at again, and it dies at 86 days
# whether or not that single look was conclusive. Measured 2026-08-17: 15,712
# uncovered outcomes sit behind the main watermark inside the window, matching
# the drain's own `empty_present + empty_unprobed` (15,792) almost exactly.
# They are the whole residue, and by construction nothing revisits them.
#
# This pass gives every outcome exactly ONE more look, in its final days, and
# gets its budget FIRST — the guaranteed-reserve lesson from poll_kalshi, where
# the step that was promised "lazily, bounded, later" was structurally last and
# therefore never ran at all.
#
# It needs its own watermark, and the watermark is what makes it terminate. The
# band (``AT_RISK_AGE_DAYS``–``PROVABLY_PURGED_AGE_DAYS``) SLIDES FORWARD, so a
# cursor advancing through it in resolution_date ASC order:
#   * takes the closest-to-death first (oldest-first WITHIN the floor — gotcha
#     #41 in both directions at once), and
#   * can never revisit a row, because rows only ever leave the band at the old
#     end, which is behind the cursor.
# Caught up therefore means "no rows ahead of the at-risk cursor", not "the
# cursor reached some position" — the position it must reach moves every day.
_AT_RISK_SQL = """
    /* at_risk_pass */
    SELECT fo.id                AS outcome_id,
           fo.external_id       AS ticker,
           fm.resolution_date   AS resolution_date
    FROM futures_outcomes fo
    JOIN futures_markets fm ON fo.market_id = fm.id
    WHERE fm.source = 'kalshi'
      AND fm.status = 'resolved'
      AND fo.external_id IS NOT NULL
      AND fm.resolution_date IS NOT NULL
      AND fm.resolution_date >= now() - make_interval(days => :purge_days)
      AND fm.resolution_date >= :live_cutoff
      AND fm.resolution_date <  :live_upper
      AND fm.resolution_date >= :cursor_date
      AND NOT EXISTS (
          SELECT 1 FROM futures_odds_snapshots fos
          WHERE fos.outcome_id = fo.id
      )
      AND (fm.resolution_date, fo.id) > (:cursor_date, :cursor_id)
    ORDER BY fm.resolution_date ASC, fo.id ASC
    LIMIT :limit
"""

# --------------------------------------------------------------------------
# The OLDER pass (#683)
# --------------------------------------------------------------------------
#
# The same question as `_COHORT_SQL`, on the other side of the line and in the
# other direction: newest first, so the games people still look up come first,
# and strictly below the pass's own place, so no row is ever asked twice. Nothing
# expires in the archive, so there is no floor to hold (gotcha #41): rows only
# join at the young end, behind the place, after the main pass has had them. The
# CTE and LATERAL are the shape the counts below already needed, for their reason.
_OLDER_SQL = """
    /* older_pass */
    WITH matched_markets AS MATERIALIZED (
        SELECT fm.id, fm.resolution_date
        FROM futures_markets fm
        WHERE fm.source = 'kalshi'
          AND fm.status = 'resolved'
          AND fm.resolution_date IS NOT NULL
          AND fm.resolution_date < now() - make_interval(days => :purge_days)
          AND fm.resolution_date >= :slice_start
          AND fm.resolution_date <= :cursor_date
    )
    SELECT sub.id               AS outcome_id,
           sub.external_id      AS ticker,
           fm.resolution_date   AS resolution_date
    FROM matched_markets fm
    CROSS JOIN LATERAL (
        SELECT fo.id, fo.external_id
        FROM futures_outcomes fo
        WHERE fo.market_id = fm.id
          AND fo.external_id IS NOT NULL
          AND (fm.resolution_date, fo.id) < (:cursor_date, :cursor_id)
          AND NOT EXISTS (
              SELECT 1 FROM futures_odds_snapshots fos
              WHERE fos.outcome_id = fo.id
          )
    ) sub
    ORDER BY fm.resolution_date DESC, sub.id DESC
    LIMIT :limit
"""

#: What is still unexamined in the live-tier at-risk band, and how much of it is
#: within ``AT_RISK_GRACE_DAYS`` of leaving Kalshi's live tier.
_AT_RISK_COUNT_SQL = """
    /* at_risk_pass_count */
    WITH matched_markets AS MATERIALIZED (
        SELECT fm.id, fm.resolution_date
        FROM futures_markets fm
        WHERE fm.source = 'kalshi'
          AND fm.status = 'resolved'
          AND fm.resolution_date IS NOT NULL
          AND fm.resolution_date >= now() - make_interval(days => :purge_days)
          AND fm.resolution_date >= :live_cutoff
          AND fm.resolution_date <  :live_upper
          AND fm.resolution_date >= :cursor_date
    )
    SELECT
        count(*) AS ahead,
        count(*) FILTER (
            WHERE fm.resolution_date < :live_expiry_edge
        ) AS expiring_soon
    FROM matched_markets fm
    CROSS JOIN LATERAL (
        SELECT fo.id
        FROM futures_outcomes fo
        WHERE fo.market_id = fm.id
          AND fo.external_id IS NOT NULL
          AND (fm.resolution_date, fo.id) > (:cursor_date, :cursor_id)
          AND NOT EXISTS (
              SELECT 1 FROM futures_odds_snapshots fos
              WHERE fos.outcome_id = fo.id
          )
    ) sub
"""

#: Narrow (``<= AT_RISK_GRACE_DAYS`` before ``live_cutoff``) sub-count run
#: independently so the live-tier expiry signal cannot be blinded by a wider scan.
_AT_RISK_EXPIRING_COUNT_SQL = """
    /* at_risk_expiring_count */
    WITH matched_markets AS MATERIALIZED (
        SELECT fm.id, fm.resolution_date
        FROM futures_markets fm
        WHERE fm.source = 'kalshi'
          AND fm.status = 'resolved'
          AND fm.resolution_date IS NOT NULL
          AND fm.resolution_date >= now() - make_interval(days => :purge_days)
          AND fm.resolution_date >= :live_cutoff
          AND fm.resolution_date <  :live_expiry_edge
          AND fm.resolution_date >= :cursor_date
    )
    SELECT count(*) FROM (
        SELECT 1
        FROM matched_markets fm
        CROSS JOIN LATERAL (
            SELECT fo.id
            FROM futures_outcomes fo
            WHERE fo.market_id = fm.id
              AND fo.external_id IS NOT NULL
              AND (fm.resolution_date, fo.id) > (:cursor_date, :cursor_id)
              AND NOT EXISTS (
                  SELECT 1 FROM futures_odds_snapshots fos
                  WHERE fos.outcome_id = fo.id
              )
        ) sub
        LIMIT :cap
    ) t
"""

#: Backlog remaining ahead of the at-risk cursor inside the live band, bounded to ``:cap``.
_AT_RISK_AHEAD_COUNT_SQL = """
    /* at_risk_ahead_count */
    WITH matched_markets AS MATERIALIZED (
        SELECT fm.id, fm.resolution_date
        FROM futures_markets fm
        WHERE fm.source = 'kalshi'
          AND fm.status = 'resolved'
          AND fm.resolution_date IS NOT NULL
          AND fm.resolution_date >= now() - make_interval(days => :purge_days)
          AND fm.resolution_date >= :live_cutoff
          AND fm.resolution_date <  :live_upper
          AND fm.resolution_date >= :cursor_date
    )
    SELECT count(*) FROM (
        SELECT 1
        FROM matched_markets fm
        CROSS JOIN LATERAL (
            SELECT fo.id
            FROM futures_outcomes fo
            WHERE fo.market_id = fm.id
              AND fo.external_id IS NOT NULL
              AND (fm.resolution_date, fo.id) > (:cursor_date, :cursor_id)
              AND NOT EXISTS (
                  SELECT 1 FROM futures_odds_snapshots fos
                  WHERE fos.outcome_id = fo.id
              )
        ) sub
        LIMIT :cap
    ) t
"""

#: Uncovered outcomes inside ``PROVABLY_PURGED_AGE_DAYS`` that are already past
#: Kalshi's live cutoff and therefore live on ``/historical/*``, bounded to ``:cap``.
_AT_RISK_HISTORICAL_COUNT_SQL = """
    /* at_risk_historical_count */
    WITH matched_markets AS MATERIALIZED (
        SELECT fm.id, fm.resolution_date
        FROM futures_markets fm
        WHERE fm.source = 'kalshi'
          AND fm.status = 'resolved'
          AND fm.resolution_date IS NOT NULL
          AND fm.resolution_date >= now() - make_interval(days => :purge_days)
          AND fm.resolution_date <  :live_cutoff
    )
    SELECT count(*) FROM (
        SELECT 1
        FROM matched_markets fm
        CROSS JOIN LATERAL (
            SELECT fo.id
            FROM futures_outcomes fo
            WHERE fo.market_id = fm.id
              AND fo.external_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM futures_odds_snapshots fos
                  WHERE fos.outcome_id = fo.id
              )
        ) sub
        LIMIT :cap
    ) t
"""

#: Uncovered outcomes inside one `[max_age_days, min_age_days)` slice.
_AGE_BAND_COUNT_SQL = """
    /* age_band_count */
    WITH matched_markets AS MATERIALIZED (
        SELECT fm.id
        FROM futures_markets fm
        WHERE fm.source = 'kalshi'
          AND fm.status = 'resolved'
          AND fm.resolution_date IS NOT NULL
          AND fm.resolution_date >= now() - make_interval(days => :max_age_days)
          AND fm.resolution_date <  now() - make_interval(days => :min_age_days)
    )
    SELECT count(*) FROM (
        SELECT 1
        FROM matched_markets fm
        CROSS JOIN LATERAL (
            SELECT fo.id
            FROM futures_outcomes fo
            WHERE fo.market_id = fm.id
              AND fo.external_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM futures_odds_snapshots fos
                  WHERE fos.outcome_id = fo.id
              )
        ) sub
        LIMIT :cap
    ) t
"""

#: Outcomes that crossed ``PROVABLY_PURGED_AGE_DAYS`` in the last week (#14012 Item 4).
_CROSSED_LINE_7D_SQL = """
    /* crossed_line_7d */
    WITH matched_markets AS MATERIALIZED (
        SELECT fm.id
        FROM futures_markets fm
        WHERE fm.source = 'kalshi'
          AND fm.status = 'resolved'
          AND fm.resolution_date IS NOT NULL
          AND fm.resolution_date >= now() - make_interval(days => :window_start_days)
          AND fm.resolution_date <  now() - make_interval(days => :purge_days)
    )
    SELECT
        coalesce(sum(sub.total_crossed), 0) AS total_crossed,
        coalesce(sum(sub.saved_history), 0) AS saved_history,
        coalesce(sum(sub.unsaved_zero_volume), 0) AS unsaved_zero_volume,
        coalesce(sum(sub.unsaved_positive_volume), 0) AS unsaved_positive_volume,
        coalesce(sum(sub.unsaved_volume_unknown), 0) AS unsaved_volume_unknown
    FROM matched_markets fm
    CROSS JOIN LATERAL (
        SELECT
            count(*) AS total_crossed,
            count(*) FILTER (WHERE snap.hit IS NOT NULL) AS saved_history,
            count(*) FILTER (
                WHERE snap.hit IS NULL AND fo.volume = 0
            ) AS unsaved_zero_volume,
            count(*) FILTER (
                WHERE snap.hit IS NULL AND fo.volume > 0
            ) AS unsaved_positive_volume,
            count(*) FILTER (
                WHERE snap.hit IS NULL AND fo.volume IS NULL
            ) AS unsaved_volume_unknown
        FROM futures_outcomes fo
        LEFT JOIN LATERAL (
            SELECT 1 AS hit
            FROM futures_odds_snapshots fos
            WHERE fos.outcome_id = fo.id
            LIMIT 1
        ) snap ON TRUE
        WHERE fo.market_id = fm.id
          AND fo.external_id IS NOT NULL
    ) sub
"""

#: The cold-start watermark. A ``datetime``, NOT an ISO string, and that is the
#: whole point of this comment (#1884).
#:
#: ``fm.resolution_date`` is ``DateTime(timezone=True)``, so Postgres infers
#: ``$1`` in ``(fm.resolution_date, fo.id) > (:cursor_date, :cursor_id)`` as
#: ``timestamptz``. asyncpg is strictly typed at that boundary: handed a ``str``
#: it raises ``asyncpg.exceptions.DataError: invalid input for query argument``
#: rather than casting, which psycopg2 would have done silently. The drain
#: shipped binding the ISO string below and therefore threw on its FIRST
#: statement, every run, in 166 ms — before any fetch, so ``fetch_errors`` stayed
#: 0 and the watermark could never leave its initial value. A cold path that
#: cannot complete is the only path the rail will ever take: permanently
#: self-blocking, on a cohort that expires at ~1,100 outcomes/day.
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _as_cursor_datetime(value: Any) -> datetime:
    """State's ISO string -> the ``datetime`` asyncpg requires.

    The watermark round-trips through JSON in Redis, so it is a string by the
    time it comes back; the row that set it held a ``datetime``. Both shapes
    arrive here and both must leave as one tz-aware ``datetime``.

    Never raises (ruling 039 — a lookup must never throw). An unparseable or
    missing watermark degrades to the epoch, which costs a re-sweep of already
    barren rows; raising would cost the entire rail, which is the failure this
    function exists to end.
    """
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            logger.warning(
                "cliff drain: unparseable watermark %r — restarting at the epoch",
                value[:64],
            )
            return _EPOCH
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return _EPOCH


def _cursor_params(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "cursor_date": _as_cursor_datetime(state.get("cursor_date")),
        "cursor_id": int(state.get("cursor_id") or 0),
    }


def _at_risk_cursor_params(state: dict[str, Any]) -> dict[str, Any]:
    """Same bind contract as ``_cursor_params``, on the at-risk watermark.

    A ``datetime``, never an ISO string — the #1884 bind that self-blocked the
    whole rail for its entire life applies identically here, and a second
    watermark is a second chance to make it.
    """
    return {
        "cursor_date": _as_cursor_datetime(state.get("at_risk_cursor_date")),
        "cursor_id": int(state.get("at_risk_cursor_id") or 0),
    }


def _older_cursor_params(state: dict[str, Any], line: datetime) -> dict[str, Any]:
    """Where the older pass resumes. Same bind contract as ``_cursor_params``.

    This walk goes BACK in time, so the epoch — the harmless answer for the two
    passes above — would mean "finished" here. A place that is missing, does not
    parse or is somehow newer than the line starts at the line instead.
    """
    raw = state.get("older_cursor_date")
    place = _as_cursor_datetime(raw)
    if not raw or place == _EPOCH or place > line:
        return {"cursor_date": line, "cursor_id": 0}
    return {"cursor_date": place, "cursor_id": int(state.get("older_cursor_id") or 0)}


# --------------------------------------------------------------------------
# Convergence — "is it alive" is the question that hid both defects
# --------------------------------------------------------------------------


def _record_history(state: dict[str, Any], remaining: Optional[int]) -> None:
    """Append this run's (run, at, remaining, cursor) to the bounded ring."""
    ring = state.get("history")
    if not isinstance(ring, list):
        ring = []
    ring.append(
        {
            "run": int(state.get("runs") or 0),
            "at": _now().isoformat(),
            "remaining": remaining,
            "cursor_date": state.get("cursor_date"),
            "at_risk_cursor_date": state.get("at_risk_cursor_date"),
        }
    )
    state["history"] = ring[-CONVERGENCE_RING:]


def convergence(history: list[dict[str, Any]]) -> dict[str, Any]:
    """Is ``remaining`` FALLING? Pure, so it can be tested without a database.

    This is the check both #1892 and #1586 were missing. Every instrument on
    both rails asked whether the task was moving — runs incrementing, cursors
    distinct, `fetch_errors` zero — and every one of them read healthy while
    the population they served was not being drained. Movement is not
    progress; a derivative is.

    Never raises and never guesses: fewer than two measurable samples is
    ``insufficient_data``, not an optimistic reading of one point. (#1892 was
    itself filed on a two-point "trend" that reversed sign on the third.)
    """
    try:
        points = [
            h for h in (history or [])
            if isinstance(h, dict) and isinstance(h.get("remaining"), int)
        ]
        if len(points) < 2:
            return {
                "verdict": "insufficient_data",
                "samples": len(points),
                "needed": 2,
            }
        first, last = points[0], points[-1]
        span_runs = int(last.get("run") or 0) - int(first.get("run") or 0)
        delta = int(last["remaining"]) - int(first["remaining"])
        per_run = (delta / span_runs) if span_runs > 0 else None

        span_hours = None
        try:
            t0 = datetime.fromisoformat(str(first.get("at")))
            t1 = datetime.fromisoformat(str(last.get("at")))
            span_hours = (t1 - t0).total_seconds() / 3600.0
        except Exception:
            span_hours = None
        per_day = (
            delta / (span_hours / 24.0)
            if span_hours and span_hours > 0.5
            else None
        )

        if per_run is None:
            verdict = "insufficient_data"
        elif per_run <= -1.0:
            verdict = "converging"
        elif per_run >= 1.0:
            verdict = "diverging"
        else:
            verdict = "flat"

        runs_to_empty = None
        if per_run is not None and per_run < 0:
            runs_to_empty = int(round(int(last["remaining"]) / -per_run))

        return {
            "verdict": verdict,
            "samples": len(points),
            "span_runs": span_runs,
            "span_hours": round(span_hours, 2) if span_hours else None,
            "remaining_first": int(first["remaining"]),
            "remaining_last": int(last["remaining"]),
            "delta": delta,
            "per_run": round(per_run, 1) if per_run is not None else None,
            "per_day": round(per_day, 1) if per_day is not None else None,
            "runs_to_empty": runs_to_empty,
        }
    except Exception as exc:  # pragma: no cover - a metric must never crash a rail
        logger.warning("cliff drain: convergence check failed: %s", exc)
        return {"verdict": "unmeasured", "error": str(exc)[:120]}


# --------------------------------------------------------------------------
# The drain
# --------------------------------------------------------------------------


def _live_at_risk_window(
    now: datetime, live_cutoff: datetime
) -> tuple[datetime, datetime, datetime]:
    """Bounds `(floor_ts, upper_ts, expiry_edge_ts)` for outcomes still on live tier."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if live_cutoff.tzinfo is None:
        live_cutoff = live_cutoff.replace(tzinfo=timezone.utc)
    floor_ts = max(now - timedelta(days=PROVABLY_PURGED_AGE_DAYS), live_cutoff)
    upper_ts = min(
        now,
        max(
            now - timedelta(days=AT_RISK_AGE_DAYS),
            floor_ts + timedelta(days=AT_RISK_LIVE_LEAD_DAYS),
        ),
    )
    expiry_edge_ts = min(upper_ts, floor_ts + timedelta(days=AT_RISK_GRACE_DAYS))
    return floor_ts, upper_ts, expiry_edge_ts


async def _resolve_historical_cutoff(service: Any) -> tuple[datetime, str]:
    """Read Kalshi's `market_settled_ts` once per run; fail open to measured fallback."""
    getter = getattr(service, "get_historical_cutoff", None)
    if callable(getter):
        try:
            payload = await getter()
            parsed = archive_settled_cutoff(payload)
            if parsed is not None:
                return parsed, "kalshi_api"
        except Exception as exc:
            logger.warning(
                "cliff drain: /historical/cutoff read failed (%s) — using %dd fallback",
                exc,
                OBSERVED_HISTORICAL_CUTOFF_AGE_DAYS,
            )
    return (
        _now() - timedelta(days=OBSERVED_HISTORICAL_CUTOFF_AGE_DAYS),
        "fallback_constant",
    )


_OLDER_PLACE_KEYS = (
    "older_cursor_date", "older_cursor_id", "older_stuck_id", "older_stuck_runs",
)


def _time_for_older(deadline: Optional[float]) -> bool:
    return deadline is None or deadline - _monotonic() > OLDER_MIN_TIME_LEFT_S


async def _run_older_pass(
    *,
    session,
    service,
    state: dict[str, Any],
    base: dict[str, int],
    run: dict[str, int],
    historical_cutoff: datetime,
    deadline: Optional[float],
) -> dict[str, Any]:
    """Pass 3 (#683): one page of outcomes that settled before the 86-day line.

    Runs after the other two are finished and saved, only while more than
    ``OLDER_MIN_TIME_LEFT_S`` of the caller's budget is left, on its own limit,
    place and counters. ``_drain_one`` does the reading and the writing exactly as
    it does for the other passes; its counts go to a tally of this pass's own, so
    the main numbers keep meaning what they meant.
    """
    out: dict[str, Any] = {
        "limit": OLDER_LIMIT,
        "outcomes_seen": 0,
        "with_history": 0,
        "snapshots_created": 0,
        "no_history_at_venue": 0,
        "fetch_errors": 0,
        "moved_past_after_failures": 0,
        "exhausted": False,
        "stopped": None,
        "errors": [],
    }
    if not _time_for_older(deadline):
        out["stopped"] = "no_time_left"
        return out

    line = _now() - timedelta(days=PROVABLY_PURGED_AGE_DAYS)
    tally: dict[str, int] = {}
    place_held = False
    failures_in_a_row = 0
    # Where the walk stood at the last commit. A failure puts it back here, so a
    # place is never ahead of the rows it claims were stored.
    saved = {key: state.get(key) for key in _OLDER_PLACE_KEYS}
    try:
        for _ in range(OLDER_MAX_SLICES):
            place = _older_cursor_params(state, line)
            if place["cursor_date"] <= OLDER_FLOOR:
                out["exhausted"], out["stopped"] = True, "finished"
                break
            slice_start = place["cursor_date"] - timedelta(days=OLDER_SLICE_DAYS)
            want = OLDER_LIMIT - run["older_outcomes_seen"]
            rows = (
                await session.execute(
                    text(_OLDER_SQL),
                    {
                        "purge_days": PROVABLY_PURGED_AGE_DAYS,
                        "slice_start": slice_start,
                        "limit": want,
                        **place,
                    },
                )
            ).fetchall()
            for row in rows:
                if not _time_for_older(deadline):
                    out["stopped"] = "out_of_time"
                    break
                errors_before = tally.get("fetch_errors", 0)
                await _drain_one(
                    session=session,
                    service=service,
                    outcome_id=row.outcome_id,
                    ticker=row.ticker,
                    resolution_date=row.resolution_date,
                    run=tally,
                    errors=out["errors"],
                    probe_empties=False,
                    historical_cutoff=historical_cutoff,
                    deadline=deadline,
                )
                run["older_outcomes_seen"] += 1
                run["older_with_history"] = tally.get("outcomes_with_history", 0)
                run["older_snapshots_created"] = tally.get("snapshots_created", 0)
                run["older_fetch_errors"] = tally.get("fetch_errors", 0)

                failed = tally.get("fetch_errors", 0) > errors_before
                failures_in_a_row = failures_in_a_row + 1 if failed else 0
                if failed and not place_held:
                    # #14884's rule: a read that failed is asked again, so the
                    # place stays in front of it — until OLDER_MAX_TRIES runs in
                    # which the venue answered something else.
                    answered = (
                        run["outcomes_seen"]
                        + run["at_risk_outcomes_seen"]
                        + run["older_outcomes_seen"]
                        - run["fetch_errors"]
                        - tally["fetch_errors"]
                    )
                    same = state.get("older_stuck_id") == int(row.outcome_id)
                    tries = int(state.get("older_stuck_runs") or 0) if same else 0
                    tries += 1 if answered > 0 else 0
                    state["older_stuck_id"] = int(row.outcome_id)
                    state["older_stuck_runs"] = tries
                    if tries < OLDER_MAX_TRIES:
                        place_held = True
                    else:
                        out["moved_past_after_failures"] += 1
                if not place_held:
                    state["older_cursor_date"] = row.resolution_date.isoformat()
                    state["older_cursor_id"] = int(row.outcome_id)

                if run["older_outcomes_seen"] % CHECKPOINT_EVERY == 0:
                    await session.commit()
                    saved = {key: state.get(key) for key in _OLDER_PLACE_KEYS}
                    _checkpoint(state, base, run)
                if failures_in_a_row >= CONSECUTIVE_FETCH_ERROR_STOP:
                    out["stopped"] = "venue_errors"
                    break
                await asyncio.sleep(HISTORICAL_PACING_S)
            if out["stopped"] or place_held or len(rows) >= want:
                break
            # The whole week is done: the next one starts strictly before it.
            state["older_cursor_date"] = slice_start.isoformat()
            state["older_cursor_id"] = 0
        await session.commit()
    except Exception:
        state.update(saved)
        raise

    out["outcomes_seen"] = run["older_outcomes_seen"]
    out["with_history"] = run["older_with_history"]
    out["snapshots_created"] = run["older_snapshots_created"]
    out["fetch_errors"] = run["older_fetch_errors"]
    out["no_history_at_venue"] = sum(
        tally.get(key, 0)
        for key in ("empty_purged", "empty_present", "empty_unprobed", "degenerate_candles")
    )
    out["errors"] = out["errors"][:5]
    return out


async def run_cliff_drain(
    limit: int = 400,
    deadline: Optional[float] = None,
    probe_empties: bool = True,
    at_risk_limit: Optional[int] = None,
    include_diagnostics: bool = False,
) -> dict[str, Any]:
    """Fetch price history for the oldest still-recoverable Kalshi outcomes.

    Reads ``GET /historical/cutoff`` (``market_settled_ts``) once at run start
    and routes each outcome to Kalshi's live ``/markets/candlesticks`` tier at/after
    the cutoff or to ``/historical/markets/{ticker}/candlesticks`` before it, writing
    into ``futures_odds_snapshots``.

    ``deadline`` is a ``time.monotonic()`` timestamp (the caller's budget). The
    loop checks it before every outcome — one outcome is the longest single
    uninterrupted operation here — so a truncated run banks its watermark and
    the next run continues rather than restarting (budget-guard-inner-op).

    Two passes, in this order and deliberately:

    1. **at-risk live tier** (``at_risk_limit``, default ``3 * limit // 4``) —
       outcomes still on the live tier nearest ``live_cutoff``, oldest first on
       their own watermark, so live outcomes leave captured before crossing into
       historical-only storage.
    2. **main** (``limit``) — the one-way drain across the full recovery window,
       routing each row to live or historical based on ``historical_cutoff``.
    3. **older** (``OLDER_LIMIT``) — outcomes that settled before that window,
       read from the archive, newest first, and only in time the first two left
       (#683, :func:`_run_older_pass`). It cannot fail the run.

    ``include_diagnostics`` defaults to ``False`` so hourly scheduled runs skip
    the non-verdict 5-query age-band + 7d scan sweep unless an operator explicitly
    requests it.
    """
    started = _monotonic()
    state = load_state()
    state["runs"] = int(state.get("runs") or 0) + 1
    if not state.get("started_at"):
        state["started_at"] = _now().isoformat()

    if at_risk_limit is None:
        at_risk_limit = max(
            MIN_AT_RISK_LIMIT,
            (limit * AT_RISK_BUDGET_NUMERATOR) // AT_RISK_BUDGET_DENOMINATOR,
        )
    at_risk_limit = max(0, min(int(at_risk_limit), limit))

    run = {
        "outcomes_seen": 0,
        "outcomes_with_history": 0,
        "snapshots_created": 0,
        "snapshots_skipped_duplicate": 0,
        "empty_purged": 0,
        "empty_present": 0,
        "empty_unprobed": 0,
        "degenerate_candles": 0,
        "at_risk_outcomes_seen": 0,
        "at_risk_with_history": 0,
        "live_tier_outcomes": 0,
        "live_tier_with_history": 0,
        "historical_tier_outcomes": 0,
        "historical_tier_with_history": 0,
        "live_fallback_to_historical": 0,
        "historical_fallback_to_live": 0,
        "opening_probabilities_set": 0,
        "fetch_errors": 0,
        "older_outcomes_seen": 0,
        "older_with_history": 0,
        "older_snapshots_created": 0,
        "older_fetch_errors": 0,
    }
    older: dict[str, Any] = {"outcomes_seen": 0, "stopped": "not_reached"}
    # Cumulative totals as they stood BEFORE this run — the base every
    # checkpoint adds the run deltas to, so repeated checkpoints are idempotent.
    base = {key: int(state.get(key) or 0) for key in run}
    errors: list[str] = []
    probes_used = 0
    checkpoint_ok = True
    exhausted = False
    at_risk_exhausted = True
    live_venue_halted = False
    halted_pass: Optional[str] = None

    from app.services.kalshi_api import KalshiAPIService

    service = KalshiAPIService()
    historical_cutoff, cutoff_source = await _resolve_historical_cutoff(service)
    run_now = _now()
    live_cutoff_ts, live_upper_ts, _ = _live_at_risk_window(
        run_now, historical_cutoff
    )
    try:
        # Bound the longest single DB op. A hung statement cannot be
        # interrupted by a loop-boundary check (gotcha: budget-guard-inner-op).
        # #4482: armed on the connection — this body commits per drained row, and
        # a `SET` does not survive the pool replacing the connection under it.
        async with get_task_session(
            statement_timeout_ms=60_000, lock_timeout_ms=15_000
        ) as session:

            # --- pass 1: live outcomes nearest Kalshi's live cutoff ----------
            if at_risk_limit > 0:
                at_risk_rows = (
                    await session.execute(
                        text(_AT_RISK_SQL),
                        {
                            "purge_days": PROVABLY_PURGED_AGE_DAYS,
                            "live_cutoff": live_cutoff_ts,
                            "live_upper": live_upper_ts,
                            "limit": at_risk_limit,
                            **_at_risk_cursor_params(state),
                        },
                    )
                ).fetchall()
                at_risk_exhausted = len(at_risk_rows) < at_risk_limit
                at_risk_fetcher = _LiveBatchFetcher(
                    at_risk_rows, service, historical_cutoff, deadline
                )
                cursor_frozen = False
                consecutive_fetch_errors = 0

                for idx, row in enumerate(at_risk_rows):
                    if deadline is not None and _monotonic() >= deadline:
                        break
                    res_dt = (
                        row.resolution_date.replace(tzinfo=timezone.utc)
                        if row.resolution_date.tzinfo is None
                        else row.resolution_date
                    )
                    batched, batch_candles, batch_err, fetched_now = (
                        await at_risk_fetcher.get(idx, res_dt)
                    )
                    run["at_risk_outcomes_seen"] += 1
                    before = run["outcomes_with_history"]
                    before_fb = run["live_fallback_to_historical"]
                    before_errors = run["fetch_errors"]
                    if batched and batch_err is not None:
                        run["live_tier_outcomes"] = (
                            run.get("live_tier_outcomes", 0) + 1
                        )
                        run["fetch_errors"] += 1
                        errors.append(f"{row.ticker}: {batch_err}")
                        live_venue_halted = True
                        halted_pass = "at_risk_batch"
                        break

                    created = await _drain_one(
                        session=session,
                        service=service,
                        outcome_id=row.outcome_id,
                        ticker=row.ticker,
                        resolution_date=res_dt,
                        run=run,
                        errors=errors,
                        probe_empties=(
                            probe_empties and probes_used < MAX_EXISTENCE_PROBES
                        ),
                        historical_cutoff=historical_cutoff,
                        deadline=deadline,
                        prefetched_live_candles=batch_candles if batched else None,
                    )
                    used_hist = (
                        res_dt < historical_cutoff
                        or run["live_fallback_to_historical"] > before_fb
                    )
                    if created is None or run["live_fallback_to_historical"] > before_fb:
                        probes_used += 1
                    if run["outcomes_with_history"] > before:
                        run["at_risk_with_history"] += 1

                    if run["fetch_errors"] > before_errors:
                        # #14884: refused/failed fetches must not advance the
                        # watermark past the unexamined market.
                        cursor_frozen = True
                        consecutive_fetch_errors += 1
                        if consecutive_fetch_errors >= CONSECUTIVE_FETCH_ERROR_STOP:
                            live_venue_halted = True
                            halted_pass = "at_risk_consecutive"
                            break
                    else:
                        consecutive_fetch_errors = 0
                        if not cursor_frozen:
                            state["at_risk_cursor_date"] = row.resolution_date.isoformat()
                            state["at_risk_cursor_id"] = int(row.outcome_id)

                    if run["at_risk_outcomes_seen"] % CHECKPOINT_EVERY == 0:
                        await session.commit()
                        checkpoint_ok = _checkpoint(state, base, run) and checkpoint_ok

                    if used_hist or not batched or fetched_now:
                        await asyncio.sleep(
                            HISTORICAL_PACING_S if used_hist else LIVE_PACING_S
                        )

                if at_risk_rows:
                    await session.commit()
                    checkpoint_ok = _checkpoint(state, base, run) and checkpoint_ok
                    logger.info(
                        "cliff drain: at-risk pass examined %d/%d (%d yielded "
                        "history) — watermark now %s",
                        run["at_risk_outcomes_seen"], at_risk_limit,
                        run["at_risk_with_history"],
                        state.get("at_risk_cursor_date"),
                    )

            # --- pass 2: the main one-way drain -----------------------------
            # Circuit-break pass 2 when pass 1 just halted on a batch error or
            # consecutive fetch errors (e.g. 429 / outage), so one rate-limited
            # run does not immediately hammer the same Kalshi endpoints again.
            if live_venue_halted:
                rows = []
                logger.warning(
                    "cliff drain: skipping pass 2 after pass 1 halted on venue errors (%s)",
                    halted_pass,
                )
            else:
                rows = (
                    await session.execute(
                        text(_COHORT_SQL),
                        {
                            "purge_days": PROVABLY_PURGED_AGE_DAYS,
                            "limit": limit,
                            **_cursor_params(state),
                        },
                    )
                ).fetchall()

                if not rows:
                    exhausted = True

            main_fetcher = _LiveBatchFetcher(
                rows, service, historical_cutoff, deadline
            )
            cursor_frozen = False
            consecutive_fetch_errors = 0

            for idx, row in enumerate(rows):
                if deadline is not None and _monotonic() >= deadline:
                    logger.info(
                        "cliff drain: caller deadline after %d outcomes",
                        run["outcomes_seen"],
                    )
                    break

                res_dt = (
                    row.resolution_date.replace(tzinfo=timezone.utc)
                    if row.resolution_date.tzinfo is None
                    else row.resolution_date
                )
                batched, batch_candles, batch_err, fetched_now = (
                    await main_fetcher.get(idx, res_dt)
                )
                run["outcomes_seen"] += 1
                before_fb = run["live_fallback_to_historical"]
                before_errors = run["fetch_errors"]
                if batched and batch_err is not None:
                    run["live_tier_outcomes"] = run.get("live_tier_outcomes", 0) + 1
                    run["fetch_errors"] += 1
                    errors.append(f"{row.ticker}: {batch_err}")
                    live_venue_halted = True
                    halted_pass = "main_batch"
                    break

                created = await _drain_one(
                    session=session,
                    service=service,
                    outcome_id=row.outcome_id,
                    ticker=row.ticker,
                    resolution_date=res_dt,
                    run=run,
                    errors=errors,
                    probe_empties=probe_empties and probes_used < MAX_EXISTENCE_PROBES,
                    historical_cutoff=historical_cutoff,
                    deadline=deadline,
                    prefetched_live_candles=batch_candles if batched else None,
                )
                used_hist = (
                    res_dt < historical_cutoff
                    or run["live_fallback_to_historical"] > before_fb
                )
                if created is None or run["live_fallback_to_historical"] > before_fb:
                    probes_used += 1

                if run["fetch_errors"] > before_errors:
                    # #14884: refused/failed fetches stay ahead of the watermark
                    # so the next pass retries them instead of dropping them.
                    cursor_frozen = True
                    consecutive_fetch_errors += 1
                    if consecutive_fetch_errors >= CONSECUTIVE_FETCH_ERROR_STOP:
                        live_venue_halted = True
                        halted_pass = "main_consecutive"
                        break
                else:
                    consecutive_fetch_errors = 0
                    if not cursor_frozen:
                        state["cursor_date"] = row.resolution_date.isoformat()
                        state["cursor_id"] = int(row.outcome_id)

                if run["outcomes_seen"] % CHECKPOINT_EVERY == 0:
                    await session.commit()
                    checkpoint_ok = _checkpoint(state, base, run) and checkpoint_ok
                    logger.info(
                        "cliff drain: %d outcomes, %d snapshots, "
                        "%d purged / %d present / %d unprobed empty",
                        run["outcomes_seen"], run["snapshots_created"],
                        run["empty_purged"], run["empty_present"],
                        run["empty_unprobed"],
                    )

                if used_hist or not batched or fetched_now:
                    await asyncio.sleep(
                        HISTORICAL_PACING_S if used_hist else LIVE_PACING_S
                    )

            await session.commit()
            checkpoint_ok = _checkpoint(state, base, run) and checkpoint_ok

            # --- pass 3: before the 86-day line, from the archive (#683) -----
            # In its own try: the two passes above are finished and saved, so a
            # slow or failed older page is reported, never this run's verdict.
            if live_venue_halted:
                older = {
                    "outcomes_seen": 0,
                    "stopped": "venue_halted",
                    "halted_pass": halted_pass,
                }
            else:
                try:
                    older = await _run_older_pass(
                        session=session,
                        service=service,
                        state=state,
                        base=base,
                        run=run,
                        historical_cutoff=historical_cutoff,
                        deadline=deadline,
                    )
                except Exception as exc:
                    logger.warning("cliff drain: older pass failed: %s", exc)
                    await session.rollback()
                    older = {
                        "outcomes_seen": run["older_outcomes_seen"],
                        "stopped": "error",
                        "errors": [str(exc)[:200]],
                    }
            logger.info(
                "cliff drain: older pass read %d outcome(s) that settled before "
                "the %d-day line, %d gained history (%d snapshots), %d had none "
                "at the venue, %d failed reads; stopped=%s exhausted=%s, now at %s",
                older["outcomes_seen"],
                PROVABLY_PURGED_AGE_DAYS,
                older.get("with_history", 0),
                older.get("snapshots_created", 0),
                older.get("no_history_at_venue", 0),
                older.get("fetch_errors", 0),
                older.get("stopped"),
                older.get("exhausted"),
                state.get("older_cursor_date"),
            )
    except Exception as exc:
        logger.error("cliff drain: run failed: %s", exc)
        errors.append(f"run_error: {str(exc)[:200]}")
    finally:
        try:
            await service.close()
        except Exception:
            pass

    checkpoint_ok = _checkpoint(state, base, run) and checkpoint_ok

    # All post-drain counts share one bounded budget anchored inside the task's
    # soft-limit headroom (900 - 780 = 120s). Only the verdict counts run by
    # default; non-verdict 5-query diagnostics require `include_diagnostics=True`.
    now_m = _monotonic()
    count_deadline = now_m + POST_DRAIN_COUNT_BUDGET_S
    if deadline is not None:
        count_deadline = min(count_deadline, deadline + POST_DRAIN_COUNT_BUDGET_S)

    at_risk = await _count_at_risk(
        state, deadline=count_deadline, live_cutoff=historical_cutoff
    )
    remaining = await _count_remaining(state, deadline=count_deadline)
    if include_diagnostics:
        age_bands = await _count_age_bands(deadline=count_deadline)
        if (
            age_bands.get("stopped_early")
            or _remaining_probe_timeout_s(count_deadline, TASK_PROBE_TIMEOUT_S) < 1
        ):
            crossed_7d = _empty_crossed_7d("skipped after diagnostic budget/timeout")
        else:
            crossed_7d = await _count_crossed_7d(deadline=count_deadline)
    else:
        age_bands = {"skipped": True, "bands": {}}
        crossed_7d = _empty_crossed_7d("diagnostic scans disabled on hourly run")
        crossed_7d["skipped"] = True

    cap_bound = run["outcomes_seen"] >= limit > 0
    state["cap_bound_streak"] = (
        int(state.get("cap_bound_streak") or 0) + 1 if cap_bound else 0
    )
    at_risk_cap_bound = (
        at_risk_limit > 0 and run["at_risk_outcomes_seen"] >= at_risk_limit
    )
    # The convergence ring is written AFTER the run's work and BEFORE the
    # verdict is read, so the newest point is this run's own remaining. One
    # final checkpoint persists the ring, the streak and the totals together.
    _record_history(state, remaining.get("count"))
    checkpoint_ok = _checkpoint(state, base, run) and checkpoint_ok
    conv = convergence(state.get("history") or [])

    notes: list[str] = []
    if live_venue_halted:
        notes.append(
            f"VENUE HALTED ({halted_pass}): skipped remaining passes after batch or "
            f"{CONSECUTIVE_FETCH_ERROR_STOP} consecutive fetch errors; watermark held."
        )
    if cap_bound:
        notes.append(
            f"SATURATED: examined exactly limit={limit} for "
            f"{state['cap_bound_streak']} consecutive run(s) — throughput is "
            f"set by the cap, not by the cohort."
        )
    if cap_bound and conv.get("verdict") in ("flat", "diverging"):
        notes.append(
            "NOT CONVERGING while saturated: remaining is "
            f"{conv.get('verdict')} at {conv.get('per_run')}/run over "
            f"{conv.get('span_runs')} runs. A bounded run whose bound sits "
            "below its inflow never converges (gotcha #41)."
        )
    expiring = at_risk.get("expiring_soon")
    historical_only = at_risk.get("historical_only")
    hist_phrase = (
        f"{historical_only} uncovered outcome(s) inside the {PROVABLY_PURGED_AGE_DAYS}d "
        "window are already historical-only (recoverable via /historical/*)"
        if isinstance(historical_only, int)
        else "historical-only backlog unmeasured"
    )
    if isinstance(expiring, int) and expiring > 0:
        notes.append(
            f"LIVE-TIER BACKLOG: {expiring} uncovered outcome(s) are within "
            f"{AT_RISK_GRACE_DAYS}d of leaving Kalshi's live tier "
            f"(cutoff {historical_cutoff.date().isoformat()}) and are ahead of "
            f"the at-risk watermark — Kalshi's /historical/* archive holds "
            f"them; {hist_phrase}."
        )
    elif isinstance(historical_only, int) and historical_only > 0:
        notes.append(
            f"HISTORICAL TIER: 0 uncovered outcome(s) within {AT_RISK_GRACE_DAYS}d "
            f"of leaving live tier (cutoff {historical_cutoff.date().isoformat()}); "
            f"{hist_phrase}."
        )

    duration = round(_monotonic() - started, 1)
    summary: dict[str, Any] = {
        "terminal": _terminal(
            run, exhausted, checkpoint_ok, errors,
            at_risk_expiring=expiring, at_risk_cap_bound=at_risk_cap_bound,
            venue_halted=live_venue_halted,
        ),
        "run": run,
        "cumulative": {
            "outcomes_seen": state["outcomes_seen"],
            "snapshots_created": state["snapshots_created"],
            "snapshots_skipped_duplicate": state["snapshots_skipped_duplicate"],
            "outcomes_with_history": state["outcomes_with_history"],
            "empty_purged": state["empty_purged"],
            "empty_present": state["empty_present"],
            "empty_unprobed": state["empty_unprobed"],
            "degenerate_candles": state["degenerate_candles"],
            "at_risk_outcomes_seen": state["at_risk_outcomes_seen"],
            "at_risk_with_history": state["at_risk_with_history"],
            "live_tier_outcomes": state["live_tier_outcomes"],
            "live_tier_with_history": state["live_tier_with_history"],
            "historical_tier_outcomes": state["historical_tier_outcomes"],
            "historical_tier_with_history": state["historical_tier_with_history"],
            "live_fallback_to_historical": state["live_fallback_to_historical"],
            "historical_fallback_to_live": state["historical_fallback_to_live"],
            "opening_probabilities_set": state["opening_probabilities_set"],
            "older_outcomes_seen": state["older_outcomes_seen"],
            "older_with_history": state["older_with_history"],
            "older_snapshots_created": state["older_snapshots_created"],
            "runs": state["runs"],
        },
        "older": older,
        "fetched": state["outcomes_seen"],
        "remaining": remaining,
        "convergence": conv,
        "saturation": {
            "limit": limit,
            "outcomes_seen": run["outcomes_seen"],
            "cap_bound": cap_bound,
            "cap_bound_streak": int(state.get("cap_bound_streak") or 0),
            "at_risk_limit": at_risk_limit,
            "at_risk_outcomes_seen": run["at_risk_outcomes_seen"],
            "at_risk_cap_bound": at_risk_cap_bound,
            "at_risk_exhausted": at_risk_exhausted,
        },
        "at_risk": at_risk,
        "age_bands": age_bands,
        "crossed_7d": crossed_7d,
        "watermark": {
            "cursor_date": state["cursor_date"],
            "cursor_id": state["cursor_id"],
            "at_risk_cursor_date": state["at_risk_cursor_date"],
            "at_risk_cursor_id": state["at_risk_cursor_id"],
            "older_cursor_date": state["older_cursor_date"],
            "older_cursor_id": state["older_cursor_id"],
            "checkpoint_written": checkpoint_ok,
        },
        "window": {
            "floor_days": PROVABLY_PURGED_AGE_DAYS,
            "at_risk_days": AT_RISK_AGE_DAYS,
            "grace_days": AT_RISK_GRACE_DAYS,
            "historical_cutoff": historical_cutoff.isoformat(),
            "cutoff_source": cutoff_source,
        },
        "duration_s": duration,
        "notes": notes,
        "errors": errors[:20],
    }
    logger.info(
        "cliff drain: terminal=%s fetched=%s remaining=%s convergence=%s "
        "(%s/run) at_risk_ahead=%s expiring=%s hist_only=%s cutoff=%s (%s) "
        "snapshots=%d skipped_dup=%d opening_set=%d in %.1fs",
        summary["terminal"],
        summary["fetched"],
        _format_capped_count(remaining.get("count"), bool(remaining.get("capped"))),
        conv.get("verdict"),
        conv.get("per_run"),
        _format_capped_count(at_risk.get("ahead"), bool(at_risk.get("ahead_capped"))),
        _format_capped_count(expiring, bool(at_risk.get("expiring_capped"))),
        _format_capped_count(historical_only, bool(at_risk.get("historical_capped"))),
        historical_cutoff.date().isoformat(),
        cutoff_source,
        run["snapshots_created"],
        run["snapshots_skipped_duplicate"],
        run["opening_probabilities_set"],
        duration,
    )
    if include_diagnostics:
        bands_map = (age_bands or {}).get("bands") or {}
        logger.info(
            "cliff drain diagnostics: age_bands=[0-%d:%s, %d-%d:%s, %d-%d:%s, %d-%d:%s] "
            "crossed_7d=[total=%s saved=%s zero_vol=%s pos_vol=%s unknown_vol=%s]",
            AT_RISK_AGE_DAYS - EARLY_LOOK_LEAD_DAYS,
            _format_band_count(bands_map, "young"),
            AT_RISK_AGE_DAYS - EARLY_LOOK_LEAD_DAYS,
            AT_RISK_AGE_DAYS,
            _format_band_count(bands_map, "early_look"),
            AT_RISK_AGE_DAYS,
            PROVABLY_PURGED_AGE_DAYS - AT_RISK_GRACE_DAYS,
            _format_band_count(bands_map, "at_risk_non_expiring"),
            PROVABLY_PURGED_AGE_DAYS - AT_RISK_GRACE_DAYS,
            PROVABLY_PURGED_AGE_DAYS,
            _format_band_count(bands_map, "at_risk_expiring"),
            crossed_7d.get("total_crossed"),
            crossed_7d.get("saved_history"),
            crossed_7d.get("unsaved_zero_volume"),
            crossed_7d.get("unsaved_positive_volume"),
            crossed_7d.get("unsaved_volume_unknown"),
        )
    for note in notes:
        logger.warning("cliff drain: %s", note)
    return summary


def _format_capped_count(count: Any, capped: bool) -> Any:
    """Render ``<count>+`` when a bounded count query stopped at its cap."""
    if count is None or not capped:
        return count
    return f"{count}+"


def _format_band_count(bands_map: dict[str, Any], band: str) -> Any:
    """Format an age-band entry with ``+`` when its count reached its cap."""
    entry = bands_map.get(band) or {}
    return _format_capped_count(entry.get("count"), bool(entry.get("capped")))


def _terminal(
    run: dict[str, int],
    exhausted: bool,
    checkpoint_ok: bool,
    errors: list[str],
    at_risk_expiring: Optional[int] = None,
    at_risk_cap_bound: bool = False,
    venue_halted: bool = False,
) -> str:
    """What actually happened — never "it returned" (gotcha #53).

    ``complete`` is reserved for a caught-up drain. A run that moved the
    watermark is ``partial``: real progress, not a finished job, and it must not
    read GREEN while a cohort is still expiring. A run that could not persist
    its watermark is ``failed`` even if it wrote snapshots, because the work it
    did will be done again and the progress it reports is fiction.

    ``failed`` is reserved for real failures (unpersisted watermark or an
    unhandled ``run_error``) so check-in alerts keep meaning a real fault.
    Expiring outcomes left ahead of a capped at-risk pass are a backlog rather
    than an unrecoverable loss because Kalshi's ``/historical/*`` archive still
    serves settled candles past the live cutoff (#14296), so that state ends
    ``partial`` rather than ``failed``.
    """
    if not checkpoint_ok:
        return "failed"
    if any(e.startswith("run_error") for e in errors):
        return "failed"
    if venue_halted:
        return "partial"
    if isinstance(at_risk_expiring, int) and at_risk_expiring > 0 and at_risk_cap_bound:
        return "partial"
    if exhausted and run["outcomes_seen"] == 0:
        return "complete"
    if run["outcomes_seen"] == 0:
        return "no_work"
    return "partial"


def _checkpoint(
    state: dict[str, Any], base: dict[str, int], run: dict[str, int]
) -> bool:
    """Fold this run's counters into the durable totals and persist.

    Totals are always ``base + run``, never ``state + run``. Checkpoints fire
    repeatedly within one run, so an accumulating write would count the same
    outcome once per checkpoint and inflate every number the operator reads.
    """
    for key, delta in run.items():
        state[key] = int(base.get(key) or 0) + int(delta)
    state["last_run_at"] = _now().isoformat()
    return save_state(state)


def _remaining_probe_timeout_s(
    probe_deadline: Optional[float], max_timeout_s: int
) -> int:
    """Seconds left inside a shared probe deadline, or ``0`` when exhausted."""
    cap = max(1, int(max_timeout_s))
    if probe_deadline is None:
        return cap
    rem = probe_deadline - _monotonic()
    if rem < 1.0:
        return 0
    return min(cap, int(rem))


def _empty_crossed_7d(error: str) -> dict[str, Any]:
    return {
        "window_days": CROSSED_LINE_WINDOW_DAYS,
        "total_crossed": None,
        "saved_history": None,
        "unsaved_zero_volume": None,
        "unsaved_positive_volume": None,
        "unsaved_volume_unknown": None,
        "error": error[:120],
    }


async def _count_remaining(
    state: dict[str, Any],
    timeout_s: int = TASK_PROBE_TIMEOUT_S,
    deadline: Optional[float] = None,
) -> dict[str, Any]:
    """How much of the window is still ahead of the watermark.

    Bounded, and honest about the bound: a capped count reported as a total is
    the silent-truncation failure this codebase keeps re-learning. ``timeout_s``
    is smaller on the admin path, where three of these in series used to add up
    past Heroku's 30s router cap and H12 the endpoint.
    """
    timeout_s = _remaining_probe_timeout_s(deadline, timeout_s)
    if timeout_s < 1:
        return {
            "count": None,
            "capped": False,
            "error": "count budget exhausted before remaining count",
        }
    try:
        # #4482: on the connection. These probes run a single statement and
        # never commit, so a `SET` would in fact hold — but the distinction is
        # invisible at the call site, and a probe that later grows a second
        # statement past a commit would lose its bound with no error. One way to
        # arm a budget, so there is nothing to get wrong.
        async with get_task_session(
            statement_timeout_ms=int(timeout_s) * 1000
        ) as session:
            value = (
                await session.execute(
                    text(_REMAINING_SQL),
                    {
                        "purge_days": PROVABLY_PURGED_AGE_DAYS,
                        "cap": _REMAINING_CAP,
                        **_cursor_params(state),
                    },
                )
            ).scalar()
            count = int(value or 0)
            return {
                "count": count,
                "capped": count >= _REMAINING_CAP,
                "cap": _REMAINING_CAP,
            }
    except Exception as exc:
        # An unmeasurable remaining count is reported as unmeasured, not as 0.
        logger.warning("cliff drain: remaining count failed: %s", exc)
        return {"count": None, "capped": False, "error": str(exc)[:120]}


async def _run_bounded_count(
    sql: str,
    params: dict[str, Any],
    timeout_s: int,
    label: str,
    deadline: Optional[float] = None,
) -> dict[str, Any]:
    """Run one single-statement bounded count probe cleanly."""
    timeout_s = _remaining_probe_timeout_s(deadline, timeout_s)
    if timeout_s < 1:
        return {
            "count": None,
            "capped": False,
            "error": f"budget exhausted before {label}",
        }
    try:
        async with get_task_session(
            statement_timeout_ms=int(timeout_s) * 1000
        ) as session:
            value = (await session.execute(text(sql), params)).scalar()
            count = int(value or 0)
            cap = int(params["cap"])
            return {"count": count, "capped": count >= cap, "cap": cap}
    except Exception as exc:
        logger.warning("cliff drain: %s failed: %s", label, exc)
        return {"count": None, "capped": False, "error": str(exc)[:120]}


async def _count_at_risk(
    state: dict[str, Any],
    timeout_s: int = TASK_PROBE_TIMEOUT_S,
    deadline: Optional[float] = None,
    live_cutoff: Optional[datetime] = None,
) -> dict[str, Any]:
    """Uncovered rows near Kalshi's live cutoff vs already historical-only.

    ``ahead`` counts uncovered outcomes ahead of the at-risk watermark still in
    the live-tier band ``[live_cutoff, live_upper)``.
    ``expiring_soon`` counts uncovered outcomes ahead of the watermark within
    ``AT_RISK_GRACE_DAYS`` of leaving the live tier.
    ``historical_only`` counts uncovered outcomes inside ``PROVABLY_PURGED_AGE_DAYS``
    that are already past ``live_cutoff`` (served via ``/historical/*``).

    Every unmeasured field is ``None`` on failure, never 0.
    """
    cursor_params = _at_risk_cursor_params(state)
    probe_deadline = deadline
    if probe_deadline is None and timeout_s <= PROGRESS_PROBE_TIMEOUT_S:
        probe_deadline = _monotonic() + float(timeout_s)

    now = _now()
    cutoff = (
        live_cutoff
        if live_cutoff is not None
        else now - timedelta(days=OBSERVED_HISTORICAL_CUTOFF_AGE_DAYS)
    )
    live_cutoff_ts, live_upper_ts, live_expiry_edge_ts = _live_at_risk_window(
        now, cutoff
    )

    expiring_res = await _run_bounded_count(
        _AT_RISK_EXPIRING_COUNT_SQL,
        {
            "purge_days": PROVABLY_PURGED_AGE_DAYS,
            "live_cutoff": live_cutoff_ts,
            "live_expiry_edge": live_expiry_edge_ts,
            "cap": _AT_RISK_COUNT_CAP,
            **cursor_params,
        },
        timeout_s=timeout_s,
        label="at-risk expiring count",
        deadline=probe_deadline,
    )

    ahead_res = await _run_bounded_count(
        _AT_RISK_AHEAD_COUNT_SQL,
        {
            "purge_days": PROVABLY_PURGED_AGE_DAYS,
            "live_cutoff": live_cutoff_ts,
            "live_upper": live_upper_ts,
            "cap": _AT_RISK_COUNT_CAP,
            **cursor_params,
        },
        timeout_s=timeout_s,
        label="at-risk ahead count",
        deadline=probe_deadline,
    )

    historical_res = await _run_bounded_count(
        _AT_RISK_HISTORICAL_COUNT_SQL,
        {
            "purge_days": PROVABLY_PURGED_AGE_DAYS,
            "live_cutoff": live_cutoff_ts,
            "cap": _AT_RISK_COUNT_CAP,
        },
        timeout_s=timeout_s,
        label="at-risk historical-only count",
        deadline=probe_deadline,
    )

    out: dict[str, Any] = {
        "ahead": ahead_res.get("count"),
        "expiring_soon": expiring_res.get("count"),
        "historical_only": historical_res.get("count"),
        "ahead_capped": bool(ahead_res.get("capped")),
        "ahead_cap": _AT_RISK_COUNT_CAP,
        "expiring_capped": bool(expiring_res.get("capped")),
        "expiring_cap": _AT_RISK_COUNT_CAP,
        "historical_capped": bool(historical_res.get("capped")),
        "historical_cap": _AT_RISK_COUNT_CAP,
        "grace_days": AT_RISK_GRACE_DAYS,
        "live_cutoff": live_cutoff_ts.isoformat(),
    }
    if expiring_res.get("error"):
        out["expiring_error"] = expiring_res["error"]
    if ahead_res.get("error"):
        out["ahead_error"] = ahead_res["error"]
    if historical_res.get("error"):
        out["historical_error"] = historical_res["error"]
    if expiring_res.get("error") and ahead_res.get("error"):
        out["error"] = ahead_res["error"]
    return out


async def _count_age_bands(
    timeout_s: int = TASK_PROBE_TIMEOUT_S,
    deadline: Optional[float] = None,
) -> dict[str, Any]:
    """Uncovered Kalshi outcomes by age band inside ``PROVABLY_PURGED_AGE_DAYS``.

    Stops immediately on the first band that fails or exhausts ``deadline``,
    leaving unrun bands ``None`` (never ``0``).
    """
    early_start = AT_RISK_AGE_DAYS - EARLY_LOOK_LEAD_DAYS
    expiry_edge = PROVABLY_PURGED_AGE_DAYS - AT_RISK_GRACE_DAYS
    specs = (
        ("young", 0, early_start),
        ("early_look", early_start, AT_RISK_AGE_DAYS),
        ("at_risk_non_expiring", AT_RISK_AGE_DAYS, expiry_edge),
        ("at_risk_expiring", expiry_edge, PROVABLY_PURGED_AGE_DAYS),
    )
    bands: dict[str, Any] = {}
    stopped_error: Optional[str] = None
    for name, min_d, max_d in specs:
        if stopped_error is not None:
            bands[name] = {
                "min_age_days": min_d,
                "max_age_days": max_d,
                "count": None,
                "capped": False,
                "cap": _AT_RISK_COUNT_CAP,
                "error": f"skipped after prior diagnostic failure: {stopped_error}"[:120],
            }
            continue
        res = await _run_bounded_count(
            _AGE_BAND_COUNT_SQL,
            {
                "min_age_days": min_d,
                "max_age_days": max_d,
                "cap": _AT_RISK_COUNT_CAP,
            },
            timeout_s=timeout_s,
            label=f"age band {name}",
            deadline=deadline,
        )
        entry: dict[str, Any] = {
            "min_age_days": min_d,
            "max_age_days": max_d,
            "count": res.get("count"),
            "capped": bool(res.get("capped")),
            "cap": _AT_RISK_COUNT_CAP,
        }
        if res.get("error"):
            entry["error"] = res["error"]
            stopped_error = res["error"]
        bands[name] = entry
    out: dict[str, Any] = {"bands": bands}
    if stopped_error is not None:
        out["stopped_early"] = True
    return out


async def _probe_row(
    sql: str, params: dict[str, Any], timeout_s: int
):
    """Run one single-row probe inside its own budgeted session."""
    async with get_task_session(
        statement_timeout_ms=int(timeout_s) * 1000
    ) as session:
        return (await session.execute(text(sql), params)).one()


async def _count_crossed_7d(
    timeout_s: int = TASK_PROBE_TIMEOUT_S,
    deadline: Optional[float] = None,
) -> dict[str, Any]:
    """Outcomes crossing ``PROVABLY_PURGED_AGE_DAYS`` in the last week (#14012 Item 4)."""
    eff_timeout = _remaining_probe_timeout_s(deadline, timeout_s)
    if eff_timeout < 1:
        return _empty_crossed_7d("count budget exhausted before crossed_7d")
    try:
        row = await _probe_row(
            _CROSSED_LINE_7D_SQL,
            {
                "window_start_days": (
                    PROVABLY_PURGED_AGE_DAYS + CROSSED_LINE_WINDOW_DAYS
                ),
                "purge_days": PROVABLY_PURGED_AGE_DAYS,
            },
            timeout_s=eff_timeout,
        )
        return {
            "window_days": CROSSED_LINE_WINDOW_DAYS,
            "total_crossed": int(row.total_crossed or 0),
            "saved_history": int(row.saved_history or 0),
            "unsaved_zero_volume": int(row.unsaved_zero_volume or 0),
            "unsaved_positive_volume": int(row.unsaved_positive_volume or 0),
            "unsaved_volume_unknown": int(row.unsaved_volume_unknown or 0),
        }
    except Exception as exc:
        logger.warning("cliff drain: crossed 7d count failed: %s", exc)
        return _empty_crossed_7d(str(exc))


def _candles_to_batch(
    candles: list[dict[str, Any]],
    *,
    outcome_id: int,
    historical: bool,
) -> list[dict[str, Any]]:
    """Normalize live or archive Kalshi candles into snapshot rows (0 < p < 1)."""
    batch: list[dict[str, Any]] = []
    for candle in candles:
        if historical:
            ts = candle.get("end_period_ts")
            if ts is None:
                ts = candle.get("t")
            prob, _ = archive_candle_price(candle)
        else:
            ts = candle.get("t")
            prob = candle.get("yes_price")
        if ts is None or prob is None:
            continue
        prob = float(prob)
        if prob <= 0 or prob >= 1:
            continue
        batch.append(
            {
                "outcome_id": outcome_id,
                "bookmaker": "kalshi",
                "probability": round(prob, 6),
                "last_price": round(prob, 4),
                "captured_at": datetime.fromtimestamp(ts, tz=timezone.utc),
            }
        )
    batch.sort(key=lambda row: row["captured_at"])
    return batch


async def _fetch_historical_candles(
    service: Any,
    ticker: str,
    *,
    start_ts: int,
    end_ts: int,
    deadline: Optional[float] = None,
) -> Optional[list[dict[str, Any]]]:
    """Fetch raw archive candles; 404 -> ``None``, single retry on 429."""
    for attempt in range(2):
        try:
            return await service.get_historical_market_candlesticks_raw(
                ticker=ticker,
                period_interval=60,
                start_ts=start_ts,
                end_ts=end_ts,
            )
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status == 404:
                return None
            if status == 429 and attempt == 0:
                if (
                    deadline is not None
                    and _monotonic() + HISTORICAL_429_RETRY_S >= deadline
                ):
                    raise
                await asyncio.sleep(HISTORICAL_429_RETRY_S)
                continue
            raise
    return None  # pragma: no cover - defensive


async def _try_historical_fallback(
    *,
    service: Any,
    ticker: str,
    outcome_id: int,
    start_ts: int,
    end_ts: int,
    run: dict[str, int],
    errors: list[str],
    deadline: Optional[float],
) -> Optional[list[dict[str, Any]]]:
    """Fallback to ``/historical/*`` when live lookup 404s; returns batch or None."""
    getter = getattr(service, "get_historical_market_candlesticks_raw", None)
    if not callable(getter):
        run["empty_purged"] = run.get("empty_purged", 0) + 1
        return None
    try:
        raw_candles = await _fetch_historical_candles(
            service, ticker, start_ts=start_ts, end_ts=end_ts, deadline=deadline
        )
    except Exception as exc:
        run["fetch_errors"] = run.get("fetch_errors", 0) + 1
        errors.append(f"{ticker}: hist fallback {str(exc)[:60]}")
        return None
    if raw_candles is None or not raw_candles:
        run["empty_purged"] = run.get("empty_purged", 0) + 1
        return None
    batch = _candles_to_batch(raw_candles, outcome_id=outcome_id, historical=True)
    if not batch:
        run["degenerate_candles"] = run.get("degenerate_candles", 0) + 1
        return None
    run["live_fallback_to_historical"] = (
        run.get("live_fallback_to_historical", 0) + 1
    )
    run["historical_tier_outcomes"] = run.get("historical_tier_outcomes", 0) + 1
    return batch


async def _try_live_fallback(
    *,
    service: Any,
    ticker: str,
    outcome_id: int,
    start_ts: int,
    end_ts: int,
    probe_empties: bool,
    run: dict[str, int],
    errors: list[str],
) -> tuple[str, Optional[list[dict[str, Any]]]]:
    """Fallback to live tier when archive 404s near ``historical_cutoff``.

    Returns ``(status, batch)`` where ``status`` is one of ``"batch"``,
    ``"error"``, ``"degenerate"``, ``"probed_empty"``, or ``"purged"``.
    """
    try:
        candles = await service.get_market_candlesticks(
            ticker=ticker,
            period_interval=60,
            start_ts=start_ts,
            end_ts=end_ts,
        )
    except Exception as exc:
        run["fetch_errors"] = run.get("fetch_errors", 0) + 1
        errors.append(f"{ticker}: live fallback {str(exc)[:60]}")
        return "error", None

    if not candles:
        if not probe_empties:
            run["empty_purged"] = run.get("empty_purged", 0) + 1
            return "purged", None
        try:
            market = await service.get_market(ticker)
        except Exception:
            run["empty_unprobed"] = run.get("empty_unprobed", 0) + 1
            return "probed_empty", None
        if market is not None:
            run["empty_present"] = run.get("empty_present", 0) + 1
            return "probed_empty", None
        run["empty_purged"] = run.get("empty_purged", 0) + 1
        return "probed_empty", None

    batch = _candles_to_batch(candles, outcome_id=outcome_id, historical=False)
    if not batch:
        run["degenerate_candles"] = run.get("degenerate_candles", 0) + 1
        return "degenerate", None
    run["historical_fallback_to_live"] = (
        run.get("historical_fallback_to_live", 0) + 1
    )
    run["live_tier_outcomes"] = run.get("live_tier_outcomes", 0) + 1
    return "batch", batch


class _LiveBatchFetcher:
    """Prefetch live-tier outcomes in Kalshi candlestick batches (#14884)."""

    def __init__(self, rows, service, historical_cutoff, deadline):
        self._rows = rows
        self._cutoff = (
            historical_cutoff.replace(tzinfo=timezone.utc)
            if historical_cutoff is not None and historical_cutoff.tzinfo is None
            else historical_cutoff
        )
        self._batch_fn = getattr(service, "get_market_candlesticks_batch", None)
        self._prefetched: dict[int, list[dict]] = {}
        self._fetched_up_to = -1
        self._batch_error: str | None = None

    def _is_live(self, res_dt: datetime) -> bool:
        return self._cutoff is None or res_dt >= self._cutoff

    async def get(
        self, idx: int, res_dt: datetime
    ) -> tuple[bool, list[dict] | None, str | None, bool]:
        """Return ``(batched, candles, error, fetched_now)`` for row ``idx``."""
        if not callable(self._batch_fn) or not self._is_live(res_dt):
            return False, None, None, False
        # `pop`: a row is asked for once, so a long run holds one batch of candles
        # at a time, not every batch it has read (#14296).
        if idx <= self._fetched_up_to:
            return True, self._prefetched.pop(idx, None), self._batch_error, False

        chunk: list[tuple[int, Any, int, int]] = []
        min_start: int | None = None
        max_end: int | None = None
        for j in range(idx, len(self._rows)):
            row = self._rows[j]
            r_dt = (
                row.resolution_date.replace(tzinfo=timezone.utc)
                if row.resolution_date.tzinfo is None
                else row.resolution_date
            )
            if not self._is_live(r_dt):
                break
            s_ts = int((r_dt - timedelta(days=LOOKBACK_DAYS)).timestamp())
            e_ts = int((r_dt + timedelta(days=1)).timestamp())
            cand_min = s_ts if min_start is None else min(min_start, s_ts)
            cand_max = e_ts if max_end is None else max(max_end, e_ts)
            periods = max(1, (cand_max - cand_min) // 3600 + 1)
            if chunk and (
                len(chunk) >= LIVE_CANDLE_BATCH_SIZE
                or periods * (len(chunk) + 1) > KALSHI_MAX_CANDLES_PER_REQUEST
            ):
                break
            chunk.append((j, row, s_ts, e_ts))
            min_start, max_end = cand_min, cand_max

        tickers = [r.ticker for _, r, _, _ in chunk]
        try:
            by_ticker = (
                await self._batch_fn(
                    tickers, period_interval=60, start_ts=min_start, end_ts=max_end
                )
                or {}
            )
        except Exception as exc:
            self._batch_error = str(exc)[:80]
            self._fetched_up_to = chunk[-1][0]
            return True, None, self._batch_error, True

        for j, r, s_ts, e_ts in chunk:
            raw = by_ticker.get(r.ticker) or []
            self._prefetched[j] = [
                c
                for c in raw
                if c.get("t") is None or s_ts <= int(c["t"]) <= e_ts
            ]
        self._fetched_up_to = chunk[-1][0]
        return True, self._prefetched.pop(idx, None), None, True


async def _drain_one(
    *,
    session,
    service,
    outcome_id: int,
    ticker: str,
    resolution_date: datetime,
    run: dict[str, int],
    errors: list[str],
    probe_empties: bool,
    historical_cutoff: Optional[datetime] = None,
    deadline: Optional[float] = None,
    prefetched_live_candles: Optional[list[dict]] = None,
) -> Optional[int]:
    """Fetch and store one outcome's history (live or historical tier).

    Returns the number of snapshots written, or ``None`` when an existence
    probe was spent disambiguating an empty answer (so the caller can budget
    them).
    """
    if resolution_date.tzinfo is None:
        resolution_date = resolution_date.replace(tzinfo=timezone.utc)

    # Anchor the window on the market's OWN settlement. The client default
    # (now-90d .. now) barely overlaps the life of a market that settled 80
    # days ago — which is precisely the cohort this rail exists for.
    start_ts = int((resolution_date - timedelta(days=LOOKBACK_DAYS)).timestamp())
    end_ts = int((resolution_date + timedelta(days=1)).timestamp())

    cutoff = historical_cutoff
    if cutoff is not None and cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=timezone.utc)
    use_historical = (
        cutoff is not None
        and resolution_date < cutoff
        and callable(getattr(service, "get_historical_market_candlesticks_raw", None))
    )

    if use_historical:
        run["historical_tier_outcomes"] = run.get("historical_tier_outcomes", 0) + 1
        try:
            raw_candles = await _fetch_historical_candles(
                service, ticker, start_ts=start_ts, end_ts=end_ts, deadline=deadline
            )
        except Exception as exc:
            run["fetch_errors"] = run.get("fetch_errors", 0) + 1
            errors.append(f"{ticker}: {str(exc)[:80]}")
            return 0
        if raw_candles is None:
            near_cutoff = (
                cutoff is not None
                and cutoff - resolution_date <= timedelta(days=HISTORICAL_TO_LIVE_FALLBACK_DAYS)
            )
            if not near_cutoff:
                run["empty_purged"] = run.get("empty_purged", 0) + 1
                return 0
            fb_status, fb_batch = await _try_live_fallback(
                service=service,
                ticker=ticker,
                outcome_id=outcome_id,
                start_ts=start_ts,
                end_ts=end_ts,
                probe_empties=probe_empties,
                run=run,
                errors=errors,
            )
            if fb_status == "probed_empty":
                return None
            if fb_status != "batch" or fb_batch is None:
                return 0
            batch = fb_batch
            used_historical_batch = False
        elif not raw_candles:
            run["empty_unprobed"] = run.get("empty_unprobed", 0) + 1
            return 0
        else:
            batch = _candles_to_batch(raw_candles, outcome_id=outcome_id, historical=True)
            if not batch:
                run["degenerate_candles"] = run.get("degenerate_candles", 0) + 1
                return 0
            used_historical_batch = True
    else:
        run["live_tier_outcomes"] = run.get("live_tier_outcomes", 0) + 1
        if prefetched_live_candles is not None:
            candles = prefetched_live_candles
        else:
            try:
                candles = await service.get_market_candlesticks(
                    ticker=ticker,
                    period_interval=60,
                    start_ts=start_ts,
                    end_ts=end_ts,
                )
            except Exception as exc:
                run["fetch_errors"] = run.get("fetch_errors", 0) + 1
                errors.append(f"{ticker}: {str(exc)[:80]}")
                return 0

        if not candles:
            # gotcha #53: an empty 200 is a response SHAPE, not a fact. Only the
            # market lookup — which returns None for 404 and only for 404 —
            # distinguishes "Kalshi deleted/archived this" from "this never traded".
            if not probe_empties:
                run["empty_unprobed"] = run.get("empty_unprobed", 0) + 1
                return 0
            try:
                market = await service.get_market(ticker)
            except Exception:
                run["empty_unprobed"] = run.get("empty_unprobed", 0) + 1
                return None
            if market is None:
                fallback_batch = await _try_historical_fallback(
                    service=service,
                    ticker=ticker,
                    outcome_id=outcome_id,
                    start_ts=start_ts,
                    end_ts=end_ts,
                    run=run,
                    errors=errors,
                    deadline=deadline,
                )
                if fallback_batch is None:
                    return None
                batch = fallback_batch
                used_historical_batch = True
            else:
                run["empty_present"] = run.get("empty_present", 0) + 1
                return None
        else:
            batch = _candles_to_batch(candles, outcome_id=outcome_id, historical=False)
            if not batch:
                # Candles came back and every one was degenerate (0 or 1).
                run["degenerate_candles"] = run.get("degenerate_candles", 0) + 1
                return 0
            used_historical_batch = False

    from app.utils.futures_snapshot_dedup import filter_new_snapshot_rows

    new_batch = await filter_new_snapshot_rows(session, batch)
    for i in range(0, len(new_batch), 100):
        stmt = pg_insert(FuturesOddsSnapshot).values(new_batch[i : i + 100])
        await session.execute(stmt.on_conflict_do_nothing())

    if new_batch:
        from app.services.futures_chart_cache import mark_futures_chart_cache_dirty

        await mark_futures_chart_cache_dirty(
            session,
            [outcome_id],
            earliest_ts=min(v["captured_at"] for v in new_batch),
        )

    run["snapshots_created"] = run.get("snapshots_created", 0) + len(new_batch)
    run["snapshots_skipped_duplicate"] = run.get("snapshots_skipped_duplicate", 0) + (
        len(batch) - len(new_batch)
    )
    run["outcomes_with_history"] = run.get("outcomes_with_history", 0) + 1
    if used_historical_batch:
        run["historical_tier_with_history"] = (
            run.get("historical_tier_with_history", 0) + 1
        )
    else:
        run["live_tier_with_history"] = run.get("live_tier_with_history", 0) + 1

    earliest = batch[0]
    opening_res = await session.execute(
        text(
            """
            UPDATE futures_outcomes
            SET opening_probability = :prob,
                opening_captured_at = :ts
            WHERE id = :id AND opening_probability IS NULL
            """
        ),
        {"prob": earliest["probability"], "ts": earliest["captured_at"], "id": outcome_id},
    )
    raw_opening_rc = getattr(opening_res, "rowcount", 0)
    if isinstance(raw_opening_rc, int) and not isinstance(raw_opening_rc, bool) and raw_opening_rc > 0:
        run["opening_probabilities_set"] = run.get("opening_probabilities_set", 0) + int(raw_opening_rc)
    return len(new_batch)


# --------------------------------------------------------------------------
# Progress, for a reader who is not running the task
# --------------------------------------------------------------------------


async def cliff_drain_progress() -> dict[str, Any]:
    """Fetched / remaining / at-risk / convergence, without running the drain.

    Every probe here is bounded by :data:`PROGRESS_PROBE_TIMEOUT_S`, and the
    sum of those bounds is deliberately under Heroku's 30s router cap. The
    previous shape gave two sequential probes 25s EACH — a worst case of ~50s
    against a 30s hard cap, so once both halves were slow the endpoint could
    not succeed at all and this issue's own instrument went dark (#1892 §2).
    A slow probe now degrades to its own ``error`` field while the rest of the
    payload still answers, which is the difference between a partial reading
    and no reading.
    """
    state = load_state()
    remaining = await _count_remaining(state, timeout_s=PROGRESS_PROBE_TIMEOUT_S)
    at_risk = await _count_at_risk(state, timeout_s=PROGRESS_PROBE_TIMEOUT_S)
    cohort = await _cohort_census(timeout_s=PROGRESS_PROBE_TIMEOUT_S)
    return {
        "state": state,
        "fetched": state.get("outcomes_seen") or 0,
        "remaining": remaining,
        "at_risk": at_risk,
        "convergence": convergence(state.get("history") or []),
        "cohort": cohort,
        "window": {
            "floor_days": PROVABLY_PURGED_AGE_DAYS,
            "at_risk_days": AT_RISK_AGE_DAYS,
            "grace_days": AT_RISK_GRACE_DAYS,
            "live_cutoff": at_risk.get("live_cutoff"),
        },
        "note": (
            "`remaining` counts what is AHEAD of the watermark inside the "
            "retention window. Outcomes behind it were examined, whether or not "
            "they yielded history — that is what makes this a drain and not a "
            "rescan. `at_risk` tracks uncovered outcomes nearing `window.live_cutoff` "
            "(still on live `/markets/*`) separately from `at_risk.historical_only` "
            "(past cutoff inside `floor_days`, recoverable via `/historical/*`)."
        ),
    }


_CENSUS_SQL = """
    WITH matched_markets AS MATERIALIZED (
        SELECT fm.id, fm.resolution_date
        FROM futures_markets fm
        WHERE fm.source = 'kalshi'
          AND fm.status = 'resolved'
          AND fm.resolution_date IS NOT NULL
    )
    SELECT
        count(*) FILTER (
            WHERE fm.resolution_date >= now() - make_interval(days => :purge_days)
        ) AS inside_window,
        count(*) FILTER (
            WHERE fm.resolution_date >= now() - make_interval(days => :purge_days)
              AND fm.resolution_date <  now() - make_interval(days => :at_risk_days)
        ) AS at_risk,
        count(*) FILTER (
            WHERE fm.resolution_date < now() - make_interval(days => :purge_days)
        ) AS past_cliff
    FROM matched_markets fm
    CROSS JOIN LATERAL (
        SELECT fo.id
        FROM futures_outcomes fo
        WHERE fo.market_id = fm.id
          AND fo.external_id IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM futures_odds_snapshots fos
              WHERE fos.outcome_id = fo.id
          )
    ) sub
"""


async def _cohort_census(timeout_s: int = TASK_PROBE_TIMEOUT_S) -> dict[str, Any]:
    try:
        row = await _probe_row(
            _CENSUS_SQL,
            {
                "purge_days": PROVABLY_PURGED_AGE_DAYS,
                "at_risk_days": AT_RISK_AGE_DAYS,
            },
            timeout_s=timeout_s,
        )
        return {
            "inside_window": int(row.inside_window or 0),
            "at_risk": int(row.at_risk or 0),
            "past_cliff": int(row.past_cliff or 0),
        }
    except Exception as exc:
        logger.warning("cliff drain: census failed: %s", exc)
        return {"error": str(exc)[:120]}
