"""
Data Quality Watchdog — automated alerting for data pipeline health.

Runs every 2 hours. Checks ingestion freshness, winner coverage, and snapshot
sparsity. When a check fails:
  1. The task's registered model generates a diagnosis
  2. Email alert sent to DAILY_DIGEST_RECIPIENTS
  3. The condition is reconciled onto the shared sentinel filing rail
     (``app.tasks.sentinel_filing``) — file OR comment, one open issue per
     condition, so /triage gets a running start without a new issue per day.

Filing (Queue #328, #1727)
--------------------------
Dedupe is keyed on the CONDITION IDENTITY and matched against the OPEN
``alert-intake`` issue list, exactly like the Flow/Grid/Board sentinels.

What this replaced, because the old shape is an easy one to re-introduce: the
previous dedupe was a bare ``SETEX watchdog:alert:{check_name} 86400`` and the
filed body carried NO fingerprint of any kind. Nothing ever consulted the board,
so a condition that stayed failing filed a brand-new issue every single day — 23
open ``[Data Quality]`` issues for 5 live conditions, six of them P0s for the one
``espn_freshness`` condition on six different days. A reader triaging by priority
saw six emergencies where there was one.

The Redis TTL survives, demoted to what it is actually good at: rate-limiting the
recurrence COMMENT (and the alert email) so a flapping condition does not comment
every run. It no longer decides whether to file.
"""

import hashlib
import html
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

from app.tasks.base import get_task_session

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Check definitions
# ---------------------------------------------------------------------------


def _winner_coverage_query(source: str) -> str:
    """The share of outcomes that have an answer, over markets that settled
    between 24 hours and 14 days ago (#4057, #6564).

    It used to divide by every resolved outcome ever stored. That number moves
    by tenths of a point whatever the graders do, and an outcome that can never
    have a winner pulled it down for good, so it read as a stalled job for weeks
    while the job ran. Inside this window a market has had a day to be graded,
    and a real gap shows at full size.

    An outcome the venue gave no winner for (a void) carries the no-result mark:
    that is an answer, and it counts as one.
    """
    return (
        "SELECT ROUND(100.0 * COUNT(*) FILTER (WHERE fo.is_winner IS NOT NULL "
        "OR fo.resolution_source = 'ungradeable_result') "
        "/ NULLIF(COUNT(*), 0), 1) "
        "FROM futures_outcomes fo JOIN futures_markets fm ON fo.market_id = fm.id "
        f"WHERE fm.source = '{source}' AND fm.status = 'resolved' "
        "AND fm.settled_at >= NOW() - INTERVAL '14 days' "
        "AND fm.settled_at < NOW() - INTERVAL '24 hours'"
    )


#: C-1 / B-8 (worker audit 2026-11-06): the longest one check's statement may run.
#: The watchdog was killed at its 300 s soft limit on 2026-11-06 14:45-14:50Z
#: because its Kalshi winner-coverage scan alone ran 173.9 s; nothing after it
#: ran and no alert fired. Each check now runs under its own `statement_timeout`
#: (`timeout_ms` on the check, this by default), the cheap checks run first, and
#: a check that hits its bound is reported `timed_out` — not passed, not an error,
#: never filed — so one slow census cannot silence the rest.
WATCHDOG_CHECK_TIMEOUT_MS = 15_000
#: The two resolved-outcome census checks get longer: they finished in ~36 s on a
#: quiet database the same day. 14 checks x 15 s would already fit; 12 x 15 + 2 x
#: 50 = 280 s stays inside the soft limit at the worst.
WATCHDOG_COVERAGE_TIMEOUT_MS = 50_000

#: #12833: the games `odds_api_sparsity` counts, read once by its count and once by
#: the evidence it files, so the two can never mean different games.
#:
#: LISTED is the condition that was missing, for college games. One counts only when
#: the sportsbook feed lists it: the event carries the feed's own id (32 hex
#: characters, the shape `matching_reconciliation.anchor_provenance` accepts), or it
#: has had a sportsbook reading at some time. A college game against a school outside
#: Division I comes from ESPN's schedule alone and no sportsbook lists it, so nothing
#: is missing; on 2026-12-23 one such game was the only one of 30 with no prices, and
#: it rang. In the four big leagues sportsbooks list every game, so one without the
#: feed's id is the fault itself (a second copy of the game, or one never joined to
#: the feed) and counts as it always has.
_SPARSE_LISTED_GAMES = (
    "FROM events e "
    "JOIN sports s ON s.id = e.sport_id "
    "WHERE e.status IN ('live', 'scheduled') "
    "AND s.key IN ('baseball_mlb', 'basketball_nba', "
    "              'americanfootball_nfl', 'icehockey_nhl', 'basketball_ncaab') "
    "AND e.commence_time < NOW() + INTERVAL '1 hour' "
    "AND e.commence_time > NOW() - INTERVAL '12 hours' "
    "AND COALESCE(CAST(e.event_tags AS text), '') NOT LIKE '%provenance:duplicate-of:%' "
    "AND (s.key <> 'basketball_ncaab' "
    "     OR e.external_id ~ '^[0-9a-f]{32}$' "
    "     OR EXISTS (SELECT 1 FROM odds_snapshots seen WHERE seen.event_id = e.id)) "
    "AND (SELECT COUNT(*) FROM odds_snapshots os "
    "     WHERE os.event_id = e.id "
    "     AND COALESCE(os.valid_until, os.captured_at) > NOW() - INTERVAL '48 hours') < 10"
)

