"""Contract tests for the Alex Cockpit admin endpoint (L2-102).

GET /api/admin/cockpit is read-only and reuses warm Redis snapshots plus a few
cheap queries. These tests assert: admin auth is enforced, the payload has the
three tile groups, the "waiting on you" GitHub fallback fires when no token is
set, and the pure banding helpers behave.
"""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.routes.admin_cockpit import (
    _AUTOPILOT_BEATS,
    _LINK_TILE_STATE_KEY,
    _WAITING_FALLBACK,
    _apply_link_tile_state_change,
    _autopilot_tile,
    _celery_health_tile,
    _feed_quality_empty_detail,
    _flow_sentinel_group,
    _fmt_duration,
    _grid_sentinel_group,
    _hours_since,
    _link_tile_state_change,
    _red_sub_context,
    _status_from_pct,
    _waiting_on_you,
    _watchdog_stuck_phases,
)


def _iso_hours_ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


_CAL_BEAT = next(b for b in _AUTOPILOT_BEATS if b["label"] == "calibration_prices")
_COMBAT_BEAT = next(b for b in _AUTOPILOT_BEATS if b["label"] == "backfill_combat_wps")


@pytest.fixture
def _fake_redis():
    """Patch get_redis_client so the endpoint never touches a real Redis."""
    r = MagicMock()
    r.get.return_value = None  # cold caches → tiles report "unknown"
    r.llen.return_value = 0
    r.set.return_value = True
    with patch("app.tasks.redis_state.get_redis_client", return_value=r):
        yield r


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


class TestWatchdogStuckPhases:
    """L2-116: the phase-heartbeat watchdog's stuck-fetch signal rides the warm
    `bainluck:watchdog:summary`; the cockpit surfaces it as a tile detail so a
    genuinely wedged fetch stays visible even though idle tasks now read green."""

    def _patch(self, value):
        r = MagicMock()
        r.get.return_value = value
        return patch("app.tasks.redis_state.get_redis_client", return_value=r)

    def test_extracts_stuck_list(self):
        payload = json.dumps(
            {"phase_heartbeat": {"stuck": [{"marker": "poll_kalshi:fetch", "stuck_seconds": 720}]}}
        )
        with self._patch(payload):
            stuck = _watchdog_stuck_phases()
        assert stuck == [{"marker": "poll_kalshi:fetch", "stuck_seconds": 720}]

    def test_empty_when_no_stuck(self):
        with self._patch(json.dumps({"phase_heartbeat": {"stuck": []}})):
            assert _watchdog_stuck_phases() == []

    def test_safe_on_cold_cache(self):
        with self._patch(None):
            assert _watchdog_stuck_phases() == []

    def test_safe_on_malformed(self):
        with self._patch(json.dumps({"phase_heartbeat": "oops"})):
            assert _watchdog_stuck_phases() == []


