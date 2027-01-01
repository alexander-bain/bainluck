"""One pure contract from a task's RETURNED summary to a health verdict.

Queue 300H Item 0. Every scheduled task runs through ``_tracked_run``, which
until now recorded SUCCESS for any invocation that returned without raising.
That is the false-GREEN defect (#1515): three calibration tasks told operators
they were healthy while

* ``compute_time_horizon_calibration`` returned ``{"status": "partial",
  "horizons_done": 0, "total": 4}`` — zero horizons computed, every 6h;
* ``calibration_prices`` returned ``terminal: partial`` with ``stopped_at`` set
  on every deadline-truncated run, against a 70% thrown-failure rate;
* ``coverage_metrics`` swallows its own exception and returns
  ``terminal: "failed"`` — a *returned* failure that raised nothing.

The fix is not per-task success guessing. It is this: a summary either carries
explicit terminal truth, or it proves nothing. The four verdicts are

``complete``
    Every required unit finished AND (where the task publishes something) the
    durable artifact landed. Hard to earn, deliberately.
``partial``
    Real, visible progress that is not a finished run. Not a failure — a
    resumable sweep returning ``partial`` is behaving as designed — but it can
    never read GREEN, because the artifact it exists to produce is not there.
``failed``
    The task itself reported a failed terminal without raising.
``unknown``
    Nothing in the summary proves what happened. Split by ``authoritative``:
    an *authoritative* unknown (the task speaks this vocabulary and told us it
    banked nothing — a skipped/overlap-refused run, a ledger write that failed)
    must not read GREEN. A *non-authoritative* unknown is the legacy case — a
    task that predates the contract and returns a bare counter dict. Its
    invocation is recorded as before, but stamped ``unverified`` so no surface
    can mistake "it returned" for "it did the work".

The module is pure: no Redis, no DB, no imports from ``app.tasks``. It is safe
to call on any object, including a poisoned or partially-decoded summary — a
shape it cannot read is ``unknown``, never an exception.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# --- Verdicts ---------------------------------------------------------------
COMPLETE = "complete"
PARTIAL = "partial"
FAILED = "failed"
UNKNOWN = "unknown"

#: Verdicts that must never increment a completion-success counter or leave a
#: task's health GREEN. ``complete`` is the only verdict that earns GREEN.
NOT_GREEN = frozenset({PARTIAL, FAILED, UNKNOWN})

# --- Terminal vocabularies already deployed in the tree ----------------------
# app/utils/calibration_phase_ledger.py  (precompute_calibration_main)
# app/utils/task_resumability.py         (coverage_metrics, calibration_prices)
_TERMINAL_COMPLETE = frozenset({"complete", "ok", "success", "succeeded"})
_TERMINAL_PARTIAL = frozenset({"partial", "cancelled", "canceled", "interrupted"})
_TERMINAL_FAILED = frozenset({"failed", "error", "hard_loss"})
#: Terminals that mean "this run deliberately did nothing". Not a failure, but
#: an invocation that banked no work cannot vouch for the task's health.
_TERMINAL_NO_WORK = frozenset({"overlap_refused", "skipped", "noop", "no_work"})

# --- ``status`` vocabularies -------------------------------------------------
_STATUS_COMPLETE = frozenset({"ok", "complete", "completed", "success", "succeeded"})
_STATUS_PARTIAL = frozenset({"partial", "degraded", "interrupted"})
_STATUS_FAILED = frozenset({"failed", "error", "alarm"})
_STATUS_NO_WORK = frozenset({"skipped", "noop", "no_work", "disabled"})

#: Completed/total unit pairs, named explicitly rather than sniffed. ``done <
#: total`` is partial even when the task's own ``status`` says ok, and
#: ``done == 0`` against a positive total is the checked-zero shape that must
#: never read GREEN (the ``horizons_done: 0, total: 4`` case).
_UNIT_PAIRS: tuple[tuple[str, str], ...] = (
    ("horizons_done", "total"),
    ("horizons", "total"),
    ("completed", "total"),
    ("done", "total"),
    ("chunks_done", "chunks_total"),
    ("events_scanned", "events_matched"),
)

#: Error collections a task uses to report per-item damage. Only consulted on a
#: summary that already speaks the contract — a legacy dict carrying an
#: ``errors`` counter is left alone, because per-item errors are normal there
#: and downgrading them would be exactly the kind of per-task guessing this
#: contract exists to avoid.
_ERROR_COLLECTIONS: tuple[str, ...] = ("errors", "failed_chunks", "failed_phases")


@dataclass(frozen=True)
class TaskVerdict:
    """What a returned summary proves about the run that produced it."""

    verdict: str
    #: Short machine-readable reason, e.g. ``"terminal:partial"``. Stored on the
    #: task's metrics hash so an operator reading a degraded task sees WHY.
    reason: str
    #: True when the summary carried explicit terminal truth (a recognized
    #: terminal / status / unit pair). False only for the legacy shapes, where
    #: the verdict is a statement about our knowledge, not about the run.
    authoritative: bool

    @property
    def is_green(self) -> bool:
        """Only a complete run earns GREEN."""
        return self.verdict == COMPLETE

    @property
    def blocks_success(self) -> bool:
        """Must this verdict be kept out of the completion-success counter?

        Legacy (non-authoritative) unknowns are exempt: they are recorded as
        before so ~100 pre-contract tasks keep a usable health surface. Their
        run is stamped ``unverified`` instead of claiming proof.
        """
        return self.verdict in NOT_GREEN and (
            self.authoritative or self.verdict != UNKNOWN
        )


class TaskFailedVerdictError(RuntimeError):
    """Raised when an enforced task returned a ``failed`` verdict instead of throwing.

    Celery and Sentry treat any clean task return as ``succeeded``. Calling
    :func:`raise_if_failed_verdict` after ``_tracked_run`` preserves the
    recorded failure summary in Redis while letting Celery/alerting observe the
    failure instead of reporting ``succeeded`` with ``'terminal': 'failed'``.
    """

    def __init__(
        self, task_name: str, verdict: TaskVerdict, summary: Any = None
    ) -> None:
        self.task_name = task_name
        self.verdict = verdict
        self.summary = summary
        detail = f"{task_name} returned a failed verdict ({verdict.reason})"
        errors = summary.get("errors") if isinstance(summary, dict) else None
        if isinstance(errors, (list, tuple)) and errors:
            detail = f"{detail}: {str(errors[0])[:200]}"
        super().__init__(detail)


def raise_if_failed_verdict(task_name: str, summary: Any) -> TaskVerdict:
    """Return the verdict for ``summary``, raising if it resolved to ``failed``."""
    verdict = verdict_for(task_name, summary)
    if verdict.verdict == FAILED:
        raise TaskFailedVerdictError(task_name, verdict, summary)
    return verdict


_LEGACY = TaskVerdict(UNKNOWN, "no_terminal_fields", authoritative=False)


#: A summary field by which a task states that **its own machinery completed**
#: and that whatever left the run short belongs to something outside it.
#:
#: CAL-P1042 (#3733), from CERT-2153's BLOCK. ``record_task_incomplete`` freezes
#: ``consecutive_failures`` rather than clearing it, which is right for a
#: resumable sweep that keeps stopping — the streak is real and must survive a
#: partial. It is wrong for the *other* shape of partial: a run whose own work
#: finished and which is only short because the thing it depends on is faulty.
#: There the frozen streak is a lie that no later run can retract, because a
#: task in that state never reaches ``record_task_success``. The beat gauge
#: sampler sat at ``consecutive_failures: 78`` / ``health: critical`` for 39
#: hours while banking every beat in 0.4s, and ``get_task_metrics`` reads the
#: streak band BEFORE the last-verdict band, so it would have stayed critical
#: for as long as the producer's fault lasted — with every partial refreshing
#: the hash TTL, so it could not even age out.
#:
#: OPT-IN and EXPLICIT, never inferred. A task must set it deliberately; the
#: contract will not guess that a partial is somebody else's fault, because
#: guessing is how the streak stops meaning anything. No other task sets it
#: today, so no other task's streak behaviour changes.
SELF_OK_FIELD = "self_ok"


def clears_failure_streak(verdict: str | None, summary: Any) -> bool:
    """May this run zero ``consecutive_failures``? Pure.

    Three conditions, all required:

    * the verdict is ``partial`` — a ``failed`` or ``unknown`` run never clears
      a streak, whatever it claims about itself;
    * the summary is a dict that carries :data:`SELF_OK_FIELD`;
    * that field is **literally ``True``** — not ``1``, not ``"yes"``, not any
      other truthy value. A task asserting this is overriding a safety counter,
      so it says so in the one unambiguous way, and a poisoned or
      partially-decoded summary fails closed.
    """
    if _as_str(verdict) != PARTIAL:
        return False
    if not isinstance(summary, dict):
        return False
    return summary.get(SELF_OK_FIELD) is True


def _as_str(value: Any) -> str | None:
    return value.strip().lower() if isinstance(value, str) and value.strip() else None


def _as_int(value: Any) -> int | None:
    # bool is an int subclass; a boolean unit count is a poisoned shape, not a 0/1.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _has_damage(summary: dict) -> str | None:
    """Name of the first non-empty error collection, if any."""
    for key in _ERROR_COLLECTIONS:
        value = summary.get(key)
        if isinstance(value, (list, tuple, set, dict)) and len(value) > 0:
            return key
        count = _as_int(value)
        if count is not None and count > 0:
            return key
    return None


def _unit_verdict(summary: dict) -> TaskVerdict | None:
    """Partial when a named completed/total pair says the run fell short."""
    for done_key, total_key in _UNIT_PAIRS:
        if done_key not in summary or total_key not in summary:
            continue
        done = _as_int(summary.get(done_key))
        total = _as_int(summary.get(total_key))
        if done is None or total is None or total <= 0:
            continue
        if done < total:
            return TaskVerdict(
                PARTIAL, f"units:{done_key}={done}/{total}", authoritative=True
            )
    return None


def _phase_ledger_verdict(ledger: dict) -> TaskVerdict:
    """``precompute_calibration_main``: terminal AND durable generation.

    ``health_for`` in ``calibration_phase_ledger`` already refuses GREEN when
    the ledger write failed or the artifact generation is missing. Consume that
    verdict rather than re-deriving it — a run that completed every phase but
    could not persist its own telemetry is UNKNOWN, never a success.
    """
    terminal = _as_str(ledger.get("terminal"))
    health = _as_str(ledger.get("health"))

    if terminal in _TERMINAL_FAILED or health == "red":
        return TaskVerdict(FAILED, f"ledger:terminal={terminal}", authoritative=True)
    if terminal in _TERMINAL_NO_WORK:
        return TaskVerdict(UNKNOWN, f"ledger:terminal={terminal}", authoritative=True)
    if terminal in _TERMINAL_COMPLETE:
        if health == "green":
            return TaskVerdict(COMPLETE, "ledger:complete+green", authoritative=True)
        # Complete phases, no durable generation (or no ledger write): the
        # build happened, the artifact operators read did not.
        return TaskVerdict(
            UNKNOWN, f"ledger:complete_without_green(health={health})", authoritative=True
        )
    if terminal in _TERMINAL_PARTIAL:
        return TaskVerdict(PARTIAL, f"ledger:terminal={terminal}", authoritative=True)
    return TaskVerdict(UNKNOWN, f"ledger:terminal={terminal}", authoritative=True)


#: Tasks whose returned summary is CONTRACT-BEARING — the explicit
#: compatibility adapters Item 0 requires before a verdict may gate health.
#:
#: Enforcement is opt-in for a reason. A ``status`` key is not a terminal
#: across this codebase: ``espn_sync`` returns ``{"status": "no_live_games"}``
#: on an empty slate, ``data_quality_watchdog`` returns
#: ``{"status": "green"|"amber"|"red"}`` as its FINDING, and half a dozen
#: backfills return ``{"status": "nothing_to_backfill"}`` when there is
#: genuinely nothing to do. Reading those as terminals would trade one false
#: GREEN for thirty false REDs — the same crying-wolf failure the grid health
#: score was retired for. Tasks join this set when their summary has been read
#: and shown to carry real terminal truth.
ENFORCED_TASKS = frozenset({
    "calibration_prices",              # terminal + stopped_at + errors
    "compute_time_horizon_calibration",  # status + horizons_done/total
    "precompute_calibration_main",     # phase_ledger.terminal + .health
    "coverage_metrics",                # terminal + published + failed_chunks
    "backfill_winners",                 # terminal + terminal_reason + phase times
    # CAL-P008 (#683): terminal from `_trade_backfill_terminal`. Added because
    # this task is the exact false-GREEN shape 300H was built for and was not
    # covered: 500 fetched, 500 empty, 0 snapshots, recorded healthy, every 6h
    # for ten weeks while the P0 it serves stayed open.
    "kalshi_trades",                   # terminal + errors
    # #1835 (CAL-P051): terminal from `_precompute_bookmaker_calibration`.
    # Same shape as kalshi_trades above and the same cost: the writer sat behind
    # backfill_winners' first budget guard and never ran, its 24h key expired,
    # and an entire moneyline source vanished from the published curve with no
    # source, no log and no alarm. Enrolled so a starved, empty or unwritten run
    # reads NOT-GREEN instead of being recorded as a bare returning invocation.
    "bookmaker_calibration",           # terminal + published + errors
    # #1586 (queue 355): the cliff drain. Enrolled at birth rather than after
    # an incident, because its failure mode is already known and is the one
    # this module exists for: the cohort it sweeps EXPIRES, so a run that
    # fetched nothing and a run with nothing left to fetch look identical from
    # outside and mean opposite things. Its `terminal` distinguishes them —
    # `complete` only when the window is caught up, `failed` when the watermark
    # could not be persisted (unresumable progress will simply be redone).
    "kalshi_cliff_drain",              # terminal + errors + watermark
    # #1798 / ruling 048 (queue 364). Enrolled FROM BIRTH, per #1884, and this is
    # the task that most needs it: it exists to make an accepted-but-unmeasured
    # cost visible, so a run of it that reads GREEN while reconciling nothing
    # would restore exactly the blindness it was built to end. Its terminal is
    # `no_work` — never `complete` — whenever `reconciled == 0`, and it carries
    # `measured: false` + `terminal: failed` when the census itself could not run,
    # so "there is nothing to drain" and "I could not look" stay distinct.
    "reconcile_unanchored_events",     # terminal + measured + census + errors
    # #3811. Enrolled FROM BIRTH (#1884) because the defect that created this
    # task is this module's exact subject: the `duplicate-of` tag its fold runs
    # on had no scheduled writer, and nothing anywhere read not-GREEN about it —
    # a US Open semi-final page simply rendered with no markets. Its terminal
    # keeps the two zeros apart, which is the only reason enrolment helps here:
    # `complete` with `written: 0` is the healthy steady state (every decidable
    # pair already labelled, ~96 runs a day), while a plan that falls below the
    # floor, or an unplayed arm withheld because `_build_game_markets` stopped
    # folding, is `failed`. Enrolling it without that split would have traded
    # one false GREEN for ninety-six false REDs.
    "tennis_twin_sweep",               # terminal + measured + fold_live + written
    # #5896. The soccer arm of the same fold, enrolled from birth for the same
    # reason and with ONE difference that matters here: its non-vacuity floor is
    # on the population it READ, not on the plan it decided. Soccer ghosts are
    # episodic — ten on 2026-09-13, zero in the preceding thirty days — so
    # `complete` with `pairs_found: 0` is a healthy quiet matchday, while a
    # window that yields fewer than 200 soccer rows is the judgement losing its
    # population and is `failed`. A plan floor copied from the sibling would
    # have made this task red on most days and taught everyone to ignore it.
    "soccer_ghost_twin_sweep",         # terminal + measured + fold_live + rows_read
    # #8547 half 2. The MLB arm of the same fold, enrolled from birth. Like the
    # soccer sibling its ghosts are episodic, so `complete` with nothing written
    # is the healthy state; the red zeros are a collapsed espn_id join on busy
    # boards, a plan over its ceiling, the fold unwired, and a read that raised.
    "mlb_reschedule_ghost_sweep",      # terminal + measured + fold_live + rows_read
    # #9187. The NHL run of the same pass, same summary shape, enrolled from birth.
    "nhl_adjacent_day_ghost_sweep",    # terminal + measured + fold_live + rows_read
    # #11152. Enrolled from birth: retires the playoff game left listed after
    # its series ended. Clinches are episodic, so `complete` with nothing
    # written is the healthy state; the red zeros are every board dark, a plan
    # over its ceiling and a read that raised.
    "unplayed_series_game_sweep",      # terminal + measured + rows_read
    # #5821 (CERT-3030). The Polymarket-container arm of the same fold. Enrolled
    # in the change that gives it real terminals, because enrolment alone would
    # have been a no-op in the literal sense this file keeps warning about: it
    # returned `applied` and `planned`, neither of which is in the vocabulary,
    # so every run — including a good one — classified as
    # `unrecognised:terminal:applied` and read GREEN anyway.
    #
    # The specific false GREEN it was caught on: `_tracked_run` advances
    # `last_success_at` on any non-raising return, and the after-check for this
    # ship grades on exactly that receipt, so a pass whose population read had
    # gone dark would have advanced the receipt and been read as proof the fix
    # had landed. The measurement and the thing measured shared a failure mode.
    #
    # Its floor is on the POPULATION READ, like the soccer sibling and unlike
    # the tennis one, for a reason stronger than episodicity: this backlog
    # DRAINS. After the first successful pass every family in the window is
    # labelled and every later pass plans zero forever, so `complete` with
    # `tagged: 0` is the permanent healthy state and a plan floor would be red
    # for good. See `MIN_MARKETS_FLOOR` for why 500 against a twice-measured
    # ~11,400.
    "polymarket_container_twin_sweep",  # terminal + measured + fold_live + markets_read
    # #8422. The Odds API re-issued-id arm of the same fold, enrolled from
    # birth. Floor on the population READ like its two siblings (re-issues are
    # episodic), and a provider schedule read that raised is `errors` damage —
    # an unread schedule must never pass for "nothing re-issued".
    "odds_api_reissued_twin_sweep",    # terminal + measured + consumer_live + rows_read
    # #7993. The Odds API re-mint arm of the same fold, enrolled from birth. Its
    # quiet state is `complete` with `written: 0`, because re-mints are episodic.
    # A needed provider listing that could not be read is `partial` (one sport)
    # or `failed` (all of them), so "the provider dropped nothing" and "we could
    # not ask the provider" never share a verdict.
    "odds_api_remint_sweep",           # terminal + measured + listing_errors + written
    # #1912 (CAL-P065) — the two halves of the Polymarket ownership hole,
    # enrolled TOGETHER because separately each looked fine. The Gamma rail
    # discarded 9,748 markets a run as `unsupported_lookup` to a CLOB rail
    # whose scheduled cohort predicate could not select them; both reported
    # `health: healthy`, `failures_24h: 0`, `last_verdict: unverified`.
    #
    # Enrolment alone would have changed NOTHING, and that is worth stating
    # plainly because it is the trap in this file: neither rail emitted a
    # `terminal`, so `_classify` returned the non-authoritative legacy unknown,
    # whose `blocks_success` is False. They join the set in the same change
    # that gives them terminals — `gamma_terminal` and `clob_terminal` in
    # `app/utils/pm_market_ownership.py`. Registered prediction P-10: both go
    # NOT-GREEN within 24h of deploy with no change to what they do.
    "polymarket_winners",              # terminal + handoff + errors
    "clob_resolve_drain",              # terminal + owned_backlog + errors
    "clob_never_graded_forward",       # same function, the never-graded cohort
    # #1866 (LAT-P067, Option D): the typeahead index builder and its D4
    # sentinel. Both enrolled AT BIRTH, with real terminals, for the same reason
    # kalshi_cliff_drain was: the failure mode is already known and it is this
    # module's founding shape. The builder is a resumable sweep, so "caught up"
    # and "ran out of budget a third of the way through" are indistinguishable
    # from outside — its `terminal` is `complete` only when every family reached
    # its end, `partial` on a budget stop, and `failed` when the cursor could not
    # be persisted (progress made, silently unresumable). The sentinel guards a
    # SECOND COPY OF TRUTH and returns `failed` when drift exceeds threshold, so
    # a drifting index cannot read GREEN; an empty index returns `no_work`
    # (authoritative unknown) rather than 100% drift, because the backfill not
    # having run yet is not drift.
    #
    # Enrolling WITHOUT a terminal would be a no-op — the summary would classify
    # as a non-authoritative unknown and still read GREEN. Both return one.
    "rebuild_typeahead_index",         # terminal + stopped_at + cursor_persisted
    "typeahead_index_sentinel",        # terminal + errors + overall.drift_rate
    # #2007 (CAL-P080): Gate 0's in-dyno twin, enrolled AT BIRTH and — per the
    # trap this file spends thirty lines on — in the same change that gives it a
    # terminal. It is the shape that most needs it: the instrument's ONLY way to
    # lie is to read nothing and report agreement over zero rows, so `terminal`
    # is `complete` for a real `agrees`/`disagrees` and `failed` for every
    # `unmeasurable` — a fold error, an unreadable published payload, or a fold
    # that "succeeded" with zero rows against a population of hundreds of
    # thousands. A gate that cannot measure must not read GREEN.
    "calibration_published_twin",      # terminal + measured + verdict + db_rows
    # UX-P134: the tournament register drift sentinel. Enrolled FROM BIRTH per
    # #1884, because its false-green is already known and is the one this
    # module exists for: a run that compared ZERO registered identities and a
    # run that found no drift both return without error and mean opposite
    # things. Its `terminal` separates them — `no_work` when nothing was
    # watched, `failed` when every watched tournament errored, `complete` only
    # when a comparison actually happened. Finding drift is `complete`: the
    # sentinel's job is to notice, and noticing is success.
    "tournament_register_sentinel",    # terminal + tournaments + errors
    # #2007 (CAL-P084): the beat gauge sampler. Enrolled AT BIRTH with terminals,
    # and it is the purest instance of this module's founding shape yet — a
    # SAMPLER's failure mode is not an error, it is running forever and capturing
    # nothing, which is `kalshi_trades` exactly (500 fetched, 500 empty, GREEN
    # every 6h for ten weeks). Its terminals: `complete` only when the current
    # beat is in the ring, `failed` when the ledger could not be read / the row
    # could not be keyed / the ring could not be written, and `partial` for the
    # producer's condition — no beat landing in over two periods, or a required
    # gauge the beat stopped writing. The sampler working over a producer that
    # has stopped is the one state that would otherwise look identical to health.
    #
    # CAL-P1042 (#3733) moved the missing-gauge case out of `failed` and into
    # `partial`, and it is the sharpest case in this file FOR this file: an
    # observer that publishes the PRODUCER's condition as its OWN verdict is the
    # crying-wolf failure the header thirty lines up warns about, arriving from
    # the inside. It read `consecutive_failures: 78` / `health: critical` on
    # 2026-09-06 while banking every beat in 0.3s, because one gauge had been
    # absent since 2026-09-05T07:19Z. `partial` keeps the signal (NOT_GREEN, and
    # `record_task_incomplete` records it under its own counter) while dropping
    # the escalation that spent it. The two facts are now separately named on
    # the run artifact — `self_ok` and `producer_condition` — so neither has
    # to be inferred from the other.
    "calibration_beat_gauge_sampler",  # terminal + appended + summary + ledger_age_s
    # #2199: the futures price refresher. Enrolled AT BIRTH with a terminal, and
    # it exists BECAUSE of a false green — two discovery polls reported success
    # for weeks while 900 of the 907 high-value tier-1 open futures markets went
    # uncaptured, including every marquee championship field. A refresher that
    # inherited that blindness would be worse than none: it would look like the
    # fix. So a run that attempted markets and wrote zero snapshots is `failed`,
    # not `complete`; a budget- or error-truncated run that did write is
    # `partial`; and `no_work` covers both "nothing was stale" and "everything
    # stale was already attempted this window", which are opposite states and are
    # given different `reason`s rather than one shared silence.
    "futures_price_refresh",           # terminal + snapshots_written + remaining_stale
    # UX-P143 / CERT C-UX-P139-GRID-REGISTER-1 [P2]: the two rails that keep the
    # tournament hub current. Enrolled in the SAME change that gives them
    # terminals, per the trap thirty lines up — the cert found them calling
    # `_tracked_run` with no terminal at all, so `verdict_for` returned the
    # non-authoritative legacy unknown and both read GREEN by default.
    #
    # They need it more than most, because their failure does not show: a dead
    # price refresh does not blank the grid, it lets every number on it AGE, and
    # a dead results sync does not show a wrong score, it shows none. The page
    # looks the same either way. `tournament_price_refresh` returns `failed` for
    # an unreadable register, a fetch that raised, zero markets returned, a write
    # that raised, and zero snapshots written; `no_work` for a register that pins
    # no Polymarket identity (a retired tournament is honest, and still not
    # GREEN). `tournament_results_sync` returns `failed` when nothing reached the
    # cache and `complete` with a populated `errors` list — hence PARTIAL — when
    # only some tours landed.
    "tournament_price_refresh",        # terminal + reason + snapshots_written
    "tournament_results_sync",         # terminal + reason + written + errors
    # #3879: the fourth price rail, the served Polymarket long tail. Enrolled AT
    # BIRTH (#1884) and in the same change that gives it a beat, because it is
    # the sibling of the two above and shares their whole failure shape — a dead
    # refresh rail does not blank a page, it lets every number on it age wearing
    # whatever freshness word the gates award it. `failed` for a selector that
    # could not run, every batch's fetch raising, or zero snapshots written from
    # markets that were due; `no_work` (never GREEN) for "nothing was stale" and
    # for "everything stale was attempted this window", which are opposite states
    # and carry different `reason`s. Its summary also carries the population
    # census — `served_markets` / `stale_markets` — so the rail's own terminal
    # answers #3879 acceptance 2 rather than an ad-hoc query having to.
    "polymarket_condition_refresh",    # terminal + reason + snapshots_written + census
    # #2077 (queue 419): the nightly settlement-capture sweep. Enrolled AT BIRTH
    # per #1884, and — per the trap this file spends thirty lines on — in the
    # same change that gives it a beat, because the terminal it needs already
    # exists: `settlement_sweep_runner._verdict` was written to separate the
    # FOUR zeros before there was anything to enforce them.
    #
    # Those four are why enrolment matters here rather than being paperwork. A
    # sweep over an expiring population has two different zeros that look
    # identical from outside and mean opposite things: `no_work/all_captured`
    # ("every cohort row is already captured") and `failed/total_loss`
    # ("selected 1,200, captured 0"). A third, `partial`, is the one that would
    # otherwise rot quietly — a budget-capped run is BY DESIGN and returns
    # successfully every night, so a lane reading invocations would see a
    # healthy task while the backlog it exists to drain grew. `partial` is
    # NOT-GREEN here, deliberately: the sweep's job is to finish, and a run that
    # left rows behind has not.
    "settlement_sweep",                # terminal + captured + skipped_by_bucket
    # LAT-P137: the Search page's category-census producer. Enrolled AT BIRTH
    # per #1884, in the same change that gives it a beat, and for the reason
    # this module exists rather than for tidiness: a warmer's failure is
    # INVISIBLE from the surface it protects. The route still answers 200 with a
    # served payload whether or not this task ever ran — it just answers in
    # 1,365 ms instead of 28 ms, to whoever happens to arrive after the mirror
    # passes its serve ceiling. Nothing else on the fleet would notice, which is
    # precisely the arrangement LAT-P122 shipped and this queue is repairing.
    #
    # Its terminal distinguishes the two zeros a warmer can produce: `complete`
    # only when the census reads BACK with a `created_at` this run wrote, and
    # `failed` when the build raised, timed out, or was written into a Redis
    # that did not keep it. "The build returned" is not "the next reader is
    # covered" (gotcha #53).
    "warm_futures_categories",         # terminal + published + created_at
    # LAT-P138 (#1249 follow-up): the team prop-families producer and the
    # per-team rebuild it dispatches. Enrolled AT BIRTH per #1884, in the same
    # change that gives them a beat and a terminal, because a warmer's failure is
    # INVISIBLE FROM THE SURFACE IT PROTECTS — the route answers 200 either way,
    # just 2.6-16.8 s instead of milliseconds, and the only symptom is a slow page
    # nobody is timing.
    #
    # The two zeros this separates: `warm_prop_families` returning
    # `dispatched: 0` because every team was already locked by a reader-triggered
    # rebuild (fine) versus because the reachable-set query failed (`failed`,
    # `selected: 0`). And `refresh_prop_families` returning without writing,
    # which is the one that would otherwise rot: a DEGRADED build (statement
    # timeout) deliberately does not write, so the mirror is exactly as old as
    # before and the pass reads `failed`, never `complete`.
    "warm_prop_families",              # terminal + selected + dispatched
    "refresh_prop_families",           # terminal + rebuilt + degraded
    # LAT-P193: the image-dimension backfill. Enrolled AT BIRTH per #1884, in the
    # same change that gives it a terminal, because it is a bounded sweep over a
    # finite population and therefore has this module's founding shape: a run
    # that sized every URL it selected and a run whose image host was
    # unreachable both return a tidy counter dict and mean opposite things. Its
    # terminal separates them — `no_work` when the population is drained (the
    # steady state, and honestly not GREEN), `complete` when every selected URL
    # was measured, `partial` on a mixed pass, and `failed` when it selected
    # work and measured none of it. The last one is the one that would rot:
    # every consumer treats a NULL dimension as "fall back to the old
    # behaviour", so a permanently failing backfill breaks nothing visible and
    # would simply never finish, quietly, forever.
    "backfill_image_dims",             # terminal + urls + measured + failed
    # CAL-P998 / D47 (#2771): the Kalshi resolution-window sweep, enrolled AT
    # BIRTH and — per the trap this file spends thirty lines on — in the same
    # change that gives it a terminal, because enrolment without one is a no-op.
    #
    # It has this module's founding shape twice over. Its population EXPIRES
    # (Kalshi purges market data at >=74/<86 days), so a batch that resolved
    # nothing at the venue and a batch with nothing left to resolve return the
    # same tidy counter dict and mean opposite things. And its own zero-yield is
    # a normal return value with two meanings: `complete` when the eligible set
    # is genuinely empty, `partial` when rows WERE selected and none could be
    # written — the batch spent its whole slot on rows the venue would not
    # resolve, the population did not move, and the next run selects the same
    # head. `failed` is reserved for every selected row erroring, which is an
    # outage and must not read as a drained population.
    #
    # What would rot without this: the sweep is the only thing that can correct
    # a row Kalshi has already finalized (gotcha #33 — the open-market poll can
    # never re-enumerate one), so a permanently inert beat breaks nothing
    # visible and simply lets dead last-trade prices keep rendering as live.
    "kalshi_resolution_window",        # terminal + candidates + writes_applied
    # #4655, the EVENT-DRIVEN arm of the same repair. Enrolled in the change that
    # gives it a terminal, per the trap above.
    #
    # It needs enrolment more than its population sibling does, not less: its
    # ordinary healthy return is ZERO WRITES, because most ten-minute windows
    # contain no game that just finished. Unenrolled, "no game finished" and
    # "every leg of the game that just finished errored at the venue" are the
    # same returning invocation, and the surface that is supposed to prove a
    # finished game gets reached within 30 minutes would read GREEN through an
    # outage. `partial` is also load-bearing here and is NOT a failure: a game
    # our authority called final that Kalshi has not finalized yet selects rows
    # and writes none, every ten minutes, until the venue catches up.
    "kalshi_recent_finals",            # terminal + candidates + writes_applied
    # #2722 / CERT-4117, the VENUE-KEYED arm of the same repair. Enrolled in the
    # change that gives it a terminal. Its healthy steady state is a run that
    # walks ten minutes of settlements and matches nothing of ours, so without
    # enrolment a venue that stopped answering, or stopped applying the settled
    # time filter, would read the same. `failed` on a refused filter or a lost
    # watermark; `partial` when it is behind and finished no window.
    "kalshi_settled_feed",             # terminal + steps_completed + behind_seconds
    # #2907 (authority/049). Enrolled in the same change that gives it a
    # terminal, per the trap two entries up: enrolment without one buys nothing.
    #
    # This task ran hourly for its whole life and wrote ZERO rows — measured
    # 2026-09-06, 0 of 2,610 events carried `statpal_injuries`. It asked
    # `v2/soccer/injuries`, which 404s (the v2 name is `injuries-suspensions`),
    # and `_get` turns every 404 into None, which the caller turned into `[]`,
    # which is also what "nobody is hurt today" looks like. A dead endpoint and
    # a quiet day were the same summary, so the health surface had nothing to
    # go on and reported a returning invocation for months.
    #
    # Its terminal is `failed` whenever a SUPPORTED sport could not be read, and
    # `complete` otherwise — including when the venue serves no injury path for
    # a sport at all, which is a fact about the venue and not a failed run.
    "statpal_injuries",                # terminal + fetch_failures
    # #2907 acceptance bullet 2 (authority/096) — the SURVIVOR of that same
    # retirement, enrolled for the same reason one entry up and, again, in the
    # change that gives it a terminal.
    #
    # `statpal_injuries` was the dead task; this is the one that still matters.
    # `sync_statpal_schedules` IS #2867's ship — every game exists on the site
    # before a market lists it — and on 2026-09-10 it read 15 starts / 15
    # successes / 0 failures / `terminal: None`. With no terminal it classified
    # as `_LEGACY`, and outside this set `verdict_for` downgrades even that to a
    # non-authoritative `unknown`, so all three of these banked one green row:
    # a pass that read 374 fixtures and correctly wrote 0 (NFL is already
    # complete from ESPN/The Odds API), a pass the venue answered emptily, and a
    # pass that could not ask at all.
    #
    # Its terminal is `failed` only when EVERY sport it asked about was
    # unreadable, `partial` when some were, and `complete` otherwise — a quiet
    # board is not an alarm, or the alarm stops being read.
    "statpal_schedules",               # terminal + fetch_failures
    # #14183 (row 7): daily recategorize_other sweep uses keyset cursor + 240s budget.
    "recategorize_other",              # terminal + cursor_end + duration_s
    # #14183 (row 6): hourly theme collection pass shares one task-level deadline
    # across all containers; enrolled so budget/soft-limit partial runs read NOT-GREEN.
    "assemble_theme_collections",      # terminal + containers[].terminal
    # #4732, enrolled IN THE SAME CHANGE that gives it a terminal — this task had
    # NO terminal fields at all and read `not_enforced(unknown:no_terminal_fields)`.
    # The cost of that was measured, not imagined: NFL and MLB standings were
    # EMPTY FROM INCEPTION — 0 of 32 and 0 of 33 teams, in season, on mornings
    # NBA and NHL wrote 30 and 32 successfully — because the parser navigated
    # `standings.tournament...` and those two sports nest under
    # `standings.category...`. The pass banked `success` with
    # `total_teams_updated: 62` throughout: a healthy-looking number that was
    # exactly the two off-season sports and neither of the two in season.
    #
    # `complete` only when every sport it could ask was asked AND yielded rows;
    # `partial` when one came back unreadable, unparsed or unmatched; `failed`
    # when every asked sport was unreadable; `no_work` when it asked nobody. The
    # nine `no_venue_path` keys (soccer ×7, tennis ×2 — both 404 for standings)
    # are reported but do not grade, because this task's beat runs the all-sports
    # form daily and a permanently amber terminal reports nothing.
    "statpal_standings",               # terminal + fetch_failures + sports_unasked
    # #2927 Phase 2: the event-container assembly pass. Enrolled IN THE SAME
    # CHANGE that gives it terminals, because this file's own trap is that
    # either half alone is worthless — and here the empty case is not an edge
    # case, it is the normal one for as long as the Phase 1 migration is held.
    # A pass that finds nothing must not bank a success: `skipped` while the
    # four tables do not exist, `partial` when the pass ran and no member was
    # found (an anchor whose series went dark, a window that refused
    # everything), `failed` only when every declared edition raised, and
    # `complete` only when at least one member was actually edged. Without
    # enrolment all four read as the non-authoritative legacy unknown and
    # `_tracked_run` records a bare returning invocation — a hub producer that
    # has never produced a hub, permanently green.
    "assemble_containers",             # terminal + members + edges_written
    # #7781, enrolled IN THE SAME CHANGE that gives it a terminal — same reason
    # as the three entries above, and the same cost shape. `opening_repair_drain`
    # is the beat #7665 shipped because the in-pipeline phase it replaces sits
    # five `_cannot_afford` gates below an exit that task's own source calls its
    # only path. Its loop catches every exception into `errors` and RETURNS, so
    # before this it read `not_enforced(unknown:no_terminal_fields)` and there
    # was no path by which it could report a bad run: a raise on the first batch
    # banked `successes_24h: 1`, `consecutive_failures: 0`, `health: healthy`.
    # It is now the ONLY thing promoting openings, and the accuracy page prices
    # a settled question with `COALESCE(calibration_probability,
    # opening_probability)`, so a silently dead drain is settled questions
    # quietly ceasing to gain the price they opened at.
    #
    # `failed` only when it errored AND examined nothing; `no_work` when there
    # was nothing to walk (the wrap); `complete` otherwise, downgraded to
    # PARTIAL by `_has_damage` when `errors` is non-empty.
    #
    # WHAT IT IS NOT GRADED ON. Not `restored`, and not #7665's pre-registered
    # `examined > 400,000 with restored == 0` falsifier — that was true on
    # 2026-09-21 and it INVERTS. The cursor advances over what was EXAMINED, not
    # what was repaired, and the walk wraps, so once the promotable population
    # is drained "examined a million, restored zero" is the healthy steady
    # state. Grading on it would redden this beat permanently at the moment it
    # finished its job. Not `deadline_hit` either: the wall stopping a run
    # partway is the design, and was true of the healthy first fire.
    "opening_repair_drain",            # terminal + errors
    # #11929 PR-A, enrolled IN THE SAME CHANGE that gives it a terminal. The
    # settled-market venue history backfill: `complete` only when every market
    # it selected finished, `partial` when the wall budget, the row throttle or
    # a venue 429 stopped it or a market failed (`errors`), `no_work` when the
    # cohort was empty, which must not bank a success.
    "venue_history_backfill",          # terminal + completed/total + errors
    # #12231, enrolled from birth (#1884). The grouping sentinel's artifact is
    # its weekly post on #12221: `complete` only when the counts were computed
    # AND that post is on the issue (posted or already there) AND any filing due
    # ran cleanly; `failed` when the population could not be read or the post
    # did not land; `partial` when a definition failed to evaluate, its memory
    # was unreadable or filing failed. A run that returned without posting
    # must not read GREEN.
    "grouping_sentinel",               # terminal + report.action + filing
    # #14164: nightly snapshot collapse (`collapse_snapshots:{table}`), enrolled
    # with explicit terminals and structured `collapse_snapshots_alert` logging
    # so a timed-out or failing pass is loud instead of silent.
    "collapse_snapshots:odds",
    "collapse_snapshots:winprob",
    "collapse_snapshots:futures",
    # #14183 row 1: movement retirement, dated-basis banking, and movers warm.
    "update_max_movement",             # terminal + retire_deferred + movers_warm
    # #14183 row 8: team-link backfill + phase budget + soft time limit handling.
    "backfill_team_links",             # terminal + stopped_at + errors
    # #13081: Live Activity push-to-start sweep (`deliver_activitykit_starts`).
    # Enrolled so a pass whose pre-cut candidate pool exceeds MAX_EVENTS_PER_BEAT
    # (`events_scanned < events_matched`, `terminal: "partial"`) is loud via both
    # the `_UNIT_PAIRS` check and explicit `terminal` rather than reading GREEN.
    "deliver_activitykit_starts",
    # #14002 Order #3 (517: A): enrolled from birth with explicit terminals
    # (`complete`/`partial`/`failed`) and slice/byte counters.
    "maintain_futures_chart_cache",
    "fill_futures_chart_cache_scope",
    # #13609: one championship grid rebuilt behind a reader (terminal + outcome).
    "refresh_playoff_grid",
    # #12031: 90-day search_query_logs aggregation & purge (gated until owner line).
    "enforce_search_log_retention",
    # #14183: half-hourly Kalshi settlement fast lane (`grade_fresh_kalshi_settlements`).
    # Enrolled so partial/failed venue reads and batch commit failures report
    # honestly instead of reading non-authoritative unknown.
    "kalshi_fresh_grades",             # terminal + api_errors + commit_errors + errors
    # #12492/#12611: Calibration Sentinel (`calibration_sentinel`). Enrolled so a
    # failed or timed-out canonical published-curve evaluation (`terminal: "failed"`)
    # records an authoritative FAILED verdict instead of silently reading GREEN
    # while skipping cohort filing.
    "calibration_sentinel",            # terminal + errors
    # #14482 / 574: A: daily /guess nightly card writer + morning freeze/Call 116 fallback.
    "write_guess_daily_cards",         # terminal + reason + cards_written + spend caps
    "precheck_tomorrow_guess_daily",   # terminal + status + short_steps + refusals
    "guess_daily_maintenance",         # terminal + reason + fallback_used
    # #14515: Discover candidate base + Sports-day upcoming prewarm; a pass where
    # every Sports-day target failed and 0 keys filled must fail loudly, not read GREEN.
    "precompute_discover_candidate_base",
    # #14564 / 606: A, 609: A: return forecast + morning grading.
    "compute_guess_return_forecast",   # terminal + status + estimated_cost_usd
    "grade_guess_return_forecast",     # terminal + n_graded + model_beats_plain
    # #14919 / 671: A: Stage 2 Rodeo cards bank refresh.
    "refresh_guess_rodeo_cards",       # terminal + cards_active + cards_upserted
    # #14183 5(a): live-feed 30s republisher; returns complete (all published or idle
    # no_live_shapes), partial (pass_wall_cap / subset), failed (0 of N), skipped (disabled).
    "prewarm_live_feed_shapes",        # terminal + shapes_published + shapes_targeted
    # #14875: Discover LLM metadata enrichment; returns failed when processed > 0 and
    # generated == 0, partial on partial errors, complete on full/no-stale pass, skipped when disabled.
    "enrich_discover_llm",             # terminal + processed + generated + errors
    # #15370: bounded retry sweep for deferred provider deletions; returns complete only
    # when failed == 0 and no pending deletion exceeds 1h, partial when some finish, failed otherwise.
    "retry_provider_account_deletions",  # terminal + pending + finished + failed + stuck_over_1h
    # #15445 items 2 & 3: surface missed 90% publication coverage and zero-row Discover label evals.
    "probability_publication_coverage",  # status (ok / alarm / degraded / disabled) + coverage_alarm
    "discover_label_eval_snapshot",      # terminal + row_count (complete when > 0, no_work when 0)
    # #15871 / Call 392: a venue "gone" (410) or fetch failure in generic history fill must report failed/partial, never silent empty/complete.
    "generic_market_history",          # terminal + errors
    # #15963: the same for the tournament charts. Points nobody can read are not "nothing there".
    "futures_chart_series",            # terminal + errors
    # Quiet-hours staged futures restage catch-up: failed cursor/unit writes
    # must record FAILED (never legacy unverified success resetting failures).
    "rebuild_futures_calibration_bank",  # status: failed | skipped | idle | ok
})


def classify_summary(result: Any) -> TaskVerdict:
    """Map a task's returned value to a :class:`TaskVerdict`. Never raises."""
    try:
        return _classify(result)
    except Exception:  # noqa: BLE001 — a contract that can crash a task is worse
        return TaskVerdict(UNKNOWN, "classifier_error", authoritative=False)