CHECKS: list[dict[str, Any]] = [
    # --- Ingestion freshness (P0) ---
    {
        "name": "kalshi_freshness",
        "query": (
            "SELECT COUNT(*) FROM futures_markets "
            "WHERE source = 'kalshi' AND updated_at > NOW() - INTERVAL '6 hours'"
        ),
        "threshold": 1,
        "comparison": "gte",  # value >= threshold means pass
        "severity": "P0",
        "message": "No Kalshi markets updated in 6 hours — ingestion may be broken",
    },
    {
        # CREATE-freeze guard. kalshi_freshness above watches updated_at, which
        # stays fresh via kalshi_ws + backfill_winners even when poll_kalshi_markets
        # is SIGKILLed before committing any NEW markets — that masked a 17-day
        # creation outage (2026-06-09 → 06-26). This watches created_at so a frozen
        # ingestion fires an alert. New game tickers appear daily for in-season
        # leagues, so a 48h window comfortably clears weekend lulls.
        "name": "kalshi_ingestion",
        "query": (
            "SELECT COUNT(*) FROM futures_markets "
            "WHERE source = 'kalshi' AND created_at > NOW() - INTERVAL '48 hours'"
        ),
        "threshold": 1,
        "comparison": "gte",
        "severity": "P0",
        "message": (
            "No NEW Kalshi markets created in 48 hours — poll_kalshi_markets may be "
            "dying before its end-commit (check for SIGKILL at the 660s time_limit)"
        ),
    },
    {
        "name": "polymarket_freshness",
        "query": (
            "SELECT COUNT(*) FROM futures_markets "
            "WHERE source = 'polymarket' AND updated_at > NOW() - INTERVAL '6 hours'"
        ),
        "threshold": 1,
        "comparison": "gte",
        "severity": "P0",
        "message": "No Polymarket markets updated in 6 hours — ingestion may be broken",
    },
    {
        "name": "odds_api_freshness",
        # #1000/#1001: the events table has NO updated_at column (schema drift —
        # see events-has-no-sport_key class). The real Odds API freshness signal
        # is fresh odds_snapshots, which is what ingestion actually writes.
        "query": (
            "SELECT COUNT(*) FROM odds_snapshots "
            "WHERE captured_at > NOW() - INTERVAL '6 hours'"
        ),
        "threshold": 1,
        "comparison": "gte",
        "severity": "P0",
        "message": "No odds snapshots in 6 hours — Odds API ingestion may be broken",
    },
    # --- Winner coverage (P1) ---
    {
        "name": "kalshi_winner_coverage",
        "query": _winner_coverage_query("kalshi"),
        # #10090: it waits for the evening while the database is busy. (It was a
        # census of every resolved outcome until #4057 gave it a window.)
        "busy_db_deferrable": True,
        "timeout_ms": WATCHDOG_COVERAGE_TIMEOUT_MS,
        "threshold": 99.0,
        "comparison": "gte",
        "severity": "P1",
        "message": (
            "More than 1% of Kalshi outcomes that settled between 1 and 14 days ago "
            "have no result"
        ),
    },
    {
        "name": "polymarket_winner_coverage",
        "query": _winner_coverage_query("polymarket"),
        # #10090: it waits for the evening while the database is busy. (It was a
        # census of every resolved outcome until #4057 gave it a window.)
        "busy_db_deferrable": True,
        "timeout_ms": WATCHDOG_COVERAGE_TIMEOUT_MS,
        "threshold": 99.0,
        "comparison": "gte",
        "severity": "P1",
        "message": (
            "More than 1% of Polymarket outcomes that settled between 1 and 14 days ago "
            "have no result"
        ),
    },
    # --- ESPN freshness (P0) ---
    {
        "name": "espn_freshness",
        # #1000/#1001: events has no updated_at. ESPN freshness is measured by
        # its win-probability snapshots (source='espn').
        #
        # #215E (2026-07-20): the old unconditional "0 espn snapshots in 12h"
        # form cried wolf EVERY day. ESPN win-prob is captured ONLY for live
        # ESPN-matched games (_sync_espn_live_events returns 'no_live_games' and
        # writes nothing when the slate is empty), so any 12h window with no live
        # games — every overnight/daytime gap, and ALL of an off-season — trips a
        # P0 that only means "no games were on." It fired a false P0 today (#1149)
        # while capture was fully healthy (realtime worker alive, fresh odds on the
        # same queue). Now LIVE-GATED: it fails ONLY when a coverable game (any
        # ESPN-matched event — espn_id NOT NULL — that is live or completed within
        # the window) existed AND zero espn snapshots landed. Season-agnostic:
        # espn_id, not a hardcoded sport list (the live ESPN-winprob sports are
        # baseball_mlb + basketball_wnba in July, NBA/NFL/NHL in-season — probed
        # 2026-07-20). Returns 1 (real gap) / 0 (nothing to capture, or healthy).
        "query": (
            "SELECT CASE WHEN EXISTS ("
            "  SELECT 1 FROM events e"
            "  WHERE e.espn_id IS NOT NULL"
            "    AND e.commence_time <= NOW()"
            "    AND (e.status = 'live'"
            "         OR (e.status IN ('completed', 'closed')"
            "             AND e.commence_time > NOW() - INTERVAL '12 hours'))"
            ") AND (SELECT COUNT(*) FROM win_prob_snapshots"
            "       WHERE source = 'espn'"
            "       AND captured_at > NOW() - INTERVAL '12 hours') = 0"
            " THEN 1 ELSE 0 END"
        ),
        "threshold": 0,
        "comparison": "lte",
        "severity": "P0",
        "message": "A live/recent ESPN-matched game produced NO ESPN win-probability snapshots in 12 hours — live scores, win probability, and Score Differential chart not updating (live-gated: fires only when there were games to capture)",
    },
    # --- StatPal freshness (P1) ---
    {
        "name": "statpal_freshness",
        # #1000/#1001: events has no updated_at. StatPal drives live scores for
        # its linked fixtures, so its freshness is measured by recent
        # score_snapshots on StatPal-linked events. 24h window (soccer is near-
        # daily); P1 so a rare quiet window doesn't page.
        "query": (
            "SELECT COUNT(*) FROM score_snapshots ss "
            "JOIN events e ON e.id = ss.event_id "
            "WHERE e.statpal_fixture_id IS NOT NULL "
            "AND ss.captured_at > NOW() - INTERVAL '24 hours'"
        ),
        "threshold": 1,
        "comparison": "gte",
        "severity": "P1",
        "message": "No score snapshots for StatPal-linked events in 24 hours — livescores and play-by-play may be stalled",
    },
    # --- ScoreSnapshot freshness (P1) — core product chart data ---
    {
        "name": "score_snapshot_freshness",
        "query": (
            "SELECT COUNT(*) FROM score_snapshots "
            "WHERE captured_at > NOW() - INTERVAL '12 hours'"
        ),
        "threshold": 1,
        "comparison": "gte",
        "severity": "P1",
        "message": "No ScoreSnapshots captured in 12 hours — Score Differential charts will be empty for recent games",
    },
    # --- DataGolf freshness (P1) ---
    {
        "name": "datagolf_freshness",
        # #12092: the old unconditional "0 DataGolf updates in 12h" form fired a
        # P1 (and an email to Alex) on every golf off-day — #1765 re-observed it
        # from Aug 11 to Nov 4 — the same crying-wolf class as espn_freshness.
        # DataGolf rows move around tournaments; a Monday-Wednesday has 12-hour
        # gaps by nature. Now PLAY-GATED: it fails only while an open DataGolf
        # market's tournament is under way — started at least 12 h ago
        # (`commence_time` is the start date at 00:00Z) and not past its final day
        # (`resolution_date` is the final day at 00:00Z, so + 1 day) — AND no
        # DataGolf market updated in 18 h. 18 h, not 12: golf plays by day, and
        # the overnight gap between one round's last shot and the next round's
        # first tee runs up to ~16 h. Returns 1 (real gap) / 0 (no play, or healthy).
        "query": (
            "SELECT CASE WHEN EXISTS ("
            "  SELECT 1 FROM futures_markets fm"
            "  WHERE fm.source = 'datagolf' AND fm.status = 'open'"
            "    AND fm.commence_time <= NOW() - INTERVAL '12 hours'"
            "    AND fm.resolution_date + INTERVAL '1 day' > NOW()"
            ") AND (SELECT COUNT(*) FROM futures_markets"
            "       WHERE source = 'datagolf'"
            "       AND updated_at > NOW() - INTERVAL '18 hours') = 0"
            " THEN 1 ELSE 0 END"
        ),
        "threshold": 0,
        "comparison": "lte",
        "severity": "P1",
        "message": "A golf tournament is under way and no DataGolf market updated in 18 hours — golf leaderboards and probabilities may be stale (play-gated: fires only during a tournament)",
    },
    # --- MLB win probability freshness (P1) ---
    {
        "name": "mlb_win_prob_freshness",
        # #215E (2026-07-20): same crying-wolf class as espn_freshness. MLB win
        # prob (source='mlb', MLB Stats API) is captured only during live MLB
        # games, so the daily daytime gap between last night's finale and tonight's
        # first pitch (e.g. 23:33Z 7/19 → 22:40Z 7/20, a ~23h no-game window) trips
        # the old "0 in 12h" form as a false P1 (#1150). Now LIVE-GATED: fails only
        # when a baseball_mlb game was live or completed within the window AND zero
        # mlb snapshots landed. Returns 1 (real gap) / 0 (no games / healthy).
        "query": (
            "SELECT CASE WHEN EXISTS ("
            "  SELECT 1 FROM events e JOIN sports s ON s.id = e.sport_id"
            "  WHERE s.key = 'baseball_mlb'"
            "    AND e.commence_time <= NOW()"
            "    AND (e.status = 'live'"
            "         OR (e.status IN ('completed', 'closed')"
            "             AND e.commence_time > NOW() - INTERVAL '12 hours'))"
            ") AND (SELECT COUNT(*) FROM win_prob_snapshots"
            "       WHERE source = 'mlb'"
            "       AND captured_at > NOW() - INTERVAL '12 hours') = 0"
            " THEN 1 ELSE 0 END"
        ),
        "threshold": 0,
        "comparison": "lte",
        "severity": "P1",
        "message": "A live/recent MLB game produced NO win-probability snapshots in 12 hours — baseball live charts not updating (live-gated: fires only when there were games to capture)",
    },
    # --- Snapshot sparsity (P1) ---
    {
        "name": "odds_api_sparsity",
        # #215E (2026-07-20): the message says "Tier 1" but the old query counted
        # EVERY sport, so it paged on upstream gaps the Odds API simply doesn't
        # cover (esports/NPB/off-brand) and on stale-status events months in the
        # past — not our bug (#1151 was 1 esports + 1 pre-game MLB). Now scoped to
        # the actual Tier-1 leagues (CLAUDE.md SPORT_POLLING_TIERS) and to a
        # recently-active window (started within 12h or starting within 1h) so a
        # genuinely under-covered Tier-1 game is the only thing that fires.
        # #12833: and to college games the sportsbook feed lists (`_SPARSE_LISTED_GAMES`).
        "query": f"SELECT COUNT(*) {_SPARSE_LISTED_GAMES}",
        # Which games: a count alone could not be traced a day later (#12833).
        "context_query": (
            "SELECT e.id AS event_id, s.key AS league, "
            "e.away_team_name || ' at ' || e.home_team_name AS game, "
            "e.commence_time AS starts, "
            "(SELECT COUNT(*) FROM odds_snapshots n WHERE n.event_id = e.id "
            " AND COALESCE(n.valid_until, n.captured_at) > NOW() - INTERVAL '48 hours') AS readings_in_48h, "
            "COALESCE(e.external_id ~ '^[0-9a-f]{32}$', FALSE) AS has_feed_id, "
            "(SELECT sib.id FROM events sib "
            " WHERE sib.id <> e.id "
            "   AND sib.sport_id = e.sport_id "
            "   AND sib.status IN ('live', 'scheduled') "
            "   AND ABS(EXTRACT(EPOCH FROM (sib.commence_time - e.commence_time))) <= 900 "
            "   AND LOWER(TRIM(sib.home_team_name)) = LOWER(TRIM(e.home_team_name)) "
            "   AND LOWER(TRIM(sib.away_team_name)) = LOWER(TRIM(e.away_team_name)) "
            "   AND (SELECT COUNT(*) FROM odds_snapshots os2 "
            "        WHERE os2.event_id = sib.id "
            "          AND COALESCE(os2.valid_until, os2.captured_at) > NOW() - INTERVAL '48 hours') >= 10 "
            " ORDER BY sib.id ASC LIMIT 1) AS covered_sibling_id "
            f"{_SPARSE_LISTED_GAMES} ORDER BY e.commence_time, e.id LIMIT 10"
        ),
        "threshold": 0,
        "comparison": "lte",  # value <= threshold means pass (0 sparse events = good)
        "severity": "P1",
        "message": "Active Tier 1 events have sparse snapshot coverage (<10 in 48h)",
    },
    # --- ESPN capture gap (P1) — granular per-live-game detector (#207 Item 2) ---
    # espn_freshness (above) catches a GLOBAL ESPN outage; this catches a gap on a
    # SPECIFIC live game while other games still flow. Recoverable after the fact
    # via backfill_espn_win_prob.
    #
    # #1132 (#215E carryover): baseball was excluded on the claim "ESPN's baseball
    # summary returns an empty winprobability array" — but prod shows ESPN DOES
    # capture MLB win-prob (1,538 espn baseball_mlb rows in win_prob_snapshots),
    # so the detector was blind to live-MLB ESPN gaps (a false NEGATIVE). Baseball
    # is now included. To avoid the false-POSITIVE class (flagging a live game
    # ESPN simply never covers — MLB ESPN coverage is not universal), the check is
    # gated on `EXISTS(any prior espn snapshot for this event)`: it fires only when
    # ESPN WAS actively capturing this game and then went silent for 15 min — a
    # real mid-game stop. This gate also strictly tightens the other sports.
    # status='live' self-gates against off-season false alarms (no live games =>
    # count 0 => pass).
    #
    # #1132 (Dec 2026): ESPN's number going quiet is not our reads stopping. On Dec 19
    # it published no chance for 50 minutes of event 15363915 while we read the game
    # about once a minute, and the check paged for it. The same pass writes our own
    # `stat_model` reading, so a game counts only when NEITHER source has been read for
    # 15 minutes. And "read" is `valid_until`: a value that holds still (halftime, a
    # rout) keeps its first `captured_at` and only its `valid_until` moves (#7617).
    {
        "name": "espn_capture_gap",
        "query": (
            "SELECT COUNT(*) FROM events e "
            "JOIN sports s ON s.id = e.sport_id "
            "WHERE e.status = 'live' "
            "AND e.espn_id IS NOT NULL "
            "AND (s.key LIKE 'basketball%' OR s.key LIKE 'americanfootball%' "
            "     OR s.key LIKE 'icehockey%' OR s.key LIKE 'baseball%') "
            # ESPN was actively covering this game (>=1 espn snapshot ever) ...
            "AND EXISTS (SELECT 1 FROM win_prob_snapshots wp "
            "     WHERE wp.event_id = e.id AND wp.source = 'espn') "
            # ... and our ESPN pass has read nothing for 15 min (a real mid-game stop).
            "AND NOT EXISTS (SELECT 1 FROM win_prob_snapshots wp "
            "     WHERE wp.event_id = e.id AND wp.source IN ('espn', 'stat_model') "
            "     AND GREATEST(wp.captured_at, COALESCE(wp.valid_until, wp.captured_at)) "
            "         > NOW() - INTERVAL '15 minutes')"
        ),
        "threshold": 0,
        "comparison": "lte",
        "severity": "P1",
        "message": "A live NBA/NFL/NHL/MLB game ESPN was covering has had no reading from our ESPN pass in 15 min (neither ESPN's chance nor our model's) — live capture gap; its chart will lose the curve (recoverable via backfill_espn_win_prob)",
    },
    # --- Output freshness (P1) ---
    #
    # CAL-P017 (Alex, 2026-08-08), named failure: an EIGHT-DAY silent publish
    # failure that ended in a 503. `precompute_calibration_main` ran every hour
    # and FAILED every hour — phase `futures`, stage `read:futures_population`,
    # statement timeout at 22.5 min — while nothing published after 2026-08-02
    # 03:23Z. /api/calibration served a progressively staler curve for a week and
    # then went fully dark when the last-good copy crossed SERVE_MAX_AGE_S.
    #
    # Nothing was watching the OUTPUT. Every existing check here watches an input
    # (did source X land rows?) or a process; a task that runs on schedule and
    # fails on schedule looks healthy to all of them, and `task-metrics` counts
    # it as having run. The ruling this encodes: **watch output freshness
    # directly, never infer it from process health.**
    #
    # Two beats, not one: the precompute is daily (215-B, Nov 16 2026; it was
    # hourly when this was written), so a single miss is a blip
    # (a deploy, a lock, one slow run) and firing on it would train the reader to
    # ignore the alarm. Two consecutive misses is a pattern.
    #
    # A MISSING row must FAIL, not pass. COALESCE over the subquery yields a
    # large sentinel age rather than NULL, because "no snapshot has ever been
    # published" is strictly worse than a stale one — and passes_threshold()
    # treats a NULL under `lte` as a PASS (correct for coverage checks, exactly
    # wrong here). Do not "simplify" this to a bare MAX().
    {
        "name": "calibration_publish_age",
        "query": (
            "SELECT COALESCE("
            "  (SELECT EXTRACT(EPOCH FROM (NOW() - generated_at)) / 3600.0"
            "     FROM durable_state_snapshots"
            "    WHERE identity = 'calibration:main'),"
            "  99999)"
        ),
        # Attached to the alert only when it fails: WHICH phase broke, so the
        # issue says "phase futures timed out at 22.5 min" rather than
        # "calibration is stale". The ledger is written by every run, including
        # the ones that fail, which is exactly why it is the useful witness.
        #
        # CAL-P023: the phase half alone was NOT enough, and production proved
        # it. Issue #1604 (auto-filed 2026-08-09 09:46 PT, the first live firing
        # of this check) named `phase: futures, phase_status: cancelled,
        # duration_ms: 726557` and then `detail: ''` — because a phase CANCELLED
        # by the build's own budget writes no detail, unlike one that dies on a
        # statement timeout. So the alert said WHICH phase and not WHERE in it,
        # which is the half CAL-P017 actually promised ("stage
        # read:futures_population").
        #
        # The stage breakdown was never in `phases[]` to be read: the runner
        # accumulates it in a TOP-LEVEL `stages` map (see
        # `calibration_phase_ledger.record_stage`). Hence the UNION — phases
        # first, then the stage map ordered by cost, which is what turns
        # "futures was cancelled" into "it spent 626s in read:futures_unit and
        # invalidated its cursor". That cursor line is diagnostic gold: it
        # distinguishes a build that is slow from one that is not converging.
        "context_query": (
            "SELECT terminal, published, phase, phase_status, detail, duration_ms"
            "  FROM ("
            "   SELECT NULL::text AS terminal,"
            "          NULL::text AS published,"
            "          'clock:calibration:main' AS phase,"
            "          'snapshot' AS phase_status,"
            "          'generated_at=' || to_char(generated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')"
            "            || ' age_h=' || round((EXTRACT(EPOCH FROM (NOW() - generated_at)) / 3600.0)::numeric, 2)::text AS detail,"
            "          NULL::text AS duration_ms,"
            "          -1 AS ord, 1::bigint AS cost"
            "     FROM durable_state_snapshots"
            "    WHERE identity = 'calibration:main'"
            "   UNION ALL"
            "   SELECT payload #>> '{terminal}' AS terminal,"
            "          payload #>> '{outcome,published}' AS published,"
            "          'clock:phase_ledger' AS phase,"
            "          'ledger' AS phase_status,"
            "          'recorded_at=' || to_char(generated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')"
            "            || COALESCE(' gen=' || (payload #>> '{outcome,artifact_generation}'), '') AS detail,"
            "          NULL::text AS duration_ms,"
            "          -1 AS ord, 0::bigint AS cost"
            "     FROM durable_state_snapshots"
            "    WHERE identity = 'calibration:main:phase_ledger'"
            "   UNION ALL"
            "   SELECT payload #>> '{terminal}' AS terminal,"
            "          payload #>> '{outcome,published}' AS published,"
            "          ph.value #>> '{name}' AS phase,"
            "          ph.value #>> '{status}' AS phase_status,"
            "          left(COALESCE(ph.value #>> '{detail}', ''), 300) AS detail,"
            "          ph.value #>> '{duration_ms}' AS duration_ms,"
            "          0 AS ord, 0::bigint AS cost"
            "     FROM durable_state_snapshots,"
            "          jsonb_array_elements(payload -> 'phases') AS ph"
            "    WHERE identity = 'calibration:main:phase_ledger'"
            "      AND ph.value #>> '{status}' NOT IN ('complete', 'resumed')"
            "   UNION ALL"
            "   SELECT payload #>> '{terminal}',"
            "          payload #>> '{outcome,published}',"
            "          'stage:' || st.key,"
            "          NULL, NULL,"
            "          st.value #>> '{}',"
            "          1 AS ord,"
            "          COALESCE((st.value #>> '{}')::bigint, 0)"
            "     FROM durable_state_snapshots,"
            "          jsonb_each(COALESCE(payload -> 'stages', '{}'::jsonb)) AS st"
            "    WHERE identity = 'calibration:main:phase_ledger'"
            "  ) x"
            " ORDER BY ord, cost DESC"
            " LIMIT 10"
        ),
        "threshold": 49,  # hours: two daily beats + 1 h (215-B; was 2 at hourly)
        "comparison": "lte",
        "severity": "P1",
        # Queue 324: the second half of this sentence used to promise a 503 the
        # system deliberately does not have. CAL-P017 (Alex, 2026-08-08) made the
        # route serve the newest durable snapshot at ANY age, dated and declared;
        # #1680 then fired with a 8.9-day-old curve and a title asserting the page
        # was about to go dark. It was not, and never would.
        #
        # This matters because the alert's text is the first thing a responder
        # reads, and it was pointing at the wrong half of the system: at the
        # serving guard (working as designed) instead of at the producer (stopped
        # for nine days). An alarm that describes imaginary behaviour costs every
        # future responder the same wrong first hour.
        "message": (
            "No successful calibration publish in over 49 hours (2 daily beats + 1 h) — "
            "the PRODUCER has stopped or lagged. /api/calibration is NOT dark and will not "
            "go dark: it serves the newest durable snapshot at any age, dated and "
            "declared availability=stale (CAL-P017 — it never 503s for age "
            "alone). Investigate the precompute phase ledger, not the serving "
            "guard"
        ),
    },
]