class TestCeleryHealthTile:
    """L2-117: first-class worker-health tile. Bands must mirror the celery
    dashboard's overall_health, and failing tasks must surface WITH their
    consecutive-failure counts (the tile's honest first render)."""

    def _run(self, tasks, hb_age):
        with patch(
            "app.routes.admin_cockpit._worker_heartbeat_age", return_value=hb_age
        ), patch(
            "app.tasks.redis_state.get_all_task_metrics", return_value=tasks
        ):
            return _celery_health_tile()

    def test_all_healthy_is_green(self):
        tasks = [
            {"task": "poll_kalshi", "health": "healthy"},
            {"task": "match_prediction_markets", "health": "healthy"},
        ]
        tile = self._run(tasks, hb_age=42)
        assert tile["status"] == "green"
        assert tile["value"] == "Healthy"
        assert tile["detail"] == (
            "All 2 background jobs that ran in the last day are healthy."
        )
        assert tile["plain"] is None and tile["next_step"] is None
        assert tile["href"] == "/admin"
        assert tile["key"] == "celery_health"

    def test_critical_tasks_named_with_consecutive_counts(self):
        # The acceptance criterion: the 3 failing jobs show RED, named in words, with counts.
        tasks = [
            {"task": "both_winner_guess_flip", "health": "critical", "consecutive_failures": "19"},
            {"task": "compute_fair_fight_comparison", "health": "critical", "consecutive_failures": "12"},
            {"task": "discover_candidate_snapshot", "health": "critical", "consecutive_failures": "6"},
            {"task": "poll_kalshi", "health": "healthy"},
        ]
        tile = self._run(tasks, hb_age=30)
        assert tile["status"] == "red"
        assert tile["value"] == "3 failing"
        assert tile["plain"] == tile["detail"]
        for count in (19, 12, 6):
            assert f"has failed {count} times in a row." in tile["plain"]
        assert "_" not in tile["plain"]
        # The code names still reach the issue that "File this" opens.
        assert "both_winner_guess_flip ×19" in tile["technical"]
        assert "compute_fair_fight_comparison ×12" in tile["technical"]
        assert "discover_candidate_snapshot ×6" in tile["technical"]

    def test_only_the_worst_three_are_spelled_out(self):
        tasks = [
            {"task": f"poll_{name}", "health": "critical", "consecutive_failures": str(n)}
            for name, n in (("odds", 5), ("kalshi", 9), ("polymarket", 7), ("futures", 6))
        ]
        tile = self._run(tasks, hb_age=30)
        assert tile["value"] == "4 failing"
        assert tile["plain"].startswith("Reading Kalshi prices has failed 9 times in a row.")
        assert tile["plain"].endswith("1 more needs a look.")
        assert "sportsbook prices" not in tile["plain"]

    @pytest.mark.parametrize("hb_age", [None, 30])
    @pytest.mark.parametrize(
        "rows, detail",
        [
            # The list of jobs could not be read: one row, and no name.
            ([{"status": "error", "error": "refused"}], "The job records could not be read."),
            # One job's own record could not be read.
            (
                [{"task": "poll_kalshi", "status": "error", "error": "refused"}],
                "The record for one job could not be read (Reading Kalshi prices).",
            ),
            # Three of five. The two that could be read are the only healthy ones.
            (
                [{"task": t, "status": "error", "error": "refused"} for t in "abc"]
                + [{"task": t, "health": "healthy"} for t in "de"],
                (
                    "The records for 3 jobs could not be read. "
                    "The other 2 that ran in the last day are healthy."
                ),
            ),
            (
                [{"task": t, "status": "error", "error": "refused"} for t in "ab"]
                + [{"task": "c", "health": "healthy"}, {"task": "d", "health": "no_data"}],
                "The records for 2 jobs could not be read.",
            ),
        ],
    )
    def test_a_record_nobody_could_read_is_never_counted_as_healthy(
        self, rows, detail, hb_age
    ):
        tile = self._run(rows, hb_age=hb_age)
        assert (tile["status"], tile["value"]) == ("unknown", "—")
        assert tile["detail"] == detail
        assert "refused" not in json.dumps(tile)

    @pytest.mark.parametrize(
        "health, status", [("critical", "red"), ("degraded", "amber")]
    )
    def test_a_known_failure_is_still_shown_beside_an_unread_record(self, health, status):
        rows = [
            {"task": "poll_kalshi", "health": health, "consecutive_failures": "4"},
            {"task": "poll_odds", "status": "error", "error": "refused"},
        ]
        tile = self._run(rows, hb_age=30)
        assert tile["status"] == status
        assert tile["plain"].startswith("Reading Kalshi prices has failed 4 times in a row.")
        assert tile["plain"].endswith("could not be read (Reading sportsbook prices).")

    @pytest.mark.parametrize(
        "record, said",
        [
            # Cut off every time, and no failure was ever counted.
            (
                {"consecutive_failures": "0", "failures_24h": 0, "incompletes_24h": 4},
                "stopped before it was done 4 times in the last day.",
            ),
            (
                {"consecutive_failures": None, "incompletes_24h": 1},
                "stopped before it was done last time.",
            ),
            ({"last_verdict": "partial"}, "stopped before it was done last time."),
            (
                {"last_verdict": "unknown"},
                "ran last time without showing that its work was done.",
            ),
        ],
    )
    def test_a_partial_run_is_not_called_a_failure(self, record, said):
        tile = self._run(
            [{"task": "poll_kalshi", "health": "degraded", **record}], hb_age=30
        )
        assert tile["status"] == "amber"
        assert tile["plain"] == f"Reading Kalshi prices {said}"
        assert "fail" not in tile["plain"]

    @pytest.mark.parametrize("health", ["no_data", "retired"])
    def test_jobs_that_did_not_run_are_not_called_healthy(self, health):
        tile = self._run([{"task": "poll_kalshi", "health": health}], hb_age=30)
        assert (tile["status"], tile["value"]) == ("unknown", "—")
        assert "healthy" not in tile["detail"].lower()

    def test_healthy_jobs_are_not_enough_when_the_check_in_cannot_be_read(self):
        tile = self._run([{"task": "poll_kalshi", "health": "healthy"}], hb_age=None)
        assert (tile["status"], tile["value"]) == ("unknown", "—")
        assert "last check-in could not be read" in tile["detail"]

    @pytest.mark.parametrize(
        "saved, status, value",
        [
            (30, "green", "Healthy"),
            (170, "green", "Healthy"),
            (190, "red", "Stopped"),
            # The saved check-in is thrown away after five minutes, so an outage looks like
            # this from its sixth minute on. It used to read "Healthy".
            ("nothing saved", "red", "Stopped"),
            ("unreadable", "unknown", "—"),
            ("damaged", "unknown", "—"),
        ],
    )
    def test_the_workers_last_check_in_is_read_for_what_it_says(self, saved, status, value):
        client = MagicMock()
        if saved == "unreadable":
            client.get.side_effect = ConnectionError("refused")
        elif saved == "nothing saved":
            client.get.return_value = None
        elif saved == "damaged":
            client.get.return_value = b"soon"
        else:
            client.get.return_value = _iso_hours_ago(saved / 3600).encode()
        rows = [{"task": "poll_kalshi", "health": "healthy"}]
        with patch(
            "app.tasks.redis_state.get_redis_client", return_value=client
        ), patch("app.tasks.redis_state.get_all_task_metrics", return_value=rows):
            tile = _celery_health_tile()
        assert (tile["status"], tile["value"]) == (status, value)
        if saved == "nothing saved":
            assert "have not answered for over 5 minutes" in tile["plain"]

    def test_degraded_is_amber(self):
        tasks = [
            {"task": "poll_polymarket", "health": "degraded", "consecutive_failures": "3"},
            {"task": "poll_kalshi", "health": "healthy"},
        ]
        tile = self._run(tasks, hb_age=30)
        assert tile["status"] == "amber"
        assert tile["value"] == "1 struggling"
        assert tile["plain"] == "Reading Polymarket prices has failed 3 times in a row."

    def test_worker_down_is_red_regardless_of_task_health(self):
        # Stale heartbeat (>180s) → red even when every task reads healthy: the
        # metrics are untrustworthy because nothing is running to update them.
        tasks = [{"task": "poll_kalshi", "health": "healthy"}]
        tile = self._run(tasks, hb_age=600)
        assert tile["status"] == "red"
        assert tile["value"] == "Stopped"
        assert "have not answered for 10m" in tile["plain"]

    def test_idle_and_retired_tasks_do_not_turn_it_red(self):
        # get_task_metrics reports idle→no_data and retired→retired; neither is
        # critical/degraded, so a fleet of idle tasks stays green (the L2-116 fix
        # this tile depends on — an idle window must not read as a four-alarm).
        tasks = [
            {"task": "backfill_combat_wps", "health": "no_data"},
            {"task": "old_retired_task", "health": "retired"},
            {"task": "poll_kalshi", "health": "healthy"},
        ]
        tile = self._run(tasks, hb_age=20)
        assert tile["status"] == "green"

    def test_no_tasks_no_heartbeat_is_unknown(self):
        tile = self._run([], hb_age=None)
        assert tile["status"] == "unknown"
        assert tile["value"] == "—"

    def test_malformed_consecutive_falls_back_to_bare_name(self):
        tasks = [{"task": "weird_task", "health": "critical", "consecutive_failures": "n/a"}]
        tile = self._run(tasks, hb_age=30)
        assert tile["status"] == "red"
        assert tile["detail"] == "A background job (weird task) keeps failing."
        assert tile["technical"] == "weird_task"