def verdict_for(task_name: str, result: Any) -> TaskVerdict:
    """The verdict ``_tracked_run`` acts on, for this task label.

    Outside :data:`ENFORCED_TASKS` the classification is still computed and
    carried in the reason (so an operator can see what the contract WOULD have
    said, and adding the task to the set is a one-line change), but the verdict
    is non-authoritative ``unknown`` — the pre-300H recording, unchanged.
    """
    verdict = classify_summary(result)
    if task_name == "deliver_activitykit_starts" and verdict.verdict == COMPLETE:
        rejected_count = _as_int(result.get("rejected")) if isinstance(result, dict) else None
        if rejected_count is not None and rejected_count > 0:
            accepted_count = _as_int(result.get("accepted")) or 0
            if accepted_count == 0:
                return TaskVerdict(
                    FAILED, f"rejected={rejected_count}", authoritative=True
                )
            return TaskVerdict(
                PARTIAL, f"complete_with:rejected={rejected_count}", authoritative=True
            )
    if task_name == "precompute_discover_candidate_base" and isinstance(result, dict):
        sd = result.get("sports_day")
        if isinstance(sd, dict):
            sd_failed = _as_int(sd.get("failed")) or 0
            sd_warmed = _as_int(sd.get("warmed")) or 0
            if sd.get("outcome") == "error" or (sd_failed > 0 and sd_warmed == 0):
                return TaskVerdict(
                    FAILED,
                    f"sports_day_zero_filled:failed={sd_failed}",
                    authoritative=True,
                )
            if sd_failed > 0 and verdict.verdict == COMPLETE:
                return TaskVerdict(
                    PARTIAL,
                    f"sports_day_partial:warmed={sd_warmed},failed={sd_failed}",
                    authoritative=True,
                )
    if (
        task_name == "futures_price_refresh"
        and verdict.verdict == COMPLETE
        and isinstance(result, dict)
    ):
        gm_candidates = _as_int(result.get("game_market_candidates")) or 0
        gm_priced = _as_int(result.get("game_market_priced")) or 0
        if gm_candidates > 0 and gm_priced == 0:
            return TaskVerdict(
                PARTIAL,
                f"game_market_zero_priced:candidates={gm_candidates}",
                authoritative=True,
            )
    if task_name in ENFORCED_TASKS:
        return verdict
    return TaskVerdict(
        UNKNOWN, f"not_enforced({verdict.verdict}:{verdict.reason})", authoritative=False
    )


