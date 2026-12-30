"""CAL-P084 (#2007, #1544) — the beat gauge sampler, as an instrument that EXISTS ON PURPOSE.

Why this file exists: a descent that survived on luck
------------------------------------------------------
On 2026-08-21 at 12:30:24 UTC the agreement bound finally came down —
``100.0000pp -> 0.5000pp`` at generation ``1787315424367`` — the single event
#2007 had been waiting weeks for. **It was captured by a background process a
PREVIOUS window had left running.** CAL-P082 started
``scripts/sample_calibration_beats.py`` in a terminal; CAL-P083 inherited it
still alive and could therefore quote the descent. Had that process died with
its window, the evidence would not exist, because of one fact about the store:

    ``durable_state_snapshots`` keeps **ONE ROW PER IDENTITY**.

``calibration:main:phase_ledger`` is overwritten every beat. The beat that
promotes the bank is visible for about an hour and is then gone forever. So the
program's central number is observable only by something that is *looking at the
time*, and until now the only thing looking was a human's leftover shell.

CAL-P083 named that and did not fix it. Fable's CAL-P084 item 3 is the fix:
*"finish it into a permanent instrument this cycle so the NEXT promotion's
evidence doesn't depend on a prior window's leftover process. Descent-survived-
on-luck is a named failure; the fix is a sampler that exists on purpose."*

What "fixed gauge" means, and why the gauge list is DERIVED and not typed
-------------------------------------------------------------------------
This module captures a **fixed set of gauges every beat**, so that a later
reader can replay ``build_disclosure`` + ``tolerance_pp`` — the production pair,
imported, never re-derived — over a beat that no longer exists in the ledger.

The gauge list is the part that has already gone wrong twice, both times the
same way, both times found only by accident:

* **CAL-P083 #1** — ``staged:served_drift_uncheckable`` was missing. It is the
  term that can only push the bound **UP**, so a replay off the captured row
  reported ``units_drift_unknown: None`` where production published ``0``.
  Harmless while it is zero; CAL-P069's exact failure the moment it is not.
* **CAL-P083 #2** — ``staged:units_done`` was missing. It is a literal operand
  of the carry-withhold's predicate, so the captured row could show the guard's
  verdict but not its input: the guard could be *agreed with*, never *derived*.

Both were hand-maintained tuple entries that someone forgot. A third was sitting
there unnoticed when this file was written — see ``CONVERGENCE_REASON_PREFIX``
below — which is the proof that a hand-maintained list is the defect, not the
two omissions from it. So:

**:data:`REQUIRED_DISCLOSURE_GAUGES` is read out of
``app.utils.calibration_staged_disclosure`` at import time** by collecting its
``GAUGE_*`` module constants. Adding a gauge there adds it here, with no second
edit and no chance to forget. ``test_calibration_beat_gauge_sampler_p084.py``
pins that in both directions so the derivation cannot be quietly replaced by a
literal later.

Honest terminals, because a sampler's failure mode is silence
--------------------------------------------------------------
The dangerous outcome is not an error. It is a sampler that runs every hour,
returns cleanly, and captures nothing — the ``kalshi_trades`` shape (gotcha #53:
500 fetched, 500 empty, recorded SUCCESS every 6 h for ten weeks). Three
terminals, and the middle one is the one that exists for that:

``complete``
    the current ledger generation is in the history when the run ends —
    appended now, or already there from the previous sample. Both are the job
    done; ``appended`` says which, so "the sampler ran" and "a beat was
    captured" never collapse into one fact.
``partial``
    the sampler worked and **the producer did not** — no beat has landed in
    longer than :data:`LEDGER_STALE_AFTER_S`, or the beat did not write every
    gauge the derived bound needs. It must not read GREEN, because a green
    sampler over a stopped producer is precisely the blindness this instrument
    was built to end.
``failed``
    the ledger could not be read, the row could not be keyed, or the history
    could not be written. A failed durable write is a FAILED run here (unlike
    the twin, where the measurement is the product and the record is secondary):
    for a sampler the record IS the product.

It is enrolled in ``ENFORCED_TASKS`` in the same change that gives it these
terminals — enrolment without a terminal is a documented no-op.

The observer's verdict is not the producer's condition (CAL-P1042, #3733)
-------------------------------------------------------------------------
Those three terminals shipped with the gauge check in the ``failed`` arm, and
that one placement cost the instrument its own signal. By 2026-09-06 the sampler
read ``consecutive_failures: 78`` / ``health: critical`` **while working
perfectly**, because ``staged:served_at`` had been absent from the beat since
2026-09-05T07:19Z. Seventy-eight reds, not one of them about the sampler, and
unfalsifiable from outside without opening ``last_result_summary`` by hand.

So the two questions are asked separately and answered separately —
:func:`sampler_did_its_job` and :func:`producer_condition`, both pure, both on
the run artifact by name. ``health`` tracks the first. The second is reported,
never suppressed: it still costs the run its GREEN, it just no longer counts as
the instrument breaking. See :func:`decide_terminal` for the full argument and
why ``partial`` rather than a downgrade to GREEN.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any, Optional

# Module-level ON PURPOSE, where the rest of this file imports locally: `_WRITE_OK`
# is a module-level constant derived from it, and a local import cannot feed one.
# Safe because `durable_snapshots` reaches back into `app.tasks` only from inside
# function bodies, so there is no import cycle to close here (#3782).
from app.services.durable_snapshots import PUBLISH_STATUS_DURABLE

logger = logging.getLogger(__name__)

#: A fixed instant, used only as the ``now`` handed to ``build_disclosure`` when
#: neither the beat's own stamp nor the served epoch is readable. In that state
#: the disclosure is always ``unmeasured`` and never reads ``now`` — this exists
#: so that if a future branch DOES read it, the value is a constant rather than
#: the wall clock. A deterministic wrong number is findable; a clock-dependent
#: one is what gotcha #44 is a list of.
_EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)

#: The durable artifact this sampler owns. Deliberately NOT the ledger's own
#: identity: this row must survive the ledger being overwritten, which is the
#: entire point.
HISTORY_IDENTITY = "calibration:beat_gauge_history"
#: ⚠️ DO NOT BUMP THIS TO DESCRIBE A NEW FIELD ON A ROW. It is the envelope's
#: ``expected_version``, so a bump makes the whole banked ring unreadable in one
#: deploy and throws away the seven days of history the ring exists to hold. Row
#: shape is versioned per row instead — :data:`GAUGE_CAPTURE_VERSION`.
HISTORY_SCHEMA = "calibration-beat-gauge-history/v1"

#: How many beat observations the ring keeps. 168 = 7 days at the hourly beat.
#:
#: Sized, not guessed. One observation is ~30 keys of scalars, ~1.3 KB of JSON,
#: so the row lands near 220 KB — the same order as the Gate 0 twin's 195 KB
#: artifact, which the store and the admin rail both already carry comfortably.
#: Seven days is chosen against the thing being measured: the bound's sawtooth
#: has a period of roughly 16 beats, so a week holds ~10 full teeth and cannot
#: be fooled by one atypical cycle.
HISTORY_LIMIT = 168

#: The beat's scheduled period (``precompute-calibration-main`` is
#: ``crontab(minute=15, hour=12)``: daily since 215-B, Nov 16 2026).
BEAT_PERIOD_S = 86400

#: A ledger row older than this means beats have STOPPED, not that this sample
#: had nothing to do. Two full periods plus the measured finish-time spread
#: (~18-22 min): one skipped beat is a real event but within normal turbulence,
#: two in a row is a producer that is down.
LEDGER_STALE_AFTER_S = 2 * BEAT_PERIOD_S + 1500

#: ``build_disclosure`` reads any key with this prefix — it is a PREFIX SCAN, not
#: a named key, and no fixed tuple can ever contain it.
#:
#: 🔴 THIS IS THE THIRD BLIND SPOT, AND IT WAS STILL OPEN WHEN THIS FILE WAS
#: WRITTEN. When the convergence reader cannot read the cursor it records
#: ``staged:convergence_reason:<status>``, and ``build_disclosure`` returns
#: ``unmeasured(<that key>)`` — the real reason the bank is unreadable. A
#: capture that dropped these keys would replay as the generic
#: ``units_banked_absent`` instead, so the one row that could explain a
#: disclosure outage would explain it wrongly, with the instrument's authority.
#: Exactly CAL-P028's collapse ("nothing banked" vs "the reader broke") arriving
#: through the sampler.
CONVERGENCE_REASON_PREFIX = "staged:convergence_reason:"

#: The SECOND prefix, added by CAL-P993 (calibration-028): why a ``cancelled``
#: beat was cancelled. Imported from the module that writes it rather than
#: retyped — the CAL-P083 blind spots were both transcription omissions, and a
#: string copied into a capture list is a string free to drift from the one the
#: producer emits.
#:
#: Captured for a reason the disclosure gauges are not: it is the only field in
#: which "a deploy killed the beat" and "the build has not converged" can be
#: told apart, and the ruling 009 freeze score — the number that decides whether
#: ``precompute_calibration.py`` may be touched at all — is computed off this
#: ring. A miss is still a miss; an UNATTRIBUTABLE miss is what this ends.
_CANCEL_CAUSE_PREFIX_FALLBACK = "beat:cancel_cause:"


def _cancel_cause_prefix() -> str:
    """The producer's own constant, read off the module that emits it."""
    try:
        from app.tasks.calibration_main_build import CANCEL_CAUSE_PREFIX
    except Exception:  # noqa: BLE001 — a sampler must never fail on an import
        return _CANCEL_CAUSE_PREFIX_FALLBACK
    return CANCEL_CAUSE_PREFIX


CANCEL_CAUSE_PREFIX = _cancel_cause_prefix()

