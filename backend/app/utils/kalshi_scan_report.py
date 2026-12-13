"""Main-scan telemetry for ``poll_kalshi_markets`` (#1586 / #1845).

Why this module exists
----------------------
Kalshi capture is frozen on two populations at once: futures markets we DISPLAY
(``KXMLBPLAYOFFS-26`` and its 30 outcomes were last updated 2026-07-24 02:52:27Z
— three weeks stale, rendered as live, ours 56.5% against Kalshi's own 88.5% on
BOS) and the resolved-outcome cohorts marching toward the 86-day retention cliff
(gotcha #35).

Every previous attempt on this named a mechanism and fixed it: the deadline that
could not interrupt a hung page, the GIL-holding JSON decode, the monster
nested-markets parse, the missing resumable cursor. Each was real. The freeze
outlived all of them, and #1586's own text still records the current era
hypothesis as **unconfirmed** — because the one measurement that would settle it
exceeded the ``db-query`` statement timeout on every formulation tried.

So this run does not add a sixth fix. Per the ruling on this queue: **instrument
the main-scan cursor first, so the freeze's mechanism is read off a measurement
rather than inferred from a coverage curve.** Reporting the mechanism is the
deliverable; the fix follows it.

What is recorded, and why each field earns its place
----------------------------------------------------
The scan is a cursor walking a >28K-event listing across beats. To say where it
freezes you need, per run: where it STARTED, where it ENDED, what it SKIPPED,
and WHY it stopped. In particular:

* ``start_cursor_fp`` / ``end_cursor_fp`` — cursor fingerprints (not the opaque
  blobs). Successive runs showing the SAME start fingerprint mean the resume is
  not advancing; a fingerprint that never repeats across a full day means the
  walk never wraps, so the tail is never revisited.
* ``wrapped`` — the listing was exhausted and the cursor cleared. If this is
  never true, no market past the reach of one beat is EVER refreshed, which is
  a freeze even though every individual page succeeded.
* ``stop_reason`` — one of a closed set. "It returned" is not "it worked"
  (gotcha #53 / ``task_verdict``): a scan that stops on ``main_scan_deadline``
  every single beat is a different disease from one that stops on ``exhausted``.
* ``pages_skipped`` + ``skip_reasons`` — a page whose parse timed out is
  silently dropped today. Dropped events are invisible in a coverage curve.
* ``events_unreached`` / ``unreached_existing`` — the upsert loop processes NEW
  event tickers first (#995's creation fix) and breaks on a per-event deadline.
  That fix is correct for creation and, by construction, starves UPDATES: every
  event the deadline cuts off is an EXISTING one, i.e. exactly the displayed
  markets that go stale. This pair is the measurement that confirms or refutes
  that reading, and no existing counter captures it. (#8586: the guaranteed-
  floor series now run ahead of the new partition, so the caller counts the
  existing rows it reached directly; ``processed - new`` is no longer that.)

Nothing here changes scan behaviour. It is read-only telemetry.

The reconciliation invariant (queue 355, #1845)
-----------------------------------------------
Beat 1 of the 350-2b gate read ``events_new 5,335 + events_existing 5,075 =
10,410`` against ``events_fetched 5,000``. Both halves were honestly computed
and neither was a partition of the other: ``events_fetched`` was a MID-FUNCTION
snapshot of the main scan, written before the supplementary rescue loop added
more events, while new/existing were derived from the full list the fetch
RETURNS. Three different populations wearing names that implied one.

The lesson is not "that counter was wrong" — it is that a reader had to do the
addition by hand to find out, and the reading that mattered (``verdict:
frozen``) sat one line above numbers that could not both be true. So the
identity is now **checked by the artifact, every beat**:

    events_new + events_existing == events_fetched == main_scan_events
                                                      + supplementary_events

When it fails, :meth:`KalshiScanReport.verdict` returns ``instrument_broken``
and refuses to report a mechanism. An instrument that cannot add up does not
get to name a disease — that is the whole reason the gate asked for three
beats instead of one.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Latest report, plus a short ring so a reader can see whether the cursor
# ADVANCES across beats — a single sample cannot show a stuck walk.
_LAST_KEY = "bainluck:kalshi:scan_report:last"
_RING_KEY = "bainluck:kalshi:scan_report:ring"
_RING_MAX = 48  # ~4 days at the 2h beat
_TTL_S = 86400 * 7


#: Closed set of reasons the main scan stopped. A scan that always stops for the
#: same non-``exhausted`` reason is the freeze, stated in one word.
STOP_REASONS = (
    "exhausted",          # listing walked to the end; cursor cleared, next beat wraps
    "main_scan_deadline",  # capped deadline hit; cursor saved, tail deferred
    "max_pages",          # page ceiling hit; cursor saved, tail deferred
    "page_error",         # a page fetch failed/timed out; scan stopped early
    # Queue 355: the fetch was CANCELLED at poll_kalshi's hard wall. Previously
    # this left the default `max_pages` in place — a cancelled fetch reported
    # itself as a page ceiling, i.e. as a scan that ran. It also produced the
    # one legitimate non-reconciling shape (partial telemetry, zero events),
    # which would otherwise be indistinguishable from a broken counter.
    "fetch_wall",
    "not_run",            # fetch never started (quota guard, etc.)
)

#: Stop reasons under which no scan population exists, so the reconciliation
#: invariant has nothing to check and its failure means nothing.
_NO_POPULATION_STOPS = frozenset({"not_run", "fetch_wall"})


def cursor_fingerprint(cursor: Optional[str]) -> Optional[str]:
    """Short stable fingerprint of an opaque cursor.

    The cursor itself is a long opaque blob and is not useful to a human reader;
    what matters is whether it is the SAME one as last beat. 12 hex chars is
    plenty to answer that and keeps the report readable.
    """
    if not cursor:
        return None
    return hashlib.sha256(str(cursor).encode("utf-8")).hexdigest()[:12]


@dataclass
class KalshiScanReport:
    """One ``poll_kalshi_markets`` main-scan run, as a measurement."""

    # --- where it started -------------------------------------------------
    started_at: str = ""
    resumed: bool = False
    start_cursor_fp: Optional[str] = None

    # --- where it ended ---------------------------------------------------
    finished_at: str = ""
    end_cursor_fp: Optional[str] = None
    wrapped: bool = False
    stop_reason: str = "not_run"

    # --- what it covered --------------------------------------------------
    pages_fetched: int = 0
    pages_skipped: int = 0
    skip_reasons: Dict[str, int] = field(default_factory=dict)
    #: The WHOLE population the fetch returned — main scan plus supplementary
    #: rescue — and therefore the population new/existing partition. Written
    #: once, at the return, over exactly what it names (queue 355).
    events_fetched: int = 0
    #: Its two disjoint halves, so a reader can see WHERE the events came from
    #: without re-deriving it. main_scan_events + supplementary_events must
    #: equal events_fetched.
    main_scan_events: int = 0
    supplementary_events: int = 0

    # --- what the upsert loop actually reached ----------------------------
    # The half no existing counter captures. `unreached_existing` is the
    # update-starvation measurement: events fetched, ordered behind the NEW
    # ones, and cut off by the per-event deadline.
    events_new: int = 0
    events_existing: int = 0
    events_processed: int = 0
    events_unreached: int = 0
    unreached_existing: int = 0
    # #15432: subset of unreached existing events that still have a market
    # closing in the future, or whose markets all closed within the last 7d
    # (awaiting result), plus estimated full-pass duration in hours. Kept as
    # None on legacy/unmeasured reports so the freshness watchdog can keep an
    # unreadable scan apart from a fresh 0.
    unreached_open_future: Optional[int] = None
    unreached_open_future_oldest_age_h: Optional[float] = None
    estimated_full_pass_hours: Optional[float] = None
    loop_deadline_hit: bool = False

    # --- the empty-event market backfill (#2214) --------------------------
    # `events_unreached` above says the loop never GOT to an event. These say
    # the opposite and worse thing: the loop got there and found nothing to
    # upsert, because the event arrived with zero markets. That is the larger
    # population by an order of magnitude — the 2026-08-26 ring reads
    # `events_fetched 16,340 / events_processed 389` with `loop_deadline_hit`
    # false on every beat — and until now it was computed in `kalshi_api` and
    # then dropped on the floor: the fields existed in the fetch's telemetry
    # dict and no caller ever copied them here. Instrumentation that does not
    # reach the report is not instrumentation, and it is why the mechanism went
    # a week without being read off the artifact that exists to show it.
    #: Fetched events carrying zero markets — every one dropped by the upsert
    #: loop's `if not event.markets: continue`.
    events_without_markets: int = 0
    #: How many of those the backfill was willing to try.
    market_backfill_candidates: int = 0
    #: Empty events the backfill deliberately did NOT ask for, because Kalshi's
    #: market data for them is provably purged (#3190, gotcha #35 — EVENT data
    #: is permanent, MARKET data is not). On 2026-09-05 this was two thirds of
    #: the list: 7,722 of 11,538 candidates came back `unmatched` every beat and
    #: always would.
    #:
    #: It is reported beside `market_backfill_candidates` rather than folded
    #: into it because the surviving number alone cannot distinguish relief from
    #: an inventory outage — candidates falling from 11,538 to 3,816 reads the
    #: same either way, and one of those is a P1.
    market_backfill_dead_candidates: int = 0
    #: Of the candidates, how many belong to a series deliberately fetched
    #: WITHOUT nested markets. This is the population the backfill OWES; a beat
    #: that fills only the accidental remainder is not doing its job.
    market_backfill_stripped_candidates: int = 0
    #: True when the step was skipped outright for want of budget. Post-#2214
    #: this should be false: the step holds a reserved floor.
    market_backfill_skipped_past_deadline: bool = False
    #: Events the backfill actually put markets into.
    market_backfill_filled: int = 0
    #: How many candidates the backfill had ATTEMPTED when the deadline cut the
    #: loop off, or ``None`` when it worked the whole list.
    #:
    #: The field above is not this one and cannot stand in for it: it is True
    #: only when the step never STARTED, and the loop's own mid-flight `break`
    #: wrote nothing anywhere. So a backfill terminated by the deadline on every
    #: single beat reported `skipped_past_deadline: False` — which reads as "the
    #: reserved floor is holding", i.e. as headroom — and the report had no way
    #: to say the opposite. Measured on the 24-beat ring 2026-09-05: candidates
    #: grew 6,968 -> 10,901 while `filled` stayed flat at 367-496, a correlation
    #: of **-0.869** — supply falling as demand rises, which is the signature of
    #: a time-bound step, not a demand-driven one. The loop sleeps 0.3s per
    #: candidate before its request, so 10,901 candidates is 3,270s of sleep
    #: alone against beats that finish in 327s: it cannot have reached the end.
    #:
    #: This is the #2214 / #2927 shape a third time — a number the code knew and
    #: no reader could get — and it is the one that decides whether a new series
    #: class can be admitted at all, so it is the one that has to be legible.
    market_backfill_truncated_after: Optional[int] = None
    #: How many series the backfill worked, and how many venue requests that
    #: cost (#3149). Before the batching these were the same as the candidate
    #: count by construction — one request per event, plus 0.3s of mandatory
    #: sleep each, which is 3,270s for a 10,901-long list inside a beat that
    #: finishes in 327s. Keeping the request count is how a future reader can
    #: tell a backfill that is cheap from one that has silently gone back to
    #: paying per event.
    market_backfill_series_worked: int = 0
    market_backfill_requests: int = 0
    #: Candidates whose series answered but whose own event ticker appeared in
    #: none of the markets returned. This is the failure the batching could
    #: introduce and the per-event loop could not: `filled` alone cannot tell a
    #: batch that served 9 of 10 events from one that was only asked about 9.
    market_backfill_unmatched: int = 0

    # --- the discovered half of the rescue list (#2927) -------------------
    #: The series-discovery receipt for this beat, bounded for persistence by
    #: `kalshi_series_selection.summarize_discovery_receipt`.
    #:
    #: This field exists because #2927 repeated, one ship later, the exact
    #: mistake the `market_backfill_*` block above was added to correct. The
    #: receipt was assembled in `kalshi_api` (`_tel["series_discovery"]`),
    #: carried every number a reader needs — `source: live|cache|failed|
    #: not_wired`, `events_added`, why each declined series was declined — and
    #: then no caller copied it here, so it reached no artifact and no reader.
    #:
    #: What that cost: the ship worked (the first post-deploy beat, 18:45Z on
    #: 2026-09-04, created the first 32 `KXATPDOUBLES`, 30 `KXWTADOUBLES` and
    #: `KXHONEYDEUCE-01JAN27` rows we have ever held), and it could only be
    #: proved from `futures_markets.created_at` — i.e. from the effect, after
    #: the fact. The instrument built to say so said nothing. Worse in the
    #: failure direction: a discovery stage that quietly stops yielding
    #: presents as "the doubles draw stopped updating", which is the exact
    #: outage #2927 was built to end and the exact one the receipt was built
    #: to catch first.
    series_discovery: Dict[str, Any] = field(default_factory=dict)

    # --- the post-loop commence_time repairs (#3192) ----------------------
    #: True when the post-loop fix-up block never started, because the beat was
    #: already past its budget by the time the ingest loop returned.
    #:
    #: This is the #2214 / #2927 / #3149 shape a fourth time, and the sharpest
    #: of them: the task already SET `stats["post_loop_skipped_deadline"]`, and
    #: nothing read it. It reached no artifact, so an operator looking at a beat
    #: saw `loop_deadline_hit: true` and had no way to learn that a repair phase
    #: had been dropped. `loop_deadline_hit` happened to imply it — one constant
    #: gated both the loop's break and the block's entry, so tripping the first
    #: closed the second deterministically — but nothing said so, and the two
    #: gates are no longer the same constant, so it no longer implies it at all.
    #:
    #: What the dropped phase does: Kalshi stores `commence_time = close_time`,
    #: a settlement backstop, so golf, hockey and tennis rows arrive dated by
    #: when they RESOLVE rather than when they are played. On 2026-09-06 the
    #: 06:46Z beat ingested 38 tennis markets and skipped the fix that dates
    #: them; open tennis rows dated >10d out went 425 -> 463 across that poll,
    #: because ingest kept adding +14d rows while the repair did not run. A WTA
    #: match played 2026-09-06 was still filed 2026-09-20. It ran at 14% of
    #: beats (7 of the last 50), i.e. roughly one poll in seven.
    #:
    #: Read it WITH `post_loop_fixups_ran` below, never alone: the pairing is
    #: the invariant. True here must mean an empty map there.
    post_loop_skipped_deadline: bool = False
    #: Fix-up name -> rows it repaired, for the ones that ran to completion.
    #: Absent from this map is not zero: a name here with a 0 ran and found
    #: nothing to do, a name missing entirely did not complete (gotcha #53 — an
    #: empty result and an absent result must not wear the same shape).
    #:
    #: A fix-up that raised is deliberately NOT recorded here as 0. It is in
    #: `post_loop_fixups_failed` instead, because "ran and there was nothing to
    #: repair" and "blew up and repaired nothing" are opposite readings that
    #: happen to produce the same number, and the whole point of this block of
    #: fields is that a repair which did not happen has to say so.
    post_loop_fixups_ran: Dict[str, int] = field(default_factory=dict)
    #: Fix-ups that started and raised. Distinct from both maps above: the
    #: budget was there and it was spent, and nothing was repaired.
    post_loop_fixups_failed: List[str] = field(default_factory=list)
    #: Fix-ups the block declined to START because the beat was out of budget,
    #: in the order they would have run.
    #:
    #: This is the half no flag could carry. The block runs five sequential
    #: repairs and checks its budget before each, so a beat can now do the first
    #: three and drop the last two — a partial state the old single boolean
    #: could not express in either direction. It matters which two: tennis and
    #: the #3544 stand-in event-start refinement are LAST in the order, so they
    #: are always the first to be cut, and the refinement is the half that
    #: reaches the rendered page.
    post_loop_fixups_skipped: List[str] = field(default_factory=list)
    #: Fix-up name -> rows it WOULD have repaired, for the ones that ran behind
    #: a kill switch and therefore wrote nothing (#3952).
    #:
    #: `_fix_golf_commence_times` is gated by Queue #189's verify-before-enable
    #: switch (`golf_commence_fix:enabled` in Redis, default OFF, gotcha #21)
    #: and its `fixed += 1` sits OUTSIDE the write branch, so it returns a
    #: rehearsal total. Routed here rather than into `post_loop_fixups_ran`
    #: because that map is documented as "rows it repaired", and a dry run
    #: repairs none: the 12:45Z beat of 2026-09-08 published
    #: `golf_commence_fixed: 3287` — 96% of the 3,419 Kalshi golf markets, a
    #: population a WRITING repair would have drained months ago — and the
    #: plain reading of that number is that golf dating is healthy when in
    #: fact 714 of those markets still carry Kalshi's Sunday resolution date.
    #:
    #: The split is deliberately in the SAFE direction. `post_loop_fixups_ran`
    #: carries 0 for such a key, so a reader who never learns this field exists
    #: under-claims (0 repaired) rather than over-claims (3,287 repaired) — the
    #: pairing is a bonus, never a prerequisite. A name here is still ALSO in
    #: `post_loop_fixups_ran` with that 0, because "ran in rehearsal" must stay
    #: distinguishable from "never started" (absent) and from "raised"
    #: (`post_loop_fixups_failed`), which is the gotcha #53 distinction the
    #: three fields above exist to keep.
    post_loop_fixups_dry_run: Dict[str, int] = field(default_factory=dict)
    #: Fix-up name -> per-tier breakdown of the count in `post_loop_fixups_ran`
    #: for the same name, e.g.
    #: ``{"golf_commence_fixed": {"datagolf_db": N, "schedule": N,
    #: "heuristic": N}}`` (#3956).
    #:
    #: The count says how much would move; only this says how much of it is a
    #: GUESS. `_fix_golf_commence_times` resolves each market through three
    #: tiers — DataGolf's own stored tournament start, the live DataGolf
    #: schedule, and a `close_time - 4.5 days` heuristic — and its own docstring
    #: warns that the heuristic tier alone can rewrite ~every resolved golf
    #: market (~1.7K markets / ~15.5K cal_prob outcomes). So the question Queue
    #: #189's verify-before-enable gate actually asks (gotcha #21) is not "how
    #: many" but "how many on Tier 3", and until this field existed the answer
    #: went only to `logger.info` — unreachable, because `heroku logs` is EPERM
    #: from the agent sandbox (gotcha #53's cousin: a number nobody can read is
    #: not a published number).
    #:
    #: Counted over the markets the repair REPORTS, never the wider set it
    #: merely considered. Every market in the query resolves to some tier (the
    #: query requires a non-NULL commence_time, so Tier 3 always catches), but
    #: only those whose target differs by >1h are counted as fixed — 3,393
    #: considered vs 3,287 reported on 2026-09-08. Publishing the considered
    #: split beside the reported count would describe 106 markets the repair
    #: leaves alone, and those are the ones already ~correct, i.e. skewed toward
    #: Tier 1 — so it would under-state the heuristic share and make enabling
    #: look SAFER than it is. Invariant: the values here sum to the count.
    post_loop_fixups_ran_detail: Dict[str, Dict[str, int]] = field(
        default_factory=dict
    )
    #: The same breakdown for `post_loop_fixups_dry_run`, split by mode for the
    #: same reason the counts are (#3952): a breakdown read against the other
    #: mode's number is the over-claiming bug one field along. With Queue #189's
    #: switch OFF — the default — the golf breakdown lands HERE and
    #: `post_loop_fixups_ran_detail` stays empty.
    post_loop_fixups_dry_run_detail: Dict[str, Dict[str, int]] = field(
        default_factory=dict
    )
    #: Fix-up name -> exception class name -> how many individual ROWS that
    #: fix-up could not evaluate and skipped, e.g.
    #: ``{"golf_commence_fixed": {"TypeError": 3}}`` (#3984).
    #:
    #: Distinct from all four fields above, and the distinction is the point.
    #: `post_loop_fixups_failed` is a fix-up that died; `post_loop_fixups_skipped`
    #: is a fix-up the block never started for want of budget. This is a fix-up
    #: that RAN TO COMPLETION and dropped some rows on the way — which only
    #: became a reportable state when `_fix_golf_commence_times` got a per-market
    #: guard. Before it, one unevaluable row out of ~3,400 raised out of the loop
    #: and put the whole repair in `post_loop_fixups_failed`, so this map's
    #: contents used to be indistinguishable from total failure.
    #:
    #: Keyed by exception class because the class is the diagnosis: a
    #: `TypeError` here is the tz contract in `_get_golf_schedule` having drifted
    #: (Tier 2 does its own arithmetic on a string that module produces), while a
    #: `KeyError` is a shape change. Nothing is classified by hand — the key is
    #: `type(exc).__name__` — so this cannot drift out of date with the code.
    #:
    #: A name appears here ONLY when it dropped at least one row. Absence is
    #: therefore zero, unambiguously, because "did this fix-up run at all" is
    #: already answered by the four fields above: present in `_ran`/`_dry_run`
    #: means it ran, present in `_failed`/`_skipped` means it did not. Filing an
    #: empty map on every clean beat would cost receipt size and buy no reading.
    post_loop_fixups_row_errors: Dict[str, Dict[str, int]] = field(
        default_factory=dict
    )

    duration_s: float = 0.0
    notes: List[str] = field(default_factory=list)

    def reconciliation(self) -> Dict[str, Any]:
        """The identity this report must satisfy, stated with its terms.

        Returned whether or not it holds, because the terms are what makes a
        failure diagnosable — ``ok: false`` on its own is just a second thing
        to distrust.
        """
        partition = self.events_new + self.events_existing
        halves = self.main_scan_events + self.supplementary_events
        checked = self.stop_reason not in _NO_POPULATION_STOPS
        return {
            "checked": checked,
            "ok": (not checked)
            or (partition == self.events_fetched and halves == self.events_fetched),
            "events_fetched": self.events_fetched,
            "new_plus_existing": partition,
            "new_plus_existing_delta": partition - self.events_fetched,
            "main_plus_supplementary": halves,
            "main_plus_supplementary_delta": halves - self.events_fetched,
        }

    def reconciles(self) -> bool:
        """True when the counters add up (or when there is no population)."""
        return bool(self.reconciliation()["ok"])

    def verdict(self) -> str:
        """A one-word reading. "It returned" is not "it worked" (gotcha #53).

        * ``not_run`` / ``fetch_wall`` — no scan population exists to read.
        * ``instrument_broken`` — the counters do not add up, so no mechanism
          may be named off them (queue 355). This outranks every reading below
          it deliberately: beat 1 reported ``frozen`` sitting directly above
          ``5,335 + 5,075`` against ``5,000``, and the verdict was believed.
        * ``frozen``   — the scan reached no existing market this beat.
        * ``starved``  — it reached some, but the deadline cut off existing ones.
        * ``partial``  — pages were skipped or the walk did not wrap.
        * ``backfill_starved`` — the walk itself was clean, but the empty-event
          market backfill did not work its list: it was cut off mid-flight, or
          it never started for want of budget. This sits directly above
          ``healthy`` because that is the reading it exists to prevent: the
          24-beat ring of 2026-09-05 was a clean exhaustive walk on every beat
          with the backfill truncated on every beat, and the verdict said
          ``healthy`` each time. Both halves are one disease — candidates the
          beat owed markets to and did not reach — so both read the same word.
        * ``healthy``  — walked to exhaustion with nothing dropped.
        """
        if self.stop_reason in _NO_POPULATION_STOPS:
            return self.stop_reason
        if not self.reconciles():
            return "instrument_broken"
        # #8586: read from the caller's own count, not `processed - new` —
        # the floor series are upserted ahead of the new partition.
        reached_existing = self.events_existing - self.unreached_existing
        if self.events_existing > 0 and reached_existing <= 0:
            return "frozen"
        if self.unreached_existing > 0:
            return "starved"
        if self.pages_skipped > 0 or not self.wrapped:
            return "partial"
        if (
            self.market_backfill_truncated_after is not None
            or self.market_backfill_skipped_past_deadline
        ):
            return "backfill_starved"
        return "healthy"

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["verdict"] = self.verdict()
        data["reconciliation"] = self.reconciliation()
        return data


def save_scan_report(report: KalshiScanReport) -> None:
    """Persist the report. Best-effort — telemetry must never break the poll."""
    try:
        from app.tasks.redis_state import get_redis_client

        payload = json.dumps(report.to_dict())
        client = get_redis_client()
        client.setex(_LAST_KEY, _TTL_S, payload)
        # Ring so a reader can see whether the cursor advances across beats.
        client.lpush(_RING_KEY, payload)
        client.ltrim(_RING_KEY, 0, _RING_MAX - 1)
        client.expire(_RING_KEY, _TTL_S)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("kalshi scan report: save failed: %s", exc)


def update_scan_report_head(report: KalshiScanReport) -> bool:
    """Re-persist a report already saved by `save_scan_report`, in place.

    Returns True when the ring head was rewritten.

    **Why this is not just a second `save_scan_report` call.** That function
    ends in `lpush` — it APPENDS. Calling it twice for one beat puts two ring
    entries in for one run, so a 48-entry ring would cover 24 beats while still
    reporting 48, and every per-beat rate a reader computes off the history
    would silently halve. The ring is read that way today (the `series_discovery`
    coverage reading of 2026-09-08 counted 24 of 24 entries), so this is a live
    hazard and not a theoretical one.

    **Why not simply move the single save to the end instead.** The early save
    is load-bearing: it is what makes the report survive a SIGKILL during the
    phase that runs after it. #3192 exists because that phase is the one that
    gets cut when a beat runs long, so moving the save behind it would delete
    the record in exactly the case the record is for.

    So: save early for durability, then rewrite the head here.

    The `started_at` match is the whole safety of the in-place write. `LSET 0`
    is positional, and position 0 only belongs to this beat as long as no other
    beat has pushed since. An overlapping or resumed run makes that false, and
    clobbering a sibling's entry would be worse than the missing fields — so a
    head that is not ours is left exactly as it is and the caller is told, via
    False, that the update did not happen.
    """
    try:
        from app.tasks.redis_state import get_redis_client

        client = get_redis_client()
        head = client.lindex(_RING_KEY, 0)
        if head is None:
            # Nothing to rewrite — `save_scan_report` never landed (its own
            # failure is best-effort and already warned). Refresh the last key
            # so the richer payload is at least the one a reader gets.
            client.setex(_LAST_KEY, _TTL_S, json.dumps(report.to_dict()))
            return False
        if isinstance(head, bytes):
            head = head.decode("utf-8")
        if (json.loads(head) or {}).get("started_at") != report.started_at:
            logger.warning(
                "kalshi scan report: ring head is not this beat "
                "(started_at mismatch) — leaving it alone, not rewriting"
            )
            return False

        payload = json.dumps(report.to_dict())
        client.setex(_LAST_KEY, _TTL_S, payload)
        client.lset(_RING_KEY, 0, payload)
        return True
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("kalshi scan report: head update failed: %s", exc)
        return False


def load_scan_report() -> Optional[Dict[str, Any]]:
    """Most recent scan report, or None."""
    try:
        from app.tasks.redis_state import get_redis_client

        raw = get_redis_client().get(_LAST_KEY)
        if not raw:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        return json.loads(raw)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("kalshi scan report: load failed: %s", exc)
        return None


def load_scan_history(limit: int = _RING_MAX) -> List[Dict[str, Any]]:
    """Recent scan reports, newest first."""
    try:
        from app.tasks.redis_state import get_redis_client

        rows = get_redis_client().lrange(_RING_KEY, 0, max(0, limit - 1))
        out: List[Dict[str, Any]] = []
        for raw in rows or []:
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8")
            try:
                out.append(json.loads(raw))
            except Exception:
                continue
        return out
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("kalshi scan report: history load failed: %s", exc)
        return []


def summarize_history(history: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Read the mechanism off the ring, rather than off one sample.

    A single beat cannot distinguish "this run was slow" from "the walk never
    advances". Three questions answer that, and they are the whole point of
    keeping a ring:

    * Does the cursor MOVE? (distinct start fingerprints)
    * Does the walk ever WRAP? (if never, the tail is never revisited)
    * Where does it stop, over and over? (stop_reason histogram)
    * Does the market backfill ever REACH THE END of its list? (the cutoff
      block below)

    That last question is here because the raw per-beat cutoff, truthful since
    #3148, was legible only to a reader who opened all 24 ring entries by hand
    and noticed a number that is present rather than absent. It took a
    correlation run to see it. A summary that omits it lets a step which drops
    ~12,600 candidates a beat pass under a stop-reason histogram that says
    ``exhausted`` 24 times.
    """
    if not history:
        return {"runs": 0}

    starts = [h.get("start_cursor_fp") for h in history]
    distinct_starts = len({s for s in starts if s})
    stop_hist: Dict[str, int] = {}
    for h in history:
        reason = h.get("stop_reason") or "unknown"
        stop_hist[reason] = stop_hist.get(reason, 0) + 1

    verdict_hist: Dict[str, int] = {}
    for h in history:
        v = h.get("verdict") or "unknown"
        verdict_hist[v] = verdict_hist.get(v, 0) + 1

    wraps = sum(1 for h in history if h.get("wrapped"))
    unreached_existing = sum(int(h.get("unreached_existing") or 0) for h in history)
    processed = sum(int(h.get("events_processed") or 0) for h in history)

    # Queue 355 (#1845): the gate reads THIS summary, so the arithmetic verdict
    # has to survive the aggregation — a per-beat `instrument_broken` that gets
    # averaged into a stop-reason histogram is a check nobody performs. Runs
    # written before the fix carry no `reconciliation` block; they are counted
    # as `unknown` rather than silently as passing, because a beat that cannot
    # prove it adds up is not a beat that adds up.
    reconciling = not_reconciling = unknown_reconciliation = 0
    for h in history:
        state = _history_reconciliation_state(h)
        if state is True:
            reconciling += 1
        elif state is False:
            not_reconciling += 1
        else:
            unknown_reconciliation += 1

    # The market backfill's own cutoff, aggregated. A beat written before
    # #3148 carries no cutoff key at all, and that is NOT the same as a beat
    # that worked its whole list — the same distinction `_history_
    # reconciliation_state` draws, for the same reason: counting an unknowable
    # beat as a clean one manufactures headroom that was never measured.
    backfill_truncated = backfill_complete = backfill_unknown = 0
    cutoffs: List[int] = []
    for h in history:
        cut, after = _history_backfill_cutoff(h)
        if cut is True:
            backfill_truncated += 1
            if after is not None:
                cutoffs.append(after)
        elif cut is False:
            backfill_complete += 1
        else:
            backfill_unknown += 1

    latest_candidates = latest_unreached = None
    for h in history:  # newest first
        cut, after = _history_backfill_cutoff(h)
        if cut is None:
            continue
        try:
            latest_candidates = int(h.get("market_backfill_candidates") or 0)
        except (TypeError, ValueError):
            latest_candidates = None
        if latest_candidates is not None:
            # What the newest measured beat left on the floor. `after is None`
            # means it finished its list, and then nothing is unreached.
            #
            # The arithmetic is written out rather than folded into
            # `after or latest_candidates`, because CERT-1857 caught exactly
            # that shorthand: a real cutoff of ZERO — the backfill attempted
            # nothing — is falsy, so it read as "finished the list" and the
            # worst beat there is reported nothing left on the floor. A zero
            # that means something is the one value an `or` must never touch.
            if after is None:
                latest_unreached = 0
            else:
                latest_unreached = max(0, latest_candidates - after)
        break

    return {
        "runs": len(history),
        "distinct_start_cursors": distinct_starts,
        "cursor_appears_stuck": distinct_starts <= 1 and len(history) > 2,
        "wraps": wraps,
        "never_wrapped": wraps == 0,
        "stop_reasons": stop_hist,
        "verdicts": verdict_hist,
        "total_events_processed": processed,
        "total_unreached_existing": unreached_existing,
        # The gate's readability precondition, stated rather than assumed.
        "runs_reconciling": reconciling,
        "runs_not_reconciling": not_reconciling,
        "runs_unknown_reconciliation": unknown_reconciliation,
        "readable_beats": reconciling,
        "arithmetic_ok": not_reconciling == 0 and unknown_reconciliation == 0,
        # --- did the empty-event market backfill reach the end of its list? ---
        "runs_backfill_truncated": backfill_truncated,
        "runs_backfill_complete": backfill_complete,
        "runs_backfill_unknown": backfill_unknown,
        #: True only when every beat that COULD say was cut off. A ring with no
        #: measured beats reads False, not True — silence is not a verdict.
        "backfill_truncated_every_measured_beat": (
            backfill_truncated > 0 and backfill_complete == 0
        ),
        "backfill_truncated_after_max": max(cutoffs) if cutoffs else None,
        "backfill_candidates_latest": latest_candidates,
        #: Candidates the newest measured beat never attempted. This is the
        #: number #3149 is about; it is ~12,600 today.
        "backfill_unreached_latest": latest_unreached,
    }


def _history_reconciliation_state(h: Dict[str, Any]) -> Optional[bool]:
    """Did this persisted beat's arithmetic close? ``None`` when unknowable.

    ``None`` is the honest answer for a beat written before the invariant
    existed: its ``events_fetched`` counted the main scan only, so re-deriving
    the identity from its stored fields would manufacture a failure that the
    run itself never claimed either way.
    """
    rec = h.get("reconciliation")
    if isinstance(rec, dict) and "ok" in rec:
        if not rec.get("checked", True):
            return True
        return bool(rec.get("ok"))
    return None


def _history_backfill_cutoff(
    h: Dict[str, Any],
) -> tuple[Optional[bool], Optional[int]]:
    """``(was the backfill cut off?, after how many candidates)``.

    ``(None, None)`` means the beat cannot say: it was written before the
    cutoff field existed, so its silence is absence of measurement, not
    evidence the loop finished. A stored ``None`` under a PRESENT key is the
    opposite and is reported as ``False`` — that beat worked its whole list.

    A beat that SKIPPED the step outright is a cut after zero, not a completed
    list. CERT-1857 caught this: `skipped_past_deadline` is the one deadline
    case the mid-flight cutoff cannot express, it leaves the cutoff null, and
    reading that null as "finished" turned the worst possible beat — 10,901
    candidates, not one of them attempted — into the healthiest reading in the
    summary. The two fields describe one step and have to be read together.
    """
    if bool(h.get("market_backfill_skipped_past_deadline")):
        return True, 0
    if "market_backfill_truncated_after" not in h:
        return None, None
    stored = h.get("market_backfill_truncated_after")
    if stored is None:
        return False, None
    try:
        return True, int(stored)
    except (TypeError, ValueError):
        return None, None


def new_report() -> KalshiScanReport:
    return KalshiScanReport(
        started_at=datetime.now(timezone.utc).isoformat(),
    )
