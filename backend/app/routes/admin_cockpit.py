"""Alex Cockpit — a single read-only landing view for /admin (L2-102).

One payload, three groups, so Alex can (a) get a quick view of site issues,
(b) see what work is waiting on his judgment, and (c) knock out quick human-eval
decisions where his call is highly leveraged.

This route is intentionally READ-ONLY and reuses existing internals instead of
recomputing anything expensive:
  - Site health tiles read the warm Redis snapshots the L2-90 precompute beats
    already keep fresh (link rate, grid audit) plus a couple of cheap COUNT/MAX
    queries (queue depth, creation freshness).
  - "Waiting on you" uses the GitHub API when a server-side token exists, else a
    static fallback of the known standing items (per memory: GITHUB_TOKEN is
    unset on Heroku, so the fallback is the normal production path).
  - The quick-eval queue counts pending ``llm_proposed_*`` review rows (same
    semantics as ``/admin/label-pass/pending``) plus new bug reports; inline
    accept/reject on the frontend posts to the existing ``/label-pass/verdict``.

The whole payload is cached in Redis for 5 minutes.
"""

import json as _json
import logging
import os
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    BugReport,
    DiscoverLabelEvalRun,
    DiscoverReviewDecision,
    Event,
    FuturesMarket,
)
from app.routes.admin_utils import _check_admin_secret
from app.services import get_db
from app.utils import health_reads
from app.utils.owner_words import (
    check_words,
    flow_words,
    job_words,
    times_in_a_row,
    trouble_words,
    unread,
    unread_words,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["Admin Cockpit"])

_CACHE_KEY = "bainluck:admin:cockpit"
_CACHE_TTL = 300  # 5 minutes

# What "Waiting on you" shows when this server cannot ask GitHub. It used to name three
# tasks by hand, and two of them had been closed for weeks while the page went on asking
# for them. A hand-kept list goes out of date in silence, so this is one link to the list
# that is kept (#16470) and never a task of its own.
_WAITING_FALLBACK = [
    {
        "ref": "#16470",
        "title": "Everything that waits only on you, in one list",
        "action": "Open your list on GitHub. This page could not read it from here.",
        "url": "https://github.com/alexander-bain/bainluck/issues/16470",
    },
]


# L2-104 honesty pass: known context for RED health sub-signals, so a tracked or
# expected RED never reads as a fresh four-alarm fire. Keyed by (tile_key,
# sub_label). Anything RED and ABSENT here is a genuine untracked alarm — the
# frontend renders that state distinctly.
_RED_CONTEXT: dict[tuple[str, str], dict] = {
    ("grid_health", "nba"): {
        "kind": "tracked",
        "ref": "#1059",
        "note": "NBA-Kalshi degenerate mapping",
        "url": "https://github.com/alexander-bain/bainluck/issues/1059",
    },
    ("grid_health", "golf"): {
        "kind": "artifact",
        "note": "pre-tournament illiquidity, expected",
    },
}


def _status_from_pct(pct: float | None, *, green: float, amber: float) -> str:
    """Green/amber/red band for a higher-is-better percentage."""
    if pct is None:
        return "unknown"
    if pct >= green:
        return "green"
    if pct >= amber:
        return "amber"
    return "red"


def _red_sub_context(tile_key: str, label: str, value: str) -> dict:
    """Annotate a RED sub-signal as tracked / known-artifact / untracked.

    A RED that is neither tracked (an open issue) nor a known artifact is the
    only genuine four-alarm state; the frontend surfaces ``untracked`` distinctly.
    """
    ctx = _RED_CONTEXT.get((tile_key, label))
    if ctx is None:
        return {
            "label": label,
            "value": value,
            "kind": "untracked",
            "note": None,
            "ref": None,
            "url": None,
        }
    return {
        "label": label,
        "value": value,
        "kind": ctx["kind"],
        "note": ctx.get("note"),
        "ref": ctx.get("ref"),
        "url": ctx.get("url"),
    }


def _hours_since(dt: datetime | None) -> float | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return round((datetime.now(timezone.utc) - dt).total_seconds() / 3600.0, 1)