#: The THIRD prefix, added by CAL-P1002: what happened to the CHECKPOINT, and why.
#:
#: 🔴 THE RING COULD SEE THE GOOD CASE AND NOT THE BAD ONE. ``_run_staged_futures``
#: records ``staged:cursor_<action>`` for every action in
#: ``{fresh, resume, invalidate}`` and ``staged:cursor_reason:<reason>`` beside
#: it. Only ONE of those keys was ever captured — ``staged:cursor_resume``, a
#: fixed name in :data:`OPERATIONAL_GAUGES`. So a beat that RESUMED its
#: checkpoint said so on the banked row, and a beat that THREW THE CHECKPOINT
#: AWAY banked a row on which the entire cursor decision is absent. The one
#: event that costs a day of rebuild was the one event the ring could not name.
#:
#: Measured before this line was written, over the 168-beat ring
#: (2026-09-04, CAL-P1002): three beats reset the bank to 5 from 36, 119 and 76,
#: two of them also dropping a COMPLETE 128-unit served set. All three are among
#: the ten rows carrying no cursor key at all. Two are explained by
#: ``input_fingerprint`` moving across the beat — ruling 075's deploy cause,
#: visible only because the fingerprint happens to be banked separately. **The
#: third (2026-09-03 12:35 PT) has an UNCHANGED fingerprint and is therefore
#: unattributable**, and it is the one that is still costing the curve its
#: freshness. The write site's own CAL-P024 comment says why this hurts: *"the
#: action alone is not diagnostic. Five distinct causes produce INVALIDATE."*
#:
#: WHY THIS ONE IS A LITERAL WHEN :data:`CANCEL_CAUSE_PREFIX` IS AN IMPORT.
#: CAL-P993's rule — read the constant off the module that emits it, never
#: retype it — is the better pattern and it is not available here: the emitter is
#: ``precompute_calibration.py``, which **ruling 009 freezes**, and adding a
#: constant to it would spend a bank wipe to save a string. The drift risk that
#: rule guards against is covered instead by
#: ``test_the_cursor_prefix_still_matches_the_frozen_writer``, which reads the
#: writer's source and fails if the emitted literal ever moves. When the freeze
#: lifts, promote this to the import and delete the guard.
CURSOR_PREFIX = "staged:cursor_"

#: The FOURTH prefix, added by CAL-P1066 (#4314): why NO unit cost may be quoted
#: off this beat.
#:
#: 🔴 THE RING KEPT THE COST NUMBER THE PRODUCER CALLS THE WRONG ONE AND DROPPED
#: THE RIGHT ONE. CAL-P1048 split cost from progress at the write site, and its
#: own comment says which is which: ``staged:unit_ms_mean`` times every unit the
#: beat ran "INCLUDING the one cancelled at the deadline, so it is the right
#: number for attributing elapsed time and **the wrong one for costing a unit**",
#: while ``staged:unit_ms_mean_completed`` costs the units that finished. Neither
#: that gauge, nor the ``no_unit_completed`` reason that explains its absence,
#: was ever added to :data:`OPERATIONAL_GAUGES`. Measured over the live 168-beat
#: ring (2026-09-02T14:22Z → 2026-09-09T11:37Z): ``staged:unit_ms_mean`` on 146
#: beats, ``staged:unit_ms_mean_completed`` on **0**, every
#: ``staged:unit_cost_reason:*`` on **0**.
#:
#: So a cancelled unit — the most expensive unit of the beat, by construction,
#: since it is the one that did not fit — is excluded from the only cost figure
#: a reader can reach, and there is no key saying so. Every cost claim taken off
#: this ring (#3437's 156s → 928s climb, PARKED-MEASUREMENTS' 107 s floor) is a
#: survivor of that exclusion.
#:
#: A LITERAL WOULD HAVE BEEN THE WRONG CALL HERE. :data:`CURSOR_PREFIX` is
#: retyped only because its emitter is the ruling-009 frozen module; this one is
#: emitted by ``calibration_main_build``, so CAL-P993's rule — read the constant
#: off the module that emits it — is available and taken.
_UNIT_COST_REASON_PREFIX_FALLBACK = "staged:unit_cost_reason:"


def _unit_cost_reason_prefix() -> str:
    """The producer's own constant, read off the module that emits it."""
    try:
        from app.tasks.calibration_main_build import UNIT_COST_REASON_PREFIX
    except Exception:  # noqa: BLE001 — a sampler must never fail on an import
        return _UNIT_COST_REASON_PREFIX_FALLBACK
    return UNIT_COST_REASON_PREFIX


UNIT_COST_REASON_PREFIX = _unit_cost_reason_prefix()

#: The FIFTH and SIXTH prefixes, added by CAL-P1306 (#6599): whether the
#: REFINEMENT POLICY that is supposed to end the livelock ever fires.
#:
#: 🔴 THE RING CAN SAY A UNIT CANCELLED AND CANNOT SAY WHAT WAS DONE ABOUT IT.
#: CAL-P1301/1303 exist to break exactly the livelock #6599 describes: a slot
#: that cancels is remembered durably (``staged:unit_cancels:<ref>``), is moved
#: to the tail of the next beat's attempt order, and is CUT FINER — on its
#: second cancellation, or on its first when
#: ``cancellation_is_conclusive`` holds (``staged:unit_cancel_conclusive:<ref>``,
#: then ``staged:unit_split:<outcome>:<ref>``). Not one of those keys matches a
#: prefix above, and none is a fixed name in :data:`OPERATIONAL_GAUGES`, so the
#: entire policy is invisible on the banked row.
#:
#: What that costs, measured on the live ring 2026-09-19: twenty-four
#: consecutive beats (2026-09-18T12:37Z → 2026-09-19T12:37Z) are identical —
#: 128 planned, 2 attempted, 2 cancelled, 0 completed, ``units_banked`` frozen
#: at 1, every one stopping on ``window_stop:units_cancelling`` under one
#: unchanged ``input_fingerprint`` — while the served page sat 98 h stale. On
#: those rows "the refinement never fired" and "the refinement fired every beat
#: and did not help" are the same row, and they call for opposite fixes. The
#: gauges that separate them were being written and thrown away.
#:
#: Cardinality is bounded by the producer, not by hope:
#: ``STAGED_UNIT_MAX_CANCELLATIONS`` ends the beat at the second cancellation,
#: so these two prefixes add at most a handful of keys per observation.
#:
#: LITERALS, FOR :data:`CURSOR_PREFIX`'S REASON AND NOT ANOTHER. The emitter is
#: ``precompute_calibration.py``, which ruling 009 freezes, so CAL-P993's
#: read-it-off-the-emitter rule is unavailable and adding a constant there would
#: spend a bank wipe on a string. The drift risk is carried instead by
#: ``test_the_refinement_prefixes_still_match_the_frozen_writer``, which reads
#: the writer's source and fails if either literal moves. When the freeze lifts,
#: promote both to imports and delete that guard.
#:
#: ``staged:unit_cancel`` is deliberately not suffixed with ``:`` — it is the
#: one stem that covers the per-slot keys AND the two fixed names beside them
#: (``staged:unit_cancelled_after_ms``, ``staged:unit_cancel_not_persisted``,
#: the latter being the signal that the durable memory the whole policy rests on
#: was LOST). It cannot collide with :data:`UNIT_COST_REASON_PREFIX`.
UNIT_CANCEL_PREFIX = "staged:unit_cancel"
UNIT_SPLIT_PREFIX = "staged:unit_split:"

#: Every prefix ``select_gauges`` scans for. One tuple so a third prefix is one
#: line here and nowhere else.
CAPTURED_PREFIXES = (
    CONVERGENCE_REASON_PREFIX,
    CANCEL_CAUSE_PREFIX,
    CURSOR_PREFIX,
    UNIT_COST_REASON_PREFIX,
    UNIT_CANCEL_PREFIX,
    UNIT_SPLIT_PREFIX,
)

#: The FOURTH capture rule, added by CAL-P1030 (#3454) — and the first one that
#: is not a prefix, because a prefix cannot express it.
#:
#: 🔴 WHY A BEAT STOPPED EARLY WAS THE ONE THING THE RING COULD NOT SAY. The
#: producer records a stage the moment it gives up, every time, under a name
#: built from a stem and a reason — ``staged:window_stop:deadline``,
#: ``staged:window_stop:unit_too_large``, ``staged:window_stop:units_cancelling``,
#: ``staged:rebuild_stop:interrupted``, ``staged:rebuild_stop:overlap_lock``,
#: ``staged:rebuild_stop:no_window_after_publish``, ``staged:rebuild_stop:error``,
#: and since #14845 ``staged:rebuild_stop:no_handoff``, ``staged:rebuild_stop:handoff_spent``.
#: **Not one of them was captured**: measured 2026-09-06 over all 168 banked
#: observations, no ``*_stop:*`` key occurs once. So the three most recent beats
#: at the time of writing ended with ~19 of their 23 minutes unused and zero
#: units done, and the ring could show that they stopped but never why.
#:
#: TWO STEMS, SO NOT ONE PREFIX. ``window_stop`` and ``rebuild_stop`` share no
#: prefix beyond ``staged:``, which would sweep in every other staged gauge, and
#: the reason half is interpolated so no fixed name can reach it either. Matching
#: the INFIX is what the producer's own naming convention actually guarantees,
#: and it is the only rule here that a third stem cannot silently escape — which
#: is the defect this file has now recorded four times.
STOP_REASON_INFIX = "_stop:"

#: The namespace the infix is qualified by, so ``_stop:`` cannot match a key
#: belonging to some unrelated producer.
STAGED_PREFIX = "staged:"


def is_stop_key(key: Any) -> bool:
    """True for a ``staged:<stem>_stop:<reason>`` key, whatever the stem. Pure."""
    return (
        isinstance(key, str)
        and key.startswith(STAGED_PREFIX)
        and STOP_REASON_INFIX in key[len(STAGED_PREFIX):]
    )