def passes_threshold(value: Any, check: dict[str, Any]) -> bool:
    """Return True if the check value meets the threshold (i.e. passes)."""
    if value is None:
        # NULL from DB means no data — treat as a pass for coverage checks
        # (0 resolved markets = nothing to cover) but fail for freshness
        if check["comparison"] == "gte" and check["threshold"] >= 1:
            return False
        return True

    v = float(value)
    comparison = check.get("comparison", "gte")
    threshold = float(check["threshold"])

    if comparison == "gte":
        return v >= threshold
    elif comparison == "lte":
        return v <= threshold
    elif comparison == "eq":
        return v == threshold
    else:
        return v >= threshold


# ---------------------------------------------------------------------------
# Diagnosis
#
# #215E (2026-07-20): the diagnosis was GPT-4o-mini given only the check name +
# value with NO real schema — so it hallucinated fake tables (`espn_data`),
# fake endpoints (`/api/admin/logs?service=espn`), placeholder URLs
# (`http://<your-platform-url>/...`), and the wrong ESPN API. That garbage
# shipped verbatim into both the alert email AND the GitHub issue body (#1149),
# actively misleading whoever picked up the alert. The LLM added zero signal
# over a deterministic template and one real failure mode (hallucination), so
# the LLM call is REMOVED. Diagnoses are now deterministic, per-check, and cite
# only REAL admin endpoints/tables/runbooks (all verified 2026-07-20).
# ---------------------------------------------------------------------------