def _as_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_iso(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None


# L2-105 autopilot visibility: scheduled beats that silently stop firing are
# invisible until someone digs. r178 found ``calibration_prices`` had ZERO
# scheduled fires for weeks (it kept missing its 6-hourly slot under background-
# worker contention) while occasional manual triggers masked it. Task metrics have
# NO scheduled-vs-manual flag, so successes_24h vs the beat's cadence
# (``expected_24h``) is the honest proxy: fewer runs than the cadence reads AMBER even
# when the last run was recent, which is exactly the r178 "only-manual" signature.
#
# ``fresh_hours`` and ``stale_hours`` are the two edges, both in hours since the last
# SUCCESS: green up to and including the first, amber up to and including the second,
# red after it. A job has to be allowed its whole cadence plus the time a run takes
# before it is anything but green; ``TestScheduleTextMatchesCrontab`` holds both edges
# against the real crontab, so a job that changes cadence cannot leave its tile behind.
_AUTOPILOT_BEATS = [
    {
        "label": "calibration_prices",  # metric label from _tracked_run (NOT the beat name)
        "display": "Calibration prices (every 6 hours)",
        "schedule": "every 6h (02/08/14/20:10 UTC)",
        "expected_24h": 4,
        "fresh_hours": 6.5,
        "stale_hours": 8,  # 6h cadence → >8h means a scheduled slot was missed
        "rescued_field": "rescued",
        "count_words": "prices filled in",
        "href": "/admin",
    },
    {
        "label": "backfill_combat_wps",
        "display": "Fight charts (daily)",
        "schedule": "daily 09:50 UTC",
        "expected_24h": 1,
        "fresh_hours": 26,
        "stale_hours": 28,  # daily → allow slack past 24h before RED
        "rescued_field": "written",
        "count_words": "readings filled in",
        "first_fire": "2026-07-14T09:50:00+00:00",
        "href": "/admin",
    },
    {
        # The missing-run alert for the calibration rebuild (#5001). The rebuild ran every
        # hour until Nov 16 2026 and has run once a day at 12:15 UTC since (215-B, #14845).
        # This tile kept the hourly cadence for six weeks after that, so it was red for 22
        # hours of every healthy day.
        #
        # It keys on the metric label `_tracked_run` writes, not on the beat, so it stays
        # true whichever process runs the rebuild (`scripts/run_calibration_hourly.py`
        # calls `_tracked_run` with the same label).
        #
        # One missed day is amber. Two is red, and 50 h is also how long the page's cached
        # answer lives (`_MAIN_CACHE_TTL`), so red is the point where a reader is affected.
        #
        # No `rescued_field`: this build reports through a nested `phase_ledger`
        # and has no top-level count to show. See `_autopilot_tile`.
        "label": "precompute_calibration_main",  # metric label, NOT the beat name
        "display": "Calibration rebuild (daily)",
        "schedule": "daily 12:15 UTC",
        "expected_24h": 1,
        "fresh_hours": 26,
        "stale_hours": 50,
        "href": "/admin",
    },
]


#: The same next step for every tile about a background job.
_SEE_TASKS = "The task table further down this page shows each job's last good run."


def _cadence(expected_24h: int | None) -> str:
    """``1`` is "once a day", ``4`` is "every 6 hours"."""
    if not expected_24h or expected_24h == 1:
        return "once a day"
    return f"every {24 // expected_24h} hours"


def _runs_due(window_s: float | None, expected: int | None, fresh_hours: float) -> int | None:
    """How many good runs a healthy job has on its counter. None when that can't be said.

    ``successes_24h`` is not the last 24 hours. The counter opens at a run, lives for 24
    hours and then starts again at 1, so it has to be judged against its own age. Half an
    hour after it starts again a perfect 6-hourly job has 1, and 1 is all that was due.

    A once-a-day job is never judged this way: the age of its last run is the whole answer.
    """
    if not expected or expected <= 1 or window_s is None:
        return None
    every = 24 / expected
    late_allowed = fresh_hours - every
    return 1 + int(max(0.0, window_s / 3600 - late_allowed) // every)


def _runs_words(
    good: int | None, due: int | None, window_s: float | None, hrs: float | None
) -> str | None:
    """"2 of 3 runs in the last 13h00m", over the time that was really counted."""
    if good is None:
        return "no runs counted in the last day"
    if good == 0:
        # An empty counter under a recent run has only just started again.
        return None if hrs is not None and hrs <= 24 else "no good run in the last day"
    of = f" of {due}" if due is not None and good <= due else ""
    runs = "run" if (due if of else good) == 1 else "runs"
    counted = window_s is not None and window_s < 23 * 3600
    return f"{good}{of} {runs} in the last {_fmt_duration(window_s) if counted else 'day'}"


def _autopilot_tile(beat: dict, metrics: dict) -> dict:
    """Site-health tile for one scheduled beat (age of the last run, runs counted).

    Pure over ``metrics`` (a ``get_task_metrics`` dict) so it unit-tests without
    Redis. What it says, first match wins:

    ==============================  =======  =======================================
    the record                      colour   value
    ==============================  =======  =======================================
    could not be read               unknown  a dash, and why
    no run yet, first one is later  unknown  a dash, and when
    a good run, older than stale    red      its age
    a good run, older than fresh    amber    its age
    a good run, fewer than were due amber    its age (the r178 "only-manual" case)
    a good run                      green    its age
    failures only                   red      "failing ×N" or "failing (Nh ago)"
    cut-off runs only               red      "incomplete (Nh ago)"
    starts only                     red      "started (Nh ago)"
    nothing                         red      "never ran"
    ==============================  =======  =======================================
    """
    label = beat["label"]
    key = f"autopilot:{label}"
    words = job_words(label)
    if unread(metrics):
        # Not "never ran": nobody could look.
        return {
            "key": key,
            "label": beat["display"],
            "value": "—",
            "numeric": None,
            "status": "unknown",
            "detail": "This job's record could not be read, so nothing is known about it right now.",
            "href": beat["href"],
        }

    last_dt = _parse_iso(metrics.get("last_success_at"))
    hrs = _hours_since(last_dt)
    successes = _as_int(metrics.get("successes_24h"))
    failures = _as_int(metrics.get("failures_24h")) or 0
    incompletes = _as_int(metrics.get("incompletes_24h")) or 0
    starts = _as_int(metrics.get("starts_24h")) or 0
    consec = _as_int(metrics.get("consecutive_failures")) or 0
    fail_dt = _parse_iso(metrics.get("last_failure_at"))
    inc_dt = _parse_iso(metrics.get("last_incomplete_at"))
    start_dt = _parse_iso(metrics.get("last_started_at"))
    fail_hrs = _hours_since(fail_dt)
    inc_hrs = _hours_since(inc_dt)
    start_hrs = _hours_since(start_dt)
    summary = metrics.get("last_result_summary")
    # `rescued_field` is OPTIONAL (#5001). It names a top-level count in the
    # task's own summary, and not every beat worth a tile has one:
    # `precompute_calibration_main` reports through a NESTED `phase_ledger`, so
    # any top-level name invented for it would read `None` forever and render a
    # detail bit that is silently always absent. A tile with no rescued count is
    # honest; a tile with a rescued count that can never populate is not.
    rescued_field = beat.get("rescued_field")
    rescued = (
        summary.get(rescued_field)
        if rescued_field and isinstance(summary, dict)
        else None
    )
    expected = beat.get("expected_24h")
    fresh = beat["fresh_hours"]
    stale = beat["stale_hours"]
    window_s = metrics.get("successes_window_s")

    has_failure_evidence = fail_dt is not None or failures > 0 or consec > 0
    has_incomplete_evidence = inc_dt is not None or incompletes > 0
    has_start_evidence = start_dt is not None or starts > 0
    has_any_run_evidence = (
        last_dt is not None
        or has_failure_evidence
        or has_incomplete_evidence
        or has_start_evidence
    )

    # Pre-first-fire: a beat scheduled to begin later isn't broken — it's pending.
    first_fire = _parse_iso(beat.get("first_fire"))
    if not has_any_run_evidence and first_fire is not None and first_fire > datetime.now(timezone.utc):
        return {
            "key": key,
            "label": beat["display"],
            "value": "—",
            "numeric": None,
            "status": "unknown",
            "detail": (
                f"Waiting for its first run · {beat['schedule']} · "
                f"starts {first_fire.strftime('%b %d %H:%MZ')}"
            ),
            "href": beat["href"],
        }

    due = _runs_due(window_s, expected, fresh)
    # An empty counter has just started again. The age of the last run judges that moment.
    missed = bool(due and successes and successes < due)
    if hrs is None or hrs > stale:
        status = "red"
    elif hrs > fresh or missed:
        status = "amber"
    else:
        status = "green"

    counted = _runs_words(successes, due, window_s, hrs)
    detail_bits = [beat["schedule"]] + ([counted] if counted else [])
    if failures > 0:
        detail_bits.append(f"{failures} failed in the last day")
    if incompletes > 0:
        detail_bits.append(f"{incompletes} stopped early in the last day")
    if consec > 0 and (hrs is None or hrs > stale or consec >= 2):
        detail_bits.append(times_in_a_row(consec))
    if rescued is not None:
        detail_bits.append(f"{rescued} {beat.get('count_words') or 'done'}")

    # Never say "never ran" when the record proves that it does run, and fails or stops
    # early instead of finishing.
    plain = None
    if hrs is not None:
        value = f"{hrs}h ago"
        if hrs > fresh:
            plain = f"{words} last finished {hrs} hours ago. It should run {_cadence(expected)}."
        elif missed:
            plain = (
                f"{words} finished {successes} of the {due} runs due in the last "
                f"{_fmt_duration(window_s)}, so some runs are being missed."
            )
    elif has_failure_evidence:
        if consec > 0:
            value = f"failing ×{consec}"
        elif fail_hrs is not None:
            value = f"failing ({fail_hrs}h ago)"
        else:
            value = "failing"
        plain = f"{words} {times_in_a_row(consec)}, and has no good run on record."
    elif has_incomplete_evidence:
        value = f"incomplete ({inc_hrs}h ago)" if inc_hrs is not None else "incomplete"
        plain = f"{words} stopped before it was done last time, and has no good run on record."
    elif has_start_evidence:
        value = f"started ({start_hrs}h ago)" if start_hrs is not None else "started"
        plain = f"{words} has started, but it has not finished yet."
    else:
        # A record is kept for two days after the job last did anything.
        value = "never ran"
        plain = f"{words} has not run in the last two days."

    return {
        "key": key,
        "label": beat["display"],
        "value": value,
        "numeric": hrs,
        "status": status,
        "detail": " · ".join(detail_bits),
        "plain": plain,
        "next_step": _SEE_TASKS if plain else None,
        "href": beat["href"],
    }


def _feed_quality_empty_detail(eval_row) -> str:
    """Honest empty-state text for the feed boring-rate tile (L2-106).

    The metric comes from the daily human-label gold-set eval
    (``snapshot_discover_label_eval_run`` — the 09:55 UTC background beat), which
    scores recent ``RankingJudgment`` labels. The tile reads "—" in two distinct
    cases; name which one so it never looks like a broken pipeline:

      - no run row at all → the beat hasn't written one yet (e.g. hasn't fired
        since the last deploy) OR there are no human labels to score;
      - a run exists but ``boring_rate`` is null → the beat ran but scored zero
        graded labels in its window.

    Both are fixed the same way — grade markets in Discover Quality — so the text
    points there (the tile's ``href``). Display-shaping only; no scheduling.
    """
    if eval_row is None:
        return (
            "Nothing scored yet. Every day at 09:55 UTC a job scores Discover against "
            "your grades. Grade some markets in Discover Quality to give it something "
            "to score."
        )
    captured_age = _hours_since(getattr(eval_row, "captured_at", None))
    age_str = f"{captured_age}h ago" if captured_age is not None else "recently"
    return (
        f"The last score ran {age_str} and found no grades from you. Grade some "
        "markets in Discover Quality to fill this in."
    )


_GH_ISSUE_URL = "https://github.com/alexander-bain/bainluck/issues/{}"

# The Schedule Sentinel's own ``GREEN_UNVERIFIED``. Duplicated as a literal rather
# than imported because ``app.routes.*`` importing ``app.tasks.*`` at module scope
# pulls the Celery app into every web request path. The duplication is bounded by
# a test that asserts this string still equals ``schedule_sentinel.GREEN_UNVERIFIED``
# — a copied constant with no equality test is how a tile silently stops matching
# the verdict it renders.
_SCHEDULE_GREEN_UNVERIFIED = "green_unverified"
# The Grid Sentinel's own ``GREEN_UNVERIFIED``, copied for the same reason and bounded by
# the same kind of test.
_GRID_GREEN_UNVERIFIED = "green_unverified"


def _flow_sentinel_group() -> dict:
    """Per-flow pass/fail from the last Flow Sentinel run (#1078 / Queue #185).

    Reads the scorecard the sentinel persists at ``bainluck:flow_sentinel:last``
    (14d TTL, ``GET /api/admin/flow-sentinel/run`` also writes it) and shapes it
    for the cockpit: an overall banded status plus one row per flow, each linked
    to the issue the sentinel filed for it (if any). Pure display — it never
    re-runs the flows. RED if any flow failed; AMBER if none failed but one was
    skipped (e.g. event_completeness idles in the summer offseason); GREEN when
    every flow that ran passed; UNKNOWN before the first run is cached.
    """
    read = _read_state("bainluck:flow_sentinel:last")
    if read.degraded:
        # Unreadable is UNKNOWN-with-cause, not "hasn't run yet" — the operator
        # needs to know the difference before trusting any other tile.
        return _unknown_group(read, "The page tests", {"per_flow": []})
    raw = read.value if read.ok else None
    if not raw or raw.get("status") == "no_run_cached" or "scorecard" not in raw:
        return {
            "status": "unknown",
            "unreadable": False,
            "detail": "No result yet. The page tests run every day at 07:10 UTC.",
            "generated_at": None,
            "per_flow": [],
        }

    scorecard = raw.get("scorecard") or {}
    per_flow = scorecard.get("per_flow") or []

    # flow → the issue this run filed/commented on (so a failing tile links out).
    filed_by_flow: dict[str, int] = {}
    for f in raw.get("filed") or []:
        if isinstance(f, dict) and f.get("issue") and f.get("flow"):
            try:
                filed_by_flow[str(f["flow"])] = int(f["issue"])
            except (TypeError, ValueError):
                continue

    rows: list[dict] = []
    for pf in per_flow:
        if not isinstance(pf, dict):
            continue
        flow = str(pf.get("flow") or "?")
        passed = bool(pf.get("passed"))
        # #1494: `unknown` is the explicit "could not measure" flag. Older
        # cached payloads only carry `skipped`, so both are honoured — an
        # unmeasurable flow renders AMBER, never GREEN.
        skipped = bool(pf.get("skipped")) or bool(pf.get("unknown"))
        flow_status = "amber" if skipped else ("green" if passed else "red")
        issue = filed_by_flow.get(flow)
        rows.append(
            {
                "flow": flow,
                "plain": flow_words(flow),
                "passed": passed,
                "skipped": skipped,
                "checked": pf.get("checked"),
                "failing": pf.get("failing"),
                "status": flow_status,
                "issue": issue,
                "issue_url": _GH_ISSUE_URL.format(issue) if issue else None,
            }
        )

    failed = scorecard.get("flows_failed") or 0
    if failed:
        overall = "red"
    elif any(r["skipped"] for r in rows):
        overall = "amber"
    elif rows:
        overall = "green"
    else:
        overall = "unknown"

    return {
        "status": overall,
        "mode": raw.get("mode"),
        "flows_total": scorecard.get("flows_total"),
        "flows_passed": scorecard.get("flows_passed"),
        "flows_failed": failed,
        "duration_seconds": raw.get("duration_seconds"),
        # #232/Queue #234 Item 3: pass through the sentinel's own run stamp so the
        # cockpit renders per-sentinel age ("ran 6h ago") instead of age=None. The
        # sentinel persists generated_at in its cached payload (#232); None only
        # during the deploy-transition window before the first post-#232 run.
        "generated_at": raw.get("generated_at"),
        "per_flow": rows,
    }


def _grid_sentinel_group() -> dict | None:
    """Per-league grid VERDICT from the last Grid Sentinel run (Queue #196).

    Reads the scorecard the sentinel persists at ``bainluck:grid_sentinel:last``
    (14d TTL; ``POST /api/admin/grid-sentinel/run`` also writes it) and shapes it
    for the grid tile. The whole point (the mlb-66 lesson): a grid's tile status
    is its VERDICT — RED only when a REAL defect survives the artifact registry —
    not the raw penalty score, which cried wolf on blend-hidden source
    disagreement. The colour is the sentinel's own verdict:

    * RED: a league has a real defect.
    * AMBER: no real defect, but a check could not run, so "no errors" is not proven
      (LAT-P017). That includes a run that stopped before it reached every league.
    * GREEN: every check ran and found no real defect.

    Two kinds of finding are counted and never change the colour, because the sentinel
    itself calls a league green with them: WATCH (sources that disagree behind the blend,
    L2-157) and EXPLAINED (known and expected, such as an empty cell out of season). The
    tile used to turn AMBER for an explained finding while its own text said "no real
    defects" and every league said green. Returns None (not a stale tile) before the first
    run is cached, so the caller falls back to the raw audit score.

    C102: that fallback is legitimate ONLY for a genuine never-run. When the
    verdict cannot be READ, this returns an explicit unreadable group instead of
    None, because the legacy raw score is documented in this very file as
    non-authoritative — colouring a tile GREEN from it during a Redis outage is
    the false-green this queue exists to kill."""
    read = _read_state("bainluck:grid_sentinel:last")
    if read.degraded:
        return _unknown_group(read, "The grid check", {"per_league": []})
    raw = read.value if read.ok else None
    if not raw or "scorecard" not in raw:
        return None
    per = (raw.get("scorecard") or {}).get("per_league") or []
    if not per:
        return None

    filed_by_league: dict[str, int] = {}
    for f in raw.get("filed") or []:
        if isinstance(f, dict) and f.get("issue") and f.get("league"):
            try:
                filed_by_league[str(f["league"])] = int(f["issue"])
            except (TypeError, ValueError):
                continue

    rows = []
    any_real = False
    # A run that hit its deadline lists the leagues it reached and says where it stopped.
    stopped_early = any(
        isinstance(err, dict) and err.get("deadline") for err in raw.get("errors") or []
    )
    any_unverified = stopped_early
    for lg in per:
        if not isinstance(lg, dict):
            continue
        real = int(lg.get("real_defects") or 0)
        if not real and lg.get("verdict") == "red":
            real = 1  # never paint over the sentinel's own red
        arts = int(lg.get("explained_artifacts") or 0)
        watch = int(lg.get("watch") or 0)
        # LAT-P017 (#1608): the tile recomputed its own status from real_defects
        # alone, so a league whose freshness self-check never ran still rendered
        # a clean green here even once the sentinel itself stopped claiming one.
        # A skipped check is AMBER: not a REAL defect (so "RED means REAL"
        # holds), but not something we are entitled to call green either.
        skipped = list(lg.get("checks_skipped") or [])
        unverified = bool(skipped) or lg.get("verdict") == _GRID_GREEN_UNVERIFIED
        any_real = any_real or real > 0
        any_unverified = any_unverified or unverified
        league = str(lg.get("league") or "?")
        issue = filed_by_league.get(league)
        rows.append({
            "league": league,
            "verdict": lg.get("verdict"),
            "phase": lg.get("phase"),
            "real_defects": real,
            "explained_artifacts": arts,
            "watch": watch,
            "checks_skipped": skipped,
            "status": "red" if real else "amber" if unverified else "green",
            "issue": issue,
            "issue_url": _GH_ISSUE_URL.format(issue) if issue else None,
        })

    overall = "red" if any_real else "amber" if any_unverified else "green"
    return {
        "status": overall,
        "mode": raw.get("mode"),
        "leagues_total": (raw.get("scorecard") or {}).get("leagues_total"),
        "leagues_red": (raw.get("scorecard") or {}).get("leagues_red"),
        # L2-157: total blend-hidden watch items across leagues — surfaced as a
        # count on a GREEN tile instead of misreading as amber "trouble".
        "watch_total": sum(r["watch"] for r in rows),
        "explained_total": sum(r["explained_artifacts"] for r in rows),
        "stopped_early": stopped_early,
        "duration_seconds": raw.get("duration_seconds"),
        # #232/Queue #234 Item 3: per-sentinel run stamp (see _flow_sentinel_group).
        "generated_at": raw.get("generated_at"),
        "per_league": rows,
    }


def _league_words(league: str) -> str:
    """``nba`` is NBA; ``golf`` stays a word."""
    return league.upper() if len(league) <= 4 and league != "golf" else league


def _grid_words(group: dict) -> tuple[str, str]:
    """``(value, detail)`` for the grid tile, in words.

    The raw 0-to-100 audit average used to be pasted on the end. It counts sources that
    disagree behind the blend, so it sits well under 100 on a grid with nothing wrong, and
    nobody could say what it was asking for. It stays in the payload, off the tile.
    """
    rows = group["per_league"]
    reds = [r for r in rows if r["status"] == "red"]
    unsure = [r for r in rows if r["status"] == "amber"]
    ran = _hours_since(_parse_iso(group.get("generated_at")))
    checked = f" Checked {ran}h ago." if ran is not None else ""
    if reds:
        total = sum(r["real_defects"] for r in reds)
        named = ", ".join(f"{_league_words(r['league'])} ({r['real_defects']})" for r in reds)
        return (
            f"{total} {'error' if total == 1 else 'errors'}",
            f"Real errors in the playoff grids: {named}.{checked}",
        )
    if group["status"] == "amber":
        who = ", ".join(_league_words(r["league"]) for r in unsure)
        what = f"{who} could not be fully checked" if who else "the check stopped early"
        return "Not fully checked", f"No errors found, but {what}.{checked}"
    named = ", ".join(_league_words(r["league"]) for r in rows)
    expected = (group.get("watch_total") or 0) + (group.get("explained_total") or 0)
    note = (
        f" {expected} small {'difference' if expected == 1 else 'differences'}, all expected."
        if expected
        else ""
    )
    return "All clear", f"No errors in the playoff grids: {named}.{note}{checked}"


def _schedule_sentinel_group() -> dict | None:
    """Schedule-completeness VERDICT as a cockpit tile (#1796, Queue 342).

    Reads the scorecard the Schedule Sentinel persists at
    ``bainluck:schedule_sentinel:last`` and shapes it for the tile. Two rules make
    this tile different from its siblings, and both come straight from the issue:

    * **The badge is "N of M leagues have a truth source", never a bare
      percentage.** A completeness check over a league it cannot measure has
      measured nothing, and rendering that as a share silently launders the gap
      into a score. ``coverage_label`` is passed through verbatim.
    * **NOT_COVERED is its own state — it is not green.** Silently scoring an
      uncovered league green is the failure mode #1796 was filed about; repeating
      it on the tile would be the same bug wearing a new hat.

    RED if any covered league has REAL defects; AMBER if a covered league could
    not be fully verified (a truth read failed) or any league is uncovered; GREEN
    only when every covered league reconciles clean. WATCH items (partial-by-design
    MISSING, unlinked FKs, result-less EXTRA rows) never escalate the tile —
    they surface as a count, per the L2-157 lesson. Returns None before the first
    run is cached, and an explicit unreadable group when the verdict cannot be
    READ (C102 — a tile must not borrow green from an outage)."""
    read = _read_state("bainluck:schedule_sentinel:last")
    if read.degraded:
        return _unknown_group(read, "The schedule check", {"per_league": []})
    raw = read.value if read.ok else None
    if not raw or "scorecard" not in raw:
        return None
    scorecard = raw.get("scorecard") or {}
    per = scorecard.get("per_league") or []
    if not per:
        return None

    filed_by_league: dict[str, int] = {}
    for f in raw.get("filed") or []:
        if isinstance(f, dict) and f.get("issue") and f.get("league"):
            try:
                filed_by_league[str(f["league"])] = int(f["issue"])
            except (TypeError, ValueError):
                continue

    rows = []
    any_real = False
    any_unverified = False
    any_uncovered = False
    for lg in per:
        if not isinstance(lg, dict):
            continue
        verdict = str(lg.get("verdict") or "")
        real = int(lg.get("real_defects") or 0)
        watch = int(lg.get("watch") or 0)
        covered = bool(lg.get("covered"))
        # Codex C-SEN-2 specimen 4: this read ONLY `days_unverified` — the list of
        # days whose truth FETCH failed. A league the sentinel itself scored
        # `green_unverified` because its PAIRINGS could not be dereferenced has an
        # empty `days_unverified`, so the tile rendered it green and the verdict
        # string sitting right beside it was carried through and never consulted.
        #
        # All three are read now, and deliberately so: the verdict is the module's
        # own published authority and cannot be laundered, the count is what a
        # newer payload carries, and `days_unverified` is the original fetch case.
        # A rail that only works once BOTH ends are upgraded is broken for the
        # whole rollout, and a cached scorecard outlives a deploy.
        unverified = (
            bool(lg.get("days_unverified"))
            or int(lg.get("unverified") or 0) > 0
            or str(lg.get("verdict") or "") == _SCHEDULE_GREEN_UNVERIFIED
        )
        any_real = any_real or real > 0
        any_unverified = any_unverified or unverified
        any_uncovered = any_uncovered or not covered
        league = str(lg.get("league") or "?")
        issue = filed_by_league.get(league)
        rows.append({
            "league": league,
            "verdict": verdict,
            "covered": covered,
            "truth": lg.get("truth"),
            "partial_by_design": bool(lg.get("partial_by_design")),
            "window": lg.get("window"),
            "truth_games": lg.get("truth_games"),
            "our_events": lg.get("our_events"),
            "real_defects": real,
            "explained": int(lg.get("explained") or 0),
            "watch": watch,
            "kind_counts": lg.get("kind_counts") or {},
            "days_unverified": lg.get("days_unverified") or [],
            "status": (
                "red" if real
                else "grey" if not covered
                else "amber" if unverified
                else "green"
            ),
            "issue": issue,
            "issue_url": _GH_ISSUE_URL.format(issue) if issue else None,
        })

    overall = (
        "red" if any_real
        else "amber" if (any_unverified or any_uncovered)
        else "green"
    )
    return {
        "status": overall,
        "mode": raw.get("mode"),
        # The badge. "N of M leagues have a truth source" — never a percentage.
        "coverage_label": scorecard.get("coverage_label"),
        "leagues_total": scorecard.get("leagues_total"),
        "leagues_covered": scorecard.get("leagues_covered"),
        "leagues_not_covered": scorecard.get("leagues_not_covered"),
        "leagues_red": scorecard.get("leagues_red"),
        "real_defects_by_kind": scorecard.get("real_defects_by_kind") or {},
        "uncovered_leagues": scorecard.get("uncovered_leagues") or [],
        "watch_total": sum(r["watch"] for r in rows),
        "duration_seconds": raw.get("duration_seconds"),
        "generated_at": raw.get("generated_at"),
        "per_league": rows,
    }


def _data_quality_group() -> dict:
    """Data-quality watchdog VERDICT as a cockpit tile (#1132 / L2-140).

    Reads the summary the watchdog persists at
    ``bainluck:data_quality_watchdog:last`` (26h TTL) and shapes it to the exact
    contract the L2-140 frontend renders (``data_quality_watchdog`` group with a
    ``per_check`` list). The point (the #1091 lesson wearing a new coat): a P0/P1
    that only emails a personal inbox + files a GitHub issue is a SILENT alert —
    the cockpit is the always-open eye. RED when any P0/P1 check is failing; AMBER
    on a P2 failure or a self-error (monitor unreliable); GREEN when all clear.
    Always returns a group (never None): before the first run, status='unknown'
    with an empty per_check so the tile renders 'unknown', never a false green."""
    read = _read_state("bainluck:data_quality_watchdog:last")
    if read.degraded:
        return _unknown_group(read, "The data checks", {"per_check": []})
    raw = read.value if read.ok else None
    if not raw or "status" not in raw:
        return {
            "status": "unknown",
            "unreadable": False,
            "detail": "No result yet. The data checks run by themselves every few hours.",
            "per_check": [],
        }

    per_check = [
        {
            "name": f.get("name"),
            "plain": check_words(f.get("name")),
            "severity": f.get("severity"),
            "message": f.get("message"),
            "value": f.get("value"),
            "threshold": f.get("threshold"),
            "status": "red" if f.get("severity") in ("P0", "P1") else "amber",
            "issue": f.get("issue"),
            "issue_url": _GH_ISSUE_URL.format(f["issue"]) if f.get("issue") else None,
        }
        for f in (raw.get("failing") or [])
        if isinstance(f, dict)
    ]
    return {
        "status": raw.get("status", "unknown"),
        "last_run": raw.get("computed_at"),
        "checks_run": raw.get("checks_run"),
        "checks_passed": raw.get("checks_passed"),
        "alerts_fired": raw.get("alerts_fired"),
        "self_error": raw.get("self_error"),
        "per_check": per_check,
    }


def _read_state(key: str) -> health_reads.RedisRead:
    """The typed read every cockpit tile should use (Queue #294 / C102).

    Tiles must be able to tell "this has never run" from "we cannot read the
    store". Collapsing them is how an unreadable Grid verdict fell through to a
    legacy raw score and coloured a tile GREEN during a dependency outage.
    """
    read = health_reads.read_json_key(key)
    if read.degraded:
        logger.debug(
            "cockpit: redis key %s unusable (%s)", key, read.status, exc_info=False
        )
    return read


def _read_redis_json(key: str) -> dict | None:
    """Back-compat shim for tiles where absent and unreadable are equivalent
    (a subtitle that simply drops off). Anything that COLOURS a tile must use
    :func:`_read_state` instead."""
    read = _read_state(key)
    return read.value if read.ok else None


def _unknown_group(read: health_reads.RedisRead, label: str, extra: dict | None = None) -> dict:
    """A tile group for state we could not read: UNKNOWN plus the cause."""
    group = {
        "status": "unknown",
        "unreadable": True,
        "read_status": read.status,
        "source": read.key,
        "error_class": read.error_class,
        "detail": (
            f"{label} could not be read, so this is unknown, not healthy"
            + (f" ({read.error_class})" if read.error_class else "")
            + "."
        ),
        "generated_at": None,
    }
    if extra:
        group.update(extra)
    return group


def _queue_depths() -> dict:
    """Realtime + background Celery queue depths (cheap LLEN).

    A depth we could not read stays None, but the failure is reported alongside
    so the caller can render UNKNOWN rather than reading None as 'quiet'."""
    depths: dict = {"background": None, "realtime": None, "errors": {}}
    conn, failure = health_reads.client(key="queue-depths")
    if failure is not None:
        depths["errors"]["client"] = failure.as_status()
        return depths
    for queue in ("background", "realtime"):
        read = health_reads.command(queue, lambda q=queue: conn.llen(q))
        if read.ok:
            depths[queue] = read.value
        else:
            depths["errors"][queue] = read.as_status()
    return depths


def _watchdog_stuck_phases() -> list[dict]:
    """Stuck-fetch entries from the warm freshness-watchdog summary (L2-116).

    The phase-heartbeat watchdog (`tasks/watchdog.py`) writes
    `bainluck:watchdog:summary` (1h TTL) with a `phase_heartbeat.stuck` list of
    poll phases whose `running_phase` marker has not advanced past
    PHASE_STUCK_SECONDS — a genuinely wedged fetch (#995's synchronous-op block),
    which is the DISTINCT failure mode the idle-misread fix must keep visible.
    Pure warm read (no query); returns [] on cold cache or any error so the tile
    degrades to its plain queue detail rather than breaking the payload."""
    summary = _read_redis_json("bainluck:watchdog:summary")
    if not isinstance(summary, dict):
        return []
    phase = summary.get("phase_heartbeat")
    stuck = phase.get("stuck") if isinstance(phase, dict) else None
    return [s for s in stuck if isinstance(s, dict)] if isinstance(stuck, list) else []


#: The workers save a check-in every minute, and the saved one is thrown away after five
#: minutes (``tasks.heartbeat``). So "nothing saved" is an answer: they have been silent for
#: longer than that.
_SILENT = float("inf")


def _worker_heartbeat_age() -> float | None:
    """Seconds since the workers last checked in. ``None`` when that could not be read.

    Nothing saved is ``_SILENT``, never ``None``: when the two were the same answer, this
    page showed the workers as healthy from the sixth minute of an outage on. Past 180
    seconds the workers are down and no job record can be trusted, whatever it says."""
    try:
        from app.tasks.redis_state import get_redis_client

        hb = get_redis_client().get("bainluck:heartbeat")
        if not hb:
            return _SILENT
        hb_str = hb.decode() if isinstance(hb, bytes) else hb
        hb_dt = datetime.fromisoformat(hb_str)
        if hb_dt.tzinfo is None:
            hb_dt = hb_dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - hb_dt).total_seconds()
    except Exception:
        logger.debug("cockpit: heartbeat read failed", exc_info=True)
        return None


def _celery_health_tile() -> dict:
    """First-class worker-health tile from the fixed get_task_metrics (L2-117).

    L2-116 fixed ``get_task_metrics`` (idle→no_data instead of a latched
    critical), but the cockpit still had NO overall celery/worker tile — the
    only place worker health rendered was buried in the full ops dashboard.
    This tile mirrors the celery dashboard's ``overall_health`` banding
    (``admin_celery.py``) so both agree, and says in words which jobs are failing and how
    many times in a row (``owner_words.job_words``). The raw labels ride in ``technical``.

    What it says, first match wins. ``any`` means that line does not look at it.

    ==================  =================================  =======  ==================
    workers checked in  job records                        colour   value
    ==================  =================================  =======  ==================
    over 180 s ago      any                                red      Stopped
    any                 a job is critical                  red      N failing
    any                 a job is degraded                  amber    N struggling
    any                 one or more could not be read      unknown  a dash
    any                 none, or none ran in a day         unknown  a dash
    could not be read   every one that ran is healthy      unknown  a dash
    in the last 180 s   every one that ran is healthy      green    Healthy
    ==================  =================================  =======  ==================

    Retired and idle (no_data) jobs are not failing (``get_task_metrics`` says so itself),
    and they are not counted as healthy either. Pure warm read (hgetall per job); isolated
    by the caller's try/except.
    """
    hb_age = _worker_heartbeat_age()
    from app.tasks.redis_state import get_all_task_metrics

    rows = get_all_task_metrics()
    # A failed read comes back as a row with `status: error` and no health: one row when the
    # list of jobs could not be read, or one for each job whose own record could not be. A row
    # like that used to count as a job with nothing wrong, and paint this tile green.
    not_read = unread_words(rows)
    tasks = [t for t in rows if not unread(t)]
    critical = [t for t in tasks if t.get("health") == "critical"]
    degraded = [t for t in tasks if t.get("health") == "degraded"]
    healthy = sum(t.get("health") == "healthy" for t in tasks)
    idle = sum(t.get("health") == "no_data" for t in tasks)

    def _count(t: dict) -> int | None:
        return _as_int(t.get("consecutive_failures"))

    def _sentences(failing: list[dict]) -> str:
        """The worst three in words, then how many more."""
        worst = sorted(failing, key=lambda t: -(_count(t) or 0))
        said = [f"{job_words(t.get('task'))} {trouble_words(t)}." for t in worst[:3]]
        if len(worst) > 3:
            more = len(worst) - 3
            said.append(f"{more} more {'needs' if more == 1 else 'need'} a look.")
        if not_read:
            said.append(not_read)
        return " ".join(said)

    worker_down = hb_age is not None and hb_age > 180
    plain = None
    if worker_down:
        status, value = "red", "Stopped"
        silent = "over 5 minutes" if hb_age == _SILENT else _fmt_duration(hb_age)
        plain = (
            f"The background workers have not answered for {silent}, "
            "so prices and scores may have stopped updating."
        )
        detail = plain
    elif critical:
        status, value = "red", f"{len(critical)} failing"
        plain = detail = _sentences(critical)
    elif degraded:
        status, value = "amber", f"{len(degraded)} struggling"
        plain = detail = _sentences(degraded)
    elif not_read:
        status, value = "unknown", "—"
        rest = (
            f" The other {healthy} that ran in the last day are healthy." if healthy > 1 else ""
        )
        detail = f"{not_read}{rest}"
    elif not healthy:
        status, value = "unknown", "—"
        detail = (
            "No background job has run in the last day."
            if idle
            else "No job has reported yet."
        )
    elif hb_age is None:
        status, value = "unknown", "—"
        detail = (
            "The jobs that ran in the last day are healthy, but the workers' last check-in "
            "could not be read, so they may have stopped since."
        )
    else:
        status, value = "green", "Healthy"
        detail = (
            "The one background job that ran in the last day is healthy."
            if healthy == 1
            else f"All {healthy} background jobs that ran in the last day are healthy."
        )

    return {
        "key": "celery_health",
        "label": "Worker health",
        "value": value,
        "numeric": None,
        "status": status,
        "detail": detail,
        "plain": plain,
        "next_step": _SEE_TASKS if plain else None,
        # The raw labels, for the issue "File this" opens. An engineer needs them and the
        # page does not show them.
        "technical": ", ".join(
            f"{t.get('task')} ×{_count(t)}" if _count(t) else str(t.get("task"))
            for t in critical + degraded
        )
        or None,
        "href": "/admin",
    }


def _raw_link_rate_subtitle() -> str | None:
    """How many open game markets are linked, as the link tile's second line
    (L2-145 Item 1). Never its own tile: it sits below 100 for reasons nobody can fix, so
    on its own it cried wolf. Returns None when the cache is cold (the tile then leaves
    the line out).

    Open markets only. The all-status share is pulled down by settled markets that the
    venue has since deleted (gotcha #35), so it falls on its own and asks for nothing."""
    link = _read_redis_json("bainluck:admin:link_rate")
    if link and isinstance(link.get("overall"), dict):
        overall = link["overall"]
        open_pct = overall.get("link_rate_pct")
        if open_pct is not None:
            return f"{open_pct}% of all open game markets are linked to their game"
    return None


_LINK_TILE_STATE_KEY = "bainluck:admin:link_tile_state"


def _fmt_duration(seconds: float) -> str:
    """Compact h/m/s duration for tile subtitles (e.g. '2h04m', '5m', '45s')."""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    mins = seconds // 60
    if mins < 60:
        return f"{mins}m"
    hrs = mins // 60
    return f"{hrs}h{mins % 60:02d}m"


def _link_tile_state_change(status: str, value) -> dict | None:
    """Track when the link tile's status band last changed (L2-146 Item 3).

    When Lane 1's matcher fix lands and the tile returns to 100%, the recovery
    should be visible on the tile itself — no log archaeology. This records the
    tile's status + a `since` timestamp in Redis and reports how long the tile
    has held its current state (and what it changed from).

    Write-on-read is cheap and idempotent; the whole cockpit payload is cached
    5 min (``_CACHE_TTL``), so this fires at most once per cache refresh —
    timestamps are accurate to the refresh cadence, which is all the recovery
    watch needs. Degrades to None on any Redis error so the tile simply omits
    the recovery subtitle rather than breaking the payload.

    Returns ``{'age_s': float, 'prev': str|None, 'bootstrap': bool}`` or None.
    """
    try:
        from app.tasks.redis_state import get_redis_client

        r = get_redis_client()
        now = datetime.now(timezone.utc)
        raw = r.get(_LINK_TILE_STATE_KEY)
        prior = None
        if raw:
            try:
                prior = _json.loads(raw.decode() if isinstance(raw, bytes) else raw)
            except Exception:
                prior = None
        if prior and prior.get("status") == status:
            since_iso = prior.get("since")
            try:
                since_dt = datetime.fromisoformat(since_iso) if since_iso else now
            except Exception:
                since_dt = now
            if since_dt.tzinfo is None:
                since_dt = since_dt.replace(tzinfo=timezone.utc)
            return {
                "age_s": (now - since_dt).total_seconds(),
                "prev": prior.get("prev"),
                "bootstrap": False,
            }
        # Status changed (or first observation) — stamp a fresh transition.
        prev_status = prior.get("status") if prior else None
        r.set(
            _LINK_TILE_STATE_KEY,
            _json.dumps(
                {
                    "status": status,
                    "value": value,
                    "since": now.isoformat(),
                    "prev": prev_status,
                }
            ),
        )
        return {"age_s": 0.0, "prev": prev_status, "bootstrap": prev_status is None}
    except Exception:
        logger.debug("cockpit: link tile state-change read failed", exc_info=True)
        return None


def _apply_link_tile_state_change(detail_bits: list[str], status: str, value) -> None:
    """Append a 'how long in this state / recovered from what' bit to the link
    tile's detail (L2-146 Item 3). No-op on the first ever observation (nothing
    to report yet) or on any Redis error."""
    change = _link_tile_state_change(status, value)
    if not change or change["bootstrap"]:
        return
    age = _fmt_duration(change["age_s"])
    prev = change["prev"]
    if status == "green" and prev and prev != "green":
        detail_bits.append(f"recovered {age} ago (was {prev})")
    elif prev and prev != status:
        detail_bits.append(f"{status} for {age} (was {prev})")
    else:
        detail_bits.append(f"stable {status} for {age}")


async def _health_group(db: AsyncSession) -> list[dict]:
    """Build the site-health tile row from warm caches + cheap queries."""
    tiles: list[dict] = []

    # --- Worker health (L2-117): first-class celery/worker tile ---
    # Placed first: if the workers are down, every other warm-cache tile below is
    # stale-by-omission, so surface the worker state before anything else. Isolated
    # so a Redis hiccup degrades to no worker tile rather than breaking the payload.
    try:
        tiles.append(_celery_health_tile())
    except Exception:
        logger.debug("cockpit: celery health tile failed", exc_info=True)

    # --- The link tile (L2-145 Item 1) — ONE tile: matured-linkage is the
    # HEADLINE number, the raw market link-rate is the diagnostic subtitle. ---
    # Alex's ruling (earned by r227's clean 100% read): below-100 must MEAN
    # something. The raw market link-rate cried wolf — it sits permanently below
    # 100 for non-defect reasons (upstream coverage gaps + a settled-market flood
    # that drains the all-status denominator as markets age out, gotcha #35), so
    # its below-100 is noise, not a fixable defect. The tile that reigns is
    # matured-linkage: of imminent events (≤24h) it counts blend prediction-market
    # sources with NO linked winner market — a phantom blend source, always a real
    # defect. The old standalone raw-rate tile retires; the raw rate now rides
    # along in this tile's subtitle as context, never its own tile again.
    raw_subtitle = _raw_link_rate_subtitle()
    ml = _read_redis_json("bainluck:admin:matured_linkage")
    if ml and ml.get("status") == "ok":
        ml_pct = ml.get("headline_pct")
        phantom = ml.get("phantom") or 0
        checkable = ml.get("checkable_pairs") or 0
        # 100 = clean. Any phantom is a real defect → amber below 100.
        ml_status = (
            "green" if ml_pct == 100 else _status_from_pct(ml_pct, green=100, amber=90)
        )
        plain = None
        if ml_pct == 100:
            detail_bits = ["Every price in the next day's games has its market behind it"]
        else:
            detail_bits = [
                f"{ml.get('backed')} of {checkable} prices in the next day's games have "
                "their market behind them"
            ]
            plain = (
                f"{phantom or checkable - (ml.get('backed') or 0)} of {checkable} prices in "
                "the next day's games have no linked market behind them, so they may be wrong."
            )
        # L2-146 Item 3: surface how long the tile has held this state so a
        # recovery to 100% (when Lane 1's matcher fix lands) is self-evident.
        _apply_link_tile_state_change(detail_bits, ml_status, ml_pct)
        if raw_subtitle:
            detail_bits.append(raw_subtitle)
        tiles.append(
            {
                "key": "link_rate",
                "label": "Link rate",
                "value": f"{ml_pct}%" if ml_pct is not None else "—",
                "numeric": ml_pct,
                "status": ml_status,
                "detail": " · ".join(detail_bits),
                "plain": plain,
                "next_step": "Open Link rate to see which games." if plain else None,
                "href": "/admin/matching",
            }
        )
    elif ml and ml.get("status") == "insufficient_slate":
        detail_bits = ["No Kalshi or Polymarket prices in the next day's games to check"]
        if raw_subtitle:
            detail_bits.append(raw_subtitle)
        tiles.append(
            {
                "key": "link_rate",
                "label": "Link rate",
                "value": "n/a",
                "numeric": None,
                "status": "unknown",
                "detail": " · ".join(detail_bits),
                "href": "/admin/matching",
            }
        )
    else:
        detail_bits = ["Not checked yet. It is checked every hour"]
        if raw_subtitle:
            detail_bits.append(raw_subtitle)
        tiles.append(
            {
                "key": "link_rate",
                "label": "Link rate",
                "value": "—",
                "numeric": None,
                "status": "unknown",
                "detail": " · ".join(detail_bits),
                "href": "/admin/matching",
            }
        )

    # --- Grid health ---
    # Queue #196: the Grid Sentinel VERDICT replaces the raw penalty score as the
    # tile's status. The raw score cried wolf (mlb-66 was 100% blend-hidden source
    # disagreement, zero real defects). When a sentinel run is cached, the tile is
    # GREEN/AMBER/RED by real-defect verdict and links to the filed issue; the raw
    # score rides along as secondary context. Cold sentinel cache falls back to the
    # legacy raw-score tile below.
    grid_group = _grid_sentinel_group()
    audit_read = _read_state("bainluck:admin:audit_all")
    audit = audit_read.value if audit_read.ok else None
    if grid_group and grid_group.get("unreadable"):
        # The authoritative verdict is unreadable. The legacy raw score is NOT a
        # substitute for it (mlb-66: 67/100 in-season with zero real defects), so
        # the tile says UNKNOWN and names the cause instead of borrowing a colour
        # from a number this file already documents as crying wolf.
        tiles.append(
            {
                "key": "grid_health",
                "label": "Grid health",
                "value": "Unknown",
                "numeric": None,
                "status": "unknown",
                "detail": grid_group["detail"],
                "sentinel": grid_group,
                "href": "/admin/matching",
            }
        )
    elif grid_group:
        reds = [r for r in grid_group["per_league"] if r["status"] == "red"]
        scores = (audit or {}).get("scores") or {}
        value, detail = _grid_words(grid_group)
        grid_context = [
            _red_sub_context("grid_health", r["league"],
                             f"{r['real_defects']} real defect(s), phase {r['phase']}")
            for r in reds
        ]
        calm = grid_group["status"] == "green"
        tiles.append(
            {
                "key": "grid_health",
                "label": "Grid health",
                "value": value,
                "numeric": (audit or {}).get("avg_score"),
                "status": grid_group["status"],
                "detail": detail,
                "plain": None if calm else detail,
                "next_step": None if calm else "Open Grid health to see each league.",
                "context": grid_context,
                "sentinel": grid_group,
                "raw_scores": scores,
                "href": "/admin/matching",
            }
        )
    elif audit and audit.get("avg_score") is not None:
        # No verdict, only the raw score. It sits well under 100 on a grid with nothing
        # wrong, so it is not allowed to raise an alarm by itself.
        tiles.append(
            {
                "key": "grid_health",
                "label": "Grid health",
                "value": "Not checked",
                "numeric": audit["avg_score"],
                "status": "unknown",
                "detail": "The daily check of the playoff grids has no result yet.",
                "next_step": "Open Grid health to run it.",
                "raw_scores": audit.get("scores") or {},
                "href": "/admin/matching",
            }
        )
    else:
        tiles.append(
            {
                "key": "grid_health",
                "label": "Grid health",
                "value": "—",
                "numeric": None,
                "status": "unknown",
                "detail": "Not checked yet. Open Matching Review to start the check.",
                "href": "/admin/matching",
            }
        )

    # --- Queue depth (cheap LLEN) ---
    depths = _queue_depths()
    bg = depths.get("background")
    if bg is None:
        q_status = "unknown"
    elif bg > 50:
        q_status = "red"
    elif bg > 20:
        q_status = "amber"
    else:
        q_status = "green"
    live = depths.get("realtime")
    q_detail = "Jobs waiting to run." + (
        f" {live} more in the live-score queue." if live is not None else ""
    )
    q_plain = (
        f"{bg} background jobs are waiting, so some numbers may update late."
        if q_status in ("red", "amber")
        else None
    )
    q_technical = None
    # C102: a depth we could not READ is not a quiet queue. Name the failure so
    # the "—" is legible as an outage rather than as calm.
    depth_errors = depths.get("errors") or {}
    if depth_errors:
        q_status = "unknown"
        first_err = next(iter(depth_errors.values()))
        q_plain = None
        q_detail = (
            "The queue could not be read, so this is unknown "
            f"({first_err.get('error_class') or 'error'})."
        )
    # L2-116 companion signal: the phase-heartbeat watchdog flags a poll that is
    # WEDGED mid-fetch (a `running_phase` marker unchanged past PHASE_STUCK_SECONDS
    # — #995's synchronous-op block). This is the distinct, real failure mode that
    # the idle-misread fix must NOT swallow: an idle task reads green, but a stuck
    # fetch stays visible. It rides the warm watchdog summary (1h TTL) so the tile
    # needs no extra query. A stuck phase elevates the tile to red and names it.
    stuck_phases = _watchdog_stuck_phases()
    if stuck_phases:
        q_status = "red"
        secs = stuck_phases[0].get("stuck_seconds")
        q_plain = (
            "A price update is stuck"
            if len(stuck_phases) == 1
            else f"{len(stuck_phases)} price updates are stuck"
        ) + (f". It has not moved for {_fmt_duration(secs)}." if secs is not None else ".")
        q_detail = f"{q_plain} {q_detail}"
        q_technical = ", ".join(
            str(p.get("marker") or p.get("key") or "poll") for p in stuck_phases
        )
    tiles.append(
        {
            "key": "queue_depth",
            "label": "Background queue",
            "value": str(bg) if bg is not None else "—",
            "numeric": bg,
            "status": q_status,
            "detail": q_detail,
            "plain": q_plain,
            "next_step": _SEE_TASKS if q_plain else None,
            "technical": q_technical,
            "href": "/admin",
        }
    )

    # --- Feed quality (latest offline eval run, lower boring-rate is better) ---
    try:
        eval_row = (
            await db.execute(
                select(DiscoverLabelEvalRun)
                .order_by(DiscoverLabelEvalRun.captured_at.desc())
                .limit(1)
            )
        ).scalars().first()
    except Exception:
        eval_row = None
        logger.debug("cockpit: feed-quality query failed", exc_info=True)

    if eval_row is not None and eval_row.boring_rate_at_k is not None:
        boring = eval_row.boring_rate_at_k
        boring_pct = round(boring * 100, 1)
        if boring <= 0:
            fq_status = "green"
        elif boring <= 0.05:
            fq_status = "amber"
        else:
            fq_status = "red"
        tiles.append(
            {
                "key": "feed_quality",
                "label": f"Dull cards in Discover's top {eval_row.top_k}",
                "value": f"{boring_pct}%",
                "numeric": boring_pct,
                "status": fq_status,
                "detail": (
                    "From your own grades · "
                    f"{round((eval_row.duplicate_family_rate_at_k or 0) * 100)}% repeats · "
                    f"{round((eval_row.bad_explanation_rate_at_k or 0) * 100)}% "
                    "with a poor explanation"
                ),
                "plain": (
                    None
                    if fq_status == "green"
                    else f"{boring_pct}% of the top {eval_row.top_k} cards in Discover "
                    "are ones you graded as dull."
                ),
                "next_step": (
                    None
                    if fq_status == "green"
                    else "Open Discover Quality to see which cards."
                ),
                "href": "/admin/discover-quality",
            }
        )
    else:
        tiles.append(
            {
                "key": "feed_quality",
                "label": "Dull cards in Discover",
                "value": "—",
                "numeric": None,
                "status": "unknown",
                "detail": _feed_quality_empty_detail(eval_row),
                "href": "/admin/discover-quality",
            }
        )

    # --- Creation freshness per source (cheap MAX(created_at)) ---
    freshness = await _creation_freshness(db)
    worst_hours = None
    worst_src = None
    for src, hrs in freshness.items():
        if hrs is None:
            continue
        if worst_hours is None or hrs > worst_hours:
            worst_hours = hrs
            worst_src = src
    if worst_hours is None:
        f_status = "unknown"
    elif worst_hours >= 24:
        f_status = "red"
    elif worst_hours >= 6:
        f_status = "amber"
    else:
        f_status = "green"
    detail = " · ".join(
        f"{_SOURCE_WORDS[s]} {h}h ago" if h is not None else f"{_SOURCE_WORDS[s]} unknown"
        for s, h in freshness.items()
    )
    f_plain = (
        f"The newest {_SOURCE_WORDS[worst_src]} arrived {worst_hours} hours ago. "
        "New ones normally arrive every hour."
        if f_status in ("red", "amber")
        else None
    )
    # #219E Item 2(b): honor the watchdog's active creation-stall flag. The
    # newest-age numeric is fooled by a TRICKLE — the poly freeze kept creating
    # ~10/day, so MAX(created_at) age stayed <6h (GREEN) while real creation was
    # dead. When the freshness watchdog has an active stall alert, force RED so a
    # trickle-masked freeze is visible on the cockpit, not just in Sentry/email.
    stall = _read_redis_json("bainluck:watchdog:creation_stale")
    if isinstance(stall, list) and stall:
        f_status = "red"
        _stalled = " and ".join(
            _SOURCE_WORDS.get(str(a.get("source")), str(a.get("source")))
            for a in stall
            if isinstance(a, dict)
        )
        f_plain = f"Almost no new {_stalled} are arriving, even though a few still trickle in."
        detail = f"{f_plain} Newest: {detail}"
    tiles.append(
        {
            "key": "creation_freshness",
            "label": "Newest market",
            "value": f"{worst_hours}h ago" if worst_hours is not None else "—",
            "numeric": worst_hours,
            "status": f_status,
            "detail": detail,
            "plain": f_plain,
            "next_step": "Open Newest market to see each source." if f_plain else None,
            "href": "/admin/matching?tab=sources",
        }
    )

    # --- Autopilot beats (L2-105): scheduled-fire visibility ---
    # Read each beat's live task-metrics (cheap hgetall via get_task_metrics) and
    # render a last-fire/fires-24h/rescued tile. Isolated in try/except so a Redis
    # hiccup degrades to no autopilot tiles rather than breaking the whole payload.
    try:
        from app.tasks.redis_state import get_task_metrics

        for beat in _AUTOPILOT_BEATS:
            try:
                m = get_task_metrics(beat["label"])
            except Exception:
                m = {"task": beat["label"], "status": "error"}
            tiles.append(_autopilot_tile(beat, m))
    except Exception:
        logger.debug("cockpit: autopilot tiles failed", exc_info=True)

    return tiles


_SOURCE_WORDS = {
    "kalshi": "Kalshi markets",
    "polymarket": "Polymarket markets",
    "odds": "games",
}

#: Ids are handed out in order, so the newest row is among the last few ids. More than one
#: row, because a slow transaction can commit a lower id after a higher one.
_NEWEST_ROWS = 50
_FRESHNESS_STATEMENT_TIMEOUT = "4s"


async def _creation_freshness(db: AsyncSession) -> dict:
    """Hours since the newest created row per ingestion source.

    Catches the Kalshi create-freeze class (gotcha #35/create-freeze memo):
    updates can stay fresh while creation silently stops.

    Reads the newest ids instead of ``MAX(created_at)``. Neither table has an index on
    ``created_at``, so the maximum read every row: 10.8 s for markets and 12.0 s for games
    in production on 2027-01-01, 23 of the 25 seconds this page took, five short of the
    server's limit.
    """
    from app.utils.admin_dashboard import run_db_panel

    newest_rows = {
        src: select(FuturesMarket.created_at)
        .where(FuturesMarket.source == src)
        .order_by(FuturesMarket.id.desc())
        for src in ("kalshi", "polymarket")
    }
    newest_rows["odds"] = select(Event.created_at).order_by(Event.id.desc())

    out: dict[str, float | None] = {}
    for src, rows in newest_rows.items():
        newest = rows.limit(_NEWEST_ROWS).subquery()

        async def _read(newest=newest):
            result = await db.execute(select(func.max(newest.c.created_at)))
            return _hours_since(result.scalar_one_or_none())

        # Its own transaction and limit, so one slow read costs its own number and not
        # the page.
        out[src] = await run_db_panel(
            db, f"creation_freshness:{src}", _read,
            on_error=lambda _e: None,
            statement_timeout=_FRESHNESS_STATEMENT_TIMEOUT,
        )
    return out


_WAITING_PREFIX_RE = re.compile(r"^\s*\[\s*waiting on you\s*\]\s*[:\-–—]?\s*", re.I)


def _clean_waiting_action(title: str) -> str:
    """Turn a raw needs-user issue title into a clean panel row (L2-171).

    Ops files these issues titled ``[Waiting on you] <literal step>``. The cockpit
    panel is already headed "Waiting on you", so the bracket prefix is redundant
    chrome — strip it so the row reads as the concrete step. Falls back to the raw
    title if stripping would leave nothing.
    """
    cleaned = _WAITING_PREFIX_RE.sub("", title or "").strip()
    return cleaned or (title or "").strip()


def _waiting_on_you() -> dict:
    """GitHub issues labeled needs-user, or the static standing fallback."""
    token = os.getenv("GITHUB_TOKEN")
    if token:
        try:
            import httpx

            resp = httpx.get(
                "https://api.github.com/repos/alexander-bain/bainluck/issues",
                params={"labels": "needs-user", "state": "open", "per_page": 20},
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                },
                timeout=5.0,
            )
            if resp.status_code == 200:
                items = [
                    {
                        "ref": f"#{it['number']}",
                        "title": it.get("title", ""),
                        "action": _clean_waiting_action(it.get("title", "")),
                        "url": it.get("html_url", ""),
                    }
                    for it in resp.json()
                    if "pull_request" not in it
                ]
                return {"source": "github", "items": items}
        except Exception:
            logger.debug("cockpit: github needs-user fetch failed", exc_info=True)

    return {"source": "fallback", "items": _WAITING_FALLBACK}