#: WHAT THE SAMPLER THAT BANKED A ROW WAS ABLE TO RETAIN — stamped onto every
#: observation by :func:`build_observation`, and the reason CERT-2051 blocked the
#: first version of this change.
#:
#: 🔴 A CAPTURE RULE CHANGES WHAT ABSENCE MEANS, AND THE RING OUTLIVES THE CHANGE.
#: The ring holds 168 rows — seven days — so it spans every deploy that edits
#: :func:`select_gauges`, and a row banked by an OLDER sampler has a gauge map
#: from which today's keys were discarded **at capture time**. Re-deriving
#: :func:`bank_drop` from such a map reads "the drop key is absent" as "the drop
#: path ran and dropped zero", because the cursor key it disambiguates against
#: HAS been captured since CAL-P1002. Measured on the live ring: the 6-banked-
#: units → 0 wipe of 2026-09-06 04:16Z was served as ``units_dropped: 0,
#: units_dropped_measured: true`` — gotcha #53 arriving one layer above the field
#: added to end it, with the instrument's authority behind it.
#:
#: So the row says what it could see, and a row that does not say is UNKNOWN. A
#: version is the only marker that works here: the fields themselves are absent
#: on a legacy row, and "absent" is precisely the value that must not be read.
GAUGE_CAPTURE_VERSION = 5

#: The first capture version whose :func:`select_gauges` retains
#: ``staged:units_dropped`` and every ``staged:<stem>_stop:<reason>`` key —
#: i.e. the first version on which their absence from a gauge map is a fact about
#: the BEAT rather than a fact about the sampler. Separate from
#: :data:`GAUGE_CAPTURE_VERSION` so a later capture rule can bump the stamp
#: without silently re-dating this floor.
#:
#: CAL-P1066 bumped the stamp to 3 and this floor did NOT move, which is the
#: whole reason the two constants are separate. A row banked at version 2 still
#: licenses the drop-and-stop reading it always did.
DROP_AND_STOP_CAPTURE_VERSION = 2

#: The first capture version whose :func:`select_gauges` retains the cost half of
#: CAL-P1048's split — ``staged:unit_ms_mean_completed``,
#: ``staged:units_completion_not_banked`` and every
#: ``staged:unit_cost_reason:<reason>`` key.
#:
#: 🔴 THE SEVEN DAYS BEHIND THIS FLOOR ARE THE REASON IT IS A CONSTANT AND NOT A
#: COMMENT. The ring holds 168 rows, so for a week after this ships every row
#: below the floor carries a gauge map these keys were discarded from AT CAPTURE
#: TIME. On such a row "no ``unit_cost_reason``" must read as UNKNOWN, never as
#: "a cost was quotable", and "no ``units_completion_not_banked``" must read as
#: UNKNOWN, never as "the cursor write did not fail" — the second being the
#: durable-state failure that CAL-P1048's own comment calls the opposite
#: diagnosis to a designed cancellation. This lane read exactly that absence as a
#: measured zero while writing #4314, on the live ring, before finding the
#: capture gap. Gotcha #53, one layer above the field added to end it.
UNIT_COST_CAPTURE_VERSION = 3

#: The first capture version whose :func:`select_gauges` retains the refinement
#: half of CAL-P1306 — every ``staged:unit_cancel*`` key, every
#: ``staged:unit_split:<outcome>`` key, and the fixed ``staged:units_split``.
#:
#: 🔴 THIS FLOOR IS LATE, AND THE WEEK IT IS LATE BY IS THE WHOLE POINT OF #6599.
#: CAL-P1306 shipped the two prefixes and the fixed name in ``ec030df12`` and did
#: NOT move the stamp, so for one ring-length every row banked before that deploy
#: carries a gauge map the refinement keys were discarded from AT CAPTURE TIME,
#: stamped with the same ``3`` as every row banked after it. On such a row "no
#: ``staged:unit_split:*``" must read as UNKNOWN, never as "the refinement
#: declined" — and those are the two readings #6599 exists to separate, so
#: reading absence as a decline would answer the ship's own question backwards
#: with the instrument's authority behind it. Gotcha #53, one layer above the
#: field added to end it, for the third time in this file.
#:
#: The stamp moves to 4 WITH this constant rather than in the original ship
#: because a floor that is not also a stamp bump marks nothing: both rows say 3.
REFINEMENT_CAPTURE_VERSION = 4

#: The first capture version whose :func:`select_gauges` retains
#: ``staged:units_refined_slots`` — the SIZE of the refinement ratchet, where
#: :data:`REFINEMENT_CAPTURE_VERSION` above covers the EVENT of one being earned.
#:
#: 🔴 WHY THIS ABSENCE IS THE WORST ONE IN THE FILE TO MISREAD. On a row below
#: this floor the key was discarded at capture time, and the value it would have
#: carried is a LEVEL whose zero is its most important reading. So "no
#: ``staged:units_refined_slots``" must read as UNKNOWN and never as "the build
#: holds no refinements" — those are the same bytes and opposite diagnoses: the
#: first is a sampler that was not looking, the second is a partition that has
#: just been reset to the bare ``STAGED_FUTURES_BUCKETS`` and cannot complete a
#: unit. Gotcha #53, one layer above the field added to end it, for the fourth
#: time in this file.
#:
#: CAL-P1337 (#6868, #8050). Measured: the 2026-09-22 12:36:50Z beat invalidated
#: on ``population_version_malformed`` and went 203 -> 128 planned units — the
#: ~75 refinement children the build had earned, gone with the bank. No row
#: carried the level in either direction, because the writer wrote it only when
#: non-empty and this sampler never kept it. Both halves are fixed together; the
#: floor is what stops the fix being read backwards over the ring-length of rows
#: banked before it.
RATCHET_LEVEL_CAPTURE_VERSION = 5

#: A row banked before CAL-P1030 carries no version at all. Zero, so the
#: comparison against the floor is an ordinary ``<`` and an unparseable or
#: hostile value lands here too — absence fails to unknown, never to a number.
UNVERSIONED_CAPTURE = 0


def capture_version(row: Any) -> int:
    """The capture version of one banked observation. Pure.

    :data:`UNVERSIONED_CAPTURE` for anything that does not carry a plain integer
    — a legacy row, a non-dict, a ``bool`` (which ``isinstance(x, int)`` would
    otherwise wave through as 1 and 0), a string ``"2"``. Every one of those is a
    row whose capture support is unproven, and unproven is unknown.
    """
    if not isinstance(row, dict):
        return UNVERSIONED_CAPTURE
    raw = row.get("gauge_capture_version")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    return UNVERSIONED_CAPTURE


def _required_disclosure_gauges() -> tuple[str, ...]:
    """Every gauge ``build_disclosure`` consumes, read off that module.

    Collected from its ``GAUGE_*`` constants rather than transcribed. The two
    CAL-P083 blind spots were both transcription omissions; a derivation cannot
    omit. Sorted so the tuple is stable across interpreter runs and therefore
    quotable in a report.
    """
    from app.utils import calibration_staged_disclosure as disclosure_mod

    names = {
        value
        for attr, value in vars(disclosure_mod).items()
        if attr.startswith("GAUGE_") and isinstance(value, str)
    }
    return tuple(sorted(names))


#: The gauges the DERIVED BOUND depends on. Missing any one of these makes a
#: captured row unreplayable, which is the failure this instrument exists to
#: prevent, so their absence is recorded on the observation by name.
REQUIRED_DISCLOSURE_GAUGES = _required_disclosure_gauges()

#: Gauges the bound does NOT depend on, kept because a human grading a descent
#: needs them beside it: the rebuild's rate and remaining distance, the unit
#: cost distribution that predicts the next promotion, and the carry guard's
#: predicate operands. This tuple is the sampler's own editorial choice and is
#: allowed to be hand-maintained — forgetting one costs a column in a report,
#: not the replayability of the row.
OPERATIONAL_GAUGES = (
    "staged:units_planned",
    "staged:units_done",
    "staged:units_completed_this_beat",
    "staged:beats_to_publish",
    "staged:unit_ms_mean",
    "staged:unit_ms_worst",
    # CAL-P1066 (#4314). The COST half of CAL-P1048's cost/progress split, and
    # the reason the 🔴 on :data:`UNIT_COST_REASON_PREFIX` exists: the tuple
    # above kept the timed mean, which the write site names as the wrong number
    # for costing a unit, and never gained the right one. These two are the pair
    # that makes the timed mean readable — the cost over units that FINISHED,
    # and the count of units that finished and lost their cursor write.
    #
    # Like ``staged:units_dropped`` below, these are outside the tuple's "one
    # forgotten name costs a column in a report" licence: their absence is not a
    # missing column but a reader silently costing a unit off a survivor mean.
    "staged:unit_ms_mean_completed",
    "staged:units_completion_not_banked",
    "staged:window_left_ms",
    "staged:cursor_resume",
    "staged:units_cancelled",
    # CAL-P1306 (#6599). The counterpart to ``staged:units_cancelled`` directly
    # above, and the only key that says a refinement was actually APPLIED rather
    # than merely considered: the writer records it inside the
    # ``outcome == SPLIT_APPLIED`` arm alone, so its presence is the policy
    # working and its absence — on a beat that cancelled — is the policy
    # declining. The per-slot half is covered by :data:`UNIT_SPLIT_PREFIX`; this
    # is a fixed name, so a prefix cannot reach it.
    "staged:units_split",
    # CAL-P1030 (#3454). The rebuild's most destructive event, and the one its
    # telemetry could not show. ``retain_planned_units``' CAL-P034 FAIL-CLOSED
    # arm discards EVERY banked unit — building bank AND serving bank — when any
    # one banked unit is not in the current plan ("Everything goes, and the walk
    # restarts"), and this stage is its only signal. Measured: the live
    # generation ``c1d6afbc16`` went 6 banked units → 0 between 03:16Z and 04:16Z
    # on 2026-09-06 with every ``staged:cursor_reason:*`` at 0, i.e. with no
    # recorded cause at all, and the one path that produces exactly that shape
    # was unobservable by construction.
    #
    # This entry is the one place the tuple's own "forgetting one costs a column
    # in a report" licence does not hold, and the comment stays so the next
    # editor does not prune it as a report column.
    "staged:units_dropped",
    # CAL-P1337 (#6868, #8050). The SIZE of the refinement ratchet, where
    # ``staged:units_split`` above is the EVENT of one being earned. The pair is
    # not redundant: a wipe earns no split and emits no event, so the only way to
    # see a ratchet vanish is a level that was 75 and is now 0.
    #
    # It has never been captured because it was never named here, and until
    # CAL-P1337 it was also written only when non-empty — so the reading that
    # says "the ratchet is gone" could not be produced by the writer OR retained
    # by this sampler. Measured 2026-09-22: the 12:36:50Z beat went 203 -> 128
    # planned units on a ``population_version_malformed`` invalidation, and
    # establishing that ~75 refinements had been lost took inferring the base
    # partition from ``len(chunks)`` off the ring, because no row carried it.
    #
    # Like ``staged:units_dropped`` directly above, this is outside the tuple's
    # "one forgotten name costs a column in a report" licence: its absence is a
    # reader unable to tell a build that is slow from one whose partition was
    # just reset under it. Deliberately NOT added to
    # :data:`REBUILD_PROGRESS_GAUGES` in the same change — that publishes a ring
    # column, and a name first captured today answers
    # ``capture_did_not_retain`` on every row already banked. That rung needs its
    # own capture floor beside :data:`DROP_AND_STOP_CAPTURE_VERSION` and the rows
    # to justify it.
    "staged:units_refined_slots",
)