# Real, verified admin surface — safe to cite in alert bodies.
_CELERY_DEBUG = "curl -s -H \"Authorization: Bearer $ADMIN_TOKEN\" \"$BAINLUCK_API/api/admin/celery-debug\""
_QUOTA = "curl -s -H \"Authorization: Bearer $ADMIN_TOKEN\" \"$BAINLUCK_API/api/admin/dashboard\"  # quota block"
_LINK_RATE = "curl -s -H \"Authorization: Bearer $ADMIN_TOKEN\" \"$BAINLUCK_API/api/admin/prediction-markets/link-rate\""


def _dbq(sql: str) -> str:
    """Render a real /api/admin/db-query POST for the given read-only SQL.

    The body sits in a single-quoted shell word, so a quote in the SQL is written
    the way a shell reads one. Without that a pasted command lost its quotes.
    """
    sql = sql.replace("'", "'\\''")
    return (
        "curl -s -H \"Authorization: Bearer $ADMIN_TOKEN\" -H \"Content-Type: application/json\" "
        f"-X POST \"$BAINLUCK_API/api/admin/db-query\" -d '{{\"sql\":\"{sql}\"}}'"
    )


def _deterministic_fallback(check: dict[str, Any], value: Any) -> str:
    """Generate a deterministic, real-endpoint diagnosis for a failed check.

    (Named `_deterministic_fallback` for back-compat; it is now the ONLY path.)
    Cites only verified admin endpoints/tables — never an LLM guess.
    """
    name = check["name"]
    severity = check["severity"]

    # ESPN / MLB win-prob freshness are LIVE-GATED (#215E): they fire only when a
    # coverable game existed but produced no snapshots — so this is a REAL capture
    # gap, not an empty slate. Point the responder at the realtime worker + the
    # specific polling task rather than "the slate is quiet."
    if name in ("espn_freshness", "mlb_win_prob_freshness"):
        src = "espn" if name.startswith("espn") else "mlb"
        task = "sync_espn_live_events" if src == "espn" else "sync_mlb_win_probability"
        cadence = "60s" if src == "espn" else "120s"
        upstream = "ESPN" if src == "espn" else "MLB Stats API"
        coverable = "ESPN-matched" if src == "espn" else "MLB"
        gap_sql = _dbq(
            "SELECT source, MAX(captured_at) FROM win_prob_snapshots "
            f"WHERE source='{src}' GROUP BY source"
        )
        odds_sql = _dbq(
            "SELECT COUNT(*), MAX(captured_at) FROM odds_snapshots "
            "WHERE captured_at > NOW() - INTERVAL '1 hour'"
        )
        return (
            f"**Root cause:** This check is LIVE-GATED — it fired because a live/recent "
            f"{coverable} game existed in the last 12h but ZERO `{src}` rows landed in "
            f"`win_prob_snapshots`. That is a real capture gap (not an empty slate). "
            f"Likely: the `{task}` task ({cadence}, realtime queue) is failing/stuck, the "
            f"realtime worker is down, or the upstream ({upstream}) changed/errored. "
            f"Recoverable after the fact via backfill.\n\n"
            f"**Investigation steps:**\n"
            f"1. Realtime worker + queue depth (if odds are also stale, the whole realtime "
            f"worker is down): `{_CELERY_DEBUG}`\n"
            f"2. Confirm the gap and which games lacked capture:\n   `{gap_sql}`\n"
            f"3. Cross-check odds capture on the same realtime queue is alive:\n   `{odds_sql}`\n"
            f"4. Check Sentry for `{task}` errors; check the Heroku worker-realtime dyno.\n\n"
            f"**Claude Code prompt:** A live-gated {src} win-prob freshness alert ({severity}) "
            f"fired — a coverable game produced no snapshots. Verify the realtime worker is up "
            f"(fresh odds_snapshots => worker fine => suspect `{task}` specifically), check "
            f"Sentry for that task, then backfill the gap window."
        )

    if "freshness" in name:
        # Derive the real window from the query rather than hardcoding "6+ hours".
        q = check.get("query", "")
        window = "the configured window"
        for hrs in ("48 hours", "24 hours", "12 hours", "6 hours"):
            if hrs in q:
                window = hrs
                break
        source = name.replace("_freshness", "").replace("odds_api", "Odds API")
        confirm_sql = _dbq(
            "SELECT COUNT(*), MAX(updated_at) FROM futures_markets WHERE source = ..."
        )
        return (
            f"**Root cause:** {source} ingestion wrote no rows in {window}. The polling "
            f"task may be failing, the upstream API may be down, or the Celery worker may "
            f"be unhealthy (note gotchas #38/#39 — GIL/Redis hangs can SIGKILL a poll "
            f"before commit).\n\n"
            f"**Investigation steps:**\n"
            f"1. Celery queue/worker health: `{_CELERY_DEBUG}`\n"
            f"2. Confirm the freshness gap directly:\n   `{confirm_sql}`\n"
            f"3. Check Sentry for recent task errors; check the relevant Heroku worker dyno.\n"
            f"4. Manually trigger the polling task via its admin endpoint if the worker is up.\n\n"
            f"**Claude Code prompt:** Investigate why {source} ingestion stopped ({severity}); "
            f"the watchdog saw 0 updates in {window}. Check Celery health, Sentry, upstream API."
        )
    elif "winner_coverage" in name:
        source = name.replace("_winner_coverage", "")
        backfill_status = (
            "curl -s -H \"Authorization: Bearer $ADMIN_TOKEN\" "
            "\"$BAINLUCK_API/api/admin/backfill-winners/status\""
        )
        # The check's own statement, so the number a responder reads is this one.
        gap_sql = _dbq(_winner_coverage_query(source))
        return (
            f"**What this says:** more than 1% of {source} outcomes in markets that "
            f"settled between 1 and 14 days ago have no result, and the venue did not "
            f"void them. It does not say why. The graders can be running and still be "
            f"behind, so read how many each run selected and graded before calling "
            f"anything stalled.\n\n"
            f"**Investigation steps:**\n"
            f"1. Backfill status: `{backfill_status}`\n"
            f"2. Celery task health / recent failures: `{_CELERY_DEBUG}`\n"
            f"3. Verify {source} API is returning resolution data.\n"
            f"4. Confirm the gap: `{gap_sql}`\n\n"
            f"**Claude Code prompt:** Investigate why {source} winner coverage dropped "
            f"({severity}). Check backfill_winners logs and resolution data sources."
        )
    elif "sparsity" in name:
        sparse_sql = _dbq(
            "SELECT e.id, s.key, e.status, e.commence_time, "
            "(SELECT COUNT(*) FROM odds_snapshots os WHERE os.event_id=e.id "
            "AND os.captured_at > NOW() - INTERVAL '48 hours') AS n "
            "FROM events e JOIN sports s ON s.id=e.sport_id "
            "WHERE e.status IN ('live','scheduled') "
            "AND e.commence_time BETWEEN NOW()-INTERVAL '12 hours' "
            "AND NOW()+INTERVAL '1 hour' ORDER BY n"
        )
        return (
            f"**Root cause:** A Tier-1 event active in the last 12h has <10 odds snapshots "
            f"in 48h. Either odds polling is throttled (quota LIVE_ONLY/FULL_STOP), the "
            f"realtime worker is degraded, or the event is unlinked/duplicated so its "
            f"snapshots landed on a sibling event (distinguish our bug from an upstream gap "
            f"— esports/NPB/off-brand are excluded by design).\n\n"
            f"**Investigation steps:**\n"
            f"1. Quota / circuit-breaker mode: `{_QUOTA}`\n"
            f"2. Realtime queue health: `{_CELERY_DEBUG}`\n"
            f"3. Identify the sparse events + snapshot counts:\n   `{sparse_sql}`\n"
            f"4. If a Tier-1 game has 0 lines, check it isn't a duplicate/unlinked event: `{_LINK_RATE}`\n\n"
            f"**Claude Code prompt:** Investigate sparse odds coverage on an active Tier-1 event "
            f"({severity}). Check quota/circuit-breaker, realtime worker, and event linkage."
        )
    else:
        return (
            f"**Root cause:** Data quality check '{name}' failed with value {value} "
            f"(threshold: {check.get('threshold')}, {check.get('comparison', 'gte')}).\n\n"
            f"**Investigation steps:**\n"
            f"1. Celery queue/worker health: `{_CELERY_DEBUG}`\n"
            f"2. Review Sentry for related errors.\n"
            f"3. Re-run the check's query via `$BAINLUCK_API/api/admin/db-query` to confirm.\n\n"
            f"**Claude Code prompt:** Investigate data quality check '{name}' failure ({severity})."
        )