async def _eval_queue(db: AsyncSession) -> dict:
    """Pending LLM proposals (for inline accept/reject) + new bug report count.

    The list and the count are the ones ``/admin/label-pass/pending`` serves, through the
    same function, so this card never offers a market the full page has already retired:
    one that is closed, past its end date, replaced by a newer proposal, or older than
    ``MAX_PROPOSAL_AGE_DAYS``. This used to be a lighter copy with none of those checks,
    which is how a market that ended on Dec 18 was still up for a 14-day boost in January.
    """
    from app.routes.admin_label_pass import (
        _is_market_id,
        _live_features,
        _load_pending_proposals,
    )

    now = datetime.now(timezone.utc)
    part, markets, outcomes_by_market = await _load_pending_proposals(db, now)
    actionable = part["actionable"]
    sample: list[dict] = []
    for p, generation in actionable:
        if len(sample) == _EVAL_SAMPLE_SIZE:
            break
        market = (
            markets.get(int(p.item_id)) if _is_market_id(p.item_type, p.item_id) else None
        )
        try:
            card = _live_features(
                p, market, outcomes_by_market.get(getattr(market, "id", None)) or []
            )
        except Exception:
            # One market that cannot be drawn must not take the whole page down.
            logger.warning("cockpit: proposal %s could not be drawn", p.id, exc_info=True)
            continue
        # The two tokens the verdict route checks before it writes. This card posted an
        # empty `features`, so every Accept, Reject and Skip made here was refused with a
        # 409 that the page never showed.
        tokens = {"card_fingerprint": card.get("card_fingerprint")}
        if generation is not None:
            tokens["generation"] = generation
        sample.append(
            {
                "id": p.id,
                "item_name": card.get("title") or p.item_name,
                "category": p.category,
                "decision": p.decision,
                "created_at": p.created_at.isoformat() if p.created_at else None,
                "ends_at": card.get("resolution_date"),
                "features": tokens,
            }
        )

    new_bugs = (
        await db.execute(
            select(func.count(BugReport.id)).where(BugReport.status == "new")
        )
    ).scalar()

    # #222: how many human-accepted steers are LIVE in Discover right now — i.e.
    # accepted_* verdicts within the 14-day TTL. This is the observability half of
    # human-in-the-ranking-loop: the number should track the taps Alex makes.
    from app.utils.eval_promote import (
        APPLIED_DECISIONS,
        EVAL_PROMOTE_ENABLED_KEY,
        is_enabled_value,
        ttl_cutoff,
    )

    applied_boosts = (
        await db.execute(
            select(func.count(DiscoverReviewDecision.id)).where(
                DiscoverReviewDecision.decision.in_(list(APPLIED_DECISIONS)),
                DiscoverReviewDecision.created_at >= ttl_cutoff(),
            )
        )
    ).scalar()

    # C102: this used to default to True on a read failure, so "the human ranking
    # steers are live" and "we cannot tell whether they are live" were the same
    # answer. An observability payload must not pick a value for a product
    # control whose store is unreachable — it reports UNKNOWN.
    eval_promote_status = "ok"
    eval_promote_error = None
    eval_promote_enabled = None
    conn, failure = health_reads.client(key=EVAL_PROMOTE_ENABLED_KEY)
    switch = (
        failure
        if failure is not None
        else health_reads.read_text(conn, EVAL_PROMOTE_ENABLED_KEY)
    )
    if switch.unavailable:
        eval_promote_status = switch.status
        eval_promote_error = switch.error
    else:
        # Absent key = the switch's documented default (opt-out), which IS a
        # known state — only an unreadable store is unknown.
        eval_promote_enabled = is_enabled_value(switch.value if switch.ok else None)

    payload = {
        "pending_eval_count": len(actionable),
        "pending_eval_sample": sample,
        "new_bug_reports": int(new_bugs or 0),
        "applied_boosts_count": int(applied_boosts or 0),
        "eval_promote_status": eval_promote_status,
        "eval_promote_error": eval_promote_error,
        "verdict_endpoint": "/api/admin/label-pass/verdict",
        "undo_endpoint": "/api/admin/label-pass/undo",
        "eval_href": "/admin/matching?tab=playoff-fixes",
        "bug_reports_href": "/admin/bug-reports",
    }
    # The boolean is OMITTED (not nulled) when the switch state is unknown.
    # `lib/evalPromoteSwitch.killSwitchView` already documents `undefined` as
    # "we don't know the state → hide the button"; a JSON null instead falls
    # through that guard and renders "Enable", i.e. it would assert the switch
    # is OFF during an outage. `eval_promote_status` carries the cause for API
    # consumers. This keeps the fix inside the backend contract.
    if eval_promote_status == "ok":
        payload["eval_promote_enabled"] = eval_promote_enabled
    return payload