# ---------------------------------------------------------------------------
# pure
# ---------------------------------------------------------------------------

def select_gauges(stages: Any) -> tuple[dict, list[str]]:
    """``(captured, missing_required)`` — the fixed gauge set out of one ledger.

    ``missing_required`` is RETURNED rather than logged, because a gauge that
    stopped being written is a finding about the producer and belongs on the
    banked row where a later reader will meet it. A sampler that silently
    captured 8 of 9 gauges and said nothing would hand its successor a row that
    replays to the wrong bound with no hint why.
    """
    if not isinstance(stages, dict):
        return {}, list(REQUIRED_DISCLOSURE_GAUGES)

    captured: dict = {}
    for name in REQUIRED_DISCLOSURE_GAUGES + OPERATIONAL_GAUGES:
        if name in stages:
            captured[name] = stages[name]

    # The pattern half. Never a fixed name, so never in the tuples above.
    for key, value in stages.items():
        if not isinstance(key, str):
            continue
        if key.startswith(CAPTURED_PREFIXES) or is_stop_key(key):
            captured[key] = value

    missing = [n for n in REQUIRED_DISCLOSURE_GAUGES if n not in captured]
    return captured, missing


#: The cursor actions ``_run_staged_futures`` can record. ``refuse`` is absent
#: on purpose: that arm returns BEFORE the ledger write, so a refused beat banks
#: no cursor key at all and must not be reported as one.
CURSOR_ACTIONS = ("fresh", "resume", "invalidate")

#: The suffix the reason keys carry, after :data:`CURSOR_PREFIX`.
_CURSOR_REASON_INFIX = "reason:"


def cursor_decision(gauges: Any) -> dict:
    """``{"action": ..., "reason": ...}`` read off one banked gauge map. Pure.

    Both values are ``None`` when the row carries no cursor key — which is a
    REAL state, not a gap: the beat either refused (returning before the write)
    or died before reaching it. Reporting that as ``"resume"``, or as an empty
    string, would be the CAL-P028 collapse again, so the caller is handed the
    absence and must say something honest about it.

    Rows banked BEFORE CAL-P1002 carry at most ``staged:cursor_resume``, because
    that one name was the only cursor key the sampler kept. So on historical
    rows a ``None`` action means "not a resume" and nothing finer — which is
    exactly the ambiguity this function exists to stop creating going forward,
    and the reason it must never guess.
    """
    if not isinstance(gauges, dict):
        return {"action": None, "reason": None}
    action = None
    reason = None
    for key in gauges:
        if not isinstance(key, str) or not key.startswith(CURSOR_PREFIX):
            continue
        suffix = key[len(CURSOR_PREFIX):]
        if suffix.startswith(_CURSOR_REASON_INFIX):
            reason = suffix[len(_CURSOR_REASON_INFIX):] or None
        elif suffix in CURSOR_ACTIONS:
            action = suffix
    return {"action": action, "reason": reason}


def stop_reasons(gauges: Any) -> list[str]:
    """Every stop reason the beat recorded, as ``<stem>:<reason>``. Pure, sorted.

    CAL-P1030 (#3454). ``[]`` means the beat recorded no stop reason — it ran to
    the end of its work, or it died before it could say anything, which the
    ``terminal`` field beside this one distinguishes. It never means "stopped for
    an unknown reason", because the producer writes one of these on every path
    that gives up early.

    The VALUE of a stop stage is always ``0``; presence is the flag. So this
    returns names, not a map — reporting the zeros would invite a reader to treat
    the most important field on the row as "nothing happened".
    """
    if not isinstance(gauges, dict):
        return []
    # The ``staged:`` namespace is stripped and the rest kept verbatim, including
    # a stem whose reason half is empty: that is still a stop, and dropping it
    # would let a malformed key read as "did not stop".
    return sorted(
        {key[len(STAGED_PREFIX):] for key in gauges if is_stop_key(key)}
    )


def bank_drop(gauges: Any) -> dict:
    """``{"units_dropped": int|None, "measured": bool}`` off one banked row. Pure.

    CAL-P1030 (#3454), and the shape is gotcha #53 in miniature: the producer
    writes ``staged:units_dropped`` **only inside** ``if dropped:``, so absence
    carries two different facts and this function's job is to refuse to merge
    them.

    The disambiguating second signal is already on the row.
    ``record_stage(f"staged:cursor_{action}")`` fires unconditionally three lines
    ABOVE the ``retain_planned_units`` call that can drop, so:

    * a cursor action present and no drop key ⇒ the drop path ran and dropped
      **zero** — ``{"units_dropped": 0, "measured": True}``;
    * no cursor action ⇒ the beat refused its lease or died before reaching the
      drop path, and how many units it would have dropped is **unknown** —
      ``{"units_dropped": None, "measured": False}``. Reporting that as ``0``
      would be the CAL-P028 collapse ("nothing dropped" vs "we never looked")
      arriving through the one field added to end it.

    ⚠️ THIS FUNCTION IS ONLY SOUND OVER A GAUGE MAP CAPTURED AT
    :data:`DROP_AND_STOP_CAPTURE_VERSION` OR LATER. Its whole inference is "the
    key is absent, therefore the writer did not write it" — and on a row banked
    by an older sampler the key is absent because the SAMPLER dropped it, so this
    returns a confident, wrong zero. Never call it on a raw ring row; call
    :func:`row_stop_and_drop`, which checks the version first. CERT-2051.
    """
    if not isinstance(gauges, dict):
        return {"units_dropped": None, "measured": False}
    raw = gauges.get("staged:units_dropped")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return {"units_dropped": raw, "measured": True}
    if cursor_decision(gauges)["action"] is None:
        return {"units_dropped": None, "measured": False}
    return {"units_dropped": 0, "measured": True}


def row_stop_and_drop(row: Any) -> dict:
    """Why one banked beat stopped and what it cost, gated on capture. Pure.

    ``{"capture_version": int, "stop_reasons": list[str]|None,
    "stop_reasons_measured": bool, "units_dropped": int|None,
    "units_dropped_measured": bool}``.

    THE ONLY PLACE THE VERSION GATE LIVES, so a second reader cannot re-open
    CERT-2051's hole by calling the pure readers directly. Two arms:

    * **Below** :data:`DROP_AND_STOP_CAPTURE_VERSION` — the sampler that banked
      this row discarded the drop and stop keys, so the row cannot speak to
      either question and says so: ``None`` / ``False`` on both. Not ``0``, and
      not ``[]``. **A null and an empty list must not share a value domain**:
      ``[]`` is :func:`stop_reasons`' own word for "recorded no stop reason",
      which is a measurement, and serving it for a row that was never able to
      record one is the false statement this repair exists to remove.
    * **At or above it** — the row's own banked fields, which
      :func:`build_observation` derived from a capture that DID retain the keys.
      A same-version row missing them falls back to re-deriving from its gauge
      map, which is sound at that version and keeps the row replayable.
    """
    version = capture_version(row)
    if version < DROP_AND_STOP_CAPTURE_VERSION:
        return {
            "capture_version": version,
            "stop_reasons": None,
            "stop_reasons_measured": False,
            "units_dropped": None,
            "units_dropped_measured": False,
        }

    banked_stops = row.get("stop_reasons")
    stops = (
        [s for s in banked_stops if isinstance(s, str)]
        if isinstance(banked_stops, list)
        else stop_reasons(row.get("gauges"))
    )

    # ``units_dropped`` is legitimately ``None`` on a versioned row (the beat
    # refused before reaching the drop path), so presence of the KEY is the test,
    # paired with a well-typed measured flag — a row carrying one without the
    # other is malformed and is re-derived rather than half-trusted.
    if "units_dropped" in row and isinstance(row.get("units_dropped_measured"), bool):
        dropped = row["units_dropped"]
        measured = row["units_dropped_measured"]
    else:
        drop = bank_drop(row.get("gauges"))
        dropped = drop["units_dropped"]
        measured = drop["measured"]

    return {
        "capture_version": version,
        "stop_reasons": stops,
        "stop_reasons_measured": True,
        "units_dropped": dropped,
        "units_dropped_measured": measured,
    }