class TestHelpers:
    def test_status_bands(self):
        assert _status_from_pct(100, green=99, amber=90) == "green"
        assert _status_from_pct(95, green=99, amber=90) == "amber"
        assert _status_from_pct(50, green=99, amber=90) == "red"
        assert _status_from_pct(None, green=99, amber=90) == "unknown"

    def test_hours_since_none(self):
        assert _hours_since(None) is None

    def test_waiting_fallback_without_token(self, monkeypatch):
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        result = _waiting_on_you()
        assert result["source"] == "fallback"
        assert result["items"] == _WAITING_FALLBACK
        # One link to the list that is kept, never a hand-kept task (#997 and #1055 were
        # both closed while this page went on asking for them).
        assert [item["ref"] for item in result["items"]] == ["#16470"]

    def test_feed_quality_empty_detail_no_run(self):
        # L2-106: no run row → explain the daily beat + how to seed it, not a
        # bare "no eval run recorded yet".
        detail = _feed_quality_empty_detail(None)
        assert detail.startswith("Nothing scored yet.")
        assert "09:55 UTC" in detail
        assert "Discover Quality" in detail

    def test_feed_quality_empty_detail_run_without_labels(self):
        # L2-106: a run exists but scored 0 human labels → say the run ran and
        # how old it is, and that grading is the fix.
        class _Row:
            captured_at = datetime.now(timezone.utc) - timedelta(hours=3)

        detail = _feed_quality_empty_detail(_Row())
        assert "no grades from you" in detail
        assert "3.0h ago" in detail
        assert "Discover Quality" in detail

    def test_red_sub_context_tracked_artifact_untracked(self):
        # L2-104: a RED with an open issue is "tracked" and links it.
        tracked = _red_sub_context("grid_health", "nba", "6/100")
        assert tracked["kind"] == "tracked"
        assert tracked["ref"] == "#1059"
        assert tracked["url"] and "1059" in tracked["url"]

        # A known/expected zero is an "artifact" with an explanatory note.
        artifact = _red_sub_context("grid_health", "golf", "0/100")
        assert artifact["kind"] == "artifact"
        assert artifact["note"]

        # Anything else is the true four-alarm "untracked" state.
        untracked = _red_sub_context("grid_health", "mlb", "66/100")
        assert untracked["kind"] == "untracked"
        assert untracked["ref"] is None and untracked["url"] is None


