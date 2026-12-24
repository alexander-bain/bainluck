"""
Prediction market → Event matching task.

Periodically scans futures_markets from Kalshi and Polymarket to:
1. Detect game-level binary markets (moneyline-style outcomes)
2. Match them to Event records by team name + commence_time
3. Auto-create Event records when The Odds API doesn't cover a sport (e.g., Olympics)
4. Write win_prob_snapshots so they appear as trend lines on OddsChart

Runs after Kalshi (:45) and Polymarket (:15) polling to pick up fresh data.
"""

import json
import logging
import os
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from typing import Any, Optional

from sqlalchemy import select, or_, and_, func, delete, case, cast, update, text, bindparam, String
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import defer, joinedload
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.orm.attributes import set_committed_value

from app.tasks.base import get_task_session
from app.utils.event_completion import (
    KALSHI_TICKER_TIME_COMMENCE_SOURCE,
    POLYMARKET_VENUE_COMMENCE_SOURCE,
    RETIRED_STATUSES,
    TICKER_DERIVED_COMMENCE_SOURCE,
    commence_time_is_a_reported_start,
    is_retired_event_status,
)
from app.utils.sport_keys import (
    KALSHI_TICKER_TO_SPORT_KEY,
    is_kalshi_shadowed_futures_ticker,
    is_season_variant,
    league_identity,
)
from app.utils.kalshi_occurrence_start import (
    KALSHI_OCCURRENCE_TIMED_SOURCES,
    kalshi_game_scale_commence,
)
from app.utils.event_twin_fold import (  # #7904/#9686, the catch-all shadow arm
    CATCHALL_SHADOW_KICKOFF_DRIFT,
    _catchall_sport_prefix,
)
from app.utils.futures_liveness import KALSHI_BOOK_SILENT_SQL
from app.utils.blend_prune_trail import (  # #9051, durable prune attribution
    TRAIL_DEADLINE_BUDGET_S,
    record_blend_prunes,
)
from app.utils.venue_club_spellings import venue_spellings_of  # #8100
from app.utils.polymarket_empty_book import (  # #9083, the pregame pin's book guard
    POLYMARKET_BOOKMAKER,
    is_empty_polymarket_book,
)
from app.utils.feed_market_quality import (  # #6676, the two-minute beat's third writer
    is_bidless_empty_book_midpoint,
    is_empty_book_midpoint,
    is_fabricated_midpoint,
)
from app.tasks.event_chart_backfill import strip_leg_suffix  # #9083, the pin's pair key
from app.utils.prediction_market_matching import (
    is_game_level_market,
    _KALSHI_GAME_TICKER_PREFIXES,
    get_sport_prefix_from_ticker,
    _TICKER_TO_SPORT_PREFIX,
    extract_matchup,
    esports_winner_matchup_name,
    extract_matchup_with_ticker_fallback,
    matchup_for_link_search,
    extract_teams_from_ticker,
    extract_game_date_from_ticker,
    extract_ticker_fragments,
    _score_fragment_match,
    match_teams_to_event,
    find_moneyline_outcome,
    feeds_win_prob_blend,
    is_combat_fight_ticker,
    is_kalshi_match_segment_ticker,
    is_kalshi_tennis_match_ticker,
    kalshi_contract_name_matchup,
    _fuzzy_team_match,
    _names_both_sides,
    _doubles_pair_match,
    pair_shape,
    _expand_team_search_terms,
    _SPORT_CATEGORY_TO_KEY_PREFIX,
    auto_create_sport_key_from_category,
    MAX_TIME_DELTA,
    MAX_PAST_GAME_DELTA,
)
from app.utils.live_blend import (
    MarketOutcomes as _LiveBlendGroup,
    admissible_as_blend_speaker,
    admissible_speakers_are_all_settled,
    admissible_speakers_are_settled_without_result,
    admissible_speakers_are_unobserved_since_kickoff,
    admissible_speakers_can_never_price_a_side,
    compute_source_home_probability as _compute_source_home_probability,
    count_admissible_speakers,
    has_proven_home_orientation,
    select_primary_market as _select_primary_market,
)
from app.utils.venue_competition import (
    POLYMARKET_EVENT_SLUG_KEY,
    POLYMARKET_LEAGUE_CODES,
    polymarket_league_code,
    venue_named_league,
    venue_named_sport_family,
    venue_refuses_placement,
)
from app.utils import match_receipts as _receipts
from app.utils import matcher_pass_runs as _pass_runs
from app.utils.match_receipts import (
    CandidateTrace,
    MatchReceipt,
    flush_receipts,
    verify_links_are_durable,
)

logger = logging.getLogger(__name__)

# #195: how far ahead of commence the live poller pins THE SCRIPT pregame mark.
# The poll already covers scheduled events within +3h; the mark is captured only
# in the final window before (or after) commence so it reflects the settled
# pregame consensus rather than a stale hours-out price.
_PREGAME_MARK_LEAD_MINUTES = 15


def _pregame_pin_outcome_probs(
    market_source, outcomes, fresh_books=None, unpriced_reads=None
) -> tuple[dict, int]:
    """The per-outcome numbers a pregame pin may hold, and how many legs it refused.

    #9083: a Polymarket leg whose current book is empty (no bid above a tick, no
    ask below a dollar less a tick) is not a price, so it is left out of the pin.
    Its number there is a 1c/99c dust trade, and it is the same book that printed
    "Turner's 1+ hits + runs + rbis was marked 1% — and it hit" when Phase 0c
    promoted it into the opening. The pin outranks the opening in
    `_resolve_pregame_mark` and stores no book, so neither the route nor the rail
    can refuse it after it is written. The writer is the only place to refuse it.

    A refused leg is left out, not zeroed. The reader then falls back to that
    leg's opening, which Phase 0c now guards with the same rule. When every leg
    is refused, the pin is not written this poll, and a later pregame poll can
    still pin the market once its book fills.

    WHICH BOOK (CERT-3639). ``fresh_books`` maps outcome id to the (bid, ask) this
    poll's venue read reported, with an omitted side as None. It wins over the
    stored ``current_yes_bid``/``current_yes_ask``, because the poller keeps the
    last reported side when a read omits one: a leg whose book just went from a
    0.61 bid to no bid / 1.00 ask / 0.01 trade still carries 0.61 on the row. A
    leg this poll did not read is judged on its stored columns, the only
    evidence there is.

    READ BUT NOT PRICED (after-check RED, 2026-09-27 14:04Z). ``unpriced_reads``
    holds the legs this poll read and then declined to price: no trade and no
    bid, a price outside (0, 1), or a phantom midpoint. Such a leg's
    ``current_probability`` is whatever an older poll wrote, so it is left out
    whatever its book says. The specimen: market 61230222 ("CF Sant Rafel
    (-2.5)") was pinned at 0.495 at 13:51Z from a row last priced 2026-09-17,
    with 0.01/0.99 stored. The poll's read had no bid and no trade, so the
    poller declined it, and its fresh book was not empty by the tick rule, so
    the check above let the ten-day-old number through.

    A MIDPOINT OF A BOOK THAT BOUNDS NOTHING (discover, 2026-10-04 04:16Z). The
    two arms above reach only the legs this poll READ, and the poll reads a leg
    by its bare condition id. Split-token legs (``<conditionId>_yes`` /
    ``_no``) are never read here, and they are 14,524 of the 14,801 Polymarket
    markets pinned in the 30 hours to 04:30Z, so for nearly every pin the only
    evidence is the stored row. The specimen: market 63865773 "Manny Machado:
    Home Runs O/U 1.5" was pinned 0.485 / 0.515 at 00:18:43Z from its one and
    only write, at creation 26 hours earlier: Over bid NULL / ask 0.98, no
    trade. The tick rule calls a 98c ask a quote, so the pin kept it, and the
    settled page printed "2+ home runs marked 48% → MISS" beside a 1+ rung
    pinned at 0.075. So a Polymarket leg whose price sits on the midpoint of a
    book that bounds nothing is refused too. The predicates are #5247's and
    #8916's (``is_empty_book_midpoint``, ``is_bidless_empty_book_midpoint``),
    with their measured constants, and they are imported, not restated. A
    bid-less longshot (ask 0.15 → 0.075, the same capture's 1+ rung) is
    unreachable by their arithmetic and stays in the pin.

    ONE REFUSED LEG REFUSES ITS TWIN. The Under's row is the same book read from
    the other token (bid 0.02 / no ask, 0.515), and neither predicate reads an
    ask-less leg, so judged alone it would survive and print "Under 52%". Legs
    sharing a condition id (``strip_leg_suffix``) are one book, so a midpoint
    refusal on either takes both, the ANY quantifier ``bout_price_is_supported``
    states for the same reason. Legs on different condition ids (a field's
    rungs) are separate books and are judged alone.

    Scope follows the rule's own: Polymarket only (CERT-2508's reason, the
    predicate is venue policy), and a leg with no recorded book is not refused.
    """
    refuse_empty = market_source == POLYMARKET_BOOKMAKER
    fresh_books = fresh_books or {}
    unpriced_reads = unpriced_reads or set()
    kept: list = []
    refused = 0
    midpoint_books: set = set()
    for o in outcomes:
        if o.current_probability is None:
            continue
        if refuse_empty:
            if o.id in unpriced_reads:
                refused += 1
                continue
            if o.id in fresh_books:
                bid, ask = fresh_books[o.id]
            else:
                bid = None if o.current_yes_bid is None else float(o.current_yes_bid)
                ask = None if o.current_yes_ask is None else float(o.current_yes_ask)
            if is_empty_polymarket_book(bid, ask):
                refused += 1
                continue
            prob = float(o.current_probability)
            if is_empty_book_midpoint(prob, bid, ask) or is_bidless_empty_book_midpoint(
                prob, bid, ask
            ):
                refused += 1
                midpoint_books.add(_pin_book_key(o))
                continue
        kept.append(o)
    probs: dict = {}
    for o in kept:
        if refuse_empty and _pin_book_key(o) in midpoint_books:
            refused += 1
            continue
        probs[str(o.id)] = round(float(o.current_probability), 6)
    return probs, refused


def _pin_book_key(outcome):
    """The book a pinned leg is read from: its condition id, both tokens alike.

    A leg with no external id is its own book, keyed on its row id, so it can
    never take a sibling with it.
    """
    external_id = getattr(outcome, "external_id", None)
    if not external_id:
        return ("row", outcome.id)
    return ("book", strip_leg_suffix(external_id))


# live/035: the cadence floor this 120s poll enforces on a LIVE event's chart.
# The WS fast lane (`live_blend_refresh`, 45s worst case) is the primary
# guarantee; this is the backstop for the sources and dynos it does not cover,
# so it is derived from the poll's OWN 120s period rather than from the WS one.
# 60s here would be observed 180s late — see `live_blend_refresh.heartbeat_deadline`
# for why a deadline must be the target minus the sampling period.
_LIVE_SNAPSHOT_HEARTBEAT_S = 60.0

# ── Matching receipts (#2705) ───────────────────────────────────────────────
# Group/container rows: a parent describes a set of sub-markets, and it is the
# SUB-markets that attach to an event (see the group_id propagation in
# _try_link_market). Recording the parent as "parent_row" rather than letting it
# fall through to "not_game_level" keeps the not-game-level bucket meaning what
# it says — a futures/award/prop market — so the reconciliation job's counts are
# about matching and not about row kinds.
_PARENT_GROUP_TYPES = frozenset({
    "polymarket_event", "kalshi_event", "negrisk",
})

# The candidate probe (the query that separates "no such event exists" from
# "the event exists but sits outside the window we searched") is one extra
# ILIKE per FAILED attempt. Failures are the majority of the population, so it
# is bounded two ways: a wide-but-indexed commence_time bracket, and a floor on
# the task's remaining time. When the floor is hit the receipt says so rather
# than silently reporting the weaker reason as if it had been checked.
_PROBE_PAST_DAYS = 45
_PROBE_FUTURE_DAYS = 120
_PROBE_MIN_SECONDS_REMAINING = 90
# How many rows either probe arm may return. It is a bound on EVIDENCE, never on
# the answer: the covering arm filters to rows carrying the whole matchup before
# the LIMIT applies, so what survives the cut is what the question asked for. It
# was the opposite before — a broad OR ordered by commence_time, cut at 5, with
# `covering_hits` counted over whatever the cut happened to leave (103 of 109
# live NCAAF rejects filled it exactly, CERT-810). When the broad arm is the one
# that ran and it fills up, the receipt now records `saturated`.
_PROBE_LIMIT = 5

# The whole cycle's wall-clock budget. Every floor and yield point below is
# carved out of it, so it is a module constant rather than a local: a harness
# that charges a fake clock has to charge the SAME budget production runs on,
# and a test that copies the number is a test that can quietly stop describing
# the task (CERT-837 follow-up).
#
# #14183: 780 -> 690. The task is told to stop at 840 seconds. Whatever is under
# way when the budget is spent still has to finish (one statement, one market, the
# receipts, the check-in), and 60 seconds were not enough for that on a busy week:
# on Dec 13-14 and from Dec 21, 2026 nearly every pass was cut off at the limit, so
# its last steps were lost and it never checked in. All 90 seconds come out of
# Pass 1, the re-read of markets tried 15 minutes ago; every later share is counted
# from the END of the budget and keeps its size.
_TIME_BUDGET_SECONDS = 690

# Phase 1 Pass 3 — the backlog sweep that makes "never attempted" impossible.
# Pass 2 orders by updated_at DESC and takes the top `limit` rows, so an older
# ingest wave behind 21k unlinked markets is never reached: measured 2026-09-02,
# all three zero-link US Open Polymarket groups were the 8/28 wave and every
# 8/31+ group linked (ARTIFACT-M-20260902-N). This pass orders by receipt
# staleness with NULLS FIRST, so the market nobody has ever looked at is always
# at the front of the queue and no wave can starve behind a newer one.
#
# The cap is explicit and REPORTED (stats["funnel"]["backlog_dropped"]): a
# silent truncation would read as "we attempted everything" when we did not,
# which is the failure this whole pass exists to end.
_BACKLOG_SCAN_MAX = 3000
# Pass 3 runs BEFORE Phase 1.5 / the relinkers / Phase 2, and Phase 2 is the one
# that writes win_prob_snapshots — the chart line on every live card. Measured
# task cost is 337s p50 / 699s p95 against an 840s soft limit, so a sweep that
# spent the slack would push Phase 2 into `phase2_skipped_budget` and take the
# US Open charts down to buy a diagnosis. It therefore holds a hard RESERVE for
# everything downstream of it: it will not start without the reserve free, and
# it stops the moment it would eat into it.
_BACKLOG_DOWNSTREAM_RESERVE_SECONDS = 420
_BACKLOG_MIN_SECONDS_REMAINING = 480

# ── The upstream passes yield above Pass 3's floor (CERT-817 repair) ────────
# THIS IS WHY PASS 3 HAD STILL NEVER RUN. Passes 1 and 2 both looped until only
# 120s of the 780s budget remained, and Pass 3 refuses to start below 480s — so
# on any cycle with enough work to fill the budget, Pass 3 was unreachable no
# matter what it was ordered by. #2798 cutting Pass 1's population from 138,676
# to 7,447 was necessary and NOT sufficient: at the measured ~12.5 markets/s
# that is still ~596s, leaving 184s, and Pass 3 skipped again. A floor nobody
# can reach is not a guarantee, and `backlog_skipped_budget` was the only thing
# saying so.
#
# So the two upstream passes now stand down ABOVE Pass 3's floor rather than
# running to the end of the budget. Every number is DERIVED from the floor it
# has to protect, so the four cannot drift apart the way 120 and 480 did.
#
# THIS TRADES TOTAL ATTEMPTS FOR REACH, deliberately. Pass 1 attempts fewer
# markets per cycle than it did; the ones it drops are the tail of an
# `updated_at DESC` scan that re-reads the same head every 15 minutes, and Pass
# 3 takes them never-attempted-first, which is the ship #2705 was built for and
# has never once delivered in production.
#: Slack between Pass 2 standing down and Pass 3 testing its floor, so one
#: long-running final attempt cannot push Pass 3 back under it.
_PASS3_START_CUSHION_SECONDS = 15
#: Pass 2's share. It is the smallest of the three because Pass 3 runs the same
#: `_attempt_market` over a strictly better-ordered queue.
_PASS2_SHARE_SECONDS = 60
_PASS2_YIELD_AT_SECONDS_REMAINING = (
    _BACKLOG_MIN_SECONDS_REMAINING + _PASS3_START_CUSHION_SECONDS
)
_PASS1_YIELD_AT_SECONDS_REMAINING = (
    _PASS2_YIELD_AT_SECONDS_REMAINING + _PASS2_SHARE_SECONDS
)

# The settled sweep (#2798). A settled market cannot link — the event population
# for a past date is frozen — but Pass 1 had no status predicate at all, so it
# re-attempted them forever: measured on production 2026-09-03, 7,464 of the
# 7,642 receipts written in an hour sat on `status='resolved'` rows, worst
# attempt_count 40, and the whole receipts table carried ONE phase, `pass1_ticker`
# — Passes 2 and 3 had never written a row, because Pass 1 spent the budget
# before they could start. Excluding the settled rows is therefore not a saving,
# it is what lets the rest of Phase 1 run at all.
#
# The cap exists because the exclusion must not silently re-open the "never
# attempted" hole: a market that leaves the scan says so, once, and the drain of
# the rows that left it before this shipped is bounded per run so the stamp can
# never cost a matching pass. Ordered newest-attempt-first (gotcha #41: ask what
# the ordering STARTS on) — the bus asks about the game that settled last night,
# not the 2025 ITF tail — and each stamped row is permanently excluded by the
# selection, so no ordering can starve the tail.
_SETTLED_SWEEP_MAX = 5000
_SETTLED_SWEEP_MIN_SECONDS_REMAINING = 600
# #14141 (Cut #4): run the full unlinked-resolved sweep every 6h and bound
# intervening 15-minute runs to `ix_futures_markets_settled_at` with a 2h overlap.
_SETTLED_SWEEP_STATE_KEY = "bainluck:settled_sweep:state"
_SETTLED_SWEEP_FULL_INTERVAL_S = 6 * 3600
_SETTLED_SWEEP_OVERLAP_S = 2 * 3600
_SETTLED_SWEEP_STATE_TTL_S = 8 * 3600


def _new_receipt(market, phase: str, now: datetime) -> MatchReceipt:
    """Open a receipt for one attempt. Every scanned market gets one."""
    return MatchReceipt(
        market_id=market.id,
        source=market.source,
        external_id=market.external_id,
        market_name=market.name,
        phase=phase,
        attempted_at=now,
    )


def _record_link_change(
    sink: Optional[list[MatchReceipt]], market, phase: str, now: datetime,
) -> MatchReceipt:
    """Open a receipt for a link this pass is about to END or MOVE.

    Returns the receipt whether or not ``sink`` is collecting, so the call site
    reads the same either way — ``_record_link_change(...).unlink(42)`` — and a
    caller that opted out cannot accidentally skip the ``.unlink()`` and leave
    the receipt half-built. The discarded object costs one allocation on a path
    that is already doing a database write.

    ``market`` is duck-typed: Phase 1.5 passes ORM rows and the Polymarket
    sibling arm passes result tuples, and both carry the five denormalized
    fields a receipt keeps. Never touch a relationship here — this runs inside a
    loop with rollback boundaries, and a lazy load on an expired row would turn
    bookkeeping into the thing that raises (gotcha #6).
    """
    receipt = MatchReceipt(
        market_id=market.id,
        source=market.source,
        external_id=market.external_id,
        market_name=market.name,
        phase=phase,
        attempted_at=now,
    )
    if sink is not None:
        sink.append(receipt)
    return receipt


async def _receipt_bulk_moves(
    moves: list[tuple[Optional[int], int, dict]], *, phase: str, label: str,
) -> int:
    """Receipt a set of link MOVES made by one bulk SQL pass. Never raises.

    ``moves`` is ``(from_event_id, to_event_id, market_row)``. Rows with no
    previous event are dropped: those are first attaches, which the forward
    path already receipts, and calling them moves would inflate the very census
    this exists to make trustworthy.

    Grouped by ``(from, to)`` so one merge-shaped move of a whole group is one
    round trip rather than one per market — these passes move hundreds of rows
    in a run, and the record must stay cheaper than the thing it records.
    """
    grouped: dict[tuple[int, int], list[dict]] = {}
    for from_eid, to_eid, row in moves:
        if not from_eid or from_eid == to_eid:
            continue
        grouped.setdefault((int(from_eid), int(to_eid)), []).append(row)
    if not grouped:
        return 0

    written = 0
    for (from_eid, to_eid), rows in grouped.items():
        written += await _receipts.record_link_change_receipts(
            rows,
            previous_event_id=from_eid,
            new_event_id=to_eid,
            actor=_receipts.ACTOR_MATCHER_PASS,
            phase=phase,
        )
    if written != sum(len(v) for v in grouped.values()):
        logger.warning(
            "%s: %d link moves, %d receipted — the census will under-report",
            label, sum(len(v) for v in grouped.values()), written,
        )
    return written


def _receipt_parent_or_not_game_level(market, receipt: MatchReceipt) -> bool:
    """Classify a non-game row. Returns True when the row is a parent/container."""
    if (getattr(market, "group_type", None) or "") in _PARENT_GROUP_TYPES:
        receipt.reject(
            _receipts.REJECT_PARENT_ROW, group_type=market.group_type,
            group_id=market.group_id,
        )
        return True
    return False


def _reason_from_traces(traces: list[CandidateTrace]) -> str | None:
    """The reject reason implied by what happened to the candidates.

    Most specific wins. ``name_score_below`` beats everything (a candidate got
    all the way to a score and was still refused). ``wrong_sport`` beats
    ``name_mismatch`` because a candidate that reached the sport gate had
    already passed the name gate — reporting it as a name problem would send
    the next reader looking in the wrong place.

    A RETRIEVED ROW IS NOT A CANDIDATE. Returning ``name_mismatch`` for any
    non-empty trace was a lie. The retrieval ILIKE fires on ONE token, so a
    market whose game we simply do not carry still comes back holding rows —
    "Merrimack vs Maine" retrieves *Merrimack Warriors @ Delaware* and *Maine
    Black Bears @ Appalachian State*, two different games, each covering one
    side. Reported as ``name_mismatch``, that reads as "our fuzzy gate is too
    strict" and points the next reader at a matcher bug that is not there.

    So when nothing covered the whole matchup, this returns ``None`` — the same
    answer it gives for no rows at all — and :func:`_record_no_match_reason`
    runs its probe, which is the code that can tell an upstream gap
    (``no_candidate``) from a window or status bug (``outside_time_window`` /
    ``state_disagrees``). That is the distinction CLAUDE.md asks every matching
    fix to make, and it was unreachable before: ``no_candidate`` fired **once**
    in 333 rows, because a one-token coincidence always pre-empted it.

    THE OTHER DIRECTION IS THE WORSE LIE. Deferring a row that really is the
    game sends a genuine name-gate failure — ours, and fixable — into the
    upstream-absence bucket, where nobody will look for it. That is why
    coverage is measured by :func:`app.utils.match_receipts.row_coverage` and
    not by the gate under diagnosis, and why it is biased toward covered.
    Measured over the 222 ``name_mismatch`` receipts on production's open
    unlinked markets (2026-09-03): 109 stay ``name_mismatch`` (real gate
    failures — "CLE Browns" vs "Cleveland Browns", "LSU" vs "LSU Tigers", "The
    Citadel" vs "Citadel Bulldogs"), 113 defer to the probe.

    Traces from a matcher that never recorded coverage (``sides_named`` None)
    keep the old behaviour, so this cannot silently reclassify a caller that
    has not been taught to measure.
    """
    if not traces:
        return None
    verdicts = {t.verdict for t in traces}
    if _receipts.REJECT_NAME_SCORE_BELOW in verdicts:
        return _receipts.REJECT_NAME_SCORE_BELOW
    if _receipts.REJECT_WRONG_SPORT in verdicts:
        return _receipts.REJECT_WRONG_SPORT
    measured = [t for t in traces if t.sides_named is not None]
    if measured and not any(t.covers_matchup for t in measured):
        return None
    return _receipts.REJECT_NAME_MISMATCH


@dataclass(frozen=True)
class _LinkedMarketRef:
    """Scalar copy of a linked market/event row.

    Phase 2 commits and rolls back per market. SQLAlchemy expires ORM instances
    on rollback, and reading an expired async ORM attribute can raise
    MissingGreenlet. Keep only scalar values in the long-running Phase 2 loop.
    """

    market_id: int
    source: str
    external_id: str | None
    name: str
    event_id: int
    event_commence_time: datetime | None
    home_team_name: str | None
    away_team_name: str | None
    # #5820. `status` is part of the `MarketOutcomes.market` protocol now
    # because `settledness.market_assigned_settled` reads it, and this scalar
    # copy is the row that protocol sees on the matcher's path. Defaulted so a
    # construction site that predates the clause — every test double — keeps
    # exactly the behaviour it has today: unknown status, no settlement claim.
    status: str | None = None
    # The EVENT's `completed_at`, reduced to the tri-state the gate wants at the
    # point where a real row is in hand. None here is "not measured", which is
    # why `_phase2b_completed_catchup`'s site says True explicitly rather than
    # leaving it to a default.
    event_has_result: bool | None = None
    # #9348. `admissible_as_blend_speaker` now reads the venue's own label out
    # of `market_metadata['content_understanding_v1']`; without it this copy
    # abstains and the matcher would re-admit, every 15 minutes, the Completed
    # Match novelty the live poll refuses. A plain JSON dict, not ORM state, so
    # it survives the per-group rollbacks this class exists for. Excluded from
    # hash/eq: a dict is unhashable, and identity is the scalars above.
    market_metadata: dict | None = field(default=None, hash=False, compare=False)
    # #8814. `live_blend.market_prices_a_draw` reads it: in a sport with draws, a
    # market holding only the away team says nothing about the home team.
    llm_sport_category: str | None = None

    @property
    def id(self) -> int:
        """Alias so this scalar copy IS a `live_blend.MarketOutcomes.market`.

        That protocol wants ``id``/``source``/``external_id``/``name``; this row
        already carries the other three under the same names. Aliasing here is
        what lets Phase 2 hand its scalar copies straight to the ONE shared
        blend decision without first re-loading ORM markets it deliberately
        does not hold (see this class's docstring — it exists precisely because
        Phase 2 commits and rolls back per group).
        """
        return self.market_id

    @property
    def is_game_winner(self) -> bool:
        # A5 (#1024): a two-sided winner line — team-sport …game OR a combat
        # fight winner (kxufcfight/kxboxing) — so the fight-winner is preferred
        # over its card's props when picking the group's primary market.
        return feeds_win_prob_blend(self.external_id)


def _phase2_linked_select(now: datetime):
    """Phase 2's load: every venue market linked to a live-or-recent event.

    #12042: only the columns `_LinkedMarketRef` copies. Whole FuturesMarket +
    Event ORM rows (22,328 of them on Nov 9) took the matcher from 212 to 612 MB
    at this load. The decoded `market_metadata` dicts are ~108 MB of that (#9348
    needs them); the rest was ORM state for columns Phase 2 never reads.
    """
    from app.models.models import Event, FuturesMarket

    return (
        select(
            FuturesMarket.id.label("market_id"),
            FuturesMarket.source,
            FuturesMarket.external_id,
            FuturesMarket.name,
            FuturesMarket.status,
            FuturesMarket.market_metadata,
            FuturesMarket.llm_sport_category,
            Event.id.label("event_id"),
            Event.commence_time.label("event_commence_time"),
            Event.home_team_name,
            Event.away_team_name,
            Event.completed_at.label("event_completed_at"),
        )
        .join(Event, FuturesMarket.event_id == Event.id)
        .where(
            FuturesMarket.source.in_(["kalshi", "polymarket"]),
            FuturesMarket.event_id.isnot(None),
            or_(
                Event.status.in_(["scheduled", "live"]),
                and_(
                    Event.status.in_(["completed", "closed"]),
                    Event.commence_time >= now - timedelta(hours=24),
                ),
            ),
        )
    )


def _linked_ref_from_row(row) -> _LinkedMarketRef:
    """One `_phase2_linked_select` row as the scalar copy Phase 2 loops over."""
    return _LinkedMarketRef(
        market_id=row.market_id,
        source=row.source,
        external_id=row.external_id,
        name=row.name,
        event_id=row.event_id,
        event_commence_time=row.event_commence_time,
        home_team_name=row.home_team_name,
        away_team_name=row.away_team_name,
        status=row.status,
        market_metadata=row.market_metadata,  # #9348
        llm_sport_category=row.llm_sport_category,  # #8814
        # #5820. Measured from the row that is already joined here, so the
        # clause costs no query. False is the armed state and it is the honest
        # reading of this join: a scheduled or live event with no
        # `completed_at` is one we have no result for.
        event_has_result=row.event_completed_at is not None,
    )


def _derive_sport_category(external_id: str | None) -> str | None:
    """Derive llm_sport_category from a Kalshi ticker's sport key.

    Maps ticker → sport_key → LLM category prefix. Returns None for
    non-Kalshi or unparseable tickers.
    """
    if not external_id:
        return None
    from app.utils.sport_keys import SPORT_PREFIX_TO_LLM_CATEGORY
    sport_key = get_sport_prefix_from_ticker(external_id)
    if not sport_key:
        return None
    prefix = sport_key.split("_")[0]
    return SPORT_PREFIX_TO_LLM_CATEGORY.get(prefix)


def _set_market_sport_fields(market, matched_event: dict) -> None:
    """Propagate sport_id and fix llm_sport_category on a newly linked market."""
    if matched_event.get("sport_id"):
        market.sport_id = matched_event["sport_id"]
    ticker_category = _derive_sport_category(market.external_id)
    if ticker_category and market.llm_sport_category != ticker_category:
        market.llm_sport_category = ticker_category


async def _register_market_team_identities(session, event_id, matchup, market):
    """Register team identities after a successful market→event link.

    When a prediction market is linked to an event, we know the team names
    from both sources. Register these mappings so future lookups are instant.

    #7188: which SIDE a matchup fragment names is resolved, never assumed.
    ``MatchupInfo.team_a`` is documented as "first team in market name" — a
    position in a string, not a side of the fixture — so pairing it with
    ``home_team_id`` was a coin flip. It lost on every Kalshi abbreviation
    measured: "New York M" was registered onto the YANKEES (the Mets were the
    visitors in the 09-11/12/13 Subway Series), and "New York I" and
    "New York R" both onto the DEVILS, one second apart, from the two games
    New Jersey hosts on 09-20 and 09-21. Each wrong row then answers every
    later lookup for that name at score 100, which is how the Mets' NL East
    and pennant legs came to sit on the Yankees' team page.

    The mapping table is a durable cache, so a guess here is not a guess that
    fades — it is written down and believed. A fragment that does not name
    exactly one side is therefore dropped rather than assigned; the next
    lookup falls through to the fuzzy path exactly as it did before any row
    existed. Nothing rescans "names we declined to cache", so declining is
    inert rather than stranding: the next link of the same fixture re-offers
    the same fragment and, once it is unambiguous, caches it.
    """
    from app.models.models import Event
    from app.services.team_identity import team_identity_service
    from app.utils.team_side import resolve_team_side

    # Must eager-load sport to avoid lazy-load in async context
    event_result = await session.execute(
        select(Event)
        .options(joinedload(Event.sport))
        .where(Event.id == event_id)
    )
    event = event_result.scalar_one_or_none()
    if not event or not event.sport:
        return

    sport_key = event.sport.key if event.sport else ""
    source = market.source  # "kalshi" or "polymarket"

    team_id_by_side = {"home": event.home_team_id, "away": event.away_team_id}

    # No matchup parsed ⇒ the only names we have ARE the event's own, and each
    # trivially resolves to its own side. Routing them through the same resolver
    # keeps one rule rather than two that can drift apart.
    fragments = (
        [matchup.team_a, matchup.team_b]
        if matchup
        else [event.home_team_name, event.away_team_name]
    )

    resolved: list[tuple[str, str]] = []
    for fragment in fragments:
        side = resolve_team_side(fragment, event.home_team_name, event.away_team_name)
        if side is None:
            # Names neither side ("Chicago WS") or both ("New York" on a
            # Yankees/Mets matchup). Never written down as a fact.
            continue
        resolved.append((side, fragment))

    # Two fragments claiming ONE side is the fixture disagreeing with itself —
    # exactly the state the positional pairing could not see. Drop both rather
    # than cache whichever the loop happened to reach second.
    if len({side for side, _ in resolved}) != len(resolved):
        return

    for side, fragment in resolved:
        # Subscript, not ``.get``: every entry here resolved to a real side
        # above, and a lookup that quietly returns None for an unresolved one
        # would make the drop above incidental rather than load-bearing.
        team_id = team_id_by_side[side]
        if not team_id:
            continue
        await team_identity_service.register_team_identity(
            session, team_id, source, sport_key,
            source_name=fragment,
        )

# ── Duplicate linkage guard ──────────────────────────────────────────────────
# Prevents multiple Kalshi game markets from DIFFERENT games being linked to
# the same event. This is the root cause of sawtooth oscillation: e.g.,
# "Washington vs Loyola Marymount Game 1" and "Game 2" both linked to one
# event, producing alternating probabilities in win_prob_snapshots.


def _is_game_winner_kalshi_prefix(prefix: str) -> bool:
    """A Kalshi ticker prefix whose per-market granularity is a single game or
    esports map — the level at which two DIFFERENT-dated markets sharing one
    event signal a wrong-game linkage.

    Covers traditional ``…game`` prefixes (kxnbagame, kxncaambgame, …) plus
    esports per-map winners (kxcs2map, kxlolmap, kxvalorantmap, and the
    explicit kxcs2mapwinner). The plural ``…maps`` total-count props
    (kxcs2totalmaps, kxloltotalmaps) are over/under props, NOT per-game
    markers, and are correctly excluded — ``endswith("map")`` does not match
    ``…maps`` (#210 Item 1b: the old ``endswith("game")`` gate silently
    exempted every esports map ticker from the duplicate-linkage guard).
    """
    return (
        prefix.endswith("game")
        or prefix.endswith("map")
        or prefix.endswith("mapwinner")
    )


# Kalshi game/map WINNER ticker prefixes — the per-match granularity at which a
# different-dated ticker sharing one event means a DIFFERENT game (not a prop of
# the same game). Props (spread/total/mention/totalmaps) legitimately share the
# game's date and must never be date-unlinked, so they are intentionally absent.
# #210 Item 1e adds NCAAMB / college basketball (same-day doubleheaders) and
# esports (teamless tournament-dump different-day matches). Combat prefixes are
# absent by design — their date-only tickers legitimately sit up to ~28h off
# (gotcha #14).
WRONG_GAME_PREFIXES = frozenset({
    # Traditional single-game sports
    "kxnbagame", "kxnhlgame", "kxmlbgame", "kxnflgame",
    "kxwnbagame", "kxmlsgame", "kxsoccergame", "kxsocgame",
    # College basketball (NCAAMB + siblings) — same-day doubleheaders
    "kxncaambgame", "kxncaabbgame", "kxncaabgame", "kxncaawbgame",
    # Esports game/map winners — teamless tournament-dump wrong-games
    "kxcs2game", "kxcs2map", "kxcs2mapwinner",
    "kxlolgame", "kxlolmap",
    "kxvalorantgame", "kxvalorantmap",
    "kxdota2game", "kxdota2map",  # #9823
})


# ── DELETED (Q439, #2214): _ticker_date_far_from_event ───────────────────────
# It answered "is this ticker's game the same game as this event?" by comparing
# the ticker's wall clock to the event's UTC commence AS IF THE TICKER WERE UTC.
# It is not — a Kalshi game ticker embeds the game's US EASTERN date and start
# time, which the block below already says, in this file, with the measurement
# attached. #1811 corrected the arm that DECIDES A LINK
# (_ticker_date_conflicts_with_event) and left the two arms that DECIDE AN
# UNLINK on the uncorrected helper, so the same module answered one question
# two ways and the inverse operation won.
#
# What that cost, measured on production 2026-08-29 — the day this was deleted:
#   * 44 of 44 open KXMLBGAME rows unlinked. Every one had a real event, and
#     every one was 4h (EDT) outside a ±3h window centred on the wrong instant.
#   * 45 of 48 MLB games commencing within 36h carried no `kalshi` key in
#     `win_probability_sources` — the game card showed no Kalshi price.
#   * 44 of 44 open KXMLSGAME rows unlinked on the date-only arm: a midnight-
#     anchored ticker sits ~24h from an evening kickoff's UTC commence, which
#     the old ±18h rule called a different game.
# The link-rate metric did not show it, because the settled backfill re-links
# these rows once the game is over. The gap was only ever visible while the
# game was worth watching.
#
# There is now ONE decider: _ticker_date_conflicts_with_event. Its ±3h HHMM
# tolerance is unchanged and is still the number the ESPN identity rail
# (app/utils/espn_candidate_selection) pins itself to; only the instant the
# tolerance is measured FROM has moved.


# ── #1811: ticker-date vs CANDIDATE-EVENT date ───────────────────────────────
# Until #1811 the duplicate-linkage guard date-checked a candidate link only
# when the ticker prefix passed _is_game_winner_kalshi_prefix. Totals, spreads,
# period markets (F3/F5/F7) and props were skipped by design.
#
# THE SHARPEST FACT: the guard protected exactly the markets the venue (Kalshi)
# grades and settles itself, and skipped exactly the markets we grade from our
# own `events` scores — the inverse of where protection was needed. Measured on
# production 2026-08-12: of 21,085 linked MLB Kalshi markets carrying a ticker
# date, 5,142 (24.4%) across 540 events had ticker date != linked event date,
# and 2,097 outcomes across 167 markets had been graded from our own scores
# against the WRONG GAME.
#
# That 5,142 / 540 is an EASTERN-calendar-day count and is the acceptance
# baseline — do not "correct" it to UTC. Whole population, production
# 2026-08-12: 21,386 linked MLB Kalshi markets carry a parseable ticker date;
# 8,158 markets / 736 events disagree on the UTC day, 5,142 markets / 540
# events disagree on the EASTERN day. The UTC reading is the inflated one (by
# ~3,000 — that surplus IS evening rollover, see below).
#
# Fable's ruling (2026-08-13, under rulings 031/036): the provider's ticker
# defines the market's referent. Where ticker and event link disagree, the LINK
# is wrong. So the date guard now covers EVERY Kalshi ticker class that carries
# a parseable ticker date, not just game winners.
#
# ── Why the ticker's clock must be converted before it is compared ───────────
# Q439 (#2214): what follows was written to explain why this arm did not reuse
# `_ticker_date_far_from_event`. That helper is now DELETED, because the two
# unlink arms it still drove were the reason MLB never carried a live Kalshi
# price — this paragraph named the bug and the codebase kept it anyway. The
# measurement below is unchanged and is now the ONE rule.
#
# The retired helper compared the ticker's wall clock to the event's UTC
# commence as if the ticker were UTC. It is not: a Kalshi game ticker embeds the
# game's US EASTERN date and start time. MEASURED (1,000-row systematic sample of linked
# MLB Kalshi markets, production, 2026-08-12):
#   * ticker HHMM read as UTC  → modal delta is -4h (i.e. OUTSIDE the ±3h
#     window); the helper's rule would refuse 98.0% of currently-linked MLB
#     markets, and 91.2% across all sports.
#   * ticker HHMM read as US/Eastern → 744/1000 land at EXACTLY 0h, and the
#     rule refuses 24.7% — which reproduces the issue's independently measured
#     24.4% almost exactly.
# So this arm keeps the SAME ±3h tolerance, applied after the timezone is
# corrected. For date-only tickers it compares EASTERN CALENDAR DAYS instead of
# a ±18h window, because ±18h around a midnight-ET anchor wrongly excludes
# every evening game: a 10pm ET start is 02:00 UTC the NEXT day, so a date-only
# ticker and the event's UTC commence sit ~22h apart while naming the same
# game. (This rollover is what inflates the UTC-day census above; it is not a
# claim about the issue's ET-day baseline, which is correct as published.)
_EVENT_DATE_MAX_DIFF_HOURS = 3
# Date-only tickers: refuse only at >=2 Eastern days apart. Eastern is a
# US-VENUE proxy, not the event's own local zone, so an international match
# (ITF/ATP/esports) can legitimately sit one ET day off its ticker. Refusing at
# >=1 would drop those real links; the #1811 long tail is -19d..-80d, far
# outside this band, so nothing that matters is lost by being generous here.
_EVENT_DATE_MAX_DIFF_DAYS = 2

# ── Esports carry a WIDER HHMM window, and here is why (measured) ────────────
# Esports events are almost never scheduled by an upstream schedule provider —
# they are auto-created FROM the prediction market itself
# (_create_event_from_prediction_market), so their commence_time is roughly
# "when we first scraped the market", not a start time. MEASURED, production
# 2026-08-12, the 120 most recent esports events (381 linked markets):
#   * 114/119 events (96%) have a commence_time with NONZERO SECONDS — the
#     ingest-timestamp signature. Real schedule times land on the minute.
#   * 113/119 events are COHERENT: every Kalshi market on the event shares one
#     ticker date-token AND one team-code, i.e. there is only one match on the
#     event and no sibling it could be mislinked to. The 3–12h disagreements
#     sit on these coherent events, so they measure OUR scrape latency, not a
#     referent conflict. Refusing them would have the guard deny a market the
#     link to the very event that market created.
#
# NOTE — a plausible-sounding theory that the data REFUTES: "map 2 of a
# best-of-N legitimately starts hours after the series". It does not show up in
# the ticker. KXVALORANTMAP-26JUL311400THGX-1 and -2 carry the IDENTICAL
# date-token; the map number is a suffix. The series winner
# (KXVALORANTGAME-26JUL311400THGX) sits at the same delta as its maps — which
# is also why this widening keys on the esports FAMILY, not on a "…map" suffix.
#
# Where the cliff goes, from the distribution and not from taste. All-time
# systematic sample of linked kxcs2/kxlol/kxvalorant markets (n=865 with HHMM),
# ET-normalised signed delta (ticker − commence):
#   -8h:7  -7h:7  -6h:10  -5h:21  -4h:32  -3h:69  -2h:96  -1h:47  0h:13
#   +1h:8  +2h:8  +3h:3  +4h:2  +5h:3  +6h:4  +7h:1  +8h:1  +9h:2
#   ...then NOTHING until +17h:2 +19h:2 +20h:1 +21h:2 +22h:2 +23h:1 +38h:1,
#   -12h:2 -14h:3 -15h:1 -19h:1 -21h:1 -23h:1 -27h:1 -30h:2 -31h:1 -33h:1
#   -48h:16 -52h:1, and 489 beyond ±60h.
# There is a real gap between roughly +9h and +17h. Cliff sweep (refusal rate):
#   3h → 71.8%   6h → 63.5%   8h → 61.6%   10h → 61.4%
#   12h → 61.2%  14h → 60.8%  18h → 60.5%  24h → 59.2%
# The curve falls steeply to ~10–12h and is flat after: 3h→12h recovers 92
# markets (10.6% of the sample), 12h→24h recovers only 17 more. So 12h sits in
# the gap, admits the whole near cluster, and still refuses the 489+ beyond
# ±60h tournament-dump population that WRONG_GAME_PREFIXES exists to catch.
# The date-only rule is UNCHANGED for esports (>=2 Eastern days).
_ESPORTS_TICKER_PREFIXES = ("kxcs2", "kxlol", "kxvalorant", "kxdota2")  # kxdota2: #9823
_ESPORTS_EVENT_DATE_MAX_DIFF_HOURS = 12

try:  # pragma: no cover - exercised implicitly; only the absence path is dead
    from zoneinfo import ZoneInfo as _ZoneInfo

    _KALSHI_TICKER_TZ = _ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - no tzdata on the platform
    _KALSHI_TICKER_TZ = None
    logger.warning(
        "zoneinfo America/New_York unavailable — the #1811 ticker-vs-event date "
        "guard will fail OPEN (no refusals) rather than refuse real links."
    )

# Refusal reasons from _check_duplicate_kalshi_linkage_reason. Distinct so a
# production run can report WHICH mechanism fired (see the funnel keys at the
# three call sites).
_REFUSAL_EVENT_DATE = "event_date"      # (a) #1811: ticker date vs the event
_REFUSAL_SIBLING_DATE = "sibling_date"  # (b) pre-existing: vs a sibling ticker
_REFUSAL_VENUE_FIXTURE = "venue_fixture"  # (c) #4965: PM fixture vs the event

#: #4965 — how far a Polymarket market's own fixture instant may sit from the
#: candidate event's ``commence_time`` before the two cannot be the same game.
#:
#: The same ±3h the Kalshi HHMM arm uses, and for a stronger reason: this is not
#: a wall clock needing a timezone, it is the venue's own UTC instant
#: (``startTime`` / ``gameStartTime``), and measured against production it
#: matches our schedule sources EXACTLY — event 15308638 commence
#: 2026-09-10T20:10:00Z against Gamma 964211 ``startTime`` 2026-09-10T20:10:00Z,
#: event 15308640 17:05:00Z against 964210 17:05:00Z. The tolerance is therefore
#: slack for a rescheduled first pitch, not for a unit mismatch.
#:
#: It has to be well under 24h and is: consecutive fixtures in a series are a
#: day apart, which is what the guard must tell apart. #4965's own specimens sit
#: 24h and 48h out.
_PM_FIXTURE_MAX_DIFF_HOURS = 3

#: #8547 — the two bounds of Phase 1.5's venue-instant relink, the arm that
#: moves a Polymarket game market off a row that PASSES the ±3h guard above but
#: is not the game the venue names, onto the one row that is.
#:
#: The specimen: Saturday's Orioles @ Yankees was moved into a Friday split
#: doubleheader. Gamma 1053347 (slug still `mlb-bal-nyy-2026-09-26`) moved its
#: ``startTime`` to 2026-09-25T20:05Z — game 1. At 02:37Z the only Friday row we
#: held was game 2 (15316328, 23:05Z), exactly 3.0h away, which the guard's
#: strict ``>`` admits, so the market linked there. Game 1's row (15318575,
#: ESPN 401817088, 20:05Z) arrived at 04:29Z, and a linked market is never
#: re-windowed (gotcha #15), so game 2's page blended two games' Polymarket
#: prices and game 1 had none.
#:
#: ``_PM_VENUE_NAMES_ANOTHER_GAME`` is the entry condition: how far the row we
#: are on must sit from the venue's instant before this arm looks at all.
#: Gamma's instant matches our schedule sources to the minute on every measured
#: team-sport specimen (see the comment above), so 90 minutes of drift is not a
#: timing wobble; it is under the ~3h gap between the games of a split
#: doubleheader and far under the day between consecutive games of a series.
#:
#: ``_PM_VENUE_SAME_GAME`` is the destination bound: the ONE real covered-league
#: row the market moves onto must sit within 15 minutes of the venue's instant
#: (the Red Sox doubleheader of the same night paired 17:05 with 17:06 and 22:05
#: with 22:00). Zero rows or two rows inside it and nothing moves.
#:
#: Both bounds serve the KALSHI twin too (#8547, second specimen). There the
#: venue's instant is the ticker's own HHMM (US Eastern, via
#: :func:`ticker_start_utc`), and only for a ``WRONG_GAME_PREFIXES`` game ticker.
#: At 11:32Z the twin step merged game 2's row into game 1's and carried
#: ``KXMLBGAME-26SEP251905BALNYY`` (19:05 ET = 23:05Z = game 2) onto game 1
#: (20:05Z). That is exactly 3.0h, which
#: :func:`_ticker_date_conflicts_with_event`'s strict ``>`` keeps, so game 1
#: blended game 2's Kalshi price. The 3h bound is NOT widened for this: a 3h gap
#: is also the ET/PT-confusion shape that bound protects against. The arm moves
#: the market only when the ONE row at the ticker's minute exists.
_PM_VENUE_NAMES_ANOTHER_GAME = timedelta(minutes=90)
_PM_VENUE_SAME_GAME = timedelta(minutes=15)

#: The leagues The Odds API covers end to end, and therefore the leagues
#: `_create_event_from_prediction_market` must NEVER mint a row for: a real
#: event is coming from the schedule, so a market-born row can only be a twin
#: of it, carrying a market-shaped time (gotcha #14).
#:
#: Module-level so :func:`covered_league_for_matchup` and the prefix test at the
#: auto-create boundary read ONE list. They were one list in two places for
#: about four hours of my life; see the docstring below for what that cost.
ODDS_API_COVERED_PREFIXES = (
    "basketball_nba", "basketball_ncaab", "basketball_wnba",
    "americanfootball_nfl", "americanfootball_ncaaf",
    "baseball_mlb", "icehockey_nhl",
    "soccer_usa_mls",
    # #6377: Aussie Rules, both codes. Polymarket tags these events `afl` /
    # `aflw` and NEITHER tag is in `_TAG_TO_CATEGORY` (polymarket.py), so
    # `_tags_to_category` falls through to the "sports" catch-all, the sport is
    # then guessed from the club NICKNAMES — Hawks, Suns, Kangaroos — and the
    # fixture is minted into whichever catch-all that guess lands on. Measured
    # on production 2026-09-15 over 30 days: 17 Aussie Rules fixtures minted as
    # phantoms, scattered across THREE unrelated catch-alls (`basketball_other`
    # 11, `americanfootball_other` 4, `motorsport_other` 3) — the scatter is the
    # unmapped-series signature Q453 records. Three of them were on
    # `/api/leagues/basketball_other` at the time of writing, holding 3 of the
    # page's 8 upcoming "basketball" games.
    #
    # ALL 17 duplicate a real scheduled fixture — 17/17, checked by club pair
    # rather than by `commence_time`, because the older rows carry Gamma's
    # LISTING stamp instead of a kickoff (#4965 / gotcha #14) and are 90-167h
    # adrift. The three minted since #6073 landed are exact to the second. That
    # is precisely this list's predicate: the schedule already carries the game,
    # so a market-born row can only ever be a twin of it.
    #
    # `aussierules_afl` alone would cover `aussierules_aflw` by prefix; both are
    # named because the women's code is a competition in its own right and a
    # reader of this tuple should not have to notice the prefix overlap.
    "aussierules_afl", "aussierules_aflw",
    # #6386: the Canadian Football League, the same defect as #6377 one
    # competition over. The sport is guessed from the club NICKNAMES —
    # Tiger-Cats, Elks, Stampeders, Lions — so the guess lands somewhere
    # different almost every time. Measured on production 2026-09-15 over the
    # whole table: 76 fixtures whose BOTH sides are CFL clubs minted as
    # phantoms, scattered across FOUR unrelated catch-alls
    # (`americanfootball_other` 22, `baseball_other` 21, `rugby_other` 20,
    # `basketball_other` 13) — one worse than Aussie Rules' three, and the same
    # unmapped-series scatter Q453 records. One was still upcoming and served
    # as the FIRST of the 8 upcoming games on `/api/leagues/rugby_other`:
    # event 15312931 Montreal Alouettes v Hamilton Tiger-Cats, minted 08:21Z
    # that morning, against the real `americanfootball_cfl` row 15312374 at the
    # same instant to the second.
    #
    # ALL 76 duplicate a real CFL fixture — 76/76, checked by club pair rather
    # than by `commence_time`, for #6377's reason: the older rows carry Gamma's
    # LISTING stamp instead of a kickoff (#4965 / gotcha #14) and are days
    # adrift. The Odds API is demonstrably carrying the league end to end — 68
    # `odds_api` CFL rows all-time, latest 2026-09-14 — so this list's stated
    # predicate holds exactly: a market-born row can only be a twin.
    #
    # NARROWER IN RISK THAN THE AFL KEYS ABOVE, and measured rather than
    # assumed. #6377 needed `unambiguous_only` because 37 AFL club pairs field
    # a side in both codes; CFL has ZERO such collisions — all 9 clubs plus the
    # two alternates `Argonauts` and `Blue Bombers` resolve to this key and to
    # no other league. So `shared` is always exactly 1 here and the relink arm,
    # which needs the league NAMED, can attach the market to the real fixture
    # instead of merely refusing the phantom.
    #
    # It also makes `placeable_league_for_matchup` return None for CFL. That
    # removes nothing: no market-born row has EVER landed in this key —
    # all-time provenance is 68 `odds_api` + 2 `espn`, zero from any market
    # source — because that placer is family-scoped and three of the four
    # catch-alls above are in the wrong family to begin with.
    "americanfootball_cfl",
)


def _sport_key_is_odds_api_covered(sport_key: str | None) -> bool:
    """Whether a league key names a competition the Odds API covers end to end."""
    return bool(sport_key) and any(
        sport_key.startswith(prefix) for prefix in ODDS_API_COVERED_PREFIXES
    )


async def covered_league_for_matchup(
    session, team_a, team_b, *, unambiguous_only: bool = False,
    within_sport: Optional[str] = None,
) -> str | None:
    """The covered league BOTH sides of this matchup play in, or None. #5544.

    ``unambiguous_only`` (#6377) — REFUSE instead of tie-breaking when the two
    clubs share more than one covered league. The two callers ask different
    questions of the same resolver and only one of them can survive a guess:

      * the MINTING refusal asks "is this matchup in a covered league at all",
        a yes/no, and any member of ``shared`` answers it. Default, unchanged.
      * the PHASE-15 RELINK asks "which league, exactly", then searches that
        one key for the row to move a market ONTO. A tie-break that picks the
        wrong league there does not fail closed — it can move a market onto a
        real game in the other code.

    Measured on production 2026-09-15, which is why this is a parameter and not
    a comment: 37 club pairs field a side in BOTH ``aussierules_afl`` and
    ``aussierules_aflw``, and one of them — North Melbourne Kangaroos v Geelong
    Cats, 2026-08-15 — plays the two codes 2h45m apart, INSIDE
    ``_PM_FIXTURE_MAX_DIFF_HOURS``. ``sorted(shared)[0]`` spells the men's key
    first, so the women's market is the one that would move. That is a
    wrong-sport attachment under notice 40, the exact class the four refusals in
    :func:`placeable_league_for_matchup` exist to prevent.

    The same shape is already reachable for the college keys this list has
    always carried — a school fields both ``basketball_ncaab`` and
    ``americanfootball_ncaaf`` — so the flag is not an Aussie Rules special
    case; adding the two AFL keys is what made it load-bearing.

    This is condition 4's own doctrine one level up: "a pass that cannot tell
    them apart must not pick; #1946 owns that, not this."

    THE GUARD ABOVE THE AUTO-CREATE WAS AIMED ONE LEVEL TOO LOW. It refuses on
    ``sport_key.startswith("baseball_mlb")``, but a market with no ticker — i.e.
    every Polymarket market — gets its key from
    ``auto_create_sport_key_from_category``, which can only ever return the
    ``<prefix>_other`` CATCH-ALL. ``"baseball_other".startswith("baseball_mlb")``
    is False, so the refusal written to prevent this defect could never fire for
    the population that generates it.

    Measured on production 2026-09-12. Nine real MLB fixtures were minted at
    2026-09-11 13:24Z as ``baseball_other`` rows, unbound (both team ids NULL),
    each stamped with Gamma's ``startDate`` — the LISTING stamp, #4965 — rather
    than a start: ``2026-09-11 13:00:3xZ``, seconds incrementing down the batch.
    Their real StatPal rows arrived 15 hours later, so nothing existed to match
    at mint time and the create was reached honestly; only the row it wrote was
    wrong. Four are exact twins TODAY, to the minute::

        15310210 Brewers/Pirates  13:00:30Z   vs  15310673 @ 09-17 16:35Z
        15310206 Dodgers/Reds     13:00:31Z   vs  15310674 @ 09-17 16:40Z
        15310214 Athletics/Rays   13:00:32Z   vs  15310675 @ 09-17 17:10Z
        15310212 Padres/Rockies   13:00:35Z   vs  15310676 @ 09-17 19:10Z

    and the market sits on the PHANTOM: all four real rows serve 0 markets while
    each twin holds the Polymarket one. That is the user-visible cost — a real
    MLB game five days out showing no Polymarket price, against the marquee
    axiom.

    WHY NOT SIMPLY REFUSE THE WHOLE ``_other`` FAMILY. Because the catch-all is
    genuinely mixed, and the split is measured, not assumed — of the Polymarket
    fixture markets sitting on ``_other`` events on 2026-09-12:

        baseball_other     9 MLB   + 6 NPB/CPBL (Hanshin Tigers, Wei Chuan Dragons)
        icehockey_other   10 NHL   + 7 European (Frolunda HC, KooKoo, TPS Turku)
        basketball_other   5 WNBA  + 2 FIBA national sides

    A family-wide refusal would drop 15 real rows for leagues the Odds API does
    NOT carry. So the discriminator has to be the one signal that actually knows:
    ``teams`` already records which league a club plays in.

    STRICTLY EXACT, on ``name`` or ``alternate_names``, and never a substring.
    A token test would read "Hanshin Tigers" as the Detroit Tigers and refuse the
    NPB market — the over-refusal this whole function exists to avoid. Measured:
    exact resolves `Milwaukee Brewers`/`Pittsburgh Pirates`/`Athletics` to
    ``baseball_mlb``, `Hanshin Tigers`/`Yomiuri Giants` to ``baseball_npb``
    (untouched), `Maple Leafs` to ``icehockey_nhl`` via its alternates, and
    `Las Vegas Aces` to ``basketball_wnba``; CPBL clubs are absent from ``teams``
    entirely and so resolve to nothing, which is the correct answer.

    BOTH SIDES MUST LAND IN THE SAME LEAGUE. One side is not a matchup, and bare
    alternates collide across sports — "Giants" is both San Francisco and New
    York. Requiring the intersection makes a single ambiguous nickname unable to
    refuse anything on its own.

    Returns the covered league key, or None to let the create proceed. Fails OPEN
    on every no-signal case, because an over-refusing guard silently drops real
    markets — the same trade :func:`_check_polymarket_fixture_reason` makes.
    """
    from app.models.models import Sport, Team

    sides = [s.strip() for s in (team_a, team_b) if s and s.strip()]
    if session is None or len(sides) != 2:
        # No session is a no-signal case like any other, and this is the only
        # refusal here that needs one. `test_unanchored_create_loop_2020` drives
        # the whole create path with `session=None` to prove #2020's stamp
        # survives it; refusing that row — or raising on it — would be this
        # guard deciding an outcome it has no evidence for.
        return None

    lowered = [s.lower() for s in sides]
    # Bounded in SQL to the covered leagues themselves — a few hundred clubs —
    # rather than filtered in Python after loading every team that has an
    # alternate name. The exact test still happens below, because
    # ``alternate_names`` is JSONB and its containment operators are
    # case-SENSITIVE, which is the one thing this must not be.
    result = await session.execute(
        select(Team.name, Team.alternate_names, Sport.key)
        .join(Sport, Sport.id == Team.sport_id)
        .where(
            or_(*[Sport.key.startswith(p) for p in ODDS_API_COVERED_PREFIXES])
        )
    )

    leagues_by_side: list[set[str]] = [set(), set()]
    for name, alternates, sport_key in result:
        known = {(name or "").lower()}
        if isinstance(alternates, list):
            known |= {str(a).lower() for a in alternates if a}
        for index, side in enumerate(lowered):
            if side in known:
                leagues_by_side[index].add(sport_key)

    shared = leagues_by_side[0] & leagues_by_side[1]
    # #8547: a season variant standing beside its own parent is ONE league, not
    # an ambiguity. Every MLB club has a row under `baseball_mlb` AND
    # `baseball_mlb_preseason` (NFL, NHL and NBA likewise), so `shared` was
    # always two keys and `unambiguous_only` declined every Polymarket
    # venue-instant relink in those leagues — Friday's Orioles @ Yankees game 2
    # kept its Polymarket group on game 1 while the Kalshi ticker (league from
    # the ticker, not from here) moved. The parent is what `sorted()[0]` already
    # returned to the tie-break callers, so only the relink's answer changes;
    # two genuinely different leagues (`aussierules_afl` / `_aflw`, #6377) are
    # not season variants and stay ambiguous.
    parents = {k for k in shared if not is_season_variant(k)}
    parent_leagues = {league_identity(k) for k in parents}
    shared = parents | {
        k for k in shared
        if is_season_variant(k) and league_identity(k) not in parent_leagues
    }
    if within_sport:
        # #7904: the caller already knows the SPORT — the row it is leaving is
        # the venue's own `<sport>_other` mint — so only that sport's leagues
        # can be the answer. "Bruins" and "Utah" both field an NHL club and
        # three college programs; inside `icehockey` they field one league.
        # This narrows `shared` and never widens it: a pair outside the sport
        # still resolves to nothing.
        shared = {k for k in shared if k.startswith(f"{within_sport}_")}
    if unambiguous_only and len(shared) != 1:
        return None
    return sorted(shared)[0] if shared else None


async def leagues_by_side_for_matchup(
    session, team_a, team_b, sport_key: str | None,
) -> list[set[str]] | None:
    """Every league inside ``sport_key``'s family that each side plays in.

    The two reads :func:`placeable_league_for_matchup` answers from, split out
    so the venue placement (:func:`venue_placed_league`) asks the SAME
    question of the same tables rather than a second spelling of it. Returns
    one set per side, in ``(team_a, team_b)`` order, or None when there is no
    question to ask: no session, not two sides, or a key that is not a
    family catch-all.
    """
    from app.models.models import Sport, Team, TeamIdentityMapping

    sides = [s.strip() for s in (team_a, team_b) if s and s.strip()]
    if (
        session is None
        or len(sides) != 2
        or not sport_key
        or not sport_key.endswith("_other")
    ):
        # Same no-signal reading as the covered guard above, and the same
        # reason it may not raise: `session=None` drives the create path in
        # #2020's call-site tests.
        return None

    family_prefix = sport_key[: -len("_other")]
    if not family_prefix:
        # `"_other"` itself names no family, and `startswith("_")` would match
        # every key in `sports`.
        return None

    lowered = [s.lower() for s in sides]
    family = f"{family_prefix}_"
    leagues_by_side: list[set[str]] = [set(), set()]

    def _record(name, alternates, league):
        if not league or not league.startswith(family) or league.endswith("_other"):
            return
        known = {(name or "").lower()}
        if isinstance(alternates, list):
            known |= {str(a).lower() for a in alternates if a}
        # #8100: Polymarket's "South East Melbourne Phoenix" is teams 2919
        # "S.E. Melbourne Phoenix". Without this the Phoenix alone of the ten
        # NBL clubs was placed in `basketball_other`, beside its league row.
        known |= venue_spellings_of(name, sport_key=league)
        for index, side in enumerate(lowered):
            if side in known:
                leagues_by_side[index].add(league)

    # Arm 1 — the club table, exactly as the covered guard reads it, bounded in
    # SQL to this family. Two round trips rather than a UNION because the two
    # arms do not have the same shape: only this one carries JSONB alternates,
    # and casting a NULL into that column to make the shapes agree buys a
    # Postgres type ambiguity in exchange for nothing.
    teams_rows = await session.execute(
        select(Team.name, Team.alternate_names, Sport.key)
        .join(Sport, Sport.id == Team.sport_id)
        .where(Sport.key.startswith(family))
    )
    for name, alternates, league in teams_rows:
        _record(name, alternates, league)

    # Arm 2 — the per-source alias channel, which is the one that knows
    # `Hiroshima Carp`. `sport_key` on the mapping must agree with the club's
    # own league; see the docstring for what the 724 disagreeing rows are.
    alias_rows = await session.execute(
        select(TeamIdentityMapping.source_name, Sport.key)
        .join(Team, Team.id == TeamIdentityMapping.team_id)
        .join(Sport, Sport.id == Team.sport_id)
        .where(Sport.key.startswith(family))
        .where(TeamIdentityMapping.sport_key == Sport.key)
    )
    for source_name, league in alias_rows:
        _record(source_name, None, league)
    return leagues_by_side


async def placeable_league_for_matchup(
    session, team_a, team_b, sport_key: str | None,
) -> str | None:
    """The real league BOTH clubs play in, for a row keyed to a catch-all. #5576.

    THE DEFECT THIS PLACES, AND THE ONE IT DOES NOT.
    ``auto_create_sport_key_from_category`` can only ever return
    ``<prefix>_other``, because the league map it consults is keyed on a KALSHI
    TICKER and a Polymarket market has none. So every Polymarket-born fixture
    lands in the catch-all whatever league it is really in, and one club's
    season is split across two competition labels on one page — measured
    2026-09-15 on ``/search?q=Yakult Swallows``, where an ``Other Baseball``
    chip held five Yakult fixtures while an ``NPB`` chip held the rest.

    It does NOT collapse a twin. A market-born claim is unanchored, so ruling
    048 makes Step 3 unreachable and ``find_or_create_event`` CREATES whatever
    the sport key says (``event_registry``, "RULING 048 GATE"). Placing the row
    in its real league puts the card under the right competition; merging the
    pair standing beside it needs an id channel and is #1946 / #2693.

    WHY A SECOND CHANNEL, AND WHY IT IS NOT A LOOSER ONE.
    :func:`covered_league_for_matchup` resolves on ``teams`` alone, and on the
    live specimen that is not enough: Polymarket writes ``Hiroshima Carp``
    while ``teams`` carries ``Hiroshima Toyo Carp``, so exact-on-``teams``
    returns nothing for the very row this exists for. ``team_identity_mapping``
    is the per-source alias channel that already holds the answer — the
    ``polymarket``/``Hiroshima Carp``/``baseball_npb`` row was written
    2026-07-09, two months BEFORE the phantom was minted on 2026-09-12. The
    graph knew the league the whole time and the creator never asked.

    FOUR REFUSALS HERE AND A FIFTH AT THE CALL SITE, each one measured on that
    population rather than imagined. The fifth — the target competition must
    still be running at the fixture's own kickoff — is
    :func:`league_is_running_at` (#6392); it is separate because it needs the
    kickoff, which this function is deliberately not told, and because it asks
    about the LEAGUE rather than about the matchup:

    1. **Same family as the key we already have.** The catch-all is not merely
       mixed, it is sometimes wrong about the SPORT: ``basketball_other`` today
       holds ``Baltimore``/``Indianapolis`` and ``Cleveland``/``Jacksonville``,
       which are NFL games, and ``TPS Turku`` — an ice-hockey club by name —
       resolves to ``soccer_finland_veikkausliiga``. Placing across families
       would turn a bad label into a wrong-sport attachment, which is a truth
       defect (notice 40). A cross-family read refuses instead.
    2. **Exactly one candidate.** Nine MLB rows resolve to BOTH ``baseball_mlb``
       and ``baseball_mlb_preseason``; ambiguity is not a placement.
    3. **Never into a covered league.** Those rows should not exist at all, and
       :func:`covered_league_for_matchup` has already refused the create by the
       time this runs. If this channel sees a covered league the other did not,
       the honest answer is to leave the row where it is rather than mint a
       phantom INTO the real league page, where it would outrank nothing and
       mislead everything. Widening the refusal itself is #5544's call, not
       this one's.
    4. **Never into another ``_other``.** ``basketball_other`` is a real row in
       ``sports`` with nine teams on it, so the catch-all can resolve to itself.

    BOTH SIDES MUST AGREE, for the reason :func:`covered_league_for_matchup`
    gives: one side is not a matchup, and a bare nickname collides across
    leagues. And the alias arm requires ``team_identity_mapping.sport_key`` to
    agree with the club's OWN league — 724 of 19,777 rows disagree (measured
    2026-09-15), and those are exactly the stale ones.

    ONLY A CATCH-ALL IS RE-READ. ``sport_key`` comes in whole and a key that
    does not end ``_other`` is returned to the caller untouched, without a
    round trip. A key a Kalshi TICKER spelled is evidence from the venue's own
    structure; second-guessing it by name lookup is how a correct row gets
    moved, and this function may only ever improve on "we did not know".

    Returns the league key, or None to leave the row in the catch-all. Fails
    CLOSED: a placement is a claim about what competition a game belongs to,
    and the catch-all is the honest answer when nothing can prove otherwise.
    """
    leagues_by_side = await leagues_by_side_for_matchup(
        session, team_a, team_b, sport_key,
    )
    if leagues_by_side is None:
        return None

    shared = leagues_by_side[0] & leagues_by_side[1]
    if len(shared) != 1:
        # Ambiguous, or nothing at all — both leave the row in the catch-all.
        return None
    league = next(iter(shared))
    if _sport_key_is_odds_api_covered(league):
        return None
    # Refusal 5 lives in :func:`league_is_running_at`, at the CALL SITE rather
    # than here, because it is a different question with a different input: this
    # function asks which league two clubs share, and that one asks whether the
    # league is running at a kickoff this function is never told about. See
    # #6392 for the two specimens the four refusals above let through.
    return league


async def college_league_of_both_schools(
    session, team_a, team_b, *, womens: bool,
) -> str | None:
    """The college basketball league both SCHOOLS play in, or None. #14046.

    The two placers above compare whole names, so a venue's own spelling of a school
    ("Massachusetts-Lowell River Hawks" for our "UMass Lowell River Hawks") reads as
    nobody and the game was filed under Other Basketball. This asks the display
    fold's question instead (:func:`~app.utils.event_twin_fold.college_school_key`):
    the nickname cut, the school table applied, then exact equality, never
    containment, so Miami (OH) is not Miami. BOTH sides must be schools of the one
    league; a school against an unknown opponent stays with the catch-all.
    """
    from app.models.models import Sport, Team
    from app.utils.event_twin_fold import college_school_key

    sides = {college_school_key(s) for s in (team_a, team_b)}
    if session is None or len(sides) != 2 or "" in sides:
        return None
    league = "basketball_wncaab" if womens else "basketball_ncaab"
    names = await session.execute(
        select(Team.name)
        .join(Sport, Sport.id == Team.sport_id)
        .where(Sport.key == league)
    )
    schools = {college_school_key(name) for (name,) in names}
    return league if sides <= schools else None


async def venue_placed_league(
    session, team_a, team_b, sport_key: str | None, market,
) -> str | None:
    """The league the VENUE lists this fixture under, when a side plays in it.

    The positive half of #8636, for a row keyed to a catch-all. Where the
    market's own venue structure names the competition of THIS fixture — a
    Polymarket ``unl-`` game slug, a Kalshi ``KXUEFANLGAME`` ticker — that is
    the placement, and it is asked BEFORE :func:`placeable_league_for_matchup`.
    See :mod:`app.utils.venue_competition` for the 60 Nations League rows the
    clubs' answer left on "Other Soccer" (45 season-guard refusals, 9
    two-competition ambiguities, 6 unresolvable names).

    WHY IT MAY SKIP #6392's SEASON GUARD. That guard exists because a club or
    a national side belongs to a competition PERMANENTLY, so the clubs alone
    placed a September friendly into a World Cup whose final was in July. The
    venue listing the fixture under a competition is not a fact about the
    clubs; it is the venue saying this game, on this date, IS that
    competition. A friendly carries ``fif``/``clf``, which name no league here,
    so both of #6392's specimens still reach the guard.

    WHAT IT STILL REQUIRES, so a slug is never the only signal (notice 40):

      * a catch-all key and a league in the same family — the family is the
        one the row was already keyed to, so the sport cannot change;
      * a league the Odds API does not cover (refusal 3, unchanged: the
        schedule is about to carry those, and the covered guard owns them);
      * at least ONE side plays in that league, read from the same two tables
        the clubs' placer reads. One side and not both, because both is the
        question that failed six rows on a name ``teams`` does not carry;
        the venue has already said which competition, and one resolvable side
        is the independent signal that the venue's code means our league.

    Returns the league key, or None to fall through to the clubs' placer
    exactly as before. Costs no round trip unless the venue names a league.
    """
    if not sport_key or not sport_key.endswith("_other"):
        return None
    league = venue_named_league(
        getattr(market, "source", None),
        getattr(market, "external_id", None),
        getattr(market, "market_metadata", None),
    )
    family = sport_key[: -len("other")]
    if not league or family == "_" or not league.startswith(family):
        return None
    if _sport_key_is_odds_api_covered(league):
        return None
    leagues_by_side = await leagues_by_side_for_matchup(
        session, team_a, team_b, sport_key,
    )
    if leagues_by_side is None:
        return None
    if league not in leagues_by_side[0] | leagues_by_side[1]:
        return None
    return league


#: #6392 — how far back from a fixture's own kickoff
#: :func:`league_is_running_at` will look for proof that the competition is
#: still running.
#:
#: MEASURED, not chosen. On 2026-09-15 the 24 same-family rows minted since the
#: #5544 guard landed split cleanly on this number:
#:
#:   * the worst gap among the 21 CORRECT placements is 7 days — ``baseball_npb``,
#:     whose schedule is loaded only to 09-15 while Polymarket already lists to
#:     09-22. This is the case that rules out "the kickoff must fall inside the
#:     loaded schedule": that rule refuses a correct placement.
#:   * the best gap among the 3 WRONG ones is 58.8 days — a 09-16 friendly
#:     placed into a World Cup whose final was 2026-07-19. The third is 97 days,
#:     a September tennis match placed into a French Open that ended 06-07.
#:
#: So every threshold in 8..58 returns the same verdict and 30 sits in the
#: middle of that band with an order of magnitude of margin on each side.
#: ``test_threshold_separates_the_measured_population`` asserts the gap itself,
#: so shrinking the margin fails rather than silently re-tuning the constant.
_PLACEMENT_SEASON_WINDOW_DAYS = 30

#: #7086 — the same question for a competition that is a TOURNAMENT rather than
#: a season, where 30 days is wider than the whole event.
#:
#: WHY A SECOND WINDOW AND NOT A SMALLER FIRST ONE. The window above cannot be
#: tightened to cover this: its own control is ``baseball_npb``, whose kickoff
#: sits 7.0 days past the last loaded fixture because our schedule horizon ends
#: there, and the four Davis Cup ties filed onto a finished US Open sit 5.3–6.2
#: days past ITS last fixture. Measured 2026-09-19, the two gaps overlap, so no
#: threshold in days separates them and a second DIMENSION is required — how
#: long the competition runs, not how long ago it last played.
#:
#: 3 is measured on the tournaments themselves. The largest gap BETWEEN two
#: consecutive fixtures inside one is 1.80 days (ATP US Open, after 09-09; the
#: WTA draw is also 1.80 and the French Open 2.02), and the smallest gap of the
#: four wrong placements is 5.29 days. Every value in 2.1..5.2 returns the same
#: verdict on that population and 3 sits inside it with the margin asserted by
#: ``test_the_tournament_window_separates_the_measured_population`` rather than
#: left to be re-tuned silently. Keeping it above the in-draw gap is what lets a
#: Slam still place its OWN later rounds while the schedule lags behind them.
_PLACEMENT_TOURNAMENT_WINDOW_DAYS = 3

#: #7086 — what tells a season from a tournament, asked of the league's own
#: fixtures rather than of a name, a list or a sport.
#:
#: A season league was already playing a month or two before any kickoff inside
#: it; a tournament's entire draw is one short burst. Measured 2026-09-19
#: against production for a 09-19 kickoff: ``tennis_atp_us_open`` has **0**
#: schedule-born fixtures in the 30-to-60-days-before shoulder (its draw is
#: 08-30 → 09-13, 14 days end to end) and ``baseball_npb`` plays right through
#: it (03-27 → 09-19, 176 days). The spans are 13/14/19/20 days for the four
#: Slams in our data and 176/187/197/224/226/235 for the six season
#: competitions — an order of magnitude of margin, asserted by
#: ``test_the_spread_separates_seasons_from_tournaments``.
#:
#: This is measured on the competition's own BLOCK OF PLAY, not on a distance
#: from the kickoff. Three simpler forms were tried and rejected against the
#: same rows. A SPAN (``max - min``) reads ~365 days the moment a previous
#: edition falls in the window, and so does "a fixture exists more than 60 days
#: away" — an annual tournament's previous draw is 365 days back and satisfies
#: both. A bounded ±[30,60] SHOULDER excludes the previous edition correctly but
#: asks the wrong question of a season: it lands in the off-season of any league
#: that has just started, which is precisely how CERT-3120 caught this guard
#: refusing two valid ``basketball_nbl`` fixtures (measured 2026-09-19: NBL
#: plays 01-28→04-05 and again from 09-19, so the shoulder before a 09-23
#: kickoff — 07-25→08-24 — is empty and the league reads as a tournament).
#:
#: A block survives all three. A previous EDITION is its own short block, so it
#: cannot vouch; a previous SEASON is a long one, so it can.
#: ``test_last_years_draw_does_not_vouch_for_this_year`` is that rejection kept
#: as a guard; it caught the half-line form in the shipped predicate rather than
#: in review.
#:
#: Fails to TODAY'S behaviour, never to something worse: a league this reads as
#: season-shaped keeps the 30-day window exactly as #6392 shipped it.
_PLACEMENT_SEASON_BLOCK_DAYS = 30

#: What counts as a break in play rather than a lull inside one, when grouping
#: a competition's fixtures into blocks.
#:
#: Measured 2026-09-19 on the two competitions that decide this: the largest gap
#: INSIDE ``basketball_nbl``'s season block is 10.0 days (2026-02-22 → 03-04)
#: and the break between its seasons is 167 days (04-05 → 09-19); consecutive
#: editions of a Slam are 351 days apart. So every value from ~11 to ~160 gives
#: the same answer on this population, and 30 sits in the middle of it rather
#: than against either edge. Asserted by
#: ``test_the_block_tolerance_separates_a_lull_from_an_off_season``.
_PLACEMENT_BLOCK_GAP_DAYS = 30

#: How far either side of the kickoff the block read looks. Wide enough to hold
#: the previous season (NBL's is 167 days back) and the edition before this one
#: (351), so both are seen and correctly judged rather than missed.
_PLACEMENT_BLOCK_HORIZON_DAYS = 400

#: The ``commence_time_source`` values that mean "a market told us when this is",
#: as opposed to a schedule source. :func:`league_is_running_at` must not let a
#: row from this set vouch for a league, or the phantoms would license each
#: other: one bad placement becomes the evidence admitting the next.
#:
#: Written as the set to EXCLUDE rather than the schedule sources to allow,
#: because that is the predicate the #6392 measurement was taken with. The two
#: forms agree exactly today — production carries these five plus ``odds_api``,
#: ``statpal``, ``espn``, ``mlb_schedule_repair`` and NULL — and the allow form
#: is the one to switch to if a sixth market source ever appears without this
#: list being updated.
MARKET_BORN_COMMENCE_SOURCES = (
    "kalshi",
    "kalshi_ticker",
    "kalshi_occurrence",
    "kalshi_ticker_time",  # #9827: a Kalshi esports ticker's HHMM instant
    "polymarket",
    "polymarket_venue",
)


async def league_is_running_at(session, league: str | None, commence_time) -> bool:
    """Whether ``league`` has a real schedule around ``commence_time``. #6392.

    THE DEFECT. :func:`placeable_league_for_matchup` names the league two clubs
    SHARE, and a national team or a tennis player belongs to a competition
    permanently: ``teams`` carries France under ``soccer_fifa_world_cup``
    forever, so "France" ∩ "Canada" is exactly one league and refusal 2 is
    satisfied. The placer then filed a 2026-09-17 friendly into a World Cup
    whose final was 2026-07-19, and a 2026-09-12 tennis match into a French Open
    that ended 2026-06-07. Both dates are decidable from our own ``events``
    table; neither needs an external source.

    WHY A SEASON WINDOW AND NOT A FIXTURE LOOKUP. The obvious test — "does the
    real league already carry this exact matchup near this time" — refuses the
    correct placements too. Measured on the same population: all 8 ``baseball_npb``
    rows have NO counterpart within ±3 days, because the schedule source is
    loaded to 09-15 while Polymarket lists to 09-22. A market legitimately sees
    further ahead than the schedule does. What separates NPB from the World Cup
    is not whether THIS fixture is known, it is whether the competition is
    running at all.

    WHY SCHEDULE-BORN ONLY. A market-born row in the target league would let the
    phantoms vouch for each other — the first bad placement becomes the evidence
    that admits the second. Only a schedule source may anchor a season.

    ``commence_time`` is the fixture's OWN kickoff, not the clock. That is what
    makes this decidable from the row (gotcha #44: a test anchored here cannot
    branch on when it runs), and it is why the answer does not drift between the
    create and a later re-read.

    A TOURNAMENT IS OVER THE MOMENT ITS LAST FIXTURE IS PLAYED (#7086). The
    window above was calibrated on SEASONS, and 30 days is wider than a Slam.
    Four Davis Cup ties on 2026-09-19 were filed onto a US Open whose final was
    2026-09-13 and headed their pages "US Open 2026": the guard passed, because
    130 schedule-born fixtures sit after the floor — all of them before the
    tournament ended. Tightening the window cannot fix it. NPB's kickoff is 7.0
    days past its last loaded fixture and the Davis Cup ties are 5.3–6.2 days
    past theirs, so the correct case and the wrong one overlap in days; what
    separates them is that NPB runs for 176 days and the draw runs for 14.

    REFUSING IS NOT FREE, WHICH IS THE SECOND HALF OF THE LESSON (CERT-3120).
    A refusal here does not defer the question — ``_create_event_from_prediction
    _market`` still creates the event under ``<sport>_other`` and links the
    market to it, and every ordinary matching scan selects only
    ``FuturesMarket.event_id IS NULL``. So a linked catch-all event is never
    revisited when the schedule finally loads: a wrong refusal strands a valid
    fixture under "Other" permanently. An earlier draft of this guard refused
    five valid current placements and called them self-healing; they were not.
    Every question below is therefore asked so that the ADMITTING evidence is
    the cheap one and refusal is the last resort.

    So the question is asked in three steps after #6392's.

    **Is it still playing?** A competition with a schedule-born fixture in the
    30 days AFTER this kickoff has not finished, whatever its shape. This is the
    step that separates the four Davis Cup ties from the valid placements the
    first draft refused: measured 2026-09-19, the finished US Open has 0
    fixtures after a 09-19 kickoff, while ``soccer_uefa_champs_league`` has 18
    and ``soccer_uefa_nations_league`` has 30. It is bounded at 30 days for the
    same reason step 3 is a block and not a span — unbounded, NEXT year's draw
    would vouch for this year's finished one, which is the mutant that survived
    the first draft's test suite.

    **Is it season-shaped?** Not "does it have a distant fixture" but: how long
    is its longest continuous BLOCK of play. A season runs for months; a draw
    runs for a fortnight. Measured 2026-09-19: NPB 176 days, NBL 67, the US Open
    14. A previous EDITION of a tournament is its own 14-day block and so cannot
    vouch, while a previous SEASON is a long one and rightly can — which is what
    the ±[30,60] shoulder this replaces got wrong for a league whose new season
    had just started.

    **Otherwise it is a tournament**, and it vouches only for a fixture within 3
    days of one of its own — wider than the largest gap inside a real draw (1.80
    days) and narrower than the smallest gap of the four wrong placements (5.29).

    This can only ever REFUSE more than #6392 did, never place more: every arm
    is reached only after #6392's own question has been answered yes. A league
    that reads season-shaped, or that this cannot classify, keeps exactly the
    behaviour that shipped.

    ``commence_time`` is the fixture's OWN kickoff, not the clock. That is what
    makes this decidable from the row (gotcha #44: a test anchored here cannot
    branch on when it runs), and it is why the answer does not drift between the
    create and a later re-read. All three reads are anchored on it.

    Fails CLOSED, like every refusal in :func:`placeable_league_for_matchup`: no
    league, no kickoff, or no session all return False and the row keeps its
    catch-all key, which #5576's own docstring calls the honest answer when
    nothing can prove otherwise.
    """
    from app.models.models import Event

    if session is None or not league or commence_time is None:
        # The same no-signal reading the two resolvers above take, and the same
        # reason it may not raise: `session=None` drives the create path in
        # #2020's and #4242's call-site tests.
        return False

    # Step 1 — #6392, unchanged. Nothing scheduled since the floor, no season.
    floor = commence_time - timedelta(days=_PLACEMENT_SEASON_WINDOW_DAYS)
    if not await _schedule_born_fixture_exists(
        session, league, Event.commence_time >= floor
    ):
        return False

    # Step 2 — #7086/CERT-3120. Still playing after this kickoff, so whatever
    # shape it is, it has not finished. Bounded, or next year's draw vouches for
    # a finished one.
    ahead = timedelta(days=_PLACEMENT_SEASON_WINDOW_DAYS)
    if await _schedule_born_fixture_exists(
        session,
        league,
        Event.commence_time > commence_time,
        Event.commence_time <= commence_time + ahead,
    ):
        return True

    # Step 3 — #7086. Season-shaped: its longest continuous block of play is
    # longer than a draw. Read over a horizon wide enough to contain both the
    # previous season and the previous edition, so each is judged on its own
    # length rather than missed.
    horizon = timedelta(days=_PLACEMENT_BLOCK_HORIZON_DAYS)
    fixtures = await _schedule_born_fixture_times(
        session,
        league,
        Event.commence_time >= commence_time - horizon,
        Event.commence_time <= commence_time + horizon,
    )
    if longest_block_days(fixtures, _PLACEMENT_BLOCK_GAP_DAYS) > (
        _PLACEMENT_SEASON_BLOCK_DAYS
    ):
        return True

    # Step 4 — a tournament vouches only for fixtures beside its own.
    near = timedelta(days=_PLACEMENT_TOURNAMENT_WINDOW_DAYS)
    return await _schedule_born_fixture_exists(
        session,
        league,
        Event.commence_time >= commence_time - near,
        Event.commence_time <= commence_time + near,
    )


def longest_block_days(fixtures, gap_days: float) -> float:
    """The longest continuous stretch of play in ``fixtures``, in days.

    A competition's fixtures are grouped into BLOCKS, breaking wherever two
    consecutive ones are more than ``gap_days`` apart, and the longest block's
    first-to-last distance is returned. One fixture, or none, is a block of
    length 0 — a single date is not a stretch of play.

    This is what tells a season from a tournament (#7086), and it is a block
    rather than a span or a distance because those two both read a PREVIOUS
    EDITION of an annual tournament as proof of a season: 365 days back is
    outside every band and inside every span. Last year's draw is its own short
    block, so here it correctly vouches for nothing, while last SEASON is a long
    block and correctly vouches. Measured 2026-09-19: US Open 14 days, NBL 67,
    NPB 176.

    Pure, and separate from the query on purpose — the shape question is
    arithmetic on a list of times, so it is tested directly on the measured
    populations instead of through a session fake.
    """
    times = sorted(set(fixtures))
    if len(times) < 2:
        return 0.0
    gap = timedelta(days=gap_days)
    longest = timedelta(0)
    block_start = times[0]
    for earlier, later in zip(times, times[1:]):
        if later - earlier > gap:
            # The block that just ended may still be the longest one.
            longest = max(longest, earlier - block_start)
            block_start = later
    longest = max(longest, times[-1] - block_start)
    return longest.total_seconds() / 86400.0


async def _schedule_born_fixture_times(session, league: str, *criteria) -> list:
    """Every schedule-born fixture time for ``league`` matching ``criteria``.

    :func:`_schedule_born_fixture_exists` asks whether one exists; this returns
    the times themselves, because :func:`longest_block_days` cannot be asked as
    an EXISTS. Same league scope and same source exclusion, built by the same
    helper so the two cannot drift apart — a market-born row must not vouch for
    a league's shape any more than it may vouch for its season.

    Only reached when nothing is scheduled in the 30 days after the kickoff, so
    the rows it pulls belong to a competition that is dormant or finished.
    """
    from app.models.models import Event

    result = await session.execute(
        _schedule_born_statement(Event.commence_time, league, criteria)
    )
    return [row.commence_time for row in result]


async def _schedule_born_fixture_exists(session, league: str, *criteria) -> bool:
    """Does ``league`` carry a SCHEDULE-born fixture satisfying ``criteria``?

    One shape for all of :func:`league_is_running_at`'s questions, so the league
    predicate and the source exclusion cannot be spelled two ways and drift
    apart — the exclusion in particular is load-bearing (a market-born row would
    let one bad placement become the evidence admitting the next) and it now has
    to hold on the tournament and block reads as well.
    """
    from app.models.models import Event

    found = await session.execute(
        _schedule_born_statement(Event.id, league, criteria, limit=1)
    )
    return found.first() is not None


def _schedule_born_statement(column, league: str, criteria, limit: int | None = None):
    """``column`` for every schedule-born fixture of ``league`` under ``criteria``.

    The league scope and the source exclusion live here, once, because both
    callers depend on them meaning the same thing: an EXISTS that excluded
    market-born rows while the block read did not would let a phantom placement
    reshape the very competition whose shape decides the next one.
    """
    from app.models.models import Event, Sport

    statement = (
        select(column)
        .join(Sport, Sport.id == Event.sport_id)
        .where(Sport.key == league)
        .where(
            or_(
                Event.commence_time_source.is_(None),
                Event.commence_time_source.notin_(MARKET_BORN_COMMENCE_SOURCES),
            )
        )
    )
    for criterion in criteria:
        statement = statement.where(criterion)
    return statement if limit is None else statement.limit(limit)


#: Which funnel counter a refusal increments. A mapping rather than the
#: two-armed conditional it replaces, because that conditional's ELSE meant
#: "sibling ticker" — so a third reason added to it would have been counted as a
#: Kalshi sibling collision and #4965's mechanism would have been invisible in
#: the funnel it is supposed to show up in. Callers prefix for their phase.
_FUNNEL_KEY_BY_REFUSAL = {
    _REFUSAL_EVENT_DATE: "event_date_linkage_blocked",
    _REFUSAL_VENUE_FIXTURE: "venue_fixture_linkage_blocked",
    _REFUSAL_SIBLING_DATE: "duplicate_linkage_blocked",
}


def _is_combat_kalshi_prefix(prefix: str) -> bool:
    """True for ANY UFC/boxing Kalshi ticker — the bout winner AND its card
    props (method of finish, rounds, distance, victory round, …).

    Deliberately broader than ``is_combat_fight_ticker`` (fight-WINNER prefixes
    only), because the widened #1811 guard now covers props too and every
    ticker on a combat card shares the card's date-only token. Combat is
    EXEMPT from date-unlinking by design: those date-only tickers legitimately
    sit up to ~28h from the event's UTC commence (gotcha #14 — Kalshi's
    close-time is not the start time), and fights are disambiguated by fighter
    names, not dates.
    """
    return prefix.startswith("kxufc") or prefix.startswith("kxboxing")


def _event_date_max_diff_hours(prefix: str) -> int:
    """The HHMM tolerance for a ticker class, in hours.

    Per-class, not a carve-out: an esports event's commence_time is an ingest
    stamp rather than a schedule time (see the measurement above), so the
    honest window for that class is wider. Everything else keeps ±3h.
    """
    if prefix.startswith(_ESPORTS_TICKER_PREFIXES):
        return _ESPORTS_EVENT_DATE_MAX_DIFF_HOURS
    return _EVENT_DATE_MAX_DIFF_HOURS


def ticker_start_utc(ticker_date):
    """The real UTC instant a Kalshi ticker's HHMM names, or None.

    ``extract_game_date_from_ticker`` returns the ticker's wall clock stamped
    with ``tzinfo=UTC`` — a carrier, not a claim. The clock is US EASTERN. This
    is the ONE place that conversion happens, so a caller cannot half-apply it.

    Returns None when there is nothing to convert: no ticker date, a date-only
    ticker (midnight — there is no start time to place), or no tz database. A
    None means "no instant available", never "midnight UTC".
    """
    if not ticker_date or _KALSHI_TICKER_TZ is None:
        return None
    if not (ticker_date.hour or ticker_date.minute):
        return None  # date-only: compare Eastern CALENDAR DAYS instead
    return (
        ticker_date.replace(tzinfo=None)
        .replace(tzinfo=_KALSHI_TICKER_TZ)
        .astimezone(timezone.utc)
    )


def _ticker_date_conflicts_with_event(
    ticker_date, event_commence, prefix: str = "",
) -> bool:
    """True when a Kalshi ticker's embedded game date/time cannot be the same
    game as the candidate event's ``commence_time``.

    Timezone-corrected (see the block comment above): the ticker's wall clock
    is US Eastern. When the ticker carries HHMM the window is ±3h, widened to
    ±12h for the esports family (``prefix``); when it is date-only the rule is
    >=2 Eastern calendar days for every class. Returns False whenever there is
    no signal — a missing ticker date, a missing/NULL commence_time, or no tz
    database — because a guard that over-refuses silently drops real markets.
    """
    if not ticker_date or not event_commence or _KALSHI_TICKER_TZ is None:
        return False

    ec = (
        event_commence if event_commence.tzinfo
        else event_commence.replace(tzinfo=timezone.utc)
    )
    # extract_game_date_from_ticker returns midnight for a date-only ticker, so
    # `ticker_start_utc` returning None IS the has-HHMM test. A literal 00:00
    # start would read as date-only and fall to the LOOSER rule — it fails open,
    # which is the safe direction.
    naive = ticker_date.replace(tzinfo=None)
    start_utc = ticker_start_utc(ticker_date)

    if start_utc is not None:
        diff_hours = abs((start_utc - ec).total_seconds()) / 3600
        return diff_hours > _event_date_max_diff_hours(prefix)

    day_delta = abs((naive.date() - ec.astimezone(_KALSHI_TICKER_TZ).date()).days)
    return day_delta >= _EVENT_DATE_MAX_DIFF_DAYS


async def _event_commence_time(session, event_id: int):
    """The candidate event's ``commence_time``, or None when there is no usable
    value. Anything that is not a datetime (NULL column, absent row) is NO
    SIGNAL and must leave the guard failing open."""
    from app.models.models import Event

    result = await session.execute(
        select(Event.commence_time).where(Event.id == event_id)
    )
    value = result.scalar_one_or_none()
    return value if isinstance(value, datetime) else None


# ── #9120: Kalshi's postponement contract carries an MLB ticker forward ──────
# Kalshi does not re-mint a game's ticker when the game moves. Every KXMLBGAME
# market states it in its own rules (read at the venue 2026-09-27):
#
#   "...the Chicago C vs Boston professional baseball game originally scheduled
#    for Sep 26, 2026 at 7:15 PM EDT. If this game is postponed or delayed, the
#    market will remain open and close after the rescheduled game has finished
#    (within two days)."
#
# MLB moved that game to Sun 9/27 19:05Z at Tropicana Field. Kalshi's open
# KXMLBGAME list that morning was 14 × `26SEP27…` plus `26SEP261915CHCBOS` —
# no ticker of its own for the Sunday game — while the ±3h date guard read the
# ticker's 9/26 23:15Z as a different game from the row's 9/27 19:05Z, refused
# the link 195 times and unlinked it 95 times. The page showed Kalshi's Extra
# Innings and First Inning Run (same segment, carried by a twin merge) but not
# Kalshi's winner.
#
# The carry is the contract, fenced so it can never put one game's price on
# the next game of a series:
#   * MLB only (`kxmlb*`), a timed ticker, no doubleheader game number;
#   * forward only — the row starts AFTER the ticker's slot, within Kalshi's
#     two days. A game moved EARLIER (into a doubleheader, #8547) Kalshi
#     re-mints, and that path is untouched;
#   * the ticker's slot has passed, and no live row for this matchup exists on
#     the ticker's Eastern day — so the game did not happen when Kalshi said;
#   * the row is ESPN-anchored (the authority lists the game on the later day);
#   * Kalshi minted no KXMLBGAME ticker of its own that fits the row. In an
#     ordinary series every day has its own ticker, so the next day's row is
#     held by it and this refuses.
_KALSHI_POSTPONED_CARRY_PREFIX = "kxmlb"
_KALSHI_POSTPONED_CARRY_GAME_SERIES = "KXMLBGAME"
_KALSHI_POSTPONED_CARRY_MAX_HOURS = 48
_KALSHI_POSTPONED_CARRY_DEAD_STATUSES = ("postponed", "cancelled", "canceled")
_KALSHI_SEGMENT_MATCHUP_RE = re.compile(
    r"^[A-Z0-9]+-\d{2}[A-Z]{3}\d{2}\d{4}([A-Z]+?)(G\d)?(?:-|$)"
)


def _kalshi_postponed_carry_matchup(external_id) -> str | None:
    """The team block of a timed, single-game MLB ticker, or None.

    ``KXMLBRFI-26SEP261915CHCBOS`` → ``CHCBOS``. A doubleheader ticker
    (``…CHCBOSG1``) returns None: which game moved is not something the ticker
    can say, so the carry does not guess.
    """
    if _kalshi_prefix(external_id)[: len(_KALSHI_POSTPONED_CARRY_PREFIX)] != (
        _KALSHI_POSTPONED_CARRY_PREFIX
    ):
        return None
    m = _KALSHI_SEGMENT_MATCHUP_RE.match((external_id or "").upper())
    if not m or m.group(2):
        return None
    return m.group(1)


async def _kalshi_postponed_game_carries(
    session, external_id, ticker_date, event_id: int, *, now=None,
) -> bool:
    """True when Kalshi's postponement contract makes ``event_id`` the game
    this ticker names, although the ticker's date disagrees with it. #9120.

    Only consulted after :func:`_ticker_date_conflicts_with_event` has said
    "different game". Every missing signal returns False — the date guard's
    refusal stands.
    """
    from app.models.models import Event, FuturesMarket

    matchup = _kalshi_postponed_carry_matchup(external_id)
    start = ticker_start_utc(ticker_date)
    if matchup is None or start is None:
        return False
    now = now or datetime.now(timezone.utc)
    if now < start:
        return False

    ev = (
        await session.execute(
            select(
                Event.id, Event.commence_time, Event.espn_id, Event.sport_id,
                Event.home_team_id, Event.away_team_id,
                Event.home_team_name, Event.away_team_name,
            ).where(Event.id == event_id)
        )
    ).first()
    if ev is None or not ev.espn_id or not isinstance(ev.commence_time, datetime):
        return False
    ec = ev.commence_time if ev.commence_time.tzinfo else ev.commence_time.replace(tzinfo=timezone.utc)
    gap_hours = (ec - start).total_seconds() / 3600
    if not 0 < gap_hours <= _KALSHI_POSTPONED_CARRY_MAX_HOURS:
        return False

    # The game did not happen when Kalshi said: no live row for this matchup on
    # the ticker's Eastern day. Names in either orientation, and ids when the
    # row has both, so a row minted under another spelling still counts.
    day = start.astimezone(_KALSHI_TICKER_TZ).date()
    day_start = datetime(day.year, day.month, day.day, tzinfo=_KALSHI_TICKER_TZ)
    day_end = day_start + timedelta(days=1)
    same_matchup = [
        and_(Event.home_team_name == ev.home_team_name, Event.away_team_name == ev.away_team_name),
        and_(Event.home_team_name == ev.away_team_name, Event.away_team_name == ev.home_team_name),
    ]
    if ev.home_team_id is not None and ev.away_team_id is not None:
        same_matchup += [
            and_(Event.home_team_id == ev.home_team_id, Event.away_team_id == ev.away_team_id),
            and_(Event.home_team_id == ev.away_team_id, Event.away_team_id == ev.home_team_id),
        ]
    on_ticker_day = (
        await session.execute(
            select(func.count()).select_from(Event).where(
                Event.sport_id == ev.sport_id,
                Event.id != ev.id,
                Event.commence_time >= day_start.astimezone(timezone.utc),
                Event.commence_time < day_end.astimezone(timezone.utc),
                or_(Event.status.is_(None), Event.status.notin_(_KALSHI_POSTPONED_CARRY_DEAD_STATUSES)),
                or_(*same_matchup),
            )
        )
    ).scalar()
    if on_ticker_day:
        return False

    # Kalshi minted no game ticker of its own for the later game.
    venue_tickers = (
        await session.execute(
            select(FuturesMarket.external_id).where(
                FuturesMarket.source == "kalshi",
                FuturesMarket.external_id.like(
                    f"{_KALSHI_POSTPONED_CARRY_GAME_SERIES}-%{matchup}%"
                ),
            )
        )
    ).scalars().all()
    for other in venue_tickers:
        other_td = extract_game_date_from_ticker(other)
        if other_td is not None and not _ticker_date_conflicts_with_event(
            other_td, ec, _KALSHI_POSTPONED_CARRY_GAME_SERIES.lower(),
        ):
            return False

    logger.info(
        "Kalshi postponement carry (#9120): %s (slot %s) names event %d "
        "(commence %s, %.1fh later) — no row on the slot's day, no ticker of "
        "Kalshi's own for the later game",
        external_id, start.isoformat(), ev.id, ec.isoformat(), gap_hours,
    )
    return True


def venue_game_start(market):
    """A Polymarket market's own fixture instant, tz-aware UTC, or None.

    Reads ``market_metadata['venue_game_start']`` — Gamma's ``startTime`` /
    ``gameStartTime``, stamped at ingest by ``tasks.polymarket``. See that stamp
    for why ``commence_time`` cannot answer this: it carries Gamma's
    ``startDate``, the LISTING time, which for three consecutive fixtures of one
    series read 13:00Z on three days a week before any of them was played.

    Returns None for every "no signal" case — no metadata, a row ingested before
    the stamp existed, an unparseable value — because the guard above it must
    fail OPEN. A market that has not yet been re-polled is indistinguishable
    here from one the venue gives no fixture time for, and neither is grounds to
    refuse a link.

    The parse is :func:`_parse_venue_game_start` so the group-wide reader can ask
    the same question of a PARENT row's metadata without a second spelling of it.
    """
    return _parse_venue_game_start(getattr(market, "market_metadata", None))


def _parse_venue_game_start(meta):
    """``venue_game_start`` out of one row's ``market_metadata``, or None.

    #9117: an MLB "time TBD" stamp comes back as its game day's stand-in
    instant (:func:`_mlb_tbd_game_day`), never as a 3:33 AM first pitch. A
    WNBA placeholder (:func:`_wnba_tbd_game_day`) is returned as the venue gave
    it: 17:00Z already IS 1 PM Eastern all season, so it is its own stand-in.
    """
    parsed = _parse_raw_venue_game_start(meta)
    if parsed is None:
        return None
    day = _mlb_tbd_game_day(meta, parsed)
    if day is None:
        return parsed
    game_date, offset = day
    return (
        datetime.combine(game_date, _MLB_TBD_STAND_IN_LOCAL, tzinfo=timezone.utc)
        - offset
    )


def _parse_raw_venue_game_start(meta):
    """The stamp exactly as the venue gave it, tz-aware UTC, or None."""
    if not isinstance(meta, dict):
        return None
    raw = meta.get("venue_game_start")
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(
            raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        )
    except (ValueError, TypeError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


#: #9117 — MLB's "time TBD" sentinel. A game whose first pitch is not yet set is
#: published at 3:33:00 AM in the park's own zone: the MLB Stats API gives
#: 2026-09-29T07:33Z for the Red Sox @ Yankees Wild Card opener and 10:33Z for
#: Cubs @ Padres at Petco, both with ``status.startTimeTBD=true``, and Gamma
#: copies the instant verbatim into ``startTime`` (``eventDate`` 2026-09-29).
#: Read as a first pitch it sits 12.5h from our rows, so #4965's ±3h guard
#: refused all three Wild Card markets for a day. Only ``mlb-`` slugs: that is
#: the league the sentinel was measured on, and no real MLB game starts at
#: 3:33 AM anywhere in these zones.
_MLB_TBD_SLUG_PREFIX = "mlb-"
_MLB_TBD_LOCAL_CLOCK = (3, 33, 0)
_MLB_TBD_ZONE_NAMES = (
    "America/New_York", "America/Chicago", "America/Denver",
    "America/Phoenix", "America/Los_Angeles",
)
#: Where a TBD game is centred for anything that needs an instant (the scorer,
#: the relink finders): 4 PM in the park's zone, mid-slate for an MLB day. The
#: guard never judges by it; it compares the local DATE.
_MLB_TBD_STAND_IN_LOCAL = datetime(1, 1, 1, 16).time()


def _mlb_tbd_zones():
    try:
        from zoneinfo import ZoneInfo
        return tuple(ZoneInfo(name) for name in _MLB_TBD_ZONE_NAMES)
    except Exception:  # pragma: no cover - no tzdata: never read a date-only stamp
        return ()


_MLB_TBD_ZONES = _mlb_tbd_zones()


def _mlb_tbd_game_day(meta, instant):
    """``(local game date, UTC offset)`` when ``instant`` is MLB's TBD stamp.

    None for everything else: a non-MLB slug, a real first pitch, no tzdata.
    """
    slug = meta.get("polymarket_event_slug") if isinstance(meta, dict) else None
    if not isinstance(slug, str) or not slug.startswith(_MLB_TBD_SLUG_PREFIX):
        return None
    for zone in _MLB_TBD_ZONES:
        local = instant.astimezone(zone)
        if (local.hour, local.minute, local.second) == _MLB_TBD_LOCAL_CLOCK:
            if local.microsecond == 0:
                return local.date(), local.utcoffset()
    return None


#: WNBA's placeholder: a playoff game Polymarket lists before its tip-off is
#: set carries ``startTime`` = its ``eventDate`` at exactly 17:00:00Z. Measured
#: 2026-09-30 ~11:40Z on all four conditional games Gamma listed on 09-25
#: (1081046-1081049, ``wnba-ind-las-2026-10-01`` et al.). Gamma re-times each
#: one only once the league does, and until then #4965's ±3h guard refuses the
#: real row: Fever @ Aces Game 3 (ESPN 401918022, 10-02T01:00Z, 8h from the
#: stamp) had no Polymarket price for 79 passes after the series went 1-1, and
#: the Game 2 legs sat refused from 09-25 to 09-27 the same way.
#:
#: 17:00Z is ALSO a real tip-off (1 PM Eastern: Minnesota @ Connecticut
#: 2026-09-20, Phoenix @ Dallas 09-19), so unlike MLB's 3:33 AM it cannot mean
#: "TBD" alone. Reading it as the Eastern DAY costs a real 17:00Z game nothing:
#: its row is on that day, and one pair of WNBA teams never plays twice in a day.
#: The slug's own date must equal the stamp's UTC date, which every placeholder
#: satisfies and a stamp from another fixture does not. Only ``wnba-`` slugs:
#: the league it was measured on.
_WNBA_TBD_SLUG_PREFIX = "wnba-"
_WNBA_TBD_UTC_CLOCK = (17, 0, 0)
_WNBA_TBD_ZONE_NAME = "America/New_York"


def _wnba_tbd_zone():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(_WNBA_TBD_ZONE_NAME)
    except Exception:  # pragma: no cover - no tzdata: never read a date-only stamp
        return None


_WNBA_TBD_ZONE = _wnba_tbd_zone()


def _wnba_tbd_game_day(meta, instant):
    """``(Eastern game date, Eastern UTC offset)`` for WNBA's placeholder stamp.

    None for everything else: a non-WNBA slug, any other clock, a slug whose
    date is not the stamp's, no tzdata.
    """
    if _WNBA_TBD_ZONE is None:
        return None
    slug = meta.get("polymarket_event_slug") if isinstance(meta, dict) else None
    if not isinstance(slug, str) or not slug.startswith(_WNBA_TBD_SLUG_PREFIX):
        return None
    utc = instant.astimezone(timezone.utc)
    if (utc.hour, utc.minute, utc.second, utc.microsecond) != (*_WNBA_TBD_UTC_CLOCK, 0):
        return None
    if slug[-10:] != utc.date().isoformat():
        return None
    return utc.date(), utc.astimezone(_WNBA_TBD_ZONE).utcoffset()


def venue_game_day(market):
    """``(date, offset)`` when the venue gave only a DATE for this game. #9117.

    None when the venue gave a real instant (or nothing), so every caller that
    gets None keeps the ±3h rule exactly as it was.
    """
    meta = getattr(market, "market_metadata", None)
    parsed = _parse_raw_venue_game_start(meta)
    if parsed is None:
        return None
    return _mlb_tbd_game_day(meta, parsed) or _wnba_tbd_game_day(meta, parsed)


def _venue_game_day_disagrees(market, commence) -> bool:
    """Is ``commence`` on another local day than the one the venue named? #9117.

    False whenever the venue named no date-only day, or ``commence`` is absent,
    so this can only ever refuse a row in the MLB TBD case.
    """
    day = venue_game_day(market)
    if day is None or not isinstance(commence, datetime):
        return False
    game_date, offset = day
    ec = commence if commence.tzinfo else commence.replace(tzinfo=timezone.utc)
    return (ec.astimezone(timezone.utc) + offset).date() != game_date


def _venue_fixture_disagrees(market, commence) -> bool:
    """Would #4965's fixture guard refuse a row starting at ``commence``? Pure.

    The guard's whole decision, minus the DB read of the event's start, so the
    scorer can ask it BEFORE ranking (#9427). A day-only stamp is judged by day
    (#9117); a real instant by ±``_PM_FIXTURE_MAX_DIFF_HOURS``. Fails OPEN when
    either side is missing, exactly as the guard does, and for every source
    but Polymarket, which is the only one the guard judges (#8373's gate).
    """
    if getattr(market, "source", None) != "polymarket":
        return False
    if venue_game_day(market) is not None:
        return _venue_game_day_disagrees(market, commence)
    fixture = venue_game_start(market)
    if fixture is None or not isinstance(commence, datetime):
        return False
    ec = commence if commence.tzinfo else commence.replace(tzinfo=timezone.utc)
    return abs((fixture - ec).total_seconds()) / 3600 > _PM_FIXTURE_MAX_DIFF_HOURS


async def _check_polymarket_fixture_reason(session, event_id: int, market):
    """Why linking this Polymarket market to ``event_id`` must be refused.

    #4965. Polymarket publishes ONE game market per date, and all of a series
    carry the identical ``name`` ("Texas Rangers vs. Seattle Mariners"). The
    matcher's only time reference for a Polymarket market was
    ``commence_time`` — Gamma's listing stamp — so nothing distinguished
    Monday's market from Wednesday's, and three dates of one series linked to a
    single event row. The blend then read whichever leg it found first: on event
    15308638 that was the Sep 8 market, already settled at Texas 0.986, rendered
    as **1.4% against a 26-30% six-source consensus**.

    Compares the venue's own UTC fixture instant against the candidate event's
    ``commence_time``. Fails OPEN whenever either side is missing — an
    over-refusing guard silently drops real markets, which is worse than the
    duplicate it would prevent.
    """
    fixture = venue_game_start(market)
    if fixture is None:
        return None  # no signal — see the docstring on venue_game_start

    event_commence = await _event_commence_time(session, event_id)
    if event_commence is None:
        return None  # no signal on the event side either

    ec = (
        event_commence if event_commence.tzinfo
        else event_commence.replace(tzinfo=timezone.utc)
    )
    # #9117: the venue named a day, not a first pitch, so the question is the
    # day. A TBD stamp read as an instant refused all three Wild Card markets.
    if venue_game_day(market) is not None:
        if _venue_game_day_disagrees(market, ec):
            logger.warning(
                "Venue-fixture linkage blocked (#9117): polymarket %s names "
                "game day %s (time TBD) but event %d is on another day (%s)",
                market.external_id, venue_game_day(market)[0], event_id,
                ec.isoformat(),
            )
            return _REFUSAL_VENUE_FIXTURE
        return None
    # The scorer pre-filters on this same predicate (#9427), so the row it
    # offers is never one this line refuses.
    if _venue_fixture_disagrees(market, ec):
        diff_hours = abs((fixture - ec).total_seconds()) / 3600
        logger.warning(
            "Venue-fixture linkage blocked (#4965): polymarket %s (fixture=%s) "
            "would link to event %d (commence=%s) — %.1fh apart, so these are "
            "different games",
            market.external_id, fixture.isoformat(), event_id,
            ec.isoformat(), diff_hours,
        )
        return _REFUSAL_VENUE_FIXTURE
    return None


async def _event_sport_key(session, event) -> Optional[str]:
    """``sports.key`` of ``event``'s sport, or ``None`` when it has none."""
    if not getattr(event, "sport_id", None):
        return None
    from app.models.models import Sport as _Sport
    return (await session.execute(
        select(_Sport.key).where(_Sport.id == event.sport_id)
    )).scalar_one_or_none()


def _is_polymarket_catchall_shadow(event) -> bool:
    """Is this row one Polymarket minted for itself, carrying no schedule id? #7904.

    THE SHIP: NHL opening week shows each game once, as its NHL card. Polymarket
    names NHL clubs by nickname, so its venue ingest filed a row per game in
    ``icehockey_other`` weeks before StatPal or ESPN scheduled it (29 upcoming on
    2026-09-28, Oct 5 → Oct 25). When the league row arrives the serve-time fold
    joins the two only in the SAME orientation, because it copies home/away
    numbers; the minter reads "Sharks vs. Blues" home-first, and 4 of the 10
    Oct 8 shadows sit reversed against ESPN (`Blues @ Sharks` beside ESPN's
    SJ @ STL row 15169788). Those stay two cards, each holding one venue.

    The shadow's own link never reaches the finder: the venue instant agrees
    with the row (the re-date made it so), so ``_venue_instant_disowns_link``
    says no. This names that row so the caller can ask the #5544 finder the
    question directly — which ONE real covered-league row sits at the venue's
    minute. Moving the market there orients it by outcome name (measured on
    2026-09-28: reversed shadow 15304618 → 15168042 served Polymarket 0.625
    beside Kalshi 0.64). The shadow is left standing for #1946's drain; with no
    markets and no blend key it folds either way round.

    Every clause is the row's own provenance, never a name:

    * minted on the venue's clock (``commence_time_source`` is Polymarket's);
    * no provider id of any kind — no ``external_id``, ``espn_id`` or
      ``statpal_fixture_id``. A row somebody scheduled is never a shadow;
    * ``scheduled``. A live row's score question outranks a card count, and a
      finished or retired row belongs to other arms.

    The ``*_other`` sport key is the caller's check (it needs a query).
    """
    return (
        _is_polymarket_venue_mint(event)
        and getattr(event, "status", None) == "scheduled"
    )


def _is_polymarket_venue_mint(event) -> bool:
    """The provenance half of :func:`_is_polymarket_catchall_shadow`, any status. #7904.

    Venue clock, no provider id of any kind. The RETIRED arm needs this without
    the ``scheduled`` clause: #5532's arm voided the NHL preseason shadows while
    their Gamma listing stamp looked past, and their markets stayed on the voided
    row. Such a row still says which SPORT the game is, which is all the retired
    arm borrows from it (see its call site).
    """
    return (
        getattr(event, "commence_time_source", None) == POLYMARKET_VENUE_COMMENCE_SOURCE
        and getattr(event, "external_id", None) is None
        and getattr(event, "espn_id", None) is None
        and getattr(event, "statpal_fixture_id", None) is None
    )


#: The registry's provenance tag for a row Kalshi's own market minted (#2020).
_KALSHI_MINT_TAG = "provenance:source:kalshi"


def _is_kalshi_self_mint(event) -> bool:
    """Is this row one a Kalshi market minted for itself, carrying no schedule id? #6720.

    THE SHIP: a soccer match's page carries Kalshi's price. When a Kalshi game
    market finds no row, ruling 048 mints one from the market's own label and
    Kalshi's close time (+3h in soccer). Every later Kalshi market of that game
    then sits on the mint, and the real fixture — scheduled by the sportsbooks,
    ESPN or StatPal — shows no Kalshi at all (Leganés v Castellón 2026-09-28:
    4 Kalshi markets on 15318965, 0 on 15316746).

    This is the Kalshi twin of :func:`_is_polymarket_venue_mint`, and it exists
    because the arm that used to revalidate market-born rows reads
    ``external_id LIKE 'pm_%'`` — a shape the registry has not written since
    2026-08-17 (production: 0 such rows created in 120 days), so it is dead.

    Every clause is the row's own provenance, never a name: the registry's
    Kalshi source tag, and no provider id of any kind (``external_id``,
    ``espn_id``, ``statpal_fixture_id``). A row somebody scheduled never
    qualifies, whoever minted it.
    """
    tags = getattr(event, "event_tags", None) or []
    return (
        _KALSHI_MINT_TAG in tags
        and getattr(event, "external_id", None) is None
        and getattr(event, "espn_id", None) is None
        and getattr(event, "statpal_fixture_id", None) is None
    )


def _kalshi_tennis_listing_window(game_date):
    """Where a Kalshi tennis ticker's match can be played: ``(lo, hi)``. #9624.

    A Kalshi tennis ticker's date is the day the DRAW was listed, not the day of
    play (:func:`is_kalshi_match_segment_ticker`). Measured on the specimen,
    2026-09-29: ``KXATPDOUBLES-26SEP28BOLVAVMOCWAT`` is Tokyo Round of 16
    doubles, and the match is scheduled 2026-10-01 01:00Z — 73h after its
    ticker's date, so the date-only window (−6h/+30h) ends two days short.

    The far bound is :data:`~app.utils.tennis_twin_pairs.MAX_TWIN_SEPARATION`,
    measured on the same relation (a draw-date ghost against its played match:
    median 25h, p90 67h, 96h keeps 170/172). The near bound is the date-only
    window's own −6h. Play never precedes the draw.
    """
    from app.utils.tennis_twin_pairs import MAX_TWIN_SEPARATION

    return game_date - timedelta(hours=6), game_date + MAX_TWIN_SEPARATION


def _doubles_pairs_on_opposite_sides(team_a, team_b, home, away) -> bool:
    """Both of a doubles market's pairs name the row's two DIFFERENT pairs. #9624.

    :func:`_doubles_pair_match` is the one-to-one partner test (#8722), stricter
    than :func:`_fuzzy_team_match`'s containment: every partner of one pair must
    land inside exactly one partner of the other. A side that is not exactly two
    partners fails it, so a singles row never passes.
    """
    return (
        (_doubles_pair_match(team_a, home) and _doubles_pair_match(team_b, away))
        or (_doubles_pair_match(team_a, away) and _doubles_pair_match(team_b, home))
    )


async def _kalshi_self_mint_real_fixture(
    session, matchup, market, linked_event, *, mint_sport_key=None,
):
    """The ONE scheduled row a Kalshi market on its own mint belongs to, or None. #6720.

    The #5544 finder cannot answer this: it needs the ticker's HHMM, and soccer
    and MMA tickers carry a date only (``KXLALIGA2GAME-26SEP28LEGCAS``). The
    scorer cannot either — it prefers the mint, whose names ARE the market's.
    So this asks the narrow question directly, failing closed at every step:

      1. a Kalshi market with a ticker date and two named sides;
      2. candidates in the mint's OWN sport, inside the window the forward path
         searches for that ticker (±3h of an HHMM, else −6h/+30h of the date);
      3. each candidate carries a schedule id (``external_id``, ``espn_id`` or
         ``statpal_fixture_id``) and is not retired — never another mint;
      4. both sides pass :func:`_fuzzy_team_match` (accent-folded), in either
         orientation, and EXACTLY ONE row qualifies. Zero: the schedule has not
         carried the game yet, and the next pass asks again. Two: a twin pair or
         a doubleheader, which is #1946's to tell apart, not this pass's.

    THE TENNIS ARM (#9624), doubles only — ``mint_sport_key`` is ``tennis*``.
    Seven Tokyo doubles matches were each stored twice on 2026-09-29: the
    Kalshi mint (``tennis_atp``, dated its ticker's listing day, ``suspended``,
    "No result reported · Sep 28") and the StatPal row (``tennis_other``, the
    real Oct 1 01:00Z), each holding one venue's price. Three steps differ:

      * step 2's sport is the mint's own OR the ``tennis_other`` bucket — the
        forward path's own carve-out (:func:`_is_cross_sport_link`), so ATP
        never reaches WTA — and the window is
        :func:`_kalshi_tennis_listing_window`, because the ticker names the draw
        day, not the day of play;
      * step 4 is :func:`_doubles_pairs_on_opposite_sides`, the one-to-one
        partner test, never a surname containment;
      * a singles market is not this arm's. Singles mints are folded by the
        twin sweeps (``tennis_twin_pairs``, the #5821 container sweep) and a
        surname-only name test was never measured here (#9584's "Sun v Sun").

    Ruling 048 is untouched: no event absorbs another and the mint is left
    standing. Only the market's pointer moves, onto the row the forward path
    would have chosen had it existed first, and the caller routes it through the
    same duplicate-linkage guard the forward path uses.
    """
    from app.models.models import Event, Sport

    if getattr(market, "source", None) != "kalshi" or not matchup.team_b:
        return None
    game_date = extract_game_date_from_ticker(getattr(market, "external_id", None))
    if game_date is None or not getattr(linked_event, "sport_id", None):
        return None
    tennis = _sport_family(mint_sport_key) == "tennis"
    if tennis:
        if pair_shape(matchup.team_a, matchup.team_b) is not True:
            return None  # singles — see "THE TENNIS ARM" above
        lo, hi = _kalshi_tennis_listing_window(game_date)
        sport_clause = Sport.key.like("tennis%")
    else:
        start = ticker_start_utc(game_date)
        if start is not None:
            lo, hi = start - timedelta(hours=3), start + timedelta(hours=3)
        else:
            lo, hi = game_date - timedelta(hours=6), game_date + timedelta(hours=30)
        sport_clause = Event.sport_id == linked_event.sport_id

    candidates = (await session.execute(
        select(
            Event.id, Event.sport_id, Event.home_team_name, Event.away_team_name,
            Sport.key.label("sport_key"),
        )
        .join(Sport, Sport.id == Event.sport_id)
        .where(
            sport_clause,
            Event.id != linked_event.id,
            Event.commence_time >= lo,
            Event.commence_time <= hi,
            Event.status.notin_(sorted(RETIRED_STATUSES)),
            or_(
                Event.external_id.isnot(None),
                Event.espn_id.isnot(None),
                Event.statpal_fixture_id.isnot(None),
            ),
        )
    )).all()
    if tennis:
        confirmed = [
            row for row in candidates
            if not _is_cross_sport_link(
                mint_sport_key, row.sport_key, allow_unclassified_bucket=False,
            )
            and _doubles_pairs_on_opposite_sides(
                matchup.team_a, matchup.team_b,
                row.home_team_name, row.away_team_name,
            )
        ]
    else:
        confirmed = [
            row for row in candidates
            if _names_both_sides(
                matchup.team_a, matchup.team_b,
                row.home_team_name, row.away_team_name,
            )
        ]
    if len(confirmed) != 1:
        if confirmed:
            logger.info(
                "Kalshi self-mint relink declined for %s: %d scheduled rows %s "
                "name the game — ambiguous, leaving it on event %d",
                market.external_id, len(confirmed),
                [row.id for row in confirmed], linked_event.id,
            )
        return None
    row = confirmed[0]
    logger.info(
        "Kalshi self-mint relink (%s): %s is scheduled event %d — moving it "
        "off its own mint %d",
        "#9624 tennis" if tennis else "#6720",
        market.external_id, row.id, linked_event.id,
    )
    return {"event_id": row.id, "sport_id": row.sport_id}


def _is_polymarket_mens_college_game(market) -> bool:
    return venue_named_league(
        getattr(market, "source", None),
        getattr(market, "external_id", None),
        getattr(market, "market_metadata", None),
    ) == "basketball_ncaab"


async def _venue_confirmed_covered_fixture(
    session, matchup, market, linked_event, *,
    window: Optional[timedelta] = None,
    exclude_retired: bool = False,
    allow_kalshi_ticker: bool = False,
    within_sport: Optional[str] = None,
):
    """The real covered-league fixture this market's OWN venue instant names. #5544.

    ``within_sport`` (#7904): the catch-all shadow arm passes the sport of the
    `<sport>_other` row the market sits on, and the resolver keeps only that
    sport's leagues. Every other caller leaves it None.

    ``allow_kalshi_ticker`` (#8547): the venue-instant relink alone also asks
    this of a Kalshi game ticker. The instant is the ticker's HHMM
    (:func:`_kalshi_game_ticker_instant`) and the league is the one the ticker
    PREFIX names (``kxmlbgame`` → ``baseball_mlb``), which must be a covered
    league. Kalshi's short names ("New York Y") cannot pass the exact-name
    resolver, and the prefix is the venue's own statement of the league. The
    split-squad tie-break reads Gamma and is Polymarket only. Every other caller
    leaves this False, so condition 1 below still holds for them.

    ``window`` / ``exclude_retired`` (#8547): the venue-instant relink asks this
    finder a NARROWER question than the phantom and retired-row arms — "which
    row sits at the venue's minute", not "which row is within the guard's ±3h" —
    because the row it is leaving is itself inside ±3h. Both default to the
    behaviour every earlier caller was measured on.

    CERT-2708's finding, and the half the minting refusal cannot reach. Declining
    to mint stops the next phantom; it does nothing for the ones already
    standing, and their markets do not migrate on their own. Measured on
    production 2026-09-12: four real MLB fixtures serve 0 markets while a
    listing-time phantom holds each one's Polymarket price, and Phase 1.5 walks
    past them every 15 minutes. The scorer is why — reproduced on the exact sha,
    it picks phantom 15310210 at **30.5729** over the real 15310673, so
    ``better_match`` comes back as the row we are already on, the pass sees no
    improvement, and the ``is_auto_created`` arm falls through to ``pass``.

    WHAT MAKES THIS DECIDABLE WITHOUT A NEW SIGNAL. The phantom is already
    known-bad by a guard this module has shipped since #4965: its
    ``commence_time`` is Gamma's ``startDate``, the LISTING stamp, so
    :func:`_check_polymarket_fixture_reason` puts it ~147h from the venue's own
    fixture instant and would refuse the link outright. That guard was only ever
    asked about a PROPOSED link, never about the one already in place. The caller
    asks it about the current link first; this function is only reached once the
    venue has said "the row you are on is not this game".

    So the move is not name-and-time absorption and ruling 048 is untouched
    (gotcha #32): no event absorbs another, nothing is deleted, and the phantom
    row stays exactly where it is for #1946's id-keyed drain to reach. Only the
    market's ``event_id`` moves — from a row the venue refuses to the row the
    venue names.

    FOUR CONDITIONS, EVERY ONE FAILING CLOSED — this MOVES a link rather than
    declining one, so the safe direction is inverted from the rest of this file:

      1. Polymarket only. Kalshi states its referent in the ticker and has arm
         (a)/(b) of the linkage guard for it. The one exception is the
         venue-instant relink's ``allow_kalshi_ticker`` (#8547, above).
      2. ``covered_league_for_matchup`` — the SAME resolver the minting refusal
         calls, so the two halves of #5544 cannot drift onto two answers. NPB,
         CPBL, FIBA and the European hockey rows resolve to nothing here and are
         never touched, which is the measured reason that refusal is club-level
         and not family-level. Called here with ``unambiguous_only=True``
         (#6377): one list and one resolver still, but this arm needs the league
         NAMED and the minting refusal only needs it to EXIST, so a matchup
         whose clubs field two covered codes stops here instead of being
         tie-broken onto one of them. A men's college basketball market on a
         catch-all uses the game's slug for the league and requires an ESPN
         fixture within 15 minutes of the venue's published start.
      3. The candidate is NOT itself auto-created, and is not the row we are on.
         Moving a market between two phantoms is churn wearing a fix's clothes.
      4. Its ``commence_time`` is inside ``_PM_FIXTURE_MAX_DIFF_HOURS`` of the
         venue instant, and EXACTLY ONE candidate qualifies. Zero means the
         schedule has not carried the game yet — the forward path will link it
         when it does, which is the minting half's whole argument. More than one
         means a doubleheader or a twin pair, and a pass that cannot tell them
         apart must not pick; #1946 owns that, not this. ONE exception (#8396):
         exactly two, the venue's own ``teams[].ordering`` home/away marker
         fitting exactly one of them — a split-squad pair, told apart by the
         venue — see :func:`_split_pair_by_venue_home`.

    Returns a ``better_match``-shaped dict, or None to leave the link alone.
    """
    from app.models.models import Event, Sport

    is_kalshi = allow_kalshi_ticker and market.source == "kalshi"
    if market.source != "polymarket" and not is_kalshi:
        return None

    fixture = (
        _kalshi_game_ticker_instant(market) if is_kalshi
        else venue_game_start(market)
    )
    if fixture is None:
        return None  # no signal — see the docstring on venue_game_start

    college_shadow = (
        within_sport == "basketball" and _is_polymarket_mens_college_game(market)
    )
    if is_kalshi:
        league = _kalshi_game_ticker_league(market)
    elif college_shadow:
        # A Division I game can have a non-Division I opponent, so the two
        # clubs need not share a registered league. Require an ESPN fixture at
        # the venue's published start instead.
        league = "basketball_ncaab"
        if window is None or window > _PM_VENUE_SAME_GAME:
            window = _PM_VENUE_SAME_GAME
    else:
        # `unambiguous_only` (#6377): this arm searches ONE league key for the
        # row it will move a market onto, so a tie-break between two codes the
        # clubs both field is a wrong-sport attachment rather than a missed one.
        # See the resolver's docstring for the measured AFL/AFLW pair.
        league = await covered_league_for_matchup(
            session, matchup.team_a, matchup.team_b, unambiguous_only=True,
            within_sport=within_sport,
        )
    if league is None:
        return None

    if window is None:
        window = timedelta(hours=_PM_FIXTURE_MAX_DIFF_HOURS)
    retired_clause = (
        [Event.status.notin_(sorted(RETIRED_STATUSES))] if exclude_retired else []
    )
    schedule_clause = [Event.espn_id.is_not(None)] if college_shadow else []
    candidates = (await session.execute(
        select(
            Event.id, Event.sport_id, Event.home_team_name, Event.away_team_name,
        )
        .join(Sport, Sport.id == Event.sport_id)
        .where(
            # The league key the resolver returned, exactly. The phantom sits on
            # the `<prefix>_other` catch-all, so this alone excludes it — but
            # condition 3 below states that independently rather than relying on
            # a bucket name to carry a correctness property.
            Sport.key == league,
            Event.id != linked_event.id,
            or_(
                Event.external_id.is_(None),
                ~Event.external_id.startswith("pm_"),
            ),
            Event.commence_time >= fixture - window,
            Event.commence_time <= fixture + window,
            *retired_clause,
            *schedule_clause,
        )
    )).all()

    # The team test stays in Python: `_fuzzy_team_match` is what every other arm
    # of this pass compares with, and re-expressing it in SQL would be a second
    # definition of "same club" that could drift from the one above it.
    confirmed = [
        row for row in candidates
        if _names_both_sides(
            matchup.team_a, matchup.team_b,
            row.home_team_name, row.away_team_name,
        )
    ]
    if len(confirmed) == 2 and not is_kalshi:
        # #8396: a split-squad pair is two real games, and the venue says
        # which one it prices by its own home marker. `None` = still refuse.
        split = await _split_pair_by_venue_home(market, confirmed)
        if split is not None:
            confirmed = [split]

    if len(confirmed) != 1:
        if confirmed:
            logger.info(
                "Venue-confirmed relink declined for %s %s: %d real %s "
                "fixtures sit within %s of %s (%s) — ambiguous, leaving the "
                "link on event %d for #1946",
                market.source, market.external_id, len(confirmed), league,
                window, fixture.isoformat(),
                [row.id for row in confirmed], linked_event.id,
            )
        return None

    row = confirmed[0]
    logger.info(
        "Venue-confirmed relink (#5544): %s %s names %s, which is real "
        "%s event %d — moving it off event %d",
        market.source, market.external_id, fixture.isoformat(), league, row.id,
        linked_event.id,
    )
    return {"event_id": row.id, "sport_id": row.sport_id}


def _kalshi_game_ticker_prefix(market) -> Optional[str]:
    """The lowercased series prefix of a Kalshi ``WRONG_GAME_PREFIXES`` ticker, or None."""
    if getattr(market, "source", None) != "kalshi":
        return None
    ext = (getattr(market, "external_id", None) or "").lower()
    prefix = ext.split("-")[0] if "-" in ext else ext
    return prefix if prefix in WRONG_GAME_PREFIXES else None


def _kalshi_game_ticker_instant(market) -> Optional[datetime]:
    """The UTC start a Kalshi game ticker's HHMM names, or None. #8547.

    Only a ``WRONG_GAME_PREFIXES`` game ticker (one game, one start). Props share
    the game's ticker token but are deliberately outside that set, and a
    date-only ticker has no minute to compare. Every no-signal case is None.
    """
    if _kalshi_game_ticker_prefix(market) is None:
        return None
    return ticker_start_utc(extract_game_date_from_ticker(market.external_id))


def _kalshi_game_ticker_league(market) -> Optional[str]:
    """The covered league a Kalshi game ticker's prefix names, or None. #8547."""
    prefix = _kalshi_game_ticker_prefix(market)
    league = KALSHI_TICKER_TO_SPORT_KEY.get(prefix) if prefix else None
    return league if _sport_key_is_odds_api_covered(league) else None


def _market_venue_instant(market) -> Optional[datetime]:
    """The instant the market's own venue gives for its game, or None. #8547.

    Polymarket: Gamma's ``startTime`` (:func:`venue_game_start`). Kalshi: a game
    ticker's HHMM (:func:`_kalshi_game_ticker_instant`). Anything else: None.
    """
    source = getattr(market, "source", None)
    if source == "polymarket":
        return venue_game_start(market)
    if source == "kalshi":
        return _kalshi_game_ticker_instant(market)
    return None


def _venue_instant_disowns_link(market, linked_event) -> bool:
    """Does this market's own venue instant name a different game? #8547.

    True only when the venue's instant (:func:`_market_venue_instant`) sits at
    least :data:`_PM_VENUE_NAMES_ANOTHER_GAME` from the ``commence_time`` of the
    row the market is linked to. Pure and in-memory, so the 15-minute pass pays
    for the finder's query only on the rare link that fails this test.

    False (leave the link alone) whenever either instant is missing, the market
    is a Kalshi ticker outside ``WRONG_GAME_PREFIXES`` or without HHMM, or it is
    neither venue. A missing instant is no signal, never a refusal.
    """
    fixture = _market_venue_instant(market)
    commence = getattr(linked_event, "commence_time", None)
    if fixture is None or not isinstance(commence, datetime):
        return False
    if commence.tzinfo is None:
        commence = commence.replace(tzinfo=timezone.utc)
    return abs(fixture - commence) >= _PM_VENUE_NAMES_ANOTHER_GAME


#: Bound on the one Gamma read the split-squad arm makes. The arm runs inside
#: the matcher's pass, so a slow venue must cost a refusal, not the beat.
_VENUE_HOME_FETCH_TIMEOUT_S = 10.0


def _venue_home_away(event_payload):
    """(home club, away club) from a Gamma event's ``teams[].ordering``, or None.

    #8396. Gamma marks each club of a game event ``ordering: "home"`` or
    ``"away"`` — for event 936779 ("Split Squad: Senators (A) vs. Canadiens
    (H)") Canadiens=home, Senators=away. That marker is the venue's own
    statement of WHICH game of a split-squad pair it prices; the title's word
    order is not (Polymarket writes "Senators vs. Canadiens" with the home club
    second), so the title is never read here.

    None unless there is exactly one ``home`` and exactly one ``away`` entry,
    each with a name — anything else is no marker, and the caller refuses.
    """
    if not isinstance(event_payload, dict):
        return None
    teams = event_payload.get("teams")
    if not isinstance(teams, list):
        return None
    sides: dict[str, list[str]] = {"home": [], "away": []}
    for team in teams:
        if not isinstance(team, dict):
            continue
        side = team.get("ordering")
        name = team.get("name") or team.get("alias")
        if side in sides and isinstance(name, str) and name.strip():
            sides[side].append(name.strip())
    if len(sides["home"]) != 1 or len(sides["away"]) != 1:
        return None
    return sides["home"][0], sides["away"][0]


async def _fetch_venue_home_away(polymarket_event_id: str):
    """The venue's home/away marker for one Gamma event, or None on ANY failure.

    Fails closed: this answer MOVES a link, so a timeout, a 404, a rate limit or
    a malformed payload is "no marker", never a guess.
    """
    import asyncio

    from app.services.polymarket_api import PolymarketAPIService

    service = PolymarketAPIService()
    try:
        payload = await asyncio.wait_for(
            service.get_event_by_id(polymarket_event_id),
            timeout=_VENUE_HOME_FETCH_TIMEOUT_S,
        )
    except Exception as exc:
        logger.info(
            "Split-squad home marker unavailable for polymarket event %s: %s",
            polymarket_event_id, exc,
        )
        return None
    finally:
        await service.close()
    return _venue_home_away(payload)


async def _split_pair_by_venue_home(market, pair):
    """The ONE row of a same-clubs pair whose home AND away match the venue's
    marker, or None. #8396.

    NHL preseason plays split-squad doubleheaders: Ottawa at Montreal AND
    Montreal at Ottawa at 23:00Z on 2026-09-26, both real (NHL 2026010065 /
    2026010064). Polymarket lists one of them, and says which by
    ``teams[].ordering``. Only a marker that fits exactly one row picks it;
    absent, fitting both (two rows for one game) or fitting neither — refuse.
    """
    meta = getattr(market, "market_metadata", None)
    pm_event_id = meta.get("polymarket_event_id") if isinstance(meta, dict) else None
    if not pm_event_id:
        return None

    marker = await _fetch_venue_home_away(str(pm_event_id))
    if marker is None:
        return None
    home, away = marker

    fits = [
        row for row in pair
        if _fuzzy_team_match(home, row.home_team_name)
        and _fuzzy_team_match(away, row.away_team_name)
    ]
    if len(fits) != 1:
        logger.info(
            "Split-squad relink declined for polymarket %s: venue home=%s "
            "away=%s fits %d of events %s",
            market.external_id, home, away, len(fits), [row.id for row in pair],
        )
        return None
    logger.info(
        "Split-squad relink (#8396): polymarket %s — venue home marker %s "
        "picks event %d of %s",
        market.external_id, home, fits[0].id, [row.id for row in pair],
    )
    return fits[0]


async def _check_duplicate_kalshi_linkage_reason(
    session, event_id: int, market, ticker_game_date, *,
    tennis_listing_date: bool = False,
) -> str | None:
    """Why linking this Kalshi market to ``event_id`` must be refused, if it must.

    Returns None to PROCEED, or one of ``_REFUSAL_EVENT_DATE`` /
    ``_REFUSAL_SIBLING_DATE`` / ``_REFUSAL_VENUE_FIXTURE`` to SKIP.

    Despite the name this is the linkage guard for BOTH venues: a Polymarket
    market is answered by :func:`_check_polymarket_fixture_reason` (arm (c),
    #4965) and returns before any of the Kalshi logic below. The name is kept
    because three call sites and their funnel keys carry it.

    Two independent comparisons for Kalshi, both live here:

      (a) #1811 — this market's TICKER DATE vs the CANDIDATE EVENT's
          commence_time. Applies to every Kalshi ticker class with a parseable
          date (totals, spreads, F3/F5/F7 periods, props), because a mis-linked
          totals market typically sits on an otherwise-healthy event with no
          game-winner sibling to compare against. Combat is exempt entirely;
          esports gets a wider (±12h) window, both for measured reasons stated
          above the constants.

      (b) pre-existing — this market's ticker date vs an EXISTING SIBLING Kalshi
          market's ticker date on the same event. Still scoped to game/map
          WINNER prefixes on both sides, unchanged.

    ``tennis_listing_date`` (#9624) is passed by Phase 1.5's tennis self-mint
    arm only. For a Kalshi tennis segment ticker it swaps arm (a)'s date-only
    rule for :func:`_kalshi_tennis_listing_window` — the window that arm
    searched. Every other caller leaves it False.
    """
    from app.models.models import FuturesMarket

    # ── (c) #4965: a Polymarket game market vs the candidate event ───────────
    # Its own arm rather than a branch of (a) because the SIGNAL is different in
    # kind: Kalshi states its referent in the ticker, Polymarket states it in an
    # explicit UTC instant the venue publishes beside the market.
    if market.source == "polymarket":
        return await _check_polymarket_fixture_reason(session, event_id, market)

    if market.source != "kalshi":
        return None  # Only guard Kalshi and Polymarket markets

    ext = (market.external_id or "").lower()
    prefix = ext.split("-")[0] if "-" in ext else ext

    # ── (a) #1811: ticker date vs the candidate event ────────────────────────
    # Derive the ticker date defensively: a caller that passes None must not
    # silently disable the guard.
    td = ticker_game_date or extract_game_date_from_ticker(market.external_id)
    if td is not None and not _is_combat_kalshi_prefix(prefix):
        event_commence = await _event_commence_time(session, event_id)
        if (
            tennis_listing_date
            and event_commence is not None
            and is_kalshi_match_segment_ticker(market.external_id)
        ):
            # #9624: the tennis self-mint arm's move. Arm (a) still runs, on
            # the window that arm searched — the ticker names the DRAW day, so
            # the date-only rule's 2 Eastern days refused the Tokyo doubles'
            # Oct 1 match for its own Sep 28 ticker.
            lo, hi = _kalshi_tennis_listing_window(td)
            ec = (
                event_commence if event_commence.tzinfo
                else event_commence.replace(tzinfo=timezone.utc)
            )
            ref_lo, ref_hi = (
                b if b.tzinfo else b.replace(tzinfo=timezone.utc) for b in (lo, hi)
            )
            if not ref_lo <= ec <= ref_hi:
                logger.warning(
                    "Event-date linkage blocked (#9624): tennis %s ticker=%s "
                    "would link to event %d (commence=%s) — outside the "
                    "listing-date window",
                    market.external_id, td.isoformat(), event_id, ec.isoformat(),
                )
                return _REFUSAL_EVENT_DATE
        elif _ticker_date_conflicts_with_event(
            td, event_commence, prefix,
        ) and not await _kalshi_postponed_game_carries(
            session, market.external_id, td, event_id,
        ):
            logger.warning(
                "Event-date linkage blocked (#1811): %s ticker=%s would link to "
                "event %d (commence=%s) — the ticker defines the referent, so "
                "the link is wrong",
                market.external_id, td.isoformat(), event_id,
                event_commence.isoformat() if event_commence else None,
            )
            return _REFUSAL_EVENT_DATE

    # ── (b) pre-existing sibling comparison ──────────────────────────────────
    if not _is_game_winner_kalshi_prefix(prefix):
        return None  # Only guard game/map-level markets

    # Find existing Kalshi game markets already linked to this event
    existing_result = await session.execute(
        select(FuturesMarket.id, FuturesMarket.external_id, FuturesMarket.name)
        .where(
            FuturesMarket.event_id == event_id,
            FuturesMarket.source == "kalshi",
            FuturesMarket.id != market.id,
        )
    )
    existing = existing_result.all()
    if not existing:
        return None  # No existing Kalshi markets — safe to link

    # Check if any existing market is a game market with a different date
    for row in existing:
        existing_ext = (row.external_id or "").lower()
        existing_prefix = existing_ext.split("-")[0] if "-" in existing_ext else existing_ext
        if not _is_game_winner_kalshi_prefix(existing_prefix):
            continue  # Skip non-game markets (props, totals, etc.)

        # Both are game markets — compare ticker dates
        existing_date = extract_game_date_from_ticker(row.external_id)
        if ticker_game_date and existing_date:
            # If dates differ by more than 4 hours, these are different games
            td1 = ticker_game_date if ticker_game_date.tzinfo else ticker_game_date.replace(tzinfo=timezone.utc)
            td2 = existing_date if existing_date.tzinfo else existing_date.replace(tzinfo=timezone.utc)
            if abs((td1 - td2).total_seconds()) > 4 * 3600:
                logger.warning(
                    "Duplicate linkage blocked: market %s (date=%s) vs existing market %d '%s' (date=%s) on event %d",
                    market.external_id, td1.date(), row.id, row.external_id, td2.date(), event_id,
                )
                return _REFUSAL_SIBLING_DATE  # Different game — do NOT link

        # Same date or unparseable — compare full tickers.
        # If external_ids are different but same prefix, they might be
        # different games on the same day (Game 1 vs Game 2 in a tournament).
        # The ticker suffix after the date encodes teams, so if tickers differ
        # significantly, it's a different matchup or game number.
        if market.external_id and row.external_id:
            if market.external_id.lower() == row.external_id.lower():
                continue  # Same market (duplicate) — safe
            # Different tickers — could be dual market (Team A win? + Team B win?)
            # or truly different games. Dual markets have the same date+teams portion
            # but that's already handled by the devig averaging. For safety, allow
            # the link — the Phase 2 devig logic will handle dual markets correctly.

    return None  # No conflicts detected


def _kalshi_prefix(external_id) -> str:
    ext = (external_id or "").lower()
    return ext.split("-")[0] if "-" in ext else ext


def auto_create_commence_time(market, fallback):
    """The commence_time an auto-created event should carry, and its source.

    Returns ``(commence_time, commence_time_source_or_None)``. Pure: no DB, no
    clock — ``fallback`` is what the caller already computed from
    ``market.commence_time``/``now``.

    #2020. Gotcha #14 states it plainly: **a Kalshi market's ``commence_time`` is
    often its RESOLUTION/CLOSE time, not the game start.** The standing Fable
    ruling above ``_EVENT_DATE_MAX_DIFF_HOURS`` says the same thing from the other
    side — *the provider's ticker defines the market's referent* — which is why
    the whole linkage guard is written against the TICKER date and not against
    this field.

    So writing ``market.commence_time`` onto a row we create contradicts the only
    referent the rest of this module trusts. Measured specimen, production
    2026-08-20: ``KXLOLGAME-26AUG210500GAMTSW`` carries ticker time
    ``2026-08-21 05:00Z`` and ``market.commence_time`` ``2026-08-23 09:00Z`` —
    **two days apart**, and every event auto-created from it was stamped with the
    close time. Prefer the ticker; fall back when there is no parseable one.

    ── #6073: POLYMARKET HAS NO TICKER, AND THE SAME DEFECT BY A SECOND ROUTE ──

    Polymarket has no ticker at all, so until #6073 this function always fell
    back for it — onto ``market.commence_time``, which for a Polymarket row is
    Gamma's ``startDate``: **the LISTING stamp, the moment the market was
    published**. That is the identical mistake the Kalshi arm above exists to
    undo, and this module has said so in writing since #4965
    (:func:`venue_game_start`, whose whole reason to exist is that
    ``commence_time`` cannot answer this question). The minting path was simply
    never converted to read it.

    Measured on production 2026-09-14 (lane1b/233, venue reads per notice 26):
    four ITF fixtures minted **11.0h, 12.8h, 12.8h and 17.8h early**, each row
    then sailing past its stand-in kickoff — event 15312412's hero badged
    ``LIVE`` at 04:55Z for a match the venue starts at 13:00Z, then walking on
    into ``suspended``, which the event page renders as "No result reported" for
    a match that has not begun. No two offsets agree, which is what rules out a
    timezone constant and names the field.

    So: the venue's own fixture instant when it published one, the ticker when
    Kalshi's disagrees with it, the caller's fallback otherwise.

    The venue arm is deliberately NOT bounded by the caller's ±30-day
    reasonableness clamp. That clamp exists to stop a fabricated
    ``commence_time`` being copied onto a row, and it replaces the value with
    ``now`` — which is the fabrication #4242 measured, not a cure for one. A
    fixture the venue publishes 60 days out is a real fixture 60 days out. The
    stale-market generator stays closed regardless: #4242's
    :func:`auto_create_time_is_invented` runs at the call site against
    ``market.commence_time``, so a two-year-old market is refused before this
    value is ever written.

    Deliberately NARROW: the ticker time is used **only when the fallback
    actually disagrees with it**, i.e. only where the loop exists. A market whose
    `commence_time` already agrees with its ticker is the healthy majority and is
    left exactly as it was — a fix for a runaway must not quietly re-time every
    event it passes on the way. (Date-only tickers resolve to midnight, which is
    coarser than a close time that happens to be right; that trade is only worth
    taking on rows that would otherwise re-create themselves forever.)
    """
    # #6073. Polymarket only, and gated on the source rather than on the
    # metadata key alone: `tasks.polymarket` is the only writer of that stamp,
    # and this mirrors condition 1 of `_venue_confirmed_covered_fixture`, which
    # takes the same instant for the same reason one guard over.
    # #9117: a TBD stamp names a day, and its stand-in hour is ours, not the
    # venue's — never mint a row at it.
    if getattr(market, "source", None) == "polymarket" and venue_game_day(market) is None:
        venue_fixture = venue_game_start(market)
        if venue_fixture is not None:
            return venue_fixture, POLYMARKET_VENUE_COMMENCE_SOURCE

    ticker_time = extract_game_date_from_ticker(getattr(market, "external_id", None))
    if ticker_time is None:
        return fallback, None
    # #9827: an esports ticker's HHMM is the START, and the fallback is not.
    # Kalshi's `commence_time` for these series is `occurrence_datetime`, the
    # expected expiration: 404 of the Kalshi esports rows minted in the 10 days
    # to 2026-09-30 sat exactly +4.00h after their ticker's instant, none at 0,
    # and Polymarket's own fixture instant agreed with the TICKER. The ±12h
    # esports window (`_ESPORTS_EVENT_DATE_MAX_DIFF_HOURS`) never refutes 4h,
    # so the narrow rule that follows kept every one of them. Esports family only (the measured population),
    # and only a ticker that carries a time of day — `ticker_start_utc` is the
    # one Eastern→UTC conversion and returns None for a date-only ticker.
    if getattr(market, "source", None) == "kalshi":
        prefix = _kalshi_prefix(getattr(market, "external_id", None))
        start = ticker_start_utc(ticker_time)
        if (
            start is not None
            and prefix
            and prefix.startswith(_ESPORTS_TICKER_PREFIXES)
        ):
            if fallback == start:
                return fallback, None
            return start, KALSHI_TICKER_TIME_COMMENCE_SOURCE
    if not auto_create_self_refutes(market, fallback):
        return fallback, None  # already coherent — change nothing
    return ticker_time, TICKER_DERIVED_COMMENCE_SOURCE


def auto_create_status(commence_time, commence_time_source, now) -> str:
    """The status an auto-created row should be BORN in. Pure: no DB.

    q076, and this is the OTHER DOOR into the frozen-final-score class.
    ``espn_sync._transition_event_statuses_impl`` promoting ``scheduled -> live``
    every 60s is the one everybody looks at; this line creates rows already live,
    and for a ticker-derived time it does so almost every time.

    :func:`auto_create_commence_time` returns the ticker's DATE, which has no
    time-of-day and therefore resolves to **midnight UTC**. Every auto-create
    that happens after midnight on the ticker's own day then satisfies
    ``commence_time <= now``, so the row is born ``live`` for a match played that
    AFTERNOON — and from there the staleness nets settle it at the sport's
    maximum duration with no score, exactly as if it had been promoted.

    Measured on production 2026-09-01: of every event ever stamped
    ``kalshi_ticker``, 705 are ``closed`` and **all 705 are unscored**. Refusing
    to birth this population live cannot cost a real result, because it has never
    produced one.

    The predicate is shared with the promotion gate rather than restated, so the
    two doors cannot drift on what counts as a start. Anything else — including a
    ``None`` source, which is most of the table — keeps the original rule
    untouched.
    """
    if not commence_time_is_a_reported_start(commence_time_source):
        return "scheduled"
    return "live" if commence_time <= now else "scheduled"


def auto_create_self_refutes(market, commence_time) -> bool:
    """True when creating this row would produce a link the guard must refuse.

    Pure: no DB, no clock. A TERMINATION check, not a matching rule.

    #2020, and this is the loop it closes. Measured in production 2026-08-19/20:
    one esports matchup held **297 events for one market** — a new row every ~5
    minutes for 21.5 hours — and the tagged population went 500 -> 51,673 in three
    days, bleeding ~2,400 rows/hour. The cycle is self-sustaining and every step
    of it was individually correct:

      1. the matcher finds a candidate event for the market;
      2. :func:`_check_duplicate_kalshi_linkage_reason` REFUSES the link, because
         the ticker date (``26AUG21 05:00``) disagrees with the candidate's
         ``commence_time`` (``2026-08-23 09:00Z`` — the close time, gotcha #14);
      3. :func:`_try_link_market` clears ``matched_event`` and falls through to
         the auto-create;
      4. the auto-create writes a new event carrying that same close time — so the
         guard is **guaranteed** to refuse the row we just made, on the next poll,
         for the identical reason. Go to 1.

    The create path was manufacturing rows its own guard could never accept, and
    the guard was faithfully refusing them. Neither side is wrong alone.

    This is NOT ruling 048 misfiring. 048 accepts duplicates as a *bounded* cost,
    bounded by id-keyed reconciliation. A row that re-creates itself every five
    minutes forever is not a bounded cost; it is a generator, and no drain can
    outrun it. So the bound has to go where the generation is.

    The rule: **if the row we are about to write would be refused by the very
    predicate that sent us here, the create cannot converge and must not happen.**
    Leave the market unlinked and let the funnel say so — an unlinked market is
    visible and countable; an infinite duplicate stream is only visible in
    ``count(*)``.

    Note this returns False for the fixed path, by construction: once
    :func:`auto_create_commence_time` stamps the ticker time, the created row
    agrees with its own ticker and the next poll LINKS it instead of creating.
    That is the fix; this predicate is the proof that the fix holds, and the
    backstop if the commence_time selection is ever changed back.
    """
    if getattr(market, "source", None) != "kalshi":
        return False  # only the Kalshi guard can refuse on ticker date
    ticker_time = extract_game_date_from_ticker(getattr(market, "external_id", None))
    if ticker_time is None or commence_time is None:
        return False  # the guard cannot fire without a ticker date either
    prefix = _kalshi_prefix(getattr(market, "external_id", None))
    if _is_combat_kalshi_prefix(prefix):
        return False  # combat is exempt from the date guard entirely
    return _ticker_date_conflicts_with_event(ticker_time, commence_time, prefix)


# #4242. How far into the past a market's own start time may sit before the row
# it would mint is dated by nothing but the clock.
#
# Chosen by measuring the cut, not by taste. Of the auto-created rows stamped
# `now` in the 60 days to 2026-09-09 whose source market is still linked
# (production db-query):
#
#   cut     polymarket refused      kalshi refused
#   30d     204 / 207  (98.6%)      5,992 / 6,037  (99.3%)
#   90d     202 / 207  (97.6%)      3,936 / 6,037  (65.2%)
#   180d    201 / 207  (97.1%)         62 / 6,037   (1.0%)
#   365d    164 / 207  (79.2%)          0 / 6,037   (0.0%)
#
# 180 takes the whole Polymarket generator (its markets are 1.5-2 YEARS stale —
# resolved 2024 NLCS and UFC 308 rows) and leaves the Kalshi population, which
# is NOT an active generator, alone: its worst matchup holds 9 rows from a burst
# that ended 2026-07-16, against Polymarket's 70 and still climbing today. The
# predicate is deliberately source-agnostic; the DATA does the scoping, so
# nothing here has to guess which venue misbehaves next.
#
# The Kalshi column is an UPPER BOUND: it was measured on market age alone,
# before the ticker exemption in `auto_create_time_is_invented`, which spares
# every Kalshi market whose ticker parses to a date. The true Kalshi cost at
# 180d is <= 62 / 6,037.
AUTO_CREATE_STALE_MARKET_DAYS = 180


def auto_create_time_is_invented(market, now) -> bool:
    """True when the only start time this row could carry is one we made up.

    Pure: no DB. A TERMINATION check, not a matching rule — the Polymarket
    sibling of :func:`auto_create_self_refutes`, which closes the identical loop
    but can only ever fire for Kalshi (it refuses on a TICKER date, and
    Polymarket has no ticker at all).

    #4242, measured on production 2026-09-09. `_create_event_from_prediction_market`
    replaces a market `commence_time` that disagrees with `now` by more than 30
    days with `now` itself, commented "the market is probably live". For a market
    whose own start time is two years old that is not a guess, it is a fabrication,
    and it makes the row **unfindable by the thing that would have reused it**:

      1. a resolved 2024 market ("Whittaker vs. Chimaev", commence 2024-10-22;
         "Galatasaray vs. AZ Alkmaar", 2025-02-11) reaches the auto-create;
      2. the row is stamped `commence_time = now`, and `events.external_id` is
         left NULL, so neither the registry's exact-source-id step nor its
         structured match can find it again;
      3. the next poll, seven hours later, therefore finds nothing and creates a
         SECOND row — at a new `now`. Go to 1.

    Production held **70** rows for "Mets v Dodgers - Game 4", 62 for
    "Galatasaray v AZ Alkmaar" and 61 for "Whittaker v Chimaev", 1,912 phantom
    rows across 100 matchups, growing **15 fictional fixtures / ~42 rows a day**
    (measured 2026-09-09 12:08Z: 15 distinct name pairs at ~3 mints each on the
    ~7-8h cadence — the 15 is a FIXTURE count, and reading it as a row count
    understates the generator threefold). `/api/events/search?q=Whittaker`
    returned 25 results of which **24 were the same 2024 fight**, one of them
    flagged `live`.

    This is the shape #2020 already named: not ruling 048's bounded duplicate
    cost, but a generator no drain can outrun, so the bound goes where the
    generation is. Refusing costs nothing true — the row we decline to write was
    never going to carry the game's real time either. Linking is untouched: this
    writer runs only after `_find_matching_event` found nothing, so the market
    still links the moment a real fixture exists.

    A market carrying a parseable TICKER date is exempt outright, whether or not
    :func:`auto_create_commence_time` chose to use it: the ticker reports a
    start, so the row would not be dated by the clock and this rule has no
    business refusing it. That exemption is what keeps the 180-day cut off
    Kalshi's back — and it is checked here rather than by reading
    `commence_source` at the call site, because the rescue deliberately fires
    only when the ticker DISAGREES with the fallback (a ticker that agrees is
    still a reported start).
    """
    if extract_game_date_from_ticker(getattr(market, "external_id", None)) is not None:
        return False  # the ticker reports a start; nothing is being invented

    commence_time = getattr(market, "commence_time", None)
    if commence_time is None or now is None:
        return False  # a market with no time of its own is a different population
    if commence_time.tzinfo is None:
        commence_time = commence_time.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    age_days = (now - commence_time).total_seconds() / 86400
    return age_days > AUTO_CREATE_STALE_MARKET_DAYS


async def _check_duplicate_kalshi_linkage(
    session, event_id: int, market, ticker_game_date,
) -> bool:
    """Boolean form of :func:`_check_duplicate_kalshi_linkage_reason`.

    True to PROCEED, False to SKIP. Kept for callers that do not need to know
    WHICH mechanism refused; the three production call sites use the reason
    form so their funnel counters can distinguish (a) from (b).
    """
    reason = await _check_duplicate_kalshi_linkage_reason(
        session, event_id, market, ticker_game_date,
    )
    return reason is None


# ── Consensus inversion detection ─────────────────────────────────────────────
# Prediction market data sometimes gets stored with inverted home/away mapping
# due to outcome-order mismatches or matchup parsing errors. This threshold
# detects probable inversions by comparing against the sportsbook consensus.
# If the prediction market home_prob and (1 - home_prob) are compared to
# consensus, and the FLIPPED version is closer, we flip it.

INVERSION_THRESHOLD = 0.30  # 30% — if flipping brings it 30%+ closer to consensus

# Independent sources may help spot an extreme mirror (#1112). Venue peers
# are excluded because they can share the same side-assignment error.
_PEER_CONSENSUS_SOURCES = ("stat_model", "mlb", "espn", "betting")
_PEER_EXTREME_HI = 0.80
_PEER_EXTREME_LO = 0.20
_PEER_MIN_VOTES = 2


def _live_inversion_context(event, now: datetime) -> tuple[bool, datetime | None]:
    """Whether only live evidence may orient a quote, and its kickoff cutoff."""
    from app.utils.prematch_reading import opening_consensus_has_frozen
    from app.utils.settled_hero import is_finished_status

    status = getattr(event, "status", None)
    if is_finished_status(status) or getattr(event, "completed_at", None) is not None:
        return False, None

    kickoff = getattr(event, "commence_time", None)
    if isinstance(kickoff, datetime) and kickoff.tzinfo is None:
        kickoff = kickoff.replace(tzinfo=timezone.utc)
    if not opening_consensus_has_frozen(kickoff, status, now):
        return False, None
    return True, kickoff if isinstance(kickoff, datetime) and kickoff <= now else None


def _live_inversion_price(
    sources: dict, source: str, kickoff: datetime, now: datetime,
) -> tuple[float, datetime] | None:
    from app.utils.aggregation import MAX_STALENESS, parse_source_entry, source_price_read_time

    if source == "betting":
        from app.utils.book_consensus import BETTING_BOOK_FLOOR

        count = sources.get("betting_book_count")
        if type(count) is not int or count < BETTING_BOOK_FLOOR:
            return None

    value, _ = parse_source_entry(sources.get(source))
    if value is None or not 0 <= value <= 1:
        return None
    observed_at = source_price_read_time(sources, source, value, now=now)
    if observed_at is None or observed_at < kickoff:
        return None
    expires_at = observed_at + timedelta(seconds=MAX_STALENESS)
    return (value, expires_at) if now < expires_at else None


def _peer_consensus_side(win_probability_sources: dict, exclude_source: str):
    """Return the side favored by at least two unanimous extreme peers."""
    from app.utils.aggregation import parse_source_entry

    if not win_probability_sources:
        return None
    home_votes = 0
    away_votes = 0
    for peer in _PEER_CONSENSUS_SOURCES:
        if peer == exclude_source:
            continue
        value, _ = parse_source_entry(win_probability_sources.get(peer))
        if value is None:
            continue
        if value >= _PEER_EXTREME_HI:
            home_votes += 1
        elif value <= _PEER_EXTREME_LO:
            away_votes += 1
    if home_votes >= _PEER_MIN_VOTES and away_votes == 0:
        return "home"
    if away_votes >= _PEER_MIN_VOTES and home_votes == 0:
        return "away"
    return None


# ── #1163: source-implies-linked-market invariant ──────────────────────────
# A prediction-market source (kalshi/polymarket) may only appear in
# Event.win_probability_sources while a linked market of that source backs it.
# The two snapshot writers above only add the key for a LINKED market, but the
# unlink sites (Phase 1.5 mislink, Phase 2 wrong-game + date-mismatch) set
# event_id=None WITHOUT pruning the key — leaving a phantom blend input that the
# aggregation keeps averaging in forever (all 4 of a night's MLB games carried a
# kalshi key with ZERO backing linked kalshi markets → matured-linkage 33%).
# Only PM sources are subject to this: betting/espn/mlb/stat_model come from
# their own pollers, not from linked futures_markets, and must never be pruned.
_PM_BLEND_SOURCES = frozenset({"kalshi", "polymarket"})


def prune_blend_source(
    win_probability_sources: dict | None, source: str, remaining_linked: int
) -> tuple[dict, bool]:
    """Pure: given an event's win_probability_sources, a source, and how many
    linked markets of that source remain, return (new_wps, changed). A PM source
    with zero remaining linked markets is removed (the phantom-orphan case). A PM
    source with >=1 remaining, or any non-PM source, is left untouched."""
    wps = dict(win_probability_sources or {})
    if source not in _PM_BLEND_SOURCES:
        return wps, False
    if remaining_linked > 0:
        return wps, False
    if source not in wps:
        return wps, False
    wps.pop(source, None)
    return wps, True


async def _prune_orphaned_blend_source(
    session, event_id: int, source: str, exclude_market_id: int | None = None
) -> bool:
    """Enforce the source-implies-linked-market invariant after an unlink: if no
    linked market of ``source`` remains for ``event_id``, drop that source key
    from Event.win_probability_sources (Core SQL JSONB write, gotcha #4). No-op
    for non-PM sources. Returns True when a phantom key was pruned. #1163."""
    if source not in _PM_BLEND_SOURCES or event_id is None:
        return False
    from app.models.models import Event, FuturesMarket

    q = select(func.count(FuturesMarket.id)).where(
        FuturesMarket.event_id == event_id,
        FuturesMarket.source == source,
    )
    if exclude_market_id is not None:
        q = q.where(FuturesMarket.id != exclude_market_id)
    remaining = (await session.execute(q)).scalar() or 0

    r = await session.execute(
        select(Event.win_probability_sources).where(Event.id == event_id)
    )
    new_wps, changed = prune_blend_source(r.scalar_one_or_none(), source, remaining)
    if changed:
        await session.execute(
            update(Event).where(Event.id == event_id).values(win_probability_sources=new_wps)
        )
        # #9051: this transaction may still roll back. Attribute the staged
        # prune for the existing held-page check; never claim a committed drop.
        try:
            logger.info(
                "blend_source_prune_staged event_id=%s source=%s phase=unlink",
                event_id, source,
            )
        except Exception:
            pass  # Diagnostic failure must not alter the existing write path.
        # The log above lives ~3 min (heavy has no drain); keep it findable.
        # Staged, so committed=False — the caller's commit is not ours to claim.
        await record_blend_prunes([(event_id, source)], "unlink", committed=False)
    return changed


async def _delete_departing_market_snapshots(
    session, event_id: int, source: str, market_ids
) -> int:
    """Delete the win-prob rows the DEPARTING markets wrote on ``event_id``, and
    nothing else. #9504.

    Phase 1.5 used to delete every ``source`` row on the event when it moved one
    market off it. An event holds several markets of one source — a soccer
    match's Polymarket moneyline beside its Exact Score / Halftime Result books —
    so unlinking one derivative erased the match line's whole history, and the
    derivative was re-linked and unlinked again every cycle (684 unlinks over 65
    events in 24h; SC Braga v Sporting CP drew sportsbooks only).

    Every row is attributable: each writer stamps ``game_state.market_id``
    (78,625 of 78,625 Polymarket rows in the 48h to 2026-09-29 02:35Z). A row
    with NO stamp cannot be attributed to a staying market either, so it goes
    with the departing one — the old delete's behaviour, kept for exactly the
    rows it was right about.
    """
    from app.models.models import WinProbSnapshot

    ids = sorted({str(int(m)) for m in market_ids if m is not None})
    if not ids:
        return 0
    # Compared as text: `->>` is text on Postgres, and the explicit cast keeps
    # an integer-typed JSON read (SQLite's rail) from silently matching nothing.
    stamped = WinProbSnapshot.game_state["market_id"].astext
    stamped = cast(stamped, String)
    result = await session.execute(
        delete(WinProbSnapshot).where(
            WinProbSnapshot.event_id == event_id,
            WinProbSnapshot.source == source,
            or_(stamped.in_(ids), stamped.is_(None)),
        )
    )
    deleted_count = result.rowcount or 0
    if deleted_count > 0:
        from app.services.finished_event_history import invalidate_finished_event_history

        await invalidate_finished_event_history(session, [event_id])
    return deleted_count


async def _cleanup_orphaned_blend_sources(session, time_remaining_fn=None, limit: int = 2000) -> int:
    """Backfill/clean EXISTING phantom PM source keys — events carrying a
    kalshi/polymarket key in win_probability_sources with no linked market of
    that source (created before the prune-on-unlink guard existed). Bounded and
    idempotent so it can ride the 15-min matching task and self-heal the slate.
    Returns the number of phantom keys removed. #1163."""
    from app.models.models import Event

    pruned = 0
    trail: list = []  # (event_id, source) staged since the last commit, #9051
    for source in sorted(_PM_BLEND_SOURCES):
        # Candidate events: the source key is present AND no linked market of that
        # source exists. Raw SQL (asyncpg-safe jsonb_exists + an explicit
        # correlated NOT EXISTS — the ORM ``select().exists()`` correlation was
        # unreliable here) mirrors the existing text()/jsonb_exists pattern in
        # this file. ``:source`` is a plain text bind (no ::cast trap, gotcha #45).
        rows = (
            await session.execute(
                text(
                    "SELECT e.id, e.win_probability_sources FROM events e "
                    "WHERE jsonb_exists(e.win_probability_sources, :source) "
                    "AND NOT EXISTS (SELECT 1 FROM futures_markets fm "
                    "WHERE fm.event_id = e.id AND fm.source = :source) "
                    "LIMIT :lim"
                ),
                {"source": source, "lim": limit},
            )
        ).all()
        for eid, wps in rows:
            if time_remaining_fn is not None and time_remaining_fn() < 20:
                if pruned:
                    await session.commit()
                    # Out of time: a smaller trail budget than the normal path.
                    await record_blend_prunes(
                        trail, "cleanup", committed=True, budget_s=TRAIL_DEADLINE_BUDGET_S
                    )
                return pruned
            new_wps, changed = prune_blend_source(wps, source, 0)
            if changed:
                await session.execute(
                    update(Event).where(Event.id == eid).values(win_probability_sources=new_wps)
                )
                pruned += 1
                trail.append((eid, source))
                # #9051: attribution only; the existing commit happens later.
                try:
                    logger.info(
                        "blend_source_prune_staged event_id=%s source=%s phase=cleanup",
                        eid, source,
                    )
                except Exception:
                    pass  # Logging cannot suppress commit or change its result.
    if pruned:
        await session.commit()
        # #9051: written AFTER the commit, so each record can say committed=True.
        await record_blend_prunes(trail, "cleanup", committed=True)
    return pruned


def _second_slot(reading, home_prob: float) -> tuple:
    """``(away, draw)`` for a snapshot: the venue's numbers, or the complement.

    THE ONE PLACE THE COMPLEMENT IS STILL WRITTEN, so that "where does the away
    number come from" has one answer instead of three (#6277). Every writer of a
    ``win_prob_snapshots`` row off a :class:`BlendReading` asks this, and a
    two-way source gets exactly the arithmetic it has always had.

    ``home_prob`` is the value AFTER :func:`_check_and_fix_inversion`, and the
    comparison against the reading's own is the orientation guard:

    **A FIRED INVERSION WITHDRAWS THE PARTITION.** The cross-check flips when the
    sportsbook consensus says our home/away assignment is backwards — and that
    assignment is precisely what named the partition's members. Keeping the
    members while flipping the anchor would publish the away team's price in the
    home slot, which is the #6277 defect with the sides exchanged: a worse lie
    than the one being fixed, because it is a real number on the wrong club.
    Falling back to the complement is the honest failure here — it is what the
    row held before this shipped, so a market that trips the inversion is left
    exactly as it was rather than made confidently wrong.

    The better repair is to SWAP the members rather than drop them (on a
    three-way board ``1 - home`` is not the other side's price either, so a
    flipped soccer row is fabricated whichever way it lands). That is not written
    here because there is no specimen: it would be an untested branch dressed as
    a fix, and the narrow hole is named in the issue instead.
    """
    away = getattr(reading, "away_probability", None)
    draw = getattr(reading, "draw_probability", None)
    if away is None or draw is None:
        return 1.0 - home_prob, None
    # "Did it flip" is asked as "which of the two candidates is this closer to",
    # NOT as an equality against the reading. Callers legitimately hand back a
    # ROUNDED home number — the WebSocket lane stamps the same 4-dp value it
    # writes — and an equality test with a tight tolerance would read every one
    # of those roundings as an inversion and withdraw the partition from the
    # fastest writer in the system, silently, on every tick. Rounding moves the
    # value by at most 5e-5; a flip moves it by |1 - 2p|.
    original = float(reading.home_probability)
    if abs(home_prob - (1.0 - original)) < abs(home_prob - original):
        return 1.0 - home_prob, None
    return away, draw


async def _orient_blend_reading(session, event_id: int, reading, source: str) -> float:
    """A proven named home quote must never become ``P(not home)`` (#8814).

    Keep the legacy binary heuristic when the resolver lacks identity proof.
    """
    if has_proven_home_orientation(reading):
        return reading.home_probability
    return await _check_and_fix_inversion(
        session, event_id, reading.home_probability, source,
    )


@dataclass(frozen=True)
class _InversionDecision:
    home_probability: float
    evidence_expires_at: datetime | None = None
    context: tuple[bool, datetime | None] | None = None


async def _check_and_fix_inversion(
    session, event_id: int, home_prob: float, source: str, *, historical: bool = False,
) -> float:
    decision = await _inversion_decision(
        session, event_id, home_prob, source, historical=historical,
    )
    return decision.home_probability


async def _inversion_decision(
    session, event_id: int, home_prob: float, source: str, *, historical: bool = False,
) -> _InversionDecision:
    """Correct an unproven mirror using independent evidence from the right phase.

    #12824: once underway, only a price observed at or after kickoff may decide
    a venue quote's side. A single raw sportsbook row is not the admitted
    aggregate, and a peer's publication clock does not date its input.
    """
    from app.models.models import Event, OddsSnapshot

    event = await session.get(Event, event_id)
    if not event:
        return _InversionDecision(home_prob)
    sources = getattr(event, "win_probability_sources", None)
    if not isinstance(sources, dict):
        sources = {}
    now = datetime.now(timezone.utc)
    live, kickoff = (False, None) if historical else _live_inversion_context(event, now)
    consensus = None
    consensus_expires_at = None
    if not live:
        latest_snap = await session.execute(
            select(OddsSnapshot.home_win_probability)
            .where(
                OddsSnapshot.event_id == event_id,
                OddsSnapshot.home_win_probability.isnot(None),
            )
            .order_by(OddsSnapshot.captured_at.desc())
            .limit(1)
        )
        if not historical:
            # A pregame lookup may finish after kickoff.
            now = datetime.now(timezone.utc)
            live, kickoff = _live_inversion_context(event, now)
        if not live:
            snap_prob = latest_snap.scalar_one_or_none()
            if snap_prob is not None:
                consensus = float(snap_prob)
            elif event.opening_home_probability is not None:
                consensus = float(event.opening_home_probability)
    context = (live, kickoff)
    if live:
        if kickoff is None:
            return _InversionDecision(home_prob, context=context)
        price = _live_inversion_price(sources, "betting", kickoff, now)
        if price is not None:
            consensus, consensus_expires_at = price

    # Primary check: sportsbook consensus (only when it is reliable, i.e. extreme
    # enough to disambiguate a flip).
    if consensus is not None and 0.01 < consensus < 0.99:
        raw_diff = abs(home_prob - consensus)
        flipped = 1.0 - home_prob
        flipped_diff = abs(flipped - consensus)

        # Only flip if: (a) flipping brings it significantly closer, and
        # (b) the raw value is far enough from consensus to be suspicious
        if raw_diff > INVERSION_THRESHOLD and flipped_diff < raw_diff * 0.5:
            logger.warning(
                "Inversion detected for event %d source=%s: "
                "raw=%.3f consensus=%.3f flipped=%.3f (raw_diff=%.3f > %.2f, "
                "flipped_diff=%.3f). Using flipped value.",
                event_id, source, home_prob, consensus, flipped,
                raw_diff, INVERSION_THRESHOLD, flipped_diff,
            )
            return _InversionDecision(flipped, consensus_expires_at, context)

    # Fallback check (#1112): only an extreme reading can mirror extreme peers.
    if home_prob <= _PEER_EXTREME_LO or home_prob >= _PEER_EXTREME_HI:
        peer_expires_at = None
        peer_values = sources
        if kickoff is not None:
            live_peers = [
                (peer, price)
                for peer in _PEER_CONSENSUS_SOURCES if peer != source
                if (price := _live_inversion_price(sources, peer, kickoff, now)) is not None
            ]
            peer_values = {peer: price for peer, (price, _) in live_peers}
            peer_expires_at = min(
                (expires_at for _, (price, expires_at) in live_peers
                 if price <= _PEER_EXTREME_LO or price >= _PEER_EXTREME_HI),
                default=None,
            )
        peer_side = _peer_consensus_side(peer_values, exclude_source=source)
        if peer_side == "home" and home_prob <= _PEER_EXTREME_LO:
            logger.warning(
                "Peer-consensus inversion for event %d source=%s: raw=%.3f is the "
                "mirror of >=2 unanimous home-extreme peers. Using flipped value.",
                event_id, source, home_prob,
            )
            return _InversionDecision(1.0 - home_prob, peer_expires_at, context)
        if peer_side == "away" and home_prob >= _PEER_EXTREME_HI:
            logger.warning(
                "Peer-consensus inversion for event %d source=%s: raw=%.3f is the "
                "mirror of >=2 unanimous away-extreme peers. Using flipped value.",
                event_id, source, home_prob,
            )
            return _InversionDecision(1.0 - home_prob, peer_expires_at, context)

    return _InversionDecision(home_prob, context=context)


# SQL LIKE patterns for Kalshi game tickers (e.g., "kxnbagame%")
# Used to directly query game-level markets without scanning all markets.
_KALSHI_TICKER_LIKE_PATTERNS = [f"{prefix}%" for prefix in _KALSHI_GAME_TICKER_PREFIXES]


async def _try_link_market(
    session, market, matchup, matched_event, stats: dict,
    ticker_game_date, now: datetime, polymarket_backfill_queue: list,
    *, receipt=None, allow_create: bool = True,
) -> None:
    """Link a matched market to its event, or auto-create an event if needed.

    ``allow_create=False`` (#9494) keeps the link and drops the auto-create:
    no match, or a refused one, ends as ``auto_create_declined``.

    ``receipt`` (#2705) is write-only: the outcome of this call is the outcome
    the receipt records. Note that this is where the two REFUSALS live —
    ``_find_matching_event`` can hand back a perfectly good event that the
    duplicate-linkage guard then declines, and before receipts that refusal
    left the market indistinguishable from one with no candidate at all.
    """
    from app.models.models import FuturesMarket

    if matched_event:
        refusal = await _check_duplicate_kalshi_linkage_reason(
            session, matched_event["event_id"], market, ticker_game_date,
        )
        if refusal:
            if receipt is not None:
                receipt.reject(
                    _receipts.REJECT_EVENT_DATE_CONFLICT
                    if refusal in (_REFUSAL_EVENT_DATE, _REFUSAL_VENUE_FIXTURE)
                    else _receipts.REJECT_ALREADY_LINKED_ELSEWHERE,
                    refused_event_id=matched_event["event_id"],
                    refusal=refusal,
                )
            # Three mechanisms, three counters (#1811, #4965):
            # "duplicate_linkage_blocked" stays the SIBLING-ticker case so its
            # history is comparable; "event_date_linkage_blocked" is the widened
            # ticker-vs-event case; "venue_fixture_linkage_blocked" is the
            # Polymarket fixture-instant case.
            key = _FUNNEL_KEY_BY_REFUSAL.get(refusal, "duplicate_linkage_blocked")
            stats["funnel"].setdefault(key, 0)
            stats["funnel"][key] += 1
            matched_event = None

    if matched_event:
        market.event_id = matched_event["event_id"]
        _set_market_sport_fields(market, matched_event)
        stats["newly_linked"] += 1
        stats["funnel"]["linked"] += 1
        logger.info(
            "Linked %s market '%s' -> event %d (%s vs %s)",
            market.source, market.name, matched_event["event_id"],
            matched_event["home_team"], matched_event["away_team"],
        )
        await _register_market_team_identities(
            session, matched_event["event_id"], matchup, market,
        )
        if market.group_id and market.source == "polymarket":
            from sqlalchemy import text as _text
            await session.execute(_text("""
                UPDATE futures_markets
                SET event_id = :eid
                WHERE group_id = :gid
                  AND group_type = 'polymarket_sub_market'
                  AND (event_id IS NULL OR event_id != :eid)
            """), {"eid": matched_event["event_id"], "gid": market.group_id})
        # Scalars BEFORE the commit, enqueued AFTER it (CERT-774). A failed
        # commit rolls back and expires every ORM row in the session (gotcha
        # #6), so reading ``market.id`` afterwards raises — and a request
        # enqueued before the commit would ask the backfill to fetch history
        # for a link that does not exist.
        backfill_request = (
            (int(market.id), matched_event["event_id"])
            if market.source == "polymarket" else None
        )
        # COMMIT THE LINK BEFORE ANYTHING CLAIMS IT (CERT-771).
        #
        # Phase 1 used to hold every pass's `event_id` assignments pending on one
        # session until after Phase 1.5. The per-market `except` arms below call
        # `session.rollback()`, which discards the WHOLE pending set — so one bad
        # market silently erased every link its predecessors had made in the same
        # pass. That was already a data-loss bug; receipts made it a LYING bug,
        # because the receipt is written on its own session and would still say
        # `linked_event_id=42` for a market left at NULL. The reproduction is
        # exact: market 1 links, market 2 raises, market 1 ends unattached and
        # its one-query answer reports the opposite of the database.
        #
        # Committing here is the same idiom Phase 2 already uses per market for
        # deadlock avoidance (gotcha #13), and it shrinks transactions rather
        # than growing them.
        await session.commit()
        if backfill_request is not None:
            polymarket_backfill_queue.append(backfill_request)
        if receipt is not None:
            receipt.link(matched_event["event_id"], how="matched_existing_event")
        return

    # No existing event — try auto-creating
    if not allow_create:
        stats["funnel"]["no_event_found"] += 1
        if receipt is not None:
            receipt.detail["auto_create"] = "declined"
            if receipt.reject_reason is None:
                receipt.reject(_receipts.REJECT_AUTO_CREATE_DECLINED)
        return
    if matchup and matchup.team_b:
        auto_event = await _create_event_from_prediction_market(
            session, matchup, market, now,
        )
        if auto_event:
            market.event_id = auto_event["event_id"]
            _set_market_sport_fields(market, auto_event)
            stats["newly_linked"] += 1
            stats["funnel"]["linked"] += 1
            # #5821: a container that linked to its sibling's event minted
            # nothing, so it is not an auto-create. Counted under its own key —
            # this counter is the deployment receipt for that ship, and folding
            # it into `auto_created_events` would leave the number that is
            # supposed to FALL looking exactly as it did before.
            if auto_event.get("container_sibling_link"):
                stats["funnel"].setdefault("container_sibling_links", 0)
                stats["funnel"]["container_sibling_links"] += 1
            elif auto_event.get("group_sibling_link"):
                # #8430: likewise not a mint — its own key, same reason.
                stats["funnel"].setdefault("group_sibling_links", 0)
                stats["funnel"]["group_sibling_links"] += 1
            else:
                stats["funnel"].setdefault("auto_created_events", 0)
                stats["funnel"]["auto_created_events"] += 1
            backfill_request = (
                (int(market.id), auto_event["event_id"])
                if market.source == "polymarket" else None
            )
            # Durable before claimed — same reason as the matched branch above.
            await session.commit()
            if backfill_request is not None:
                polymarket_backfill_queue.append(backfill_request)
            if receipt is not None:
                receipt.link(auto_event["event_id"], how="auto_created_event")
            return
        if receipt is not None:
            # The matcher found nothing AND declined to invent an event. The
            # decline is always recorded; it only becomes THE reason when
            # nothing more specific was written upstream, because "why is there
            # no event" outranks "and we would not make one".
            receipt.detail["auto_create"] = "declined"
            if receipt.reject_reason is None:
                receipt.reject(_receipts.REJECT_AUTO_CREATE_DECLINED)

    # Record failure
    if not matchup:
        stats["funnel"]["no_matchup_extracted"] += 1
        if receipt is not None:
            receipt.reject(_receipts.REJECT_NO_MATCHUP)
    stats["funnel"]["no_event_found"] += 1
    if receipt is not None and receipt.reject_reason is None:
        # Reached only when _find_matching_event ran without a receipt, or
        # returned early. Never leave an attempt unexplained.
        receipt.reject(_receipts.REJECT_NO_CANDIDATE)
    if len(stats["funnel"]["sample_game_level_no_event"]) < 10:
        stats["funnel"]["sample_game_level_no_event"].append({
            "source": market.source,
            "name": market.name,
            "team_a": matchup.team_a if matchup else None,
            "team_b": matchup.team_b if matchup else None,
            "commence_time": market.commence_time.isoformat() if market.commence_time else None,
            "external_id": market.external_id,
        })


async def _load_market_row(session, market_id: int):
    """Read ONE market row, immediately before its own attempt (CERT-774).

    A PASS OWNS IDS, NEVER ROWS. Every Phase 1 pass runs across per-market
    rollback boundaries, and ``rollback()`` expires every persistent object in
    the session — ``expire_on_commit=False`` does not prevent it (gotcha #6).
    A pass that iterates a preloaded list of ORM instances therefore has its
    UNREACHED rows expired by the failure of an earlier one: the next
    ``market.id`` triggers an implicit refresh with no greenlet to run it,
    raises ``MissingGreenlet`` outside the per-market catcher, and takes the
    whole pass down before its receipts are flushed. The tail is then not
    merely unmatched but unattempted and unexplained — the exact state
    receipts exist to make impossible.

    So the passes select ids, and each row is loaded here on the line before
    it is used. The cost is one primary-key read per market, against a scan
    that already spends several queries per market on candidates; the benefit
    is that no failure can reach past the market that caused it.

    Returns ``None`` when the row is gone — it was deleted, or a sibling
    process linked and re-scoped it between the scan and the attempt.
    """
    from app.models.models import FuturesMarket

    return await session.get(FuturesMarket, market_id)


async def _abandon_attempt(
    session, *, market_id: int, phase: str, stats: dict, receipt, exc,
) -> None:
    """Record why one attempt failed, and hand the pass back a usable session.

    Two jobs, deliberately together, because doing either without the other
    reintroduces the bug. The receipt gets the reason (a failure that is not
    written down is indistinguishable from never having been tried), and the
    session is rolled back AND emptied, so the rows this pass has not reached
    yet are no longer expired ORM instances waiting to raise.
    """
    if "deadlock" in str(exc).lower():
        stats["funnel"].setdefault("phase1_deadlocks", 0)
        stats["funnel"]["phase1_deadlocks"] += 1
        if receipt is not None:
            receipt.reject(_receipts.REJECT_DEADLOCK, error=str(exc)[:200])
    else:
        stats["errors"].append(f"{phase} market {market_id}: {str(exc)[:100]}")
        if receipt is not None:
            receipt.reject(_receipts.REJECT_ATTEMPT_ERROR, error=str(exc)[:200])

    try:
        await session.rollback()
    except Exception:
        # A rollback that itself fails means the connection is already gone.
        # There is nothing left to undo and nothing useful to report beyond
        # the error already recorded above; re-raising here would replace a
        # per-market failure with a whole-pass one and lose the receipt.
        pass
    # Drop the expired instances the rollback left behind, so the next
    # ``session.get`` is a clean read rather than an implicit refresh of a row
    # that may no longer exist (gotcha #6).
    expunge_all = getattr(session, "expunge_all", None)
    if expunge_all is not None:
        try:
            expunge_all()
        except Exception:
            pass


def _parse_sweep_timestamp(raw: Any) -> Optional[datetime]:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _normalize_sweep_now(now: datetime) -> datetime:
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now


def _read_settled_sweep_state(
    now: datetime, redis_client: Any = None,
) -> Optional[dict[str, datetime]]:
    """Return validated full-sweep & watermark timestamps, else None (run full)."""
    try:
        if redis_client is None:
            from app.tasks.redis_state import get_redis_client

            redis_client = get_redis_client()
        raw = redis_client.get(_SETTLED_SWEEP_STATE_KEY)
        if not raw:
            return None
        payload = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
        last_full = _parse_sweep_timestamp(payload.get("last_full_sweep_at"))
        watermark = _parse_sweep_timestamp(payload.get("watermark"))
        if last_full is None or watermark is None:
            return None
        now_utc = _normalize_sweep_now(now)
        full_age_s = (now_utc - last_full).total_seconds()
        mark_age_s = (now_utc - watermark).total_seconds()
        if not (-60.0 <= full_age_s <= _SETTLED_SWEEP_FULL_INTERVAL_S):
            return None
        if not (-60.0 <= mark_age_s <= _SETTLED_SWEEP_FULL_INTERVAL_S):
            return None
        return {"last_full_sweep_at": last_full, "watermark": watermark}
    except Exception as exc:
        logger.debug("Settled sweep state read skipped (%s); running full sweep", exc)
        return None


def _write_settled_sweep_state(
    state: Optional[dict[str, datetime]], redis_client: Any = None,
) -> None:
    """Persist or clear settled sweep state in Redis; never raise into caller."""
    try:
        if redis_client is None:
            from app.tasks.redis_state import get_redis_client

            redis_client = get_redis_client()
        if state is None:
            redis_client.delete(_SETTLED_SWEEP_STATE_KEY)
            return
        payload = json.dumps({
            "last_full_sweep_at": state["last_full_sweep_at"].isoformat(),
            "watermark": state["watermark"].isoformat(),
        })
        redis_client.setex(_SETTLED_SWEEP_STATE_KEY, _SETTLED_SWEEP_STATE_TTL_S, payload)
    except Exception as exc:
        logger.debug("Settled sweep state write skipped (%s)", exc)


async def _settled_sweep(
    session, stats: dict, now: datetime, _time_remaining, *, redis_client: Any = None,
) -> int:
    """Receipt the markets that left the matcher's population by SETTLING (#2798).

    THE ONE PASS THAT ATTEMPTS NOTHING. Every other pass writes a receipt as the
    by-product of a decision about a link; this one writes a receipt *because
    there will be no more decisions*. Its whole job is to stop the exclusion
    added to Pass 1 from re-creating the silence receipts exist to abolish: a
    market the scan stops visiting has to say why, or "we refuse it" and "we no
    longer look" are once again the same NULL.

    ONCE PER MARKET, and the selection is what guarantees it — a row carrying
    ``settled`` is not selected again. That is the difference between this and
    the behaviour it replaces: Pass 1 re-attempted the same resolved markets
    every cycle (worst ``attempt_count`` 40 on production), which not only cost
    the budget but kept their ``last_attempted_at`` fresh, so any census counted
    off the receipts read a dead ITF tennis tail as today's top matching defect.

    IT ONLY STAMPS MARKETS THAT WERE IN THE POPULATION. The join to
    ``market_match_receipts`` is the scope, not an optimisation: ~460k unlinked
    resolved rows exist, almost all of them archive nobody will ever ask about,
    and stamping them would be a 90-day drain writing rows to answer a question
    that is never asked. A market with a receipt is one the matcher looked at
    and has now stopped looking at — exactly the transition that needs a record.
    For the rest, ``GET /api/admin/match-receipts`` already reads settledness off
    ``futures_markets`` and publishes ``still_linkable`` / ``settled`` per reason.

    TWO-TIER WATERMARK (#14141 Cut #4): between 6-hour full safety sweeps,
    bounds the selection with ``FuturesMarket.settled_at >= watermark - 2h`` so
    PostgreSQL walks ``ix_futures_markets_settled_at`` instead of scanning the
    entire 460k-row unlinked resolved tail every 15 minutes. Full sweeps still
    catch legacy ``settled_at IS NULL`` rows and any backlog hitting ``_SETTLED_SWEEP_MAX``.

    Returns rows stamped. Bounded by ``_SETTLED_SWEEP_MAX`` and by a time floor,
    because the record must never cost the thing it records.
    """
    from app.models.models import FuturesMarket, MarketMatchReceipt

    stats["funnel"].setdefault("settled_receipted", 0)
    stats["funnel"]["settled_sweep_skipped_budget"] = False

    if _time_remaining() < _SETTLED_SWEEP_MIN_SECONDS_REMAINING:
        logger.info(
            "Skipping the settled sweep — only %.0fs remaining", _time_remaining(),
        )
        stats["funnel"]["settled_sweep_skipped_budget"] = True
        return 0

    now_utc = _normalize_sweep_now(now)
    state = _read_settled_sweep_state(now_utc, redis_client=redis_client)
    clauses = [
        FuturesMarket.event_id.is_(None),
        FuturesMarket.status == "resolved",
        # Spelled out rather than IS DISTINCT FROM: the reason is NULL on
        # every `linked` and `unlinked` receipt, and those markets settle
        # too — a bare `<>` would silently skip all of them.
        or_(
            MarketMatchReceipt.reject_reason.is_(None),
            MarketMatchReceipt.reject_reason != _receipts.REJECT_SETTLED,
        ),
    ]
    if state is not None:
        stats["funnel"]["settled_sweep_mode"] = "incremental"
        settled_since = state["watermark"] - timedelta(seconds=_SETTLED_SWEEP_OVERLAP_S)
        clauses.append(FuturesMarket.settled_at >= settled_since)
    else:
        stats["funnel"]["settled_sweep_mode"] = "full"

    rows = (await session.execute(
        select(
            FuturesMarket.id, FuturesMarket.source,
            FuturesMarket.external_id, FuturesMarket.name,
        )
        .join(MarketMatchReceipt, MarketMatchReceipt.market_id == FuturesMarket.id)
        .where(*clauses)
        .order_by(MarketMatchReceipt.last_attempted_at.desc())
        .limit(_SETTLED_SWEEP_MAX)
    )).all()

    next_state = (
        None
        if len(rows) >= _SETTLED_SWEEP_MAX
        else {
            "last_full_sweep_at": (
                state["last_full_sweep_at"] if state is not None else now_utc
            ),
            "watermark": now_utc,
        }
    )

    if not rows:
        _write_settled_sweep_state(next_state, redis_client=redis_client)
        return 0

    receipts = [
        _new_receipt(row, _receipts.PHASE_SETTLED_SWEEP, now).reject(
            _receipts.REJECT_SETTLED, market_status="resolved",
        )
        for row in rows
    ]
    await _flush_pass_receipts(
        session, receipts, stats, _receipts.PHASE_SETTLED_SWEEP,
    )
    stats["funnel"]["settled_receipted"] += len(receipts)
    _write_settled_sweep_state(next_state, redis_client=redis_client)
    logger.info(
        "Settled sweep (%s): %d market(s) recorded as settled and out of the scan",
        stats["funnel"]["settled_sweep_mode"],
        len(receipts),
    )
    return len(receipts)


async def _phase1_pass1_ticker_scan(
    session, stats: dict, now: datetime,
    polymarket_backfill_queue: list, _time_remaining,
) -> set[int]:
    """Phase 1 Pass 1: scan Kalshi markets with known game ticker patterns."""
    from app.models.models import FuturesMarket

    ticker_conditions = [
        func.lower(FuturesMarket.external_id).like(pattern)
        for pattern in _KALSHI_TICKER_LIKE_PATTERNS
    ]
    ticker_result = await session.execute(
        select(FuturesMarket.id)
        .where(
            FuturesMarket.source == "kalshi",
            FuturesMarket.event_id.is_(None),
            # SETTLED MARKETS ARE NOT CANDIDATES (#2798). This pass is the only
            # one that never had a status predicate, and it is also the only one
            # with no LIMIT — so it pulled all 138,676 unlinked ticker-shaped
            # Kalshi rows, of which 131,229 had already resolved, and worked
            # down them by `updated_at DESC` until the clock ran out. It never
            # reached the end and never yielded to Pass 2 or Pass 3.
            #
            # `!= 'resolved'` rather than `== 'open'`: `suspended` is a market
            # whose trading is paused, not one whose answer is fixed, and
            # narrowing this pass is not the place to decide that. Kalshi
            # markets that settled upstream but still read 'open' here
            # (gotcha #33) stay eligible too — the conservative direction, since
            # the cost of attempting one is the status quo.
            FuturesMarket.status != "resolved",
            or_(*ticker_conditions),
        )
        .order_by(FuturesMarket.updated_at.desc())
    )
    ticker_market_ids = [int(mid) for mid in ticker_result.scalars().all()]
    stats["funnel"]["ticker_scan_count"] = len(ticker_market_ids)
    # Always present, so "Pass 1 ran to completion" and "Pass 1 stood down" are
    # distinguishable in the funnel instead of one being an absent key.
    stats["funnel"]["pass1_yielded_to_backlog"] = False
    stats["funnel"]["pass1_not_attempted"] = 0

    receipts: list[MatchReceipt] = []
    processed_ids = set()
    # The flush is in a ``finally`` so that even a failure this pass does NOT
    # anticipate still publishes the receipts already earned. Receipts that die
    # in memory leave their markets reading as never attempted, which is the
    # one state this table exists to abolish.
    try:
        # Counted here rather than off ``markets_scanned``, which skips a row
        # that vanished before its attempt: those rows WERE reached, and calling
        # them "not attempted" would inflate the tail Pass 3 is told to cover.
        reached = 0
        for market_id in ticker_market_ids:
            # Yields ABOVE Pass 3's floor, not at the end of the budget
            # (CERT-817). Running to 120s here is what kept the backlog sweep
            # from ever starting; the rows this drops are the tail of an
            # `updated_at DESC` scan and Pass 3 takes them oldest-first.
            if _time_remaining() < _PASS1_YIELD_AT_SECONDS_REMAINING:
                stats["funnel"]["pass1_yielded_to_backlog"] = True
                stats["funnel"]["pass1_not_attempted"] = (
                    len(ticker_market_ids) - reached
                )
                logger.info(
                    "Phase 1 Pass 1 yielded after %d/%d ticker markets with "
                    "%.0fs left, so Pass 3 can start above its %ds floor",
                    reached, len(ticker_market_ids),
                    _time_remaining(), _BACKLOG_MIN_SECONDS_REMAINING,
                )
                break
            reached += 1
            processed_ids.add(market_id)
            market = await _load_market_row(session, market_id)
            if market is None:
                stats["funnel"].setdefault("row_gone_before_attempt", 0)
                stats["funnel"]["row_gone_before_attempt"] += 1
                continue
            stats["markets_scanned"] += 1
            stats["funnel"]["game_level_detected"] += 1

            receipt = _new_receipt(market, _receipts.PHASE_PASS1_TICKER, now)
            receipts.append(receipt)

            try:
                await _attempt_ticker_market(
                    session, market, receipt, stats, now,
                    polymarket_backfill_queue, _time_remaining,
                )
            except Exception as e:
                await _abandon_attempt(
                    session, market_id=market_id,
                    phase=_receipts.PHASE_PASS1_TICKER,
                    stats=stats, receipt=receipt, exc=e,
                )
    finally:
        await _flush_pass_receipts(session, receipts, stats, _receipts.PHASE_PASS1_TICKER)
    return processed_ids


async def _attempt_ticker_market(
    session, market, receipt: MatchReceipt, stats: dict, now: datetime,
    polymarket_backfill_queue: list, _time_remaining,
) -> None:
    """Pass 1's attempt for one ticker market. Every line of it can raise.

    Lifted whole out of the loop (CERT-774) so that ONE catcher covers the
    entire attempt. The previous shape guarded only ``_try_link_market``, which
    left the candidate search — the part that runs the most queries — able to
    abort the pass and take every unflushed receipt with it.
    """
    matchup = extract_matchup_with_ticker_fallback(
        market.name, external_id=market.external_id,
    )

    ticker_sport = get_sport_prefix_from_ticker(market.external_id)
    if ticker_sport:
        stats["funnel"].setdefault("sport_key_extracted", 0)
        stats["funnel"]["sport_key_extracted"] += 1
    else:
        stats["funnel"].setdefault("sport_key_extraction_failed", 0)
        stats["funnel"]["sport_key_extraction_failed"] += 1

    ticker_game_date = extract_game_date_from_ticker(market.external_id)

    if matchup:
        matched_event = await _find_matching_event(
            session, matchup, market, now,
            game_date_override=ticker_game_date,
            receipt=receipt,
            probe_allowed=_time_remaining() > _PROBE_MIN_SECONDS_REMAINING,
        )
        if matched_event is None:
            matched_event, matchup = await _retry_on_contract_names(
                session, market, matchup, now, ticker_game_date, receipt, stats,
            )
        if matched_event and matchup.format_type == "ticker_parsed":
            stats["funnel"].setdefault("ticker_abbrev_linked", 0)
            stats["funnel"]["ticker_abbrev_linked"] += 1
    else:
        matched_event = await _find_event_by_sport_and_time(
            session, market, now,
            game_date_override=ticker_game_date,
        )
        receipt.detail["path"] = "sport_and_time_fallback"
        if matched_event:
            stats["funnel"].setdefault("sport_time_fallback_linked", 0)
            stats["funnel"]["sport_time_fallback_linked"] += 1

    await _try_link_market(
        session, market, matchup, matched_event, stats,
        ticker_game_date, now, polymarket_backfill_queue,
        receipt=receipt,
    )


async def _kalshi_contract_name_matchup_for(session, market, matchup):
    """#11022: the title matchup re-named from the market's own winner contracts.

    Kalshi tennis match markets only, and only when the title already names two
    sides; see :func:`kalshi_contract_name_matchup` for the one-to-one rule.
    One read of the market's outcome names, made only after the title failed.
    """
    from app.models.models import FuturesOutcome

    if not matchup or not matchup.team_b:
        return None
    if getattr(market, "source", None) != "kalshi":
        return None
    if not is_kalshi_tennis_match_ticker(getattr(market, "external_id", None)):
        return None
    result = await session.execute(
        select(FuturesOutcome.name)
        .where(FuturesOutcome.market_id == market.id)
        .order_by(FuturesOutcome.id)
    )
    return kalshi_contract_name_matchup(matchup, list(result.scalars().all()))


async def _retry_on_contract_names(
    session, market, matchup, now, game_date, receipt, stats,
):
    """#11022: one more search under the contracts' names, after the title found nothing.

    Returns ``(matched_event, matchup)``. On a match the matchup is the contract
    one, so the link records the names that matched; otherwise the title
    matchup comes back unchanged and the caller goes on exactly as before
    (including the auto-create, which still mints from the title).
    """
    contract_matchup = await _kalshi_contract_name_matchup_for(session, market, matchup)
    if contract_matchup is None:
        return None, matchup
    matched_event = await _find_matching_event(
        session, contract_matchup, market, now,
        game_date_override=game_date,
        receipt=receipt,
        probe_allowed=False,
    )
    if receipt is not None:
        receipt.detail["contract_name_pass"] = {
            "team_a": contract_matchup.team_a,
            "team_b": contract_matchup.team_b,
            "matched_event_id": matched_event["event_id"] if matched_event else None,
        }
    if not matched_event:
        return None, matchup
    stats["funnel"].setdefault("contract_name_linked", 0)
    stats["funnel"]["contract_name_linked"] += 1
    return matched_event, contract_matchup


async def _flush_pass_receipts(
    session, receipts: list[MatchReceipt], stats: dict, phase: str,
    session_factory=None,
) -> None:
    """Persist one pass's receipts. Never let bookkeeping cost the matcher.

    IN ITS OWN SESSION, DELIBERATELY. Receipts are a record, not a constraint
    (#2705): nothing downstream reads one to decide a link. Writing them on the
    matcher's session would put the pass's work inside the same transaction as a
    log write, so one bad receipt row could roll back real matching. The record
    must never be able to cost the thing it is recording, so it gets its own
    connection and its own commit boundary.

    THE PRICE OF THAT SEPARATION, and how it is paid. Two sessions means the
    receipt can be durable while the link is not — CERT-771's exact
    reproduction: market 1 links, market 2 raises, the shared rollback erases
    market 1's pending ``event_id``, and the receipt still says
    ``linked_event_id=42``. Two things answer it, and both are needed. The
    matcher now commits each link before claiming it, so the window is closed at
    the source; and every claim is re-read against the database here before
    publication, so a receipt CANNOT assert a link the database does not hold
    even if that first guarantee is later changed.

    The failure IS counted. A receipts table that quietly stops being written is
    worse than no receipts table at all: every consumer would read the resulting
    silence as "nothing to report" (gotcha #53).

    ``session`` is accepted and unused so tests can inject a failing one via
    ``session_factory``; the matcher never passes a factory.
    """
    stats["funnel"].setdefault("receipts_written", 0)
    if not receipts:
        return
    factory = session_factory or get_task_session
    try:
        async with factory() as receipt_session:
            # Never publish a claim the database does not hold (CERT-771).
            downgraded = await verify_links_are_durable(receipt_session, receipts)
            if downgraded:
                stats["funnel"].setdefault("receipt_links_not_durable", 0)
                stats["funnel"]["receipt_links_not_durable"] += downgraded
                logger.warning(
                    "%d receipt(s) in %s claimed a link the database does not "
                    "hold — downgraded to link_not_durable. The matcher is "
                    "losing links to sibling failures.",
                    downgraded, phase,
                )
            written = await flush_receipts(receipt_session, receipts)
            await receipt_session.commit()
        stats["funnel"]["receipts_written"] += written
    except Exception as e:
        stats["funnel"].setdefault("receipt_write_failures", 0)
        stats["funnel"]["receipt_write_failures"] += 1
        stats["errors"].append(f"receipts_{phase}: {str(e)[:120]}")
        logger.warning("Receipt write failed for %s: %s", phase, str(e)[:200])


async def _phase1_pass2_general_scan(
    session, stats: dict, now: datetime, limit: int,
    processed_ids: set[int], polymarket_backfill_queue: list,
    _time_remaining,
) -> None:
    """Phase 1 Pass 2: scan non-ticker game markets (Polymarket + edge cases)."""
    from app.models.models import FuturesMarket, MarketMatchReceipt
    from app.services.polymarket_api import GAMMA_FULL_CONTEST_WINNER_TYPES
    from app.utils.content_understanding import CONTENT_UNDERSTANDING_KEY

    _matchup_base_where = [
        FuturesMarket.source.in_(["kalshi", "polymarket"]),
        FuturesMarket.event_id.is_(None),
        FuturesMarket.status == "open",
    ]
    _matchup_name_filter = or_(
        FuturesMarket.name.ilike("% vs.%"),
        FuturesMarket.name.ilike("% vs %"),
        FuturesMarket.name.ilike("% – %"),
    )

    # #12072: a fixture can arrive after a winner market's last refusal. The
    # recency prefix may never revisit that market, and Pass 3's never-attempted
    # prefix can fill its budget first. Reserve at most a fifth of these same
    # slots for dated, venue-labelled winners, oldest receipt first. The date
    # only prioritises an attempt; the ordinary fixture and identity gates
    # still decide every link. Legacy rows retain the recency/backlog paths.
    retry_budget = min(100, max(0, limit // 5))
    retry_ids: list[int] = []
    if retry_budget > 0:
        retry_result = await session.execute(
            select(FuturesMarket.id)
            .join(
                MarketMatchReceipt,
                MarketMatchReceipt.market_id == FuturesMarket.id,
            )
            .where(
                *_matchup_base_where,
                _matchup_name_filter,
                FuturesMarket.source == "polymarket",
                FuturesMarket.market_metadata[CONTENT_UNDERSTANDING_KEY][
                    "venue_type"
                ].astext.in_(GAMMA_FULL_CONTEST_WINNER_TYPES),
                FuturesMarket.resolution_date >= now - timedelta(hours=6),
                FuturesMarket.resolution_date <= now + timedelta(hours=48),
                MarketMatchReceipt.last_attempted_at <= now - timedelta(minutes=15),
            )
            .order_by(
                MarketMatchReceipt.last_attempted_at.asc(),
                FuturesMarket.id.asc(),
            )
            .limit(retry_budget)
        )
        retry_ids = [int(mid) for mid in retry_result.scalars().all()]

    matchup_result = await session.execute(
        select(FuturesMarket.id)
        .where(
            *_matchup_base_where,
            _matchup_name_filter,
            FuturesMarket.id.notin_(retry_ids),
        )
        .order_by(FuturesMarket.updated_at.desc())
        .limit(max(0, limit - len(retry_ids)))
    )
    matchup_ids = [int(mid) for mid in matchup_result.scalars().all()]

    remaining_budget = max(0, limit // 5)
    remaining_ids: list[int] = []
    if remaining_budget > 0:
        remaining_result = await session.execute(
            select(FuturesMarket.id)
            .where(*_matchup_base_where, ~_matchup_name_filter)
            .order_by(FuturesMarket.updated_at.desc())
            .limit(remaining_budget)
        )
        remaining_ids = [int(mid) for mid in remaining_result.scalars().all()]

    # One retry followed by four fresh matchups also preserves fresh-ingest
    # headroom when the time reserve stops the pass before its row cap.
    unlinked_ids = list(matchup_ids)
    for index, market_id in enumerate(retry_ids):
        unlinked_ids.insert(index * 5, market_id)
    unlinked_ids.extend(remaining_ids)
    stats["funnel"]["general_scan_count"] = len(unlinked_ids)
    stats["funnel"]["pass2_yielded_to_backlog"] = False
    stats["funnel"]["matchup_scan_count"] = len(matchup_ids) + len(retry_ids)
    stats["funnel"]["remaining_scan_count"] = len(remaining_ids)
    stats["funnel"]["winner_retry_scan_count"] = len(retry_ids)

    receipts: list[MatchReceipt] = []
    try:
        for market_id in unlinked_ids:
            # Same reserve as Pass 1, one share lower (CERT-817).
            if _time_remaining() < _PASS2_YIELD_AT_SECONDS_REMAINING:
                stats["funnel"]["pass2_yielded_to_backlog"] = True
                logger.info(
                    "Phase 1 Pass 2 yielded after %d markets scanned with "
                    "%.0fs left, so Pass 3 can start above its %ds floor",
                    stats["markets_scanned"], _time_remaining(),
                    _BACKLOG_MIN_SECONDS_REMAINING,
                )
                break
            if market_id in processed_ids:
                continue

            processed_ids.add(market_id)
            market = await _load_market_row(session, market_id)
            if market is None:
                stats["funnel"].setdefault("row_gone_before_attempt", 0)
                stats["funnel"]["row_gone_before_attempt"] += 1
                continue
            await _attempt_market(
                session, market, stats, now, polymarket_backfill_queue,
                _time_remaining, receipts, _receipts.PHASE_PASS2_GENERAL,
            )
    finally:
        await _flush_pass_receipts(session, receipts, stats, _receipts.PHASE_PASS2_GENERAL)


async def _attempt_market(
    session, market, stats: dict, now: datetime,
    polymarket_backfill_queue: list, _time_remaining,
    receipts: list[MatchReceipt], phase: str,
) -> None:
    """One matching attempt against one market, with its receipt (#2705).

    Lifted verbatim out of Pass 2 so Pass 3 (the backlog sweep) runs the SAME
    decision path rather than a second copy of it. A backlog pass that matched
    by slightly different rules would be a new source of disagreement, and the
    whole point of the sweep is that the tail of the queue gets the identical
    treatment the head already gets.

    THE ATTEMPT IS THE UNIT OF FAILURE (CERT-774). The receipt is opened first
    and the whole body runs inside one catcher, so no path through the attempt
    — candidate search included, not just the link — can escape past this
    market and end the pass.
    """
    market_id = int(market.id)
    stats["markets_scanned"] += 1
    receipt = _new_receipt(market, phase, now)
    receipts.append(receipt)
    try:
        await _run_one_attempt(
            session, market, receipt, stats, now,
            polymarket_backfill_queue, _time_remaining,
        )
    except Exception as e:
        await _abandon_attempt(
            session, market_id=market_id, phase=phase,
            stats=stats, receipt=receipt, exc=e,
        )


async def _join_polymarket_group_row(
    session, market, receipt: MatchReceipt, stats: dict,
    polymarket_backfill_queue: list,
) -> bool:
    """Attach a not-game-level Polymarket child to the row its group already holds.

    #9450. Polymarket sends one game as a group of children
    (``polymarket_sub_market``): the match market ("Jingshan: Lloyd Harris vs
    Alexis Galarneau"), set winners, spreads and handicaps are all classified
    ``game_prop``, so this pass refuses every one of them as not game level.
    They were only ever attached by the MATCHED branch of `_try_link_market`,
    which sweeps the whole group onto the event it matched. The auto-create
    branch — a new row, #5821's container link, #8430's group-sibling link —
    moves only the child that arrived. So when a match's first game-level
    child was an O/U line that created the row, its match market stayed
    unlinked for good and the page served no probability. Production,
    2026-09-28: 28 upcoming tennis matches, Harris v Galarneau among them.

    The answer is `_polymarket_group_sibling_event_id`, the resolver the create
    path already trusts: the venue's own event id says these children are one
    game, the #4965 fixture guard vets the row, and a group split over several
    rows goes to its preferred one. It runs on every attempt, so a match market
    listed after its row was created joins on the next cycle rather than never.

    Returns False — the caller's refusal, unchanged — when there is no row.
    """
    event_id = await _polymarket_group_sibling_event_id(session, market)
    if event_id is None:
        return False
    market_id = int(market.id)
    market.event_id = event_id
    _set_market_sport_fields(market, {"event_id": event_id})
    stats["newly_linked"] += 1
    stats["funnel"]["linked"] += 1
    stats["funnel"].setdefault("group_prop_joins", 0)
    stats["funnel"]["group_prop_joins"] += 1
    logger.info(
        "Linking Polymarket child '%s' to event %d (#9450) — not game level on "
        "its own, but its group %s already sits there",
        market.name, event_id, market.group_id,
    )
    # Durable before claimed (CERT-771 / CERT-774), as in `_try_link_market`.
    await session.commit()
    polymarket_backfill_queue.append((market_id, event_id))
    receipt.link(event_id, how="group_sibling_link")
    return True


def _venue_moneyline_match_name(market) -> Optional[str]:
    """The ``A vs B`` behind a venue-labelled tennis moneyline's title, or None.

    #9494. Polymarket titles a Challenger or ITF match with the bare city as its
    label: "Curitiba: Ryan Dickerson vs Jose Pereira", "M15 Ann Arbor, MI: …",
    "W35 Reims: …". `_CATEGORY_PREFIX_RE` strips a tournament it can name
    ("China Open:", "Porto 2 (Doubles):"), and a city is a list with no end, so
    these read as not game level. A bigger group still reached its row, because
    an O/U sibling ("A vs. B: Total Sets O/U 2.5") IS game level: it linked the
    row, and #9450 pulled the match market onto it. A Challenger group often
    carries the moneyline and nothing else. Nothing links it, so the match's
    page runs on Kalshi alone. Production, 2026-09-28: Dickerson v Pereira
    (event 15320435), plus 20 more upcoming matches with a row to join.

    The label is only stripped when two independent signals agree (standing
    notice 40): Gamma's own ``sportsMarketType`` says this market prices who
    wins the match (`is_full_contest_winner_type`, exact match), and what
    follows the one colon is a bare matchup on its own. A prop label never gets
    through. "Set 1 Winner:", "Set Handicap:" and "Completed Match:" all carry
    their own Gamma types, and a title with a second colon is refused outright.
    An absent label (~21% of markets) answers None, the refusal as before.

    #9827: esports, the same two signals and the same join-only contract.
    Polymarket titles every esports match winner "<Game>: A vs B (BOn) -
    <Tournament>", which is not game level either; the title is read by
    `esports_winner_matchup_name`, anchored on #2947's `(BOn)` marker and
    refusing every derivative tail. Measured on production 2026-09-30, over
    14 days of esports titles, it refuses every derivative Gamma type
    (child_moneyline, totals, map_handicap, round/kill props) on its own; the
    `moneyline` gate is the second, independent signal.
    """
    if getattr(market, "source", None) != "polymarket":
        return None
    sport = getattr(market, "llm_sport_category", None)
    if sport not in ("tennis", "esports"):
        return None
    from app.services.polymarket_api import is_full_contest_winner_type
    from app.utils.content_understanding import understanding_from_metadata

    understanding = understanding_from_metadata(
        getattr(market, "market_metadata", None)
    )
    if not understanding or not is_full_contest_winner_type(
        understanding.get("venue_type")
    ):
        return None
    if sport == "esports":
        return esports_winner_matchup_name(market.name or "")
    label, colon, rest = (market.name or "").partition(":")
    rest = rest.strip()
    if not colon or not label.strip() or not rest or ":" in rest:
        return None
    if not is_game_level_market(rest, market.category):
        return None
    return rest


async def _run_one_attempt(
    session, market, receipt: MatchReceipt, stats: dict, now: datetime,
    polymarket_backfill_queue: list, _time_remaining,
) -> None:
    """The attempt itself: classify, parse, search, link. May raise."""
    match_name = market.name
    # #9494: a venue-labelled moneyline read through its city label may JOIN a
    # row that already exists, and never mints one. Its title alone would have
    # created nothing, and a row minted from a full name beside Kalshi's
    # surname row would be two rows for one game.
    join_only = False
    if not is_game_level_market(
        market.name, market.category,
        external_id=market.external_id,
    ):
        if await _join_polymarket_group_row(
            session, market, receipt, stats, polymarket_backfill_queue,
        ):
            return
        match_name = _venue_moneyline_match_name(market)
        if match_name is None:
            stats["funnel"]["not_game_level"] += 1
            if len(stats["funnel"]["sample_not_game_level"]) < 10:
                stats["funnel"]["sample_not_game_level"].append(
                    {"source": market.source, "name": market.name,
                     "external_id": market.external_id}
                )
            if not _receipt_parent_or_not_game_level(market, receipt):
                receipt.reject(_receipts.REJECT_NOT_GAME_LEVEL, category=market.category)
            return
        join_only = True

    matchup = extract_matchup_with_ticker_fallback(
        match_name, external_id=market.external_id,
    )
    if not matchup:
        stats["funnel"]["no_matchup_extracted"] += 1
        receipt.reject(_receipts.REJECT_NO_MATCHUP)
        return

    stats["funnel"]["game_level_detected"] += 1
    game_date = (
        extract_game_date_from_ticker(market.external_id)
        if market.source == "kalshi" else None
    )

    # #6134: a derivative SEARCHES on the fixture's real away team and MINTS on
    # nothing. `matchup` below is the raw one — `_try_link_market` hands it to
    # `_create_event_from_prediction_market`, which stamps team_b as the away
    # team's name, and that is the hole #2871 closed. Only the search copy is
    # cleaned, which is the half `is_derivative_market_name`'s own docstring
    # promised ("may link to a fixture we already hold") and never had.
    matched_event = await _find_matching_event(
        session, matchup_for_link_search(matchup, match_name), market, now,
        game_date_override=game_date,
        receipt=receipt,
        probe_allowed=_time_remaining() > _PROBE_MIN_SECONDS_REMAINING,
    )
    if matched_event is None:
        matched_event, matchup = await _retry_on_contract_names(
            session, market, matchup, now, game_date, receipt, stats,
        )

    await _try_link_market(
        session, market, matchup, matched_event, stats,
        game_date, now, polymarket_backfill_queue,
        receipt=receipt, **({"allow_create": False} if join_only else {}),
    )
    if join_only and receipt.outcome == _receipts.OUTCOME_LINKED:
        stats["funnel"].setdefault("venue_moneyline_joins", 0)
        stats["funnel"]["venue_moneyline_joins"] += 1


async def _phase1_pass3_backlog_scan(
    session, stats: dict, now: datetime, processed_ids: set[int],
    polymarket_backfill_queue: list, _time_remaining,
) -> None:
    """Phase 1 Pass 3: attempt the markets the other two passes never reach.

    THE BUG THIS CLOSES. Pass 2 selects ``ORDER BY updated_at DESC LIMIT 500``
    from a population of 21,412 open unlinked markets (ARTIFACT-M-20260902-O).
    Whatever is not in the freshest 600 is not attempted — not refused, not
    scored, not looked at. Measured 2026-09-02, that is exactly what happened to
    the 8/28 Polymarket US Open wave: three groups at zero links while every
    8/31–9/01 group linked, with nothing about the names, the candidates or the
    market shapes separating them (ARTIFACT-M-20260902-N). A queue ordered by
    recency starves its own tail, and ``event_id IS NULL`` cannot tell you it is
    happening.

    THE ORDER IS THE FIX. Never-attempted first, then oldest receipt first. A
    market cannot be overtaken by a newer wave, because the thing that puts it
    at the front of the queue is precisely how long it has been waiting.

    THE CAP IS REPORTED, NOT SILENT. ``backlog_dropped`` says how many eligible
    markets this cycle did not reach; ``backlog_oldest_receipt_age_s`` says how
    stale the back of the queue is. Between them the bus can state the real
    coverage guarantee instead of inferring one from a scan that says nothing
    about what it skipped.
    """
    from app.models.models import FuturesMarket, MarketMatchReceipt

    stats["funnel"]["backlog_scanned"] = 0
    stats["funnel"]["backlog_dropped"] = 0
    stats["funnel"]["backlog_skipped_budget"] = False

    if _time_remaining() < _BACKLOG_MIN_SECONDS_REMAINING:
        logger.info("Skipping Phase 1 Pass 3 — only %.0fs remaining", _time_remaining())
        stats["funnel"]["backlog_skipped_budget"] = True
        return

    base_where = [
        FuturesMarket.source.in_(["kalshi", "polymarket"]),
        FuturesMarket.event_id.is_(None),
        FuturesMarket.status == "open",
    ]

    # Never-attempted first. Kept as its own query rather than an ORDER BY over
    # a LEFT JOIN: NOT EXISTS against a unique index is a cheap anti-join, while
    # sorting 21k rows on a nullable joined column is a sort every cycle.
    never_result = await session.execute(
        select(FuturesMarket.id)
        .where(
            *base_where,
            ~select(MarketMatchReceipt.id)
            .where(MarketMatchReceipt.market_id == FuturesMarket.id)
            .exists(),
        )
        .order_by(FuturesMarket.id)
        .limit(_BACKLOG_SCAN_MAX)
    )
    backlog = [int(mid) for mid in never_result.scalars().all()]
    stats["funnel"]["backlog_never_attempted"] = len(backlog)
    # THE NEVER-ATTEMPTED PREFIX, BY LENGTH. `backlog` is about to be extended
    # with the stale tail, and only the prefix carries the id watermark: the
    # stale rows already have receipts, so how far we got through them says
    # nothing about coverage (#7801).
    never_attempted_count = len(backlog)

    if len(backlog) < _BACKLOG_SCAN_MAX:
        stale_result = await session.execute(
            select(FuturesMarket.id, MarketMatchReceipt.last_attempted_at)
            .join(
                MarketMatchReceipt,
                MarketMatchReceipt.market_id == FuturesMarket.id,
            )
            .where(*base_where)
            .order_by(MarketMatchReceipt.last_attempted_at.asc())
            .limit(_BACKLOG_SCAN_MAX - len(backlog))
        )
        stale_rows = stale_result.all()
        backlog.extend(int(mid) for mid, _ in stale_rows)
        if stale_rows:
            oldest = stale_rows[0][1]
            if oldest is not None:
                if oldest.tzinfo is None:
                    oldest = oldest.replace(tzinfo=timezone.utc)
                stats["funnel"]["backlog_oldest_receipt_age_s"] = int(
                    (now - oldest).total_seconds()
                )

    # The honest denominator. Without it "backlog_dropped" would only count the
    # rows this pass FETCHED and did not reach, and would read as zero on every
    # cycle where the cap alone did the truncating — a silent cap wearing a
    # counter (gotcha: no silent caps).
    eligible_total = await session.scalar(
        select(func.count()).select_from(FuturesMarket).where(*base_where)
    )
    stats["funnel"]["backlog_eligible_total"] = int(eligible_total or 0)

    receipts: list[MatchReceipt] = []
    budget_exhausted = False
    # The id watermark published with the run (#7801). It advances on REACHING a
    # never-attempted row, not on attempting one: a row skipped because another
    # pass already took it (`processed_ids`) or because it vanished under us was
    # still looked at, and leaving it above the watermark would re-indict it
    # forever. None while the prefix is empty — no never-attempted rows means no
    # id bound is needed, which is what `never_attempted_id_bound` reads it as.
    never_attempted_max_id: Optional[int] = None
    try:
        for backlog_index, market_id in enumerate(backlog):
            if _time_remaining() < _BACKLOG_DOWNSTREAM_RESERVE_SECONDS:
                logger.info(
                    "Phase 1 Pass 3 stopped at the downstream reserve after %d/%d "
                    "fetched backlog markets (%.0fs left for Phase 1.5 + Phase 2)",
                    stats["funnel"]["backlog_scanned"], len(backlog), _time_remaining(),
                )
                budget_exhausted = True
                break
            if backlog_index < never_attempted_count:
                never_attempted_max_id = market_id
            if market_id in processed_ids:
                continue
            processed_ids.add(market_id)
            market = await _load_market_row(session, market_id)
            if market is None:
                stats["funnel"].setdefault("row_gone_before_attempt", 0)
                stats["funnel"]["row_gone_before_attempt"] += 1
                continue
            stats["funnel"]["backlog_scanned"] += 1
            await _attempt_market(
                session, market, stats, now, polymarket_backfill_queue,
                _time_remaining, receipts, _receipts.PHASE_PASS3_BACKLOG,
            )

        stats["funnel"]["backlog_dropped"] = max(
            0, stats["funnel"]["backlog_eligible_total"]
            - stats["funnel"]["backlog_scanned"]
        )
        if stats["funnel"]["backlog_dropped"]:
            logger.info(
                "Phase 1 Pass 3: %d eligible market(s) not attempted this cycle "
                "(cap=%d, budget_exhausted=%s) — they lead the queue next run",
                stats["funnel"]["backlog_dropped"], _BACKLOG_SCAN_MAX, budget_exhausted,
            )
    finally:
        await _flush_pass_receipts(session, receipts, stats, _receipts.PHASE_PASS3_BACKLOG)
        # THE RUN IS RECORDED WHERE THE RUN CANNOT BE OVERWRITTEN. The receipts
        # just flushed carry phase=pass3_backlog, but that label is the market's,
        # not the run's: Pass 1/2 re-attempt these same open unlinked markets and
        # the upsert overwrites `phase`, so counting labels can report "the
        # backlog pass never ran" minutes after it ran (CERT-819). The durable
        # per-phase row cannot be touched by another pass. In the `finally` on
        # purpose — a pass that died partway through still ran, and the coverage
        # reader needs to know that more, not less.
        # AND THE RUN SAYS HOW FAR IT GOT, NOT ONLY THAT IT WENT. `ran_at` is the
        # task's start, so the time floor alone claims the pass looked at
        # everything born before then — false whenever the cap truncated the
        # id-ordered never-attempted queue, which is what filed 187 rows as
        # "never attempted" at 19:27Z on 2026-09-21 and auto-closed them one
        # cycle later (#7801). The watermark is the second bound.
        run_stage = await _pass_runs.record_pass_run(
            phase=_receipts.PHASE_PASS3_BACKLOG,
            ran_at=now,
            rows_attempted=stats["funnel"]["backlog_scanned"],
            eligible_total=stats["funnel"].get("backlog_eligible_total"),
            never_attempted_max_id=never_attempted_max_id,
        )
        stats["funnel"]["backlog_run_recorded"] = run_stage.get("status")
        stats["funnel"]["backlog_never_attempted_max_id"] = never_attempted_max_id


async def _relink_collapsed_game_markets(session) -> int:
    """#944: re-link Kalshi multi-game-series GAME markets that collapsed onto
    the LAST game's event.

    Kalshi ``commence_time`` is the resolution/close date (gotcha #14), so every
    game in a series shares one commence_time and the registry's structured
    match collapses all of that series' game markets onto the last game's event
    (e.g. 7 MIN-COL ``KXNHLSPREAD`` games all linked to the single May-14 event).
    The real game date lives in the TICKER (``KXNHLSPREAD-26MAY03MINCOL`` ->
    May 3); the currently-linked event already has the correct TEAMS (right
    matchup, wrong date), so we find the event with the same team-set — either
    home/away orientation, since Kalshi ticker order differs from our home/away
    (gotchas #16/#32) — on the ticker date and move ``event_id`` +
    ``commence_time`` there. Completed/closed events are eligible (gotcha #32),
    closest-by-ticker-date tiebreaker.

    Idempotent + write-on-change (so this ALSO serves as the forward-fix on each
    matching run — cheap no-op once clean). It moves ONLY ``event_id`` and the
    derived ``commence_time`` — it NEVER touches ``is_winner`` /
    ``calibration_probability`` (those live on futures_outcomes; the stored
    Kalshi settlements are correct, only the link was wrong — gotcha #21).
    Bounded to the game-market cohort (no broad in-memory pull, gotcha #899).
    """
    try:
        # #1147 family: this correlated self-join UPDATE (a LATERAL scan of events
        # per mislinked market) can grow with the population and hang the realtime
        # matching worker if it ever runs long. Bound it — a timeout aborts THIS
        # statement, the except below logs it, and the next run retries; it never
        # blocks live polling. SET LOCAL is scoped to this transaction (reset on the
        # commit below).
        await session.execute(text("SET LOCAL statement_timeout = '30s'"))
        r = await session.execute(text(r"""
            WITH mislinked AS (
                SELECT fm.id AS mid, fm.event_id AS cur_eid,
                       to_date(substring(fm.external_id from '^KX[A-Z]+-(\d{2}[A-Z]{3}\d{2})'),'YYMONDD') AS tdate,
                       cur.home_team_name AS h, cur.away_team_name AS a
                FROM futures_markets fm
                JOIN events cur ON cur.id = fm.event_id
                WHERE fm.source = 'kalshi'
                  AND fm.external_id ~ '^KX(NHL|NBA|MLB)(SPREAD|TOTAL|GAME|MONEYLINE)'
                  AND substring(fm.external_id from '^KX[A-Z]+-(\d{2}[A-Z]{3}\d{2})') IS NOT NULL
                  AND ABS(cur.commence_time::date - to_date(substring(fm.external_id from '^KX[A-Z]+-(\d{2}[A-Z]{3}\d{2})'),'YYMONDD')) > 1
            )
            UPDATE futures_markets fm
            SET event_id = tgt.id, commence_time = tgt.commence_time, updated_at = NOW()
            FROM mislinked ml
            JOIN LATERAL (
                SELECT e2.id, e2.commence_time
                FROM events e2
                WHERE ((e2.home_team_name = ml.h AND e2.away_team_name = ml.a)
                    OR (e2.home_team_name = ml.a AND e2.away_team_name = ml.h))
                  AND e2.commence_time::date BETWEEN ml.tdate - 1 AND ml.tdate + 1
                  AND e2.id <> ml.cur_eid
                  AND e2.status IN ('scheduled','live','completed','closed')
                ORDER BY ABS(e2.commence_time::date - ml.tdate), e2.id
                LIMIT 1
            ) tgt ON true
            WHERE fm.id = ml.mid AND fm.event_id <> tgt.id
            RETURNING fm.id AS mid, fm.source AS msource,
                      fm.external_id AS mext, fm.name AS mname,
                      ml.cur_eid AS from_eid, tgt.id AS to_eid
        """))
        # RETURNING, not rowcount, because LINKLOSS-02 needs the PAIR. This
        # statement MOVES links — 261 of them in one run is an ordinary night —
        # and a count alone leaves every one of those moves looking, from
        # outside, exactly like the matcher having dropped a link.
        moved_rows = r.all()
        n = len(moved_rows)
        await session.commit()
        if n:
            logger.info(
                "Relink collapsed game markets (#944): moved %d markets to correct-date events", n
            )
            await _receipt_bulk_moves(
                [
                    (row.from_eid, row.to_eid, {
                        "id": row.mid, "source": row.msource,
                        "external_id": row.mext, "name": row.mname,
                    })
                    for row in moved_rows
                ],
                phase=_receipts.PHASE_RELINK_COLLAPSED,
                label="relink_collapsed_game_markets",
            )
        return n
    except Exception as e:
        logger.error("Relink collapsed game markets error: %s", e)
        # #1147: a statement_timeout (or any error) leaves the transaction aborted;
        # roll back so the shared session isn't poisoned for the caller's next op
        # ("current transaction is aborted" cascade).
        try:
            await session.rollback()
        except Exception:
            pass
        return 0


#: Hard cap on the Kalshi tennis rows pulled for segment reconciliation. The
#: source+window+prefix filter already bounds this to the low thousands
#: (measured 2026-09-02: 589 open ATP/WTA rows of any age + 3,782 resolved rows
#: created inside `KALSHI_SEGMENT_WINDOW_DAYS`, during the US Open fortnight —
#: i.e. at the yearly peak). The cap is a BACKSTOP against a Kalshi series
#: explosion, not a routine bound, which is why tripping it now REFUSES the pass
#: (see `_reconcile_kalshi_match_segments`) instead of silently reconciling a
#: partial view.
MAX_KALSHI_SEGMENT_ROWS = 20000

#: Q048: how far back the segment reconciler looks for markets that are no
#: longer `open`.
#:
#: The reconciler used to read `status == "open"` and nothing else, which made
#: convergence a RACE it loses exactly when it matters. A tennis match-winner
#: market (`KXATPMATCH-…`) resolves the moment the match ends — and the moment
#: the match ends is precisely when a ghost event holding it becomes the
#: user-visible defect: a finished match still advertised as upcoming. If the
#: schedule-derived twin had not appeared yet while the market was still open,
#: `_choose_segment_event` saw ONE candidate, returned `single`, moved nothing,
#: and the market then resolved out of the reconciler's sight forever.
#:
#: Measured on production 2026-09-02 with this module's own
#: `kalshi_match_segment_key`: of 2,933 Kalshi tennis markets created since the
#: US Open began, **25 sit on the wrong event of their own segment, and all 25
#: are `resolved`** — a 100% blind spot. 17 of them are ones where the
#: open-only read concludes `single` and moves nothing.
KALSHI_SEGMENT_WINDOW_DAYS = 14

#: A `commence_time_source` of this value means the time was DERIVED FROM THE
#: TICKER because nothing better existed — an auto-created row, midnight UTC,
#: with names parsed out of a market title ("Wu" / "Walton"). Any other non-null
#: provenance means the event came from a real schedule (`odds_api`, `espn`,
#: `statpal`), which is what the draw register and the tournament page point at.
#:
#: q076 moved the literal to `app.utils.event_completion`, where the two status
#: clocks now read it as well. Re-exported under the old private name so this
#: module's reconciliation rule and those clocks can never disagree about which
#: provenance is derived — one string, three readers.
_TICKER_DERIVED_COMMENCE_SOURCE = TICKER_DERIVED_COMMENCE_SOURCE

#: #6720 — the coarse ticker families the segment reconciler READS. This bounds
#: the query; it does not decide anything (`kalshi_game_segment_key` does).
#: Measured on production 2026-09-17: this set selects 9,721 rows against the
#: 20,000-row refuse cap below, i.e. 51% headroom (9,498 earlier the same day —
#: the read grows with the fixture calendar, so re-measure, never quote this).
#: Adding a family here costs read volume and nothing else — but check that
#: count first, because blowing the cap does not reconcile less, it reconciles
#: NOTHING (the truncation guard refuses the whole pass, tennis included).
_KALSHI_SEGMENT_TICKER_PREFIXES = (
    "kxatp%", "kxwta%",                                   # tennis (the original)
    "kxnfl%", "kxmlb%", "kxufc%",                         # #6720
    "kxepl%", "kxsoc%", "kxlaliga%", "kxbundesliga%",     # soccer, by family
    "kxseriea%", "kxligue1%", "kxmls%", "kxuel%",
    "kxuecl%", "kxfacup%", "kxeflcup%", "kxdfbpokal%",
    "kxcoppaitalia%", "kxleaguescup%", "kxconmebol%",
    "kxbrasileiro%",
)


def _choose_segment_event(event_ids, provenance: dict, anchored: dict) -> tuple:
    """Pick the ONE event a Kalshi game segment's markets should all sit on.

    Returns ``(event_id, reason)``; ``event_id`` is ``None`` when the choice is
    ambiguous, in which case nothing moves and the reason is counted.

    * One candidate → it wins, and nothing is moved off anything.
    * Exactly one candidate carries a PROVIDER ANCHOR (an ``espn_id`` or an
      ``external_id``) → it wins. The others are id-less auto-creates, and an
      id-less claim is never the survivor (gotcha #32).
    * No candidate carries an anchor → REFUSE. Two id-less auto-creates are
      indistinguishable on evidence, and picking by row order would be a coin
      flip dressed as a reconciliation.
    * Several anchored candidates → fall back to the provenance rule below, and
      refuse unless it forces a single answer.

    ═══ #6720: WHY THE ANCHOR, AND NOT ``commence_time_source`` ═══

    This rule used to read provenance alone: the candidate whose
    ``commence_time_source`` was not ``kalshi_ticker`` won, on the reasoning
    that anything else "came from a real schedule". That discriminator was
    aimed at a value almost nothing carries any more. Measured on production
    2026-09-17 over every id-less event created since 2026-08-01:

        kalshi              82,587   (still being written — last 07:06Z that day)
        polymarket          10,634
        polymarket_venue     1,624
        kalshi_ticker        1,199   (last written 2026-09-13 08:37Z)
        statpal                197
        kalshi_occurrence       57   (last written 2026-09-13 08:37Z)

    ``kalshi_ticker`` is 1.4% of the population the rule has to judge. A Kalshi
    auto-create stamped ``kalshi`` therefore read as "came from a real
    schedule", every real contest scored two schedule-derived candidates, and
    the pass returned ``ambiguous`` and moved nothing — on its own tennis
    population as much as anywhere else. The three id-less twins in #6720's
    worked specimens carry three DIFFERENT strings (``kalshi``,
    ``kalshi_occurrence`` and ``statpal``), which is the clearest statement
    available that provenance is the wrong axis: it names a writer, and writers
    keep being added.

    The anchor is the right axis because it is the same evidence ruling 048
    already turns on, and it does not drift when a new ingest path appears: a
    row either dereferences to a provider's schedule or it does not.

    The provenance arm is KEPT, not deleted, for the several-anchored case,
    where it is still the only tiebreak available and still refuses far more
    often than it fires.
    """
    ids = sorted({int(e) for e in event_ids if e})
    if not ids:
        return None, "no_anchor"
    if len(ids) == 1:
        return ids[0], "single"
    with_anchor = [eid for eid in ids if anchored.get(eid)]
    if len(with_anchor) == 1:
        return with_anchor[0], "anchored"
    if not with_anchor:
        return None, "ambiguous_idless"
    scheduled = [
        eid for eid in with_anchor
        if provenance.get(eid) not in (None, _TICKER_DERIVED_COMMENCE_SOURCE)
    ]
    if len(scheduled) == 1:
        return scheduled[0], "schedule_derived"
    return None, "ambiguous"


async def _reconcile_kalshi_match_segments(session) -> dict:
    """Q435 / #6720: every market on ONE Kalshi game resolves to ONE event.

    ═══ #6720: WHAT CHANGED, AND WHAT IT COST TO LEAVE ═══

    This pass was scoped to tennis (`KXATP%`/`KXWTA%`) because that was the
    measured population in August. The ticker grammar it reads is not
    tennis-specific, and the same split was measured across every in-season
    sport on production 2026-09-17 — 68 fixtures holding **174 Kalshi markets
    on an id-less twin of an event that already exists**, in a 14-day window:

        MLB          56        NFL          40        soccer       45
        tennis       19        UFC           7        (the rest)    7

    The reader-visible half is a fixture page that renders a fraction of what
    the venue priced for it. `/events/15297802` (Freiburg v M'gladbach) served
    3 Kalshi markets while 12 more — Total Goals, Spread, BTTS, Team Total and
    the half variants — sat on `15307870`, an id-less duplicate no page links
    to. Saints v Lions served 54 and kept its four quarter-winners on a
    `voided` twin.

    Two things had to change together, and either alone is inert: the
    population (here) and the discriminator (`_choose_segment_event`, which
    was refusing `ambiguous` on essentially every real contest — see its
    docstring for the measurement).

    ═══ #6720 q2: THE CUPS WERE SPLIT BY THE KEY'S OWN SCOPE ═══

    The widening above landed and drove the stranded count to zero — and its
    after-check could not see this, because an after-check that replays the key
    is blind to a bug IN the key. `kalshi_game_segment_key` scoped by the full
    `get_sport_key_from_ticker` answer, which for a cup is the competition on
    the `*GAME` leg and the bare prefix `soccer` on every other leg (#3446,
    deliberately). One fixture therefore became two segments, each read alone:
    `single` on the linked half, `no_anchor` on the unlinked one, forever.

    Measured on production 2026-09-17: **34 game ids / 136 markets split this
    way, 34 of 34 the same game, 0 collisions** — and four markets stranded by
    it right then, on two finished Europa League pages. `/events/15298546`
    (Be'er Sheva 0-0 Dinamo Zagreb) served Kalshi's BTTS, Spread and Total and
    NOT its match winner, so the question that decides the game had one source
    on a page where the venue had priced two.

    The scope is now the sport prefix and the competition is checked as a
    segment-level refusal (`ambiguous_competition`). Replayed against the same
    9,721-market production snapshot before it shipped: 4 ADOPT, **0 CONVERGE**
    — nothing is taken off any event — and the `ambiguous`/`ambiguous_idless`
    refusal controls held identically, which is the assertion that matters
    (a refusal that DROPPED would be absorption on no evidence).

    ═══ THE BUG THIS CLOSES ═══

    Kalshi prices a tennis match through several of its OWN events, one per
    series, all carrying the same match segment in the ticker. Our matcher
    treats each as an independent game market, so they scatter. Measured on
    production 2026-08-29, `KXATPMATCH-26AUG30BUBWOL` and its four siblings:

        KXATPMATCH-26AUG30BUBWOL       -> event 15293809  (odds_api, 15:00Z)
        KXATPSETWINNER-…BUBWOL-1/2/3   -> event 15295024  (kalshi_ticker, 00:00Z)
        KXATPEXACTMATCH-…BUBWOL        -> event 15295024
        KXATPGTOTAL-…BUBWOL-T22        -> (nothing)

    The US Open draw register pins 15293809, so `/api/events/15293809/game-
    markets` returned the winner and NOTHING ELSE, while the four props rendered
    perfectly on 15295024 — an event page with no route to it. The page was not
    missing the data. It was pointed at the wrong one of two rows for one match.

    ═══ WHY THIS IS ID-ANCHORED AND NOT A LOOSENING ═══

    `kalshi_match_segment_key` READS Kalshi's own event segment out of the
    ticker: same source, same key, parsed (ruling 048 arm A). No name is
    compared, no time window is opened, and no event row is absorbed into
    another — the twin survives, it simply stops holding markets that belong to
    the match the register named. That is exactly the "id-keyed reconciliation
    drains the duplicate" clause, executed.

    Two operations, both idempotent and write-on-change:

    * **ADOPT** — a market with no event joins the one its own segment already
      resolved to. Purely additive; nothing is unlinked.
    * **CONVERGE** — a segment spanning two events moves onto the
      schedule-derived one (see `_choose_segment_event`). Refuses when the
      choice is not forced.

    ═══ Q048: WHY THIS READS RESOLVED MARKETS, NOT JUST OPEN ONES ═══

    The first cut of this pass read `status == "open"`, and that one word made
    convergence a RACE that it loses at exactly the worst moment.

    A tennis match-winner market resolves when the match ends. The match ending
    is also the instant the ghost becomes the user-visible defect — a finished
    match still advertised as an upcoming fixture. So if the schedule-derived
    twin had not yet appeared while the winner market was open (one candidate ⇒
    `_choose_segment_event` returns `single` ⇒ nothing moves), the market
    resolved straight out of this pass's sight and stayed on the ghost forever.

    Measured on production 2026-09-02, over the 2,933 Kalshi tennis markets
    created since the US Open began: **25 markets sat on the wrong event of
    their own segment, and all 25 were `resolved`** — the open-only read had a
    100% blind spot on exactly this population. Every one of the 25 was a
    `KX*MATCH-*` ticker, i.e. the market that decides the card, sitting on a
    `kalshi_ticker` duplicate while the props sat on the real event.

    The worked example is the one that opened the queue. `26AUG30VALMON`:

        KXATPSETWINNER/GTOTAL/GSPREAD/EXACTMATCH-26AUG30VALMON
                                    -> 15293804  (odds_api, 2026-09-01 23:04Z,
                                                  completed 1-3 — the real row)
        KXATPMATCH-26AUG30VALMON    -> 15300759  (kalshi_ticker, 2026-08-30
                                                  00:00Z midnight stand-in,
                                                  still "scheduled")

    ESPN had the match final at 2026-09-01 23:05Z. A user searching "Monfils"
    got the GHOST first — "Vallejo v Monfils, scheduled" — above the real,
    correctly-settled row. Widening this read to resolved-and-linked markets
    converges that winner market onto 15293804 and the ghost stops holding any
    reason to be rendered.

    Only `event_id` moves. `is_winner`, `calibration_probability` and every
    `futures_outcomes` column are untouched (gotcha #21): the settlements were
    always right, only the link was wrong. `commence_time` is deliberately NOT
    rewritten either — unlike #944's relink these markets keep Kalshi's own
    close time, which the rest of the pipeline already reads as such (gotcha
    #14).
    """
    from app.models.models import FuturesMarket, Event
    from app.utils.prediction_market_matching import (
        kalshi_game_segment_key, kalshi_segment_competition,
    )

    stats = {
        "candidates": 0, "segments": 0, "adopted": 0,
        "converged": 0, "ambiguous": 0, "ambiguous_idless": 0, "no_anchor": 0,
        "ambiguous_competition": 0,
        "truncated": False,
    }
    try:
        window_floor = (
            datetime.now(timezone.utc)
            - timedelta(days=KALSHI_SEGMENT_WINDOW_DAYS)
        )
        rows = (
            await session.execute(
                select(
                    FuturesMarket.id,
                    FuturesMarket.external_id,
                    FuturesMarket.event_id,
                )
                .where(
                    FuturesMarket.source == "kalshi",
                    # Q048: a STRICT SUPERSET of the old `status == "open"`
                    # population, so nothing that reconciles today stops
                    # reconciling. The second arm is what closes the blind
                    # spot: a market that has already resolved is still the
                    # provider's own evidence about which event its segment
                    # belongs to, and settlement columns are never touched
                    # here (only `event_id`/`sport_id` move), so reading a
                    # resolved row costs nothing that gotcha #21 protects.
                    #
                    # `event_id IS NOT NULL` on that arm is deliberate and is
                    # the difference between a fix and a sprawl. A resolved
                    # market that is ALREADY LINKED is the only kind that can
                    # reveal a WRONG link, which is this pass's job; a resolved
                    # market with no event at all is an ADOPT candidate, and
                    # measured on production 2026-09-02 admitting those would
                    # have attached 176 historical props to events in one pass
                    # — a different, larger question with its own blast radius
                    # (event pages, calibration grouping), parked rather than
                    # smuggled in here. Candidate-event sets are identical
                    # either way, because an unlinked row contributes no
                    # candidate, so this narrowing cannot change a single
                    # CONVERGE decision.
                    or_(
                        FuturesMarket.status == "open",
                        and_(
                            FuturesMarket.created_at >= window_floor,
                            FuturesMarket.event_id.isnot(None),
                        ),
                    ),
                    # #6720: a deliberately GENEROUS pre-filter whose only job
                    # is to bound the read. `kalshi_game_segment_key` is the
                    # single decider and refuses anything outside its measured
                    # sport set, so over-reach here costs read volume and can
                    # never cause a move; under-reach would silently drop a
                    # population, which is why these are coarse family prefixes
                    # rather than the exact series names. A series-exact list
                    # would have missed the stranded rows outright:
                    # `get_sport_key_from_ticker` resolves KXBUNDESLIGASCORE
                    # and KXMLBERA through a PREFIX FALLBACK, so they carry a
                    # sport key without appearing in the ticker map at all.
                    or_(*[
                        func.lower(FuturesMarket.external_id).like(p)
                        for p in _KALSHI_SEGMENT_TICKER_PREFIXES
                    ]),
                )
                .order_by(FuturesMarket.id)
                .limit(MAX_KALSHI_SEGMENT_ROWS)
            )
        ).all()
        stats["candidates"] = len(rows)

        # A TRUNCATED READ IS NOT A SMALLER JOB — it is a different, wrong one.
        # The cap slices by `id`, which cuts across segments: a segment whose
        # schedule-derived member fell off the end reads as all-ticker-derived,
        # and `_choose_segment_event` will then hand an `event_id IS NULL`
        # sibling to the GHOST via the `single` branch. That is an actively
        # wrong move, not a missed one, so refuse the pass and say so loudly
        # rather than reconcile half a picture (gotcha #53 — and no silent
        # caps).
        if len(rows) >= MAX_KALSHI_SEGMENT_ROWS:
            stats["truncated"] = True
            logger.error(
                "Kalshi match-segment reconcile REFUSED: read hit the %d-row "
                "cap, so segment membership is unknowable and a partial view "
                "could adopt markets onto a ticker-derived duplicate. No "
                "markets moved. Raise MAX_KALSHI_SEGMENT_ROWS or shorten "
                "KALSHI_SEGMENT_WINDOW_DAYS (currently %d days).",
                MAX_KALSHI_SEGMENT_ROWS, KALSHI_SEGMENT_WINDOW_DAYS,
            )
            return stats

        # ONE definition of "same match" — the pure helper, in Python. Writing
        # the segment split a second time in SQL is how the two drift.
        segments: dict[str, list] = {}
        for row in rows:
            key = kalshi_game_segment_key(row.external_id)
            if key:
                segments.setdefault(key, []).append(row)
        stats["segments"] = len(segments)
        if not segments:
            return stats

        # Provenance for every candidate event, in one bounded read.
        candidate_event_ids = {
            int(r.event_id)
            for members in segments.values() for r in members if r.event_id
        }
        provenance: dict[int, str] = {}
        sport_ids: dict[int, int] = {}
        # #6720: which candidates dereference to a provider's own schedule.
        # This is the evidence `_choose_segment_event` now decides on.
        anchored: dict[int, bool] = {}
        if candidate_event_ids:
            for eid, src, sport_id, espn_id, external_id in (
                await session.execute(
                    select(
                        Event.id, Event.commence_time_source, Event.sport_id,
                        Event.espn_id, Event.external_id,
                    )
                    .where(Event.id.in_(candidate_event_ids))
                )
            ).all():
                provenance[int(eid)] = src
                anchored[int(eid)] = bool(espn_id or external_id)
                if sport_id:
                    sport_ids[int(eid)] = int(sport_id)

        moves: dict[int, list[int]] = {}
        # (from_event_id, to_event_id, market_row) for the CONVERGE half only —
        # the moves that take a price off an event (LINKLOSS-02).
        receipted_moves: list[tuple[Optional[int], int, dict]] = []
        for members in segments.values():
            # #6720 q2 — THE OTHER HALF OF THE PREFIX SCOPE.
            #
            # `kalshi_game_segment_key` scopes by the sport PREFIX so that a
            # cup's `*GAME` leg (mapped to the competition) and its `*BTTS` leg
            # (mapped to bare `soccer` on purpose — #3446) land in one segment
            # instead of two. What that gives up is the competition, and this is
            # where it is taken back: two DIFFERENT competitions sharing a date
            # and a six-character team code are two fixtures, not one, and
            # merging them would move a market onto the wrong game.
            #
            # A `None` is not a disagreement. It is a leg whose map entry is the
            # bare prefix, which knows nothing about the competition and so
            # contradicts nothing; only two NAMED competitions refuse. Measured
            # on production 2026-09-17 over 2,111 game ids in scope: 34 carried
            # more than one sport key, 34 of 34 were one competition plus
            # prefix-only legs, and this guard fired ZERO times. It is a
            # correctness bound on a widening, not a live filter — and the
            # counter is what will say if that ever stops being true.
            competitions = {
                c for c in (kalshi_segment_competition(r.external_id)
                            for r in members)
                if c
            }
            if len(competitions) > 1:
                # Its OWN reason, never folded into `ambiguous`: that counter
                # means "several anchored candidates and no tiebreak", and this
                # means "the members are not the same game at all". Two causes
                # behind one reason string is how a widening's cost goes
                # unnoticed.
                stats["ambiguous_competition"] += 1
                logger.warning(
                    "Kalshi game-segment reconcile REFUSED a segment: members "
                    "name %d competitions (%s) — one game id, two fixtures. "
                    "No markets moved.",
                    len(competitions), sorted(competitions),
                )
                continue
            target, reason = _choose_segment_event(
                [r.event_id for r in members], provenance, anchored,
            )
            if target is None:
                # Every refusal is counted under its OWN reason. Folding
                # `ambiguous_idless` into `no_anchor` would hide the #6720
                # population — segments where both twins are id-less — inside a
                # counter that means "no candidate event at all".
                stats[reason if reason in stats else "no_anchor"] += 1
                continue
            for row in members:
                if row.event_id == target:
                    continue
                moves.setdefault(target, []).append(row.id)
                if row.event_id is not None:
                    # A CONVERGE takes the market off an event it was on, so
                    # that event's card loses this source's price. An ADOPT
                    # takes it off nothing and is the forward path's to
                    # explain (LINKLOSS-02).
                    receipted_moves.append((row.event_id, target, {
                        "id": row.id, "source": "kalshi",
                        "external_id": row.external_id, "name": None,
                    }))
                stats["adopted" if row.event_id is None else "converged"] += 1

        for target, market_ids in moves.items():
            # `sport_id` rides the link, exactly as `_set_market_sport_fields`
            # does on a fresh one: a market pointing at event X while tagged
            # with the twin's sport row is the same split-brain one column down.
            #
            # `updated_at` is deliberately NOT stamped, and the omission is the
            # considered answer rather than an oversight — see #2024 and
            # `tests/test_futures_stamp_semantics.py`, which reds on any new
            # writer of it. That column's LIVE consumers read it as "the poller
            # ran" (`routes/playoffs.py` DROPS an outcome from the playoff grid
            # on a stale stamp) and, in one place, as "this price is fresh". A
            # link move is neither: no price was observed and no poll happened,
            # so stamping it would forge a poll under a column the repo has
            # already declared ambiguous. Nothing needs it either — this
            # reconciliation is verified by `event_id`, not by a timestamp.
            values = {"event_id": target}
            if target in sport_ids:
                values["sport_id"] = sport_ids[target]
            await session.execute(
                update(FuturesMarket)
                .where(FuturesMarket.id.in_(market_ids))
                .values(**values)
            )
        if moves:
            await session.commit()
            await _receipt_bulk_moves(
                receipted_moves,
                phase=_receipts.PHASE_SEGMENT_RECONCILE,
                label="reconcile_kalshi_match_segments",
            )
            logger.info(
                "Kalshi game-segment reconcile (Q435/#6720): %d adopted, %d "
                "converged across %d segments (%d ambiguous, %d both-id-less, "
                "%d without an anchor, %d spanning two competitions)",
                stats["adopted"], stats["converged"], stats["segments"],
                stats["ambiguous"], stats["ambiguous_idless"],
                stats["no_anchor"], stats["ambiguous_competition"],
            )
        return stats
    except Exception as e:
        logger.error("Kalshi match-segment reconcile error: %s", e)
        # Same posture as #944's relink: an aborted transaction must not poison
        # the shared session for the caller's next phase.
        try:
            await session.rollback()
        except Exception:
            pass
        return stats


# --- Phase 1.5 scan rotation (#2325) ---------------------------------------
# The revalidation scan is capped, and the eligible population is many times
# the cap. Spending the whole cap on ``updated_at`` newest-first starves the
# oldest tail permanently — and starves precisely the rows this phase exists
# to catch. A Kalshi market that settles keeps ``status='open'`` in our DB
# (gotcha #33) so it stays eligible, but polling no longer touches it, so its
# ``updated_at`` freezes and it sinks below the cut forever. That is how
# `KXNCAAFGAME-26AUG29MORGNCAT` sat bound to the wrong event since 2026-08-19:
# it ranked 4,796th in a scan that reads 1,000.
#
# So the cap is split. A fresh slice keeps the old newest-first behaviour, so
# a link written moments ago is still revalidated on the very next beat. The
# rest rotates: each beat takes one ``id``-modulus shard, sized so a shard
# fits its slice, least-recently-updated first. Every eligible row is reached
# within ``shards`` beats instead of never.
_PHASE15_SCAN_LIMIT = 1000
_PHASE15_FRESH_SLICE = 250
_PHASE15_ROTATION_SLICE = _PHASE15_SCAN_LIMIT - _PHASE15_FRESH_SLICE
_PHASE15_BEAT_SECONDS = 900  # match_prediction_markets runs every 15 minutes


def _phase15_shard_plan(
    total: int, now: datetime, limit: int = _PHASE15_ROTATION_SLICE,
) -> tuple[int, int]:
    """Return ``(shards, shard_index)`` for this beat's slice of the rotation.

    Pure, and clock-free: the index comes from the ``now`` the task was handed,
    never from a live clock read, so a test pins it by passing a fixed datetime
    rather than by branching on the wall clock (gotcha #44).
    """
    if limit <= 0:
        raise ValueError("phase 1.5 rotation slice must be positive")
    shards = max(1, -(-max(total, 0) // limit))  # ceil division
    shard_index = int(now.timestamp() // _PHASE15_BEAT_SECONDS) % shards
    return shards, shard_index


def _phase15_eligible_where():
    """The one definition of "linked market Phase 1.5 may revalidate".

    Shared by the count and both scans on purpose: if the count ran over a
    different population than the scans, the shard sizing would silently be
    wrong and the tail would starve again under a new name.
    """
    from app.models.models import FuturesMarket

    return (
        FuturesMarket.source.in_(["kalshi", "polymarket"]),
        FuturesMarket.event_id.isnot(None),
        FuturesMarket.status == "open",
    )


def _market_sport_prefix(market) -> Optional[str]:
    """The sport family a market claims: ticker, then Polymarket slug, then LLM tag.

    Ticker beats the stored tag on purpose: the tag is what the LLM guessed at
    ingest and it is wrong on exactly the rows this matters for (#3478 measured
    419 of 1,066 cup rows tagged something other than soccer). A Polymarket
    market has no ticker, so its game slug's league code stands in (#9434:
    every Arizona Cardinals NFL game is tagged ``baseball``).
    """
    market_sport = (
        get_sport_prefix_from_ticker(market.external_id)
        if market.external_id else None
    )
    if not market_sport:
        market_sport = venue_named_sport_family(
            getattr(market, "market_metadata", None)
        )
    if not market_sport and market.llm_sport_category:
        market_sport = _SPORT_CATEGORY_TO_KEY_PREFIX.get(market.llm_sport_category)
    return market_sport


def _market_is_wbb(market, sport_prefix: Optional[str] = None) -> bool:
    """True when the market belongs to women's college basketball (#13142)."""
    prefix = sport_prefix if sport_prefix is not None else _market_sport_prefix(market)
    if prefix == "basketball_wncaab":
        return True
    meta = getattr(market, "market_metadata", None)
    slug = meta.get(POLYMARKET_EVENT_SLUG_KEY) if isinstance(meta, dict) else None
    if polymarket_league_code(slug) == "cwbb":
        return True
    name = (getattr(market, "name", None) or "").lower()
    if "(w)" in name or "women's" in name or "wncaab" in name:
        return True
    return str(getattr(market, "llm_sport_category", "") or "").lower() == "basketball_wncaab"


def _sport_family(sport_key: Optional[str]) -> Optional[str]:
    """`soccer_uefa_europa_conference_league` -> `soccer`. The part before `_`."""
    if not sport_key:
        return None
    return sport_key.split("_", 1)[0]


#: #8587: sports whose `<family>_other` bucket is accepted even on the strict
#: forward path — a match between two named people, where the both-sides name
#: gate already carries the identity. See `_is_cross_sport_link`.
_FORWARD_PATH_UNCLASSIFIED_BUCKET_FAMILIES = frozenset({"tennis"})


def _is_cross_sport_link(
    market_sport: Optional[str],
    event_sport_key: Optional[str],
    *,
    allow_unclassified_bucket: bool = True,
) -> bool:
    """Does a market of ``market_sport`` sit on an event of a DIFFERENT sport?

    ``allow_unclassified_bucket`` selects which of two questions is being asked,
    and the default answers the one this function is named for.

    * ``True`` (revalidation, and the resolved-row sweep): "is this link WRONG
      enough to break?" A precise cup key on `soccer_other` is not — it is the
      right game in the unclassified bucket, so breaking it destroys a correct
      pairing.
    * ``False`` (the forward path): "is this candidate RIGHT enough to create a
      new link?" Here strictness is free, because declining costs nothing that
      a later pass cannot redo. It also matters: on the golden set the
      wrong-sport reject is doing real work that nothing else does — an
      `KXNCAAFGAME-26AUG27…` ticker against `americanfootball_other` events two
      days off its date is refused on sport, and four adjudicated `no-event`
      pairs start linking if that reject is relaxed. Not making, not breaking.

    ONE definition, two callers — the Phase 1.5 loop that acts on it and the
    resolved-row sweep that selects candidates for that loop. If the selector
    used a different rule than the actor, the sweep would hand the loop rows it
    then declines, and the counters would report a sweep that fixed nothing.

    THE `_other` CARVE-OUT, and why it is not a loosening. Despite its name
    ``get_sport_prefix_from_ticker`` returns a FULL key, so the historical test
    here — ``not event_sport_key.startswith(market_sport)`` — asks "is the event
    the same LEAGUE", not "the same sport". That was harmless while cup tickers
    mapped to nothing (a `None` sport can never mismatch), and #3478 made it
    harmful the moment it armed them: `soccer_other`.startswith(
    `soccer_uefa_europa_conference_league`) is False, so every CORRECT cup row
    sitting in the `soccer_other` bucket would newly read as a cross-sport
    mislink and be relinked or detached. Production has 4 resolved and 1 OPEN
    such row today.

    `<family>_other` is the unclassified bucket, not a claim about the league:
    an event filed `soccer_other` is "a soccer match we did not classify", which
    is #3605's qualifying-round gap, not a contradiction of a UECL ticker. So a
    precise key against its own family's `_other` is NOT a mismatch. Two
    DIFFERENT precise keys still are — `americanfootball_nfl` on
    `americanfootball_ncaaf` stays a mislink, which is the detection this arm
    was added for.

    #8587: TENNIS TAKES THE BUCKET ON THE FORWARD PATH TOO. The golden-set
    reason for strictness is a TEAM sport's: "Boston" and "Utah Tech" name a
    club in several leagues, so an `americanfootball_other` row two days off an
    NCAAF ticker may well be a different game. A tennis match names two PEOPLE,
    and the name gate above this call has already required both. Polymarket's
    tennis rows have no ticker and are all minted `tennis_other`, so every
    Kalshi `KXATPMATCH`/`KXWTAMATCH` market that met one refused it here and
    minted a surname-only second row beside it: 98 of the 125 Kalshi-later
    tennis twins of the 14 days to 2026-09-25 carry exactly this verdict on
    their mint receipt (Medvedev v Royer, 15318222 beside 15318217). Only the
    bucket is accepted — `tennis_atp` on `tennis_wta` is still a mismatch.
    """
    if not market_sport or not event_sport_key:
        return False
    # KXUCLGAME inherits the futures ticker's spelling for the men's main draw.
    # Match the event's exact league key so women's and qualifying games still
    # need their own competition evidence (#15125).
    if (
        market_sport == "soccer_uefa_champions_league"
        and event_sport_key == "soccer_uefa_champs_league"
    ):
        return False
    if event_sport_key.startswith(market_sport):
        return False  # same key, or the market names only the family
    family = _sport_family(market_sport)
    if (
        allow_unclassified_bucket
        or family in _FORWARD_PATH_UNCLASSIFIED_BUCKET_FAMILIES
    ) and event_sport_key == f"{family}_other":
        return False  # the unclassified bucket of our OWN sport (#3605)
    return True


def _tennis_link_players_agree(
    event_sport_key: Optional[str],
    team_a: Optional[str],
    team_b: Optional[str],
    home: Optional[str],
    away: Optional[str],
) -> bool:
    """Do a market's two players name a tennis row's two players? Pure. #9472.

    Phase 1.5's name test is ``_fuzzy_team_match``, whose containment floor is 4
    characters and whose acronym arm refuses a bare 3-letter surname on purpose
    ("Gea" must not reach "Arthur Gea" in a TEAM-shaped comparison). A tennis
    row stored by surname alone (`Van de Zandschulp v Cui`, Kalshi's shape, or
    Polymarket's own `Kakenova vs. Pan` lines against `Albina Kakenova v Jiayue
    Pan`) therefore read as "mislinked" whenever one player's surname was <=3
    letters: 50+ correct links broken in the 4 days to 2026-09-28, each re-joined
    by the group path and broken again, or moved with the whole group onto a new
    row (Lys v Sun, Gao v Udvardy, Cerundolo v Bu).

    ``tennis_twin_pairs.players_agree`` is the tennis comparator: surname equal
    and whole, initials compatible, doubles only against doubles. BOTH players
    must agree, straight or swapped. This only ever KEEPS a link; the forward
    path and every other sport are untouched.
    """
    if not (event_sport_key or "").startswith("tennis"):
        return False
    from app.utils.tennis_twin_pairs import players_agree  # refuses an empty name

    straight = players_agree(team_a, home) and players_agree(team_b, away)
    swapped = players_agree(team_a, away) and players_agree(team_b, home)
    return straight or swapped


def _tennis_raw_name_players_agree(
    event_sport_key: Optional[str],
    market_name: Optional[str],
    home: Optional[str],
    away: Optional[str],
) -> bool:
    """:func:`_tennis_link_players_agree` over a RAW market name. Pure. #9472.

    Phase 1.5's re-date link check asks ``_fuzzy_team_match`` of the raw name, so
    a row stored by a <=3-letter surname (`Tomic v Sun`, `Kozlov v Kim`) refused
    every Polymarket leg as ``teams_absent`` and kept its Kalshi close-time start:
    3 of 260 Challenger rows read LIVE hours early on 2026-09-29 (15320530 Tomic v
    Sun, live since 03:00Z against a venue start of 07:35Z).

    The raw name needs splitting first, and the prefix is the hard part: the
    grammar returns ``None`` for "Jingshan: Bernard Tomic vs Fajing Sun" (it knows
    "China Open:", not every Challenger town). ``bare_matchup_sides`` reads the
    moneyline's one "Tournament: " prefix; ``extract_matchup`` reads the
    surname-only prop lines ("Tomic vs. Sun: Match O/U 22.5"). Anything neither
    can split stays refused.
    """
    if not (event_sport_key or "").startswith("tennis"):
        return False
    from app.utils.matchup_sides import bare_matchup_sides

    sides = bare_matchup_sides(market_name)
    if sides is None:
        matchup = extract_matchup(market_name or "")
        if matchup is None:
            return False
        sides = (matchup.team_a, matchup.team_b)
    return _tennis_link_players_agree(event_sport_key, sides[0], sides[1], home, away)


# --- Resolved-row cross-sport sweep (#3478 / CERT-2102) ---------------------
# Phase 1.5 revalidates linked markets, but only `status='open'` ones — see
# `_phase15_eligible_where`. That is right for the common case and it leaves a
# hole with no other floor under it: a market that RESOLVES while linked to the
# wrong sport can never be re-examined by anything. Phase 1.5 excludes it for
# being resolved, and the historical backfill only ever selects UNLINKED rows,
# so a wrong link that survives to resolution is permanent.
#
# Arming a new ticker prefix is exactly when that hole bites, because the rows
# the new key would have matched correctly are already linked — wrongly — and
# already resolved. #3478 armed eight cup prefixes and left 15 such rows on
# production: 12 `KXUECLGAME` + 1 `KXUELGAME` on `baseball_other` events and 3
# `KXUECLGAME` on `americanfootball_other`, every one of them resolved. A
# European Conference League tie rendering on a completed baseball game is the
# user-visible half.
#
# The sweep is deliberately narrow on three axes rather than one:
#   * only prefixes with a known league key (`_SOCCER_CUP_GAME_TICKER_TO_SPORT_KEY`),
#     so it cannot wander into the rest of the resolved corpus;
#   * only rows `_is_cross_sport_link` already calls wrong, filtered BEFORE the
#     loop sees them. This is the load-bearing one. Phase 1.5's body treats a
#     `completed` event as reason enough to relink, and a resolved market's
#     event is almost always completed — so handing it the unfiltered resolved
#     population would put every correct link in the relink path. Only genuine
#     mismatches are handed over, so "completed" never gets a vote here;
#   * capped per beat, oldest-first, so it can neither starve the pass it shares
#     a budget with nor permanently strand a tail (gotcha #41).
_RESOLVED_CROSS_SPORT_SCAN_LIMIT = 200

# The budget floor the resolved-row sweep needs before it is worth running its
# own selector. Sized from the two numbers around it, not picked: the scan costs
# 9-15s (it is a heap scan of ~132k rows — see the comment at its call site),
# and the revalidation loop stops at 60s, so 150s leaves ~75s of processing
# after the scan. That is ample for a slice whose *candidates* are a handful
# even when its *scan* is capped at 200. Below this floor the pass spends its
# last seconds on the fresh slice instead, which is the better trade.
_PHASE15_RESOLVED_SWEEP_FLOOR = 150


def _resolved_cross_sport_candidate_query(limit: int = _RESOLVED_CROSS_SPORT_SCAN_LIMIT):
    """Resolved, linked cup-moneyline rows — the population Phase 1.5 cannot see.

    Returns ``(FuturesMarket, Event, sport_key)``; the sport key rides along from
    the join so the caller can apply `_is_cross_sport_link` without a per-row
    lookup (gotcha: a COUNT/SELECT in a loop re-scans).
    """
    from app.models.models import FuturesMarket, Event, Sport
    from app.utils.sport_keys import _SOCCER_CUP_GAME_TICKER_TO_SPORT_KEY

    return (
        select(FuturesMarket, Event, Sport.key)
        .join(Event, FuturesMarket.event_id == Event.id)
        .join(Sport, Event.sport_id == Sport.id)
        .where(
            FuturesMarket.source == "kalshi",
            FuturesMarket.event_id.isnot(None),
            FuturesMarket.status != "open",
            # `ilike` per prefix rather than `split_part(...) IN (...)`: the
            # latter is Postgres-only, and a selector no test can execute on the
            # suite's engine is a selector nothing guards.
            or_(*[
                FuturesMarket.external_id.ilike(f"{prefix}-%")
                for prefix in sorted(_SOCCER_CUP_GAME_TICKER_TO_SPORT_KEY)
            ]),
        )
        .order_by(FuturesMarket.updated_at.asc())
        .limit(limit)
    )


def _phase15_priority_order():
    """Retired events first, then finished ones, then auto-created, then the rest.

    #7904: a link to a RETIRED row (``merged``/``voided``) leads, ahead of the
    finished events, because no page can render it at all — every beat it waits
    is a real game showing one source fewer than the venue priced. The class is
    small (145 open markets on production 2026-09-24, 116 of them on games not
    yet played) against the finished class, which outnumbers the whole scan cap
    ~6x — so behind it these rows would reach the fresh slice never, and the
    rotation only once every ~5 hours. Leading costs the finished class at most
    those 145 slots of a 1,000-row queue.
    """
    from app.models.models import Event

    return case(
        (Event.status.in_(sorted(RETIRED_STATUSES)), 0),
        (Event.status.in_(["completed", "closed"]), 1),
        (Event.external_id.is_(None), 2),
        else_=3,
    )


def _phase15_eligible_count_query():
    from app.models.models import FuturesMarket, Event

    return (
        select(func.count())
        .select_from(FuturesMarket)
        .join(Event, FuturesMarket.event_id == Event.id)
        .where(*_phase15_eligible_where())
    )


def _phase15_fresh_query(limit: int = _PHASE15_FRESH_SLICE):
    """The most recently touched links — the fast guard on new mislinks."""
    from app.models.models import FuturesMarket, Event

    return (
        select(FuturesMarket, Event)
        .join(Event, FuturesMarket.event_id == Event.id)
        .where(*_phase15_eligible_where())
        .order_by(_phase15_priority_order(), FuturesMarket.updated_at.desc())
        .limit(limit)
    )


def _phase15_rotation_query(
    shards: int, shard_index: int, limit: int = _PHASE15_ROTATION_SLICE,
):
    """One shard of the rotating sweep, least-recently-updated first.

    Oldest-first is the point: if the loop's time budget truncates this slice,
    it must truncate the rows that were checked most recently, never the tail
    that has not been checked at all.
    """
    from app.models.models import FuturesMarket, Event

    query = (
        select(FuturesMarket, Event)
        .join(Event, FuturesMarket.event_id == Event.id)
        .where(*_phase15_eligible_where())
    )
    if shards > 1:
        query = query.where(FuturesMarket.id % shards == shard_index)
    return query.order_by(
        _phase15_priority_order(), FuturesMarket.updated_at.asc()
    ).limit(limit)


#: #8547 (reach) — the venue-instant arm's own slice of the queue.
#:
#: The arm shipped (#8560 Polymarket, #8614 Kalshi) and never reached its
#: specimens, because neither slice above can hold a busy game's link. Measured
#: on production 2026-09-25 17:40Z, 19,748 eligible rows in 27 shards:
#:
#:   * the fresh slice is 250 rows and ``_phase15_priority_order`` fills it from
#:     rank 2 (links to rows with no ``external_id``: 11,517 of them) before a
#:     single anchored scheduled game (rank 3, 8,186) is considered — so a live
#:     game's link is in the fresh slice never;
#:   * the rotation is rank-then-oldest-``updated_at`` first and capped at 750,
#:     and a Polymarket game market is re-polled every few minutes, so it sorts
#:     LAST in its shard. Gamma 1053347's row (61665049, venue 23:05Z = game 2,
#:     linked to game 1 at 20:05Z) sat at position 775 of 775 in shard 19 —
#:     cut every beat, and moving to the back again with every poll. The Kalshi
#:     specimen (``KXMLBGAME-26SEP251905BALNYY``) sat at 627 of 732, ~1,080th in
#:     a queue the loop's budget has been measured not to finish.
#:
#: So the arm selects its own rows: every near-term link whose venue instant
#: :func:`_venue_instant_disowns_link` — the arm's entry predicate, called
#: verbatim, not a SQL restatement of it — says names another game, on a
#: covered-league row. The probe reads six narrow columns (``->>`` one key, never
#: the whole metadata blob) over ~16,000 rows in ~0.4s (EXPLAIN ANALYZE,
#: production); the rows it claimed were five — the three 1053347 rows, the
#: Kalshi specimen and one other MLB ticker. The window bounds the probe, not the
#: arm: a link to a game three days out enters it three days before first pitch,
#: and one that started up to six hours ago (live, not yet final) still gets
#: moved.
_PHASE15_VENUE_INSTANT_SLICE = 50
_PHASE15_VENUE_INSTANT_LOOKBACK = timedelta(hours=6)
_PHASE15_VENUE_INSTANT_LOOKAHEAD = timedelta(days=3)


def _phase15_venue_instant_probe_query(now: datetime):
    """``(id, source, external_id, venue_game_start, commence_time, sport_key)``
    of every eligible link to an unfinished, unretired row starting inside the
    window."""
    from app.models.models import FuturesMarket, Event, Sport

    return (
        select(
            FuturesMarket.id,
            FuturesMarket.source,
            FuturesMarket.external_id,
            FuturesMarket.market_metadata["venue_game_start"].astext,
            Event.commence_time,
            Sport.key,
        )
        .join(Event, FuturesMarket.event_id == Event.id)
        .join(Sport, Event.sport_id == Sport.id)
        .where(
            *_phase15_eligible_where(),
            Event.status.notin_(sorted(RETIRED_STATUSES | {"completed", "closed"})),
            Event.commence_time >= now - _PHASE15_VENUE_INSTANT_LOOKBACK,
            Event.commence_time <= now + _PHASE15_VENUE_INSTANT_LOOKAHEAD,
        )
    )


def _phase15_venue_instant_candidate_ids(
    probe_rows, limit: int = _PHASE15_VENUE_INSTANT_SLICE,
) -> list[int]:
    """The probe rows the arm's entry predicate claims, soonest game first.

    Pure. Each row is dressed as just enough of a market and an event for
    :func:`_venue_instant_disowns_link` — the same call the loop makes — so the
    slice can never disagree with the arm about which links it would examine.

    Only links on a covered-league row. The arm moves a market only onto a row
    of the covered league its finder names, and it only runs when the market's
    teams already match the row it is on, so a link on an uncovered row can
    enter the arm but never leave it: on production 2026-09-25 the predicate
    claimed 439 near-term links, 434 of them on ``soccer_other``, ``esports`` and
    tennis rows, which sorted soonest-first would take the slice ahead of the
    doubleheader. The five on covered rows were the four #8547 specimens and one
    other MLB ticker.
    """
    claimed = []
    for market_id, source, external_id, venue_start, commence, sport_key in probe_rows:
        if not _sport_key_is_odds_api_covered(sport_key):
            continue
        market = SimpleNamespace(
            source=source,
            external_id=external_id,
            market_metadata=(
                {"venue_game_start": venue_start} if venue_start else None
            ),
        )
        if _venue_instant_disowns_link(market, SimpleNamespace(commence_time=commence)):
            claimed.append((commence, market_id))
    claimed.sort(key=lambda pair: (pair[0], pair[1]))
    return [market_id for _commence, market_id in claimed[:limit]]


def _phase15_rows_by_id_query(market_ids):
    """``(FuturesMarket, Event)`` for the given linked market ids."""
    from app.models.models import FuturesMarket, Event

    return (
        select(FuturesMarket, Event)
        .join(Event, FuturesMarket.event_id == Event.id)
        .where(FuturesMarket.id.in_(list(market_ids)))
    )


#: #9827 rung 2 (CERT-3864) — the esports ticker re-date arm's own slice.
#:
#: The rows are the ones #9827's mint arm cannot reach: minted BEFORE it, from
#: Kalshi's expected expiration, and already linked, so no mint or link phase
#: ever sees them again (every one selects ``event_id IS NULL``). Neither the
#: fresh slice nor the rotation can be trusted to hold them before the match —
#: the #8547 measurement above is why — so the arm selects its own: every
#: near-term link of a Kalshi esports ticker on a ``scheduled`` row whose start
#: is still Kalshi's expiration, filtered by :func:`kalshi_esports_ticker_redate`
#: itself (called verbatim, never restated in SQL). About ninety events
#: (~two markets each) on 2026-09-30, and the class drains: a corrected row
#: leaves the probe's own ``commence_time_source`` band.
_PHASE15_ESPORTS_TICKER_SLICE = 200
_PHASE15_ESPORTS_TICKER_LOOKBACK = timedelta(hours=6)
_PHASE15_ESPORTS_TICKER_LOOKAHEAD = timedelta(days=4)


def _phase15_esports_ticker_probe_query(now: datetime):
    """``(market id, external_id, commence_time, commence_time_source, status)``
    of every eligible Kalshi esports link to a scheduled row still stamped with
    Kalshi's expiration, starting inside the window."""
    from app.models.models import FuturesMarket, Event

    return (
        select(
            FuturesMarket.id,
            FuturesMarket.external_id,
            Event.commence_time,
            Event.commence_time_source,
            Event.status,
        )
        .join(Event, FuturesMarket.event_id == Event.id)
        .where(
            *_phase15_eligible_where(),
            FuturesMarket.source == "kalshi",
            or_(*[
                FuturesMarket.external_id.ilike(f"{prefix}%")
                for prefix in _ESPORTS_TICKER_PREFIXES
            ]),
            Event.status == "scheduled",
            Event.commence_time_source.in_(sorted(KALSHI_OCCURRENCE_TIMED_SOURCES)),
            Event.commence_time >= now - _PHASE15_ESPORTS_TICKER_LOOKBACK,
            Event.commence_time <= now + _PHASE15_ESPORTS_TICKER_LOOKAHEAD,
        )
    )


def _phase15_esports_ticker_candidate_ids(
    probe_rows, limit: int = _PHASE15_ESPORTS_TICKER_SLICE,
) -> list[int]:
    """The probe rows :func:`kalshi_esports_ticker_redate` would re-date,
    soonest first. Pure, and asks the arm's own predicate, so the slice can
    never disagree with the arm about which links it examines."""
    claimed = []
    for market_id, external_id, commence, source, status in probe_rows:
        market = SimpleNamespace(source="kalshi", external_id=external_id)
        event = SimpleNamespace(
            commence_time=commence, commence_time_source=source, status=status,
        )
        if kalshi_esports_ticker_redate(market, event) is not None:
            claimed.append((_as_utc(commence), market_id))
    claimed.sort(key=lambda pair: (pair[0], pair[1]))
    return [market_id for _commence, market_id in claimed[:limit]]


#: How far an event's recorded start must sit from the venue's own fixture
#: instant before Phase 1.5 rewrites it. NOT a "close enough" tolerance — it is
#: the floor under a no-op write. Gamma reports whole minutes and the measured
#: defect is 11.0-17.8 HOURS, so anything inside a minute is one instant read
#: twice, and rewriting it would churn `commence_time` on every linked
#: Polymarket row every 15 minutes for nothing a reader could see.
_PM_VENUE_REDATE_MIN_DRIFT = timedelta(minutes=1)


def polymarket_redate_is_authorized(market, event) -> bool:
    """The two cheap, pure preconditions on a #6073 re-date. No DB, no clock.

    Split out of :func:`polymarket_venue_redate` so the caller can ask them
    BEFORE paying for :func:`polymarket_group_venue_start`'s query: a Polymarket
    row whose event was dated by ESPN can never be re-dated however the group is
    stamped, so reading the group for it is work with no possible outcome.
    """
    from app.services.event_registry import commence_time_write_authorized

    if getattr(market, "source", None) != "polymarket":
        return False
    if getattr(event, "commence_time", None) is None:
        return False
    authorized, _why = commence_time_write_authorized(
        getattr(event, "commence_time_source", None),
        POLYMARKET_VENUE_COMMENCE_SOURCE,
    )
    return bool(authorized)


async def polymarket_group_venue_start(session, market, cache=None):
    """The GAMMA EVENT's fixture instant, read across the whole group.

    THE STAMP IS ON THE PARENT, AND THE PARENT IS NEVER ITERATED HERE
    (lane1b/237, measured on production 07:30Z). ``_phase15_eligible_where``
    requires ``event_id IS NOT NULL``; a Polymarket group's PARENT row carries
    ``event_id IS NULL`` by construction — the children hold the link. Both of
    #6073's repairable specimens are stamped on the parent and on none of their
    children:

        polymarket:1019271 -> event 15312442   parent 09:00:00Z   6 children, 0 stamped
        polymarket:1020508 -> event 15312412   parent 13:00:00Z   1 child,   0 stamped

    So a rail reading only the iterated row's own metadata corrects neither, and
    corrects them only if and when Gamma happens to re-serve the group — while
    the STALE group is exactly the population #6073 is about (these two were last
    touched 05:16Z, before the ingest half released; 338 other children were
    stamped by the 07:15Z poll).

    The instant is a property of the Gamma EVENT, identical on every row of the
    group, so reading it group-wide is not a widening — it is reading the value
    where the venue actually put it.

    PARENT FIRST, own row second (#9338 follow-up, production 2026-09-28). The
    ingest rewrites the parent's stamp on EVERY pass over the Gamma event, but
    it skips a child whose price does not resolve (``prob is None or prob <= 0``
    in ``tasks.polymarket``), so an untraded leg keeps the stamp it was born
    with. When Gamma re-dates the match, the parent moves and those children do
    not — and an own-row-first read handed the redate the STALE instant, which
    equals the event's stale start, so nothing moved:

        polymarket:1088321  Cretu v Rocha  parent 09-29 09:00Z  child 62805358 09-28 09:00Z
                            event 15320016 09-28 09:00Z polymarket_venue, LIVE, no score

    Ten tennis rows read that way on 2026-09-28 10:4xZ, LIVE or about to be, for
    matches the venue had moved later. The parent can never be the staler of the
    two (it is written before the children, in the same pass, unconditionally),
    so it wins whenever it carries a stamp; the child's own stamp is the answer
    only for a group whose parent has none (a single-market event, or a parent
    ingested before #4965).

    ``cache`` is a caller-owned dict keyed by ``group_id``, so a six-child group
    costs one query per pass rather than six. A ``None`` answer is cached too:
    "this group has no fixture instant" is the common case and re-asking it per
    sibling is the same query with the same answer.
    """
    own = venue_game_start(market)
    group_id = getattr(market, "group_id", None)
    if not group_id or getattr(market, "source", None) != "polymarket":
        return own
    if cache is not None and group_id in cache:
        parent = cache[group_id]
        return parent if parent is not None else own

    from app.models.models import FuturesMarket as _FuturesMarket

    rows = (
        await session.execute(
            select(_FuturesMarket.market_metadata).where(
                _FuturesMarket.group_id == group_id,
                _FuturesMarket.group_type == "polymarket_event",
                _FuturesMarket.source == "polymarket",
            )
        )
    ).all()
    parent_start = None
    for (meta,) in rows:
        parent_start = _parse_venue_game_start(meta)
        if parent_start is not None:
            break
    if cache is not None:
        cache[group_id] = parent_start
    return parent_start if parent_start is not None else own


def polymarket_venue_redate(market, event, fixture=None) -> Optional[datetime]:
    """The corrected ``commence_time`` for an ALREADY-LINKED Polymarket row, or None.

    #6073 rung 2, and the half neither of the first two shas could reach.
    `a02aca00a` made the MINT read Gamma's fixture instant; lane1b's `f4a2830a5`
    put that instant on the child row the mint actually sees. Both are forward
    only. An event that was already minted from the LISTING stamp is corrected by
    nothing at all, because every mint/link phase selects
    ``FuturesMarket.event_id IS NULL`` — a linked market never re-enters the
    registry — and ``claim_is_same_record`` is False for Polymarket by definition,
    so even a re-offer could not revise the row.

    Phase 1.5 is the one rail that already reads this population:
    ``_phase15_eligible_where`` selects ``source IN (kalshi, polymarket) AND
    event_id IS NOT NULL AND status == 'open'`` every 15 minutes. So the
    correction belongs here rather than in a one-shot script over the four ids we
    happen to have named — the same beat then heals every row that joins the
    class later, including the ones Gamma re-times.

    **NECESSARY, NOT SUFFICIENT (CERT-2835).** Every condition below is about the
    DATE. None of them is about the PAIRING, and condition 3 must not be misread
    as covering it: ``commence_time_source == 'polymarket'`` says A Polymarket row
    wrote this start, never that THIS market did. The caller asks
    :func:`phase15_link_is_valid_for_redate` before writing this answer anywhere.

    Pure: no DB, no clock. Four conditions, all necessary:

    1. **A Polymarket row.** `venue_game_start` is stamped by `tasks.polymarket`
       and nobody else, and the source gate mirrors
       :func:`_check_polymarket_fixture_reason` one guard over.
    2. **The venue published a fixture instant.** None is the overwhelmingly
       common answer (a row not yet re-polled since lane1b's stamp shipped is
       indistinguishable here from one the venue gives no time for) and it means
       CHANGE NOTHING, exactly as it does for the linkage guard.
    3. **The event's start is attributable to Polymarket** — asked through
       :func:`commence_time_write_authorized`, the one authority door (#2018),
       never re-derived here. Its directional #6073 clause authorizes the fixture
       instant over the listing stamp and refuses the reverse; an event whose
       start came from The Odds API, ESPN, StatPal, or from a provenance we
       cannot attribute at all, is left alone. **This is the guard that keeps a
       Polymarket prop from re-timing a SCHEDULE-SOURCED game** — and only that;
       a Polymarket-sourced event mislinked to a different Polymarket market is
       the hole it does not cover, which is the caller's validation above.
    4. **They actually disagree** — see ``_PM_VENUE_REDATE_MIN_DRIFT``.

    Deliberately NOT bounded above by ``_PM_FIXTURE_MAX_DIFF_HOURS`` (3h). That
    constant refuses a LINK between a market and an event that are hours apart,
    on the reasoning that they must be different games. It cannot be reused as a
    ceiling here, and reusing it would have been the quiet way to ship nothing:
    the four production specimens are 11.0h, 12.8h, 12.8h and 17.8h out, so a 3h
    cap refuses precisely the population this exists for. The two numbers do not
    transfer because the LINK is not in question. Condition 3 has already
    established that Polymarket wrote this event's start, so market and event
    come from one Gamma event, and a large gap is evidence about the DATE — the
    thing being corrected — not about the pairing.

    That attribution is condition 3's job and NOT ``is_auto_created``'s, which
    reads ``external_id LIKE 'pm_%'`` and is MEASURED False on the specimens
    (event 15312442 carries ``external_id IS NULL``). Two different questions:
    that flag asks how the row was created, condition 3 asks who owns its start.
    """
    if not polymarket_redate_is_authorized(market, event):
        return None
    if fixture is None:
        fixture = venue_game_start(market)
    if fixture is None:
        return None
    current = event.commence_time

    current = current if current.tzinfo else current.replace(tzinfo=timezone.utc)
    if abs(fixture - current) < _PM_VENUE_REDATE_MIN_DRIFT:
        return None
    # #8722: over a start Kalshi stamped, the fixture may only move it EARLIER.
    # That start is the contract's expected expiration, which sits after the
    # match by construction, so a fixture LATER than it is not the correction
    # the registry authorized — it is a rescheduled or disputed fixture (three
    # Korea Open rows on 2026-09-25 read 20h later on the moneyline than on its
    # own O/U sibling), and that question is not this rail's to answer.
    if (
        getattr(event, "commence_time_source", None) in KALSHI_OCCURRENCE_TIMED_SOURCES
        and fixture >= current
    ):
        return None
    return fixture


def kalshi_esports_ticker_redate(market, event) -> Optional[datetime]:
    """The ticker's start for an ALREADY-LINKED Kalshi esports row, or None. #9827.

    CERT-3864's required repair (`9827-EXISTING-ESPORTS-ROW-RETIME`). #9827's
    mint arm dates a NEW esports row at its ticker's HHMM; the rows minted
    before it — ``/events/15321207`` and ~90 others on 2026-09-30 — keep
    Kalshi's ``occurrence_datetime``, the expected expiration, four hours after
    the start. Nothing re-dates them (a linked market never re-enters the
    registry), and #4965's ±3h fixture guard then refuses Polymarket's match
    winner on every one of them, so the page stays late AND Kalshi-only.

    Pure: no DB, no clock. Every condition is necessary:

    1. **A Kalshi esports-family ticker carrying a time of day** — the mint
       arm's own population (``_ESPORTS_TICKER_PREFIXES``, and
       :func:`ticker_start_utc`, the one Eastern→UTC conversion, which answers
       None for a date-only ticker).
    2. **The row's start is Kalshi's expiration** —
       ``KALSHI_OCCURRENCE_TIMED_SOURCES``. A schedule source, a Polymarket
       fixture, or a row this arm already corrected (``kalshi_ticker_time``) is
       left alone, so the arm writes each row at most once and never flaps.
    3. **The row is ``scheduled``** — nothing has been reported on it.
    4. **The move is EARLIER, by more than a minute and at most the esports
       window** (``_ESPORTS_EVENT_DATE_MAX_DIFF_HOURS``). The expiration sits
       after the match by construction (#8722's argument), so a ticker LATER
       than it is not this correction; and a gap wider than the window the link
       guard accepted is a question about the pairing, not the date.

    NECESSARY, NOT SUFFICIENT, exactly as :func:`polymarket_venue_redate`: the
    caller asks ``phase15_link_is_valid_for_redate`` and
    :func:`kalshi_esports_ticker_redate_is_unambiguous` before writing.
    """
    if getattr(market, "source", None) != "kalshi":
        return None
    external_id = getattr(market, "external_id", None)
    if not _kalshi_prefix(external_id).startswith(_ESPORTS_TICKER_PREFIXES):
        return None
    if getattr(event, "commence_time_source", None) not in KALSHI_OCCURRENCE_TIMED_SOURCES:
        return None
    if getattr(event, "status", None) != "scheduled":
        return None
    start = ticker_start_utc(extract_game_date_from_ticker(external_id))
    current = _as_utc(getattr(event, "commence_time", None))
    if start is None or not isinstance(current, datetime):
        return None
    drift = current - start
    if drift < _PM_VENUE_REDATE_MIN_DRIFT:
        return None
    if drift > timedelta(hours=_ESPORTS_EVENT_DATE_MAX_DIFF_HOURS):
        return None
    return start


async def kalshi_esports_ticker_redate_is_unambiguous(
    session, event, start,
) -> tuple[bool, str]:
    """Does every venue instant on ``event`` agree with ``start``? #9827.

    The ambiguity bound. One row, one match, one start: every Kalshi esports
    ticker linked to it must name the same instant (the game leg and its map
    legs share one token), and a linked Polymarket market's own fixture instant
    must not name another game (:data:`_PM_VENUE_NAMES_ANOTHER_GAME`). Either
    disagreement means two matches are sharing a row, and re-dating it would
    pick one of them — refused, never guessed. A market with no instant is no
    signal.
    """
    from app.models.models import FuturesMarket as _FuturesMarket

    siblings = (
        await session.execute(
            select(_FuturesMarket).where(
                _FuturesMarket.event_id == event.id,
                _FuturesMarket.source.in_(["kalshi", "polymarket"]),
                _FuturesMarket.status == "open",
            )
        )
    ).scalars().all()
    for sibling in siblings:
        if sibling.source == "kalshi":
            if not _kalshi_prefix(sibling.external_id).startswith(
                _ESPORTS_TICKER_PREFIXES
            ):
                continue
            other = ticker_start_utc(extract_game_date_from_ticker(sibling.external_id))
            if other is not None and other != start:
                return False, "tickers_disagree"
        else:
            fixture = venue_game_start(sibling)
            if fixture is not None and abs(fixture - start) >= _PM_VENUE_NAMES_ANOTHER_GAME:
                return False, "venue_disagrees"
    return True, "ok"


def _as_utc(value):
    """A datetime normalised to tz-aware UTC, or the value untouched."""
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


async def phase15_event_row_is_unmoved(session, event):
    """Does the DB still hold the event state this pass decided on?

    Returns ``(unmoved, observed)``. ``observed`` is the RAW row the database just
    served — not the ORM object's copy of it — because it is what the conditional
    UPDATE compares against, and only a value read in the storage layer's own form
    can be compared to one. (Concretely: this project's in-memory rows are
    normalised to tz-aware UTC; SQLite stores naive strings. A WHERE built from the
    ORM copy would never match there and the write would silently never happen.)

    CERT-2834's finding, carried over here before a grader has to find it twice.
    ``apply_authorized_commence_time`` reads ``status``, ``home_score``,
    ``away_score`` and ``completed_at`` OFF THE IN-MEMORY ROW, and on its
    artifact branch writes ``status='scheduled'`` + ``completed_at=None``. In
    this pass the ``(market, event)`` pairs are loaded in ONE batch before the
    loop and there is a single commit at the end, so the load-to-write window is
    the whole beat, not a statement pair: a row that acquires a real score
    mid-pass could be flushed back to ``scheduled``, un-settling a game that had
    just finished. ("Only dirty columns are written" saves the SCORES; it does
    not save the two columns this branch does dirty.)

    So the decision is re-asserted against committed state immediately before
    the write, by column select rather than ORM refresh — a column select
    bypasses the identity map and, under READ COMMITTED, sees a fresh snapshot,
    which is the whole point. A row that moved is LEFT ALONE and counted; Phase
    1.5 runs every 15 minutes and re-reads it with the new state, so the
    conservative answer costs one beat and never a wrong write.

    ``commence_time`` is in the tuple as well: if something else re-dated the
    event mid-pass, this beat's answer was computed against a start that no
    longer exists and must be recomputed rather than applied.

    **THIS CHECK IS NOT THE PROTECTION — IT IS THE PREMISE (CERT-2836).** A SELECT
    followed by a separate write is still a race, however small the gap: the
    grader committed a real 2-1 result between them and the stale write landed
    last. What protects the row is :func:`phase15_redate_compare_and_write`, which
    carries this exact ``observed`` tuple into the UPDATE's own WHERE clause so the
    database itself decides, in one statement, whether the row it is about to
    change is still the row that was reasoned about. This function's job is to
    establish that the DECISION is still valid and to hand over the tuple that
    makes the WRITE conditional.
    """
    from app.models.models import Event as _Event

    row = (
        await session.execute(
            select(
                _Event.status, _Event.home_score, _Event.away_score,
                _Event.completed_at, _Event.commence_time,
                _Event.commence_time_source,
                _Event.period, _Event.game_clock,
            ).where(_Event.id == event.id)
        )
    ).first()
    if row is None:
        return False, None
    unmoved = (
        row.status == event.status
        and row.home_score == event.home_score
        and row.away_score == event.away_score
        and _as_utc(row.completed_at) == _as_utc(event.completed_at)
        and _as_utc(row.commence_time) == _as_utc(event.commence_time)
        # CERT-2849's required repair, `6073-ATOMIC-PHASE15-REDATE-INCLUDES-
        # AUTHORITY-SOURCE`. The AUTHORITY column has to be in the premise for
        # the same reason its value is read at all: it is what decides whether
        # Polymarket may write here. A pass that authorized itself against
        # `polymarket` and then found `espn` in the row is reasoning about a row
        # that no longer exists, exactly as it would be for a changed score.
        and row.commence_time_source == event.commence_time_source
        # #6073 rung 2's status arm, and it is CERT-2849's lesson applied before
        # a grader has to teach it twice: `period` and `game_clock` are now READ
        # to decide whether the row may be un-started, so they belong in the
        # premise for exactly the reason the authority column does. A period
        # landing between the decision and the write means something has
        # reported on this game, and a pass that reasoned about a row with no
        # period is reasoning about a row that no longer exists.
        and row.period == event.period
        and row.game_clock == event.game_clock
    )
    return unmoved, row


def _unmoved_clause(column, value):
    """``column`` still holds ``value``, NULL-safely and with a typed bind.

    Two hazards, one per branch, and both are the kind that pass every test in
    this sandbox and kill the rail in production.

    NULL -> ``IS NULL``. ``= NULL`` is never true, and `completed_at`,
    `home_score` and `away_score` are NULL across the entire specimen population,
    so the ``=`` form would decline every row the repair exists for while its
    counters reported perfect success.

    A value -> ``IS NOT DISTINCT FROM`` with the bind anchored to the COLUMN, so
    SQLAlchemy types it from the column rather than from the Python value.

    An explicit ``CAST`` was tried here and REVERTED, and the reason is worth
    keeping: lane1b measured on the ingest side (#6073) that a bare
    ``IS NOT DISTINCT FROM $1`` in hand-written SQL gives Postgres nothing to infer
    from and asyncpg raises. But ``CAST(? AS DATETIME)`` on SQLite has NUMERIC
    affinity, silently converts the timestamp to 0, and the WHERE then matches
    nothing — the same dead-rail failure, moved to the other dialect and invisible
    in a suite that is green because nothing wrote. A column-anchored comparison
    gives Postgres the operator's own type context and leaves SQLite alone; the
    residual risk of a driver rejecting one anyway is answered by MAKING IT LOUD
    at the call site rather than by a cast that breaks the tests' dialect.
    """
    if value is None:
        return column.is_(None)
    return column.is_not_distinct_from(value)


#: Every column Phase 1.5's conditional re-date is allowed to persist. The
#: registry decides the VALUES (``authorized_commence_time_write``); this site
#: decides the COLUMNS, and it is a closed list rather than whatever the map
#: happens to hold, for two reasons that are the same reason twice.
#:
#: A conditional UPDATE built straight off a caller's mapping persists whatever
#: that mapping grows. This one bypasses ``_update_fields_by_priority`` by
#: design — that is the whole point of the extraction — so nothing else stands
#: between the registry's return value and the row; a column added there for a
#: different caller would arrive here silently and be written under a WHERE that
#: was never reasoned about for it.
#:
#: And the blend column is the case where that is not hypothetical.
#: ``test_blend_source_writer_scan_5311`` reads every ``update(Event).values()``
#: in ``app/`` and asks whether it can persist ``win_probability_sources``
#: without the stamper — a reading written around ``stamp_source_reading`` keeps
#: full weight in the hero average forever, silently (#1829). A ``**mapping``
#: splat of a PARAMETER is unanswerable to that scan by construction, and the
#: scan's own doctrine is that a shape it cannot read is a failure and never a
#: pass. Naming the columns here makes the answer structural: this statement can
#: write these four and nothing else, provably, from the statement alone.
PHASE15_REDATE_COLUMNS = (
    "commence_time",
    "commence_time_source",
    "status",
    "completed_at",
)


async def phase15_redate_compare_and_write(session, event, writes, observed) -> bool:
    """Write ``writes`` onto ``event`` ONLY IF the row is still ``observed``.

    CERT-2836's required repair. The read-then-write pair it replaces was honest
    about a stale DECISION and blind to a stale WRITE: between the freshness
    SELECT and the ORM flush there is a window, and the grader drove a real 2-1
    result through it — the flush landed last and persisted `scheduled`, the
    score, and the venue start together. Narrowing that window is not closing it.

    So the comparison moves INTO the statement. Every column the decision read
    (`status`, `home_score`, `away_score`, `completed_at`) plus `commence_time`
    itself is repeated in the WHERE, against the value the database served for it
    moments ago; the database then decides, atomically and under its own row lock,
    whether the row being changed is still the row that was reasoned about. A
    concurrent writer either commits first — and this statement matches zero rows
    and writes nothing — or commits after, onto a row whose state it can see.

    NULL-SAFE, NEVER ``=``: `completed_at`, `home_score` and `away_score` are NULL
    on the whole specimen population, and an `=` form declines every one of them
    while reporting perfect success — a rail that is dead in production and green
    in every test that does not count rows. See :func:`_unmoved_clause` for why a
    NULL compares as `IS NULL` and a value carries an explicit CAST.

    ``synchronize_session=False`` is deliberate: the ORM must not try to reconcile
    this statement's WHERE against its identity map. The caller applies the same
    values to the in-memory row with ``set_committed_value``, which updates it
    WITHOUT marking it dirty — so nothing re-writes these columns unconditionally
    at the pass's end commit, which would reintroduce exactly the defect this
    function exists to remove.

    THE COLUMNS ARE NAMED, THE VALUES ARE THE REGISTRY'S. See
    :data:`PHASE15_REDATE_COLUMNS` for why this statement does not splat the
    caller's mapping. A column outside that list raises here rather than being
    written: the wrapper turns it into a named, counted funnel entry, which is
    the loud end of the same argument — an unexpected column is a structural
    fault in the pair, not a bad row to skip.

    Returns True when the row was written, False when the race was lost.
    """
    from app.models.models import Event as _Event

    unexpected = sorted(set(writes) - set(PHASE15_REDATE_COLUMNS))
    if unexpected:
        raise ValueError(
            f"phase15 re-date refuses columns it was not written for: "
            f"{unexpected} (allowed: {list(PHASE15_REDATE_COLUMNS)}, #6073)"
        )

    statement = (
        update(_Event)
        .where(
            _Event.id == event.id,
            _unmoved_clause(_Event.status, observed.status),
            _unmoved_clause(_Event.home_score, observed.home_score),
            _unmoved_clause(_Event.away_score, observed.away_score),
            _unmoved_clause(_Event.completed_at, observed.completed_at),
            _unmoved_clause(_Event.commence_time, observed.commence_time),
            # CERT-2849's required repair. `commence_time_source` was READ to
            # authorize this write and omitted from the predicate, which left the
            # ship raceable in the one way that matters: a HIGHER authority
            # committing between the read and the write. The grader drove it —
            # an independent interleave committed `espn` at the same instant, the
            # five-column CAS still matched (no score, no status, no clock moved;
            # only the authority did), and this statement overwrote it with
            # `polymarket_venue` and the venue time. A source the row no longer
            # holds now declines the row, so the later authority stands.
            _unmoved_clause(
                _Event.commence_time_source, observed.commence_time_source
            ),
            # The status arm reads these two to decide whether the match has been
            # played, so the database re-asserts them under its own lock. Without
            # them a period or a clock committing between the freshness read and
            # this statement is overwritten with `status='scheduled'` — a game
            # visibly under way, badged as not yet begun. Same hazard the
            # authority column above was added for, same answer.
            _unmoved_clause(_Event.period, observed.period),
            _unmoved_clause(_Event.game_clock, observed.game_clock),
        )
        .values(
            commence_time=writes["commence_time"],
            commence_time_source=writes["commence_time_source"],
        )
    )
    # The artifact void (`corrected_and_voided`) carries two more; a plain
    # correction carries neither. Chained `.values()` merges into the one
    # statement, so the write stays atomic with the comparison above.
    if "status" in writes:
        statement = statement.values(status=writes["status"])
    if "completed_at" in writes:
        statement = statement.values(completed_at=writes["completed_at"])

    result = await session.execute(
        statement.execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        return False
    for column, value in writes.items():
        set_committed_value(event, column, value)
    return True


async def _phase15_redate_write_or_shout(session, event, writes, observed, stats):
    """:func:`phase15_redate_compare_and_write`, with its failures made LOUD.

    Tri-state on purpose: ``True`` written, ``False`` the race was lost, ``None``
    the statement itself faulted — already counted and logged here. A lost race is
    a HEALTHY outcome of a correct rail; a fault is a broken one. Collapsing them
    into one boolean is how the second hides inside the first's counter.

    Phase 1.5's loop body ends in ``except Exception: logger.debug(...)``. That is
    right for one bad row and wrong for a rail that cannot execute at all: a
    statement the driver refuses would be a debug line per row, every 15 minutes,
    forever — dead in production, green in CI, and invisible in the funnel, which
    is the precise shape lane1b hit on the ingest side of this same issue.

    So the one statement that could fail for a STRUCTURAL reason rather than a
    row reason answers for itself: `logger.exception` plus a counter with the
    exception's class in its name, so the funnel says which statement and why
    without anyone having to reproduce it. The row is then left exactly as the
    lost-race branch leaves it — nothing written, next beat tries again.
    """
    try:
        return await phase15_redate_compare_and_write(
            session, event, writes, observed,
        )
    # (This comment is load bearing for `scan_mutation_residue.py` Pass B —
    # without a line here, the closing paren above plus the `noqa` below are,
    # byte for byte, `typeahead_outcome_arm_mutations:M2-NO-LIMIT`'s replacement
    # literal, and this file reads as mutation residue. Do not delete it. Same
    # shape and same reason as `repair_polymarket_leg_label.py`,
    # `polymarket_condition_refresh.py`, `matcher_pass_runs.py` and
    # `authority_ledger.py`, which each carry one.)
    except Exception as exc:  # noqa: BLE001 — see the docstring: this is the alarm
        key = f"phase15_pm_venue_redate_write_error_{type(exc).__name__}"
        stats["funnel"].setdefault(key, 0)
        stats["funnel"][key] += 1
        logger.exception(
            "Conditional re-date UPDATE failed on event %s — the #6073 rail is "
            "not writing; this is a statement fault, not a bad row",
            getattr(event, "id", None),
        )
        return None


async def phase15_link_is_valid_for_redate(session, market, event) -> tuple[bool, str]:
    """May :func:`polymarket_venue_redate`'s answer be written onto ``event``?

    CERT-2835's finding, and it is a real one:
    ``commence_time_source == 'polymarket'`` says a Polymarket row wrote this
    event's start. It does NOT say THIS market wrote it, and Phase 1.5 exists
    precisely because some of the links it walks are wrong. A same-sport
    mislinked market — Kalshi's own reproduction drove a Serena-Gauff row sitting
    on the Mazzola-Zeltina event — passes every condition in
    ``polymarket_venue_redate``, because all four are about the DATE and none is
    about the PAIRING. The pass then detaches it correctly, one arm later, having
    already persisted the wrong fixture's instant onto the event it was leaving.
    A detach that leaves the damage behind is not a detach.

    So the link is validated BEFORE the write, against the same two predicates
    the pass itself uses to decide a link is wrong:

    1. **Both of the event's teams are named by the market.** Asked as
       ``_fuzzy_team_match(market.name, team)`` on the RAW name rather than
       through ``extract_matchup_with_ticker_fallback``, and that difference is
       measured, not stylistic: the grammar returns ``None`` for BOTH production
       specimen names ("W50 Pazardzhik: Alessandra Mazzola vs Beatrise Zeltina"
       and "Set 1 Winner: …"), so a matchup-gated check would refuse the two rows
       this ship is for and leave the correction reachable only through the O/U
       sibling — the luck-of-the-shard outcome the arm's placement exists to
       avoid. Containment answers both: the surnames are in the prop's name, and
       they are not in a market about two other players.
    2. **Not a cross-sport link** — ``_is_cross_sport_link`` over the same
       ``_market_sport_prefix`` / ``Sport.key`` pair the mislink arm reads below,
       because two teams whose names collide across sports (the "Royals" case
       that check was written for) would otherwise clear condition 1.

    Both refusals are CHANGE NOTHING, never a detach: this function's job is to
    withhold a write, and the arms below remain the only thing that moves a link.
    An event with a team name missing is refused for the same reason — there is
    nothing to agree with.

    Returns ``(ok, reason)``; ``reason`` names the refusal for the funnel so a
    silently-withheld correction is still countable.
    """
    home = (getattr(event, "home_team_name", None) or "").strip()
    away = (getattr(event, "away_team_name", None) or "").strip()
    name = (getattr(market, "name", None) or "").strip()
    if not home or not away or not name:
        return False, "unnamed"
    if not (_fuzzy_team_match(name, home) and _fuzzy_team_match(name, away)):
        # #9472: the raw test cannot read a <=3-letter surname stored alone
        # (`Tomic v Sun`); on a tennis row, ask the tennis comparator of the
        # name's two sides before refusing.
        if not _tennis_raw_name_players_agree(
            await _event_sport_key(session, event), name, home, away,
        ):
            return False, "teams_absent"

    market_sport = _market_sport_prefix(market)
    if market_sport and getattr(event, "sport_id", None):
        from app.models.models import Sport as _Sport

        event_sport_key = (
            await session.execute(
                select(_Sport.key).where(_Sport.id == event.sport_id)
            )
        ).scalar_one_or_none()
        if _is_cross_sport_link(market_sport, event_sport_key):
            return False, "cross_sport"
    return True, "ok"


async def _phase15_kalshi_esports_ticker_redate(
    session, market, linked_event, stats: dict,
) -> None:
    """Re-date ``linked_event`` from its Kalshi esports ticker. #9827 rung 2.

    :func:`kalshi_esports_ticker_redate` decides, the link and the ambiguity
    bound are asked next, and the write rides #6073's rail unchanged: the one
    authority door, the freshness read, :func:`authorized_commence_time_write`
    (the #46 guard, once), and the compare-and-write whose WHERE re-asserts the
    row the decision read. Every refusal is counted under its own name.
    """
    start = kalshi_esports_ticker_redate(market, linked_event)
    if start is None:
        return
    funnel = stats["funnel"]

    def _count(key):
        funnel.setdefault(key, 0)
        funnel[key] += 1

    ok, why = await phase15_link_is_valid_for_redate(session, market, linked_event)
    if ok:
        ok, why = await kalshi_esports_ticker_redate_is_unambiguous(
            session, linked_event, start,
        )
    if not ok:
        _count(f"phase15_kalshi_esports_ticker_refused_{why}")
        logger.info(
            "Not re-dating event %d from Kalshi %s — %s (#9827)",
            linked_event.id, market.external_id, why,
        )
        return

    from app.services.event_registry import (
        authorized_commence_time_write,
        commence_time_write_authorized,
    )

    authorized, _why = commence_time_write_authorized(
        linked_event.commence_time_source, KALSHI_TICKER_TIME_COMMENCE_SOURCE,
    )
    if not authorized:
        _count("phase15_kalshi_esports_ticker_refused_authority")
        return
    unmoved, observed = await phase15_event_row_is_unmoved(session, linked_event)
    if not unmoved:
        _count("phase15_kalshi_esports_ticker_refused_row_moved")
        return
    was = linked_event.commence_time
    outcome, writes = authorized_commence_time_write(
        linked_event, start, KALSHI_TICKER_TIME_COMMENCE_SOURCE,
    )
    if outcome == "refused_inversion":
        _count("phase15_kalshi_esports_ticker_refused_inversion")
        return
    wrote = await _phase15_redate_write_or_shout(
        session, linked_event, writes, observed, stats,
    )
    if wrote:
        _count(f"phase15_kalshi_esports_ticker_{outcome}")
        logger.info(
            "Re-dated event %d from Kalshi %s: %s -> %s (expected expiration -> "
            "ticker start, #9827)",
            linked_event.id, market.external_id, was, start,
        )
    elif wrote is False:
        _count("phase15_kalshi_esports_ticker_lost_race")


async def _phase15_revalidate(
    session, stats: dict, now: datetime, _time_remaining,
    link_changes: Optional[list[MatchReceipt]] = None,
) -> None:
    """Phase 1.5: fix stale and mislinked markets.

    ``link_changes`` collects a receipt for every link this pass ENDS or MOVES
    (LINKLOSS-02). It is a list the caller owns and flushes AFTER its commit,
    not written here, for two reasons. The receipt session is separate on
    purpose (see :func:`_flush_pass_receipts`) so bookkeeping can never roll
    back matching — and a separate session cannot see this one's uncommitted
    unlinks, so a receipt written mid-pass would be re-read by
    ``verify_links_are_durable`` against a row that still looks linked and would
    be downgraded as un-durable. Collect now, publish once the unlink is real.

    ``None`` (the default) means the caller does not want them; the pass then
    behaves exactly as it did before. Tests rely on that.
    """
    # FuturesMarket and Event are no longer imported here: #2325 moved every
    # Phase 1.5 query into the module-level `_phase15_*` helpers, which import
    # the models themselves. #9504 moved the last one, WinProbSnapshot, into
    # `_delete_departing_market_snapshots`.

    stats["funnel"].setdefault("stale_relinked", 0)
    stats["funnel"].setdefault("mislink_fixed", 0)
    stats["funnel"].setdefault("phase15_skipped_budget", False)
    stats["funnel"].setdefault("phase15_checked", 0)

    if _time_remaining() < 120:
        logger.info("Skipping Phase 1.5 — only %.0fs remaining", _time_remaining())
        stats["funnel"]["phase15_skipped_budget"] = True
        return

    total_eligible = (
        await session.execute(_phase15_eligible_count_query())
    ).scalar_one()
    shards, shard_index = _phase15_shard_plan(total_eligible, now)
    stats["funnel"]["phase15_eligible_total"] = total_eligible
    stats["funnel"]["phase15_shards"] = shards
    stats["funnel"]["phase15_shard_index"] = shard_index
    # Never let the cap be silent: say what was left for later, and when it
    # comes round again.
    logger.info(
        "Phase 1.5 scanning fresh %d + rotation shard %d/%d of %d eligible "
        "linked markets (full rotation every %d beats)",
        _PHASE15_FRESH_SLICE, shard_index, shards, total_eligible, shards,
    )

    # The resolved-row cross-sport sweep. Selected separately because these rows
    # fail `_phase15_eligible_where` by design, and pre-filtered to confirmed
    # mismatches so the loop's `completed`-relink arm never sees a correct row.
    #
    # It runs FIRST and its rows LEAD the queue. Appending them — which is how
    # this shipped — made the sweep a measured no-op: `all_linked_rows` holds up
    # to `_PHASE15_SCAN_LIMIT` (1,000) fresh + rotation rows, the loop below
    # breaks on `_time_remaining() < 60`, and a 1,000-row revalidation does not
    # finish inside what is left of a 780s pass. Position 1,001 is not "checked
    # late", it is never checked. Measured 2026-09-06: the 15 mislinked cup rows
    # did not move on any beat after the fix meant to move them went live.
    #
    # Leading is bounded, not greedy: the slice is capped at
    # `_RESOLVED_CROSS_SPORT_SCAN_LIMIT` (200) against a 1,000-row queue, so the
    # fresh slice is delayed by at most a fifth of a beat's work, never dropped.
    resolved_rows: list = []
    resolved_scanned = 0
    from app.utils import busy_db_defer

    # #10090: ~1 GB read a call on 2026-10-31 for a population that only changes
    # when a cup settles. It waits for the evening while the database is busy;
    # the rest of Phase 1.5 runs as normal.
    resolved_deferred = busy_db_defer.should_defer(
        "phase15_resolved_cross_sport_sweep", now
    )
    stats["funnel"]["phase15_resolved_sweep_skipped_busy_db"] = resolved_deferred
    if resolved_deferred:
        stats["funnel"]["phase15_resolved_sweep_skipped_budget"] = False
    elif _time_remaining() < _PHASE15_RESOLVED_SWEEP_FLOOR:
        # The selector cannot use an index — a prefix `ilike` is unindexable
        # under this database's en_US collation, and the range rewrite that
        # would be indexable does not mean the same thing there (it returns
        # nothing, because en_US ignores the `-`). So it heap-scans ~132k linked
        # Kalshi rows: 9-15s, measured on production 2026-09-06. Buying rows the
        # loop then has no budget left to process is how this phase starves.
        stats["funnel"]["phase15_resolved_sweep_skipped_budget"] = True
        logger.info(
            "Skipping the resolved-row cross-sport sweep — only %.0fs left, "
            "below the %ds floor its own scan costs",
            _time_remaining(), _PHASE15_RESOLVED_SWEEP_FLOOR,
        )
    else:
        stats["funnel"]["phase15_resolved_sweep_skipped_budget"] = False
        resolved_candidates = (
            await session.execute(_resolved_cross_sport_candidate_query())
        ).all()
        resolved_scanned = len(resolved_candidates)
        _resolved_seen: set[int] = set()
        for market, linked_event, event_sport_key in resolved_candidates:
            if not _is_cross_sport_link(_market_sport_prefix(market), event_sport_key):
                continue  # a cup ticker on a `soccer_*` event — correct, leave it
            if market.id in _resolved_seen:
                continue
            _resolved_seen.add(market.id)
            resolved_rows.append((market, linked_event))
    stats["funnel"]["phase15_resolved_cross_sport_scanned"] = resolved_scanned
    stats["funnel"]["phase15_resolved_cross_sport_candidates"] = len(resolved_rows)
    if resolved_rows:
        logger.info(
            "Resolved-row cross-sport sweep: %d of %d resolved cup rows are "
            "linked to the wrong sport and lead this beat's revalidation queue",
            len(resolved_rows), resolved_scanned,
        )

    # #8547 (reach): the venue-instant arm's own rows, which neither slice below
    # can hold — see `_PHASE15_VENUE_INSTANT_SLICE`.
    venue_probe = (
        await session.execute(_phase15_venue_instant_probe_query(now))
    ).all()
    venue_ids = _phase15_venue_instant_candidate_ids(venue_probe)
    venue_rows: list = []
    if venue_ids:
        venue_rows = (
            await session.execute(_phase15_rows_by_id_query(venue_ids))
        ).all()
    stats["funnel"]["phase15_venue_instant_probed"] = len(venue_probe)
    stats["funnel"]["phase15_venue_instant_candidates"] = len(venue_rows)

    # #9827 rung 2: the esports ticker re-date arm's own rows — see
    # `_PHASE15_ESPORTS_TICKER_SLICE`.
    esports_probe = (
        await session.execute(_phase15_esports_ticker_probe_query(now))
    ).all()
    esports_ids = _phase15_esports_ticker_candidate_ids(esports_probe)
    esports_rows: list = []
    if esports_ids:
        esports_rows = (
            await session.execute(_phase15_rows_by_id_query(esports_ids))
        ).all()
    stats["funnel"]["phase15_esports_ticker_probed"] = len(esports_probe)
    stats["funnel"]["phase15_esports_ticker_candidates"] = len(esports_rows)

    fresh_rows = (await session.execute(_phase15_fresh_query())).all()
    rotation_rows = (
        await session.execute(_phase15_rotation_query(shards, shard_index))
    ).all()

    # Resolved slice first, then the venue-instant slice, then fresh, then the
    # shard, deduped — a row in more than one is checked once, at its earliest
    # position.
    all_linked_rows = list(resolved_rows)
    _seen_market_ids = {market.id for market, _ in resolved_rows}
    for market, linked_event in (
        list(venue_rows) + list(esports_rows)
        + list(fresh_rows) + list(rotation_rows)
    ):
        if market.id not in _seen_market_ids:
            _seen_market_ids.add(market.id)
            all_linked_rows.append((market, linked_event))

    # #6073: one parent read per Polymarket GROUP per beat, not per sibling.
    _venue_start_by_group: dict = {}

    for market, linked_event in all_linked_rows:
        if _time_remaining() < 60:
            logger.info("Phase 1.5 time budget exhausted after %d/%d markets",
                        stats["funnel"]["phase15_checked"], len(all_linked_rows))
            break
        stats["funnel"]["phase15_checked"] += 1
        try:
            # Backfill sport_id from event if missing
            if market.sport_id is None and linked_event.sport_id:
                market.sport_id = linked_event.sport_id
                stats["funnel"].setdefault("sport_id_backfilled", 0)
                stats["funnel"]["sport_id_backfilled"] += 1

            ticker_cat = _derive_sport_category(market.external_id)
            if ticker_cat and market.llm_sport_category != ticker_cat:
                market.llm_sport_category = ticker_cat
                stats["funnel"].setdefault("sport_category_fixed", 0)
                stats["funnel"]["sport_category_fixed"] += 1

            # #6073 rung 2: the event this Polymarket group minted was dated from
            # Gamma's LISTING stamp, and nothing else in the pipeline can ever
            # re-date it (see `polymarket_venue_redate` for why the mint-time and
            # ingest halves cannot reach an already-linked row).
            #
            # PLACED ABOVE THE THREE GATES BELOW, EACH OF WHICH WOULD SKIP THE
            # MEASURED SPECIMEN, and that is the whole reason for the position:
            #
            # * `is_game_level_market` — MEASURED False on the production rows.
            #   Group `polymarket:1019271` serves "W50 Pazardzhik: Alessandra
            #   Mazzola vs Beatrise Zeltina" and "Set 1 Winner: …", both
            #   `category='game_prop'` and both False; only the O/U sibling reads
            #   True. Below that gate this arm would have fixed the specimen by
            #   luck of which sibling the shard happened to hold;
            # * the matchup `continue` — the correction needs no matchup, and a
            #   row whose name the grammar cannot read is not a row that deserves
            #   to keep a wrong start;
            # * `is_auto_created` — also False here: these events carry
            #   `external_id IS NULL`, not `pm_…`.
            #
            # The date is a property of the GAMMA EVENT, identical on every child
            # of the group, so a prop row carries exactly the same truth as the
            # moneyline. What keeps a stray prop from re-timing someone else's
            # game is the authority check inside the helper, not this position.
            #
            # It also runs before the venue-fixture refusal arm further down,
            # which asks `_check_polymarket_fixture_reason` about the CURRENT
            # link. That ordering is the safe direction: correcting the date
            # first means the guard is asked about an event that now carries the
            # same instant the market does, so a corrected row stops presenting
            # to it as a mismatch at all.
            #
            # THE PLACEMENT IS NOT A LICENCE TO TRUST THE LINK (CERT-2835).
            # Running above the gates buys reach over rows this pass would
            # otherwise skip; it buys nothing about whether the row belongs here,
            # and the mislink arms that would answer that are a hundred lines
            # below. So the pairing is validated HERE, explicitly, before the
            # write — see `phase15_link_is_valid_for_redate`. A refusal changes
            # nothing and detaches nothing; the arms below still own every link.
            #
            # The fixture instant is read GROUP-WIDE, because the venue puts it
            # on the PARENT row and the parent is never iterated here — see
            # `polymarket_group_venue_start`. The cheap authority test runs
            # first so only a row that could actually be re-dated pays for that
            # query.
            redated = None
            if polymarket_redate_is_authorized(market, linked_event):
                redated = polymarket_venue_redate(
                    market, linked_event,
                    fixture=await polymarket_group_venue_start(
                        session, market, _venue_start_by_group,
                    ),
                )
            if redated is not None:
                link_ok, _link_why = await phase15_link_is_valid_for_redate(
                    session, market, linked_event,
                )
                if not link_ok:
                    key = f"phase15_pm_venue_redate_refused_{_link_why}"
                    stats["funnel"].setdefault(key, 0)
                    stats["funnel"][key] += 1
                    logger.info(
                        "Not re-dating event %d from Polymarket %s (%s) — "
                        "%s; the link itself is in question (#6073)",
                        linked_event.id, market.external_id, market.name,
                        _link_why,
                    )
                    redated = None
            _observed = None
            if redated is not None:
                # The decision this beat made was made against the row as it was
                # LOADED, and the batch load is minutes behind the write. Ask the
                # database what it holds now — and keep the answer, because it is
                # what makes the write below conditional (CERT-2836).
                _unmoved, _observed = await phase15_event_row_is_unmoved(
                    session, linked_event,
                )
                if not _unmoved:
                    stats["funnel"].setdefault("phase15_pm_venue_redate_refused_row_moved", 0)
                    stats["funnel"]["phase15_pm_venue_redate_refused_row_moved"] += 1
                    logger.info(
                        "Not re-dating event %d this beat — the row changed under "
                        "the pass since it was loaded; next beat re-reads it (#6073)",
                        linked_event.id,
                    )
                    redated = None
            if redated is not None:
                from app.services.event_registry import (
                    authorized_commence_time_write,
                )
                _was = linked_event.commence_time
                # `unstart_when_future=True` — the status arm, and the half that
                # makes this rail reader-visible rather than merely correct.
                #
                # lane1b measured it on the deployed sweep's own band: a date-only
                # write leaves `suspended` standing, the event page renders that
                # as "No result reported", and `transition_event_statuses` has no
                # `suspended -> scheduled` edge, so nothing ever drains the row.
                # Worse on the rows both rails can reach: this write flips
                # `commence_time_source` to `polymarket_venue`, which is outside
                # `REDATE_LISTING_STAMPED_SQL`'s band, so the sweep can never
                # re-select the row and apply the status itself. This pass runs
                # every 15 minutes against that sweep's hourly poll, so a
                # date-only Phase 1.5 does not merely miss the status — it TAKES
                # the row from the writer that would have set it.
                #
                # `now` is passed explicitly from the pass's own clock rather than
                # read inside the decision, so the future/past branch is pinned by
                # the same instant everything else in this beat was decided
                # against (gotcha #44).
                outcome, _writes = authorized_commence_time_write(
                    linked_event, redated, POLYMARKET_VENUE_COMMENCE_SOURCE,
                    unstart_when_future=True, now=now,
                )
                if outcome == "refused_inversion":
                    stats["funnel"].setdefault("phase15_pm_venue_refused_inversion", 0)
                    stats["funnel"]["phase15_pm_venue_refused_inversion"] += 1
                else:
                    _wrote = await _phase15_redate_write_or_shout(
                        session, linked_event, _writes, _observed, stats,
                    )
                    if _wrote:
                        stats["funnel"].setdefault(f"phase15_pm_venue_{outcome}", 0)
                        stats["funnel"][f"phase15_pm_venue_{outcome}"] += 1
                        logger.info(
                            "Re-dated event %d from Polymarket %s: %s -> %s "
                            "(listing stamp -> venue fixture instant, #6073)",
                            linked_event.id, market.external_id, _was, redated,
                        )
                    elif _wrote is False:
                        # The statement's own WHERE declined: something committed
                        # between the read above and this write. Never silent —
                        # a lost race and a no-op look identical in a counter that
                        # only counts successes. `is False`, not `else`, because
                        # None means the statement FAULTED and is already counted
                        # under its own name; a healthy declined write and a
                        # broken rail must never share a counter.
                        stats["funnel"].setdefault("phase15_pm_venue_redate_lost_race", 0)
                        stats["funnel"]["phase15_pm_venue_redate_lost_race"] += 1
                        logger.info(
                            "Re-date of event %d declined by its own WHERE — the "
                            "row moved between the read and the write (#6073)",
                            linked_event.id,
                        )

            # #9827 rung 2 (CERT-3864): an esports row minted before #9827's
            # mint arm still wears Kalshi's expected expiration, four hours
            # late, and #4965's fixture guard refuses Polymarket's winner on it.
            # Above the gates for #6073's reason: the correction needs no
            # matchup and no game-level read.
            await _phase15_kalshi_esports_ticker_redate(
                session, market, linked_event, stats,
            )

            if not is_game_level_market(
                market.name, market.category, external_id=market.external_id,
            ):
                # Q440 (#2231): this pass used to walk straight past a linked
                # market that is not game-level, so a season market that got
                # linked by the old bare-`startswith` gate was never re-examined
                # and stayed on the game's page forever.
                #
                # The re-examination is scoped to the ONE class the deleted
                # predicate created — a ticker whose game prefix is shadowed by a
                # LONGER futures prefix. Not to "not game-level", which is 14,046
                # correctly name-linked rows on production against 3 of these
                # (see is_kalshi_shadowed_futures_ticker). Widening this arm to
                # the broad predicate is the reassuring-direction failure: the
                # counters would look healthy while the links vanished.
                #
                # No WinProbSnapshot delete. A season market never wrote the
                # game's win-prob curve, so there is nothing of its own to clean
                # up, and deleting by (event, source) would take a sibling game
                # market's real history with it. The blend key is pruned only if
                # no other market of this source is left on the event.
                if market.source == "kalshi" and is_kalshi_shadowed_futures_ticker(
                    market.external_id
                ):
                    logger.info(
                        "Unlinking %s '%s' (%s) from event %d — futures ticker "
                        "shadowed a game prefix (#2231)",
                        market.source, market.name, market.external_id,
                        linked_event.id,
                    )
                    _shadowed_event_id = linked_event.id
                    market.event_id = None
                    _record_link_change(
                        link_changes, market,
                        _receipts.PHASE_PHASE15_REVALIDATE, now,
                    ).unlink(
                        _shadowed_event_id,
                        cause="shadowed_futures_ticker",
                    )
                    await session.flush()
                    if await _prune_orphaned_blend_source(
                        session, _shadowed_event_id, market.source,
                        exclude_market_id=market.id,
                    ):
                        stats.setdefault("phantom_blend_sources_pruned", 0)
                        stats["phantom_blend_sources_pruned"] += 1
                    stats["funnel"].setdefault("shadowed_futures_unlinked", 0)
                    stats["funnel"]["shadowed_futures_unlinked"] += 1
                continue

            # #9504: the SEARCH copy, the one the forward path links with
            # (#6134). Raw, a derivative's team_b is "Sporting CP - Exact
            # Score", which no event row carries, so this pass called the link
            # the forward path had just made "mislinked", unlinked it, and the
            # next cycle linked it again — 684 unlinks over 65 events in a day.
            # Every use below is a comparison or a search; nothing here mints.
            matchup = matchup_for_link_search(
                extract_matchup_with_ticker_fallback(
                    market.name, external_id=market.external_id,
                ),
                market.name,
            )
            if not matchup or not matchup.team_b:
                continue

            # #9584: on opposite sides — "Sun vs. Sun" is not Tomic v Sun.
            teams_match = _names_both_sides(
                matchup.team_a, matchup.team_b,
                linked_event.home_team_name, linked_event.away_team_name,
            )
            if not teams_match:
                # #9472: `_fuzzy_team_match` cannot read a surname of <=3
                # letters stored alone (`Cui` v `Jie Cui`), so a correct tennis
                # link was broken here every cycle. On a tennis row, ask the
                # tennis name comparator before calling the link wrong.
                # (A local key: `event_sport_key` is assigned further down and
                # would still hold the PREVIOUS market's value here.)
                _names_sport_key = await _event_sport_key(session, linked_event)
                teams_match = _tennis_link_players_agree(
                    _names_sport_key, matchup.team_a, matchup.team_b,
                    linked_event.home_team_name, linked_event.away_team_name,
                )
                if teams_match:
                    stats["funnel"].setdefault("phase15_tennis_names_kept", 0)
                    stats["funnel"]["phase15_tennis_names_kept"] += 1
            is_finished = linked_event.status in ("completed", "closed")
            is_auto_created = (
                linked_event.external_id
                and str(linked_event.external_id).startswith("pm_")
            )

            # Cross-sport mislinkage detection: if the market's sport (from
            # ticker or llm_sport_category) doesn't match the event's sport,
            # treat it as a mislink even if team names match. This catches
            # cases like baseball "Royals" linked to cricket "Rajasthan Royals".
            sport_mismatch = False
            event_sport_key = None
            market_sport = _market_sport_prefix(market)
            if market_sport and linked_event.sport_id:
                from app.models.models import Sport as _Sport
                event_sport_result = await session.execute(
                    select(_Sport.key).where(_Sport.id == linked_event.sport_id)
                )
                event_sport_key = event_sport_result.scalar_one_or_none()
                if _is_cross_sport_link(market_sport, event_sport_key):
                    sport_mismatch = True
                    logger.info(
                        "Cross-sport mislinkage detected: %s market '%s' (sport=%s) "
                        "linked to %s event %d",
                        market.source, market.name, market_sport,
                        event_sport_key, linked_event.id,
                    )

            # #7904: a link to a RETIRED row is never "right", however well its
            # names agree. `merged`/`voided` is off every page, so the market is
            # priced for nobody while the real game shows one venue fewer. The
            # measured specimen: #5532's arm voided Polymarket's NHL preseason
            # shadows (`icehockey_other`, minted on Gamma's listing clock) while
            # they looked past their start, the venue clock then moved them onto
            # tonight's real games — and Phase 1.5 walked past every one, because
            # the teams matched, the row was not finished, and its NULL
            # `external_id` is not the `pm_` shape `is_auto_created` reads.
            is_retired = is_retired_event_status(linked_event.status)

            # #8547: a link whose teams agree can still be the wrong GAME of the
            # matchup — a split doubleheader puts two games of one pair ~3h
            # apart, inside the ±3h guard. When the venue's own instant sits
            # 90+ minutes off this row AND exactly one real covered-league row
            # of the pair sits at the venue's minute, that row is the game.
            # Destination via the #5544 finder only (never the scorer), retired
            # rows excluded; zero or two candidates leave the link alone.
            venue_named_row = None
            catchall_shadow_named = False
            kalshi_self_mint_named = False
            kalshi_self_mint_tennis = False
            if (
                teams_match and not is_finished and not is_auto_created
                and not sport_mismatch and not is_retired
            ):
                if market.source == "polymarket" and _is_polymarket_catchall_shadow(
                    linked_event
                ):
                    # #7904: the market sits on the row Polymarket minted for it
                    # in the catch-all bucket, and the venue instant agrees with
                    # that row, so the arm below would leave it. Ask the #5544
                    # finder instead: exactly one real covered-league row near
                    # the venue's minute is the game. See the helper's docstring.
                    # #9686: "near" is CATCHALL_SHADOW_KICKOFF_DRIFT, not the
                    # 15-minute `_PM_VENUE_SAME_GAME` — Gamma listed Islanders–
                    # Rangers 30 min and Golden Knights–Kraken 40 min off ESPN.
                    # Soccer keeps 15 (the fold's bound never reaches soccer).
                    if event_sport_key is None:
                        event_sport_key = await _event_sport_key(session, linked_event)
                    shadow_sport = _catchall_sport_prefix(event_sport_key)
                    if shadow_sport:
                        venue_named_row = await _venue_confirmed_covered_fixture(
                            session, matchup, market, linked_event,
                            window=(
                                _PM_VENUE_SAME_GAME if shadow_sport == "soccer"
                                else CATCHALL_SHADOW_KICKOFF_DRIFT
                            ),
                            exclude_retired=True,
                            within_sport=shadow_sport,
                        )
                        if venue_named_row is None:
                            stats["funnel"].setdefault(
                                "phase15_catchall_shadow_left_alone", 0
                            )
                            stats["funnel"]["phase15_catchall_shadow_left_alone"] += 1
                            continue
                        catchall_shadow_named = True
                        stats["funnel"].setdefault("phase15_catchall_shadow_named", 0)
                        stats["funnel"]["phase15_catchall_shadow_named"] += 1
                elif market.source == "kalshi" and _is_kalshi_self_mint(linked_event):
                    # #6720: the market sits on the row it minted for itself,
                    # and a scheduled row for the game may have arrived since.
                    # #9624: a tennis mint asks the finder's doubles-only arm —
                    # a singles mint is still left to `tennis_twin_pairs` and
                    # the #2774 contest path (see the finder's docstring).
                    if event_sport_key is None:
                        event_sport_key = await _event_sport_key(session, linked_event)
                    venue_named_row = await _kalshi_self_mint_real_fixture(
                        session, matchup, market, linked_event,
                        mint_sport_key=event_sport_key,
                    )
                    if venue_named_row is not None:
                        kalshi_self_mint_named = True
                        kalshi_self_mint_tennis = (
                            _sport_family(event_sport_key) == "tennis"
                        )
                        stats["funnel"].setdefault("phase15_kalshi_self_mint_named", 0)
                        stats["funnel"]["phase15_kalshi_self_mint_named"] += 1
                if venue_named_row is None:
                    if not _venue_instant_disowns_link(market, linked_event):
                        continue
                    venue_named_row = await _venue_confirmed_covered_fixture(
                        session, matchup, market, linked_event,
                        window=_PM_VENUE_SAME_GAME, exclude_retired=True,
                        allow_kalshi_ticker=True,
                    )
                    if venue_named_row is None:
                        stats["funnel"].setdefault("phase15_venue_instant_left_alone", 0)
                        stats["funnel"]["phase15_venue_instant_left_alone"] += 1
                        continue

            reason = (
                "catchall_shadow" if catchall_shadow_named
                else "kalshi_self_mint" if kalshi_self_mint_named
                else "venue_instant" if venue_named_row is not None
                else "auto_created" if is_auto_created
                else "cross_sport" if sport_mismatch
                else "mislinked" if not teams_match
                else "retired_event" if is_retired
                else "completed"
            )
            ticker_game_date = (
                extract_game_date_from_ticker(market.external_id)
                if market.source == "kalshi" else None
            )

            if venue_named_row is not None:
                better_match = venue_named_row
            elif reason == "retired_event":
                # The destination is the VENUE-CONFIRMED finder only, never the
                # scorer. The scorer answers "the best-looking scheduled row",
                # which on this population can be another `_other` shadow or one
                # game of a split-squad pair (#7942: NHL preseason plays the
                # same two clubs in both cities at the same minute). The #5544
                # finder moves a market only onto the ONE real covered-league
                # fixture its own venue instant names, and refuses on zero or
                # two — unless the venue's home/away marker picks one of the
                # two (#8396). No answer leaves the link where it is: nothing below
                # unlinks a retired link whose teams match.
                # #7904: a VOIDED Polymarket shadow in `<sport>_other` still
                # names the sport, and without it the resolver refuses every
                # pair whose nicknames also field a college or NFL side —
                # "Panthers", "Hurricanes", "Flyers", "Ducks", "Sharks". Measured
                # 2026-09-28 11:50Z: 14 markets on four voided `icehockey_other`
                # rows left alone, so Hurricanes–Panthers (Sep 29), Sharks–
                # Panthers, Flyers–Hurricanes and Ducks–Panthers served no
                # Polymarket on their NHL pages. Narrowing never widens: a pair
                # the sport does not field still resolves to nothing.
                retired_sport = None
                if market.source == "polymarket" and _is_polymarket_venue_mint(
                    linked_event
                ):
                    if event_sport_key is None:
                        event_sport_key = await _event_sport_key(session, linked_event)
                    retired_sport = _catchall_sport_prefix(event_sport_key)
                better_match = await _venue_confirmed_covered_fixture(
                    session, matchup, market, linked_event,
                    within_sport=retired_sport,
                )
                if better_match and retired_sport:
                    stats["funnel"].setdefault("phase15_retired_shadow_relinked", 0)
                    stats["funnel"]["phase15_retired_shadow_relinked"] += 1
                if better_match:
                    stats["funnel"].setdefault("phase15_retired_venue_relinked", 0)
                    stats["funnel"]["phase15_retired_venue_relinked"] += 1
                else:
                    stats["funnel"].setdefault("phase15_retired_left_alone", 0)
                    stats["funnel"]["phase15_retired_left_alone"] += 1
            else:
                better_match = await _find_matching_event(
                    session, matchup, market, now,
                    game_date_override=ticker_game_date,
                )

            # A RESOLVED row's own game is always in the past, and
            # `_find_matching_event` will only consider an event that is
            # scheduled/live or started within MAX_PAST_GAME_DELTA (6h) of now.
            # So for the resolved-cross-sport sweep the live finder can never
            # see the twin it is supposed to move to: production's rows are July
            # ties and the sweep runs in September. Without this fallback every
            # one of them would fall through to the unlink arm below and be
            # detached from its own game.
            if not better_match and market.status != "open" and ticker_game_date:
                better_match = await _find_historical_event(
                    session, matchup, market, ticker_game_date,
                    allow_unclassified_bucket=True,
                )

            # #5544 (CERT-2708): the scorer prefers the phantom we are already
            # on, so "no better match" is not the same as "this link is right".
            # Only reached when the row is auto-created AND the venue's own
            # instant refuses the link we are sitting on — that refusal is the
            # entry condition, not a formality, and it is the shipped #4965
            # guard asked about the CURRENT link for the first time. The answer
            # then goes through the ordinary relink below, including
            # `_check_duplicate_kalshi_linkage_reason`, which re-confirms the
            # venue instant against the new candidate by a separate call.
            if (
                is_auto_created
                and market.source == "polymarket"
                and (
                    not better_match
                    or better_match["event_id"] == linked_event.id
                )
                and await _check_polymarket_fixture_reason(
                    session, linked_event.id, market,
                )
            ):
                venue_match = await _venue_confirmed_covered_fixture(
                    session, matchup, market, linked_event,
                )
                if venue_match:
                    better_match = venue_match
                    stats["funnel"].setdefault("phase15_phantom_venue_relinked", 0)
                    stats["funnel"]["phase15_phantom_venue_relinked"] += 1

            # #210 Item 1c: Phase 1.5's relink previously bypassed the
            # duplicate-linkage guard, letting a re-validated market land on an
            # event that already holds a different-dated game market. Route the
            # relink through the same guard the forward path (_try_link_market)
            # uses. If blocked, the elif chain below unlinks a genuinely
            # mismatched market rather than moving the wrong-game link.
            relink_blocked = False
            if better_match and better_match["event_id"] != linked_event.id:
                refusal = await _check_duplicate_kalshi_linkage_reason(
                    session, better_match["event_id"], market, ticker_game_date,
                    tennis_listing_date=kalshi_self_mint_tennis,
                )
                if refusal:
                    relink_blocked = True
                    key = "phase15_" + _FUNNEL_KEY_BY_REFUSAL.get(
                        refusal, "duplicate_linkage_blocked"
                    )
                    stats["funnel"].setdefault(key, 0)
                    stats["funnel"][key] += 1

            if better_match and better_match["event_id"] != linked_event.id and not relink_blocked:
                logger.info(
                    "Re-linking %s '%s' from %s event %d -> event %d",
                    market.source, market.name, reason,
                    linked_event.id, better_match["event_id"],
                )
                if is_auto_created or not teams_match or sport_mismatch:
                    # #9504: only the rows of what MOVES — this market and, for
                    # a Polymarket group, the siblings the group-follow UPDATE
                    # below carries with it. A market of the same source that
                    # stays on the event keeps its curve.
                    departing_ids = [market.id]
                    if market.group_id and market.source == "polymarket":
                        from sqlalchemy import text as _text
                        departing_ids += list((await session.execute(_text("""
                            SELECT id FROM futures_markets
                            WHERE group_id = :gid
                              AND group_type = 'polymarket_sub_market'
                              AND event_id = :old
                        """), {"gid": market.group_id, "old": linked_event.id})).scalars())
                    stats["orphaned_snapshots_deleted"] += (
                        await _delete_departing_market_snapshots(
                            session, linked_event.id, market.source, departing_ids,
                        )
                    )
                market.event_id = better_match["event_id"]
                _set_market_sport_fields(market, better_match)
                _record_link_change(
                    link_changes, market,
                    _receipts.PHASE_PHASE15_REVALIDATE, now,
                ).link(
                    better_match["event_id"],
                    previous_event_id=linked_event.id,
                    cause=reason,
                )
                if market.group_id and market.source == "polymarket":
                    from sqlalchemy import text as _text
                    # THE SIBLINGS MOVE TOO, AND THEY MOVE SILENTLY. This one
                    # statement can carry a whole Polymarket group onto the new
                    # event, and every row it touches is a link change nobody
                    # else in this loop will ever see: the pass iterates the
                    # PRIMARY market, not the group. Read the affected rows
                    # first so each one can name the event it came off — a
                    # receipt that cannot say where a link went is the shape
                    # that left LINKLOSS-02 unanswerable.
                    _siblings = (await session.execute(_text("""
                        SELECT id, source, external_id, name, event_id
                        FROM futures_markets
                        WHERE group_id = :gid
                          AND group_type = 'polymarket_sub_market'
                          AND (event_id IS NULL OR event_id != :eid)
                    """), {"eid": better_match["event_id"], "gid": market.group_id})).all()
                    await session.execute(_text("""
                        UPDATE futures_markets
                        SET event_id = :eid
                        WHERE group_id = :gid
                          AND group_type = 'polymarket_sub_market'
                          AND (event_id IS NULL OR event_id != :eid)
                    """), {"eid": better_match["event_id"], "gid": market.group_id})
                    for _sib in _siblings:
                        if _sib.id == market.id or _sib.event_id is None:
                            # A sibling attaching for the first time is an
                            # ordinary link, made by the forward path's own
                            # receipt; only a MOVE is this pass's to explain.
                            continue
                        _record_link_change(
                            link_changes, _sib,
                            _receipts.PHASE_PHASE15_REVALIDATE, now,
                        ).link(
                            better_match["event_id"],
                            previous_event_id=_sib.event_id,
                            cause="polymarket_group_follows_primary",
                            primary_market_id=market.id,
                        )
                if is_auto_created:
                    stats["funnel"].setdefault("auto_created_relinked", 0)
                    stats["funnel"]["auto_created_relinked"] += 1
                elif venue_named_row is not None:
                    relinked_key = (
                        "phase15_kalshi_self_mint_relinked" if kalshi_self_mint_named
                        else "phase15_venue_instant_relinked"
                    )
                    stats["funnel"].setdefault(relinked_key, 0)
                    stats["funnel"][relinked_key] += 1
                    # #8547: the row the market LEFT must stop blending it. A
                    # same-teams move keeps the row's curve (no snapshot delete),
                    # but its `kalshi`/`polymarket` key named this market; with no
                    # other market of the source still linked there, that key is
                    # the other game's price. Drop it now rather than waiting on
                    # the orphan sweep.
                    await session.flush()
                    if await _prune_orphaned_blend_source(
                        session, linked_event.id, market.source,
                        exclude_market_id=market.id,
                    ):
                        stats.setdefault("phantom_blend_sources_pruned", 0)
                        stats["phantom_blend_sources_pruned"] += 1
                elif not teams_match or sport_mismatch:
                    stats["funnel"]["mislink_fixed"] += 1
                else:
                    stats["funnel"]["stale_relinked"] += 1
            elif is_auto_created:
                pass
            elif (not teams_match or sport_mismatch) and market.status != "open":
                # NEVER DETACH A RESOLVED ROW. The unlink arm below is a
                # reasonable last resort for a live market: the link is wrong,
                # the pass runs again in 15 minutes, and the forward path can
                # re-link it once the right event appears. None of that is true
                # here. A resolved market will not be re-offered by the forward
                # path (the historical backfill selects only UNLINKED rows, and
                # then only ones it has not already failed), so a detach here is
                # permanent — and the wrong-sport rows this sweep exists for are
                # linked to the RIGHT GAME under the wrong sport key, so a
                # detach trades a mis-filed link for no link at all.
                #
                # Leaving it is the conservative outcome and it is visible:
                # nothing is lost, and the counter says the sweep declined.
                logger.info(
                    "Leaving resolved %s '%s' on event %d — cross-sport but no "
                    "historical twin found; detaching would be worse (reason=%s)",
                    market.source, market.name, linked_event.id, reason,
                )
                stats["funnel"].setdefault("resolved_cross_sport_left_alone", 0)
                stats["funnel"]["resolved_cross_sport_left_alone"] += 1
            elif not teams_match or sport_mismatch:
                logger.info(
                    "Unlinking %s '%s' from mismatched event %d — no better match (reason=%s)",
                    market.source, market.name, linked_event.id, reason,
                )
                # #9504: this market's rows only — a sibling of the same source
                # (the match line beside a derivative book) keeps its curve.
                stats["orphaned_snapshots_deleted"] += (
                    await _delete_departing_market_snapshots(
                        session, linked_event.id, market.source, [market.id],
                    )
                )
                _unlinked_event_id = linked_event.id
                market.event_id = None
                _record_link_change(
                    link_changes, market,
                    _receipts.PHASE_PHASE15_REVALIDATE, now,
                ).unlink(_unlinked_event_id, cause=reason)
                await session.flush()  # persist event_id=None before the count query
                # #1163: prune the now-orphaned blend source key (invariant:
                # a PM source may not sit in the blend without a linked market).
                if await _prune_orphaned_blend_source(
                    session, _unlinked_event_id, market.source, exclude_market_id=market.id
                ):
                    stats.setdefault("phantom_blend_sources_pruned", 0)
                    stats["phantom_blend_sources_pruned"] += 1
                stats["funnel"]["mislink_fixed"] += 1
        except Exception as e:
            logger.debug("Error checking link for market %d: %s", market.id, e)
            continue


# Phase 2b bounds. A sweep over an ageing population needs BOTH ends (gotcha
# #41): the floor stops it walking backwards forever into events nothing renders,
# and the per-source cap stops it from starving the poll it shares a task with.
# Oldest-first inside the floor, so the tail that Phase 2's 24-hour window just
# dropped is the first thing picked up rather than the last.
_PHASE2B_AGE_FLOOR_DAYS = 7
_PHASE2B_EVENTS_PER_SOURCE = 75
_PHASE2B_CURSOR_KEY_PREFIX = "phase2b:completed_catchup:cursor:"


def _blend_group_for_refs(refs, outcomes_by_market) -> list:
    """Turn this task's scalar refs into the shared module's group (#5820).

    ONE CONSTRUCTION SITE, because the inputs are the gate's evidence and a
    second copy is how one caller quietly stops supplying a clause's input
    (#1951 — the same reason `market_assigned_settled` is imported rather than
    retyped). Two passes build a group now: `_phase2_persist_group_reading`,
    which then asks for a reading, and `_phase2c_settled_speaker_sweep`, which
    only asks whether the group may still speak.

    * ``event_commence_time`` — #4854: the EVENT's kickoff, which the market row
      does not carry (`futures_markets.commence_time` is the market's own clock
      and disagrees with the event's by over an hour on 315 of 337 live
      Polymarket rows). The scalar copy already holds it, so the observation
      gate costs no second query; a ref that does not carry it leaves that gate
      abstaining.
    * ``event_has_result`` — #5820's tri-state, likewise carried on the ref.
      Phase 2's query joins Event so it is measured there; phase 2b's does not
      and passes None deliberately. See both construction sites.
    """
    return [
        _LiveBlendGroup(
            market=ref,
            outcomes=outcomes_by_market.get(ref.market_id, []),
            event_commence_time=ref.event_commence_time,
            event_has_result=ref.event_has_result,
        )
        for ref in refs
    ]


#: One sentence per retirement cause, keyed by the funnel counter it is logged
#: beside, so the two can never describe different silences (#6642). Every key
#: `_retire_unbacked_blend_source` can set appears here; a test asserts that.
_RETIREMENT_CAUSE_SENTENCES = {
    "blend_source_retired_settled_book": (
        "every market admitted to speak is a settled book"
    ),
    "blend_source_retired_no_name_can_price": (
        "no market admitted to speak carries an outcome name that can price a side"
    ),
    "blend_source_retired_settled_without_result": (
        "every market that could speak is settled and the event has no result"
    ),
    "blend_source_retired_unobserved_since_kickoff": (
        "no market admitted to speak has been observed since kickoff"
    ),
    "blend_source_retired_no_winner_market": (
        "group holds no market admitted to speak for the winner"
    ),
}


async def _lock_current_retirement_group(session, event_id, source, *, settled_only=False):
    """Serialize retirement with blend writers, then reload its actual evidence.

    #9050: the caller's group can predate both a new speaker and a newer quote.
    Locking its old negative decision only serializes the wrong deletion. Read
    the event first (the shared blend-writer lock order), then its CURRENT linked
    markets/outcomes, using scalar rows so an ORM identity-map hit cannot hand
    back the old prices or lifecycle. No remote work belongs inside this lock.
    """
    from app.models.models import Event, FuturesMarket, FuturesOutcome

    current = (await session.execute(
        select(
            Event.id, Event.win_probability_sources, Event.home_team_name,
            Event.away_team_name, Event.commence_time, Event.completed_at,
        ).where(Event.id == event_id).with_for_update()
    )).first()
    if current is None:
        return None, []

    markets = (await session.execute(
        select(FuturesMarket.__table__).where(
            FuturesMarket.event_id == event_id, FuturesMarket.source == source,
        )
    )).all()
    outcomes_by_market = {}
    if markets:
        outcomes = (await session.execute(
            select(FuturesOutcome.__table__).where(
                FuturesOutcome.market_id.in_([market.id for market in markets])
            ).order_by(FuturesOutcome.rank)
        )).all()
        for outcome in outcomes:
            outcomes_by_market.setdefault(outcome.market_id, []).append(outcome)
    refs = [
        _LinkedMarketRef(
            market_id=market.id, source=market.source,
            external_id=market.external_id, name=market.name, event_id=event_id,
            # Phase 2c remains the settled-without-result sweep; it never gains
            # authority to retire a merely pre-kickoff observation (#5820).
            event_commence_time=None if settled_only else current.commence_time,
            home_team_name=current.home_team_name,
            away_team_name=current.away_team_name, status=market.status,
            event_has_result=current.completed_at is not None,
            market_metadata=getattr(market, "market_metadata", None),  # #9348
            llm_sport_category=getattr(market, "llm_sport_category", None),  # #8814
        ) for market in markets
    ]
    return current, _blend_group_for_refs(refs, outcomes_by_market)


async def _retire_unbacked_blend_source(
    session, anchor, blend_group, stats, *, settled_only=False,
) -> bool:
    """Drop a stored source leg no admissible market in the group can back (#5031).

    THE GATE THAT ONLY REFUSES TO WRITE FREEZES THE OLD VALUE. `#5031`'s gate
    stops a Polymarket Exact Score row from being stamped as the match winner,
    and by itself that would have been the smaller half of a fix: the number the
    derivative wrote LAST time is already in `win_probability_sources`, the page
    renders that column and not this task, and a writer that returns None
    changes nothing on it. Measured on production 2026-09-11 04:20Z, before this
    existed: seven live events held a Polymarket leg written by a derivative
    whose group holds no winner market at all, and three of them were already
    frozen — the derivative had stopped resolving, so nothing would ever have
    overwritten them. Event 15301219 sat at **0.070** from an Exact Score
    `2 - 2` leg while Kalshi read 0.705 on the same match.

    This is not a new invariant, it is #1163's with the definition of "backing"
    corrected. That rule says a PM source key may only stand while a linked
    market of that source backs it, and it counts rows. A group of nothing but
    Player Props satisfies the count and backs nothing: the source has no
    opinion about the winner to hold. So the count handed to the same pure
    `prune_blend_source` is the count of markets ADMITTED TO SPEAK, and the two
    failure modes are kept apart by `count_admissible_speakers` — structural
    silence retires, a merely unpriced winner market does not (see its
    docstring; retiring on the transient case would twitch the hero by a whole
    source weight every fifteen minutes).

    A SETTLED BOOK IS THE SECOND STRUCTURAL SILENCE (#5548). Counting speakers
    catches the group that holds nothing but Player Props; it cannot catch the
    group whose winner market still EXISTS and has simply stopped being able to
    answer. Polymarket collapses a settled container to its winning outcome
    alone, which keeps the bare-matchup title that admits it and loses the second
    side that prices it, so the count stays 1 and the reading stays None forever.
    Measured on production 2026-09-12 08:2xZ: seven completed games held a frozen
    Polymarket leg in exactly this shape (15309667 publishing 0.069 for the
    Giants after Polymarket had settled the game to the Padres), and across all
    430 scheduled/live events carrying a Polymarket leg the new arm retires 11 —
    every one a US Open match already played whose markets are all `resolved`.
    `admissible_speakers_are_all_settled` is that arm; its abstentions are what
    keep the transient case out.

    Returns True when a leg was retired. Core `update()` for the JSONB write
    (gotcha #4), and the commit is this function's because the caller returns
    before reaching its own.
    """
    from app.models.models import Event

    # The passed group is only a candidate, never authority for deletion.
    # Every normal exit after the lock commits promptly: a refused retirement
    # must not hold this game's price writer behind work on the next game.
    current, blend_group = await _lock_current_retirement_group(
        session, anchor.event_id, anchor.source, settled_only=settled_only,
    )
    if current is None:
        await session.commit()
        return False
    if settled_only and not admissible_speakers_are_settled_without_result(blend_group):
        await session.commit()
        return False
    if _compute_source_home_probability(
        blend_group, current.home_team_name, current.away_team_name,
    ) is not None:
        await session.commit()
        return False

    # TWO WAYS A SOURCE FALLS PERMANENTLY SILENT, and only the first was caught.
    # Zero admissible speakers is structural silence (#5031). A group whose every
    # admissible speaker is a SETTLED book is structural silence too (#5548): the
    # settled container is still admissible by title, so the count is non-zero,
    # but no route through `find_moneyline_outcome` can price a side and none ever
    # will again. Both are permanent; the transient case this must not touch — an
    # admissible winner market that is merely unpriced right now — is excluded by
    # `_is_settled_book` requiring every outcome to be priced AND terminal.
    #
    # A BOOK NOBODY HAS LOOKED AT SINCE KICKOFF IS THE THIRD (#4854), and it
    # arrives here already counted as the first: the observation clause lives in
    # `admissible_as_blend_speaker`, so such a group reaches this line with zero
    # speakers. It has to be asked apart — see the funnel keys below — because a
    # new cause folded into an old counter reads as a spike in the old one.
    speakers = count_admissible_speakers(blend_group)
    settled_book = admissible_speakers_are_all_settled(blend_group)
    unobserved = admissible_speakers_are_unobserved_since_kickoff(blend_group)
    # A SETTLED MARKET ON A GAME WITH NO RESULT IS THE FOURTH (#5820), and like
    # the third it arrives here already counted as the first — the clause lives
    # in `admissible_as_blend_speaker`, so the group reaches this line with zero
    # speakers. Asked apart for the reason the other three are: a new cause
    # folded into an old counter reads as a spike in the old one, and the reach
    # of each is measured separately.
    settled_no_result = admissible_speakers_are_settled_without_result(blend_group)
    # A BOOK WHOSE OUTCOME NAMES CAN NEVER PRICE A SIDE IS THE FIFTH (#6642),
    # and it is the first that is neither price- nor status-shaped, which is why
    # none of the four above can see it. Polymarket links a soccer fixture a
    # container titled with the bare matchup whose only outcome is
    # `Draw (DPR Korea vs. Japan)`: admissible by title, not settled, observed
    # this hour — and unreadable, because #6604 correctly stopped the draw's
    # price being handed back as the home side's. The writer went quiet and the
    # stored number stayed, so `/events/15312330` printed 26 % for DPR Korea
    # (the draw's price) over a chart drawn from it. Measured 2026-09-17: 45 of
    # 553 events holding a Polymarket leg, every one of them this cause; 0 of
    # 312 Kalshi ones. Permanence comes from asking the real resolver again with
    # the prices held mid-band — see the predicate's docstring.
    unpriceable = admissible_speakers_can_never_price_a_side(
        blend_group, current.home_team_name, current.away_team_name
    )
    if speakers > 0 and not settled_book and not unpriceable:
        await session.commit()
        return False

    new_wps, changed = prune_blend_source(current.win_probability_sources, anchor.source, 0)
    if not changed:
        await session.commit()
        return False

    await session.execute(
        update(Event)
        .where(Event.id == anchor.event_id)
        .values(win_probability_sources=new_wps)
    )
    await session.commit()
    funnel = stats.setdefault("funnel", {})
    # Counted apart so the funnel says WHICH silence retired the leg. Folding
    # #5548 into #5031's counter would make a new cause look like a spike in an
    # old one, and the two need separate reach measurements.
    if speakers > 0 and settled_book:
        funnel_key = "blend_source_retired_settled_book"
    elif speakers > 0:
        # #6642. Reached only via the `unpriceable` arm above — a group with
        # speakers that is not a settled book gets here no other way — and
        # counted apart from the settled-book arm it now shares a branch with,
        # for the reason every other cause here is counted apart: a new cause
        # folded into an old counter reads as a spike in the old one.
        funnel_key = "blend_source_retired_no_name_can_price"
    elif settled_no_result:
        # Asked BEFORE the kickoff clause because the two can both be true of
        # one group — a book settled hours ago is also a book nobody has looked
        # at since kickoff — and settlement is the stronger statement: it says
        # the price will never move again, where the observation clause only
        # says it has not lately.
        funnel_key = "blend_source_retired_settled_without_result"
    elif unobserved:
        funnel_key = "blend_source_retired_unobserved_since_kickoff"
    else:
        funnel_key = "blend_source_retired_no_winner_market"
    funnel[funnel_key] = funnel.get(funnel_key, 0) + 1
    logger.info(
        "Retired %s blend leg on event %s — %s (%d linked markets)",
        anchor.source,
        anchor.event_id,
        # KEYED OFF THE FUNNEL KEY, not re-derived from the flags beside it
        # (#6642). The nested ternary this replaces had to restate every
        # condition a second time, so a fifth cause meant editing the same
        # branch twice and the sentence was free to end up describing a
        # different silence from the counter it was logged next to.
        _RETIREMENT_CAUSE_SENTENCES[funnel_key],
        len(blend_group),
    )
    return True


#: #8910 — the most contributor clocks one refusal line prints per side. A
#: reading is one row, or two on a devig; the cap only keeps a malformed basis
#: from turning one refusal into a wall of log.
_STALE_REFUSAL_LOG_ROWS = 4


def _render_observation_basis(basis) -> str:
    """``row@ISO`` per contributor, sorted by row id, capped; ``-`` when absent."""
    if not isinstance(basis, dict) or not basis:
        return "-"
    parts = []
    for key in sorted(basis, key=str)[:_STALE_REFUSAL_LOG_ROWS]:
        seen = basis[key]
        try:
            when = datetime.fromtimestamp(float(seen), tz=timezone.utc).isoformat()
        except (TypeError, ValueError, OverflowError, OSError):
            when = "?"
        parts.append(f"{key}@{when}")
    if len(basis) > _STALE_REFUSAL_LOG_ROWS:
        parts.append(f"+{len(basis) - _STALE_REFUSAL_LOG_ROWS}")
    return ",".join(parts)


def _log_stale_reading_refusal(
    writer: str,
    event_id,
    source: str,
    *,
    home_prob,
    basis,
    stored_sources,
) -> None:
    """One event-attributed line per refused reading (#8910).

    `stale_readings_refused` is an aggregate, and on the WebSocket lane it also
    counts a row deleted mid-batch, so a count above zero never proved WHICH
    game was protected from WHICH older price. This line is that receipt for the
    poll and the matcher: the writer, the event, the source, the HOME-oriented
    probability it would have stamped (``rejected_home_prob``) against the stored
    one (``stored_home_prob``), and — per contributing row — when THIS reading
    saw the row against when the stored entry's writer saw it.

    The stored side is read through `stored_observation_basis`, the guard's own
    validated binding: the basis, and the value it dates, only while
    ``observed_value`` still equals ``value``. Never ``updated_at`` (a
    publication time — comparing it with an observation is how the first cut of
    this guard refused a newer reading) and never the whole sources map. An
    unbound or absent basis means the guard abstained and nothing is logged; if
    one reaches here anyway the stored side prints ``-``.

    Logging only. It reads values the caller already holds, and it can never
    raise into the refusal branch it sits in — the commit that releases the row
    lock comes next and must not be skipped by a receipt.
    """
    try:
        from app.utils.aggregation import stored_observation_basis

        stored_basis = stored_observation_basis(stored_sources, source) or {}
        rejected = basis if isinstance(basis, dict) else {}
        # Bound: the validated basis exists only while observed_value == value.
        stored_home_prob = (
            stored_sources[source]["value"] if stored_basis else None
        )
        regressed = sorted(
            (
                key for key, seen in rejected.items()
                if key in stored_basis and float(seen) < stored_basis[key]
            ),
            key=str,
        )
        lag = max(
            (stored_basis[key] - float(rejected[key]) for key in regressed),
            default=None,
        )
        logger.info(
            "stale-reading-refused writer=%s event=%s source=%s "
            "rejected_home_prob=%s stored_home_prob=%s rejected_observed=%s "
            "stored_observed=%s regressed_rows=%s max_observation_lag_s=%s",
            writer, event_id, source, home_prob,
            "-" if stored_home_prob is None else stored_home_prob,
            _render_observation_basis(rejected),
            _render_observation_basis(stored_basis),
            ",".join(regressed[:_STALE_REFUSAL_LOG_ROWS]) or "-",
            "-" if lag is None else f"{lag:.3f}",
        )
    except Exception as e:  # noqa: BLE001 — a receipt never breaks a refusal
        logger.warning(
            "stale-reading-refused writer=%s event=%s source=%s receipt failed: %s",
            writer, event_id, source, type(e).__name__,
        )


async def _phase2_persist_group_reading(
    session,
    group,
    stats: dict,
    *,
    write_snapshot: bool = True,
) -> int | None:
    """Persist ONE (event, source) group's blend reading. Returns the speaker's id.

    ONE DECISION, THREE WRITERS. `compute_source_home_probability` was extracted
    into `app/utils/live_blend.py` (Q460) so the 120-second poll and the
    WebSocket fast lane could not drift into two opinions of one number. This
    task — the 15-minute matcher — was the writer left behind. It kept its own
    inline copy of the arithmetic, and that copy asked the group's PRIMARY
    market and no other row.

    CERT-767 measured what that costs on the exact-head reproduction: the
    repaired shared helper reads the match-winner child at id 9 and answers
    0.62, while this writer still chose the empty parent at id 1 and wrote
    nothing at all. That matters more than it sounds, because this is the writer
    that stamps `win_probability_sources` for every SCHEDULED event — the poll
    only reaches live events and the three hours before commence. So on
    production the fixed helper was reachable for four live matches and the
    source stayed blank on the twenty-five scheduled ones the repair was for.

    So the reading is the shared one now, and the whole GROUP is what gets
    asked. The caller still computes the primary itself and still runs the two
    Kalshi unlink arms on it, deliberately: those are decisions about that row's
    LINK, not about what the source says, and they keep running exactly where
    they run today.

    ``write_snapshot=False`` is the completed-catch-up's setting — see
    `_phase2b_completed_catchup` for why a settled event gets the blend key but
    never a new point on the chart.
    """
    from app.models.models import Event, FuturesOutcome
    from app.tasks.snapshots import _create_or_update_win_prob_snapshot
    from app.utils.aggregation import (
        observation_basis,
        oldest_observation_time,
        reading_regresses_stored_observation,
        stamp_source_reading,
    )
    from app.utils.nonvenue_live_push import (
        publish_committed_nonvenue_frames,
        queue_committed_rest_frame,
        rest_stamp_returning,
    )

    refs = [ref for ref in (group or [])]
    if not refs:
        return None
    anchor = refs[0]

    # One query for the whole group. The previous shape was one query for the
    # primary plus one per sibling on the devig path, so asking every row is not
    # a new round trip — it is fewer.
    outcome_rows = await session.execute(
        select(FuturesOutcome)
        .where(FuturesOutcome.market_id.in_([ref.market_id for ref in refs]))
        .order_by(FuturesOutcome.rank)
    )
    outcomes_by_market: dict[int, list] = {}
    for outcome_row in outcome_rows.scalars().all():
        outcomes_by_market.setdefault(outcome_row.market_id, []).append(outcome_row)

    blend_group = _blend_group_for_refs(refs, outcomes_by_market)
    reading = _compute_source_home_probability(
        blend_group, anchor.home_team_name, anchor.away_team_name,
    )
    if reading is None:
        await _retire_unbacked_blend_source(session, anchor, blend_group, stats)
        return None

    outcome = reading.outcome
    yes_prob = reading.yes_probability
    home_prob = await _orient_blend_reading(
        session, anchor.event_id, reading, anchor.source,
    )
    away_prob, draw_prob = _second_slot(reading, home_prob)

    # #8910 (F1/F2 of the other-writers review). This writer derives from the
    # rows it loaded above, then orients and snapshots before it writes; the
    # WebSocket lane can flush a goal and stamp it anywhere in that window.
    # Unlocked, the column read below saw the socket's post-goal entry and the
    # whole-column write put the pre-goal price back over it (0.77 over 0.035,
    # dated older) — or, read before the socket committed, erased a sibling
    # source the socket stamped in the gap. So the poll's shape: read the
    # column FOR UPDATE before the chart point (event row before snapshot, the
    # order every writer of this row takes), refuse a reading that saw any of
    # its rows earlier than the stored one did, and commit on refusal so the
    # lock is never carried into the next group.
    _pm_r = await session.execute(
        select(Event.win_probability_sources)
        .where(Event.id == anchor.event_id)
        .with_for_update()
    )
    stored_sources = _pm_r.scalar_one_or_none()
    basis = observation_basis(reading.contributing_outcomes or (reading.outcome,))
    if reading_regresses_stored_observation(stored_sources, anchor.source, basis):
        stats["stale_readings_refused"] = stats.get("stale_readings_refused", 0) + 1
        _log_stale_reading_refusal(
            "matcher", anchor.event_id, anchor.source,
            home_prob=round(home_prob, 4), basis=basis, stored_sources=stored_sources,
        )
        await session.commit()
        return None

    if write_snapshot:
        snapshot, is_new = await _create_or_update_win_prob_snapshot(
            session,
            event_id=anchor.event_id,
            source=anchor.source,
            home_win_probability=round(home_prob, 4),
            away_win_probability=round(away_prob, 4),
            draw_probability=None if draw_prob is None else round(draw_prob, 4),
            is_completed=bool(getattr(anchor, "event_has_result", False)),
            commence_time=getattr(anchor, "event_commence_time", None),
            game_state={
                # `reading.market`, NOT the group's primary. The primary is only
                # the row picked to iterate once per (event, source); since the
                # blend now falls through the group until a market can speak, it
                # is not always the row the number came from, and "why did the
                # blend say that" has to name the one that said it.
                "market_name": reading.market.name,
                "market_id": reading.market.id,
                "outcome_name": outcome.name,
                "yes_probability": yes_prob,
                "yes_bid": float(outcome.current_yes_bid) if outcome.current_yes_bid else None,
                "yes_ask": float(outcome.current_yes_ask) if outcome.current_yes_ask else None,
            },
        )
        if is_new:
            session.add(snapshot)
            stats["snapshots_written"] += 1
        else:
            stats["snapshots_deduped"] += 1

    # #1829: value + write time (a linked market can stop updating long before
    # anything notices it has).
    #
    # #4028: and when it does, THIS writer is the one that hides it. This task
    # runs every 15 minutes over rows it already has; it re-derives a number, it
    # does not re-observe a venue. Defaulting `stamp_source_reading`'s own `now`
    # here therefore declared a frozen price fresh every quarter hour, and since
    # the hero's decay is relative to the freshest stamp ON THE SAME EVENT, the
    # ghost's heartbeat decayed the real sportsbook instead of itself. So stamp
    # the ORIGINATING outcome's observation time — `reading.outcome`, the row the
    # number actually came from — and on a devig, from EVERY row that moved it
    # (CERT-2745): the published figure is the mean of two separately-fetched
    # markets, so the oldest contributor dates it. Not the group's primary
    # either way (CERT-767's lesson). A
    # healthy poll leaves `last_updated` at ~now, so this is inert on every live
    # source and only ever bites the dead ones. `None` = the row cannot say, and
    # then this writer's own clock is the honest answer, exactly as before.
    # CU-4 (#5311): the record naming the market that spoke rides with the
    # value. `reading.eligibility` is minted by the gate that admitted the
    # speaker, so this writer cannot assert an admission the gate did not make —
    # the same reason `game_state` above uses `reading.market` and not the
    # group's primary.
    _pm_wps = stamp_source_reading(
        stored_sources,
        anchor.source,
        round(home_prob, 4),
        now=oldest_observation_time(
            reading.contributing_outcomes or (reading.outcome,)
        ),
        eligibility=reading.eligibility,
        observed_basis=basis,
        away_value=None if draw_prob is None else round(away_prob, 4),
        draw_value=None if draw_prob is None else round(draw_prob, 4),
    )
    # #10090 item 4: as the two-minute poll's stamp, published once committed.
    written = await session.execute(
        update(Event)
        .where(Event.id == anchor.event_id)
        .values(win_probability_sources=_pm_wps)
        .returning(*rest_stamp_returning())
        .execution_options(synchronize_session="evaluate")
    )
    queue_committed_rest_frame(
        session, written, writer="matcher", event_id=anchor.event_id,
        source=anchor.source, value=round(home_prob, 4),
    )

    # Commit per group to avoid deadlocks with the live polling task.
    await session.commit()
    await publish_committed_nonvenue_frames(session)
    return reading.market.id


async def _phase2b_completed_catchup(session, now, stats, time_remaining_fn) -> int:
    """Fill the blend key on completed events Phase 2's 24-hour window aged past.

    WHY THERE HAS TO BE ONE. Phase 2 admits a completed event only for its first
    24 hours, and the live poll never admits one at all. Both are right: a
    prediction-market price polled after the whistle stretches the OddsChart past
    the real game boundary, which is the "prediction market bleed" bug (0t-1).
    But the two windows together mean a group whose reading was VETOED while the
    game was on gets no second chance once the game ends — the repair above heals
    the live and scheduled cohorts and cannot reach the settled one. Measured on
    production 2026-09-02: US Open event 15298238 (completed 08-31) holds a
    readable Polymarket winner at 0.165 and a blank `win_probability_sources`,
    and nothing that runs today will ever ask it.

    WHY IT IS SAFE TO ANSWER NOW, in three properties this function must keep:

    1. NO SNAPSHOT. It writes the blend key only, never a `win_prob_snapshots`
       row, so the chart's completed journey is byte-for-byte what it is today
       and 0t-1 stays fixed. `write_snapshot=False` is that promise.
    2. HOLES ONLY. The candidate query demands the source key be ABSENT. It can
       therefore add a reading where the source said nothing; it can never move
       a number the user is already being shown, which is the same
       strictly-additive property the helper repair itself has.
    3. BOUNDED AT BOTH ENDS. `_PHASE2B_AGE_FLOOR_DAYS` and
       `_PHASE2B_EVENTS_PER_SOURCE`, plus the task's own clock. It shares a
       15-minute task with a link pass and a backfill and must never be the
       reason either is skipped.

    IT ROTATES, AND THAT IS NOT A DETAIL. Property 2 has a sharp edge: a
    candidate that the shared helper legitimately REFUSES never gets a key, so
    it never leaves the candidate set. A plain oldest-first `LIMIT 75` therefore
    re-selects the same refused page every fifteen minutes, forever, and the
    sweep advances zero rows. That is not a hypothesis — the first production
    page of this exact query is 75 Brazilian lower-division rows whose own
    `away_team_name` is `... - Halftime Result`, none of which will ever
    resolve. So the page start is a Redis cursor on `commence_time`, advanced
    past each page and WRAPPED to the floor when the scan runs dry. Refused rows
    cost one rotation, not the whole sweep. Restarting from the floor on a lost
    key is safe: every write here is a no-op on a row that already has the key.

    It does NOT unlink. Phase 2's two date arms exist to repair a live link
    before it writes; this pass reads settled rows and repairs nothing, so
    handing it a destructive verb would give an old, low-signal population power
    over the linkage table. Raw `text()` with `jsonb_exists` and a correlated
    EXISTS mirrors `_cleanup_orphaned_blend_sources` — the ORM's `select()
    .exists()` correlation is unreliable on this shape in this file.
    """
    from app.models.models import FuturesMarket

    filled = 0
    stats["funnel"].setdefault("phase2b_events_scanned", 0)
    stats["funnel"].setdefault("phase2b_sources_filled", 0)
    stats["funnel"].setdefault("phase2b_budget_stopped", False)
    stats["funnel"].setdefault("phase2b_wrapped", 0)

    recent_cutoff = now - timedelta(hours=24)
    age_floor = now - timedelta(days=_PHASE2B_AGE_FLOOR_DAYS)

    # A catch-up whose cursor is gone is a catch-up that pins on its first page,
    # so it declines to run rather than pretending to sweep (gotcha #53 — the
    # zero-yield case is recorded, not silent).
    try:
        from app.tasks.redis_state import get_redis_client

        redis_client = get_redis_client()
    except Exception as e:  # noqa: BLE001 — Redis down must not stop the beat
        stats["funnel"]["phase2b_cursor_unavailable"] = str(e)[:80]
        return 0

    for source in ("kalshi", "polymarket"):
        if time_remaining_fn() < 90:
            stats["funnel"]["phase2b_budget_stopped"] = True
            break

        cursor_key = f"{_PHASE2B_CURSOR_KEY_PREFIX}{source}"
        try:
            raw_cursor = redis_client.get(cursor_key)
        except Exception as e:  # noqa: BLE001
            stats["funnel"]["phase2b_cursor_unavailable"] = str(e)[:80]
            return filled
        if isinstance(raw_cursor, bytes):
            raw_cursor = raw_cursor.decode()
        cursor = age_floor
        if raw_cursor:
            try:
                parsed = datetime.fromisoformat(raw_cursor)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                # Clamp: a cursor left behind by a longer floor must not send the
                # scan back over ground the floor has since retired.
                cursor = max(parsed, age_floor)
            except ValueError:
                cursor = age_floor

        candidates = (
            await session.execute(
                text(
                    "SELECT e.id, e.home_team_name, e.away_team_name, e.commence_time "
                    "FROM events e "
                    "WHERE e.status IN ('completed', 'closed') "
                    "AND e.commence_time < :recent AND e.commence_time >= :floor "
                    "AND e.commence_time > :cursor "
                    "AND (e.win_probability_sources IS NULL "
                    "     OR NOT jsonb_exists(e.win_probability_sources, :source)) "
                    "AND EXISTS (SELECT 1 FROM futures_markets fm "
                    "WHERE fm.event_id = e.id AND fm.source = :source) "
                    "ORDER BY e.commence_time ASC LIMIT :lim"
                ),
                {
                    "recent": recent_cutoff,
                    "floor": age_floor,
                    "cursor": cursor,
                    "source": source,
                    "lim": _PHASE2B_EVENTS_PER_SOURCE,
                },
            )
        ).all()
        if not candidates:
            # Scan ran dry — wrap to the floor so the next run re-walks from the
            # oldest live row instead of sitting at the end of the population.
            try:
                redis_client.delete(cursor_key)
            except Exception:  # noqa: BLE001 — a stuck cursor self-heals next wrap
                pass
            stats["funnel"]["phase2b_wrapped"] += 1
            continue

        # Advance past this page BEFORE working it. A page that dies on the time
        # budget must not be the page the next run starts on again.
        page_end = max(row[3] for row in candidates)
        try:
            redis_client.set(cursor_key, page_end.isoformat())
        except Exception:  # noqa: BLE001
            pass

        event_names = {row[0]: (row[1], row[2]) for row in candidates}
        stats["funnel"]["phase2b_events_scanned"] += len(event_names)

        market_rows = (
            await session.execute(
                select(FuturesMarket).where(
                    FuturesMarket.event_id.in_(list(event_names)),
                    FuturesMarket.source == source,
                )
            )
        ).scalars().all()

        groups: dict[int, list[_LinkedMarketRef]] = {}
        for market_row in market_rows:
            home_name, away_name = event_names[market_row.event_id]
            groups.setdefault(market_row.event_id, []).append(
                _LinkedMarketRef(
                    market_id=market_row.id,
                    source=market_row.source,
                    external_id=market_row.external_id,
                    name=market_row.name,
                    event_id=market_row.event_id,
                    event_commence_time=None,
                    home_team_name=home_name,
                    away_team_name=away_name,
                    status=market_row.status,
                    market_metadata=getattr(market_row, "market_metadata", None),  # #9348
                    llm_sport_category=getattr(market_row, "llm_sport_category", None),  # #8814
                    # #5820 ABSTAINS HERE, ON PURPOSE. This scan's candidate
                    # predicate is `e.status IN ('completed','closed')` — every
                    # event it touches is a finished game whose blend key is
                    # MISSING, and the settled price is precisely the number it
                    # exists to write ("settled means settled"). Arming the
                    # clause here would turn the catch-up into a no-op for its
                    # whole population. None is the tri-state's "not measured",
                    # and this query does not read `completed_at`; on the 7-day
                    # window every `status='completed'` event carried one, so
                    # the two agree and nothing is being papered over.
                    event_has_result=None,
                )
            )

        for event_id, group in groups.items():
            if time_remaining_fn() < 60:
                stats["funnel"]["phase2b_budget_stopped"] = True
                break
            try:
                spoke = await _phase2_persist_group_reading(
                    session, group, stats, write_snapshot=False,
                )
            except Exception as e:
                await session.rollback()
                stats["errors"].append(f"phase2b_{event_id}: {str(e)[:100]}")
                continue
            if spoke is not None:
                filled += 1

    stats["funnel"]["phase2b_sources_filled"] += filled
    return filled


# Phase 2c bounds (#5820). Both ends (gotcha #41): the floor stops the scan
# walking backwards forever into games nobody opens, and the page size plus the
# page ceiling stop one sweep spending a 15-minute task's clock.
#
# IT PAGES WITHIN THE RUN, and that is not a nicety. Measured on production
# 2026-09-13 06:4xZ, the screen returns **915 Kalshi and 197 Polymarket**
# candidates — a single 300-row page would bind on the first run, and because a
# candidate the decision legitimately REFUSES never leaves the population, the
# same oldest 300 would be re-read every quarter hour and the tail would never
# be reached. An in-run cursor on `(commence_time, id)` costs no cross-run state
# (no Redis, nothing to lose or clamp) and cannot pin: each page starts where
# the last one ended. The population then converges, because every row the sweep
# retires drops out of the screen — steady state is the refusals alone.
#
# `phase2c_ceiling_hit` is the alarm for the case the ceiling still binds
# (gotcha #53 — the truncated case is loud, not silent).
_PHASE2C_AGE_FLOOR_DAYS = 7
_PHASE2C_EVENTS_PER_PAGE = 300
_PHASE2C_MAX_PAGES_PER_SOURCE = 6

# The candidate screen. Module-level so a test can read the same object the task
# executes rather than a retyped copy of it.
#
# THE SETTLED ARM IS BOUND FROM `ASSIGNED_SETTLED_STATUSES`, NOT TYPED HERE, and
# its second half mirrors the predicate's second half: `market_assigned_settled`
# is status OR grade, because Kalshi leaves settled markets `status='open'`
# (gotcha #33) and only `is_winner` says so. This SQL is a SCREEN and the Python
# predicate is the decision — every row it admits is re-asked through
# `admissible_as_blend_speaker`, so the screen can only ever cost reach, never
# add it. `test_the_screen_cannot_drift_from_the_predicate` binds the two.
_PHASE2C_CANDIDATE_SQL = text(
    "SELECT e.id, e.home_team_name, e.away_team_name, e.commence_time "
    "FROM events e "
    "WHERE e.completed_at IS NULL "
    "AND e.commence_time >= :floor AND e.commence_time <= :now "
    "AND (e.commence_time, e.id) > (:cursor_time, :cursor_id) "
    "AND jsonb_exists(e.win_probability_sources, :source) "
    "AND EXISTS (SELECT 1 FROM futures_markets fm "
    "            WHERE fm.event_id = e.id AND fm.source = :source "
    "              AND (LOWER(fm.status) IN :settled_statuses "
    "                   OR EXISTS (SELECT 1 FROM futures_outcomes fo "
    "                              WHERE fo.market_id = fm.id "
    "                                AND fo.is_winner IS TRUE))) "
    # `id` rides the ORDER BY and the cursor because `commence_time` is not
    # unique — 30 fixtures can share a kickoff minute, and a cursor on the
    # timestamp alone either re-reads them or steps over them.
    "ORDER BY e.commence_time ASC, e.id ASC LIMIT :lim"
).bindparams(bindparam("settled_statuses", expanding=True))


async def _phase2c_settled_speaker_sweep(session, now, stats, time_remaining_fn) -> int:
    """Reach the resultless events Phase 2 never selects, and retire there (#5820).

    WHY THE CLAUSE ALONE WAS NOT THE FIX (CERT-2787). The settled-speaker clause
    lives in `admissible_as_blend_speaker`, and on this task it is only ever
    asked about rows Phase 2 selected. Phase 2 selects
    `status IN ('scheduled','live')` plus completed/closed inside 24 hours — and
    the population the clause exists for is none of those. Measured on
    production 2026-09-13 05:16Z: of the 150 resultless events publishing a
    settled speaker, **144 are `suspended`**, including the issue's own specimen
    `/events/15310861` (Liu vs Blinkova, hero 99% – 1% over "No result
    reported"). The other live writer cannot rescue them either: the WebSocket
    fast lane recomputes only after a price batch, and a settled book is
    entitled never to tick again. So the leg could sit at 0.99 forever while
    every gate in the stack agreed it was inadmissible.

    IT DOES NOT ASK FOR A STATUS, AND THAT IS THE REPAIR. A status allowlist is
    what produced the gap; writing a second one with `suspended` bolted on would
    leave the next vocabulary value out in exactly the same way. The reader's
    condition is `completed_at IS NULL` — no result reported — so that is the
    condition the scan uses, and `events.status` is not consulted at all.

    FOUR PROPERTIES, and each is a test below:

    1. STRICTLY SUBTRACTIVE. It calls `_retire_unbacked_blend_source` and
       nothing else: no reading is computed, no `win_prob_snapshots` row is
       written, no link is touched. It can remove a stored leg its own gate
       refuses; it cannot add or move a number, which is why it is safe to run
       over a population Phase 2 deliberately excludes (the "prediction market
       bleed" boundary, 0t-1, is a rule about writing prices after the whistle).
    2. ITS REACH IS ONE CAUSE. `admissible_speakers_are_settled_without_result`
       gates every retirement, so this sweep retires only what #5820 named. The
       other three silences — #5031's group of Player Props, #5548's settled
       book, #4854's unobserved book — keep exactly the reach they have today;
       refs are built with `event_commence_time=None` so the kickoff clause
       abstains here rather than quietly acquiring the suspended cohort.
    3. IDEMPOTENT AND SELF-DRAINING. The screen demands the source key be
       PRESENT, so a retired event leaves the population on the next pass and a
       second run of the same page is a no-op. A refused candidate stays, costs
       one in-memory decision, and is bounded by the cap above.
    4. BOUNDED AT BOTH ENDS, plus the task's own clock, and it never unlinks —
       the destructive Phase 2 population is not widened by one row to get this
       reach.

    Returns the number of legs retired.
    """
    from app.utils.settledness import ASSIGNED_SETTLED_STATUSES

    funnel = stats.setdefault("funnel", {})
    funnel.setdefault("phase2c_events_scanned", 0)
    funnel.setdefault("phase2c_sources_retired", 0)
    funnel.setdefault("phase2c_budget_stopped", False)
    funnel.setdefault("phase2c_ceiling_hit", False)
    # The retirement counts the CAUSE, and Phase 2 can retire for the same
    # cause earlier in the same run. So this pass's own number is a difference,
    # not a read: taken before, taken after, subtracted.
    retired_before = funnel.get("blend_source_retired_settled_without_result", 0)

    age_floor = now - timedelta(days=_PHASE2C_AGE_FLOOR_DAYS)

    for source in ("kalshi", "polymarket"):
        # The in-run cursor. Seeded at the floor so the first page is the
        # oldest row inside it (gotcha #41: oldest-first WITHIN a floor), and
        # advanced past each page so no page can be read twice or skipped.
        # The floor is therefore stated twice — here and in the `:floor`
        # predicate — and measured: widening either ALONE changes no verdict,
        # widening both retires the 10-day row the gate is supposed to leave.
        # Keep both; the predicate is what a reader of the SQL sees.
        cursor_time, cursor_id = age_floor, -1
        for page in range(_PHASE2C_MAX_PAGES_PER_SOURCE):
            if time_remaining_fn() < 60:
                funnel["phase2c_budget_stopped"] = True
                break

            candidates = (
                await session.execute(
                    _PHASE2C_CANDIDATE_SQL,
                    {
                        "floor": age_floor,
                        # Kickoff passed. A market that settles before its event
                        # starts is a different defect with a different owner
                        # (#5771's pre-kickoff withdrawal), and this scan must
                        # not be a second writer on it.
                        "now": now,
                        "cursor_time": cursor_time,
                        "cursor_id": cursor_id,
                        "source": source,
                        "settled_statuses": sorted(ASSIGNED_SETTLED_STATUSES),
                        "lim": _PHASE2C_EVENTS_PER_PAGE,
                    },
                )
            ).all()
            if not candidates:
                break
            cursor_time, cursor_id = candidates[-1][3], candidates[-1][0]
            if (
                len(candidates) == _PHASE2C_EVENTS_PER_PAGE
                and page == _PHASE2C_MAX_PAGES_PER_SOURCE - 1
            ):
                # A full LAST page is the only shape that means rows were left
                # behind. A full page anywhere else is just a full page.
                funnel["phase2c_ceiling_hit"] = True

            await _phase2c_decide_page(
                session, source, candidates, stats, time_remaining_fn
            )

    retired = (
        funnel.get("blend_source_retired_settled_without_result", 0) - retired_before
    )
    funnel["phase2c_sources_retired"] += retired
    return retired


async def _phase2c_decide_page(
    session, source, candidates, stats, time_remaining_fn
) -> None:
    """One page of #5820 candidates: group, ask the shared gate, retire."""
    from app.models.models import FuturesMarket, FuturesOutcome

    funnel = stats.setdefault("funnel", {})
    event_names = {row[0]: (row[1], row[2]) for row in candidates}
    funnel["phase2c_events_scanned"] = (
        funnel.get("phase2c_events_scanned", 0) + len(event_names)
    )

    market_rows = (
        await session.execute(
            select(FuturesMarket).where(
                FuturesMarket.event_id.in_(list(event_names)),
                FuturesMarket.source == source,
            )
        )
    ).scalars().all()
    if not market_rows:
        return

    # One outcome query for the whole page. The grade arm of
    # `market_assigned_settled` reads these rows, and the admission gate is a
    # pure function that may not touch a lazy relationship on the write path
    # (MissingGreenlet), so they are fetched here and passed.
    #
    # 🔴 COLUMNS, NOT ENTITIES — gotcha #6, and CERT-2789 caught it here.
    #
    # This page is fetched ONCE and then walked event by event, and one event's
    # retirement error rolls the session back. An async rollback EXPIRES every
    # ORM object in the session, so on the shipped entity version the surviving
    # `FuturesOutcome` instances in this dict went stale mid-page: the very next
    # candidate's `getattr(o, "is_winner")` would fire a lazy refresh, raise
    # MissingGreenlet from `_blend_group_for_refs` — which is called OUTSIDE the
    # per-event `try` — and abort the whole page. One stable bad row would then
    # pin every later cohort behind it, and the gotcha-#33 `status='open'`
    # candidates this sweep exists to reach sort late.
    #
    # The sibling site in `_phase2_persist_group_reading` has no such exposure
    # for a reason that does not transfer: it queries per GROUP, inside the
    # group's own scope, so a rollback is always followed by a fresh fetch. This
    # one batches a page, which is the whole point of the pager, so the rows
    # have to outlive a rollback instead.
    #
    # Selecting the TABLE hands back read-only `Row`s carrying every column,
    # detached from the session's identity map and untouched by expiry. A
    # hand-listed scalar dataclass would have worked today and rotted quietly:
    # `market_assigned_settled` reads its grade through
    # `getattr(o, "is_winner", False)` — a DEFAULTED getattr — so a field the
    # copy forgot reads as "not graded" rather than raising. Every column
    # travels, so no future clause can be starved by this copy.
    outcomes_by_market: dict[int, list] = {}
    outcome_columns = FuturesOutcome.__table__.c
    outcome_rows = (
        await session.execute(
            select(FuturesOutcome.__table__)
            .where(outcome_columns.market_id.in_([m.id for m in market_rows]))
            .order_by(outcome_columns.rank)
        )
    ).all()
    for outcome_row in outcome_rows:
        outcomes_by_market.setdefault(outcome_row.market_id, []).append(outcome_row)

    groups: dict[int, list[_LinkedMarketRef]] = {}
    for market_row in market_rows:
        home_name, away_name = event_names[market_row.event_id]
        groups.setdefault(market_row.event_id, []).append(
            _LinkedMarketRef(
                market_id=market_row.id,
                source=market_row.source,
                external_id=market_row.external_id,
                name=market_row.name,
                event_id=market_row.event_id,
                # Property 2. The one-cause gate below is what makes #4854's
                # silence unreachable from here — it demands the group speak
                # with the settled clause WITHDRAWN, which a group silenced by
                # the kickoff clause cannot do. This `None` is the second lock,
                # not the first: the screen does not read `commence_time` into
                # the ref, so the pass carries no kickoff to arm it with.
                # Measured as equivalent rather than assumed — supplying the
                # real kickoff here changes no verdict in either suite.
                event_commence_time=None,
                home_team_name=home_name,
                away_team_name=away_name,
                status=market_row.status,
                market_metadata=getattr(market_row, "market_metadata", None),  # #9348
                llm_sport_category=getattr(market_row, "llm_sport_category", None),  # #8814
                # The screen's own predicate, restated as evidence: every row
                # on this page came back because `completed_at IS NULL`.
                event_has_result=False,
            )
        )

    for event_id, refs in groups.items():
        if time_remaining_fn() < 30:
            funnel["phase2c_budget_stopped"] = True
            return
        blend_group = _blend_group_for_refs(refs, outcomes_by_market)
        if not admissible_speakers_are_settled_without_result(blend_group):
            continue
        try:
            await _retire_unbacked_blend_source(
                session, refs[0], blend_group, stats, settled_only=True,
            )
        except Exception as e:  # noqa: BLE001 — one event must not stop the sweep
            await session.rollback()
            stats.setdefault("errors", []).append(
                f"phase2c_{event_id}: {str(e)[:100]}"
            )
            continue


async def _match_prediction_markets(limit: int = 500):
    """
    Match game-level prediction markets to events and write win_prob_snapshots.

    Two phases:
    1. Link: Find unlinked game-level markets and match to events (set event_id)
    2. Snapshot: For all linked markets, write current probability to win_prob_snapshots
    """
    # `FuturesOutcome` and `_create_or_update_win_prob_snapshot` moved out with
    # the reading: Phase 2 no longer loads outcomes or writes snapshots inline,
    # `_phase2_persist_group_reading` does both.
    from app.models.models import (
        FuturesMarket, Event, Sport, WinProbSnapshot,
    )

    stats = {
        "markets_scanned": 0,
        "newly_linked": 0,
        "snapshots_written": 0,
        "snapshots_deduped": 0,
        # #8910: readings refused because another writer had already stored a
        # later observation of the same rows (`_phase2_persist_group_reading`).
        "stale_readings_refused": 0,
        "orphaned_snapshots_deleted": 0,
        "errors": [],
        "funnel": {
            "total_unlinked": 0,
            "not_game_level": 0,
            "no_matchup_extracted": 0,
            "game_level_detected": 0,
            "no_event_found": 0,
            "linked": 0,
            "sample_game_level_no_event": [],
            "sample_not_game_level": [],
        },
    }

    import time as _time

    # #12042: which phase grows the pass to ~1 GB (see `mark_memory`), and #14183:
    # when each phase ended, so a pass that comes near its limit says where it went.
    from app.tasks.heavy_memory_turns import mark_memory
    _task_start = _time.monotonic()

    def _mem(into: dict, phase: str) -> None:
        mark_memory(into, phase, started=_task_start)

    def _time_remaining() -> float:
        return _TIME_BUDGET_SECONDS - (_time.monotonic() - _task_start)

    now = datetime.now(timezone.utc)
    polymarket_backfill_queue = []

    from app.utils.nonvenue_live_push import rest_publication_scope

    # #10090 item 4: one Redis client for the phase-2 stamps' publications.
    async with get_task_session() as session, rest_publication_scope(session):
        # The settled sweep (#2798) runs FIRST, before anything that attempts a
        # link. It is the record of the population Pass 1 has just stopped
        # visiting, and a record of an exclusion that only gets written when
        # there is budget left over is a record that reliably goes missing on
        # exactly the busy nights it is wanted for.
        _mem(stats, "start")
        await _settled_sweep(session, stats, now, _time_remaining)
        _mem(stats, "settled_sweep")

        # Phase 1, Pass 1: Kalshi ticker scan
        logger.info("Phase 1 starting — %.0fs budget remaining", _time_remaining())
        processed_ids = await _phase1_pass1_ticker_scan(
            session, stats, now, polymarket_backfill_queue, _time_remaining,
        )
        _mem(stats, "pass1_ticker_scan")

        # Phase 1, Pass 2: General scan
        stats["funnel"]["total_unlinked"] = (
            stats["funnel"].get("ticker_scan_count", 0)
        )
        await _phase1_pass2_general_scan(
            session, stats, now, limit, processed_ids,
            polymarket_backfill_queue, _time_remaining,
        )
        stats["funnel"]["total_unlinked"] += stats["funnel"].get("general_scan_count", 0)
        _mem(stats, "pass2_general_scan")

        # Phase 1, Pass 3: the backlog sweep (#2705). Passes 1 and 2 are
        # recency-ordered and capped, so the tail of the unlinked population is
        # never attempted — that is why the 8/28 US Open wave sat at zero links
        # for four days while newer waves matched fine. This pass takes
        # never-attempted first, then oldest-receipt first, so nothing can be
        # overtaken forever. It runs the same _attempt_market path the other
        # passes do; it changes WHICH markets get tried, not HOW.
        await _phase1_pass3_backlog_scan(
            session, stats, now, processed_ids,
            polymarket_backfill_queue, _time_remaining,
        )
        _mem(stats, "pass3_backlog_scan")

        # Phase 1.5: Re-validate linked markets
        logger.info("Phase 1 done (%d scanned, %d linked) — %.0fs remaining",
                    stats["markets_scanned"], stats["newly_linked"], _time_remaining())
        # LINKLOSS-02: Phase 1.5 and Phase 2 are the only passes that can END or
        # MOVE a link that already existed, and until now they did it with no
        # record at all — which is why "did tonight's merge drop 261 links?" had
        # no answer. Each collects its receipts here and they are published
        # AFTER the commit that makes the change real (see _phase15_revalidate).
        link_changes: list[MatchReceipt] = []
        await _phase15_revalidate(
            session, stats, now, _time_remaining, link_changes,
        )

        await session.commit()
        await _flush_pass_receipts(
            session, link_changes, stats, _receipts.PHASE_PHASE15_REVALIDATE,
        )
        _mem(stats, "phase15_revalidate")

        # #944: correct Kalshi game markets that collapsed onto the last game's
        # event (commence_time = resolution date). Idempotent + write-on-change,
        # so this is both the forward-fix and the one-shot historical relink.
        stats["funnel"]["game_markets_relinked"] = await _relink_collapsed_game_markets(session)

        # Q435: converge every market on one Kalshi tennis match onto one event.
        # Runs AFTER the relink so a market this run has just moved to its
        # correct-date event is already where its segment siblings can see it.
        stats["funnel"]["kalshi_segment_reconcile"] = (
            await _reconcile_kalshi_match_segments(session)
        )
        _mem(stats, "relink_and_reconcile")

        # ── Phase 2: Write win_prob_snapshots for active linked markets ────
        #
        # Only process markets linked to scheduled/live events.
        # Completed/closed events are excluded — prediction market prices
        # after game end are stale and stretch the OddsChart past the real
        # game boundary (the "prediction market bleed" bug, 0t-1).
        #
        # Time-budgeted: skip if running low on time
        stats["funnel"].setdefault("phase2_skipped_budget", False)
        # Declared before the budget check so the flush after Phase 2b always
        # has a list to publish, including on the skipped path (an empty flush
        # is a no-op; an undefined name is a NameError in the error handler).
        phase2_link_changes: list[MatchReceipt] = []
        linked_rows = []
        if _time_remaining() < 60:
            logger.info("Skipping Phase 2 — only %.0fs remaining", _time_remaining())
            stats["funnel"]["phase2_skipped_budget"] = True
        else:
            linked_result = await session.execute(_phase2_linked_select(now))
            linked_rows = linked_result.all()
            # #12042: this load was the whole climb (212 -> 612 MB, Nov 9 22:13Z,
            # loop +3 MB). The mark stays so the narrowed load stays measured.
            _mem(stats, "phase2_load")

        # DEDUP: Kalshi creates separate binary markets per team outcome
        # (e.g., "Celtics win?" and "76ers win?" for the same game). If both
        # are linked to the same event, we want to AVERAGE their implied
        # home probabilities to cancel out vig. Pick a primary market for
        # processing (matchup extraction, ticker validation), and store all
        # sibling markets for probability averaging.
        linked_refs = [_linked_ref_from_row(row) for row in linked_rows]

        all_per_event_source: dict[tuple[int, str], list[_LinkedMarketRef]] = {}
        for market_ref in linked_refs:
            key = (market_ref.event_id, market_ref.source)
            if key not in all_per_event_source:
                all_per_event_source[key] = []
            all_per_event_source[key].append(market_ref)

        # ── Wrong-game detection: unlink Kalshi game/map markets whose ticker
        # date is far from the event's commence_time. Each of these prefixes is
        # a per-game (or per-esports-map) winner, so a different-dated ticker on
        # one event is a different match, not a prop of the same game.
        #
        # #210 Item 1e: the set now covers NCAAMB / college basketball (the
        # same-day doubleheader wrong-game class from #209) and esports (the
        # teamless tournament-dump class where different-day matches pile onto
        # one event). Only game/map WINNERS are listed — props (spread, total,
        # mention, totalmaps) legitimately share the game's date and must never
        # be date-unlinked.
        #
        # #210 Item 1d: this loop runs over EVERY linked market in EVERY group
        # (not just the dedup primary + blend-feeding tickers the Phase-2 primary
        # loop below covers), so same-day doubleheader mislinks (~5h apart) are
        # caught too. The prefix allowlist (WRONG_GAME_PREFIXES) is module-level
        # (#210 Item 1e) and combat is skipped defensively.
        #
        # Q439 (#2214): the threshold is now _ticker_date_conflicts_with_event —
        # the SAME function the link path uses, so this arm and its inverse can
        # no longer disagree. It reads the ticker's clock as US Eastern, which is
        # what it is; the previous helper read it as UTC and therefore unlinked
        # every MLB game market it was ever shown, 4h out, every run.
        stats["funnel"].setdefault("phase2_multi_game_unlinked", 0)
        for key, group in list(all_per_event_source.items()):
            if key[1] != "kalshi" or not group:
                continue

            ev_ref = group[0]
            if not ev_ref.event_commence_time:
                continue
            ec = ev_ref.event_commence_time if ev_ref.event_commence_time.tzinfo else ev_ref.event_commence_time.replace(tzinfo=timezone.utc)

            for m in list(group):
                ext = (m.external_id or "").lower()
                prefix = ext.split("-")[0] if "-" in ext else ext
                if prefix not in WRONG_GAME_PREFIXES:
                    continue
                # Combat fights are date-disambiguated by fighter names, not
                # dates — never date-unlink them (defense-in-depth; combat
                # prefixes are not in the set, but a shared token could alias).
                if is_combat_fight_ticker(m.external_id):
                    continue
                td = extract_game_date_from_ticker(m.external_id)
                if not _ticker_date_conflicts_with_event(td, ec, prefix):
                    continue
                if await _kalshi_postponed_game_carries(
                    session, m.external_id, td, ev_ref.event_id, now=now,
                ):
                    continue  # #9120: Kalshi kept a moved game's ticker
                # Report the diff from the instant the decision was made on, not
                # from the raw ticker stamp — a log line that disagrees with the
                # rule it explains is how this bug survived twelve days.
                d = ticker_start_utc(td) or (
                    td if td.tzinfo else td.replace(tzinfo=timezone.utc)
                )
                diff_hours = abs((d - ec).total_seconds()) / 3600
                logger.warning(
                    "Phase 2 wrong-game unlink: %s (date=%s) is %.0fh from event %d (date=%s) — unlinking",
                    m.external_id, d.date(), diff_hours, ev_ref.event_id, ec.date(),
                )
                await session.execute(
                    update(FuturesMarket)
                    .where(FuturesMarket.id == m.market_id)
                    .values(event_id=None)
                )
                _record_link_change(
                    phase2_link_changes, m, _receipts.PHASE_PHASE2_LINKED, now,
                ).unlink(
                    ev_ref.event_id,
                    cause="phase2_multi_game_wrong_date",
                    ticker_date=d,
                    event_commence_time=ec,
                    diff_hours=round(diff_hours, 1),
                )
                stats["funnel"]["phase2_multi_game_unlinked"] += 1
                # #1163: prune the orphaned blend source key on unlink.
                if await _prune_orphaned_blend_source(
                    session, ev_ref.event_id, m.source, exclude_market_id=m.market_id
                ):
                    stats.setdefault("phantom_blend_sources_pruned", 0)
                    stats["phantom_blend_sources_pruned"] += 1
                group[:] = [gm for gm in group if gm.market_id != m.market_id]

            await session.commit()

        # Pick the primary market per group: prefer game-winner, then lowest id.
        # Without this, a prop market with a lower id shadows the game-winner
        # and no win_prob_snapshots are written for Kalshi.
        best_per_event_source: dict[tuple[int, str], _LinkedMarketRef] = {}
        for key, group in all_per_event_source.items():
            if not group:
                continue  # Group emptied by multi-game unlink
            primary = group[0]
            for market_ref in group[1:]:
                if market_ref.is_game_winner and not primary.is_game_winner:
                    primary = market_ref
                elif primary.is_game_winner == market_ref.is_game_winner and market_ref.market_id < primary.market_id:
                    primary = market_ref
            best_per_event_source[key] = primary

        stats["phase2_markets_raw"] = len(linked_rows)
        stats["phase2_markets_deduped"] = len(best_per_event_source)

        phase2_processed = 0
        phase2_skipped_not_ml = 0
        for _es_key, market in best_per_event_source.items():
            if _time_remaining() < 60:
                logger.info("Phase 2 time budget exhausted after %d/%d markets", phase2_processed, len(linked_rows))
                break
            phase2_processed += 1
            try:
                # Only write win_prob_snapshots for moneyline/game-winner
                # markets. Props (spread, total, player stats, overtime,
                # half winner) are correctly linked for display but should
                # not contribute to the probability time-series.
                if market.source == "kalshi" and market.external_id:
                    if not feeds_win_prob_blend(market.external_id):
                        phase2_skipped_not_ml += 1
                        continue

                    # Validate ticker date matches event date. Colorado plays
                    # Cincinnati on Apr 28 AND Apr 29 — both games' markets
                    # match by team name. If the ticker date doesn't match the
                    # event's commence_time, this market is linked to the wrong
                    # event. Unlink it rather than writing bad data.
                    #
                    # Combat fights are exempt: they are disambiguated by fighter
                    # names (no same-card double-header), and their date-only
                    # ticker (e.g. 26JUL11) legitimately sits up to ~28h from the
                    # event's UTC commence (gotcha #14 — Kalshi close-time ≠ start).
                    #
                    # Q439 (#2214): decided by _ticker_date_conflicts_with_event,
                    # the same function the link path uses — the ticker's clock is
                    # US Eastern, and reading it as UTC unlinked every MLB game
                    # market on every run.
                    #
                    # Q504-b: Kalshi tennis match segments are exempt for the same
                    # reason combat fights are, and the measurement is on the
                    # record. `KXATPMATCH-26AUG30FERMUS` carries the TOURNAMENT
                    # SEGMENT's date; Fery played Musetti on 2026-09-01, 48h after
                    # the `26AUG30` in its own ticker. Every one of its five prop
                    # siblings carries that same stale date and none of them ever
                    # reaches this check — props `continue` on the
                    # `feeds_win_prob_blend` gate three lines up. So this arm fired
                    # on exactly one market per tennis match: THE WINNER, the only
                    # one that writes the blend.
                    #
                    # The result was a fight between two phases of this same task.
                    # `_reconcile_kalshi_match_segments` (Q435) adopts the winner
                    # onto the event its segment siblings already hold — an
                    # id-anchored link, ruling 048 arm A — and then, seconds later
                    # in the same run, this unlinked it again. Measured 2026-09-01
                    # 22:47Z: adopted=2 against phase2_date_unlinked=27, and 15 open
                    # ATP/WTA match-winner markets sitting unlinked beside linked
                    # prop siblings. Downstream, those 15 events hold Kalshi PROPS
                    # ONLY, so `compute_source_home_probability` returns None, the
                    # WS consumer never subscribes the winner ticker (it selects on
                    # `event_id IS NOT NULL`), and the hero's Kalshi number freezes
                    # at whatever the last transient link happened to stamp.
                    #
                    # A date test cannot adjudicate this link: the segment token
                    # already did, with the provider's own id. Declining here does
                    # not loosen the LINK path — Phase 1 still refuses these on the
                    # same predicate, and the only thing that may link them remains
                    # the id-anchored reconciler.
                    ticker_date = extract_game_date_from_ticker(market.external_id)
                    _prefix = _kalshi_prefix(market.external_id)
                    if (
                        not is_combat_fight_ticker(market.external_id)
                        and not is_kalshi_match_segment_ticker(market.external_id)
                        and _ticker_date_conflicts_with_event(
                            ticker_date, market.event_commence_time, _prefix
                        )
                        and not await _kalshi_postponed_game_carries(
                            session, market.external_id, ticker_date,
                            market.event_id, now=now,
                        )
                    ):
                        _td = ticker_start_utc(ticker_date) or (
                            ticker_date if ticker_date.tzinfo
                            else ticker_date.replace(tzinfo=timezone.utc)
                        )
                        _ec = market.event_commence_time if market.event_commence_time.tzinfo else market.event_commence_time.replace(tzinfo=timezone.utc)
                        logger.warning(
                            "Phase 2 date mismatch: %s ticker=%s event=%s (diff=%.0fh) — unlinking",
                            market.external_id, _td.date(), _ec.date(),
                            abs((_td - _ec).total_seconds()) / 3600,
                        )
                        await session.execute(
                            update(FuturesMarket)
                            .where(FuturesMarket.id == market.market_id)
                            .values(event_id=None)
                        )
                        _record_link_change(
                            phase2_link_changes, market,
                            _receipts.PHASE_PHASE2_LINKED, now,
                        ).unlink(
                            market.event_id,
                            cause="phase2_ticker_date_conflict",
                            ticker_date=_td,
                            event_commence_time=_ec,
                        )
                        # #1163: prune the orphaned blend source key on unlink
                        # (before the commit so it lands atomically).
                        if await _prune_orphaned_blend_source(
                            session, market.event_id, market.source, exclude_market_id=market.market_id
                        ):
                            stats.setdefault("phantom_blend_sources_pruned", 0)
                            stats["phantom_blend_sources_pruned"] += 1
                        await session.commit()
                        stats["funnel"].setdefault("phase2_date_unlinked", 0)
                        stats["funnel"]["phase2_date_unlinked"] += 1
                        continue

                # THE GROUP IS ASKED, NOT JUST THE PRIMARY. Everything from the
                # matchup parse to the devig used to be a second inline copy of
                # `live_blend.compute_source_home_probability`, run against this
                # one row. `market` above is only the group's PRIMARY — the row
                # picked to iterate once per (event, source) and to carry the
                # two Kalshi link arms — and for Polymarket "primary" degrades
                # to "lowest id", which is the oldest row: the event-level
                # parent and the derivative books are minted before the
                # match-winner child that holds the moneyline. When that row
                # could not speak, this writer wrote nothing and the source went
                # blank on the page (CERT-759, re-measured by CERT-767).
                #
                # The group's remaining rows are now tried too, under the shared
                # helper's admission gate, and the reading it returns names the
                # market that actually spoke.
                await _phase2_persist_group_reading(
                    session,
                    all_per_event_source.get(_es_key) or [market],
                    stats,
                )

            except Exception as e:
                err_str = str(e)
                if "deadlock" in err_str.lower():
                    await session.rollback()
                    stats["funnel"].setdefault("phase2_deadlocks", 0)
                    stats["funnel"]["phase2_deadlocks"] += 1
                else:
                    await session.rollback()
                    stats["errors"].append(f"market {market.market_id}: {err_str[:100]}")
                continue

        _mem(stats, "phase2")
        # ── Phase 2b: the completed cohort Phase 2's 24-hour window aged past ─
        # Blend key only, holes only, bounded at both ends — see the helper.
        try:
            await _phase2b_completed_catchup(
                session, now, stats, _time_remaining,
            )
        except Exception as e:
            await session.rollback()
            stats["errors"].append(f"phase2b: {str(e)[:100]}")

        # ── Phase 2c: the resultless cohort Phase 2's status list never sees ─
        # Retirement only, one cause, bounded at both ends — see the helper.
        # Runs after 2b so a leg 2b has just legitimately written on a finished
        # game is never the row this pass reads.
        try:
            await _phase2c_settled_speaker_sweep(
                session, now, stats, _time_remaining,
            )
        except Exception as e:
            await session.rollback()
            stats["errors"].append(f"phase2c: {str(e)[:100]}")
        _mem(stats, "phase2b_2c")

    # Published after the matcher's session is closed, on the receipts' own
    # session. Phase 2 commits each unlink inline, so by here every claim in the
    # list is durable and `verify_links_are_durable` re-reads it as such.
    await _flush_pass_receipts(
        None, phase2_link_changes, stats, _receipts.PHASE_PHASE2_LINKED,
    )

    stats["phase2_skipped_not_moneyline"] = phase2_skipped_not_ml

    # ── Phase 3: Backfill Polymarket price history for newly linked markets ──
    # Runs outside the main DB session to avoid holding transactions open
    # during API calls. Each backfill is independent and idempotent.
    if polymarket_backfill_queue:
        if _time_remaining() < 60:
            logger.info("Skipping Phase 3 — only %.0fs remaining", _time_remaining())
            stats["funnel"]["polymarket_backfills_skipped_budget"] = True
        else:
            stats["funnel"]["polymarket_backfills_queued"] = len(polymarket_backfill_queue)
            for market_id, event_id in polymarket_backfill_queue:
                if _time_remaining() < 30:
                    logger.info("Phase 3 time budget exhausted after %d/%d backfills",
                                stats["funnel"].get("polymarket_backfill_snapshots", 0),
                                len(polymarket_backfill_queue))
                    break
                try:
                    backfill_stats = await _backfill_polymarket_win_prob_history(
                        market_id, event_id,
                    )
                    stats["funnel"].setdefault("polymarket_backfill_snapshots", 0)
                    stats["funnel"]["polymarket_backfill_snapshots"] += (
                        backfill_stats.get("snapshots_created", 0)
                    )
                except Exception as e:
                    stats["errors"].append(f"backfill_{market_id}: {str(e)[:100]}")

    _mem(stats, "phase3_backfill")

    # ── #1163: self-heal phantom blend sources ─────────────────────────────
    # Sweep events whose win_probability_sources carries a kalshi/polymarket key
    # with no linked market of that source (orphans left by pre-guard unlinks).
    # Bounded by the task's remaining budget so it never starves the poll.
    if _time_remaining() > 30:
        try:
            async with get_task_session() as cleanup_session:
                pruned = await _cleanup_orphaned_blend_sources(
                    cleanup_session, time_remaining_fn=_time_remaining
                )
            stats["phantom_blend_sources_cleaned"] = pruned
            if pruned:
                logger.info("Pruned %d phantom blend source key(s) (#1163)", pruned)
        except Exception as e:
            stats["errors"].append(f"phantom_cleanup: {str(e)[:100]}")

    _mem(stats, "phantom_cleanup")
    logger.info(
        "Prediction market matching: scanned=%d, linked=%d, "
        "snapshots_written=%d, deduped=%d, stale_refused=%d, errors=%d, "
        "%.0fs remaining",
        stats["markets_scanned"], stats["newly_linked"],
        stats["snapshots_written"], stats["snapshots_deduped"],
        stats.get("stale_readings_refused", 0),
        len(stats["errors"]), _time_remaining(),
    )
    return stats


async def _find_matching_event(
    session, matchup, market, now, game_date_override=None,
    *, receipt=None, probe_allowed: bool = False,
):
    """
    Find an Event that matches the given matchup and market.

    Two-pass strategy:
    1. Time-windowed search: ±48h around game date (from ticker or market.commence_time)
    2. Broad fallback: If no time-windowed match AND we have both team names,
       search scheduled/live events without time restriction. This handles
       Polymarket markets (commence_time = market creation date, not game date)
       and Kalshi markets without parseable ticker dates.

    Args:
        game_date_override: If provided, use this as the reference time instead
            of market.commence_time. Critical for Kalshi game markets where
            commence_time is the market resolution date (weeks after the game),
            not the actual game date.
        receipt: #2705. Write-only. Records the window actually searched, every
            candidate considered, and the reject reason — including the one
            distinction the funnel counters could never make: "no such event
            exists" vs "the event exists and our window excluded it".
        probe_allowed: whether the caller has budget for the extra unwindowed
            ILIKE that draws that distinction. When False the receipt says the
            probe was skipped rather than reporting the weaker reason as
            checked.
    """
    from app.models.models import Event, Sport
    from app.utils.prediction_market_matching import (
        _college_state_search_variants,
        wbb_mascot_variants,
    )

    # Build team name search patterns
    teams_to_search = [matchup.team_a]
    if matchup.team_b:
        teams_to_search.append(matchup.team_b)

    is_wbb_market = _market_is_wbb(market)

    # Create ILIKE conditions for team names.
    # _expand_team_search_terms produces multiple patterns for abbreviated
    # names (e.g., "WSH Capitals" → ["WSH Capitals", "Capitals"]) so that
    # ILIKE '%Capitals%' matches "Washington Capitals" in the events table.
    expanded_search_terms: list[str] = []
    seen_terms: set[str] = set()
    for team in teams_to_search:
        for search_term in _expand_team_search_terms(team):
            if search_term not in seen_terms:
                seen_terms.add(search_term)
                expanded_search_terms.append(search_term)
            if is_wbb_market:
                for mascot_variant in wbb_mascot_variants(search_term):
                    if mascot_variant not in seen_terms:
                        seen_terms.add(mascot_variant)
                        expanded_search_terms.append(mascot_variant)
                    for state_variant in _college_state_search_variants(mascot_variant):
                        if state_variant not in seen_terms:
                            seen_terms.add(state_variant)
                            expanded_search_terms.append(state_variant)

    ilike_conditions = []
    for search_term in expanded_search_terms:
        pattern = f"%{_escape_like(search_term)}%"
        ilike_conditions.append(Event.home_team_name.ilike(pattern))
        ilike_conditions.append(Event.away_team_name.ilike(pattern))
    # #6720: the ILIKE above is accent-SENSITIVE and Kalshi writes every club in
    # ASCII, so "%Leganes%" never reached our "Leganés" and the market minted a
    # second row for the game (production 2026-09-25: KXLALIGA2GAME-26SEP28LEGCAS
    # searched a window holding 15316746 "Leganés v CD Castellón" and recorded
    # `windowed_candidates: 0`). Only the WINDOWED pass gets the folded arms: the
    # commence_time bound keeps the scan on the time index (production EXPLAIN
    # ANALYZE 4.7 ms). Retrieval only — `_score_candidates` already folds
    # accents, so what is ACCEPTED is unchanged.
    windowed_conditions = ilike_conditions + [
        condition
        for search_term in expanded_search_terms
        for condition in _folded_name_contains_conditions(search_term)
    ]

    # Also restrict: don't match events that started more than 6 hours ago
    # (unless they're still live)
    past_cutoff = now - MAX_PAST_GAME_DELTA

    # ── Pass 1: Time-windowed search ──────────────────────────────────
    # Kalshi commence_time is the market RESOLUTION date (often weeks after
    # the game), so we use the ticker-extracted game date when available.
    # When the ticker date includes HHMM (non-midnight), use a tight ±3h
    # window. This correctly distinguishes double-header games (same teams,
    # same day, ~5h apart — e.g., 1:40 PM and 7:10 PM). Without HHMM,
    # use an asymmetric window: -6h to +30h. Ticker dates are US calendar
    # dates stored as UTC midnight, but US evening games (7-11 PM ET) fall
    # on the NEXT UTC day (00:00-04:00 UTC). A symmetric ±18h missed these.
    #
    # Q439 (#2214): the ±3h window is centred on the ticker's REAL instant, not
    # on its Eastern wall clock read as UTC. Measured on production 2026-08-29,
    # `KXMLBGAME-26AUG291610KCCLE` — a 16:10 EDT first pitch, i.e. 20:10Z — was
    # searched over 13:10Z..19:10Z and returned ZERO candidates while its event
    # sat one hour past the end of the window. Every MLB game ticker failed the
    # same way, in both directions of the year: EDT is 4h and EST is 5h, and the
    # window is 3h. Only the CENTRE moves; the tolerance is untouched, because
    # ±3h is the measured doubleheader-separating number the ESPN identity rail
    # also pins itself to.
    ticker_start = (
        ticker_start_utc(game_date_override)
        if game_date_override and getattr(market, "source", None) == "kalshi"
        else None
    )
    # The instant proximity is SCORED from, too — a candidate 4h out of a wrong
    # centre is 0h out of the right one, and the score decides which of two
    # same-teams rows the market lands on.
    scoring_ref = ticker_start or game_date_override
    #
    # #8373: a Polymarket market has no ticker date, so it used to be scored
    # from `now` — and the NEAREST game of a series always won. Every later
    # game of a weekend set was offered game 1, which #4965's fixture guard
    # (rightly) refused, so it never linked: Saturday's Cubs @ Red Sox (Gamma
    # 1053345, venue 09-26T23:15Z) was offered 15316415 (09-25T17:05Z, 30.2h
    # apart) over its own 15316408. Score from the venue's own game instant —
    # the same stamp the guard judges the link by. A market with no stamp
    # scores exactly as before.
    if (
        scoring_ref is None
        and getattr(market, "source", None) == "polymarket"
    ):
        scoring_ref = venue_game_start(market)
    # #9427: and the WINDOW is centred there too. `commence_time` is the listing
    # stamp, so ±48h of it can end before the game starts: Wild Card Game 2
    # (Gamma 1097831, listed 09-28T13:00Z, venue 09-30T18:00Z) searched up to
    # 09-30T13:00Z, found only Game 1, and #4965 refused that — 8 passes, never
    # linked, while its own row 15320701 sat 5h past the window. The guard
    # judges by this stamp, so nothing outside ±48h of it could link anyway.
    # For every other market `scoring_ref` is the ticker/override instant
    # above, or None — the old reference, unchanged.
    reference_time = scoring_ref or market.commence_time or now
    if game_date_override:
        if ticker_start is not None:
            time_start = reference_time - timedelta(hours=3)
            time_end = reference_time + timedelta(hours=3)
        elif game_date_override.hour != 0 or game_date_override.minute != 0:
            time_start = reference_time - timedelta(hours=3)
            time_end = reference_time + timedelta(hours=3)
        else:
            time_start = reference_time - timedelta(hours=6)
            time_end = reference_time + timedelta(hours=30)
    elif market.source == "kalshi":
        time_delta = timedelta(days=7)
        time_start = reference_time - time_delta
        time_end = reference_time + time_delta
    else:
        time_delta = MAX_TIME_DELTA
        time_start = reference_time - time_delta
        time_end = reference_time + time_delta

    event_result = await session.execute(
        select(Event)
        .options(joinedload(Event.sport))
        .where(
            or_(*windowed_conditions),
            Event.commence_time.between(time_start, time_end),
            or_(
                Event.status.in_(["scheduled", "live"]),
                Event.commence_time >= past_cutoff,
            ),
        )
        .order_by(Event.commence_time)
        .limit(20)
    )
    candidates = event_result.scalars().unique().all()

    if receipt is not None:
        receipt.detail.update({
            "team_a": matchup.team_a,
            "team_b": matchup.team_b,
            "format_type": matchup.format_type,
            "ticker_game_date": game_date_override,
            "scoring_ref": scoring_ref,
            "window_start": time_start,
            "window_end": time_end,
            "windowed_candidates": len(candidates),
        })

    result = _score_candidates(
        candidates, matchup, market, now, scoring_ref, receipt=receipt
    )
    if result:
        return result

    # ── Pass 1b (#8440 / #16284): the venue's names EXTEND ours ────────
    extension_candidates = await _venue_name_extension_candidates(
        session, matchup, market, past_cutoff,
    )
    if receipt is not None:
        receipt.detail["venue_name_extension_candidates"] = len(extension_candidates)
    if len(extension_candidates) > VENUE_NAME_EXTENSION_LIMIT:
        logger.info(
            "Venue-name-extension refused truncated candidate set for %s '%s' (>%d candidates)",
            market.source, market.name, VENUE_NAME_EXTENSION_LIMIT,
        )
        return None
    market_meta = getattr(market, "market_metadata", None)
    ext_slug_code = (
        polymarket_league_code(market_meta.get(POLYMARKET_EVENT_SLUG_KEY))
        if isinstance(market_meta, dict) else None
    )
    if ext_slug_code:
        slug_known = any(ext_slug_code in codes for codes in POLYMARKET_LEAGUE_CODES.values())
        extension_candidates = [
            e for e in extension_candidates
            if not (
                e.sport and e.sport.key
                and (slug_known or e.sport.key in POLYMARKET_LEAGUE_CODES)
                and venue_refuses_placement(market_meta, e.sport.key) is not None
            )
        ]
    extension_tie: list = []
    result = _score_candidates(
        extension_candidates, matchup, market, now, scoring_ref, receipt=receipt,
        refuse_ties=True, tie_out=extension_tie,
    )
    if extension_tie:
        logger.info(
            "Venue-name-extension refused ambiguous tie for %s '%s' (%d tied candidates)",
            market.source, market.name, len(extension_tie),
        )
        return None
    if result:
        logger.info(
            "Venue-name-extension matched %s '%s' → event %d (%s vs %s)",
            market.source, market.name, result["event_id"],
            result["home_team"], result["away_team"],
        )
        return result

    # ── Pass 2: Broad fallback (no time window) ──────────────────────
    # Only when we have BOTH team names (strong signal) and Pass 1 found nothing.
    # This handles Polymarket (commence_time = market creation date) and
    # Kalshi markets without parseable ticker dates.
    # Restrict to scheduled/live events within ±14 days of now to avoid
    # matching ancient or far-future events.
    if matchup.team_b:
        broad_start = now - timedelta(days=1)  # Allow games that started today
        broad_end = now + timedelta(days=14)   # Up to 2 weeks ahead

        event_result = await session.execute(
            select(Event)
            .options(joinedload(Event.sport))
            .where(
                or_(*ilike_conditions),
                Event.commence_time.between(broad_start, broad_end),
                Event.status.in_(["scheduled", "live"]),
            )
            .order_by(Event.commence_time)
            .limit(20)
        )
        broad_candidates = event_result.scalars().unique().all()

        if receipt is not None:
            receipt.detail["broad_window_start"] = broad_start
            receipt.detail["broad_window_end"] = broad_end
            receipt.detail["broad_candidates"] = len(broad_candidates)

        result = _score_candidates(
            broad_candidates, matchup, market, now, scoring_ref, receipt=receipt
        )
        if result:
            logger.info(
                "Broad fallback matched %s '%s' → event %d (time window bypass)",
                market.source, market.name, result["event_id"],
            )
            return result

    if receipt is not None:
        await _record_no_match_reason(
            session, receipt, ilike_conditions, now,
            time_start, time_end, matchup=matchup, probe_allowed=probe_allowed,
        )

    return None


#: #8440 — how far from the venue's own game instant an extension candidate may
#: start. The ±3h doubleheader-separating number `_find_matching_event` already
#: uses for a timed ticker: the venue stamp is exact, so the real row sits on it.
VENUE_NAME_EXTENSION_WINDOW = timedelta(hours=3)

#: A stored name shorter than this is never read as a prefix ("JYP", "TPS" and
#: "HIFK" are real Liiga rows; two letters is an initial, not a club).
VENUE_NAME_EXTENSION_MIN_CHARS = 3

def fold_team_name(value: str | None) -> str:
    """Lower-case, accent-free, single-spaced — the venue half of #8440's test."""
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value.lower())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.split())


# Postgres has no unaccent here, so the stored side is folded with translate();
# the venue side is folded in Python with NFKD. The translate map is DERIVED
# from that same fold, one character at a time, so the two sides cannot drift
# (a hand-typed map was off by two by the fourth vowel). Letters NFKD does not
# decompose ("ø", "ł") are left out of both: a miss costs a candidate, it can
# never invent one.
_FOLD_FROM = "àáâãäåāçćčèéêëēěìíîïīñńòóôõöōùúûüūýÿšž"
_FOLD_TO = "".join(fold_team_name(ch) for ch in _FOLD_FROM)


def _folded_name_contains_conditions(search_term: str) -> list:
    """``home``/``away`` contain ``search_term`` with accents folded on BOTH sides. #6720.

    The same fold as #8440's prefix test, as a containment test: the stored
    column through ``translate`` and the term through :func:`fold_team_name`, so
    "Leganes" reaches "Leganés" and "Atlético" reaches "Atletico". Empty for a
    term that folds to nothing.
    """
    from app.models.models import Event

    folded = fold_team_name(search_term)
    if not folded:
        return []
    pattern = f"%{_escape_like(folded)}%"
    return [
        _FoldedName(column).like(pattern)
        for column in (Event.home_team_name, Event.away_team_name)
    ]


class _FoldedName(FunctionElement):
    """``translate(lower(col), _FOLD_FROM, _FOLD_TO)`` on Postgres. #6720.

    Postgres gets exactly the #8440 expression. SQLite has no ``translate``, yet
    the windowed search is replayed on SQLite by the golden-set gate and by every
    rail that drives the real ``_find_matching_event``, so there it renders as a
    bare ``lower(col)``: the arm matches what the ILIKE beside it already does,
    and those replays see the pre-#6720 retrieval unchanged. (The same map as
    chained ``replace`` calls overflows SQLite's parser stack past ~30 levels.)
    The fold itself is proven only by the real-Postgres gate,
    ``tests/integration/test_pm_venue_name_extension_8440_pg.py``.
    """

    type = String()
    name = "folded_name"
    inherit_cache = True


@compiles(_FoldedName)
def _folded_name_default(element, compiler, **kw):
    (column,) = element.clauses
    return compiler.process(func.translate(func.lower(column), _FOLD_FROM, _FOLD_TO), **kw)


@compiles(_FoldedName, "sqlite")
def _folded_name_sqlite(element, compiler, **kw):
    (column,) = element.clauses
    return compiler.process(func.lower(column), **kw)


class _ExpandedTrailingSt(FunctionElement):
    """Expand a trailing ``St.`` / ``St`` token to ``state`` on Postgres (#16284).

    SQLite lacks ``regexp_replace`` and ``translate``; mirror :class:`_FoldedName`
    so SQLite-backed replays compile cleanly while Postgres runs the exact rewrite.
    """

    type = String()
    name = "expanded_trailing_st"
    inherit_cache = True


@compiles(_ExpandedTrailingSt)
def _expanded_trailing_st_default(element, compiler, **kw):
    (column,) = element.clauses
    folded = func.translate(func.lower(column), _FOLD_FROM, _FOLD_TO)
    return compiler.process(func.regexp_replace(folded, r" st\.?$", " state"), **kw)


@compiles(_ExpandedTrailingSt, "sqlite")
def _expanded_trailing_st_sqlite(element, compiler, **kw):
    (column,) = element.clauses
    return compiler.process(func.lower(column), **kw)


VENUE_NAME_EXTENSION_LIMIT = 20


_EXTENSION_SLUG_TO_SPORT_KEY: dict[str, str] = {
    "wnba": "basketball_wnba",
    "nba": "basketball_nba",
    "nfl": "americanfootball_nfl",
    "cfb": "americanfootball_ncaaf",
    "mlb": "baseball_mlb",
    "nhl": "icehockey_nhl",
    "nwsl": "soccer_usa_nwsl",
    "wsl": "soccer_england_wsl",
    "wwc": "soccer_fifa_world_cup_women",
}


def _extension_required_division(market) -> Optional[str]:
    """Explicit venue league/division required on Pass 1b (#16284).

    Enforces any unambiguous league named by ``venue_named_league`` (e.g.
    ``uwcl``, ``cbb``, ``cwbb``) and explicit pro/major slugs such as ``wnba``.
    Never lets a generic ``(W)`` title marker override an explicit non-college
    venue slug or a non-basketball sport category.
    """
    meta = getattr(market, "market_metadata", None)
    named = venue_named_league(
        getattr(market, "source", None),
        getattr(market, "external_id", None),
        meta,
    )
    if named is not None:
        return named
    slug = meta.get(POLYMARKET_EVENT_SLUG_KEY) if isinstance(meta, dict) else None
    slug_code = polymarket_league_code(slug)
    if slug_code in _EXTENSION_SLUG_TO_SPORT_KEY:
        return _EXTENSION_SLUG_TO_SPORT_KEY[slug_code]
    if slug_code is not None:
        return None
    category = str(getattr(market, "llm_sport_category", "") or "").strip().lower()
    if category and category not in ("basketball", "basketball_wncaab"):
        return None
    if _market_is_wbb(market):
        return "basketball_wncaab"
    return None


def _stored_name_is_word_prefix_of(venue_name: str, column):
    """``column`` is ``venue_name`` or a whole-word prefix of it.

    "Lukko" of "Lukko Rauma", "Getafe" of "Getafe CF" — never "Rauma" of it,
    and never "Luk". The trailing space on both sides is the word boundary.

    A trailing ``St.`` / ``St`` token (e.g. "Cleveland St." -> "cleveland
    state") also matches when the venue spells out "State" (#16284). Leading
    or internal "St." ("St. Louis", "Mount St. Mary's") is never altered.
    """
    folded_column = _FoldedName(column)
    venue_param = bindparam(None, fold_team_name(venue_name) + " ", type_=String)
    expanded_st = _ExpandedTrailingSt(column)
    return and_(
        func.length(column) >= VENUE_NAME_EXTENSION_MIN_CHARS,
        or_(
            func.strpos(venue_param, folded_column + " ") == 1,
            func.strpos(venue_param, expanded_st + " ") == 1,
        ),
    )


async def _venue_name_extension_candidates(session, matchup, market, past_cutoff):
    """#8440 — rows a Polymarket game market's ILIKE cannot reach.

    Polymarket names a Liiga club with its city appended — "Lukko Rauma vs.
    Tappara Tampere" — where the sportsbook row we already hold says "Lukko" v
    "Tappara". The windowed search looks for ``%Lukko Rauma%`` and ``%Rauma%``;
    neither is inside "Lukko", so the candidate list came back empty and the
    market minted a second row for the game. Search showed both cards, one
    "No result reported", one "Lukko Rauma wins" (production 2026-09-24, events
    15317756 / 15317914). Same shape for La Liga's "Getafe CF" against our
    "Getafe": 14 Liiga + 3 La Liga PM-minted twins in 10 days, every one of them
    minted AFTER the sportsbook row existed.

    The reverse test — OUR name is a whole-word prefix of THE VENUE's — reaches
    them, and it is kept narrow on purpose: Polymarket only, two named sides,
    BOTH sides must pass, and only within ``VENUE_NAME_EXTENSION_WINDOW`` of the
    venue's own game instant. What comes back still goes through the unchanged
    ``_score_candidates`` gate (fuzzy name match on both sides, orientation,
    sport) — this widens what is LOOKED AT, never what is accepted.
    """
    from app.models.models import Event, Sport

    if getattr(market, "source", None) != "polymarket" or not matchup.team_b:
        return []
    venue_start = venue_game_start(market)
    if venue_start is None:
        return []

    filters = [
        or_(
            and_(
                _stored_name_is_word_prefix_of(matchup.team_a, Event.home_team_name),
                _stored_name_is_word_prefix_of(matchup.team_b, Event.away_team_name),
            ),
            and_(
                _stored_name_is_word_prefix_of(matchup.team_a, Event.away_team_name),
                _stored_name_is_word_prefix_of(matchup.team_b, Event.home_team_name),
            ),
        ),
        Event.commence_time.between(
            venue_start - VENUE_NAME_EXTENSION_WINDOW,
            venue_start + VENUE_NAME_EXTENSION_WINDOW,
        ),
        or_(
            Event.status.in_(["scheduled", "live"]),
            Event.commence_time >= past_cutoff,
        ),
    ]
    required_division = _extension_required_division(market)
    if required_division is not None:
        filters.append(Event.sport.has(Sport.key == required_division))
    else:
        market_meta = getattr(market, "market_metadata", None)
        ext_slug_code = (
            polymarket_league_code(market_meta.get(POLYMARKET_EVENT_SLUG_KEY))
            if isinstance(market_meta, dict) else None
        )
        if ext_slug_code:
            excluded_keys = [
                sk for sk, codes in POLYMARKET_LEAGUE_CODES.items()
                if ext_slug_code not in codes
            ]
            if excluded_keys:
                filters.append(~Event.sport.has(Sport.key.in_(excluded_keys)))

    event_result = await session.execute(
        select(Event)
        .options(joinedload(Event.sport))
        .where(*filters)
        .order_by(Event.commence_time)
        .limit(VENUE_NAME_EXTENSION_LIMIT + 1)
    )
    return event_result.scalars().unique().all()


def _row_coverage(
    market_name: str | None, matchup, home_team: str | None, away_team: str | None,
) -> tuple[int, int]:
    """``(sides_covered, sides_named)`` for one retrieved row — see
    :func:`app.utils.match_receipts.row_coverage`.

    Every coverage question in this module goes through here, so the candidate
    path and the probe path answer it the same way. The probe re-uses the SAME
    one-token ILIKE that produced the candidates and inherits the same defect:
    without a coverage check, a row retrieved on a shared mascot would be read
    as "the game IS in our table, the window excluded it" and reported as
    ``outside_time_window`` — moving the lie from one bucket to another instead
    of ending it.

    NOT ``_fuzzy_team_match``. That function's refusal is what a receipt is
    explaining; using it to decide whether the refused row was the right game
    guarantees the answer "it was not", and sends every real name-gate failure
    to the upstream-absence bucket. CERT-783 blocked that on Browns-Jaguars.
    """
    return _receipts.row_coverage(
        market_name, matchup.team_a, matchup.team_b, home_team, away_team,
    )


def _side_ilike_conditions(side: str | None) -> list:
    """Every ILIKE that would retrieve a row carrying ONE named side."""
    from app.models.models import Event

    conditions = []
    for term in _expand_team_search_terms(side or ""):
        if not term:
            continue
        pattern = f"%{_escape_like(term)}%"
        conditions.append(Event.home_team_name.ilike(pattern))
        conditions.append(Event.away_team_name.ilike(pattern))
    return conditions


def _covering_probe_condition(market_name: str | None, matchup):
    """A predicate that retrieves ONLY rows carrying BOTH named sides.

    THE PROBE HAD TO ANSWER A DIFFERENT QUESTION THAN IT ASKED. Its job is
    "is this game in our events table at all", and it went at that with an
    OR over every side's patterns, ordered by ``commence_time``, ``LIMIT 5``.
    The OR fires on ONE token, so for a market like "Morehouse Maroon Tigers vs
    Arkansas-Pine Bluff" the five earliest rows in a 165-day window are five
    other games that happen to share a word — and ``covering_hits: 0`` then
    means "none of five arbitrary rows was this game", which is not evidence of
    anything. Measured by the CERT-810 grader: 103 of 109 live NCAAF rejects
    came back with exactly 5 hits, i.e. saturated, so the bucket those receipts
    landed in was decided by a truncation.

    Asking for both sides at once moves the filter into the index scan, so the
    LIMIT stops choosing the answer: a row that comes back is a row that carries
    the whole matchup, and an empty result is the honest "no such game here".

    BOTH READINGS OF THE MATCHUP GET A VOTE, exactly as in
    :func:`app.utils.match_receipts.row_coverage`, and for the same reason: the
    parsed sides can be invented ("Denver vs Kansas City" parsed to the NBA
    ``Nuggets``/``Chiefs`` for an NFL market — 65 of 222 ``name_mismatch``
    receipts), and the market name can be unsplittable. Retrieving on only one
    of the two would rebuild the parse bug inside the instrument that is
    supposed to detect it.

    ``None`` when no reading names two sides — a single-sided market's broad
    probe already IS its covering probe, because one hit covers the one side.
    """
    from sqlalchemy import and_

    readings = []
    if matchup.team_b:
        readings.append((matchup.team_a, matchup.team_b))
    name_a, name_b = _receipts.sides_from_market_name(market_name)
    if name_a and name_b:
        readings.append((name_a, name_b))

    arms = []
    for side_a, side_b in readings:
        a_conditions = _side_ilike_conditions(side_a)
        b_conditions = _side_ilike_conditions(side_b)
        if a_conditions and b_conditions:
            arms.append(and_(or_(*a_conditions), or_(*b_conditions)))
    if not arms:
        return None
    return or_(*arms)


async def _record_no_match_reason(
    session, receipt, ilike_conditions, now, time_start, time_end,
    *, matchup, probe_allowed: bool,
) -> None:
    """Write the reject reason for an attempt that found no event (#2705).

    Three different states arrive here wearing the same NULL ``event_id``, and
    INVARIANTS-2026-09-02 query (c) exists because nothing could tell them
    apart:

    * candidates came back and lost — the trace says why (name, sport, score);
    * no candidate came back and no event anywhere carries these names
      (``no_candidate``): upstream has a market we have no game for;
    * no candidate came back but the game IS in our events table, excluded by
      the window (``outside_time_window``) or by its status
      (``state_disagrees``).

    Only the third is a matcher bug, and it is the one the funnel could never
    surface. Separating it costs one extra ILIKE, bracketed by commence_time so
    it stays on an index, and run only when the caller says there is budget.
    """
    from app.models.models import Event

    reason = _reason_from_traces(receipt.candidates)
    if reason is not None:
        receipt.reject(reason)
        return

    if not probe_allowed:
        receipt.reject(_receipts.REJECT_NO_CANDIDATE, candidate_probe="skipped_budget")
        return

    probe_start = now - timedelta(days=_PROBE_PAST_DAYS)
    probe_end = now + timedelta(days=_PROBE_FUTURE_DAYS)

    async def _probe(where_clause):
        result = await session.execute(
            select(
                Event.id, Event.home_team_name, Event.away_team_name,
                Event.commence_time, Event.status,
            )
            .where(where_clause, Event.commence_time.between(probe_start, probe_end))
            .order_by(Event.commence_time)
            .limit(_PROBE_LIMIT)
        )
        return result.all()

    # THE COVERING ARM RUNS FIRST and, when it hits, is the only one that runs.
    # It asks the question the receipt is about to answer; the broad OR arm is a
    # fallback that exists to record WHAT came back when nothing covers, which is
    # the evidence behind `no_candidate`.
    covering_condition = _covering_probe_condition(receipt.market_name, matchup)
    probe_rows = []
    arm = "broad"
    if covering_condition is not None:
        probe_rows = await _probe(covering_condition)
        arm = "covering"

    saturated = False
    if not probe_rows:
        probe_rows = await _probe(or_(*ilike_conditions))
        # A BROAD ARM THAT FILLED ITS LIMIT DECIDED NOTHING, and the receipt has
        # to say so. `covering_hits: 0` off a truncated result is the reading
        # that produced #2796's NCAAF numbers; a consumer that cannot see the
        # truncation cannot know to discount it (gotcha #53).
        saturated = len(probe_rows) >= _PROBE_LIMIT
        arm = "broad_after_covering_miss" if covering_condition is not None else "broad"

    receipt.detail["candidate_probe"] = {
        "start": probe_start,
        "end": probe_end,
        "hits": len(probe_rows),
        "arm": arm,
        "limit": _PROBE_LIMIT,
        "saturated": saturated,
    }

    if not probe_rows:
        receipt.reject(_receipts.REJECT_NO_CANDIDATE)
        return

    # A probe row inside the searched window can only have been excluded by the
    # status filter; anything else was excluded by the window itself. Both ends
    # are coerced to UTC-aware: a naive bound compared against an aware
    # commence_time raises, and a receipt that raises is a receipt nobody gets.
    def _aware(dt):
        if dt is None or dt.tzinfo is not None:
            return dt
        return dt.replace(tzinfo=timezone.utc)

    lo, hi = _aware(time_start), _aware(time_end)
    in_window = False
    covering = 0
    sides_named = 2 if matchup.team_b else 1
    for row in probe_rows:
        ct = _aware(row.commence_time)
        within = ct is not None and lo is not None and hi is not None and lo <= ct <= hi
        covered, sides_named = _row_coverage(
            receipt.market_name, matchup, row.home_team_name, row.away_team_name,
        )
        # Only a row that carries the WHOLE matchup is evidence that the game is
        # in our table; a partial hit is the same one-token coincidence the
        # candidate search already returned, and it decides nothing.
        if covered >= sides_named:
            covering += 1
            in_window = in_window or within
        receipt.trace(CandidateTrace(
            event_id=row.id,
            home_team=row.home_team_name,
            away_team=row.away_team_name,
            commence_time=ct,
            status=row.status,
            verdict=(
                (
                    _receipts.REJECT_STATE_DISAGREES if within
                    else _receipts.REJECT_OUTSIDE_TIME_WINDOW
                ) if covered >= sides_named
                else _receipts.REJECT_NO_CANDIDATE
            ),
            sides_matched=covered,
            sides_named=sides_named,
        ))

    receipt.detail["candidate_probe"]["covering_hits"] = covering

    if not covering:
        # Rows came back and not one of them is this game. That is the honest
        # "upstream has a market we have no event for" bucket — the one that
        # fired 1 time in 333 before coverage was measured.
        receipt.reject(_receipts.REJECT_NO_CANDIDATE)
        return

    receipt.reject(
        _receipts.REJECT_STATE_DISAGREES if in_window
        else _receipts.REJECT_OUTSIDE_TIME_WINDOW
    )


#: Maximum kickoff gap between two rows representing the same fixture (#13142).
#: Back-to-back games in a series routinely sit 18–24 hours apart, so normal
#: timestamps require a tight 4-hour window; only an id-less row carrying a
#: date-only/midnight placeholder stamp gets a wider 16-hour window (strictly
#: below 18 hours so back-to-back games can never cross).
_SAME_FIXTURE_TWIN_WINDOW_SECONDS = 4 * 3600
_SAME_FIXTURE_PLACEHOLDER_WINDOW_SECONDS = 16 * 3600
_OPEN_TWIN_STATUSES = frozenset({"scheduled", "live"})


def _is_sportsbook_row(event) -> bool:
    """True when ``event`` is anchored to a real sportsbook/Odds API id.

    Legacy ``pm_*`` strings are Polymarket placeholders, not sportsbook rows.
    """
    ext = getattr(event, "external_id", None)
    return bool(ext) and not str(ext).startswith("pm_")


def _is_placeholder_start(event) -> bool:
    """True when an id-less row's start time is a date-only/midnight placeholder."""
    tags = getattr(event, "event_tags", None) or ()
    if any(
        isinstance(t, str) and "placeholder" in t.lower()
        for t in tags
    ):
        return True
    src = getattr(event, "commence_time_source", None)
    if isinstance(src, str) and src in (
        TICKER_DERIVED_COMMENCE_SOURCE,
        KALSHI_TICKER_TIME_COMMENCE_SOURCE,
    ):
        return True
    t = getattr(event, "commence_time", None)
    return (
        t is not None
        and t.hour == 0
        and t.minute == 0
        and t.second == 0
    )


def _same_fixture_twin(idless_event, sportsbook_event) -> bool:
    """True when two name-matched candidates are twins of one game (#13142).

    A finished row is never the twin of an open game, missing start times
    never match, normal starts must fall within 4 hours, and a placeholder
    midnight/date-only stamp on the id-less row allows up to 16 hours.
    """
    sport_a = idless_event.sport.key if getattr(idless_event, "sport", None) else None
    sport_b = sportsbook_event.sport.key if getattr(sportsbook_event, "sport", None) else None
    if sport_a and sport_b and sport_a != sport_b:
        return False

    status_a = getattr(idless_event, "status", None)
    status_b = getattr(sportsbook_event, "status", None)
    if (status_a in _OPEN_TWIN_STATUSES) != (status_b in _OPEN_TWIN_STATUSES):
        return False

    t_a = getattr(idless_event, "commence_time", None)
    t_b = getattr(sportsbook_event, "commence_time", None)
    if t_a is None or t_b is None:
        return False

    max_gap = (
        _SAME_FIXTURE_PLACEHOLDER_WINDOW_SECONDS
        if _is_placeholder_start(idless_event)
        else _SAME_FIXTURE_TWIN_WINDOW_SECONDS
    )
    return abs((t_a - t_b).total_seconds()) <= max_gap


def _score_candidates(
    candidates, matchup, market, now, game_date_override=None, *, receipt=None,
    allow_unclassified_bucket: bool = False,
    refuse_ties: bool = False,
    tie_out: list | None = None,
):
    """Score candidate events and return the best match (or None).

    ``receipt`` (#2705) is write-only: when supplied, every candidate this
    function considered is appended to it with the verdict that decided it. The
    return value is untouched, so the matcher's behaviour is identical with and
    without a receipt — the guard test asserts exactly that.
    """
    if not candidates:
        return None

    from app.utils.prediction_market_matching import MatchupInfo, normalize_wbb_mascot
    from app.utils.proven_duplicates import canonical_id_from_tags

    traces: list[CandidateTrace] = []

    #: The market named two sides, or one (the ``will_win`` shape). Every trace
    #: carries this so a rejected row can be read as "covered 1 of 2" without
    #: re-deriving the matchup from the market name.
    sides_named = 2 if matchup.team_b else 1
    market_name = getattr(market, "name", None)

    def _trace(event, verdict, score=None, measure_coverage=False):
        """Record one candidate.

        ``measure_coverage`` is set exactly where the NAME GATE refused the row,
        and only there. Everywhere else the row already cleared that gate, so it
        covers the matchup by construction and re-deriving it would be noise.
        """
        if receipt is None:
            return None
        covered = sides_named
        if measure_coverage:
            covered, _ = _row_coverage(
                market_name, matchup, event.home_team_name, event.away_team_name,
            )
        t = CandidateTrace(
            event_id=event.id,
            home_team=event.home_team_name,
            away_team=event.away_team_name,
            commence_time=event.commence_time,
            status=event.status,
            sport_key=(event.sport.key if event.sport else None),
            score=score,
            verdict=verdict,
            sides_matched=covered,
            sides_named=sides_named,
        )
        traces.append(t)
        receipt.trace(t)
        return t

    # Compute sport prefix once (depends only on market, not on candidates).
    # Ticker-derived prefix (Kalshi) is most reliable. Falls back to
    # llm_sport_category (Polymarket and Kalshi without parseable ticker).
    sport_prefix = _market_sport_prefix(market)
    is_wbb_market = _market_is_wbb(market, sport_prefix)
    wbb_matchup = (
        MatchupInfo(
            normalize_wbb_mascot(matchup.team_a),
            normalize_wbb_mascot(matchup.team_b) if matchup.team_b else None,
            normalize_wbb_mascot(matchup.yes_team),
            matchup.format_type,
        )
        if is_wbb_market
        else None
    )

    best_match = None
    best_event = None
    best_score = -1
    considered_matches: list[tuple[Any, dict[str, Any]]] = []

    for event in candidates:
        # #13142: a row tagged `provenance:duplicate-of:<id>` is suppressed on
        # every public surface; never attach new markets to it.
        if canonical_id_from_tags(getattr(event, "event_tags", None)) is not None:
            _trace(event, "duplicate_of")
            continue
        # #9117 / #9427: a row #4965's fixture guard would refuse is a
        # different game however it scores. The guard refuses it after the
        # fact, and the +8 for an Odds API id (32h of proximity) let Game 1's
        # row outscore Game 2's own row, so Game 2 never linked — first for a
        # day-only stamp (#9117), then for a real first pitch (#9427).
        if _venue_fixture_disagrees(market, event.commence_time):
            _trace(event, _receipts.REJECT_OUTSIDE_TIME_WINDOW)
            continue

        # When we have both team names, REQUIRE both to fuzzy-match the event.
        # Prevents false positives like "Thunder vs. Pistons" matching
        # "Bulls vs. Pistons" (Thunder ≠ Bulls), or "Pistons vs. Bulls"
        # matching "Georgia Southern Eagles vs South Florida Bulls"
        # (Pistons ≠ Georgia Southern Eagles).
        use_wbb_mascot = (
            is_wbb_market
            and wbb_matchup is not None
            and event.sport is not None
            and event.sport.key == "basketball_wncaab"
        )
        eval_matchup = matchup
        eval_home = event.home_team_name
        eval_away = event.away_team_name
        if matchup.team_b:
            # #9584: and on OPPOSITE sides. Both halves of "Sun vs. Sun"
            # (Yingqun Sun v Junlu Sun) match the one `Sun` of Tomic v Sun.
            if not _names_both_sides(
                matchup.team_a, matchup.team_b,
                event.home_team_name, event.away_team_name,
            ):
                if use_wbb_mascot and _names_both_sides(
                    wbb_matchup.team_a,
                    wbb_matchup.team_b,
                    normalize_wbb_mascot(event.home_team_name),
                    normalize_wbb_mascot(event.away_team_name),
                ):
                    eval_matchup = wbb_matchup
                    eval_home = normalize_wbb_mascot(event.home_team_name)
                    eval_away = normalize_wbb_mascot(event.away_team_name)
                else:
                    # Coverage is what separates a rejected candidate from a row
                    # the ILIKE happened to return on one shared token — and it is
                    # measured INDEPENDENTLY of the side test above, which is the
                    # verdict being explained. "CLE Browns vs JAC Jaguars" against
                    # Jacksonville Jaguars / Cleveland Browns fails both halves here
                    # and covers both sides; that is a name-gate bug of ours, not an
                    # upstream absence (CERT-783).
                    _trace(
                        event, _receipts.REJECT_NAME_MISMATCH, measure_coverage=True,
                    )
                    continue

        # Check team name matching (determine yes/no home/away mapping)
        team_match = match_teams_to_event(
            eval_matchup,
            eval_home,
            eval_away,
            external_id=market.external_id or "",
        )
        if not team_match and use_wbb_mascot and eval_matchup is matchup:
            wbb_home = normalize_wbb_mascot(event.home_team_name)
            wbb_away = normalize_wbb_mascot(event.away_team_name)
            wbb_team_match = match_teams_to_event(
                wbb_matchup,
                wbb_home,
                wbb_away,
                external_id=market.external_id or "",
            )
            if wbb_team_match:
                eval_matchup = wbb_matchup
                eval_home = wbb_home
                eval_away = wbb_away
                team_match = wbb_team_match
        if not team_match:
            # A two-sided matchup that reaches here already cleared the gate
            # above, so its coverage is full: this IS the documented
            # name_mismatch — both sides present, orientation refused. A
            # one-sided matchup never met that gate, so measure it.
            _trace(
                event, _receipts.REJECT_NAME_MISMATCH,
                measure_coverage=not matchup.team_b,
            )
            continue

        # For "Will X win?" with only one team, verify the market team
        # actually matches an event team
        if matchup.format_type == "will_win" and not matchup.team_b:
            if not (
                _fuzzy_team_match(eval_matchup.team_a, eval_home)
                or _fuzzy_team_match(eval_matchup.team_a, eval_away)
            ):
                if use_wbb_mascot and (
                    _fuzzy_team_match(
                        wbb_matchup.team_a,
                        normalize_wbb_mascot(event.home_team_name),
                    )
                    or _fuzzy_team_match(
                        wbb_matchup.team_a,
                        normalize_wbb_mascot(event.away_team_name),
                    )
                ):
                    pass
                else:
                    # The market named one side and the gate says this row does not
                    # carry it. Measure independently before calling it a
                    # coincidence — the gate cannot match a name of three
                    # characters or fewer at all.
                    _trace(
                        event, _receipts.REJECT_NAME_MISMATCH, measure_coverage=True,
                    )
                    continue

        # Score: prefer closer to now + live games
        score = 0

        # Time proximity to now (max 10 points, closer = higher)
        ref = game_date_override or now
        if event.commence_time:
            delta_hours = abs(
                (event.commence_time - ref).total_seconds()
            ) / 3600
            score += max(0, 10 - delta_hours / 4)  # Gradual decay over ~40h

        # Live games get a bonus
        if event.status == "live":
            score += 5
        elif event.status == "scheduled":
            score += 3

        # Both teams verified matching (gate above ensures this when team_b exists)
        if matchup.team_b:
            score += 10

        # Prefer Odds API events (sportsbook external_id set) over auto-created ones
        if _is_sportsbook_row(event):
            score += 8

        # Sport validation: hard-reject events from the wrong sport.
        # Both ticker and llm_sport_category are hard rejects — city-name
        # collisions (Boston/New York) and generic team names (Royals/Indians)
        # cause cross-sport mismatches if we only use soft scoring.
        #
        # `_is_cross_sport_link` rather than a bare `startswith`, and it is the
        # SAME call Phase 1.5's mislink arm makes, on purpose — a scorer that
        # refuses an event the revalidator would happily keep is a loop: the
        # forward path declines to link, so the row stays where it is, and the
        # counters show a matcher that "found no event" for a game that exists.
        # #3478 built exactly that loop. Arming the cup prefixes made
        # `sport_prefix` a full key (`soccer_uefa_europa_conference_league`), so
        # every qualifying-round fixture in the `soccer_other` bucket — which is
        # where #3605 says they all live — was hard-rejected here as "wrong
        # sport" while being a perfect team-and-date match.
        if sport_prefix and event.sport and event.sport.key:
            if _is_cross_sport_link(
                sport_prefix, event.sport.key,
                allow_unclassified_bucket=allow_unclassified_bucket,
            ):
                _trace(event, _receipts.REJECT_WRONG_SPORT, score=score)
                continue  # Wrong sport — skip this candidate
            score += 5  # Same sport confirmed
        elif not sport_prefix:
            score -= 5  # No sport validation — penalize to prefer validated matches

        _trace(event, "considered", score=score)

        candidate_entry = {
            "event_id": event.id,
            "home_team": event.home_team_name,
            "away_team": event.away_team_name,
            "yes_is_home": team_match["yes_is_home"],
            "score": score,
            "sport_id": event.sport_id,
        }
        considered_matches.append((event, candidate_entry))

        if score > best_score or (
            score == best_score
            and best_event is not None
            and _is_sportsbook_row(event)
            and not _is_sportsbook_row(best_event)
            and _same_fixture_twin(best_event, event)
        ):
            best_score = score
            best_event = event
            best_match = candidate_entry

    # #13142: when both an auto-created id-less row and a sportsbook-anchored
    # row exist for the same game (within 24h), always prefer the sportsbook
    # row even if the id-less row happened to score higher on time proximity or
    # live status. Separate dates of a multi-game series (>24h apart) are left
    # alone so today's id-less game is never overridden by next week's slate.
    if best_event is not None and not _is_sportsbook_row(best_event):
        sportsbook_twins = [
            (alt_event, alt_entry)
            for alt_event, alt_entry in considered_matches
            if _is_sportsbook_row(alt_event) and _same_fixture_twin(best_event, alt_event)
        ]
        if sportsbook_twins:
            best_event, best_match = max(
                sportsbook_twins, key=lambda pair: pair[1]["score"]
            )

    # When we have no sport prefix (no ticker sport, no llm_sport_category),
    # require a higher confidence threshold to prevent cross-sport mismatches.
    # A score of 21 requires: both teams match (+10) + close time (+~10) +
    # scheduled (+3), preventing generic team names like "Royals" or "Indians"
    # from matching across cricket/baseball.
    if best_match and not sport_prefix and best_match.get("score", 0) < 21:
        logger.info(
            "Rejecting low-confidence match (score=%d, no sport prefix) for %s",
            best_match["score"], market.external_id,
        )
        for t in traces:
            if t.event_id == best_match["event_id"] and t.verdict == "considered":
                t.verdict = _receipts.REJECT_NAME_SCORE_BELOW
        if receipt is not None:
            receipt.detail["score_floor"] = 21
        return None

    # #16284: on the venue-name-extension lookup path (refuse_ties=True), never
    # guess between equally-best candidates after the #13142 sportsbook preference.
    if refuse_ties and best_match is not None and best_event is not None:
        best_is_sb = _is_sportsbook_row(best_event)
        tied = [
            (e, entry)
            for e, entry in considered_matches
            if entry["score"] == best_match["score"]
            and (not best_is_sb or _is_sportsbook_row(e))
        ]
        if len(tied) > 1:
            if tie_out is not None:
                tie_out.extend(e.id for e, _entry in tied)
            tied_ids = {e.id for e, _entry in tied}
            for t in traces:
                if t.verdict != "considered":
                    continue
                t.verdict = (
                    "ambiguous_tie" if t.event_id in tied_ids else "lower_score"
                )
            return None

    for t in traces:
        if t.verdict != "considered":
            continue
        if best_match is None:
            # Scored, and still nothing won — only reachable when every
            # candidate scored below the -1 seed. Report it as a score refusal,
            # not as a name problem: the names matched.
            t.verdict = _receipts.REJECT_NAME_SCORE_BELOW
        else:
            t.verdict = (
                "chosen" if t.event_id == best_match["event_id"] else "lower_score"
            )

    return best_match


async def _find_event_by_sport_and_time(session, market, now, game_date_override=None):
    """
    Fallback matching for ticker-detected markets with generic names.

    When extract_matchup() fails (e.g., market name is "Professional Basketball
    Game"), we use the Kalshi ticker to determine the sport and search for
    events by sport_key + commence_time proximity.

    Returns a match if EXACTLY ONE event matches (unambiguous), or uses
    ticker fragment matching to disambiguate when multiple candidates exist
    (critical for NCAAB/NCAAF where dozens of games happen per day).

    Returns the same dict format as _find_matching_event, with
    yes_is_home=True as default (will be corrected if outcome names
    match team names in Phase 2).
    """
    from app.models.models import Event, Sport

    # Determine sport from ticker
    sport_prefix = get_sport_prefix_from_ticker(market.external_id)
    if not sport_prefix:
        return None

    # Use game_date_override (from ticker) if available — Kalshi commence_time
    # is the market RESOLUTION date (often weeks after the game), not the
    # actual game date.
    # Tighten to ±3h when we have a ticker game date (more precise)
    reference_time = game_date_override or market.commence_time
    if not reference_time:
        return None

    if game_date_override:
        # Tight window when HHMM is available; wider for date-only tickers
        has_time = game_date_override.hour != 0 or game_date_override.minute != 0
        window_hours = 3 if has_time else 18
    elif market.source == "kalshi":
        window_hours = 48  # Kalshi commence_time is resolution date, very imprecise
    else:
        window_hours = 6
    time_start = reference_time - timedelta(hours=window_hours)
    time_end = reference_time + timedelta(hours=window_hours)

    # Query events by sport and time
    # Event has sport_id (FK), Sport has key (e.g., "basketball_nba")
    event_result = await session.execute(
        select(Event)
        .join(Sport, Event.sport_id == Sport.id)
        .where(
            Sport.key.like(f"{sport_prefix}%"),
            Event.commence_time.between(time_start, time_end),
        )
        .order_by(Event.commence_time)
        .limit(20)
    )
    candidates = event_result.scalars().all()
    from app.utils.proven_duplicates import canonical_id_from_tags

    candidates = [
        ev for ev in candidates
        if canonical_id_from_tags(getattr(ev, "event_tags", None)) is None
    ]

    if len(candidates) == 1:
        # Unambiguous COUNT — exactly one event in that sport + time window.
        # But an unambiguous count is NOT proof of the right teams: the window
        # is as wide as ±48h for date-less Kalshi tickers, so a lone candidate
        # can easily be a DIFFERENT game (the wrong-game link class, #210 1a).
        # Team gate: when the ticker yields two team fragments, reject the link
        # if they match NEITHER of the candidate's teams (score 0). Un-parseable
        # tickers keep the prior behavior — there is no team signal to gate on,
        # and the single-candidate + tight-window case is reasonably safe.
        event = candidates[0]
        fragments = extract_ticker_fragments(market.external_id)
        if fragments:
            abbrev_a, abbrev_b, _ = fragments
            gate_score = _score_fragment_match(
                abbrev_a, abbrev_b,
                event.home_team_name or "", event.away_team_name or "",
            )
            if gate_score == 0:
                logger.info(
                    "Sport+time fallback REJECTED %s '%s' → event %d (%s vs %s): "
                    "ticker fragments %s/%s match neither team (wrong-game gate)",
                    market.external_id, market.name, event.id,
                    event.home_team_name, event.away_team_name, abbrev_a, abbrev_b,
                )
                return None
        logger.info(
            "Sport+time fallback matched %s '%s' → event %d (%s vs %s)",
            market.external_id, market.name, event.id,
            event.home_team_name, event.away_team_name,
        )
        return {
            "event_id": event.id,
            "home_team": event.home_team_name,
            "away_team": event.away_team_name,
            "yes_is_home": True,
            "sport_id": event.sport_id,
        }

    if len(candidates) > 1:
        # Try ticker fragment matching to disambiguate
        fragments = extract_ticker_fragments(market.external_id)
        if fragments:
            abbrev_a, abbrev_b, _ = fragments
            best_event = None
            best_score = 0
            best_is_sportsbook = False
            for event in candidates:
                score = _score_fragment_match(
                    abbrev_a, abbrev_b,
                    event.home_team_name, event.away_team_name,
                )
                is_sb = _is_sportsbook_row(event)
                if score > best_score or (
                    score == best_score and score >= 2 and is_sb and not best_is_sportsbook
                ):
                    best_score = score
                    best_event = event
                    best_is_sportsbook = is_sb
            if best_score >= 2 and best_event:
                logger.info(
                    "Fragment-matched %s → event %d (%s vs %s) [fragments=%s/%s, score=%d]",
                    market.external_id, best_event.id,
                    best_event.home_team_name, best_event.away_team_name,
                    abbrev_a, abbrev_b, best_score,
                )
                return {
                    "event_id": best_event.id,
                    "home_team": best_event.home_team_name,
                    "away_team": best_event.away_team_name,
                    "yes_is_home": True,
                    "sport_id": best_event.sport_id,
                }

        logger.debug(
            "Sport+time fallback found %d candidates for %s (ambiguous, skipping)",
            len(candidates), market.external_id,
        )

    return None


def _escape_like(s: str) -> str:
    """Escape special characters for ILIKE patterns."""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# =============================================================================
# Auto-create Events from Prediction Markets
# =============================================================================

# Sport key → human-readable name for auto-created sports
_SPORT_KEY_NAMES: dict[str, tuple[str, str]] = {
    "icehockey_olympics": ("Ice Hockey - Olympics", "Ice Hockey"),
    "basketball_olympics": ("Basketball - Olympics", "Basketball"),
    "soccer_olympics": ("Soccer - Olympics", "Soccer"),
    "fieldhockey_olympics": ("Field Hockey - Olympics", "Field Hockey"),
    "curling_olympics": ("Curling - Olympics", "Curling"),
}


async def _resolve_combat_opponent(session, external_id, known_fighter, sport_key):
    """Recover a combat bout's OPPONENT from the entity registry via the ticker.

    #175 Item 2 — the fighter-abbrev grammar fix. A UFC/boxing fight-winner
    market names only ONE competitor, so a matchup parsed from it degenerates to
    "Saint-Denis vs Saint-Denis". The ticker (``KXUFCFIGHT-26JUL11SAIPIM``)
    carries BOTH fighter abbrevs; given the one fighter we already know
    ("Benoit Saint-Denis"), the OTHER abbrev ("pim") resolves to the opponent
    ("Paddy Pimblett") against the seeded person registry (18.6K persons, surname
    aliases).

    Honest-unknown contract — the crux of the fix: it NEVER guesses and NEVER
    returns the known fighter again. It returns a name only when
      1. exactly one ticker abbrev is a surname-prefix of the known fighter (so we
         know which side is the opponent), AND
      2. the OTHER abbrev resolves to EXACTLY ONE distinct combat person whose
         surname it prefixes, who isn't the known fighter.
    Any ambiguity (0 or >1 matches, can't tell which side is known) -> None, so
    the caller creates no event rather than a duplicate-person degenerate.
    """
    from app.utils.prediction_market_matching import combat_fighter_abbrevs
    from app.utils.event_matcher import player_key

    abbrevs = combat_fighter_abbrevs(external_id)
    if not abbrevs:
        return None
    known_key = player_key(known_fighter)
    if not known_key:
        return None

    # Which abbrev is the known fighter, which is the opponent? Exactly one must
    # prefix the known surname — otherwise we can't tell the sides apart.
    a, b = abbrevs
    a_is_known = known_key.startswith(a)
    b_is_known = known_key.startswith(b)
    if a_is_known and not b_is_known:
        opp_abbrev = b
    elif b_is_known and not a_is_known:
        opp_abbrev = a
    else:
        return None  # ambiguous (neither or both prefix the known fighter)
    if len(opp_abbrev) < 2:
        return None

    # Resolve the opponent abbrev against the registry: a combat-sport person
    # whose surname starts with the abbrev, distinct from the known fighter.
    from sqlalchemy import func, select
    from app.models.models import Entity, EntityAlias
    from app.services.entity_registry import KIND_PERSON

    family = (sport_key or "").split("_")[0].lower()
    stmt = (
        select(func.distinct(Entity.canonical_name))
        .join(EntityAlias, EntityAlias.entity_id == Entity.id)
        .where(
            Entity.kind == KIND_PERSON,
            EntityAlias.alias_type == "common_name",  # the surname alias
            EntityAlias.alias_norm.like(f"{_escape_like(opp_abbrev)}%", escape="\\"),
        )
    )
    if family:
        stmt = stmt.where(func.lower(Entity.sport_key).like(f"{_escape_like(family)}%", escape="\\"))
    names = [
        n for n in (await session.execute(stmt.limit(5))).scalars().all()
        if player_key(n) != known_key
    ]
    if len(names) == 1:
        return names[0]
    return None  # 0 or ambiguous — honest unknown, no guess


#: The Polymarket container suffixes that name the SAME fixture as their base
#: title. `_strip_more_markets` removes exactly these two, so the list below is
#: its inverse and the two must move together — a suffix added there and not
#: here would strip to a base name this lookup never asks for.
_POLYMARKET_CONTAINER_SUFFIXES = (" - More Markets", " - Player Props")


async def _polymarket_container_sibling_event_id(session, market) -> Optional[int]:
    """The event a sibling Polymarket container for this same fixture already holds.

    #5821. Polymarket mints a game as TWO or three parent containers, not one:
    the base event (`acle-ain-aln-2026-09-15`, the 3-way moneyline) and a
    companion whose ticker is that ticker plus `-more-markets`
    (`acle-ain-aln-2026-09-15-more-markets`, the 33 derivative markets). Each is
    a separate Gamma event with its own id, so each arrives here as its own
    id-less claim and — ruling 048 / gotcha #32, correctly — MINTS ITS OWN ROW.
    One fixture became two live cards: `/api/events/search?q=Al Nassr` served
    Al Ain–Al Nassr twice, events 15311506 and 15311503, both `live`.

    THIS IS NOT A RELAXATION OF RULING 048, and it is not a name-and-time
    absorption. Nothing is absorbed: no event is merged, no claim is moved, and
    the CREATE path below is untouched for every row that reaches it. What
    happens here is that a container which would have minted a SECOND row for a
    fixture we already hold links to that row instead — market→event linkage,
    which is L2 and has always been decided by name, not L1 event identity.

    Membership is decided by the venue's own structure, per notice 40, and by
    TWO independent venue-side signals rather than one:

    1. The title. Polymarket mints the companion's title as the base title plus
       a fixed suffix, so `_strip_more_markets` recovers the base EXACTLY — this
       is string equality on a string the venue composed, not a fuzzy join.
    2. `venue_game_start`, the kickoff Polymarket publishes for the fixture,
       which the ingest already stores in `market_metadata`. Measured on all
       four of tonight's pairs it is IDENTICAL across the pair while the stored
       `commence_time`s differ by ~30 minutes (those are Gamma `startDate`, the
       minute the market opened — see #5862, filed separately).

    The pair is SYMMETRIC and the lookup is deliberately order-independent,
    because the arrival order is not ours to choose: tonight the COMPANION
    minted first (event 15311503 at 04:23:51.777Z, base 15311506 at
    04:23:52.547Z, 0.77s later). A rule that only taught the companion to find
    its base would have fixed nothing on this specimen. So both sides strip to
    the same key and whichever arrives second attaches to whichever arrived
    first.

    Ambiguity is measured, not assumed: over 45 days, the 4,359 distinct
    (base title, `venue_game_start`) keys held by Polymarket parent containers
    have **0** collisions and **0** keys spanning more than one event
    (production, 2026-09-13 08:55Z). A key names at most one fixture.

    Returns ``None`` — i.e. falls through to today's CREATE, changing nothing —
    whenever the venue has not given us both signals. Rows minted before the
    ingest wrote `venue_game_start` therefore keep their current behaviour;
    repairing those is a backfill under D51, not a minting decision.
    """
    if market.source != "polymarket":
        return None

    metadata = getattr(market, "market_metadata", None) or {}
    venue_game_start = metadata.get("venue_game_start")
    if not venue_game_start or not str(venue_game_start).strip():
        return None

    from app.utils.prediction_market_matching import _strip_more_markets

    base_name = _strip_more_markets(market.name or "")
    if not base_name:
        return None

    # The base title and every container form of it. Spelled as an exact IN
    # list rather than a prefix/LIKE so a DIFFERENT fixture whose title merely
    # STARTS with this one's can never be swept in.
    candidate_names = [base_name] + [
        base_name + suffix for suffix in _POLYMARKET_CONTAINER_SUFFIXES
    ]

    from app.models.models import FuturesMarket

    sibling_event_id = (
        await session.execute(
            select(FuturesMarket.event_id)
            .where(
                FuturesMarket.source == "polymarket",
                FuturesMarket.event_id.isnot(None),
                FuturesMarket.id != market.id,
                FuturesMarket.name.in_(candidate_names),
                FuturesMarket.market_metadata["venue_game_start"].astext
                == str(venue_game_start),
            )
            .order_by(FuturesMarket.event_id)
            .limit(1)
        )
    ).scalar_one_or_none()

    return sibling_event_id


#: The `group_type` the Polymarket ingest writes on each decomposed child of a
#: game container. Only these share a fixture by construction; see below.
_POLYMARKET_SUB_MARKET_GROUP_TYPE = "polymarket_sub_market"

#: #9338 — how many distinct sibling rows the lookup reads. Production's worst
#: group held 5 (Polymarket 1092862, Van de Zandschulp v Royer, 2026-09-28); a
#: group AT the cap may hold more than we saw, so it is refused, never guessed.
_GROUP_SIBLING_HELD_CAP = 16

#: #9338 — the only states a clock-refused sibling row may be joined in. A
#: withdrawn (`suspended`) or finished row is where #8430's own specimen sat
#: (15317735, the pre-postponement Boyer row); a child is never parked there.
_GROUP_SIBLING_OPEN_STATUSES = ("scheduled", "live")


def _market_name_sides(name: Optional[str]) -> Optional[tuple[str, str]]:
    """The two sides a Polymarket child's title names, or None. Pure. #9600.

    The venue-labelled moneyline ("Mouilleron-Le-Captif: Billy Harris vs Felix
    Balshaw") reads through ``bare_matchup_sides``; the prop lines ("Harris vs.
    Balshaw: Match O/U 22.5") through ``extract_matchup``. Handicap titles
    ("Set Handicap: A (-1.5) vs B (+1.5)") read as neither and say nothing.
    """
    from app.utils.matchup_sides import bare_matchup_sides

    sides = bare_matchup_sides(name)
    if sides is not None:
        return sides[0], sides[1]
    matchup = extract_matchup(name or "")
    if matchup is None or not matchup.team_b:
        return None
    return matchup.team_a, matchup.team_b


def _group_pair_shape(names) -> Optional[bool]:
    """True: a doubles group. False: singles. None: its titles don't say. Pure. #9600.

    Only a title whose two sides agree on a shape votes, and the group has a
    shape only when every vote agrees.
    """
    shapes = set()
    for name in names:
        sides = _market_name_sides(name)
        if sides is None:
            continue
        shape = pair_shape(*sides)
        if shape is not None:
            shapes.add(shape)
    return shapes.pop() if len(shapes) == 1 else None


async def _held_rows_of_the_groups_shape(session, market, group_id, held):
    """``held`` without the rows whose sides are the other shape from the group. #9600.

    A row names a shape only when both of its sides agree (a slash on one side
    is a club, "Bodø/Glimt"), and a group only when its titles agree, so a
    group or row that says nothing keeps every row it had.
    """
    from app.models.models import Event, FuturesMarket

    names = [market.name] + list((
        await session.execute(
            select(FuturesMarket.name).where(
                FuturesMarket.source == "polymarket",
                FuturesMarket.group_id == group_id,
                FuturesMarket.id != market.id,
            )
        )
    ).scalars())
    group_shape = _group_pair_shape(names)
    if group_shape is None:
        return held
    rows = (
        await session.execute(
            select(Event.id, Event.home_team_name, Event.away_team_name)
            .where(Event.id.in_(held))
        )
    ).all()
    other_shape = {
        row.id for row in rows
        if pair_shape(row.home_team_name, row.away_team_name) not in (None, group_shape)
    }
    if other_shape:
        logger.info(
            "Not joining Polymarket child %s to event(s) %s (#9600) — group %s "
            "names a %s match and the row names the other shape",
            market.external_id, sorted(other_shape), group_id,
            "doubles" if group_shape else "singles",
        )
    return [event_id for event_id in held if event_id not in other_shape]


async def _polymarket_group_sibling_event_id(session, market) -> Optional[int]:
    """The event another child of this market's OWN Polymarket event already holds.

    #8430. The ingest decomposes one Gamma game event into a child row per
    condition (moneyline, set winner, totals, handicaps), all carrying
    ``group_id = polymarket:{gamma event id}``. When the matcher's best candidate
    for them was refused (#4965's venue-fixture guard, on a row left at the
    pre-postponement date), each child fell through to CREATE on its own and each
    minted a row: an id-less Polymarket claim never re-finds anything (ruling 048
    / gotcha #32), and a condition id anchors as a ``market``, never a ``game``.
    Boyer v Gorzny was minted four times per matcher run, three runs in a row.

    This is the claim dereferencing through its own provider's id, not a name
    absorption: the venue itself says these conditions are one event, and the
    matched path (`_try_link_market`) already sweeps every child of a group onto
    the event one of them matched. The create path is the only one that did not.

    Two venue-side signals, as in #5821:

    1. ``group_id`` — Polymarket's own event id. Scoped to
       ``polymarket_sub_market`` children, which the ingest writes only for a
       non-neg-risk multi-market GAME event.
    2. The venue fixture instant, via :func:`_check_polymarket_fixture_reason` —
       the same guard the matched path applies, so the sibling's row is refused
       here exactly when it would be refused as a match.

    Returns ``None`` — today's CREATE — when the group holds no linked child, or
    holds more than one distinct event (the venue's structure disagrees with ours
    and picking one would be a guess), or the fixture guard refuses.

    #9338 narrows the last two, because each of them MINTED — and a mint is the
    one outcome that can never be right for a child whose own event is already
    on a row. Read on production 2026-09-28: when Polymarket listed four new O/U
    lines for Van de Zandschulp v Royer (group 1092862), its six siblings sat on
    Kalshi's row 15319968, stamped with Kalshi's ESTIMATED start 05:00Z against
    the venue's 08:30Z. The guard refused it (3.5h), the first child minted, the
    group then spanned two rows, ``len(held) != 1`` refused the rest, and every
    later child minted too: five rows in twelve seconds. Tennis only, over 7
    days: 18 of 1,132 groups split, 48 extra rows; every other sport 0.

    (a) Several sibling rows: the ONE the fixture guard accepts is the answer.
        When two or more are accepted, the group was already split before the
        child arrived, and refusing mints yet another row beside them — Cretu v
        Rocha (group 1088321) went from three rows to five at 12:36Z on
        2026-09-28, the release after (a) shipped, because its siblings sat on
        two accepted twins. Every accepted row is the venue's one match, so
        the child joins the preferred of them: an open row (``scheduled``/
        ``live``) before a closed one, an anchored row (a provider id) before
        an id-less one, the row holding more siblings, then the oldest id. The
        pick is deterministic, so every later line lands on the same row and
        the group stops growing.
    (b) Exactly one sibling row, refused ONLY on the clock: join it when it
        carries no provider id (``espn_id``, ``external_id``,
        ``statpal_fixture_id`` all NULL) and is ``scheduled``/``live``. An
        unanchored row's start is itself another venue's guess — Kalshi's
        estimate (Sonego row 03:30Z vs venue 07:15Z), or the day before a move
        (Echargui v Dzumhur, 09-28 vs 09-29) — while the venue's own event id
        says this child and its siblings are one match. An anchored row's clock
        was reported by a schedule provider, so its refusal stands; and a
        withdrawn or finished row is not joined whatever it carries.
    """
    if market.source != "polymarket":
        return None
    if getattr(market, "group_type", None) != _POLYMARKET_SUB_MARKET_GROUP_TYPE:
        return None
    group_id = getattr(market, "group_id", None)
    if not group_id:
        return None

    from app.models.models import FuturesMarket

    siblings_on = {
        event_id: siblings
        for event_id, siblings in (
            await session.execute(
                select(FuturesMarket.event_id, func.count(FuturesMarket.id))
                .where(
                    FuturesMarket.source == "polymarket",
                    FuturesMarket.group_id == group_id,
                    FuturesMarket.group_type == _POLYMARKET_SUB_MARKET_GROUP_TYPE,
                    FuturesMarket.event_id.isnot(None),
                    FuturesMarket.id != market.id,
                )
                .group_by(FuturesMarket.event_id)
                .limit(_GROUP_SIBLING_HELD_CAP)
            )
        ).all()
    }
    held = list(siblings_on)
    if not held or len(held) >= _GROUP_SIBLING_HELD_CAP:
        return None

    from app.models.models import Event

    # #9600: the venue's id says the children are one match; it does not say
    # the ROW they sit on is that match. A singles group swept onto a doubles
    # row by the name gate stayed there through this join, however often
    # Phase 1.5 unlinked its legs. A row of the other shape is never the answer.
    held = await _held_rows_of_the_groups_shape(session, market, group_id, held)
    if not held:
        return None

    # (a) #9338: the guard picks among several rows; it no longer vetoes them all.
    accepted = [
        event_id
        for event_id in held
        if not await _check_polymarket_fixture_reason(session, event_id, market)
    ]
    if len(accepted) == 1:
        return accepted[0]
    if accepted:
        rows = (
            await session.execute(
                select(
                    Event.id,
                    Event.espn_id,
                    Event.external_id,
                    Event.statpal_fixture_id,
                    Event.status,
                    Event.event_tags,
                ).where(Event.id.in_(accepted))
            )
        ).all()
        if not rows:
            return None
        from app.utils.proven_duplicates import canonical_id_from_tags

        preferred = min(
            rows,
            key=lambda r: (
                canonical_id_from_tags(getattr(r, "event_tags", None)) is not None,
                r.status not in _GROUP_SIBLING_OPEN_STATUSES,
                not _is_sportsbook_row(r),
                r.espn_id is None
                and r.external_id is None
                and r.statpal_fixture_id is None,
                -siblings_on[r.id],
                r.id,
            ),
        )
        logger.info(
            "Joining Polymarket child %s to event %d (#9338) — its group %s is "
            "already split over %d rows the fixture guard accepts; not minting "
            "another",
            market.external_id, preferred.id, group_id, len(accepted),
        )
        return preferred.id
    if len(held) != 1:
        return None

    # (b) #9338: one row, refused on the clock alone.
    sibling_event_id = held[0]

    row = (
        await session.execute(
            select(
                Event.espn_id,
                Event.external_id,
                Event.statpal_fixture_id,
                Event.status,
            ).where(Event.id == sibling_event_id)
        )
    ).first()
    if row is None:
        return None
    espn_id, external_id, statpal_fixture_id, status = row
    if espn_id is not None or external_id is not None or statpal_fixture_id is not None:
        return None
    if status not in _GROUP_SIBLING_OPEN_STATUSES:
        return None
    logger.info(
        "Joining Polymarket child %s to unanchored event %d (#9338) — its "
        "siblings in group %s sit there; the fixture guard refused only the "
        "row's clock, which no schedule provider reported",
        market.external_id, sibling_event_id, group_id,
    )
    return sibling_event_id


def matchup_names_one_competitor(team_a: str, team_b: str) -> bool:
    """True when a parsed matchup's two sides are one competitor. Pure.

    The #175 degenerate guard's question. `names_match` alone over-answers it:
    its token-overlap stage scores `BetBoom Team` / `Team Yandex` at 0.5 on the
    shared word "team", so the guard read two clubs as one fighter and minted
    nothing (#9923 — `KXDOTA2GAME-26OCT010900BBTY`, and `Team Spirit` /
    `Team Falcons` the same way). `shared_token_rivals` is the veto built for
    exactly that shape: a shared word with a distinctive word on EACH side. A
    real one-competitor matchup (`Saint-Denis` / `Saint-Denis`, `Jones` /
    `Jon Jones`) has no distinctive word on at least one side, so it is never
    vetoed and the guard still fires.
    """
    from app.utils.name_normalization import names_match, shared_token_rivals

    return names_match(team_a, team_b) and not shared_token_rivals(team_a, team_b)


_WOMENS_SUFFIX_RE = re.compile(r"\s*\(W\)\s*$", re.IGNORECASE)
_ROAD_AT_HOME_RE = re.compile(r"\s+at\s+", re.IGNORECASE)


def strip_womens_suffix(name: str) -> tuple[str, bool]:
    """Strip a trailing Polymarket/Kalshi ``(W)`` women's marker from a team name.

    Returns ``(cleaned_name, had_suffix)``. Leaving ``(W)`` on ``team_b`` both
    polluted stored team names ("Notre Dame Fighting Irish (W)") and prevented
    club-based placement from resolving ``basketball_wncaab``, stranding 126 of
    146 live/scheduled women's college basketball rows in ``basketball_other``.
    """
    cleaned, count = _WOMENS_SUFFIX_RE.subn("", (name or "").strip())
    return cleaned.strip(), count > 0


def _market_uses_away_at_home(market_name: str, team_a: str, team_b: str) -> bool:
    """True when ``market_name`` explicitly spells ``<team_a> at <team_b>``."""
    if not market_name or not team_a or not team_b:
        return False
    a_low, b_low = team_a.lower(), team_b.lower()
    if " at " in a_low or " at " in b_low:
        return False
    m = _ROAD_AT_HOME_RE.search(market_name)
    if not m:
        return False
    before = market_name[: m.start()].lower()
    after = market_name[m.end() :].lower()
    return a_low in before and b_low in after


def orient_auto_created_matchup(
    team_a: str,
    team_b: str,
    *,
    sport_key: str,
    market_name: str = "",
    has_womens_suffix: bool = False,
    market_metadata: object = None,
    existing_home: Optional[str] = None,
    existing_away: Optional[str] = None,
) -> tuple[str, str]:
    """Return ``(home_team, away_team)`` for an auto-created event row.

    Women's college basketball markets on both Polymarket (``cwbb-*``,
    ``"<Away> vs. <Home> (W)"``) and Kalshi (``KXNCAAWBGAME``,
    ``"<Away> at <Home>"``) list the away team first (128 of 128 ESPN-matched
    ``(W)`` rows on production were reversed). Prefer an existing schedule-backed
    row's orientation when one is already present; otherwise apply US away-first
    orientation for women's college basketball / ``(W)`` / ``cwbb`` / explicit
    ``"<Away> at <Home>"`` wording, leaving all other sports on ``(team_a, team_b)``.
    """
    if existing_home and existing_away:
        return existing_home, existing_away
    slug = (
        market_metadata.get(POLYMARKET_EVENT_SLUG_KEY)
        if isinstance(market_metadata, dict)
        else None
    )
    is_wbb = (
        sport_key == "basketball_wncaab"
        or has_womens_suffix
        or polymarket_league_code(slug) == "cwbb"
    )
    if is_wbb or _market_uses_away_at_home(market_name, team_a, team_b):
        return team_b, team_a
    return team_a, team_b


async def _lookup_existing_wbb_orientation(
    session,
    team_a: str,
    team_b: str,
    commence_time: datetime,
) -> Optional[tuple[str, str]]:
    """Find an existing ``basketball_wncaab`` row's ``(home, away)`` within ±36h.

    Prefers non-synthetic (Odds API / ESPN schedule-backed) rows over market-born
    rows so an already-correct schedule row always dictates orientation.
    """
    from app.models.models import Event, Sport
    from app.utils.name_normalization import names_match as _names_match

    window_start = commence_time - timedelta(hours=36)
    window_end = commence_time + timedelta(hours=36)
    result = await session.execute(
        select(
            Event.home_team_name,
            Event.away_team_name,
            Event.external_id,
        )
        .join(Sport, Event.sport_id == Sport.id)
        .where(
            Sport.key == "basketball_wncaab",
            Event.commence_time >= window_start,
            Event.commence_time <= window_end,
        )
    )
    candidates = result.all()
    fallback: Optional[tuple[str, str]] = None
    for home_name, away_name, ext_id in candidates:
        if not home_name or not away_name:
            continue
        same_pair = (
            (_names_match(team_a, home_name) and _names_match(team_b, away_name))
            or (_names_match(team_a, away_name) and _names_match(team_b, home_name))
        )
        if not same_pair:
            continue
        is_schedule_backed = bool(ext_id) and not str(ext_id).startswith("pm_")
        if is_schedule_backed:
            return home_name, away_name
        if fallback is None:
            fallback = (home_name, away_name)
    return fallback


async def _create_event_from_prediction_market(session, matchup, market, now):
    """
    Auto-create an Event when a game-level prediction market has no matching Event.

    This handles sports that The Odds API doesn't cover (e.g., Olympics).
    The prediction market itself becomes the primary data source for the event.

    Returns the same dict format as _find_matching_event, or None if creation fails.
    """
    from app.models.models import Event, Sport, Team
    from app.utils.prediction_market_matching import (
        match_teams_to_event, _strip_sport_name_prefix, _strip_championship_suffix,
        bracket_refusal_reason, question_refusal_reason,
    )

    if not matchup or not matchup.team_a:
        return None

    # Q435: a PROP about a tennis match may not invent the match. This is the
    # writer that produced event 15295024 — a second row for Bublik v Wolf,
    # created by a set-winner market while the register's own event already
    # existed — and every prop that followed rendered on the twin. The prop is
    # not absorbed anywhere; it waits for its match segment to resolve.
    from app.utils.prediction_market_matching import is_kalshi_tennis_prop_ticker

    if market.source == "kalshi" and is_kalshi_tennis_prop_ticker(market.external_id):
        logger.debug(
            "Refusing auto-create from tennis prop %s (Q435) — a prop is not "
            "evidence that a match exists",
            market.external_id,
        )
        return None

    # #2871: same principle, the Polymarket shape. A title ending in a
    # dash-introduced market type ("… vs. … - Exact Score", "- Total Corners",
    # "- Halftime Result") is a derivative of a game, not evidence of one.
    # extract_matchup splits on " vs. ", so the market type rides into team_b
    # and the stamp below would name the away team "Lausanne-Sport - Total
    # Corners". Because an id-less Polymarket claim never absorbs (ruling 048),
    # each distinct suffix minted its own event: one real fixture became five
    # rows in /search. The game's own container market ("- More Markets") does
    # not match this and still creates the fixture normally.
    from app.utils.prediction_market_matching import is_derivative_market_name

    if is_derivative_market_name(market.name):
        logger.debug(
            "Refusing auto-create from derivative market '%s' (#2871) — a prop "
            "or period market is not evidence that a game exists",
            market.name,
        )
        return None

    # #5821, and it belongs exactly HERE, at the seam #2871 named and left open:
    # "The game's own container market ('- More Markets') does not match this
    # and still creates the fixture normally." It is the game — but the game may
    # already have a row, minted by the SIBLING container Polymarket publishes
    # for the same fixture. See `_polymarket_container_sibling_event_id` for the
    # two venue-side signals and why this is linkage, not absorption.
    #
    # BEFORE the create-refusal gates below, deliberately. Every one of them
    # (#4242's invented time, #2020's self-refuting create, #5544's covered
    # league) answers one question — "should we INVENT a row?" — and this path
    # invents nothing. A container that finds its sibling's event should link to
    # it whether or not we would have been willing to mint that event today;
    # falling through to a refusal would leave the market unlinked and the
    # fixture's derivative markets stranded, which is strictly worse than the
    # duplicate this removes.
    sibling_event_id = await _polymarket_container_sibling_event_id(session, market)
    if sibling_event_id is not None:
        team_match = match_teams_to_event(
            matchup, matchup.team_a, matchup.team_b,
            external_id=market.external_id,
        )
        logger.info(
            "Linking Polymarket container '%s' to event %d (#5821) — a sibling "
            "container for this fixture already holds it; not minting a second row",
            market.name, sibling_event_id,
        )
        return {
            "event_id": sibling_event_id,
            "home_team": matchup.team_a,
            "away_team": matchup.team_b,
            "yes_is_home": team_match["yes_is_home"] if team_match else True,
            # Nothing was created. The caller reads this to keep the
            # `auto_created_events` funnel counter honest — a link that reuses a
            # row is not a mint, and counting it as one would hide this ship's
            # whole effect behind an unchanged number.
            "auto_created": False,
            "container_sibling_link": True,
        }

    # #8430: the same seam, one level down — a CHILD of this market's own
    # Polymarket event already sits on a row. Same placement argument as #5821:
    # this invents nothing, so the create-refusal gates below do not apply.
    group_event_id = await _polymarket_group_sibling_event_id(session, market)
    if group_event_id is not None:
        team_match = match_teams_to_event(
            matchup, matchup.team_a, matchup.team_b,
            external_id=market.external_id,
        )
        logger.info(
            "Linking Polymarket child '%s' to event %d (#8430) — another child "
            "of group %s already holds it; not minting a second row",
            market.name, group_event_id, market.group_id,
        )
        return {
            "event_id": group_event_id,
            "home_team": matchup.team_a,
            "away_team": matchup.team_b,
            "yes_is_home": team_match["yes_is_home"] if team_match else True,
            "auto_created": False,
            "group_sibling_link": True,
        }

    # #3446 / CERT-2055: the same principle, the shape the other two miss.
    #
    # Q435 above catches tennis props BY TICKER; #2871 catches Polymarket
    # derivatives BY NAME, but only a DASH-introduced suffix. Kalshi's soccer
    # cup props are named with a COLON — "Toluca vs Leon: Regulation Time
    # Spread" — so `is_derivative_market_name` is False, the name parses as a
    # clean matchup, and #3446's deliberately broad `soccer` key is not in
    # `_ODDS_API_COVERED_PREFIXES`. Every gate above therefore says yes and a
    # prop with no candidate event mints its own fixture. Because the claim is
    # id-less it can never absorb (ruling 048), so the tie ends up as one row
    # per prop leg and every later prop renders on the twin.
    #
    # Keeping these prefixes out of `KALSHI_GAME_TICKER_PREFIXES` closes Pass 1
    # only; this closes Pass 2, the general scan, which selects by name. The
    # predicate reads the same set as that subtraction, so the two halves can
    # not drift apart.
    #
    # #7549: that last sentence was the intent and not the behaviour. Pass 1 is
    # subtracted by `_CLASSIFICATION_ONLY_PREFIXES` — the cup dict UNION the 29
    # `_UNSUPPORTED_LEAGUE_PREFIXES` — while this guard read only the cup half,
    # so the 29 were closed at Pass 1 and open here. Everything above then
    # happened to them verbatim: Kalshi names an Eredivisie leg "Feyenoord vs
    # Utrecht: Regulation Time Spread", the colon defeats the derivative test,
    # the name parses as a matchup, no candidate event is found, and the leg
    # mints a fixture it can never absorb. Feyenoord v FC Utrecht reached 57
    # rows for one match — a reader searching the club got 63 claimed games, 8
    # rendered, and a ● LIVE card for a match that had finished 5–0 four hours
    # earlier. Reading the union is the fix; the prefix lists are unchanged.
    #
    # LINKING IS UNTOUCHED. This writer runs only after `_find_matching_event`
    # found nothing, so refusing here costs a prop nothing except the fixture it
    # should never have invented — it still links the moment its tie exists.
    from app.utils.sport_keys import is_classification_only_ticker

    if market.source == "kalshi" and is_classification_only_ticker(
        market.external_id
    ):
        logger.debug(
            "Refusing auto-create from classification-only ticker %s "
            "(#3446/#7549) — the ticker proves a sport, not a fixture",
            market.external_id,
        )
        return None

    # Clean team names: strip sport name prefixes ("Ice Hockey USA" → "USA"),
    # championship suffixes ("Canada Medal" → "Canada"), and trailing "(W)"
    # women's markers ("Notre Dame Fighting Irish (W)" → "Notre Dame Fighting Irish").
    team_a = _strip_championship_suffix(_strip_sport_name_prefix(matchup.team_a.strip())).strip()
    team_b = _strip_championship_suffix(_strip_sport_name_prefix((matchup.team_b or "").strip())).strip()
    team_a, had_w_a = strip_womens_suffix(team_a)
    team_b, had_w_b = strip_womens_suffix(team_b)
    has_womens_suffix = had_w_a or had_w_b

    # Determine sport key from ticker or category
    sport_key = get_sport_prefix_from_ticker(market.external_id) if market.external_id else None

    # #175 Item 2 — combat degenerate guard. A fight-winner market names only ONE
    # competitor, so a matchup parsed from it degenerates to "Saint-Denis vs
    # Saint-Denis". Recover the real opponent from the ticker+registry; if we
    # can't (honest unknown), create NO event rather than a duplicate-person one.
    from app.utils.name_normalization import names_match as _names_match
    if team_a and (not team_b or matchup_names_one_competitor(team_a, team_b)):
        opponent = await _resolve_combat_opponent(
            session, market.external_id, team_a, sport_key
        )
        if opponent and not _names_match(team_a, opponent):
            team_b = opponent
        else:
            logger.debug(
                "Skipping auto-create for '%s' — degenerate combat matchup "
                "(one fighter, opponent unresolved): %s",
                market.name, team_a,
            )
            return None

    if not team_a or not team_b:
        return None

    # #2993: a bracket is not a game. Checked HERE, after every name mutation
    # above (prefix/suffix stripping, combat opponent recovery), because these
    # are the exact strings the stamp below writes onto the row.
    bracket_reason = bracket_refusal_reason(team_a, team_b)
    if bracket_reason:
        logger.debug(
            "Refusing auto-create from '%s' (#2993) — %s",
            market.name, bracket_reason,
        )
        return None

    # #3026: a question is not a game. Same boundary and the same reason it sits
    # here rather than in the parser — these are the strings the stamp writes.
    question_reason = question_refusal_reason(team_a, team_b)
    if question_reason:
        logger.debug(
            "Refusing auto-create from '%s' (#3026) — %s",
            market.name, question_reason,
        )
        return None

    # Q453: the ticker is consulted first and wins; this is the fallback for a
    # market whose only evidence of sport is the LLM's per-market guess. It
    # refuses `football` — see `auto_create_sport_key_from_category`.
    if not sport_key:
        sport_key = auto_create_sport_key_from_category(market.llm_sport_category)

    if not sport_key:
        logger.debug(
            "Cannot auto-create event for '%s' — no sport key determinable",
            market.name,
        )
        return None

    if _is_polymarket_mens_college_game(market):
        sport_key = "basketball_ncaab"

    # NEVER auto-create events for major sports covered by The Odds API.
    # These sports always have events from the Odds API; auto-creating from
    # prediction markets causes duplicates with wrong commence_times
    # (Kalshi uses market resolution date, not game date).
    if _sport_key_is_odds_api_covered(sport_key):
        logger.debug(
            "Skipping auto-create for '%s' — sport %s is covered by The Odds API",
            market.name, sport_key,
        )
        return None

    # NOTE (integrator/224 D52 rescue, 2026-09-06): this branch originally carried a
    # `_COMPREHENSIVELY_COVERED_FAMILIES` guard here, refusing auto-create when the
    # sport key came from the `llm_sport_category` fallback in a family the Odds API
    # covers end to end ("Missouri State vs. Texas A&M" would otherwise duplicate the
    # real americanfootball_ncaaf_fcs event). Master reached the same refusal first,
    # by a cleaner route: Q453's `auto_create_sport_key_from_category` returns None for
    # `football` (`LLM_CATEGORIES_THAT_MAY_NOT_CREATE_EVENTS`), so `sport_key` stays
    # unset and the "no sport key determinable" return above fires. The guard and the
    # `cat_prefix` it read were dropped as superseded by content, not as unwanted.

    # ── Unified event matching via Event Registry ──
    # Determine commence_time: use market's commence_time if reasonable,
    # otherwise use now (the market is probably live)
    #
    # #6715: on the GAME series' clock, not the derivative series' own. A Kalshi
    # soccer TOTAL/SPREAD/BTTS market publishes its occurrence exactly 60 minutes
    # later than the GAME market for the same fixture (183 of 183 venue
    # comparisons across six leagues — see `KALSHI_DERIVATIVE_SERIES_EXCESS`), so
    # minting an event from one hands every downstream reader an hour that the
    # 180-minute recovery pad cannot put back. `15312871` is the specimen: it
    # holds its own GAME market at 22:30Z and was minted at 23:30Z anyway, which
    # is why it recovered to 20:30Z against a 19:30Z kick-off, failed to fold, and
    # drew a second card in the La Liga "No result reported" rail.
    #
    # BEFORE the ±30-day clamp, so a normalised instant is what gets judged
    # reasonable, and before `auto_create_commence_time`, whose ticker arm
    # compares this value against the ticker's own date.
    commence_time = kalshi_game_scale_commence(market)
    if not commence_time or abs((commence_time - now).total_seconds()) > 86400 * 30:
        commence_time = now

    # #2020, half one: prefer the TICKER-derived time over Kalshi's own
    # `commence_time`. See `auto_create_commence_time` for the why.
    commence_time, commence_source = auto_create_commence_time(
        market, commence_time,
    )

    # #4242: REFUSE to date a game by the clock when the market's own start time
    # is 180+ days past. See `auto_create_time_is_invented` for the measured
    # loop — a resolved 2024 market minting a new row every seven hours, 70 of
    # them for one matchup, 24 of the 25 hits for /search?q=Whittaker.
    #
    # Placed HERE, after the ticker rescue above, so the code reads in the order
    # it decides: find a real start first, refuse only if none exists. The
    # predicate exempts any market with a parseable ticker date, so a Kalshi row
    # whose start the ticker reports is never reached by this.
    if auto_create_time_is_invented(market, now):
        logger.warning(
            "Refusing auto-create with an invented time (#4242): %s '%s' has "
            "commence_time=%s, %d+ days past, and no ticker-derived start — the "
            "row would be dated `now` and could never be found again, so the "
            "create cannot converge",
            market.external_id, market.name,
            market.commence_time.isoformat() if market.commence_time else None,
            AUTO_CREATE_STALE_MARKET_DAYS,
        )
        return None

    # #2020, half two: REFUSE to create a row this pipeline's own guard will
    # refuse to link. See `auto_create_self_refutes` for the measured loop.
    if auto_create_self_refutes(market, commence_time):
        logger.warning(
            "Refusing self-refuting auto-create (#2020): %s would create an event "
            "at commence=%s that _check_duplicate_kalshi_linkage_reason is "
            "guaranteed to refuse — the create cannot converge",
            market.external_id, commence_time.isoformat(),
        )
        return None

    # #5544: the covered-league refusal again, for the rows whose sport key
    # cannot SPELL the league. A market with no ticker lands in
    # `<prefix>_other`, which no covered prefix is a prefix of, so the prefix
    # test far above reads clean while the matchup is Brewers/Pirates. Ask the
    # clubs instead — see `covered_league_for_matchup` for the measured
    # MLB-vs-NPB split that rules out doing this by sport family.
    #
    # LAST, and deliberately so. This is the only refusal on the path that
    # touches the DB, and #2020's and #4242's call-site tests pass `session=None`
    # to prove their own predicates are reached before anything is read or
    # written. Putting a query ahead of them broke that contract and cost a
    # round trip on every market those two already refuse for free.
    covered_league = await covered_league_for_matchup(session, team_a, team_b)
    if covered_league:
        logger.info(
            "Skipping auto-create for '%s' (#5544) — %s would mint a %s row for "
            "a %s fixture, and the schedule is about to carry it",
            market.name, sport_key, sport_key, covered_league,
        )
        return None

    # #5576: the catch-all is a placement, not a fact. A market with no ticker
    # can only ever be keyed `<prefix>_other`, so ask the clubs which league
    # inside that family they actually play in — see
    # `placeable_league_for_matchup` for the four refusals and for why this
    # relabels the card without collapsing the twin beside it (ruling 048).
    #
    # AFTER the covered refusal above and not before it, because the two
    # questions are different and only one of them may stop a create: this one
    # never refuses a row, it only names it. The `_other` precondition lives
    # INSIDE the resolver, so a key the TICKER spelled costs no round trip and
    # cannot be second-guessed by a name lookup.
    #
    # #5576, the venue arm: when the market's own venue structure names the
    # competition (a `unl-` slug, a `KXUEFANLGAME` ticker), that IS the
    # placement, and the clubs' refusals below are not asked — see
    # `venue_placed_league` for why the season guard may be skipped and what
    # is still required. 60 Nations League rows sat on "Other Soccer" for want
    # of this on 2026-09-27.
    venue_league = await venue_placed_league(
        session, team_a, team_b, sport_key, market,
    )
    if venue_league:
        logger.info(
            "Placing '%s' (#5576, venue) — the venue lists %s v %s under %s",
            market.name, team_a, team_b, venue_league,
        )
        placed_league = None
        sport_key = venue_league
    else:
        placed_league = await placeable_league_for_matchup(
            session, team_a, team_b, sport_key,
        )
    # #6392: the fifth refusal. A club or a national side belongs to a
    # competition permanently in `teams`, so the four refusals above are all
    # satisfied by a matchup whose competition finished months ago — they placed
    # a 09-17 friendly into a World Cup whose final was 07-19. Ask whether the
    # league is actually running at THIS fixture's kickoff before relabelling.
    if placed_league and not await league_is_running_at(
        session, placed_league, commence_time,
    ):
        logger.info(
            "Refusing placement of '%s' (#6392/#7086) — %s v %s resolves to %s, "
            "but at %s that competition has nothing scheduled since %dd before, "
            "nothing at all after, no block of play longer than %dd, and no "
            "fixture of its own within %dd; leaving the row on %s. NOTE this "
            "refusal is PERMANENT for this market (CERT-3120): the row is "
            "created under the catch-all and linked, and rescans read only "
            "unlinked markets, so nothing revisits it when the schedule loads.",
            market.name, team_a, team_b, placed_league,
            commence_time.isoformat() if commence_time else None,
            _PLACEMENT_SEASON_WINDOW_DAYS,
            _PLACEMENT_SEASON_BLOCK_DAYS,
            _PLACEMENT_TOURNAMENT_WINDOW_DAYS,
            sport_key,
        )
        placed_league = None
    # #8636: the sixth refusal. The clubs say which league they PLAY in; the
    # venue says which competition THIS fixture is. Stuttgart v Heidenheim is
    # two Bundesliga clubs in a September club friendly (Polymarket slug
    # `clf-vfb-fch-…`), and the five refusals above placed it in the Bundesliga,
    # where it led Discover as "BUNDESLIGA · LIVE". When the market's own slug
    # names a competition and it is not the placed league, leave the row on the
    # catch-all — see `venue_refuses_placement` for the 11-of-44 measurement.
    if placed_league:
        venue_code = venue_refuses_placement(
            getattr(market, "market_metadata", None), placed_league,
        )
        if venue_code:
            logger.info(
                "Refusing placement of '%s' (#8636) — %s v %s resolves to %s by "
                "club, but the venue lists this fixture under league code '%s'; "
                "leaving the row on %s",
                market.name, team_a, team_b, placed_league, venue_code, sport_key,
            )
            placed_league = None
    if placed_league:
        logger.info(
            "Placing '%s' (#5576) — %s vs %s is a %s fixture, not %s",
            market.name, team_a, team_b, placed_league, sport_key,
        )
        sport_key = placed_league

    status = auto_create_status(commence_time, commence_source, now)
    external_id = f"pm_{market.source}_{market.external_id}"

    # Orient home vs away before creating the Event row. Women's college
    # basketball venues (Polymarket `cwbb-*` "(W)" and Kalshi `KXNCAAWBGAME`
    # "at") list Away first and Home second.
    market_meta = getattr(market, "market_metadata", None)
    slug_code = (
        polymarket_league_code(market_meta.get(POLYMARKET_EVENT_SLUG_KEY))
        if isinstance(market_meta, dict)
        else None
    )
    # #14046: two schools the placers could not read by whole name. A women's game
    # takes its league; a men's game waits for the schedule's row, the refusal every
    # covered league gets above (the market links to that row when it arrives).
    if sport_key == "basketball_other":
        college_league = await college_league_of_both_schools(
            session, team_a, team_b, womens=has_womens_suffix or slug_code == "cwbb",
        )
        if _sport_key_is_odds_api_covered(college_league):
            logger.info(
                "Skipping auto-create for '%s' (#14046) — %s and %s are both %s "
                "schools, and the schedule carries that league",
                market.name, team_a, team_b, college_league,
            )
            return None
        sport_key = college_league or sport_key

    existing_orientation: Optional[tuple[str, str]] = None
    if session is not None and (
        sport_key == "basketball_wncaab" or has_womens_suffix or slug_code == "cwbb"
    ):
        existing_orientation = await _lookup_existing_wbb_orientation(
            session, team_a, team_b, commence_time
        )
    home_team, away_team = orient_auto_created_matchup(
        team_a,
        team_b,
        sport_key=sport_key,
        market_name=market.name or "",
        has_womens_suffix=has_womens_suffix,
        market_metadata=market_meta,
        existing_home=existing_orientation[0] if existing_orientation else None,
        existing_away=existing_orientation[1] if existing_orientation else None,
    )

    from app.services.event_registry import (
        find_or_create_event, EventIdentity, EventClaim,
    )
    identity = EventIdentity(
        sport_key=sport_key,
        home_team_name=home_team,
        away_team_name=away_team,
        commence_time=commence_time,
        # #2020: say where the time came from. `kalshi_ticker` is a strictly
        # better provenance than the bare source name, because it records that
        # this is the TICKER's game time and not Kalshi's close time (gotcha #14)
        # — the distinction the duplicate loop turned on.
        commence_time_source=commence_source,
        # RULING 048: schedule_derived stays FALSE here, deliberately. This is the
        # population the ruling was written for. team_a/team_b were PARSED OUT OF
        # THE MARKET NAME or ticker — a label, not a dereference (ruling 042) — and
        # `commence_time` above may have just been replaced with `now`, which is not
        # a game time at all (gotcha #14). Kalshi and Polymarket also have no id
        # column on `events`, so arm A is unavailable too: there is nothing here to
        # anchor an absorption to, and #1779/#1798 are what absorbing anyway cost.
        #
        # DO NOT set this True to "fix" a duplicate. Duplicates are the declared,
        # bounded price; reconciliation drains them once a real id arrives. Setting
        # it True re-opens the path that blended two games onto one row.
        # `external_id` here is SYNTHETIC — `pm_{source}_{market.external_id}`.
        # `provider_id` carries what Kalshi/Polymarket actually call the thing,
        # which is the only string the anchor channel can key on (#2213). Without
        # it, `kalshi_anchor_key` finds no game token inside the `pm_kalshi_`
        # prefix and degrades to `id_kind='market'` — recorded, and permanently
        # unable to anchor. The rail would have written rows and resolved nothing.
        claim=EventClaim(
            market.source, external_id, provider_id=market.external_id
        ),
        status=status,
    )
    try:
        event, was_created = await find_or_create_event(session, identity)
    except ValueError as e:
        logger.warning(
            "Cannot auto-create event for '%s' — %s",
            market.name, e,
        )
        return None

    # Determine yes_is_home mapping against the oriented (home_team, away_team).
    team_match = match_teams_to_event(matchup, home_team, away_team, external_id=external_id)
    yes_is_home = team_match["yes_is_home"] if team_match else True

    logger.info(
        "Auto-created event %d for %s market '%s': %s (home) vs %s (away) [sport=%s, status=%s]",
        event.id, market.source, market.name,
        home_team, away_team, sport_key, status,
    )

    return {
        "event_id": event.id,
        "home_team": home_team,
        "away_team": away_team,
        "yes_is_home": yes_is_home,
        "auto_created": True,
    }


# =============================================================================
# Live Game Price Polling
# =============================================================================


def _live_polymarket_outcome_rows(
    market: Any, condition_id: str, outcome_lookup: dict[tuple[int, str], Any]
) -> tuple[list[tuple[Any, int | None]], str | None]:
    """Reach the existing parent or both binary children, within this market.

    The live poll used only the bare condition key. Decomposed game props are
    stored as condition_yes/condition_no, so a successful fetch left both
    visible sides unchanged. No identity is inferred and no outcome is created.
    """
    if not isinstance(condition_id, str) or not condition_id:
        return [], "missing_condition_id"
    bare = outcome_lookup.get((market.id, condition_id))
    yes = outcome_lookup.get((market.id, condition_id + "_yes"))
    no = outcome_lookup.get((market.id, condition_id + "_no"))
    if bare is not None:
        if yes is not None or no is not None:
            return [], "mixed_outcome_keys"
        return [(bare, None)], None
    if yes is None and no is None:
        return [], "outcomes_absent"
    if market.external_id != condition_id:
        return [], "condition_mismatch"
    if yes is None or no is None:
        return [], "incomplete_binary"
    return [(yes, 0), (no, 1)], None


def _live_polymarket_side(
    market: dict, outcome_name: str | None, expected_side: int | None = None
) -> int | None:
    """Verify a named side against its token position before using its book."""
    import json

    names = market.get("outcomes", [])
    try:
        names = json.loads(names) if isinstance(names, str) else names
    except (json.JSONDecodeError, TypeError):
        return None
    if (
        not isinstance(names, list)
        or len(names) != 2
        or not all(isinstance(n, str) for n in names)
    ):
        return None
    names = [name.strip() for name in names]
    if expected_side is not None and (
        not all(names) or names[0].casefold() == names[1].casefold()
    ):
        return None
    side = 0 if expected_side is None else expected_side
    if names[0].lower() not in ("yes", "no", ""):
        matches = [
            i
            for i, name in enumerate(names)
            if outcome_name and _fuzzy_team_match(outcome_name, name)
        ]
        if len(matches) != 1:
            return None
        side = matches[0]
    elif outcome_name and outcome_name.strip().lower() in ("yes", "no"):
        matches = [
            i
            for i, name in enumerate(names)
            if name.lower() == outcome_name.strip().lower()
        ]
        if len(matches) != 1:
            return None
        side = matches[0]
    if expected_side is not None and side != expected_side:
        return None
    return side


def _live_polymarket_quote(
    market: dict, outcome_name: str | None, *, expected_side: int | None = None
) -> tuple[float, float, float, int] | None:
    """Price the named binary side from the same book as the hourly writer."""
    from app.utils.polymarket_quote import current_polymarket_quote

    if market.get("closed"):
        return None
    probability = current_polymarket_quote(market.get("bestBid"), market.get("bestAsk"))
    if probability is None:
        return None
    side = _live_polymarket_side(market, outcome_name, expected_side)
    if side is None:
        return None
    bid = 0.0 if market.get("bestBid") is None else float(market["bestBid"])
    ask = 1.0 if market.get("bestAsk") is None else float(market["bestAsk"])
    if side == 1:
        return 1 - probability, 1 - ask, 1 - bid, side
    return probability, bid, ask, side


async def _write_live_polymarket_child(
    session: Any,
    outcome: Any,
    condition_id: str,
    values: dict[str, Any],
    *,
    last_price: float | None = None,
) -> bool:
    """Conditionally write a quote and its observation in the caller's transaction."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.utils.price_change_stamp import price_changed_at_value

    statement = (
        update(FuturesOutcome)
        .where(
            FuturesOutcome.id == outcome.id,
            FuturesOutcome.market_id == outcome.market_id,
            FuturesOutcome.external_id == outcome.external_id,
            FuturesOutcome.name.is_not_distinct_from(outcome.name),
            FuturesOutcome.current_probability.is_not_distinct_from(
                outcome.current_probability
            ),
            FuturesOutcome.current_yes_bid.is_not_distinct_from(
                outcome.current_yes_bid
            ),
            FuturesOutcome.current_yes_ask.is_not_distinct_from(
                outcome.current_yes_ask
            ),
            FuturesOutcome.last_updated.is_not_distinct_from(outcome.last_updated),
            FuturesOutcome.price_changed_at.is_not_distinct_from(
                getattr(outcome, "price_changed_at", None)
            ),
            FuturesOutcome.is_winner.is_not(True),
            FuturesOutcome.resolution_source.is_distinct_from("api_settlement"),
            select(FuturesMarket.id)
            .where(
                FuturesMarket.id == outcome.market_id,
                FuturesMarket.external_id == condition_id,
                FuturesMarket.source == "polymarket",
                FuturesMarket.status == "open",
            )
            .exists(),
        )
        .values(
            current_probability=values["current_probability"],
            current_american_odds=values["current_american_odds"],
            current_yes_bid=values["current_yes_bid"],
            current_yes_ask=values["current_yes_ask"],
            last_updated=values["last_updated"],
            probability_change_24h=values["probability_change_24h"],
            price_changed_at=price_changed_at_value(
                FuturesOutcome.current_probability,
                FuturesOutcome.price_changed_at,
                values["current_probability"],
            ),
        )
        .returning(FuturesOutcome.price_changed_at)
        .execution_options(synchronize_session=False)
    )
    result = await session.execute(statement)
    written = result.first()
    if written is None:
        return False
    # The same helper owns the delta and its evidence. A refused write records
    # neither, and the existing caller rollback removes both on any failure.
    await session.execute(
        pg_insert(FuturesOddsSnapshot).values(
            outcome_id=outcome.id,
            bookmaker="polymarket",
            probability=values["current_probability"],
            american_odds=values["current_american_odds"],
            yes_bid=values["current_yes_bid"],
            yes_ask=values["current_yes_ask"],
            last_price=last_price,
            captured_at=values["last_updated"],
        )
    )
    # The Core write is authoritative; never flush a second, unguarded ORM
    # assignment over a socket update before the existing market commit.
    for key, value in values.items():
        set_committed_value(outcome, key, value)
    set_committed_value(outcome, "price_changed_at", written[0])
    return True


def _clear_outcome_price(outcome, now, *, ask_ceiling: float | None = None) -> bool:
    """Take the price off one leg, or decline to. The shared body of the two
    clears below; it owns the CONDITIONS and the writes, never the reason.

    The callers record a withdrawal (#4356), an early settlement (#5896) or
    an explicit ask ceiling (#11995). Each keeps its own counter. This
    function applies the shared grade and calibration guards and reports
    whether the row changed.

    * ``is_winner is not True`` — never un-price a graded row (gotcha #21).
    * ``calibration_probability is None`` — never wipe a captured closing line,
      which is calibration's evidence.
    * Change the row only when a price is withdrawn or the ask ceiling changes.
      ``last_updated`` is a freshness gate other readers use.

    Deliberately does NOT stamp ``price_changed_at``: no write in this file
    stamps it, and setting it on withdrawals alone would make the column mean
    one thing for a price that moved here and another for a price that went
    away here. That gap is pre-existing and is not this repair's to close.
    """
    if outcome.is_winner is True:
        return False
    if outcome.calibration_probability is not None:
        return False
    if ask_ceiling is None:
        if outcome.current_probability is None:
            return False
    else:
        if outcome.resolution_source is not None:
            return False
        previous_ask = outcome.current_yes_ask
        if (
            outcome.current_probability is None
            and outcome.current_yes_bid == 0
            and previous_ask is not None
            and float(previous_ask) == ask_ceiling
        ):
            return False

    outcome.current_probability = None
    outcome.current_american_odds = None
    outcome.current_yes_bid = 0 if ask_ceiling is not None else None
    outcome.current_yes_ask = ask_ceiling
    # A 24h delta describing a price that no longer exists is not a delta.
    # Same finding as the sibling clear's #2024 consumer audit.
    outcome.probability_change_24h = None
    outcome.last_updated = now
    return True


#: How many stranded heroes one beat may take back. A bound rather than a
#: rotation because this population is a TRANSIENT — it exists only between a
#: venue's answer and its contest's kick-off — so there is no tail to starve
#: and no oldest-first floor to hold (gotcha #41 does not apply). Measured
#: 2026-09-16 08:5xZ on production: the whole population was **0 rows**, and
#: the one specimen that produced #6511 was a single event. The limit is here
#: so a matching outage that stranded thousands could not turn this backstop
#: into the thing that blows the beat's budget.
_STRANDED_HERO_SWEEP_LIMIT = 200

#: #6511 — THE HERO THE CLEAR ONLY STOPPED REFRESHING.
#:
#: 🔴 A SKIPPED WRITE IS NOT A WITHDRAWAL, and :func:`_clear_pre_kickoff_settled_outcome`
#: is built on the belief that it is. Its docstring states the coupling: clear
#: the leg, and the blend stage "leaves ``_compute_source_home_probability``
#: nothing to speak from and the ``win_probability_sources`` write is skipped".
#: That is true and it is not enough. Skipping stops a NEW grade being written;
#: it leaves the grade an EARLIER pass already stored exactly where it is, and
#: that stored key is the number the reader sees — the hero and the chart read
#: :attr:`Event.win_probability_sources`, never these rows. The same half-fix
#: #5031, #5273 and #5771 each paid for.
#:
#: Measured on production 2026-09-16 (#6511): ``/events/15313113`` served
#: **"Starts in 19m"** over a hero of **99% – 1%** for a doubles match the venue
#: had finalized 68 minutes earlier. Both legs read NULL the whole time — the
#: clear had worked perfectly — while the event went on carrying
#: ``{'kalshi': {'value': 0.99, …}}`` stamped at 07:01:13Z. **79 minutes**, ending
#: only when its own kick-off passed and "settled means settled" made the number
#: true again.
#:
#: SELECTED ON THE INVARIANT, NOT ON THE PATH, and that is the whole design. The
#: question this asks — *is a pre-kick-off event carrying a Kalshi hero that no
#: Kalshi leg on it backs?* — is decidable from the rows alone, so it is blind to
#: WHICH writer stranded the key and WHETHER that writer ran at all. It therefore
#: covers the four clearers that exist today (this beat's two, the hourly pass's
#: whole-book pair) plus ``kalshi_ws``, whose #5411 guard keys on
#: ``resolution_source`` and is inert on exactly this class because a contest we
#: have not started has nothing graded on it (#5419). A backstop keyed on a path
#: would have to be re-derived every time a fifth writer arrived.
#:
#: 🔴 AND IT FIRES ON A BOOK THAT IS ALREADY QUIET, which every path-keyed clear
#: cannot: #6511's specimen had been NULL for 67 minutes before the reader saw
#: it, so a withdrawal hung off "this pass cleared a leg" arrives exactly one
#: pass too late, forever. Nothing here reads what this pass did.
#:
#: The JOIN is the scope: an event with NO linked Kalshi market at all is the
#: PHANTOM-ORPHAN class, which :func:`_cleanup_orphaned_blend_sources` has owned
#: since #1163, and two sweeps with two opinions about one key is how they drift.
#: ``MIN(fm.id)`` only has to name a market that belongs to the event — the
#: withdrawal's own second arm decides whether the key goes, and that arm is
#: already true for every row this returns.
#: The book arm is interpolated from :data:`KALSHI_BOOK_SILENT_SQL` rather than
#: written here (#6535). It used to be inline; the chart repair needed the same
#: question against the same alias, and the module that owns it says why a
#: second copy is the drift rather than the convenience.
_KALSHI_STRANDED_PRE_KICKOFF_HERO_SQL = text(
    f"""
    SELECT e.id AS event_id,
           MIN(fm.id) AS market_id
      FROM events e
      JOIN futures_markets fm
        ON fm.event_id = e.id
       AND fm.source = 'kalshi'
     WHERE e.status = 'scheduled'
       AND e.commence_time > NOW()
       AND jsonb_exists(e.win_probability_sources, 'kalshi')
       AND{KALSHI_BOOK_SILENT_SQL.rstrip()}
     GROUP BY e.id, e.commence_time
     ORDER BY e.commence_time
     LIMIT :limit
    """
)


def _clear_pre_kickoff_settled_outcome(outcome, now, stats: dict) -> bool:
    """Take back a settlement this poller wrote as a price. #5896.

    The venue has declared this contract's ``result`` on a contest our own
    event row still calls ``scheduled`` with a future ``commence_time``. The
    number on the leg is therefore a GRADE, not a quote, and this beat is the
    writer that keeps putting it there.

    The twin of ``_refresh_linked_game_books``'s whole-book withdrawal and of
    ``_KALSHI_WITHDRAW_PRE_KICKOFF_LEG_SQL``, written — like its #4356 sibling
    — as Python tests on the ORM object rather than as a SQL ``WHERE``, because
    this poller updates through attribute assignment (gotcha #5).

    🔴 CLEARING THE LEG DOES NOT STOP THE HERO, and this docstring said it did
    (#6511). The blend stage later in this same beat reads these very ORM
    objects out of ``pop.outcomes_by_market``, so a leg with no price does
    leave ``_compute_source_home_probability`` nothing to speak from and the
    ``win_probability_sources`` write IS skipped for the event. All true — and
    a skipped write is not a withdrawal. It stops a NEW grade being stored; the
    grade an earlier pass already stored stays exactly where it is, and that
    key is the number the page renders. Measured on production: 79 minutes of
    "Starts in 19m" over a 99% hero with both legs NULL throughout.

    So this function still does not go near the event row — but not because the
    coupling makes it unnecessary. The event row is taken back by
    :data:`_KALSHI_STRANDED_PRE_KICKOFF_HERO_SQL` at the end of the beat, keyed
    on the INVARIANT rather than on this clear, so that a book already quiet
    when the beat starts is covered too. Read that statement's note before
    reasoning about who withdraws the hero.
    """
    if not _clear_outcome_price(outcome, now):
        return False
    stats["kalshi_pre_kickoff_settled_cleared"] += 1
    return True


def _clear_withdrawn_outcome(outcome, now, stats: dict) -> bool:
    """Take the price off a leg the venue has withdrawn. #4356, CERT-2384's repair.

    The twin of the CLEAR in ``_refresh_linked_game_books``, carrying the same
    three conditions for the same three reasons — but written as Python tests
    on the ORM object rather than as a SQL ``WHERE``, because this poller
    updates through ORM attribute assignment and mixing a Core ``update()`` into
    its flush ordering is gotcha #5.

    The three conditions and the writes now live in ``_clear_outcome_price``,
    which #5896's sibling clear shares — behaviour here is unchanged, and the
    conditions being one object rather than two copies is the point.
    """
    if not _clear_outcome_price(outcome, now):
        return False
    stats["kalshi_outcomes_withdrawn_cleared"] += 1
    return True


#: The celery `task_time_limit` that KILLS this beat, mirrored here so the
#: budget below can be sized off the bound that is actually enforced rather
#: than off the 120 s cadence, which enforces nothing. The mirror is asserted
#: against `app.tasks.CELERY_CONFIG` in
#: `tests/test_live_poll_budget_5767.py` — two records of one capability that
#: are allowed to drift are how a margin silently becomes negative.
_LIVE_POLL_HARD_KILL_SECONDS = 300

#: What the beat keeps back for its final commit, its terminal and its log
#: line — the work that has to happen AFTER the last loop stops.
_LIVE_POLL_BUDGET_MARGIN_SECONDS = 60

#: What the beat gives itself before it stops cleanly and reports `partial`.
#: A SIGKILLed fork writes no verdict, so the 300 s kill left `successes`,
#: `failures`, `consecutive_failures` and `health` frozen at their pre-deploy
#: values while the poll was in fact running and writing (#5767). DERIVED from
#: the bound above rather than written out: a budget that has to be re-typed
#: when the limit moves is a margin that goes negative in silence.
_LIVE_POLL_BUDGET_SECONDS = (
    _LIVE_POLL_HARD_KILL_SECONDS - _LIVE_POLL_BUDGET_MARGIN_SECONDS
)

#: The wall on ONE first-venue call, and the reason the floor below is a floor
#: rather than an aspiration (CERT-2774). The stage deadline is tested BEFORE a
#: fetch, so it bounds when a venue stops ADMITTING work, never when it stops
#: RUNNING: the last item admitted a millisecond inside the boundary then runs
#: for as long as the venue takes, and the reserve it was supposed to leave is
#: gone. Bounding the item is the only thing that turns a reserved share into a
#: guarantee. 20 s against a venue whose calls are normally well under one.
_LIVE_POLL_VENUE_CALL_TIMEOUT_SECONDS = 20

#: The smallest fetch window a venue with ANY rows is allowed to be left with.
#: A purely PROPORTIONAL reserve is not a floor either, and CERT-2774's 100:1
#: population is the proof: one Polymarket key beside a hundred Kalshi ones
#: reserves 1/101 of the window — about 1.4 s — which is less than a single
#: call, so the "reserve" could not buy even one fetch. A share is only a floor
#: once it cannot be smaller than the work it is reserved for.
#:
#: BOTH VENUES, since #6514. For three revisions this bound the reserve only
#: and the other venue took the remainder clamped at zero, so the sentence
#: above was true of whichever venue was in the majority and false of the other
#: — 18 Kalshi calls against 134 Polymarket keys admitted the Kalshi arm for
#: 0.0 s on production. A floor that one side cannot fall through is a share.
_LIVE_POLL_MIN_VENUE_FLOOR_SECONDS = 20

#: The share of the budget the VENUE-FETCH stages may spend. The stages after
#: them write `win_probability_sources` — the number the reader actually sees
#: on the page — and they are database-only and quick. Letting ~100 fetches and
#: their rate-limit sleeps consume the whole budget would refresh the outcome
#: rows and never stamp the event, which is #5682's exact symptom arriving by a
#: second road: rows fresh, page stale.
_LIVE_POLL_FETCH_BUDGET_SHARE = 0.6


#: The scheme half of a Polymarket ``group_id``, minted ``polymarket:{event.id}``
#: by ``app/tasks/polymarket.py``. Named here rather than shared because the
#: literal is spelled out in eight other modules and unifying them is a refactor
#: with no reader behind it; what this constant buys is that the rung below
#: tests the scheme it documents.
_LIVE_POLYMARKET_PM_KEYS = (
    "conditionId",
    "outcomes",
    "closed",
    "bestBid",
    "bestAsk",
    "lastTradePrice",
)
_LIVE_POLL_MAX_CONSECUTIVE_429 = 3
_LIVE_POLL_429_COOLDOWN_SECONDS = 1.0


def _project_live_polymarket_event(event_data: Any) -> Any:
    """Keep only the fields live polling reads from a Gamma event payload (#14798)."""
    if not event_data or not isinstance(event_data, dict):
        return event_data
    raw_markets = event_data.get("markets")
    if not isinstance(raw_markets, list):
        return {"markets": [] if raw_markets is None else raw_markets}
    return {
        "markets": [
            {k: pm[k] for k in _LIVE_POLYMARKET_PM_KEYS if k in pm}
            if isinstance(pm, dict)
            else pm
            for pm in raw_markets
        ]
    }


_POLYMARKET_GROUP_ID_SCHEME = "polymarket"


def _polymarket_gamma_event_id(market) -> Optional[str]:
    """The Gamma **event** id to fetch prices for one Polymarket market row.

    #5823. The live poll used to read ``market.external_id`` here, and for a
    decomposed sub-market that column holds the **condition id**, not the event
    id — ``sub_market_metadata`` in ``app/tasks/polymarket.py`` mints it that way
    on purpose, and stamps the event id beside it. Gamma's ``/events/{id}``
    answers **422** to a bare hex condition id, so every one of those rows spent
    a call to be told it had asked the wrong question.

    Nothing was lost by it: the sub-markets of an event are all priced by the
    ONE successful fetch of their parent row (the loop below matches the
    returned markets by ``conditionId``, not by the row it fetched for). So the
    cost was never missing prices — measured 2026-09-13 05:08Z, 0x rows and
    numeric rows were equally fresh, 1 m 48 s. The cost was:

    * **~59 wasted venue calls a pass**, charged against the fetch window the
      floor above exists to ration — the second venue's guarantee paid for
      requests that could not return anything;
    * **~59 needless recoveries a pass.** A 422 is an HTTP fact and touches no
      transaction, but it lands in the generic ``except`` and ``_recover`` does
      the full Postgres dance anyway: rollback, ``expunge_all``, and a complete
      re-read of the population;
    * and a **permanently dishonest verdict** — ``terminal`` is ``"complete"``
      only when ``session_recoveries`` is 0, so every pass reported ``partial``
      and ``incompletes_24h`` sat at 18 with nothing actually incomplete.

    The cascade, and why each rung is here rather than one of the others.
    Measured over the 9,165 linked open Polymarket rows on production
    2026-09-13 05:2xZ, the three rungs partition it exactly:

    1. ``market_metadata->>'polymarket_event_id'`` — **9,006 rows** (all 6,150
       numeric-``external_id`` parents, where it equals ``external_id`` in
       6,150 of 6,150 cases and so changes nothing, plus 2,856 sub-markets
       where it is the whole repair). This is the contract: the minter writes
       it, and ``backfill_winners``/``repair_polymarket_*`` already address
       Gamma through it.
    2. ``group_id``'s second segment when the scheme is ``polymarket:`` **and**
       the tail is all digits — the remaining **159 rows**, every one of which
       has one. ``polymarket.py``'s own docstring names this the established
       fallback for a row minted before the key existed, while warning it is "a
       column that happens to contain the id, not a contract that promises it"
       — hence the two tests, and hence its position below the contract rather
       than beside it. The scheme half was added after the fact (#5823
       follow-up): the digit test alone admitted ``kalshi:12345``, a shape no
       row carries today — all 709,772 Polymarket rows holding a ``group_id``
       are ``polymarket:`` with a numeric tail, measured on production
       2026-09-13 08:09Z, so this narrowing moves nothing live and exists so a
       future scheme cannot be handed to Gamma as an event id.
    3. ``external_id`` — reached by nothing in today's population, kept so the
       function can never return ``None`` for a row that has any id at all and
       so the behaviour of a row this code has not seen is the OLD behaviour,
       not a skip.

    Deduping on the value this returns is what removes the wasted calls: seven
    sub-markets of Gamma event ``1014623`` now collapse onto their parent's
    single fetch instead of raising seven 422s beside it.
    """
    metadata = getattr(market, "market_metadata", None)
    if isinstance(metadata, dict):
        minted = metadata.get("polymarket_event_id")
        if minted is not None and str(minted).strip():
            return str(minted).strip()

    group_id = getattr(market, "group_id", None)
    if group_id:
        # `polymarket:{event.id}`. BOTH halves are tested, because either alone
        # admits a row this rung has no claim on: the digit test alone lets a
        # foreign scheme with a numeric tail (`kalshi:12345`) contribute its
        # tail as a Gamma event id, and the scheme test alone would hand Gamma
        # whatever a `polymarket:`-prefixed row happened to carry.
        scheme, _, tail = str(group_id).partition(":")
        tail = tail.strip()
        if scheme.strip() == _POLYMARKET_GROUP_ID_SCHEME and tail.isdigit():
            return tail

    external_id = getattr(market, "external_id", None)
    if external_id is not None and str(external_id).strip():
        return str(external_id).strip()
    return None


@dataclass
class _LivePollPopulation:
    """One live-poll beat's rows, addressable BY ID (#5682).

    The live poll used to hold every row it had loaded in local lists and write
    them all inside ONE transaction. A single database error — in production an
    asyncpg ``DeadlockDetectedError`` on **102 of 111 starts** in the 24 h to
    2026-09-12 17:06Z — therefore cost the beat twice over: everything already
    priced was rolled back, and every statement after it raised
    ``PendingRollbackError`` until the closing ``commit()`` took the task down
    with it. Live events served event-level stamps up to 5 h 35 m behind their
    own outcome rows: the fetch reached the market, the write never landed.

    The repair is Phase 2's discipline (gotcha #13) — a commit boundary per
    market — and it needs this object because of gotcha #6: ``rollback()``
    expires every persistent instance in the session, ``expire_on_commit=False``
    notwithstanding. A loop iterating preloaded instances therefore has its
    UNREACHED rows expired by the failure of an earlier one, and the next
    attribute read raises ``MissingGreenlet`` outside the per-item catcher —
    trading a lost beat for a differently-lost beat. So every loop in the poll
    iterates IDS and resolves them here, and a recovery rebuilds this object
    from the database before the next id is touched.
    """

    rows: list
    markets_by_id: dict
    event_by_market_id: dict
    outcome_lookup: dict
    outcomes_by_market: dict
    live_event_ids: set

    @classmethod
    def empty(cls) -> "_LivePollPopulation":
        """The fail-closed population: every id resolves to nothing.

        Used when the re-read after a rollback itself fails. The beat then
        finishes doing nothing rather than raising, because the rows it already
        committed are the point and a raise here would report the whole pass as
        thrown — the exact false signal this repair exists to remove.
        """
        return cls([], {}, {}, {}, {}, set())


#: How far ahead a `scheduled` event's KALSHI markets join the 2-minute poll.
#: Not a setting: the Kalshi arm is one REST call per market, and its load is
#: not what #10090's decision L moved.
_LIVE_POLL_KALSHI_UPCOMING_HOURS = 3

#: The POLYMARKET arm's window, and its bounds when the env is set.
LIVE_POLL_PM_UPCOMING_HOURS_DEFAULT = 3
LIVE_POLL_PM_UPCOMING_HOURS_MIN = 1
LIVE_POLL_PM_UPCOMING_HOURS_MAX = 12


def _live_poll_pm_upcoming_hours_env() -> int:
    """#10090 — env `LIVE_POLL_PM_UPCOMING_HOURS`, read once at import.

    Missing or blank is the default, 3 (the window as it always was, and the
    Kalshi arm's). A whole number is clamped to 1..12 with one warning when it
    moves; anything else is the default with one warning.

    Decision L (Alex, 2026-10-30, ALEX-DECISIONS item 42) narrows the
    Polymarket socket to live + 3 h (`PM_WS_UPCOMING_HOURS`) and stretches THIS
    window to 6 h, so a game 3-6 h out is priced by the 2-minute poll rather
    than by the hourly one. The two are set together; neither alone is L.

    A changed value reaches the beat on RESTART ONLY. The poll runs on the main
    app's `realtime` worker, and a Heroku config change restarts it.
    """
    raw = os.environ.get("LIVE_POLL_PM_UPCOMING_HOURS")
    if raw is None or not raw.strip():
        return LIVE_POLL_PM_UPCOMING_HOURS_DEFAULT
    try:
        hours = int(raw.strip())
    except ValueError:
        logger.warning(
            "live poll: LIVE_POLL_PM_UPCOMING_HOURS=%r is not a whole number of "
            "hours; using %d", raw, LIVE_POLL_PM_UPCOMING_HOURS_DEFAULT,
        )
        return LIVE_POLL_PM_UPCOMING_HOURS_DEFAULT
    clamped = min(
        max(hours, LIVE_POLL_PM_UPCOMING_HOURS_MIN), LIVE_POLL_PM_UPCOMING_HOURS_MAX
    )
    if clamped != hours:
        logger.warning(
            "live poll: LIVE_POLL_PM_UPCOMING_HOURS=%r is outside %d..%d; using %d",
            raw, LIVE_POLL_PM_UPCOMING_HOURS_MIN, LIVE_POLL_PM_UPCOMING_HOURS_MAX,
            clamped,
        )
    return clamped


LIVE_POLL_PM_UPCOMING_HOURS = _live_poll_pm_upcoming_hours_env()


async def _load_live_poll_population(session, now) -> _LivePollPopulation:
    """Read the beat's linked markets, their events, and their outcomes.

    Split out of :func:`_poll_live_prediction_market_prices` so the SAME read
    serves the first pass and every post-rollback recovery. Two reads, both
    batched: one join for the rows, one ``IN`` for their outcomes.
    """
    from app.models.models import Event, FuturesMarket, FuturesOutcome

    # Live events OR events starting soon. Pre-game prop prices undergo price
    # discovery in the hours before game time — polling only live events misses
    # this entirely and leaves props with 1-2 snapshots from the 2h full-poll
    # interval. "Soon" is per venue since #10090: Kalshi 3 h, Polymarket
    # `LIVE_POLL_PM_UPCOMING_HOURS` (default 3, so the default is the old read).
    kalshi_upcoming_cutoff = now + timedelta(hours=_LIVE_POLL_KALSHI_UPCOMING_HOURS)
    polymarket_upcoming_cutoff = now + timedelta(hours=LIVE_POLL_PM_UPCOMING_HOURS)
    result = await session.execute(
        select(FuturesMarket, Event)
        .join(Event, FuturesMarket.event_id == Event.id)
        .where(
            FuturesMarket.source.in_(["kalshi", "polymarket"]),
            FuturesMarket.event_id.isnot(None),
            or_(
                Event.status == "live",
                and_(
                    Event.status == "scheduled",
                    Event.commence_time.isnot(None),
                    Event.commence_time > now,
                    or_(
                        and_(
                            FuturesMarket.source == "kalshi",
                            Event.commence_time <= kalshi_upcoming_cutoff,
                        ),
                        and_(
                            FuturesMarket.source == "polymarket",
                            Event.commence_time <= polymarket_upcoming_cutoff,
                        ),
                    ),
                ),
            ),
        )
        # #5767: STALEST FIRST. A pass that cannot finish needs an ordering or
        # its tail is permanently dark (gotcha #41) — and this one cannot
        # finish: on 2026-09-12 every beat after the #5682 deploy was killed at
        # the 300 s hard limit partway through an unordered population, so the
        # same rows were reached every beat and the same rows were never
        # reached. The sort key is the very number the ship is about: the
        # event-level stamp this market's source last wrote.
        #
        # TEXT, not a cast. Every writer of this key uses
        # `datetime.now(timezone.utc).isoformat()`, so the values are
        # fixed-offset ISO-8601 and sort lexicographically in chronological
        # order; casting would order identically and would raise the whole
        # query on one malformed stamp, which is a worse trade for a tiebreak.
        # A leg never written at all is NULL and sorts FIRST — it is the
        # stalest thing there is.
        #
        # #6179 — AND THE SECOND TERM IS WHAT KEEPS THAT NULL GROUP FROM BEING
        # A LIVELOCK. The key above is one an entire CLASS of rows can never
        # advance: a derivative market has no home-team win probability to
        # blend, so `Torino vs Roma: Total Goals`, `… : Spread`, `… : BTTS` and
        # single tennis matches have no `kalshi` key on their event and never
        # will. They are NULL, they sort first, and — with `id` as the only
        # tiebreak — they sort in the SAME order every beat. Measured on
        # production 2026-09-14 16:26Z: 17 such Kalshi markets held the head of
        # a 107-row order, the beat reached 11 of them, and position 12
        # (`60949849`, a LIVE tennis match) had not been fetched in 15 h 36 m.
        # A work queue whose priority key the work cannot advance starves at
        # the head, which is gotcha #41 arriving through the repair for it.
        #
        # So: when the blended stamp cannot tell two rows apart, prefer the one
        # THIS LOOP has not touched in longest. `FuturesOutcome.last_updated` is
        # the touch-stamp the fetch below writes unconditionally (models.py:957
        # — "when did the poller last SEE this row", explicitly not "when did
        # the price move"), so it is a quantity the work does advance, on every
        # class of row, including the ones that can never own a blended stamp.
        #
        # A SECOND TERM AND NOT A COALESCE, deliberately: the two quantities are
        # not the same thing and must not be blended into one. Rows that DO
        # carry a blended stamp keep the primary ordering #5767 reasoned about,
        # byte for byte; this only orders within a tie. Correlated rather than
        # joined so the population read stays two statements — measured against
        # today's ordering on production, 9.8/8.2 ms -> 25.5/20.3 ms on 676
        # rows, which buys back a 2.8-second admission window.
        #
        # No explicit `.correlate(FuturesMarket)`: it was written, and the
        # mutant that deletes it compiles BYTE-IDENTICAL SQL because
        # `FuturesMarket` is already in the enclosing FROM and SQLAlchemy
        # correlates it on its own. An equivalence mutant is code to delete,
        # not a guard to add a test for — and the correlation predicate itself
        # is pinned by `test_live_poll_fetch_share_6179.py`, which reads the
        # compiled statement, so the protection is the assertion and never the
        # call.
        .order_by(
            func.jsonb_extract_path_text(
                Event.win_probability_sources, FuturesMarket.source, "updated_at"
            ).asc().nullsfirst(),
            select(func.max(FuturesOutcome.last_updated))
            .where(FuturesOutcome.market_id == FuturesMarket.id)
            .scalar_subquery()
            .asc()
            .nullsfirst(),
            FuturesMarket.id.asc(),
        )
        # #9047: THE EVENT'S BOX SCORE STAYS IN THE DATABASE. The join hands
        # back the event once PER MARKET — 8,081 rows on 129 events at
        # 2026-09-27 19:05Z — and the asyncpg dialect json-decodes every JSONB
        # value on every row at fetch time, before the identity map collapses
        # the duplicates. `box_score_data` was 35 MB of that text per read,
        # ~114 MB of dicts held at once, in a child on a 1 GB dyno that ran
        # over quota during the NFL slate with this task in flight at 17 of 18
        # R14s. Nothing on the beat's path reads it. `raiseload` so a future
        # reader fails loudly by name instead of lazy-loading inside the async
        # session.
        #
        # `win_probability_sources` (7 MB) is NOT deferred, though the beat's
        # own code only orders on it in SQL: `_check_and_fix_inversion` calls
        # `session.get(Event, ...)`, which returns THIS identity-mapped row, and
        # reads the attribute off it. A deferred column there would raise.
        .options(
            defer(Event.box_score_data, raiseload=True),
            # #14798: `FuturesMarket` is distinct per linked row (~8,000+ rows on
            # a heavy slate). `description`, `hook_description`, `category_tags`,
            # `market_tags`, and `image_url` are never read on the live-poll path;
            # defer them with `raiseload=True` while keeping `market_metadata`
            # (`_polymarket_gamma_event_id`) and all read scalar columns selected.
            defer(FuturesMarket.description, raiseload=True),
            defer(FuturesMarket.hook_description, raiseload=True),
            defer(FuturesMarket.category_tags, raiseload=True),
            defer(FuturesMarket.market_tags, raiseload=True),
            defer(FuturesMarket.image_url, raiseload=True),
        )
    )
    rows = list(result.all())

    markets_by_id: dict = {}
    event_by_market_id: dict = {}
    live_event_ids: set = set()
    for market, event in rows:
        markets_by_id[market.id] = market
        event_by_market_id[market.id] = event
        live_event_ids.add(event.id)

    # Batch-load all outcomes for linked markets to avoid N+1
    outcome_lookup: dict = {}
    outcomes_by_market: dict = {}
    if markets_by_id:
        outcomes_result = await session.execute(
            select(FuturesOutcome).where(
                FuturesOutcome.market_id.in_(list(markets_by_id))
            )
        )
        for o in outcomes_result.scalars().all():
            if o.external_id:
                outcome_lookup[(o.market_id, o.external_id)] = o
            outcomes_by_market.setdefault(o.market_id, []).append(o)

    return _LivePollPopulation(
        rows=rows,
        markets_by_id=markets_by_id,
        event_by_market_id=event_by_market_id,
        outcome_lookup=outcome_lookup,
        outcomes_by_market=outcomes_by_market,
        live_event_ids=live_event_ids,
    )


async def _poll_live_prediction_market_prices():
    """
    Fast-poll current prices for prediction markets linked to LIVE events.

    Unlike the full Kalshi/Polymarket polling tasks (which run hourly and scan
    the entire catalog), this task is targeted: it only fetches prices for
    markets already linked to events that are currently live. This enables
    2-minute polling frequency without hitting rate limits.

    For Kalshi: Fetches market data via the /markets endpoint filtered by
    event_ticker, parses it through ``KalshiAPIService.parse_markets`` and
    prices it with the 2-hour poll's own ``_kalshi_yes_probability`` policy.
    Both of those are load-bearing (#3569): ``get_markets`` hands back the
    venue's RAW JSON, and this branch used to read the cent-based
    ``yes_bid``/``yes_ask``/``last_price`` keys off it, which the venue no
    longer emits at all — so it skipped every Kalshi market on every beat
    while still counting the fetch.

    For Polymarket: Fetches event data from the Gamma API to get current
    outcomePrices (one call per event).

    After updating FuturesOutcome.current_probability, writes win_prob_snapshots
    so the OddsChart trend line updates in near-real-time.
    """
    import asyncio
    import json
    import time

    from sqlalchemy.dialects.postgresql import insert as pg_insert

    # The market/event/outcome rows are read by `_load_live_poll_population`
    # (#5682), which owns their query; what is still needed HERE is the
    # snapshot table this loop writes and the event row it stamps.
    from app.models.models import Event, FuturesOddsSnapshot
    from app.tasks.snapshots import _create_or_update_win_prob_snapshot
    from app.utils.futures_rank import rerank_market_field_stmt  # #6598
    from app.utils.odds_math import probability_to_american

    stats = {
        "live_events": 0,
        "linked_markets": 0,
        "kalshi_fetched": 0,
        "polymarket_fetched": 0,
        "outcomes_updated": 0,
        # #6598 / CERT-3182: rows whose `rank` this beat corrected after moving
        # the price it is derived from. Reported unconditionally — the statement
        # is a no-op on a field that did not cross, so 0 is the healthy reading
        # and its absence is the one that means the wiring is gone.
        "ranks_rederived": 0,
        # #3569: Kalshi-only counters. `kalshi_fetched` counts REQUESTS and
        # incremented happily throughout the outage, and `outcomes_updated` is
        # shared with Polymarket — which writes thousands of rows a beat — so
        # neither could distinguish "Kalshi had nothing to say" from "the
        # Kalshi branch never wrote anything at all". These two can: an
        # updated:0 / unreadable:0 beat that fetched N markets is the dead
        # branch's exact signature.
        "kalshi_outcomes_updated": 0,
        "kalshi_books_unreadable": 0,
        "kalshi_outcome_unmatched": 0,
        # #4356 (CERT-2384's repair). Kept apart from `kalshi_books_unreadable`
        # for the same reason those two are kept apart from each other: a leg
        # the venue has WITHDRAWN is a fact about the listing, an unreadable
        # book is a fact about the quote, and one number cannot say both.
        "kalshi_outcomes_withdrawn_cleared": 0,
        # #5896, and kept apart from the withdrawn counter for the same reason
        # that one is kept apart from `books_unreadable`. A leg the venue took
        # BACK and a leg the venue ANSWERED are opposite facts: the first has
        # no result and can never have one, the second has nothing BUT a
        # result. `_legs` counts every answered leg this beat declined to
        # price; `_cleared` counts the subset where an artifact was actually on
        # the row and came off. `_legs` high with `_cleared` 0 is the healthy
        # steady state (the refusal holding, nothing left to take back) and is
        # NOT a dead branch — which is the reading `kalshi_outcomes_updated: 0`
        # alone would invite.
        "kalshi_pre_kickoff_settled_legs": 0,
        "kalshi_pre_kickoff_settled_cleared": 0,
        # #6511. The event-row half of the two counters above, and it is a
        # SEPARATE number on purpose: those two describe legs in
        # `futures_outcomes`, which no reader has ever seen, and this one
        # describes the key in `win_probability_sources`, which is the hero on
        # the page. The specimen had `_cleared` working perfectly and the page
        # still wrong for 79 minutes, so a run where these disagree is the
        # normal case, not an alarm — and collapsing them would have reported
        # that run as a clean one.
        "kalshi_stranded_heroes_cleared": 0,
        "futures_snapshots_written": 0,
        "snapshots_written": 0,
        "snapshots_deduped": 0,
        # #8910: blend readings older than the stamp already stored for their
        # source (the WS lane wrote a later price mid-pass). 0 on a quiet beat
        # is healthy; high during goals is the refusal doing its job.
        "stale_readings_refused": 0,
        "pregame_marks_written": 0,
        # #9083: Polymarket legs left out of a pin because their book was empty.
        "pregame_mark_empty_book_legs_refused": 0,
        # #5682. `commits` counts the beat's DURABLE boundaries — the number of
        # times work stopped being losable. `deadlocks` and `session_recoveries`
        # count what the single-transaction shape used to hide inside one
        # thrown task: the former names the class, the latter counts every
        # rollback the pass survived, deadlock or not.
        "commits": 0,
        "deadlocks": 0,
        "session_recoveries": 0,
        # #14798: venue HTTP/transport refusals are counted apart from DB
        # recoveries so a 429 or network blip never forces rollback + full
        # population reload while still marking incomplete beats `partial`.
        "venue_fetch_errors": 0,
        "kalshi_rate_limited": 0,
        "polymarket_rate_limited": 0,
        "errors": [],
    }

    # #9083 (CERT-3639): the Polymarket book THIS poll read, per outcome id. The
    # outcome's stored bid/ask keep the last reported value when a read omits a
    # side, so a book that has just emptied can still carry a stale 0.61 bid on
    # the row. The pregame pin judges emptiness from this dict when the leg was
    # read this poll, and from the stored columns only when it was not.
    polymarket_fresh_books: dict[int, tuple[Optional[float], Optional[float]]] = {}
    # #9083 (after-check RED 2026-09-27 14:04Z): the Polymarket legs this poll
    # read and then declined to price (no trade and no bid, a price outside
    # (0, 1), a phantom midpoint). Their row still holds an older poll's price,
    # which the pin must not take as this poll's consensus.
    polymarket_unpriced_reads: set[int] = set()
    # CERT-3652: the legs cleared from the set above since the last durable
    # boundary. A clear is only as real as the price write it stands for; if
    # the snapshot INSERT or the commit fails, `_recover` rolls the row back to
    # the older price and puts these legs back, so the pin cannot take the
    # restored number as this poll's.
    polymarket_cleared_since_commit: set[int] = set()
    # #12581: only successful price writes may date a headline input. Keep
    # immutable witnesses with this already bounded pass, not on ORM objects.
    from app.utils.aggregation import PricedOutcomeRead, priced_outcome_read_time

    committed_price_reads: dict[int, PricedOutcomeRead] = {}
    pending_price_reads: dict[int, PricedOutcomeRead] = {}

    now = datetime.now(timezone.utc)

    # #5767: the beat's two deadlines, taken from a monotonic clock at the top
    # so nothing downstream can compute a time that only ever drifts ahead.
    _started_at = time.monotonic()
    #: The window the VENUE-FETCH stages share. It is a window and not a single
    #: deadline because the two venues each get a floor of it — see the
    #: per-venue deadlines derived from it once the populations are known.
    _venue_fetch_window = (
        _LIVE_POLL_BUDGET_SECONDS * _LIVE_POLL_FETCH_BUDGET_SHARE
    )
    import httpx

    _deadline = _started_at + _LIVE_POLL_BUDGET_SECONDS
    #: stage -> items the budget cost this beat. Empty means the pass finished.
    budget_stops: dict[str, int] = {}
    rate_limit_stops: dict[str, int] = {}

    def _out_of_budget(stage: str, deadline: float, remaining: int) -> bool:
        """True when *stage* must stop now; records what stopping cost.

        The count is the reason this returns rather than raising: a beat that
        stopped 40 markets short is a different fact from one that stopped 2
        short, and `terminal: partial` alone cannot say which.
        """
        if time.monotonic() < deadline:
            return False
        budget_stops[stage] = budget_stops.get(stage, 0) + max(remaining, 0)
        return True

    async def _handle_venue_fetch_error(
        venue: str,
        item_key: str,
        exc: BaseException,
        remaining_after_current: int,
        consecutive_429: int,
    ) -> tuple[int, bool]:
        """Record a venue HTTP/transport failure without running DB `_recover()`.

        Returns ``(updated_consecutive_429, should_stop_stage)``.
        """
        stats["venue_fetch_errors"] += 1
        stats["errors"].append(f"{venue}_{item_key}: {str(exc)[:100]}")
        is_429 = (
            isinstance(exc, httpx.HTTPStatusError)
            and exc.response is not None
            and exc.response.status_code == 429
        )
        if is_429:
            rl_key = f"{venue}_rate_limited"
            stats[rl_key] = stats.get(rl_key, 0) + 1
            consecutive_429 += 1
            if consecutive_429 >= _LIVE_POLL_MAX_CONSECUTIVE_429:
                rate_limit_stops[venue] = max(remaining_after_current, 0)
                logger.warning(
                    "live poll: stopping %s fetch stage after %d consecutive 429s "
                    "(%d remaining)",
                    venue,
                    consecutive_429,
                    rate_limit_stops[venue],
                )
                return consecutive_429, True
            await asyncio.sleep(_LIVE_POLL_429_COOLDOWN_SECONDS)
            return consecutive_429, False
        await asyncio.sleep(0.3)
        return 0, False

    from app.utils.nonvenue_live_push import (
        publish_committed_nonvenue_frames,
        queue_committed_rest_frame,
        rest_publication_scope,
        rest_stamp_returning,
    )

    # #10090 item 4: one Redis client for the pass's per-event publications.
    async with get_task_session() as session, rest_publication_scope(session):
        pop = await _load_live_poll_population(session, now)

        if not pop.rows:
            logger.debug("No live or upcoming linked prediction markets to poll")
            # A finished run over an empty population, not a declined one: at
            # 4am there are no live games to price, and every unit this beat
            # owed — zero of them — is done. `no_work` is reserved for a run
            # that deliberately banked nothing it could have banked.
            stats["terminal"] = "complete"
            return stats

        stats["live_events"] = len(pop.live_event_ids)
        stats["linked_markets"] = len(pop.rows)

        # #5682: THE BEAT'S PLAN IS A LIST OF IDS. Fixed here, resolved against
        # `pop` one item at a time, because a recovery replaces `pop` wholesale
        # and any list of instances captured now would be expired rows by the
        # time the loop reached them (gotcha #6).
        kalshi_ids = [m.id for m, _e in pop.rows if m.source == "kalshi"]
        polymarket_ids = [m.id for m, _e in pop.rows if m.source != "kalshi"]

        # #5767 repair (CERT-2770): EVERY VENUE GETS A FLOOR OF THE FETCH BUDGET.
        #
        # The stalest-first ordering is computed over the COMBINED population and
        # then split into these two lists, which run as two sequential loops. The
        # first cut gave both loops the same `_fetch_deadline`, so the venue that
        # runs first could spend all of it: with 1,327 Kalshi keys ahead of 428
        # Polymarket keys, a slow Kalshi stage ends the fetch window before one
        # Polymarket call is made, every beat, forever. That is gotcha #41's
        # permanently-dark tail arriving through the repair for it — and it is
        # WORSE than an unordered pass, because the starvation is now systematic
        # rather than random.
        #
        # Each venue is reserved its PROPORTIONAL share, and the reserve is
        # subtracted from whoever runs first rather than added to whoever runs
        # last. Kalshi may use the whole window minus Polymarket's share;
        # Polymarket's own deadline is the full window, so anything Kalshi leaves
        # unspent still falls to it. Nothing is wasted and neither venue can be
        # zeroed by the other's population.
        #
        # Proportional and not a fixed 50/50 on purpose: the two populations are
        # wildly unequal and a fixed split would hand 428 keys the same seconds as
        # 1,327, starving the big venue to feed the small one. A share of zero is
        # correct when a venue has no rows — the loop does not run.
        # CERT-2774 — AND THE FLOOR IS ENFORCED AT DISPATCH, which a share alone
        # never was. Two holes, both measured, both closed here:
        #
        #   1. a proportional reserve can be smaller than one call. The grader's
        #      100:1 population reserves Polymarket 1/101 of the window, ~1.4 s.
        #      `_LIVE_POLL_MIN_VENUE_FLOOR_SECONDS` is the answer: a venue with
        #      rows is never left less than one call's worth.
        #   2. the deadline gates ADMISSION, not COMPLETION. The last Kalshi item
        #      admitted just inside the boundary then runs unbounded, and eats the
        #      reserve it was supposed to leave. Reproduced 1/1 at 100 Kalshi keys
        #      x 2 s: Kalshi 72, Polymarket 0. So Kalshi's admission boundary is
        #      pulled back by the per-item wall as well as the floor, and the wall
        #      is REAL (`asyncio.wait_for` on the call itself) — subtracting a
        #      number for an overshoot nothing actually bounds would be arithmetic
        #      pretending to be a guarantee.
        #
        # #6179 — AND THE SHARE IS COUNTED IN CALLS, NOT IN ROWS, because calls
        # are the thing the FETCH window pays for. Polymarket's loop caches by
        # Gamma event id: every sub-market of an event is priced by the one
        # fetch of its parent, so its rows and its requests are different
        # numbers by a wide margin. Measured on production 2026-09-14 16:26Z:
        # 569 Polymarket rows resolve to 153 distinct fetch keys against
        # Kalshi's 107 rows / 107 keys, so a row-counted reserve took
        # 144 x 569/676 = 121.2 s and left Kalshi 144 - 121.2 - 20 = **2.8 s**
        # of a 144-second window — 11 of 107 markets fetched, the same 11 every
        # beat, while the pass as a whole finished in 60 s of its 240 s budget.
        # A reserve that over-counts its own work by 3.7x is not a floor for the
        # venue it protects, it is a ceiling on the other one. Counted in keys
        # the same population reserves 144 x 153/260 = 84.7 s and Kalshi's
        # window is 39.3 s, which fits all 107.
        #
        # Rows with no fetch key are excluded on the same principle: the loop
        # `continue`s past them without a request, so they are not work this
        # window has to buy.
        _polymarket_fetch_keys = {
            _key
            for _mid in polymarket_ids
            if (_market := pop.markets_by_id.get(_mid)) is not None
            and (_key := _polymarket_gamma_event_id(_market)) is not None
        }
        _kalshi_calls = len(kalshi_ids)
        _polymarket_calls = len(_polymarket_fetch_keys)
        # Both venues can be call-less while `pop.rows` is non-empty (every
        # Polymarket row missing its event id, no Kalshi rows), so this total
        # is NOT the row count's guaranteed-positive one — guard the divide.
        _venue_total = _kalshi_calls + _polymarket_calls
        # Each venue's two per-venue quantities, named once and used by both
        # sides of the split below: the floor it may not be pushed under, and
        # the wall the OTHER venue must leave for its own last admitted item.
        # Zero when a venue has no calls to make — the single-venue common case
        # must keep the whole window, or this repair costs every ordinary beat.
        _polymarket_floor = (
            _LIVE_POLL_MIN_VENUE_FLOOR_SECONDS if _polymarket_calls else 0.0
        )
        _polymarket_wall = (
            _LIVE_POLL_VENUE_CALL_TIMEOUT_SECONDS if _polymarket_calls else 0.0
        )
        _polymarket_reserve = (
            max(
                _venue_fetch_window * (_polymarket_calls / _venue_total),
                _polymarket_floor,
            )
            if _polymarket_calls
            else 0.0
        )
        # #6514 — AND THE FLOOR IS TWO-SIDED, which it had never been. Every
        # revision above applied `_LIVE_POLL_MIN_VENUE_FLOOR_SECONDS` to the
        # reserve only, and handed the OTHER venue the remainder clamped at
        # ZERO. The constant's own docstring promises "the smallest fetch
        # window a venue with ANY rows is allowed to be left with" and it was
        # implemented for exactly one of the two venues, so the guarantee held
        # for whichever venue happened to be in the majority. Measured on
        # `worker-realtime` 2026-09-16, four consecutive passes 08:14–08:20Z:
        #
        #     kalshi_fetched=0   kalshi_outcomes_updated=0
        #     budget_stops={'kalshi_fetch': 18}
        #
        # `budget_stops == len(kalshi_ids)` means `_out_of_budget` was true at
        # `_seen = 0`: the loop broke before its first request. With k=18 and
        # p=134 keys, `144 - max(144 x 134/152, 20) - 20 = -2.9 -> 0`. Kalshi's
        # window was positive only while `p < 6.2k`. #6179 measured the same
        # arithmetic with the populations the other way round and fitted, which
        # is why it read as correct: the loser is whoever is in the minority.
        #
        # What a zero-second arm costs is NOT stale prices — the `worker-ws`
        # socket keeps those rows fresh, and 0 of the beat's own population sat
        # over 30 min behind. It is that two REFUSE-TO-WRITE gates live only
        # inside this loop: #5896's pre-kickoff settled-book refusal and
        # #4356's `_clear_withdrawn_outcome`. A starved arm cannot fire either,
        # and neither can it restore the artifact, so the counters read exactly
        # like a clean pass — `kalshi_pre_kickoff_settled_legs: 0` means "the
        # refusal held" and "the stage never started" alike (gotcha #53).
        #
        # So the remainder is floored at one call's worth rather than at zero.
        # The floor beats the share, in both directions: the majority venue's
        # PROPORTIONAL claim yields, its FLOOR does not.
        #
        # AND THE FLOOR IS ITSELF CAPPED, because a floor is a claim on a
        # window and cannot exceed the window it is claimed from. Two things
        # the cap holds, neither theoretical:
        #
        #   1. the venue that runs SECOND keeps its own floor. Polymarket runs
        #      against the full window, so its worst case is whatever Kalshi
        #      holds plus Kalshi's per-item wall. Capping Kalshi at
        #      `window - polymarket_floor - wall` is what makes the guarantee
        #      two-sided rather than merely relocated.
        #   2. a beat whose clock is ALREADY SPENT has a zero-length fetch
        #      window, and a 20-second floor taken out of a window that does
        #      not exist would admit fetches the budget has no room for at all.
        #      #5767's own arms reach this — `test_it_stops_before_the_first_
        #      fetch_and_returns_partial` and its two siblings go red against
        #      an uncapped floor, which is how this branch was found rather
        #      than reasoned about.
        #
        # Below `window >= 2 x floor + wall` the cap starts clipping Kalshi's
        # floor and #6514 returns in a quieter form, so that relationship
        # between four constants declared hundreds of lines apart is asserted
        # in `test_live_poll_venue_floor_6514.py` rather than restated here.
        # The trailing `0.0` is the degenerate case only: it can now be reached
        # solely when the cap has already forced the floor to zero or below,
        # never — as in #6514 — with a floor that the window could afford.
        #
        # `if _kalshi_calls` mirrors the reserve above and is INERT, said here
        # so nobody hunts for the test that holds it: this deadline is read in
        # one place, the Kalshi loop, which has no items to admit when the
        # count is zero. It is symmetry for the reader, not a branch — and a
        # test arm asserting it would be vacuous.
        _kalshi_floor = min(
            _LIVE_POLL_MIN_VENUE_FLOOR_SECONDS if _kalshi_calls else 0.0,
            _venue_fetch_window - _polymarket_floor - _polymarket_wall,
        )
        _kalshi_admission_window = max(
            _venue_fetch_window - _polymarket_reserve - _polymarket_wall,
            _kalshi_floor,
            0.0,
        )
        _kalshi_fetch_deadline = _started_at + _kalshi_admission_window
        # The FULL window, deliberately: Polymarket runs second, so its deadline
        # is the global one and it inherits every second Kalshi did not use.
        _polymarket_fetch_deadline = _started_at + _venue_fetch_window

        # #5682: the counters that describe WRITES, as opposed to the ones that
        # describe what the venue said. A write counter that survives the
        # rollback of the write it counted is a lying counter — and it would lie
        # in the one direction that hides this outage, reporting prices the
        # database threw away. Fetch/observation counters are NOT here: the
        # request really was made and the book really was unreadable.
        _durable_counters = (
            "outcomes_updated",
            "kalshi_outcomes_updated",
            "kalshi_outcomes_withdrawn_cleared",
            # #5896. Here for the same reason its withdrawn twin one line up is,
            # and its `_legs` sibling is deliberately NOT: `_cleared` counts a
            # WRITE this pass made, so a rollback that threw the write away must
            # take the number with it or the counter lies in the one direction
            # that hides the outage — reporting a settlement we took back that
            # is still on the row. `kalshi_pre_kickoff_settled_legs` counts what
            # the VENUE said (this contract is answered), which stays true
            # whatever the database does with our write.
            "kalshi_pre_kickoff_settled_cleared",
            # #6511. A prune this pass made, so it belongs here for exactly the
            # reason its sibling above does: a rollback that threw the DELETE
            # away must take the number with it, or the beat reports a hero
            # withdrawn that is still on the page — the one direction of lie
            # that hides this defect instead of showing it.
            "kalshi_stranded_heroes_cleared",
            "futures_snapshots_written",
            "snapshots_written",
            "snapshots_deduped",
            "pregame_marks_written",
        )
        committed_counts = {k: stats[k] for k in _durable_counters}

        async def _commit_boundary() -> None:
            """Make this item's writes durable and let go of its locks.

            The lock window was previously the WHOLE pass — including ~100
            venue fetches and their 0.3 s rate-limit sleeps — against a matcher
            and a WebSocket fast lane writing the same rows. That window is
            what deadlocked; per-item commits collapse it to one market.
            """
            await session.commit()
            stats["commits"] += 1
            committed_price_reads.update(pending_price_reads)
            pending_price_reads.clear()
            committed_counts.update({k: stats[k] for k in _durable_counters})
            polymarket_cleared_since_commit.clear()
            # #10090 item 4: a stamp's frame goes out now that it is durable.
            await publish_committed_nonvenue_frames(session)

        async def _recover(label: str, exc: Exception) -> None:
            """Record one item's failure and hand the pass back a usable session.

            Modelled on Phase 1's :func:`_abandon_attempt`, for the same reason:
            a Postgres error aborts the transaction, so every later statement
            raises ``PendingRollbackError`` until someone rolls back. Rolling
            back expires the instances the rest of the pass was going to use, so
            the expired ones are expunged and the population is re-read before
            the next id is resolved.
            """
            nonlocal pop
            # The database threw this item's writes away; the numbers that
            # counted them go with it, back to the last durable boundary.
            for _counter in _durable_counters:
                stats[_counter] = committed_counts[_counter]
            # CERT-3652: the rollback restores each such leg's older price, so
            # the leg is unpriced again.
            polymarket_unpriced_reads.update(polymarket_cleared_since_commit)
            pending_price_reads.clear()
            polymarket_cleared_since_commit.clear()
            if "deadlock" in str(exc).lower():
                stats["deadlocks"] += 1
            stats["errors"].append(f"{label}: {str(exc)[:100]}")
            stats["session_recoveries"] += 1
            try:
                await session.rollback()
            except Exception:
                # A rollback that itself fails means the connection is gone.
                # There is nothing left to undo and nothing to add to the error
                # already recorded; re-raising would turn one lost market into
                # a lost beat, which is the defect.
                pass
            expunge_all = getattr(session, "expunge_all", None)
            if expunge_all is not None:
                try:
                    expunge_all()
                except Exception:  # pragma: no cover — see the rollback above
                    logger.debug(
                        "expunge after %s failed; the session is already gone",
                        label,
                    )
            try:
                pop = await _load_live_poll_population(session, now)
            except Exception as reload_exc:
                # Fail closed: every remaining id resolves to nothing and the
                # beat ends quietly, keeping what it has already committed.
                stats["errors"].append(
                    f"reload_after_{label}: {str(reload_exc)[:100]}"
                )
                pop = _LivePollPopulation.empty()

        # ── Fetch Kalshi prices ────────────────────────────────────────
        if kalshi_ids:
            from app.services.kalshi_api import KalshiAPIService

            # #3569: the 2-hour poll's price policy, imported rather than
            # restated. A second dialect for reading one venue's book is how
            # this branch drifted out of the venue's schema unnoticed.
            # Both IMPORTED from the 2-hour poll, never re-derived here. One
            # price policy per venue, and — #4356 — one definition of "the venue
            # took this leg back": two writers that disagreed about which legs
            # are real is the whole defect CERT-2384 blocked on.
            from app.tasks.kalshi import _is_withdrawn_leg, _kalshi_yes_probability
            from app.utils.kalshi_empty_book import ask_with_zero_bid

            # #5896, and the same rule one line up: ONE definition of "the
            # venue has answered this contract" and ONE of "our row says it has
            # not started", shared with the two hourly writers rather than
            # restated here. Two writers that disagreed about which legs are
            # real is what CERT-2384 blocked on; two that disagree about which
            # legs are OVER is the same defect with the sign flipped.
            from app.utils.futures_liveness import event_pre_kickoff, venue_answered

            service = KalshiAPIService()
            try:
                kalshi_consecutive_429 = 0
                for _seen, market_id in enumerate(kalshi_ids):
                    # #5767: the fetch stages stop first and leave the stamping
                    # stages their share. The population is stalest-first, so
                    # what is dropped here is the freshest end of it.
                    if _out_of_budget(
                        "kalshi_fetch",
                        _kalshi_fetch_deadline,
                        len(kalshi_ids) - _seen,
                    ):
                        break
                    market = pop.markets_by_id.get(market_id)
                    if market is None:
                        # Unlinked or gone since the plan was made, or dropped
                        # by a recovery's re-read. The next beat is 2 min away.
                        continue
                    # Captured as a plain string BEFORE any write: the error
                    # path below cannot read it off an expired instance.
                    event_ticker = market.external_id
                    try:
                        # Kalshi external_id is the event ticker.
                        #
                        # CERT-2774: WALLED, because this is the call whose
                        # overrun ate Polymarket's reserve. The stage deadline
                        # is checked before the fetch, so without a wall here
                        # one slow venue call crosses the whole window no matter
                        # what the arithmetic above reserved. The wall bounds the
                        # WAIT, which is exactly the quantity the budget is
                        # about — it makes no claim about the request the venue
                        # may still be serving, and it does not need to.
                        #
                        # #14798: venue fetch runs in its own inner `try` BEFORE
                        # any DB write; HTTP/transport refusals never call `_recover`.
                        try:
                            markets_data, _ = await asyncio.wait_for(
                                service.get_markets(
                                    event_ticker=event_ticker,
                                    status=None,  # Get all statuses
                                    limit=10,
                                ),
                                timeout=_LIVE_POLL_VENUE_CALL_TIMEOUT_SECONDS,
                            )
                        except asyncio.TimeoutError:
                            # CERT-2774: the wall firing is a DIFFERENT FACT from
                            # the venue erroring, and `_recover` would roll back
                            # cleanly for no transaction.
                            kalshi_consecutive_429 = 0
                            stats["kalshi_calls_walled"] = (
                                stats.get("kalshi_calls_walled", 0) + 1
                            )
                            logger.warning(
                                "live poll: kalshi call for %s hit the %ss wall",
                                event_ticker,
                                _LIVE_POLL_VENUE_CALL_TIMEOUT_SECONDS,
                            )
                            continue
                        except (httpx.HTTPStatusError, httpx.RequestError) as e:
                            kalshi_consecutive_429, _stop = (
                                await _handle_venue_fetch_error(
                                    "kalshi",
                                    str(event_ticker),
                                    e,
                                    len(kalshi_ids) - _seen - 1,
                                    kalshi_consecutive_429,
                                )
                            )
                            if _stop:
                                break
                            continue
                        kalshi_consecutive_429 = 0
                        kalshi_read_at = datetime.now(timezone.utc)
                        stats["kalshi_fetched"] += 1

                        # Update outcomes with fresh prices.
                        #
                        # #3569: parse through the service. `get_markets`
                        # returns the venue's RAW JSON, and this loop used to
                        # read `yes_bid`/`yes_ask`/`last_price` off it and
                        # divide by 100 — keys the venue stopped emitting
                        # entirely (only `*_dollars`/`*_fp` now, measured
                        # 2026-09-06), so every market fell through to the
                        # `else: continue` while `kalshi_fetched` still
                        # counted the request. `parse_markets` already owns
                        # the dollars-then-cents cascade, and the parsed
                        # values are DECIMAL probabilities — do not scale them.
                        # #5896. Read ONCE per market, not once per leg: the
                        # event clock cannot change inside a book, and a
                        # per-leg call would be the same question asked N
                        # times with N chances to drift.
                        pre_kickoff = event_pre_kickoff(
                            pop.event_by_market_id.get(market_id), now=now
                        )

                        for km in service.parse_markets(markets_data):
                            # #5896. The venue has ANSWERED this contract on a
                            # contest OUR OWN row still says has not started.
                            # The number it is holding is therefore a GRADE,
                            # and writing a grade into the price column is the
                            # whole defect — before kick-off there is nothing
                            # for it to be the closing line OF.
                            #
                            # THE RULE IS NOT NEW; THIS IS ITS UNBUILT HALF.
                            # The #4356 branch immediately below already
                            # reached this conclusion in these words: "Clearing
                            # the leg in `_refresh_linked_game_books` alone is
                            # therefore not the ship: this poller would restore
                            # it exactly when the reader is most likely to be
                            # looking. Both writers have to agree." That was
                            # built for the WITHDRAWN-leg class. The
                            # settled-book class is structurally identical and
                            # never got it.
                            #
                            # Measured end to end on production 2026-09-16, on
                            # `KXATPCHALLENGERDOUBLES-26SEP15DERLOMMATSHA`
                            # (market 61143994, event 15313044, both legs
                            # `finalized` at the venue, our row `scheduled`
                            # with a 06:00Z commence_time): the :20 heavy pass
                            # withdrew both quotes and the event hero at
                            # 05:24:43Z, and THIS beat wrote 0.99 and the hero
                            # back at 05:25:44Z. The ship lived 61 seconds. The
                            # two writers that refuse are hourly; this one is
                            # every two minutes, so the artifact was on the row
                            # ~98% of the time and the reader's page never
                            # changed.
                            #
                            # Ordered before the price policy rather than after
                            # it on purpose: an answered book is not a quote
                            # this beat should be forming an opinion about at
                            # all, so it must not reach `_kalshi_yes_probability`
                            # and must not mint a snapshot. A chart point for a
                            # settlement is the same fiction as the price, and
                            # that is the #4356 branch's argument too.
                            if pre_kickoff and venue_answered(km.result):
                                stats["kalshi_pre_kickoff_settled_legs"] += 1
                                settled_outcome = pop.outcome_lookup.get(
                                    (market_id, km.ticker or "")
                                )
                                # NO single-outcome fallback here, for the same
                                # reason the withdrawn branch refuses one: that
                                # fallback exists to land a PRICE that has
                                # nowhere else to go, and reusing it to CLEAR
                                # would take the price off a row the venue
                                # never named.
                                if settled_outcome is not None:
                                    _clear_pre_kickoff_settled_outcome(
                                        settled_outcome, now, stats
                                    )
                                else:
                                    stats["kalshi_outcome_unmatched"] += 1
                                continue

                            yes_bid = km.yes_bid
                            yes_ask = km.yes_ask
                            last_price = km.last_price

                            # #4356, CERT-2384's named repair
                            # (`4356-LIVE-POLLER-CANNOT-RESTORE-WITHDRAWN-LEG`).
                            # This fetch is `status=None` and ignored `km.status`
                            # entirely, so it recomputed a WITHDRAWN leg's stale
                            # one-sided book (0 / 0.39 / 0 -> 39% by the ask-only
                            # rung) and wrote it straight back every two minutes
                            # from T-3h. Clearing the leg in
                            # `_refresh_linked_game_books` alone is therefore not
                            # the ship: this poller would restore it exactly when
                            # the reader is most likely to be looking, during the
                            # game. Both writers have to agree.
                            withdrawn = _is_withdrawn_leg(km.status)

                            # One price policy per venue: the same spread guard
                            # the 2-hour poll uses (gotcha #19 / #181), so a
                            # wide one-sided book cannot fabricate a ~0.50
                            # quote here that the full poll would have refused.
                            prob = (
                                None
                                if withdrawn
                                else _kalshi_yes_probability(yes_bid, yes_ask, last_price)
                            )
                            if not withdrawn:
                                if prob is None:
                                    stats["kalshi_books_unreadable"] += 1
                                    ask_ceiling = ask_with_zero_bid(yes_bid, yes_ask)
                                    if ask_ceiling is not None:
                                        outcome = pop.outcome_lookup.get((market_id, km.ticker or ""))
                                        if outcome is not None and _clear_outcome_price(
                                            outcome, now, ask_ceiling=ask_ceiling
                                        ):
                                            stats["kalshi_ask_ceilings_recorded"] = (
                                                stats.get("kalshi_ask_ceilings_recorded", 0) + 1
                                            )
                                    continue

                                if prob <= 0 or prob >= 1:
                                    stats["kalshi_books_unreadable"] += 1
                                    continue

                            # Find matching outcome by ticker (batch-loaded)
                            ticker = km.ticker or ""
                            outcome = pop.outcome_lookup.get((market_id, ticker))

                            if withdrawn:
                                # NO single-outcome fallback on this path. The
                                # fallback below exists to land a PRICE that has
                                # nowhere else to go; reusing it here would clear
                                # a row the venue never named, which is the one
                                # way this repair could destroy a real price.
                                if outcome is not None:
                                    _clear_withdrawn_outcome(outcome, now, stats)
                                else:
                                    stats["kalshi_outcome_unmatched"] += 1
                                # Deliberately no FuturesOddsSnapshot: a chart
                                # point for a leg the venue has taken back is
                                # the same fiction as the price itself.
                                continue

                            if not outcome:
                                market_outcomes = pop.outcomes_by_market.get(market_id, [])
                                if len(market_outcomes) == 1:
                                    outcome = market_outcomes[0]
                                else:
                                    # A price with nowhere to land: this poll
                                    # is UPDATE-only and cannot create the row
                                    # (#3518's population, counted separately
                                    # from an unreadable book so the two
                                    # failures never share one number).
                                    stats["kalshi_outcome_unmatched"] += 1
                                    continue

                            # Update outcome probability
                            outcome.current_probability = prob
                            outcome.current_yes_bid = yes_bid
                            outcome.current_yes_ask = yes_ask
                            american = probability_to_american(prob) if 0 < prob < 1 else None
                            outcome.current_american_odds = american
                            outcome.last_updated = now
                            stats["outcomes_updated"] += 1
                            stats["kalshi_outcomes_updated"] += 1
                            pending_price_reads[outcome.id] = PricedOutcomeRead(
                                market_id=outcome.market_id, external_id=outcome.external_id,
                                probability=prob, row_time=now, received_at=kalshi_read_at,
                            )

                            # Write FuturesOddsSnapshot for chart history
                            await session.execute(
                                pg_insert(FuturesOddsSnapshot).values(
                                    outcome_id=outcome.id,
                                    bookmaker="kalshi",
                                    probability=prob,
                                    american_odds=american,
                                    yes_bid=yes_bid,
                                    yes_ask=yes_ask,
                                    last_price=last_price,
                                    captured_at=now,
                                )
                            )
                            stats["futures_snapshots_written"] += 1

                        # #6598 / CERT-3182. Every leg above moved (or, on a
                        # withdrawal, took back) the price `rank` is derived
                        # from, and this beat has never written that column —
                        # so a live favourite changing hands left the board
                        # numbered by whichever 2-hour poll last saw it. Last
                        # in the market's work and before the boundary, so it
                        # is durable with the prices it describes and sees the
                        # withdrawals as well as the writes. `session.execute`
                        # autoflushes the ORM assignments above (gotcha #5).
                        stats["ranks_rederived"] = stats.get(
                            "ranks_rederived", 0
                        ) + (
                            await session.execute(
                                rerank_market_field_stmt(market_id)
                            )
                        ).rowcount

                        # #5682: this market's prices are durable HERE, before
                        # the next venue fetch. A deadlock on the market after
                        # it can no longer un-write them.
                        await _commit_boundary()

                        # Rate limit between Kalshi requests
                        await asyncio.sleep(0.3)

                    except Exception as e:
                        await _recover(f"kalshi_{event_ticker}", e)

            finally:
                await service.close()

        # ── Fetch Polymarket prices ────────────────────────────────────
        if polymarket_ids:
            from app.services.polymarket_api import PolymarketAPIService
            poly_service = PolymarketAPIService()
            try:
                # #5823: the fetch is deduped by GAMMA EVENT ID, and the result
                # is CACHED rather than the later rows SKIPPED. The distinction
                # is the whole repair, so it is worth being explicit:
                #
                # * keying on `external_id` meant a decomposed sub-market keyed
                #   on its CONDITION id — a key Gamma answers 422 to, and one
                #   that is distinct per sub-market, so the dedupe this dict was
                #   written to perform could not fire on the rows that needed
                #   it. ~59 such calls a pass, each charged to the venue-fetch
                #   window the #5767 floor exists to ration, each landing in
                #   `_recover` (a rollback, an `expunge_all` and a full
                #   population re-read for an error that touched no
                #   transaction), and each making `terminal` read `partial` on a
                #   pass where nothing was actually incomplete.
                # * CACHING, not skipping, is what keeps that safe. The rows
                #   sharing an event id are NOT interchangeable: the apply loop
                #   below resolves outcomes as `(market_id, conditionId)`, so it
                #   can only ever reach the outcomes of the row it is standing
                #   on. Skipping a repeat — which is what the old dict did to a
                #   genuine repeat — would have left the parent "More Markets"
                #   row, the one that actually carries a dozen derivative
                #   prices under bare-conditionId outcome keys, unpriced
                #   whenever a sub-market happened to be iterated first. So
                #   every row still runs its own apply pass; only the HTTP call
                #   is shared.
                # * a FAILED fetch is cached too, as None. Otherwise the first
                #   genuinely dead event would be re-requested once per row it
                #   owns, which is the same waste arriving by the other road.
                seen_events: dict = {}
                seen_event_times: dict[str, datetime] = {}
                remaining_by_poly_event: dict[str, int] = {}
                for _mid in polymarket_ids:
                    _mkt = pop.markets_by_id.get(_mid)
                    if _mkt is None:
                        continue
                    _peid = _polymarket_gamma_event_id(_mkt)
                    if _peid is not None:
                        remaining_by_poly_event[_peid] = (
                            remaining_by_poly_event.get(_peid, 0) + 1
                        )
                poly_consecutive_429 = 0
                for _seen, market_id in enumerate(polymarket_ids):
                    if _out_of_budget(
                        "polymarket_fetch",
                        _polymarket_fetch_deadline,
                        len(polymarket_ids) - _seen,
                    ):
                        break
                    market = pop.markets_by_id.get(market_id)
                    if market is None:
                        continue
                    poly_event_id = _polymarket_gamma_event_id(market)
                    if poly_event_id is None:
                        continue
                    _fetched_now = poly_event_id not in seen_events

                    try:
                        if _fetched_now:
                            seen_events[poly_event_id] = None
                            try:
                                event_data = await poly_service.get_event_by_id(
                                    poly_event_id
                                )
                            except (
                                httpx.HTTPStatusError,
                                httpx.RequestError,
                                asyncio.TimeoutError,
                            ) as e:
                                poly_consecutive_429, _stop = (
                                    await _handle_venue_fetch_error(
                                        "polymarket",
                                        str(poly_event_id),
                                        e,
                                        len(polymarket_ids) - _seen - 1,
                                        poly_consecutive_429,
                                    )
                                )
                                if _stop:
                                    break
                                continue
                            poly_consecutive_429 = 0
                            seen_event_times[poly_event_id] = datetime.now(timezone.utc)
                            stats["polymarket_fetched"] += 1
                            event_data = _project_live_polymarket_event(event_data)
                            seen_events[poly_event_id] = event_data
                        else:
                            event_data = seen_events[poly_event_id]

                        if not event_data:
                            continue

                        # Parse markets from event data
                        poly_markets = event_data.get("markets", [])
                        if not poly_markets:
                            continue

                        for pm in poly_markets:
                            condition_id = pm.get("conditionId", "")

                            matched, refusal = _live_polymarket_outcome_rows(
                                market, condition_id, pop.outcome_lookup
                            )
                            if refusal:
                                key = "polymarket_identity_" + refusal
                                stats[key] = stats.get(key, 0) + 1
                                continue
                            if any(
                                token_side is not None
                                and _live_polymarket_side(pm, outcome.name, token_side)
                                is None
                                for outcome, token_side in matched
                            ):
                                stats["polymarket_identity_side_mismatch"] = (
                                    stats.get("polymarket_identity_side_mismatch", 0)
                                    + 1
                                )
                                continue
                            for outcome, token_side in matched:
                                # The new binary-child path must not revive a
                                # confirmed winner or a venue-graded loser.
                                if token_side is not None and (
                                    getattr(market, "status", "open") != "open"
                                    or outcome.is_winner is True
                                    or getattr(outcome, "resolution_source", None)
                                    == "api_settlement"
                                ):
                                    stats["polymarket_children_settled"] = (
                                        stats.get("polymarket_children_settled", 0) + 1
                                    )
                                    continue
                                # #9083 (CERT-3639): record the book as this read
                                # reports it, BEFORE any refusal below, so an omitted
                                # side reads as absent here and not as the stale value
                                # still on the row.
                                _fresh_bid = pm.get("bestBid")
                                _fresh_ask = pm.get("bestAsk")
                                _read_book = (
                                    None if _fresh_bid is None else float(_fresh_bid),
                                    None if _fresh_ask is None else float(_fresh_ask),
                                )
                                if token_side == 1:
                                    _read_book = (
                                        (
                                            None
                                            if _read_book[1] is None
                                            else 1 - _read_book[1]
                                        ),
                                        (
                                            None
                                            if _read_book[0] is None
                                            else 1 - _read_book[0]
                                        ),
                                    )
                                polymarket_fresh_books[outcome.id] = _read_book
                                # Cleared below only where this read's price is
                                # written; every `continue` between leaves it set,
                                # and `_recover` re-adds it if that write is rolled
                                # back (CERT-3652).
                                polymarket_unpriced_reads.add(outcome.id)

                                # #12658: raw outcomePrices can alternate between the
                                # book and an undated trade. Use the hourly writer's
                                # book policy, preserving the named side's orientation.
                                quote = _live_polymarket_quote(
                                    pm, outcome.name, expected_side=token_side
                                )
                                if quote is None:
                                    stats["polymarket_quotes_refused"] = (
                                        stats.get("polymarket_quotes_refused", 0) + 1
                                    )
                                    continue
                                prob, best_bid, best_ask, side = quote
                                polymarket_fresh_books[outcome.id] = (
                                    best_bid,
                                    best_ask,
                                )
                                ltp = pm.get("lastTradePrice")
                                if ltp is not None and side == 1:
                                    ltp = 1 - float(ltp)
                                from app.utils.polymarket_quote import (
                                    quoted_price_change_value,
                                )

                                american = (
                                    probability_to_american(prob)
                                    if 0 < prob < 1
                                    else None
                                )
                                values = {
                                    "current_probability": prob,
                                    "current_american_odds": american,
                                    "current_yes_bid": best_bid,
                                    "current_yes_ask": best_ask,
                                    "last_updated": now,
                                    "probability_change_24h": quoted_price_change_value(
                                        outcome.current_probability,
                                        outcome.current_yes_bid,
                                        outcome.current_yes_ask,
                                        prob,
                                    ),
                                }
                                if token_side is not None:
                                    if not await _write_live_polymarket_child(
                                        session, outcome, condition_id, values,
                                        last_price=(
                                            float(ltp) if ltp is not None else None
                                        ),
                                    ):
                                        stats["polymarket_children_changed_row"] = (
                                            stats.get(
                                                "polymarket_children_changed_row", 0
                                            )
                                            + 1
                                        )
                                        continue
                                else:
                                    outcome.current_probability = prob
                                    outcome.current_american_odds = american
                                    outcome.current_yes_bid = best_bid
                                    outcome.current_yes_ask = best_ask
                                    outcome.last_updated = now
                                    outcome.probability_change_24h = values[
                                        "probability_change_24h"
                                    ]
                                polymarket_unpriced_reads.discard(outcome.id)
                                polymarket_cleared_since_commit.add(outcome.id)
                                stats["outcomes_updated"] += 1
                                pending_price_reads[outcome.id] = PricedOutcomeRead(
                                    market_id=outcome.market_id,
                                    external_id=outcome.external_id,
                                    probability=prob,
                                    row_time=now,
                                    received_at=seen_event_times[poly_event_id],
                                )

                                # Children already recorded this observation in
                                # their conditional writer; the bare row retains
                                # its existing snapshot in this transaction.
                                if token_side is None:
                                    await session.execute(
                                        pg_insert(FuturesOddsSnapshot).values(
                                            outcome_id=outcome.id,
                                            bookmaker="polymarket",
                                            probability=prob,
                                            american_odds=american,
                                            yes_bid=best_bid,
                                            yes_ask=best_ask,
                                            last_price=(
                                                float(ltp) if ltp is not None else None
                                            ),
                                            captured_at=now,
                                        )
                                    )
                                stats["futures_snapshots_written"] += 1

                        # #6598 / CERT-3182 — the Polymarket arm's copy of the
                        # Kalshi branch's re-rank, for the same reason and in
                        # the same position.
                        stats["ranks_rederived"] = (
                            stats.get("ranks_rederived", 0)
                            + (
                                await session.execute(
                                    rerank_market_field_stmt(market_id)
                                )
                            ).rowcount
                        )

                        # #5682: durable before the next fetch, same reason as
                        # the Kalshi branch — one Polymarket event's deadlock
                        # may not un-price the events already read.
                        await _commit_boundary()

                        # Rate limit between Polymarket REQUESTS — and #5823 is
                        # why that word is load-bearing now. A cache hit made no
                        # request, so sleeping after it would rate-limit this
                        # beat against itself: the sibling rows of one event
                        # would each pay 0.3 s out of the fetch window for a
                        # courtesy Polymarket is not owed.
                        if _fetched_now:
                            await asyncio.sleep(0.3)

                    except Exception as e:
                        await _recover(f"polymarket_{poly_event_id}", e)
                    finally:
                        event_data = None
                        poly_markets = None
                        pm = None
                        _remaining = remaining_by_poly_event.get(poly_event_id, 0) - 1
                        if _remaining <= 0:
                            remaining_by_poly_event.pop(poly_event_id, None)
                            seen_events.pop(poly_event_id, None)
                            seen_event_times.pop(poly_event_id, None)
                        else:
                            remaining_by_poly_event[poly_event_id] = _remaining

            finally:
                seen_events.clear()
                seen_event_times.clear()
                remaining_by_poly_event.clear()
                await poly_service.close()

        # ── Write win_prob_snapshots for all live linked markets ───────
        # Re-query to pick up freshly-updated probabilities.
        #
        # DEDUP: Kalshi creates separate binary markets per team outcome
        # (e.g., "Celtics win?" and "76ers win?" for the same game). Both
        # are linked to the same event. We pick a primary market for
        # processing but AVERAGE both sides to cancel vig when computing
        # the home probability.
        #
        # #5682: the groups are MARKET IDS, and the blend loop is another pass
        # that owns ids rather than rows — one event's failed snapshot write
        # used to expire every event after it.
        blend_plan: dict[tuple[int, str], list[int]] = {}
        for market, event in pop.rows:
            key = (event.id, market.source)
            blend_plan.setdefault(key, []).append(market.id)

        # Q460: primary selection + moneyline + devig now live in
        # `app/utils/live_blend.py`, because the WebSocket fast lane writes this
        # same blend key between polls and the two writers must agree exactly.
        # A second copy of this arithmetic would not throw when it drifted — the
        # hero would just flicker between two opinions every two minutes.
        def _group_for(key) -> list[_LiveBlendGroup]:
            groups = []
            for mid in blend_plan.get(key, ()):
                m = pop.markets_by_id.get(mid)
                if m is None:
                    continue
                # #6608 — THE HOLDOUT CALL SITE OF #5820'S CLAUSE. The settled-
                # speaker rule lives in `admissible_as_blend_speaker` and is
                # armed by a SCOPE FIELD, not by its predicate: the tri-state
                # `event_has_result` is None here, so the clause abstained and
                # this writer went on republishing a settled book as a live
                # observation. Both of the blend's other writers already supply
                # it — the 15-minute matcher on `_LinkedMarketRef`, the WS fast
                # lane from its own joined Event row — so this was the one
                # surface the rule could not reach, and the two writers
                # alternated: the matcher retired the leg, this pass re-added it
                # ~90 s later, and the reader's number blinked out between
                # passes. Measured 2026-09-16 20:00Z, 11 live events with
                # `completed_at IS NULL` citing a `status='resolved'` market,
                # every one stamped at the identical microsecond
                # (19:57:09.172215) — one batch writer, this one.
                #
                # `None` WHEN THE EVENT IS NOT RESOLVABLE, never False. False is
                # the ARMED state ("we measured, there is no result"); an event
                # we could not look up is unmeasured, and collapsing the two
                # would arm the clause on no evidence. This is the same
                # tri-state discipline `MarketOutcomes` documents.
                #
                # #9037: live unresolved games use the matcher's kickoff
                # admission rule too. Otherwise this writer can select a
                # pre-kickoff book the matcher refused, replacing a fresh
                # sibling quote even when their observation bases differ.
                # Other lifecycle states retain their existing policy.
                ev = pop.event_by_market_id.get(mid)
                groups.append(
                    _LiveBlendGroup(
                        market=m,
                        outcomes=pop.outcomes_by_market.get(mid, []),
                        event_has_result=(
                            None if ev is None else ev.completed_at is not None
                        ),
                        event_commence_time=(
                            getattr(ev, "commence_time", None)
                            if ev is not None
                            and getattr(ev, "status", None) == "live"
                            and ev.completed_at is None
                            else None
                        ),
                    )
                )
            return groups

        _blend_keys = list(blend_plan)
        for _seen, key in enumerate(_blend_keys):
            # #5767: this is the stage that writes `win_probability_sources` —
            # the number on the page — so it gets the WHOLE budget, not the
            # fetch stages' share.
            if _out_of_budget("blend_stamp", _deadline, len(_blend_keys) - _seen):
                break
            try:
                # Primary selection happens INSIDE the per-event try, against
                # the population as it stands now: a recovery two events ago
                # may have dropped a market out from under this key.
                primary_entry = _select_primary_market(_group_for(key))
                if primary_entry is None:
                    continue
                market = primary_entry.market
                event = pop.event_by_market_id.get(market.id)
                if event is None:
                    continue
                reading = _compute_source_home_probability(
                    _group_for((event.id, market.source)),
                    event.home_team_name,
                    event.away_team_name,
                )
                if reading is None:
                    continue
                home_prob = reading.home_probability
                outcome = reading.outcome
                yes_prob = reading.yes_probability

                # Cross-check against sportsbook consensus to catch inversions
                home_prob = await _orient_blend_reading(
                    session, event.id, reading, market.source,
                )
                away_prob, draw_prob = _second_slot(reading, home_prob)

                from sqlalchemy import update as _sql_upd2
                from app.utils.aggregation import (
                    observation_basis as _basis2,
                    oldest_observation_time as _obs2,
                    reading_regresses_stored_observation as _regresses2,
                    stamp_source_reading as _stamp2,
                )
                # #8910 review: FOR UPDATE, so the comparison below holds at the
                # commit. Unlocked, the WS lane could stamp between this read
                # and the whole-column write further down: its newer entry
                # would never be compared, and the write would erase it along
                # with any sibling source stamped in the gap (live/305's shape).
                # Held until `_commit_boundary()`; event row before snapshot is
                # the order the WS lane already takes.
                _pm_r2 = await session.execute(
                    select(Event.win_probability_sources)
                    .where(Event.id == event.id)
                    .with_for_update()
                )
                _stored_wps2 = _pm_r2.scalar_one_or_none()
                _basis_of_reading2 = _basis2(
                    reading.contributing_outcomes or (reading.outcome,)
                )

                # #8910: this loop derives from the rows the pass loaded (or
                # re-priced) when it BEGAN, and a pass can run minutes. If the
                # WebSocket lane has stamped this source since, the stored
                # entry is a later observation than ours, and writing ours
                # puts the pre-goal price back on the hero (Czechia v Croatia,
                # 9/26: 0.155 over the socket's post-goal 0.035, 12.6 s and
                # then 80 s of the wrong headline). Refused BEFORE the chart
                # point too: the stale number is the same fiction on the line.
                # The socket just wrote this source, so nothing is left unfed.
                # Compared row by row against the stored entry's OBSERVATION
                # basis, never its `updated_at`: the WS lane dates that with its
                # publication clock, and observation-vs-publication refuses a
                # genuinely newer reading (see the helper).
                if _regresses2(_stored_wps2, market.source, _basis_of_reading2):
                    stats["stale_readings_refused"] += 1
                    _log_stale_reading_refusal(
                        "poll", event.id, market.source,
                        home_prob=round(home_prob, 4), basis=_basis_of_reading2,
                        stored_sources=_stored_wps2,
                    )
                    # #8910 review: the refusal still holds the FOR UPDATE
                    # above. Carried into the next event it would stall the
                    # socket's writes to THIS game, and consecutive refusals
                    # would pile up row locks across games.
                    await _commit_boundary()
                    continue

                # Write snapshot with deduplication
                snapshot, is_new = await _create_or_update_win_prob_snapshot(
                    session,
                    event_id=event.id,
                    source=market.source,
                    home_win_probability=round(home_prob, 4),
                    away_win_probability=round(away_prob, 4),
                    draw_probability=None if draw_prob is None else round(draw_prob, 4),
                    game_state={
                        # `reading.market`, NOT the loop's `market`. The loop
                        # row is only the group's PRIMARY — the row picked to
                        # iterate once per (event, source). Since the blend
                        # falls through a group until a market can speak, the
                        # primary is not always the market the number came
                        # from, and "why did the blend say that" has to name
                        # the market that said it.
                        "market_name": reading.market.name,
                        "market_id": reading.market.id,
                        "outcome_name": outcome.name,
                        "yes_probability": yes_prob,
                        "yes_bid": float(outcome.current_yes_bid) if outcome.current_yes_bid else None,
                        "yes_ask": float(outcome.current_yes_ask) if outcome.current_yes_ask else None,
                        "poll_type": "live_fast",
                    },
                    # live/035: on a LIVE event a flat price must still gain a
                    # point. The poll's own period is 120s, so the deadline is
                    # derived from it the same way the WS lane derives its own —
                    # a deadline equal to the period is first noticed one period
                    # late. Scheduled (pre-game) events are excluded: their
                    # prices genuinely sit still for hours and a heartbeat there
                    # buys a longer table and no visible line.
                    max_gap_seconds=(
                        _LIVE_SNAPSHOT_HEARTBEAT_S
                        if (event.status or "").lower() == "live"
                        else None
                    ),
                    is_completed=(getattr(event, "status", None) in ("completed", "closed")),
                    commence_time=getattr(event, "commence_time", None),
                )

                if is_new:
                    session.add(snapshot)
                    stats["snapshots_written"] += 1
                else:
                    stats["snapshots_deduped"] += 1

                # Write to win_probability_sources on the event.
                # #1829: value + write time. CU-4 (#5311): plus the record
                # naming the market that spoke — `reading.eligibility`, minted
                # by the gate, for the same reason `game_state` above names
                # `reading.market` rather than the loop's primary.
                #
                # #5661: and the write time is an OBSERVATION time, not this
                # task's clock — the same kwarg, helper and reason as
                # `_phase2_persist_group_reading` (#4028), which this call site
                # was missed by. It is the oldest of EVERY contributing row
                # (CERT-2745): a devigged number is the mean of two markets
                # fetched separately, so stamping it off the speaker alone
                # dates the composite by its fresher half — the same over-claim
                # one level up, and reachable precisely here, where per-market
                # fetch isolation is what makes a group mixed-age.
                #
                # THE OBJECTION, AND WHY IT DOES NOT HOLD. Unlike the 15-minute
                # matcher, this task genuinely DOES re-observe the venue, so its
                # own clock looks defensible. But it re-observes in an EARLIER
                # phase, and this loop then runs over the re-queried live
                # population WHOLE — including every market whose fetch was
                # skipped, errored, or never reached because the pass threw
                # partway (the deadlock in #5661 was failing 72 of 79 starts).
                # For those rows this writer re-derives from a row it already
                # had, which is exactly the case `source_observation_time`
                # exists for. Re-observing SOMETIMES is not re-observing.
                #
                # Bournemouth 2-2 Brentford, LIVE at 78': the Polymarket leg
                # froze at 13:08Z, 52 minutes before kickoff, and was served to
                # a reader stamped 15:46:41Z at 40.5% while Gamma said 0.215.
                # Inert on a healthy poll (`last_updated` ~ now); it only bites
                # legs that are already dead — and it is what lets the hero's
                # relative decay demote a frozen leg at all, which forged
                # freshness makes impossible.
                _pm_wps2 = _stamp2(
                    _stored_wps2, market.source, round(home_prob, 4),
                    eligibility=reading.eligibility,
                    now=_obs2(
                        reading.contributing_outcomes or (reading.outcome,)
                    ),
                    observed_basis=_basis_of_reading2,
                    price_read_at=priced_outcome_read_time(
                        reading.contributing_outcomes or (reading.outcome,),
                        committed_price_reads,
                    ),
                    away_value=None if draw_prob is None else round(away_prob, 4),
                    draw_value=None if draw_prob is None else round(draw_prob, 4),
                )
                # #10090 item 4: this commit published nothing, so the move
                # reached an open page only when another writer next published
                # the whole bag (0-50 s; never on a Polymarket-only game). Its
                # frame rides the nonvenue commit-confirmed queue, dated by the
                # write's clock, and goes out at the boundary below.
                _pm_written2 = await session.execute(
                    _sql_upd2(Event)
                    .where(Event.id == event.id)
                    .values(win_probability_sources=_pm_wps2)
                    .returning(*rest_stamp_returning())
                    .execution_options(synchronize_session="evaluate")
                )
                queue_committed_rest_frame(
                    session, _pm_written2, writer="live_poll", event_id=event.id,
                    source=market.source, value=round(home_prob, 4),
                )

                # #5682: the hero's number for THIS event is durable here. It
                # is also the statement that deadlocks most readily — the
                # matcher and the WebSocket fast lane write the same event row
                # — so it is the one that most needs its own boundary.
                await _commit_boundary()

            except Exception as e:
                await _recover(f"snapshot_{key[0]}_{key[1]}", e)

        # ── #195: pregame-mark pinning (THE SCRIPT baseline for props) ────
        # At/just-before commence, snapshot each linked market's current
        # per-outcome probabilities into market_metadata["pregame_mark"], the
        # divergence baseline the event page renders as THE SCRIPT (pregame
        # expectation) vs THE DIVERGENCE (live movement). Piggybacks on the
        # existing poll loop — no new scan (the rows/outcomes are already loaded
        # and freshly re-priced above). Idempotent: the first mark per market is
        # captured and never overwritten (Python skip + a NOT jsonb_exists SQL
        # guard for the concurrent-poll case). Core JSONB merge (gotcha #4) via
        # CAST to dodge the asyncpg ':param::jsonb' bind trap, preserving any
        # existing keys (shape, discover_llm, ...).
        pregame_cutoff = now + timedelta(minutes=_PREGAME_MARK_LEAD_MINUTES)
        # #5682: ids again, resolved one at a time — the pin is written with
        # raw SQL against a live session, so it is as able to meet a deadlock
        # as anything above it.
        pregame_ids = [m.id for m, _e in pop.rows]
        for _seen, market_id in enumerate(pregame_ids):
            if _out_of_budget("pregame_mark", _deadline, len(pregame_ids) - _seen):
                break
            market = pop.markets_by_id.get(market_id)
            event = pop.event_by_market_id.get(market_id)
            if market is None or event is None:
                continue
            commence = event.commence_time
            if commence is None:
                continue
            # Fire once the game is inside the final lead window or has started —
            # this captures the settled pregame consensus, not a stale opening.
            if commence > pregame_cutoff:
                continue
            existing_meta = market.market_metadata or {}
            if isinstance(existing_meta, dict) and "pregame_mark" in existing_meta:
                continue
            # #9083: a Polymarket leg on an empty book is left out of the pin.
            outcome_probs, _empty_legs = _pregame_pin_outcome_probs(
                market.source,
                pop.outcomes_by_market.get(market_id, []),
                polymarket_fresh_books,
                polymarket_unpriced_reads,
            )
            stats["pregame_mark_empty_book_legs_refused"] += _empty_legs
            if not outcome_probs:
                continue
            # CERT-2719: `now` is the TASK-ENTRY clock, read once before the venue
            # fetches. The prices above were read during those fetches, so a poll
            # that starts before first pitch and finishes after it stamps an
            # in-play price with a pregame time, and the reader's own
            # `_pregame_mark_is_pregame` gate is fooled by its own writer.
            # MEASURED on production 2026-09-12: task `2638df63` was received at
            # 15:07:09.972Z and reached this loop at 15:07:26.892Z — 16.9s of
            # fetching between the stamp and the write.
            #
            # `observed_at` is read HERE, per market, so it names when this pin
            # was written. It is an UPPER bound on when the price was read (the
            # fetch precedes it), and that is the safe direction: it can refuse a
            # pin that was really pregame, never accept one that was not.
            observed_at = datetime.now(timezone.utc)
            if observed_at > commence:
                # Nothing pregame is left to capture. Writing it anyway would be
                # worse than writing nothing: the mark is idempotent — first write
                # wins, forever — so an in-play price would occupy the slot and
                # could never be replaced by a better one.
                continue
            mark_payload = {
                # Kept so pins written before and after this change have one
                # shape; it remains the task-entry clock and is NOT trustworthy
                # on its own. `observed_at` is the field to judge by.
                "captured_at": now.isoformat(),
                "observed_at": observed_at.isoformat(),
                "commence_time": commence.isoformat(),
                "outcomes": outcome_probs,
            }
            try:
                await session.execute(
                    text(
                        "UPDATE futures_markets SET market_metadata = "
                        "COALESCE(market_metadata, '{}'::jsonb) "
                        "|| jsonb_build_object('pregame_mark', CAST(:mark AS jsonb)) "
                        "WHERE id = :id "
                        "AND NOT jsonb_exists("
                        "COALESCE(market_metadata, '{}'::jsonb), 'pregame_mark')"
                    ),
                    {"mark": json.dumps(mark_payload), "id": market_id},
                )
                stats["pregame_marks_written"] += 1
                await _commit_boundary()
            except Exception as e:
                await _recover(f"pregame_mark_{market_id}", e)

        # #6511 — TAKE BACK THE HERO, NOT JUST THE LEG.
        #
        # LAST, and after the clears above rather than beside them, for the
        # reason CERT-2772 gave the hourly pass's pair: the withdrawal asks
        # whether any Kalshi price is still standing on the event, and that
        # answer has to already exclude everything this beat withdrew.
        #
        # It runs whatever the fetch stages did — including on a beat where
        # they did nothing at all. That is deliberate and it is currently
        # load-bearing: #6514 has the Kalshi arm admitted for zero seconds
        # (`kalshi_fetched: 0`, `budget_stops: {'kalshi_fetch': 18}` on every
        # pass measured 2026-09-16), so a backstop hung off the Kalshi loop
        # would be dead code on production right now. This one reads the
        # database and nothing else, so it is reachable while that holds and
        # stays correct after latency repairs it.
        try:
            _stranded = (
                await session.execute(
                    _KALSHI_STRANDED_PRE_KICKOFF_HERO_SQL,
                    {"limit": _STRANDED_HERO_SWEEP_LIMIT},
                )
            ).all()
        except Exception as e:
            _stranded = []
            await _recover("stranded_hero_scan", e)

        for _stranded_event_id, _stranded_market_id in _stranded:
            # Per-event, so one bad row cannot cost the others theirs
            # (gotcha #42) — and IMPORTED, never re-written, for the reason
            # `kalshi.py` imports it: one place decides when withdrawing a
            # pre-kick-off hero is safe, or the writers drift into two
            # opinions. Its own WHERE re-checks `scheduled` and
            # `commence_time > NOW()` against the database clock, so a beat
            # that started before kick-off and reaches this line after it
            # withdraws nothing — settled means settled.
            try:
                from app.tasks.futures_price_refresh import (
                    _KALSHI_WITHDRAW_EVENT_HERO_SQL,
                )

                _cleared = (
                    await session.execute(
                        _KALSHI_WITHDRAW_EVENT_HERO_SQL,
                        {"market_id": _stranded_market_id},
                    )
                ).fetchall()
                stats["kalshi_stranded_heroes_cleared"] += len(_cleared)
                if _cleared:
                    logger.info(
                        "Live poll: withdrew the stranded Kalshi hero on event "
                        "%s (market %s) — the key was on the row with no Kalshi "
                        "leg left to back it before kick-off (#6511, #5771)",
                        _stranded_event_id,
                        _stranded_market_id,
                    )
                await _commit_boundary()
            except Exception as e:
                await _recover(f"stranded_hero_{_stranded_event_id}", e)

        try:
            await session.commit()
            stats["commits"] += 1
        except Exception as e:
            # Everything before the last boundary is already durable; a failure
            # here loses one item, not a beat, and must not be reported as a
            # thrown task.
            await _recover("final_commit", e)

    # #5682: a returned dict is not a worked beat (gotcha #53). `complete` is
    # earned only by a pass that lost nothing; a pass that rolled an item back
    # and carried on is exactly what `partial` is for — real, visible progress
    # that is not a finished run — and it must not read GREEN on the health
    # surfaces while the deadlocks are still happening.
    stats["terminal"] = (
        "complete"
        if (
            stats["session_recoveries"] == 0
            and stats["venue_fetch_errors"] == 0
            and not rate_limit_stops
        )
        else "partial"
    )
    if rate_limit_stops:
        stats["venue_rate_limit_stops"] = dict(rate_limit_stops)

    # #5767: a beat that ran out of wall clock is `partial` whatever else went
    # right, and it says what the budget cost. Before this, the 300 s celery
    # kill took the fork down mid-pass and wrote NO terminal at all, so
    # `successes_24h`, `consecutive_failures` and `health` sat frozen at their
    # pre-deploy values while the poll was running and writing — the "it
    # returned is not it worked" failure (gotcha #53) in its silent form, where
    # nothing returns and nothing reports.
    if budget_stops:
        stats["terminal"] = "partial"
        stats["budget_stops"] = dict(budget_stops)
        stats["budget_seconds"] = _LIVE_POLL_BUDGET_SECONDS
        stats["elapsed_seconds"] = round(time.monotonic() - _started_at, 1)
        logger.warning(
            "Live prediction market poll stopped on its %ss budget: %s",
            _LIVE_POLL_BUDGET_SECONDS,
            budget_stops,
        )

    logger.info(
        "Live prediction market poll: events=%d, markets=%d, "
        "kalshi=%d, polymarket=%d, outcomes=%d, "
        "futures_snaps=%d, wp_snaps=%d (deduped=%d), "
        "stale_refused=%d, commits=%d, recoveries=%d (deadlocks=%d), "
        "venue_errors=%d (429=%d/%d), terminal=%s",
        stats["live_events"], stats["linked_markets"],
        stats["kalshi_fetched"], stats["polymarket_fetched"],
        stats["outcomes_updated"], stats["futures_snapshots_written"],
        stats["snapshots_written"], stats["snapshots_deduped"],
        stats["stale_readings_refused"],
        stats["commits"], stats["session_recoveries"], stats["deadlocks"],
        stats["venue_fetch_errors"], stats["kalshi_rate_limited"],
        stats["polymarket_rate_limited"],
        stats["terminal"],
    )
    return stats


async def _backfill_polymarket_win_prob_history(
    market_id: int,
    event_id: int,
    fidelity: int = 30,
    interval: str = "max",
):
    """
    Backfill win_prob_snapshots from Polymarket's CLOB price history.

    When a Polymarket market is first linked to an event, we only have
    the current price. This function fetches the full price history from
    the CLOB API and writes it as win_prob_snapshots, giving us a complete
    trend line from market creation onward.

    Args:
        market_id: FuturesMarket.id (our internal ID)
        event_id: Event.id to write snapshots against
        fidelity: Price data granularity in minutes (30 = every half hour)
        interval: Time range ('1h', '6h', '1d', '1w', 'max')
    """
    import asyncio
    import json

    from app.models.models import (
        FuturesMarket, FuturesOutcome, Event, WinProbSnapshot,
    )

    stats = {
        "snapshots_created": 0,
        "errors": [],
    }

    async with get_task_session() as session:
        # Load market and event
        market = await session.get(FuturesMarket, market_id)
        event = await session.get(Event, event_id)
        if not market or not event:
            stats["errors"].append("market or event not found")
            return stats
        if market.source != "polymarket":
            stats["errors"].append("not a polymarket market")
            return stats
        # #9417. This runs for EVERY newly linked Polymarket market, and it
        # used to ask no admission rule: `SC Braga vs. Sporting CP - Halftime
        # Result` resolved its "SC Braga" outcome and wrote the halftime-lead
        # history as the match line (0.225 between match prices of 0.27 on
        # 15317139); 59k such rows in September. It asks the rule the live poll
        # and the matcher ask, so the chart hears only what the blend may hear.
        # No outcomes, kickoff or result are passed: those clauses judge a LIVE
        # reading and abstain here, exactly as for `event_chart_backfill`.
        if not admissible_as_blend_speaker(market, is_primary=False):
            stats["errors"].append("not admissible as a blend speaker")
            return stats

        # Extract matchup and find moneyline outcome
        matchup = extract_matchup_with_ticker_fallback(
            market.name, external_id=market.external_id,
        )
        if not matchup:
            stats["errors"].append("no matchup extracted")
            return stats

        outcome_result = await session.execute(
            select(FuturesOutcome)
            .where(FuturesOutcome.market_id == market.id)
            .order_by(FuturesOutcome.rank)
        )
        all_outcomes = outcome_result.scalars().all()
        if not all_outcomes:
            stats["errors"].append("no outcomes")
            return stats

        ml_result = find_moneyline_outcome(
            all_outcomes, matchup,
            event.home_team_name, event.away_team_name,
        )
        if not ml_result:
            stats["errors"].append("no moneyline outcome found")
            return stats

        outcome, yes_is_home = ml_result
        moneyline_condition_id = outcome.external_id

        # #8814: identity is stable across time; today's sportsbook is not.
        # Ask the moneyline resolver to admit each candidate first (including
        # its prop/settled filters), then require an unambiguous named side.
        # Generic Yes/No and full-matchup fallbacks are not named-side proof.
        named_side = []
        for candidate in all_outcomes:
            admitted = find_moneyline_outcome(
                [candidate], matchup, event.home_team_name, event.away_team_name,
            )
            if not admitted or admitted[0] is not candidate:
                continue
            matches_home = bool(candidate.name) and _fuzzy_team_match(
                candidate.name, event.home_team_name,
            )
            matches_away = bool(candidate.name) and _fuzzy_team_match(
                candidate.name, event.away_team_name,
            )
            if matches_home == matches_away:
                continue
            if admitted[1] == yes_is_home == matches_home:
                named_side.append(candidate)
        named_orientation = len(named_side) == 1 and named_side[0] is outcome

        # Fetch the Polymarket event to get clobTokenIds
        from app.services.polymarket_api import PolymarketAPIService
        service = PolymarketAPIService()
        try:
            event_data = await service.get_event_by_id(market.external_id)
            if not event_data:
                stats["errors"].append("failed to fetch polymarket event")
                return stats

            # Find the clobTokenId for our moneyline outcome's conditionId
            token_id = None
            for pm in event_data.get("markets", []):
                if pm.get("conditionId") == moneyline_condition_id:
                    clob_ids_raw = pm.get("clobTokenIds", "[]")
                    try:
                        if isinstance(clob_ids_raw, str):
                            clob_ids = json.loads(clob_ids_raw)
                        else:
                            clob_ids = clob_ids_raw
                    except (json.JSONDecodeError, TypeError):
                        clob_ids = []
                    if clob_ids:
                        token_id = clob_ids[0]  # First token = "Yes" side
                    break

            if not token_id:
                stats["errors"].append(
                    f"no clobTokenId for conditionId {moneyline_condition_id}"
                )
                return stats

            # Fetch price history. `get_prices_history` raises when the venue
            # could not be asked at all and returns [] only when it answered and
            # holds nothing — the two must not land in the same bucket, or an
            # outage reads as a market with no history (gotcha #53).
            from app.services.polymarket_api import PolymarketHistoryUnavailable

            try:
                history = await service.get_prices_history(
                    token_id=token_id,
                    interval=interval,
                    fidelity=fidelity,
                )
            except PolymarketHistoryUnavailable as exc:
                stats["errors"].append(f"price history unavailable: {str(exc)[:120]}")
                return stats
            if not history:
                stats["errors"].append("empty price history")
                return stats

            logger.info(
                "Backfilling %d Polymarket price points for market %d → event %d",
                len(history), market_id, event_id,
            )

            # Retain legacy protection for unresolved identity only. A named
            # team's past quote must not be inverted because today's line moved.
            # This does not reconstruct an unobserved historical draw partition.
            sample_idx = len(history) // 2
            sample_price = history[sample_idx].get("p") if history else None
            needs_flip = False
            if sample_price is not None and not named_orientation:
                sample_yes = float(sample_price)
                if 0 < sample_yes < 1:
                    if yes_is_home:
                        sample_home = sample_yes
                    else:
                        sample_home = 1.0 - sample_yes
                    checked = await _check_and_fix_inversion(
                        session, event_id, sample_home, "polymarket", historical=True,
                    )
                    needs_flip = abs(checked - sample_home) > 0.01

            # Write win_prob_snapshots from price history
            for point in history:
                ts = point.get("t")
                price = point.get("p")
                if ts is None or price is None:
                    continue

                yes_prob = float(price)
                if yes_prob <= 0 or yes_prob >= 1:
                    continue

                if yes_is_home:
                    home_prob = yes_prob
                else:
                    home_prob = 1.0 - yes_prob

                # Apply inversion fix if detected from sample
                if needs_flip:
                    home_prob = 1.0 - home_prob
                away_prob = 1.0 - home_prob

                captured_at = datetime.fromtimestamp(ts, tz=timezone.utc)

                snapshot = WinProbSnapshot(
                    event_id=event_id,
                    source="polymarket",
                    home_win_probability=round(home_prob, 4),
                    away_win_probability=round(away_prob, 4),
                    captured_at=captured_at,
                    game_state={
                        "market_id": market_id,
                        "backfill": True,
                    },
                )
                session.add(snapshot)
                stats["snapshots_created"] += 1

            if stats["snapshots_created"] > 0:
                from app.services.finished_event_history import (
                    invalidate_finished_event_history,
                )

                await invalidate_finished_event_history(session, [event_id])

            await session.commit()

        finally:
            await service.close()

    logger.info(
        "Polymarket win_prob backfill: market=%d event=%d snapshots=%d errors=%d",
        market_id, event_id, stats["snapshots_created"], len(stats["errors"]),
    )
    return stats


async def _backfill_historical_links(batch_size: int = 100):
    """Link past-game Kalshi AND Polymarket markets to their (now closed) events.

    The live matching task skips closed/completed events (past_cutoff filter).
    This backfill removes that filter to link markets for games that already
    happened. Idempotent: marks failed attempts in market_metadata so we
    don't re-check the same markets every run.

    Handles both sources:
    - Kalshi: ticker-based game detection + ticker date for time window
    - Polymarket: name-based game detection + commence_time for time window
    """
    from app.models.models import FuturesMarket, Event
    from sqlalchemy import text as _text, update as _update

    stats = {
        "scanned": 0, "linked": 0, "no_match": 0, "errors": [],
        "by_source": {"kalshi": {"scanned": 0, "linked": 0}, "polymarket": {"scanned": 0, "linked": 0}},
    }
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=48)

    async with get_task_session() as session:
        # ── Kalshi: ticker-prefix detection ──
        ticker_conditions = [
            func.lower(FuturesMarket.external_id).like(f"{p}%")
            for p in _KALSHI_GAME_TICKER_PREFIXES
        ]
        kalshi_result = await session.execute(
            select(FuturesMarket)
            .where(
                FuturesMarket.source == "kalshi",
                FuturesMarket.event_id.is_(None),
                or_(*ticker_conditions),
                or_(
                    FuturesMarket.market_metadata.is_(None),
                    ~FuturesMarket.market_metadata.has_key("backfill_link_failed"),
                ),
                FuturesMarket.commence_time < cutoff,
            )
            .order_by(FuturesMarket.commence_time.asc())
            .limit(batch_size)
        )
        kalshi_markets = kalshi_result.scalars().all()

        # ── Polymarket: fetch candidates, filter through is_game_level_market() in Python ──
        _SUPPORTED_SPORT_CATS = [
            "basketball", "baseball", "hockey", "soccer", "football",
            "tennis", "mma", "rugby", "lacrosse", "cricket",
        ]
        poly_result = await session.execute(
            select(FuturesMarket)
            .where(
                FuturesMarket.source == "polymarket",
                FuturesMarket.event_id.is_(None),
                FuturesMarket.llm_sport_category.in_(_SUPPORTED_SPORT_CATS),
                or_(
                    FuturesMarket.market_metadata.is_(None),
                    ~FuturesMarket.market_metadata.has_key("backfill_link_failed"),
                ),
                FuturesMarket.commence_time < cutoff,
            )
            .order_by(FuturesMarket.commence_time.asc())
            .limit(batch_size * 3)
        )
        poly_candidates = poly_result.scalars().all()
        poly_markets = [
            m for m in poly_candidates
            if is_game_level_market(m.name, m.category, external_id=m.external_id)
        ][:batch_size]

        all_markets = kalshi_markets + poly_markets

        for market in all_markets:
            stats["scanned"] += 1
            src = market.source
            stats["by_source"][src]["scanned"] += 1
            try:
                matchup = extract_matchup_with_ticker_fallback(
                    market.name, external_id=market.external_id,
                )
                if not matchup or not matchup.team_b:
                    await _mark_backfill_failed(session, market)
                    stats["no_match"] += 1
                    continue

                # Determine time reference: Kalshi uses ticker date, Polymarket uses commence_time
                if src == "kalshi":
                    ref_time = extract_game_date_from_ticker(market.external_id)
                    if not ref_time:
                        await _mark_backfill_failed(session, market)
                        stats["no_match"] += 1
                        continue
                    if ref_time.tzinfo is None:
                        ref_time = ref_time.replace(tzinfo=timezone.utc)
                else:
                    ref_time = market.commence_time
                    if not ref_time:
                        await _mark_backfill_failed(session, market)
                        stats["no_match"] += 1
                        continue
                    if ref_time.tzinfo is None:
                        ref_time = ref_time.replace(tzinfo=timezone.utc)

                matched = await _find_historical_event(
                    session, matchup, market, ref_time,
                )
                # #210 Item 1c: the historical backfill also bypassed the
                # duplicate-linkage guard. Route it through the same check so a
                # past-game market can't pile onto an event that already holds a
                # different-dated game market. Kalshi ref_time IS the ticker game
                # date; polymarket short-circuits to True inside the guard.
                refusal = None
                if matched:
                    refusal = await _check_duplicate_kalshi_linkage_reason(
                        session, matched["event_id"], market,
                        ref_time if src == "kalshi" else None,
                    )
                if refusal:
                    logger.info(
                        "Backfill linkage blocked (%s): %s %s would collide with "
                        "a different-dated game on event %d",
                        refusal, src, market.external_id or market.name[:40],
                        matched["event_id"],
                    )
                    # This stats dict has no "funnel" sub-dict; the counters are
                    # top-level here but keep the same split (#1811, #4965).
                    key = _FUNNEL_KEY_BY_REFUSAL.get(
                        refusal, "duplicate_linkage_blocked"
                    )
                    stats.setdefault(key, 0)
                    stats[key] += 1
                    await _mark_backfill_failed(session, market)
                    stats["no_match"] += 1
                    matched = None
                if matched:
                    eid = matched["event_id"]
                    await session.execute(
                        _update(FuturesMarket)
                        .where(FuturesMarket.id == market.id)
                        .values(event_id=eid)
                    )
                    stats["linked"] += 1
                    stats["by_source"][src]["linked"] += 1
                    logger.info(
                        "Backfill linked %s %s → event %d (%s vs %s)",
                        src, market.external_id or market.name[:40],
                        eid, matched["home_team"], matched["away_team"],
                    )
                    if market.group_id and src == "polymarket":
                        from sqlalchemy import text as _sql_text
                        await session.execute(_sql_text("""
                            UPDATE futures_markets
                            SET event_id = :eid
                            WHERE group_id = :gid
                              AND group_type = 'polymarket_sub_market'
                              AND (event_id IS NULL OR event_id != :eid)
                        """), {"eid": eid, "gid": market.group_id})
                else:
                    await _mark_backfill_failed(session, market)
                    stats["no_match"] += 1

                if stats["scanned"] % 20 == 0:
                    await session.commit()

            except Exception as e:
                logger.error("Backfill error for %s: %s", market.external_id or market.id, e)
                stats["errors"].append(str(e))

        await session.commit()

    logger.info(
        "Historical link backfill: scanned=%d linked=%d no_match=%d errors=%d",
        stats["scanned"], stats["linked"], stats["no_match"], len(stats["errors"]),
    )
    return stats


async def _mark_backfill_failed(session, market):
    """Mark a market as attempted-and-failed so we skip it next run."""
    from app.models.models import FuturesMarket
    from sqlalchemy import update

    meta = dict(market.market_metadata) if market.market_metadata else {}
    meta["backfill_link_failed"] = True
    await session.execute(
        update(FuturesMarket)
        .where(FuturesMarket.id == market.id)
        .values(market_metadata=meta)
    )


async def _find_historical_event(
    session, matchup, market, ref_time, *, allow_unclassified_bucket: bool = False,
):
    """Like _find_matching_event but without status/past_cutoff filters.

    Args:
        ref_time: For Kalshi = ticker-extracted game date (precise).
                  For Polymarket = commence_time (approximate, wider window).
        allow_unclassified_bucket: accept an event filed in our own sport's
            `_other` bucket. Off for the backfill, which is a forward path and
            must stay as strict as the golden set expects; on for Phase 1.5's
            resolved-row relink, which is choosing between moving a link and
            destroying it. See `_is_cross_sport_link`.
    """
    from app.models.models import Event

    teams_to_search = [matchup.team_a]
    if matchup.team_b:
        teams_to_search.append(matchup.team_b)

    ilike_conditions = []
    for team in teams_to_search:
        for search_term in _expand_team_search_terms(team):
            pattern = f"%{_escape_like(search_term)}%"
            ilike_conditions.append(Event.home_team_name.ilike(pattern))
            ilike_conditions.append(Event.away_team_name.ilike(pattern))

    if market.source == "kalshi":
        time_start = ref_time - timedelta(hours=6)
        time_end = ref_time + timedelta(hours=30)
    else:
        time_start = ref_time - timedelta(hours=48)
        time_end = ref_time + timedelta(hours=48)

    event_result = await session.execute(
        select(Event)
        .options(joinedload(Event.sport))
        .where(
            or_(*ilike_conditions),
            Event.commence_time.between(time_start, time_end),
        )
        .order_by(Event.commence_time)
        .limit(20)
    )
    candidates = event_result.scalars().unique().all()

    result = _score_candidates(
        candidates, matchup, market, ref_time, ref_time,
        allow_unclassified_bucket=allow_unclassified_bucket,
    )
    if result and result.get("score", 0) < 15:
        logger.debug(
            "Backfill rejecting low-confidence match (score=%d) for %s",
            result["score"], market.external_id or market.name[:40],
        )
        return None
    return result