def get_llm_diagnosis(check: dict[str, Any], value: Any) -> str:
    """Return a deterministic, real-endpoint diagnosis.

    Kept for back-compat; the LLM path was removed in #215E (it hallucinated fake
    schema/URLs into live alerts — see the module comment above).
    """
    return _deterministic_fallback(check, value)


# ---------------------------------------------------------------------------
# Email alert
# ---------------------------------------------------------------------------

def _build_alert_email_html(
    check: dict[str, Any],
    value: Any,
    diagnosis: str,
) -> str:
    """Build an HTML email body for a data quality alert."""
    safe_name = html.escape(check["name"])
    safe_message = html.escape(check["message"])
    safe_severity = html.escape(check["severity"])
    safe_diagnosis = html.escape(diagnosis).replace("\n", "<br>")

    return f"""\
<div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; max-width: 600px; margin: 0 auto; color: #1a1a1a;">
    <div style="background: {'#dc2626' if check['severity'] == 'P0' else '#f59e0b'}; color: white; padding: 12px 16px; border-radius: 8px 8px 0 0;">
        <strong>{safe_severity} Alert:</strong> {safe_name}
    </div>
    <div style="border: 1px solid #e5e7eb; border-top: none; padding: 16px; border-radius: 0 0 8px 8px;">
        <p style="font-size: 15px; margin: 0 0 12px;"><strong>What happened:</strong> {safe_message}</p>
        <table style="width: 100%; border-collapse: collapse; margin: 12px 0;">
            <tr><td style="padding: 6px 0; color: #6b7280;">Current value</td><td style="padding: 6px 0; font-weight: 600;">{value}</td></tr>
            <tr><td style="padding: 6px 0; color: #6b7280;">Threshold</td><td style="padding: 6px 0;">{check['threshold']}</td></tr>
            <tr><td style="padding: 6px 0; color: #6b7280;">Severity</td><td style="padding: 6px 0;">{safe_severity}</td></tr>
        </table>
        <div style="background: #f9fafb; padding: 12px; border-radius: 6px; margin-top: 12px;">
            <strong>Diagnosis:</strong><br>{safe_diagnosis}
        </div>
        <p style="font-size: 13px; color: #6b7280; margin-top: 16px;">
            <a href="https://bainluck.com/admin" style="color: #2563eb;">Admin Dashboard</a> |
            <a href="https://api.bainluck.com/docs" style="color: #2563eb;">API Docs</a>
        </p>
    </div>
</div>"""


def send_alert_email(check: dict[str, Any], value: Any, diagnosis: str) -> bool:
    """Send an alert email via Gmail OAuth (reuses bug_notifications pattern)."""
    from app.tasks.bug_notifications import (
        GMAIL_CLIENT_ID,
        GMAIL_CLIENT_SECRET,
        GMAIL_REFRESH_TOKEN,
        _send_gmail,
    )

    if not all([GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET, GMAIL_REFRESH_TOKEN]):
        logger.warning("Gmail OAuth not configured, skipping alert email")
        return False

    recipients_str = os.environ.get("DAILY_DIGEST_RECIPIENTS", "")
    recipients = [r.strip() for r in recipients_str.split(",") if r.strip()]
    if not recipients:
        logger.warning("DAILY_DIGEST_RECIPIENTS not set, skipping alert email")
        return False

    subject = f"[Bain Luck Alert] {check['severity']}: {check['message']}"
    body_html = _build_alert_email_html(check, value, diagnosis)

    sent_any = False
    for email in recipients:
        try:
            if _send_gmail(email, subject, body_html):
                sent_any = True
        except Exception as exc:
            logger.error("Failed to send alert email to %s: %s", email, exc)

    return sent_any


# ---------------------------------------------------------------------------
# GitHub Issue creation
# ---------------------------------------------------------------------------

_WATCHDOG_MARKER = "watchdog-alert-fingerprint"


def watchdog_alert_fingerprint(check_name: str, dimension: str | None = None) -> str:
    """Stable 12-char fingerprint for a watchdog CONDITION (Queue #328).

    Keyed on the condition identity — ``check_name`` plus an optional
    ``dimension`` — and deliberately NOT on the rendered title. Titles embed the
    observed value and threshold, both of which move between firings, so a
    title-keyed dedupe silently stops deduping the moment a number changes. That
    is not hypothetical: ``calibration_publish_age`` filed #1680 ("no calibration
    publish since 2026-08-02 (8.9 days)") and then #1759 ("no successful
    calibration publish in over 2 hours") for the very same condition.

    The hex-digest form is required, not cosmetic. The one shared declaration
    parser (``sentinel_filing._DECLARED_FINGERPRINT_RE``) only recognises
    ``<marker>:<hex 6-40>``, so writing a raw ``check_name`` here would produce a
    body whose marker never matches — dedupe that looks implemented in review and
    files a duplicate on every run.
    """
    key = f"watchdog:{check_name}"
    if dimension:
        key = f"{key}:{dimension}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _watchdog_title_prefix(check_name: str) -> str:
    """Title-prefix dedup fallback — 1:1 with the condition fingerprint.

    Stable through the check name; everything after it is the message, which
    carries the moving value. Used only on the RED dedup path (never on close),
    so an edited-away body declaration still de-dups but a human-filed lookalike
    is never auto-closed."""
    return f"[Data Quality] {check_name}: "