#: How many proposals the card shows at once. The rest are one link away.
_EVAL_SAMPLE_SIZE = 8


@router.get("/cockpit")
async def cockpit(
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
    bust: int = Query(0, include_in_schema=False),
):
    """Alex Cockpit — health tiles, what's waiting on Alex, and the quick-eval queue."""
    _check_admin_secret(secret, request=request)

    if not bust:
        cache_read = _read_state(_CACHE_KEY)
        if cache_read.ok:
            cached = cache_read.value
            cached["cached"] = True
            # Explicit cache provenance: how old is the thing being served, and
            # where did it come from.
            cached["cache_source"] = "redis"
            cached["cache_age_s"] = health_reads.payload_age_seconds(cached)
            # The queue is the one part of this page that the owner changes from it. Served
            # from the 5-minute copy, a market they had just answered came straight back,
            # and the off switch went back to saying "on".
            try:
                cached["eval_queue"] = await _eval_queue(db)
            except Exception:
                logger.warning("cockpit: live eval queue failed, serving the cached one",
                               exc_info=True)
                await db.rollback()
            return cached

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cached": False,
        "cache_source": "computed",
        "cache_age_s": 0.0,
        "health": await _health_group(db),
        "waiting_on_you": _waiting_on_you(),
        "eval_queue": await _eval_queue(db),
        "flow_sentinel": _flow_sentinel_group(),
        "grid_sentinel": _grid_sentinel_group(),
        "schedule_sentinel": _schedule_sentinel_group(),
        "data_quality_watchdog": _data_quality_group(),
    }

    # A payload composed while a dependency was down is still worth caching (the
    # alternative is recomputing the same degraded answer every request), but it
    # must carry that fact for its whole TTL — a degraded snapshot must never be
    # served later as an ordinary healthy beat.
    degraded_groups = sorted(
        name
        for name in ("flow_sentinel", "grid_sentinel", "schedule_sentinel",
                     "data_quality_watchdog")
        if isinstance(payload.get(name), dict) and payload[name].get("unreadable")
    )
    payload["completeness"] = {
        "status": "partial" if degraded_groups else "complete",
        "degraded_groups": degraded_groups,
    }

    try:
        from app.tasks.redis_state import get_redis_client

        get_redis_client().set(_CACHE_KEY, _json.dumps(payload), ex=_CACHE_TTL)
    except Exception:
        logger.debug("cockpit: could not write cache", exc_info=True)

    return payload