def _classify(result: Any) -> TaskVerdict:
    if not isinstance(result, dict):
        # Includes None and the ``{"result": "..."}`` shim _tracked_run wraps a
        # scalar return in. An invocation that returned is not proof of work.
        return TaskVerdict(UNKNOWN, "non_dict_return", authoritative=False)

    # --- adapter: durable phase ledger (precompute_calibration_main) ---------
    ledger = result.get("phase_ledger")
    if isinstance(ledger, dict) and ("terminal" in ledger or "health" in ledger):
        return _phase_ledger_verdict(ledger)

    terminal = _as_str(result.get("terminal"))
    status = _as_str(result.get("status"))

    if terminal is None and status is None:
        return _LEGACY

    # Unit pairs are only read on a summary that already speaks the vocabulary.
    # A legacy dict carrying ``{"completed": 5, "total": 12.4}`` (seconds, in at
    # least one task) must not be reinterpreted as a shortfall.
    units = _unit_verdict(result)

    # --- explicit failure wins over everything ------------------------------
    if terminal in _TERMINAL_FAILED:
        return TaskVerdict(FAILED, f"terminal:{terminal}", authoritative=True)
    if terminal is None and status in _STATUS_FAILED:
        return TaskVerdict(FAILED, f"status:{status}", authoritative=True)

    # --- a run that banked nothing proves nothing ---------------------------
    if terminal in _TERMINAL_NO_WORK:
        return TaskVerdict(UNKNOWN, f"terminal:{terminal}", authoritative=True)
    if terminal is None and status in _STATUS_NO_WORK:
        return TaskVerdict(UNKNOWN, f"status:{status}", authoritative=True)

    # --- shortfall in named units beats an optimistic status ----------------
    if units is not None:
        return units

    if terminal in _TERMINAL_PARTIAL:
        return TaskVerdict(PARTIAL, f"terminal:{terminal}", authoritative=True)
    if terminal is None and status in _STATUS_PARTIAL:
        return TaskVerdict(PARTIAL, f"status:{status}", authoritative=True)

    complete = terminal in _TERMINAL_COMPLETE or (
        terminal is None and status in _STATUS_COMPLETE
    )
    if not complete:
        # Speaks the vocabulary, but with a word we do not know. Do not guess.
        label = f"terminal:{terminal}" if terminal else f"status:{status}"
        return TaskVerdict(UNKNOWN, f"unrecognised:{label}", authoritative=True)

    # --- a complete terminal still has to survive its own caveats -----------
    damage = _has_damage(result)
    if damage:
        return TaskVerdict(PARTIAL, f"complete_with:{damage}", authoritative=True)
    if result.get("stopped_at"):
        return TaskVerdict(
            PARTIAL, f"complete_but_stopped_at:{result['stopped_at']}", authoritative=True
        )
    if result.get("preview_authority_stopped") is True:
        halt_reason = _as_str(result.get("preview_authority_halt_reason"))
        reason = (
            f"preview_authority_stopped:{halt_reason}"
            if halt_reason
            else "preview_authority_stopped"
        )
        return TaskVerdict(PARTIAL, reason, authoritative=True)
    # ``published`` is only consulted when the task reports it. A task that
    # publishes an artifact and says it did not is not complete, whatever its
    # terminal says.
    if "published" in result and not result.get("published"):
        return TaskVerdict(PARTIAL, "complete_without_publish", authoritative=True)

    return TaskVerdict(COMPLETE, f"terminal:{terminal or status}", authoritative=True)