#: The BUILDER's own progress, field name -> the gauge it is read from.
#:
#: Every one of these describes the bank being BUILT, never the census being
#: SERVED, and that distinction is the whole reason this map exists separately
#: from :func:`~app.utils.calibration_staged_disclosure.build_disclosure`'s
#: output. In that function ``units_banked`` means the served census when a
#: served census exists and the builder's count when it does not — two meanings
#: on one name, which is correct there (it answers "how old is the curve?") and
#: unusable here (this ring answers "did the rebuild move this hour?").
#:
#: Names carry the ``rebuild_`` prefix for that reason, matching the prefix
#: ``build_disclosure`` already uses for exactly these two figures on a serving
#: bank. Nothing here is ever published under a bare ``units_*`` name.
#:
#: 🔴 ``rebuild_units_this_beat`` READS FROM THE COMPLETED COUNT, NOT THE RAN
#: COUNT, AND IT USED TO BE THE OTHER WAY ROUND (CAL-P1047, #3803). A unit that
#: is handed the rest of the window, runs to its statement bound and is cancelled
#: RAN — ``staged:units_this_beat`` counts it — and banked nothing. So the ring
#: published ``rebuild_units_this_beat: 6`` for the 04:37Z beat of 2026-09-07,
#: whose ``rebuild_units_banked`` advanced 13 → 18. Five. On the two beats
#: measured that night the cancelled unit took 70.3% and 72.5% of the hour, so
#: the over-count is not a rounding of the truth — it reports the beat's single
#: most expensive failure as its largest success, in the one instrument an
#: operator reads to decide whether the rebuild is moving.
#:
#: The mixed number is not deleted, it is NAMED: ``rebuild_units_ran_this_beat``
#: keeps it, and :func:`row_rebuild_progress` derives
#: ``rebuild_units_ran_not_banked_this_beat`` so the gap is stated on the row
#: rather than left to a reader to subtract. Three facts, three names — the
#: separation :func:`bank_drop` draws for ``units_dropped`` and
#: :func:`row_stop_and_drop` for the stop reasons, applied to the one figure that
#: reads as progress.
#:
#: 🔴 THE GAP IS DERIVED, AND ``staged:units_cancelled`` IS DELIBERATELY NOT IN
#: THIS MAP. It is a ``record_stage`` COUNTER (``precompute_calibration.py``,
#: the cancel arm), so a beat that cancelled nothing never writes the key at all
#: — and ``rebuild_progress_measured`` is ``not absent``, one flag over every
#: field. Mapping the counter here would therefore null the whole progress block
#: on every CLEAN beat, which is CAL-P1039's defect exactly ("eight of the nine
#: required gauges present; the ninth nulled all eight") rebuilt one layer up by
#: the repair for its sibling. The two operands of the subtraction are both
#: written on the path that always runs, whatever the terminal
#: (``calibration_main_build.py``, ``_record_rate_gauges``), so the derived gap
#: is measured on every beat including the clean ones, where it is a real 0
#: rather than an unknown.
#:
#: CAL-P067 kept ``staged:units_this_beat`` mixed for compatibility — "the
#: operator-facing gauges above keep the values CAL-P066 published, so nothing
#: that reads them moves" — which was right for the GAUGE. Its consequence was
#: that the ring, which is what an operator actually reads, only ever carried the
#: mixed one; this fixes the ring and leaves the gauge alone.
#: 🔴 CAL-P1334 (#6868): ``rebuild_units_planned`` IS THE DENOMINATOR, AND THE
#: RING PUBLISHED A NUMERATOR WITHOUT ONE FOR ITS WHOLE LIFE. ``units_banked:
#: 107`` is not progress — it is progress only against the plan, and the plan
#: GROWS: CAL-P1301 cuts a slot that cancelled into children, so production went
#: 128 -> 202 planned units in the week the accuracy page sat at one snapshot.
#: Measured off the live ring on 2026-09-22, the two numbers move in opposite
#: directions: over the 41 hours to 09:36Z banked climbed 31 -> 107 while planned
#: climbed 147 -> 202, so the REMAINING distance closed 116 -> 95 — a sixth of
#: what the numerator alone reports. Every ETA posted on #6868 was therefore
#: hand-sourced from ``full=true``'s ~200 KB raw gauge map by someone who knew
#: the key's name, and one of them had to be retracted. The figure was in the row
#: the whole time; nothing published it.
#:
#: WHY THIS ONE IS ADMITTED WHERE ``staged:units_cancelled`` IS REFUSED (the 🔴
#: above), which is the question to ask of any new name here. The refusal is not
#: about counters, it is about a key whose absence is the COMMON case: a beat
#: that cancelled nothing never writes ``staged:units_cancelled``, so mapping it
#: would flip ``rebuild_progress_measured`` false on every clean beat.
#: ``staged:units_planned`` is written by ``_record_convergence_projection``
#: BEFORE its ``ran_this_beat`` return, on the pass that always runs — the
#: publish pass, or the rebuild pass that shares its ledger (#6599's
#: ``rebuild_only=True`` call) — so a beat that banked nothing, ran nothing, or
#: deferred its rebuild still writes it. Measured rather than argued: **168 of
#: the 168 rows the live ring held on 2026-09-22 carry it**, across capture
#: versions 3 and 4 and every terminal in the ring, and **zero** rows carry
#: ``staged:units_banked`` without it.
#:
#: 🪤 NOT ``staged:units_planned_total``, which is the name the write site's own
#: comment advertises and the obvious thing to reach for. It is a real gauge and
#: it is the one ``_planned_unit_total`` reads, but :func:`select_gauges` has
#: never captured it: **0 of 168 rows** carry it, so mapping it here would answer
#: ``capture_did_not_retain`` on every row in the ring and publish nothing until
#: a new sampler had run for a week. The captured name is the one that can be
#: read today, and reading the ring's HISTORY is the point.
REBUILD_PROGRESS_GAUGES: dict[str, str] = {
    "rebuild_units_banked": "staged:units_banked",
    "rebuild_units_planned": "staged:units_planned",
    "rebuild_units_this_beat": "staged:units_completed_this_beat",
    "rebuild_units_ran_this_beat": "staged:units_this_beat",
    "rebuild_units_drifted": "staged:units_drifted",
    "rebuild_units_drift_checkable": "staged:units_drift_checkable",
    "rebuild_units_drift_uncheckable": "staged:units_drift_uncheckable",
}

#: Progress gauges whose absence is a fact about the BEAT on EVERY banked row,
#: including an unversioned one — so the ``looked_for`` test in
#: :func:`row_rebuild_progress` must not attribute them to the sampler.
#:
#: That test reads ``gauges_missing_required``, which lists only
#: :data:`REQUIRED_DISCLOSURE_GAUGES`. The gauge added above lives in
#: :data:`OPERATIONAL_GAUGES` instead, so without this set it would answer
#: ``capture_did_not_retain`` on a row where the sampler looked and the beat had
#: written nothing — the exact collapse of the two facts that
#: :data:`GAUGE_CAPTURE_VERSION` exists to prevent, arriving through the fix for
#: a different symptom.
#:
#: No version floor, and that is MEASURED rather than assumed: ``git log -S`` on
#: the name returns exactly one commit, ``64c7b761`` (CAL-P084), the commit that
#: created this module. :func:`select_gauges` has retained it for every row the
#: ring can hold, so there is no sampler old enough to be the reason it is
#: missing. A gauge that starts being captured LATER needs its own floor constant
#: beside :data:`DROP_AND_STOP_CAPTURE_VERSION` and does not belong here — the
#: guard test asserts membership against the capture tuples so the set cannot
#: quietly grow past what is captured.
#:
#: CAL-P1334 (#6868) takes the same route for ``staged:units_planned``, and paid
#: the same standard twice over. Source: it has been the FIRST entry of
#: :data:`OPERATIONAL_GAUGES` since before the oldest row the ring can hold —
#: ``git show`` of this module at ``263a5eccd`` (2026-09-14, the last commit
#: before that row) carries it. Rows: 168 of the 168 the live ring held on
#: 2026-09-22 carry it, spanning capture versions 3 and 4. So no row this reader
#: can meet is old enough for its absence to be about the sampler, which is
#: exactly what this set asserts and the only thing it asserts.
ALWAYS_CAPTURED_PROGRESS_GAUGES = frozenset(
    {"staged:units_completed_this_beat", "staged:units_planned"}
)

#: The units a beat RAN and did not bank, and the two gauges it is derived from.
#:
#: Not a gauge of its own: see the 🔴 note on :data:`REBUILD_PROGRESS_GAUGES` for
#: why the ``staged:units_cancelled`` counter cannot be published directly. Both
#: operands are unconditional, so this is measured on every beat that reached the
#: rate-gauge site — including a clean one, where it is a measured ``0`` and not
#: an unknown.
GAP_FIELD = "rebuild_units_ran_not_banked_this_beat"
GAP_OPERANDS = ("rebuild_units_ran_this_beat", "rebuild_units_this_beat")

#: Every field :func:`row_rebuild_progress` publishes a value and a ``_measured``
#: flag for — the gauge-backed ones and the derived gap. DERIVED, because a
#: reader that iterates the published block (the route does, and so does every
#: test of the "never rendered as 0" invariant) must not carry a transcription
#: that a new field can fall out of silently.
REBUILD_PROGRESS_FIELDS: tuple[str, ...] = tuple(REBUILD_PROGRESS_GAUGES) + (GAP_FIELD,)

#: Why a rebuild-progress field is absent. Two facts, never merged — the same
#: separation :func:`bank_drop` draws for ``units_dropped``.
PROGRESS_ABSENT_BEAT = "beat_did_not_record"
PROGRESS_ABSENT_CAPTURE = "capture_did_not_retain"