def _has_open_canonical(check_name: str, open_issues: Any) -> bool:
    """True only when this condition's canonical issue is KNOWN to be open.

    Deliberately conservative in one direction: an unreadable/absent snapshot
    returns False, so the run proceeds to the rail rather than silently skipping.
    The rail then makes the real decision and no-ops explicitly if it also cannot
    read the board. An unknown must never be resolved here into "already
    handled" — that is how a condition goes unfiled during an outage."""
    from app.tasks.sentinel_filing import OpenIssuesResult, find_matching_issue

    if isinstance(open_issues, OpenIssuesResult):
        if not open_issues.ok:
            return False
        snapshot = open_issues.issues
    elif isinstance(open_issues, list):
        snapshot = open_issues
    else:
        return False
    return (
        find_matching_issue(
            snapshot,
            watchdog_alert_fingerprint(check_name),
            _WATCHDOG_MARKER,
            _watchdog_title_prefix(check_name),
        )
        is not None
    )


def build_alert_issue_title(check: dict[str, Any]) -> str:
    title = f"[Data Quality] {check['name']}: {check['message']}"
    # Truncate title to 256 chars (GitHub limit)
    if len(title) > 256:
        title = title[:253] + "..."
    return title


def build_alert_issue_body(check: dict[str, Any], value: Any, diagnosis: str) -> str:
    """Issue body carrying the canonical fingerprint declaration.

    The declaration line is what makes this condition de-dupable forever; the
    ``(dedupe key — do not remove)`` annotation is part of the parser's contract,
    not a comment."""
    fp = watchdog_alert_fingerprint(check["name"])
    return (
        f"## Data Quality Alert\n\n"
        f"`{_WATCHDOG_MARKER}:{fp}`  (dedupe key — do not remove)\n\n"
        f"**Severity:** {check['severity']}  \n"
        f"**Check:** `{check['name']}`  \n"
        f"**Current value:** `{value}`  \n"
        f"**Threshold:** `{check['threshold']}` ({check.get('comparison', 'gte')})  \n\n"
        f"### What happened\n\n"
        f"{check['message']}\n\n"
        f"### Diagnosis\n\n"
        f"{diagnosis}\n\n"
        f"### Recurrence\n\n"
        f"This is the canonical issue for the `{check['name']}` condition. Later "
        f"firings COMMENT here rather than filing a sibling. If this issue is "
        f"closed and the condition fires again, the watchdog opens a FRESH issue "
        f"for that new episode and cross-references this one — a recurrence after "
        f"a fix is real news and must not be buried in an immortal thread.\n\n"
        f"---\n"
        f"*Auto-created by data quality watchdog. "
        f"[Admin Dashboard](https://bainluck.com/admin)*"
    )


def reconcile_alert_issue(
    check: dict[str, Any],
    value: Any,
    diagnosis: str,
    open_issues: Any = None,
    evidence: str = "",
) -> dict:
    """File-or-comment this condition's canonical issue via the shared rail.

    ``evidence`` is the check's ``context_query`` block, already part of
    ``diagnosis`` for a new issue. A repeat puts it in its comment, because a count
    alone could not be traced a day later (#12833). It is never written over the
    issue's own text: people keep status notes there (#4057, #6564).

    Returns the rail's result dict; ``action`` is one of ``filed`` /
    ``commented`` / ``dedup_unknown_no_op`` / ``filing_deferred`` /
    ``skipped_no_token`` / ``comment_failed`` / ``error``.

    ``dedup_unknown_no_op`` is the important one: when the open-issue read fails
    or truncates, the rail refuses to act rather than treating an unreadable
    board as an empty one. That is the difference between "nothing is open" and
    "we could not tell" — collapsing them is how a duplicate gets filed during an
    outage (gotcha #53's shape)."""
    from app.tasks.sentinel_filing import reconcile_issue

    check_name = check["name"]
    severity = check["severity"].lower()
    fp = watchdog_alert_fingerprint(check_name)

    return reconcile_issue(
        red=True,
        fingerprint=fp,
        marker_key=_WATCHDOG_MARKER,
        labels=[f"priority:{severity}", "alert-intake", "needs-agent"],
        title=build_alert_issue_title(check),
        body=build_alert_issue_body(check, value, diagnosis),
        title_prefix=_watchdog_title_prefix(check_name),
        red_comment=(
            f"Watchdog re-observed **{check_name}** at "
            f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} — "
            f"value `{value}`, threshold `{check['threshold']}` "
            f"({check.get('comparison', 'gte')}), severity {check['severity']} "
            f"(fingerprint `{fp}`).\n\n"
            f"{check['message']}\n\n"
            + (f"{evidence}\n\n" if evidence else "")
            + "Still open — recurrence recorded here rather than filed as a new issue."
        ),
        open_issues=open_issues,
    )


def create_alert_issue(
    check: dict[str, Any],
    value: Any,
    diagnosis: str,
) -> int | None:
    """Back-compat shim: reconcile this condition, return the issue number.

    Prefer ``reconcile_alert_issue`` — it returns the full action so a caller can
    distinguish "filed" from "commented" from "could not read the board", which
    is exactly the distinction the counters exist to report."""
    res = reconcile_alert_issue(check, value, diagnosis)
    return res.get("issue")


# ---------------------------------------------------------------------------
# Redis comment/email rate-limiter
#
# This TTL used to BE the dedupe, which is the wrong job for a TTL: keyed on the
# check name with no reference to the board, it let a still-failing condition
# file a fresh issue every day once the key expired. Dedupe now lives on the
# filing rail (open-issue fingerprint match). What is left here is a rate limit
# on the recurrence comment and the alert email, so a flapping condition does not
# comment on every run. It must never again decide whether to FILE.
# ---------------------------------------------------------------------------

def _check_redis_dedup(check_name: str) -> bool:
    """Return True if this check already commented/emailed in the last 24h.

    Note the failure direction: a Redis fault returns False (allow), because
    over-commenting is a nuisance and silence is a missed alert. This is safe
    precisely BECAUSE it no longer gates filing — the rail's own
    ``dedup_unknown_no_op`` handles the unreadable-board case, where the safe
    direction is the opposite one (do nothing)."""
    try:
        from app.tasks.redis_state import get_redis_client

        r = get_redis_client()
        key = f"watchdog:alert:{check_name}"
        return r.get(key) is not None
    except Exception as exc:
        logger.warning("Redis dedup check failed (allowing alert): %s", exc)
        return False


def _set_redis_dedup(check_name: str, issue_number: int | None = None) -> None:
    """Mark this check as commented/emailed for 24h (rate limit, not dedupe)."""
    try:
        from app.tasks.redis_state import get_redis_client

        r = get_redis_client()
        key = f"watchdog:alert:{check_name}"
        r.setex(key, 86400, str(issue_number or "alerted"))
    except Exception as exc:
        logger.warning("Redis dedup set failed: %s", exc)


# ---------------------------------------------------------------------------
# Main task
# ---------------------------------------------------------------------------

async def _run_context_query(session, check: dict[str, Any]) -> str:
    """Failure-only evidence for a check that declares a ``context_query``.

    CAL-P017. Returns a markdown block for the alert body, or ``""`` when the
    check declares no context query, the query returns nothing, or it fails.

    **Never raises.** An alert that fires with a plain diagnosis is a good
    outcome; an alert suppressed because its garnish query blew up is not. The
    rollback on failure matters as much as the catch: a failed statement aborts
    the asyncpg transaction, so without it every subsequent check would die with
    ``InFailedSQLTransactionError`` — the #1001 cascade, re-entered through a new
    door.
    """
    sql = check.get("context_query")
    if not sql:
        return ""
    try:
        rows = (await session.execute(text(sql))).mappings().all()
    except Exception as exc:
        logger.warning(
            "Watchdog context query failed for '%s': %s", check.get("name"), exc
        )
        try:
            await session.rollback()
        except Exception:
            logger.warning("Rollback after context-query failure also failed", exc_info=True)
        return ""
    if not rows:
        return ""
    lines = [
        "### Evidence",
        "",
        *(
            "- " + ", ".join(f"**{k}**: `{v}`" for k, v in row.items() if v is not None)
            for row in rows
        ),
    ]
    return "\n".join(lines)