# =============================================================================
# Worker shutdown — CAL-P081 (#2052, #2007)
# =============================================================================
#
# A ``SystemExit`` reaching a task is never the task's fault. Nothing in
# ``app/`` raises one (verified by grep across the package); it arrives from the
# runtime, and in a Celery prefork worker on Heroku that means the child is
# being torn down — a deploy, a dyno cycle, a manual restart.
#
# Recording it as a thrown FAILURE is the same defect as #2052's cancelled unit,
# one layer up: ``consecutive_failures`` climbs against a build that was working
# and was interrupted. On 2026-08-20 ``precompute_calibration_main`` carried
# ``consecutive_failures: 2`` and ``last_error: "-241"`` — a bare ``str(exc)``,
# ambiguous between ``KeyError(-241)``, ``Exception(-241)`` and an exit code, on
# a task that had been killed by a deploy.
#
# NAMING IT COST A MANUAL CROSS-REFERENCE AGAINST ``heroku releases``, TWICE.
# The correlation is unambiguous once you have both halves — the failure at
# 19:35:48Z against release v3877 at 19:35:24Z (+24s), and the earlier one at
# 16:16:18Z against v3873 at 16:16:02Z (+16s) — and neither half was in the
# record. Heroku already exports ``HEROKU_RELEASE_VERSION`` and
# ``HEROKU_RELEASE_CREATED_AT`` into the dyno's environment, so the second half
# can simply be written down at the moment it is true.
#
# -----------------------------------------------------------------------------
# LAT-P329 (#4950) — THE HALF ABOVE WAS WRITTEN DOWN, AND IT NAMES THE WRONG
# RELEASE. This is the correction, and it is worth reading before touching the
# fields below, because the original reasoning is persuasive and wrong.
#
# Those ``+24s`` / ``+16s`` deltas were computed OUTSIDE the dyno, by subtracting
# a ``heroku releases`` row from a failure timestamp. ``_release_facts`` was then
# built on the assumption that ``HEROKU_RELEASE_CREATED_AT`` inside the dying
# worker would reproduce that same subtraction. It cannot. Those variables are
# baked into a dyno at boot and never change, so a worker being torn down carries
# the release it is RUNNING — which, during a deploy, is by construction the one
# being REPLACED. The release that does the killing is the new one, and the dying
# process has never heard of it.
#
# So the old age field measured the length of the OUTGOING release's window, and
# the note beside it read that as "old release ⇒ not a deploy" — exonerating a
# deploy in exactly the case where a deploy was the cause. Two production
# specimens, a day apart, both the same shape:
#
#     2026-09-10  env v4410 (19:53:13Z), age 3350 -> interrupt 20:49:03Z
#                 v4411 created 20:48:46Z                        +17s
#     2026-09-11  env v4426 (07:46:23Z), age 3682 -> interrupt 08:47:45Z
#                 v4427 created 08:47:28Z                        +17s
#
# In both, the age field is exactly the outgoing release's window length, and a
# reader obeying the old note was routed away from the true cause.
#
# The dyno cannot fix this by itself: naming the killer needs the release list,
# which is an out-of-process read that a SIGTERM handler has no business making.
# So the split is (1) the worker writes down ``interrupted_at``, the one fact
# only it holds, and the age field is renamed to say what it actually measures;
# (2) :func:`attribute_teardown` does the comparison later, from the summary plus
# a release list, as a pure function with the rule in it rather than in prose.


