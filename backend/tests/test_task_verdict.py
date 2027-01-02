"""Queue 300H — the returned-summary verdict contract.

Every shape in ``TestFrozenProductionShapes`` is copied from what the task
actually returns in production (see the r346 ops read), so a future refactor of
those tasks that changes the summary shape breaks a test here rather than
silently restoring the false GREEN.
"""

import pytest

from app.utils.task_verdict import (
    COMPLETE,
    ENFORCED_TASKS,
    FAILED,
    PARTIAL,
    UNKNOWN,
    classify_summary,
    verdict_for,
)


class TestLegacyAndPoisonShapes:
    """A summary that carries no terminal truth proves nothing — and can never
    crash the task that produced it."""

    @pytest.mark.parametrize("result", [
        None,
        "done",
        42,
        [],
        {"result": "None"},                    # the _tracked_run scalar shim
        {"events_synced": 12, "errors": 0},    # a bare legacy counter dict
        {},
    ])
    def test_no_terminal_truth_is_non_authoritative_unknown(self, result):
        verdict = classify_summary(result)
        assert verdict.verdict == UNKNOWN
        assert verdict.authoritative is False
        # Legacy unknowns keep the pre-300H recording path.
        assert verdict.blocks_success is False

    @pytest.mark.parametrize("result", [
        {"terminal": None},
        {"terminal": 17},
        {"status": ["partial"]},
        {"status": "ok", "horizons_done": "many", "total": 4},
        {"status": "ok", "total": 0, "horizons_done": 0},
    ])
    def test_poison_shapes_never_raise(self, result):
        assert classify_summary(result).verdict in {COMPLETE, PARTIAL, FAILED, UNKNOWN}

    def test_boolean_units_are_not_counts(self):
        # bool is an int subclass; True/False are a poisoned unit pair, not 1/0.
        verdict = classify_summary({"status": "ok", "done": False, "total": True})
        assert verdict.verdict == COMPLETE


class TestFrozenProductionShapes:
    """The exact summaries the four adapter tasks return."""

    def test_time_horizon_deadline_guard_zero_of_four(self):
        # r346: reproduced every 6h, recorded as a success, health "healthy".
        verdict = classify_summary(
            {"status": "partial", "horizons_done": 0, "total": 4}
        )
        assert verdict.verdict == PARTIAL
        assert verdict.authoritative is True
        assert verdict.blocks_success is True

    def test_time_horizon_exit_path_partial(self):
        verdict = classify_summary({"status": "partial", "horizons": 3, "total": 4})
        assert verdict.verdict == PARTIAL

    def test_time_horizon_all_four_is_complete(self):
        verdict = classify_summary({"status": "ok", "horizons": 4, "total": 4})
        assert verdict.verdict == COMPLETE
        assert verdict.is_green is True

    def test_unit_shortfall_beats_an_optimistic_status(self):
        # A task that says ok while reporting 2/4 units is still partial.
        assert classify_summary(
            {"status": "ok", "horizons": 2, "total": 4}
        ).verdict == PARTIAL

    def test_calibration_prices_deadline_truncated(self):
        # Returns cleanly with stopped_at set — "registers SUCCESS" was the bug.
        verdict = classify_summary({
            "terminal": "partial", "stopped_at": "part_b",
            "reset": 0, "with_commence": 120, "errors": [],
        })
        assert verdict.verdict == PARTIAL

    def test_calibration_prices_exhausted_run_is_complete(self):
        verdict = classify_summary({
            "terminal": "complete", "stopped_at": None,
            "with_commence": 4200, "errors": [],
        })
        assert verdict.verdict == COMPLETE

    def test_complete_terminal_with_errors_is_downgraded(self):
        verdict = classify_summary({
            "terminal": "complete", "stopped_at": None, "errors": ["boom"],
        })
        assert verdict.verdict == PARTIAL
        assert "errors" in verdict.reason

    def test_coverage_metrics_swallowed_exception(self):
        # The task catches its own exception and RETURNS terminal=failed.
        verdict = classify_summary({
            "terminal": "failed", "errors": ["statement timeout"],
            "published": False, "snapshots": 0,
        })
        assert verdict.verdict == FAILED

    def test_coverage_metrics_overlap_skip_banks_nothing(self):
        verdict = classify_summary({
            "terminal": "partial", "skipped": "overlap_lock_not_acquired",
            "published": False,
        })
        assert verdict.verdict == PARTIAL

    def test_coverage_metrics_published_sweep_is_complete(self):
        verdict = classify_summary({
            "terminal": "complete", "published": True, "snapshots": 88,
            "failed_chunks": [], "errors": [],
        })
        assert verdict.verdict == COMPLETE

    def test_complete_terminal_without_publish_is_partial(self):
        verdict = classify_summary({
            "terminal": "complete", "published": False, "errors": [],
        })
        assert verdict.verdict == PARTIAL

    def test_coverage_metrics_failed_chunks_downgrade(self):
        verdict = classify_summary({
            "terminal": "complete", "published": True,
            "failed_chunks": ["120000-140000"], "errors": [],
        })
        assert verdict.verdict == PARTIAL


