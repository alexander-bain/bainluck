"""Futures/Outrights API endpoints."""

import asyncio
import logging
import math
import os
import re
from contextvars import ContextVar
from functools import lru_cache, wraps
from hashlib import sha256
from time import perf_counter
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from statistics import mean, median
from types import SimpleNamespace
from typing import NamedTuple, Optional, Sequence

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select, and_, or_, func, exists, union, true, case
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, defer, joinedload, selectinload

from app.models import (
    Event,
    FuturesChartCache,
    FuturesMarket,
    FuturesOutcome,
    FuturesOddsSnapshot,
    Sport,
    Team,
)
from app.routes.admin_utils import _check_admin_secret
from app.services import get_db, OddsAPIService
from app.services.futures_chart_cache import (
    LARGE_CHART_FULL_RANGE_OUTCOME_THRESHOLD,
    LARGE_CHART_OUTCOME_THRESHOLD,
    LARGE_CHART_ROW_THRESHOLD,
    compute_market_fingerprint,
    enqueue_futures_chart_cache_fill,
    read_cached_chart_response,
    read_cached_market_rows as _read_cached_market_rows,
    read_cached_single_outcome_history as _read_cached_single_outcome_history,
    resolve_response_scope_key,
)
from app.utils import futures_page_cache as _futures_page_cache
from app.utils.discover_image_policy import filter_refused_image_url
from app.utils import futures_price_screen, movement_pool, probability_to_american
from app.utils.futures_dated_trades import TRADE_DISPLAY_MAX_AGE
from app.utils.futures_chart_series import question_identity
from app.utils.futures_league_key import (
    resolve_futures_league_sport_key,
    resolved_futures_sport_key,
)
from app.utils.futures_chart_budget import (
    BYPASS_OFF_PATH_CHART_GATE,
    CURRENT_CHART_DEADLINE,
    ChartBudgetExceeded,
    apply_chart_statement_timeout,
    new_chart_deadline,
    remaining_budget_ms,
    run_bounded_db_stage,
    run_bounded_stage,
    safe_rollback,
)
from app.utils.futures_single_outcome_history import (
    fetch_single_outcome_window_snapshots as _fetch_single_outcome_window_snapshots,
    session_is_postgres as _session_is_postgres,
)
from app.utils.futures_dated_trades import SWING_WINDOW, marked_trade_outcome_ids, volatile_outcomes
from app.utils.folded_futures_snapshots import (
    FoldedSnapshotPoint,
    expand_folded_snapshot_rows as _expand_folded_snapshot_rows,
    fetch_straddling_folded_rows as _fetch_straddling_folded_rows,
    fetch_window_snapshot_points as _fetch_window_snapshot_points,
)
from app.utils.durable_venue_receipt import log_durable_venue_serve
from app.utils.event_awards import (
    GRAMMY_TIE_LABEL,
    append_grammy_out_rows,
    grammy_nominee_fields,
    grammy_pre_nomination_board,
    is_grammy_general_field_market,
    is_grammy_graded_loss,
    is_grammy_song_contender,
    is_grammy_song_of_the_year,
    is_grammy_tie,
)
from app.utils.observed_span_steps import add_history_steps, add_timeline_steps
from app.utils.settlement_display import (
    VERDICT_UNKNOWN as SETTLEMENT_VERDICT_UNKNOWN,
    VERDICT_VOID as SETTLEMENT_VERDICT_VOID,
    applies_to_market as settlement_display_applies,
    settlement_display,
    voided_market_display,
)
from app.utils.feed_market_quality import (
    FEED_EXCLUSIVE_SUM_MIN,
    FEED_LOCKED_CERTAIN_HIGH,
    FEED_LOCKED_CERTAIN_LOW,
    book_has_a_buyer,
    is_empty_book_midpoint,
)
from app.utils.futures_history_basis import (
    carried_endpoint,
    carry_forward_quotes,
    devigged_consensus_by_time,
)
from app.utils.futures_market_snapshot import (
    dated_movement_points,
    normalized_field_comparisons,
    reader_change_24h,
)
from app.utils.futures_price_screen import (
    _as_float,
    _board_has_a_verdict,
    _book_refuted_outcome_ids,
    _closest_trade_by_outcome,
    _empty_book_outcome_ids,
    _fleet_newest_observation,
    _leg_prices_an_empty_book,
    _newest_kalshi_trades,
    _newest_venue_trade_rows,
    _refuted_midpoint_candidates,
    _refuted_midpoint_verdicts,
    _unlocated_in_broken_field_outcome_ids,
    _unsupported_head_outcome_ids,
    _unsupported_price_candidates,
    _unsupported_price_verdicts,
    dated_trade_points,
    load_thin_midpoint_trades,
    project_dated_trade_market,
    served_outcome_probability,
)
from app.utils.futures_categorization import correct_rate_decision_category, detect_league
from app.utils.futures_verified_title import (
    CONTRIBUTOR_SOURCES as VERIFIED_TITLE_SOURCES,
    SOURCE as REPRESENTATION_SOURCE,
    VERIFIED_TITLE as REPRESENTATION_VERIFIED_TITLE,
    KANSAS_SENATE_MARKET_IDS,
    NFL_TITLE,
    SUPER_BOWL_2027_ALIAS_ID,
    SUPER_BOWL_2027_BOARD_ID,
    SUPER_BOWL_2027_PREVIEW_OUTCOME_LIMIT,
    BoardRow,
    Composition,
    MarketFacts,
    Member,
    OutcomeOverlay,
    Refusal,
    compose_kansas_senate_settlement,
    compose_members,
    compose_outcomes,
    member_of,
    parse_aware,
    question_for,
    title_team_index,
)
from app.utils.registered_futures_pairs import (
    RegisteredFuturesPair,
    compose_registered_futures_pair,
    get_registered_futures_pair,
    merge_registered_pair_history,
)
from app.utils.generic_market_history import (
    TRADE_EXECUTION_TIER,
    captures_are_coarse,
    captures_cover_cell,
    captures_have_internal_hole,
    filter_rows_to_internal_holes,
)
from app.utils.grid_out_division_legs import drop_out_division_legs, out_legs_by_market
from app.utils.kalshi_archive_reader import (
    BASIS_HOURS as ARCHIVE_BASIS_HOURS,
    LIFETIME_FLOOR as ARCHIVE_LIFETIME_FLOOR,
    OVERLAP_REFUSAL as ARCHIVE_OVERLAP_REFUSAL,
    history_point as archive_history_point,
    load_archive_history,
    timeline_mark as archive_timeline_mark,
    wants_full_range,
)
from app.utils.full_range_live import (
    BASIS_LIVE as FULL_RANGE_BASIS_LIVE,
    SEAT_HELD,
    SEAT_UNKNOWN,
    hours_since as full_range_hours_since,
    read_older_live,
)
from app.utils.futures_unsupported_price import (
    MIDPOINT_TRADE_SOURCES,
    WITHHELD_PRICE_FIELDS,
    market_is_proved_exclusive_field,
    row_carries_a_verdict,
    snapshot_price_is_unsupported,
)
from app.utils.series_card_labels import market_threshold_label, reader_outcome_name
from app.utils.hook_staleness import hook_names_unpriced_outcome, is_hook_stale
from app.utils.leader_order import leader_first_outcomes
from app.utils.market_display_name import (
    clean_market_display_name,
    fill_market_display_name_blank,
    futures_reader_name,
)
from app.utils.market_shape import (
    ALL_SHAPES,
    SHAPE_DUEL,
    SHAPE_UNSHAPED,
    classify_market_shape,
)
from app.utils.market_team_sport import (
    _ONE_LEAGUE_TEAM_CATEGORIES,
    market_league_sport_key,
    market_names_womens_play,
)
from app.utils.name_normalization import normalize_team_name_for_matching
from app.utils.outcome_answer_shapes import (
    is_count_range_or_date_answer,
    is_non_entity_outcome_label,
)
from app.utils.outcome_display import is_field_outcome, is_placeholder_outcome_name
from app.utils.plain_total_title import (
    plain_total_lead_id,
    plain_total_title,
    total_title_sport,
)
from app.utils.event_completion import event_has_never_been_observed, started_without_result
from app.utils.event_rails import live_scheduled_settled_order
from app.utils.event_twin_fold import fold_twin_events
from app.utils.lifecycle import served_event_status
from app.utils.resolution_authority import CALIBRATION_TRUTH_ELIGIBLE_SOURCES
from app.utils.settled_hero import FINISHED_STATUSES
from app.utils.settlement_stamp import (
    BASIS_LAST_OBSERVATION,
    last_charted_timestamp as _last_charted_timestamp,
    settled_point_timestamp,
)
from app.utils.sport_keys import (
    LLM_CATEGORY_TO_SPORT_PREFIX,
    NO_SPORT_CATEGORY,
    sport_display_name,
)
from app.utils.opening_quote_validity import load_unsupported_opening_ids
from app.utils.tournament_stages import (
    get_stages_for_sport,
    classify_market_stage,
    get_datagolf_prefix,
    extract_tournament_name,
    tournament_names_match,
    is_game_level_market,
)

# Keep the route's existing batch entry point for the shared price screen.
withheld_price_outcome_ids_for_markets = (
    futures_price_screen.withheld_price_outcome_ids_for_markets
)


logger = logging.getLogger(__name__)

router = APIRouter()


# Kalshi ticker suffix extraction for sibling market discovery.
# Kalshi golf tickers: KX{TYPE}-{SUFFIX} where SUFFIX = tournament abbreviation + year
# e.g., KXPGATOP10-ARPIPBM26 → suffix "ARPIPBM26"
_KALSHI_TICKER_RE = re.compile(r"^[A-Z0-9]+-([A-Z0-9]{4,})$", re.IGNORECASE)

# The participant-name normalizer moved to `app.utils.golf_card_snapshot` in
# UX-P271, because the card receipt is computed over the keys it produces and a
# receipt whose normalizer could drift from this endpoint's would name a map this
# endpoint cannot apply. Imported under its original private name so every existing
# caller, patch target and test reference keeps resolving.
from app.utils.golf_card_snapshot import (  # noqa: E402
    progression_name_key as _progression_name_key,
)


def _extract_kalshi_suffix(external_id: str) -> Optional[str]:
    """Extract the tournament suffix from a Kalshi external_id.

    Returns None if the external_id doesn't match Kalshi ticker format.
    """
    if not external_id:
        return None
    m = _KALSHI_TICKER_RE.match(external_id)
    return m.group(1) if m else None


def _detect_elimination(history, threshold=0.005):
    """Detect if a participant has been eliminated from a tournament."""
    if len(history) < 3:
        return {"eliminated": False, "eliminated_at": None}
    tail = history[-3:]
    if all((p.get("probability") or 0) <= threshold for p in tail):
        for i, point in enumerate(history):
            if (point.get("probability") or 0) <= threshold:
                remaining = history[i:]
                if all((p.get("probability") or 0) <= threshold for p in remaining):
                    return {"eliminated": True, "eliminated_at": point["timestamp"]}
        return {"eliminated": True, "eliminated_at": tail[0]["timestamp"]}
    return {"eliminated": False, "eliminated_at": None}


def _norm_outcome_name(s) -> str:
    """Case/space-insensitive outcome-name key for champion-by-name matching."""
    return (s or "").strip().casefold()


def _apply_settled_winner_freeze(
    market,
    outcome_history,
    outcome_names,
    outcome_id_filter=None,
    champion_name=None,
    *,
    settle_ts=None,
    settle_basis=None,
):
    """Settled-means-settled evolution freeze (#1177, Queue #230/#232).

    When a market has a graded champion, that champion's path-to-resolution line
    MUST end at 1.0 at settlement time, regardless of which source's snapshots we
    happened to chart.

    "A champion" is ONE outcome with ``is_winner=True`` on a mutually-exclusive
    field, and EVERY graded winner on an independent one (#7921) — a cumulative
    ladder settles several rungs YES and a golf cut settles dozens, and each of
    those is a completed journey that must end at its win. The mutex case with
    two winners remains a no-op; see ``_co_winners_are_legitimate``. odds_api can fizzle to a longshot value on a settled field (Spain
    0.587 on the World Cup, Ryan Fox on the Open) while Kalshi resolves to ~1.0;
    #225 Item 3 already forces the winner's OUTCOME into the chart, but its LINE
    still ends wherever the charted source left it. This resolves the ending.

    Source-independent by design: it keys on the graded ``is_winner`` flag, NOT
    on the winner market's ``status`` (Kalshi settled winner markets stay
    ``status='open'`` — gotcha #33 — so status is unreliable) and NOT on which
    source is snapshot-richest. That means it also fires while the winner market
    is stuck open (the THOC26 class), as soon as the grade lands.

    ``champion_name`` extends this to the odds_api winner-field class (#1177/#1196,
    Queue #232): odds_api winner-field outcomes NEVER carry ``is_winner`` (the
    field just fizzles — Spain 0.618 on WC-2026), so the ``is_winner`` path can't
    fire. When no outcome is graded, the caller supplies the concept's
    AUTHORITATIVE structural crown (``_apply_settled_crown`` — the sole bracket
    survivor, not a raw price) and we resolve that champion's line by OUTCOME
    NAME. We only accept an UNGRADED market here (``winners == []``); a graded
    ``is_winner`` always takes precedence and a name arg is ignored.

    Read-side only (gotcha #21): appends/synthesizes a terminal CHART point;
    never writes snapshots or ``is_winner``. The terminal point carries
    settlement-time semantics (gotcha #22 spirit — the completed journey ends at
    the finish, not fabricated mid-event movement), and is never placed before
    the champion's own last real data point. Non-champion lines are left to
    terminate at their own last real value.

    ⭐ #6360 — WHERE THAT TIMESTAMP COMES FROM IS ITS OWN DECISION, AND IT USED
    TO END AT THE CLOCK. ``resolution_date`` is a SCHEDULE, and on Kalshi it is
    routinely in the FUTURE for a market that has already settled (gotcha #14),
    so ``min(resolution_date, now)`` returned ``now`` and the champion's point
    was stamped with the moment of the request — a dot that moves every time the
    page is opened, measured twice 28 s apart on `/api/futures/58675941/history`.
    ``app/utils/settlement_stamp.py`` holds the ladder that replaces it, the
    populations (8,773 markets on the clock arm, 593,549 unchanged) and the
    measurement that keeps ``settled_at`` OUT of first place.

    ``settle_ts`` (#7927) lets the caller read that ladder ONCE for a chart that
    has two freeze arms on it. It is not a convenience: the ladder's second
    witness is the chart's last real point, so whichever arm ran second would
    otherwise take the FIRST arm's synthesized point as its evidence — the
    self-evidence trap ``last_charted_timestamp`` is annotated in red about.
    Omit it and this function reads the ladder itself, exactly as before.

    ``settle_basis`` (#10955 Step 1) is WHICH witness answered that ladder, and
    it is served on the point as ``settlement_basis`` — see
    ``_served_settlement_basis``. It rides with ``settle_ts`` and means nothing
    without it: when ``settle_ts`` is omitted this function reads the pair
    itself and a lone ``settle_basis`` is ignored.
    """
    winners = [o for o in (market.outcomes or []) if getattr(o, "is_winner", False)]
    champs = []
    # Synthesizing a line the chart did not draw is a SINGLE-champion affordance:
    # a market's one champion must be visible even with no snapshots. It is not
    # extended to co-winners — see `_co_winners_are_legitimate`.
    allow_synthesis = True
    if len(winners) == 1:
        champs = [winners[0]]  # a graded grade always wins
    elif len(winners) >= 2:
        # #7921 — CO-WINNERS ARE THE NORM, NOT AN AMBIGUITY, ON AN INDEPENDENT
        # FIELD. 73 golfers make the cut; `>= 75 wins` and `>= 80 wins` both
        # settle YES on one cumulative ladder. This used to be a blanket no-op
        # ("co-winners fall through"), which left EVERY graded winner on 119,870
        # markets ending at a stale mid-price — 8,162 of them below 50% — while
        # the same page's own table already printed "Won · Settled" beside it.
        # The chart contradicted the verdict its own page had published.
        #
        # 🔴 The discriminator is NOT new and is NOT derived here: it is the
        # stored `futures_markets.mutually_exclusive` column that
        # `repair_kalshi_fabricated_loss` and `backfill_winners` already use for
        # exactly this question (two YES legs on a mutex field is a genuine
        # contradiction; on an independent field it is the answer). Deriving a
        # second opinion from names or outcome counts here is how the two halves
        # drift into disagreeing about the same market.
        if _co_winners_are_legitimate(market):
            champs = winners
            allow_synthesis = False
        # A mutex field with two winners is a CONTRADICTION, not a settlement:
        # it stays a no-op, because fabricating a terminal 1.0 on both legs would
        # publish the contradiction as truth. That population (1,404 markets) is
        # the fabricated-loss repair's, not this read path's.
    elif not winners and champion_name:
        norm = _norm_outcome_name(champion_name)
        named = [o for o in (market.outcomes or []) if _norm_outcome_name(getattr(o, "name", "")) == norm]
        if len(named) == 1:
            champs = [named[0]]
    # #698 — a champion whose own detail row says "Result unknown" is not
    # ended at 1.0; see `_detail_withholds_result`. Filtered AFTER selection so
    # the co-winner contradiction above still counts every stored grade.
    champs = [c for c in champs if not _detail_withholds_result(market, c)]
    if not champs:
        return  # nothing unambiguously graded to freeze
    # When the caller filtered to a single outcome, do not inject any OTHER
    # outcome's line into a view that didn't ask for it.
    if outcome_id_filter is not None:
        champs = [c for c in champs if c.id == outcome_id_filter]
        if not champs:
            return

    if settle_ts is None:
        settle_ts, settle_basis = _settled_chart_stamp_basis(market, outcome_history)

    for champ in champs:
        _freeze_one_winner_line(
            champ,
            outcome_history,
            outcome_names,
            settle_ts,
            allow_synthesis=allow_synthesis,
            settle_basis=settle_basis,
        )


def _settled_chart_stamp(market, outcome_history):
    """When a synthesized settlement point on THIS chart is stamped (#6360).

    One ladder, read once per chart, off the `outcome_history` as the series
    builder left it. Both freeze arms take their stamp from here so a settled
    board's winners and losers resolve at the SAME instant rather than a second
    apart, and so neither arm's injected point can become the other's witness.
    """
    return _settled_chart_stamp_basis(market, outcome_history)[0]


def _settled_chart_stamp_basis(market, outcome_history):
    """`_settled_chart_stamp` plus WHICH witness answered: `(stamp, basis)`.

    #10955 Step 1. The basis is one of the four `settlement_stamp` constants
    and is what the freeze arms serve as `settlement_basis`. The stamp is read
    exactly as `_settled_chart_stamp` reads it, once, before either arm
    appends.
    """
    return settled_point_timestamp(
        resolution_date=getattr(market, "resolution_date", None),
        last_observed=_last_charted_timestamp(outcome_history),
        settled_at=getattr(market, "settled_at", None),
        now=datetime.now(timezone.utc),
    )


def _served_settlement_basis(settle_basis, nudged: bool):
    """The `settlement_basis` a terminal settlement point serves, or None.

    #10955 Step 1. The point says which witness ACTUALLY placed it, as one of
    the four `settlement_stamp` constants, raw. Whether that witness is a known
    time is the reader's decision, not this route's.

    * Nudged to one second after the leg's own last real point: the time now
      comes from that observation, whatever the ladder said, so it serves
      `last_observation`.
    * Otherwise it serves the ladder's basis as given.
    * A caller that passed a bare `settle_ts` with no basis named no witness,
      so a point that was not nudged carries no key at all. Production always
      passes the pair.
    """
    if nudged:
        return BASIS_LAST_OBSERVATION
    return settle_basis


def _co_winners_are_legitimate(market) -> bool:
    """Is a field where SEVERAL outcomes may truthfully be graded winners?

    #7921. Strict ``is False`` on purpose — this FAILS CLOSED. A missing
    attribute, ``None`` (never measured), or a test double that auto-creates a
    truthy attribute all read as "we do not know", and an unknown field is
    treated as mutually exclusive so the freeze stays a no-op. The cost of
    failing open is publishing a grading contradiction as a settled result on a
    chart, which is exactly what the single-champion gate existed to prevent.
    """
    return getattr(market, "mutually_exclusive", None) is False


def _freeze_one_winner_line(
    champ,
    outcome_history,
    outcome_names,
    settle_ts,
    *,
    allow_synthesis: bool,
    settle_basis=None,
):
    """End ONE graded winner's charted line at 1.0. See the caller's docstring."""
    entry = outcome_history.get(champ.id)
    if entry and entry.get("history"):
        last = entry["history"][-1]
        last_ts = None
        try:
            last_ts = datetime.fromisoformat(str(last.get("timestamp")))
            if last_ts.tzinfo is None:
                last_ts = last_ts.replace(tzinfo=timezone.utc)
        except Exception:
            last_ts = None
        # A line that already converged to ~1.0 still gets its settlement
        # point. Since #10955 both clients read that point as the RESULT and
        # never draw it, so it adds no tail. Skipping it took "Won"/"Lost" off
        # the legend once the fuller venue history ended a line at 0.999
        # (109085 Kansas Senate, Nov 4). A line that already ends in a
        # settlement point keeps exactly that one (a second pass is a no-op).
        if last.get("bookmaker") == "settlement":
            entry["eliminated"] = False
            entry["eliminated_at"] = None
            return
        term_ts = settle_ts
        nudged = False
        if last_ts is not None and term_ts <= last_ts:
            term_ts = last_ts + timedelta(seconds=1)
            nudged = True
        point = {
            "timestamp": term_ts.isoformat(),
            "probability": 1.0,
            "american_odds": None,
            "bookmaker": "settlement",
        }
        served_basis = _served_settlement_basis(settle_basis, nudged)
        if served_basis is not None:
            point["settlement_basis"] = served_basis
        entry["history"].append(point)
        entry["eliminated"] = False
        entry["eliminated_at"] = None
    elif allow_synthesis:
        # Champion carried no charted snapshots at all — synthesize a minimal
        # terminal resolve point so the winner line exists and resolves.
        # Never nudged (there is no own point), so it serves the ladder's basis.
        point = {
            "timestamp": settle_ts.isoformat(),
            "probability": 1.0,
            "american_odds": None,
            "bookmaker": "settlement",
        }
        served_basis = _served_settlement_basis(settle_basis, False)
        if served_basis is not None:
            point["settlement_basis"] = served_basis
        outcome_history[champ.id] = {
            "outcome_id": champ.id,
            "name": outcome_names.get(champ.id, getattr(champ, "name", None) or "Unknown"),
            "history": [point],
            "eliminated": False,
            "eliminated_at": None,
        }


def _apply_settled_loser_freeze(
    market, outcome_history, settle_ts, outcome_id_filter=None, *, settle_basis=None
):
    """End an EVIDENCED graded loser's charted line at 0.0 (#7927).

    The mirror of the winner freeze, and it exists for the same reason: "settled
    means settled — charts show the completed journey". On
    `BMW PGA Championship - Make the Cut`, Tommy Fleetwood and Jon Rahm both
    MISSED the cut and both chart lines ended at **84%**, as the chart's final,
    permanent word, while the same page's Final Results table printed the
    opposite verdict beside it.

    🔴 WHY A LOSS IS HARDER TO KEY THAN A WIN, AND WHAT THE KEY IS.
    ``is_winner=True`` is self-evidencing: nothing writes it by accident. But
    ``is_winner=False`` is also the COLUMN DEFAULT, so on its own it cannot tell
    a graded NO from a row nobody ever graded — stamping 0.0 on the second would
    publish "this did not happen" about a question still open. The discriminator
    is ``resolution_source``, the field ``#4788``'s render rule already uses for
    exactly this question (a row with ``resolution_source IS NULL`` prints no
    verdict), and the SET is taken whole from
    ``app/utils/resolution_authority.py`` rather than written out here.

    ``CALIBRATION_TRUTH_ELIGIBLE_SOURCES`` is that set, and it is the right one
    for a reason that is not its name. Its defining property — the one its own
    module states — is *"the winner is established INDEPENDENTLY of the market's
    own price"*, and that is precisely the property a permanent 0.0 on a price
    chart needs. Reading the three exclusions it buys, in the order they would
    have hurt:

    * ``ungradeable_result`` is a RETRACTION, not a grade (CAL-P056/#1852): the
      state of a leg whose stored loss the venue never actually declared. It
      sits on ``is_winner=False`` rows priced at 0.995 — Alexander Zverev,
      US Open champion, carried exactly that pair for hours (#6012). A
      ``resolution_source IS NOT NULL`` key would have drawn the tournament
      winner's line down to zero.
    * ``settlement_sync`` and ``clean_resolution`` are price-derived: they set
      ``is_winner = price >= 0.95``, so on a wide field EVERY other leg is a
      "loser" by arithmetic on the very line being drawn. Grading a chart from
      its own last point is circular, and it would fire on whole fields.
    * the guess family (#754's poison class) asserts a loss with no cited
      authority at all.

    ``did_not_play`` and ``withdrew`` are excluded too, and that is a DECISION
    rather than a side effect: a withdrawal is not a contest lost. The reader's
    line should stop where the golfer stopped, not be carried to a zero that
    claims he was beaten. (Both are tier-1 terminal sources, so the set above
    already excludes them; the controls below pin it so a later widening of that
    set cannot sweep them in silently.)

    NO MARKET-LEVEL GATE, and that asymmetry with the winner arm is deliberate.
    Two graded winners can be a CONTRADICTION, which is why that arm consults
    ``mutually_exclusive``; a graded loss contradicts no sibling — every other
    leg of a field may truthfully have lost. And like the winner arm it keys on
    the grade, never on ``market.status``, so it still fires while a settled
    Kalshi market is stuck ``status='open'`` (gotcha #33).

    NEVER SYNTHESIZES. The winner arm may conjure a one-point line so a
    market's champion is visible at all; there is no reader value in conjuring a
    flat zero for a loser who was never drawn, and on this very market it would
    inject 64 new series into a 74-line chart. Only an already-drawn line is
    ended.

    Read-side only (gotcha #21): appends a terminal CHART point and writes
    nothing — not ``is_winner``, not a snapshot.

    ``settle_basis`` (#10955 Step 1) is served as ``settlement_basis`` exactly
    as on the winner arm (``_served_settlement_basis``); with ``settle_ts``
    omitted the pair is read here and a lone ``settle_basis`` is ignored.
    """
    if settle_ts is None:
        settle_ts, settle_basis = _settled_chart_stamp_basis(market, outcome_history)
    for outcome in market.outcomes or []:
        if not _is_evidenced_loss(outcome):
            continue
        if _detail_withholds_result(market, outcome):
            continue  # #698 — see `_detail_withholds_result`
        oid = getattr(outcome, "id", None)
        if outcome_id_filter is not None and oid != outcome_id_filter:
            continue
        entry = outcome_history.get(oid)
        if not entry or not entry.get("history"):
            continue  # never synthesized — see the docstring
        last = entry["history"][-1]
        # A line that already converged to the loss still gets its settlement
        # point: both clients read it as the RESULT and never draw it (#10955),
        # so it adds no tail, and without it the legend loses "Lost". One that
        # already ends in a settlement point keeps exactly that one.
        if last.get("bookmaker") == "settlement":
            continue
        last_ts = None
        try:
            last_ts = datetime.fromisoformat(str(last.get("timestamp")))
            if last_ts.tzinfo is None:
                last_ts = last_ts.replace(tzinfo=timezone.utc)
        except Exception:
            last_ts = None
        term_ts = settle_ts
        nudged = False
        if last_ts is not None and term_ts <= last_ts:
            term_ts = last_ts + timedelta(seconds=1)
            nudged = True
        point = {
            "timestamp": term_ts.isoformat(),
            "probability": 0.0,
            "american_odds": None,
            "bookmaker": "settlement",
        }
        served_basis = _served_settlement_basis(settle_basis, nudged)
        if served_basis is not None:
            point["settlement_basis"] = served_basis
        entry["history"].append(point)


def _is_evidenced_loss(outcome) -> bool:
    """Is this outcome an EVIDENCED graded loser? (#7927 — see the caller.)

    Strict ``is False`` on both halves, so this FAILS CLOSED. ``is_winner``
    being ``None`` is UNKNOWN truth (the column is nullable on purpose) and a
    ``MagicMock`` auto-attribute is a truthy Mock; both read as "not a graded
    loss" and the freeze declines. An unclassified or absent
    ``resolution_source`` declines for the same reason.
    """
    if getattr(outcome, "is_winner", None) is not False:
        return False
    return getattr(outcome, "resolution_source", None) in CALIBRATION_TRUTH_ELIGIBLE_SOURCES


def _detail_withholds_result(market, outcome) -> bool:
    """Does this row's DETAIL payload say its result is unknown? (#698 chart half)

    `/futures/62134744` (*Marchi vs. Lokoli: Match O/U 21.5*, Polymarket,
    resolved) stores both legs at 0.500000, `is_winner=false`,
    `clob_authoritative`. #11150 taught the detail payload to serve
    `settlement_display = unknown / nonterminal_stored_price` for that, and the
    page now reads "Result unknown · Last recorded 50%" on both rows — but this
    route's loser arm still took the sourced `false` as an evidenced loss and
    appended a 0.0 `settlement` point to BOTH lines, so the chart under that
    caption drew Over and Under falling to 0% together.

    The chart may not end a line at a result the same page declines to state.
    So this asks the detail contract itself — same function, same stored inputs
    (`current_probability`, never a charted point) — rather than a second rule
    that could drift from it. Scope is the contract's own scope
    (`applies_to_market`: resolved Polymarket); every other market answers
    False and both freeze arms behave exactly as before. A withheld line ends
    on its own last observed point, like any ungraded line.

    #12656: and a market the venue voided. A grader of our own may have picked a
    side from the score, and that pick would end its line at 100% and print "Won"
    in the chart, on a page that says neither side won.
    """
    if voided_market_display(market, market.outcomes or []) is not None:
        return True
    if not settlement_display_applies(market):
        return False
    verdict = settlement_display(
        is_winner=getattr(outcome, "is_winner", None),
        resolution_source=getattr(outcome, "resolution_source", None),
        stored_probability=getattr(outcome, "current_probability", None),
    )["verdict"]
    return verdict == SETTLEMENT_VERDICT_UNKNOWN


# A settled line must RETURN to its graded value at least this many times before
# the points between those returns are read as a republication rather than a
# journey. Measured, not chosen: across 74 settled markets and 565 charted lines
# (61 markets sampled off `settled_at`, plus all 13 `Make the Cut` markets), the
# return count is BIMODAL — 51 lines return 0 times and 514 return 7 or more.
# Not one line anywhere returns between 1 and 6. The threshold sits inside that
# empty band with margin on both sides, so the number is a property of the data
# rather than a tuning knob, and widening it later needs a new measurement.
_GRADE_RETURN_MIN = 3


def _at_grade(value, graded_value) -> bool:
    """Is this charted point AT the outcome's graded value?

    The same two epsilons the freeze arms use inline (``>= 0.999`` for a win,
    ``<= 0.001`` for a loss), named once here because three call sites now ask
    the question. Deliberately tolerant in only one direction: a de-vigged point
    lands a hair off the raw price, so 0.9989 is a near-miss that reads as a
    contradiction — harmless, because at chart scale the two are the same pixel
    and the point is dropped in favour of its neighbours at 1.0.
    """
    if value is None:
        return False
    return value >= 0.999 if graded_value >= 0.5 else value <= 0.001


def _settled_graded_values(market) -> dict:
    """Outcome id -> the value a settled field has GRADED that outcome at.

    The keys are not new and are not a third opinion: a graded winner is
    ``is_winner is True`` and a graded loser is ``_is_evidenced_loss`` — the
    ``resolution_source`` discriminator #7927 argued for at length two screens
    up. Strict ``is True`` on the winner half for the same fail-closed reason
    that function gives: ``None`` is unmeasured truth and a ``MagicMock``
    auto-attribute is truthy, and neither may license erasing a reader's points.

    A mutually-exclusive field with two graded winners returns ``{}`` — the same
    no-op, for the same reason, as the winner freeze: that is a grading
    CONTRADICTION, and a contradiction must not be used to decide which of a
    reader's observations were real.
    """
    outcomes = list(getattr(market, "outcomes", None) or [])
    winners = [o for o in outcomes if getattr(o, "is_winner", None) is True]
    if len(winners) >= 2 and not _co_winners_are_legitimate(market):
        return {}
    graded: dict = {}
    for outcome in winners:
        oid = getattr(outcome, "id", None)
        if oid is not None:
            graded[oid] = 1.0
    for outcome in outcomes:
        if _is_evidenced_loss(outcome):
            oid = getattr(outcome, "id", None)
            if oid is not None:
                graded[oid] = 0.0
    return graded


def _drop_post_decision_republication(history, graded_value):
    """Drop the stale echo a settled line keeps being redrawn with (#7935).

    ⭐ THE DEFECT THIS EXISTS FOR. `BMW PGA Championship - Make the Cut` charted
    Tommy Fleetwood swinging between **84% and 0% forty times** across the four
    days AFTER the cut had eliminated him — 2,990 such points on that one board,
    60 of its 74 lines saw-toothing, on the settled page's headline graphic.
    #7927 fixed that chart's last word; this is the same chart's sentence.

    The cause is producer-side and is lane1b's #7947: two tasks write
    ``bookmaker="datagolf_model"`` for one outcome — an hourly poll republishing
    *pre-tournament* predictions, and a 90-second in-play beat writing the real
    board — so each cycle stamps the stale pre-cut price, then the graded value
    ~50 s later, forever. **That fix stops the next tournament; it does not
    touch a stored row, so every settled board already written stays broken for
    its reader.** This is the half a reader can see today, and it is measured on
    the served payload: 7 of 13 `Make the Cut` markets, 439 lines, 15,038 points
    — 10.9% of every point that family charts.

    🔴 WHY THIS IS NOT KEYED ON "THE POINT DISAGREES WITH THE GRADE", which is
    the obvious rule and is WRONG. A longshot priced at ~0, trading up through a
    real journey, and finally losing would have every honest point it ever had
    erased by that rule: its first observation is already AT the graded value, so
    everything after it "contradicts" a decision that had not happened yet. The
    anchor has to separate *a line that was decided* from *a line that merely
    touched the number*, and a single touch cannot tell those apart.

    What separates them is the symptom the issue was filed about — the line keeps
    COMING BACK. A republication returns to the grade once per producer cycle,
    tens of times; a journey crosses it once. That is measurably bimodal (see
    ``_GRADE_RETURN_MIN``), so the rule fails closed on every real journey in the
    population rather than on a judgement about which values look plausible.

    So: after the first observation AT the grade, if the line returns to the
    grade at least ``_GRADE_RETURN_MIN`` times, the points that contradict the
    grade between those returns are a republication and are not drawn. Otherwise
    the line is returned UNCHANGED — the same object, so a response that does not
    carry this defect is byte-for-byte what it was.

    Everything up to and including the first at-grade observation is always kept:
    the journey TO the decision is the part of the chart worth reading, and this
    never touches it.

    Read-side only (gotcha #21): filters what this response draws. It writes no
    snapshot, deletes no row, and the next request re-derives it from the same
    stored history — so if the producer fix makes it unnecessary, it simply stops
    finding anything.
    """
    first_at = next(
        (i for i, pt in enumerate(history) if _at_grade(pt.get("probability"), graded_value)),
        None,
    )
    if first_at is None:
        return history  # never reached its grade in-window: nothing was decided here
    returns = 0
    prev_at = True
    for pt in history[first_at + 1:]:
        at = _at_grade(pt.get("probability"), graded_value)
        if at and not prev_at:
            returns += 1
        prev_at = at
    if returns < _GRADE_RETURN_MIN:
        return history  # a journey, not an echo — see the docstring
    return history[: first_at + 1] + [
        pt for pt in history[first_at + 1:] if _at_grade(pt.get("probability"), graded_value)
    ]


def _detect_round_boundaries_from_eliminations(outcome_histories, existing_boundaries):
    """Detect round boundaries from simultaneous elimination patterns."""
    if existing_boundaries:
        return existing_boundaries
    elimination_times = []
    for info in outcome_histories.values():
        elim = info.get("eliminated_at")
        if elim:
            try:
                ts = datetime.fromisoformat(elim.replace("Z", "+00:00")).timestamp()
                elimination_times.append(ts)
            except (ValueError, AttributeError):
                continue
    if len(elimination_times) < 2:
        return None
    elimination_times.sort()
    clusters = []
    current_cluster = [elimination_times[0]]
    for ts_val in elimination_times[1:]:
        if ts_val - current_cluster[-1] < 24 * 3600:
            current_cluster.append(ts_val)
        else:
            clusters.append(current_cluster)
            current_cluster = [ts_val]
    clusters.append(current_cluster)
    boundaries = []
    for i, cluster in enumerate(clusters):
        if len(cluster) >= 2:
            avg_ts = sum(cluster) / len(cluster)
            boundaries.append({
                "timestamp": datetime.fromtimestamp(avg_ts, tz=timezone.utc).isoformat(),
                "label": "Round " + str(i + 1),
            })
    return boundaries if boundaries else None

def _derive_round_boundaries(metadata: dict | None) -> list[dict] | None:
    """Extract round boundary markers from FuturesMarket.market_metadata.round_history.

    Returns a list of {timestamp, label} dicts suitable for chart ReferenceLine markers,
    or None if no round history exists.
    """
    if not metadata:
        return None
    round_history = metadata.get("round_history")
    if not round_history:
        return None
    return [
        {"timestamp": entry["timestamp"], "label": entry.get("label", f"R{entry.get('round', '?')}")}
        for entry in round_history
        if "timestamp" in entry
    ]


# NOTE: Specific routes MUST come before /{market_id} to avoid being matched as IDs


@router.get("/debug/sources")
async def debug_futures_sources(request: Request, db: AsyncSession = Depends(get_db)):
    """Debug endpoint to see futures counts by source and status. Requires admin auth."""
    _check_admin_secret(request=request)
    # Count by source and status
    query = select(
        FuturesMarket.source,
        FuturesMarket.status,
        func.count(FuturesMarket.id).label("count")
    ).group_by(FuturesMarket.source, FuturesMarket.status)

    result = await db.execute(query)
    rows = result.all()

    breakdown = {}
    for row in rows:
        source = row.source or "unknown"
        if source not in breakdown:
            breakdown[source] = {"total": 0, "by_status": {}}
        breakdown[source]["by_status"][row.status] = row.count
        breakdown[source]["total"] += row.count

    # Get sample markets from each source
    samples = {}
    for source in breakdown.keys():
        sample_query = (
            select(FuturesMarket.id, FuturesMarket.name, FuturesMarket.status, FuturesMarket.updated_at)
            .where(FuturesMarket.source == source)
            .order_by(FuturesMarket.updated_at.desc())
            .limit(3)
        )
        sample_result = await db.execute(sample_query)
        samples[source] = [
            {"id": r.id, "name": r.name, "status": r.status, "updated_at": r.updated_at.isoformat() if r.updated_at else None}
            for r in sample_result.all()
        ]

    return {
        "breakdown": breakdown,
        "samples": samples,
    }


@router.get("/available")
async def get_available_futures(request: Request):
    """
    Get list of sports with futures markets available from The Odds API.

    Requires admin auth (makes a direct Odds API call).
    """
    _check_admin_secret(request=request)
    try:
        service = OddsAPIService()
        sports = await service.get_sports_with_outrights()
        await service.close()

        return {
            "sports": [
                {
                    "key": s["key"],
                    "group": s.get("group"),
                    "title": s.get("title"),
                    "description": s.get("description"),
                }
                for s in sports
            ],
            "count": len(sports),
        }
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Error fetching from Odds API: {type(e).__name__}")


# ── /movers: why "Biggest Movers" cost 11 s of database time to produce ten
# ── rows, and the bound that removes it. LAT-P108.
#
# The old query was `futures_outcomes JOIN futures_markets ... ORDER BY
# abs(probability_change_24h) DESC LIMIT n`. `abs()` is not indexed, so Postgres
# parallel-seq-scanned 1.95 M outcome rows, hash-joined 124 k survivors and
# sorted all of them to emit ten. Measured on production 2026-08-28:
# 11,129 ms execution, 9,799 ms of it in the seq scan alone.
#
# THE BOUND. `futures_markets.max_movement_24h` is, by the definition of the
# task that writes it (`app.tasks.update_max_movement`, every 10 min),
# `MAX(ABS(outcome.probability_change_24h))` for that market. So an outcome whose
# |change| beats the smallest max_movement in the pool must live in a market
# already inside the pool: the pool is a provable SUPERSET of the answer, not a
# sample of it. `routes/feed.py` and `routes/admin_judgments.py` already read the
# column this way; this is the third consumer, not a new idea.
#
# Verified on production 2026-08-28, not asserted — one atomic statement per
# probe so the two arms see the same snapshot: limit 10 / pool 400 and limit 20 /
# pool 800 both return the IDENTICAL id list AND value vector as the unbounded
# scan. At limit 100 / pool 1500 the value vector is still identical and the ids
# differ inside a tie group, which the legacy query never determined either — its
# `ORDER BY abs(...) DESC` carries no tie-break and hundreds of outcomes sit on
# the same value.
#
# 🔴 WHAT THIS DELIBERATELY DOES **NOT** FIX, because doing it here would be
# wrong: three of the ten rows this endpoint served on 2026-08-28 were last
# written on 2026-07-24 — thirty-five days of "24-hour change". A read-side
# freshness filter on the outcome's own poll stamp looks like the fix and is NOT
# compatible with this bound: `max_movement_24h` is computed over ALL of a
# market's outcomes including stale ones, so ranking the pool by it while
# filtering the answer by freshness breaks the superset guarantee — measured, at
# limit 20 the two arms disagree on VALUES, not just on ties. The staleness is an
# upstream data bug (nothing ever clears `probability_change_24h` on a row that
# stops being written) and it is parked as one, with the evidence.
#
# ⚠️ That paragraph deliberately avoids writing the comparison out. #2024's
# census (`tests/test_futures_stamp_semantics.py`) greps `app/routes` for a
# literal stamp comparison, and an earlier draft of this COMMENT tripped it —
# a 14-minute suite spent on prose. Recorded rather than worked around silently.
#
# Reversible without a deploy: `FUTURES_MOVERS_POOLED=0` restores the legacy
# scan — which is also the ORACLE the equivalence gate drives both paths through.
_MOVERS_POOLED = os.getenv("FUTURES_MOVERS_POOLED", "1").strip().lower() not in (
    "0",
    "false",
    "no",
)

#: Statuses a market must be in to have a mover. Unchanged from the legacy query.
_MOVERS_OPEN_STATUSES = ("open", "active")

#: `limit` was unbounded. iOS asks for 10 and the default is 20; anything past
#: this is a caller sorting a 3.2 M-row table on our dime.
_MOVERS_MAX_LIMIT = 100

#: Pool size, in markets. The bound is sound at any size — 40x the ask and a
#: floor of 400 buy margin over the ~10-minute lag of `update_max_movement`, so
#: a market that leaps into contention between two runs of that task is still
#: very likely inside the pool. The ceiling is where the pool sort stops being
#: cheap (production: 200 -> 627 ms, 1000 -> 1,138 ms, 2500 -> 2,833 ms).
_MOVERS_POOL_PER_ITEM = 40
_MOVERS_POOL_MIN = 400
_MOVERS_POOL_MAX = 1500


def _clamp_movers_limit(limit: int) -> int:
    """Clamp rather than 422 — a shipped iOS build must not start erroring."""
    return max(1, min(int(limit), _MOVERS_MAX_LIMIT))


_MOVERS_CANDIDATE_FACTOR = 10
_MOVERS_CANDIDATE_MIN = 100
_MOVERS_CANDIDATE_MAX = 250
_MOVERS_MAX_FETCH_BATCHES = 4

#: #14183 Call 111 + Decision 560: A: exclude game-linked and settled markets
#: directly inside the pool/query so live game nights never fill the candidate pool
#: with game legs. Unlinked single-game markets (known by name/sport/ticker) are
#: excluded at all times by `_movers_should_exclude_decided`, and
#: `build_and_cache_movers` fetches further distinct-market batches until `limit`
#: accepted rows are filled or exhausted.
_MOVERS_MARKET_SQL_EXCLUSIONS = (
    FuturesMarket.event_id.is_(None),
    FuturesMarket.settled_at.is_(None),
)


def _movers_market_pool_size(limit: int) -> int:
    return max(_MOVERS_POOL_MIN, min(_MOVERS_POOL_MAX, limit * _MOVERS_POOL_PER_ITEM))


def _movers_candidate_limit(limit: int) -> int:
    """Over-fetch raw candidates so stale/unbanked top rows do not starve valid dated movers."""
    return max(
        limit,
        min(_MOVERS_CANDIDATE_MAX, max(_MOVERS_CANDIDATE_MIN, limit * _MOVERS_CANDIDATE_FACTOR)),
    )


def _build_movers_query(
    limit: int,
    *,
    pooled: bool,
    offset: int = 0,
    one_per_market: bool = False,
):
    """Build the `/futures/movers` query.

    `pooled=False` is the legacy full-scan arm, kept as rollback and as the
    equivalence oracle the gate drives both paths through.
    """
    conditions = [
        FuturesOutcome.probability_change_24h.isnot(None),
        FuturesOutcome.current_probability.isnot(None),
    ]

    if pooled:
        # LAT-P151: the pool SHAPE moved to `app/utils/movement_pool.py` so the
        # second consumer of this bound (search-suggestions section 3) reads the
        # same claim about `max_movement_24h` rather than re-spelling it. The
        # SIZE stays here — it scales with this route's caller-supplied `limit`,
        # which is a decision the other consumer does not have. Nothing about
        # the emitted SQL changes; `test_pooled_sql_bounds_the_market_scan` and
        # the equivalence gate below it are the pins.
        market_pool = movement_pool.market_pool_subquery(
            pool_size=_movers_market_pool_size(limit),
            statuses=_MOVERS_OPEN_STATUSES,
            conditions=_MOVERS_MARKET_SQL_EXCLUSIONS,
        )
        base_conditions = [*conditions, FuturesOutcome.market_id.in_(market_pool)]
        joined_market = False
    else:
        base_conditions = [
            *conditions,
            FuturesMarket.status.in_(_MOVERS_OPEN_STATUSES),
            *_MOVERS_MARKET_SQL_EXCLUSIONS,
        ]
        joined_market = True

    if one_per_market:
        inner = select(
            FuturesOutcome.id.label("outcome_id"),
            func.row_number()
            .over(
                partition_by=FuturesOutcome.market_id,
                order_by=(
                    func.abs(FuturesOutcome.probability_change_24h).desc(),
                    FuturesOutcome.probability_change_24h.desc(),
                    FuturesOutcome.id.asc(),
                ),
            )
            .label("rn"),
        )
        if joined_market:
            inner = inner.join(FuturesMarket, FuturesOutcome.market_id == FuturesMarket.id)
        inner = inner.where(
            *base_conditions,
            FuturesOutcome.is_winner.isnot(True),
            FuturesOutcome.resolution_source.is_(None),
        ).subquery()

        query = (
            select(FuturesOutcome)
            .join(inner, FuturesOutcome.id == inner.c.outcome_id)
            .options(
                joinedload(FuturesOutcome.market).selectinload(FuturesMarket.outcomes)
            )
            .where(inner.c.rn == 1)
            .order_by(
                func.abs(FuturesOutcome.probability_change_24h).desc(),
                FuturesOutcome.probability_change_24h.desc(),
                FuturesOutcome.id.asc(),
            )
        )
        if offset > 0:
            query = query.offset(offset)
        return query.limit(limit)

    query = select(FuturesOutcome)
    if joined_market:
        query = query.join(FuturesMarket, FuturesOutcome.market_id == FuturesMarket.id)
    query = (
        query.options(
            joinedload(FuturesOutcome.market).selectinload(FuturesMarket.outcomes)
        )
        .where(*base_conditions)
        .order_by(func.abs(FuturesOutcome.probability_change_24h).desc())
    )
    if offset > 0:
        query = query.offset(offset)
    return query.limit(limit)


#: The route's own write-through TTL, unchanged from LAT-P108. A reader that
#: cold-builds keeps the answer for a minute; the WARMER (below) writes a longer
#: one, and the two are deliberately different numbers — see
#: `app/tasks/futures_movers_warm.py` for why a reader's TTL and a producer's
#: are not the same question.
MOVERS_ROUTE_TTL_SECONDS = 60


def movers_cache_key(hours: int, limit: int) -> str:
    """The Redis key for one `(hours, limit)` shape. ONE minter, one format.

    LAT-P115. The warmer writes the key the route reads, so the format cannot
    live in two places: a producer that mints `movers:24:10` while the consumer
    reads `movers:24:0010` warms nothing and reports success — gotcha #53's
    shape, and the reason `hub_cache_keys` / `league_cache_keys` exist next door
    rather than being re-spelled inside their refresh tasks.

    `limit` is clamped by the CALLER before it reaches here, so this function is
    a pure format and the clamp has exactly one home (`_clamp_movers_limit`).
    """
    return f"bainluck:movers:v3:{hours}:{limit}"


async def build_and_cache_movers(
    hours: int,
    limit: int,
    db: AsyncSession,
    redis=None,
    *,
    ttl: int = MOVERS_ROUTE_TTL_SECONDS,
) -> dict:
    """Build one movers payload and write it to its cache key. Never raises on Redis.

    LAT-P115 extracted this from the route body so that `update_max_movement` —
    the 10-minute task that WRITES the very column this answer is ranked by — can
    publish the answer instead of leaving every reader to derive it.

    🔴 THE EXTRACTION IS THE POINT, not a tidy-up. The alternative was a warmer
    that re-implements the payload, and a warmed payload that differs from the
    served one by a single key is worse than no warmer at all: it is a wrong
    answer served fast, to the only client that exists, with the cache hiding it.
    `timeframe_hours` alone is strip-unsafe in shipped iOS (see below) — a second
    copy of this dict is one refactor away from omitting it and crashing every
    build in the wild.

    The route passes no `ttl` and therefore keeps LAT-P108's 60 s exactly.
    """
    import json as _json

    batch_size = _movers_candidate_limit(limit)
    accumulated_outcomes: list = []
    seen_batch_markets: set[int] = set()
    offset = 0
    response: dict | None = None

    for _batch_idx in range(_MOVERS_MAX_FETCH_BATCHES):
        query = _build_movers_query(
            batch_size,
            pooled=_MOVERS_POOLED,
            offset=offset,
            one_per_market=True,
        )
        result = await db.execute(query)
        batch = result.unique().scalars().all()
        if not batch:
            break
        for row in batch:
            mid = getattr(row, "market_id", None)
            if mid is not None:
                if mid in seen_batch_markets:
                    continue
                seen_batch_markets.add(mid)
            siblings = _movers_loaded_siblings(getattr(row, "market", None))
            if siblings:
                accumulated_outcomes.extend(siblings)
            else:
                accumulated_outcomes.append(row)
        response = _movers_payload(accumulated_outcomes, hours, limit=limit)
        if len(response["movers"]) >= limit or len(batch) < batch_size:
            break
        offset += len(batch)

    if response is None:
        response = _movers_payload(accumulated_outcomes, hours, limit=limit)

    if redis is not None:
        try:
            redis.setex(
                movers_cache_key(hours, limit),
                ttl,
                _json.dumps(response, default=str),
            )
        except Exception:
            pass

    return response


_MOVERS_LONG_RUNNING_DECIDED_MIN_AGE = timedelta(days=7)
_MOVERS_GAME_RESOLUTION_WINDOW = timedelta(days=1)


_REAL_DATETIME = datetime


def _to_utc_datetime(dt: datetime | None) -> datetime | None:
    if not isinstance(dt, _REAL_DATETIME):
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


from app.utils.sport_keys import (
    LLM_CATEGORY_TO_SPORT_PREFIX as _MOVERS_LLM_CATEGORY_TO_SPORT_PREFIX,
    SPORT_PREFIX_TO_LLM_CATEGORY as _MOVERS_SPORT_PREFIX_TO_LLM_CATEGORY,
)

# #14183 (560: A): explicit sport-category allowlist for `llm_sport_category` so
# non-sport categories (economics, politics, tech, entertainment, weather, etc.)
# never satisfy `_movers_has_sport` regardless of the market question phrasing.
_MOVERS_SPORT_CATEGORIES: frozenset[str] = (
    frozenset(_MOVERS_SPORT_PREFIX_TO_LLM_CATEGORY.values())
    | frozenset(_MOVERS_LLM_CATEGORY_TO_SPORT_PREFIX)
    | frozenset(_MOVERS_SPORT_PREFIX_TO_LLM_CATEGORY)
    | {"horse_racing", "poker", "cycling", "sports", "sport"}
)


def _movers_sport_category(market) -> str:
    """Return normalized sport category when ``market`` identifies an actual sport."""
    llm_cat = getattr(market, "llm_sport_category", None)
    if isinstance(llm_cat, str):
        normalized = llm_cat.strip().lower()
        if normalized in _MOVERS_SPORT_CATEGORIES:
            return normalized

    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy.exc import NoInspectionAvailable

    try:
        unloaded = sa_inspect(market).unloaded
    except NoInspectionAvailable:
        unloaded = ()
    if "sport" not in unloaded:
        sport_obj = getattr(market, "sport", None)
        sport_key = getattr(sport_obj, "key", None)
        if isinstance(sport_key, str) and sport_key.strip():
            return sport_key.strip().lower().split("_", 1)[0]
        if sport_obj:
            return "sport"
    if getattr(market, "sport_id", None) is not None:
        return "sport"
    return ""


def _movers_has_sport(market) -> bool:
    """True when ``market`` carries a sport (never non-sport categories)."""
    return bool(_movers_sport_category(market))


def _movers_is_tennis_or_esports(market) -> bool:
    """True when ``market`` is classified under tennis or esports."""
    cat = _movers_sport_category(market)
    return cat in {"tennis", "esports"} or cat.startswith(("tennis", "esports"))


_MOVERS_PREFIXED_VS_RE = re.compile(
    r"^(?P<a_side>[\w][\w\s.'\-()/&]{0,59}?)\s+(?:vs\.?|v\.)\s+"
    r"(?P<b_side>[\w][\w\s.'\-()/&]{0,59}?)$",
    re.IGNORECASE,
)
_MOVERS_NON_SPORT_PREFIX_RE = re.compile(
    r"(?:^\d{4}\b|\b(?:"
    r"election|presidential|senate|house|governor|primary|nominee|nomination|"
    r"politics|political|supreme\s+court|scotus|court|lawsuit|case|trial|"
    r"tariff|economy|economics|fed|crypto|bitcoin|stock|stocks|market|markets|"
    r"box\s+office|oscar|oscars|grammy|emmy|ai|tech|geopolitics|weather|"
    r"climate|polls|poll|approval|debate"
    r")\b)",
    re.IGNORECASE,
)
_MOVERS_EMBEDDED_VS_RE = re.compile(r"\b(?:vs\.?|v\.)\s", re.IGNORECASE)
_MOVERS_PERIOD_SUFFIX_RE = re.compile(
    r"\s*[-–—]\s*(?:Set|Map|Period|Quarter|Inning|Half)\s+\d+"
    r"\s+(?:Winner|Result|Total|Handicap)\s*$",
    re.IGNORECASE,
)
_MOVERS_GAME_PREFIX_RE = re.compile(
    r"(?:^[WM](?:15|25|35|40|50|60|75|80|100|125)\b"
    r"|\((?:Singles|Doubles|Mixed(?:\s+Doubles)?|Qualifying|Qualification)\)$"
    r"|\b(?:ITF|UTR|ATP|WTA|Challenger|Grand\s+Slam|Davis\s+Cup|"
    r"Billie\s+Jean\s+King\s+Cup|Laver\s+Cup|United\s+Cup|Roland\s+Garros|"
    r"Wimbledon|Australian\s+Open|French\s+Open|US\s+Open|"
    r"Overwatch|Counter-Strike|CS2|CS:GO|CSGO|Dota(?:\s*2)?|"
    r"League\s+of\s+Legends|LoL|Valorant|Rocket\s+League|Call\s+of\s+Duty|COD|"
    r"Rainbow\s+Six|R6|Apex\s+Legends|Honor\s+of\s+Kings|Mobile\s+Legends|"
    r"PUBG|StarCraft(?:\s*2)?|Hearthstone|Street\s+Fighter|Tekken|"
    r"Super\s+Smash\s+Bros|EA\s+Sports\s+FC|FIFA|Esports)\b)",
    re.IGNORECASE,
)


def _movers_is_prefixed_single_game_name(
    name: str,
    *,
    allow_unlisted_prefix_or_bare: bool = False,
) -> bool:
    """True when a market name describes a single ``A vs B`` match (#14183).

    Without tennis/esports sport context, requires a colon-separated tour/game
    signal (best-of marker, ``UTR``/``ITF``/``W15``/esports game prefix, known
    category prefix, or numbered period suffix) so non-game colon-prefixed
    futures such as ``Annual Return: DXY vs. Gold`` stay allowed. When
    ``allow_unlisted_prefix_or_bare`` is True (tennis/esports), both bare and
    tour/league-prefixed ``A vs B`` shapes match.
    """
    from app.utils.prediction_market_matching import (
        _CATEGORY_PREFIX_RE,
        _DERIVATIVE_SUFFIX_RE,
        _ESPORTS_BEST_OF_RE,
        _MATCHUP_NON_GAME_KEYWORDS,
        _has_futures_matchup_keyword,
        _is_season_aggregate_name,
        _looks_like_team_name,
        _strip_more_markets,
    )

    cleaned = name.strip()
    if not cleaned or "?" in cleaned:
        return False

    has_colon = ":" in cleaned
    if has_colon:
        prefix, _, rest = cleaned.partition(":")
        prefix = prefix.strip()
        rest = rest.strip()
        if not prefix or len(prefix) > 40 or not rest:
            return False
        if _MOVERS_EMBEDDED_VS_RE.search(prefix) or _MOVERS_NON_SPORT_PREFIX_RE.search(prefix):
            return False
    else:
        prefix = ""
        rest = cleaned

    bo_match = _ESPORTS_BEST_OF_RE.search(rest)
    period_stripped = False
    if bo_match is not None:
        rest = rest[: bo_match.start()].strip()
    else:
        rest = _strip_more_markets(rest)
        rest = _DERIVATIVE_SUFFIX_RE.sub("", rest).strip()
        without_period = _MOVERS_PERIOD_SUFFIX_RE.sub("", rest).strip()
        period_stripped = without_period != rest
        rest = without_period

    if has_colon:
        has_game_sign = (
            allow_unlisted_prefix_or_bare
            or bo_match is not None
            or period_stripped
            or _MOVERS_GAME_PREFIX_RE.search(prefix) is not None
            or _CATEGORY_PREFIX_RE.match(f"{prefix}:") is not None
        )
        if not has_game_sign:
            return False
    elif not (allow_unlisted_prefix_or_bare or bo_match is not None):
        return False

    if ":" in rest or not rest:
        return False

    matchup = _MOVERS_PREFIXED_VS_RE.match(rest)
    if matchup is None:
        return False

    side_a = matchup.group("a_side").strip()
    side_b = matchup.group("b_side").strip()
    if _MOVERS_EMBEDDED_VS_RE.search(side_a) or _MOVERS_EMBEDDED_VS_RE.search(side_b):
        return False
    if len(side_a.split()) > 6 or len(side_b.split()) > 6:
        return False

    if _is_season_aggregate_name(cleaned) or (prefix and _has_futures_matchup_keyword(prefix)):
        return False
    if bo_match is not None:
        # Real esports rosters (e.g. "ZETA DIVISION") can include "division" inside a "(BOn)" match.
        side_keywords = tuple(kw for kw in _MATCHUP_NON_GAME_KEYWORDS if kw != "division")
        if any(
            kw in side.lower()
            for side in (side_a, side_b)
            for kw in side_keywords
        ):
            return False
    elif _has_futures_matchup_keyword(side_a, side_b):
        return False
    return _looks_like_team_name(side_a) and _looks_like_team_name(side_b)


def _movers_is_single_game(market) -> bool:
    """True when ``market`` belongs to one game (#14183 Amended Call 102)."""
    if market is None:
        return False
    if getattr(market, "event_id", None) is not None:
        return True
    if getattr(market, "container_of_event_id", None) is not None:
        return True
    from app.utils.prediction_market_matching import (
        extract_matchup,
        is_kalshi_game_level_ticker,
    )

    external_id = getattr(market, "external_id", None)
    if external_id and is_kalshi_game_level_ticker(external_id):
        return True
    name = getattr(market, "name", None)
    if not isinstance(name, str) or not name.strip():
        return False
    if _movers_has_sport(market) and extract_matchup(name, external_id) is not None:
        return True
    return _movers_is_prefixed_single_game_name(
        name,
        allow_unlisted_prefix_or_bare=_movers_is_tennis_or_esports(market),
    )


def _movers_game_time_passed(market, *, now_utc: datetime) -> bool:
    """True when a single-game market's resolution/scheduled window has passed."""
    res_utc = _to_utc_datetime(getattr(market, "resolution_date", None))
    if res_utc is not None:
        return res_utc <= now_utc
    commence_utc = _to_utc_datetime(getattr(market, "commence_time", None))
    if commence_utc is not None:
        return commence_utc + _MOVERS_GAME_RESOLUTION_WINDOW <= now_utc
    return False


def _movers_loaded_siblings(market):
    """Return preloaded ``market.outcomes`` or ``None`` when absent/unloaded."""
    if market is None:
        return None
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy.exc import NoInspectionAvailable

    try:
        if "outcomes" in sa_inspect(market).unloaded:
            return None
    except NoInspectionAvailable:
        # Unit-test SimpleNamespace mocks are not SQLAlchemy-instrumented; inspect `.outcomes` directly.
        pass
    siblings = getattr(market, "outcomes", None)
    return siblings or None


def _movers_market_is_decided(market) -> bool:
    """True when sibling outcomes on ``market`` satisfy ``_market_is_decided`` (#14183 Call 77)."""
    siblings = _movers_loaded_siblings(market)
    if not siblings:
        return False
    return _market_is_decided(
        {
            "outcomes": [
                {"probability": getattr(sib, "current_probability", None)}
                for sib in siblings
            ]
        }
    )


def _movers_outcome_is_graded(outcome) -> bool:
    """True when a single outcome row has been graded/settled (#14183 535: A)."""
    return outcome is not None and (
        getattr(outcome, "is_winner", None) is True
        or bool(getattr(outcome, "resolution_source", None))
    )


def _movers_market_is_graded(market) -> bool:
    """True when the whole ``market`` is settled/graded (#14183 535: A).

    An open market keeps its live rungs unless all loaded siblings are graded
    or its outcomes are mutually exclusive and one has won. Graded outcome
    rows themselves are filtered in ``_movers_payload``.
    """
    if market is None:
        return False
    status = getattr(market, "status", None)
    if isinstance(status, str) and status.strip().lower() not in _MOVERS_OPEN_STATUSES:
        return True
    if getattr(market, "settled_at", None) is not None:
        return True
    siblings = _movers_loaded_siblings(market)
    if not siblings:
        return False
    if all(_movers_outcome_is_graded(sib) for sib in siblings):
        return True
    return (
        getattr(market, "mutually_exclusive", True) is not False
        and any(getattr(sib, "is_winner", None) is True for sib in siblings)
    )


def _movers_should_exclude_decided(market, *, now: datetime | None = None) -> bool:
    """Apply Decision 535: A + Decision 560: A rules to open movers (#14183).

    - Graded/settled markets never appear on the open movers strip.
    - Single-game markets (``event_id``, ``container_of_event_id``, Kalshi game
      ticker, sport + matchup, or prefixed match/esports name) are NEVER on the
      futures movers list at any time (Decision 560: A).
    - Non-game markets ignore ``resolution_date`` completely: undecided stays on;
      decided stays on iff stored ``created_at`` >= 7 days before ``now``.
    """
    now_utc = _to_utc_datetime(now) or datetime.now(timezone.utc)
    if _movers_market_is_graded(market):
        return True
    if _movers_is_single_game(market):
        return True
    if not _movers_market_is_decided(market):
        return False
    created_utc = _to_utc_datetime(getattr(market, "created_at", None))
    if created_utc is None:
        return True
    return (now_utc - created_utc) < _MOVERS_LONG_RUNNING_DECIDED_MIN_AGE


def _movers_group_key(market) -> str | None:
    """Return normalized ``group_id`` for family dedup (#14183)."""
    if market is None:
        return None
    raw_group = getattr(market, "group_id", None)
    group_key = raw_group.strip().lower() if isinstance(raw_group, str) else ""
    return group_key or None


def _movers_payload(outcomes, hours: int, *, limit: int | None = None) -> dict:
    """Shape the response. The ONLY place this dict is spelled."""
    # #12658 / #14183: a per-write delta only nominates a candidate. Every venue
    # on /api/futures/movers must carry a fresh 24h dated basis before appearing
    # in the public movers list, matching the market detail route.
    now_utc = datetime.now(timezone.utc)
    decided_by_market: dict[int, bool] = {}
    verified_outcomes = []
    for o in outcomes:
        if (
            o.current_probability is None
            or _GARBAGE_OUTCOME_RE.match(o.name or "")
            or _movers_outcome_is_graded(o)
        ):
            continue
        mid = o.market_id
        if mid not in decided_by_market:
            decided_by_market[mid] = _movers_should_exclude_decided(
                getattr(o, "market", None), now=now_utc
            )
        if decided_by_market[mid]:
            continue
        chg = dated_movement_points(
            o.market, o.id, o.current_probability, o.probability_change_24h
        )
        if chg is not None and chg != 0:
            verified_outcomes.append((o, float(chg)))
    # #14183 Call 77 + Call 102 + LIVE 122: order by descending printed delta magnitude
    # (preferring the rising leg on a two-sided tie), then keep at most one row per
    # market and per `group_id` (without collapsing shared coarse canonical keys).
    verified_outcomes.sort(
        key=lambda pair: (round(abs(pair[1]), 6), pair[1] > 0, pair[1]),
        reverse=True,
    )
    seen_markets: set[int] = set()
    seen_groups: set[str] = set()
    deduped_outcomes = []
    for o, chg in verified_outcomes:
        group_key = _movers_group_key(getattr(o, "market", None))
        if o.market_id in seen_markets or (group_key is not None and group_key in seen_groups):
            continue
        seen_markets.add(o.market_id)
        if group_key is not None:
            seen_groups.add(group_key)
        deduped_outcomes.append((o, chg))
    if limit is not None:
        deduped_outcomes = deduped_outcomes[:limit]
    return {
        "movers": [
            {
                "outcome_id": o.id,
                "name": (
                    reader_outcome_name(
                        getattr(o, "external_id", None),
                        o.name,
                        market_threshold_label(o.market) if getattr(o, "market", None) else None,
                        market_name=getattr(getattr(o, "market", None), "name", None),
                    )
                    or o.name
                ),
                "market_id": o.market_id,
                "market_name": o.market.name if o.market else None,
                "current_probability": float(o.current_probability) if o.current_probability is not None else None,
                "probability_change_24h": chg,
                # ANNOTATED — queue 333, C272/B4 zero-read census (#1620).
                # Deliberately present and deliberately unrendered. The standing
                # no-price-format ruling bans odds SOLD AS A FEATURE, not odds NAMED
                # as the thing we refuse to show — so this is a judgment call, not a
                # mechanical strip. It costs one integer and preserves the ability to
                # say "-150 means 60%" at the boundary; stripping it forecloses that
                # framing, and re-deriving it later means re-plumbing a producer
                # through two typed clients. Revisit only WITH the ruling.
                "current_american_odds": o.current_american_odds,
                "rank": o.rank,
                "rank_change_24h": o.rank_change_24h,
            }
            for o, chg in deduped_outcomes
        ],
        # ANNOTATED — queue 333, C272/B4 zero-read census (#1620).
        # Request-echo: the window actually applied, which is not always the window
        # asked for. A caller that cannot see this cannot tell a clamped or normalised
        # response from the one it requested.
        # ⚠️ STRIP-UNSAFE: `timeframeHours` is a NON-OPTIONAL `Int` in shipped iOS
        # (Models/SearchModels.swift:146). Removing it throws on decode for every build
        # already in the wild — a crash, not a cleanup. The App Store does not redeploy
        # atomically with the backend.
        "timeframe_hours": hours,
    }


@router.get("/movers")
async def get_futures_movers(
    hours: int = Query(24, description="Timeframe for movement calculation"),
    limit: int = Query(20, description="Number of movers to return"),
    db: AsyncSession = Depends(get_db),
):
    """
    Get outcomes with biggest probability changes.

    Useful for discovering betting line movement and market sentiment shifts.
    """
    import json as _json
    from app.tasks.redis_state import get_redis_client

    # Clamped BEFORE the cache key so an unbounded `limit` can neither sort the
    # whole outcome table nor mint an unbounded number of Redis keys.
    limit = _clamp_movers_limit(limit)

    redis = None
    try:
        redis = get_redis_client()
        cached = redis.get(movers_cache_key(hours, limit))
        if cached:
            payload = _json.loads(cached)
            # A worker on the previous release can still warm a shared key.
            seen_cached_markets: set[int] = set()
            filtered_rows = []
            for row in payload["movers"]:
                if (
                    row.get("current_probability") is None
                    or row.get("probability_change_24h") in (None, 0)
                ):
                    continue
                mid = row.get("market_id")
                if mid is not None:
                    if mid in seen_cached_markets:
                        continue
                    seen_cached_markets.add(mid)
                filtered_rows.append(row)
            payload["movers"] = filtered_rows
            return payload
    except Exception:
        pass

    # `redis` stays None if the client could not be built, and
    # `build_and_cache_movers` then skips the write rather than raising a
    # NameError into its own bare `except` — which is what the inlined version
    # did, silently, on every Redis outage.
    return await build_and_cache_movers(hours, limit, db, redis)


@router.get("/live/{sport_key}")
async def get_live_futures(
    sport_key: str,
    request: Request,
):
    """
    Fetch live futures odds directly from The Odds API. Requires admin auth.

    Bypasses the database for real-time data. Useful for debugging
    or when you need the absolute latest odds.
    """
    _check_admin_secret(request=request)
    try:
        service = OddsAPIService()
        api_response = await service.get_futures_odds(sport_key)
        markets = service._parse_futures(api_response, sport_key)
        await service.close()

        return {
            "sport_key": sport_key,
            "markets": [
                {
                    "bookmaker": m.bookmaker,
                    "market_name": m.market_name,
                    "outcomes": [
                        {
                            "name": o.name,
                            "american_odds": o.american_odds,
                            "probability": round(o.probability, 4),
                        }
                        for o in sorted(m.outcomes, key=lambda x: x.probability, reverse=True)
                    ],
                }
                for m in markets
            ],
            "bookmaker_count": len(markets),
        }
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Error fetching from Odds API: {type(e).__name__}")


@router.get("/canonical-keys")
async def list_canonical_keys(
    sport: Optional[str] = Query(None, description="Filter by sport category"),
    has_multiple_sources: bool = Query(False, description="Only show keys with 2+ sources"),
    limit: int = Query(50, description="Max results"),
    db: AsyncSession = Depends(get_db),
):
    """
    List distinct canonical market keys across all futures markets.

    Useful for discovering which markets have cross-source coverage.
    """
    query = (
        select(
            FuturesMarket.canonical_market_key,
            func.count(FuturesMarket.id).label("market_count"),
            func.count(func.distinct(FuturesMarket.source)).label("source_count"),
            func.array_agg(func.distinct(FuturesMarket.source)).label("sources"),
        )
        .where(FuturesMarket.canonical_market_key.isnot(None))
        .group_by(FuturesMarket.canonical_market_key)
        .order_by(func.count(func.distinct(FuturesMarket.source)).desc())
    )

    if sport:
        query = query.where(FuturesMarket.llm_sport_category == sport)

    if has_multiple_sources:
        query = query.having(func.count(func.distinct(FuturesMarket.source)) > 1)

    query = query.limit(limit)

    result = await db.execute(query)
    rows = result.all()

    return {
        "keys": [
            {
                "canonical_key": row.canonical_market_key,
                "market_count": row.market_count,
                "source_count": row.source_count,
                "sources": sorted(row.sources) if row.sources else [],
            }
            for row in rows
        ],
        "count": len(rows),
    }


_BROWSE_FRESH_SECONDS = 15.0
_BROWSE_LAST_GOOD_SECONDS = 300.0
_BROWSE_PRICE_SCREEN_TIMEOUT_SECONDS = 2.0


def _browse_sort_mode(sort: Optional[str]) -> str:
    if isinstance(sort, str) and sort.strip().lower() == "soonest":
        return "soonest"
    return "biggest"


def _browse_max_cache_age(payload: dict) -> float:
    """Keep the last good page only while its markets and dated trades are live."""
    deadline = datetime.now(timezone.utc) + timedelta(seconds=_BROWSE_LAST_GOOD_SECONDS)
    for market in payload["items"]:
        if market["resolution_date"]:
            closes = datetime.fromisoformat(market["resolution_date"])
            if closes.tzinfo is None:
                closes = closes.replace(tzinfo=timezone.utc)
            deadline = min(deadline, closes)
        for row in market["top_outcomes"]:
            for source in row.get("source_mark", {}).get("sources", ()):
                if observed_at := source.get("observed_at"):
                    # Browse adds this timestamp only when it shows a dated trade.
                    trade_at = datetime.fromisoformat(observed_at)
                    deadline = min(deadline, trade_at + TRADE_DISPLAY_MAX_AGE)
    return max(0.0, (deadline - datetime.now(timezone.utc)).total_seconds())


@router.get("/browse", name="browse_futures")
async def browse_futures_cached(
    category: Optional[str] = Query(None, description="Filter by llm_sport_category"),
    q: Optional[str] = Query(None, description="Search within market names"),
    sort: Optional[str] = Query(None, description="Sort order: biggest (default) or soonest"),
    limit: int = Query(50, description="Results per page", ge=1, le=200),
    offset: int = Query(0, description="Pagination offset", ge=0),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Paginated category browsing with a last-good page during refresh (#15318)."""
    sort_mode = _browse_sort_mode(sort)
    params = (category or None, q or None, sort_mode, limit, offset)
    # Keep arbitrary search strings out of the retained cache and flight keys.
    page_key = sha256(repr(params).encode()).hexdigest()

    async def refresh() -> dict:
        from app.services.database import async_session_maker

        async with async_session_maker() as refresh_db:
            return await browse_futures(category, q, sort_mode, limit, offset, refresh_db)

    return await _futures_page_cache.serve_cached_or_build(
        key=("browse", page_key),
        fresh=False,
        build=lambda: browse_futures(category, q, sort_mode, limit, offset, db),
        ttl_for=lambda _: _BROWSE_FRESH_SECONDS,
        allow_stale=True,
        refresh_build=refresh,
        max_age_for=_browse_max_cache_age,
    )


async def browse_futures(
    category: Optional[str] = None,
    q: Optional[str] = None,
    sort: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Build one page including the top three outcomes and pagination total."""
    from app.utils.browse_ranking import (
        BROWSE_REORDER_WINDOW,
        browse_intraday_sql_condition,
        reorder_browse_window,
    )

    sort_mode = _browse_sort_mode(sort)

    base_filters = [
        FuturesMarket.status == "open",
        FuturesMarket.event_id.is_(None),
        or_(
            FuturesMarket.resolution_date.is_(None),
            FuturesMarket.resolution_date >= datetime.now(timezone.utc),
        ),
        ~FuturesMarket.name.ilike('% vs %'),
        ~FuturesMarket.name.ilike('% vs. %'),
        _HAS_AN_OPTION,
    ]

    if category:
        # #4047: the panel behind a category tile must contain what the tile
        # counted. The census counts unclassified markets under `other`, so this
        # has to as well, or the tile says 215 and the panel shows 206.
        base_filters.append(_category_condition(category))

    if q:
        base_filters.append(FuturesMarket.name.ilike(f"%{q}%"))

    if sort_mode == "soonest":
        # ONE scan, not two: `count(*) OVER ()` rides the sort scan.
        query = (
            select(FuturesMarket, func.count().over().label("browse_total"))
            .options(selectinload(FuturesMarket.outcomes))
            .where(*base_filters)
            .order_by(FuturesMarket.resolution_date.asc().nulls_last(), FuturesMarket.id.asc())
            .limit(limit)
            .offset(offset)
        )
    else:
        src_where = [
            FuturesMarket.status == "open",
            FuturesMarket.event_id.is_(None),
            FuturesMarket.canonical_market_key.is_not(None),
        ]
        if category:
            src_where.append(_category_condition(category))
        source_counts_subq = (
            select(
                FuturesMarket.canonical_market_key.label("cmk"),
                func.count(func.distinct(FuturesMarket.source)).label("src_cnt"),
            )
            .where(*src_where)
            .group_by(FuturesMarket.canonical_market_key)
            .subquery()
        )
        intraday_demote = case(
            (browse_intraday_sql_condition(FuturesMarket.name), 1),
            else_=0,
        )

        def _vol_at_least(threshold: int):
            return or_(
                FuturesMarket.volume >= threshold,
                FuturesMarket.volume_24h >= threshold,
                FuturesMarket.liquidity >= threshold,
            )

        vol_band = case(
            (_vol_at_least(10_000_000), 7.0),
            (_vol_at_least(1_000_000), 6.0),
            (_vol_at_least(100_000), 5.0),
            (_vol_at_least(10_000), 4.0),
            (_vol_at_least(1_000), 3.0),
            (_vol_at_least(100), 2.0),
            (_vol_at_least(1), 1.0),
            else_=0.0,
        )
        vol24 = func.coalesce(FuturesMarket.volume_24h, 0)
        vol24_band = case(
            (vol24 >= 100_000, 1.5),
            (vol24 >= 10_000, 1.0),
            (vol24 >= 1_000, 0.5),
            else_=0.0,
        )
        biggest_score = (
            vol_band
            + vol24_band
            + (func.coalesce(source_counts_subq.c.src_cnt, 1) - 1) * 1.5
            + case(
                (FuturesMarket.market_tier == 1, 1.0),
                (FuturesMarket.market_tier == 2, 0.5),
                else_=0.0,
            )
        )
        # For offsets overlapping the bounded reorder prefix [0, BROWSE_REORDER_WINDOW),
        # read from offset 0 through max(BROWSE_REORDER_WINDOW, offset + limit),
        # apply the full permutation once on that prefix, and slice [offset : offset + limit].
        # Past BROWSE_REORDER_WINDOW every page continues from the identical SQL order,
        # so every market appears exactly once across all pages without duplicates or gaps.
        if offset < BROWSE_REORDER_WINDOW:
            fetch_limit = max(BROWSE_REORDER_WINDOW, offset + limit)
            fetch_offset = 0
        else:
            fetch_limit = limit
            fetch_offset = offset
        volume = func.coalesce(FuturesMarket.volume, 0)
        liquidity = func.coalesce(FuturesMarket.liquidity, 0)
        # Count and sort narrow rows first. Selecting FuturesMarket here would
        # carry every eligible market's full row through the window, before LIMIT.
        ranked_page = (
            select(
                FuturesMarket.id.label("market_id"),
                func.count().over().label("browse_total"),
                intraday_demote.label("intraday_rank"),
                biggest_score.label("size_score"),
                vol24.label("volume_24h"),
                volume.label("volume"),
                liquidity.label("liquidity"),
            )
            .outerjoin(
                source_counts_subq,
                FuturesMarket.canonical_market_key == source_counts_subq.c.cmk,
            )
            .where(*base_filters)
            .order_by(
                intraday_demote.asc(),
                biggest_score.desc(),
                vol24.desc(),
                volume.desc(),
                liquidity.desc(),
                FuturesMarket.id.asc(),
            )
            .limit(fetch_limit)
            .offset(fetch_offset)
            .subquery("ranked_browse_page")
        )
        # The limited page has its membership already. Restore its order after
        # joining the full rows that the price screen and serializer need.
        query = (
            select(FuturesMarket, ranked_page.c.browse_total)
            .join(ranked_page, FuturesMarket.id == ranked_page.c.market_id)
            .options(selectinload(FuturesMarket.outcomes))
            .order_by(
                ranked_page.c.intraday_rank.asc(),
                ranked_page.c.size_score.desc(),
                ranked_page.c.volume_24h.desc(),
                ranked_page.c.volume.desc(),
                ranked_page.c.liquidity.desc(),
                ranked_page.c.market_id.asc(),
            )
        )
    # `list()` and not a bare Result: an empty page must be falsy here, and it
    # is the empty page that decides whether the fallback below runs.
    rows = list((await db.execute(query)).unique().all())
    markets = [row[0] for row in rows]
    if sort_mode == "biggest" and offset < BROWSE_REORDER_WINDOW and markets:
        reordered_head = reorder_browse_window(
            markets[:BROWSE_REORDER_WINDOW], cap=2, head_size=10
        )
        ordered = reordered_head + markets[BROWSE_REORDER_WINDOW:]
        markets = ordered[offset : offset + limit]

    if rows:
        total = int(rows[0][1])
    elif offset:
        # No rows AND a non-zero offset: the window function never ran, so it
        # cannot tell us the size of the population. That is the one case the
        # single scan does not answer, so pay for the COUNT here — off the hot
        # path, because `has_more` stops the UI from ever asking for a page
        # past the end. Reporting 0 instead would tell a reader who hand-typed
        # an offset that the category is empty.
        count_query = select(func.count(FuturesMarket.id)).where(*base_filters)
        total = (await db.execute(count_query)).scalar() or 0
    else:
        # Offset 0 and no rows: the population really is empty. No query needed.
        total = 0

    # UX-P165: browse was the FOURTH divergent copy of the display rules — the one
    # #993's docstring warns about. It filtered only the legacy `player AB` regex
    # and then sorted RAW, so an unrankable row could hold position 0. That matters
    # more here than anywhere else: `CompactMarketCard` renders `top_outcomes[0]`
    # and NOTHING else, so the artifact is not a wasted row inside a list — it is
    # the market's entire one-line description on the /search category browser.
    #
    # Measured on the deployed build 2026-08-29 over ALL 21,441 browse markets
    # (100% sweep, not a sample): 686 cards led with an unrankable outcome — 181 a
    # dominant field row ("FedEx Cup Playoffs: Winner -> Other 100%") and 505 an
    # anonymized reserved slot ("Massachusetts Governor Republican Primary Winner
    # -> Candidate Z 100%"). A further 9 led with a sub-threshold field outcome
    # ("Fed decisions (Jun-Sep) -> Other 51%", a 9-way market). 695 total, 3.24%.
    #
    # Same three primitives, same order, as `_format_market_detail` (UX-P164) so
    # the click-through from a browse card to the market page cannot disagree with
    # the card that produced it.
    #
    # ONE deliberate difference from detail, and it is a scope decision, not an
    # omission: `normalize_display_probs` is NOT applied. Browse has no
    # mutual-exclusivity-safe basis to normalize on at the top-3 slice, and the
    # #199/#1200/#1201 guards exist precisely because squeezing the wrong family
    # (golf make-cut, threshold ladders, independent binaries) is worse than
    # leaving raw prices alone. Browse serves raw prices today and still does;
    # 386 markets whose whole field is visible in the top 3 sum >1.02 and are left
    # exactly as they were. Measured and parked, not silently changed.
    #
    # Because nothing is normalized here, the raw probability IS the rendered
    # number — so `_FIELD_DOMINANT_MIN`'s documented rule ("judge the number
    # RENDERED") is satisfied by judging the raw price. That is the placement
    # answer for this, the fourth caller: feed drops BEFORE its scale, detail and
    # search drop AFTER normalization, and browse has no basis step to sit either
    # side of.
    from app.utils.duplicate_condition_outcomes import drop_duplicate_legs
    from app.utils.futures_liveness import leg_is_graded
    from app.utils.futures_source_mark import mark_futures_card_rows
    from app.utils.market_label_normalization import rewrite_playoff_round_shorthand
    from app.utils.outcome_display import (
        drop_dominant_field_outcomes,
        drop_incoherent_ladder_outcomes,
        drop_incoherent_near_certain,
        drop_unbacked_legs,
        is_placeholder_outcome_name,
        leader_pick_order,
        normalize_display_probs,
        prefer_in_doubt_leader,
    )

    # Use the same price verdicts as detail, with a single batch for the page.
    price_screens = {}
    if markets:
        try:
            async with asyncio.timeout(_BROWSE_PRICE_SCREEN_TIMEOUT_SECONDS):
                price_screens = await withheld_price_outcome_ids_for_markets(db, markets)
        except TimeoutError as exc:
            raise HTTPException(504, "Futures price screening timed out") from exc
    trade_refreshes = {
        market_id: screen.refresh
        for market_id, screen in price_screens.items()
        if isinstance(screen, futures_price_screen.MarketPriceScreen) and screen.refresh
    }
    if trade_refreshes:
        request_served_trade_refreshes(trade_refreshes)

    items = []
    for market in markets:
        # Q480: one condition, one outcome — drop a `_yes`/`_no` leg that duplicates
        # a bare rung this same market already holds. See the module docstring; the
        # legs carry the sub-market's price, so a 64.5% "No" outranks every real
        # answer and becomes the browse card's subtitle. FIRST, so the placeholder
        # filter's `or list(market.outcomes)` fallback can never resurrect one.
        deduped = drop_duplicate_legs(market.outcomes, lambda o: o.external_id)
        # #6524: a leg with no venue id is not a quote. Browse needs this MORE than
        # the other two surfaces, not less: market 3821229 (*GPT-5.5 released by…?*)
        # carries its unbacked leg at **rank 1**, so the frozen `April 8 1.0` is
        # exactly what a browse card prints as its subtitle. BEFORE the sort and the
        # `[:3]` slice for the reason the sibling's docstring gives.
        deduped = drop_unbacked_legs(
            deduped,
            lambda o: o.external_id,
            market_is_open=getattr(market, "status", None) == "open",
            is_winner_of=lambda o: bool(o.is_winner),
        )
        # NEVER EMPTIES, matching `display_rank_order`/`drop_dominant_field_outcomes`:
        # a market whose every outcome is a placeholder keeps its rows rather than
        # rendering a card with no subtitle at all.
        real_outcomes = [
            o for o in deduped
            if not is_placeholder_outcome_name(o.name)
        ] or list(deduped)
        # #6993, THE THIRD AND WORST SITE OF THE SAME BYPASS. `/api/futures/109485`
        # served `24,800 or below 1.0` as `top_outcomes[0]` here while
        # `/api/futures/109485` (detail) served `probability: null` for that exact
        # outcome id in the same minute. `CompactMarketCard` renders
        # `top_outcomes[0]` AND NOTHING ELSE — the comment at the top of this block
        # says so — so on this route the refused number was not one row in a table
        # and not one rung in a ladder: it was the market's entire one-line
        # description on the /search category browser, printed as 100%.
        #
        withheld = price_screens.get(market.id)
        if withheld is None:
            # An omitted screen means this board could not be checked.
            withheld = {o.id for o in market.outcomes}
        trades = dated_trade_points(withheld)
        # Sort on the SERVED value, matching `get_group`. Ordering by the raw
        # column is what put a withheld stored 1.0 at rank 1 in the first place,
        # and rank 1 is the only rank this payload's consumer renders.
        sorted_outcomes = sorted(
            real_outcomes,
            key=lambda o: served_outcome_probability(o.id, o.current_probability, withheld) or 0,
            reverse=True,
        )
        # #4253: same drop as detail and search, and browse needs it for the same
        # reason it needs the one below — this list is about to be sliced to 3, and
        # frozen 1.0s sort to the very top. Browse has no normalization step at all
        # (see the placement note at the top of this block), so the raw price IS the
        # rendered price here and there is no ordering question to settle.
        #
        # Applied to the ORM rows rather than the dicts below because the browse
        # payload does not carry `is_winner`, and the crowned-leg exemption is not
        # optional — without it this deletes the result from a settled market.
        # #6081 CHANGED THE NINE SERVED SITES IN THIS FILE AND DELIBERATELY NOT
        # THIS ONE. Every other `float(...) if o.current_probability else None`
        # built a value a client renders, where a falsy 0 became a false "no
        # price". This one is an INPUT TO A PREDICATE: what
        # `drop_incoherent_near_certain` sees decides which rows it deletes, and
        # the comment four lines up says what is at stake when it deletes the
        # wrong one. Feeding it 0.0 where it has always seen None is a behaviour
        # change to the dropper, not a serialization fix, and it needs its own
        # argument and its own guard. Left as-is on purpose, not missed.
        sorted_outcomes = drop_incoherent_near_certain(
            sorted_outcomes,
            lambda o: float(o.current_probability) if o.current_probability else None,
            mutually_exclusive=getattr(market, "mutually_exclusive", True),
            market_is_open=getattr(market, "status", None) == "open",
            is_winner_of=lambda o: bool(o.is_winner),
        )
        # `drop_incoherent_near_certain` above is deliberately NOT told about the
        # withhold: its docstring states that judging the RAW price is the whole
        # point of it (the frozen 1.0s are why the rendered number is wrong), so
        # feeding it a refused-to-None leg would blind it to exactly the shape it
        # exists to find. The refusal applies from here down, where the number is
        # serialized — which is also where `_FIELD_DOMINANT_MIN`'s documented
        # "judge the number RENDERED" rule needs it, since the raw price is no
        # longer the rendered number once a leg is withheld.
        display_outcomes = []
        graded_by_id = {
            o.id: leg_is_graded(
                getattr(o, "is_winner", None),
                getattr(o, "resolution_source", None),
            )
            for o in sorted_outcomes
        }
        _browse_threshold_label = market_threshold_label(market)
        _browse_market_name = getattr(market, "name", None)
        for o in sorted_outcomes:
            od = {
                "id": o.id,
                "name": (
                    reader_outcome_name(
                        getattr(o, "external_id", None),
                        o.name,
                        _browse_threshold_label,
                        market_name=_browse_market_name,
                    )
                    or o.name
                ),
                "probability": float(o.current_probability) if o.current_probability is not None else None,
                # #10248 D5 — `reader_change_24h`.
                "movement": (
                    float(chg)
                    if (chg := reader_change_24h(
                        market, o.id, o.current_probability, o.probability_change_24h
                    ))
                    else None
                ),
            }
            if o.id in trades or o.id in withheld:
                # Keyed on presence, as the detail and group arms are. `movement`
                # is in `WITHHELD_PRICE_FIELDS` because it is this payload's
                # spelling of `probability_change_24h` — a delta measured from the
                # number being refused.
                for field in WITHHELD_PRICE_FIELDS:
                    if field in od:
                        od[field] = None
                probability = served_outcome_probability(o.id, o.current_probability, withheld)
                od["probability"] = float(probability) if probability is not None else None
            display_outcomes.append(od)
        # Drop BEFORE the `[:3]` slice, then leader-pick: demotion alone only keeps
        # a row out of a top-N slot while the list is LONGER than N (UX-P163), and
        # the mean browse market has 6.3 outcomes.
        if getattr(market, "status", None) == "open":
            display_outcomes = drop_incoherent_ladder_outcomes(
                display_outcomes,
                lambda o: o.get("name"),
                lambda o: o.get("probability"),
                getattr(market, "name", "") or "",
            )
        display_outcomes = drop_dominant_field_outcomes(
            display_outcomes, lambda o: o.get("name"), lambda o: o.get("probability")
        )
        comparisons = normalized_field_comparisons(
            market,
            display_outcomes,
            field_complete=not withheld,
        )
        scaled = normalize_display_probs(
            display_outcomes,
            mutually_exclusive=getattr(market, "mutually_exclusive", False),
            field_complete=not withheld,
            question=market.name,
        )
        if comparisons is not None:
            for o in display_outcomes:
                o["movement"] = comparisons[o["id"]]["probability_change_24h"]
        elif scaled:
            for o in display_outcomes:
                o["movement"] = None
        leader_pick_order(display_outcomes)
        display_outcomes = prefer_in_doubt_leader(
            display_outcomes,
            market_is_open=getattr(market, "status", None) == "open",
            mutually_exclusive=bool(getattr(market, "mutually_exclusive", False)),
            is_graded_of=lambda o: graded_by_id.get(o["id"], False),
        )
        top3 = display_outcomes[:3]
        mark_futures_card_rows(project_dated_trade_market(market, withheld), top3)
        items.append({
            "id": market.id,
            "name": rewrite_playoff_round_shorthand(futures_reader_name(market)),
            "llm_sport_category": correct_rate_decision_category(
                market.name, market.llm_sport_category
            ),
            "source": market.source,
            "resolution_date": market.resolution_date.isoformat() if market.resolution_date else None,
            "top_outcomes": top3,
            "outcome_count": len(real_outcomes),
        })

    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": (offset + limit) < total,
    }


@router.get("/categories")
async def list_futures_categories(
    db: AsyncSession = Depends(get_db),
):
    """
    Category counts for the Search tab category grid.

    Returns `{categories: [{key, count}], total}` plus the cache envelope.

    🔴 THE DOCSTRING THAT USED TO BE HERE SAID "Lightweight ... Single GROUP BY
    query" AND IT WAS MEASURED AT 1,586 ms, EVERY TIME, FOR EVERY VISITOR.
    Single-statement is true; lightweight was a claim about a shape, not about a
    cost. The statement reads 39,014 shared blocks — the two negated `ILIKE`s
    are unindexable — and sorts 21,439 rows to group into 42. This tier had no
    cache at all, so the grid on `/search` cost that scan on every single load.

    The serve ladder is now: shared slot → its 24 h mirror (age-bounded, with one
    rebuild behind it) → build. Policy, and the numbers behind it, live in
    `app/utils/futures_categories_cache.py`.
    """
    from app.utils import futures_categories_cache as fcc
    from app.utils.event_concept_cache import serve_stale_and_refresh

    body, state = fcc.read()
    if state == "live" and body is not None:
        return body
    if state == "stale_ok" and body is not None:
        # Exactly one rebuild behind the mirror, fleet-wide: the lock is in Redis,
        # not in a process-global set, so `WEB_CONCURRENCY=2` x N dynos still
        # produces one build for one expiry.
        if serve_stale_and_refresh(fcc.keys(), _rebuild_futures_categories):
            return body
        # No running loop to refresh behind us — fall through and build, rather
        # than serve stale with nothing coming to replace it.

    return _publish_futures_categories(await _build_futures_categories(db))


#: 🔴 #4047. THE KEY AN UNCLASSIFIED MARKET IS SHOWN UNDER — and the point is that
#: it is ONE key, decided in ONE place, used by the census AND by every endpoint
#: that takes a `category` from it.
#:
#: Production served `[('other', 206), ('other', 9)]` on 2026-09-08: two tiles in
#: the `/search` grid, both reading "Other", with different counts. The census
#: grouped by `llm_sport_category` and then wrote `row.llm_sport_category or
#: "other"` — so `'other'` (we classified it as other) and `NULL` (we never
#: classified it) arrived as separate groups wearing one name, because the
#: rename happened AFTER the GROUP BY.
#:
#: It cost a reader more than a repeated tile. `CategoryBrowser` keys its grid on
#: `cat.key` and tracks expansion as `expandedCategory === cat.key`, so tapping
#: either tile highlighted BOTH and opened the same panel — and that panel asks
#: `/browse?category=other`, which matched `llm_sport_category == 'other'` and
#: therefore could never show the 9 rows behind the second tile.
_UNCLASSIFIED_CATEGORY = "other"


#: #13916: a market with no option rows is not offered. The census asks it too,
#: so a tile still counts what its `/browse` panel holds (#4047). Existence only:
#: `/faceted`'s `_HAS_ANY_OUTCOME_ROW` also reads names, and that residue is empty.
_HAS_AN_OPTION = exists().where(FuturesOutcome.market_id == FuturesMarket.id)


def _category_condition(category: str):
    """The filter for a category key the census can emit. #4047.

    ⚠️ WIDENED FOR EXACTLY ONE KEY, AND SPELLED AS A BRANCH RATHER THAN AS
    `coalesce(llm_sport_category, 'other') == category`. The uniform spelling is
    tidier and would put a function call on the left of every comparison — an
    unindexable expression on a route whose own comment records that the
    uncategorised call already reads 38,990 shared blocks (~305 MB). Every key
    but this one keeps its plain, sargable equality; only `other` pays for the
    OR, and only `other` needs it.
    """
    if category == _UNCLASSIFIED_CATEGORY:
        return or_(
            FuturesMarket.llm_sport_category == category,
            FuturesMarket.llm_sport_category.is_(None),
        )
    return FuturesMarket.llm_sport_category == category


async def _build_futures_categories(db: AsyncSession) -> dict:
    """Build the census from scratch. The pre-LAT-P122 route body, unchanged."""
    now = datetime.now(timezone.utc)

    # #4047: the fallback belongs in the GROUP BY, not in the serialiser. Grouped
    # on the raw column, `NULL` and `'other'` are two rows that the `or "other"`
    # below then gave one name to.
    category_key = func.coalesce(
        FuturesMarket.llm_sport_category, _UNCLASSIFIED_CATEGORY
    ).label("category_key")

    query = (
        select(
            category_key,
            func.count(FuturesMarket.id).label("count"),
        )
        .where(
            FuturesMarket.status == "open",
            FuturesMarket.event_id.is_(None),
            or_(
                FuturesMarket.resolution_date.is_(None),
                FuturesMarket.resolution_date >= now,
            ),
            ~FuturesMarket.name.ilike('% vs %'),
            ~FuturesMarket.name.ilike('% vs. %'),
            _HAS_AN_OPTION,
        )
        .group_by(category_key)
        .order_by(func.count(FuturesMarket.id).desc())
    )

    result = await db.execute(query)
    rows = result.all()

    categories = [
        {
            "key": row.category_key,
            "count": row.count,
        }
        for row in rows
    ]

    return {
        "categories": categories,
        "total": sum(r["count"] for r in categories),
    }


def _publish_futures_categories(response: dict) -> dict:
    """Stamp a fresh build, publish it, and return what the reader gets.

    Returns the ENVELOPED body — the same dict the next reader will get out of
    Redis plus one `availability`, so a build and a hit are the same bytes.
    """
    from app.utils import futures_categories_cache as fcc

    enveloped = fcc.stamp(response)
    fcc.write(enveloped)
    return fcc.with_availability(enveloped, fcc.AVAILABILITY_LIVE)


async def _rebuild_futures_categories() -> None:
    """Rebuild the census behind a stale serve.

    Opens its OWN session: the request's `AsyncSession` is not ours to hold past
    the response, and that is why `serve_stale_and_refresh` takes a zero-arg
    coroutine FUNCTION rather than a coroutine.
    """
    from app.services.database import async_session_maker

    async with async_session_maker() as session:
        _publish_futures_categories(await _build_futures_categories(session))


#: A market that holds at least one `futures_outcomes` row (#6354).
#:
#: `/faceted` is the iPhone Browse tab's list — `FuturesListViewModel.load()` opens on
#: `?page=1&per_page=20&sort=soonest` — and it had no outcome gate, so a row we ingested
#: but never filled arrived as a name, a category chip and no number. Measured on
#: production 2026-09-15, the app's own query, three sorts x five screens:
#:
#:     soonest (THE DEFAULT)   44 / 100 answer-less   (page 1 alone: 12 of 20)
#:     newest                  10 / 100
#:     trending                 0 / 100
#:
#: 🔴 THE DEFAULT SORT IS THE ONLY ONE THAT SURFACES THEM, and `trending` is clean by
#: accident rather than by design: it orders on `max(abs(probability_change_24h))
#: … nulls_last()`, and a market with no outcome rows has no movement, so that sort
#: fences them out on its way past. `soonest` orders on `resolution_date asc`, which
#: carries no such property, and the soonest-resolving rows are exactly the churn that
#: never got outcomes. So the LIST is worse than the CORPUS — 25% of the scope is
#: answer-less, 44% of the first five screens is — and anyone re-measuring this on
#: `trending` will read a clean 0% and conclude there is nothing here.
#:
#: 🔴 IT ASKS FOR A *DRAWABLE* ROW, NOT MERELY A ROW. The formatter below counts outcomes
#: AFTER `_GARBAGE_OUTCOME_RE`, so a gate on bare row existence would let a market whose
#: every row is named `player AB` through and it would still serve `outcome_count: 0` —
#: the same blank card by a different road. Measured on this population, same filter, same
#: day, that residue is currently EMPTY:
#:
#:     in scope                                     24,888
#:     no outcome rows at all                        6,259  (841 of them tier 1-2)
#:     rows present but every one garbage-named          0
#:
#: An empty set is a reason to keep a gate honest, not a reason to leave a hole in it: the
#: predicate mirrors the formatter so the two agree BY CONSTRUCTION, and the contract a
#: guard asserts is the true one — every row this route serves has `outcome_count > 0`.
#:
#: The mirror is behavioural, not textual, and a real-Postgres test grades it by running
#: both engines over the same names. Two places they would otherwise diverge:
#:
#:   * `re.match` anchors only at the start, so `_GARBAGE_OUTCOME_RE`'s own trailing `$`
#:     is what makes it a full match; POSIX `~*` is unanchored and needs both anchors
#:     written out.
#:   * **A NULL name is a REAL outcome to the formatter** (`o.name or ""` makes it `""`,
#:     which the regex does not match) and would be a NULL — hence not-true, hence
#:     EXCLUDED — to a bare `!~*`. Hence the `IS NULL` arm.
#:
#:     🔴 It is DEFENCE, not a live path, and the first version of this comment said
#:     otherwise. `futures_outcomes.name` is `NOT NULL` — in the model and on production,
#:     where `information_schema` reads `is_nullable = NO` and there are 0 NULL names in
#:     ~1.1M rows — so no reachable row exercises this arm today. It stays because it
#:     costs nothing, fails safe, and is what the predicate would need the day the column
#:     becomes nullable; `test_the_is_null_arm_is_defence_and_the_schema_says_so` asserts
#:     that day has not come and fails loudly when it does.
#:
#:   * **`$` IS NOT `$`.** Python's `$` matches at the end of the string OR immediately
#:     before a single trailing newline; POSIX `$` matches only at the end. So
#:     `"player AB\n"` is GARBAGE to the formatter (`outcome_count: 0`) and NOT garbage
#:     to a bare `…{1,3}$` gate — the market passes the gate and still serves a blank
#:     row, which is precisely the defect this predicate exists to remove, reintroduced
#:     by the gate meant to close it. The trailing `\n?` is what mirrors Python's `$`; it
#:     must not become a whitespace class, which would swallow a trailing space that
#:     Python's `$` rejects and start hiding real rows.
#:
#:   * **`\s` IS NOT `[[:space:]]`, AND WHETHER IT IS DEPENDS ON THE SERVER.** Python's
#:     `\s` on a `str` is Unicode and fixed: 29 characters, exactly `str.isspace()`.
#:     `[[:space:]]` is the server's, and it is decided by the database's ctype — so the
#:     two agree on one machine and disagree on the next, which is the worst shape a
#:     predicate can have. MEASURED, both engines, same names: on PostgreSQL 14 at
#:     `en_US.UTF-8` the old `[[:space:]]` form diverged on `\x85` (NEL) and `\x1c` (file
#:     separator); on CI's server it diverged on `\xa0` (NBSP) as well. Each divergence is
#:     the same defect as the newline one — garbage to the formatter, answerable to the
#:     gate, blank row served.
#:
#:     So the class is no longer asked of the server. It is WRITTEN OUT from Python's own
#:     set below, which makes the two engines agree BY CONSTRUCTION rather than by a
#:     measurement that was only ever true of the machine it was taken on. It also closes
#:     the mirror-image hole nobody had looked for: a locale whose `[[:space:]]` is WIDER
#:     than `\s` would make the gate stricter than the formatter and start hiding rows
#:     that do have a visible outcome.
#:
#: It goes in `conditions` — the list shared by the count query, the data query and the
#: facet counts — deliberately, and NOT as a filter over `formatted`. Filtering after the
#: `LIMIT` would hand the app short pages, a `total` that disagrees with what it can
#: actually scroll to, and facet chips that promise more than the list holds.

#: Every character Python's `\s` matches on a `str`, written out so the SQL mirror does
#: not have to ask the server what whitespace is. Hardcoded rather than derived, because
#: deriving it means scanning 1.1M code points at import; `test_the_written_out_space_
#: class_is_exactly_pythons` does that scan instead and fails if a Python upgrade ever
#: adds one. Ordered by code point. No character here is `]`, `^`, `-` or `\`, so every
#: one is literal inside the bracket expression and none needs escaping.
_PYTHON_SPACE_CHARS = (
    "\t\n\v\f\r"  # HT LF VT FF CR
    "\x1c\x1d\x1e\x1f"  # the four ASCII separators — NOT in POSIX `[[:space:]]`
    " "  # SPACE
    "\x85"  # NEL — diverged on PostgreSQL 14 / en_US.UTF-8
    "\xa0"  # NBSP — diverged on CI's server
    " "  # OGHAM SPACE MARK
    "           "  # EN QUAD…HAIR
    "  "  # LINE / PARAGRAPH SEPARATOR
    "  "  # NARROW NBSP, MEDIUM MATHEMATICAL SPACE
    "　"  # IDEOGRAPHIC SPACE
)

_GARBAGE_OUTCOME_SQL = "^player[" + _PYTHON_SPACE_CHARS + "]+[A-Za-z]{1,3}\\n?$"

_HAS_ANY_OUTCOME_ROW = exists().where(
    and_(
        FuturesOutcome.market_id == FuturesMarket.id,
        or_(
            FuturesOutcome.name.is_(None),
            ~FuturesOutcome.name.op("~*")(_GARBAGE_OUTCOME_SQL),
        ),
    )
)


@router.get("/faceted")
async def faceted_futures_search(
    tags: Optional[str] = Query(None, description="JSON array of tags"),
    sport: Optional[str] = Query(None, description="Sport tag value (e.g., basketball)"),
    category: Optional[str] = Query(None, description="llm_sport_category filter"),
    stakes: Optional[str] = Query(None, description="Stakes tag value"),
    narrative: Optional[str] = Query(None, description="Narrative tag value"),
    audience: Optional[str] = Query(None, description="Audience tag value"),
    q: Optional[str] = Query(None, description="Search within market names"),
    sort: Optional[str] = Query(None, description="Sort order: soonest (default), newest, trending"),
    page: int = Query(1, ge=1, description="Page number"),
    per_page: int = Query(25, ge=1, le=100, description="Results per page"),
    db: AsyncSession = Depends(get_db),
):
    """Faceted search over futures markets using GIN-indexed taxonomy tags."""
    import json as _json
    from sqlalchemy import literal_column, text as sql_text
    from app.utils.event_taxonomy import validate_tag
    from app.utils.futures_source_mark import mark_futures_card_rows

    # Build tag filter from both sources
    tag_filter: list[str] = []
    if tags:
        try:
            parsed = _json.loads(tags)
            if isinstance(parsed, list):
                tag_filter.extend(str(t) for t in parsed)
        except (ValueError, TypeError):
            pass

    convenience = {"sport": sport, "stakes": stakes, "narrative": narrative, "audience": audience}
    for ns, val in convenience.items():
        if val:
            tag_filter.append(f"{ns}:{val}")

    # Base conditions — open, non-game-level, unresolved, ANSWERABLE
    now = datetime.now(timezone.utc)
    conditions = [
        FuturesMarket.status == "open",
        FuturesMarket.event_id.is_(None),
        or_(
            FuturesMarket.resolution_date.is_(None),
            FuturesMarket.resolution_date >= now,
        ),
        _HAS_ANY_OUTCOME_ROW,
    ]

    if category:
        # #4047, same reason as `/browse`: this endpoint takes the same category
        # keys the census emits, so it inherits the same definition of `other`.
        conditions.append(_category_condition(category))

    if q:
        conditions.append(FuturesMarket.name.ilike(f"%{q}%"))

    # GIN containment filter
    valid_tags: list[str] = []
    if tag_filter:
        valid_tags = [t for t in tag_filter if validate_tag(t)]
        if valid_tags:
            escaped = _json.dumps(valid_tags).replace("'", "''")
            conditions.append(
                FuturesMarket.market_tags.op("@>")(
                    literal_column(f"'{escaped}'::jsonb")
                )
            )

    # Count
    count_q = select(func.count(FuturesMarket.id)).where(*conditions)
    total_count = (await db.execute(count_q)).scalar() or 0

    # Data
    offset_val = (page - 1) * per_page

    # Sort order
    if sort == "trending":
        # Order by max absolute 24h movement across outcomes (desc)
        trending_sub = (
            select(
                FuturesOutcome.market_id,
                func.max(func.abs(FuturesOutcome.probability_change_24h)).label("max_move"),
            )
            .group_by(FuturesOutcome.market_id)
            .subquery()
        )
        data_q = (
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .outerjoin(trending_sub, FuturesMarket.id == trending_sub.c.market_id)
            .where(*conditions)
            # Same total-order rule as `/browse` — see that comment. This sort
            # needs it MOST: `max_move` is NULL for every market with no 24h
            # movement, so `nulls_last()` parks a very large block at the tail
            # in arbitrary order. Measured on production 2026-09-18, golf at
            # `per_page=20`: 88 slots, 78 distinct markets.
            .order_by(trending_sub.c.max_move.desc().nulls_last(), FuturesMarket.id.asc())
            .offset(offset_val)
            .limit(per_page)
        )
    elif sort == "newest":
        data_q = (
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(*conditions)
            # Total order, as above. NOTE the honest bound: this fixes the TIE
            # half only. `updated_at` is rewritten by price polling, so a row
            # whose timestamp genuinely changes between two page fetches can
            # still move across a boundary — that is inherent to offset paging
            # over a mutating sort key and is NOT claimed fixed here.
            .order_by(FuturesMarket.updated_at.desc().nulls_last(), FuturesMarket.id.asc())
            .offset(offset_val)
            .limit(per_page)
        )
    else:
        # Default: soonest resolution date
        data_q = (
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(*conditions)
            # Total order, as above: this is the DEFAULT sort, so it is the one
            # the native futures browser pages on. Measured on production
            # 2026-09-18, golf at `per_page=20`: 88 slots, 79 distinct.
            .order_by(FuturesMarket.resolution_date.asc().nulls_last(), FuturesMarket.id.asc())
            .offset(offset_val)
            .limit(per_page)
        )
    markets = (await db.execute(data_q)).scalars().unique().all()

    formatted = []
    for market in markets:
        real_outcomes = [
            o for o in market.outcomes
            if not _GARBAGE_OUTCOME_RE.match(o.name or "")
        ]
        # #6993, the same bypass as `/browse` above and the reason this arm is not
        # a lesser copy of it: `/api/futures/faceted` is what the iOS client reads
        # (`APIClient.swift`), so the refused price reaches a surface the web fix
        # does not cover. Verified on production 2026-09-18 — market `109485`
        # served outcome `1597367` at `1.0` here and `null` on its own detail
        # route. Slicing `[:3]` after the sort means the sort key has to know about
        # the withhold or a refused leg takes a slot it then renders empty.
        withheld = await _trade_supported_market_prices(db, market)
        trades = dated_trade_points(withheld)
        sorted_outcomes = sorted(
            real_outcomes,
            key=lambda o: served_outcome_probability(o.id, o.current_probability, withheld) or 0,
            reverse=True,
        )
        top3 = []
        _hl_threshold_label = market_threshold_label(market)
        _hl_market_name = getattr(market, "name", None)
        for o in sorted_outcomes[:3]:
            od = {
                "id": o.id,
                "name": (
                    reader_outcome_name(
                        getattr(o, "external_id", None),
                        o.name,
                        _hl_threshold_label,
                        market_name=_hl_market_name,
                    )
                    or o.name
                ),
                "probability": float(o.current_probability) if o.current_probability is not None else None,
                # #10248 D5 — `reader_change_24h`.
                "movement": (
                    float(chg)
                    if (chg := reader_change_24h(
                        market, o.id, o.current_probability, o.probability_change_24h
                    ))
                    else None
                ),
            }
            if o.id in trades or o.id in withheld:
                for field in WITHHELD_PRICE_FIELDS:
                    if field in od:
                        od[field] = None
                probability = served_outcome_probability(o.id, o.current_probability, withheld)
                od["probability"] = float(probability) if probability is not None else None
            top3.append(od)
        mark_futures_card_rows(project_dated_trade_market(market, withheld), top3)
        formatted.append({
            "id": market.id,
            "name": futures_reader_name(market),
            "llm_sport_category": correct_rate_decision_category(
                market.name, market.llm_sport_category
            ),
            "source": market.source,
            "resolution_date": market.resolution_date.isoformat() if market.resolution_date else None,
            # STRIPPED — SCHEDULED, not yet executed. Queue 333, C272/B4 census (#1620).
            # Unlike the annotated fields in this file, no retention argument survived:
            # it is a stored taxonomy column surfaced on browse rows, declared by both
            # typed clients, read by neither, for five months (introduced 2026-03-01,
            # `39a70392`). It is not diagnostic, not a request-echo, and not half of a
            # rendered pair.
            # Old-build check RECORDED (Item 0's rule — not a grep of the current tree):
            # iOS `marketTags` is `[String]?` — OPTIONAL — so removal is decode-safe for
            # builds already shipped; no crash, the key simply stops arriving.
            # NOT stripped here because a strip is Red: it spans this producer, the web
            # types, the native model, and it moves the typecheck baseline, which the CI
            # ratchet fails on in BOTH directions (gotcha #10). Scheduled deliberately
            # rather than taken opportunistically.
            "market_tags": market.market_tags or [],
            "top_outcomes": top3,
            "outcome_count": len(real_outcomes),
            "image_url": filter_refused_image_url(market.image_url),
            "hook_description": market.hook_description,
        })

    # Facet counts
    # #6354: the same answerability gate as `conditions` above, in SQL because this half
    # is raw. A facet chip is a PROMISE ABOUT THE LIST — tapping "Tennis (812)" must not
    # land on 400 rows — so the counter and the thing it counts share one definition. The
    # two are written separately (ORM there, text here) and drift silently if only one
    # moves, which is why a guard test asserts a tag's facet count equals the `total` of
    # the request filtered to that tag.
    facet_sql = """
        SELECT split_part(tag, ':', 1) AS ns, tag, COUNT(*) AS cnt
        FROM futures_markets, jsonb_array_elements_text(market_tags) AS tag
        WHERE status = 'open' AND event_id IS NULL
          AND (resolution_date IS NULL OR resolution_date >= :now)
          AND EXISTS (
              SELECT 1 FROM futures_outcomes fo
              WHERE fo.market_id = futures_markets.id
                AND (fo.name IS NULL OR fo.name !~* :garbage_outcome)
          )
    """
    facet_params: dict = {"now": now, "garbage_outcome": _GARBAGE_OUTCOME_SQL}
    if category:
        facet_sql += " AND llm_sport_category = :category"
        facet_params["category"] = category
    if valid_tags:
        escaped_facet = _json.dumps(valid_tags).replace("'", "''")
        facet_sql += f" AND market_tags @> '{escaped_facet}'::jsonb"
    facet_sql += " GROUP BY ns, tag ORDER BY ns, cnt DESC"

    facet_rows = (await db.execute(sql_text(facet_sql), facet_params)).all()
    facets: dict = {}
    for row in facet_rows:
        ns = row[0]
        if ns not in facets:
            facets[ns] = []
        facets[ns].append({"tag": row[1], "count": row[2]})

    return {
        "total": total_count,
        "page": page,
        "per_page": per_page,
        "filters": tag_filter,
        "markets": formatted,
        "facets": facets,
    }


@router.get("")
async def list_futures_markets(
    sport: Optional[str] = Query(None, description="Filter by sport key"),
    status: str = Query("open", description="Filter by status (open, resolved, all)"),
    source: Optional[str] = Query(None, description="Filter by source (odds_api, kalshi)"),
    db: AsyncSession = Depends(get_db),
):
    """
    List all futures markets.

    Returns markets with their top outcomes sorted by probability.
    """
    query = (
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.sport))
        .options(selectinload(FuturesMarket.outcomes))
    )

    # Apply filters
    # #13916: a market with no options is never offered on a list.
    conditions = [_HAS_AN_OPTION]
    if status != "all":
        conditions.append(FuturesMarket.status == status)
        # Exclude resolved markets (past resolution_date) from non-"all" queries
        now = datetime.now(timezone.utc)
        conditions.append(
            or_(
                FuturesMarket.resolution_date.is_(None),
                FuturesMarket.resolution_date >= now,
            )
        )

    if source:
        conditions.append(FuturesMarket.source == source)

    if sport:
        # Join to Sport table to filter by sport key
        query = query.join(Sport, FuturesMarket.sport_id == Sport.id)
        conditions.append(Sport.key.ilike(f"%{sport}%"))

    if conditions:
        query = query.where(and_(*conditions))

    query = query.order_by(FuturesMarket.updated_at.desc()).limit(500)

    result = await db.execute(query)
    markets = result.scalars().unique().all()

    # Build canonical key → source count map for cross-source badges
    canonical_keys = [m.canonical_market_key for m in markets if m.canonical_market_key]
    source_count_map = {}
    if canonical_keys:
        source_query = (
            select(
                FuturesMarket.canonical_market_key,
                func.count(func.distinct(FuturesMarket.source)).label("source_count"),
                func.array_agg(func.distinct(FuturesMarket.source)).label("sources"),
            )
            .where(FuturesMarket.canonical_market_key.in_(canonical_keys))
            .group_by(FuturesMarket.canonical_market_key)
        )
        source_result = await db.execute(source_query)
        for row in source_result.all():
            source_count_map[row.canonical_market_key] = {
                "count": row.source_count,
                "sources": sorted(row.sources) if row.sources else [],
            }

    withheld_by_market = (
        await withheld_price_outcome_ids_for_markets(db, markets) if markets else {}
    )
    return {
        "markets": [
            _format_market_summary(
                market, source_count_map, withheld=withheld_by_market.get(market.id)
            )
            for market in markets
        ],
        "count": len(markets),
    }


# =============================================================================
# Playoff / tournament progression grid (league-wide)
# IMPORTANT: This route MUST appear before /{market_id} to avoid being
# swallowed by the dynamic path parameter.
# =============================================================================


@router.get("/playoff-grid")
async def get_playoff_grid(
    sport: str = Query(..., description="Sport category (basketball, football, hockey, baseball, golf, soccer, tennis)"),
    league: str = Query("", description="League filter (NBA, NFL, NHL, MLB, NCAAB, NCAAF, etc.). Optional."),
    season: str = Query("", description="Season filter (2025-26, 2025). Auto-detected if omitted."),
    top_n: int = Query(40, ge=1, le=64, description="Max teams/participants to return"),
    db: AsyncSession = Depends(get_db),
):
    """
    League-wide playoff progression grid.

    Returns all teams in a league with their probability of making each
    playoff round, merged across sources (Kalshi, Polymarket, Odds API).

    For NCAA basketball, returns March Madness rounds (Round of 32 through Champion).
    For pro leagues, returns Make Playoffs through Championship.

    Example: /api/futures/playoff-grid?sport=basketball&league=NBA
    → columns: Make Playoffs, Conference, Championship
    → rows: all 30 NBA teams with probabilities at each stage
    """
    sport_lower = sport.lower().strip()
    league_upper = league.upper().strip() if league else None

    stages = get_stages_for_sport(sport_lower, league_upper)
    if not stages:
        return {
            "sport": sport_lower,
            "league": league_upper,
            "season": None,
            "stages": [],
            "teams": [],
            "sources": [],
        }

    # --- Find progression markets ---
    # Strategy 1: canonical_market_key pattern matching
    # Keys look like "basketball:NBA:championship:2025-26"
    # We want all keys matching "basketball:NBA:*:*" (or with season filter)

    # Map canonical key market_type → stage key
    # The canonical key "market_type" uses slightly different names than
    # tournament_stages keys (e.g., "conference_winner" vs "conference")
    _CANONICAL_TO_STAGE = {
        "championship": "championship",
        "conference_winner": "conference",
        "division_winner": "division",
        "make_playoffs": "make_playoffs",
        "pennant": "pennant",
        # #3047: pennants key as their own question, not "championship" —
        # without these two the grid's key-driven fetch would stop seeing them.
        "al_pennant": "pennant",
        "nl_pennant": "pennant",
        # Golf
        "win": "win",
        "top_5": "top_5",
        "top_10": "top_10",
        "top_20": "top_20",
        "make_cut": "make_cut",
        # Soccer / tennis
        "group_stage": "group_stage",
        "make_final": "make_final",
        # March Madness / NCAA tournament
        "round_of_32": "round_of_32",
        "sweet_16": "sweet_16",
        "elite_eight": "elite_eight",
        "final_four": "final_four",
        "title_game": "title_game",
        # CFP
        "quarterfinal": "quarterfinal",
        "semifinal": "semifinal",
    }

    # Build canonical key patterns that ONLY match valid stage types.
    # Without this filter, "basketball:NBA:%" would also match win_totals,
    # mvp, dpoy, roy, game_prop, etc. — all of which are NOT playoff stages.
    ck_prefix = sport_lower
    if league_upper:
        ck_prefix += f":{league_upper}"
    else:
        ck_prefix += ":"

    # Build OR of specific canonical key patterns for each valid stage type
    valid_ck_types = list(_CANONICAL_TO_STAGE.keys())
    ck_conditions = []
    for ck_type in valid_ck_types:
        pattern = f"{ck_prefix}:{ck_type}:%"
        if season:
            pattern = f"{ck_prefix}:{ck_type}:{season.strip()}"
        ck_conditions.append(FuturesMarket.canonical_market_key.ilike(pattern))

    # NOTE: We intentionally do NOT fall back to leagueless keys
    # (e.g., "basketball::championship:2026") when a league is specified.
    # Those keys are a dumping ground for misclassified markets
    # (NASCAR drivers, hockey teams, misc props all under "basketball::").

    ck_markets: list = []
    if ck_conditions:
        result = await db.execute(
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(
                or_(*ck_conditions),
                FuturesMarket.status == "open",
            )
        )
        ck_markets = list(result.scalars().unique().all())

    # Strategy 2: Also find markets by sport category + name-based stage detection
    # (catches Odds API markets that may have no/wrong canonical key)
    name_filters = [
        FuturesMarket.llm_sport_category == sport_lower,
        FuturesMarket.status == "open",
        FuturesMarket.event_id.is_(None),  # Not game-level
    ]
    if league_upper:
        name_filters.append(
            or_(
                FuturesMarket.canonical_market_key.ilike(f"%:{league_upper}:%"),
                # Also check market name for league references
                FuturesMarket.name.ilike(f"%{league_upper}%"),
            )
        )
    result2 = await db.execute(
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(*name_filters)
        .limit(500)
    )
    name_markets = list(result2.scalars().unique().all())

    # Merge and dedup
    seen_ids: set[int] = set()
    all_markets: list[FuturesMarket] = []
    for m in ck_markets + name_markets:
        if m.id not in seen_ids:
            seen_ids.add(m.id)
            all_markets.append(m)

    # Filter out game-level markets
    all_markets = [m for m in all_markets if not is_game_level_market(m.name)]

    # Filter out markets that are NOT playoff progression (draft, awards, stat leaders, etc.)
    _NOT_PROGRESSION_RE = re.compile(
        r"""
        \bdraft\b                 |   # "2026 NBA Draft: 1st Overall pick"
        \b\d+(?:st|nd|rd|th)\s+overall\b |  # "1st Overall pick"
        per\s+game\s+leader       |   # "NBA Assists Per Game Leader"
        scoring\s+leader          |   # "NBA Scoring Leader"
        \bbest\s+record\b         |   # "NBA Best Record"
        \bworst\s+record\b        |   # "NBA Worst Record"
        \b(?:\#?\d+)\s*seed\b     |   # "Western Conference #1 Seed"
        \bseeding\b               |   # "NBA Seeding"
        \bwin\s+total\b           |   # "Win Total"
        \bwins?\s+totals?\b       |   # "Wins Total" / "Win Totals"
        \bover.under\s+wins\b     |   # "Over/Under Wins"
        \bmvp\b                   |   # "NBA MVP"
        \bdpoy\b                  |   # "NBA DPOY"
        \broy\b                   |   # "NBA ROY"
        \brookie\s+of\s+the\s+year\b |
        \bdefensive\s+player\b    |
        \bcoach\s+of\s+the\s+year\b |
        \bmost\s+improved\b       |
        \ball[- ]?star\b          |
        \btotal\s+(?:points|rebounds|assists|wins)\b |
        \b6th\s+man\b             |
        \bexecutive\b             |
        \bretire\b                |   # "Will LeBron James retire before..."
        \bcover\s+of\b            |   # "Who will be on the cover of NBA 2K27?"
        \b2k\d+\b                 |   # "NBA 2K27"
        \badd\s+a\s+new\s+team\b  |   # "Will the NBA add a new team before 2030?"
        \bcba\b                   |   # "New WNBA CBA agreement by...?"
        \bplay[- ]?in\b           |   # "play-in tournament" — not a standard stage
        \bbefore\s+the\s+\d{4}\b  |   # "Canadian team wins X before the 2031 season?"
        \bcanadian\s+team\b           # "Canadian team wins the Stanley Cup"
        """,
        re.IGNORECASE | re.VERBOSE,
    )
    all_markets = [
        m for m in all_markets
        if not _NOT_PROGRESSION_RE.search(m.name)
    ]

    # --- Classify each market into a stage ---
    # Group by stage, allowing multiple markets per stage (from different sources)
    stage_market_groups: dict[str, list[FuturesMarket]] = defaultdict(list)
    detected_season: str | None = season.strip() if season else None

    for m in all_markets:
        # Extract season from canonical key if available
        if not detected_season and m.canonical_market_key:
            parts = m.canonical_market_key.split(":")
            if len(parts) >= 4 and parts[3]:
                detected_season = parts[3]

        # ALWAYS use name-based classification — canonical keys are unreliable
        # (Polymarket assigns "championship" key to draft, awards, stat leaders, etc.)
        stage_key = classify_market_stage(
            m.name, m.external_id, m.market_tier, stages
        )

        # Only include stages that are part of this sport's progression
        if stage_key and any(s["key"] == stage_key for s in stages):
            stage_market_groups[stage_key].append(m)

    if not stage_market_groups:
        return {
            "sport": sport_lower,
            "league": league_upper,
            "season": detected_season,
            "stages": [],
            "teams": [],
            "sources": [],
        }

    # --- Merge outcomes across sources within each stage ---
    # participant merge_key → {name, team_id, probabilities by stage, sources by stage}
    participants: dict[str, dict] = {}
    all_sources: set[str] = set()

    # Load teams for this league for name resolution
    # This lets us merge "Oklahoma City" (Kalshi) with "Oklahoma City Thunder" (Odds API)
    # IMPORTANT: When a league is specified, ONLY load teams from that league
    # to prevent college/MLS/other teams from being matched
    sport_team_lookup: dict[str, dict] = {}  # lowercase name/fragment → team info
    _SPORT_KEY_PREFIXES = {
        "basketball": "basketball_",
        "football": "americanfootball_",
        "hockey": "icehockey_",
        "baseball": "baseball_",
        "soccer": "soccer_",
    }
    # Map league to specific sport key for precise team filtering
    _LEAGUE_TO_SPORT_KEY = {
        "NBA": "basketball_nba",
        "WNBA": "basketball_wnba",
        "NCAAB": "basketball_ncaab",
        "NFL": "americanfootball_nfl",
        "NCAAF": "americanfootball_ncaaf",
        "NHL": "icehockey_nhl",
        "MLB": "baseball_mlb",
        "MLS": "soccer_usa_mls",
    }
    sport_prefix = _SPORT_KEY_PREFIXES.get(sport_lower)
    if sport_prefix or league_upper:
        team_query = select(Team)
        if league_upper and league_upper in _LEAGUE_TO_SPORT_KEY:
            # League-specific: ONLY load teams from this exact league
            # Prevents NCAAB teams from appearing in NBA grid, etc.
            exact_sport_key = _LEAGUE_TO_SPORT_KEY[league_upper]
            team_query = team_query.where(
                Team.sport_id.in_(
                    select(Sport.id).where(Sport.key == exact_sport_key)
                )
            )
        elif league_upper:
            # Unknown league — try ILIKE match
            team_query = team_query.where(
                Team.sport_id.in_(
                    select(Sport.id).where(Sport.key.ilike(f"%{league_upper.lower()}%"))
                )
            )
        elif sport_prefix:
            team_query = team_query.where(
                Team.sport_id.in_(
                    select(Sport.id).where(Sport.key.ilike(f"{sport_prefix}%"))
                )
            )
        team_result = await db.execute(team_query)
        for t in team_result.scalars().all():
            t_dict = {
                "id": t.id,
                "name": t.name,
                "logo_url": t.logo_url_small or t.logo_url,
                "primary_color": t.primary_color,
                "secondary_color": t.secondary_color,
                # Only include record when standings data has active season info
                # (prevents showing stale past-season records during offseason)
                "record": t.current_record if (t.standings_data or {}).get("wins") is not None else None,
                "conference": (t.standings_data or {}).get("conference"),
                "division": (t.standings_data or {}).get("division"),
            }
            # Index by full name, lowercase
            sport_team_lookup[t.name.lower()] = t_dict
            # Also index by short name fragments for partial matching
            # "Oklahoma City Thunder" → also index "oklahoma city"
            parts = t.name.rsplit(" ", 1)
            if len(parts) == 2 and len(parts[0]) >= 3:
                # "Oklahoma City" from "Oklahoma City Thunder"
                sport_team_lookup[parts[0].lower()] = t_dict
            # Index alternate names
            for alt in (t.alternate_names or []):
                sport_team_lookup[alt.lower()] = t_dict

    # Market-level league validation: reject markets from wrong leagues
    # that were miskeyed with a matching canonical key.
    # Strategy: If the market name explicitly mentions a DIFFERENT league, reject it.
    if league_upper:
        _OTHER_LEAGUES = {
            "NBA": [r"\bMLS\b", r"\bWNBA\b", r"\bNHL\b", r"\bNFL\b", r"\bMLB\b", r"\bNCAA\b", r"\bPGA\b"],
            "NFL": [r"\bNBA\b", r"\bMLS\b", r"\bWNBA\b", r"\bNHL\b", r"\bMLB\b", r"\bNCAA\b"],
            "NHL": [r"\bNBA\b", r"\bMLS\b", r"\bWNBA\b", r"\bNFL\b", r"\bMLB\b", r"\bNCAA\b"],
            "MLB": [r"\bNBA\b", r"\bMLS\b", r"\bWNBA\b", r"\bNHL\b", r"\bNFL\b", r"\bNCAA\b"],
            "MLS": [r"\bNBA\b", r"\bWNBA\b", r"\bNHL\b", r"\bNFL\b", r"\bMLB\b", r"\bNCAA\b"],
        }
        wrong_league_patterns = _OTHER_LEAGUES.get(league_upper, [])
        if wrong_league_patterns:
            wrong_league_re = re.compile("|".join(wrong_league_patterns), re.IGNORECASE)
            for stage_key in list(stage_market_groups.keys()):
                stage_market_groups[stage_key] = [
                    m for m in stage_market_groups[stage_key]
                    if not wrong_league_re.search(m.name)
                ]

    # Additionally validate markets with no league in their name by checking
    # if their outcomes match known teams (catches NHL teams miskeyed as NBA, etc.)
    if sport_team_lookup and league_upper:
        for stage_key in list(stage_market_groups.keys()):
            validated = []
            for m in stage_market_groups[stage_key]:
                non_binary_outcomes = [
                    o for o in m.outcomes
                    if o.name and not re.match(r"^(yes|no)$", o.name.strip(), re.IGNORECASE)
                ]
                if not non_binary_outcomes:
                    validated.append(m)
                    continue
                matched = 0
                for o in non_binary_outcomes:
                    name = re.sub(r"^(?:Yes|No)\s*[-:]\s*", "", o.name, flags=re.IGNORECASE).strip()
                    name_lower = name.lower()
                    if name_lower in sport_team_lookup:
                        matched += 1
                match_rate = matched / len(non_binary_outcomes)
                if match_rate >= 0.3:
                    validated.append(m)
                # else: skip — outcomes don't match league teams
            stage_market_groups[stage_key] = validated

    # Build team_info from the sport-specific team lookup ONLY
    # Do NOT blindly load teams from outcome team_ids — those could point
    # to NCAAB/MLS/other teams that shouldn't appear in the NBA grid
    team_info: dict[int, dict] = {}
    # Build team_info from sport_team_lookup (league-specific teams only)
    seen_team_ids: set[int] = set()
    for t_dict in sport_team_lookup.values():
        if t_dict["id"] not in seen_team_ids:
            seen_team_ids.add(t_dict["id"])
            team_info[t_dict["id"]] = t_dict

    def _resolve_outcome_team(outcome) -> tuple[str, int | None, dict | None]:
        """Resolve an outcome to a team, returning (merge_key, team_id, team_info).

        Uses outcome.team_id if available, otherwise fuzzy-matches
        the outcome name against the sport's team list.
        """
        if outcome.team_id and outcome.team_id in team_info:
            return f"team:{outcome.team_id}", outcome.team_id, team_info[outcome.team_id]

        # Try name-based resolution against sport teams
        name = outcome.name or ""
        # Strip "Yes: " / "No: " prefixes (Kalshi format)
        clean_name = re.sub(r"^(?:Yes|No)\s*[-:]\s*", "", name, flags=re.IGNORECASE).strip()

        # Exact match on full cleaned name
        t_info = sport_team_lookup.get(clean_name.lower())
        if t_info:
            return f"team:{t_info['id']}", t_info["id"], t_info

        # Try without trailing "s" (e.g. "76er" → won't work, but catches edge cases)
        # Try stripping common suffixes like "Celtics" → match "Boston Celtics"
        # by checking if any team name ends with this word
        for team_name_lower, t_info in sport_team_lookup.items():
            # "Celtics" matches "Boston Celtics" (exact suffix)
            if team_name_lower.endswith(clean_name.lower()) and len(clean_name) >= 4:
                return f"team:{t_info['id']}", t_info["id"], t_info
            # "Oklahoma City" matches "Oklahoma City Thunder" (exact prefix)
            if team_name_lower.startswith(clean_name.lower()) and len(clean_name) >= 4:
                return f"team:{t_info['id']}", t_info["id"], t_info

        # No match — use name-based merge key
        return _progression_merge_key(outcome), None, None

    # Outcomes to skip — binary outcomes, over/under, dates, generic names
    _SKIP_OUTCOME_RE = re.compile(
        r"""
        ^(yes|no)$                |   # Binary market outcomes
        \bover\b.*\(              |   # "Team: Over (41.5)"
        \bunder\b.*\(             |   # "Team: Under (41.5)"
        ^\d{1,2}\+?\s*(wins?|losses?)|  # "50 wins", "10+ wins"
        ^at\s+least\s+\d          |   # "At least 10% of total games"
        ^(january|february|march|april|may|june|july|august|september|october|november|december)\b |  # month names
        ^\d{1,2}\s*$              |   # bare numbers like "5"
        ^(first|second|third)\s+half |  # "First Half"
        \d+\.\d+\)$                  # trailing "41.5)" from over/under
        """,
        re.IGNORECASE | re.VERBOSE,
    )

    # For team sports, require outcomes to resolve to a known team
    # This filters out player names (Wembanyama, Edwards), wrong-league teams
    # (NCAAB teams in NBA grid), and other non-team outcomes
    require_team_resolution = bool(sport_team_lookup) and sport_lower in (
        "basketball", "football", "hockey", "baseball",
    )

    for stage_key, markets in stage_market_groups.items():
        for m in markets:
            source = m.source or "unknown"
            all_sources.add(source)

            for o in m.outcomes:
                # Skip non-team outcomes (binary yes/no, over/under, dates)
                if _SKIP_OUTCOME_RE.search(o.name):
                    continue

                merge_key, resolved_team_id, resolved_info = _resolve_outcome_team(o)

                # For team sports: skip outcomes that don't resolve to a known team
                # This filters player names, wrong-league teams, etc.
                if require_team_resolution and not resolved_team_id:
                    continue

                if merge_key not in participants:
                    t_info = resolved_info or (team_info.get(o.team_id) if o.team_id else None)
                    participants[merge_key] = {
                        "name": resolved_info["name"] if resolved_info else o.name,
                        "team_id": resolved_team_id or o.team_id,
                        "logo_url": t_info["logo_url"] if t_info else None,
                        "primary_color": t_info["primary_color"] if t_info else None,
                        "secondary_color": t_info["secondary_color"] if t_info else None,
                        "conference": t_info["conference"] if t_info else None,
                        "division": t_info["division"] if t_info else None,
                        "record": t_info["record"] if t_info else None,
                        "stages": {},
                    }

                p = participants[merge_key]
                prob = float(o.current_probability) if o.current_probability is not None else None

                # Update team info if resolved in this iteration but not before
                effective_team_id = resolved_team_id or o.team_id
                if effective_team_id and not p["team_id"]:
                    p["team_id"] = effective_team_id
                    t_info = resolved_info or team_info.get(effective_team_id)
                    if t_info:
                        p["name"] = t_info.get("name", p["name"])
                        p["logo_url"] = t_info["logo_url"]
                        p["primary_color"] = t_info["primary_color"]
                        p["secondary_color"] = t_info["secondary_color"]
                        p["conference"] = t_info["conference"]
                        p["division"] = t_info["division"]
                        p["record"] = t_info["record"]

                if stage_key not in p["stages"]:
                    p["stages"][stage_key] = {
                        "sources": [],
                        "probability": None,
                        "change_24h": None,
                        "status": None,
                        "market_id": None,
                    }

                stage_data = p["stages"][stage_key]
                stage_data["sources"].append({
                    "source": source,
                    "probability": prob,
                    "market_id": m.id,
                    # #10248 D5 — `reader_change_24h`.
                    "change_24h": (
                        float(chg)
                        if (chg := reader_change_24h(
                            m, o.id, o.current_probability, o.probability_change_24h
                        ))
                        else None
                    ),
                })

    # --- Infer conference from conference/pennant stage market names ---
    # When standings_data doesn't have conference (e.g., NFL offseason), we can
    # infer it from which conference-stage market a team appears in.
    # E.g., a team in "NFL: 2027 AFC Champion" → conference = "AFC"
    # A team in "NBA Eastern Conference Champion" → conference = "Eastern Conference"
    _CONF_MARKET_PATTERNS: list[tuple[re.Pattern, str]] = [
        # NFL: "AFC" / "NFC" (no "Conference" suffix in NFL naming)
        (re.compile(r"\bAFC\b(?!\s+(?:East|North|South|West))", re.IGNORECASE), "AFC"),
        (re.compile(r"\bNFC\b(?!\s+(?:East|North|South|West))", re.IGNORECASE), "NFC"),
        # NBA / NHL: "Eastern Conference" / "Western Conference"
        (re.compile(r"\bEastern\b", re.IGNORECASE), "Eastern Conference"),
        (re.compile(r"\bWestern\b", re.IGNORECASE), "Western Conference"),
        # MLB: "American League" / "National League"
        (re.compile(r"\bAmerican\s+League\b", re.IGNORECASE), "American League"),
        (re.compile(r"\bNational\s+League\b", re.IGNORECASE), "National League"),
    ]
    # Only check conference/pennant stage markets
    conf_stage_keys = {"conference", "pennant"}
    for stage_key in conf_stage_keys:
        if stage_key not in stage_market_groups:
            continue
        for m in stage_market_groups[stage_key]:
            # Detect conference from market name
            detected_conf = None
            for pat, conf_name in _CONF_MARKET_PATTERNS:
                if pat.search(m.name):
                    detected_conf = conf_name
                    break
            if not detected_conf:
                continue

            # Assign conference to all outcomes in this market
            for o in m.outcomes:
                if _SKIP_OUTCOME_RE.search(o.name):
                    continue
                merge_key, _, _ = _resolve_outcome_team(o)
                if merge_key in participants and not participants[merge_key].get("conference"):
                    participants[merge_key]["conference"] = detected_conf

    # Average probabilities across sources per stage
    for p in participants.values():
        for stage_key, stage_data in p["stages"].items():
            probs = [s["probability"] for s in stage_data["sources"] if s["probability"] is not None]
            if probs:
                avg_prob = sum(probs) / len(probs)
                stage_data["probability"] = round(avg_prob, 4)
                # Pick best market_id (prefer source with most outcomes for linking)
                stage_data["market_id"] = stage_data["sources"][0]["market_id"]
                # Average 24h changes
                changes = [s["change_24h"] for s in stage_data["sources"] if s["change_24h"] is not None]
                if changes:
                    stage_data["change_24h"] = round(sum(changes) / len(changes), 4)
                # Detect clinched / eliminated
                if avg_prob >= 0.999:
                    stage_data["status"] = "clinched"
                elif avg_prob <= 0.001:
                    stage_data["status"] = "eliminated"

    # Normalize probabilities per stage so they sum to ~100%
    # Sportsbook/prediction market odds often have overround (sum > 100%)
    for stage_key in stage_market_groups:
        stage_total = sum(
            p["stages"][stage_key]["probability"]
            for p in participants.values()
            if stage_key in p["stages"] and p["stages"][stage_key]["probability"] is not None
        )
        if stage_total > 0 and abs(stage_total - 1.0) > 0.05:  # Only normalize if >5% off
            scale = 1.0 / stage_total
            for p in participants.values():
                if stage_key in p["stages"] and p["stages"][stage_key]["probability"] is not None:
                    p["stages"][stage_key]["probability"] = round(
                        p["stages"][stage_key]["probability"] * scale, 4
                    )

    # Sort by highest-stage probability (championship first, fallback to conference, etc.)
    stage_order = sorted(
        [s for s in stages if s["key"] in stage_market_groups],
        key=lambda s: s["order"],
        reverse=True,
    )

    def sort_key(p: dict) -> tuple:
        for stage_def in stage_order:
            sk = stage_def["key"]
            stage_data = p["stages"].get(sk)
            if stage_data and stage_data["probability"] is not None:
                return (stage_def["order"], stage_data["probability"])
        return (0, 0)

    sorted_participants = sorted(participants.values(), key=sort_key, reverse=True)[:top_n]

    # Build ordered stages response
    stages_response = []
    for stage_def in sorted(stages, key=lambda s: s["order"]):
        if stage_def["key"] in stage_market_groups:
            markets_in_stage = stage_market_groups[stage_def["key"]]
            sources_in_stage = list({m.source or "unknown" for m in markets_in_stage})
            stages_response.append({
                "key": stage_def["key"],
                "label": stage_def["label"],
                "order": stage_def["order"],
                "market_count": len(markets_in_stage),
                "sources": sources_in_stage,
                "market_ids": [m.id for m in markets_in_stage],
            })

    return {
        "sport": sport_lower,
        "league": league_upper,
        "season": detected_season,
        "stages": stages_response,
        "teams": sorted_participants,
        "sources": sorted(all_sources),
    }


#: How far a sparse history window is widened, and when. Slowly-polled futures
#: (politics, economics, and every league's DIVISION markets) carry only a
#: handful of snapshots in seven days, so a literal 7-day read charts nothing.
#:
#: MODULE SCOPE since UX-1052 item 7. It used to be a local inside
#: `get_futures_history`, which is how `/multi-history` came to lack it — and
#: `/multi-history` is the ONLY path a league page's stage tabs use, so the MLB
#: "Division" tab printed "Limited price history available" over a market whose
#: single-market endpoint served 5,065 points.
_EXTEND_TIERS = [
    (20, 720),   # <20 snapshots -> try 30 days
    (10, 2160),  # <10 snapshots -> try 90 days
]

#: #683 — the `range` query parameter the three futures history routes share.
_FULL_RANGE_DOC = (
    "`full` (#683): the archive arm reads the question's whole stored lifetime "
    "(span-keeping, never tail-cut) and the response carries `history_range`. "
    "`hours` stays the live-capture window and the floor an older server serves. "
    "Absent or any other value: today's response."
)


#: UX-1052 item 3 — how many players a placement grid puts on a FEED card.
#: The concept page's version of the same grid shows 20; a strip card is a
#: glance, and a 156-golfer table inside it is the five-card wall it replaced
#: wearing a different shape. The card prints `row_total` so the depth of the
#: real field is stated rather than hidden.
PLACEMENT_GRID_FEED_ROWS = 8


def _exact_score_field_nobody_prices(field: list[tuple]) -> bool:
    """Is this exact-score card a handful of maker quotes rather than a forecast?

    #9844. ``field`` is ``[(probability, yes_bid, yes_ask), ...]`` for every leg
    the strip would serve from the card's market(s), scorelines and "Any Other
    Score" alike.

    THE READER. ``/sports`` at 390px, 2026-09-30 14:25Z: eight Championship
    exact-score cards, each led by "2–2 9% · 3–3 8% · 2–5 6% · 4–4 6%", with no
    1–0, 1–1 or 0–0 on any of them. Polymarket's own book for Wrexham v West
    Brom (event 1106734) has 37 legs, every one bid at the 1¢ floor, and none
    has traded. The writer rightly declines the 32 legs quoted 1¢/97¢ (#6676).
    The five that survive are the legs whose ask happened to be 10–17¢, and the
    same ask sits on the same scoreline in all eight matches. So the card
    printed the midpoints of one market maker's quote and left out the likely
    scores.

    TWO CLAUSES, BOTH REQUIRED, and each one is an existing rule reused rather
    than a new threshold:

    1. The served legs do not add up to a field: their sum is under
       ``FEED_EXCLUSIVE_SUM_MIN``, the floor this repo already treats as
       definitional for mutually exclusive outcomes (#1574). One match's
       scorelines are exactly that.
    2. Nobody is buying any of them: no leg passes :func:`book_has_a_buyer` (a
       bid above the 5¢ empty-book floor).

    Measured over every open "Exact Score" market on 2026-09-30: both clauses
    hold on 255 (the specimen class). Clause 1 alone would also take 8 partial
    markets with real bids (Germany v Serbia: 16 legs, sum 0.72, six legs
    bid-backed), which stay. Clause 2 alone would also take 49 markets whose
    legs do add up, which is not this defect.

    A leg with no book at all (both sides NULL) is a model or derived price and
    has nothing for clause 2 to read, so a field holding one is left alone, the
    same pass-through :func:`is_empty_book_midpoint` gives it. Read-side only
    (gotcha #21): no stored price changes.
    """
    if not field:
        return False
    if any(bid is None and ask is None for _p, bid, ask in field):
        return False
    if any(book_has_a_buyer(bid) for _p, bid, _ask in field):
        return False
    total = sum(float(p) for p, _bid, _ask in field if p is not None)
    return total < FEED_EXCLUSIVE_SUM_MIN


def _market_has_priced_outcome(market: dict) -> bool:
    """Does this grouped-feed market carry a probability the card can print?

    #2710. The strip renders one card per row with no admission of its own, so a
    market with no outcomes, or with outcomes that are all unpriced, becomes a
    card whose body is the words "No outcomes available" or a column of dashes.

    `Decimal` IS THE NORMAL CASE HERE AND MUST BE ACCEPTED EXPLICITLY.
    `FuturesOutcome.probability` is a property returning `current_probability`,
    whose column is `Numeric(7, 6)`, so SQLAlchemy hands back a
    `decimal.Decimal` — the `Mapped[Optional[float]]` annotation on that column
    describes the intent, not the runtime type. `isinstance(x, (int, float))`
    is False for a Decimal, and so is `isinstance(x, numbers.Real)` (verified in
    the interpreter, not recalled: Decimal registers as `numbers.Number` only).
    Either of those spellings would have dropped EVERY ungrouped market and
    emptied the strip. This is the same Decimal-on-this-endpoint seam as #2554.

    A truthiness test would be wrong in the other direction: it discards a
    genuine 0.0, which is a real and printable "0%". `bool` is excluded because
    `isinstance(True, int)` is True, and a string is refused outright — a
    stringified probability (#2554's shape) is not something the card can
    render, so it must not readmit a row by merely looking truthy.
    """
    for outcome in market.get("outcomes") or ():
        probability = outcome.get("probability")
        if isinstance(probability, bool):
            continue
        if isinstance(probability, (int, float, Decimal)):
            return True
    return False


def _market_is_decided(market: dict) -> bool:
    """Has this grouped-feed market already answered its own question? (#9899)

    Production, 2026-09-30 17:50Z, ``/sports`` at 390px: four of the strip's 20
    cards asked something already over and printed it as live — "Completed
    Match: Sedysheva vs Popovic" Yes >99%, "Set 1 Winner: Rozin vs
    Schlagenhauf" Rozin >99% (set 1 played), "Arsenal WFC 1st Half O/U 3.5"
    Under >99% (first half over). They filled the slots #9844 freed.

    Decided = the leader prints at ``>99%`` AND every other printed leg sits at
    a dead extreme too. The thresholds are #1004's (``FEED_LOCKED_CERTAIN_*``),
    the rounding points where a card reads ">99%" / "<1%". The second clause
    keeps independent binaries (gotcha #23: "which teams make the playoffs",
    one leg at 99% beside legs at 60%) — those still hold a question.

    NOT ``is_locked_near_certain``. Its mover and volume exemptions exist so
    Discover keeps a market that just jumped to 99% on news; every in-play prop
    above jumped to 99% in the last hour, so the exemption would keep exactly
    the rows this refuses. Only legs the card prints vote
    (``_market_has_priced_outcome``'s test); a market printing none is not
    decided — that is #2710's rule, not this one.
    """
    printed = []
    for outcome in market.get("outcomes") or ():
        probability = outcome.get("probability")
        if isinstance(probability, bool) or not isinstance(
            probability, (int, float, Decimal)
        ):
            continue
        printed.append(float(probability))
    if not printed or max(printed) < FEED_LOCKED_CERTAIN_HIGH:
        return False
    return all(
        p >= FEED_LOCKED_CERTAIN_HIGH or p <= FEED_LOCKED_CERTAIN_LOW
        for p in printed
    )


async def _grouped_feed_container_parent_ids(db: AsyncSession, markets: list) -> set[int]:
    """Pool rows that are Polymarket game containers, which the strip withholds (#9466).

    Production, 2026-09-28 21:20Z, ``/sports`` at 390px: five Jingshan doubles
    cards led with **"Completed Match 98%"**, ranked above the team. Each was the
    match's Polymarket event row (``62786044``, ``polymarket:1091311``): its
    "outcomes" are its sub-markets' lead legs keyed by ``condition_id``, and every
    sub-market is already its own row on the group. Search (#8375),
    ``/game-markets`` and ``/related-futures`` (#8848) withhold that parent; this
    is the same verdict, asked with search's own helpers so the surfaces cannot
    drift apart.

    Only EVENT-LINKED, non-exclusive rows are candidates, #8375's linked arm. The
    unlinked leg-copy boards are legitimate questions ("What will the announcers
    say…"), and search tells them apart by sibling names, a second read the strip
    does not need for the population measured (all 6 of 6 were linked).

    One indexed read (``uq_futures_source_external``), issued only when a candidate
    exists, under a SAVEPOINT because the caller still holds the pool's ORM rows.
    FAILS OPEN: an error serves the strip as it was before this pass.
    """
    from app.routes.events import (
        _search_container_parent_candidates,
        _search_container_parents_among,
    )

    # The helper applies both arms (non-exclusive, event-linked); this pre-filter
    # only keeps it from reading a column the thin fixtures do not carry.
    candidates = _search_container_parent_candidates(
        [m for m in markets if getattr(m, "mutually_exclusive", None) is False]
    )
    if not candidates:
        return set()
    leg_ids = set().union(*(legs for _, legs in candidates.values()))
    savepoint = await db.begin_nested()
    try:
        rows = (
            await db.execute(
                select(
                    FuturesMarket.id, FuturesMarket.group_id, FuturesMarket.external_id
                ).where(
                    FuturesMarket.source == "polymarket",
                    FuturesMarket.external_id.in_(leg_ids),
                )
            )
        ).all()
    except Exception:  # noqa: BLE001
        await savepoint.rollback()
        logger.warning("grouped-feed container read failed; serving unfiltered", exc_info=True)
        return set()
    await savepoint.commit()
    return _search_container_parents_among(candidates, rows)


#: A container group is only worth a round trip once it is actually flooding the
#: strip. One member in the pool is one card, which is the shape it should have
#: anyway — the fold exists to collapse walls, not to reshape singletons.
CONTAINER_FOLD_MIN_POOL_MEMBERS = 2

#: How many of a folded field's entities the card prints, matching the ungrouped
#: market card's own `[:5]`. The strip is a glance; the full field lives on the
#: market page behind it.
CONTAINER_FOLD_CARD_ROWS = 5


async def load_container_field_folds(
    db: AsyncSession, market_dicts: list[dict]
) -> dict[str, dict]:
    """The container groups in this pool that fold into one field card (#4153).

    TWO QUERIES, BOTH KEYED ON `group_id`, BOTH SKIPPED WHEN NOTHING FLOODS.
    This runs on the miss path of a Redis-cached, pre-warmed endpoint that was
    measured at ~1 s (LAT-P100), so it earns its place by being bounded: the
    candidate set is at most the number of distinct groups in a 100-row pool,
    and a pool with no repeated group returns before touching the database.

    THE SECOND QUERY IS THE POINT. The pool holds whichever legs were polled
    most recently — 5 of the 40 members of "To Reach the Final" on the night
    this was written. Folding that slice would head a card with the question and
    then rank a field the leader is missing from, which is #2789 rebuilt: the
    strip's own comment records a 192-golfer market whose card led with 0.09%.
    So the fold reads the group's FULL membership and ranks that.
    """
    from ..utils.futures_source_mark import futures_outcome_source_mark
    from ..utils.market_grouping import detect_container_field_groups

    pool_by_group: dict[str, int] = defaultdict(int)
    for m in market_dicts:
        if m.get("market_type") != "container_member":
            continue
        group_id = m.get("group_id")
        if group_id:
            pool_by_group[str(group_id)] += 1

    candidates = [
        gid for gid, n in pool_by_group.items()
        if n >= CONTAINER_FOLD_MIN_POOL_MEMBERS
    ]
    if not candidates:
        return {}

    # The venue's own wording for the question. No parent row, no fold — the
    # alternative is inventing a headline out of the members' grammar, and a
    # title is the one thing on this card a reader cannot check.
    parent_rows = await db.execute(
        select(FuturesMarket.group_id, FuturesMarket.name).where(
            FuturesMarket.group_id.in_(candidates),
            FuturesMarket.market_type == "field",
        )
    )
    parent_names: dict[str, str] = {}
    for group_id, name in parent_rows.all():
        if group_id and name and group_id not in parent_names:
            parent_names[str(group_id)] = name
    if not parent_names:
        return {}

    # BOTH legs, not just the Yes. #4203: the two rows of one binary are written
    # by separate passes, so a member that has gone closed at the venue can sit
    # at Yes 0.833 / No 1.000 indefinitely — and the Yes alone looks like a
    # perfectly good price. The No leg is fetched only so the fold can check the
    # pair and refuse the member; it is never rendered and never inverted.
    member_rows = await db.execute(
        select(
            FuturesMarket.group_id,
            FuturesMarket.id,
            FuturesMarket.name,
            FuturesMarket.source,
            FuturesMarket.status,
            FuturesOutcome.name,
            FuturesOutcome.current_probability,
            FuturesOutcome.is_winner,
            FuturesOutcome.resolution_source,
        )
        .join(FuturesOutcome, FuturesOutcome.market_id == FuturesMarket.id)
        .where(
            FuturesMarket.group_id.in_(list(parent_names.keys())),
            FuturesMarket.market_type == "container_member",
            FuturesMarket.status.in_(["active", "open"]),
            func.lower(FuturesOutcome.name).in_(["yes", "no"]),
        )
    )
    members_by_id: dict[int, dict] = {}
    for (
        group_id, market_id, name, source, status, leg, probability, grade, authority
    ) in member_rows.all():
        member = members_by_id.setdefault(
            market_id,
            {
                "group_id": str(group_id),
                "id": market_id,
                "name": name,
                "source": source,
                "probability": None,
                "complement_probability": None,
            },
        )
        if (leg or "").strip().lower() == "yes":
            member["probability"] = probability
            member["source_mark"] = futures_outcome_source_mark(
                SimpleNamespace(source=source, status=status),
                SimpleNamespace(
                    current_probability=probability,
                    is_winner=grade,
                    resolution_source=authority,
                ),
                member,
            )
        else:
            member["complement_probability"] = probability

    members_by_group: dict[str, list[dict]] = defaultdict(list)
    for member in members_by_id.values():
        members_by_group[member["group_id"]].append(member)

    return detect_container_field_groups(members_by_group, parent_names)


#: #10207/#10208 — how far around now a game counts as "the current slate" for
#: the /sports props strip: started up to 6 h ago (still live) to 72 h ahead
#: (a Friday read reaches Sunday's NFL kickoffs).
SLATE_WINDOW_BEFORE = timedelta(hours=6)
SLATE_WINDOW_AFTER = timedelta(hours=72)
#: At most this many of one game's markets join the pool, so a 60-market NFL
#: game cannot fill the strip alone.
SLATE_MARKETS_PER_EVENT = 4
#: At most this many games of one league join the slate, so the MLB postseason
#: (five games × four markets filled all twenty rows on 2026-10-02) cannot make
#: the lead six baseball cards.
SLATE_EVENTS_PER_LEAGUE = 3
#: At most this many slate cards lead the strip, ONE per game.
SLATE_LEAD_CAP = 6
_SLATE_POSTSEASON = ("playoff", "championship")


async def grouped_feed_slate(db: AsyncSession, filters: list, limit: int):
    """#10208 — the current major-game slate's markets, for the /sports strip.

    THE DEFECT. The pool below is ``limit * 5`` markets by ``updated_at`` and
    nothing else, so the strip's supply is whatever the venues touched last:
    on 2026-10-02 that was three golf placement grids, a St Kitts–Cuba
    exact-score ladder and sixteen lower-league soccer and tennis sub-markets,
    while 3,676 open markets linked to 58 upcoming NFL games, 289 to NHL games
    and the Braves–Dodgers postseason game's own market never reached the 100.
    Supply was there; selection never looked at it.

    THIS READ: up to ``limit`` open markets linked to a scheduled or live
    tier-1/2 game inside the slate window, at most ``SLATE_MARKETS_PER_EVENT``
    per game and ``SLATE_EVENTS_PER_LEAGUE`` games per league. The linked game
    status is checked here. The caller supplies the other pool filters.
    Games rank postseason first (``llm_importance``), then tier 1 before tier 2,
    then kickoff — the order the strip should lead in.

    Returns ``(market_ids, market_event)``: ids in slate order, and each one's
    game id. Both empty when there is no slate — the strip is then built
    exactly as before.
    """
    from app.utils.highlights import get_league_tier, tier_12_sport_keys
    from sqlalchemy import case

    tier_keys = sorted(tier_12_sport_keys())
    if not tier_keys:
        return [], {}
    tier1_keys = [k for k in tier_keys if get_league_tier(k) == 1]
    now = datetime.now(timezone.utc)
    postseason = case((Event.llm_importance.in_(_SLATE_POSTSEASON), 0), else_=1)
    market_filters = (
        *filters,
        ~and_(
            FuturesMarket.group_type == "kalshi_event",
            FuturesMarket.market_type == "duel",
        ),
        or_(
            FuturesMarket.group_type.is_(None),
            FuturesMarket.group_type != "polymarket_event",
        ),
    )
    # A game earns a league slot only when at least one market can fill it.
    # The scalar LIMIT keeps this an event-ID lookup that stops at the first hit.
    eligible_market = (
        select(FuturesMarket.id)
        .where(FuturesMarket.event_id == Event.id, *market_filters)
        .correlate(Event)
        .limit(1)
        .scalar_subquery()
    )
    ranked_games = (
        select(
            Event.id.label("event_id"),
            postseason.label("postseason"),
            case((Sport.key.in_(tier1_keys), 1), else_=2).label("tier"),
            Event.commence_time,
            func.row_number()
            .over(
                partition_by=Sport.key,
                order_by=(postseason, Event.commence_time, Event.id),
            )
            .label("league_rank"),
        )
        .join(Sport, Sport.id == Event.sport_id)
        .where(
            Event.status.in_(("scheduled", "live")),
            Event.commence_time >= now - SLATE_WINDOW_BEFORE,
            Event.commence_time <= now + SLATE_WINDOW_AFTER,
            Sport.key.in_(tier_keys),
            eligible_market.is_not(None),
        )
        .subquery()
    )
    games = (
        select(
            ranked_games.c.event_id,
            ranked_games.c.postseason,
            ranked_games.c.tier,
            ranked_games.c.commence_time,
        )
        .where(ranked_games.c.league_rank <= SLATE_EVENTS_PER_LEAGUE)
        .cte("grouped_slate_games")
        .prefix_with("MATERIALIZED")
    )
    duel_priority = case((FuturesMarket.market_type == "duel", 1), else_=0)
    game_markets = (
        select(
            FuturesMarket.id.label("market_id"),
            duel_priority.label("duel_priority"),
            FuturesMarket.updated_at,
        )
        .where(FuturesMarket.event_id == games.c.event_id, *market_filters)
        .correlate(games)
        # Totals and player props precede duels, which fill any remaining slots.
        .order_by(duel_priority, FuturesMarket.updated_at.desc(), FuturesMarket.id)
        .limit(SLATE_MARKETS_PER_EVENT)
        .lateral("grouped_slate_markets")
    )
    stmt = (
        select(game_markets.c.market_id, games.c.event_id)
        .select_from(games.join(game_markets, true()))
        .order_by(
            games.c.postseason,
            games.c.tier,
            games.c.commence_time,
            games.c.event_id,
            game_markets.c.duel_priority,
            game_markets.c.updated_at.desc(),
            game_markets.c.market_id,
        )
        .limit(limit)
    )
    rows = (await db.execute(stmt)).all()
    market_ids = [int(r[0]) for r in rows]
    market_event = {int(r[0]): int(r[1]) for r in rows}
    return market_ids, market_event


def _feed_item_market_ids(item: dict, outcome_market: dict) -> set:
    """Every market id a grouped-feed row is built from (placement grids: none
    shipped, and a tournament is never a slate game)."""
    kind = item.get("type")
    if kind == "market":
        market = item.get("market") or {}
        ids = {market.get("id")}
        ids.update(o.get("market_id") for o in market.get("outcomes") or [])
        return {i for i in ids if i is not None}
    if kind == "stat_prop":
        return {line.get("id") for line in item.get("lines") or []}
    if kind == "playoff_progression":
        return {stage.get("id") for stage in item.get("stages") or []}
    if kind == "threshold":
        return {
            outcome_market[p.get("id")]
            for p in item.get("points") or []
            if p.get("id") in outcome_market
        }
    return set()


def lead_with_slate(
    feed_items: list,
    slate_market_ids: list,
    market_event: dict,
    outcome_market: dict,
    cap: int = SLATE_LEAD_CAP,
) -> list:
    """#10208 — the strip leads with the current slate, one card per game.

    The first card built from each slate game's markets moves to the front, in
    the slate's own order (postseason, tier, kickoff), up to ``cap``. Every
    other row keeps the order the assembly passes gave it — the golf grids
    Alex likes included, now after the games instead of instead of them. A
    stable partition: no row is dropped or duplicated, and with no slate the
    list comes back untouched.
    """
    if not slate_market_ids:
        return feed_items
    event_order: list = []
    for mid in slate_market_ids:
        eid = market_event.get(mid)
        if eid is not None and eid not in event_order:
            event_order.append(eid)
    first_card: dict = {}
    for idx, item in enumerate(feed_items):
        for mid in _feed_item_market_ids(item, outcome_market):
            eid = market_event.get(mid)
            if eid is not None and eid not in first_card:
                first_card[eid] = idx
    lead: list = []
    for eid in event_order:
        idx = first_card.get(eid)
        if idx is None or idx in lead:
            continue
        lead.append(idx)
        if len(lead) >= cap:
            break
    if not lead:
        return feed_items
    chosen = set(lead)
    return [feed_items[i] for i in lead] + [
        item for i, item in enumerate(feed_items) if i not in chosen
    ]


def select_ungrouped_markets(
    market_dicts: list, grouped_market_ids: set, limit: int
) -> list:
    """The ungrouped markets the grouped feed will ship, at most ``limit``.

    #2710. Exists as a named function rather than an inline comprehension so the
    ONE property that makes it a fix is testable: the priceless rows come out
    BEFORE the truncation, so their slots are backfilled from the ``limit * 5``
    rows the route already loaded. Filtering after the slice would leave the
    reader short — 18 cards where 20 were asked for — which is a different and
    worse outcome than the bug it replaces.
    """
    return [
        m
        for m in market_dicts
        if m["id"] not in grouped_market_ids
        and _market_has_priced_outcome(m)
        # #9899: an answered question is dropped above the slice too, so its
        # slot backfills from the pool like a priceless one's.
        and not _market_is_decided(m)
    ][:limit]


async def _read_grouped_feed_cache(cache_key: str):
    """Fresh-then-stale read of the shared grouped-feed entry.

    Returns ``(payload, status)`` with status ``"hit"`` or ``"stale_hit"``, or
    ``(None, None)``. It never raises. The caller was about to pay a ~1 s build
    anyway, so every failure here degrades to that build rather than to an error:
    a cache that can 500 the endpoint it was added to speed up is a net loss at
    any hit rate (the same contract ``_read_shared_feed_cache`` states in
    ``routes/feed.py``).
    """
    import json as _json

    from app.utils import request_cache as _rc

    try:
        client = await _rc.get_shared_async_redis()
        if client is None:
            return None, None
        for suffix, status in (("", "hit"), (":stale", "stale_hit")):
            got = await _rc.bounded_redis_call(
                lambda k=f"{cache_key}{suffix}": client.get(k)
            )
            if got.is_ok and got.value is not None:
                try:
                    payload = _json.loads(got.value)
                except Exception:
                    continue  # malformed is a typed miss, never a crash
                if isinstance(payload, dict):
                    return payload, status
    except Exception:
        logger.debug("grouped-feed cache read failed", exc_info=True)
    return None, None


async def _publish_grouped_feed_cache(cache_key: str, payload: dict) -> None:
    """Publish one grouped-feed shape under the key the route just read.

    Best-effort by construction: the response has already been built and the
    caller is about to return it, so a Redis failure must cost the next visitor a
    rebuild and this visitor nothing.

    #2554 — THE CACHED BODY IS ENCODED THE WAY THE MISS PATH ENCODES IT.
    This used to be ``_json.dumps(payload, default=str)``. ``default=`` fires for
    every value ``json`` cannot serialize natively, and ``current_probability`` is
    a ``Numeric`` column, so each one arrived here as a ``Decimal`` and was
    written as the STRING ``"0.682560"``. The route's own return path never sees
    that: FastAPI encodes the dict with ``jsonable_encoder``, which turns a
    ``Decimal`` into a float. So one endpoint served two different types for one
    field depending on whether the caller hit the cache — floats on a miss,
    strings on every hit, i.e. on ~all real traffic.

    Downstream that is not a cosmetic difference. ``/sports`` prop cards read the
    value twice: ``Number.isFinite("0.68")`` is ``false`` so the number renders as
    an em dash, while ``prob * 100`` coerces the same string happily so the bar
    beside it draws the correct width. A card with a right-sized bar and no
    number is the signature of this bug, not of a missing price.

    Encoding with ``jsonable_encoder`` rather than special-casing ``Decimal`` is
    the point: it is the SAME encoder the miss path runs, so hit and miss cannot
    disagree by construction, and the next non-JSON type to enter this payload
    cannot silently reopen the defect for a different field.
    """
    import json as _json

    from fastapi.encoders import jsonable_encoder

    from app.utils import request_cache as _rc
    from app.utils.grouped_feed_cache import (
        GROUPED_FEED_STALE_TTL_SECONDS,
        GROUPED_FEED_TTL_SECONDS,
    )

    try:
        client = await _rc.get_shared_async_redis()
        if client is None:
            return
        body = _json.dumps(jsonable_encoder(payload))
        await _rc.bounded_redis_call(
            lambda: client.setex(cache_key, GROUPED_FEED_TTL_SECONDS, body)
        )
        await _rc.bounded_redis_call(
            lambda: client.setex(
                f"{cache_key}:stale", GROUPED_FEED_STALE_TTL_SECONDS, body
            )
        )
    except Exception:
        logger.debug("grouped-feed cache write failed", exc_info=True)


def _grouped_market_first_price(market: dict) -> dict:
    from ..utils.source_mark import no_source_mark

    outcomes = market["outcomes"]
    if not outcomes:
        return {"probability": None, "source_mark": no_source_mark("no_probability")}
    first = outcomes[0]
    return {"probability": first["probability"], "source_mark": first["source_mark"]}


@router.get("/grouped-feed")
async def grouped_feed(
    request: Request,
    response: Response,
    category: Optional[str] = Query(None, description="Filter by category (sports, crypto, politics, weather)"),
    sport: Optional[str] = Query(None, description="Filter by sport"),
    sports_only: bool = Query(False, description="Restrict to /sports-page sport categories (excludes esports/geopolitics/crypto/etc.)"),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """
    Get a feed of grouped futures markets optimized for display.

    Returns markets intelligently grouped into:
    - stat_prop: Player stat props (e.g., "Tatum 25+ Points")
    - playoff_progression: Tournament stage progressions
    - threshold: Numeric threshold variants (e.g., Bitcoin price targets)
    - ungrouped: Markets without detected groupings

    Each group includes metadata for rendering the appropriate card type
    (ThresholdSparkline, PlayerStatCard, ProgressionLadder, etc.)

    LAT-P100: this route had no cache of any kind while being one of the three
    requests the native Sports tab issues on every open — measured 1,034.5 ms p50
    (max 1,308) for the native shape and 683.0 ms p50 for the web one, on every
    open, for every person. It reads ``limit * 5`` markets with their outcomes
    eagerly loaded and then runs three grouping passes over them, and it takes no
    principal at all, so one shared entry per shape serves everybody. The pre-warm
    beat keeps both real shapes warm; this read is what makes that warm worth
    anything, and the request path still publishes on a miss so the cache works
    even if the beat is broken.
    """
    from ..utils.futures_source_mark import futures_outcome_source_mark
    from ..utils.market_grouping import (
        detect_exact_score_groups,
        detect_placement_groups,
        detect_stat_prop_groups,
        detect_playoff_progression_groups,
        detect_threshold_groups,
    )
    from ..utils.grouped_feed_cache import (
        GROUPED_FEED_CACHE_HEADER,
        GROUPED_FEED_PREWARM_SCOPE_KEY,
        grouped_feed_cache_key,
    )

    # LAT-P100. The marker is read from the ASGI *scope*, never from a header or
    # query param, so it is unreachable from HTTP — an outside caller must not be
    # able to force cold rebuilds of an expensive endpoint.
    _prewarm_rebuild = bool(
        getattr(request, "scope", None)
        and request.scope.get(GROUPED_FEED_PREWARM_SCOPE_KEY)
    )
    _cache_key = grouped_feed_cache_key(
        category=category, sport=sport, sports_only=sports_only, limit=limit
    )
    if not _prewarm_rebuild:
        _cached, _status = await _read_grouped_feed_cache(_cache_key)
        if _cached is not None:
            response.headers[GROUPED_FEED_CACHE_HEADER] = _status
            return _cached
    response.headers[GROUPED_FEED_CACHE_HEADER] = (
        "prewarm" if _prewarm_rebuild else "miss"
    )
    build_started = perf_counter()

    filters = [
        FuturesMarket.status.in_(["active", "open"]),
        # #9899: a market past its own resolution date is over even while its
        # status still reads open (the Arsenal WFC 1st-half total, 16:45Z,
        # served at 17:50Z). The same clause every other list route in this
        # file applies to its open markets.
        or_(
            FuturesMarket.resolution_date.is_(None),
            FuturesMarket.resolution_date >= datetime.now(timezone.utc),
        ),
    ]
    if category:
        filters.append(FuturesMarket.category == category)
    if sport:
        filters.append(FuturesMarket.llm_sport_category == sport)
    if sports_only:
        # #959: real sports filter on llm_sport_category (NOT FuturesMarket.category,
        # which holds values like "championship"). esports is excluded — it stays in
        # Discover/Browse but is not a /sports surface (#958). Function-level import
        # keeps this route circular-import-safe.
        from app.routes.feed import SPORTS_PAGE_CATEGORIES

        filters.append(
            FuturesMarket.llm_sport_category.in_(SPORTS_PAGE_CATEGORIES)
        )

    # #10208 — the /sports strip (sports-only, no narrower filter) also reads the
    # current major-game slate, which the recency pool alone never reaches.
    slate_market_ids: list = []
    slate_market_event: dict = {}
    started = perf_counter()
    if sports_only and not sport and not category:
        slate_market_ids, slate_market_event = await grouped_feed_slate(db, filters, limit)
    slate_ms = (perf_counter() - started) * 1000

    # #10064: a finished game's props can still say open at the venue. The
    # recency pool needs their current game status when it loads the rows,
    # including slate rows whose game could have ended since the slate read.
    filters.append(
        or_(
            FuturesMarket.event_id.is_(None),
            ~exists().where(
                Event.id == FuturesMarket.event_id,
                Event.status.in_(FINISHED_STATUSES),
            ),
        )
    )

    stmt = (
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(and_(*filters))
        .order_by(FuturesMarket.updated_at.desc())
        .limit(limit * 5)
    )
    if slate_market_ids:
        # The same recency pool, plus the slate rows it missed — in ONE read.
        # #11931: combine the two small ID sets via UNION and join back on PK
        # instead of `OR(id IN (subquery), id IN (slate_market_ids))`. Postgres
        # cannot turn an `IN (SELECT ...)` inside an `OR` into a semi-join, so
        # the old form scanned all of `futures_markets` (13-24 s on prod); the
        # UNION join bounds the outer lookup to <= limit*5 + len(slate) PK hits.
        recent_ids = (
            select(FuturesMarket.id.label("id"))
            .where(and_(*filters))
            .order_by(FuturesMarket.updated_at.desc())
            .limit(limit * 5)
        )
        slate_ids = select(FuturesMarket.id.label("id")).where(
            FuturesMarket.id.in_(slate_market_ids),
            and_(*filters),
        )
        pool_ids = union(recent_ids, slate_ids).subquery("grouped_feed_pool_ids")
        stmt = (
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .join(pool_ids, FuturesMarket.id == pool_ids.c.id)
            .order_by(FuturesMarket.updated_at.desc())
        )
    started = perf_counter()
    result = await db.execute(stmt)
    markets = result.scalars().unique().all()
    pool_ms = (perf_counter() - started) * 1000
    if slate_market_ids:
        # Slate rows first, in slate order, so the ungrouped pass's `[:limit]`
        # can never cut the very rows the lead below is built from.
        slate_rank = {mid: i for i, mid in enumerate(slate_market_ids)}
        markets = sorted(
            markets, key=lambda m: slate_rank.get(m.id, len(slate_rank))
        )
    # #9466: a game container's legs are copies of its own sub-markets.
    started = perf_counter()
    container_parent_ids = await _grouped_feed_container_parent_ids(db, markets)
    parents_ms = (perf_counter() - started) * 1000

    market_dicts = []
    outcome_dicts = []
    # #9844: each served leg's book, kept beside the dicts rather than in them
    # because a market card ships its outcome dicts whole.
    leg_books: dict[int, tuple] = {}
    for m in markets:
        if m.id in container_parent_ids:
            continue
        m_dict = {
            "id": m.id,
            "name": m.name,
            "source": m.source,
            "category": m.category,
            "sport": m.llm_sport_category,
            "status": m.status,
            "group_id": m.group_id,
            "group_type": m.group_type,
            # #4153: the canonical shape, so the container fold can tell one
            # leg of a field apart from a market that is a whole question.
            "market_type": m.market_type,
            "outcomes": [],
        }
        for o in m.outcomes:
            if _leg_prices_an_empty_book(o):
                continue
            o_dict = {
                "id": o.id,
                "name": o.name,
                "probability": o.probability,
                "american_odds": o.american_odds,
                "market_id": m.id,
                # #1102: thread parent-market context so threshold grouping scopes
                # to a single real-world question (player/game/entity) instead of
                # pooling every "over #" outcome across unrelated markets.
                "market_name": m.name,
                "group_id": m.group_id,
                "source": m.source,
            }
            o_dict["source_mark"] = futures_outcome_source_mark(m, o, o_dict)
            m_dict["outcomes"].append(o_dict)
            outcome_dicts.append(o_dict)
            leg_books[o.id] = (
                getattr(o, "current_yes_bid", None),
                getattr(o, "current_yes_ask", None),
            )
        market_dicts.append(m_dict)

    stat_prop_groups = detect_stat_prop_groups(market_dicts)
    playoff_groups = detect_playoff_progression_groups(market_dicts)
    threshold_groups = detect_threshold_groups(outcome_dicts)
    # UX-1052 item 2 — exact-score outcomes are a discrete distribution over
    # scorelines. `extract_threshold` now refuses them, so without this they
    # would simply vanish from the strip; with it they keep their card and gain
    # rung labels that are the actual outcomes ("2–3"), which is what Alex
    # asked for: "show the real scorelines or the real thresholds."
    exact_score_groups = detect_exact_score_groups(outcome_dicts)
    # UX-1052 item 3 — one tournament's placement questions are ONE grid.
    # Alex: five near-identical Omega European Masters cards (Winner / Top 5 /
    # Top 10 / Top 20 / Make the Cut) listing the same golfers — "group them
    # into a beautiful grid."
    placement_groups = detect_placement_groups(market_dicts)
    # #4153 — one Polymarket container group is ONE question, not one card per
    # member. Loaded here rather than detected from `market_dicts` because the
    # fold needs the group's whole membership; see `load_container_field_folds`.
    started = perf_counter()
    container_folds = await load_container_field_folds(db, market_dicts)
    folds_ms = (perf_counter() - started) * 1000

    grouped_market_ids = set()
    grouped_outcome_ids = set()
    feed_items = []

    # The fold goes FIRST so its members are already claimed when the ungrouped
    # pass runs: leaving them unclaimed would put the wall back underneath the
    # card built to replace it, which is the mistake the placement grid's own
    # "the grid CONSUMES its markets" note records.
    # Sport and category are the pool row's own, never invented: the strip and
    # its callers filter on them, and a made-up value would put a tennis card
    # under a soccer filter.
    #
    # THE POOL IS WHAT GETS CLAIMED, not the fold's own `market_ids`. Those come
    # from the membership query, which only returns members carrying a Yes leg —
    # so a member with no Yes leg would survive into the ungrouped pass and put
    # its group on a second card, which is the one thing this fix must make
    # impossible ("no group_id appears on more than one card", #4153).
    _pool_by_group: dict[str, dict] = {}
    for m in market_dicts:
        gid = m.get("group_id")
        if gid and str(gid) in container_folds:
            _pool_by_group.setdefault(str(gid), m)
            grouped_market_ids.add(m["id"])

    for group_id, fold in container_folds.items():
        for market_id in fold["market_ids"]:
            grouped_market_ids.add(market_id)
        entries = fold["entries"][:CONTAINER_FOLD_CARD_ROWS]
        representative = _pool_by_group.get(group_id, {})
        feed_items.append({
            # Deliberately `market`, not a new row type. `propStripAdmission`
            # fails closed on a type it does not know, so a fresh one would have
            # dropped every folded card instead of rendering it — the same trap
            # the exact-score ladders had to route around (UX-1052 item 2).
            "type": "market",
            "market": {
                # The LEADING MEMBER, not the parent. The card is a link, and
                # the parent field row is the one place these prices are wrong
                # (#4163: 0.000000 for an 83% leader), so a tap must not land
                # there. The leader's own market page says the same thing about
                # the same field and says it correctly.
                "id": entries[0]["market_id"],
                "name": fold["title"],
                "source": (fold["sources"] or [None])[0],
                "category": representative.get("category"),
                "sport": representative.get("sport"),
                "outcomes": [
                    {
                        "id": e["market_id"],
                        "name": e["name"],
                        "probability": e["probability"],
                        "american_odds": probability_to_american(e["probability"]),
                        "market_id": e["market_id"],
                        "market_name": fold["title"],
                        "group_id": group_id,
                        "source": e["source"],
                        "source_mark": e["source_mark"],
                    }
                    for e in entries
                ],
            },
        })

    for group_key, group_markets in stat_prop_groups.items():
        if len(group_markets) < 2:
            continue
        for gm in group_markets:
            grouped_market_ids.add(gm["id"])
        first = group_markets[0]
        feed_items.append({
            "type": "stat_prop",
            "group_key": group_key,
            "player_name": first.get("player_name", ""),
            "stat_category": first.get("stat_category", ""),
            "lines": [
                {
                    "id": gm["id"],
                    "name": gm["name"],
                    **_grouped_market_first_price(gm),
                    "threshold_value": gm.get("threshold_value", 0),
                    "threshold_direction": gm.get("threshold_direction", "above"),
                    "source": gm.get("source", ""),
                }
                for gm in group_markets
            ],
            "market_count": len(group_markets),
        })

    for group_key, group_markets in playoff_groups.items():
        if len(group_markets) < 2:
            continue
        for gm in group_markets:
            grouped_market_ids.add(gm["id"])
        first = group_markets[0]
        feed_items.append({
            "type": "playoff_progression",
            "group_key": group_key,
            "entity_name": first.get("team_name", ""),
            "stages": [
                {
                    "id": gm["id"],
                    "name": gm["name"],
                    "stage_name": gm.get("stage_name", ""),
                    "stage_order": gm.get("stage_order", 0),
                    **_grouped_market_first_price(gm),
                    "source": gm.get("source", ""),
                }
                for gm in group_markets
            ],
            "market_count": len(group_markets),
        })

    for tournament_key, grid in placement_groups.items():
        # The grid CONSUMES its markets: leaving them ungrouped would put the
        # five cards back underneath the thing built to replace them.
        for mid in grid["market_ids"]:
            grouped_market_ids.add(mid)
        feed_items.append({
            "type": "placement_grid",
            "group_key": f"placement:{tournament_key}",
            "title": grid["tournament"],
            "columns": grid["columns"],
            # The card shows a readable field and says how deep the real one is.
            "rows": grid["rows"][:PLACEMENT_GRID_FEED_ROWS],
            "row_total": grid["row_total"],
            "market_count": len(grid["market_ids"]),
            "sources": grid["sources"],
        })

    def _group_title(outcomes: list[dict], scope: str) -> str:
        # #1102: build a context-carrying title from the parent market name
        # (strip the specific numeric threshold, preserve case for the entity),
        # falling back to the shared stem for legacy/context-free groups.
        market_name = (outcomes[0].get("market_name") or "").strip()
        if market_name:
            title = re.sub(
                r"\$?\b[\d,]+(?:\.\d+)?\+?\b\s*(?:°[FCK]|%|points?|goals?|runs?|yards?)?",
                "",
                market_name,
            )
            title = re.sub(r"\s{2,}", " ", title).strip(" :–-·?")
            if not title:
                title = market_name
            return title
        return scope.replace("#", "").strip()

    for scope, outcomes in exact_score_groups.items():
        if len(outcomes) < 2:
            continue
        for o in outcomes:
            grouped_outcome_ids.add(o["id"])
        # #9844: the card CONSUMES its market, whether it ships or not. Left
        # ungrouped, the same scorelines came back lower in the strip as a
        # plain market card (Wrexham and Birmingham each shown twice on
        # 2026-09-30), and a withheld card would come back the same way.
        scope_market_ids = {o["market_id"] for o in outcomes}
        grouped_market_ids.update(scope_market_ids)
        field = [
            (o["probability"], *leg_books.get(o["id"], (None, None)))
            for m in market_dicts
            if m["id"] in scope_market_ids
            for o in m["outcomes"]
        ]
        if _exact_score_field_nobody_prices(field):
            continue
        feed_items.append({
            "type": "threshold",
            # UX-1052 item 2 — the discriminator the renderer reads. Kept
            # inside the `threshold` row type on purpose: the strip's
            # fail-closed admission (`propStripAdmission`) refuses any row type
            # it does not recognise, so a brand-new type would have silently
            # dropped every exact-score card instead of relabelling it.
            "kind": "exact_score",
            "group_key": f"exact_score:{scope}",
            "title": _group_title(outcomes, scope),
            "points": [
                {
                    "id": o["id"],
                    "name": o["name"],
                    "probability": o.get("probability"),
                    "source_mark": o["source_mark"],
                    # The rung label IS the outcome. No threshold is claimed.
                    "label": o["score_label"],
                    "threshold_value": 0,
                    "threshold_unit": "",
                    "threshold_direction": "exact",
                }
                for o in outcomes
            ],
            "outcome_count": len(outcomes),
        })

    for scope, outcomes in threshold_groups.items():
        if len(outcomes) < 2:
            continue
        for o in outcomes:
            grouped_outcome_ids.add(o["id"])
        # #10064: the ladder CONSUMES its markets, as the exact-score card does
        # (#9844). Claiming only the outcome ids let "Safiullin vs Cobolli:
        # Total Games" come back lower in the strip as a plain market card
        # with the same three numbers.
        grouped_market_ids.update(o["market_id"] for o in outcomes)
        feed_items.append({
            "type": "threshold",
            "kind": "threshold",
            "group_key": f"threshold:{scope}",
            "title": _group_title(outcomes, scope),
            "points": [
                {
                    "id": o["id"],
                    "name": o["name"],
                    "probability": o.get("probability"),
                    "source_mark": o["source_mark"],
                    "threshold_value": o.get("threshold_value", 0),
                    "threshold_unit": o.get("threshold_unit", ""),
                    "threshold_direction": o.get("threshold_direction", "above"),
                }
                for o in outcomes
            ],
            "outcome_count": len(outcomes),
        })

    # #2710 — DROP THE PRICELESS ONES BEFORE TRUNCATING, NOT AFTER.
    #
    # Alex, on mobile /sports: "every outcome is a dash … a card with no number
    # is not shown." A market whose outcomes are all unpriced (or absent
    # entirely) renders a full card reading "No outcomes available" or a column
    # of dashes. Measured on the served payload at the page's own limit of 20 on
    # 2026-09-03: 2 of 20 rows carried `outcomes: []`.
    #
    # The filter goes HERE, above the slice, because the slice is what makes it
    # worth doing: dropping these after `[:limit]` would leave the reader with
    # 18 cards, while dropping them before backfills the two slots from the
    # `limit * 5` rows already loaded. Same reason #2789 sorted above its own
    # truncation rather than below it.
    #
    # `status` is filtered to active/open at the top of this route, so there is
    # no settled arm to preserve here — an unpriced open market has nothing to
    # put on a card. (The Discover futures arm keeps a zero-outcome card when it
    # carries an authoritative result; that rule lives in
    # `contracts/feed_card_admission.json` and governs a different endpoint.)
    ungrouped = select_ungrouped_markets(market_dicts, grouped_market_ids, limit)

    for m in ungrouped:
        feed_items.append({
            "type": "market",
            "market": {
                "id": m["id"],
                "name": m["name"],
                "source": m["source"],
                "category": m.get("category"),
                "sport": m.get("sport"),
                # #2789: leader-first BEFORE the truncation. `FuturesMarket.outcomes`
                # declares no `order_by=`, so `m["outcomes"]` arrives in whatever order
                # the selectinload returned, and taking five off the front of that is a
                # uniform random sample the card then stamps `1 2 3 4 5` on. Measured on
                # the live /sports shape: 0 of 5 five-outcome cards led with their
                # favourite, and the 192-golfer Winner market shipped a top row of 0.09%
                # while the true leader (11.8%) was not on the card at all.
                "outcomes": leader_first_outcomes(m["outcomes"])[:5],
            },
        })

    # #10208 — lead with the current slate, one card per game, BEFORE the cut.
    feed_items = lead_with_slate(
        feed_items,
        slate_market_ids,
        slate_market_event,
        {o["id"]: o["market_id"] for o in outcome_dicts},
    )
    payload = {
        "feed": feed_items[:limit],
        # #4153: a folded container group is a GROUPED row that rides the
        # `market` type for the renderer's sake (see the fold above). Counting
        # it by its type would file it as ungrouped and understate the grouping
        # by exactly the thing this endpoint was just taught to do.
        "total_grouped": len(
            [f for f in feed_items if f["type"] != "market"]
        ) + len(container_folds),
        "total_ungrouped": len(ungrouped),
        "group_counts": {
            "stat_prop": len(stat_prop_groups),
            "playoff_progression": len(playoff_groups),
            "threshold": len(threshold_groups),
            "exact_score": len(exact_score_groups),
            "placement_grid": len(placement_groups),
            "container_field": len(container_folds),
        },
    }

    # An EMPTY feed must never become shared truth for 3 minutes — the same
    # contract the feed pre-warm enforces (Queue 283 / C80). A transient empty
    # read published here would be served to everyone until it expired, which is
    # strictly worse than the 1-second build it replaced.
    if payload["feed"]:
        await _publish_grouped_feed_cache(_cache_key, payload)

    response.headers["Server-Timing"] = (
        f"grouped-slate;dur={slate_ms:.1f}, grouped-pool;dur={pool_ms:.1f}, "
        f"grouped-parents;dur={parents_ms:.1f}, grouped-folds;dur={folds_ms:.1f}, "
        f"grouped-build;dur={(perf_counter() - build_started) * 1000:.1f}"
    )
    return payload


@router.get("/multi-history")
async def get_multi_market_history(
    market_ids: str = Query(..., description="Comma-separated market IDs to aggregate"),
    hours: int = Query(168, description="Hours of history (default 7 days)"),
    top_n: int = Query(10, description="Number of top outcomes to return (default 10, max 50)"),
    db: AsyncSession = Depends(get_db),
    history_range: Optional[str] = Query(None, alias="range", description=_FULL_RANGE_DOC),
):
    """
    Get aggregated historical odds across multiple markets (cross-source).

    Merges snapshots from multiple market IDs (e.g., Kalshi + Polymarket + Odds API
    for the same stage) into a single timeline. Outcomes are matched across markets
    by team_id or normalized name, and probabilities are averaged per time bucket.

    Returns the same shape as the single-market history endpoint for drop-in compatibility.
    """
    # Parse market IDs
    try:
        parsed_ids = [int(x.strip()) for x in market_ids.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(status_code=400, detail="market_ids must be comma-separated integers")

    if not parsed_ids:
        raise HTTPException(status_code=400, detail="At least one market_id is required")

    # Single market: delegate to the standard endpoint logic.
    #
    # EVERY PARAMETER RESOLVED, and `outcome_id`/`champion` are why this reads
    # verbose (#6838). A direct Python call gets the UNRESOLVED ``Query``
    # default object, which is not None and is TRUTHY, so `if outcome_id:` took
    # the single-outcome branch and filtered the chart to `[Query(...)]` — an id
    # no column can be compared against. Measured on production 2026-09-18:
    # `/api/futures/multi-history?market_ids=7&hours=168` **500s**, and a league
    # stage tab whose stage carries exactly one market is the reader who gets it
    # (this route is the ONLY path those tabs use). `champion` has carried a
    # defensive coercion inside the handler for the same reason; `outcome_id`
    # never did, and coercing there would hide the next caller's version of this
    # rather than fix this one.
    if len(parsed_ids) == 1:
        return await get_futures_history(
            parsed_ids[0],
            outcome_id=None,
            hours=hours,
            top_n=top_n,
            champion=None,
            db=db,
            history_range=history_range if wants_full_range(history_range) else None,
        )

    # Load all markets with their outcomes
    result = await db.execute(
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(FuturesMarket.id.in_(parsed_ids))
    )
    markets = list(result.scalars().unique().all())

    if not markets:
        raise HTTPException(status_code=404, detail="No markets found")

    # Use the first market for metadata
    primary_market = markets[0]

    # Merge outcomes across markets by team_id or normalized name
    # merge_key -> {name, outcome_ids: [int], current_probabilities: [float]}
    #
    # #6641 — one condition, one line, applied INSIDE the per-market loop so a
    # rung on market A can never justify dropping a leg on market B (the
    # helper's scoping rule). Converted alongside the file's other three chart
    # readers; leaving one of the four serving the leg is how the class
    # survived on `/probability-timeline` after the board was fixed.
    from app.utils.duplicate_condition_outcomes import drop_duplicate_legs

    merged_outcomes: dict[str, dict] = {}
    for market in markets:
        for outcome in drop_duplicate_legs(
            market.outcomes, lambda o: o.external_id
        ):
            merge_key = _progression_merge_key(outcome)
            if merge_key not in merged_outcomes:
                merged_outcomes[merge_key] = {
                    "name": outcome.name,
                    "outcome_ids": [],
                    "current_probabilities": [],
                    "changes_24h": [],
                }
            entry = merged_outcomes[merge_key]
            entry["outcome_ids"].append(outcome.id)
            if outcome.current_probability is not None:
                entry["current_probabilities"].append(float(outcome.current_probability))
            # #10248 D5 — `reader_change_24h`.
            chg = reader_change_24h(
                market, outcome.id, outcome.current_probability,
                outcome.probability_change_24h,
            )
            if chg is not None:
                entry["changes_24h"].append(float(chg))

    # Sort by average current probability to pick top N
    # Track merge_key alongside each entry for later lookup
    sorted_merged: list[tuple[str, dict]] = sorted(
        merged_outcomes.items(),
        key=lambda kv: mean(kv[1]["current_probabilities"]) if kv[1]["current_probabilities"] else 0,
        reverse=True,
    )

    capped_n = min(top_n, 50)
    top_entries = sorted_merged[:capped_n]

    # Only outcomes in `top_entries` are ever emitted in `outcomes` (`multi-history`
    # has no synthetic "Field" series), so snapshot and archive reads never need
    # non-top outcomes (#13573). `_multi_outcomes` / `_multi_field_ids` below still
    # span all markets so #5898 exclusive-field support filtering stays intact.
    all_outcome_ids = []
    for _, entry in top_entries:
        all_outcome_ids.extend(entry["outcome_ids"])
    _top_outcome_id_set = set(all_outcome_ids)

    if not all_outcome_ids:
        return {
            "market_id": primary_market.id,
            "market_name": primary_market.name,
            "hours": hours,
            "outcomes": [],
            "round_boundaries": None,
            "leaderboard": None,
        }

    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    # Fetch all snapshots
    snapshot_query = (
        select(FuturesOddsSnapshot)
        .where(
            FuturesOddsSnapshot.outcome_id.in_(all_outcome_ids),
            FuturesOddsSnapshot.captured_at >= cutoff,
        )
        .order_by(FuturesOddsSnapshot.captured_at)
    )
    snap_result = await db.execute(snapshot_query)
    _multi_rows = list(snap_result.scalars().all())
    # #683 — `range=full` reaches OUR captures' lifetime on the combined chart
    # too (`full_range_live`): a twin's old live capture is evidence the archive
    # must yield to, not an instant for it to fill. Prepended before the support
    # filter; the window then starts at the first capture and no tier runs.
    full_range = wants_full_range(history_range)
    older_live = None
    _live_window_start = cutoff
    _live_basis = ARCHIVE_BASIS_HOURS
    if full_range:
        older_live = await read_older_live(db, all_outcome_ids, before=cutoff)
        if older_live.rows:
            _multi_rows = older_live.rows + _multi_rows
            _live_window_start = older_live.first
            _live_basis = FULL_RANGE_BASIS_LIVE
    # #5898, and this endpoint is the sharper half of it. It merges outcomes
    # ACROSS source markets and averages every book's row at one timestamp into
    # one consensus point, so a refuted Polymarket row here does not just draw a
    # false line of its own — it pulls the blended line toward a number our own
    # ladder refuses to print. The filter keys on each row's own `bookmaker`
    # exactly so the honest contributors at that timestamp survive it.
    _multi_outcomes = [o for m in markets for o in m.outcomes]
    _multi_field_ids = _exclusive_field_outcome_ids(markets)
    snapshots = _drop_unsupported_snapshot_points(
        _multi_rows, _multi_outcomes, _multi_field_ids
    )

    # ── UX-1052 item 7 — THE SAME SPARSE-WINDOW WIDENING ITS SIBLING HAS ──
    #
    # Alex, on the MLB league page: the chart's "Division" tab says "Limited
    # price history available". Measured on production 2026-09-03, that claim
    # was an artefact of THIS endpoint, not of the data:
    #
    #   GET /api/futures/multi-history?market_ids=<13 division markets>&hours=168
    #       → 50 outcomes, 0 history points, every one
    #   GET /api/futures/199075/history?hours=168   (one of those 13)
    #       → 5,065 history points
    #
    # `get_futures_history` widens a sparse window (`_EXTEND_TIERS`: under 20
    # snapshots → 30 days, under 10 → 90 days) precisely because slowly-polled
    # futures carry only a handful of points in seven days. This path never
    # learned it, so the multi-market tabs — which are the ONLY way a league
    # page charts a stage — went dark while the single-market page charted the
    # very same market fine. Same tiers, same "only if it actually finds more"
    # rule, so a genuinely empty stage still reports empty.
    if not full_range and len(snapshots) < _EXTEND_TIERS[0][0]:
        for threshold, extended_hours in _EXTEND_TIERS:
            if len(snapshots) >= threshold or extended_hours <= hours:
                continue
            ext_result = await db.execute(
                select(FuturesOddsSnapshot)
                .where(
                    FuturesOddsSnapshot.outcome_id.in_(all_outcome_ids),
                    FuturesOddsSnapshot.captured_at
                    >= datetime.now(timezone.utc) - timedelta(hours=extended_hours),
                )
                .order_by(FuturesOddsSnapshot.captured_at)
            )
            extended = _drop_unsupported_snapshot_points(
                list(ext_result.scalars().all()), _multi_outcomes, _multi_field_ids
            )
            if len(extended) > len(snapshots):
                snapshots = extended
                hours = extended_hours
                _live_window_start = datetime.now(timezone.utc) - timedelta(hours=hours)

    # Build outcome_id -> merge_key lookup (scoped to served `top_entries`)
    oid_to_merge_key: dict[int, str] = {}
    for mk, entry in top_entries:
        for oid in entry["outcome_ids"]:
            oid_to_merge_key[oid] = mk

    # #683 — THE COMBINED CHART'S ARCHIVE ARM. The web evolution view asks this
    # route whenever more than one market is active, so the archive must reach
    # it here and not only through the single-id delegation above. Only the
    # Kalshi markets' outcomes are asked. An interval holding a live capture of
    # the SAME outcome is withheld (live wins actual overlap only), and a merged
    # instant that already holds any live value keeps it: the archive fills the
    # instants live data never reached and is never averaged into a capture.
    _kalshi_ids = [
        o.id
        for m in markets
        if m.source == "kalshi"
        for o in m.outcomes
        if o.id in _top_outcome_id_set
    ]
    archive = await load_archive_history(
        db,
        SimpleNamespace(source="kalshi" if _kalshi_ids else None, id=primary_market.id),
        _kalshi_ids,
        since=datetime.now(timezone.utc) - timedelta(hours=max(hours, _EXTEND_TIERS[-1][1])),
        full_range=full_range,
    )
    # `range=full` with a thinned live read: a capture the bound skipped claims
    # the interval it actually sits in, asked of the store (`full_range_live`
    # rule 4), and nothing else; one admission could not decide is withheld
    # UNKNOWN, never counted as live's (rule 5).
    _multi_claims, _multi_unknown = snapshots, []
    if older_live is not None:
        _multi_claims, _multi_unknown = await older_live.archive_claims(
            db, archive, snapshots, _kalshi_ids,
            supported=_support_filter(_multi_outcomes, _multi_field_ids),
        )
    _archive_by_outcome = archive.served(
        ARCHIVE_LIFETIME_FLOOR if full_range else _live_window_start,
        claims=_multi_claims,
        outcome_ids=_kalshi_ids,
        unresolved=_multi_unknown,
    )

    # Group snapshots: merge_key -> captured_at -> [probabilities]
    # This naturally averages across sources since different outcome_ids
    # from different source markets map to the same merge_key
    merged_time_groups: dict[str, dict[datetime, list[float]]] = defaultdict(
        lambda: defaultdict(list)
    )

    for snap in snapshots:
        if snap.probability is not None:
            mk = oid_to_merge_key.get(snap.outcome_id)
            if mk is None:
                continue
            merged_time_groups[mk][snap.captured_at].append(float(snap.probability))

    _served_merge_keys = {mk for mk, _ in top_entries}
    # #683, CERT-4139 — a thinned Full read may have skipped the capture that
    # holds a merged instant, and it may be ANOTHER source's outcome on the same
    # question (a Polymarket twin at the Kalshi archive's close). Each archive
    # close not already held is asked of the store for every outcome merged into
    # its question: a skipped capture that would draw keeps the instant live.
    # Any sibling HOLDING decides it; failing that, any sibling admission could
    # not decide leaves the seat UNKNOWN — undrawn, and counted as such.
    _seat_state: dict[tuple[str, datetime], str] = {}
    if older_live is not None and older_live.thinned and _archive_by_outcome:
        _merge_oids: dict[str, list[int]] = defaultdict(list)
        for oid, mk in oid_to_merge_key.items():
            _merge_oids[mk].append(oid)
        _seats = sorted({
            (mk, row.captured_at, sibling)
            for oid, rows in _archive_by_outcome.items()
            if (mk := oid_to_merge_key.get(oid)) is not None
            for row in rows
            if row.captured_at not in merged_time_groups.get(mk, {})
            for sibling in _merge_oids[mk]
        }, key=lambda seat: (seat[0], seat[1], seat[2]))
        _held = await older_live.instant_claims(
            db, [(sibling, at, at) for _mk, at, sibling in _seats],
            supported=_support_filter(_multi_outcomes, _multi_field_ids),
        )
        for (mk, at, _s), state in zip(_seats, _held):
            if state == SEAT_HELD or (state and (mk, at) not in _seat_state):
                _seat_state[(mk, at)] = state
    merged_archive: dict[str, dict] = defaultdict(dict)
    _unknown_seats: set[tuple[str, datetime]] = set()
    for oid, rows in _archive_by_outcome.items():
        mk = oid_to_merge_key.get(oid)
        if mk is None:
            continue
        for row in rows:
            if row.captured_at in merged_time_groups.get(mk, {}):
                continue  # a live value already speaks for this instant
            seat = _seat_state.get((mk, row.captured_at))
            if seat == SEAT_HELD:
                continue  # ...and so does one the thinned read skipped
            if seat == SEAT_UNKNOWN:
                # One drawn point per seat, so one withheld interval per seat.
                if (mk, row.captured_at) not in _unknown_seats:
                    _unknown_seats.add((mk, row.captured_at))
                    archive.withhold_unresolved(row)
                continue
            merged_archive[mk].setdefault(row.captured_at, row)
    archive_rows_served: list = []

    # Build aggregated history per merged outcome
    outcome_history_list = []

    for mk, entry in top_entries:
        synthetic_id = entry["outcome_ids"][0]
        time_groups = merged_time_groups.get(mk, {})

        history = []
        for captured_at in sorted(time_groups.keys()):
            probs = time_groups[captured_at]
            avg_prob = mean(probs)
            history.append({
                "timestamp": captured_at.isoformat(),
                "probability": avg_prob,
                "american_odds": probability_to_american(avg_prob) if avg_prob > 0 else None,
                "bookmaker": "consensus",
            })
        if merged_archive.get(mk):
            for row in merged_archive[mk].values():
                history.append(archive_history_point(row))
                archive_rows_served.append(row)
            history.sort(key=lambda pt: _parse_stamp(pt["timestamp"]))

        elim = _detect_elimination(history)
        outcome_history_list.append({
            "outcome_id": synthetic_id,
            "name": entry["name"],
            "history": history,
            "eliminated": elim["eliminated"],
            "eliminated_at": elim["eliminated_at"],
        })

    # Round boundaries from primary market
    explicit_boundaries = _derive_round_boundaries(primary_market.market_metadata)
    round_boundaries = _detect_round_boundaries_from_eliminations(
        {oh["outcome_id"]: oh for oh in outcome_history_list}, explicit_boundaries
    )

    return {
        "market_id": primary_market.id,
        "market_name": primary_market.name,
        "hours": hours,
        "outcomes": outcome_history_list,
        "round_boundaries": round_boundaries,
        "leaderboard": (primary_market.market_metadata or {}).get("leaderboard"),
        # #683 — additive, and only when the archive store answered.
        **(
            {"archive_history": archive.describe(archive_rows_served)}
            if archive.state not in ("not_applicable", "absent")
            else {}
        ),
        # #683 — additive, and only when the reader asked for the whole history.
        **(
            {"history_range": archive.range_block(
                _live_window_start,
                archive_rows_served,
                [oid for oid in _kalshi_ids if oid_to_merge_key.get(oid) in _served_merge_keys],
                live_basis=_live_basis,
                live_thinned=bool(older_live and older_live.thinned),
            )}
            if full_range
            else {}
        ),
    }


def _exclusive_field_outcome_ids(markets) -> set[int]:
    """Outcome ids belonging to markets the classifier PROVED are single-winner fields.

    #6846's chart arm needs the field verdict per POINT, and a snapshot row knows
    only its ``outcome_id`` — so the market-level verdict is resolved to a set of
    outcome ids once, by the caller that still has the markets in hand, and the
    filter below does a set membership test per row.

    Accepts one market or many: ``/multi-history`` and the league timeline chart
    several markets at once, and each is judged on its OWN shape, so a proved
    field's legs are screened while a sibling binary's are not. Fails closed on a
    market missing either column (``getattr``), which serves the point.
    """
    ids: set[int] = set()
    for market in markets:
        if market is None:
            continue
        if market_is_proved_exclusive_field(
            getattr(market, "market_type", None),
            getattr(market, "market_metadata", None),
        ):
            ids.update(o.id for o in getattr(market, "outcomes", ()) or ())
    return ids


def _support_filter(outcomes, exclusive_field_outcome_ids: set | None = None):
    """``_drop_unsupported_snapshot_points`` bound to one chart's outcomes (#683).

    For capture rows a helper fetches on the route's behalf — a thinned Full
    read's skipped captures (``full_range_live`` rule 4) — so a capture the
    chart would refuse to draw never claims an archive interval or venue point
    either. The same rule, never a second copy of it.
    """
    return lambda rows: _drop_unsupported_snapshot_points(
        rows, outcomes, exclusive_field_outcome_ids
    )


def _project_thin_history_reads(
    market, snapshots: list, *, now: datetime | None = None
) -> tuple[list, set[int]]:
    """A volatile outcome's chart uses dated trades across its visible window."""
    source = getattr(market, "source", None)
    if source not in MIDPOINT_TRADE_SOURCES:
        return snapshots, set()
    selected = marked_trade_outcome_ids(market)
    if getattr(market, "status", None) in {"open", "active"}:
        now = now or datetime.now(timezone.utc)
        selected |= volatile_outcomes(snapshots, venue=source, since=now - SWING_WINDOW, through=now)
    if not selected:
        return snapshots, selected
    return [row for row in snapshots if row.outcome_id not in selected], selected


def _without_unproved_thin_venue_quotes(rows: list, thin_outcomes: set[int]) -> list:
    """Keep trades on trade-backed series and the usual readings elsewhere."""
    return [
        row for row in rows
        if (row.outcome_id in thin_outcomes) == (getattr(row, "tier", None) == TRADE_EXECUTION_TIER)
    ]


def _drop_unsupported_snapshot_points(
    snapshots: list, outcomes, exclusive_field_outcome_ids: set | None = None
) -> list:
    """Remove the chart points whose own row says nothing supported that price (#5898).

    THE LADDER AND THE CHART MUST NOT DISAGREE. ``/api/futures/{id}`` withholds an
    outcome's price when no book and no trade supports it (#5611), when the
    venue's newest trade refutes the midpoint (#5876), or when the price is the
    midpoint of a book with nothing in it (#6757). Until this filter existed
    the chart above that ladder still plotted the refused value as the series'
    last point, so a reader who ticked a row displaying ``—`` was shown the number
    the table had just declined to state.

    PER POINT, NOT PER SERIES, and that is the whole design. These series are
    mixtures: Ceará's 812 served points on 8641774 split 537 honest (0.0045–0.1025,
    agreeing with a ~0.002 trade) against 275 fabricated (0.1025–0.4930), and the
    fabricated ones bunch at the right-hand edge. Withholding the series would
    delete a real curve to remove a false tail; withholding the point leaves the
    curve and takes the tail. Measured on production 2026-09-13 20:51Z.

    NO EXTRA QUERY. Every column the predicate reads is already on the snapshot
    rows the handler fetched, and the grade is already on the outcomes it loaded,
    so this is one pass over data in hand — the reason it can sit on two endpoints
    without a latency argument.

    AN OUTCOME WE DID NOT LOAD IS LEFT ALONE. ``snapshot_price_is_unsupported``
    treats a null ``resolution_source`` as "ungraded, therefore a candidate", so
    defaulting an unknown outcome to ``None`` would make ignorance a reason to
    drop a reader's point. Unknown ids keep every point instead; the callers below
    always load the outcomes whose ids they queried, so this is a guard against a
    future caller, not a live branch.
    """
    # #6532: the verdict rides along with the grade because the third arm needs
    # BOTH — a graded winner keeps every point whatever its stale book says, and
    # only an affirmative loser is asked the question at all. One dict, so an
    # outcome we did not load still fails the `in` test above and keeps its points.
    grades = {
        o.id: (
            o.resolution_source,
            o.is_winner,
            row_carries_a_verdict(o.resolution_source),
            o.id in (exclusive_field_outcome_ids or ()),
        )
        for o in outcomes
    }
    row_verdict_cache: dict[tuple, bool] = {}
    kept = []
    _pt_cls = FoldedSnapshotPoint
    for snapshot in snapshots:
        grade = grades.get(snapshot.outcome_id)
        if grade is not None:
            if type(snapshot) is _pt_cls:
                bid_f = snapshot.yes_bid
                ask_f = snapshot.yes_ask
                lp_f = snapshot.last_price
                if bid_f is not None or ask_f is not None or lp_f is not None:
                    resolution_source, is_winner, carries_verdict, in_exclusive_field = grade
                    bm = snapshot.bookmaker
                    prob_f = snapshot.probability
                    cache_key = (
                        snapshot.outcome_id,
                        bm,
                        prob_f,
                        bid_f,
                        ask_f,
                        lp_f,
                    )
                    refused = row_verdict_cache.get(cache_key)
                    if refused is None:
                        refused = (
                            not carries_verdict
                            and is_empty_book_midpoint(prob_f, bid_f, ask_f)
                        ) or snapshot_price_is_unsupported(
                            bm,
                            resolution_source,
                            prob_f,
                            bid_f,
                            ask_f,
                            lp_f,
                            is_winner=is_winner,
                            in_exclusive_field=in_exclusive_field,
                        )
                        row_verdict_cache[cache_key] = refused
                    if refused:
                        continue
            else:
                yes_bid = getattr(snapshot, "yes_bid", None)
                yes_ask = getattr(snapshot, "yes_ask", None)
                last_price = getattr(snapshot, "last_price", None)
                # When orderbook quotes and last trade are all absent, neither empty-book
                # nor unsupported/refuted predicates can trigger (#14074).
                if yes_bid is not None or yes_ask is not None or last_price is not None:
                    resolution_source, is_winner, carries_verdict, in_exclusive_field = grade
                    bm = snapshot.bookmaker
                    prob_f = _as_float(snapshot.probability)
                    bid_f = _as_float(yes_bid)
                    ask_f = _as_float(yes_ask)
                    lp_f = _as_float(last_price)
                    if bid_f is not None or ask_f is not None or lp_f is not None:
                        cache_key = (
                            snapshot.outcome_id,
                            bm,
                            prob_f,
                            bid_f,
                            ask_f,
                            lp_f,
                        )
                        refused = row_verdict_cache.get(cache_key)
                        if refused is None:
                            refused = (
                                not carries_verdict
                                and is_empty_book_midpoint(prob_f, bid_f, ask_f)
                            ) or snapshot_price_is_unsupported(
                                bm,
                                resolution_source,
                                prob_f,
                                bid_f,
                                ask_f,
                                lp_f,
                                is_winner=is_winner,
                                in_exclusive_field=in_exclusive_field,
                            )
                            row_verdict_cache[cache_key] = refused
                        if refused:
                            continue
        kept.append(snapshot)
    return kept


async def _unsupported_price_outcome_ids(
    db: AsyncSession,
    market: FuturesMarket,
    *,
    exclude_ids: set[int] | frozenset[int] = frozenset(),
) -> set[int]:
    """Which of this market's outcomes serve a price no book and no trade supports.

    #5611. The screen is done on the outcome rows first — source, grade, bid and
    ask are all in memory — so a market with no candidate outcomes costs NOTHING
    here and never reaches the snapshot table. Measured on production
    2026-09-13, only 47 open Kalshi markets hold a leg this can fire on.

    The trade read is scoped to Kalshi's own snapshots, matching
    ``lone_ask_on_empty_book_sql``, which carries the same bookmaker term and
    says why: this is Kalshi's price policy and Polymarket's rule for these
    columns is a different one (gotcha #19). It rides
    ``ix_futures_odds_snapshots_outcome_bookmaker_captured``.

    Absence fails OPEN. An outcome with no Kalshi snapshot is left exactly as it
    is served today — see ``price_is_unsupported`` for why "we never looked" and
    "we looked and it never traded" may not be collapsed into one answer.

    #6846 WIDENS THE SCREEN FOR ONE CLASS OF MARKET AND NOTHING ELSE. The shape
    verdict is read ONCE per market, not once per leg — it is a property of the
    market — and when the classifier PROVES a single-winner partition the
    ask-only bound is dropped for every leg of it. Measured on production
    2026-09-18: of 21,274 proved exclusive Kalshi fields, 654 hold a leg this
    widening fires on; 548 of those 654 already sum above 100%, 49 seat an
    ask-only leg above their best two-sided book, and the touched fields sum to
    a mean of 1.97. It fires on distortion, not on breadth.

    TWENTY OF THE 654 LOSE EVERY PRICED LEG, and that is the correct outcome
    rather than a cost to be engineered around: a field whose only priced legs
    are all untaken offers has no price discovery to show, and Alex's standing
    rule is that a number which cannot be shown honestly leaves the space empty.
    The legs keep their names, exactly as the 33 never-priced legs on the
    specimen market already render.
    """
    candidates = [o for o in _unsupported_price_candidates(market) if o.id not in exclude_ids]
    if not candidates:
        return set()
    latest_trade = await _newest_kalshi_trades(db, [o.id for o in candidates])
    return _unsupported_price_verdicts(market, candidates, latest_trade)


_CANONICAL_UNSUPPORTED_PRICE_OUTCOME_IDS = _unsupported_price_outcome_ids


async def _refuted_midpoint_outcome_ids(
    db: AsyncSession,
    market: FuturesMarket,
    *,
    exclude_ids: set[int] | frozenset[int] = frozenset(),
) -> set[int]:
    """Which of this market's outcomes serve a midpoint the newest trade refutes.

    #5876, the Polymarket sibling of ``_unsupported_price_outcome_ids``. Same
    two-step shape for the same reason: the fabricated-midpoint screen is done on
    the outcome rows first, so a market holding no candidate costs nothing here
    and never reaches the snapshot table.

    THE NEWEST SNAPSHOT, NOT THE BEST ONE, AND THAT IS THE WHOLE RULE. An
    aggregate over an outcome's history reads its liquid past: ``max(last_price)``
    across market 8641774's 2,386 snapshots per outcome returns 0.92–0.96 and
    would spare every leg on the page, while the newest rows read 0.0040. So the
    LATERAL takes one row per outcome, ordered by ``captured_at`` — it rides
    ``ix_futures_odds_snapshots_outcome_bookmaker_captured``, the same index the
    Kalshi arm uses, one seek per candidate.

    Ties on ``captured_at`` resolve to the trade CLOSEST to the served price,
    which is the fail-open direction: if two snapshots share a microsecond, the
    one most likely to support what we print is the one that gets to speak.

    🔴 THE BOOKMAKER IS READ OFF THE MARKET, NOT HARDCODED (#7222), AND THIS LINE
    IS THE WHOLE REASON THE KALSHI HALF OF THE PREDICATE WOULD OTHERWISE BE INERT.
    Both queries below named ``POLYMARKET_BOOKMAKER`` literally, so widening
    ``needs_trade_disconfirmation`` to Kalshi would have produced Kalshi candidates
    and then looked for their trades in Polymarket's snapshots, found none, and
    served every one of them unchanged — a fix that passes its unit tests and
    changes nothing a reader sees. The screen and the read now take their venue
    from the same place, and ``MIDPOINT_TRADE_SOURCES`` is the membership test both
    sides share, so a third venue cannot be added to one half alone.
    """
    venue = (market.source or "").strip().lower()
    if venue not in MIDPOINT_TRADE_SOURCES:
        return set()

    candidates = [o for o in _refuted_midpoint_candidates(market) if o.id not in exclude_ids]
    if not candidates:
        return set()
    rows = await _newest_venue_trade_rows(db, venue, [o.id for o in candidates])
    latest_trade = _closest_trade_by_outcome(candidates, rows)
    return _refuted_midpoint_verdicts(market, candidates, latest_trade)


_CANONICAL_REFUTED_MIDPOINT_OUTCOME_IDS = _refuted_midpoint_outcome_ids


async def _game_container_leg_sides(
    db: AsyncSession, market: FuturesMarket
) -> dict[str, str]:
    """``{leg external id: the side its price is}`` for a Polymarket game container (#8664).

    WHAT A READER SAW. ``/futures/62357974`` at 390px, 2026-09-25 20:26Z —
    "Counter-Strike: Infinite vs SAW (BO3)". The hero read **"100%  Map 1 Rounds
    Handicap: SAW (-3.5) vs Infinite (+3.5)"** and All Outcomes listed thirteen
    questions as answers: "Match Winner <1%", "Map 2 Winner <1%", "O/U 2.5 Games
    <1%". "Match Winner <1%" is Infinite at <1%. SAW was at 99.95% on the real
    Match Winner row, 62357977.

    The board is the event row of a non-negRisk Polymarket event. The parent
    writer (``tasks/polymarket._parent_outcome_data``) gives it one leg per
    sub-market, priced at Gamma's ``outcome_prices[0]`` and named after the
    sub-market's question. The sub-market is also its own row on the group, and
    the decomposed writer stores ``outcome_prices[0]``'s side as
    ``{condition_id}_yes`` with the venue's side name (``_sub_market_side_label``
    index 0). Measured on the specimen: all 13 legs equal their sibling's ``_yes``
    price exactly. So each leg's side is read by ID, never by row order. Row order
    is an insertion-order bet that a third of Polymarket markets lose.

    The board test is #8669's, imported and not re-spelled: a non-exclusive
    Polymarket group row whose EVERY leg is another row on its group
    (`_search_container_parents_among`). A leg is labelled only when its sibling
    names exactly two sides, neither Yes/No (`_outcomes_name_two_sides`). For a
    Yes/No sub-market the question IS the true label of its YES price ("Will T1
    make the playoffs?"), and that leg is left alone.

    Display-only. Prices, ids, ranks and history are untouched. Linked and
    unlinked containers are handled alike: the label is true either way, and
    search withholding (#8375/#8669) was the only place where linkage mattered.
    """
    # events.py imports this module at load time, so the reverse import is lazy.
    from app.routes.events import (
        _outcomes_name_two_sides,
        _search_container_parents_among,
        _search_leg_copy_board_legs,
    )

    # A row with no group is no container. Read with getattr because the thin
    # serializer fixtures across the suite carry no `group_id` at all.
    if not getattr(market, "group_id", None):
        return {}
    board = _search_leg_copy_board_legs(market)
    if board is None:
        return {}
    group_id, legs = board
    rows = (
        await db.execute(
            select(
                FuturesMarket.id,
                FuturesMarket.external_id,
                FuturesOutcome.external_id,
                FuturesOutcome.name,
            )
            .join(FuturesOutcome, FuturesOutcome.market_id == FuturesMarket.id)
            .where(
                FuturesMarket.source == "polymarket",
                FuturesMarket.group_id == group_id,
                FuturesMarket.external_id.in_(legs),
            )
        )
    ).all()
    sides_by_sibling: dict[tuple[int, str], dict[str, str]] = {}
    for sibling_id, sibling_external, side_external, side_name in rows:
        sides_by_sibling.setdefault((sibling_id, sibling_external), {})[
            side_external
        ] = side_name
    if market.id not in _search_container_parents_among(
        {market.id: board},
        [(sid, group_id, ext) for sid, ext in sides_by_sibling],
    ):
        return {}
    return {
        ext: sides[f"{ext}_yes"].strip()
        for (sid, ext), sides in sides_by_sibling.items()
        if f"{ext}_yes" in sides
        and _outcomes_name_two_sides(list(sides.values()))
    }


async def _game_container_lead_leg(
    db: AsyncSession, market: FuturesMarket, leg_sides: dict[str, str]
) -> str | None:
    """The external id of a game container's match-winner leg, or ``None`` (#8892).

    WHAT A READER SAW. ``/futures/61778284`` at 390px, 2026-09-26 18:49Z — "LoL:
    Cloud9 vs Team Liquid (BO5)". The hero read **"71% Over — O/U 3.5 Games"**.
    The number that answers the title, "Cloud9 — Match Winner 36%", was row 6.
    Every client heroes the highest-priced outcome. On a container the legs are
    answers to DIFFERENT questions, so the highest one is just the most lopsided.

    ``leg_sides`` is `_game_container_leg_sides`'s map, so this reads only a board
    that has already passed #8669's container test, and only its two-sided legs.
    The leg is typed by its sibling row's stored understanding (#5273), never by
    its title. A leg leads only when that understanding is a full-contest
    ``moneyline`` AND the venue's own ``sportsMarketType`` CORROBORATES it.
    Measured on the specimen: "Game 1/2/3 Winner" also classify as moneyline, but
    the venue says ``child_moneyline``, so they are CONTRADICTED. An UNCONFIRMED
    per-game winner would otherwise tie the real one. Exactly one such leg leads.
    None, or more than one, means ``None``, and the client keeps its own rule.
    """
    if not leg_sides:
        return None
    from app.utils.content_understanding import (
        CORROBORATED,
        FULL_CONTEST_WINNER_CLASS,
        understanding_from_metadata,
    )

    rows = (
        await db.execute(
            select(FuturesMarket.external_id, FuturesMarket.market_metadata).where(
                FuturesMarket.source == "polymarket",
                FuturesMarket.group_id == market.group_id,
                FuturesMarket.id != market.id,
                FuturesMarket.external_id.in_(list(leg_sides)),
            )
        )
    ).all()
    winners = set()
    for external_id, metadata in rows:
        understanding = understanding_from_metadata(metadata)
        if (
            understanding
            and understanding.get("semantic_type") == FULL_CONTEST_WINNER_CLASS
            and understanding.get("agreement") == CORROBORATED
        ):
            winners.add(external_id)
    return winners.pop() if len(winners) == 1 else None


def _leg_side_label(side: str, question: str) -> str:
    """The side first, then the question it answers: ``Infinite — Match Winner``.

    Side first because the rows truncate at phone width. "Map 1 Rounds Handicap:
    SAW (-3.5) vs Infinite (+3.5)" already fills a 390px row, so a side written
    after it is the half the reader never sees."""
    return f"{side} — {question}"


async def _withheld_price_outcome_ids(
    db: AsyncSession,
    market: FuturesMarket,
) -> set[int]:
    """Every outcome of this market whose served probability is refused.

    #6993. THE ARMS WERE ALREADY COMPOSED — in the body of
    :func:`get_futures_market`, where only that route could reach them. The group
    route serves the SAME market's prices and never asked, so one page carried both
    answers at once.

    WHAT A READER SAW. ``/futures/109485`` — "How low will the Nasdaq-100 get in
    2026?" — drew the ``# OR BELOW`` ladder rung **``≤ 24800  100%``** with a full
    green bar, while the "All Outcomes" table BELOW IT ON THE SAME SCREEN folded
    that identical outcome (id ``1597367``) away into "More outcomes (1)" because
    its price is withheld. Detail served ``probability: None`` for the leg; the
    group payload served ``1.0`` for it in the same minute. The ladder is the only
    ladder that draws for a threshold-shaped market — ``ownLadderRungs`` returns
    ``[]`` whenever ``thresholdEntries`` is non-empty — so on exactly this class of
    market the withhold was not merely duplicated, it was BYPASSED.

    ONE HELPER, NOT A FIFTH SPELLING. This is the #6960 lesson applied before the
    second copy exists rather than after: the four arms hang from one hook, so a
    route that serves a price cannot accidentally serve the refused one. Adding an
    arm here reaches every caller, which is the property the in-line union did not
    have.
    """
    # Evaluate the three zero-DB per-leg arms first so snapshot lookups skip legs
    # already guaranteed withheld before field-level survivor checks run.
    ids = _book_refuted_outcome_ids(market)
    ids |= _empty_book_outcome_ids(market)
    ids |= futures_price_screen.zero_bid_outcome_ids(market)
    trade_read = await load_thin_midpoint_trades(db, [market])
    trades = trade_read.points
    ids.difference_update(trades)
    ids.update(oid for oid, price in trades.items() if price is None)
    if _unsupported_price_outcome_ids is _CANONICAL_UNSUPPORTED_PRICE_OUTCOME_IDS:
        ids |= await _unsupported_price_outcome_ids(db, market, exclude_ids=ids | trades.keys())
    else:
        ids |= await _unsupported_price_outcome_ids(db, market)
    if _refuted_midpoint_outcome_ids is _CANONICAL_REFUTED_MIDPOINT_OUTCOME_IDS:
        ids |= await _refuted_midpoint_outcome_ids(db, market, exclude_ids=ids | trades.keys())
    else:
        ids |= await _refuted_midpoint_outcome_ids(db, market)
    # Read the remaining outcomes rather than the stored rows: the gate is a
    # fact about the column a reader is actually shown. See the arm's docstring.
    prices = trade_read.for_market(market, ids) if trades else None
    view = project_dated_trade_market(market, prices)
    ids |= _unlocated_in_broken_field_outcome_ids(view, ids) - trades.keys()
    # #8265, after every other arm for the same reason: its ceiling is read from
    # the legs a reader is actually shown.
    ids |= _unsupported_head_outcome_ids(view, ids) - trades.keys()
    if prices is not None:
        prices.update(ids)
        return prices
    return ids


async def _trade_supported_market_prices(
    db: AsyncSession, market: FuturesMarket
) -> set[int]:
    """Ask for the usual refill when a served market has dated trades."""
    prices = await _withheld_price_outcome_ids(db, market)
    if isinstance(prices, futures_price_screen.MarketPriceScreen) and prices.refresh:
        request_served_trade_refreshes({int(market.id): prices.refresh})
    return prices


@router.get("/{market_id}")
async def get_futures_market_cached(
    market_id: int,
    db: AsyncSession = Depends(get_db),
    representation: str = Query(
        REPRESENTATION_SOURCE,
        description=(
            "`source` (default) serves this market row alone. `verified_title` "
            "(#9387) serves one current number per outcome across every venue "
            "that provably asks the same title question, or source mode when "
            "that cannot be proved."
        ),
    ),
    fresh: bool = False,
):
    """Cached HTTP entry for ``GET /api/futures/{market_id}`` (<= 15 s, singleflight)."""
    return await _futures_page_cache.serve_cached_or_build(
        key=_futures_page_cache.detail_key(market_id, representation),
        fresh=fresh,
        build=lambda: get_futures_market(
            market_id=market_id,
            db=db,
            representation=representation,
        ),
        ttl_for=_futures_page_cache.detail_ttl,
    )


async def get_futures_market(
    market_id: int,
    db: AsyncSession = Depends(get_db),
    representation: str = Query(
        REPRESENTATION_SOURCE,
        description=(
            "`source` (default) serves this market row alone. `verified_title` "
            "(#9387) serves one current number per outcome across every venue "
            "that provably asks the same title question, or source mode when "
            "that cannot be proved."
        ),
    ),
):
    """
    Get detailed information about a specific futures market.

    Returns all outcomes with current and opening odds.
    """
    from app.utils.outcome_display import mark_independent_one_cent_kalshi_bounds

    if representation == REPRESENTATION_VERIFIED_TITLE:
        # #9387: identity and quotes in ONE statement — see the helper.
        result = await db.execute(
            _verified_title_market_stmt().where(FuturesMarket.id == market_id)
        )
        market = result.unique().scalar_one_or_none()
    else:
        result = await db.execute(
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.sport))
            .options(selectinload(FuturesMarket.outcomes))
            .where(FuturesMarket.id == market_id)
        )
        market = result.scalar_one_or_none()

    if not market:
        raise HTTPException(status_code=404, detail="Market not found")

    nominee_field = (await grammy_nominee_fields(db, [market])).get(market.id)
    requested_id = market_id
    legacy_market = (
        market if nominee_field is not None else await grammy_pre_nomination_board(db, market)
    )
    if nominee_field is not None:
        market = nominee_field
        market_id = market.id
    if is_grammy_general_field_market(market):
        representation = REPRESENTATION_SOURCE

    # The provenance half — which books contributed, and their latest price per
    # outcome — is the whole cost of this endpoint and it is the only half that
    # is cached. `market` and its outcomes were just read fresh above and are
    # formatted below from those rows, so the hero and the outcome ladder cannot
    # be served stale by this cache: they were never in it.
    outcome_ids = [o.id for o in market.outcomes]
    bookmakers = []
    source_breakdown = []
    if outcome_ids:
        bookmakers, source_breakdown = await _load_market_sources(
            db, market_id, outcome_ids
        )

    # Two venues, two price rules, plus one that belongs to neither — ONE set of
    # withheld ids. The first three arms are mutually exclusive by construction,
    # each screening on `market.source`, so their union was a union of disjoint
    # sets and never a precedence question. They stay separate functions because
    # the rules are genuinely different (gotcha #19): Kalshi's asks whether
    # anything supports the price at all, Polymarket's asks whether the newest
    # trade refutes it.
    #
    # #6757's arm BREAKS THAT DISJOINTNESS, DELIBERATELY, so the sentence above is
    # corrected here rather than left to rot. An empty book is an empty book at
    # either venue, so this one screens on no source at all and can name a row one
    # of the others has already named. Nothing downstream has to care: this is a
    # union of ids, an overlap is absorbed by definition, and `prices_withheld`
    # counts ROWS rather than reasons. What it is not is a fourth spelling of the
    # same rule — it is the single predicate three other read surfaces already
    # call, asked on this route for the first time.
    #
    # #6993 lifted this union into `_withheld_price_outcome_ids` so the group
    # route serves the same refusal. The composition is unchanged; it just has a
    # name now, and a second caller.
    unsupported_price_ids = await _trade_supported_market_prices(db, market)

    # #8011: the one reader surface that heroes a single number, so the one that
    # has to answer "is anybody still observing this board". The fleet stamp is
    # read here rather than inside the formatter because the formatter is sync
    # and holds no session — the same split `unsupported_price_ids` already uses
    # one line up, for the same reason.
    # #8664 page half: a game container's legs name their side.
    leg_sides = await _game_container_leg_sides(db, market)
    detail = _format_market_detail(
        market,
        bookmakers,
        unsupported_price_ids,
        unsupported_opening_ids=await load_unsupported_opening_ids(
            db, market.outcomes, {market.id: market}
        ),
        fleet_newest_observation=await _fleet_newest_observation(db, market),
        leg_sides=leg_sides,
        # #8892: and the one leg that answers "who wins" is named.
        lead_leg=await _game_container_lead_leg(db, market, leg_sides),
        # #11493: the division legs the playoff grid has put out of the title —
        # the card's rule (`feed._score_futures`), so the tap lands on the board
        # the card showed. Cached grid only; a miss keeps every leg.
        out_division_labels=(await out_legs_by_market([market])).get(market.id),
        normalize_numbers=representation != REPRESENTATION_VERIFIED_TITLE,
    )
    if len(bookmakers) > 1 and source_breakdown:
        detail["source_breakdown"] = source_breakdown
    # #10165: the game this board is the Polymarket container OF, so the page can
    # send the reader to the game instead of drawing the container as a field.
    detail["container_of_event_id"] = await _game_container_of_event_id(db, market)
    # #14658: for a single-date `container_member`, carry its parent `field`
    # ladder's id and name so the website links directly without an extra fetch.
    parent_ladder = await _container_member_parent_ladder(db, market)
    if parent_ladder is not None:
        detail["parent_ladder"] = parent_ladder
    if legacy_market is not None:
        # Preserve old page addresses and give search and Discover the same
        # field when they link to Kalshi. Polymarket supplies only its Out rows.
        retired = _format_market_detail(legacy_market, normalize_numbers=False)
        detail["id"] = requested_id
        append_grammy_out_rows(
            detail["outcomes"], retired["outcomes"], match_artist_suffix=True
        )
        detail["outcome_count"] = len(detail["outcomes"])
    elif representation == REPRESENTATION_VERIFIED_TITLE:
        if market_id in KANSAS_SENATE_MARKET_IDS and market.status == "resolved":
            verdict = await _load_kansas_senate_settlement(db, market, detail["outcomes"])
            if isinstance(verdict, Composition):
                detail["bookmakers"] = verdict.contributing_sources
        else:
            verdict = await _resolve_verified_title(db, market)
        _apply_verified_title_to_detail(detail, verdict, market)
        if market_id == SUPER_BOWL_2027_ALIAS_ID and (
            getattr(verdict, "canonical_market_id", None) == SUPER_BOWL_2027_BOARD_ID
            or (
                getattr(verdict, "reason", None) != "resolver_error"
                and await _load_current_2027_super_bowl(db) is not None
            )
        ):
            detail["canonical_market_id"] = SUPER_BOWL_2027_BOARD_ID
    if market.id == SUPER_BOWL_2027_BOARD_ID and detail.get("status") == "open":
        detail["preview_outcome_limit"] = SUPER_BOWL_2027_PREVIEW_OUTCOME_LIMIT
    # Apply the display bound after the blend and the reading comparisons.
    mark_independent_one_cent_kalshi_bounds(detail)
    served_outcomes = detail.get("outcomes") or ()
    if (
        detail.get("status") in {"open", "active"}
        and detail.get("market_type") == "field"
        and detail.get("source") in {"kalshi", "polymarket"}
        and len(served_outcomes) > 1
        and any(row.get("probability") is not None for row in served_outcomes)
        and not any(row.get("rendered_percent") for row in served_outcomes)
    ):
        detail["outcome_prices_are_independent"] = True
    if detail.get("container_of_event_id") is None and any(
        row.get("rendered_percent") is None and row.get("probability") is not None
        for row in served_outcomes
    ):
        from app.utils.container_member_rendered_percent import (
            apply_board_member_rendered_percents,
            load_board_member_rendered_percents,
        )

        member_rps = (await load_board_member_rendered_percents(db, [market])).get(
            market.id
        )
        if member_rps:
            apply_board_member_rendered_percents(served_outcomes, member_rps)
    # #15292: the board Search folded under this one, so the page can link it.
    related_board = await _related_next_team_board(db, market)
    if related_board is not None:
        detail["related_board"] = related_board
    return detail


async def _related_next_team_board(
    db: AsyncSession, market: FuturesMarket, *, now: datetime | None = None
) -> dict | None:
    """Another venue's open next-team board for the same player, else ``None`` (#15292).

    Search shows one row per player when two venues each list such a board (Call
    260), so this page is the only place a reader can learn the other exists. The
    two are never blended: they can close on different days and can treat "he
    stays" differently. Returned as ``{"id": int, "closes": ISO instant or None}``,
    the earliest to close first.

    THE TEST IS SEARCH'S, IMPORTED AND NOT RE-SPELLED, so the page never names a
    board Search would not have folded. It compares whole normalized names
    ("Luka Doncic" is "Luka Dončić"), which SQL cannot, so the read asks only for
    open next-team boards. Any other market issues no read. FAILS OPEN under a
    savepoint: an error costs the line, never the page.
    """
    # events.py imports this module at load time, so the reverse import is lazy.
    from app.routes.events import _search_next_team_key

    player = _search_next_team_key(market)
    if player is None:
        return None
    current = now or datetime.now(timezone.utc)
    savepoint = await db.begin_nested()
    try:
        rows = (
            await db.execute(
                select(
                    FuturesMarket.id,
                    FuturesMarket.name,
                    FuturesMarket.source,
                    FuturesMarket.status,
                    FuturesMarket.market_type,
                    FuturesMarket.mutually_exclusive,
                    FuturesMarket.resolution_date,
                )
                .where(
                    FuturesMarket.name.ilike("%next team%"),
                    FuturesMarket.market_type == "field",
                    FuturesMarket.mutually_exclusive.is_(True),
                    FuturesMarket.status.in_(("open", "active")),
                    FuturesMarket.source != market.source,
                    or_(
                        FuturesMarket.resolution_date.is_(None),
                        FuturesMarket.resolution_date > current,
                    ),
                )
                .order_by(
                    FuturesMarket.resolution_date.asc().nullslast(),
                    FuturesMarket.id.asc(),
                )
            )
        ).all()
    except Exception:
        await savepoint.rollback()
        logger.warning("related next-team board read failed; no link", exc_info=True)
        return None
    await savepoint.commit()
    for row in rows:
        if _search_next_team_key(row) == player:
            closes = row.resolution_date
            return {"id": int(row.id), "closes": closes.isoformat() if closes else None}
    return None


async def _container_member_parent_ladder(
    db: AsyncSession, market: FuturesMarket
) -> dict | None:
    """Return ``{"id": int, "name": str}`` for a ``container_member``'s parent
    ``field`` ladder sharing ``group_id``, else ``None`` (#14658).
    """
    group_id = getattr(market, "group_id", None)
    if getattr(market, "market_type", None) != "container_member" or not group_id:
        return None
    stmt = (
        select(FuturesMarket.id, FuturesMarket.name)
        .where(
            FuturesMarket.group_id == group_id,
            FuturesMarket.market_type == "field",
            FuturesMarket.id != market.id,
            FuturesMarket.status != "cancelled",
        )
        .order_by(
            case((FuturesMarket.status == "open", 0), else_=1),
            FuturesMarket.id.asc(),
        )
        .limit(1)
    )
    row = (await db.execute(stmt)).first()
    if row is None:
        return None
    return {"id": int(row[0]), "name": str(row[1])}


async def _game_container_of_event_id(
    db: AsyncSession, market: FuturesMarket
) -> int | None:
    """The ``event_id`` of the game this board is the Polymarket container of, else ``None`` (#10165).

    WHAT A READER SAW. ``/futures/63612402`` at 390px, 2026-10-02 04:45Z —
    "New York Yankees vs. Tampa Bay Rays". The hero read "46% · New York Yankees
    — New York Yankees", Games This Week printed all three ALDS games at that one
    price, and All Outcomes ranked 1–9 as one field: "O/U 6.5 54%", "New York
    Yankees 46%", "NRFI 43%", four spreads. Those are the lead legs of nine
    different questions, and each one is already its own row on
    ``polymarket:1113712``. The row is Polymarket event 1113712's EVENT row,
    linked to game 15322539.

    THE TEST IS SEARCH'S, IMPORTED AND NOT RE-SPELLED: #8375's linked arm
    (`_search_container_parent_candidates`, then `_search_container_parents_among`
    over one indexed read of the candidate's legs). That is the arm that already
    withholds this row from ``/search`` and, since #10165, from the dropdown, so
    the page and the search box cannot disagree about what a container is. Only a
    LINKED container is named: an unlinked one has no game to send the reader to,
    and #8664's side labels stay its page treatment.

    Additive and display-only: nothing else in the payload moves, and a board
    that is not a candidate (another venue, a one-winner board, no game, a leg
    with no id) issues no read at all.
    """
    # events.py imports this module at load time, so the reverse import is lazy.
    from app.routes.events import (
        _search_container_parent_candidates,
        _search_container_parents_among,
    )

    # Read with getattr first, as `_game_container_leg_sides` does: the thin
    # serializer fixtures across the suite carry no `group_id` or `source`.
    if not getattr(market, "group_id", None) or getattr(market, "source", None) != "polymarket":
        return None
    candidates = _search_container_parent_candidates([market])
    if not candidates:
        return None
    _group_id, legs = candidates[market.id]
    rows = (
        await db.execute(
            select(
                FuturesMarket.id, FuturesMarket.group_id, FuturesMarket.external_id
            ).where(
                FuturesMarket.source == "polymarket",
                FuturesMarket.external_id.in_(legs),
            )
        )
    ).all()
    if market.id not in _search_container_parents_among(candidates, rows):
        return None
    return market.event_id


# ── #9387 — `representation=verified_title` ──────────────────────────────────
#
# The membership and arithmetic rules live in `app.utils.futures_verified_title`
# and are pure. What lives here is only what needs a session: which rows are
# candidates, each member's board AS ITS OWN DETAIL PAGE SERVES IT, and the
# roster. Both opt-in routes call `_resolve_verified_title`, so the detail hero
# and the chart's current column are one computation over one set of inputs.


def _verified_title_facts(row) -> MarketFacts:
    """Membership's inputs off an ORM row or a column row, as plain data."""
    meta = getattr(row, "market_metadata", None)
    return MarketFacts(
        market_id=row.id,
        source=row.source,
        external_id=row.external_id,
        status=row.status,
        mutually_exclusive=row.mutually_exclusive,
        resolution_date=row.resolution_date,
        metadata=meta if isinstance(meta, dict) else {},
        expiration_time=getattr(row, "expiration_time", None),
    )


def _verified_title_market_stmt(*, outcome_team: bool = False):
    """A member's identity AND its quotes, read by ONE statement.

    `selectinload(outcomes)` is a second SELECT, so a poll committing between
    the two pairs the old metadata with the new quotes — and membership
    re-proved on that old metadata then credits the new batch's prices (the
    refreshed quotes satisfy the old poll clock). A joined load reads both from
    one snapshot. Sport and team carry no edition and no quote, so they stay
    independent loads. Callers must `.unique()` the result (joined collection).
    Opt-in only: the default routes keep their own `selectinload` statements.
    """
    outcomes = joinedload(FuturesMarket.outcomes)
    if outcome_team:
        outcomes = outcomes.selectinload(FuturesOutcome.team)
    return select(FuturesMarket).options(outcomes, selectinload(FuturesMarket.sport))


async def _load_kansas_senate_settlement(
    db: AsyncSession, market: FuturesMarket, outcomes: list[dict]
) -> Composition | Refusal:
    peer_id = next(other for other in KANSAS_SENATE_MARKET_IDS if other != market.id)
    try:
        result = await db.execute(_verified_title_market_stmt().where(FuturesMarket.id == peer_id))
        peer = result.unique().scalar_one_or_none()
        if peer is None:
            return Refusal("settled_pair_not_proved")
        return compose_kansas_senate_settlement(
            _verified_title_facts(market),
            _verified_title_facts(peer),
            outcomes,
            _format_market_detail(peer, normalize_numbers=False)["outcomes"],
        )
    except Exception:
        logger.warning("Kansas Senate result peer unavailable for %s", market.id, exc_info=True)
        return Refusal("resolver_error")


def _is_current_2027_super_bowl(market: FuturesMarket) -> bool:
    """The sportsbook board's fresh anchor must still name the 2027 game."""
    if market.id != SUPER_BOWL_2027_BOARD_ID:
        return False
    member = member_of(NFL_TITLE, _verified_title_facts(market), datetime.now(timezone.utc))
    return isinstance(member, Member) and member.source == "odds_api" and member.edition == "2027"


async def _load_current_2027_super_bowl(db: AsyncSession) -> FuturesMarket | None:
    result = await db.execute(
        _verified_title_market_stmt().where(FuturesMarket.id == SUPER_BOWL_2027_BOARD_ID)
    )
    market = result.unique().scalar_one_or_none()
    return market if market is not None and _is_current_2027_super_bowl(market) else None


def _slug_prefix_upper_bound(stem: str) -> str:
    """Return the smallest bytewise-greater string not starting with ``stem``."""
    if not stem:
        raise ValueError("slug prefix stem must be non-empty")
    return stem[:-1] + chr(ord(stem[-1]) + 1)


def _verified_title_candidates_stmt(spec, edition: str, exclude_id: int):
    """Every row a venue's OWN identity could make a member — never a key join.

    A superset by construction: `member_of` re-proves each row, so this read
    only has to be unable to MISS one. The canonical key is deliberately absent
    (it also keys MVP, coach and qualifier markets, and the sportsbook row's key
    carries no season).
    """
    slug_c = FuturesMarket.market_metadata["polymarket_event_slug"].astext.collate("C")
    stem = spec.polymarket_slug_stem(edition)
    slug_upper = _slug_prefix_upper_bound(stem)
    return select(
        FuturesMarket.id,
        FuturesMarket.source,
        FuturesMarket.external_id,
        FuturesMarket.status,
        FuturesMarket.mutually_exclusive,
        FuturesMarket.resolution_date,
        FuturesMarket.expiration_time,
        FuturesMarket.market_metadata,
    ).where(
        FuturesMarket.id != exclude_id,
        FuturesMarket.status == "open",
        or_(
            and_(
                FuturesMarket.source == "odds_api",
                FuturesMarket.external_id == spec.odds_api_sport_key,
            ),
            and_(
                FuturesMarket.source == "kalshi",
                FuturesMarket.external_id == spec.kalshi_event_ticker(edition),
            ),
            and_(
                FuturesMarket.source == "polymarket",
                slug_c >= stem,
                slug_c < slug_upper,
            ),
        ),
    )


async def _verified_title_source_rows(
    db: AsyncSession, market: FuturesMarket
) -> list[dict]:
    withheld = await _trade_supported_market_prices(db, market)
    return _format_market_detail(
        market,
        None,
        withheld,
        fleet_newest_observation=await _fleet_newest_observation(db, market),
        normalize_numbers=False,  # blend/gate inputs remain the source probabilities
    )["outcomes"]


def _title_quote_rows(market: FuturesMarket, served: list[dict]) -> list[BoardRow]:
    rows_by_id = {o.id: o for o in market.outcomes}
    board = []
    for row in served:
        orm = rows_by_id.get(row["id"])
        board.append(
            BoardRow(
                outcome_id=row["id"],
                name=row["name"],
                external_id=getattr(orm, "external_id", None),
                probability=row["probability"],
                observed_at=parse_aware(row.get("last_updated", getattr(orm, "last_updated", None))),
                is_winner=row.get("is_winner"),
                resolution_source=row.get("resolution_source"),
            )
        )
    return board


async def _verified_title_board(db: AsyncSession, market: FuturesMarket) -> list[BoardRow]:
    """Read eligible source prices before any shared display normalization."""
    return _title_quote_rows(market, await _verified_title_source_rows(db, market))


async def _compose_registered_pair(
    db: AsyncSession,
    market: FuturesMarket,
    pair: RegisteredFuturesPair,
    now: datetime,
) -> Composition | Refusal:
    if not pair.identity_for(market.id).matches(market):
        return Refusal("registered_market_identity_changed")
    peer_identity = pair.peer_for(market.id)
    result = await db.execute(
        _verified_title_market_stmt().where(FuturesMarket.id == peer_identity.market_id)
    )
    peer = result.unique().scalar_one_or_none()
    if peer is None or not peer_identity.matches(peer):
        return Refusal("registered_peer_identity_changed")
    loaded = {market.id: market, peer.id: peer}
    canonical = loaded[pair.canonical.market_id]
    alias = loaded[pair.alias.market_id]
    canonical_rows = await _verified_title_source_rows(db, canonical)
    alias_rows = await _verified_title_source_rows(db, alias)
    verdict = compose_registered_futures_pair(
        pair,
        _title_quote_rows(canonical, canonical_rows),
        _title_quote_rows(alias, alias_rows),
        {row["id"]: row for row in [*canonical_rows, *alias_rows]},
        now,
        canonical_status=canonical.status,
        alias_status=alias.status,
    )
    from dataclasses import replace

    # The reader has one date only when both venue schedules agree.
    card_fields = dict(verdict.canonical_card_fields)
    canonical_date = parse_aware(canonical.resolution_date)
    alias_date = parse_aware(alias.resolution_date)
    if canonical_date is not None and alias_date == canonical_date:
        card_fields["resolution_date"] = canonical_date.isoformat()
    verdict = replace(verdict, canonical_card_fields=card_fields)
    return replace(verdict, peer_verdicts={peer.id: verdict})


async def _compose_verified_title(db: AsyncSession, market: FuturesMarket):
    now = datetime.now(timezone.utc)
    pair = get_registered_futures_pair(market.id)
    if pair is not None:
        return await _compose_registered_pair(db, market, pair, now)
    spec = question_for(_verified_title_facts(market))
    if spec is None:
        return Refusal("not_a_title_question")
    requested = member_of(spec, _verified_title_facts(market), now)
    if isinstance(requested, Refusal):
        return requested

    candidate_rows = (
        await db.execute(
            _verified_title_candidates_stmt(spec, requested.edition, market.id)
        )
    ).all()
    candidates = [
        verdict
        for verdict in (
            member_of(spec, _verified_title_facts(r), now) for r in candidate_rows
        )
        if isinstance(verdict, Member)
    ]
    members = compose_members(spec, requested, candidates)
    if isinstance(members, Refusal):
        return members

    other_ids = [m.market_id for m in members[1:]]
    loaded = {
        m.id: m
        for m in (
            await db.execute(
                _verified_title_market_stmt().where(FuturesMarket.id.in_(other_ids))
            )
        ).unique().scalars().all()
    }
    loaded[market.id] = market
    if any(m.market_id not in loaded for m in members):
        return Refusal("member_vanished")
    # The candidate read and this one are two statements, so a poll can commit
    # between them: the verdicts above describe the candidate snapshot, and the
    # boards below are formatted from THESE rows. Membership — edition, instant
    # and the sportsbook batch clock — is re-proved on the rows whose quotes are
    # served, and the venues are composed again from those verdicts alone. That
    # re-proof is only sound because each loaded row's metadata and quotes came
    # from one statement (`_verified_title_market_stmt`).
    members = compose_members(
        spec,
        requested,
        [
            verdict
            for verdict in (
                member_of(spec, _verified_title_facts(loaded[m.market_id]), now)
                for m in members[1:]
            )
            if isinstance(verdict, Member)
        ],
    )
    if isinstance(members, Refusal):
        return members
    boards = {
        m.market_id: await _verified_title_board(db, loaded[m.market_id])
        for m in members
    }

    roster = (
        await db.execute(
            select(Team.id, Team.name, Team.abbreviation, Team.alternate_names)
            .join(Sport, Team.sport_id == Sport.id)
            .where(Sport.key == spec.team_sport_key)
        )
    ).all()
    index = title_team_index(
        [
            {
                "id": t.id,
                "name": t.name,
                "abbreviation": t.abbreviation,
                "alternate_names": t.alternate_names,
            }
            for t in roster
        ]
    )
    verdict = compose_outcomes(spec, members, boards, index, now)
    if isinstance(verdict, Composition):
        from dataclasses import replace

        projections = {market.id: verdict}
        for member in members[1:]:
            peer = compose_outcomes(
                spec, [member, *(m for m in members if m != member)], boards, index, now,
            )
            if isinstance(peer, Composition):
                projections[member.market_id] = peer
        canonical = loaded[verdict.canonical_market_id]
        canonical_verdict = projections.get(canonical.id, verdict)
        observations = [
            value.observed_at for value in canonical_verdict.overlay.values()
            if value.probability is not None and value.observed_at is not None
        ]
        # Membership already proves this game instant across the loaded
        # venues. A no-winner deadline (Polymarket) is not the game's date.
        game_at = min((m.instant for m in members if m.instant is not None), default=None)
        card_fields = {
            "sport": canonical.sport.key if canonical.sport else None,
            "sport_name": (
                sport_display_name(canonical.sport.key, canonical.sport.name)
                if canonical.sport else None
            ),
            "resolution_date": (
                game_at.isoformat() if game_at is not None else None
            ),
            "outcome_count": len(boards[canonical.id]),
            "updated_at": canonical.updated_at.isoformat() if canonical.updated_at else None,
            "prices_updated_at": min(observations) if observations else None,
        }
        projections = {
            mid: replace(peer, canonical_market_name=canonical.name, canonical_card_fields=card_fields)
            for mid, peer in projections.items()
        }
        verdict = replace(
            projections[market.id],
            peer_verdicts={mid: peer for mid, peer in projections.items() if mid != market.id},
        )
    return verdict


#: #12335 step 2: each title market's verdict, kept briefly and shared by every
#: reader of it — the detail page, its chart's current column, and the Search
#: card (`routes/events.py::_search_verified_titles`). Measured on production
#: Nov 8 just after midnight PT, the page's composition read: 16.1 s cold, then
#: 3.0, 1.2, 1.1 s — and every page view recomposed. ``{market id: (expires at
#: monotonic, verdict)}``. PLAIN DATA ONLY (gotcha #6): a `Composition` or
#: `Refusal` is frozen dataclasses of ids, floats, strings and lists, never an
#: ORM row. A `resolver_error` is never kept — the next reader retries.
_VERIFIED_TITLE_CACHE: dict[int, tuple[float, object]] = {}

#: Bound on the map's size. Only title questions ever enter (the NFL title today:
#: a handful of venue rows), so this is a backstop, never a working limit.
_VERIFIED_TITLE_CACHE_MAX = 256

#: Refusals that are the right answer: not a title at all, or a title that is over.
#: Any other one leaves an open title on a single source, so it is logged (#12540).
_EXPECTED_TITLE_REFUSALS = frozenset({"not_a_title_question", "not_open"})


def _verified_title_cache_seconds() -> float:
    """``VERIFIED_TITLE_CACHE_SECONDS`` (default 60): how long one verdict serves.

    60 s is the staleness #12335's ruling accepts for a futures title board — it
    moves on venue polls measured in minutes — against a recompose that costs a
    reader 1-16 s. ``0`` turns the cache off (the test default, see conftest).
    """
    try:
        return max(0.0, float(os.getenv("VERIFIED_TITLE_CACHE_SECONDS", "60")))
    except ValueError:
        return 60.0


def _held_verified_title(market_id):
    """The verdict `_VERIFIED_TITLE_CACHE` holds for ``market_id`` now, or ``None``.

    Reads only: no composition, no session. The Search card asks this first, so
    a held verdict costs it no connection (#12335 step 4).
    """
    import time as _time

    if _verified_title_cache_seconds() <= 0:
        return None
    held = _VERIFIED_TITLE_CACHE.get(market_id)
    if held is not None and held[0] > _time.monotonic():
        return held[1]
    return None


async def _resolve_verified_title(db: AsyncSession, market: FuturesMarket):
    """A `Composition`, or a `Refusal` naming why this response is source mode.

    Never raises: an opted-in reader whose identity cannot be proved gets the
    source page, never an error page. Served from `_VERIFIED_TITLE_CACHE` while
    a verdict for this market is younger than `_verified_title_cache_seconds()`.
    """
    import time as _time

    ttl = _verified_title_cache_seconds()
    key = getattr(market, "id", None)
    if ttl > 0 and key is not None:
        held = _VERIFIED_TITLE_CACHE.get(key)
        if held is not None and held[0] > _time.monotonic():
            return held[1]
    try:
        verdict = await _compose_verified_title(db, market)
    except Exception:
        logger.warning(
            "verified_title resolver failed for market %s; serving source mode",
            getattr(market, "id", None),
            exc_info=True,
        )
        return Refusal("resolver_error")
    if isinstance(verdict, Refusal) and verdict.reason not in _EXPECTED_TITLE_REFUSALS:
        # Once per cache period: a held verdict returned above.
        logger.warning(
            "verified_title refused market_id=%s source=%s reason=%s",
            key, getattr(market, "source", None), verdict.reason,
        )
    if ttl > 0 and key is not None:
        now = _time.monotonic()
        entries = {key: verdict}
        if isinstance(verdict, Composition):
            entries.update(verdict.peer_verdicts)
        if len(entries) > _VERIFIED_TITLE_CACHE_MAX:
            entries = {key: verdict}
        if len(_VERIFIED_TITLE_CACHE.keys() | entries.keys()) > _VERIFIED_TITLE_CACHE_MAX:
            for stale in [k for k, (exp, _v) in _VERIFIED_TITLE_CACHE.items() if exp <= now]:
                del _VERIFIED_TITLE_CACHE[stale]
            if len(_VERIFIED_TITLE_CACHE.keys() | entries.keys()) > _VERIFIED_TITLE_CACHE_MAX:
                _VERIFIED_TITLE_CACHE.clear()
        _VERIFIED_TITLE_CACHE.update({mid: (now + ttl, value) for mid, value in entries.items()})
        super_bowl = entries.get(SUPER_BOWL_2027_BOARD_ID)
        if isinstance(super_bowl, Composition):
            from app.routes.title_feed_projection import remember_title_projection

            await remember_title_projection(SUPER_BOWL_2027_BOARD_ID, super_bowl, ttl)
        elif (
            isinstance(verdict, Composition)
            and verdict.registered_outcomes is not None
            and verdict.canonical_market_id is not None
        ):
            from app.routes.title_feed_projection import remember_title_projection

            await remember_title_projection(verdict.canonical_market_id, verdict, ttl)
    return verdict


def _stamp_representation(payload: dict, verdict) -> None:
    if isinstance(verdict, Composition):
        payload["representation"] = REPRESENTATION_VERIFIED_TITLE
        payload["question_identity"] = dict(verdict.question_identity)
        payload["contributing_sources"] = list(verdict.contributing_sources)
    else:
        payload["representation"] = REPRESENTATION_SOURCE
        payload["question_identity"] = None
        payload["representation_fallback"] = verdict.reason


def _overlay_current(row: dict, overlay, prob_key: str) -> bool:
    """Write one outcome's verified current value onto a served row, by id.

    Returns whether the estimator changed. Opening and movement are kept only
    when the value IS the requested source's own, because they were measured on
    that estimator; anywhere else they would pair an old sportsbook move with a
    new number.
    """
    if overlay is None:
        # A row the resolver's board did not serve has no current value here.
        overlay = OutcomeOverlay(None, [], None, "unsupported", True)
    row[prob_key] = overlay.probability
    row["contributing_sources"] = list(overlay.contributing_sources)
    row["observed_at"] = overlay.observed_at
    row["aggregation_rule"] = overlay.aggregation_rule
    if not overlay.changed:
        return False
    if "american_odds" in row:
        row["american_odds"] = (
            probability_to_american(overlay.probability)
            if overlay.probability is not None
            else None
        )
    for key in (
        "probability_change_24h",
        "opening_probability",
        "opening_american_odds",
        "price_changed_at",
    ):
        if key in row:
            row[key] = None
    return True


def _apply_verified_title_to_detail(
    detail: dict, verdict, market, *, check_grouped_field_coverage: bool = False
) -> None:
    """Effective verified mode uses the shared current values and club names.

    Outcome ids, array order, `source` and `bookmakers` stay the
    requested row's provenance. Badges are renumbered by the canonical
    `assign_display_ranks`, because the client sorts on the value it is given.
    """
    from app.utils.market_label_normalization import rewrite_playoff_round_shorthand
    from app.utils.outcome_display import (
        assign_display_ranks, encode_one_cent_kalshi_bounds, normalize_display_probs,
    )
    from app.utils.futures_verified_title import apply_title_display
    from app.utils.futures_source_mark import (
        describe_field_normalization, verified_futures_source_mark,
    )

    _stamp_representation(detail, verdict)
    if isinstance(verdict, Composition) and verdict.registered_outcomes is not None:
        detail["outcomes"] = [dict(row) for row in verdict.registered_outcomes]
        detail["outcome_count"] = len(detail["outcomes"])
        detail["name"] = verdict.canonical_market_name
        detail["canonical_market_id"] = verdict.canonical_market_id
        detail["bookmakers"] = list(verdict.contributing_sources)
        detail["settlement_note"] = verdict.settlement_note
        detail["outcome_prices_are_independent"] = False
        detail["status"] = verdict.canonical_card_fields["status"]
        detail["resolution_date"] = verdict.canonical_card_fields.get("resolution_date")
        if detail["status"] != "resolved":
            detail["settled_at"] = None
    field_complete = not detail.get("prices_withheld") or (
        any(row.get("kalshi_no_bid") for row in detail["outcomes"])
        and all(
            row.get("probability") is not None or row.get("kalshi_no_bid")
            for row in detail["outcomes"]
        )
    )
    changed = False
    if isinstance(verdict, Composition):
        game_at = verdict.canonical_card_fields.get("resolution_date")
        if game_at is not None:
            detail["resolution_date"] = game_at
        for row in detail["outcomes"]:
            overlay = verdict.overlay.get(row["id"])
            changed |= _overlay_current(row, overlay, "probability")
            if row.get("source_mark", {}).get("state") != "settled":
                row["source_mark"] = verified_futures_source_mark(
                    overlay.source_inputs if overlay is not None else (),
                    row["probability"],
                    overlay.aggregation_rule if overlay is not None else "unsupported",
                )
                if verdict.settlement_note:
                    row["source_mark"]["settlement_note"] = verdict.settlement_note
            if (
                overlay is not None
                and overlay.probability is not None
                and any(source != "kalshi" for source in overlay.contributing_sources)
            ):
                row.pop("kalshi_no_bid", None)
                row.pop("ask_ceiling", None)
    if check_grouped_field_coverage:
        from app.utils.futures_field_coverage import grouped_field_leader_is_unsupported

        metadata = getattr(market, "market_metadata", None)
        shape = metadata.get("shape") if isinstance(metadata, dict) else None
        detail["field_price_coverage_incomplete"] = grouped_field_leader_is_unsupported(
            detail,
            expected_winners=shape.get("expected_winners") if isinstance(shape, dict) else None,
            group_type=getattr(market, "group_type", None),
        )
    # A source-only/refused composition can retain complete references. A
    # changed blend has no historical field with those same contributors;
    # its old source-only references are still withheld by _overlay_current.
    comparisons = (
        normalized_field_comparisons(
            market,
            detail["outcomes"],
            field_complete=field_complete,
        )
        if not changed
        else None
    )
    scaled = (
        apply_title_display(detail["outcomes"], verdict)
        if isinstance(verdict, Composition) else None
    )
    if scaled is None:
        scaled = normalize_display_probs(
            detail["outcomes"], mutually_exclusive=detail.get("mutually_exclusive", True),
            field_complete=field_complete, question=detail.get("name"),
        )
    if comparisons is not None:
        had_openings = any(
            row.get("opening_probability") is not None for row in detail["outcomes"]
        )
        for row in detail["outcomes"]:
            comparison = comparisons[row["id"]]
            row["opening_probability"] = comparison["opening_probability"]
            row["opening_american_odds"] = (
                probability_to_american(row["opening_probability"])
                if row["opening_probability"] is not None
                else None
            )
            row["probability_change_24h"] = comparison["probability_change_24h"]
        detail["openings_withheld"] = bool(detail.get("openings_withheld")) or (
            had_openings
            and all(row["opening_probability"] is None for row in detail["outcomes"])
        )
    elif scaled:
        detail["openings_withheld"] = True
        for row in detail["outcomes"]:
            for key in ("opening_probability", "opening_american_odds", "probability_change_24h"):
                row[key] = None
    assign_display_ranks(detail["outcomes"])
    if isinstance(verdict, Composition) and verdict.registered_outcomes is not None:
        lead = max(
            (
                row for row in detail["outcomes"]
                if row["probability"] is not None and not row.get("is_out")
            ),
            key=lambda row: row["probability"],
            default=None,
        )
        detail["lead_outcome_id"] = lead["id"] if lead is not None else None
    source_outcomes = {o.id: o for o in market.outcomes}
    for row in detail["outcomes"]:
        overlay = verdict.overlay.get(row["id"]) if isinstance(verdict, Composition) else None
        describe_field_normalization(
            row["source_mark"],
            input_probability=(
                overlay.probability if overlay else getattr(
                    source_outcomes.get(row["id"]), "current_probability", None,
                )
            ),
            displayed_probability=row["probability"],
        )
    encode_one_cent_kalshi_bounds(market, detail["outcomes"], source_outcomes)
    # The stored sentence was written about the source row's numbers.
    if changed and detail.get("hook_description"):
        detail["hook_description"] = None
        detail["hook_withheld"] = True


def _timeline_history_blocks(
    market, venue, venue_served: list, venue_unknown: list, archive,
    archive_rows_served: list, top_outcome_ids: set, *,
    full: bool, window_start: datetime, live_basis: Optional[str], older_live,
) -> dict:
    """`/probability-timeline`'s venue/archive/range statement, for BOTH returns.

    #683: the empty return used to leave before these were built, so a Full chart
    whose every candidate was withheld UNKNOWN answered `timeline: []` with no
    `history_range` — indistinguishable from a market with no history at all, and
    the client's absent-means-legacy rule printed no caption. One builder means the
    empty chart and the drawn one cannot disagree about what was withheld.
    """
    # #7351 — ADDITIVE and only on a market whose venue publishes history.
    # Built before the return rather than inside it so the receipt below and the
    # `venue_history` key can be the SAME object: a receipt that described a
    # second `describe()` call would be describing a different read.
    # #683 rule 5: the charted venue points withheld UNKNOWN, as a scoped refusal.
    _charted_venue_unknown = [r for r in venue_unknown if r.outcome_id in top_outcome_ids]
    if _charted_venue_unknown:
        venue.refusals.append(
            {**ARCHIVE_OVERLAP_REFUSAL, "points": len(_charted_venue_unknown)}
        )
    venue_block = venue.describe(venue_served) if venue.applicable else None
    if venue_block is not None:
        # #7807 acceptance, second call site — and the one that carries the
        # PHONE. `APIClient.swift:929` fetches `/probability-timeline`; nothing
        # native calls `/history`. Both readers go through the same
        # `_load_generic_venue_history`, so either can be the FIRST to touch an
        # evicted bank, and the first one takes the durable tier and rehydrates
        # Redis for the other. With the receipt wired only into `/history`, a
        # phone-first fallback wrote nothing and the `/history` read that
        # followed it said `cache` — so the durable serve that actually happened
        # left no record, which is the exact lost-evidence race this ship exists
        # to remove. The surface is named distinctly so a reader of the log can
        # tell WHICH door fell back.
        # The LOADED ROW's id, not the route parameter. Same number — the row
        # was fetched by that parameter — but a different provenance, and the
        # provenance is the point: a route parameter is a user-provided value on
        # the path to a log sink (`py/log-injection`, alert 2981, which named
        # both routes' `market_id` as its sources). `market.id` is a column this
        # request read back out of Postgres, so no caller-controlled value
        # reaches the line at all. `_safe_ident` still narrows whatever it is
        # handed; this removes the reason it would have to.
        log_durable_venue_serve(
            venue_block,
            market_id=market.id,
            surface="futures_probability_timeline",
        )
    return {
        # #7351 — Says what the venue-history seam contributed to THIS response,
        # so the coverage can be read for what it is. Shipped clients ignore an
        # unknown key (`Decodable`).
        **({"venue_history": venue_block} if venue_block is not None else {}),
        **(
            {"archive_history": archive.describe(archive_rows_served)}
            if archive.state not in ("not_applicable", "absent")
            else {}
        ),
        # #683 — additive, and only when the reader asked for the whole history.
        **(
            {"history_range": archive.range_block(
                window_start, archive_rows_served, top_outcome_ids,
                live_basis=live_basis or ARCHIVE_BASIS_HOURS,
                venue_first=min((r.captured_at for r in venue_served), default=None),
                live_thinned=bool(older_live and older_live.thinned),
                venue_unresolved=venue_unknown,
            )}
            if full
            else {}
        ),
    }


async def _finish_verified_timeline(
    db: AsyncSession,
    market: FuturesMarket,
    payload: dict,
    representation: str,
    field_ids: Sequence[int] = (),
) -> dict:
    """Opt-in timeline: current metadata from the resolver; history untouched.

    `timeline`, its timestamps, gaps, coverage and `bucket_seconds` are the
    requested source's and are not read here. The metadata list keeps its own
    order, `top` selection and names (each name is its history key); only the
    current column is mapped across, by outcome id.
    """
    if representation != REPRESENTATION_VERIFIED_TITLE:
        return payload
    verdict = await _resolve_verified_title(db, market)
    _stamp_representation(payload, verdict)
    payload["history_basis"] = {
        "kind": "single_source",
        "source": market.source,
        "market_id": market.id,
    }
    withheld = await _trade_supported_market_prices(db, market)
    board = _format_market_detail(
        market, None, withheld, normalize_numbers=False,
    )
    _apply_verified_title_to_detail(board, verdict, market)
    current = {row["id"]: row for row in board["outcomes"]}
    for meta in payload.get("outcomes") or []:
        if meta.get("id") is not None:
            if isinstance(verdict, Composition):
                _overlay_current(meta, verdict.overlay.get(meta["id"]), "current_probability")
            row = current.get(meta["id"])
            if row is not None:
                meta["current_probability"] = row["probability"]
                if "rendered_percent" in row:
                    meta["rendered_percent"] = row["rendered_percent"]
        elif meta.get("name") == "Field":
            rows = [current[i] for i in field_ids if i in current]
            meta["current_probability"] = round(
                sum((row["probability"] or 0.0) for row in rows), 8
            )
            if rows and all("rendered_percent" in row for row in rows):
                meta["rendered_percent"] = sum(row["rendered_percent"] for row in rows)
            if isinstance(verdict, Composition):
                parts = [verdict.overlay.get(i) for i in field_ids]
                meta["contributing_sources"] = [
                    s for s in VERIFIED_TITLE_SOURCES
                    if any(p is not None and s in p.contributing_sources for p in parts)
                ]
    return payload


#: How many cards "Games This Week" shows. Was the bare `.limit(20)` on the
#: query itself until #5905/#5918 — see `RELATED_EVENTS_POOL`.
RELATED_EVENTS_LIMIT = 20

#: How many rows the week is read from. The games are put in order of how much
#: they decide on this board BEFORE the list is cut, so the query has to reach the
#: end of the week and not its first twenty starts: on a basketball title board read
#: 2027-01-01, those twenty stopped halfway through the seven days.
#:
#: The twin fold spends some of them too: folding after a DB limit of 20 would use
#: a card slot on a row it then drops (#5918's three pairs would leave seventeen
#: games). Reading ahead is safe here because this strip has no `offset` and no
#: cursor, so page one cannot consume rows a page two would re-serve.
RELATED_EVENTS_POOL = 160

#: A college board's week can hold more games than the pool. The games of this many
#: leading contenders are read first, so none that could lead the list is left out.
RELATED_EVENTS_FRONT_RUNNERS = 40

#: A game between two of the board's top six is worth half as much again.
RELATED_EVENTS_TOP_CONTENDERS = 6
RELATED_EVENTS_TOP_PAIR_BONUS = 1.5


def _outcome_names_its_team(outcome_name: Optional[str], team_name: Optional[str]) -> bool:
    """Is this outcome the team itself ("Los Angeles Dodgers", or "Dodgers")?

    Case, spacing and punctuation are ignored; a nickname counts when the team's
    full name ends with it. A player's name never ends a team name, and a city
    shared by two clubs ("Los Angeles Angels") does not name the other one.
    """
    if not outcome_name or not team_name:
        return False
    o = re.sub(r"[^a-z0-9]", "", outcome_name.lower())
    t = re.sub(r"[^a-z0-9]", "", team_name.lower())
    return bool(o) and (o == t or (len(o) >= 4 and t.endswith(o)))


def _game_is_undecided(event, now: datetime) -> bool:
    """Is this game being played or still to come?

    The first two groups of ``live_scheduled_settled_order``, asked of one row with
    the same shared rules. A game that is over is not, and neither is one that
    should have started and that nobody has reported on.
    """
    status = served_event_status(event.status, event.commence_time, now)
    if status == "live":
        return not event_has_never_been_observed(
            event.home_score,
            event.away_score,
            event.period,
            event.espn_id,
            event.statpal_fixture_id,
            None,
            event.sport.key if event.sport else None,
        )
    return status == "scheduled" and not started_without_result(
        event.status, event.commence_time, now, event.win_probability_sources
    )


def _is_one_contest(market) -> bool:
    """Is this board one contest between two named sides?

    Its stored shape says so, and while it has none the names do, as on its page
    (``isOneContest`` in ``frontend/lib/futuresPageRanking.ts``). Both answer the
    ``boards`` of ``contracts/futures_page_ranking.json``.
    """
    shape = market.market_type
    if shape not in ALL_SHAPES or shape == SHAPE_UNSHAPED:
        names = [
            o.name for o in market.outcomes if not is_placeholder_outcome_name(o.name)
        ]
        shape, _ = classify_market_shape(outcome_names=names)
    return shape == SHAPE_DUEL


def _games_that_decide_most_first(rows: list[dict], board: Sequence[float | None]) -> list[dict]:
    """The week's games in order of how much they decide on this board.

    A game is worth the sum of its contenders' probabilities here, and half as much
    again when both are among the board's top six. Worth is compared in whole
    percentages, so games a reader cannot tell apart go by start time. What is over
    or unreported stays at the end, in the order it came.

    The website orders the games it is served by the same rule, on the numbers it
    prints (``frontend/lib/futuresPageRanking.ts``). Both answer
    ``contracts/futures_page_ranking.json``.
    """
    priced = [p for p in board if p]

    def worth(row: dict) -> int:
        sides = [team["probability"] or 0.0 for team in row["linked_teams"]]
        top_pair = len(sides) == 2 and all(
            p > 0 and sum(other > p for other in priced) < RELATED_EVENTS_TOP_CONTENDERS
            for p in sides
        )
        bonus = RELATED_EVENTS_TOP_PAIR_BONUS if top_pair else 1.0
        return math.floor(sum(sides) * bonus * 100 + 0.5 + 1e-9)

    undecided = sorted(
        (row for row in rows if row["undecided"]),
        key=lambda row: (
            -worth(row),
            datetime.fromisoformat(row["commence_time"]),
            row["event_id"],
        ),
    )
    return undecided + [row for row in rows if not row["undecided"]]


#: Related boards: how many a page lists, how many of the topic's biggest open boards
#: are read, and how many of the best of those have their numbers checked the way their
#: own pages check them. The games are served with this list and wait for it, so each of
#: its reads is given only what is left of the budget.
RELATED_BOARDS_LIMIT = 4
RELATED_BOARDS_POOL = 200
RELATED_BOARDS_CHECKED = 16
RELATED_BOARDS_BUDGET_MS = 2_000

#: A board is about its top six at 1% or more. One at 95% or more on the OTHER board
#: is settled there, so it is no reason to go and look.
RELATED_BOARDS_TOP = 6
RELATED_BOARDS_ROWS = 12
RELATED_BOARDS_FLOOR = 0.01
RELATED_BOARDS_SETTLED = 0.95

#: What a board is worth beside 100 points for sharing this board's whole top six: its
#: tier, each further venue that lists it, and how far it moved with this one today.
RELATED_BOARDS_TIER_POINTS = {1: 40, 2: 30, 3: 20, 4: 10}
RELATED_BOARDS_VENUE_POINTS = 5
RELATED_BOARDS_MOST_EXTRA_POINTS = 10

#: A place in the list goes first to a board about contenders who hold this much of this
#: one and whom no board above it mentions.
RELATED_BOARDS_NEW_SHARE = 0.25


class _Contender(NamedTuple):
    """One answer on a board. ``moved`` is in points since this time yesterday."""

    outcome_id: int
    name: str
    team_id: int | None
    probability: float
    moved: float | None = None


class _RelatedBoard(NamedTuple):
    """A board as the related-boards ranking reads it."""

    id: int
    title: str
    category: str
    rows: list[_Contender]
    source: str
    tier: int | None
    volume: float
    one_winner: bool


#: Answers that say what happens and not who does it: "Divisional Round", "No Change",
#: "Wins presidency", "1+ majors", "$5,000". Boards about different clubs share them.
#: The middle arm is a phrase in sentence case, which a club's or a person's name is not.
_ANSWER_IS_NOT_A_CONTENDER = re.compile(
    r"(?i:\b(?:round|stage|season|championship|playoffs?|bowl|(?:semi|quarter)?-?finals?)$"
    r"|^round of \d|^(?:tie|draw|no change)$|\bpoint (?:cut|hike)$)"
    r"|^[A-Z\d].*\s[a-z]{4,}\b"
    r"|\d\+|^[$€£<>≤≥↑↓]"
)


@lru_cache(maxsize=8192)
def _names_a_contender(name: str) -> bool:
    """Is this answer a club, a person or a work, which another board can also hold?"""
    return not (
        is_field_outcome(name)
        or is_placeholder_outcome_name(name)
        or is_non_entity_outcome_label(name)
        or is_count_range_or_date_answer(name)
        or _ANSWER_IS_NOT_A_CONTENDER.search(name)
    )


@lru_cache(maxsize=8192)
def _contender_key(name: str) -> str:
    """One spelling for each contender: "J.D. Ostrander" and "JD Ostrander" are one."""
    return normalize_team_name_for_matching(name.replace(".", ""))


def _is_the_same_contender(one: _Contender, other: _Contender) -> bool:
    """The same name on two boards, or one club's long and short name.

    A player's row carries the club too, so sharing a club is not enough by itself.
    """
    here, there = _contender_key(one.name), _contender_key(other.name)
    if here == there:
        return not (one.team_id and other.team_id and one.team_id != other.team_id)
    if not one.team_id or one.team_id != other.team_id:
        return False
    here_words, there_words = (
        {word for word in re.split(r"[^a-z0-9]+", key) if len(word) > 1} for key in (here, there)
    )
    return here_words.issubset(there_words) or there_words.issubset(here_words)


def _leading_contenders(
    board: _RelatedBoard, limit: int = RELATED_BOARDS_TOP, *, below: float = math.inf
) -> list[_Contender]:
    """A board's contenders, most likely first, leaving out any settled at ``below``."""
    named = (
        row
        for row in board.rows
        if RELATED_BOARDS_FLOOR <= row.probability < below and _names_a_contender(row.name)
    )
    return sorted(named, key=lambda row: (-row.probability, row.outcome_id))[:limit]


#: Words in a title that do not say which market it is. Boards compared here are in one
#: league already, so its name does not say either.
_TITLE_WORDS_THAT_NAME_NO_MARKET = frozenset(
    {"pro", "nfl", "nba", "mlb", "nhl", "national", "ap", "who", "will", "be", "next"}
)
_TITLE_WORDS_FOR_COLLEGE = frozenset({"college", "ncaaf", "ncaab"})
_TITLE_SEASON = re.compile(r"\b((?:19|20)\d\d)(-\d\d)?\b")

#: What one venue shortens or words its own way, written one way before titles are
#: compared. The initials of what the title has just said ("Points Per Game (PPG)") go.
_TITLE_WORDINGS = (
    (re.compile(r"\([A-Z\d]{2,5}\)"), " "),
    (re.compile(r"(?i)\b(?:EPL|English Premier League)\b"), "Premier League"),
    (re.compile(r"(?i)\bLALIGA\b"), "La Liga"),
    (re.compile(r"(?i)\bUEFA\b"), " "),
    (re.compile(r"\bWNBA\b"), "Women's"),
    (
        re.compile(
            r"(?i)\b(?:which )?teams (?:to|will) (?:make|reach)\b(.*)\b(?:playoffs?|postseason)\b"
        ),
        r"\1 playoff qualifiers",
    ),
)


def _title_identity(board: _RelatedBoard) -> tuple[tuple[frozenset[str], str], set[int]]:
    """What a title says the market is, and the years it names ("2019-20" names two)."""
    years: set[int] = set()

    def _take_season(match: re.Match) -> str:
        first = int(match[1])
        years.update((first, first + 1) if match[2] else (first,))
        return " "

    title = _TITLE_SEASON.sub(_take_season, board.title)
    for wording, plain in _TITLE_WORDINGS:
        title = wording.sub(plain, title)
    words, gender = question_identity(title, category=board.category)
    said = {
        word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word
        for word in words
    }
    said = {"ncaa" if word in _TITLE_WORDS_FOR_COLLEGE else word for word in said}
    said -= _TITLE_WORDS_THAT_NAME_NO_MARKET
    return (frozenset(said - {"division"} or said), gender or "men"), years


def _stands_alike(one: _RelatedBoard, other: _RelatedBoard) -> bool:
    """Is each of ``one``'s three leaders within four points of its row on ``other``?"""
    leaders = _leading_contenders(one, 3, below=RELATED_BOARDS_SETTLED)
    rows = _leading_contenders(other, RELATED_BOARDS_ROWS, below=RELATED_BOARDS_SETTLED)
    return len(leaders) == 3 and all(
        any(
            round(abs(leader.probability - row.probability), 4) <= 0.04
            and _is_the_same_contender(leader, row)
            for row in rows
        )
        for leader in leaders
    )


def _is_the_same_market(one: _RelatedBoard, other: _RelatedBoard) -> bool:
    """Are these two listings of ONE market, which is then not a related one?

    A pair reviewed by hand, or titles that say the same thing about the same season,
    or, where the titles are worded differently ("Super Bowl Winner" and "Pro Football
    Champion"), another venue's board with the same numbers on top. Numbers are asked
    only in team leagues: tournaments on one tour share their favorites, and two of
    them can stand that close. A mistake here costs one related board or lists one
    market twice. Nothing is ever blended on it.
    """
    pair = get_registered_futures_pair(one.id)
    if pair is not None and pair.peer_for(one.id).market_id == other.id:
        return True
    in_a_team_league = one.category in _ONE_LEAGUE_TEAM_CATEGORIES
    (said, years), (also_said, other_years) = _title_identity(one), _title_identity(other)
    same_season = not years or not other_years or bool(years & other_years)
    if same_season and said == also_said and (said[0] or in_a_team_league):
        return True
    return (
        in_a_team_league
        and one.source != other.source
        and _stands_alike(one, other)
        and _stands_alike(other, one)
    )


def _points_moved_together(one: _Contender, other: _Contender) -> float:
    """The smaller of two moves the same way since yesterday, both of a point or more."""
    if not one.moved or not other.moved or (one.moved > 0) != (other.moved > 0):
        return 0.0
    points = min(abs(one.moved), abs(other.moved))
    return points if points >= 1 else 0.0


def _boards_with_the_same_contenders(
    board: _RelatedBoard, others: Sequence[_RelatedBoard]
) -> list[tuple[float, _RelatedBoard, list[_Contender]]]:
    """``(points, board, the contenders of this board it shares)``, most points first.

    Related means sharing two of this board's top six, or one that holds a third of
    their probability. A board with one winner who is all but certain has nothing left
    to decide, and this market on another venue is not a related one.
    """
    mine = _leading_contenders(board)
    held = sum(row.probability for row in mine)
    found = []
    for other in others:
        if other.one_winner and any(
            row.probability >= RELATED_BOARDS_SETTLED for row in other.rows
        ):
            continue
        theirs = _leading_contenders(other, below=RELATED_BOARDS_SETTLED)
        pairs = []
        for row in mine:
            match = next((each for each in theirs if _is_the_same_contender(row, each)), None)
            if match is not None:
                pairs.append((row, match))
        share = sum(row.probability for row, _ in pairs) / held if pairs else 0.0
        if (len(pairs) < 2 and share < 1 / 3) or _is_the_same_market(board, other):
            continue
        points = (
            100 * share
            + RELATED_BOARDS_TIER_POINTS.get(other.tier, 0)
            + min(
                sum(_points_moved_together(row, match) for row, match in pairs),
                RELATED_BOARDS_MOST_EXTRA_POINTS,
            )
        )
        found.append((points, other, [row for row, _ in pairs]))
    return sorted(found, key=lambda entry: (-entry[0], -entry[1].volume, entry[1].id))


def _rank_related_boards(
    board: _RelatedBoard, others: Sequence[_RelatedBoard]
) -> list[tuple[_RelatedBoard, list[_Contender]]]:
    """The related boards, most closely related first, each market once.

    Two venues' copies of a market are one entry, and it is worth a little more because
    both list it.
    """
    markets: list[tuple[float, _RelatedBoard, list[_Contender], set[str]]] = []
    for points, other, shared in _boards_with_the_same_contenders(board, others):
        listed = next((entry for entry in markets if _is_the_same_market(entry[1], other)), None)
        if listed is None:
            markets.append((points, other, shared, {other.source}))
        else:
            listed[3].add(other.source)

    def _worth(entry) -> float:
        points, _, _, venues = entry
        more = RELATED_BOARDS_VENUE_POINTS * (len(venues) - 1)
        return points + min(more, RELATED_BOARDS_MOST_EXTRA_POINTS)

    markets.sort(key=lambda entry: (-_worth(entry), -entry[1].volume, entry[1].id))
    return [(other, shared) for _, other, shared, _ in markets]


def _boards_to_list(
    board: _RelatedBoard, ranked: Sequence[tuple[_RelatedBoard, list[_Contender]]]
) -> list[tuple[_RelatedBoard, list[_Contender]]]:
    """The four boards a page lists, in ranked order.

    They are the first four, except where those leave a quarter of this board out. Four
    of a basketball title's top six can play in the West, and the West has four boards of
    its own: listing those says nothing about the East's favorites.
    """
    held = sum(row.probability for row in _leading_contenders(board))
    left, listed, named = list(ranked), [], set()

    def _brings_in_enough(entry) -> bool:
        new = sum(row.probability for row in entry[1] if row.outcome_id not in named)
        return new >= RELATED_BOARDS_NEW_SHARE * held

    while left and len(listed) < RELATED_BOARDS_LIMIT:
        best = next(filter(_brings_in_enough, left), left[0])
        left.remove(best)
        listed.append(best)
        named.update(row.outcome_id for row in best[1])
    return sorted(listed, key=ranked.index)


async def _related_boards(db: AsyncSession, market_id: int) -> list[dict]:
    """The open boards about this board's top contenders, most closely related first.

    Each is ``{"id", "name", "shared": [{"outcome_id", "name"}]}``, and ``shared`` is
    this board's own rows, so a page can name them as its standings do.

    FAILS OPEN: an error, or a database too slow for the budget, costs the list and
    never the games it is served beside. The savepoint is always rolled back and never
    released, because only a rollback gives the connection its own statement limit back.
    """
    try:
        savepoint = await db.begin_nested()
        try:
            return await _read_related_boards(
                db, market_id, new_chart_deadline(RELATED_BOARDS_BUDGET_MS)
            )
        finally:
            await savepoint.rollback()
    except Exception:
        logger.warning("related boards not read for market %s", market_id, exc_info=True)
        return []


async def _read_related_boards(db: AsyncSession, market_id: int, deadline: float) -> list[dict]:
    # events.py imports this module at load time, so the reverse import is lazy.
    from app.routes.events import _related_futures_withheld_ids, _search_next_team_key

    listing = select(
        FuturesMarket.id,
        FuturesMarket.name,
        FuturesMarket.source,
        FuturesMarket.external_id,
        FuturesMarket.status,
        FuturesMarket.event_id,
        FuturesMarket.market_type,
        FuturesMarket.market_tier,
        FuturesMarket.mutually_exclusive,
        FuturesMarket.volume,
        FuturesMarket.llm_league,
        FuturesMarket.llm_sport_category,
        FuturesMarket.market_metadata["polymarket_event_slug"].astext.label("event_slug"),
        Sport.key.label("sport_key"),
    ).outerjoin(Sport, Sport.id == FuturesMarket.sport_id)
    await apply_chart_statement_timeout(db, deadline)
    here = (await db.execute(listing.where(FuturesMarket.id == market_id))).first()
    if (
        here is None
        or here.status != "open"
        or here.event_id is not None
        or here.market_type != "field"
        or here.llm_sport_category in (None, NO_SPORT_CATEGORY)
        or _search_next_team_key(here) is not None
    ):
        return []
    play = _play_of_board(here)
    if play is None:
        return []

    now = datetime.now(timezone.utc)
    await apply_chart_statement_timeout(db, deadline)
    pool = await db.execute(
        listing.where(
            # What `/browse` offers, so every board listed is one the site lists.
            FuturesMarket.status == "open",
            FuturesMarket.event_id.is_(None),
            or_(FuturesMarket.resolution_date.is_(None), FuturesMarket.resolution_date >= now),
            ~FuturesMarket.name.ilike("% vs %"),
            ~FuturesMarket.name.ilike("% vs. %"),
            _HAS_AN_OPTION,
            FuturesMarket.market_type == "field",
            FuturesMarket.llm_sport_category == here.llm_sport_category,
            FuturesMarket.id != market_id,
        )
        .order_by(FuturesMarket.volume.desc().nulls_last(), FuturesMarket.id)
        .limit(RELATED_BOARDS_POOL)
    )
    listings = {
        row.id: row
        for row in pool.all()
        if _play_of_board(row) == play and _search_next_team_key(row) is None
    }
    if not listings:
        return []
    await apply_chart_statement_timeout(db, deadline)
    boards = await _boards_with_their_top_rows(db, {here.id: here, **listings})
    board = boards.pop(here.id, None)
    if board is None:
        return []

    # Last season's board can still be open, with numbers its own page no longer
    # prints. Those go before copies are folded, so that board cannot stand in for this
    # season's.
    others = [
        other for _, other, _ in _boards_with_the_same_contenders(board, list(boards.values()))
    ][:RELATED_BOARDS_CHECKED]
    if not others:
        return []
    await apply_chart_statement_timeout(db, deadline)
    withheld = await _related_futures_withheld_ids(db, [board.id, *(o.id for o in others)])
    board, *others = (
        each._replace(rows=[row for row in each.rows if row.outcome_id not in withheld])
        for each in (board, *others)
    )
    await apply_chart_statement_timeout(db, deadline)
    moved = await _points_moved_since_yesterday(db, (board, *others), now)
    board, *others = (
        each._replace(rows=[row._replace(moved=moved.get(row.outcome_id)) for row in each.rows])
        for each in (board, *others)
    )
    return [
        {
            "id": other.id,
            "name": other.title,
            "shared": [{"outcome_id": row.outcome_id, "name": row.name} for row in shared],
        }
        for other, shared in _boards_to_list(board, _rank_related_boards(board, others))
    ]


def _play_of_board(row) -> tuple[str, bool] | None:
    """Whose game a board is about: its league, and whether women play it.

    ``None`` where the league has to be known and is not. It has to be in the four
    sports whose clubs play in one league each, because "Washington" is a contender in
    two football leagues. It is read from the venue's own id, the stored sport or the
    title. In other topics the topic is enough.
    """
    league = row.llm_sport_category
    if league in _ONE_LEAGUE_TEAM_CATEGORIES:
        sport_key = market_league_sport_key(
            row.source, row.external_id, row.event_slug
        ) or resolve_futures_league_sport_key(
            sport_key=row.sport_key,
            source=row.source,
            external_id=row.external_id,
            market_metadata={"polymarket_event_slug": row.event_slug},
            llm_league=row.llm_league,
            llm_sport_category=row.llm_sport_category,
            name=row.name,
        )
        league = detect_league(row.name, sport_key, row.llm_sport_category) or sport_key
    if league is None:
        return None
    return league, market_names_womens_play(row.name, row.sport_key, row.source, row.external_id)


async def _boards_with_their_top_rows(db: AsyncSession, listings: dict) -> dict[int, _RelatedBoard]:
    """Each board with its leading rows: a dozen still in doubt, and a dozen settled."""
    ranked = (
        select(
            FuturesOutcome.id,
            FuturesOutcome.market_id,
            FuturesOutcome.name,
            FuturesOutcome.team_id,
            FuturesOutcome.current_probability,
            func.row_number()
            .over(
                partition_by=(
                    FuturesOutcome.market_id,
                    FuturesOutcome.current_probability >= RELATED_BOARDS_SETTLED,
                ),
                order_by=(FuturesOutcome.current_probability.desc(), FuturesOutcome.id),
            )
            .label("place"),
        )
        .where(
            FuturesOutcome.market_id.in_(list(listings)),
            FuturesOutcome.current_probability >= RELATED_BOARDS_FLOOR,
        )
        .subquery()
    )
    top = await db.execute(select(ranked).where(ranked.c.place <= RELATED_BOARDS_ROWS))
    rows: dict[int, list[_Contender]] = {}
    for row in top.all():
        rows.setdefault(row.market_id, []).append(
            _Contender(row.id, row.name or "", row.team_id, float(row.current_probability))
        )
    return {
        market_id: _RelatedBoard(
            id=market_id,
            title=clean_market_display_name(futures_reader_name(listings[market_id])) or "",
            category=listings[market_id].llm_sport_category,
            rows=contenders,
            source=listings[market_id].source,
            tier=listings[market_id].market_tier,
            volume=float(listings[market_id].volume or 0),
            one_winner=listings[market_id].mutually_exclusive is True,
        )
        for market_id, contenders in rows.items()
    }


async def _points_moved_since_yesterday(
    db: AsyncSession, boards: Sequence[_RelatedBoard], now: datetime
) -> dict[int, float]:
    """How far each leading contender has moved since this time yesterday, where known.

    Read from the venue's own stored readings: the one that stood 24 hours ago, if it
    was confirmed in the day before that. A board's first day is left out, because its
    first numbers are still settling and are not a move.
    """
    day = timedelta(hours=24)
    standing = {
        row.outcome_id: row.probability
        for board in boards
        if board.source in ("kalshi", "polymarket")
        for row in _leading_contenders(board)
    }
    if not standing:
        return {}
    earlier = aliased(FuturesOddsSnapshot)
    at_this_time_yesterday = (
        select(earlier.id)
        .where(
            earlier.outcome_id == FuturesOutcome.id,
            earlier.bookmaker == FuturesMarket.source,
            earlier.captured_at <= now - day,
        )
        .order_by(earlier.captured_at.desc())
        .limit(1)
        .correlate(FuturesOutcome, FuturesMarket)
        .scalar_subquery()
    )
    readings = await db.execute(
        select(FuturesOddsSnapshot.outcome_id, FuturesOddsSnapshot.probability)
        .select_from(FuturesOutcome)
        .join(FuturesMarket, FuturesMarket.id == FuturesOutcome.market_id)
        .join(FuturesOddsSnapshot, FuturesOddsSnapshot.id == at_this_time_yesterday)
        .where(
            FuturesOutcome.id.in_(list(standing)),
            FuturesMarket.created_at <= now - 2 * day,
            FuturesOddsSnapshot.probability.is_not(None),
            or_(
                FuturesOddsSnapshot.captured_at >= now - 2 * day,
                FuturesOddsSnapshot.valid_until >= now - 2 * day,
            ),
        )
    )
    return {
        outcome_id: round((standing[outcome_id] - float(then)) * 100, 2)
        for outcome_id, then in readings.all()
    }


@router.get("/{market_id}/related-events")
async def get_related_events_cached(
    market_id: int,
    db: AsyncSession = Depends(get_db),
    fresh: bool = False,
):
    """Cached HTTP entry for ``GET /api/futures/{market_id}/related-events`` (<= 60 s).

    The games, and beside them the boards about the same contenders.
    """

    async def _build() -> dict:
        games = await get_related_events(market_id=market_id, db=db)
        return {**games, "related_boards": await _related_boards(db, market_id)}

    return await _futures_page_cache.serve_cached_or_build(
        key=_futures_page_cache.related_events_key(market_id),
        fresh=fresh,
        build=_build,
        ttl_for=_futures_page_cache.related_events_ttl,
    )


async def get_related_events(
    market_id: int,
    db: AsyncSession = Depends(get_db),
):
    """
    Get upcoming and live events related to a futures market.

    Finds events where home or away team has a linked outcome in this market.
    Live and upcoming games come first, the ones that decide most on this board
    before the rest (``_games_that_decide_most_first``), then the finished ones.
    """
    from app.models import Event, Team

    # Load market with outcomes (need team_ids)
    result = await db.execute(
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(FuturesMarket.id == market_id)
    )
    market = result.scalar_one_or_none()
    if not market:
        raise HTTPException(status_code=404, detail="Market not found")

    # Get all team_ids from linked outcomes
    team_ids = [o.team_id for o in market.outcomes if o.team_id is not None]
    if not team_ids:
        return {
            "market_id": market_id,
            "market_name": market.name,
            "events": [],
        }

    # ═══ A FIELD OF PLAYERS HAS NO TEAM PRICE (#8627) ═══
    #
    # `/futures/209` — NL MVP — printed "Chicago Cubs 1%" under "Each team's
    # odds in this market" while its own hero read 100% for Pete
    # Crow-Armstrong, a Cub. This map was keyed by `team_id` and written
    # last-wins, so on a player field every Cub collapsed onto whichever row
    # came last (Nico Hoerner, 0.01) and the strip labelled his price as the
    # team's.
    #
    # Two outcomes sharing a team is structural proof the outcomes are not the
    # teams, and that holds for every row of the market, including a team that
    # happens to carry one player. So a player field serves each team's LEADING
    # outcome (highest price, lowest id on a tie, never insertion order) and
    # says `outcome_is_team: False`; the client names the player, not the team.
    # A team field (one outcome per team) is served exactly as before.
    #
    # ONE MISLINKED OUTCOME IS NOT A PLAYER FIELD. The World Series market
    # (114584) links "Los Angeles Angels" to the Dodgers' team id, so the
    # Dodgers group held two outcomes and the whole market read as a field of
    # players: every row "Each team's leading player" over team names. A group
    # holding an outcome that names its own team is a team row — that outcome
    # is the team's price — and only a group of several outcomes with none
    # naming the team proves a player field. Team names are read only when some
    # group holds several outcomes.
    outcomes_by_team: dict[int, list] = {}
    for o in market.outcomes:
        if o.team_id:
            outcomes_by_team.setdefault(o.team_id, []).append(o)

    multi_team_ids = [tid for tid, group in outcomes_by_team.items() if len(group) > 1]
    team_names: dict[int, str] = {}
    if multi_team_ids:
        names_result = await db.execute(
            select(Team.id, Team.name).where(Team.id.in_(multi_team_ids))
        )
        team_names = {tid: name for tid, name in names_result.all() if name}

    # ═══ A LEG THE MARKET'S OWN PAGE REFUSES IS REFUSED HERE TOO (#11579) ═══
    #
    # `/futures/412` — KXNBAMIMP-26, last season's Most Improved Player, a board
    # Kalshi closed in September — read "No current prices for this market"
    # under All Outcomes (`prices_withheld: 59` of 59), while Games This Week on
    # the SAME screen printed "Rockets at Hawks · Nickeil Alexander-Walk… >99%".
    # This map read `current_probability` straight off the row and asked no
    # refusal at all.
    #
    # Called, never re-spelled: `_page_withheld_outcome_ids` is #8972's
    # composition of every refusal the detail route makes, stopped board
    # included. Imported here because `league_futures` imports this module.
    # The leader is picked on the SERVED value, so a refused 0.995 never takes
    # the row from a teammate whose price is shown, and a refused leader serves
    # `probability: None`, which the strip renders as no number.
    #
    # Fails open, loudly (gotcha #42, the direction events.py's rail gives): a
    # board the refusal cannot evaluate keeps its prices rather than losing the
    # strip.
    from app.routes.league_futures import _page_withheld_outcome_ids

    try:
        withheld = await _page_withheld_outcome_ids(db, market)
    except Exception:  # noqa: BLE001 - the strip survives an unevaluable refusal
        logger.warning(
            "futures related events: could not evaluate the price refusal for "
            "market %s; serving its prices unrefused",
            market.id,
            exc_info=True,
        )
        withheld = set()

    def _served_probability(o):
        # The route's served site (#6081's strict form): the leader is picked on
        # this value and the row prints it.
        if o.id in withheld:
            return None
        return float(o.current_probability) if o.current_probability is not None else None

    def _leader(group):
        return min(
            group,
            key=lambda x: (
                -(p if (p := _served_probability(x)) is not None else -1.0),
                x.id if x.id is not None else 0,
            ),
        )

    team_named = {
        tid: [o for o in group if _outcome_names_its_team(o.name, team_names.get(tid))]
        for tid, group in outcomes_by_team.items()
    }
    player_field = any(
        len(group) > 1 and not team_named[tid] for tid, group in outcomes_by_team.items()
    )

    # ═══ A TEAM WITH NOTHING SHOWN HAS NO ROW, AND A GAME WITH NO ROW IS NOT
    # SHOWN (#11579, second half) ═══
    #
    # The first half served `probability: None` for a refused leg, and the
    # number went away. The NAMES did not: `/futures/412` (v5913, shopper at
    # 390px) still printed "Each team's leading player in this market." over
    # ~2,700px of last season's MIP field in last season's rank order, while
    # All Outcomes on the same screen said "No current prices". A name picked
    # as a team's "leader" off a board the page refuses is a claim the page
    # has already declined to make.
    #
    # So a refused outcome is not a candidate at all: a team whose candidates
    # (its own named row, else its group) are all refused gets no entry, and
    # the event query below is keyed by the teams that DO have one, so a game
    # no shown team plays never takes a card slot. Every outcome refused ⇒ no
    # events ⇒ GamesThisWeek renders nothing (it returns null on an empty
    # list). The refusal failing open (`withheld = set()`) leaves this exactly
    # as before. A row that is unpriced but NOT refused is unchanged.
    team_outcome_map = {}
    for team_id, group in outcomes_by_team.items():
        named = team_named[team_id]
        candidates = [x for x in (named or group) if x.id not in withheld]
        if not candidates:
            continue
        o = _leader(candidates)
        team_outcome_map[team_id] = {
            # #10243: the row's identity, so a page holding the same market's
            # detail in another representation can print that row's own number
            # by id instead of this route's source value beside it.
            "outcome_id": o.id,
            "outcome_name": (
                reader_outcome_name(
                    getattr(o, "external_id", None),
                    o.name,
                    market_threshold_label(market),
                    market_name=getattr(market, "name", None),
                )
                or o.name
            ),
            "probability": _served_probability(o),
            "american_odds": None if o.id in withheld else o.current_american_odds,
            "rank": o.rank,
            "outcome_is_team": not player_field,
        }

    served_team_ids = list(team_outcome_map)
    if not served_team_ids:
        return {
            "market_id": market_id,
            "market_name": market.name,
            "events": [],
            "total_count": 0,
        }

    # Find events where either team is linked
    now = datetime.now(timezone.utc)
    week_ago = now - timedelta(days=1)  # Include recently completed games
    week_ahead = now + timedelta(days=7)

    # ═══ THIS MARKET'S SPORT IS A CONSTRAINT, NOT A HINT (#2553) ═══
    #
    # `/futures/1` — MLB World Series Winner — served five MLS soccer fixtures
    # under "Games This Week" during the MLB season: D.C. United at FC
    # Cincinnati, CF Montreal at Philadelphia Union, San Diego FC at Orlando
    # City. A reader needs no domain knowledge to see that D.C. United is not in
    # the World Series race.
    #
    # The join above is by `futures_outcomes.team_id`, and it did exactly what
    # it was told: outcome "Cincinnati Reds" carries the team id of FC
    # Cincinnati, "Philadelphia Phillies" carries Philadelphia Union's,
    # "San Diego Padres" carries San Diego FC's. A city name got matched across
    # sports when those outcomes were linked, and 2,762 outcomes site-wide are
    # linked to a team in the wrong sport (measured 2026-09-01). That corruption
    # is the matching layer's to repair and is filed separately — it is NOT
    # hand-patched here, and this route is not the place that would know how.
    #
    # But a futures market's related-games strip has no business showing a
    # fixture from another sport WHATEVER the team link says, and that is a
    # property of this query rather than of the data. So the sport is a WHERE
    # clause now: an MLB market can only surface baseball events, and the day a
    # link is repaired the strip is already correct instead of newly correct.
    #
    # Keyed off `llm_sport_category` through `sport_keys.py`, the single source
    # of truth, rather than `Event.sport_id == market.sport_id` — the market is
    # `baseball_mlb` and its own games arrive under `baseball_mlb` AND
    # `baseball_mlb_preseason`, so an id equality would drop real baseball.
    #
    # FAIL OPEN, NARROWLY. A market with no category, or a category the map does
    # not carry, gets the old behaviour — the alternative is emptying the strip
    # on every non-league market to fix a cross-sport bug, and an absent
    # category is not evidence of a wrong sport.
    #
    # ── …EXCEPT THAT "OTHER" IS NOT ABSENT, IT IS DECLINED (#7944) ───────────
    #
    # The paragraph above is true of a category that is missing and of one the
    # map does not carry. `NO_SPORT_CATEGORY` is neither: it is the value the
    # column holds when the venue was asked for a sport and said there isn't
    # one — the strongest evidence available that no fixture belongs here — and
    # it reached the fail-open branch only because `.get()` spells "declined"
    # and "unmapped" with the same `None`.
    #
    # A reader saw the difference on 2026-09-21. `/futures/61461617` — **2027
    # Steel Bridge National Champion**, a student engineering contest, badged
    # `other` by #7900 because Kalshi tags the series `Other` — rendered 21
    # college football fixtures under "Games This Week", captioned "Each team's
    # odds in this market". Liberty at Coastal Carolina, Clemson at California,
    # Texas A&M at LSU. The 52 outcomes are universities carrying NCAAF team
    # ids, which is the same cross-domain link corruption #2553 names above and
    # is likewise not repaired here.
    #
    # So: *absent* fails open, *declined* fails closed. Measured before it was
    # written (all statuses, 2026-09-22 04:4xZ): ONE market in the database has
    # this category and a team-linked outcome, and it is the contest — and NO
    # market with a NULL category has one, so the fail-open arm this preserves
    # is reached by nothing today. The clause costs zero correct strips and the
    # reason it is still worth a branch is that the badge rail has ~10,029 rows
    # left to page, every one of which can mint another honest blank.
    #
    # An early return rather than an unsatisfiable filter: there is no sport to
    # constrain to, so there is no query worth issuing. `total_count` is stated
    # (the no-links return above predates it) so a consumer of the empty strip
    # reads 0 instead of `undefined`.
    if market.llm_sport_category == NO_SPORT_CATEGORY:
        return {
            "market_id": market_id,
            "market_name": market.name,
            "events": [],
            "total_count": 0,
        }

    sport_prefix = (
        LLM_CATEGORY_TO_SPORT_PREFIX.get(market.llm_sport_category)
        if market.llm_sport_category
        else None
    )
    sport_filters = []
    if sport_prefix:
        sport_filters.append(
            or_(
                Sport.key == sport_prefix,
                # `startswith` and not a hand-built LIKE: the argument is
                # escaped and bound by SQLAlchemy, which is the half of gotcha
                # #45 that bites when a key contains an underscore — and every
                # key here does.
                Sport.key.startswith(f"{sport_prefix}_"),
            )
        )

    front_runners = sorted(
        served_team_ids, key=lambda tid: -(team_outcome_map[tid]["probability"] or 0.0)
    )[:RELATED_EVENTS_FRONT_RUNNERS]

    events_result = await db.execute(
        select(Event)
        .join(Sport, Sport.id == Event.sport_id)
        .options(selectinload(Event.sport), defer(Event.box_score_data, raiseload=True))
        .where(
            or_(
                Event.home_team_id.in_(served_team_ids),
                Event.away_team_id.in_(served_team_ids),
            ),
            Event.commence_time.between(week_ago, week_ahead),
            *sport_filters,
        )
        # Live first, then upcoming, then completed — Q438/CERT-1924: through
        # the shared clause, so a row that is live before its own kickoff sorts
        # with the scheduled games it is SERVED as, instead of being promoted
        # above nearer ones and then printed `scheduled` three lines later.
        .order_by(
            live_scheduled_settled_order(now),
            case(
                (
                    or_(
                        Event.home_team_id.in_(front_runners),
                        Event.away_team_id.in_(front_runners),
                    ),
                    0,
                ),
                else_=1,
            ),
            Event.commence_time.asc(),
        )
        .limit(RELATED_EVENTS_POOL)
    )
    events = list(events_result.scalars().all())

    # ── #5918/#5905: one fixture may not take two slots on this strip ─────────
    #
    # MEASURED ON PRODUCTION 2026-09-14 00:2xZ, `/api/futures/400/related-events`
    # ("La Liga Winner", the page a reader reaches from the La Liga hub). Three
    # pairs, each the same game twice, each exactly three hours apart:
    #
    #     15312069 Sevilla v Barcelona        19:00Z
    #     15307701 Sevilla v Barcelona        22:00Z
    #     15312070 Getafe v Málaga            12:00Z
    #     15307708 Getafe v Malaga            15:00Z
    #     15312067 Celta Vigo v Santander     16:30Z
    #     15307700 Celta Vigo v Santander     19:30Z
    #
    # On the page that reads "Barcelona at Sevilla" on two rows of "Games This
    # Week", three hours apart.
    #
    # THE THREE HOURS ARE THE WHOLE STORY, AND THEY ARE WHY ONE CALL FIXES BOTH
    # HALVES. The second row of each pair is a Kalshi-minted row whose
    # `commence_time` is the market's expected expiration, not kick-off (gotcha
    # #14) — `KALSHI_EXPECTED_EXPIRATION_PAD`, 180 minutes exactly. So the twins
    # are not near-misses a tolerance would have to reach: they are the SAME
    # MINUTE once the pad is subtracted, and they read as different games only
    # because it has not been. `recover_kalshi_occurrence_starts` runs at the
    # top of `fold_twin_events` for exactly this reason, so the fold's
    # same-minute soccer pass can then see one game where the raw columns show
    # two. Neither ran here: every other list surface reaches both through this
    # one call (`list_events`, search, the three league rails, the team rails,
    # the feed) and this strip reached neither.
    #
    # `Event.sport` is eagerly loaded on the query above, which is load-bearing
    # rather than incidental: `loaded_sport_key` answers `None` for an unloaded
    # relationship — deliberately, so the fold never emits IO inside a stage
    # wrapped in a bare `except` — and the soccer pass would then skip every row
    # on a soccer strip while looking like it ran. That is CERT-2805's finding
    # on the league rails, and the test for this change asserts the loader.
    #
    # The fold does not reorder. `live_scheduled_settled_order` is a five-group SQL
    # authority (#3946, #3211/D107, CERT-1924), and the survivors keep the order
    # the database gave them. Which games still have something to decide is the one
    # thing asked again below, of each row and with the rules that clause is made
    # of (`_game_is_undecided`), because only those are put in order of worth.
    #
    # Gotcha #42 as a whole stage: the fold improves the strip and is never a
    # precondition for having one. If it raises, the reader gets today's strip —
    # duplicates and all — rather than a 500 on a futures page.
    try:
        _fold = fold_twin_events(events)
        if _fold.dropped_ids:
            logger.info(
                "futures related events: market %s collapsed %d duplicate rows "
                "(dropped=%s)",
                market.id,
                len(_fold.dropped_ids),
                _fold.dropped_ids,
            )
        events = _fold.events
    except Exception:
        logger.exception(
            "futures related events: twin fold failed for market %s", market.id
        )

    # The cap is applied AFTER the fold and after the games are put in order, which
    # is the point of reading the whole week.
    #
    # No `set_committed_value` dance for `merged_sources` here, unlike the team
    # rails and the feed: this payload serves no probability for an event — id,
    # names, kick-off, status, scores and the linked outcome — so there is no
    # number that could disagree with the source list behind it. Taking the
    # union anyway would be a write-shaped operation on a row nothing reads it
    # from.
    formatted_events = []
    for event in events:
        # Determine which team in this event is linked to the market
        linked_teams = []
        for team_id in [event.home_team_id, event.away_team_id]:
            if team_id in team_outcome_map:
                side = "home" if team_id == event.home_team_id else "away"
                linked_teams.append({
                    "side": side,
                    "team_name": event.home_team_name if side == "home" else event.away_team_name,
                    **team_outcome_map[team_id],
                })

        formatted_events.append({
            "event_id": event.id,
            "home_team": event.home_team_name,
            "away_team": event.away_team_name,
            "commence_time": event.commence_time.isoformat(),
            # Q438: the lifecycle invariant, not the raw column. See
            # `app/utils/lifecycle.served_event_status`.
            "status": served_event_status(
                event.status, event.commence_time, datetime.now(timezone.utc)
            ),
            "sport": event.sport.key if event.sport else None,
            "home_score": event.home_score,
            "away_score": event.away_score,
            "undecided": _game_is_undecided(event, now),
            "linked_teams": linked_teams,
        })

    # The two numbers of one contest are its price (#2553), so they say nothing about
    # what another game is worth. Its games stay in time order.
    if not _is_one_contest(market):
        formatted_events = _games_that_decide_most_first(
            formatted_events, [_served_probability(o) for o in market.outcomes]
        )
    formatted_events = formatted_events[:RELATED_EVENTS_LIMIT]

    return {
        "market_id": market_id,
        "market_name": market.name,
        "events": formatted_events,
        "total_count": len(formatted_events),
    }


@router.get("/{market_id}/progression")
async def get_progression_cached(
    market_id: int,
    top_n: int = Query(32, ge=1, le=64, description="Max participants to return"),
    golf_card_receipt: Optional[str] = Query(
        None,
        max_length=64,
        description=(
            "Receipt of the GET /api/golf card snapshot the caller is displaying "
            "(UX-P271). Golf only. Binds the Win column to that exact snapshot "
            "rather than to whatever the cache holds at request time, which is not "
            "the same thing once the card has been served from an HTTP cache. The "
            "receipt actually applied is echoed back as `golf_card_receipt`."
        ),
    ),
    db: AsyncSession = Depends(get_db),
    fresh: bool = False,
):
    """Cached HTTP entry for ``GET /api/futures/{market_id}/progression`` (<= 60 s)."""
    return await _futures_page_cache.serve_cached_or_build(
        key=_futures_page_cache.progression_key(market_id, top_n, golf_card_receipt),
        fresh=fresh,
        build=lambda: get_progression(
            market_id=market_id,
            top_n=top_n,
            golf_card_receipt=golf_card_receipt,
            db=db,
        ),
        ttl_for=_futures_page_cache.subroute_ttl,
    )


async def get_progression(
    market_id: int,
    top_n: int = Query(32, ge=1, le=64, description="Max participants to return"),
    golf_card_receipt: Optional[str] = Query(
        None,
        max_length=64,
        description=(
            "Receipt of the GET /api/golf card snapshot the caller is displaying "
            "(UX-P271). Golf only. Binds the Win column to that exact snapshot "
            "rather than to whatever the cache holds at request time, which is not "
            "the same thing once the card has been served from an HTTP cache. The "
            "receipt actually applied is echoed back as `golf_card_receipt`."
        ),
    ),
    db: AsyncSession = Depends(get_db),
):
    """
    Get tournament progression table for a futures market.

    Given any market, finds sibling markets at different stages for the same
    sport/season and assembles a cross-stage pivot showing each participant's
    probability at each stage (e.g., Make Cut → Top 20 → Top 10 → Top 5 → Win).
    """
    # Load starting market
    result = await db.execute(
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(FuturesMarket.id == market_id)
    )
    market = result.scalar_one_or_none()
    if not market:
        raise HTTPException(status_code=404, detail="Market not found")

    sport_cat = market.llm_sport_category
    if not sport_cat:
        return {"sport": None, "stages": [], "participants": []}

    stages = get_stages_for_sport(sport_cat)
    if not stages:
        return {"sport": sport_cat, "stages": [], "participants": []}

    # --- Discover sibling markets ---
    sibling_markets: list[FuturesMarket] = [market]
    source_tournament_name = extract_tournament_name(market.name)

    # Method 1: DataGolf prefix matching
    # #10816: `source == "datagolf"` is what lets an index serve this. ILIKE never
    # uses a btree, so without it the plan walked every open futures row through
    # `ix_futures_markets_status` (64,581 discarded, 1,104 ms on production
    # 2026-10-10) to find 4 siblings; with it, the 395 DataGolf rows (3.4 ms,
    # same 4 ids). The `datagolf:` namespace is minted only by tasks/datagolf.py,
    # always with source="datagolf". The ILIKE stays the authority.
    dg_prefix = get_datagolf_prefix(market.external_id) if market.external_id else None
    if dg_prefix:
        dg_result = await db.execute(
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(
                FuturesMarket.source == "datagolf",
                FuturesMarket.external_id.ilike(f"{dg_prefix}:%"),
                FuturesMarket.id != market_id,
                FuturesMarket.status == "open",
            )
        )
        sibling_markets.extend(dg_result.scalars().unique().all())

    # Method 1b: Kalshi ticker suffix matching
    # Kalshi golf tickers: KX{TYPE}-{SUFFIX} where SUFFIX identifies the tournament
    # e.g., KXPGATOP10-ARPIPBM26 and KXPGAR3LEAD-ARPIPBM26 share suffix ARPIPBM26
    if len(sibling_markets) < 2 and market.external_id:
        kalshi_suffix = _extract_kalshi_suffix(market.external_id)
        if kalshi_suffix and len(kalshi_suffix) >= 4:
            ks_result = await db.execute(
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.outcomes))
                .where(
                    FuturesMarket.external_id.ilike(f"%-{kalshi_suffix}"),
                    FuturesMarket.id != market_id,
                    FuturesMarket.status == "open",
                )
            )
            sibling_markets.extend(ks_result.scalars().unique().all())

    # Method 2: Canonical key siblings
    # #9746: a key whose sport or league segment is EMPTY ("soccer::championship:2026")
    # names no competition, so `soccer::%:2026` is every league-less soccer market of
    # the season — a Colombian halftime page rendered UEFA Nations League groups as its
    # stages. A game-level market (event_id set) has no stages of its own either; its
    # league's season futures are not its progression.
    if (
        len(sibling_markets) < 2
        and market.canonical_market_key
        and market.event_id is None
    ):
        # Parse key: "sport:league:category:season" → find same sport:league:*:season
        parts = market.canonical_market_key.split(":")
        if len(parts) >= 4 and parts[0] and parts[1]:
            sport_part, league_part = parts[0], parts[1]
            season_part = parts[-1]
            # Search for markets sharing sport:league:*:season
            ck_result = await db.execute(
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.outcomes))
                .where(
                    FuturesMarket.canonical_market_key.ilike(
                        f"{sport_part}:{league_part}:%:{season_part}"
                    ),
                    FuturesMarket.id != market_id,
                    FuturesMarket.status == "open",
                )
            )
            sibling_markets.extend(ck_result.scalars().unique().all())

    # Method 3: Tournament name matching (fallback)
    # Only include markets whose extracted tournament name matches the source market
    if len(sibling_markets) < 2 and source_tournament_name:
        filters = [
            FuturesMarket.llm_sport_category == sport_cat,
            FuturesMarket.id != market_id,
            FuturesMarket.status == "open",
            FuturesMarket.event_id.is_(None),  # Not game-level
        ]
        if market.resolution_date:
            # Look for markets resolving within 30 days of this one
            window = timedelta(days=30)
            filters.append(
                FuturesMarket.resolution_date.between(
                    market.resolution_date - window,
                    market.resolution_date + window,
                )
            )
        scan_result = await db.execute(
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(*filters)
            .limit(100)
        )
        candidates = scan_result.scalars().unique().all()
        # Filter: must be same tournament AND not a game-level market
        for candidate in candidates:
            if is_game_level_market(candidate.name):
                continue
            candidate_name = extract_tournament_name(candidate.name)
            if tournament_names_match(source_tournament_name, candidate_name):
                sibling_markets.append(candidate)

    # Method 4: Cross-source sibling discovery (UX-P268 / #2661)
    # Methods 1-3 stop as soon as they have found A sibling, which answers "does
    # this tournament have other STAGES" but never asks "does it have other
    # SOURCES". Omega European Masters is the worked case: the DataGolf prefix scan
    # returns the four other DataGolf stages, so `len(sibling_markets) >= 2` and the
    # Kalshi "Omega European Masters Winner" — priced, open, and blended into the
    # /api/golf card the user is reading two lists above — is never looked for at
    # all. Without this pass the blend below has nothing to blend and the table
    # keeps publishing one source's raw price.
    #
    # Scoped so it only costs a query when it can pay: it runs solely when every
    # market found so far shares the primary's source, it asks for the other
    # sources by name, and it makes Postgres do the tournament-name narrowing
    # instead of shipping 100 unrelated markets and their outcomes to Python.
    # Measured on this tournament: 1 market / 162 outcomes in 13ms, against
    # Method 3's unfiltered 47 / 3,266.
    if (
        len(sibling_markets) >= 2
        and source_tournament_name
        and len({m.source for m in sibling_markets}) < 2
    ):
        # `source_tournament_name` is data, so neutralize LIKE metacharacters —
        # a tournament called "50_50 Open" must not match every 5-char prefix.
        name_needle = (
            source_tournament_name.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        cross_filters = [
            FuturesMarket.llm_sport_category == sport_cat,
            FuturesMarket.id != market_id,
            FuturesMarket.status == "open",
            FuturesMarket.event_id.is_(None),  # Not game-level
            FuturesMarket.source != market.source,
            FuturesMarket.name.ilike(f"%{name_needle}%", escape="\\"),
        ]
        if market.resolution_date:
            window = timedelta(days=30)
            cross_filters.append(
                FuturesMarket.resolution_date.between(
                    market.resolution_date - window,
                    market.resolution_date + window,
                )
            )
        cross_result = await db.execute(
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(*cross_filters)
            .limit(100)
        )
        for candidate in cross_result.scalars().unique().all():
            if is_game_level_market(candidate.name):
                continue
            candidate_name = extract_tournament_name(candidate.name)
            if tournament_names_match(source_tournament_name, candidate_name):
                sibling_markets.append(candidate)

    # Deduplicate by market ID
    seen_ids: set[int] = set()
    unique_markets: list[FuturesMarket] = []
    for m in sibling_markets:
        if m.id not in seen_ids:
            seen_ids.add(m.id)
            unique_markets.append(m)

    # Filter out non-golf false positives (soccer, esports, etc.) for golf markets
    if sport_cat == "golf":
        from app.routes.golf import _is_golf_market
        unique_markets = [m for m in unique_markets if _is_golf_market(m)]

    # --- Classify each market into a stage ---
    # The first market classified into a stage is that stage's PRIMARY: it alone
    # decides which participants the stage has a row for. A further market at the
    # same stage is SECONDARY — it contributes a price to participants that already
    # merge, but never introduces a participant of its own.
    #
    # UX-P268 (#2661): a tournament can carry one stage from two sources (Omega
    # European Masters has a Kalshi "Winner" and a DataGolf "- Winner"). Keeping only
    # the first meant publishing one source's raw price while the /api/golf card
    # published the blend, so one golfer read 5.8% on the card and 4.5% in the table.
    # Letting the secondary market define rows too is NOT the fix: 15 of its 162
    # outcomes do not merge and 7 of those outrank the display cut, so "Eugenio
    # Chacarra" and "Eugenio Lopez-Chacarra" would both render, as would "Angel
    # Ayora" and "Angel Ayora Fanegas".
    stage_markets: dict[str, FuturesMarket] = {}
    stage_secondary_markets: dict[str, list[FuturesMarket]] = defaultdict(list)
    for m in unique_markets:
        stage_key = classify_market_stage(
            m.name, m.external_id, m.market_tier, stages
        )
        if not stage_key:
            continue
        if stage_key in stage_markets:
            stage_secondary_markets[stage_key].append(m)
        else:
            stage_markets[stage_key] = m

    if len(stage_markets) < 1:
        return {"sport": sport_cat, "stages": [], "participants": []}

    # --- Build participant cross-reference ---
    # outcome merge key → {name, team_id, probabilities by stage, ...}
    participants: dict[str, dict] = {}

    # Load team info for team_id lookups
    all_team_ids = set()
    for m in stage_markets.values():
        for o in m.outcomes:
            if o.team_id:
                all_team_ids.add(o.team_id)

    team_info: dict[int, dict] = {}
    if all_team_ids:
        team_result = await db.execute(
            select(Team).where(Team.id.in_(all_team_ids))
        )
        for t in team_result.scalars().all():
            team_info[t.id] = {
                "logo_url": t.logo_url_small or t.logo_url,
                "primary_color": t.primary_color,
                "record": t.current_record,
                "conference": (t.standings_data or {}).get("conference"),
            }

    for stage_key, m in stage_markets.items():
        for o in m.outcomes:
            merge_key = _progression_merge_key(o)
            if merge_key not in participants:
                t_info = team_info.get(o.team_id) if o.team_id else None
                participants[merge_key] = {
                    "name": o.name,
                    "team_id": o.team_id,
                    "logo_url": t_info["logo_url"] if t_info else None,
                    "primary_color": t_info["primary_color"] if t_info else None,
                    "conference": t_info["conference"] if t_info else None,
                    "record": t_info["record"] if t_info else None,
                    "probabilities": {},
                    "changes_24h": {},
                    "status": {},
                }
            p = participants[merge_key]
            prob = float(o.current_probability) if o.current_probability is not None else None
            p["probabilities"][stage_key] = prob
            # #10248 D5 — `reader_change_24h`.
            chg = reader_change_24h(
                m, o.id, o.current_probability, o.probability_change_24h
            )
            if chg:
                p["changes_24h"][stage_key] = float(chg)
            # Detect clinched / eliminated
            if prob is not None:
                if prob >= 0.999:
                    p["status"][stage_key] = "clinched"
                elif prob <= 0.001:
                    p["status"][stage_key] = "eliminated"
            # Update team_id if we found one in a later stage
            if o.team_id and not p["team_id"]:
                p["team_id"] = o.team_id
                t_info = team_info.get(o.team_id)
                if t_info:
                    p["logo_url"] = t_info["logo_url"]
                    p["primary_color"] = t_info["primary_color"]
                    p["conference"] = t_info["conference"]
                    p["record"] = t_info["record"]

    # --- Blend same-stage sources into one number per participant ---
    # "The blend is the product": where two sources price the same stage, a
    # participant's number is the unweighted mean of the sources that name them —
    # the same rule GET /api/golf uses for its card, so the two surfaces agree.
    # A participant absent from the primary market is skipped, which is what keeps
    # the row set identical to the single-source response. The mean is taken over
    # every contributing source at once, so the published number does not depend on
    # which market happened to be primary.
    for stage_key, extra_markets in stage_secondary_markets.items():
        prob_contrib: dict[str, list[float]] = defaultdict(list)
        change_contrib: dict[str, list[float]] = defaultdict(list)
        for m in extra_markets:
            for o in m.outcomes:
                merge_key = _progression_merge_key(o)
                if merge_key not in participants:
                    continue  # secondary-only participant: never becomes a row
                if o.current_probability is not None:
                    prob_contrib[merge_key].append(float(o.current_probability))
                # #10248 D5 — `reader_change_24h`.
                chg = reader_change_24h(
                    m, o.id, o.current_probability, o.probability_change_24h
                )
                if chg is not None:
                    change_contrib[merge_key].append(float(chg))

        for merge_key, extra_probs in prob_contrib.items():
            p = participants[merge_key]
            primary_prob = p["probabilities"].get(stage_key)
            sources = (
                extra_probs if primary_prob is None
                else [primary_prob, *extra_probs]
            )
            # Quantize each source to 3dp before averaging, then quantize the mean.
            # This is not cosmetic: it is GET /api/golf's own arithmetic
            # (`golf.py` rounds every per-source price to 3dp, means them, and
            # rounds again), and reproducing it is the difference between the two
            # surfaces agreeing and merely getting closer. Averaging the raw prices
            # instead still left 4 of 15 golfers printing two different numbers —
            # Wallace 5.7% against the card's 5.8% — because a 0.0002 gap survives
            # into the first decimal the page renders. Single-source stages never
            # reach this line, so their raw values are untouched.
            blended = round(mean([round(v, 3) for v in sources]), 3)
            p["probabilities"][stage_key] = blended
            # Clinched/eliminated is a claim about the number we publish, so it is
            # recomputed from the blend rather than left on the primary's verdict.
            p["status"].pop(stage_key, None)
            if blended >= 0.999:
                p["status"][stage_key] = "clinched"
            elif blended <= 0.001:
                p["status"][stage_key] = "eliminated"

        for merge_key, extra_changes in change_contrib.items():
            p = participants[merge_key]
            primary_change = p["changes_24h"].get(stage_key)
            p["changes_24h"][stage_key] = mean(
                extra_changes if primary_change is None
                else [primary_change, *extra_changes]
            )

    # --- One clock: the card is the authority for the number it publishes ---
    # UX-P270 / CERT-740. Applied AFTER the blend so it overrides it, and BEFORE
    # the sort below so the table is ordered by the numbers it actually prints
    # rather than by values the user never sees. Scoped to golf's `win` stage
    # because that is the only cell `GET /api/golf` also publishes: every other
    # stage, and every golfer the card does not carry, keeps the live blend and is
    # left strictly fresher. See `_golf_card_win_probabilities` for why the card
    # rather than this endpoint is the authority.
    #
    # UX-P271 / CERT-746: the page names WHICH card it is holding, because the one
    # this process would read now is not necessarily the one on the user's screen.
    applied_card_receipt: Optional[str] = None
    if sport_cat == "golf" and "win" in stage_markets:
        card_wins, applied_card_receipt, card_display = (
            await _golf_card_win_probabilities(
                source_tournament_name, golf_card_receipt
            )
        )
        for merge_key, card_prob in card_wins.items():
            p = participants.get(merge_key)
            if p is None:
                continue  # on the card, not in this market's field — never a row
            p["probabilities"]["win"] = card_prob
            display = card_display.get(merge_key)
            if display:
                p.setdefault("rendered_percents", {})["win"] = display[
                    "rendered_percent"
                ]
                # A raw live-source delta cannot describe a normalized card.
                # Adopt that card's complete-field dated comparison, including
                # its independent refusal, rather than subtract unlike scales.
                if display["change_24h"] is None:
                    p["changes_24h"].pop("win", None)
                else:
                    p["changes_24h"]["win"] = display["change_24h"]
            # Terminal state is a claim about the number we publish, so it is
            # recomputed from the published value rather than left on the blend's.
            p["status"].pop("win", None)
            if card_prob >= 0.999:
                p["status"]["win"] = "clinched"
            elif card_prob <= 0.001:
                p["status"]["win"] = "eliminated"

    # Sort participants by highest-stage probability (rightmost stage first)
    stage_order = sorted(stage_markets.keys(), key=lambda k: next(
        (s["order"] for s in stages if s["key"] == k), 0
    ), reverse=True)

    def sort_key(p: dict) -> tuple:
        for sk in stage_order:
            prob = p["probabilities"].get(sk)
            if prob is not None:
                return (1, prob)
        return (0, 0)

    sorted_participants = sorted(participants.values(), key=sort_key, reverse=True)[:top_n]

    # Build ordered stages response (only include stages that have markets)
    stages_response = []
    for stage in sorted(stages, key=lambda s: s["order"]):
        if stage["key"] in stage_markets:
            m = stage_markets[stage["key"]]
            stages_response.append({
                "key": stage["key"],
                "label": stage["label"],
                "order": stage["order"],
                "market_id": m.id,
                "market_name": m.name,
            })

    return {
        "sport": sport_cat,
        "tournament_name": source_tournament_name,
        "stages": stages_response,
        "participants": sorted_participants,
        # The card snapshot the Win column was actually bound to (UX-P271).
        # Echoed rather than assumed: when this differs from the receipt the page
        # sent, the page is holding a card this response could not bind to — an
        # LRU eviction, or a client older than the deploy — and it re-reads the
        # card past its HTTP cache so the two converge. Silence there would be the
        # original defect wearing a fix's clothes.
        "golf_card_receipt": applied_card_receipt,
    }


async def _golf_card_win_probabilities(
    tournament_name: Optional[str],
    requested_receipt: Optional[str] = None,
) -> tuple[dict[str, float], Optional[str], dict[str, dict]]:
    """The win probabilities the card is publishing, and the receipt they came from.

    Returns `(win_map, applied_receipt, display_map)`. The receipt pins both the
    server integer and its normalized comparison when present, preserving the
    original receipt for older unallocated cards. It is echoed to the caller so the
    page can tell whether the table bound to the card it is actually holding; see
    the module docstring of `app.utils.golf_card_snapshot` for why that matters.

    UX-P270 / CERT-740. The blend above reproduces the card's ARITHMETIC, and that
    is not enough to make the two numbers on `/categories/golf` agree, because they
    are not computed at the same MOMENT. `GET /api/golf` serves
    `bainluck:category:golf`, written hourly by the category precompute with a
    7,200 s TTL; this endpoint reads `futures_outcomes.current_probability` live.
    So the two surfaces read the same rows through different clocks and drift apart
    whenever a price moves between the snapshot and the request — during play the
    DataGolf poller rewrites those rows every 90 seconds. Reproducing the
    arithmetic more exactly cannot close a gap that is made of time.

    Two independently-clocked computations of one quantity cannot be made to agree;
    only ONE authority can. This returns the card's own published numbers so the
    win column can adopt them, which makes agreement true by construction rather
    than true-when-nothing-moved. The card is the authority and not the reverse
    because the reverse is unaffordable: `get_golf` is a ~1.5 s rebuild behind a
    45 ms cached read, and `/api/golf` additionally ships
    `max-age=300, stale-while-revalidate=60`, so even a live origin would be read
    through a browser cache this endpoint does not share.

    KNOWN AND DELIBERATE: the win column therefore inherits the card's staleness
    for the golfers the card carries. That is a trade, and it is the right way
    round — a user reading two different numbers for one golfer on one screen is
    the reported defect (#2661), whereas both numbers being equally old is the
    ordinary freshness budget of the page they are already reading. This does NOT
    re-open CERT-686, which blocked serving the golf tournament HEADLINE field from
    this cache: nothing here changes what the headline reads, and the rows the card
    does not carry keep their live blended value.

    UX-P271 / CERT-746 — WHICH card. "Adopt the card" and "adopt the card the
    browser is holding" are different, because `/api/golf` ships
    `public, max-age=300, stale-while-revalidate=60` while this endpoint sends no
    `Cache-Control` at all. A page can therefore render a card response up to 360 s
    old out of an HTTP cache while this request reads Redis now, and if the hourly
    precompute landed in between, adopting "the current card" reintroduces exactly
    the two numbers #2661 reports. UX-P270's page-side fingerprint cannot catch
    that: it is computed from the card response alone, so it is perfectly stable
    while the two clocks disagree.

    So the page names the snapshot it is holding, by a receipt over that snapshot's
    own contents, and this resolves THAT snapshot. The bind is exact at any card
    age within the cache window, because a receipt cannot come to mean different
    numbers — different numbers are a different receipt.

    Fails open in every direction — no Redis, no payload, no matching tournament,
    or a malformed entry all return `({}, None, {})` and leave the live blend in place.
    A receipt that cannot be resolved (Redis here is an LRU and may evict) does NOT
    silently fall through to a different snapshot's numbers pretending to be the
    requested one: the current card is adopted and its OWN receipt is echoed, so
    the mismatch is visible to the caller instead of being absorbed here.
    """
    if not tournament_name:
        return {}, None, {}

    from app.utils.golf_card_snapshot import (
        card_win_display_map,
        card_win_map,
        card_win_receipt,
        resolve_card_snapshot,
        snapshot_key,
    )

    try:
        import json as _json

        from app.routes.golf import GOLF_CATEGORY_CACHE_KEY
        from app.tasks.redis_state import get_async_redis_client

        rc = get_async_redis_client()
        try:
            # The requested snapshot first: it is what the user is looking at.
            # Only fall back to the current card when it cannot be resolved.
            if requested_receipt:
                pinned_raw = await rc.get(snapshot_key(requested_receipt))
                pinned = resolve_card_snapshot(
                    pinned_raw, requested_receipt, tournament_name
                )
                if pinned:
                    return pinned[0], requested_receipt, pinned[1]
            raw = await rc.get(GOLF_CATEGORY_CACHE_KEY)
        finally:
            await rc.aclose()
        if not raw:
            return {}, None, {}
        payload = _json.loads(raw)
    except Exception:
        logger.debug("golf card authority unavailable", exc_info=True)
        return {}, None, {}

    if not isinstance(payload, dict):
        return {}, None, {}
    for entry in payload.get("tournaments") or []:
        if not isinstance(entry, dict):
            continue
        card_name = entry.get("name")
        if not card_name or not tournament_names_match(tournament_name, card_name):
            continue
        published = card_win_map(entry)
        if not published:
            return {}, None, {}
        # Recomputed from the map actually being applied rather than read off the
        # payload's stamped field, so the echoed receipt always describes the
        # numbers this response carries — even if the stamp were stale or absent.
        display_map = card_win_display_map(entry)
        return published, card_win_receipt(published, display_map), display_map
    return {}, None, {}


def _progression_merge_key(outcome: FuturesOutcome) -> str:
    """Generate a merge key for cross-market participant matching.

    Priority: team_id (most reliable) > normalized name (fallback).

    Name normalization handles cross-source variations:
    - DataGolf: "Scheffler, Scottie" → "scottie scheffler"
    - Kalshi: "Yes: Scottie Scheffler" → "scottie scheffler"
    - Polymarket: "Scottie Scheffler" → "scottie scheffler"
    - Diacritics: "Skarsgård" → "skarsgard"
    - Suffixes: "Jr.", "Sr.", "III" stripped
    """
    if outcome.team_id:
        return f"team:{outcome.team_id}"
    return _progression_name_key(outcome.name or "")


# `_progression_name_key` is imported at the top of this module from
# `app.utils.golf_card_snapshot`, which owns it as of UX-P271.


# ---------------------------------------------------------------------------
# #7351 — the venue's own history, for the two ORDINARY chart readers
# ---------------------------------------------------------------------------
#
# PILLAR: TRUTH. SHIP: opening a generic Discover market shows its supported
# historical observations on the phone and the web, including history our
# periodic polls missed.
#
# `futures_odds_snapshots` is a sampler. Market 59165099 ("Will federal capital
# gains taxes be cut in 2026?") served ONE observation in its seven-day window
# while Kalshi's own candlesticks for the exact ticker held more. The venue
# history machinery already existed (`tasks/futures_chart_series_fill`) but only
# the concept envelope read it, and its cache is keyed by outcome NAME — unsafe
# for a single question, because every binary has a "Yes". These helpers read
# the identity-bound sibling cache (`utils/generic_market_history`) instead.
#
# WHAT THE READERS MAY AND MAY NOT DO WITH IT:
#   * a venue point is a REAL observation at a REAL instant: never interpolated,
#     never carried across a gap, never given a synthetic "now" endpoint;
#   * it passes `_drop_unsupported_snapshot_points` — the SAME canonical support
#     predicates as our own rows, asked of the point's own book, at read time;
#   * a capture is never displaced: venue points fill only the instants no
#     capture claims (`unclaimed_instants`), so every point served before this
#     change is served unchanged after it;
#   * nothing here touches current price, rank, movement, settlement or Field
#     metadata, and nothing is written to Postgres;
#   * no provider is ever called from a request. A cold page serves what it has
#     and asks the background lane ONCE, behind a per-market claim and an hourly
#     site-wide budget; the next ordinary read uses the result.


#: Captures in the requested window under which a read may ask the background
#: lane for one venue fill. A BOUNDED FETCH TRIGGER — see the call site: it is
#: counted in rows, so it is not, and does not claim to be, a judgement about
#: whether any individual line on the chart is thin.
_VENUE_FILL_THIN_CAPTURES = 20


class _GenericVenueHistory:
    """What the generic-history cache holds for ONE market, already vetted."""

    def __init__(self) -> None:
        self.applicable = False
        self.state = "not_applicable"
        self.rows: dict[int, list] = {}
        self.payload: Optional[dict] = None
        self.refusals: list[dict] = []
        self.unsupported_dropped = 0
        self.fill = "not_considered"
        self.thin_basis: Optional[str] = None
        #: Which tier ANSWERED — `cache` (Redis), `durable` (Postgres, #7807), or
        #: None when neither did. Published so the two-tier read is READABLE from
        #: the served payload rather than inferred from a chart that looks the
        #: same either way, which is the only way an after-check can tell the
        #: durable tier paid. It names a tier that produced a payload: a cold
        #: read reports None, because saying `cache` there would describe a tier
        #: that answered nothing.
        self.tier: Optional[str] = None
        #: #11157 — set by `/history` when an identity-admitted Yes/No pair was
        #: admitted cell by cell (`_venue_pair_admission`); None everywhere else,
        #: and then nothing about this market's served payload changes.
        self.pair_admission: Optional["_PairAdmission"] = None
        #: #11157 — why this bank's pair annotations did not verify, for an
        #: identity-admitted pair. Read by `/history` ALONE, which then refuses
        #: the series; the loader's rows stay master's for every other reader.
        self.pair_refusal: Optional[str] = None

    def in_window(self, cutoff: datetime, capture_rows: list, outcome_ids) -> list:
        """Venue rows at/after `cutoff` that no capture already speaks for."""
        if not self.rows:
            return []
        from app.utils.generic_market_history import unclaimed_instants

        captured: dict[int, list[datetime]] = defaultdict(list)
        for row in capture_rows:
            captured[row.outcome_id].append(row.captured_at)
        kept: list = []
        for oid in outcome_ids:
            rows = [r for r in self.rows.get(oid, ()) if r.captured_at >= cutoff]
            if not rows:
                continue
            # #7547 — the tier labels travel with the instants. Without them the
            # layering measures the venue's grain off the gaps it happens to see,
            # and a quiet minute-tier reads as coarse (see `unclaimed_instants`).
            free = unclaimed_instants(
                [r.captured_at for r in rows],
                captured.get(oid, ()),
                venue_tiers=[getattr(r, "tier", "") for r in rows],
            )
            kept.extend(r for r in rows if r.captured_at in free)
        return kept

    def describe(self, served_rows: list, *, scale_refused: Optional[str] = None) -> dict:
        """The reader's own statement of what it served and why — metadata only."""
        stamps = [r.captured_at for r in served_rows]
        payload = self.payload or {}
        block = {
            "state": self.state if not scale_refused else "refused",
            "tier": self.tier,
            "points_served": len(served_rows),
            "outcomes_served": len({r.outcome_id for r in served_rows}),
            "observed_from": min(stamps).isoformat() if stamps else None,
            "observed_through": max(stamps).isoformat() if stamps else None,
            "built_at": payload.get("built_at"),
            "fill_status": payload.get("status"),
            "scale": payload.get("scale"),
            "unsupported_points_withheld": self.unsupported_dropped,
            "fill": self.fill,
        }
        if self.pair_admission is not None:
            # #11157 — the halves of an admitted pair this response did not draw,
            # by reason. Their own counts: `unsupported_points_withheld` keeps
            # meaning the support filter, and a reader can tell all three apart.
            block["unpaired_points_withheld"] = self.pair_admission.unpaired
            block["incoherent_pair_points_withheld"] = self.pair_admission.incoherent
        if self.thin_basis:
            # What "thin" MEANT for this response. Stated so the trigger cannot be
            # read back as a claim that every sparse line on this chart was
            # repaired — it is the rule that decided whether to ask, nothing more.
            block["fill_trigger"] = self.thin_basis
        refusals = [r for r in self.refusals]
        if scale_refused:
            refusals.append({"scope": "reader", "reason": scale_refused})
        if refusals:
            block["refusals"] = refusals[:10]
        return block


def _venue_field_columns(
    market: FuturesMarket, charted_outcomes: list, venue_by_outcome: dict,
    *, field_complete: bool = True,
) -> tuple[Optional[str], dict]:
    """The venue's per-instant columns, plus the HOLE refusal if one has a gap.

    Lifted out of `_venue_scale_refusal` so the sparsity gate in
    `get_futures_history` can ask the structural half of the scale contract
    WITHOUT paying for the de-vig half (#7936). One predicate, two callers: a
    second copy would be free to answer differently from the reader it has to
    agree with, and disagreement is the whole defect this seam exists to avoid.

    🔴 #7954'S BYPASS IS INSIDE THIS FUNCTION, NOT BESIDE IT, and that is the
    point of the extraction. The board that does not squeeze has no whole-field
    operation for a venue point to be contemporaneous with, so it earns no hole
    refusal — and a gate that did not know it would go on discounting a series
    the reader draws. Both callers therefore pass `field_complete` and get the
    same verdict; `_venue_scale_refusal`'s own docstring carries the reasoning.

    The columns are returned alongside the verdict because the caller that needs
    both would otherwise build them twice over the same rows.
    """
    if not _venue_field_squeezable(market, charted_outcomes, field_complete=field_complete):
        return None, {}
    pair = _venue_pair_admission(
        market, charted_outcomes, venue_by_outcome, field_complete=field_complete
    )
    if pair is not None:
        return None, pair.columns
    charted_ids = {int(o.id) for o in charted_outcomes}
    venue_columns: dict[datetime, dict[int, float]] = defaultdict(dict)
    for oid, rows in venue_by_outcome.items():
        for row in rows:
            venue_columns[row.captured_at][int(oid)] = float(row.probability)
    for column in venue_columns.values():
        if set(column) != charted_ids:
            return "exclusive_field_incomplete_at_venue_instant", venue_columns
    return None, venue_columns


def _venue_field_squeezable(
    market: FuturesMarket, charted_outcomes: list, *, field_complete: bool = True
) -> bool:
    """Whether `/history` squeezes this board — the condition every venue-instant
    field question is asked under (#7954's bypass included)."""
    from app.routes.playoffs import _ALREADY_PROBABILITY_SOURCES
    from app.utils.ladder_monotonicity import cumulative_outcome_ladder

    unsqueezed_board = not field_complete and (
        getattr(market, "source", None) in _ALREADY_PROBABILITY_SOURCES
    )
    return (
        getattr(market, "mutually_exclusive", True) is not False
        and len(charted_outcomes) > 1
        and not unsqueezed_board
        and cumulative_outcome_ladder(
            [{"name": getattr(o, "name", "")} for o in charted_outcomes],
            dates=True, question=getattr(market, "name", None),
        ) is None
    )


class _PairAdmission(NamedTuple):
    """What the reader admitted of one identity-admitted, annotated Yes/No pair."""

    #: `(outcome_id, the row's OWN instant)` → the pair's knowledge time when the
    #: halves were quoted at different seconds, or None for an exact shared
    #: instant (#11160), whose knowledge time is its own.
    admitted: dict
    #: The pairs as columns for the reader's unchanged scale contract, keyed by
    #: knowledge time (`pair_at`, lane1's I7) — a key for the arithmetic only,
    #: never served as an observation time.
    columns: dict
    #: The field's venue rows with no peer beside them in this window.
    unpaired: int
    #: Rows of pairs refused by the coherence guard (`PAIR_COHERENCE_EPSILON`).
    incoherent: int


def _verify_pair_bank(
    accepted: dict,
    payload: Optional[dict],
    outcomes: list,
    *,
    market: Optional[FuturesMarket] = None,
) -> tuple[Optional[tuple], Optional[str]]:
    """`(pair, None)` when the bank's pair annotations verify for an identity-
    admitted Yes/No pair; `(None, None)` when pairing does not apply; `(None,
    reason)` when an annotation does not verify — `/history` then refuses the
    series; no other reader applies it (lane1's R1).

    IDENTITY IS RE-DERIVED HERE, never trusted from the bank (lane1's I3): the
    fill's own predicate (`async_binary_pair.paired_binary_leg_ids`), asked of the contracts the
    bank was built from, which `validate_payload` has already bound to these
    outcome rows. Any other market — multi-outcome, non-exclusive, wrong token,
    condition or leg — reads its bank exactly as before: annotations, if a bank
    somehow carried them, are not consulted.

    AN OLD BANK HAS NO ANNOTATION AND KEEPS TODAY'S RULE, with no inference
    (lane1's I2 / G9). A bank that HAS them must have them whole: each point's
    `peer_at` names a point in the other leg at exactly that raw instant, of the
    same tier, whose own `peer_at` names this one and whose `pair_at` agrees.
    `parse_points` has already checked what one point can answer alone (pair_at
    is the later instant, skew within S, not after the build) and DROPPED any
    annotation that failed, recording why; one dropped annotation is a refusal.
    """
    from app.utils.async_binary_pair import paired_binary_leg_ids

    if not any(
        p.peer_at is not None or p.pair_dropped
        for points in accepted.values() for p in points
    ):
        return None, None
    cached = (payload or {}).get("outcomes") or {}
    if not isinstance(cached, dict) or len(cached) != 2:
        return None, None
    entries = {
        int(key): entry
        for key, entry in cached.items()
        if str(key).isdigit() and isinstance(entry, dict) and int(key) in accepted
    }
    pair = paired_binary_leg_ids(outcomes, entries, market=market)
    if pair is None:
        return None, None
    dropped = next(
        (p.pair_dropped for oid in pair for p in accepted[oid] if p.pair_dropped), None
    )
    if dropped:
        return None, dropped
    oid_a, oid_b = pair
    at = {oid: {p.observed_at: p for p in accepted[oid]} for oid in pair}
    for oid, other in ((oid_a, oid_b), (oid_b, oid_a)):
        for point in accepted[oid]:
            if point.peer_at is None:
                continue
            peer = at[other].get(point.peer_at)
            if (
                peer is None
                or peer.peer_at != point.observed_at
                or peer.pair_at != point.pair_at
                or peer.tier != point.tier
            ):
                return None, "pair_annotation_unverified"
    return pair, None


def _tag_pair_partner(rows: list, pair: Optional[tuple]) -> None:
    """Give each row of a verified pair its partner leg's id; nothing when `pair` is None."""
    if pair is None:
        return
    oid_a, oid_b = pair
    for row in rows:
        if row.outcome_id == oid_a:
            row.pair_partner = oid_b
        elif row.outcome_id == oid_b:
            row.pair_partner = oid_a


def _venue_pair_admission(
    market: FuturesMarket, charted_outcomes: list, venue_by_outcome: dict,
    *, field_complete: bool = True,
) -> Optional[_PairAdmission]:
    """Admit identity-verified, annotated binary pairs without changing their clocks.

    Each admitted pair supplies the full contemporaneous denominator for
    #11995's display normalization. Its arithmetic key is (knowledge time,
    tier); each served point retains its OWN quote time and exposes the later
    knowledge time separately as `pair_known_at`.

    Missing peers, claimed halves and incompatible annotations stay refused.
    Polymarket's two tokens share one book, so a mixed pair across a move is
    also refused by the existing coherence guard. Kalshi's distinct ticker
    books can legitimately sum above or below one and keep that exemption.
    Identity, skew, one-to-one pairing and bank validation remain upstream.
    """
    from app.utils.async_binary_pair import pair_is_incoherent

    if not _venue_field_squeezable(market, charted_outcomes, field_complete=field_complete):
        return None
    charted_ids = {int(o.id) for o in charted_outcomes}
    if len(charted_ids) != 2:
        return None
    oid_a, oid_b = sorted(charted_ids)
    partner = {oid_a: oid_b, oid_b: oid_a}
    all_rows = [row for rows in venue_by_outcome.values() for row in rows]
    if not all_rows or any(
        getattr(row, "pair_partner", None) != partner.get(int(row.outcome_id))
        for row in all_rows
    ):
        return None
    at_b = {row.captured_at: row for row in venue_by_outcome.get(oid_b) or ()}
    one_book = getattr(market, "source", None) == "polymarket"
    admitted: dict = {}
    columns: dict = {}
    incoherent = 0
    for row_a in venue_by_outcome.get(oid_a) or ():
        row_b = at_b.get(row_a.peer_at) if row_a.peer_at is not None else None
        # A half whose peer is not in this window — never annotated, dropped by
        # the support filter, or claimed by a capture (lane1's I9) — stands
        # alone and is withheld below. Never a whole-series refusal.
        if row_b is None or row_b.peer_at != row_a.captured_at:
            continue
        if one_book and pair_is_incoherent(row_a.probability, row_b.probability):
            incoherent += 2
            continue
        # Keyed per tier too: two tiers may hold pairs sharing a knowledge time,
        # and each is its own column for the scale question (lane1's N3).
        columns[(row_a.pair_at, row_a.tier)] = {
            oid_a: float(row_a.probability), oid_b: float(row_b.probability)
        }
        stamp = None if row_a.captured_at == row_b.captured_at else row_a.pair_at
        admitted[(oid_a, row_a.captured_at)] = stamp
        admitted[(oid_b, row_b.captured_at)] = stamp
    return _PairAdmission(
        admitted, columns, len(all_rows) - len(admitted) - incoherent, incoherent
    )


def _venue_points_countable_as_density(
    market: FuturesMarket, charted_outcomes: list, venue_rows: list, charted_ids: set,
    *, field_complete: bool = True,
) -> int:
    """How many venue rows the SPARSE-WINDOW gate may count. Zero when refused.

    🔴 A REFUSED POINT IS NOT A POINT — #5898's rule, applied to the other kind of
    row. `_EXTEND_TIERS` asks "does this window hold enough to draw", and #7351
    answered it by adding admitted venue observations to the count. The word in
    that comment is ADMITTED, and the code counted every row `in_window` returned
    — including a series the reader was about to refuse WHOLE, three hundred lines
    below, on `_venue_scale_refusal`.

    WHAT A READER SAW. `/futures/60608901` served one point over one leg under its
    default 7-day tab and printed "Limited price history available", while the
    same route at `?hours=720` served ten points over ten legs. The extend that
    #7936 re-aimed at that market never ran at all: its durable venue bank holds
    170 observations inside the seven-day window, 93 of them on the single charted
    leg, so `1 + 93 < 20` was false and the gate stayed shut. Every one of those 93
    was then refused — `venue_history.points_served: 0`, reason
    `exclusive_field_incomplete_at_venue_instant` — so the density that closed the
    gate was never drawn. Measured on production 2026-09-22 07:4xZ over the six
    markets of #7936's cohort: all six sparse, all six refused, none extending.

    ONLY THE STRUCTURAL HALF OF THE CONTRACT IS ASKED, and deliberately. The hole
    check is one pass over rows already in memory; the de-vig half costs a
    `devigged_consensus_by_time` over every venue instant, and paying it here
    would run it twice on every healthy market for a question the gate can answer
    conservatively. So a series this admits may still be refused below — that is
    today's behaviour, unchanged — and a series this refuses is one the reader is
    certain to refuse. The error is one-directional and it is the safe direction:
    this can leave a gate shut that should open, and can never open one that
    should stay shut.

    NOT A NEW RULE ABOUT WHICH POINTS ARE DRAWN. Nothing here admits, converts or
    displaces a venue observation; the served series is untouched. This changes one
    integer, in one comparison, about how wide a window to read.
    """
    if not venue_rows:
        return 0
    # #8000 — `venue_rows` is the FIELD's rows in the window (every leg the bank
    # holds), not only the drawn ones: the hole question is about the field, and
    # a leg this chart does not draw is still a member of the denominator. The
    # COUNT is of the drawn rows — the density a reader will actually see — so
    # the healthy path counts exactly what it counted before.
    by_outcome: dict[int, list] = defaultdict(list)
    for row in venue_rows:
        if row.probability is not None:
            by_outcome[row.outcome_id].append(row)
    if not by_outcome:
        return 0
    hole, _columns = _venue_field_columns(
        market, charted_outcomes, by_outcome, field_complete=field_complete
    )
    if hole:
        return 0
    # #11157 — a pair half with no partner in its cell is withheld below, so it
    # is not density either.
    pair = _venue_pair_admission(
        market, charted_outcomes, by_outcome, field_complete=field_complete
    )
    if pair is not None:
        return sum(1 for oid, _at in pair.admitted if oid in charted_ids)
    return sum(1 for row in venue_rows if row.outcome_id in charted_ids)


def _venue_scale_refusal(
    market: FuturesMarket,
    charted_outcomes: list,
    venue_by_outcome: dict,
    outcome_time_groups: dict,
    devigged: dict,
    *,
    field_complete: bool = True,
    incomplete_board_divisor: Optional[float] = None,
) -> Optional[str]:
    """Refuse a missing denominator, never a complete field's display conversion.

    #11995 normalizes every complete one-winner field. Venue and archive
    columns therefore use that same rule at THEIR recorded field/pair instants,
    with each output point retaining its own observation time. A missing peer
    still refuses the column; today's field is never a historical denominator.
    """
    hole, columns = _venue_field_columns(
        market, charted_outcomes, venue_by_outcome, field_complete=field_complete
    )
    if hole:
        return hole
    if field_complete and _venue_field_squeezable(market, charted_outcomes, field_complete=field_complete):
        if columns:
            from app.utils.outcome_display import display_probability_divisor

            names = {o.id: getattr(o, "name", "") for o in charted_outcomes}
            question = getattr(market, "name", None)
            mutually_exclusive = getattr(market, "mutually_exclusive", True)
            if any(
                display_probability_divisor(
                    [
                        {"name": names.get(oid, ""), "probability": p}
                        for oid, p in column.items()
                    ],
                    mutually_exclusive=mutually_exclusive,
                    field_complete=field_complete,
                    question=question,
                )
                is None
                for column in columns.values()
            ) and any(
                abs(float(devigged[captured_at][oid]) - mean(raw_values)) > 5e-5
                for oid in venue_by_outcome
                for captured_at, raw_values in (outcome_time_groups.get(oid) or {}).items()
                if captured_at in devigged and oid in devigged[captured_at] and raw_values
            ):
                return "printed_scale_is_not_the_venue_raw_scale"
        return None
    if columns:
        # An incomplete field cannot adopt a book's separate vig conversion.
        # Preserve #7954's closed gate for sources that are not already prices.
        from app.utils.futures_history_basis import devigged_consensus_by_time

        printed = devigged_consensus_by_time(
            {at: {market.source: col} for at, col in columns.items()},
            mutually_exclusive=True, field_complete=False,
        )
        for at, column in columns.items():
            if any(abs(printed.get(at, {}).get(oid, raw + 1.0) - raw) > 5e-5
                   for oid, raw in column.items()):
                return "printed_scale_is_not_the_venue_raw_scale"
    # Unsqueezed fields retain the prior raw-scale guard for unrelated book
    # transformations; normalizing a non-exclusive or unknown field is refused.
    expected_divisor = (
        incomplete_board_divisor
        if (
            not field_complete
            and incomplete_board_divisor is not None
            and incomplete_board_divisor > 1.0
        )
        else 1.0
    )
    for oid in venue_by_outcome:
        for captured_at, raw_values in (outcome_time_groups.get(oid) or {}).items():
            point = devigged.get(captured_at)
            if point is None or oid not in point or not raw_values:
                continue
            if abs(float(point[oid]) - mean(raw_values) / expected_divisor) > 5e-5:
                return "printed_scale_is_not_the_venue_raw_scale"
    return None


def _venue_display_probabilities(
    market, outcomes: list, by_outcome: dict, *, field_complete: bool,
    pair: Optional[_PairAdmission] = None,
    incomplete_board_divisor: Optional[float] = None,
) -> dict:
    """Normalized full-field values keyed by (leg, its ORIGINAL observation time)."""
    from app.utils.outcome_display import normalize_display_probs

    hole, columns = _venue_field_columns(
        market, outcomes, by_outcome, field_complete=field_complete
    )
    if hole or not columns:
        return {}
    names = {o.id: getattr(o, "name", "") for o in outcomes}
    scale_incomplete = (
        not field_complete
        and incomplete_board_divisor is not None
        and incomplete_board_divisor > 1.0
    )
    printed = {}
    for at, column in columns.items():
        rows = [{"id": oid, "name": names.get(oid, ""), "probability": p}
                for oid, p in column.items()]
        if scale_incomplete:
            printed[at] = {
                r["id"]: round(r["probability"] / incomplete_board_divisor, 8)
                for r in rows
                if r["probability"] is not None
            }
        else:
            normalize_display_probs(
                rows, mutually_exclusive=getattr(market, "mutually_exclusive", True),
                field_complete=field_complete, question=getattr(market, "name", None),
                cap_over_100=False,
            )
            printed[at] = {r["id"]: r["probability"] for r in rows}
    values = {}
    for oid, rows in by_outcome.items():
        for row in rows:
            if pair is not None:
                if (oid, row.captured_at) not in pair.admitted:
                    continue
                at = (row.pair_at, row.tier)
            else:
                at = row.captured_at
            if oid in printed.get(at, {}):
                values[(oid, row.captured_at)] = printed[at][oid]
    return values


def _venue_rows_served(venue_cells: dict) -> list:
    """The venue observations a served timeline entry actually carries.

    Since the reader serves each of these at its OWN recorded instant, the cells
    ARE the served rows — every admitted observation in every (outcome, bucket)
    our own polls do not already fill densely (#7547; one row per cell before
    it). The `observed_from` / `observed_through` stamps `describe` builds from
    them are therefore real venue instants, and can be compared directly with
    the timestamps in the timeline.
    """
    return [row for cells in venue_cells.values() for rows in cells.values() for row in rows]


def _request_path_redis():
    """The Redis client a CHART READ is allowed to wait on (#7351).

    THE LATENCY MIDDLEWARE'S OWN SIGNATURE, ON PURPOSE — `socket_timeout=0.5,
    fast_fail=True`. Two reasons, and the second is a budget, not a preference:

      * the default client retries three times at up to 5 s each. A chart must
        lose its venue history to a sick Redis in about half a second, not hold
        the reader for fifteen;
      * `get_redis_client` caches ONE POOL PER DISTINCT SIGNATURE PER PROCESS, and
        the plan's 80 connections are shared by every process of both apps
        (#1197; `test_redis_pool_fits_the_shared_budget_1197` pins the signature
        set). The web process already holds this exact pool for the latency
        sampler, so this call is a dict lookup and adds NO pool and NO signature.
    """
    from app.tasks.redis_state import get_redis_client

    return get_redis_client(socket_timeout=0.5, fast_fail=True)


async def _load_generic_venue_history(
    market: FuturesMarket, charted_outcomes: list, exclusive_field_ids: set,
    db: Optional[AsyncSession] = None,
) -> _GenericVenueHistory:
    """Read + vet the venue history. NEVER raises, NEVER calls a provider.

    TWO TIERS, FAST ONE FIRST (#7807). Redis answers when it has the bank; when
    it does not — which #7563 measured is most of the time, because a 100 MB
    `allkeys-lru` instance evicts a rarely-read 35 KB value within hours — the
    durable copy in `durable_state_snapshots` answers instead. Only when BOTH
    miss is the chart cold. The payload is identical and goes through the
    identical `validate_payload` bindings either way: which tier held it is a
    fact about our storage, never about whether the series may be trusted.
    """
    venue = _GenericVenueHistory()
    try:
        from app.tasks.generic_market_history_fill import (
            declared_ttl_seconds,
            market_is_fillable,
            read_cached_history,
            read_durable_history,
            write_cached_history,
        )
        from app.utils.generic_market_history import (
            as_snapshot_rows,
            payload_built_at,
            validate_payload,
        )

        if not market_is_fillable(market, charted_outcomes):
            return venue
        venue.applicable = True
        # Off the loop: the sync client is bounded (gotcha #39), but bounded at
        # seconds, and a chart read must not hold every other request for them.
        now = datetime.now(timezone.utc)
        durable_trades = db is not None and bool(marked_trade_outcome_ids(market))
        expired_quotes = False
        if durable_trades:
            # Card, detail and chart all read the committed execution bank. A
            # failed Redis publish must not leave the chart on an older tape.
            payload = await read_durable_history(
                db, market.id, now=now, for_trade_retention=True
            )
            if payload is not None:
                venue.tier = "durable"
                built_at = payload_built_at(payload)
                ttl = declared_ttl_seconds(settled=bool(payload.get("market_settled")))
                expired_quotes = built_at is None or (now - built_at).total_seconds() > ttl
        else:
            payload = await asyncio.to_thread(
                read_cached_history, market.id, _request_path_redis()
            )
        if payload is not None and not durable_trades:
            venue.tier = "cache"
        elif payload is None and db is not None and not durable_trades:
            payload = await read_durable_history(db, market.id)
            if payload is not None:
                venue.tier = "durable"
                # Put it back in front of the next reader, with what is LEFT of
                # its declared life — never a fresh TTL, which would let a bank
                # outlive its own lifetime once per eviction. Best-effort in
                # every direction: this is an optimisation for the NEXT request
                # and may not cost this one its series. And ONLY into an empty
                # key (#10749): a fill may have cached a newer bank while this
                # read held the older one, and the older one must not cover it.
                built = payload_built_at(payload)
                if built is not None:
                    settled = bool(payload.get("market_settled"))
                    remaining = declared_ttl_seconds(settled=settled) - (
                        datetime.now(timezone.utc) - built
                    ).total_seconds()
                    if remaining > 0:
                        await asyncio.to_thread(
                            write_cached_history, market.id, payload,
                            settled=settled, rc=_request_path_redis(),
                            ttl_s=int(remaining), only_if_absent=True,
                        )
        if payload is None:
            venue.state = "cold"
            return venue
        venue.payload = payload
        accepted, venue.refusals = validate_payload(payload, market, charted_outcomes)
        # #11157 — a pair annotation is verified against the bank AS STORED,
        # before the support filter: a half that filter later drops is withheld
        # beside its peer, not mistaken for a forged one. A failure is RECORDED,
        # never applied here: this loader also feeds `/probability-timeline`,
        # which does not pair and keeps master's points (lane1's R1).
        pair, venue.pair_refusal = _verify_pair_bank(
            accepted, payload, charted_outcomes, market=market
        )
        for oid, points in accepted.items():
            points = [
                point for point in points
                if (point.tier == TRADE_EXECUTION_TIER and point.observed_at <= now)
                or (point.tier != TRADE_EXECUTION_TIER and not expired_quotes)
            ]
            rows = as_snapshot_rows(oid, market.source, points)
            supported = _drop_unsupported_snapshot_points(
                rows, charted_outcomes, exclusive_field_ids
            )
            venue.unsupported_dropped += len(rows) - len(supported)
            if supported:
                venue.rows[oid] = supported
        _tag_pair_partner([r for rows in venue.rows.values() for r in rows], pair)
        if any(r.get("scope") == "payload" for r in venue.refusals):
            venue.state = "refused"
        else:
            venue.state = "warm" if venue.rows else "empty"
    except Exception as exc:  # noqa: BLE001 — history enrichment never fails a chart
        logger.warning("generic venue history unavailable for market %s: %s",
                       getattr(market, "id", None), str(exc)[:200])
        venue.rows = {}
        venue.state = "unavailable"
    return venue


def _capture_lines(capture_rows: list) -> list[list[datetime]]:
    """Capture instants grouped PER OUTCOME — one list per line on the chart.

    `captures_are_coarse` must be handed lines and never a pooled stream: ten
    outcomes captured once an hour merge into a six-minute median gap, which
    reads as minute data and is ten hourly lines.
    """
    by_line: dict[int, list[datetime]] = defaultdict(list)
    for row in capture_rows:
        stamp = getattr(row, "captured_at", None)
        if stamp is not None:
            by_line[row.outcome_id].append(stamp)
    return list(by_line.values())


#: What `venue_history.fill_trigger` adds when #11162's per-line rule asked.
_LEG_ABSENT_BASIS = "fillable_line_absent_beside_dense_sibling"


def _leg_absent_beside_dense_sibling(
    venue: "_GenericVenueHistory", market, capture_rows: list,
    *, check_attempt: bool = True,
) -> bool:
    """#11162 — is one fillable line missing where its sibling was observed?

    The ROUTE half of `generic_market_history.leg_absent_beside_dense_sibling`,
    and the one place both chart readers ask it, so `/history` and
    `/probability-timeline` cannot reach different answers from the same
    captures. Passed to the planner as a COARSE-class reason, never as thin: it
    spends coarseness's share of the hour, so an empty chart is never queued
    behind a merely gapped one, and on a warm bank — which the planner refreshes
    on its own clock whatever the flags say — it changes nothing at all.

    🔴 AN ANSWERED ATTEMPT IS NOT ASKED AGAIN ON THIS RULE. Once a fill reached
    the venue for the bank this read holds, a line still absent is what the venue
    had to say: re-asking on a hole the venue could not fill is the quiet/purged
    contract asked every three hours for ever. A FAILED attempt (degraded, or a
    fetch/window error) answered nothing and stays eligible, the same split the
    settled-empty ceiling draws (`attempt_reached_the_venue`).

    Never raises: a chart is never failed by deciding whether to refill it.
    """
    try:
        from app.tasks.generic_market_history_fill import (
            _lifetime_hours,
            attempt_reached_the_venue,
            fillable_outcomes,
        )
        from app.utils.generic_market_history import (
            declared_hole_grains,
            leg_absent_beside_dense_sibling,
        )

        # The same gate `_consider_generic_history_fill` opens with: a market no
        # venue can fill, or a cache that could not be read, asks nothing.
        if not venue.applicable or venue.state == "unavailable":
            return False
        payload = venue.payload
        if check_attempt and payload is not None and attempt_reached_the_venue(payload):
            return False
        now = datetime.now(timezone.utc)
        # The SAME plan the fill would run for a market of this age (#11162 F1):
        # a recent hole is judged at the fine tier's grain, an old one at the
        # whole-life tier's, never at one grain for both.
        grains = declared_hole_grains(
            getattr(market, "source", None), _lifetime_hours(market, now)
        )
        if grains is None:
            return False
        fillable = fillable_outcomes(market)
        by_line: dict[int, list[datetime]] = defaultdict(list)
        for row in capture_rows:
            stamp = getattr(row, "captured_at", None)
            # Captures only. A settlement marker is a decoration on a settled
            # line, not an observation of trading.
            if stamp is None or getattr(row, "bookmaker", None) == "settlement":
                continue
            by_line[row.outcome_id].append(stamp)
        return leg_absent_beside_dense_sibling(
            by_line,
            fillable_lines={o.id for o in fillable},
            graded_lines={o.id for o in fillable if getattr(o, "is_winner", None) is not None},
            min_reference=_VENUE_FILL_THIN_CAPTURES,
            declared_grains=grains,
            window_end=now,
        )
    # (Load bearing for `scan_mutation_residue.py` Pass B: a bare `)` directly
    # above this handler reproduces `typeahead_outcome_arm_mutations:M2-NO-LIMIT`
    # verbatim — the same collision noted at `_consider_generic_history_fill`.)
    except Exception as exc:  # noqa: BLE001 — eligibility never fails a chart
        logger.warning("generic venue history: leg coverage check failed for %s: %s",
                       getattr(market, "id", None), str(exc)[:200])
        return False


#: What `venue_history.fill_trigger` adds when Call 392's internal-hole rule asked.
_INTERNAL_HOLE_BASIS = "captures_have_internal_hole"


def _has_internal_hole(
    venue: "_GenericVenueHistory", market, capture_rows: list,
    *, check_attempt: bool = True,
) -> bool:
    """#15871 / Call 392 — does any fillable line hold a >2-day internal capture hole?

    Both chart readers ask the same predicate over their capture rows so a busy
    chart with multi-day missed stretches still triggers a bounded fill while a
    busy chart with no hole stays untouched. Uses the same `attempt_reached_the_venue`
    short-circuit as `_leg_absent_beside_dense_sibling` so a silent venue is not
    re-asked endlessly while a `degraded` / 410-errored fill remains eligible.
    """
    try:
        from app.tasks.generic_market_history_fill import (
            attempt_reached_the_venue,
            fillable_outcomes,
        )

        if not venue.applicable or venue.state == "unavailable":
            return False
        payload = venue.payload
        if check_attempt and payload is not None and attempt_reached_the_venue(payload):
            return False
        fillable = fillable_outcomes(market)
        if not fillable:
            return False
        by_line: dict[int, list[datetime]] = defaultdict(list)
        for row in capture_rows:
            stamp = getattr(row, "captured_at", None)
            if stamp is None or getattr(row, "bookmaker", None) == "settlement":
                continue
            by_line[row.outcome_id].append(stamp)
        return captures_have_internal_hole(
            by_line,
            fillable_lines={o.id for o in fillable},
        )
    except Exception as exc:  # noqa: BLE001 — eligibility never fails a chart
        logger.warning("generic venue history: internal hole check failed for %s: %s",
                       getattr(market, "id", None), str(exc)[:200])
        return False


#: What `venue_history.fill_trigger` adds when #10955's moved-price rule asked.
_HEADLINE_MOVED_BASIS = "stored_price_moved_after_history"


def _headline_moved_past_history(
    venue: "_GenericVenueHistory", market, capture_rows: list,
    *, check_attempt: bool = True,
) -> bool:
    """#10955 — did a charted line's stored price move after its chart's last word?

    The ROUTE half of `generic_market_history.headline_moved_past_history`, asked
    by both chart readers so `/history` and `/probability-timeline` reach the
    same answer. Only for a market that already HAS a bank attempt: with none,
    the thin/coarse gates already decide, and this must not widen who gets a
    first fill. Never for a settled market or a graded line, because a
    settlement's stamp records a result, not a trade.

    Never raises: a chart is never failed by deciding whether to refill it.
    """
    try:
        from app.tasks.generic_market_history_fill import (
            _SETTLED_STATUSES,
            fillable_outcomes,
        )
        from app.utils.generic_market_history import (
            headline_moved_past_history,
            payload_attempted_at,
        )

        if not venue.applicable or venue.state == "unavailable":
            return False
        if check_attempt and venue.payload is None:
            return False
        if (getattr(market, "status", None) or "").lower() in _SETTLED_STATUSES:
            return False
        lines = {
            o.id: (o.current_probability, getattr(o, "price_changed_at", None))
            for o in fillable_outcomes(market)
            if getattr(o, "is_winner", None) is None
        }
        if not lines:
            return False
        captures: dict[int, list] = defaultdict(list)
        for row in capture_rows:
            # Captures only: a settlement marker is not an observation of trading.
            if row.outcome_id in lines and getattr(row, "bookmaker", None) != "settlement":
                captures[row.outcome_id].append(
                    (getattr(row, "captured_at", None), getattr(row, "probability", None))
                )
        return headline_moved_past_history(
            captures,
            lines,
            bank_attempted_at=payload_attempted_at(venue.payload) if check_attempt else None,
        )
    except Exception as exc:  # noqa: BLE001 — eligibility never fails a chart
        logger.warning("generic venue history: moved-price check failed for %s: %s",
                       getattr(market, "id", None), str(exc)[:200])
        return False


def _plan_and_dispatch_generic_history_fill(
    market, charted_outcomes: list, payload: Optional[dict], chart_is_thin: bool,
    chart_is_coarse: bool = False, headline_moved: bool = False,
    hole_only: bool = False,
) -> str:
    """Win the claim, spend it, hand it back if the broker refuses. Sync; run off-loop.

    THE DISPATCH LIVES IN THE ROUTE, NOT THE TASK MODULE — `test_no_task_dispatches
    _another_task` keeps `.apply_async` out of `app/tasks/`, the same bargain as
    `/api/events/{id}/history`'s on-demand chart backfill.
    """
    from app.tasks.generic_market_history_fill import plan_on_demand_fill, release_claim

    plan = plan_on_demand_fill(
        market, charted_outcomes, payload,
        chart_is_thin=chart_is_thin, chart_is_coarse=chart_is_coarse,
        headline_moved=headline_moved, hole_only=hole_only,
        rc=_request_path_redis(),
    )
    if not plan.get("enqueue"):
        return str(plan.get("reason"))
    try:
        from app.tasks import fill_generic_market_history

        fill_generic_market_history.apply_async(
            kwargs={"market_ids": [int(market.id)]}, queue="background",
        )
        return "requested"
    except Exception as exc:  # noqa: BLE001 — a broker hiccup must not hold the claim
        release_claim(market.id)
        logger.warning("generic venue history: dispatch failed for market %s: %s",
                       market.id, str(exc)[:200])
        return "dispatch_failed"


_pending_served_trade_refreshes: set[int] = set()


def request_served_trade_refreshes(
    candidates: dict[int, Sequence[str | None]],
) -> None:
    """Ask for the usual bounded background fill for trade-backed cards."""
    from app.services.generic_market_history_cache import read_history_bank
    from app.utils.generic_market_history import (
        REFRESH_AFTER_SECONDS,
        payload_age_seconds,
    )
    from app.utils.request_cache import schedule_background

    now = datetime.now(timezone.utc)
    due = {}
    for market_id, (source, contract, attempted_at) in candidates.items():
        if market_id in _pending_served_trade_refreshes:
            continue
        age = payload_age_seconds({"attempted_at": attempted_at}, now=now)
        if age is None or age > REFRESH_AFTER_SECONDS:
            due[market_id] = (source, contract)
    if not due:
        return

    def dispatch() -> None:
        for market_id, (source, contract) in due.items():
            # The card can still be cached after a fill has just finished.
            # Consult its newest attempt, including the worker's empty receipt.
            cached = read_history_bank(market_id, _request_path_redis)
            _plan_and_dispatch_generic_history_fill(
                SimpleNamespace(id=market_id, source=source, status="open"),
                [SimpleNamespace(external_id=contract)],
                cached,
                chart_is_thin=True,
            )

    async def run() -> None:
        try:
            await asyncio.to_thread(dispatch)
        finally:
            _pending_served_trade_refreshes.difference_update(due)

    _pending_served_trade_refreshes.update(due)
    schedule_background(run())


async def _consider_generic_history_fill(
    venue: _GenericVenueHistory, market: FuturesMarket, charted_outcomes: list,
    *, chart_is_thin: bool, chart_is_coarse: bool = False, headline_moved: bool = False,
    hole_only: bool = False,
) -> None:
    """Ask the background lane for this market's venue history, at most once."""
    if not venue.applicable or venue.state == "unavailable":
        return
    try:
        # PLAIN DATA crosses the thread boundary, never a live ORM row: an
        # attribute the session had expired would lazy-load from the worker
        # thread and raise `MissingGreenlet` (gotcha #6's family).
        from types import SimpleNamespace

        market_ref = SimpleNamespace(
            id=market.id, source=market.source,
            external_id=market.external_id, status=market.status,
            # #7736 — the planner needs the durable "this market held a bank
            # once" stamp to tell an EVICTED venue history from one that never
            # existed. Already-loaded column, so this is a dict reference and
            # not a lazy load; `bank_marker` is defensive about every shape.
            market_metadata=market.market_metadata,
        )
        outcome_refs = [
            SimpleNamespace(id=o.id, external_id=o.external_id) for o in charted_outcomes
        ]
        dispatch_args = (
            market_ref, outcome_refs, venue.payload, chart_is_thin,
            chart_is_coarse, headline_moved,
        )
        if hole_only:
            venue.fill = await asyncio.to_thread(
                _plan_and_dispatch_generic_history_fill,
                *dispatch_args,
                hole_only=True,
            )
        else:
            venue.fill = await asyncio.to_thread(
                _plan_and_dispatch_generic_history_fill,
                *dispatch_args,
            )
    # (Load bearing for `scan_mutation_residue.py` Pass B — without a line here
    # the closing paren above plus the bare `noqa` below reproduce
    # `typeahead_outcome_arm_mutations:M2-NO-LIMIT`'s replacement literal
    # verbatim and this file reads as mutation residue. Do not delete.)
    except Exception as exc:  # noqa: BLE001 — a chart never fails on its refill
        venue.fill = "error"
        logger.warning("generic venue history: fill consideration failed for %s: %s",
                       market.id, str(exc)[:200])


_SHORTER_FALLBACK_HOURS = 168
_SHORTER_FALLBACK_SECOND_STEP_HOURS = 24
_SHORTER_FALLBACK_FINAL_STEP_HOURS = 6


def _shorter_fallback_steps(*, hours: int, full_range: bool) -> tuple[int, ...]:
    """Return progressively shorter chart windows to serve on Call 121 fallback."""
    if full_range or hours > _SHORTER_FALLBACK_HOURS:
        return (
            _SHORTER_FALLBACK_HOURS,
            _SHORTER_FALLBACK_SECOND_STEP_HOURS,
            _SHORTER_FALLBACK_FINAL_STEP_HOURS,
        )
    if hours > _SHORTER_FALLBACK_SECOND_STEP_HOURS:
        return (_SHORTER_FALLBACK_SECOND_STEP_HOURS, _SHORTER_FALLBACK_FINAL_STEP_HOURS)
    if hours > _SHORTER_FALLBACK_FINAL_STEP_HOURS:
        return (_SHORTER_FALLBACK_FINAL_STEP_HOURS,)
    return ()


async def _is_large_chart_off_path_candidate(
    db: AsyncSession,
    *,
    market_id: int,
    hours: int,
    history_range: Optional[str],
    deadline: float,
) -> tuple[bool, FuturesMarket | None, str | None]:
    """Identify heavy long-range futures charts that must never build inline on web."""
    full_range = wants_full_range(history_range)
    res = await run_bounded_db_stage(
        db,
        deadline,
        lambda: db.execute(
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(FuturesMarket.id == market_id)
        ),
    )
    market = res.scalar_one_or_none()
    if asyncio.iscoroutine(market):
        market.close()
        return False, None, None
    if market is None:
        return False, None, None

    outcomes = list(getattr(market, "outcomes", None) or ())
    outcome_count = len(outcomes) or int(getattr(market, "total_outcomes", 0) or 0)
    is_large = (
        outcome_count >= LARGE_CHART_OUTCOME_THRESHOLD
        or (full_range and outcome_count >= LARGE_CHART_FULL_RANGE_OUTCOME_THRESHOLD)
    )
    if not is_large:
        try:
            row_res = await run_bounded_db_stage(
                db,
                deadline,
                lambda: db.execute(
                    select(func.max(FuturesChartCache.row_count)).where(
                        FuturesChartCache.market_id == market_id,
                        ~FuturesChartCache.scope_key.startswith("resp:"),
                    )
                ),
            )
            scalar_val = row_res.scalar_one_or_none()
            if asyncio.iscoroutine(scalar_val):
                scalar_val.close()
                scalar_val = 0
            max_rows = int(scalar_val or 0)
            is_large = max_rows >= LARGE_CHART_ROW_THRESHOLD
        except ChartBudgetExceeded:
            raise
        except Exception:  # noqa: BLE001 — slim stub sessions without FuturesChartCache
            is_large = False

    fingerprint = compute_market_fingerprint(
        [o.id for o in outcomes],
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        source=getattr(market, "source", None),
    )
    return is_large, market, fingerprint


async def _serve_shorter_fallback_response(
    *,
    db: AsyncSession,
    route_kind: str,
    market: FuturesMarket | None,
    hours: int,
    full_range: bool,
    resp_scope: str | None,
    enqueued: bool,
    fallback_steps: tuple[int, ...],
    fallback_build_for_hours,
    preparing: bool = True,
) -> Response:
    """Build and return a Call 121 HTTP 200 shorter chart + preparing metadata."""
    if not fallback_steps:
        raise HTTPException(status_code=504, detail="Chart history timed out")

    fallback_payload: dict | None = None
    last_hours = fallback_steps[-1]
    for step_h in fallback_steps:
        try:
            fallback_payload = dict(await fallback_build_for_hours(step_h))
            last_hours = step_h
            break
        except HTTPException as exc:
            if exc.status_code != 504:
                raise
            if hasattr(db, "rollback"):
                await safe_rollback(db)
        except ChartBudgetExceeded:
            if hasattr(db, "rollback"):
                await safe_rollback(db)

    if fallback_payload is None:
        raise HTTPException(status_code=504, detail="Chart history timed out")

    served_hours = int(fallback_payload.get("actual_hours") or last_hours)
    is_preparing = bool(preparing)
    fallback_payload["preparing"] = is_preparing
    fallback_payload["preparing_full_range"] = bool(full_range) if is_preparing else False
    if resp_scope is not None:
        fallback_payload["preparing_scope"] = resp_scope
    fallback_payload["requested_hours"] = int(hours)
    fallback_payload["served_hours"] = served_hours
    if is_preparing:
        fallback_payload["retry_after_seconds"] = 20
        if route_kind in {"hist", "reghist"}:
            existing_vh = fallback_payload.get("venue_history")
            if isinstance(existing_vh, dict):
                fallback_payload["venue_history"] = {**existing_vh, "fill": "requested"}
            else:
                fallback_payload["venue_history"] = {
                    "fill": "requested",
                    "status": "preparing",
                }

    safe_route = "hist" if route_kind in {"hist", "reghist"} else "tl"
    safe_range = "full" if full_range else "window"
    safe_market_id = int(
        getattr(market, "id", 0) or fallback_payload.get("market_id") or 0
    )
    logger.info(
        "futures_chart_shorter_fallback route=%s market_id=%d range=%s served_hours=%d enqueued=%s preparing=%s",
        safe_route,
        safe_market_id,
        safe_range,
        int(served_hours),
        bool(enqueued),
        is_preparing,
    )
    headers = {
        "X-Feed-Cache": "shorter-fallback",
        "Cache-Control": "no-store",
    }
    if is_preparing:
        headers["Retry-After"] = "20"
    return Response(
        content=_futures_page_cache._encode_body(fallback_payload),
        media_type="application/json",
        status_code=200,
        headers=headers,
    )


_SHORT_BUILT_AHEAD_MAX_AGE_SECONDS = 60.0


def _is_recent_short_built_ahead(
    resp_res,
    *,
    max_age_seconds: float = _SHORT_BUILT_AHEAD_MAX_AGE_SECONDS,
) -> bool:
    """Return True when a short-window chart-store response was built within max_age_seconds."""
    built_at = getattr(resp_res, "built_at", None)
    if not isinstance(built_at, datetime):
        return False
    aware_built_at = (
        built_at if built_at.tzinfo is not None else built_at.replace(tzinfo=timezone.utc)
    )
    return (datetime.now(timezone.utc) - aware_built_at).total_seconds() <= max_age_seconds


def _response_from_cached_chart_read(
    *,
    resp_res,
    route_kind: str,
    full_range: bool,
    fresh: bool,
    page_cache_key: tuple,
    market: Optional[FuturesMarket],
    allow_stale: Optional[bool] = None,
) -> Response:
    if not fresh and not resp_res.stale:
        resolved_full = bool(
            full_range
            and isinstance(getattr(market, "status", None), str)
            and market.status.lower() == "resolved"
        )
        ttl = (
            _futures_page_cache.RESOLVED_TIMELINE_TTL
            if (route_kind == "tl" and resolved_full)
            else _futures_page_cache.SUBROUTE_TTL
        )
        allow_stale_l1 = True if allow_stale is None else bool(allow_stale)
        if not allow_stale_l1:
            built_at = getattr(resp_res, "built_at", None)
            if isinstance(built_at, datetime):
                aware_built_at = (
                    built_at if built_at.tzinfo is not None else built_at.replace(tzinfo=timezone.utc)
                )
                remaining_ttl = _SHORT_BUILT_AHEAD_MAX_AGE_SECONDS - (
                    datetime.now(timezone.utc) - aware_built_at
                ).total_seconds()
                ttl = min(ttl, remaining_ttl)
            else:
                ttl = 0.0
        if ttl > 0.0:
            _futures_page_cache.write(page_cache_key, resp_res.body_bytes, ttl, allow_stale=allow_stale_l1)
    return Response(
        content=resp_res.body_bytes,
        media_type="application/json",
        headers={"X-Feed-Cache": "chart-store-stale" if resp_res.stale else "chart-store"},
    )


async def _handle_chart_budget_fallback(
    *,
    db: AsyncSession,
    route_kind: str,
    market_id: int,
    hours: int,
    top_n: int,
    history_range: Optional[str],
    fresh: bool,
    page_cache_key: tuple,
    cacheable_resp: bool,
    fallback_build_for_hours,
) -> Response:
    """Serve kept resp:* or shorter chart when an inline request build times out."""
    if hasattr(db, "rollback"):
        await safe_rollback(db)
    full_range = wants_full_range(history_range)
    resp_scope: str | None = None
    enqueued = False
    terminal_failed = False
    if cacheable_resp:
        fallback_market = None
        if (
            not full_range
            and hours > _SHORTER_FALLBACK_HOURS
            and hours not in (720, 4320)
            and hours < 8760
            and hasattr(db, "execute")
        ):
            # Preserve full-range canonical scope parity for non-standard bare derived windows.
            dl_token = _CURRENT_CHART_DEADLINE.set(new_chart_deadline(1_500))
            try:
                m_res = await db.execute(
                    select(FuturesMarket.created_at).where(FuturesMarket.id == market_id)
                )
                m_created = m_res.scalar_one_or_none()
                if asyncio.iscoroutine(m_created):
                    m_created.close()
                    m_created = None
                if m_created is not None:
                    fallback_market = SimpleNamespace(created_at=m_created)
            except ChartBudgetExceeded:
                if hasattr(db, "rollback"):
                    await safe_rollback(db)
            except Exception:  # noqa: BLE001
                pass
            finally:
                _CURRENT_CHART_DEADLINE.reset(dl_token)

        resp_scope = resolve_response_scope_key(
            route_kind,
            hours=hours,
            full_range=bool(full_range),
            top_n=top_n,
            market=fallback_market,
        )
        resp_res = None
        if hasattr(db, "execute"):
            dl_token = _CURRENT_CHART_DEADLINE.set(new_chart_deadline(1_500))
            try:
                resp_res = await read_cached_chart_response(
                    db,
                    market_id=market_id,
                    scope_key=resp_scope,
                    enqueue_if_stale=True,
                    force_refresh=fresh,
                )
            except ChartBudgetExceeded:
                if hasattr(db, "rollback"):
                    await safe_rollback(db)
                resp_res = None
            finally:
                _CURRENT_CHART_DEADLINE.reset(dl_token)
            if resp_res is not None and resp_res.hit and resp_res.body_bytes:
                return _response_from_cached_chart_read(
                    resp_res=resp_res,
                    route_kind=route_kind,
                    full_range=bool(full_range),
                    fresh=fresh,
                    page_cache_key=page_cache_key,
                    market=None,
                    allow_stale=bool(full_range or hours > _SHORTER_FALLBACK_HOURS),
                )
        terminal_failed = bool(resp_res is not None and resp_res.terminal_failed)
        enqueued = (
            False
            if terminal_failed
            else enqueue_futures_chart_cache_fill(market_id, resp_scope)
        )

    return await _serve_shorter_fallback_response(
        db=db,
        route_kind=route_kind,
        market=None,
        hours=hours,
        full_range=bool(full_range),
        resp_scope=resp_scope,
        enqueued=enqueued,
        preparing=not terminal_failed,
        fallback_steps=_shorter_fallback_steps(hours=hours, full_range=bool(full_range)),
        fallback_build_for_hours=fallback_build_for_hours,
    )


async def _serve_or_prepare_off_path_chart_response(
    *,
    db: AsyncSession,
    route_kind: str,
    market_id: int,
    hours: int,
    top_n: int,
    history_range: Optional[str],
    fresh: bool,
    page_cache_key: tuple,
    fallback_build_for_hours,
    market_out: Optional[list[FuturesMarket]] = None,
) -> Optional[Response]:
    """Serve kept pre-built large/long-range chart JSON or Call 121 shorter fallback.

    Returns ``None`` when the market/scope is small enough for normal inline build.
    """
    if BYPASS_OFF_PATH_CHART_GATE.get() or not hasattr(db, "execute"):
        return None
    full_range = wants_full_range(history_range)
    if not full_range and hours <= _SHORTER_FALLBACK_HOURS:
        if not fresh:
            l1_hit = _futures_page_cache.read(page_cache_key)
            if l1_hit is not None:
                return _futures_page_cache._json_response(l1_hit, "hit")
            if hours != _SHORTER_FALLBACK_HOURS or top_n != 10 or route_kind not in {"hist", "reghist"}:
                return None
        short_scope = resolve_response_scope_key(
            route_kind, hours=hours, full_range=False, top_n=top_n
        )
        dl_token = _CURRENT_CHART_DEADLINE.set(new_chart_deadline(1_500))
        try:
            short_res = await read_cached_chart_response(
                db,
                market_id=market_id,
                scope_key=short_scope,
                enqueue_if_stale=bool(fresh),
                force_refresh=bool(fresh),
            )
        except ChartBudgetExceeded:
            await safe_rollback(db)
            return None
        finally:
            _CURRENT_CHART_DEADLINE.reset(dl_token)
        if (
            short_res.hit
            and short_res.body_bytes
            and not short_res.stale
            and _is_recent_short_built_ahead(short_res)
        ):
            return _response_from_cached_chart_read(
                resp_res=short_res,
                route_kind=route_kind,
                full_range=False,
                fresh=fresh,
                page_cache_key=page_cache_key,
                market=None,
                allow_stale=False,
            )
        return None

    if not fresh:
        l1_hit = _futures_page_cache.read(page_cache_key)
        if l1_hit is not None:
            return _futures_page_cache._json_response(l1_hit, "hit")

    deadline = new_chart_deadline()
    dl_token = _CURRENT_CHART_DEADLINE.set(deadline)
    try:
        is_large, market, fingerprint = await _is_large_chart_off_path_candidate(
            db,
            market_id=market_id,
            hours=hours,
            history_range=history_range,
            deadline=deadline,
        )
        if market is None:
            return None
        if market_out is not None:
            market_out.append(market)

        resp_scope = resolve_response_scope_key(
            route_kind,
            hours=hours,
            full_range=bool(full_range),
            top_n=top_n,
            market=market,
        )
        resp_res = await read_cached_chart_response(
            db,
            market_id=market_id,
            scope_key=resp_scope,
            fingerprint=fingerprint,
            market=market,
            enqueue_if_stale=True,
            force_refresh=fresh,
        )
    except ChartBudgetExceeded as exc:
        await safe_rollback(db)
        raise HTTPException(status_code=504, detail="Chart history timed out") from exc
    finally:
        _CURRENT_CHART_DEADLINE.reset(dl_token)

    if resp_res.hit and resp_res.body_bytes and (is_large or not resp_res.stale):
        return _response_from_cached_chart_read(
            resp_res=resp_res,
            route_kind=route_kind,
            full_range=bool(full_range),
            fresh=fresh,
            page_cache_key=page_cache_key,
            market=market,
        )

    if not is_large:
        return None

    # Call 121 #2 & #3: no kept response yet — enqueue off-path full build once
    # (unless failed 3x without dirty/fingerprint change) and serve shorter chart.
    enqueued = (
        False
        if resp_res.terminal_failed
        else enqueue_futures_chart_cache_fill(market_id, resp_scope)
    )
    return await _serve_shorter_fallback_response(
        db=db,
        route_kind=route_kind,
        market=market,
        hours=hours,
        full_range=bool(full_range),
        resp_scope=resp_scope,
        enqueued=enqueued,
        preparing=not resp_res.terminal_failed,
        fallback_steps=(_SHORTER_FALLBACK_HOURS, _SHORTER_FALLBACK_SECOND_STEP_HOURS, _SHORTER_FALLBACK_FINAL_STEP_HOURS),
        fallback_build_for_hours=fallback_build_for_hours,
    )


@router.get("/{market_id}/probability-timeline")
async def get_probability_timeline_cached(
    market_id: int,
    top: int = Query(10, ge=1, le=50, description="Number of top outcomes to show"),
    hours: int = Query(168, ge=1, le=8760, description="Hours of history (default 7 days)"),
    db: AsyncSession = Depends(get_db),
    representation: str = Query(
        REPRESENTATION_SOURCE,
        description=(
            "`verified_title` (#9387) maps the detail route's verified current "
            "values onto this market's metadata by outcome id and labels the "
            "history with `history_basis`; the history itself stays this "
            "market's own."
        ),
    ),
    history_range: Optional[str] = Query(None, alias="range", description=_FULL_RANGE_DOC),
    fresh: bool = False,
):
    """Cached HTTP entry for ``GET /api/futures/{market_id}/probability-timeline``."""
    pair = get_registered_futures_pair(market_id)
    if pair is not None and representation == REPRESENTATION_VERIFIED_TITLE:
        history = await get_futures_history_cached(
            market_id=pair.canonical.market_id,
            outcome_id=None,
            hours=hours,
            top_n=top,
            champion=None,
            db=db,
            history_range=history_range,
            fresh=fresh,
        )
        by_timestamp: dict[str, dict[str, float]] = defaultdict(dict)
        for line in history["outcomes"]:
            for point in line["history"]:
                by_timestamp[point["timestamp"]][line["name"]] = point["probability"]
        return {
            **history,
            "top": top,
            "timeline": [
                {"timestamp": stamp, "outcomes": values}
                for stamp, values in sorted(by_timestamp.items())
            ],
            "outcomes": [
                {
                    "id": line["outcome_id"],
                    "name": line["name"],
                    "current_probability": line["current_probability"],
                    "contributing_sources": line["contributing_sources"],
                    "rank": line["rank"],
                }
                for line in history["outcomes"]
            ],
        }
    cache_meta: dict[str, bool] = {}
    tl_key = _futures_page_cache.probability_timeline_key(
        market_id,
        top,
        hours,
        representation,
        history_range,
    )
    if representation == REPRESENTATION_SOURCE:
        off_path_resp = await _serve_or_prepare_off_path_chart_response(
            db=db,
            route_kind="tl",
            market_id=market_id,
            hours=hours,
            top_n=top,
            history_range=history_range,
            fresh=fresh,
            page_cache_key=tl_key,
            fallback_build_for_hours=lambda short_h: get_probability_timeline(
                market_id=market_id,
                top=top,
                hours=short_h,
                db=db,
                representation=representation,
                history_range=None,
            ),
        )
        if off_path_resp is not None:
            return off_path_resp
    try:
        return await _futures_page_cache.serve_cached_or_build(
            key=tl_key,
            fresh=fresh,
            build=lambda: get_probability_timeline(
                market_id=market_id,
                top=top,
                hours=hours,
                db=db,
                representation=representation,
                history_range=history_range,
                _cache_meta=cache_meta,
            ),
            ttl_for=lambda payload: _futures_page_cache.probability_timeline_ttl(
                payload,
                resolved_full=bool(cache_meta.get("resolved_full")),
            ),
        )
    except (HTTPException, ChartBudgetExceeded) as exc:
        if BYPASS_OFF_PATH_CHART_GATE.get() or (
            isinstance(exc, HTTPException) and exc.status_code != 504
        ):
            raise
        return await _handle_chart_budget_fallback(
            db=db,
            route_kind="tl",
            market_id=market_id,
            hours=hours,
            top_n=top,
            history_range=history_range,
            fresh=fresh,
            page_cache_key=tl_key,
            cacheable_resp=(representation == REPRESENTATION_SOURCE),
            fallback_build_for_hours=lambda short_h: get_probability_timeline(
                market_id=market_id,
                top=top,
                hours=short_h,
                db=db,
                representation=representation,
                history_range=None,
            ),
        )


_CURRENT_CHART_DEADLINE = CURRENT_CHART_DEADLINE


async def _chart_db_stage(db: AsyncSession, factory):
    deadline = _CURRENT_CHART_DEADLINE.get()
    if deadline is not None:
        return await run_bounded_db_stage(db, deadline, factory)
    return await factory()


async def _chart_async_stage(factory):
    deadline = _CURRENT_CHART_DEADLINE.get()
    if deadline is not None:
        return await run_bounded_stage(deadline, factory)
    return await factory()


def _enforce_chart_budget() -> None:
    deadline = _CURRENT_CHART_DEADLINE.get()
    if deadline is not None:
        remaining_budget_ms(deadline)


def _with_chart_deadline(route_name: str):
    """Bound cumulative chart handler execution and DB queries (#14002, #14540)."""

    def _decorator(fn):
        @wraps(fn)
        async def _wrapped(*args, **kwargs):
            req_t0 = perf_counter()
            existing_deadline = _CURRENT_CHART_DEADLINE.get()
            deadline = (
                existing_deadline
                if (BYPASS_OFF_PATH_CHART_GATE.get() and existing_deadline is not None)
                else new_chart_deadline()
            )
            token = _CURRENT_CHART_DEADLINE.set(deadline)
            try:
                return await fn(*args, **kwargs)
            except ChartBudgetExceeded as exc:
                db_arg = kwargs.get("db")
                if db_arg is None:
                    for arg in args:
                        if isinstance(arg, AsyncSession) or hasattr(arg, "rollback"):
                            db_arg = arg
                            break
                if db_arg is not None and hasattr(db_arg, "rollback"):
                    await safe_rollback(db_arg)
                market_id = kwargs.get("market_id", args[0] if args else 0)
                outcome_id = kwargs.get("outcome_id")
                hours = kwargs.get("hours")
                elapsed_ms = round((perf_counter() - req_t0) * 1000)
                logger.warning(
                    "futures_chart_timeout route=%s market_id=%s outcome_id=%s hours=%s elapsed_ms=%s",
                    route_name,
                    market_id,
                    outcome_id,
                    hours,
                    elapsed_ms,
                )
                raise HTTPException(
                    status_code=504,
                    detail="Chart history timed out",
                ) from exc
            finally:
                _CURRENT_CHART_DEADLINE.reset(token)

        return _wrapped

    return _decorator


@_with_chart_deadline("probability_timeline")
async def get_probability_timeline(
    market_id: int,
    top: int = 10,
    hours: int = 168,
    db: AsyncSession = Depends(get_db),
    representation: str = REPRESENTATION_SOURCE,
    history_range: Optional[str] = None,
    _cache_meta: Optional[dict[str, bool]] = None,
):
    """
    Get a time-bucketed probability timeline for a futures market.

    Aggregates FuturesOddsSnapshot data into time buckets, takes the median
    probability across bookmakers per outcome, and returns the top N outcomes
    plus a "Field" entry that sums all remaining outcomes' probabilities.

    Designed for multi-participant charts (golf tournaments, championship
    markets with many contestants). Auto-extends the time window for sparse
    markets (common for non-sports futures).
    """
    # Verify market exists and load outcomes + team enrichment.
    #
    # `FuturesMarket.sport` is loaded because this route asks `_format_market_detail`
    # for its numbers (#7284), and that helper dereferences `market.sport.key`.
    # `sport` is a plain lazy `relationship()` (models.py), so on the async session
    # an un-eager-loaded access raises `MissingGreenlet` — a 500, not a fallback.
    # The detail route has always loaded it; delegating to its formatter without
    # matching its loads is what made that a defect here. Measured when it was
    # caught: 18,179 of 51,088 open futures markets carry a non-NULL `sport_id`,
    # and the rest short-circuit on `if market.sport` with no IO at all, which is
    # exactly why no fixture showed it.
    if representation == REPRESENTATION_VERIFIED_TITLE:
        # #9387: identity and quotes in ONE statement — see the helper.
        result = await _chart_db_stage(
            db,
            lambda: db.execute(
                _verified_title_market_stmt(outcome_team=True)
                .where(FuturesMarket.id == market_id)
            ),
        )
        market = result.unique().scalar_one_or_none()
    else:
        result = await _chart_db_stage(
            db,
            lambda: db.execute(
                select(FuturesMarket)
                .options(
                    selectinload(FuturesMarket.outcomes)
                    .selectinload(FuturesOutcome.team),
                    selectinload(FuturesMarket.sport),
                )
                .where(FuturesMarket.id == market_id)
            ),
        )
        market = result.scalar_one_or_none()

    if not market:
        raise HTTPException(status_code=404, detail="Market not found")

    nominee_field = (
        await _chart_db_stage(db, lambda: grammy_nominee_fields(db, [market]))
    ).get(market.id)
    if nominee_field is not None:
        market = nominee_field
    if is_grammy_general_field_market(market):
        representation = REPRESENTATION_SOURCE

    # #6641 — ONE CONDITION, ONE LINE. A Polymarket "field" row is served to us
    # twice over: the bare condition id carries the named rung ("March 31,
    # 2026") and the decomposition branch writes the same condition's two legs
    # as `{condition_id}_yes` / `_no`, named literally "Yes"/"No". On 1,455
    # markets both land on ONE market row. `_format_market_detail` has dropped
    # them since Q480; this reader never did, and it is the one the phone's
    # chart reads (`APIClient.swift` -> `/probability-timeline`). So Alex's
    # 2026-09-16 phone pass got a participant table of five rows crowned by
    # "No 100%" sitting directly above an All Outcomes board of three, which
    # lists no "No" at all — one screen, two answers (`market-mixed-outcomes.png`,
    # market 112868 "Taylor Swift pregnant by...?"). The web page is immune only
    # by accident: it picks its series off the deduped board.
    #
    # `drop_duplicate_legs` drops a leg ONLY when the bare rung it duplicates is
    # present on the SAME market, so a correctly decomposed sub-market row —
    # where the legs are the only outcomes — is untouched and its chart still
    # draws. That positive-fact rule is the whole safety argument; see the
    # helper.
    #
    # Everything below reads THIS list and not `market.outcomes`, deliberately:
    # the `> top` test that adds "Field" and the Field sum itself must count the
    # same outcomes the participants come from, or a duplicate leg reappears as
    # an inflated Field line after being dropped from the table.
    from app.utils.duplicate_condition_outcomes import drop_duplicate_legs

    charted_outcomes = drop_duplicate_legs(
        market.outcomes, lambda o: o.external_id
    )

    # 🔴 #7284 — THE PARTICIPANT TABLE ASKS THE BOARD; IT DOES NOT RE-DERIVE IT.
    #
    # #6641 above fixed ONE of the ways this reader disagreed with the board
    # below it on the same phone screen. It was not one drop that had been
    # missed, it was the whole display policy: every value in `outcomes_meta`
    # came straight off `futures_outcomes`, so the table served raw prices where
    # the ladder served squeezed ones, and per-write deltas where the ladder
    # served #4079's dated amount or refused to speak.
    #
    # WHAT A READER SAW (native/255, iPhone 17 Pro, 2026-09-19 18:48Z, both
    # tables inside ONE viewport):
    #
    #   /futures/58776433   table `October 1 - 31, 2026  59%  +12.5%`
    #                       ladder `October 1 - 31, 2026  49%  (no movement)`
    #   /futures/60268421   table 10 movement claims, three of them disagreeing
    #                       with the ladder's 7 and two on rows it withheld
    #   /futures/58321581   table -0.4% on a row whose detail value is null
    #
    # So this reader asks `_format_market_detail` — the one place the display
    # policy lives — and takes its answer. Not a copy of the rules: the call.
    # Every drop, every withheld price, the #23 squeeze, the dated movement and
    # its refusals arrive together and cannot drift from the ladder, because
    # there is nothing here to drift.
    #
    # ROWS THE BOARD DROPS LEAVE THE CHART TOO, for #6641's own reason stated one
    # comment above: the `> top` test and the Field sum must count the outcomes
    # the participants come from. Leaving a dropped row inside Field would
    # re-publish, as part of a line, exactly the number the board refused to
    # print as a row.
    #
    # THE PLOTTED HISTORY IS NOT RESCALED, and that is codex's ruling of
    # 2026-09-19 rather than an oversight: the series are real observations at
    # real instants, and dividing them by TODAY's field sum would assert a
    # historic displayed percent nobody observed — the same arithmetic #4079's
    # scale ruling rejected by name. On a squeezed board the line and the table
    # are therefore on different scales; the honest fix for that is the board
    # not being squeezed (#7274), not a second fiction here.
    withheld = await _chart_db_stage(
        db, lambda: _trade_supported_market_prices(db, market)
    )
    canonical_board = {
        row["id"]: row
        for row in _format_market_detail(
            market,
            None,
            withheld,
            unsupported_opening_ids=await _chart_db_stage(
                db, lambda: load_unsupported_opening_ids(db, market.outcomes, {market.id: market})
            ),
        )["outcomes"]
    }
    charted_outcomes = [o for o in charted_outcomes if o.id in canonical_board]

    requested_full_range = wants_full_range(history_range)
    requested_hours = hours
    actual_hours = hours
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=hours)

    # #1138: for a live in-play market (golf major, etc.), pin the window's left
    # edge to the event start ("since the event started" — Kalshi's LIVE view).
    # The fixed now-Nh lookback otherwise pads the x-axis with a flat pre-event
    # dead zone (The Open: ~3 of 7 days), which visually crushes real intra-round
    # movement into a sliver. Clamping to commence_time makes the tournament fill
    # the frame at full resolution.
    # #16831: explicit `range=full` ("All") MUST bypass this clamp; otherwise any
    # market whose commence_time falls inside the 180-day lookback truncates to
    # the days since start and omits `history_range` (and poisons resp:tl:full:*).
    commence_utc = _to_utc_datetime(getattr(market, "commence_time", None))
    in_play = bool(commence_utc and now >= commence_utc)
    # Only clamp (and skip the extend below) when the start is INSIDE the
    # requested window — i.e. a recently-started short event like a 4-day golf
    # tournament. A season-long futures that commenced months ago
    # (commence_time < cutoff) is left on its normal window + extend behavior.
    clamped_to_start = in_play and not requested_full_range and commence_utc > cutoff
    if clamped_to_start:
        cutoff = commence_utc
        actual_hours = max(1, int((now - cutoff).total_seconds() // 3600))

    # Get ALL outcome IDs (we need them all to compute Field)
    all_outcome_ids = [o.id for o in charted_outcomes]

    if not all_outcome_ids:
        _enforce_chart_budget()
        return await _chart_db_stage(
            db,
            lambda: _finish_verified_timeline(
                db,
                market,
                {
                    "market_id": market_id,
                    "market_name": plain_total_title(market.name, total_title_sport(market)),
                    "hours": hours,
                    "actual_hours": hours,
                    "top": top,
                    "timeline": [],
                    "outcomes": [],
                },
                representation,
            ),
        )

    # Determine the top N outcomes by current probability (#7284: the BOARD's
    # probability, not the stored one, so the table cannot be ordered by one
    # number and labelled with another; a withheld row reads `None` here and
    # sinks, exactly as it does on the ladder). Live snapshot and older-live reads
    # still cover all `charted_outcomes` to compute the synthetic "Field" median,
    # whereas archive and generic-venue admission are scoped to `top_outcome_id_list`.
    sorted_outcomes = sorted(
        charted_outcomes,
        key=lambda o: canonical_board[o.id]["probability"] or 0,
        reverse=True,
    )
    top_outcome_id_list = [o.id for o in sorted_outcomes[:top]]
    top_outcome_ids = set(top_outcome_id_list)

    # Fetch all snapshots
    full_range = requested_full_range and not clamped_to_start
    older_live = None
    _live_basis = None
    _timeline_rows: list = []
    _tl_from_cache = False
    _tl_oid_set = set(all_outcome_ids)
    _tl_market_oids = [o.id for o in (market.outcomes or ())]
    if _session_is_postgres(db):
        _tl_cache_res = await _read_cached_market_rows(
            db,
            market=market,
            all_outcome_ids=_tl_market_oids,
            cutoff=None if full_range else cutoff,
            hours=None if full_range else hours,
            full_range=bool(full_range),
        )
        if _tl_cache_res.hit:
            _tl_from_cache = True
            _timeline_rows = [r for r in _tl_cache_res.rows if r.outcome_id in _tl_oid_set]
            if full_range and _timeline_rows:
                _first_tl = min(r.captured_at for r in _timeline_rows)
                if _first_tl < cutoff:
                    cutoff = _first_tl
                    actual_hours = full_range_hours_since(cutoff, now)
                    _live_basis = FULL_RANGE_BASIS_LIVE

    if not _tl_from_cache:
        if _session_is_postgres(db):
            _timeline_rows = await _chart_db_stage(
                db,
                lambda: _fetch_window_snapshot_points(db, all_outcome_ids, cutoff),
            )
        else:
            snapshot_query = (
                select(FuturesOddsSnapshot)
                .where(
                    FuturesOddsSnapshot.outcome_id.in_(all_outcome_ids),
                    FuturesOddsSnapshot.captured_at >= cutoff,
                )
            )

            result = await _chart_db_stage(db, lambda: db.execute(snapshot_query))
            _timeline_rows = sorted(
                result.scalars().all(),
                key=lambda r: (
                    r.captured_at,
                    r.id if isinstance(getattr(r, "id", None), int) else 0,
                ),
            )
        # #683 — `range=full` reaches OUR captures' lifetime as well as the archive's
        # (`full_range_live`), even when the market is already in play (#16831).
        # Default/short in-play windows remain pinned to the event start (#1138).
        # Prepended before the support filter so every rule below runs on the older
        # rows unchanged.
        if full_range:
            older_live = await read_older_live(db, all_outcome_ids, before=cutoff)
            if older_live.rows:
                _timeline_rows = older_live.rows + _timeline_rows
                cutoff = older_live.first
                actual_hours = full_range_hours_since(cutoff, now)
                _live_basis = FULL_RANGE_BASIS_LIVE
    _timeline_bucket_seconds = 900 if (in_play and not full_range) else 3600
    if _session_is_postgres(db) and not _tl_from_cache:
        _timeline_straddling = await _chart_db_stage(
            db,
            lambda: _fetch_straddling_folded_rows(
                db, all_outcome_ids, cutoff, _timeline_rows
            ),
        )
        if _timeline_straddling:
            _timeline_rows = list(_timeline_straddling) + _timeline_rows
    if _timeline_rows:
        _timeline_rows = _expand_folded_snapshot_rows(
            _timeline_rows,
            cutoff=cutoff,
            upper_bound=now,
            step_floor_seconds=_timeline_bucket_seconds,
            max_points_per_run=max(
                360, int((actual_hours * 3600) // _timeline_bucket_seconds) + 2
            ),
            deadline=_CURRENT_CHART_DEADLINE.get(),
        )
    # #5898. This endpoint takes the MEDIAN across bookmakers per bucket, which
    # makes an unsupported row worse than one bad line: a demoted source still
    # decides a median by position, so a refused Polymarket midpoint can BE the
    # published bucket value. Filtered on the same rule and before the same
    # sparse decision as `/history`.
    _field_ids = _exclusive_field_outcome_ids([market])
    _timeline_rows, thin_windows = _project_thin_history_reads(market, _timeline_rows)
    snapshots = _drop_unsupported_snapshot_points(
        _timeline_rows, charted_outcomes, _field_ids
    )

    # #7351 — the venue's own history for this market's own contracts, from the
    # identity-bound cache. A cache read, never a provider call. `venue_rows` is
    # what it adds INSIDE the window being served: real observations our polls
    # missed, already through the support filter above, and never an instant a
    # capture already speaks for. With a cold cache this is `[]` and every line
    # below behaves exactly as it did.
    venue = await _chart_async_stage(
        lambda: _load_generic_venue_history(market, charted_outcomes, _field_ids, db)
    )
    venue_rows = venue.in_window(
        ARCHIVE_LIFETIME_FLOOR if full_range else cutoff, snapshots, top_outcome_id_list
    )
    venue_rows = _without_unproved_thin_venue_quotes(venue_rows, thin_windows)
    _thin = len(snapshots) < _VENUE_FILL_THIN_CAPTURES
    _coarse = captures_are_coarse(
        _capture_lines(snapshots), window_hours=actual_hours
    )
    _leg_absent = _leg_absent_beside_dense_sibling(venue, market, snapshots)
    _moved = _headline_moved_past_history(venue, market, snapshots)
    _hole = _has_internal_hole(venue, market, snapshots)
    _hole_only = (
        bool(venue_rows)
        and not (_thin or thin_windows or _coarse or (older_live and older_live.rows))
        and not _leg_absent_beside_dense_sibling(venue, market, snapshots, check_attempt=False)
        and not _headline_moved_past_history(venue, market, snapshots, check_attempt=False)
        and _has_internal_hole(venue, market, snapshots, check_attempt=False)
    )
    if _hole_only:
        venue_rows = filter_rows_to_internal_holes(venue_rows, snapshots)
    # An UNKNOWN venue point (rule 5) is not drawn, but it is a real venue
    # observation, so it still claims the archive interval it sits in.
    venue_unknown: list = []
    if older_live is not None:
        venue_rows, venue_unknown = await older_live.withhold_venue(
            db, venue_rows,
            supported=_support_filter(charted_outcomes, _field_ids),
        )
    # #683 — the archive store, read once over the widest window the tiers below
    # may adopt and cut to the served one after. Kalshi markets only. `range=full`
    # reads its whole lifetime instead.
    archive = await load_archive_history(
        db, market, top_outcome_id_list,
        since=min(cutoff, now - timedelta(hours=2160)),
        full_range=full_range,
    )
    venue.thin_basis = (
        f"captures_in_requested_window<{_VENUE_FILL_THIN_CAPTURES}"
        + (" or captures_coarser_than_fine_tier" if _coarse else "")
        + (f" or {_LEG_ABSENT_BASIS}" if _leg_absent else "")
        + (f" or {_HEADLINE_MOVED_BASIS}" if _moved else "")
        + (f" or {_INTERNAL_HOLE_BASIS}" if _hole else "")
    )
    # Trade-backed series need the existing background fill even when the
    # site's other outcomes already have enough quotes to draw.
    await _chart_async_stage(
        lambda: _consider_generic_history_fill(
            venue, market, charted_outcomes,
            chart_is_thin=_thin or bool(thin_windows),
            chart_is_coarse=_coarse or _leg_absent or _moved,
            headline_moved=_moved or bool(thin_windows - marked_trade_outcome_ids(market)),
            hole_only=_hole and not (_thin or bool(thin_windows) or _coarse or _leg_absent or _moved),
        )
    )

    # Auto-extend for sparse markets (same logic as /history endpoint). Skipped
    # for in-play markets (#1138): those are pinned to the event start above and
    # are snapshot-dense, so extending would only re-introduce the pre-event dead
    # zone the clamp exists to remove.
    # And under `range=full`: the window already starts at the first capture.
    _TIMELINE_EXTEND_TIERS = [] if clamped_to_start or full_range or thin_windows else [
        (20, 720),   # <20 snapshots -> try 30 days
        (10, 2160),  # <10 snapshots -> try 90 days
    ]
    # #7547: where the served window actually begins, so a cell straddling it is
    # judged only on the part a capture could have reached.
    window_start = cutoff
    for threshold, extended_hours in _TIMELINE_EXTEND_TIERS:
        # #7351: an admitted venue observation IS an observation, so it counts
        # toward "is this window sparse" exactly as a capture does. A market the
        # venue documents well stops being stretched to 90 days to find nine
        # points, and `actual_hours` keeps describing the window served.
        if (len(snapshots) + len(venue_rows)) < threshold and extended_hours > actual_hours:
            extended_cutoff = datetime.now(timezone.utc) - timedelta(hours=extended_hours)
            _ext_tl_from_cache = False
            _ext_timeline_rows = []
            if _session_is_postgres(db):
                _ext_tl_cache = await _read_cached_market_rows(
                    db,
                    market=market,
                    all_outcome_ids=_tl_market_oids,
                    cutoff=extended_cutoff,
                    hours=extended_hours,
                    full_range=False,
                    enqueue_on_miss=False,
                )
                if _ext_tl_cache.hit:
                    _ext_tl_from_cache = True
                    _ext_timeline_rows = [
                        r for r in _ext_tl_cache.rows if r.outcome_id in _tl_oid_set
                    ]
            if not _ext_tl_from_cache:
                ext_query = (
                    select(FuturesOddsSnapshot)
                    .where(
                        FuturesOddsSnapshot.outcome_id.in_(all_outcome_ids),
                        FuturesOddsSnapshot.captured_at >= extended_cutoff,
                    )
                )
                ext_result = await _chart_db_stage(db, lambda: db.execute(ext_query))
                _ext_timeline_rows = sorted(
                    ext_result.scalars().all(),
                    key=lambda r: (
                        r.captured_at,
                        r.id if isinstance(getattr(r, "id", None), int) else 0,
                    ),
                )
                if _session_is_postgres(db):
                    _ext_straddling = await _chart_db_stage(
                        db,
                        lambda: _fetch_straddling_folded_rows(
                            db, all_outcome_ids, extended_cutoff, _ext_timeline_rows
                        ),
                    )
                    if _ext_straddling:
                        _ext_timeline_rows = list(_ext_straddling) + _ext_timeline_rows
            if _ext_timeline_rows:
                _ext_timeline_rows = _expand_folded_snapshot_rows(
                    _ext_timeline_rows,
                    cutoff=extended_cutoff,
                    upper_bound=now,
                    step_floor_seconds=_timeline_bucket_seconds,
                    max_points_per_run=max(
                        360, int((extended_hours * 3600) // _timeline_bucket_seconds) + 2
                    ),
                    deadline=_CURRENT_CHART_DEADLINE.get(),
                )
            _ext_timeline_rows, extended_thin_windows = _project_thin_history_reads(
                market, _ext_timeline_rows
            )
            extended_snapshots = _drop_unsupported_snapshot_points(
                _ext_timeline_rows, charted_outcomes, _field_ids
            )
            extended_venue_rows = venue.in_window(
                extended_cutoff, extended_snapshots, top_outcome_id_list
            )
            extended_venue_rows = _without_unproved_thin_venue_quotes(
                extended_venue_rows, extended_thin_windows
            )
            if (len(extended_snapshots) + len(extended_venue_rows)) > (
                len(snapshots) + len(venue_rows)
            ):
                snapshots = extended_snapshots
                venue_rows = extended_venue_rows
                thin_windows = extended_thin_windows
                actual_hours = extended_hours
                window_start = extended_cutoff

    # #683: a zero-snapshot outcome whose only history is the archive's is the
    # case this arm exists for, so the archive is asked BEFORE "nothing to draw".
    _timeline_claims = list(snapshots) + list(venue_rows) + venue_unknown
    _timeline_unknown: list = []
    if older_live is not None:
        _timeline_claims, _timeline_unknown = await older_live.archive_claims(
            db, archive, _timeline_claims, top_outcome_id_list,
            supported=_support_filter(charted_outcomes, _field_ids),
        )
    archive_by_outcome = archive.served(
        ARCHIVE_LIFETIME_FLOOR if full_range else window_start,
        claims=_timeline_claims,
        outcome_ids=[oid for oid in top_outcome_id_list if oid not in thin_windows],
        unresolved=_timeline_unknown,
    )
    # Determine bucket size based on market state.
    # If commence_time is set and we're past it (and not viewing `range=full`),
    # use 15-min buckets. Multi-month `range=full` stays on 1-hour buckets (#16831).
    if in_play and not full_range:
        bucket_seconds = 900  # 15 minutes
    else:
        bucket_seconds = 3600  # 1 hour

    if not snapshots and not venue_rows and not archive_by_outcome:
        _enforce_chart_budget()
        # #683 — nothing to DRAW is not nothing to SAY. When every candidate was
        # withheld UNKNOWN (rule 7), the empty chart still carries the same
        # archive/venue/range statement a drawn one does, so a reader can tell
        # "older history withheld" from "no history". A market with no archive,
        # no venue seam and no `range=full` adds no key: today's empty shape.
        return await _chart_db_stage(
            db,
            lambda: _finish_verified_timeline(db, market, {
                "market_id": market_id,
                "market_name": plain_total_title(market.name, total_title_sport(market)),
                "hours": requested_hours,
                "actual_hours": actual_hours,
                "top": top,
                "timeline": [],
                "outcomes": [],
                **_timeline_history_blocks(
                    market, venue, [], venue_unknown, archive, [], top_outcome_ids,
                    full=full_range, window_start=window_start,
                    live_basis=_live_basis, older_live=older_live,
                ),
            }, representation),
        )
    # #7284: the SERIES KEY is a name, so the label the table prints and the key
    # the line is filed under have to be the same string or the phone cannot join
    # them. Taking both from the board means a repaired rung name (#6479's
    # `Los Angeles R` -> `Los Angeles Rams`) reaches the chart legend too.
    outcome_names = {o.id: canonical_board[o.id]["name"] for o in charted_outcomes}

    # Group snapshots: outcome_id -> bucket_key -> [probabilities]
    # bucket_key is the truncated timestamp
    outcome_buckets: dict[int, dict[int, list[float]]] = defaultdict(
        lambda: defaultdict(list)
    )

    # #7547 — the cell's capture INSTANTS travel with their readings. Whether the
    # instants cover the cell decides, below, whether the venue's minutes may be
    # admitted around them; and when they are, each capture is served at its own
    # instant with its own reading(s).
    capture_instants: dict[int, dict[int, dict[datetime, list[float]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    for snap in snapshots:
        if snap.probability is not None:
            ts = int(snap.captured_at.timestamp())
            bucket_key = (ts // bucket_seconds) * bucket_seconds
            outcome_buckets[snap.outcome_id][bucket_key].append(
                float(snap.probability)
            )
            capture_instants[snap.outcome_id][bucket_key][snap.captured_at].append(
                float(snap.probability)
            )

    # Collect all bucket keys across all outcomes
    all_bucket_keys = set()
    for buckets in outcome_buckets.values():
        all_bucket_keys.update(buckets.keys())

    # #7351 — the venue's observations at the instants no capture claims; #7547 —
    # ALL of them, not one per hour.
    #
    # 🔴 #7547 — THIS READER THREW THE FILL AWAY ONE LAYER AFTER ADMITTING IT.
    # `in_window` had already applied the one layering rule (`unclaimed_instants`:
    # a capture claims the venue instants that restate it, ±30 s against a
    # minute tier) and handed back every venue observation our polls missed.
    # This loop then kept ONE per (outcome, bucket) — the last — and kept NONE in
    # a bucket any capture had reached. On the hourly-captured population #7547
    # is about, every hour holds a capture, so the phone served `points_served`
    # rows in its receipt and drew none of them; and in an hour with no capture,
    # a busy hour of minute candles became the price it closed on. Replayed from
    # the saved production receipts (tests/fixtures/phone_history_detail_7547):
    # 61097129 *over 9.5*, 2026-09-18T21Z, twelve venue minutes and one capture
    # → the capture alone; 56775596 *Mendoza 300+*, 2026-09-16T23Z, nine venue
    # minutes and no capture → 23:56 alone, the 23:12 trough and 23:27 peak gone.
    # `/history` served all of them all along; the two readers disagreed about
    # what the venue said.
    #
    # NO ROUTE-LEVEL THINNING. The bank these rows come from is already
    # compacted per range band at fill time (`compact_by_band`: 150 / 90 / 80 /
    # 80 points per outcome, keeping every move and thinning by SMALLEST move),
    # so the rows in hand are the range-aware selection, and serving them whole
    # is bounded by the bank — ≤400 per outcome (≤800 per leg of a Polymarket
    # Yes/No pair, which keeps the instants both legs share, #11157), ≤12
    # outcomes — exactly as the web reader is. A second pass here that kept "first, biggest, last" of an
    # hour was tried and rejected: it dropped its own specimen's 0.38 trough.
    #
    # THE BUCKET STILL DECIDES ONE THING: whether our own polls already fill the
    # cell. A cell our captures COVER — two or more instants and no stretch of
    # the cell, head and tail included, ten minutes long without one — is a
    # cell our live poll draws (two-minute cadence, fifteen-minute buckets in
    # play): it keeps its median at the bucket start and admits no venue row,
    # byte-for-byte as before — `test_C9`'s fence, and the reason a finely
    # captured market cannot change shape under this. Every other cell admits
    # the venue's minutes at their own recorded instants.
    #
    # 🔴 #7547 — IT USED TO BE "TWO OR MORE INSTANTS", AND TWO IS NOT DENSE. The
    # ordinary pre-kickoff cadence lands two hourly-ish polls in one hour
    # (61097129 *over 9.5*, 2026-09-18T20Z: 20:20 and 20:48), and the count
    # fenced seventeen venue minutes holding the hour's .425 trough and .435
    # peak. `captures_cover_cell` asks for coverage, and only ever releases a
    # cell the count fenced — see its docstring for why a spacing median is not
    # the same question.
    #
    # 🔴 AND EVERY CAPTURE IN SUCH A CELL IS SERVED AT ITS OWN INSTANT TOO.
    # This route stamps a capture at its bucket start; alone in its hour that
    # is a rounding nobody can see. Put real 21:2x minutes beside a capture
    # stamped 21:00 that was taken at 21:5x and the line draws a move nobody
    # observed at an instant nobody observed it — the same fabrication #7351
    # refused to commit on venue rows, now on our own. With several captures
    # the median is refused for the same reason: 20:20 and 20:48 folded to one
    # value at 20:00 is a reading nobody took. Each instant keeps its own value
    # (the median of the readings AT that instant — one per source that polled
    # it); `/history` has always served these captures at these instants. A
    # cell that gains no venue row is not touched, so a market with no venue
    # history is byte-for-byte what it was.
    #
    # ONLY THE CHARTED TOP-N. A venue point never feeds "Field": the fill fetches
    # a bounded top-N, so a Field summed from venue points would be a partial sum
    # presented as the rest of the market.
    covered: dict[tuple[int, int], bool] = {}

    def _cell_is_covered(oid: int, bucket_key: int) -> bool:
        key = (oid, bucket_key)
        if key not in covered:
            bucket_at = datetime.fromtimestamp(bucket_key, tz=timezone.utc)
            covered[key] = captures_cover_cell(
                capture_instants[oid].get(bucket_key, {}).keys(),
                cell_start=max(bucket_at, window_start),
                cell_end=min(bucket_at + timedelta(seconds=bucket_seconds), now),
            )
        return covered[key]

    venue_cells: dict[int, dict[int, list]] = defaultdict(lambda: defaultdict(list))
    for row in sorted(venue_rows, key=lambda r: r.captured_at):
        if row.outcome_id not in top_outcome_ids or row.probability is None:
            continue
        bucket_key = (int(row.captured_at.timestamp()) // bucket_seconds) * bucket_seconds
        if _cell_is_covered(row.outcome_id, bucket_key):
            continue
        venue_cells[row.outcome_id][bucket_key].append(row)

    # The captures that leave the bucket start for their own instants: every
    # capture of each (outcome, cell) that shares the cell with admitted venue
    # rows. Read once here so the loop below and the Field sum agree on them.
    relocated: dict[tuple[int, int], dict[datetime, list[float]]] = {}
    for oid, cells in venue_cells.items():
        for bucket_key in cells:
            instants = capture_instants[oid].get(bucket_key)
            if instants:
                relocated[(oid, bucket_key)] = instants

    # Build timeline: for each time bucket, compute median probability per outcome
    entries_by_instant: dict[datetime, dict] = {}
    for bucket_key in sorted(all_bucket_keys):
        bucket_at = datetime.fromtimestamp(bucket_key, tz=timezone.utc)
        entry = {"timestamp": bucket_at.isoformat(), "outcomes": {}}

        field_prob = 0.0

        for outcome in charted_outcomes:
            oid = outcome.id
            probs = outcome_buckets.get(oid, {}).get(bucket_key, [])
            if not probs:
                continue

            med_prob = median(probs)

            if oid in top_outcome_ids:
                own_instants = relocated.get((oid, bucket_key))
                if own_instants is None:
                    entry["outcomes"][outcome_names[oid]] = round(med_prob, 6)
                    continue
                for served_at in sorted(own_instants):
                    value = round(median(own_instants[served_at]), 6)
                    if served_at == bucket_at:
                        entry["outcomes"][outcome_names[oid]] = value
                        continue
                    own = entries_by_instant.setdefault(
                        served_at, {"timestamp": served_at.isoformat(), "outcomes": {}}
                    )
                    own["outcomes"][outcome_names[oid]] = value
            else:
                field_prob += med_prob

        # Add Field if there are outcomes outside the top N. Cap at 1.0 (#1139):
        # independent binaries carry bookmaker overround and can sum >100%
        # (gotcha #23), which renders as an impossible >100% line.
        #
        # #7351: only in a bucket a CAPTURE reached — which is now every entry
        # built by this loop. In a venue-only entry no Field member was read at
        # all, and `0.0` there would be a fabricated zero rather than a missing
        # value (gotcha #53), so those entries below never carry the key.
        if len(charted_outcomes) > top:
            entry["outcomes"]["Field"] = round(min(field_prob, 1.0), 6)

        # #7547: an hour mark whose only charted reading moved to its own
        # instant is not an observation and is not published (C5's rule).
        if entry["outcomes"]:
            existing = entries_by_instant.get(bucket_at)
            if existing is None:
                entries_by_instant[bucket_at] = entry
            else:
                for name, value in entry["outcomes"].items():
                    existing["outcomes"].setdefault(name, value)

    # #7351: the venue's observations, each at the instant the venue recorded.
    # An instant that coincides exactly with a bucket start, or with a
    # relocated capture, joins that entry rather than shadowing it: `setdefault`
    # is what keeps a capture never displaced, whatever the venue said at the
    # same second.
    for oid, cells in venue_cells.items():
        for rows in cells.values():
            for row in rows:
                entry = entries_by_instant.get(row.captured_at)
                if entry is None:
                    entry = {"timestamp": row.captured_at.isoformat(), "outcomes": {}}
                    entries_by_instant[row.captured_at] = entry
                entry["outcomes"].setdefault(
                    outcome_names[oid], round(float(row.probability), 6)
                )

    # #683 — the archive's intervals, at their own close, for the charted legs.
    # A capture or venue value already standing at that instant keeps its seat
    # (`setdefault`), and each archive value is MARKED on its entry, so a reader
    # can always tell an archive interval from a polling instant.
    archive_rows_served: list = []
    # #683 — a thinned Full read may have skipped the only capture in the cell
    # that STARTS at an archive close; unthinned, that cell would seat the
    # outcome there and the archive would yield. Only a close on a bucket
    # boundary can collide with a cell (a capture AT the close already claimed
    # the interval), so only those are asked of the store. A cell admission
    # could not decide is UNKNOWN: the close is not seated, and is counted.
    _skipped_cells: dict[tuple[int, datetime], str] = {}
    if older_live is not None and older_live.thinned and archive_by_outcome:
        _cells = sorted({
            (oid, row.captured_at)
            for oid, rows in archive_by_outcome.items()
            if oid in top_outcome_ids
            for row in rows
            if int(row.captured_at.timestamp()) % bucket_seconds == 0
            and outcome_names[oid]
            not in entries_by_instant.get(row.captured_at, {}).get("outcomes", {})
        })
        _held = await older_live.instant_claims(
            db,
            [(oid, at, at + timedelta(seconds=bucket_seconds, microseconds=-1))
             for oid, at in _cells],
            supported=_support_filter(charted_outcomes, _field_ids),
        )
        _skipped_cells = {cell: state for cell, state in zip(_cells, _held) if state}
    for oid, rows in archive_by_outcome.items():
        if oid not in top_outcome_ids:
            continue
        for row in rows:
            cell_state = _skipped_cells.get((oid, row.captured_at))
            if cell_state == SEAT_UNKNOWN:
                archive.withhold_unresolved(row)
            if cell_state:
                continue
            entry = entries_by_instant.setdefault(
                row.captured_at,
                {"timestamp": row.captured_at.isoformat(), "outcomes": {}},
            )
            name = outcome_names[oid]
            if name in entry["outcomes"]:
                continue
            entry["outcomes"][name] = round(float(row.probability), 6)
            entry.setdefault("archive", {})[name] = archive_timeline_mark(row)
            archive_rows_served.append(row)

    # #11929 27-B: a stretch a live connection observed draws flat at 15-minute
    # steps for each charted leg (`app/utils/observed_span_steps`; off unless
    # SERVE_OBSERVED_SPANS). Coverage is measured first, so a step is drawn but
    # never reported as covered by a capture. A settled market gets no tail.
    _timeline_coverage = _measure_timeline_coverage(
        [entries_by_instant[at] for at in sorted(entries_by_instant)]
    )
    _timeline_settled_at = getattr(market, "settled_at", None)
    await add_timeline_steps(
        db, entries_by_instant,
        {
            oid: outcome_names[oid] for oid in top_outcome_ids
            if oid in outcome_names and oid not in thin_windows
        },
        now=now,
        until=(
            _timeline_settled_at if _timeline_settled_at is not None
            else None if (market.status or "").lower() == "resolved"
            else now
        ),
    )

    timeline = [entries_by_instant[at] for at in sorted(entries_by_instant)]

    # Build outcome metadata list (ordered by current probability)
    outcomes_meta = []
    for o in sorted_outcomes[:top]:
        # #7284: every served value comes off the board. `rank` and the team
        # enrichment below stay on the ORM row deliberately — they are identity,
        # not display, and the ladder does not restate them.
        served = canonical_board[o.id]
        waiting_for_tape = o.id in thin_windows and o.id not in marked_trade_outcome_ids(market)
        meta: dict = {
            "id": o.id,
            "name": served["name"],
            "current_probability": None if waiting_for_tape else served["probability"],
            "rank": o.rank,
            "probability_change_24h": None if waiting_for_tape else served["probability_change_24h"],
            "opening_probability": None if waiting_for_tape else served["opening_probability"],
        }
        # Team enrichment (logos, colors, record)
        if o.team:
            meta["team_id"] = o.team.id
            meta["logo_small"] = o.team.logo_url_small
            meta["logo_large"] = o.team.logo_url_large
            meta["primary_color"] = o.team.primary_color
            meta["secondary_color"] = o.team.secondary_color
            meta["abbreviation"] = o.team.abbreviation
            meta["record"] = o.team.current_record
            meta["location"] = o.team.location
            meta["espn_id"] = o.team.espn_id
        else:
            meta["team_id"] = o.team_id  # FK may exist without loaded team
        outcomes_meta.append(meta)
    if len(charted_outcomes) > top:
        # Sum remaining probabilities for Field — #7284: the BOARD's numbers, or
        # the Field row is the one line on the table still on the raw scale, and
        # a reader adding the column up gets a total the page disagrees with.
        field_current = sum(
            canonical_board[o.id]["probability"] or 0.0
            for o in sorted_outcomes[top:]
        )
        outcomes_meta.append({
            "id": None,
            "name": "Field",
            "current_probability": round(field_current, 6),
        })

    payload = {
        "market_id": market_id,
        "market_name": plain_total_title(market.name, total_title_sport(market)),
        "sport_category": correct_rate_decision_category(
            market.name, market.llm_sport_category
        ),
        "source": market.source,
        "hours": requested_hours,
        "actual_hours": actual_hours,
        "top": top,
        # #7077 live half — and THIS is the door the phone actually reads.
        # `APIClient.swift:929` fetches `/probability-timeline`; nothing native
        # calls `/futures/{id}/history`. Production 01:05Z for market 58321581,
        # the Game Awards market in Alex's screenshot: `actual_hours` **168**,
        # and NINE buckets spanning **20.0 hours**. Measured off the entries, so
        # what is reported is the domain the chart draws — bucket-aligned where a
        # capture built the entry, which is why it reads 04:30 where `/history`
        # reads the raw 04:31. #7351's venue entries are the exception and say so
        # honestly: they carry the venue's own recorded instant, so a domain that
        # ends on one ends on a real observation rather than on an hour mark.
        **_timeline_coverage,
        # ANNOTATED — queue 333, C272/B4 zero-read census (#1620).
        # Self-describing payload metadata: it says what one step of `timeline` below
        # actually spans, which is not recoverable from the series itself. No client
        # reads it yet; a chart that labels its own x-axis will need it.
        # ⚠️ STRIP-UNSAFE: `bucketSeconds` is a NON-OPTIONAL `Int` in shipped iOS
        # (Models/FuturesModels.swift:302) — removing it makes `Decodable` throw on
        # every build already in the wild.
        "bucket_seconds": bucket_seconds,
        "timeline": timeline,
        "outcomes": outcomes_meta,
        # #7351 / #683 — the venue, archive and range statements; see the helper.
        **_timeline_history_blocks(
            market, venue, _venue_rows_served(venue_cells), venue_unknown,
            archive, archive_rows_served, top_outcome_ids,
            full=full_range, window_start=window_start,
            live_basis=_live_basis, older_live=older_live,
        ),
    }
    if _cache_meta is not None:
        _cache_meta["resolved_full"] = bool(
            full_range
            and isinstance(getattr(market, "status", None), str)
            and market.status.lower() == "resolved"
            and representation == REPRESENTATION_SOURCE
            and archive.state != "unavailable"
            and not (venue.applicable and venue.state in ("cold", "unavailable"))
            and not (older_live is not None and older_live.unresolved)
        )
    _enforce_chart_budget()
    # #9387: last, after every history read, and only when opted in.
    return await _chart_db_stage(
        db,
        lambda: _finish_verified_timeline(
            db, market, payload, representation,
            field_ids=[o.id for o in sorted_outcomes[top:]],
        ),
    )


@router.get("/cross-source-timeline")
async def get_cross_source_timeline(
    canonical_key: str = Query(..., description="Canonical market key"),
    top: int = Query(10, ge=1, le=50, description="Number of top outcomes to show"),
    hours: int = Query(168, ge=1, le=8760, description="Hours of history"),
    db: AsyncSession = Depends(get_db),
):
    """
    Get a merged probability timeline across all sources sharing a canonical key.

    Outcomes are matched across sources by team_id or normalized name.
    For each time bucket, probabilities from multiple sources are averaged.
    Returns the same shape as the single-market probability-timeline endpoint.
    """
    # Find all markets sharing this canonical key
    markets_result = await db.execute(
        select(FuturesMarket)
        .options(
            selectinload(FuturesMarket.outcomes)
            .selectinload(FuturesOutcome.team)
        )
        .where(FuturesMarket.canonical_market_key == canonical_key)
        .order_by(FuturesMarket.source)
    )
    markets = markets_result.scalars().unique().all()

    if not markets:
        raise HTTPException(status_code=404, detail="No markets found for this canonical key")

    sources = sorted(set(m.source for m in markets))

    # Merge outcomes across sources by team_id or normalized name
    # merge_key -> { name, team_id, outcome_ids: [int], team: Team|None }
    # #6641 — same rule, same placement inside the per-market loop, as the three
    # other chart readers in this file.
    from app.utils.duplicate_condition_outcomes import drop_duplicate_legs

    merged_outcomes: dict[str, dict] = {}
    for market in markets:
        for outcome in drop_duplicate_legs(
            market.outcomes, lambda o: o.external_id
        ):
            merge_key = _outcome_merge_key(outcome)
            if merge_key not in merged_outcomes:
                merged_outcomes[merge_key] = {
                    "name": outcome.name,
                    "team_id": outcome.team_id,
                    "team": outcome.team,
                    "outcome_ids": [],
                    "current_probabilities": [],
                    "changes_24h": [],
                    "opening_probabilities": [],
                    "ranks": [],
                }
            entry = merged_outcomes[merge_key]
            entry["outcome_ids"].append(outcome.id)
            if outcome.current_probability is not None:
                entry["current_probabilities"].append(float(outcome.current_probability))
            # #10248 D5 — `reader_change_24h`.
            chg = reader_change_24h(
                market, outcome.id, outcome.current_probability,
                outcome.probability_change_24h,
            )
            if chg is not None:
                entry["changes_24h"].append(float(chg))
            if outcome.opening_probability is not None:
                entry["opening_probabilities"].append(float(outcome.opening_probability))
            if outcome.rank is not None:
                entry["ranks"].append(outcome.rank)
            # Prefer the team-linked entry for name/team
            if outcome.team and not entry["team"]:
                entry["team"] = outcome.team
                entry["name"] = outcome.name

    # Sort merged outcomes by average current probability
    sorted_merged = sorted(
        merged_outcomes.values(),
        key=lambda o: (
            mean(o["current_probabilities"]) if o["current_probabilities"] else 0
        ),
        reverse=True,
    )

    # Top N outcome merge keys
    top_entries = sorted_merged[:top]
    top_outcome_ids = set()
    for entry in top_entries:
        top_outcome_ids.update(entry["outcome_ids"])

    # All outcome IDs for Field computation
    all_outcome_ids = []
    for entry in sorted_merged:
        all_outcome_ids.extend(entry["outcome_ids"])

    if not all_outcome_ids:
        return {
            "market_id": markets[0].id,
            "market_name": markets[0].name,
            "canonical_key": canonical_key,
            "sources": sources,
            "hours": hours,
            "top": top,
            "timeline": [],
            "outcomes": [],
        }

    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    # Fetch all snapshots across all sibling markets
    snapshot_query = (
        select(FuturesOddsSnapshot)
        .where(
            FuturesOddsSnapshot.outcome_id.in_(all_outcome_ids),
            FuturesOddsSnapshot.captured_at >= cutoff,
        )
        .order_by(FuturesOddsSnapshot.captured_at)
    )
    result = await db.execute(snapshot_query)
    # #5898, and this is the fourth and last chart reader in this file. It is the
    # explicit cross-source surface, so an unsupported row here is published
    # BESIDE the honest venue's line as if the two disagreed about the world —
    # the source-divergence-is-a-data-bug ruling in reverse. Same rule, same
    # per-row bookmaker key, so the sibling market's point at that timestamp is
    # untouched.
    snapshots = _drop_unsupported_snapshot_points(
        list(result.scalars().all()),
        [o for m in markets for o in m.outcomes],
        _exclusive_field_outcome_ids(markets),
    )

    if not snapshots:
        return {
            "market_id": markets[0].id,
            "market_name": markets[0].name,
            "canonical_key": canonical_key,
            "sources": sources,
            "hours": hours,
            "top": top,
            "timeline": [],
            "outcomes": [],
        }

    # Build outcome_id -> merge_key lookup
    oid_to_merge_key: dict[int, str] = {}
    merge_key_list = list(merged_outcomes.keys())
    for mk in merge_key_list:
        for oid in merged_outcomes[mk]["outcome_ids"]:
            oid_to_merge_key[oid] = mk

    # Determine bucket size
    now = datetime.now(timezone.utc)
    primary = markets[0]
    if primary.commence_time and now >= primary.commence_time:
        bucket_seconds = 900
    else:
        bucket_seconds = 3600

    # Group snapshots: merge_key -> bucket_key -> [probabilities]
    # This averages across sources automatically since different outcome_ids
    # from different sources map to the same merge_key
    merged_buckets: dict[str, dict[int, list[float]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for snap in snapshots:
        if snap.probability is not None:
            mk = oid_to_merge_key.get(snap.outcome_id)
            if mk is None:
                continue
            ts = int(snap.captured_at.timestamp())
            bucket_key = (ts // bucket_seconds) * bucket_seconds
            merged_buckets[mk][bucket_key].append(float(snap.probability))

    # Collect all bucket keys
    all_bucket_keys: set[int] = set()
    for buckets in merged_buckets.values():
        all_bucket_keys.update(buckets.keys())
    sorted_bucket_keys = sorted(all_bucket_keys)

    # Top merge keys
    top_merge_keys = set()
    for entry in top_entries:
        mk_match = _outcome_merge_key_from_entry(entry)
        top_merge_keys.add(mk_match)

    # Build timeline
    timeline = []
    for bucket_key in sorted_bucket_keys:
        bucket_ts = datetime.fromtimestamp(bucket_key, tz=timezone.utc).isoformat()
        tl_entry: dict = {"timestamp": bucket_ts, "outcomes": {}}
        field_prob = 0.0

        for mk, entry in merged_outcomes.items():
            probs = merged_buckets.get(mk, {}).get(bucket_key, [])
            if not probs:
                continue
            avg_prob = mean(probs)

            if mk in top_merge_keys:
                tl_entry["outcomes"][entry["name"]] = round(avg_prob, 6)
            else:
                field_prob += avg_prob

        if len(sorted_merged) > top and field_prob > 0:
            tl_entry["outcomes"]["Field"] = round(field_prob, 6)

        timeline.append(tl_entry)

    # Build outcome metadata
    outcomes_meta = []
    for entry in top_entries:
        avg_prob = mean(entry["current_probabilities"]) if entry["current_probabilities"] else None
        avg_change = mean(entry["changes_24h"]) if entry["changes_24h"] else None
        avg_opening = mean(entry["opening_probabilities"]) if entry["opening_probabilities"] else None
        best_rank = min(entry["ranks"]) if entry["ranks"] else None

        meta: dict = {
            "id": entry["outcome_ids"][0] if entry["outcome_ids"] else None,
            "name": entry["name"],
            "current_probability": round(avg_prob, 6) if avg_prob is not None else None,
            "rank": best_rank,
            "probability_change_24h": round(avg_change, 6) if avg_change is not None else None,
            "opening_probability": round(avg_opening, 6) if avg_opening is not None else None,
        }
        team = entry.get("team")
        if team:
            meta["team_id"] = team.id
            meta["logo_small"] = team.logo_url_small
            meta["logo_large"] = team.logo_url_large
            meta["primary_color"] = team.primary_color
            meta["secondary_color"] = team.secondary_color
            meta["abbreviation"] = team.abbreviation
            meta["record"] = team.current_record
            meta["location"] = team.location
            meta["espn_id"] = team.espn_id

        outcomes_meta.append(meta)

    # Add Field
    if len(sorted_merged) > top:
        remaining = sorted_merged[top:]
        field_current = 0.0
        for entry in remaining:
            if entry["current_probabilities"]:
                field_current += mean(entry["current_probabilities"])
        outcomes_meta.append({
            "id": None,
            "name": "Field",
            "current_probability": round(field_current, 6),
        })

    return {
        "market_id": markets[0].id,
        "market_name": markets[0].name,
        "canonical_key": canonical_key,
        "sources": sources,
        "sport_category": correct_rate_decision_category(
            markets[0].name, markets[0].llm_sport_category
        ),
        "source": "merged",
        "hours": hours,
        "top": top,
        # #7077 live half, same defect on the sibling door. This one is read by
        # the web (`frontend/lib/api.ts:1104`), not native. Fixed with the same
        # helper rather than left lying: one door honest and its twin not is how
        # the next reader gets the wrong domain from the other route.
        **_measure_timeline_coverage(timeline),
        # ANNOTATED — queue 333, C272/B4 zero-read census (#1620).
        # Self-describing payload metadata: it says what one step of `timeline` below
        # actually spans, which is not recoverable from the series itself. No client
        # reads it yet; a chart that labels its own x-axis will need it.
        # ⚠️ STRIP-UNSAFE: `bucketSeconds` is a NON-OPTIONAL `Int` in shipped iOS
        # (Models/FuturesModels.swift:302) — removing it makes `Decodable` throw on
        # every build already in the wild.
        "bucket_seconds": bucket_seconds,
        "timeline": timeline,
        "outcomes": outcomes_meta,
    }


def _coverage_of(stamps: list) -> dict:
    """The one measurement both chart doors report, given their instants.

    Nulls rather than zeros on an empty series — gotcha #53: "no observations"
    and "an instant of observation" must not share a shape. One observation is
    `coverage_hours: 0.0` with `observation_times: 1`, which is a different
    sentence from `None`/`0` and has to render differently.
    """
    if not stamps:
        return {
            "coverage_start": None,
            "coverage_end": None,
            "coverage_hours": None,
            "observation_times": 0,
        }

    first, last = min(stamps), max(stamps)
    return {
        "coverage_start": first.isoformat(),
        "coverage_end": last.isoformat(),
        "coverage_hours": round((last - first).total_seconds() / 3600, 2),
        "observation_times": len({s.isoformat() for s in stamps}),
    }


def _parse_stamp(raw):
    """ISO string -> datetime, or None. A bad stamp is skipped, never fatal."""
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw
    try:
        return datetime.fromisoformat(raw)
    except (TypeError, ValueError):  # pragma: no cover - defensive
        return None


def _measure_timeline_coverage(timeline: list) -> dict:
    """Coverage of a BUCKETED series (`/probability-timeline`, #7077).

    The door native's futures chart actually reads — `APIClient.swift:929`.
    Nothing native calls `/futures/{id}/history`, so this is the payload behind
    the Game Awards screenshot: `actual_hours` 168, nine buckets over 20.0 h.

    Measured off the bucket stamps because those are the x-positions drawn; a
    coverage claim taken from the raw rows would disagree with the plotted line
    by up to one `bucket_seconds`, which is a second error covering the first.
    """
    stamps = [
        s for s in (_parse_stamp((b or {}).get("timestamp")) for b in (timeline or []))
        if s is not None
    ]
    return _coverage_of(stamps)


def _measure_history_coverage(outcome_history: dict) -> dict:
    """Measure the span the served points ACTUALLY cover (#7077 live half).

    `actual_hours` is the window this route SEARCHED, not the window the data
    covers, and nothing in the payload has ever said the difference. Measured on
    production 2026-09-19 against the three markets Alex's build-15 phone walk
    named:

    | market | requested | served `actual_hours` | points actually span |
    |---|---|---|---|
    | 58321581 Game Awards | 168 h | **168** | **19.3 h**, all on Sep 18 |
    | 61122553 Meta training pause | 168 h | **168** | 75.4 h, 2 points/outcome |
    | 59530987 US bank failure | 168 h | **720** (auto-extended) | 598.6 h |

    So the field named "actual" echoes either the request or an internal
    `_EXTEND_TIERS` constant, and never the observations. A client that draws its
    domain from it draws a week and plots one day into it — which is exactly the
    Game Awards screenshot, six x-axis ticks all reading "Sep 18".

    `total_data_points` cannot stand in for this either: it is summed ACROSS
    outcomes, so Game Awards reports 80 from 8 distinct observation times, and a
    24-outcome field would clear the `sparse` threshold on one observation each.
    `observation_times` below is that count un-multiplied.

    Measured AFTER `_apply_settled_winner_freeze`, deliberately: the span
    reported is the span the chart DRAWS, injected settlement point included,
    because a domain label that disagreed with the plotted line would be a second
    error covering the first.

    Returns nulls rather than zeros on an empty history — gotcha #53: "no
    observations" and "an instant of observation" must not share a shape.
    """
    stamps = []
    seen_raw: set[str] = set()
    for entry in outcome_history.values():
        for point in entry.get("history") or []:
            raw = point.get("timestamp")
            if isinstance(raw, str):
                if raw in seen_raw:
                    continue
                seen_raw.add(raw)
            parsed = _parse_stamp(raw)
            if parsed is not None:
                stamps.append(parsed)

    return _coverage_of(stamps)


def _select_charted_outcome_ids(
    charted_outcomes: list,
    chartable_ids: set,
    top_n: int,
    champion: Optional[str],
) -> list[int]:
    """Which legs this chart draws, given the window that was actually read (#7936).

    LIFTED OUT SO THE WINDOW CAN CHANGE UNDER IT. This rule used to run exactly
    once, against the REQUESTED window, and the sparse tiers below then widened
    the search while still filtering through that first answer. The selection was
    therefore made before the window was known to be wrong and never revisited,
    so widening could only look for more points belonging to legs chosen when
    there were almost none to choose from.

    WHAT A READER SAW (production 2026-09-22 05:31Z, market 60608901, "AFC
    Defensive Player of the Month in September", 50 outcomes):

        /history?hours=168 -> outcomes: 1,  total_data_points: 1,  actual_hours: 168
        /history?hours=720 -> outcomes: 10, total_data_points: 10

    One leg had a supported point inside 7 days, so `chartable_ids` held one id
    and the other nine slots went to the top `current_probability` legs — none of
    which hold a point at 30 days either. The extend fired, read 720 hours,
    filtered the result through those ten ids, found 1, and its `>` test compared
    1 against 1. `actual_hours` stayed 168 and the web chart's `totalPoints < 2`
    branch printed "Limited price history available" over a market whose 30-day
    read serves ten points across ten legs.

    THE SAME RULE, NOT A SECOND ONE. Both call sites run this function, so the
    charted set is a pure function of (field, chartable set, top_n, champion) and
    the two windows cannot drift apart by being maintained separately — which is
    how the pre-extend answer came to outlive the window it described. Every
    clause below is #5898's partition, #225's winner and #232's champion, moved
    verbatim; none of their semantics change.

    CANNOT MOVE THE COMMON CASE. A market dense enough that the sparse tiers
    never fire calls this exactly once, with exactly today's inputs. A market
    that does extend but whose wider window turns up the same chartable legs gets
    an identical list. The answer can only differ where the wider window has
    legs to draw that the narrow one did not — which is the defect itself.
    """
    # Default to top N outcomes by current probability, chartable legs first
    capped_n = min(top_n, 50)
    # FALLS BACK WHOLE when the window holds nothing supported at all: with no
    # chartable leg the partition carries no information, and demoting on it
    # would reorder a market on noise. Today's order then stands and the
    # sparse tiers below reach further back, which is that case's own repair.
    _prefer_chartable = bool(chartable_ids)
    sorted_outcomes = sorted(
        charted_outcomes,
        key=lambda o: (
            _prefer_chartable and o.id in chartable_ids,
            o.current_probability or 0,
        ),
        reverse=True
    )[:capped_n]
    outcome_ids = [o.id for o in sorted_outcomes]
    # #225 Item 3 — settled charts show the completed journey: the graded
    # winner's line MUST appear even when it was a longshot (low
    # current_probability) or the market's prices went stale/None at
    # settlement. Without this, a settled winner-field charts everyone BUT the
    # winner (the "path to resolution" that never resolves).
    _selected = set(outcome_ids)
    for o in charted_outcomes:
        if getattr(o, "is_winner", False) and o.id not in _selected:
            outcome_ids.append(o.id)
            _selected.add(o.id)
    # #232 — same guarantee for the odds_api winner-field class, where the
    # champion is known only by NAME (no is_winner grade): force its line in
    # even if it fizzled to a longshot, so its path can resolve below.
    if champion and not any(getattr(o, "is_winner", False) for o in charted_outcomes):
        _cnorm = _norm_outcome_name(champion)
        for o in charted_outcomes:
            if _norm_outcome_name(getattr(o, "name", "")) == _cnorm and o.id not in _selected:
                outcome_ids.append(o.id)
                _selected.add(o.id)
    return outcome_ids


@router.get("/{market_id}/history")
async def get_futures_history_cached(
    market_id: int,
    outcome_id: Optional[int] = Query(None, description="Filter to specific outcome"),
    hours: int = Query(168, description="Hours of history (default 7 days)"),
    top_n: int = Query(10, description="Number of top outcomes to return (default 10, max 50)"),
    champion: Optional[str] = Query(
        None,
        description="Settled winner-field champion NAME (#232). When the market carries "
        "no is_winner grade (odds_api winner fields never do), resolve this outcome's "
        "evolution line to 1.0. Callers pass the concept's authoritative structural crown.",
    ),
    db: AsyncSession = Depends(get_db),
    history_range: Optional[str] = Query(None, alias="range", description=_FULL_RANGE_DOC),
    fresh: bool = False,
    representation: Optional[str] = None,
):
    """Cached HTTP entry for ``GET /api/futures/{market_id}/history`` (<= 60 s)."""
    pair = get_registered_futures_pair(market_id)
    if pair is not None and representation != REPRESENTATION_SOURCE:
        canonical_id = int(pair.canonical.market_id)
        key = _futures_page_cache.history_key(
            canonical_id, outcome_id, hours, top_n, champion, history_range
        )
        reg_key = f"registered:{key}"
        cacheable_reg = outcome_id is None and not (
            isinstance(champion, str) and champion.strip()
        )
        if cacheable_reg:
            off_path_resp = await _serve_or_prepare_off_path_chart_response(
                db=db,
                route_kind="reghist",
                market_id=canonical_id,
                hours=hours,
                top_n=top_n,
                history_range=history_range,
                fresh=fresh,
                page_cache_key=reg_key,
                fallback_build_for_hours=lambda short_h: _registered_history_response(
                    db, pair, outcome_id, short_h, top_n, None
                ),
            )
            if off_path_resp is not None:
                return off_path_resp

        long_range_reg = wants_full_range(history_range) or hours > 168

        async def _refresh_registered() -> dict:
            from app.services.database import async_session_maker

            async with async_session_maker() as refresh_db:
                return await _registered_history_response(
                    refresh_db, pair, outcome_id, hours, top_n, history_range
                )

        try:
            return await _futures_page_cache.serve_cached_or_build(
                key=reg_key,
                fresh=fresh,
                build=lambda: _registered_history_response(
                    db, pair, outcome_id, hours, top_n, history_range
                ),
                ttl_for=_futures_page_cache.history_ttl,
                market_lock_key=("history_market", canonical_id) if long_range_reg else None,
                allow_stale=long_range_reg,
                refresh_build=_refresh_registered if (long_range_reg and not fresh) else None,
            )
        except (HTTPException, ChartBudgetExceeded) as exc:
            if BYPASS_OFF_PATH_CHART_GATE.get() or (
                isinstance(exc, HTTPException) and exc.status_code != 504
            ):
                raise
            return await _handle_chart_budget_fallback(
                db=db,
                route_kind="reghist",
                market_id=canonical_id,
                hours=hours,
                top_n=top_n,
                history_range=history_range,
                fresh=fresh,
                page_cache_key=reg_key,
                cacheable_resp=cacheable_reg,
                fallback_build_for_hours=lambda short_h: _registered_history_response(
                    db, pair, outcome_id, short_h, top_n, None
                ),
            )
    long_range = wants_full_range(history_range) or hours > 168
    hist_key = _futures_page_cache.history_key(
        market_id,
        outcome_id,
        hours,
        top_n,
        champion,
        history_range,
    )
    prefetched_market_holder: list[FuturesMarket] = []

    async def _run_history_with_prefetch(**hist_kwargs):
        if prefetched_market_holder:
            token = _PREFETCHED_FUTURES_MARKET.set(
                (int(market_id), prefetched_market_holder[0])
            )
            try:
                return await get_futures_history(**hist_kwargs)
            finally:
                _PREFETCHED_FUTURES_MARKET.reset(token)
        return await get_futures_history(**hist_kwargs)

    if outcome_id is None and not (isinstance(champion, str) and champion.strip()):
        off_path_resp = await _serve_or_prepare_off_path_chart_response(
            db=db,
            route_kind="hist",
            market_id=market_id,
            hours=hours,
            top_n=top_n,
            history_range=history_range,
            fresh=fresh,
            page_cache_key=hist_key,
            fallback_build_for_hours=lambda short_h: get_futures_history(
                market_id=market_id,
                outcome_id=outcome_id,
                hours=short_h,
                top_n=top_n,
                champion=champion,
                db=db,
                history_range=None,
            ),
            market_out=prefetched_market_holder,
        )
        if off_path_resp is not None:
            return off_path_resp

    async def _refresh_standard() -> dict:
        from app.services.database import async_session_maker

        async with async_session_maker() as refresh_db:
            return await get_futures_history(
                market_id=market_id,
                outcome_id=outcome_id,
                hours=hours,
                top_n=top_n,
                champion=champion,
                db=refresh_db,
                history_range=history_range,
            )

    try:
        return await _futures_page_cache.serve_cached_or_build(
            key=hist_key,
            fresh=fresh,
            build=lambda: _run_history_with_prefetch(
                market_id=market_id,
                outcome_id=outcome_id,
                hours=hours,
                top_n=top_n,
                champion=champion,
                db=db,
                history_range=history_range,
            ),
            ttl_for=_futures_page_cache.history_ttl,
            market_lock_key=("history_market", int(market_id)) if long_range else None,
            allow_stale=long_range,
            refresh_build=_refresh_standard if (long_range and not fresh) else None,
        )
    except (HTTPException, ChartBudgetExceeded) as exc:
        if BYPASS_OFF_PATH_CHART_GATE.get() or (
            isinstance(exc, HTTPException) and exc.status_code != 504
        ):
            raise
        return await _handle_chart_budget_fallback(
            db=db,
            route_kind="hist",
            market_id=market_id,
            hours=hours,
            top_n=top_n,
            history_range=history_range,
            fresh=fresh,
            page_cache_key=hist_key,
            cacheable_resp=(
                outcome_id is None
                and not (isinstance(champion, str) and champion.strip())
            ),
            fallback_build_for_hours=lambda short_h: get_futures_history(
                market_id=market_id,
                outcome_id=outcome_id,
                hours=short_h,
                top_n=top_n,
                champion=champion,
                db=db,
                history_range=None,
            ),
        )


async def _registered_history_response(
    db: AsyncSession,
    pair: RegisteredFuturesPair,
    outcome_id: int | None,
    hours: int,
    top_n: int,
    history_range: str | None,
) -> dict:
    result = await db.execute(
        _verified_title_market_stmt().where(
            FuturesMarket.id == pair.canonical.market_id
        )
    )
    market = result.unique().scalar_one_or_none()
    if market is None:
        raise HTTPException(status_code=404, detail="Market not found")
    verdict = await _resolve_verified_title(db, market)
    if not isinstance(verdict, Composition) or verdict.registered_outcomes is None:
        raise HTTPException(status_code=503, detail="Combined history is unavailable")

    alias_by_canonical = dict(pair.outcomes)
    canonical_by_alias = {alias: canonical for canonical, alias in pair.outcomes}
    ranked = sorted(
        verdict.registered_outcomes,
        key=lambda row: (-(verdict.overlay[row["id"]].probability or 0), row["id"]),
    )
    if outcome_id is None:
        selected = ranked[: max(1, min(top_n, 50))]
    else:
        canonical_id = canonical_by_alias.get(outcome_id, outcome_id)
        selected = [row for row in ranked if row["id"] in {outcome_id, canonical_id}]

    histories: dict[str, list[dict]] = {}
    ranges: list[dict] = []
    actual_hours = hours
    if selected:
        requested_ids = {row["id"] for row in selected}
        # Bound both venue reads under ONE cumulative deadline so registered pairs
        # never spend two 3.5s budgets sequentially (#14074, 112897 504s).
        share_budget = not BYPASS_OFF_PATH_CHART_GATE.get()
        dl_tok = (
            _CURRENT_CHART_DEADLINE.set(_CURRENT_CHART_DEADLINE.get() or new_chart_deadline())
            if share_budget
            else None
        )
        gate_tok = BYPASS_OFF_PATH_CHART_GATE.set(True) if share_budget else None
        try:
            for identity in (pair.canonical, pair.alias):
                side_ids = (
                    {alias_by_canonical.get(oid, oid) for oid in requested_ids}
                    if identity == pair.alias
                    else requested_ids
                )
                source = await get_futures_history(
                    market_id=identity.market_id,
                    outcome_id=next(iter(side_ids)) if outcome_id is not None else None,
                    hours=hours,
                    top_n=top_n,
                    champion=None,
                    db=db,
                    history_range=history_range,
                    selected_outcome_ids=side_ids,
                )
                histories[identity.source] = source["outcomes"]
                actual_hours = max(actual_hours, source.get("actual_hours", hours))
                if detail_range := source.get("history_range"):
                    ranges.append(detail_range)
        finally:
            if gate_tok is not None:
                BYPASS_OFF_PATH_CHART_GATE.reset(gate_tok)
            if dl_tok is not None:
                _CURRENT_CHART_DEADLINE.reset(dl_tok)

    lines = merge_registered_pair_history(pair, histories, selected)
    for rank, line in enumerate(lines, 1):
        overlay = verdict.overlay[line["outcome_id"]]
        line["current_probability"] = overlay.probability
        line["contributing_sources"] = overlay.contributing_sources
        line["rank"] = rank
    history_sources = {
        source
        for line in lines
        for point in line["history"]
        for source in point["contributing_sources"]
    }
    response = {
        "market_id": pair.canonical.market_id,
        "market_name": pair.title,
        "hours": hours,
        "actual_hours": actual_hours,
        "question_identity": verdict.question_identity,
        "representation": REPRESENTATION_VERIFIED_TITLE,
        "contributing_sources": verdict.contributing_sources,
        "outcomes": lines,
        "total_data_points": sum(len(line["history"]) for line in lines),
        **_measure_history_coverage({line["outcome_id"]: line for line in lines}),
    }
    if len(history_sources) == 2:
        response["history_basis"] = {"kind": "combined", "market_id": pair.canonical.market_id}
    elif history_sources:
        source = next(iter(history_sources))
        identity = pair.canonical if source == pair.canonical.source else pair.alias
        response["history_basis"] = {
            "kind": "single_source", "market_id": identity.market_id, "source": source,
        }
    if ranges:
        earliest = min(ranges, key=lambda value: value.get("window_start") or "~")
        partial = any(value.get("served_history") == "partial" for value in ranges)
        response["history_range"] = {
            "requested": "full",
            "window_start": earliest.get("window_start"),
            "window_start_basis": earliest.get("window_start_basis"),
            "served_history": "partial" if partial else "complete",
        }
    return response


_SINGLE_OUTCOME_HISTORY_SLOW_LOG_MS = 1500
_SINGLE_OUTCOME_TIMING_FIELDS = (
    "mode_dense",
    "instants_ms",
    "instants_rows",
    "max_field_ts_ms",
    "dense_ms",
    "dense_rows",
    "field_ms",
    "field_rows",
)


def _format_single_outcome_history_timings(
    meta: dict[str, int],
    *,
    market_id: int,
    outcome_id: int,
    hours: int,
    n_outcomes: int,
    points: int,
    total_ms: int,
    pre_fetch_ms: int,
    venue_archive_ms: int,
    carry_ms: int,
    devig_ms: int,
    build_ms: int,
    python_ms: int,
    ext_meta: dict[str, int] | None = None,
    error_name: str | None = None,
) -> str:
    """Render strictly numeric/allowlisted stage timings for slow single-outcome calls (#14002)."""
    parts = [
        f"market_id={int(market_id)}",
        f"outcome_id={int(outcome_id)}",
        f"hours={int(hours)}",
        f"n_outcomes={int(n_outcomes)}",
        f"points={int(points)}",
        f"total_ms={int(total_ms)}",
        f"pre_fetch_ms={int(pre_fetch_ms)}",
    ]
    for key in _SINGLE_OUTCOME_TIMING_FIELDS:
        if key in meta:
            parts.append(f"{key}={int(meta[key])}")
    parts.append(f"venue_archive_ms={int(venue_archive_ms)}")
    if ext_meta is not None:
        for key in _SINGLE_OUTCOME_TIMING_FIELDS:
            if key in ext_meta:
                parts.append(f"ext_{key}={int(ext_meta[key])}")
    parts.extend(
        [
            f"carry_ms={int(carry_ms)}",
            f"devig_ms={int(devig_ms)}",
            f"build_ms={int(build_ms)}",
            f"python_ms={int(python_ms)}",
        ]
    )
    if error_name:
        safe_error = "".join(ch for ch in error_name if ch.isalnum() or ch == "_")[:64]
        if safe_error:
            parts.append(f"error={safe_error}")
    return " ".join(parts)


def _emit_single_outcome_slow_log(
    so_state: dict, *, error_name: str | None = None
) -> None:
    """Emit stage timings for slow or interrupted single-outcome history calls (#14002)."""
    timings = so_state.get("timings")
    outcome_id = so_state.get("outcome_id")
    if timings is None or outcome_id is None:
        return
    try:
        t_end = perf_counter()
        total_ms = round((t_end - so_state["req_t0"]) * 1000)
        if total_ms < _SINGLE_OUTCOME_HISTORY_SLOW_LOG_MS and error_name is None:
            return
        t_build0 = so_state.get("t_build0", 0.0)
        build_ms = round((t_end - t_build0) * 1000) if t_build0 > 0 else 0
        ext_timings = so_state.get("ext_timings")
        db_ms = (
            timings.get("instants_ms", 0)
            + timings.get("max_field_ts_ms", 0)
            + timings.get("dense_ms", 0)
            + timings.get("field_ms", 0)
        )
        if ext_timings is not None:
            db_ms += (
                ext_timings.get("instants_ms", 0)
                + ext_timings.get("max_field_ts_ms", 0)
                + ext_timings.get("dense_ms", 0)
                + ext_timings.get("field_ms", 0)
            )
        carry_ms = so_state.get("carry_ms", 0)
        devig_ms = so_state.get("devig_ms", 0)
        pre_fetch_ms = so_state.get("pre_fetch_ms", 0)
        venue_archive_ms = so_state.get("venue_archive_ms", 0)
        python_ms = max(
            carry_ms + devig_ms + build_ms,
            max(0, total_ms - pre_fetch_ms - db_ms - venue_archive_ms),
        )
        logger.warning(
            "futures_history_single_outcome slow: %s",
            _format_single_outcome_history_timings(
                timings,
                market_id=so_state["market_id"],
                outcome_id=outcome_id,
                hours=so_state["hours"],
                n_outcomes=so_state.get("n_outcomes", 0),
                points=so_state.get("points", 0),
                total_ms=total_ms,
                pre_fetch_ms=pre_fetch_ms,
                venue_archive_ms=venue_archive_ms,
                carry_ms=carry_ms,
                devig_ms=devig_ms,
                build_ms=build_ms,
                python_ms=python_ms,
                ext_meta=ext_timings,
                error_name=error_name,
            ),
        )
    except Exception as exc:
        # Diagnostic logging must never break a served history response.
        logger.debug("futures_history_single_outcome slow log skipped (%s)", type(exc).__name__)


_CURRENT_SO_TIMING_STATE: ContextVar[Optional[dict]] = ContextVar(
    "_CURRENT_SO_TIMING_STATE", default=None
)


def _with_single_outcome_timing_log(fn):
    """Wrap ``get_futures_history`` with try/finally timing capture without re-indenting."""

    @wraps(fn)
    async def _wrapped(*args, **kwargs):
        so_state: dict = {
            "req_t0": perf_counter(),
            "outcome_id": kwargs.get("outcome_id"),
            "hours": kwargs.get("hours", 168),
            "market_id": kwargs.get("market_id", args[0] if args else 0),
            "n_outcomes": 0,
            "points": 0,
            "timings": None,
            "ext_timings": None,
            "pre_fetch_ms": 0,
            "venue_archive_ms": 0,
            "carry_ms": 0,
            "devig_ms": 0,
            "t_build0": 0.0,
        }
        token = _CURRENT_SO_TIMING_STATE.set(so_state)
        so_error: str | None = None
        try:
            return await fn(*args, **kwargs)
        except BaseException as exc:
            so_error = type(exc).__name__
            raise
        finally:
            _CURRENT_SO_TIMING_STATE.reset(token)
            _emit_single_outcome_slow_log(so_state, error_name=so_error)

    return _wrapped


_PREFETCHED_FUTURES_MARKET: ContextVar[Optional[tuple[int, FuturesMarket]]] = ContextVar(
    "_PREFETCHED_FUTURES_MARKET", default=None
)


@_with_single_outcome_timing_log
@_with_chart_deadline("history")
async def get_futures_history(
    market_id: int,
    outcome_id: Optional[int] = Query(None, description="Filter to specific outcome"),
    hours: int = Query(168, description="Hours of history (default 7 days)"),
    top_n: int = Query(10, description="Number of top outcomes to return (default 10, max 50)"),
    champion: Optional[str] = Query(
        None,
        description="Settled winner-field champion NAME (#232). When the market carries "
        "no is_winner grade (odds_api winner fields never do), resolve this outcome's "
        "evolution line to 1.0. Callers pass the concept's authoritative structural crown.",
    ),
    db: AsyncSession = Depends(get_db),
    history_range: Optional[str] = None,
    *,
    selected_outcome_ids: set[int] | None = None,
):
    """
    Get historical odds movement for a futures market.

    Returns time-series data for charting probability changes.
    Auto-extends the time window for sparse markets (common for non-sports
    futures like politics, economics, entertainment) to ensure meaningful
    chart data density.
    """
    # Only a real, non-empty champion name is usable (direct/unit callers may pass
    # the unresolved Query sentinel rather than None).
    if not isinstance(champion, str) or not champion.strip():
        champion = None
    # #683 — the same resolution for `range`, so a direct call's sentinel is today's read.
    full_range = wants_full_range(history_range)
    _so_state = _CURRENT_SO_TIMING_STATE.get()
    if _so_state is not None:
        _so_state["outcome_id"] = outcome_id
        _so_state["hours"] = hours
        _so_state["market_id"] = market_id
    _so_req_t0 = _so_state["req_t0"] if _so_state is not None else perf_counter()

    # Verify market exists (reuse preloaded market from off-path candidate probe only
    # when it is still live and un-expired on the same session; never after a rollback).
    _prefetched_pair = _PREFETCHED_FUTURES_MARKET.get()
    _prefetched_usable = False
    if _prefetched_pair is not None and _prefetched_pair[0] == int(market_id):
        from sqlalchemy import inspect as _sa_inspect

        _pstate = _sa_inspect(_prefetched_pair[1], raiseerr=False)
        _prefetched_usable = _pstate is None or (
            not _pstate.expired and not _pstate.detached
        )
    if _prefetched_usable:
        market = _prefetched_pair[1]
    else:
        result = await _chart_db_stage(
            db,
            lambda: db.execute(
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.outcomes))
                .where(FuturesMarket.id == market_id)
            ),
        )
        market = result.scalar_one_or_none()

    if not market:
        raise HTTPException(status_code=404, detail="Market not found")

    nominee_field = (
        await _chart_db_stage(db, lambda: grammy_nominee_fields(db, [market]))
    ).get(market.id)
    if nominee_field is not None and not any(o.id == outcome_id for o in market.outcomes):
        # Read the nominee field while keeping the response tied to the requested URL.
        market = nominee_field

    # #6641, same rule and same reason as `get_probability_timeline` above —
    # this is the other half of the same chart. No iOS client reads it, but the
    # web futures page does, and the payload carried the legs either way (four
    # rows served on 112868 where the board served three).
    from app.utils.duplicate_condition_outcomes import drop_duplicate_legs

    charted_outcomes = drop_duplicate_legs(
        market.outcomes, lambda o: o.external_id
    )
    if _so_state is not None:
        _so_state["market_id"] = market.id
        _so_state["n_outcomes"] = len(charted_outcomes)

    # #7747 — #7103'S GATE, WHICH THIS SIDE OF THE PAGE NEVER GOT. The detail
    # serializer passes `field_complete=prices_withheld == 0` into the same two
    # display steps this route runs through `devigged_consensus_by_time`, and
    # its comment says the hub "moves with it" because gating one surface and
    # not the other "would divide the same board by two different numbers". The
    # chart was not in that enumeration. So `/futures/61308736` served Jannik
    # Sinner at 0.315 in the hero and in his own All Outcomes row, and 0.203 in
    # the Probability Trend directly beneath them, both stamped
    # 2026-09-22T03:50:54Z: 32% over a line at 20%, one screen at 390px. 0.740
    # of the 1.555 divisor was Jakub Mensik, the single leg the page had just
    # declined to price.
    #
    # THE SAME SET FROM THE SAME TWO CALLS the serializer makes, never a second
    # predicate: a re-derivation here would be free to answer differently from
    # the page this has to agree with, which is the whole defect.
    #
    # NOT `_drop_unsupported_snapshot_points` BELOW, WHICH ANSWERS A DIFFERENT
    # QUESTION, and the difference was measured rather than assumed. #5898
    # refuses individual chart POINTS on the snapshot columns and it correctly
    # KEEPS Mensik's — his `last_price` is positive, which is that predicate's
    # rule 2. The detail withheld him on `volume_24h`, a column no snapshot row
    # carries. A gate sourced from the point filter would have left this board
    # exactly as it was, and the first draft of this fix did.
    #
    # PER BOARD, NOT PER INSTANT. The squeeze is a change of SCALE, so squeezing
    # some instants of one line and not others draws the scale change as a price
    # MOVE — the class `futures_history_basis` exists to close, reintroduced by
    # the fix for it.
    #
    # HERE, BEFORE THE SNAPSHOT READS, so the one query this can cost is not
    # interleaved with the auto-extend tiers that re-ask for a wider window.
    # Most boards never reach it: the predicate screens on the outcome rows
    # already in memory and only survivors cost a trade read.
    #
    # 🔴 THE SAME SET, WHICH MEANS THE SAME HELPER — `_withheld_price_outcome_ids`,
    # the one #6993 lifted so that "adding an arm here reaches every caller".
    # The first cut of this gate called `_unsupported_price_outcome_ids`
    # directly, i.e. ONE of the five arms the detail page unions (#5611's
    # Kalshi trade screen), and none of the other four: the Polymarket
    # refuted-midpoint arm (#5876), the book-refuted arm (#6532), the
    # empty-book arm (#6757, source-agnostic) and the unlocated-in-broken-field
    # arm (#7059). On any board one of those four withholds, the detail prints
    # RAW (`field_complete=False`) while this route still squeezed — the exact
    # two-scale defect above, re-entering through four doors the comment above
    # said were closed. The union is composed in one place so this route cannot
    # disagree with the page about which rows are refused.
    from app.utils.market_label_normalization import rewrite_playoff_round_shorthand
    from app.utils.outcome_display import (
        board_display_divisor,
        display_field_is_complete,
        fresh_kalshi_no_bid_outcome_ids,
    )

    _withheld_ids = await _chart_db_stage(
        db, lambda: _trade_supported_market_prices(db, market)
    )
    trades = dated_trade_points(_withheld_ids)
    _stale_outcome_ids: set[int] = set()
    if getattr(market, "status", None) == "open":
        from app.utils.market_staleness import stale_observation_keys

        _stale_outcome_ids = stale_observation_keys(
            (o.id, o.last_updated) for o in charted_outcomes
        )
        _stale_outcome_ids.difference_update(trades)
        _withheld_ids |= _stale_outcome_ids
    _no_bid_ids = fresh_kalshi_no_bid_outcome_ids(
        market, charted_outcomes, stale_outcome_ids=_stale_outcome_ids
    )
    _field_complete = not trades and display_field_is_complete(
        market,
        charted_outcomes,
        withheld_ids=_withheld_ids,
        stale_outcome_ids=_stale_outcome_ids,
    )
    _board_divisor = (
        None
        if trades
        else board_display_divisor(
            market,
            charted_outcomes,
            withheld_ids=_withheld_ids,
            stale_outcome_ids=_stale_outcome_ids,
            no_bid_ids=_no_bid_ids,
        )
    )
    _board_uses_scaled = _board_divisor is not None
    _board_is_incomplete = (not _field_complete) or any(
        getattr(o, "current_probability", None) is None
        and getattr(o, "id", None) not in _no_bid_ids
        and getattr(o, "is_winner", None) is None
        and getattr(o, "resolution_source", None) is None
        for o in charted_outcomes
    )
    _incomplete_board_divisor = (
        _board_divisor if (_board_is_incomplete and _board_divisor is not None) else None
    )

    # #7546 — THE SELECTION IS MADE BELOW, AFTER THE FIELD READ, AND NOT HERE.
    # It has no business being here any more: #4992 widened the snapshot query to
    # the whole field, so the read no longer depends on which legs are charted,
    # and choosing the ten before the rows arrive is what forced the choice to be
    # made on `current_probability` alone. See the block after `field_rows`.

    # --- Auto-extend for sparse markets ---
    # Try the requested window first. If too few snapshots, widen to 30d then 90d.
    # This is critical for non-sports futures (polled every 1-2h) whose 7-day
    # window may contain only a handful of data points.
    requested_hours = hours
    actual_hours = hours
    auto_extended = False

    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    # #4992 — THE WHOLE FIELD, IN THE QUERY THE CHART ALREADY RAN.
    #
    # The window used to select `outcome_ids` (the ten charted lines). It now
    # selects every outcome of the market, because the de-vig below is only
    # meaningful over a book's WHOLE quoted column: `remove_vig_nway` divides a
    # column by its own sum, so ten of 205 outcomes would divide by the wrong
    # number and force the ten to sum to 1.0. Widening the existing read keeps
    # this route at one round trip per window instead of two.
    #
    # THE CHARTED SUBSET IS TAKEN BACK OUT IMMEDIATELY, so everything downstream
    # — #5898's filter, the sparse tiers, the point counter — sees exactly the
    # rows it saw before and none of their semantics move. The sparse tiers in
    # particular ask "does this outcome have enough points to draw", and handing
    # them a 205-outcome row count would answer a different question.

    # Fetch snapshots for the initial window
    _single_outcome_target_ts: set[datetime] | None = None
    _all_field_outcome_ids = [o.id for o in (market.outcomes or ())]
    _so_timings: dict[str, int] | None = None
    _so_ext_timings: dict[str, int] | None = None
    _so_pre_fetch_ms = 0
    _so_venue_archive_ms = 0
    _hist_from_cache = False
    older_live = None
    _live_basis = None
    if (
        outcome_id is not None
        and hours > 168
        and not full_range
        and _session_is_postgres(db)
    ):
        _so_cache_res = await _read_cached_single_outcome_history(
            db,
            market=market,
            target_outcome_id=outcome_id,
            all_outcome_ids=_all_field_outcome_ids,
            cutoff=cutoff,
            hours=hours,
            omit_over_sum_cap=_board_uses_scaled,
        )
        if _so_cache_res.hit:
            _hist_from_cache = True
            field_rows = _so_cache_res.field_rows
            _single_outcome_target_ts = _so_cache_res.target_ts
        else:
            _so_timings = {}
            _so_pre_fetch_ms = round((perf_counter() - _so_req_t0) * 1000)
            if _so_state is not None:
                _so_state["timings"] = _so_timings
                _so_state["pre_fetch_ms"] = _so_pre_fetch_ms
            field_rows, _single_outcome_target_ts = await _fetch_single_outcome_window_snapshots(
                db,
                target_outcome_id=outcome_id,
                all_outcome_ids=_all_field_outcome_ids,
                cutoff=cutoff,
                hours=hours,
                mutually_exclusive=getattr(market, "mutually_exclusive", True),
                timings=_so_timings,
                omit_over_sum_cap=_board_uses_scaled,
            )
    else:
        if _session_is_postgres(db):
            _hist_cache_res = await _read_cached_market_rows(
                db,
                market=market,
                all_outcome_ids=_all_field_outcome_ids,
                cutoff=None if full_range else cutoff,
                hours=None if full_range else hours,
                full_range=bool(full_range),
            )
            if _hist_cache_res.hit:
                _hist_from_cache = True
                field_rows = _hist_cache_res.rows
                if full_range and field_rows:
                    _first_hist = min(r.captured_at for r in field_rows)
                    if _first_hist < cutoff:
                        cutoff = _first_hist
                        actual_hours = full_range_hours_since(cutoff)
                        _live_basis = FULL_RANGE_BASIS_LIVE
        if not _hist_from_cache:
            if _session_is_postgres(db):
                field_rows = await _chart_db_stage(
                    db,
                    lambda: _fetch_window_snapshot_points(
                        db, _all_field_outcome_ids, cutoff, market_id=market.id
                    ),
                )
            else:
                snapshot_query = select(FuturesOddsSnapshot)
                if _all_field_outcome_ids:
                    snapshot_query = snapshot_query.where(
                        FuturesOddsSnapshot.outcome_id.in_(_all_field_outcome_ids),
                        FuturesOddsSnapshot.captured_at >= cutoff,
                    )
                else:
                    snapshot_query = snapshot_query.join(
                        FuturesOutcome,
                        FuturesOutcome.id == FuturesOddsSnapshot.outcome_id,
                    ).where(
                        FuturesOutcome.market_id == market.id,
                        FuturesOddsSnapshot.captured_at >= cutoff,
                    )
                result = await _chart_db_stage(db, lambda: db.execute(snapshot_query))
                field_rows = sorted(
                    result.scalars().all(),
                    key=lambda r: (
                        r.captured_at,
                        r.id if isinstance(getattr(r, "id", None), int) else 0,
                    ),
                )
    # #683 — `range=full` reaches OUR captures' lifetime too, not only the
    # archive's (`full_range_live`). The older instants are prepended to the same
    # field rows, so every rule below runs on them unchanged, and the window then
    # starts at the first capture drawn. No extend tier runs under full: nothing
    # older than the first capture exists for one to find.
    if full_range and not _hist_from_cache:
        older_live = await read_older_live(
            db, [o.id for o in market.outcomes], before=cutoff
        )
        if older_live.rows:
            field_rows = older_live.rows + field_rows
            cutoff = older_live.first
            actual_hours = full_range_hours_since(cutoff)
            _live_basis = FULL_RANGE_BASIS_LIVE
    if _single_outcome_target_ts is None:
        if _session_is_postgres(db) and not _hist_from_cache:
            _hist_straddling = await _chart_db_stage(
                db,
                lambda: _fetch_straddling_folded_rows(
                    db, _all_field_outcome_ids, cutoff, field_rows
                ),
            )
            if _hist_straddling:
                field_rows = list(_hist_straddling) + field_rows
        if field_rows:
            _use_aligned_grid = bool(full_range or actual_hours > 168)
            field_rows = _expand_folded_snapshot_rows(
                field_rows,
                cutoff=cutoff,
                upper_bound=datetime.now(timezone.utc),
                step_floor_seconds=3600 if _use_aligned_grid else None,
                max_points_per_run=min(max(360, int(actual_hours) // 2), 2160),
                align_interior_to_grid=_use_aligned_grid,
                deadline=_CURRENT_CHART_DEADLINE.get(),
            )
            _enforce_chart_budget()
    # #5898 — filtered BEFORE the sparse-window decision below, never after. The
    # tiers ask "does this outcome have enough points to draw", and a refused
    # point is not a point: counting it can leave a chart thin rather than widen
    # it. A market whose recent history is entirely fabricated now reaches back
    # for real history instead of charting the fabrication.
    #
    # `field_rows` is deliberately left unfiltered, and that is the one place the
    # two diverge. #5898 governs which points a reader is SHOWN; `field_rows` is
    # the denominator of the book's own overround, and a book's quoted column is
    # what it quoted. Dropping part of it would inflate every outcome that
    # survived — a second error to cover the first.
    field_rows, thin_windows = _project_thin_history_reads(market, field_rows)
    _history_field_ids = _exclusive_field_outcome_ids([market])
    _supported_field = _drop_unsupported_snapshot_points(
        field_rows, charted_outcomes, _history_field_ids
    )

    # #7546 — SPEND THE TEN SLOTS ON LEGS THAT CAN ACTUALLY DRAW.
    #
    # `current_probability` is not always a probability. On Kalshi's 133-leg
    # FedEx Open de France winner board (61461681) every one of the 128 legs with
    # `yes_bid = 0.0000` stores its ASK there — 127 of 133 have
    # `current_probability == current_yes_ask` — and the column sums to 17.60 on a
    # field the classifier proved single-winner. Ranking on it therefore ranks by
    # the size of an untaken offer, so the ten slots went to the ten biggest
    # unsupported asks and `_drop_unsupported_snapshot_points` below then refused
    # them, exactly as the ladder does. Eight of the ten lost every point and the
    # reader got two lines. The five legs that carry a real bid — Hovland, Pavon,
    # Gerard, Cameron Smith, Michael Kim, the only names on the board a person
    # could trade — rank 129th to 133rd on that column and were never candidates,
    # while holding supported points the whole time. Measured on production
    # 2026-09-20 19:2xZ; the served payload's 7 and 4 points reproduce exactly.
    #
    # THE FILTER WAS RIGHT AND STAYS UNTOUCHED. Nothing here overrides #5898 or
    # shows a refused point: the legs below are ordered so that the slots go to
    # legs with something honest to draw, and a leg with nothing honest to draw is
    # demoted rather than rescued. A chart that cannot be filled honestly is still
    # left empty.
    #
    # A PARTITION, NOT A NEW SCORE, so the common case cannot move. Legs are split
    # on "does this leg keep at least one point in this window", each side keeps
    # today's `current_probability` ordering, and the sides are concatenated. When
    # every candidate is chartable — every healthy market — side B is empty and
    # the resulting order is byte-for-byte today's. It can only differ on a market
    # that was about to spend a slot on a leg that draws nothing.
    #
    # NO NEW QUERY AND NO SECOND PREDICATE: this reads the pass over `field_rows`
    # already in hand, which the charted subset is then taken out of. The
    # predicate is per row and independent of the rows beside it, so filtering the
    # field and then subsetting is the same list as subsetting and then filtering
    # — the identity that lets one pass serve both.
    _chartable_ids = {r.outcome_id for r in _supported_field}

    # #11493: a division the playoff grid has put out is not DRAWN (the legend
    # listed "AL Central" beside the two live divisions). Both selections below
    # choose from this list; `charted_outcomes` stays the whole field, so the
    # scale contract divides and validates exactly as before. An explicit
    # `outcome_id` is the caller's ask and is served.
    drawable_outcomes = drop_out_division_legs(
        charted_outcomes,
        (await _chart_async_stage(lambda: out_legs_by_market([market]))).get(market.id),
    )
    if is_grammy_song_of_the_year(market) and getattr(market, "status", None) == "open":
        drawable_outcomes = [
            outcome for outcome in drawable_outcomes
            if is_grammy_song_contender(outcome.name, market.source)
        ]

    # Get outcome IDs to chart
    if selected_outcome_ids is not None:
        outcome_ids = [o.id for o in drawable_outcomes if o.id in selected_outcome_ids]
    elif outcome_id:
        outcome_ids = [outcome_id]
    else:
        outcome_ids = _select_charted_outcome_ids(
            drawable_outcomes, _chartable_ids, top_n, champion
        )

    charted_ids = set(outcome_ids)
    snapshots = [
        r
        for r in _supported_field
        if r.outcome_id in charted_ids
        and (_single_outcome_target_ts is None or r.captured_at in _single_outcome_target_ts)
    ]

    # #7351 — same seam, same rules, as `get_probability_timeline` above: the
    # identity-bound venue history for this market's own contracts, read from
    # cache, support-filtered, and never displacing a capture. `[]` when cold.
    _so_t_va0 = perf_counter() if _so_timings is not None else 0.0
    venue = await _chart_async_stage(
        lambda: _load_generic_venue_history(
            market, charted_outcomes, _history_field_ids, db
        )
    )
    # #8000 — VALIDATE ON THE WHOLE FIELD, THEN SELECT WHAT IS DRAWN. The scale
    # contract below asks whether every leg of the BOARD was observed at a venue
    # instant (`_venue_field_columns` is handed `charted_outcomes`, the deduped
    # field, because the squeeze divides by the field's sum). This read used to
    # narrow to the ten selected ids FIRST — `in_window(..., outcome_ids)` — so
    # the validator never saw the two legs the chart does not draw, and a bank
    # holding all twelve legs of a 12-leg exclusive field at one shared instant
    # was whole at `top_n=12` and refused at the default `top_n=10`, the same
    # bytes at the same instants. Codex constructed the counterexample on
    # cdba3e9f; `test_supported_history_survives_display_selection_8000` runs it
    # through this handler.
    #
    # So the venue rows are read for EVERY leg of the field, each leg
    # claim-filtered against its OWN captures (`_supported_field` holds the
    # whole field's supported captures; a capture still stands, and a drawn
    # leg's rows are exactly what they were). The drawn subset is taken out of
    # the SAME rows afterwards and is the only thing served. Nothing is
    # loosened: a hole in an undrawn leg still refuses the series whole, and
    # an undrawn leg that moves the field off the raw scale still refuses it.
    #
    # THE DRAWN SUBSET IS TAKEN ONCE, AT `venue_by_outcome` BELOW, AND NOWHERE
    # ELSE. An earlier cut of this change also kept a `venue_rows` list here (the
    # charted rows, narrowed off `field_venue_rows`) to mirror the old shape, but
    # after the grouping below moved to `field_venue_by_outcome` nothing read it
    # — ruff F841 — and a second, separately-maintained expression of "which rows
    # are drawn" is exactly the drift this bug was: two populations that must
    # agree, kept in two places. One selection, one place.
    _field_outcome_ids = [o.id for o in charted_outcomes]
    # `range=full`: the venue's own history is read from the lifetime floor, so a
    # venue point older than our first capture still draws; under a thinned live
    # read, one a skipped capture of its own outcome actually claims yields to
    # it (rule 4), and one in a gap no capture reached stands.
    field_venue_rows = venue.in_window(
        ARCHIVE_LIFETIME_FLOOR if full_range else cutoff,
        _supported_field, _field_outcome_ids,
    )
    field_venue_rows = _without_unproved_thin_venue_quotes(field_venue_rows, thin_windows)
    _hist_thin = len(snapshots) < _EXTEND_TIERS[0][0] or bool(thin_windows)
    _hist_coarse = captures_are_coarse(
        _capture_lines(snapshots), window_hours=actual_hours
    )
    _leg_absent = _leg_absent_beside_dense_sibling(venue, market, snapshots)
    if _leg_absent:
        venue.thin_basis = _LEG_ABSENT_BASIS
    _moved = _headline_moved_past_history(venue, market, _supported_field)
    if _moved:
        venue.thin_basis = (
            f"{venue.thin_basis} or {_HEADLINE_MOVED_BASIS}"
            if venue.thin_basis else _HEADLINE_MOVED_BASIS
        )
    _hole = _has_internal_hole(venue, market, _supported_field)
    if _hole:
        venue.thin_basis = (
            f"{venue.thin_basis} or {_INTERNAL_HOLE_BASIS}"
            if venue.thin_basis else _INTERNAL_HOLE_BASIS
        )
    _hole_only_hist = (
        bool(field_venue_rows)
        and not (_hist_thin or _hist_coarse or (older_live and older_live.rows))
        and not _leg_absent_beside_dense_sibling(venue, market, snapshots, check_attempt=False)
        and not _headline_moved_past_history(venue, market, _supported_field, check_attempt=False)
        and _has_internal_hole(venue, market, _supported_field, check_attempt=False)
    )
    if _hole_only_hist:
        field_venue_rows = filter_rows_to_internal_holes(field_venue_rows, _supported_field)
    # An UNKNOWN venue point (rule 5) is not drawn, but it is a real venue
    # observation, so it still claims the archive interval it sits in.
    field_venue_unknown: list = []
    if older_live is not None:
        field_venue_rows, field_venue_unknown = await older_live.withhold_venue(
            db, field_venue_rows,
            supported=_support_filter(charted_outcomes, _history_field_ids),
        )
        _charted_unknown = [r for r in field_venue_unknown if r.outcome_id in charted_ids]
        if _charted_unknown:
            venue.refusals.append(
                {**ARCHIVE_OVERLAP_REFUSAL, "points": len(_charted_unknown)}
            )
    # #683 — the archive store, read ONCE over the widest window the tiers below
    # may adopt, then cut to the window that is actually served. Kalshi markets
    # only; every other board issues no query.
    archive = await load_archive_history(
        db, market, _field_outcome_ids,
        since=min(cutoff, datetime.now(timezone.utc) - timedelta(hours=_EXTEND_TIERS[-1][1])),
        full_range=full_range,
    )
    if _so_timings is not None:
        _so_venue_archive_ms = round((perf_counter() - _so_t_va0) * 1000)
        if _so_state is not None:
            _so_state["venue_archive_ms"] = _so_venue_archive_ms
    # The live rows an archive interval must yield to: the field's supported
    # captures in the SERVED window (re-pointed if a wider window is adopted).
    _archive_claims = _supported_field
    _archive_window = cutoff
    # #7936 second half — the count the TIERS below are allowed to read, which is
    # not the same number as the rows served. See
    # `_venue_points_countable_as_density`: a series this reader will refuse whole
    # is density nobody draws, and counting it held the gate shut over the exact
    # empty chart #7936's first half was built to fill.
    # #11157: a pair bank this reader refuses below is no density either.
    venue_density = 0 if venue.pair_refusal else _venue_points_countable_as_density(
        market, charted_outcomes, field_venue_rows, charted_ids,
        # #7954's flag, the same one the reader's refusal is asked with below.
        field_complete=_field_complete,
    )
    await _chart_async_stage(
        lambda: _consider_generic_history_fill(
            venue, market, charted_outcomes,
            chart_is_thin=_hist_thin,
            chart_is_coarse=_hist_coarse or _leg_absent or _moved,
            headline_moved=_moved or bool(thin_windows - marked_trade_outcome_ids(market)),
            hole_only=_hole and not (_hist_thin or _hist_coarse or _leg_absent or _moved),
        )
    )

    # Auto-extend if sparse
    for threshold, extended_hours in _EXTEND_TIERS:
        # #7351: an ADMITTED venue observation counts toward "is this sparse" —
        # #7936 makes the count keep that word, so a refused series counts zero.
        if (
            not full_range
            and not thin_windows
            and (len(snapshots) + venue_density) < threshold
            and extended_hours > actual_hours
        ):
            extended_cutoff = datetime.now(timezone.utc) - timedelta(hours=extended_hours)
            ext_target_ts: set[datetime] | None = None
            _ext_from_cache = False
            if (
                outcome_id is not None
                and extended_hours > 168
                and not full_range
                and _session_is_postgres(db)
            ):
                _so_ext_cache = await _read_cached_single_outcome_history(
                    db,
                    market=market,
                    target_outcome_id=outcome_id,
                    all_outcome_ids=_all_field_outcome_ids,
                    cutoff=extended_cutoff,
                    hours=extended_hours,
                    omit_over_sum_cap=_board_uses_scaled,
                )
                if _so_ext_cache.hit:
                    _ext_from_cache = True
                    extended_field = _so_ext_cache.field_rows
                    ext_target_ts = _so_ext_cache.target_ts
                else:
                    _so_ext_timings = {}
                    if _so_state is not None:
                        _so_state["ext_timings"] = _so_ext_timings
                    extended_field, ext_target_ts = await _fetch_single_outcome_window_snapshots(
                        db,
                        target_outcome_id=outcome_id,
                        all_outcome_ids=_all_field_outcome_ids,
                        cutoff=extended_cutoff,
                        hours=extended_hours,
                        mutually_exclusive=getattr(market, "mutually_exclusive", True),
                        timings=_so_ext_timings,
                        omit_over_sum_cap=_board_uses_scaled,
                    )
            else:
                if _session_is_postgres(db):
                    _ext_hist_cache = await _read_cached_market_rows(
                        db,
                        market=market,
                        all_outcome_ids=_all_field_outcome_ids,
                        cutoff=extended_cutoff,
                        hours=extended_hours,
                        full_range=False,
                        enqueue_on_miss=False,
                    )
                    if _ext_hist_cache.hit:
                        _ext_from_cache = True
                        extended_field = _ext_hist_cache.rows
                if not _ext_from_cache:
                    if _session_is_postgres(db):
                        extended_field = await _chart_db_stage(
                            db,
                            lambda: _fetch_window_snapshot_points(
                                db, _all_field_outcome_ids, extended_cutoff, market_id=market.id
                            ),
                        )
                    else:
                        ext_query = select(FuturesOddsSnapshot)
                        if _all_field_outcome_ids:
                            ext_query = ext_query.where(
                                FuturesOddsSnapshot.outcome_id.in_(_all_field_outcome_ids),
                                FuturesOddsSnapshot.captured_at >= extended_cutoff,
                            )
                        else:
                            ext_query = ext_query.join(
                                FuturesOutcome,
                                FuturesOutcome.id == FuturesOddsSnapshot.outcome_id,
                            ).where(
                                FuturesOutcome.market_id == market.id,
                                FuturesOddsSnapshot.captured_at >= extended_cutoff,
                            )
                        ext_result = await _chart_db_stage(db, lambda: db.execute(ext_query))
                        extended_field = sorted(
                            ext_result.scalars().all(),
                            key=lambda r: (
                                r.captured_at,
                                r.id if isinstance(getattr(r, "id", None), int) else 0,
                            ),
                        )
            if ext_target_ts is None:
                if _session_is_postgres(db) and not _ext_from_cache:
                    _ext_hist_straddling = await _chart_db_stage(
                        db,
                        lambda: _fetch_straddling_folded_rows(
                            db, _all_field_outcome_ids, extended_cutoff, extended_field
                        ),
                    )
                    if _ext_hist_straddling:
                        extended_field = list(_ext_hist_straddling) + extended_field
                if extended_field:
                    _ext_aligned = bool(extended_hours > 168)
                    extended_field = _expand_folded_snapshot_rows(
                        extended_field,
                        cutoff=extended_cutoff,
                        upper_bound=datetime.now(timezone.utc),
                        step_floor_seconds=3600 if _ext_aligned else None,
                        max_points_per_run=min(max(360, int(extended_hours) // 2), 2160),
                        align_interior_to_grid=_ext_aligned,
                        deadline=_CURRENT_CHART_DEADLINE.get(),
                    )
                    _enforce_chart_budget()
            # #7936 — SUPPORT-FILTER THE WHOLE EXTENDED FIELD, THEN SELECT, because
            # the selection is about to be re-derived and it needs to see every leg
            # this window can honestly draw, not just the ones the narrow window
            # happened to pick. Same list either way: `_drop_unsupported_snapshot_points`
            # decides per POINT off that point's own row and the grades dict it is
            # handed (`charted_outcomes`, unchanged here), never off the rows beside
            # it — the identity #4992 already relies on where `_supported_field` is
            # taken over the whole field and subsetted afterwards.
            extended_field, extended_thin_windows = _project_thin_history_reads(
                market, extended_field
            )
            extended_supported = _drop_unsupported_snapshot_points(
                extended_field,
                charted_outcomes,
                _history_field_ids,
            )
            # THE SELECTION IS RE-DERIVED ON THE WINDOW WE ACTUALLY READ. Filtering
            # the wider read through `charted_ids` asks "did the legs chosen from a
            # window too sparse to choose from get any richer" — a question whose
            # answer is no by construction on exactly the markets this tier exists
            # to rescue. An EXPLICIT `outcome_id` is a caller pinning one line and
            # is never re-selected; the tiers must not hand that caller a leg it
            # did not ask for.
            if outcome_id:
                ext_outcome_ids = outcome_ids
            else:
                ext_outcome_ids = _select_charted_outcome_ids(
                    drawable_outcomes,
                    {r.outcome_id for r in extended_supported},
                    top_n,
                    champion,
                )
            ext_charted_ids = set(ext_outcome_ids)
            extended_snapshots = [
                r
                for r in extended_supported
                if r.outcome_id in ext_charted_ids
                and (ext_target_ts is None or r.captured_at in ext_target_ts)
            ]
            # #8000 — the field's whole population for the verdict, exactly as
            # the first read does. The drawn subset is not taken here either: the
            # grouping below re-selects from whichever `field_venue_rows` wins
            # this comparison, so taking it now would be the same duplicated
            # selection removed above.
            extended_field_venue_rows = venue.in_window(
                extended_cutoff, extended_supported, _field_outcome_ids
            )
            extended_field_venue_rows = _without_unproved_thin_venue_quotes(
                extended_field_venue_rows, extended_thin_windows
            )
            # THE SAME RULE ON BOTH SIDES OF THE COMPARISON, or the widening is
            # scored against a density the narrow window does not have either.
            # The wider window re-selects, so its refusal verdict is its own.
            extended_venue_density = 0 if venue.pair_refusal else (
                _venue_points_countable_as_density(
                    market, charted_outcomes, extended_field_venue_rows, ext_charted_ids,
                    field_complete=_field_complete,
                )
            )
            if (len(extended_snapshots) + extended_venue_density) > (
                len(snapshots) + venue_density
            ):
                snapshots = extended_snapshots
                field_venue_rows = extended_field_venue_rows
                thin_windows = extended_thin_windows
                venue_density = extended_venue_density
                field_rows = extended_field
                actual_hours = extended_hours
                if _so_state is not None:
                    _so_state["hours"] = actual_hours
                auto_extended = True
                _archive_claims = extended_supported
                _archive_window = extended_cutoff
                # ADOPTED TOGETHER OR NOT AT ALL, so this window's points are
                # never served under the other window's selection. `charted_ids`
                # gates the venue series below and that arm is live — a
                # re-selected leg's venue points vanish without it, which its
                # guard test asserts.
                #
                # `outcome_ids` is adopted for the same reason and is currently
                # UNOBSERVABLE, which is said here rather than left for the next
                # reader to re-derive. Its only remaining use below is the
                # venue-only branch of `_history_order`, which can only name a leg
                # holding no capture at all — and the non-chartable part of the
                # wider selection is always a subset of the narrower one (same
                # `current_probability` order, fewer or equal slots to fill), so
                # the two lists cannot differ there. Checked over 4,000 random
                # fields, zero counterexamples; a mutation that drops this line
                # survives the suite on purpose. It stays because the next
                # consumer of `outcome_ids` must get the window that was served.
                outcome_ids = ext_outcome_ids
                charted_ids = ext_charted_ids
                _single_outcome_target_ts = ext_target_ts

    # Group snapshots by outcome, then aggregate per-bookmaker snapshots
    # at the same timestamp into a single consensus value.
    # This prevents chart jaggedness caused by plotting each bookmaker's
    # slightly different probability as a separate data point.
    # #6479 chart half — the reader-side club-name repair the DETAIL payload has
    # applied since `_format_market_detail`, on the one reader path that never
    # got it. `/history` feeds the Probability Trend legend, so board 40533
    # printed `Los Angeles R` in its legend 800px below a hero reading
    # `Los Angeles Rams`: one club, two spellings, one screen, one of them a club
    # that does not exist. Measured on production before the fix — 8 truncated
    # labels inside the charted top-10 across 5 boards.
    #
    # Display-only, and that is checked rather than assumed. Nothing in this
    # route MATCHES on this dict: the champion lookup in
    # `_apply_settled_winner_freeze` reads `FuturesOutcome.name` off the ORM
    # (so the freeze still fires on the shipped spelling), and the web client
    # keys line selection on `outcome_id`, never on the label. Both display
    # sites read it — the per-outcome entry below and the champion entry the
    # freeze injects — so a settled board's legend and its "Settled — X won."
    # caption cannot drift into two spellings either.
    #
    # Per-row and id-anchored by construction: every rung carries its own Kalshi
    # OUTCOME ticker, so a rung that resolves never depends on a sibling that did
    # not, and an unresolved rung prints exactly what Kalshi sent.
    #
    # #8664 page half: a game container's legs are relabelled here too, with the
    # same map the detail route uses, so the legend and the rows agree.
    leg_sides = await _chart_db_stage(
        db, lambda: _game_container_leg_sides(db, market)
    )
    outcome_names = {
        o.id: (
            _leg_side_label(leg_sides[o.external_id], o.name)
            if o.external_id in leg_sides
            else reader_outcome_name(
                getattr(o, "external_id", None),
                o.name,
                market_threshold_label(market),
                market_name=getattr(market, "name", None),
            )
            or o.name
        )
        for o in charted_outcomes
    }

    # Group: outcome_id -> captured_at -> [probabilities from different bookmakers]
    outcome_time_groups: dict[int, dict[datetime, list[float]]] = defaultdict(
        lambda: defaultdict(list)
    )

    for snapshot in snapshots:
        if snapshot.probability is not None:
            outcome_time_groups[snapshot.outcome_id][snapshot.captured_at].append(
                float(snapshot.probability)
            )

    # #4992 — THE HERO AND THE CHART UNDER IT, ON ONE SCALE. Keyed by BOOK, which
    # `outcome_time_groups` above throws away: `remove_vig_nway` normalizes a
    # book's column on that book's own outcome set, so a structure that has
    # already averaged across books can never be de-vigged afterwards. Built
    # from `field_rows` (the whole field) rather than `snapshots` (the ten
    # charted lines) for the reason given where they are partitioned.
    raw_by_time: dict[datetime, dict[str, dict[int, float]]] = {}
    raw_kalshi_no_bid_by_time: dict[datetime, dict[str, dict[int, bool]]] = {}
    # #8296 — every instant each leg wrote a row, refused or not: the endpoint
    # arm below may not stand a carried price in for a row #5898 refused.
    observed_at: dict[int, set] = {}
    resolved_ids = {
        o.id
        for o in charted_outcomes
        if row_carries_a_verdict(getattr(o, "resolution_source", None))
    }
    _kalshi_no_bid_exempt_ids = {
        o.id
        for o in (market.outcomes or ())
        if row_carries_a_verdict(getattr(o, "resolution_source", None))
        or getattr(o, "is_winner", None) is True
    }
    _market_is_open = getattr(market, "status", None) in {"open", "active"}
    _pt_cls = FoldedSnapshotPoint
    for row in field_rows:
        is_pt = type(row) is _pt_cls
        prob = row.probability
        if prob is not None:
            cap_at = row.captured_at
            bk = row.bookmaker
            oid = row.outcome_id
            books = raw_by_time.get(cap_at)
            if books is None:
                raw_by_time[cap_at] = {bk: {oid: prob if is_pt else float(prob)}}
            else:
                col = books.get(bk)
                if col is None:
                    books[bk] = {oid: prob if is_pt else float(prob)}
                else:
                    col[oid] = prob if is_pt else float(prob)
            if (
                _market_is_open
                and bk == "kalshi"
                and oid not in _kalshi_no_bid_exempt_ids
            ):
                _row_bid = row.yes_bid if is_pt else getattr(row, "yes_bid", None)
                if _row_bid is not None:
                    kb_books = raw_kalshi_no_bid_by_time.get(cap_at)
                    is_zero_bid = (_row_bid == 0.0) if is_pt else (float(_row_bid) == 0.0)
                    if kb_books is None:
                        raw_kalshi_no_bid_by_time[cap_at] = {bk: {oid: is_zero_bid}}
                    else:
                        kb_col = kb_books.get(bk)
                        if kb_col is None:
                            kb_books[bk] = {oid: is_zero_bid}
                        else:
                            kb_col[oid] = is_zero_bid
            obs = observed_at.get(oid)
            if obs is None:
                observed_at[oid] = {cap_at}
            else:
                obs.add(cap_at)

    # #7935: read the grades ONCE for the whole board rather than per line — 74
    # outcomes on this market, and the mutex-contradiction check inside it is a
    # property of the MARKET, so asking per outcome would answer it 74 times.
    # Read HERE, above the squeeze, because #8296's carry needs the graded set.
    _settled_grades = _settled_graded_values(market)
    # #698 — the #7935 drop ERASES recorded points on the strength of a grade, so
    # it may only use a grade the detail page states. A resolved Polymarket row
    # the detail contract calls "Result unknown" (62134744: 0.5 / false /
    # clob_authoritative) would otherwise read its sourced `false` as 0.0 and,
    # on a line that touched 0 three times, prune every nonzero observation
    # between the touches (Root's witness: [.4,0,.3,0,.6,0,.5,0,.465] served as
    # [.4,0,0,0,0]). Such a line is drawn as recorded, like any ungraded line.
    # `_never_carried` keeps the full set on purpose: not carrying a resolved
    # leg only declines to INVENT presence between its own rows, it never
    # removes one, so withholding the result is no reason to start carrying.
    _republication_grades = {
        _o.id: _settled_grades[_o.id]
        for _o in market.outcomes
        if _o.id in _settled_grades and not _detail_withholds_result(market, _o)
    }

    # #8296 — THE COLUMN IS THE FIELD, NOT THE LEGS THAT MOVED. Snapshots are
    # de-duplicated at write time, so an instant's rows are the legs whose price
    # changed; squeezing that partial column divided the chart by a different
    # number from the hero above it (KBO 59698965: 7 of 10 legs, sum 0.89, printed
    # raw under a hero squeezed by 1.268). Graded legs are not carried — see the
    # helper for why neither their last price nor their grade may be.
    # #9765 — A CLEARED PRICE IS NOT AN UNCHANGED ONE. A leg the writer has since
    # nulled (DataGolf dropped 63 golfers off the Dunhill Links board) wrote no row
    # when it went away, so the carry kept it alive and the chart divided by 1.587
    # under a hero dividing by 1.000. It is carried up to the instant it was
    # cleared and no further; with no stamp to bound it, not at all.
    _cleared_until: dict[int, datetime] = {}
    _never_carried = set(_settled_grades)
    for _o in market.outcomes:
        if _o.current_probability is not None or _o.id in _never_carried:
            continue
        _stamp = getattr(_o, "price_changed_at", None)
        if _stamp is None:
            _never_carried.add(_o.id)
        else:
            _cleared_until[_o.id] = _stamp
    if len(_archive_claims) == len(field_rows):
        incomplete_history_times: set[datetime] = set()
    else:
        supported_obj_ids = {id(r) for r in _archive_claims}
        dropped_rows = [r for r in field_rows if id(r) not in supported_obj_ids]
        dropped_ts = {r.captured_at for r in dropped_rows}
        supported_keys_at_dropped = {
            (r.outcome_id, r.bookmaker, r.captured_at)
            for r in _archive_claims
            if r.captured_at in dropped_ts
        }
        incomplete_history_times = set()
        for r in dropped_rows:
            if (r.outcome_id, r.bookmaker, r.captured_at) in supported_keys_at_dropped:
                continue
            if (
                _market_is_open
                and r.bookmaker == "kalshi"
                and r.outcome_id not in _kalshi_no_bid_exempt_ids
            ):
                _rbid = r.yes_bid if type(r) is _pt_cls else getattr(r, "yes_bid", None)
                if _rbid is not None and (
                    _rbid == 0.0 if type(r) is _pt_cls else float(_rbid) == 0.0
                ):
                    continue
            incomplete_history_times.add(r.captured_at)
    _so_carry_ms = 0
    _so_devig_ms = 0
    _chart_deadline = _CURRENT_CHART_DEADLINE.get()
    _so_t_carry0 = perf_counter() if _so_timings is not None else 0.0
    _carried_quotes = carry_forward_quotes(
        raw_by_time,
        do_not_carry=_never_carried,
        carry_until=_cleared_until,
        deadline=_chart_deadline,
    )
    _enforce_chart_budget()
    if _so_timings is not None:
        _so_t_devig0 = perf_counter()
        _so_carry_ms = round((_so_t_devig0 - _so_t_carry0) * 1000)
        if _so_state is not None:
            _so_state["carry_ms"] = _so_carry_ms
    else:
        _so_t_devig0 = 0.0
    devigged = devigged_consensus_by_time(
        _carried_quotes,
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        field_complete=_field_complete,
        incomplete_times=incomplete_history_times,
        graded_outcome_ids=_settled_grades,
        outcome_names={o.id: o.name for o in charted_outcomes},
        question=market.name,
        kalshi_no_bid_by_time=(
            carry_forward_quotes(
                raw_kalshi_no_bid_by_time,
                do_not_carry=_never_carried,
                carry_until=_cleared_until,
                deadline=_chart_deadline,
            )
            if raw_kalshi_no_bid_by_time
            else None
        ),
        no_bid_outcome_ids=_no_bid_ids,
        omit_over_sum_cap=_board_uses_scaled,
        incomplete_board_divisor=_incomplete_board_divisor,
        deadline=_chart_deadline,
    )
    _enforce_chart_budget()
    if _so_timings is not None:
        _so_t_build0 = perf_counter()
        _so_devig_ms = round((_so_t_build0 - _so_t_devig0) * 1000)
        if _so_state is not None:
            _so_state["t_build0"] = _so_t_build0
            _so_state["devig_ms"] = _so_devig_ms
    else:
        _so_t_build0 = 0.0

    # Counted as the series is BUILT, not off `outcome_time_groups` above, and
    # #4992 is why it moved. This number is the only input to the `sparse` flag
    # the chart's own empty-state reads, and the skip below can now drop a
    # timestamp the grouping still holds — so counting the raw grouping would
    # promise points that are never drawn, and a market whose every timestamp
    # was refused would render a blank chart while reporting itself dense
    # (gotcha #53: an absence and a fact must not share a shape).
    total_data_points = 0

    # #11995: complete validated venue fields use the shared display rule at
    # their own instants. An incomplete field still has no denominator. Ask
    # about the FULL field before selecting the chart's drawn subset (#8000).
    field_venue_by_outcome: dict[int, list] = defaultdict(list)
    for row in sorted(field_venue_rows, key=lambda r: r.captured_at):
        if row.probability is not None:
            field_venue_by_outcome[row.outcome_id].append(row)
    venue_by_outcome: dict[int, list] = defaultdict(list)
    for oid, rows in field_venue_by_outcome.items():
        if oid in charted_ids:
            venue_by_outcome[oid] = rows
    venue_scale_refusal: Optional[str] = None
    if field_venue_by_outcome:
        # #11157 — an identity-admitted pair whose annotations did not verify is
        # refused HERE, on this reader only (lane1's R1).
        venue_scale_refusal = venue.pair_refusal or _venue_scale_refusal(
            market, charted_outcomes, field_venue_by_outcome, outcome_time_groups, devigged,
            # #7954: the SAME flag the line above was printed with, never a
            # re-derivation — a second predicate here would be free to answer
            # differently from the arithmetic this has to agree with, which is
            # the defect #7747 closed one rule up.
            field_complete=_field_complete,
            incomplete_board_divisor=_incomplete_board_divisor,
        )
        if venue_scale_refusal:
            venue_by_outcome = defaultdict(list)
        else:
            # #11157 — an identity-admitted pair is served cell by cell: the
            # halves the verdict above admitted, each at its own instant; a half
            # with no partner in its cell is withheld and counted.
            venue.pair_admission = _venue_pair_admission(
                market, charted_outcomes, field_venue_by_outcome,
                field_complete=_field_complete,
            )
            if venue.pair_admission is not None:
                _admitted = venue.pair_admission.admitted
                venue_by_outcome = defaultdict(list, {
                    oid: [r for r in rows if (oid, r.captured_at) in _admitted]
                    for oid, rows in venue_by_outcome.items()
                })
    venue_rows_served: list = []
    venue_display_values = _venue_display_probabilities(
        market, charted_outcomes, field_venue_by_outcome,
        field_complete=_field_complete, pair=venue.pair_admission,
        incomplete_board_divisor=_incomplete_board_divisor,
    ) if not venue_scale_refusal else {}

    # Archive intervals follow the same full-field rule; live evidence still
    # wins actual overlap only. Preserve interval provenance and its own close.
    _field_claims = list(_archive_claims) + list(field_venue_rows) + field_venue_unknown
    _field_unknown: list = []
    if older_live is not None:
        _field_claims, _field_unknown = await older_live.archive_claims(
            db, archive, _field_claims, _field_outcome_ids,
            supported=_support_filter(charted_outcomes, _history_field_ids),
        )
    field_archive_by_outcome = archive.served(
        ARCHIVE_LIFETIME_FLOOR if full_range else _archive_window,
        claims=_field_claims,
        outcome_ids=[oid for oid in _field_outcome_ids if oid not in thin_windows],
        unresolved=_field_unknown,
    )
    archive_by_outcome: dict[int, list] = {
        oid: rows for oid, rows in field_archive_by_outcome.items() if oid in charted_ids
    }
    archive_scale_refusal: Optional[str] = None
    if field_archive_by_outcome:
        archive_scale_refusal = _venue_scale_refusal(
            market, charted_outcomes, field_archive_by_outcome, outcome_time_groups,
            devigged, field_complete=_field_complete,
            incomplete_board_divisor=_incomplete_board_divisor,
        )
        if archive_scale_refusal:
            archive_by_outcome = {}
    archive_rows_served: list = []
    archive_display_values = _venue_display_probabilities(
        market, charted_outcomes, field_archive_by_outcome,
        field_complete=_field_complete,
        incomplete_board_divisor=_incomplete_board_divisor,
    ) if not archive_scale_refusal else {}

    # Build aggregated history: one data point per timestamp per outcome
    outcome_history = {}
    # Captured outcomes first and in their existing order, so a response with no
    # venue history is byte-for-byte what it was; an outcome our polls never
    # reached inside the window follows.
    _history_order = list(outcome_time_groups.keys()) + [
        oid for oid in outcome_ids
        if oid in venue_by_outcome and oid not in outcome_time_groups
    ]
    # #683: a leg the archive alone speaks for (no capture, no venue point) is
    # drawn too — the zero-snapshot outcome this arm exists for.
    _history_order += [
        oid for oid in outcome_ids
        if oid in archive_by_outcome and oid not in _history_order
    ]
    iso_cache: dict[datetime, str] = {}
    for oid in _history_order:
        time_groups = outcome_time_groups.get(oid) or {}
        history = []
        for captured_at in sorted(time_groups.keys()):
            # #4992: a timestamp whose books all refused normalization is
            # SKIPPED, never drawn raw. A gap in a line is honest; a raw point
            # sitting between de-vigged ones is the defect itself, and it would
            # be invisible — it renders as movement (gotcha #53).
            point = devigged.get(captured_at)
            if point is None or oid not in point:
                continue
            avg_prob = point[oid]
            ts_iso = iso_cache.get(captured_at)
            if ts_iso is None:
                ts_iso = captured_at.isoformat()
                iso_cache[captured_at] = ts_iso
            history.append({
                "timestamp": ts_iso,
                "probability": avg_prob,
                # WITHHELD, NOT RECONVERTED (#5835's rule, two screens up in
                # this file). A de-vigged, squeezed probability is not a price
                # any book quoted, so running it back through
                # `probability_to_american` would print exactly the thing #6757
                # just stopped this surface doing. Nothing renders this field
                # off /history — the chart reads `probability`, and the
                # progression table reads the DETAIL payload's odds.
                "american_odds": None,
                "bookmaker": "consensus",
            })
        # #8296 — THE LINE REACHES THE HERO'S COLUMN TOO. The carry above completed
        # the column, but this loop draws a line only at its own rows, so a leg
        # that did not move at the last instant stopped short of it (KBO: Samsung
        # ended at 0.160 under a hero of 0.126). One carried point closes it.
        # Not on a line serving venue points: those admit only where the printed
        # scale is the raw one, so the carried value restates the last capture and
        # would sit stale beside the venue's fresher sample. And not on a RESOLVED
        # leg of any source (`did_not_play`, `all_losers`, ...): how such a leg
        # ends is the settled rules' call, and a squeezed carry printed a void
        # leg at 0.333 beside a detail row reading 0.49 (#6757's control).
        if (
            not venue_by_outcome.get(oid)
            and not archive_by_outcome.get(oid)
            and oid not in resolved_ids
        ):
            _closing = carried_endpoint(
                oid, devigged, own=time_groups.keys(),
                observed=observed_at.get(oid, ()),
                drawn_last=history[-1]["probability"] if history else None,
                ordered=True,
            )
            if _closing is not None:
                _close_ts = _closing[0]
                _close_iso = iso_cache.get(_close_ts)
                if _close_iso is None:
                    _close_iso = _close_ts.isoformat()
                    iso_cache[_close_ts] = _close_iso
                history.append({
                    "timestamp": _close_iso,
                    "probability": _closing[1],
                    "american_odds": None,
                    "bookmaker": "consensus",
                })
        # #7351: the venue's own observations at the instants no capture claims.
        # Original timestamp and provenance, plus the raw quote whenever full-field
        # normalization changes its value; an old sample never becomes a fresh poll.
        for row in venue_by_outcome.get(oid, ()):
            venue_point = {
                "timestamp": row.captured_at.isoformat(),
                "probability": venue_display_values.get(
                    (oid, row.captured_at), round(float(row.probability), 6)
                ),
                "american_odds": None,
                "bookmaker": row.bookmaker,
                "provenance": "venue_history",
            }
            if abs(venue_point["probability"] - float(row.probability)) > 1e-8:
                venue_point["raw_probability"] = float(row.probability)
            # #11157: a half admitted beside a partner sampled at another second
            # carries the pair's knowledge time AS ITS OWN FIELD; `timestamp`
            # stays the quote's own instant.
            _known = (
                venue.pair_admission.admitted.get((oid, row.captured_at))
                if venue.pair_admission is not None
                else None
            )
            if _known is not None:
                venue_point["pair_known_at"] = _known.isoformat()
            history.append(venue_point)
            venue_rows_served.append(row)
        # #683: the archive's intervals, each drawn at its close with its
        # interval and provenance — never as a polling instant.
        for row in archive_by_outcome.get(oid, ()):
            point = archive_history_point(row)
            value = archive_display_values.get((oid, row.captured_at))
            if value is not None and abs(value - float(row.probability)) > 1e-8:
                point["raw_probability"] = float(row.probability)
                point["probability"] = value
            history.append(point)
            archive_rows_served.append(row)
        if venue_by_outcome.get(oid) or archive_by_outcome.get(oid):
            history.sort(key=lambda pt: _parse_stamp(pt["timestamp"]))
        # #7935 — the stale echo, dropped before anything downstream reads the
        # line. Placed HERE, not after the loop with the freeze arms, for two
        # reasons the ordering has to get right: `_detect_elimination` below
        # infers its flag from the TAIL, so on a saw-toothing board it reported
        # `eliminated: false` for all 74 golfers at BMW PGA — 64 of whom had
        # missed the cut — and the chart drew every one of them as a live
        # full-weight line instead of the eliminated grey it has a colour for.
        # And `total_data_points` must count what is DRAWN (the reason it is
        # accumulated here at all, per #4992's note above), so a dropped point
        # may not be promised to the sparse flag.
        _graded_value = _republication_grades.get(oid)
        if _graded_value is not None:
            history = _drop_post_decision_republication(history, _graded_value)
        elim = _detect_elimination(history)
        total_data_points += len(history)
        outcome_history[oid] = {
            "outcome_id": oid,
            "name": outcome_names.get(oid, "Unknown"),
            "history": history,
            "eliminated": elim["eliminated"],
            "eliminated_at": elim["eliminated_at"],
        }
    if _so_state is not None:
        _so_state["points"] = total_data_points

    # Round boundaries: prefer DataGolf round_history, fall back to
    # inferring rounds from simultaneous elimination patterns
    explicit_boundaries = _derive_round_boundaries(market.market_metadata)
    round_boundaries = _detect_round_boundaries_from_eliminations(
        outcome_history, explicit_boundaries
    )

    # Settled-means-settled evolution freeze (#1177, Queue #230): resolve the
    # graded champion's line to 1.0 at settlement time. Runs AFTER round-boundary
    # detection (which reads real eliminations) so the injected terminal point
    # never perturbs boundary inference. Source-independent: fires on the
    # ``is_winner`` grade even while the winner market is stuck ``status='open'``.
    #
    # #7927 — BOTH ARMS, AND THE STAMP IS READ BEFORE EITHER OF THEM RUNS. The
    # #6360 ladder's second witness is the chart's last real point, so an arm
    # that read it after the other had appended would take a synthesized point
    # as its evidence. Reading once here also means a settled board's winners
    # and losers resolve at the same instant, not a second apart.
    # #10955 Step 1 — the witness that answered is read in the same call and
    # served on each settlement point as `settlement_basis`.
    _settle_ts, _settle_basis = _settled_chart_stamp_basis(market, outcome_history)
    _apply_settled_winner_freeze(
        market, outcome_history, outcome_names, outcome_id, champion,
        settle_ts=_settle_ts, settle_basis=_settle_basis,
    )
    # And the mirror: a leg the grader says LOST ends at 0.0, not at the last
    # price the field happened to be trading it at (two golfers who missed the
    # BMW PGA cut had their lines end at 84%).
    _apply_settled_loser_freeze(
        market, outcome_history, _settle_ts, outcome_id_filter=outcome_id,
        settle_basis=_settle_basis,
    )

    # #11929 27-B: a stretch a live connection observed draws flat at 15-minute
    # steps (`app/utils/observed_span_steps`; off unless SERVE_OBSERVED_SPANS).
    # LAST, after the settled freezes (#7927: their witness is the last REAL
    # point), and after coverage is measured: a step is drawn, never counted as
    # a capture or a data point. Its tail stops at the settlement stamp, and a
    # settled leg with no stamp gets no tail.
    _history_coverage = _measure_history_coverage(outcome_history)
    _steps_now = datetime.now(timezone.utc)
    _market_settled_at = getattr(market, "settled_at", None)

    def _step_until(oid: int):
        if _settle_ts is not None:
            return min(_settle_ts, _steps_now)
        if _market_settled_at is not None:
            return _market_settled_at
        if oid in resolved_ids or (market.status or "").lower() == "resolved":
            return None
        return _steps_now

    await add_history_steps(
        db,
        {oid: entry for oid, entry in outcome_history.items() if oid not in thin_windows}
        if thin_windows else outcome_history,
        now=_steps_now,
        until_for=_step_until,
    )
    _enforce_chart_budget()

    response: dict = {
        "market_id": market_id,
        "market_name": market.name,
        "hours": requested_hours,
        "actual_hours": actual_hours,
        "outcomes": list(outcome_history.values()),
        "round_boundaries": round_boundaries,
        "leaderboard": (market.market_metadata or {}).get("leaderboard"),
        "total_data_points": total_data_points,
        # #7077 live half: what the points COVER, beside what we SEARCHED.
        # `actual_hours` above stays exactly as it was — it is the search window
        # and `auto_extended`'s caption is correct about it. These four are the
        # separate, measured claim, so no existing reader's meaning moves.
        **_history_coverage,
    }

    # Signal to the frontend when data is sparse so it can show appropriate UI
    if auto_extended:
        response["auto_extended"] = True
    if total_data_points < 10:
        response["sparse"] = True
    # #7351 — additive, and only on a market whose venue publishes history.
    if venue.applicable:
        response["venue_history"] = venue.describe(
            venue_rows_served, scale_refused=venue_scale_refusal
        )
        # #7807 acceptance — write down a durable-tier serve at the instant it
        # happens. It cannot be sampled for afterwards: the fallback rehydrates
        # Redis, so the next read says `cache` and the payload is identical
        # either way. Fires ONLY when the durable tier answered, reads every
        # field off the block above, and can neither raise nor change what is
        # returned (see `app/utils/durable_venue_receipt`).
        # `market.id`, not `market_id` — see the same call in
        # `get_probability_timeline`: the loaded row's column, so a route
        # parameter never reaches a log sink.
        log_durable_venue_serve(
            response["venue_history"],
            market_id=market.id,
            surface="futures_history",
        )
    # #683 — additive, and only when the archive store answered for this board.
    if archive.state not in ("not_applicable", "absent"):
        response["archive_history"] = archive.describe(
            archive_rows_served, scale_refused=archive_scale_refusal
        )
    # #683 — additive, and only when the reader asked for the whole history.
    if full_range:
        response["history_range"] = archive.range_block(
            _archive_window, archive_rows_served, charted_ids,
            live_basis=_live_basis or ARCHIVE_BASIS_HOURS,
            venue_first=min((r.captured_at for r in venue_rows_served), default=None),
            live_thinned=bool(older_live and older_live.thinned),
            venue_unresolved=field_venue_unknown,
        )

    return response


def _format_market_summary(
    market: FuturesMarket,
    source_count_map: dict | None = None,
    *,
    withheld: set[int] | None = None,
) -> dict:
    """Format the list's top outcomes using their screened prices."""
    if withheld is None:
        withheld = set()
    dated_trades = futures_price_screen.dated_trade_points(withheld)
    market = futures_price_screen.project_dated_trade_market(market, withheld)

    # Filter out placeholder outcomes before sorting/display
    real_outcomes = [
        o for o in market.outcomes
        if not _GARBAGE_OUTCOME_RE.match(o.name or "")
    ]

    outcome_dicts = [
        {
            "id": o.id,
            "name": (
                reader_outcome_name(
                    getattr(o, "external_id", None),
                    o.name,
                    market_threshold_label(market),
                    market_name=getattr(market, "name", None),
                )
                or o.name
            ),
            "probability": float(o.current_probability) if o.current_probability is not None else None,
            "american_odds": o.current_american_odds,
            "rank": o.rank,
            # #10248 D5 — `reader_change_24h`.
            "movement": (
                float(chg)
                if (chg := reader_change_24h(
                    market, o.id, o.current_probability, o.probability_change_24h
                ))
                else None
            ),
        }
        for o in real_outcomes
    ]
    lone_quote = _lone_market_page_quote(market, real_outcomes, withheld)
    if lone_quote is not None:
        withheld = withheld | {lone_quote}
    for row in outcome_dicts:
        if row["id"] in withheld:
            for field in WITHHELD_PRICE_FIELDS:
                if field in row:
                    row[field] = None
        elif row["id"] in dated_trades:
            row["american_odds"] = None
            row["movement"] = None
    outcome_dicts.sort(
        key=lambda row: (row["probability"] is not None, row["probability"] or 0),
        reverse=True,
    )
    from app.utils.futures_liveness import served_market_status

    status = served_market_status(market)  # #8022
    if status == "open":
        from app.utils.outcome_display import drop_incoherent_ladder_outcomes

        outcome_dicts = drop_incoherent_ladder_outcomes(
            outcome_dicts,
            lambda o: o.get("name"),
            lambda o: o.get("probability"),
            getattr(market, "name", "") or "",
        )
    top_outcomes = outcome_dicts[:5]
    from app.utils.futures_source_mark import mark_futures_card_rows

    mark_futures_card_rows(market, top_outcomes)

    # Cross-source info from canonical key
    source_info = None
    if source_count_map and market.canonical_market_key:
        source_info = source_count_map.get(market.canonical_market_key)

    result = {
        "id": market.id,
        "name": futures_reader_name(market),  # #13872: the title its page shows
        "sport": resolved_futures_sport_key(market),
        # #6444 — see `_format_market_detail`; the summary serves the same field
        # to the same readers and must not disagree with the detail beside it.
        "sport_name": (
            sport_display_name(market.sport.key, market.sport.name)
            if market.sport
            else None
        ),
        "category": correct_rate_decision_category(market.name, market.category),
        "llm_sport_category": correct_rate_decision_category(
            market.name, market.llm_sport_category
        ),
        "status": status,
        "source": market.source,
        "resolution_date": market.resolution_date.isoformat() if market.resolution_date else None,
        "top_outcomes": top_outcomes,
        "outcome_count": len(real_outcomes),
        "category_tags": market.category_tags or [],
        "updated_at": market.updated_at.isoformat() if market.updated_at else None,
    }

    # Add source count if multiple sources track this market
    if source_info and source_info["count"] > 1:
        result["source_count"] = source_info["count"]
        result["sources"] = source_info["sources"]
    else:
        result["source_count"] = 1

    return result


_GARBAGE_OUTCOME_RE = re.compile(r"^player\s+[A-Z]{1,3}$", re.I)

SOURCE_DISAGREEMENT_THRESHOLD_PP = 5
SOURCE_STALENESS_DAYS = 7

#: TTL for the cached provenance half of `GET /api/futures/{market_id}`.
#:
#: The data underneath is written by `poll-futures-every-4h` and
#: `refresh-stale-futures-prices-hourly`, so it moves on a 1-4 HOUR cadence and
#: 300 s is 12-48x faster than the thing it caches. This is deliberately NOT the
#: "TTL must outlive the refill cadence" number from #901 — that rule is about a
#: WARMED key going cold in the gap between warms, and nothing warms this one.
#: There is no warmer and no new beat entry: this is a pure on-demand cache, so
#: the only thing the TTL buys is a staleness budget, and a short one is safer.
MARKET_SOURCES_TTL_S = 300


def market_sources_cache_key(market_id: int) -> str:
    """Redis key for one market's cached bookmaker/source-breakdown pair."""
    return f"bainluck:futures:detail-sources:{market_id}"


def _restore_source_breakdown(rows: list[dict]) -> list[dict]:
    """Undo the one lossy step in the JSON round-trip: ``outcomes`` dict keys.

    🔴 #1587's LESSON, IN THE ONE PLACE IT APPLIES HERE. `_get_source_breakdown`
    keys ``outcomes`` by ``outcome_id`` — an INT — and `json.dumps` turns every
    dict key into a string. On the wire the two are indistinguishable, because
    FastAPI stringifies int keys as well, so a hit and a miss would have shipped
    byte-identical HTTP for as long as nobody looked. But the cache would have
    been storing something that is not what it serves, and the next reader to
    consume this in-process — a warmer, a diff harness, an `assert hit == miss`
    — would have found a difference that no HTTP test could see. Restore the
    ints here so the cached object equals the computed object, not merely its
    rendering.
    """
    restored = []
    for row in rows:
        row = dict(row)
        row["outcomes"] = {int(k): v for k, v in (row.get("outcomes") or {}).items()}
        restored.append(row)
    return restored


async def _load_market_sources(
    db: AsyncSession, market_id: int, outcome_ids: list[int]
) -> tuple[list[str], list[dict]]:
    """Return ``(bookmakers, source_breakdown)`` for one market's outcomes.

    🔴 THIS USED TO BE TWO FULL SCANS OF THE SAME ROWS, AND THE SECOND ONE WAS
    FREE ALL ALONG. The handler ran ``SELECT DISTINCT bookmaker`` to learn which
    books had contributed, then ran the window query in `_get_source_breakdown`
    over the identical row set. The two answers are the same set by
    construction: `bookmaker` is NOT NULL in production, so a book appears in
    the DISTINCT iff it has at least one snapshot iff it has an ``rn = 1`` row
    for some outcome. The breakdown already knows every name the DISTINCT could
    return, so the DISTINCT is derived here instead of re-scanned.

    ⚠️ The breakdown is now computed for single-bookmaker markets too, where it
    previously did not run at all. That costs exactly the scan it replaced (one
    either way), and the caller still attaches ``source_breakdown`` only when
    there is more than one book — the response shape is unchanged in both
    directions.

    WHY THIS IS WORTH A CACHE AT ALL, IN ONE MEASURED SENTENCE. NFL Super Bowl
    Winner (market 86832) has 32 outcomes and **189,312 snapshot rows**; the
    window query sorts all of them to keep the ~256 that are current, twice, on
    every single request, which measured **3.4-5.6 s of database time** in
    production on 2026-08-29. MLB World Series Winner (market 1): 30 outcomes,
    131,807 rows, 2.1-2.9 s.

    ✅ WHAT A STALE ENTRY CAN AND CANNOT SAY. Every row it carries reports its
    own real ``captured_at`` and its own ``stale`` flag, both computed from the
    snapshot's own timestamp. A cached row can therefore be up to
    `MARKET_SOURCES_TTL_S` old, but it CANNOT misreport how old its data is —
    freshness is a field in the payload, not a property of the cache. That is
    what makes caching a deliberate source-comparison surface honest.

    Redis is best-effort in both directions: an unreachable cache degrades to
    computing the answer, never to failing the page.
    """
    import json as _json
    from app.tasks.redis_state import get_redis_client

    cache_key = market_sources_cache_key(market_id)
    redis = None
    try:
        redis = get_redis_client()
        cached = redis.get(cache_key)
        if cached:
            payload = _json.loads(cached)
            return (
                payload["bookmakers"],
                _restore_source_breakdown(payload["source_breakdown"]),
            )
    except Exception:
        logger.debug("futures detail source cache read failed", exc_info=True)

    source_breakdown = await _get_source_breakdown(db, outcome_ids)
    # `_get_source_breakdown` already sorts by source, so this is the same
    # ordering the `ORDER BY bookmaker` it replaces produced.
    bookmakers = [s["source"] for s in source_breakdown]

    if redis is not None:
        try:
            redis.set(
                cache_key,
                _json.dumps(
                    {"bookmakers": bookmakers, "source_breakdown": source_breakdown}
                ),
                ex=MARKET_SOURCES_TTL_S,
            )
        except Exception:
            logger.debug("futures detail source cache write failed", exc_info=True)

    return bookmakers, source_breakdown


async def _get_source_breakdown(
    db: AsyncSession, outcome_ids: list[int]
) -> list[dict]:
    """Get the latest probability per bookmaker for each outcome.

    Returns a list of per-source rows sorted alphabetically by bookmaker.
    Sources with ``captured_at`` older than SOURCE_STALENESS_DAYS are flagged
    ``stale: true`` so the frontend can exclude them from spread math and
    render them muted.

    🔴 THE INDEX LAT-P127 ASKED FOR COULD NOT BE USED BY THE SHAPE THAT ASKED
    FOR IT. P127-3 shipped `ix_futures_odds_snapshots_outcome_bookmaker_captured
    (outcome_id, bookmaker, captured_at DESC)` and the cold read did not move.
    The reason is not the index and not stale stats: the query it was built for
    was a `row_number() OVER (PARTITION BY outcome_id, bookmaker ORDER BY
    captured_at DESC)` carrying **no `bookmaker` predicate**, and PostgreSQL has
    no index skip scan — so a leading-column-only lookup can never descend into
    the second column. The planner correctly ignored the new index and took
    `ix_..._outcome_id`. Measured on production 2026-08-30, market 86832:

        Subquery Scan                         actual 9,163 ms   rows out 256
          WindowAgg
            Sort  external merge, 7,640 kB DISK       rows in 190,656
              Nested Loop
                Index Scan ix_futures_outcomes_market_id        rows 32
                Index Scan ix_..._outcome_id     rows 5,958  x 32 loops
        Shared I/O Read Time 7,973 ms      Temp Written 956 blocks

    **190,656 rows read and sorted to disk to return 256** — 745:1. (The planner
    also estimated 1,661 of those 190,656, a 115x miss: `last_analyze` is NULL
    and `last_autoanalyze` is 2026-08-22 on a 196,407,475-row table. Fixing the
    estimate would not have helped; every plan for this shape reads every row.)

    ✅ WHAT REPLACES IT: a loose index scan — the skip PostgreSQL will not do
    for us, written out. The recursive term walks `(outcome_id, bookmaker)`
    pairs one `LIMIT 1` at a time off `ix_fos_outcome_bookmaker`, then a LATERAL
    takes the newest row for each pair off the P127 index. Same rows, by seek
    instead of by scan. Same market, same minute:

        | executed row query | 3,533 ms -> 344 ms cold, 51-73 ms warm |
        | rows examined      | 190,656  -> 576 index seeks + 256 heap |
        | disk sort          | 7,640 kB -> none                       |

    and the plan finally names the index P127 bought:
    `Index Scan ix_futures_odds_snapshots_outcome_bookmaker_captured, 1 row,
    256 loops`. Verified row-for-row identical against the old statement across
    ten markets spanning 2-32 outcomes (2-256 result rows); see
    `TestLooseScanMatchesTheWindowQuery`.

    ⚠️ THIS IS THE BOUNDED-LIST SHAPE, exactly as
    `app.utils.latest_observation` argues for the one-dimensional case: N
    correlated probes beat one full pass because a market pins its outcomes.
    That module cannot be reused here — it answers "newest per OUTCOME", and
    this page needs "newest per outcome x BOOKMAKER", which is what forces the
    pair walk. But its two warnings both bind here, and one of them inverts:

    🔴 NO `captured_at IS NOT NULL`, AND THAT IS THE OPPOSITE OF P147's CALL.
    The column IS nullable on production (`information_schema` says so, checked
    2026-08-30, though the model declares it non-optional). P147 adds the
    predicate because it replaces a `max()`, and `max()` SKIPS nulls while
    `ORDER BY ... DESC` is NULLS FIRST — without it the two forms disagree.
    Here the thing being replaced is a WINDOW function, which is NULLS FIRST
    too. A null-`captured_at` row wins its partition under the old statement, so
    it must win its pair under this one. Adding the "safer" predicate would be
    the behaviour change. Equivalence is the bar, not tidiness.

    🔴 AND NO `NULLS LAST`, AND NO `id` TIEBREAK. Either one stops the ORDER BY
    matching the index's own ordering, so each probe stops being a one-row
    backward read and becomes a Sort over the whole pair — the full-scan cost
    back, wearing a more deterministic-looking clause. P147 measured `NULLS
    LAST` at 19x. The tiebreak buys nothing real: production carries **zero**
    `(outcome_id, bookmaker, captured_at)` groups with more than one row on this
    market, and the window function it replaces broke ties arbitrarily anyway.

    The pair walk is only correct because `bookmaker` is NOT NULL in production
    — the same premise `_load_market_sources` already leans on to derive the
    bookmaker list. A null would sort into the walk and `> p.bookmaker` would
    terminate it early, silently dropping every book after it.
    """
    from sqlalchemy import text as sql_text

    # Bound as an array rather than an expanding IN: the seed reads the ids as a
    # relation (`unnest`), and an expanding IN cannot be a FROM item. CAST(...)
    # rather than `::integer[]` — asyncpg parses the `::` spelling as a bind.
    rows = await db.execute(
        sql_text(
            """
            WITH RECURSIVE pairs AS (
                SELECT o.outcome_id,
                       (SELECT s.bookmaker
                          FROM futures_odds_snapshots s
                         WHERE s.outcome_id = o.outcome_id
                         ORDER BY s.bookmaker
                         LIMIT 1) AS bookmaker
                  FROM unnest(CAST(:outcome_ids AS integer[])) AS o(outcome_id)
                UNION ALL
                SELECT p.outcome_id,
                       (SELECT s.bookmaker
                          FROM futures_odds_snapshots s
                         WHERE s.outcome_id = p.outcome_id
                           AND s.bookmaker > p.bookmaker
                         ORDER BY s.bookmaker
                         LIMIT 1)
                  FROM pairs p
                 WHERE p.bookmaker IS NOT NULL
            )
            SELECT p.outcome_id, p.bookmaker, latest.probability,
                   latest.captured_at
              FROM pairs p
              CROSS JOIN LATERAL (
                    SELECT s.probability, s.captured_at
                      FROM futures_odds_snapshots s
                     WHERE s.outcome_id = p.outcome_id
                       AND s.bookmaker = p.bookmaker
                     ORDER BY s.captured_at DESC
                     LIMIT 1
                   ) AS latest
             WHERE p.bookmaker IS NOT NULL
            """
        ),
        {"outcome_ids": list(outcome_ids)},
    )

    staleness_cutoff = datetime.now(timezone.utc) - timedelta(days=SOURCE_STALENESS_DAYS)

    by_bookmaker: dict[str, dict] = {}
    for outcome_id, bookmaker, probability, captured_at in rows.all():
        if bookmaker not in by_bookmaker:
            is_stale = bool(captured_at and captured_at < staleness_cutoff)
            by_bookmaker[bookmaker] = {
                "source": bookmaker,
                "outcomes": {},
                "captured_at": captured_at.isoformat() if captured_at else None,
                "stale": is_stale,
            }
        by_bookmaker[bookmaker]["outcomes"][outcome_id] = round(
            float(probability) * 100, 1
        )
        if captured_at and (
            by_bookmaker[bookmaker]["captured_at"] is None
            or captured_at.isoformat() > by_bookmaker[bookmaker]["captured_at"]
        ):
            by_bookmaker[bookmaker]["captured_at"] = captured_at.isoformat()
            by_bookmaker[bookmaker]["stale"] = captured_at < staleness_cutoff

    return sorted(by_bookmaker.values(), key=lambda s: s["source"])


def _concept_serves_provider_edition(
    concept_key: str, edition_instant: Optional[datetime]
) -> bool:
    """#1541: does the concept page behind ``concept_key`` serve this edition?

    Reads the concept tier's own cached envelope in the order
    ``routes/event.py::get_event_concept`` serves it — primary, then the negative
    marker (the page 404s before it reads the mirror), then the 24h mirror — and
    lets the pure ``concept_links.concept_serves_edition`` decide. A live mirror
    past its serve ceiling is rebuilt by the route before it is served, so it
    proves nothing about the edition the reader will land on: False. Never builds
    the concept and never raises: a cold cache, an unreachable Redis or a
    malformed payload all answer False, which withholds the link rather than
    guessing an edition.
    """
    if edition_instant is None:
        return False
    try:
        from app.utils.concept_links import concept_serves_edition
        from app.utils.event_concept_cache import (
            cache_keys,
            get_client,
            has_negative,
            live_mirror_past_ceiling,
            read_slot,
        )

        rc = get_client()
        if rc is None:
            return False
        keys = cache_keys(concept_key)
        primary = read_slot(rc, keys.primary)
        if primary is not None:
            return concept_serves_edition(primary, edition_instant)
        if has_negative(rc, keys):
            return False
        stale = read_slot(rc, keys.stale)
        if stale is None or live_mirror_past_ceiling(stale):
            return False
        return concept_serves_edition(stale, edition_instant)
    except Exception:
        return False


def _lone_market_page_quote(
    market: FuturesMarket,
    outcomes: Sequence[FuturesOutcome],
    withheld: set[int],
) -> int | None:
    """559 A: refuse a lone usable quote on a board of three or more choices."""
    if len(outcomes) < 3 or market.status not in {"open", "active"}:
        return None
    usable = [
        outcome.id
        for outcome in outcomes
        if served_outcome_probability(outcome.id, outcome.current_probability, withheld) is not None
    ]
    if (
        len(usable) == 1
        and usable[0] not in dated_trade_points(withheld)
        and not _board_has_a_verdict(outcomes)
    ):
        return usable[0]
    return None


def _parse_board_timestamp(value: object) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    elif isinstance(value, datetime):
        parsed = value
    else:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _drop_stale_unpriced_threshold_rungs(
    outcomes: list[dict],
    *,
    is_threshold_board: bool,
    market_status: str | None,
    now: datetime | None = None,
) -> tuple[list[dict], int]:
    """Drop >1d unpriced undecided rungs on open threshold boards, never emptying the board."""
    if not is_threshold_board or market_status != "open":
        return outcomes, 0
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=1)
    fresh_or_priced = [
        row
        for row in outcomes
        if not (
            row.get("is_winner") is None
            and row.get("probability") is None
            and (stamp := _parse_board_timestamp(row.get("last_updated"))) is not None
            and stamp < cutoff
        )
    ]
    if fresh_or_priced and len(fresh_or_priced) < len(outcomes):
        return fresh_or_priced, len(outcomes) - len(fresh_or_priced)
    return outcomes, 0


def _normalize_open_threshold_board_rungs(
    outcomes: list[dict],
    *,
    market_status: str | None,
    market_name: str | None,
    now: datetime | None = None,
) -> tuple[list[dict], int, bool]:
    """Normalize ungraded flags and drop >1d unpriced undecided rungs on open boards."""
    if market_status != "open":
        return outcomes, 0, False
    from app.utils.ladder_monotonicity import cumulative_outcome_ladder

    if cumulative_outcome_ladder(outcomes, dates=False, question=market_name) is None:
        return outcomes, 0, False

    for row in outcomes:
        if row.get("is_winner") is False and row.get("resolution_source") is None:
            row["is_winner"] = None

    outcomes, dropped = _drop_stale_unpriced_threshold_rungs(
        outcomes,
        is_threshold_board=True,
        market_status=market_status,
        now=now,
    )
    return outcomes, dropped, True


def _order_open_threshold_board_rungs(
    outcomes: list[dict],
    *,
    is_threshold_board: bool,
    market_name: str | None,
    withheld_ids: set[int] | None = None,
) -> list[dict]:
    """Order open threshold-board rungs low-to-high, sinking withheld rows last."""
    if not is_threshold_board:
        return outcomes
    from app.utils.ladder_monotonicity import cumulative_outcome_ladder

    reordered = cumulative_outcome_ladder(outcomes, dates=False, question=market_name)
    if reordered is None:
        return outcomes
    ordered = [row for _, row in reordered[0]]
    if withheld_ids:
        return [
            row for row in ordered if row["id"] not in withheld_ids
        ] + [
            row for row in ordered if row["id"] in withheld_ids
        ]
    return ordered


#: What a market page says when the market holds no options at all (#13916). The
#: website prints the same words from `NO_OPTIONS_NOTE` in `futuresDetailDisplay`.
NO_OPTIONS_NOTE = "No options are available for this market."


def _format_market_detail(
    market: FuturesMarket,
    bookmakers: list[str] = None,
    unsupported_price_outcome_ids: "set[int] | None" = None,
    *,
    unsupported_opening_ids: "set[int] | None" = None,
    fleet_newest_observation: "datetime | None" = None,
    leg_sides: "dict[str, str] | None" = None,
    lead_leg: "str | None" = None,
    out_division_labels: "frozenset[str] | None" = None,
    normalize_numbers: bool = True,
) -> dict:
    """Format a market for detail view with all outcomes.

    ``out_division_labels`` is `grid_out_division_legs.out_legs_by_market`'s set
    for this board (#11493): a division leg every one of whose clubs the playoff
    grid has put out leaves the page, as it leaves the Discover card.

    ``leg_sides`` is `_game_container_leg_sides`'s map (#8664). A leg named in it
    is served as ``"<side> — <question>"``, because its price is that side's.

    ``lead_leg`` is `_game_container_lead_leg`'s answer (#8892). It is served as
    ``lead_outcome_id``, the id of the outcome that answers "who wins", but only
    while that outcome is still on the board with a price.

    #993: the click-through must MATCH the answer search shows. Apply the SAME
    shared display pipeline (app.utils.outcome_display) — placeholder filter
    (incl. "Team C"), #23 normalization, leader-pick — so the detail page never
    leads with "Other 100%" while search shows "Cleveland Cavaliers 31%".
    """
    from app.utils.duplicate_condition_outcomes import drop_duplicate_legs
    from app.utils.superseded_name_twins import drop_superseded_name_twins
    from app.utils.field_opening_coherence import field_openings_publishable
    from app.utils.settled_price import SETTLED_NO_PRICE
    from app.utils.futures_liveness import served_market_status
    from app.utils.odds_api_retirement import NOT_LIVE_STATUSES, WITHDRAWN_STATUS
    from app.utils.market_staleness import (
        expired_ladder_rungs,
        stale_observation_keys,
        board_touched_at,
        unobserved_board_keys,
    )
    from app.utils.market_label_normalization import rewrite_playoff_round_shorthand
    from app.utils.outcome_display import (
        assign_display_ranks,
        chance_order_key,
        is_field_outcome,
        is_placeholder_outcome_name,
        ladder_rungs_out_of_order,
        normalize_display_probs,
        leader_pick_order,
        drop_dominant_field_outcomes,
        drop_incoherent_near_certain,
        drop_unbacked_legs,
        encode_one_cent_kalshi_bounds,
        display_field_is_complete,
        mark_kalshi_ask_ceilings,
    )

    # #8022: the winner decides, not the column. Every branch below reads this.
    _board_status = served_market_status(market)

    # Q480: one condition, one outcome. Dropped here, on the ORM rows, because the
    # detail page renders the WHOLE list and then normalizes it — so a duplicate
    # `_yes`/`_no` leg does not merely add a junk row, it sits in
    # `normalize_display_probs`'s divisor and squeezes every number the page
    # prints. That is the same mechanism as the "Other 1.0" halving documented
    # below, arriving from a different direction.
    # #6508 — one question, one row. A prior cycle's leg stays attached to the
    # board that replaced it, so `/futures/113486` printed `December 31` at 10%
    # directly above `December 31` at 0%: one label, two answers, nothing on the
    # page telling them apart. Measured over all 36,369 open markets — the
    # population THIS function serves, not the 13 boards the issue names — it
    # fires on 13 labels across 12 boards: 112914, 113039, 113040, 113486 and
    # 112938 (twice over), plus seven Polymarket tennis boards where the
    # repeated label is a prop leg under two condition ids.
    #
    # Both rows are REAL — the venue's `end_date_iso` is 2026-01-01 on one leg
    # and 2027-01-01 on the other — so this is emphatically NOT dedup by name,
    # which would delete a true row and pick the survivor on an arbitrary sort
    # key. It drops only a row the venue has already GRADED A LOSS while an
    # unsettled, id-anchored sibling carries the same label; the whole
    # correspondence argument, the three guards and the measurement that killed
    # the two rival designs live on the helper.
    #
    # Here rather than in the summary serializer, and that is measured, not
    # assumed: the card's `top_outcomes` takes the top 5 by probability and
    # every superseded row prices 0.0, so no card surfaces one today (checked on
    # all five boards via `/api/events/search`). Applying it there as well would
    # put a ranking-path serializer in scope for no reader-visible gain.
    #
    # #6524 runs in the same comprehension, on the ORM rows, and AFTER the two
    # helpers above rather than beside them. It is the third row-level correctness
    # drop on this board and the only one keyed on the absence of a venue id:
    # `drop_duplicate_legs` folds two rows that share an id, `drop_superseded_name_twins`
    # needs both rows to be id-anchored to establish the correspondence, and neither
    # can say anything about a row that has no id at all. On 113545 the unbacked
    # `May 31 1.0` sits directly above an id-anchored `May 31 0.02`, so this also
    # resolves that board's duplicate label — but by removing the row that is not a
    # quote, never by picking a survivor on a sort key.
    #
    # HERE, and not at the `drop_incoherent_near_certain` line further down, because
    # this must land before `normalize_display_probs` puts the fabricated 1.0 in the
    # divisor. It is a no-op on today's six boards (all non-ME, so the squeeze
    # returns early) and the placement is what keeps it a no-op on the first ME
    # board that grows one.
    valid_outcomes = [
        o
        for o in drop_unbacked_legs(
            drop_superseded_name_twins(
                drop_duplicate_legs(market.outcomes, lambda o: o.external_id),
                name_of=lambda o: o.name,
                external_id_of=lambda o: o.external_id,
                is_winner_of=lambda o: o.is_winner,
                resolution_source_of=lambda o: o.resolution_source,
            ),
            lambda o: o.external_id,
            market_is_open=_board_status == "open",
            is_winner_of=lambda o: bool(o.is_winner),
        )
        if not is_placeholder_outcome_name(o.name)
    ]
    # #11493: before the divisor, as the card drops it before its own. "AL Central
    # <1%" read as a live chance with all five clubs eliminated; the venue's graded
    # divisions carry no price, but this one kept its last quote until graded.
    valid_outcomes = drop_out_division_legs(valid_outcomes, out_division_labels)
    # #16369: on an open board tied options go in id order, so the page and the card
    # name one leader. A settled board prints results, not a leader: its tied rows keep
    # the order they came in, as #698 and #2077 pin.
    is_open = getattr(market, "status", None) == "open"
    sorted_outcomes = sorted(
        valid_outcomes,
        key=chance_order_key if is_open else lambda o: chance_order_key(o)[0],
    )
    targets_settlement_display = settlement_display_applies(market)
    # #12656 (175: A): the venue voided the whole market, so one verdict covers
    # every row. None on every other market.
    void_display = voided_market_display(market, market.outcomes or [])

    # `is not None`, NOT a truth test, and this is #6081's whole fix (nine served
    # sites in this file carried the falsy form; only the predicate input at
    # `drop_incoherent_near_certain` still does, deliberately — see there).
    #
    # `Decimal('0.000000')` is falsy, so `if o.current_probability` served a
    # genuine 0% as `null` — the SAME value this payload uses for "withheld, we
    # cannot say". `/futures/261` ("Boston pro baseball wins this season?") is the
    # specimen: `100+ wins` and `105+ wins` store 0.000000 with
    # `resolution_source='api_settlement'`, `is_winner=false` and a
    # `yes_bid 0.0000 / yes_ask 1.0000` book — Kalshi has settled them NO. The
    # page's `#+ WINS` block printed **0%** and its `All Outcomes` table printed
    # **–** for the same rung, and the payload refuted itself in one object:
    # `prices_withheld: 0` beside two null prices. Nothing withheld them.
    #
    # THE DELIBERATE WITHHOLDING RAIL IS NOT THIS AND IS NOT WEAKENED.
    # `app.utils.futures_unsupported_price` (#5611/#5876) reads bid/ask and
    # snapshots, nulls `WITHHELD_PRICE_FIELDS` further down, and counts the row in
    # `prices_withheld`. That rule is evidence-based. The falsy test was an
    # accidental SECOND withholding rule whose only evidence was that the number
    # happened to be zero — which is exactly the value a settled-NO leg must have.
    # 3,738 of the 4,200 zero-priced legs on still-open markets are a definite
    # venue NO (measured 2026-09-14).
    # #6479: a rung whose name is the venue's width truncation is completed from
    # that rung's OWN ticker. `2027 Pro Football Champion` led with `Los Angeles
    # R` and `Pro Baseball Champion` offered `Los Angeles D` / `Chicago WS` —
    # ten rungs across the site's two longest-lived boards, each naming a club
    # that does not exist. The correspondence is id-anchored (the code and the
    # name are the same row) and the helper refuses unless the venue's own text
    # agrees, so a rung is either completed or printed exactly as Kalshi sent it.
    #
    # Serve-time, like its game-market sibling: the stored `name` stays the
    # venue's and no predicate that reads that column moves.
    #
    # HERE, where the dicts are built, so everything downstream sees one
    # vocabulary — `drop_dominant_field_outcomes` and `leader_pick_order` are
    # name-gated on "Other"/"Field", which this can neither create nor destroy.
    outcomes = [
        {
            "id": o.id,
            "name": (
                _leg_side_label(leg_sides[o.external_id], o.name)
                if leg_sides and o.external_id in leg_sides
                else reader_outcome_name(
                    getattr(o, "external_id", None),
                    o.name,
                    market_threshold_label(market),
                    market_name=getattr(market, "name", None),
                )
                or o.name
            ),
            "probability": (
                float(o.current_probability)
                if o.current_probability is not None
                else None
            ),
            "american_odds": o.current_american_odds,
            # The stored column is the SEED here, not the served answer: #2556
            # overwrites this from the display order at `assign_display_ranks`
            # below, once the drops and the demotion have settled which rows are
            # on the board and in what order. Left reading `o.rank` so a row the
            # pipeline never reaches still carries something.
            "rank": o.rank,
            # #7299 — THE ARROW IS THE SAME UNDATED CLAIM ITS NEIGHBOUR ALREADY
            # REFUSES, SO IT IS REFUSED BY THE SAME RULE.
            #
            # WHAT A READER SAW. On one row of `/futures/60268421`'s All Outcomes
            # ladder: `↓5` … `LAST MOVE —` … `LATEST 4%`. The LAST MOVE column is
            # blank because the guard ten lines below refused it — we could not
            # date the move, so we said nothing — and then the arrow beside the
            # same outcome's name says the row fell five places in that same
            # twenty-four hours. We refuse one 24h number and print another one
            # next to it, off a basis we have just declared unusable. Seven of
            # fourteen visible rows did this; `/futures/58321581` (a named #4079
            # control) printed `↓18` on a row whose `probability_change_24h` is
            # null, and a collapsed row carried `rank_change_24h: -1` with
            # `probability: null` — a rank move on a row with no price at all.
            #
            # 🔴 NO BANK CAN DATE THIS ONE, WHICH IS WHY THIS IS A REFUSAL AND NOT
            # A SECOND CALL TO `dated_movement_points`. That helper re-derives its
            # answer by SUBTRACTING an observed price, so a banked row can be
            # rescued. There is no equivalent here: the writers store
            # `old_rank - new_rank` FOR ONE POLL (`assign_display_ranks`'s own
            # docstring names the writer), so the stored integer is a rank change
            # over the gap between two polls of unknown length, labelled "24h".
            # Co-dating it with the price bank — the first shape this was filed
            # with — only narrows the mislabel: a per-poll delta on a row whose
            # PRICE basis happens to be datable is still a per-poll delta.
            #
            # A TRUE DATED ARROW IS A PROPERTY OF THE WHOLE BOARD, AND THE ROUTE
            # CANNOT SEE ONE. "Rank then" is only meaningful when EVERY row on the
            # board has a basis in the window, so the rule would be all-or-nothing
            # per market. Measured on production 2026-09-21 over the 24,398 open
            # markets with a future `resolution_date` (162,611 outcomes): the bank
            # dates 1,704 outcomes (1.0%), and exactly **37 markets** are covered
            # on every row. Those 37 hold 48 outcomes between them — they are
            # two-leg binaries, not ladders — and carry **4 arrows across 2
            # markets**, one of which has more than two outcomes. So computing
            # here would preserve 4 of the 9,748 arrows now live across 1,785
            # markets, 39 of which sit on rows with no price, and would cost a
            # rank-then ordering that has to agree with `assign_display_ranks`
            # after the drops, the withholding and the squeeze have run.
            #
            # 🔴 AND IT WOULD DECIDE A QUESTION THIS LANE DOES NOT OWN. Computing
            # an arrow means choosing its SIGN, and the sign is #6607 — the arrow's
            # direction, live and owned by ux. A refusal is sign-agnostic and
            # cannot collide with that fix; a computed integer would silently
            # settle it here. The direction defect keeps its own issue.
            #
            # WIDER COVERAGE IS REACHABLE AND IS NOT THIS SHIP.
            # `futures_odds_snapshots` carries per-outcome history with
            # `captured_at` and covers whole boards the bank does not (24/24 on
            # 58321581), but it is raw per-bookmaker and vig-inclusive, so the
            # ranking would have to stay inside one bookmaker or it is #1844
            # again, and it needs a per-market window query this route does not
            # make today. That is a costed follow-on, not a reason to keep
            # printing the number in the meantime.
            #
            # 🔴 THE COLUMN IS UNTOUCHED, here as in #4079. `/api/futures/movers`
            # still ranks on it, `compute_futures_highlight` still reads it off
            # its own query, `/futures/available` still serves it beside the raw
            # `probability_change_24h` that route also serves ungated, and the
            # A5/A6 sweeps still retire it. This nulls ONE served field on ONE
            # payload — the ladder a reader actually reads the arrow off.
            #
            # PRESENT AND NULL, NEVER OMITTED, and null rather than 0: every
            # client already draws nothing on null (`OutcomeRow` gates on
            # `rankChange !== null && rankChange !== 0`, `FuturesDetailView` on
            # `if let rankChange`, both shipped), while 0 is the answer for a day
            # something MEASURED as flat and would be the one wrong value this
            # can afford least.
            "rank_change_24h": None,
            # #4079 NUMERIC HALF (N3) — THE LADDER'S 24h COLUMN IS DATED OR ABSENT.
            #
            # This is the field behind Alex's phone line 21: `FuturesDetailView`
            # reads it as the hero's 24h change (`detailMovementBadge(leader.
            # probabilityChange24h)`) and `OutcomeRow` prints it on every rung —
            # a green `+30.5` above a plotted line that had barely moved, and
            # `-30` to `-41` on the rungs below it. The stored column is
            # `new - previous` at WRITE time, for a previous write of unknown
            # age, so it answers a different question from the one the column's
            # name and this page both ask.
            #
            # `dated_movement_points` subtracts a price the sweep actually
            # OBSERVED, and returns None wherever it cannot date the day. The
            # value changes; the field, its name and its shape do not — which is
            # deliberate, because the clients that draw this badge ship on the
            # App Store's clock and a new field would reach nobody for weeks
            # (#7226 is that lesson from the other side).
            #
            # ── THE COVERAGE ARGUMENT, ANSWERED (codex, 2026-09-19 16:00Z) ────
            #
            # The bank dates 14.22% of ladder rows (2,286 of 16,074), so most of
            # this column goes quiet. That was the case for withdrawing this once
            # and it is not a reason to keep the old value: the other 85.78% are
            # rows whose served number is a per-write delta labelled "24h", and a
            # blank is the honest rendering of an amount nobody measured. An
            # unbanked row returns null, and the reader loses a badge rather than
            # keeping a wrong one.
            #
            # BESIDE `price_changed_at`, NEVER INSTEAD OF IT. That column — the
            # other half of this two-lane ship, served a few keys below — answers
            # WHEN this rung last moved, for 79.35% of rows, and is untouched
            # here. One dates the instant, one states the amount; a surface may
            # show either without the other, which is why both exist.
            #
            # 🔴 The COLUMN is untouched, here and everywhere. `/api/futures/
            # movers` still ranks on it, `compute_futures_highlight` still picks
            # its subject with it, `max_movement_24h` is still computed from it,
            # and a row the writers left NULL is still silent here even when the
            # bank could date a large move for it.
            "probability_change_24h": dated_movement_points(
                market, o.id, o.current_probability, o.probability_change_24h
            ),
            "opening_probability": (
                float(o.opening_probability)
                if o.opening_probability is not None
                else None
            ),
            "opening_american_odds": o.opening_american_odds,
            "is_winner": o.is_winner,
            # #4788/#4783: `is_winner` ALONE cannot say whether anyone graded this
            # row. The column is `boolean NULL DEFAULT false`, so an INSERT that
            # merely omits it stores an affirmative graded LOSS (CAL-P1004R) on a
            # leg nobody called — three of four Polymarket outcome INSERTs do
            # exactly that. `resolution_source` is the field that discriminates
            # "graded a loser" from "never graded", and without it on the wire the
            # client cannot tell them apart and prints a red `Lost` on both.
            #
            # Additive and read-only. The renderer's rule is in
            # `OutcomeRow.outcomeRowVerdict`: NULL source ⇒ ungraded ⇒ no verdict.
            "resolution_source": o.resolution_source,
            "last_updated": o.last_updated.isoformat() if o.last_updated else None,
            # #4079 — THE STAMP THAT DATES A MOVEMENT CLAIM, BECAUSE
            # `last_updated` CANNOT. #2024 settled the distinction at the writer
            # (`futures_price_refresh.py`: "`last_updated` records that a poll
            # RAN; this records that the price MOVED. Both matter and they are
            # not the same") and `price_changed_at_value` only advances the stamp
            # when the written price `IS DISTINCT FROM` the stored one. Until now
            # that column reached no reader on any route, so every surface dating
            # a move had to date it by the poll instead.
            #
            # WHAT THAT COSTS, MEASURED ON PRODUCTION 2026-09-19 over a 300-market
            # slice of the markets that actually make a movement claim: 1,054 of
            # 3,467 ladder rows carry a `price_changed_at` on a DIFFERENT DAY from
            # their `last_updated`, and of the 300 leader rows — the row the web
            # hero pill dates by — 52 name the wrong day and 26 have no stamp at
            # all. Market 58321581 (*Game of the Year*, one of #4079's three named
            # specimens) is the shape: all 24 rows stamped `last_updated`
            # 2026-09-19 10:38:51 by one sweep write, while thirteen of them last
            # actually moved on 09-18 04:31:29, thirty hours earlier.
            #
            # ADDITIVE AND READ-ONLY, and deliberately NOT a second movement
            # NUMBER: `probability_change_24h` keeps its meaning, its writers and
            # every ranking that reads it (`/api/futures/movers`, the sweep,
            # `max_movement_24h`), exactly as the dated-basis bank was careful to
            # leave them. This is the instant, not the delta.
            #
            # NOT in `WITHHELD_PRICE_FIELDS`, and that is a decision rather than an
            # omission: every member of that tuple is a value a reader could use to
            # reconstruct a price we refused to publish, and an instant is not one.
            # `last_updated` is served on withheld rows today for the same reason.
            #
            # NULL means "we have never observed this price move" — which is a
            # refusal, not a zero, and the reader owes it the same
            # honest-unavailable path the bank gets: say nothing about when it
            # moved. 79.35% of rows in that slice carry a stamp; the rest are rows
            # nothing has rewritten since the column shipped.
            #
            # `getattr` WITH A DEFAULT, not `o.price_changed_at`, and the reason is
            # the one `dated_movement_basis` writes out at length for its own
            # column: a carrier that does not hold this attribute must degrade to
            # EXCLUSION, never to an exception. The one caller loads full ORM rows
            # (`selectinload(FuturesMarket.outcomes)`), so the attribute is always
            # there today; a future projection that stopped loading it would
            # otherwise raise inside the per-item serializer and empty the whole
            # ladder rather than drop one claim (gotcha #42). Absent ⇒ None ⇒ the
            # reader says nothing about when the price moved, which is exactly the
            # answer a payload that cannot see the column should give.
            "price_changed_at": (
                stamp.isoformat()
                if (stamp := getattr(o, "price_changed_at", None))
                else None
            ),
            # #698 — WHAT THIS SETTLED ROW MAY SAY ABOUT ITS RESULT, read from
            # the STORED row. `/futures/62134744` stores both legs at 0.500000,
            # `is_winner=false`, `clob_authoritative`; the two fields above made
            # every client print `Lost · 0%` on both, a result the stored price
            # never stated. Additive and read-only, resolved Polymarket only, and
            # on EVERY row of a targeted payload so a client can tell "unknown"
            # from "older server". Rules and their limits: `utils/settlement_display`.
            **(
                {
                    "settlement_display": void_display
                    or settlement_display(
                        is_winner=o.is_winner,
                        resolution_source=o.resolution_source,
                        stored_probability=o.current_probability,
                    )
                }
                if targets_settlement_display or void_display
                else {}
            ),
        }
        for o in sorted_outcomes
    ]
    # 🔴 #7274 — ONE DIVISOR RULE, OR THE CARD AND THIS PAGE PRINT TWO NUMBERS
    # FOR ONE LEG.
    #
    # WHAT A READER SAW, measured on production 2026-09-19. Discover's card for
    # market 58776433 (*When will the Danube River return to normal levels?*)
    # printed `October 1 - 31, 2026` at **59%**; tapping it, `/futures/58776433`
    # printed the same leg at **49%**. Neither number was a cache artifact — the
    # card reproduced on two independently rebuilt feed payloads.
    #
    # THE CAUSE IS THE DIVISOR'S MEMBERSHIP, NOT A PRICE. Both surfaces divide by
    # the sum of the legs they show, and only one of them strips rungs whose own
    # deadline has passed. The feed drops them (`feed.py`, UX-P004 b+e) and
    # divides by the 0.8845 that survives — under the squeeze band, so it prints
    # the stored price. This page divided by all 1.1935, including a
    # `Before September 1, 2026` rung that on the 19th could no longer happen, so
    # every live rung was squeezed by 16% of probability mass held by dead ones.
    # `_feed_display_scale`'s own docstring names the contract that breaks: one
    # divisor, "so one outcome never renders at two different numbers".
    #
    # THE MEMBERSHIP RULE IS SHARED, NOT THE DIVISOR — the same
    # `expired_ladder_rungs` the feed calls, so the two surfaces cannot drift into
    # two answers about which rungs are real. It also stops this page pricing an
    # impossible option at 14%, which is a truth win on its own account.
    #
    # ABOVE the withheld-price nulling and everything below it, for the reason
    # that block states in its own comment: a row left in place until after the
    # squeeze is still in the divisor. Probabilities are passed raw and unnulled,
    # which is what the helper's `EXPIRED_RUNG_MAX_PROBABILITY` guard needs — a
    # past-dated rung priced at or above it already resolved YES and is the
    # ladder's answer, not a ghost, and is never stripped.
    #
    # CERT-3236: AND THE GRADE GOES WITH THE STAMP. A cumulative "Before Sep 1,
    # 2026" rung settles YES on the day the thing happens, which may be weeks
    # before its own deadline, and that settlement write is the last time the leg
    # is touched — so the stamp test alone reads 25 production winners (Claude 5,
    # Makary, baxdrostat, the DNC autopsy, every day of two Kyiv/Trump ladders) as
    # stale forecasts and deletes them. `is_winner` is a key this serializer
    # already publishes twenty lines up, beside `resolution_source`.
    #
    # #7784: AND THE STAMP GOES WITH THE PRICE, because that guard cannot tell a
    # verdict from a forecast without it. This page's own payload is where the
    # defect was photographed — five rungs of board 109403, four of them dated
    # 15 to 129 days ago, every price stamped `2026-04-30` and therefore taken
    # BEFORE the deadline it was sparing. `last_updated` is the ISO string this
    # serializer already publishes a few keys up; the helper reads a string or a
    # datetime, and an absent one leaves the rung exactly where it is today.
    #
    # OPEN MARKETS ONLY. A settled or closed board is a RESULT, and a result
    # shows what ran, including the windows that elapsed without the event
    # happening. Expiry is a statement about what can still happen, which is a
    # question only an open market asks. This also bounds the change to #7274's
    # population.
    #
    # AND NEVER THE WHOLE BOARD: if every rung has expired the ladder is dead,
    # and the feed answers that by dropping the card. This page cannot drop
    # itself, and an empty All Outcomes table would be a worse answer than a
    # stale one, so the list stands unchanged.
    expired_rungs_dropped = 0
    if _board_status == "open":
        expired_rung_names = expired_ladder_rungs(
            [
                (
                    o["name"],
                    o.get("probability"),
                    o.get("last_updated"),
                    o.get("is_winner"),
                )
                for o in outcomes
            ],
            datetime.now(timezone.utc),
        )
        if expired_rung_names:
            live_rungs = [o for o in outcomes if o["name"] not in expired_rung_names]
            # ROWS, not names: the count below feeds the identity answer, and two
            # rows can carry one name on a board the earlier twin rules spared.
            if live_rungs:
                expired_rungs_dropped = len(outcomes) - len(live_rungs)
                outcomes = live_rungs

    outcomes, stale_unpriced_rungs_dropped, is_threshold_board = (
        _normalize_open_threshold_board_rungs(
            outcomes,
            market_status=_board_status,
            market_name=getattr(market, "name", None),
        )
    )

    # #5611/#5876: a price no book and no trade supports — and a Polymarket
    # midpoint the newest trade refutes — are not published. The rules and
    # everything measured about them are in `app.utils.futures_unsupported_price`;
    # the caller decided WHICH rows, because only it can read the snapshots.
    #
    # Both arms land here, in one set, so everything below this line (the
    # normalize-first ordering, the present-and-null key contract, the withheld
    # count) is written once and holds for both.
    #
    # HERE, ABOVE `normalize_display_probs`, AND THAT IS LOAD-BEARING. A withheld
    # value left in place until after the squeeze would still sit in the divisor,
    # so twelve fabricated 1.0s would go on halving every honest row on the same
    # board — the exact mechanism UX-P163 documents below for a no-bid `Other`,
    # which put `Democratic Party 43%` on Discover against a book price of 85.5%.
    # `normalize_display_probs` reads absent values as 0 (`o.get(key) or 0`) and
    # writes back only truthy ones, so nulling first removes them from the sum
    # without touching a surviving row.
    #
    # The key stays PRESENT and null, never omitted, for the same reason #5539
    # states: the clients test `!== null`, and `undefined !== null` is true.
    # Measured against the shipped client, no render change is needed —
    # `formatProbability(null)` already prints "-" (`lib/api.ts`), and both the
    # hero pick and the default sort read `probability ?? 0`, so a withheld row
    # can never be crowned leader and sinks to the bottom of the board on its own.
    price_screen = unsupported_price_outcome_ids
    withheld = set(price_screen) if price_screen is not None else set()
    thin_midpoint_trades = dated_trade_points(price_screen)

    # 🔴 #7537 — AND ONE MORE CLASS OF ROW JOINS THAT SET, FOR A REASON THE
    # RULES ABOVE STRUCTURALLY CANNOT REACH.
    #
    # WHAT A READER SAW. `/futures/3971707` (*Super League Rugby Championship*)
    # printed `Leeds Rhinos 30%` in its hero and its All Outcomes table while
    # the Probability Trend chart between them drew that same outcome at
    # **39.5%** — one screen, one stamp (`14:53:14`), two numbers. Fourteen legs
    # summing to 1.7200 entered this divisor and exactly THREE had been observed
    # that day; the other eleven were last written on 2026-09-06, all eleven at
    # one microsecond. So three genuinely-quoted prices were squeezed by the 41%
    # of probability mass held by rows nobody had repriced in a fortnight.
    #
    # THE CHART IS THE HONEST SIDE, which is why nothing below touches it. 0.395
    # is Kalshi's own midpoint (`yes_bid 0.3300 / yes_ask 0.4600`, read at the
    # venue); 0.302 is manufactured here. The comment on the chart's own call
    # into this function already said where the fix belongs — "the honest fix
    # for that is the board not being squeezed (#7274), not a second fiction
    # here" — and this is that fix.
    #
    # WHY THE EVIDENCE RULES ABOVE ACQUIT THESE ROWS. They read the leg's own
    # bid/ask/last, and on a fossil every one of those columns is frozen at the
    # same stale instant: Hull Kingston Rovers presents `0.1900 / 0.4700` and
    # reads as a healthy two-sided book, while the venue's live answer for
    # `KXSLRCHAMP-26-HKR` is `yes_bid 0.0000 / yes_ask 0.9600 / last 0.0000 /
    # volume_24h 0`. The rules are not wrong; they are being shown stale
    # evidence and acquitting it correctly. Nothing shipped asks whether the
    # evidence is CURRENT.
    #
    # NOT A DELISTING CLAIM. All fourteen tickers read `status = active`. The
    # predicate says only "this row was not observed when its siblings were",
    # which is Codex's ruling of 2026-09-20 — freshness as a display policy with
    # UNKNOWN behaviour, never proof a venue stopped quoting — and it is
    # measured WITHIN the board, so an ingestion outage that ages every leg
    # together withholds nothing.
    #
    # WITHHELD RATHER THAN DROPPED, and the difference is load-bearing twice
    # over. `WITHHELD_PRICE_FIELDS` nulls `probability`, and
    # `normalize_display_probs` reads an absent value as 0, so the row leaves the
    # DIVISOR without leaving the BOARD: the reader still sees every team, each
    # unpriced row prints "-" (`formatProbability(null)`), `len(outcomes)` does
    # not move so `concept_outcome_count` needs no add-back the way #7274's drop
    # did, and — the one that would have bitten — the chart's `canonical_board`
    # filter a few thousand lines up drops any row this list drops, so dropping
    # would have pulled the three honest lines' own board out from under them.
    #
    # OPEN MARKETS ONLY, for #7274's reason stated in its block above: a settled
    # board is a RESULT, and a result shows what ran.
    #
    # Measured on production 2026-09-20 over the 7,933 open tier-1/2
    # mutually-exclusive boards: 758 carry at least one such leg, 100 of those
    # are squeezed today and change what a reader sees (48 stop being squeezed
    # at all, 52 are squeezed less), and 0 have every leg stale.
    _board_verdict = _board_has_a_verdict(sorted_outcomes)

    stale_outcome_ids: set[int] = set()
    if _board_status == "open":
        stale_outcome_ids = stale_observation_keys(
            (o.id, o.last_updated) for o in sorted_outcomes
        )
        stale_outcome_ids.difference_update(thin_midpoint_trades)
        withheld = withheld | stale_outcome_ids

        # 🔴 #8011 — AND THE RULE ABOVE HAS A BLIND SPOT THAT IS EXACTLY ITS OWN
        # DESIGN, WHICH IS WHY IT NEEDS A SECOND REFERENCE RATHER THAN A TWEAK.
        #
        # WHAT A READER SAW. `/futures/10` (*FIFA World Cup Winner*) heroed
        # `59% Spain`, undated, for a tournament decided 2026-07-19 — while the
        # chart above it said "Last number 64 days ago" and the table below it
        # said "as of Jul 12". Two honest surfaces and one dishonest one, and
        # the dishonest one is the number a reader takes away.
        #
        # THE RULE ABOVE PRODUCED IT. It measures each leg against its OWN
        # board's newest stamp. On a board whose newest stamp is itself two
        # months old that withholds the 59 legs behind 2026-07-19 20:30 and
        # certifies the two legs HOLDING that stamp — the last write before the
        # market died — as fresh. `normalize_display_probs` then squeezed the
        # survivors to `0.587142 + 0.412858 = 1.000000` and the wreck rendered
        # as a healthy two-horse race. Not fail-open, which is what that rule is
        # for: SELECTIVE fail-open.
        #
        # A BOARD CANNOT BE ITS OWN REFERENCE FOR "IS ANYONE WATCHING THIS
        # BOARD". So the second reference is the FLEET's newest observation, and
        # it is still never `now` — if futures ingestion stops everywhere, that
        # stamp freezes too, every lag stops growing and nothing new is
        # withheld. The outage guarantee #7537 bought is kept structurally, by
        # the same move `price_changed_at` makes for #7747.
        #
        # BOTH CLAUSES, because production shows each one alone is unsound in a
        # different direction: the leg clause alone admits live season props
        # (*Tommy DeVito top-12 QB*, 31.4d, parent touched 11.9d ago), and the
        # parent clause alone admits boards priced this minute (*Trump out by
        # September 30?*, parent 19.2d, legs **0.2d**). Together they separated
        # all twelve hand-checked specimens with a 12.0d / 64.7d gap.
        #
        # THE ADMITTED POPULATION IS NOT ALL DEAD, AND THE RULE DOES NOT SAY IT
        # IS. Five boards in it were read at Polymarket on 2026-09-22 and were
        # still `active / acceptingOrders`, one with $2,178 of 24h volume. What
        # they share is that OUR number is unsourced — and where the venue could
        # be read, ours was wrong by 18 to 47 points (Anthropic 0.495 vs a
        # 0.86/0.88 book; Meta 0.475 vs 0.002/0.008). That is the inverse of
        # CERT-3242, where the served price MATCHED the venue's live ask and
        # withholding would have destroyed a correct number.
        #
        # WITHHELD, NOT DROPPED, and OPEN boards only — both for the reasons the
        # block above states. A settled board is a RESULT and shows what ran.
        #
        # The chart route's own `_format_market_detail` call deliberately does
        # NOT pass a fleet stamp, so `canonical_board` is unchanged: it sorts
        # the plotted series on `["probability"] or 0`, and nulling every price
        # would reorder them. The chart is the surface that was already telling
        # the truth here; this rule has no business moving it.
        #
        # Measured 2026-09-22 over the 31,716 open priced boards: 970 qualify.

    # 🔴 #2077 — AND THE `status == "open"` GATE ABOVE IS THE REASON A MARKET
    # THAT SETTLED EIGHT WEEKS AGO STILL PRINTS A COIN FLIP.
    #
    # WHAT A READER SEES, TODAY, ON PRODUCTION. `/futures/56916563` (*Mia Ristic
    # vs. Viola Turini: Total Sets O/U 2.5*) resolved **2026-07-31** and serves
    # `status: "resolved"` with `Under 0.5` and no winner on either leg — a
    # settled tennis prop rendering as a live 50/50, **53 days later**. Its two
    # siblings `…64` and `…65` are identical. That is a standing-ruling-2
    # violation (*settled means settled*) on the surface that heroes one number.
    #
    # WHY THE GATE ABOVE CANNOT CATCH IT, AND WHY THAT IS NOT A BUG IN THE GATE.
    # Both rules above are deliberately OPEN-ONLY, and both state the reason in
    # the same words: *a settled board is a RESULT, and a result shows what
    # ran*. That is correct — `/futures/413`'s "Jalen Brunson 99%" is the Finals
    # MVP ANSWER and blanking it would erase a result. But the justification
    # PRESUPPOSES A VERDICT. On a board nobody ever graded there is no result to
    # show, and the number being protected is not "what ran" — it is the last
    # quote before the market died, wearing a settled badge.
    #
    # SO THIS ADDS NO NEW RULE AND NO NEW THRESHOLD. It lets the ungraded half
    # of the settled population reach the rule that already exists, whose own
    # `board_has_a_verdict` early-return (CERT-3298) is the exact discriminator
    # the gate above is missing — and which is already computed here. Every
    # settled board carrying a verdict is refused by that early-return, so
    # `/futures/413` is untouched by construction rather than by a carve-out.
    #
    # THE SAFETY PROPERTIES ARE INHERITED, NOT RE-ARGUED. `unobserved_board_keys`
    # fails open on every missing input, measures against the FLEET's newest
    # observation rather than `now` (so a fleet-wide ingestion outage freezes the
    # comparison and withholds nothing new), and withholds rather than drops — so
    # the row keeps its place, its opening and its chart, and prints "-".
    # Critically it is also inert on the CHART path, which passes no fleet stamp
    # and therefore gets the empty set: `canonical_board` keeps every id and the
    # plotted series are not reordered. That inertness is why this rides the
    # existing rule instead of being a fourth spelling beside it.
    #
    # `stale_observation_keys` is deliberately NOT widened with it. That rule
    # measures each leg against its own board's newest stamp, so on a dead board
    # it is the SELECTIVE fail-open #8011 documents above — it would withhold
    # some legs and certify the last-written ones, which is how this specimen
    # already serves `prices_withheld: 1` with a lone surviving `Under 0.5`. A
    # partially-priced settled board is the defect, not the repair.
    #
    # RESIDUAL, STATED RATHER THAN IMPLIED: the inherited threshold is
    # `BOARD_UNOBSERVED_DAYS` (30), so a board ungraded for less than that keeps
    # its price. That is deliberate — grading runs 6-hourly across ~35 phases,
    # and a market that settled this morning is awaiting a grader, not dead. Its
    # closing price is the most informative thing on the page. Measured on
    # production 2026-09-22 (fingerprint `c91daa7ba85343b4`): of 108,222 boards
    # resolved in the last 7 days, 100,686 carry a price and **26,649 of those
    # carry no verdict** — that cohort ages into this rule rather than being
    # blanked at settlement.
    # ONE SOURCE OF TRUTH FOR "IS THERE A VERDICT", AND IT IS THE CALLEE'S.
    # The first cut of this gate read `== "open" or ("resolved" and not
    # _board_verdict)`. Mutation showed that clause is DEAD: dropping it changes
    # no behaviour and no test, because `unobserved_board_keys` already returns
    # the empty set on `board_has_a_verdict`. Two copies of one rule read as
    # defence in depth and are indistinguishable from dead code until each is
    # severed on its own, so the verdict test lives in exactly one place — the
    # callee — and this gate now names only the thing the callee does NOT know:
    # which statuses may be considered at all.
    #
    # NAMED, NOT INVERTED. `status` is exactly {open: 40,758, resolved:
    # 1,112,815} on production (2026-09-22), so `not in` or an unconditional
    # call would behave identically TODAY and would silently admit whatever
    # status is added next. A new status should inherit today's behaviour and
    # come back through this line deliberately.
    if _board_status in ("open", "resolved"):
        unobserved_outcome_ids = unobserved_board_keys(
            ((o.id, o.last_updated) for o in sorted_outcomes),
            board_touched_at=board_touched_at(market),
            fleet_newest_observation=fleet_newest_observation,
            board_has_a_verdict=_board_verdict,
        )
        unobserved_outcome_ids.difference_update(thin_midpoint_trades)
        withheld = withheld | unobserved_outcome_ids
        if getattr(market, "mutually_exclusive", None) is False:
            stale_outcome_ids.update(unobserved_outcome_ids)

    # #1541: a board the provider WITHDREW (`odds_api_retirement`) is neither
    # live nor a result. Its last quote is no longer sourced, so no price on it
    # is current, and it is not a settled board's "what ran" either: the
    # withdrawal never established that the competition finished. Every leg is
    # withheld; the rows, names and history stay.
    if _board_status == WITHDRAWN_STATUS:
        withheld = withheld | {o.id for o in sorted_outcomes}

    # #12656 (175: A): neither side won, so no row keeps a chance. What is stored
    # is the last quote, or the price the venue paid everyone back at.
    if void_display and void_display["verdict"] == SETTLEMENT_VERDICT_VOID:
        withheld = withheld | {o.id for o in sorted_outcomes}

    lone_market_page_quote = _lone_market_page_quote(
        market, sorted_outcomes, futures_price_screen.MarketPriceScreen(
            withheld, trades=thin_midpoint_trades
        )
    )
    if lone_market_page_quote is not None:
        withheld = withheld | {lone_market_page_quote}

    eliminated = []
    grammy_open_field = (
        _board_status == "open"
        and is_grammy_general_field_market(market)
        and getattr(market, "mutually_exclusive", None) is True
    )
    if grammy_open_field:
        # A venue-graded No is out of the field even if an old trade was
        # written over its terminal price. Keep it on the board, without a
        # quote or clock, and compute the live distribution without it.
        for row in outcomes:
            if is_grammy_graded_loss(
                row["is_winner"], row["resolution_source"], row["probability"]
            ):
                row["is_out"] = True
                for field in (
                    *WITHHELD_PRICE_FIELDS,
                    "rank",
                    "rank_change_24h",
                    "opening_probability",
                    "opening_american_odds",
                    "last_updated",
                    "price_changed_at",
                ):
                    row[field] = None
                eliminated.append(row)
        song_of_the_year = is_grammy_song_of_the_year(market)
        # A partial intake can leave the August board at the old address.
        # Only confirmed Song nominees belong in its live field.
        outcomes = [
            row for row in outcomes
            if not row.get("is_out") and (
                not song_of_the_year or is_grammy_song_contender(row["name"], market.source)
            )
        ]

    for o in outcomes:
        oid = o["id"]
        trade = thin_midpoint_trades.get(oid)
        if oid in thin_midpoint_trades:
            o["opening_probability"] = None
            o["opening_american_odds"] = None
            o["price_changed_at"] = None
            o["last_updated"] = (
                trade.observed_at.isoformat() if trade is not None and oid not in withheld else None
            )
        if oid in withheld or trade is not None:
            for field in WITHHELD_PRICE_FIELDS:
                o[field] = None
            if oid not in withheld and not o.get("is_out"):
                probability = served_outcome_probability(oid, None, unsupported_price_outcome_ids)
                o["probability"] = float(probability) if probability is not None else None
    if withheld:
        outcomes, post_withhold_stale_dropped = _drop_stale_unpriced_threshold_rungs(
            outcomes,
            is_threshold_board=is_threshold_board,
            market_status=_board_status,
        )
        stale_unpriced_rungs_dropped += post_withhold_stale_dropped
    prices_withheld = sum(1 for o in outcomes if o["id"] in withheld)

    # #5539: a one-winner field whose openings cannot be a distribution never
    # had an opening, and this page is where the reader meets it. `/futures/
    # 12337998` printed OPEN 99% against all 35 teams in the Women's 2027
    # College Basketball Champion field and captioned it "South Carolina down
    # 74.4 pts from opening" — the seeded midpoint of an untraded book, read by
    # the page as a 74-point move. The rule and its measured false-positive
    # bounds are in `app.utils.field_opening_coherence`; it is deliberately
    # arithmetic about the FIELD, because the tempting value rule ("suppress the
    # opening 18 legs share") was measured suppressing ~19,000 honest longshots.
    #
    # Withheld, not rescaled: rescaling would invent an opening, and
    # `calibration_probability` coalesces to `opening_probability` (gotcha #144 /
    # ruling 103), so an invented one becomes a forecast we are graded on. Both
    # client consumers already read NULL as "no opening" and print nothing —
    # `OutcomeRow` gates the column on `opening_probability !== null`, and
    # `movementExplanation` falls back to the 24h change — so the key must be
    # present and null, never omitted (`undefined !== null` is true).
    def _withhold_openings() -> None:
        for o in outcomes:
            o["opening_probability"] = None
            # The American-odds twin of the same fabricated number. Leaving it
            # would let any consumer reading the odds column reconstruct exactly
            # the price this rule just refused.
            o["opening_american_odds"] = None

    # Machine-readable so a cert or probe can prove a withhold rule fired and tell
    # it apart from a market that simply never had an opening. Not a reader
    # string: notice 34 keeps diagnostics off the page, in a key like this.
    had_any_opening = any(o["opening_probability"] is not None for o in outcomes)
    if unsupported_opening_ids:
        for o in outcomes:
            if o["id"] in unsupported_opening_ids:
                o["opening_probability"] = None
                o["opening_american_odds"] = None

    field_openings_refused = not field_openings_publishable(
        [o["opening_probability"] for o in outcomes],
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
    )
    if field_openings_refused:
        _withhold_openings()
    openings_withheld = field_openings_refused or (
        had_any_opening and all(o["opening_probability"] is None for o in outcomes)
    )

    # #993: #23-normalize the displayed distribution + demote a generic
    # "Other/Field" from the headline (same rules as search).
    # #199: gate on mutual-exclusivity — golf make-cut/top-N (mutually_exclusive
    # False) are NOT one-winner fields; normalizing them squashed an honest 86%
    # make-cut down to ~1% on The Open's detail/ladder rail.
    #
    # 🔴 #5835 — AND THE OPENINGS CANNOT SURVIVE IT. THIS CALL IS THE SECOND CAUSE
    # OF THE EXACT HARM THE BLOCK ABOVE EXISTS TO PREVENT, and it lands one
    # statement later.
    #
    # WHAT A READER SAW. `/futures/109564` (*2026 Oscar for Best Animated Feature
    # Film?*) printed `KPop Demon Hunters  OPEN 92%  LATEST 61%`, and the caption
    # under the hero said so in words. The stored price went 0.915 -> 0.925: it
    # went UP one point. Every rung on that board read as a fall and not one of
    # them fell. Same shape on `/futures/57792790`, captioned "Ohio State Buckeyes
    # down 10.4 pts from opening" over a row that went 0.33 -> 0.34.
    #
    # THE CAUSE IS A DENOMINATOR, NOT A PRICE. `normalize_display_probs` takes
    # `key="probability"` and is never called for `opening_probability`. A field
    # whose raw YES prices sum into the squeeze band is divided by that sum; the
    # openings beside it are not. Two columns headed OPEN and LATEST, two scales,
    # and the reader is invited to subtract one from the other.
    #
    # IT CAN ONLY EVER INVENT A FALL. The divisor is greater than 1.05 whenever it
    # fires, so the printed LATEST is always pushed down relative to the raw price
    # the opening was captured beside. Measured on production 2026-09-13 (tier 1-2,
    # open, mutually-exclusive): 805 markets squeezed, 663 of them printing an OPEN
    # column too, and on 96 the leader's printed direction is the OPPOSITE of its
    # true move. Zero in the other direction, exactly as the arithmetic predicts.
    # Worst artifact 37.2 points.
    #
    # NOT THE #5539 CLASS, which is why that rule spares all of them: these
    # openings CAN be a distribution (1.53 is nowhere near `FIELD_SUM_CEILING`) and
    # are individually honest. They are simply not comparable with the column now
    # printed beside them.
    #
    # WITHHELD AND NOT RESCALED, for #5539's reason and one of its own. Rescaling
    # the openings by their own sum would assert a price nobody quoted, and
    # `calibration_probability` coalesces to `opening_probability` (gotcha #144 /
    # ruling 103). And the opening field is frequently a STAGGERED capture, not a
    # snapshot — the Big Ten field carries ten legs seeded at exactly 0.04 — so
    # normalizing it would be arithmetic over a set that never existed at one
    # instant. That is a second fiction to cover the first.
    #
    # ASKED OF THE FUNCTION THAT DID THE SCALING, never re-derived: it reports
    # whether the printed values actually moved. A copy of the `> 105` test here
    # would be a second answer to one question, free to drift from the first.
    #
    # #7103 — AND NOT AT ALL WHEN THIS PAGE HAS WITHHELD A LEG. The block at the
    # nulling above says the order is load-bearing because it takes a refused row
    # out of the divisor "without touching a surviving row". That is true of the
    # WRITE — no stored price moves — and false of the printed value: removing
    # legs changes whether the squeeze FIRES, and on `/api/futures/2951423` it
    # flipped it on and restated an honest 0.870 as 0.767. `prices_withheld` is
    # the count this serializer actually nulled a line above, not a re-derivation,
    # so the gate can never disagree with the withholding it describes.
    #
    # THE HUB MOVES WITH IT, in `routes/league_futures.py`, which carries its own
    # copy of these two steps. Gating one surface and not the other would divide
    # the same board by two different numbers and manufacture exactly the
    # detail-vs-hub disagreement #7016 closed.
    def _is_graded_winner(o: dict) -> bool:
        return bool(o.get("is_winner")) and o.get("resolution_source") is not None

    raw_outcome_count = len(outcomes)
    has_named_outcome = any(not is_field_outcome(o.get("name")) for o in outcomes)
    outcomes = drop_dominant_field_outcomes(
        outcomes, lambda o: o.get("name"), lambda o: 1.0 if has_named_outcome and o.get("probability") == 1.0 else None,
        is_winner_of=_is_graded_winner,
    )
    raw_dominant_dropped = raw_outcome_count - len(outcomes)
    source_outcomes = {o.id: o for o in sorted_outcomes}
    mark_kalshi_ask_ceilings(
        market, outcomes, source_outcomes, stale_outcome_ids=stale_outcome_ids
    )
    field_complete = not thin_midpoint_trades and display_field_is_complete(
        market,
        [source_outcomes[o["id"]] for o in outcomes if o["id"] in source_outcomes],
        withheld_ids=withheld,
        stale_outcome_ids=stale_outcome_ids,
    )
    # Ruling21-A: each end uses its own complete, recorded field. A raw
    # historical delta or today's divisor cannot stand in for that comparison.
    comparisons = (
        normalized_field_comparisons(
            market,
            outcomes,
            field_complete=field_complete,
            now=datetime.now(timezone.utc),
        )
        if normalize_numbers
        else None
    )
    scaled = normalize_numbers and normalize_display_probs(
        outcomes,
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        field_complete=field_complete,
        question=market.name,
    )
    if comparisons is not None:
        had_openings = any(o.get("opening_probability") is not None for o in outcomes)
        for o in outcomes:
            comparison = comparisons[o["id"]]
            prior_opening = o["opening_probability"]
            o["opening_probability"] = comparison["opening_probability"]
            if comparison["opening_probability"] is None:
                o["opening_american_odds"] = None
            elif comparison["opening_probability"] != prior_opening:
                o["opening_american_odds"] = probability_to_american(
                    comparison["opening_probability"]
                )
            o["probability_change_24h"] = comparison["probability_change_24h"]
        openings_withheld |= had_openings and all(
            o["opening_probability"] is None for o in outcomes
        )
    elif scaled:
        # Upper-bound/refused fields have no proved normalized historic field.
        _withhold_openings()
        openings_withheld = True
        for o in outcomes:
            o["probability_change_24h"] = None
    # UX-P164: concept derivation reads the count this serializer saw BEFORE the
    # display drop, deliberately. `derive_market_concept_key` forwards it to the
    # combat adapters, which gate on `n_outcomes == 2` (`event_combat.py:245`,
    # `:356`) — so letting a DISPLAY rule feed it would let a dropped field row
    # flip a 3-outcome market into a fight-shaped one and invent a breadcrumb.
    # Display and identity are separate questions; this keeps the identity answer
    # bit-identical to today's.
    #
    # Captured HERE, not off `sorted_outcomes`: `normalize_display_probs` can
    # itself shorten the list (#1201 strips a run of exact-0.5 untraded midpoints
    # in place), so the pre-drop length is the only one that reproduces today's
    # `len(outcomes)` at this call site.
    #
    # #7274's expired rungs are ADDED BACK, and that is this comment's own rule
    # applied to a drop that now lands above this line rather than below it. A
    # date ladder is exactly the shape that can fall to two live rungs, and a
    # two-row count is what the combat adapters read as a fight — so letting the
    # expiry drop feed this would invent a breadcrumb on a river-level market.
    # The identity answer stays bit-identical to the one served before #7274.
    concept_outcome_count = len(outcomes) + (
        len(eliminated)
        + expired_rungs_dropped
        + stale_unpriced_rungs_dropped
        + raw_dominant_dropped
    )

    # #4253: a single-winner field cannot have five different winners. Measured
    # live 2026-09-09, `/api/futures/12764689` (*Dancing with the Stars*) served
    # `Contestant 22 1.0 · Contestant 16 1.0 · Contestant 33 1.0 · Contestant 43
    # 1.0 · Contestant 45 1.0`, and `/api/futures/114045` led with `Goldman Sachs
    # 1.0` above four more banks at 1.0. `drop_dominant_field_outcomes` below is
    # name-gated and lets every one of them through — they are not field rows,
    # they are real candidates carrying a price nobody has written since May.
    #
    # AFTER `concept_outcome_count`, which is the identity answer and must stay
    # bit-identical (the comment above says why, and a display rule feeding it is
    # exactly what that comment forbids). This drop is display-only.
    #
    # AFTER `normalize_display_probs`, and here that is a no-op rather than a
    # judgement call: the predicate needs TWO legs at >= 0.95, whose raw sum is
    # already >= 1.9 — past `_FIELD_SUM_MAX` — so #1200 has always bailed this
    # field out to raw prices before this line is reached. The rule is inert on
    # every field the squeeze actually normalized, which bounds its blast radius
    # to the incoherent population it is for.
    #
    # Deliberately NOT re-normalizing the survivors afterwards. On 113419 (*Next
    # CEO of Apple?*) the three legs left behind are 0.0005 each; squeezing them to
    # sum ~100% would print three 33% contenders out of noise. We have no price for
    # that race, and saying so is the honest answer.
    outcomes = drop_incoherent_near_certain(
        outcomes,
        lambda o: o.get("probability"),
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        market_is_open=_board_status == "open",
        is_winner_of=lambda o: bool(o.get("is_winner")),
    )

    # UX-P164 (#993's own opening sentence, still true here): demotion is not
    # enough on a SHORT list. `leader_pick_order` pushes a dominant field row to
    # "the end", which keeps it out of a top-N slot only while the list is longer
    # than N — and the detail page renders the WHOLE list, so "the end" is always
    # on the page. Measured live 2026-08-29, `/api/futures/112903` ("Which party
    # will win the House in 2026?") served exactly `Democratic Party 0.855 |
    # Republican Party 0.145 | Other 1.0`: a no-bid ask (gotcha #17/#19) printed
    # as "Other 100%" under two real answers, which is verbatim the defect #993
    # opened on and the one surface it was never fixed on.
    #
    # Ordering is deliberate and load-bearing in BOTH directions:
    #   - AFTER `normalize_display_probs`, because `_FIELD_DOMINANT_MIN` is
    #     documented as judging the number RENDERED, not the raw price. A field
    #     row that normalization squeezes below the threshold "genuinely carries
    #     most of the probability mass" and is INFORMATION — it must survive.
    #   - BEFORE `leader_pick_order`, so the two can never disagree about which
    #     rows they mean; both key off the same `_FIELD_DOMINANT_MIN`.
    # `drop_dominant_field_outcomes` NEVER EMPTIES, so an all-field market still
    # renders its list rather than a silent zero-outcome page.
    #
    # 🔴 #6110 — AND A SETTLED CHAMPION IS EXEMPT, BECAUSE THE RULE ABOVE IS
    # ABOUT A LIVE QUOTE. Everything UX-P164 argues is about a market still
    # being made: a no-bid `Other 1.0` is an ask nobody bids against, so it is
    # not an answer. Once the venue SETTLES the field, that same row is the
    # result. Measured on production 2026-09-15, minutes after the #6110 repair
    # ran: `futures_outcomes` for market 58675941 held 31 legs, exactly one
    # winner — `Other`, 1.0, `resolution_source='api_settlement'` — and this
    # line deleted it, so `/api/futures/58675941` served **30 outcomes and no
    # winner** and a finished Grand Tour still showed thirty riders who lost and
    # nobody who won. The data repair was complete and the page was unchanged.
    #
    # The predicate is stricter than the sibling's bare `is_winner` on purpose
    # (#4788, argued at the `resolution_source` key above): the column is
    # `boolean NULL DEFAULT false`, so a `True` beside a NULL source is a row
    outcomes = drop_dominant_field_outcomes(
        outcomes, lambda o: o.get("name"), lambda o: o.get("probability"),
        is_winner_of=_is_graded_winner,
    )
    # The SAME predicate, and it has to be the same one: `leader_pick_order`
    # demotes a dominant field row to the END and then steps a named row over it,
    # so exempting the drop alone would have moved the champion of a finished race
    # from "deleted" to "last of 31, behind the page's fold". Half a carve-out.
    leader_pick_order(outcomes, is_winner_of=_is_graded_winner)

    # #2556: THE BADGES ARE NUMBERED HERE, FROM THE ORDER THE READER SEES, BECAUSE
    # THE STORED COLUMN IS NOT AN ORDERING. `rank` above is `o.rank` straight off
    # the row, and its fourteen ingest writers cannot keep it a permutation of the
    # board — the rule and its three mechanisms are on `assign_display_ranks`.
    # Production 2026-09-16: `/futures/40533` ran 11 inverted adjacent pairs of 31,
    # `/futures/1` printed `… 22, 19 …` in the tail Alex photographed five times,
    # and `/futures/113486` served **badge 1 twice on five rows**.
    #
    # LAST, and that is load-bearing in both directions. Every line above can still
    # change which rows are on the board (`drop_incoherent_near_certain`,
    # `drop_dominant_field_outcomes`) or where a tied row sits (`leader_pick_order`
    # reorders in place, and the client's stable sort preserves that order among
    # equal prices) — so numbering any earlier numbers a list the reader never
    # sees. And nothing below this line touches `outcomes`: the hook block reads
    # it, the return serves it.
    #
    # Prices and eligibility are untouched by design — this only overwrites the one
    # field whose whole job is to say where the row sits, using the list it sits in.
    if grammy_open_field and market.source == "kalshi":
        outcomes.sort(key=lambda row: is_grammy_tie(row["name"]))
        for row in outcomes:
            if is_grammy_tie(row["name"]):
                row["name"] = GRAMMY_TIE_LABEL
    outcomes = _order_open_threshold_board_rungs(
        outcomes,
        is_threshold_board=is_threshold_board,
        market_name=getattr(market, "name", None),
        withheld_ids=withheld,
    )
    assign_display_ranks(outcomes)
    if eliminated:
        append_grammy_out_rows(outcomes, eliminated)

    # The source price is the selected stored input, before field normalization.
    # Withheld values and unresolved results keep an explicit refusal.
    from app.utils.futures_source_mark import (
        describe_field_normalization, futures_outcome_source_mark,
    )
    from app.utils.source_mark import quote_source_mark

    for row in outcomes:
        oid = row["id"]
        trade = thin_midpoint_trades.get(oid)
        if trade is not None and row["probability"] is not None:
            row["source_mark"] = quote_source_mark([{
                "key": market.source,
                "probability": trade.probability,
                "observed_at": trade.observed_at.isoformat(),
            }])
            source_probability = trade.probability
        else:
            row["source_mark"] = futures_outcome_source_mark(market, source_outcomes[oid], row)
            source_probability = source_outcomes[oid].current_probability
        describe_field_normalization(
            row["source_mark"],
            input_probability=source_probability,
            displayed_probability=row["probability"],
        )
    if normalize_numbers:
        encode_one_cent_kalshi_bounds(market, outcomes, source_outcomes)

    # #5906: THE HOOK GOES THROUGH THE SAME GATE THE DISCOVER CARD HAS ALWAYS
    # USED. `routes/feed.py` has run every stored hook past `is_hook_stale`
    # since that module shipped; this serializer published `market.hook_
    # description` raw. One sentence, one reader, two answers — and nobody chose
    # that, which is why this is an adoption and not a new policy.
    #
    # WHAT A READER SAW. `/futures/8641774` (*Brazil Série B: Winner*) captioned
    # itself "Novorizontino has surged to the top" under a hero crowning
    # JUVENTUDE, over a table where Novorizontino's row read "—" because #5876
    # withheld its refuted midpoint. The stored hook is policy 1, 76 days old,
    # and names a superseded leader: it trips rules 0, 1 AND 2, and the feed had
    # been refusing it for months.
    #
    # REACH IS THE WHOLE POPULATION, MEASURED NOT ESTIMATED (production,
    # 2026-09-13): 11,444 open markets carry a hook, **0 are policy 2**, 10,629
    # are also past the 7-day age gate. So this empties the paragraph on
    # essentially every futures detail page, and that is the ship rather than a
    # side effect — every one of those sentences was written by the prompt #5461
    # retired for inventing developments our data does not support.
    #
    # THE COST WAS CHECKED ON THE CLIENTS BEFORE IT WAS TAKEN, and the two share
    # surfaces get BETTER: `app/futures/[id]/layout.tsx` (meta description) and
    # `opengraph-image.tsx` (share card) both already read
    # `market.hook_description || "<leader> leads <market> at <prob>"`, so a null
    # trades an invented sentence for a derived true one. The page body renders
    # the paragraph behind `{market.hook_description && ...}`, so nothing is left
    # to explain (notice 34 — never caption an emptiness).
    #
    # THE LEADER IS THE ONE THE HERO PRINTS, AND THAT IS NOT `outcomes[0]`.
    # Rules 2 and 3 compare the hook against the frontrunner THE READER SEES, so
    # the question has to be asked of the value the client crowns.
    #
    # This list is still in RAW `current_probability` order (the sort at the top
    # of this function); withholding nulls a price in place and never re-sorts,
    # so on the Brazil board `outcomes[0]` is Novorizontino — the withheld row,
    # carrying `probability: None`. Reading position 0 would hand rule 2 the
    # very leg the page refuses to price and report "no leader change".
    #
    # `app/futures/[id]/page.tsx:394` is explicit — *"The leader is always the
    # outcome with highest probability (independent of sort)"*, over
    # `(b.probability ?? 0) - (a.probability ?? 0)`. Mirrored here rather than
    # approximated: a withheld null reads as 0 and sinks, which is exactly the
    # behaviour the withhold block above already relies on.
    reader_leader = (
        max(outcomes, key=lambda o: o.get("probability") or 0) if outcomes else None
    )
    # #5531 — compared in the WRITER's vocabulary. The hook task stores the raw
    # venue name (`outcomes[0].name`, e.g. Kalshi's "Los Angeles D"), while the
    # served dict carries `repair_field_outcome_name`'s expansion ("Los Angeles
    # Dodgers"), so rule 2 read every repaired leader as a leader CHANGE and
    # withheld the sentence (production 62013557, 2026-09-25). Same outcome, by
    # id, in the stored name; the reader's choice of leader is unchanged.
    _raw_names = {o.id: o.name for o in sorted_outcomes}
    leader_name = (
        _raw_names.get(reader_leader.get("id"), reader_leader.get("name"))
        if reader_leader
        else None
    )
    leader_probability = reader_leader.get("probability") if reader_leader else None
    hook_description = market.hook_description
    hook_withheld = bool(hook_description) and (
        # #8729 — a settled market's stored hook was written while it was open
        # (the writer selects `status == 'open'` only, so nothing replaces it),
        # and it reads as upcoming under the page's WON result: "Liquid and
        # Chicken Coop Esports are scheduled to compete on September 25, 2026."
        # Keyed on the same flag the page reads for its settled view
        # (`app/futures/[id]/page.tsx`, `isResolved = market.status === "resolved"`).
        # #1541: a WITHDRAWN board's hook was written the same way, while it
        # was live, and nothing will replace it either.
        _board_status in NOT_LIVE_STATUSES
        or is_hook_stale(
            hook_description=hook_description,
            hook_generated_at=getattr(market, "hook_generated_at", None),
            hook_leader_at_generation=getattr(
                market, "hook_leader_at_generation", None
            ),
            current_leader_name=leader_name,
            current_leader_probability=leader_probability,
            market_metadata=getattr(market, "market_metadata", None),
        )
        # The caller supplies the names because only it knows which rows this
        # response refused — the same division of labour as `withheld` above.
        # Sourced from the FINAL list, so a leg dropped by the display pipeline
        # is not reported as "unpriced" on the strength of a row nobody serves.
        or hook_names_unpriced_outcome(
            hook_description=hook_description,
            unpriced_outcome_names=[
                o.get("name") for o in outcomes if o.get("probability") is None
            ],
        )
    )
    if hook_withheld:
        hook_description = None

    # #11334: "no longer offered" leaves a reader of an award category wondering who
    # won. Nobody has: the ceremony is still ahead, and the page says that much.
    if _board_status == WITHDRAWN_STATUS:
        from app.utils.event_awards import ceremony_still_ahead

        ahead = ceremony_still_ahead(market)
        if ahead:
            hook_description = f"{ahead} have not been held yet."

    # #8892: named by ID, and only if the display pipeline above kept the row and
    # left it a price. A dropped or withheld leg is never offered as a hero.
    lead_outcome_id = None
    if lead_leg:
        lead_ids = {
            o.id for o in (market.outcomes or []) if o.external_id == lead_leg
        }
        served_leads = [
            o["id"]
            for o in outcomes
            if o["id"] in lead_ids and o.get("probability") is not None
        ]
        if len(served_leads) == 1:
            lead_outcome_id = served_leads[0]
    # #9531: a cumulative ladder leads with the rung the `/weather` card quotes
    # (#9283), not its loosest one. Set only when that rung is not already the
    # price leader, so a board whose hero is right serves null as before.
    # #11942: on the detail page, every venue rung stays in `outcomes` with its
    # own `last_updated`, while `ladder_treatment_refused` refuses only the
    # ladder drawing when cumulative rungs are out of order.
    ladder_treatment_refused = bool(
        _board_status not in NOT_LIVE_STATUSES
        and ladder_rungs_out_of_order(
            outcomes,
            lambda o: o.get("name"),
            lambda o: o.get("probability"),
            getattr(market, "name", "") or "",
        )
    )
    if lead_outcome_id is None and _board_status not in NOT_LIVE_STATUSES:
        from app.utils.ladder_headline import ladder_headline_outcome_id

        lead_outcome_id = ladder_headline_outcome_id(outcomes, market.name)
        if lead_outcome_id is None:
            # #14642: "at least 12 rebounds" is Over's claim, so it leads with Over.
            lead_outcome_id = plain_total_lead_id(outcomes, market.name)

    # B7 (L2-91): the up-link mesh. Resolve this market's event-concept key
    # (`event:<domain>:<slug>`, richer per-event page) and its competition hub slug
    # (`/hub/<slug>`) via the shared server-side resolver so the frontend breadcrumb
    # links UP without client-side slug guessing. Best-effort — a derivation slip
    # must never 500 the detail page (honest degrade to no breadcrumb).
    event_concept_key = None
    hub_slug = None
    category_page = None
    sport_page_key = None
    # #1541: a rolling sportsbook key ("US Open Winner") keeps its bare name when
    # the provider moves it to next year's event — /futures/7 read as the 2026
    # US Open and linked the settled June page while every quote was for the
    # 2027 edition (provider commence 2027-06-17). The provider's own retained
    # event names the edition; read only through the verified-title reader, so
    # a missing, malformed or stale anchor serves no year and makes no claim.
    # #12540: the same reader the blend uses, so the title names the edition
    # whose number the page prints.
    edition_instant = None
    edition_year = None
    if (market.source or "").lower() == "odds_api":
        try:
            from app.utils.futures_verified_title import read_odds_api_edition

            edition_read = read_odds_api_edition(
                getattr(market, "market_metadata", None),
                market.external_id,
                datetime.now(timezone.utc),
            )
            if isinstance(edition_read, tuple):
                edition_year, edition_instant, _polled = edition_read
        except Exception:
            edition_year = edition_instant = None
    resolved_sport_key = resolved_futures_sport_key(market)
    try:
        from app.utils.concept_links import (
            derive_market_category_page,
            derive_market_concept_key,
            derive_market_hub_slug,
            derive_market_sport_page_key,
        )

        event_concept_key = derive_market_concept_key(
            market.external_id,
            market.name,
            market.llm_sport_category,
            concept_outcome_count,  # UX-P164: pre-drop; see note above
        )
        # #1541: an odds_api board's key ROLLS to next year's provider event, and
        # the edition-blind concept it names keeps serving the edition it last
        # built — after the June 2026 US Open, the settled one. So the link is
        # kept only when the destination's own served window (the concept tier's
        # cached envelope: primary, else its 24h mirror) holds the provider's
        # verified edition. No anchor, no envelope, or a different edition: no
        # link. The hub link below is not edition-specific and is unaffected.
        if event_concept_key and (market.source or "").lower() == "odds_api":
            if not _concept_serves_provider_edition(event_concept_key, edition_instant):
                event_concept_key = None
        hub_slug = derive_market_hub_slug(market.llm_sport_category)
        # L2-94: fallbacks below the hub — themed section page then hub-less sport
        # page. The frontend picks the first of concept/hub/category/sport that's set.
        category_page = derive_market_category_page(market.llm_sport_category)
        sport_page_key = derive_market_sport_page_key(
            resolved_sport_key,
            market.llm_sport_category,
        )
    except Exception:
        # Related-page links are optional. Keep the market detail available.
        pass

    # #13873: an old trade on a book nobody trusts is dated by its own day, not by our
    # last look at it. Done last, so no rule above judges a row by the older date, and
    # only where none of them has already dated the number itself.
    if _board_status == "open":
        from app.utils.futures_unsupported_price import wide_book_price_since

        stored = {o.id: o for o in sorted_outcomes}
        for row in outcomes:
            leg = stored.get(row["id"])
            since = wide_book_price_since(market.source, leg)
            if (
                since is not None
                and row["probability"] is not None
                and row["last_updated"] == leg.last_updated.isoformat()
            ):
                row["last_updated"] = since.isoformat()

    # Installed clients still read probability for a graded No on an open
    # field. Supply the terminal value only after ranking and price checks.
    for row in eliminated:
        row["probability"] = float(SETTLED_NO_PRICE)

    return {
        "id": market.id,
        # #3513: the card and the page it links to must ask the SAME question.
        # `/api/feed` has served the cleaned name since #6267, so a reader who
        # tapped "Netflix (NFLX) closes week of Sep 14?" landed on an H1 reading
        # "…closes week of Sep 14 at ___?" — photographed on /futures/115349 at
        # 390px on 2026-09-15. This is the same display boundary, not a new one:
        # the clients that interpret this key (frontend `marketEventKey`,
        # `conceptDisplayLabel`) already receive the cleaned string from the feed
        # card payload, so the two surfaces now agree rather than diverge.
        # #14642: a betting line is said in plain words, as on the card and in the
        # dropdown that lead here.
        "name": plain_total_title(
            (
                fill_market_display_name_blank(
                    futures_reader_name(market),
                    leader_name,
                    outcome_count=len(outcomes),
                )
                if outcomes
                else clean_market_display_name(futures_reader_name(market))
            ),
            total_title_sport(market),
        ),
        # #13916: with no options there is nothing below this line on the page.
        # The iPhone page prints the description, so it says so in words.
        "description": market.description or (
            None if market.outcomes else NO_OPTIONS_NOTE
        ),
        "sport": resolved_sport_key,
        # #6444: `/api/futures/61182733` served `sport_name: "tennis_other"` —
        # the machine key printed where a league brand belongs. The web guards
        # this client-side (`servedSportNameIsRaw`), native does not, so the
        # only place the two tiers can be made to agree is here.
        "sport_name": (
            sport_display_name(market.sport.key, market.sport.name)
            if market.sport
            else None
        ),
        "category": correct_rate_decision_category(market.name, market.category),
        "llm_sport_category": correct_rate_decision_category(
            market.name, market.llm_sport_category
        ),
        "status": _board_status,
        "source": market.source,
        "external_id": market.external_id,
        # The shape field (#194 / market_shape.py). Every surface keys its render
        # kernel off this ONE value — see frontend/lib/marketShape.ts. It was
        # classified and stored but never served, so the detail page had no way to
        # dispatch and fell back to the generic ranked table for every shape.
        "market_type": market.market_type,
        "mutually_exclusive": market.mutually_exclusive,
        "commence_time": market.commence_time.isoformat() if hasattr(market, 'commence_time') and market.commence_time else None,
        "resolution_date": market.resolution_date.isoformat() if market.resolution_date else None,
        "outcomes": outcomes,
        "outcome_count": len(outcomes),
        # #8892: on a game container, the outcome a hero should lead with — the
        # match winner — rather than whichever leg is priced highest. #9531: on
        # a cumulative ladder, its median rung when that is not the leader.
        # Always present; null everywhere else, so absence means an old build.
        "lead_outcome_id": lead_outcome_id,
        # #5539: true when this field's openings were refused as incoherent, so a
        # probe can tell a withheld opening from one that never existed. Always
        # present so its absence means an old build, not a coherent field.
        "openings_withheld": openings_withheld,
        # #5611: how many outcomes had their price refused as unsupported by any
        # book or trade. A COUNT rather than a flag, so a probe can tell one
        # fabricated leg from a whole board of them without re-deriving the rule,
        # and so the 19 markets where this empties every price are findable.
        # Machine-readable only — notice 34 keeps diagnostics off the page.
        "prices_withheld": prices_withheld,
        **(
            {"lone_quote_withheld_outcome_id": lone_market_page_quote}
            if lone_market_page_quote is not None
            else {}
        ),
        # #7274: how many ladder rungs were dropped because their own deadline has
        # passed — the same rule and the same helper the Discover card applies, so
        # the two surfaces divide by one set. A COUNT rather than a flag, for
        # `prices_withheld`'s reason: an after-check can tell a board the rule
        # fired on from one that simply has no expired rung, without re-deriving
        # the rule. Machine-readable only — notice 34 keeps diagnostics off the
        # page. Always present, so its absence means an old build.
        "expired_rungs_dropped": expired_rungs_dropped,
        "ladder_treatment_refused": ladder_treatment_refused,
        "bookmakers": bookmakers or [],
        "category_tags": market.category_tags or [],
        "created_at": market.created_at.isoformat() if market.created_at else None,
        "updated_at": market.updated_at.isoformat() if market.updated_at else None,
        "group_id": market.group_id,
        "canonical_market_key": market.canonical_market_key,
        "hook_description": hook_description,
        # #5906: true when a stored hook existed and this response refused to
        # publish it, so a probe can tell suppression from a market that never
        # had prose. Machine-readable only — notice 34 keeps diagnostics off the
        # page, in a key like this, exactly as `prices_withheld` above.
        "hook_withheld": hook_withheld,
        "image_url": filter_refused_image_url(market.image_url),
        # B7 (L2-91): up-link mesh — concept page + competition hub (null where none).
        "event_concept_key": event_concept_key,
        # #1541: the provider edition year of an odds_api board's current quotes,
        # or null when no verified anchor names one. The page titles the board
        # with it; nothing else reads it.
        "edition_year": edition_year,
        "hub_slug": hub_slug,
        # L2-94: mesh fallbacks — themed section page then hub-less sport page.
        "category_page": category_page,
        "sport_page_key": sport_page_key,
    }


def _outcome_merge_key(outcome: FuturesOutcome) -> str:
    """
    Generate a merge key for cross-source outcome matching.

    Priority: team_id (most reliable) > normalized name (fallback).
    """
    if outcome.team_id:
        return f"team:{outcome.team_id}"
    # Normalize name for matching: lowercase, strip whitespace
    return f"name:{outcome.name.lower().strip()}"


def _outcome_merge_key_from_entry(entry: dict) -> str:
    """
    Reconstruct a merge key from a merged_outcomes entry dict.
    Used by cross-source-timeline to match entries back to merge keys.
    """
    if entry.get("team_id"):
        return f"team:{entry['team_id']}"
    return f"name:{entry['name'].lower().strip()}"


# ── Market Grouping Endpoints ──


@router.get("/groups/{group_id:path}")
async def get_group_cached(
    group_id: str,
    db: AsyncSession = Depends(get_db),
    fresh: bool = False,
):
    """Cached HTTP entry for ``GET /api/futures/groups/{group_id}`` (<= 60 s)."""
    return await _futures_page_cache.serve_cached_or_build(
        key=_futures_page_cache.group_key(group_id),
        fresh=fresh,
        build=lambda: get_group(
            group_id=group_id,
            db=db,
        ),
        ttl_for=_futures_page_cache.subroute_ttl,
    )


async def get_group(
    group_id: str,
    db: AsyncSession = Depends(get_db),
):
    """
    Get all markets in a specific group, with their outcomes.

    Returns markets sharing the same group_id, enriched with
    threshold detection and cross-source comparison data.
    """
    from app.utils.futures_liveness import served_market_status
    from app.utils.market_grouping import detect_threshold_groups
    from app.utils.outcome_display import ladder_rungs_out_of_order

    # Fetch markets in this group
    stmt = (
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(FuturesMarket.group_id == group_id)
        .order_by(FuturesMarket.group_position.nulls_last(), FuturesMarket.id)
    )
    result = await db.execute(stmt)
    markets = result.scalars().all()

    if not markets:
        raise HTTPException(status_code=404, detail="Group not found")

    # Build market list
    market_list = []
    all_outcomes = []
    for m in markets:
        # #6993 — THE SAME REFUSAL THE DETAIL ROUTE SERVES FOR THIS MARKET. These
        # outcomes feed `threshold_groups` below, and for a threshold-shaped
        # market that ladder is the ONLY ladder the page draws (the detail
        # payload's own ladder stands down whenever `thresholdEntries` is
        # non-empty), so serving the raw column here did not duplicate the
        # withhold — it bypassed it. `/futures/109485` drew `≤ 24800  100%` off
        # this dict while the table beside it folded the same outcome away.
        #
        # `american_odds` is nulled with the price rather than recomputed from it
        # for the reason `WITHHELD_PRICE_FIELDS` states: it is the refused number
        # in another notation, and leaving it lets any consumer reconstruct
        # exactly the price this rule just refused.
        withheld = await _trade_supported_market_prices(db, m)
        trades = dated_trade_points(withheld)
        lone_market_page_quote = _lone_market_page_quote(m, m.outcomes, withheld)
        if lone_market_page_quote is not None:
            withheld.add(lone_market_page_quote)
        outcomes = []
        # Sort on the SERVED value, not the stored one. Ordering by the raw column
        # would seat a withheld leg — `1597367` is a stored 1.0 — at the top of
        # the board with no number beside it, which is the withhold announcing
        # itself as a leader. Withheld rows sort as unpriced and sink, matching
        # `probability ?? 0` on the clients.
        for o in sorted(
            m.outcomes,
            key=lambda o: -(served_outcome_probability(o.id, o.current_probability, withheld) or 0),
        ):
            trade = trades.get(o.id)
            observed_at = (
                trade.observed_at if trade is not None
                else None if o.id in trades else getattr(o, "last_updated", None)
            )
            selected = served_outcome_probability(o.id, o.current_probability, withheld)
            probability = float(selected) if selected is not None else None
            od = {
                "id": o.id,
                "name": (
                    reader_outcome_name(
                        getattr(o, "external_id", None),
                        o.name,
                        market_threshold_label(m),
                        market_name=getattr(m, "name", None),
                    )
                    or o.name
                ),
                "probability": probability,
                "american_odds": (
                    probability_to_american(probability)
                    if probability is not None and 0 < probability < 1 and trade is None
                    else None
                ),
                "is_winner": getattr(o, "is_winner", None),
                "resolution_source": o.resolution_source,
                "market_id": m.id,
                "source": m.source,
                "last_updated": observed_at.isoformat() if observed_at else None,
                "observed_at": observed_at.isoformat() if observed_at else None,
            }
            outcomes.append(od)

        outcomes, _, is_threshold_board = _normalize_open_threshold_board_rungs(
            outcomes,
            market_status=getattr(m, "status", None),
            market_name=getattr(m, "name", None),
        )
        if withheld:
            for od in outcomes:
                if od["id"] in withheld:
                    # Keyed on presence so the refusal covers any price field this
                    # payload gains later, the way the detail arm's does.
                    for field in WITHHELD_PRICE_FIELDS:
                        if field in od:
                            od[field] = None
            outcomes, _ = _drop_stale_unpriced_threshold_rungs(
                outcomes,
                is_threshold_board=is_threshold_board,
                market_status=getattr(m, "status", None),
            )
        outcomes = _order_open_threshold_board_rungs(
            outcomes,
            is_threshold_board=is_threshold_board,
            market_name=getattr(m, "name", None),
            withheld_ids=withheld,
        )

        # #11942: keep every outcome on the market row in `markets`, and refuse
        # feeding `detect_threshold_groups` when this open market's cumulative
        # rungs are out of order — the same refusal `_format_market_detail`
        # serves via `ladder_treatment_refused`, so the detail page lists the
        # rungs plainly instead of drawing bars from `threshold_groups`.
        if not (
            getattr(m, "status", None) == "open"
            and not getattr(m, "mutually_exclusive", False)
            and ladder_rungs_out_of_order(
                outcomes,
                lambda o: o.get("name"),
                lambda o: o.get("probability"),
                getattr(m, "name", "") or "",
            )
        ):
            all_outcomes.extend(outcomes)

        market_list.append({
            "id": m.id,
            "name": m.name,
            "source": m.source,
            "external_id": m.external_id,
            "group_type": m.group_type,
            "group_position": m.group_position,
            "canonical_market_key": m.canonical_market_key,
            # Shape field (#194) — same contract as the detail payload above.
            "market_type": m.market_type,
            "market_tier": m.market_tier,
            "llm_sport_category": correct_rate_decision_category(
                m.name, m.llm_sport_category
            ),
            "status": served_market_status(m),
            "market_metadata": m.market_metadata,
            "commence_time": m.commence_time.isoformat() if m.commence_time else None,
            "resolution_date": m.resolution_date.isoformat() if m.resolution_date else None,
            "updated_at": m.updated_at.isoformat() if getattr(m, "updated_at", None) else None,
            "outcomes": outcomes,
            "outcome_count": len(outcomes),
        })

    # Detect threshold groups across all outcomes
    threshold_groups = detect_threshold_groups(all_outcomes)

    # Determine group title from market metadata or market names
    group_title = None
    for m in markets:
        if m.market_metadata and m.market_metadata.get("event_title"):
            group_title = m.market_metadata["event_title"]
            break
    if not group_title and markets:
        group_title = markets[0].name

    return {
        "group_id": group_id,
        "group_title": group_title,
        "group_type": markets[0].group_type if markets else None,
        "market_count": len(market_list),
        "markets": market_list,
        "threshold_groups": {
            stem: [
                {
                    "outcome_id": o["id"],
                    "name": o["name"],
                    "probability": o["probability"],
                    "threshold_value": o["threshold_value"],
                    "threshold_unit": o["threshold_unit"],
                    "threshold_direction": o["threshold_direction"],
                    "source": o["source"],
                }
                for o in outcomes_list
            ]
            for stem, outcomes_list in threshold_groups.items()
        },
        "sources": list({m.source for m in markets}),
    }


@router.get("/groups")
async def list_groups(
    source: Optional[str] = Query(None, description="Filter by source (polymarket, kalshi)"),
    group_type: Optional[str] = Query(None, description="Filter by group type"),
    sport: Optional[str] = Query(None, description="Filter by sport category"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """
    List all market groups.

    Returns distinct group_ids with summary information.
    """
    # Subquery: get distinct group_ids with their first market's info
    filters = [FuturesMarket.group_id.isnot(None)]
    if source:
        filters.append(FuturesMarket.source == source)
    if group_type:
        filters.append(FuturesMarket.group_type == group_type)
    if sport:
        filters.append(FuturesMarket.llm_sport_category == sport)

    # Get distinct group_ids with count and representative market info
    stmt = (
        select(
            FuturesMarket.group_id,
            FuturesMarket.group_type,
            func.count(FuturesMarket.id).label("market_count"),
            func.min(FuturesMarket.name).label("representative_name"),
            func.min(FuturesMarket.id).label("representative_id"),
            func.array_agg(func.distinct(FuturesMarket.source)).label("sources"),
            func.max(FuturesMarket.updated_at).label("last_updated"),
        )
        .where(and_(*filters))
        .group_by(FuturesMarket.group_id, FuturesMarket.group_type)
        # Total order, same rule as `/browse` — but note this query is GROUPED,
        # so `FuturesMarket.id` is not available to break the tie (it is not in
        # the GROUP BY). The unique key of a grouped row is its grouping key,
        # which is why the tiebreak is the pair and not the PK.
        # No reader reaches this endpoint today — `fetchFuturesGroups` in
        # `frontend/lib/api.ts` has no callers — so it is fixed for the class,
        # not for a measured symptom, and it is the reason the recurrence guard
        # below can speak for the whole module instead of two routes.
        .order_by(
            func.max(FuturesMarket.updated_at).desc(),
            FuturesMarket.group_id,
            FuturesMarket.group_type,
        )
        .offset(offset)
        .limit(limit)
    )
    result = await db.execute(stmt)
    rows = result.all()

    # Count total
    count_stmt = (
        select(func.count(func.distinct(FuturesMarket.group_id)))
        .where(and_(*filters))
    )
    total = (await db.execute(count_stmt)).scalar() or 0

    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "groups": [
            {
                "group_id": row.group_id,
                "group_type": row.group_type,
                "market_count": row.market_count,
                "representative_name": row.representative_name,
                "representative_id": row.representative_id,
                "sources": row.sources or [],
                "last_updated": row.last_updated.isoformat() if row.last_updated else None,
            }
            for row in rows
        ],
    }