def _release_facts(now: float | None = None) -> dict[str, Any]:
    """What release this dyno is RUNNING, and how long it had been live just now.

    Every field is either read from the environment or omitted. ``None`` where a
    variable is absent is deliberate: outside Heroku (CI, a laptop) there is no
    release to name, and inventing "unknown" would let a local run look like a
    dyno that failed to report.

    ``running_release_age_s`` is named for what it measures and nothing more.
    It is *not* the age of whatever tore this worker down — see the LAT-P329
    block above and :func:`attribute_teardown`.
    """
    import os
    from datetime import datetime, timezone

    facts: dict[str, Any] = {
        "release_version": os.getenv("HEROKU_RELEASE_VERSION"),
        "slug_commit": (os.getenv("HEROKU_SLUG_COMMIT") or "")[:8] or None,
        "dyno": os.getenv("DYNO"),
    }
    created = os.getenv("HEROKU_RELEASE_CREATED_AT")
    if created:
        facts["release_created_at"] = created
        try:
            stamp = datetime.fromisoformat(created.replace("Z", "+00:00"))
            reference = (
                datetime.fromtimestamp(now, tz=timezone.utc)
                if now is not None
                else datetime.now(timezone.utc)
            )
            facts["running_release_age_s"] = int((reference - stamp).total_seconds())
        except (ValueError, TypeError):
            # A malformed stamp is reported as unparseable rather than dropped —
            # "we could not read the release time" and "there is no release
            # time" are different facts (ruling 075, second clause).
            facts["running_release_age_reason"] = "unparseable"
    return facts