def row_rebuild_progress(row: Any) -> dict:
    """How far the REBUILD had got at one banked beat, off the row's own gauges.

    CAL-P1039 (#3536). ``{<field>: int|None, <field>_measured: bool, ...,
    "rebuild_progress_measured": bool, "rebuild_progress_absent": {field: why}}``
    for every field in :data:`REBUILD_PROGRESS_GAUGES`. Pure.

    **The defect this repairs, measured before it was written.** The ring
    published the rebuild's progress out of ``row["disclosure"]``, and
    ``build_disclosure`` is a SERVING-bank instrument: it returns
    ``unmeasured("served_at_absent")`` — a two-key dict, and nothing else —
    whenever a bank is serving but has never been stamped. (#5043 later split
    that reason in two: those rows' banks were *empty*, not unstamped, and now
    draw ``served_bank_empty``. The refusal is unchanged, so this repair is
    still load-bearing — only the name in the paragraph below moved.) On
    2026-09-06 that was
    **124 of the 168 rows in the ring, every row since 2026-09-05T07:19Z**, so
    ``units_banked``, ``units_drifted`` and ``units_drift_unknown`` answered
    ``null`` for thirty-six hours *while the very same rows carried*
    ``staged:units_banked = 5``, ``staged:units_drifted = 2`` and
    ``staged:units_drift_checkable = 4`` **in their raw gauge map**. Eight of the
    nine required gauges were present; a ninth belonging to a phase those beats
    never reached nulled all eight.

    That is not a disclosure bug — refusing to date a census it cannot date is
    precisely what that function is for, and it is on the serving path for
    ``/api/calibration``. It is a **reuse** bug, and the general shape is worth
    the sentence: *a helper written to REFUSE is the wrong reader for a question
    that is not asking it to certify anything.* The ring is not publishing a
    curve; it is recording what a beat did.

    **What it costs, plainly.** ``calibration:main:phase_ledger`` holds one row
    and every beat overwrites it, which is the entire reason this ring exists.
    While the ring recorded nulls, the only surviving record of an hour's
    progress was a session that happened to be watching the clock — all five
    completed unit costs in ``MEASURED_COMPLETIONS`` were caught that way, and
    none of them could have been recovered afterwards.

    **Absence stays two facts, never one** (gotcha #53, and :func:`bank_drop`'s
    shape). A gauge listed in the row's own ``gauges_missing_required`` is one
    the sampler LOOKED FOR and the beat did not write — a fact about the beat. A
    gauge absent from both places is one this row's capture may never have
    retained — a fact about the sampler. Both answer ``None`` with ``measured``
    false, and both name which they are, because "the rebuild banked nothing" and
    "nobody recorded what the rebuild banked" are the collapse this whole module
    exists to refuse.

    No capture-version gate, deliberately, and the row is what makes that safe —
    by two routes now, because CAL-P1047 added a gauge that takes the second and
    CAL-P1334 added the denominator beside it. Five of the seven gauges are in
    :data:`REQUIRED_DISCLOSURE_GAUGES`, so a capture that
    dropped one records it in ``gauges_missing_required`` at the time and this
    reads that list rather than assuming a floor — CERT-2051's lesson applied
    without inheriting its constant. The other two are in
    :data:`ALWAYS_CAPTURED_PROGRESS_GAUGES`, retained by every version of
    :func:`select_gauges` there has ever been, so no row in the ring is old
    enough for their absence to be about the sampler. A gauge that satisfies
    NEITHER route would need a version floor of its own; the guard test refuses
    one that has neither.

    The counts above are prose and prose drifts, so they are not the guard:
    ``test_every_gauge_it_reads_is_licensed_by_one_of_the_two_routes`` derives
    the split from the two sets themselves and fails on a name with neither.
    """
    row = row if isinstance(row, dict) else {}
    gauges = row.get("gauges")
    gauges = gauges if isinstance(gauges, dict) else {}
    #: Did this row capture anything at all? The licence below turns on it.
    has_capture = bool(gauges)
    looked_for = {
        name
        for name in (row.get("gauges_missing_required") or [])
        if isinstance(name, str)
    }

    out: dict = {}
    absent: dict = {}
    for field, gauge in REBUILD_PROGRESS_GAUGES.items():
        raw = gauges.get(gauge)
        if isinstance(raw, int) and not isinstance(raw, bool):
            out[field] = raw
            out[f"{field}_measured"] = True
            continue
        out[field] = None
        out[f"{field}_measured"] = False
        # The always-captured licence is a claim about what THIS ROW's capture
        # retained, so it may only be applied to a row that has a capture. On a
        # row with no gauge map at all — a non-dict, a legacy row, a beat that
        # died before the ledger write — "the beat did not record it" is a
        # statement nobody is in a position to make, and the honest answer is the
        # one this reader already gave: unknown, attributed to the capture.
        licensed = gauge in looked_for or (
            has_capture and gauge in ALWAYS_CAPTURED_PROGRESS_GAUGES
        )
        absent[field] = PROGRESS_ABSENT_BEAT if licensed else PROGRESS_ABSENT_CAPTURE

    # CAL-P1047 (#3803). The gap between what the beat attempted and what it
    # banked, derived rather than read — and derived HERE, after the loop, so it
    # inherits the absence discipline of its operands instead of inventing one.
    # It is measured exactly when both are; a subtraction with an unknown side is
    # an unknown, never the other side's value.
    ran, banked = (out.get(name) for name in GAP_OPERANDS)
    if isinstance(ran, int) and isinstance(banked, int):
        out[GAP_FIELD] = max(0, ran - banked)
        out[f"{GAP_FIELD}_measured"] = True
    else:
        out[GAP_FIELD] = None
        out[f"{GAP_FIELD}_measured"] = False
        # Named against the operand that failed, so a reader is pointed at the
        # gauge that is actually missing rather than at the derived field, which
        # no beat ever writes and which they would go looking for in vain.
        missing = [n for n in GAP_OPERANDS if not isinstance(out.get(n), int)]
        absent[GAP_FIELD] = absent.get(missing[0], PROGRESS_ABSENT_BEAT)

    # Reads the GAUGE-backed fields only. The derived gap cannot be the reason
    # this flag goes false without one of its operands already having made it
    # false, and letting it vote twice would report one absence as two.
    out["rebuild_progress_measured"] = not absent
    out["rebuild_progress_absent"] = absent
    return out


def _parse_stamp(value):
    """A UTC ``datetime`` from whatever the row carried, or ``None``."""
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        stamp = value
    else:
        text = str(value).strip().replace("Z", "+00:00")
        try:
            stamp = datetime.datetime.fromisoformat(text)
        except ValueError:
            return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=datetime.timezone.utc)
    return stamp.astimezone(datetime.timezone.utc)


def build_observation(
    *,
    generation: Any,
    generated_at: Any,
    complete: Any,
    payload: Any,
) -> dict:
    """One beat, reduced to a replayable observation. Pure.

    The derived bound is computed **through the production pair**
    (``build_disclosure`` then ``tolerance_pp``) and stored beside the raw
    gauges, not instead of them. Both, on purpose:

    * the raw gauges make the row **replayable** against a future version of the
      disclosure logic, which is what makes this an instrument rather than a log
      of one release's opinion;
    * the derived bound makes the row **readable** without importing anything,
      which is what makes a descent quotable from a curl.

    ``now`` is pinned to the beat's OWN ``generated_at``, never the wall clock
    (gotcha #44 — this program's most-repeated self-inflicted wound). A stored
    observation whose ``staged_age_s`` depended on when the sampler happened to
    run would be a different number every time it was re-derived.
    """
    from app.utils.calibration_published_twin import tolerance_pp
    from app.utils.calibration_staged_disclosure import build_disclosure

    payload = payload if isinstance(payload, dict) else {}
    stages = payload.get("stages")
    captured, missing = select_gauges(stages)
    drop = bank_drop(captured)
    stamp = _parse_stamp(generated_at)

    # 🔴 THE WALL CLOCK GETS IN HERE IF YOU LET IT, AND THIS SUITE CAUGHT IT.
    #
    # ``build_disclosure`` does ``reference = now or datetime.now(timezone.utc)``.
    # For a SERVING bank it derives its own ``staged_dt`` from
    # ``staged:served_at`` and ignores ``staged_generated_at`` entirely — so a
    # beat whose ledger stamp is unparseable still produces a MEASURED
    # disclosure, and passing ``now=None`` there dates it against whenever the
    # sampler happened to run. The row would then be a different row every time
    # it was re-derived, which is gotcha #44 arriving through the one input that
    # looked safe because it is usually not None.
    #
    # So the reference falls back to the SERVED instant, never to the clock, and
    # when the beat's own stamp is unreadable the age is nulled outright. The
    # BOUND survives that — ``tolerance_pp`` reads units, not ages — so the
    # observation stays quotable for the thing it exists to record while
    # refusing to state an age it cannot know.
    reference = stamp
    if reference is None:
        served_epoch = captured.get("staged:served_at")
        if isinstance(served_epoch, int) and not isinstance(served_epoch, bool):
            reference = datetime.datetime.fromtimestamp(
                served_epoch, tz=datetime.timezone.utc
            )

    disclosure = build_disclosure(
        ledger_stages=captured,
        staged_generated_at=stamp,
        now=reference if reference is not None else _EPOCH,
    )
    if stamp is None and isinstance(disclosure, dict) and disclosure.get("measured"):
        disclosure = dict(disclosure)
        disclosure["staged_age_s"] = None
    bound = tolerance_pp(disclosure)

    return {
        "generation": int(generation) if generation is not None else None,
        "generated_at": stamp.isoformat() if stamp is not None else None,
        # Named, so a reader meeting a row with no ``staged_age_s`` knows it was
        # WITHHELD rather than absent from the producer.
        "beat_stamp_unparseable": stamp is None,
        "envelope_complete": bool(complete),
        # -- the beat's own verdict fields, straight off the ledger -----------
        "terminal": payload.get("terminal"),
        "carried": payload.get("carried"),
        "outcome": payload.get("outcome"),
        "elapsed_ms": payload.get("elapsed_ms"),
        "input_fingerprint": payload.get("input_fingerprint"),
        # The carry-withhold announces itself here and NOWHERE else — not in
        # ``phases[].checkpoint_write``, which collapses to two values and can
        # never carry a refusal reason (CAL-P083 made that mistake first).
        "banked": payload.get("banked"),
        # -- the fixed gauge set, verbatim ------------------------------------
        "gauges": captured,
        "gauges_missing_required": missing,
        # -- CAL-P1030 (#3454): why the beat stopped, and what it cost ---------
        # Derived here as well as capturable from ``gauges`` for the CAL-P1002
        # reason: the question "did a finished bank get thrown away, and why did
        # this beat end with 19 minutes unused" is the one a reader arrives with,
        # and making them substring-search a 30-key map to reach it is how it
        # went unasked for two nights. ``[]`` is "recorded no stop reason", never
        # "stopped for an unknown reason" — see :func:`stop_reasons`.
        "stop_reasons": stop_reasons(captured),
        "units_dropped": drop["units_dropped"],
        "units_dropped_measured": drop["measured"],
        # What THIS row's capture was able to retain (CERT-2051). Stamped on the
        # row rather than on the ring because the ring spans seven days and
        # therefore every deploy that edits ``select_gauges``: the versions are
        # mixed inside one artifact, and only the row knows which one it is. Any
        # reader of the three fields above must go through
        # :func:`row_stop_and_drop`, which reads this first.
        "gauge_capture_version": GAUGE_CAPTURE_VERSION,
        # -- derived, through production ---------------------------------------
        "disclosure": disclosure,
        "tolerance_pp": bound,
        "measured": disclosure.get("measured") is True,
    }


