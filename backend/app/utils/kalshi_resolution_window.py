"""Which Kalshi timestamp becomes ``resolution_date`` — measured, not assumed. Pure.

CAL-P989 (#2660, #1818, #2644). Kalshi publishes four timestamps per market and the
poller wrote the one that is a legal backstop::

    resolution_date = max(expiration_time)      # app/tasks/kalshi.py

``expiration_time`` is the LATEST POSSIBLE expiry. For a market that
``can_close_early`` — 99.7% of them (CAL-P061, ``kalshi_resolution_date_provenance``)
— it equals ``latest_expiration_time``, so taking ``max()`` across sub-markets makes
it a max of backstops. ``close_time`` is when trading ACTUALLY stopped.

MEASUREMENT (2026-09-02, live public Kalshi API, n=179 events sampled by
``md5(external_id)`` from the 10,187 Kalshi rows that are ``status='open'`` with a
future ``resolution_date`` — the exact population #1818's repair cannot see)::

    cohort                       n     close_time    expiration_time   expected_exp
                                       in the past   in the past       in the past
    ------------------------------------------------------------------------------
    settled at venue            49     39  (80%)      0   (0%)          34  (69%)
    still active               130      0   (0%)      0   (0%)           -

Read the ``expiration_time`` column: **0 of 49** markets that Kalshi has already
finalized have a stored date in the past, which is why ``status != 'resolved' AND
past resolution_date`` selects none of them and why ux-041 found 11/11 settled
markets resolving "in the future". Switching to ``close_time`` makes **39 of 49**
visible with **zero** still-active markets wrongly moved into the past.

``expected_expiration_time``: NOT A REPLACEMENT, BUT A TIE-BREAK ON PADS (#2644,
CAL-P1127). It is a PREDICTION made before the event. On the settled cohort it
scores worse than ``close_time`` (34/49 vs 39/49) because it is the date Kalshi
*guessed*, not the date trading stopped — so it never displaces a real close, and
the paragraph above stands unchanged.

What that measurement does NOT cover is the case where ``close_time`` is not a
real close either. When ``close_max == expiration_max`` the venue has sent the
same backstop twice, and preferring "the close" is a preference between a pad and
the same pad; the estimate is then the only date in the row with an opinion about
when the thing happens. That is #2644's defect — ``KXSB-27`` stores 2029-02-13
while the venue expects 2027-02-14 — and :func:`derive_resolution_window` now
resolves it, gated to that case and to ``min()`` so the estimate can only pull a
date EARLIER (13 measured markets have an estimate that is LATER, and a blanket
preference would move those the wrong way).

The gate is what makes this safe rather than merely tested: a row with a genuine
close cannot move, so #1818's 39/49 is untouched STRUCTURALLY, not just on the
sample that was measured. ``ResolutionWindow.used_expected_expiration`` reports
where it fired.

WHY NOT ``settlement_ts``. CAL-P061 named it "the truth", and it is — where it
exists. Measured on this population it is ``None`` on the finalized
``KXWTASETWINNER`` markets that motivated #2660, so a rail built on it would no-op
on the very rows it was written for. ``close_time`` is populated on 100% of them.

THE RESIDUAL, NAMED RATHER THAN ROUNDED AWAY. 10 of the 49 settled markets have a
``close_time`` that is still in the future — Kalshi finalized them EARLY, before
scheduled close. No date field can reach those; only venue ``status`` can, which is
``_backfill_from_settled_events``'s job (gotcha #33). This fix is 80% of the
cohort, not 100%, and must not be reported as the whole of #1818.

**AMENDMENT, CAL-P1019 / #2722.** That residual now has a second reader here:
:func:`derive_venue_settlement`. The same payload this module reads for dates
carries the venue's ``status`` per leg, and the sweep was discarding it — so a
market Kalshi had already finalised kept ``status='open'`` in our rows and went on
renting a dead last-trade price as a live probability (#2660's card). Reading it
costs no extra venue call and writes no grade. It does not retire
``_backfill_from_settled_events``, which enumerates settled events series by
series; it is the second, non-date-gated way in.

NO DATA LOSS. The backstop keeps its own column (``FuturesMarket.expiration_time``),
so every consumer that genuinely wants "the last date this could possibly resolve"
still has it, and the 421/421 provenance reproduction in CAL-P061 stays checkable.

BLAST RADIUS, STATED BECAUSE IT IS REAL. ``resolution_date`` moves EARLIER by a
median of 7.06 days on the settled cohort (p90 27.9, max 361.6). Consumers that do
retention arithmetic on it — ``app/tasks/kalshi_cliff.py`` against
``PROVABLY_PURGED_AGE_DAYS``/``AT_RISK_AGE_DAYS`` — will therefore see these markets
as OLDER than they did. That is a correction, not a regression: Kalshi's retention
clock runs from settlement, and the backstop date made every settled market look
younger than it was, so the at-risk warning fired late. It is still a behaviour
change and is guarded in ``tests/test_kalshi_resolution_window_989.py``.

Pure module: no DB, no network, no implicit clock. Every input is a parameter, so
no test here can be turned green or red by the wall clock (gotcha #44).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Mapping, Optional, Protocol, Sequence


class _HasWindow(Protocol):
    """The fields this derivation reads off a Kalshi sub-market.

    ``expected_expiration_time`` (#2644) is read through :func:`getattr` with a
    ``None`` default rather than as a hard attribute access. That is deliberate
    and not defensive clutter: a caller that has not been taught the field —
    an older fake, a partial leg built from a payload that predates it — keeps
    exactly its previous behaviour instead of raising. Absence means "no
    opinion", which is the same thing the venue omitting the field means.
    """

    close_time: Optional[datetime]
    expiration_time: Optional[datetime]
    expected_expiration_time: Optional[datetime]


@dataclass(frozen=True)
class ResolutionWindow:
    """What the poller should store for one Kalshi event.

    ``resolution_date`` is the user-facing "when does this resolve" and the column
    every ``past resolution_date`` predicate reads. ``expiration_time`` is the
    venue's legal backstop, preserved so nothing that wanted it has to guess.
    """

    #: ``max(close_time)`` — when trading actually stops. Falls back to the
    #: backstop when the venue sent no ``close_time`` at all.
    resolution_date: Optional[datetime]

    #: ``max(expiration_time)`` — exactly what ``resolution_date`` used to hold.
    expiration_time: Optional[datetime]

    #: True when the fallback fired, i.e. this event carried no ``close_time`` on
    #: any sub-market and the value is still a backstop. Callers that want to
    #: count how much of the population the fix could not improve read this
    #: rather than re-deriving it by comparing the two dates (which cannot
    #: distinguish "fell back" from "close == expiration", 73% of active rows).
    used_expiration_fallback: bool

    #: True when #2644 fired: ``close_time`` was itself a pad (equal to the
    #: backstop) and the venue's ``expected_expiration_time`` was earlier, so
    #: ``resolution_date`` is the venue's estimate rather than either stored
    #: date. Exposed for the same reason as ``used_expiration_fallback`` — a
    #: census counting this ship's reach must not re-derive it by comparing
    #: dates, which cannot tell "the estimate won" from "the venue moved the
    #: close". Defaulted so every existing construction site stays valid.
    used_expected_expiration: bool = False

    #: True when #2644's gate matched (a pad close and an earlier estimate) but
    #: the caller named the event a single contest, so the estimate was NOT
    #: taken (#8586). Exposed so the refusal is countable, not inferred.
    declined_expected_for_single_contest: bool = False


#: The venue statuses that mean "Kalshi says this market is over".
#:
#: CAL-P1019 / #2722 — THE RESIDUAL NAMED ABOVE, ANSWERED. The 10 of 49 settled
#: markets whose ``close_time`` is still in the future cannot be reached by any
#: date field, only by the venue's own ``status``. That status arrives on the
#: SAME payload this module already reads for dates
#: (``/events/{ticker}?with_nested_markets=true``) and was being discarded.
#:
#: MEASURED SHAPE, live public Kalshi API 2026-09-05 (``/events?status=settled``,
#: nested markets), e.g. ``KXG7LEADEROUT-45JAN01-MCAR``::
#:
#:     status "finalized", result "no",
#:     close_time 2026-07-20T14:22:46Z, expiration_time 2045-01-01T15:00:00Z
#:
#: WHY ONLY THESE TWO WORDS. ``settled`` and ``finalized`` are the venue's
#: terminal states — the market is over and Kalshi has said what happened.
#: ``closed`` is deliberately NOT here: it means trading stopped with the result
#: still pending, and our ``status='resolved'`` is the gate a dozen grading and
#: calibration queries read (``fm.status = 'resolved'`` appears 14 times in
#: ``backfill_winners.py`` alone), so admitting a pending market would open those
#: paths on a market with nothing to grade. ``determined`` is excluded for the
#: same reason: payouts are not final and the venue may still move it.
VENUE_SETTLED_STATUSES = frozenset({"settled", "finalized"})

#: Legs the venue LISTS but is not trading — and which therefore never become
#: terminal. #5024. ``inactive`` is a real, common listing state, not an anomaly:
#: ``kalshi_market_status``'s measured table counts 622 of ~2,000 nested markets
#: on 2026-08-13, and it carries no ``result`` and keeps the backstop
#: ``close_time`` forever.
#:
#: A dormant leg is not a PENDING leg, and the difference is the whole of #5024.
#: Counting it against "every leg is terminal" does not delay a settlement by one
#: sweep — it withholds it PERMANENTLY, because nothing the venue will ever do
#: makes that leg terminal. Measured on production 2026-09-11 02:5xZ, live SF@LAR:
#: ``KXNFLFIRSTTD-26SEP10SFLAR`` 26 ``finalized`` + 5 ``inactive``,
#: ``KXNFLTEAMFIRSTTD-…-LAR`` 12 + 7, ``…-SF`` 11 + 4. All three were decided
#: (Kyren Williams' touchdown, venue ``result='yes'``, ``settlement_ts``
#: 01:22:33Z) and all three would have stayed ``open`` through the final whistle
#: and every sweep after it.
VENUE_DORMANT_STATUSES = frozenset({"inactive"})

#: The venue's ``result`` words that are NOT a grade — #7035.
#:
#: Kalshi settles a leg on ``yes`` or ``no``. ``scalar`` is what it writes when
#: the question was retired at a fair price instead of decided, and the ticker's
#: own ``rules_secondary`` says when that happens: *"If the game is cancelled or
#: rescheduled to over 48 hours away, the market will resolve to a fair price."*
#:
#: MEASURED AT THE VENUE 2026-09-22 (notice 26 — series read, not our mirror).
#: ``KXLALIGAGAME-26SEP16LEVATH``, the Levante v Athletic fixture postponed from
#: Sep 16 to Oct 21, is three legs, every one ``finalized`` with
#: ``result='scalar'`` — settling $0.29 / $0.43 / $0.28, which sums to 1.00
#: because each leg paid its own last trading price. The played control
#: ``KXBUNDESLIGASCORE-26SEP12SCFBMG`` is 30 ``finalized`` legs carrying
#: ``yes``/``no``. That is the whole discriminator, and it is the venue's word
#: rather than an inference from our own grading state.
#:
#: THE EMPTY STRING IS HERE AND ``None`` IS NOT. An empty ``result`` on a
#: terminal leg is the venue declining to name an outcome, which is the same
#: fact ``scalar`` states. A MISSING key is a different thing — we did not read
#: it — and :func:`derive_venue_void` refuses on it rather than guessing.
VENUE_UNGRADED_RESULTS = frozenset({"", "scalar"})


#: The ``market_metadata`` key the void capture stamps, and the ONLY name any
#: reader of that fact may spell — #7035.
#:
#: WHY A CONSTANT IN THIS MODULE AND NOT A LITERAL AT EACH END. The capture
#: (``kalshi_resolution_sweep.VOID_UPDATE_SQL``) writes the fact and the
#: retirement arm (``espn_sync``'s venue-void door) reads it, and the two sit in
#: different task modules that import nothing from each other. A literal at each
#: end is a contract enforced by nobody: rename it on the writer and the reader
#: goes on selecting zero rows forever, green, with no test able to see it. This
#: module is the one both ends already depend on for the void vocabulary, it
#: imports only the standard library, and so it is where the name lives.
#:
#: 🔴 IT IS STAMPED AS A JSON BOOLEAN, AND THE RETIREMENT READER TAKES IT IN
#: PYTHON RATHER THAN IN SQL. ``jsonb_build_object('venue_voided', true)`` stores
#: boolean ``true``, so ``market_metadata->>'venue_voided'`` yields the STRING
#: ``'true'`` — a reader that writes ``= true`` gets an operator error, and one
#: that writes ``->>`` at all is writing Postgres-only SQL into a query whose
#: band guards execute against ``sqlite://``. The consumer therefore loads the
#: event's markets and tests ``(md or {}).get(KEY) is True`` in Python, which is
#: dialect-free and round-trips the boolean as a boolean. Its screen is plain
#: columns and returns 30 rows on production, so there is no cost to paying for
#: the portability.
VENUE_VOIDED_METADATA_KEY = "venue_voided"

#: The negative half — "we asked the venue and it named a result". Named here
#: for the same reason, and read by the capture's own idempotency screen.
VENUE_VOID_CHECKED_METADATA_KEY = "venue_void_checked_at"

#: The two ``futures_markets`` column values that say "this is a Kalshi leg the
#: venue has finished with" — the pair the void capture selects on and the pair
#: the retirement screen must select on to reach the same rows.
#:
#: Named for :data:`VENUE_VOIDED_METADATA_KEY`'s reason and one step further: the
#: capture spells them inside a SQL string literal where no importer can see
#: them, so the binding guard asserts that string CONTAINS these values. That is
#: a check that can fail in both directions — rename the constant, or retune the
#: capture's screen, and the guard reddens — which a literal at each end is not.
KALSHI_MARKET_SOURCE = "kalshi"
KALSHI_RESOLVED_STATUS = "resolved"


@dataclass(frozen=True)
class VenueSettlement:
    """Whether the VENUE considers one event over. A status read, never a grade.

    This carries no winner, no result and no price on purpose. Moving a date and
    a grade in one pass is how #1852 happened, and #2722 restates the line for
    this ship: whatever fixes it writes ``status``, and must still not write
    grades. The caller therefore has nothing here it could accidentally grade
    with.
    """

    #: True only when the event has legs and EVERY leg is terminal at the venue.
    settled: bool

    #: How many legs the venue sent, and how many of them are terminal. Reported
    #: so a partially-settled event is legible as a real, expected state rather
    #: than as a failed read.
    legs_total: int
    legs_settled: int

    #: Which of the four outcomes this was, in one word, for the run's report.
    reason: str


def derive_venue_settlement(statuses: Sequence[Optional[str]]) -> VenueSettlement:
    """Read the venue's settlement fact off one event's leg statuses.

    ``statuses`` is ``[m.get("status") for m in event["markets"]]`` — strings,
    not dicts, so this module stays free of the payload's shape and a guard can
    state its cases in four words each.

    ALL legs must be terminal. An event is one row for us
    (``futures_markets.external_id`` is the event ticker) but many markets at the
    venue, and a Kalshi event can finalise leg by leg — a tennis set-winner event
    settles its first-set leg while the match is still running. Flipping the row
    on the first terminal leg would mark a live market over, which is the same
    class of defect as #2351 (one leg's answer written to every sibling), read
    from the other direction.

    An unreadable status is not a settlement. A missing or unknown word answers
    ``False`` rather than being treated as "probably over": the cost of waiting
    one more sweep is a day, and the cost of being wrong is a live market showing
    as resolved.

    A DORMANT LEG IS NOT A PENDING LEG — #5024, and the one amendment to "ALL
    legs must be terminal" above. ``inactive`` legs never become terminal (see
    :data:`VENUE_DORMANT_STATUSES`), so the original reading does not make the
    answer late, it makes it unreachable. The amended test is "no leg is still
    PENDING", and it is deliberately gated on ``settled_legs`` being non-zero:
    an event of nothing but dormant legs has told us nothing and still answers
    ``False`` through ``open_at_venue``. The tennis case the paragraph above
    protects is untouched, because a set-winner event whose match is still
    running has ``active`` legs, and an ``active`` leg is pending.
    """
    legs = [(s or "").strip().lower() for s in statuses]
    if not legs:
        # 200-with-no-markets. Gotcha #53: an empty list is a response shape, not
        # a fact about settlement.
        return VenueSettlement(False, 0, 0, "no_legs")

    settled_legs = sum(1 for s in legs if s in VENUE_SETTLED_STATUSES)
    if any(not s for s in legs):
        return VenueSettlement(False, len(legs), settled_legs, "status_absent")
    dormant_legs = sum(1 for s in legs if s in VENUE_DORMANT_STATUSES)
    pending_legs = len(legs) - settled_legs - dormant_legs
    if settled_legs and not pending_legs:
        # Reported apart from a clean sweep so the dormant population stays
        # visible: this is the branch that used to be unreachable, and a run
        # that leans on it should be countable without re-deriving why.
        reason = "settled" if not dormant_legs else "settled_past_dormant_legs"
        return VenueSettlement(True, len(legs), settled_legs, reason)
    if settled_legs:
        return VenueSettlement(False, len(legs), settled_legs, "partially_settled")
    return VenueSettlement(False, len(legs), settled_legs, "open_at_venue")


@dataclass(frozen=True)
class VenueVoid:
    """Did the venue settle this event WITHOUT grading any leg? (#7035)

    A companion to :class:`VenueSettlement` rather than a field on it. That
    class says in its own docstring that it "carries no winner, no result and
    no price on purpose", and the reason (#1852: moving a date and a grade in
    one pass) is still good. This is a THIRD question — not "is it over" and not
    "who won", but "did the venue decline to say" — so it gets its own type and
    the older one comes out byte-identical.

    🔴 WHY THE VENUE'S WORD AND NOT OUR OWN GRADING STATE. The obvious cheaper
    reading is "every family ``resolved`` and no ``futures_outcomes`` leg
    graded", which needs no venue read at all. MEASURED ON PRODUCTION
    2026-09-22, ``suspended`` past events carrying Kalshi families over 14 days:
    1,434 are resolved-and-graded, 77 are resolved-and-ungraded — but the
    ungraded FRACTION falls with age, 10.8% under 24h, 5.6% at 1-3d, 4.5% at
    3-7d, 2.5% past a week. A stable void population would not decay like that;
    a grading LAG does exactly this. So our own grading state confounds "the
    venue voided it" with "we have not got to it yet", and the confound is
    largest on the freshest rows, which are the ones a reader is looking at.
    The venue's ``result`` has no such lag: it is ``scalar`` the moment the leg
    is ``finalized``.
    """

    #: True only when the event is terminal at the venue AND not one leg of it
    #: carries a yes/no. Never true on a partially-settled or still-open event:
    #: a void is not knowable until the venue has finished.
    voided: bool

    #: How many legs the venue sent, and how many carry a real yes/no grade.
    #: Reported so "nothing graded yet" stays legible next to "nothing to grade".
    legs_total: int
    legs_graded: int

    #: Which branch answered, in one word, for the run's report.
    reason: str


def derive_venue_void(
    statuses: Sequence[Optional[str]],
    results: Sequence[Optional[str]],
) -> VenueVoid:
    """Read "the venue settled this and graded nothing" off one event's legs.

    Two parallel sequences rather than the payload's dicts, for the reason
    :func:`derive_venue_settlement` gives: this module stays free of the
    payload's shape and a guard can state its cases in a few words each. The
    caller zips them off the same ``event["markets"]`` list, so they are the
    same legs in the same order by construction.

    FOUR REFUSALS, ALL FAIL-CLOSED, because the cost of being wrong here is
    hiding a real match a reader is waiting on:

    * a length mismatch answers ``mismatched_inputs`` — the two sequences did
      not come off one payload and nothing below them can be trusted;
    * an event the venue has not finished answers ``not_settled``. The
      settlement question is delegated to :func:`derive_venue_settlement`
      outright rather than re-derived, so "every leg terminal" cannot come to
      mean two different things in one module;
    * a MISSING result on a terminal leg answers ``result_absent``. ``None`` is
      "we did not read it", which is not the same fact as the venue declining
      to name an outcome (see :data:`VENUE_UNGRADED_RESULTS`);
    * any leg carrying a yes/no answers ``graded`` — one graded leg is enough to
      prove the event was decided, however many of its siblings were not.

    A DORMANT LEG CARRIES NO RESULT AND MUST NOT COUNT AS EVIDENCE EITHER WAY.
    :data:`VENUE_DORMANT_STATUSES` legs are listed but never traded and
    ``kalshi_market_status``'s measured table has them carrying no ``result``
    forever, so counting one as "ungraded" would let a dormant leg vote for a
    void. They are dropped before the result test, exactly as #5024 drops them
    before the terminal test, and an event of nothing BUT dormant legs is
    refused by the settlement question above.
    """
    statuses = list(statuses)
    results = list(results)
    if len(statuses) != len(results):
        return VenueVoid(False, len(statuses), 0, "mismatched_inputs")

    settlement = derive_venue_settlement(statuses)
    if not settlement.settled:
        return VenueVoid(False, settlement.legs_total, 0, "not_settled")

    terminal = [
        result
        for status, result in zip(statuses, results)
        if (status or "").strip().lower() not in VENUE_DORMANT_STATUSES
    ]
    if any(result is None for result in terminal):
        return VenueVoid(False, settlement.legs_total, 0, "result_absent")

    words = [(result or "").strip().lower() for result in terminal]
    graded = [word for word in words if word not in VENUE_UNGRADED_RESULTS]
    if graded:
        return VenueVoid(False, settlement.legs_total, len(graded), "graded")
    return VenueVoid(True, settlement.legs_total, 0, "voided_ungraded")


def venue_backstop(leg: Mapping[str, Any]) -> Any:
    """One venue leg's raw legal backstop, under whichever name the venue sends.

    #12540. Kalshi stopped sending ``expiration_time``: read live on 2026-12-23,
    0 of 1,731 open legs carried it and every one carried
    ``latest_expiration_time``, the same instant (CAL-P061, module docstring).
    Read as absent, the pad gate in :func:`derive_resolution_window` can never
    fire, and every championship future goes back to its last legal day: the
    Super Bowl, NBA, NHL and MLB titles of 2027 all to 2029.
    """
    return leg.get("expiration_time") or leg.get("latest_expiration_time")


def _max_or_none(values: Iterable[Optional[datetime]]) -> Optional[datetime]:
    present = [v for v in values if v is not None]
    return max(present) if present else None


def derive_resolution_window(
    markets: Sequence[_HasWindow], *, single_contest: bool = False
) -> ResolutionWindow:
    """Derive ``(resolution_date, expiration_time)`` for one Kalshi event.

    ``markets`` is the event's sub-market list. Both aggregations use ``max()``
    across sub-markets: an event resolves when its LAST leg does, which is the
    same aggregation the poller has always used for the backstop, so the
    preserved ``expiration_time`` column reproduces the old ``resolution_date``
    value exactly (CAL-P061's 421/421 stays checkable).

    Falls back to the backstop only when NO sub-market carries a ``close_time``.
    A partial event — some legs with a close, some without — uses the max over
    the legs that have one, because a missing ``close_time`` is an absent field,
    not an assertion that the leg runs forever.

    #2644 — THE PAD-ONLY PREFERENCE, AND WHY IT IS GATED THIS TIGHTLY. The
    module docstring above records why ``expected_expiration_time`` is NOT a
    general replacement for ``close_time``: it is the date Kalshi *guessed*, and
    on the settled cohort it scores 34/49 against ``close_time``'s 39/49. That
    finding is not overturned here, it is *scoped*. It was measured across the
    whole cohort, where ``close_time`` is usually a real close — and where a
    real close exists, this function still takes it, unchanged.

    The case #2644 is about is the one where ``close_time`` is not a real close
    at all. When ``close_max == expiration_max`` the venue has sent the same
    backstop twice and neither date is a trading fact, so "prefer the close" is
    a preference between a pad and the same pad. Venue-read 2026-09-12::

        event          close_max     expiration_max   expected_max
        KXWTA-26USO    2026-09-27    2026-09-27       2026-09-13
        KXSB-27        2029-02-13    2029-02-13       2027-02-14

    Both are pads; the estimate is the only date in the row with an opinion
    about when the thing happens. That is why the card said a US Open market
    resolves at the end of September and a 2027 Super Bowl future resolves in
    2029.

    ``min(...)`` AND NEVER A BLANKET PREFERENCE. On 13 measured markets the
    estimate is LATER than what we store; taking it unconditionally would push
    those the wrong way, so the estimate can only ever pull the date EARLIER.
    Combined with the pad-only gate this makes the change monotone: no row moves
    later, and no row with a genuine close moves at all — which is the property
    that leaves #1818's 39/49 structurally untouched rather than merely
    measured-untouched.

    An absent estimate is "no opinion" and changes nothing (gotcha #53: absence
    is not a value).

    #8586 — NOT FOR A SINGLE CONTEST. For one match, fight or game on a dated
    ticker the venue's estimate is the START, not the end. Venue-read
    2026-09-25 09:00Z, ``KXATPMATCH-26SEP25MEDROY`` while the match was live::

        status active   result ''   close 2026-10-09T05:00Z (== expiration)
        expected_expiration 2026-09-25T08:00Z   (the scheduled start)

    Taking ``min()`` stored the start as ``resolution_date`` and
    ``mark_resolved_futures`` resolved the market 16 minutes into play, so the
    event page lost its only price (11 markets that day, 51 on 9/20). The
    caller passes ``single_contest=True`` for game and dated-fixture tickers;
    they keep the pad, exactly as before #2644, and settle on the venue's own
    status (:func:`derive_venue_settlement`) — the event graph, not a date,
    knows when a match is over. Futures (``KXSB-27``, ``KXWTA-26USO``) are
    unchanged.
    """
    close_max = _max_or_none(m.close_time for m in markets)
    expiration_max = _max_or_none(m.expiration_time for m in markets)

    if close_max is None:
        return ResolutionWindow(
            resolution_date=expiration_max,
            expiration_time=expiration_max,
            used_expiration_fallback=True,
        )

    # Read tolerantly — see `_HasWindow`. A leg that predates this field keeps
    # the pre-#2644 behaviour rather than raising.
    expected_max = _max_or_none(
        getattr(m, "expected_expiration_time", None) for m in markets
    )

    if (
        expiration_max is not None
        and close_max == expiration_max
        and expected_max is not None
        and expected_max < close_max
    ):
        if single_contest:
            return ResolutionWindow(
                resolution_date=close_max,
                expiration_time=expiration_max,
                used_expiration_fallback=False,
                declined_expected_for_single_contest=True,
            )
        return ResolutionWindow(
            resolution_date=expected_max,
            expiration_time=expiration_max,
            used_expiration_fallback=False,
            used_expected_expiration=True,
        )

    return ResolutionWindow(
        resolution_date=close_max,
        expiration_time=expiration_max,
        used_expiration_fallback=False,
    )