def describe_worker_shutdown(exc: BaseException, *, now: float | None = None) -> dict[str, Any]:
    """The terminal for a task the runtime interrupted. Facts only.

    Returns the ``result_summary`` for :func:`record_task_incomplete`. It states
    the exception class, its code, and the release this dyno is running — and it
    stops there. It does NOT conclude "a deploy killed this", because a dyno also
    restarts for a manual bounce, a platform migration and a memory quota, and a
    summary that names the cause it happens to expect is how the next unfamiliar
    cause gets read as the familiar one.

    LAT-P329 (#4950): what it now writes down is ``interrupted_at`` — the instant
    of teardown, the one fact only this process holds. Attribution is a later,
    out-of-process comparison against the release list; :func:`attribute_teardown`
    is that comparison. The summary carries the evidence, not the conclusion.
    """
    code = getattr(exc, "code", None)
    facts = _release_facts(now=now)
    return {
        "terminal": "interrupted",
        "reason": f"{type(exc).__name__}({code!r})",
        "exception_class": type(exc).__name__,
        "exit_code": code,
        "interrupted_at": _iso_utc(now),
        **facts,
        "note": (
            "The worker was torn down mid-task. This is NOT a task failure and "
            "does not advance consecutive_failures. release_version is the "
            "release this worker was RUNNING, so during a deploy it is the one "
            "being replaced — a large running_release_age_s does NOT rule a "
            "deploy out, it is just how long the outgoing release had been live. "
            "To attribute: look for a release created in the seconds BEFORE "
            "interrupted_at (see attribute_teardown / tools/why-was-it-killed.sh). "
            "No such release means the cause is elsewhere — dyno cycle, memory "
            "quota, manual restart."
        ),
    }