def merge_history(existing: Any, observation: dict, *, limit: int = HISTORY_LIMIT) -> dict:
    """``(history)`` with ``observation`` folded in. Pure, keyed on generation.

    Returns ``{"observations": [...], "appended": bool, "replaced": bool}``.

    Keyed on ``generation``, not on position, for the reason
    ``sample_calibration_beats`` learned the hard way: a generation seen twice is
    ONE beat read twice, and counting it as two produced CAL-P081's ``[13, 13]``.

    A re-read of a generation already held **replaces** it only when the stored
    copy is unmeasured and the new one is measured — a beat whose ledger row was
    incomplete at :45 and complete at :05 should improve, never regress. The
    reverse is refused: history does not get worse because a later read was
    poorer.
    """
    rows: list[dict] = []
    if isinstance(existing, dict):
        raw = existing.get("observations")
        if isinstance(raw, list):
            rows = [r for r in raw if isinstance(r, dict)]

    gen = observation.get("generation")
    appended = False
    replaced = False

    if gen is None:
        # No key means no dedup and no ordering — it would corrupt the ring
        # rather than extend it. Refused loudly by the caller's terminal.
        return {"observations": rows, "appended": False, "replaced": False}

    index = {r.get("generation"): i for i, r in enumerate(rows) if r.get("generation") is not None}
    if gen in index:
        prior = rows[index[gen]]
        if observation.get("measured") and not prior.get("measured"):
            rows[index[gen]] = observation
            replaced = True
    else:
        rows.append(observation)
        appended = True

    rows.sort(key=lambda r: (r.get("generation") is None, r.get("generation")))
    if len(rows) > limit:
        rows = rows[-limit:]

    return {"observations": rows, "appended": appended, "replaced": replaced}


def summarise(history: dict) -> dict:
    """The few numbers a reader wants before scrolling 168 rows. Pure.

    ``bound_min_pp`` is over the retained window and is reported WITH the
    generation it came from, because CAL-P083's whole finding was that quoting
    the trough alone is the #2007 defect wearing celebration clothes: the bound
    reached 0.5 pp for exactly one beat in sixteen, and a minimum with no
    denominator says the opposite of what happened.
    """
    rows = [r for r in (history.get("observations") or []) if isinstance(r, dict)]
    bounds = [
        (r.get("tolerance_pp"), r.get("generation"))
        for r in rows
        if isinstance(r.get("tolerance_pp"), (int, float))
    ]
    floor_rows = [g for b, g in bounds if b is not None and b <= 1.0]
    return {
        "observations": len(rows),
        "oldest_generation": rows[0].get("generation") if rows else None,
        "newest_generation": rows[-1].get("generation") if rows else None,
        "newest_generated_at": rows[-1].get("generated_at") if rows else None,
        "bound_readable": len(bounds),
        "bound_min_pp": min((b for b, _ in bounds), default=None),
        "bound_min_generation": min(bounds, default=(None, None))[1] if bounds else None,
        "bound_max_pp": max((b for b, _ in bounds), default=None),
        "bound_latest_pp": rows[-1].get("tolerance_pp") if rows else None,
        # How many of the retained beats were at the tight floor. This is the
        # denominator the trough needs beside it.
        "beats_at_floor": len(floor_rows),
        "beats_at_floor_generations": floor_rows[-5:],
    }


#: This run attempted no write because the ring already held the beat. Local to
#: the sampler — it is set by the ``else`` branch below, never by the writer —
#: and it is the job done, not a skip: the beat was already banked by an earlier
#: sample in the same hour.
WRITE_NOOP = "unchanged"

#: Every write status that means the ring holds this beat when the run ends.
#:
#: DERIVED from the writer's own contract, never restated (#3782). It used to
#: read ``("stored", "unchanged")``, and ``"stored"`` is a status
#: ``publish_snapshot_standalone`` has never returned — its contract is
#: ``ok`` / ``superseded`` / ``error`` plus ``occupied`` / ``cas-miss``. So the
#: only string in the accept set that could ever match was the sampler's OWN
#: no-op sentinel, and the classification was exactly inverted: a run that read
#: the ledger, keyed the row and banked a new beat got ``ok``, missed the set,
#: and was recorded ``failed`` with reason ``history_write_failed: ok``, while
#: the runs that banked nothing passed. Measured on production 2026-09-07:
#: ``appended: true``, ``history_write: "ok"``, ``terminal: "failed"``.
#:
#: That also silently undid CAL-P1042 (#3733): ``self_ok`` is computed from this
#: set, and ``clears_failure_streak`` needs ``partial`` AND ``self_ok`` — so an
#: appending run took the failure path instead and the streak it had just
#: cleared climbed straight back to ``critical``. The #3733 fix only appeared to
#: hold because the producer had stopped and the sampler was idling on the no-op.
_WRITE_OK = frozenset(PUBLISH_STATUS_DURABLE | {WRITE_NOOP})

#: The observed beat did not write every gauge the derived bound depends on, so
#: the banked row is not replayable. A fact about the PRODUCER.
PRODUCER_GAUGES_ABSENT = "gauges_absent"

#: No beat has landed in longer than :data:`LEDGER_STALE_AFTER_S`. A fact about
#: the PRODUCER.
PRODUCER_LEDGER_STALE = "ledger_stale"


def sampler_did_its_job(
    *, observation: Optional[dict], write_status: Optional[str]
) -> bool:
    """Did THIS RUN do the sampler's own work? Pure.

    Read the ledger, key the row by its generation, put the ring on disk. That
    is the whole of it, and it is deliberately silent about what the row SAID —
    a sampler that faithfully banks a beat which stopped has done its job
    perfectly, and CAL-P1042 exists because saying otherwise spent the signal.
    """
    if observation is None or observation.get("generation") is None:
        return False
    return write_status in _WRITE_OK


def producer_condition(
    *, observation: Optional[dict], ledger_age_s: Optional[float]
) -> dict:
    """What condition is the OBSERVED BEAT in? Pure. Never about the sampler.

    ``measured`` is the gotcha #53 half and is load-bearing: when the ledger
    could not be read, the producer's condition is **unknown**, which is not the
    same value as "healthy". An empty ``conditions`` list under
    ``measured: false`` would read as an all-clear the sampler never earned.
    """
    condition: dict[str, Any] = {
        "measured": observation is not None,
        "conditions": [],
        "gauges_absent": None,
        "ledger_age_s": None if ledger_age_s is None else round(ledger_age_s),
        "ledger_stale_after_s": LEDGER_STALE_AFTER_S,
        "beat_terminal": None,
        "reason": None,
    }
    if observation is None:
        return condition

    condition["beat_terminal"] = observation.get("terminal")
    absent = list(observation.get("gauges_missing_required") or [])
    condition["gauges_absent"] = absent

    parts: list[str] = []
    if absent:
        condition["conditions"].append(PRODUCER_GAUGES_ABSENT)
        parts.append(f"{PRODUCER_GAUGES_ABSENT}: the beat did not write " + ",".join(absent))
    if ledger_age_s is not None and ledger_age_s > LEDGER_STALE_AFTER_S:
        condition["conditions"].append(PRODUCER_LEDGER_STALE)
        parts.append(
            f"{PRODUCER_LEDGER_STALE}: newest beat is {int(ledger_age_s)}s old, "
            f"bound is {LEDGER_STALE_AFTER_S}s"
        )
    # Every condition, not the first one — the two have different owners and a
    # reader who is told only about the gauge cannot see that the beat has also
    # stopped landing.
    condition["reason"] = "; ".join(parts) or None
    return condition