class TestPhaseLedgerAdapter:
    """``precompute_calibration_main`` — terminal AND durable generation."""

    def test_complete_and_green_is_the_only_success(self):
        verdict = classify_summary(
            {"phase_ledger": {"terminal": "complete", "health": "green"}}
        )
        assert verdict.verdict == COMPLETE

    def test_complete_without_green_is_authoritative_unknown(self):
        # Every phase ran; the ledger write failed or no artifact generation
        # landed. The build happened; the artifact operators read did not.
        verdict = classify_summary(
            {"phase_ledger": {"terminal": "complete", "health": "unknown"}}
        )
        assert verdict.verdict == UNKNOWN
        assert verdict.authoritative is True
        assert verdict.blocks_success is True

    def test_partial_terminal(self):
        verdict = classify_summary(
            {"phase_ledger": {"terminal": "partial", "health": "unknown"}}
        )
        assert verdict.verdict == PARTIAL

    def test_cancelled_terminal_is_partial_not_failed(self):
        # Cancellation is recorded, but partial progress is not relabelled as a
        # thrown failure.
        verdict = classify_summary(
            {"phase_ledger": {"terminal": "cancelled", "health": "unknown"}}
        )
        assert verdict.verdict == PARTIAL

    def test_red_health_is_failed(self):
        verdict = classify_summary(
            {"phase_ledger": {"terminal": "failed", "health": "red"}}
        )
        assert verdict.verdict == FAILED

    def test_overlap_refused_banks_nothing(self):
        verdict = classify_summary(
            {"phase_ledger": {"terminal": "overlap_refused", "health": "unknown"}}
        )
        assert verdict.verdict == UNKNOWN
        assert verdict.blocks_success is True

    def test_checkpoint_leased_early_return(self):
        # The wrapper's REFUSE path returns before any build.
        verdict = classify_summary({
            "status": "skipped", "reason": "checkpoint_leased",
            "owner": "abc:12", "ledger_write": "ok",
        })
        assert verdict.verdict == UNKNOWN
        assert verdict.authoritative is True

    def test_ledger_adapter_wins_over_a_sibling_status_key(self):
        verdict = classify_summary({
            "status": "ok",
            "phase_ledger": {"terminal": "partial", "health": "unknown"},
        })
        assert verdict.verdict == PARTIAL