def _iso_utc(now: float | None = None) -> str:
    """The moment of teardown, in the same shape Heroku prints release stamps."""
    from datetime import datetime, timezone

    moment = (
        datetime.fromtimestamp(now, tz=timezone.utc)
        if now is not None
        else datetime.now(timezone.utc)
    )
    return _fmt_utc(moment)


def _fmt_utc(moment: Any) -> str:
    """An aware datetime as a UTC instant, with the ``Z`` earned rather than glued on.

    Caught by running the tool for real: ``heroku releases`` prints ``-0700``
    stamps, and a bare ``strftime(…%SZ)`` renders 08:47:28+00:00 and
    01:47:28-0700 as two DIFFERENT strings both ending in ``Z``. The comparison
    was right the whole time — these are aware datetimes — but the number a
    reader copies out of the report was a local wall clock wearing a UTC suffix,
    which is the same defect one layer down from the one this module fixes.
    """
    from datetime import timezone

    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_stamp(value: Any) -> Any:
    """An ISO-8601 stamp as an aware UTC datetime, or ``None`` if unreadable."""
    from datetime import datetime, timezone

    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _interrupt_moment(summary: dict[str, Any]) -> Any:
    """When the teardown happened, from a summary of any vintage.

    Prefers ``interrupted_at``. Summaries written before LAT-P329 do not carry
    it, and there are live ones in Redis right now, so fall back to the
    arithmetic #4950's reader had to do by hand: the running release's stamp plus
    however long it had been live. ``release_age_s`` is the pre-rename spelling
    and is still on those stored rows.
    """
    direct = _parse_stamp(summary.get("interrupted_at"))
    if direct is not None:
        return direct
    started = _parse_stamp(summary.get("release_created_at"))
    if started is None:
        return None
    age = summary.get("running_release_age_s", summary.get("release_age_s"))
    try:
        from datetime import timedelta

        return started + timedelta(seconds=int(age))
    except (TypeError, ValueError):
        return None