async def _run_data_quality_watchdog() -> dict[str, Any]:
    """Run all data quality checks and fire alerts for failures."""
    stats: dict[str, Any] = {
        "checks_run": 0,
        "checks_passed": 0,
        "alerts_fired": 0,
        "alerts_deduped": 0,
        # Queue #328 counters — the point of the migration is that these are
        # distinguishable. "It filed" and "it commented" and "it could not read
        # the board" all used to look like one number.
        "issues_filed": 0,
        "issues_commented": 0,
        # RE-FILE POLICY (Queue #328 Item 4, decided here and recorded in #1727):
        # dedupe against OPEN issues ONLY. A condition that fires, is fixed, is
        # closed, and fires again months later gets a FRESH issue for that new
        # episode — it does not reopen the old one. A recurrence after a fix is
        # real news; folding it back into an immortal thread destroys exactly the
        # signal this rail exists to produce, and it is the same call the sibling
        # sentinels already make ("a future recurrence opens a fresh episode").
        # So this counter is structurally 0 under the chosen policy; it is kept
        # visible rather than dropped so the policy is legible from the output.
        "issues_reopened": 0,
        "recurrence_policy": "fresh-episode-per-recurrence (no reopen)",
        "dedup_unknown_no_op": 0,
        "errors": [],
        "results": {},
    }

    # ONE open-issue snapshot for the whole run (typed): every condition dedups
    # against the same strongly-consistent REST read instead of one round-trip
    # each. ok=False propagates to every reconcile as dedup_unknown_no_op.
    try:
        from app.tasks.sentinel_filing import fetch_open_alert_issues

        open_issues = fetch_open_alert_issues()
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Watchdog: open-issue snapshot failed: %s", exc)
        open_issues = None

    from app.utils import busy_db_defer

    defer_coverage = busy_db_defer.should_defer("data_quality_watchdog winner coverage")
    stats["checks_deferred"] = 0

    from app.utils.statement_timeout import is_statement_timeout

    stats["checks_timed_out"] = 0
    async with get_task_session() as session:
        # B-8: cheap checks first (stable sort), the census checks last.
        for check in sorted(CHECKS, key=lambda c: bool(c.get("busy_db_deferrable"))):
            check_name = check["name"]
            if defer_coverage and check.get("busy_db_deferrable"):
                # Not run is not passed: no value, no verdict, no filing.
                stats["checks_deferred"] += 1
                stats["results"][check_name] = {
                    "deferred": busy_db_defer.DEFERRED_REASON,
                    "severity": check["severity"],
                }
                continue
            try:
                await session.execute(
                    text("SELECT set_config('statement_timeout', :ms, true)"),
                    {"ms": f"{int(check.get('timeout_ms', WATCHDOG_CHECK_TIMEOUT_MS))}ms"},
                )
                result = await session.execute(text(check["query"]))
                value = result.scalar()
                stats["checks_run"] += 1
                stats["results"][check_name] = {
                    "value": float(value) if value is not None else None,
                    "threshold": check["threshold"],
                    "passed": passes_threshold(value, check),
                    "severity": check["severity"],
                    "message": check["message"],
                }

                if passes_threshold(value, check):
                    stats["checks_passed"] += 1
                    continue

                # Check failed. The 24h key is a COMMENT rate limit, not a
                # filing gate: it may suppress a repeat comment/email, but it
                # must never suppress the file when nothing is open for this
                # condition. So we only short-circuit when the key is hot AND the
                # board already holds this condition's canonical open issue.
                rate_limited = _check_redis_dedup(check_name)
                if rate_limited and _has_open_canonical(check_name, open_issues):
                    stats["alerts_deduped"] += 1
                    stats["results"][check_name]["deduped"] = True
                    logger.info(
                        "Watchdog check '%s' failed; canonical issue already open "
                        "and commented within 24h — rate-limited",
                        check_name,
                    )
                    continue

                # Fire alert
                logger.warning(
                    "Watchdog check '%s' FAILED: value=%s threshold=%s severity=%s",
                    check_name,
                    value,
                    check["threshold"],
                    check["severity"],
                )
                # CAL-P017: a check may carry a ``context_query`` — extra
                # evidence gathered ONLY on failure and prepended to the
                # diagnosis, so the filed issue names the proximate cause
                # instead of restating the symptom. Run inside its own
                # try/except and its own savepoint discipline: this is
                # diagnostic garnish, and it must never turn a fired alert into
                # a swallowed one (or abort the transaction for the checks after
                # it — #1001's cascade).
                context = await _run_context_query(session, check)
                diagnosis = get_llm_diagnosis(check, value)
                if context:
                    diagnosis = f"{context}\n\n{diagnosis}"

                # Email — rate-limited by the same 24h key.
                if not rate_limited:
                    try:
                        send_alert_email(check, value, diagnosis)
                    except Exception as exc:
                        logger.error("Alert email failed for '%s': %s", check_name, exc)

                # GitHub Issue — file OR comment on the canonical open issue.
                issue_number = None
                try:
                    res = reconcile_alert_issue(
                        check, value, diagnosis, open_issues=open_issues, evidence=context,
                    )
                    action = res.get("action")
                    issue_number = res.get("issue")
                    stats["results"][check_name]["filing_action"] = action
                    if action == "filed":
                        stats["issues_filed"] += 1
                    elif action == "commented":
                        stats["issues_commented"] += 1
                    elif action == "dedup_unknown_no_op":
                        # The board could not be read. NOT a file, NOT a close.
                        stats["dedup_unknown_no_op"] += 1
                        logger.warning(
                            "Watchdog '%s': open-issue read unavailable (%s) — "
                            "no file, no close",
                            check_name,
                            res.get("error"),
                        )
                except Exception as exc:
                    logger.error("GitHub issue reconcile failed for '%s': %s", check_name, exc)

                # Arm the comment/email rate limit for the next 24h.
                _set_redis_dedup(check_name, issue_number)
                if issue_number:
                    stats["results"][check_name]["issue"] = issue_number

                stats["alerts_fired"] += 1

            except Exception as exc:
                if is_statement_timeout(exc):
                    # B-8: bounded, not broken. No value, no verdict, no filing.
                    stats["checks_timed_out"] += 1
                    stats["results"][check_name] = {
                        "timed_out": True,
                        "timeout_ms": int(check.get("timeout_ms", WATCHDOG_CHECK_TIMEOUT_MS)),
                        "severity": check["severity"],
                    }
                    logger.warning("Watchdog check '%s' hit its statement_timeout", check_name)
                    try:
                        await session.rollback()
                    except Exception:
                        # The timed-out statement already ended the transaction; a
                        # failed rollback must not stop the remaining checks.
                        logger.debug(
                            "Watchdog rollback after '%s' timeout failed", check_name, exc_info=True
                        )
                    continue
                logger.error("Watchdog check '%s' errored: %s", check_name, exc)
                stats["errors"].append({"check": check_name, "error": str(exc)[:200]})
                # #1001: a failed statement aborts the asyncpg transaction, so
                # EVERY subsequent check (and the post-loop link-rate/coverage
                # queries) then fail with InFailedSQLTransactionError — the
                # cascade that produced ~2,585 Sentry events from a single bad
                # check. Roll back so the next check runs in a clean transaction.
                try:
                    await session.rollback()
                except Exception:
                    pass

        # C-1 / B-8 (Fable, Nov 6): each check's bound is transaction-local
        # (`set_config(..., true)`) and the loop never commits, so end the
        # transaction here. Otherwise the link-rate and coverage snapshots below
        # run under the LAST check's 15/50 s bound instead of the resting one,
        # and one timeout there silences both drop alerts.
        try:
            await session.rollback()
        except Exception:
            logger.debug("Watchdog post-loop rollback failed", exc_info=True)

    # #1001: the watchdog must not fail SILENTLY. If any check raised an
    # exception (not merely failed a threshold), the monitor's "all clear" is
    # unreliable — surface it as a deduped P1 alert so a broken monitor is
    # visible instead of only landing in Sentry.
    self_rate_limited = _check_redis_dedup("watchdog_self_error")
    if stats["errors"] and not (
        self_rate_limited and _has_open_canonical("watchdog_self_error", open_issues)
    ):
        err_names = ", ".join(e["check"] for e in stats["errors"])
        self_check = {
            "name": "watchdog_self_error",
            "severity": "P1",
            "threshold": 0,
            "comparison": "eq",
            "message": (
                f"Data-quality watchdog checks ERRORED: {err_names}. The "
                "monitor's pass/fail signal is unreliable until these are fixed."
            ),
        }
        try:
            res = reconcile_alert_issue(
                self_check,
                len(stats["errors"]),
                "One or more watchdog check queries raised an exception "
                "(see the task result's errors list / Sentry).",
                open_issues=open_issues,
            )
            action = res.get("action")
            if action == "filed":
                stats["issues_filed"] += 1
            elif action == "commented":
                stats["issues_commented"] += 1
            elif action == "dedup_unknown_no_op":
                stats["dedup_unknown_no_op"] += 1
            _set_redis_dedup("watchdog_self_error", res.get("issue"))
            stats["alerts_fired"] += 1
        except Exception as exc:
            logger.error("Watchdog self-alert failed: %s", exc)

    # --- Link rate change detection ---
    # Snapshot per-sport/league link rates and alert on significant changes.
    try:
        link_rates = {}
        for source in ("kalshi", "polymarket"):
            lr_result = await session.execute(text(f"""
                SELECT llm_sport_category,
                       COUNT(*) AS total,
                       COUNT(*) FILTER (WHERE event_id IS NOT NULL) AS linked
                FROM futures_markets
                WHERE source = '{source}'
                  AND status = 'open'
                  AND llm_sport_category IS NOT NULL
                  AND (category IS NULL OR category NOT IN ('championship','award','season_win_total','player_futures','division','conference'))
                GROUP BY llm_sport_category
                HAVING COUNT(*) >= 5
            """))
            for row in lr_result.all():
                sport, total, linked = row[0], row[1], row[2]
                pct = round(100.0 * linked / max(total, 1), 1)
                link_rates[f"{source}:{sport}"] = pct

        from app.tasks.redis_state import record_link_rate_snapshot, get_link_rate_changes
        record_link_rate_snapshot(link_rates)

        changes = get_link_rate_changes(threshold_pp=5.0)
        drops = [c for c in changes if c.get("delta") is not None and c["delta"] < -5]
        if drops:
            for drop in drops:
                alert_msg = (
                    f"Link rate drop: {drop['key']} went from "
                    f"{drop['yesterday']}% to {drop['today']}% "
                    f"({drop['delta']:+.1f}pp)"
                )
                logger.warning(alert_msg)
                stats["alerts_fired"] += 1
            stats["link_rate_drops"] = drops

        stats["link_rate_snapshot"] = link_rates
    except Exception as exc:
        logger.warning("Link rate snapshot failed: %s", exc)

    # --- Event-level source coverage change detection ---
    # "What % of events have data from each source?" — the metric that
    # matches the user experience on event detail pages.
    try:
        from app.tasks.redis_state import record_source_coverage_snapshot, get_source_coverage_changes

        # Tier 1 sports only — these are the ones users actually look at
        _TIER1 = ("basketball_nba", "icehockey_nhl", "baseball_mlb",
                  "americanfootball_nfl", "basketball_wnba", "basketball_ncaab")
        _SOURCES = ("betting", "espn", "kalshi", "polymarket", "stat_model", "mlb")
        # Odds-API sport key → season_windows league slug (Queue #196 Item 3).
        # WNBA (summer) has no offseason window in season_windows → drops stay
        # real; NCAAB maps to a slug season_windows treats as always-active
        # unless a band is defined, so only the leagues with defined offseason
        # bands (nba/nhl/mlb/nfl) get seasonal suppression.
        _SPORT_KEY_TO_LEAGUE = {
            "basketball_nba": "nba",
            "icehockey_nhl": "nhl",
            "baseball_mlb": "mlb",
            "americanfootball_nfl": "nfl",
        }

        coverage = {}
        for sport in _TIER1:
            cov_result = await session.execute(text(f"""
                SELECT
                    COUNT(*) AS total,
                    COUNT(*) FILTER (WHERE win_probability_sources ? 'betting') AS has_betting,
                    COUNT(*) FILTER (WHERE win_probability_sources ? 'espn') AS has_espn,
                    COUNT(*) FILTER (WHERE win_probability_sources ? 'kalshi') AS has_kalshi,
                    COUNT(*) FILTER (WHERE win_probability_sources ? 'polymarket') AS has_polymarket,
                    COUNT(*) FILTER (WHERE win_probability_sources ? 'stat_model') AS has_stat_model,
                    COUNT(*) FILTER (WHERE win_probability_sources ? 'mlb') AS has_mlb
                FROM events e
                JOIN sports s ON e.sport_id = s.id
                WHERE s.key = :sport
                  AND e.status IN ('scheduled', 'live', 'completed', 'closed')
                  AND e.commence_time > NOW() - INTERVAL '7 days'
            """), {"sport": sport})
            row = cov_result.first()
            if row and row[0] > 0:
                total = row[0]
                for i, src in enumerate(_SOURCES):
                    pct = round(100.0 * row[i + 1] / total, 1)
                    coverage[f"{sport}:{src}"] = pct

        record_source_coverage_snapshot(coverage)

        cov_changes = get_source_coverage_changes(threshold_pp=5.0)
        cov_drops = [c for c in cov_changes if c.get("delta") is not None and c["delta"] < -5]
        if cov_drops:
            # Queue #196 Item 3 (r197's ask): a Tier-1 sport's source coverage
            # naturally falls when it stops playing (NBA/NHL in July, NCAAB in
            # summer). Those drops are the calendar, not a regression — annotate
            # them "seasonal" and do NOT count them as fired alerts (crying wolf),
            # while keeping them visible in the snapshot. Only ACTIVE-league drops
            # remain real alerts.
            from app.utils import season_windows

            real_drops, seasonal_drops = [], []
            for drop in cov_drops:
                league = _SPORT_KEY_TO_LEAGUE.get((drop.get("key") or "").split(":", 1)[0])
                note = season_windows.seasonal_note(league) if league else None
                if note:
                    drop["seasonal"] = True
                    drop["seasonal_note"] = note
                    seasonal_drops.append(drop)
                    logger.info(
                        "Source coverage drop (seasonal, suppressed): %s %+.1fpp — %s",
                        drop["key"], drop["delta"], note,
                    )
                    continue
                alert_msg = (
                    f"Source coverage drop: {drop['key']} went from "
                    f"{drop['yesterday']}% to {drop['today']}% "
                    f"({drop['delta']:+.1f}pp)"
                )
                logger.warning(alert_msg)
                stats["alerts_fired"] += 1
                real_drops.append(drop)
            stats["source_coverage_drops"] = real_drops
            if seasonal_drops:
                stats["source_coverage_drops_seasonal"] = seasonal_drops

        stats["source_coverage_snapshot"] = coverage
    except Exception as exc:
        logger.warning("Source coverage snapshot failed: %s", exc)

    logger.info(
        "Watchdog complete: %d/%d passed, %d alerts fired, %d deduped, %d errors",
        stats["checks_passed"],
        stats["checks_run"],
        stats["alerts_fired"],
        stats["alerts_deduped"],
        len(stats["errors"]),
    )

    # --- Cockpit verdict (#1132 / L2-140): persist a compact summary the Alex
    # Cockpit reads as a RED tile. A P0/P1 that only lands in an email + a GitHub
    # issue is a silent alert if nobody's looking there; the cockpit is the eye
    # that's always open. RED when any P0/P1 check is failing; AMBER on a P2
    # failure or a self-error (monitor unreliable); GREEN when all clear.
    try:
        from app.tasks.redis_state import get_redis_client

        failing = [
            {
                "name": name,
                "severity": r.get("severity"),
                "value": r.get("value"),
                "threshold": r.get("threshold"),
                "message": r.get("message"),
                "issue": r.get("issue"),
            }
            for name, r in stats["results"].items()
            # A busy-db deferred check was not run, and a B-8 timed-out check
            # produced no value; neither is red nor green.
            if not r.get("passed") and not r.get("deferred") and not r.get("timed_out")
        ]
        # ...so it keeps the verdict it last EARNED: a deferred or timed-out
        # census carries its previous failing entry forward (#10090; C-1 B-8).
        deferred = {
            n for n, r in stats["results"].items() if r.get("deferred") or r.get("timed_out")
        }
        if deferred:
            try:
                prev = json.loads(get_redis_client().get("bainluck:data_quality_watchdog:last") or "{}")
            except Exception:
                prev = {}
            for f in prev.get("failing") or []:
                if isinstance(f, dict) and f.get("name") in deferred:
                    failing.append({**f, "carried_from": f.get("carried_from") or prev.get("computed_at")})
        red = any(f["severity"] in ("P0", "P1") for f in failing)
        amber = bool(failing) or bool(stats["errors"])
        summary = {
            "computed_at": datetime.now(timezone.utc).isoformat(),
            "status": "red" if red else ("amber" if amber else "green"),
            "checks_run": stats["checks_run"],
            "checks_passed": stats["checks_passed"],
            "checks_deferred": stats.get("checks_deferred", 0),
            "alerts_fired": stats["alerts_fired"],
            "self_error": bool(stats["errors"]),
            "failing": failing,
        }
        # 26h TTL > the daily cadence, so a missed run reads stale (not green).
        get_redis_client().setex(
            "bainluck:data_quality_watchdog:last", 26 * 3600, json.dumps(summary, default=str)
        )
        stats["cockpit_status"] = summary["status"]
    except Exception as exc:
        logger.warning("Data-quality cockpit summary persist failed: %s", exc)

    return stats