def decide_terminal(
    *,
    read_status: str,
    observation: Optional[dict],
    write_status: Optional[str],
    ledger_age_s: Optional[float],
) -> tuple[str, Optional[str]]:
    """``(terminal, reason)``. Pure, so every branch is reachable from a test.

    Two questions, asked in this order and **never merged** (CAL-P1042, #3733):

    1. **Did the sampler do its job?** Ledger read, row keyed, ring written. Only
       this can be ``failed``, because only this is about US and fixable here.
    2. **What condition is the producer in?** Gauges absent, no beat landing.
       Real, and it must not read GREEN — so it is ``partial``, the terminal this
       module already had for exactly "the sampler worked and the producer did
       not", and it is carried by name in :func:`producer_condition` beside it.

    Why the split, measured
    -----------------------
    Both facts used to come out as ``failed``. On 2026-09-06 the sampler had
    ``consecutive_failures: 78`` and ``health: critical`` **while working
    perfectly** — banking the 22:38:15Z beat in 0.3s — because one gauge,
    ``staged:served_at``, had been absent from the beat since 2026-09-05T07:19Z.
    Seventy-eight reds, none of them about the sampler. The next one that IS
    about the sampler arrives as the seventy-ninth identical red and nobody
    looks; that is the crying-wolf failure ``task_verdict``'s own header names.

    ``partial`` is the right home rather than a downgrade to GREEN because it is
    in ``task_verdict.NOT_GREEN`` — so the producer signal this module's
    docstring bought is kept in full and only its escalation is dropped. The
    docstring's requirement was "must not read GREEN"; it never said "must read
    FAILED", and the over-delivery is what burned the signal.

    ⚠️ The terminal alone does NOT deliver the ship, and CERT-2153's BLOCK is why
    this paragraph exists. ``record_task_incomplete`` FREEZES
    ``consecutive_failures`` rather than clearing it, and ``get_task_metrics``
    reads the streak band BEFORE the last-verdict band — so the 78 already
    banked would have held ``health: critical`` forever, with every partial
    refreshing the hash TTL so it could not even age out. The run artifact
    therefore also carries ``self_ok``
    (:data:`~app.utils.task_verdict.SELF_OK_FIELD`), the opt-in field by which a
    task states its own machinery finished; that is what actually clears the
    stale streak, and the terminal alone would have been a fix that changed the
    word and not the number.

    Order still matters within question 1: a stale ledger under a failed write
    is a failed run, because the write failure is about US and is fixable here.
    """
    if observation is None:
        return "failed", f"ledger_unreadable: {read_status}"
    if observation.get("generation") is None:
        return "failed", "ledger_row_has_no_generation"
    if write_status not in _WRITE_OK:
        return "failed", f"history_write_failed: {write_status}"

    condition = producer_condition(observation=observation, ledger_age_s=ledger_age_s)
    if condition["conditions"]:
        return "partial", condition["reason"]
    return "complete", None


# ---------------------------------------------------------------------------
# io
# ---------------------------------------------------------------------------

async def _read_ledger() -> tuple[Optional[dict], str]:
    """The current phase-ledger row, or ``(None, status)``. Never raises.

    An **incomplete** envelope is mined here rather than refused, and that is a
    deliberate reversal of the servability rule. ``read_snapshot`` types an
    incomplete row ``malformed``; a beat that died mid-flight banks exactly that,
    and it is the beat most worth capturing. Refusing it is how CAL-P083's twin
    endpoint answered ``artifact_unreadable`` over a 195 KB diagnosis. A
    checksum-torn or wrong-version row is a different thing — those bytes cannot
    describe themselves — and is still refused.
    """
    from app.services.durable_snapshots import read_snapshot_standalone
    from app.tasks.calibration_main_build import LEDGER_IDENTITY
    from app.utils.calibration_phase_ledger import PHASE_LEDGER_SCHEMA

    forever = 3650 * 86400
    try:
        read = await read_snapshot_standalone(
            LEDGER_IDENTITY, expected_version=PHASE_LEDGER_SCHEMA, max_age_s=forever
        )
    except Exception as exc:  # noqa: BLE001 — recorded, never swallowed
        return None, f"read_raised: {type(exc).__name__}"

    envelope = read.envelope
    if envelope is None:
        return None, read.status
    if read.status not in ("ok", "malformed"):
        # wrong_version / checksum failures: the bytes do not describe
        # themselves, so nothing here can be trusted into the history.
        return None, read.status
    return (
        {
            "generation": envelope.generation,
            "generated_at": envelope.generated_at,
            "complete": envelope.complete,
            "payload": envelope.payload,
            "status": read.status,
        },
        read.status,
    )


async def _read_history() -> tuple[dict, str]:
    """The existing ring, or an empty one. Never raises.

    A read failure returns ``({}, status)`` and the caller does NOT then write:
    appending to an empty ring after failing to read the full one would silently
    delete the history this module exists to keep. Losing one beat is a gap;
    losing the ring is the original defect.
    """
    from app.services.durable_snapshots import read_snapshot_standalone

    forever = 3650 * 86400
    try:
        read = await read_snapshot_standalone(
            HISTORY_IDENTITY, expected_version=HISTORY_SCHEMA, max_age_s=forever
        )
    except Exception as exc:  # noqa: BLE001
        return {}, f"read_raised: {type(exc).__name__}"
    if read.status == "missing":
        return {}, "missing"
    if read.envelope is None or read.status not in ("ok", "malformed"):
        return {}, read.status
    payload = read.envelope.payload
    return (payload if isinstance(payload, dict) else {}), read.status


async def run_beat_gauge_sample() -> dict:
    """Capture the current beat's fixed gauge set into the durable ring.

    Never raises. Returns the artifact ``_tracked_run`` classifies.
    """
    started = datetime.datetime.now(datetime.timezone.utc)

    ledger, read_status = await _read_ledger()
    artifact: dict[str, Any] = {
        "queue": "CAL-P084",
        "issue": 2007,
        "instrument": "beat gauge sampler — the fixed gauge, banked every beat",
        "identity": HISTORY_IDENTITY,
        "ledger_read_status": read_status,
        "required_gauges": list(REQUIRED_DISCLOSURE_GAUGES),
        "history_limit": HISTORY_LIMIT,
    }

    if ledger is None:
        artifact["terminal"], artifact["reason"] = decide_terminal(
            read_status=read_status, observation=None, write_status=None, ledger_age_s=None
        )
        artifact["appended"] = False
        artifact["self_ok"] = False
        # ``measured: false`` — we never saw the producer, so we say nothing
        # about it rather than banking an all-clear we did not earn.
        artifact["producer_condition"] = producer_condition(
            observation=None, ledger_age_s=None
        )
        return artifact

    observation = build_observation(
        generation=ledger["generation"],
        generated_at=ledger["generated_at"],
        complete=ledger["complete"],
        payload=ledger["payload"],
    )
    artifact["generation"] = observation["generation"]
    artifact["generated_at"] = observation["generated_at"]
    artifact["tolerance_pp"] = observation["tolerance_pp"]
    artifact["beat_terminal"] = observation["terminal"]
    artifact["gauges_missing_required"] = observation["gauges_missing_required"]
    # CAL-P1030 (#3454). On the run artifact too, not only in the ring: the
    # sampler's own terminal is read by whoever is watching a stalled rebuild
    # tonight, and "the beat stopped because a deploy took the worker away"
    # should not require a second call to the ring to find out.
    artifact["beat_stop_reasons"] = observation["stop_reasons"]
    artifact["beat_units_dropped"] = observation["units_dropped"]

    stamp = _parse_stamp(ledger["generated_at"])
    ledger_age_s = (started - stamp).total_seconds() if stamp is not None else None
    artifact["ledger_age_s"] = None if ledger_age_s is None else round(ledger_age_s)

    # CAL-P1042 (#3733). Stamped BEFORE the write is attempted and on every exit
    # below, because the producer's condition is a fact this run measured
    # whether or not the run then went on to succeed. A reader who has to infer
    # it from the absence of a field is back to opening the summary by hand.
    artifact["producer_condition"] = producer_condition(
        observation=observation, ledger_age_s=ledger_age_s
    )

    existing, history_status = await _read_history()
    artifact["history_read_status"] = history_status
    if history_status not in ("ok", "malformed", "missing"):
        # Do not write over a ring we could not read. See ``_read_history``.
        artifact["terminal"] = "failed"
        artifact["reason"] = f"history_unreadable: {history_status}"
        artifact["appended"] = False
        artifact["self_ok"] = False
        return artifact

    merged = merge_history(existing, observation)
    artifact["appended"] = merged["appended"]
    artifact["replaced"] = merged["replaced"]

    history_payload = {
        "schema": HISTORY_SCHEMA,
        "limit": HISTORY_LIMIT,
        "required_gauges": list(REQUIRED_DISCLOSURE_GAUGES),
        "operational_gauges": list(OPERATIONAL_GAUGES),
        "observations": merged["observations"],
    }
    history_payload["summary"] = summarise(history_payload)
    artifact["summary"] = history_payload["summary"]

    write_status: Optional[str] = None
    if merged["appended"] or merged["replaced"] or not existing:
        try:
            from app.services.durable_snapshots import publish_snapshot_standalone
            from app.utils.durable_state import DurableEnvelope

            envelope = DurableEnvelope.build(
                identity=HISTORY_IDENTITY,
                schema_version=HISTORY_SCHEMA,
                payload=history_payload,
                complete=True,
                source="calibration_beat_gauge_sampler",
            )
            stage = await publish_snapshot_standalone(envelope)
            write_status = stage.get("status")
            artifact["history_generation"] = envelope.generation
        except Exception as exc:  # noqa: BLE001
            logger.warning("beat gauge sampler: durable write failed", exc_info=True)
            write_status = f"error: {type(exc).__name__}"
    else:
        # Nothing new to record. NOT a write failure and NOT no-work: the beat
        # is already in the ring, which is the job.
        write_status = WRITE_NOOP
    artifact["history_write"] = write_status

    artifact["terminal"], artifact["reason"] = decide_terminal(
        read_status=read_status,
        observation=observation,
        write_status=write_status,
        ledger_age_s=ledger_age_s,
    )
    # Named rather than inferred from ``terminal != "failed"``. The two are
    # derived from one function so they cannot drift, and the field is what an
    # operator reads: "did the instrument work" is now a boolean, not a deduction
    # about which of two merged facts produced the red.
    #
    # It is also the CONTRACT field ``task_verdict.SELF_OK_FIELD``, and that is
    # the half that actually pays the ship: on a `partial` it is what lets
    # ``record_task_incomplete`` clear the 78-deep false streak that
    # ``get_task_metrics`` would otherwise keep reading as `critical`. Set from
    # ``sampler_did_its_job`` and never from a literal, so the assertion this
    # task makes to the health surface is the same one it makes to its own
    # terminal.
    artifact["self_ok"] = sampler_did_its_job(
        observation=observation, write_status=write_status
    )
    artifact["duration_s"] = round(
        (datetime.datetime.now(datetime.timezone.utc) - started).total_seconds(), 2
    )
    return artifact