def attribute_teardown(
    summary: dict[str, Any],
    releases: Any,
    *,
    window_s: int = 180,
) -> dict[str, Any]:
    """Name the release that tore a worker down, or say why none can be named.

    The rule the old prose got backwards, written as code so it can be tested.
    A release causes a teardown when it was created in the ``window_s`` seconds
    immediately BEFORE the interrupt and is NEWER than the release the worker was
    running. Both halves matter:

    * *before the interrupt* — a release created after it cannot have caused it;
    * *newer than the running one* — a release cannot tear down the dyno it
      itself started, so the running release is never its own killer. This is the
      clause the environment variables can never satisfy on their own, and it is
      why the answer has to be computed out here.

    ``releases`` is any iterable of mappings carrying ``version`` and
    ``created_at`` (ISO-8601 or datetime); ordering is not assumed. Returns the
    verdict plus the evidence for it, and never raises on a malformed row — an
    unreadable release is skipped, because refusing to attribute anything because
    one row was junk is worse than attributing from the rest.
    """
    moment = _interrupt_moment(summary)
    if moment is None:
        return {
            "killed_by_release": None,
            "basis": "no_interrupt_time",
            "detail": (
                "The summary carries neither interrupted_at nor a "
                "release_created_at/age pair to reconstruct it from."
            ),
        }

    running_at = _parse_stamp(summary.get("release_created_at"))
    candidates = []
    for row in releases or ():
        try:
            created = _parse_stamp((row or {}).get("created_at"))
            version = (row or {}).get("version")
        except AttributeError:
            continue
        if created is None or version is None:
            continue
        lead = (moment - created).total_seconds()
        if lead < 0 or lead > window_s:
            continue
        # A release never kills the dyno it started. With no running stamp to
        # compare against we cannot apply the clause, so we keep the candidate
        # rather than silently dropping it — an over-broad answer a reader can
        # see beats a confident empty one.
        if running_at is not None and created <= running_at:
            continue
        candidates.append((created, version, int(lead)))

    if not candidates:
        return {
            "killed_by_release": None,
            "interrupted_at": _fmt_utc(moment),
            "basis": f"no_newer_release_within_{window_s}s",
            "detail": (
                "Nothing was deployed in the window, so the cause is elsewhere — "
                "dyno cycle, memory quota, manual restart."
            ),
        }

    created, version, lead = max(candidates)
    return {
        "killed_by_release": version,
        "killer_created_at": _fmt_utc(created),
        "interrupted_at": _fmt_utc(moment),
        "lead_s": lead,
        "running_release": summary.get("release_version"),
        "basis": "release_created_immediately_before_interrupt",
    }