class TestEnforcementScope:
    """Only the named adapters gate health. Everything else records as
    before — a ``status`` key means "no live games" in most of this codebase.

    Membership is pinned exactly so that enrolling a task stays a deliberate,
    test-visible act. Enrolling one makes its verdict AUTHORITATIVE, which can
    turn a previously-green surface red — that is the point, and it should never
    happen as a side effect of an unrelated edit.
    """

    def test_the_enforced_adapters_are_exactly_these(self):
        assert ENFORCED_TASKS == {
            "calibration_prices",
            "compute_time_horizon_calibration",
            "precompute_calibration_main",
            "coverage_metrics",
            "backfill_winners",
            # CAL-P008 (#683): enrolled after a measured false GREEN — 500 markets
            # fetched, 500 empty, 0 snapshots created, recorded as a success every
            # 6h for ten weeks. Terminal comes from `_trade_backfill_terminal`.
            "kalshi_trades",
            # CAL-P051 (#1835): enrolled after a measured TOTAL SILENCE — the
            # writer sat behind backfill_winners' first budget guard and never
            # ran (`stopped_before: "bookmaker_closing"`, successes_24h 0), its
            # 24h Redis key expired, and the `odds_api_bookmaker` source simply
            # left the published payload. Three causes, one identical silence.
            # Terminal comes from `_precompute_bookmaker_calibration` itself.
            "bookmaker_calibration",
            # #1586 (queue 355): the Kalshi cliff drain, enrolled at BIRTH
            # rather than after an incident — the only member so far. Its
            # cohort expires upstream (~7,800 markets/week), so "fetched
            # nothing" and "nothing left to fetch" are outwardly identical and
            # mean opposite things; that is precisely the kalshi_trades failure
            # above, and there is no reason to wait ten weeks to learn it twice.
            # Terminal comes from `kalshi_cliff._terminal`.
            "kalshi_cliff_drain",
            # #1798 (queue 364): the ruling-048 reconciliation drain, the SECOND
            # enrolled at birth. Enrolling it is not a formality — this task's
            # entire purpose is to make an accepted-but-unmeasured cost visible,
            # so a GREEN run of it that reconciled nothing would restore exactly
            # the blindness it was built to end. Measured on its first census:
            # 500 unanchored rows, 0 reconciled, and all 500 classified
            # NO_ANCHOR_CHANNEL — their creating provider has no id column on
            # `events`, so the id that ruling 048's bounding clause waits for has
            # nowhere to land. `terminal` is `no_work` on any zero and `failed`
            # with `measured: false` when the census itself could not run.
            "reconcile_unanchored_events",
            # #3811: the #2693 twin-fold tagger, enrolled at BIRTH. Its founding
            # defect is this set's exact subject and it was invisible for the
            # dullest possible reason — the tag its fold runs on had NO
            # scheduled writer at all, so there was no task to read green or
            # red about. A twin formed at 03:03Z, its canonical landed at
            # 04:35Z, and a US Open semi-final page rendered with no markets
            # section 34 hours before the match.
            #
            # 🔴 The trap here is the opposite of the polymarket_winners trap
            # above, and worth stating because the obvious reading of "be loud
            # on zero yield" gets it backwards: this task writes ZERO tags on
            # nearly every run, because the steady state is "every decidable
            # pair is already labelled". That zero is `complete` — the artifact
            # is on disk. Making it not-GREEN would be ninety-six false REDs a
            # day on a 30-minute clock. The zeros that are NOT green are a plan
            # that has fallen below its floor (the judgement stopped reaching
            # the population), an unplayed arm withheld because
            # `_build_game_markets` stopped folding, and a population read that
            # raised (`measured: false`). Terminals come from
            # `app/tasks/tennis_twin_sweep.py`.
            "tennis_twin_sweep",
            # #5896: the soccer arm of the same fold, and the place where the
            # sibling's rule had to be re-derived rather than copied. Ten rows
            # on 2026-09-13 advertised matches that had already been played —
            # Sevilla v Valencia shown for tonight's 19:00 when it finished 1-0
            # on Wednesday — and the read side that hides them had no writer for
            # the class.
            #
            # 🔴 Same trap as the sibling above, one turn further. Its zero-write
            # steady state is green for the same reason; but soccer ghosts are
            # EPISODIC, not continuous — ten on one evening, zero in the
            # preceding thirty days — so an empty PLAN is also green here, where
            # in tennis it is red. The floor therefore sits on the population the
            # sweep READ (`rows_read` below `MIN_EXPECTED_ROWS` = the judgement
            # has lost its population), and the zeros that are not green are that
            # floor, a plan above its ceiling, tags withheld because
            # `_build_game_markets` stopped folding, and a population read that
            # raised (`measured: false`). Terminals come from
            # `app/tasks/soccer_ghost_twin_sweep.py`.
            "soccer_ghost_twin_sweep",
            # #8547 half 2: the MLB reschedule arm of the same fold. Episodic
            # like soccer, so its floor is the espn_id join on busy boards, not
            # the plan. Terminals: `app/tasks/mlb_reschedule_ghost_sweep.py`.
            "mlb_reschedule_ghost_sweep",
            # #9187: the NHL run of that pass. Same summary, same terminals.
            "nhl_adjacent_day_ghost_sweep",
            # #11152: the unplayed series game. Terminals:
            # `app/tasks/unplayed_series_game_sweep.py`.
            "unplayed_series_game_sweep",
            # #5821 (CERT-3030): the Polymarket-container arm of the same fold.
            # The specimen for this set's other failure mode — not an unenrolled
            # task, but an enrolled-shaped one whose words are not in the
            # vocabulary. It returned `applied` and `planned`, so every run
            # classified `unrecognised:terminal:applied`, non-authoritative,
            # while `_tracked_run` advanced `last_success_at` anyway. The ship's
            # own after-check grades on that receipt, so the measurement and the
            # thing it measured shared a failure mode. Enrolled in the change
            # that gives it real terminals, never before it.
            "polymarket_container_twin_sweep",
            # #8422: the Odds API re-issued-id arm, enrolled from birth.
            "odds_api_reissued_twin_sweep",
            # #7993: the Odds API re-mint arm of the same fold, enrolled at
            # birth. "The provider dropped nothing" and "we could not ask the
            # provider" must not share a verdict.
            "odds_api_remint_sweep",
            # #1912 (CAL-P065): the two halves of the Polymarket ownership
            # hole, enrolled TOGETHER because separately each one looked fine.
            # The Gamma rail discarded 9,748 markets a run as
            # `unsupported_lookup` — "counted here, owned there" — to a CLOB
            # rail whose scheduled cohort predicate (`bool_or(resolution_source
            # = ANY(...))` over all-NULL sources) could not select them at all.
            # Both reported `health: healthy`, `failures_24h: 0`,
            # `last_verdict: unverified`, while 25,264 fully venue-addressable
            # markets went ungraded. This is the kalshi_trades shape again, one
            # rail over, and this time the handoff made it look deliberate.
            #
            # Note the trap these two are the specimen for: adding a name here
            # is NOT the fix. A summary with no `terminal` classifies as the
            # non-authoritative legacy unknown, whose `blocks_success` is
            # False, so enrolment alone would have left both green. Terminals
            # come from `gamma_terminal` / `clob_terminal` in
            # `app/utils/pm_market_ownership.py` and ship in the same change.
            # #14183: half-hourly Kalshi fresh settlement fast lane.
            "kalshi_fresh_grades",
            "polymarket_winners",
            "clob_resolve_drain",
            # #1912: the same drain over the never-graded cohort, on its own
            # schedule. Its terminal is `clob_terminal`'s, so a run that wrote
            # nothing against a full window reads NOT-GREEN too.
            "clob_never_graded_forward",
            # #1866 (LAT-P067): Option D's typeahead index builder and its D4
            # sentinel. Enrolled at BIRTH, joining kalshi_cliff_drain as the
            # second and third members to be added before an incident rather
            # than after one.
            #
            # The builder is a bounded resumable sweep, so it has kalshi_trades'
            # exact ambiguity: "caught up" and "ran out of budget a third of the
            # way in" are outwardly identical and mean opposite things. Its
            # terminal is `complete` only when every family reached its end,
            # `partial` on a budget stop, and `failed` when the cursor could not
            # be persisted — progress made, silently unresumable.
            #
            # The sentinel guards a SECOND COPY OF TRUTH, which is a strictly
            # worse failure than a slow query: a stale denormalised index is
            # wrong, where the query it replaced was merely slow. It returns
            # `failed` above the drift threshold so a drifting index cannot read
            # GREEN, and `no_work` on an empty index, because the backfill not
            # having run yet is not drift.
            #
            # Terminals come from `app.tasks.typeahead_index`.
            "rebuild_typeahead_index",
            "typeahead_index_sentinel",
            # #2007 (CAL-P080): Gate 0's in-dyno DB-direct twin — the fourth
            # member enrolled at BIRTH. It belongs here on the strongest version
            # of the argument, because its single failure mode IS the false
            # GREEN this set exists for and there is no other one worth naming:
            # the gate's pass value is `agrees`, and a fold that read NOTHING
            # agrees with everything. A run that errored, a run whose published
            # payload was unreadable, and a run whose SELECT returned zero rows
            # against a population of hundreds of thousands all reach that same
            # comfortable answer unless something stops them.
            #
            # So `terminal` is `complete` only for a real `agrees`/`disagrees`
            # and `failed` for every `unmeasurable`. `disagrees` terminating
            # complete is deliberate and is the distinction the whole set turns
            # on: the gate finding a problem is the gate WORKING, and only "I
            # could not measure" is a failed run.
            #
            # Terminal comes from `build_artifact` in
            # `app/tasks/calibration_published_twin_worker.py`, in this same
            # change — per the trap documented at `polymarket_winners` above,
            # adding the name alone would have been a no-op.
            "calibration_published_twin",
            # #2007 (CAL-P084): the beat gauge sampler — the fifth enrolled at
            # BIRTH, and the purest instance of what this set is for. A
            # SAMPLER's failure mode is not an error, it is running forever and
            # capturing nothing, which is `kalshi_trades` exactly. It exists
            # because the phase ledger keeps ONE row per identity and is
            # overwritten every beat, so the bound's first descent was captured
            # only by a previous window's leftover shell process; an instrument
            # written to end that blindness must not be able to go blind
            # quietly.
            #
            # `complete` only when the current beat is in the ring, `failed` on
            # an unreadable ledger / an absent required gauge / a failed write
            # (for a sampler the RECORD is the product, so losing it is the run
            # failing, not a lesser mishap), and `partial` when the ledger reads
            # fine but no beat has landed in two periods — the sampler working
            # over a stopped producer is the one state that would otherwise be
            # indistinguishable from health.
            #
            # UX-P134: the tournament register drift sentinel, enrolled at
            # BIRTH. Its two outcomes are outwardly identical and mean opposite
            # things — a run that compared zero registered identities returns
            # exactly as quietly as a run that compared 211 and found nothing
            # wrong. On a page whose entire correctness rests on a pinned
            # register during a live tournament, "the sentinel ran" must not be
            # readable as "the register is fine".
            "tournament_register_sentinel",
            # Terminal comes from `decide_terminal` in
            # `app/tasks/calibration_beat_gauge_sampler.py`, in this same change.
            "calibration_beat_gauge_sampler",
            # #2199: the futures price refresher, enrolled at BIRTH. It is the
            # remedy for a measured false GREEN — two discovery polls reported
            # success while 900 of 907 high-value tier-1 open futures markets
            # went uncaptured for up to 32 days, including every marquee
            # championship field. A remedy that inherited that blindness would
            # be worse than none, so a run that attempted markets and wrote zero
            # snapshots returns `failed`. Terminal comes from
            # `futures_price_refresh._terminal`.
            "futures_price_refresh",
            # UX-P143, from CERT C-UX-P139-GRID-REGISTER-1 [P2]: the two rails
            # that keep `/tournaments/{slug}` current. They shipped calling
            # `_tracked_run` with no `terminal` at all — the exact no-op trap
            # documented at `polymarket_winners` above — so both classified as
            # the non-authoritative legacy unknown and read GREEN whatever they
            # did.
            #
            # Their failure is silent BY CONSTRUCTION, which is the argument for
            # enrolling them rather than a formality: a dead price refresh does
            # not blank the grid, it lets every number on it age behind whatever
            # freshness word the gates award; a dead results sync does not show a
            # wrong score, it shows none. The page looks the same either way, and
            # this rail was written precisely because the grid had silently gone
            # 27 hours old once already.
            #
            # Terminals come from `_refresh_terminal` / `_results_terminal` in
            # `app/tasks/tournament_price_refresh.py`, in this same change.
            "tournament_price_refresh",
            "tournament_results_sync",
            # #3879: the fourth price rail — the served Polymarket long tail,
            # the population none of the other three is addressed by. Enrolled
            # at BIRTH, in the change that gives it a beat, because it inherits
            # the failure shape argued two comments up in full: it re-prices
            # 22,034 markets nothing else reaches, and a run of it that wrote
            # nothing leaves every one of them rendering an ageing number with
            # no blank state and no error. Its terminal also carries the
            # population census (`served_markets` / `stale_markets`), which is
            # #3879's acceptance 2 — a refresh rail that silently stops must not
            # read as healthy. Terminal comes from
            # `polymarket_condition_refresh._terminal`.
            "polymarket_condition_refresh",
            # #2077 (queue 419): the nightly settlement-capture sweep, enrolled
            # at BIRTH in the same change that gives it a beat. Terminal comes
            # from `settlement_sweep_runner._verdict`, which already separated
            # the four zeros before there was anything to enforce them — the
            # one this enrolment is really for is `partial`: a budget-capped
            # sweep is BY DESIGN and returns cleanly every night, so without
            # enforcement a growing backlog would read as a healthy task.
            "settlement_sweep",
            # LAT-P137: the Search page's category-census producer, enrolled at
            # birth in the same change that gives it a beat. Its verdict CAN
            # turn a surface red, which this class says should never be a side
            # effect — so it is here, in the pin, deliberately: a warmer that
            # publishes nothing leaves the route answering 200 at 1,365 ms
            # instead of 28 ms, and nothing else on the fleet would notice.
            # `terminal` is `complete` only when the census reads BACK with a
            # `created_at` that run wrote.
            "warm_futures_categories",
            # LAT-P138 (#1249 follow-up): the team prop-families producer and
            # the per-team rebuild the route dispatches. Enrolled at BIRTH in
            # the same change that gives them beats and terminals, because a
            # warmer's failure is INVISIBLE from the surface it protects — the
            # route answers 200 either way, just 2.6-16.8 s instead of
            # milliseconds. The zero this really separates: a build that hits
            # the statement timeout deliberately does NOT write, so the mirror
            # is exactly as old as before and the pass must read `failed`, not
            # `complete` over a payload nobody stored.
            "warm_prop_families",
            "refresh_prop_families",
            # LAT-P193 (#2614): the image-dimension backfill, enrolled at BIRTH
            # in the same change that gives it a terminal. A bounded sweep over
            # a finite population has this module's founding shape — a pass that
            # sized every URL and a pass whose image host was unreachable both
            # return a tidy counter dict. What makes it worth enrolling rather
            # than paperwork: every consumer treats a NULL dimension as "use the
            # old behaviour", so a permanently failing backfill breaks nothing
            # visible and would simply never finish, quietly, forever.
            "backfill_image_dims",
            # CAL-P998 / D47 (#2771): the Kalshi resolution-window sweep,
            # enrolled at BIRTH in the same change that schedules it and the
            # same change that gives it a terminal. Two of this module's
            # founding shapes at once: the population EXPIRES upstream (Kalshi
            # purges market data at >=74/<86 days), and the sweep's own
            # zero-yield has two opposite meanings — nothing eligible, versus a
            # whole batch spent on rows the venue would not resolve. What would
            # rot: this sweep is the ONLY thing that can correct a row Kalshi
            # has already finalized (gotcha #33), so an inert beat breaks
            # nothing visible and just lets dead prices keep rendering as live.
            "kalshi_resolution_window",
            # #4655: the EVENT-DRIVEN arm of that same repair, enrolled at birth
            # beside its population sibling. It needs enrolment more, not less:
            # its ordinary healthy return is ZERO WRITES, because most ten-minute
            # windows contain no game that just finished — so unenrolled, "no
            # game finished" and "every leg of the game that just finished
            # errored at the venue" are the same returning invocation, and the
            # surface meant to prove a finished game gets reached inside 30
            # minutes would read GREEN through an outage. Its terminal also
            # grades on `venue_settled` rather than `writes_applied`, because an
            # unsettled leg still produces a date write and the row stays `open`.
            "kalshi_recent_finals",
            # #2722 / CERT-4117: the venue-keyed arm, enrolled at birth. Its
            # healthy return matches nothing of ours most runs, so unenrolled a
            # venue that stopped applying the settled-time filter would read
            # the same as a quiet ten minutes.
            "kalshi_settled_feed",
            # #2907 (authority/049): the StatPal injury sync, enrolled in the
            # change that gives it a terminal AND the change that makes it
            # capable of producing a row at all. It is the longest-running
            # instance of this module's founding shape in the tree — it asked a
            # URL that does not exist, hourly, for its whole life, and 0 of
            # 2,610 events carried its output on 2026-09-06. A 404 became None
            # became `[]` became "nobody is hurt today". Its `terminal` is
            # `failed` when a SUPPORTED sport could not be read and `complete`
            # otherwise, so a sport the venue serves no injury path for stays
            # green (that is a fact about StatPal) while a dead path does not.
            "statpal_injuries",
            # #2907 bullet 2 (authority/096): the SURVIVOR of the same
            # retirement, and the one that carries #2867's ship — every game
            # exists before a market lists it. Measured on production
            # 2026-09-10: 15 starts / 15 successes / 0 failures / no terminal
            # at all, so a pass that reached the venue and correctly wrote 0
            # and a pass that could not reach it banked one identical green
            # row. Terminal comes from `_sync_statpal_schedules` itself.
            "statpal_schedules",
            # #4732 (authority/102): the standings pass, enrolled in the change
            # that gives it a terminal — it had none at all and read
            # `not_enforced(unknown:no_terminal_fields)`. Measured, not feared:
            # NFL and MLB standings were EMPTY FROM INCEPTION (0 of 32 and 0 of
            # 33 teams, in season) because the parser walked
            # `standings.tournament...` while those two sports nest under
            # `standings.category...`, and every such pass banked `success` with
            # `total_teams_updated: 62` — the two OFF-season sports, and neither
            # of the two in it. Terminal comes from `_sync_statpal_standings`.
            "statpal_standings",
            # #2927 Phase 2: the event-container assembly pass, enrolled at
            # BIRTH in the change that gives it terminals. Its empty case is
            # not an edge case — it is the NORMAL state for as long as the
            # Phase 1 migration is held for Alex, so an unenrolled version
            # would bank a green hourly for a hub producer that has never
            # produced a hub. `skipped` while the tables are absent, `partial`
            # when it ran and edged nobody, `complete` only with a member.
            "assemble_containers",
            # #7781: the openings-repair drain (#7665), enrolled in the change
            # that gives it a terminal — it had none and read
            # `not_enforced(unknown:no_terminal_fields)`. Its loop catches every
            # exception into `errors` and RETURNS, so there was no path by which
            # it could report a bad run: a raise on the first batch banked
            # `successes_24h: 1`, `consecutive_failures: 0`, `health: healthy`.
            # It is the only thing promoting openings now that the in-pipeline
            # phase is unreachable, and the accuracy page prices a settled
            # question with `COALESCE(calibration_probability,
            # opening_probability)`.
            #
            # 🔴 The trap this one is the specimen for is a falsifier that
            # INVERTS. #7665 pre-registered "examined > 400,000 with restored ==
            # 0 means the promotion is broken", and it was true the day it was
            # written. The cursor advances over what was EXAMINED and the walk
            # wraps, so once the promotable population is drained that is the
            # HEALTHY steady state, forever. It is therefore deliberately not
            # graded on `restored` — nor on `deadline_hit`, which is the design.
            # `failed` only when it errored AND examined nothing, `no_work` on
            # the wrap, `complete` otherwise. Terminal comes from
            # `_repair_openings_from_first_snapshot`.
            "opening_repair_drain",
            # #11929 PR-A: the settled-market venue history backfill, enrolled
            # with its terminal. A run that selected nothing is `no_work` and a
            # run stopped by its budget or a 429 is `partial`; neither is GREEN.
            # Terminal comes from `venue_history_backfill._terminal`.
            "venue_history_backfill",
            # #12231: the grouping sentinel, enrolled from birth. `complete` only
            # when this week's post is on #12221; a post that did not land is
            # `failed`. Terminal comes from `grouping_sentinel._terminal`.
            "grouping_sentinel",
            # #14164: nightly snapshot collapse passes (odds, winprob, futures).
            "collapse_snapshots:odds",
            "collapse_snapshots:winprob",
            "collapse_snapshots:futures",
            # #14183 row 1: movement retirement, dated-basis banking, and movers warm.
            "update_max_movement",
            # #14183 row 8: team-link backfill + phase budget + soft time limit handling.
            "backfill_team_links",
            # #13081: Live Activity push-to-start dispatch sweep.
            "deliver_activitykit_starts",
            # #14002 Order #3 (517: A): stored-chart maintenance & scope fill.
            "maintain_futures_chart_cache",
            "fill_futures_chart_cache_scope",
            # #13609: one championship grid rebuilt behind a reader.
            "refresh_playoff_grid",
            # #12031: 90-day search_query_logs retention pass.
            "enforce_search_log_retention",
            # #14183 row 7: daily recategorize_other sweep.
            "recategorize_other",
            # #14183 row 6: hourly theme collection assembly pass.
            "assemble_theme_collections",
            # #12492/#12611: Calibration Sentinel.
            "calibration_sentinel",
            # #14482 / 574: A: daily /guess nightly writer and morning freeze.
            "write_guess_daily_cards",
            "precheck_tomorrow_guess_daily",
            "guess_daily_maintenance",
            "precompute_discover_candidate_base",
            # #14564 / 606: A: nightly /guess return forecast and morning grade.
            "compute_guess_return_forecast",
            "grade_guess_return_forecast",
            # #14919 / 671: A: Stage 2 Rodeo cards bank refresh.
            "refresh_guess_rodeo_cards",
            # #14183 5(a): live-feed 30s republisher (`_prewarm_live_feed_shapes_task_result`).
            "prewarm_live_feed_shapes",
            # #14875: Discover LLM metadata enrichment.
            "enrich_discover_llm",
            # #15370: bounded retry sweep for deferred provider deletions.
            "retry_provider_account_deletions",
            # #15445 items 2 & 3: surface missed 90% publication coverage and zero-row Discover label evals.
            "probability_publication_coverage",
            "discover_label_eval_snapshot",
            # #15871 / Call 392: generic market history fills must fail loudly
            # (never silent empty fill on HTTP 410 / venue unavailability).
            "generic_market_history",
            # #15963: the same for the tournament charts' job.
            "futures_chart_series",
            # Quiet-hours staged futures restage catch-up: failed cursor/unit writes
            # must record FAILED rather than legacy unverified success.
            "rebuild_futures_calibration_bank",
        }

    def test_deliver_activitykit_starts_truncation_is_loud_partial(self):
        # Even if a spoofed status/terminal claims ok, fewer scanned than matched
        # forces PARTIAL so bounded caps never read GREEN when live pinned games wait.
        verdict = verdict_for(
            "deliver_activitykit_starts",
            {
                "status": "ok",
                "terminal": "ok",
                "events_scanned": 50,
                "events_matched": 55,
            },
        )
        assert verdict.verdict == PARTIAL
        assert verdict.authoritative is True
        assert verdict.blocks_success is True
        assert verdict.reason == "units:events_scanned=50/55"

    def test_deliver_activitykit_starts_complete_when_untruncated_or_empty(self):
        for summary in (
            {"status": "ok", "terminal": "ok", "events_scanned": 0, "events_matched": 0},
            {"status": "ok", "terminal": "ok", "events_scanned": 12, "events_matched": 12},
        ):
            verdict = verdict_for("deliver_activitykit_starts", summary)
            assert verdict.verdict == COMPLETE
            assert verdict.is_green is True

    def test_deliver_activitykit_starts_rejected_is_not_green(self):
        failed = verdict_for(
            "deliver_activitykit_starts",
            {
                "status": "ok",
                "terminal": "ok",
                "events_scanned": 1,
                "events_matched": 1,
                "accepted": 0,
                "rejected": 2,
            },
        )
        assert failed.verdict == FAILED
        assert failed.blocks_success is True
        assert failed.reason == "rejected=2"

        partial = verdict_for(
            "deliver_activitykit_starts",
            {
                "status": "ok",
                "terminal": "ok",
                "events_scanned": 1,
                "events_matched": 1,
                "accepted": 1,
                "rejected": 1,
            },
        )
        assert partial.verdict == PARTIAL
        assert partial.blocks_success is True
        assert partial.reason == "complete_with:rejected=1"

    def test_assemble_containers_with_rejected_dict_stays_complete(self):
        verdict = verdict_for(
            "assemble_containers",
            {
                "terminal": "complete",
                "members": 5,
                "edges_written": 5,
                "rejected": {"bad_anchor": 1},
            },
        )
        assert verdict.verdict == COMPLETE
        assert verdict.is_green is True

    def test_enforced_task_partial_blocks_success(self):
        verdict = verdict_for(
            "compute_time_horizon_calibration",
            {"status": "partial", "horizons_done": 0, "total": 4},
        )
        assert verdict.verdict == PARTIAL
        assert verdict.blocks_success is True

    @pytest.mark.parametrize("summary", [
        {"status": "no_live_games", "events": 0},        # espn_sync, empty slate
        {"status": "green", "red": [], "amber": []},     # data_quality_watchdog finding
        {"status": "nothing_to_backfill"},               # kalshi/polymarket backfills
        {"status": "degraded", "cached": False},         # source intelligence
        {"status": "partial_budget_guard"},              # backfill_winners
    ])
    def test_unenforced_tasks_are_untouched(self, summary):
        verdict = verdict_for("espn_sync", summary)
        assert verdict.verdict == UNKNOWN
        assert verdict.authoritative is False
        assert verdict.blocks_success is False
        assert verdict.reason.startswith("not_enforced(")

    def test_unenforced_reason_carries_what_the_contract_would_have_said(self):
        verdict = verdict_for("espn_sync", {"terminal": "partial"})
        assert "partial" in verdict.reason