class TestAutopilotTile:
    """L2-105: scheduled-beat visibility tiles (calibration_prices, combat WPS)."""

    def test_fresh_on_cadence_is_green(self):
        # Fired 1h ago with the full 6h cadence's worth of fires → green.
        tile = _autopilot_tile(
            _CAL_BEAT,
            {
                "last_success_at": _iso_hours_ago(1),
                "successes_24h": 4,
                "successes_window_s": 19 * 3600,
                "last_result_summary": {"rescued": 12},
            },
        )
        assert tile["key"] == "autopilot:calibration_prices"
        assert tile["status"] == "green"
        assert "4 of 4 runs in the last 19h00m" in tile["detail"]
        assert "12 prices filled in" in tile["detail"]
        assert tile["plain"] is None

    def test_fresh_but_below_cadence_is_amber(self):
        # r178 signature: last fire recent, but only 1 fire in 24h vs 4 expected —
        # the beat is being triggered manually, not firing on schedule.
        tile = _autopilot_tile(
            _CAL_BEAT,
            {
                "last_success_at": _iso_hours_ago(1),
                "successes_24h": 1,
                "successes_window_s": 23.5 * 3600,
                "last_result_summary": {"rescued": 3},
            },
        )
        assert tile["status"] == "amber"
        assert "1 of 4 runs in the last day" in tile["detail"]
        assert tile["plain"]

    def test_stale_past_cadence_is_red(self):
        # No scheduled fire in >8h → red (the queue's explicit acceptance).
        tile = _autopilot_tile(
            _CAL_BEAT,
            {"last_success_at": _iso_hours_ago(9), "successes_24h": 2},
        )
        assert tile["status"] == "red"

    def test_never_fired_is_red(self):
        tile = _autopilot_tile(_CAL_BEAT, {"status": "no_data"})
        assert tile["status"] == "red"
        assert tile["value"] == "never ran"
        assert tile["plain"].endswith(" has not run in the last two days.")

    @pytest.mark.parametrize(
        "record, value, said",
        [
            (
                {"consecutive_failures": "4", "last_failure_at": 1},
                "failing ×4",
                "has failed 4 times in a row, and has no good run on record.",
            ),
            (
                {"consecutive_failures": 1},
                "failing ×1",
                "has failed once, and has no good run on record.",
            ),
            (
                {"last_failure_at": 1},
                "failing (1.0h ago)",
                "has failed, and has no good run on record.",
            ),
            (
                {"failures_24h": 2},
                "failing",
                "has failed, and has no good run on record.",
            ),
            (
                {"last_incomplete_at": 1},
                "incomplete (1.0h ago)",
                "stopped before it was done last time, and has no good run on record.",
            ),
            (
                {"incompletes_24h": 3},
                "incomplete",
                "stopped before it was done last time, and has no good run on record.",
            ),
            (
                {"last_started_at": 1},
                "started (1.0h ago)",
                "has started, but it has not finished yet.",
            ),
            (
                {"starts_24h": 1},
                "started",
                "has started, but it has not finished yet.",
            ),
        ],
    )
    @pytest.mark.parametrize("due_tomorrow", [False, True])
    def test_a_job_that_runs_and_never_succeeds_did_not_never_run(
        self, record, value, said, due_tomorrow
    ):
        beat = dict(_COMBAT_BEAT)
        if due_tomorrow:  # the record proves it ran, whatever the plan says
            beat["first_fire"] = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        stamps = {k: _iso_hours_ago(v) if k.endswith("_at") else v for k, v in record.items()}
        tile = _autopilot_tile(beat, stamps)
        assert (tile["status"], tile["value"]) == ("red", value)
        assert tile["plain"].endswith(said)

    @pytest.mark.parametrize("beat", _AUTOPILOT_BEATS, ids=lambda beat: beat["label"])
    def test_a_record_nobody_could_read_is_unknown_not_never_ran(self, beat):
        tile = _autopilot_tile(
            beat, {"task": beat["label"], "status": "error", "error": "timed out"}
        )
        assert (tile["status"], tile["value"]) == ("unknown", "—")
        assert "could not be read" in tile["detail"]
        assert "timed out" not in json.dumps(tile)

    @pytest.mark.parametrize("beat", _AUTOPILOT_BEATS, ids=lambda beat: beat["label"])
    def test_a_job_that_never_misses_is_green_at_every_minute(self, beat):
        """Ten days of perfect runs, looked at every ten minutes.

        The run counter opens at a run, lives for 24 hours, and the next run starts it again
        at 1 (``redis_state``: INCR, then EXPIRE only when new). Judged against a whole day,
        a job that had just had its counter started again read as missing three runs in four.
        """
        every = 24 / beat["expected_24h"]
        seen = set()
        for tenth in range(6 * 24 * 10):
            now = tenth / 6
            opened = count = None
            for run in range(int(now // every) + 1):
                at = run * every
                if opened is None or at - opened >= 24:
                    opened, count = at, 0
                count += 1
            if now - opened >= 24:  # expired, and the next run has not come yet
                opened, count = None, 0
            last = (now // every) * every
            tile = _autopilot_tile(
                beat,
                {
                    "last_success_at": _iso_hours_ago(now - last),
                    "successes_24h": count,
                    "successes_window_s": None if opened is None else (now - opened) * 3600,
                },
            )
            assert tile["status"] == "green", (now, count, tile["detail"])
            assert tile["plain"] is None
            seen.add(count)
        assert 1 in seen and max(seen) == beat["expected_24h"]

    @pytest.mark.parametrize(
        "hours, count, last_run, status, said",
        [
            # The counter is half an hour old, and one run is all that was due.
            (0.5, 1, 0.5, "green", "1 of 1 run in the last 30m"),
            # Run two is due at 6 hours and may be half an hour late.
            (6.4, 1, 6.4, "green", "1 of 1 run in the last 6h24m"),
            (7.0, 2, 1.0, "green", "2 of 2 runs in the last 7h00m"),
            # One was missed, and the next one came.
            (13.0, 2, 1.0, "amber", "2 of 3 runs in the last 13h00m"),
            (19.0, 3, 1.0, "amber", "3 of 4 runs in the last 19h00m"),
            # More than were due, as when somebody starts one by hand.
            (7.0, 5, 1.0, "green", "5 runs in the last 7h00m"),
            # Nobody can say how old the counter is, so nobody can say a run was missed.
            (None, 1, 1.0, "green", "1 run in the last day"),
            (None, None, 1.0, "green", "no runs counted in the last day"),
        ],
    )
    def test_runs_are_judged_against_the_time_they_were_counted_over(
        self, hours, count, last_run, status, said
    ):
        tile = _autopilot_tile(
            _CAL_BEAT,
            {
                "last_success_at": _iso_hours_ago(last_run),
                "successes_24h": count,
                "successes_window_s": None if hours is None else hours * 3600,
            },
        )
        assert tile["status"] == status
        assert said in tile["detail"].split(" · ")
        if status == "amber":
            assert "some runs are being missed" in tile["plain"]
        else:
            assert tile["plain"] is None

    def test_partial_runs_beside_good_ones_are_counted_and_not_called_failures(self):
        tile = _autopilot_tile(
            _CAL_BEAT,
            {
                "last_success_at": _iso_hours_ago(1),
                "successes_24h": 2,
                "successes_window_s": 7 * 3600,
                "incompletes_24h": 2,
                "last_incomplete_at": _iso_hours_ago(3),
            },
        )
        assert tile["status"] == "green"
        assert "2 stopped early in the last day" in tile["detail"]
        assert "failed" not in tile["detail"]

    def test_approaching_stale_is_amber(self):
        # 7h since the last run: past its own 6.5h, not yet past 8h → amber warning.
        tile = _autopilot_tile(
            _CAL_BEAT,
            {"last_success_at": _iso_hours_ago(7), "successes_24h": 4},
        )
        assert tile["status"] == "amber"

    def test_daily_beat_single_fire_is_green(self):
        # Combat WPS is daily (expected_24h=1): one fire 3h ago is healthy, not amber.
        tile = _autopilot_tile(
            _COMBAT_BEAT,
            {"last_success_at": _iso_hours_ago(3), "successes_24h": 1, "last_result_summary": {"written": 40}},
        )
        assert tile["status"] == "green"
        assert "rescued" not in tile["detail"] and "40" in tile["detail"]

    def test_pre_first_fire_is_pending_not_red(self):
        # A beat whose first scheduled fire is in the future is pending, never red.
        beat = dict(_COMBAT_BEAT)
        beat["first_fire"] = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        tile = _autopilot_tile(beat, {"status": "no_data"})
        assert tile["status"] == "unknown"
        assert "Waiting for its first run" in tile["detail"]

    def test_pre_first_fire_ignored_once_fired(self):
        # Once a real fire is recorded, the future-first_fire guard no longer applies.
        beat = dict(_COMBAT_BEAT)
        beat["first_fire"] = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        tile = _autopilot_tile(
            beat, {"last_success_at": _iso_hours_ago(2), "successes_24h": 1}
        )
        assert tile["status"] == "green"


class TestFlowSentinelGroup:
    """L2-108 Item 3: cockpit consumes the persisted Flow Sentinel scorecard."""

    @staticmethod
    def _patch_redis(payload):
        r = MagicMock()
        r.get.return_value = json.dumps(payload) if payload is not None else None
        return patch("app.tasks.redis_state.get_redis_client", return_value=r)

    def test_no_run_cached_is_unknown(self):
        with self._patch_redis(None):
            group = _flow_sentinel_group()
        assert group["status"] == "unknown"
        assert group["per_flow"] == []
        assert group["detail"] == "No result yet. The page tests run every day at 07:10 UTC."

    def test_scores_per_flow_and_links_filed_issue(self):
        stats = {
            "mode": "live",
            "duration_seconds": 12.3,
            "filed": [
                {"flow": "duplicate_events", "issue": 1085, "action": "filed", "severity": "P2"},
                {"flow": "search_gold_set", "action": "skipped_no_token"},  # no issue → no link
            ],
            "scorecard": {
                "flows_total": 3,
                "flows_passed": 1,
                "flows_failed": 1,
                "per_flow": [
                    {"flow": "search_gold_set", "passed": True, "checked": 26, "failing": 0, "skipped": False},
                    {"flow": "duplicate_events", "passed": False, "checked": 386, "failing": 21, "skipped": False},
                    {"flow": "event_completeness", "passed": True, "checked": 0, "failing": 0, "skipped": True},
                ],
            },
        }
        with self._patch_redis(stats):
            group = _flow_sentinel_group()

        # A real failure dominates → overall RED.
        assert group["status"] == "red"
        assert group["flows_total"] == 3
        assert group["flows_passed"] == 1
        rows = {r["flow"]: r for r in group["per_flow"]}
        assert rows["search_gold_set"]["status"] == "green"
        assert rows["duplicate_events"]["status"] == "red"
        assert rows["duplicate_events"]["issue"] == 1085
        assert rows["duplicate_events"]["issue_url"].endswith("/1085")
        assert rows["event_completeness"]["status"] == "amber"  # skipped
        assert rows["search_gold_set"]["issue_url"] is None

    def test_skip_only_is_amber_not_red(self):
        stats = {
            "scorecard": {
                "flows_total": 2,
                "flows_passed": 1,
                "flows_failed": 0,
                "per_flow": [
                    {"flow": "resolved_state", "passed": True, "checked": 10, "failing": 0, "skipped": False},
                    {"flow": "event_completeness", "passed": True, "checked": 0, "failing": 0, "skipped": True},
                ],
            },
        }
        with self._patch_redis(stats):
            group = _flow_sentinel_group()
        assert group["status"] == "amber"

    def test_generated_at_passed_through_for_age(self):
        # Queue #234 Item 3: the cockpit must surface each sentinel's own run
        # stamp so per-sentinel rows render real ages, not age=None.
        stats = {
            "generated_at": "2026-07-23T07:10:05+00:00",
            "scorecard": {
                "flows_total": 1, "flows_passed": 1, "flows_failed": 0,
                "per_flow": [
                    {"flow": "resolved_state", "passed": True, "checked": 64, "failing": 0, "skipped": False},
                ],
            },
        }
        with self._patch_redis(stats):
            group = _flow_sentinel_group()
        assert group["generated_at"] == "2026-07-23T07:10:05+00:00"

    def test_generated_at_none_when_no_run_cached(self):
        # Shape stays stable pre-first-run: key present, value None (not missing).
        with self._patch_redis(None):
            group = _flow_sentinel_group()
        assert group["status"] == "unknown"
        assert group["generated_at"] is None

    def test_all_pass_is_green(self):
        stats = {
            "scorecard": {
                "flows_total": 1,
                "flows_passed": 1,
                "flows_failed": 0,
                "per_flow": [
                    {"flow": "category_discover", "passed": True, "checked": 5, "failing": 0, "skipped": False},
                ],
            },
        }
        with self._patch_redis(stats):
            group = _flow_sentinel_group()
        assert group["status"] == "green"


class TestGridSentinelGroup:
    """L2-157: the grid tile's VERDICT — watch is blend-hidden ("never RED") and
    must NOT escalate to amber. A clean-but-watch grid stays GREEN + a count."""

    @staticmethod
    def _patch_redis(payload):
        r = MagicMock()
        r.get.return_value = json.dumps(payload) if payload is not None else None
        return patch("app.tasks.redis_state.get_redis_client", return_value=r)

    def test_no_run_cached_returns_none(self):
        # Cold cache → None so the caller falls back to the raw-score tile.
        with self._patch_redis(None):
            assert _grid_sentinel_group() is None

    def test_watch_only_is_green_not_amber(self):
        # The core L2-157 fix: leagues with ONLY watch items stay GREEN.
        stats = {
            "scorecard": {
                "leagues_total": 2,
                "leagues_red": 0,
                "per_league": [
                    {"league": "mlb", "verdict": "green", "phase": "in_season",
                     "real_defects": 0, "explained_artifacts": 0, "watch": 1},
                    {"league": "nba", "verdict": "green", "phase": "in_season",
                     "real_defects": 0, "explained_artifacts": 0, "watch": 2},
                ],
            },
        }
        with self._patch_redis(stats):
            group = _grid_sentinel_group()
        assert group["status"] == "green"
        assert group["watch_total"] == 3
        per = {r["league"]: r for r in group["per_league"]}
        assert per["mlb"]["status"] == "green"
        assert per["nba"]["status"] == "green"

    def test_explained_findings_are_green_as_the_sentinel_says(self):
        # The sentinel has only three verdicts: red, green_unverified and green. It calls
        # a league with explained findings green. The tile made its own amber out of them,
        # so it was amber beside its own words "no real defects ... nhl:green".
        stats = {
            "scorecard": {
                "leagues_total": 1, "leagues_red": 0,
                "per_league": [
                    {"league": "nhl", "verdict": "green", "phase": "offseason",
                     "real_defects": 0, "explained_artifacts": 2, "watch": 0},
                ],
            },
        }
        with self._patch_redis(stats):
            group = _grid_sentinel_group()
        assert group["status"] == "green"
        assert group["per_league"][0]["status"] == "green"
        assert group["explained_total"] == 2

    def test_real_defect_is_red(self):
        stats = {
            "scorecard": {
                "leagues_total": 1, "leagues_red": 1,
                "per_league": [
                    {"league": "mlb", "verdict": "red", "phase": "in_season",
                     "real_defects": 1, "explained_artifacts": 0, "watch": 3},
                ],
            },
        }
        with self._patch_redis(stats):
            group = _grid_sentinel_group()
        assert group["status"] == "red"
        assert group["per_league"][0]["status"] == "red"

    def test_mixed_watch_and_explained_is_green_and_counted(self):
        # The live prod shape (2026-07-22): mlb/nba watch-only, nhl explained.
        stats = {
            "scorecard": {
                "leagues_total": 3, "leagues_red": 0,
                "per_league": [
                    {"league": "mlb", "verdict": "green", "phase": "in_season",
                     "real_defects": 0, "explained_artifacts": 0, "watch": 1},
                    {"league": "nba", "verdict": "green", "phase": "in_season",
                     "real_defects": 0, "explained_artifacts": 0, "watch": 2},
                    {"league": "nhl", "verdict": "green", "phase": "offseason",
                     "real_defects": 0, "explained_artifacts": 2, "watch": 0},
                ],
            },
        }
        with self._patch_redis(stats):
            group = _grid_sentinel_group()
        assert group["status"] == "green"
        assert group["watch_total"] == 3
        assert {r["status"] for r in group["per_league"]} == {"green"}


class TestScheduleTextMatchesCrontab:
    """Guard the autopilot tile schedule strings against the REAL Celery crontab.

    L2-108 Item 1: the cal-price tile drifted to ":15 UTC" while the beat had
    moved to minute=10 (#183 de-contention), so the 02:10Z verdict reader was
    misled. These tests cross-check each tile's human schedule string against the
    actual `beat_schedule` crontab so a schedule move can never silently desync
    the tile again.
    """

    @staticmethod
    def _crontab_for(task_name: str):
        from app.tasks import celery_app

        for entry in celery_app.conf.beat_schedule.values():
            if entry["task"] == task_name:
                return entry["schedule"]
        raise AssertionError(f"no beat schedule entry for {task_name}")

    def test_cal_price_schedule_string_matches_beat(self):
        cron = self._crontab_for("app.tasks.compute_calibration_prices")
        # crontab.minute / .hour are sets of ints; the beat fires at :10 in the
        # 2,8,14,20 windows.
        assert cron.minute == {10}
        assert cron.hour == {2, 8, 14, 20}
        text = _CAL_BEAT["schedule"]
        assert ":10 UTC" in text, f"tile schedule text out of sync: {text!r}"
        assert ":15" not in text
        for hr in cron.hour:
            assert f"{hr:02d}" in text, f"missing hour {hr:02d} in {text!r}"

    def test_combat_wps_schedule_string_matches_beat(self):
        cron = self._crontab_for("app.tasks.backfill_combat_wps")
        assert cron.minute == {50}
        assert cron.hour == {9}
        text = _COMBAT_BEAT["schedule"]
        assert "09:50 UTC" in text, f"tile schedule text out of sync: {text!r}"

    def test_every_tile_counts_the_runs_its_own_schedule_makes(self):
        """The class the calibration false alarm belongs to: the job moved to once a day
        and its tile went on expecting 24 runs. Each tile's numbers follow the crontab."""
        from app.tasks import CALIBRATION_BEAT_ENTRY, celery_app

        tasks = {
            "calibration_prices": "app.tasks.compute_calibration_prices",
            "backfill_combat_wps": "app.tasks.backfill_combat_wps",
            "precompute_calibration_main": celery_app.conf.beat_schedule[
                CALIBRATION_BEAT_ENTRY
            ]["task"],
        }
        assert {b["label"] for b in _AUTOPILOT_BEATS} == set(tasks)
        for beat in _AUTOPILOT_BEATS:
            cron = self._crontab_for(tasks[beat["label"]])
            runs_a_day = len(cron.hour) * len(cron.minute)
            gap = 24 / runs_a_day
            assert beat["expected_24h"] == runs_a_day, beat["label"]
            assert gap < beat["fresh_hours"] < beat["stale_hours"], beat["label"]
            assert f":{min(cron.minute):02d}" in beat["schedule"], beat["label"]
            if runs_a_day == 1:
                assert "(daily)" in beat["display"] and "daily" in beat["schedule"]


# ---------------------------------------------------------------------------
# Endpoint contract
# ---------------------------------------------------------------------------


class TestCockpitEndpoint:
    async def test_rejects_bad_secret(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_TOKEN", "right-token")
        resp = await client.get("/api/admin/cockpit?secret=wrong")
        assert resp.status_code == 403

    async def test_returns_three_groups(self, client, monkeypatch, _fake_redis):
        monkeypatch.setenv("ADMIN_TOKEN", "right-token")
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        resp = await client.get("/api/admin/cockpit?bust=1", headers={"Authorization": "Bearer right-token"})
        assert resp.status_code == 200
        data = resp.json()

        # Three groups present
        assert isinstance(data["health"], list) and len(data["health"]) >= 3
        assert data["waiting_on_you"]["source"] == "fallback"
        assert "pending_eval_count" in data["eval_queue"]
        assert "new_bug_reports" in data["eval_queue"]
        assert data["eval_queue"]["verdict_endpoint"] == "/api/admin/label-pass/verdict"
        # L2-108 Item 3: flow-sentinel group present (unknown when Redis cold).
        assert "flow_sentinel" in data
        assert data["flow_sentinel"]["status"] == "unknown"
        assert data["flow_sentinel"]["per_flow"] == []

        # Health tiles carry the fields the frontend renders
        keys = {t["key"] for t in data["health"]}
        assert {"link_rate", "grid_health", "queue_depth", "creation_freshness"} <= keys
        # L2-105: autopilot beat tiles are part of the health row.
        assert {"autopilot:calibration_prices", "autopilot:backfill_combat_wps"} <= keys
        for tile in data["health"]:
            assert {"key", "label", "value", "status", "href"} <= set(tile)

    async def test_honesty_pass_link_rate_and_grid_context(
        self, client, monkeypatch
    ):
        """L2-145 Item 1: the link tile's HEADLINE is matured-linkage (below-100
        MEANS a real defect); the raw market link-rate is folded into the tile's
        diagnostic subtitle. A raw grid score with no verdict raises no alarm."""
        monkeypatch.setenv("ADMIN_TOKEN", "right-token")
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)

        warm = {
            "bainluck:admin:matured_linkage": json.dumps(
                {
                    "status": "ok",
                    "headline_pct": 100,
                    "backed": 12,
                    "checkable_pairs": 12,
                    "phantom": 0,
                }
            ),
            "bainluck:admin:link_rate": json.dumps(
                {
                    "overall": {
                        "link_rate_pct": 99.6,
                        "link_rate_all_pct": 90.3,
                        "open_linked": 143000,
                        "open_total": 143500,
                    }
                }
            ),
            "bainluck:admin:audit_all": json.dumps(
                {
                    "avg_score": 42,
                    "scores": {"nba": 6, "nhl": 94, "mlb": 66, "golf": 0},
                }
            ),
        }
        r = MagicMock()
        r.get.side_effect = lambda key: warm.get(key)
        r.llen.return_value = 0
        r.set.return_value = True
        with patch("app.tasks.redis_state.get_redis_client", return_value=r):
            resp = await client.get("/api/admin/cockpit?bust=1", headers={"Authorization": "Bearer right-token"})
        assert resp.status_code == 200
        tiles = {t["key"]: t for t in resp.json()["health"]}

        # The link tile HEADLINE is now matured-linkage; the raw link-rate is a
        # subtitle. The standalone "matured_linkage" tile is retired (merged in).
        link = tiles["link_rate"]
        assert link["label"] == "Link rate"
        assert link["value"] == "100%"
        assert link["status"] == "green"
        assert "has its market behind it" in link["detail"]
        # The raw link rate is the second line. The all-status share stays off the page: it
        # falls by itself as settled markets age out, and asks for nothing.
        assert "99.6% of all open game markets are linked" in link["detail"]
        assert "90.3" not in link["detail"]
        assert "matured_linkage" not in tiles  # the separate tile is gone

        # No verdict from the grid check, only raw scores: no colour, no alarm.
        grid = tiles["grid_health"]
        assert grid["status"] == "unknown"
        assert "context" not in grid
        assert grid["raw_scores"]["nba"] == 6
        assert "42" not in grid["detail"] and "42" not in grid["value"]


class TestLinkTileStateChange:
    """L2-146 Item 3: the link tile tracks its own status transitions in Redis so
    a recovery to 100% (when Lane 1's matcher fix lands) is visible on the tile
    without log archaeology. Scoped to admin_cockpit — never touches the matcher."""

    def _stateful_redis(self):
        """A MagicMock redis whose get/set share a dict so `since` persists
        across calls (the whole point of the state-change tracker)."""
        store: dict = {}
        r = MagicMock()
        r.get.side_effect = lambda key: store.get(key)
        r.set.side_effect = lambda key, val, **kw: store.__setitem__(key, val)
        return r, store

    def test_fmt_duration_bands(self):
        assert _fmt_duration(0) == "0s"
        assert _fmt_duration(45) == "45s"
        assert _fmt_duration(59) == "59s"
        assert _fmt_duration(60) == "1m"
        assert _fmt_duration(305) == "5m"
        assert _fmt_duration(3600) == "1h00m"
        assert _fmt_duration(7440) == "2h04m"
        assert _fmt_duration(-10) == "0s"  # clamp

    def test_first_observation_is_bootstrap(self):
        r, store = self._stateful_redis()
        with patch("app.tasks.redis_state.get_redis_client", return_value=r):
            change = _link_tile_state_change("red", 50)
        assert change["bootstrap"] is True
        assert change["prev"] is None
        # It stamped the state so the NEXT observation has a baseline.
        assert _LINK_TILE_STATE_KEY in store
        stamped = json.loads(store[_LINK_TILE_STATE_KEY])
        assert stamped["status"] == "red" and stamped["prev"] is None

    def test_same_status_accrues_age(self):
        r, store = self._stateful_redis()
        # Seed a prior state 2h ago, same status.
        store[_LINK_TILE_STATE_KEY] = json.dumps(
            {"status": "red", "value": 50, "since": _iso_hours_ago(2), "prev": "green"}
        )
        with patch("app.tasks.redis_state.get_redis_client", return_value=r):
            change = _link_tile_state_change("red", 50)
        assert change["bootstrap"] is False
        assert change["prev"] == "green"
        assert 7000 < change["age_s"] < 7400  # ~2h

    def test_status_change_resets_since_and_records_prev(self):
        r, store = self._stateful_redis()
        store[_LINK_TILE_STATE_KEY] = json.dumps(
            {"status": "red", "value": 50, "since": _iso_hours_ago(3), "prev": None}
        )
        with patch("app.tasks.redis_state.get_redis_client", return_value=r):
            change = _link_tile_state_change("green", 100)
        assert change["bootstrap"] is False
        assert change["prev"] == "red"
        assert change["age_s"] == 0.0
        stamped = json.loads(store[_LINK_TILE_STATE_KEY])
        assert stamped["status"] == "green" and stamped["prev"] == "red"

    def test_apply_recovery_message(self):
        r, store = self._stateful_redis()
        store[_LINK_TILE_STATE_KEY] = json.dumps(
            {"status": "red", "value": 50, "since": _iso_hours_ago(1.5), "prev": None}
        )
        bits: list[str] = ["every matured event fully linked"]
        with patch("app.tasks.redis_state.get_redis_client", return_value=r):
            _apply_link_tile_state_change(bits, "green", 100)
        # Just recovered → age 0.
        assert any("recovered" in b and "was red" in b for b in bits)

    def test_apply_stable_message(self):
        r, store = self._stateful_redis()
        store[_LINK_TILE_STATE_KEY] = json.dumps(
            {"status": "green", "value": 100, "since": _iso_hours_ago(5), "prev": "green"}
        )
        bits: list[str] = ["every matured event fully linked"]
        with patch("app.tasks.redis_state.get_redis_client", return_value=r):
            _apply_link_tile_state_change(bits, "green", 100)
        assert any("stable green for 5h" in b for b in bits)

    def test_apply_degraded_message(self):
        r, store = self._stateful_redis()
        store[_LINK_TILE_STATE_KEY] = json.dumps(
            {"status": "green", "value": 100, "since": _iso_hours_ago(0.5), "prev": "green"}
        )
        bits: list[str] = ["11/12 imminent blend sources linked"]
        with patch("app.tasks.redis_state.get_redis_client", return_value=r):
            _apply_link_tile_state_change(bits, "amber", 91)
        assert any("amber for" in b and "was green" in b for b in bits)

    def test_apply_bootstrap_is_noop(self):
        r, _ = self._stateful_redis()
        bits: list[str] = ["every matured event fully linked"]
        with patch("app.tasks.redis_state.get_redis_client", return_value=r):
            _apply_link_tile_state_change(bits, "green", 100)
        assert bits == ["every matured event fully linked"]  # nothing appended

    def test_redis_error_degrades_gracefully(self):
        r = MagicMock()
        r.get.side_effect = RuntimeError("redis down")
        with patch("app.tasks.redis_state.get_redis_client", return_value=r):
            assert _link_tile_state_change("green", 100) is None
        bits: list[str] = ["every matured event fully linked"]
        with patch("app.tasks.redis_state.get_redis_client", return_value=r):
            _apply_link_tile_state_change(bits, "green", 100)
        assert bits == ["every matured event fully linked"]