class TestRaiseIfFailedVerdict:

    def test_raises_on_failed_verdict_with_error_detail(self):
        from app.utils.task_verdict import TaskFailedVerdictError, raise_if_failed_verdict

        summary = {"terminal": "failed", "errors": ["run_error: timeout"]}
        with pytest.raises(TaskFailedVerdictError, match="run_error: timeout") as exc_info:
            raise_if_failed_verdict("kalshi_cliff_drain", summary)
        assert exc_info.value.task_name == "kalshi_cliff_drain"
        assert exc_info.value.verdict.verdict == FAILED
        assert exc_info.value.summary == summary

    @pytest.mark.parametrize("terminal", ["partial", "complete", "no_work"])
    def test_returns_verdict_for_non_failed_terminals(self, terminal):
        from app.utils.task_verdict import raise_if_failed_verdict

        verdict = raise_if_failed_verdict("kalshi_cliff_drain", {"terminal": terminal})
        assert verdict.verdict != FAILED

    def test_raises_on_failed_verdict_even_when_errors_list_is_empty(self):
        from app.utils.task_verdict import TaskFailedVerdictError, raise_if_failed_verdict

        with pytest.raises(TaskFailedVerdictError, match="kalshi_cliff_drain"):
            raise_if_failed_verdict("kalshi_cliff_drain", {"terminal": "failed", "errors": []})

    def test_unenforced_task_returning_failed_does_not_raise(self):
        from app.utils.task_verdict import raise_if_failed_verdict

        verdict = raise_if_failed_verdict("espn_sync", {"terminal": "failed"})
        assert verdict.verdict == UNKNOWN

    def test_sports_day_prewarm_zero_filled_is_loud_failed_even_if_claimed_complete(self):
        """#14515: a pass where every attempted Sports-day key failed is FAILED, never GREEN."""
        v_all_failed = verdict_for(
            "precompute_discover_candidate_base",
            {
                "terminal": "complete",
                "sports_day": {"outcome": "failed", "warmed": 0, "skipped": 0, "failed": 8},
            },
        )
        assert v_all_failed.verdict == FAILED
        assert v_all_failed.authoritative is True
        assert v_all_failed.blocks_success is True
        assert "sports_day_zero_filled" in v_all_failed.reason

        v_skipped_plus_failed = verdict_for(
            "precompute_discover_candidate_base",
            {
                "terminal": "complete",
                "sports_day": {"outcome": "partial", "warmed": 0, "skipped": 3, "failed": 5},
            },
        )
        assert v_skipped_plus_failed.verdict == FAILED

        v_partial = verdict_for(
            "precompute_discover_candidate_base",
            {
                "terminal": "complete",
                "sports_day": {"outcome": "partial", "warmed": 2, "skipped": 0, "failed": 1},
            },
        )
        assert v_partial.verdict == PARTIAL
        assert v_partial.blocks_success is True

        v_all_warm = verdict_for(
            "precompute_discover_candidate_base",
            {
                "terminal": "complete",
                "sports_day": {"outcome": "ok", "warmed": 0, "skipped": 8, "failed": 0},
            },
        )
        assert v_all_warm.verdict == COMPLETE

        v_ok = verdict_for(
            "precompute_discover_candidate_base",
            {
                "terminal": "complete",
                "sports_day": {"outcome": "ok", "warmed": 8, "skipped": 0, "failed": 0},
            },
        )
        assert v_ok.verdict == COMPLETE

    def test_futures_price_refresh_game_market_zero_priced_is_partial_not_green(self):
        """Call 393 (#15843): other arms writing cannot mask zero priced game markets."""
        v_zero = verdict_for(
            "futures_price_refresh",
            {
                "terminal": "complete",
                "markets_attempted": 5,
                "snapshots_written": 4,
                "game_market_candidates": 3,
                "game_market_priced": 0,
            },
        )
        assert v_zero.verdict == PARTIAL
        assert v_zero.authoritative is True
        assert v_zero.blocks_success is True
        assert not v_zero.is_green
        assert "game_market_zero_priced" in v_zero.reason

        v_priced = verdict_for(
            "futures_price_refresh",
            {
                "terminal": "complete",
                "markets_attempted": 5,
                "snapshots_written": 4,
                "game_market_candidates": 3,
                "game_market_priced": 1,
            },
        )
        assert v_priced.verdict == COMPLETE
        assert v_priced.is_green

        v_no_candidates = verdict_for(
            "futures_price_refresh",
            {
                "terminal": "complete",
                "markets_attempted": 5,
                "snapshots_written": 4,
                "game_market_candidates": 0,
                "game_market_priced": 0,
            },
        )
        assert v_no_candidates.verdict == COMPLETE
